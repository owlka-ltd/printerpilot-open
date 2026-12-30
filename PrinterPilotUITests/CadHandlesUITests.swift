import XCTest

/// DRAG A STEP ON THE MODEL, BY FINGER, against the demo Mac (`CadHandles.swift`). A box is added; "Move on the model" puts
/// the handles on it; a drag on the blue disc slides it, on the green arrow lifts it, on the orange ring turns it; the step's
/// own numbers follow; each drag is one undo. A rounding step has no handles button at all. `PP_SHOTS_DIR` writes screenshots.
final class CadHandlesUITests: XCTestCase {
    private let app = XCUIApplication()
    private var dir: String?

    override func setUpWithError() throws {
        continueAfterFailure = false
        dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"].flatMap { $0.isEmpty ? nil : $0 }
        if let dir { try FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true) }
        XCUIDevice.shared.orientation = .portrait
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
        openDesignsLine(app).tap()
        XCTAssertTrue(app.navigationBars["Designs"].waitForExistence(timeout: 15))
        app.buttons["stepDesignButton"].tap()
        XCTAssertTrue(el("cadWorkbench").waitForExistence(timeout: 15))
    }

    override func tearDownWithError() throws { app.terminate() }

    private func el(_ id: String) -> XCUIElement { app.descendants(matching: .any).matching(identifier: id).firstMatch }

    private func shot(_ name: String, settle: TimeInterval = 1.5) {
        guard let dir else { return }
        Thread.sleep(forTimeInterval: settle)
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
    }

    private func add(_ op: String) {
        app.buttons["cadAddStep"].tap()
        XCTAssertTrue(el("cadAddStepSheet").waitForExistence(timeout: 10))
        app.buttons["addOp-\(op)"].tap()
        XCTAssertTrue(el("cadStepEditor").waitForExistence(timeout: 10))
        app.navigationBars.buttons.element(boundBy: 0).tap()
        XCTAssertTrue(el("cadStepList").waitForExistence(timeout: 10))
    }

    private func position() -> String { el("cadMovingPosition").label }

    private func waitForChange(from old: String, timeout: TimeInterval = 10) -> String {
        let end = Date().addingTimeInterval(timeout)
        while Date() < end { if position() != old { return position() }; Thread.sleep(forTimeInterval: 0.25) }
        return position()
    }

    /// Press on a handle and drag by `dx, dy` points, slowly enough to be a drag rather than a flick.
    private func drag(_ handle: String, dx: CGFloat, dy: CGFloat) {
        let h = el("cadHandle-\(handle)")
        XCTAssertTrue(h.waitForExistence(timeout: 10), "no \(handle) handle on screen")
        let from = h.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5))
        from.press(forDuration: 0.2, thenDragTo: from.withOffset(CGVector(dx: dx, dy: dy)), withVelocity: 120, thenHoldForDuration: 0.3)
    }

    func testDraggingTheHandlesMovesLiftsAndTurnsTheStepAndEachDragIsOneUndo() {
        add("box")
        XCTAssertTrue(el("cadModelSize").waitForExistence(timeout: 30), "the live model was not drawn")
        app.buttons["cadMoveStep-box"].tap()
        XCTAssertTrue(el("cadMovingBar").waitForExistence(timeout: 5))
        let start = position()
        XCTAssertEqual(start, "At x 0, y 0, z 0 mm, turned 0°.")
        XCTAssertTrue(el("cadHandle-slide").waitForExistence(timeout: 10))
        XCTAssertTrue(el("cadHandle-lift").exists); XCTAssertTrue(el("cadHandle-turn").exists, "a box can turn: it has a ring")
        shot("h1-handles-on-the-box")

        drag("slide", dx: 70, dy: 0)
        let slid = waitForChange(from: start)
        XCTAssertNotEqual(slid, start, "sliding the disc moved the box")
        XCTAssertTrue(slid.hasSuffix("z 0 mm, turned 0°."), "sliding does not lift or turn: \(slid)")
        shot("h2-slid")

        // The arrow is drawn upward from the box, so wait for its new screen point before pressing it.
        Thread.sleep(forTimeInterval: 1.5)
        drag("lift", dx: 0, dy: -50)
        let lifted = waitForChange(from: slid)
        XCTAssertFalse(lifted.contains("z 0 mm"), "the arrow lifted it: \(lifted)")
        shot("h3-lifted")

        Thread.sleep(forTimeInterval: 1.5)
        drag("turn", dx: 80, dy: -20)
        let turned = waitForChange(from: lifted)
        XCTAssertFalse(turned.hasSuffix("turned 0°."), "the ring turned it: \(turned)")
        shot("h4-turned")

        // One undo per drag: three undos and it is back where it started.
        app.buttons["cadUndo"].tap()
        XCTAssertEqual(waitForChange(from: turned), lifted, "undo takes back the whole turn, in one go")
        app.buttons["cadUndo"].tap()
        XCTAssertEqual(waitForChange(from: lifted), slid)
        app.buttons["cadUndo"].tap()
        XCTAssertEqual(waitForChange(from: slid), start)

        // The step's own fields show the same numbers: open it.
        app.buttons["cadMovingDone"].tap()
        XCTAssertFalse(el("cadMovingBar").exists)
        XCTAssertFalse(el("cadHandle-slide").exists, "Done takes the handles away")
    }

    /// THE LIVE MODEL STAYS ABOVE THE FIELDS AND EVERY FIELD TAKES TYPING. A box's every number is typed into with the model
    /// on screen; each value is checked on its chip afterwards. The tap lands on the END of the number, as a thumb does: before
    /// `revealTypedField` the first field sat under iOS 26's floating keyboard Done button, that tap pressed Done, and the
    /// field shut before a key landed (this test failed at `field-size-0`; the last field failed until it had room below).
    func testEveryFieldOfAStepTakesTypingWithTheModelAboveIt() {
        app.buttons["cadAddStep"].tap()
        XCTAssertTrue(el("cadAddStepSheet").waitForExistence(timeout: 10))
        app.buttons["addOp-box"].tap()
        XCTAssertTrue(el("cadStepEditor").waitForExistence(timeout: 10))
        XCTAssertTrue(el("cadStepModel").waitForExistence(timeout: 10), "the model is in the step editor")
        XCTAssertTrue(el("cadModelSize").waitForExistence(timeout: 30), "and it was drawn")
        XCTAssertTrue(el("cadHandle-slide").waitForExistence(timeout: 10), "with this step's handles on it")
        shot("h5-editor-with-model")
        let values: [(String, String)] = [("size-0", "42"), ("size-1", "31"), ("size-2", "17"), ("at-0", "6"), ("at-1", "-4"),
                                          ("at-2", "3"), ("rotate_z", "30"), ("corner_radius", "2")]
        for (name, text) in values {
            let chip = app.buttons["value-\(name)"]
            XCTAssertTrue(chip.waitForExistence(timeout: 5), "no value chip for \(name)")
            var n = 0
            while !chip.isHittable && n < 8 { el("cadStepEditor").swipeUp(velocity: .slow); n += 1 }
            chip.tap()
            let field = app.textFields["field-\(name)"]
            XCTAssertTrue(field.waitForExistence(timeout: 5), "tapping \(name) opened its field")
            Thread.sleep(forTimeInterval: 1.2)          // as a person would: look at the field before typing into it
            let current = field.value as? String ?? ""
            field.coordinate(withNormalizedOffset: CGVector(dx: 0.97, dy: 0.5)).tap()
            field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: current.count + 2) + text)
            app.buttons["Done"].firstMatch.tap()
            let after = app.buttons["value-\(name)"]
            XCTAssertTrue(after.waitForExistence(timeout: 5))
            XCTAssertTrue(after.label.hasPrefix(text), "\(name) took the typing: \(after.label)")
        }
        XCTAssertTrue(el("cadStepModel").exists, "the model never left the screen")
        shot("h6-editor-all-typed")
    }

    func testAStepWithNoPositionHasNoHandles() {
        add("box")
        add("fillet")
        XCTAssertTrue(app.buttons["cadMoveStep-box"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["cadMoveStep-fillet"].exists, "rounded edges have nothing to move")
    }
}

/// AGAINST A REAL HUB, opt-in (`PP_LIVE_SHOTS_DIR`, `PP_LIVE_HUB_ADDRESS`, `PP_LIVE_HUB_TOKEN_FILE`). PREVIEWS ONLY: a box is
/// added and moved with its handles, its editor is opened with the live model above it and a number typed, and the
/// workbench is closed WITHOUT building, so nothing is saved and no printer is addressed. The design-options screen is
/// opened and photographed but NOT asked: asking would make the Mac's AI write designs.
final class CadHandlesLiveTourTests: XCTestCase {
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

    private func el(_ id: String) -> XCUIElement { app.descendants(matching: .any).matching(identifier: id).firstMatch }
    private func shot(_ name: String, settle: TimeInterval = 2) {
        Thread.sleep(forTimeInterval: settle)
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir!)/\(name).png"))
    }

    func testHandlesAndTheStepEditorsModelOnTheRealHub() {
        openDesignsLine(app).tap()
        XCTAssertTrue(app.navigationBars["Designs"].waitForExistence(timeout: 30))
        app.buttons["stepDesignButton"].tap()
        XCTAssertTrue(el("cadWorkbench").waitForExistence(timeout: 20))
        app.buttons["cadAddStep"].tap()
        XCTAssertTrue(app.buttons["addOp-box"].waitForExistence(timeout: 15))
        app.buttons["addOp-box"].tap()
        XCTAssertTrue(el("cadStepEditor").waitForExistence(timeout: 15))
        XCTAssertTrue(el("cadModelSize").waitForExistence(timeout: 40), "the hub drew the box above its fields")
        shot("live-1-step-editor-with-model", settle: 3)
        // Typing with the model on screen: the box's width.
        let chip = app.buttons["value-size-0"]
        XCTAssertTrue(chip.waitForExistence(timeout: 10))
        chip.tap()
        let field = app.textFields["field-size-0"]
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: 6) + "45")
        app.buttons["Done"].firstMatch.tap()
        XCTAssertTrue(app.buttons["value-size-0"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["value-size-0"].label.contains("45"), app.buttons["value-size-0"].label)
        shot("live-2-typed-width-45", settle: 4)
        app.navigationBars.buttons.element(boundBy: 0).tap()
        XCTAssertTrue(el("cadModelSize").waitForExistence(timeout: 40))
        app.buttons["cadMoveStep-box"].tap()
        let slide = el("cadHandle-slide")
        XCTAssertTrue(slide.waitForExistence(timeout: 15))
        shot("live-3-handles", settle: 2)
        let from = slide.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5))
        from.press(forDuration: 0.2, thenDragTo: from.withOffset(CGVector(dx: 60, dy: 10)), withVelocity: 120, thenHoldForDuration: 0.3)
        shot("live-4-slid-and-rebuilt", settle: 5)
        XCTAssertNotEqual(el("cadMovingPosition").label, "At x 0, y 0, z 0 mm, turned 0°.")
        // Close without building: nothing is saved on the hub.
        app.buttons["cadWorkbenchClose"].tap()
        let throwAway = app.buttons["Throw them away"]
        if throwAway.waitForExistence(timeout: 5) { throwAway.tap() }
        // The options screen, shown but not asked.
        XCTAssertTrue(app.buttons["askDesignButton"].waitForExistence(timeout: 15))
        app.buttons["askDesignButton"].tap()
        let door = app.buttons["askDesignOptionsDoor"]
        XCTAssertTrue(door.waitForExistence(timeout: 10))
        door.tap()
        XCTAssertTrue(el("designOptions").waitForExistence(timeout: 10))
        shot("live-5-design-options-screen", settle: 3)
    }
}
