import XCTest

/// The slice journey through the real screens, against the MockHub (whose answers are the real hub's JSON shapes,
/// `PrinterPilot/Hub/MockHubSlicer.swift`). Make -> Slice a model -> choose -> printer and presets -> settings -> slice ->
/// result -> queue, and the states a Mac can be in that the happy path never shows.
final class SliceFlowUITests: XCTestCase {
    let app = XCUIApplication()

    private func launch(_ extra: [String] = []) {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"] + extra
        app.launch()
        app.tabBars.buttons["Make"].tap()
    }

    private func element(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }

    /// This opens a Library model and takes the slicer from there, with no model-chooser step, because the model is chosen.
    private func openSlicerWithABenchy() {
        // Nothing that is a list is on the Make tab itself: `modelRow` opens the "open something that exists"
        // door and scrolls. Waiting for a row without that door is waiting for something nothing will draw.
        let row = app.modelRow("libraryItem-model-benchy")
        XCTAssertTrue(row.exists, "the models kept outside the PrinterPilot folder are behind the open door")
        var n = 0
        row.tap()
        let slice = element("adaptSliceItYourself")
        n = 0
        while !slice.isHittable && n < 8 { app.swipeUp(); n += 1 }
        XCTAssertTrue(slice.waitForExistence(timeout: 10), "the model offers Slice it yourself")
        slice.tap()
    }

    /// Clears a text field by deleting what it holds, then types. Reliable where select-all menus are not.
    private func replaceText(in field: XCUIElement, with text: String) {
        field.tap()
        // typeText needs the field to HAVE focus. The first tap occasionally lands before the keyboard is up (seen once in
        // ten runs: "Neither element nor any descendant has keyboard focus"): wait for it, and tap again if it is not.
        if !app.keyboards.firstMatch.waitForExistence(timeout: 3) { field.tap(); _ = app.keyboards.firstMatch.waitForExistence(timeout: 3) }
        let current = (field.value as? String) ?? ""
        if !current.isEmpty { field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: current.count + 2)) }
        field.typeText(text)
    }

    private func scrollTo(_ el: XCUIElement, maxSwipes: Int = 8) {
        var n = 0
        while !el.isHittable && n < maxSwipes { app.swipeUp(); n += 1 }
    }

    // MARK: The whole journey

    /// REVERT: remove the `.sheet(isPresented: $slicing)` from `MakeView` and the very first assertion fails: the row is
    /// there and opens nothing, which is the exact bug the Make tab shipped with once.
    func testFromTheMakeTabToAQueuedSliceWithAChangedSetting() {
        launch()
        openSlicerWithABenchy()

        // Setup: the model, a printer already chosen, the presets, and a Slice button that is on.
        XCTAssertTrue(element("sliceModelCard").waitForExistence(timeout: 15))
        element("slicePrinter-u1").tap()
        XCTAssertTrue(element("slicePreset-process").waitForExistence(timeout: 10), "the presets appear for the chosen printer")
        XCTAssertTrue(element("slicePreset-machine").exists && element("slicePreset-filament").exists)
        XCTAssertTrue(app.buttons["sliceButton"].isEnabled)

        // Every setting, searchable.
        scrollTo(element("sliceSettingsRow"))
        element("sliceSettingsRow").tap()
        XCTAssertTrue(element("slicerSettings").waitForExistence(timeout: 10))
        XCTAssertTrue(element("settingsSummary").waitForExistence(timeout: 10))
        XCTAssertTrue(element("settingsSummary").label.contains("settings from OrcaSlicer"))
        // The count of settings the presets hold that the hub's list has no definition for. REVERT: drop the
        // `undeclaredSentence` line from `summaryLine` and this fails.
        XCTAssertTrue(element("settingsSummary").label.contains("in your presets aren't in the hub's settings list"),
                      element("settingsSummary").label)
        let search = app.searchFields.firstMatch
        XCTAssertTrue(search.waitForExistence(timeout: 5))
        search.tap()
        search.typeText("infill density")
        let row = element("setting-sparse_infill_density")
        XCTAssertTrue(row.waitForExistence(timeout: 10), "searching finds a setting by its words")
        row.tap()

        // The detail: the description, the preset's value, the unit and the limit all come from the schema.
        XCTAssertTrue(element("settingTooltip").waitForExistence(timeout: 10))
        XCTAssertTrue(element("settingPresetValue").label.contains("15%"))
        XCTAssertTrue(element("settingRange").label.contains("Between 0 and 100%"))
        let field = element("settingField-0")
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        replaceText(in: field, with: "250")
        // A value outside Orca's own range is refused where it is typed, with the limit named.
        XCTAssertTrue(element("settingProblem").waitForExistence(timeout: 5), "a value over the schema's maximum is refused")
        XCTAssertTrue(element("settingProblem").label.contains("at most 100%"), element("settingProblem").label)
        replaceText(in: field, with: "25")
        XCTAssertTrue(element("settingReset").waitForExistence(timeout: 5), "a real change can be taken back")

        // Back out: the change is counted.
        var backs = 0
        while !element("sliceSettingsRow").exists && backs < 4 {
            app.navigationBars.buttons.element(boundBy: 0).tap()
            backs += 1
            _ = element("sliceSettingsRow").waitForExistence(timeout: 2)
        }
        scrollTo(element("sliceSettingsRow"))
        if !element("sliceSettingsRow").exists { print("SCREEN AT FAILURE:\n" + app.debugDescription) }
        XCTAssertTrue(element("sliceSettingsRow").waitForExistence(timeout: 10), "back on the setup screen")
        XCTAssertTrue(element("sliceSettingsRow").label.contains("1 changed"), element("sliceSettingsRow").label)

        // Slice. Progress is honest, then the numbers.
        app.buttons["sliceButton"].tap()
        XCTAssertTrue(element("sliceProgress").waitForExistence(timeout: 10))
        XCTAssertTrue(element("sliceDone").waitForExistence(timeout: 40), "the slice finishes")
        XCTAssertTrue(element("sliceMetric-time").label.contains("3h 22m"), element("sliceMetric-time").label)
        // Below the fold, and SwiftUI does not put offscreen scroll content in the accessibility tree: scroll to it.
        scrollTo(element("slicePlan"))
        if !element("slicePlan").exists { print("SCREEN AT FAILURE:\n" + app.debugDescription) }
        XCTAssertTrue(element("slicePlan").waitForExistence(timeout: 10), "changed settings get the what-it-did card")
        XCTAssertTrue(element("slicePlanDeltas").label.contains("Print time +10m"), element("slicePlanDeltas").label)
        scrollTo(element("sliceLayersButton"))
        XCTAssertTrue(element("sliceLayersButton").exists, "the layers are one tap from the result")
        XCTAssertFalse(element("slicePreviewNote").exists, "the 'isn't available yet' sentence is gone now the preview is there")

        // Into the queue.
        scrollTo(element("sliceAddToQueue"))
        element("sliceAddToQueue").tap()
        XCTAssertTrue(element("sliceQueued").waitForExistence(timeout: 10))
    }

    // MARK: States

    /// REVERT: remove the `AskWhyCard` from `SettingDetailView` and the card never appears: the hub's "what does this setting
    /// do" answer exists and nothing on the phone can ask for it, which is exactly how this shipped dead the first time.
    func testASettingCanBeAskedAboutAndTheAnswerComesBackInTwoHalves() {
        launch()
        openSlicerWithABenchy()
        XCTAssertTrue(element("sliceModelCard").waitForExistence(timeout: 15))
        element("slicePrinter-u1").tap()
        XCTAssertTrue(element("slicePreset-process").waitForExistence(timeout: 10))
        scrollTo(element("sliceSettingsRow"))
        element("sliceSettingsRow").tap()
        XCTAssertTrue(element("slicerSettings").waitForExistence(timeout: 10))
        let search = app.searchFields.firstMatch
        XCTAssertTrue(search.waitForExistence(timeout: 5))
        search.tap()
        search.typeText("infill density")
        let row = element("setting-sparse_infill_density")
        XCTAssertTrue(row.waitForExistence(timeout: 10))
        row.tap()
        XCTAssertTrue(element("settingDetail").waitForExistence(timeout: 10))
        scrollTo(element("askWhyCard"))
        XCTAssertTrue(element("askWhyCard").waitForExistence(timeout: 5), "an Ask card is on the setting")
        let field = element("askWhyField")
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        replaceText(in: field, with: "What does this setting do?")
        let ask = app.buttons["askWhySubmit"]
        scrollTo(ask)
        ask.tap()
        let answer = element("askWhyAnswer")
        XCTAssertTrue(answer.waitForExistence(timeout: 10), "asking returns an answer")
        XCTAssertTrue(answer.label.contains("In general:") && answer.label.contains("On your setup:"), answer.label)
        let shot = XCTAttachment(screenshot: app.screenshot())
        shot.name = "setting-ask-answer"
        shot.lifetime = .keepAlways
        add(shot)
    }

    func testAMacWithoutTheSlicerSaysSoInsteadOfOfferingASliceButton() {
        launch(["--mockhub-no-slicer"])
        openSlicerWithABenchy()
        XCTAssertTrue(element("sliceBlocked").waitForExistence(timeout: 15))
        XCTAssertFalse(app.buttons["sliceButton"].exists, "no dead Slice button")
        XCTAssertTrue(app.staticTexts["Your Mac can't slice yet"].exists)
    }

    func testAMacThatHasNotGeneratedTheSettingsListSaysItInItsOwnWords() {
        launch(["--mockhub-slicer-no-schema"])
        openSlicerWithABenchy()
        XCTAssertTrue(element("sliceBlocked").waitForExistence(timeout: 15))
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'No Orca settings schema'")).firstMatch.exists)
    }

    func testAPrinterOrcaHasNoProfilesForIsExplainedAndSliceStaysOff() {
        launch(["--mockhub-slicer-no-profiles"])
        openSlicerWithABenchy()
        XCTAssertTrue(element("sliceNoProfiles").waitForExistence(timeout: 15))
        XCTAssertFalse(app.buttons["sliceButton"].isEnabled, "Slice is off")
        XCTAssertTrue(element("sliceDisabledReason").label.contains("no profiles"), "and says why, beside itself")
    }

    func testAnOrcaFailureIsShownInOrcasOwnWordsWithItsOutputBehindADisclosure() {
        launch(["--mockhub-slice-fails"])
        openSlicerWithABenchy()
        XCTAssertTrue(app.buttons["sliceButton"].waitForExistence(timeout: 15))
        app.buttons["sliceButton"].tap()
        XCTAssertTrue(element("sliceFailed").waitForExistence(timeout: 40))
        XCTAssertTrue(element("sliceFailedMessage").label.hasPrefix("Orca found a slicing-result conflict"))
        XCTAssertEqual(element("sliceFailedSaid").label.contains("gcode path conflicts found"), true)
        XCTAssertTrue(element("sliceFailedRaw").exists, "Orca's own output is one tap away")
        XCTAssertTrue(app.buttons["sliceAgainButton"].exists)
        XCTAssertFalse(element("sliceDone").exists)
    }

    func testAnOldHubThatCannotSayWhichSettingsApplyShowsThemViewOnly() {
        launch(["--mockhub-slicer-no-preset-values"])
        openSlicerWithABenchy()
        scrollTo(element("sliceSettingsRow"))
        XCTAssertTrue(element("sliceSettingsRow").waitForExistence(timeout: 15))
        element("sliceSettingsRow").tap()
        XCTAssertTrue(element("settingsHubTooOld").waitForExistence(timeout: 10), "the screen says why nothing is editable")
    }

    /// The bar: a setting the chosen preset never mentions can be changed. `seam_position` is silent in the mock's preset,
    /// as 365 of a real U1's changeable settings are, and Orca's own value is shown for it.
    func testASettingThePresetNeverMentionsIsShownWithOrcasValueAndCanBeChanged() {
        launch()
        openSlicerWithABenchy()
        scrollTo(element("sliceSettingsRow"))
        element("sliceSettingsRow").tap()
        let search = app.searchFields.firstMatch
        XCTAssertTrue(search.waitForExistence(timeout: 10))
        search.tap()
        search.typeText("seam")
        let row = element("setting-seam_position")
        XCTAssertTrue(row.waitForExistence(timeout: 10))
        XCTAssertFalse(row.label.contains("View only"), "a setting the hub can write is not offered as view-only: \(row.label)")
        row.tap()
        XCTAssertTrue(element("settingPresetValue").waitForExistence(timeout: 10))
        XCTAssertTrue(element("settingPresetValue").label.contains("Orca's own value"), element("settingPresetValue").label)
        XCTAssertTrue(element("settingChoice-0").exists, "a real control, with Orca's choices")
    }

    func testASettingOrcaDeclaresForTheCommandLineSaysItIsNotASliceSetting() {
        launch()
        openSlicerWithABenchy()
        scrollTo(element("sliceSettingsRow"))
        element("sliceSettingsRow").tap()
        let search = app.searchFields.firstMatch
        XCTAssertTrue(search.waitForExistence(timeout: 10))
        search.tap()
        search.typeText("arrange")
        let row = element("setting-arrange")
        XCTAssertTrue(row.waitForExistence(timeout: 10))
        XCTAssertTrue(row.label.contains("View only"))
        row.tap()
        XCTAssertTrue(element("settingViewOnlyWhy").waitForExistence(timeout: 10))
        // `arrange` is a plate TRANSFORM, so the screen must give the transform explanation and not the generic
        // "does not treat this as a print setting" fallback. The exact sentence is the product's to improve; which
        // KIND of reason it gives is the behaviour.
        let why = element("settingViewOnlyWhy").label
        XCTAssertTrue(why.contains("one object on the plate"), "arrange is a transform and should say so: \(why)")
        XCTAssertFalse(why.contains("does not treat this as a print setting"), "the generic fallback was used: \(why)")
        XCTAssertFalse(element("settingField-0").exists || element("settingToggle-0").exists, "no control that cannot work")
    }

    func testWhenOrcaCouldNotBeAskedTheScreenSaysSoAndOffersOnlyWhatThePresetSets() {
        launch(["--mockhub-slicer-defaults-fail"])
        openSlicerWithABenchy()
        scrollTo(element("sliceSettingsRow"))
        element("sliceSettingsRow").tap()
        XCTAssertTrue(element("settingsDefaultsFailed").waitForExistence(timeout: 10))
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'OrcaSlicer failed'")).firstMatch.exists,
                      "the hub's own words are on the screen")
    }

    func testARefusedRequestStaysOnSetupWithTheHubsWords() {
        launch(["--mockhub-slice-refuse"])
        openSlicerWithABenchy()
        XCTAssertTrue(app.buttons["sliceButton"].waitForExistence(timeout: 15))
        app.buttons["sliceButton"].tap()
        XCTAssertTrue(element("sliceProblem").waitForExistence(timeout: 10))
        XCTAssertTrue(element("sliceProblem").label.contains("Some requested changes were refused."))
        XCTAssertTrue(app.buttons["sliceButton"].exists, "still on setup, nothing lost")
    }

    /// The same journey from the file route: "Open a file" now offers to slice it.
    func testOpenAFileOffersToSliceIt() {
        launch()
        openMakeSource(app, "prepare").tap()
        let place = element("place-desktop")
        XCTAssertTrue(place.waitForExistence(timeout: 10))
        place.tap()
        element("file-benchy.3mf").tap()
        // A file outside the PrinterPilot folder asks where it should live before anything else; "leave it" moves nothing.
        answerLeaveItWhereItIs(app)
        XCTAssertTrue(element("sliceFileButton").waitForExistence(timeout: 10), "the chosen file can be sliced with its own settings")
        element("sliceFileButton").tap()
        XCTAssertTrue(element("sliceModelCard").waitForExistence(timeout: 15))
    }

    /// THE CALIBRATION RESULT CAN BE FOUND BY NAME (live tour). The result card carried its identifier on a bare container,
    /// which SwiftUI hands down to every element inside it, so "See the layers" answered to "calibrationResult" and could
    /// not be found as "calibrationLayers". Printer page -> Calibrate -> temperature tower -> Slice this test (the mock hub;
    /// nothing prints) -> the result's bands and its layers button, each by its own name. "Add to the queue" is not tapped.
    func testCalibrationResultKeepsItsOwnNames() {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
        app.tabBars.buttons["Printers"].tap()
        XCTAssertTrue(app.buttons["printerCard-sv08-max"].waitForExistence(timeout: 20))
        app.buttons["printerCard-sv08-max"].tap()
        let cal = element("printerCalibrate")
        scrollTo(cal, maxSwipes: 20)
        XCTAssertTrue(cal.isHittable, "the printer page offers Calibrate")
        cal.tap()
        let tower = element("calibrationTest-temperature_tower")
        XCTAssertTrue(tower.waitForExistence(timeout: 15))
        tower.tap()
        let slice = element("calibrationSlice")
        scrollTo(slice)
        XCTAssertTrue(slice.isHittable)
        slice.tap()
        XCTAssertTrue(element("calibrationResult").waitForExistence(timeout: 40), "the test slices")
        let layers = element("calibrationLayers")
        scrollTo(layers)
        XCTAssertTrue(layers.exists, "the result's layers button is found by its own name")
        XCTAssertTrue(element("calibrationBands").exists, "the bands are found by their own name")
        XCTAssertTrue(app.staticTexts["0 to 10 mm: 230 °C"].exists, "the first band reads as the hub gave it")
        layers.tap()
        XCTAssertTrue(element("layerViewer").waitForExistence(timeout: 20) || element("layersUnavailable").waitForExistence(timeout: 5),
                      "See the layers opens the preview")
    }
}
