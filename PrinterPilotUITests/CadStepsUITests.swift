import XCTest

/// FROM THE DESIGNS SCREEN TO A BUILT PART, BY TAPPING, against the demo Mac: design by steps.
///
/// Adds a box, a flat shape stood up from a hand-drawn outline, and a cylinder that CUTS through both; reorders; builds; and sees
/// the model. Set `TEST_RUNNER_PP_SHOTS_DIR` and it also writes the screenshots; without it the walk still runs and asserts.
final class CadStepsUITests: XCTestCase {
    private let app = XCUIApplication()
    private var dir: String?

    override func setUpWithError() throws {
        continueAfterFailure = false
        dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"].flatMap { $0.isEmpty ? nil : $0 }
        if let dir { try FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true) }
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
        // THE ROUTE TO "DESIGNS" MOVED DOORS, not just behind one. `makeSource-cad` now opens the shape picker
        // directly (`MakeView.swift`: `case "cad": pickingShape = true`), because the user moved the list of
        // previous designs out from behind "start from a basic shape" — The Designs screen, which is where
        // `stepDesignButton` lives, is now the `makeDesigns` line under "Open something that exists".
        openDesignsLine(app).tap()
        XCTAssertTrue(app.navigationBars["Designs"].waitForExistence(timeout: 10))
        app.buttons["stepDesignButton"].tap()
        XCTAssertTrue(el("cadWorkbench").waitForExistence(timeout: 10), "the step screen did not open")
    }

    override func tearDownWithError() throws { app.terminate() }

    private func el(_ id: String) -> XCUIElement { app.descendants(matching: .any).matching(identifier: id).firstMatch }

    private func shot(_ name: String, settle: TimeInterval = 1.0) {
        guard let dir else { return }
        Thread.sleep(forTimeInterval: settle)
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
    }

    private func reveal(_ e: XCUIElement, maxSwipes: Int = 8) {
        var n = 0
        while !e.isHittable && n < maxSwipes { app.swipeUp(); n += 1 }
    }

    /// Type a number into a slider's value chip.
    private func setNumber(_ name: String, _ text: String) {
        let chip = app.buttons["value-\(name)"]
        XCTAssertTrue(chip.waitForExistence(timeout: 5), "no value chip for \(name)")
        reveal(chip)
        chip.tap()
        let field = app.textFields["field-\(name)"]
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        if let current = field.value as? String, !current.isEmpty {
            field.coordinate(withNormalizedOffset: CGVector(dx: 0.97, dy: 0.5)).tap()      // the end of the text, so every delete lands
            field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: current.count + 2) + text)
        } else { field.typeText(text) }
        app.buttons["Done"].firstMatch.tap()
    }

    private func addStep(_ op: String) {
        app.buttons["cadAddStep"].tap()
        XCTAssertTrue(el("cadAddStepSheet").waitForExistence(timeout: 5))
        let row = app.buttons["addOp-\(op)"]
        XCTAssertTrue(row.waitForExistence(timeout: 5), "the picker has no \(op)")
        row.tap()
        XCTAssertTrue(el("cadStepEditor").waitForExistence(timeout: 5), "adding \(op) did not open its editor")
    }

    private func back() { app.navigationBars.buttons.element(boundBy: 0).tap() }

    func testBuildABoxWithAHandDrawnTopAndACutThroughIt() {
        let name = el("cadDesignName")
        name.tap(); name.typeText("Desk tidy")
        app.buttons["Done"].firstMatch.tap()
        XCTAssertTrue(el("cadNoSteps").exists)
        XCTAssertFalse(app.buttons["cadBuild"].isEnabled, "no steps, nothing to build")

        // the picker offers every operation the hub has
        app.buttons["cadAddStep"].tap()
        XCTAssertTrue(el("cadAddStepSheet").waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["addOp-emboss_image"].waitForExistence(timeout: 5))
        let ops = ["box", "cylinder", "prism", "tray", "pot", "divider", "fillet", "chamfer", "emboss_text", "shape", "emboss_image",
                   "repeat_row", "repeat_circle", "mirror", "hollow"]
        for op in ops { XCTAssertTrue(app.buttons["addOp-\(op)"].exists, "\(op) is missing from the picker") }
        XCTAssertTrue(el("cadOpCount").label.contains("15"), el("cadOpCount").label)
        shot("1-add-step-picker")
        app.buttons["addOp-box"].tap()
        XCTAssertTrue(el("cadStepEditor").waitForExistence(timeout: 5))

        // 1. a box, 50 x 40 x 20
        setNumber("size-0", "50"); setNumber("size-1", "40"); setNumber("size-2", "20")
        shot("2-box-editor")
        back()

        // 2. a flat shape stood up, drawn by hand, sitting on the box
        addStep("prism")
        app.buttons["cadDrawOutline"].tap()
        let canvas = el("sketchCanvas")
        XCTAssertTrue(canvas.waitForExistence(timeout: 5))
        app.buttons["sketchTool-Clear all"].tap()
        for (x, y) in [(0.30, 0.68), (0.70, 0.68), (0.74, 0.42), (0.50, 0.24), (0.26, 0.42)] {
            canvas.coordinate(withNormalizedOffset: CGVector(dx: x, dy: y)).tap()
        }
        XCTAssertTrue(el("sketchSize").waitForExistence(timeout: 5), "the hand-drawn outline did not become a buildable shape")
        shot("3-hand-drawn-outline")
        app.buttons["sketchDone"].tap()
        XCTAssertTrue(el("cadProfileSummary").waitForExistence(timeout: 5))
        XCTAssertTrue(el("cadProfileSummary").label.contains("5 points"), el("cadProfileSummary").label)
        setNumber("at-2", "20")
        shot("4-prism-editor")
        back()

        // 3. a cylinder that CUTS, through both
        addStep("cylinder")
        app.segmentedControls["cadMode"].buttons["Cut"].tap()
        setNumber("diameter", "10"); setNumber("height", "60")
        shot("5-cut-step")
        back()

        // the list: three steps, the cut marked
        XCTAssertTrue(el("cadStepCount").label.contains("3 of 60"), el("cadStepCount").label)
        XCTAssertTrue(el("cadStep-box").exists); XCTAssertTrue(el("cadStep-prism").exists); XCTAssertTrue(el("cadStep-cylinder").exists)
        XCTAssertTrue(el("cadCutBadge-cylinder").exists, "the cut is marked in the list")
        XCTAssertFalse(el("cadCutBadge-box").exists)
        shot("6-step-list")

        // build and see it
        XCTAssertTrue(app.buttons["cadBuild"].isEnabled)
        app.buttons["cadBuild"].tap()
        XCTAssertTrue(el("cadBuiltSize").waitForExistence(timeout: 30), "the build did not finish")
        XCTAssertTrue(el("cadModelSize").waitForExistence(timeout: 30), "the model was not drawn")
        shot("7-built", settle: 2.0)
        // an edit of one number is a new VERSION, and the list says it is up to date
        el("cadStep-cylinder").tap()
        setNumber("diameter", "14")
        back()
        let again = app.buttons["cadBuild"]
        XCTAssertTrue(again.isEnabled, "a changed number can be built again")
        XCTAssertEqual(again.label, "Build again")

        let time = app.buttons["cadPrintTime"]
        reveal(time)
        XCTAssertTrue(time.exists); XCTAssertTrue(el("cadSlice").exists); XCTAssertTrue(el("cadSaveFile").exists)
        time.tap()
        XCTAssertTrue(el("cadPrintTimeResult").waitForExistence(timeout: 20), "the slicer's print time never arrived")
        XCTAssertEqual(el("cadPrintTimeResult").label, "The slicer says it will take 1 h 12 min.")
        shot("7b-result-actions")

    }

    func testTheHubsRefusalIsShownAsItCameAndTheStepsStay() {
        let name = el("cadDesignName")
        name.tap(); name.typeText("Bad"); app.buttons["Done"].firstMatch.tap()
        addStep("cylinder")
        app.segmentedControls["cadMode"].buttons["Cut"].tap()
        back()
        app.buttons["cadBuild"].tap()
        let problem = el("cadBuildProblem")
        XCTAssertTrue(problem.waitForExistence(timeout: 20))
        XCTAssertTrue(problem.label.hasPrefix("The first step has to make something solid"), problem.label)
        XCTAssertTrue(el("cadStep-cylinder").exists, "the step is still there to fix")
        shot("8-refusal")
    }

    func testReorderAndDelete() {
        let name = el("cadDesignName")
        name.tap(); name.typeText("Order"); app.buttons["Done"].firstMatch.tap()
        addStep("box"); back()
        addStep("tray"); back()
        el("cadStep-tray").press(forDuration: 1.0)
        XCTAssertTrue(app.buttons["Move up"].waitForExistence(timeout: 5))
        app.buttons["Move up"].tap()
        let first = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'cadStep-'")).element(boundBy: 0)
        XCTAssertEqual(first.identifier, "cadStep-tray", "Move up put the tray first")
        el("cadStep-tray").press(forDuration: 1.0)
        app.buttons["Delete"].tap()
        // WAIT FOR IT TO GO. The row leaves with an animation, so asking at once whether it still exists is a race that
        // a loaded machine loses: it failed in a full run and passed alone.
        let gone = NSPredicate(format: "exists == false")
        expectation(for: gone, evaluatedWith: el("cadStep-tray"))
        waitForExpectations(timeout: 15)
        XCTAssertTrue(el("cadStep-box").exists)
    }

    /// A half-made list is not thrown away by one stray tap on Close.
    func testClosingWithStepsNotYetBuiltAsksFirst() {
        addStep("box"); back()
        app.buttons["cadWorkbenchClose"].tap()
        let discard = app.buttons["Throw them away"]
        XCTAssertTrue(discard.waitForExistence(timeout: 5), "closing with unbuilt steps must ask first")
        // on this iOS the question is a popover, and tapping away from it is "keep working"
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.97)).tap()
        XCTAssertTrue(el("cadStep-box").waitForExistence(timeout: 5), "keeping on keeps the steps")
        XCTAssertFalse(discard.exists)
        app.buttons["cadWorkbenchClose"].tap()
        XCTAssertTrue(discard.waitForExistence(timeout: 5))
        discard.tap()
        XCTAssertTrue(app.navigationBars["Designs"].waitForExistence(timeout: 10), "throwing them away closes the screen")
    }
}
