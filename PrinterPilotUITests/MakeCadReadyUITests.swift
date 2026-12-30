import XCTest

/// THE MAKE TAB MUST ASK THE MAC WHETHER IT CAN DESIGN, not assume it cannot.
///
/// `cadReady` was declared `false` in `MakeView` and assigned NOWHERE. So both CAD doors read "The design engine
/// isn't installed on your Mac yet" on every Mac, including one where the engine runs perfectly — and the user wrote
/// while the screen was quietly telling him not to bother. Nothing was blocked; the rows still opened. The app simply
/// lied about what it could do, which is why it survived so long.
///
/// IT SURVIVED THE UNIT TESTS TOO, and that is the lesson. `BedMeshTests` calls
/// `MakeSource.doors(cadReady: true, meshyReady:)` and `(cadReady: false, ...)` and asserts both render correctly — a
/// perfect test of a pure function that can never notice nobody passes it a real answer. The same
/// trap `MakeRetryUITests` was written for: *"delete the `.onChange` line and all four unit tests
/// stay green while the bug comes straight back."* Twice now, in the same file.
///
/// MUTATION: delete the `Task { cadReady = await hub.cadIsAvailable() }` line in `MakeView.load()`.
/// The row goes back to "isn't installed" and this fails.
final class MakeCadReadyUITests: XCTestCase {
    private let app = XCUIApplication()
    override func tearDownWithError() throws { app.terminate() }

    func testTheMakeTabAsksTheMacWhetherItCanDesignRatherThanAssumingItCannot() {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()

        XCTAssertTrue(app.buttons["Make"].waitForExistence(timeout: 20), "the Make tab never appeared")
        app.buttons["Make"].tap()

        // The demo hub answers `/v1/cad/vocabulary`, so the engine IS available and the screen must not claim
        // otherwise. Asserting on the SENTENCE rather than an identifier, because the sentence is the thing
        // that told the user not to bother.
        let notInstalled = app.staticTexts["The design engine isn't installed on your Mac yet."]
        XCTAssertFalse(notInstalled.waitForExistence(timeout: 8),
                       "the Make tab says the design engine is missing on a hub that answers for it")
    }
}
