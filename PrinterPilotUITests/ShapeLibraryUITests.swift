import XCTest

/// FROM THE MAKE TAB TO A BUILT DESIGN, by tapping, against the demo Mac.
///
/// A screen that builds is not a screen you can reach, and a picker that lists is not a picker you can pick from. This
/// walks the real path: Make, Designs, the plus, search, a shape, a setting, the Mac refusing it in words, fixing it, and
/// building. Written after "Design something" shipped doing nothing at all because nothing tapped the row.
final class ShapeLibraryUITests: XCTestCase {
    private let app = XCUIApplication()

    override func setUpWithError() throws {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
        // ONE TAP NOW, NOT THREE. "Start from a basic shape" used to land on the Designs list and make
        // you press "new" to reach the picker; it now opens the picker directly (`MakeView.swift`:
        // `case "cad": pickingShape = true`). This takes the route a customer actually takes, which is
        // the point of a UI test — the old one would still pass through Designs, and would be testing a
        // journey nobody has any more.
        openMakeSource(app, "cad").tap()
        XCTAssertTrue(el("shapePicker").waitForExistence(timeout: 10), "the shape picker did not open")
    }

    override func tearDownWithError() throws { app.terminate() }

    /// Whatever kind of element a SwiftUI container or label turns into, found by its identifier.
    private func el(_ id: String) -> XCUIElement { app.descendants(matching: .any).matching(identifier: id).firstMatch }

    func testThePickerListsShapesAndSearchNarrowsThem() {
        XCTAssertTrue(app.buttons["shapeTile-box"].firstMatch.waitForExistence(timeout: 10))
        XCTAssertTrue(app.buttons["shapeTile-star"].firstMatch.exists)
        let search = el("shapeSearch")
        search.tap()
        search.typeText("star")
        XCTAssertTrue(app.buttons["shapeTile-star"].firstMatch.waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["shapeTile-box"].firstMatch.exists, "a search for star must not show the box")
        XCTAssertTrue(el("shapeCount").exists)
        app.buttons["shapeSearchClear"].tap()
        XCTAssertTrue(app.buttons["shapeTile-box"].firstMatch.waitForExistence(timeout: 5))
    }

    func testASearchWithNoMatchSaysSoAndOffersAWayBack() {
        let search = el("shapeSearch")
        search.tap()
        search.typeText("zzzz")
        XCTAssertTrue(el("shapesNoMatch").waitForExistence(timeout: 5))
        app.buttons["Clear search"].firstMatch.tap()
        XCTAssertTrue(app.buttons["shapeTile-box"].firstMatch.waitForExistence(timeout: 5))
    }

    func testACategoryChipShowsOnlyThatCategory() {
        app.buttons["shapeCategory-flat"].tap()
        XCTAssertTrue(app.buttons["shapeTile-star"].firstMatch.waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["shapeTile-box"].firstMatch.exists)
        app.buttons["shapeCategory-all"].tap()
        XCTAssertTrue(app.buttons["shapeTile-box"].firstMatch.waitForExistence(timeout: 5))
    }

    /// The whole loop. MUTATION: stop disabling Build on a refused setting and the last assertions fail.
    func testPickASizeItAndWatchTheMacRefuseThenBuild() {
        app.buttons["shapeTile-box"].firstMatch.tap()
        XCTAssertTrue(el("shapeEditor").waitForExistence(timeout: 10))
        XCTAssertTrue(el("shapePreview").waitForExistence(timeout: 10))
        let size = el("previewSize")
        XCTAssertTrue(size.waitForExistence(timeout: 10), "no measurements appeared: the preview never built")
        XCTAssertTrue(size.label.contains("40 × 30 × 20 mm"), size.label)

        // type a corner rounding the Mac will refuse for a 30 mm deep box
        app.buttons["value-corner_radius"].tap()
        let field = app.textFields["field-corner_radius"]
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        field.tap()
        field.clearAndTypeText("30")
        app.buttons["Done"].firstMatch.tap()
        let refused = el("previewRefused")
        XCTAssertTrue(refused.waitForExistence(timeout: 25), "the Mac's refusal never reached the screen")
        XCTAssertTrue(refused.label.contains("corner rounding"), refused.label)
        XCTAssertFalse(app.buttons["buildDesignButton"].isEnabled, "building a refused shape must not be offered")
        XCTAssertTrue(el("buildBlockedReason").exists)

        // put it back and build
        app.buttons["reset-corner_radius"].tap()
        XCTAssertTrue(app.buttons["buildDesignButton"].waitForExistence(timeout: 5))
        let enabled = NSPredicate(format: "isEnabled == true")
        expectation(for: enabled, evaluatedWith: app.buttons["buildDesignButton"])
        waitForExpectations(timeout: 10)
        app.buttons["buildDesignButton"].tap()
        XCTAssertTrue(app.navigationBars["Built"].waitForExistence(timeout: 15), "building did not reach the result screen")
        // THE MODEL IS ON THE RESULT SCREEN: drawn, with its measurements, with nothing else tapped
        XCTAssertTrue(el("resultModel").waitForExistence(timeout: 10), "the built design is described but not shown")
        XCTAssertTrue(el("previewSize").waitForExistence(timeout: 15), "the model never finished drawing on the result screen")
        XCTAssertTrue(el("designSummary").waitForExistence(timeout: 5))
    }

    func testTheSketchPadOpensAndTakesAPoint() {
        app.buttons["shapeCategory-sketch"].tap()                      // the tile is far down the list: go straight to it
        XCTAssertTrue(app.buttons["shapeTile-draw_outline"].firstMatch.waitForExistence(timeout: 5))
        app.buttons["shapeTile-draw_outline"].firstMatch.tap()
        XCTAssertTrue(app.buttons["editDrawing"].waitForExistence(timeout: 10))
        app.swipeUp()                                                  // the button is below the fold, under the Build bar
        app.buttons["editDrawing"].tap()
        let canvas = el("sketchCanvas")
        XCTAssertTrue(canvas.waitForExistence(timeout: 10))
        XCTAssertTrue(el("sketchSize").waitForExistence(timeout: 5))
        canvas.coordinate(withNormalizedOffset: CGVector(dx: 0.8, dy: 0.15)).tap()
        XCTAssertTrue(app.buttons["sketchTool-Undo"].isEnabled, "the tap placed a point, so there is something to undo")
        app.buttons["sketchTool-Undo"].tap()
        XCTAssertTrue(app.buttons["sketchDone"].isEnabled, "the house outline is buildable again")
        app.buttons["sketchDone"].tap()
        XCTAssertTrue(el("shapeEditor").waitForExistence(timeout: 5), "Done did not return to the settings")
    }
}

private extension XCUIElement {
    func clearAndTypeText(_ text: String) {
        guard let current = value as? String, !current.isEmpty else { typeText(text); return }
        tap()
        typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: current.count) + text)
    }
}
