import XCTest

/// The layer preview, reached the way a customer reaches it: Make -> Slice a model -> slice -> the result -> "See the layers".
/// Against the demo hub. With `PP_DEMO_TOOLPATHS_DIR` set the demo hub answers with the files in that folder, which are
/// verbatim replies of the REAL route for a file OrcaSlicer really sliced, and the screenshots show that print.
/// Screenshots go to `PP_SHOTS_DIR` (default /tmp/ppviz/layers).
final class LayerPreviewUITests: XCTestCase {
    private var shots: String { ProcessInfo.processInfo.environment["PP_SHOTS_DIR"] ?? "/tmp/ppviz/layers" }
    private var realDir: String? { ProcessInfo.processInfo.environment["PP_DEMO_TOOLPATHS_DIR"] }

    private func el(_ app: XCUIApplication, _ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }

    private func shot(_ name: String) throws {
        try? FileManager.default.createDirectory(atPath: shots, withIntermediateDirectories: true)
        Thread.sleep(forTimeInterval: 1.5)
        try XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(shots)/\(name).png"))
    }

    private func openLayers() throws -> XCUIApplication {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        if let realDir {
            app.launchEnvironment["PP_DEMO_TOOLPATHS_DIR"] = realDir
            // The replayed slice is a goblet, not whichever Library model the demo flow picked: say so in the title.
            app.launchEnvironment["PP_DEMO_LAYER_TITLE"] = ProcessInfo.processInfo.environment["PP_DEMO_LAYER_TITLE"] ?? "Goblet (real Orca slice)"
        }
        app.launch()
        // Slicing moved off the Make tab and onto the model, so the route is a Library row -- behind the "open something
        // that exists" door, which `modelRow` opens.
        let row = app.modelRow("libraryItem-model-benchy")
        XCTAssertTrue(row.exists)
        row.tap()
        let slice = el(app, "adaptSliceItYourself")
        var swipes = 0
        while !slice.isHittable && swipes < 8 { app.swipeUp(); swipes += 1 }
        XCTAssertTrue(slice.waitForExistence(timeout: 10))
        slice.tap()
        XCTAssertTrue(el(app, "sliceModelCard").waitForExistence(timeout: 15))
        el(app, "slicePrinter-u1").tap()
        XCTAssertTrue(app.buttons["sliceButton"].waitForExistence(timeout: 10))
        app.buttons["sliceButton"].tap()
        XCTAssertTrue(el(app, "sliceDone").waitForExistence(timeout: 40), "the slice finishes")
        let button = el(app, "sliceLayersButton")
        var n = 0
        while !button.isHittable && n < 8 { app.swipeUp(); n += 1 }
        XCTAssertTrue(button.exists, "the result offers the layers")
        button.tap()
        XCTAssertTrue(el(app, "layerViewer").waitForExistence(timeout: 20), "the preview opens on the print")
        return app
    }

    private func waitForLoaded(_ app: XCUIApplication) {
        let progress = el(app, "layersProgress")
        let end = Date().addingTimeInterval(60)
        while progress.exists && Date() < end { Thread.sleep(forTimeInterval: 0.5) }
        XCTAssertFalse(progress.exists, "every window of layers arrived")
    }

    /// The sentence under the viewer, once it satisfies `test` (the label updates a beat after the tap).
    private func sentence(_ app: XCUIApplication, until test: @escaping (String) -> Bool) -> String {
        let e = el(app, "layerSentence")
        let end = Date().addingTimeInterval(8)
        while !test(e.label) && Date() < end { Thread.sleep(forTimeInterval: 0.25) }
        return e.label
    }

    private func jump(_ app: XCUIApplication, to layer: Int) {
        el(app, "layerReadout").tap()
        let field = el(app, "layerJumpField")
        XCTAssertTrue(field.waitForExistence(timeout: 5), "tapping the readout opens a typed jump")
        field.typeText("\(layer)")
        el(app, "layerJumpGo").tap()
    }

    /// The whole journey: the print at its top layer with the legend, then three other layers by the typed jump, the rail and
    /// the step buttons, then one feature on its own.
    func testSeeTheLayersOfASlice() throws {
        let app = try openLayers()
        waitForLoaded(app)
        XCTAssertTrue(el(app, "layerLegend").exists, "the legend is on the screen")
        XCTAssertTrue(el(app, "layerLegendHeading").label.contains("WHOLE PRINT"), "the legend says its figures are for the whole print")
        XCTAssertTrue(el(app, "layerRail").exists)
        try shot("01-top-layer")

        let count = realDir == nil ? DemoCount.demo : DemoCount.real
        // The rail, touched low on its length (a thumb on the strip, as a customer would).
        let rail = el(app, "layerRail")
        rail.coordinate(withNormalizedOffset: CGVector(dx: 0.9, dy: 0.78)).tap()
        let low = sentence(app) { !$0.contains("Layer \(count) of") }
        XCTAssertFalse(low.contains("Layer \(count) of"), "touching the rail moved the layer: \(low)")
        try shot("02-rail-low")
        rail.coordinate(withNormalizedOffset: CGVector(dx: 0.9, dy: 0.45)).tap()
        let midLabel = sentence(app) { $0 != low }
        XCTAssertNotEqual(midLabel, low)
        try shot("03-rail-middle")

        // The typed jump (Orca's Shift+G).
        jump(app, to: count / 5)
        let jumped = sentence(app) { $0.contains("Layer \(count / 5) of \(count)") }
        XCTAssertTrue(jumped.contains("Layer \(count / 5) of \(count)"), jumped)
        try shot("04-jump-\(count / 5)")

        let before = el(app, "layerSentence").label
        el(app, "layerStepUp").tap()
        let up = sentence(app) { $0 != before }
        XCTAssertNotEqual(up, before, "one step up moves one layer")
        el(app, "layerStepDown").tap()
        XCTAssertEqual(sentence(app) { $0 == before }, before, "and one step down comes back")

        // One feature alone.
        let row = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'layerLegend-'")).element(boundBy: 1)
        if row.exists { row.tap(); try shot("05-one-feature") }
    }

    /// REVERT: remove `onDismiss` from the `.sheet` in `SliceResultView` and a swipe-down leaves the loaded print in memory,
    /// so reopening finds layer 10 instead of a fresh load at the top.
    func testSwipingTheSheetAwayForgetsThePrint() throws {
        let app = try openLayers()
        waitForLoaded(app)
        let top = el(app, "layerSentence").label
        XCTAssertTrue(top.contains("Layer 120 of 120"), top)
        el(app, "layerStepDown").tap()
        XCTAssertTrue(sentence(app) { $0.contains("Layer 119 of 120") }.contains("Layer 119 of 120"))
        // Dragged from the sheet's title bar, not the Done button.
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.4, dy: 0.12))
            .press(forDuration: 0.1, thenDragTo: app.coordinate(withNormalizedOffset: CGVector(dx: 0.4, dy: 0.98)))
        let button = el(app, "sliceLayersButton")
        XCTAssertTrue(button.waitForExistence(timeout: 10), "back on the slice result")
        var n = 0
        while !button.isHittable && n < 8 { app.swipeUp(); n += 1 }
        button.tap()
        XCTAssertTrue(el(app, "layerViewer").waitForExistence(timeout: 20))
        XCTAssertTrue(sentence(app) { $0.contains("Layer 120 of 120") }.contains("Layer 120 of 120"), "a fresh load, at the top")
    }

    // MARK: G-code the customer already has, travel moves, colour schemes

    /// Reached the way a customer with a G-code in their Library reaches it: the Make tab, its row, "Layers". No slice was
    /// done in this launch, so this is exactly what a fresh app open could not do before.
    private func openLibraryLayers() throws -> XCUIApplication {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        if let realDir { app.launchEnvironment["PP_DEMO_TOOLPATHS_DIR"] = realDir }
        app.launch()
        let button = app.modelRow("libraryLayers-gcode-phone-stand")
        XCTAssertTrue(button.exists, "the G-code file's row offers its layers")
        button.tap()
        XCTAssertTrue(el(app, "layerViewer").waitForExistence(timeout: 20), "the preview opens on the file")
        return app
    }

    /// REVERT: remove the `SeeLayersButton` from `MakeView.rowCard` and the button is never found.
    func testLayersOfAGcodeFileInTheLibraryOpenWithNoSliceFirst() throws {
        let app = try openLibraryLayers()
        waitForLoaded(app)
        XCTAssertTrue(el(app, "layerSentence").label.contains("Layer 120 of 120"), el(app, "layerSentence").label)
        try shot("10-library-gcode-layers")
    }

    func testAModelInTheLibraryIsNotOfferedLayers() throws {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
        XCTAssertTrue(app.modelRow("librarySeeModel-model-benchy").exists, "the STL row has its 3D button")
        XCTAssertFalse(el(app, "libraryLayers-model-benchy").exists, "and no layers: an STL has none")
    }

    private func viewerValue(_ app: XCUIApplication, until test: @escaping (String) -> Bool) -> String {
        let e = el(app, "layerViewer")
        let end = Date().addingTimeInterval(30)
        while !test((e.value as? String) ?? "") && Date() < end { Thread.sleep(forTimeInterval: 0.25) }
        return (e.value as? String) ?? ""
    }

    private func flip(_ toggle: XCUIElement) {
        let s = toggle.switches.firstMatch
        if s.exists { s.tap() } else { toggle.coordinate(withNormalizedOffset: CGVector(dx: 0.9, dy: 0.5)).tap() }
    }

    /// REVERT: make `setShowTravel` only flip the flag (no reload with `travel: true`) and the picture never says it shows them.
    func testTravelMovesAreOffUntilTheSwitchIsTurnedOnThenDrawn() throws {
        let app = try openLibraryLayers()
        waitForLoaded(app)
        let toggle = el(app, "layersTravelToggle")
        XCTAssertTrue(toggle.exists, "the demo file has travel moves, so the switch is offered")
        XCTAssertEqual(viewerValue(app) { !$0.isEmpty }, "Coloured by Line type", "off by default, as in Orca")
        flip(toggle)
        let on = viewerValue(app) { $0.contains("travel moves shown") }
        XCTAssertEqual(on, "Coloured by Line type, travel moves shown")
        waitForLoaded(app)
        try shot("11-travel-on")
        flip(toggle)
        XCTAssertEqual(viewerValue(app) { !$0.contains("travel") }, "Coloured by Line type", "off again hides them")
    }

    /// REVERT: ignore `scheme` where the model builds meshes and the legend changes but the picture does not (the value stays).
    func testColouringByFilamentRecoloursThePrintAndTheLegendFollows() throws {
        let app = try openLibraryLayers()
        waitForLoaded(app)
        let picker = el(app, "layersSchemePicker")
        XCTAssertTrue(picker.waitForExistence(timeout: 10), "the demo names a colour for two tools, so there is a second scheme")
        XCTAssertTrue(el(app, "layerLegendHeading").label.contains("LINE TYPE"))
        XCTAssertTrue(el(app, "layerLegend-Outer wall").exists)
        picker.buttons["Filament"].tap()
        XCTAssertEqual(viewerValue(app) { $0.contains("Filament") }, "Coloured by Filament")
        waitForLoaded(app)
        XCTAssertTrue(el(app, "layerLegendHeading").label.contains("FILAMENT"), el(app, "layerLegendHeading").label)
        XCTAssertTrue(el(app, "layerLegend-Filament 1").exists && el(app, "layerLegend-Filament 2").exists, "one row per tool")
        XCTAssertFalse(el(app, "layerLegend-Outer wall").exists, "the line-type rows are gone")
        try shot("12-colour-by-filament")
        el(app, "layerLegend-Filament 2").tap()                       // one filament alone
        XCTAssertTrue(el(app, "layerLegend-Filament 2").isSelected)
        picker.buttons["Line type"].tap()
        XCTAssertEqual(viewerValue(app) { $0.contains("Line type") }, "Coloured by Line type")
        waitForLoaded(app)
        XCTAssertTrue(el(app, "layerLegend-Outer wall").exists)
        XCTAssertFalse(el(app, "layerLegend-Outer wall").isSelected, "the isolation did not survive the change of meaning")
    }

    /// Orca's number schemes against the demo hub, which sends speeds (walls slow, infill fast). REVERT: drop the speed
    /// scheme from `LayerColourScheme.available` and its chip is never found.
    func testColouringBySpeedShowsTheScaleWithItsNumbersAndAStepCanBeShownAlone() throws {
        let app = try openLibraryLayers()
        waitForLoaded(app)
        let chip = el(app, "layersScheme-speed")
        XCTAssertTrue(chip.waitForExistence(timeout: 10), "the demo hub sends speeds, so Speed is offered")
        chip.tap()
        XCTAssertEqual(viewerValue(app) { $0.contains("Speed") }, "Coloured by Speed")
        XCTAssertTrue(el(app, "layerLegendHeading").label.contains("SPEED"), el(app, "layerLegendHeading").label)
        XCTAssertEqual(el(app, "layerLegendLow").label, "40 mm/s", "the slowest move in the demo: its first layer")
        XCTAssertEqual(el(app, "layerLegendHigh").label, "220 mm/s", "the fastest: its infill")
        XCTAssertTrue(el(app, "layerTime").label.contains("The whole print takes about"), el(app, "layerTime").label)
        try shot("13-colour-by-speed")
        let step = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'layerLegend-'")).firstMatch
        XCTAssertTrue(step.exists)
        step.tap()
        XCTAssertTrue(step.isSelected, "one step of the scale alone")
    }

    /// REAL DATA (check-the-build-on-real-data rule): with PP_DEMO_TOOLPATHS_DIR holding verbatim replies of the LIVE hub for one of
    /// the user's own files (scalars on), every number scheme the file supports is opened and photographed. Skipped without that
    /// folder. Only navigates and screenshots.
    func testRealSliceEveryNumberSchemeShots() throws {
        guard realDir != nil else { throw XCTSkip("set PP_DEMO_TOOLPATHS_DIR to replies of the live hub") }
        let app = try openLibraryLayers()
        waitForLoaded(app)
        for scheme in ["speed", "fan", "temperature", "flow", "layerTime", "lineWidth"] {
            let chip = el(app, "layersScheme-\(scheme)")
            guard chip.waitForExistence(timeout: 5) else { continue }
            if !chip.isHittable { app.scrollViews.firstMatch.swipeLeft() }
            chip.tap()
            try shot("real-\(scheme)")
        }
    }

    private enum DemoCount { static let demo = 120; static let real = 651 }
}
