import Foundation
import SwiftUI
import UserNotifications

/// Holds the print queue the app is showing. It never starts a print on its own: `start` runs only from a tap.
@MainActor
final class QueueModel: ObservableObject {
    enum Phase: Equatable {
        case idle
        case loading
        case ready
        /// The hub answered, but not with a queue (an older hub), or could not be reached. Said in words, never
        /// shown as an empty queue: an empty queue is a fact about the customer's list, this is a fact about the hub.
        case unavailable(String)
    }

    @Published private(set) var entries: [QueueEntry] = []
    /// The named queues, in HIS order (the order is the priority a free printer is offered jobs in). Empty from an older hub.
    @Published private(set) var queues: [QueueInfo] = []
    @Published private(set) var forecast: QueueForecast?
    @Published private(set) var ready: [QueueReady] = []
    @Published private(set) var candidates: [QueueCandidate] = []
    @Published private(set) var phase: Phase = .idle
    /// The last thing that went wrong with an action (remove, reorder, add), in the hub's words.
    @Published var notice: String?
    /// A queued job just removed, waiting out its Undo window before the hub is told (every row can be dismissed in one tap WITH
    /// Undo). Hidden from `entries` meanwhile, whatever the hub reports. If the app is closed in the window the job simply stays
    /// queued: the safe way round, nothing is lost.
    @Published private(set) var undoable: QueueEntry?
    private var removalTask: Task<Void, Never>?
    /// How long Undo is offered. A test may shorten it.
    static var undoWindow: TimeInterval = 6
    /// A refusal to start, by entry id, kept until the next Start so the card keeps saying why.
    @Published private(set) var startProblems: [String: String] = [:]
    /// The pre-flight report behind a refusal, by entry id, for the entries the customer CAN send anyway.
    /// Empty for every other kind of refusal, so the Send anyway button cannot appear where it would do nothing.
    @Published private(set) var blockedBy: [String: Preflight] = [:]
    /// Transfers being followed right now, by entry id.
    @Published private(set) var transfers: [String: QueueTransfer] = [:]
    /// Entries whose Start was tapped and has not answered yet (the tray read, then the start). The button shows it AT
    /// ONCE, so a tap is answered before any network call returns.
    @Published private(set) var starting: Set<String> = []
    /// A tray question waiting to be shown: the job's printer needs the customer to say which loaded tray prints each
    /// colour (a multi-tool Bambu, HUB-API-EXTENSIONS §8b). Set only by a Start tap; the Jobs screen presents it.
    @Published var trayAsk: TrayAsk?

    struct TrayAsk: Identifiable, Equatable {
        let id = UUID()
        var entryId: String
        var printerId: String
        /// Carried through, so a "Send anyway" tap that needed the tray screen still overrides the pre-flight stop.
        var sendAnyway: Bool
        var tools: FileTools
        /// The `/trays` read, for labels only. Empty when it failed.
        var trays: [LoadedTray]
        /// Which screen asked ("jobs", "printer-<id>", "page"), so only that screen presents the sheet.
        var origin: String = "jobs"
        /// Why it cannot start right now (the printer is busy, off...). nil: Start is offered.
        var blocked: String? = nil
    }

    /// THE START SHEET for a printer with no trays to choose (a Klipper printer, a single-reel Bambu): the file's picture,
    /// time, weight, colours and bed temperature, and Start. Opened by Print on a ready file.
    struct StartAsk: Identifiable, Equatable {
        let id = UUID()
        var entryId: String
        var printerId: String
        var tools: FileTools?
        var origin: String
        var blocked: String?
    }
    @Published var startAsk: StartAsk?

    private(set) var hub: HubAPI?
    private var pollers: [String: Task<Void, Never>] = [:]
    private let notifier: ReadyNotifier
    private let pollInterval: UInt64

    init(notifier: ReadyNotifier? = nil, pollIntervalNanos: UInt64 = 1_000_000_000) {
        self.notifier = notifier ?? ReadyNotifier()
        self.pollInterval = pollIntervalNanos
    }

    func configure(hub: HubAPI?) {
        for t in pollers.values { t.cancel() }
        pollers.removeAll()
        self.hub = hub
        entries = []; queues = []; forecast = nil; ready = []; candidates = []; transfers = [:]; startProblems = [:]; blockedBy = [:]; notice = nil
        phase = hub == nil ? .idle : .loading
        notifier.reset()
    }

    // MARK: Reading

    func refresh() async {
        guard let hub else { phase = .idle; return }
        if entries.isEmpty && phase != .ready { phase = .loading }
        do {
            apply(try await hub.queue())
        } catch HubError.notFound {
            phase = .unavailable("This hub does not have a queue yet, so there is nothing to show. Your list is not empty: the hub could not be asked. Update the hub to use the queue.")
        } catch let f as QueueFailure {
            phase = .unavailable(f.message)
        } catch {
            if phase != .ready { phase = .unavailable(HubStore.describe(error)) }
        }
    }

    func refreshCandidates() async {
        guard let hub else { candidates = []; return }
        candidates = (try? await hub.queueCandidates()) ?? []
    }

    /// One section per queue, in his queue order. An older hub with no named queues is one section holding everything.
    var sections: [QueueSection] { QueueSections.group(queues: queues, entries: entries) }

    /// The job a printer will be offered next, from the forecast, for the Printers card.
    func nextUp(for printerId: String) -> (entry: QueueEntry, doneBy: Date?)? {
        guard let f = forecast?.printers.first(where: { $0.printerId == printerId }),
              let id = f.nextEntryId, let e = entries.first(where: { $0.id == id }) else { return nil }
        return (e, e.plan?.doneAt)
    }

    private func apply(_ snap: QueueSnapshot) {
        entries = snap.entries.filter { $0.id != undoable?.id }
        queues = snap.queues
        forecast = snap.forecast
        ready = snap.ready
        phase = .ready
        for e in snap.entries {
            if let t = e.transfer, t.isActive, pollers[e.id] == nil { follow(e.id) }
        }
        notifier.process(ready: snap.ready)
    }

    // MARK: Changing

    @discardableResult
    func add(_ c: QueueCandidate, printer: String?) async -> Bool {
        guard let hub else { return false }
        do {
            _ = try await hub.addToQueue(AddToQueueRequest(adaptJob: c.adaptJob, printer: printer, name: nil))
            notice = nil
            await refresh()
            await refreshCandidates()
            return true
        } catch {
            notice = Self.words(error)
            return false
        }
    }

    /// A G-code file chosen on the Mac (or added from the phone), with the printer it was sliced for.
    @discardableResult
    func addFile(path: String, name: String, madeFor printerId: String) async -> Bool {
        guard let hub else { return false }
        do {
            _ = try await hub.addToQueue(AddToQueueRequest(adaptJob: nil, printer: nil, name: name, path: path,
                                                           preparedFor: printerId))
            notice = nil
            await refresh()
            return true
        } catch {
            notice = Self.words(error)
            return false
        }
    }

    /// Remove, with Undo: the row goes at once and the hub is told when the Undo window closes (or when another job is
    /// removed, so only one Undo is ever on screen). A refusal from the hub puts the row back with the reason.
    func remove(_ e: QueueEntry) async {
        await commitRemoval()
        undoable = e
        entries.removeAll { $0.id == e.id }
        removalTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(Self.undoWindow * 1_000_000_000))
            guard !Task.isCancelled else { return }
            self?.removalTask = nil
            await self?.commitRemoval()
        }
    }

    /// Undo: the hub was never told, so the job is simply shown again, where it was.
    func undoRemove() async {
        removalTask?.cancel(); removalTask = nil
        undoable = nil
        await refresh()
    }

    /// Tell the hub about the removal waiting for its Undo window, now.
    func commitRemoval() async {
        guard let e = undoable else { return }
        removalTask?.cancel(); removalTask = nil
        undoable = nil
        guard let hub else { return }
        do {
            try await hub.removeFromQueue(id: e.id)
            notice = nil
        } catch {
            notice = Self.words(error)       // it is still in the queue: the refresh below shows it again, with why
        }
        await refresh()
    }

    /// Drag-to-reorder. The list moves at once and goes back, with the reason, if the hub refuses.
    func move(from: IndexSet, to: Int) async {
        guard let hub else { return }
        let before = entries
        var moved = entries
        moved.move(fromOffsets: from, toOffset: to)
        guard moved.map(\.id) != before.map(\.id) else { return }
        entries = moved
        do {
            apply(try await hub.reorderQueue(moved.map(\.id)))
            notice = nil
        } catch {
            entries = before
            notice = Self.words(error)
            await refresh()
        }
    }

    // MARK: Named queues
    //
    // NOTHING BELOW STARTS A PRINT. Adding, moving, reordering, renaming and relinking only change the list; `start` (below) is
    // the only thing that reaches `startQueued`, and it runs only from a tap. Pinned by `QueuesNeverStartTests`.

    /// The view a mutation answers with. `ready` is left alone: a mutation's answer carries none, and replacing it would make the
    /// next refresh announce every free printer again.
    private func applyView(_ snap: QueueSnapshot) {
        entries = snap.entries.filter { $0.id != undoable?.id }
        if !snap.queues.isEmpty { queues = snap.queues }
        if let f = snap.forecast { forecast = f }
    }

    /// Any add: a prepared file, a Library model, a printer's own file, or a site page. `replaces` puts a just-prepared file in
    /// the place of the model row it came from. Returns the new row, or nil with `notice` set.
    @discardableResult
    func add(_ request: AddToQueueRequest) async -> QueueEntry? {
        guard let hub else { return nil }
        do {
            let e = try await hub.addToQueue(request)
            notice = nil
            await refresh()
            // A prepared file that was just queued is no longer "ready to print": the Make tab's card goes at once.
            await refreshCandidates()
            return e
        } catch {
            notice = Self.words(error)
            return nil
        }
    }

    /// Drag-to-reorder inside ONE queue. The request names the queue and carries exactly that queue's ids, so the other
    /// queues' jobs keep their places. Goes back, with the reason, if the hub refuses.
    func move(from: IndexSet, to: Int, inQueue queueId: String) async {
        guard let hub, let section = sections.first(where: { $0.id == queueId }) else { return }
        var ids = section.entries.map(\.id)
        let before = ids
        ids.move(fromOffsets: from, toOffset: to)
        guard ids != before else { return }
        let savedQueues = queues
        if let i = queues.firstIndex(where: { $0.id == queueId }) { queues[i].entryIds = ids }
        do {
            let snap = queueId.isEmpty ? try await hub.reorderQueue(ids) : try await hub.reorderQueue(ids, queueId: queueId)
            applyView(snap)
            notice = nil
        } catch {
            queues = savedQueues
            notice = Self.words(error)
            await refresh()
        }
    }

    /// Move a job to another queue (it goes last there). The hub refuses, and changes nothing, when none of that queue's
    /// printers could print the file; its sentence is shown as it is.
    func moveEntry(_ id: String, toQueue queueId: String) async {
        guard let hub else { return }
        do {
            applyView(try await hub.editQueueEntry(id: id, QueueEntryEdit(queue: queueId)))
            notice = nil
        } catch { notice = Self.words(error) }
        await refresh()
    }

    func rename(entry id: String, to name: String) async {
        guard let hub, !name.trimmingCharacters(in: .whitespaces).isEmpty else { return }
        do {
            applyView(try await hub.editQueueEntry(id: id, QueueEntryEdit(name: name)))
            notice = nil
        } catch { notice = Self.words(error) }
        await refresh()
    }

    /// `printers` is `.all` or a non-empty list of printer ids. Returns the new queue's id.
    @discardableResult
    func createQueue(name: String, printers: QueueLinks) async -> String? {
        guard let hub else { return nil }
        do {
            let snap = try await hub.createQueue(name: name, printers: printers)
            applyView(snap)
            notice = nil
            await refresh()
            return snap.created
        } catch { notice = Self.words(error); return nil }
    }

    @discardableResult
    func editQueue(_ id: String, name: String? = nil, printers: QueueLinks? = nil) async -> Bool {
        await mutate { try await $0.editQueue(id: id, name: name, printers: printers) }
    }

    /// A queue with jobs needs `moveTo`: the queue they go to. No file is deleted.
    @discardableResult
    func deleteQueue(_ id: String, moveTo: String?) async -> Bool {
        await mutate { try await $0.deleteQueue(id: id, moveTo: moveTo) }
    }

    /// Reorder the queues themselves: the order is the priority a free printer is offered jobs in.
    func orderQueues(from: IndexSet, to: Int) async {
        var ids = queues.map(\.id)
        let before = ids
        ids.move(fromOffsets: from, toOffset: to)
        guard ids != before else { return }
        let saved = queues
        queues = ids.compactMap { id in queues.first { $0.id == id } }
        let ok = await mutate { try await $0.orderQueues(ids) }
        if !ok { queues = saved }
    }

    private func mutate(_ call: (HubAPI) async throws -> QueueSnapshot) async -> Bool {
        guard let hub else { return false }
        do {
            applyView(try await call(hub))
            notice = nil
            await refresh()
            return true
        } catch {
            notice = Self.words(error)
            return false
        }
    }

    /// The one tap. Upload and start; every refusal is kept and shown, and the entry stays in the queue.
    ///
    /// `sendAnyway` is passed on only when the customer has been shown a pre-flight stop and chosen to go
    /// ahead. It is never the default and never set by the app on its own account.
    ///
    /// A PRINTER THAT NEEDS A TRAY MAPPING (a multi-tool Bambu) is asked about first: `GET /v1/queue/{id}/tools`, and
    /// only an answer with `mapping_kind == "bambu_trays"` opens the tray screen instead of starting. Every other
    /// answer, and any failure to ask (an older hub, a dropped connection), starts exactly as before. The one cost on
    /// the ordinary path is that read (and a `/trays` read alongside it, abandoned unanswered), both read-only.
    func start(_ entryId: String, on printerId: String?, sendAnyway: Bool = false) async {
        guard let hub, transfers[entryId]?.isActive != true, !starting.contains(entryId) else { return }
        starting.insert(entryId)
        defer { starting.remove(entryId) }
        startProblems[entryId] = nil
        blockedBy[entryId] = nil
        let pid = printerId ?? entries.first { $0.id == entryId }?.targetPrinter
        if let pid, let ask = await trayQuestion(hub, entryId: entryId, printerId: pid, sendAnyway: sendAnyway) {
            trayAsk = ask
            return
        }
        do {
            let t = try await hub.startQueued(id: entryId, printerId: printerId, sendAnyway: sendAnyway)
            transfers[entryId] = t
            follow(entryId)
        } catch {
            // The hub says this printer needs the trays confirmed (the tools read above failed or said otherwise):
            // open the tray screen now rather than leaving a refusal with nothing to press.
            if let f = error as? QueueFailure, f.needsTrayConfirmation, let pid,
               let ask = await trayQuestion(hub, entryId: entryId, printerId: pid, sendAnyway: sendAnyway) {
                trayAsk = ask
                return
            }
            // A pre-flight stop is the one refusal the customer can overrule, so it is kept apart from the
            // others: the screen offers Send anyway for this and for nothing else.
            if let f = error as? QueueFailure, f.canSendAnyway {
                blockedBy[entryId] = f.preflight
            }
            startProblems[entryId] = Self.words(error)
            await refresh()                  // the hub also keeps the reason on the entry
        }
    }

    /// PRINT, from a ready file's row (Jobs or the printer's page): ALWAYS opens a start sheet, never starts on its own (one clear
    /// Print that shows what will happen, colours included). A multi-tool Bambu gets the tray sheet; every other printer the plain
    /// one. `blocked` (the printer is busy or off) opens it to look at, with Start off.
    func openStart(_ entryId: String, on printerId: String, origin: String, blocked: String? = nil) async {
        guard let hub, !starting.contains(entryId) else { return }
        starting.insert(entryId)
        defer { starting.remove(entryId) }
        startProblems[entryId] = nil
        if var ask = await trayQuestion(hub, entryId: entryId, printerId: printerId, sendAnyway: false) {
            ask.origin = origin
            ask.blocked = blocked
            trayAsk = ask
            return
        }
        let tools = try? await hub.queueTools(id: entryId, printerId: printerId)
        startAsk = StartAsk(entryId: entryId, printerId: printerId, tools: tools, origin: origin, blocked: blocked)
    }

    /// The plain start sheet's Start. nil when the hub took it (the row then follows the transfer); else the words.
    func startFromSheet(_ ask: StartAsk) async -> String? {
        guard let hub else { return "The app is not connected to the hub." }
        startProblems[ask.entryId] = nil
        blockedBy[ask.entryId] = nil
        do {
            let t = try await hub.startQueued(id: ask.entryId, printerId: ask.printerId, sendAnyway: false)
            transfers[ask.entryId] = t
            follow(ask.entryId)
            return nil
        } catch {
            if let f = error as? QueueFailure, f.canSendAnyway { blockedBy[ask.entryId] = f.preflight }
            startProblems[ask.entryId] = Self.words(error)
            await refresh()
            return Self.words(error)
        }
    }

    /// The tray question for this job on this printer, or nil when there is none (or it could not be asked).
    private func trayQuestion(_ hub: HubAPI, entryId: String, printerId: String, sendAnyway: Bool) async -> TrayAsk? {
        // Both reads at once: the tray LABELS must not cost a second round trip on the tray path. On every other
        // path the trays read is abandoned without being waited for.
        let traysRead = Task { try? await hub.printerTrays(printerId: printerId) }
        guard let tools = try? await hub.queueTools(id: entryId, printerId: printerId), tools.isTrayMapping else {
            traysRead.cancel()
            return nil
        }
        let trays = await traysRead.value ?? []
        return TrayAsk(entryId: entryId, printerId: printerId, sendAnyway: sendAnyway, tools: tools, trays: trays)
    }

    /// The tray screen's Start: the customer's trays, and whether he agreed to a colour that differs. nil when the hub
    /// took it (the transfer is then followed exactly as an ordinary start's); otherwise the hub's words, for the sheet.
    func startMapped(_ ask: TrayAsk, trays: [String: Int], allowColourMismatch: Bool) async -> ColourMapTrayRefusal? {
        guard let hub else {
            return ColourMapTrayRefusal(message: "The app is not connected to the hub.", colourMismatch: false)
        }
        startProblems[ask.entryId] = nil
        blockedBy[ask.entryId] = nil
        do {
            let t = try await hub.startQueuedMapped(id: ask.entryId, .mapped(printer: ask.printerId, sendAnyway: ask.sendAnyway,
                                                                            trays: trays, allowColourMismatch: allowColourMismatch))
            transfers[ask.entryId] = t
            follow(ask.entryId)
            return nil
        } catch {
            let f = error as? QueueFailure
            if let f, f.canSendAnyway { blockedBy[ask.entryId] = f.preflight }
            // Kept on the card too, so closing the sheet does not lose why it did not start.
            startProblems[ask.entryId] = Self.words(error)
            return ColourMapTrayRefusal(message: Self.words(error), colourMismatch: f?.colourMismatch == true)
        }
    }

    private func follow(_ entryId: String) {
        pollers[entryId]?.cancel()
        pollers[entryId] = Task { [weak self] in
            guard let self else { return }
            var misses = 0
            while !Task.isCancelled {
                guard let hub = self.hub else { return }
                do {
                    let t = try await hub.queueTransfer(id: entryId)
                    misses = 0
                    self.transfers[entryId] = t
                    if !t.isActive {
                        if t.state == .refused || t.state == .failed { self.startProblems[entryId] = QueueText.transfer(t) }
                        break
                    }
                } catch {
                    misses += 1
                    // The hub restarted or is unreachable: say so rather than showing "sending" for ever.
                    if misses >= 5 {
                        self.startProblems[entryId] = "The app lost contact with the hub while this was sending. Pull down to see where it got to."
                        break
                    }
                }
                try? await Task.sleep(nanoseconds: self.pollInterval)
            }
            self.pollers[entryId] = nil
            if !Task.isCancelled { await self.refresh() }
        }
    }

    static func words(_ error: Error) -> String {
        if let f = error as? QueueFailure { return f.message }
        if case HubError.notFound = error { return QueueText.hubTooOld }
        return HubStore.describe(error)
    }
}

// MARK: - "A printer is free" nudges

/// One local notification when a printer becomes free with a job next, grouped when several do at once
/// ("Ready for the next physical step", never one per printer). It speaks only when
/// the set of (printer, job) pairs gains something it has not told about, so a refresh never repeats itself.
///
/// What this is NOT: a push from the hub. The hub CAN send pushes now (`hub/printerpilot_hub/push.py`),
/// but it sends print-state events and alerts, not this; so this one still fires only while the app is awake.
@MainActor
final class ReadyNotifier {
    private var told: Set<String> = []
    /// The first snapshot after connecting only sets the baseline: whatever is already free is on the screen, and a
    /// nudge for something that was true before the app opened is noise.
    private var primed = false
    private let post: (_ title: String, _ body: String) -> Void

    init(post: @escaping (_ title: String, _ body: String) -> Void = ReadyNotifier.postLocal) {
        self.post = post
    }

    func reset() { told = []; primed = false }

    /// Returns what was posted, for tests.
    @discardableResult
    func process(ready: [QueueReady]) -> (title: String, body: String)? {
        let now = Set(ready.map(\.id))
        let fresh = ready.filter { !told.contains($0.id) }
        told = now                     // a printer that stops being ready can be told about again next time
        guard primed else { primed = true; return nil }
        guard let msg = Self.message(for: fresh) else { return nil }
        post(msg.title, msg.body)
        return msg
    }

    static func message(for fresh: [QueueReady]) -> (title: String, body: String)? {
        switch fresh.count {
        case 0: return nil
        case 1: return ("Ready for your next print", fresh[0].message)
        default:
            return ("\(fresh.count) printers are free",
                    "Your next prints are ready to start. Open the queue to start them.")
        }
    }

    nonisolated static func postLocal(title: String, body: String) {
        let c = UNMutableNotificationContent()
        c.title = title
        c.body = body
        c.sound = .default
        // One identifier, so a newer nudge replaces an older one instead of stacking.
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "queue-ready", content: c, trigger: nil))
    }
}
