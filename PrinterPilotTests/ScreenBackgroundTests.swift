import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// THE GREEN STRIPE. While a screen was loading, the page was white with one pale-green band down the middle, as wide as the
/// spinner. Reproduced on `main` on the Printers and Make tabs with `--mockhub-hang`, which keeps the hub from ever answering
/// so the loading state stays on screen.
///
/// Cause: `ppScreen()` painted the page colour as a `.background` of the screen's content. A background is only as
/// big as the view it sits behind, and while loading that view is a spinner. So the colour (`Theme.bg`, a pale green)
/// covered the spinner's column and nothing else; the window behind it is white.
///
/// These host real views in a real window and read pixels, which is weaker than a phone but is the same thing
/// the photograph shows. They FAIL on the unfixed `ppScreen()` and pass once it claims the whole screen first.
@MainActor
final class ScreenBackgroundTests: XCTestCase {
    private let size = CGSize(width: 390, height: 844)

    private func render<V: View>(_ name: String, _ content: V) -> UIImage {
        let host = UIHostingController(rootView: content)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.backgroundColor = .white
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.4))
        let image = UIGraphicsImageRenderer(size: size).image { _ in
            window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
        }
        window.isHidden = true
        return image
    }

    private func pixel(_ image: UIImage, _ x: Int, _ y: Int) -> (r: Int, g: Int, b: Int) {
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

    /// Theme.bg in light mode is #F5FBF7 = (245, 251, 247). The window behind is white (255, 255, 255): the gap
    /// between those two is the whole bug, so the tolerance is tight.
    private func assertPaintsPageColour(_ image: UIImage, _ what: String, file: StaticString = #filePath, line: UInt = #line) {
        let scale = Int(image.scale)
        for (label, x) in [("left edge", 4), ("quarter", 97), ("right edge", 385)] {
            for y in [150, 420, 800] {
                let p = pixel(image, x * scale, y * scale)
                XCTAssertTrue(abs(p.r - 245) <= 3 && abs(p.g - 251) <= 3 && abs(p.b - 247) <= 3,
                              "\(what): \(label) at y=\(y) is (\(p.r), \(p.g), \(p.b)), not the page colour",
                              file: file, line: line)
            }
        }
    }

    /// The shape of the Printers tab while loading: a spinner in a scroll view, as `PrintersView.fleet` builds it.
    /// MUTANT: `ppScreen()` back to `self.background(Theme.bg.ignoresSafeArea())` (today's code).
    func testALoadingSpinnerInAScrollViewGetsAFullWidthPageColour() {
        let img = render("bg-scroll-loading", NavigationStack {
            ScrollView {
                VStack(spacing: 14) { ProgressView().padding(.top, 60) }
                    .padding(.horizontal, Theme.pad)
                    .padding(.bottom, 24)
            }
            .refreshable { }
            .ppScreen()
        })
        assertPaintsPageColour(img, "spinner in a scroll view")
    }

    /// The shape of the Make tab while loading.
    /// MUTANT: same as above.
    func testTheMakeTabsLoadingShapeGetsAFullWidthPageColour() {
        let img = render("bg-make-loading", NavigationStack {
            ScrollView {
                VStack(spacing: 10) { ProgressView().padding(.top, 60) }
                    .padding(.horizontal, Theme.pad)
                    .padding(.bottom, 24)
            }
            .ppScreen()
        })
        assertPaintsPageColour(img, "Make tab loading")
    }

    /// A bare small view with no scroll view at all: any narrow content, not only a spinner.
    /// MUTANT: same as above.
    func testAnyNarrowContentGetsAFullWidthPageColour() {
        assertPaintsPageColour(render("bg-narrow", ProgressView().padding(.top, 60).ppScreen()), "bare spinner")
        assertPaintsPageColour(render("bg-text", Text("Nothing here").ppScreen()), "a short line of text")
    }

    /// A sanity check, NOT a mutation-pinned test: tall content still reaches the bottom edge after the frame was
    /// added. No mutant of `ppScreen()` turns this red (a fixed-height frame would still show red at the bottom), so
    /// it claims nothing about scrolling itself; the real scroll behaviour is pinned by the UI test
    /// `testPrintersScrolls`, which swipes a loaded Printers tab.
    func testAScrollViewStillScrollsAfterTheFix() {
        let img = render("bg-scroll-tall", ScrollView {
            VStack(spacing: 0) { ForEach(0..<60) { _ in Color.red.frame(height: 40) } }
        }.ppScreen())
        let scale = Int(img.scale)
        let p = pixel(img, 200 * scale, 800 * scale)
        XCTAssertTrue(p.r > 200 && p.g < 80 && p.b < 80, "tall content fills to the bottom edge: (\(p.r), \(p.g), \(p.b))")
    }
}
