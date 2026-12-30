import SwiftUI
import SceneKit
import UIKit

/// The toolpaths of a slice, loaded a window of layers at a time and drawn on the plate as they arrive.
///
/// THE SIZE WALL. The relay refuses a frame over 1 MiB, and a 651-layer print is far more geometry than that, so the hub
/// sends the legend and every layer's Z first (`toolpathSummary`, a few KB), then the geometry in windows
/// (`toolpathLayers`) sized to cross the relay, each saying where the next starts. This model asks for them in order from
/// the first layer and adds each window to the scene as one node per feature, so the picture grows while you look at it
/// and the scrubber works over whatever has arrived. It never holds the whole answer as one value.
///
/// READ-ONLY. It asks the hub for geometry and draws it. It sends no printer command and writes nothing.
@MainActor
final class LayerPreviewModel: ObservableObject {
    enum Load: Equatable {
        case loading
        case unavailable(String)
        case ready
    }

    @Published private(set) var load: Load = .loading
    @Published private(set) var summary: ToolpathSummary?
    @Published private(set) var loadedThrough = 0
    @Published private(set) var stopped: String?
    /// 1-based. Opens on the top layer, the whole print, as a slicer's Preview does. The rail's TOP handle.
    @Published var layer = 1 {
        didSet {
            if singleLayer { if lowLayer != layer { lowLayer = layer } } else if lowLayer > layer { lowLayer = layer }
            if layer != oldValue { move = nil; requestDetail() }
            applyClip()
        }
    }
    /// ORCA'S HORIZONTAL SLIDER: how many moves into the chosen layer the picture is drawn, with the nozzle where it is.
    /// nil is the whole layer (no nozzle). Reset whenever the layer changes.
    @Published var move: Double? { didSet { if move != oldValue { applyClip(); refreshOverlay() } } }
    /// The chosen layer, decoded, for the scrubber (from the layers already here, else asked for on its own). nil while
    /// it is being fetched, and when it could not be.
    @Published private(set) var layerDetail: DecodedLayer?
    /// Pink crosses where the filament was pulled back. Off by default, as in Orca.
    @Published var showRetracts = false { didSet { applyVisibility(); sceneRevision += 1 } }
    /// Whether any layer that arrived carries retraction points (a hub); the toggle is offered only then.
    @Published private(set) var hasRetracts = false

    // MARK: Live (Mainsail's G-code viewer on a running print)

    /// The printer this preview follows, and the file it must be printing. nil for an ordinary preview.
    private(set) var liveSource: (printerId: String, file: String)?
    /// Where the printer is now, from its own state; nil when it is not printing this file (or not yet asked).
    @Published private(set) var livePosition: LivePrintPosition?
    /// What the live view cannot show, in one sentence (a different file on the printer, an older hub), or nil.
    @Published private(set) var liveNote: String?
    /// How far through the printing layer's moves the nozzle is, when that is known.
    @Published private(set) var liveProgress: Double?
    /// The view follows the print up the layers until the customer moves a slider; "Follow the print" turns it back on.
    @Published var following = true { didSet { if following != oldValue { applyFollow() } } }
    /// While following: the layers still to print are drawn faintly above the printed ones (Mainsail's ghost), or cut away.
    @Published var showUnprinted = true { didSet { applyClip() } }
    /// How often the printer's state is asked for while live (tests shorten it).
    var livePollInterval: UInt64 = 3_000_000_000
    private var liveTask: Task<Void, Never>?
    private var detailTask: Task<Void, Never>?
    private let overlayRoot = SCNNode()
    private let toolhead = LayerPreviewModel.makeToolhead()
    private lazy var overlayMaterial: SCNMaterial = {
        let m = SCNMaterial()
        m.lightingModel = .lambert
        m.diffuse.contents = UIColor.white
        m.isDoubleSided = true
        m.shaderModifiers = [.surface: Self.clipModifier]
        m.setValue(NSNumber(value: Float(Self.noCut)), forKey: "clipY")
        m.setValue(NSNumber(value: Float(LayerReadout.noLowerCut)), forKey: "clipLow")
        m.setValue(NSNumber(value: Float(Self.noCut)), forKey: "ghostY")
        return m
    }()
    /// A Z above anything printable: "cut nothing" for the top cut and for the ghost.
    static let noCut: Double = 1_000_000
    /// 1-based. The rail's BOTTOM handle: layers below it are cut away on the GPU, so a single layer or a band of layers
    /// can be looked at on its own. 1 cuts nothing.
    @Published var lowLayer = 1 {
        didSet {
            let c = LayerReadout.clamp(min(lowLayer, layer), count: max(layerCount, 1))
            if c != lowLayer { lowLayer = c; return }
            applyClip()
        }
    }
    /// "This layer only": the bottom handle follows the top one.
    @Published var singleLayer = false { didSet { if singleLayer { lowLayer = layer } else { applyClip() } } }
    /// Set while the hub is reading a big file in the background (its 202), with how far it has got.
    @Published private(set) var parsing: ToolpathParsing?
    /// A group shown alone (a feature's hub type index under Line type, a tool under Filament); nil shows them all.
    @Published var only: Int? { didSet { applyVisibility() } }
    /// What the picture is coloured by. Changing it rebuilds the picture from the layers already on the phone (see `choose(_:)`).
    @Published private(set) var scheme: LayerColourScheme = .lineType
    /// Whether the non-printing moves are drawn. Off by default, as in Orca.
    @Published private(set) var showTravel = false
    @Published var showPlate = true { didSet { built?.plateNode?.isHidden = !showPlate } }
    @Published private(set) var thinned = false
    @Published private(set) var skippedNoZ = 0
    @Published private(set) var unreadable = 0
    /// Layers (1-based) that have nothing to draw because they hold only moves.
    @Published private(set) var emptyLayers: Set<Int> = []

    private(set) var framing: LayerFraming?
    private var built: ViewerScene.Built?
    private let pathsRoot = SCNNode()
    private var containers: [Int: SCNNode] = [:]
    private var materials: [Int: SCNMaterial] = [:]
    private var nextFrom: Int? = 1
    /// When `nextFrom` is a layer the hub is sending in parts: which part comes next (0 for a layer not started).
    private var nextPart = 0
    private var sides = true
    private var task: Task<Void, Never>?
    private var source: (job: String?, path: String?) = (nil, nil)
    private var hub: HubAPI?
    /// Whether the geometry loaded so far was asked for WITH travel moves. Turning travel off afterwards only hides them, so
    /// turning it on again costs nothing; turning it on for the first time asks the hub again, because the hub leaves them
    /// out by default (they are most of a file's moves).
    private var askedTravel = false
    /// THE LAYERS ALREADY HERE, decoded, with each run's speed, fan, temperature and flow, so a change of colour scheme
    /// rebuilds the meshes on the phone instead of reading every layer from the hub again. A point is 8 bytes, so the
    /// default budget of 4,000,000 points is about 32 MB; the hub thins a whole print to 2,000,000 printing points, so a
    /// print normally fits with room for its travel moves. Past the budget the layers are dropped and a scheme change
    /// reads them from the hub again, as before, rather than holding more than a phone should.
    private var cache: [DecodedLayer] = []
    private var cachePoints = 0
    private(set) var cacheDropped = false
    var cachePointBudget = LayerPreviewModel.defaultCachePointBudget
    static let defaultCachePointBudget = 4_000_000
    /// How long to wait between asks while the hub reads a big file (tests shorten it).
    var pollInterval = ToolpathPoll.interval

    static let windowLayers = 60

    /// ONE MODEL PER PRINT, surviving the view being rebuilt. Measured on the simulator: presenting the jump alert (and
    /// closing it) made SwiftUI rebuild the whole sheet, and a `@StateObject` rebuilt with it, so the layer snapped back to
    /// the top and every window was fetched again. The view asks for its model here, so a rebuilt view finds the same one.
    private static var models: [(key: String, model: LayerPreviewModel)] = []

    static func shared(job: String?, path: String?) -> LayerPreviewModel {
        let key = (job.map { "job:" + $0 } ?? "") + (path.map { "path:" + $0 } ?? "")
        if let hit = models.first(where: { $0.key == key }) { return hit.model }
        let m = LayerPreviewModel()
        models.append((key, m))
        while models.count > 3 { models.removeFirst().model.stop() }
        return m
    }

    /// The customer closed the preview: drop what it holds.
    static func forget(job: String?, path: String?) {
        let key = (job.map { "job:" + $0 } ?? "") + (path.map { "path:" + $0 } ?? "")
        for e in models where e.key == key { e.model.stop() }
        models.removeAll { $0.key == key }
    }

    var layerCount: Int { summary?.layerCount ?? 0 }
    /// The time readout for what the rail shows, or nil when the hub sent no times.
    var timeSentence: String? { summary.flatMap { LayerReadout.timeSentence(low: lowLayer, layer: layer, summary: $0) } }
    var z: Double? { summary?.z(ofLayer: layer - 1) }
    var thickness: Double? { summary?.height(ofLayer: layer - 1) }
    var isLoading: Bool { nextFrom != nil && stopped == nil && load == .ready }
    var legendOrder: [Int] { summary.map { LayerFeatureStyle.legendOrder($0.types) } ?? [] }

    // MARK: Loading

    /// Idempotent for the same print. SwiftUI re-runs a view's `.task` when an alert or sheet over it comes and goes, and
    /// a restart would throw away the layers already loaded and put the slider back on the top layer, which is exactly what
    /// typing a layer number into the jump alert did.
    func start(job: String?, path: String?, hub: HubAPI?) {
        if source == (job, path), task != nil, summary != nil { return }
        source = (job, path)
        self.hub = hub
        task?.cancel()
        load = .loading
        task = Task { [weak self] in await self?.run(hub: hub) }
    }

    func retry(hub: HubAPI?) {
        guard summary != nil, nextFrom != nil else { start(job: source.job, path: source.path, hub: hub); return }
        stopped = nil
        task?.cancel()
        task = Task { [weak self] in await self?.windows(hub: hub) }
    }

    func stop() { task?.cancel(); liveTask?.cancel(); detailTask?.cancel() }

    /// The sheet went away (Done, or swiped down). The printer is no longer asked every few seconds; the layers already
    /// loaded stay, and opening the sheet again starts following the print again (`startLive` is a no-op only while a
    /// poll is running).
    func pauseLive() { liveTask?.cancel(); liveTask = nil }
    var isFollowingLive: Bool { liveTask != nil }

    // MARK: Live

    /// Follow `printerId` while it prints `file`: its state is asked for every few seconds (a read), and the view opens at
    /// the layer printing now, the printed layers solid and the rest faint. Idempotent for the same printer and file.
    func startLive(printerId: String, file: String, hub: HubAPI?) {
        if let l = liveSource, l.printerId == printerId, l.file == file, liveTask != nil { return }
        liveSource = (printerId, file)
        liveTask?.cancel()
        guard let hub else { return }
        let interval = livePollInterval
        liveTask = Task { [weak self] in
            while !Task.isCancelled {
                if self?.summary != nil {
                    do {
                        let p = try await hub.printer(id: printerId)
                        self?.applyLive(p)
                    } catch is CancellationError {
                        return
                    } catch {
                        // Said, never silent: a view that claims to follow a print it cannot see is worse than none.
                        self?.liveFailed(HubStore.describe(error))
                    }
                }
                try? await Task.sleep(nanoseconds: self?.summary == nil ? 300_000_000 : interval)
            }
        }
    }

    /// One look at the printer. Public so a test can hand it a printer without a clock.
    func applyLive(_ p: Printer) {
        guard let s = summary, let file = liveSource?.file else { return }
        guard LiveLayers.isPrinting(file, on: p),
              let pos = LiveLayers.position(filePosition: p.filePosition, fileSize: p.fileSize, printerLayer: p.job?.layer, summary: s)
        else {
            livePosition = nil; liveProgress = nil
            liveNote = LiveLayers.notPrinting
            applyClip(); refreshOverlay()
            return
        }
        livePosition = pos
        liveNote = pos.exact ? nil : (LiveLayers.sameFile(printerFileSize: p.fileSize, summary: s) ? LiveLayers.noOffsets : LiveLayers.notSameFile)
        applyFollow()
    }

    private func liveFailed(_ why: String) {
        guard livePosition == nil else { return }       // keep the last good answer through a dropped ask
        liveNote = "Couldn't ask the printer where it is. " + why
    }

    /// The customer moved a slider: stop following the print (the "Follow the print" button brings it back).
    func userMoved() { if livePosition != nil { following = false } }

    private func applyFollow() {
        updateLiveProgress()
        if following, let pos = livePosition {
            if singleLayer { singleLayer = false }
            if layer != pos.layer { layer = pos.layer }
            updateLiveProgress()
            move = pos.exact ? liveProgress : nil
        }
        applyClip()
        refreshOverlay()
    }

    /// The nozzle's place in the printing layer, once that layer's runs are here.
    private func updateLiveProgress() {
        guard let pos = livePosition, let rel = pos.offsetInLayer, let d = detail(pos.layer) else { liveProgress = nil; return }
        if pos.beforeFirstLayer { liveProgress = 0; return }
        liveProgress = LiveLayers.progress(in: d, offsetInLayer: rel, layerBytes: pos.layerBytes)
        if liveProgress == nil, liveNote == nil { liveNote = LiveLayers.noOffsets }
    }

    // MARK: The chosen layer, for the scrubber

    /// How many moves the chosen layer has, once it is here.
    var moveCount: Int { layerDetail.map(LayerMoves.count) ?? 0 }

    /// The scrubber's readout: "Move 120 of 2,340 · Outer wall · 60 mm/s".
    var moveSentence: String? {
        guard let d = layerDetail, let s = summary, moveCount > 0 else { return nil }
        return LayerMoves.sentence(d, at: move ?? Double(moveCount), summary: s)
    }

    /// Where the nozzle is drawn, in bed millimetres, or nil when it is not drawn.
    var toolheadPoint: SIMD2<Float>? {
        guard let m = move, let d = layerDetail, d.number == layer else { return nil }
        return LayerMoves.point(d, at: m)
    }

    private func detail(_ n: Int) -> DecodedLayer? {
        if let d = layerDetail, d.number == n { return d }
        return cachedLayer(n)
    }

    private func cachedLayer(_ n: Int) -> DecodedLayer? {
        if n >= 1, n <= cache.count, cache[n - 1].number == n { return cache[n - 1] }
        return cache.first { $0.number == n }
    }

    private func requestDetail() {
        detailTask?.cancel()
        let n = layer
        if let d = cachedLayer(n) { layerDetail = d; applyFollowAfterDetail(); return }
        layerDetail = nil
        guard let hub, let s = summary, n >= 1, n <= s.layerCount else { return }
        let job = source.job, path = source.path, travel = askedTravel
        detailTask = Task { [weak self] in
            // A moment's pause so dragging across a hundred layers asks for one, not a hundred.
            try? await Task.sleep(nanoseconds: 150_000_000)
            guard !Task.isCancelled else { return }
            guard let w = try? await hub.toolpathLayers(job: job, path: path, from: n, count: 1, travel: travel),
                  let l = w.layers.first(where: { $0.n == n }) else { return }
            let d = await Task.detached(priority: .userInitiated) { LayerDecoder.decode(l, summary: s) }.value
            guard let self, !Task.isCancelled, self.layer == n, let d else { return }
            self.layerDetail = d
            if !d.retracts.isEmpty { self.hasRetracts = true }
            self.applyFollowAfterDetail()
        }
    }

    private func applyFollowAfterDetail() {
        if livePosition != nil, following { applyFollow() } else { refreshOverlay() }
    }

    // MARK: Colour scheme and travel moves

    var availableSchemes: [LayerColourScheme] { summary.map(LayerColourScheme.available) ?? [.lineType] }

    /// Whether to offer "Show the travel moves": only when the hub says the file has some.
    var offersTravel: Bool { summary?.hasTravel == true }

    /// Re-colours the print. The colour of each segment is part of its geometry, so the meshes are built again, from the
    /// layers already on the phone when it holds them (and from the hub again when it had to drop them); the chosen layers
    /// stay where they are, and the legend isolation is cleared because its groups just changed meaning.
    func choose(_ new: LayerColourScheme) {
        guard new != scheme, availableSchemes.contains(new) else { return }
        scheme = new
        only = nil
        if cacheDropped || cache.isEmpty { rebuild(travel: askedTravel) } else { rebuildFromCache() }
        refreshOverlay()
    }

    /// The scheme's range, for the gradient legend; nil under Line type and Filament.
    var range: ClosedRange<Double>? { summary.flatMap { scheme.range($0) } }

    /// The steps of the scale that have something drawn, highest first (as Orca lists them), and whether some runs had no
    /// number at all.
    var drawnBands: [Int] { containers.keys.compactMap(LayerGradient.band(ofKey:)).sorted(by: >) }
    var drawsNoValue: Bool { containers[LayerGradient.noValue] != nil }

    func setShowTravel(_ on: Bool) {
        guard on != showTravel, offersTravel else { return }
        showTravel = on
        if on && !askedTravel { rebuild(travel: true) } else { applyVisibility() }
        refreshOverlay()
    }

    /// Whether non-printing moves are in the scene AND on show right now (asked for, loaded, and not hidden by an isolated group).
    var drawsTravel: Bool {
        guard showTravel, only == nil else { return false }
        return [LayerGroup.travel, LayerGroup.wipe].contains { containers[$0] != nil }
    }

    /// What the picture is showing, in words, for the viewer's accessibility value: what a screen reader says and what a UI
    /// test can read, since pixels cannot be asked.
    var sceneDescription: String {
        var parts = ["Coloured by \(drawnScheme.title)"]
        if drawsTravel { parts.append("travel moves shown") }
        if showRetracts && containers[LayerGroup.retract] != nil { parts.append("retractions marked") }
        if let pos = livePosition { parts.append(pos.exact ? "printed layers solid, the rest faint, the nozzle drawn" : "printed layers solid, the rest faint") }
        if drawsToolhead && livePosition == nil { parts.append("the nozzle drawn") }
        return parts.joined(separator: ", ")
    }

    /// The scheme the geometry IN THE SCENE was built with, read from how it is grouped, not from what was asked for: under
    /// Filament the groups are tools, so a group that is not one of the print's tools means it was built by line type.
    var drawnScheme: LayerColourScheme {
        // Nothing drawn yet says nothing about how it will be coloured, so it is not "filament" by default.
        let drawn = containers.keys.filter { $0 >= 0 }
        guard scheme != .lineType, !drawn.isEmpty else { return .lineType }
        let banded = drawn.allSatisfy { LayerGradient.band(ofKey: $0) != nil || $0 == LayerGradient.noValue }
        if scheme.isScalar { return banded ? scheme : .lineType }
        let tooled = drawn.allSatisfy { ($0 >= LayerGroup.toolBase && $0 < LayerGradient.bandBase) || $0 == LayerGroup.noTool }
        return tooled ? .filament : .lineType
    }

    /// Bumped whenever groups are added to or cleared from the scene. The legend's steps and the viewer's description are
    /// read from what is IN the scene, which SwiftUI cannot see change; this is what tells it to look again (a rebuild from
    /// the phone's own layers changes nothing else that is published).
    @Published private(set) var sceneRevision = 0

    /// How many times the meshes were rebuilt from the layers on the phone (tests read it).
    private(set) var localRebuilds = 0

    private func clearScene() {
        for c in containers.values { c.removeFromParentNode() }
        containers = [:]
        sceneRevision += 1
    }

    /// The new scheme from the layers already here: built off the main thread a window's worth at a time, so the picture
    /// fills in as it did on the first load, then the load carries on from where it was if it had not finished.
    private func rebuildFromCache() {
        task?.cancel()
        clearScene()
        localRebuilds += 1
        guard let s = summary, let f = framing else { return }
        let layers = cache, scheme = self.scheme, travel = askedTravel, sides = self.sides, centre = f.centre
        let h = hub
        task = Task { [weak self] in
            var at = 0
            while at < layers.count {
                let chunk = Array(layers[at..<min(at + Self.windowLayers, layers.count)])
                at += chunk.count
                let meshes = await Task.detached(priority: .userInitiated) {
                    LayerMeshBuilder.build(layers: chunk, summary: s, centre: centre, sides: sides, scheme: scheme, travel: travel).meshes
                }.value
                guard let self, !Task.isCancelled else { return }
                self.add(meshes)
            }
            guard let self, !Task.isCancelled else { return }
            self.applyClip()
            if self.nextFrom != nil, self.stopped == nil { await self.windows(hub: h) }
        }
    }

    private func remember(_ layers: [DecodedLayer]) {
        guard !cacheDropped else { return }
        let points = layers.reduce(0) { $0 + $1.runs.reduce(0) { $0 + $1.points.count } }
        if cachePoints + points > cachePointBudget {
            cache = []; cachePoints = 0; cacheDropped = true
            return
        }
        // The parts of one layer (the hub sends a layer too big for a reply in several) are one entry, so the scrubber and a
        // recolour see the whole layer.
        for l in layers {
            if let last = cache.last, last.number == l.number { cache[cache.count - 1] = last.merged(with: l) } else { cache.append(l) }
        }
        cachePoints += points
    }

    private func rebuild(travel: Bool) {
        task?.cancel()
        clearScene()
        cache = []; cachePoints = 0; cacheDropped = false
        askedTravel = travel
        loadedThrough = 0; nextFrom = 1; nextPart = 0; skippedNoZ = 0; unreadable = 0; thinned = false
        emptyLayers = []; stopped = nil
        let h = hub
        task = Task { [weak self] in await self?.windows(hub: h) }
        // The chosen layer again, asked the same way (with or without travel moves), for the scrubber.
        requestDetail()
    }

    private func run(hub: HubAPI?) async {
        guard let hub else { load = .unavailable("Connect to your hub to see the layers."); return }
        let job = source.job, path = source.path
        do {
            // A hub reading a big file in the background answers 202 with how far it has got: shown, and asked again.
            let s = try await ToolpathPoll.run(interval: pollInterval, onProgress: { [weak self] p in self?.parsing = p }) {
                try await hub.toolpathSummary(job: job, path: path)
            }
            parsing = nil
            guard s.layerCount > 0 else { load = .unavailable("This G-code has no layers in it to show."); return }
            summary = s
            framing = LayerFraming.make(s)
            sides = (s.moves ?? 0) <= RibbonMesh.sidesBudget
            layer = s.layerCount
            lowLayer = 1
            singleLayer = false
            cache = []; cachePoints = 0; cacheDropped = false
            nextFrom = 1; nextPart = 0
            loadedThrough = 0
            load = .ready
            requestDetail()
        } catch is CancellationError {
            return
        } catch HubError.notFound {
            load = .unavailable(LayerPreviewNote.oldHub)
            return
        } catch is ToolpathPoll.Stalled {
            parsing = nil
            load = .unavailable(LayerPreviewNote.stalled)
            return
        } catch {
            load = .unavailable(HubStore.describe(error))
            return
        }
        await windows(hub: hub)
    }

    private func windows(hub: HubAPI?) async {
        guard let hub, let s = summary, let f = framing else { return }
        let scheme = self.scheme, travel = askedTravel
        while let from = nextFrom, !Task.isCancelled {
            do {
                let job = source.job, path = source.path, part = nextPart
                let w = try await ToolpathPoll.run(interval: pollInterval, onProgress: { [weak self] p in self?.parsing = p }) {
                    try await hub.toolpathLayerPart(job: job, path: path, from: from, part: part, count: Self.windowLayers, travel: travel)
                }
                parsing = nil
                guard !w.layers.isEmpty else { stopped = LayerPreviewNote.stopped(after: loadedThrough, why: "The hub sent nothing more."); return }
                let centre = f.centre, sides = self.sides
                // Decoding and building 60 layers of ribbons is the heavy part: off the main thread.
                let work = await Task.detached(priority: .userInitiated) { () -> (decoded: [DecodedLayer], meshes: [Int: RibbonMesh], noZ: Int, bad: Int) in
                    let decoded = w.layers.compactMap { LayerDecoder.decode($0, summary: s) }
                    let built = LayerMeshBuilder.build(layers: decoded, summary: s, centre: centre, sides: sides, scheme: scheme, travel: travel)
                    return (decoded, built.meshes, built.skippedNoZ, w.layers.count - decoded.count)
                }.value
                if Task.isCancelled { return }
                add(work.meshes)
                remember(work.decoded)
                // The chosen layer's detail was built from its first part; now it has more.
                if let ld = layerDetail, work.decoded.contains(where: { $0.number == ld.number }), let whole = cachedLayer(ld.number) {
                    layerDetail = whole
                }
                if work.decoded.contains(where: { !$0.retracts.isEmpty }) { hasRetracts = true }
                if layerDetail == nil, let d = work.decoded.first(where: { $0.number == layer }) {
                    detailTask?.cancel(); layerDetail = d; applyFollowAfterDetail()
                }
                skippedNoZ += work.noZ
                unreadable += work.bad
                thinned = thinned || work.decoded.contains { $0.thinned }
                for L in work.decoded where !L.runs.contains(where: { if case .feature = $0.kind { return true }; return false }) {
                    emptyLayers.insert(L.number)
                }
                // A layer still arriving in parts is not loaded yet: the bar and the rail count it when its last part is in.
                let reached = (w.layers.map(\.n).max() ?? loadedThrough) - (w.nextPart == nil ? 0 : 1)
                loadedThrough = max(loadedThrough, reached)
                nextFrom = w.next
                nextPart = w.nextPart ?? 0
                applyClip()
            } catch is CancellationError {
                return
            } catch is ToolpathPoll.Stalled {
                parsing = nil
                stopped = LayerPreviewNote.stopped(after: loadedThrough, why: LayerPreviewNote.stalled)
                return
            } catch {
                stopped = LayerPreviewNote.stopped(after: loadedThrough, why: HubStore.describe(error))
                return
            }
        }
    }

    // MARK: The scene

    /// Called once by the 3D view. The root the geometry is added to is this model's, so windows that arrive later just
    /// add children to it.
    func makeScene() -> ViewerScene.Built {
        let f = framing ?? LayerFraming.make(summary ?? Self.empty)
        let scene = SCNScene()
        var plateNode: SCNNode?
        if let p = f.plate {
            let n = ViewerScene.makePlate(p, tooBig: false)
            n.isHidden = !showPlate
            scene.rootNode.addChildNode(n)
            plateNode = n
        }
        scene.rootNode.addChildNode(pathsRoot)
        scene.rootNode.addChildNode(overlayRoot)
        // The nozzle is drawn big enough to find on the whole plate: 6 mm tall on a small print, more on a big one.
        let k = max(1, f.modelRadius / 35)
        toolhead.scale = SCNVector3(k, k, k)
        scene.rootNode.addChildNode(toolhead)
        let cam = ViewerScene.makeCamera(radius: f.sceneRadius)
        Self.addLights(to: scene, camera: cam)
        scene.rootNode.addChildNode(cam)
        var b = ViewerScene.Built(scene: scene, cameraNode: cam, plateNode: plateNode, partNodes: [], radius: f.sceneRadius, extent: nil)
        b.home = f.homeCamera
        built = b
        applyClip()
        applyVisibility()
        refreshOverlay()
        return b
    }

    /// THE PREVIEW'S LIGHTS. A soft ambient so no side goes black, and a key and a weak fill that are children of the
    /// camera, so the side of the print facing the customer is always the lit side (as the model viewer does). Unlike the
    /// model viewer's, they add up to about full strength on a top face seen from the usual angle, because here the colour
    /// IS the information: the lit side must read as the legend's colour, not a washed-out tint of it (measured: the model
    /// viewer's four lights turned dark blue into a pale sky blue).
    static func addLights(to scene: SCNScene, camera: SCNNode) {
        let ambient = SCNNode(); ambient.light = SCNLight(); ambient.light?.type = .ambient
        ambient.light?.intensity = 450; ambient.light?.color = UIColor(white: 1, alpha: 1)
        scene.rootNode.addChildNode(ambient)
        func directional(_ intensity: CGFloat, pitch: Float, yaw: Float) -> SCNNode {
            let n = SCNNode(); n.light = SCNLight(); n.light?.type = .directional
            n.light?.intensity = intensity; n.light?.color = UIColor(white: 1, alpha: 1)
            n.eulerAngles = SCNVector3(pitch, yaw, 0)
            return n
        }
        camera.addChildNode(directional(620, pitch: -0.45, yaw: -0.35))   // key, from above-left of the eye
        camera.addChildNode(directional(160, pitch: -0.1, yaw: 0.7))      // fill, from the right
    }

    private static let empty = ToolpathSummary(source: nil, layerCount: 0, layers: [], unit: 0.01, origin: [0, 0], bed: nil, bounds: nil,
                                               types: [], tools: [], filamentColours: [], complete: true, simplifiedFrom: nil, moves: nil)

    /// The cut: everything above the top handle's Z, and everything below the bottom handle's, is discarded by the GPU,
    /// so scrubbing either handle moves one number and rebuilds nothing.
    ///
    /// THE COLOUR LINE. SceneKit lights in linear space and reads vertex colours AS linear, so a baked sRGB colour came out
    /// far paler than the legend's swatch (measured: the scale's dark blue #0B2C7A drew as #2E5E96). The `pow(2.2)` turns
    /// the baked sRGB colour into linear before lighting, so the lit side reads as the legend's colour (measured after:
    /// (2, 31, 100) for #0B2C7A, the same blue a little shaded).
    static let clipModifier = """
    #pragma arguments
    float clipY;
    float clipLow;
    float ghostY;
    #pragma body
    float3 worldPos = (scn_frame.inverseViewTransform * float4(_surface.position, 1.0)).xyz;
    if (worldPos.y > clipY || worldPos.y < clipLow) { discard_fragment(); }
    if (worldPos.y > ghostY) { _surface.diffuse.rgb = mix(_surface.diffuse.rgb, float3(0.86, 0.87, 0.89), 0.78); }
    _surface.diffuse.rgb = pow(_surface.diffuse.rgb, float3(2.2));
    """

    /// Lambert: the lights shade each ribbon by its normals (a bead, not a flat stripe), and there is no specular
    /// highlight to wash a colour out, so the legend's colours still read true on the lit side.
    private func material(for index: Int) -> SCNMaterial {
        if let m = materials[index] { return m }
        let m = SCNMaterial()
        m.lightingModel = .lambert
        m.diffuse.contents = UIColor.white           // the colour is in the vertices
        m.isDoubleSided = true
        m.shaderModifiers = [.surface: Self.clipModifier]
        m.setValue(NSNumber(value: Float(clipValue)), forKey: "clipY")
        m.setValue(NSNumber(value: Float(lowClipValue)), forKey: "clipLow")
        m.setValue(NSNumber(value: Float(ghostValue)), forKey: "ghostY")
        materials[index] = m
        return m
    }

    private func add(_ meshes: [Int: RibbonMesh]) {
        defer { if !meshes.isEmpty { sceneRevision += 1 } }
        for (index, mesh) in meshes where !mesh.isEmpty {
            let verts = mesh.vertexData()
            let stride = RibbonMesh.stride
            let pos = SCNGeometrySource(data: verts, semantic: .vertex, vectorCount: mesh.vertices.count, usesFloatComponents: true,
                                        componentsPerVector: 3, bytesPerComponent: 4, dataOffset: 0, dataStride: stride)
            // Half floats (`bytesPerComponent: 2`): see `RibbonMesh.Vertex`.
            let nrm = SCNGeometrySource(data: verts, semantic: .normal, vectorCount: mesh.vertices.count, usesFloatComponents: true,
                                        componentsPerVector: 3, bytesPerComponent: 2, dataOffset: RibbonMesh.normalOffset, dataStride: stride)
            let col = SCNGeometrySource(data: verts, semantic: .color, vectorCount: mesh.vertices.count, usesFloatComponents: true,
                                        componentsPerVector: 4, bytesPerComponent: 2, dataOffset: RibbonMesh.colourOffset, dataStride: stride)
            let el = SCNGeometryElement(data: mesh.indexData(), primitiveType: .triangles, primitiveCount: mesh.indices.count / 3, bytesPerIndex: 4)
            let g = SCNGeometry(sources: [pos, nrm, col], elements: [el])
            g.materials = [material(for: index)]
            let node = SCNNode(geometry: g)
            let container: SCNNode
            if let c = containers[index] { container = c } else {
                container = SCNNode(); container.name = "feature-\(index)"
                containers[index] = container
                pathsRoot.addChildNode(container)
                container.isHidden = hidden(index)
            }
            container.addChildNode(node)
        }
    }

    private var clipValue: Double {
        guard let s = summary else { return 0 }
        // Following a print with the rest shown faintly: nothing is cut from the top; the ghost does the rest.
        if livePosition != nil, following, showUnprinted { return Self.noCut }
        // Scrubbing inside a layer: that layer's own mesh is cut away and drawn again up to the move (the overlay).
        if move != nil {
            guard layer > 1, let z = LayerReadout.clipZ(layer: layer - 1, summary: s) else { return LayerReadout.noLowerCut }
            return z + 0.001
        }
        guard let z = LayerReadout.clipZ(layer: layer, summary: s) else { return 0 }
        return z + 0.001
    }

    /// Above this Z the picture is drawn faintly: the layers the printer has not printed yet. With the nozzle's place
    /// known, the printing layer is faint too and its printed part is drawn solid over it; without, it is drawn solid.
    private var ghostValue: Double {
        guard let s = summary, let pos = livePosition else { return Self.noCut }
        let below = pos.exact ? pos.layer - 1 : pos.layer
        guard below >= 1, let z = LayerReadout.clipZ(layer: below, summary: s) else { return LayerReadout.noLowerCut }
        return z + 0.001
    }

    private var lowClipValue: Double {
        guard let s = summary, let z = LayerReadout.lowClipZ(low: lowLayer, summary: s) else { return LayerReadout.noLowerCut }
        return z + 0.001
    }

    /// The Zs the GPU is told to cut at, as last applied (SceneKit will not read a shader argument back, so tests read these).
    private(set) var appliedClipY: Float = 0
    private(set) var appliedClipLow: Float = Float(LayerReadout.noLowerCut)
    private(set) var appliedGhostY: Float = Float(LayerPreviewModel.noCut)

    private func applyClip() {
        appliedClipY = Float(clipValue)
        appliedClipLow = Float(lowClipValue)
        appliedGhostY = Float(ghostValue)
        let v = NSNumber(value: appliedClipY), lo = NSNumber(value: appliedClipLow), g = NSNumber(value: appliedGhostY)
        for m in materials.values { m.setValue(v, forKey: "clipY"); m.setValue(lo, forKey: "clipLow"); m.setValue(g, forKey: "ghostY") }
    }

    /// How many groups the in-layer overlay holds now (tests read it).
    var overlayGroups: Int { overlayRoot.childNodes.count }
    /// Whether the nozzle is drawn.
    var drawsToolhead: Bool { !toolhead.isHidden }

    /// The chosen layer drawn up to `move`, and the nozzle at the end of it. Rebuilt on the phone from one layer, so it is
    /// cheap enough to follow a finger.
    private func refreshOverlay() {
        for c in overlayRoot.childNodes { c.removeFromParentNode() }
        guard let m = move, let d = layerDetail, d.number == layer, let s = summary, let f = framing, let z = d.z else {
            toolhead.isHidden = true
            return
        }
        let cut = LayerMoves.truncated(d, at: m)
        let meshes = LayerMeshBuilder.build(layers: [cut], summary: s, centre: f.centre, sides: sides, scheme: scheme,
                                            travel: askedTravel && showTravel).meshes
        for (key, mesh) in meshes where !mesh.isEmpty && key != LayerGroup.retract {
            if let node = Self.node(mesh, material: overlayMaterial) { overlayRoot.addChildNode(node) }
        }
        // A hair above the faint copy of the same layer, so the two never fight over the same pixels.
        overlayRoot.position = SCNVector3(0, 0.02, 0)
        if let p = LayerMoves.point(d, at: m) {
            toolhead.position = SCNVector3(p.x - f.centre.x, Float(z), -(p.y - f.centre.y))
            toolhead.isHidden = false
        } else {
            toolhead.isHidden = true
        }
    }

    /// The nozzle: a dark cone pointing down at the move, with a bright ring at its tip so it reads on any colour.
    nonisolated static func makeToolhead() -> SCNNode {
        let root = SCNNode(); root.name = "toolhead"
        let cone = SCNCone(topRadius: 3.2, bottomRadius: 0.35, height: 6)
        let m = SCNMaterial(); m.lightingModel = .lambert; m.diffuse.contents = UIColor(white: 0.18, alpha: 1)
        cone.materials = [m]
        let c = SCNNode(geometry: cone); c.position = SCNVector3(0, 3.0, 0)
        let ring = SCNTorus(ringRadius: 1.1, pipeRadius: 0.28)
        let rm = SCNMaterial(); rm.lightingModel = .constant; rm.diffuse.contents = UIColor(red: 1, green: 0.93, blue: 0.2, alpha: 1)
        ring.materials = [rm]
        let r = SCNNode(geometry: ring); r.position = SCNVector3(0, 0.4, 0)
        root.addChildNode(c); root.addChildNode(r)
        root.isHidden = true
        return root
    }

    private static func node(_ mesh: RibbonMesh, material: SCNMaterial) -> SCNNode? {
        guard !mesh.isEmpty else { return nil }
        let verts = mesh.vertexData()
        let stride = RibbonMesh.stride
        let pos = SCNGeometrySource(data: verts, semantic: .vertex, vectorCount: mesh.vertices.count, usesFloatComponents: true,
                                    componentsPerVector: 3, bytesPerComponent: 4, dataOffset: 0, dataStride: stride)
        let nrm = SCNGeometrySource(data: verts, semantic: .normal, vectorCount: mesh.vertices.count, usesFloatComponents: true,
                                    componentsPerVector: 3, bytesPerComponent: 2, dataOffset: RibbonMesh.normalOffset, dataStride: stride)
        let col = SCNGeometrySource(data: verts, semantic: .color, vectorCount: mesh.vertices.count, usesFloatComponents: true,
                                    componentsPerVector: 4, bytesPerComponent: 2, dataOffset: RibbonMesh.colourOffset, dataStride: stride)
        let el = SCNGeometryElement(data: mesh.indexData(), primitiveType: .triangles, primitiveCount: mesh.indices.count / 3, bytesPerIndex: 4)
        let g = SCNGeometry(sources: [pos, nrm, col], elements: [el])
        g.materials = [material]
        return SCNNode(geometry: g)
    }

    private func applyVisibility() {
        for (i, c) in containers { c.isHidden = hidden(i) }
    }

    /// Travel and wipe moves show only when asked for and never beside an isolated group; a group is hidden when another one
    /// is shown alone.
    private func hidden(_ key: Int) -> Bool {
        if key == LayerGroup.retract { return !showRetracts }
        if key < 0 { return !showTravel || only != nil }
        return only.map { $0 != key } ?? false
    }

    // MARK: Words for the screen

    var simplifiedNote: String? { summary.flatMap { LayerPreviewNote.simplified($0, anyLayerThinned: thinned) } }

    /// Everything the screen must say about what it is NOT showing, each as one sentence.
    var caveats: [String] {
        var out: [String] = []
        guard let s = summary else { return out }
        if let n = simplifiedNote { out.append(n) }
        if framing?.plate == nil { out.append(LayerPreviewNote.noBed) }
        if skippedNoZ > 0 { out.append(LayerPreviewNote.noHeights(skippedNoZ)) }
        if unreadable > 0 { out.append(LayerPreviewNote.unreadable(unreadable)) }
        if !s.complete { out.append(LayerPreviewNote.incomplete) }
        return out
    }

    /// Shown under the scrubber when the chosen layer is above what has arrived, or holds only moves.
    var layerNote: String? {
        if layer > loadedThrough, loadedThrough < layerCount, stopped == nil { return LayerPreviewNote.notLoadedYet(loaded: loadedThrough) }
        if emptyLayers.contains(layer) { return LayerPreviewNote.emptyLayer }
        return nil
    }
}
