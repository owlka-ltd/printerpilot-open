import XCTest

/// ASKING, BY TAPPING, against the demo Mac: from the Make tab to a built design the AI chose, what it chose, the way back,
/// and a refusal in the hub's own words. The demo Mac's answers are scripted (`MockHubAsk.swift`), so this proves the screens,
/// not the AI.
final class AskUITests: XCTestCase {
    private let app = XCUIApplication()

    override func setUpWithError() throws {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
        // The Make tab drills down through a door first; `openMakeSource` finds the one holding this row.
        openMakeSource(app, "ask").tap()
        XCTAssertTrue(el("askDesignField").waitForExistence(timeout: 10), "the ask sheet did not open")
    }

    override func tearDownWithError() throws { app.terminate() }

    private func el(_ id: String) -> XCUIElement { app.descendants(matching: .any).matching(identifier: id).firstMatch }

    /// The demo Mac has several printers, so the sheet asks which one the design is checked against and keeps Make it off
    /// until one is chosen. Picks the first.
    private func pickAPrinter() {
        let menu = el("askDesignPrinter")
        guard menu.waitForExistence(timeout: 5) else { return }      // one printer: already chosen
        menu.tap()
        let first = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH %@", "askDesignPrinter-")).firstMatch
        XCTAssertTrue(first.waitForExistence(timeout: 5), "the printer menu lists the printers")
        first.tap()
    }

    func testASentenceBuildsADesignAndShowsWhatTheAIChoseWithAWayBack() {
        let field = el("askDesignField")
        field.tap()
        field.typeText("a round coaster 90 mm")
        pickAPrinter()
        app.buttons["askDesignSubmit"].tap()
        XCTAssertTrue(el("askMadeByAI").waitForExistence(timeout: 20), "the built design must say the AI made it")
        XCTAssertTrue(el("askMadeMessage").exists)
        XCTAssertTrue(el("askChange-body.params.diameter").exists, "what it chose is shown, not hidden")
        XCTAssertTrue(el("designSummary").exists, "and the hub's checks come with it")
        XCTAssertTrue(app.buttons["askUndoDesign"].exists, "and there is a way back")
        XCTAssertEqual(app.buttons["askUndoDesign"].label, "Discard this design")
    }

    func testARequestTheHubCannotMeetSaysSoAndMakesNothing() {
        let field = el("askDesignField")
        field.tap()
        field.typeText("a working clock")
        pickAPrinter()
        app.buttons["askDesignSubmit"].tap()
        let refused = el("askDesignRefused")
        XCTAssertTrue(refused.waitForExistence(timeout: 20))
        let sentence = app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'Nothing was made.'")).firstMatch
        XCTAssertTrue(sentence.exists, "the hub's own sentence must be on screen")
        XCTAssertFalse(el("askMadeByAI").exists)
    }

    func testNoAIIsTheHubsOwnSentence() {
        let field = el("askDesignField")
        field.tap()
        field.typeText("offline coaster")
        pickAPrinter()
        app.buttons["askDesignSubmit"].tap()
        let failed = el("askDesignFailed")
        XCTAssertTrue(failed.waitForExistence(timeout: 20))
        let sentence = app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'No AI is set up on this hub'")).firstMatch
        XCTAssertTrue(sentence.exists, "the hub's own sentence must be on screen")
    }

    func testTheSubmitButtonIsOffUntilThereIsASentence() {
        XCTAssertFalse(app.buttons["askDesignSubmit"].isEnabled)
        let field = el("askDesignField")
        field.tap()
        field.typeText("a box")
        pickAPrinter()
        XCTAssertTrue(app.buttons["askDesignSubmit"].isEnabled)
    }
}

/// ASKING FOR A CHANGE ON A SLICE, by tapping, against the demo Mac: from the plan card to what changed, what it did to time
/// and filament, and an undo that takes it back.
final class AskSliceUITests: XCTestCase {
    private let app = XCUIApplication()

    override func setUpWithError() throws {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state", "--seed-inbox-3mf"]
        app.launch()
        XCTAssertTrue(el("arrivalSheet").waitForExistence(timeout: 15))
        el("arrivalAddButton").tap()
        XCTAssertTrue(el("adaptOffer").waitForExistence(timeout: 10))
        el("adaptButton-u1").tap()
        XCTAssertTrue(el("adaptPlan").waitForExistence(timeout: 30))
    }

    override func tearDownWithError() throws { app.terminate() }

    private func el(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }

    private func scrollTo(_ e: XCUIElement, maxSwipes: Int = 8) {
        var n = 0
        while !e.isHittable && n < maxSwipes { app.swipeUp(); n += 1 }
    }

    private func ask(_ words: String) {
        scrollTo(el("adaptAskButton"))
        XCTAssertTrue(app.buttons["adaptAskButton"].isEnabled, "asking is offered on the plan card")
        app.buttons["adaptAskButton"].tap()
        let field = el("askSliceField")
        XCTAssertTrue(field.waitForExistence(timeout: 10))
        field.tap()
        field.typeText(words)
        app.buttons["askSliceSubmit"].tap()
    }

    /// Slices the prepared file, as the customer does with "Slice it". Since #63 the plan card opens PREPARED (no time, no
    /// filament), so "what it did to time and filament" can only exist once there is a slice to compare against.
    private func sliceFirst() {
        scrollTo(el("adaptSliceButton"))
        app.buttons["adaptSliceButton"].tap()
        XCTAssertTrue(el("adaptMetrics").waitForExistence(timeout: 30), "the slice arrived, so there are numbers to compare against")
    }

    /// REVERT: stop `AdaptAskedCard` rendering `askDelta` (or stop re-slicing an already sliced file in `reslice`) and this fails.
    func testAskingShowsWhatChangedWhatItDidAndAnUndoThatTakesItBack() {
        sliceFirst()
        ask("make it stronger")
        XCTAssertTrue(el("adaptAsked").waitForExistence(timeout: 30), "what was asked and what changed is shown")
        XCTAssertTrue(el("askChange-wall_loops").exists)
        XCTAssertTrue(el("askDelta").exists, "and what it did to time and filament")
        XCTAssertTrue(el("askUndo-wall_loops").exists, "each change can be undone")
        app.buttons["askSliceDone"].tap()
        XCTAssertTrue(el("adaptAsked").waitForExistence(timeout: 5), "the plan card carries it after the sheet closes")
        scrollTo(el("askUndoAll"))
        app.buttons["askUndoAll"].tap()
        let gone = NSPredicate(format: "exists == false")
        expectation(for: gone, evaluatedWith: el("askChange-wall_loops"))
        waitForExpectations(timeout: 30)
    }

    /// On a file nobody has sliced, asking only re-prepares it: there is no time or filament to compare, and the screen must
    /// not invent a "what it did". The change and its undo are still shown. (Complements the sliced test above.)
    func testAskingOnAPreparedFileShowsTheChangeButInventsNoTimeOrFilament() {
        XCTAssertFalse(el("adaptMetrics").exists, "precondition: the plan is prepared, not sliced")
        ask("make it stronger")
        XCTAssertTrue(el("adaptAsked").waitForExistence(timeout: 30))
        XCTAssertTrue(el("askChange-wall_loops").exists)
        XCTAssertTrue(el("askUndo-wall_loops").exists)
        XCTAssertFalse(el("askDelta").exists, "nothing was sliced, so no figures are claimed")
        XCTAssertFalse(el("adaptMetrics").exists, "asking is not asking to slice")
    }

    func testNoAIIsTheHubsSentenceAndThePlanSurvives() {
        ask("offline please")
        let problem = el("askSliceProblem")
        XCTAssertTrue(problem.waitForExistence(timeout: 30))
        let sentence = app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'No AI is set up on this hub'")).firstMatch
        XCTAssertTrue(sentence.exists, "the hub's own sentence, not ours")
        app.buttons["askSliceDone"].tap()
        XCTAssertTrue(el("adaptPlan").exists, "the plan the customer was looking at is still there")
    }
}
