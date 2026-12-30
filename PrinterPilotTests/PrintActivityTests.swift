import XCTest
@testable import PrinterPilot

/// The Live Activity's rules, all of them away from a phone: which prints get one, what the lock
/// screen is allowed to claim about the finish time, and what a finished card says.
///
/// The ETA rules are the ones worth pinning. The number itself is the hub's
/// (`hub/printerpilot_hub/analytics.py:249-258`) and is resolved by `EtaInfo.resolve`, the same
/// function the printer's page and the printer list already use. What is tested here is the app
/// REFUSING to dress a bad one up as a clock time, and every surface getting the same answer.
final class PrintActivityTests: XCTestCase {
    // The instant beside `now` is computed from the number, not remembered.
    private let now = Date(timeIntervalSince1970: 1_767_000_000)   // 2025-12-29 09:20:00 UTC

    private var utc: Calendar {
        var c = Calendar(identifier: .gregorian)
        c.timeZone = TimeZone(identifier: "UTC")!
        return c
    }

    private func job(progress: Double, eta: Date?, confidence: String? = nil,
                     remaining: Double? = nil, elapsed: Double? = nil,
                     layer: Int? = nil, total: Int? = nil, file: String = "bracket.gcode",
                     method: String? = nil) -> Printer.Job {
        .init(file: file, startedAt: nil, progress: progress, layer: layer, totalLayers: total,
              etaAt: eta, etaConfidence: confidence.map(FlexString.init),
              elapsedS: elapsed, remainingS: remaining, etaMethod: method)
    }

    private func printer(_ id: String = "sv08", state: PrinterState = .printing,
                         online: Bool = true, job: Printer.Job? = nil, colour: String? = "#F28C2E") -> Printer {
        Printer(id: id, name: id.uppercased(), colour: colour, family: .moonraker, brand: "Sovol", model: "SV08",
                shape: .corexy_enclosed, tier: .full, online: online, state: state, job: job)
    }

    // MARK: One source for the number

    /// THE WHOLE POINT. A competitor ships a Live Activity whose number disagrees with its own
    /// dashboard because the two poll separately. The lock screen's instant must be the instant
    /// `EtaInfo.resolve` gives the app's own screens, every time.
    func testTheLockScreensFinishTimeIsTheSameInstantTheAppResolves() {
        for j in [job(progress: 0.63, eta: now.addingTimeInterval(8_040), confidence: "high"),
                  job(progress: 0.47, eta: now.addingTimeInterval(6_660), confidence: "0.5"),
                  // No eta_at: the hub's remaining_s is used, by the same resolver.
                  job(progress: 0.2, eta: nil, confidence: "high", remaining: 5_000),
                  // No eta_at and no remaining_s: the client pace fallback, by the same resolver.
                  job(progress: 0.34, eta: nil, confidence: "low", elapsed: 4_200)] {
            let resolved = EtaInfo.resolve(job: j, now: now)
            let lockScreen = EtaInfo.printEta(job: j, now: now)
            XCTAssertEqual(lockScreen.at, resolved?.finish,
                           "the lock screen invented its own instant for \(j.file)")
        }
    }

    // MARK: The two refusals

    /// THE BUG THE USER CAUGHT. The U1 reported a finish time eleven minutes in the past while the print
    /// was 0.5 % done. The hub's own fix is on an unmerged branch (`eta/blend-the-sources`), so the app
    /// refuses it on its own.
    func testAFinishTimeInThePastOnAnEarlyPrintIsEstimatingAndCarriesNoNumber() {
        let e = EtaInfo.printEta(job: job(progress: 0.005, eta: now.addingTimeInterval(-660),
                                          confidence: "high"), now: now)
        XCTAssertEqual(e.quality, .estimating, "an ETA already gone cannot be shown as a finish time")
        XCTAssertNil(e.at, "no number may survive the refusal")
        XCTAssertEqual(PrintActivityText.eta(e, now: now), "estimating")
        XCTAssertNil(PrintActivityText.stamp(e, now: now))
    }

    /// The same past ETA is honest on a print that really is about to stop.
    func testAFinishTimeInThePastOnANearlyDonePrintIsFinishing() {
        let e = EtaInfo.printEta(job: job(progress: 0.995, eta: now.addingTimeInterval(-60)), now: now)
        XCTAssertEqual(e.quality, .finishing)
        XCTAssertNil(e.at)
        XCTAssertEqual(PrintActivityText.eta(e, now: now), "finishing")
    }

    /// The K1 Max fixture: `etaAt: nil, remainingS: nil, etaMethod: "pace"` and too little elapsed
    /// time for the pace fallback to mean anything.
    func testNoFinishTimeAnywhereIsEstimating() {
        let e = EtaInfo.printEta(job: job(progress: 0.34, eta: nil, confidence: "low"), now: now)
        XCTAssertEqual(e.quality, .estimating)
        XCTAssertNil(e.at)
    }

    /// THE FIVE-DAY LIE: the SV08 at 1.01 % of a 28 h 35 m file, 1.3 h in. The hub said nothing; the app extrapolated 1.3 h /
    /// 0.0101 = 128 h and the lock screen read "all done by Sun 03:35" on a Monday.
    /// MUTATION: set `EtaInfo.paceFloor` back to 0.01. This test fails.
    func testTheAppDoesNotExtrapolateTheFirstFivePercentOfAPrint() {
        var j = job(progress: 0.0101, eta: nil, confidence: "low")
        j.elapsedS = 1.3 * 3600
        let e = EtaInfo.printEta(job: j, now: now)
        XCTAssertEqual(e.quality, .estimating)
        XCTAssertNil(e.at, "no number is better than a confident 128-hour one")
        // ... and once the print has earned it, the same fallback still answers.
        var later = job(progress: 0.5, eta: nil, confidence: "low")
        later.elapsedS = 3600
        XCTAssertNotNil(EtaInfo.printEta(job: later, now: now).at)
    }

    // MARK: Confidence

    func testAConfidentEtaIsShownAsAClockTime() {
        let eta = now.addingTimeInterval(8_040)
        let e = EtaInfo.printEta(job: job(progress: 0.63, eta: eta, confidence: "high"), now: now)
        XCTAssertEqual(e.quality, .exact)
        XCTAssertEqual(e.at, eta)
        XCTAssertNil(PrintActivityText.etaCaveat(e), "a reliable estimate needs no warning")
    }

    /// A poor estimate is the SAME instant marked as rough, not a different number and not a span. The app's
    /// own screens show the time plus a "Rough guess" chip (wording); a lock screen showing a range beside
    /// that would look like two different answers.
    func testAPoorEtaIsTheSameTimeMarkedRough() {
        let eta = now.addingTimeInterval(3_600)
        let e = EtaInfo.printEta(job: job(progress: 0.1, eta: eta, confidence: "low"), now: now)
        XCTAssertEqual(e.quality, .rough)
        XCTAssertEqual(e.at, eta, "marking it rough must not move the number")
        XCTAssertEqual(PrintActivityText.etaCaveat(e), "Rough estimate")
        XCTAssertTrue(PrintActivityText.etaCompact(e).hasPrefix("~"),
                      "one slot with no room for a caveat must not read as exact")
    }

    /// A hub that does not say how good its estimate is has not earned a confident clock time.
    func testAnAbsentConfidenceIsNotTreatedAsConfident() {
        let e = EtaInfo.printEta(job: job(progress: 0.5, eta: now.addingTimeInterval(3_600),
                                          confidence: nil), now: now)
        XCTAssertEqual(e.quality, .rough, "unknown quality must not read as high quality")
    }

    /// The confidence thresholds are `EtaInfo`'s, not a second set that could drift from the chip
    /// the app already shows.
    func testConfidenceUsesTheAppsOwnThresholds() {
        XCTAssertEqual(EtaInfo.confidence("0.9"), .high)
        XCTAssertEqual(EtaInfo.confidence("high"), .high)
        XCTAssertEqual(EtaInfo.confidence("0.5"), .medium)
        XCTAssertEqual(EtaInfo.confidence("low"), .low)
        XCTAssertEqual(EtaInfo.confidence(nil), .unknown)
        // Only `.high` earns an unqualified clock time.
        let eta = now.addingTimeInterval(3_600)
        for raw in ["0.5", "medium", "low", "0.1"] {
            XCTAssertEqual(EtaInfo.printEta(job: job(progress: 0.5, eta: eta, confidence: raw), now: now).quality,
                           .rough, "\(raw) should not be shown as exact")
        }
    }

    // MARK: What the lock screen reads

    func testTheEtaIsATimeOfDayAndNotADuration() {
        let e = EtaInfo.printEta(job: job(progress: 0.6, eta: now.addingTimeInterval(1_800),
                                          confidence: "high"), now: now)
        let words = PrintActivityText.eta(e, now: now)
        XCTAssertTrue(words.hasPrefix("done "), words)
        XCTAssertTrue(words.contains(":"), "a time of day, not \(words)")
        XCTAssertFalse(words.contains("left"), "a duration is not what the user asked for: \(words)")
        XCTAssertFalse(words.contains("h "), "a duration is not what the user asked for: \(words)")
    }

    /// "done 04:04" on a long print reads as four o'clock this morning, which has gone.
    /// RED IF: `stamp` returns the bare clock for a finish on the next day.
    func testAFinishTomorrowCarriesPlusOne() {
        let cal = utc
        let eta = now.addingTimeInterval(20 * 3_600)
        XCTAssertFalse(cal.isDate(eta, inSameDayAs: now), "fixture must straddle midnight")
        let e = EtaInfo.printEta(job: job(progress: 0.1, eta: eta, confidence: "high"), now: now)
        XCTAssertEqual(PrintActivityText.eta(e, now: now, calendar: cal),
                       "done " + PrintActivityText.clock(eta, calendar: cal) + " +1")
    }

    func testAFinishLaterTodayCarriesNoWeekday() {
        let cal = utc
        let eta = now.addingTimeInterval(2 * 3_600)
        let e = EtaInfo.printEta(job: job(progress: 0.5, eta: eta, confidence: "high"), now: now)
        XCTAssertEqual(PrintActivityText.eta(e, now: now, calendar: cal),
                       "done " + PrintActivityText.clock(eta, calendar: cal))
    }

    func testEstimatingPrintsNoNumberInEitherSlot() {
        XCTAssertEqual(PrintActivityText.eta(.unknown, now: now), "estimating")
        XCTAssertEqual(PrintActivityText.etaCompact(.unknown), "--:--",
                       "the compact slot must not fall back to a made-up time")
    }

    // MARK: The app's own ETA slot inherits the refusals

    /// The printer's page and the printer list used to print `job.etaStr ?? weekdayTime(finish)`
    /// unconditionally, so the past-ETA bug was visible there too.
    func testTheAppsEtaSlotStopsShowingAFinishTimeThatHasGone() {
        let early = EtaInfo.etaSlot(job: job(progress: 0.005, eta: now.addingTimeInterval(-660)), now: now)
        XCTAssertEqual(early?.words, "Working it out")
        XCTAssertEqual(early?.labelled, false, "\"ETA Working it out\" reads like a fault in the app")

        let nearlyDone = EtaInfo.etaSlot(job: job(progress: 0.99, eta: now.addingTimeInterval(-60)), now: now)
        XCTAssertEqual(nearlyDone?.words, "Finishing")
        XCTAssertEqual(nearlyDone?.labelled, false)
    }

    func testTheAppsEtaSlotIsUnchangedInTheNormalCase() {
        let eta = now.addingTimeInterval(3_600)
        let slot = EtaInfo.etaSlot(job: job(progress: 0.5, eta: eta, confidence: "high"), now: now, calendar: utc)
        XCTAssertEqual(slot?.words, "10:20")
        XCTAssertEqual(slot?.labelled, true)
    }

    /// EVERY surface (the printer's page, the Printers list, Jobs and its "Everything done by" line) words the same
    /// instant with the same function, in the phone's own zone. The hub's pre-formatted string is in the hub's zone and
    /// is not used.
    /// RED IF: `etaSlot` hands back `job.etaStr` again.
    func testEverySurfaceWordsTheInstantNotTheHubsString() {
        var j = job(progress: 0.5, eta: now.addingTimeInterval(3_600), confidence: "high")
        j.etaStr = "Fri 04:04"
        XCTAssertEqual(EtaInfo.etaSlot(job: j, now: now, calendar: utc)?.words, "10:20")
    }

    /// And the hub's string must NOT survive the refusal: it is a formatting of the same bad number.
    func testTheHubsOwnWordingDoesNotSurviveThePastEtaRefusal() {
        var j = job(progress: 0.005, eta: now.addingTimeInterval(-660))
        j.etaStr = "Fri 04:04"
        XCTAssertEqual(EtaInfo.etaSlot(job: j, now: now)?.words, "Working it out")
    }

    /// THE REVIEWER WAS RIGHT THAT NOTHING PINNED THIS. The `etaSlot` and `printEta` tests above would all
    /// still pass with `PrinterStatusSection` and `PrinterRows` reverted to `job.etaStr ??
    /// Format.weekdayTime(eta.finish)`, which is the bug the user reported. Those two expressions are
    /// inside view bodies, so the only honest way to pin them is to read the source: a SwiftUI body cannot
    /// be invoked from a unit test and inspected.
    func testTheTwoScreensActuallyGoThroughTheSharedEtaFunction() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        let expectations: [(String, String)] = [
            ("PrinterPilot/Features/Detail/PrinterStatusSection.swift", "EtaInfo.etaSlot(job: job)?.words"),
            ("PrinterPilot/Features/Printers/PrinterRows.swift", "EtaInfo.etaSlot(job: job)"),
        ]
        for (path, call) in expectations {
            let url = root.appendingPathComponent(path)
            let source = try? String(contentsOf: url, encoding: .utf8)
            try XCTSkipIf(source == nil, "could not read \(url.path) -- this guard did not run")
            XCTAssertTrue(source!.contains(call), "\(path) no longer calls \(call)")
            XCTAssertFalse(source!.contains("Format.weekdayTime(eta.finish)"),
                           "\(path) prints the resolved finish time directly again, so a finish time "
                               + "that has already passed reaches the screen")
        }
    }

    // MARK: Which prints get a card

    func testOnlyARunningOrPausedPrinterGetsASnapshot() {
        let running = job(progress: 0.5, eta: now.addingTimeInterval(600), confidence: "high")
        XCTAssertNotNil(PrintActivityPlanner.snapshot(for: printer(state: .printing, job: running), now: now))
        XCTAssertNotNil(PrintActivityPlanner.snapshot(for: printer(state: .paused, job: running), now: now))
        XCTAssertNil(PrintActivityPlanner.snapshot(for: printer(state: .idle, job: nil), now: now))
        XCTAssertNil(PrintActivityPlanner.snapshot(for: printer(state: .complete, job: running), now: now))
        XCTAssertNil(PrintActivityPlanner.snapshot(for: printer(state: .offline, online: false, job: running), now: now),
                     "a printer that is not answering is not printing on the lock screen")
        XCTAssertNil(PrintActivityPlanner.snapshot(for: printer(state: .printing, job: nil), now: now),
                     "printing with no job is nothing to show")
    }

    func testAPerPrintActivityIsKeyedToItsOwnPrinter() {
        let a = PrintActivityPlanner.attributes(for: printer("u1"))
        XCTAssertEqual(a.printerId, "u1", "ActivityKit's identity for the card must be the printer")
        XCTAssertEqual(a.shape, .perPrint)
        XCTAssertEqual(PrintActivityPlanner.content(for: PrintActivityPlanner.snapshot(
            for: printer("u1", job: job(progress: 0.2, eta: now.addingTimeInterval(600), confidence: "high")),
            now: now)!, now: now).prints.count, 1, "a per-print card carries exactly one print")
    }

    func testAPrinterWithNoColourStillGetsASnapshot() {
        let s = PrintActivityPlanner.snapshot(for: printer(job: job(progress: 0.2, eta: nil),
                                                           colour: nil), now: now)
        XCTAssertEqual(s?.colourHex, "")
    }

    func testAPausedPrintSaysSoRatherThanLookingLikeAMovingOne() {
        let s = PrintActivityPlanner.snapshot(for: printer(state: .paused,
                                                           job: job(progress: 0.63, eta: nil)), now: now)!
        XCTAssertTrue(s.paused)
        XCTAssertEqual(PrintSurfaceText.headline(s), "Paused 63%",
                       "63% that is not moving reads exactly like 63% that is")
    }

    // MARK: The update throttle

    /// The hub streams progress continuously. Rounding to the display's own granularity means an
    /// unchanged-looking screen produces an EQUAL snapshot, which is what stops the Live Activity,
    /// the board file and `WidgetCenter` being rewritten several times a second for nothing.
    func testTwoTicksThatLookIdenticalProduceIdenticalSnapshots() {
        let eta = now.addingTimeInterval(3_600)
        let a = PrintActivityPlanner.snapshot(for: printer(job: job(progress: 0.6312, eta: eta,
                                                                    confidence: "high")), now: now)!
        let b = PrintActivityPlanner.snapshot(for: printer(job: job(progress: 0.6349,
                                                                    eta: eta.addingTimeInterval(11),
                                                                    confidence: "high")), now: now)!
        XCTAssertEqual(a, b, "a change no screen can draw must not count as a change")
    }

    func testAVisibleChangeStillCountsAsAChange() {
        let eta = now.addingTimeInterval(3_600)
        let a = PrintActivityPlanner.snapshot(for: printer(job: job(progress: 0.63, eta: eta,
                                                                    confidence: "high")), now: now)!
        let moved = PrintActivityPlanner.snapshot(for: printer(job: job(progress: 0.64, eta: eta,
                                                                        confidence: "high")), now: now)!
        XCTAssertNotEqual(a, moved, "one whole percent is visible and must refresh")
        let later = PrintActivityPlanner.snapshot(for: printer(job: job(progress: 0.63,
                                                                        eta: eta.addingTimeInterval(120),
                                                                        confidence: "high")), now: now)!
        XCTAssertNotEqual(a, later, "two minutes later is a different clock time and must refresh")
    }

    func testRoundingNeverPushesProgressOutsideZeroToOne() {
        XCTAssertEqual(PrintActivityPlanner.quantisedProgress(-0.5), 0)
        XCTAssertEqual(PrintActivityPlanner.quantisedProgress(1.7), 1)
        XCTAssertEqual(PrintActivityPlanner.quantisedProgress(0.996), 1)
    }

    // MARK: The fleet shape, which must work without a rewrite

    func testTheFleetCardCarriesEveryRunningPrintSoonestFirst() {
        let ps = [printer("slow", job: job(progress: 0.1, eta: now.addingTimeInterval(7_200), confidence: "high")),
                  printer("idle", state: .idle, job: nil),
                  printer("soon", job: job(progress: 0.9, eta: now.addingTimeInterval(300), confidence: "high"))]
        guard let content = PrintActivityPlanner.fleetContent(for: ps, now: now) else {
            return XCTFail("three printers, two printing, and no fleet card")
        }
        XCTAssertEqual(content.prints.map(\.printerId), ["soon", "slow"])
        XCTAssertEqual(PrintActivityPlanner.fleetAttributes.shape, .fleet)
    }

    /// A print with no estimate is not imminent, so it sorts after the ones that have one — but it
    /// is still carried, because dropping it would hide a running printer.
    func testAPrintWithNoEstimateSortsLastButIsStillCarried() {
        let ps = [printer("unknown", job: job(progress: 0.1, eta: nil)),
                  printer("known", job: job(progress: 0.5, eta: now.addingTimeInterval(600), confidence: "high"))]
        XCTAssertEqual(PrintActivityPlanner.fleetContent(for: ps, now: now)?.prints.map(\.printerId),
                       ["known", "unknown"])
    }

    func testTheFleetCardIsCappedAtWhatTheLockScreenCanDraw() {
        let ps = (0..<12).map { i in
            printer("p\(i)", job: job(progress: 0.1, eta: now.addingTimeInterval(Double(i) * 600), confidence: "high"))
        }
        XCTAssertEqual(PrintActivityPlanner.fleetContent(for: ps, now: now)?.prints.count,
                       PrintActivityShape.fleetRowLimit)
    }

    func testNothingRunningMeansNoFleetCardAtAll() {
        XCTAssertNil(PrintActivityPlanner.fleetContent(for: [printer(state: .idle, job: nil)], now: now),
                     "an empty card is worse than no card")
    }

    /// Both shapes carry the same payload, which is what makes the choice a constant rather than
    /// a rewrite.
    func testBothShapesCarryTheSamePayloadType() {
        let p = printer("sv08", job: job(progress: 0.5, eta: now.addingTimeInterval(600), confidence: "high"))
        let one = PrintActivityPlanner.content(for: PrintActivityPlanner.snapshot(for: p, now: now)!, now: now)
        let fleet = PrintActivityPlanner.fleetContent(for: [p], now: now)
        XCTAssertEqual(one.prints, fleet?.prints)
    }

    // MARK: How it ends

    func testEachTerminalPrinterStateMapsToSomethingTheCustomerCanRead() {
        XCTAssertEqual(PrintActivityPlanner.outcome(for: printer(state: .complete)), .finished)
        XCTAssertEqual(PrintActivityPlanner.outcome(for: printer(state: .error)), .failed)
        XCTAssertEqual(PrintActivityPlanner.outcome(for: printer(state: .cancelled)), .cancelled)
        XCTAssertNil(PrintActivityPlanner.outcome(for: printer(state: .printing)))
        XCTAssertNil(PrintActivityPlanner.outcome(for: printer(state: .offline)),
                     "offline is not an outcome the printer reported")
    }

    /// "failed at 100 %" is wrong, and a finished print sitting at 97 % looks broken.
    func testAFailureKeepsItsProgressAndAFinishIsPinnedToTheEnd() {
        let running = PrintActivityPlanner.snapshot(for: printer(job: job(progress: 0.34,
                                                                         eta: now.addingTimeInterval(900),
                                                                         confidence: "high")), now: now)!
        let failed = PrintActivityPlanner.ended(running, outcome: .failed)
        XCTAssertEqual(failed.outcome, .failed)
        XCTAssertEqual(failed.progress, 0.34, accuracy: 0.0001, "a failure stays where it stopped")
        XCTAssertNil(failed.eta.at, "a dead print has no finish time")
        XCTAssertEqual(PrintSurfaceText.headline(failed), "Failed")

        let done = PrintActivityPlanner.ended(running, outcome: .finished)
        XCTAssertEqual(done.progress, 1, accuracy: 0.0001)
        XCTAssertEqual(done.fileName, "bracket.gcode", "the terminal card still names the file")
    }

    func testEveryOutcomeTellsTheCustomerWhatToDo() {
        for outcome in [PrintActivityOutcome.finished, .failed, .cancelled, .lostTrack] {
            XCTAssertFalse(outcome.headline.isEmpty, "\(outcome) has no headline")
            XCTAssertFalse(outcome.detail.isEmpty, "\(outcome) says nothing about what to do")
        }
    }

    // MARK: The activity push token, which is NOT the device token

    /// The route exists on both doors. A Live Activity is most useful when the customer is out of
    /// the house, which is exactly when the hub is reached over the relay rather than on Wi-Fi.
    func testHandingOverAnActivityTokenIsOfferedOnEveryHubRoute() async throws {
        let mock = MockHub(ticking: false)
        try await mock.registerLiveActivity(printerId: "sv08", token: "ACTIVITYTOKEN")
        let recorded = await mock.liveActivityTokens["sv08"]
        XCTAssertEqual(recorded, "ACTIVITYTOKEN")
        // Through the protocol type, so a default in `extension HubAPI` cannot stand in for the client's own version.
        let api: HubAPI = mock
        try await api.registerLiveActivity(printerId: "sv08", token: "REISSUED", activityId: "ACT-1")
        let reissued = await mock.liveActivityTokens["sv08"]
        XCTAssertEqual(reissued, "REISSUED")
        try await api.registerLiveActivityStartToken("STARTTOKEN", device: "phone-1")
        let start = await mock.liveActivityStartToken
        XCTAssertEqual(start, "STARTTOKEN")

        for source in ["PrinterPilot/Hub/HubClient.swift", "PrinterPilot/Hub/RelayHubClient.swift"] {
            let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
                .deletingLastPathComponent().appendingPathComponent(source)
            let text = try? String(contentsOf: url, encoding: .utf8)
            try XCTSkipIf(text == nil, "could not read \(source) -- this guard did not run")
            XCTAssertTrue(text!.contains("/v1/live-activity-token"),
                          "\(source) cannot hand over an activity token, so the tile never updates")
            XCTAssertTrue(text!.contains("/v1/live-activity-start-token"),
                          "\(source) cannot hand over the push-to-start token, so the hub can never start a card")
            XCTAssertTrue(text!.contains("\"activity_id\": activityId"),
                          "\(source) does not send the card's id, so a reissued token resets its age on the hub")
        }
    }

    /// A hub that predates the route must not look like a failure: the card still runs and still
    /// updates while the app is open, which is what it did before the route existed. `HubAPI` has
    /// 60-odd requirements, so a conforming stub is not worth writing to check one default —
    /// this reads the default and the one call site instead, and is honest about being a source guard.
    func testAnOldHubRefusingTheRouteIsNotTreatedAsAnError() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        let client = try? String(contentsOf: root.appendingPathComponent("PrinterPilot/Hub/HubClient.swift"),
                                 encoding: .utf8)
        try XCTSkipIf(client == nil, "could not read HubClient.swift -- this guard did not run")
        XCTAssertTrue(client!.contains(
            "func registerLiveActivity(printerId: String, token: String) async throws { throw HubError.notFound }"),
            "an old hub must answer notFound rather than failing the conformance")

        let model = try? String(contentsOf: root.appendingPathComponent("PrinterPilot/Hub/AppModel.swift"),
                                encoding: .utf8)
        try XCTSkipIf(model == nil, "could not read AppModel.swift -- this guard did not run")
        XCTAssertTrue(model!.contains("catch HubError.notFound { return true }"),
                      "AppModel must treat notFound as handed over, or an old hub is asked again for ever")
        // ANY OTHER FAILURE IS OFFERED AGAIN. The hand-over used to swallow every error after marking the token sent,
        // so one failed post left the card unreachable by the hub for its whole life.
        XCTAssertTrue(model!.contains("catch { return false }"),
                      "a failed hand-over must report false so the controller offers it again on the next sync")
        let controller = try? String(contentsOf: root.appendingPathComponent("PrinterPilot/Hub/PrintActivityController.swift"),
                                     encoding: .utf8)
        try XCTSkipIf(controller == nil, "could not read PrintActivityController.swift -- this guard did not run")
        XCTAssertFalse(controller!.contains("sentTokens[key] = token\n        await handOverToken"),
                       "a token must not be marked sent before the hub has it")
        XCTAssertTrue(controller!.contains("await offerUnsent()\n        guard enabled"),
                      "every sync must offer the hub what it has not accepted yet")
    }

    // MARK: The hub's broadcast channel

    /// The card listens on the hub's channel, so the hub can update it with the app closed and no token handed back.
    func testTheChannelRoutesAreOfferedOnEveryHubRoute() async throws {
        let mock = MockHub(ticking: false)
        await mock.setLiveActivityChannel("Q2hhbm5lbA==")
        let api: HubAPI = mock
        let channel = try await api.liveActivityChannel()
        XCTAssertEqual(channel, "Q2hhbm5lbA==")
        let accepted = try await api.reportLiveActivityChannelCard(channelId: "Q2hhbm5lbA==", startedAt: nil)
        XCTAssertTrue(accepted)
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        for source in ["PrinterPilot/Hub/HubClient.swift", "PrinterPilot/Hub/RelayHubClient.swift"] {
            let text = try? String(contentsOf: root.appendingPathComponent(source), encoding: .utf8)
            try XCTSkipIf(text == nil, "could not read \(source) -- this guard did not run")
            XCTAssertTrue(text!.contains("/v1/live-activity-channel\""), "\(source) cannot ask for the channel")
            XCTAssertTrue(text!.contains("/v1/live-activity-channel-card"), "\(source) cannot confirm a card")
            XCTAssertTrue(text!.contains("LiveActivityChannelWire.startTokenBody"),
                          "\(source) does not tell the hub this app confirms its cards")
        }
    }

    func testTheChannelWireShapeMatchesTheHub() throws {
        XCTAssertEqual(LiveActivityChannelWire.channel(from: Data(#"{"ok":true,"channel_id":"Q2g="}"#.utf8)), "Q2g=")
        XCTAssertNil(LiveActivityChannelWire.channel(from: Data(#"{"ok":true,"channel_id":null}"#.utf8)))
        XCTAssertTrue(LiveActivityChannelWire.accepted(Data(#"{"ok":true}"#.utf8)))
        XCTAssertFalse(LiveActivityChannelWire.accepted(Data(#"{"ok":false}"#.utf8)))
        let start = LiveActivityChannelWire.startTokenBody("TOK", device: "phone-1")
        XCTAssertEqual(start["reports_channel_cards"] as? Bool, true)
        let card = LiveActivityChannelWire.cardBody("Q2g=", startedAt: Date(timeIntervalSince1970: 1_800_000_000))
        XCTAssertEqual(card["channel_id"] as? String, "Q2g=")
        XCTAssertEqual(card["started_at"] as? Double, 1_800_000_000)
        XCTAssertNil(LiveActivityChannelWire.cardBody("Q2g=", startedAt: nil)["started_at"])
    }

    /// The hub names the channel inside the card's content; an older hub does not, and must still decode.
    func testTheCardsChannelDecodesAndIsOptional() throws {
        let with = #"{"prints":[],"updatedAt":0,"channelId":"Q2g="}"#
        let without = #"{"prints":[],"updatedAt":0}"#
        let dec = JSONDecoder()
        XCTAssertEqual(try dec.decode(PrintActivityAttributes.ContentState.self, from: Data(with.utf8)).channelId, "Q2g=")
        XCTAssertNil(try dec.decode(PrintActivityAttributes.ContentState.self, from: Data(without.utf8)).channelId)
    }

    // MARK: The tap target

    func testATapOnTheActivityResolvesToThatPrintersPage() {
        guard let url = PrintActivityLink.url(printerId: "sv08-max") else { return XCTFail("no url") }
        guard case .success(.printer(let id)) = ImportURLPolicy.parse(url) else {
            return XCTFail("the app refuses its own Live Activity link: \(url)")
        }
        XCTAssertEqual(id, "sv08-max")
    }

    /// A printer id from a real hub is a serial, not a tidy slug, and refusing it would answer a
    /// tap on the customer's own notification with "that link isn't one PrinterPilot can open".
    func testAPrinterIdWithAwkwardCharactersIsStillAccepted() {
        guard case .success(let id) = ImportURLPolicy.validatedPrinterID("00M00A000000001:tool+1") else {
            return XCTFail("a real serial was refused")
        }
        XCTAssertEqual(id, "00M00A000000001:tool+1")
        XCTAssertEqual(ImportURLPolicy.validatedPrinterID("../../etc/passwd"), .failure(.badID))
        XCTAssertEqual(ImportURLPolicy.validatedPrinterID("a/b"), .failure(.badID))
    }
}

/// WHEN IT WILL FINISH, IN WORDS. The cases are the table every language shares
/// (`tests/fixtures/finish_time_cases.json`): midnight either side, the day after, month and year ends, ordinals, both
/// clock changes and several time zones.
final class FinishWordsTests: XCTestCase {
    private struct Table: Decodable {
        struct Case: Decodable {
            var name: String, tz: String, now: String, at: String, kind: String
            var text: String?, tight: String?
        }
        var cases: [Case]
    }

    private func calendar(_ tz: String) -> Calendar {
        var c = Calendar(identifier: .gregorian)
        c.timeZone = TimeZone(identifier: tz)!
        return c
    }

    private func date(_ s: String) -> Date { ISO8601DateFormatter().date(from: s)! }

    /// RED IF: the day is judged by hours rather than calendar day, the zone argument is ignored, an ordinal suffix is
    /// wrong (11th to 13th especially), or a day already gone is given "+1".
    func testTheSharedTableOfCases() throws {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("tests/fixtures/finish_time_cases.json")
        let table = try JSONDecoder().decode(Table.self, from: Data(contentsOf: url))
        XCTAssertGreaterThan(table.cases.count, 25)
        for c in table.cases {
            let cal = calendar(c.tz)
            XCTAssertEqual(FinishWords.text(date(c.at), now: date(c.now), calendar: cal), c.text, c.name)
            XCTAssertEqual(FinishWords.text(date(c.at), now: date(c.now), calendar: cal, tight: true), c.tight, c.name)
            XCTAssertEqual(FinishWords.isLaterDay(date(c.at), now: date(c.now), calendar: cal), c.kind == "later", c.name)
        }
    }

    private func job(_ at: String) -> Printer.Job {
        Printer.Job(file: "part.gcode", startedAt: nil, progress: 0.3, layer: nil, totalLayers: nil, etaAt: date(at))
    }

    /// Today and tomorrow are the fourth figure in the row; a later day leaves three figures and a line of its own.
    /// RED IF: `columns` keeps the column for a later day, or draws a line for today or tomorrow.
    func testALaterDayLeavesTheRowForItsOwnLine() {
        let now = date("2026-12-29T17:45:00Z"), cal = calendar("Europe/London")
        for (at, words) in [("2026-12-29T21:38:00Z", "21:38"), ("2026-12-30T21:38:00Z", "21:38 +1")] {
            let figures = PrintFigures.finish(job(at), now: now, calendar: cal)
            let shown = PrintFigures.columns(figures, greyed: false)
            XCTAssertEqual(shown.column?.value, words)
            XCTAssertEqual(shown.column?.label, "finishes")
            XCTAssertNil(shown.line)
        }
        let later = PrintFigures.finish(job("2026-12-31T21:38:00Z"), now: now, calendar: cal)
        XCTAssertNil(PrintFigures.columns(later, greyed: false).column)
        XCTAssertEqual(PrintFigures.columns(later, greyed: false).line, "Finishes Thursday 31st at 21:38")
    }

    /// RED IF: the stale or the unknown wording is lost when the finish moves to its own line.
    func testTheStaleAndUnknownWordsSurvive() {
        let now = date("2026-12-29T17:45:00Z"), cal = calendar("Europe/London")
        let later = PrintFigures.finish(job("2026-12-31T21:38:00Z"), now: now, calendar: cal)
        XCTAssertEqual(PrintFigures.columns(later, greyed: true).line, "Finishes Thursday 31st at 21:38, if still going")
        var unsure = job("2026-12-31T21:38:00Z")
        unsure.finishConfidence = "unknown"
        let shown = PrintFigures.columns(PrintFigures.finish(unsure, now: now, calendar: cal), greyed: false)
        XCTAssertNil(shown.line)
        XCTAssertEqual(shown.column?.label, "working it out")
    }

    /// The Island's compact region: one line today, two short ones on another day, never a bare time for it.
    /// RED IF: `etaIsland` returns the bare clock for another day.
    func testTheIslandNeverShowsABareTimeForAnotherDay() {
        let now = date("2026-12-29T17:45:00Z"), cal = calendar("Europe/London")
        func island(_ at: String, _ q: PrintEtaQuality = .exact) -> String {
            PrintActivityText.etaIsland(PrintEta(quality: q, at: date(at)), now: now, calendar: cal)
        }
        XCTAssertEqual(island("2026-12-29T21:38:00Z"), "21:38")
        XCTAssertEqual(island("2026-12-30T21:38:00Z"), "21:38\n+1")
        XCTAssertEqual(island("2026-12-30T21:38:00Z", .rough), "~21:38\n+1")
        XCTAssertEqual(island("2026-12-31T21:38:00Z"), "Thu 31st\n21:38")
    }

    /// RED IF: VoiceOver is left to read "+1" as "plus one".
    func testVoiceOverHearsTomorrow() {
        XCTAssertEqual(FinishWords.spoken("21:38 +1"), "21:38 tomorrow")
        XCTAssertEqual(FinishWords.spoken("21:38"), "21:38")
    }
}
