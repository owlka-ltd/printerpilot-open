import SwiftUI
import UIKit

/// Decoded hub pictures, kept so a list does not re-fetch what it just drew.
///
/// **THE BUDGET IS BYTES OF DECODED PICTURE, AND IT IS SMALL ON PURPOSE.** This was an `NSCache` with a 96 MB cost limit and
/// a count limit of 400. Measured in the simulator (`scripts/memory_tour.sh`), thirty drags of the playback scrubber took
/// the app from 115 MB to 196 MB, and 111 MB of that was ImageIO, the decoded bitmaps. A recorded frame from the A1 is 1536
/// x 1080, which is 6.6 MB decoded; 96 MB holds fifteen of them, and the scrubber puts a new one in the cache every time the
/// finger lifts. iOS decides which suspended app to kill by how big it is when it is suspended, and the user's phone
/// reported 14 `memory_pressure` exits in a day, every one of them a BACKGROUND exit
/// (`bg.cumulativeMemoryPressureExitCount`).
///
/// **WHAT THIS DOES NOT DO.** It lowers the PEAK (playback after 30 drags 196 -> 140 MB, whole-tour peak 238 -> 182 MB in
/// the simulator). It did NOT change the footprint of the app while suspended (113 MB before and after, 139 MB in the second
/// round), and every exit the user's phone reported was a background exit. This is not a fix for those exits.
///
/// Three rules, each of which the tests pin:
///  * The total never exceeds `budgetBytes`. The cost of a picture is its decoded pixels (width x height x 4), not
///    its point size and not its file size: a 53 KB JPEG is 1.2 MB of bitmap.
///  * The least recently used picture goes first, so scrubbing back and forth over a few frames stays quick.
///  * Everything goes when the app is sent to the background or the system warns. A suspended app is judged on
///    what it is still holding; a picture that can be fetched again is not worth being killed for.
///
/// The system purges an `NSCache` on its own at those moments, but not predictably, and not in the simulator run
/// that measured 32 MB of ImageIO still held after backgrounding.
final class ImageCache {
    static let shared = ImageCache()
    /// About four full-size frames, or a few hundred list thumbnails.
    static let defaultBudgetBytes = 32 * 1024 * 1024

    private struct Entry { var image: UIImage; var cost: Int }
    private let lock = NSLock()
    private var entries: [String: Entry] = [:]
    private var order: [String] = []        // least recently used first
    private var bytes = 0
    private var observers: [NSObjectProtocol] = []
    let budgetBytes: Int

    init(budgetBytes: Int = ImageCache.defaultBudgetBytes, purgesWhenBackgrounded: Bool = true) {
        self.budgetBytes = budgetBytes
        guard purgesWhenBackgrounded else { return }
        let centre = NotificationCenter.default
        for name in [UIApplication.didEnterBackgroundNotification, UIApplication.didReceiveMemoryWarningNotification] {
            observers.append(centre.addObserver(forName: name, object: nil, queue: nil) { [weak self] _ in
                self?.removeAll()
            })
        }
    }

    deinit { observers.forEach { NotificationCenter.default.removeObserver($0) } }

    /// What this picture costs to hold: its decoded bitmap.
    static func cost(of image: UIImage) -> Int {
        if let cg = image.cgImage { return cg.width * cg.height * 4 }
        return Int(image.size.width * image.scale) * Int(image.size.height * image.scale) * 4
    }

    /// Bytes held right now. Exposed for the budget test and for the memory tour's readout.
    var totalBytes: Int { lock.lock(); defer { lock.unlock() }; return bytes }
    var count: Int { lock.lock(); defer { lock.unlock() }; return entries.count }

    func image(for key: String) -> UIImage? {
        lock.lock(); defer { lock.unlock() }
        guard let e = entries[key] else { return nil }
        touch(key)
        return e.image
    }

    func set(_ image: UIImage, for key: String) {
        let cost = Self.cost(of: image)
        // A picture bigger than the whole budget would evict everything and still not fit. Not kept.
        guard cost <= budgetBytes else { return }
        lock.lock(); defer { lock.unlock() }
        if let old = entries[key] { bytes -= old.cost; order.removeAll { $0 == key } }
        entries[key] = Entry(image: image, cost: cost)
        order.append(key)
        bytes += cost
        while bytes > budgetBytes, let oldest = order.first {
            order.removeFirst()
            if let gone = entries.removeValue(forKey: oldest) { bytes -= gone.cost }
        }
    }

    func removeAll() {
        lock.lock(); defer { lock.unlock() }
        entries.removeAll(); order.removeAll(); bytes = 0
    }

    private func touch(_ key: String) {
        if let i = order.lastIndex(of: key) { order.remove(at: i) }
        order.append(key)
    }
}

extension Printer.Camera {
    /// The part of the picture a box keeps when it has to crop it.
    var cropAnchor: Alignment { keep == "top" ? .top : .center }
}

/// An image fetched through the hub client (so it carries the bearer token).
/// A camera's box on a card is not this: see `CardCamera`, which keeps asking and says how old its picture is.
struct HubImage: View {
    let url: String?
    var contentMode: ContentMode = .fill
    /// The part kept when the box crops the picture (a camera's `cropAnchor`).
    var cropAnchor: Alignment = .center
    var placeholder: IconName = .camera
    var cached = true
    /// Told, while the hub is DRAWING this picture (a 202), with the hub's own sentence, and told nil when that is
    /// over. A caller with room to say so shows it; a 44pt tile has none and just keeps its icon.
    var onDrawing: ((String?) -> Void)? = nil
    /// Tapping the picture opens it full screen, zoomable. False ONLY where the tile already sits inside a button that opens something
    /// better (the printer card's camera tile opens the camera screen).
    var opens = true
    /// A hero picture on a detail screen: turning the phone sideways opens it full screen in landscape.
    var expandsOnRotate = false
    var openTitle: String? = nil

    @EnvironmentObject private var app: AppModel
    @State private var image: UIImage?
    @State private var failed = false

    var body: some View {
        // The colour sets the size; the picture is only an overlay, so a large image can never
        // feed back into layout.
        Theme.chartSurface
            .overlay(alignment: image == nil ? .center : cropAnchor) {
                if let image {
                    Image(uiImage: image)
                        .resizable()
                        .aspectRatio(contentMode: contentMode)
                } else {
                    LineIcon(name: placeholder, size: 26, stroke: 1.5, color: Theme.muted.opacity(failed ? 0.5 : 0.8))
                }
            }
            .clipped()
        .modifier(OpensHubImage(enabled: opens, image: image, title: openTitle, expandsOnRotate: expandsOnRotate,
                                reload: { await freshCopy() }))
        // Keyed on the CONNECTION too: the app opens on one connection and moves to another within a second,
        // and a picture asked for on the first one was never asked for again.
        .task(id: CameraTaskKey(url: url ?? "", hub: app.hub.map { ObjectIdentifier($0) })) { await load() }
    }

    /// The picture as the hub has it NOW, for the full-screen viewer (a camera snapshot has moved on since the tile drew it).
    private func freshCopy() async -> UIImage? {
        guard let url, let hub = app.hub, let data = try? await hub.imageData(urlString: url) else { return nil }
        return UIImage(data: data)
    }

    private func load() async {
        guard let url, let hub = app.hub else { return }
        if cached, let hit = ImageCache.shared.image(for: url) { image = hit; return }
        do {
            let data = try await fetchPatiently(hub: hub, url: url)
            if let img = await FrameDecoder.decode(data) {
                image = img
                failed = false
                if cached { ImageCache.shared.set(img, for: url) }
            }
        } catch {
            if !Task.isCancelled { failed = true }
        }
    }

    /// One picture, asking again while the hub says "I am drawing it" (202). See `PictureRetry.fetch`: the wait grows
    /// and ends, it stops the moment this tile goes off screen (the `.task` is cancelled), and it never blocks
    /// anything -- the tile keeps its icon meanwhile.
    private func fetchPatiently(hub: HubAPI, url: String) async throws -> Data {
        try await PictureRetry.fetch({ try await hub.imageData(urlString: url) }, onDrawing: { onDrawing?($0) })
    }
}

private struct OpensHubImage: ViewModifier {
    let enabled: Bool
    let image: UIImage?
    let title: String?
    let expandsOnRotate: Bool
    let reload: @MainActor () async -> UIImage?
    func body(content: Content) -> some View {
        if enabled {
            content.opensFullScreen(image: image, title: title, reload: reload, expandsOnRotate: expandsOnRotate)
        } else {
            content
        }
    }
}

/// HOW LONG TO WAIT AFTER A CAMERA THAT DID NOT ANSWER (robustness). The hub log showed about 59,000 503s a day on one camera's
/// live address: every client retried on a fixed clock for as long as it was open, however long the camera had been down. Now the
/// wait starts at 2 s and doubles to a ceiling of 60 s, and goes back to the start the moment a picture arrives.
enum CameraBackoff {
    static let first: TimeInterval = 2
    static let ceiling: TimeInterval = 60

    /// The wait after `failures` failures in a row (1 for the first).
    static func delay(afterFailures failures: Int) -> TimeInterval {
        guard failures > 0 else { return 0 }
        return min(ceiling, first * pow(2, Double(min(failures, 10) - 1)))
    }
}

/// Why a camera has no picture, in the hub's own words.
struct CameraProblem: Equatable {
    var reason: String
    var fix: String

    init(reason: String, fix: String) { self.reason = reason; self.fix = fix }

    init(error: Error) {
        switch error as? HubError {
        case .cameraUnavailable(let r, let f)?:
            self.init(reason: r, fix: f)
        case .server(let status, let m)?:
            self.init(reason: m.isEmpty ? "The hub could not open this camera (error \(status))." : m,
                      fix: "The printer's camera may be switched off.")
        case let e?:
            self.init(reason: e.message, fix: "")
        case nil:
            self.init(reason: "Can't reach this camera.", fix: "")
        }
    }

    static let stopped = CameraProblem(reason: "The camera stopped sending pictures.",
                                       fix: "The printer's camera may be switched off.")
}

enum LiveCameraState: Equatable {
    /// No answer yet. This is the ONLY state that may say "Connecting".
    case connecting
    case live
    /// The hub answered and said there is no picture. Stays until a picture arrives.
    case unavailable(CameraProblem)
}

/// Turns picture bytes into a picture that is ready to draw, OFF THE MAIN THREAD (review A4/A5).
///
/// `UIImage(data:)` only wraps the bytes; the real JPEG decode happens later, on the main thread, the first time the
/// picture is drawn. A camera sending several frames a second did that decode on every frame, between the customer's
/// taps. `preparingForDisplay()` does the decode here, on a background thread, so drawing it is only a copy.
enum FrameDecoder {
    static func decode(_ data: Data,
                       using decoder: @escaping @Sendable (Data) -> UIImage? = FrameDecoder.decodeNow) async -> UIImage? {
        await Task.detached(priority: .userInitiated) { decoder(data) }.value
    }

    /// The decode itself. Synchronous: call it only from a background thread.
    @Sendable static func decodeNow(_ data: Data) -> UIImage? {
        guard let image = UIImage(data: data) else { return nil }
        return image.preparingForDisplay() ?? image
    }
}

/// A picture of a camera and WHEN IT WAS TAKEN, so nothing can show it without being able to say how old it is.
struct CameraPicture {
    var image: UIImage
    var at: Date
    /// From the Mac's last saved picture, not from the camera just now. Never called live, however recent.
    var saved = false

    /// How long a picture may still be called live. The boxes ask every 5 s, so one or two slow answers do not flip the words.
    static let freshFor: TimeInterval = 15
    func isLive(now: Date) -> Bool { !saved && now.timeIntervalSince(at) <= Self.freshFor }

    /// "21:00", "Fri 21:00" when it is not from today, or "3 Dec 21:00" when the weekday would be ambiguous.
    func timeWords(now: Date, calendar: Calendar = .current) -> String {
        if calendar.isDate(at, inSameDayAs: now) { return Format.clock(at, calendar: calendar) }
        if now.timeIntervalSince(at) < 6 * 86_400 { return Format.weekdayTime(at, calendar: calendar) }
        return Format.formatter("d MMM HH:mm", calendar: calendar).string(from: at)
    }

    /// Whether this one is shown in place of `other`. A picture the camera gives is always taken NOW, by the phone's clock, so
    /// it replaces a saved one stamped by the Mac's clock even when the two clocks disagree.
    func replaces(_ other: CameraPicture?) -> Bool {
        guard let other else { return true }
        return (!saved && other.saved) || at >= other.at
    }
}

/// The newest picture each camera gave during this app run, keyed by its live address. The printer
/// page's camera sat on "Connecting" for seconds every time it opened. It now opens on the last picture straight
/// away, marked as not live, while the live pictures connect.
@MainActor
enum LastCameraFrame {
    static private(set) var pictures: [String: CameraPicture] = [:]

    /// Keeps `picture` unless a newer one is already held. -> the newest of the two.
    @discardableResult
    static func keep(_ picture: CameraPicture, for liveUrl: String) -> CameraPicture {
        if let held = pictures[liveUrl], !picture.replaces(held) { return held }
        pictures[liveUrl] = picture
        return picture
    }

    /// The Mac's last saved picture of this camera, when it is newer than the one held here. nil when there is none, or the
    /// Mac is too old to have the answer, or it could not be reached: the caller keeps what it is showing.
    static func fetchSaved(hub: HubAPI, liveUrl: String,
                           decode: @escaping @Sendable (Data) -> UIImage? = FrameDecoder.decodeNow) async -> CameraPicture? {
        guard let saved = try? await hub.savedCameraPicture(liveUrl: liveUrl), !Task.isCancelled else { return nil }
        if let held = pictures[liveUrl], held.at >= saved.at { return held }
        guard let image = await FrameDecoder.decode(saved.dataB64, using: decode), !Task.isCancelled else { return nil }
        return keep(CameraPicture(image: image, at: saved.at, saved: true), for: liveUrl)
    }
}

/// THE PICTURE IN A CAMERA BOX. A box must show something as soon as the app opens, and where the camera is not streaming
/// it shows the Mac's last saved picture. Asks for a picture every few
/// seconds and never throws a good one away: when the camera does not answer, the Mac's last saved picture stands in, and the
/// box's own words say its time.
@MainActor
final class CameraStillLoader: ObservableObject {
    @Published private(set) var picture: CameraPicture?
    /// The last ask did not bring a picture.
    @Published private(set) var failing = false
    /// The camera `picture` is of.
    private var showing: String?

    static let refreshSeconds: TimeInterval = 5
    /// A box whose printer is not connected only looks for a newer saved picture.
    static let savedRefreshSeconds: TimeInterval = 30
    /// The longest gap between asks while a camera keeps failing. Short, because this box is on screen being looked at.
    static let slowestRetry: TimeInterval = 15

    /// `deadline`: longer than the hub's own wait for a Bambu camera that is starting (15 s), so that one is not cut off every time.
    /// `connected` false: the camera itself is not asked. `once`: a UI test's single pass.
    func run(hub: HubAPI, camera: Printer.Camera, connected: Bool = true, every: TimeInterval = CameraStillLoader.refreshSeconds,
             deadline: TimeInterval = 18, once: Bool = false) async {
        let live = camera.liveUrl
        if showing != live { picture = nil; showing = live }          // never one camera's picture in another's box
        failing = false          // whatever failed was on another connection; this one has not been asked yet
        show(LastCameraFrame.pictures[live])
        // Alongside the first ask, so a box with nothing (or something old) has a picture before the camera has answered.
        var saved: Task<Void, Never>?
        if picture?.isLive(now: Date()) != true { saved = Task { await showSaved(hub: hub, live: live) } }
        defer { saved?.cancel() }
        var failures = 0
        while !Task.isCancelled {
            var wait = Self.savedRefreshSeconds
            if connected {
                let image = await still(hub: hub, url: camera.snapshotUrl, deadline: deadline)
                if Task.isCancelled { return }
                if let image {
                    failures = 0
                    failing = false
                    show(LastCameraFrame.keep(CameraPicture(image: image, at: Date()), for: live))
                    wait = every
                } else {
                    failures += 1
                    failing = true
                    saved?.cancel()
                    saved = Task { await showSaved(hub: hub, live: live) }
                    wait = min(max(every, CameraBackoff.delay(afterFailures: failures)), max(every, Self.slowestRetry))
                }
            } else if saved == nil {
                saved = Task { await showSaved(hub: hub, live: live) }
            }
            if once { await saved?.value; return }
            try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
            if !connected { saved = nil }
        }
    }

    private func show(_ p: CameraPicture?) {
        guard let p, p.replaces(picture) else { return }
        picture = p
    }

    private func showSaved(hub: HubAPI, live: String) async {
        let p = await LastCameraFrame.fetchSaved(hub: hub, liveUrl: live)
        if !Task.isCancelled { show(p) }
    }

    /// One picture, or nil when it failed or took longer than `deadline`: a connection that died must not hold the box still.
    private func still(hub: HubAPI, url: String, deadline: TimeInterval) async -> UIImage? {
        let ask = Task { try await hub.imageData(urlString: url) }
        let limit = Task {
            try await Task.sleep(nanoseconds: UInt64(deadline * 1_000_000_000))
            ask.cancel()
        }
        defer { limit.cancel() }
        let data = await withTaskCancellationHandler { try? await ask.value } onCancel: { ask.cancel() }
        guard let data else { return nil }
        return await FrameDecoder.decode(data)
    }
}

/// What a camera box says about its own picture. Pure, so "never call an old picture live" is testable without a view.
struct CameraTagWords: Equatable {
    var text: String
    var live: Bool

    /// `short`: a thumbnail with room for a word or a time only. `detail`: added after a live picture ("layer 12").
    static func of(_ picture: CameraPicture?, failing: Bool, connected: Bool, short: Bool = false, detail: String? = nil,
                   now: Date, calendar: Calendar = .current) -> CameraTagWords {
        guard let picture else {
            return .init(text: connected && !failing ? "Connecting" : (short ? "No picture" : "No picture yet"), live: false)
        }
        if connected, picture.isLive(now: now) {
            if short { return .init(text: "Live", live: true) }
            let words = ["Live", Format.clockSeconds(picture.at, calendar: calendar), detail].compactMap { $0 }
            return .init(text: words.joined(separator: " · "), live: true)
        }
        let time = picture.timeWords(now: now, calendar: calendar)
        if short { return .init(text: time, live: false) }
        if !connected { return .init(text: "Saved \(time)", live: false) }
        return .init(text: "\(failing ? "Not connecting" : "Connecting") · saved \(time)", live: false)
    }
}

/// What the reader and the watchdog of one camera connection share. Main-actor only.
@MainActor
private final class StreamWatch {
    var lastHeard = Date()
    var stalled = false
    var hadPicture = false
    var gotPicture = false
}

/// Runs one live camera connection and says what state it is in.
@MainActor
final class LiveCameraLoader: ObservableObject {
    /// The picture on screen and when it was taken. Kept through a drop, a refusal and a reconnect: only a camera that has
    /// never given one, and that the Mac holds nothing of, is blank.
    @Published private(set) var picture: CameraPicture?
    @Published private(set) var state: LiveCameraState = .connecting
    var frame: UIImage? { picture?.image }

    /// `snapshotURL`: asked for ONCE, alongside the live stream, so a current still picture shows while the stream is
    /// still connecting (the hub answers it from the frame it already holds when the camera is in use). It is only shown
    /// while the state is still `.connecting`, and never replaces a live picture. `stallAfter`: a stream that has sent
    /// nothing for this long is given up on and reopened. A relay subscription on a connection that died while the app was
    /// in the background never ends and never errors -- it just waits -- so without this the printer page's camera sat on
    /// "Connecting" until the user tapped through to a fresh one (H3C: the hub's log shows no camera request from the page
    /// at all until the tap). `decode`: how a frame's bytes become a picture. Always run OFF the main thread (review A4);
    /// a test swaps it to see where it ran.
    func run(hub: HubAPI, url: String, snapshotURL: String? = nil, retryAfter: UInt64 = LiveCameraLoader.defaultRetryAfter,
             stallAfter: TimeInterval = 15,
             decode: @escaping @Sendable (Data) -> UIImage? = FrameDecoder.decodeNow) async {
        picture = LastCameraFrame.pictures[url]  // nil the first time; `state` stays `.connecting`, so it is not "Live"
        state = .connecting
        let seen = StreamWatch()
        var still: Task<Void, Never>?
        var saved: Task<Void, Never>?
        if picture?.isLive(now: Date()) != true { saved = showSaved(hub: hub, url: url, decode: decode) }
        if let snapshotURL {
            still = Task { @MainActor [weak self] in
                guard let data = try? await hub.imageData(urlString: snapshotURL), let img = await FrameDecoder.decode(data, using: decode),
                      !Task.isCancelled, let self, self.state == .connecting else { return }
                self.picture = LastCameraFrame.keep(CameraPicture(image: img, at: Date()), for: url)
            }
        }
        defer { still?.cancel(); saved?.cancel() }
        var failures = 0
        while !Task.isCancelled {
            var problem = CameraProblem.stopped
            var refused = false          // the hub (or the camera) gave a definite answer
            seen.lastHeard = Date(); seen.stalled = false; seen.gotPicture = false
            let stream = hub.liveFrames(urlString: url)
            let reader = Task { @MainActor [weak self] () throws -> Void in
                for try await data in stream {
                    seen.lastHeard = Date()
                    // Decoded OFF the main thread (review A4). While this waits, newer frames replace older ones in
                    // the stream's one-frame buffer, so the next picture drawn is always the newest.
                    guard let img = await FrameDecoder.decode(data, using: decode), !Task.isCancelled, let self else { continue }
                    let now = CameraPicture(image: img, at: Date())
                    self.picture = now; self.state = .live; seen.hadPicture = true; seen.gotPicture = true
                    LastCameraFrame.keep(now, for: url)
                    still?.cancel()
                }
            }
            // The watchdog: a silent stream is reopened rather than waited on for ever.
            let watchdog = Task { @MainActor in
                while !Task.isCancelled {
                    try? await Task.sleep(nanoseconds: 1_000_000_000)
                    if Task.isCancelled { return }
                    if Date().timeIntervalSince(seen.lastHeard) > stallAfter { seen.stalled = true; reader.cancel(); return }
                }
            }
            let outcome = await withTaskCancellationHandler {
                await reader.result
            } onCancel: {
                reader.cancel()
            }
            watchdog.cancel()
            if Task.isCancelled { return }
            if case .failure(let error) = outcome, !seen.stalled {
                problem = CameraProblem(error: error)
                refused = error is HubError
            }
            if seen.stalled {
                // Nothing came: reconnect at once, saying "Connecting" over the last picture, not "Can't show".
                state = .connecting
                saved?.cancel()
                saved = showSaved(hub: hub, url: url, decode: decode)
                continue
            }
            // A TRANSIENT DROP AFTER WE HAD PICTURES keeps the last one under the "Connecting…" marker instead of
            // blanking to the grey camera icon. A flaky upstream -- the SV08's
            // mjpg-streamer dropping its stream every several seconds under print load, a Bambu chamber cam that
            // drops the connection -- then reads as "reconnecting", not "no camera", and the picture returns the
            // moment the stream does. The frame is NEVER shown as live: the badge needs `.live`, and the
            // "Connecting…" overlay appears over it precisely because the state is `.connecting`. A definite refusal, or a
            // camera that never sent a picture this time, says why OVER the last picture and its time (it used
            // to throw a good picture away), and looks for a newer saved one on the Mac.
            state = seen.hadPicture && !refused ? .connecting : .unavailable(problem)
            saved?.cancel()
            saved = showSaved(hub: hub, url: url, decode: decode)
            // BACK OFF (2 s doubling to 60 s) while the camera keeps failing; a picture in this attempt starts it over. A caller
            // that passes its own `retryAfter` (the tests) keeps exactly that wait.
            failures = seen.gotPicture ? 0 : failures + 1
            let wait = retryAfter == Self.defaultRetryAfter
                ? UInt64(CameraBackoff.delay(afterFailures: max(failures, 1)) * 1_000_000_000) : retryAfter
            try? await Task.sleep(nanoseconds: wait)
        }
    }

    /// Puts the Mac's last saved picture up when it is newer than the one shown and nothing live has arrived.
    /// A METHOD, NOT A CLOSURE INSIDE `run`: written as a local closure with `[weak self]`, `self` was already
    /// nil when it was called, so the picture was fetched and thrown away every time.
    private func showSaved(hub: HubAPI, url: String, decode: @escaping @Sendable (Data) -> UIImage?) -> Task<Void, Never> {
        Task { @MainActor [weak self] in
            guard let p = await LastCameraFrame.fetchSaved(hub: hub, liveUrl: url, decode: decode), !Task.isCancelled,
                  let self, self.state != .live, p.at > (self.picture?.at ?? .distantPast) else { return }
            self.picture = p
        }
    }

    static let defaultRetryAfter: UInt64 = 5_000_000_000
}

/// Live MJPEG from the hub. Reconnects after a drop; pauses when `active` is false so a
/// hidden tab does not hold the camera open. A camera the hub says is not answering shows
/// the hub's reason and fix instead of "Connecting".
struct LiveCameraView: View {
    let camera: Printer.Camera
    var active = true
    var contentMode: ContentMode = .fill
    /// Grid tiles are small: show the reason only.
    var compact = false
    /// Draw the red-dot "Live" mark while a picture is actually arriving.
    var showsLiveBadge = false
    /// Tapping the live picture opens it full screen, zoomable, still live. False where the tile is already a button.
    var opens = true
    var expandsOnRotate = false

    @EnvironmentObject private var app: AppModel
    @StateObject private var loader = LiveCameraLoader()

    var body: some View {
        Theme.chartSurface
            // A picture shown whole stays in the middle of its box; only a cropped one is anchored.
            .overlay(alignment: loader.frame == nil || contentMode == .fit ? .center : camera.cropAnchor) {
                if let frame = loader.frame {
                    Image(uiImage: frame).resizable().aspectRatio(contentMode: contentMode)
                } else {
                    placeholder
                }
            }
            .overlay(alignment: .topLeading) {
                if showsLiveBadge, case .live = loader.state { LiveBadge(text: paceWording).padding(8) }
            }
            .overlay(alignment: .bottomLeading) {
                // A picture shown while there is no live stream is the last one seen, so it says so and gives its time: it
                // must never pass for live.
                if let picture = loader.picture { notLive(picture) }
            }
            .clipped()
        .modifier(OpensLiveCamera(enabled: opens, camera: camera, image: loader.frame, expandsOnRotate: expandsOnRotate))
        // Keyed on the CONNECTION too: when the app swaps it (relay to home Wi-Fi on coming back to the foreground),
        // the camera reopens on the new one instead of waiting on the old one (H3C).
        .task(id: CameraTaskKey(url: active ? camera.liveUrl : "", hub: app.hub.map { ObjectIdentifier($0) })) {
            guard active, let hub = app.hub else { return }
            await loader.run(hub: hub, url: camera.liveUrl, snapshotURL: camera.snapshotUrl)
        }
    }

    /// WHAT THE BADGE IS ALLOWED TO CLAIM. "Live" is only honest for MJPEG over the home network, where the
    /// SV08 really does send about six pictures a second. Through the relay the hub pushes about two a second
    /// by design, and the Snapmaker U1 cannot beat one every few seconds on any road at all -- so the badge
    /// says which of those is happening instead of saying "Live" over all three.
    ///
    /// The camera's own `note` wins when it has one, because the driver that knows the firmware's ceiling
    /// wrote it. Nothing here invents a second phrase for a fact the hub already states.
    var paceWording: String { Self.badgeWording(note: camera.note, route: app.route) }

    /// Pure, so the one rule that matters here is testable without a view: **the badge never says "Live"
    /// unless pictures really are arriving as video.** The driver's sentence is written for the placeholder,
    /// not for a capsule, so it is shortened -- keeping its meaning; the full sentence is on the camera screen.
    static func badgeWording(note: String?, route: ConnectionRoute?) -> String {
        if let note, !note.isEmpty {
            return note.localizedCaseInsensitiveContains("every few seconds") ? "Every few seconds"
                                                                             : "Not smooth video"
        }
        return route == .relay ? "About 2 a second" : "Live"
    }

    @ViewBuilder private func notLive(_ picture: CameraPicture) -> some View {
        switch loader.state {
        case .live:
            EmptyView()
        case .connecting:
            let words = Self.connectingWords(picture, now: Date())
            Text(words)
                .font(.caption2.weight(.semibold))
                .padding(.horizontal, 6).padding(.vertical, 3)
                .background(.ultraThinMaterial, in: Capsule())
                .padding(6)
                .accessibilityLabel("Last picture. \(words)")
        case .unavailable(let p):
            VStack(alignment: .leading, spacing: 2) {
                Text("Not live · saved \(picture.timeWords(now: Date()))").font(.ppCaptionSemi).foregroundStyle(Theme.text)
                if !compact {
                    Text(p.reason).font(.ppCaption).foregroundStyle(Theme.text)
                    if !p.fix.isEmpty { Text(p.fix).font(.ppCaption).foregroundStyle(Theme.muted) }
                }
            }
            .multilineTextAlignment(.leading)
            .padding(.horizontal, 10).padding(.vertical, 7)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
            .padding(8)
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("cameraSavedPicture")
        }
    }

    /// "Connecting…" over a picture from the last few seconds; an older one gives its time.
    static func connectingWords(_ picture: CameraPicture, now: Date) -> String {
        picture.isLive(now: now) ? "Connecting…" : "Connecting… · saved \(picture.timeWords(now: now))"
    }

    @ViewBuilder private var placeholder: some View {
        switch loader.state {
        case .unavailable(let p):
            VStack(spacing: compact ? 4 : 8) {
                LineIcon(name: .camera, size: compact ? 22 : 30, stroke: 1.5, color: Theme.warning)
                if !compact { Text("Can't show this camera").font(.ppHeadline).foregroundStyle(Theme.text) }
                Text(p.reason).font(.ppCaption).foregroundStyle(compact ? Theme.muted : Theme.text)
                    .lineLimit(compact ? 2 : nil)
                if !compact && !p.fix.isEmpty { Text(p.fix).font(.ppCaption).foregroundStyle(Theme.muted) }
            }
            .multilineTextAlignment(.center)
            .padding(.horizontal, compact ? 10 : 24)
            .padding(.bottom, compact ? 34 : 0)        // clear of the camera-name capsule on a tile
            .accessibilityElement(children: .combine)
            .accessibilityIdentifier("cameraUnavailable")
        case .connecting, .live:
            VStack(spacing: 6) {
                LineIcon(name: .camera, size: 26, stroke: 1.5, color: Theme.muted)
                Text("Connecting").font(.ppCaption).foregroundStyle(Theme.muted)
            }
            .accessibilityIdentifier("cameraConnecting")
        }
    }
}

/// What a live camera's connection depends on: which camera, and which hub connection it goes through.
struct CameraTaskKey: Hashable {
    let url: String
    let hub: ObjectIdentifier?
}

private struct OpensLiveCamera: ViewModifier {
    let enabled: Bool
    let camera: Printer.Camera
    let image: UIImage?
    let expandsOnRotate: Bool
    func body(content: Content) -> some View {
        if enabled {
            content.opensFullScreen(image: image, title: camera.name, live: camera, expandsOnRotate: expandsOnRotate)
        } else {
            content
        }
    }
}

/// The red dot used across the app for "this is happening now".
///
/// `text` defaults to "Live" for every existing caller, which are the places where that is true. A camera
/// going through the relay, or one whose firmware will not stream, passes what is actually happening instead.
struct LiveBadge: View {
    var text = "Live"

    var body: some View {
        HStack(spacing: 6) {
            Circle().fill(Theme.danger).frame(width: 7, height: 7)
            Text(text).font(.ppCaptionSemi).foregroundStyle(Theme.text)
        }
        .padding(.horizontal, 11).padding(.vertical, 7)
        .glassEffect(.regular, in: .capsule)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("liveBadge")
    }
}
