import SwiftUI

/// What "Print again" says when the start did not go (review B9). Pure, so a test pins it.
enum ReprintWords {
    static let stateChanged = "The printer changed while you were looking. Nothing was sent."

    /// The hub's answer, made specific when it is the commonest case: the printer still reads "Complete" (or anything but
    /// idle) straight after a print, and the start only goes to an idle printer.
    static func refusal(_ why: String, printer: Printer) -> String {
        guard why == stateChanged, printer.state != .idle else { return why }
        if printer.state == .complete {
            return "\(printer.name) has only just finished, and a print is started only once the printer says it is idle. "
                + "Nothing was sent. Clear the plate, then try again in a moment."
        }
        let state = printer.isOffline ? "Offline" : printer.state.label
        return "\(printer.name) says \u{201C}\(state)\u{201D}, so the hub did not start it. Nothing was sent. Try again once it is idle."
    }
}

/// What "Print on a different printer" shows and does. Pure, so tests pin it.
enum ReprintElsewhereLogic {
    /// The model page for `row`, or nil when there is nothing to open (no model found, or the row cannot take it). The page re-prepares
    /// the model for that printer, checks colours against the heads the printer reports, and starts nothing until he presses Print there.
    static func request(_ answer: PrintElsewhere, row: PrintElsewhere.Row) -> ModelPageRequest? {
        guard row.can, let m = answer.model else { return nil }
        return ModelPageRequest(path: m.path, name: m.name, printerId: row.id, choosesPrinter: true, subtitle: "Prepare again")
    }

    /// The sentence under a row that cannot take the model; nil when it can.
    static func whyNot(_ row: PrintElsewhere.Row) -> String? {
        guard !row.can else { return nil }
        return row.why ?? "This printer can't take this model."
    }

    /// The footnote. True for both halves: the same-printer Print again starts only the printer's own copy, only when it is idle.
    static func footnote(printerName: String?) -> String {
        "Print again uses the file made for \(printerName ?? "that printer"). On a different printer the model is prepared again for it first."
    }
}

/// Loads the different-printer list, and only when asked, so the main Print again is not slowed by it.
@MainActor
final class ReprintElsewhereModel: ObservableObject {
    enum Phase: Equatable { case idle, loading, loaded(PrintElsewhere), failed(String) }
    @Published private(set) var phase: Phase = .idle

    func load(hub: HubAPI?, run: PrintRun) async {
        guard let hub, let printerId = run.printerId else { phase = .failed("Couldn't reach the hub."); return }
        phase = .loading
        do {
            phase = .loaded(try await hub.printElsewhere(printerId: printerId, file: run.file, startedAt: run.startedAt))
        } catch HubError.notFound {
            phase = .failed("Your hub can't list other printers yet. Update PrinterPilot on your Mac.")
        } catch {
            phase = .failed(HubStore.describe(error))
        }
    }
}

/// "Print again": the printer it was printed on, alone (printing again is usually the same machine). The same machine can print the
/// file as it was, or queue it. "Print on a different printer" is a second, quieter button that asks the hub where the MODEL would
/// go, and hands the chosen printer to the one model page: a file made for one machine can damage another, so it is prepared again.
struct ReprintSheet: View {
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @EnvironmentObject private var queue: QueueModel
    @Environment(\.dismiss) private var dismiss
    let run: PrintRun
    /// Hands the model page request (model, chosen printer) to the Jobs tab, which opens the one model page.
    var onOptimise: (ModelPageRequest) -> Void
    @StateObject private var elsewhere = ReprintElsewhereModel()
    @State private var showElsewhere = false

    @State private var loaded = false
    @State private var library: [LibraryItem] = []
    @State private var working = false
    @State private var problem: String?
    /// Set when the printer's own copy is multi-colour: the screen that asks which head prints which colour.
    @State private var colourAsk: StartFlow.Ask?
    /// A 428 from a mapped start: the hub wants an OK first, so the card is shown HERE. This used to answer
    /// "start this file from the printer's file list instead", which is a "computer says no" wearing a help
    /// string -- it sent the customer somewhere else in the app to do the thing they had just asked for.
    @State private var approval: MappedApproval?
    /// "Add to queue" asks WHICH queue, among those that feed the printer chosen here.
    @State private var pickingQueue: QueuePick?

    private struct QueuePick: Identifiable {
        var id: String { printer.id }
        var printer: Printer
        /// The hub's copy, or nil when only the PRINTER still has the file (`held`): then the printer's copy is queued.
        var file: QueueCandidate?
        var held: HubFile? = nil
        var title: String { file?.name ?? held?.name ?? "" }
    }

    private struct MappedApproval: Identifiable {
        var id: String { token }
        var token: String
        var card: ApprovalCard
        var request: CommandRequest
        var printerId: String
    }
    /// What each printer already holds, keyed by printer id. Asked for because the hub losing a file does
    /// not mean the file is gone — see `JobsLogic.fileOnPrinter`.
    @State private var onPrinter: [String: [HubFile]] = [:]

    private var printedOn: Printer? { store.printer(id: run.printerId ?? "") }
    private var name: String {
        run.file.replacingOccurrences(of: ".gcode", with: "").replacingOccurrences(of: ".3mf", with: "")
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 10) {
                    Card {
                        HStack(spacing: 12) {
                            FilePicture(request: .print(run), width: 64, corner: 12)
                            VStack(alignment: .leading, spacing: 4) {
                                Text(name).font(.ppHeadline).foregroundStyle(Theme.text)
                                Text("\(run.stateLabel), \(Format.relative(run.startedAt))").font(.ppCaption).foregroundStyle(Theme.muted)
                            }
                            Spacer(minLength: 0)
                        }
                    }
                    SectionLabel("Printed on").accessibilityAddTraits(.isHeader)
                    if !loaded {
                        ProgressView().tint(Theme.mark).padding(.top, 30)
                    } else if let p = printedOn {
                        printerCard(p)
                    } else {
                        Text(JobsLogic.fileGoneMessage).font(.ppCaption).foregroundStyle(Theme.muted)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    differentPrinter
                    if let problem {
                        Text(problem).font(.ppCaption).foregroundStyle(Theme.danger).frame(maxWidth: .infinity, alignment: .leading)
                            .accessibilityIdentifier("reprintProblem")
                    }
                    Text(ReprintElsewhereLogic.footnote(printerName: printedOn?.name))
                        .font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
                }
                .padding(.horizontal, Theme.pad)
                .padding(.bottom, 24)
            }
            .ppScreen()
            .navigationTitle("Print again")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() } } }
        }
        .sheet(item: $colourAsk) { ask in
            ColourMapSheet(tools: ask.tools, fileName: ask.displayName,
                            picture: .print(run)) { mapping, tools in
                await startMapped(ask, mapping, tools)
            }
        }
        .sheet(item: $pickingQueue) { pick in
            QueuePickerSheet(title: pick.title, feeding: pick.printer.id,
                             request: { qid in
                                 if let file = pick.file {
                                     return AddToQueueRequest(adaptJob: file.adaptJob, printer: qid == nil ? pick.printer.id : nil, queue: qid)
                                 }
                                 // The printer's own copy, as File details queues it (FilesView).
                                 return AddToQueueRequest(name: pick.title, queue: qid,
                                                          printerFile: .init(printer: pick.printer.id, path: pick.held?.path ?? ""))
                             },
                             onDone: { _ in dismiss() })
                .environmentObject(queue).environmentObject(store)
        }
        .sheet(item: $approval) { pending in
            ApprovalCardView(approval: PrinterCommandModel.PendingApproval(
                                request: pending.request, token: pending.token, card: pending.card),
                             printerName: store.printer(id: pending.printerId)?.name ?? "the printer",
                             onApprove: {
                                 approval = nil
                                 Task {
                                     var req = pending.request
                                     req.confirmToken = pending.token
                                     problem = await send(req, to: pending.printerId)
                                 }
                             },
                             onDecline: {
                                 approval = nil
                                 problem = "Cancelled. Nothing was sent."
                             })
                .presentationDetents([.fraction(0.82), .large])
        }
        .task {
            await queue.refreshCandidates()
            library = (try? await app.hub?.library()) ?? []
            // Ask every printer what it is holding. One printer being unreachable must not stop the
            // others answering, so each is caught on its own and simply contributes nothing.
            var held: [String: [HubFile]] = [:]
            for p in store.printers {
                held[p.id] = (try? await app.hub?.files(printerId: p.id)) ?? []
            }
            onPrinter = held
            loaded = true
        }
    }

    // MARK: Print on a different printer

    @ViewBuilder private var differentPrinter: some View {
        if !showElsewhere {
            Button("Print on a different printer") {
                showElsewhere = true
                Task { await elsewhere.load(hub: app.hub, run: run) }
            }
            .ppSecondary()
            .accessibilityIdentifier("reprintElsewhere")
        } else {
            SectionLabel("On a different printer").accessibilityAddTraits(.isHeader)
            switch elsewhere.phase {
            case .idle, .loading:
                ProgressView().tint(Theme.mark).padding(.top, 10).accessibilityIdentifier("reprintElsewhereLoading")
            case .failed(let why):
                VStack(alignment: .leading, spacing: 8) {
                    Text(why).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                    Button("Try again") { Task { await elsewhere.load(hub: app.hub, run: run) } }
                        .ppSmall().accessibilityIdentifier("reprintElsewhereRetry")
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            case .loaded(let answer):
                if answer.model == nil {
                    Text(answer.noModel ?? "The model for this print isn't on your Mac, so it can't be prepared for another printer.")
                        .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .accessibilityIdentifier("reprintNoModel")
                } else if answer.printers.isEmpty {
                    Text("You have no other printers to print this on.").font(.ppCaption).foregroundStyle(Theme.muted)
                        .accessibilityIdentifier("reprintNoOthers")
                } else {
                    ForEach(answer.printers) { row in elsewhereRow(row, answer) }
                }
            }
        }
    }

    private func elsewhereRow(_ row: PrintElsewhere.Row, _ answer: PrintElsewhere) -> some View {
        Card(padding: 12) {
            VStack(alignment: .leading, spacing: 8) {
                Text(row.name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                if !row.colours.isEmpty || !row.coloursText.isEmpty {
                    HStack(spacing: 6) {
                        ForEach(Array(row.colours.enumerated()), id: \.offset) { _, c in ColourDot(hex: c.hex, size: 12) }
                        if !row.coloursText.isEmpty { Text(row.coloursText).font(.ppCaption).foregroundStyle(Theme.muted) }
                    }
                }
                if let note = row.note, !note.isEmpty {
                    Text(note).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
                if let why = ReprintElsewhereLogic.whyNot(row) {
                    Text(why).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("reprintWhy-\(row.id)")
                } else {
                    Button("Optimise for this printer") {
                        if let req = ReprintElsewhereLogic.request(answer, row: row) { dismiss(); onOptimise(req) }
                    }
                    .ppPrimary()
                    .accessibilityIdentifier("reprintOptimise-\(row.id)")
                }
            }
        }
        // The id names the whole row (its colours, why and Optimise inside it), not only its first line of text.
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("reprintElsewhere-\(row.id)")
    }

    private func printerCard(_ p: Printer) -> some View {
        let actions = JobsLogic.actions(for: run, onto: p, printedOn: printedOn)
        let file = JobsLogic.candidate(for: run, in: queue.candidates, onto: p, printers: store.printers)
        let model = JobsLogic.libraryItem(for: run, in: library, printers: store.printers)
        // Only consulted when the hub has nothing: a hub-prepared file is still the better route, because
        // it carries the queue's ordering and the app's own "ask before starting" step.
        let held = file == nil ? JobsLogic.fileOnPrinter(for: run, in: onPrinter[p.id] ?? []) : nil
        return Card(padding: 12) {
            VStack(alignment: .leading, spacing: 8) {
                Text(p.name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                ForEach(actions, id: \.self) { a in
                    // "Optimise" needs the MODEL to re-slice and cannot use a finished gcode, so the
                    // printer's copy does not rescue it. Printing and queueing can.
                    let usesHeldFile = a != .optimise && file == nil && held != nil
                    let available = a == .optimise ? model != nil : (file != nil || held != nil)
                    Button(a.title) { Task { await perform(a, on: p, file: file, model: model, held: held) } }
                        .ppPrimary()
                        .disabled(working || !available)
                        .accessibilityIdentifier("reprint-\(a == .printAgain ? "again" : a == .addToQueue ? "queue" : "optimise")-\(p.id)")
                    if usesHeldFile {
                        Text(JobsLogic.fileOnPrinterMessage).font(.ppCaption).foregroundStyle(Theme.muted)
                            .accessibilityIdentifier("reprintOnPrinter-\(p.id)")
                    } else if !available {
                        Text(JobsLogic.fileGoneMessage).font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                }
            }
        }
    }

    private func perform(_ a: JobsLogic.Action, on p: Printer, file: QueueCandidate?,
                         model: LibraryItem?, held: HubFile? = nil) async {
        working = true
        defer { working = false }
        switch a {
        case .optimise:
            // Not offered here any more: another printer goes through "Print on a different printer" and the model page.
            return
        case .printAgain, .addToQueue:
            // THE HUB HAS LOST IT AND THE PRINTER HAS NOT. Start the printer's own copy. This is the one action on this
            // screen that does start something, so it says so on the button's own line above, and it only ever happens
            // when the printer is idle: `expectState` is `.idle`, and the hub refuses a command whose expected state does
            // not match what the printer is actually in. ADD TO QUEUE NEVER STARTS ANYTHING, even when only the printer
            // still has the file. It used to fall into the start below with Print again, so "Add to queue" on an idle
            // printer started the print at once (found by the UX sweep). It queues the printer's own copy, asking which
            // queue, like everything else.
            if a == .addToQueue, file == nil, let held {
                pickingQueue = QueuePick(printer: p, file: nil, held: held)
                return
            }
            if file == nil, let held {
                // A multi-colour file asks which head prints which colour first. Anything else, including a hub
                // that cannot say, falls through to the start below, unchanged.
                if let hub = app.hub,
                   case .askColours(let tools) = await StartFlow.plan(hub: hub, printerId: p.id, path: held.path) {
                    colourAsk = StartFlow.Ask(path: held.path, printerId: p.id, tools: tools)
                    return
                }
                // EVERY ANSWER IS READ (review B9). This used to discard the hub's answer and close the sheet, so a printer still
                // reading "Complete" straight after a print (the hub answers "not in the state you expected", nothing sent), or
                // a start the hub wanted an OK for, closed the sheet and started nothing. Now the sheet closes only when the
                // print was really sent; otherwise it stays, saying why, and an OK the hub asks for is shown here.
                if let why = await send(CommandRequest(action: "start", args: ["filename": .string(held.path)], expectState: .idle),
                                        to: p.id) {
                    problem = ReprintWords.refusal(why, printer: store.printer(id: p.id) ?? p)
                }
                return
            }
            guard let file else { return }
            // ADD TO QUEUE ASKS WHICH QUEUE. Print again goes straight onto that printer's own queue, at the front.
            if a == .addToQueue { pickingQueue = QueuePick(printer: p, file: file); return }
            guard await queue.add(file, printer: p.id) else { problem = queue.notice; return }
            // Print again goes to the front, so it is the next thing this printer is asked to start.
            if a == .printAgain, let i = queue.entries.firstIndex(where: { $0.adaptJob == file.adaptJob }), i > 0 {
                await queue.move(from: IndexSet(integer: i), to: 0)
            }
            dismiss()
        }
    }

    /// The colour screen's confirm: starts the printer's own copy with the chosen mapping. Returns a problem to show
    /// on that screen, or nil when it went through.
    private func startMapped(_ ask: StartFlow.Ask, _ mapping: [Int], _ tools: [Int]) async -> String? {
        await send(StartFlow.request(path: ask.path, mapping: mapping, tools: tools), to: ask.printerId)
    }

    /// One place for sending a start, so the approval round trip behaves the same on the first attempt and
    /// on the resend that carries the token.
    private func send(_ request: CommandRequest, to printerId: String) async -> String? {
        do {
            switch try await app.hub?.send(request, to: printerId) {
            case .sent, .sentWithResponse:
                dismiss()
                return nil
            case .stateChanged:
                return ReprintWords.stateChanged
            case .needsConfirmation(let token, let card):
                approval = MappedApproval(token: token, card: card, request: request, printerId: printerId)
                return nil
            case .killSwitch:
                return HubError.killSwitch.message
            case nil:
                return "Couldn't reach the hub. Nothing was sent."
            }
        } catch {
            return (error as? HubError)?.message ?? error.localizedDescription
        }
    }
}
