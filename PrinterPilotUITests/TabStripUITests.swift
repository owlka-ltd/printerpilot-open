import XCTest

/// The top bar is the same on all three tabs, and only the title changes.
///
/// Adding sits in the body of the screen, not in the bar.
final class TabStripUITests: XCTestCase {
    private let app = XCUIApplication()

    override func setUpWithError() throws {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
    }

    override func tearDownWithError() throws { app.terminate() }

    private func tab(_ name: String) {
        let t = app.tabBars.buttons[name]
        XCTAssertTrue(t.waitForExistence(timeout: 10), "no \(name) tab")
        t.tap()
    }

    /// MUTATION: drop `.ppTabToolbar` from a tab, or put a refresh or add button back in the bar.
    func testTheSameTwoIconsAndNothingElseOnEveryTab() {
        for name in ["Printers", "Make", "Jobs"] {
            tab(name)
            for id in ["alertsButton", "settingsButton"] {
                XCTAssertTrue(app.buttons[id].waitForExistence(timeout: 10),
                              "\(name) is missing \(id): the bar is supposed to be the same on every tab")
            }
            XCTAssertFalse(app.buttons["refreshButton"].exists, "\(name) has a refresh button: pull down instead")
            XCTAssertFalse(app.navigationBars.buttons["addPrinterButton"].exists, "\(name) has an add button in the bar")
            XCTAssertFalse(app.navigationBars.buttons["queueAdd"].exists, "\(name) has an add button in the bar")
            XCTAssertTrue(app.staticTexts[name].exists || app.navigationBars[name].exists,
                          "\(name) should be the word that changes")
        }
    }

    /// Adding is reachable from the body of the screen it adds to.
    /// MUTATION: delete the body button from Printers or Jobs.
    func testAddingLivesInTheBodyNotTheBar() {
        tab("Printers")
        XCTAssertTrue(app.buttons["managePrintersButton"].waitForExistence(timeout: 10),
                      "adding lives inside Manage printers, which is what the body offers")
        XCTAssertTrue(app.buttons["managePrintersButton"].exists)
        tab("Jobs")
        XCTAssertTrue(app.buttons["queueAdd"].waitForExistence(timeout: 10))
    }
}

/// EVERY TAPPABLE ROW MUST OPEN SOMETHING.
///
/// This class exists because it did not. "Design something" and "Prepare a file" shipped to the user's phone
/// doing LITERALLY NOTHING: `open()` set a state flag and no sheet was bound to either, so the screens behind
/// them were built, registered in the project, compiled, covered by 419 passing tests, read by three reviewers,
/// and unreachable.
///
/// Nothing caught it because nothing tapped the row. A test that builds a screen is not a test that you
/// can GET to the screen, and the second is what the customer experiences.
final class MakeRowsOpenSomethingUITests: XCTestCase {
    private let app = XCUIApplication()

    /// Brings a row within reach. The Make tab is a scroll view and its rows sit below two headed groups.
    private func scrollIntoView(_ el: XCUIElement, maxSwipes: Int = 8) {
        var n = 0
        while !el.isHittable && n < maxSwipes { app.swipeUp(); n += 1 }
    }

    override func setUpWithError() throws {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
        let make = app.tabBars.buttons["Make"]
        XCTAssertTrue(make.waitForExistence(timeout: 10))
        make.tap()
    }

    override func tearDownWithError() throws { app.terminate() }

    /// MUTATION: remove either `.sheet(isPresented:)` from `MakeView`. That is the exact bug this
    /// shipped with, so the test must die to it.
    func testDesignAndPrepareEachOpenAScreen() {
        // `openMakeSource` finds whichever door holds the row and backs out of a wrong one, so this does not
        // care which door either sits behind today. Both currently live under "Open something that exists".
        //
        // IT USED TO ASK FOR ("cad", "Designs") AND THAT WAS THE OLD WORLD. `cad` is "Start from a basic shape" and
        // opens the shape picker (`MakeView.swift:353`, `pickingShape = true`), not the designs list. The user moved the
        // designs list out from behind the shape picker -- -- so the screen titled "Designs" (`DesignView.swift:109`) is
        // now reached from the `makeDesigns` line (`MakeView.swift`, `designing = true`). The sheet is still there and
        // still opens; only the row that opens it moved, which is why this is the expectation changing and not the app.
        for (rowId, titleOrElement) in [("makeDesigns", "Designs"), ("makeSource-prepare", "Open a file")] {
            let button = rowId == "makeDesigns" ? openDesignsLine(app) : openMakeSource(app, "prepare")
            let row = rowId
            // SCROLL IT INTO VIEW FIRST. `waitForExistence` is true for a row that is in the hierarchy but
            // below the fold, and `tap()` on a row that is not hittable fails. A real person scrolls; so
            // does this.
            scrollIntoView(button)
            button.tap()
            // A sheet appeared, with its own navigation bar. Checking the bar rather than a word on the
            // screen, because the bar only exists if something was actually presented.
            let bar = app.navigationBars[titleOrElement]
            XCTAssertTrue(bar.waitForExistence(timeout: 10),
                          "tapping \(row) opened nothing: the screen behind it is unreachable")
            // AND BACK OUT AGAIN, which is half the test. A sheet you can enter and not leave is its own
            // bug, and this found one: the Designs screen had no close button at all, so the only exit
            // was a swipe nobody is told about and VoiceOver does not offer.
            let close = app.buttons["Close"].firstMatch
            XCTAssertTrue(close.waitForExistence(timeout: 5), "\(row) opened a screen with no way out")
            close.tap()
            let back = app.buttons[row]
            XCTAssertTrue(back.waitForExistence(timeout: 10), "could not get back to Make")
            scrollIntoView(back)
            XCTAssertTrue(back.isHittable, "the Make tab is still covered after closing \(row)")
        }
    }

    /// "Search both" is BUILT (`SearchBothSheet`), so its row must take the tap. This test used to assert the opposite
    /// while it was unbuilt, and was renamed when that flipped. If another row is ever unbuilt, it must be disabled and say why.
    /// MUTATION: put `findboth` back to `readiness: .notYet(...)` in `MakeSources.swift`.
    func testSearchBothTakesATap() {
        // Under "Open something that exists", beside the two site searches that do work.
        // None left: "Search both" was the last, and is built (SearchBothSheet). Kept as a check that it takes a tap.
        for sourceId in ["findboth"] {
            let button = openMakeSource(app, sourceId)
            scrollIntoView(button)
            XCTAssertTrue(button.isEnabled,
                          "makeSource-\(sourceId) is built, so it must take the tap")
        }
    }

    /// And the online models gateway IS built, which is the other half of the same claim.
    /// MUTATION: put it back to `.notYet`.
    func testBrowseOnlineModelsIsARealWayIn() {
        let button = openMakeSource(app, "online")
        scrollIntoView(button)
        XCTAssertTrue(button.isEnabled, "makeSource-online opens the MakerWorld / Printables browser")
        XCTAssertFalse(app.buttons["makeSource-makerworld"].exists || app.buttons["makeSource-printables"].exists,
                       "one gateway, not a row per site")
    }
}

/// # THE MAKE TAB IS TWO DOORS AND NOTHING ELSE
///
/// The second time
///
/// **These drive the screens rather than reading the code**, because the last two mistakes on this surface were
/// both invisible to a unit test. One was a row that compiled, was registered, and opened literally nothing on
/// his phone. The other was a grep for `DeskTidyView` that found no callers and concluded 241 lines were
/// orphaned -- the entry point was `DeskTidySheet`, presented from the ask screen, which a search for the view's
/// own name can never find. So unreachability is proved here by walking in and failing to arrive.
final class TwoDoorsUITests: XCTestCase {
    private let app = XCUIApplication()

    override func setUpWithError() throws {
        continueAfterFailure = false
        // `--mockhub-meshy-key`: this hub already holds a Meshy key, so the Meshy row is one of the three. Without a key
        // on the hub the row is absent (`MeshyNeverAsksForAKeyUITests`).
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state", "--mockhub-meshy-key"]
        app.launch()
        let make = app.tabBars.buttons["Make"]
        XCTAssertTrue(make.waitForExistence(timeout: 10), "there is no Make tab")
        make.tap()
        // The doors are drawn once the Library load finishes, whatever it finds.
        XCTAssertTrue(app.buttons["makeDoor-new"].waitForExistence(timeout: 15), "the Make tab never finished loading")
    }

    override func tearDownWithError() throws { app.terminate() }

    private func scrolled(_ el: XCUIElement, maxSwipes: Int = 10) -> XCUIElement {
        var n = 0
        while !el.isHittable && n < maxSwipes { app.swipeUp(); n += 1 }
        return el
    }

    private func count(_ prefix: String) -> Int {
        app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH %@", prefix)).count
    }

    private func backOut() {
        let back = app.buttons["makeDoorBack"]
        if back.waitForExistence(timeout: 3) { back.tap() }
        XCTAssertTrue(app.buttons["makeDoor-new"].waitForExistence(timeout: 5), "could not get back to the two doors")
    }

    /// THE TOP OF THE TAB. Two cards, and the three things he named as dropping are not there: no third door, no
    /// models row, no recent-files door. The demo hub's Library is NOT empty (five fixtures), so "no models row"
    /// is a real measurement here and not a vacuous pass on an empty list.
    ///
    /// MUTANT: add a third `MakeDoor`, or render `library` / `PilotFolderView` outside the "open" door again.
    func testTheTopOfTheTabIsExactlyTwoDoors() {
        XCTAssertTrue(app.buttons["makeDoor-new"].exists)
        XCTAssertTrue(app.buttons["makeDoor-open"].exists)
        XCTAssertEqual(count("makeDoor-"), 2, "two doors, and a third is what he asked to be rid of")
        XCTAssertFalse(app.buttons["makeDoor-recent"].exists, "Recent files was a third door and is now a list")
        XCTAssertEqual(count("makeSource-"), 0, "an option row belongs behind a door, not on the tab")
        XCTAssertEqual(count("libraryItem-"), 0,
                       "the models row drops away: the demo Library has fixtures, so this would be non-zero if it stayed")
        // `folderFile-` and not `recentFile-`: the latter stopped existing when `recentRow` was deleted, so
        // asserting zero of them would be asserting a vacuous truth forever. These are `PilotFolderView`'s rows,
        // which DO exist and which must not be on the tab itself.
        XCTAssertEqual(count("folderFile-"), 0, "and so does your folder listing")
        XCTAssertEqual(count("folderCount"), 0, "including its header")
    }

    /// BEHIND "BUILD SOMETHING NEW": exactly three, in his order, and no past files among them, so the absence of `designs` and of any Library row
    /// here is the point of the change.
    ///
    /// MUTANT: add a fourth option to that door, or move `designs` back under it.
    func testBuildSomethingNewOffersThreeOptionsAndNoPastFiles() {
        app.buttons["makeDoor-new"].tap()
        for id in ["ask", "meshy", "cad"] {
            XCTAssertTrue(app.buttons["makeSource-\(id)"].waitForExistence(timeout: 10),
                          "makeSource-\(id) is one of the three he named")
        }
        XCTAssertEqual(count("makeSource-"), 3, "three options behind this door, not four")
        XCTAssertFalse(app.buttons["makeSource-designs"].exists, "a design you already made is not building something new")
        XCTAssertEqual(count("libraryItem-"), 0, "no past files behind this door either")
        XCTAssertEqual(count("folderFile-"), 0, "nor your folder listing, which is behind the other door")
    }

    /// BEHIND "OPEN SOMETHING THAT EXISTS": the ways in he listed (2a-2d) and the PrinterPilot FOLDER listing,
    /// which is now THE list of his models.
    ///
    /// **THIS TEST USED TO PROVE NOTHING ABOUT THE FOLDER AND THE REVIEWER CAUGHT IT.** It looked for
    /// `libraryItem-*` OR `recentFile-*`, and `recentFile-*` stopped existing when `recentRow` was deleted -- so
    /// the Library's demo fixtures alone kept it green, and deleting `PilotFolderView(scrolls: false)` from
    /// `MakeView` would have left it passing. That made the old assertion worth less than no assertion: it read
    /// like cover. Hence the separate, positive folder assertions below.
    ///
    /// `folderCount` is `PilotFolderView`'s own header ("14 files in your PrinterPilot folder" against the demo
    /// hub's `fixtureFolderFiles`), and `folderFile-` are its rows.
    ///
    /// MUTANT: delete `PilotFolderView(scrolls: false)` from `MakeView.sources`. This goes red.
    func testOpenSomethingThatExistsOffersTheWaysInAndTheFolder() {
        app.buttons["makeDoor-open"].tap()
        for id in ["prepare", "online"] {
            XCTAssertTrue(app.buttons["makeSource-\(id)"].waitForExistence(timeout: 10),
                          "makeSource-\(id) is one of the ways into something that exists")
        }

        // THE FOLDER. Its own count header, which only exists if the folder view is rendered here at all.
        let folder = app.descendants(matching: .any).matching(identifier: "folderCount").firstMatch
        var n = 0
        while !folder.exists && n < 12 { app.swipeUp(); n += 1 }
        XCTAssertTrue(folder.waitForExistence(timeout: 15),
                      "your PrinterPilot folder moved behind this door and must be reachable from it")
        XCTAssertTrue(folder.label.localizedCaseInsensitiveContains("PrinterPilot folder"), folder.label)
        XCTAssertGreaterThan(count("folderFile-"), 0, "the folder listing is there but lists nothing")
        // ONE DOOR FOR SOMETHING THAT EXISTS. A design made here is a file in the folder, so it is not a second way in.
        // The designs SCREEN is still reachable, as a quiet line and not a `makeSource-` row.
        XCTAssertFalse(app.buttons["makeSource-designs"].exists,
                       "a design you made here is a file in your folder, not a peer of 'browse somewhere else'")
        XCTAssertEqual(count("makeSource-"), 3, "browse somewhere else, browse online models and AI search: nothing else")
    }

    /// THE LIBRARY SECTIONS ARE GONE FROM THIS SCREEN.
    ///
    /// "Projects" and "Models" listed every model a second time -- the folder listing above them already had it,
    /// so a model in the folder appeared twice on one screen. This asserts the collapse really happened, and it
    /// is a REAL measurement rather than a vacuous one because the demo hub's Library is not empty: it holds
    /// nine entries, two of them (`model-gridfinity`, `model-benchy-petg`) marked as living in the folder.
    /// Those two must be folder rows and must NOT be Library rows. If the sections came back, they would be
    /// both.
    ///
    /// MUTANT: put `section("Projects", projects)` / `section("Models", models)` back in `MakeView.library`, or
    /// drop the `!MakeOpenLink.isAFileInTheFolder` filter from `elsewhere`. Either one turns this red.
    func testTheLibrarySectionsAreGoneAndAFolderModelIsNotListedTwice() {
        app.buttons["makeDoor-open"].tap()
        let folder = app.descendants(matching: .any).matching(identifier: "folderCount").firstMatch
        var n = 0
        while !folder.exists && n < 12 { app.swipeUp(); n += 1 }
        XCTAssertTrue(folder.waitForExistence(timeout: 15), "the folder listing never appeared")

        // ONE WALK of the whole door, collecting both halves. What is being proved is an ABSENCE, and a short
        // scroll proves nothing about a list this long -- and the presence half has to be collected in the same
        // pass, because scrolling back to the top of a door cannot be done by tapping the door again.
        var sawFolderRow = false
        var sawDesktopModel = false
        for _ in 0..<16 {
            XCTAssertFalse(app.staticTexts["Projects"].exists, "the Projects section is one of the two that go")
            XCTAssertFalse(app.staticTexts["Models"].exists, "and the Models section is the other")
            XCTAssertEqual(count("libraryItem-model-gridfinity"), 0,
                           "a model whose file is in the folder is a folder row, and must not be a Library row too")
            XCTAssertEqual(count("libraryItem-model-benchy-petg"), 0, "the same, for the second one")
            if count("folderFile-Gridfinity bin 4x2.3mf") > 0 { sawFolderRow = true }
            // AND WHAT THE FOLDER CANNOT HOLD IS STILL THERE. A file the customer left on their Desktop is not
            // in the folder, so dropping it would be losing a model to tidy a screen.
            if count("libraryItem-model-benchy") > 0 { sawDesktopModel = true }
            app.swipeUp()
        }
        XCTAssertTrue(sawFolderRow,
                      "it has to be SOMEWHERE: proving it is not a Library row is only half the promise")
        XCTAssertTrue(sawDesktopModel,
                      "a model left outside the folder must still be reachable from this door")
    }

    /// Both doors, one after the other, with the back button in between. A drill-down you can enter and not
    /// leave is its own bug, and `openMakeSource` depends on backing out working.
    /// MUTANT: remove `makeDoorBack`, or leave `openDoorId` set when it is tapped.
    func testEitherDoorCanBeOpenedAndLeft() {
        for door in ["new", "open"] {
            app.buttons["makeDoor-\(door)"].tap()
            XCTAssertTrue(app.buttons["makeDoorBack"].waitForExistence(timeout: 10),
                          "makeDoor-\(door) opened with no way back")
            XCTAssertGreaterThan(count("makeSource-"), 0, "makeDoor-\(door) opened onto nothing")
            backOut()
            XCTAssertEqual(count("makeSource-"), 0, "backing out of \(door) left the tab drilled down")
        }
    }

    /// This walks the only two routes it ever had -- a row on the top menu (removed) and the worked example under
    /// the AI ask box (`askWorkedExample-desk`, removed today) -- and then checks the ask screen carries none of
    /// the brief's own controls. Those identifiers (`deskFind`, `deskPotToggle`, `deskOption-1`) are what the
    /// deleted screen was made of, so their absence is the deletion rather than a proxy for it.
    ///
    /// MUTANT: restore `workedExamples` and its sheet in `AskViews.swift`.
    func testTheDeskTidyIsUnreachableFromEitherDoor() {
        XCTAssertEqual(count("makeSource-desk"), 0, "no desk tidy row on either door")
        app.buttons["makeDoor-new"].tap()
        let ask = app.buttons["makeSource-ask"]
        XCTAssertTrue(ask.waitForExistence(timeout: 10))
        _ = scrolled(ask)
        ask.tap()
        XCTAssertTrue(app.descendants(matching: .any).matching(identifier: "askDesignField").firstMatch
                        .waitForExistence(timeout: 15), "the ask sheet did not open")
        XCTAssertFalse(app.buttons["askWorkedExample-desk"].exists,
                       "the worked example was the desk tidy's last entry point and the feature is dropped")
        for id in ["deskFind", "deskPotToggle", "deskTrayToggle", "deskSlotToggle", "deskOption-1"] {
            XCTAssertEqual(count(id), 0, "\(id) belonged to the deleted desk tidy screen")
        }
    }

    /// It also pins the thing my first attempt got wrong. I pointed "Start from a basic shape" straight at the
    /// step list, which does hold several shapes and silently gave up the live 3D preview, the Mac refusing a
    /// setting as you type it, and the sketch pad -- the step list has none of those, by design. So the first
    /// shape still opens the one-shape screen, and only the SECOND one changes screens. The `shapeEditor`
    /// assertion below is what would catch that regression coming back; `ShapeLibraryUITests` is the rest of it.
    ///
    /// MUTANT: route `makeSource-cad` at `CadWorkbenchView` (the `shapeEditor` assertion dies), drop the
    /// `addAnotherShape` button, or have the hand-over not seed a step (the "2 of" count dies).
    func testASecondShapeIsAddedToTheFirstOneRatherThanReplacingIt() {
        app.buttons["makeDoor-new"].tap()
        let cad = app.buttons["makeSource-cad"]
        XCTAssertTrue(cad.waitForExistence(timeout: 10))
        _ = scrolled(cad)
        cad.tap()

        // ONE SHAPE, ON THE SCREEN THAT PREVIEWS IT.
        XCTAssertTrue(app.descendants(matching: .any).matching(identifier: "shapePicker").firstMatch
                        .waitForExistence(timeout: 20), "shapes must be the first thing this door shows")
        app.buttons["shapeTile-box"].firstMatch.tap()
        XCTAssertTrue(app.descendants(matching: .any).matching(identifier: "shapeEditor").firstMatch
                        .waitForExistence(timeout: 15),
                      "the FIRST shape keeps the one-shape screen, with its live preview and live refusals")

        // NOW ANOTHER ONE.
        let add = app.buttons["addAnotherShape"]
        XCTAssertTrue(add.waitForExistence(timeout: 10), "there must be a way to ask for a second shape")
        _ = scrolled(add)
        add.tap()

        // The step list, with the picker already up for the second shape.
        XCTAssertTrue(app.descendants(matching: .any).matching(identifier: "cadShapePickerSheet").firstMatch
                        .waitForExistence(timeout: 20), "asking for another shape must offer the shapes")
        app.buttons["shapeTile-star"].firstMatch.tap()

        // PICKING A SHAPE OPENS ITS EDITOR, exactly as "Add a step" does (`CadShapePickerSheet`'s completion
        // appends the new step's id to the navigation path). The step list is one screen back, so the test has
        // to leave the editor before it can read the count. The product is right: a customer who has just
        // chosen a star wants to set its size, and this test used to look for the list from inside the editor.
        XCTAssertTrue(app.descendants(matching: .any).matching(identifier: "cadStepEditor").firstMatch
                        .waitForExistence(timeout: 15), "choosing the second shape should open its settings")
        app.navigationBars.buttons.element(boundBy: 0).tap()

        // TWO STEPS, which is the requirement. The count comes from the hub's own step limit line ("2 of 60").
        let count = app.descendants(matching: .any).matching(identifier: "cadStepCount").firstMatch
        XCTAssertTrue(count.waitForExistence(timeout: 20), "the step list did not appear")
        XCTAssertTrue(count.label.hasPrefix("2 of"),
                      "the design must hold BOTH shapes, not the second one in place of the first; got \(count.label)")
        XCTAssertTrue(app.buttons["cadAddStep"].exists, "and a third shape comes in the same way")
    }
}

/// # CONNECTIONS ARE MANAGED ON THE PAGE, AND LEAVING A SHEET RETURNS TO WHERE IT WAS OPENED
///
/// These DRIVE THE ROUTE. A source grep would pin a spelling; this taps the row, leaves, and asks which screen is
/// underneath. Settings is only ever reached through `settingsButton`, so a Settings navigation bar appearing here
/// means something presented it that the customer did not ask for.
final class PageOwnedConnectionsUITests: XCTestCase {
    private let app = XCUIApplication()

    override func setUpWithError() throws {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
    }

    override func tearDownWithError() throws { app.terminate() }

    private func scrollIntoView(_ el: XCUIElement, maxSwipes: Int = 8) {
        var n = 0
        while !el.isHittable && n < maxSwipes { app.swipeUp(); n += 1 }
    }

    private func assertOnMakeNotSettings(_ why: String, file: StaticString = #filePath, line: UInt = #line) {
        XCTAssertFalse(app.buttons["Close settings"].exists, "\(why): Settings is showing and the customer never opened it", file: file, line: line)
        XCTAssertTrue(app.buttons["settingsButton"].waitForExistence(timeout: 10), "\(why): not back on a tab screen", file: file, line: line)
        XCTAssertTrue(app.buttons["settingsButton"].isHittable, "\(why): something is still covering Make", file: file, line: line)
    }

    /// MakerWorld and Printables are PAGES of the app (pushed, system back button). They are NATIVE: the row opens the app's own
    /// MakerWorld / Printables screen, and the real website is its toolbar's "Open in browser", still with none of our chrome on top
    /// of the site.
    /// MUTATION: open `SiteBrowserView` from the row again, or present the native home as a sheet.
    func testSitePagesAreNativeWithTheWebsiteOneTapAway() {
        for sourceId in ["makerworld", "printables"] {
            let row = openMakeSource(app, "online")
            scrollIntoView(row)
            row.tap()
            XCTAssertTrue(app.navigationBars["Online models"].waitForExistence(timeout: 15), "the screen is titled Online models")
            app.buttons[sourceId == "makerworld" ? "MakerWorld" : "Printables"].firstMatch.tap()
            XCTAssertTrue(app.textFields["siteSearch"].waitForExistence(timeout: 15), "\(sourceId): the native home did not appear")
            XCTAssertFalse(app.buttons["siteBrowserDone"].exists, "\(sourceId): not a sheet with a Done button")
            let web = app.buttons["siteOpenInBrowser"]
            XCTAssertTrue(web.waitForExistence(timeout: 5), "\(sourceId): no Open in browser")
            web.tap()
            XCTAssertTrue(app.webViews.firstMatch.waitForExistence(timeout: 15) || app.otherElements["siteWebView-\(sourceId)"].waitForExistence(timeout: 15),
                          "\(sourceId): the website did not appear")
            XCTAssertFalse(app.buttons["siteBrowserSignOut"].exists, "\(sourceId): no Sign out of ours")
            app.navigationBars.buttons.firstMatch.tap()
            XCTAssertTrue(app.textFields["siteSearch"].waitForExistence(timeout: 10), "\(sourceId): back from the website is the native home")
            app.navigationBars.buttons.firstMatch.tap()
            assertOnMakeNotSettings("after leaving \(sourceId)")
        }
    }

    /// "Print this" on a native model page: the whole site stack pops back to Make AND the adapt sheet opens with the model.
    /// MUTATION: drop `browsing = nil` from MakeView's `onSendToMake`, or drop `openHandedOver()` from Make's `onAppear`, or
    /// let the card's picture open full screen again (`SiteCardView`, `opens: false`): the tap lands on the photo, which is
    /// most of the card, and the photo's own tap gesture swallowed it, so the model page never opened.
    func testPrintThisFromANativeSitePopsBackAndOpensTheAdaptSheet() {
        let row = openMakeSource(app, "online")
        scrollIntoView(row)
        row.tap()
        app.buttons["Printables"].firstMatch.tap()
        let card = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Sample wallet 01")).firstMatch
        XCTAssertTrue(card.waitForExistence(timeout: 20), "the first Printables card did not appear")
        card.tap()
        let print = app.buttons["sitePrintThis"]
        XCTAssertTrue(print.waitForExistence(timeout: 15))
        print.tap()
        XCTAssertTrue(app.descendants(matching: .any)["adaptOffer"].waitForExistence(timeout: 30),
                      "the adapt sheet did not open after Print this")
        XCTAssertFalse(app.textFields["siteSearch"].exists, "the site screens should have popped")
    }
}

/// # THE PHONE NEVER ASKS A CUSTOMER FOR AN API KEY (hard rule)
///
/// Meshy runs only on a key the hub already holds. These DRIVE the screens: with no key on the hub there is no Meshy row
/// behind "Build something new" at all, and with one the row opens the Meshy page, which has no account link and no
/// secret-entry field anywhere on it.
final class MeshyNeverAsksForAKeyUITests: XCTestCase {
    private let app = XCUIApplication()

    override func tearDownWithError() throws { app.terminate() }

    private func launch(hubHasKey: Bool) {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"] + (hubHasKey ? ["--mockhub-meshy-key"] : [])
        app.launch()
        let make = app.tabBars.buttons["Make"]
        XCTAssertTrue(make.waitForExistence(timeout: 10), "there is no Make tab")
        make.tap()
        XCTAssertTrue(app.buttons["makeDoor-new"].waitForExistence(timeout: 15), "the Make tab never finished loading")
        app.buttons["makeDoor-new"].tap()
        XCTAssertTrue(app.buttons["makeSource-ask"].waitForExistence(timeout: 10), "the new door did not open")
    }

    /// No key on the hub: the Meshy row is absent and nothing asks for anything.
    /// MUTATION: offer the Meshy row with `.needsSetUp(...)` when the hub has no key.
    func testNoKeyOnTheHubMeansNoMeshyDoor() {
        launch(hubHasKey: false)
        XCTAssertTrue(app.buttons["makeSource-cad"].waitForExistence(timeout: 10))
        XCTAssertFalse(app.buttons["makeSource-meshy"].exists, "no key on the hub, so no Meshy door")
        XCTAssertEqual(app.secureTextFields.count, 0, "nothing on Make asks for a secret")
        let mentions = app.staticTexts.containing(NSPredicate(format: "label CONTAINS[c] 'Meshy'"))
        XCTAssertEqual(mentions.count, 0, "nothing on Make mentions Meshy when the hub has no key")
    }

    /// A key on the hub: the row opens the Meshy page, which has no account link and no key field, and closing it
    /// returns to Make. MUTATION: put the "Account" link back on `MeshySheet`, or route the tap anywhere but the sheet.
    func testWithAKeyOnTheHubTheRowOpensMeshyAndNoKeyUI() {
        launch(hubHasKey: true)
        let row = app.buttons["makeSource-meshy"]
        XCTAssertTrue(row.waitForExistence(timeout: 10), "the hub holds a key, so the Meshy door is there")
        row.tap()
        XCTAssertTrue(app.buttons["meshyClose"].waitForExistence(timeout: 10), "tapping Meshy did not open the Meshy page")
        XCTAssertTrue(app.descendants(matching: .any)["meshyPrompt"].exists, "the Meshy page has no description field")
        XCTAssertFalse(app.buttons["meshyAccount"].exists, "no account link: there is no key to manage from the phone")
        XCTAssertEqual(app.secureTextFields.count, 0, "no secret-entry field on the Meshy page")
        XCTAssertFalse(app.buttons["Close settings"].exists)
        app.buttons["meshyClose"].tap()
        XCTAssertTrue(app.buttons["makeSource-ask"].waitForExistence(timeout: 10), "closing Meshy did not return to Make")
    }
}
