// ZOOMABLE PHOTOS: the ONE pinch-to-zoom photo engine for every full-screen photo in the user's iPhone apps (on another app's
// class-photo viewer).
//
// What it does, for every app that shows a photo full screen:
//   * pinch from 1x (the photo fitted to the screen) to 5x, anchored where the fingers are (UIScrollView zoom, so it runs on
//     the render server at the display's frame rate, not through SwiftUI state on every frame);
//   * double-tap zooms in to 2.5x on the point tapped, and double-tap again goes back to 1x;
//   * drag pans while zoomed;
//   * swipe sideways between photos ONLY at 1x: a zoomed photo pans instead of paging (the pager's scrolling is switched off
//     while the photo on show is zoomed);
//   * swipe down closes, only at 1x (the host decides what closing means: `onPull` reports the drag, `ZoomablePhotoMath.dismisses`
//     says whether it was far enough);
//   * the full-resolution photo: each photo shows its `preview` at once and loads `loadFull` while it is on show (and the photos
//     either side of it), swapping it in without moving the zoom or the point being looked at. Photos two or more away drop
//     back to their preview, so a long album never holds every full-size photo in memory.
//
// This file depends on nothing but UIKit and SwiftUI and builds on iOS 17 in Swift 5 or 6 mode, ON PURPOSE: the reference app's
// iPhone app cannot depend on this repo, so it carries a verbatim copy of this file, checked
// byte-for-byte against this one by `scripts/check_zoomable_photos_copy.sh` in the reference app repo. Change this file, then copy
// it there. The SwiftUI chrome (Close, caption) lives next to it in `PhotoViewerScreen.swift` for the apps that use AppDesign.
//
// UI tests read the zoom from the photo's accessibility value ("zoom 1.0x", "zoom 2.5x") and the page from the page dots
// ("page 2 of 5", the system's own wording).
//
// THREAT MODEL: ordinary use. Nothing here resists anything but accident.
import CoreGraphics
import Foundation

/// The numbers behind the gestures, pure so a test can pin them. Zoom here is RELATIVE to the fitted photo: 1 is fitted.
public enum ZoomablePhotoMath {
    /// The furthest a pinch goes.
    public static let maximumZoom: CGFloat = 5
    /// Where a double-tap goes.
    public static let doubleTapZoom: CGFloat = 2.5
    /// How far down a swipe must go to close.
    public static let dismissDistance: CGFloat = 110

    /// At (or within a hair of) the fitted photo. Paging and swipe-down only happen here.
    public static func isAtFit(_ zoom: CGFloat) -> Bool { zoom <= 1.02 }

    /// The zoom a double-tap goes to: in to 2.5x from fitted, else back to fitted.
    public static func doubleTapTarget(from zoom: CGFloat) -> CGFloat { isAtFit(zoom) ? doubleTapZoom : 1 }

    /// A swipe down closes the viewer: from the fitted photo, far enough down.
    public static func dismisses(translationY: CGFloat, zoom: CGFloat) -> Bool {
        isAtFit(zoom) && translationY > dismissDistance
    }

    /// Paging is allowed only while the photo on show is fitted.
    public static func pagingEnabled(zoom: CGFloat) -> Bool { isAtFit(zoom) }

    /// Which photos keep their full-resolution copy: the one on show and one either side.
    public static func keepsFull(page: Int, current: Int) -> Bool { abs(page - current) <= 1 }

    /// The page a horizontal offset is on.
    public static func page(offsetX: CGFloat, width: CGFloat, count: Int) -> Int {
        guard width > 0, count > 0 else { return 0 }
        return min(max(Int((offsetX / width).rounded()), 0), count - 1)
    }

    /// The text UI tests and VoiceOver read for a zoom.
    public static func zoomValue(_ zoom: CGFloat) -> String { String(format: "zoom %.1fx", Double(zoom)) }
}

#if canImport(UIKit)
import SwiftUI
import UIKit

/// One photo in a zoomable viewer.
public struct ZoomablePhoto: Identifiable {
    public let id: String
    /// Shown at once: a thumbnail, a cached copy, or the photo itself. Nil shows a spinner until `loadFull` answers.
    public var preview: UIImage?
    /// The full-resolution photo, fetched while this photo (or one either side of it) is on show. Nil: `preview` is all there is.
    public var loadFull: (@MainActor () async -> UIImage?)?
    /// Read out by VoiceOver, and shown by the screens that show captions.
    public var caption: String?

    public init(id: String, preview: UIImage?, caption: String? = nil, loadFull: (@MainActor () async -> UIImage?)? = nil) {
        self.id = id
        self.preview = preview
        self.caption = caption
        self.loadFull = loadFull
    }
}

// MARK: - One zoomable photo

/// The photo itself: an image view that reports its zoom as its accessibility value.
final class ZoomablePhotoImageView: UIImageView {
    weak var zoomer: ZoomablePhotoPage?
    override var accessibilityValue: String? {
        get { ZoomablePhotoMath.zoomValue(zoomer?.relativeZoom ?? 1) }
        set { }
    }
}

/// One photo you can pinch, double-tap and pan, centred, re-fitted when the phone turns.
final class ZoomablePhotoPage: UIScrollView, UIScrollViewDelegate {
    let imageView = ZoomablePhotoImageView()
    private let spinner = UIActivityIndicatorView(style: .medium)
    var onZoomChange: ((CGFloat) -> Void)?
    private var fittedFor: CGSize = .zero
    private var imageSize: CGSize = .zero
    /// Set by a swap that must keep the zoom: (relative zoom, the point looked at as a fraction of the photo).
    private var pendingRestore: (zoom: CGFloat, anchor: CGPoint)?

    /// The zoom relative to the fitted photo: 1 is fitted.
    var relativeZoom: CGFloat { minimumZoomScale > 0 ? zoomScale / minimumZoomScale : 1 }

    override init(frame: CGRect) {
        super.init(frame: frame)
        delegate = self
        showsHorizontalScrollIndicator = false
        showsVerticalScrollIndicator = false
        contentInsetAdjustmentBehavior = .never
        bouncesZoom = true
        decelerationRate = .fast
        backgroundColor = .clear
        imageView.contentMode = .scaleAspectFit
        imageView.zoomer = self
        imageView.isAccessibilityElement = true
        imageView.accessibilityTraits = .image
        imageView.accessibilityLabel = "Photo"
        addSubview(imageView)
        spinner.color = .white
        spinner.hidesWhenStopped = true
        addSubview(spinner)
        let double = UITapGestureRecognizer(target: self, action: #selector(doubleTapped(_:)))
        double.numberOfTapsRequired = 2
        addGestureRecognizer(double)
    }
    required init?(coder: NSCoder) { fatalError("not used") }

    var hasImage: Bool { imageView.image != nil }

    /// Show a photo. A swap while zoomed (the full-resolution copy arriving, a new camera frame) keeps the zoom and the point
    /// being looked at, so the photo sharpens in place instead of jumping back to fitted.
    func show(_ image: UIImage?) {
        guard let image, image.size.width > 0, image.size.height > 0 else {
            if imageView.image != nil { imageView.image = nil; imageSize = .zero }
            spinner.startAnimating()
            return
        }
        guard image !== imageView.image else { return }
        spinner.stopAnimating()
        if imageView.image != nil, image.size == imageSize {     // same shape: swap the pixels, keep everything else
            imageView.image = image
            return
        }
        if imageView.image != nil, !ZoomablePhotoMath.isAtFit(relativeZoom), contentSize.width > 0, contentSize.height > 0 {
            let centre = CGPoint(x: contentOffset.x + bounds.width / 2, y: contentOffset.y + bounds.height / 2)
            pendingRestore = (relativeZoom, CGPoint(x: centre.x / contentSize.width, y: centre.y / contentSize.height))
        } else {
            pendingRestore = nil
        }
        // Back to a 1:1 transform before the new photo's frame is set (setting zoomScale is what resets the transform).
        minimumZoomScale = 1
        maximumZoomScale = 1
        zoomScale = 1
        imageView.image = image
        imageSize = image.size
        imageView.frame = CGRect(origin: .zero, size: imageSize)
        contentSize = imageSize
        fittedFor = .zero
        setNeedsLayout()
        layoutIfNeeded()
    }

    /// Back to the fitted photo (a photo paged away from forgets its zoom, as in Photos).
    func resetZoom(animated: Bool) {
        guard hasImage, !ZoomablePhotoMath.isAtFit(relativeZoom) else { return }
        setZoomScale(minimumZoomScale, animated: animated)
    }

    /// Zoom to a relative zoom about a point in this view's coordinates (used by double-tap).
    func zoom(to relative: CGFloat, at pointInImage: CGPoint, animated: Bool) {
        let target = minimumZoomScale * relative
        if ZoomablePhotoMath.isAtFit(relative) { setZoomScale(minimumZoomScale, animated: animated); return }
        let w = bounds.width / target, h = bounds.height / target
        zoom(to: CGRect(x: pointInImage.x - w / 2, y: pointInImage.y - h / 2, width: w, height: h), animated: animated)
    }

    private var fitScale: CGFloat {
        guard imageSize.width > 0, imageSize.height > 0, bounds.width > 0, bounds.height > 0 else { return 1 }
        return min(bounds.width / imageSize.width, bounds.height / imageSize.height)
    }

    override func layoutSubviews() {
        super.layoutSubviews()
        spinner.center = CGPoint(x: contentOffset.x + bounds.width / 2, y: contentOffset.y + bounds.height / 2)
        guard imageSize != .zero, bounds.size != .zero else { return }
        if fittedFor != bounds.size {                  // first layout, a new photo, or the phone turned: fit again
            let wasZoom = fittedFor == .zero ? nil : relativeZoom
            fittedFor = bounds.size
            let fit = fitScale
            minimumZoomScale = fit
            maximumZoomScale = fit * ZoomablePhotoMath.maximumZoom
            if let restore = pendingRestore {
                pendingRestore = nil
                zoomScale = fit * min(max(restore.zoom, 1), ZoomablePhotoMath.maximumZoom)
                centreInsets()
                let x = restore.anchor.x * contentSize.width - bounds.width / 2
                let y = restore.anchor.y * contentSize.height - bounds.height / 2
                contentOffset = clampedOffset(CGPoint(x: x, y: y))
            } else {
                // A turn of the phone keeps a zoomed photo zoomed by the same amount; anything else starts fitted.
                zoomScale = fit * min(max(wasZoom ?? 1, 1), ZoomablePhotoMath.maximumZoom)
            }
            onZoomChange?(relativeZoom)
        }
        centreInsets()
    }

    /// Centre a photo smaller than the screen with insets (not by moving the image view, which fights the zoom).
    private func centreInsets() {
        let x = max(0, (bounds.width - contentSize.width) / 2)
        let y = max(0, (bounds.height - contentSize.height) / 2)
        let insets = UIEdgeInsets(top: y, left: x, bottom: y, right: x)
        if contentInset != insets { contentInset = insets }
    }

    private func clampedOffset(_ p: CGPoint) -> CGPoint {
        let minX = -contentInset.left, minY = -contentInset.top
        let maxX = max(minX, contentSize.width + contentInset.right - bounds.width)
        let maxY = max(minY, contentSize.height + contentInset.bottom - bounds.height)
        return CGPoint(x: min(max(p.x, minX), maxX), y: min(max(p.y, minY), maxY))
    }

    func viewForZooming(in scrollView: UIScrollView) -> UIView? { imageView }

    func scrollViewDidZoom(_ scrollView: UIScrollView) {
        centreInsets()
        onZoomChange?(relativeZoom)
    }

    func scrollViewDidEndZooming(_ scrollView: UIScrollView, with view: UIView?, atScale scale: CGFloat) {
        onZoomChange?(relativeZoom)
    }

    @objc private func doubleTapped(_ g: UITapGestureRecognizer) {
        guard hasImage else { return }
        zoom(to: ZoomablePhotoMath.doubleTapTarget(from: relativeZoom), at: g.location(in: imageView), animated: true)
    }
}

// MARK: - The pager

/// Photos side by side, one screen each. Paging is switched off while the photo on show is zoomed, so a zoomed photo pans.
public final class ZoomablePhotoPagerView: UIView, UIScrollViewDelegate, UIGestureRecognizerDelegate {
    private let pager = UIScrollView()
    private let dots = UIPageControl()
    private var pages: [ZoomablePhotoPage] = []
    private var photos: [ZoomablePhoto] = []
    private var fullImages: [String: UIImage] = [:]
    private var loading: [String: Task<Void, Never>] = [:]
    /// Photos whose full-resolution load came back empty (offline): not asked again until the album changes, so a viewer
    /// that re-renders on every frame of a drag does not send a fetch per frame.
    private var failedFull: Set<String> = []
    private var laidOutWidth: CGFloat = 0
    private var settingOffset = false

    public private(set) var currentIndex = 0
    public var onPageChange: ((Int) -> Void)?
    public var onZoomChange: ((CGFloat) -> Void)?
    /// Whether the photo on show is fitted, reported only when that CHANGES (so a pinch does not re-render SwiftUI every frame).
    public var onFitChange: ((Bool) -> Void)?
    private var reportedFit = true
    /// The swipe down from a fitted photo: (distance down, finished).
    public var onPull: ((CGFloat, Bool) -> Void)?
    public var imageIdentifier = "zoomablePhoto" { didSet { pages.forEach { $0.imageView.accessibilityIdentifier = imageIdentifier } } }
    public var showsPageDots = true { didSet { updateDots() } }

    /// The pixel size of the photo a page is showing (tests: did the full-resolution copy arrive?).
    func shownImageSize(at index: Int) -> CGSize? { pages.indices.contains(index) ? pages[index].imageView.image?.size : nil }
    /// Whether sideways swipes page right now (tests: off while zoomed).
    var pagingIsEnabled: Bool { pager.isScrollEnabled }
    /// Zoom the photo on show (tests, and a host that wants to open zoomed).
    func setZoom(_ relative: CGFloat) {
        guard pages.indices.contains(currentIndex) else { return }
        let page = pages[currentIndex]
        page.zoom(to: relative, at: CGPoint(x: page.imageView.bounds.midX, y: page.imageView.bounds.midY), animated: false)
    }

    /// The zoom of the photo on show, relative to fitted.
    public var currentZoom: CGFloat { pages.indices.contains(currentIndex) ? pages[currentIndex].relativeZoom : 1 }

    override public init(frame: CGRect) {
        super.init(frame: frame)
        backgroundColor = .clear
        pager.isPagingEnabled = true
        pager.showsHorizontalScrollIndicator = false
        pager.showsVerticalScrollIndicator = false
        pager.contentInsetAdjustmentBehavior = .never
        pager.alwaysBounceVertical = false
        pager.delegate = self
        pager.accessibilityIdentifier = "zoomablePhotoPager"
        addSubview(pager)
        dots.hidesForSinglePage = true
        dots.accessibilityIdentifier = "zoomablePhotoPageDots"
        dots.addTarget(self, action: #selector(dotsChanged), for: .valueChanged)
        addSubview(dots)
        let pull = UIPanGestureRecognizer(target: self, action: #selector(pulled(_:)))
        pull.delegate = self
        addGestureRecognizer(pull)
    }
    required init?(coder: NSCoder) { fatalError("not used") }

    deinit {
        for task in loading.values { task.cancel() }
    }

    /// Show these photos, starting on `index`. Called again with the same ids, it only refreshes previews (a live frame).
    public func set(_ newPhotos: [ZoomablePhoto], index: Int) {
        if newPhotos.map(\.id) != photos.map(\.id) {
            for task in loading.values { task.cancel() }
            loading = [:]
            fullImages = [:]
            failedFull = []
            pages.forEach { $0.removeFromSuperview() }
            photos = newPhotos
            pages = newPhotos.map { _ in
                let page = ZoomablePhotoPage()
                page.imageView.accessibilityIdentifier = imageIdentifier
                page.onZoomChange = { [weak self, weak page] zoom in
                    guard let self, let page, self.pages.firstIndex(of: page) == self.currentIndex else { return }
                    self.pager.isScrollEnabled = ZoomablePhotoMath.pagingEnabled(zoom: zoom)
                    self.onZoomChange?(zoom)
                    self.reportFit(zoom)
                }
                pager.addSubview(page)
                return page
            }
            currentIndex = min(max(index, 0), max(newPhotos.count - 1, 0))
            laidOutWidth = 0
            updateDots()
            setNeedsLayout()
            layoutIfNeeded()
            refreshImages()
            return
        }
        photos = newPhotos
        if index != currentIndex, newPhotos.indices.contains(index) { scroll(to: index, animated: false) }
        refreshImages()
    }

    public func scroll(to index: Int, animated: Bool) {
        guard pages.indices.contains(index), bounds.width > 0 else { return }
        settingOffset = !animated
        pager.setContentOffset(CGPoint(x: CGFloat(index) * bounds.width, y: 0), animated: animated)
        settingOffset = false
        if !animated { pageSettled(index) }
    }

    override public func layoutSubviews() {
        super.layoutSubviews()
        pager.frame = bounds
        let w = bounds.width, h = bounds.height
        for (i, page) in pages.enumerated() {
            let frame = CGRect(x: CGFloat(i) * w, y: 0, width: w, height: h)
            if page.frame != frame { page.frame = frame }
        }
        pager.contentSize = CGSize(width: w * CGFloat(pages.count), height: h)
        if laidOutWidth != w {                       // first layout, or the phone turned: stay on the same photo
            laidOutWidth = w
            settingOffset = true
            pager.contentOffset = CGPoint(x: CGFloat(currentIndex) * w, y: 0)
            settingOffset = false
        }
        let size = dots.sizeThatFits(bounds.size)
        dots.frame = CGRect(x: (w - size.width) / 2, y: h - safeAreaInsets.bottom - size.height - 4,
                            width: size.width, height: size.height)
        updateAccessibilityExposure()
    }

    // Paging: the page on show is whichever the scroll settles on.
    public func scrollViewDidScroll(_ scrollView: UIScrollView) {
        guard scrollView === pager, !settingOffset, bounds.width > 0 else { return }
        let page = ZoomablePhotoMath.page(offsetX: pager.contentOffset.x, width: bounds.width, count: pages.count)
        if page != currentIndex { pageSettled(page) }
    }

    private func pageSettled(_ index: Int) {
        let changed = index != currentIndex
        currentIndex = index
        for (i, page) in pages.enumerated() where i != index { page.resetZoom(animated: false) }
        pager.isScrollEnabled = ZoomablePhotoMath.pagingEnabled(zoom: currentZoom)
        dots.currentPage = index
        updateAccessibilityExposure()
        refreshImages()
        if changed {
            onPageChange?(index)
            onZoomChange?(currentZoom)
            reportFit(currentZoom)
        }
    }

    private func reportFit(_ zoom: CGFloat) {
        let fit = ZoomablePhotoMath.isAtFit(zoom)
        guard fit != reportedFit else { return }
        reportedFit = fit
        onFitChange?(fit)
    }

    @objc private func dotsChanged() { scroll(to: dots.currentPage, animated: true) }

    private func updateDots() {
        dots.numberOfPages = pages.count
        dots.currentPage = currentIndex
        dots.isHidden = !showsPageDots || pages.count < 2
    }

    /// Only the photo on show is reachable by VoiceOver and UI tests (the others are off screen).
    private func updateAccessibilityExposure() {
        for (i, page) in pages.enumerated() { page.accessibilityElementsHidden = i != currentIndex }
    }

    /// Each photo shows its full-resolution copy when it has one and is near, else its preview; near photos fetch theirs.
    private func refreshImages() {
        for (i, photo) in photos.enumerated() where pages.indices.contains(i) {
            let page = pages[i]
            page.imageView.accessibilityLabel = photo.caption.flatMap { $0.isEmpty ? nil : $0 } ?? "Photo"
            let near = ZoomablePhotoMath.keepsFull(page: i, current: currentIndex)
            if !near {
                fullImages[photo.id] = nil
                loading[photo.id]?.cancel()
                loading[photo.id] = nil
            }
            page.show(fullImages[photo.id] ?? photo.preview)     // a no-op when it is already the one on show
            if near, fullImages[photo.id] == nil, loading[photo.id] == nil, !failedFull.contains(photo.id),
               let load = photo.loadFull {
                let id = photo.id
                loading[id] = Task { @MainActor [weak self] in
                    let full = await load()
                    guard let self, !Task.isCancelled else { return }
                    self.loading[id] = nil
                    if full == nil { self.failedFull.insert(id) }
                    guard let full, let i = self.photos.firstIndex(where: { $0.id == id }),
                          ZoomablePhotoMath.keepsFull(page: i, current: self.currentIndex) else { return }
                    self.fullImages[id] = full
                    self.pages[i].show(full)
                }
            }
        }
    }

    // MARK: Swipe down to close

    @objc private func pulled(_ g: UIPanGestureRecognizer) {
        let dy = max(0, g.translation(in: self).y)
        onPull?(dy, g.state == .ended || g.state == .cancelled || g.state == .failed)
    }

    override public func gestureRecognizerShouldBegin(_ g: UIGestureRecognizer) -> Bool {
        guard let pan = g as? UIPanGestureRecognizer, pan.view === self else { return super.gestureRecognizerShouldBegin(g) }
        let v = pan.velocity(in: self)
        // One finger only: a pinch that drifts downwards is a zoom, never the start of a close.
        return pan.numberOfTouches <= 1 && ZoomablePhotoMath.isAtFit(currentZoom) && v.y > 0 && abs(v.y) > abs(v.x) * 1.2
    }

    public func gestureRecognizer(_ a: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith b: UIGestureRecognizer) -> Bool {
        true
    }
}

/// SwiftUI host for the pager. `index` follows the photo on show; set it to jump to another.
public struct ZoomablePhotoPager: UIViewRepresentable {
    public var photos: [ZoomablePhoto]
    @Binding public var index: Int
    public var imageIdentifier: String
    public var showsPageDots: Bool
    public var onZoomChange: (CGFloat) -> Void
    public var onFitChange: (Bool) -> Void
    public var onPull: (CGFloat, Bool) -> Void

    /// `onZoomChange` fires on every frame of a pinch; a SwiftUI host that only needs to know "fitted or not" (to decide
    /// whether a swipe down closes) should use `onFitChange`, which fires only when that changes.
    public init(photos: [ZoomablePhoto], index: Binding<Int>, imageIdentifier: String = "zoomablePhoto",
                showsPageDots: Bool = true, onZoomChange: @escaping (CGFloat) -> Void = { _ in },
                onFitChange: @escaping (Bool) -> Void = { _ in },
                onPull: @escaping (CGFloat, Bool) -> Void = { _, _ in }) {
        self.photos = photos
        self._index = index
        self.imageIdentifier = imageIdentifier
        self.showsPageDots = showsPageDots
        self.onZoomChange = onZoomChange
        self.onFitChange = onFitChange
        self.onPull = onPull
    }

    public func makeUIView(context: Context) -> ZoomablePhotoPagerView { ZoomablePhotoPagerView() }

    public func updateUIView(_ view: ZoomablePhotoPagerView, context: Context) {
        let binding = $index
        view.imageIdentifier = imageIdentifier
        view.showsPageDots = showsPageDots
        view.onZoomChange = onZoomChange
        view.onFitChange = onFitChange
        view.onPull = onPull
        view.onPageChange = { i in if binding.wrappedValue != i { binding.wrappedValue = i } }
        view.set(photos, index: index)
    }
}
#endif
