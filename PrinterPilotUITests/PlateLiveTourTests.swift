import XCTest

/// EVERY COPY ON THE PLATE, IN 3D, against a REAL hub. Opt-in: skipped unless `PP_LIVE_SHOTS_DIR`, `PP_LIVE_HUB_ADDRESS` and
/// `PP_LIVE_HUB_TOKEN_FILE` are set. It only READS the hub: no printer command is sent, nothing is started, skipped or changed. One PNG
/// per stop.
final class PlateLiveTourTests: XCTestCase {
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

    private var viewer: XCUIElement { app.descendants(matching: .any).matching(identifier: "modelViewer").firstMatch }

    /// Jobs: the "Printing now" row's picture, then the 3D viewer it opens with every copy; turn it, zoom it.
    func testJobsPrintingNowOpensThePlateIn3D() {
        let jobs = app.tabBars.buttons["Jobs"]
        XCTAssertTrue(jobs.waitForExistence(timeout: 30))
        jobs.tap()
        Thread.sleep(forTimeInterval: 8)
        shot("1-jobs-printing-now")
        let row = app.descendants(matching: .any).matching(identifier: "queueRow-sv08-max").firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 20))
        let tile = row.descendants(matching: .any).matching(identifier: "filePicture").firstMatch
        if tile.exists { tile.tap() } else { row.coordinate(withNormalizedOffset: CGVector(dx: 0.2, dy: 0.4)).tap() }
        XCTAssertTrue(viewer.waitForExistence(timeout: 40), "the render opened the 3D viewer")
        shot("2-plate-3d-all-copies", settle: 40)
        let v = viewer
        v.coordinate(withNormalizedOffset: CGVector(dx: 0.4, dy: 0.5))
            .press(forDuration: 0.1, thenDragTo: v.coordinate(withNormalizedOffset: CGVector(dx: 0.75, dy: 0.42)))
        shot("3-plate-rotated", settle: 2)
        v.pinch(withScale: 2.2, velocity: 2)
        shot("4-plate-rotated-and-zoomed", settle: 2)
        v.doubleTap()
        shot("5-plate-reset", settle: 2)
    }

    /// Printer page: the files list tile (flat in build 38) and the bed mesh 3D view.
    func testPrinterFilesTileAndBedMesh() {
        let printers = app.tabBars.buttons["Printers"]
        XCTAssertTrue(printers.waitForExistence(timeout: 30))
        printers.tap()
        Thread.sleep(forTimeInterval: 8)
        shot("10-printers")
        let card = app.descendants(matching: .any).matching(identifier: "printerCard-sv08-max").firstMatch
        XCTAssertTrue(card.waitForExistence(timeout: 20))
        card.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.08)).tap()
        Thread.sleep(forTimeInterval: 6)
        shot("11-printer-detail")
        let mesh = app.buttons["openBedMesh3D"]
        for _ in 0..<8 where !mesh.exists { app.swipeUp(); Thread.sleep(forTimeInterval: 0.6) }
        if mesh.exists {
            // Bring the whole bed card (picture and colour key) into view before photographing it: the card's "3D view" button
            // sits at the card's top, so nudge the page until that button is in the upper part of the screen.
            for _ in 0..<12 {
                let y = mesh.frame.minY
                if y > 150 && y < 380 { break }
                let from = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: y >= 380 ? 0.6 : 0.4))
                let to = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: y >= 380 ? 0.45 : 0.55))
                from.press(forDuration: 0.05, thenDragTo: to)
                Thread.sleep(forTimeInterval: 0.8)
            }
            Thread.sleep(forTimeInterval: 3)
            shot("12-bed-mesh-card")
            mesh.tap()
            Thread.sleep(forTimeInterval: 5)
            shot("13-bed-mesh-3d")
            let scene = app.descendants(matching: .any).matching(identifier: "bedMeshScene").firstMatch
            if scene.exists {
                scene.coordinate(withNormalizedOffset: CGVector(dx: 0.3, dy: 0.5))
                    .press(forDuration: 0.1, thenDragTo: scene.coordinate(withNormalizedOffset: CGVector(dx: 0.7, dy: 0.4)))
                scene.pinch(withScale: 1.6, velocity: 1.5)
                shot("14-bed-mesh-rotated-zoomed")
            }
            app.swipeDown(velocity: .fast)   // close the sheet
        }
        for _ in 0..<8 where !app.buttons["openAllFiles"].exists { app.swipeUp(); Thread.sleep(forTimeInterval: 0.6) }
        shot("15-files-on-printer")
        let tile = app.descendants(matching: .any).matching(identifier: "filePicture").allElementsBoundByIndex
            .first { $0.isHittable && $0.frame.width < 60 }
        tile?.tap()
        if viewer.waitForExistence(timeout: 40) { shot("16-files-tile-3d", settle: 14) }
    }
}
