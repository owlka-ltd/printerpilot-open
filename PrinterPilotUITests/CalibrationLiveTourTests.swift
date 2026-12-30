import XCTest

/// THE SLICE SCREEN AGAINST THE REAL HUB, for the parity tours. Opt-in and skipped unless `PP_LIVE_SHOTS_DIR`,
/// `PP_LIVE_HUB_ADDRESS` and `PP_LIVE_HUB_TOKEN_FILE` are set. It ONLY navigates and reads: it opens a model from the
/// PrinterPilot folder and the slice screen's own sub-screens. It never taps Slice, Save, Use, Delete, Print, Start or
/// anything that sends a command to a printer; swiping is vertical only, so no row's swipe-to-trash is ever reached.
final class CalibrationLiveTourTests: XCTestCase {
    var dir: String!
    let app = XCUIApplication()

    override func setUpWithError() throws {
        continueAfterFailure = true
        let env = ProcessInfo.processInfo.environment
        guard let d = env["PP_LIVE_SHOTS_DIR"], !d.isEmpty, let address = env["PP_LIVE_HUB_ADDRESS"],
              let tokenFile = env["PP_LIVE_HUB_TOKEN_FILE"],
              let token = try? String(contentsOfFile: tokenFile, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
              !token.isEmpty else {
            throw XCTSkip("PP_LIVE_SHOTS_DIR / PP_LIVE_HUB_ADDRESS / PP_LIVE_HUB_TOKEN_FILE not set; the live tour is opt-in")
        }
        dir = d
        try FileManager.default.createDirectory(atPath: d, withIntermediateDirectories: true)
        XCUIDevice.shared.orientation = .portrait
        app.launchArguments = ["--uitesting", "--seed-live-hub", "--reset-ui-state"]
        app.launchEnvironment = ["PP_SEED_HUB_ADDRESS": address, "PP_SEED_HUB_TOKEN": token]
        app.launch()
    }

    func shot(_ name: String, settle: TimeInterval = 2) {
        Thread.sleep(forTimeInterval: settle)
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir!)/\(name).png"))
    }

    func element(_ id: String) -> XCUIElement { app.descendants(matching: .any).matching(identifier: id).firstMatch }

    func scrollTo(_ e: XCUIElement, swipes: Int = 10) -> Bool {
        for _ in 0..<swipes {
            if e.exists && e.isHittable { return true }
            app.swipeUp(); Thread.sleep(forTimeInterval: 0.8)
        }
        return e.exists && e.isHittable
    }

    /// Make -> "Open something that exists" -> the model `fileName` in the PrinterPilot folder -> "Slice it yourself".
    /// Returns false (with a screenshot) when any step is not there.
    func openSliceScreen(on fileName: String, search: String) -> Bool {
        app.openWhatYouAlreadyHave()
        Thread.sleep(forTimeInterval: 4)
        let box = element("folderSearch")
        if box.waitForExistence(timeout: 8) {
            box.tap()
            let field = box.textFields.firstMatch.exists ? box.textFields.firstMatch : box
            field.typeText(search)
            Thread.sleep(forTimeInterval: 2)
        }
        let row = element("folderFile-\(fileName)")
        guard scrollTo(row, swipes: 16) else { shot("zz-no-row-\(search)"); return false }
        row.tap()
        let slice = element("adaptSliceItYourself")
        guard slice.waitForExistence(timeout: 30), scrollTo(slice) else { shot("zz-no-slice-door"); return false }
        slice.tap()
        return element("sliceModelCard").waitForExistence(timeout: 60)
    }

    /// The printer page's Calibrate, the live list of Orca's tests (with those not offered and why), and one test's page.
    /// "Slice this test" is NOT tapped.
    func testCalibrationListFromThePrinterPage() throws {
        let printers = app.tabBars.buttons["Printers"]
        XCTAssertTrue(printers.waitForExistence(timeout: 30))
        printers.tap()
        Thread.sleep(forTimeInterval: 6)
        let card = element("printerCard-snapmaker-u1")
        guard card.waitForExistence(timeout: 30) else { shot("zz-no-u1"); throw XCTSkip("no U1 card") }
        card.tap()
        let cal = element("printerCalibrate")
        XCTAssertTrue(scrollTo(cal, swipes: 16), "the printer page offers Calibrate")
        shot("b4-1-printer-page-calibrate", settle: 2)
        cal.tap()
        XCTAssertTrue(element("calibrationTest-temperature_tower").waitForExistence(timeout: 60))
        shot("b4-2-calibration-list", settle: 3)
        app.swipeUp(); shot("b4-3-not-offered", settle: 2)
        app.swipeDown(); app.swipeDown()
        element("calibrationTest-temperature_tower").tap()
        shot("b4-4-temperature-tower", settle: 3)
    }

    /// THE RESULT SCREEN against the real hub: the SV08 Max's temperature tower is SLICED on the Mac (the hub only makes
    /// a G-code file; nothing prints), then the result is read and its layer preview opened. "Add to the queue" is NEVER
    /// tapped, nor anything else that sends a file or a command to a printer.
    func testTemperatureTowerSlicesAndShowsItsBands() throws {
        let printers = app.tabBars.buttons["Printers"]
        XCTAssertTrue(printers.waitForExistence(timeout: 30))
        printers.tap()
        Thread.sleep(forTimeInterval: 6)
        let open = element("cardControls-sv08-max")
        guard open.waitForExistence(timeout: 30) else { shot("zz-no-sv08"); throw XCTSkip("no SV08 Max card") }
        open.tap()
        let cal = element("printerCalibrate")
        XCTAssertTrue(scrollTo(cal, swipes: 24), "the printer page offers Calibrate")
        cal.tap()
        let tower = element("calibrationTest-temperature_tower")
        XCTAssertTrue(tower.waitForExistence(timeout: 60))
        shot("c-1-sv08-calibration-list", settle: 2)
        tower.tap()
        let slice = element("calibrationSlice")
        XCTAssertTrue(scrollTo(slice), "the test page offers Slice this test")
        shot("c-2-temperature-tower-before-slice", settle: 1)
        XCTAssertTrue(slice.isEnabled, "Slice this test is on: \(element("calibrationCannotSlice").label)")
        slice.tap()

        // The slice runs on the Mac; wait for the result (or the hub's refusal) to appear.
        let result = element("calibrationResult"), failed = element("calibrationFailed"), problem = element("calibrationProblem")
        var waited = 0
        while waited < 600 && !result.exists && !failed.exists && !problem.exists {
            Thread.sleep(forTimeInterval: 5); waited += 5
            if waited % 60 == 0 { shot("c-3-slicing-\(waited)s", settle: 0) }
        }
        if failed.exists { NSLog("PPLIVE failed=%@", failed.label) }
        if problem.exists { NSLog("PPLIVE problem=%@", problem.label) }
        XCTAssertTrue(result.exists, "the slice finished with a result")
        guard result.exists else { shot("c-zz-no-result"); return }
        // Log every text of the result card, for comparison with the hub's job.
        for t in result.staticTexts.allElementsBoundByIndex { NSLog("PPLIVE result-text=%@", t.label) }
        _ = scrollTo(result)
        shot("c-4-result-top", settle: 2)
        app.swipeUp(); shot("c-5-result-scrolled", settle: 2)
        let layers = element("calibrationLayers")
        XCTAssertTrue(scrollTo(layers), "the result offers its layers")
        shot("c-6-result-see-the-layers", settle: 1)
        // The queue button is on screen beside it and is deliberately NOT touched.
        layers.tap()
        let viewer = element("layerViewer")
        XCTAssertTrue(viewer.waitForExistence(timeout: 240), "the tower's layer preview opens")
        shot("c-7-tower-layers", settle: 12)
        NSLog("PPLIVE tower-layers=%@ %@", element("layerSentence").label, viewer.value as? String ?? "")
        if app.buttons["layersDone"].exists { app.buttons["layersDone"].tap() }
    }
}
