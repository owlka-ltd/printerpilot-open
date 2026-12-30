import XCTest
@testable import PrinterPilot

/// The state-bound command flow, tested at two levels: the HTTP client's handling of
/// 409 / 428 / 503 against stubbed responses, and the view model's card + resend logic.
final class CommandFlowTests: XCTestCase {
    override func setUp() { StubURLProtocol.reset() }

    private func client() -> HTTPHubClient {
        HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "secret", session: StubURLProtocol.session())
    }

    // MARK: HTTP client

    func testSendPostsStateBoundBodyWithBearerToken() async throws {
        StubURLProtocol.handler = { _, _ in .init(200) }
        let outcome = try await client().send(
            CommandRequest(action: "pause", expectState: .printing), to: "sv08-max")
        XCTAssertEqual(outcome, .sent)
        let seen = try XCTUnwrap(StubURLProtocol.seen.first)
        XCTAssertEqual(seen.request.url?.absoluteString, "http://hub.test:8095/v1/printers/sv08-max/commands")
        XCTAssertEqual(seen.request.httpMethod, "POST")
        XCTAssertEqual(seen.request.value(forHTTPHeaderField: "Authorization"), "Bearer secret")
        let body = StubURLProtocol.json(seen.body)
        XCTAssertEqual(body["action"] as? String, "pause")
        XCTAssertEqual(body["expect_state"] as? String, "printing")
    }

    func test409MeansStateChangedAndNothingElse() async throws {
        StubURLProtocol.handler = { _, _ in .init(409, "{\"state\":\"paused\"}") }
        let outcome = try await client().send(CommandRequest(action: "pause", expectState: .printing), to: "p")
        XCTAssertEqual(outcome, .stateChanged)
    }

    func test428ReturnsTheApprovalCard() async throws {
        StubURLProtocol.handler = { _, _ in .init(428, Fixtures.cardJSON) }
        let outcome = try await client().send(
            CommandRequest(action: "temp", args: ["heater": .string("nozzle"), "target": .number(260)], expectState: .printing), to: "p")
        guard case .needsConfirmation(let token, let card) = outcome else { return XCTFail("expected 428 card, got \(outcome)") }
        XCTAssertEqual(token, "tok-123")
        XCTAssertEqual(card.title, "Change a heater")
        XCTAssertEqual(card.whatHappens, "Heats the nozzle.")
        XCTAssertEqual(card.whyRisky, "Mid-print.")
    }

    func test503IsTheKillSwitch() async throws {
        StubURLProtocol.handler = { _, _ in .init(503) }
        let outcome = try await client().send(CommandRequest(action: "pause", expectState: .printing), to: "p")
        XCTAssertEqual(outcome, .killSwitch)
    }

    func test401IsUnauthorised() async {
        StubURLProtocol.handler = { _, _ in .init(401) }
        do {
            _ = try await client().send(CommandRequest(action: "pause", expectState: .printing), to: "p")
            XCTFail("expected an error")
        } catch { XCTAssertEqual(error as? HubError, .unauthorized) }
    }

    func test422CarriesReasonAndFix() async {
        StubURLProtocol.handler = { _, _ in .init(422, "{\"reason\":\"Wrong code.\",\"fix\":\"Read it again.\"}") }
        let req = AddPrinterRequest(family: .bambu, host: "h", credentials: [:], name: "n", colour: "#FF6BA0")
        do {
            _ = try await client().addPrinter(req)
            XCTFail("expected an error")
        } catch {
            XCTAssertEqual(error as? HubError, .unprocessable(PairingFailure(reason: "Wrong code.", fix: "Read it again.")))
        }
    }

    /// CHANGED, and the old line is worth keeping in view because it asserted the defect:
    ///
    ///     XCTAssertEqual(c.resolve("http://other/x.jpg")?.absoluteString, "http://other/x.jpg")
    ///
    /// `resolve` feeds `imageData` and `liveFrames`, both of which attach the hub bearer token, so
    /// "an absolute address is returned unchanged" means "the hub credential goes wherever the hub's
    /// JSON says". The name of the test was already the right rule — media URLs resolve AGAINST THE
    /// HUB — and the second assertion contradicted it. Now every address resolves on the paired hub,
    /// and `HubTokenStaysOnThePairedHubTests` holds the whole property.
    func testRelativeAndAbsoluteMediaURLsResolveAgainstTheHub() {
        let c = client()
        XCTAssertEqual(c.resolve("/v1/cameras/x/live")?.absoluteString, "http://hub.test:8095/v1/cameras/x/live")
        XCTAssertEqual(c.resolve("http://other/x.jpg")?.absoluteString, "http://hub.test:8095/x.jpg",
                       "a foreign host is reduced to its path on the hub, as RelayHubClient already did")
        XCTAssertEqual(c.resolve("http://hub.test:8095/x.jpg")?.absoluteString, "http://hub.test:8095/x.jpg",
                       "an absolute address naming the paired hub is untouched")
    }

    func testDeleteSendsKeepHistoryFlag() async throws {
        StubURLProtocol.handler = { _, _ in .init(200, "{\"deleted\":[\"credentials\"]}") }
        let report = try await client().deletePrinter(id: "a1", keepHistory: false)
        XCTAssertEqual(report.deleted, ["credentials"])
        let url = try XCTUnwrap(StubURLProtocol.seen.first?.request.url)
        XCTAssertEqual(StubURLProtocol.seen.first?.request.httpMethod, "DELETE")
        XCTAssertTrue(url.absoluteString.hasSuffix("/v1/printers/a1?keep_history=false"), url.absoluteString)
    }

    // MARK: View model

    @MainActor
    private func model(hub: HubAPI, printer: @escaping () -> Printer?, changed: @escaping () async -> Void = {}) -> PrinterCommandModel {
        PrinterCommandModel(hub: hub, printerId: "p1", printerProvider: printer, onChanged: changed)
    }

    @MainActor
    func testRunSendsExpectStateFromWhatIsDisplayed() async {
        let hub = ScriptedHub([.sent])
        let m = model(hub: hub) { Fixtures.printer(state: .paused) }
        await m.run("resume")
        XCTAssertEqual(hub.sent.first?.expectState, .paused)
        XCTAssertEqual(m.banner?.kind, .success)
        XCTAssertNil(m.pending)
    }

    @MainActor
    func test409ShowsWarningReloadsAndSendsNothingMore() async {
        let hub = ScriptedHub([.stateChanged])
        var reloaded = 0
        let m = model(hub: hub, printer: { Fixtures.printer(state: .printing) }, changed: { reloaded += 1 })
        await m.run("pause")
        XCTAssertEqual(m.banner?.kind, .warning)
        XCTAssertEqual(reloaded, 1, "screen refreshes so the user sees the new state")
        XCTAssertEqual(hub.sent.count, 1, "no automatic retry")
        XCTAssertNil(m.pending)
    }

    @MainActor
    func test428ShowsCardThenApproveResendsSameRequestWithToken() async {
        let card = ApprovalCard(title: "T", whatHappens: "W", whyRisky: "R")
        let hub = ScriptedHub([.needsConfirmation(token: "tok-1", card: card), .sent])
        let m = model(hub: hub) { Fixtures.printer(state: .printing) }
        await m.run("temp", args: ["heater": .string("bed"), "target": .number(80)])
        XCTAssertEqual(m.pending?.card, card)
        XCTAssertEqual(hub.sent.count, 1, "nothing is sent until the card is approved")

        await m.approve()
        XCTAssertEqual(hub.sent.count, 2)
        let first = hub.sent[0], second = hub.sent[1]
        XCTAssertNil(first.confirmToken)
        XCTAssertEqual(second.confirmToken, "tok-1")
        XCTAssertEqual(second.action, first.action)
        XCTAssertEqual(second.args, first.args)
        XCTAssertEqual(second.expectState, first.expectState, "approval is bound to the state the card was issued for")
        XCTAssertNil(m.pending)
        XCTAssertEqual(m.banner?.kind, .success)
    }

    @MainActor
    func testDecliningTheCardSendsNothing() async {
        let hub = ScriptedHub([.needsConfirmation(token: "tok-1", card: ApprovalCard(title: "T", whatHappens: "W", whyRisky: "R"))])
        let m = model(hub: hub) { Fixtures.printer(state: .printing) }
        await m.run("gcode", args: ["line": .string("G28")])
        m.decline()
        XCTAssertNil(m.pending)
        XCTAssertEqual(hub.sent.count, 1)
        XCTAssertEqual(m.banner?.kind, .warning)
    }

    @MainActor
    func testApprovalAfterStateChangeIsRefusedWith409() async {
        let hub = ScriptedHub([.needsConfirmation(token: "tok-1", card: ApprovalCard(title: "T", whatHappens: "W", whyRisky: "R")), .stateChanged])
        let m = model(hub: hub) { Fixtures.printer(state: .printing) }
        await m.run("temp", args: ["heater": .string("bed"), "target": .number(80)])
        await m.approve()
        XCTAssertEqual(m.banner?.kind, .warning)
        XCTAssertNil(m.pending)
    }

    @MainActor
    func testKillSwitchAndTransportErrorsBecomeBanners() async {
        let ks = ScriptedHub([.killSwitch])
        let m1 = model(hub: ks) { Fixtures.printer() }
        await m1.run("pause")
        XCTAssertEqual(m1.banner?.kind, .error)
        XCTAssertTrue(m1.banner?.text.contains("kill switch") ?? false)

        let broken = ScriptedHub([], failWith: HubError.transport("offline"))
        let m2 = model(hub: broken) { Fixtures.printer() }
        await m2.run("pause")
        XCTAssertEqual(m2.banner?.kind, .error)
    }

    // MARK: Against MockHub (the real allowlist rules, end to end)

    @MainActor
    func testMockHubAllowlistedPassesAndOffAllowlistNeedsToken() async throws {
        let hub = MockHub(ticking: false)
        let sv08 = try await hub.printer(id: "sv08-max")
        XCTAssertEqual(sv08.state, .printing)
        let m = PrinterCommandModel(hub: hub, printerId: "sv08-max", printerProvider: { sv08 })

        await m.run("speed", args: ["pct": .number(110)])
        XCTAssertEqual(m.banner?.kind, .success, "speed 110 is on the mid-print allowlist")

        await m.run("temp", args: ["heater": .string("nozzle"), "target": .number(260)])
        XCTAssertNotNil(m.pending, "a temperature change mid-print needs a card")
        await m.approve()
        XCTAssertNil(m.pending)
        let log = await hub.sentLog.map(\.command.action)
        XCTAssertEqual(log, ["speed", "temp"])
    }

    @MainActor
    func testMockHubReturns409WhenDisplayedStateIsStale() async throws {
        let hub = MockHub(ticking: false)
        var stale = try await hub.printer(id: "sv08-max")
        _ = try await hub.send(CommandRequest(action: "pause", expectState: .printing), to: "sv08-max")
        stale.state = .printing   // the screen still thinks it is printing
        let m = PrinterCommandModel(hub: hub, printerId: "sv08-max", printerProvider: { stale })
        await m.run("pause")
        XCTAssertEqual(m.banner?.kind, .warning)
    }

    @MainActor
    func testFirmwareRestartAlwaysNeedsToken() async throws {
        let hub = MockHub(ticking: false)
        // The fixture printers are all mid-job or offline, so pair a fresh idle one.
        let added = try await hub.addPrinter(AddPrinterRequest(family: .moonraker, host: "192.0.2.2", credentials: [:], name: "Idle One", colour: "#FF6BA0"))
        XCTAssertEqual(added.state, .idle)
        let outcome = try await hub.send(CommandRequest(action: "gcode", args: ["line": .string("FIRMWARE_RESTART")], expectState: .idle), to: added.id)
        guard case .needsConfirmation = outcome else { return XCTFail("FIRMWARE_RESTART must always ask, got \(outcome)") }
    }
}

/// A hub that answers `send` from a script and records what it was asked.
final class ScriptedHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    private var script: [CommandOutcome]
    private let failWith: Error?
    private(set) var sent: [CommandRequest] = []

    init(_ script: [CommandOutcome], failWith: Error? = nil) { self.script = script; self.failWith = failWith }

    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome {
        sent.append(command)
        if let failWith { throw failWith }
        return script.isEmpty ? .sent : script.removeFirst()
    }

    func printers() async throws -> [Printer] { [] }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { Catalogue(brands: []) }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
    func imageData(urlString: String) async throws -> Data { Data() }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func health() async throws -> HubHealth { throw HubError.notFound }
}
