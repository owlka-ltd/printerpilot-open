import XCTest

/// "Forget this Mac" on the real Settings screen. The app is started as a phone that signed in with an account
/// (`--seed-account-hub`: in-memory settings, no sign-in, no hub) and the hub's answer is stubbed
/// (`--stub-release-refused` / `--stub-release-ok`). The unit tests pin the logic; these pin that the customer can
/// find the button, is told what it does BEFORE it happens, can back out, and sees a refusal.
///
/// Set TEST_RUNNER_PP_SHOT_DIR=/some/dir to also write a PNG of each step, so the screens can be looked at.
final class ForgetMacUITests: XCTestCase {
    private let app = XCUIApplication()

    private func launch(_ extra: String...) {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--seed-account-hub", "--reset-ui-state"] + extra
        app.launch()
        app.buttons["settingsButton"].tap()
        // The gear now opens Settings, and the hub connection lives one level in, behind "Advanced". This test
        // came from main, where the gear WAS the connection screen, so without this tap it looks for a Mac's
        // name on a screen that only shows the address.
        let advanced = app.buttons["advancedConnectButton"]
        XCTAssertTrue(advanced.waitForExistence(timeout: 10), "Settings must offer the way in to the connection")
        scrollTo(advanced)      // last row of a tall list, so below the fold at launch
        advanced.tap()
        XCTAssertTrue(app.staticTexts["Connected to My Mac"].waitForExistence(timeout: 10),
                      "the screen says WHICH Mac, not an address")
    }

    override func tearDownWithError() throws { app.terminate() }

    /// Swipe until the element is on screen. XCUITest scrolls before a tap on its own, but not before a
    /// `waitForExistence` or a label match, and the rows this suite wants sit below the fold.
    private func scrollTo(_ el: XCUIElement, maxSwipes: Int = 8) {
        for _ in 0..<maxSwipes where !el.isHittable {
            app.swipeUp(velocity: .slow)
        }
    }

    private func shot(_ name: String) {
        guard let dir = ProcessInfo.processInfo.environment["PP_SHOT_DIR"] else { return }
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        try? app.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: dir).appendingPathComponent("\(name).png"))
    }

    private var forgetButton: XCUIElement { app.buttons["forgetMacButton"] }
    private let title = "Forget My Mac?"
    // Must match `ForgetMacModel.explanation` exactly: the dialog is matched by label. The "every phone"
    // half is the correction -- release revokes the whole account's tokens, so a partner's phone goes too.
    private let warning = "This makes My Mac available for someone to set up again, and signs out every phone that uses your account with it, not just this one. Your printers and their history on that Mac are not touched."

    private func openDialog() {
        XCTAssertTrue(forgetButton.waitForExistence(timeout: 5), "the button is on the screen that says which Mac")
        forgetButton.tap()
        XCTAssertTrue(app.staticTexts[title].waitForExistence(timeout: 5))
    }

    /// The dialog's red button. The same words are on the button that opened it, so this is the one that is not
    /// `forgetMacButton`.
    private var confirm: XCUIElement { app.buttons.matching(identifier: "forgetMacConfirm").firstMatch }

    /// On iOS 26 this dialog is a popover anchored to the button and has no visible Cancel button: tapping anywhere
    /// outside it is how you back out. (VoiceOver gets a dismiss action.)
    private func dismissByTappingOutside() {
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.92)).tap()
    }

    private func staticText(labelled text: String) -> XCUIElement {
        app.staticTexts.matching(NSPredicate(format: "label == %@", text)).firstMatch
    }

    /// Mutation: remove the button, or show it for a phone that is not signed in with an account.
    func testTheButtonIsOnTheScreenThatSaysWhichMac() {
        launch()
        shot("1-settings-connected")
        XCTAssertTrue(forgetButton.exists)
        XCTAssertFalse(app.buttons["pairSetUpButton"].exists, "a connected phone is not asked to set up")
    }

    /// Mutation: drop either half of the warning, change the title, or act on the first tap.
    func testTheDialogSaysWhatItDoesBeforeItHappens() {
        launch()
        openDialog()
        shot("2-dialog")
        XCTAssertTrue(staticText(labelled: warning).exists, "what it does, and that printers and history are untouched")
        XCTAssertTrue(confirm.exists)
        XCTAssertTrue(app.staticTexts["Connected to My Mac"].exists, "nothing has happened yet")
    }

    /// Mutation: have dismissing act, or lose the connection when the dialog is dismissed.
    func testBackingOutDoesNothing() {
        launch("--stub-release-ok")                       // even if the hub WOULD release, backing out must not ask it
        openDialog()
        dismissByTappingOutside()
        XCTAssertTrue(app.staticTexts[title].waitForNonExistence(timeout: 5), "the dialog is gone")
        XCTAssertTrue(app.staticTexts["Connected to My Mac"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.staticTexts["forgetMacMessage"].exists)
        XCTAssertTrue(forgetButton.exists)
        shot("3-after-cancel")
    }

    /// Mutation: sign the phone out when the hub refused, or hide the hub's sentence.
    func testARefusalIsShownAndTheCustomerStaysConnected() {
        launch("--stub-release-refused")
        openDialog()
        confirm.tap()
        let msg = app.staticTexts["forgetMacMessage"]
        XCTAssertTrue(msg.waitForExistence(timeout: 5), "the refusal appears on the screen")
        XCTAssertTrue(msg.label.contains("Only the account that owns this PrinterPilot can forget it."), msg.label)
        XCTAssertTrue(app.staticTexts["Connected to My Mac"].exists, "still connected")
        XCTAssertTrue(forgetButton.exists)
        shot("4-refused")
    }

    /// Mutation: leave the phone showing "Connected" after the hub released, or blank the dialog title early.
    func testAReleaseSignsThePhoneOutAndOffersToSetUpAgain() {
        launch("--stub-release-ok")
        openDialog()
        confirm.tap()
        XCTAssertTrue(app.buttons["signInWithAppleButton"].waitForExistence(timeout: 10), "back to signing in")
        XCTAssertFalse(app.staticTexts["Connected to My Mac"].exists)
        XCTAssertFalse(forgetButton.exists)
        shot("5-forgotten")
    }
}
