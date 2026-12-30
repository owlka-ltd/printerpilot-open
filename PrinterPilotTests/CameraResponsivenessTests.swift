import Network
import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// A hub with one long, still-recording print. Its index answers come back at once; the work is on the phone.
private final class LongRecordingHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    let t0 = Date(timeIntervalSince1970: 1_790_000_000)
    let total: Int
    let flagCount: Int
    init(total: Int, flags: Int = 60) { self.total = total; self.flagCount = flags }

    func entries(_ n: Int) -> [IndexEntry] {
        // Handed back in REVERSE, so nothing downstream can lean on the hub's order being right.
        (0..<n).reversed().map { i in
            let at = t0.addingTimeInterval(Double(i) * Double(total) / Double(n) * 2)
            return IndexEntry(at: at, layer: i * 300 / max(n, 1), state: .printing, thumbUrl: "/t/\(i)", frameUrl: "/f/\(i)")
        }
    }
    var recording: Recording {
        let flags = (0..<flagCount).map { k in
            Recording.Flag(at: t0.addingTimeInterval(Double(k) * Double(total) * 2 / Double(flagCount)), layer: k,
                           kind: k % 3 == 0 ? .error : .state, text: "flag \(k)")
        }
        return Recording(jobId: "long", file: "long.gcode", startedAt: t0, endedAt: nil, outcome: "", frames: total,
                         hasVideo: false, flags: flags)
    }
    func printers() async throws -> [Printer] { [] }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { _ in } }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { Catalogue(brands: []) }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func recordings(printerId: String) async throws -> [Recording] { [recording] }
    func recordingIndex(jobId: String, maxFrames: Int) async throws -> [IndexEntry] { entries(min(maxFrames, total)) }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { entries(total) }
    func recordingIndex(jobId: String, since: Date) async throws -> [IndexEntry] { [] }
    func imageData(urlString: String) async throws -> Data { throw HubError.notFound }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { _ in } }
    func health() async throws -> HubHealth { throw HubError.notFound }
}

/// Watches the main run loop from a display link: the longest gap between two frames is the longest time a tap could
/// have gone unanswered.
@MainActor
private final class MainStallMeter: NSObject {
    private var link: CADisplayLink?
    private var last: CFTimeInterval = 0
    private(set) var worst: CFTimeInterval = 0
    func start() {
        last = CACurrentMediaTime()
        let l = CADisplayLink(target: self, selector: #selector(tick))
        l.add(to: .main, forMode: .common)
        link = l
    }
    func stop() { link?.invalidate(); link = nil; worst = max(worst, CACurrentMediaTime() - last) }
    @objc private func tick() {
        let now = CACurrentMediaTime()
        worst = max(worst, now - last)
        last = now
    }
}

/// THE CAMERA MUST ANSWER A TAP WHILE A LONG RECORDING LOADS (build 41). A tap is answered on the main thread, so the longest the
/// main thread goes without drawing a frame is the longest a tap on the X can go unanswered.
///
/// The recording is a long SV08 print: 60,000 frames and 60 flags, handed back by the hub at once and in reverse order,
/// so all of the cost is the phone's. Measured before the fix, in this simulator: a 655-702 ms freeze when the full
/// index replaced the first-paint one, almost all of it the flag ticks (each flag scanned every frame, 471 ms per
/// redraw), recomputed on every redraw. REVERT `PlaybackModel` to computed ticks / an on-main build and this fails.
@MainActor
final class CameraResponsivenessTests: XCTestCase {
    /// The worst gap allowed. 100 ms is the target; this leaves room for a busy test machine without letting a
    /// recording-sized freeze through.
    static let worstAllowed: CFTimeInterval = 0.25

    func testTheCameraScreenNeverFreezesWhileALongRecordingLoads() async throws {
        let hub = LongRecordingHub(total: 60_000)
        let app = AppModel(hub: hub)
        let printers = try await MockHub(ticking: false).printers()
        let p = try XCTUnwrap(printers.first { !$0.cameras.isEmpty })
        let cam = try XCTUnwrap(p.cameras.first)
        let loader = PlaybackLoader(hub: hub, printerId: p.id, refreshEvery: 3_600_000_000_000)
        let host = UIHostingController(rootView: PlaybackView(printer: p, camera: cam, loaderForTests: loader)
            .environmentObject(app).environmentObject(app.store))
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer { window.isHidden = true; loader.stop() }
        try await Task.sleep(nanoseconds: 300_000_000)      // the window's first frames, before anything is measured

        let meter = MainStallMeter()
        meter.start()
        // The load: first paint, then the whole 60,000-frame index replacing it.
        let t0 = Date()
        while Date().timeIntervalSince(t0) < 20, loader.model?.entries.count != hub.total {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTAssertEqual(loader.model?.entries.count, hub.total,
                       "the whole recording reached the screen (otherwise this measured nothing)")
        // Then the redraws a customer causes by looking around: ten steps back and forward through the frames.
        for _ in 0..<10 {
            loader.step(-1)
            try await Task.sleep(nanoseconds: 60_000_000)
        }
        try await Task.sleep(nanoseconds: 300_000_000)
        meter.stop()
        print("CAMERA-STALL worst=\(Int(meter.worst * 1000)) ms")
        XCTAssertLessThan(meter.worst, Self.worstAllowed,
                          "the main thread went \(Int(meter.worst * 1000)) ms without drawing: a tap on the X would wait that long")
    }
}

/// The binary search that replaced the scan must find exactly what the scan found: the closest frame in time, the
/// earlier one on a tie, and the first of several frames stamped with the same second.
final class NearestFrameSearchTests: XCTestCase {
    private func scan(_ e: [IndexEntry], _ d: Date) -> Int {
        var best = 0, bestDelta = TimeInterval.infinity
        for (i, x) in e.enumerated() { let dd = abs(x.at.timeIntervalSince(d)); if dd < bestDelta { best = i; bestDelta = dd } }
        return best
    }

    func testTheSearchAgreesWithTheScanEverywhere() {
        var g = SystemRandomNumberGenerator()
        let t0 = Date(timeIntervalSince1970: 1_790_000_000)
        for _ in 0..<200 {
            var s = 0.0
            let n = Int.random(in: 1...60, using: &g)
            let entries: [IndexEntry] = (0..<n).map { i in
                s += [0, 0, 1, 2, 2, 5].randomElement(using: &g)!        // same-second runs and even gaps make ties
                return IndexEntry(at: t0.addingTimeInterval(s), layer: i, state: .printing, thumbUrl: "", frameUrl: "")
            }
            let m = PlaybackModel(entries: entries, flags: [])
            for k in stride(from: -3.0, through: s + 3, by: 0.5) {
                let d = t0.addingTimeInterval(k)
                XCTAssertEqual(m.nearestIndex(to: d), scan(m.entries, d), "at +\(k) over \(m.entries.map { $0.at.timeIntervalSince(t0) })")
            }
        }
    }

    func testTheModelIsBuiltOffTheMainThread() async {
        let e = (0..<10).map { IndexEntry(at: Date(timeIntervalSince1970: Double(10 - $0)), layer: $0, state: .printing, thumbUrl: "", frameUrl: "") }
        let m = await PlaybackModel.make(entries: e, flags: [])
        XCTAssertEqual(m.entries.map(\.layer), Array((0..<10).reversed()), "sorted by time, as the plain init does")
        XCTAssertEqual(m, PlaybackModel(entries: e, flags: []))
    }
}

/// A camera whose live stream sends ONE picture and then the stream ENDS -- a clean drop, not a refusal. This is
/// exactly what a flaky upstream does: the SV08's mjpg-streamer gives a few frames then drops under print load, a
/// Bambu chamber cam drops its connection. `liveFrames` is called afresh on every reconnect, so the stream drops
/// once per reconnect for the life of the test.
private final class OneFrameThenDropHub: HubAPI, @unchecked Sendable {
    let jpeg: Data
    init(jpeg: Data) { self.jpeg = jpeg }
    var isMock: Bool { true }

    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> {
        let data = jpeg
        return AsyncThrowingStream { continuation in
            continuation.yield(data)       // one picture arrives: the loader goes `.live`
            continuation.finish()          // then the stream ends with no error: a drop, not a refusal
        }
    }
    func imageData(urlString: String) async throws -> Data { jpeg }

    func printers() async throws -> [Printer] { [] }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { _ in } }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { Catalogue(brands: []) }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String, maxFrames: Int) async throws -> [IndexEntry] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
    func recordingIndex(jobId: String, since: Date) async throws -> [IndexEntry] { [] }
    func health() async throws -> HubHealth { throw HubError.notFound }
}

/// A camera that refuses with a hub error and never sends a frame.
private final class RefusingCameraHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> {
        AsyncThrowingStream { $0.finish(throwing: HubError.cameraUnavailable(reason: "The camera is switched off.",
                                                                             fix: "Turn the camera on.")) }
    }
    func imageData(urlString: String) async throws -> Data { throw HubError.notFound }
    func printers() async throws -> [Printer] { [] }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { _ in } }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { Catalogue(brands: []) }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String, maxFrames: Int) async throws -> [IndexEntry] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
    func recordingIndex(jobId: String, since: Date) async throws -> [IndexEntry] { [] }
    func health() async throws -> HubHealth { throw HubError.notFound }
}

/// THE CAMERA MUST KEEP ITS LAST PICTURE WHILE A FLAKY STREAM RECONNECTS. The hub was proven to deliver frames on every
/// camera; the SV08's built-in webcam simply drops its stream every several seconds under print load and the Bambu
/// chamber cam drops too. The live view used to blank to the grey camera icon on each drop, so a working-but-flaky
/// camera read as "no camera". It now holds the last picture under the existing "Connecting…" marker and only blanks
/// for a definite refusal.
@MainActor
final class CameraReconnectTests: XCTestCase {
    private static func blueJPEG() -> Data {
        let r = UIGraphicsImageRenderer(size: CGSize(width: 8, height: 8))
        let img = r.image { ctx in UIColor.systemBlue.setFill(); ctx.fill(CGRect(x: 0, y: 0, width: 8, height: 8)) }
        return img.jpegData(compressionQuality: 0.8)!
    }

    func testATransientDropKeepsTheLastPictureNotTheGreyIcon() async throws {
        let data = Self.blueJPEG()
        XCTAssertNotNil(UIImage(data: data), "the fixture must be a real, decodable JPEG")
        let hub = OneFrameThenDropHub(jpeg: data)
        // A fresh URL so the process-wide `LastCameraFrame` cache from another test can never satisfy the assertion.
        let url = "/v1/cameras/reconnect-\(UUID().uuidString)/live"
        let loader = LiveCameraLoader()
        // `retryAfter` long so the loop parks after the first drop; `stallAfter` long so the stall watchdog never
        // fires (this is a clean END, not a silent stream).
        let task = Task { await loader.run(hub: hub, url: url, snapshotURL: nil,
                                           retryAfter: 60_000_000_000, stallAfter: 3_600) }
        defer { task.cancel() }

        let deadline = Date().addingTimeInterval(5)
        while Date() < deadline {
            if loader.state == .connecting, loader.frame != nil { break }
            try await Task.sleep(nanoseconds: 20_000_000)
        }

        XCTAssertNotNil(loader.frame,
                        "the last picture is kept while the stream reconnects, not blanked to the camera icon")
        XCTAssertEqual(loader.state, .connecting,
                       "a transient drop after a picture reads as Connecting, never Can't-show")
    }

    func testARefusalWithNoPictureStaysUnavailable() async throws {
        let hub = RefusingCameraHub()
        let url = "/v1/cameras/refuse-\(UUID().uuidString)/live"
        let loader = LiveCameraLoader()
        let task = Task { await loader.run(hub: hub, url: url, snapshotURL: nil,
                                           retryAfter: 60_000_000_000, stallAfter: 3_600) }
        defer { task.cancel() }
        let deadline = Date().addingTimeInterval(5)
        while Date() < deadline {
            if case .unavailable = loader.state { break }
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        guard case .unavailable = loader.state else {
            return XCTFail("a camera that only ever refused must read as unavailable, was \(loader.state)")
        }
        XCTAssertNil(loader.frame, "nothing to show for a camera that never sent a picture")
    }
}

/// A real TCP server on 127.0.0.1 that answers one HTTP request with an endless `multipart/x-mixed-replace`
/// MJPEG stream -- the exact shape the hub's `/v1/cameras/<id>/live` sends. This exercises the REAL
/// `MJPEGLoader`/URLSession path (not a URLProtocol stub, which delivers the whole body at once and so can
/// never show a streaming-drain bug).
final class MJPEGTestServer {
    private let listener: NWListener
    private let frame: Data
    private let q = DispatchQueue(label: "mjpeg.test.server")
    private var conns: [NWConnection] = []

    init(frame: Data) throws {
        self.frame = frame
        self.listener = try NWListener(using: .tcp, on: .any)
    }

    func start() throws -> UInt16 {
        let ready = DispatchSemaphore(value: 0)
        listener.stateUpdateHandler = { if case .ready = $0 { ready.signal() } }
        listener.newConnectionHandler = { [weak self] c in self?.accept(c) }
        listener.start(queue: q)
        guard ready.wait(timeout: .now() + 5) == .success, let port = listener.port else {
            throw NSError(domain: "mjpeg", code: 1)
        }
        return port.rawValue
    }

    private func accept(_ conn: NWConnection) {
        q.async { self.conns.append(conn) }
        conn.start(queue: q)
        // Read (and discard) the request headers, then stream frames forever.
        conn.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [weak self] _, _, _, _ in
            guard let self else { return }
            let head = "HTTP/1.1 200 OK\r\nContent-Type: multipart/x-mixed-replace; boundary=ppframe\r\n\r\n"
            conn.send(content: Data(head.utf8), completion: .contentProcessed { _ in self.sendFrame(conn) })
        }
    }

    private func sendFrame(_ conn: NWConnection) {
        let part = "--ppframe\r\nContent-Type: image/jpeg\r\nContent-Length: \(frame.count)\r\n\r\n"
        var data = Data(part.utf8); data.append(frame); data.append(Data("\r\n".utf8))
        conn.send(content: data, completion: .contentProcessed { [weak self] err in
            guard let self, err == nil else { return }
            self.q.asyncAfter(deadline: .now() + 0.15) { self.sendFrame(conn) }
        })
    }

    func stop() { listener.cancel(); q.async { self.conns.forEach { $0.cancel() } } }
}

/// THE FULL-SCREEN LIVE CAMERA MUST ACTUALLY RENDER (cameras "permanently blank, never a single frame"). Hub evidence
/// showed every live request returning 0 bytes while snapshots delivered fine -- the live MJPEG connection was opened but
/// never drained. This drives `LiveCameraLoader` against a real MJPEG server and asserts a frame reaches `loader.frame`, so
/// a live path that never consumes a frame fails here.
@MainActor
final class LiveCameraStreamTests: XCTestCase {
    private static func blueJPEG() -> Data {
        let r = UIGraphicsImageRenderer(size: CGSize(width: 8, height: 8))
        return r.image { ctx in UIColor.systemBlue.setFill(); ctx.fill(CGRect(x: 0, y: 0, width: 8, height: 8)) }
            .jpegData(compressionQuality: 0.8)!
    }

    func testLiveFramesConsumesARealMJPEGStream() async throws {
        let jpeg = Self.blueJPEG()
        let server = try MJPEGTestServer(frame: jpeg)
        let port = try server.start()
        defer { server.stop() }

        let hub = HTTPHubClient(baseURL: URL(string: "http://127.0.0.1:\(port)")!, token: "t")
        let loader = LiveCameraLoader()
        let url = "/v1/cameras/real-\(UUID().uuidString)/live"
        let task = Task { await loader.run(hub: hub, url: url, snapshotURL: nil,
                                           retryAfter: 60_000_000_000, stallAfter: 30) }
        defer { task.cancel() }

        let deadline = Date().addingTimeInterval(10)
        while Date() < deadline {
            if loader.frame != nil, loader.state == .live { break }
            try await Task.sleep(nanoseconds: 50_000_000)
        }
        XCTAssertNotNil(loader.frame, "a real MJPEG stream must produce a frame on screen")
        XCTAssertEqual(loader.state, .live, "frames are arriving, so the camera is live")
    }
}

/// THE LIST TILE MUST NOT SIT GREY WHEN A PICTURE IS KNOWN (cameras "permanently blank"). A camera tile seeds
/// `LastCameraFrame`; once any frame has been seen, the tile shows it immediately while a fresh snapshot loads, instead
/// of the grey camera icon. Here the hub's snapshot fetch always fails, so ONLY the seed can put a picture on screen --
/// a blue pixel proves the seed rendered; grey proves it did not.
@MainActor
final class CardCameraSeedTests: XCTestCase {
    func testTheTileShowsTheLastCameraFrameNotTheGreyIcon() async throws {
        let r = UIGraphicsImageRenderer(size: CGSize(width: 8, height: 8))
        let blue = r.image { c in UIColor.systemBlue.setFill(); c.fill(CGRect(x: 0, y: 0, width: 8, height: 8)) }
        let liveUrl = "/v1/cameras/seed-\(UUID().uuidString)/live"
        LastCameraFrame.keep(CameraPicture(image: blue, at: Date()), for: liveUrl)

        let app = AppModel(hub: RefusingCameraHub())        // every snapshot fetch fails: only the seed can show
        let view = CardCamera(camera: .init(id: "x", name: "x", liveUrl: liveUrl, snapshotUrl: "/v1/cameras/x/snapshot"),
                              isActive: true, recorded: nil)
            .environmentObject(app)
            .frame(width: 120, height: 120)
        let host = UIHostingController(rootView: view)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(x: 0, y: 0, width: 120, height: 120)
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        host.view.frame = window.bounds

        // Let the task run and the seed render.
        try await Task.sleep(nanoseconds: 600_000_000)
        let shot = UIGraphicsImageRenderer(bounds: host.view.bounds).image { _ in
            host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
        let px = Self.centrePixel(shot)
        XCTAssertGreaterThan(px.b, 0.45, "the tile centre is blue (the seeded frame), not grey. rgb=\(px)")
        XCTAssertGreaterThan(px.b, px.r + 0.15, "blue dominates: the seed rendered, not the grey placeholder")
    }

    private static func centrePixel(_ image: UIImage) -> (r: CGFloat, g: CGFloat, b: CGFloat) {
        guard let cg = image.cgImage else { return (0, 0, 0) }
        var px = [UInt8](repeating: 0, count: 4)
        let cs = CGColorSpaceCreateDeviceRGB()
        let ctx = CGContext(data: &px, width: 1, height: 1, bitsPerComponent: 8, bytesPerRow: 4, space: cs,
                            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: -CGFloat(cg.width) / 2 + 0.5, y: -CGFloat(cg.height) / 2 + 0.5,
                                width: CGFloat(cg.width), height: CGFloat(cg.height)))
        return (CGFloat(px[0]) / 255, CGFloat(px[1]) / 255, CGFloat(px[2]) / 255)
    }
}

/// A hub whose camera answers are scripted: what the camera says now, and what the Mac has saved.
private final class ScriptedCameraHub: HubAPI, @unchecked Sendable {
    private let lock = NSLock()
    private var _still: Result<Data, Error>?
    private var _saved: SavedCameraPicture?
    private var _stillAsks = 0
    /// nil: the camera never answers (a connection that died).
    var still: Result<Data, Error>? { get { lock.withLock { _still } } set { lock.withLock { _still = newValue } } }
    var saved: SavedCameraPicture? { get { lock.withLock { _saved } } set { lock.withLock { _saved = newValue } } }
    var stillAsks: Int { lock.withLock { _stillAsks } }

    init(still: Result<Data, Error>?, saved: SavedCameraPicture? = nil) { _still = still; _saved = saved }

    var isMock: Bool { true }
    func imageData(urlString: String) async throws -> Data {
        lock.withLock { _stillAsks += 1 }
        while true {
            if let still { return try still.get() }
            try await Task.sleep(nanoseconds: 20_000_000)
        }
    }
    func savedCameraPicture(liveUrl: String) async throws -> SavedCameraPicture {
        guard let saved else { throw HubError.notFound }
        return saved
    }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> {
        AsyncThrowingStream { $0.finish(throwing: HubError.cameraUnavailable(reason: "The camera is switched off.", fix: "")) }
    }
    func printers() async throws -> [Printer] { [] }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { _ in } }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { Catalogue(brands: []) }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String, maxFrames: Int) async throws -> [IndexEntry] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
    func recordingIndex(jobId: String, since: Date) async throws -> [IndexEntry] { [] }
    func health() async throws -> HubHealth { throw HubError.notFound }
}

/// CAMERA PICTURES THAT DO NOT GO BLANK: a box shows a picture as soon as the app opens, and where the camera is not
/// streaming it shows the Mac's last saved one.
@MainActor
final class CameraLastSavedPictureTests: XCTestCase {
    private static let jpeg: Data = UIGraphicsImageRenderer(size: CGSize(width: 8, height: 8))
        .image { c in UIColor.systemBlue.setFill(); c.fill(CGRect(x: 0, y: 0, width: 8, height: 8)) }.jpegData(compressionQuality: 0.8)!
    private let down = HubError.cameraUnavailable(reason: "The camera is not sending pictures.", fix: "")

    private func camera() -> Printer.Camera {
        let id = UUID().uuidString
        return .init(id: id, name: "Camera", liveUrl: "/v1/cameras/\(id)/live", snapshotUrl: "/v1/cameras/\(id)/snapshot")
    }
    private func saved(minutesAgo: Double) -> SavedCameraPicture {
        .init(at: Date().addingTimeInterval(-60 * minutesAgo), dataB64: Self.jpeg)
    }
    private func waitUntil(_ seconds: TimeInterval = 5, _ done: () -> Bool) async {
        let end = Date().addingTimeInterval(seconds)
        while Date() < end, !done() { try? await Task.sleep(nanoseconds: 20_000_000) }
    }

    /// THE REPORT. The app opened on one connection and moved to another; the box kept waiting on the first for ever.
    /// MUTANT: key `CardCamera`'s task on the address alone.
    func testABoxAsksAgainWhenTheConnectionChanges() async throws {
        let cam = camera()
        let app = AppModel(hub: ScriptedCameraHub(still: nil))          // the first connection never answers
        let host = UIHostingController(rootView: CardCamera(camera: cam, isActive: true, recorded: nil).environmentObject(app))
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(x: 0, y: 0, width: 200, height: 120)
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        try await Task.sleep(nanoseconds: 300_000_000)
        XCTAssertNil(LastCameraFrame.pictures[cam.liveUrl], "nothing has answered yet")
        app.useDemoHub()                                                 // the second one does
        await waitUntil { LastCameraFrame.pictures[cam.liveUrl]?.saved == false }
        XCTAssertEqual(LastCameraFrame.pictures[cam.liveUrl]?.saved, false, "the box asked the new connection for a picture")
    }

    /// THE A1 CROP: the card's wide box kept the middle of the A1's picture and cut the bed off. Its camera
    /// sits low, so the bed is at the TOP; the hub says so (`keep`). A picture red in its top 45% and blue below is drawn in a
    /// box of the card's shape: the centre of the box is red when the top is kept and blue when the middle is.
    /// MUTANT: drop `cropAnchor` from `CardCamera.still`.
    func testTheCardKeepsTheTopOfAPictureTheHubSaysToKeepTheTopOf() async throws {
        let size = CGSize(width: 1536, height: 1080)
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        let picture = UIGraphicsImageRenderer(size: size, format: format).image { c in
            UIColor.blue.setFill(); c.fill(CGRect(origin: .zero, size: size))
            UIColor.red.setFill(); c.fill(CGRect(x: 0, y: 0, width: size.width, height: size.height * 0.45))
        }
        func centreIsRed(keep: String?) throws -> Bool {
            var cam = camera()
            cam.keep = keep
            LastCameraFrame.keep(CameraPicture(image: picture, at: Date()), for: cam.liveUrl)
            let box = CardCamera(camera: cam, isActive: false, recorded: nil).frame(width: 300, height: 100)
                .environmentObject(AppModel(hub: ScriptedCameraHub(still: nil)))
            let renderer = ImageRenderer(content: box)
            renderer.scale = 1
            let drawn = try XCTUnwrap(renderer.cgImage)
            var px = [UInt8](repeating: 0, count: 4)
            let ctx = try XCTUnwrap(CGContext(data: &px, width: 1, height: 1, bitsPerComponent: 8, bytesPerRow: 4,
                                              space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
            ctx.draw(drawn, in: CGRect(x: -150, y: -50, width: 300, height: 100))
            XCTAssertNotEqual(px[0] > 128, px[2] > 128, "the picture was drawn: \(px)")
            return px[0] > 128
        }
        XCTAssertTrue(try centreIsRed(keep: "top"), "the A1: the top is kept")
        XCTAssertFalse(try centreIsRed(keep: nil), "every other camera: the middle, as before")
    }

    func testTheHubsKeepIsRead() throws {
        let json = #"{"id":"a1-cam","name":"Chamber camera","live_url":"/l","snapshot_url":"/s","keep":"top"}"#
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        XCTAssertEqual(try d.decode(Printer.Camera.self, from: Data(json.utf8)).cropAnchor, .top)
        XCTAssertEqual(camera().cropAnchor, .center)
    }

    /// MUTANT: do not fetch the saved picture after a failure (or at the start).
    func testACameraThatDoesNotAnswerShowsTheMacsLastSavedPictureAndPicksUpNewerOnes() async {
        let hub = ScriptedCameraHub(still: .failure(down), saved: saved(minutesAgo: 10))
        let cam = camera(), loader = CameraStillLoader()
        let task = Task { await loader.run(hub: hub, camera: cam, every: 0.1) }
        defer { task.cancel() }
        await waitUntil { loader.picture != nil && loader.failing }
        XCTAssertEqual(loader.picture?.saved, true)
        XCTAssertEqual(loader.picture?.at, hub.saved?.at, "the time shown is the picture's own")
        let newer = saved(minutesAgo: 1)
        hub.saved = newer
        await waitUntil { loader.picture?.at == newer.at }
        XCTAssertEqual(loader.picture?.at, newer.at, "it follows the Mac's saved picture while the camera is down")
        hub.still = .success(Self.jpeg)
        await waitUntil(10) { loader.picture?.saved == false }
        XCTAssertEqual(loader.picture?.isLive(now: Date()), true, "and it is live again as soon as the camera answers")
        XCTAssertFalse(loader.failing)
    }

    /// MUTANT: drop the deadline in `CameraStillLoader.still`.
    func testAnAnswerThatNeverComesDoesNotHoldTheBoxStill() async {
        let hub = ScriptedCameraHub(still: nil)
        let loader = CameraStillLoader(), cam = camera()
        let task = Task { await loader.run(hub: hub, camera: cam, every: 0.1, deadline: 0.2) }
        defer { task.cancel() }
        await waitUntil { hub.stillAsks >= 2 }
        XCTAssertGreaterThanOrEqual(hub.stillAsks, 2)
        XCTAssertTrue(loader.failing)
    }

    /// MUTANT: ask the camera whatever `connected` says.
    func testAPrinterThatIsNotConnectedShowsItsSavedPictureAndIsNotAsked() async {
        let hub = ScriptedCameraHub(still: .success(Self.jpeg), saved: saved(minutesAgo: 30))
        let loader = CameraStillLoader(), cam = camera()
        let task = Task { await loader.run(hub: hub, camera: cam, connected: false) }
        defer { task.cancel() }
        await waitUntil { loader.picture != nil }
        XCTAssertEqual(loader.picture?.saved, true)
        XCTAssertEqual(hub.stillAsks, 0)
    }

    /// An older saved picture never replaces a newer one from the camera. MUTANT: drop the comparison in `keep`.
    func testAnOlderSavedPictureNeverReplacesANewerOne() async {
        let cam = camera()
        let newest = CameraPicture(image: UIImage(data: Self.jpeg)!, at: Date().addingTimeInterval(-60))
        LastCameraFrame.keep(newest, for: cam.liveUrl)
        LastCameraFrame.keep(CameraPicture(image: UIImage(data: Self.jpeg)!, at: Date().addingTimeInterval(-600), saved: true), for: cam.liveUrl)
        XCTAssertEqual(LastCameraFrame.pictures[cam.liveUrl]?.at, newest.at)
        let got = await LastCameraFrame.fetchSaved(hub: ScriptedCameraHub(still: nil, saved: saved(minutesAgo: 10)), liveUrl: cam.liveUrl)
        XCTAssertEqual(got?.at, newest.at)
    }

    /// The full-screen camera used to throw a good picture away the moment the hub refused.
    /// MUTANT: `picture = nil` on a refusal.
    func testTheFullScreenCameraKeepsItsPictureWhenTheCameraRefuses() async {
        let cam = camera()
        // The Mac has nothing saved (or is too old to say), so nothing can put the picture back if it is dropped.
        let held = CameraPicture(image: UIImage(data: Self.jpeg)!, at: Date().addingTimeInterval(-300))
        LastCameraFrame.keep(held, for: cam.liveUrl)
        let hub = ScriptedCameraHub(still: .failure(down))
        let loader = LiveCameraLoader()
        let task = Task { await loader.run(hub: hub, url: cam.liveUrl, snapshotURL: cam.snapshotUrl, retryAfter: 60_000_000_000) }
        defer { task.cancel() }
        await waitUntil { if case .unavailable = loader.state { return true } else { return false } }
        try? await Task.sleep(nanoseconds: 100_000_000)
        guard case .unavailable(let p) = loader.state else { return XCTFail("it must still say the camera is off, was \(loader.state)") }
        XCTAssertEqual(p.reason, "The camera is switched off.")
        XCTAssertEqual(loader.picture?.at, held.at, "the picture it had is still there")
    }

    /// With nothing of its own, it shows the Mac's saved one. MUTANT: do not fetch it.
    func testTheFullScreenCameraShowsTheSavedPictureWhenItHasNone() async {
        let cam = camera()
        let hub = ScriptedCameraHub(still: .failure(down), saved: saved(minutesAgo: 10))
        let loader = LiveCameraLoader()
        let task = Task { await loader.run(hub: hub, url: cam.liveUrl, retryAfter: 60_000_000_000) }
        defer { task.cancel() }
        await waitUntil { loader.picture != nil }
        XCTAssertEqual(loader.picture?.at, hub.saved?.at)
        XCTAssertEqual(loader.picture?.saved, true)
    }

    /// MUTANT: drop the reset in `CameraStillLoader.run`.
    func testABoxNeverShowsAnotherCamerasPicture() async {
        let a = camera(), b = camera(), loader = CameraStillLoader()
        await loader.run(hub: ScriptedCameraHub(still: .success(Self.jpeg)), camera: a, once: true)
        XCTAssertNotNil(loader.picture)
        await loader.run(hub: ScriptedCameraHub(still: .failure(down)), camera: b, once: true)
        XCTAssertNil(loader.picture)
    }

    /// MUTANT: compare the two clocks only.
    func testAPictureFromTheCameraReplacesASavedOneEvenIfThePhonesClockIsBehind() {
        let img = UIImage(data: Self.jpeg)!
        let saved = CameraPicture(image: img, at: Date().addingTimeInterval(300), saved: true)
        XCTAssertTrue(CameraPicture(image: img, at: Date()).replaces(saved))
        XCTAssertFalse(CameraPicture(image: img, at: Date().addingTimeInterval(-60), saved: true).replaces(CameraPicture(image: img, at: Date())))
    }

    // MARK: The words on the box

    /// MUTANTS: ignore `saved`; ignore the age; ignore `connected`.
    func testABoxOnlySaysLiveForAPictureTheCameraGaveJustNow() {
        var cal = Calendar(identifier: .gregorian); cal.timeZone = TimeZone(identifier: "UTC")!
        let now = Date(timeIntervalSince1970: 1_798_491_688)       // 28 Dec 2026, 21:01:28 UTC
        let img = UIImage()
        func words(_ ago: TimeInterval?, saved: Bool = false, failing: Bool = false, connected: Bool = true, short: Bool = false,
                   detail: String? = nil) -> CameraTagWords {
            CameraTagWords.of(ago.map { CameraPicture(image: img, at: now.addingTimeInterval(-$0), saved: saved) }, failing: failing,
                              connected: connected, short: short, detail: detail, now: now, calendar: cal)
        }
        XCTAssertEqual(words(0), .init(text: "Live · 21:01:28", live: true))
        XCTAssertEqual(words(3, detail: "layer 12"), .init(text: "Live · 21:01:25 · layer 12", live: true))
        XCTAssertEqual(words(3, failing: true), .init(text: "Live · 21:01:25", live: true), "one missed picture does not flip the words")
        XCTAssertEqual(words(3, saved: true), .init(text: "Connecting · saved 21:01", live: false), "a saved picture is never live")
        XCTAssertEqual(words(120, failing: true), .init(text: "Not connecting · saved 20:59", live: false))
        XCTAssertEqual(words(120), .init(text: "Connecting · saved 20:59", live: false))
        XCTAssertEqual(words(3, connected: false), .init(text: "Saved 21:01", live: false))
        XCTAssertEqual(words(86_400, failing: true), .init(text: "Not connecting · saved Sun 21:01", live: false))
        XCTAssertEqual(words(20 * 86_400, connected: false), .init(text: "Saved 8 Dec 21:01", live: false))
        XCTAssertEqual(words(nil), .init(text: "Connecting", live: false))
        XCTAssertEqual(words(nil, failing: true), .init(text: "No picture yet", live: false))
        XCTAssertEqual(words(2, short: true), .init(text: "Live", live: true))
        XCTAssertEqual(words(120, short: true), .init(text: "20:59", live: false))
    }

    // MARK: On the wire

    func testTheSavedPicturesAddress() {
        XCTAssertEqual(SavedCameraPicture.address(liveUrl: "/v1/cameras/h3c-cam/live"), "/v1/cameras/h3c-cam/saved")
        XCTAssertEqual(SavedCameraPicture.address(liveUrl: "http://hub.test:8790/v1/cameras/a%20b/live"), "http://hub.test:8790/v1/cameras/a%20b/saved")
        XCTAssertNil(SavedCameraPicture.address(liveUrl: "mock://live/u1"))
    }

    /// The real hub's answer (`test_server.py` pins the same shape), read by the client the home network uses.
    func testTheRealClientReadsTheHubsAnswer() async throws {
        defer { StubURLProtocol.reset() }
        let b64 = Self.jpeg.base64EncodedString()
        StubURLProtocol.reset()
        StubURLProtocol.handler = { _, _ in .init(200, #"{"at": "2026-12-28T21:00:00+00:00", "data_b64": "\#(b64)"}"#) }
        let client = HTTPHubClient(baseURL: URL(string: "http://hub.test")!, token: "t", session: StubURLProtocol.session())
        let got = try await client.savedCameraPicture(liveUrl: "/v1/cameras/h3c-cam/live")
        XCTAssertEqual(got, SavedCameraPicture(at: Date(timeIntervalSince1970: 1_798_491_600), dataB64: Self.jpeg))
    }

    /// And away from home, where the answer comes back through the relay.
    func testTheRelayClientReadsTheHubsAnswer() async throws {
        let me = RelayIdentity(), relay = FakeRelay()
        let b64 = Self.jpeg.base64EncodedString()
        relay.handler = { _, path, _, _ in
            path == "/v1/cameras/h3c-cam/saved" ? (200, ["at": "2026-12-28T21:00:00+00:00", "data_b64": b64]) : (404, [String: Any]())
        }
        let transport = RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: relay, config: .fast())
        await transport.start()
        let up = await transport.waitUntilConnected(timeout: 3)
        XCTAssertTrue(up)
        let got = try await RelayHubClient(transport: transport).savedCameraPicture(liveUrl: "/v1/cameras/h3c-cam/live")
        await transport.stop()
        XCTAssertEqual(got.dataB64, Self.jpeg)
    }
}
