import XCTest

/// READY TO PRINT AGAINST THE REAL HUB. Opt-in and skipped unless `PP_LIVE_SHOTS_DIR`, `PP_LIVE_HUB_ADDRESS` and
/// `PP_LIVE_HUB_TOKEN_FILE` are set, like the other live tours.
///
/// It ONLY navigates and reads: Jobs, a ready file's start sheet (opened by tapping the row or Print), a colour row's picker,
/// and the printer's page. It NEVER taps "Start printing", and closes every sheet with Close/Cancel. Nothing is sent to a
/// printer by anything this test touches.
final class ReadyToPrintLiveTourTests: XCTestCase {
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

    private func shot(_ name: String, settle: TimeInterval = 3) {
        Thread.sleep(forTimeInterval: settle)
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir!)/\(name).png"))
        // The words on screen beside each picture, for the judge and for the record.
        let words = app.descendants(matching: .any).allElementsBoundByIndex.prefix(400)
            .compactMap { e -> String? in let l = e.label; return l.isEmpty ? nil : l }
        try? words.joined(separator: "\n").write(toFile: "\(dir!)/\(name).txt", atomically: true, encoding: .utf8)
    }

    private func element(_ id: String) -> XCUIElement { app.descendants(matching: .any).matching(identifier: id).firstMatch }

    private func firstElement(prefix: String) -> XCUIElement {
        app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH %@", prefix)).firstMatch
    }

    private func scrollTo(_ e: XCUIElement, swipes: Int = 8) -> Bool {
        for _ in 0..<swipes {
            if e.exists && e.isHittable { return true }
            app.swipeUp()
            Thread.sleep(forTimeInterval: 1)
        }
        return e.exists && e.isHittable
    }

    /// Closes whichever start sheet is open, by its Close or Cancel. Never Start.
    private func closeSheet() {
        for label in ["Close", "Cancel"] where app.buttons[label].exists && app.buttons[label].isHittable {
            app.buttons[label].tap(); Thread.sleep(forTimeInterval: 1.5); return
        }
        app.swipeDown(velocity: .fast)
    }

    func testReadyToPrintIsFoundAndOpens() throws {
        let jobs = app.tabBars.buttons["Jobs"]
        XCTAssertTrue(jobs.waitForExistence(timeout: 40))
        jobs.tap()
        shot("r1-jobs-top", settle: 8)
        let h3c = element("jobsGroupCard-bambu-h3c")
        if scrollTo(h3c) { shot("r2-jobs-h3c-group") }

        // THE H3C FILE: tap its row (it opens the start sheet, Start held while the printer is busy).
        let rows = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'queueEntry-'"))
        var opened = false
        for i in 0..<min(rows.count, 8) {
            let row = rows.element(boundBy: i)
            guard row.exists, row.label.localizedCaseInsensitiveContains("globe") || row.label.localizedCaseInsensitiveContains("winfrow") else { continue }
            _ = scrollTo(row)
            shot("r3-globes-row")
            row.staticTexts.firstMatch.tap()
            opened = element("colourMapFile").waitForExistence(timeout: 60) || element("startName").waitForExistence(timeout: 5)
            shot("r4-globes-start-sheet", settle: 5)
            if opened {
                let colour = firstElement(prefix: "colourRow-")
                if colour.exists { colour.tap(); shot("r5-globes-colour-picker") }
                app.swipeUp(); shot("r6-globes-start-sheet-bottom")
                closeSheet()
            }
            break
        }
        NSLog("PPLIVE globes sheet opened=%@", opened ? "yes" : "no")

        // ANY FILE WITH PRINT ON IT (a free printer): the button opens the plain or tray sheet. Start is not touched.
        let print = firstElement(prefix: "queueStart-")
        if scrollTo(print, swipes: 6) {
            shot("r7-print-button")
            print.tap()
            _ = element("startPrint").waitForExistence(timeout: 60) || element("colourMapStart").waitForExistence(timeout: 5)
            shot("r8-print-sheet", settle: 5)
            closeSheet()
        }

        // THE PRINTER'S OWN PAGE: its Ready to print card.
        app.tabBars.buttons["Printers"].tap()
        let open = element("cardControls-bambu-h3c")
        if open.waitForExistence(timeout: 30) {
            open.tap()
            let card = element("printerReady-bambu-h3c")
            if scrollTo(card, swipes: 4) { shot("r9-h3c-page-ready") } else { shot("r9-h3c-page-no-ready-card") }
        } else {
            shot("r9-printers-no-h3c-card")
        }
    }
}
