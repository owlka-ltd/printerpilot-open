import XCTest

/// The Make tab must not LATCH a failed load.
///
/// A screen kept reading "Your Library isn't available yet" after the hub had recovered. It was working —
/// the hub's access log showed his phone receiving HTTP 200 — but the screen had reached that
/// conclusion earlier and never revisited it.
///
/// A previous round fixed it and tested the RULE (`MakeRetry.shouldRetry`), which a
/// reviewer correctly pointed out does not pin the WIRING: delete the `.onChange` line and
/// all four unit tests stay green while the bug comes straight back. This closes that gap
/// by driving the real thing — a Library that fails once and then works, which is exactly
/// what a hub being restarted looks like from the phone.
final class MakeRetryUITests: XCTestCase {
    private let app = XCUIApplication()
    override func tearDownWithError() throws { app.terminate() }

    /// MUTATION: remove `.onChange(of: scenePhase)` from `MakeView`, or change its guard to
    /// `state == .ok`. The screen then still says "isn't available" after returning, and
    /// this fails.
    func testAFailedLibraryRecoversWhenYouComeBackToTheApp() {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state",
                               "--mockhub-library-fails-once"]
        app.launch()

        // BEHIND THE DOOR. The message is part of the listing, which moved there; `openWhatYouAlreadyHave`
        // (MakeNavigation.swift) is the one way in. The PROPERTY this pins is unchanged by the folder
        // collapse: a hub that could not be asked says so, and stops saying so once it can.
        app.openWhatYouAlreadyHave()
        let unavailable = app.descendants(matching: .any)["makeUnavailable"].firstMatch
        XCTAssertTrue(unavailable.waitForExistence(timeout: 20),
                      "the first load was meant to fail, so the screen should say so")

        // Leave and come back. This is the gesture the fix is about, and the one a customer
        // makes without thinking: the hub restarts while they are in another app.
        XCUIDevice.shared.press(.home)
        Thread.sleep(forTimeInterval: 2)
        app.activate()

        XCTAssertTrue(unavailable.waitForNonExistence(timeout: 20),
                      "the Library recovered but the screen was still saying it could not be asked")
    }

    /// The other half, so the test above cannot pass by the screen never showing the message
    /// at all. A hub that is genuinely without a Library keeps saying so after a return.
    /// MUTATION: make the retry clear the message regardless of the result -- this fails.
    func testAHubWithNoLibraryStillSaysSoAfterComingBack() {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state",
                               "--mockhub-no-library"]
        app.launch()

        app.openWhatYouAlreadyHave()
        let unavailable = app.descendants(matching: .any)["makeUnavailable"].firstMatch
        XCTAssertTrue(unavailable.waitForExistence(timeout: 20))

        XCUIDevice.shared.press(.home)
        Thread.sleep(forTimeInterval: 2)
        app.activate()
        Thread.sleep(forTimeInterval: 3)

        XCTAssertTrue(unavailable.exists,
                      "a hub that really has no Library must keep saying so, not be cleared by the retry")
    }
}
