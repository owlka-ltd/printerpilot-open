import SwiftUI
import UIKit
import XCTest
@testable import ClaudeTabUI
@testable import PrinterPilot

/// THE WORD "CLOSE" ON THE GLASS PILL IS THE PRODUCT'S STRONG COLOUR. The reference app's is pink; PrinterPilot's is blue #0A84FF;
/// another app's is a green that reads on the grey pill. The pill itself is unchanged.
///
/// Read off rendered pixels over a bright and a dark photo, in light and dark mode: the viewer is hosted in a real window
/// and the top strip is searched for ink of the brand colour. A "Close" in the system ink (the old behaviour) has none.
/// Every render is written to /tmp/close_text/printerpilot/ for a human to look at.
///
/// MUTANTS: drop `ink:` from `AppViewerCloseButton` (the word turns black or white) -> red; drop `viewerCloseInk` from
/// `PPChatTheme` -> the chat viewer test goes red; drop `ink:` from `PictureViewer` -> the picture viewer tests go red.
@MainActor
final class ViewerClosePillTests: XCTestCase {
    private let size = CGSize(width: 390, height: 700)
    private static let blue = (r: 10, g: 132, b: 255)          // Theme.markStrongHex #0A84FF
    private static let green = (r: 22, g: 138, b: 60)           // Another app's viewer-Close green, light: #168A3C
    private static let greenDark = (r: 75, g: 214, b: 107)      // and dark: #4BD66B

    private func solid(_ colour: UIColor) -> UIImage {
        let f = UIGraphicsImageRendererFormat(); f.scale = 1; f.opaque = true
        return UIGraphicsImageRenderer(size: size, format: f).image { c in colour.setFill(); c.fill(CGRect(origin: .zero, size: size)) }
    }

    private func render<V: View>(_ content: V, style: UIUserInterfaceStyle, name: String) async -> UIImage {
        let host = UIHostingController(rootView: content)
        host.overrideUserInterfaceStyle = style
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.overrideUserInterfaceStyle = style
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        try? await Task.sleep(nanoseconds: 900_000_000)
        host.view.layoutIfNeeded()
        // A first frame can come back blank (seen once, PictureViewer over a dark photo in dark mode): draw twice, keep the second.
        _ = UIGraphicsImageRenderer(size: size).image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
        try? await Task.sleep(nanoseconds: 600_000_000)
        let image = UIGraphicsImageRenderer(size: size).image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
        let dir = "/tmp/close_text/printerpilot"
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
        window.isHidden = true
        return image
    }

    /// How many pixels in the top strip are within `tol` of `ink` (sum of channel differences).
    private func inkPixels(_ image: UIImage, _ ink: (r: Int, g: Int, b: Int), tol: Int = 70) -> Int {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        let scale = Int(image.scale)
        var n = 0
        for y in 0..<min(h, 120 * scale) { for x in 0..<w {
            let i = (y * w + x) * 4
            if abs(Int(data[i]) - ink.r) + abs(Int(data[i + 1]) - ink.g) + abs(Int(data[i + 2]) - ink.b) < tol { n += 1 }
        } }
        return n
    }

    private func model() -> AppModel {
        AppModel(settings: HubSettings(), arguments: ["--mockhub"], pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                 identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
    }

    private let grounds: [(UIColor, String)] = [(.white, "bright"), (.black, "dark")]
    private let styles: [(UIUserInterfaceStyle, String)] = [(.light, "light"), (.dark, "dark")]

    /// PrinterPilot's own picture viewer (printer camera, chat pictures, files).
    func testPictureViewerCloseIsPrinterPilotBlue() async {
        for (ground, g) in grounds { for (style, s) in styles {
            let image = await render(PictureViewer(title: nil, initial: solid(ground), onClose: {}).environmentObject(model()),
                                     style: style, name: "picture-viewer-\(g)-photo-\(s)")
            let n = inkPixels(image, Self.blue)
            print("[close] picture-viewer \(g) \(s) ink=\(n)")
            XCTAssertGreaterThan(n, 25, "PictureViewer over a \(g) photo, \(s) mode: the word Close is not PrinterPilot blue")
        } }
    }

    /// The shared chat viewer (ClaudeTabUI), with PrinterPilot's theme.
    func testChatPictureViewerCloseIsPrinterPilotBlue() async {
        for (ground, g) in grounds { for (style, s) in styles {
            let view = ChatPictureViewer(image: solid(ground), label: "photo", onClose: {})
                .environment(\.claudeTabTheme, PPChatTheme.theme)
            let image = await render(view, style: style, name: "chat-viewer-\(g)-photo-\(s)")
            let n = inkPixels(image, Self.blue)
            print("[close] chat-viewer \(g) \(s) ink=\(n)")
            XCTAssertGreaterThan(n, 25, "ChatPictureViewer over a \(g) photo, \(s) mode: the word Close is not PrinterPilot blue")
        } }
    }

    /// With no brand ink the word falls back to the system ink, which is NOT blue: this is what makes the tests above able to fail.
    func testWithoutAnInkTheWordIsNotBlue() async {
        let image = await render(ZStack(alignment: .topTrailing) { Color.white; AppViewerCloseButton {} },
                                 style: .light, name: "no-ink-control")
        XCTAssertLessThan(inkPixels(image, Self.blue), 5)
    }

    /// Another app's photo viewer, composed as another app composes it (a photo backdrop, the pill top right, dark scheme forced), with
    /// another app's green. Another app itself is not built here; its own viewer passes `Theme.viewerCloseInk`, which is these values.
    func testSampleAppGreenReadsOnThePill() async {
        for (ground, g) in grounds { for (style, s) in styles {
            let dark = style == .dark
            let ink = Color(UIColor { $0.userInterfaceStyle == .dark ? UIColor(red: 75 / 255, green: 214 / 255, blue: 107 / 255, alpha: 1)
                                                                       : UIColor(red: 22 / 255, green: 138 / 255, blue: 60 / 255, alpha: 1) })
            let view = ZStack(alignment: .topTrailing) {
                Color(ground).ignoresSafeArea()
                AppViewerCloseButton(ink: ink) {}.padding(.horizontal, 10).padding(.top, 4)
            }
            let image = await render(view, style: style, name: "sampleapp-viewer-\(g)-photo-\(s)")
            let n = inkPixels(image, dark ? Self.greenDark : Self.green)
            print("[close] sampleapp \(g) \(s) ink=\(n)")
            XCTAssertGreaterThan(n, 25, "Sample App green over a \(g) photo, \(s) mode")
        } }
    }
}
