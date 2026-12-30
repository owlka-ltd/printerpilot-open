import XCTest

/// HOW LONG THE FULL-SCREEN CAMERA TAKES TO OPEN, against a REAL hub (it once lagged badly). Opt-in: skipped
/// unless `PP_LIVE_SHOTS_DIR`, `PP_LIVE_HUB_ADDRESS` and `PP_LIVE_HUB_TOKEN_FILE` are set. It only READS the hub: no printer command is
/// sent. Prints `CAMERA-OPEN-TIMING` lines: seconds from the tap to (a) the camera screen existing, (b) a picture on it (the
/// "Connecting" placeholder gone), (c) the timeline (`scrubber`) being ready.
final class CameraOpenLiveTimingTests: XCTestCase {
    private let app = XCUIApplication()

    override func setUpWithError() throws {
        continueAfterFailure = true
        let env = ProcessInfo.processInfo.environment
        guard let d = env["PP_LIVE_SHOTS_DIR"], !d.isEmpty, let address = env["PP_LIVE_HUB_ADDRESS"],
              let tokenFile = env["PP_LIVE_HUB_TOKEN_FILE"],
              let token = try? String(contentsOfFile: tokenFile, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
              !token.isEmpty else { throw XCTSkip("live timing is opt-in") }
        try FileManager.default.createDirectory(atPath: d, withIntermediateDirectories: true)
        app.launchArguments = ["--uitesting", "--seed-live-hub", "--reset-ui-state"]
        app.launchEnvironment = ["PP_SEED_HUB_ADDRESS": address, "PP_SEED_HUB_TOKEN": token]
        app.launch()
    }

    private func el(_ id: String) -> XCUIElement { app.descendants(matching: .any).matching(identifier: id).firstMatch }

    func testOpeningTheCameraIsInstant() throws {
        let dir = ProcessInfo.processInfo.environment["PP_LIVE_SHOTS_DIR"] ?? "/tmp"
        let printers = app.tabBars.buttons["Printers"]
        XCTAssertTrue(printers.waitForExistence(timeout: 30))
        printers.tap()
        let cam = el("cardCamera-sv08-max")
        XCTAssertTrue(cam.waitForExistence(timeout: 30))
        Thread.sleep(forTimeInterval: 8)            // the list and the card's own timeline have settled, as they have for the user
        for run in 1...3 {
            let t0 = Date()
            cam.tap()
            let opened = el("closeCamera").waitForExistence(timeout: 60)
            let tOpen = Date().timeIntervalSince(t0)
            // a picture: the placeholder is gone, or never showed
            var tPicture = -1.0
            while Date().timeIntervalSince(t0) < 60 {
                if !el("cameraConnecting").exists { tPicture = Date().timeIntervalSince(t0); break }
                Thread.sleep(forTimeInterval: 0.02)
            }
            let ready = el("scrubber").waitForExistence(timeout: 60)
            let tReady = Date().timeIntervalSince(t0)
            print("CAMERA-OPEN-TIMING run=\(run) opened=\(opened) screen=\(String(format: "%.2f", tOpen)) picture=\(String(format: "%.2f", tPicture)) timeline=\(ready ? String(format: "%.2f", tReady) : "never")")
            if run == 1 { try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir)/camera-open-run1.png")) }
            el("closeCamera").tap()
            Thread.sleep(forTimeInterval: 2)
        }
    }

    /// HOW LONG THE X TAKES TO CLOSE IT (build 41: the X "does nothing for 8-10 s, then it closes"). Prints
    /// `CAMERA-CLOSE-TIMING` lines: seconds from the tap to the camera screen being gone.
    func testClosingTheCameraIsInstant() throws {
        let printers = app.tabBars.buttons["Printers"]
        XCTAssertTrue(printers.waitForExistence(timeout: 30))
        printers.tap()
        let cam = el("cardCamera-sv08-max")
        XCTAssertTrue(cam.waitForExistence(timeout: 30))
        Thread.sleep(forTimeInterval: 8)
        for run in 1...3 {
            cam.tap()
            XCTAssertTrue(el("closeCamera").waitForExistence(timeout: 60))
            Thread.sleep(forTimeInterval: run == 1 ? 1 : 4)   // closed early (still loading), and once settled
            let close = el("closeCamera")
            let t0 = Date()
            close.tap()
            let tTapped = Date().timeIntervalSince(t0)
            var gone = -1.0
            while Date().timeIntervalSince(t0) < 30 {
                if !close.exists { gone = Date().timeIntervalSince(t0); break }
                Thread.sleep(forTimeInterval: 0.02)
            }
            print("CAMERA-CLOSE-TIMING run=\(run) tapReturned=\(String(format: "%.2f", tTapped)) gone=\(String(format: "%.2f", gone))")
            XCTAssertTrue(cam.waitForExistence(timeout: 30))
            Thread.sleep(forTimeInterval: 1)
        }
    }
}
