import SwiftUI
import XCTest
@testable import PrinterPilot

/// THE 15 NOVEMBER REDESIGN, PRINTERS HOME (phone-01, 13, 14, 22) and the logic under it. Each test names the mutation that
/// turns it red.
@MainActor
final class RedesignFreshnessTests: XCTestCase {
    /// ONE 20 s line. MUTANT: the old 10/30 pair.
    func testTwentySecondsIsTheOnlyLine() {
        XCTAssertEqual(Freshness.of(age: 3), .fresh)
        XCTAssertEqual(Freshness.of(age: 20), .fresh)
        XCTAssertEqual(Freshness.of(age: 20.5), .stale)
        XCTAssertEqual(Freshness.of(age: nil), .unknown)
    }

    /// The age is counted on the phone from the hub's time, corrected for the two clocks disagreeing.
    /// MUTANT: skew ignored (a Mac 60 s behind would make everything stale), or added instead of subtracted.
    func testAgeCorrectsForClockSkewAndTicks() {
        let heard = Date(timeIntervalSince1970: 1_000)
        // Phone is 60 s ahead of the Mac: at phone time 1_063 the news is 3 s old.
        XCTAssertEqual(Freshness.age(heardAt: heard, now: Date(timeIntervalSince1970: 1_063), skew: 60), 3)
        XCTAssertEqual(Freshness.age(heardAt: heard, now: Date(timeIntervalSince1970: 1_064), skew: 60), 4, "it keeps ticking")
        XCTAssertEqual(Freshness.updatedLine(3), "Updated just now")
        XCTAssertEqual(Freshness.updatedLine(20), "Updated just now")
        XCTAssertEqual(Freshness.updatedLine(35), "Not connecting · last heard 35 s ago")
        XCTAssertEqual(Freshness.words(240), "4 min")
    }

    private func overview(tone: String, headline: String, rows: [HubOverview.Row]) -> HubOverview {
        HubOverview(at: Date(), verdict: .init(tone: tone, headline: headline, detail: nil, firstPrinter: nil), printers: rows, cards: [])
    }

    /// The home card's one nozzle figure is the hub's `active` row. MUTANT: `nozzles.first` (a parked H3C rack nozzle).
    func testTheActiveNozzleIsShownAndAnOlderHubFallsBackToTheFirst() throws {
        let new = #"{"nozzles":[{"id":"tool0","current":36,"target":0,"active":false},{"id":"tool7","current":240,"target":240,"active":true}]}"#
        let old = #"{"nozzles":[{"id":"tool0","current":36,"target":0},{"id":"tool7","current":240,"target":240}]}"#
        XCTAssertEqual(try JSONDecoder().decode(Printer.Temps.self, from: Data(new.utf8)).activeNozzle?.current, 240)
        XCTAssertEqual(try JSONDecoder().decode(Printer.Temps.self, from: Data(old.utf8)).activeNozzle?.current, 36)
    }

    /// STALE WINS OVER FINE. MUTANT: the "fine" tone returned whatever the ages say.
    func testAFineVerdictBecomesCantTellWhenAPrinterIsStale() {
        let o = overview(tone: "fine", headline: "Both printers are fine",
                         rows: [.init(id: "a", name: "Sovol SV08 Max", group: "on_track", heardAt: nil),
                                .init(id: "b", name: "Snapmaker U1", group: "ready", heardAt: nil)])
        let fresh = VerdictLine.resolve(o, ages: ["a": 3, "b": 2], unreachable: false, receivedAt: nil)
        XCTAssertEqual(fresh.tone, .fine)
        XCTAssertEqual(fresh.headline, "Both printers are fine")
        XCTAssertEqual(fresh.updated, "Updated just now")
        XCTAssertEqual(VerdictLine.resolve(o, ages: ["a": 19, "b": 2], unreachable: false, receivedAt: nil).tone, .fine)
        let stale = VerdictLine.resolve(o, ages: ["a": 48, "b": 2], unreachable: false, receivedAt: nil)
        XCTAssertEqual(stale.tone, .unknown)
        XCTAssertEqual(stale.headline, "SV08 Max isn't connecting")
        XCTAssertEqual(stale.detail, "Last heard 48 s ago. U1 is up to date.")
        XCTAssertEqual(stale.firstPrinter, "a")
    }

    /// Four printers, long names. MUTANT: only the first named, the newest age, or "All 4 are fine".
    func testTheLineNamesWhoIsNotConnecting() {
        let names = ["Sovol SV08 Max", "Snapmaker U1", "Bambu H3C", "Bambu A1"]
        var o = overview(tone: "fine", headline: "All 4 printers are fine",
                         rows: names.map { .init(id: $0, name: $0, group: "ready", heardAt: nil) })
        o.thresholds = .init(amberS: 10, staleS: 30)          // an older hub: the app's 20 s still rules
        func line(_ ages: [TimeInterval]) -> VerdictLine {
            VerdictLine.resolve(o, ages: Dictionary(uniqueKeysWithValues: zip(names, ages.map { Optional($0) })),
                                unreachable: false, receivedAt: nil)
        }
        XCTAssertEqual(line([25, 1, 1, 1]).headline, "SV08 Max isn't connecting")
        XCTAssertEqual(line([35, 1, 1, 1]).detail, "Last heard 35 s ago. U1, H3C and A1 are up to date.")
        XCTAssertNil(line([35, 1, 1, 1]).updated)
        XCTAssertEqual(line([35, 1, 1, 50]).headline, "SV08 Max and A1 aren't connecting")
        XCTAssertEqual(line([35, 1, 1, 50]).detail, "U1 and H3C are up to date.", "two ages: each card says its own")
        XCTAssertEqual(line([35, 40, 45, 50]).headline, "None of your printers are connecting")
        XCTAssertNil(line([35, 40, 45, 50]).detail)
        // Three or more are counted, and named in the smaller line. MUTANT: the names back in the headline.
        XCTAssertEqual(line([35, 1, 45, 50]).headline, "3 printers aren't connecting")
        XCTAssertEqual(line([35, 1, 45, 50]).detail, "SV08 Max, H3C and A1. U1 is up to date.")
    }

    /// Never a green pill beside "Not connecting" or "Updating…". Amber and red ones stay. MUTANT: `behind` ignored.
    func testNoGreenPillWhileThePrinterIsNotConnecting() {
        var p = RedesignFixtures.printers()[1]
        p.alerts = []
        XCTAssertEqual(PrinterPageStatusRow.pill(p, overview: nil, behind: false)?.text, "On track")
        XCTAssertNil(PrinterPageStatusRow.pill(p, overview: nil, behind: true))
        p.state = .idle; p.job = nil
        XCTAssertEqual(PrinterPageStatusRow.pill(p, overview: nil, behind: false)?.text, "Ready")
        XCTAssertNil(PrinterPageStatusRow.pill(p, overview: nil, behind: true))
        p.state = .paused
        XCTAssertEqual(PrinterPageStatusRow.pill(p, overview: nil, behind: true)?.text, "Paused")
    }

    /// One printer in total is named, never "None of your printers". MUTANT: `counted.count > 1` dropped.
    func testOnePrinterThatIsOutIsNamed() {
        let o = overview(tone: "fine", headline: "Your printer is fine",
                         rows: [.init(id: "h", name: "Bambu H3C", group: "ready", heardAt: nil)])
        let l = VerdictLine.resolve(o, ages: ["h": 35], unreachable: false, receivedAt: nil)
        XCTAssertEqual(l.headline, "Bambu H3C isn't connecting")
        XCTAssertEqual(l.detail, "Last heard 35 s ago.")
    }

    /// Two printers, heard `quiet` s before the hub answered at `at`, the answer received then.
    private func answered(_ at: Date, quiet: [TimeInterval]) -> (OverviewState, HubOverview) {
        let rows = zip(["Sovol SV08 Max", "Snapmaker U1"], quiet).map {
            HubOverview.Row(id: $0.0, name: $0.0, group: "ready", heardAt: at.addingTimeInterval(-$0.1))
        }
        var o = overview(tone: "fine", headline: "Both printers are fine", rows: rows)
        o.at = at
        let s = OverviewState()
        s.apply(o, receivedAt: at, printers: [])
        return (s, o)
    }

    /// The phone's own delay is never a printer's. MUTANT: ages counted to `now` (all "not connecting" after an hour).
    func testReopeningAfterAnHourBlamesNoPrinterAndSaysUpdating() {
        let t0 = Date(timeIntervalSince1970: 1_000_000)
        let (s, o) = answered(t0, quiet: [3, 2])
        let later = t0.addingTimeInterval(3_600)
        s.noteAsked(at: later)
        let line = s.verdictLine(o, now: later.addingTimeInterval(2)) { $0.heardAt }
        XCTAssertEqual(line.headline, "Both printers are fine")
        XCTAssertEqual(line.updated, "Updating…")
        XCTAssertEqual(s.freshnessWords(heardAt: o.printers[0].heardAt, now: later).words, "Updating…")
        s.noteFailure(at: later.addingTimeInterval(5), road: s.road)
        XCTAssertEqual(s.verdictLine(o, now: later.addingTimeInterval(6)) { $0.heardAt }.tone, .offline)
    }

    /// 10 s polling and a 12 s old printer: 22 s by the phone's count, 12 at the answer. MUTANT: judged from `now`.
    func testAQuietSpellPlusTheWaitForThePollStaysUpdatedJustNow() {
        let t0 = Date(timeIntervalSince1970: 1_000_000)
        let (s, o) = answered(t0, quiet: [12, 1])
        let line = s.verdictLine(o, now: t0.addingTimeInterval(10)) { $0.heardAt }
        XCTAssertEqual(line.updated, "Updated just now")
        XCTAssertEqual(line.headline, "Both printers are fine")
    }

    /// MUTANT: the link state swallows a real outage, or a silent Mac sits on "Updating…" for the request's 15 minutes.
    func testASilentPrinterIsStillNamedAndASilentHubBecomesUnreachable() {
        let t0 = Date(timeIntervalSince1970: 1_000_000)
        let (s, o) = answered(t0, quiet: [35, 1])
        let line = s.verdictLine(o, now: t0.addingTimeInterval(5)) { $0.heardAt }
        XCTAssertEqual(line.headline, "SV08 Max isn't connecting")
        XCTAssertEqual(line.detail, "Last heard 40 s ago. U1 is up to date.")
        s.noteAsked(at: t0.addingTimeInterval(10))
        XCTAssertEqual(s.link(now: t0.addingTimeInterval(19)), .current)
        XCTAssertEqual(s.link(now: t0.addingTimeInterval(25)), .updating)
        XCTAssertEqual(s.link(now: t0.addingTimeInterval(31)), .unreachable)
        s.pause()
        XCTAssertEqual(s.link(now: t0.addingTimeInterval(31)), .updating)
    }

    // MARK: the Mac falls silent and the app changes roads

    private func pause(_ ms: UInt64 = 200) async { try? await Task.sleep(nanoseconds: ms * 1_000_000) }
    private func waiting(_ store: HubStore) async throws -> Date {
        for _ in 0..<100 where store.overviewState.waitingSince == nil { await pause(20) }
        return try XCTUnwrap(store.overviewState.waitingSince)
    }
    private func headline(_ store: HubStore, _ now: Date) throws -> String {
        HomeVerdictBanner.line(store: store, overview: try XCTUnwrap(store.overviewState.overview), now: now).headline
    }

    /// Home goes silent, the app changes to the relay, and the question it cancelled ends AFTER the relay's was asked. The relay
    /// is silent too. The warning comes 20 s after the FIRST unanswered question, whatever replaced it.
    /// MUTANT: a cancelled question, or the change of road, ends or restarts the wait ("Updating…" for minutes).
    func testAReplacedQuestionNeverPutsOffCantReachYourMac() async throws {
        let store = HubStore(), silent = MockHub(ticking: false, hangsForever: true)
        store.configure(hub: MockHub(ticking: false))
        await store.refresh()
        XCTAssertEqual(store.overviewState.link(now: Date()), .current)
        store.configure(hub: silent, sameHub: true)
        var question = Task { await store.refresh() }
        let since = try await waiting(store)
        for _ in 0..<3 {                                     // home -> relay -> home -> relay, each cancelling the last question
            await pause(50)
            let old = question
            question = Task {
                old.cancel()
                store.configure(hub: MockHub(ticking: false, hangsForever: true), sameHub: true)
                await store.refresh()
            }
            await old.value                                  // the old one has ended, late
            await pause(50)
            XCTAssertEqual(store.overviewState.waitingSince, since, "still the first unanswered question")
        }
        XCTAssertNotEqual(store.overviewState.link(now: since.addingTimeInterval(19)), .unreachable, "not before 20 s")
        XCTAssertEqual(store.overviewState.link(now: since.addingTimeInterval(21)), .unreachable)
        XCTAssertTrue(try headline(store, since.addingTimeInterval(21)).hasPrefix("Can't reach your Mac"))
        question.cancel()
    }

    /// A question cancelled with nothing in its place (a pull to refresh let go) does not end the wait either.
    func testACancelledQuestionAloneDoesNotEndTheWait() async throws {
        let store = HubStore()
        store.configure(hub: MockHub(ticking: false))
        await store.refresh()
        store.configure(hub: MockHub(ticking: false, hangsForever: true), sameHub: true)
        let question = Task { await store.refreshOverview() }
        let since = try await waiting(store)
        question.cancel()
        await question.value
        XCTAssertEqual(store.overviewState.link(now: since.addingTimeInterval(21)), .unreachable)
        store.stopStreaming()
        XCTAssertNil(store.overviewState.waitingSince, "leaving the app does end it")
    }

    /// The ordinary walk out of the house: home stops answering, the relay answers. No warning at any point, and "Updated just
    /// now" at once, though home's own questions are still out and then FAIL. MUTANT: take a late failure from the old road, or
    /// let home's unfinished overview hold back the relay's.
    func testAnOrdinaryChangeOfRoadNeverShowsTheWarning() async throws {
        let store = HubStore(), home = FailsLateHub(), relay = MockHub(ticking: false)
        store.configure(hub: relay)
        await store.refresh()
        store.configure(hub: home, sameHub: true)
        let list = Task { await store.refresh() }, overview = Task { await store.refreshOverview() }
        let since = try await waiting(store)
        await pause(50)
        store.configure(hub: relay, sameHub: true)
        XCTAssertEqual(store.overviewState.link(now: Date()), .current)
        XCTAssertNotEqual(store.overviewState.link(now: since.addingTimeInterval(15)), .unreachable)
        await store.refresh()
        let answered = try XCTUnwrap(store.overviewState.receivedAt)
        XCTAssertGreaterThan(answered, since, "the relay was asked for its overview though home's is still out")
        XCTAssertNil(store.overviewState.waitingSince)
        home.fail()
        await list.value
        await overview.value
        XCTAssertEqual(store.overviewState.link(now: Date()), .current, "home's late failure says nothing about the relay")
        XCTAssertFalse(try headline(store, Date()).hasPrefix("Can't reach"))
        let heard = try XCTUnwrap(store.overviewState.overview?.at)
        XCTAssertEqual(store.overviewState.freshnessWords(heardAt: heard, now: Date()).words, "Updated just now")
    }

    /// Home's answer comes AFTER the app has changed to the relay, whose own question is still out. It is older news: it must
    /// not replace what is on screen or end the wait, and it must not stop the next look. MUTANT: a late answer is taken.
    func testALateAnswerFromTheOldRoadIsNotTakenForTheNewRoads() async throws {
        let store = HubStore(), old = overview(tone: "fine", headline: "A1 is fine", rows: [.init(id: "a", name: "A1", group: "ready", heardAt: Date())])
        let home = FailsLateHub(late: old)
        let relay = FailsLateHub(late: overview(tone: "fine", headline: "B1 is fine", rows: [.init(id: "b", name: "B1", group: "ready", heardAt: Date())]))
        store.configure(hub: MockHub(ticking: false))
        await store.refresh()
        let before = store.printers.map(\.id)
        XCTAssertFalse(before.isEmpty)
        store.configure(hub: home, sameHub: true)
        let list = Task { await store.refresh() }, overview = Task { await store.refreshOverview() }
        let since = try await waiting(store)
        await pause(50)
        store.configure(hub: relay, sameHub: true)
        let next = Task { await store.refreshOverview() }
        await pause(50)
        home.answer()
        await list.value
        await overview.value
        XCTAssertEqual(store.printers.map(\.id), before, "home's late list is not taken")
        XCTAssertNotEqual(store.overviewState.overview, old, "nor its overview")
        XCTAssertEqual(store.overviewState.waitingSince, since, "the relay has not answered yet")
        XCTAssertEqual(store.overviewState.link(now: since.addingTimeInterval(21)), .unreachable)
        XCTAssertNotNil(store.overviewInFlight, "the relay's own question is still out")
        relay.answer()
        await next.value
        XCTAssertEqual(store.overviewState.overview?.printers.first?.id, "b", "the relay's answer is")
        XCTAssertNil(store.overviewInFlight, "and the next look can be asked")
        XCTAssertNil(store.overviewState.waitingSince)
    }

    /// The app is left with a question out, and that question fails as it comes back. No warning, and the next look is asked at
    /// once; a Mac that is really silent is still called unreachable 20 s later. MUTANT: leaving does not disown the question.
    func testAQuestionLeftOutWhenTheAppWasClosedShowsNoWarningOnReturn() async throws {
        let store = HubStore(), home = FailsLateHub()
        store.configure(hub: MockHub(ticking: false))
        await store.refresh()
        store.configure(hub: home, sameHub: true)
        let list = Task { await store.refresh() }, overview = Task { await store.refreshOverview() }
        _ = try await waiting(store)
        await pause(50)
        store.stopStreaming()                                // the app goes to the background
        home.fail()                                          // ...and as it wakes, the old questions fail
        await list.value
        await overview.value
        XCTAssertNotEqual(store.overviewState.link(now: Date()), .unreachable)
        XCTAssertNotEqual(store.overviewState.link(now: Date().addingTimeInterval(60)), .unreachable, "nothing has been asked since")
        XCTAssertNil(store.overviewInFlight)
        store.configure(hub: MockHub(ticking: false, hangsForever: true), sameHub: true)
        let silent = Task { await store.refreshOverview() }
        let since = try await waiting(store)
        XCTAssertNotEqual(store.overviewState.link(now: since.addingTimeInterval(19)), .unreachable)
        XCTAssertEqual(store.overviewState.link(now: since.addingTimeInterval(21)), .unreachable, "really silent: said after 20 s")
        silent.cancel()
    }

    /// "Needs you" keeps its headline and the detail names who is not connecting. MUTANT: the hub's detail sent through.
    func testNeedsYouAlsoNamesWhoIsNotConnecting() {
        let o = overview(tone: "needs", headline: "1 needs you: Bambu H3C paused, filament ran out",
                         rows: [.init(id: "h", name: "Bambu H3C", group: "needs_you", heardAt: nil),
                                .init(id: "s", name: "Sovol SV08 Max", group: "ready", heardAt: nil),
                                .init(id: "u", name: "Snapmaker U1", group: "ready", heardAt: nil)])
        let l = VerdictLine.resolve(o, ages: ["h": 1, "s": 35, "u": 1], unreachable: false, receivedAt: nil)
        XCTAssertEqual(l.headline, "1 needs you: Bambu H3C paused, filament ran out")
        XCTAssertEqual(l.detail, "The other one is fine. SV08 Max isn't connecting.")
    }

    /// A switched-off printer is not counted, so its old news never makes the line "can't tell" (settled question 2).
    func testAnOffPrinterDoesNotMakeTheLineStale() {
        let o = overview(tone: "fine", headline: "Your printer is fine",
                         rows: [.init(id: "a", name: "A", group: "ready", heardAt: nil), .init(id: "u", name: "U1", group: "off", heardAt: nil)])
        XCTAssertEqual(VerdictLine.resolve(o, ages: ["a": 1, "u": 9_999], unreachable: false, receivedAt: nil).tone, .fine)
    }

    /// The hub's "needs you" words are drawn as sent, with the app's own age. MUTANT: needs overridden by staleness.
    func testNeedsKeepsTheHubsWords() {
        var o = overview(tone: "needs", headline: "1 needs you: Bambu H3C paused, filament ran out",
                         rows: [.init(id: "h", name: "Bambu H3C", group: "needs_you", heardAt: nil)])
        o.verdict.detail = "The other 2 are fine"
        o.verdict.firstPrinter = "h"
        let l = VerdictLine.resolve(o, ages: ["h": 3], unreachable: false, receivedAt: nil)
        XCTAssertEqual(l.headline, "1 needs you: Bambu H3C paused, filament ran out")
        XCTAssertEqual(l.detail, "The other 2 are fine")
        XCTAssertEqual(l.firstPrinter, "h")
        XCTAssertEqual(l.updated, "Updated just now")
    }

    /// phone-14. MUTANT: unreachable ignored.
    func testUnreachableSaysWhatTimeItShows() {
        let o = overview(tone: "fine", headline: "All 3 printers are fine", rows: [])
        let l = VerdictLine.resolve(o, ages: [:], unreachable: true, receivedAt: Date(timeIntervalSince1970: 0),
                                    clock: { _ in "21:38" })
        XCTAssertEqual(l.tone, .offline)
        XCTAssertEqual(l.headline, "Can't reach your Mac. Showing 21:38.")
        XCTAssertEqual(l.detail, "Nothing here is live.")
    }

    /// The store reads a hub that cannot be reached as unreachable, and a success clears it.
    func testHubUnreachableFlipsOnFailureAndBack() {
        let s = OverviewState()
        let t0 = Date()
        XCTAssertFalse(s.hubUnreachable(now: t0, staleAfter: 30))
        s.noteFailure(at: t0, road: s.road)
        XCTAssertTrue(s.hubUnreachable(now: t0.addingTimeInterval(1), staleAfter: 30))
        s.noteSuccess(at: t0.addingTimeInterval(2))
        XCTAssertFalse(s.hubUnreachable(now: t0.addingTimeInterval(3), staleAfter: 30))
    }
}

@MainActor
final class RedesignCardActionTests: XCTestCase {
    private func card(_ actions: [String], confirm: String? = nil) -> OverviewCard {
        OverviewCard(id: "p|alert|a1", printerId: "p", printerName: "P", kind: "alert", severity: "check", title: "T",
                     alertId: "a1", buttons: actions.map { .init(action: $0, label: $0, confirm: confirm) })
    }

    /// EVERY ACTION IN THE CONTRACT IS HANDLED, and an unknown one is HIDDEN (never a dead button).
    /// MUTANT: drop a case from `CardAction.from`, or draw unknown actions.
    func testEveryContractActionIsHandledAndUnknownIsHidden() {
        let contract = ["pause", "resume", "stop", "load_filament", "open_camera", "skip_object", "its_fine", "dismiss", "clear",
                        "dealt_with", "restart", "restart_and_reheat", "restart_anyway", "plan_resume", "see_error", "find_again",
                        "check_notifications", "kill_switch_help",
                        // wave 3: the AMS damp strip's "I've dried it" and a reel strip's "Done" answer their one alert
                        "dried_it", "done"]
        XCTAssertEqual(Set(contract), CardAction.known)
        let c = card(contract + ["launch_rockets"])
        let drawn = CardAction.drawable(c)
        XCTAssertEqual(drawn.map(\.0.action), contract, "every known action drawn, in the hub's order; the unknown one gone")
    }

    /// The hub's actions as the hub itself lists them (hub/printerpilot_hub/overview.py ACTIONS) all map.
    func testItsFineAndDismissClearOnlyThatAlert() {
        let c = OverviewCard(id: "x", printerId: "p", printerName: "P", kind: "plate_empty", severity: "check", title: "T",
                             alertId: "plate-empty", buttons: [.init(action: "its_fine", label: "It's fine", args: ["alert_id": "plate-empty-2"])])
        XCTAssertEqual(CardAction.from(c.buttons[0], card: c), .clearOne(alertId: "plate-empty-2"), "args win over the card's id")
        let d = OverviewCard(id: "y", printerId: "p", printerName: "P", kind: "alert", severity: "idle", title: "T",
                             alertId: "hms-1", buttons: [.init(action: "dismiss", label: "Dismiss")])
        XCTAssertEqual(CardAction.from(d.buttons[0], card: d), .clearOne(alertId: "hms-1"))
    }

    /// STOP ALWAYS ASKS, even if the hub forgot its confirm; restart-anyway too. MUTANT: `asksFirst` reads only `confirm`.
    func testStopAndRestartAnywayAlwaysAskFirst() {
        let c = card(["stop", "restart_anyway", "pause"])
        let d = CardAction.drawable(c)
        XCTAssertTrue(CardAction.asksFirst(d[0].0, d[0].1))
        XCTAssertTrue(CardAction.asksFirst(d[1].0, d[1].1))
        XCTAssertFalse(CardAction.asksFirst(d[2].0, d[2].1), "Pause never asks")
        XCTAssertEqual(CardAction.restartAnyway.command?.action, "gcode", "restart goes through the existing G-code path")
    }

    /// The overview decodes the contract's JSON, and one bad card does not lose the rest.
    func testOverviewDecodesTheContractAndSurvivesABadCard() throws {
        let json = """
        {"at":"2025-10-26T21:42:07Z","thresholds":{"amber_s":10,"stale_s":30,"lost_s":120},
         "verdict":{"tone":"needs","headline":"1 needs you: Bambu H3C paused, filament ran out","detail":"The other 2 are fine","first_printer":"h3c"},
         "printers":[{"id":"h3c","name":"Bambu H3C","group":"needs_you","heard_at":"2025-10-26T21:42:04Z","stale":false,"rank":1,
           "short":"paused, filament ran out","cards":[{"id":"h3c|paused_runout|","printer_id":"h3c","printer_name":"Bambu H3C",
           "kind":"paused_runout","severity":"paused","title":"Bambu H3C paused: filament ran out","body":"Tray 2 ran out.",
           "at":null,"alert_id":null,"short":"paused, filament ran out",
           "buttons":[{"action":"load_filament","label":"Load filament","style":"primary"},{"action":"stop","label":"Stop","style":"danger","confirm":"Stop?","args":{"alert_id":"z","n":3}}]},
           {"bad":true}]}],
         "cards":[{"id":"hub|kill_switch|","printer_id":null,"printer_name":null,"kind":"kill_switch","severity":"info",
           "title":"Everything is paused by the kill switch","body":null,"at":null,"alert_id":null,"short":"",
           "buttons":[{"action":"kill_switch_help","label":"How to turn it back on","style":"primary"}]}]}
        """
        let o = try HubCoding.decode(HubOverview.self, from: Data(json.utf8))
        XCTAssertEqual(o.verdict.firstPrinter, "h3c")
        XCTAssertEqual(o.printers.first?.cards.count, 1, "the unreadable card is dropped, the good one kept")
        XCTAssertEqual(o.printers.first?.cards.first?.buttons[1].confirm, "Stop?")
        XCTAssertEqual(o.printers.first?.cards.first?.buttons[1].args, ["alert_id": "z"])
        XCTAssertNotNil(o.printers.first?.heardAt)
        XCTAssertNil(o.cards.first?.printerId)
    }

    /// a printer the hub restarted for you read "Needs you"; the hub now sends the pill's words and the alert's chip uses
    /// them. MUTATION: drop `pill` from the decoder, or `chipWords`' first branch, and this fails.
    func testARestartedPrinterSaysWhatTheHubDidNotNeedsYou() throws {
        let json = """
        {"id":"sv08|auto_restarted|n","printer_id":"sv08","printer_name":"SV08 Max","kind":"auto_restarted","severity":"fault",
         "title":"SV08 Max shut down and was restarted for you","short":"restarted for you",
         "pill":"Restarted for you · bed held at 65°C","buttons":[]}
        """
        let c = try HubCoding.decode(OverviewCard.self, from: Data(json.utf8))
        XCTAssertEqual(c.pill, "Restarted for you · bed held at 65°C")
        XCTAssertEqual(c.chipWords, "Restarted for you · bed held at 65°C")
        XCTAssertEqual(OverviewCard(id: "x", printerId: nil, printerName: nil, kind: "printer_shutdown", severity: "fault",
                                    title: "Shut down").chipWords, "Needs you", "an older hub without pill words")
    }

    /// `heard_at` and `pause_reason` decode on the printer, and an older hub's printer still decodes without them.
    func testPrinterCarriesHeardAtAndPauseReason() throws {
        var p = RedesignFixtures.printers()[0]
        let data = try HubCoding.makeEncoder().encode(p)
        let back = try HubCoding.decode(Printer.self, from: data)
        XCTAssertEqual(back.pauseReason?.isRunout, true)
        XCTAssertNotNil(back.heardAt)
        p.heardAt = nil; p.pauseReason = nil
        XCTAssertNil(try HubCoding.decode(Printer.self, from: HubCoding.makeEncoder().encode(p)).heardAt)
    }
}

/// A TAP ALWAYS ENDS AS DONE, REFUSED OR CAN'T TELL, and an unreachable hub sends nothing.
@MainActor
final class RedesignSendEndingTests: XCTestCase {
    private func model(_ hub: MockHub, printer: @escaping () -> Printer?, reload: @escaping () async -> Void = {}) -> PrinterCommandModel {
        let m = PrinterCommandModel(hub: hub, printerId: "sv08-max", printerProvider: printer, onChanged: reload)
        m.answerWithin = 0.6
        m.confirmPoll = 0.05
        return m
    }

    /// Done: the printer confirmed it. MUTANT: `.sent` taken as done without reading the printer back.
    func testDoneOnlyWhenThePrinterConfirms() async {
        let hub = MockHub(ticking: false)
        await hub.replacePrinters(RedesignFixtures.printers())
        var current = RedesignFixtures.printers()[1]
        let m = model(hub, printer: { current }, reload: { current = (try? await hub.printer(id: "sv08-max")) ?? current })
        await m.runTracked("pause")
        guard case .done(let text)? = m.ending else { return XCTFail("expected Done, got \(String(describing: m.ending))") }
        XCTAssertTrue(text.hasPrefix("Paused. The printer confirmed at "), text)
    }

    /// Can't tell: sent, but the printer never said so in time. Ask again RE-READS and never sends a second command.
    /// MUTANT: askAgain calls `runTracked` (a second send), or the timeout reports Done.
    func testCantTellThenAskAgainNeverResends() async {
        let hub = MockHub(ticking: false)
        await hub.replacePrinters(RedesignFixtures.printers())
        var shown = RedesignFixtures.printers()[1]          // still says printing: the printer "never answered"
        let m = model(hub, printer: { shown })
        await m.runTracked("pause")
        XCTAssertEqual(m.ending, SendEnding.cantTellFor("pause"))
        XCTAssertEqual(m.ending, .cantTell("Can't tell if it paused. No answer in 10 s."))
        let sentBefore = await hub.sentLog.count
        shown.state = .paused                                  // the printer now says it paused
        await m.askAgain()
        guard case .done? = m.ending else { return XCTFail("asking again re-reads the printer") }
        let sentAfter = await hub.sentLog.count
        XCTAssertEqual(sentBefore, 1)
        XCTAssertEqual(sentAfter, 1, "asking again never sends a second command")
    }

    /// Refused: the hub said no (the printer moved on). MUTANT: stateChanged reported as Can't tell.
    func testRefusedWhenThePrinterChangedState() async {
        let hub = MockHub(ticking: false)
        await hub.replacePrinters(RedesignFixtures.printers())
        var shown = RedesignFixtures.printers()[1]
        shown.state = .paused                                  // the screen is out of date: the hub says 409
        let m = model(hub, printer: { shown })
        await m.runTracked("pause")
        guard case .refused(let title, let reason)? = m.ending else { return XCTFail("expected Refused") }
        XCTAssertEqual(title, "Not paused. The printer refused.")
        XCTAssertTrue(reason.hasSuffix("Nothing changed."))
    }

    /// Not connected: NOTHING is sent and it says so. MUTANT: the reachability check removed.
    func testUnreachableHubSendsNothing() async {
        let hub = MockHub(ticking: false)
        await hub.replacePrinters(RedesignFixtures.printers())
        let m = model(hub, printer: { RedesignFixtures.printers()[1] })
        m.hubReachable = { false }
        await m.runTracked("pause")
        XCTAssertEqual(m.ending, .notConnected("Not connected. Pause was not sent."))
        let sent = await hub.sentLog.count
        XCTAssertEqual(sent, 0)
    }
}

@MainActor
final class RedesignHomeScreenTests: XCTestCase {
    private func home(_ app: AppModel) -> some View {
        RedesignFixtures.env(PrintersView(isActive: true), app)
    }

    /// phone-01: the verdict line, ONE card per printer, the H3C drawn as its needs-you card with its buttons.
    /// MUTANT: the old Needs-you strip drawn as well (a printer twice), or the card's buttons not drawn.
    func testHomeDrawsTheVerdictAndOneCardPerPrinter() async {
        let (app, _) = await RedesignFixtures.app(RedesignFixtures.printers())
        XCTAssertEqual(app.store.overviewState.overview?.verdict.tone, "needs")
        let found = await HostedUI.identifiers(in: home(app), size: CGSize(width: 393, height: 1400), wait: 1.5)
        let ids = HostedUI.ids(found)
        XCTAssertTrue(ids.contains("verdictLine-needs"), "\(ids)")
        // A paused printer is drawn as its printing card with the hub's card as a STRIP beneath it (robustness).
        XCTAssertTrue(ids.contains("pageActionCard-paused_runout"), "\(ids)")
        XCTAssertTrue(ids.contains("cardButton-load_filament"))
        // The strip does not repeat the print's own Resume / Stop (polish): they are on the printing card above it.
        XCTAssertFalse(ids.contains("cardButton-resume"), "the strip repeats Resume")
        XCTAssertFalse(ids.contains("cardButton-stop"), "the strip repeats Stop")
        XCTAssertTrue(ids.contains("homePrinting-sv08-max"))
        // A printing card carries a labelled way to them.
        // MUTANT: drop `controlsDoor` from HomePrintingCard.
        XCTAssertTrue(ids.contains("homeControls-sv08-max"), "\(ids)")
        // The model being printed is the card's door to "This print", and is findable by name.
        // MUTANT: drop `cardRender-` from HomePrintingCard's model picture.
        XCTAssertTrue(ids.contains("cardRender-sv08-max"), "\(ids)")
        XCTAssertTrue(ids.contains("homeIdle-u1"))
        XCTAssertTrue(ids.contains("printSomething-u1"))
        XCTAssertTrue(ids.contains("homePrinting-h3c"), "the paused H3C keeps its printing card; its card is a strip beneath")
        XCTAssertFalse(ids.contains("printerPageNeedsYou"))
        await RedesignFixtures.shot("phone-01-printers-home", home(app), wait: 1.5)
    }

    /// An old hub without /v1/overview: the app falls back to its own "Needs you". MUTANT: the fallback removed.
    func testAnOldHubFallsBackToTheAppsOwnNeedsYou() async {
        let (app, _) = await RedesignFixtures.app(RedesignFixtures.printers(), overview: false)
        XCTAssertTrue(app.store.overviewState.unsupported)
        let ids = HostedUI.ids(await HostedUI.identifiers(in: home(app), size: CGSize(width: 393, height: 1400), wait: 1.2))
        XCTAssertFalse(ids.contains { $0.hasPrefix("verdictLine") })
    }

    /// phone-13: a printer whose news is 48 s old greys and says so; the verdict names it.
    func testStaleNewsGreysTheCardAndTheLine() async {
        var ps = RedesignFixtures.printers()
        ps.removeFirst()                                         // SV08 + U1 only
        ps[0].heardAt = Date().addingTimeInterval(-48)
        let (app, _) = await RedesignFixtures.app(ps)
        let line = HomeVerdictBanner.line(store: app.store, overview: app.store.overviewState.overview!, now: Date())
        XCTAssertEqual(line.tone, .unknown)
        XCTAssertTrue(line.headline.hasPrefix("SV08 Max isn't connecting"), line.headline)
        await RedesignFixtures.shot("phone-13-state-stale", home(app), wait: 2.0)
    }

    /// One printing (SV08) and one idle (U1), both last heard `quiet` seconds ago.
    private func quietPair(_ quiet: TimeInterval) async -> (AppModel, Printer, Printer) {
        var ps = RedesignFixtures.printers().filter { $0.id != "h3c" }
        for i in ps.indices { ps[i].heardAt = Date().addingTimeInterval(-quiet) }
        let (app, _) = await RedesignFixtures.app(ps)
        return (app, app.store.printer(id: "sv08-max")!, app.store.printer(id: "u1")!)
    }

    /// The words sit on their own full-width line under the pill, wrapped as far as they need. MUTANTS: the words back in the
    /// row beside the pill; a line limit.
    func testTheStatusRowsWordsHaveTheirOwnFullLine() async throws {
        func found(_ quiet: TimeInterval, _ type: DynamicTypeSize) async -> [String: CGRect] {
            let (app, p, _) = await quietPair(quiet)
            let row = PrinterPageStatusRow(printer: p, store: app.store, route: .home).padding(.horizontal, 16)
                .environment(\.dynamicTypeSize, type)
            let all = await HostedUI.identifiers(in: RedesignFixtures.env(row, app), size: CGSize(width: 320, height: 800))
            return Dictionary(all.map { ($0.identifier, $0.frame) }, uniquingKeysWith: { $1 })
        }
        let fresh = await found(1, .large)
        let words = try XCTUnwrap(fresh["pageFreshness"]), pill = try XCTUnwrap(fresh["pagePill-On track"])
        XCTAssertEqual(words.width, 288, accuracy: 1)
        XCTAssertGreaterThanOrEqual(words.minY, pill.maxY)
        let stale = await found(48, .large)
        XCTAssertNil(stale["pagePill-On track"], "a green pill beside Not connecting")
        XCTAssertEqual(try XCTUnwrap(stale["pageFreshness"]).height, words.height, accuracy: 1, "one line at the ordinary size")
        // The largest accessibility size needs more than two lines, and gets them.
        let big = await found(48, .accessibility5), one = await found(1, .accessibility5)
        XCTAssertGreaterThan(try XCTUnwrap(big["pageFreshness"]).height, try XCTUnwrap(one["pageFreshness"]).height)
        let line = UIFontMetrics(forTextStyle: .caption1).scaledValue(for: 13, compatibleWith: .init(preferredContentSizeCategory: .accessibilityExtraExtraExtraLarge))
        XCTAssertGreaterThan(try XCTUnwrap(big["pageFreshness"]).height, line * 2.9)
    }

    /// An idle printer that has gone quiet never says "Ready". MUTANT: `notNow` returning nil.
    func testAQuietIdlePrinterSaysNotConnectingNotReady() async {
        for (quiet, ready) in [(1.0, true), (48.0, false)] {
            let (app, _, idle) = await quietPair(quiet)
            let words = HomeIdleRow.notNow(idle, store: app.store, now: Date())
            XCTAssertEqual(words == nil, ready)
            if !ready { XCTAssertTrue(words!.hasPrefix("Not connecting · last heard 4"), words!) }
            let ids = HostedUI.ids(await HostedUI.identifiers(in: home(app), size: CGSize(width: 393, height: 1400), wait: 1.5))
            XCTAssertEqual(ids.contains("idleReady-u1"), ready, "\(ids)")
            XCTAssertEqual(ids.contains("idleNotNow-u1"), !ready, "\(ids)")
        }
    }

    /// 320 points wide at an accessibility text size: the line at the top stays on the screen (`HostedUI` only reports what is
    /// wholly inside the window). MUTANT: "Updated just now" held at one line.
    func testTheTopLineFitsASmallScreenAtLargeText() async {
        let (app, _, _) = await quietPair(1)
        let banner = HomeVerdictBanner(store: app.store, overview: app.store.overviewState.overview!, onTap: { _ in }, onTryAgain: {}, onCheckConnection: {})
            .padding(.horizontal, 16).environment(\.dynamicTypeSize, .accessibility2)
        let ids = HostedUI.ids(await HostedUI.identifiers(in: banner, size: CGSize(width: 320, height: 800)))
        XCTAssertTrue(ids.contains("verdictLine-fine"), "\(ids)")
    }

    /// The four numbers shrink, then go two by two, rather than being cut short. MUTANT: one full-size row whatever the width.
    func testTheFourNumbersAreNeverCutShort() async {
        let stats = [("63%", "at 20:59"), ("2 h 14 m", "left at 20:59"), ("23:13", "if still going"), ("100° / 250°", "at 20:59")]
        func shape(_ width: CGFloat, _ type: DynamicTypeSize) async -> Set<String> {
            HostedUI.ids(await HostedUI.identifiers(in: RDStatRow(stats: stats).frame(width: width).environment(\.dynamicTypeSize, type)))
        }
        let wide = await shape(360, .large), small = await shape(256, .large), big = await shape(256, .accessibility2)
        XCTAssertEqual(wide, ["statRow-1"])
        XCTAssertTrue(small == ["statRow-0.9"] || small == ["statRow-0.8"], "\(small)")
        XCTAssertEqual(big, ["statGrid"])
    }

    /// phone-14: the hub cannot be reached. The line says so and what time the cards show.
    func testUnreachableHubShowsLastKnownWithTryAgain() async {
        let (app, hub) = await RedesignFixtures.app(RedesignFixtures.printers())
        await hub.setPrintersFailure(.transport("offline"))
        await app.store.refresh()
        XCTAssertTrue(app.store.overviewState.hubUnreachable(now: Date(), staleAfter: 30))
        let found = await HostedUI.identifiers(in: home(app), size: CGSize(width: 393, height: 1400), wait: 1.5)
        XCTAssertTrue(HostedUI.ids(found).contains("verdictLine-offline"))
        await RedesignFixtures.shot("phone-14-state-offline", home(app), wait: 1.5)
    }

    /// phone-22: a heater fault card offers Restart anyway, which asks first.
    func testHeaterFaultCardOffersRestartAnyway() async {
        var ps = RedesignFixtures.printers()
        ps[1].state = .error
        ps[1].job = nil
        ps[1].alerts = [.init(id: FlexString("klippy-shutdown"), at: Date(), level: .error,
                              text: "The bed heater was not heating as fast as it should.")]
        let (app, _) = await RedesignFixtures.app(ps)
        let ids = HostedUI.ids(await HostedUI.identifiers(in: home(app), size: CGSize(width: 393, height: 1400), wait: 1.5))
        XCTAssertTrue(ids.contains("actionCard-heater_fault"), "\(ids)")
        XCTAssertTrue(ids.contains("cardButton-restart_anyway"))
        await RedesignFixtures.shot("phone-22-heater-fault", home(app), wait: 1.5)
        await RedesignFixtures.shot("phone-22-heater-fault-sheet",
                                    HeaterRestartSheet(printerName: "Sovol SV08 Max", onApprove: {}, onLeave: {}),
                                    size: CGSize(width: 393, height: 480), wait: 0.4)
    }
}

/// A notifications notice never takes a printing printer's card away (UX sweep). End to end:
/// `SweepPrintersUITests.testPauseResumeLightAndStopOnThePrintingCard`. MUTATION: return true always and this goes red.
final class HomeCardChoiceTests: XCTestCase {
    /// MUTANT: return true for a printing printer again and the printing card (progress, finish) is replaced by the notice.
    func testNothingReplacesAPrintingCard_everySeverityIsBeside() {
        for s in ["info", "fault", "lost", "paused", "check", "idle"] {
            XCTAssertFalse(HomeCardChoice.overviewCardReplacesPrinter(severity: s, printing: true), s)
        }
    }
    /// An idle or broken printer still shows its card in place of its row, whatever the hub's `placement` says.
    func testAnIdlePrinterStillShowsItsCard() {
        for s in ["info", "fault", "lost", "paused", "check", "idle"] {
            XCTAssertTrue(HomeCardChoice.overviewCardReplacesPrinter(severity: s, printing: false), s)
        }
        let beside = OverviewCard(id: "a", printerId: "p", printerName: nil, kind: "alert", severity: "check", title: "t")
        XCTAssertTrue(HomeCardChoice.replacesPrinter(beside, printing: false))
        XCTAssertFalse(HomeCardChoice.replacesPrinter(beside, printing: true))
    }
}

/// ROBUSTNESS: the contract fields (all optional), and the pure rules that read them.
final class RobustnessContractTests: XCTestCase {
    private func printer(extra: String = "", job: String = "") throws -> Printer {
        let json = """
        {"id":"p","name":"P","family":"bambu","brand":"b","model":"m","shape":"bedslinger","tier":"control",
         "online":true,"state":"paused","capabilities":["pause","resume","stop","skip_objects"],
         "job":{"file":"a.3mf","progress":0.4\(job)}\(extra)}
        """
        return try HubCoding.decode(Printer.self, from: Data(json.utf8))
    }

    /// An old hub sends none of it: everything decodes, nothing is invented. MUTANT: make any new field required.
    func testAnOldHubsPrinterStillDecodes() throws {
        let p = try printer()
        XCTAssertNil(p.job?.paused); XCTAssertNil(p.job?.nextPause); XCTAssertNil(p.job?.skip)
        XCTAssertNil(p.job?.stage); XCTAssertNil(p.job?.finishConfidence); XCTAssertNil(p.plate)
        XCTAssertNil(PauseWords.line(p)); XCTAssertNil(PrintCardStage.words(p.job!, state: .paused))
    }

    func testTheNewFieldsDecode() throws {
        let p = try printer(extra: ",\"plate\":{\"state\":\"occupied\",\"file\":\"x.3mf\"}",
                            job: ",\"stage\":\"Heating the bed\",\"finish_confidence\":\"unknown\",\"skip\":{\"available\":false,\"reason\":\"Started on the printer\"},\"paused\":{\"kind\":\"colour_change\",\"nozzle_hot\":false,\"bed_hot\":false,\"since\":\"2025-11-23T10:00:00Z\"},\"next_pause\":{\"label\":\"Colour change\",\"at\":\"2025-11-23T22:30:00Z\",\"text\":\"It comes about 22:30\"}")
        XCTAssertEqual(p.job?.stage, "Heating the bed")
        XCTAssertEqual(p.job?.finishConfidence, "unknown")
        XCTAssertEqual(p.job?.skip, Printer.SkipRule(available: false, reason: "Started on the printer"))
        XCTAssertEqual(p.job?.paused?.kind, "colour_change")
        XCTAssertTrue(p.job?.paused?.allCold == true)
        XCTAssertEqual(p.job?.nextPause?.text, "It comes about 22:30")
        XCTAssertTrue(p.plate?.isOccupied == true)
    }

    /// A present-but-malformed `job.skip` is nil (the old rule applies), not available=false with no reason, and the job survives.
    /// MUTANT: default `available` to false in SkipRule.init(from:), or drop the decodeIfPresent overload.
    func testAMalformedSkipRuleIsNilNotUnavailable() throws {
        for bad in ["\"yes\"", "{}", "{\"available\":\"no\"}", "{\"available\":null,\"reason\":\"x\"}", "[1]"] {
            let p = try printer(job: ",\"skip\":\(bad)")
            XCTAssertNil(p.job?.skip, bad); XCTAssertEqual(p.job?.file, "a.3mf", bad)
            XCTAssertTrue(ControlLogic.offersSkip(p) == ControlLogic.offersSkip(try printer()), bad)
        }
        let ok = try printer(job: ",\"skip\":{\"available\":true}")
        XCTAssertEqual(ok.job?.skip, Printer.SkipRule(available: true))
    }

    /// A wrongly-typed new field never costs the printer. MUTANT: use try instead of try? in Plate decoding.
    func testAMalformedPlateCostsOnlyThePlate() throws {
        let p = try printer(extra: ",\"plate\":\"occupied\"")
        XCTAssertNil(p.plate); XCTAssertEqual(p.id, "p")
    }

    /// `job.skip` is the ONE rule on both screens, and an unavailable one carries the hub's reason.
    /// MUTANT: ignore job.skip in ControlLogic.offersSkip, or let LiveControlsLogic keep its own rule.
    func testSkipFollowsTheHubsOneRule() throws {
        var p = try printer(); p.state = .printing
        XCTAssertTrue(ControlLogic.offersSkip(p), "no rule: the old Bambu rule")
        p.job?.skip = .init(available: false, reason: "This print was started from the printer's own screen")
        XCTAssertFalse(ControlLogic.offersSkip(p))
        XCTAssertFalse(LiveControlsLogic.offersSkip(p), "the live panel agrees with the page")
        XCTAssertEqual(ControlLogic.skipUnavailableReason(p), "This print was started from the printer's own screen")
        p.job?.skip = .init(available: true)
        XCTAssertTrue(ControlLogic.offersSkip(p)); XCTAssertTrue(LiveControlsLogic.offersSkip(p))
        XCTAssertNil(ControlLogic.skipUnavailableReason(p))
    }

    /// MUTANT: drop the unknown check in printEta, and a 1 h test cut with a 23 h header shows a confident clock time.
    func testUnknownFinishConfidenceDrawsNoFinishTime() throws {
        var p = try printer(job: ",\"eta_at\":\"2099-01-01T00:00:00Z\",\"remaining_s\":82000"); p.state = .printing
        XCTAssertNotEqual(EtaInfo.printEta(job: p.job!).quality, .estimating)
        p.job?.finishConfidence = "unknown"
        XCTAssertEqual(EtaInfo.printEta(job: p.job!).quality, .estimating)
        XCTAssertEqual(PrintFigures.finish(p.job), .init(left: "–", finishes: "–", unknown: true))
        XCTAssertEqual(EtaInfo.etaSlot(job: p.job!)?.words, "Working it out")
    }

    func testStageShowsAtTheStartAndInAPauseOnly() throws {
        var p = try printer(job: ",\"stage\":\"Auto bed levelling\",\"layer\":0"); p.state = .printing
        p.job?.progress = 0
        XCTAssertEqual(PrintCardStage.words(p.job!, state: .printing), "Auto bed levelling")
        p.job?.progress = 0.4; p.job?.layer = 200
        XCTAssertNil(PrintCardStage.words(p.job!, state: .printing), "mid-print the layer count says it")
        XCTAssertEqual(PrintCardStage.words(p.job!, state: .paused), "Auto bed levelling")
    }

    func testPausedWordsNameTheTimeAndTheHeat() throws {
        let p = try printer(job: ",\"paused\":{\"kind\":\"colour_change\",\"nozzle_hot\":false,\"bed_hot\":false,\"since\":\"2025-11-23T10:00:00Z\"}")
        let now = ISO8601DateFormatter().date(from: "2025-11-23T13:00:00Z")!
        XCTAssertEqual(PauseWords.line(p, now: now), "Paused 3 h · nozzle cold, bed off")
        XCTAssertEqual(PauseWords.reason(p.job?.paused), "Paused for a colour change")
        XCTAssertTrue(PauseWords.allCold(p))
    }

    /// A stage that only repeats "Paused: ..." is not drawn; a real stage still is. MUTANT: return the stage whatever it says.
    func testAPausedStageThatOnlySaysPausedIsDropped() throws {
        let a = try printer(job: ",\"stage\":\"Paused: filament ran out\"")
        XCTAssertNil(PrintCardStage.words(a.job!, state: .paused))
        let b = try printer(job: ",\"stage\":\"Auto bed levelling\"")
        XCTAssertEqual(PrintCardStage.words(b.job!, state: .paused), "Auto bed levelling")
    }

    /// MUTANT: show the Print card whenever the printer can stop.
    func testTheIdleBambuHasNoEmptyPrintCard() throws {
        let idle = try printer().self
        var b = idle; b.state = .idle; b.family = .bambu
        XCTAssertFalse(PrintControlsCard.offersAnything(b))
        b.state = .printing
        XCTAssertTrue(PrintControlsCard.offersAnything(b))
    }

    /// The pause reason is said once: a hub card carrying it hides the line; a card that only says "waiting for you" does not.
    /// MUTANT: return the reason whatever the cards say, or hide it for any card.
    func testThePauseReasonIsNotRepeatedByACardThatSaysIt() {
        let pause = Printer.JobPause(kind: "colour_change", text: "Paused for the planned colour change at layer 410.")
        XCTAssertNil(PauseWords.reasonNotRepeated(pause, cardTexts: ["SV08 Max is paused", "Paused for the planned colour change."]))
        XCTAssertNil(PauseWords.reasonNotRepeated(pause, cardTexts: [nil, "PAUSED for the planned colour change at layer 410"]))
        XCTAssertEqual(PauseWords.reasonNotRepeated(pause, cardTexts: ["Snapmaker U1 is paused", "Paused, waiting for you."]),
                       "Paused for the planned colour change at layer 410.")
        XCTAssertEqual(PauseWords.reasonNotRepeated(pause, cardTexts: []), "Paused for the planned colour change at layer 410.")
        XCTAssertNil(PauseWords.reasonNotRepeated(nil, cardTexts: ["x"]))
    }

    /// An UNKNOWN heater is never called cold. MUTANT: treat nil as false in allCold.
    func testAnUnknownHeaterIsNotCold() {
        XCTAssertFalse(Printer.JobPause(nozzleHot: false, bedHot: nil).allCold)
        XCTAssertFalse(Printer.JobPause(nozzleHot: true, bedHot: false).allCold)
        XCTAssertTrue(Printer.JobPause(nozzleHot: false, bedHot: false).allCold)
    }

    /// Paused with both heaters off: "Check before resuming" leads, Resume steps back to normal. Warm: untouched.
    /// MUTANT: remove the allCold branch in CardAction.drawable(_:printer:).
    func testColdPauseLeadsWithCheckBeforeResuming() throws {
        let card = OverviewCard(id: "c", printerId: "p", printerName: "P", kind: "paused", severity: "paused", title: "Paused",
                                buttons: [.init(action: "resume", label: "Resume", style: "primary"), .init(action: "stop", label: "Stop", style: "danger")])
        var p = try printer(job: ",\"paused\":{\"nozzle_hot\":false,\"bed_hot\":false}")
        let cold = CardAction.drawable(card, printer: p)
        XCTAssertEqual(cold.map { $0.0.action }, ["plan_resume", "resume", "stop"])
        XCTAssertEqual(cold[0].0.style, "primary"); XCTAssertEqual(cold[1].0.style, "normal")
        p.job?.paused?.bedHot = true
        XCTAssertEqual(CardAction.drawable(card, printer: p).map { $0.0.style }, ["primary", "danger"])
    }

    /// Buttons the printer cannot honour are not drawn; a printer with no capabilities loaded filters nothing.
    /// MUTANT: drop the capability filter.
    func testCardButtonsHonourCapabilities() throws {
        let card = OverviewCard(id: "c", printerId: "p", printerName: "P", kind: "paused", severity: "paused", title: "Paused",
                                buttons: [.init(action: "resume", label: "Resume"), .init(action: "stop", label: "Stop"), .init(action: "dismiss", label: "Dismiss")])
        var p = try printer(); p.state = .printing
        p.capabilities = ["pause"]
        XCTAssertEqual(CardAction.drawable(card, printer: p).map { $0.0.action }, ["dismiss"])
        p.capabilities = []
        XCTAssertEqual(CardAction.drawable(card, printer: p).count, 3)
    }

    /// A strip under the printing card does not repeat the print's own Pause / Resume / Stop (the Mac's strips drop them too),
    /// and keeps "Check before resuming" and everything else. MUTANT: drop the beneathPrintingCard filter.
    func testAStripBeneathThePrintingCardDropsPauseResumeStop() throws {
        let card = OverviewCard(id: "c", printerId: "p", printerName: "P", kind: "paused", severity: "paused", title: "Paused",
                                buttons: [.init(action: "resume", label: "Resume", style: "primary"), .init(action: "open_camera", label: "Open camera"),
                                          .init(action: "stop", label: "Stop", style: "danger")])
        let p = try printer(job: ",\"paused\":{\"nozzle_hot\":false,\"bed_hot\":false}")
        XCTAssertEqual(CardAction.drawable(card, printer: p, beneathPrintingCard: true).map { $0.0.action }, ["plan_resume", "open_camera"])
        XCTAssertEqual(CardAction.drawable(card, printer: p).map { $0.0.action }, ["plan_resume", "resume", "open_camera", "stop"])
    }

    /// The "plate looks empty" check keeps Pause and Stop even as a strip under the printing card (the warning carries them;
    /// user.safe.empty-plate-pause-stop). MUTANT: drop the check exemption from the beneathPrintingCard filter.
    func testACheckStripBeneathThePrintingCardKeepsItsPauseAndStop() throws {
        let card = OverviewCard(id: "c", printerId: "p", printerName: "P", kind: "plate_empty", severity: "check",
                                title: "Nothing seems to be on the plate",
                                buttons: [.init(action: "pause", label: "Pause", style: "primary"),
                                          .init(action: "stop", label: "Stop print", style: "danger"),
                                          .init(action: "open_camera", label: "Open camera"),
                                          .init(action: "its_fine", label: "It's fine", args: ["alert_id": "plate-empty"])])
        var p = try printer(); p.state = .printing
        XCTAssertEqual(CardAction.drawable(card, printer: p, beneathPrintingCard: true).map { $0.0.action },
                       ["pause", "stop", "open_camera", "its_fine"])
    }

    func testNextPauseWords() {
        let now = ISO8601DateFormatter().date(from: "2025-11-23T20:00:00Z")!
        let np = Printer.NextPause(label: "Colour change", at: now.addingTimeInterval(7200))
        XCTAssertNotNil(NextPauseWords.line(np, now: now)); XCTAssertTrue(NextPauseWords.line(np, now: now)!.hasPrefix("Colour change at about"))
        XCTAssertEqual(NextPauseWords.line(.init(at: now.addingTimeInterval(60), text: "Hub words"), now: now), "Hub words")
        XCTAssertNil(NextPauseWords.line(.init(label: "x", at: now.addingTimeInterval(-3600)), now: now), "a pause that has gone by is not ahead")
        XCTAssertNil(NextPauseWords.line(nil, now: now))
        XCTAssertTrue(NextPauseWords.short(np, now: now)!.hasPrefix("Colour change ~"))
    }

    func testDoneNeedsTheHandAndTheButtonSaysWhat() throws {
        var p = try printer(); p.state = .complete
        p.plate = .init(state: "occupied")
        XCTAssertTrue(DoneState.isDone(p, row: nil))
        XCTAssertTrue(DoneState.isDone(p, row: .init(id: "p", name: "P", group: "done", heardAt: nil)))
        p.plate = .init(state: "clear")
        XCTAssertFalse(DoneState.isDone(p, row: nil), "plate clear: Ready")
        p.plate = nil
        XCTAssertFalse(DoneState.isDone(p, row: nil), "an old hub says nothing about the plate: Ready, as before")
        p.state = .printing; p.plate = .init(state: "occupied")
        XCTAssertFalse(DoneState.isDone(p, row: nil), "never while printing")
        XCTAssertEqual(DoneState.notUpdatedWords(HubError.notFound), "Your Mac needs updating before it can do this. Nothing changed.")
    }

    /// "pla PLA" never again, and a multi-colour print says how many colours.
    func testSubtitleSaysTheReelOnceAndCountsColours() throws {
        let one = Printer.Material(slot: FlexString("0"), tool: 0, colourHex: "#fff", type: "PLA", name: "pla", remainingPct: nil, active: true)
        XCTAssertEqual(PrintSubtitle.reel(one), "pla")
        let generic = Printer.Material(slot: FlexString("0"), tool: 0, colourHex: "#fff", type: "PLA", name: "Generic PLA", remainingPct: nil, active: true)
        XCTAssertEqual(PrintSubtitle.reel(generic), "Generic PLA")
        let silk = Printer.Material(slot: FlexString("0"), tool: 0, colourHex: "#fff", type: "PLA", name: "Silk Gold", remainingPct: nil, active: true)
        XCTAssertEqual(PrintSubtitle.reel(silk), "Silk Gold PLA")
        var p = try printer(); p.state = .printing
        p.job?.toolsUsed = [0, 2, 3]
        p.materials = [0, 2, 3].map { Printer.Material(slot: FlexString("\($0)"), tool: $0, colourHex: "#\($0)\($0)\($0)", type: "PLA", name: "Generic PLA", remainingPct: nil, active: false) }
        XCTAssertEqual(PrintSubtitle.material(p), "3 colours")
        p.job?.toolsUsed = [0]
        XCTAssertEqual(PrintSubtitle.material(p), "Generic PLA")
    }

    /// Hatched dots and hidden percentages only when the hub SAYS so. MUTANT: treat nil as unconfirmed.
    func testReelHonestyOnlyWhenTheHubSaysSo() {
        var m = Printer.Material(slot: FlexString("1"), tool: nil, colourHex: "#fff", type: "PLA", name: nil, remainingPct: 80, active: false)
        XCTAssertFalse(m.colourIsTypedIn); XCTAssertEqual(m.shownRemainingPct, 80)
        m.colourConfirmed = false; m.remainingKnown = false
        XCTAssertTrue(m.colourIsTypedIn); XCTAssertNil(m.shownRemainingPct)
        m.colourConfirmed = true; m.remainingKnown = true
        XCTAssertFalse(m.colourIsTypedIn); XCTAssertEqual(m.shownRemainingPct, 80)
    }

    /// The Lock Screen's paused line gives the reason, not a finish time that stopped being true. MUTANT: ignore pauseNote.
    func testLockScreenPausedShowsTheReason() {
        var s = PrintSnapshot(printerId: "p", printerName: "P", colourHex: "", fileName: "f", progress: 0.4, layer: nil, totalLayers: nil,
                              eta: PrintEta(quality: .exact, at: Date().addingTimeInterval(3600)), stateLabel: "Paused", outcome: nil)
        XCTAssertTrue(PrintSurfaceText.whenDone(s, now: Date()).hasPrefix("done"), "no reason from the hub: as before")
        s.pauseNote = "Paused for a colour change · nozzle cold, bed off"
        XCTAssertEqual(PrintSurfaceText.whenDone(s, now: Date()), "Paused for a colour change · nozzle cold, bed off")
        s.stateLabel = "Printing"; s.nextPauseNote = "Colour change ~22:30"
        XCTAssertTrue(PrintSurfaceText.whenDone(s, now: Date()).hasSuffix("· Colour change ~22:30"))
    }

    /// Camera back-off: 2 s doubling to 60 s. MUTANT: a constant delay.
    func testCameraBackoffDoublesAndStopsAtSixty() {
        XCTAssertEqual(CameraBackoff.delay(afterFailures: 1), 2)
        XCTAssertEqual(CameraBackoff.delay(afterFailures: 2), 4)
        XCTAssertEqual(CameraBackoff.delay(afterFailures: 5), 32)
        XCTAssertEqual(CameraBackoff.delay(afterFailures: 6), 60)
        XCTAssertEqual(CameraBackoff.delay(afterFailures: 500), 60)
    }
}

/// Holds the two questions the home screen asks until told how they end, whether or not they were cancelled.
private final class FailsLateHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    private let lock = NSLock()
    private var ended = false, works = false
    private let late: HubOverview?
    init(late: HubOverview? = nil) { self.late = late }
    func fail() { lock.withLock { ended = true } }
    /// An empty list and the `late` overview.
    func answer() { lock.withLock { ended = true; works = true } }
    private func hold() async throws {
        // Not `Task.sleep`: it returns at once in a cancelled task, and this must go on holding.
        while !lock.withLock({ ended }) { await withCheckedContinuation { c in DispatchQueue.global().asyncAfter(deadline: .now() + 0.01) { c.resume() } } }
        if lock.withLock({ works }) { return }
        throw HubError.transport("The connection was lost.")
    }
    func printers() async throws -> [Printer] { try await hold(); return [] }
    func overview() async throws -> HubOverview { try await hold(); guard let late else { throw HubError.notFound }; return late }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { Catalogue(brands: []) }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
    func imageData(urlString: String) async throws -> Data { Data() }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func health() async throws -> HubHealth { throw HubError.notFound }
}
