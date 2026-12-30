import XCTest
@testable import PrinterPilot

/// A past print's timelapse and what it was made with. Each test names the MUTATION that turns it red.
final class PrintTimelapseTests: XCTestCase {
    // The hub's real shapes (hub/printerpilot_hub/timelapse.py, print_facts.py).
    private let ready = #"{"print_id":"sv08-max-1","state":"ready","source":"hub","video_url":"/v1/prints/sv08-max-1/timelapse/video","bytes":6933657,"seconds":50.0,"frames":1200,"message":"Timelapse ready.","note":"Made from the hub's own camera pictures (about one in every 2, sped up).","how_to_enable":null}"#
    private let none = #"{"print_id":"sv08-max-2","state":"none","source":null,"video_url":null,"message":"There is no timelapse for this print. The printer did not make a timelapse of this print.","how_to_enable":"Switch Enabled on in Mainsail."}"#

    func testDecodesTheHubsAnswersAndAnUnknownStateIsKeptAsNotReady() throws {
        let r = try HubCoding.decode(PrintTimelapse.self, from: Data(ready.utf8))
        XCTAssertEqual(r.state, .ready); XCTAssertEqual(r.seconds, 50); XCTAssertEqual(r.source, "hub")
        let n = try HubCoding.decode(PrintTimelapse.self, from: Data(none.utf8))
        XCTAssertEqual(n.howToEnable, "Switch Enabled on in Mainsail.")
        let odd = try HubCoding.decode(PrintTimelapse.self, from: Data(#"{"print_id":"x","state":"something_new"}"#.utf8))
        XCTAssertEqual(odd.state, .unknown, "a newer hub's word must not fail the screen")
    }

    /// MUTATION: map `.none` to `.working` and a print with no timelapse spins forever.
    func testTheCardSaysWhyThereIsNoneAndHowToGetOne() throws {
        let n = try HubCoding.decode(PrintTimelapse.self, from: Data(none.utf8))
        guard case .none(let why, let how) = PrintTimelapseLogic.shown(n, hubReached: true) else { return XCTFail() }
        XCTAssertTrue(why.contains("did not make a timelapse")); XCTAssertEqual(how, "Switch Enabled on in Mainsail.")
        XCTAssertFalse(PrintTimelapseLogic.shouldPoll(n))
        XCTAssertTrue(PrintTimelapseLogic.shouldPoll(PrintTimelapse(printId: "x", state: .building)))
        XCTAssertTrue(PrintTimelapseLogic.shouldPoll(nil))
        guard case .fetch = PrintTimelapseLogic.shown(try HubCoding.decode(PrintTimelapse.self, from: Data(ready.utf8)), hubReached: true) else { return XCTFail() }
        guard case .none = PrintTimelapseLogic.shown(nil, hubReached: false) else { return XCTFail("no hub is a sentence, not a spinner") }
    }

    func testLengthAndFactWords() {
        XCTAssertEqual(PrintTimelapseLogic.lengthText(seconds: 50, bytes: nil), "50 s")
        XCTAssertEqual(PrintTimelapseLogic.lengthText(seconds: 125, bytes: nil), "2 min 05 s")
        XCTAssertNil(PrintTimelapseLogic.lengthText(seconds: nil, bytes: nil))
        let f = PrintFacts(available: true, filaments: [.init(slot: 1, grams: 36.9, colour: "#39FF14", type: "PLA")], totalGrams: 36.9,
                           layerHeightMm: 0.2, firstLayerHeightMm: 0.28, layers: 654, nozzleC: 220, nozzleFirstLayerC: 225,
                           bedC: 65, bedFirstLayerC: 65, bedPlate: "Textured PEI Plate")
        let lines = Dictionary(uniqueKeysWithValues: PrintTimelapseLogic.factLines(f).map { ($0.label, $0.value) })
        XCTAssertEqual(lines["Layer height"], "0.2 mm, first layer 0.28 mm")
        XCTAssertEqual(lines["Nozzle"], "220 °C, first layer 225 °C")
        XCTAssertEqual(lines["Bed"], "65 °C (Textured PEI Plate)", "an equal first layer is not repeated")
        XCTAssertEqual(lines["Layers"], "654")
        XCTAssertEqual(PrintTimelapseLogic.gramsText(125.5), "125.5 g")
        XCTAssertTrue(PrintTimelapseLogic.factLines(PrintFacts(available: true)).isEmpty, "a field the hub did not send is not invented")
    }

    /// The real client against the hub's own paths. MUTATION: any wrong path, or a missing `retry`, in HTTPHubClient.
    func testTheDirectClientUsesTheHubsOwnRoutes() async throws {
        StubURLProtocol.reset()
        StubURLProtocol.handler = { req, _ in
            switch req.url?.path ?? "" {
            case "/v1/prints/sv08-max-1/timelapse": return .init(200, self.ready)
            case "/v1/prints/sv08-max-1/facts": return .init(200, ##"{"available":true,"filaments":[{"slot":2,"grams":125.5,"colour":"#8BD5EE","type":"PLA"}],"total_grams":125.5,"layer_height_mm":0.2}"##)
            case "/v1/prints/sv08-max-1/timelapse/video": return .init(200, "FAKE-MP4-BYTES")
            default: return .init(404)
            }
        }
        let c = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
        let t = try await c.printTimelapse(printId: "sv08-max-1", retry: true)
        XCTAssertEqual(t.state, .ready)
        let f = try await c.printFacts(printId: "sv08-max-1")
        XCTAssertEqual(f.filaments.first?.grams, 125.5); XCTAssertEqual(f.layerHeightMm, 0.2)
        try? FileManager.default.removeItem(at: PrintTimelapseWire.localFile(printId: "sv08-max-1"))
        let url = try await c.downloadPrintTimelapse(printId: "sv08-max-1")
        XCTAssertEqual(try Data(contentsOf: url), Data("FAKE-MP4-BYTES".utf8)); XCTAssertEqual(url.pathExtension, "mp4")
        let seen = StubURLProtocol.seen.map { "\($0.request.httpMethod ?? "") \($0.request.url?.path ?? "")\($0.request.url?.query.map { "?" + $0 } ?? "")" }
        XCTAssertEqual(seen, ["GET /v1/prints/sv08-max-1/timelapse?retry=1", "GET /v1/prints/sv08-max-1/facts",
                              "GET /v1/prints/sv08-max-1/timelapse/video"])
        try? FileManager.default.removeItem(at: url)
    }

    // --- away from home: the video comes over the relay in pieces

    /// MUTATION: have `assemble` skip the offset check, drop a piece, or stop one piece early: the bytes differ or it throws.
    func testThePiecesAreJoinedBackIntoTheWholeFile() async throws {
        let whole = Data((0..<800_000).map { UInt8($0 % 251) })
        let dest = FileManager.default.temporaryDirectory.appendingPathComponent("pp-assemble-\(UUID().uuidString).mp4")
        var asked: [Int] = []
        try await TimelapseRelay.assemble(dest: dest) { offset in
            asked.append(offset)
            let end = min(whole.count, offset + TimelapseRelay.chunk)
            return TimelapsePart(offset: offset, total: whole.count, dataB64: whole[offset..<end].base64EncodedString())
        }
        XCTAssertEqual(try Data(contentsOf: dest), whole)
        XCTAssertEqual(asked, [0, TimelapseRelay.chunk, 2 * TimelapseRelay.chunk])
        try? FileManager.default.removeItem(at: dest)
    }

    func testAPieceOutOfOrderIsRefusedNotWrittenAsIfItWereRight() async {
        let dest = FileManager.default.temporaryDirectory.appendingPathComponent("pp-assemble-\(UUID().uuidString).mp4")
        do {
            try await TimelapseRelay.assemble(dest: dest) { _ in TimelapsePart(offset: 5, total: 10, dataB64: Data([1, 2]).base64EncodedString()) }
            XCTFail("a piece from the wrong place must not be accepted")
        } catch { XCTAssertFalse(FileManager.default.fileExists(atPath: dest.path), "no half file is left behind") }
    }

    /// The REAL relay client over the fake relay, asking the hub's own part route. MUTATION: ask `/timelapse/video` (direct only) or
    /// forget the offset query: the bytes or the paths differ.
    @MainActor func testTheRelayClientFetchesTheVideoFromTheHubsPartRoute() async throws {
        let whole = Data((0..<500_000).map { UInt8($0 % 241) })
        let relay = FakeRelay()
        let me = RelayIdentity()
        relay.handler = { _, path, query, _ in
            guard path == "/v1/prints/p-relay/timelapse/part", let off = Int(query["offset"] ?? "") else { return (404, ["reason": "no", "fix": ""]) }
            let end = min(whole.count, off + TimelapseRelay.chunk)
            return (200, ["offset": off, "total": whole.count, "data_b64": whole[off..<end].base64EncodedString()])
        }
        let transport = RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: relay, config: .fast())
        await transport.start()
        defer { Task { await transport.stop() } }
        let up = await transport.waitUntilConnected(timeout: 3)
        XCTAssertTrue(up)
        try? FileManager.default.removeItem(at: PrintTimelapseWire.localFile(printId: "p-relay", relay: true))
        let url = try await RelayHubClient(transport: transport).downloadPrintTimelapse(printId: "p-relay")
        XCTAssertEqual(try Data(contentsOf: url), whole)
        XCTAssertTrue(url.lastPathComponent.hasSuffix(".relay.mp4"))
        XCTAssertEqual(relay.requestsSeen.filter { $0.path.hasSuffix("/part") }.count, 2)
        XCTAssertTrue(relay.requestsSeen.allSatisfy { !$0.path.hasSuffix("/video") })
        try? FileManager.default.removeItem(at: url)
    }

    /// A printer's own big video is direct-only: the hub answers 404 and the phone says to join the Wi-Fi.
    /// MUTATION: let the 404 fall through as a decoding error and the words are lost.
    @MainActor func testAVideoTheHubWillNotSendOverTheRelaySaysSoInWords() async throws {
        let relay = FakeRelay()
        let me = RelayIdentity()
        relay.handler = { _, _, _, _ in (404, ["reason": "no", "fix": "Join the same Wi-Fi."]) }
        let transport = RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: relay, config: .fast())
        await transport.start()
        defer { Task { await transport.stop() } }
        _ = await transport.waitUntilConnected(timeout: 3)
        try? FileManager.default.removeItem(at: PrintTimelapseWire.localFile(printId: "p-big", relay: true))
        do {
            _ = try await RelayHubClient(transport: transport).downloadPrintTimelapse(printId: "p-big")
            XCTFail("expected words")
        } catch HubError.needsDirectConnection(let words) { XCTAssertTrue(words.contains("same Wi-Fi")) }
    }

    // --- the model

    /// MUTATION: stop polling on `.building` and the card sits on "Getting the timelapse ready" for ever.
    @MainActor func testTheModelKeepsAskingWhileTheHubBuildsThenFetchesTheVideo() async throws {
        let hub = TimelapseScriptedHub(answers: [.init(printId: "p", state: .building, message: "Getting the timelapse ready."),
                                        .init(printId: "p", state: .building),
                                        try HubCoding.decode(PrintTimelapse.self, from: Data(ready.utf8))])
        let m = PrintTimelapseModel(printId: "p", hub: hub); m.pollSeconds = 0
        await m.run()
        XCTAssertEqual(hub.asked, 3)
        XCTAssertEqual(hub.downloads, 1)
        XCTAssertNotNil(m.videoURL)
        guard case .fetch = m.shown else { return XCTFail() }
    }

    /// MUTATION: swallow the download's error and the card says "Loading the video" for ever when away from home.
    @MainActor func testAVideoThatCannotBeFetchedAwayFromHomeIsSaidInWords() async throws {
        let hub = TimelapseScriptedHub(answers: [try HubCoding.decode(PrintTimelapse.self, from: Data(ready.utf8))],
                              downloadError: HubError.needsDirectConnection("Playing a timelapse needs a direct connection to your Mac."))
        let m = PrintTimelapseModel(printId: "p", hub: hub); m.pollSeconds = 0
        await m.run()
        guard case .failed(let words) = m.shown else { return XCTFail("\(m.shown)") }
        XCTAssertTrue(words.contains("direct connection"))
        XCTAssertNil(m.videoURL)
    }

    /// MUTATION: treat 404 as "none" and an old hub looks like a printer with no timelapse.
    @MainActor func testAnOldHubSaysSoAndIsNotMistakenForNoTimelapse() async {
        let hub = TimelapseScriptedHub(answers: [], notFound: true)
        let m = PrintTimelapseModel(printId: "p", hub: hub); m.pollSeconds = 0
        await m.run()
        guard case .none(let why, _) = m.shown else { return XCTFail() }
        XCTAssertTrue(why.contains("can't make timelapses yet"))
    }
}

private final class TimelapseScriptedHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    var answers: [PrintTimelapse]
    let downloadError: Error?
    let notFound: Bool
    var asked = 0, downloads = 0
    init(answers: [PrintTimelapse], downloadError: Error? = nil, notFound: Bool = false) {
        self.answers = answers; self.downloadError = downloadError; self.notFound = notFound
    }
    func printTimelapse(printId: String, retry: Bool) async throws -> PrintTimelapse {
        asked += 1
        if notFound { throw HubError.notFound }
        return answers.count > 1 ? answers.removeFirst() : answers[0]
    }
    func downloadPrintTimelapse(printId: String) async throws -> URL {
        downloads += 1
        if let downloadError { throw downloadError }
        return URL(fileURLWithPath: "/dev/null")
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
