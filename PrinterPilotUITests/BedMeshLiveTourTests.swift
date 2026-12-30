import XCTest

/// THE MAINSAIL-GRADE BED SCREEN against a REAL hub (Stage D). Opt-in: skipped unless `PP_LIVE_SHOTS_DIR`, `PP_LIVE_HUB_ADDRESS`
/// and `PP_LIVE_HUB_TOKEN_FILE` are set. It only NAVIGATES AND READS: it opens the SV08 Max's bed screen and changes view options
/// that live in the app (3D / flat map, smoothed / probed, measured points, remove tilt, compare with a recorded print). It never
/// touches Measure, Load or any other control that sends something to a printer. One PNG per stop.
final class BedMeshLiveTourTests: XCTestCase {
    private var dir: String!
    private let app = XCUIApplication()

    override func setUpWithError() throws {
        continueAfterFailure = true
        let env = ProcessInfo.processInfo.environment
        guard let d = env["PP_LIVE_SHOTS_DIR"], !d.isEmpty, let address = env["PP_LIVE_HUB_ADDRESS"],
              let tokenFile = env["PP_LIVE_HUB_TOKEN_FILE"],
              let token = try? String(contentsOfFile: tokenFile, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
              !token.isEmpty else { throw XCTSkip("live tour is opt-in") }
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

    private func segment(_ picker: String, _ title: String) {
        let seg = app.segmentedControls[picker].buttons[title]
        if seg.waitForExistence(timeout: 5) { seg.tap() } else { XCTFail("no segment \(title) in \(picker)") }
    }

    /// Scrolls the controls (the lower half of the sheet) until `id` is on screen.
    private func reveal(_ id: String) -> XCUIElement {
        let e = element(id)
        for _ in 0..<6 where !(e.exists && e.isHittable && e.frame.maxY < app.frame.maxY * 0.93) {
            let scroll = element("bedMeshControlsScroll")
            if scroll.exists { scroll.swipeUp(velocity: .slow) } else { app.swipeUp(velocity: .slow) }
            Thread.sleep(forTimeInterval: 0.6)
        }
        return e
    }

    private func flip(_ id: String) {
        let e = reveal(id)
        XCTAssertTrue(e.exists, "\(id) is on screen")
        // A SwiftUI Toggle's switch sits at its trailing end.
        e.coordinate(withNormalizedOffset: CGVector(dx: 0.93, dy: 0.5)).tap()
    }

    func testSV08BedMeshEveryView() {
        let printers = app.tabBars.buttons["Printers"]
        XCTAssertTrue(printers.waitForExistence(timeout: 30))
        printers.tap()
        Thread.sleep(forTimeInterval: 8)
        let card = element("printerCard-sv08-max")
        XCTAssertTrue(card.waitForExistence(timeout: 20))
        card.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.08)).tap()
        Thread.sleep(forTimeInterval: 6)
        let open = app.buttons["openBedMesh3D"]
        for _ in 0..<10 where !open.exists { app.swipeUp(); Thread.sleep(forTimeInterval: 0.6) }
        XCTAssertTrue(open.waitForExistence(timeout: 20), "the bed card offers its full view")
        open.tap()
        XCTAssertTrue(element("bedMeshScene").waitForExistence(timeout: 40), "the 3D surface opened")
        shot("d1-3d-smoothed-with-measured-points", settle: 6)

        segment("bedMeshViewPicker", "Flat map")
        XCTAssertTrue(element("bedMeshMap").waitForExistence(timeout: 10))
        shot("d2-flat-map-with-measured-points")
        let map = element("bedMeshMap")
        map.coordinate(withNormalizedOffset: CGVector(dx: 0.2, dy: 0.25)).tap()
        shot("d3-flat-map-tapped-point-readout", settle: 1)

        segment("bedMeshSourcePicker", "Probed only")
        shot("d4-flat-map-probed-only")
        segment("bedMeshViewPicker", "3D")
        shot("d5-3d-probed-only", settle: 4)
        segment("bedMeshSourcePicker", "Smoothed")

        flip("bedMeshRemoveTilt")
        shot("d6-3d-tilt-removed", settle: 4)
        segment("bedMeshViewPicker", "Flat map")
        shot("d7-flat-map-tilt-removed")
        // The numbers and the sentence for the tilt-removed bed.
        _ = reveal("bedMeshVerdict")
        shot("d8-stats-tilt-removed", settle: 1)
        flip("bedMeshRemoveTilt")

        // Compare with the bed as it was when an earlier print began (read from the hub's print ledger).
        let menu = reveal("bedMeshCompareMenu")
        XCTAssertTrue(menu.exists, "the compare button is on screen")
        menu.tap()
        shot("d9-compare-looking-up", settle: 1)
        // The print list is large (see `BedMeshScreen.compare`); wait for the dialog.
        let title = app.staticTexts["Compare with the bed when this print began"]
        let t0 = Date()
        XCTAssertTrue(title.waitForExistence(timeout: 180), "the list of earlier prints arrived")
        NSLog("PPDBG compare list took %.1f s", Date().timeIntervalSince(t0))
        shot("d10-compare-choices", settle: 1)
        let choices = app.buttons.allElementsBoundByIndex.filter { $0.label.contains("·") && $0.isHittable }
        XCTAssertFalse(choices.isEmpty, "recorded prints with a mesh are offered")
        // The newest is usually the print running now, whose mesh IS today's: take the one before it.
        (choices.count > 1 ? choices[1] : choices.first)?.tap()
        shot("d11-compare-3d", settle: 6)
        segment("bedMeshViewPicker", "Flat map")
        shot("d12-compare-flat-map", settle: 2)
        _ = reveal("bedMeshVerdict")
        shot("d13-compare-stats", settle: 1)
    }
}
