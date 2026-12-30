import XCTest
import UIKit
@testable import PrinterPilot

/// The picture cache is the biggest single thing the app holds, so its limit is the app's memory budget for pictures.
/// These pin the limit, not the implementation.
final class ImageCacheBudgetTests: XCTestCase {

    /// A real bitmap of the given pixel size (scale 1, so points equal pixels). `UIGraphicsImageRenderer` would make a
    /// 3x image on a phone-scale screen and silently test a different size from the one named.
    private func picture(_ w: Int, _ h: Int) -> UIImage {
        let f = UIGraphicsImageRendererFormat(); f.scale = 1
        return UIGraphicsImageRenderer(size: CGSize(width: w, height: h), format: f).image { ctx in
            UIColor.orange.setFill(); ctx.fill(CGRect(x: 0, y: 0, width: w, height: h))
        }
    }

    func testTheCostOfAPictureIsItsDecodedPixelsNotItsPointSize() {
        // A recorded A1 frame: 1536 x 1080 x 4 bytes. MUTATION: cost `image.size.width * image.size.height` (points)
        // and a 3x picture reads a ninth of what it weighs.
        let f = UIGraphicsImageRendererFormat(); f.scale = 3
        let tripled = UIGraphicsImageRenderer(size: CGSize(width: 100, height: 100), format: f).image { _ in }
        XCTAssertEqual(ImageCache.cost(of: tripled), 300 * 300 * 4)
        XCTAssertEqual(ImageCache.cost(of: picture(1536, 1080)), 1536 * 1080 * 4)
    }

    func testScrubbingThroughManyFramesNeverHoldsMoreThanTheBudget() {
        // The measured failure: thirty lifts of the scrubber, one full frame cached for each. MUTATION: raise the
        // budget argument (or delete the eviction loop in `set`) and `totalBytes` climbs past it.
        let budget = 32 * 1024 * 1024
        let cache = ImageCache(budgetBytes: budget, purgesWhenBackgrounded: false)
        for i in 0..<30 {
            cache.set(picture(1536, 1080), for: "frame/\(i)")
            XCTAssertLessThanOrEqual(cache.totalBytes, budget, "after frame \(i)")
        }
        XCTAssertGreaterThan(cache.count, 0, "it still keeps some, or it is not a cache")
        XCTAssertLessThan(cache.count, 30, "thirty full frames cannot fit in 32 MB")
    }

    func testTheOldestPictureGoesFirstAndARecentlyUsedOneStays() {
        let one = ImageCache.cost(of: picture(512, 512))
        let cache = ImageCache(budgetBytes: one * 3, purgesWhenBackgrounded: false)
        cache.set(picture(512, 512), for: "a")
        cache.set(picture(512, 512), for: "b")
        cache.set(picture(512, 512), for: "c")
        _ = cache.image(for: "a")                       // a is now the most recent
        cache.set(picture(512, 512), for: "d")          // evicts the least recent: b
        XCTAssertNotNil(cache.image(for: "a"))
        XCTAssertNil(cache.image(for: "b"))
        XCTAssertNotNil(cache.image(for: "c"))
        XCTAssertNotNil(cache.image(for: "d"))
    }

    func testAPictureLargerThanTheWholeBudgetIsNotKeptAndEvictsNothing() {
        let cache = ImageCache(budgetBytes: 1_000_000, purgesWhenBackgrounded: false)
        cache.set(picture(100, 100), for: "small")
        cache.set(picture(1536, 1080), for: "huge")
        XCTAssertNil(cache.image(for: "huge"))
        XCTAssertNotNil(cache.image(for: "small"), "a picture that cannot fit must not push out the ones that do")
    }

    func testReplacingAKeyDoesNotCountItTwice() {
        let cache = ImageCache(budgetBytes: 10_000_000, purgesWhenBackgrounded: false)
        cache.set(picture(500, 500), for: "k")
        cache.set(picture(500, 500), for: "k")
        XCTAssertEqual(cache.totalBytes, 500 * 500 * 4)
        XCTAssertEqual(cache.count, 1)
    }

    func testSendingTheAppToTheBackgroundEmptiesIt() {
        // WHY: iOS weighs a suspended app by what it is still holding. MUTATION: pass `purgesWhenBackgrounded:
        // false` in the initialiser, or delete the observer loop.
        let cache = ImageCache(budgetBytes: 10_000_000, purgesWhenBackgrounded: true)
        cache.set(picture(500, 500), for: "k")
        NotificationCenter.default.post(name: UIApplication.didEnterBackgroundNotification, object: nil)
        XCTAssertEqual(cache.totalBytes, 0)
        XCTAssertNil(cache.image(for: "k"))
    }

    func testASystemMemoryWarningEmptiesIt() {
        let cache = ImageCache(budgetBytes: 10_000_000, purgesWhenBackgrounded: true)
        cache.set(picture(500, 500), for: "k")
        NotificationCenter.default.post(name: UIApplication.didReceiveMemoryWarningNotification, object: nil)
        XCTAssertEqual(cache.totalBytes, 0)
    }

    func testTheSharedCacheIsTheSmallOne() {
        // The number itself is the decision. MUTATION: put 96 MB back.
        XCTAssertEqual(ImageCache.shared.budgetBytes, 32 * 1024 * 1024)
        XCTAssertLessThanOrEqual(ImageCache.defaultBudgetBytes, 48 * 1024 * 1024)
    }
}
