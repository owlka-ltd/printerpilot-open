import XCTest

/// SIZE VS HOW MANY FIT against a REAL hub: the Borealis dragon on the SV08 Max. Opt-in and skipped unless `PP_LIVE_SHOTS_DIR`,
/// `PP_LIVE_HUB_ADDRESS` and `PP_LIVE_HUB_TOKEN_FILE` are set. It only READS the hub (the hub slices one piece in the background for
/// the estimate; no printer command is sent, nothing is started, skipped or changed).
final class SizeTableLiveTourTests: XCTestCase {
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
        app.launchArguments = ["--uitesting", "--seed-live-hub", "--reset-ui-state", "-viewer.lastPrinterId", "none"]
        app.launchEnvironment = ["PP_SEED_HUB_ADDRESS": address, "PP_SEED_HUB_TOKEN": token]
        app.launch()
    }

    private func shot(_ name: String, settle: TimeInterval = 2) {
        Thread.sleep(forTimeInterval: settle)
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir!)/\(name).png"))
    }

    private func el(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }

    func testBorealisOnTheSV08() throws {
        let file = ProcessInfo.processInfo.environment["PP_LIVE_MODEL_FILE"] ?? "Borealis-Fullsize_370mm-Version_Multicolor_v1.0.stl(2).3mf"
        let row = app.modelRow("folderSeeModel-\(file)", maxSwipes: 40)
        if !row.exists {
            shot("size-0-no-row", settle: 1)
            try? app.debugDescription.write(toFile: "\(dir!)/size-0-tree.txt", atomically: true, encoding: .utf8)
        }
        XCTAssertTrue(row.exists, "the folder list offers the 3D view of the model")
        row.tap()
        XCTAssertTrue(el("modelViewer").waitForExistence(timeout: 60))
        // Choose the SV08 Max when the viewer asks which printer.
        let sv = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "SV08 Max")).firstMatch
        if sv.waitForExistence(timeout: 15) { sv.tap() }
        shot("size-1-viewer", settle: 4)
        let open = el("copiesSizeTable")
        var n = 0
        while !open.isHittable && n < 6 { app.swipeUp(); n += 1 }
        XCTAssertTrue(open.waitForExistence(timeout: 30), "the Size vs. how many fit button is next to the copies controls")
        shot("size-2-button")
        open.tap()
        XCTAssertTrue(el("sizePrinterPicker").waitForExistence(timeout: 20))
        XCTAssertTrue(el("sizeRow-100").waitForExistence(timeout: 90), "the counts arrive")
        shot("size-3-counts-arriving", settle: 1)
        // The slicer estimate for one piece takes a while: wait for the working line to go.
        let working = el("sizeEstimateWorking")
        let end = Date().addingTimeInterval(240)
        while working.exists && Date() < end { Thread.sleep(forTimeInterval: 3) }
        shot("size-4-table-top", settle: 2)
        app.swipeUp(); shot("size-5-table-middle")
        app.swipeUp(); shot("size-6-table-bottom")
        // Tap a sweet-spot row: the sheet shows what the viewer is now showing, and offers Prepare.
        let chip = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@", "sizeSweet-")).firstMatch
        if chip.exists { chip.tap() } else { el("sizeRow-90").tap() }
        shot("size-7-row-chosen", settle: 3)
        XCTAssertTrue(el("sizePrepare").waitForExistence(timeout: 20))
    }
}
