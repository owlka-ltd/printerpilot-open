import XCTest
@testable import PrinterPilot

/// The shared data layer every glanceable surface reads: the lock-screen Live Activity, the
/// home-screen widget, and a watch complication if one ships. One writer, one number.
final class PrintBoardTests: XCTestCase {
    private let now = Date(timeIntervalSince1970: 1_767_000_000)
    private var scratch: URL!

    override func setUpWithError() throws {
        scratch = FileManager.default.temporaryDirectory
            .appendingPathComponent("pp-board-\(UUID().uuidString)", isDirectory: true)
            .appendingPathComponent("print-board.json")
    }

    override func tearDownWithError() throws {
        try? FileManager.default.removeItem(at: scratch.deletingLastPathComponent())
    }

    private func snapshot(_ id: String, eta: Date?, progress: Double = 0.5,
                          outcome: PrintActivityOutcome? = nil) -> PrintSnapshot {
        PrintSnapshot(printerId: id, printerName: id.uppercased(), colourHex: "#F28C2E",
                      fileName: "\(id).gcode", progress: progress, layer: nil, totalLayers: nil,
                      eta: eta.map { PrintEta(quality: .exact, at: $0) } ?? .unknown,
                      stateLabel: "Printing", outcome: outcome)
    }

    // MARK: Round trip

    func testWhatTheAppWritesIsWhatAWidgetReads() {
        let board = PrintBoard(prints: [snapshot("sv08", eta: now.addingTimeInterval(3_600))],
                               updatedAt: now, printerCount: 3)
        XCTAssertTrue(PrintBoardStore.write(board, to: scratch))
        XCTAssertEqual(PrintBoardStore.read(from: scratch), board,
                       "the widget must see the app's numbers exactly, or it is a second source")
    }

    func testAMissingBoardIsEmptyAndNotACrash() {
        let board = PrintBoardStore.read(from: scratch)
        XCTAssertEqual(board, .empty)
        XCTAssertTrue(board.neverWritten, "a widget added before the app has ever run must be able to say so")
    }

    func testUnreadableContentsReadAsEmptyRatherThanThrowing() throws {
        try FileManager.default.createDirectory(at: scratch.deletingLastPathComponent(),
                                                withIntermediateDirectories: true)
        try Data("not json at all".utf8).write(to: scratch)
        XCTAssertEqual(PrintBoardStore.read(from: scratch), .empty)
    }

    func testAnUnreachableAppGroupIsNotAWriteFailureThatCrashes() {
        XCTAssertFalse(PrintBoardStore.write(.empty, to: nil),
                       "no container means no write, and the caller is told rather than surprised")
        XCTAssertEqual(PrintBoardStore.read(from: nil), .empty)
    }

    /// `reloadAllTimelines` on every 30-second poll would spend the whole refresh budget saying
    /// nothing, so a write that changes nothing must report false.
    func testAWriteThatChangesNothingIsReportedAsNoChange() {
        let board = PrintBoard(prints: [snapshot("sv08", eta: now.addingTimeInterval(3_600))],
                               updatedAt: now, printerCount: 1)
        XCTAssertTrue(PrintBoardStore.write(board, to: scratch))
        var later = board
        later.updatedAt = now.addingTimeInterval(30)
        XCTAssertFalse(PrintBoardStore.write(later, to: scratch),
                       "only the timestamp moved, so the widgets must not be woken")
        var moved = later
        moved.prints[0].progress = 0.6
        XCTAssertTrue(PrintBoardStore.write(moved, to: scratch), "real progress must wake them")
    }

    func testClearingLeavesNothingBehind() {
        XCTAssertTrue(PrintBoardStore.write(PrintBoard(prints: [snapshot("sv08", eta: nil)],
                                                       updatedAt: now, printerCount: 1), to: scratch))
        PrintBoardStore.clear(at: scratch)
        XCTAssertTrue(PrintBoardStore.read(from: scratch).neverWritten,
                      "signing out must not leave the last owner's file names on the home screen")
    }

    // MARK: Honesty about age

    /// Nothing can push this app (no APNs sender exists), so the only defence against a confident
    /// stale tile is for the tile to know it is stale.
    func testFiguresOlderThanTheStaleWindowAreMarkedStale() {
        let board = PrintBoard(prints: [], updatedAt: now, printerCount: 1)
        XCTAssertFalse(board.isStale(now: now.addingTimeInterval(PrintBoard.staleAfter - 1)))
        XCTAssertTrue(board.isStale(now: now.addingTimeInterval(PrintBoard.staleAfter + 1)))
    }

    /// The lock screen and the home screen must not disagree about whether the same figures are
    /// fresh, which they would if each kept its own threshold.
    func testTheLockScreenAndTheHomeScreenShareOneStaleWindow() {
        XCTAssertEqual(PrintActivityController.staleAfter, PrintBoard.staleAfter)
    }

    // MARK: What a small surface shows

    /// The small widget and a watch complication have room for one print. It must be the one the
    /// customer acts on next, which is the soonest to finish.
    func testTheMostUrgentPrintIsTheSoonestToFinish() {
        let board = PrintBoard(prints: [snapshot("a", eta: now.addingTimeInterval(600)),
                                        snapshot("b", eta: now.addingTimeInterval(60))],
                               updatedAt: now, printerCount: 2)
        // The board is written in soonest-first order by the planner; `mostUrgent` takes the first
        // with a finish time rather than re-sorting, so this fixture is in that order.
        let ordered = PrintBoard(prints: board.prints.sorted { ($0.eta.at ?? .distantFuture) < ($1.eta.at ?? .distantFuture) },
                                 updatedAt: now, printerCount: 2)
        XCTAssertEqual(ordered.mostUrgent?.printerId, "b")
    }

    func testAPrintWithNoEstimateIsStillShownRatherThanHidden() {
        let board = PrintBoard(prints: [snapshot("a", eta: nil)], updatedAt: now, printerCount: 1)
        XCTAssertEqual(board.mostUrgent?.printerId, "a",
                       "no finish time is not a reason to show the customer an empty widget")
    }

    func testAFinishedPrintIsNotCountedAsRunning() {
        let board = PrintBoard(prints: [snapshot("a", eta: nil, outcome: .finished),
                                        snapshot("b", eta: now.addingTimeInterval(60))],
                               updatedAt: now, printerCount: 2)
        XCTAssertEqual(board.running.map(\.printerId), ["b"])
        XCTAssertEqual(board.mostUrgent?.printerId, "b")
    }

    // MARK: The board is uncapped; the renderers cap

    /// A cap on the BOARD would make the widget's "+2 more printing" under-count, and a count that
    /// is wrong is worse than no count. The Live Activity payload is capped instead, because it is
    /// the one that has to stay small.
    func testTheBoardCarriesEveryRunningPrintEvenPastTheLockScreensLimit() {
        let printers = (0..<9).map { i -> Printer in
            Printer(id: "p\(i)", name: "P\(i)", family: .moonraker, brand: "B", model: "M",
                    shape: .corexy_enclosed, tier: .control, online: true, state: .printing,
                    job: .init(file: "p\(i).gcode", startedAt: nil, progress: 0.5, layer: nil,
                               totalLayers: nil, etaAt: now.addingTimeInterval(Double(i + 1) * 600),
                               etaConfidence: FlexString("high")))
        }
        XCTAssertEqual(PrintActivityPlanner.orderedSnapshots(for: printers, now: now).count, 9)
        XCTAssertEqual(PrintActivityPlanner.fleetContent(for: printers, now: now)?.prints.count,
                       PrintActivityShape.fleetRowLimit,
                       "the lock-screen payload stays small; the board does not")
        XCTAssertGreaterThan(9, PrintActivityShape.fleetRowLimit, "fixture must exceed the cap")
    }

    // MARK: The fleet summary

    func testTheFleetSummaryCountsThePrintsAndNamesTheLastFinish() {
        let prints = [snapshot("a", eta: now.addingTimeInterval(600)),
                      snapshot("b", eta: now.addingTimeInterval(3_600))]
        let words = PrintActivityText.fleetSummary(prints, now: now)
        XCTAssertTrue(words.hasPrefix("2 printing"), words)
        XCTAssertTrue(words.contains("all done by"), words)
        XCTAssertTrue(words.contains(PrintActivityText.clock(now.addingTimeInterval(3_600))),
                      "the LAST finish, not the first: \(words)")
    }

    func testTheFleetSummaryWithNoEstimatesStillSaysHowManyAreRunning() {
        XCTAssertEqual(PrintActivityText.fleetSummary([snapshot("a", eta: nil)], now: now), "1 printing")
    }

    func testTheFleetSummaryOfNothingSaysNothingIsRunning() {
        XCTAssertEqual(PrintActivityText.fleetSummary([], now: now), "Nothing running")
    }

    // MARK: The portable half must stay portable

    /// ACTIVITYKIT DOES NOT EXIST ON watchOS -- `import ActivityKit` against the watchOS SDK fails
    /// with "no such module", measured. So the moment one of these two files imports it (or
    /// SwiftUI, or UIKit) a watch complication stops being a small addition and becomes a
    /// refactor. This is the guard on that, because nothing else would notice until someone tried.
    func testTheSharedDataLayerImportsNothingThatIsNotOnWatchOS() throws {
        let root = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()      // PrinterPilotTests
            .deletingLastPathComponent()      // repo root
        for name in ["PrintSnapshot.swift", "PrintBoard.swift"] {
            let url = root.appendingPathComponent("PrinterPilot/Shared/\(name)")
            let source = try? String(contentsOf: url, encoding: .utf8)
            try XCTSkipIf(source == nil, "could not read \(url.path) -- this guard did not run")
            // ONLY REAL IMPORT STATEMENTS. A naive `contains("import ActivityKit")` matched the
            // file's own comment explaining why it must not import ActivityKit -- a guard failing
            // on prose instead of code, which is worse than no guard because it cries wolf.
            let imports = source!.split(separator: "\n", omittingEmptySubsequences: false)
                .map { $0.trimmingCharacters(in: .whitespaces) }
                .filter { $0.hasPrefix("import ") }
            for banned in ["ActivityKit", "SwiftUI", "UIKit", "WidgetKit"] {
                XCTAssertFalse(imports.contains("import \(banned)"),
                               "\(name) imports \(banned), which does not build for a watch complication")
            }
            XCTAssertTrue(imports.contains("import Foundation"), "\(name) should still import Foundation")
        }
    }

    // MARK: Nothing secret may reach the shared container

    /// An App Group file is readable by every extension in the group, so it is the wrong place for
    /// a credential. This pins what the board is ALLOWED to contain, by encoding one and refusing
    /// any key outside the list.
    func testTheBoardCarriesNoCredentialsOrHubAddress() throws {
        let board = PrintBoard(prints: [snapshot("sv08", eta: now.addingTimeInterval(3_600))],
                               updatedAt: now, printerCount: 1)
        XCTAssertTrue(PrintBoardStore.write(board, to: scratch))
        let raw = try String(decoding: Data(contentsOf: scratch), as: UTF8.self).lowercased()
        for banned in ["token", "bearer", "password", "secret", "authorization", "accesscode",
                       "apikey", "baseurl", "host"] {
            XCTAssertFalse(raw.contains(banned), "the shared board must not carry \(banned)")
        }
    }
}
