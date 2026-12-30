import XCTest

/// PINCH TO ZOOM ON EVERY FULL-SCREEN PHOTO. Drives the REAL paged viewer (`SiteZoomGallery`, on the shared AppDesign engine) over three
/// made-up photos (`PP_TEST_PHOTO_GALLERY=1`, no network) with real gestures, and reads the zoom from the photo's accessibility value
/// ("zoom 2.5x") and the page from the page dots ("page 2 of 3").
///
/// MUTANTS this catches: leave the pager scrolling while zoomed (the zoomed swipe pages), drop the double-tap recogniser, set
/// the maximum zoom to 1 (pinch does nothing), let swipe-down close a zoomed photo.
final class ZoomablePhotoUITests: XCTestCase {
    private var app: XCUIApplication!

    override func setUp() {
        continueAfterFailure = false
        app = XCUIApplication()
        app.launchArguments += ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launchEnvironment["PP_TEST_PHOTO_GALLERY"] = "1"
        app.launch()
        // The FIRST launch after the simulator restores another test's screen sometimes never shows the harness (seen
        // three runs running on the shared Mini; the second launch always does). That is the DEBUG harness, not the
        // viewer: a customer opens the viewer by tapping a picture. One relaunch, then the tests judge the viewer.
        if !photo.waitForExistence(timeout: 20) {
            app.terminate()
            app.launch()
        }
    }

    private var photo: XCUIElement { app.images["siteZoomPhoto"] }
    private var dots: XCUIElement { app.pageIndicators["zoomablePhotoPageDots"] }

    private func zoom() -> Double {
        let v = (photo.value as? String) ?? ""                       // "zoom 2.5x"
        return Double(v.replacingOccurrences(of: "zoom ", with: "").replacingOccurrences(of: "x", with: "")) ?? -1
    }

    private func settle() { Thread.sleep(forTimeInterval: 1.0) }

    private func shot(_ name: String) {
        let a = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        a.name = name
        a.lifetime = .keepAlways
        add(a)
    }

    func testPinchDoubleTapPanAndPagingOnlyAtFit() {
        XCTAssertTrue(photo.waitForExistence(timeout: 45), "the photo viewer opened")
        XCTAssertTrue(dots.waitForExistence(timeout: 5), "three photos show page dots")
        XCTAssertEqual(dots.value as? String, "page 1 of 3")
        XCTAssertEqual(zoom(), 1.0, accuracy: 0.05, "opens fitted")
        shot("1-fitted")

        // At 1x a sideways swipe pages.
        photo.swipeLeft()
        settle()
        XCTAssertEqual(dots.value as? String, "page 2 of 3", "a fitted photo swipes to the next")

        // Pinch zooms.
        photo.pinch(withScale: 3, velocity: 3)
        settle()
        let pinched = zoom()
        XCTAssertGreaterThan(pinched, 1.5, "pinch zoomed in (zoom now \(pinched))")
        XCTAssertLessThanOrEqual(pinched, 5.05, "never past 5x")
        shot("2-pinched")

        // Zoomed: a sideways swipe pans the photo instead of paging.
        photo.swipeLeft()
        settle()
        XCTAssertEqual(dots.value as? String, "page 2 of 3", "a zoomed photo pans, it does not page")
        XCTAssertGreaterThan(zoom(), 1.5, "and it is still zoomed")
        // ... and a swipe down pans too, it does not close.
        photo.swipeDown()
        settle()
        XCTAssertTrue(photo.exists, "a zoomed photo is not closed by a swipe down")
        shot("3-panned")

        // Double-tap goes back to fitted, and again zooms in to 2.5x on the spot.
        photo.doubleTap()
        settle()
        XCTAssertEqual(zoom(), 1.0, accuracy: 0.05, "double-tap on a zoomed photo goes back to fitted")
        photo.doubleTap()
        settle()
        XCTAssertEqual(zoom(), 2.5, accuracy: 0.1, "double-tap on a fitted photo zooms to 2.5x")
        shot("4-double-tapped")
        photo.doubleTap()
        settle()
        XCTAssertEqual(zoom(), 1.0, accuracy: 0.05)

        // Back at 1x paging works again.
        photo.swipeRight()
        settle()
        XCTAssertEqual(dots.value as? String, "page 1 of 3", "fitted again: swipes page")

        // Close stays, and swipe down at 1x closes.
        XCTAssertTrue(app.buttons["pictureViewerClose"].exists, "Close is there")
        // A deliberate pull down from the middle of the screen (a quick synthesized swipe right after a page change can land
        // while the pager is still settling under load, and then reads as a tap).
        let window = app.windows.firstMatch
        window.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.45))
            .press(forDuration: 0.05, thenDragTo: window.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.9)))
        XCTAssertTrue(photo.waitForNonExistence(timeout: 10), "a pull down on a fitted photo closes the viewer")
    }

    func testCloseButtonCloses() {
        XCTAssertTrue(photo.waitForExistence(timeout: 45))
        app.buttons["pictureViewerClose"].tap()
        XCTAssertTrue(photo.waitForNonExistence(timeout: 5))
    }
}
