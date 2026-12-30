import XCTest

/// The screen behind a print in Jobs, in the simulator against the demo hub. Set `PP_SHOTS_DIR` (as
/// `TEST_RUNNER_PP_SHOTS_DIR`) to also save PNGs.
///
/// The demo hub holds three finished prints on purpose: `sv08-0931` is fully recorded, `u1-0416` failed and had its bed
/// unreadable, and `a1-0210` has NO ledger record at all (how most of a real customer's history looks).
final class JobDetailUITests: XCTestCase {
    let app = XCUIApplication()

    override func setUpWithError() throws {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
        XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 15))
        app.tabBars.buttons["Jobs"].tap()
    }

    override func tearDownWithError() throws { app.terminate() }

    private func element(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }

    private func shot(_ name: String) throws {
        guard let d = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !d.isEmpty else { return }
        try FileManager.default.createDirectory(atPath: d, withIntermediateDirectories: true)
        Thread.sleep(forTimeInterval: 1.5)
        try XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(d)/\(name).png"))
    }

    private func openPrint(_ id: String) {
        let row = app.buttons["print-\(id)"]
        // Slow swipes on the list itself: a fast fling on the app overshot and the list sprang back before the check.
        let list = app.collectionViews.firstMatch
        for _ in 0..<20 where !row.isHittable { list.swipeUp(velocity: .slow) }
        XCTAssertTrue(row.exists, "the print is in History")
        // Tap the title area, not the buttons inside the row.
        row.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.2)).tap()
        XCTAssertTrue(element("jobDetail").waitForExistence(timeout: 10), "tapping a print opens its details")
    }

    private func scrollDetail(by n: Int) { for _ in 0..<n { app.swipeUp(velocity: .slow) } }

    func testAFullyRecordedPrintShowsEverythingTheHubHolds() throws {
        openPrint("sv08-0931")
        // The title is the file's name CLEANED for display (`PrintName.clean`, #109: underscores become spaces so a long
        // name wraps at a word). The raw file name is still shown, as the file, in "What it was".
        XCTAssertTrue(element("jobDetailTitle").label.contains("benchy petg"), element("jobDetailTitle").label)
        XCTAssertEqual(element("jobDetailOutcome").label, "Finished")
        XCTAssertTrue(element("jobPhoto").waitForExistence(timeout: 10), "the last picture is the finished plate")
        XCTAssertTrue(element("jobRewind").exists, "and the slider rewinds through the build")
        XCTAssertEqual(element("jobPhotoCaption").label, "The finished plate")
        XCTAssertTrue(element("jobModelCard").exists, "a Library model of the same name is shown")
        try shot("job-detail-1-top")
        scrollDetail(by: 2)
        XCTAssertTrue(element("jobFact-Nozzle").waitForExistence(timeout: 5))
        XCTAssertTrue(element("jobFact-Nozzle").label.contains("0.4 mm hardened steel"), element("jobFact-Nozzle").label)
        XCTAssertTrue(element("jobFact-Against the estimate").label.contains("longer than first estimated"))
        try shot("job-detail-2-middle")
        scrollDetail(by: 3)
        XCTAssertTrue(element("jobFilament").exists)
        XCTAssertTrue(element("jobBedSummary").waitForExistence(timeout: 10), "a captured bed is drawn with its numbers")
        try shot("job-detail-3-bottom")
    }

    func testAFailedPrintTellsWhatHappenedAndSaysWhenItsBedCouldNotBeRead() throws {
        openPrint("u1-0416")
        XCTAssertEqual(element("jobDetailOutcome").label, "Failed")
        scrollDetail(by: 3)
        XCTAssertTrue(element("jobEvent").waitForExistence(timeout: 5))
        try shot("job-detail-4-failed-story")
        scrollDetail(by: 3)
        XCTAssertTrue(element("jobBedWords").waitForExistence(timeout: 5))
        XCTAssertFalse(element("jobBedScene").exists, "a bed that was not read is never drawn, least of all flat")
        try shot("job-detail-5-failed-bed")
    }

    func testAPrintFromBeforeTheLedgerStillOpensAndShowsOnlyWhatIsKnown() throws {
        openPrint("a1-0210")
        XCTAssertEqual(element("jobDetailOutcome").label, "Finished")
        XCTAssertTrue(element("jobFact-Printer").exists)
        for absent in ["jobFact-Nozzle", "jobFilament", "jobBedWords", "jobBedScene", "jobFact-First estimate", "jobEvent",
                       "askWhyCard", "jobSeeLayers"] {
            XCTAssertFalse(element(absent).exists, "\(absent) was never recorded for this print")
        }
        XCTAssertFalse(element("jobSection-filaments").exists)
        XCTAssertFalse(element("jobSection-bed").exists)
        try shot("job-detail-6-before-the-ledger")
    }

    // MARK: Wired in: things that were built, served and never reachable

    private func scrollTo(_ el: XCUIElement, max: Int = 14) {
        var n = 0
        while !el.isHittable && n < max { app.swipeUp(velocity: .slow); n += 1 }
    }

    /// "Ask why this print failed": the ask-why layer could answer about a print and no screen ever sent it one.
    /// REVERT: remove the `AskWhyCard` from `JobDetailView` and the card is never found. Change `.print(attempt:)` to a
    /// different id and the mock hub answers "nothing recorded", so the answer assertions fail.
    func testAskWhyThisPrintFailedIsAnsweredFromWhatTheHubRecordedAboutThatPrint() throws {
        openPrint("u1-0416")
        let submit = element("askWhySubmit")
        scrollTo(submit)
        XCTAssertTrue(app.staticTexts["Ask why this print failed"].exists, "a failed print is asked about as a failure")
        try shot("job-detail-7-ask-why")
        // The way a customer asks: tap the suggestion, then Ask.
        element("askExample-Why did this print fail?").tap()
        XCTAssertTrue(submit.isEnabled)
        submit.tap()
        let answer = element("askWhyAnswer")
        XCTAssertTrue(answer.waitForExistence(timeout: 10), "the hub answered")
        XCTAssertTrue(answer.label.contains("layer 156"), answer.label)
        XCTAssertTrue(answer.label.contains("adhesion"), "it is the recorded failure, not general advice: \(answer.label)")
        XCTAssertFalse(element("askWhyFailed").exists)
        try shot("job-detail-8-ask-why-answered")
    }

    func testAPrintThatFinishedIsAskedAboutNotAskedWhyItFailed() throws {
        openPrint("sv08-0931")
        scrollTo(element("askWhySubmit"))
        XCTAssertTrue(app.staticTexts["Ask about this print"].exists)
        XCTAssertFalse(app.staticTexts["Ask why this print failed"].exists)
    }

    /// A U1 has four extruders. The hub records `ambiguous`; the screen said nothing about the nozzle at all.
    /// REVERT: remove the `nozzleStatus` branch from `JobDetailBuilder` and the row is not there.
    func testAMixedNozzlePrinterSaysSoInsteadOfShowingNoNozzleRow() throws {
        // The running print is no longer on the first screen: #74 put the How-was-it prompt above it, and "Printing now"
        // now sits below the Now divider, under the queue. The list is lazy, so the row does not exist until scrolled to.
        XCTAssertTrue(element("jobsNow").waitForExistence(timeout: 15), "Jobs has loaded")
        let running = element("queueRow-u1")
        scrollTo(running)
        XCTAssertTrue(running.waitForExistence(timeout: 10), "the U1's running print is in Jobs")
        running.tap()
        XCTAssertTrue(element("jobDetail").waitForExistence(timeout: 10))
        scrollTo(element("jobFact-Nozzle"))
        let nozzle = element("jobFact-Nozzle")
        XCTAssertTrue(nozzle.exists, "the nozzle row is there")
        XCTAssertTrue(nozzle.label.contains("The printer gave no single nozzle to name"), nozzle.label)
        try shot("job-detail-9-mixed-nozzles")
    }

    /// The layers of the G-code a finished print came from, with no slice done in this session.
    /// REVERT: drop `layers:` from the `ModelCard` call in `JobDetailView` and the button is never found.
    func testAFinishedPrintOpensTheLayersOfItsOwnGcode() throws {
        openPrint("u1-0416")
        let see = element("jobSeeLayers")
        scrollTo(see)
        XCTAssertTrue(see.exists, "the Library holds phone_stand.gcode, the file this print was made from")
        try shot("job-detail-10-see-layers")
        see.tap()
        XCTAssertTrue(element("layerViewer").waitForExistence(timeout: 20), "the preview opens on that file")
        XCTAssertTrue(element("layerSentence").waitForExistence(timeout: 20))
        XCTAssertTrue(element("layerSentence").label.contains("Layer"), element("layerSentence").label)
    }

    /// A model has no layers, so a print whose file matches a MODEL is not offered any.
    func testAPrintMadeFromAModelIsNotOfferedLayers() throws {
        openPrint("sv08-0931")
        XCTAssertTrue(element("jobModelCard").waitForExistence(timeout: 10), "its Library model is found")
        XCTAssertFalse(element("jobSeeLayers").exists, "but it is an STL, which has no layers")
    }

    /// The Library's owl_nightlight_arms_v3.gcode was re-sliced AFTER this print began, under the same name. Its layers are not
    /// what printed, so the print must not offer them. REVERT: make `canStandForThePrint` always true and the button appears.
    func testAPrintDoesNotOfferTheLayersOfAFileRe_slicedAfterItBegan() throws {
        let running = element("queueRow-sv08-max")
        // Below the fold of a lazy List the row is not in the accessibility tree: scroll to it, as a person would.
        for _ in 0..<6 where !running.exists { app.swipeUp() }
        XCTAssertTrue(running.waitForExistence(timeout: 10))
        running.tap()
        XCTAssertTrue(element("jobDetail").waitForExistence(timeout: 10))
        XCTAssertTrue(element("jobModelCard").waitForExistence(timeout: 10), "the newer file still matches by name, so its model card shows")
        XCTAssertFalse(element("jobSeeLayers").exists, "but its layers are not claimed as this print's")
    }

    /// He opened the finished plate, turned the phone, and the viewer stayed portrait with the landscape picture letterboxed in the
    /// middle (rotation lock off, confirmed from his recording). This is that exact path: tap the photo, turn the phone, and the screen
    /// must turn and the picture fill it; close, and the app is portrait again even though the phone is still on its side.
    ///
    /// MEASURED ON THE BUILD-58 CODE: red, "the viewer turned" never held. The log showed the scene start to turn to landscape, the
    /// job's header render (under the viewer) open its own viewer on the same turn, the open viewer's release take the count to zero,
    /// and the scene turn back to portrait: the user's "starts to rotate, then snaps back".
    /// MUTATION: drop `landscapeScreenShowing` from `RotateToExpand.shouldExpand` AND make `release()` settle at once -> red.
    func testTurningThePhoneWithTheFinishedPlateOpenTurnsTheViewerAndClosingPutsTheAppBackUpright() throws {
        XCUIDevice.shared.orientation = .portrait
        defer { XCUIDevice.shared.orientation = .portrait }
        openPrint("sv08-0931")
        let photo = element("jobPhoto")
        XCTAssertTrue(photo.waitForExistence(timeout: 10))
        // Let the sharp picture arrive: a tile with no picture yet does not open.
        let close = app.buttons["pictureViewerClose"]
        for _ in 0..<10 where !close.exists {
            photo.tap()
            _ = close.waitForExistence(timeout: 1.5)
        }
        XCTAssertTrue(close.exists, "tapping the finished plate opens it full screen")
        let window = app.windows.firstMatch
        XCTAssertGreaterThan(window.frame.height, window.frame.width, "the viewer opens upright")

        XCUIDevice.shared.orientation = .landscapeLeft
        let turned = NSPredicate { _, _ in window.frame.width > window.frame.height }
        expectation(for: turned, evaluatedWith: NSNull())
        waitForExpectations(timeout: 6)
        XCTAssertGreaterThan(window.frame.width, window.frame.height, "the viewer turned with the phone")
        // And it STAYS turned, showing the same picture: the build-58 failure was a turn that started and then snapped back,
        // with the page underneath opening its own viewer over this one.
        Thread.sleep(forTimeInterval: 2)
        XCTAssertGreaterThan(window.frame.width, window.frame.height, "still sideways two seconds later, not snapped back")
        XCTAssertEqual(app.buttons.matching(identifier: "pictureViewerClose").count, 1, "one viewer, not a second on top")
        XCTAssertTrue(app.staticTexts["The finished plate"].exists, "and it is still the finished plate he opened")
        let picture = element("pictureViewerImage")
        XCTAssertTrue(picture.exists)
        XCTAssertEqual(picture.frame.width, window.frame.width, accuracy: 2, "and the picture spans the sideways screen")
        try shot("rotation-1-viewer-landscape")

        XCTAssertTrue(close.isHittable, "Close is reachable sideways")
        close.tap()
        let upright = NSPredicate { _, _ in window.frame.height > window.frame.width }
        expectation(for: upright, evaluatedWith: NSNull())
        waitForExpectations(timeout: 6)
        XCTAssertTrue(element("jobDetail").exists, "back on the print's page")
        XCTAssertGreaterThan(window.frame.height, window.frame.width,
                             "closing the viewer puts the app back upright although the phone is still on its side")
        try shot("rotation-2-closed-portrait")
    }
}
