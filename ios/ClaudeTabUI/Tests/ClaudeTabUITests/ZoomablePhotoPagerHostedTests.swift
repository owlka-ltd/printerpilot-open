#if canImport(UIKit)
@testable import AppDesign
import UIKit
import XCTest

/// The shared photo pager hosted in a real window: the full-resolution copy replaces the preview of the photo on show (and
/// keeps the zoom), and paging is switched off while the photo is zoomed. Real gestures are driven by the apps' UI tests
/// (PrinterPilot `ZoomablePhotoUITests`, another app `SweepPhotosUITests`, the reference app `ZoomablePhotoUITests`).
@MainActor
final class ZoomablePhotoPagerHostedTests: XCTestCase {
    private func image(_ w: CGFloat, _ h: CGFloat) -> UIImage {
        let f = UIGraphicsImageRendererFormat(); f.scale = 1
        return UIGraphicsImageRenderer(size: CGSize(width: w, height: h), format: f).image { c in
            UIColor.systemTeal.setFill(); c.fill(CGRect(x: 0, y: 0, width: w, height: h))
        }
    }

    private func host(_ view: UIView) -> UIWindow {
        let w = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 844))
        let vc = UIViewController(); vc.view = view
        w.rootViewController = vc; w.makeKeyAndVisible()
        view.frame = w.bounds; view.layoutIfNeeded()
        return w
    }

    func testFullResolutionReplacesThePreviewAndKeepsTheZoom() async throws {
        let pager = ZoomablePhotoPagerView()
        let full = image(2000, 1500)
        let window = host(pager)
        var released: CheckedContinuation<Void, Never>?
        pager.set([ZoomablePhoto(id: "a", preview: image(200, 150), loadFull: {
            await withCheckedContinuation { released = $0 }
            return full
        })], index: 0)
        XCTAssertEqual(pager.shownImageSize(at: 0), CGSize(width: 200, height: 150), "the preview shows at once")
        pager.setZoom(3)
        XCTAssertEqual(pager.currentZoom, 3, accuracy: 0.05)
        for _ in 0..<50 where released == nil { try await Task.sleep(nanoseconds: 20_000_000) }
        released?.resume()
        for _ in 0..<50 where pager.shownImageSize(at: 0) != full.size { try await Task.sleep(nanoseconds: 20_000_000) }
        XCTAssertEqual(pager.shownImageSize(at: 0), full.size, "the full-resolution photo replaced the preview")
        XCTAssertEqual(pager.currentZoom, 3, accuracy: 0.05, "and the zoom did not jump back to fitted")
        _ = window
    }

    func testPagingIsOffWhileZoomed() {
        let pager = ZoomablePhotoPagerView()
        let window = host(pager)
        pager.set((0..<3).map { ZoomablePhoto(id: "\($0)", preview: image(800, 600)) }, index: 1)
        XCTAssertEqual(pager.currentIndex, 1)
        XCTAssertTrue(pager.pagingIsEnabled, "fitted: sideways swipes page")
        pager.setZoom(2)
        XCTAssertFalse(pager.pagingIsEnabled, "zoomed: sideways swipes pan, never page")
        pager.setZoom(1)
        XCTAssertTrue(pager.pagingIsEnabled, "back to fitted: paging again")
        _ = window
    }
}
#endif
