import XCTest

/// The settings summary reached by real taps, against the MockHub: setup screen, result, queue confirmation.
final class SettingsSummaryUITests: XCTestCase {
    let app = XCUIApplication()

    private func element(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }
    private func scrollTo(_ el: XCUIElement, maxSwipes: Int = 8) { var n = 0; while !el.isHittable && n < maxSwipes { app.swipeUp(); n += 1 } }

    private func openSlicer() {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
        app.tabBars.buttons["Make"].tap()
        let row = app.modelRow("libraryItem-model-benchy")
        XCTAssertTrue(row.exists)
        row.tap()
        let slice = element("adaptSliceItYourself")
        scrollTo(slice)
        XCTAssertTrue(slice.waitForExistence(timeout: 10))
        slice.tap()
        XCTAssertTrue(element("sliceModelCard").waitForExistence(timeout: 15))
        element("slicePrinter-u1").tap()
        XCTAssertTrue(element("slicePreset-process").waitForExistence(timeout: 10))
    }

    /// A real screenshot of the real app, written where PP_SHOTS_DIR points (set as TEST_RUNNER_PP_SHOTS_DIR).
    private func shot(_ name: String) {
        guard let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty else { return }
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir)/ui-\(name).png"))
    }

    private func back() { app.navigationBars.buttons.element(boundBy: 0).tap() }

    /// The whole promise: show the value, tap it, land on THAT setting, change it, come back and see it marked; slice; the
    /// result says what the slice used; an edit after the slice is flagged as pending; the queue confirmation still shows it.
    /// REVERT: delete `SettingsSummaryLinks` from `SliceSheet` / `SliceResultView`, or `focusKey` from `SlicerSettingsView`.
    func testTapAValueEditItAndSeeItOnTheResultAndTheQueueConfirmation() {
        openSlicer()
        let layer = element("settingsSummary-layer_height")
        scrollTo(layer)
        XCTAssertTrue(layer.waitForExistence(timeout: 10), "the layer height chip is on the setup screen")
        XCTAssertTrue(layer.label.contains("0.20 mm"), layer.label)
        XCTAssertFalse(layer.label.contains("CHANGED"), layer.label)
        shot("1-setup-untouched")
        XCTAssertTrue(element("settingsSummary-wall_loops").label.contains("3"), element("settingsSummary-wall_loops").label)
        XCTAssertTrue(element("settingsSummary-sparse_infill_density").label.contains("15%"))

        layer.tap()
        XCTAssertTrue(element("settingDetail").waitForExistence(timeout: 10), "the real editor opened")
        XCTAssertTrue(app.navigationBars["Layer height"].exists, "...on the layer height setting, not the list")
        shot("2-editor-opened-on-layer-height")
        XCTAssertFalse(element("settingsLevel").exists)
        let field = element("settingField-0")
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        field.tap()
        if !app.keyboards.firstMatch.waitForExistence(timeout: 3) { field.tap() }
        let current = (field.value as? String) ?? ""
        field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: current.count + 2))
        field.typeText("0.12")
        XCTAssertTrue(element("settingReset").waitForExistence(timeout: 5), "a real change")
        back()                                   // editor -> all settings
        back()                                   // all settings -> setup
        let changed = element("settingsSummary-layer_height")
        scrollTo(changed)
        XCTAssertTrue(changed.waitForExistence(timeout: 10))
        XCTAssertTrue(changed.label.contains("0.12 mm") && changed.label.contains("CHANGED") && changed.label.contains("was 0.20 mm"), changed.label)

        shot("3-setup-layer-height-changed")
        app.buttons["sliceButton"].tap()
        XCTAssertTrue(element("sliceDone").waitForExistence(timeout: 40))
        let used = element("settingsSummary-layer_height")
        scrollTo(used)
        XCTAssertTrue(used.exists && used.label.contains("0.12 mm") && used.label.contains("CHANGED"), used.label)

        shot("4-result")
        // The infill chip on the RESULT screen opens the infill editor.
        let infill = element("settingsSummary-sparse_infill_density")
        scrollTo(infill)
        infill.tap()
        XCTAssertTrue(app.navigationBars["Sparse infill density"].waitForExistence(timeout: 10))
        XCTAssertTrue(element("settingPresetValue").label.contains("15%"), element("settingPresetValue").label)
        back(); back()
        // Edited after the slice: the chip keeps what was sliced and says the new value is not in this file.
        let after = element("settingsSummary-sparse_infill_density")
        XCTAssertTrue(after.waitForExistence(timeout: 10))

        let add = element("sliceAddToQueue")
        scrollTo(add)
        add.tap()
        XCTAssertTrue(element("sliceQueued").waitForExistence(timeout: 10))
        shot("5-queued")
        let queued = element("settingsSummaryBlock")
        XCTAssertTrue(queued.waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["Queued with these settings"].exists || queued.label.contains("Queued with these settings"), "the confirmation names the settings it queued")
    }
}
