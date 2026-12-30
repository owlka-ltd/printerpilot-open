import UIKit
import XCTest
@testable import PrinterPilot

/// LATENCY (build 38: "lots of latency issues"). Each screen must show something useful at once and refresh behind it. Each
/// test names the MUTANT (the revert) that turns it red.
@MainActor
final class LatencyTests: XCTestCase {

    // MARK: AI helpers

    /// "AI helpers: Checking…" waited for BOTH calls, one after the other, though the row needs only the first.
    /// MUTANT: ask `claudeAccounts` before `llmProviders` returns (serially) -> still `.loading` at 0.4 s.
    func testTheAIHelpersRowIsReadyAsSoonAsTheListArrivesNotAfterTheSignIns() async {
        let hub = SlowAIHub(accountsDelay: 2_000_000_000)
        let m = AIHelpersModel(hub: { hub })
        let task = Task { await m.load() }
        try? await Task.sleep(nanoseconds: 400_000_000)
        XCTAssertEqual(m.phase, .ready, "the row must not wait for the sign-ins")
        XCTAssertNil(m.claude, "the sign-ins card fills in later")
        await task.value
        XCTAssertNotNil(m.claude)
    }

    /// Opening Settings again shows the last answer at once (then refreshes); a different hub never sees it.
    /// MUTANT: drop the `lastKnown` seed -> `.loading` while the second hub's list is on its way.
    func testSettingsOpensOnTheLastAnswerAndAnotherHubNeverSeesIt() async {
        let hub = SlowAIHub(accountsDelay: 0)
        let first = AIHelpersModel(hub: { hub })
        await first.load()
        hub.providersDelay = 1_000_000_000
        let again = AIHelpersModel(hub: { hub })
        let task = Task { await again.load() }
        try? await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertEqual(again.phase, .ready)
        XCTAssertEqual(again.providers.map(\.id), first.providers.map(\.id))
        XCTAssertFalse(again.providers.isEmpty)
        task.cancel(); await task.value

        let other = SlowAIHub(accountsDelay: 0)
        other.providersDelay = 1_000_000_000
        let elsewhere = AIHelpersModel(hub: { other })
        let t2 = Task { await elsewhere.load() }
        try? await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertEqual(elsewhere.phase, .loading, "another Mac's helpers are never shown")
        t2.cancel(); await t2.value
    }

    // MARK: Bed mesh

    /// The card had the mesh on screen and the 3D sheet still opened blank for ~9 s while it asked again.
    /// MUTANT: `BedMeshScreen.opening` returns nil (or the card stops writing `BedMeshMemo`).
    func testTheBedMeshSheetOpensOnTheMeshTheAppAlreadyHas() {
        let id = "printer-\(UUID().uuidString)"
        XCTAssertNil(BedMeshScreen.opening(for: id))
        let mesh = BedMesh(heights: [[0, 0.1], [0.05, -0.02]], minXY: [0, 0], maxXY: [200, 200], profileName: "default")
        BedMeshMemo.last[id] = mesh
        XCTAssertEqual(BedMeshScreen.opening(for: id), mesh)
    }

    // MARK: Camera

    /// The printer page's camera sat on "Connecting" until the first LIVE frame. A still is now asked for alongside it
    /// and shown at once, still marked `.connecting` (never "Live").
    /// MUTANT: drop the `snapshotURL` task in `LiveCameraLoader.run` -> no picture while the stream is silent.
    func testACurrentStillShowsWhileTheLiveCameraConnects() async {
        let hub = SilentCameraHub()
        let loader = LiveCameraLoader()
        let url = "/v1/cameras/\(UUID().uuidString)/live"
        let task = Task { await loader.run(hub: hub, url: url, snapshotURL: "/snap") }
        try? await Task.sleep(nanoseconds: 400_000_000)
        XCTAssertNotNil(loader.frame, "the still is shown while the live stream connects")
        XCTAssertEqual(loader.state, .connecting, "and it is not claimed to be live")
        task.cancel(); await task.value
    }

    /// Re-opening the printer page shows the last picture this app saw, at once.
    /// MUTANT: `run` starts with `frame = nil` again.
    func testTheLastPictureIsShownTheMomentTheCameraReopens() async {
        let url = "/v1/cameras/\(UUID().uuidString)/live"
        LastCameraFrame.keep(CameraPicture(image: UIImage(data: Self.jpeg)!, at: Date()), for: url)
        let loader = LiveCameraLoader()
        let task = Task { await loader.run(hub: SilentCameraHub(stillFails: true), url: url) }
        try? await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertNotNil(loader.frame)
        XCTAssertEqual(loader.state, .connecting)
        task.cancel(); await task.value
    }

    // MARK: Pictures

    /// The file sheet's big picture and the "Printing now" picture waited behind every list tile.
    /// MUTANT: ignore `urgent` in `PictureGate.run` -> the urgent picture waits for the slow tiles.
    func testThePictureOnScreenDoesNotQueueBehindListTiles() async throws {
        let gate = PictureGate(limit: 2)
        let tiles = Task {
            try await withThrowingTaskGroup(of: Void.self) { g in
                for _ in 0..<6 { g.addTask { try await gate.run { try await Task.sleep(nanoseconds: 600_000_000) } } }
                try await g.waitForAll()
            }
        }
        try await Task.sleep(nanoseconds: 50_000_000)
        let t0 = Date()
        try await gate.run(urgent: true) {}
        XCTAssertLessThan(Date().timeIntervalSince(t0), 0.3, "the urgent picture started at once")
        try await tiles.value
    }

    /// Urgent pictures may use their extra slots, but ordinary tiles never hold more than `limit` between them.
    /// MUTANT: `release` resumes any waiter whenever a slot frees -> ordinary tiles reach limit + extra.
    func testOrdinaryTilesNeverExceedTheLimitEvenWhenUrgentOnesCome() async throws {
        let gate = PictureGate(limit: 2)
        let lock = NSLock()
        var ordinary = 0, peakOrdinary = 0
        try await withThrowingTaskGroup(of: Void.self) { g in
            for i in 0..<16 {
                let urgent = i % 4 == 0
                g.addTask {
                    try await gate.run(urgent: urgent) {
                        if !urgent { lock.lock(); ordinary += 1; peakOrdinary = max(peakOrdinary, ordinary); lock.unlock() }
                        try await Task.sleep(nanoseconds: 30_000_000)
                        if !urgent { lock.lock(); ordinary -= 1; lock.unlock() }
                    }
                }
            }
            try await g.waitForAll()
        }
        XCTAssertLessThanOrEqual(peakOrdinary, 2)
        let peak = await gate.peak
        XCTAssertLessThanOrEqual(peak, 2 + PictureGate.urgentExtra)
    }

    /// A tile's picture survives iOS emptying the memory cache (every trip to the background) and a relaunch, and is
    /// marked as read from disk so the tile still asks for it again.
    /// MUTANT: `PictureMemo.get` stops consulting `disk` -> nil after the memory cache is emptied.
    func testATilePictureIsShownFromDiskAfterTheMemoryCacheIsEmptied() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("pics-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let disk = PictureDiskCache(dir: dir)
        let memo = PictureMemo(disk: disk)
        let key = "/v1/files/thumbnail?path=\(UUID().uuidString)|@165"
        let img = try XCTUnwrap(PictureSizing.downsample(Self.jpeg, maxPixel: 64))
        memo.set(key, PictureMemo.Entry(image: img, source: .embedded))
        disk.flush()
        let first = await memo.get(key)
        XCTAssertEqual(first?.fromDisk, false, "in memory first")
        ImageCache.shared.removeAll()
        let relaunched = await PictureMemo(disk: PictureDiskCache(dir: dir)).get(key)
        let back = try XCTUnwrap(relaunched, "a relaunch still has it")
        XCTAssertTrue(back.fromDisk)
        XCTAssertEqual(back.source, .embedded)
        ImageCache.shared.removeAll()
        let reopened = PictureMemo(disk: PictureDiskCache(dir: dir))
        _ = await reopened.get(key)
        let second = await reopened.get(key)
        XCTAssertEqual(second?.fromDisk, true, "a second tile of the same picture asks again too")
        reopened.set(key, PictureMemo.Entry(image: img, source: .embedded))
        let confirmed = await reopened.get(key)
        XCTAssertEqual(confirmed?.fromDisk, false, "until a fetch has confirmed it")
        XCTAssertNil(PictureDiskCache(dir: dir).get(key + "x"), "another key never gets this picture")
    }

    /// `--reset-ui-state` empties the folder (`removeAll`), including a write still in flight, so a run that turns pictures
    /// off never shows an earlier run's pictures.
    /// MUTANT: make `removeAll` a no-op -> the picture is still read back.
    func testRemoveAllEmptiesTheDiskCacheIncludingAWriteInFlight() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("pics-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let disk = PictureDiskCache(dir: dir)
        let key = "/v1/files/thumbnail?path=\(UUID().uuidString)|@165"
        let img = try XCTUnwrap(PictureSizing.downsample(Self.jpeg, maxPixel: 64))
        disk.set(key, PictureMemo.Entry(image: img, source: .embedded))
        disk.removeAll()
        XCTAssertNil(PictureDiskCache(dir: dir).get(key), "nothing is read back after a reset")
    }

    /// Unit tests never see another run's pictures.
    func testTheSharedDiskCacheIsOffUnderTests() {
        XCTAssertNil(PictureDiskCache.shared)
    }

    static let jpeg: Data = {
        let r = UIGraphicsImageRenderer(size: CGSize(width: 32, height: 32))
        return r.jpegData(withCompressionQuality: 0.9) { ctx in
            UIColor.red.setFill(); ctx.fill(CGRect(x: 0, y: 0, width: 32, height: 32))
        }
    }()
}

/// AI helpers that answer after a delay.
private final class SlowAIHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    let accountsDelay: UInt64
    var providersDelay: UInt64 = 0
    init(accountsDelay: UInt64) { self.accountsDelay = accountsDelay }
    func llmProviders() async throws -> LLMProviderList {
        if providersDelay > 0 { try await Task.sleep(nanoseconds: providersDelay) }
        return try await MockHub(ticking: false).llmProviders()
    }
    func claudeAccounts() async throws -> ClaudeAccounts {
        try await Task.sleep(nanoseconds: accountsDelay)
        return try await MockHub(ticking: false).claudeAccounts()
    }
    func printers() async throws -> [Printer] { [] }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { Catalogue(brands: []) }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
    func imageData(urlString: String) async throws -> Data { Data() }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func health() async throws -> HubHealth { throw HubError.notFound }
}

/// A camera whose live stream connects and sends nothing, and whose still answers at once (or fails).
private final class SilentCameraHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    let stillFails: Bool
    init(stillFails: Bool = false) { self.stillFails = stillFails }
    func imageData(urlString: String) async throws -> Data {
        if stillFails { throw HubError.notFound }
        return LatencyTests.jpeg
    }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> {
        AsyncThrowingStream { c in
            let t = Task { while !Task.isCancelled { try? await Task.sleep(nanoseconds: 1_000_000_000) }; c.finish() }
            c.onTermination = { _ in t.cancel() }
        }
    }
    func printers() async throws -> [Printer] { [] }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { Catalogue(brands: []) }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
    func health() async throws -> HubHealth { throw HubError.notFound }
}
