import XCTest

/// HOW A UI TEST REACHES ONE OF THE CUSTOMER'S MODELS. One helper, because there is one way in.
///
/// WHAT WENT WRONG, and it was thirty-odd tests with one cause. The Make tab used to open onto a list: a test
/// tapped "Make" and the models were there. Two changes moved it and neither updated the tests:
///
///   * `make/two-doors` put every list behind a door. At the top level the tab now holds two cards and nothing else, so
///     `libraryItem-model-benchy` does not merely need scrolling to -- it is not in the view hierarchy at all until a door
///     is open.
///   * `files/one-folder-holds-everything` made the PrinterPilot FOLDER the list behind that door, with what the folder
///     cannot hold (a saved link, a file left on the Desktop, a copy the hub had to keep) below it.
///
/// (The way in is the "From a file" tile, part-way down Make.)
/// So a row is reached by: tap Make, open From a file, then scroll. `waitForExistence` cannot
/// substitute for the door tap, and that is the failure these had: every one of them waited fifteen seconds for
/// something nothing was going to draw, which is why the run took seventy minutes.
///
/// **USE THIS RATHER THAN TAPPING THE DOOR BY HAND.** The point of one helper is that the next move of this
/// screen is one edit. A test that spells the navigation out itself is a test that will go stale silently.
extension XCUIApplication {
    /// Opens the Make tab and its "From a file" tile. Safe to call when it is already open.
    func openWhatYouAlreadyHave(file: StaticString = #filePath, line: UInt = #line) {
        if !tabBars.buttons["Make"].isSelected {
            XCTAssertTrue(tabBars.buttons["Make"].waitForExistence(timeout: 15),
                          "there is no Make tab", file: file, line: line)
            tabBars.buttons["Make"].tap()
        }
        // Already behind the door: the option rows are showing, so there is nothing to open.
        if descendants(matching: .any).matching(identifier: "makeSource-prepare").firstMatch.exists { return }
        let tile = makeTile(self, "makeFromAFile")
        XCTAssertTrue(tile.exists, "Make has no From a file tile", file: file, line: line)
        tile.tap()
        XCTAssertTrue(descendants(matching: .any).matching(identifier: "makeSource-prepare").firstMatch.waitForExistence(timeout: 10),
                      "From a file did not open", file: file, line: line)
    }

    /// Opens that door and scrolls until `identifier` is on screen. Returns the element, found or not, so the
    /// caller asserts in its own words.
    ///
    /// SIXTEEN SWIPES, not eight. The door now holds the whole PrinterPilot folder — fourteen files on the demo
    /// hub — before the Library rows below it, and the old limit of eight stopped short of the bottom.
    @discardableResult
    func modelRow(_ identifier: String, maxSwipes: Int = 16,
                  file: StaticString = #filePath, line: UInt = #line) -> XCUIElement {
        openWhatYouAlreadyHave(file: file, line: line)
        let el = descendants(matching: .any).matching(identifier: identifier).firstMatch
        var n = 0
        while !el.exists && n < maxSwipes { swipeUp(); n += 1 }
        // Existing is not the same as reachable: a row at the very bottom needs one more swipe to be tappable.
        n = 0
        while el.exists && !el.isHittable && n < 4 { swipeUp(); n += 1 }
        return el
    }
}
