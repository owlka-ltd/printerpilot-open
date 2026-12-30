import XCTest

/// Plan E1 + E2 by tapping. Two walks:
///
///  * `CadLiveEditingLiveTourTests` -- against a REAL hub, opt-in (`PP_LIVE_SHOTS_DIR`, `PP_LIVE_HUB_ADDRESS`,
///    `PP_LIVE_HUB_TOKEN_FILE`). It only PREVIEWS: it adds steps and looks at the live model, and closes WITHOUT building, so
///    nothing is saved in the customer's Library and no printer is addressed.
///  * `CadLiveEditingMockTests` -- against the demo Mac, the flows that SAVE: reorder and build as a new version, undo, and go
///    back to an older version. `PP_SHOTS_DIR` writes the screenshots.
private func element(_ app: XCUIApplication, _ id: String) -> XCUIElement {
    app.descendants(matching: .any).matching(identifier: id).firstMatch
}

private func openWorkbench(_ app: XCUIApplication) {
    openDesignsLine(app).tap()
    XCTAssertTrue(app.navigationBars["Designs"].waitForExistence(timeout: 20))
    app.buttons["stepDesignButton"].tap()
    XCTAssertTrue(element(app, "cadWorkbench").waitForExistence(timeout: 15), "the step screen did not open")
}

private func addStep(_ app: XCUIApplication, _ op: String) {
    app.buttons["cadAddStep"].tap()
    XCTAssertTrue(element(app, "cadAddStepSheet").waitForExistence(timeout: 10))
    let row = app.buttons["addOp-\(op)"]
    XCTAssertTrue(row.waitForExistence(timeout: 10), "the picker has no \(op)")
    row.tap()
    XCTAssertTrue(element(app, "cadStepEditor").waitForExistence(timeout: 10), "adding \(op) did not open its editor")
}

private func waitFor(_ e: XCUIElement, gone: Bool = false, timeout: TimeInterval) -> Bool {
    let end = Date().addingTimeInterval(timeout)
    while Date() < end { if e.exists != gone { return true }; Thread.sleep(forTimeInterval: 0.25) }
    return e.exists != gone
}

final class CadLiveEditingLiveTourTests: XCTestCase {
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

    /// Add a box: the hub's live picture appears above its fields and above the list. Add a rounding too big for it: the step is
    /// marked with the hub's words. Close WITHOUT building.
    func testTheLiveModelFollowsTheStepsAndMarksTheOneThatCannotBeBuilt() {
        openWorkbench(app)
        shot("e1-live-1-empty-workbench")
        addStep(app, "box")
        shot("e1-live-2-box-editor", settle: 1)
        app.navigationBars.buttons.element(boundBy: 0).tap()
        XCTAssertTrue(waitFor(element(app, "cadModelSize"), timeout: 30))
        shot("e1-live-3-list-with-live-model", settle: 3)
        addStep(app, "fillet")
        app.navigationBars.buttons.element(boundBy: 0).tap()
        let marked = element(app, "cadStepProblem-fillet")
        XCTAssertTrue(waitFor(marked, timeout: 30), "the rounding the box cannot take is marked with the hub's words")
        XCTAssertTrue(element(app, "cadModelProblem").exists)
        shot("e1-live-4-failing-step-marked", settle: 2)
        XCTAssertTrue(app.buttons["cadUndo"].isEnabled)
        app.buttons["cadUndo"].tap()
        XCTAssertTrue(waitFor(marked, gone: true, timeout: 30), "undo took the rounding away again")
        shot("e1-live-5-after-undo", settle: 3)
        // Close without building: nothing is saved on the hub.
        app.buttons["cadWorkbenchClose"].tap()
        let throwAway = app.buttons["Throw them away"]
        if throwAway.waitForExistence(timeout: 5) { throwAway.tap() }
        XCTAssertTrue(waitFor(element(app, "cadWorkbench"), gone: true, timeout: 10))
    }
}

final class CadLiveEditingMockTests: XCTestCase {
    private let app = XCUIApplication()
    private var dir: String?

    override func setUpWithError() throws {
        continueAfterFailure = false
        dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"].flatMap { $0.isEmpty ? nil : $0 }
        if let dir { try FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true) }
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
        openWorkbench(app)
    }

    override func tearDownWithError() throws { app.terminate() }

    private func shot(_ name: String, settle: TimeInterval = 1.5) {
        guard let dir else { return }
        Thread.sleep(forTimeInterval: settle)
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
    }

    /// Build, reorder, build again: the SAME design gets a new version (it used to fork). Then go back to version 1 from the
    /// versions card, which is a version 3 with version 1's steps.
    func testReorderIsANewVersionAndAnyVersionCanBeGoneBackTo() {
        let name = element(app, "cadDesignName")
        name.tap(); name.typeText("Desk tidy")
        app.buttons["Done"].firstMatch.tap()
        addStep(app, "box"); app.navigationBars.buttons.element(boundBy: 0).tap()
        addStep(app, "cylinder"); app.navigationBars.buttons.element(boundBy: 0).tap()
        XCTAssertTrue(waitFor(element(app, "cadModelSize"), timeout: 15))
        app.buttons["cadBuild"].tap()
        XCTAssertTrue(app.buttons["cadBuild"].waitForExistence(timeout: 10))
        XCTAssertTrue(waitFor(element(app, "cadBuiltSize"), timeout: 20))
        shot("e2-mock-1-built-version-1")

        // Reorder through the row's menu ("Move down"): a drag in Reorder mode is the same edit, but a synthesised drag is flaky.
        let box = element(app, "cadStep-box")
        XCTAssertTrue(box.waitForExistence(timeout: 5))
        box.press(forDuration: 1.2)
        let down = app.buttons["Move down"]
        XCTAssertTrue(down.waitForExistence(timeout: 5), "the row's menu offers Move down")
        down.tap()
        Thread.sleep(forTimeInterval: 1)
        XCTAssertLessThan(element(app, "cadStep-cylinder").frame.minY, box.frame.minY, "the cylinder is now first")
        XCTAssertFalse(element(app, "cadNewDesignNotice").exists, "a reorder no longer warns of a new design")
        shot("e2-mock-2-reordered-live")
        XCTAssertTrue(app.buttons["cadUndo"].isEnabled)
        app.buttons["cadBuild"].tap()
        let note = element(app, "cadBuildNote")
        _ = waitFor(app.buttons["cadBuild"], timeout: 20)
        for _ in 0..<10 where !(note.exists && note.isHittable) { element(app, "cadStepList").swipeUp(); Thread.sleep(forTimeInterval: 0.6) }
        XCTAssertTrue(waitFor(note, timeout: 20), "the build says what it saved")
        XCTAssertTrue(note.label.hasPrefix("Saved as a new version of this design."), note.label)
        let back = app.buttons["cadRevert-r1"]
        for _ in 0..<10 where !(back.exists && back.isHittable) { element(app, "cadStepList").swipeUp(); Thread.sleep(forTimeInterval: 0.6) }
        XCTAssertTrue(waitFor(back, timeout: 15), "the versions card offers going back to version 1")
        shot("e2-mock-3-versions-card")
        back.tap()
        shot("e2-mock-4-going-back", settle: 3)
        // Going back makes version 3 with version 1's steps: the build note says so and the list holds version 1's order again.
        let went = element(app, "cadBuildNote")
        for _ in 0..<10 where !(went.exists && went.label.hasPrefix("Went back")) { element(app, "cadStepList").swipeDown(); Thread.sleep(forTimeInterval: 0.6) }
        XCTAssertTrue(went.label.hasPrefix("Went back to that version"), went.label)
        XCTAssertLessThan(element(app, "cadStep-box").frame.minY, element(app, "cadStep-cylinder").frame.minY, "version 1's order: box first")
        shot("e2-mock-4-went-back-to-version-1")
    }
}
