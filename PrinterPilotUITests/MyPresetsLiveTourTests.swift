import XCTest

/// THE SLICE SCREEN AGAINST THE REAL HUB, for the parity tours. Opt-in and skipped unless `PP_LIVE_SHOTS_DIR`,
/// `PP_LIVE_HUB_ADDRESS` and `PP_LIVE_HUB_TOKEN_FILE` are set. It ONLY navigates and reads: it opens a model from the
/// PrinterPilot folder and the slice screen's own sub-screens. It never taps Slice, Save, Use, Delete, Print, Start or
/// anything that sends a command to a printer; swiping is vertical only, so no row's swipe-to-trash is ever reached.
final class MyPresetsLiveTourTests: XCTestCase {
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

    /// Make -> "Open something that exists" -> the model `fileName` in the PrinterPilot folder -> its "Slicer settings".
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
        // The file's own "Slicer settings" (it opens the slice screen and slices nothing), else the prepare flow's door.
        let tools = element("fileToolsSlicer"), door = element("adaptSliceItYourself")
        if tools.waitForExistence(timeout: 30) { tools.tap() }
        else if scrollTo(door) { door.tap() }
        else { shot("zz-no-slice-door"); return false }
        return element("sliceModelCard").waitForExistence(timeout: 60)
    }

    /// The slice screen's "My presets" row and screen, on the U1's real presets. Nothing is saved or used.
    func testMyPresetsOnTheSliceScreen() throws {
        guard openSliceScreen(on: "Tool Rack Wall Hook.3mf", search: "Dog Lead") else { throw XCTSkip("could not reach the slice screen") }
        shot("b3-1-slice-screen", settle: 8)
        let row = element("sliceMyPresetsRow")
        XCTAssertTrue(scrollTo(row), "the slice screen offers My presets")
        shot("b3-2-my-presets-row", settle: 2)
        row.tap()
        XCTAssertTrue(element("myPresetSave").waitForExistence(timeout: 20))
        shot("b3-3-my-presets-screen", settle: 4)
    }
}
