#if DEBUG
import SwiftUI
import UIKit

/// UI TESTS ONLY: `--uitesting` with `PP_TEST_PHOTO_GALLERY=1` opens the real `SiteZoomGallery` (the full-screen,
/// paged photo viewer) over three made-up photos, so `ZoomablePhotoUITests` can pinch, double-tap, page and swipe it with no
/// network. Each photo has a small card copy (the preview) and a large copy (the full-resolution photo the viewer swaps in),
/// both put straight into `SiteImagePipeline`'s memory, as a finished download would.
struct SiteZoomGalleryTestHarness: ViewModifier {
    private static let requested = ProcessInfo.processInfo.arguments.contains("--uitesting")
        && ProcessInfo.processInfo.environment["PP_TEST_PHOTO_GALLERY"] == "1"
    @State private var open = false

    static let images: [SiteImage] = (1...3).map { SiteImage(url: "https://example.invalid/pp-test-photo-\($0).png") }

    func body(content: Content) -> some View {
        content
            .task {
                guard Self.requested else { return }
                Self.seed()
                open = true
            }
            // An OVERLAY, not a full-screen cover: a cover asked for at launch was dropped when the simulator came back
            // with another screen's state restored, and the test then waited for a viewer that never came.
            .overlay {
                if open {
                    SiteZoomGallery(images: Self.images, start: 0) { open = false }
                        .ignoresSafeArea()
                }
            }
    }

    private static func seed() {
        let colours: [UIColor] = [.systemTeal, .systemOrange, .systemPurple]
        for (i, img) in images.enumerated() {
            SiteImagePipeline.shared.store(picture(colours[i], number: i + 1, size: CGSize(width: 600, height: 450)),
                                           for: img.url, maxPixel: 1200)
            SiteImagePipeline.shared.store(picture(colours[i], number: i + 1, size: CGSize(width: 2400, height: 1800)),
                                           for: img.url, maxPixel: SiteZoomGallery.fullPixels)
        }
    }

    /// A photo with a grid and a big number, so a zoom and a page change are both visible in a screenshot.
    private static func picture(_ colour: UIColor, number: Int, size: CGSize) -> UIImage {
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        return UIGraphicsImageRenderer(size: size, format: format).image { ctx in
            colour.setFill()
            ctx.fill(CGRect(origin: .zero, size: size))
            UIColor.white.withAlphaComponent(0.5).setStroke()
            let step = size.width / 12
            for k in 0...12 {
                let x = CGFloat(k) * step
                ctx.cgContext.move(to: CGPoint(x: x, y: 0)); ctx.cgContext.addLine(to: CGPoint(x: x, y: size.height))
                let y = CGFloat(k) * step
                ctx.cgContext.move(to: CGPoint(x: 0, y: y)); ctx.cgContext.addLine(to: CGPoint(x: size.width, y: y))
            }
            ctx.cgContext.setLineWidth(size.width / 400)
            ctx.cgContext.strokePath()
            let text = "\(number)" as NSString
            let font = UIFont.boldSystemFont(ofSize: size.height / 3)
            let attrs: [NSAttributedString.Key: Any] = [.font: font, .foregroundColor: UIColor.white]
            let t = text.size(withAttributes: attrs)
            text.draw(at: CGPoint(x: (size.width - t.width) / 2, y: (size.height - t.height) / 2), withAttributes: attrs)
        }
    }
}
#endif
