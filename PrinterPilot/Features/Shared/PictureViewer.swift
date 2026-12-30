import ClaudeTabUI
import SwiftUI
import UIKit

// EVERY PICTURE OPENS
//
// THE RULE, in one place so a new picture cannot forget it:
//   * `FilePicture`, `HubImage`, `LiveCameraView`, `SiteImageView`, `PrinterThumb` and the skip map each carry `.opensFullScreen`
//     (below). A tap on a picture that is showing opens it: a render whose model the hub holds opens the 3D viewer, anything
//     else (a photo, a camera frame, a remote picture, a render with no mesh) opens `PictureViewer`, full screen, with pinch,
//     double-tap and swipe down to close.
//   * LANDSCAPE. The app stays portrait everywhere EXCEPT the screens that register with `OrientationPolicy` (`PictureViewer`,
//     the 3D viewer, the camera screen), so no list or form is ever drawn sideways in a layout nobody built for it. A hero
//     picture that sets `expandsOnRotate` watches the phone's physical orientation: turn it sideways and the picture opens full
//     screen in landscape; turn it back and it closes. That is the Photos / YouTube behaviour, without rotating screens that
//     have no landscape layout.
//   * A TURN OF THE PHONE BELONGS TO THE SCREEN ON TOP (build 58: "side turning for full screen isn't working properly"). With the
//     finished plate open full screen he turned the phone: the viewer started to turn, then snapped back to portrait and stayed there.
//     Measured in the simulator: a full-screen cover does not make the page under it disappear, so the job's header render
//     (`expandsOnRotate`) heard the same turn and opened ITS viewer; SwiftUI swapped the covers, the open viewer's `release()` took the
//     count to zero, and that asked for portrait in the middle of the rotation. Two fixes, either of which stops it: a hero picture never
//     expands while any sideways-capable screen is on show (`landscapeScreenShowing`), and the last `release()` waits a moment before
//     asking for portrait, so a screen handing over to another one never snaps the phone back.
//
// THREAT MODEL: ordinary use. Nothing here is built to resist anything but accident.

// MARK: - Orientation

/// Which interface orientations the app allows right now. Portrait only, unless a screen that can draw sideways is on show.
@MainActor
enum OrientationPolicy {
    private(set) static var landscapeRequests = 0

    /// Pure, so it can be pinned: no screen asking means portrait; any screen asking means everything but upside down.
    nonisolated static func mask(landscapeRequests: Int) -> UIInterfaceOrientationMask {
        landscapeRequests > 0 ? .allButUpsideDown : .portrait
    }

    static var mask: UIInterfaceOrientationMask { mask(landscapeRequests: landscapeRequests) }

    /// A screen that can be drawn sideways appeared. `rotateNow` turns the phone's picture to landscape straight away (used
    /// when the screen was opened BECAUSE the phone was turned).
    static func allow(rotateNow: Bool = false) {
        landscapeRequests += 1
        refresh()
        if rotateNow {
            // The cover is still being presented here; ask once it is up, and again in case the first was too early.
            request(.landscape)
            Task { @MainActor in
                try? await Task.sleep(nanoseconds: 350_000_000)
                if landscapeRequests > 0 { request(.landscape) }
            }
        }
    }

    /// True while a screen that can be drawn sideways is on show. A turn of the phone then belongs to that screen: nothing
    /// under it may open another viewer (see the file header).
    static var landscapeScreenShowing: Bool { landscapeRequests > 0 }

    /// How long the last screen to leave waits before the app goes back to portrait. A screen that is REPLACED by another (SwiftUI
    /// dismissing one cover and presenting the next) is gone for a few milliseconds; asking for portrait in that gap is what snapped the
    /// user's turned viewer back upright. Short enough that closing a viewer still turns the app back at once.
    nonisolated static let releaseGrace: TimeInterval = 0.3

    /// That screen went away. The last one to leave puts the app back to portrait, even if the phone is still sideways, unless
    /// another sideways-capable screen arrives within `releaseGrace`.
    static func release() {
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: UInt64(releaseGrace * 1_000_000_000))
            settleRelease()
        }
    }

    /// The deferred half of `release()`, separate so a test can drive it without waiting.
    static func settleRelease() {
        landscapeRequests = max(0, landscapeRequests - 1)
        refresh()
        if landscapeRequests == 0 { request(.portrait) }
    }

    #if DEBUG
    /// Tests only: start from no screens on show.
    static func resetForTesting() { landscapeRequests = 0 }
    #endif

    private static func refresh() {
        for case let scene as UIWindowScene in UIApplication.shared.connectedScenes {
            for window in scene.windows { window.rootViewController?.setNeedsUpdateOfSupportedInterfaceOrientations() }
        }
    }

    private static func request(_ mask: UIInterfaceOrientationMask) {
        for case let scene as UIWindowScene in UIApplication.shared.connectedScenes {
            scene.requestGeometryUpdate(.iOS(interfaceOrientations: mask)) { _ in }
        }
    }
}

extension View {
    /// This screen can be drawn sideways: the app allows landscape while it is on show, and only then.
    func allowsLandscape(rotateNow: Bool = false) -> some View { modifier(AllowsLandscape(rotateNow: rotateNow)) }
}

private struct AllowsLandscape: ViewModifier {
    let rotateNow: Bool
    func body(content: Content) -> some View {
        content
            .onAppear { OrientationPolicy.allow(rotateNow: rotateNow) }
            .onDisappear { OrientationPolicy.release() }
    }
}

/// The phone's PHYSICAL orientation, which keeps being reported while the interface is locked to portrait.
@MainActor
enum DeviceOrientationFeed {
    private static var started = false
    static func start() {
        guard !started else { return }
        started = true
        UIDevice.current.beginGeneratingDeviceOrientationNotifications()
    }
}

/// The two decisions of "turn it sideways to expand", pure so a test can pin them.
enum RotateToExpand {
    /// Open the picture full screen when the phone is on its side, this screen is showing, nothing else is open over it, and
    /// this picture asked for it. A phone lying flat or face down reports neither, so it never triggers.
    ///
    /// `landscapeScreenShowing` (`OrientationPolicy.landscapeScreenShowing`): a full-screen viewer, camera or 3D view is up,
    /// probably over this very page. That screen turns with the phone; this picture must not open a viewer of its own and
    /// knock it off the screen.
    static func shouldExpand(device: UIDeviceOrientation, enabled: Bool, screenIsShowing: Bool, somethingOpen: Bool,
                             landscapeScreenShowing: Bool) -> Bool {
        enabled && screenIsShowing && !somethingOpen && !landscapeScreenShowing && device.isLandscape
    }

    /// A viewer that was opened BY turning the phone closes when the phone is turned back upright. One the customer opened by
    /// tapping stays until they close it.
    static func shouldClose(device: UIDeviceOrientation, openedByRotation: Bool) -> Bool {
        openedByRotation && device.isPortrait
    }
}

/// ONE EXPANSION PER TURN OF THE PHONE. Every hero picture on every screen that is still in the view tree hears the same
/// orientation notification (a sheet does not make the screen under it disappear), so without this two could open at once.
/// The first to claim wins; the rest are told no for the next moment. A screen that is on TOP (the expanded skip map is a sheet
/// over the printer page) claims with `priority` so it is never beaten by the screen beneath it.
@MainActor
enum RotateExpandGate {
    private static var lastClaim = Date.distantPast
    static let window: TimeInterval = 0.6

    /// Pure, so a test can pin it.
    nonisolated static func allows(now: Date, lastClaim: Date, priority: Bool) -> Bool {
        priority || now.timeIntervalSince(lastClaim) >= window
    }

    static func claim(priority: Bool = false, now: Date = Date()) -> Bool {
        guard allows(now: now, lastClaim: lastClaim, priority: priority) else { return false }
        lastClaim = now
        return true
    }
}

// The zoom itself (pinch to 5x anchored at the fingers, double-tap, pan, swipe down at 1x) is the shared engine in AppDesign,
// `ZoomablePhotos.swift`.

// MARK: - The full-screen viewer

/// A picture, full screen, on black. Pinch, double-tap, swipe down to close; rotates with the phone.
struct PictureViewer: View {
    var title: String? = nil
    var initial: UIImage? = nil
    /// A sharper or fresher copy to swap in once it arrives (the large rendition of a small tile).
    var reload: (@MainActor () async -> UIImage?)? = nil
    /// A live camera: frames keep arriving while the viewer is open.
    var live: Printer.Camera? = nil
    /// Opened by turning the phone: closes when the phone is turned back upright.
    var openedByRotation = false
    /// Closes by clearing the opener's own state; the environment's `dismiss` is the fallback.
    var onClose: (() -> Void)? = nil

    @Environment(\.dismiss) private var envDismiss
    private func dismiss() { if let onClose { onClose() } else { envDismiss() } }
    @EnvironmentObject private var app: AppModel
    @StateObject private var liveLoader = LiveCameraLoader()
    @State private var image: UIImage?

    var body: some View {
        // ONE photo, its `image` replaced as a sharper copy or a new camera frame arrives (the engine keeps the zoom).
        PhotoViewerScreen(photos: [ZoomablePhoto(id: "picture", preview: image)], title: title, closeInk: Theme.markStrong,
                          closeLabel: "Close picture", closeAlignment: .topLeading,
                          ids: PhotoViewerIDs(screen: "pictureViewer", close: "pictureViewerClose", image: "pictureViewerImage"),
                          onClose: { dismiss() })
        .preferredColorScheme(.dark)
        .allowsLandscape(rotateNow: openedByRotation)
        .onAppear { image = image ?? initial }
        // A camera opened full screen keeps its last picture through a drop, so it says when that picture is from.
        .overlay(alignment: .bottom) {
            if live != nil, liveLoader.state != .live, let picture = liveLoader.picture, !picture.isLive(now: Date()) {
                Text("Not live · saved \(picture.timeWords(now: Date()))")
                    .font(.ppCaptionSemi).foregroundStyle(.white)
                    .padding(.horizontal, 10).padding(.vertical, 6)
                    .background(Color.black.opacity(0.6), in: Capsule())
                    .padding(.bottom, 24)
            }
        }
        // Keyed on the connection for a camera, like every other camera view; a still picture is fetched once.
        .task(id: live == nil ? nil : app.hub.map { ObjectIdentifier($0) }) {
            if let live, let hub = app.hub { await liveLoader.run(hub: hub, url: live.liveUrl) }
            else if let reload, let better = await reload() { image = better }
        }
        .onChange(of: liveLoader.frame) { _, f in if let f { image = f } }
        .onReceive(NotificationCenter.default.publisher(for: UIDevice.orientationDidChangeNotification)) { _ in
            if RotateToExpand.shouldClose(device: UIDevice.current.orientation, openedByRotation: openedByRotation) { dismiss() }
        }
    }
}

// MARK: - Making any picture open

/// What a tap opens.
private enum Opened: Identifiable {
    case picture(byRotation: Bool)
    case model(ModelViewRequest)
    var id: String {
        switch self {
        case .picture(let r): return r ? "picture-rotated" : "picture"
        case .model(let m): return "model-" + m.id
        }
    }
}

/// Adds "tap to open full screen" and, when asked, "turn the phone sideways to open full screen" to a view that SHOWS a
/// picture. Nothing happens while there is no picture, so a tile that is still loading (or has none) leaves the tap to the row
/// it sits in.
struct OpensFullScreen: ViewModifier {
    /// The picture being shown, or nil while there is none.
    let image: UIImage?
    var title: String? = nil
    /// The model this picture is a render of, when the hub holds one: the tap then opens the 3D viewer.
    var model: ModelViewRequest? = nil
    var reload: (@MainActor () async -> UIImage?)? = nil
    var live: Printer.Camera? = nil
    var expandsOnRotate = false
    /// Asked on a tap when `model` is nil: the model this picture is a render of, found by the hub (`ModelResolver`). A render
    /// ALWAYS opens the 3D viewer when there is a model to show; a flat picture opens only when there is none.
    var resolveModel: (@MainActor () async -> ModelViewRequest?)? = nil
    /// A live tile has no still to hold, so it opens whenever it is told it can.
    var hasPicture: Bool? = nil

    @EnvironmentObject private var app: AppModel
    @State private var opened: Opened?
    @State private var showing = false
    @State private var resolving = false

    private var canOpen: Bool { hasPicture ?? (image != nil) }

    /// The tap: the 3D viewer when the screen already knows the model, else when the hub can find it, else the picture.
    private func tapped() {
        if let model { opened = .model(model); return }
        guard let resolveModel else { opened = .picture(byRotation: false); return }
        guard !resolving else { return }
        resolving = true
        Task { @MainActor in
            let found = await resolveModel()
            resolving = false
            opened = found.map(Opened.model) ?? .picture(byRotation: false)
        }
    }

    func body(content: Content) -> some View {
        content
            .modifier(TapIfPicture(enabled: canOpen) { tapped() })
            .overlay { if resolving { ProgressView().tint(Theme.mark).accessibilityIdentifier("openingModel") } }
            .onAppear { showing = true; if expandsOnRotate { DeviceOrientationFeed.start() } }
            .onDisappear { showing = false }
            .onReceive(NotificationCenter.default.publisher(for: UIDevice.orientationDidChangeNotification)) { _ in
                if RotateToExpand.shouldExpand(device: UIDevice.current.orientation, enabled: expandsOnRotate && canOpen,
                                               screenIsShowing: showing, somethingOpen: opened != nil,
                                               landscapeScreenShowing: OrientationPolicy.landscapeScreenShowing),
                   RotateExpandGate.claim() {
                    opened = .picture(byRotation: true)
                }
            }
            .fullScreenCover(item: $opened) { what in
                switch what {
                case .picture(let byRotation):
                    PictureViewer(title: title, initial: image, reload: reload, live: live, openedByRotation: byRotation,
                                  onClose: { opened = nil })
                        .environmentObject(app)
                case .model(let request):
                    ModelViewerSheet(source: request.source, preferredPrinterId: request.printerId, plateOf: request.plate,
                                     slicerPlate: request.slicerPlate)
                        .environmentObject(app).environmentObject(app.store)
                }
            }
    }
}

/// The tap, present only while there is a picture to open.
private struct TapIfPicture: ViewModifier {
    let enabled: Bool
    let action: () -> Void
    func body(content: Content) -> some View {
        if enabled {
            content
                .contentShape(Rectangle())
                .onTapGesture(perform: action)
                .accessibilityAddTraits(.isButton)
                .accessibilityHint("Opens the picture full screen")
                .uiProbe("picture-opens")
        } else {
            content
        }
    }
}

extension View {
    /// Tapping this picture opens it full screen. See the file header for the rule.
    func opensFullScreen(image: UIImage?, title: String? = nil, model: ModelViewRequest? = nil,
                         reload: (@MainActor () async -> UIImage?)? = nil, live: Printer.Camera? = nil,
                         expandsOnRotate: Bool = false, hasPicture: Bool? = nil,
                         resolveModel: (@MainActor () async -> ModelViewRequest?)? = nil) -> some View {
        modifier(OpensFullScreen(image: image, title: title, model: model, reload: reload, live: live,
                                 expandsOnRotate: expandsOnRotate, resolveModel: resolveModel, hasPicture: hasPicture))
    }
}
