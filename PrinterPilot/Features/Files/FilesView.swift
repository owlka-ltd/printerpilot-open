import SwiftUI

/// File list + recent prints for one printer. Pure data logic lives here so it can be tested.
@MainActor
final class FilesModel: ObservableObject {
    enum Sort: String, CaseIterable, Identifiable {
        case newest = "Newest first", oldest = "Oldest first", name = "Name", size = "Largest first"
        var id: String { rawValue }
    }

    @Published private(set) var files: [HubFile] = []
    @Published private(set) var jobs: [JobSummary] = []
    @Published private(set) var loading = true
    @Published private(set) var error: String?
    @Published var search = ""
    @Published var sort: Sort = .newest

    private let openedWith: HubAPI
    /// The connection at the moment of each load (review B2), so the list keeps loading after a home/away switch.
    private let hubProvider: (@MainActor () -> HubAPI?)?
    var hub: HubAPI { hubProvider?() ?? openedWith }
    private let printerId: String

    init(hub: HubAPI, hubProvider: (@MainActor () -> HubAPI?)? = nil, printerId: String) {
        self.openedWith = hub; self.hubProvider = hubProvider; self.printerId = printerId
    }

    func load() async {
        // THE SPINNER IS FOR THE FIRST LOAD ONLY. A pull-down used to set this too, which swapped the whole list for
        // "Loading files" while the refresh ran; SwiftUI then cancelled the `.refreshable` task, the answer the hub had
        // already sent was dropped as a cancellation, and the list never changed (sweep: a new file on the printer never
        // appeared after a pull). A refresh keeps the list on screen and replaces it when the answer arrives.
        if files.isEmpty { loading = true }
        do {
            files = try await hub.files(printerId: printerId)
            error = nil
        } catch {
            self.error = (error as? HubError) == .notFound ? "This printer has no file list on the hub yet." : HubStore.describe(error)
        }
        // Recent prints are optional: a failure here must not hide the files.
        jobs = Array(((try? await hub.recentJobs(printerId: printerId)) ?? [])
            .sorted { ($0.endedAt ?? .distantPast) > ($1.endedAt ?? .distantPast) }.prefix(20))
        loading = false
    }

    /// The pull-down. Runs the load in its OWN task, so the list is reloaded even if SwiftUI cancels the pull's task
    /// part-way (it does when the screen under it changes); the pull still waits for the answer before it lets go.
    func refresh() async {
        await Task { await self.load() }.value
    }

    var visible: [HubFile] {
        let filtered = search.isEmpty ? files : files.filter { $0.name.localizedCaseInsensitiveContains(search) }
        switch sort {
        case .newest: return filtered.sorted { $0.modified > $1.modified }
        case .oldest: return filtered.sorted { $0.modified < $1.modified }
        case .name: return filtered.sorted { $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending }
        case .size: return filtered.sorted { $0.size > $1.size }
        }
    }

    func metadata(for file: HubFile) async -> FileMetadata? {
        try? await hub.fileMetadata(printerId: printerId, path: file.path)
    }

    /// Every recorded print of this file on this printer, newest first. THROWS when the hub cannot be asked, so the screen
    /// can say so: "no history" and "could not load the history" are different sentences.
    func history(for file: HubFile) async throws -> [PrintRun] {
        FileHistory.runs(for: file.name, in: try await hub.prints(printerId: printerId))
    }

    static func statusColor(_ status: String) -> Color {
        switch status.lowercased() {
        case "completed", "complete", "success": return Theme.success
        case "cancelled", "canceled": return Theme.external
        case "error", "failed": return Theme.danger
        default: return Theme.muted
        }
    }
}

struct FilesView: View {
    let printer: Printer
    let hub: HubAPI
    let store: HubStore

    @Environment(\.dismiss) private var dismiss
    @StateObject private var model: FilesModel
    @StateObject private var commands: PrinterCommandModel
    @State private var selected: HubFile?
    @State private var reprint: JobSummary?
    /// Set when the file is multi-colour: the screen that asks which head prints which colour.
    @State private var colourAsk: StartFlow.Ask?
    /// Said when the file's colours could not be read, so nothing was started (`StartFlow.Plan.cantReadHeads`).
    @State private var startProblem: String?

    init(printer: Printer, hub: HubAPI, store: HubStore) {
        self.printer = printer; self.hub = hub; self.store = store
        let id = printer.id
        _model = StateObject(wrappedValue: FilesModel(hub: hub, hubProvider: { [weak store] in store?.hub }, printerId: id))
        _commands = StateObject(wrappedValue: PrinterCommandModel(
            hub: hub, hubProvider: { [weak store] in store?.hub }, printerId: id,
            printerProvider: { [weak store] in store?.printer(id: id) },
            onChanged: { [weak store] in await store?.reload(id: id) }))
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 12) {
                    if let b = commands.banner {
                        Text(b.text).font(.ppBody).foregroundStyle(b.kind == .success ? Theme.success : Theme.danger)
                            .frame(maxWidth: .infinity, alignment: .leading).accessibilityIdentifier("filesBanner")
                    }
                    if model.loading {
                        ProgressView("Loading files").tint(Theme.mark).padding(.top, 60)
                    } else if let e = model.error, model.files.isEmpty {
                        MessageCard(icon: .x, title: "Can't load files", message: e)
                    } else {
                        SectionLabel("Files on printer (\(model.visible.count))")
                        ForEach(model.visible) { file in
                            Button { selected = file } label: { fileRow(file) }
                                .buttonStyle(.plain)
                                // The row opens the FILE. Its activation point (a VoiceOver double tap) defaulted to its
                                // first child, the picture, whose own tap opens the picture viewer instead.
                                .accessibilityActivationPoint(.center)
                                .accessibilityIdentifier("file-\(file.name)")
                        }
                        if !model.jobs.isEmpty {
                            SectionLabel("Recent prints")
                            ForEach(model.jobs) { jobRow($0) }
                        }
                    }
                }
                .padding(Theme.pad)
            }
            .refreshable { await model.refresh() }
            .searchable(text: $model.search, prompt: "Search files")
            .navigationTitle("Files")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) { Button(role: .close) { dismiss() } }
                ToolbarItem(placement: .topBarTrailing) {
                    Menu {
                        Picker("Sort", selection: $model.sort) {
                            ForEach(FilesModel.Sort.allCases) { Text($0.rawValue).tag($0) }
                        }
                    } label: { Image(systemName: "arrow.up.arrow.down") }
                    .accessibilityLabel("Sort files")
                }
            }
            .sheet(item: $selected) { file in
                FileDetailSheet(file: file, model: model, printerName: printer.name, printerId: printer.id, canStart: printer.can("start"),
                                onStart: {
                                    selected = nil
                                    startFile(path: file.path)
                                },
                                onDelete: PanelLogic.offersDelete(file.path, printer: store.printer(id: printer.id) ?? printer) ? {
                                    selected = nil
                                    Task {
                                        // Asked in words on the sheet; the hub's own card for the same delete is answered for him.
                                        await commands.runConfirmed("delete_file", args: PanelLogic.deleteArgs(path: file.path))
                                        await model.load()
                                    }
                                } : nil)
            }
            .sheet(item: $colourAsk) { ask in
                ColourMapSheet(tools: ask.tools, fileName: ask.displayName,
                                picture: .printerFile(printerId: printer.id, path: ask.path)) { mapping, tools in
                    await startMapped(path: ask.path, mapping: mapping, tools: tools)
                }
            }
            .alert("Nothing was started", isPresented: Binding(get: { startProblem != nil }, set: { if !$0 { startProblem = nil } })) {
                Button("OK", role: .cancel) { startProblem = nil }
            } message: { Text(startProblem ?? "") }
            .sheet(item: $commands.pending) { approval in
                ApprovalCardView(approval: approval, printerName: printer.name,
                                 onApprove: { Task { await commands.approve() } }, onDecline: { commands.decline() })
                    .presentationDetents([.fraction(0.82), .large])
            }
            .alert("Print again?", isPresented: Binding(get: { reprint != nil }, set: { if !$0 { reprint = nil } })) {
                Button("Cancel", role: .cancel) { reprint = nil }
                Button("Print") {
                    if let j = reprint { startFile(path: j.file) }
                    reprint = nil
                }
            } message: { Text("Start printing \(reprint?.file ?? "") again?") }
        }
        .task { await model.load() }
    }

    /// Both start routes on this screen go through here. `StartFlow` decides whether the colour screen is needed;
    /// the single-colour answer runs the same command, with the same arguments, as before.
    private func startFile(path: String) {
        Task {
            switch await StartFlow.plan(hub: hub, printerId: printer.id, path: path) {
            case .startNow:
                await commands.run("start", args: StartFlow.args(path: path, mapping: nil))
            case .askColours(let tools):
                colourAsk = StartFlow.Ask(path: path, printerId: printer.id, tools: tools)
            case .cantReadHeads:
                startProblem = StartFlow.cantReadWords
            }
        }
    }

    /// The mapped start still goes through `PrinterCommandModel`, so a 428 still brings up the approval card.
    /// Returns a problem for the colour screen to show, or nil when it went through (or the card took over).
    private func startMapped(path: String, mapping: [Int], tools: [Int]) async -> String? {
        let before = commands.lastResult?.id
        await commands.run("start", args: StartFlow.args(path: path, mapping: mapping, tools: tools))
        if commands.pending != nil { colourAsk = nil; return nil }
        guard let r = commands.lastResult, r.id != before else { return "Couldn't start the print. Nothing was sent." }
        return r.error
    }

    private func fileRow(_ f: HubFile) -> some View {
        Card(padding: 12) {
            HStack(spacing: 12) {
                FilePicture(request: .printerFile(printerId: printer.id, path: f.path), width: 44, opens: false)
                VStack(alignment: .leading, spacing: 3) {
                    let n = PrintName.of(file: f.name)
                    PrintTitleLines(title: n.title, detail: n.detail)
                    if f.verdict?.best == true {
                        Pill(text: PilotFolderLogic.bestPickText).fixedSize().accessibilityIdentifier("bestPickPill-\(f.name)")
                    }
                    HStack(spacing: 8) {
                        Text(f.sizeString).font(.ppCaption).foregroundStyle(Theme.muted)
                        Text(f.modified.formatted(date: .abbreviated, time: .shortened)).font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    // WHICH OF THESE IS THE GOOD ONE, in the hub's words; nothing when the hub has nothing to say.
                    if let note = PilotFolderLogic.line(f.verdict) {
                        Text(note.text)
                            .font(.ppCaptionSemi).foregroundStyle(PilotFolderView.colour(note.tone))
                            .lineLimit(3).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("fileVerdict-\(f.name)")
                    }
                }
                Spacer(minLength: 0)
                LineIcon(name: .chevron, size: 14, stroke: 2, color: Theme.muted)
            }
        }
    }

    private func jobRow(_ j: JobSummary) -> some View {
        let color = FilesModel.statusColor(j.status)
        return Card(padding: 12) {
            HStack(spacing: 10) {
                FilePicture(request: .printerFile(printerId: printer.id, path: j.file), width: 44)
                Circle().fill(color).frame(width: 9, height: 9)
                VStack(alignment: .leading, spacing: 2) {
                    let name = PrintName.of(file: j.file)
                    PrintTitleLines(title: name.title, detail: name.detail)
                    HStack(spacing: 8) {
                        Text(j.status.capitalized).font(.ppCaptionSemi).foregroundStyle(color)
                        Text(Format.duration(j.durationS)).font(.ppCaption).foregroundStyle(Theme.muted)
                        if let end = j.endedAt { Text(end.formatted(date: .abbreviated, time: .shortened)).font(.ppCaption).foregroundStyle(Theme.muted) }
                    }
                }
                Spacer(minLength: 0)
                if printer.can("start") {
                    Button("Re-print") { reprint = j }.ppControl().controlSize(.small)
                        .accessibilityIdentifier("reprint-\(j.jobId)")
                }
            }
        }
    }
}

struct FileDetailSheet: View {
    let file: HubFile
    @ObservedObject var model: FilesModel
    let printerName: String
    var printerId: String? = nil
    let canStart: Bool
    let onStart: () -> Void
    /// Delete this file from the printer, or nil when the printer cannot. Confirmed here in words first.
    var onDelete: (() -> Void)? = nil

    @Environment(\.dismiss) private var dismiss
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @State private var meta: FileMetadata?
    @State private var confirm = false
    @State private var confirmDelete = false
    @State private var library: [LibraryItem] = []
    @State private var viewing: ModelViewRequest?
    @State private var history: HistoryState = .loading
    /// "Add to queue" for the file ON the printer: it is started where it is and never uploaded, so only queues that feed this printer.
    @State private var queuing = false

    enum HistoryState: Equatable { case loading, runs([PrintRun]), failed(String) }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    FilePicture(request: meta?.thumbnailUrl.map { PictureRequest(url: $0, kind: JobsLogic.kind(ofFile: file.name)) }
                                    ?? .printerFile(printerId: printerId ?? "", path: file.path),
                                width: 220, height: 200, corner: 16,
                                model: ModelAccess.request(file: file.name, library: library, printerId: printerId, files: file.kept),
                                expandsOnRotate: true, openTitle: file.name)
                        .frame(maxWidth: .infinity)
                    Text(file.name).font(.ppTitle).foregroundStyle(Theme.text)
                    // G-code on the printer holds no model; the model it was made from does. The hub's own link (`kept.source`) wins
                    // over a same-name Library match, and the name still works against an older hub. With no model the tools draw
                    // nothing (never a button that can only refuse).
                    let access = ModelAccess.request(file: file.name, library: library, printerId: printerId, files: file.kept)
                    if let access {
                        SeeModelButton(identifier: "fileSeeModel") { viewing = access }
                    }
                    FileToolsBar(source: access?.source, name: file.name, preferredPrinterId: printerId)
                    Card {
                        VStack(spacing: 10) {
                            row("Size", file.sizeString)
                            row("Modified", file.modified.formatted())
                            if let s = meta?.estimatedTimeS, s > 0 { row("Est. time", Format.duration(s)) }
                            if let g = meta?.filamentWeightG, g > 0 {
                                row("Filament", String(format: "%.1f g (%.1f m)", g, (meta?.filamentTotalMm ?? 0) / 1000))
                            }
                            if let h = meta?.layerHeight, h > 0 { row("Layer height", String(format: "%.2f mm", h)) }
                            if let h = meta?.objectHeight, h > 0 { row("Object height", String(format: "%.1f mm", h)) }
                            if let s = meta?.slicer, !s.isEmpty { row("Slicer", s) }
                        }
                    }
                    if canStart {
                        Button("Print this file") { confirm = true }.ppPrimary().accessibilityIdentifier("printThisFile")
                    }
                    if canStart, let pid = printerId {
                        Button("Add to a queue") { queuing = true }
                            .ppSecondary()
                            .accessibilityIdentifier("addFileToQueue")
                            .sheet(isPresented: $queuing) {
                                QueuePickerSheet(title: file.name, feeding: pid) { qid in
                                    AddToQueueRequest(name: file.name, queue: qid, printerFile: .init(printer: pid, path: file.path))
                                }
                                .environmentObject(app.queue).environmentObject(store)
                            }
                    }
                    if onDelete != nil {
                        Button(role: .destructive) { confirmDelete = true } label: {
                            Text("Delete from \(printerName)").font(.ppHeadline).foregroundStyle(Theme.danger).frame(maxWidth: .infinity)
                        }
                        .ppControl().controlSize(.large).accessibilityIdentifier("deleteThisFile")
                    }
                    printHistory
                }
                .padding(Theme.pad)
            }
            .navigationTitle("File details")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("Done") { dismiss() } } }
            .alert("Start print?", isPresented: $confirm) {
                Button("Cancel", role: .cancel) {}
                Button("Print", role: .destructive) { onStart() }
            } message: { Text("Start printing \(file.name) on \(printerName)?") }
            .confirmationDialog("Delete \(file.name)?", isPresented: $confirmDelete, titleVisibility: .visible) {
                Button("Delete from \(printerName)", role: .destructive) { onDelete?() }
                Button("Keep it", role: .cancel) {}
            } message: {
                Text("This removes it from the printer's own storage and cannot be undone from here. Any copy on your Mac is not touched.")
            }
        }
        .task { meta = await model.metadata(for: file) }
        .task { await loadHistory() }
        .task { if let items = try? await app.hub?.library() { library = items } }
        .sheet(item: $viewing) { r in ModelViewerSheet(source: r.source, preferredPrinterId: r.printerId, plateOf: r.plate) }
    }

    private func loadHistory() async {
        history = .loading
        do { history = .runs(try await model.history(for: file)) }
        catch { history = .failed("\(FileHistory.loadingFailed). \(HubStore.describe(error))") }
    }

    /// EVERY RECORDED PRINT OF THIS FILE, newest first, each with the same story and pictures as Print details: every
    /// pause and error in time order with layers, and the video. The newest is open; the rest open on a tap and load
    /// only then.
    @ViewBuilder private var printHistory: some View {
        switch history {
        case .loading:
            ProgressView().tint(Theme.mark).frame(maxWidth: .infinity)
        case .failed(let why):
            Card(padding: 14) {
                VStack(alignment: .leading, spacing: 8) {
                    Text(why).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("fileHistoryProblem")
                    Button("Try again") { Task { await loadHistory() } }
                        .ppSmall()
                        .accessibilityIdentifier("fileHistoryRetry")
                }
            }
        case .runs(let runs):
            SectionLabel(runs.count > 1 ? "Print history (\(runs.count) prints)" : "Print history")
                .accessibilityAddTraits(.isHeader)
            if runs.isEmpty {
                Text(FileHistory.nothingRecorded).font(.ppCaption).foregroundStyle(Theme.muted)
                    .accessibilityIdentifier("fileHistoryEmpty")
            }
            ForEach(Array(runs.enumerated()), id: \.element.id) { i, run in
                FileRunCard(run: run, printer: printerId.flatMap { store.printer(id: $0) }, printerName: printerName,
                            hub: model.hub, startOpen: i == 0)
            }
        }
    }

    private func row(_ k: String, _ v: String) -> some View {
        HStack { Text(k).font(.ppCaption).foregroundStyle(Theme.muted); Spacer(); Text(v).font(.ppCaptionSemi).foregroundStyle(Theme.text) }
    }
}

/// One print of a file: a header (how it ended, when, how many pauses and errors) that opens into `JobDetailContent`.
private struct FileRunCard: View {
    let run: PrintRun
    let printer: Printer?
    let printerName: String
    let startOpen: Bool
    @StateObject private var loader: JobDetailLoader
    @State private var open: Bool
    /// Loaded once, on first open. A print still in progress is therefore as of that moment; File details is for PAST prints.
    @State private var started = false

    init(run: PrintRun, printer: Printer?, printerName: String, hub: HubAPI, startOpen: Bool) {
        self.run = run; self.printer = printer; self.printerName = printerName; self.startOpen = startOpen
        _loader = StateObject(wrappedValue: JobDetailLoader(run: run, printerName: printer?.name ?? printerName, hub: hub))
        _open = State(initialValue: startOpen)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Button { open.toggle() } label: {
                Card(padding: 14) {
                    HStack(spacing: 10) {
                        VStack(alignment: .leading, spacing: 6) {
                            HStack(spacing: 8) {
                                Pill(text: loader.detail.headline, color: loader.detail.headlineTone.color).fixedSize()
                                Text([printer?.name ?? printerName, Format.relative(run.startedAt)].joined(separator: " · "))
                                    .font(.ppCaption).foregroundStyle(Theme.muted)
                            }
                            if let t = FileHistory.tally(of: run) {
                                Text(t).font(.ppCaptionSemi).foregroundStyle(Theme.text)
                            }
                        }
                        Spacer(minLength: 0)
                        LineIcon(name: .chevron, size: 14, stroke: 2, color: Theme.muted)
                            .rotationEffect(.degrees(open ? 90 : 0))
                    }
                }
            }
            .buttonStyle(.plain)
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(.isButton)
            .accessibilityValue(open ? "expanded" : "collapsed")
            .accessibilityIdentifier("fileRun-\(run.printId)")
            if open {
                JobDetailContent(loader: loader, run: run, printer: printer) { EmptyView() }
            }
        }
        .task(id: open) {
            guard open, !started else { return }
            started = true
            await loader.load()
        }
    }
}
