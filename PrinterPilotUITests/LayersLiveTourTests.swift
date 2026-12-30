import XCTest

/// A4 + A5 AGAINST THE REAL HUB: the layers of the print running now, following it, with the nozzle where the printer is,
/// and the in-layer move scrubber. Opt-in and skipped unless `PP_LIVE_SHOTS_DIR`, `PP_LIVE_HUB_ADDRESS` and
/// `PP_LIVE_HUB_TOKEN_FILE` are set. It ONLY navigates and reads: it opens a printer's page and the layer preview, and moves
/// the preview's own sliders (which change what is drawn on the phone, nothing else). No button that starts, pauses,
/// cancels, prints, deletes or sends anything to a printer is touched.
final class LayersLiveTourTests: XCTestCase {
    private var dir: String!
    private let app = XCUIApplication()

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

    private func shot(_ name: String, settle: TimeInterval = 2) {
        Thread.sleep(forTimeInterval: settle)
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir!)/\(name).png"))
    }

    private func element(_ id: String) -> XCUIElement { app.descendants(matching: .any).matching(identifier: id).firstMatch }

    /// Scrolls the page until `e` is on screen and hittable.
    private func scrollTo(_ e: XCUIElement, swipes: Int = 8) -> Bool {
        for _ in 0..<swipes {
            if e.exists && e.isHittable { return true }
            app.swipeUp()
            Thread.sleep(forTimeInterval: 1)
        }
        return e.exists && e.isHittable
    }

    func testThePrintingJobsLayersFollowThePrint() throws {
        let printers = app.tabBars.buttons["Printers"]
        XCTAssertTrue(printers.waitForExistence(timeout: 30))
        printers.tap()
        // The SV08 Max is the Klipper printer that reports where it is in the file. Its "Controls" link opens its page.
        let open = element("cardControls-sv08-max")
        guard open.waitForExistence(timeout: 30) else { shot("a4-0-no-sv08-card"); throw XCTSkip("the SV08 Max is not printing now") }
        open.tap()
        let layers = element("printerLiveLayers")
        XCTAssertTrue(layers.waitForExistence(timeout: 30), "the printer page offers the layers of the print")
        XCTAssertTrue(scrollTo(layers))
        shot("a4-1-printer-page-layers-button", settle: 1)
        layers.tap()

        let viewer = element("layerViewer")
        XCTAssertTrue(viewer.waitForExistence(timeout: 240), "the preview opens (the hub may read a big file first)")
        let live = element("layersLiveSentence")
        XCTAssertTrue(live.waitForExistence(timeout: 60), "the live readout says which layer is printing")
        shot("a4-2-live-opened", settle: 20)       // windows arrive for a while on a big print
        NSLog("PPLIVE sentence=%@ viewer=%@", live.label, viewer.value as? String ?? "")
        let move = element("layerMoveSentence")
        if move.waitForExistence(timeout: 30) { NSLog("PPLIVE move=%@", move.label) }
        shot("a4-3-live-settled", settle: 30)

        // The preview's own sliders: the scrubber inside the layer (phone-side drawing only).
        let slider = app.sliders["layerMoveSlider"]
        if scrollTo(slider, swipes: 3) {
            slider.adjust(toNormalizedSliderPosition: 0.3)
            shot("a4-4-scrubbed-inside-the-layer", settle: 2)
        }
        let toggle = element("layersRetractToggle")
        if toggle.exists && toggle.isHittable {
            flip(toggle)
            shot("a4-5-retractions-shown", settle: 2)
        }
        let follow = element("layersFollow")
        app.swipeDown(); app.swipeDown()
        if follow.exists && follow.isHittable {
            follow.tap()
            shot("a4-6-following-again", settle: 4)
        }
        app.buttons["layersDone"].tap()
        Thread.sleep(forTimeInterval: 1)
        printerFileLayersTour()
    }

    /// Turns a SwiftUI switch by tapping the switch itself. The element's centre is its LABEL, and a tap on a Toggle's label
    /// does not turn it on iOS — which is why the earlier tour's `toggle.tap()` never showed the markers.
    private func flip(_ toggle: XCUIElement) {
        let sw = toggle.switches.firstMatch
        if sw.exists && sw.isHittable && sw.frame.width < toggle.frame.width { sw.tap(); return }
        toggle.coordinate(withNormalizedOffset: CGVector(dx: 0.9, dy: 0.5)).tap()
    }

    /// The RETRACTION MARKERS on a real file the hub keeps for the SV08 Max: the last layer of the 19 kids' glasses, that
    /// layer alone, markers on, then zoomed in. Compare with the hub's own `retracts` for that layer (`POST
    /// /v1/preview/toolpaths {path, from: 67, count: 1, scalars: true}`). Only the preview's own controls are moved.
    func testRetractionMarkersOnAKeptPrinterFile() throws {
        let env = ProcessInfo.processInfo.environment
        let fileName = env["PP_LIVE_RETRACT_FILE"] ?? "19x_Visors_90pct_Kids_SV08Max_6h58m_188g.gcode"
        let wantLayer = env["PP_LIVE_RETRACT_LAYER"] ?? "67"
        let printers = app.tabBars.buttons["Printers"]
        XCTAssertTrue(printers.waitForExistence(timeout: 30))
        printers.tap()
        let open = element("cardControls-sv08-max")
        guard open.waitForExistence(timeout: 30) else { shot("r-0-no-sv08-card"); throw XCTSkip("no SV08 Max card") }
        open.tap()
        let fileLayers = element("fileLayers-\(fileName)")
        guard scrollTo(fileLayers, swipes: 20) else { shot("r-0-no-file-row"); XCTFail("no Layers button for \(fileName)"); return }
        fileLayers.tap()
        let viewer = element("layerViewer")
        XCTAssertTrue(viewer.waitForExistence(timeout: 240), "the preview opens")
        // Every layer's window has arrived when the progress capsule goes.
        let progress = element("layersProgress")
        for _ in 0..<120 where progress.exists { Thread.sleep(forTimeInterval: 1) }

        shot("r-0-loaded", settle: 1)
        try? app.debugDescription.write(toFile: "\(dir!)/r-0-tree.txt", atomically: true, encoding: .utf8)
        // Go to the layer the hub was asked about, by the typed jump.
        let readout = element("layerReadout")
        XCTAssertTrue(readout.waitForExistence(timeout: 10), "the rail's readout is reachable")
        if readout.exists { readout.tap() }
        let field = element("layerJumpField")
        if field.waitForExistence(timeout: 5) {
            field.typeText(wantLayer)
            element("layerJumpGo").tap()
        }
        Thread.sleep(forTimeInterval: 2)
        NSLog("PPLIVE layer=%@", element("layerSentence").label)
        let only = element("layerOnlyToggle")
        if only.exists && only.isHittable { flip(only) }
        shot("r-1-layer-alone-markers-off", settle: 3)
        let before = viewer.value as? String ?? ""

        let toggle = element("layersRetractToggle")
        XCTAssertTrue(toggle.waitForExistence(timeout: 30), "a file with retractions offers the markers")
        XCTAssertTrue(toggle.isHittable, "the markers switch can be reached; frame \(toggle.frame)")
        flip(toggle)
        Thread.sleep(forTimeInterval: 2)
        let after = viewer.value as? String ?? ""
        NSLog("PPLIVE before=%@ after=%@ toggle=%@", before, after, toggle.value as? String ?? "")
        XCTAssertEqual(toggle.value as? String, "1", "the switch is on after one tap")
        XCTAssertTrue(after.contains("retractions marked"), "the 3D view says the markers are drawn: \(after)")
        shot("r-2-markers-on", settle: 3)
        viewer.pinch(withScale: 3, velocity: 2)
        shot("r-3-markers-zoomed", settle: 3)
        viewer.pinch(withScale: 2.5, velocity: 2)
        shot("r-4-markers-zoomed-more", settle: 3)
        if app.buttons["layersDone"].exists { app.buttons["layersDone"].tap() }
    }

    private func printerFileLayersTour() {
        // A file on the printer: its own Layers button (the row's play and delete buttons are NOT touched).
        let fileLayers = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'fileLayers-'")).firstMatch
        if scrollTo(fileLayers) {
            shot("a4-7-printer-files-layers-buttons", settle: 1)
            fileLayers.tap()
            if element("layerViewer").waitForExistence(timeout: 240) { shot("a4-8-printer-file-layers", settle: 15) }
            if app.buttons["layersDone"].exists { app.buttons["layersDone"].tap() }
        }
    }
}
