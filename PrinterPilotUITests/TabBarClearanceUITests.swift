import XCTest

/// NOTHING IS STRANDED UNDER THE FLOATING TAB BAR.
///
/// iOS 26 draws the tab bar OVER the content rather than below it, so a tab root whose scrolling content
/// has too little bottom room leaves its last control underneath the bar and untappable.
///
/// **THIS TEST PASSED BEFORE IT WAS WRITTEN, AND THAT IS WORTH KNOWING.** It came out of a screenshot in
/// which "Manage printers" appeared to sit under the bar. It did not: the shot was taken at the TOP of the
/// scroll, where the button was simply below the fold, and scrolling down reveals it with room to spare.
/// A bottom padding of 96 pt was added on that misreading and then removed again, because reverting it did
/// not turn this test red -- which is the whole point of a revert-check and the only reason the mistake was
/// caught rather than shipped.
///
/// It is kept as a STANDING GUARD, not as evidence for any change. It asserts the hit-testable position of
/// the bottom-most control against the top of the tab bar, so if a future layout genuinely does strand
/// something, it fails here instead of on a customer's phone.
final class TabBarClearanceUITests: XCTestCase {
    private let app = XCUIApplication()

    override func setUpWithError() throws {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
        XCTAssertTrue(app.buttons["printerCard-sv08-max"].waitForExistence(timeout: 20),
                      "Printers tab never showed the fleet")
    }

    override func tearDownWithError() throws { app.terminate() }

    private func shot(_ name: String) {
        guard let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty else { return }
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        Thread.sleep(forTimeInterval: 0.8)
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
    }

    /// The tab bar's own frame, taken from the "Make" tab button, which is always on screen.
    private var tabBarTop: CGFloat {
        let make = app.buttons["Make"]
        XCTAssertTrue(make.waitForExistence(timeout: 10), "the tab bar is not on screen")
        return make.frame.minY
    }

    func testManagePrintersIsNotStrandedUnderTheTabBar() {
        for _ in 0..<10 { app.swipeUp(velocity: .slow) }
        shot("tabbar-printers-bottom")

        let manage = app.buttons["managePrintersButton"]
        XCTAssertTrue(manage.waitForExistence(timeout: 10), "Manage printers is not reachable at all")
        XCTAssertTrue(manage.isHittable, "Manage printers is on screen but cannot be tapped")
        XCTAssertLessThan(manage.frame.maxY, tabBarTop,
                          "Manage printers (bottom \(manage.frame.maxY)) runs under the tab bar (top \(tabBarTop))")

        // And it still DOES something: the proof that it is reachable is that tapping it opens Manage.
        manage.tap()
        XCTAssertTrue(app.buttons["manageAddPrinter"].waitForExistence(timeout: 10),
                      "tapping Manage printers did not open the manage screen")
    }

    func testTheMakeTabScrollsClearOfTheTabBarToo() {
        app.buttons["Make"].tap()
        for _ in 0..<10 { app.swipeUp(velocity: .slow) }
        shot("tabbar-make-bottom")

        // Whatever the last control on Make happens to be, it must not sit under the bar. Asking for the
        // LAST hittable button rather than a named one keeps this true as the tab's contents change.
        //
        // THE TAB BAR'S OWN BUTTONS ARE EXCLUDED, and the first cut of this test did not exclude them: it
        // found "Printers" at the bottom of the screen, which is the tab button, and reported the tab bar as
        // running under itself. A test whose failure message names a control the page does not contain is
        // measuring the wrong thing, whatever colour it comes out.
        //
        // THE EXCLUSION IS READ FROM THE BAR, NOT TYPED OUT. It was a hand-kept `["Printers", "Make", "Jobs"]`,
        // so the day Chat became a fourth tab the new tab's own button was reported as "running under the tab
        // bar" at 849 against a bar top of 795 -- the bar being measured against itself, again. Asking the tab
        // bar which buttons are its own stays true however many tabs it has.
        let tabNames = Set(app.tabBars.firstMatch.buttons.allElementsBoundByIndex.map { $0.label })
        XCTAssertGreaterThanOrEqual(tabNames.count, 4, "the tab bar's buttons were not found, so nothing is being excluded: \(tabNames)")
        let buttons = app.buttons.allElementsBoundByIndex.filter {
            $0.exists && $0.isHittable && $0.frame.height > 1 && !tabNames.contains($0.label)
        }
        guard let lowest = buttons.max(by: { $0.frame.maxY < $1.frame.maxY }) else {
            return XCTFail("the Make tab has no hittable control to check")
        }
        XCTAssertLessThan(lowest.frame.maxY, tabBarTop,
                          "\"\(lowest.label)\" (bottom \(lowest.frame.maxY)) runs under the tab bar (top \(tabBarTop))")
    }
}
