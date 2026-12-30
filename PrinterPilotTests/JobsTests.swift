import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// The Jobs tab: the queue and the history as one timeline through now.
final class JobsTests: XCTestCase {
    private let now = Date(timeIntervalSince1970: 1_790_000_000)
    private var printers: [Printer] { MockHub.fixturePrinters(now: now) }
    private func printer(_ id: String) -> Printer { printers.first { $0.id == id }! }

    private func run(_ id: String, _ state: String, ago: TimeInterval, file: String = "Owl_Nightlight_SV08Max.gcode",
                     on printerId: String? = "sv08-max") -> PrintRun {
        PrintRun(printId: id, file: file, startedAt: now.addingTimeInterval(-ago), endedAt: state == "in_progress" ? nil : now,
                 durationS: 600, state: state, frames: 1, hasVideo: false, flags: [], segments: [], printerId: printerId)
    }

    // MARK: What a print is called

    /// MUTATION: make `PrintName.of` return the stem as the title whatever it is (drop the `looksLikeSettings` branch).
    /// The A1's settings-named file then becomes the title again and this goes red.
    func testASettingsNamedFileIsNeverTheTitleAndItsSettingsGoUnderneath() {
        let n = PrintName.of(file: "0.15mm layer, 1 walls, 19% infill.3mf")
        XCTAssertEqual(n.title, PrintName.unnamed)
        XCTAssertEqual(n.detail, "0.15mm layer, 1 walls, 19% infill")
        // The Bambu cache's "1_" plate prefix is not part of the settings.
        XCTAssertEqual(PrintName.of(file: "/cache/1_0.2mm layer, 2 walls, 15% infill.gcode.3mf").detail,
                       "0.2mm layer, 2 walls, 15% infill")
    }

    /// MUTATION: ignore `displayName` (always derive from `file`). The hub's real name is then lost and this goes red.
    func testTheHubsRealNameWinsAndTheSettingsStayUnderIt() {
        let n = PrintName.of(file: "0.15mm layer, 1 walls, 19% infill.3mf",
                             displayName: "Twisty Narwhal Bun Buns", displayDetail: "0.15mm layer, 1 walls, 19% infill")
        XCTAssertEqual(n.title, "Twisty Narwhal Bun Buns")
        XCTAssertEqual(n.detail, "0.15mm layer, 1 walls, 19% infill")
    }

    /// MUTATION: widen `looksLikeSettings` to anything containing "mm" or "%". A real name he chose would then be
    /// replaced, and this goes red.
    func testARealFileNameIsCleanedNotReplaced() {
        for f in ["Macaroon_fidget-U1-9up.gcode", "16x_Wyverns_60pct_SV08Max.gcode", "275pct_Borealis_PLA_0.2_1d3h50m.gcode",
                  "Original Visors - 90% Scale (Kids).3mf", "Sovol SV08 MAX_Owl_raft_PLA_0.2_3d7h4m.gcode"] {
            let n = PrintName.of(file: f)
            XCTAssertNil(n.detail, f)
            XCTAssertEqual(n.title, PrintName.clean(PrintName.stem(f)), f)
            XCTAssertFalse(n.title.contains("_"), f)
        }
        XCTAssertEqual(PrintName.of(file: "phone_stand.gcode").title, "phone stand")
        XCTAssertEqual(PrintName.of(file: "Macaroon_fidget-U1-9up.gcode").title, "Macaroon fidget-U1-9up")
        XCTAssertEqual(PrintName.of(file: "a__b   c.3mf").title, "a b c", "repeated spaces collapse")
        // The hub's model title still wins over a file name.
        XCTAssertEqual(PrintName.of(file: "phone_stand.gcode", displayName: "Phone Stand v2").title, "Phone Stand v2")
    }

    // MARK: Tab bar

    /// MUTATION: put `case queue` (or `case history`) back into `AppTab`, or rename `.jobs` back. The bar is built
    /// from `AppTab.allCases`, so the list stops being exactly Printers, Make, Jobs, Chat and this goes red. Four
    /// is the ceiling: a fifth tab also goes red here.
    func testTheTabBarIsExactlyPrintersMakeJobsChatWithNoQueueOrHistoryTab() {
        XCTAssertEqual(AppTab.allCases.map(\.title), ["Printers", "Make", "Jobs", "Chat"])
        XCTAssertFalse(AppTab.allCases.map(\.title).contains("Queue"))
        XCTAssertFalse(AppTab.allCases.map(\.title).contains("History"))
    }

    // MARK: Reprint rules

    /// MUTATION: make `actions(for:onto:printedOn:)` return `[.printAgain, .addToQueue]` whatever the printer
    /// (never offer `.optimise`), or offer it only when the types match. The different-type case goes red.
    func testAFinishedJobOnADifferentPrinterTypeOffersOptimiseAndNotTheOldFile() throws {
        let sv08 = printer("sv08-max")
        let other = try XCTUnwrap(printers.first { $0.brand != sv08.brand || $0.model != sv08.model })
        let actions = JobsLogic.actions(for: run("a", "complete", ago: 3600), onto: other, printedOn: sv08)
        XCTAssertEqual(actions, [.optimise])
        XCTAssertEqual(JobsLogic.Action.optimise.title, "Optimise for this printer")
    }

    /// MUTATION: make `sameType` always return false; the same-type case then offers Optimise and loses
    /// Print again, and this goes red.
    func testAFinishedJobOnTheSameTypeOffersPrintAgainAndQueueButNotOptimise() {
        let sv08 = printer("sv08-max")
        let actions = JobsLogic.actions(for: run("a", "complete", ago: 3600), onto: sv08, printedOn: sv08)
        XCTAssertEqual(actions, [.printAgain, .addToQueue])
        XCTAssertFalse(actions.contains(.optimise))
        XCTAssertEqual(JobsLogic.Action.printAgain.title, "Print again")
        XCTAssertEqual(JobsLogic.Action.addToQueue.title, "Add to queue")
    }

    /// MUTATION: change `sameType` so a nil `printedOn` (the printer was removed) counts as the same type.
    /// A file made for a machine we can no longer identify must not be offered as it was.
    func testAPrinterThatIsNoLongerPairedCountsAsADifferentType() {
        let actions = JobsLogic.actions(for: run("a", "complete", ago: 60), onto: printer("sv08-max"), printedOn: nil)
        XCTAssertEqual(actions, [.optimise])
    }

    /// MUTATION: delete the `state != "in_progress"` guard in `actions`.
    func testAPrintStillRunningOffersNothing() {
        let p = printer("sv08-max")
        XCTAssertEqual(JobsLogic.actions(for: run("a", "in_progress", ago: 60), onto: p, printedOn: p), [])
    }

    /// MUTATION: drop the same-type check from `candidate(for:in:onto:printers:)`. A prepared file for another
    /// machine would then be queued for this one.
    func testAPreparedFileForADifferentTypeIsNeverMatched() throws {
        let sv08 = printer("sv08-max")
        let other = try XCTUnwrap(printers.first { $0.brand != sv08.brand || $0.model != sv08.model })
        let c = QueueCandidate(adaptJob: "j1", name: "Owl Nightlight", printerId: sv08.id, printerName: sv08.name, sizeBytes: 1)
        let r = run("a", "complete", ago: 60)
        XCTAssertEqual(JobsLogic.candidate(for: r, in: [c], onto: sv08, printers: printers)?.adaptJob, "j1")
        XCTAssertNil(JobsLogic.candidate(for: r, in: [c], onto: other, printers: printers))
    }

    /// MUTATION: make `nameMatches` return true for everything, or go back to `a.contains(b)` substring
    /// matching (so "Dragon Wing" matches a model called "Dragon").
    func testANameMatchesOnlyWhenTheSameOrFollowedByPrinterWords() {
        let words = JobsLogic.printerWords(printers)
        XCTAssertTrue(JobsLogic.nameMatches(file: "Owl_Nightlight.gcode", name: "Owl Nightlight", printerWords: words))
        XCTAssertTrue(JobsLogic.nameMatches(file: "Owl_Nightlight_SV08Max.gcode", name: "Owl Nightlight", printerWords: words),
                      "the printer's name tacked on the end is allowed")
        XCTAssertFalse(JobsLogic.nameMatches(file: "Dragon_Wing.gcode", name: "Dragon", printerWords: words),
                       "a longer name is a different model")
        XCTAssertFalse(JobsLogic.nameMatches(file: "Dragon.gcode", name: "Dragon Wing", printerWords: words))
        XCTAssertFalse(JobsLogic.nameMatches(file: "Owl_Nightlight.gcode", name: "Benchy", printerWords: words))
        XCTAssertFalse(JobsLogic.nameMatches(file: "anything.gcode", name: "", printerWords: words))
    }

    /// MUTATION: make `libraryItem` ignore the name check (return the first adaptable item).
    func testALibraryModelIsNotChosenOnAPartialName() {
        let dragon = LibraryItem(id: "1", name: "Dragon", kind: "model", path: "/m/dragon.3mf")
        let r = run("a", "complete", ago: 60, file: "Dragon_Wing.gcode")
        XCTAssertNil(JobsLogic.libraryItem(for: r, in: [dragon], printers: printers))
        let exact = run("b", "complete", ago: 60, file: "Dragon_SV08Max.gcode")
        XCTAssertEqual(JobsLogic.libraryItem(for: exact, in: [dragon], printers: printers)?.id, "1")
    }

    // MARK: Order

    /// MUTATION: in `blocks`, append `.finished` before `.nowDivider` / the upcoming blocks (or move the divider
    /// to the top). Upcoming work must come first, then the present, then what is finished.
    func testUpcomingComesBeforeTheNowDividerWhichComesBeforeFinished() {
        let b = JobsLogic.blocks(hasReady: true, showUpNext: true, hasRunning: true, hasFree: true, hasFinished: true)
        XCTAssertEqual(b, [.ready, .upNext, .nowDivider, .printingNow, .free, .finished])
        let sparse = JobsLogic.blocks(hasReady: false, showUpNext: true, hasRunning: false, hasFree: false, hasFinished: true)
        XCTAssertEqual(sparse, [.upNext, .nowDivider, .finished])
        let none = JobsLogic.blocks(hasReady: false, showUpNext: false, hasRunning: false, hasFree: false, hasFinished: false)
        XCTAssertEqual(none, [.nowDivider], "the present is always marked")
    }

    private func printer(_ id: String, _ state: PrinterState, online: Bool = true) -> Printer {
        var p = Fixtures.printer(state: state)
        p.id = id; p.name = id.uppercased(); p.online = online
        return p
    }
    private let noon: (Date) -> String = { _ in "12:00" }

    /// MUTATION: sort `sections(...).finished` oldest first.
    func testFinishedRunsAreNewestFirstAndALiveOneWithARowIsNotRepeated() {
        let list = [run("old", "complete", ago: 9000), run("live", "in_progress", ago: 100), run("new", "error", ago: 500)]
        let s = JobsLogic.sections(runs: list, printers: [printer("sv08-max", .printing)], liveRowPrinterIds: ["sv08-max"], clock: noon)
        XCTAssertEqual(s.finished.map(\.printId), ["new", "old"])
        XCTAssertTrue(s.unreported.isEmpty, "the live row IS this print: no second row")
    }

    /// A PRINT IS IN EXACTLY ONE SECTION (build 29: the same live print under Printing now AND Finished).
    /// MUTATION: in `sections`, `ended.append(r)` for an in-progress run with no live row (the old behaviour). It then
    /// appears in Finished as well as in `unreported`, and this goes red.
    func testAnInProgressRunIsNeverFinishedEvenWhenItsPrinterHasNoLiveRow() {
        let live = run("live", "in_progress", ago: 100, on: "u1")
        let s = JobsLogic.sections(runs: [live, run("done", "complete", ago: 900, on: "u1")],
                                   printers: [printer("u1", .idle)], liveRowPrinterIds: ["sv08-max"], clock: noon)
        XCTAssertEqual(s.finished.map(\.printId), ["done"], "never in Finished")
        XCTAssertEqual(s.unreported.map(\.run.printId), ["live"], "and never zero times: it gets its own row")
    }

    /// Several in-progress runs on a printer that HAS a live row are all absorbed by it (today's behaviour).
    /// MUTATION: drop the `liveRowPrinterIds.contains` check in `sections`: the stale ones become extra rows.
    func testSeveralInProgressRunsOnAPrinterWithALiveRowAreAllAbsorbed() {
        let list = [run("a", "in_progress", ago: 100), run("b", "in_progress", ago: 5000), run("c", "complete", ago: 9000)]
        let s = JobsLogic.sections(runs: list, printers: [printer("sv08-max", .printing)], liveRowPrinterIds: ["sv08-max"], clock: noon)
        XCTAssertTrue(s.unreported.isEmpty)
        XCTAssertEqual(s.finished.map(\.printId), ["c"])
    }

    /// A run with no printer at all is still shown once, with a sentence that does not blame a printer it cannot name.
    func testAnInProgressRunWithNoKnownPrinterIsShownOnceWithAPlainSentence() {
        let s = JobsLogic.sections(runs: [run("x", "in_progress", ago: 50, on: nil)], printers: [], liveRowPrinterIds: [], clock: noon)
        XCTAssertEqual(s.unreported.count, 1)
        XCTAssertNil(s.unreported[0].printerName)
        XCTAssertEqual(s.unreported[0].sentence, "Started 12:00. This printer isn't reporting; the hub is still recording.")
    }

    /// The sentence says what is known and no more. MUTATION: swap the offline and idle branches in `unreportedSentence`.
    func testTheSentenceSaysWhetherThePrinterIsOutOfContactOrHasStopped() {
        let offline = JobsLogic.unreportedSentence(printer: printer("u1", .offline, online: false), startedAt: "09:15")
        XCTAssertEqual(offline, "Started 09:15. Out of contact with the printer; the hub is still recording.")
        let idle = JobsLogic.unreportedSentence(printer: printer("u1", .idle), startedAt: "09:15")
        XCTAssertEqual(idle, "Started 09:15. The printer has stopped; the hub has not closed this record yet.")
        let noJob = JobsLogic.unreportedSentence(printer: printer("u1", .printing), startedAt: "09:15")
        XCTAssertTrue(noJob.contains("isn't sharing this job's details"), noJob)
    }

    // MARK: A printer-less run shows once even when many are stale

    func testTwoStaleRunsOnAnOfflinePrinterAreTwoRowsNewestFirstNotFinished() {
        let list = [run("older", "in_progress", ago: 5000, on: "a1"), run("newer", "in_progress", ago: 100, on: "a1")]
        let s = JobsLogic.sections(runs: list, printers: [printer("a1", .offline, online: false)], liveRowPrinterIds: [], clock: noon)
        XCTAssertEqual(s.unreported.map(\.run.printId), ["newer", "older"])
        XCTAssertTrue(s.finished.isEmpty)
    }

    // MARK: Plain English

    /// MUTATION: give an action title an underscore, e.g. "Print_again" instead of "Print again".
    func testNothingOnScreenIsARawToken() {
        for a in JobsLogic.Action.allCases { XCTAssertFalse(a.title.contains("_")); XCTAssertFalse(a.title.isEmpty) }
        for s in ["complete", "error", "cancelled", "not_recorded", "weird"] {
            XCTAssertFalse(run("x", s, ago: 1).stateLabel.contains("_"))
        }
        XCTAssertFalse(JobsLogic.fileGoneMessage.contains("_"))
    }
}

// MARK: The printer's own copy

/// The hub had lost `10x_Owl_Beacon_U1_5h48m.gcode`; the U1 had all 13 MB of it and started it on the first ask.
/// The screen said "isn't on your hub any more. Open the model in Make and prepare it again."
extension JobsTests {
    private func heldRun(_ file: String) -> PrintRun {
        PrintRun(printId: "p1", file: file, startedAt: Date(timeIntervalSince1970: 1_790_000_000),
                 endedAt: Date(timeIntervalSince1970: 1_790_001_000), durationS: 600, state: "completed",
                 frames: 0, hasVideo: false, flags: [], segments: [], printerId: "u1")
    }
    private func hubFile(_ path: String) -> HubFile {
        HubFile(path: path, name: path, size: 13_080_000, modified: Date(timeIntervalSince1970: 1_790_000_000))
    }

    /// MUTATION: make `fileOnPrinter` return nil. The whole point of the fix dies and this goes red.
    func testAFileTheHubLostIsStillFoundOnThePrinter() {
        let found = JobsLogic.fileOnPrinter(for: heldRun("10x_Owl_Beacon_U1_5h48m.gcode"),
                                            in: [hubFile("27x_Owl_Buckle_v3_tower_8h35m.gcode"),
                                                 hubFile("10x_Owl_Beacon_U1_5h48m.gcode")])
        XCTAssertEqual(found?.path, "10x_Owl_Beacon_U1_5h48m.gcode")
    }

    /// MUTATION: relax the match to `hasPrefix` or to `JobsLogic.nameMatches`. Then a 10x plate would start
    /// from a 27x file, which is far worse than offering nothing — this is the guard on that.
    func testANearlyMatchingNameOnThePrinterIsNotOffered() {
        let run = heldRun("10x_Owl_Beacon_U1_5h48m.gcode")
        XCTAssertNil(JobsLogic.fileOnPrinter(for: run, in: [hubFile("10x_Owl_Beacon_U1_5h48m_v2.gcode")]))
        XCTAssertNil(JobsLogic.fileOnPrinter(for: run, in: [hubFile("10x_Owl_Beacon_U1.gcode")]))
        XCTAssertNil(JobsLogic.fileOnPrinter(for: run, in: []))
    }

    /// MUTATION: delete the `name` fallback. A hub that reports files in a subfolder reports `path` with the
    /// folder on the front, and the run only ever records the bare filename.
    func testAFileInAFolderIsStillMatchedByItsName() {
        let found = JobsLogic.fileOnPrinter(for: heldRun("beacon.gcode"),
                                            in: [HubFile(path: "elves/beacon.gcode", name: "beacon.gcode",
                                                         size: 1, modified: Date())])
        XCTAssertEqual(found?.path, "elves/beacon.gcode")
    }

    // MARK: - The flags, in words

    private func flag(_ kind: FlagKind, _ text: String, at: TimeInterval = 100, layer: Int? = nil) -> Recording.Flag {
        .init(at: now.addingTimeInterval(-at), layer: layer, kind: kind, text: text)
    }

    private func flagged(_ flags: [Recording.Flag], state: String = "complete") -> PrintRun {
        var r = run("p1", state, ago: 7200)
        r.flags = flags
        return r
    }

    /// THE BUG, IN ONE TEST, IN THE SHAPE THE HUB REALLY PRODUCES. THE CAMERA-RECORDING NOTE IS NOT A ROW LINE (sat on three old rows and was
    /// not about what the print made). The detail screen still lists it.
    /// MUTANT: drop the `isCameraRecordingGap` filter in `rowSummary`.
    func testTheCameraRecordingGapIsNotAWordOnTheRow() {
        let gap = flagged([flag(.error, "No pictures have been saved from Bambu A1 for about 3 hr while it is printing.")])
        XCTAssertFalse(gap.flags.isEmpty)
        XCTAssertNil(PrintFlags.rowSummary(gap), "a note about the camera recording is not this print's news")
        let real = flagged([flag(.error, "No pictures have been saved from Bambu A1 for about 3 hr while it is printing."),
                            flag(.error, "Nozzle clogged")])
        XCTAssertEqual(PrintFlags.rowSummary(real)?.sentence, "Nozzle clogged", "a real error still leads")
    }

    ///
    /// `hub/printerpilot_hub/recorder.py` files `idle -> printing` on the tick a print starts, and
    /// `print ended: <outcome>` on the tick it ends -- clearing `tr.job_id` in the same block, so nothing else
    /// lands on that tick. **A flawless print the hub watched from idle therefore carries TWO flags, and the
    /// row said "2 flags" in red about it.** A print the hub only joined once it was already running carries
    /// one. Both are covered here because both are ordinary.
    ///
    /// MUTATION: make `PrintFlags.isTheOutcomeRestated` return false, or drop the `news(in:)` filter from
    /// `rowSummary`. The clean print starts reporting its own start and finish as something to worry about and
    /// this goes red.
    func testAFlawlessPrintReportsNothingEvenThoughTheHubFiledTwoFlagsForIt() {
        let clean = flagged([flag(.state, "idle -> printing", at: 7200),
                             flag(.state, "print ended: complete", at: 0)])
        XCTAssertEqual(clean.flags.count, 2, "the two flags the recorder really files — that is the premise")
        XCTAssertNil(PrintFlags.rowSummary(clean),
                     "a start and a finish are what the pill and the timestamps say; neither is a flag to worry about")
        for outcome in ["complete", "cancelled", "error", "unknown"] {
            let joinedLate = flagged([flag(.state, "print ended: \(outcome)")])
            XCTAssertFalse(joinedLate.flags.isEmpty, "the hub really does file this flag")
            XCTAssertNil(PrintFlags.rowSummary(joinedLate),
                         "print ended: \(outcome) is the outcome pill's job; the row must not restate it as a flag")
        }
    }

    /// MUTATION: in `rowSummary`, return a count ("1 error") instead of `spokenErrors[0].text`. The printer's
    /// own sentence is the single most useful thing on this screen and this is the guard on showing it.
    func testAnErrorThePrinterExplainedIsShownInThePrintersOwnWords() {
        let s = PrintFlags.rowSummary(flagged([flag(.state, "print ended: error"),
                                               flag(.error, "filament ran out on head 3")], state: "error"))
        XCTAssertEqual(s?.sentence, "Filament ran out on head 3", "capitalised, and otherwise untouched")
        XCTAssertEqual(s?.tone, .bad)
    }

    /// MUTATION: let the bare-transition branch run before the spoken-error branch. The row would then claim
    /// the printer "didn't explain" while the explanation sat in the very next flag — the confident wrong
    /// answer this whole type exists to avoid.
    func testAnExplainedErrorBeatsTheUnexplainedStateChangeBesideIt() {
        let s = PrintFlags.rowSummary(flagged([flag(.error, "printing -> error", at: 200),
                                               flag(.error, "Nozzle temperature out of range", at: 100)],
                                              state: "error"))
        XCTAssertEqual(s?.sentence, "Nozzle temperature out of range")
        XCTAssertFalse(s!.sentence.contains("didn't explain"))
    }

    /// MUTATION: delete the bare-transition branch from `rowSummary` (fall through to nil). A failed print
    /// whose only record is `printing -> error` then says nothing at all, and he is left looking for a reason
    /// that was never written down.
    func testAnErrorWithNoRecordedReasonSaysThatTheReasonIsMissing() {
        let s = PrintFlags.rowSummary(flagged([flag(.error, "printing -> error")], state: "error"))
        XCTAssertEqual(s?.sentence, "Stopped with an error the printer didn't explain")
        XCTAssertEqual(s?.tone, .bad)
    }

    /// THE WORST THING THIS TYPE COULD DO. A driver is free to write an arrow into an alert of its own, and a
    /// `text.contains(" -> ")` test read that as a state change — so the row announced "the printer didn't
    /// explain" while holding, in that very flag, the printer's explanation. A confident wrong line is worse
    /// than an honest blank, which is the whole point of `PrintFlags`.
    ///
    /// MUTATION: in `PrintFlags.transition`, drop the `!$0.contains(" ")` condition (or restore
    /// `isBareTransition` to a bare `flag.text.contains(" -> ")`). The alert is reclassified as a transition
    /// and the row claims no explanation exists.
    func testAnAlertThatHappensToContainAnArrowIsStillThePrintersOwnWords() {
        let alert = flag(.error, "Nozzle temp: 210 -> 0")
        XCTAssertNil(PrintFlags.transition(alert), "two words either side of one arrow — this is not that")
        XCTAssertFalse(PrintFlags.isBareTransition(alert))
        let s = PrintFlags.rowSummary(flagged([alert], state: "error"))
        XCTAssertEqual(s?.sentence, "Nozzle temp: 210 -> 0", "the printer's sentence, verbatim")
        XCTAssertFalse(s!.sentence.contains("didn't explain"))
        XCTAssertEqual(PrintFlags.sentence(for: alert), "Nozzle temp: 210 -> 0")
        // And the recorder's real shape still parses, or nothing else in this type works.
        XCTAssertEqual(PrintFlags.transition(flag(.state, "printing -> paused"))?.to, "paused")
    }

    /// Found by reading the mock hub rather than by reasoning about ours. `MockHubFixtures` files a pause flag reading
    /// "Paused: filament nearly out on tool 2.", and counting it reported "Paused once" — throwing away the exact
    /// sentence the user asked to see. Our own recorder writes `printing -> paused`, which says nothing, so the count is
    /// still right for it.
    ///
    /// MUTATION: delete the `pauses == 1, let spoken = …` branch from `rowSummary`.
    func testAPauseThatCameWithItsOwnSentenceSaysItInsteadOfBeingCounted() {
        let spoken = PrintFlags.rowSummary(flagged([flag(.pause, "Paused: filament nearly out on tool 2.")]))
        XCTAssertEqual(spoken?.sentence, "Paused: filament nearly out on tool 2.")
        XCTAssertEqual(spoken?.tone, .warning)
        // Ours says nothing, so it is still counted rather than shown raw.
        let ours = PrintFlags.rowSummary(flagged([flag(.pause, "printing -> paused")]))
        XCTAssertEqual(ours?.sentence, "Paused once")
        // Two of them: the count wins, because the row has one line and the detail screen lists both.
        let two = PrintFlags.rowSummary(flagged([flag(.pause, "Paused: out of filament", at: 300),
                                                 flag(.pause, "Paused: lid opened", at: 100)]))
        XCTAssertEqual(two?.sentence, "Paused twice")
    }

    /// MUTATION: make `PrintFlags.times` return "\(n) times" for every n. "Paused 1 times" is the giveaway.
    func testPausesAreCountedTheWayAPersonSaysIt() {
        func sentence(_ n: Int) -> String? {
            PrintFlags.rowSummary(flagged((0..<n).map { flag(.pause, "printing -> paused", at: Double($0 * 10)) }))?.sentence
        }
        XCTAssertEqual(sentence(1), "Paused once")
        XCTAssertEqual(sentence(2), "Paused twice")
        XCTAssertEqual(sentence(3), "Paused 3 times")
        XCTAssertEqual(PrintFlags.times(1), "once")
        XCTAssertEqual(PrintFlags.times(2), "twice")
        XCTAssertEqual(PrintFlags.times(7), "7 times")
    }

    // MARK: One count for the row and the detail

    private func hubCounted(_ hub: Int?, flags n: Int) -> PrintRun {
        var r = flagged((0..<n).map { flag(.pause, "printing -> paused", at: TimeInterval(100 + $0 * 100)) })
        r.pauses = hub
        return r
    }

    /// MUTATION: count only `pauseFlags` in `rowSummary` (the old behaviour) and the first two go red.
    func testTheHistoryRowTakesTheHubsPauseCountNotTheRecordings() {
        XCTAssertEqual(PrintFlags.rowSummary(hubCounted(3, flags: 2))?.sentence, "Paused 3 times")
        XCTAssertEqual(PrintFlags.rowSummary(hubCounted(2, flags: 1))?.sentence, "Paused twice")
        XCTAssertEqual(PrintFlags.rowSummary(hubCounted(1, flags: 0))?.sentence, "Paused once")
        XCTAssertEqual(PrintFlags.rowSummary(hubCounted(nil, flags: 2))?.sentence, "Paused twice", "an older hub: the flags, as before")
        XCTAssertEqual(PrintFlags.rowSummary(hubCounted(0, flags: 2))?.sentence, "Paused twice", "the same fallback the detail has")
    }

    /// The row and the detail, fed the same print, must give the same number. MUTATION: make either side count flags only.
    func testTheRowAndTheDetailAgreeOnTheNumberForEveryCombination() {
        for (hub, flags) in [(3, 2), (2, 1), (1, 0), (0, 2), (0, 0)] as [(Int, Int)] {
            let run = hubCounted(hub, flags: flags)
            let a = LedgerAttempt(attemptId: "a", printerId: "sv08-max", startedAt: run.startedAt, pauses: hub, pausedS: 600)
            let detail = JobDetailBuilder.build(run: run, attempts: [a], printerName: nil)
            var paused: String?
            for r in detail.sections.flatMap(\.rows) { if case .fact(let l, let v) = r, l == "Paused" { paused = v } }
            let want = JobDetailWords.pauseCount(hub: hub, flags: flags)
            if want == 0 {
                XCTAssertNil(paused); XCTAssertNil(PrintFlags.rowSummary(run)?.sentence.range(of: "Paused"))
            } else {
                XCTAssertTrue(paused?.hasPrefix(want == 1 ? "1 time" : "\(want) times") ?? false, "hub \(hub) flags \(flags): detail said \(paused ?? "nothing")")
                XCTAssertTrue(PrintFlags.rowSummary(run)?.sentence.hasPrefix("Paused") ?? false)
                XCTAssertEqual(PrintFlags.rowSummary(run)?.sentence, "Paused \(PrintFlags.times(want))")
            }
        }
    }

    func testThePauseFiguresTheHubSendsOnAPrintDecode() throws {
        let json = #"{"printId":"p1","file":"x.gcode","startedAt":"2025-07-25T14:26:27Z","endedAt":null,"durationS":10,"state":"in_progress","frames":0,"hasVideo":false,"flags":[],"segments":[],"pauses":3,"pausedS":740,"pausedUnwatchedS":0,"pausedHasBlindSpot":false}"#
        let r = try HubCoding.decode(PrintRun.self, from: Data(json.utf8))
        XCTAssertEqual(r.pauses, 3); XCTAssertEqual(r.pausedS, 740)
    }


    /// MUTATION: drop the `pauses > 0` arm of the bare-transition branch. The pause disappears from the line
    /// and the row loses the fact that he had already been interrupted once before it died.
    func testAPauseAndThenAnUnexplainedErrorSayBoth() {
        let s = PrintFlags.rowSummary(flagged([flag(.pause, "printing -> paused", at: 300),
                                               flag(.error, "printing -> error", at: 100)], state: "error"))
        XCTAssertEqual(s?.sentence, "Paused once, then stopped with an error the printer didn't explain")
    }

    /// MUTATION: remove the `isHubRestart` branch, or let `recording resumed after a hub restart` fall through
    /// to `sentenceCase`. The row then shows the recorder's own lowercase log line as if it were English.
    func testAHubRestartIsSaidInEnglishAndNotAsTheRecordersLogLine() {
        let s = PrintFlags.rowSummary(flagged([flag(.state, PrintFlags.hubRestartText),
                                               flag(.state, "print ended: complete")]))
        XCTAssertEqual(s?.sentence, "The hub restarted while this was printing")
        XCTAssertEqual(s?.tone, .neutral)
    }

    /// MUTATION: filter the `rowSummary` tail to the kinds this app knows (`.ai` only, say). A flag from a
    /// newer hub is then silently swallowed, which is the failure mode `JobDetailWords.humanised` was written
    /// to avoid everywhere else in this feature.
    func testAFlagKindThisAppDoesNotKnowIsStillShownRatherThanSwallowed() {
        let ai = PrintFlags.rowSummary(flagged([flag(.ai, "the first layer looks like it lifted at the corner")]))
        XCTAssertEqual(ai?.sentence, "The first layer looks like it lifted at the corner")
        XCTAssertEqual(ai?.tone, .info)
        let unknown = PrintFlags.rowSummary(flagged([flag(.other, "Spool 2 is nearly empty")]))
        XCTAssertEqual(unknown?.sentence, "Spool 2 is nearly empty")
    }

    /// MUTATION: have `rowSummary` fall back to "\(flags.count) flags" for anything it cannot word. The whole
    /// complaint was a count with no word, so a count must not be reachable from here at all.
    func testNoSentenceIsACountAWordlessTokenOrARawTransition() throws {
        let everything: [[Recording.Flag]] = [
            [flag(.state, "print ended: complete")],
            [flag(.state, "idle -> printing"), flag(.state, "print ended: complete")],
            [flag(.pause, "printing -> paused")],
            [flag(.error, "printing -> error")],
            [flag(.error, "Bed thermistor open circuit")],
            [flag(.ai, "stringing on the tower")],
            [flag(.other, "")],
            [flag(.state, PrintFlags.hubRestartText)],
        ]
        var worded = 0
        for flags in everything {
            guard let s = PrintFlags.rowSummary(flagged(flags))?.sentence else { continue }
            worded += 1
            XCTAssertFalse(s.contains(" -> "), "a raw transition reached the row: \(s)")
            XCTAssertFalse(s.lowercased().contains("flag"), "the word 'flag' is the jargon he asked about: \(s)")
            XCTAssertFalse(s.contains("_"), "a raw token reached the row: \(s)")
            XCTAssertEqual(s, s.trimmingCharacters(in: .whitespacesAndNewlines))
            XCTAssertFalse(try XCTUnwrap(s.first).isLowercase, "\(s) does not start with a capital")
        }
        // Otherwise this passes by saying nothing at all, which is not what it is checking.
        XCTAssertGreaterThanOrEqual(worded, 5, "most of these shapes must produce a sentence, not a nil")
    }

    /// MUTATION: delete the `case "complete", "cancelled": return nil` arm of `PrintFlags.sentence`. The
    /// detail screen then lists "The printer went from printing to complete" under a pill already saying
    /// Finished.
    func testOneFlagAsASentence() {
        XCTAssertNil(PrintFlags.sentence(for: flag(.state, "print ended: complete")))
        XCTAssertNil(PrintFlags.sentence(for: flag(.state, "printing -> complete")))
        XCTAssertNil(PrintFlags.sentence(for: flag(.state, "printing -> cancelled")))
        XCTAssertEqual(PrintFlags.sentence(for: flag(.pause, "printing -> paused")), "The print paused")
        XCTAssertEqual(PrintFlags.sentence(for: flag(.state, "paused -> printing")), "Resumed")
        XCTAssertEqual(PrintFlags.sentence(for: flag(.state, "idle -> printing")), "The printer started printing")
        XCTAssertEqual(PrintFlags.sentence(for: flag(.state, "printing -> offline")), "The printer went offline")
        XCTAssertEqual(PrintFlags.sentence(for: flag(.state, "printing -> heating")), "The printer went from printing to heating")
        XCTAssertEqual(PrintFlags.sentence(for: flag(.state, PrintFlags.hubRestartText)),
                       "The hub restarted, and carried on recording this print")
    }

    /// MUTATION: make the `-> error` arm say "The printer stopped and didn't say why". It would contradict the
    /// alert flag filed beside it at the same second, which is the mistake (a dead print blamed on a cooling
    /// alarm when the cause was filament runout) in miniature.
    func testAnErrorStateChangeDescribesItselfAndClaimsNoCause() {
        let s = PrintFlags.sentence(for: flag(.error, "printing -> error"))
        XCTAssertEqual(s, "The printer went into an error state")
        for claim in ["why", "because", "caused", "didn't say"] {
            XCTAssertFalse(s!.lowercased().contains(claim), "\(s!) claims something about the cause")
        }
    }

    // MARK: - The picture, instead of the green tick and the yellow box

    private func pilotFile(_ name: String, kind: String = "3mf", thumb: Bool? = nil) -> PilotFile {
        PilotFile(path: "/Users/alex/Documents/PrinterPilot/\(name)", name: name, kind: kind, kindWord: nil,
                  size: 1, sizeText: "1 KB", modified: nil, lastOpened: nil, lastPrinted: nil,
                  hasThumbnail: thumb ?? (kind != "stl"))
    }

    /// QUALIFIED, because `LibraryItem` is ambiguous as a TYPE in this target: SwiftUI has one too (the
    /// Xcode-library-customisation API). A bare initializer CALL resolves by its argument labels, which is why
    /// the one at the top of this file compiles unqualified, but a return-type annotation has nothing to
    /// disambiguate on. `MacFileBrowserTests`, `ShareInboxTests` and `ViewerLogicTests` all spell it this way.
    private func libraryItem(_ name: String, path: String?) -> PrinterPilot.LibraryItem {
        PrinterPilot.LibraryItem(id: name, name: name, kind: "model", path: path)
    }

    /// MUTATION: reorder `JobsLogic.thumbnail` so the key match is tried before the exact one. A print of
    /// `beacon.gcode` would then draw whichever of the gcode and the 3MF the key match happened to land on.
    func testThePictureComesFromTheFileThatActuallyPrintedWhenTheHubStillHasIt() {
        let r = run("p", "complete", ago: 60, file: "10x_Owl_Beacon_U1_5h48m.gcode")
        let t = JobsLogic.thumbnail(for: r,
                                    folder: [pilotFile("10x_Owl_Beacon_U1_5h48m.3mf"),
                                             pilotFile("10x_Owl_Beacon_U1_5h48m.gcode", kind: "gcode")],
                                    library: [])
        XCTAssertEqual(t.path, "/Users/alex/Documents/PrinterPilot/10x_Owl_Beacon_U1_5h48m.gcode")
        XCTAssertEqual(t.kind, "gcode")
        XCTAssertTrue(t.mayHavePicture)
    }

    /// MUTATION: drop the `hits.count == 1` guard and take `hits.first`. Two models of the same stem then make
    /// the row show one of them as if it were the print, which is the wrong picture wearing the right label.
    func testTwoFilesOfTheSameNameShowNoPictureRatherThanAGuess() {
        let r = run("p", "complete", ago: 60, file: "beacon.gcode")
        let t = JobsLogic.thumbnail(for: r, folder: [pilotFile("beacon.3mf"), pilotFile("beacon.stl", kind: "stl")],
                                    library: [])
        XCTAssertNil(t.path, "two candidates is not a match")
        XCTAssertEqual(t.kind, "gcode", "the fallback icon still comes from the file that printed")
        XCTAssertFalse(t.mayHavePicture)
    }

    /// Raised in review and closed here. The Library excludes projects and bookmarks, so of two folder files
    /// of the same name it can narrow to exactly one — and the Library step would then confidently pick a file
    /// the folder step had just refused to guess between. Once two files answer to the name, no later step
    /// knows better.
    ///
    /// MUTATION: delete the `if hits.count > 1 { return … }` line so an ambiguous folder match falls through
    /// to the Library again.
    func testAnAmbiguousFolderMatchIsNotRescuedByTheLibrary() {
        let t = JobsLogic.thumbnail(for: run("p", "complete", ago: 60, file: "beacon.gcode"),
                                    folder: [pilotFile("beacon.3mf"), pilotFile("beacon.stl", kind: "stl")],
                                    library: [libraryItem("beacon.3mf", path: "/m/beacon.3mf")])
        XCTAssertNil(t.path, "the folder already said two files answer to this name")
        XCTAssertFalse(t.mayHavePicture)
    }

    /// MUTATION: delete the key-match step. The common case — a 3MF in the folder, G-code sent to the printer —
    /// then shows no picture at all, which is most of the user's history.
    func testTheModelInTheFolderStandsInForTheGcodeThatPrinted() {
        let t = JobsLogic.thumbnail(for: run("p", "complete", ago: 60, file: "Robin_Coloured_17cm_SV08Max.gcode"),
                                    folder: [pilotFile("Robin_Coloured_17cm_SV08Max.3mf")], library: [])
        XCTAssertEqual(t.path, "/Users/alex/Documents/PrinterPilot/Robin_Coloured_17cm_SV08Max.3mf")
        XCTAssertTrue(t.mayHavePicture)
    }

    /// MUTATION: make `mayHavePicture` always true. Every STL row then fires a request that is certain to
    /// 404 — there is no field for a picture in that format at all.
    func testAnSTLNeverAsksForAPictureItCannotHave() {
        let t = JobsLogic.thumbnail(for: run("p", "complete", ago: 60, file: "bracket.stl"),
                                    folder: [], library: [libraryItem("bracket.stl", path: "/m/bracket.stl")])
        XCTAssertEqual(t.path, "/m/bracket.stl")
        XCTAssertFalse(t.mayHavePicture)
        XCTAssertEqual(t.kind, "stl")
    }

    /// MUTATION: in `JobsLogic.kind(ofFile:)`, return "3mf" for a `.gcode.3mf` name. A sliced Bambu project is
    /// G-code wearing a 3MF suffix, and the icon for "a model I have not sliced" would be wrong for it.
    func testTheFallbackIconKindComesFromThePrintedFileEvenWithNoPathAtAll() {
        for (file, kind) in [("a.gcode", "gcode"), ("a.gco", "gcode"), ("a.gcode.3mf", "gcode"),
                             ("a.3mf", "3mf"), ("a.stl", "stl"), ("a", nil)] as [(String, String?)] {
            let t = JobsLogic.thumbnail(for: run("p", "complete", ago: 60, file: file), folder: [], library: [])
            XCTAssertNil(t.path)
            XCTAssertEqual(t.kind, kind, "\(file)")
            XCTAssertFalse(t.mayHavePicture, "nothing to ask about, so nothing is asked")
        }
    }
}


// MARK: - Hosted: the Jobs list in a real window

/// What the user saw on build 29, in a real window rather than as arithmetic: one print in one place, no empty band around "Now", and
/// names that start at the leading edge. Controls call `.uiProbe(...)`; a probe counts only when really laid out.
@MainActor
final class JobsScreenTests: XCTestCase {
    private let now = Date(timeIntervalSince1970: 1_790_000_000)

    private func appModel() -> AppModel {
        AppModel(settings: HubSettings(defaults: UserDefaults(suiteName: "pp-jobs-\(UUID().uuidString)")!, secrets: MemorySecretStore()),
                 arguments: [], pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                 identityStore: MemoryRelayIdentityStore(), makeRelayLink: { _ in FakeRelay() },
                 lanProbe: { _ in true }, watchRoutes: false)
    }

    private func printer(_ id: String, _ state: PrinterState, online: Bool = true, file: String? = nil) -> Printer {
        var p = Fixtures.printer(state: state)
        p.id = id; p.name = id.uppercased(); p.online = online
        if let file { p.job = Printer.Job(file: file, startedAt: nil, progress: 0.4) }
        return p
    }

    private func run(_ id: String, _ state: String, on printerId: String, file: String = "Benchy.gcode",
                     displayName: String? = nil, displayDetail: String? = nil) -> PrintRun {
        var r = PrintRun(printId: id, file: file, startedAt: now.addingTimeInterval(-3600), endedAt: state == "in_progress" ? nil : now,
                         durationS: 600, state: state, frames: 1, hasVideo: false, flags: [], segments: [], printerId: printerId)
        r.displayName = displayName; r.displayDetail = displayDetail
        return r
    }

    private func jobs(runs: [PrintRun], printers: [Printer], queueReady: Bool, history: Bool = false) async -> [HostedUI.Found] {
        let store = HubStore()
        for p in printers { store.upsert(p) }
        let queue = QueueModel()
        if queueReady { queue.configure(hub: MockHub(ticking: false)); await queue.refresh() }
        let view = JobsView(previewRuns: runs, showingHistory: history)
            .environmentObject(appModel()).environmentObject(store).environmentObject(queue)
            .environmentObject(AlertReadState(defaults: UserDefaults(suiteName: "pp-jobs-a-\(UUID().uuidString)")!))
        return await HostedUI.identifiers(in: view, size: CGSize(width: 390, height: 2000), wait: 1.5)
    }

    /// RENDERS the History rows of a stopped print and a finished one with the hub's kept file, to `PP_SHOTS_DIR` for a person to
    /// look at (the "Open file" button sits inside the row's own button, so it is not a separate accessibility element and cannot
    /// be asserted by id; the rule that decides it is pinned by `KeptFileOfAnUnfinishedPrintTests`).
    func testAStoppedPrintsHistoryRowIsDrawnWithItsOpenFileButton() async {
        let kept = PrintFiles(gcode: .init(state: "kept", name: "GD2_H3C_Head_57h", path: "/hub/GD2_H3C_Head_57h.gcode.3mf"))
        var stopped = run("stopped-1", "cancelled", on: "h3c", file: "GD2_H3C_Head_57h"); stopped.files = kept
        var done = run("done-1", "complete", on: "h3c", file: "Bracket_H3C_Set_45h"); done.files = kept
        let found = await jobs(runs: [stopped, done], printers: [printer("h3c", .idle)], queueReady: true, history: true)
        let ids = HostedUI.ids(found)
        XCTAssertTrue(ids.contains("print-stopped-1") && ids.contains("print-done-1"), "\(ids)")
        let store = HubStore(); store.upsert(printer("h3c", .idle))
        let queue = QueueModel(); queue.configure(hub: MockHub(ticking: false)); await queue.refresh()
        let view = JobsView(previewRuns: [stopped, done], showingHistory: true)
            .environmentObject(appModel()).environmentObject(store).environmentObject(queue)
            .environmentObject(AlertReadState(defaults: UserDefaults(suiteName: "pp-jobs-a-\(UUID().uuidString)")!))
        await RedesignShots.render("history-stopped-open-file", view, size: CGSize(width: 393, height: 600))
    }

    /// A LIVE PRINT IS IN ITS PRINTER'S NOW AND NOWHERE ELSE (per-printer Jobs). The live print is its printer's Now row, so its
    /// recorded run is absorbed; a recorded run whose printer is offline is that printer's Now; neither is in History, and a
    /// finished print is in History only.
    /// MUTATION: in `JobsLogic.sections`, put an in-progress run with no live row into `ended` (the old rule), or drop the
    /// live-row absorb: "print-live-1" / "print-stale-1" then appear in History -> red.
    func testALivePrintAppearsInPrintingNowOnceAndNeverInFinished() async {
        let runs = [run("live-1", "in_progress", on: "sv08"), run("stale-1", "in_progress", on: "a1"), run("done-1", "complete", on: "sv08")]
        let printers = [printer("sv08", .printing, file: "Benchy.gcode"), printer("a1", .offline, online: false)]
        let found = await jobs(runs: runs, printers: printers, queueReady: true)
        let ids = HostedUI.ids(found)
        XCTAssertTrue(ids.contains("jobsNow-sv08"), "the live row is drawn: \(ids)")
        XCTAssertFalse(ids.contains("print-live-1"), "the live print is not ALSO a recorded row: \(ids)")
        XCTAssertTrue(ids.contains("print-stale-1"), "an offline printer's print still has its row: \(ids)")
        XCTAssertFalse(ids.contains("print-done-1"), "a finished print is in History, not on the groups: \(ids)")
        let y: (String) -> CGFloat? = { id in found.last { $0.identifier == id }?.frame.minY }
        XCTAssertLessThan(y("print-stale-1") ?? .infinity, y("jobsHistory") ?? 0, "the stale print is in its printer's group, above History")
        let history = HostedUI.ids(await jobs(runs: runs, printers: printers, queueReady: true, history: true))
        XCTAssertTrue(history.contains("print-done-1"), "and the finished one is in History: \(history)")
        XCTAssertFalse(history.contains("print-stale-1") || history.contains("print-live-1"), "never a running print: \(history)")
    }

    /// NO EMPTY BAND AROUND "NOW". A 1 pt divider in a plain List row used to get a 44 pt row.
    /// MUTATION: delete `.environment(\.defaultMinListRowHeight, ...)` from `jobsListChrome` (measured red, see the PR).
    func testTheNowDividerSitsCloseToItsNeighboursInAList() async {
        let view = List {
            Text("above").uiProbe("above").jobsRow()
            JobsNowDivider().jobsRow()
            Text("below").uiProbe("below").jobsRow()
        }.jobsListChrome().frame(width: 390, height: 600)
        let f = await HostedUI.identifiers(in: view)
        let by = Dictionary(f.map { ($0.identifier, $0.frame) }, uniquingKeysWith: { _, last in last })
        guard let above = by["above"], let now = by["jobsNow"], let below = by["below"] else { return XCTFail("not laid out: \(f)") }
        XCTAssertLessThanOrEqual(now.minY - above.maxY, 12, "gap above Now: \(now.minY - above.maxY)")
        XCTAssertLessThanOrEqual(below.minY - now.maxY, 12, "gap below Now: \(below.minY - now.maxY)")
    }

    /// The same, in the real Jobs screen: loading, and a printer printing. No row is a tall invisible block.
    /// MUTATION: delete `.environment(\.defaultMinListRowHeight, ...)` from `jobsListChrome` -> the spinner row grows -> red.
    func testNoStateOfTheJobsTabLeavesALargeEmptyBand() async {
        let loading = await jobs(runs: [], printers: [], queueReady: false)
        let l = Dictionary(loading.map { ($0.identifier, $0.frame) }, uniquingKeysWith: { _, last in last })
        if let spin = l["jobsLoading"], let history = l["jobsHistory"] {
            XCTAssertLessThanOrEqual(history.minY - spin.maxY, 24, "loading: the spinner and History are \(history.minY - spin.maxY) pt apart")
            XCTAssertLessThanOrEqual(spin.height, 40, "the spinner row is not a tall invisible block: \(spin.height)")
        } else { XCTFail("loading state not laid out: \(HostedUI.ids(loading))") }
        let printing = await jobs(runs: [], printers: [printer("sv08", .printing, file: "Benchy.gcode")], queueReady: true)
        let p = Dictionary(printing.map { ($0.identifier, $0.frame) }, uniquingKeysWith: { _, last in last })
        if let header = p["jobsGroup-sv08"], let now = p["jobsNow-sv08"] {
            XCTAssertLessThanOrEqual(now.minY - header.maxY, 28, "the printer to its Now row: \(now.minY - header.maxY) pt")
        } else { XCTFail("printing state not laid out: \(HostedUI.ids(printing))") }
    }

    /// A ROW NAME STARTS AT THE LEADING EDGE and wraps instead of scrolling. A ticker caught mid-scroll read as text cut
    /// off on the left. The Jobs row's title is the model's name; the settings go under it as a muted line.
    /// MUTATION: put `MarqueeText` back in `finishedRow` (no `printTitle` probe is then drawn and this goes red).
    func testAFinishedRowShowsTheModelsNameAndTheSettingsUnderItNotATicker() async {
        let long = String(repeating: "Twisty Narwhal Bun Buns ", count: 8)
        let found = await jobs(runs: [run("done-1", "complete", on: "sv08", file: "0.15mm layer, 1 walls, 19% infill.3mf",
                                          displayName: long, displayDetail: "0.15mm layer, 1 walls, 19% infill")],
                               printers: [printer("sv08", .idle)], queueReady: true, history: true)
        // The queue sections (MockHub's ready and up-next items) draw `printTitle` probes of their own, in traversal
        // order, so `.last` picked a queue row's short name, not this row's. Take the title sitting directly above the
        // settings line: that pairing is what identifies the finished row.
        guard let detail = found.first(where: { $0.identifier == "printTitleDetail" })?.frame else {
            return XCTFail("the settings are a muted line under the name: \(HostedUI.ids(found))")
        }
        guard let title = found.filter({ $0.identifier == "printTitle" }).map(\.frame)
            .first(where: { abs($0.minX - detail.minX) < 1 && $0.maxY <= detail.minY && detail.minY - $0.maxY < 8 })
        else { return XCTFail("no title drawn above the settings line: \(HostedUI.ids(found))") }
        XCTAssertGreaterThan(title.width, 150, "the name has the row's width: \(title)")
        XCTAssertLessThan(title.height, 50, "two lines at most, then an ellipsis: \(title.height)")
    }

    /// A very long name is not offset to the left, wherever it sits: the text frame begins where a short name's does.
    /// MUTATION: replace the `Text` in `PrintTitleLines` with `MarqueeText` (the probe vanishes) or drop `.lineLimit(2)`
    /// (the height of a 200-character name grows past two lines).
    func testALongNameStartsWhereAShortNameStartsAndNeverGrowsPastTwoLines() async {
        func frame(_ title: String) async -> CGRect? {
            let v = PrintTitleLines(title: title, detail: nil).frame(width: 300).padding(.leading, 20)
            return await HostedUI.identifiers(in: v).last { $0.identifier == "printTitle" }?.frame
        }
        let short = await frame("Benchy")
        let long = await frame(String(repeating: "Dragon with a very long name ", count: 10))
        XCTAssertNotNil(short); XCTAssertNotNil(long)
        XCTAssertEqual(long?.minX ?? -1, short?.minX ?? -2, accuracy: 0.5, "the first characters are at the leading edge")
        XCTAssertLessThan(long?.height ?? 999, (short?.height ?? 0) * 2.3, "a long name wraps to two lines, no more")
    }

    /// THE CAMERA IS SECONDARY: a printing row offers a small camera button when the printer has a camera, and none when it
    /// has not. MUTATION: remove the `CameraButton` from `runningRow`, or make `isOffered` ignore the camera count.
    func testAPrintingRowOffersTheLiveCameraAsAButtonOnlyWhenThereIsACamera() async throws {
        XCTAssertTrue(CameraButton.isOffered(cameras: 1, offline: false))
        XCTAssertFalse(CameraButton.isOffered(cameras: 0, offline: false))
        XCTAssertFalse(CameraButton.isOffered(cameras: 1, offline: true))
        var cam = try HubCoding.decode(Printer.self, from: Data(Fixtures.printerJSON.utf8))
        cam.id = "sv08"; cam.name = "SV08"
        var bare = cam; bare.id = "u1"; bare.name = "U1"; bare.cameras = []
        let withCam = await jobs(runs: [], printers: [cam], queueReady: true)
        XCTAssertTrue(HostedUI.ids(withCam).contains("cameraButton-sv08"), "\(HostedUI.ids(withCam))")
        let without = await jobs(runs: [], printers: [bare], queueReady: true)
        XCTAssertTrue(HostedUI.ids(without).contains("jobsNow-u1"))
        XCTAssertFalse(HostedUI.ids(without).contains("cameraButton-u1"))
    }

    // MARK: Print again, and Print on a different printer

    private func elsewhereAnswer(model: Bool = true) -> PrintElsewhere {
        PrintElsewhere(printedOn: .init(id: "sv08-max", name: "SV08 Max"),
                       model: model ? .init(path: "library/models/z.3mf", name: "Borealis dragon") : nil,
                       noModel: model ? nil : "The model for this print isn't on your Mac.", coloursNeeded: 2, any: model,
                       printers: [.init(id: "voron", name: "Voron 2.4", can: true, when: "now"),
                                  .init(id: "a1", name: "Bambu A1", can: false, why: "Needs 2 colours; the A1 has 1.")])
    }

    /// OPTIMISE GOES TO THE ONE MODEL PAGE WITH THAT PRINTER CHOSEN, and only for a row that can take it.
    /// MUTATION: drop `printerId`/`choosesPrinter` from `request`, or drop `guard row.can` -> red.
    func testOptimiseOpensTheModelPageOnThatPrinterAndNeverForARowThatCannot() throws {
        let a = elsewhereAnswer()
        let req = try XCTUnwrap(ReprintElsewhereLogic.request(a, row: a.printers[0]))
        XCTAssertEqual(req.path, "library/models/z.3mf")
        XCTAssertEqual(req.printerId, "voron")
        XCTAssertTrue(req.choosesPrinter)
        XCTAssertNil(ReprintElsewhereLogic.request(a, row: a.printers[1]), "a row that cannot has no page")
        XCTAssertNil(ReprintElsewhereLogic.request(elsewhereAnswer(model: false), row: a.printers[0]), "no model, nothing to open")
        XCTAssertNil(ReprintElsewhereLogic.whyNot(a.printers[0]))
        XCTAssertEqual(ReprintElsewhereLogic.whyNot(a.printers[1]), "Needs 2 colours; the A1 has 1.")
    }

    /// The footnote must name the printer and say the other printers are prepared again. MUTATION: put "Nothing starts from here" back -> red.
    func testTheReprintFootnoteIsTrue() {
        let t = ReprintElsewhereLogic.footnote(printerName: "SV08 Max")
        XCTAssertTrue(t.contains("SV08 Max") && t.contains("prepared again"), t)
        XCTAssertFalse(t.contains("Nothing starts"))
    }

    /// THE LIST IS NOT ASKED FOR UNTIL TAPPED, and a refusal is said in words with a way to retry.
    /// MUTATION: have `load` swallow the error (phase stays `.loading`) -> red.
    func testTheElsewhereListLoadsOnDemandAndFailsInWords() async throws {
        let m = ReprintElsewhereModel()
        XCTAssertEqual(m.phase, .idle)
        let r = run("a", "complete", on: "sv08-max")
        await m.load(hub: MockHub(ticking: false), run: r)
        guard case .loaded(let ans) = m.phase else { return XCTFail("\(m.phase)") }
        XCTAssertNotNil(ans.model)
        await m.load(hub: nil, run: r)
        guard case .failed(let why) = m.phase else { return XCTFail() }
        XCTAssertFalse(why.isEmpty)
    }
}

/// A print that stopped or failed offers its kept file.
final class KeptFileOfAnUnfinishedPrintTests: XCTestCase {
    private let kept = PrintFiles(gcode: .init(state: "kept", name: "GD2_H3C_Head_57h", path: "/hub/GD2_H3C_Head_57h.gcode.3mf"))

    /// MUTATION: drop the `.stopped || .failed` guard (return the request for every outcome) and the finished case goes red;
    /// make it return nil for `.stopped` and the first assertion goes red.
    func testAStoppedOrFailedPrintOpensItsKeptFile() throws {
        for outcome in [RecordingOutcome.stopped, .failed] {
            let r = try XCTUnwrap(JobsLogic.keptFileLayers(outcome: outcome, files: kept, fallbackName: "x"), "\(outcome) \(String(describing: kept)) \(String(describing: PrintFilesCardContent.keptGcodePath(kept)))")
            XCTAssertEqual(r.path, "/hub/GD2_H3C_Head_57h.gcode.3mf")
            XCTAssertEqual(r.name, "GD2_H3C_Head_57h")
        }
        XCTAssertNil(JobsLogic.keptFileLayers(outcome: .finished, files: kept, fallbackName: "x"), "a finished print keeps its model card")
        // MUTATION: ignore `modelCard` -> a finished print whose model nobody knows has no way to its kept file.
        XCTAssertEqual(JobsLogic.keptFileLayers(outcome: .finished, files: kept, fallbackName: "x", modelCard: false)?.path, "/hub/GD2_H3C_Head_57h.gcode.3mf")
    }

    /// MUTATION: take ".gcode.3mf" out of `LayerSource.gcodeSuffixes` -> a Bambu print's kept file offers no layers (the H3C case).
    func testABambuPrintFileHasLayersButAPlainModelDoesNot() {
        XCTAssertTrue(LayerSource.isGcode("/x/GD2_H3C_Head_57h.gcode.3mf"))
        XCTAssertFalse(LayerSource.isGcode("/x/Benchy.3mf"))
    }

    func testNothingIsOfferedWhenTheHubHoldsNoCopy() {
        XCTAssertNil(JobsLogic.keptFileLayers(outcome: .stopped, files: nil, fallbackName: "x"))
        XCTAssertNil(JobsLogic.keptFileLayers(outcome: .failed, files: PrintFiles(gcode: .init(state: "gone")), fallbackName: "x"))
    }
}
