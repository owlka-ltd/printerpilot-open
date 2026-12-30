import Combine
import Foundation
import Observation
import SwiftUI

/// ONE PRINTER'S LIVE VALUE, observed on its own (review A2).
///
/// All printers used to sit in one `@Published` array, so a temperature tick on ONE printer sent `objectWillChange` to
/// every screen holding the store: Printers, every printer page, the camera, Jobs, Make and the root, several times a
/// second. Each printer now lives in its own cell, tracked by Swift Observation, so SwiftUI redraws a view only when a
/// value that view actually READ has changed: a printer page reads its own cell and nothing else; a screen that lists
/// every printer reads every cell, as it should. `HubStore` is still the `ObservableObject` the views are handed;
/// only the printers moved.
@MainActor @Observable
final class PrinterCell {
    var value: Printer
    /// Bumped on every change, so a merge done off the main thread can tell whether the printer moved meanwhile
    /// without comparing two whole printers on the main thread.
    @ObservationIgnored var version = 0
    init(_ value: Printer) { self.value = value }
}

/// What changes only when the LIST changes (a printer added, removed or re-ordered), and the alert ids every tab's
/// bell counts. Both are assigned only when different, so a temperature tick never touches them.
@MainActor @Observable
final class HubStoreLive {
    var ids: [String] = []
    var alertIds: [String] = []
}

/// Holds the printers the app is showing and keeps them live: one SSE stream per
/// printer, plus a slow poll so printers added or removed elsewhere appear.
@MainActor
final class HubStore: ObservableObject {
    enum Phase: Equatable {
        case idle
        case loading
        case ready
        case failed(String)
    }

    /// Every printer, in the hub's order. Reading this in a view's body makes the view redraw when ANY printer changes;
    /// a view about one printer should read `printer(id:)` instead, which redraws it only for that printer.
    var printers: [Printer] { live.ids.compactMap { cells[$0]?.value } }
    /// The same list as a Combine stream, sent after every change (the old `$printers`). Starts with the current list.
    var printersPublisher: AnyPublisher<[Printer], Never> { printersSubject.eraseToAnyPublisher() }
    /// The ids of every row in the bell (`AlertFeed.items`), so a tab's badge can count unread rows without reading
    /// every printer, and so without redrawing on every tick. Changes only when a row appears or goes.
    var alertFeedIds: [String] { live.alertIds }

    private var cells: [String: PrinterCell] = [:]
    private let live = HubStoreLive()
    private let printersSubject = CurrentValueSubject<[Printer], Never>([])
    /// How a stream update is folded into a printer. Runs OFF the main thread (review A1). A test swaps it to see
    /// where it ran; the app never does.
    var merger: @Sendable (Data, Printer) throws -> Printer = { try PrinterStream.merge(partial: $0, into: $1) }
    /// Error rows the customer marked as dealt with on this phone (review C5). Forgotten once the printer leaves the error state,
    /// so the next fault is shown again. Local only: nothing is sent. Re-assigned only when it actually changes.
    @Published private(set) var dealtWith: Set<String> = []
    /// When the hub last told this phone anything about its printers (a list, a reload or a stream update). NOT published, on
    /// purpose: a screen that shows staleness reads it on its own slow clock (`StaleNote`), so this adds no redraws (review B4).
    private(set) var lastHeard: Date?
    /// Printers that went offline while the app was watching. Shown in "Needs you" until the
    /// printer returns or the customer dismisses it.
    @Published private(set) var droppedOffline: Set<String> = []
    @Published private(set) var phase: Phase = .idle
    @Published private(set) var lastRefreshed: Date?
    /// True while a refresh runs behind a failure card. The card stays on screen (see `refresh`), so this is the
    /// only way a "Try again" tap can show it did something.
    @Published private(set) var retrying = false

    /// True once the app has been trying to reach the hub, without ever succeeding, for `displayDelay`. DISPLAY ONLY:
    /// it changes what the Printers screen SAYS ("Connecting" becomes "Can't reach the hub") and nothing else. It is
    /// NOT a network timeout: no request is cancelled or abandoned when it flips, the poll and the streams carry on
    /// exactly as before, and a connection that lands at 61 s, or at an hour, still replaces the failure card.
    @Published private(set) var failureMayBeShown = false
    /// What the last failed look said, so a screen can tell an answer from a silence (see `ConnectionDisplay`).
    @Published private(set) var lastError: Error?

    /// How long the screen says "Connecting" before it will say "Can't reach the hub". A DISPLAY choice, not a network timeout
    /// (see `failureMayBeShown`).
    let displayDelay: TimeInterval
    private var graceTask: Task<Void, Never>?
    /// Asked whether the last error is a CONFIRMED failure (set by `AppModel`, which knows the route and the phone's
    /// measured problems). nil = nothing is ever confirmed here, so only the clock settles.
    var confirmsFailure: ((Error?) -> Bool)?

    init(displayDelay: TimeInterval = 60) { self.displayDelay = displayDelay }

    private(set) var hub: HubAPI?
    /// THE HUB'S ONE ANSWER (`GET /v1/overview`): verdict, freshness, action cards. Its own observable cell, so a screen that
    /// draws the verdict redraws when the answer changes and never because a printer ticked (see `HubStoreOverview.swift`).
    let overviewState = OverviewState()
    /// Where the last answer is kept between launches, so Printers paints it at once with its true age. Nil (tests, the demo
    /// hub) keeps nothing. Set by `AppModel` for a real hub only.
    var lastKnownURL: URL?
    var overviewTask: Task<Void, Never>?
    /// The road (`OverviewState.road`) an overview is being asked on; nil when none is.
    var overviewInFlight: Int?
    var overviewKick: Task<Void, Never>?
    private var streamTasks: [String: Task<Void, Never>] = [:]
    private var pollTask: Task<Void, Never>?
    private var streaming = false

    /// - Parameter sameHub: true when only the ROUTE to the same Mac changed (home network <-> relay). The printers already
    ///   on screen are then KEPT until the new route's first look replaces them. Clearing them made every open printer page
    ///   flash "Printer not found" on a route switch (seen on the SV08 page) -- a transient miss shown as an error. A
    ///   DIFFERENT hub (new pairing, settings changed, demo) still starts empty: its printers are not these.
    func configure(hub: HubAPI?, sameHub: Bool = false) {
        let keepPrinters = sameHub && hub != nil && !printers.isEmpty
        stopStreaming(leaving: false)
        if sameHub && hub != nil { overviewState.changeRoad() }
        // A route change (`AppModel.reselectRoute`) re-configures the store. If a failure is SHOWING it stays up and
        // the new look runs behind it, as `refresh` does; otherwise a route switch would flip failed -> spinner ->
        // failed. "Showing" means the clock has let it show OR it is confirmed: a confirmed failure appears before the
        // clock fires, so the clock alone would let a route change flip it. Showing is then latched.
        var failureShowing = false
        if case .failed = phase { failureShowing = failureMayBeShown || (confirmsFailure?(lastError) ?? false) }
        let keepFailure = hub != nil && failureShowing
        if keepFailure { failureMayBeShown = true }
        self.hub = hub
        configureOverview(sameHub: sameHub, hasHub: hub != nil)
        if keepPrinters { return }
        setPrinters([])
        if hub == nil {
            phase = .idle
            endAttempt()
        } else if !keepFailure {
            phase = .loading
            beginAttemptIfNeeded()
        }
    }

    /// The clock starts at the FIRST look and is not restarted by later looks (the 30 s poll), so "Connecting" cannot
    /// come back after the failure has been shown.
    private func beginAttemptIfNeeded() {
        guard graceTask == nil, !failureMayBeShown else { return }
        let delay = displayDelay
        graceTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000))
            guard !Task.isCancelled else { return }
            self?.failureMayBeShown = true
        }
    }

    private func endAttempt() {
        graceTask?.cancel(); graceTask = nil
        failureMayBeShown = false
        lastError = nil
    }

    /// One printer. A view that reads this redraws when THAT printer changes, or when the list itself does (so a page
    /// waiting for its printer to appear, or showing one that was removed, still hears about it) -- never because a
    /// different printer ticked.
    func printer(id: String) -> Printer? {
        guard live.ids.contains(id) else { return nil }
        return cells[id]?.value
    }

    func dismissOffline(id: String) {
        guard droppedOffline.contains(id) else { return }
        droppedOffline.remove(id)
        updateAlertIds()
    }

    // MARK: Changing the printers
    //
    // Every change goes through `setPrinters` or `setOne`, which touch only what actually changed: the cell of a
    // printer whose value differs, the id list when membership or order differs, and the `@Published` offline set
    // only when it differs (it used to be re-assigned, and so re-published to every screen, on every tick).

    private func setPrinters(_ list: [Printer]) {
        // A drag the hub has not yet confirmed outranks what the hub last said, so a poll landing mid-save (or a failed save)
        // never puts the cards back where they were.
        let new = pendingOrder.map { PrinterOrder.apply($0, to: list) } ?? list
        let old = printers
        var next: [String: PrinterCell] = [:]
        var changed = false
        for p in new {
            if let cell = next[p.id] ?? cells[p.id] {
                if cell.value != p { cell.value = p; cell.version += 1; changed = true }
                next[p.id] = cell
            } else {
                next[p.id] = PrinterCell(p)
                changed = true
            }
        }
        cells = next
        let ids = new.map(\.id)
        if ids != live.ids { live.ids = ids; changed = true }
        if changed { didChange(old: old) }
    }

    /// - Parameter knownDifferent: the caller has already established (off the main thread) that `p` differs.
    private func setOne(_ p: Printer, knownDifferent: Bool = false) {
        guard let cell = cells[p.id], live.ids.contains(p.id) else { setPrinters(printers + [p]); return }
        guard knownDifferent || cell.value != p else { return }
        let before = cell.value
        let old = printers
        cell.value = p
        cell.version += 1
        // The bell's rows come from alerts, reachability and state; a temperature or progress tick cannot change them.
        let bellMayChange = before.alerts != p.alerts || before.online != p.online || before.state != p.state
            || before.name != p.name
        didChange(old: old, bellMayChange: bellMayChange)
    }

    private func didChange(old: [Printer], bellMayChange: Bool = true) {
        let now = printers
        let dropped = OfflineWatch.update(dropped: droppedOffline, old: old, new: now)
        if dropped != droppedOffline { droppedOffline = dropped }
        if !dealtWith.isEmpty {
            let kept = DealtWith.prune(dealtWith, printers: now)
            if kept != dealtWith { dealtWith = kept }
        }
        if bellMayChange { updateAlertIds(); overviewMayHaveChanged() }
        printersSubject.send(now)
    }

    private func updateAlertIds() {
        let ids = AlertFeed.items(printers: printers, droppedOffline: droppedOffline).map(\.id)
        if ids != live.alertIds { live.alertIds = ids }
    }

    func markDealtWith(id: String) { if !dealtWith.contains(id) { dealtWith.insert(id) } }

    func refresh() async {
        guard let hub else { phase = .idle; return }
        beginAttemptIfNeeded()
        // THE CUSTOMER WAITS ONCE, NOT REPEATEDLY. This used to be `if printers.isEmpty { phase = .loading }` on every
        // call, and the 30 s poll calls this: a phone that cannot reach its Mac had its failure card replaced by a
        // spinner at every poll, for ever, so the screen was a spinner most of the time and could not be told from a
        // slow signal. A spinner means "first look, nothing known yet". Once a look has FAILED the failure stays on
        // screen, and later looks run behind it: a success replaces it, a failure rewrites it, and nothing flips it
        // back to "loading". `retrying` carries the one thing the spinner was doing for a tapped "Try again".
        // Pinned by `HubStoreFailureTests`; a refactor that restores the old line makes them fail.
        var behindFailure = false
        if case .failed = phase { behindFailure = true }
        if printers.isEmpty && !behindFailure { phase = .loading }
        if behindFailure { retrying = true }
        defer { retrying = false }
        let road = overviewState.road
        overviewState.noteAsked(at: Date())      // a silent Mac holds this list for minutes; the line must not wait on it
        do {
            let list = try await hub.printers()
            guard road == overviewState.road else { return }      // asked before a change of road: the new road's list counts
            overviewState.noteAnswered(at: Date(), stillAsking: overviewInFlight == overviewState.road)
            setPrinters(list)
            if pendingOrder != nil, !savingOrder { Task { [weak self] in await self?.saveOrder() } }
            lastRefreshed = Date()
            lastHeard = lastRefreshed
            phase = .ready
            endAttempt()
            if streaming { syncStreams() }
            await refreshOverview()
        } catch {
            // A CANCELLED look is not a failed look. It means the app replaced this attempt with another (a route
            // change re-configures the store and starts a new refresh) or the task was abandoned. Reporting it put
            // "(Swift.CancellationError error 1.)" on the user's screen. Whatever the screen showed before still stands;
            // the attempt that replaced this one reports its own result.
            if HubError.isCancellation(error) || Task.isCancelled { return }
            overviewState.noteFailure(at: Date(), road: road)
            if printers.isEmpty {
                phase = .failed(Self.describe(error))
                lastError = error
                beginAttemptIfNeeded()
            }
        }
    }

    func upsert(_ p: Printer) {
        setOne(p)
        if streaming { syncStreams() }
    }

    func remove(id: String) {
        setPrinters(printers.filter { $0.id != id })
        streamTasks[id]?.cancel()
        streamTasks[id] = nil
    }

    /// Re-fetch one printer (used after a command, and after a 409).
    func reload(id: String) async {
        guard let hub, let p = try? await hub.printer(id: id) else { return }
        lastHeard = Date()
        upsert(p)
    }

    // MARK: The shared printer order
    //
    // ONE order, kept on the hub (`PUT /v1/printers/order`), so the phone and the Mac app agree. A drag shows at once, is
    // remembered here (and in `orderDefaults`, so a relaunch keeps it) until the hub has it, and a failed save says so on
    // screen and is retried by the next look. It is never quietly put back.

    /// Set when the last save of the order did not reach the hub. Plain words, shown by `PrinterOrderNotice`.
    @Published private(set) var orderSaveProblem: String?
    /// The order the customer chose that the hub has not confirmed. nil = nothing waiting.
    private(set) var pendingOrder: [String]?
    private var savingOrder = false
    private var orderDefaults: UserDefaults?
    private static let pendingOrderKey = "printerpilot.pendingPrinterOrder"

    /// Keep an unsaved order across launches. The app calls this once; tests that do not call it keep nothing.
    func keepPendingOrder(in defaults: UserDefaults) {
        orderDefaults = defaults
        if pendingOrder == nil, let saved = defaults.stringArray(forKey: Self.pendingOrderKey), !saved.isEmpty {
            pendingOrder = saved
            setPrinters(printers)
        }
    }

    /// Drag `dragged` onto `target`: the cards move NOW, and the new order is sent to the hub.
    func movePrinter(_ dragged: String, onto target: String) {
        let ids = printers.map(\.id)
        let next = PrinterOrder.moving(ids, dragged: dragged, onto: target)
        guard next != ids else { return }
        pendingOrder = next
        orderDefaults?.set(next, forKey: Self.pendingOrderKey)
        setPrinters(printers)
        Task { [weak self] in await self?.saveOrder() }
    }

    /// "Try again" on the notice, and the retry after every successful look.
    func retryOrderSave() { Task { [weak self] in await self?.saveOrder() } }

    func saveOrder() async {
        guard !savingOrder, let hub else { return }
        savingOrder = true
        defer { savingOrder = false }
        while let sent = pendingOrder {
            do {
                _ = try await hub.setPrinterOrder(sent)
                if pendingOrder == sent {
                    pendingOrder = nil
                    orderDefaults?.removeObject(forKey: Self.pendingOrderKey)
                }
                orderSaveProblem = nil
            } catch {
                if HubError.isCancellation(error) || Task.isCancelled { return }
                orderSaveProblem = "Couldn't save the new printer order to your Mac. It is kept on this iPhone and will be sent again."
                return
            }
        }
    }

    // MARK: Live updates

    func startStreaming() {
        guard hub != nil, !streaming else { return }
        streaming = true
        syncStreams()
        startOverviewPoll()
        pollTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 30_000_000_000)
                await self?.refresh()
            }
        }
    }

    /// `leaving`: the app is no longer showing. Not so when only the road to the Mac changes.
    func stopStreaming(leaving: Bool = true) {
        streaming = false
        pollTask?.cancel(); pollTask = nil
        overviewTask?.cancel(); overviewTask = nil
        for t in streamTasks.values { t.cancel() }
        streamTasks.removeAll()
        if leaving { overviewState.pause() }
    }

    private func syncStreams() {
        let ids = Set(printers.map(\.id))
        for (id, t) in streamTasks where !ids.contains(id) { t.cancel(); streamTasks[id] = nil }
        for id in ids where streamTasks[id] == nil {
            streamTasks[id] = Task { [weak self] in await self?.run(streamFor: id) }
        }
    }

    private func run(streamFor id: String) async {
        var backoff: UInt64 = 1
        while !Task.isCancelled {
            guard let hub else { return }
            do {
                for try await payload in hub.stream(printerId: id) {
                    backoff = 1
                    await apply(payload, to: id)
                }
            } catch {
                // fall through to retry
            }
            if Task.isCancelled { return }
            try? await Task.sleep(nanoseconds: backoff * 1_000_000_000)
            backoff = min(backoff * 2, 15)
            await reload(id: id)
        }
    }

    /// Folds one stream update into its printer. THE MERGE RUNS OFF THE MAIN THREAD (review A1): it encodes the whole
    /// printer to JSON, merges, and decodes it back, several times a second per printer, and doing that on the main
    /// thread is what made every tap and scroll stutter while anything printed. Only the result is put back on the
    /// main thread, and only if it differs.
    ///
    /// If the printer changed while the merge ran (a poll or a reload landed), the update is merged again onto the
    /// newer value, so it is never lost and never applied to a stale printer. Updates for one printer arrive one at a
    /// time (`run(streamFor:)` awaits each), so they still apply in order.
    func apply(_ payload: Data, to id: String) async {
        let merge = merger
        for _ in 0..<3 {
            guard let cell = cells[id] else { return }
            let base = cell.value, version = cell.version
            let merged: Printer?? = await Task.detached(priority: .userInitiated) { () -> Printer?? in
                guard let m = try? merge(payload, base) else { return .none }      // not a usable update
                return m == base ? .some(nil) : .some(m)                            // nil inside: nothing changed
            }.value
            // The stream was stopped meanwhile (backgrounded, or the store re-configured for another hub): this update
            // belongs to a connection that is gone, and must not land on whatever the store holds now.
            if Task.isCancelled { return }
            guard let outcome = merged, let current = cells[id] else { return }
            lastHeard = Date()          // a usable update is the hub being heard, changed or not (review B4)
            if current === cell && current.version == version {
                if let m = outcome { setOne(m, knownDifferent: true) }
                return
            }
        }
        // The printer kept changing under three merges in a row (a burst of polls). Rather than drop the update, fold
        // it in here once, onto the value as it is now.
        if let cell = cells[id], let m = try? merge(payload, cell.value) { setOne(m) }
    }

    static func describe(_ error: Error) -> String {
        (error as? HubError)?.message ?? error.localizedDescription
    }
}

/// What the Printers screen says while it has no printers to show. THREE states, not two: it used to go from a bare spinner
/// straight to a failure card the moment one attempt did not land, announcing "Can't reach the hub" while the app was still
/// working.
///
///  * `.connecting` - still trying. Not an error: no alarming icon, no Try again (nothing to retry; it is retrying).
///  * `.failed`     - settled. Either the failure is CONFIRMED, or the app has been trying for `displayDelay`.
///  * `.none`       - not this type's business (printers are showing, or "No printers yet").
///
/// SETTLING IS ONE-WAY. `failureMayBeShown` latches in `HubStore` and the poll never re-arms it, so connecting ->
/// failed cannot go back to connecting on the next poll or a route change. A success clears both.
enum ConnectionDisplay: Equatable {
    case connecting
    case failed(String)

    /// - Parameter confirmed: a failure the app has positively established, which beats the clock. See
    ///   `isConfirmed`. A request still in flight, a timeout, or a silence is NOT confirmed.
    static func resolve(phase: HubStore.Phase, hasPrinters: Bool, failureMayBeShown: Bool, confirmed: Bool) -> ConnectionDisplay? {
        if hasPrinters { return nil }
        switch phase {
        case .idle, .loading: return .connecting
        case .ready: return nil
        case .failed(let message): return (confirmed || failureMayBeShown) ? .failed(message) : .connecting
        }
    }

    /// A confirmed failure is one where waiting cannot change the answer:
    ///  * the hub ANSWERED and refused us (`unauthorized`) or there is nothing to connect to (`notConfigured`);
    ///  * a problem MEASURED on this phone (Local Network off, an address iOS will not open, a damaged pairing) AND no
    ///    relay pairing to fall back on. With a relay paired, the same facts are NOT confirmed: the relay may still
    ///    answer, and "looking for your Mac on your Wi-Fi instead" is exactly what the app is doing.
    /// A transport error (timeout, no answer, relay silent) is a silence, not an answer, so it is never confirmed.
    static func isConfirmed(error: Error?, relayPaired: Bool, measuredProblem: Bool) -> Bool {
        if let e = error as? HubError {
            switch e {
            case .unauthorized, .notConfigured: return true
            default: break
            }
        }
        return measuredProblem && !relayPaired
    }
}
