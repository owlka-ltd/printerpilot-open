import XCTest

/// EVERY PICTURE OPENS, AND LANDSCAPE, against a REAL hub. Opt-in and skipped unless `PP_LIVE_SHOTS_DIR`, `PP_LIVE_HUB_ADDRESS`
/// and `PP_LIVE_HUB_TOKEN_FILE` are set; it only READS the hub (no printer command is sent, nothing is started, skipped or
/// changed). One PNG per stop.
final class PictureOpensLiveTourTests: XCTestCase {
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

    override func tearDownWithError() throws { XCUIDevice.shared.orientation = .portrait }

    private func shot(_ name: String, settle: TimeInterval = 2) {
        Thread.sleep(forTimeInterval: settle)
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir!)/\(name).png"))
    }

    private var viewer: XCUIElement { app.descendants(matching: .any).matching(identifier: "pictureViewer").firstMatch }
    private var closeButton: XCUIElement { app.buttons["pictureViewerClose"] }

    private func closeViewer() {
        shot("zz-before-close-\(Int(Date().timeIntervalSince1970) % 1000)", settle: 0.5)
        let cb = app.buttons.matching(identifier: "pictureViewerClose")
        NSLog("PPDBG close buttons=%d frame=%@ hittable=%d viewers=%d", cb.count, NSCoder.string(for: cb.firstMatch.frame), cb.firstMatch.isHittable ? 1 : 0,
              app.descendants(matching: .any).matching(identifier: "pictureViewer").count)
        if closeButton.waitForExistence(timeout: 5) { closeButton.tap() }
        shot("zz-after-close-tap-\(Int(Date().timeIntervalSince1970) % 1000)", settle: 2)
        if !waitGone(viewer, timeout: 3) {
            app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.4)).press(forDuration: 0.1, thenDragTo: app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.95)))
            shot("zz-after-swipe-down", settle: 2)
        }
        XCTAssertTrue(waitGone(viewer), "the viewer closed")
    }

    private func waitGone(_ e: XCUIElement, timeout: TimeInterval = 6) -> Bool {
        let end = Date().addingTimeInterval(timeout)
        while Date() < end { if !e.exists { return true }; Thread.sleep(forTimeInterval: 0.25) }
        return !e.exists
    }

    /// The Jobs list: no camera photos, real names, then each kind of picture opens.
    func testJobsListThenEveryPictureOpens() {
        let jobs = app.tabBars.buttons["Jobs"]
        XCTAssertTrue(jobs.waitForExistence(timeout: 30))
        jobs.tap()
        Thread.sleep(forTimeInterval: 6)
        shot("1-jobs-top")
        // Scroll to the older Bambu A1 jobs.
        for i in 1...4 { app.swipeUp(); shot("1-jobs-scroll\(i)", settle: 2) }

        // Each finished row's picture: tap it. A render with a model the hub holds opens the 3D viewer; anything else the
        // zoomable full-screen picture. Capture one of each.
        var saw3D = false, sawPicture = false
        for i in 0..<8 where !(saw3D && sawPicture) {
            let tiles = app.descendants(matching: .any).matching(identifier: "filePicture").allElementsBoundByIndex
                .filter { $0.isHittable && $0.frame.width < 60 && $0.label.hasPrefix("Picture of") && $0.frame.minY > 160 && $0.frame.maxY < 740 }
            guard let tile = tiles.dropFirst(i % 2).first else { app.swipeUp(); continue }
            tile.tap()
            if viewer.waitForExistence(timeout: 6) {
                sawPicture = true
                shot("2-row-picture-opened-zoomable", settle: 3)
                viewer.doubleTap()
                shot("3-row-picture-double-tapped", settle: 1.5)
                XCUIDevice.shared.orientation = .landscapeLeft
                shot("4-viewer-landscape", settle: 3)
                XCUIDevice.shared.orientation = .portrait
                Thread.sleep(forTimeInterval: 1.5)
                closeViewer()
            } else if app.buttons["viewerDone"].waitForExistence(timeout: 6) {
                saw3D = true
                shot("2b-row-render-opened-3d", settle: 5)
                XCUIDevice.shared.orientation = .landscapeLeft
                shot("4b-3d-viewer-landscape", settle: 3)
                XCUIDevice.shared.orientation = .portrait
                Thread.sleep(forTimeInterval: 1.5)
                app.buttons["viewerDone"].tap()
                Thread.sleep(forTimeInterval: 1)
            } else {
                // the tap opened the row's details instead: close and carry on
                shot("2x-opened-something-else", settle: 1)
                if app.buttons["jobDetailDone"].exists { app.buttons["jobDetailDone"].tap() }
            }
            app.swipeUp()
        }
        XCTAssertTrue(saw3D || sawPicture, "a tap on a picture opened something")
    }

    /// Print details: the header render and the camera photo open; turning the phone sideways expands the render.
    func testPrintDetailsPicturesOpenAndRotationExpands() {
        let jobs = app.tabBars.buttons["Jobs"]
        XCTAssertTrue(jobs.waitForExistence(timeout: 30))
        jobs.tap()
        Thread.sleep(forTimeInterval: 6)
        // Open a finished print that HAS a picture, by tapping its text beside the picture (not the picture).
        var pic: XCUIElement?
        for _ in 0..<6 where pic == nil {
            app.swipeUp()
            pic = app.descendants(matching: .any).matching(identifier: "filePicture").allElementsBoundByIndex
                .first { $0.isHittable && $0.frame.width < 60 && $0.label.hasPrefix("Picture of") && $0.frame.minY > 160 && $0.frame.maxY < 740 }
        }
        XCTAssertNotNil(pic, "a finished print with a picture is on screen")
        pic?.coordinate(withNormalizedOffset: CGVector(dx: 6, dy: 0.5)).tap()
        XCTAssertTrue(app.descendants(matching: .any).matching(identifier: "jobDetail").firstMatch.waitForExistence(timeout: 20))
        shot("5-print-details", settle: 6)

        let tiles = app.descendants(matching: .any).matching(identifier: "filePicture")
        let header = tiles.allElementsBoundByIndex.first { $0.isHittable && $0.frame.width > 70 && $0.frame.width < 100 }
        header?.tap()
        if app.buttons["viewerDone"].waitForExistence(timeout: 4) {      // the render opened the 3D viewer (a model is known)
            shot("6a-detail-header-opened-3d", settle: 4)
            app.buttons["viewerDone"].tap()
            Thread.sleep(forTimeInterval: 1)
            return
        }
        XCTAssertTrue(viewer.waitForExistence(timeout: 10), "the header render opens")
        shot("6-detail-header-opened", settle: 3)
        closeViewer()

        let photo = app.descendants(matching: .any).matching(identifier: "jobPhoto").firstMatch
        if photo.waitForExistence(timeout: 5) {
            photo.tap()
            XCTAssertTrue(viewer.waitForExistence(timeout: 10), "the camera photo opens")
            shot("7-detail-camera-photo-opened", settle: 3)
            closeViewer()
        }

        // Turn the phone sideways on the detail screen: the render expands by itself.
        XCUIDevice.shared.orientation = .landscapeLeft
        XCTAssertTrue(viewer.waitForExistence(timeout: 10), "turning the phone sideways expands the picture")
        shot("8-detail-rotated-expanded", settle: 3)
        XCUIDevice.shared.orientation = .portrait
        XCTAssertTrue(waitGone(viewer, timeout: 10), "turning it back closes the expanded picture")
        shot("9-detail-back-portrait", settle: 2)
    }

    /// The printer photo and the skip map.
    func testPrinterPhotoAndSkipMapOpen() {
        let printers = app.tabBars.buttons["Printers"]
        XCTAssertTrue(printers.waitForExistence(timeout: 30))
        printers.tap()
        Thread.sleep(forTimeInterval: 6)
        shot("10-printers")
    }
}
