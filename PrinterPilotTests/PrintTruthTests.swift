import XCTest
@testable import PrinterPilot

/// WHAT THE APP IS ALLOWED TO SAY ABOUT HIS PRINTERS.
///
/// Four things it said that were not true, all of them on the surfaces he reads without unlocking the
/// phone:
///
/// 1. *"SV08 Max — Lost track — The printer stopped answering."* The hub had been restarted to
///    deploy and was back in five seconds; the SV08 printed throughout, layer 45 of 109.
/// 2. TWO PrinterPilot stacks on one lock screen, one of them an ended card still lingering.
/// 3. The U1's card naming `Blocky_Paddle_FUSED_comp0.2.gcode` — the print CANCELLED at 19:27:21Z
///    — while the printer ran `Blocky_Paddle_FUSED_v2.gcode`, started 19:28:13Z.
/// 4. *"Bambu A1 — The printer reported error code 0300400C — Layer 1 / 250 · 0%"* in Needs you,
///    and the same printer under On track as Printing. `0300400C` is Bambu's "the task was
///    canceled", raised at 19:13:55Z about a print that ended at 19:13:58Z.
///
/// Every number above is read from the live hub, `~/.local/share/printerpilot/recorder.sqlite` and
/// `hub_state.json`, not reconstructed.
final class PrintTruthTests: XCTestCase {
    private let gapStart = Date(timeIntervalSince1970: 1_792_136_550)   // 2025-08-24 19:32:30 UTC

    private func job(file: String = "part.gcode", progress: Double = 0.5, layer: Int? = nil,
                     total: Int? = nil, started: Date? = nil, eta: Date? = nil) -> Printer.Job {
        .init(file: file, startedAt: started, progress: progress, layer: layer, totalLayers: total, etaAt: eta)
    }

    private func printer(_ id: String, state: PrinterState, online: Bool = true,
                         job j: Printer.Job? = nil, alerts: [PrinterAlert] = []) -> Printer {
        Printer(id: id, name: id.uppercased(), family: .moonraker, brand: "B", model: "M",
                shape: .corexy_enclosed, tier: .full, online: online, state: state, job: j, alerts: alerts)
    }

    private func alert(_ id: String, _ level: AlertLevel, _ text: String, at: Date) -> PrinterAlert {
        PrinterAlert(id: FlexString(id), at: at, level: level, text: text)
    }

    /// The SV08 exactly as the hub reported it, and as it reads while a driver is reconnecting:
    /// `blank_printer` — state offline, no job (`hub/printerpilot_hub/manager.py:169-175`).
    private var sv08Printing: Printer {
        printer("sv08-max", state: .printing,
                job: job(file: "16x_Wyverns_60pct_SV08Max.gcode", progress: 0.77, layer: 45, total: 109,
                         started: Date(timeIntervalSince1970: 1_792_034_605)))
    }
    private var sv08DuringAHubRestart: Printer {
        printer("sv08-max", state: .offline, online: false)
    }
    /// The U1 as the live hub reported it at 20:40, printing the file it was actually printing.
    private var u1Printing: Printer {
        printer("snapmaker-u1", state: .printing,
                job: job(file: "Blocky_Paddle_FUSED_v2.gcode", progress: 0.15, layer: 2, total: 20,
                         started: Date(timeIntervalSince1970: 1_792_136_293)))
    }

    // MARK: - 1. A five-second hub restart is not a printer that stopped answering

    /// THE ONE THE USER SAW. Nothing about this printer changed except that the hub was away.
    /// MUTATION: `PrintWatch.lostTrackGrace = 0`.
    func testAFiveSecondHubRestartDoesNotEndTheTileOnLostTrack() {
        var watch = PrintWatch()
        _ = watch.decideFleet(watched: ["sv08-max"], printers: [sv08Printing],
                              now: gapStart.addingTimeInterval(-1))
        XCTAssertEqual(watch.decideFleet(watched: ["sv08-max"], printers: [sv08DuringAHubRestart],
                                         now: gapStart),
                       .keep, "a hub that is away for an instant must not end the card")
        XCTAssertEqual(watch.decideFleet(watched: ["sv08-max"], printers: [sv08DuringAHubRestart],
                                         now: gapStart.addingTimeInterval(5)),
                       .keep, "five seconds is the measured length of a deploy")
    }

    /// THE OTHER DIRECTION, and the reason this is a tolerance rather than a longer timeout. With
    /// the app closed this card is the only thing that says a printer stopped.
    /// MUTATION: make `decide` return `.keep` for `.unobservable` unconditionally.
    func testAPrinterThatReallyStoppedIsStillReportedAsLostTrack() {
        var watch = PrintWatch()
        var last: PrintWatchDecision = .keep
        for step in stride(from: 0.0, through: PrintWatch.lostTrackGrace, by: 15) {
            last = watch.decideFleet(watched: ["sv08-max"], printers: [sv08DuringAHubRestart],
                                     now: gapStart.addingTimeInterval(step))
        }
        XCTAssertEqual(last, .end(.lostTrack), "a printer that is genuinely gone must be reported")
    }

    /// A gap that ended leaves nothing behind, so the next gap gets its own clock rather than
    /// inheriting a stale start and firing immediately.
    /// MUTATION: delete the `outOfSightSince[key] = nil` on the `.running` branch.
    func testAPrinterComingBackClearsTheGapClock() {
        var watch = PrintWatch()
        _ = watch.decide(key: "sv08-max", sight: .unobservable, now: gapStart)
        _ = watch.decide(key: "sv08-max", sight: .running, now: gapStart.addingTimeInterval(5))
        XCTAssertEqual(watch.decide(key: "sv08-max", sight: .unobservable,
                                    now: gapStart.addingTimeInterval(PrintWatch.lostTrackGrace)),
                       .keep, "the clock restarted from the second gap, not the first")
    }

    /// A REPORTED OUTCOME IS AN OBSERVATION, NOT AN ABSENCE, so it waits for nothing. Without this
    /// the tolerance would delay every "Finished — take the plate off" card by three minutes.
    /// MUTATION: route `.over` through the grace as well.
    func testAReportedOutcomeEndsTheCardWithNoGraceAtAll() {
        var watch = PrintWatch()
        let done = printer("sv08-max", state: .complete, job: job(progress: 1))
        XCTAssertEqual(watch.decideFleet(watched: ["sv08-max"], printers: [done], now: gapStart),
                       .end(.finished))
        var w2 = PrintWatch()
        let failed = printer("sv08-max", state: .error, job: job(progress: 0.34))
        XCTAssertEqual(w2.decideFleet(watched: ["sv08-max"], printers: [failed], now: gapStart),
                       .end(.failed))
    }

    /// `HubStore.configure` sets `printers = []` whenever the app re-chooses its route to the hub,
    /// which is exactly what a hub restart makes it do. An empty list is "we cannot see", never
    /// "they all stopped answering".
    /// MUTATION: make `PrintWatch.sight(of: nil)` return `.over(.lostTrack)`.
    func testAnEmptyPrinterListIsHeldRatherThanCalledLostTrack() {
        var watch = PrintWatch()
        XCTAssertEqual(PrintWatch.sight(of: nil), .unobservable)
        XCTAssertEqual(watch.decideFleet(watched: ["sv08-max", "snapmaker-u1"], printers: [], now: gapStart),
                       .keep, "a list the app could not fill is not three dead printers")
    }

    /// WHEN THE HELD CARD IS DUE AN ANSWER. This is what the controller's one clock-driven wake-up
    /// is set from, and without it the hold would never end on the path that matters: `sync` runs
    /// only when `HubStore.printers` changes, and a hub that goes away and STAYS away changes it
    /// once.
    /// MUTATION: make `nextDue` return nil.
    func testAHeldCardSaysWhenItIsDueAnAnswer() {
        var watch = PrintWatch()
        XCTAssertNil(watch.nextDue(now: gapStart), "nothing is being held, so nothing to wake for")
        _ = watch.decideFleet(watched: ["sv08-max"], printers: [], now: gapStart)
        XCTAssertEqual(watch.nextDue(now: gapStart),
                       gapStart.addingTimeInterval(PrintWatch.lostTrackGrace))
        // One wake-up serves several held prints: the EARLIEST clock wins. Both are still watched,
        // so the SV08 keeps the clock it started with a minute earlier.
        _ = watch.decideFleet(watched: ["sv08-max", "snapmaker-u1"], printers: [],
                              now: gapStart.addingTimeInterval(60))
        XCTAssertEqual(watch.nextDue(now: gapStart.addingTimeInterval(60)),
                       gapStart.addingTimeInterval(PrintWatch.lostTrackGrace))
    }

    /// AN OVERDUE CLOCK IS NOT SOMETHING TO WAKE UP FOR. Waking for it would decide exactly what the
    /// pass that just ran decided, and re-arm a second later, for ever — a hot loop on his battery.
    /// MUTATION: drop the `.filter { $0 > now }` from `nextDue`.
    func testAnOverdueClockDoesNotAskToBeWokenAgain() {
        var watch = PrintWatch()
        _ = watch.decideFleet(watched: ["sv08-max"], printers: [], now: gapStart)
        let muchLater = gapStart.addingTimeInterval(PrintWatch.lostTrackGrace * 10)
        XCTAssertNil(watch.nextDue(now: muchLater))
    }

    /// BUT A CLOCK THAT HAS NOT EXPIRED YET STILL MUST BE, even when an expired one sits beside it.
    /// This is the instant the staggered-loss case turns on: with the SV08 overdue and the U1 due in
    /// another minute, the U1's is the only thing worth waking for, and offering the SV08's — or
    /// nothing — means nobody ever comes back to collect it.
    /// MUTATION: `.min()` -> `.max()`, or offer only the earliest clock whether expired or not.
    func testAnUnexpiredClockIsStillOfferedBesideAnExpiredOne() {
        var watch = PrintWatch()
        _ = watch.decide(key: "sv08-max", sight: .unobservable, now: gapStart)
        let minuteLater = gapStart.addingTimeInterval(60)
        _ = watch.decide(key: "snapmaker-u1", sight: .unobservable, now: minuteLater)
        let pastSV08 = gapStart.addingTimeInterval(PrintWatch.lostTrackGrace + 1)
        XCTAssertEqual(watch.nextDue(now: pastSV08),
                       minuteLater.addingTimeInterval(PrintWatch.lostTrackGrace))
    }

    /// THE LIVELOCK, AND IT FAILED TOWARDS SILENCE. A fleet card ends only when every print it shows
    /// has an answer. An expiry used to CLEAR its clock, so an expiry that arrived while another
    /// print was still being held was thrown away and that print's three minutes began again from
    /// scratch. Two prints lost a minute apart could take it in turns for ever — A expires while B
    /// is held, B expires while A's new clock is held — and the card was never ended at all.
    /// MUTATION: put `outOfSightSince[key] = nil` back on the expiry branch of `decide`.
    func testTwoPrintsLostAMinuteApartStillEndTheTile() {
        var watch = PrintWatch()
        let watched = ["sv08-max", "snapmaker-u1"]
        // The SV08 goes first; a minute later the U1 does too.
        XCTAssertEqual(watch.decideFleet(watched: watched, printers: [u1Printing], now: gapStart), .keep)
        XCTAssertEqual(watch.decideFleet(watched: watched, printers: [],
                                         now: gapStart.addingTimeInterval(60)), .keep)
        // The SV08's three minutes are up, but the U1 still has a minute to go, so the card is held.
        XCTAssertEqual(watch.decideFleet(watched: watched, printers: [],
                                         now: gapStart.addingTimeInterval(PrintWatch.lostTrackGrace + 1)),
                       .keep)
        // And now the U1's are up too. BOTH have an answer, so the card ends — it does not start the
        // SV08's clock again.
        XCTAssertEqual(watch.decideFleet(watched: watched, printers: [],
                                         now: gapStart.addingTimeInterval(60 + PrintWatch.lostTrackGrace + 1)),
                       .end(.lostTrack))
    }

    /// A clock for a print the tile no longer shows is a clock nothing will read.
    /// MUTATION: delete the `outOfSightSince = outOfSightSince.filter` line in `decideFleet`.
    func testAClockIsDroppedWhenItsPrintLeavesTheTile() {
        var watch = PrintWatch()
        // The SV08 goes out of sight first, so it owns the EARLIEST clock...
        _ = watch.decide(key: "sv08-max", sight: .unobservable, now: gapStart)
        XCTAssertEqual(watch.nextDue(now: gapStart),
                       gapStart.addingTimeInterval(PrintWatch.lostTrackGrace))
        // ...then the tile stops showing it and only the U1 is watched. The SV08's clock must go,
        // or `nextDue` keeps answering with an instant for a print no pass will ever decide about.
        let later = gapStart.addingTimeInterval(60)
        _ = watch.decideFleet(watched: ["snapmaker-u1"], printers: [], now: later)
        XCTAssertEqual(watch.nextDue(now: later), later.addingTimeInterval(PrintWatch.lostTrackGrace),
                       "the dropped printer's clock is still being counted")
    }

    /// AND THE WAKE-UP IS DISARMED THE MOMENT NOTHING IS HELD, so the controller is not left ticking
    /// over a printer that came back.
    /// MUTATION: stop clearing `outOfSightSince` on the `.running` branch.
    func testNothingIsDueOnceThePrinterIsBackInSight() {
        var watch = PrintWatch()
        _ = watch.decideFleet(watched: ["sv08-max"], printers: [], now: gapStart)
        _ = watch.decideFleet(watched: ["sv08-max"], printers: [sv08Printing],
                              now: gapStart.addingTimeInterval(5))
        XCTAssertNil(watch.nextDue(now: gapStart.addingTimeInterval(5)))
    }

    /// AND THE EXPIRED VERDICT IS STICKY, which is the mechanism behind the test above: once a print
    /// has been out of sight too long it answers `.end` on every pass, not just the first.
    /// MUTATION: put `outOfSightSince[key] = nil` back on the expiry branch of `decide`.
    func testOnceAPrintIsOverdueItStaysOverdue() {
        var watch = PrintWatch()
        _ = watch.decide(key: "sv08-max", sight: .unobservable, now: gapStart)
        let past = gapStart.addingTimeInterval(PrintWatch.lostTrackGrace + 1)
        XCTAssertEqual(watch.decide(key: "sv08-max", sight: .unobservable, now: past), .end(.lostTrack))
        XCTAssertEqual(watch.decide(key: "sv08-max", sight: .unobservable,
                                    now: past.addingTimeInterval(1)), .end(.lostTrack),
                       "the second pass started the three minutes again")
    }

    /// ...and the sticky clock is dropped once the card it was about has actually ended, so it does
    /// not outlive it.
    /// MUTATION: make `forget(key:)` a no-op.
    func testForgettingOneKeyDropsOnlyItsClock() {
        var watch = PrintWatch()
        _ = watch.decide(key: "sv08-max", sight: .unobservable, now: gapStart)
        _ = watch.decide(key: "snapmaker-u1", sight: .unobservable, now: gapStart)
        watch.forget(key: "sv08-max")
        XCTAssertEqual(watch.nextDue(now: gapStart),
                       gapStart.addingTimeInterval(PrintWatch.lostTrackGrace),
                       "the U1's clock must survive")
        watch.forget(key: "snapmaker-u1")
        XCTAssertNil(watch.nextDue(now: gapStart))
    }

    /// A HELD CARD IS NEVER SILENT. Past `staleAfter` iOS dims it and it says when the app last
    /// heard, so the hold can only ever last while the card still looks fresh.
    /// MUTATION: raise `lostTrackGrace` above `PrintActivityController.staleAfter`.
    func testTheGraceIsShorterThanTheWindowAfterWhichIosDimsTheCard() {
        XCTAssertLessThan(PrintWatch.lostTrackGrace, PrintActivityController.staleAfter,
                          "a card held past its stale date is frozen with nothing saying so")
        XCTAssertGreaterThan(PrintWatch.lostTrackGrace, 30,
                            "below half a minute it would fire on the deploy it exists to survive")
    }

    /// The fleet card is about several prints, so one of them answering cannot end it.
    /// MUTATION: return the first `.end` from `decideFleet` instead of holding on any `.keep`.
    func testTheFleetTileIsHeldWhileAnyOfItsPrintsIsStillRunning() {
        var watch = PrintWatch()
        let u1 = printer("snapmaker-u1", state: .printing, job: job(progress: 0.15))
        XCTAssertEqual(watch.decideFleet(watched: ["sv08-max", "snapmaker-u1"],
                                         printers: [sv08DuringAHubRestart, u1], now: gapStart),
                       .keep)
    }

    /// "One of them failed" is the fact worth carrying. Same order the controller used before.
    /// MUTATION: return `.finished` whenever anything ended.
    func testTheWorstOutcomeWinsWhenSeveralEndedTogether() {
        var watch = PrintWatch()
        let a = printer("a", state: .complete, job: job(progress: 1))
        let b = printer("b", state: .error, job: job(progress: 0.4))
        let c = printer("c", state: .cancelled, job: job(progress: 0.1))
        XCTAssertEqual(watch.decideFleet(watched: ["a", "b", "c"], printers: [a, b, c], now: gapStart),
                       .end(.failed))
        var w2 = PrintWatch()
        XCTAssertEqual(w2.decideFleet(watched: ["a", "c"], printers: [a, c], now: gapStart),
                       .end(.cancelled))
        var w3 = PrintWatch()
        XCTAssertEqual(w3.decideFleet(watched: [], printers: [], now: gapStart), .end(.finished),
                       "nothing left to be wrong about")
    }

    /// WIRING. The tolerance is worth nothing if the controller still reaches `.lostTrack` on its
    /// own, and `PrintActivityController` cannot be driven from a unit test (ActivityKit refuses to
    /// start an activity off a phone), so the wiring is pinned by reading it.
    /// MUTATION: put `?? .lostTrack` back in `syncPerPrint` / `syncFleet`.
    func testTheControllerAsksPrintWatchRatherThanDefaultingToLostTrack() throws {
        let source = try controllerSource()
        XCTAssertTrue(source.contains("watch.decide(key:"), "syncPerPrint does not consult PrintWatch")
        XCTAssertTrue(source.contains("watch.decideFleet(watched:"), "syncFleet does not consult PrintWatch")
        // COMMENTS STRIPPED FIRST. The phrase is worth writing about, and a test that forbade the
        // WORDS rather than the CODE would make the file undocumentable.
        let code = source.split(separator: "\n", omittingEmptySubsequences: false)
            .filter { !$0.trimmingCharacters(in: .whitespaces).hasPrefix("//") }
            .joined(separator: "\n")
        XCTAssertFalse(code.contains("?? .lostTrack"),
                       "the controller still reaches .lostTrack without asking how long it has been blind")
    }

    // MARK: - 2. One surface, not two

    /// MUTATION: make `wrongShapeIds` return [].
    func testACardOfTheOldShapeIsSwept() {
        let live = [PrintActivitySweep.Live(id: "a1", key: "sv08-max", shape: .perPrint),
                    PrintActivitySweep.Live(id: "a2", key: PrintActivityShape.fleetActivityId, shape: .fleet)]
        XCTAssertEqual(PrintActivitySweep.wrongShapeIds(live: live, shape: .fleet), ["a1"])
        XCTAssertEqual(PrintActivitySweep.wrongShapeIds(live: live, shape: .perPrint), ["a2"])
    }

    /// THE SECOND STACK. An ended card lingers for `terminalLinger` and the controller stops
    /// tracking it the instant it ends it, so when the next print starts ActivityKit is running two.
    /// MUTATION: make `supersededKeys` return [].
    func testALingeringTerminalCardIsSupersededByANewOne() {
        let fleet = PrintActivityShape.fleetActivityId
        let live = [PrintActivitySweep.Live(id: "old", key: fleet, shape: .fleet)]
        XCTAssertEqual(PrintActivitySweep.supersededIds(live: live, tracked: [], replacing: fleet),
                       ["old"],
                       "the card the app has already ended must go when a new one replaces it")
    }

    /// AND IT MUST NEVER TOUCH THE LIVE ONE. A sweep that ended the tracked card would take the
    /// print he is watching off the lock screen.
    /// MUTATION: drop the `!tracked.contains` filter.
    func testASweepNeverEndsACardTheAppIsStillTracking() {
        let fleet = PrintActivityShape.fleetActivityId
        let live = [PrintActivitySweep.Live(id: "live", key: fleet, shape: .fleet)]
        XCTAssertTrue(PrintActivitySweep.supersededIds(live: live, tracked: [fleet], replacing: fleet)
                        .isEmpty)
    }

    /// NOR A CARD UNDER A DIFFERENT KEY. With the per-print shape two cards for two printers is the
    /// whole point of the shape, so one printer starting a print must not clear another printer's
    /// "Finished — take the plate off" card.
    /// MUTATION: drop the `$0.key == key` filter.
    func testANewCardDoesNotSweepAnotherPrintersLingeringCard() {
        let live = [PrintActivitySweep.Live(id: "sv", key: "sv08-max", shape: .perPrint),
                    PrintActivitySweep.Live(id: "u1", key: "snapmaker-u1", shape: .perPrint)]
        XCTAssertEqual(PrintActivitySweep.supersededIds(live: live, tracked: [], replacing: "snapmaker-u1"),
                       ["u1"])
    }

    /// WIRING, and the two halves that matter: the sweep happens where a new card is CREATED (so a
    /// legitimate "Finished" card survives a quiet fleet), and the wrong-shape sweep asks
    /// ActivityKit rather than the tracked dictionary (an ended card of the old shape is not in it).
    /// MUTATION: delete the `endLive(keys: PrintActivitySweep.supersededKeys(` call.
    func testTheControllerSweepsSupersededCardsBeforeRequestingANewOne() throws {
        let source = try controllerSource()
        XCTAssertTrue(source.contains("PrintActivitySweep.supersededIds("),
                      "nothing ends a lingering card, so a new print makes a second stack")
        XCTAssertTrue(source.contains("PrintActivitySweep.wrongShapeIds("))
        let listed = try XCTUnwrap(source.range(of: "PrintActivitySweep.supersededIds("))
        let request = try XCTUnwrap(source.range(of: "Activity.request(attributes:"))
        let ended = try XCTUnwrap(source.range(of: "await endLive(ids: superseded)"))
        XCTAssertLessThan(listed.lowerBound, request.lowerBound,
                          "the old cards must be LISTED before the new one is requested")
        XCTAssertLessThan(request.lowerBound, ended.lowerBound,
                          "and ENDED after it, or a failed request leaves him with no card at all")
    }

    /// THE TOLERANCE NEEDS A CLOCK, or it is a card held for ever. `sync` runs only when
    /// `HubStore.printers` changes, and a hub that goes away and stays away changes it once.
    /// MUTATION: delete the `wakeUpWhenAHeldCardIsDue(now: now)` call from `sync`.
    func testTheControllerArmsAWakeUpSoAHeldCardIsAnsweredWithoutAnotherPublish() throws {
        let source = try controllerSource()
        XCTAssertTrue(source.contains("wakeUpWhenAHeldCardIsDue(now: now)"),
                      "nothing re-reads the gap clock, so a held card is held for ever")
        XCTAssertTrue(source.contains("watch.nextDue(now:"), "the wake-up is not driven by the clock")
        XCTAssertTrue(source.contains("dueCheck?.cancel()"), "the wake-up is never cancelled")
        XCTAssertTrue(source.contains("watch.forget(key: key)"),
                      "a sticky expiry outlives the card it was about")
    }

    /// THE SAME TRAP WITHOUT A RELAUNCH. iOS ends every Live Activity after eight hours while the app is
    /// still running, and the tracked card then goes dead under the controller. The lock screen sat on
    /// "H3C Paused 42%" after the printer resumed, because every sync "updated" a card iOS had already
    /// ended. The check must come BEFORE the update branch, and forgetting must drop the card from
    /// `activities` so a new one is requested and the dead one swept.
    /// MUTATION: delete the `forgetEnded(key: key)` call, or move the check below the update.
    func testACardIOSHasEndedIsReplacedNotUpdated() throws {
        let source = try controllerSource()
        let check = try XCTUnwrap(source.range(of:
            "existing.activityState != .active && existing.activityState != .stale {\n            forgetEnded(key: key)"),
            "an ended card is still updated, so the lock screen freezes after iOS's eight-hour limit")
        let update = try XCTUnwrap(source.range(of: "await existing.update(wrapped)"))
        XCTAssertLessThan(check.lowerBound, update.lowerBound,
                          "the dead card must be forgotten before the update branch can take it")
        let forget = try XCTUnwrap(source.range(of: "private func forgetEnded(key: String) {"))
        let body = source[forget.upperBound...].prefix(300)
        XCTAssertTrue(body.contains("activities[key] = nil"), "a forgotten card is still tracked, so no new one is made")
    }

    /// A relaunch that adopted an ENDED card would try to update a dead activity forever, so the
    /// printer would silently never get a card again — and the ended one keeps its filename.
    /// MUTATION: remove the `activityState` filter from `init`'s reattachment loop.
    func testTheControllerOnlyReattachesToCardsThatAreStillLive() throws {
        let source = try controllerSource()
        XCTAssertTrue(source.contains("a.activityState == .active || a.activityState == .stale"),
                      "init reattaches to ended cards, which freezes the lock screen on them")
    }

    // MARK: - 3. The last thing a card says is what the printer says

    /// The app's `lastContent` is the last figures the APP wrote. With the app closed the card is
    /// kept current by the hub's pushes, which never touch it — so the terminal card ended on
    /// whatever the phone last saw. "Failed at 34 %" is the useful fact; "failed at 10 %" because
    /// that is all we personally witnessed is the same lie with a different cause.
    /// MUTATION: delete the `ended(_:outcome:printer:)` overload's body and call the two-argument one.
    func testTheFailedCardSaysWhereThePrintActuallyStopped() {
        let stale = PrintSnapshot(printerId: "snapmaker-u1", printerName: "U1", colourHex: "",
                                  fileName: "paddle.gcode", progress: 0.10, layer: 2, totalLayers: 20,
                                  eta: .unknown, stateLabel: "Printing", outcome: nil)
        let now = printer("snapmaker-u1", state: .error,
                          job: job(file: "paddle.gcode", progress: 0.90, layer: 18, total: 20))
        let card = PrintActivityPlanner.ended(stale, outcome: .failed, printer: now)
        XCTAssertEqual(card.progress, 0.90, accuracy: 0.001)
        XCTAssertEqual(card.layer, 18)
        XCTAssertEqual(card.outcome, .failed)
    }

    /// THE GUARD, and it is the fault the user actually reported from the other side: if the printer has
    /// already started a different print, its live job describes THAT one, and copying it onto the ending card
    /// would put a brand-new filename under the word.
    /// MUTATION: drop the `job.file == snapshot.fileName` check.
    func testTheTerminalCardNeverBorrowsADifferentPrintsFileName() {
        let cancelled = PrintSnapshot(printerId: "snapmaker-u1", printerName: "U1", colourHex: "",
                                      fileName: "Blocky_Paddle_FUSED_comp0.2.gcode", progress: 0.06,
                                      layer: 1, totalLayers: 20, eta: .unknown,
                                      stateLabel: "Printing", outcome: nil)
        let onTheNextPrint = printer("snapmaker-u1", state: .printing,
                                     job: job(file: "Blocky_Paddle_FUSED_v2.gcode", progress: 0.15,
                                              layer: 2, total: 20))
        let card = PrintActivityPlanner.ended(cancelled, outcome: .cancelled, printer: onTheNextPrint)
        XCTAssertEqual(card.fileName, "Blocky_Paddle_FUSED_comp0.2.gcode")
        XCTAssertEqual(card.progress, 0.06, accuracy: 0.001)
        XCTAssertEqual(card.layer, 1)
    }

    /// The refresh must not undo the rule it is built on top of.
    /// MUTATION: delete `if outcome == .finished { s.progress = 1 }`.
    func testAFinishedCardIsStillPinnedToOneHundredPercent() {
        let row = PrintSnapshot(printerId: "p", printerName: "P", colourHex: "", fileName: "a.gcode",
                                progress: 0.3, layer: 9, totalLayers: 10,
                                eta: PrintEta(quality: .exact, at: Date()), stateLabel: "Printing",
                                outcome: nil)
        let p = printer("p", state: .complete, job: job(file: "a.gcode", progress: 0.97, layer: 10, total: 10))
        let card = PrintActivityPlanner.ended(row, outcome: .finished, printer: p)
        XCTAssertEqual(card.progress, 1)
        XCTAssertNil(card.eta.at, "a finished card carries no finish time")
    }

    // MARK: - 4. An error from the last print is not this print's condition

    /// THE A1, from the live hub at 20:40. Before this, Needs you read "The printer reported error code
    /// 0300400C" with the CURRENT print's "Layer 1 / 250 · 1%" under it.
    /// MUTATION: use `p.alerts` instead of `alertsAboutTheCurrentPrint(p)` in `needsYou`.
    func testACancellationFromThePreviousPrintDoesNotNeedYouNow() {
        let a1 = printer("bambu-a1", state: .printing,
                         job: job(file: "12x50mm 0.2mm layer, 5 walls, 15% infill.3mf", progress: 0.01,
                                  layer: 1, total: 250,
                                  started: Date(timeIntervalSince1970: 1_792_136_554)),   // 19:32:34Z
                         alerts: [alert("print-error-0300400C", .error,
                                        "The printer reported error code 0300400C.",
                                        at: Date(timeIntervalSince1970: 1_792_135_435))])  // 19:13:55Z
        XCTAssertTrue(PrinterGroups.needsYou(printers: [a1]).isEmpty,
                      "a task cancelled nineteen minutes ago is not this print's condition")
        XCTAssertEqual(PrinterGroups.onTrack([a1]).map(\.id), ["bambu-a1"],
                       "and the screen says the one thing that is true: it is printing")
    }

    /// THE OVER-FILTERING GUARD. An error raised during the print he is watching is the whole point
    /// of the strip.
    /// MUTATION: filter on `$0.at >= started.addingTimeInterval(3600)`.
    func testAnErrorRaisedDuringThisPrintStillNeedsYou() {
        let started = Date(timeIntervalSince1970: 1_792_136_554)
        let p = printer("bambu-a1", state: .printing,
                        job: job(file: "part.3mf", progress: 0.4, layer: 100, total: 250, started: started),
                        alerts: [alert("hms-x", .error, "Filament ran out.",
                                       at: started.addingTimeInterval(1_200))])
        XCTAssertEqual(PrinterGroups.needsYou(printers: [p]).map(\.message), ["Filament ran out."])
    }

    /// A printer that is NOT printing has no current print to scope to, so every alert is kept —
    /// which is the `.error` and `.paused` rows, the ones that matter most.
    /// MUTATION: apply the filter whatever the state.
    func testAnAlertOnAPrinterThatIsNotPrintingIsAlwaysKept() {
        let stopped = printer("a", state: .error,
                              job: job(file: "part.gcode", progress: 0.34, layer: 71, total: 210,
                                       started: Date(timeIntervalSince1970: 1_792_136_554)),
                              alerts: [alert("e", .error, "Filament ran out, 34% in.",
                                             at: Date(timeIntervalSince1970: 1_700_000_000))])
        let rows = PrinterGroups.needsYou(printers: [stopped])
        XCTAssertEqual(rows.map(\.message), ["Filament ran out, 34% in."])
        XCTAssertEqual(rows.first?.kind, .error)
    }

    /// A PAUSED PRINTER KEEPS ITS REASON, and this is the test for the first cut of the scoping getting it
    /// wrong. A filament runout left a Snapmaker U1 dead for 3.3 hours with nothing telling him; scoping a
    /// paused printer's alerts turned "Filament ran out" into the generic "Paused, waiting for you." —
    /// which is the same silence with a tidier sentence. A paused printer has STOPPED, so its alerts are
    /// about the print that stopped, old stamp or not.
    /// MUTATION: scope on `p.state.isActiveJob` instead of `p.state == .printing`.
    func testAPausedPrinterKeepsTheReasonEvenWithAnOldStamp() {
        let paused = printer("snapmaker-u1", state: .paused,
                             job: job(file: "paddle.gcode", progress: 0.588, layer: 12, total: 20,
                                      started: Date(timeIntervalSince1970: 1_792_136_554)),
                             alerts: [alert("runout", .error, "Filament ran out.",
                                            at: Date(timeIntervalSince1970: 1_700_000_000))])
        let rows = PrinterGroups.needsYou(printers: [paused])
        XCTAssertEqual(rows.map(\.message), ["Filament ran out."])
        XCTAssertEqual(rows.first?.kind, .paused)
    }

    /// WHAT THE SCOPING STILL GETS WRONG, pinned so it is a known shape rather than a surprise. A
    /// driver alert's id is its CODE, and `HubState.alerts` keeps the first-seen stamp and ignores a
    /// repeat of a known id until the customer clears it — so the same code recurring during a later
    /// print wears the old stamp and stays out of Needs you while the printer is printing. The bell
    /// and the notification centre still carry it, which is why this is a limitation and not a lost
    /// alert. The fix is the hub stamping an alert with its job, which is a wire-contract change.
    func testARecurringCodeWithAnOldStampIsStillOnlyInTheBell() {
        let started = Date(timeIntervalSince1970: 1_792_136_554)
        let p = printer("bambu-a1", state: .printing,
                        job: job(file: "part.3mf", progress: 0.4, layer: 100, total: 250, started: started),
                        alerts: [alert("hms-0300_1000_0002_0001", .error, "A filament has run out.",
                                       at: started.addingTimeInterval(-3_600))])
        XCTAssertTrue(PrinterGroups.needsYou(printers: [p]).isEmpty,
                      "KNOWN LIMITATION, not the desired behaviour — see alertsAboutTheCurrentPrint")
        XCTAssertEqual(AlertFeed.items(printers: [p], droppedOffline: []).count, 1,
                       "and it must still be in the bell, or this really would be a lost alert")
    }

    /// `started_at` is "first seen by the hub", not the instant the printer began, so an alert from
    /// the first moments of a print can be stamped a little earlier than its job.
    /// MUTATION: `alertLeadIn = 0`.
    func testAnAlertStampedJustBeforeTheJobStartIsKept() {
        let started = Date(timeIntervalSince1970: 1_792_136_554)
        let p = printer("a", state: .printing,
                        job: job(file: "part.gcode", progress: 0.01, started: started),
                        alerts: [alert("e", .warn, "Bed mesh is old.", at: started.addingTimeInterval(-10))])
        XCTAssertEqual(PrinterGroups.needsYou(printers: [p]).map(\.message), ["Bed mesh is old."])
    }

    /// NOTHING IS HIDDEN. The scoping decides what may claim the printer needs him now; the alert
    /// itself is untouched, so the bell still counts it and the notification centre still lists it.
    /// MUTATION: make `alertsAboutTheCurrentPrint` remove the alert from the printer.
    func testTheStaleAlertIsStillInThePrintersAlertsForTheBell() {
        let a1 = printer("bambu-a1", state: .printing,
                         job: job(file: "part.3mf", progress: 0.01, started: Date(timeIntervalSince1970: 1_792_136_554)),
                         alerts: [alert("print-error-0300400C", .error,
                                        "The printer reported error code 0300400C.",
                                        at: Date(timeIntervalSince1970: 1_792_135_435))])
        XCTAssertEqual(a1.alerts.count, 1)
        XCTAssertEqual(AlertFeed.items(printers: [a1], droppedOffline: []).count, 1,
                       "the history is still readable; only the live claim went away")
    }

    // MARK: Reading the controller

    /// `PrintActivityController` needs ActivityKit and a phone, so the two wiring tests above read
    /// it instead. Nil rather than a guess if the file is not found, so a moved file fails loudly.
    // MARK: Push-to-start: the hub can start the card, and there is still only ever one

    /// MUTATION: make `arrival` return `.adopt` when a live card is already tracked -> two cards on the lock screen.
    func testAHubStartedCardBesideALiveTrackedCardIsEnded() {
        XCTAssertEqual(PrintActivitySweep.arrival(id: "hub", shape: .fleet, current: .fleet,
                                                  trackedId: "app", trackedIsLive: true), .endDuplicate)
    }

    /// MUTATION: make `arrival` return `.ignore` for an untracked card -> the app requests a second card beside it.
    func testAHubStartedCardWithNothingTrackedIsAdopted() {
        XCTAssertEqual(PrintActivitySweep.arrival(id: "hub", shape: .fleet, current: .fleet,
                                                  trackedId: nil, trackedIsLive: false), .adopt)
        // A tracked card iOS has ended (the 8-hour limit) is no card: the hub's fresh one is adopted.
        XCTAssertEqual(PrintActivitySweep.arrival(id: "hub", shape: .fleet, current: .fleet,
                                                  trackedId: "old", trackedIsLive: false), .adopt)
    }

    func testTheAppsOwnCardAndOtherShapesAreLeftAlone() {
        XCTAssertEqual(PrintActivitySweep.arrival(id: "same", shape: .fleet, current: .fleet,
                                                  trackedId: "same", trackedIsLive: true), .ignore)
        XCTAssertEqual(PrintActivitySweep.arrival(id: "x", shape: .perPrint, current: .fleet,
                                                  trackedId: nil, trackedIsLive: false), .ignore)
    }

    /// WIRING: the controller follows both streams and hands the card's id over with its token.
    /// MUTATION: delete either `for await` loop, or drop `activityId: activity.id`.
    func testTheControllerFollowsPushToStartAndAdoptsHubCards() throws {
        let source = try controllerSource()
        XCTAssertTrue(source.contains("Activity<PrintActivityAttributes>.pushToStartTokenUpdates"),
                      "the hub is never given a push-to-start token, so it can never start a card")
        XCTAssertTrue(source.contains("Activity<PrintActivityAttributes>.activityUpdates"),
                      "a hub-started card is never adopted, so its token never reaches the hub")
        XCTAssertTrue(source.contains("PrintActivitySweep.arrival("))
        XCTAssertTrue(source.contains("activityId: activity.id"),
                      "a reissued token would reset the card's age on the hub")
        XCTAssertTrue(source.contains("await offerStartToken()"))
    }

    private func controllerSource() throws -> String {
        var dir = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        for _ in 0..<6 {
            dir = dir.deletingLastPathComponent()
            let f = dir.appendingPathComponent("PrinterPilot/Hub/PrintActivityController.swift")
            if FileManager.default.fileExists(atPath: f.path) {
                return try String(contentsOf: f, encoding: .utf8)
            }
        }
        // NOT a skip. A skipped wiring test is a wiring test that stopped checking anything, which
        // is how a `?? .lostTrack` gets back in without anybody noticing.
        struct NotFound: Error, CustomStringConvertible {
            let description = "PrintActivityController.swift not found; the wiring is unchecked"
        }
        throw NotFound()
    }
}
