import XCTest

/// Smoke tests that drive the REAL tabs in the simulator against the built-in MockHub
/// (deterministic fixtures: SV08 Max printing, Snapmaker U1 paused, Creality K1 Max in error,
/// Prusa Core One idle, Bambu A1 offline).

/// Adding a printer now lives ONLY inside "Manage printers" (build 7). Every test that used to tap an add button
/// on the list screen goes through here, so the route is stated once.
///
/// THE IDENTIFIER IS `manageAddPrinter`, not `addPrinterButton`. It was renamed when the button moved inside
/// Manage printers (`PrintersView.swift:265`) and `addPrinterButton` no longer exists anywhere in the app, so
/// this helper was hunting for a button that could never appear. The button itself works: a customer can still
/// add a printer, which is why only the test was wrong.
func openAddAPrinter(_ app: XCUIApplication) {
    if !app.buttons["manageAddPrinter"].waitForExistence(timeout: 2) {
        XCTAssertTrue(app.buttons["managePrintersButton"].waitForExistence(timeout: 10),
                      "Printers should offer Manage printers in its body")
        app.buttons["managePrintersButton"].tap()
    }
    XCTAssertTrue(app.buttons["manageAddPrinter"].waitForExistence(timeout: 10),
                  "Manage printers should offer Add a printer")
    app.buttons["manageAddPrinter"].tap()
}

/// OPENING A FILE FROM OUTSIDE THE PRINTERPILOT FOLDER NOW ASKS A QUESTION FIRST, and that question is a
/// screen in the way of every test that chooses a file on the demo Mac.
///
/// `f3de80a` gave the hub a PrinterPilot folder and `MacFileBrowser.tapped` now routes through
/// `model.resolve`: a file already inside that folder opens straight away, and a file anywhere else returns
/// `.ask`, which presents "Where should it live?" with move / copy / leave and their consequences
/// (`MacFileBrowser.swift:423-429`, `MockHubFiles.swift:129-134`). The demo folder is
/// `/Users/alex/Documents/PrinterPilot`, so Desktop and Downloads both ask.
///
/// Stated once here, like `openAddAPrinter` and `openMakeSource`, because the step is navigation rather than
/// the thing any of these tests is about. "Leave it where it is" is the answer used throughout: it moves and
/// copies nothing, so the path the rest of the test asserts on is the path that was chosen.
func answerLeaveItWhereItIs(_ app: XCUIApplication,
                            file: StaticString = #filePath, line: UInt = #line) {
    let leave = app.descendants(matching: .any)["folderChoice-leave"].firstMatch
    XCTAssertTrue(leave.waitForExistence(timeout: 15),
                  "a file outside the PrinterPilot folder must ask where it should live", file: file, line: line)
    leave.tap()
    // THE CONFIRMATION STEP IS CONDITIONAL, so this must not insist on it. `choose` calls `onDone`
    // immediately when the hub returned no notes and only stops on a `Continue` button when it did
    // (`MacFileBrowser.swift:544`) -- a name clash is the case worth reading. "Leave it where it is" moves
    // nothing, so there is never a clash and never a note, and waiting for `folderQuestionContinue` here
    // waited for a button the app is right not to show.
    let carryOn = app.descendants(matching: .any)["folderQuestionContinue"].firstMatch
    if carryOn.waitForExistence(timeout: 3) { carryOn.tap() }
}

/// ONE PLACE THAT KNOWS WHERE MAKE KEEPS EACH WAY IN, because the route has moved twice and a dozen test files had the old
/// one written into them.
///
/// There are no "new / open" doors on Make's top. Describe it ("ask") and Shapes ("cad") are
/// tiles under "Bring your own"; the rest ("prepare", "online", "findboth") are rows behind the "From a file" tile. The tiles
/// are part-way down a long page and are drawn only as they come near the screen, so they are scrolled to, never just waited for.
func openMakeSource(_ app: XCUIApplication, _ sourceId: String,
                    file: StaticString = #filePath, line: UInt = #line) -> XCUIElement {
    let make = app.tabBars.buttons["Make"]
    XCTAssertTrue(make.waitForExistence(timeout: 10), "there is no Make tab", file: file, line: line)
    make.tap()
    let row = app.buttons["makeSource-\(sourceId)"]
    if row.waitForExistence(timeout: 2) { return row }       // already behind From a file
    let back = app.buttons["makeDoorBack"]
    if back.exists { back.tap() }
    let tiles = ["ask": "makeTile-Describe it", "cad": "makeTile-Shapes"]
    let tile = makeTile(app, tiles[sourceId] ?? "makeFromAFile")
    XCTAssertTrue(tile.exists, "Make has no way in to \(sourceId)", file: file, line: line)
    if tiles[sourceId] != nil { return tile }
    tile.tap()
    XCTAssertTrue(row.waitForExistence(timeout: 10), "From a file does not offer makeSource-\(sourceId)", file: file, line: line)
    return row
}

/// One of Make's "Bring your own" tiles, scrolled to where a finger can tap it (clear of the tab bar).
func makeTile(_ app: XCUIApplication, _ id: String) -> XCUIElement {
    let tile = app.buttons[id]
    let foot = app.windows.firstMatch.frame.maxY - 120
    _ = app.descendants(matching: .any)["makeSearch"].firstMatch.waitForExistence(timeout: 20)
    for _ in 0..<12 where !(tile.exists && tile.isHittable && tile.frame.midY < foot) { app.swipeUp(velocity: .slow) }
    return tile
}

/// The line under "Open something that exists" that reopens a design (`makeDesigns`). It is not a `makeSource-`
/// row any more -- a design made here is a file in the folder, and the user asked for it not to be a peer menu item --
/// so `openMakeSource` cannot find it. This opens the door and returns the line.
func openDesignsLine(_ app: XCUIApplication,
                     file: StaticString = #filePath, line: UInt = #line) -> XCUIElement {
    _ = openMakeSource(app, "prepare", file: file, line: line)       // any row behind the "open" door opens it
    let el = app.buttons["makeDesigns"]
    XCTAssertTrue(el.waitForExistence(timeout: 10), "the Reopen-a-design line is not behind the open door",
                  file: file, line: line)
    return el
}

final class PrinterPilotUITests: XCTestCase {
    let app = XCUIApplication()

    override func setUpWithError() throws {
        continueAfterFailure = false
        // --uitesting quiets the mock's live ticker; --mockhub forces the mock hub.
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
    }

    override func tearDownWithError() throws {
        app.terminate()
    }

    // MARK: Helpers

    private func tab(_ name: String) -> XCUIElement { app.tabBars.buttons[name] }

    private func scrollTo(_ element: XCUIElement, maxSwipes: Int = 8) {
        var n = 0
        while !element.isHittable && n < maxSwipes { app.swipeUp(); n += 1 }
    }

    private func element(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }

    /// The full-screen camera, opened from the printer's card (a running print) or from Needs you (a paused or failed one).
    /// There is no Cameras segment any more: the camera lives on the card.
    private func openCamera(_ printerId: String) {
        let card = app.buttons["cardCamera-\(printerId)"], strip = app.buttons["needsYouCamera-\(printerId)"]
        let deadline = Date().addingTimeInterval(10)
        while Date() < deadline && !card.exists && !strip.exists { usleep(200_000) }
        if card.exists { scrollTo(card); card.tap() } else { XCTAssertTrue(strip.exists, "no way to \(printerId)'s camera"); strip.tap() }
    }

    private func openFloorDetail(_ id: String) {
        let card = app.buttons["printerCard-\(id)"]
        XCTAssertTrue(card.waitForExistence(timeout: 10), "card \(id)")
        card.tap()
    }

    // MARK: Launch and tabs

    func testAppLaunchesWithoutCrash() {
        XCTAssertTrue(app.wait(for: .runningForeground, timeout: 5))
        XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 10), "the real tab bar is shown in the simulator")
    }

    func testThreeTabsInOrder() {
        XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 10))
        for name in ["Printers", "Make", "Jobs"] {
            XCTAssertTrue(tab(name).exists, "tab \(name)")
        }
        XCTAssertEqual(app.tabBars.firstMatch.buttons.count, 4)
        for gone in ["Queue", "History", "Explore", "Floor", "Cameras", "Workbench", "Claude", "Alerts", "Notifications"] {
            XCTAssertFalse(tab(gone).exists, "\(gone) is no longer a tab")
        }
    }

    func testPrintersShowsNeedsYouThenOnTrackThenReady() {
        XCTAssertTrue(app.buttons["printerCard-sv08-max"].waitForExistence(timeout: 10), "on track")
        XCTAssertTrue(app.staticTexts["needsYouHeader"].exists || app.otherElements["needsYouHeader"].exists)
        XCTAssertTrue(app.otherElements["needsYou-k1-max"].exists, "error printer needs you")
        XCTAssertTrue(app.otherElements["needsYou-u1"].exists, "paused printer needs you")
        XCTAssertTrue(app.buttons["needsYouResume-u1"].exists)
        XCTAssertTrue(app.buttons["needsYouCamera-k1-max"].exists)
        XCTAssertTrue(app.buttons["needsYouClear-k1-max"].exists)
        // A paused print ALSO gets the full card, right under Needs you and above On track.
        XCTAssertTrue(app.buttons["printerCard-u1"].exists, "a paused print gets the full card too")
        XCTAssertLessThan(app.buttons["printerCard-u1"].frame.minY, app.buttons["printerCard-sv08-max"].frame.minY,
                          "with the stopped prints, above On track")
        XCTAssertTrue(app.staticTexts["Printing"].firstMatch.exists)
        scrollTo(app.buttons["printerCard-a1"])
        XCTAssertTrue(app.buttons["printerCard-core-one"].exists, "idle printer is a Ready row")
        XCTAssertTrue(app.buttons["printerCard-a1"].exists, "offline printer is a slim bar")
        XCTAssertTrue(app.staticTexts["Offline"].firstMatch.exists)
    }

    /// The title sits on the top surface and is static: same place at rest and after a scroll. A large title would collapse
    /// and move on scroll, which is the regression this pins. It cannot see blur or layer order; that was judged from
    /// screenshots. THE TITLE IS OWLKA LTD'S SHARED TOP BAR (`AppTopBar`, id `topbar`), not a system navigation bar: the bar
    /// hides the system one and draws the title itself, so the old `navigationBars` query found nothing on a correct screen.
    /// MUTATION: put the bar inside the scroll content instead of `safeAreaInset(edge: .top)` -> it moves, red.
    func testPrintersTitleIsStaticWhileScrolling() {
        let bar = app.descendants(matching: .any)["topbar"].firstMatch
        XCTAssertTrue(bar.waitForExistence(timeout: 10), "the shared top bar is drawn")
        XCTAssertFalse(app.navigationBars.firstMatch.exists, "and the system navigation bar is not")
        let title = bar.staticTexts["Printers"].firstMatch
        XCTAssertTrue(title.waitForExistence(timeout: 10))
        XCTAssertTrue(title.isHittable, "title is visible without scrolling")
        let before = title.frame
        app.scrollViews.firstMatch.swipeUp()
        app.scrollViews.firstMatch.swipeUp()
        XCTAssertTrue(title.isHittable)
        XCTAssertEqual(title.frame, before, "title must not move or resize when the page scrolls")
    }

    func testPrintersScrolls() {
        XCTAssertTrue(app.scrollViews.firstMatch.waitForExistence(timeout: 10))
        app.scrollViews.firstMatch.swipeUp()
        XCTAssertTrue(app.exists)
    }

    /// THE BELL COUNTS THREE, NOT TWO, AND THE THIRD ONE IS NEW ON PURPOSE.
    ///
    /// The demo hub holds two alerts: the U1's nearly-empty spool and the K1 Max's runout. This used to
    /// expect 2 because that was all there was. `87a5c91` then gave an OFFLINE printer a row of its own --
    /// the hub deliberately stores none for a driver that reports `online: false` in a successful status, so
    /// the one category the user named by name had no record anywhere. The Bambu A1 is that printer
    /// (`MockHubFixtures.swift:165-175`), `AlertFeed.offlineItem` derives its row, and the badge is the
    /// unread count over the whole feed. So 2 + 1 = 3, and the 3 is the feature working.
    ///
    /// Clearing the K1 Max deletes that alert on the hub, leaving the U1 and the derived offline row: 2.
    func testBellCountsAlertsAndClearingFromTheStripUpdatesIt() {
        let bell = app.buttons["alertsButton"]
        XCTAssertTrue(bell.waitForExistence(timeout: 10))
        XCTAssertEqual(bell.label, "Alerts, 3")
        let clear = app.buttons["needsYouClear-k1-max"]
        XCTAssertTrue(clear.waitForExistence(timeout: 10))
        clear.tap()
        XCTAssertTrue(clear.waitForNonExistence(timeout: 10), "Clear goes once the hub has cleared the alert")
        XCTAssertEqual(app.buttons["alertsButton"].label, "Alerts, 2", "strip and bell read the same data")
        XCTAssertTrue(app.otherElements["needsYou-k1-max"].exists, "the printer is still in error, so it still needs you")
    }

    func testResumeFromTheStripMovesThePrinterBackOnTrack() {
        let resume = app.buttons["needsYouResume-u1"]
        XCTAssertTrue(resume.waitForExistence(timeout: 10))
        resume.tap()
        XCTAssertTrue(app.buttons["printerCard-u1"].waitForExistence(timeout: 10), "resumed printer is On track")
        XCTAssertFalse(app.buttons["needsYouResume-u1"].exists)
    }

    func testOpenCameraFromTheStrip() {
        let cam = app.buttons["needsYouCamera-k1-max"]
        XCTAssertTrue(cam.waitForExistence(timeout: 10))
        cam.tap()
        XCTAssertTrue(app.buttons["closeCamera"].waitForExistence(timeout: 10))
        app.buttons["closeCamera"].tap()
    }

    /// THE CAMERAS SEGMENT IS GONE and the camera is on each printing card.
    func testThereIsNoCamerasSegmentAndTheCameraIsOnTheCard() {
        XCTAssertTrue(app.buttons["printerCard-sv08-max"].waitForExistence(timeout: 10))
        XCTAssertFalse(app.segmentedControls["printersSegment"].exists, "no Status | Cameras control")
        XCTAssertFalse(app.buttons["Cameras"].exists)
        XCTAssertTrue(app.buttons["cardCamera-sv08-max"].waitForExistence(timeout: 10), "the camera is on the card")
        XCTAssertTrue(app.buttons["cardRender-sv08-max"].exists, "and the model render")
        // A paused print keeps its Needs you row and gets the full card too.
        XCTAssertTrue(app.buttons["needsYouCamera-u1"].exists || app.buttons["needsYouOpen-u1"].exists, "U1 still in Needs you")
        XCTAssertTrue(app.buttons["cardRender-u1"].waitForExistence(timeout: 10), "and has the full card")
    }

    /// WHAT THE MAKE TAB LISTS, which is the PrinterPilot FOLDER, behind the "open" door.
    ///
    /// It used to await `libraryItem-proj-owl` straight after tapping the tab. That has not been reachable
    /// without a door tap since the two-doors change, and `proj-owl` is a CAD design, which the folder listing
    /// does not draw at all now: a design is reached through the "Reopen a design" line on this same door,
    /// and its newest build is in the folder as a file.
    func testMakeListsTheFolderFromTheHub() {
        app.openWhatYouAlreadyHave()
        XCTAssertTrue(element("folderCount").waitForExistence(timeout: 10))
        XCTAssertFalse(app.staticTexts["Coming soon"].exists)
    }

    func testQueueShowsPrintOrderByFinishTimeAndFreePrinters() {
        tab("Jobs").tap()
        XCTAssertTrue(element("queueRow-u1").waitForExistence(timeout: 10))
        // A lazy List leaves rows below the fold out of the accessibility tree: scroll to it, as a person would.
        for _ in 0..<6 where !element("queueRow-sv08-max").exists { app.swipeUp() }
        XCTAssertTrue(element("queueRow-sv08-max").exists)
        // The queue now sits above these in a lazy List, so the free-printers card can be below the fold.
        scrollTo(element("queueFree"))
        XCTAssertTrue(element("queueFree").exists)
        XCTAssertFalse(app.staticTexts["Coming soon"].exists)
    }

    /// TWO THINGS MOVED UNDER THIS TEST, and neither is history being broken.
    ///
    /// 1. "Finished" is the LAST block of the one Jobs timeline (`JobsLogic.blocks`: ready, up next, the
    ///    now divider, printing now, free, finished) and the list is lazy, so a finished row is not in the
    ///    hierarchy at all until it is scrolled to. The sibling queue test already had to scroll to reach
    ///    `queueFree`, which sits ABOVE this one. This test never scrolled.
    /// 2. `sv08-0932` IS NOT A FINISHED PRINT. It is the demo's running SV08 job
    ///    (`MockHubFixtures.jobs`, `inProgress: true`) and `JobsLogic.finished` deliberately leaves a
    ///    still-running print out of this list when its live "Printing now" row is on screen, so that
    ///    every job appears exactly once. Asserting it here was asserting it twice. `sv08-0931` is the
    ///    SV08's genuinely finished print, so that is what history should carry.
    ///
    /// Newest first, so `u1-0416` is reached before `sv08-0931` on the way down; each is asserted as it
    /// comes into view, because a lazy row that has scrolled back off the top stops existing.
    func testHistoryListsRecordingsFromTheHub() {
        tab("Jobs").tap()
        let failedPrint = app.buttons["print-u1-0416"]
        scrollTo(failedPrint)
        XCTAssertTrue(failedPrint.waitForExistence(timeout: 10), "the U1's failed print is in history")
        let completed = app.buttons["print-sv08-0931"]
        scrollTo(completed)
        XCTAssertTrue(completed.exists, "the SV08's completed print is in history")
        XCTAssertFalse(app.buttons["print-sv08-0932"].exists,
                       "the SV08's RUNNING print belongs to Printing now, not to history")
    }

    // MARK: Controls through the hub

    func testPauseThenResumeGoThroughTheHub() {
        openFloorDetail("sv08-max")
        let pause = app.buttons["pauseButton"]
        XCTAssertTrue(pause.waitForExistence(timeout: 10))
        pause.tap()
        XCTAssertTrue(app.buttons["resumeButton"].waitForExistence(timeout: 10), "state moved to paused, so Resume appears")
        XCTAssertTrue(app.staticTexts["commandBanner"].exists || app.otherElements["commandBanner"].exists || app.staticTexts["Paused."].exists)
        app.buttons["resumeButton"].tap()
        XCTAssertTrue(app.buttons["pauseButton"].waitForExistence(timeout: 10))
    }

    // MARK: Cameras and playback

    func testCardCameraOpensPlaybackScrubber() {
        openCamera("u1")
        // ONE view: no Live/Playback switch, the scrubber and the jumps are simply there.
        let scrubber = app.otherElements["scrubber"]
        XCTAssertTrue(scrubber.waitForExistence(timeout: 10))
        XCTAssertFalse(app.segmentedControls.buttons["Playback"].exists)
        XCTAssertFalse(app.buttons["backToLive"].exists, "opens at now, so there is nothing to go back to")
        XCTAssertTrue(app.buttons["jumpFirstProblem"].exists)
        XCTAssertTrue(app.buttons["jumpToLayer"].exists)
        app.buttons["jumpFirstProblem"].tap()
        XCTAssertTrue(app.buttons["backToLive"].waitForExistence(timeout: 5), "in the past, the way out is obvious")
        scrubber.coordinate(withNormalizedOffset: CGVector(dx: 0.2, dy: 0.5)).tap()
        XCTAssertTrue(scrubber.exists)
        app.buttons["backToLive"].tap()
        // The badge is one combined element whose type and words depend on the camera (the U1's says "Every few seconds",
        // not "Live"), so it is found by its identifier alone.
        XCTAssertTrue(app.descendants(matching: .any).matching(identifier: "liveBadge").firstMatch.waitForExistence(timeout: 10))
        XCTAssertFalse(app.buttons["backToLive"].exists)
        app.buttons["closeCamera"].tap()
        XCTAssertTrue(app.buttons["printerCard-sv08-max"].waitForExistence(timeout: 5))
    }

    func testNoRecordingIsJustTheLivePictureAndAPlainLine() {
        openCamera("k1-max")
        XCTAssertTrue(app.otherElements["notRecording"].waitForExistence(timeout: 10) || app.staticTexts["Not recording yet"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.otherElements["scrubber"].exists, "no disabled scrubber")
    }

    func testADeadCameraSaysSoOnTheFullScreenCamera() {
        app.terminate()
        app.launchArguments = ["--uitesting", "--mockhub", "--mockhub-camera-down", "--reset-ui-state"]
        app.launch()
        openCamera("u1")
        XCTAssertTrue(app.staticTexts["The printer's camera service may be off."].waitForExistence(timeout: 10))
        XCTAssertFalse(app.staticTexts["Connecting"].exists)
        XCTAssertTrue(app.otherElements["scrubber"].exists, "the recording is still there to scrub")
    }

    // MARK: Pairing and unpairing

    func testAddBambuFullControlFlowEndToEnd() {
        openAddAPrinter(app)
        let found = app.buttons["found-192.0.2.41"]
        XCTAssertTrue(found.waitForExistence(timeout: 15), "discovery results appear")
        found.tap()
        XCTAssertTrue(app.buttons["bambuFull"].waitForExistence(timeout: 5), "Bambu gets its one plain-English choice screen")
        XCTAssertTrue(app.buttons["bambuWatch"].exists)
        app.buttons["bambuFull"].tap()
        let code = app.textFields["field-access_code"]
        XCTAssertTrue(code.waitForExistence(timeout: 5))
        code.tap()
        code.typeText("ABCD1234")
        app.buttons["pairButton"].tap()
        XCTAssertTrue(app.staticTexts["tierSummary"].waitForExistence(timeout: 15), "capability result shows the tier earned")
        app.buttons["capabilityContinue"].tap()
        XCTAssertTrue(app.textFields["nameField"].waitForExistence(timeout: 5))
        app.buttons["namingDone"].tap()
        XCTAssertTrue(app.buttons["pairingFinished"].waitForExistence(timeout: 10))
        app.buttons["pairingFinished"].tap()
        openAddAPrinter(app)
    }

    func testManualBrandAndModelRoute() {
        openAddAPrinter(app)
        let notListed = app.buttons["notListedButton"]
        scrollTo(notListed)
        XCTAssertTrue(notListed.waitForExistence(timeout: 15))
        notListed.tap()
        XCTAssertTrue(app.buttons["brand-sovol"].waitForExistence(timeout: 5))
        app.buttons["brand-sovol"].tap()
        XCTAssertTrue(app.buttons["model-sv08-max"].waitForExistence(timeout: 5))
        app.buttons["model-sv08-max"].tap()
        XCTAssertTrue(app.textFields["field-host"].waitForExistence(timeout: 5), "no host known, so the form asks for it")
    }

    func testRemovePrinterShowsWhatIsDeletedThenRemoves() {
        openFloorDetail("a1")
        let remove = app.buttons["removePrinterButton"]
        scrollTo(remove)
        XCTAssertTrue(remove.waitForExistence(timeout: 10))
        remove.tap()
        XCTAssertTrue(app.staticTexts["Will be deleted"].firstMatch.waitForExistence(timeout: 5)
                      || app.staticTexts["WILL BE DELETED"].firstMatch.exists)
        XCTAssertTrue(app.staticTexts["Pairing details"].exists)
        XCTAssertTrue(app.switches["keepHistoryToggle"].exists)
        let confirm = app.buttons["confirmRemoveButton"]
        XCTAssertTrue(confirm.waitForExistence(timeout: 5))
        confirm.tap()
        // Removing round-trips the hub, closes the sheet, then pops the page; 10 s was enough on an idle machine and
        // not on a loaded one, where this passed alone and failed in the full run.
        XCTAssertTrue(app.buttons["printerCard-sv08-max"].waitForExistence(timeout: 30))
        XCTAssertFalse(app.buttons["printerCard-a1"].exists, "A1 is gone from Printers")
    }

    // MARK: Parity features (old app functionality, rebuilt on the hub)

    private func scrollUntilVisible(_ element: XCUIElement, maxSwipes: Int = 16) {
        var n = 0
        while !element.exists && n < maxSwipes { app.swipeUp(); n += 1 }
    }

    func testDetailShowsStatusEtaChipsAndConnection() {
        openFloorDetail("sv08-max")
        let mcu = app.staticTexts["MCU"]
        scrollUntilVisible(mcu)
        XCTAssertTrue(mcu.waitForExistence(timeout: 10))
        XCTAssertTrue(app.staticTexts["Host"].exists)
        XCTAssertTrue(app.staticTexts["You can rely on this finish time."].exists, "ETA confidence, in words")
        XCTAssertTrue(app.staticTexts["Worked out by PrinterPilot from the print's progress so far."].exists, "why the ETA is what it is")
        XCTAssertTrue(app.staticTexts["Speed factor"].exists)
        XCTAssertTrue(app.staticTexts["Live velocity"].exists)
        XCTAssertTrue(app.staticTexts["Layer complexity"].exists)
        XCTAssertTrue(app.staticTexts["Connected via hub · Demo"].exists, "which route the app is using")
    }

    /// No internal token (pace, gcode, daemon, high, medium, low) may reach the screen as ETA wording.
    func testEtaWordingNeverShowsInternalTokens() {
        let tokens = NSPredicate(format: "label MATCHES[c] '^(pace|gcode|daemon|high|medium|low)$'")
        // List row: the on-track card carries the finish time, labelled "ETA".
        //
        // IT USED TO ASSERT A "Reliable" PILL AND THAT PILL IS DELIBERATELY GONE. `e5ccfda` changed
        // `PrinterRows.swift:39` from `if let word = …confidenceWord(c)` to `if c == .low, let word = …`, on the
        // user's instruction Early in a print every estimate is confident, so the chip was on every row every time and
        // said nothing; the time is labelled instead, and the chip survives only for a genuinely poor estimate. The
        // demo's sv08-max is high confidence, so the right answer on this row is NO chip.
        //
        // THE PROBE IS THE "ETA" LABEL, not the absence of a chip, so this still fails if the row stops
        // saying anything about the finish time. The plain-English vocabulary itself is still pinned, as a
        // unit test, by `ParityTests.swift:577-582`.
        XCTAssertTrue(app.buttons["printerCard-sv08-max"].waitForExistence(timeout: 10))
        let labelledEta = app.descendants(matching: .any).matching(NSPredicate(format: "label BEGINSWITH 'ETA '"))
        XCTAssertGreaterThan(labelledEta.count, 0, "list row labels the finish time")
        XCTAssertEqual(app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS 'Reliable'")).count, 0,
                       "a confident estimate carries no chip: the chip is a warning now, not a verdict")
        XCTAssertEqual(app.descendants(matching: .any).matching(tokens).count, 0, "no raw token on the Printers list")
        // Detail page. The statusSection identifier on the card overrides its children's own
        // identifiers (etaMethod, etaConfidence), so the sentences are found by their label.
        openFloorDetail("sv08-max")
        let method = app.staticTexts["Worked out by PrinterPilot from the print's progress so far."]
        scrollUntilVisible(method)
        XCTAssertTrue(method.waitForExistence(timeout: 10))
        XCTAssertTrue(app.staticTexts["You can rely on this finish time."].exists)
        XCTAssertEqual(app.descendants(matching: .any).matching(tokens).count, 0, "no raw token on the printer page")
        // A file name such as "x.gcode" is the user's own text, not ETA wording, so it is excluded.
        let leaked = NSPredicate(format: "label MATCHES[c] %@ AND NOT (label ENDSWITH[c] '.gcode')", ".*\\b(pace|gcode|daemon)\\b.*")
        XCTAssertTrue(leaked.evaluate(with: ["label": "Estimated from the daemon."]), "the pattern can match, so a zero count means something")
        XCTAssertEqual(app.staticTexts.matching(leaked).count, 0, "no method token inside any text")
    }

    func testAnalyticsChartsAppearForAPrintingPrinter() {
        openFloorDetail("sv08-max")
        let eta = app.staticTexts["ETA history"]
        scrollUntilVisible(eta)
        XCTAssertTrue(eta.waitForExistence(timeout: 15), "ETA history chart")
        XCTAssertTrue(app.staticTexts["Speed profile"].exists)
        XCTAssertTrue(app.staticTexts["Layer complexity"].exists)
        XCTAssertTrue(app.staticTexts["20m late"].exists || app.staticTexts.matching(NSPredicate(format: "label ENDSWITH 'late'")).count > 0, "drift badge")
    }

    func testConsoleQuickButtonRunsAndEmergencyCommandsAsk() {
        openFloorDetail("sv08-max")
        let open = app.buttons["openConsole"]
        scrollTo(open, maxSwipes: 14)
        open.tap()
        let m112 = app.buttons["quick-M112"]
        XCTAssertTrue(m112.waitForExistence(timeout: 10))
        m112.tap()
        XCTAssertTrue(app.staticTexts["approvalTitle"].waitForExistence(timeout: 10))
        XCTAssertTrue(app.staticTexts["Emergency stop"].exists)
        app.buttons["approvalCancel"].tap()
        app.buttons["quick-STATUS"].tap()
        XCTAssertTrue(app.staticTexts["approvalTitle"].waitForExistence(timeout: 10), "mid-print STATUS is off the allowlist")
        app.buttons["approvalApprove"].tap()
        XCTAssertTrue(app.staticTexts["// Klipper state: Ready"].waitForExistence(timeout: 10), "the printer's real reply is shown")
    }

    func testFilesListSearchAndStartConfirm() {
        openFloorDetail("sv08-max")
        let open = app.buttons["openFiles"]
        scrollTo(open, maxSwipes: 14)
        open.tap()
        XCTAssertTrue(app.buttons["file-benchy_petg.gcode"].waitForExistence(timeout: 10))
        app.buttons["file-benchy_petg.gcode"].tap()
        let print = app.buttons["printThisFile"]
        XCTAssertTrue(print.waitForExistence(timeout: 10))
        print.tap()
        XCTAssertTrue(app.alerts["Start print?"].waitForExistence(timeout: 5))
        app.alerts["Start print?"].buttons["Cancel"].tap()
    }

    func testSkipObjectsShowsTheBedMapAndSkipsThroughACard() {
        openFloorDetail("sv08-max")
        let open = app.buttons["openSkip"]
        scrollTo(open, maxSwipes: 14)
        open.tap()
        XCTAssertTrue(app.otherElements["bedMap"].waitForExistence(timeout: 10))
        app.buttons["object-arm_ID_0_copy_0"].tap()
        let skip = app.buttons["skipObjectsButton"]
        XCTAssertTrue(skip.waitForExistence(timeout: 5))
        skip.tap()
        app.alerts.buttons["Skip"].tap()
        // The confirmation alert IS his answer, so the hub's own card is answered for him and never shown a second time
        // (`runConfirmed`). This line used to expect that card and had been failing since.
        XCTAssertFalse(app.staticTexts["approvalTitle"].waitForExistence(timeout: 3))
    }

    /// 30 labelled, numbered copies (the hub's new `label`/`number`): the map shows, a pinch zooms it, a picked object
    /// names itself on the Skip button, and a skipped one cannot be picked. Also saves screenshots to /tmp/pp-skipmap-shots/.
    func testSkipMapWithThirtyObjectsZoomsAndNamesWhatItSkips() throws {
        app.terminate()
        app.launchArguments = ["--uitesting", "--mockhub", "--mockhub-objects=30", "--reset-ui-state"]
        app.launch()
        openFloorDetail("sv08-max")
        let open = app.buttons["openSkip"]
        scrollTo(open, maxSwipes: 14)
        open.tap()
        let map = app.otherElements["bedMap"]
        XCTAssertTrue(map.waitForExistence(timeout: 10))
        XCTAssertTrue(app.buttons["objectSearch"].exists || app.textFields["objectSearch"].exists, "30 objects offers a search")
        func shot(_ name: String) {
            let dir = URL(fileURLWithPath: "/tmp/pp-skipmap-shots", isDirectory: true)
            try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try? XCUIScreen.main.screenshot().pngRepresentation.write(to: dir.appendingPathComponent(name))
        }
        sleep(1)
        shot("01-thirty-default-zoom.png")
        // Dragon 8 is dragon_ID_6 (ids run down the columns, numbers along the rows).
        let row = app.buttons["object-dragon_ID_6_copy_0"]
        XCTAssertTrue(row.waitForExistence(timeout: 5))
        row.tap()
        XCTAssertTrue(app.buttons["Skip Dragon 8"].waitForExistence(timeout: 5), "the button names exactly what it will skip")
        sleep(1)
        shot("02-thirty-one-selected.png")
        map.pinch(withScale: 1.6, velocity: 1)
        sleep(1)
        shot("03-thirty-zoomed-in.png")
        XCTAssertTrue(app.buttons["mapZoomReset"].isEnabled, "pinching zoomed the map")
        // A skipped object (Dragon 6 = dragon_ID_25, skipped by the fixture) cannot be ticked.
        let search = app.textFields["objectSearch"]
        search.tap()
        search.typeText("Dragon 6")
        let skippedRow = app.descendants(matching: .any)["object-dragon_ID_25_copy_0"].firstMatch
        XCTAssertTrue(skippedRow.waitForExistence(timeout: 5))
        XCTAssertFalse(skippedRow.isEnabled)
        search.typeText("\n")   // put the keyboard away so it is not over the Skip button
        app.buttons["skipObjectsButton"].tap()
        let alert = app.alerts["Skip Dragon 8?"]
        XCTAssertTrue(alert.waitForExistence(timeout: 5))
        XCTAssertTrue(alert.staticTexts.containing(NSPredicate(format: "label CONTAINS 'cannot be undone for this print'")).count > 0)
        shot("04-confirm-names-the-object.png")
        alert.buttons["Cancel"].tap()
    }

    func testAlertsSheetAndNotificationSettings() {
        app.buttons["alertsButton"].tap()
        XCTAssertTrue(app.staticTexts["Alerts"].firstMatch.waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["clearAlerts"].exists)
        app.buttons["Close"].tap()
        app.buttons["settingsButton"].tap()
        let n = app.buttons["openNotifications"]
        XCTAssertTrue(n.waitForExistence(timeout: 5))
        n.tap()
        XCTAssertTrue(app.switches["notify-print_started"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.switches["notify-connection"].exists)
    }

    func testSettingsAboutShowsTheRoute() {
        app.buttons["settingsButton"].tap()
        // The route is on the connection screen, behind Advanced, and that row is below the fold.
        scrollTo(app.buttons["advancedConnectButton"])
        app.buttons["advancedConnectButton"].tap()
        let about = app.otherElements["aboutConnection"].exists ? app.otherElements["aboutConnection"] : app.staticTexts["Demo hub (built in)"]
        scrollTo(about)
        XCTAssertTrue(app.staticTexts["Demo hub (built in)"].waitForExistence(timeout: 5))
    }

    // MARK: Settings

    func testSettingsOffersSignInAndKeepsTheAddressOutOfTheWay() {
        app.buttons["settingsButton"].tap()
        // One level in: the gear opens Settings, and the connection screen is behind "Advanced". Scrolled
        // to explicitly -- the row is the last of a tall list, so it is below the fold at launch and relying
        // on XCUITest's own scroll-before-tap is a flake waiting for a longer Settings screen.
        scrollTo(app.buttons["advancedConnectButton"])
        app.buttons["advancedConnectButton"].tap()
        XCTAssertTrue(app.buttons["signInWithAppleButton"].waitForExistence(timeout: 5), "one button: sign in")
        XCTAssertFalse(app.textFields["hubAddressField"].exists, "the address is not on the normal path")
        XCTAssertFalse(app.secureTextFields["hubTokenField"].exists)
        XCTAssertTrue(app.staticTexts["Demo hub"].exists)
        let toggle = app.staticTexts["Advanced: connect by address"]
        scrollTo(toggle)
        toggle.tap()
        XCTAssertTrue(app.textFields["hubAddressField"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.secureTextFields["hubTokenField"].exists)
    }

    // MARK: Lifecycle

    func testAppHandlesBackgroundForegroundCycle() {
        XCUIDevice.shared.press(.home)
        sleep(1)
        app.activate()
        XCTAssertTrue(app.wait(for: .runningForeground, timeout: 5))
        XCTAssertTrue(app.tabBars.firstMatch.exists)
    }
}

// MARK: One printer — the common customer, and the path that had no test

/// With exactly ONE printer the Printers tab IS that printer's page
/// ("no beginner/pro modes", tab positions and words
/// unchanged). The five-printer mock meant this was the one configuration never
/// exercised, which the independent review flagged — on the setup most
/// customers actually have. `--mockhub-one` trims the fixture to one.
final class SinglePrinterIATests: XCTestCase {
    let app = XCUIApplication()

    override func setUpWithError() throws {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--mockhub-one", "--reset-ui-state"]
        app.launch()
    }

    override func tearDownWithError() throws { app.terminate() }

    func testOnePrinterCollapsesIntoThePrintersTabWithoutMovingAnything() {
        // The tabs do not change shape just because the fleet is one machine.
        for name in ["Printers", "Make", "Jobs"] {
            XCTAssertTrue(app.tabBars.buttons[name].waitForExistence(timeout: 10), "tab \(name) missing")
        }
        // No fleet card: the detail page is rendered directly, so there is nothing to tap through.
        XCTAssertFalse(app.buttons["printerCard-sv08-max"].exists,
                       "with one printer the fleet card should be replaced by the printer's own page")
        // And the printer's own page is what you are looking at, under the tab's own bar. The tab's bar is Owlka Ltd's
        // shared top bar (`topbar`), titled "Printers", and the system navigation bar is hidden, so the page can no longer
        // be found by a navigation bar titled with the printer's name. It is found by what only that page draws there: the
        // printer's name, with no fleet card (asserted above).
        let bar = app.descendants(matching: .any)["topbar"].firstMatch
        XCTAssertTrue(bar.waitForExistence(timeout: 10), "the tab keeps the shared top bar")
        XCTAssertTrue(bar.staticTexts["Printers"].exists, "titled as the tab, unchanged")
        let name = app.staticTexts.containing(NSPredicate(format: "label CONTAINS %@", "SV08 Max")).firstMatch
        XCTAssertTrue(name.waitForExistence(timeout: 10), "the single printer's page should be the Printers tab")
    }

    /// ADDING IS CHECKED BY WALKING TO IT, not by looking for `addPrinterButton`. That identifier was
    /// retired with the button when adding moved inside Manage printers (`PrintersView.swift:204-223`:
    /// `PrinterListActions` now draws `managePrintersButton` and nothing else, on BOTH the fleet layout and
    /// this collapsed one). So the old assertion was looking for a button the app deliberately no longer
    /// has, and this suite never reported it because the full UI run was interrupted before reaching it.
    ///
    /// Walking the route is also the stronger test: what this cares about is that a one-printer owner can
    /// still GET to adding, and `openAddAPrinter` proves the whole path rather than the presence of a label.
    func testTheHeaderControlsSurviveTheCollapse() {
        // Settings and Alerts must stay reachable, or a one-printer owner cannot read an alert.
        for id in ["settingsButton", "alertsButton"] {
            XCTAssertTrue(app.buttons[id].waitForExistence(timeout: 10), "\(id) lost in the one-printer collapse")
        }
        // And adding a second printer is still reachable, via Manage printers.
        openAddAPrinter(app)
    }
}

// MARK: Make's three states — "empty" and "couldn't ask" are different facts

/// NO HUB IMPLEMENTS `/v1/library` YET, so the 404 path is not an edge case: it
/// is what every real customer sees today. The first two attempts at this both
/// shipped "Your Library is empty at the moment" for it, which is a claim we
/// have not earned and sends someone looking for files that were never missing.
/// The second independent review refused to credit the fix, correctly.
final class MakeLibraryUnavailableTests: XCTestCase {
    let app = XCUIApplication()

    override func tearDownWithError() throws { app.terminate() }

    /// BOTH OF THESE OPEN THE DOOR FIRST, which they did not and had to. The Library's own words moved behind
    /// `makeDoor-open` with the listing, so a test that taps the tab and waits is waiting for something that is
    /// not drawn yet. Added along with the folder collapse; the sentence itself is unchanged, except that it is
    /// now about the models and links kept OUTSIDE the PrinterPilot folder, which is what the Library still
    /// holds.
    func testAHubWithNoLibraryEndpointDoesNotClaimTheLibraryIsEmpty() {
        app.launchArguments = ["--uitesting", "--mockhub", "--mockhub-no-library", "--reset-ui-state"]
        app.launch()
        app.openWhatYouAlreadyHave()

        let unavailable = app.descendants(matching: .any)["makeUnavailable"].firstMatch
        XCTAssertTrue(unavailable.waitForExistence(timeout: 10),
                      "a hub that cannot answer must say so, not report an empty Library")
        XCTAssertFalse(app.descendants(matching: .any)["makeEmpty"].exists,
                       "'your Library is empty' is a claim about their Library, not about the hub")
    }

    func testAHubThatDoesAnswerStillShowsWhatItHolds() {
        // The other half: the fix must not turn a working Library into an error. `model-benchy` and not
        // `proj-owl`: a CAD design is not drawn in this listing any more, and `model-benchy` is the fixture
        // marked as a file the customer LEFT on their Desktop, so it is exactly what the Library still holds.
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
        let row = app.modelRow("libraryItem-model-benchy")
        XCTAssertTrue(row.exists)
        XCTAssertFalse(app.descendants(matching: .any)["makeUnavailable"].exists)
    }
}
