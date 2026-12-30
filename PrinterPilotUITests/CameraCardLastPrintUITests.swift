import XCTest

/// The printer page's camera card after a print, in the real app against the MockHub with the U1 idle after its print finished
/// (`--mockhub-u1-finished`). The card shows the print's last picture; tapping it opens that print's playback at its end, with "Back to
/// live"; the card's "Live" button switches it to the live camera.
///
/// Set `TEST_RUNNER_PP_SHOTS_DIR` to also write a PNG of each step.
final class CameraCardLastPrintUITests: XCTestCase {
    private let app = XCUIApplication()

    private func shot(_ name: String) {
        guard let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty else { return }
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        Thread.sleep(forTimeInterval: 0.8)
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
    }

    private func openU1() {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state", "--mockhub-u1-finished"]
        app.launch()
        let card = app.buttons["printerCard-u1"]
        XCTAssertTrue(card.waitForExistence(timeout: 20))
        card.tap()
        // The page has its own title bar since the redesign, so its Back button is what says it opened.
        XCTAssertTrue(app.descendants(matching: .any)["printerPageBack"].firstMatch.waitForExistence(timeout: 10))
    }

    func testTheCardShowsTheLastPictureAndOpensItsPlaybackAtTheEnd() {
        openU1()
        let last = app.buttons["lastPrintShot"]
        XCTAssertTrue(last.waitForExistence(timeout: 10), "an idle printer after a print shows the print's last picture")
        XCTAssertTrue(last.label.contains("wing_mount_4colour"), last.label)
        XCTAssertTrue(app.buttons["cameraCardLive"].exists, "with a button for the live camera")
        shot("lastprint-card")
        last.tap()
        XCTAssertTrue(app.buttons["closeCamera"].waitForExistence(timeout: 10))
        // Opened on the finished print, not on now: the camera screen offers the way back to live.
        XCTAssertTrue(app.buttons["backToLive"].waitForExistence(timeout: 10), "playback opens in the print's past, at its end")
        shot("lastprint-playback")
    }

    func testLiveSwitchesTheCardToTheLiveCamera() {
        openU1()
        let live = app.buttons["cameraCardLive"]
        XCTAssertTrue(live.waitForExistence(timeout: 10))
        live.tap()
        XCTAssertTrue(app.buttons["Open camera Snapmaker U1"].waitForExistence(timeout: 5), "the live card, as before")
        XCTAssertFalse(app.buttons["lastPrintShot"].exists)
        shot("lastprint-live")
    }
}
