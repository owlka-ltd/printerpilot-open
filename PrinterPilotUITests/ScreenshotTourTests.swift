import XCTest

/// Walks every main screen against the MockHub and writes PNGs to the directory named in
/// `PP_SHOTS_DIR` (pass it as `TEST_RUNNER_PP_SHOTS_DIR` to xcodebuild). Skipped otherwise,
/// so a normal test run does not write files.
final class ScreenshotTourTests: XCTestCase {
    private var dir: String!
    private let app = XCUIApplication()

    override func setUpWithError() throws {
        continueAfterFailure = false
        guard let d = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !d.isEmpty else {
            throw XCTSkip("PP_SHOTS_DIR not set; screenshot tour is opt-in")
        }
        dir = d
        try FileManager.default.createDirectory(atPath: d, withIntermediateDirectories: true)
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
    }

    private func shot(_ name: String, settle: TimeInterval = 1.2) {
        Thread.sleep(forTimeInterval: settle)
        let png = XCUIScreen.main.screenshot().pngRepresentation
        try? png.write(to: URL(fileURLWithPath: "\(dir!)/\(name).png"))
    }

    private func scrollTo(_ element: XCUIElement, maxSwipes: Int = 8) {
        var n = 0
        while !element.isHittable && n < maxSwipes { app.swipeUp(); n += 1 }
    }

    private func scrollTop() { for _ in 0..<10 { app.swipeDown() } }

    /// Opt-in probe: every tab, loading and settled, scrolled, empty. Used to look for the green stripe.
    func testStripeProbe() {
        let tabs = app.tabBars.firstMatch
        for (label, args) in [("full", ["--mockhub"]), ("one", ["--mockhub-one"]), ("empty", ["--mockhub", "--mockhub-no-queue", "--mockhub-no-library"])] {
            app.terminate()
            app.launchArguments = ["--uitesting", "--reset-ui-state"] + args
            app.launch()
            shot("s-\(label)-0-launch", settle: 0.0)
            XCTAssertTrue(tabs.waitForExistence(timeout: 15))
            shot("s-\(label)-1-printers", settle: 2.5)
            app.swipeUp(); app.swipeUp()
            shot("s-\(label)-2-printers-scrolled")
            app.swipeDown(); app.swipeDown()
            shot("s-\(label)-3-cameras", settle: 2.0)
            tabs.buttons["Make"].tap()
            shot("s-\(label)-4-make", settle: 0.2)
            shot("s-\(label)-4b-make", settle: 2.0)
            app.swipeUp()
            shot("s-\(label)-4c-make-scrolled")
            tabs.buttons["Jobs"].tap()
            shot("s-\(label)-5-jobs", settle: 0.2)
            shot("s-\(label)-5b-jobs", settle: 2.0)
            app.swipeUp()
            shot("s-\(label)-5c-jobs-scrolled")
        }
    }

    /// Opt-in probe 2: sheets and pushed pages. The appearance is set from outside with `simctl ui ... appearance`.
    func testStripeProbeSheets() {
        let tabs = app.tabBars.firstMatch
        XCTAssertTrue(tabs.waitForExistence(timeout: 15))
        XCTAssertTrue(app.buttons["printerCard-sv08-max"].waitForExistence(timeout: 15))
        shot("t-0-printers", settle: 1.5)
        app.buttons["settingsButton"].tap()
        shot("t-1-settings-sheet", settle: 1.5)
        app.buttons["Close settings"].tap()
        app.buttons["alertsButton"].tap()
        shot("t-2-alerts-sheet", settle: 1.5)
        app.buttons.matching(identifier: "Close").firstMatch.tap()
        app.buttons["printerCard-sv08-max"].tap()
        shot("t-3-detail", settle: 2.0)
        app.swipeUp(); app.swipeUp(); app.swipeUp()
        shot("t-3b-detail-scrolled", settle: 1.0)
        app.navigationBars.buttons.firstMatch.tap()
        tabs.buttons["Make"].tap()
        let add = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'makeAddToQueue-'")).firstMatch
        XCTAssertTrue(add.waitForExistence(timeout: 10))
        add.tap()
        shot("t-4-add-to-queue", settle: 1.5)
    }

    /// Opt-in: the Settings screens, and the app after choosing Dark and the largest text.
    func testSettingsTour() {
        func el(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }
        XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 15))
        app.buttons["settingsButton"].tap()
        XCTAssertTrue(el("deleteAccountButton").waitForExistence(timeout: 5))
        shot("u-1-settings-top", settle: 1.0)
        app.swipeUp(); shot("u-2-settings-mid", settle: 0.6)
        app.swipeUp(); shot("u-3-settings-bottom", settle: 0.6)
        app.swipeDown(); app.swipeDown()
        el("openAIHelpers").tap()
        XCTAssertTrue(el("aiHelper-openai").waitForExistence(timeout: 8))
        shot("u-4-ai-list", settle: 1.0)
        // A key-billed helper: read-only, nothing to type into. The phone never asks for an API key.
        el("aiHelper-openai").tap()
        XCTAssertEqual(app.secureTextFields.count, 0, "a key-billed helper offers nothing to type a key into")
        shot("u-5-ai-detail-not-available", settle: 1.0)
        app.navigationBars.buttons.firstMatch.tap()
        // The keyless one, on the Mac's own Claude subscription, checked from here.
        el("aiHelper-claude").tap()
        while el("aiTest").exists && !el("aiTest").isHittable { app.swipeUp() }
        el("aiTest").tap()
        _ = el("aiNotice").waitForExistence(timeout: 10)
        shot("u-6-ai-detail-checked", settle: 0.8)
        app.swipeDown()
        shot("u-7-ai-detail-in-use", settle: 1.0)
        app.navigationBars.buttons.firstMatch.tap()
        app.navigationBars.buttons.firstMatch.tap()
        el("deleteAccountButton").tap()
        _ = el("confirmDeleteButton").waitForExistence(timeout: 5)
        shot("u-8-delete", settle: 0.8)
        el("cancelDeleteButton").tap()
        for id in ["appearance-dark", "textSize-largest"] { while !el(id).isHittable { app.swipeUp() }; el(id).tap() }
        shot("u-9-settings-dark-largest", settle: 1.0)
        app.swipeDown(); app.swipeDown(); app.swipeDown()
        app.buttons["Close settings"].tap()
        shot("u-10-printers-dark-largest", settle: 1.5)
        app.tabBars.firstMatch.buttons["Make"].tap()
        shot("u-11-make-dark-largest", settle: 1.5)
    }

    /// Opt-in: every tab while the hub never answers, so the loading state stays on screen. This is the state in
    /// The user's photograph of the green stripe; every earlier screenshot was of a loaded screen.
    func testLoadingProbe() {
        app.terminate()
        app.launchArguments = ["--uitesting", "--reset-ui-state", "--mockhub", "--mockhub-hang"]
        app.launch()
        let tabs = app.tabBars.firstMatch
        XCTAssertTrue(tabs.waitForExistence(timeout: 15))
        shot("l-1-printers-loading", settle: 2.0)
        shot("l-2-cameras-loading", settle: 1.0)
        tabs.buttons["Make"].tap()
        shot("l-3-make-loading", settle: 1.5)
        tabs.buttons["Jobs"].tap()
        shot("l-4-jobs-loading", settle: 1.5)
        tabs.buttons["Printers"].tap()
        app.buttons["settingsButton"].tap()
        shot("l-5-settings-while-loading", settle: 1.0)
    }

    /// The single camera screen in each of its situations: live, scrubbed into the past,
    /// no recording yet, and a camera the hub says is not answering.
    func testCameraOneView() {
        func openCameras() {
            XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 15))
        }
        openCameras()
        app.buttons["cardCamera-sv08-max"].tap()
        XCTAssertTrue(app.otherElements["scrubber"].waitForExistence(timeout: 10))
        shot("cam1-live", settle: 2.5)
        app.otherElements["scrubber"].coordinate(withNormalizedOffset: CGVector(dx: 0.35, dy: 0.5)).tap()
        shot("cam2-scrubbed", settle: 1.5)
        app.buttons["closeCamera"].tap()
        app.buttons["needsYouCamera-k1-max"].tap()
        XCTAssertTrue(app.staticTexts["Not recording yet"].waitForExistence(timeout: 10))
        shot("cam3-no-recording", settle: 1.5)
        app.buttons["closeCamera"].tap()

        app.terminate()
        app.launchArguments = ["--uitesting", "--mockhub", "--mockhub-camera-down", "--reset-ui-state"]
        app.launch()
        openCameras()
        XCTAssertTrue(app.buttons["needsYouCamera-u1"].waitForExistence(timeout: 10))
        shot("cam4-tile-dead", settle: 2.5)
        app.buttons["needsYouCamera-u1"].tap()
        XCTAssertTrue(app.otherElements["scrubber"].waitForExistence(timeout: 10))
        shot("cam5-detail-dead", settle: 2.0)
    }

    func testTour() {
        let tabs = app.tabBars.firstMatch
        XCTAssertTrue(tabs.waitForExistence(timeout: 15))

        // Printers
        XCTAssertTrue(app.buttons["printerCard-sv08-max"].waitForExistence(timeout: 15))
        shot("01-printers", settle: 2.5)
        app.swipeUp(); app.swipeUp()
        shot("02-printers-scrolled")
        app.swipeDown(); app.swipeDown()

        // Printer detail + approval card
        app.buttons["printerCard-sv08-max"].tap()
        XCTAssertTrue(app.buttons["pauseButton"].waitForExistence(timeout: 10))
        shot("03-detail", settle: 2.0)
        app.swipeUp()
        shot("04-detail-status")
        app.swipeUp()
        shot("04b-detail-controls")
        app.swipeUp(); app.swipeUp()
        shot("04c-detail-controls-2")
        app.swipeUp(); app.swipeUp()
        shot("04d-detail-charts")
        app.swipeUp(); app.swipeUp(); app.swipeUp()
        shot("04e-detail-bottom")

        // Console, approval card
        let console = app.buttons["openConsole"]
        scrollTo(console, maxSwipes: 14)
        console.tap()
        XCTAssertTrue(app.buttons["quick-M112"].waitForExistence(timeout: 10))
        app.buttons["quick-M112"].tap()
        XCTAssertTrue(app.staticTexts["approvalTitle"].waitForExistence(timeout: 10))
        shot("05-approval-card")
        app.buttons["approvalCancel"].tap()
        app.buttons["quick-STATUS"].tap()
        XCTAssertTrue(app.buttons["approvalApprove"].waitForExistence(timeout: 10))
        app.buttons["approvalApprove"].tap()
        shot("05b-console")
        app.buttons["Close"].tap()

        // Files
        scrollTop()
        let files = app.buttons["openFiles"]
        scrollTo(files, maxSwipes: 14)
        files.tap()
        XCTAssertTrue(app.buttons["file-benchy_petg.gcode"].waitForExistence(timeout: 10))
        shot("05c-files")
        app.buttons["file-benchy_petg.gcode"].tap()
        XCTAssertTrue(app.buttons["printThisFile"].waitForExistence(timeout: 10))
        shot("05d-file-detail", settle: 2.0)
        app.buttons["Done"].tap()
        app.buttons["Close"].tap()

        // Skip objects
        scrollTop()
        let skip = app.buttons["openSkip"]
        scrollTo(skip, maxSwipes: 14)
        skip.tap()
        XCTAssertTrue(app.otherElements["bedMap"].waitForExistence(timeout: 10))
        app.buttons["object-arm_ID_0_copy_0"].tap()
        shot("05e-skip-objects")
        app.buttons["Close"].tap()
        app.navigationBars.buttons.firstMatch.tap()

        // Paused printer
        app.buttons["needsYouOpen-u1"].tap()
        XCTAssertTrue(app.buttons["resumeButton"].waitForExistence(timeout: 10))
        shot("06-detail-paused", settle: 2.0)
        app.navigationBars.buttons.firstMatch.tap()

        // Cameras
        XCTAssertTrue(app.buttons["needsYouCamera-u1"].waitForExistence(timeout: 10))
        shot("07-cameras", settle: 2.5)
        app.buttons["needsYouCamera-u1"].tap()
        shot("08-camera-live", settle: 2.0)
        XCTAssertTrue(app.otherElements["scrubber"].waitForExistence(timeout: 10))
        app.buttons["jumpFirstProblem"].tap()
        shot("09-playback", settle: 1.5)
        app.otherElements["scrubber"].coordinate(withNormalizedOffset: CGVector(dx: 0.3, dy: 0.5)).tap()
        shot("10-playback-scrubbed")
        app.buttons["closeCamera"].tap()

        // History, placeholders
        tabs.buttons["Jobs"].tap()
        XCTAssertTrue(app.buttons["print-u1-0416"].waitForExistence(timeout: 10))
        shot("11-history")
        tabs.buttons["Make"].tap()
        shot("12-make")
        tabs.buttons["Jobs"].tap()
        shot("13-queue")

        // Pairing
        tabs.buttons["Printers"].tap()
        openAddAPrinter(app)
        shot("14-pairing-scanning", settle: 0.3)
        XCTAssertTrue(app.buttons["found-192.0.2.41"].waitForExistence(timeout: 15))
        shot("15-pairing-found")
        app.buttons["found-192.0.2.41"].tap()
        XCTAssertTrue(app.buttons["bambuFull"].waitForExistence(timeout: 5))
        shot("16-pairing-bambu-choice")
        app.buttons["bambuFull"].tap()
        let code = app.textFields["field-access_code"]
        XCTAssertTrue(code.waitForExistence(timeout: 5))
        shot("17-pairing-steps")
        code.tap(); code.typeText("ABCD1234")
        app.buttons["pairButton"].tap()
        XCTAssertTrue(app.staticTexts["tierSummary"].waitForExistence(timeout: 15))
        shot("18-pairing-capability")
        app.buttons["capabilityContinue"].tap()
        XCTAssertTrue(app.textFields["nameField"].waitForExistence(timeout: 5))
        shot("19-pairing-name")
        app.buttons["namingDone"].tap()
        XCTAssertTrue(app.buttons["pairingFinished"].waitForExistence(timeout: 10))
        shot("20-pairing-done")
        app.buttons["pairingFinished"].tap()

        // Manual route
        openAddAPrinter(app)
        let notListed = app.buttons["notListedButton"]
        XCTAssertTrue(app.buttons["found-192.0.2.41"].waitForExistence(timeout: 15))
        scrollTo(notListed)
        notListed.tap()
        XCTAssertTrue(app.buttons["brand-sovol"].waitForExistence(timeout: 5))
        shot("21-pairing-brands")
        app.buttons["brand-snapmaker"].tap()
        shot("22-pairing-models")
        app.buttons["pairClose"].tap()

        // Remove printer
        app.buttons["printerCard-a1"].tap()
        let remove = app.buttons["removePrinterButton"]
        scrollTo(remove)
        remove.tap()
        XCTAssertTrue(app.buttons["confirmRemoveButton"].waitForExistence(timeout: 5))
        shot("23-remove-printer")
        app.switches["keepHistoryToggle"].tap()
        shot("24-remove-printer-delete-history")
        app.buttons["Cancel"].tap()
        app.navigationBars.buttons.firstMatch.tap()

        // Alerts, settings, notifications
        app.buttons["alertsButton"].tap()
        shot("25-alerts")
        app.buttons["Close"].tap()
        app.buttons["settingsButton"].tap()
        XCTAssertTrue(app.buttons["signInWithAppleButton"].waitForExistence(timeout: 5))
        shot("26-settings")
        app.buttons["openNotifications"].tap()
        XCTAssertTrue(app.switches["notify-print_started"].waitForExistence(timeout: 5))
        shot("27-notifications")
    }

    /// The four tabs plus Needs you and the printer cards (camera on each card), in light and dark.
    func testIAShots() {
        for mode in [("light", XCUIDevice.Appearance.light), ("dark", XCUIDevice.Appearance.dark)] {
            XCUIDevice.shared.appearance = mode.1
            app.terminate()
            app.launch()
            let tabs = app.tabBars.firstMatch
            XCTAssertTrue(tabs.waitForExistence(timeout: 20))
            XCTAssertTrue(app.buttons["printerCard-sv08-max"].waitForExistence(timeout: 20))
            shot("\(mode.0)-1-printers-needs-you", settle: 2.5)
            app.swipeUp()
            shot("\(mode.0)-2-printers-on-track-ready")
            app.swipeUp()
            shot("\(mode.0)-2b-printers-bottom")
            XCTAssertTrue(app.buttons["needsYouCamera-u1"].waitForExistence(timeout: 10))
            shot("\(mode.0)-3-printers-cards", settle: 2.5)
            tabs.buttons["Make"].tap()
            // The two doors, which are the whole of this tab at the top level. It used to wait for
            // `libraryItem-proj-owl`, a Library row that has been behind `makeDoor-open` since the two-doors
            // change and is not drawn at all since the folder collapse -- so the screenshot was taken after a
            // ten-second timeout rather than after the screen had settled.
            XCTAssertTrue(app.buttons["makeDoor-open"].waitForExistence(timeout: 10))
            shot("\(mode.0)-4-make", settle: 1.5)
            tabs.buttons["Jobs"].tap()
            XCTAssertTrue(app.descendants(matching: .any)["queueFree"].firstMatch.waitForExistence(timeout: 10))
            shot("\(mode.0)-5-queue", settle: 1.5)
            tabs.buttons["Jobs"].tap()
            XCTAssertTrue(app.buttons["print-u1-0416"].waitForExistence(timeout: 10))
            shot("\(mode.0)-6-history", settle: 1.5)
            tabs.buttons["Printers"].tap()
            app.buttons["alertsButton"].tap()
            shot("\(mode.0)-7-bell-list", settle: 1.5)
            app.buttons["Close"].tap()
            app.buttons["printerCard-sv08-max"].tap()
            XCTAssertTrue(app.buttons["pauseButton"].waitForExistence(timeout: 10))
            shot("\(mode.0)-8-printer-page", settle: 2.0)
        }
        XCUIDevice.shared.appearance = .light
    }

    /// The screen title must sit on the top surface, sharp and static, on every main tab.
    func testTitleTour() {
        let tabs = app.tabBars.firstMatch
        XCTAssertTrue(tabs.waitForExistence(timeout: 15))
        XCTAssertTrue(app.buttons["printerCard-sv08-max"].waitForExistence(timeout: 15))
        shot("t1-printers-rest", settle: 2.0)
        app.swipeUp(); app.swipeUp()
        shot("t2-printers-scrolled")
        app.swipeDown(); app.swipeDown()
        shot("t3-cameras", settle: 2.0)
        for t in ["Make", "Jobs"] {
            tabs.buttons[t].tap()
            shot("t4-\(t.lowercased())-rest", settle: 1.5)
            app.swipeUp(); app.swipeUp()
            shot("t5-\(t.lowercased())-scrolled", settle: 0.8)
        }
    }

    /// The design-system pass: every main screen once, robust to a missing control (a shot is skipped, never the rest of the
    /// tour), for the before / after comparison in /tmp/design_pass. MockHub only: no printer is ever contacted.
    func testDesignPass() {
        let tabs = app.tabBars.firstMatch
        XCTAssertTrue(tabs.waitForExistence(timeout: 15))
        _ = app.buttons["printerCard-sv08-max"].waitForExistence(timeout: 15)
        shot("01-printers", settle: 2.5)
        app.swipeUp(); shot("02-printers-scrolled", settle: 1.0)
        app.swipeDown(); app.swipeDown()
        if app.buttons["printerCard-sv08-max"].waitForExistence(timeout: 5) {
            app.buttons["printerCard-sv08-max"].tap()
            shot("03-printer-detail", settle: 2.0)
            app.swipeUp(); app.swipeUp(); shot("04-printer-detail-controls", settle: 1.0)
            app.navigationBars.buttons.firstMatch.tap()
        }
        if app.buttons["alertsButton"].waitForExistence(timeout: 5) {
            app.buttons["alertsButton"].tap(); shot("05-alerts-sheet", settle: 1.5)
            let close = app.buttons.matching(identifier: "Close").firstMatch
            if close.exists { close.tap() } else { app.swipeDown(velocity: .fast) }
        }
        if app.buttons["settingsButton"].waitForExistence(timeout: 5) {
            app.buttons["settingsButton"].tap(); shot("06-settings-sheet", settle: 1.5)
            if app.buttons["Close settings"].exists { app.buttons["Close settings"].tap() } else { app.swipeDown(velocity: .fast) }
        }
        tabs.buttons["Make"].tap(); shot("07-make", settle: 2.5)
        app.swipeUp(); shot("08-make-scrolled", settle: 1.0)
        tabs.buttons["Jobs"].tap(); shot("09-jobs", settle: 2.5)
        app.swipeUp(); shot("10-jobs-scrolled", settle: 1.0)
        if tabs.buttons["Chat"].exists { tabs.buttons["Chat"].tap(); shot("11-chat", settle: 2.5) }
    }

    /// THE SUMMARY COMPARISON: one tab with his message, a reply with a picture, a turn still working (the working row and the status card) and the
    /// "waiting for the user in Owlka" line, shot at the bottom, scrolled to the top (with the skip-to-bottom button), the picture full screen, and
    /// the composer with the keyboard up. Opt-in, like every shot here.
    func testSummaryMatch() {
        app.terminate()
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state", "--mock-chat-summary"]
        app.launch()
        let tabs = app.tabBars.firstMatch
        XCTAssertTrue(tabs.waitForExistence(timeout: 15))
        tabs.buttons["Chat"].tap()
        let seed = app.buttons["chatTab-seed-summary"]
        XCTAssertTrue(seed.waitForExistence(timeout: 15))
        seed.tap()
        XCTAssertTrue(app.descendants(matching: .any)["chatOwlkaWaiting"].firstMatch.waitForExistence(timeout: 15))
        _ = app.descendants(matching: .any)["chatPicture"].firstMatch.waitForExistence(timeout: 10)
        shot("01-summary-bottom", settle: 2.5)
        let transcript = app.descendants(matching: .any)["chatTranscript"].firstMatch
        // Drag in the visible conversation, below the pinned tab strip (the transcript runs up under it so `swipeDown()`
        // from the element's own frame can start on the strip).
        for _ in 0..<3 {
            transcript.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.4))
                .press(forDuration: 0.05, thenDragTo: transcript.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.95)))
        }
        shot("02-summary-top-skip-to-bottom", settle: 1.5)
        let picture = app.descendants(matching: .any)["chatPicture"].firstMatch
        if picture.waitForExistence(timeout: 5) && picture.isHittable {
            picture.tap()
            shot("03-picture-viewer", settle: 1.5)
            let close = app.buttons["pictureViewerClose"]
            if close.waitForExistence(timeout: 5) { close.tap() }
        }
        let field = app.descendants(matching: .any)["composerField"].firstMatch
        if field.waitForExistence(timeout: 5) { field.tap(); shot("04-composer-keyboard", settle: 1.5) }
    }

}
