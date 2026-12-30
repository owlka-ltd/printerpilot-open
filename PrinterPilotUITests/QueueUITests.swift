import XCTest

/// The real Queue and Make tabs, in the simulator, against the built-in MockHub. Its queue holds a 412 MB "Dragon"
/// (named for the Prusa Core One, which the mock says has 380 MB free) ahead of a 3 MB cable organiser, with the
/// Core One idle: so the Core One is offered the dragon, and Start on it must be refused in words.
final class QueueUITests: XCTestCase {
    let app = XCUIApplication()

    override func setUpWithError() throws {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
    }

    override func tearDownWithError() throws { app.terminate() }

    private func element(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }
    private func openQueue() {
        app.tabBars.buttons["Jobs"].tap()
        XCTAssertTrue(element("queueEntry-q-dragon").waitForExistence(timeout: 10), "the queue lists what is lined up")
    }

    func testTheQueueShowsWhoIsFreeAndWhatIsNext() {
        openQueue()
        let ready = element("queueReady-q-dragon")
        XCTAssertTrue(ready.exists)
        XCTAssertTrue(app.staticTexts["Prusa Core One is free. Start Dragon, full plate?"].exists, "the hub's own sentence")
        XCTAssertTrue(element("queueEntry-q-cable").exists)
        // Below the fold of a lazy List the row is not in the accessibility tree: scroll to it, as a person would.
        for _ in 0..<6 where !element("queueRow-sv08-max").exists { app.swipeUp() }
        XCTAssertTrue(element("queueRow-sv08-max").exists, "what is printing now is still shown below")
        XCTAssertFalse(app.staticTexts["Coming soon"].exists)
    }

    func testAFileThatDoesNotFitIsRefusedOnScreenAndStaysInTheQueue() {
        openQueue()
        // Print opens the start sheet; its Start is what sends.
        app.buttons["queueStart-q-dragon"].tap()
        XCTAssertTrue(app.buttons["startPrint"].waitForExistence(timeout: 10), "Print opens the start sheet")
        app.buttons["startPrint"].tap()
        XCTAssertTrue(element("startProblem").waitForExistence(timeout: 10), "the refusal is said in the sheet")
        app.buttons["Close"].tap()
        let why = element("queueStartProblem-q-dragon")
        XCTAssertTrue(why.waitForExistence(timeout: 10), "a refusal must be visible on the phone, not only in a log")
        XCTAssertTrue(why.label.contains("412 MB") && why.label.contains("380 MB free"), why.label)
        XCTAssertTrue(why.label.contains("nothing was deleted") || why.label.contains("Nothing was sent"), why.label)
        XCTAssertTrue(element("queueEntry-q-dragon").exists, "the entry stays where it was")
    }

    func testRemoveByAswipeThenStartTheNextJob() {
        openQueue()
        element("queueEntry-q-dragon").swipeLeft()
        app.buttons["queueRemove-q-dragon"].tap()
        XCTAssertTrue(element("queueReady-q-cable").waitForExistence(timeout: 10), "the next job is now offered")
        XCTAssertFalse(element("queueEntry-q-dragon").exists)
        app.buttons["queueStart-q-cable"].tap()
        XCTAssertTrue(app.buttons["startPrint"].waitForExistence(timeout: 10), "Print opens the start sheet")
        app.buttons["startPrint"].tap()
        let gone = NSPredicate(format: "exists == false")
        expectation(for: gone, evaluatedWith: element("queueEntry-q-cable"))
        waitForExpectations(timeout: 20)
    }

    func testAddingAPreparedFileFromTheQueueTab() {
        openQueue()
        app.buttons["queueAdd"].tap()
        let row = element("queueCandidate-adapt-badge")
        XCTAssertTrue(row.waitForExistence(timeout: 10))
        row.tap()
        XCTAssertTrue(app.staticTexts["Adding it does not start anything. When a printer is free, the app asks first."].waitForExistence(timeout: 5))
        app.buttons["queueAddConfirm"].tap()
        XCTAssertTrue(app.staticTexts["PTA badge"].waitForExistence(timeout: 10), "it is in the queue now")
    }

    func testTheMakeTabOffersPreparedFilesAndOpensTheSameSheet() {
        app.tabBars.buttons["Make"].tap()
        XCTAssertTrue(element("makeReady-adapt-badge").waitForExistence(timeout: 10))
        app.buttons["makeAddToQueue-adapt-badge"].tap()
        XCTAssertTrue(app.buttons["queueAddConfirm"].waitForExistence(timeout: 5))
    }
}

/// An older hub with no queue must say so, not show an empty list.
final class QueueUnavailableUITests: XCTestCase {
    func testAHubWithNoQueueSaysSoInWords() {
        let app = XCUIApplication()
        app.launchArguments = ["--uitesting", "--mockhub", "--mockhub-no-queue", "--reset-ui-state"]
        app.launch()
        app.tabBars.buttons["Jobs"].tap()
        let msg = app.descendants(matching: .any)["queueUnavailable"].firstMatch
        XCTAssertTrue(msg.waitForExistence(timeout: 10))
        XCTAssertFalse(app.descendants(matching: .any)["queueEmptyList"].firstMatch.exists, "not an empty queue: this hub has none")
        app.terminate()
    }
}

/// Browsing the Mac from the phone (docs/HUB-API-CONTRACT.md, "Files"), against the MockHub's fixture Mac. The Add button opened a
/// sheet with no way to choose a file.
final class MacFileBrowserUITests: XCTestCase {
    let app = XCUIApplication()

    override func setUpWithError() throws {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
    }

    override func tearDownWithError() throws { app.terminate() }

    private func element(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }

    func testJobsAddAFileBrowsesTheMacAndQueuesAGcodeFile() {
        app.tabBars.buttons["Jobs"].tap()
        XCTAssertTrue(element("queueEntry-q-dragon").waitForExistence(timeout: 10))
        app.buttons["queueAdd"].tap()
        let choose = element("queueChooseFile")
        XCTAssertTrue(choose.waitForExistence(timeout: 10), "the sheet has no way to choose a file")
        choose.tap()
        XCTAssertTrue(element("place-desktop").waitForExistence(timeout: 10), "the Mac's Desktop is a place")
        XCTAssertTrue(element("place-downloads").exists)
        XCTAssertTrue(element("place-gdrive").exists, "a cloud drive found on the Mac is a place")
        XCTAssertTrue(element("placePhone").exists, "the phone and iCloud route is kept as one of the places")
        element("place-desktop").tap()
        XCTAssertTrue(element("file-Prints").waitForExistence(timeout: 10))
        element("file-Prints").tap()
        let gcode = element("file-phone-stand.gcode")
        XCTAssertTrue(gcode.waitForExistence(timeout: 10))
        gcode.tap()
        // Desktop/Prints is outside the PrinterPilot folder, so the move/copy/leave question comes first now.
        // The printer picker it used to go straight to is still there, one screen further on.
        answerLeaveItWhereItIs(app)
        let printer = element("gcodeMadeFor-core-one")
        XCTAssertTrue(printer.waitForExistence(timeout: 10), "a G-code file must ask which printer it was made for")
        printer.tap()
        XCTAssertTrue(app.staticTexts["phone-stand.gcode"].waitForExistence(timeout: 10), "it is in the queue now")
    }

    func testMakeOpenAFileShowsTheSamePlacesAndBackWalksUp() {
        openMakeSource(app, "prepare").tap()
        XCTAssertTrue(element("place-desktop").waitForExistence(timeout: 10))
        element("place-desktop").tap()
        XCTAssertTrue(element("file-Prints").waitForExistence(timeout: 10))
        element("file-Prints").tap()
        XCTAssertTrue(element("file-gear.stl").waitForExistence(timeout: 10))
        element("fileBrowserBack").tap()
        XCTAssertTrue(element("file-benchy.3mf").waitForExistence(timeout: 10), "Back goes up one folder")
        element("fileBrowserBack").tap()
        XCTAssertTrue(element("place-desktop").waitForExistence(timeout: 10), "from the top of a place, Back lists the places")
    }
}

/// A Mac with no cloud-drive folder must SAY so, not simply lack the section. The user was told Drive worked out of the box.
final class CloudDrivesMissingUITests: XCTestCase {
    func testNoCloudDriveOnTheMacIsSaidInWordsAndPointsAtTheFilesRoute() {
        let app = XCUIApplication()
        app.launchArguments = ["--uitesting", "--mockhub", "--mockhub-no-cloud", "--reset-ui-state"]
        app.launch()
        app.tabBars.buttons["Jobs"].tap()
        let add = app.buttons["queueAdd"]
        XCTAssertTrue(add.waitForExistence(timeout: 15))
        add.tap()
        app.descendants(matching: .any)["queueChooseFile"].firstMatch.tap()
        let note = app.descendants(matching: .any)["cloudDrivesMissingNote"].firstMatch
        XCTAssertTrue(note.waitForExistence(timeout: 10), "no cloud drive found must be said, not left as a missing section")
        XCTAssertFalse(app.descendants(matching: .any)["place-gdrive"].firstMatch.exists)
        XCTAssertTrue(app.descendants(matching: .any)["placePhoneHint"].firstMatch.exists)
        if let dir = ProcessInfo.processInfo.environment["PP_SHOT_DIR"] {
            try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: dir + "/no-cloud.png"))
        }
        app.terminate()
    }
}
