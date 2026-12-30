import XCTest

/// The adapt flow end to end against the MockHub, whose answers are the real engine's shapes
/// (`PrinterPilot/Hub/MockHubAdapt.swift`). A model is shared in, added, offered, adapted, and shown as a plan card.
final class AdaptFlowUITests: XCTestCase {
    let app = XCUIApplication()

    private func launch(_ extra: [String]) {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"] + extra
        app.launch()
    }

    private func element(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }

    private func addSeededModel() {
        XCTAssertTrue(element("arrivalSheet").waitForExistence(timeout: 15), "the arrival sheet appears on launch")
        element("arrivalAddButton").tap()
        XCTAssertTrue(element("adaptOffer").waitForExistence(timeout: 10), "the offer follows the add")
    }

    private func scrollTo(_ el: XCUIElement, maxSwipes: Int = 6) {
        var n = 0
        while !el.isHittable && n < maxSwipes { app.swipeUp(); n += 1 }
    }

    /// Nothing that is a list is on the Make tab itself, so every route to a model goes through
    /// `XCUIApplication.modelRow` (`MakeNavigation.swift`), which opens the door and scrolls. These tests used
    /// to tap the tab and wait for a row, i.e. wait fifteen seconds for something nothing would draw.

    // MARK: The primary flow

    /// share a link -> add -> offer -> prepare (NOT sliced, with the render) -> Slice it -> numbers and the queue.
    /// REVERT: remove the AdaptFlowView from the arrival sheet and `adaptOffer` never appears.
    func testShareAddOfferPrepareSeeItThenSliceOnlyWhenAsked() {
        launch(["--seed-inbox-3mf"])
        addSeededModel()
        XCTAssertEqual(element("arrivalAddedLine").label, "Added to your Library.")
        // 1. the engine's own sentence, and one answer per printer.
        XCTAssertEqual(element("adaptSentence").label, "This was prepared for a Bambu Lab A1. You have a Snapmaker U1 and an SV08 Max.")
        XCTAssertTrue(element("adaptRow-u1").exists)
        XCTAssertTrue(element("adaptRow-sv08-max").exists)
        XCTAssertTrue(element("adaptButton-u1").exists)
        XCTAssertTrue(element("adaptLeaveButton").exists)
        // The Max cannot take four colours: its one plain sentence, no plain button, only the option the API takes.
        // The Max holds one colour. Opening is the first step on it too; the colour question comes after the tap.
        XCTAssertTrue(app.buttons["Open in Make for SV08 Max"].exists)
        XCTAssertFalse(element("adaptNote-sv08-max").exists, "no colour decision in front of the open")
        XCTAssertFalse(element("arrivalDoneButton").exists, "Leave it alone is the exit while the offer is up")

        // 2. one click, and progress that does not look stalled.
        element("adaptButton-u1").tap()
        XCTAssertTrue(element("adaptProgress").waitForExistence(timeout: 5), "progress shows straight away")
        XCTAssertTrue(element("adaptStep-0").exists, "the engine's own step names")

        // 3. the PREPARED sheet: the model, what changed and why, and NO numbers, because nothing has been sliced.
        XCTAssertTrue(element("adaptPlan").waitForExistence(timeout: 30))
        XCTAssertEqual(element("adaptPlanTitle").label, "Prepared for your Snapmaker U1")
        XCTAssertTrue(element("adaptNotSlicedYet").exists, "it says plainly that nothing has been sliced")
        XCTAssertFalse(element("adaptMetrics").exists, "no print time or filament for a file nobody has sliced")
        XCTAssertTrue(element("adaptRender").waitForExistence(timeout: 10), "the render is on the sheet")
        // The viewer's controls fit on a phone: the printer chip is one line (it used to break "Snapmaker U1" in two), and the
        // bed caption has its own pad rather than running through the plate.
        let chip = element("viewerPrinterMenu")
        XCTAssertTrue(chip.waitForExistence(timeout: 10))
        XCTAssertLessThan(chip.frame.height, 44, "a one-line chip, not a wrapped one: \(chip.frame)")
        XCTAssertTrue(element("viewerBedNote").waitForExistence(timeout: 5))
        XCTAssertTrue(element("adaptChangeCount").label.contains("I changed 6 things."))
        XCTAssertTrue(element("adaptWarnings").exists, "WORTH KNOWING survives")
        // The changes are BEHIND the disclosure.
        XCTAssertFalse(app.staticTexts["bbl_use_printhost"].exists, "no setting names in front")
        scrollTo(element("adaptAllChanges"))
        app.buttons["See all changes"].tap()
        XCTAssertTrue(app.staticTexts["bbl_use_printhost"].waitForExistence(timeout: 5), "and visible once opened")

        // 4. Slicing is his act. The dead "Print" button and its reason are gone.
        scrollTo(element("adaptSliceButton"))
        XCTAssertTrue(app.buttons["adaptSliceButton"].isEnabled)
        scrollTo(element("adaptAllSettingsButton"))
        XCTAssertTrue(app.buttons["adaptAllSettingsButton"].exists, "every slicer setting is one tap away")
        XCTAssertFalse(element("adaptPrintButton").exists)
        XCTAssertFalse(element("adaptPrintReason").exists)
        XCTAssertTrue(app.buttons["adaptAskButton"].exists)
        app.buttons["adaptSliceButton"].tap()
        XCTAssertTrue(element("adaptMetrics").waitForExistence(timeout: 30), "the numbers arrive only after he asked")
        XCTAssertTrue(element("adaptMetrics").label.contains("9 h 45 min"))
        XCTAssertEqual(element("adaptPlanTitle").label, "Ready for your Snapmaker U1")
        scrollTo(element("adaptQueueButton"))
        XCTAssertTrue(app.buttons["adaptQueueButton"].exists, "a sliced file can be queued")
    }

    /// THE COLOUR QUESTION. Fires only where the hub says there is a real decision (here: a four-colour file on a printer
    /// that cannot say what is loaded). It is a suggestion with a reason per colour, and nothing is prepared until he answers.
    /// REVERT: ignore `colourMapping` in `offerRows` and the question never appears: this goes straight to progress.
    func testTheColourQuestionIsASuggestionWithReasonsAndPreparesOnlyAfterTheAnswer() {
        launch(["--seed-inbox-3mf", "--mockhub-adapt-colours"])
        addSeededModel()
        element("adaptButton-u1").tap()
        XCTAssertTrue(element("adaptColourChoice").waitForExistence(timeout: 5))
        XCTAssertFalse(element("adaptProgress").exists, "asking prepares nothing")
        XCTAssertEqual(element("adaptMappingTitle").label, "Which colour goes on which spool?")
        XCTAssertTrue(element("adaptMappingBasis").label.contains("can't tell what is loaded"))
        XCTAssertTrue(element("adaptMappingRow-1").label.contains("Kept the file's order, so Tool 1. I don't know what is in it."))
        XCTAssertTrue(app.staticTexts["MY SUGGESTION (the file's own order)"].exists, "labelled as a suggestion, and as what it is")
        XCTAssertTrue(app.buttons["adaptSortByHandButton"].exists)
        element("adaptUseSuggestionButton").tap()
        XCTAssertTrue(element("adaptPlan").waitForExistence(timeout: 30))
        XCTAssertEqual(element("adaptPlanTitle").label, "Prepared for your Snapmaker U1")
    }

    /// And the other answer: he does it himself, starting from the suggestion.
    func testHeCanMapTheColoursHimself() {
        launch(["--seed-inbox-3mf", "--mockhub-adapt-colours"])
        addSeededModel()
        element("adaptButton-u1").tap()
        XCTAssertTrue(element("adaptColourChoice").waitForExistence(timeout: 5))
        element("adaptSortByHandButton").tap()
        XCTAssertTrue(element("adaptHandSorter").waitForExistence(timeout: 5))
        XCTAssertTrue(element("adaptHandMenu-1").exists)
        element("adaptHandOpenButton").tap()
        XCTAssertTrue(element("adaptPlan").waitForExistence(timeout: 30))
    }

    /// ALL SLICER SETTINGS, ON THE PREPARED FILE: the settings open seeded with what the engine chose (one filament per
    /// colour, the converter's overrides), pointed at the converted project.
    func testAllSlicerSettingsOpensOnThePreparedFile() {
        launch(["--seed-inbox-3mf"])
        addSeededModel()
        element("adaptButton-u1").tap()
        XCTAssertTrue(element("adaptPlan").waitForExistence(timeout: 30))
        scrollTo(element("adaptAllSettingsButton"))
        app.buttons["adaptAllSettingsButton"].tap()
        XCTAssertTrue(element("sliceFilamentList").waitForExistence(timeout: 15), "one filament per colour, set by the colour mapping")
        XCTAssertTrue(element("sliceButton").exists || element("sliceDisabledReason").exists)
    }

    /// A file with no colour decision is NOT asked: the plain U1 flow goes straight to preparing.
    func testNoColourQuestionWhenThereIsNoDecision() {
        launch(["--seed-inbox-3mf"])
        addSeededModel()
        element("adaptButton-u1").tap()
        XCTAssertTrue(element("adaptPlan").waitForExistence(timeout: 30), "it went straight to preparing")
        XCTAssertFalse(element("adaptColourChoice").exists, "and never asked")
    }

    /// REVERT: stop sending `option` and the Max refuses again, so the plan card never appears.
    func testTheOneColourOptionFromTheOfferGivesAPlanWithTheWarning() {
        launch(["--seed-inbox-3mf"])
        addSeededModel()
        scrollTo(element("adaptButton-sv08-max"))
        element("adaptButton-sv08-max").tap()
        XCTAssertTrue(element("adaptColourSentence").waitForExistence(timeout: 5))
        XCTAssertEqual(element("adaptColourSentence").label, "This uses 4 colours. Your SV08 Max prints one colour at a time.")
        element("adaptOneColourButton").tap()
        XCTAssertTrue(element("adaptPlan").waitForExistence(timeout: 30))
        XCTAssertEqual(element("adaptPlanTitle").label, "Prepared for your SV08 Max")
        XCTAssertTrue(app.staticTexts.containing(NSPredicate(format: "label CONTAINS 'Printing all 4 colours in one'")).firstMatch.waitForExistence(timeout: 5))
    }

    /// A refusal AFTER the click: the engine's sentence, the option, and the option works.
    /// REVERT: route refusals to the failure screen and `adaptRefusal` never appears.
    func testARefusalAfterTheClickOffersTheOptionAndTheOptionWorks() {
        launch(["--seed-inbox-3mf", "--mockhub-adapt-refuse"])
        addSeededModel()
        scrollTo(element("adaptButton-sv08-max"))
        element("adaptButton-sv08-max").tap()
        XCTAssertTrue(element("adaptRefusal").waitForExistence(timeout: 30))
        XCTAssertEqual(element("adaptRefusalSentence").label, "This uses 4 colours and your printer has one. I can print it in one colour instead.")
        XCTAssertFalse(element("adaptPlan").exists)
        element("adaptOption-one_colour").tap()
        XCTAssertTrue(element("adaptPlan").waitForExistence(timeout: 30))
        XCTAssertTrue(app.staticTexts.containing(NSPredicate(format: "label CONTAINS 'Printing all 4 colours in one'")).firstMatch.waitForExistence(timeout: 5))
    }

    /// REVERT: show the hub's `state` and the sentence assertion fails; hold keeps showing progress.
    func testAHeldJobKeepsShowingProgressAndNeverAPlan() {
        launch(["--seed-inbox-3mf", "--mockhub-adapt-hold"])
        addSeededModel()
        element("adaptButton-u1").tap()
        XCTAssertTrue(element("adaptProgress").waitForExistence(timeout: 5))
        XCTAssertTrue(element("adaptStep-8").waitForExistence(timeout: 10), "it reaches the slice step")
        sleep(5)
        XCTAssertTrue(element("adaptProgress").exists)
        XCTAssertFalse(element("adaptPlan").exists)
        XCTAssertTrue(element("adaptElapsed").exists)
    }

    func testAnSTLSaysThereIsNothingToReadAndStillOffersBothPrinters() {
        launch(["--seed-inbox-stl"])
        addSeededModel()
        XCTAssertTrue(element("adaptSentence").label.contains("cannot tell what this was prepared for"))
        XCTAssertTrue(element("adaptButton-u1").exists)
        XCTAssertTrue(element("adaptButton-sv08-max").exists)
    }

    func testLeaveItAloneClosesTheSheetAndLeavesTheModelInMake() {
        launch(["--seed-inbox-3mf"])
        addSeededModel()
        element("adaptLeaveButton").tap()
        XCTAssertFalse(element("arrivalSheet").waitForExistence(timeout: 3))
        app.openWhatYouAlreadyHave()
        let pill = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'justAddedPill-'")).firstMatch
        var swipes = 0
        while !pill.exists && swipes < 16 { app.swipeUp(); swipes += 1 }
        XCTAssertTrue(pill.exists, "a model just added is marked as such on the row the folder draws for it")
    }

    // MARK: From Make

    /// One printer cannot take it, the other still answers.
    /// REVERT: let a refusal hide the others and `adaptButton-sv08-max` disappears.
    func testMakeOffersTheModelAndAPrinterThatCannotDoesNotHideTheOther() {
        launch([])
        let row = app.modelRow("libraryItem-model-lighthouse")
        XCTAssertTrue(row.exists, "a model left outside the PrinterPilot folder is still reachable from Make")
        row.tap()
        XCTAssertTrue(element("adaptRow-u1").waitForExistence(timeout: 10))
        XCTAssertTrue(element("adaptNote-u1").label.contains("340 mm tall and your Snapmaker U1 tops out at 335 mm"))
        XCTAssertFalse(element("adaptButton-u1").exists)
        XCTAssertTrue(element("adaptButton-sv08-max").exists)
    }

    /// REVERT: let Make require adapt and the tab breaks on a hub without it.
    func testAHubWithoutAdaptLeavesMakeWorking() {
        launch(["--mockhub-no-adapt"])
        let row = app.modelRow("libraryItem-model-benchy")
        XCTAssertTrue(row.exists, "a model left outside the PrinterPilot folder is still reachable from Make")
        row.tap()
        XCTAssertTrue(element("adaptUnavailable").waitForExistence(timeout: 10))
        XCTAssertFalse(app.staticTexts.containing(NSPredicate(format: "label CONTAINS[c] 'coming soon'")).firstMatch.exists)
    }
}

/// Opt-in screenshots (set `TEST_RUNNER_PP_SHOTS_DIR`), light and dark: run once per appearance and name them with
/// `TEST_RUNNER_PP_SHOTS_SUFFIX`.
final class AdaptScreenshotTests: XCTestCase {
    private var dir = ""
    private var scheme = "light"

    override func setUpWithError() throws {
        guard let d = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !d.isEmpty else { throw XCTSkip("PP_SHOTS_DIR not set; screenshots are opt-in") }
        dir = d
        scheme = ProcessInfo.processInfo.environment["PP_SHOTS_SUFFIX"] ?? "light"
        try FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
    }

    private func shot(_ name: String) throws {
        Thread.sleep(forTimeInterval: 1.0)
        try XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir)/\(name)-\(scheme).png"))
    }

    private func launch(_ extra: [String]) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"] + extra
        app.launch()
        return app
    }

    private func el(_ app: XCUIApplication, _ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }

    private func addSeeded(_ app: XCUIApplication) {
        XCTAssertTrue(el(app, "arrivalSheet").waitForExistence(timeout: 15))
        el(app, "arrivalAddButton").tap()
        XCTAssertTrue(el(app, "adaptOffer").waitForExistence(timeout: 10))
    }

    func testOfferAndPlanCard() throws {
        let app = launch(["--seed-inbox-3mf"])
        addSeeded(app)
        try shot("adapt-offer")
        el(app, "adaptButton-u1").tap()
        XCTAssertTrue(el(app, "adaptProgress").waitForExistence(timeout: 5))
        XCTAssertTrue(el(app, "adaptPlan").waitForExistence(timeout: 30))
        try shot("adapt-plan")
        var n = 0
        while !el(app, "adaptSliceButton").isHittable && n < 6 { app.swipeUp(); n += 1 }
        try shot("adapt-plan-buttons")
        app.swipeDown(); app.swipeDown(); app.swipeDown()
        let open = app.buttons["See all changes"]
        n = 0
        while !open.isHittable && n < 6 { app.swipeUp(); n += 1 }
        open.tap()
        n = 0
        while !app.staticTexts["bbl_use_printhost"].isHittable && n < 4 { app.swipeUp(); n += 1 }
        try shot("adapt-plan-all-changes")
        app.terminate()
    }

    func testProgress() throws {
        let app = launch(["--seed-inbox-3mf", "--mockhub-adapt-hold"])
        addSeeded(app)
        el(app, "adaptButton-u1").tap()
        XCTAssertTrue(el(app, "adaptStep-8").waitForExistence(timeout: 15))
        try shot("adapt-progress")
        app.terminate()
    }

    func testRefusals() throws {
        // The offer, where one printer cannot take it and the other still answers.
        var app = launch([])
        let row = app.modelRow("libraryItem-model-lighthouse")
        XCTAssertTrue(row.exists)
        var n = 0
        while !row.isHittable && n < 6 { app.swipeUp(); n += 1 }
        row.tap()
        XCTAssertTrue(el(app, "adaptRow-u1").waitForExistence(timeout: 10))
        try shot("adapt-refusal-in-offer")
        app.terminate()
        // The refusal that arrives after the click, with the one option the API takes.
        app = launch(["--seed-inbox-3mf", "--mockhub-adapt-refuse"])
        addSeeded(app)
        el(app, "adaptButton-sv08-max").tap()
        XCTAssertTrue(el(app, "adaptRefusal").waitForExistence(timeout: 30))
        try shot("adapt-refusal")
        app.terminate()
    }
}
