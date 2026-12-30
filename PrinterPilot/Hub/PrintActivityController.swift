import ActivityKit
import Foundation
import SwiftUI
import WidgetKit

/// DRIVES EVERY GLANCEABLE SURFACE FROM ONE PLACE: the lock-screen and Dynamic Island Live
/// Activities, and the shared board the home-screen widget reads.
///
/// WHICH LIVE ACTIVITY SHAPE, AND WHY. `PrintActivityShape.current` is `.perPrint` — the argument
/// is written out where the constant is declared. Both shapes carry the same `[PrintSnapshot]`
/// payload, so changing it is that constant and nothing else.
///
/// UPDATES DO NOT NEED THE APP OPEN. `pushType` is `.token`, and the token iOS hands back is posted
/// to the hub (`POST /v1/live-activity-token`), which pushes updates to it from
/// `hub/printerpilot_hub/print_notices.py`. That route did not exist when this was first written —
/// the hub could not send anything at all — and the earlier version of this comment said so.
///
/// TWO THINGS STILL HOLD, AND THEY ARE WHY THE DISPLAY IS SHAPED AS IT IS:
///
/// * **The ETA stays right with no updates at all.** It is an absolute time of day, not a
///   countdown the app has to tick. "done 21:40" is as true an hour after the last update as it
///   was at the time. So a card that misses a push is late, never wrong.
/// * **Progress can still go stale, and iOS is TOLD so.** Every update carries a `staleDate`; past
///   it the system dims the card and it says when the app last heard. A push can be dropped, the
///   hub can be asleep, and the customer may never have set up an Apple key — in which case the
///   hub says plainly that notifications are not set up and this falls back to exactly what it did
///   before: updating whenever the app is foregrounded or the hub stream delivers.
///
/// A HUB TOO OLD FOR THE ROUTE answers `notFound`, which is treated the same way: the activity
/// still runs and still updates in the foreground. Nothing is claimed that is not there.
@MainActor
final class PrintActivityController: ObservableObject {
    /// How long an update is good for before iOS should treat the card as out of date. The same
    /// fifteen minutes as `PrintBoard.staleAfter`, so the lock screen and the home screen cannot
    /// disagree about whether the figures are fresh.
    /// `nonisolated` because it is a constant, not state: a test (and anything else off the main
    /// actor) has to be able to assert that the lock screen and the home screen share one window.
    nonisolated static var staleAfter: TimeInterval { PrintBoard.staleAfter }
    /// How long the finished / failed card stays on the lock screen before iOS clears it.
    static let terminalLinger: TimeInterval = 30 * 60

    /// Per-print activities, keyed by printer id. For the fleet shape there is one entry, keyed
    /// by `fleetKey`.
    private var activities: [String: Activity<PrintActivityAttributes>] = [:]
    private var lastContent: [String: PrintActivityAttributes.ContentState] = [:]
    /// THE SAME STRING THE HUB RESERVES, not a local convenience. A fleet activity's push token is
    /// filed under this id by `POST /v1/live-activity-token`, which refuses any id that is not a
    /// printer it knows — so inventing one here would 404 the handover and leave the tile with no
    /// push route, which is exactly the state in which it stops updating with the app closed.
    static let fleetKey = PrintActivityShape.fleetActivityId

    private let shape: PrintActivityShape
    /// Injected so a test can drive the whole sync without an App Group or a real widget centre.
    private let writeBoard: (PrintBoard) -> Bool
    private let reloadWidgets: () -> Void
    /// Where an activity's push token is sent. Set by `AppModel` once there is a hub; nil means
    /// there is nobody to tell, which is not an error. Returns true once the hub has it (or is too old for the
    /// route); false keeps it to be offered again on the next sync. See `unsentTokens`.
    var handOverToken: ((_ printerId: String, _ token: String, _ activityId: String) async -> Bool)?
    /// THE HUB'S BROADCAST CHANNEL for a card this app starts. nil (no hub, an old hub, or Broadcast not switched on)
    /// starts the card with a token, as before. A card on the channel is updated by the hub with the app closed
    /// whether or not anything below ever reaches the hub.
    var channelForNewCard: (() async -> String?)?
    /// Tells the hub a card is listening on its channel. Returns true once the hub has ANSWERED (whatever it said);
    /// false (no hub, network) keeps the report to be offered again on the next sync.
    var reportChannelCard: ((_ channelId: String, _ startedAt: Date?) async -> Bool)?
    /// Where the PUSH-TO-START token goes (`POST /v1/live-activity-start-token`). Returns true once the hub has it; false
    /// (no hub yet, network) keeps it to be offered again on the next sync.
    var handOverStartToken: ((_ token: String) async -> Bool)?
    /// The latest push-to-start token iOS has issued, and the one the hub last accepted.
    private var startToken: String?
    private var sentStartToken: String?
    private var startTokenWatcher: Task<Void, Never>?
    /// Watches for cards iOS starts on the HUB's behalf (push-to-start), so they are adopted, not duplicated.
    private var arrivals: Task<Void, Never>?
    /// Watches `pushTokenUpdates` for each live activity. iOS can REISSUE a token mid-activity, so
    /// this is a stream to follow and not a value to read once.
    private var tokenWatchers: [String: Task<Void, Never>] = [:]
    /// The last token handed over per printer, so a reissue that is identical is not re-posted.
    private var sentTokens: [String: String] = [:]
    /// TOKENS THE HUB HAS NOT YET ACCEPTED, offered again on every sync. Until this a token was marked sent BEFORE
    /// the post and every failure was swallowed, so one failed hand-over -- the app woken in the background before
    /// it had a route to the hub, a relay blip -- left that card unreachable by the hub for its whole life, and
    /// nothing ever tried again.
    private var unsentTokens: [String: (printerId: String, token: String, activityId: String)] = [:]
    /// Channel cards the hub has not been told about yet, offered on every sync until it answers.
    private var unreportedChannelCards: [String: (channel: String, startedAt: Date?)] = [:]
    /// The keys a card is being requested for right now. Asking the hub for a channel is an `await`, and a second
    /// sync arriving meanwhile must not request a second card for the same key.
    private var starting: Set<String> = []
    /// HOW LONG EACH PRINT HAS BEEN OUT OF SIGHT. The reason this controller no longer concludes
    /// "the printer stopped answering" the first time it cannot see a print — see `PrintWatch`.
    private var watch = PrintWatch()
    /// The printers the last sync was handed, so the wake-up below has something to decide about.
    private var lastPrinters: [Printer] = []
    /// THE ONE CLOCK-DRIVEN THING IN HERE, and it is what makes the tolerance a tolerance rather
    /// than a card that is held for ever. See `wakeUpWhenAHeldCardIsDue`.
    private var dueCheck: Task<Void, Never>?

    var enabled: Bool { ActivityAuthorizationInfo().areActivitiesEnabled }

    init(shape: PrintActivityShape = .current,
         writeBoard: @escaping (PrintBoard) -> Bool = { PrintBoardStore.write($0) },
         reloadWidgets: @escaping () -> Void = { WidgetCenter.shared.reloadAllTimelines() }) {
        self.shape = shape
        self.writeBoard = writeBoard
        self.reloadWidgets = reloadWidgets
        // Reattach to anything still running from a previous launch, otherwise a relaunch would
        // start a SECOND activity for a print that already has one.
        //
        // ONLY WHAT IS STILL LIVE, and that word is load-bearing. `Activity.activities` also lists cards that
        // have ENDED and are lingering on the lock screen for `terminalLinger`. Adopting one of those as this
        // printer's card means every later `startOrUpdate` tries to UPDATE a dead activity instead of
        // requesting a live one, so the printer silently never gets a card again — and the lock screen keeps
        // the ended card's filename and percentage for half an hour, which is the stale
        // `Blocky_Paddle_FUSED_comp0.2.gcode` the user read. `.stale` is NOT excluded: a stale activity is
        // live and updatable, and updating it is exactly how it stops being stale.
        for a in Activity<PrintActivityAttributes>.activities
        where a.activityState == .active || a.activityState == .stale {
            let key = a.attributes.shape == .fleet ? Self.fleetKey : a.attributes.printerId
            activities[key] = a
            lastContent[key] = a.content.state
            if let channel = a.content.state.channelId {
                sentChannelReport[key] = channel
                unreportedChannelCards[key] = (channel, nil)
            }
            // A relaunch inherits the activity but not its token stream, and the hub may have been
            // restarted too, so the token is followed and re-posted rather than assumed known.
            watchToken(for: a, key: key)
        }
        watchPushToStart()
    }

    // MARK: The hub starting the card (push-to-start)

    /// Until this a new print got a lock-screen card only when the app was opened. The deployment target is iOS 26, so
    /// `pushToStartTokenUpdates` (17.2+) and `activityUpdates` need no availability guard.
    ///
    /// TWO STREAMS. `pushToStartTokenUpdates` gives the token the hub starts cards with (it belongs to the install, and
    /// iOS may reissue it); `activityUpdates` reports every card iOS starts for this app, including the hub's, which is
    /// how a hub-started card is adopted and its own update token reaches the hub through `watchToken`, exactly as for
    /// a card the app started. iOS wakes the app in the background for that, which is the step only a device can prove.
    private func watchPushToStart() {
        startTokenWatcher?.cancel()
        startTokenWatcher = Task { [weak self] in
            for await data in Activity<PrintActivityAttributes>.pushToStartTokenUpdates {
                let hex = data.map { String(format: "%02x", $0) }.joined()
                guard let self, !hex.isEmpty else { continue }
                self.startToken = hex
                await self.offerStartToken()
            }
        }
        arrivals?.cancel()
        arrivals = Task { [weak self] in
            for await activity in Activity<PrintActivityAttributes>.activityUpdates {
                guard let self else { return }
                await self.arrived(activity)
            }
        }
    }

    /// Hands the push-to-start token to the hub if it does not have this one yet. Also run on every sync, so a token
    /// that arrived before there was a hub to give it to is not lost.
    private func offerStartToken() async {
        guard let token = startToken, token != sentStartToken, let hand = handOverStartToken else { return }
        if await hand(token) { sentStartToken = token }
    }

    /// Offers the hub every card token and channel card it has not accepted yet. Run on every sync and whenever a
    /// new one arrives, so a hand-over that failed once is not lost.
    private func offerUnsent() async {
        if let hand = handOverToken {
            for (key, t) in unsentTokens {
                guard await hand(t.printerId, t.token, t.activityId) else { continue }
                sentTokens[key] = t.token
                if unsentTokens[key]?.token == t.token { unsentTokens[key] = nil }
            }
        }
        if let report = reportChannelCard {
            for (key, c) in unreportedChannelCards {
                guard await report(c.channel, c.startedAt) else { continue }
                if unreportedChannelCards[key]?.channel == c.channel { unreportedChannelCards[key] = nil }
            }
        }
    }

    /// A card ActivityKit reports as started. See `PrintActivitySweep.arrival` for the rule.
    private func arrived(_ activity: Activity<PrintActivityAttributes>) async {
        guard activity.activityState == .active || activity.activityState == .stale else { return }
        let key = activity.attributes.shape == .fleet ? Self.fleetKey : activity.attributes.printerId
        let tracked = activities[key]
        switch PrintActivitySweep.arrival(id: activity.id, shape: activity.attributes.shape, current: shape,
                                          trackedId: tracked?.id,
                                          trackedIsLive: tracked.map { $0.activityState == .active
                                                                       || $0.activityState == .stale } ?? false) {
        case .ignore: return
        case .endDuplicate: await activity.end(nil, dismissalPolicy: .immediate)
        case .adopt:
            adopt(activity, key: key)
            await offerUnsent()
        }
    }

    private func adopt(_ activity: Activity<PrintActivityAttributes>, key: String) {
        activities[key] = activity
        lastContent[key] = activity.content.state
        // A card the hub started on its channel says which one; telling the hub it is here is how the hub knows the
        // start landed (and so does not restart it).
        if let channel = activity.content.state.channelId, sentChannelReport[key] != channel {
            sentChannelReport[key] = channel
            unreportedChannelCards[key] = (channel, nil)
        }
        watchToken(for: activity, key: key)
    }
    /// The channel last queued for reporting per key, so re-adopting the same card does not report it again.
    private var sentChannelReport: [String: String] = [:]

    /// The one entry point: hand it every printer the app knows about.
    func sync(printers: [Printer], now: Date = Date()) async {
        publishBoard(printers: printers, now: now)
        await offerStartToken()
        await offerUnsent()
        guard enabled else { return }
        lastPrinters = printers
        await endActivitiesOfTheWrongShape()
        switch shape {
        case .perPrint: await syncPerPrint(printers: printers, now: now)
        case .fleet: await syncFleet(printers: printers, now: now)
        }
        wakeUpWhenAHeldCardIsDue(now: now)
    }

    /// WHY A SYNC HAS TO BE ABLE TO ASK FOR ANOTHER ONE.
    ///
    /// This is the only thing in the controller driven by a clock, and without it the tolerance in
    /// `PrintWatch` could never fire on the path that matters most. `sync` runs when
    /// `HubStore.printers` CHANGES and at no other time (`AppModel.wireAlerts`,
    /// `.removeDuplicates()`). `HubStore.configure` empties that list when the app re-chooses its
    /// route to the hub, and `HubStore.refresh` leaves an empty list alone when it fails — so a hub
    /// that goes away and STAYS away publishes once, the hold begins, and nothing reads the clock
    /// again. The card would be held for ever, which is a worse bug than the false alarm it replaced.
    ///
    /// One wake-up for the earliest clock, re-armed on every sync, and cancelled the moment nothing
    /// is being held. The second pass is run with `lastPrinters` because there is nothing newer: if
    /// the printers HAD changed, a real sync would have happened instead. That is safe to re-run —
    /// `startOrUpdate` drops an update identical to the last one, so a repeat of unchanged figures
    /// writes nothing.
    private func wakeUpWhenAHeldCardIsDue(now: Date) {
        dueCheck?.cancel()
        dueCheck = nil
        // NOTHING ON SCREEN MEANS NOTHING TO WAKE FOR, and a clock with no card behind it would
        // otherwise be woken for ever.
        guard !activities.isEmpty else { watch.forgetAll(); return }
        // ONLY FOR AN INSTANT STILL IN THE FUTURE. `nextDue` already refuses to offer an expired
        // clock — waking for one would decide what this pass just decided and re-arm a second later,
        // for ever — and the comparison is repeated here because this is the line that would spin.
        guard let due = watch.nextDue(now: now), due > now else { return }
        let wait = due.timeIntervalSince(now) + 1
        dueCheck = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
            guard !Task.isCancelled, let self else { return }
            await self.sync(printers: self.lastPrinters)
        }
    }

    /// ENDS ANY ACTIVITY LEFT OVER FROM THE OTHER SHAPE, which is what makes changing the shape safe
    /// on a phone that is already running prints.
    ///
    /// `init` reattaches to every activity still live from a previous launch, by design, so a relaunch does
    /// not start a second one for a print that already has one. But the shape moved from `.perPrint` to
    /// `.fleet` and on the first launch of the new build the user's three per-print activities would all be
    /// reattached and then NEVER UPDATED AGAIN — `syncFleet` only ever touches the fleet key. Three frozen
    /// cards would sit on his lock screen beside the new one, showing whatever percentage they held at
    /// upgrade, until iOS cleared them hours later. Four cards for three prints, three of them wrong.
    ///
    /// This is NOT dead code for a one-off migration: the shape is a constant that can move either
    /// way, and reattachment means a stale activity always outlives the decision that made it.
    private func endActivitiesOfTheWrongShape() async {
        // ASKED OF ACTIVITYKIT, NOT OF THE TRACKED DICTIONARY. `init` only adopts the cards that are
        // still live, so a card of the old shape that has already ended and is lingering is not in
        // `activities` at all — and it is still on his lock screen.
        await endLive(ids: PrintActivitySweep.wrongShapeIds(live: liveActivities(), shape: shape))
    }

    /// Every lock-screen card ActivityKit is still showing, keyed the way this controller keys them.
    private func liveActivities() -> [PrintActivitySweep.Live] {
        Activity<PrintActivityAttributes>.activities
            .filter { $0.activityState != .dismissed }
            .map { PrintActivitySweep.Live(id: $0.id,
                                           key: $0.attributes.shape == .fleet ? Self.fleetKey
                                                                              : $0.attributes.printerId,
                                           shape: $0.attributes.shape) }
    }

    /// Ends the named cards for good and forgets everything about them.
    ///
    /// BY ACTIVITYKIT'S OWN ID, not by key: while a card is being replaced two activities share a
    /// key, and "end the one under this key" would be ambiguous at exactly that moment.
    ///
    /// Immediately rather than left to linger: a card reached by this route either shows a shape the
    /// app no longer makes, or has already ended and been superseded by a current one. Neither
    /// carries an outcome worth reading, and two PrinterPilot stacks on one lock screen is the thing
    /// being fixed.
    private func endLive(ids: [String]) async {
        guard !ids.isEmpty else { return }
        let wanted = Set(ids)
        for a in Activity<PrintActivityAttributes>.activities where wanted.contains(a.id) {
            await a.end(nil, dismissalPolicy: .immediate)
            let key = a.attributes.shape == .fleet ? Self.fleetKey : a.attributes.printerId
            // Only if it is still the card we are tracking under that key. A superseded card's
            // replacement has already been filed here, and clearing that would lose the live one.
            guard activities[key]?.id == a.id else { continue }
            activities[key] = nil
            lastContent[key] = nil
            tokenWatchers[key]?.cancel()
            tokenWatchers[key] = nil
            sentTokens[key] = nil
            forgetHandOvers(key: key)
        }
    }

    /// Nothing more is owed to the hub about a card that is gone.
    private func forgetHandOvers(key: String) {
        unsentTokens[key] = nil
        unreportedChannelCards[key] = nil
        sentChannelReport[key] = nil
    }

    /// Ends everything and wipes the board. Called when the customer signs out or deletes their
    /// account, so a stranger's lock and home screens are not still showing the last owner's work.
    func endAll() async {
        for (_, a) in activities { await a.end(nil, dismissalPolicy: .immediate) }
        dueCheck?.cancel()
        dueCheck = nil
        lastPrinters = []
        watch.forgetAll()
        activities.removeAll()
        lastContent.removeAll()
        for t in tokenWatchers.values { t.cancel() }
        tokenWatchers.removeAll()
        sentTokens.removeAll()
        unsentTokens.removeAll()
        unreportedChannelCards.removeAll()
        sentChannelReport.removeAll()
        // Signed out: the next hub this phone is paired with must be given the push-to-start token afresh.
        sentStartToken = nil
        lastBoard = nil
        PrintBoardStore.clear()
        reloadWidgets()
    }

    // MARK: The shared board

    /// Written on every sync; the widgets are only woken when something actually changed, because
    /// `reloadAllTimelines` on each 30-second poll would spend the whole refresh budget saying
    /// nothing. `PrintBoardStore.write` does that comparison and ignores `updatedAt` while doing it.
    ///
    /// ONLY WHEN IT CHANGED (review A7). `PrintBoardStore.write` reads the file back and decodes it to make that
    /// comparison, and this runs on the main thread on every printer update, several times a second during a print. The
    /// board last handed over is remembered here (minus `updatedAt`, which the store ignores too), so an unchanged board
    /// costs one comparison in memory and no disk at all. `endAll` forgets it, because it deletes the file.
    private func publishBoard(printers: [Printer], now: Date) {
        let board = PrintBoard(prints: PrintActivityPlanner.orderedSnapshots(for: printers, now: now),
                               updatedAt: now,
                               printerCount: printers.count)
        var comparable = board
        comparable.updatedAt = .distantPast
        if comparable == lastBoard { return }
        if writeBoard(board) { reloadWidgets() }
        lastBoard = comparable
    }
    /// The last board handed to `writeBoard`, with `updatedAt` blanked. nil = nothing handed over this run.
    private var lastBoard: PrintBoard?

    // MARK: One activity per print

    private func syncPerPrint(printers: [Printer], now: Date) async {
        let byId = Dictionary(uniqueKeysWithValues: printers.map { ($0.id, $0) })
        for printer in printers {
            if let snapshot = PrintActivityPlanner.snapshot(for: printer, now: now) {
                _ = watch.decide(key: printer.id, sight: .running, now: now)
                await startOrUpdate(key: printer.id,
                                    attributes: PrintActivityPlanner.attributes(for: printer),
                                    content: PrintActivityPlanner.content(for: snapshot, now: now,
                                                                          printerCount: printers.count),
                                    now: now)
            } else if activities[printer.id] != nil {
                // The print is over, OR we simply cannot see it. `PrintWatch` is what tells those
                // two apart: a printer that reported an outcome ends the card now, a printer we
                // cannot see holds it until the gap outlasts `PrintWatch.lostTrackGrace`.
                await act(on: watch.decide(key: printer.id, sight: PrintWatch.sight(of: printer), now: now),
                          key: printer.id, printers: printers, now: now)
            }
        }
        // A printer removed or unpaired while we were watching it — or a printer list the app has
        // not been able to fill. Held on the same tolerance: `HubStore.configure` empties the list
        // whenever the app re-chooses its route to the hub, which is precisely what a hub restart
        // makes it do.
        for key in Array(activities.keys) where byId[key] == nil {
            await act(on: watch.decide(key: key, sight: PrintWatch.sight(of: nil), now: now),
                      key: key, printers: printers, now: now)
        }
    }

    private func act(on decision: PrintWatchDecision, key: String, printers: [Printer], now: Date) async {
        switch decision {
        case .keep: return
        case .end(let outcome):
            await end(key: key, outcome: outcome, now: now, printers: printers)
            // The card is gone, so the sticky expiry that produced this verdict has nothing left to
            // be about. (A fleet card's clocks are keyed on PRINTERS, not on `fleetKey`, so this is
            // the per-print path; the fleet's are dropped by `wakeUpWhenAHeldCardIsDue` once no card
            // remains, and by `decideFleet`'s own prune.)
            watch.forget(key: key)
        }
    }

    // MARK: One activity for the fleet

    private func syncFleet(printers: [Printer], now: Date) async {
        if let content = PrintActivityPlanner.fleetContent(for: printers, now: now) {
            // Every print with a row has been SEEN, so any gap clock it was carrying is cleared. A
            // hub that went away and came back must not leave a five-second gap on the books for the
            // next time the tile empties.
            for p in content.prints { _ = watch.decide(key: p.printerId, sight: .running, now: now) }
            await startOrUpdate(key: Self.fleetKey, attributes: PrintActivityPlanner.fleetAttributes,
                                content: content, now: now)
        } else if activities[Self.fleetKey] != nil {
            // Nothing is running any more, so the tile ends — with the OUTCOME THE PRINTERS ACTUALLY
            // REPORTED, not a cheerful default.
            //
            // THIS LINE SAID `.finished` UNCONDITIONALLY until then, and it mattered the moment `.fleet` became
            // the shipping shape: a print that failed, or a printer that went offline mid-print, ended the
            // lock-screen card on "Finished — take the plate off when you are ready." A card that says a failed
            // print finished is worse than no card, and it is the last thing it says before it goes.
            //
            // AND IT NO LONGER ENDS ON THE FIRST SYNC THAT CANNOT SEE THE PRINTS. `decideFleet` is the judgement:
            // the tile is held while any print it was showing is still running or merely out of sight, and only
            // ends when every one of them has an answer. That is what stops a five-second hub restart ending the
            // user's tile on "Lost track".
            await act(on: watch.decideFleet(watched: (lastContent[Self.fleetKey]?.prints ?? []).map(\.printerId),
                                            printers: printers, now: now),
                      key: Self.fleetKey, printers: printers, now: now)
        }
    }

    // MARK: Plumbing

    private func startOrUpdate(key: String, attributes: PrintActivityAttributes,
                               content incoming: PrintActivityAttributes.ContentState, now: Date) async {
        // A CARD ON THE HUB'S CHANNEL KEEPS SAYING SO. The planner builds content with no channel; without this a
        // local update would erase it, and a relaunch could no longer tell the hub which channel its card is on.
        var content = incoming
        if content.channelId == nil { content.channelId = lastContent[key]?.channelId }
        let wrapped = ActivityContent(state: content, staleDate: now.addingTimeInterval(Self.staleAfter))
        // A TRACKED CARD THAT iOS HAS ENDED IS NOT A CARD. iOS ends every Live Activity after eight hours,
        // and an update to an ended one is silently ignored. Tracking it anyway froze the user's lock screen:
        // iOS ended the card at 04:00 showing the H3C "Paused 42%", the printer resumed at 06:39, and opening
        // the app at 06:53 "updated" the dead card instead of making a new one. So it is forgotten here and a
        // fresh card is requested below; the dead one is then swept as superseded, because it is no longer
        // tracked.
        if let existing = activities[key],
           existing.activityState != .active && existing.activityState != .stale {
            forgetEnded(key: key)
        }
        if let existing = activities[key] {
            // Skip an update that says nothing new. `updatedAt` is excluded from the comparison or
            // every poll would be a change and the activity would be rewritten every 30 seconds.
            if var previous = lastContent[key] {
                previous.updatedAt = content.updatedAt
                if previous == content { return }
            }
            await existing.update(wrapped)
            lastContent[key] = content
            return
        }
        // ONE SURFACE. A NEW card supersedes any card ActivityKit is still showing under the SAME key that this
        // controller has stopped tracking — which is exactly the terminal one it ended and left to linger for
        // `terminalLinger`. Without this the user gets two PrinterPilot stacks on one lock screen, the old one
        // frozen on a print that is over: a cancelled file name under a progress bar, beside a current card
        // about a different print.
        //
        // ONLY AT CREATION, deliberately. A lingering "Finished — take the plate off when you are
        // ready" card is the most useful thing the lock screen can say while nothing is running, and
        // sweeping on every sync would delete it thirty seconds after it appeared. It goes when, and
        // only when, there is something current to put in its place.
        //
        // AND LISTED NOW, ENDED AFTER THE REPLACEMENT IS RUNNING. The old card is all he has until
        // the new one exists, and `Activity.request` throws when Live Activities are switched off.
        // A CARD THE HUB STARTED (push-to-start) that has not been adopted yet is taken over, not duplicated:
        // requesting here would put a second card beside it, and the sweep below would then END the hub's card.
        if let hubs = Activity<PrintActivityAttributes>.activities.first(where: {
            ($0.activityState == .active || $0.activityState == .stale)
                && ($0.attributes.shape == .fleet ? Self.fleetKey : $0.attributes.printerId) == key
                && $0.attributes.shape == shape }) {
            adopt(hubs, key: key)
            var adopted = content
            adopted.channelId = hubs.content.state.channelId
            await hubs.update(ActivityContent(state: adopted, staleDate: wrapped.staleDate))
            lastContent[key] = adopted
            await offerUnsent()
            return
        }
        guard !starting.contains(key) else { return }
        starting.insert(key)
        defer { starting.remove(key) }
        let superseded = PrintActivitySweep.supersededIds(live: liveActivities(),
                                                          tracked: Set(activities.keys),
                                                          replacing: key)
        // ON THE HUB'S CHANNEL WHEN IT HAS ONE: the hub then updates and retires this card itself, with the app closed,
        // and nothing has to come back from this phone for that to work. Otherwise a token, as before.
        let channel = await channelWithoutHoldingTheCard()
        // Asking took an `await`: a card for this key may have been adopted meanwhile (`arrived`).
        if activities[key] != nil { return }
        var fresh = content
        fresh.channelId = channel
        do {
            let activity = try Activity.request(attributes: attributes,
                                                content: ActivityContent(state: fresh, staleDate: wrapped.staleDate),
                                                pushType: channel.map { PushType.channel($0) } ?? PushType.token)
            activities[key] = activity
            lastContent[key] = fresh
            if let channel {
                sentChannelReport[key] = channel
                unreportedChannelCards[key] = (channel, now)
            } else {
                watchToken(for: activity, key: key)
            }
            await endLive(ids: superseded)
            await offerUnsent()
        } catch {
            // The usual causes are the customer having switched Live Activities off for this app
            // in iOS Settings, or iOS refusing another one while too many are up. Neither is worth
            // telling them about: the print is still on the printer's page and in the Jobs tab.
            // The superseded card is deliberately LEFT ALONE: it is out of date, and an out-of-date
            // card is better than an empty lock screen.
        }
    }

    /// HOW LONG A NEW CARD WAITS FOR THE HUB'S CHANNEL before it is started with a token instead. The request itself is
    /// NOT cut short (the hub client's own long timeout applies, and a late answer is harmless); only the card stops
    /// waiting, because a card a few seconds late on a slow relay is better than one held for minutes.
    static let channelWait: TimeInterval = 8

    private func channelWithoutHoldingTheCard() async -> String? {
        guard let fetch = channelForNewCard else { return nil }
        let once = AnswerOnce()
        return await withCheckedContinuation { (done: CheckedContinuation<String?, Never>) in
            Task { @MainActor in
                let channel = await fetch()
                if once.take() { done.resume(returning: channel) }
            }
            Task { @MainActor in
                try? await Task.sleep(nanoseconds: UInt64(Self.channelWait * 1_000_000_000))
                if once.take() { done.resume(returning: nil) }
            }
        }
    }

    /// Drops everything held about a card iOS has already ended, so the next update makes a new one.
    private func forgetEnded(key: String) {
        activities[key] = nil
        lastContent[key] = nil
        tokenWatchers[key]?.cancel()
        tokenWatchers[key] = nil
        sentTokens[key] = nil
        forgetHandOvers(key: key)
    }

    /// Follows one activity's push token for as long as it lives.
    ///
    /// NOT A ONE-OFF READ. `Activity.pushToken` is usually nil the instant after `request`, and iOS
    /// may issue a new token later in the same activity; reading once gives a token that is either
    /// absent or stale, and the tile then silently stops updating.
    private func watchToken(for activity: Activity<PrintActivityAttributes>, key: String) {
        tokenWatchers[key]?.cancel()
        tokenWatchers[key] = Task { [weak self] in
            for await data in activity.pushTokenUpdates {
                let hex = data.map { String(format: "%02x", $0) }.joined()
                guard let self, !hex.isEmpty else { continue }
                await self.handOver(printerId: activity.attributes.printerId.isEmpty
                                        ? key : activity.attributes.printerId,
                                    token: hex, key: key, activityId: activity.id)
            }
        }
    }

    /// `activityId` is ActivityKit's id for the card, so the hub can tell a REISSUED token for the same card (keep its
    /// age) from a new card (new clock).
    private func handOver(printerId: String, token: String, key: String, activityId: String) async {
        guard sentTokens[key] != token else { return }
        unsentTokens[key] = (printerId, token, activityId)
        await offerUnsent()
    }

    /// `printers` is the list this sync was handed, so the last thing the card ever says is built
    /// from what the printers report NOW rather than from the last figures this app wrote down. See
    /// `PrintActivityPlanner.ended(_:outcome:printer:)`.
    private func end(key: String, outcome: PrintActivityOutcome, now: Date,
                     printers: [Printer]) async {
        guard let activity = activities[key] else { return }
        defer {
            activities[key] = nil
            lastContent[key] = nil
            tokenWatchers[key]?.cancel()
            tokenWatchers[key] = nil
            sentTokens[key] = nil
            forgetHandOvers(key: key)
        }
        guard let last = lastContent[key], !last.prints.isEmpty else {
            await activity.end(nil, dismissalPolicy: .immediate)
            return
        }
        // The terminal card lingers rather than vanishing: "it finished" is the most useful thing
        // the lock screen can say and the customer is usually not holding the phone when it happens.
        let byId = Dictionary(printers.map { ($0.id, $0) }, uniquingKeysWith: { a, _ in a })
        let final = PrintActivityAttributes.ContentState(
            prints: last.prints.map { PrintActivityPlanner.ended($0, outcome: outcome,
                                                                 printer: byId[$0.printerId]) },
            updatedAt: now)
        await activity.end(ActivityContent(state: final, staleDate: nil),
                           dismissalPolicy: .after(now.addingTimeInterval(Self.terminalLinger)))
    }
}

/// The first of two racing answers wins; the other is dropped. Only ever touched on the main actor.
@MainActor
private final class AnswerOnce {
    private var taken = false
    func take() -> Bool {
        if taken { return false }
        taken = true
        return true
    }
}
