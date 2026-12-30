import ImageIO
import SwiftUI
import UIKit

/// PICTURES FOR THE NATIVE SITE SCREENS: fetched from the site's own CDN (the hub does not proxy them, contract "Cache"),
/// kept on disk, decoded once at the size they are drawn, and held in memory, so a scrolled-back card never flickers.
///
///  * Disk: a dedicated `URLCache` of 300 MB in Caches/pp-site-images, used with `.returnCacheDataElseLoad`, so a picture
///    seen once is never fetched again while it is cached.
///  * Memory: an `NSCache` of DECODED, DOWNSAMPLED images keyed by address and pixel size. A 4000 px photo drawn in a 180 pt
///    card is decoded to ~540 px, not to 4000.
///  * One fetch per address at a time: a second asker waits for the first.
///  * `prefetch` warms both for the next page while the customer is still looking at this one.
///
/// It only ever loads `https` addresses on the internet; a hub token is never attached (these are not hub addresses).
final class SiteImagePipeline: @unchecked Sendable {
    static let shared = SiteImagePipeline()
    /// The pixel size a grid card is decoded at (a 2-column card is ~180 pt wide at 3x).
    static let cardPixels: CGFloat = 600

    private let session: URLSession
    private let memory = NSCache<NSString, UIImage>()
    private let lock = NSLock()
    private var inFlight: [String: Task<UIImage?, Never>] = [:]

    init(diskBytes: Int = 300 * 1024 * 1024) {
        let dir = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent("pp-site-images")
        let config = URLSessionConfiguration.default
        config.urlCache = URLCache(memoryCapacity: 16 * 1024 * 1024, diskCapacity: diskBytes, directory: dir)
        config.requestCachePolicy = .returnCacheDataElseLoad
        config.httpMaximumConnectionsPerHost = 6
        config.timeoutIntervalForRequest = 30
        session = URLSession(configuration: config)
        memory.totalCostLimit = 120 * 1024 * 1024
    }

    private static func key(_ url: String, _ px: CGFloat) -> NSString { "\(Int(px))|\(url)" as NSString }

    /// The decoded image if it is already in memory. Synchronous, so a view can draw it on its FIRST frame (no flicker).
    func cached(_ url: String, maxPixel: CGFloat) -> UIImage? { memory.object(forKey: Self.key(url, maxPixel)) }

    /// Puts a decoded picture in memory, as a finished download would. Tests use it to draw a real picture with no network.
    func store(_ image: UIImage, for url: String, maxPixel: CGFloat) {
        memory.setObject(image, forKey: Self.key(url, maxPixel), cost: Int(image.size.width * image.size.height * 4))
    }

    func image(_ url: String, maxPixel: CGFloat) async -> UIImage? {
        if let hit = cached(url, maxPixel: maxPixel) { return hit }
        let k = Self.key(url, maxPixel) as String
        lock.lock()
        if let running = inFlight[k] { lock.unlock(); return await running.value }
        let task = Task<UIImage?, Never>.detached(priority: .userInitiated) { [session, memory] in
            guard let u = URL(string: url), u.scheme == "https" else { return nil }
            guard let (data, resp) = try? await session.data(from: u),
                  ((resp as? HTTPURLResponse)?.statusCode ?? 200) < 400,
                  let img = Self.downsample(data, maxPixel: maxPixel) else { return nil }
            let cost = Int(img.size.width * img.size.height * img.scale * img.scale * 4)
            memory.setObject(img, forKey: Self.key(url, maxPixel), cost: cost)
            return img
        }
        inFlight[k] = task
        lock.unlock()
        let img = await task.value
        lock.lock(); inFlight[k] = nil; lock.unlock()
        return img
    }

    /// Warms the cache for pictures about to be shown. Low priority; never blocks anything.
    func prefetch(_ urls: [String], maxPixel: CGFloat) {
        for u in urls where cached(u, maxPixel: maxPixel) == nil {
            Task.detached(priority: .utility) { [weak self] in _ = await self?.image(u, maxPixel: maxPixel) }
        }
    }

    /// ImageIO thumbnailing: decodes straight to the target size, never the full bitmap.
    static func downsample(_ data: Data, maxPixel: CGFloat) -> UIImage? {
        let opts = [kCGImageSourceShouldCache: false] as CFDictionary
        guard let src = CGImageSourceCreateWithData(data as CFData, opts) else { return nil }
        let thumb: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true,
                                      kCGImageSourceShouldCacheImmediately: true,
                                      kCGImageSourceCreateThumbnailWithTransform: true,
                                      kCGImageSourceThumbnailMaxPixelSize: max(1, maxPixel)]
        guard let cg = CGImageSourceCreateThumbnailAtIndex(src, 0, thumb as CFDictionary) else { return nil }
        return UIImage(cgImage: cg)
    }
}

/// A site picture. Draws the cached image on its first frame when there is one; otherwise a quiet shimmer until it arrives,
/// and a plain tile (never a broken-image glyph) if it cannot be had.
struct SiteImageView: View {
    let url: String?
    var maxPixel: CGFloat = SiteImagePipeline.cardPixels
    var contentMode: ContentMode = .fill
    /// Tapping the picture opens it full screen, zoomable (MakerWorld and Printables images).
    var opens = true
    @State private var image: UIImage?
    @State private var failed = false

    init(url: String?, maxPixel: CGFloat = SiteImagePipeline.cardPixels, contentMode: ContentMode = .fill, opens: Bool = true) {
        self.url = url
        self.maxPixel = maxPixel
        self.contentMode = contentMode
        self.opens = opens
        _image = State(initialValue: url.flatMap { SiteImagePipeline.shared.cached($0, maxPixel: maxPixel) })
    }

    /// The picture is an OVERLAY on a clear tile that takes exactly the space it is offered. Drawn directly, a `.fill` picture
    /// reports its own width to whoever lays it out, and a wide photo in a description widened the whole model page past the
    /// screen (seen on the live hub, MakerWorld 3434954: the title cut off at the left).
    var body: some View {
        Color.clear.overlay { picture }.clipped()
            .modifier(OpensSiteImage(enabled: opens, image: image, url: url))
    }

    @ViewBuilder private var picture: some View {
        ZStack {
            if let image {
                Image(uiImage: image).resizable().aspectRatio(contentMode: contentMode)
            } else if failed || url == nil {
                Theme.chartSurface.overlay(LineIcon(name: .layers, size: 22, stroke: 1.6, color: Theme.muted.opacity(0.6)))
            } else {
                Shimmer()
            }
        }
        .clipped()
        .task(id: url) {
            guard let url else { return }
            if let hit = SiteImagePipeline.shared.cached(url, maxPixel: maxPixel) { image = hit; return }
            let got = await SiteImagePipeline.shared.image(url, maxPixel: maxPixel)
            if let got { withAnimation(.easeOut(duration: 0.15)) { image = got } } else { failed = true }
        }
    }
}

private struct OpensSiteImage: ViewModifier {
    let enabled: Bool
    let image: UIImage?
    let url: String?
    func body(content: Content) -> some View {
        if enabled {
            content.opensFullScreen(image: image, reload: { @MainActor in
                guard let url else { return nil }
                return await SiteImagePipeline.shared.image(url, maxPixel: 2400)
            })
        } else {
            content
        }
    }
}

/// The loading placeholder: a soft band moving across a tile.
struct Shimmer: View {
    @State private var phase: CGFloat = -1
    var body: some View {
        GeometryReader { g in
            Theme.chartSurface.overlay(
                LinearGradient(colors: [.clear, Color.white.opacity(0.45), .clear], startPoint: .leading, endPoint: .trailing)
                    .frame(width: g.size.width * 0.6)
                    .offset(x: phase * g.size.width)
            )
        }
        .onAppear { withAnimation(.linear(duration: 1.1).repeatForever(autoreverses: false)) { phase = 1.4 } }
        .accessibilityHidden(true)
    }
}
