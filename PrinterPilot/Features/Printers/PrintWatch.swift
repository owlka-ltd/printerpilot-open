import Foundation

/// WHEN A LOCK-SCREEN CARD IS ALLOWED TO SAY A PRINT IS OVER.
///
/// WHAT THIS IS FOR. A lock screen card read that a print had failed. The printer had not stopped. The hub was
/// restarted at 20:32:30 to deploy and was serving again five seconds later; the SV08 printed continuously
/// and was at layer 45 of 109 before, during and after. The app said a printer had failed because the HUB
/// had been away for five seconds.
///
/// WHY IT COULD NOT HAVE SAID ANYTHING ELSE. While a driver is not connected the hub answers with
/// `blank_printer` — `state: "offline"`, no job (`hub/printerpilot_hub/manager.py:169-175`) — and it
/// does that from the moment it starts until each printer's driver is up. The recorder logged
/// `offline -> printing` for a printer that never stopped at 18:16:46, 19:10:30 and 19:32:33, once
/// per hub restart. On the app side `PrinterState.offline` makes `PrintActivityPlanner.snapshot`
/// return nil and `PrintActivityPlanner.outcome` return nil, so the controller's `?? .lostTrack`
/// was the only verdict available, on the FIRST sync, with no tolerance at all. It would fire on
/// every deploy, every Mac reboot and every network blip.
///
/// WHAT THE HUB ALREADY KNOWS AND THE APP THREW AWAY. The hub words that very alert *"The hub is
/// still trying to reach this printer."* — it distinguishes "we have not got through yet" from a
/// driver that failed. Only one word of that reaches the app, `offline`, which is why the tolerance
/// below has to be about time rather than about the text.
///
/// THE TOLERANCE IS NOT A LONGER TIMEOUT. A dead printer must still be reported, so the rule is not
/// "wait longer", it is "wait only for the cases where we cannot see":
///
/// * The printer told us how the print ended — finished, failed, cancelled. That is an OBSERVATION,
///   and it ends the card at once, with no grace at all.
/// * We cannot see the print — the printer reads offline, or it has gone from the list entirely.
///   That is an ABSENCE of information, not a failure, and it is held for `lostTrackGrace` before
///   the app is allowed to claim the printer stopped answering.
enum PrintWatchSight: Equatable {
    /// Printing or paused, with a job. Nothing to decide.
    case running
    /// The print is over and the printer is answering. The outcome is the printer's own word for it
    /// where it gave one, and `.lostTrack` where it went quiet about a print it was doing — which is
    /// exactly what the controller did before this type existed.
    case over(PrintActivityOutcome)
    /// We cannot see the print. Not the printer's fault, and not yet news.
    case unobservable
}

/// What to do with the card.
enum PrintWatchDecision: Equatable {
    /// Leave it exactly as it is. iOS dims it on its own once `staleDate` passes
    /// (`PrintActivityController.staleAfter`, fifteen minutes) and the card then says when the app
    /// last heard, so holding is never silent.
    case keep
    case end(PrintActivityOutcome)
}

/// Remembers how long each watched print has been out of sight. A plain value type with no
/// ActivityKit in it, so every rule here is a unit test rather than something only a phone can
/// check.
struct PrintWatch: Equatable {
    /// HOW LONG A PRINT MAY BE OUT OF SIGHT BEFORE THE APP SAYS THE PRINTER STOPPED ANSWERING.
    ///
    /// THREE MINUTES, AND THESE ARE THE MEASUREMENTS. The gap being tolerated is a hub that is away and
    /// comes back: measured at five seconds for a deploy, and the recorder's three `offline -> printing`
    /// transitions each had the printer back inside one poll of the hub being up. Three minutes is
    /// thirty-six times the measured gap, which covers a Mac rebooting and its LaunchAgent bringing the
    /// hub up, and it is comfortably inside the fifteen minutes after which iOS dims the card by itself —
    /// so a held card is never frozen past the point the system marks it out of date.
    ///
    /// AND IT STILL FIRES, which takes a wake-up as well as a number — see `nextDue`. A printer that
    /// has genuinely stopped is three minutes from being reported, not never. Raising this towards
    /// `staleAfter` would be the failure the tolerance is meant to avoid in the other direction.
    ///
    /// WHAT THIS CARD IS AND IS NOT. It is only ever minted by the APP: a hub push carries one of
    /// the three outcomes the printer reported and can never say `.lostTrack`. So the hold costs
    /// three minutes of a card that was going to stay on screen for thirty anyway, and the customer
    /// has lost nothing he would otherwise have had — which is the honest reason the number can be
    /// generous. Separately and worth knowing: `print_notices.notify_alert` has NO production caller
    /// (only `hub/tests/test_print_notices.py`), so a driver's `offline` alert is never pushed to the
    /// phone at all. That is a gap in the hub, not something this constant can fix.
    static let lostTrackGrace: TimeInterval = 180

    /// When each key was FIRST out of sight. Cleared the moment it is seen again, so a gap followed
    /// by a recovery leaves nothing behind and the next gap starts its own clock.
    private var outOfSightSince: [String: Date] = [:]

    init() {}

    /// WHAT WE CAN SEE OF ONE PRINT. `nil` means the printer is not in the list the app was handed
    /// at all — removed, unpaired, or a list the app has not been able to fill yet.
    ///
    /// `isOffline` is `!online || state == .offline`, which is exactly the shape the hub serves
    /// while a driver is still connecting, so a hub that is coming back up lands on `.unobservable`.
    ///
    /// Idle, done and unknown are deliberately NOT `.unobservable`: the hub can see those printers and is
    /// telling us about them. They keep today's behaviour, which is the controller's `?? .lostTrack`,
    /// because nothing the user reported came from that path and widening the hold to cover it would be a
    /// change with no evidence behind it.
    static func sight(of printer: Printer?) -> PrintWatchSight {
        guard let printer else { return .unobservable }
        if printer.isOffline { return .unobservable }
        if printer.state.isActiveJob, printer.job != nil { return .running }
        return .over(PrintActivityPlanner.outcome(for: printer) ?? .lostTrack)
    }

    /// One print's card. `key` is whatever the caller files the card under — a printer id for a
    /// per-print card.
    mutating func decide(key: String, sight: PrintWatchSight, now: Date) -> PrintWatchDecision {
        switch sight {
        case .running:
            outOfSightSince[key] = nil
            return .keep
        case .over(let outcome):
            outOfSightSince[key] = nil
            return .end(outcome)
        case .unobservable:
            // THE CLOCK IS KEPT WHEN IT EXPIRES, AND THAT IS THE FIX FOR A LIVELOCK. It used to be
            // cleared here, and a fleet card is only ended when EVERY print it shows has an answer
            // — so an expiry that arrived while another print was still being held was thrown away,
            // and the next pass started that print's 180 seconds again from scratch. Two prints lost
            // a minute apart could take it in turns for ever: A expires while B is held, B expires
            // while A's new clock is held, and the card is never ended at all. Silence, which is the
            // failure this whole type exists to remove.
            //
            // Kept, the verdict is STICKY: a print that has been out of sight too long answers
            // `.end` on this pass and on every pass after it, until it is seen again (the `.running`
            // branch clears it) or the card ends. It cannot cause a hot loop either, because
            // `nextDue` only ever offers an instant still in the future.
            let since = outOfSightSince[key] ?? now
            outOfSightSince[key] = since
            guard now.timeIntervalSince(since) >= Self.lostTrackGrace else { return .keep }
            return .end(.lostTrack)
        }
    }

    /// THE FLEET CARD, which is about several prints at once and so cannot be ended on one of them.
    ///
    /// `watched` is the printer ids the card is currently showing. The card is held while ANY of
    /// them is still running or still merely out of sight; it ends only when every one of them has
    /// an answer. The worst outcome wins when several ended together — "one of them failed" is the
    /// fact worth carrying, and each row carries its own state anyway.
    ///
    /// An empty `watched` set ends on `.finished`: there is nothing left to be wrong about, and that
    /// is the behaviour that was there before.
    mutating func decideFleet(watched: [String], printers: [Printer], now: Date) -> PrintWatchDecision {
        guard !watched.isEmpty else { return .end(.finished) }
        let byId = Dictionary(printers.map { ($0.id, $0) }, uniquingKeysWith: { a, _ in a })
        var outcomes: [PrintActivityOutcome] = []
        var hold = false
        for id in watched {
            switch decide(key: id, sight: Self.sight(of: byId[id]), now: now) {
            case .keep: hold = true
            case .end(let outcome): outcomes.append(outcome)
            }
        }
        // A clock for a print this tile no longer shows is a clock nothing will ever read, so it
        // goes. Belt as well as braces for the hot-loop above: `nextDue` would otherwise keep
        // answering with an instant for a print that has left the card.
        outOfSightSince = outOfSightSince.filter { Set(watched).contains($0.key) }
        if hold { return .keep }
        for worst: PrintActivityOutcome in [.failed, .lostTrack, .cancelled] where outcomes.contains(worst) {
            return .end(worst)
        }
        return .end(.finished)
    }

    /// WHEN THE NEXT HELD CARD IS DUE AN ANSWER, or nil when nothing is being held.
    ///
    /// WITHOUT THIS THE GRACE COULD NEVER FIRE ON THE WORST PATH, and holding for ever is a worse
    /// bug than the false alarm it replaced. `PrintActivityController.sync` is driven only by
    /// `HubStore.printers` CHANGING (`AppModel.wireAlerts`, `.removeDuplicates()`), and nothing is
    /// clock-driven. `HubStore.configure` empties that list when the app re-chooses its route to the
    /// hub, and `HubStore.refresh` leaves an empty list ALONE when it fails — so a hub that goes away
    /// and stays away produces exactly ONE sync, the clock starts, and nothing ever reads it again.
    ///
    /// (The printer-offline path happened to be safe by accident: the hub stamps its transient
    /// `offline` alert with `now_iso()` on every poll, so the printer is never equal to its previous
    /// self and the sync re-runs. Relying on that would be relying on an alert's timestamp churn.)
    ///
    /// So the caller schedules one wake-up for this instant. The answer is the EARLIEST clock, so
    /// one wake-up serves however many prints are being held.
    ///
    /// ONLY AN INSTANT STILL IN THE FUTURE, WHICH IS BOTH HALVES OF THE ANSWER.
    ///
    /// A clock that has ALREADY expired must not be offered: waking for it would decide exactly what
    /// the pass that just ran decided, and re-arm a second later, for ever — a hot loop on his
    /// battery. The expired verdict is sticky (see `decide`), so it is not lost by being left out
    /// here; it is simply not something to wake up FOR.
    ///
    /// And the earliest clock that has NOT yet expired must be offered, even when an expired one
    /// exists. That is the case the livelock in `decide` turned on: with A overdue and B due in
    /// another minute, the only instant worth waking for is B's, and answering with A's — or with
    /// "now" — would mean nothing ever woke to collect it.
    func nextDue(now: Date) -> Date? {
        outOfSightSince.values
            .map { $0.addingTimeInterval(Self.lostTrackGrace) }
            .filter { $0 > now }
            .min()
    }

    /// Forget one key's clock. Called once a card has actually been ended, so the sticky expiry
    /// above does not outlive the card it was about.
    mutating func forget(key: String) { outOfSightSince[key] = nil }

    /// Forget everything. Used when every card is torn down (sign-out, account delete), so a later
    /// gap is not measured from a clock that was started for the previous owner.
    mutating func forgetAll() { outOfSightSince.removeAll() }
}

/// WHICH STILL-LIVE LOCK-SCREEN CARDS ARE NO LONGER OURS TO SHOW.
///
/// The user's screenshot had TWO PrinterPilot groups on one lock screen: one holding the SV08's "Lost
/// track", and below it another listing all three printers with progress. There should be one.
///
/// HOW TWO HAPPEN. A card that has ENDED does not disappear — it lingers, deliberately, for
/// `PrintActivityController.terminalLinger` (thirty minutes), because "it finished" is the most useful thing
/// the lock screen can say and the customer is usually not holding the phone when it happens.
/// `PrintActivityController` stops TRACKING it the instant it ends it, so when a new print starts,
/// `Activity.request` makes a second card and ActivityKit is now running two. The ended one keeps whatever
/// it was frozen with: that is the "stale filename" the user saw as well, the U1's card still naming
/// `Blocky_Paddle_FUSED_comp0.2.gcode` — the print cancelled at 19:27:21Z — while the printer ran
/// `Blocky_Paddle_FUSED_v2.gcode`, started 19:28:13Z.
///
/// So a lingering card is fine until there is something current to say, and then it has to go.
/// `supersededKeys` is asked only at the moment a new card is about to be created, which is why a
/// legitimate "Finished — take the plate off" card survives a quiet fleet and is swept the moment
/// the next print begins.
enum PrintActivitySweep {
    /// One live card, as the controller sees it. `id` is ActivityKit's own identity for it, because
    /// two cards can share a `key` — the one being replaced and the one replacing it — and ending
    /// "the card under this key" would then be ambiguous at exactly the moment it matters.
    struct Live: Equatable {
        let id: String
        let key: String
        let shape: PrintActivityShape
    }

    /// Cards of a shape the app no longer makes. `PrintActivityShape.current` can move either way,
    /// and the app reattaches to everything still live at launch, so a card of the old shape always
    /// outlives the decision that made it.
    static func wrongShapeIds(live: [Live], shape: PrintActivityShape) -> [String] {
        live.filter { $0.shape != shape }.map(\.id)
    }

    /// Cards that a NEW card filed under `key` replaces: the same key, still live, and no longer
    /// tracked — which is exactly a card this controller has already ended and left to linger.
    ///
    /// NEVER A CARD THE APP STILL OWNS, so this can never end the card it is in the middle of
    /// updating. And never a card under a DIFFERENT key: with the per-print shape two cards for two
    /// printers is the whole point of the shape, so one printer starting a print must not clear
    /// another printer's "Finished — take the plate off" card. A list rather than one key because
    /// ActivityKit can hold more than one activity under the same key — two lingering fleet cards
    /// from two separate endings — and all of them are superseded by the new one.
    ///
    /// ASK BEFORE THE NEW CARD IS REQUESTED, END AFTER IT IS RUNNING. The old card is the only thing
    /// on his lock screen until the new one exists, and `Activity.request` can throw (Live Activities
    /// switched off, or iOS refusing another). Ending first and failing second would leave him with
    /// nothing, so the ids are taken first and ended once there is a replacement.
    static func supersededIds(live: [Live], tracked: Set<String>, replacing key: String) -> [String] {
        live.filter { $0.key == key && !tracked.contains($0.key) }.map(\.id)
    }

    /// WHAT TO DO WITH A LIVE CARD THE APP DID NOT ASK FOR. Since push-to-start the HUB can start the card with the app
    /// closed, so a running card can appear that this controller is not tracking.
    ///
    /// * Not this app's shape: `ignore` (the wrong-shape sweep owns it).
    /// * The card already tracked under its key: `ignore`.
    /// * Another LIVE card is already tracked under that key: `endDuplicate`. ONE CARD: the app and the hub both
    ///   started one at the same moment, and the tracked one is the one whose token the hub is being given.
    /// * Nothing live tracked under that key: `adopt`, so the app updates the hub's card and posts its token instead of
    ///   requesting a second card beside it.
    enum Arrival: Equatable { case adopt, endDuplicate, ignore }

    static func arrival(id: String, shape: PrintActivityShape, current: PrintActivityShape,
                        trackedId: String?, trackedIsLive: Bool) -> Arrival {
        guard shape == current else { return .ignore }
        if trackedId == id { return .ignore }
        if trackedId != nil && trackedIsLive { return .endDuplicate }
        return .adopt
    }
}
