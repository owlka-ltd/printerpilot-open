import AppDesign
import CoreGraphics
import XCTest

/// The numbers behind every full-screen photo's gestures (AppDesign `ZoomablePhotos.swift`).
/// MUTANTS: let a zoomed photo page or close on a swipe down; swap the double-tap branches; raise or drop the 5x ceiling.
final class ZoomablePhotoMathTests: XCTestCase {
    func testPagingAndSwipeDownOnlyAtFit() {
        XCTAssertTrue(ZoomablePhotoMath.pagingEnabled(zoom: 1))
        XCTAssertTrue(ZoomablePhotoMath.pagingEnabled(zoom: 1.01), "a hair over fitted still counts as fitted")
        XCTAssertFalse(ZoomablePhotoMath.pagingEnabled(zoom: 1.5), "a zoomed photo pans instead of paging")
        XCTAssertTrue(ZoomablePhotoMath.dismisses(translationY: 200, zoom: 1))
        XCTAssertFalse(ZoomablePhotoMath.dismisses(translationY: 200, zoom: 2), "zoomed: a swipe down pans")
        XCTAssertFalse(ZoomablePhotoMath.dismisses(translationY: 40, zoom: 1), "a short pull springs back")
    }

    func testDoubleTapTogglesAndTheCeilingIsFive() {
        XCTAssertEqual(ZoomablePhotoMath.doubleTapTarget(from: 1), 2.5)
        XCTAssertEqual(ZoomablePhotoMath.doubleTapTarget(from: 3), 1)
        XCTAssertEqual(ZoomablePhotoMath.maximumZoom, 5)
    }

    func testPageFromOffsetAndWhichPhotosKeepTheirFullCopy() {
        XCTAssertEqual(ZoomablePhotoMath.page(offsetX: 0, width: 390, count: 3), 0)
        XCTAssertEqual(ZoomablePhotoMath.page(offsetX: 400, width: 390, count: 3), 1)
        XCTAssertEqual(ZoomablePhotoMath.page(offsetX: 5000, width: 390, count: 3), 2, "clamped to the last page")
        XCTAssertTrue(ZoomablePhotoMath.keepsFull(page: 3, current: 4))
        XCTAssertFalse(ZoomablePhotoMath.keepsFull(page: 2, current: 4), "two away drops back to its preview")
        XCTAssertEqual(ZoomablePhotoMath.zoomValue(2.5), "zoom 2.5x")
    }
}
