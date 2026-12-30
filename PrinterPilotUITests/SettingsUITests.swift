import XCTest

/// The real Settings screen, in the simulator, against the built-in MockHub. Reached from the gear on the Printers
/// tab (not a fourth tab). Pins: every item the customer asked for is on it, deleting an account cannot be done by
/// one stray tap, and the look they choose is still chosen after the app is closed and opened again.
final class SettingsUITests: XCTestCase {
    let app = XCUIApplication()

    override func setUpWithError() throws { continueAfterFailure = false }
    override func tearDownWithError() throws { app.terminate() }

    private func launch(reset: Bool = true) {
        app.launchArguments = ["--uitesting", "--mockhub"] + (reset ? ["--reset-ui-state"] : [])
        app.launch()
    }

    private func element(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }

    private func scrollTo(_ el: XCUIElement, maxSwipes: Int = 8) {
        var n = 0
        while !el.isHittable && n < maxSwipes { app.swipeUp(); n += 1 }
    }

    private func openSettings() {
        XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 15))
        app.buttons["settingsButton"].tap()
        XCTAssertTrue(element("deleteAccountButton").waitForExistence(timeout: 5), "Settings opened")
    }

    /// Settings is a button on the Printers tab's title bar. The tab bar stays at four.
    /// REVERT: remove the Contact us row (or any other row) from `SettingsHomeView`, or add a fifth tab to `AppTab`.
    func testEveryItemOwnerAskedForIsOnTheSettingsScreen() {
        launch()
        XCTAssertEqual(app.tabBars.firstMatch.buttons.count, 4, "Printers, Make, Jobs, Chat: no fifth tab for Settings")
        openSettings()
        // Account: sign in (the demo is not signed in) and delete. Sign OUT shows once a hub is connected.
        XCTAssertTrue(element("accountSignedOut").exists)
        XCTAssertTrue(element("signInButton").exists)
        // Light / dark / follow the system, and text size. BOTH ARE MENUS, so their options do not
        // exist in the accessibility tree until the menu is opened -- the same thing a person does.
        //
        // This test was RED for days asserting `appearance-system` directly, from back when these were inline
        // buttons. The options had moved into a menu ("a menu shows the CURRENT answer on its own line", per
        // `SettingsHomeView`) and nobody updated the test. So a test literally named for the user's own list of asks
        // sat failing, and everyone walked past it -- which is exactly the disease that made him stop reading the
        // kill-switch alerts. A red test nobody acts on is a test that has been switched off by its own output.
        for (menu, options) in [("appearanceMenu", ["appearance-system", "appearance-light", "appearance-dark"]),
                                ("textSizeMenu", ["textSize-smaller", "textSize-standard", "textSize-larger", "textSize-largest"])] {
            scrollTo(element(menu))
            XCTAssertTrue(element(menu).isHittable, "\(menu) can be tapped")
            element(menu).tap()
            for id in options {
                XCTAssertTrue(element(id).waitForExistence(timeout: 3), "\(id) is in the \(menu) menu")
            }
            // Close it without choosing, so the next assertion starts from the same place.
            element(options[0]).tap()
        }
        // AI helpers, notifications, advanced. The legal and contact rows show only when the build sets them.
        for id in ["openAIHelpers", "openNotifications", "advancedConnectButton"] {
            scrollTo(element(id)); XCTAssertTrue(element(id).isHittable, "\(id) can be tapped")
        }
        // The old address-and-token screen is still there, behind Advanced -- and then behind ONE MORE FOLD.
        // The connect screen leads with Sign in with Apple and keeps the address out of the way:
        // `SettingsView.advancedCard` is a COLLAPSED `DisclosureGroup` labelled `advancedToggle`
        // (SettingsView.swift:151-169), so `hubAddressField` is not in the tree until it is opened. This
        // test was looking for the field on the screen that deliberately hides it.
        //
        // The app is right, and that is pinned from the other side by a test that passes today:
        // `PrinterPilotUITests.testSettingsOffersSignInAndKeepsTheAddressOutOfTheWay` asserts
        // `hubAddressField` is ABSENT before the fold is opened, then opens it and requires the field.
        element("advancedConnectButton").tap()
        XCTAssertTrue(element("signInWithAppleButton").waitForExistence(timeout: 5),
                      "the connect screen leads with sign in")
        let fold = element("advancedToggle")
        scrollTo(fold)
        fold.tap()
        XCTAssertTrue(app.textFields["hubAddressField"].waitForExistence(timeout: 5),
                      "a customer can still reach the address field, behind Advanced")
    }

    /// Sign out shows once a hub is connected. The mock hub is the demo, so this checks the signed-out half exists
    /// and the sign-in route leads to the connect screen.
    ///
    /// WHAT THE CONNECT SCREEN LEADS WITH IS SIGN IN, not an address. Account's "Sign in" calls the same
    /// `onConnect()` as Advanced does (`AccountSection.swift:109`), and that screen's one button is Sign
    /// in with Apple (`ConnectView.swift:75`); the address and token are folded away behind
    /// `advancedToggle`. So asserting `hubAddressField` here was asserting the screen as it used to be,
    /// and it was ALSO asserting the thing this test is not about -- reaching the address field is covered
    /// by `testEveryItemOwnerAskedForIsOnTheSettingsScreen`, which walks the fold open. What belongs here is
    /// that the Account route lands on the connect screen at all.
    func testSignInLeadsToTheConnectScreen() {
        launch()
        openSettings()
        element("signInButton").tap()
        XCTAssertTrue(element("signInWithAppleButton").waitForExistence(timeout: 5),
                      "today's sign-in is the connect screen")
        XCTAssertFalse(app.textFields["hubAddressField"].exists,
                       "and it does not lead with an address: a phone signs in, it does not get configured")
    }

    /// AI helpers: the three named helpers are listed; the key-billed ones (ChatGPT, Gemini) offer NOTHING to type into, because a
    /// customer is never asked for an API key (hard rule); and the keyless one (Claude, on the Mac's own subscription) can be
    /// checked from here.
    /// REVERT: stop listing a helper, put a key field back on a key-billed helper's screen, or drop Claude's "Test it".
    func testAIHelpersListThreeAndOnlyTheKeylessOneCanBeUsed() {
        launch()
        openSettings()
        scrollTo(element("openAIHelpers"))
        element("openAIHelpers").tap()
        for id in ["claude", "openai", "gemini"] { XCTAssertTrue(element("aiHelper-\(id)").waitForExistence(timeout: 8), id) }
        XCTAssertEqual(app.secureTextFields.count, 0, "the AI helpers list has no secret-entry field")

        for id in ["openai", "gemini"] {
            element("aiHelper-\(id)").tap()
            XCTAssertTrue(element("aiStatus").waitForExistence(timeout: 8), "\(id): the detail screen did not open")
            XCTAssertEqual(element("aiStatus").label, "Not available yet", id)
            XCTAssertTrue(element("aiNotAvailable").exists, "\(id): it says plainly it is not available")
            XCTAssertEqual(app.secureTextFields.count, 0, "\(id): there is nothing to type a key into")
            XCTAssertEqual(app.textFields.count, 0, "\(id): no text entry of any kind on a key-billed helper")
            XCTAssertFalse(element("aiSave").exists, "\(id): nothing to save")
            app.navigationBars.buttons.firstMatch.tap()
            XCTAssertTrue(element("aiHelper-claude").waitForExistence(timeout: 8))
        }

        element("aiHelper-claude").tap()
        XCTAssertTrue(element("aiStatus").waitForExistence(timeout: 8))
        XCTAssertEqual(app.secureTextFields.count, 0, "Claude needs no key")
        let test = element("aiTest")
        scrollTo(test)
        XCTAssertTrue(test.exists && test.isEnabled, "Claude, on the Mac's own subscription, can be checked from here")
        test.tap()
        XCTAssertTrue(element("aiNotice").waitForExistence(timeout: 10))
        XCTAssertTrue(element("aiNotice").label.contains("It works."), element("aiNotice").label)
    }

    /// Delete account cannot be done by one tap: the confirm button stays dead until DELETE is typed, and Keep
    /// leaves everything as it was.
    /// REVERT: make `DeleteConfirmation.isConfirmed` always true, or drop `.disabled(!confirmation.isConfirmed)`.
    func testDeleteAccountNeedsTheWordTyped() {
        launch()
        openSettings()
        element("deleteAccountButton").tap()
        let confirm = element("confirmDeleteButton")
        XCTAssertTrue(confirm.waitForExistence(timeout: 5))
        XCTAssertFalse(confirm.isEnabled, "dead until the word is typed")
        XCTAssertTrue(app.staticTexts["This can't be undone"].exists, "it says so plainly")

        let field = app.textFields["deleteConfirmField"]
        field.tap(); field.typeText("nope")
        XCTAssertFalse(confirm.isEnabled, "a wrong word does not open it")

        // Keep my account: closes without deleting anything.
        element("cancelDeleteButton").tap()
        XCTAssertTrue(element("accountSignedOut").waitForExistence(timeout: 5))
        XCTAssertTrue(element("accountSignedOut").label.contains("Using the demo"), "nothing changed")

        // Now do it properly.
        element("deleteAccountButton").tap()
        let field2 = app.textFields["deleteConfirmField"]
        XCTAssertTrue(field2.waitForExistence(timeout: 5))
        field2.tap(); field2.typeText("DELETE")
        XCTAssertTrue(element("confirmDeleteButton").isEnabled)
        element("confirmDeleteButton").tap()
        XCTAssertTrue(element("accountSignedOut").waitForExistence(timeout: 10))
        XCTAssertTrue(element("accountSignedOut").label.contains("Not signed in"), "the demo is gone too: the phone has forgotten everything")
    }

    /// The look chosen is still chosen after the app is closed and opened again, and light/dark really applies.
    /// REVERT: stop writing the choice to UserDefaults in `AppearancePrefs`.
    /// BOTH OF THESE ARE MENUS, and this test still reached for the inline buttons they replaced -- the
    /// same fault, in the same file, that the comment in `testEveryItemOwnerAskedForIsOnTheSettingsScreen`
    /// above was written about. That one got fixed and this one was missed, so `appearance-dark` was being
    /// tapped while the menu that contains it was shut, and a menu's items do not exist in the tree until
    /// it is opened. It failed as `<unknown>:0: Failed to tap "appearance-dark" ... No matches found`,
    /// which has no file prefix and is easy to miss in a log.
    ///
    /// WHAT IT ASSERTS NOW IS THE THING THAT HOLDS STILL: a menu row states its current answer on its own
    /// line and publishes it as `"<label>, <current>"` (`SettingsHomeView.menuRow`:181). So the choice can
    /// be read with the menu SHUT, which is both what a customer sees and the only part of this that
    /// needs to survive a relaunch. `isSelected` on a menu item required opening the menu to look, which
    /// is what made the old shape fragile in the first place.
    func testTheLookSurvivesARelaunch() {
        launch()
        openSettings()
        choose("appearanceMenu", "appearance-dark")
        choose("textSizeMenu", "textSize-largest")
        XCTAssertEqual(element("appearanceMenu").label, "Light or dark, Dark")

        app.terminate()
        launch(reset: false)   // NOT reset: this is a relaunch
        openSettings()
        let look = element("appearanceMenu")
        scrollTo(look)
        XCTAssertEqual(look.label, "Light or dark, Dark", "Dark is still chosen after a relaunch")
        let size = element("textSizeMenu")
        scrollTo(size)
        XCTAssertEqual(size.label, "Text size, Largest", "and so is the text size")
    }

    /// Open a menu row and pick one of its items. The items only exist once it is open.
    private func choose(_ menu: String, _ option: String) {
        let row = element(menu)
        scrollTo(row)
        XCTAssertTrue(row.waitForExistence(timeout: 5), "\(menu) is on the Settings screen")
        row.tap()
        let item = element(option)
        XCTAssertTrue(item.waitForExistence(timeout: 5), "\(option) is in the \(menu) menu")
        item.tap()
    }

    /// Settings HAS a Connections list, and the sign-in stays on each site's own page too. Meshy is not a sign-in (the hub holds its key) so
    /// it is not a row. The sign-in button opens the same sheet the site pages use.
    /// REVERT: take the `openConnections` row out of `SettingsHomeView`, or make the button do something other than open the sheet.
    func testSettingsOffersConnections() {
        launch()
        openSettings()
        scrollTo(element("openConnections"))
        XCTAssertTrue(element("openConnections").exists, "Settings has a Connections row")
        XCTAssertFalse(element("openMeshy").exists, "Meshy is not a sign-in, so it is not a connection")
        element("openConnections").tap()
        XCTAssertTrue(element("connectionRow-makerworld").waitForExistence(timeout: 10), "MakerWorld is listed")
        XCTAssertTrue(element("connectionRow-printables").exists, "Printables is listed")
        XCTAssertTrue(element("connectionStatus-makerworld").exists, "each row says whether it is signed in")
        let settled = NSPredicate(format: "label != 'Checking'")
        let done = XCTNSPredicateExpectation(predicate: settled, object: element("connectionStatus-makerworld"))
        XCTAssertEqual(XCTWaiter().wait(for: [done], timeout: 15), .completed, "no row is left on Checking")
        element("connectionSignIn-makerworld").tap()
        XCTAssertTrue(element("siteSignInDone").waitForExistence(timeout: 10), "the button opens the site sign-in sheet")
    }
}
