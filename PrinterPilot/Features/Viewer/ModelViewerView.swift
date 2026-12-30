import SwiftUI
import SceneKit
import UIKit

// THE MODEL, ON THE BUILD PLATE.
//
// With a screenshot of Bambu Handy's 3D Preview as the specification: the model sits on a properly drawn plate, "Show the plate"
// top left, zoom and rotate by touch, the model in colour, and a colour picker that offers the printer's loaded filaments first.
//
// One viewer, used from every place a model or file is named (Library, Open a file, prepared files, the queue, history,
// the adapt result). It reads files through the HUB (`POST /v1/preview/model`) so nothing needs to be sent from the phone
// and the relay can carry it; only a 3MF that lives on the phone itself needs a direct connection, and the viewer says so.

@MainActor
final class ModelViewerModel: ObservableObject {
    enum Load: Equatable {
        case loading
        case unavailable(String)
        case ready(ModelPreview3MF)
    }

    @Published private(set) var load: Load = .loading
    /// The shown model's parts, smooth-shaded OFF the main thread before the model is published, one per part (nil = unusable).
    @Published private(set) var meshes: [ShadedMesh?] = []
    /// 0...1 while the model is arriving in pieces, nil otherwise. The spinner shows it as a bar.
    @Published private(set) var loadProgress: Double?
    @Published private(set) var bed: BedKnowledge = .loading
    @Published var printerId: String?
    @Published var showPlate = true
    @Published var edit = ColourEdit()
    /// Where every copy of a multi-copy print sits, once the hub has said (nil until then, and for any print of one object).
    @Published private(set) var layout: PlateLayout?
    /// False from the moment a print's plate is asked for until the hub has answered (or been asked enough times). A viewer
    /// opened from a print draws nothing until then, so it never flashes ONE model and then sixteen.
    @Published private(set) var layoutSettled = false
    /// Said when the print's plate could not be had: the one model is then drawn with this sentence, not offered as a file to edit.
    @Published private(set) var layoutNote: String?
    static let layoutRetryPauses: [UInt64] = [700_000_000, 1_500_000_000, 3_000_000_000]

    var model: ModelPreview3MF? { if case .ready(let m) = load { return m }; return nil }
    var fit: ModelFit { ModelFit.decide(model: model.flatMap(ModelExtent.of), plate: bed.plate) }

    /// `keepingWhatIsShown`: the plate is being redrawn after the customer asked for copies, so the old picture (and the controls
    /// drawn over it, the copies stepper among them) stays until the new one is ready, instead of flashing to a spinner.
    func loadModel(_ source: ModelSource, hub: HubAPI?, keepingWhatIsShown: Bool = false, plate: Int? = nil) async {
        if !(keepingWhatIsShown && model != nil) { load = .loading; meshes = [] }
        if !keepingWhatIsShown { edit.reset() }
        loadProgress = nil
        switch source {
        case .hubPath(let path, _):
            // `plate`: ONE slicer plate of a multi-plate 3MF (`ViewerPlates`); nil = the whole file;
            // `PreviewModelRequest.openingPlate` = whichever plate the viewer opens on.
            await oneVersion(hub, plate: plate,
                             good: { hub, which, progress in try await hub.previewModelFull(path: path, adaptJob: nil, plate: which, progress: progress) },
                             fallback: { try await $0.previewModel(path: path, adaptJob: nil, plate: plate == PreviewModelRequest.openingPlate ? nil : plate) })
        case .adaptJob(let job, _):
            await oneVersion(hub, plate: nil,
                             good: { hub, _, progress in try await hub.previewModelFull(path: nil, adaptJob: job, progress: progress) },
                             fallback: { try await $0.previewModel(path: nil, adaptJob: job) })
        case .localFile(let url):
            switch url.pathExtension.lowercased() {
            case "3mf":
                await ask(hub) { try await $0.preview3MF(fileURL: url) }
            case "stl":
                do {
                    let data = try Data(contentsOf: url, options: .mappedIfSafe)
                    let m = try await Task.detached { try STLReader.parse(data) }.value
                    await publish(m)
                } catch let f as STLReader.Failure {
                    load = .unavailable(STLReader.sentence(f))
                } catch {
                    load = .unavailable("The app could not read \(url.lastPathComponent).")
                }
            default:
                load = .unavailable("\(url.lastPathComponent) is not a 3MF or STL, so it can't be shown as a model yet.")
            }
        }
    }

    /// Shade the parts off the main thread, then show the model and its meshes together, so the scene is never built on the main
    /// thread from a million raw triangles.
    private func publish(_ m: ModelPreview3MF) async {
        if m.parts.isEmpty { load = .unavailable("There was nothing in this file to draw."); return }
        let shaded = await Task.detached(priority: .userInitiated) {
            m.parts.map { MeshShading.shade(positions: $0.vertices, indices: $0.indices, vertexCount: $0.vertexCount, triangleCount: $0.triangleCount) }
        }.value
        guard !Task.isCancelled else { return }
        meshes = shaded
        load = .ready(m)
    }

    /// ONE GOOD VERSION, SHOWN ONCE (a rough model, a blank flash, then the good one). The best the hub has is
    /// asked for first and is what appears. `fallback` (the small preview) is used only when that cannot be had: a hub or
    /// transport without it, or a download that failed; a blank viewer is never the answer.
    private func oneVersion(_ hub: HubAPI?, plate: Int?,
                            good: (HubAPI, Int?, @escaping @Sendable (Double) -> Void) async throws -> ModelPreview3MF?,
                            fallback: (HubAPI) async throws -> ModelPreview3MF) async {
        guard let hub else { load = .unavailable("Connect to your hub to see this model."); return }
        defer { loadProgress = nil }
        let box = ProgressBox { [weak self] v in Task { @MainActor in self?.loadProgress = v } }
        do {
            if var m = try await good(hub, plate, { box.report($0) }) {
                // A hub that does not know `open_plate` sent every plate at once: fetch the one to open on BEFORE showing.
                if plate == PreviewModelRequest.openingPlate,
                   let first = ViewerPlates.opening(model: m, chosen: nil, wantsWholeFile: false),
                   let one = try await good(hub, first, { box.report($0) }) {
                    m = one
                }
                guard !Task.isCancelled else { return }
                await publish(m)
                return
            }
        } catch is CancellationError {
            return
        } catch {
            // fall through: the small preview, or its own words about why there is none
        }
        guard !Task.isCancelled else { return }
        await ask(hub, fallback)
    }

    private func ask(_ hub: HubAPI?, _ call: (HubAPI) async throws -> ModelPreview3MF) async {
        guard let hub else { load = .unavailable("Connect to your hub to see this model."); return }
        do {
            await publish(try await call(hub))
        } catch is CancellationError {
            // the viewer moved on to another file; the newer load owns the state
        } catch {
            load = .unavailable(HubStore.describe(error))
        }
    }

    /// Ask the hub where each copy of this print sits. Any failure (an older hub, a print of one object, no answer) leaves the
    /// model drawn on its own, which is what the viewer always did; the copies are an improvement, never a requirement.
    func loadLayout(_ ref: PlateRef?, hub: HubAPI?, pauses: [UInt64] = ModelViewerModel.layoutRetryPauses) async {
        layout = nil; layoutNote = nil
        guard let ref else { layoutSettled = true; return }
        layoutSettled = false
        guard let hub else { layoutSettled = true; layoutNote = PlateCopiesNote.unavailable; return }
        // A failed or slow answer is asked again: one dropped request must not turn sixteen copies into one for this open.
        var attempt = 0
        while !Task.isCancelled {
            do {
                let l = try await hub.plateLayout(printerId: ref.printerId, file: ref.file, startedAt: ref.startedAt)
                guard !Task.isCancelled else { return }
                if l.drawsCopies { layout = l } else if l.available { layoutNote = nil } else { layoutNote = l.why }
                layoutSettled = true
                return
            } catch is CancellationError {
                return
            } catch HubError.notFound {                  // an older hub: the model on its own is the honest answer
                layoutSettled = true; return
            } catch {
                guard attempt < pauses.count else { layoutNote = PlateCopiesNote.unavailable; layoutSettled = true; return }
                try? await Task.sleep(nanoseconds: pauses[attempt]); attempt += 1
            }
        }
    }

    func noPrinter() { bed = .unknown("Add a printer to see the plate.") }
    func needsPrinter() { bed = .needsPrinter }

    /// The customer's own choice: used now, and remembered as the default for next time.
    func choose(_ id: String) {
        printerId = id
        UserDefaults.standard.set(id, forKey: ViewerPrinterChoice.rememberedKey)
    }

    func loadBed(_ id: String, hub: HubAPI?) async {
        guard let hub else { bed = .unknown(PlateSizing.unknownSentence); return }
        bed = .loading
        do { bed = PlateSizing.knowledge(from: try await hub.bedSize(printerId: id)) }
        catch HubError.notFound { bed = .unknown("This hub can't say how big the bed is yet. Update the hub to see the plate.") }
        catch is CancellationError { }
        catch { bed = .unknown(HubStore.describe(error)) }
    }
}

/// The spinner while the hub reads the model, and after a few seconds the reason for the wait; once the model is arriving
/// in pieces, a bar of how far it has got. A very detailed model
/// (2.3-million-triangle Macaroon) is simplified for the preview the first time it is opened, which takes seconds on
/// the Mac; after that the hub keeps the result and it opens at once. A bare spinner for that long reads as stuck.
struct ViewerLoading: View {
    static let slowAfter: Duration = .seconds(3)
    static let slowNote = "Still reading the model. A very detailed one is simplified for the preview the first time, which takes a little longer."
    var progress: Double? = nil
    @State private var slow = false

    var body: some View {
        VStack(spacing: 10) {
            ProgressView().tint(Theme.mark).accessibilityIdentifier("viewerLoading")
            if let progress {
                ProgressView(value: min(max(progress, 0), 1)).tint(Theme.mark).frame(width: 140)
                    .accessibilityIdentifier("viewerDownload")
            } else if slow {
                Text(Self.slowNote).font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
                    .padding(.horizontal, 24).accessibilityIdentifier("viewerSlowNote").uiProbe("viewerSlowNote")
            }
        }
        .task { if (try? await Task.sleep(for: Self.slowAfter)) != nil { slow = true } }
    }
}

struct ModelViewer: View {
    let source: ModelSource
    /// The printer whose plate to draw first (a prepared file knows which printer it was made for).
    var preferredPrinterId: String?
    /// nil fills the space it is given.
    var height: CGFloat?
    /// The slicer-settings and CAD buttons, drawn in every state (including "could not draw this") so a file whose preview
    /// failed still has its tools. On unless a caller that already offers them says otherwise.
    var showsFileTools = true
    /// The copies stepper and "Fill the plate". Off where the next step works on the ORIGINAL file (Prepare, before there is a
    /// prepared file), so the picture could never show something the next step then does not do.
    var showsCopies = true
    /// The one-line "Fits 36 on the SV08 Max ..." under the viewer. On wherever a model file is shown.
    var showsFits = true
    /// The print this model was made into: when it has several copies on the plate they are all drawn, in place.
    var plateOf: PlateRef? = nil
    /// The SLICER PLATE of a multi-plate 3MF to open on (1, 2, ...), as chosen on the model page; nil = the viewer's own choice
    /// (`ViewerPlates.opening`: the first plate of a file that has several).
    var slicerPlate: Int? = nil
    /// Told the hub path of each new plate with copies on it, so a caller that remembers things by path (a prepared file's
    /// slicer settings) can follow it.
    var onCopiesPlate: ((String) -> Void)?

    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @StateObject private var vm = ModelViewerModel()
    @StateObject private var copies: CopiesModel
    @State private var colouring = false
    /// The "Size vs. how many fit" sheet, made when it is opened (it starts asking the hub as soon as it appears).
    @State private var sizeModel: SizeTableModel?
    @State private var confirmed = false
    @State private var saved = ColourEdit()
    /// The colours Prepare already chose for this file on this printer (`file colour -> loaded colour`); empty for any other file.
    @State private var preparedColours: [String: String] = [:]
    /// The slicer plate drawn, for a multi-plate 3MF: nil = the whole file. See `ViewerPlates`.
    @State private var chosenPlate: Int?
    /// He tapped "All plates": a file of several plates is then NOT moved to its first plate when it loads.
    @State private var wantsWholeFile = false

    init(source: ModelSource, preferredPrinterId: String? = nil, height: CGFloat? = nil, showsFileTools: Bool = true,
         showsCopies: Bool = true, showsFits: Bool = true, plateOf: PlateRef? = nil, slicerPlate: Int? = nil,
         onCopiesPlate: ((String) -> Void)? = nil) {
        self.showsFits = showsFits
        self.plateOf = plateOf
        self.slicerPlate = slicerPlate
        _chosenPlate = State(initialValue: slicerPlate)
        self.source = source; self.preferredPrinterId = preferredPrinterId; self.height = height
        self.showsFileTools = showsFileTools; self.showsCopies = showsCopies; self.onCopiesPlate = onCopiesPlate
        _copies = StateObject(wrappedValue: CopiesModel(source: source))
    }

    /// The file on screen and the file the tools open: the plate with the copies on it once there are some.
    private var shown: ModelSource { copies.effective }
    /// A print with several copies on its plate is drawn AS SLICED: nothing to add copies to, no "how many fit" question.
    private var drawsPlateCopies: Bool { vm.layout?.drawsCopies == true }
    /// Opened from a PRINT: it shows that print as sliced, never the editor for the model file's copies (that belongs to Make).
    private var isPrintView: Bool { plateOf != nil }
    /// A file of several slicer plates: the copies counter refuses it by design (it will not guess which plate to multiply), so
    /// Copies, Fill the plate and the "how many fit" line are not offered for it; the plate picker is.
    private var isMultiPlate: Bool { (vm.model?.plates?.count ?? 0) >= 2 }
    private var copiesOffered: Bool { (showsFileTools || onCopiesPlate != nil) && showsCopies && copies.isAvailable && !drawsPlateCopies && !isPrintView && !isMultiPlate }

    private var printer: Printer? { store.printers.first { $0.id == vm.printerId } }

    /// The filaments loaded in the chosen printer, and what each colour of the file starts as (`ViewerColourDefault`).
    private var loadedHere: [Swatch] { ColourChoices.loaded(from: printer?.materials ?? []) }
    private func colourDefault(_ m: ModelPreview3MF) -> ViewerColourDefault {
        ViewerColourDefault.make(fileColours: m.parts.map(\.colour), loaded: loadedHere, slots: printer?.materials.count ?? 0, known: preparedColours)
    }
    /// Filaments seen on the customer's OTHER printers: the only library of filament colours the app has.
    private var libraryColours: [Swatch] {
        let here = Set(loadedHere.map(\.hex))
        var seen = Set<String>(), out: [Swatch] = []
        for p in store.printers where p.id != vm.printerId {
            for s in ColourChoices.loaded(from: p.materials) where !here.contains(s.hex) && seen.insert(s.hex).inserted {
                out.append(Swatch(hex: s.hex, name: "\(s.name) (\(p.name))"))
            }
        }
        return out
    }
    /// What is remembered under: the file the customer opened (not the plate of copies drawn from it) and the printer.
    private var memoryKey: String { "\(source.id)|\(vm.printerId ?? "-")" }

    /// "Prepare N for the printer" from the fits sheet. A viewer that offers copies takes the new plate the way "Fill the plate"
    /// does (it draws it, and its tools open on it). One that does not (Prepare, before there is a prepared file) opens the new
    /// file in the Make flow instead, which is what returning nil here means.
    private var preparedCopies: ((FitsPrepared) -> Void)? {
        let isJob: Bool = { if case .adaptJob = source { return true }; return false }()
        guard isJob || copiesOffered else { return nil }
        return { made in
            if store.printers.contains(where: { $0.id == made.printerId }) { vm.choose(made.printerId) }
            // The size table already put this exact plate on screen when its row was tapped; do not draw it twice.
            if copies.scale == made.scale && copies.placed == made.count && made.path == copies.effective.hubPathValue { return }
            copies.adopt(count: made.count, path: made.path, original: made.original, scale: made.scale)
        }
    }

    /// The size table needs the original file by path, a copies control to show the result in, and a printer to count on.
    private var sizeTableOffered: Bool { copiesOffered && copies.canScale && copies.originalPath.map(CopiesLogic.isModel) == true && !store.printers.isEmpty }

    private func openSizeTable() {
        guard let path = copies.originalPath, !store.printers.isEmpty else { return }
        let choices = store.printers.map { SizeTableModel.PrinterChoice(id: $0.id, name: $0.name) }
        sizeModel = SizeTableModel(path: path, name: source.name, currentScale: copies.scale, printers: choices,
                                   printerId: vm.printerId ?? preferredPrinterId ?? choices[0].id)
    }

    var body: some View {
        ZStack {
            Theme.surface
            switch vm.load {
            case .loading:
                ViewerLoading(progress: vm.loadProgress)
            case .unavailable(let why):
                VStack(spacing: 8) {
                    LineIcon(name: .workbench, size: 28, stroke: 1.6, color: Theme.muted)
                    Text(why).font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
                        .padding(.horizontal, 24)
                }
                .accessibilityElement(children: .combine)
                .accessibilityIdentifier("viewerUnavailable").uiProbe("viewerUnavailable")
            case .ready(let m):
                if vm.bed == .loading || (isPrintView && !vm.layoutSettled) {
                    ProgressView().tint(Theme.mark).accessibilityIdentifier("viewerLoading")
                } else {
                    scene(m)
                }
            }
        }
        .overlay(alignment: .bottomLeading) {
            if showsFileTools {
                // The right-hand 120 pt belongs to the Colour button, which sits at the same height. The bar fits in what is left
                // (short labels when it must) instead of running through Colour.
                FileToolsBar(source: shown, preferredPrinterId: vm.printerId ?? preferredPrinterId)
                    .padding(.leading, 10).padding(.bottom, 10).padding(.trailing, 130)
            }
        }
        .frame(height: height)
        .frame(maxWidth: .infinity, maxHeight: height == nil ? .infinity : nil)
        .clipShape(RoundedRectangle(cornerRadius: height == nil ? 0 : Theme.cardRadius, style: .continuous))
        .task(id: "\(shown.id)#\(copies.revision)#plate\(chosenPlate ?? 0)\(wantsWholeFile ? "#all" : "")") {
            copies.hubProvider = { [weak app] in app?.hub }
            copies.printerProvider = { [weak vm] in vm?.printerId ?? preferredPrinterId }
            copies.onPlate = onCopiesPlate
            // With no plate chosen and "All plates" not tapped, the hub picks the one to open on and sends only that.
            let ask = chosenPlate ?? (wantsWholeFile ? nil : PreviewModelRequest.openingPlate)
            await vm.loadModel(shown, hub: app.hub, keepingWhatIsShown: copies.revision > 0, plate: ask)
            // A FILE OF SEVERAL PLATES OPENS ON A PLATE, not on every plate's parts strewn round one bed.
            if let next = ViewerPlates.opening(model: vm.model, chosen: chosenPlate, wantsWholeFile: wantsWholeFile) { chosenPlate = next }
        }
        .onChange(of: vm.printerId) { _, _ in copies.printerChanged() }
        .sheet(item: $sizeModel) { model in
            SizeTableSheet(model: model, onUse: { scale, count in copies.use(scale: scale, count: count) },
                           onPrepare: preparedCopies, hubProvider: { [weak app] in app?.hub }, source: source)
        }
        .task(id: store.printers.map(\.id)) {
            if vm.printerId == nil || !store.printers.contains(where: { $0.id == vm.printerId }) {
                vm.printerId = ViewerPrinterChoice.initial(
                    context: preferredPrinterId, remembered: UserDefaults.standard.string(forKey: ViewerPrinterChoice.rememberedKey),
                    printers: store.printers)
            }
        }
        .task(id: BedLookup.plan(printerId: vm.printerId, printersLoading: store.phase == .loading, printerCount: store.printers.count)) {
            switch BedLookup.plan(printerId: vm.printerId, printersLoading: store.phase == .loading, printerCount: store.printers.count) {
            case .wait: break
            case .noPrinter: vm.noPrinter()
            case .choosePrinter: vm.needsPrinter()
            case .ask(let id): await vm.loadBed(id, hub: app.hub)
            }
        }
        .task(id: "\(memoryKey)|\(vm.model.map { $0.parts.map { $0.colour ?? "-" }.joined(separator: ",") } ?? "")") {
            // The remembered choice for this file on this printer comes back with the model; none remembered = the default.
            guard let m = vm.model, let pid = vm.printerId else { return }
            vm.edit = ViewerColourMemory().load(file: source.id, printer: pid, fileColours: m.parts.map(\.colour))
        }
        .task(id: memoryKey) { await loadPreparedColours() }
        .task(id: plateOf) { await vm.loadLayout(plateOf, hub: app.hub) }
        .sheet(isPresented: $colouring, onDismiss: {
            if !confirmed { vm.edit = saved }       // swiped away or cancelled: back to what it was
        }) {
            if let m = vm.model {
                ColourSheet(model: m, edit: $vm.edit, printer: printer, defaults: colourDefault(m), library: libraryColours,
                            onReset: { vm.edit.reset() },
                            onConfirm: {
                                if let pid = vm.printerId {
                                    ViewerColourMemory().save(vm.edit, file: source.id, printer: pid, fileColours: m.parts.map(\.colour))
                                }
                                confirmed = true; colouring = false
                            })
                    .presentationDetents([.large])
            }
        }
    }

    @ViewBuilder private func scene(_ m: ModelPreview3MF) -> some View {
        let plate = vm.bed.plate
        // A print drawn as sliced already fit its plate: the "does it fit" verdict is about the ORIGINAL model and says nothing here.
        let fit: ModelFit = drawsPlateCopies ? .fits : vm.fit
        let layout = vm.layout
        // The model's own size is in the key: the plate is redrawn when the copies are asked for, and the new model arrives AFTER
        // the revision changes, so a key of the revision alone kept the old scene on screen under the new numbers.
        let key = "\(shown.id)#\(copies.revision)|\(m.parts.count)x\(m.triangleCount)|\(vm.printerId ?? "-")|\(plate.map { "\($0.width)x\($0.depth)" } ?? "none")|\(layout?.instances.count ?? 0)c\(layout?.skippedCount ?? 0)"
        ViewerSceneView(model: m, plate: plate, fit: fit, showPlate: vm.showPlate,
                        colours: vm.edit.resolved(fileColours: m.parts.map(\.colour), defaults: colourDefault(m).colours), meshes: vm.meshes,
                        layout: layout, buildsOffMain: true)
            .id(key)
            .accessibilityElement()
            .accessibilityLabel("A 3D view of the model on the build plate. Drag to turn it, pinch to zoom, two fingers to move it, double tap to reset.")
            .accessibilityIdentifier("modelViewer")
        VStack(spacing: 8) {
            // THE TWO CONTROLS NEVER WRAP. In a card narrower than a full screen (the prepared-file sheet) the plate toggle and
            // the printer chip together are wider than the space, and the chip used to break its name across two lines
            // ("Snapmake / r U1"). When they do not fit side by side they stack, each on one line.
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .top) {
                    if plate != nil { plateToggle }
                    Spacer(minLength: 8)
                    if store.printers.count > 1 && vm.printerId != nil { printerMenu(m) }
                }
                VStack(alignment: .leading, spacing: 6) {
                    if plate != nil { plateToggle }
                    if store.printers.count > 1 && vm.printerId != nil { printerMenu(m) }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            if let plates = m.plates, plates.count >= 2 { platePicker(plates, drawn: m.plate) }
            if copiesOffered {
                CopiesControl(model: copies, onSizeTable: sizeTableOffered ? { openSizeTable() } : nil)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .uiProbe("viewerCopiesEditor")
            }
            // "Fits 36 on the SV08 Max ..." for the ORIGINAL file (the question is how many of THIS model fit, not of the plate of
            // copies on screen). Inside the card, under the controls: the card fills the screen, so a line below it was off it.
            if showsFits && FitsLogic.supports(source) && !drawsPlateCopies && !isPrintView && !isMultiPlate {
                FitsSummaryView(source: source, scale: copies.scale, onPrepared: preparedCopies)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            if let s = PrinterFit.sentence(PrinterFit.verdict(needed: PrinterFit.coloursNeeded(m), printer: printer)) {
                note(s, icon: .alert, tint: Theme.danger, id: "viewerColourWarning")
            }
            if let l = layout, l.drawsCopies {
                overlayCaption(PlateCopiesNote.sentence(copies: l.instances.count, skipped: l.skippedCount), id: "viewerPlateCopies")
                    .uiProbe("viewerPlateCopies-\(l.instances.count)-skipped-\(l.skippedCount)")
            } else if isPrintView, let n = vm.layoutNote, !n.isEmpty {
                overlayCaption(n, id: "viewerPlateNote")
            }
            if let s = fit.sentence(plate: plate) {
                note(s + " The red edge marks the bed.", icon: .alert, tint: Theme.danger, id: "viewerFitWarning")
            }
            Spacer()
            if let s = PreviewNote.simplified(m) {
                overlayCaption(s, id: "viewerSimplified")
            }
            if vm.bed == .needsPrinter {
                chooser(m)
            } else if plate == nil, case .unknown(let why) = vm.bed {
                note(why, icon: .alert, tint: Theme.muted, id: "viewerBedNote")
            } else if let p = plate, fit != .unknown, !(fit.sentence(plate: p) != nil) {
                overlayCaption([p.sentence, fit.turnedSentence].compactMap { $0 }.joined(separator: " "), id: "viewerBedNote")
            }
            HStack {
                Spacer()
                Button { saved = vm.edit; confirmed = false; colouring = true } label: {
                    Label("Colours", systemImage: "paintpalette")
                }
                .ppFloating()
                .accessibilityIdentifier("viewerColourButton")
            }
        }
        .padding(10)
    }

    /// A prepared file already says which loaded filament each of its colours goes on (the answer the customer saw in Prepare).
    /// That is what the preview starts from, so it matches what will print. Only for the printer it was made for.
    private func loadPreparedColours() async {
        preparedColours = [:]
        guard case .adaptJob(let job, _) = source, let hub = app.hub, let pid = vm.printerId,
              let result = try? await hub.adaptJob(id: job).result, result.printerId == pid else { return }
        var told: [String: String] = [:]
        for r in result.diff?.slotRemaps ?? [] {
            if let a = ColourChoices.normalise(r.sourceColour), let b = ColourChoices.normalise(r.targetColour) { told[a] = b }
        }
        preparedColours = told
    }

    /// THE FILE'S PLATES, as plates: "All plates", then each plate by number with its size, the one drawn marked. Scrolls
    /// sideways, so ten plates never widen the screen.
    private func platePicker(_ plates: [ModelPreview3MF.Plate], drawn: Int?) -> some View {
        ScrollViewReader { proxy in
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 6) {
                plateChip("All plates", on: drawn == nil, id: "viewerPlate-all") { wantsWholeFile = true; chosenPlate = nil }
                ForEach(plates) { p in
                    plateChip(ViewerPlates.title(p), on: drawn == p.plate, id: "viewerPlate-\(p.plate)") {
                        guard drawn != p.plate else { return }        // already on screen: nothing to load again
                        wantsWholeFile = false; chosenPlate = p.plate
                    }
                    .id(p.plate)
                }
            }
        }
        .scrollBounceBehavior(.basedOnSize, axes: .horizontal)
        // The plate drawn is always in view (one opened on plate 9 used to show chips 1 to 4).
        .onAppear { if let d = drawn { proxy.scrollTo(d, anchor: .center) } }
        .onChange(of: drawn) { _, d in if let d { withAnimation { proxy.scrollTo(d, anchor: .center) } } }
        }
        .uiProbe("viewerPlates-\(plates.count)-drawn-\(drawn.map(String.init) ?? "all")")
    }

    private func plateChip(_ title: String, on: Bool, id: String, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title).font(.ppCaptionSemi).foregroundStyle(on ? Theme.onMark : Theme.text).lineLimit(1).fixedSize()
                .padding(.horizontal, 12).padding(.vertical, 7)
                .background(Capsule().fill(on ? Theme.chip : Color.clear))
                .glassEffect(.regular, in: .capsule)
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(on ? .isSelected : [])
        .accessibilityIdentifier(id)
    }

    private var plateToggle: some View {
        Toggle("Show the plate", isOn: $vm.showPlate)
            .font(.ppCaptionSemi).toggleStyle(.switch).tint(Theme.mark)
            .fixedSize()
            .padding(.horizontal, 12).padding(.vertical, 6)
            .glassEffect(.regular, in: .capsule)
            .accessibilityIdentifier("viewerPlateToggle")
    }

    /// A line of small print over the 3D view. It sits on a glass pad, because over the plate's dark grid it was unreadable
    /// (the bed caption ran through the plate's edge).
    private func overlayCaption(_ text: String, id: String) -> some View {
        Text(text).font(.ppCaption).foregroundStyle(Theme.text)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 10).padding(.vertical, 6)
            .glassEffect(.regular, in: .rect(cornerRadius: 10))
            .accessibilityIdentifier(id).uiProbe(id)
    }

    private func label(_ p: Printer, _ m: ModelPreview3MF) -> String {
        let v = PrinterFit.verdict(needed: PrinterFit.coloursNeeded(m), printer: p)
        if case .tooManyColours(_, let have, _) = v { return "\(p.name) (prints \(have == 1 ? "one colour" : "\(have) colours"))" }
        return p.name
    }

    /// One tap switches printer; the plate, the fit check and the colour check all follow it.
    private func printerMenu(_ m: ModelPreview3MF) -> some View {
        Menu {
            ForEach(PrinterFit.ordered(needed: PrinterFit.coloursNeeded(m), printers: store.printers)) { p in
                Button(label(p, m)) { vm.choose(p.id) }
            }
        } label: {
            Label(printer?.name ?? "Printer", systemImage: "printer")
                .font(.ppCaptionSemi).lineLimit(1).fixedSize(horizontal: true, vertical: false)
                .padding(.horizontal, 12).padding(.vertical, 8)
                .glassEffect(.regular, in: .capsule)
        }
        .accessibilityIdentifier("viewerPrinterMenu")
    }

    /// Asked, not guessed: nothing says which printer this model is for.
    private func chooser(_ m: ModelPreview3MF) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Which printer is this for?").font(.ppBodyMedium).foregroundStyle(Theme.text)
            Text("Its plate and what it can print appear once you choose.").font(.ppCaption).foregroundStyle(Theme.muted)
            ForEach(PrinterFit.ordered(needed: PrinterFit.coloursNeeded(m), printers: store.printers)) { p in
                Button { vm.choose(p.id) } label: { Text(label(p, m)).font(.ppCaptionSemi).frame(maxWidth: .infinity, alignment: .leading) }
                    .buttonStyle(.glass).tint(Theme.mark)
                    .accessibilityIdentifier("viewerChoosePrinter-\(p.id)")
            }
        }
        .padding(12)
        .glassEffect(.regular, in: .rect(cornerRadius: 16))
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("viewerChooser")
    }

    private func note(_ text: String, icon: IconName, tint: Color, id: String) -> some View {
        HStack(alignment: .top, spacing: 8) {
            LineIcon(name: icon, size: 14, stroke: 2, color: tint)
            Text(text).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .padding(10)
        .glassEffect(.regular, in: .rect(cornerRadius: 14))
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier(id)
    }
}

/// Which printer's plate to draw. The plate is a claim about where the model will be printed, so it follows the printer
/// the customer means: the one the context already names (a prepared file, a queued job, an adapt result), else the one
/// they chose last time, else the only printer there is. With several and no answer it is NOT guessed: nil, and the
/// viewer asks.
enum ViewerPrinterChoice {
    static let rememberedKey = "viewer.lastPrinterId"

    static func initial(context: String?, remembered: String?, printers: [Printer]) -> String? {
        for id in [context, remembered] {
            if let id, printers.contains(where: { $0.id == id }) { return id }
        }
        return printers.count == 1 ? printers[0].id : nil
    }
}

/// An SCNView that keeps the camera's field of view on the view's SHORTER side. The framing distance assumes the whole
/// scene fits across that side; with SceneKit's default (always vertical) a portrait phone crops the plate and the
/// model left and right, which is exactly what the first on-screen run showed.
final class ViewerSCNView: SCNView {
    var cameraNode: SCNNode?
    override func layoutSubviews() {
        super.layoutSubviews()
        cameraNode?.camera?.projectionDirection = bounds.width < bounds.height ? .horizontal : .vertical
    }
}

/// The model in a window with Bambu Handy's gestures: one finger turns it, two fingers move it, a pinch zooms, a
/// double tap brings it back.
///
/// ONE 3D VIEW, TWO SCENES. The model viewer and the layer preview both show their scene through this view, so the gestures,
/// the camera and the field-of-view handling exist once. A scene is described by `makeBuilt` (called once, to build it)
/// and `update` (called whenever the SwiftUI state around it changes).
/// A `ViewerSceneView` whose scene is BUILT OFF THE MAIN THREAD, with a spinner in its place until it is ready.
///
/// WHY. `ViewerSceneView.makeUIView` builds its scene where it stands, on the main thread, and a scene is a vertex, a normal and a
/// colour for every point of a mesh: ~31,000 for an SV08 bed, tens of thousands of triangles for a model. Inside a sheet or a
/// page that is opening, that is the freeze he sees (responsiveness audit). SceneKit objects may be made on any thread as long as no
/// view is drawing them yet, which is how `BedMeshSnapshot` already drew its stills. A new `key` builds again; the old scene stays out
/// of sight until the new one is ready.
struct OffMainSceneView: View {
    let key: String
    let build: @Sendable () -> ViewerScene.Built
    var update: (ViewerScene.Built) -> Void = { _ in }

    var body: some View {
        ViewerSceneView(makeBuilt: build, update: update, buildsOffMain: true).id(key)
    }
}

struct ViewerSceneView: UIViewRepresentable {
    let makeBuilt: () -> ViewerScene.Built
    let update: (ViewerScene.Built) -> Void
    /// A single tap ON THE MODEL, as a plate point and that surface's direction (`ModelPick`). nil: taps do nothing (every
    /// viewer but the model tools). A tap that misses the model is ignored.
    var onTap: ((ModelPick.Hit) -> Void)? = nil
    /// PAINTING (PLAN C3). While `painting` is true ONE finger paints (each move on the model is reported) and TWO fingers
    /// turn the model; pinch still zooms. False: the viewer behaves exactly as before.
    var painting = false
    var onPaint: ((PaintTouch) -> Void)? = nil
    /// Build the scene OFF the main thread (responsiveness audit). The view appears at once, empty, with its gestures;
    /// the scene is built on a background thread and only then put on screen. A 400,000-triangle model used to hold the
    /// main thread for over 600 ms in `makeUIView`, and the paint screen's for 1.8 s. False keeps the old, synchronous
    /// build: the hosted pixel tests read the scene straight after the first layout.
    var buildsOffMain = false

    enum PaintTouch: Equatable {
        case began(ModelPick.Hit)
        case moved(ModelPick.Hit)
        case ended
    }

    init(makeBuilt: @escaping () -> ViewerScene.Built, update: @escaping (ViewerScene.Built) -> Void,
         onTap: ((ModelPick.Hit) -> Void)? = nil, painting: Bool = false, onPaint: ((PaintTouch) -> Void)? = nil,
         buildsOffMain: Bool = false) {
        self.makeBuilt = makeBuilt; self.update = update; self.onTap = onTap
        self.painting = painting; self.onPaint = onPaint; self.buildsOffMain = buildsOffMain
    }

    /// The model on its plate.
    init(model: ModelPreview3MF, plate: PlateSpec?, fit: ModelFit, showPlate: Bool, colours: [String?], meshes: [ShadedMesh?]? = nil,
         layout: PlateLayout? = nil, buildsOffMain: Bool = false) {
        self.init(makeBuilt: { ViewerScene.build(model: model, plate: plate, fit: fit, colours: colours, meshes: meshes, layout: layout) },
                  update: { built in
                      built.plateNode?.isHidden = !showPlate
                      ViewerScene.apply(colours: colours, to: built.partNodes)
                  }, buildsOffMain: buildsOffMain)
    }

    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeUIView(context: Context) -> SCNView {
        let c = context.coordinator
        c.update = update
        let v = ViewerSCNView()
        v.backgroundColor = UIColor(Theme.surface)
        v.antialiasingMode = .multisampling4X
        v.autoenablesDefaultLighting = false
        c.view = v
        if buildsOffMain {
            // Something on screen until the scene is: an empty view between the spinner and the model read as a flash.
            let wait = UIActivityIndicatorView(style: .large)
            wait.color = UIColor(Theme.mark)
            wait.autoresizingMask = [.flexibleTopMargin, .flexibleBottomMargin, .flexibleLeftMargin, .flexibleRightMargin]
            wait.center = CGPoint(x: v.bounds.midX, y: v.bounds.midY)
            wait.startAnimating()
            v.addSubview(wait)
            c.waiting = wait
            // GCD rather than a Swift task, so the hand-back is an ordinary main-queue block: it runs under any run loop
            // turn, including the ones a hosted test spins by hand.
            nonisolated(unsafe) let make = makeBuilt
            let token = UUID()
            c.buildToken = token
            DispatchQueue.global(qos: .userInitiated).async { [weak c] in
                nonisolated(unsafe) let built = make()
                DispatchQueue.main.async {
                    guard let c, c.buildToken == token, let v = c.view else { return }
                    c.install(built, in: v)
                }
            }
        } else {
            c.install(makeBuilt(), in: v)
        }

        let orbit = UIPanGestureRecognizer(target: c, action: #selector(Coordinator.orbit(_:)))
        orbit.minimumNumberOfTouches = 1; orbit.maximumNumberOfTouches = 1
        let pan = UIPanGestureRecognizer(target: c, action: #selector(Coordinator.pan(_:)))
        pan.minimumNumberOfTouches = 2; pan.maximumNumberOfTouches = 2
        let pinch = UIPinchGestureRecognizer(target: c, action: #selector(Coordinator.pinch(_:)))
        let double = UITapGestureRecognizer(target: c, action: #selector(Coordinator.reset(_:)))
        double.numberOfTapsRequired = 2
        for g in [orbit, pan, pinch, double] as [UIGestureRecognizer] { g.delegate = c; v.addGestureRecognizer(g) }
        c.onTap = onTap
        c.onPaint = onPaint
        if onPaint != nil {
            let brush = UIPanGestureRecognizer(target: c, action: #selector(Coordinator.paint(_:)))
            brush.minimumNumberOfTouches = 1; brush.maximumNumberOfTouches = 1
            brush.delegate = c
            v.addGestureRecognizer(brush)
            c.brush = brush; c.orbitGesture = orbit
        }
        c.setPainting(painting)
        if onTap != nil {
            let tap = UITapGestureRecognizer(target: c, action: #selector(Coordinator.tap(_:)))
            tap.require(toFail: double)
            tap.delegate = c
            v.addGestureRecognizer(tap)
        }
        return v
    }

    func updateUIView(_ v: SCNView, context: Context) {
        context.coordinator.onTap = onTap
        context.coordinator.onPaint = onPaint
        context.coordinator.setPainting(painting)
        context.coordinator.update = update
        if let b = context.coordinator.built { update(b) }
    }

    static func dismantleUIView(_ v: SCNView, coordinator: Coordinator) { coordinator.buildToken = nil }

    final class Coordinator: NSObject, UIGestureRecognizerDelegate {
        var built: ViewerScene.Built?
        weak var view: SCNView?
        var camera = ViewerCamera.framing(radius: 100)
        var home = ViewerCamera.framing(radius: 100)
        var range: ClosedRange<Float> = 10...1000
        /// The latest `update`, applied when an off-main scene arrives (it may arrive after several redraws).
        var update: ((ViewerScene.Built) -> Void)?
        /// The spinner over an off-main view whose scene is still being built.
        weak var waiting: UIActivityIndicatorView?
        /// Which off-main build may still install its scene; cleared when the view goes, so a late scene is dropped.
        var buildToken: UUID?

        /// Puts a built scene in the view: camera, framing, then the caller's `update` (plate shown, colours).
        func install(_ b: ViewerScene.Built, in v: SCNView) {
            waiting?.removeFromSuperview()
            built = b
            home = b.home ?? ViewerCamera.framing(radius: b.radius)
            camera = home
            range = ViewerCamera.distanceRange(radius: b.radius)
            v.scene = b.scene
            v.pointOfView = b.cameraNode
            (v as? ViewerSCNView)?.cameraNode = b.cameraNode
            apply()
            update?(b)
        }

        func apply() {
            guard let node = built?.cameraNode else { return }
            let p = camera.position
            node.position = SCNVector3(p.x, p.y, p.z)
            node.look(at: SCNVector3(camera.target.x, camera.target.y, camera.target.z),
                      up: SCNVector3(0, 1, 0), localFront: SCNVector3(0, 0, -1))
            // Seen from underneath, the plate fades so it does not hide the model. (Its own on/off switch is `isHidden`.)
            built?.plateNode?.opacity = CGFloat(ViewerCamera.plateOpacity(cameraHeight: p.y))
        }

        @objc func orbit(_ g: UIPanGestureRecognizer) {
            let t = g.translation(in: g.view); g.setTranslation(.zero, in: g.view)
            camera.orbit(dx: Float(t.x), dy: Float(t.y)); apply()
        }
        @objc func pan(_ g: UIPanGestureRecognizer) {
            if painting { orbit(g); return }                 // painting: two fingers turn the model
            let t = g.translation(in: g.view); g.setTranslation(.zero, in: g.view)
            // The field of view spans the SHORTER side (see ViewerSCNView), so that is the side a point is measured against.
            let b = g.view?.bounds ?? .zero
            camera.pan(dx: Float(t.x), dy: Float(t.y), viewHeight: Float(min(b.width, b.height))); apply()
        }
        @objc func pinch(_ g: UIPinchGestureRecognizer) {
            camera.zoom(scale: Float(g.scale), range: range); g.scale = 1; apply()
        }
        @objc func reset(_ g: UITapGestureRecognizer) { camera = home; apply() }

        var onPaint: ((PaintTouch) -> Void)?
        weak var brush: UIPanGestureRecognizer?
        weak var orbitGesture: UIPanGestureRecognizer?
        private(set) var painting = false

        func setPainting(_ on: Bool) {
            painting = on && brush != nil
            brush?.isEnabled = painting
            orbitGesture?.isEnabled = !painting
        }

        @objc func paint(_ g: UIPanGestureRecognizer) {
            guard let v = view, let built, let onPaint else { return }
            switch g.state {
            case .began:
                if let h = Self.pick(in: v, at: g.location(in: v), built: built) { onPaint(.began(h)) }
            case .changed:
                if let h = Self.pick(in: v, at: g.location(in: v), built: built) { onPaint(.moved(h)) }
            default:
                onPaint(.ended)
            }
        }

        var onTap: ((ModelPick.Hit) -> Void)?
        @objc func tap(_ g: UITapGestureRecognizer) {
            guard let v = view, let built, let onTap else { return }
            if let hit = Self.pick(in: v, at: g.location(in: v), built: built) { onTap(hit) }
        }

        /// The nearest part under `point`, as a plate hit. Marks and the plate are not parts, so they are never picked.
        static func pick(in v: SCNView, at point: CGPoint, built: ViewerScene.Built) -> ModelPick.Hit? {
            let parts = Set(built.partNodes.compactMap { $0 }.map(ObjectIdentifier.init))
            let hits = v.hitTest(point, options: [.ignoreHiddenNodes: true, .sortResults: true])
            guard let h = hits.first(where: { parts.contains(ObjectIdentifier($0.node)) }), let holder = h.node.parent else { return nil }
            return ModelPick.plateHit(worldPoint: h.worldCoordinates, worldNormal: h.worldNormal, holder: holder)
        }

        func gestureRecognizer(_ a: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith b: UIGestureRecognizer) -> Bool {
            (a is UIPinchGestureRecognizer && b is UIPanGestureRecognizer) || (a is UIPanGestureRecognizer && b is UIPinchGestureRecognizer)
        }
    }
}

// MARK: - Colour picker

/// Bambu Handy's "Customize colors". On the left each colour of the file is shown as "file colour -> chosen colour"; tapping a
/// row picks which one is being changed. On the right the chosen colour comes from what is loaded in the printer, from the
/// filaments on the customer's other printers (the library), or from a general palette. Reset goes back to the default
/// (`ViewerColourDefault`); Confirm keeps the choice (remembered per file and printer).
struct ColourSheet: View {
    let model: ModelPreview3MF
    @Binding var edit: ColourEdit
    let printer: Printer?
    let defaults: ViewerColourDefault
    let library: [Swatch]
    let onReset: () -> Void
    let onConfirm: () -> Void
    @State private var part = 0

    private var loaded: [Swatch] { ColourChoices.loaded(from: printer?.materials ?? []) }
    private var palette: [Swatch] {
        let have = Set(loaded.map(\.hex) + library.map(\.hex))
        return ColourChoices.palette.filter { !have.contains($0.hex) }
    }
    private var current: [String?] { edit.resolved(fileColours: model.parts.map(\.colour), defaults: defaults.colours) }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Customize colours").font(.ppHeadline).foregroundStyle(Theme.text)
            HStack(alignment: .top, spacing: 12) {
                mapping.frame(width: 124)
                Divider()
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        if !loaded.isEmpty {
                            Text("LOADED IN \((printer?.name ?? "YOUR PRINTER").uppercased())").font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
                            swatches(loaded, prefix: "loaded")
                        }
                        if !library.isEmpty {
                            Text("FILAMENT LIBRARY").font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
                            swatches(library, prefix: "library")
                        }
                        Text("TRY OTHER COLOUR").font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
                        swatches(palette, prefix: "palette")
                    }
                }
            }
            Text("This only changes the picture. The file and the print are not changed.")
                .font(.ppCaption).foregroundStyle(Theme.muted)
            HStack(spacing: 10) {
                Button("Reset", action: onReset).ppSecondary().disabled(!edit.isChanged)
                    .accessibilityIdentifier("viewerColourReset")
                Button("Confirm", action: onConfirm).ppPrimary()
                    .accessibilityIdentifier("viewerColourConfirm")
            }
        }
        .padding(Theme.pad)
        .onAppear { part = min(part, max(model.parts.count - 1, 0)) }
    }

    /// "file colour -> chosen colour", one row per colour of the file.
    private var mapping: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 8) {
                ForEach(Array(model.parts.enumerated()), id: \.offset) { i, p in
                    Button { part = i } label: {
                        HStack(spacing: 6) {
                            dot(ColourChoices.normalise(p.colour))
                            Image(systemName: "arrow.right").font(.system(size: 11, weight: .semibold)).foregroundStyle(Theme.muted)
                            dot(i < current.count ? current[i] : nil)
                            Spacer(minLength: 0)
                        }
                        .padding(.horizontal, 8).padding(.vertical, 6)
                        .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(part == i ? Theme.mark.opacity(0.18) : .clear))
                        .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(part == i ? Theme.mark : Theme.border, lineWidth: part == i ? 2 : 1))
                    }
                    .buttonStyle(.plain)
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel(model.parts.count == 1 ? "Whole model" : "Colour \(i + 1)")
                    .accessibilityValue(part == i ? "selected" : "")
                    .accessibilityIdentifier("viewerPart-\(i)")
                }
            }
        }
    }

    private func dot(_ hex: String?) -> some View {
        Circle().fill(Color(ColouredModelScene.colour(hex: hex) ?? ColouredModelScene.plain)).frame(width: 26, height: 26)
            .overlay(Circle().strokeBorder(Theme.border, lineWidth: 1))
    }

    private func swatches(_ list: [Swatch], prefix: String) -> some View {
        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 8), count: 4), spacing: 10) {
            ForEach(list) { s in
                let picked = ColourChoices.normalise(current[min(part, current.count - 1)]) == s.hex
                Button { edit.set(part: part, hex: s.hex) } label: {
                    Circle().fill(Color(ColouredModelScene.colour(hex: s.hex) ?? .gray))
                        .frame(width: 34, height: 34)
                        .overlay(Circle().strokeBorder(Theme.border, lineWidth: 1))
                        .overlay(Circle().strokeBorder(Theme.mark, lineWidth: picked ? 3 : 0).padding(-4))
                }
                .buttonStyle(.plain)
                .accessibilityLabel(s.name)
                .accessibilityAddTraits(picked ? .isSelected : [])
                .accessibilityIdentifier("viewerSwatch-\(prefix)-\(s.hex)")
            }
        }
        .padding(.vertical, 4)
    }
}

/// A full-screen viewer for one model, opened from a row or a button.
struct ModelViewerSheet: View {
    let source: ModelSource
    var preferredPrinterId: String?
    var plateOf: PlateRef?
    var slicerPlate: Int?
    @Environment(\.dismiss) private var dismiss

    init(source: ModelSource, preferredPrinterId: String? = nil, plateOf: PlateRef? = nil, slicerPlate: Int? = nil) {
        self.source = source; self.preferredPrinterId = preferredPrinterId; self.plateOf = plateOf; self.slicerPlate = slicerPlate
    }

    /// The viewer is built one frame AFTER the sheet (responsiveness audit): building the sheet and the whole viewer in
    /// the turn of the tap held the main thread for ~270 ms before the sheet could even start to rise. The sheet now rises
    /// at once with the viewer's own spinner in it, and the viewer replaces the spinner a frame later.
    @State private var ready = false

    var body: some View {
        NavigationStack {
            Group {
                if ready {
                    ModelViewer(source: source, preferredPrinterId: preferredPrinterId, plateOf: plateOf, slicerPlate: slicerPlate)
                } else {
                    ZStack { Theme.surface; ViewerLoading() }
                }
            }
                .task { try? await Task.sleep(nanoseconds: 30_000_000); ready = true }
                .ignoresSafeArea(edges: .bottom)
                .navigationTitle(source.name)
                .navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("Done") { dismiss() }.accessibilityIdentifier("viewerDone") } }
        }
        // The 3D viewer can be turned sideways; nothing else in the app is until it has a landscape layout.
        .allowsLandscape()
    }
}

/// The one button every list uses to open the viewer, so it reads the same everywhere.
struct SeeModelButton: View {
    /// ONE WORDING FOR ONE ACTION. It was "See the model", "3D" and "Open the 3D view" on different screens.
    static let defaultTitle = "3D view"
    var title = SeeModelButton.defaultTitle
    let identifier: String
    let action: () -> Void
    var body: some View {
        Button(action: action) { Label(title, systemImage: "cube") }
            .ppSmall()         // sits in lists and cards, not over the model
            .accessibilityIdentifier(identifier)
    }
}


/// Hands a progress figure from a background download to the main actor without capturing the model in a `Sendable` closure.
final class ProgressBox: @unchecked Sendable {
    private let sink: @Sendable (Double) -> Void
    init(_ sink: @escaping @Sendable (Double) -> Void) { self.sink = sink }
    func report(_ v: Double) { sink(v) }
}

/// The sentence under a plate of copies.
enum PlateCopiesNote {
    static let unavailable = "The hub could not say where each copy of this print sits, so one is shown."
    static func sentence(copies: Int, skipped: Int) -> String {
        let base = "\(copies) copies on the plate, each where it prints."
        guard skipped > 0 else { return base }
        return base + " \(skipped) skipped, shown in grey."
    }
}
