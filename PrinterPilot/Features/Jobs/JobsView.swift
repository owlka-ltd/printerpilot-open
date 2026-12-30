import SwiftUI

/// One timeline through now. What is still to come runs forwards from the present (Up next); what has
/// finished runs backwards from it (newest first). A divider marks the present. The queue never starts a print
/// by itself: a printer cannot know its bed is clear. When one is free and a job is next, this says so and one
/// tap starts it. Tap a finished print to see how it went; its menu prints it again or queues it.
struct JobsView: View {
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @EnvironmentObject private var alertsRead: AlertReadState
    @EnvironmentObject private var queue: QueueModel
    @State private var adding = false
    @State private var showAlerts = false
    @State private var showSettings = false
    @State private var editMode: EditMode = .inactive
    @State private var runs: [PrintRun] = []
    @State private var historyLoaded = false
    @State private var historyError: String?
    /// The print whose details are open. Held in an object this view does NOT observe (UX sweep): as `@State`, the tap that
    /// opens Print details re-ran this whole body first (every printer group, its pictures, the Library name matches, the
    /// action cards) on the tap's own main-thread turn, before the sheet could draw a frame.
    @State private var detail = JobDetailOpen()
    @State private var reprinting: PrintRun?
    @State private var adapting: AdaptFlowModel?
    /// The queue row the open adapt flow is preparing, so its "Add to the queue" puts the prepared file IN THAT ROW'S PLACE.
    @State private var adaptingReplaces: String?
    @State private var managing = false
    @State private var renamingEntry: QueueEntry?
    @State private var renameText = ""
    /// A queued site link being prepared: the page opens, and the model it hands over is prepared in the link's place.
    @State private var preparingLink: LinkPrepare?
    /// The model open in the 3D viewer, and the Library it is looked up in for files that only carry a name.
    @State private var viewing: ModelViewRequest?
    /// The G-code of a queued job whose layers are open ("Layers" on its row).
    @State private var queueLayers: LayerRequest?
    @State private var library: [LibraryItem] = []
    /// The hub's files link for each RUNNING print (it has no History row yet), keyed `printerId|file`.
    @State private var runningFiles: [String: PrintFiles] = [:]
    /// The customer's PrinterPilot folder, for the picture a slicer left inside the file that printed. Best
    /// effort: a hub with no folder chosen, or an older one with no such route, leaves this empty and every
    /// row draws its kind icon (`JobsLogic.thumbnail`).
    @State private var folderFiles: [PilotFile] = []
    /// The finished/unreported split, sorted once and kept until its inputs change (review A14).
    @State private var sectionsMemo = JobsLogic.SectionsMemo()
    /// The ONE model page (redesign): a stuck job's "Prepare again", "Prepare again for <printer>", a past print's "Open the
    /// model". Pushed onto this tab.
    @State private var openPage: ModelPageRequest?
    /// "Print on a different printer" open for a queued job.
    @State private var elsewhere: ElsewhereAsk?
    /// History, one tap from the bottom of the per-printer groups.
    @State private var showHistory = false
    /// "Print again" asked from a print's own page (see `JobDetailView.onPrintAgain`).
    @State private var reprintingFromDetail: PrintRun?

    /// `previewRuns` seeds the finished-prints list without a hub, for hosted tests; the app always passes none.
    init(previewRuns: [PrintRun] = [], showingHistory: Bool = false) {
        _runs = State(initialValue: previewRuns)
        _showHistory = State(initialValue: showingHistory)
        previewing = !previewRuns.isEmpty
    }
    /// True when the runs were handed in for a test: the hub's own history must not replace them.
    private let previewing: Bool

    var body: some View {
        let plan = QueuePlan.derive(printers: store.printers)
        // A print is in exactly ONE section: the live rows, plus a row for each recorded-but-unreported run, then Finished.
        let sections = sectionsMemo.sections(runs: runs, printers: store.printers,
                                             liveRowPrinterIds: Set(plan.running.map(\.printerId)))
        let done = sections.finished
        NavigationStack {
            List {
                if store.orderSaveProblem != nil { row { PrinterOrderNotice(store: store) } }
                if let notice = queue.notice {
                    row { problemCard(notice).accessibilityIdentifier("queueNotice") }
                }
                switch queue.phase {
                case .unavailable(let why):
                    row {
                        MessageCard(icon: .queue, title: "The queue isn't available", message: why)
                            .accessibilityIdentifier("queueUnavailable")
                    }
                case .idle, .loading:
                    row { ProgressView().tint(Theme.mark).frame(maxWidth: .infinity).padding(.vertical, 6).uiProbe("jobsLoading") }
                case .ready:
                    EmptyView()
                }
                // ONE GROUP PER PRINTER, in the Printers order (phone-11): its Now and its Next. Then History.
                ForEach(JobsByPrinter.groups(printers: store.printers, entries: queue.entries, queues: queue.queues,
                                             running: plan.running)) { g in
                    row {
                        if let pid = g.printerId {
                            groupCard(g, unreported: sections.unreported).printerDropTarget(id: pid, store: store)
                        } else {
                            groupCard(g, unreported: sections.unreported)
                        }
                    }
                }
                row { historyRow(done) }
            }
            .jobsListChrome()
            // REMOVE HAS UNDO: pinned at the foot, so it is seen wherever the removed row was.
            .safeAreaInset(edge: .bottom) {
                if let gone = queue.undoable {
                    HStack(spacing: 12) {
                        Text("Removed \(PrintName.of(file: gone.name).title)").font(.ppBodyMedium).foregroundStyle(Theme.text)
                            .lineLimit(1)
                        Spacer(minLength: 8)
                        Button("Undo") { Task { await queue.undoRemove() } }
                            .ppSmall(tint: Theme.mark)
                            .accessibilityIdentifier("queueUndoRemove")
                    }
                    .padding(.horizontal, 16).padding(.vertical, 12)
                    .background(RoundedRectangle(cornerRadius: 16, style: .continuous).fill(Theme.surface)
                        .shadow(color: .black.opacity(0.12), radius: 8, y: 2))
                    .padding(.horizontal, Theme.pad).padding(.bottom, 8)
                    .accessibilityElement(children: .contain)
                    .accessibilityIdentifier("queueUndoBar")
                }
            }
            .environment(\.editMode, $editMode)
            .refreshable {
                await store.refresh(); await queue.refresh(); await loadHistory()
            }
            .ppScreen()
            // "Everything done by ..." is the subtitle. The bar gives it one line, so `headerLine` keeps it short.
            .navigationDestination(item: $openPage) { r in
                ModelPageView(model: ModelPageModel(request: r, hubProvider: { [weak app] in app?.hub },
                                                    printersProvider: { [weak store] in store?.printers ?? [] }))
            }
            .navigationDestination(isPresented: $showHistory) { historyList(done) }
            .ppTabToolbar(title: "Jobs",
                          subtitle: JobsByPrinter.headerLine(lastFinishWords: plan.lastFinishWords,
                                                             notStarted: queue.entries.filter { $0.printingNow == nil }.count),
                          alertCount: alertsRead.unreadCount(ids: store.alertFeedIds),
                          onAlerts: { showAlerts = true },
                          onSettings: { showSettings = true })
            .sheet(isPresented: $adding) { QueueAddSheet() }
            .sheet(isPresented: $showAlerts) { AlertsView() }
            .sheet(isPresented: $showSettings) { SettingsView() }
        }
        .task { await queue.refresh() }
        .task(id: store.printers.map(\.id)) { await loadHistory() }
        .layersSheet($queueLayers)
        .sheet(item: $elsewhere) { ask in
            QueueElsewhereSheet(ask: ask, source: PrepareAgain.source(for: ask.entry, library: library),
                                printers: store.printers,
                                needsYou: Set((store.overviewState.overview?.printers ?? [])
                                    .filter { ["needs_you", "check_needed"].contains($0.group) }.map(\.id))) { request in
                elsewhere = nil
                openPage = request
            }
        }
        .sheet(item: $reprinting) { r in
            // "Print on a different printer" ends on THE ONE MODEL PAGE with that printer chosen. Nothing is started from the sheet.
            ReprintSheet(run: r, onOptimise: { request in
                reprinting = nil
                openPage = request
            })
            .environmentObject(queue).environmentObject(store).environmentObject(app)
        }
        .sheet(item: $adapting, onDismiss: { adaptingReplaces = nil }) { flow in
            AdaptSheet(model: flow, replaces: adaptingReplaces)
                .environmentObject(app).environmentObject(store).environmentObject(queue)
        }
        // PRINT OPENS ONE START SHEET: the trays on a multi-tool Bambu, else the plain sheet. Neither starts anything by
        // itself. A Try again / Send anyway that needs trays opens the tray sheet here too (origin "jobs").
        .printStartSheets(queue: queue, origin: "jobs") { [weak store] id in store?.printer(id: id)?.name }
        .sheet(isPresented: $managing) {
            ManageQueuesSheet().environmentObject(queue).environmentObject(store)
        }
        .sheet(item: $preparingLink, onDismiss: { finishLinkPrepare() }) { prep in
            NavigationStack {
                SiteBrowserView(site: prep.site, open: URL(string: prep.url), hubProvider: { [weak app] in app?.hub },
                                onSendToMake: { prep.received($0) })
            }
            .environmentObject(app).environmentObject(store).environmentObject(queue).environmentObject(app.lists)
        }
        .alert("Rename this job", isPresented: Binding(get: { renamingEntry != nil }, set: { if !$0 { renamingEntry = nil } })) {
            TextField("Name", text: $renameText)
            Button("Save") {
                if let e = renamingEntry { let name = renameText; Task { await queue.rename(entry: e.id, to: name) } }
                renamingEntry = nil
            }
            Button("Cancel", role: .cancel) { renamingEntry = nil }
        }
        .sheet(item: $viewing) { r in
            ModelViewerSheet(source: r.source, preferredPrinterId: r.printerId, plateOf: r.plate)
                .environmentObject(app).environmentObject(store)
        }
        // Tap a print, finished or running, to see everything the hub recorded about it. From there the picture can go
        // full screen, which is the playback this tap used to open directly.
        .background {
            JobDetailSheet(open: detail) { r in
                JobDetailView(run: r, printer: store.printer(id: r.printerId ?? ""), model: modelRequest(for: r), hub: app.hub,
                              onPrintAgain: { reprintingFromDetail = $0 })
                    .environmentObject(app).environmentObject(store)
                    // PRINT AGAIN FROM THE PAGE: the same sheet as the History row's button, presented over the page (the page stays
                    // under it). "Print on a different printer" closes the page and opens the one model page, as the row's does.
                    .sheet(item: $reprintingFromDetail) { r in
                        ReprintSheet(run: r, onOptimise: { request in
                            reprintingFromDetail = nil
                            detail.run = nil
                            openPage = request
                        })
                        .environmentObject(queue).environmentObject(store).environmentObject(app)
                    }
            }
        }
    }

    /// The Library model a print's file came from, when the name matches exactly one. Never a guess.
    private func modelRequest(for r: PrintRun) -> ModelViewRequest? {
        ModelAccess.request(file: r.file, library: library, printerId: r.printerId, files: r.files)
    }

    // MARK: One group per printer (redesign)

    private func groupCard(_ g: JobsByPrinter.Group, unreported: [JobsLogic.UnreportedRun]) -> some View {
        let printer = g.printerId.flatMap { store.printer(id: $0) }
        let ready = Set(queue.ready.filter { $0.printerId == g.printerId }.map(\.entryId))
        return Card(padding: 16) {
            VStack(alignment: .leading, spacing: 0) {
                JobsGroupHeader(group: g, printer: printer, store: store).padding(.bottom, 12)
                if let now = g.now {
                    nowRow(now, printer: printer)
                } else if let u = unreported.first(where: { $0.run.printerId == g.printerId }) {
                    unreportedRow(u, position: 1)
                }
                ForEach(Array(g.next.enumerated()), id: \.element.id) { i, e in
                    if i > 0 || g.now != nil { Divider().padding(.leading, 60) }
                    nextRow(e, state: JobsByPrinter.state(e, ready: ready,
                                               ahead: g.now.map { $0.title.isEmpty ? PrintName.of(file: $0.file).title : $0.title },
                                               printer: printer),
                            group: g, index: i)
                }
                if g.now == nil && g.next.isEmpty {
                    Text(printer?.isOffline == true ? "Off. Nothing ready to print." : "Nothing ready to print.")
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                        .accessibilityIdentifier("jobsGroupEmpty-\(g.id)")
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("jobsGroupCard-\(g.id)")
    }

    /// NOW: what the printer is printing or paused on, with its fix button when paused.
    /// NOW: what the printer is printing or paused on, and THE PRINTER'S OWN ACTION CARD BUTTONS (the hub's overview card:
    /// Load filament, Resume, Stop with its confirm...), drawn by the same `ActionCardView` as Printers and the bell, so a tap
    /// here does exactly what it does there. A hub too old for the overview keeps the one button to the printer's page.
    private func nowRow(_ row: QueuePlan.Row, printer: Printer?) -> some View {
        let card = store.overviewState.overview?.cards(for: row.printerId).first
        return VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 14) {
                FilePicture(request: .currentJob(printerId: row.printerId, file: row.file, startedAt: printer?.job?.startedAt), width: 46, corner: 12,
                            model: ModelAccess.request(file: row.file, library: library, printerId: row.printerId,
                                                       files: runningFiles["\(row.printerId)|\(row.file)"]))
                VStack(alignment: .leading, spacing: 3) {
                    Text(row.title.isEmpty ? PrintName.of(file: row.file).title : row.title).font(.pp(.semibold, 16)).foregroundStyle(Theme.text).lineLimit(1)
                    (Text("Now").foregroundStyle(Theme.markStrong).font(.ppCaptionSemi)
                     + Text(" · " + JobsByPrinter.nowLine(row, remaining: printer?.job?.remainingS)).foregroundStyle(Theme.muted).font(.ppCaption))
                        .lineLimit(2)
                }
                Spacer(minLength: 6)
                if card == nil, row.isPaused {
                    Button(JobsByPrinter.pausedFix(printer)) { app.showPrinter(row.printerId) }
                        .ppSmall(tint: Theme.mark)
                        .accessibilityIdentifier("jobsNowFix-\(row.printerId)")
                        .uiProbe("jobsNowFix-\(row.printerId)")
                } else if card == nil, let p = printer {
                    CameraButton(printer: p)
                }
            }
            .contentShape(Rectangle())
            .onTapGesture { detail.run = JobDetailEntry.run(forPrinter: row.printerId, runs: runs, printer: store.printer(id: row.printerId)) }
            if let card, let hub = app.hub {
                ActionCardView(card: card, style: .bell, store: store, hub: hub)
                    .padding(.leading, 60)
                    .uiProbe("jobsNowCard-\(row.printerId)")
            }
        }
        .padding(.vertical, 8)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("queueRow-\(row.printerId)")
        .uiProbe("jobsNow-\(row.printerId)")
    }

    /// NEXT: one queued job, what it waits for, and the button for it.
    @ViewBuilder
    private func nextRow(_ e: QueueEntry, state: JobsByPrinter.NextState, group g: JobsByPrinter.Group, index: Int) -> some View {
        let transfer = queue.transfers[e.id] ?? e.transfer
        let starting = queue.starting.contains(e.id)
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 14) {
                FilePicture(request: .queued(e.id), width: 46, corner: 12,
                            model: ModelAccess.request(file: e.name, library: library, adaptJob: e.adaptJob,
                                                       printerId: e.preparedFor?.printerId ?? e.targetPrinter))
                VStack(alignment: .leading, spacing: 3) {
                    Text(PrintName.of(file: e.name).title).font(.pp(.semibold, 16)).foregroundStyle(Theme.text).lineLimit(2)
                    // THE HOW-TO IS ONE TAP AWAY, NOT ON THE ROW: the steps on the printer's screen and the Developer Mode note are
                    // in the start sheet, which a tap anywhere on the row opens. The "i" ends the line (inline, so it never lands
                    // mid-sentence when the line wraps).
                    nextLine(state, howTo: e.startOnPrinter != nil)
                        .accessibilityHint(e.startOnPrinter != nil ? "Opens how to start it on the printer" : "")
                        .accessibilityIdentifier("queueStatus-\(e.id)")
                    if let words = JobsByPrinter.loadedLine(e) {
                        Text(words).font(.ppCaption).foregroundStyle(e.loaded?.failed == true ? Theme.external : Theme.muted)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("queueLoaded-\(e.id)")
                    }
                }
                .contentShape(Rectangle())
                // EVERY ROW OPENS: the start sheet, to look or to print.
                .onTapGesture { openStart(e, state: state, printer: g.printerId) }
                Spacer(minLength: 6)
                if case .ready = state, transfer?.isActive != true, let pid = g.printerId {
                    Button { Task { await queue.openStart(e.id, on: pid, origin: "jobs") } } label: {
                        Label(starting ? "Opening…" : "Print", systemImage: "play")
                    }
                    .ppSmall(tint: Theme.mark)
                    .disabled(starting)
                    .accessibilityIdentifier("queueStart-\(e.id)")
                    .uiProbe("queueStart-\(e.id)")
                }
                // THE LAYERS OF A QUEUED G-CODE (layers on any G-code): the hub's own copy of the job's file.
                if let r = LayerRequest(path: e.filePath, name: e.name) {
                    SeeLayersButton(identifier: "queueLayers-\(e.id)") { queueLayers = r }
                }
                entryMenu(e, group: g, index: index)
            }
            // WHAT THE HUB PLANNED for the row (time and weight, the colours needed against those loaded, warnings, Prepare for a
            // model or link, Prepare again after a bed-floor refusal), as before the regrouping. The line above already says why
            // it waits, so that sentence is not said twice; a stuck job's fix is its own row of buttons below.
            if e.stuck == nil {
                QueueEntryDetails(entry: { var d = e; d.blockedReason = nil; return d }(), onPrepare: { prepare(e) },
                                  onPrepareAgain: PrepareAgain.source(for: e, library: library) == nil ? nil : { prepareAgainOnPage(e, printer: g.printerId) },
                                  startProblem: queue.startProblems[e.id])
                    .padding(.leading, 60)
            }
            // A STUCK JOB'S FIX AND REMOVE, ON THE ROW (decision 3b). There is no "skip to the next job".
            if case .stuck(_, let fix) = state {
                HStack(spacing: 8) {
                    switch fix {
                    case .prepareAgain:
                        Button(e.stuck?.fix.isEmpty == false && (e.stuck?.fix.count ?? 0) < 34 ? e.stuck!.fix : "Prepare again") {
                            prepareAgainOnPage(e, printer: g.printerId)
                        }
                        .ppSmall(tint: Theme.mark)
                        .accessibilityIdentifier("queueStuckFix-\(e.id)")
                        .uiProbe("queueStuckFix-\(e.id)")
                    case .retry:
                        // The queue's own Start for this job on this printer: the same path (and the same hub checks, the
                        // 50° floor among them) as any Start.
                        Button(starting ? "Starting…" : "Try again") { Task { await queue.start(e.id, on: g.printerId) } }
                            .ppSmall(tint: Theme.mark)
                            .disabled(starting)
                            .accessibilityIdentifier("queueStuckRetry-\(e.id)")
                            .uiProbe("queueStuckRetry-\(e.id)")
                    case .remove, .unknown:
                        EmptyView()
                    }
                    Button("Remove") { Task { await queue.remove(e) } }
                        .ppSmall()
                        .accessibilityIdentifier("queueStuckRemove-\(e.id)")
                        .uiProbe("queueStuckRemove-\(e.id)")
                }
                .padding(.leading, 60)
            }
            if let transfer, transfer.isActive || transfer.state == .started {
                transferStatus(transfer).padding(.leading, 60)
            } else if let stopped = queue.blockedBy[e.id] {
                VStack(alignment: .leading, spacing: 6) {
                    preflightStops(stopped, entryId: e.id)
                    Button(starting ? "Starting…" : "Send anyway") { Task { await queue.start(e.id, on: g.printerId, sendAnyway: true) } }
                        .ppSmall()
                        .disabled(starting)
                        .accessibilityIdentifier("queueSendAnyway-\(e.id)")
                }
                .padding(.leading, 60)
            } else if let why = queue.startProblems[e.id], e.stuck == nil {
                Text(why).font(.ppCaption).foregroundStyle(Theme.danger).padding(.leading, 60)
                    .accessibilityIdentifier("queueStartProblem-\(e.id)")
            }
        }
        .padding(.vertical, 8)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("queueEntry-\(e.id)")
        .uiProbe("queueEntry-\(e.id)")
    }

    /// A row tap: the same start sheet as Print, with Start held (and the reason said) when it cannot start now. A model or
    /// link still to prepare, a stuck job, and a job for no single printer keep their own buttons instead.
    private func openStart(_ e: QueueEntry, state: JobsByPrinter.NextState, printer: String?) {
        guard let pid = printer, e.startable, !e.needsPreparing else { return }
        switch state {
        case .ready: Task { await queue.openStart(e.id, on: pid, origin: "jobs") }
        case .readyLater(let why): Task { await queue.openStart(e.id, on: pid, origin: "jobs", blocked: why) }
        case .availableAfter(let why), .waiting(let why): Task { await queue.openStart(e.id, on: pid, origin: "jobs", blocked: why) }
        case .stuck, .needsPreparing: break
        }
    }

    @ViewBuilder private func nextLine(_ state: JobsByPrinter.NextState, howTo: Bool = false) -> some View {
        let lead = Text("Next").foregroundStyle(Theme.text).font(.ppCaptionSemi)
        let ready = Text("Ready to print").foregroundStyle(Theme.success).font(.ppCaptionSemi)
        let info = howTo ? Text("  ") + Text(Image(systemName: "info.circle")).foregroundStyle(Theme.markStrong).font(.ppCaption)
                         : Text("")
        switch state {
        case .readyLater(let why):
            (ready + Text(" · " + why).foregroundStyle(Theme.muted).font(.ppCaption) + info).fixedSize(horizontal: false, vertical: true)
        case .stuck(let reason, _):
            (lead + Text(" · " + reason).foregroundStyle(Theme.danger).font(.ppCaptionSemi)).fixedSize(horizontal: false, vertical: true)
        case .ready:
            ready
        case .needsPreparing:
            lead + Text(" · needs preparing first").foregroundStyle(Theme.muted).font(.ppCaption)
        case .waiting(let why):
            (lead + Text(" · " + why).foregroundStyle(Theme.muted).font(.ppCaption)).fixedSize(horizontal: false, vertical: true)
        case .availableAfter(let when):
            (lead + Text(" · " + when).foregroundStyle(Theme.muted).font(.ppCaption)).fixedSize(horizontal: false, vertical: true)
        }
    }

    /// History: one row, to the list of past prints (each opens its page, with Print again).
    private func historyRow(_ done: [PrintRun]) -> some View {
        Button { showHistory = true } label: {
            HStack {
                Text("History · \(Self.countText(done.count))").font(.pp(.semibold, 17)).foregroundStyle(Theme.text)
                Spacer(minLength: 8)
                if let last = done.first?.endedAt ?? done.first?.startedAt {
                    Text("last finished \(Format.clock(last))").font(.ppCaption).foregroundStyle(Theme.muted)
                }
                LineIcon(name: .chevron, size: 12, stroke: 2, color: Theme.muted)
            }
            .padding(.horizontal, 4).padding(.vertical, 6)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("jobsHistory")
        .uiProbe("jobsHistory")
    }

    private func historyList(_ done: [PrintRun]) -> some View {
        List {
            ForEach(done) { r in
                row {
                    Button { detail.run = r } label: { finishedRow(r) }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("print-\(r.printId)")
                        .uiProbe("print-\(r.printId)")
                }
            }
            historyStatus(done)
            // Adding a file and the named queues stay reachable, under the history.
            row {
                HStack(spacing: 10) {
                    Button { adding = true } label: { Text("Add a file") }.ppSecondary().disabled(queue.hub == nil)
                        .accessibilityIdentifier("queueAdd")
                    Button { managing = true } label: { Text("Manage queues") }.ppSecondary().disabled(queue.hub == nil)
                        .accessibilityIdentifier("queueManage").uiProbe("queueManage")
                }
            }
        }
        .jobsListChrome()
        .ppScreen()
        .navigationTitle("History")
        .navigationBarTitleDisplayMode(.inline)
    }

    /// The model page for the model this job was made from, set to `printer`. The page slices only when he says.
    private func prepareAgainOnPage(_ e: QueueEntry, printer: String?) {
        guard let item = PrepareAgain.source(for: e, library: library), let path = item.path else {
            queue.notice = "The model this job was made from is not in your Library, so it can't be prepared again here. Remove the job and add the model again."
            return
        }
        openPage = ModelPageRequest(path: path, name: item.name, printerId: printer, subtitle: "Prepare again")
    }

    // MARK: History

    static func countText(_ n: Int) -> String { n == 1 ? "1 print" : "\(n) prints" }

    static func playbackSegment(of r: PrintRun) -> String {
        if let at = r.flags.filter({ $0.kind == .error }).map(\.at).min(),
           let s = r.segments.last(where: { $0.startedAt <= at }) { return s.jobId }
        return r.segments.first?.jobId ?? r.printId
    }

    @ViewBuilder private func historyStatus(_ done: [PrintRun]) -> some View {
        if let historyError, runs.isEmpty {
            row {
                MessageCard(icon: .wifi, title: "Can't load finished jobs", message: historyError,
                            actionTitle: "Try again") { Task { await loadHistory() } }
            }
        } else if historyLoaded && done.isEmpty {
            row {
                MessageCard(icon: .history, title: "No finished jobs yet",
                            message: "The hub records every print. Finished ones will appear here.")
            }
        } else if !historyLoaded {
            row { ProgressView().tint(Theme.mark).frame(maxWidth: .infinity).padding(.vertical, 6) }
        }
    }

    private func loadHistory() async {
        guard !previewing, let hub = app.hub else { return }
        // Best effort: the Library only lets a finished or running file offer its 3D view.
        if let items = try? await hub.library() { library = items }
        if let folder = try? await hub.folderFiles() { folderFiles = folder.items }
        var all: [PrintRun] = []
        var firstError: String?
        await withTaskGroup(of: Result<[PrintRun], Error>.self) { group in
            for p in store.printers {
                group.addTask { do { return .success(try await hub.prints(printerId: p.id)) } catch { return .failure(error) } }
            }
            for await r in group {
                switch r {
                case .success(let list): all += list
                case .failure(let e): firstError = firstError ?? HubStore.describe(e)
                }
            }
        }
        runs = all.sorted { $0.startedAt > $1.startedAt }
        historyError = firstError
        historyLoaded = true
    }

    /// A FINISHED PRINT: its own picture leads the row, and a flag says what it is when tapped.
    ///
    /// **The green ticks and yellow boxes were this row's leading icon**: a 42pt tinted circle holding
    /// `RecordingOutcome.icon`, which is `.check` in green for a finished print and `.stop` -- a rounded
    /// SQUARE -- in yellow for a stopped one. It carried no word of its own and said nothing the outcome pill
    /// on the right was not already saying in English, so it was a puzzle duplicating a label. It is now the
    /// picture the slicer left inside the file, and the pill keeps the word.
    ///
    /// **The flags** were a count: "1 flag", in red, beside a flag icon. Every print that ends carries at
    /// least one, so a flawless print showed that line. It is now a sentence or it is absent; see
    /// `PrintFlags`.
    private func finishedRow(_ r: PrintRun) -> some View {
        let printer = store.printer(id: r.printerId ?? "")
        let look = Self.look(of: r)
        let color = look.color
        let thumb = JobsLogic.thumbnail(for: r, folder: folderFiles, library: library)
        return Card(padding: 14) {
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 12) {
                    // No identifier and no label: `ModelThumbnail` is `accessibilityHidden`, deliberately, so VoiceOver reads the file name once instead
                    // of announcing a decorative tile beside it. THE PICTURE OF WHAT THIS PRINT MADE, from the hub's one resolver
                    // (`/v1/prints/{id}/picture`): the slicer's thumbnail, else the printer's copy, else a drawing, else a sentence. NEVER a camera frame.
                    // The old folder-name match is kept only as a fallback for a hub that predates that route.
                    FilePicture(request: .print(r, fallbackUrl: thumb.mayHavePicture ? ModelThumbnailURL.make(path: thumb.path) : nil),
                                width: 44, corner: 12,
                                model: ModelAccess.request(file: r.file, library: library, printerId: r.printerId, files: r.files))
                    VStack(alignment: .leading, spacing: 3) {
                        let name = PrintName.of(r)
                        PrintTitleLines(title: name.title, detail: name.detail)
                        Text([printer?.name, Format.relative(r.startedAt), Format.duration(r.durationS)].compactMap { $0 }.joined(separator: " · "))
                            .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        // NO SENTENCE ON THE ROW for a print with no picture: the cube with its small "i" is enough, and tapping the "i"
                        // says why. Repeated on every old row it was only noise.
                        if let flag = PrintFlags.rowSummary(r) {
                            HStack(alignment: .firstTextBaseline, spacing: 5) {
                                LineIcon(name: Self.flagIcon(flag.tone), size: 12, stroke: 2, color: flag.tone.color)
                                Text(flag.sentence).font(.ppCaption).foregroundStyle(flag.tone.color)
                                    .lineLimit(2).fixedSize(horizontal: false, vertical: true)
                            }
                            .accessibilityIdentifier("printFlags-\(r.printId)")
                        }
                    }
                    Spacer(minLength: 6)
                    Pill(text: look.label, color: color).fixedSize()
                }
                HStack(spacing: 8) {
                    Button("Print again") { reprinting = r }
                        .ppSmall()
                        .accessibilityIdentifier("reprint-\(r.printId)")
                    // A print that stopped or failed keeps its file on the hub: open it to see what went wrong.
                    if let kept = JobsLogic.keptFileLayers(outcome: r.outcomeKind, files: r.files, fallbackName: r.file) {
                        SeeLayersButton(title: "Open file", identifier: "openFile-\(r.printId)") { queueLayers = kept }
                    }
                    if let req = ModelAccess.request(file: r.file, library: library, printerId: r.printerId, files: r.files) {
                        // THE ONE MODEL PAGE for a past print's model (redesign): "Open the model".
                        if case .hubPath(let path, let name) = req.source {
                            Button("Open the model") { openPage = ModelPageRequest(path: path, name: name, printerId: r.printerId) }
                                .ppSmall()
                                .accessibilityIdentifier("openModel-\(r.printId)")
                        } else {
                            SeeModelButton(identifier: "seeModel-\(r.printId)") { viewing = req }
                        }
                    }
                }
            }
        }
    }

    /// What a row shows for a print: label, colour and icon, all from `RecordingOutcome`, so nothing raw can
    /// reach the pill. Pinned by `HistoryRowLookTests`.
    static func look(of r: PrintRun) -> (label: String, color: Color, icon: IconName) {
        let kind = r.outcomeKind
        return (kind.label(in: .print), kind.color, kind.icon)
    }

    /// The small mark beside the flag sentence. It never stands alone -- the sentence is always next to it --
    /// so its job is to match the tone of the words, not to carry meaning by itself.
    static func flagIcon(_ tone: JobDetail.Tone) -> IconName {
        switch tone {
        case .bad: return .alert
        case .warning: return .pause
        case .info: return .spark
        case .good, .neutral: return .flag
        }
    }

    /// A list row that looks like the screen's cards: no separator, no row background, the screen's own padding.
    private func row<C: View>(@ViewBuilder _ content: () -> C) -> some View {
        content().jobsRow()
    }

    /// Why the hub will not send this, in its own words: what IS wrong, then what to do about it. Never a bare refusal
    /// -- the user, on a related feature
    @ViewBuilder
    private func preflightStops(_ p: Preflight, entryId: String) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            ForEach(p.stop) { f in
                VStack(alignment: .leading, spacing: 2) {
                    Text(f.sentence).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                    if !f.fix.isEmpty {
                        Text(f.fix).font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                }
            }
        }
        .accessibilityIdentifier("queuePreflightStop-\(entryId)")
    }

    /// Shown on a send that WENT AHEAD: the warnings, and the checks that could not run. A clean file has
    /// neither and this is empty, so a good print costs one tap and no reading.
    @ViewBuilder
    private func preflightNotes(_ p: Preflight?, entryId: String) -> some View {
        if let p, !p.notesAfterSending.isEmpty {
            VStack(alignment: .leading, spacing: 4) {
                ForEach(p.notesAfterSending) { f in
                    Text(f.sentence).font(.ppCaption)
                        .foregroundStyle(f.severity == "look" ? Theme.text : Theme.muted)
                }
            }
            .accessibilityIdentifier("queuePreflightNotes-\(entryId)")
        }
    }

    private func transferStatus(_ t: QueueTransfer) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(QueueText.transfer(t)).font(.ppCaptionSemi).foregroundStyle(Theme.text)
            if t.state == .uploading { ThinProgress(progress: t.progress, tint: Theme.mark) }
        }
        .accessibilityIdentifier("queueTransfer-\(t.entryId)")
    }

    /// Reorder inside this printer's group, prepare again for another printer, rename, remove. Moving to another printer is
    /// "Prepare again for ..." (redesign): a file is sliced for one printer, so it is made again on the model page.
    private func entryMenu(_ e: QueueEntry, group g: JobsByPrinter.Group, index: Int) -> some View {
        Menu {
            if let q = JobsByPrinter.reorderQueue(g, sections: queue.sections) {
                if index > 0 { Button("Move up") { Task { await queue.move(from: IndexSet(integer: index), to: index - 1, inQueue: q) } } }
                if index < g.next.count - 1 { Button("Move down") { Task { await queue.move(from: IndexSet(integer: index), to: index + 2, inQueue: q) } } }
            }
            // ONE BUTTON, THEN A LIST THAT SAYS WHERE EACH PRINTER IS (maker test). A nested menu of bare names said nothing
            // about which printer could take it, and "Prepare again for…" did not say what it was for.
            if store.printers.contains(where: { $0.id != g.printerId }) {
                Button("Print on a different printer") { elsewhere = ElsewhereAsk(entry: e, from: g.printerId) }
                    .accessibilityIdentifier("queueElsewhere-\(e.id)")
            }
            Button("Rename") { renameText = e.name; renamingEntry = e }
            Button("Remove", role: .destructive) { Task { await queue.remove(e) } }
        } label: {
            Image(systemName: "ellipsis").font(.system(size: 16, weight: .semibold)).foregroundStyle(Theme.muted)
                .frame(width: 30, height: 30).contentShape(Rectangle())
        }
        .accessibilityLabel("More for \(e.name)")
        .accessibilityIdentifier("queueMenu-\(e.id)")
    }

    // MARK: Prepare a model or link that is waiting in a queue

    /// THE PREPARED FILE TAKES THE ROW'S PLACE. The existing Make prepare flow opens for the Library model (or the site page for a
    /// link); when its "Add to the queue" fires it posts with `replaces = <this row>`, so the hub puts the prepared file in the
    /// row's queue and position and the row goes. Nothing is started.
    private func prepare(_ e: QueueEntry) {
        switch e.kind {
        case .model:
            guard let id = e.libraryId, let item = library.first(where: { $0.id == id }), let path = item.path else {
                queue.notice = "That model is not in your Library any more, so it cannot be prepared. Remove it from the queue, or add it again."
                return
            }
            adaptingReplaces = e.id
            adapting = AdaptFlowModel(path: path, name: item.name, hubProvider: { [weak app] in app?.hub })
        case .link:
            guard let url = e.url, let site = ModelSite(rawValue: e.site ?? "") ?? ModelSite.owning(URL(string: url)) else {
                queue.notice = "This link has no page the app can open."
                return
            }
            preparingLink = LinkPrepare(site: site, url: url, replaces: e.id)
        case .file, .printerFile:
            break
        }
    }

    /// "Prepare again" on a file the hub says must be made again (review C7, C25): the same Prepare flow as a waiting model, for
    /// the Library model the file was made from, and the prepared file takes this row's place. Nothing is started.
    private func prepareAgain(_ e: QueueEntry) {
        guard let item = PrepareAgain.source(for: e, library: library), let path = item.path else { return }
        adaptingReplaces = e.id
        adapting = AdaptFlowModel(path: path, name: item.name, hubProvider: { [weak app] in app?.hub })
    }

    /// The site page handed a model over and closed: prepare it in the link's place.
    private func finishLinkPrepare() {
        guard let done = LinkPrepare.takeHandoff(), let path = done.handoff.item.path else { return }
        adaptingReplaces = done.replaces
        adapting = AdaptFlowModel(path: path, name: done.handoff.item.name, inspection: done.handoff.inspection,
                                  hubProvider: { [weak app] in app?.hub }, autoAdapt: true)
    }

    private func problemCard(_ text: String) -> some View {
        Card(padding: 12) {
            HStack(alignment: .top, spacing: 10) {
                LineIcon(name: .alert, size: 16, stroke: 2, color: Theme.danger)
                Text(text).font(.ppCaption).foregroundStyle(Theme.text)
                Spacer(minLength: 0)
            }
        }
    }

    // MARK: Printing now and free (unchanged)

    /// A print the hub is still recording whose printer is not showing it (offline, or not reporting the job). It is drawn
    /// from the run itself and says in a sentence why, so it is never absent and never also in Finished.
    private func unreportedRow(_ u: JobsLogic.UnreportedRun, position: Int) -> some View {
        let name = PrintName.of(u.run)
        return Card(padding: 14) {
            HStack(alignment: .top, spacing: 12) {
                Text("\(position)").font(.pp(.bold, 15)).foregroundStyle(Theme.onMark)
                    .frame(width: 28, height: 28).background(Circle().fill(Theme.chip))
                FilePicture(request: .print(u.run), width: 44, corner: 12,
                            model: ModelAccess.request(file: u.run.file, library: library, printerId: u.run.printerId, files: u.run.files))
                VStack(alignment: .leading, spacing: 3) {
                    PrintTitleLines(title: name.title, detail: name.detail)
                    if let printer = u.printerName {
                        Text(printer).font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1)
                    }
                    Text(u.sentence).font(.ppCaption).foregroundStyle(Theme.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("unreported-\(u.run.printId)")
                    if let req = ModelAccess.request(file: u.run.file, library: library, printerId: u.run.printerId, files: u.run.files) {
                        SeeModelButton(identifier: "seeModelUnreported-\(u.run.printId)") { viewing = req }
                    }
                }
            }
        }
        .contentShape(Rectangle())
        .onTapGesture { detail.run = u.run }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("print-\(u.run.printId)")
        .uiProbe("print-\(u.run.printId)")
    }
}

// MARK: - Pieces shared with the tests

/// THE PRESENT-MOMENT DIVIDER. A hairline, the word "Now", a hairline.
struct JobsNowDivider: View {
    var body: some View {
        HStack(spacing: 10) {
            Rectangle().fill(Theme.mark.opacity(0.5)).frame(height: 1)
            Text("Now").font(.ppCaptionSemi).foregroundStyle(Theme.markStrong)
            Rectangle().fill(Theme.mark.opacity(0.5)).frame(height: 1)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Now. Above this is what is still to come, below it is what has happened.")
        .accessibilityAddTraits(.isHeader)
        .accessibilityIdentifier("jobsNow")
        .uiProbe("jobsNow")
    }
}

/// THE EMPTY BAND AROUND "NOW" (build 29: a huge blank stretch above and below the divider).
///
/// A plain `List` gives every row a MINIMUM height (`defaultMinListRowHeight`, 44 pt on iPhone). The divider is a 1 pt line,
/// so its row was 44 pt tall with the line floating in the middle: about 20 pt of nothing above it and below it, on top of
/// the row insets. Every short row (section labels, spinners) paid the same. The list now asks for a 1 pt minimum, so a row
/// is as tall as its content and no taller.
enum JobsListLayout {
    static let minRowHeight: CGFloat = 1
}

extension View {
    /// How every row of the Jobs list is dressed: no separator, no row background, the screen's own padding.
    func jobsRow() -> some View {
        self.listRowBackground(Color.clear)
            .listRowSeparator(.hidden)
            .listRowInsets(EdgeInsets(top: 5, leading: Theme.pad, bottom: 5, trailing: Theme.pad))
    }

    /// The Jobs list itself.
    func jobsListChrome() -> some View {
        self.listStyle(.plain)
            .scrollContentBackground(.hidden)
            .environment(\.defaultMinListRowHeight, JobsListLayout.minRowHeight)
    }
}

/// A PRINT'S NAME IN A LIST ROW. The model's name on up to two lines, ending in "..." when it is longer; the slicer settings, if the
/// file was named after them, as a muted line under it.
///
/// NEVER A TICKER. A scrolling name caught mid-scroll reads as text cut off on the LEFT ("nm layer...") and the row looks
/// broken. A wrapped name always starts at the leading edge. A screen's title bar may keep its ticker; a row may not.
struct PrintTitleLines: View {
    let title: String
    var detail: String? = nil
    var font: Font = .ppBodyMedium
    var colour: Color = Theme.text

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title).font(font).foregroundStyle(colour)
                .lineLimit(2).truncationMode(.tail).multilineTextAlignment(.leading)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .uiProbe("printTitle")
            if let detail, !detail.isEmpty {
                Text(detail).font(.ppCaption).foregroundStyle(Theme.muted)
                    .lineLimit(1).truncationMode(.tail)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .uiProbe("printTitleDetail")
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(detail.map { "\(title). \($0)" } ?? title)
    }
}

/// THE LIVE CAMERA, SECONDARY. A printing row's picture is the model; the camera is one small button away, opening the existing
/// full-screen camera. Absent when the printer has no camera or is out of contact (there is nothing to look at).
struct CameraButton: View {
    let printer: Printer
    @State private var camera: Printer.Camera?

    /// Pure, so a test can pin it.
    static func isOffered(cameras: Int, offline: Bool) -> Bool { cameras > 0 && !offline }

    var body: some View {
        if Self.isOffered(cameras: printer.cameras.count, offline: printer.isOffline), let cam = printer.cameras.first {
            Button { camera = cam } label: {
                LineIcon(name: .camera, size: 15, stroke: 1.8, color: Theme.mark)
                    .frame(width: 34, height: 34)
                    .background(Circle().fill(Theme.tintMark))
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Open the live camera")
            .accessibilityIdentifier("cameraButton-\(printer.id)")
            .uiProbe("cameraButton-\(printer.id)")
            .fullScreenCover(item: $camera) { cam in CameraFullScreenView(printer: printer, camera: cam) }
        }
    }
}

/// The print open in Print details. Only `JobDetailSheet` observes it, so opening or closing the sheet redraws that one
/// small view and not the Jobs tab behind it (UX sweep).
final class JobDetailOpen: ObservableObject {
    @Published var run: PrintRun?
}

/// Presents Print details for `JobDetailOpen`, from a view of its own so the Jobs tab is not rebuilt on the tap.
private struct JobDetailSheet<Content: View>: View {
    @ObservedObject var open: JobDetailOpen
    @ViewBuilder let content: (PrintRun) -> Content

    var body: some View {
        Color.clear.sheet(item: $open.run, content: content)
    }
}


/// A queued job, and the printer it is queued on, for "Print on a different printer".
struct ElsewhereAsk: Identifiable, Equatable {
    let entry: QueueEntry
    let from: String?
    var id: String { entry.id }
    static func == (a: ElsewhereAsk, b: ElsewhereAsk) -> Bool { a.entry.id == b.entry.id && a.from == b.from }
}

/// "PRINT ON A DIFFERENT PRINTER" FROM A QUEUED JOB. Every other printer, with what it is doing; one that can't take the job now is greyed and
/// says why, but stays visible. Picking one opens the model page ALREADY on that printer, at its printer-and-colours step. Nothing is sliced or
/// started from here.
struct QueueElsewhereSheet: View {
    let ask: ElsewhereAsk
    let source: LibraryItem?
    let printers: [Printer]
    var needsYou: Set<String> = []
    let onPick: (ModelPageRequest) -> Void
    @Environment(\.dismiss) private var dismiss

    var rows: [PrintElsewherePick.Row] { PrintElsewherePick.rows(printers, excluding: ask.from, needsYou: needsYou) }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    Text(ask.entry.name).font(.ppHeadline).foregroundStyle(Theme.text)
                    if source == nil {
                        Text(PrintElsewherePick.noModel(ask.entry.name, madeFor: printers.first { $0.id == ask.from }?.name))
                            .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("elsewhereNoModel")
                    } else {
                        Text("It is made again for the printer you pick, then you check its colours. Nothing prints until you say.")
                            .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }
                    ForEach(rows) { row in rowView(row) }
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .navigationTitle("Print on a different printer")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() } } }
        }
    }

    private func rowView(_ row: PrintElsewherePick.Row) -> some View {
        let usable = row.can && source != nil
        return Button {
            if let src = source, let path = src.path, let r = PrintElsewherePick.request(path: path, name: src.name, row: row) {
                onPick(r)
            }
        } label: {
            HStack(alignment: .top, spacing: 10) {
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 8) {
                        Text(row.name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                        RDPill(text: row.state, tone: row.can ? .ok : (row.state == "Needs you" ? .warn : .grey), dot: false)
                    }
                    if let why = row.why {
                        Text(why).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("elsewhereWhy-\(row.id)")
                    }
                }
                Spacer(minLength: 4)
                if usable { LineIcon(name: .chevron, size: 14, stroke: 2, color: Theme.muted) }
            }
            .padding(12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.surface))
            .opacity(usable ? 1 : 0.55)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(!usable)
        .accessibilityIdentifier("elsewherePick-\(row.id)")
    }
}
