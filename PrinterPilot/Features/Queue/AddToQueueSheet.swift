import SwiftUI

/// The Add button on the Jobs tab: choose a file from your Mac (or this phone), or pick one that is already prepared.
///
/// WHAT WAS WRONG. The button was called "Add to the queue" and the empty list said "Add a file", but the sheet it opened
/// had no way to choose a file. It listed only files the hub's adapt engine had ALREADY prepared and still remembered, and
/// when there were none (always, on a fresh hub, and again after every hub restart, because the list lives in the hub's
/// memory) it showed "No files are ready to add" with nothing to tap. So the one thing the button promised could not be done
/// from it.
///
/// Now the same browser Make uses leads the sheet. A 3MF or STL is prepared for a printer, then appears under
/// "Ready to print"; a G-code file is already sliced, so it only needs to know which printer it was made for.
struct QueueAddSheet: View {
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var queue: QueueModel
    @EnvironmentObject private var store: HubStore
    @Environment(\.dismiss) private var dismiss
    @State private var loaded = false
    @State private var browsing = false
    @State private var working = false
    @State private var problem: String?
    @State private var adapting: AdaptFlowModel?
    /// A G-code file waiting to be told which printer it was sliced for.
    @State private var gcode: GcodeRoute?

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 10) {
                    Button { browsing = true } label: {
                        Card(padding: 14) {
                            HStack(spacing: 12) {
                                Image(systemName: "folder").foregroundStyle(Theme.markStrong).frame(width: 26)
                                VStack(alignment: .leading, spacing: 3) {
                                    Text("Choose a file").font(.ppBodyMedium).foregroundStyle(Theme.text)
                                    Text("From your Mac, its Google Drive, Dropbox or OneDrive, or this phone.")
                                        .font(.ppCaption).foregroundStyle(Theme.muted)
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                                Spacer(minLength: 0)
                                LineIcon(name: .chevron, size: 14, stroke: 2, color: Theme.muted)
                            }
                        }
                    }
                    .buttonStyle(.plain)
                    .disabled(working)
                    .accessibilityIdentifier("queueChooseFile")
                    if working { ProgressView().tint(Theme.mark) }
                    if let problem {
                        Text(problem).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .accessibilityIdentifier("queueChooseProblem")
                    }
                    if !loaded {
                        ProgressView().tint(Theme.mark).padding(.top, 30)
                    } else if queue.candidates.isEmpty {
                        Text("Files you have already prepared for a printer will be listed here, ready to add.")
                            .font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
                            .padding(.top, 8)
                            .accessibilityIdentifier("queueAddEmpty")
                    } else {
                        SectionLabel("Ready to print").accessibilityAddTraits(.isHeader)
                        ForEach(queue.candidates) { c in
                            NavigationLink { AddToQueueSheet(candidate: c, onDone: { dismiss() }) } label: { candidateRow(c) }
                                .buttonStyle(.plain)
                        }
                    }
                }
                .padding(.horizontal, Theme.pad)
                .padding(.bottom, 24)
            }
            .ppScreen()
            .navigationTitle("Add to the queue")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() } } }
            .navigationDestination(isPresented: $browsing) {
                MacFileBrowser(hubProvider: { [weak app] in app?.hub }, title: "Choose a file", onChoose: { choice in
                    browsing = false
                    Task { await handle(choice) }
                })
            }
            // THE ROUTE CARRIES THE FILE, so the destination is built from the value it was pushed with. It used to be
            // `isPresented:` over `gcode != nil` with an `if let gcode` inside, and the "Which printer?" screen came up
            // with its title and NOTHING under it: a customer who chose a G-code file saw a blank page and could not
            // say which printer it was made for. A destination that re-reads optional state when it is drawn can find
            // it already cleared while the browser screen is still popping away. (Same text as 4f2b7d2 on
            // `integrate/build-17`; kept identical so the two branches merge without a conflict.)
            .navigationDestination(item: $gcode) { route in
                GcodePrinterChoice(path: route.path, name: route.name, onDone: { dismiss() })
            }
        }
        .sheet(item: $adapting, onDismiss: { Task { await queue.refreshCandidates() } }) { flow in
            AdaptSheet(model: flow)
                .environmentObject(app).environmentObject(store).environmentObject(queue)
        }
        .task { await queue.refreshCandidates(); loaded = true }
    }

    /// Mac and phone files take the same road. G-code needs a printer named; anything else is prepared for one.
    private func handle(_ choice: FileChoice) async {
        guard let hub = app.hub else { problem = "Connect a hub in Settings first."; return }
        working = true
        problem = nil
        defer { working = false }
        do {
            let (path, name) = try await FilePreparation.hubPath(for: choice, hub: hub)
            if choice.isGcode {
                gcode = GcodeRoute(path: path, name: name)
            } else {
                adapting = AdaptFlowModel(path: path, name: name, hubProvider: { [weak app] in app?.hub })
            }
        } catch let f as FilePreparation.Failure {
            problem = f.message
        } catch {
            problem = HubStore.describe(error)
        }
    }

    private func candidateRow(_ c: QueueCandidate) -> some View {
        Card(padding: 12) {
            HStack(spacing: 12) {
                // `opens: false`: THE WHOLE ROW IS THE TAP. The row is a NavigationLink to "Add to the queue", and the
                // combined accessibility element below takes the picture (the one actionable child) as its activation point.
                // Since #170 the picture opened the 3D viewer on its own, so the row never reached the add sheet.
                FilePicture(request: .candidate(c), width: 44, opens: false)
                VStack(alignment: .leading, spacing: 3) {
                    Text(c.name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                    Text("Prepared for \(c.printerName), \(QueueText.size(c.sizeBytes))")
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                }
                Spacer(minLength: 0)
                LineIcon(name: .chevron, size: 14, stroke: 2, color: Theme.muted)
            }
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("queueCandidate-\(c.adaptJob)")
    }
}

/// A G-code file on its way to the "Which printer?" screen.
struct GcodeRoute: Hashable, Identifiable {
    let path: String
    let name: String
    var id: String { path }
}

/// Which printer a G-code file is for, and whether the one chosen is the wrong one.
///
/// The file KNOWS which printer it was sliced for (its own header), so the customer is only asked when the file does not
/// say, or names more than one of their printers. When they do pick, the hub's whole pre-flight check runs against that
/// printer BEFORE the file is queued, so a wrong choice is seen now and not at the Start tap.
///
/// Pure of SwiftUI and of the real hub: every route is a closure, so each branch is a test.
@MainActor
final class GcodeChoiceModel: ObservableObject {
    enum Phase: Equatable {
        /// Asking the hub what the file says about itself.
        case reading
        /// The list of printers, each with what the file says about it.
        case choose([GcodeInfo.Fit])
        /// The pre-flight check is running against this printer. Skippable.
        case checking(printerId: String, printerName: String)
        /// The check found something. The customer decides: add anyway, or choose another.
        case review(Review)
        case adding(printerName: String, becauseTheFileSaid: Bool)
        case failed(String)
    }
    struct Review: Equatable {
        var printerId: String
        var printerName: String
        var headline: String
        /// Each finding as (what is wrong, what to do about it).
        var findings: [Finding]
        /// True when the hub says it will refuse this file on this printer at Start unless overruled.
        var wouldBeStopped: Bool
    }
    struct Finding: Equatable { var sentence: String; var fix: String }

    @Published private(set) var phase: Phase = .reading
    let path: String
    let name: String
    private(set) var info: GcodeInfo?
    private let fetchInfo: (String) async throws -> GcodeInfo
    private let runCheck: (String, String) async throws -> Preflight
    private let add: (String, String, String) async -> Bool
    private let problem: () -> String?
    private let printers: [(id: String, name: String)]
    private var checkTask: Task<Preflight?, Never>?

    init(path: String, name: String, printers: [(id: String, name: String)],
         info: @escaping (String) async throws -> GcodeInfo,
         check: @escaping (String, String) async throws -> Preflight,
         add: @escaping (_ path: String, _ name: String, _ printerId: String) async -> Bool,
         problem: @escaping () -> String?) {
        self.path = path; self.name = name; self.printers = printers
        self.fetchInfo = info; self.runCheck = check; self.add = add; self.problem = problem
    }

    /// Returns true when the file went into the queue by itself (the caller then closes the screen).
    func start() async -> Bool {
        phase = .reading
        do {
            let i = try await fetchInfo(path)
            info = i
            if let only = i.onlyMatch, printers.contains(where: { $0.id == only.printerId }) {
                return await commit(only.printerId, only.printerName, becauseTheFileSaid: true)
            }
            phase = .choose(rows(i))
        } catch {
            // A hub too old to know this route, or one that could not read the file: the old question, no flag.
            phase = .choose(printers.map { GcodeInfo.Fit(printerId: $0.id, printerName: $0.name, fit: "unknown") })
        }
        return false
    }

    /// Every one of the customer's printers, in the hub's order (best fit first); printers the hub did not
    /// mention are added as unknown so the list is never shorter than their fleet.
    private func rows(_ i: GcodeInfo) -> [GcodeInfo.Fit] {
        let known = Set(i.printers.map(\.printerId))
        return i.printers.filter { p in printers.contains { $0.id == p.printerId } }
            + printers.filter { !known.contains($0.id) }.map { GcodeInfo.Fit(printerId: $0.id, printerName: $0.name, fit: "unknown") }
    }

    /// The customer picked a printer. Runs the pre-flight; returns true when the file was queued.
    func pick(_ printerId: String) async -> Bool {
        let pname = printers.first { $0.id == printerId }?.name ?? printerId
        phase = .checking(printerId: printerId, printerName: pname)
        let fit = info?.printers.first { $0.printerId == printerId }
        let task = Task { [runCheck, path] in try? await runCheck(path, printerId) }
        checkTask = task
        let report = await task.value
        checkTask = nil
        // Skipped meanwhile: `skipCheck` has already queued the file and its caller closes the screen.
        guard case .checking = phase else { return false }
        if let r = report {
            if r.blocked || !r.look.isEmpty {
                phase = .review(Review(printerId: printerId, printerName: pname, headline: r.headline,
                                       findings: (r.stop + r.look).map { Finding(sentence: $0.sentence, fix: $0.fix) },
                                       wouldBeStopped: r.blocked))
                return false
            }
        } else if let f = fit, f.isMismatch {
            // The full check could not run (an older hub, a printer that would not answer). The instant answer is
            // still true, and a wrong printer is the thing worth saying.
            phase = .review(Review(printerId: printerId, printerName: pname, headline: f.sentence,
                                   findings: [Finding(sentence: f.consequence, fix: f.fix)], wouldBeStopped: false))
            return false
        }
        return await commit(printerId, pname, becauseTheFileSaid: false)
    }

    /// "Add without checking": for a 400 MB file whose check is slow. The hub checks again at Start anyway.
    func skipCheck(_ printerId: String) async -> Bool {
        checkTask?.cancel()
        let pname = printers.first { $0.id == printerId }?.name ?? printerId
        phase = .adding(printerName: pname, becauseTheFileSaid: false)
        return await commit(printerId, pname, becauseTheFileSaid: false)
    }

    func addAnyway(_ r: Review) async -> Bool { await commit(r.printerId, r.printerName, becauseTheFileSaid: false) }

    func chooseAnother() {
        if let i = info { phase = .choose(rows(i)) }
        else { phase = .choose(printers.map { GcodeInfo.Fit(printerId: $0.id, printerName: $0.name, fit: "unknown") }) }
    }

    private func commit(_ printerId: String, _ pname: String, becauseTheFileSaid: Bool) async -> Bool {
        phase = .adding(printerName: pname, becauseTheFileSaid: becauseTheFileSaid)
        if await add(path, name, printerId) { return true }
        phase = .failed(problem() ?? "The hub could not add that file.")
        return false
    }
}

/// Redraws its content whenever `model.phase` changes. See the note in `GcodePrinterChoice.body`.
private struct ObservedGcodeChoice<Content: View>: View {
    @ObservedObject var model: GcodeChoiceModel
    @ViewBuilder let content: (GcodeChoiceModel) -> Content
    var body: some View { content(model) }
}

/// A G-code file is already sliced for ONE machine, and a file made for one machine can damage another. The file
/// says which in its own header, so the customer is asked only when it does not (see `GcodeChoiceModel`).
struct GcodePrinterChoice: View {
    @EnvironmentObject private var queue: QueueModel
    @EnvironmentObject private var store: HubStore
    @EnvironmentObject private var app: AppModel
    let path: String
    let name: String
    var onDone: () -> Void = {}
    @State private var model: GcodeChoiceModel?

    var body: some View {
        ScrollView {
            // `model` is held in `@State`, and SwiftUI does not watch the `@Published` properties of an object held
            // that way: only the `@ObservedObject` inside `ObservedGcodeChoice` redraws when the phase changes.
            // Without it the screen stayed on "Reading the file." after the hub had answered, until something else
            // (a poll, a rotation) happened to repaint it.
            Group {
                if let model {
                    ObservedGcodeChoice(model: model) { m in
                        VStack(spacing: 10) {
                            Card {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(name).font(.ppHeadline).foregroundStyle(Theme.text)
                                    Text(headline(m)).font(.ppCaption).foregroundStyle(Theme.muted)
                                        .fixedSize(horizontal: false, vertical: true)
                                        .accessibilityIdentifier("gcodeChoiceHeadline")
                                }
                            }
                            content(m)
                        }
                    }
                } else {
                    VStack(spacing: 10) {
                        Card {
                            VStack(alignment: .leading, spacing: 4) {
                                Text(name).font(.ppHeadline).foregroundStyle(Theme.text)
                                Text("Reading the file.").font(.ppCaption).foregroundStyle(Theme.muted)
                            }
                        }
                        ProgressView().tint(Theme.mark)
                    }
                }
            }
            .padding(.horizontal, Theme.pad)
            .padding(.bottom, 24)
        }
        .ppScreen()
        .navigationTitle("Which printer?")
        .navigationBarTitleDisplayMode(.inline)
        .task {
            let m = GcodeChoiceModel(
                path: path, name: name, printers: store.printers.map { ($0.id, $0.name) },
                info: { [weak app] p in
                    guard let hub = app?.hub else { throw HubError.notConfigured }
                    return try await hub.gcodeInfo(path: p)
                },
                check: { [weak app] p, pid in
                    guard let hub = app?.hub else { throw HubError.notConfigured }
                    return try await hub.gcodeCheck(path: p, printerId: pid)
                },
                add: { [queue] p, n, pid in await queue.addFile(path: p, name: n, madeFor: pid) },
                problem: { [queue] in queue.notice })
            model = m
            if await m.start() { onDone() }
        }
    }

    private func headline(_ model: GcodeChoiceModel) -> String {
        switch model.phase {
        case .reading: return "Reading the file."
        case .adding(let p, let said) where said: return "This file says it was made for \(p), so it is going into the queue for \(p)."
        case .adding(let p, _): return "Adding it to the queue for \(p)."
        default:
            return model.info.map { $0.slicedForSentence.isEmpty ? "Which printer was this made for?" : $0.slicedForSentence }
                ?? "This file is already sliced. Which printer was it made for?"
        }
    }

    @ViewBuilder private func content(_ m: GcodeChoiceModel) -> some View {
        switch m.phase {
        case .reading, .adding:
            ProgressView().tint(Theme.mark).padding(.top, 12)
        case .choose(let rows):
            if rows.isEmpty { Text("Add a printer first.").font(.ppCaption).foregroundStyle(Theme.muted) }
            ForEach(rows) { r in
                Button { Task { if await m.pick(r.printerId) { onDone() } } } label: {
                    Card(padding: 12) {
                        HStack(alignment: .top) {
                            VStack(alignment: .leading, spacing: 3) {
                                Text(r.printerName).font(.ppBodyMedium).foregroundStyle(Theme.text)
                                PrinterNowLine(printerId: r.printerId)
                                if r.isMatch { Text("The file was made for this printer.").font(.ppCaption).foregroundStyle(Theme.success) }
                                if r.isMismatch {
                                    Text(r.sentence).font(.ppCaption).foregroundStyle(Theme.external)
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                            }
                            Spacer(minLength: 0)
                            LineIcon(name: .chevron, size: 14, stroke: 2, color: Theme.muted)
                        }
                    }
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("gcodeMadeFor-\(r.printerId)")
            }
        case .checking(let pid, let p):
            Card {
                VStack(alignment: .leading, spacing: 10) {
                    HStack(spacing: 10) { ProgressView().tint(Theme.mark); Text("Checking this file against \(p).").font(.ppBody) }
                    Text("A big file can take a minute. You can add it now and the hub checks again when you press Start.")
                        .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    Button("Add without checking") { Task { if await m.skipCheck(pid) { onDone() } } }
                        .ppSecondary().accessibilityIdentifier("gcodeSkipCheck")
                }
            }
        case .review(let r):
            Card {
                VStack(alignment: .leading, spacing: 10) {
                    Text(r.headline).font(.ppBodyMedium).foregroundStyle(r.wouldBeStopped ? Theme.danger : Theme.external)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("gcodeReviewHeadline")
                    ForEach(Array(r.findings.enumerated()), id: \.offset) { _, f in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(f.sentence).font(.ppBody).fixedSize(horizontal: false, vertical: true)
                            if !f.fix.isEmpty { Text(f.fix).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true) }
                        }
                    }
                    Text("Adding it only puts it in your queue. Nothing is sent to \(r.printerName) until you press Start.")
                        .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    Button("Choose another printer") { m.chooseAnother() }.ppPrimary()
                        .accessibilityIdentifier("gcodeChooseAnother")
                    Button("Add it anyway") { Task { if await m.addAnyway(r) { onDone() } } }.ppSecondary()
                        .accessibilityIdentifier("gcodeAddAnyway")
                }
            }
        case .failed(let why):
            Text(why).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                .frame(maxWidth: .infinity, alignment: .leading)
                .accessibilityIdentifier("gcodeProblem")
            if PrepareAgainText.isBedFloor(why) {
                // THE 50°C BED FLOOR (review C8). The file itself heats the bed too little, so every printer refuses it the same
                // way and "Choose a printer" only led to the same sentence. The way out is a new slice, which starts in Make.
                Text("Prepare the model again in Make for a plate at 50°C or more, then add the new file.")
                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                Button("Close") { onDone() }.ppSecondary()
                    .accessibilityIdentifier("gcodeBedFloorClose")
                    .uiProbe("gcodeBedFloorClose")
            } else {
                Button("Choose a printer") { m.chooseAnother() }.ppSecondary()
            }
        }
    }
}

/// Where may this job print? "Any" means any printer of the same make and model it was prepared for, because a
/// file made for one machine can damage another. Used from the Queue tab and from the Make tab.
struct AddToQueueSheet: View {
    @EnvironmentObject private var queue: QueueModel
    @EnvironmentObject private var store: HubStore
    let candidate: QueueCandidate
    var onDone: () -> Void = {}

    /// nil = any printer that can print it (an older hub with no named queues).
    @State private var target: String?
    /// The queue chosen, on a hub with named queues.
    @State private var queueChoice: String?
    @State private var working = false
    @State private var problem: String?
    @State private var managingQueues = false

    /// The paired printers of the same make and model as the one the file was prepared for.
    private var sameModel: [Printer] {
        guard let made = store.printer(id: candidate.printerId) else { return [] }
        return store.printers.filter { $0.brand == made.brand && $0.model == made.model }
    }

    /// The queues this file can go in: those that feed a printer of the make and model it was prepared for. A queue none of
    /// whose printers could print it is not offered, because the hub would refuse it.
    private var usableQueues: [QueueInfo] {
        let ids = Set(sameModel.map(\.id) + [candidate.printerId])
        return queue.queues.filter { $0.allPrinters || !ids.isDisjoint(with: $0.printers) }
    }

    private var anyLabel: String {
        if let made = store.printer(id: candidate.printerId) {
            let kind = [made.brand, made.model].filter { !$0.isEmpty }.joined(separator: " ")
            if !kind.isEmpty { return "Any \(kind)" }
        }
        return "Any printer that can print it"
    }

    var body: some View {
        ScrollView {
            VStack(spacing: 10) {
                Card {
                    HStack(spacing: 12) {
                        FilePicture(request: .candidate(candidate, large: true), width: 72, corner: 14,
                                    expandsOnRotate: true, openTitle: candidate.name)
                        VStack(alignment: .leading, spacing: 4) {
                            Text(candidate.name).font(.ppHeadline).foregroundStyle(Theme.text)
                            Text("Prepared for \(candidate.printerName), \(QueueText.size(candidate.sizeBytes))")
                                .font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                        Spacer(minLength: 0)
                    }
                }
                if queue.queues.isEmpty {
                    SectionLabel("Where can it print?").accessibilityAddTraits(.isHeader)
                    choice(label: anyLabel, detail: "Whichever one is free first.", selected: target == nil, id: "any") { target = nil }
                    ForEach(sameModel) { p in
                        choice(label: p.name, detail: "Only this printer.", selected: target == p.id, id: p.id, printerId: p.id) { target = p.id }
                    }
                } else {
                    SectionLabel("Which queue?").accessibilityAddTraits(.isHeader)
                    ForEach(usableQueues) { q in
                        choice(label: q.name, detail: QueueText.feedsLine(q, printers: store.printers), selected: queueChoice == q.id,
                               id: q.id) { queueChoice = q.id }
                    }
                    if usableQueues.isEmpty {
                        Text("None of your queues feeds a printer this file was prepared for. Add a queue for \(candidate.printerName) in Manage queues.")
                            .font(.ppCaption).foregroundStyle(Theme.muted)
                        // The words name a screen, so the screen is one tap away (review C46).
                        Button("Manage queues") { managingQueues = true }
                            .ppSecondary()
                            .accessibilityIdentifier("queueAddManageQueues")
                            .uiProbe("queueAddManageQueues")
                    }
                }
                LoadedSpoolsRow(printerId: target ?? candidate.printerId)
                if let problem {
                    Text(problem).font(.ppCaption).foregroundStyle(Theme.danger).frame(maxWidth: .infinity, alignment: .leading)
                        .accessibilityIdentifier("queueAddProblem")
                }
                Button(working ? "Adding..." : "Add to the queue") {
                    working = true
                    Task {
                        let ok: Bool
                        if queue.queues.isEmpty {
                            ok = await queue.add(candidate, printer: target)
                        } else {
                            ok = await queue.add(AddToQueueRequest(adaptJob: candidate.adaptJob, queue: queueChoice ?? usableQueues.first?.id)) != nil
                        }
                        working = false
                        if ok { onDone() } else { problem = queue.notice }
                    }
                }
                .ppPrimary()
                .disabled(working || (!queue.queues.isEmpty && (queueChoice ?? usableQueues.first?.id) == nil))
                .padding(.top, 6)
                .accessibilityIdentifier("queueAddConfirm")
                Text("Adding it does not start anything. When a printer is free, the app asks first.")
                    .font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
            }
            .padding(.horizontal, Theme.pad)
            .padding(.bottom, 24)
        }
        .ppScreen()
        .navigationTitle("Add to the queue")
        .navigationBarTitleDisplayMode(.inline)
        .sheet(isPresented: $managingQueues) {
            ManageQueuesSheet().environmentObject(queue).environmentObject(store)
        }
    }

    private func choice(label: String, detail: String?, selected: Bool, id: String, printerId: String? = nil, _ pick: @escaping () -> Void) -> some View {
        Button(action: pick) {
            Card(padding: 12) {
                HStack(spacing: 12) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(label).font(.ppBodyMedium).foregroundStyle(Theme.text)
                        if let detail { Text(detail).font(.ppCaption).foregroundStyle(Theme.muted) }
                        if let printerId { PrinterNowLine(printerId: printerId) }
                    }
                    Spacer(minLength: 0)
                    if selected { LineIcon(name: .check, size: 16, stroke: 2.2, color: Theme.mark) }
                }
            }
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? .isSelected : [])
        .accessibilityIdentifier("queueTarget-\(id)")
    }
}
