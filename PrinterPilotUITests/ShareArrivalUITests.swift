import XCTest

/// A model arriving through the share route, against the MockHub. The inbox is a scratch folder that the
/// app wipes on launch and fills from `--seed-inbox-*`, through the same store a real share writes to.
final class ShareArrivalUITests: XCTestCase {
    let app = XCUIApplication()

    private func launch(_ extra: [String]) {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"] + extra
        app.launch()
    }

    private func element(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }
    private func anyWithPrefix(_ prefix: String) -> XCUIElement {
        app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH %@", prefix)).firstMatch
    }

    func testNoSeedNoSheet() {
        launch([])
        XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 15))
        XCTAssertFalse(element("arrivalSheet").waitForExistence(timeout: 2))
    }

    func testSeededFileSurfacesTheSheetAndAddPutsItInMake() {
        launch(["--seed-inbox-3mf"])
        XCTAssertTrue(element("arrivalSheet").waitForExistence(timeout: 15), "the arrival sheet appears on launch")
        XCTAssertTrue(app.staticTexts["Owl nightlight L35.3mf"].exists, "it names the file")
        XCTAssertTrue(element("arrivalKnown").exists)
        XCTAssertTrue(element("arrivalNotNowButton").exists)
        element("arrivalAddButton").tap()
        let line = element("arrivalAddedLine")
        XCTAssertTrue(line.waitForExistence(timeout: 10))
        XCTAssertEqual(line.label, "Added to your Library.")
        XCTAssertTrue(element("adaptSentence").waitForExistence(timeout: 10), "the hub's answer is shown when it gives one")
        element("adaptLeaveButton").tap()   // "Leave it alone" is the exit while the offer is showing
        XCTAssertFalse(element("arrivalSheet").waitForExistence(timeout: 2))
        // BEHIND THE OPEN DOOR. The hub puts an added FILE in the customer's PrinterPilot folder, so the row
        // carrying the pill is a folder row rather than a Library row -- the pill came with it, which is what
        // this still pins.
        app.openWhatYouAlreadyHave()
        XCTAssertTrue(anyWithPrefix("justAddedPill-").waitForExistence(timeout: 10), "newly imported model is at the top, marked just added")
        XCTAssertTrue(app.staticTexts["Just added"].exists || app.otherElements["Just added"].exists)
        XCTAssertFalse(element("makeWaiting").exists, "nothing is left waiting")
    }

    func testNotNowLeavesTheModelWaitingRatherThanDroppingIt() {
        launch(["--seed-inbox-link"])
        XCTAssertTrue(element("arrivalSheet").waitForExistence(timeout: 15))
        element("arrivalNotNowButton").tap()
        XCTAssertFalse(element("arrivalSheet").waitForExistence(timeout: 2))
        app.tabBars.buttons["Make"].tap()
        let waiting = element("makeWaiting")
        XCTAssertTrue(waiting.waitForExistence(timeout: 10), "it is still in the inbox, and Make says so")
        waiting.tap()
        XCTAssertTrue(element("arrivalSheet").waitForExistence(timeout: 5), "and it can be brought back")
    }

    func testStlSheetSaysThereIsNoOriginToRead() {
        launch(["--seed-inbox-stl"])
        XCTAssertTrue(element("arrivalSheet").waitForExistence(timeout: 15))
        XCTAssertTrue(app.staticTexts.containing(NSPredicate(format: "label CONTAINS 'nothing for me to read'")).firstMatch.exists)
    }

    func testLinkIsAddedAsABookmarkAndNothingElse() {
        launch(["--seed-inbox-link"])
        XCTAssertTrue(element("arrivalSheet").waitForExistence(timeout: 15))
        // This asserted "Nothing has been downloaded", which was untrue: the sheet fetches
        // the page's thumbnail to show it. The test was pinning the false claim, so fixing
        // the copy correctly broke it. It now pins the honest one.
        XCTAssertTrue(app.staticTexts.containing(NSPredicate(format: "label CONTAINS 'No model file has been downloaded'")).firstMatch.exists)
        XCTAssertFalse(app.staticTexts.containing(NSPredicate(format: "label CONTAINS 'Nothing has been downloaded'")).firstMatch.exists,
                       "the overstated claim must not come back")
        XCTAssertTrue(element("arrivalSource").label.contains("MakerWorld"))
        element("arrivalAddButton").tap()
        XCTAssertTrue(element("arrivalAddedLine").waitForExistence(timeout: 10))
        XCTAssertFalse(element("adaptSentence").exists, "a bookmark has no file to inspect")
        element("arrivalDoneButton").tap()
        // A LINK HAS NO FILE, so it is not in the folder and is still a Library row -- below the folder listing,
        // behind the open door. That is the whole reason the Library listing was filtered rather than deleted.
        app.openWhatYouAlreadyHave()
        let row = anyWithPrefix("libraryItem-imp-")
        var swipes = 0
        while !row.exists && swipes < 16 { app.swipeUp(); swipes += 1 }
        XCTAssertTrue(row.exists)
        XCTAssertTrue(row.label.contains("Link, not downloaded"))
    }

    func testHubWithoutAdaptStillAddsSilently() {
        launch(["--seed-inbox-3mf", "--mockhub-no-adapt"])
        XCTAssertTrue(element("arrivalSheet").waitForExistence(timeout: 15))
        element("arrivalAddButton").tap()
        XCTAssertTrue(element("arrivalAddedLine").waitForExistence(timeout: 10))
        XCTAssertFalse(element("adaptSentence").exists)
        XCTAssertFalse(element("adaptOffer").exists, "no adapt on this hub, so no offer")
        XCTAssertFalse(element("arrivalError").exists, "a 404 from inspect is not shown as an error")
        XCTAssertTrue(element("arrivalDoneButton").exists, "the plain Done is the exit")
    }

    func testHubWithoutImportKeepsTheModelAndSaysSo() {
        launch(["--seed-inbox-3mf", "--mockhub-no-import"])
        XCTAssertTrue(element("arrivalSheet").waitForExistence(timeout: 15))
        element("arrivalAddButton").tap()
        XCTAssertTrue(element("arrivalError").waitForExistence(timeout: 10))
        XCTAssertFalse(element("arrivalAddedLine").exists)
        element("arrivalNotNowButton").tap()
        app.tabBars.buttons["Make"].tap()
        XCTAssertTrue(element("makeWaiting").waitForExistence(timeout: 10), "still waiting, not lost")
    }
}

/// Opt-in screenshots of the arrival sheet, light and dark. Set `TEST_RUNNER_PP_SHOTS_DIR` to run.
final class ShareArrivalScreenshotTests: XCTestCase {
    func testArrivalSheetShots() throws {
        guard let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty else {
            throw XCTSkip("PP_SHOTS_DIR not set; screenshots are opt-in")
        }
        try FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        // Appearance is the simulator's: run once per appearance (`simctl ui <udid> appearance light|dark`)
        // and name the files with PP_SHOTS_SUFFIX.
        let scheme = ProcessInfo.processInfo.environment["PP_SHOTS_SUFFIX"] ?? "light"
        do {
            for (variant, seed) in [("file-3mf", "--seed-inbox-3mf"), ("file-stl", "--seed-inbox-stl"), ("link", "--seed-inbox-link")] {
                let app = XCUIApplication()
                app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state", seed]
                app.launch()
                XCTAssertTrue(app.descendants(matching: .any)["arrivalSheet"].firstMatch.waitForExistence(timeout: 15))
                Thread.sleep(forTimeInterval: 1.5)
                try XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir)/arrival-\(variant)-\(scheme).png"))
                if variant == "link" {
                    app.buttons["arrivalAddButton"].tap()
                    XCTAssertTrue(app.descendants(matching: .any)["arrivalAddedLine"].firstMatch.waitForExistence(timeout: 10))
                    try XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir)/arrival-link-added-\(scheme).png"))
                    app.buttons["arrivalDoneButton"].tap()
                    app.tabBars.buttons["Make"].tap()
                    Thread.sleep(forTimeInterval: 1.5)
                    try XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir)/make-just-added-\(scheme).png"))
                }
                app.terminate()
            }
        }
    }
}
