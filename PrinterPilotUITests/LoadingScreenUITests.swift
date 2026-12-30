import UIKit
import XCTest

/// THE GREEN STRIPE, on the real screens. `--mockhub-hang` keeps the hub from ever answering, so the Printers and Make tabs
/// stay in their loading state, which is the state in the user's photograph: a spinner, a white page, and one pale-green band
/// down the middle where the page colour only reached as far as the spinner. The page must be the page colour all the way to
/// both edges, and the same colour at the middle.
final class LoadingScreenUITests: XCTestCase {
    let app = XCUIApplication()

    override func setUpWithError() throws { continueAfterFailure = true }
    override func tearDownWithError() throws { app.terminate() }

    private func pixel(_ image: UIImage, x: Int, y: Int) -> (r: Int, g: Int, b: Int) {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(),
                            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        let i = (y * w + x) * 4
        return (Int(data[i]), Int(data[i + 1]), Int(data[i + 2]))
    }

    private func assertPageColourEdgeToEdge(_ what: String) {
        Thread.sleep(forTimeInterval: 1.5)
        let image = XCUIScreen.main.screenshot().image
        let w = image.cgImage!.width, h = image.cgImage!.height
        // Theme.bg in light mode is #F5FBF7 = (245, 251, 247). The white behind it is (255, 255, 255). Sample BELOW the
        // content. The loading state of Printers now carries a "Connecting to your hub" card and a blue "Manage printers"
        // button; the old probe row (h/2 - 150) landed on that button and read its blue, (105, 180, 255), as "not the page
        // colour". The stripe ran the full height of the screen, so two rows in the empty lower half catch it just as well:
        // above the tab bar, clear of the chat button on the right.
        for (rowLabel, y) in [("62% down", h * 62 / 100), ("72% down", h * 72 / 100)] {
            for (label, x) in [("left edge", 12), ("a quarter in", w / 4), ("middle", w / 2), ("right edge", w - 12)] {
                let p = pixel(image, x: x, y: y)
                XCTAssertTrue(abs(p.r - 245) <= 3 && abs(p.g - 251) <= 3 && abs(p.b - 247) <= 3,
                              "\(what), \(label), \(rowLabel): (\(p.r), \(p.g), \(p.b)) is not the page colour. A band of page colour with white either side is the green stripe.")
            }
        }
    }

    /// REVERT: `ppScreen()` back to `self.background(Theme.bg.ignoresSafeArea())`.
    func testPrintersAndMakeAreFullyPaintedWhileLoading() {
        app.launchArguments = ["--uitesting", "--reset-ui-state", "--mockhub", "--mockhub-hang", "-AppleInterfaceStyle", "Light"]
        app.launch()
        XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 15))
        assertPageColourEdgeToEdge("Printers while loading")
        app.tabBars.firstMatch.buttons["Make"].tap()
        assertPageColourEdgeToEdge("Make while loading")
    }
}
