import SwiftUI

/// What a print's render opens in Make (see `PrintRenderTarget`). Never an alert: a model, or the kept G-code, or the hub still
/// fetching it, or an honest sentence plus the search for the original.
@MainActor
final class PrintRenderModel: ObservableObject {
    let request: PrintRenderRequest
    @Published private(set) var files: PrintFiles?
    @Published private(set) var library: [LibraryItem]?
    @Published private(set) var loaded = false
    @Published private(set) var settings: PrintSettingsRecord?
    private var settingsFor: String?
    /// The picture at the top, chosen ONCE when the hub first answers (and again only when the customer links a model), so it never
    /// flips source while the sheet keeps asking.
    @Published private(set) var picture: PictureRequest?
    private let hubProvider: () -> HubAPI?

    init(request: PrintRenderRequest, hubProvider: @escaping () -> HubAPI?) {
        self.request = request; self.hubProvider = hubProvider
    }

    var target: PrintRenderTarget { .decide(files: files, file: request.file, library: library) }

    /// Asks the hub what it keeps of this print, and keeps asking while the G-code is still coming.
    func load() async {
        guard let hub = hubProvider() else {
            loaded = true
            if picture == nil { picture = PrintRenderPicture.choose(target: target, request: request) }
            return
        }
        library = try? await hub.library()
        var tries = 0
        while !Task.isCancelled {
            if let f = try? await hub.printFiles(printerId: request.printerId, file: request.file, startedAt: nil) { files = f }
            loaded = true
            if picture == nil { picture = PrintRenderPicture.choose(target: target, request: request) }
            await loadSettings(hub)
            guard target.isFetching, tries < 200 else { return }
            tries += 1
            try? await Task.sleep(nanoseconds: 3_000_000_000)
        }
    }

    private func loadSettings(_ hub: HubAPI) async {
        guard let g = target.keptGcode?.path, g != settingsFor else { return }
        settingsFor = g
        settings = try? await hub.gcodeSettings(path: g)
    }

    /// The customer chose this model: the hub links it for good and answers the print's updated `files`.
    func link(path: String?, libraryId: String?, scale: Double?) async throws {
        guard let hub = hubProvider() else { throw HubError.notFound }
        files = try await hub.linkPrintFile(printerId: request.printerId, file: request.file, path: path,
                                            libraryId: libraryId, scale: scale)
        picture = PrintRenderPicture.choose(target: target, request: request)
    }

    func findOriginal() async throws -> FindOriginalResult {
        guard let hub = hubProvider() else { throw HubError.notFound }
        return try await hub.findOriginal(printerId: request.printerId, file: request.file, online: true)
    }
}

struct PrintRenderSheet: View {
    let request: PrintRenderRequest
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var arrivals: ArrivalsModel
    @Environment(\.dismiss) private var dismiss
    @StateObject private var model: PrintRenderModel
    @State private var viewing: ModelViewRequest?
    @State private var layers: LayerRequest?
    @State private var finding = false
    @State private var addingToQueue = false
    /// A model just linked, opened once the find sheet has finished closing (two sheets cannot be up at once).
    @State private var openAfterFind: ModelViewRequest?

    init(request: PrintRenderRequest, hubProvider: @escaping () -> HubAPI?) {
        self.request = request
        _model = StateObject(wrappedValue: PrintRenderModel(request: request, hubProvider: hubProvider))
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    heroPicture
                    let shown = PrintName.of(file: request.file)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(shown.title).font(.ppTitle).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        if let d = shown.detail { Text(d).font(.ppCaption).foregroundStyle(Theme.muted) }
                    }
                    if !model.loaded {
                        HStack(spacing: 8) { ProgressView(); Text("Asking the hub what it kept of this print…").font(.ppCaption).foregroundStyle(Theme.muted) }
                            .accessibilityIdentifier("printRenderLoading")
                    } else {
                        content(model.target)
                    }
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .navigationTitle("This print")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("Done") { dismiss() }.accessibilityIdentifier("printRenderDone") } }
            .task { await model.load() }
            .navigationDestination(item: $siteTarget) { t in
                SiteBrowserView(site: t.site, open: t.url, hubProvider: { [weak app] in app?.hub },
                                onSendToMake: { h in arrivals.handOver(h); arrivals.openPrint = nil })
            }
        }
        .sheet(item: $viewing) { r in
            ModelViewerSheet(source: r.source, preferredPrinterId: r.printerId, plateOf: r.plate).environmentObject(app)
        }
        .layersSheet($layers)
        .sheet(isPresented: $finding, onDismiss: {
            if let r = openAfterFind { openAfterFind = nil; viewing = r }
        }) {
            FindOriginalSheet(model: model, onLinked: { openAfterFind = $0; finding = false },
                              onOpenSite: { siteTarget = $0; finding = false })
                .environmentObject(app)
        }
        .sheet(isPresented: $addingToQueue) {
            if let g = model.target.keptGcode {
                NavigationStack { GcodePrinterChoice(path: g.path, name: g.name, onDone: { addingToQueue = false }) }
                    .environmentObject(app).environmentObject(app.store).environmentObject(app.queue)
            }
        }
    }

    @State private var siteTarget: SiteTarget?

    /// The model's render (or the print's own picture). Tapping opens something you can turn and zoom: the model in 3D, else the
    /// kept G-code in 3D; the flat picture only when the hub has neither.
    @ViewBuilder private var heroPicture: some View {
        let req = model.picture ?? .currentJob(printerId: request.printerId, file: request.file, large: true)
        let tap = model.loaded ? model.target.tap : .flatPicture
        Group {
            if tap == .flatPicture {
                FilePicture(request: req, width: 220, corner: 16, expandsOnRotate: true, openTitle: request.file)
            } else {
                Button { openFromPicture(tap) } label: {
                    FilePicture(request: req, width: 220, corner: 16, opens: false)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Picture of the print. Open it in 3D")
            }
        }
        .frame(maxWidth: .infinity)
        .accessibilityIdentifier("printRenderPicture")
    }

    private func openFromPicture(_ tap: PrintRenderTarget.Tap) {
        switch (tap, model.target) {
        case (.model3D, .model(let path, let name, _, _)):
            viewing = ModelViewRequest(source: .hubPath(path, name: name), printerId: request.printerId, plate: request.plateRef)
        case (.gcode3D, _):
            if let g = model.target.keptGcode, let r = LayerRequest(path: g.path, name: g.name) { layers = r }
        default: break
        }
    }

    struct SiteTarget: Identifiable, Hashable {
        let site: ModelSite
        let url: URL
        var id: String { url.absoluteString }
    }

    @ViewBuilder private func content(_ target: PrintRenderTarget) -> some View {
        switch target {
        case .model(let path, let name, let scale, _):
            if let words = PrintedAt.words(scale) {
                Label(words, systemImage: "arrow.up.left.and.arrow.down.right")
                    .font(.ppBodyMedium).foregroundStyle(Theme.text)
                    .accessibilityIdentifier("printRenderPrintedAt")
            }
            Text("Model: \(name)").font(.ppCaption).foregroundStyle(Theme.muted)
            Button("See it in 3D") {
                // ALWAYS the print, never just its model: the plate hint is what draws every copy at the printed scale.
                viewing = ModelViewRequest(source: .hubPath(path, name: name), printerId: request.printerId,
                                           plate: request.plateRef)
            }
            .ppPrimary().accessibilityIdentifier("printRenderSee3D")
            FileToolsBar(source: .hubPath(path, name: name), name: name, preferredPrinterId: request.printerId)
            gcodeTools(target)
        case .keptGcode:
            if let g = target.keptGcode, let r = LayerRequest(path: g.path, name: g.name) {
                Button("See it in 3D") { layers = r }
                    .ppPrimary().accessibilityIdentifier("printRenderSee3D")
            }
            gcodeTools(target)
            originalLine
        case .fetching(let sentence, let progress):
            VStack(alignment: .leading, spacing: 8) {
                Text(sentence).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                if let progress { ProgressView(value: progress) } else { ProgressView() }
            }
            .accessibilityIdentifier("printRenderFetching")
            originalLine
        case .nothingKept(let sentence):
            Text(sentence).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("printRenderNothingKept")
            findButton
        }
    }

    /// ONE quiet line and the way to fix it. Never an alert.
    @ViewBuilder private var originalLine: some View {
        Text(PrintRenderTarget.originalNotFoundLine).font(.ppCaption).foregroundStyle(Theme.muted)
            .accessibilityIdentifier("printRenderNotFound")
        findButton
    }

    private var findButton: some View {
        Button(PrintRenderTarget.findOriginalButton) { finding = true }
            .ppSecondary().accessibilityIdentifier("printFindOriginal")
    }

    /// What the kept G-code offers, each as a clear labelled button: the settings it was sliced with (read-only), its layers,
    /// the queue. (A model's own slicer settings and CAD options are `FileToolsBar` above.)
    @ViewBuilder private func gcodeTools(_ target: PrintRenderTarget) -> some View {
        if let g = target.keptGcode {
            if case .keptGcode = target {
                FileToolsBar(source: nil, name: g.name, recordedSettings: model.settings)
            }
            if let r = LayerRequest(path: g.path, name: g.name) {
                Button { layers = r } label: { Label("Layers", systemImage: "square.3.layers.3d") }
                    .ppSecondary().accessibilityIdentifier("printRenderLayers")
            }
            Button("Add to the queue") { addingToQueue = true }
                .ppSecondary().accessibilityIdentifier("printRenderQueue")
        }
    }
}

/// "Find the original": the Mac first, each with its picture and the hub's reason; then MakerWorld and Printables. Nothing is
/// linked until the customer picks it.
struct FindOriginalSheet: View {
    @ObservedObject var model: PrintRenderModel
    /// A model was chosen and linked: open it.
    let onLinked: (ModelViewRequest) -> Void
    let onOpenSite: (PrintRenderSheet.SiteTarget) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var result: FindOriginalResult?
    @State private var problem: String?
    @State private var linking: String?

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if let result {
                        results(result)
                    } else if let problem {
                        Text(problem).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("findOriginalProblem")
                        Button("Try again") { Task { await run() } }.ppSecondary()
                    } else {
                        HStack(spacing: 10) { ProgressView(); Text(FindOriginalWords.spinner).font(.ppBody).foregroundStyle(Theme.muted) }
                            .accessibilityIdentifier("findOriginalSpinner")
                    }
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .navigationTitle("Find the original")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("Done") { dismiss() } } }
            .task { await run() }
        }
    }

    private func run() async {
        problem = nil; result = nil
        do { result = try await model.findOriginal() }
        catch { problem = "The search did not finish: \(HubStore.describe(error)) The G-code is still here and still works." }
    }

    @ViewBuilder private func results(_ r: FindOriginalResult) -> some View {
        if let n = r.shapeNote, !n.isEmpty { Text(n).font(.ppCaption).foregroundStyle(Theme.muted) }
        if !FindOriginalWords.hasAnything(r) {
            Text(FindOriginalWords.nothingFound(r)).font(.ppBody).foregroundStyle(Theme.text)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("findOriginalNothing")
        }
        if !r.local.isEmpty {
            SectionLabel("On this Mac")
            ForEach(r.local) { c in localRow(c) }
        }
        if !r.online.isEmpty {
            SectionLabel("On MakerWorld and Printables")
            ForEach(Array(r.online.enumerated()), id: \.element.id) { i, c in onlineRow(c, index: i) }
        }
        if let n = r.onlineNote, !n.isEmpty { Text(n).font(.ppCaption).foregroundStyle(Theme.muted) }
    }

    private func localRow(_ c: FindOriginalResult.LocalCandidate) -> some View {
        Button { Task { await pick(c) } } label: {
            HStack(alignment: .top, spacing: 12) {
                FilePicture(request: .file(path: c.path, kind: JobsLogic.kind(ofFile: c.path)), width: 72, height: 72, corner: 12)
                VStack(alignment: .leading, spacing: 3) {
                    Text(c.name).font(.ppBodyMedium).foregroundStyle(Theme.text).lineLimit(2)
                    if !c.where.isEmpty { Text(c.where).font(.ppCaption).foregroundStyle(Theme.muted) }
                    if let s = FindOriginalWords.scaleLine(c) { Text(s).font(.ppCaptionSemi).foregroundStyle(Theme.darkGrey) }
                    if !c.why.isEmpty {
                        Text(c.why).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }
                }
                Spacer(minLength: 0)
                if linking == c.path { ProgressView() }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(linking != nil)
        .accessibilityIdentifier("findOriginalLocal-\(c.name)")
    }

    private func onlineRow(_ c: FindOriginalResult.OnlineCandidate, index: Int) -> some View {
        Button {
            if let url = URL(string: c.url), let site = ModelSite(rawValue: c.site) { onOpenSite(.init(site: site, url: url)) }
        } label: {
            HStack(alignment: .top, spacing: 12) {
                FilePicture(request: .remote(c.pictureUrl, whyNone: "This site gave no picture."), width: 72, height: 72, corner: 12)
                VStack(alignment: .leading, spacing: 3) {
                    Text(c.title).font(.ppBodyMedium).foregroundStyle(Theme.text).lineLimit(2)
                    Text([ModelSite(rawValue: c.site)?.title ?? c.site, c.designer].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · "))
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                }
                Spacer(minLength: 0)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("findOriginalOnline-\(index)")
    }

    private func pick(_ c: FindOriginalResult.LocalCandidate) async {
        linking = c.path; defer { linking = nil }
        do {
            try await model.link(path: c.libraryId == nil ? c.path : nil, libraryId: c.libraryId, scale: c.scale)
            onLinked(ModelViewRequest(source: .hubPath(c.path, name: c.name), printerId: model.request.printerId,
                                      plate: model.request.plateRef))
        } catch {
            problem = "That model could not be linked: \(HubStore.describe(error))"
            result = nil
        }
    }
}
