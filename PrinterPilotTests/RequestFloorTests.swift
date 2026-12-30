import XCTest
@testable import PrinterPilot

/// NO REQUEST THIS PRODUCT BUILDS GOES TO THE WIRE UNDER THE USER'S FIFTEEN-MINUTE FLOOR, except one named exemption.
///
/// The ask routes were fixed that day and pinned by `AskTimeoutTests`, which named THE ROUTES SOMEBODY REMEMBERED. he tapped
/// "Prepare or change this file" and it timed out: `POST /v1/adapt/inspect` was never in the list and had been left on a 15
/// s default, as had about eighty other calls. A test that names three more routes by hand has the same hole, so these
/// assert the PROPERTY at the place it is enforced (the one funnel each client sends through) and read the number off the
/// request that actually leaves.
///
/// WHAT THIS COVERS: every `HubAPI` call listed in `calls` below, on both clients, read back off the `URLRequest` (HTTP) or
/// off the deadline the relay transport actually armed (relay). Plus a source scan that fails if either client file gains
/// a second place that builds a request outside the funnel.
/// WHAT IT DOES NOT: a brand-new `HubAPI` method is only exercised once someone adds it to `calls`. What protects THAT case
/// is the funnel itself (`AskTimeouts.clamped`), which raises whatever a route says, so a forgotten or short number is
/// lifted rather than shipped; the scan keeps the funnel the only door. Requests built outside `HubClient.swift` and
/// `RelayHubClient.swift` (pairing, the LAN identity probe, crash upload) are different jobs and are not covered here.
final class RequestFloorTests: XCTestCase {
    /// One call to every `HubAPI` method that can be driven without a file or a stream. Errors are swallowed on purpose:
    /// the stub answers `{}`, and what is under test is the request, not the decode.
    private static let calls: [(String, (any HubAPI) async -> Void)] = [
        ("printers", { _ = try? await $0.printers() }),
        ("printer", { _ = try? await $0.printer(id: "p") }),
        ("discover", { _ = try? await $0.discover() }),
        ("catalogue", { _ = try? await $0.catalogue() }),
        ("recordings", { _ = try? await $0.recordings(printerId: "p") }),
        ("recordingIndex", { _ = try? await $0.recordingIndex(jobId: "j") }),
        ("recordingIndexSince", { _ = try? await $0.recordingIndex(jobId: "j", since: Date(timeIntervalSince1970: 0)) }),
        ("prints", { _ = try? await $0.prints(printerId: "p") }),
        ("health", { _ = try? await $0.health() }),
        ("analytics", { _ = try? await $0.analytics(printerId: "p") }),
        ("objects", { _ = try? await $0.objects(printerId: "p") }),
        ("files", { _ = try? await $0.files(printerId: "p") }),
        ("fileMetadata", { _ = try? await $0.fileMetadata(printerId: "p", path: "a.gcode") }),
        ("fileTools", { _ = try? await $0.fileTools(printerId: "p", path: "a.gcode") }),
        ("recentJobs", { _ = try? await $0.recentJobs(printerId: "p") }),
        // `scope:` arrived with the alerts split (build 17) AFTER this file was written on its own branch, so the
        // call compiled on each branch alone and only broke in the union. `.all` is the wire default and is what
        // this table wants: the point here is the request's TIME LIMIT, not which alerts it clears.
        ("clearAlerts", { _ = try? await $0.clearAlerts(printerId: "p", scope: .all) }),
        ("library", { _ = try? await $0.library() }),
        ("deleteModel", { _ = try? await $0.deleteModel(id: "m") }),
        ("renameModel", { _ = try? await $0.renameModel(id: "m", to: "n") }),
        ("bedMesh", { _ = try? await $0.bedMesh(printerId: "p") }),
        ("printerMacros", { _ = try? await $0.printerMacros(printerId: "p", includeSecrets: false) }),
        ("printerConfigFiles", { _ = try? await $0.printerConfigFiles(printerId: "p") }),
        ("vendorSource", { _ = try? await $0.vendorSource(printerId: "p") }),
        ("ledgerAttempts", { _ = try? await $0.ledgerAttempts(printerId: "p") }),
        ("ledgerBedMesh", { _ = try? await $0.ledgerBedMesh(attemptId: "a") }),
        ("printerFilament", { _ = try? await $0.printerFilament(printerId: "p") }),
        ("cadDesigns", { _ = try? await $0.cadDesigns() }),
        ("cadRevision", { _ = try? await $0.cadRevision(design: "d", revision: "r") }),
        ("createCadDesign", { _ = try? await $0.createCadDesign(part: ["kind": "box"], intent: "a box") }),
        ("cadVocabulary", { _ = try? await $0.cadVocabulary() }),
        ("cadDesign", { _ = try? await $0.cadDesign(id: "d") }),
        ("cadExport", { _ = try? await $0.cadExport(design: "d", revision: "r", format: "stl") }),
        ("cadPrintTime", { _ = try? await $0.cadPrintTime(design: "d", revision: "r") }),
        ("cadJob", { _ = try? await $0.cadJob(id: "j") }),
        ("askCapabilities", { _ = try? await $0.askCapabilities() }),
        ("askDesign", { _ = try? await $0.askDesign(request: "a hook") }),
        ("discardAskedDesign", { _ = try? await $0.discardAskedDesign(id: "x") }),
        ("revertCadDesign", { _ = try? await $0.revertCadDesign(design: "d", to: "r") }),
        ("cadShapes", { _ = try? await $0.cadShapes() }),
        ("bedSize", { _ = try? await $0.bedSize(printerId: "p") }),
        ("inspectAdapt", { _ = try? await $0.inspectAdapt(path: "/x/a.3mf") }),
        ("applyAdapt", { _ = try? await $0.applyAdapt(AdaptApplyRequest(path: "/x/a.3mf", printer: "p")) }),
        ("adaptJob", { _ = try? await $0.adaptJob(id: "j") }),
        ("copiesFit", { _ = try? await $0.copiesFit(FitsRequest(path: "/x/a.3mf")) }),
        ("askSlice", { _ = try? await $0.askSlice(SliceRequest(modelPath: "/x/a.3mf", printerId: "p", vendor: nil, machine: "m",
                                                                process: "q", filament: "f", overrides: [:], askText: "stronger")) }),
        ("queue", { _ = try? await $0.queue() }),
        ("queueCandidates", { _ = try? await $0.queueCandidates() }),
        ("removeFromQueue", { _ = try? await $0.removeFromQueue(id: "q") }),
        ("llmProviders", { _ = try? await $0.llmProviders() }),
        ("probeLLMProvider", { _ = try? await $0.probeLLMProvider(id: "x") }),
        ("claudeAccounts", { _ = try? await $0.claudeAccounts() }),
        ("meshyKeyStored", { _ = try? await $0.meshyKeyStored() }),
        ("meshyJobsAvailable", { _ = try? await $0.meshyJobsAvailable() }),
    ]

    /// The ONLY path allowed under the floor, and the value it must have.
    private static let exemptPath = "/v1/health"

    override func setUp() { StubURLProtocol.reset() }
    override func tearDown() { StubURLProtocol.reset() }

    func testNoHTTPRequestLeavesUnderTheFloorExceptTheLivenessCheck() async throws {
        StubURLProtocol.handler = { _, _ in StubURLProtocol.Reply(404, "{}") }
        let c = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
        for (_, call) in Self.calls { await call(c) }
        let seen = StubURLProtocol.seen.map(\.request)
        XCTAssertGreaterThanOrEqual(seen.count, Self.calls.count - 4,
                                    "almost every call above must reach the wire, or this test is checking nothing")
        for r in seen {
            let path = r.url?.path ?? "?"
            if path == Self.exemptPath {
                XCTAssertEqual(r.timeoutInterval, AskTimeouts.liveness, "the liveness check keeps its short answer")
            } else {
                XCTAssertGreaterThanOrEqual(r.timeoutInterval, AskTimeouts.floor,
                                            "\(r.httpMethod ?? "?") \(path) goes out with \(r.timeoutInterval) s, under the user's floor")
            }
        }
    }

    func testNoRelayRequestIsArmedUnderTheFloorExceptTheLivenessCheck() async throws {
        let me = RelayIdentity()
        let relay = FakeRelay()
        relay.handler = { _, _, _, _ in (404, [:] as [String: Any]) }
        // `minimumTimeoutOverride` is left alone on purpose: the real minimum is offlineGrace + 5, far under the floor,
        // so it cannot be what lifts these.
        let transport = RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: relay, config: .fast())
        await transport.start()
        let up = await transport.waitUntilConnected(timeout: 3)
        XCTAssertTrue(up)
        let c = RelayHubClient(transport: transport)
        for (_, call) in Self.calls { await call(c) }
        let limits = await transport.limitsByPath
        await transport.stop()
        XCTAssertGreaterThanOrEqual(limits.count, Self.calls.count - 6,
                                    "almost every call above must reach the transport, or this test is checking nothing")
        for (path, limit) in limits {
            if path == Self.exemptPath {
                XCTAssertEqual(limit, AskTimeouts.liveness)
            } else {
                XCTAssertGreaterThanOrEqual(limit, AskTimeouts.floor,
                                            "\(path) is armed with \(limit) s over the relay, under the user's floor")
            }
        }
    }

    /// A CLIENT LIMIT MUST BEAT THE SERVER'S OWN BUDGET FOR THE ROUTE, which is a different requirement from the user's floor. 900 s
    /// satisfies the floor and would still hang up on a hub allowed 645 s plus whatever is queued, abandoning work the Mac finishes.
    /// REVERT: put `/v1/ask/slice` back on `AskTimeouts.quick` and the limits below fail on both clients while
    /// `testNoHTTPRequestLeavesUnderTheFloor...` stays green, which is the gap this test exists for.
    func testTheAskSliceLimitBeatsTheHubsOwnBudget() async throws {
        XCTAssertGreaterThan(AskTimeouts.askSlice, AskTimeouts.hubBudgetAskSlice)
        XCTAssertGreaterThanOrEqual(AskTimeouts.askSlice, AskTimeouts.floor)
        XCTAssertLessThanOrEqual(AskTimeouts.askSlice, AskTimeouts.transportCeiling)
        StubURLProtocol.reset()
        StubURLProtocol.handler = { _, _ in StubURLProtocol.Reply(404, "{}") }
        let http = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
        await Self.calls.first { $0.0 == "askSlice" }!.1(http)
        let r = try XCTUnwrap(StubURLProtocol.seen.first { $0.request.url?.path == "/v1/ask/slice" }?.request)
        XCTAssertGreaterThan(r.timeoutInterval, AskTimeouts.hubBudgetAskSlice, "HTTP: hangs up before the hub is allowed to finish")
        StubURLProtocol.reset()

        let relay = FakeRelay()
        relay.handler = { _, _, _, _ in (404, [:] as [String: Any]) }
        let me = RelayIdentity()
        let transport = RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: relay, config: .fast())
        await transport.start()
        let up = await transport.waitUntilConnected(timeout: 3)
        XCTAssertTrue(up)
        await Self.calls.first { $0.0 == "askSlice" }!.1(RelayHubClient(transport: transport))
        let limits = await transport.limitsByPath
        await transport.stop()
        let armed = try XCTUnwrap(limits["/v1/ask/slice"], "the relay never armed a deadline for the ask")
        XCTAssertGreaterThan(armed, AskTimeouts.hubBudgetAskSlice, "relay: hangs up before the hub is allowed to finish")
    }

    /// The three routes the user's report turned on, at the value they are documented to have, on both clients.
    func testThePrepareRoutesGetTheirNamedLimit() async throws {
        StubURLProtocol.handler = { _, _ in StubURLProtocol.Reply(404, "{}") }
        let c = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
        await Self.calls.first { $0.0 == "inspectAdapt" }!.1(c)
        await Self.calls.first { $0.0 == "applyAdapt" }!.1(c)
        await Self.calls.first { $0.0 == "createCadDesign" }!.1(c)
        for path in ["/v1/adapt/inspect", "/v1/adapt/apply", "/v1/cad/designs"] {
            let r = try XCTUnwrap(StubURLProtocol.seen.first { $0.request.url?.path == path }?.request, path)
            XCTAssertEqual(r.timeoutInterval, AskTimeouts.prepare, path)
        }
        XCTAssertGreaterThanOrEqual(AskTimeouts.prepare, AskTimeouts.floor)
        XCTAssertLessThanOrEqual(AskTimeouts.prepare, AskTimeouts.transportCeiling)
    }

    /// THE FUNNEL IS THE ONLY DOOR. A request built any other way skips `clamped`, which is how a short number would get
    /// back in. These are the sites that are allowed to name a `timeoutInterval` in the two client files: the funnel and
    /// `imageData` (both clamped) and the camera stream (an hour). A new one has to be argued for here.
    func testTheClientFilesBuildRequestsOnlyThroughTheFunnel() throws {
        let hub = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("PrinterPilot/Hub")
        let http = try String(contentsOf: hub.appendingPathComponent("HubClient.swift"), encoding: .utf8)
        let relay = try String(contentsOf: hub.appendingPathComponent("RelayHubClient.swift"), encoding: .utf8)
        func sites(_ s: String) -> [String] {
            s.split(separator: "\n").map(String.init).filter { $0.contains("timeoutInterval:") && !$0.trimmingCharacters(in: .whitespaces).hasPrefix("//") }
        }
        let h = sites(http)
        XCTAssertEqual(h.count, 3, "HubClient.swift builds a request in a new place: \(h)")
        XCTAssertTrue(h.contains { $0.contains("AskTimeouts.clamped(timeout)") })
        XCTAssertTrue(h.contains { $0.contains("AskTimeouts.clamped(20)") })
        XCTAssertTrue(h.contains { $0.contains("timeoutInterval: 3600") })
        XCTAssertTrue(sites(relay).isEmpty, "RelayHubClient.swift builds a URLRequest: \(sites(relay))")
        XCTAssertTrue(relay.contains("timeout: AskTimeouts.clamped(timeout))"))
        XCTAssertFalse(relay.contains("transport.request(") && relay.components(separatedBy: "transport.request(").count > 2,
                       "RelayHubClient sends through the transport in more than one place")
    }
}
