import XCTest

/// History is one row per PRINT. Set `PP_SHOTS_DIR` (as `TEST_RUNNER_PP_SHOTS_DIR`) to also save a PNG.
final class HistoryUITests: XCTestCase {
    func testHistoryShowsOnePrintPerRowInPlainEnglish() throws {
        let app = XCUIApplication()
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
        XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 15))
        app.tabBars.buttons["Jobs"].tap()
        // The mock's SV08 print is still running, so it is shown ONCE, under "Printing now" from the live
        // printer, and not again as a finished one (it is recorded in three segments; the hub groups them).
        // The queue above (with a picture beside every entry) can push this row below the fold of a lazy List, where it
        // is not in the accessibility tree at all, so reach it the way a person does: by scrolling.
        let running = app.descendants(matching: .any)["queueRow-sv08-max"].firstMatch
        for _ in 0..<6 where !running.exists { app.swipeUp() }
        XCTAssertTrue(running.waitForExistence(timeout: 10))
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label ==[c] %@", "Printing now")).firstMatch.exists, "headings are drawn in capitals")
        // Finished prints sit below the "Now" divider, in a lazy list: scroll to them.
        let finished = app.buttons["print-u1-0416"]
        for _ in 0..<8 where !finished.exists { app.swipeUp() }
        XCTAssertTrue(finished.exists)
        XCTAssertFalse(app.buttons["print-sv08-0932"].exists, "a running print is not repeated as a finished one")
        XCTAssertFalse(app.buttons["print-sv08-0932-part2"].exists)
        XCTAssertTrue(app.staticTexts["Finished"].exists)
        XCTAssertFalse(app.staticTexts["unknown"].exists)
        XCTAssertTrue(app.buttons["reprint-u1-0416"].exists, "a finished print offers Print again / Add to queue")
        if let d = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !d.isEmpty {
            try FileManager.default.createDirectory(atPath: d, withIntermediateDirectories: true)
            Thread.sleep(forTimeInterval: 1.5)
            try XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(d)/history.png"))
        }
    }
}
