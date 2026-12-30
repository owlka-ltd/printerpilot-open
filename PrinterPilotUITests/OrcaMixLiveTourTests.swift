import XCTest

/// THE ORCASLICER VERSION CHECK, THE 2.5 LIST, COMPARE AND MIX A COLOUR, AGAINST THE REAL HUB. Opt-in, skipped unless
/// `PP_LIVE_SHOTS_DIR`, `PP_LIVE_HUB_ADDRESS` and `PP_LIVE_HUB_TOKEN_FILE` are set (as `MyPresetsLiveTourTests`).
///
/// What it does on the hub: reads the version and the 2.5 settings list, asks for a mix's colour and cost (arithmetic only),
/// and runs ONE comparison (two slices on the Mac, nothing sent to any printer). It never taps Slice, Add to queue, Print,
/// Start or anything that reaches a printer.
final class OrcaMixLiveTourTests: XCTestCase {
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

    func tapPrinter(_ id: String) {
        let row = element("slicePrinter-\(id)")
        if scrollTo(row) { row.tap() }
        Thread.sleep(forTimeInterval: 3)
    }

    /// The system back button (its identifier on iOS 26 is "BackButton"); else the top-left corner where it sits.
    func goBack() {
        let back = app.navigationBars.buttons["BackButton"]
        if back.exists { back.tap() } else { app.coordinate(withNormalizedOffset: CGVector(dx: 0.09, dy: 0.095)).tap() }
        Thread.sleep(forTimeInterval: 2)
    }

    func scrollUp(_ times: Int = 8) { for _ in 0..<times { app.swipeDown(); Thread.sleep(forTimeInterval: 0.3) } }

    func testTheOrcaPreviewScreensOnTheU1() throws {
        guard openSliceScreen(on: "Tool Rack Wall Hook.3mf", search: "Dog Lead") else { throw XCTSkip("could not reach the slice screen") }
        tapPrinter("snapmaker-u1")
        // 1. The version check: the live hub's OrcaSlicer matches, so there is no warning and Slice is on.
        XCTAssertFalse(element("orcaVersionMismatch").exists, "the live hub's OrcaSlicer matches its list")
        shot("01-slice-setup-version-matches", settle: 6)

        // 2. The 2.5 beta settings list in the settings browser.
        let settings = element("sliceSettingsRow")
        XCTAssertTrue(scrollTo(settings))
        settings.tap()
        let sw = app.segmentedControls["settingsListSwitch"]
        XCTAssertTrue(sw.waitForExistence(timeout: 30), "the list switch is there while the preview is on")
        sw.buttons.element(boundBy: 1).tap()
        XCTAssertTrue(element("previewListMessage").waitForExistence(timeout: 60))
        shot("02-settings-25-preview-new", settle: 3)
        app.segmentedControls["previewListFilter"].buttons.element(boundBy: 1).tap()
        shot("03-settings-25-preview-changed", settle: 2)
        goBack()

        // 3. Mix a colour: the predicted swatch and the cost, before slicing. Then Match a colour.
        let mixRow = element("sliceMixRow")
        XCTAssertTrue(scrollTo(mixRow), "Mix a colour is offered on the U1")
        shot("04-slice-setup-mix-and-compare-rows", settle: 2)
        mixRow.tap()
        XCTAssertTrue(element("mixCost").waitForExistence(timeout: 60), "the cost is shown before slicing")
        shot("05-mix-pick-colour-and-cost", settle: 3)
        app.segmentedControls["mixMode"].buttons.element(boundBy: 1).tap()
        let find = element("mixFindMatches")
        if find.waitForExistence(timeout: 10) { find.tap() }
        Thread.sleep(forTimeInterval: 4)
        shot("06-mix-match-a-colour-suggestions", settle: 2)
        app.segmentedControls["mixMode"].buttons.element(boundBy: 0).tap()
        let use = element("mixUse")
        if scrollTo(use) { use.tap() }
        Thread.sleep(forTimeInterval: 2)
        let card = element("sliceMixCard")
        _ = scrollTo(card)
        shot("07-slice-setup-with-mix-cost", settle: 2)
        // Take the mix off again so Compare is offered (a comparison cannot carry a mix).
        let remove = element("sliceMixRemove")
        if scrollTo(remove) { remove.tap() }
        Thread.sleep(forTimeInterval: 1)

        // 4. Compare with 2.5: two slices on the Mac, nothing to any printer.
        let compare = element("sliceCompareRow")
        XCTAssertTrue(scrollTo(compare))
        compare.tap()
        XCTAssertTrue(element("compareRunning").waitForExistence(timeout: 30) || element("compareSentences").exists)
        shot("08-compare-running", settle: 2)
        XCTAssertTrue(element("compareSentences").waitForExistence(timeout: 900), "the comparison finishes")
        shot("09-compare-summary", settle: 3)
        app.swipeUp()
        shot("10-compare-summary-settings", settle: 2)
    }

    /// My presets -> Find a filament profile, a real search of the Mac's OrcaSlicer profiles. Nothing is imported.
    func testTheFilamentProfileFinderOnMyPresets() throws {
        guard openSliceScreen(on: "Tool Rack Wall Hook.3mf", search: "Dog Lead") else { throw XCTSkip("could not reach the slice screen") }
        tapPrinter("snapmaker-u1")
        let row = element("sliceMyPresetsRow")
        XCTAssertTrue(scrollTo(row))
        row.tap()
        let box = element("profileFinderQuery")
        XCTAssertTrue(scrollTo(box), "the finder is on My presets")
        box.tap()
        box.typeText("polymaker pla")
        Thread.sleep(forTimeInterval: 4)
        app.swipeUp()
        shot("11-my-presets-find-a-filament-profile", settle: 2)
    }
}
