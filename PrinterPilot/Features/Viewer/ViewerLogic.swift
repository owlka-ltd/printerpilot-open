import Foundation
import simd

// The decisions behind the 3D viewer, kept apart from SceneKit so every one of them can be tested without a screen.
//
// The reference is Bambu Handy's 3D Preview: the model sits ON THE BUILD PLATE, in colour, turnable by touch, with a colour
// picker.

// MARK: - The plate

/// A build plate to draw, in millimetres. Only ever made from a size somebody MEASURED or PUBLISHED.
struct PlateSpec: Equatable {
    enum Source: String, Equatable {
        /// The printer reported its own travel limits.
        case printer
        /// OrcaSlicer's printable area for this printer, recorded in the hub's catalogue.
        case catalogue
        /// The bed the sliced file itself declares (`printable_area` in its config block): the plate it was made for.
        case slice
    }
    let width: Double
    let depth: Double
    let source: Source

    var sentence: String {
        let size = "\(PlateSizing.mm(width)) \u{00D7} \(PlateSizing.mm(depth)) mm"
        switch source {
        case .printer: return "Bed \(size), as the printer reports it."
        case .catalogue: return "Bed \(size), from OrcaSlicer's profile for this printer."
        case .slice: return "Bed \(size), as the slice declares it."
        }
    }
}

/// What the viewer knows about the plate. There is no "default plate": an unknown bed is drawn as no plate at all.
enum BedKnowledge: Equatable {
    case loading
    case known(PlateSpec)
    case unknown(String)
    /// Nothing says which printer this is for, so none is drawn until the customer says.
    case needsPrinter

    var plate: PlateSpec? { if case .known(let p) = self { return p }; return nil }
}

/// What to do about the plate right now. Kept as a decision so the viewer neither flashes "add a printer" while the
/// printer list is still arriving, nor spins forever when there is none.
enum BedLookup: Equatable {
    case wait
    case noPrinter
    /// Printers exist but none is chosen: ask, do not guess.
    case choosePrinter
    case ask(String)

    static func plan(printerId: String?, printersLoading: Bool, printerCount: Int = 0) -> BedLookup {
        if let id = printerId { return .ask(id) }
        if printersLoading { return .wait }
        return printerCount == 0 ? .noPrinter : .choosePrinter
    }
}

/// Can the chosen printer print what the model needs? A plate is a claim about where the model will be printed, so a
/// printer that cannot print it is said so in a sentence, on the viewer, rather than left to be found out later.
enum PrinterFit {
    /// How many colours the printer can print at once: the filament slots the hub reports for it. nil when the hub
    /// reports none, which is "not known", never "one".
    static func colourCapacity(_ p: Printer) -> Int? { p.materials.isEmpty ? nil : p.materials.count }

    /// Colours the model uses: its distinct file colours when it is coloured, otherwise one.
    static func coloursNeeded(_ m: ModelPreview3MF) -> Int { m.coloured ? max(m.colours.count, 1) : 1 }

    enum Verdict: Equatable {
        case ok
        case tooManyColours(needed: Int, have: Int, printer: String)
        case unknown
    }

    static func verdict(needed: Int, printer: Printer?) -> Verdict {
        guard let p = printer, let have = colourCapacity(p) else { return .unknown }
        return needed > have ? .tooManyColours(needed: needed, have: have, printer: p.name) : .ok
    }

    static func sentence(_ v: Verdict) -> String? {
        guard case .tooManyColours(let n, let have, let name) = v else { return nil }
        return "This model uses \(n) colours. The \(name) prints \(have == 1 ? "one" : String(have))."
    }

    /// Printers that can print it first, then ones that cannot be judged, then ones that cannot. Stable within each.
    static func ordered(needed: Int, printers: [Printer]) -> [Printer] {
        func rank(_ p: Printer) -> Int {
            switch verdict(needed: needed, printer: p) { case .ok: return 0; case .unknown: return 1; case .tooManyColours: return 2 }
        }
        return printers.enumerated().sorted { (rank($0.element), $0.offset) < (rank($1.element), $1.offset) }.map(\.element)
    }
}

enum PlateSizing {
    static let unknownSentence = "This printer's bed size isn't recorded, so the plate can't be drawn to scale."

    /// Anything not a real positive size, from either a hub that said `known: false` or one that sent nonsense, is
    /// UNKNOWN. A zero or negative plate drawn at "true scale" would be a lie with a number on it.
    static func knowledge(from bed: BedSize) -> BedKnowledge {
        guard bed.known, let w = bed.width, let d = bed.depth, w.isFinite, d.isFinite, w >= 50, d >= 50, w <= 2000, d <= 2000 else {
            return .unknown(bed.reason ?? unknownSentence)
        }
        return .known(PlateSpec(width: w, depth: d, source: bed.source == "printer" ? .printer : .catalogue))
    }

    /// "256" not "256.0", "225.5" stays.
    static func mm(_ v: Double) -> String {
        v == v.rounded() ? String(Int(v)) : String(format: "%.1f", v)
    }
}

// MARK: - Model size, and whether it fits

struct ModelExtent: Equatable {
    var width: Double      // X
    var depth: Double      // Y
    var height: Double     // Z
    var minX: Double, minY: Double, minZ: Double

    var centreX: Double { minX + width / 2 }
    var centreY: Double { minY + depth / 2 }

    /// From the hub's own bounds when it sent usable ones, otherwise by reading the vertices. nil when the model has
    /// no usable vertex, in which case nothing is claimed about its size.
    static func of(_ m: ModelPreview3MF) -> ModelExtent? {
        if let b = m.bounds, b.min.count == 3, b.max.count == 3,
           (b.min + b.max).allSatisfy({ $0.isFinite }), zip(b.min, b.max).allSatisfy({ $0 <= $1 }) {
            return ModelExtent(width: b.max[0] - b.min[0], depth: b.max[1] - b.min[1], height: b.max[2] - b.min[2],
                               minX: b.min[0], minY: b.min[1], minZ: b.min[2])
        }
        var lo = SIMD3<Float>(repeating: .infinity), hi = SIMD3<Float>(repeating: -.infinity)
        var any = false
        for part in m.parts {
            let data = part.vertices
            guard part.vertexCount > 0, data.count == part.vertexCount * 12 else { continue }
            data.withUnsafeBytes { raw in
                for i in 0..<part.vertexCount {
                    let v = SIMD3<Float>(raw.loadUnaligned(fromByteOffset: i * 12, as: Float.self),
                                         raw.loadUnaligned(fromByteOffset: i * 12 + 4, as: Float.self),
                                         raw.loadUnaligned(fromByteOffset: i * 12 + 8, as: Float.self))
                    guard v.x.isFinite, v.y.isFinite, v.z.isFinite else { continue }
                    lo = simd_min(lo, v); hi = simd_max(hi, v); any = true
                }
            }
        }
        guard any else { return nil }
        return ModelExtent(width: Double(hi.x - lo.x), depth: Double(hi.y - lo.y), height: Double(hi.z - lo.z),
                           minX: Double(lo.x), minY: Double(lo.y), minZ: Double(lo.z))
    }
}

/// Does the model's footprint fit on the plate? Height is NOT judged: the bed gives width and depth, and the
/// build height is not something the hub reports, so claiming a height verdict would be inventing one.
enum ModelFit: Equatable {
    case fits
    /// It fits only turned a quarter turn, and the viewer DRAWS it turned, so the picture and this verdict agree.
    case fitsTurned
    /// The model is wider or deeper than the plate in BOTH orientations.
    case tooBig(modelWidth: Double, modelDepth: Double)
    /// No plate size, or no model size: no verdict.
    case unknown

    static let tolerance = 0.5   // mm: a 256.0 mm part on a 256 mm bed is a fit, not a failure of rounding

    static func decide(model: ModelExtent?, plate: PlateSpec?) -> ModelFit {
        guard let m = model, let p = plate else { return .unknown }
        let straight = m.width <= p.width + tolerance && m.depth <= p.depth + tolerance
        // A slicer may turn a part a quarter turn on the plate, so a 300 x 200 part fits a 350 x 250 bed.
        let turned = m.depth <= p.width + tolerance && m.width <= p.depth + tolerance
        if straight { return .fits }
        return turned ? .fitsTurned : .tooBig(modelWidth: m.width, modelDepth: m.depth)
    }

    /// Said under the picture when the model has been turned to fit.
    var turnedSentence: String? { self == .fitsTurned ? "Shown turned a quarter turn so it fits the bed." : nil }

    func sentence(plate: PlateSpec?) -> String? {
        guard case .tooBig(let w, let d) = self, let p = plate else { return nil }
        return "This model is \(PlateSizing.mm(w.rounded())) \u{00D7} \(PlateSizing.mm(d.rounded())) mm, which does not fit a "
            + "\(PlateSizing.mm(p.width)) \u{00D7} \(PlateSizing.mm(p.depth)) mm bed."
    }
}

// MARK: - Colour

struct Swatch: Equatable, Identifiable {
    let hex: String          // "#RRGGBB"
    let name: String
    var id: String { hex }
}

enum ColourChoices {
    /// "#RRGGBB" upper-case, or nil. Accepts a missing "#" and a trailing alpha pair (the printers send both).
    static func normalise(_ raw: String?) -> String? {
        guard var s = raw?.trimmingCharacters(in: .whitespaces), !s.isEmpty else { return nil }
        if s.hasPrefix("#") { s.removeFirst() }
        guard s.count == 6 || s.count == 8, s.allSatisfy({ $0.isHexDigit }) else { return nil }
        return "#" + s.prefix(6).uppercased()
    }

    /// What the chosen printer reports loaded, first. Only slots with a real colour; one swatch per distinct colour,
    /// in slot order; named by the material's own name or type, never invented.
    static func loaded(from materials: [Printer.Material]) -> [Swatch] {
        var seen = Set<String>(), out: [Swatch] = []
        for m in materials {
            guard let hex = normalise(m.colourHex), seen.insert(hex).inserted else { continue }
            let label = [m.name, m.type].compactMap { $0 }.first { !$0.trimmingCharacters(in: .whitespaces).isEmpty }
            out.append(Swatch(hex: hex, name: label ?? "Loaded filament"))
        }
        return out
    }

    static let palette: [Swatch] = [
        ("#FFFFFF", "White"), ("#D9D9D9", "Light grey"), ("#808080", "Grey"), ("#1A1A1A", "Black"),
        ("#E53935", "Red"), ("#FF7043", "Orange"), ("#FDD835", "Yellow"), ("#7CB342", "Green"),
        ("#00897B", "Teal"), ("#29B6F6", "Sky blue"), ("#1E5BD8", "Blue"), ("#6A3FC6", "Purple"),
        ("#EC407A", "Pink"), ("#8D6E63", "Brown"), ("#D7B98E", "Wood"), ("#C0A060", "Gold"),
    ].map { Swatch(hex: $0.0, name: $0.1) }

    /// Loaded filaments first, then the general palette with anything already offered left out.
    static func offered(materials: [Printer.Material]) -> (loaded: [Swatch], palette: [Swatch]) {
        let l = loaded(from: materials)
        let have = Set(l.map(\.hex))
        return (l, palette.filter { !have.contains($0.hex) })
    }

    /// One name per part: "Whole model" when there is only one, otherwise "Colour N" with the file's own colour.
    static func partLabels(_ m: ModelPreview3MF) -> [String] {
        if m.parts.count == 1 { return ["Whole model"] }
        return m.parts.enumerated().map { i, p in
            let c = normalise(p.colour)
            return c.map { "Part \(i + 1) (\($0))" } ?? "Part \(i + 1)"
        }
    }
}

/// The customer's recolouring of the preview. It changes what is DRAWN and nothing else: the file, the slice and the
/// print are untouched, and the viewer says so.
struct ColourEdit: Equatable {
    private(set) var overrides: [Int: String] = [:]

    var isChanged: Bool { !overrides.isEmpty }

    mutating func set(part: Int, hex: String) {
        guard part >= 0, let h = ColourChoices.normalise(hex) else { return }
        overrides[part] = h
    }

    /// Back to the file's own colours.
    mutating func reset() { overrides = [:] }

    /// The colour to draw for each part: the customer's choice, else the default for that part
    /// (`ViewerColourDefault`), else the file's own, else nil (the plain material).
    func resolved(fileColours: [String?], defaults: [String?]? = nil) -> [String?] {
        fileColours.enumerated().map { i, c in
            overrides[i] ?? (defaults.flatMap { i < $0.count ? $0[i] : nil }) ?? ColourChoices.normalise(c)
        }
    }
}

// MARK: - Camera

/// An orbit camera: a point it looks at, a distance, and two angles. Pure arithmetic, so it can be tested; the view
/// feeds it gestures and copies `position` onto a SceneKit node.
///
/// Scene axes are SceneKit's: Y up, the plate lies in X/Z, the FRONT of the printer faces +Z (toward the default
/// camera).
struct ViewerCamera: Equatable {
    var target: SIMD3<Float>
    var distance: Float
    /// Radians. 0 looks from +Z; positive turns the camera toward +X.
    var yaw: Float
    /// Radians above the plate; below zero looks from underneath. Clamped just short of straight up and straight down, so
    /// the view never flips over either pole.
    var pitch: Float

    static let fieldOfView: Float = 40            // degrees, vertical
    static let minPitch: Float = -1.50
    static let maxPitch: Float = 1.50
    static let orbitSpeed: Float = 0.008          // radians per point dragged

    /// How solid the plate is drawn: faint once the camera is under its top surface, so the model can be seen through it.
    static func plateOpacity(cameraHeight: Float) -> Float { cameraHeight < 0 ? 0.12 : 1 }

    /// The first view: three-quarters from the front, high enough to read the plate.
    static func framing(radius: Float) -> ViewerCamera {
        let r = max(radius, 1)
        let half = fieldOfView * .pi / 360
        return ViewerCamera(target: .zero, distance: r / sin(half) * 1.05, yaw: 0.6, pitch: 0.55)
    }

    /// How close and how far the camera may go, for the scene it frames.
    static func distanceRange(radius: Float) -> ClosedRange<Float> {
        let r = max(radius, 1)
        return (r * 0.3)...(r * 8)
    }

    var position: SIMD3<Float> {
        target + distance * SIMD3<Float>(cos(pitch) * sin(yaw), sin(pitch), cos(pitch) * cos(yaw))
    }

    /// One finger dragged by (dx, dy) points. Dragging right turns the model to the right.
    mutating func orbit(dx: Float, dy: Float) {
        yaw -= dx * Self.orbitSpeed
        pitch = min(max(pitch + dy * Self.orbitSpeed, Self.minPitch), Self.maxPitch)
    }

    /// A pinch: `scale` above 1 moves in. Clamped to `range`.
    mutating func zoom(scale: Float, range: ClosedRange<Float>) {
        guard scale.isFinite, scale > 0 else { return }
        distance = min(max(distance / scale, range.lowerBound), range.upperBound)
    }

    /// Two fingers dragged by (dx, dy) points in a view `height` points tall. The point under the finger follows it.
    mutating func pan(dx: Float, dy: Float, viewHeight: Float) {
        guard viewHeight > 0 else { return }
        let forward = simd_normalize(target - position)
        let right = simd_normalize(simd_cross(forward, SIMD3<Float>(0, 1, 0)))
        let up = simd_cross(right, forward)
        let perPoint = 2 * distance * tan(Self.fieldOfView * .pi / 360) / viewHeight
        target += (-dx * right + dy * up) * perPoint
    }
}

enum PreviewNote {
    /// "Simplified preview..." when the hub cut a very detailed model down, nil otherwise.
    static func simplified(_ m: ModelPreview3MF) -> String? {
        guard let from = m.decimatedFrom, from > m.triangleCount else { return nil }
        let f = NumberFormatter(); f.numberStyle = .decimal
        let a = f.string(from: NSNumber(value: m.triangleCount)) ?? "\(m.triangleCount)"
        let b = f.string(from: NSNumber(value: from)) ?? "\(from)"
        return "Simplified preview: showing \(a) of \(b) triangles. Full detail is kept for printing."
    }
}

// MARK: - Which file, where

/// Where a model's bytes are. Hub-held files are read by the hub, so nothing is sent from the phone and the relay can
/// carry them.
enum ModelSource: Equatable, Identifiable {
    /// A file on the hub's Mac: a Library model, a file picked in the Mac browser, a prepared 3MF.
    case hubPath(String, name: String)
    /// The model behind a prepared (sliced) file, which is itself G-code and holds no model.
    case adaptJob(String, name: String)
    /// A file on this phone.
    case localFile(URL)

    var id: String {
        switch self {
        case .hubPath(let p, _): return "path:" + p
        case .adaptJob(let j, _): return "job:" + j
        case .localFile(let u): return "local:" + u.path
        }
    }

    /// The hub path, for a file that is one.
    var hubPathValue: String? { if case .hubPath(let p, _) = self { return p }; return nil }

    var name: String {
        switch self {
        case .hubPath(_, let n), .adaptJob(_, let n): return n
        case .localFile(let u): return u.lastPathComponent
        }
    }
}

/// A request to open the viewer, for `.sheet(item:)`.
struct ModelViewRequest: Identifiable, Equatable {
    let source: ModelSource
    /// The printer the file was made or queued for, whose plate is drawn first.
    var printerId: String? = nil
    /// When the Library file this was matched to was last changed. Only a print's own detail screen sets it, to decide whether
    /// the file can still be what the print was made from (see `LayerSource.canStandForThePrint`).
    var libraryUpdatedAt: Date? = nil
    /// The print this model was made into, when there is one: the viewer asks the hub where every copy sits on the plate and
    /// draws them all (`PlateLayout`). nil for a model opened on its own.
    var plate: PlateRef? = nil
    /// The slicer plate of a multi-plate 3MF to open on (the model page's chosen plate); nil = the viewer's own choice.
    var slicerPlate: Int? = nil
    var id: String { source.id }
}

/// A MULTI-PLATE 3MF IN THE VIEWER AND ON THE MODEL PAGE. a 10-plate MakerWorld nutcracker: every plate's parts were measured and
/// drawn as ONE model ("1413 x 1035 x 157 mm", strewn round one bed, "does not fit a 502 x 505 bed"). A plate is what a slicer
/// prints, so a file of several plates is shown a plate at a time, each with its own size.
enum ViewerPlates {
    /// The plate to move to once a reply has arrived, or nil to stay: a file of two or more plates drawn whole, that he did not
    /// ask to see whole, opens on its BIGGEST plate.
    static func opening(model: ModelPreview3MF?, chosen: Int?, wantsWholeFile: Bool) -> Int? {
        guard chosen == nil, !wantsWholeFile, let m = model, m.plate == nil, let plates = m.plates, plates.count >= 2 else { return nil }
        return biggest(plates)
    }

    /// The plate a multi-plate file opens on: the one whose contents take the most room (width × depth × height), first on a
    /// tie. Plate 1 of the nutcracker is eight dowel pegs; opening there showed the least of the model.
    static func biggest(_ plates: [ModelPreview3MF.Plate]) -> Int? {
        func room(_ p: ModelPreview3MF.Plate) -> Double { p.sizeMm.count == 3 ? p.sizeMm.reduce(1, *) : 0 }
        var best: ModelPreview3MF.Plate?
        for p in plates where best == nil || room(p) > room(best!) { best = p }
        return best?.plate
    }

    /// "Plate 3", or "Plate 10 · Internal Support" when the designer named it.
    static func title(_ p: ModelPreview3MF.Plate) -> String {
        if let n = p.name?.trimmingCharacters(in: .whitespacesAndNewlines), !n.isEmpty { return "Plate \(p.plate) \u{00B7} \(n)" }
        return "Plate \(p.plate)"
    }

    /// "95 × 171 × 72 mm".
    static func size(_ p: ModelPreview3MF.Plate) -> String? {
        guard p.sizeMm.count == 3 else { return nil }
        return p.sizeMm.map { String(Int($0.rounded())) }.joined(separator: " \u{00D7} ") + " mm"
    }
}

/// Finding the Library model a printed or queued file came from, by its name. G-code on a printer or in the history
/// carries no path back to a model, so the only honest link is the name, and a name that does not match one model
/// exactly links to NOTHING rather than to a guess.
enum LibraryMatch {
    static func key(_ fileName: String) -> String {
        var s = fileName.lowercased()
        for ext in [".gcode.3mf", ".gcode", ".gco", ".gc", ".3mf", ".stl"] where s.hasSuffix(ext) { s.removeLast(ext.count); break }
        return s.filter { $0.isLetter || $0.isNumber }
    }

    /// SLICING SUFFIXES. A slicer or a print farm names the G-code after the model plus what it was sliced for:
    /// `Saxon_Helmet_120pct_SV08Max_PLA_0.2_17h` is the Library's `Saxon_Helmet`. Only tokens that are plainly about the
    /// SLICE are dropped, and only from the END of the name, so a word that is part of the model's own name (`Helmet_Small`,
    /// `Cube_2`) is never touched.
    static func isSlicingToken(_ raw: String) -> Bool {
        let t = raw.lowercased()
        if t.isEmpty { return false }
        if slicingWords.contains(t) { return true }
        // 17h, 947g, 6h49m, 45m, 120pct, 120%, 0.2mm, 0.2 (a layer height: a decimal, never a bare integer like "2").
        return t.range(of: #"^(\d+h(\d+m)?|\d+m|\d+g|\d+pct|\d+%|\d+(\.\d+)?mm|\d+\.\d+)$"#, options: .regularExpression) != nil
    }

    private static let slicingWords: Set<String> = [
        "sv08", "sv08max", "sv08m", "u1", "snapmakeru1", "a1", "a1mini", "x1c", "x1", "p1s", "p1p", "mk4", "mk3", "ender3", "voron",
        "pla", "petg", "abs", "asa", "tpu", "pa", "pc", "pacf", "plaplus", "plapro",
        "strong", "standard", "fast", "draft", "quality", "fine", "balanced", "sliced",
    ]

    /// The name's key with its trailing slicing tokens dropped. Equal to `key` when nothing is dropped, or when dropping would
    /// leave fewer than three characters (then it is not a model name any more and nothing links on it).
    static func stemKey(_ fileName: String) -> String {
        var base = fileName.lowercased()
        for ext in [".gcode.3mf", ".gcode", ".gco", ".gc", ".3mf", ".stl"] where base.hasSuffix(ext) { base.removeLast(ext.count); break }
        var tokens = base.split(whereSeparator: { $0 == "_" || $0 == "-" || $0 == " " }).map(String.init)
        while tokens.count > 1, let last = tokens.last, isSlicingToken(last) { tokens.removeLast() }
        let stem = tokens.joined().filter { $0.isLetter || $0.isNumber }
        return stem.count >= 3 ? stem : key(fileName)
    }

    /// EXACT NAME FIRST, as before. Only when that finds nothing, the print's name without its slicing suffixes against each
    /// model's own name (also without theirs). Still unique-or-nothing: two Library models of that name link to NOTHING.
    static func find(file: String, in items: [LibraryItem]) -> LibraryItem? {
        let k = key(file)
        guard !k.isEmpty else { return nil }
        let models = items.filter { !$0.isProject && !$0.isBookmark && $0.path != nil }
        let exact = models.filter { key($0.name) == k }
        if exact.count == 1 { return exact[0] }
        if exact.count > 1 { return nil }
        let s = stemKey(file)
        guard s != k else { return nil }
        let loose = models.filter { key($0.name) == s || stemKey($0.name) == s }
        return loose.count == 1 ? loose[0] : nil
    }
}

/// THE ONE DECISION: DOES THIS PRINT OR FILE HAVE A MODEL TO LOOK AT, AND WHICH. Every surface a print appears on (a running
/// row, a paused row, a finished row, an unreported row, a queued entry, a "ready to start" card, Print details) asks THIS, so
/// the "3D view" button cannot be on one of them and missing from its twin. The order is fixed:
///  1. the model the HUB linked to this print (`files.source`): it knows which 3MF made the G-code, so it is not a guess;
///  2. the Library model of the same name (always available);
///  3. the model behind a prepared file (`adaptJob`) while the hub still keeps it;
///  4. nothing.
/// A name never overrules the hub's link, and a missing link never hides a name match.
enum ModelAccess {
    static func request(file: String, library: [LibraryItem], adaptJob: String? = nil,
                        printerId: String? = nil, files: PrintFiles? = nil) -> ModelViewRequest? {
        if let linked = linked(files: files, printerId: printerId, file: file) { return linked }
        if let m = LibraryMatch.find(file: file, in: library), let path = m.path {
            return ModelViewRequest(source: .hubPath(path, name: m.name), printerId: printerId, libraryUpdatedAt: m.updatedAt,
                                    plate: plateRef(file: file, printerId: printerId))
        }
        if let job = adaptJob, !job.isEmpty {
            return ModelViewRequest(source: .adaptJob(job, name: file), printerId: printerId)
        }
        return nil
    }

    /// Only a print's G-code (on a printer) has a plate of copies to ask about; a model file is already what it is.
    static func plateRef(file: String, printerId: String?, startedAt: Date? = nil) -> PlateRef? {
        // A running row names its file without an extension, so only a MODEL file (3MF, STL) is ruled out.
        guard let printerId, !printerId.isEmpty, !file.isEmpty, JobsLogic.kind(ofFile: file) == nil || JobsLogic.kind(ofFile: file) == "gcode"
        else { return nil }
        return PlateRef(printerId: printerId, file: file, startedAt: startedAt)
    }

    /// Only the hub's link, for a screen that is told about a link AFTER it opened (Print details while the hub is still
    /// fetching). Nil when the hub linked no model. The name shown is the model's own file name.
    static func linked(files: PrintFiles?, printerId: String? = nil, file: String? = nil) -> ModelViewRequest? {
        guard let s = files?.source, !s.path.isEmpty else { return nil }
        let name = [s.file, s.name].compactMap { $0 }.first { !$0.isEmpty } ?? (s.path as NSString).lastPathComponent
        return ModelViewRequest(source: .hubPath(s.path, name: name), printerId: printerId,
                                plate: file.flatMap { plateRef(file: $0, printerId: printerId) })
    }
}

// MARK: - Reading an STL on the phone

/// A local STL (from Files or iCloud) turned into the same shape the hub sends, so one viewer draws everything.
///
/// A DETAILED STL IS SIMPLIFIED, NEVER REFUSED (of a viewer that refused a model for having too many triangles). Past `previewTarget`
/// triangles the phone does what the hub does (hub/printerpilot_hub/preview3mf.py, `_decimate`): vertex clustering on a grid whose
/// cell size is found by binary search on a fixed-seed sample, so the result lands near the target. It reads a binary STL straight out
/// of the mapped file, so a big one costs the clustering's memory, not a copy of every triangle. The file is only read.
enum STLReader {
    enum Failure: Error, Equatable { case notAnSTL, empty }

    /// FULL DETAIL up to the hub's `FULL_DETAIL_TRIANGLES` (it was 150,000, the hub's old phone preview): a phone draws a
    /// million triangles comfortably, so a model is simplified only when it is past this.
    static let previewTarget = 3_000_000

    typealias Tri = (SIMD3<Float>, SIMD3<Float>, SIMD3<Float>)

    static func parse(_ data: Data, target: Int = previewTarget) throws -> ModelPreview3MF {
        if data.count >= 84 {
            let n = Int(data.withUnsafeBytes { $0.loadUnaligned(fromByteOffset: 80, as: UInt32.self) })
            if data.count == 84 + 50 * n {
                if n == 0 { throw Failure.empty }
                return try data.withUnsafeBytes { raw in
                    func v(_ o: Int) -> SIMD3<Float> {
                        SIMD3(raw.loadUnaligned(fromByteOffset: o, as: Float.self),
                              raw.loadUnaligned(fromByteOffset: o + 4, as: Float.self),
                              raw.loadUnaligned(fromByteOffset: o + 8, as: Float.self))
                    }
                    return try make(count: n, target: target) { i in let b = 84 + 50 * i; return (v(b + 12), v(b + 24), v(b + 36)) }
                }
            }
        }
        guard let text = String(data: data, encoding: .utf8) ?? String(data: data, encoding: .isoLatin1),
              text.drop(while: { $0.isWhitespace }).lowercased().hasPrefix("solid") else { throw Failure.notAnSTL }
        var verts: [SIMD3<Float>] = []
        for line in text.split(whereSeparator: \.isNewline) {
            let f = line.split(whereSeparator: { $0 == " " || $0 == "\t" })
            guard f.count == 4, f[0].lowercased() == "vertex", let x = Float(f[1]), let y = Float(f[2]), let z = Float(f[3]) else { continue }
            verts.append([x, y, z])
        }
        guard verts.count >= 3, verts.count % 3 == 0 else { throw Failure.empty }
        return try make(count: verts.count / 3, target: target) { i in (verts[3 * i], verts[3 * i + 1], verts[3 * i + 2]) }
    }

    /// `n` triangles, as they are, or simplified to about `target` when there are more.
    private static func make(count n: Int, target: Int, _ tri: (Int) -> Tri) throws -> ModelPreview3MF {
        if n <= target { return try build((0..<n).map(tri)) }
        var lo = SIMD3<Float>(repeating: .infinity), hi = SIMD3<Float>(repeating: -.infinity)
        for i in 0..<n {
            let t = tri(i)
            for v in [t.0, t.1, t.2] {
                guard v.x.isFinite, v.y.isFinite, v.z.isFinite else { throw Failure.notAnSTL }
                lo = simd_min(lo, v); hi = simd_max(hi, v)
            }
        }
        let cell = cellSize(count: n, target: target, lo: lo, hi: hi, tri)
        var m = try build(cluster(count: n, cell: cell, lo: lo, tri))
        // The WHOLE model's extent, as the hub reports it: the plate-fit verdict must not depend on what was dropped.
        m.bounds = .init(min: [Double(lo.x), Double(lo.y), Double(lo.z)], max: [Double(hi.x), Double(hi.y), Double(hi.z)])
        m.decimatedFrom = n
        return m
    }

    private struct Cell: Hashable { let x: Int32, y: Int32, z: Int32 }
    private struct Face: Hashable { let a: Cell, b: Cell, c: Cell }

    private static func cell(_ v: SIMD3<Float>, _ lo: SIMD3<Float>, _ inv: Float) -> Cell {
        let k = (v - lo) * inv
        return Cell(x: Int32(k.x), y: Int32(k.y), z: Int32(k.z))
    }

    /// The cell size that leaves about `target` triangles, by binary search on a fixed-seed random sample (a regular
    /// stride can land on one kind of triangle only; the hub found that on a slab of two-triangle squares).
    private static func cellSize(count n: Int, target: Int, lo: SIMD3<Float>, hi: SIMD3<Float>, _ tri: (Int) -> Tri) -> Float {
        var rng = SplitMix(seed: 7)
        let sample = (0..<min(n, 20_000)).map { _ in tri(Int(rng.next() % UInt64(n))) }
        let scale = Float(n) / Float(sample.count)
        let diag = max(hi.x - lo.x, hi.y - lo.y, hi.z - lo.z, 1e-6)
        var low = diag / 4000, high = diag / 2
        for _ in 0..<18 {
            let mid = (low * high).squareRoot(), inv = 1 / mid
            let alive = sample.reduce(0) { acc, t in
                let a = cell(t.0, lo, inv), b = cell(t.1, lo, inv), c = cell(t.2, lo, inv)
                return acc + (a != b && b != c && a != c ? 1 : 0)
            }
            if Float(alive) * scale > Float(target) { low = mid } else { high = mid }
        }
        return high
    }

    /// Every vertex snapped to its cell, each cell one vertex at the mean of its members; triangles that collapse or
    /// repeat are dropped.
    private static func cluster(count n: Int, cell size: Float, lo: SIMD3<Float>, _ tri: (Int) -> Tri) -> [Tri] {
        let inv = 1 / size
        var sums: [Cell: SIMD4<Double>] = [:]
        var faces: [Face] = []
        var seen = Set<Face>()
        for i in 0..<n {
            let t = tri(i)
            let ks = [t.0, t.1, t.2].map { v -> Cell in
                let k = cell(v, lo, inv)
                sums[k, default: .zero] += SIMD4(Double(v.x), Double(v.y), Double(v.z), 1)
                return k
            }
            guard ks[0] != ks[1], ks[1] != ks[2], ks[0] != ks[2] else { continue }
            let f = Face(a: ks[0], b: ks[1], c: ks[2])
            let sorted = ks.sorted { ($0.x, $0.y, $0.z) < ($1.x, $1.y, $1.z) }
            if seen.insert(Face(a: sorted[0], b: sorted[1], c: sorted[2])).inserted { faces.append(f) }
        }
        func mean(_ k: Cell) -> SIMD3<Float> {
            let s = sums[k]!
            return SIMD3(Float(s.x / s.w), Float(s.y / s.w), Float(s.z / s.w))
        }
        return faces.map { (mean($0.a), mean($0.b), mean($0.c)) }
    }

    /// A small deterministic generator, so the same file always simplifies the same way.
    private struct SplitMix {
        var state: UInt64
        init(seed: UInt64) { state = seed }
        mutating func next() -> UInt64 {
            state &+= 0x9E37_79B9_7F4A_7C15
            var z = state
            z = (z ^ (z >> 30)) &* 0xBF58_476D_1CE4_E5B9
            z = (z ^ (z >> 27)) &* 0x94D0_49BB_1331_11EB
            return z ^ (z >> 31)
        }
    }

    private struct Key: Hashable { let x: UInt32, y: UInt32, z: UInt32 }

    private static func build(_ tris: [Tri]) throws -> ModelPreview3MF {
        var index: [Key: UInt32] = [:]
        var verts = Data(), idx = Data()
        var lo = SIMD3<Float>(repeating: .infinity), hi = SIMD3<Float>(repeating: -.infinity)
        func add(_ v: SIMD3<Float>) throws {
            guard v.x.isFinite, v.y.isFinite, v.z.isFinite else { throw Failure.notAnSTL }
            let k = Key(x: v.x.bitPattern, y: v.y.bitPattern, z: v.z.bitPattern)
            var i = index[k]
            if i == nil {
                i = UInt32(index.count); index[k] = i
                for c in [v.x, v.y, v.z] { var b = c.bitPattern.littleEndian; withUnsafeBytes(of: &b) { verts.append(contentsOf: $0) } }
                lo = simd_min(lo, v); hi = simd_max(hi, v)
            }
            var b = i!.littleEndian
            withUnsafeBytes(of: &b) { idx.append(contentsOf: $0) }
        }
        for t in tris { try add(t.0); try add(t.1); try add(t.2) }
        let part = ModelPreview3MF.Part(colour: nil, vertexCount: index.count, triangleCount: tris.count,
                                        vertices: verts, indices: idx)
        return ModelPreview3MF(coloured: false, colours: [], triangleCount: tris.count, parts: [part],
                               bounds: .init(min: [Double(lo.x), Double(lo.y), Double(lo.z)],
                                             max: [Double(hi.x), Double(hi.y), Double(hi.z)]))
    }

    static func sentence(_ f: Failure) -> String {
        switch f {
        case .notAnSTL: return "This file is not an STL the app can read."
        case .empty: return "This STL has no triangles in it."
        }
    }
}
