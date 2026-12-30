import SwiftUI

/// Where the slicer's settings and the CAD tools are reached from a file that is on screen.
///
/// This is the same two controls, in the same place, on every file view that is a `ModelViewer`: visible, labelled, one tap. They
/// are NOT a menu, because a menu labelled with a verb hides what is in it.
///
/// It builds no screen of its own. "Slicer settings" opens `SliceSheet` (which holds `SlicerSettingsView`) on THIS file; "CAD
/// options" opens `CadOptionsSheet`, which offers every CAD thing: "Change this model" (the design workbench, with THIS FILE as its
/// first step: hub `POST /v1/cad/designs {from_model}`), "Work on the file itself" (`ModelWorkView`: the hub's
/// `/v1/cad/model/inspect` and `/edit`, which keep the file's parts and colours) and "Build a new shape" (`DesignView`, the workbench
/// starting empty). All need the model to be in the Library.
@MainActor
enum FileToolsRoute {
    struct Failure: Error, Equatable { var message: String }

    /// The 3MF a finished prepare job made, or the sentence saying there is none.
    static func adapted(_ j: AdaptJob, name n: String) throws -> (path: String, name: String) {
        guard let p = j.result?.adaptedPath else {
            throw Failure(message: "The Mac has no prepared model for \(n) any more. Open the original file instead.")
        }
        return (p, j.result?.sourceName ?? n)
    }

    /// What is said if the slicer is somehow asked to open on a file with no model. NOT reachable from a button: the bar draws
    /// nothing that can only refuse, so this is the backstop for a flow built from a stale source.
    nonisolated static func noModelWords(_ name: String) -> String {
        let n = name.isEmpty ? "This file" : name
        return "\(n) is already sliced, or has no model file behind it, so there is nothing to re-slice. Settings open on the model it was made from; add that model to your Library and they open from there."
    }

    /// G-code is a finished slice, not a model: Orca cannot slice it, so the settings are never opened on one.
    nonisolated static func isSlicedFile(_ nameOrPath: String) -> Bool {
        let e = (nameOrPath as NSString).pathExtension.lowercased()
        return e == "gcode" || e == "bgcode"
    }

    /// The model a list row or detail page should open the tools on, or nil for sliced G-code (the bar then draws nothing, or
    /// only the read-only "Sliced with" button when the hub recorded the settings).
    nonisolated static func source(path: String?, name: String) -> ModelSource? {
        guard let path, !path.isEmpty, !isSlicedFile(path), !isSlicedFile(name) else { return nil }
        return .hubPath(path, name: name)
    }

    /// The hub-side path of the model behind a `ModelSource`: what the slicer is asked to slice.
    static func slicePath(for source: ModelSource, hub: HubAPI?) async throws -> (path: String, name: String) {
        guard let hub else { throw Failure(message: "Connect a hub in Settings first. Slicing happens on your Mac.") }
        switch source {
        case .hubPath(let p, let n):
            return (p, n)
        case .adaptJob(let job, let n):
            // A prepared file is G-code and holds no model; the 3MF that was prepared is what can be sliced again.
            do {
                return try adapted(try await hub.adaptJob(id: job), name: n)
            } catch let f as Failure { throw f } catch { throw Failure(message: HubStore.describe(error)) }
        case .localFile(let url):
            do { return try await FilePreparation.hubPath(for: .phone(url), hub: hub) }
            catch let f as FilePreparation.Failure { throw Failure(message: f.message) }
            catch { throw Failure(message: HubStore.describe(error)) }
        }
    }
}

extension FileToolsRoute {
    /// The slice flow for the file on screen, built with the one initialiser every other entry uses.
    static func flow(for source: ModelSource, preferredPrinter: String?, app: AppModel) async throws -> SliceFlowModel {
        let (path, name) = try await slicePath(for: source, hub: app.hub)
        if isSlicedFile(path) { throw Failure(message: noModelWords(name)) }
        // A file the adapt prepared opens with what the engine chose for it (vendor, machine, process, one filament per colour,
        // the overrides it carried), not the printer's defaults. Any other file is unchanged.
        let seed = PreparedSeeds.seed(forPath: path)
        return SliceFlowModel(path: path, name: name, hubProvider: { [weak app] in app?.hub },
                              printersProvider: { [weak app] in app?.store.printers ?? [] },
                              preferredPrinter: seed?.printerId ?? preferredPrinter,
                              onQueued: { [weak app] in Task { await app?.queue.refresh() } }, seed: seed)
    }
}

/// ONE WORD PAIR for the two buttons, whatever the room (a compact row used to say "Settings" and "CAD").
enum FileToolsLabels {
    static let slicer = "Slicer settings"
    static let cad = "CAD options"
}

/// WHAT THE BAR DRAWS (screenshots of Print details for a live A1 print: "Slicer settings" was on screen and tapping it said "Can't open
/// the slicer settings ... already sliced, or has no model file behind it ... add that model to your Library"). THE RULE: NEVER SHOW A
/// BUTTON THAT CAN ONLY REFUSE.
///
///  * a model behind the file: "Slicer settings" and "CAD options", both real (unchanged);
///  * no model, but the hub recorded the settings the file was sliced with: ONE button, "Sliced with", a read-only sheet;
///  * neither: nothing at all.
enum FileToolsShape: Equatable {
    case slicerAndCad, slicedWith, nothing

    static func of(source: ModelSource?, recordedSettings: PrintSettingsRecord?) -> FileToolsShape {
        if source != nil { return .slicerAndCad }
        if let r = recordedSettings, !r.settings.isEmpty { return .slicedWith }
        return .nothing
    }
}

struct FileToolsBar: View {
    /// nil when the file shown has no model behind it (sliced G-code, a bookmark). Then the bar shows only the read-only
    /// "Sliced with" button, and only when `recordedSettings` is there; with neither it draws nothing.
    let source: ModelSource?
    /// Only used to name the file in the settings sheet when `source` is nil.
    var name: String = ""
    var preferredPrinterId: String?
    /// For a LIST ROW: the short labels always, so two capsules fit under a row's text.
    var compactOnly = false
    /// The settings the hub recorded this file was sliced with, for a file with no model. Read-only.
    var recordedSettings: PrintSettingsRecord?

    init(source: ModelSource?, name: String = "", preferredPrinterId: String? = nil, compactOnly: Bool = false,
         recordedSettings: PrintSettingsRecord? = nil) {
        self.source = source; self.name = name; self.preferredPrinterId = preferredPrinterId; self.compactOnly = compactOnly
        self.recordedSettings = recordedSettings
    }

    @EnvironmentObject private var app: AppModel
    @State private var slicing: SliceFlowModel?
    @State private var designing = false
    @State private var cadOptions = false
    /// What the CAD options sheet was told to open; acted on when that sheet has finished closing (two sheets cannot be
    /// presented from one view at the same moment).
    @State private var cadPicked: CadOptionsSheet.Pick?
    @State private var modelWork: ModelWork.Choice?
    /// The design "Change this model" made, opened in the workbench with the file as its first step.
    @State private var stepsFrom: CadFromModel.Opening?
    @State private var fusing: (path: String, name: String)?
    @State private var working = false
    @State private var problem: String?
    @State private var showingRecorded = false

    private var shape: FileToolsShape { .of(source: source, recordedSettings: recordedSettings) }

    /// When the full labels do not fit the room the viewer leaves them (a card narrower than the screen, beside the Colour
    /// button) the SAME buttons use short labels, rather than running into Colour.
    private func buttons(compact: Bool) -> some View {
        HStack(spacing: 8) {
            if shape == .slicedWith {
                Button { showingRecorded = true } label: {
                    HStack(spacing: 6) {
                        Image(systemName: "list.bullet.rectangle")
                        if let r = recordedSettings {
                            // Two short lines, truncated rather than wrapped: "Sliced with OrcaSlicer 2.4.2" over the key settings.
                            VStack(alignment: .leading, spacing: 1) {
                                Text(SlicedWithLogic.chipTitle(r)).lineLimit(1)
                                if let s = SlicedWithLogic.chipSecondLine(r) {
                                    Text(s).font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1).truncationMode(.tail)
                                }
                            }
                        } else {
                            Text("Sliced with")
                        }
                    }
                    .accessibilityElement(children: .combine)
                }
                .accessibilityIdentifier("fileToolsSlicedWith")
                .uiProbe("fileToolsSlicedWith")
            } else {
                Button { Task { await openSlicer() } } label: {
                    Label(working ? "Opening…" : FileToolsLabels.slicer, systemImage: "slider.horizontal.3")
                }
                .disabled(working)
                .accessibilityIdentifier("fileToolsSlicer")
                .uiProbe("fileToolsSlicer")
                Button { cadOptions = true } label: {
                    Label(FileToolsLabels.cad, systemImage: "cube.transparent")
                }
                .accessibilityIdentifier("fileToolsCad")
                .uiProbe("fileToolsCad")
            }
        }
        .lineLimit(1)
        // THE SAME TWO WORDS IN A CRAMPED ROW: the label shrinks a little before it is ever shortened to "Settings" / "CAD".
        .minimumScaleFactor(compact ? 0.75 : 1)
    }

    var body: some View {
        Group {
            if shape != .nothing {
                ViewThatFits(in: .horizontal) {
                    if !compactOnly { buttons(compact: false) }
                    buttons(compact: true)
                }
                .ppSmall()
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("fileTools")
            }
        }
        .sheet(item: $slicing) { flow in
            ModelPageSheet(flow: flow).environmentObject(app).environmentObject(app.store)
        }
        .sheet(isPresented: $cadOptions, onDismiss: {
            let picked = cadPicked
            cadPicked = nil
            switch picked {
            case .design: designing = true
            case .steps(let rev): stepsFrom = CadFromModel.Opening(revision: rev)
            case .modelWork(let c): modelWork = c
            case .fuse(let p, let n): fusing = (p, n)
            case nil: break
            }
        }) {
            CadOptionsSheet(source: source, name: name) { cadPicked = $0; cadOptions = false }
                .environmentObject(app).presentationDetents([.medium, .large])
        }
        .sheet(isPresented: $designing) {
            DesignView(hub: { [weak app] in app?.hub }).environmentObject(app).environmentObject(app.store).environmentObject(app.queue)
        }
        .fullScreenCover(item: $stepsFrom) { o in
            CadWorkbenchView(hub: { [weak app] in app?.hub }, opening: o.revision)
        }
        .sheet(item: $modelWork) { c in
            ModelWorkSheet(preselected: c).environmentObject(app).environmentObject(app.store).environmentObject(app.queue)
        }
        .sheet(isPresented: Binding(get: { fusing != nil }, set: { if !$0 { fusing = nil } })) {
            if let f = fusing { FuseSheet(path: f.path, name: f.name).environmentObject(app).environmentObject(app.store).environmentObject(app.queue) }
        }
        .sheet(isPresented: $showingRecorded) {
            if let r = recordedSettings { SlicedWithSheet(name: name, record: r) }
        }
        .alert("Can't open the slicer settings", isPresented: Binding(get: { problem != nil }, set: { if !$0 { problem = nil } })) {
            Button("OK", role: .cancel) {}
        } message: { Text(problem ?? "") }
    }

    private func openSlicer() async {
        guard let source else { problem = FileToolsRoute.noModelWords(name); return }
        working = true; defer { working = false }
        do {
            // OPENING THE SETTINGS NEVER SLICES. This builds the flow and loads the printer's presets; the slice itself is
            // `SliceFlowModel.slice()`, which only the Slice button on the settings sheet calls.
            slicing = try await FileToolsRoute.flow(for: source, preferredPrinter: preferredPrinterId, app: app)
        } catch let f as FileToolsRoute.Failure {
            problem = f.message
        } catch {
            problem = HubStore.describe(error)
        }
    }
}

/// How the settings a file was sliced with are worded: the ones a person knows first, under plain labels, then every one.
enum SlicedWithLogic {
    static let keyLabels: [(key: String, label: String)] = [
        ("layer_height", "Layer height"), ("initial_layer_print_height", "First layer height"), ("wall_loops", "Walls"),
        ("sparse_infill_density", "Infill"), ("sparse_infill_pattern", "Infill pattern"),
        ("top_shell_layers", "Top layers"), ("bottom_shell_layers", "Bottom layers"),
        ("enable_support", "Supports"), ("brim_type", "Brim"), ("nozzle_temperature", "Nozzle temperature"),
        ("hot_plate_temp", "Bed temperature"), ("outer_wall_speed", "Outer wall speed"), ("sparse_infill_speed", "Infill speed"),
    ]

    struct Line: Equatable, Identifiable { var key: String; var label: String; var value: String; var id: String { key } }

    /// The key settings that are present, in the order above. A key the hub did not record is left out, never filled in.
    static func keyLines(_ r: PrintSettingsRecord) -> [Line] {
        keyLabels.compactMap { k in
            r.settings.first { $0.key == k.key }.map { Line(key: k.key, label: k.label, value: display(k.key, $0.value)) }
        }
    }

    /// First line of the chip: "Sliced with OrcaSlicer 2.4.2", or, on a hub that does not say what sliced it, the summary
    /// itself ("Sliced with 0.28 mm · 10% infill ..."). Never the bare words, unless there is nothing at all to say.
    static func chipTitle(_ r: PrintSettingsRecord) -> String {
        if let s = r.slicer, !s.isEmpty { return "Sliced with \(s)" }
        if let s = summary(r) { return "Sliced with \(s)" }
        return "Sliced with"
    }

    /// Second line of the chip: the summary, but only when the first line did not already carry it.
    static func chipSecondLine(_ r: PrintSettingsRecord) -> String? {
        (r.slicer?.isEmpty ?? true) ? nil : summary(r)
    }

    /// One line of the settings a person checks first: "0.28 mm · 10% infill · 3 walls · supports · Snapmaker PLA @U1".
    /// A setting the hub did not record is left out, never guessed.
    static func summary(_ r: PrintSettingsRecord) -> String? {
        func v(_ key: String) -> String? {
            let t = r.settings.first { $0.key == key }?.value.trimmingCharacters(in: .whitespaces)
            return (t?.isEmpty ?? true) ? nil : t
        }
        var parts: [String] = []
        if let h = v("layer_height") { parts.append("\(h) mm") }
        if let d = v("sparse_infill_density") { parts.append((d.hasSuffix("%") ? d : d + "%") + " infill") }
        if let w = v("wall_loops") { parts.append(w == "1" ? "1 wall" : "\(w) walls") }
        if let s = v("enable_support") {
            if s == "1" || s == "yes" || s == "true" { parts.append("supports") }
            else if s == "0" || s == "no" || s == "false" { parts.append("no supports") }
        }
        if let f = v("filament_settings_id") {
            var seen = Set<String>()
            let names = f.split(separator: ",").map { $0.trimmingCharacters(in: CharacterSet.whitespaces.union(CharacterSet(charactersIn: "\"[]"))) }
                .filter { !$0.isEmpty && seen.insert($0).inserted }
            if !names.isEmpty { parts.append(names.joined(separator: ", ")) }
        }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    /// "0" and "1" for the on/off settings read as words; everything else is the hub's own value.
    static func display(_ key: String, _ value: String) -> String {
        if key == "enable_support" { return value == "1" || value == "yes" ? "On" : (value == "0" || value == "no" ? "Off" : value) }
        if key == "brim_type", value == "no_brim" { return "None" }
        if key.hasSuffix("temperature") || key.hasSuffix("_temp") { return value.isEmpty ? value : value + " °C" }
        if key.hasSuffix("_speed") { return value.isEmpty ? value : value + " mm/s" }
        if key == "layer_height" || key == "initial_layer_print_height" { return value + " mm" }
        return value
    }

    /// Every setting whose name or value contains the search text (case-insensitive); all of them for empty text.
    static func filter(_ r: PrintSettingsRecord, _ text: String) -> [PrintSettingsRecord.Entry] {
        let t = text.trimmingCharacters(in: .whitespaces).lowercased()
        guard !t.isEmpty else { return r.settings }
        return r.settings.filter { $0.key.lowercased().contains(t) || $0.value.lowercased().contains(t) }
    }

    static let readOnlyNote = "These are the settings this file was sliced with. To change them, open the model in Make."
}

/// READ-ONLY. Nothing here edits, slices or sends anything.
struct SlicedWithSheet: View {
    let name: String
    let record: PrintSettingsRecord
    @Environment(\.dismiss) private var dismiss
    @State private var search = ""

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Text(SlicedWithLogic.readOnlyNote).font(.ppCaption).foregroundStyle(Theme.muted)
                        .accessibilityIdentifier("slicedWithNote")
                }
                let lines = SlicedWithLogic.keyLines(record)
                if !lines.isEmpty && search.isEmpty {
                    Section("Key settings") {
                        ForEach(lines) { l in
                            LabeledContent(l.label, value: l.value).accessibilityIdentifier("slicedWithKey-\(l.key)")
                        }
                    }
                }
                Section("All \(record.settings.count) settings") {
                    ForEach(SlicedWithLogic.filter(record, search)) { e in
                        LabeledContent(e.key, value: e.value).font(.ppCaption)
                    }
                }
            }
            .searchable(text: $search, prompt: "Search settings")
            .navigationTitle(name.isEmpty ? "Sliced with" : "Sliced with: \(name)")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("Done") { dismiss() } } }
        }
        .accessibilityIdentifier("slicedWithSheet")
    }
}

/// The slicer settings and CAD options for a 3D model attached to a chat message: a file on screen, so the same two controls.
/// Photos and documents get nothing (there is no model to open settings on). Its own view so a test can host it without
/// standing up the whole conversation.
struct ComposerFileTools: View {
    let attachments: [ComposerAttachment]
    var body: some View {
        ForEach(attachments.filter(\.isModelFile)) { a in
            FileToolsBar(source: a.toolsSource, name: a.name, compactOnly: true)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

/// What "CAD options" offers: CHANGE THIS MODEL (the step list, starting from this file), WORK ON THE FILE ITSELF (the model tools),
/// or build a new shape. The first two need the model to be in the Library (the hub takes a Library id), found by matching the
/// file's hub path against the Library list. When it is not there the options are still shown, with a sentence saying why they
/// cannot open: never hidden.
///
/// "CHANGE THIS MODEL" OPENS THE STEP LIST WITH THE FILE AS ITS FIRST STEP (plan E3). Until the hub had a step that starts from a
/// model (the `mesh` step, made by `POST /v1/cad/designs {from_model}`) this button opened the model tools, because opening the
/// workbench "with this file" would have opened a blank design. Now the hub copies the file into a new design and builds it, and the
/// workbench opens on that design: add a hole, a shape, lettering, copies or a mirror, and the model above the list changes as you
/// go. The step list makes a DESIGN, which is one colour; the model tools keep a 3MF's parts and colours and put lettering exactly
/// where you tap, so they stay one tap away as "Work on the file itself".
struct CadOptionsSheet: View {
    enum Pick: Equatable {
        case design
        /// The design the hub made from this file: open it in the workbench.
        case steps(CadRevision)
        case modelWork(ModelWork.Choice)
        case fuse(path: String, name: String)
    }

    @EnvironmentObject private var app: AppModel
    let source: ModelSource?
    let name: String
    let onPick: (Pick) -> Void

    enum Lookup: Equatable { case checking, found(ModelWork.Choice), notIn(String) }

    static let changeTitle = "Change this model"
    static let changeWords = "Opens the design steps with this model as the first step: add holes, shapes, lettering, copies or a mirror, and see it change as you go. It is saved as a new design; this file is not changed."
    static let fileTitle = "Work on the file itself"
    static let fileWords = "Keeps the file's parts and colours: see what is inside, stretch a part, cut a hole, put lettering where you tap, turn, mirror or split. Saved as a new model beside this one."
    static let buildWords = "Start a new design from shapes, step by step. It starts empty."
    @State private var lookup: Lookup = .checking
    /// "Change this model" is asking the Mac to make the design; the hub's words if it could not.
    @State private var starting = false
    @State private var startProblem: String?

    /// The hub path to match, or the sentence saying there is none to match.
    nonisolated static func pathToMatch(_ source: ModelSource?) -> String? {
        if case .hubPath(let p, _)? = source, !FileToolsRoute.isSlicedFile(p) { return p }
        return nil
    }

    static func resolve(source: ModelSource?, name: String, library: () async throws -> [LibraryItem]) async -> Lookup {
        let shown: String = { if case .hubPath(_, let n)? = source, !n.isEmpty { return n }; return name }()
        guard let path = pathToMatch(source) else { return .notIn(ModelWork.notInLibraryWords(shown)) }
        do {
            guard let c = ModelWork.choice(forHubPath: path, in: try await library()) else {
                return .notIn(ModelWork.notInLibraryWords(shown))
            }
            if let why = c.problem { return .notIn(why) }
            return .found(c)
        } catch HubError.notFound {
            return .notIn("This hub has no Library to look in. Update PrinterPilot on your Mac.")
        } catch {
            return .notIn(HubStore.describe(error))
        }
    }

    /// "Fix loose pieces": needs only a 3MF/STL on the hub, not a Library entry. Shown for every file; disabled with a sentence when the
    /// file on screen is not one. Nothing is asked of the hub until it is tapped.
    @ViewBuilder private var fuseOption: some View {
        let target = FuseWork.target(source)
        Button { if let t = target { onPick(.fuse(path: t.path, name: t.name)) } } label: { Text("Fix loose pieces") }
            .ppSecondary().disabled(target == nil)
            .accessibilityIdentifier("cadOptionFuse").uiProbe("cadOptionFuse")
        Text(target == nil ? FuseWork.notAModel
             : "Models built from separate pieces that only touch at their edges, like pixel art, can print as loose islands. Check this one and, for a 3MF, fuse the pieces into a new file. Your original is not changed.")
            .font(.ppCaption).foregroundStyle(Theme.muted)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("CAD options").font(.ppTitle).foregroundStyle(Theme.text)
            Button {
                if case .found(let c) = lookup { Task { await startSteps(c) } }
            } label: { Text(starting ? CadFromModel.startingTitle : Self.changeTitle) }
                .ppPrimary().disabled(starting || { if case .found = lookup { return false }; return true }())
                .accessibilityIdentifier("cadOptionChange").uiProbe("cadOptionChange")
            switch lookup {
            case .checking:
                Text("Checking your Library…").font(.ppCaption).foregroundStyle(Theme.muted)
            case .found:
                Text(Self.changeWords).font(.ppCaption).foregroundStyle(Theme.muted)
                    .accessibilityIdentifier("cadOptionChangeWords")
            case .notIn(let why):
                Text(why).font(.ppCaption).foregroundStyle(Theme.muted).textSelection(.enabled)
                    .accessibilityIdentifier("cadOptionNotInLibrary").uiProbe("cadOptionNotInLibrary")
            }
            if let startProblem {
                Text(startProblem).font(.ppCaptionSemi).foregroundStyle(Theme.danger).textSelection(.enabled)
                    .accessibilityIdentifier("cadOptionChangeProblem")
            }
            Button {
                if case .found(let c) = lookup { onPick(.modelWork(c)) }
            } label: { Text(Self.fileTitle) }
                .ppSecondary().disabled(starting || { if case .found = lookup { return false }; return true }())
                .accessibilityIdentifier("cadOptionLookInside").uiProbe("cadOptionLookInside")
            if case .found = lookup {
                Text(Self.fileWords).font(.ppCaption).foregroundStyle(Theme.muted)
                    .accessibilityIdentifier("cadOptionFileWords")
            }
            Button { onPick(.design) } label: { Text("Build a new shape") }
                .ppSecondary().accessibilityIdentifier("cadOptionBuild").uiProbe("cadOptionBuild")
            Text(Self.buildWords).font(.ppCaption).foregroundStyle(Theme.muted)
                .accessibilityIdentifier("cadOptionBuildWords")
            fuseOption
            Spacer(minLength: 0)
        }
        .padding(Theme.pad)
        .frame(maxWidth: .infinity, alignment: .leading)
        .ppScreen()
        .task {
            let hub = app.hub
            lookup = await Self.resolve(source: source, name: name) {
                guard let hub else { throw HubError.notConfigured }
                return try await hub.library()
            }
        }
    }

    /// The Mac copies the file into a new design and builds it; the workbench then opens on that design. Nothing is saved into
    /// the Library and the file itself is only read.
    private func startSteps(_ c: ModelWork.Choice) async {
        starting = true; startProblem = nil
        defer { starting = false }
        switch await CadFromModel.start(hub: app.hub, model: c) {
        case .success(let rev): onPick(.steps(rev))
        case .failure(let f): startProblem = f.message
        }
    }
}

/// "Change this model": a new design whose first step is the Library model, made by the hub (`POST /v1/cad/designs
/// {from_model}`). No screen here, so it is testable.
@MainActor
enum CadFromModel {
    struct Opening: Identifiable { let revision: CadRevision; var id: String { revision.revision } }
    struct Failure: Error, Equatable { var message: String }

    nonisolated static func body(modelId: String) -> [String: Any] { ["from_model": modelId] }
    static let startingTitle = "Opening the design steps…"
    /// An older hub answers 404, or a 422 saying what a design can start from (it does not know `from_model`).
    static let needsHubUpdate = "Your Mac needs a PrinterPilot update to start a design from a model you already have. You can still work on the file itself."

    static func words(_ error: Error) -> String {
        switch error as? HubError {
        case .notFound?: return needsHubUpdate
        case .server(let status, let message)?:
            if status == 404, message.isEmpty { return needsHubUpdate }
            if status == 422, message.contains("Say what to start from") { return needsHubUpdate }
            return message.isEmpty ? HubStore.describe(error) : message
        default: return HubStore.describe(error)
        }
    }

    static func start(hub: HubAPI?, model: ModelWork.Choice) async -> Result<CadRevision, Failure> {
        guard let hub else { return .failure(Failure(message: "Connect your Mac first. The design is made there.")) }
        do { return .success(try await hub.createCadDesign(fromModel: model.id)) }
        catch { return .failure(Failure(message: words(error))) }
    }
}
