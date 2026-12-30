import SwiftUI
import XCTest
@testable import PrinterPilot

final class PlaybackModelTests: XCTestCase {
    private let t0 = Date(timeIntervalSince1970: 1_790_000_000)

    private func model(count: Int = 101, flags: [Recording.Flag] = []) -> PlaybackModel {
        let entries = (0..<count).map { i in
            IndexEntry(at: t0.addingTimeInterval(Double(i) * 5), layer: i * 2 + 1, state: .printing,
                       thumbUrl: "t\(i)", frameUrl: "f\(i)")
        }
        return PlaybackModel(entries: entries, flags: flags)
    }

    func testFractionMapsToEntries() {
        let m = model()
        XCTAssertEqual(m.index(atFraction: 0), 0)
        XCTAssertEqual(m.index(atFraction: 1), 100)
        XCTAssertEqual(m.index(atFraction: 0.5), 50)
        XCTAssertEqual(m.index(atFraction: -3), 0, "clamped")
        XCTAssertEqual(m.index(atFraction: 7), 100, "clamped")
        XCTAssertEqual(m.fraction(ofIndex: 25), 0.25, accuracy: 1e-9)
    }

    func testFlagsBecomeTicksAtTheirTime() {
        let flag = Recording.Flag(at: t0.addingTimeInterval(250), layer: 101, kind: .pause, text: "p")
        let m = model(flags: [flag])
        XCTAssertEqual(m.flagTicks.count, 1)
        XCTAssertEqual(m.flagTicks[0].fraction, 0.5, accuracy: 0.01)
    }

    func testFirstProblemIgnoresPlainStateFlagsAndTakesTheEarliest() {
        let flags = [
            Recording.Flag(at: t0.addingTimeInterval(50), layer: 20, kind: .state, text: "started"),
            Recording.Flag(at: t0.addingTimeInterval(400), layer: 160, kind: .error, text: "late"),
            Recording.Flag(at: t0.addingTimeInterval(200), layer: 80, kind: .ai, text: "early"),
        ]
        let m = model(flags: flags)
        XCTAssertEqual(m.firstProblem?.text, "early")
        XCTAssertEqual(m.indexOfFirstProblem(), 40)
    }

    func testNoProblemMeansNoJump() {
        XCTAssertNil(model().firstProblem)
        XCTAssertNil(model().indexOfFirstProblem())
    }

    func testJumpToLayer() {
        let m = model()                      // layer = 2i + 1
        XCTAssertEqual(m.index(forLayer: 1), 0)
        XCTAssertEqual(m.index(forLayer: 41), 20)
        XCTAssertEqual(m.index(forLayer: 42), 21, "first entry at or after the layer")
        XCTAssertEqual(m.index(forLayer: 9_999), 100, "past the end goes to the last frame")
        XCTAssertEqual(m.layerRange, 1...201)
    }

    func testLayerAxisIsMonotonic() {
        let axis = model().layerAxis(count: 5)
        XCTAssertEqual(axis.count, 5)
        XCTAssertEqual(axis.first?.layer, 1)
        XCTAssertEqual(axis.last?.layer, 201)
        XCTAssertEqual(axis.map(\.fraction), axis.map(\.fraction).sorted())
    }

    func testEmptyAndSingleEntryAreSafe() {
        let empty = PlaybackModel(entries: [], flags: [])
        XCTAssertTrue(empty.isEmpty)
        XCTAssertEqual(empty.index(atFraction: 0.5), 0)
        XCTAssertNil(empty.index(forLayer: 3))
        XCTAssertTrue(empty.layerAxis().isEmpty)
        let one = model(count: 1)
        XCTAssertEqual(one.index(atFraction: 1), 0)
        XCTAssertEqual(one.fraction(ofIndex: 0), 0)
    }

    func testUnsortedInputIsSorted() {
        let a = IndexEntry(at: t0.addingTimeInterval(10), layer: 2, state: .printing, thumbUrl: "", frameUrl: "")
        let b = IndexEntry(at: t0, layer: 1, state: .printing, thumbUrl: "", frameUrl: "")
        XCTAssertEqual(PlaybackModel(entries: [a, b], flags: []).entries.map(\.layer), [1, 2])
    }
}

@MainActor
final class PlaybackLoaderTests: XCTestCase {
    func testCamerasOpenOnTheLiveRecordingAtItsNewestFrame() async throws {
        let loader = PlaybackLoader(hub: MockHub(ticking: false), printerId: "sv08-max")
        await loader.load()
        XCTAssertEqual(loader.phase, .ready)
        XCTAssertEqual(loader.selected?.jobId, "sv08-0932", "the in-progress recording is preferred")
        let model = try XCTUnwrap(loader.model)
        XCTAssertEqual(loader.selectedIndex, model.entries.count - 1)
        loader.stop()
    }

    func testHistoryOpensAFailedPrintAtItsFirstProblem() async throws {
        let loader = PlaybackLoader(hub: MockHub(ticking: false), printerId: "u1", preferredJobId: "u1-0416", openAtProblem: true)
        await loader.load()
        XCTAssertEqual(loader.selected?.jobId, "u1-0416")
        let m = try XCTUnwrap(loader.model)
        XCTAssertEqual(loader.selectedIndex, m.indexOfFirstProblem())
        XCTAssertEqual(loader.currentEntry?.layer.map { $0 > 100 }, true)
        loader.stop()
    }

    func testJumpsMoveThePosition() async throws {
        let loader = PlaybackLoader(hub: MockHub(ticking: false), printerId: "u1", preferredJobId: "u1-0417")
        await loader.load()
        loader.jumpToFirstProblem()
        let atProblem = loader.selectedIndex
        loader.jump(toFraction: 0)
        XCTAssertEqual(loader.selectedIndex, 0)
        XCTAssertTrue(loader.jump(toLayer: 100))
        XCTAssertGreaterThanOrEqual(loader.currentEntry?.layer ?? 0, 100)
        loader.jump(to: try XCTUnwrap(loader.model?.flags.first))
        XCTAssertGreaterThan(loader.selectedIndex, 0)
        XCTAssertLessThanOrEqual(loader.selectedIndex, atProblem)
        loader.step(-1_000)
        XCTAssertEqual(loader.selectedIndex, 0)
        loader.stop()
    }

    func testNoRecordingsIsAnEmptyStateNotAnError() async {
        let hub = MockHub(ticking: false)
        _ = try? await hub.deletePrinter(id: "a1", keepHistory: false)
        let loader = PlaybackLoader(hub: hub, printerId: "a1")
        await loader.load()
        XCTAssertEqual(loader.phase, .empty)
    }
}

final class MockHubFixtureTests: XCTestCase {
    func testFivePrintersCoveringEveryGroupOnThePrintersScreen() async throws {
        let ps = try await MockHub(ticking: false).printers()
        XCTAssertEqual(ps.count, 5)
        XCTAssertEqual(Set(ps.map(\.state)), [.printing, .paused, .error, .idle, .offline])
        XCTAssertTrue(ps.contains { $0.isOffline })
        XCTAssertEqual(ps.first { $0.id == "u1" }?.materials.count, 4)
    }

    func testFixturesSurviveAContractRoundTrip() async throws {
        let ps = try await MockHub(ticking: false).printers()
        let data = try HubCoding.makeEncoder().encode(ps)
        let back = try HubCoding.decode([Printer].self, from: data)
        XCTAssertEqual(back, ps)
    }

    func testRecordingFlagsAreInsideTheirRecordings() async throws {
        let hub = MockHub(ticking: false)
        for p in ["sv08-max", "u1", "a1"] {
            for r in try await hub.recordings(printerId: p) {
                let idx = try await hub.recordingIndex(jobId: r.jobId)
                XCTAssertFalse(idx.isEmpty)
                for f in r.flags {
                    XCTAssertGreaterThanOrEqual(f.at, idx.first!.at)
                    XCTAssertLessThanOrEqual(f.at, idx.last!.at.addingTimeInterval(1))
                }
            }
        }
    }

    func testMockImagesAreRealJPEGs() async throws {
        let hub = MockHub(ticking: false)
        let data = try await hub.imageData(urlString: "mock://frame/u1-0416/100")
        XCTAssertEqual(Array(data.prefix(2)), [0xFF, 0xD8])
        XCTAssertNotNil(UIImage(data: data))
    }
}

// MARK: - One camera view: live at the right edge, history to its left

@MainActor
final class OneCameraViewTests: XCTestCase {
    private func loaded(_ printer: String, job: String? = nil, openAtProblem: Bool = false) async -> PlaybackLoader {
        let l = PlaybackLoader(hub: MockHub(ticking: false), printerId: printer, preferredJobId: job, openAtProblem: openAtProblem)
        await l.load()
        return l
    }

    func testOpensLiveWhenAPrintIsBeingRecorded() async {
        let l = await loaded("sv08-max")
        XCTAssertTrue(l.isLive)
        l.stop()
    }

    func testDraggingLeftLeavesLiveAndDraggingBackToTheEdgeReturns() async {
        let l = await loaded("sv08-max")
        l.jump(toFraction: 0.4)
        XCTAssertFalse(l.isLive, "left of the edge is the recording")
        l.jump(toFraction: 1)
        XCTAssertTrue(l.isLive, "the right-hand edge is now")
        l.stop()
    }

    func testBackToLiveGetsOutOfHistoryFromEveryKindOfMove() async {
        let l = await loaded("u1", job: "u1-0417")      // the in-progress u1 print
        l.jumpToFirstProblem()
        XCTAssertFalse(l.isLive)
        await l.backToLive()
        XCTAssertTrue(l.isLive)
        XCTAssertEqual(l.selectedIndex, (l.model?.entries.count ?? 1) - 1)
        l.step(-3)
        XCTAssertFalse(l.isLive, "stepping back is history")
        await l.backToLive()
        XCTAssertTrue(l.isLive)
        l.stop()
    }

    func testBackToLiveFromAFinishedPrintSwitchesToTheRunningOne() async {
        let l = await loaded("u1", job: "u1-0416", openAtProblem: true)   // History: a finished, failed print
        XCTAssertFalse(l.isLive, "opened from History lands in the past")
        XCTAssertEqual(l.selected?.jobId, "u1-0416")
        await l.backToLive()
        XCTAssertTrue(l.isLive)
        XCTAssertEqual(l.selected?.jobId, "u1-0417")
        l.stop()
    }

    func testAnIdlePrinterStillOpensLiveWithOnlyOldRecordings() async {
        let l = await loaded("a1")                         // only a finished recording
        XCTAssertTrue(l.isLive)
        l.step(-1)
        XCTAssertFalse(l.isLive)
        l.step(1_000)                                      // the end of a FINISHED recording is not now
        XCTAssertFalse(l.isLive)
        await l.backToLive()
        XCTAssertTrue(l.isLive)
        l.stop()
    }

    func testNoRecordingMeansNoTimeline() async {
        let l = await loaded("k1-max")
        XCTAssertEqual(l.phase, .empty, "the screen shows the live picture and a not-recording line, no scrubber")
        XCTAssertNil(l.currentEntry)
    }
}

private final class Counter: @unchecked Sendable {
    private let lock = NSLock()
    private var n = 0
    var value: Int { lock.lock(); defer { lock.unlock() }; return n }
    func next() -> Int { lock.lock(); defer { lock.unlock() }; n += 1; return n }
}

/// A hub that answers a camera in a scripted way.
private final class CameraStubHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    let live: @Sendable () -> AsyncThrowingStream<Data, Error>
    init(live: @escaping @Sendable () -> AsyncThrowingStream<Data, Error>) { self.live = live }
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
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { live() }
    func health() async throws -> HubHealth { throw HubError.notFound }
}

@MainActor
final class DeadCameraTests: XCTestCase {
    private let hubWords = HubError.cameraUnavailable(reason: "The camera is not sending pictures.",
                                                       fix: "The printer's camera service may be off.")

    /// Runs the loader until it has answered once, then stops it.
    private func settle(_ hub: HubAPI) async -> LiveCameraLoader {
        let loader = LiveCameraLoader()
        let task = Task { await loader.run(hub: hub, url: "/v1/cameras/\(UUID().uuidString)/live", retryAfter: 50_000_000) }
        try? await Task.sleep(nanoseconds: 400_000_000)
        task.cancel()
        await task.value
        return loader
    }

    func testARefusedCameraSaysSoAndNeverSaysConnecting() async {
        let err = hubWords
        let loader = await settle(CameraStubHub { AsyncThrowingStream { $0.finish(throwing: err) } })
        XCTAssertEqual(loader.state, .unavailable(CameraProblem(reason: "The camera is not sending pictures.",
                                                                fix: "The printer's camera service may be off.")))
        XCTAssertNil(loader.frame)
    }

    func testStaysUnavailableAcrossRetriesInsteadOfFlippingBackToConnecting() async {
        let err = hubWords
        let loader = LiveCameraLoader()
        var seen: [LiveCameraState] = []
        let sub = loader.$state.sink { seen.append($0) }
        let hub = CameraStubHub { AsyncThrowingStream { $0.finish(throwing: err) } }
        let task = Task { await loader.run(hub: hub, url: UUID().uuidString, retryAfter: 20_000_000) }
        try? await Task.sleep(nanoseconds: 500_000_000)
        task.cancel(); await task.value
        sub.cancel()
        let firstRefusal = seen.firstIndex { if case .unavailable = $0 { return true } else { return false } }
        XCTAssertNotNil(firstRefusal)
        XCTAssertFalse(seen[(firstRefusal ?? 0)...].contains(.connecting), "after a refusal it must not go back to Connecting")
    }

    /// A Bambu H3C: the printer page's camera sat on "Connecting" until he tapped through, because the stream it opened
    /// never ended and never sent anything. A silent stream is reopened, and the new one's picture shows. MUTANT: delete
    /// the watchdog in `LiveCameraLoader.run`.
    func testASilentStreamIsReopenedAndTheNextOnesPictureShows() async {
        let opened = Counter()
        let jpeg = UIImage(systemName: "camera")!.pngData()!
        let hub = CameraStubHub {
            if opened.next() == 1 { return AsyncThrowingStream { _ in } }          // the dead connection: silence
            return AsyncThrowingStream { $0.yield(jpeg) }                         // a fresh one: a picture
        }
        let loader = LiveCameraLoader()
        let task = Task { await loader.run(hub: hub, url: "/v1/cameras/\(UUID().uuidString)/live", retryAfter: 50_000_000, stallAfter: 0.5) }
        try? await Task.sleep(nanoseconds: 3_000_000_000)
        task.cancel(); await task.value
        XCTAssertGreaterThanOrEqual(opened.value, 2, "the silent stream was never reopened")
        XCTAssertEqual(loader.state, .live)
        XCTAssertNotNil(loader.frame)
    }

    func testAStreamThatEndsWithoutAPictureIsNotConnecting() async {
        let loader = await settle(CameraStubHub { AsyncThrowingStream { $0.finish() } })
        XCTAssertEqual(loader.state, .unavailable(.stopped))
    }

    func testAnUnknownErrorGetsPlainWordsNotAnInternalToken() {
        let p = CameraProblem(error: HubError.server(status: 502, message: ""))
        XCTAssertEqual(p.reason, "The hub could not open this camera (error 502).")
        XCTAssertFalse(p.fix.isEmpty)
    }

    func testTheMockHubsDeadCameraCarriesTheHubsWords() async {
        let hub = MockHub(ticking: false, downCameras: ["u1"])
        do { for try await _ in hub.liveFrames(urlString: "mock://live/u1") { XCTFail("no frames expected") } }
        catch { XCTAssertEqual(error as? HubError, MockHub.cameraDownError) }
    }
}

/// The real client: what the hub's 503 turns into.
final class CameraHTTPTests: XCTestCase {
    private let body = #"{"reason": "camera returned HTTP 502", "fix": "The printer's camera service is not responding. It may be switched off."}"#

    override func setUp() { StubURLProtocol.reset() }
    override func tearDown() { StubURLProtocol.reset() }

    private func client() -> HTTPHubClient {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.protocolClasses = [StubURLProtocol.self]
        return HTTPHubClient(baseURL: URL(string: "http://hub.test")!, token: "t", session: StubURLProtocol.session(),
                             liveConfiguration: cfg)
    }

    func testASnapshot503IsACameraProblemWithTheHubsWordsNotTheKillSwitch() async {
        StubURLProtocol.handler = { _, _ in .init(503, self.body) }
        do { _ = try await client().imageData(urlString: "/v1/cameras/snapmaker-u1-cam/snapshot"); XCTFail("should throw") }
        catch {
            XCTAssertEqual(error as? HubError, .cameraUnavailable(
                reason: "camera returned HTTP 502",
                fix: "The printer's camera service is not responding. It may be switched off."))
        }
    }

    func testTheLiveStreamsRefusalKeepsItsReasonAndFix() async {
        StubURLProtocol.handler = { _, _ in .init(503, #"{"reason": "The camera is not sending pictures.", "fix": "The printer's camera service may be off."}"#) }
        do { for try await _ in client().liveFrames(urlString: "/v1/cameras/snapmaker-u1-cam/live") { XCTFail("no frames") } ; XCTFail("should throw") }
        catch {
            XCTAssertEqual(error as? HubError, .cameraUnavailable(reason: "The camera is not sending pictures.",
                                                                  fix: "The printer's camera service may be off."))
        }
    }

    func testABodylessFailureStillSaysSomethingPlain() {
        let e = HTTPHubClient.cameraFailure(status: 500, data: Data())
        XCTAssertEqual(e, .server(status: 500, message: ""))
        XCTAssertEqual(CameraProblem(error: e).reason, "The hub could not open this camera (error 500).")
    }
}

/// The words the hub's recorder really writes into a recording (`recorder.py`, `_end`): complete,
/// cancelled, error, unknown, and NULL while still open. Never success/failed/in_progress.
final class RecordingOutcomeTests: XCTestCase {
    private let t = Date(timeIntervalSince1970: 1_790_000_000)

    func testEveryWordTheRecorderWritesGetsPlainEnglish() {
        let closed = t.addingTimeInterval(60)
        XCTAssertEqual(RecordingOutcome(outcome: "complete", endedAt: closed).label(in: .clip), "Finished")
        XCTAssertEqual(RecordingOutcome(outcome: "cancelled", endedAt: closed).label(in: .clip), "Cancelled")
        XCTAssertEqual(RecordingOutcome(outcome: "error", endedAt: closed).label(in: .clip), "Failed")
        XCTAssertEqual(RecordingOutcome(outcome: "unknown", endedAt: closed).label(in: .clip), "Result not recorded")
        XCTAssertEqual(RecordingOutcome(outcome: "", endedAt: nil).label(in: .clip), "Recording", "NULL outcome, still open")
    }

    func testNoRawTokenEverReachesTheScreen() {
        for word in ["complete", "cancelled", "error", "unknown", "", "something_new", "success", "failed", "in_progress"] {
            for end in [nil, t] as [Date?] {
                let label = RecordingOutcome(outcome: word, endedAt: end).label(in: .clip)
                XCTAssertFalse(label.contains("_"), label)
                XCTAssertFalse(["complete", "cancelled", "error", "unknown"].contains(label), label)
            }
        }
    }

    func testARealNullOutcomeDecodesAsStillRecording() throws {
        let json = #"[{"job_id":"j","file":"a.gcode","started_at":"2025-08-29T08:00:00Z","ended_at":null,"outcome":null,"frames":1,"has_video":false,"flags":[]}]"#
        let r = try HubCoding.decode([Recording].self, from: Data(json.utf8))
        XCTAssertEqual(r[0].outcomeKind, .recording)
    }

    func testTheMockSpeaksTheRecordersLanguage() async throws {
        let hub = MockHub(ticking: false)
        var kinds = Set<String>()
        for p in ["sv08-max", "u1", "a1"] {
            for r in try await hub.recordings(printerId: p) { kinds.insert(r.outcome) }
        }
        XCTAssertEqual(kinds, ["", "complete", "error"])
    }
}

// MARK: - A long recording over the relay

/// A hub's recording index as the relay sees it. The numbers are measured, not guessed: an entry is about 205 bytes of
/// JSON and 274 sealed, the relay refuses a frame over 1 MiB (the hub stops at 1,040,384), so about 3,800 entries is
/// the most one answer can hold and a 14,364-picture print is 3.95 MB. `ceiling` is that, in entries.
private final class IndexingHub {
    static let ceiling = 3_800
    static let t0 = 1_790_000_000
    let total: Int
    /// A hub that predates `limit` ignores it. `max` is older still and is honoured by both.
    let understandsLimit: Bool
    /// A recording with no `ended_at` is still being recorded, which is what starts the loader's refresh.
    var inProgress = false
    private(set) var asked: [[String: String]] = []
    private let lock = NSLock()

    init(total: Int, understandsLimit: Bool = true) { self.total = total; self.understandsLimit = understandsLimit }

    var requests: [[String: String]] { lock.lock(); defer { lock.unlock() }; return asked }

    private static func iso(_ s: Int) -> String {
        let f = ISO8601DateFormatter(); f.formatOptions = [.withInternetDateTime]
        return f.string(from: Date(timeIntervalSince1970: Double(s)))
    }

    func answer(_ method: String, _ path: String, _ query: [String: String], _ body: Any) -> (Int, Any) {
        if path.hasSuffix("/recordings") {
            return (200, [["job_id": "j1", "file": "f.gcode", "started_at": Self.iso(Self.t0), "ended_at": (inProgress ? NSNull() : Self.iso(Self.t0 + 2 * total) as Any),
                           "outcome": "complete", "frames": total, "has_video": false, "flags": [Any]()]])
        }
        guard path == "/v1/recordings/j1/index" else { return (404, ["reason": "no", "fix": ""]) }
        lock.lock(); asked.append(query); lock.unlock()
        var idx = Array(0..<total)
        if let from = query["from"], let ms = Int(from) { idx = idx.filter { (Self.t0 + 2 * $0) * 1000 >= ms } }
        if let m = query["max"], let cap = Int(m), idx.count > cap, cap >= 2 {
            let n = idx.count
            idx = (0..<cap).map { idx[Int((Double($0) * Double(n - 1) / Double(cap - 1)).rounded())] }
        }
        if understandsLimit, let l = query["limit"], let cap = Int(l) { idx = Array(idx.prefix(cap)) }
        if idx.count > Self.ceiling {
            return (413, ["reason": "That answer is too large to send to your phone from outside your home network.",
                          "fix": "Open PrinterPilot on the same Wi-Fi as your Mac to see it."])
        }
        return (200, idx.map { i in
            let at = Self.iso(Self.t0 + 2 * i)
            return ["at": at, "layer": i / 80, "state": "printing",
                    "thumb_url": "/v1/recordings/j1/thumb/\(at)", "frame_url": "/v1/recordings/j1/frame/\(at)"] as [String: Any]
        })
    }
}

@MainActor
final class LongRecordingOverTheRelayTests: XCTestCase {
    private var relay = FakeRelay()
    private var transport: RelayTransport!
    private var client: RelayHubClient!

    private func connect(_ hub: IndexingHub) async throws {
        let me = RelayIdentity()
        relay = FakeRelay()
        relay.handler = { m, p, q, b in hub.answer(m, p, q, b) }
        transport = RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: relay, config: .fast())
        await transport.start()
        let up = await transport.waitUntilConnected(timeout: 3)
        XCTAssertTrue(up)
        client = RelayHubClient(transport: transport)
    }

    override func tearDown() async throws { await transport?.stop() }

    /// THE REPORT. 14,364 pictures is the print the user lost a hundred keyrings on.
    func testAFourteenThousandPictureRecordingLoadsWholeOverTheRelay() async throws {
        let hub = IndexingHub(total: 14_364)
        try await connect(hub)
        let entries = try await client.recordingIndex(jobId: "j1")
        XCTAssertEqual(entries.count, 14_364, "the same content the home network returns in one answer, not a thinned one")
        XCTAssertEqual(entries.first?.at, Date(timeIntervalSince1970: Double(IndexingHub.t0)))
        XCTAssertEqual(entries.last?.at, Date(timeIntervalSince1970: Double(IndexingHub.t0 + 2 * 14_363)))
        XCTAssertEqual(Set(entries.map(\.at)).count, entries.count, "no picture twice, and every one of these (all in different seconds) present. The paging guarantee is: no gap, possible overlap that is dropped. Two frames in the SAME second cut across a page would lose the second, which is harmless because the hub names frames to the second, so both carry the same at, thumb_url and frame_url")
        XCTAssertTrue(zip(entries, entries.dropFirst()).allSatisfy { $0.at < $1.at }, "in time order")
        XCTAssertGreaterThan(hub.requests.count, 1, "it took more than one answer")
        XCTAssertTrue(hub.requests.allSatisfy { $0["limit"] == String(RecordingPaging.pageSize) })
    }

    /// THE LINE THAT COSTS THE USER MONEY. A print still recording is refreshed every 15 s while he watches from away; the whole
    /// index of a long print is ~4 MB, so a refresh must ask for the new end only. REVERT: make the loader refetch the whole
    /// index and a second request without `from` appears.
    func testARefreshOfAGrowingRecordingNeverRefetchesTheWholeIndex() async throws {
        let hub = IndexingHub(total: 5_000)
        hub.inProgress = true
        try await connect(hub)
        let loader = PlaybackLoader(hub: client, printerId: "p", refreshEvery: 100_000_000)
        await loader.load()
        XCTAssertEqual(loader.phase, .ready)
        XCTAssertEqual(loader.model?.entries.count, 5_000)
        let walk = hub.requests.count                                  // the initial walk: a thinned first paint, then 3 pages
        var waited = 0
        while hub.requests.count < walk + 3 && waited < 100 { try await Task.sleep(nanoseconds: 100_000_000); waited += 1 }
        loader.stop()
        let after = Array(hub.requests.dropFirst(walk))
        XCTAssertGreaterThanOrEqual(after.count, 3, "the refresh actually ran (otherwise this test checks nothing)")
        XCTAssertTrue(after.allSatisfy { $0["from"] != nil }, "every refresh asks from where it left off: \(after)")
        // Since #220 the screen paints first from a THINNED index (`max`, ~400 frames, ~100 KB) and then walks the whole one
        // once. The thinned ask also has no `from`, so it is counted on its own: one of it, at most the first-paint size.
        let whole = hub.requests.filter { $0["from"] == nil && $0["max"] == nil }
        let thinned = hub.requests.filter { $0["max"] != nil }
        XCTAssertEqual(whole.count, 1, "the whole index is fetched once: \(hub.requests.filter { $0["from"] == nil })")
        XCTAssertEqual(thinned.count, 1, "one thinned first paint, never repeated by a refresh: \(thinned)")
        XCTAssertTrue(thinned.allSatisfy { Int($0["max"] ?? "") ?? .max <= PlaybackLoader.firstPaintFrames }, "\(thinned)")
        XCTAssertTrue(after.allSatisfy { $0["max"] == nil }, "a refresh never re-asks the thinned index: \(after)")
        XCTAssertEqual(loader.model?.entries.count, 5_000, "nothing doubled by the merge")
    }

    /// The screen, end to end: a long recording opens ready, with every picture to scrub through.
    func testThePlaybackScreenOpensALongRecordingOverTheRelay() async throws {
        try await connect(IndexingHub(total: 9_000))
        let loader = PlaybackLoader(hub: client, printerId: "p")
        await loader.load()
        XCTAssertEqual(loader.phase, .ready)
        XCTAssertEqual(loader.model?.entries.count, 9_000)
    }

    /// A hub that predates `limit` ignores it. Short prints are unaffected; a long one is answered thinned rather than
    /// with an apology, because that is the most such a hub can send.
    func testAnOlderHubStillGetsALongRecordingOnScreenThinned() async throws {
        try await connect(IndexingHub(total: 14_364, understandsLimit: false))
        let entries = try await client.recordingIndex(jobId: "j1")
        XCTAssertEqual(entries.count, RecordingPaging.fallbackThinnedTo)
        XCTAssertEqual(entries.first?.at, Date(timeIntervalSince1970: Double(IndexingHub.t0)))
        XCTAssertEqual(entries.last?.at, Date(timeIntervalSince1970: Double(IndexingHub.t0 + 2 * 14_363)), "ends where the print ended")
    }

    func testAnOlderHubAnswersAShortRecordingWhole() async throws {
        try await connect(IndexingHub(total: 1_500, understandsLimit: false))
        let entries = try await client.recordingIndex(jobId: "j1")
        XCTAssertEqual(entries.count, 1_500)
    }

    /// A refresh of a growing recording asks for the new end, not the whole index every 15 seconds.
    func testRefreshAsksOnlyForTheNewEnd() async throws {
        let hub = IndexingHub(total: 9_000)
        try await connect(hub)
        let since = Date(timeIntervalSince1970: Double(IndexingHub.t0 + 2 * 8_990))
        let tail = try await client.recordingIndex(jobId: "j1", since: since)
        XCTAssertEqual(tail.count, 10, "pictures 8,990 through 8,999")
        XCTAssertEqual(tail.first?.at, since, "the picture it already holds comes back once, for the caller to drop")
        XCTAssertEqual(hub.requests.count, 1)
    }

    func testASizeFailureOffersNoTryAgain() async throws {
        // Every answer too big, whatever is asked: not a paging problem, so the paging fallback cannot rescue it.
        let me = RelayIdentity()
        relay = FakeRelay()
        relay.handler = { _, path, _, _ -> (Int, Any) in
            if path.hasSuffix("/recordings") {
                let row: [String: Any] = ["job_id": "j1", "file": "f", "started_at": "2025-09-08T10:00:00Z", "ended_at": NSNull(),
                                          "outcome": "", "frames": 5, "has_video": false, "flags": [Any]()]
                return (200, [row])
            }
            return (413, ["reason": "That answer is too large to send to your phone from outside your home network.",
                          "fix": "Open PrinterPilot on the same Wi-Fi as your Mac to see it."])
        }
        transport = RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: relay, config: .fast())
        await transport.start()
        let up = await transport.waitUntilConnected(timeout: 3)
        XCTAssertTrue(up)
        client = RelayHubClient(transport: transport)
        let loader = PlaybackLoader(hub: client, printerId: "p")
        await loader.load()
        guard case .failed(let words) = loader.phase else { return XCTFail("expected a failure, got \(loader.phase)") }
        XCTAssertTrue(words.contains("same Wi-Fi as your Mac"), words)
        XCTAssertFalse(loader.failureCanRetry, "the same request is the same size next time")
    }

    func testOnlySizeAndTransportLimitsRuleOutARetry() {
        XCTAssertFalse(HubError.server(status: 413, message: "x").retryCanHelp)
        XCTAssertFalse(HubError.needsDirectConnection("x").retryCanHelp)
        XCTAssertTrue(HubError.server(status: 500, message: "x").retryCanHelp)
        XCTAssertTrue(HubError.transport("x").retryCanHelp)
    }
}

final class RecordingPagingTests: XCTestCase {
    private func entry(_ s: Int) -> IndexEntry {
        IndexEntry(at: Date(timeIntervalSince1970: Double(s)), layer: nil, state: .printing, thumbUrl: "t\(s)", frameUrl: "f\(s)")
    }

    func testFromIsEpochMilliseconds() {
        XCTAssertEqual(RecordingPaging.fromParameter(Date(timeIntervalSince1970: 1_755_526_400.4)), "1755526400400")
    }

    func testAnEmptyRecordingIsOneAskAndNothing() async throws {
        var asks = 0
        let r = try await RecordingPaging.collect(since: nil, pageSize: 10) { _, _ in asks += 1; return [] }
        XCTAssertEqual(r, []); XCTAssertEqual(asks, 1)
    }

    func testAnExactMultipleOfThePageEndsOnTheEmptyExtraPage() async throws {
        let all = (0..<20).map(entry)
        let r = try await RecordingPaging.collect(since: nil, pageSize: 10) { from, limit in
            let lo = from.flatMap { Int($0) }.map { $0 / 1000 } ?? 0
            return Array(all.filter { Int($0.at.timeIntervalSince1970) >= lo }.prefix(limit))
        }
        XCTAssertEqual(r.map(\.thumbUrl), all.map(\.thumbUrl))
    }
}

/// A hub whose FULL index is slow (a long print's 11,000 entries) and whose thinned one is quick.
private final class SlowFullIndexHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    let t0 = Date(timeIntervalSince1970: 1_790_000_000)
    let total = 5_000
    private let lock = NSLock()
    private var released = false
    private(set) var fullAsked = false
    func release() { lock.lock(); released = true; lock.unlock() }
    private var isReleased: Bool { lock.lock(); defer { lock.unlock() }; return released }
    func entries(_ n: Int) -> [IndexEntry] {
        (0..<n).map { i in
            let at = t0.addingTimeInterval(Double(i) * Double(total) / Double(n))
            return IndexEntry(at: at, layer: i, state: .printing, thumbUrl: "t\(i)", frameUrl: "f\(i)")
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
    func recordings(printerId: String) async throws -> [Recording] {
        [Recording(jobId: "j", file: "f", startedAt: t0, endedAt: nil, outcome: "", frames: total, hasVideo: false, flags: [])]
    }
    func recordingIndex(jobId: String, maxFrames: Int) async throws -> [IndexEntry] { entries(maxFrames) }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] {
        fullAsked = true
        while !isReleased { try await Task.sleep(nanoseconds: 5_000_000) }
        return entries(total)
    }
    func imageData(urlString: String) async throws -> Data { Data() }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func health() async throws -> HubHealth { throw HubError.notFound }
}

@MainActor
final class CameraOpensBeforeTheFullIndexTests: XCTestCase {
    func testTheCameraIsReadyOnTheThinnedIndexWhileTheFullOneIsStillComing() async {
        let hub = SlowFullIndexHub()
        let l = PlaybackLoader(hub: hub, printerId: "p", refreshEvery: 3_600_000_000_000)
        let task = Task { await l.load() }
        for _ in 0..<200 where l.phase != .ready { try? await Task.sleep(nanoseconds: 10_000_000) }
        XCTAssertEqual(l.phase, .ready, "it must not wait for the full index")
        XCTAssertEqual(l.model?.entries.count, PlaybackLoader.firstPaintFrames)
        XCTAssertTrue(l.isLive)
        XCTAssertEqual(l.selectedIndex, PlaybackLoader.firstPaintFrames - 1, "opens on the newest frame")
        hub.release()
        await task.value
        XCTAssertEqual(l.model?.entries.count, hub.total, "then the whole index replaces it")
        XCTAssertEqual(l.selectedIndex, hub.total - 1, "still on the newest frame")
        l.stop()
    }
}

// MARK: - The camera switcher (the hub's "Additional cameras")

/// A hub that remembers which camera addresses it was asked for.
private final class RecordingCameraHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    private let lock = NSLock()
    private var _live: [String] = []
    private var _stills: [String] = []
    var liveAsked: [String] { lock.lock(); defer { lock.unlock() }; return _live }
    var stillsAsked: [String] { lock.lock(); defer { lock.unlock() }; return _stills }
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
    func imageData(urlString: String) async throws -> Data {
        lock.lock(); _stills.append(urlString); lock.unlock(); throw HubError.notFound
    }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> {
        lock.lock(); _live.append(urlString); lock.unlock()
        return AsyncThrowingStream { _ in }          // connected, no pictures yet
    }
    func health() async throws -> HubHealth { throw HubError.notFound }
}

@MainActor
final class CameraSwitcherTests: XCTestCase {
    /// The contract's shape, verbatim: the printer's own camera, then an extra (`extra`, `kind`, `id` = `<printer>-xcam-<slug>`).
    static let twoCameras = #"""
    {"id": "sv08-max", "name": "SV08 Max", "family": "moonraker", "brand": "Sovol", "model": "SV08 Max", "shape": "corexy_enclosed", "tier": "full",
     "online": true, "state": "idle", "capabilities": [], "materials": [],
     "cameras": [
       {"id": "sv08-max-cam", "name": "Printer", "live_url": "/v1/cameras/sv08-max-cam/live", "snapshot_url": "/v1/cameras/sv08-max-cam/snapshot"},
       {"id": "sv08-max-xcam-front", "name": "Front", "live_url": "/v1/cameras/sv08-max-xcam-front/live",
        "snapshot_url": "/v1/cameras/sv08-max-xcam-front/snapshot", "extra": true, "kind": "rtsp"}
     ]}
    """#

    private func printer(_ json: String) throws -> Printer { try HubCoding.decode(Printer.self, from: Data(json.utf8)) }

    private func oneCamera() throws -> Printer {
        let one = Self.twoCameras.replacingOccurrences(
            of: #"(?s),\s*\{"id": "sv08-max-xcam-front".*?\}\s*\]"#, with: "]", options: .regularExpression)
        return try printer(one)
    }

    func testAListWithOneCameraDecodesAndAListWithTwoKeepsTheOrderAndTheExtraMark() throws {
        let one = try oneCamera()
        XCTAssertEqual(one.cameras.map(\.id), ["sv08-max-cam"])
        XCTAssertNil(one.cameras[0].extra, "an older hub sends no extra field")
        let two = try printer(Self.twoCameras)
        XCTAssertEqual(two.cameras.map(\.name), ["Printer", "Front"])
        XCTAssertEqual(two.cameras[1].extra, true)
        XCTAssertEqual(two.cameras[1].kind, "rtsp")
        XCTAssertEqual(two.cameras[1].liveUrl, "/v1/cameras/sv08-max-xcam-front/live")
    }

    func testTheSwitcherIsOnlyForMoreThanOneCamera() throws {
        XCTAssertFalse(CameraSwitcherLogic.showsSwitcher(cameras: []))
        XCTAssertFalse(CameraSwitcherLogic.showsSwitcher(cameras: try oneCamera().cameras))
        XCTAssertTrue(CameraSwitcherLogic.showsSwitcher(cameras: try printer(Self.twoCameras).cameras))
    }

    func testTheChosenCameraIsTheOneShownAndNothingChosenKeepsTheFirst() throws {
        let cams = try printer(Self.twoCameras).cameras
        XCTAssertEqual(CameraSwitcherLogic.selected(in: cams, id: nil, fallback: cams[0]).id, "sv08-max-cam")
        XCTAssertEqual(CameraSwitcherLogic.selected(in: cams, id: "sv08-max-xcam-front", fallback: cams[0]).id, "sv08-max-xcam-front")
        XCTAssertEqual(CameraSwitcherLogic.selected(in: cams, id: "gone", fallback: cams[0]).id, "sv08-max-cam")
        XCTAssertFalse(CameraSwitcherLogic.hasRecording(cams[1], in: cams), "an extra camera is never recorded")
        XCTAssertTrue(CameraSwitcherLogic.hasRecording(cams[0], in: cams))
    }

    private func host(_ p: Printer, opening cam: Printer.Camera, hub: RecordingCameraHub) -> UIWindow {
        let app = AppModel(hub: hub)
        let h = UIHostingController(rootView: CameraFullScreenView(printer: p, camera: cam)
            .environmentObject(app).environmentObject(app.store))
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        window.rootViewController = h
        window.makeKeyAndVisible()
        return window
    }

    private func segmented(in v: UIView) -> UISegmentedControl? {
        if let s = v as? UISegmentedControl { return s }
        for sub in v.subviews { if let s = segmented(in: sub) { return s } }
        return nil
    }

    func testTheScreenShowsTheSwitcherForTwoCamerasAndAsksForTheSelectedCamerasAddress() async throws {
        let p = try printer(Self.twoCameras)
        let hub = RecordingCameraHub()
        let w = host(p, opening: p.cameras[1], hub: hub)       // opened on the extra
        defer { w.isHidden = true }
        try await Task.sleep(nanoseconds: 600_000_000)
        let seg = try XCTUnwrap(segmented(in: w), "two cameras: a switcher")
        XCTAssertEqual((0..<seg.numberOfSegments).compactMap { seg.titleForSegment(at: $0) }, ["Printer", "Front"])
        XCTAssertEqual(seg.selectedSegmentIndex, 1)
        XCTAssertTrue(hub.liveAsked.contains("/v1/cameras/sv08-max-xcam-front/live"), "asked: \(hub.liveAsked)")
        XCTAssertFalse(hub.liveAsked.contains("/v1/cameras/sv08-max-cam/live"), "only the selected camera is asked for")
        XCTAssertTrue(hub.stillsAsked.contains("/v1/cameras/sv08-max-xcam-front/snapshot"), "asked: \(hub.stillsAsked)")
    }

    func testChoosingTheOtherSegmentSwitchesTheRequestToThatCamera() async throws {
        let p = try printer(Self.twoCameras)
        let hub = RecordingCameraHub()
        let w = host(p, opening: p.cameras[0], hub: hub)
        defer { w.isHidden = true }
        try await Task.sleep(nanoseconds: 600_000_000)
        XCTAssertTrue(hub.liveAsked.contains("/v1/cameras/sv08-max-cam/live"), "starts on cameras[0]")
        let seg = try XCTUnwrap(segmented(in: w))
        seg.selectedSegmentIndex = 1
        seg.sendActions(for: .valueChanged)
        try await Task.sleep(nanoseconds: 800_000_000)
        XCTAssertTrue(hub.liveAsked.contains("/v1/cameras/sv08-max-xcam-front/live"), "asked: \(hub.liveAsked)")
    }

    func testOneCameraHasNoSwitcherAndAsksForItsOwnAddress() async throws {
        let p = try oneCamera()
        let hub = RecordingCameraHub()
        let w = host(p, opening: p.cameras[0], hub: hub)
        defer { w.isHidden = true }
        try await Task.sleep(nanoseconds: 600_000_000)
        XCTAssertNil(segmented(in: w), "one camera: no switcher at all")
        XCTAssertEqual(Set(hub.liveAsked), ["/v1/cameras/sv08-max-cam/live"])
    }
}

/// A hub whose pictures never arrive: the relay connection that died while the app was in the background.
private final class DeadPictureHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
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
    func imageData(urlString: String) async throws -> Data { throw URLError(.timedOut) }
    func printPicture(urlString: String) async throws -> HubPicture { throw URLError(.timedOut) }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { _ in } }
    func health() async throws -> HubHealth { throw HubError.notFound }
}

@MainActor
final class PictureReconnectTests: XCTestCase {
    /// A Bambu H3C: the Status card asked for the print's picture through the relay just before the app switched to home Wi-Fi,
    /// got nothing, and never asked again, so it stayed blank while the hub held the picture. A tile asks again when the app's hub
    /// connection changes.
    /// MUTANT: key `FilePicture`'s `.task` on `request` alone again.
    func testAPictureThatFailedOnTheOldConnectionIsAskedAgainOnTheNewOne() async throws {
        let app = AppModel(hub: DeadPictureHub())
        // A URL MockHub answers with a picture (its hash avoids the one-in-five "no picture" answers).
        let url = (0..<40).map { "/v1/printers/p\($0)/job/picture" }.first { u in
            let n = u.unicodeScalars.reduce(0) { ($0 &* 31 &+ Int($1.value)) & 0xFFFF }
            return !(n % 7 == 6 || n % 5 == 4)
        }!
        let req = PictureRequest(url: url, kind: "gcode", cacheable: false, revalidates: true, identity: "Dragon.gcode")
        let h = UIHostingController(rootView: FilePicture(request: req, width: 200).environmentObject(app).environmentObject(app.store))
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(x: 0, y: 0, width: 300, height: 300)
        window.rootViewController = h
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        try await Task.sleep(nanoseconds: 1_500_000_000)
        let before = pixels(window)
        app.useDemoHub()                                   // the phone's connection changes
        var changed = 0.0
        let deadline = Date().addingTimeInterval(8)
        while Date() < deadline {
            try await Task.sleep(nanoseconds: 300_000_000)
            changed = difference(before, pixels(window))
            if changed > 0.1 { break }
        }
        XCTAssertGreaterThan(changed, 0.1, "the tile never asked the new connection: it still looks the same (\(changed))")
    }

    private func pixels(_ window: UIWindow) -> [UInt8] {
        let img = UIGraphicsImageRenderer(bounds: CGRect(x: 0, y: 0, width: 300, height: 300))
            .image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
        guard let cg = img.cgImage, let data = cg.dataProvider?.data, let p = CFDataGetBytePtr(data) else { return [] }
        let bpp = cg.bitsPerPixel / 8, row = cg.bytesPerRow
        var out: [UInt8] = []
        for y in stride(from: 0, to: cg.height, by: 4) {
            for x in stride(from: 0, to: cg.width, by: 4) { let i = y * row + x * bpp; out += [p[i], p[i + 1], p[i + 2]] }
        }
        return out
    }

    /// The share of sampled pixels that changed noticeably.
    private func difference(_ a: [UInt8], _ b: [UInt8]) -> Double {
        guard a.count == b.count, !a.isEmpty else { return 0 }
        var hit = 0
        for i in stride(from: 0, to: a.count, by: 3) {
            if abs(Int(a[i]) - Int(b[i])) + abs(Int(a[i + 1]) - Int(b[i + 1])) + abs(Int(a[i + 2]) - Int(b[i + 2])) > 60 { hit += 1 }
        }
        return Double(hit) / Double(a.count / 3)
    }
}
