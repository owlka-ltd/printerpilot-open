import XCTest

/// The 3D viewer, reached the way a customer reaches it: from the Library, from a prepared file, from the queue. Against
/// the demo hub, whose models are generated boxes and whose bed sizes are the demo printers' own. With
/// `PP_DEMO_MODEL_JSON` set the demo hub answers with a REAL hub reply instead (own Robin file), and the screenshots in
/// /tmp/ppviz/shots show it.
final class ModelViewerUITests: XCTestCase {
    private let shots = "/tmp/pp-fits-shots"

    private func launch(model json: String? = nil) -> XCUIApplication {
        continueAfterFailure = false
        let app = XCUIApplication()
        // The viewer REMEMBERS the last printer chosen, so each run starts with that forgotten (an id no printer has).
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state", "-viewer.lastPrinterId", "none"]
        if let json { app.launchEnvironment["PP_DEMO_MODEL_JSON"] = json }
        app.launch()
        return app
    }

    private func el(_ app: XCUIApplication, _ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }

    private func shot(_ name: String) throws {
        try? FileManager.default.createDirectory(atPath: shots, withIntermediateDirectories: true)
        Thread.sleep(forTimeInterval: 1.2)
        try XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(shots)/ui-\(name).png"))
    }

    private func scrollTo(_ app: XCUIApplication, _ e: XCUIElement) {
        var n = 0
        while !e.isHittable && n < 8 { app.swipeUp(); n += 1 }
    }

    private func openFromLibrary(_ app: XCUIApplication) {
        let row = app.modelRow("librarySeeModel-model-lighthouse")
        XCTAssertTrue(row.exists, "the Library row offers the 3D view")
        row.tap()
        XCTAssertTrue(el(app, "modelViewer").waitForExistence(timeout: 20), "the viewer opens on the model")
    }

    /// Nothing in the Library says which printer, so the viewer ASKS rather than drawing someone's plate.
    private func chooseAPrinter(_ app: XCUIApplication, _ id: String) {
        // Found by its visible name: a button inside the glass card does not carry its identifier through to the test.
        let name = ["u1": "Snapmaker U1", "sv08-max": "SV08 Max"][id] ?? id
        let b = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", name)).firstMatch
        XCTAssertTrue(b.waitForExistence(timeout: 10), "no printer known: the viewer asks which")
        XCTAssertFalse(el(app, "viewerPlateToggle").exists, "and draws no plate until it is told")
        b.tap()
    }

    /// Library -> viewer: the plate toggle, the plate sentence, pinch, double tap, colour picker with the printer's loaded
    /// colours first, recolour, reset, confirm.
    func testLibraryToViewerWithPlateColourAndGestures() throws {
        let app = launch()
        openFromLibrary(app)
        try shot("00-library-viewer-asks-which-printer")
        chooseAPrinter(app, "u1")
        XCTAssertTrue(el(app, "viewerPlateToggle").waitForExistence(timeout: 10), "Show the plate, top left")
        XCTAssertTrue(el(app, "viewerBedNote").exists, "and the bed's size and who said so")
        XCTAssertFalse(el(app, "viewerFitWarning").exists, "a 70 mm tower fits")
        try shot("01-library-viewer-on-plate")

        let viewer = el(app, "modelViewer")
        viewer.pinch(withScale: 2.2, velocity: 2)
        try shot("02-zoomed-in")
        viewer.swipeLeft()
        try shot("03-turned")
        viewer.doubleTap()
        try shot("04-double-tap-reset")

        el(app, "viewerPlateToggle").tap()
        try shot("05-plate-hidden")
        el(app, "viewerPlateToggle").tap()

        el(app, "viewerColourButton").tap()
        XCTAssertTrue(el(app, "viewerColourConfirm").waitForExistence(timeout: 5))
        XCTAssertTrue(el(app, "viewerColourReset").exists)
        // The demo printer's own loaded filaments are offered first.
        XCTAssertTrue(app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'viewerSwatch-loaded-'")).firstMatch.exists,
                      "the printer's loaded colours come first")
        XCTAssertTrue(app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'viewerSwatch-palette-'")).firstMatch.exists)
        el(app, "viewerPart-1").tap()
        app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'viewerSwatch-palette-'")).firstMatch.tap()
        try shot("06-colour-sheet-recoloured")
        el(app, "viewerColourReset").tap()
        try shot("07-colour-sheet-after-reset")
        el(app, "viewerColourConfirm").tap()
        XCTAssertTrue(el(app, "viewerColourButton").waitForExistence(timeout: 5))
    }

    /// Open a file -> choose a file on the (demo) Mac -> the viewer sits above the page, and a one-finger drag on it turns the
    /// model instead of scrolling. Proven by the viewer being in the same place before and after the drag while the
    /// button below it has not moved either.
    func testOpenAFileViewerTurnsRatherThanScrolls() throws {
        let app = launch()
        // THE MAKE TAB IS A DRILL-DOWN. Tapping the tab shows the doors, not the rows, so looking straight
        // for a label containing "Open a file" found nothing -- the row is real and works, it is one tap
        // further in. `openMakeSource` (PrinterPilotUITests.swift) finds the door that holds `prepare`.
        let open = openMakeSource(app, "prepare")
        scrollTo(app, open)
        open.tap()
        el(app, "place-downloads").tap()
        let file = app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS[c] 'dragon.3mf'")).firstMatch
        XCTAssertTrue(file.waitForExistence(timeout: 15))
        try shot("12-open-a-file-browser")
        file.tap()
        // Downloads is outside the PrinterPilot folder, so the move/copy/leave question comes first now.
        answerLeaveItWhereItIs(app)
        XCTAssertTrue(el(app, "modelViewer").waitForExistence(timeout: 20))
        let button = el(app, "prepareFileButton")
        // THE VIEWER'S LAYOUT DIFFERS BY STATE: with no printer chosen it shows the "Which printer is this for?" list
        // (the element is 382.67 tall there) and once one is chosen it shows the plate (340 tall). The run starts with no
        // printer remembered, so choose one first and measure only after the layout has settled. Before this, the
        // drag itself landed on a printer row, chose it, and the frame change was mistaken for the page scrolling.
        let choice = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'viewerChoosePrinter-'")).firstMatch
        XCTAssertTrue(choice.waitForExistence(timeout: 10), "no printer remembered, so the viewer asks which one")
        choice.tap()
        XCTAssertTrue(el(app, "viewerPlateToggle").waitForExistence(timeout: 10), "the plate is drawn once a printer is chosen")
        XCTAssertFalse(el(app, "viewerChooser").exists, "the question is gone before we measure")
        try shot("13-open-a-file-viewer-before")
        let before = (el(app, "modelViewer").frame, button.frame)
        XCTAssertEqual(before.0.height, 340, accuracy: 1, "the viewer is its declared 340 pt once settled")
        el(app, "modelViewer").swipeLeft()
        el(app, "modelViewer").swipeUp()
        let after = (el(app, "modelViewer").frame, button.frame)
        try shot("14-open-a-file-viewer-after-drag")
        XCTAssertEqual(before.0, after.0, "the page did not scroll under the finger")
        XCTAssertEqual(before.1, after.1)
    }

    /// Open a file -> a folder holding G-code. Every row must read as tappable (full strength, a chevron) and a G-code row
    /// must OPEN, to a screen that offers the queue. G-code rows were greyed out and could not be tapped. The screenshots are
    /// the evidence for how it LOOKS; the assertions pin that it is enabled and opens.
    func testGcodeRowsInTheOpenAFileBrowserAreTappableAndOpen() throws {
        let app = launch()
        let open = openMakeSource(app, "prepare")
        scrollTo(app, open)
        open.tap()
        el(app, "place-desktop").tap()
        let folder = el(app, "file-Prints")
        XCTAssertTrue(folder.waitForExistence(timeout: 15))
        folder.tap()
        let gcode = el(app, "file-phone-stand.gcode")
        XCTAssertTrue(gcode.waitForExistence(timeout: 15))
        XCTAssertTrue(gcode.isEnabled, "a G-code row must not be disabled")
        try shot("20-open-a-file-gcode-row")
        gcode.tap()
        // Desktop is outside the PrinterPilot folder, so the move/copy/leave question comes first.
        answerLeaveItWhereItIs(app)
        XCTAssertTrue(el(app, "queueGcodeButton").waitForExistence(timeout: 20), "a G-code file offers the queue")
        XCTAssertFalse(el(app, "prepareFileButton").exists, "a sliced file is not offered 'get it ready'")
        try shot("21-open-a-file-gcode-opened")
    }

    /// Make -> a prepared file ("Ready to print") reaches the viewer too, through the model behind the prepared file.
    func testAPreparedFileOffersItsModel() throws {
        let app = launch()
        app.tabBars.buttons["Make"].tap()
        let b = el(app, "makeSeeModel-adapt-badge")
        XCTAssertTrue(b.waitForExistence(timeout: 15), "Ready to print offers the model behind the prepared file")
        scrollTo(app, b)
        b.tap()
        XCTAssertTrue(el(app, "modelViewer").waitForExistence(timeout: 20))
        try shot("08-prepared-file-viewer")
    }

    /// A real model from a real hub reply (path in `PP_VIEWER_JSON`), on the demo printers' plates.
    func testARealModelInColour() throws {
        let json = ProcessInfo.processInfo.environment["PP_VIEWER_JSON"] ?? "/tmp/ppviz/robin.json"
        guard FileManager.default.fileExists(atPath: json) else { throw XCTSkip("no real hub reply at \(json)") }
        let app = launch(model: json)
        openFromLibrary(app)
        XCTAssertTrue(el(app, "viewerSimplified").waitForExistence(timeout: 10), "a million-triangle file says it was simplified")
        chooseAPrinter(app, "sv08-max")
        XCTAssertTrue(el(app, "viewerColourWarning").waitForExistence(timeout: 10), "six colours on the one-colour Max says so")
        XCTAssertTrue(el(app, "viewerColourWarning").label.contains("This model uses 6 colours. The SV08 Max prints one."))
        try shot("10-real-model-six-colours-on-single-colour-max")
        el(app, "viewerColourButton").tap()
        XCTAssertTrue(el(app, "viewerPart-5").waitForExistence(timeout: 5), "six colours, six parts to recolour")
        try shot("11-real-model-colour-sheet")
    }

    func testFitsShots() throws {
        let app = launch()
        openFromLibrary(app)
        chooseAPrinter(app, "u1")
        Thread.sleep(forTimeInterval: 6)
        let line = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Fits ")).firstMatch
        XCTAssertTrue(line.waitForExistence(timeout: 20))
        try shot("fits-1-viewer-line")
        line.tap()
        Thread.sleep(forTimeInterval: 2)
        try shot("fits-2-sheet-top")
        app.swipeUp(); try shot("fits-3-sheet-mid")
        app.swipeUp(); try shot("fits-4-sheet-u1-long")
        app.swipeUp(); try shot("fits-5-sheet-end")
        let prep = el(app, "fitsPrepare-a1")
        if prep.exists { prep.tap() }
        Thread.sleep(forTimeInterval: 3)
        try shot("fits-6-prepare-result-in-make")
    }

    /// Fill the plate, then Slicer settings: the one model page opens, and nothing is sliced by opening it.
    func testSlicerSettingsFromAFilledPlateOpenTheModelPage() throws {
        let app = launch()
        openFromLibrary(app)
        chooseAPrinter(app, "u1")
        let fill = el(app, "copiesFill")
        XCTAssertTrue(fill.waitForExistence(timeout: 20))
        scrollTo(app, fill)
        fill.tap()
        let slicer = el(app, "fileToolsSlicer")
        XCTAssertTrue(slicer.waitForExistence(timeout: 10))
        scrollTo(app, slicer)
        slicer.tap()
        XCTAssertTrue(el(app, "modelPageTitle").waitForExistence(timeout: 20), "Slicer settings opens the model page")
        XCTAssertFalse(el(app, "sliceDone").exists, "opening it slices nothing")
        try shot("fits-7-model-page")
    }

    /// A plate of copies that slices to over a day or a reel offers the largest count under both, and taking it goes back to
    /// setup with nothing sliced. The way there is the model page's More slice settings.
    func testALongPlateOffersFewerCopies() throws {
        let app = launch()
        openFromLibrary(app)
        chooseAPrinter(app, "u1")
        func tap(_ id: String, _ wait: TimeInterval = 20) {
            let e = el(app, id)
            XCTAssertTrue(e.waitForExistence(timeout: wait), id)
            scrollTo(app, e)
            e.tap()
        }
        tap("copiesFill")
        tap("fileToolsSlicer")
        tap("modelStep-settings")
        tap("modelConfirm")
        tap("modelMoreSliceSettings")
        tap("sliceButton")
        XCTAssertTrue(el(app, "sliceLongPlate").waitForExistence(timeout: 60), "a plate over a day or a reel says so")
        try shot("fits-8-long-plate")
        tap("sliceLongPlateUse")
        XCTAssertTrue(el(app, "sliceButton").waitForExistence(timeout: 20), "back at setup, not slicing")
        XCTAssertFalse(el(app, "sliceLongPlate").exists)
        try shot("fits-9-after-fewer-copies")
    }
}
