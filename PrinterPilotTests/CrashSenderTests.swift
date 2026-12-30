import XCTest
@testable import PrinterPilot

/// A `URLProtocol` that can be genuinely UNREACHABLE, which the shared `StubURLProtocol` cannot be.
///
/// Its own type rather than a new mode on the shared stub: a transport failure is the central case for this
/// feature, and the shared stub answers every request with a status. "The Mac is asleep" is not a 500 — it is
/// no answer at all, and the sender must treat them the same way for the right reason.
final class UnreachableCapableProtocol: URLProtocol {
    /// `nil` status means a transport failure: nothing answered.
    nonisolated(unsafe) static var status: Int? = 200
    nonisolated(unsafe) static var bodies: [Data] = []
    nonisolated(unsafe) static var requests: [URLRequest] = []

    static func reset(status: Int? = 200) {
        self.status = status
        bodies = []
        requests = []
    }

    static func session() -> URLSession {
        let c = URLSessionConfiguration.ephemeral
        c.protocolClasses = [UnreachableCapableProtocol.self]
        return URLSession(configuration: c)
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        Self.requests.append(request)
        if let body = Self.readBody(request) { Self.bodies.append(body) }
        guard let status = Self.status else {
            client?.urlProtocol(self, didFailWithError: URLError(.cannotConnectToHost))
            return
        }
        let resp = HTTPURLResponse(url: request.url ?? URL(fileURLWithPath: "/"), statusCode: status,
                                   httpVersion: "HTTP/1.1", headerFields: ["Content-Type": "application/json"])
        if let resp { client?.urlProtocol(self, didReceive: resp, cacheStoragePolicy: .notAllowed) }
        client?.urlProtocol(self, didLoad: Data("{}".utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}

    private static func readBody(_ r: URLRequest) -> Data? {
        if let b = r.httpBody { return b }
        guard let stream = r.httpBodyStream else { return nil }
        stream.open(); defer { stream.close() }
        var data = Data()
        var buf = [UInt8](repeating: 0, count: 4096)
        while stream.hasBytesAvailable {
            let n = stream.read(&buf, maxLength: buf.count)
            if n <= 0 { break }
            data.append(buf, count: n)
        }
        return data
    }
}

/// Delivering crash reports, and holding on to every one that did not arrive.
final class CrashSenderTests: XCTestCase {

    private var root: URL!
    private var defaults: UserDefaults!
    private var suiteName: String!

    override func setUpWithError() throws {
        root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("crash-sender-tests-\(UUID().uuidString)", isDirectory: true)
        suiteName = "crash-sender-tests-\(UUID().uuidString)"
        defaults = try XCTUnwrap(UserDefaults(suiteName: suiteName))
        UnreachableCapableProtocol.reset()
    }

    override func tearDownWithError() throws {
        try? FileManager.default.removeItem(at: root)
        defaults.removePersistentDomain(forName: suiteName)
        UnreachableCapableProtocol.reset()
    }

    /// A paired phone: a hub address and a token.
    private func pairedSettings(address: String = "mac.local:8095") throws -> HubSettings {
        let s = HubSettings(defaults: defaults, secrets: MemorySecretStore())
        try s.connect(address: address, token: "pp_test_token")
        return s
    }

    private func report(signal: Int) -> CrashReport {
        var r = CrashReport(kind: .crash)
        r.signal = signal
        r.build = "12"
        r.terminationReason = "Namespace SIGNAL, Code \(signal)"
        return r.finalised()
    }

    private func sender(_ outbox: CrashOutbox, _ settings: HubSettings) -> CrashSender {
        CrashSender(outbox: outbox, settings: settings, session: UnreachableCapableProtocol.session(), timeout: 5)
    }

    // MARK: - THE NEVER-LOST PROPERTY

    func testAReportSurvivesAnUnreachableHubAndIsDeliveredOnALaterAttempt() async throws {
        // MUTATION: in `CrashSender.flush`, call `outbox.markDelivered(id:)` outside the 2xx check — or
        // anywhere in the failure branch.
        //
        // ***THIS IS THE TEST FOR THE HARDEST RULE ON THIS PRODUCT.*** A crash report is the message that
        // matters most, and the moment it exists is the moment it is most likely to be undeliverable: the
        // crash happened on the previous run, and the hub is the customer's own Mac, which may be asleep, on
        // another network, or not yet paired.
        //
        // The test is the whole lifecycle across two launches, not one call:
        //   1. launch one, hub unreachable      -> nothing delivered, the report is STILL QUEUED
        //   2. launch two, hub answers 201      -> delivered, queue empty, and the bytes really arrived
        let settings = try pairedSettings()
        let crash = report(signal: 11)

        // --- launch one: the Mac is asleep. Nothing answers.
        let launchOne = CrashOutbox(root: root)
        XCTAssertTrue(launchOne.enqueue(crash))
        UnreachableCapableProtocol.reset(status: nil)

        let first = await sender(launchOne, settings).flush()
        XCTAssertEqual(first.delivered, 0)
        XCTAssertEqual(first.held, 1)
        XCTAssertFalse(first.notConfigured)
        XCTAssertEqual(launchOne.pending(), [crash], "an undelivered crash report must still be queued")

        // --- launch two: a brand-new outbox on the same folder, as a relaunch really is. The Mac is awake.
        let launchTwo = CrashOutbox(root: root)
        XCTAssertEqual(launchTwo.pending(), [crash], "the report survived the relaunch")
        UnreachableCapableProtocol.reset(status: 201)

        let second = await sender(launchTwo, settings).flush()
        XCTAssertEqual(second.delivered, 1)
        XCTAssertEqual(second.held, 0)
        XCTAssertTrue(launchTwo.pending().isEmpty, "a delivered report leaves the queue")

        // And it was really the crash that went, not an empty POST.
        let body = try XCTUnwrap(UnreachableCapableProtocol.bodies.last)
        let sent = try JSONDecoder().decode(CrashReport.self, from: body)
        XCTAssertEqual(sent, crash)
        XCTAssertEqual(sent.signal, 11)
        XCTAssertEqual(sent.terminationReason, "Namespace SIGNAL, Code 11")
    }

    // MARK: - A phone paired by code has NO saved address

    private func unsaved() -> HubSettings {
        HubSettings(defaults: defaults, secrets: MemorySecretStore())
    }

    private final class RelaySpy: @unchecked Sendable {
        var bodies: [Data] = []
        var status: Int? = 201
    }

    /// MUTATION: in `CrashSender.flush`, ignore `routeProvider` (use only `settings.baseURL`). Then a phone paired by
    /// code, which is the normal customer, never delivers anything: the state the app was shipped in.
    func testAPhoneWithNoSavedAddressStillDeliversThroughTheRelay() async throws {
        let crash = report(signal: 11)
        let outbox = CrashOutbox(root: root)
        XCTAssertTrue(outbox.enqueue(crash))
        let spy = RelaySpy()
        let provider: CrashRouteProvider = { CrashRoute(lan: nil, relay: { body in spy.bodies.append(body); return spy.status }) }
        let sender = CrashSender(outbox: outbox, settings: unsaved(), session: UnreachableCapableProtocol.session(),
                                 timeout: 5, routeProvider: provider)
        let outcome = await sender.flush()
        XCTAssertEqual(outcome.delivered, 1)
        XCTAssertFalse(outcome.notConfigured)
        XCTAssertTrue(outbox.pending().isEmpty)
        XCTAssertEqual(try JSONDecoder().decode(CrashReport.self, from: XCTUnwrap(spy.bodies.last)), crash)
        XCTAssertTrue(UnreachableCapableProtocol.requests.isEmpty, "nothing went to a home address that does not exist")
    }

    /// MUTATION: drop the `status != 2xx` fallback to the relay. A found home address that stopped answering (the
    /// customer left) would then hold the report even though the relay was up.
    func testAHomeNetworkThatStopsAnsweringFallsBackToTheRelay() async throws {
        let outbox = CrashOutbox(root: root)
        XCTAssertTrue(outbox.enqueue(report(signal: 6)))
        UnreachableCapableProtocol.reset(status: nil)
        let spy = RelaySpy()
        let provider: CrashRouteProvider = {
            CrashRoute(lan: (URL(string: "http://192.168.1.9:8095")!, "pp_found"), relay: { body in spy.bodies.append(body); return 201 })
        }
        let outcome = await CrashSender(outbox: outbox, settings: unsaved(), session: UnreachableCapableProtocol.session(),
                                        timeout: 5, routeProvider: provider).flush()
        XCTAssertEqual(outcome.delivered, 1)
        XCTAssertEqual(spy.bodies.count, 1)
        XCTAssertFalse(UnreachableCapableProtocol.requests.isEmpty, "the home network was tried first")
    }

    /// MUTATION: delete a report when the relay does not answer. Nothing may leave the queue except on a 2xx.
    func testARelayThatDoesNotAnswerHoldsTheReport() async throws {
        let outbox = CrashOutbox(root: root)
        let crash = report(signal: 11)
        XCTAssertTrue(outbox.enqueue(crash))
        let provider: CrashRouteProvider = { CrashRoute(lan: nil, relay: { _ in nil }) }
        let outcome = await CrashSender(outbox: outbox, settings: unsaved(), session: UnreachableCapableProtocol.session(),
                                        timeout: 5, routeProvider: provider).flush()
        XCTAssertEqual(outcome.held, 1)
        XCTAssertEqual(outbox.pending(), [crash])
    }

    /// No route of any kind: held, and reported as not configured, exactly as before.
    func testNoRouteAtAllStillHoldsEverything() async throws {
        let outbox = CrashOutbox(root: root)
        XCTAssertTrue(outbox.enqueue(report(signal: 11)))
        let outcome = await CrashSender(outbox: outbox, settings: unsaved(), session: UnreachableCapableProtocol.session(), timeout: 5).flush()
        XCTAssertTrue(outcome.notConfigured)
        XCTAssertEqual(outbox.pendingCount(), 1)
    }

    func testAnUnreachableHubIsTriedAgainAndAgainWithoutEverLosingTheReport() async throws {
        // Three failed launches in a row must not wear the report down.
        let settings = try pairedSettings()
        let crash = report(signal: 11)
        CrashOutbox(root: root).enqueue(crash)

        for _ in 1...3 {
            UnreachableCapableProtocol.reset(status: nil)
            let outbox = CrashOutbox(root: root)
            let outcome = await sender(outbox, settings).flush()
            XCTAssertEqual(outcome.held, 1)
            XCTAssertEqual(outbox.pending(), [crash])
        }
        UnreachableCapableProtocol.reset(status: 201)
        let outbox = CrashOutbox(root: root)
        let delivered = await sender(outbox, settings).flush().delivered
        XCTAssertEqual(delivered, 1)
    }

    // MARK: - The refusals that LOOK permanent and are not

    func testAnUnpairedPhoneHoldsItsReportRatherThanThrowingItAway() async throws {
        // MUTATION: drop the report on 401/403.
        //
        // 401 is the NORMAL state of a phone that has a token the hub no longer knows. The crash predates the
        // re-pairing; discarding it loses the crash of exactly the customer who was having trouble.
        let settings = try pairedSettings()
        let crash = report(signal: 11)
        let outbox = CrashOutbox(root: root)
        outbox.enqueue(crash)

        for status in [401, 403] {
            UnreachableCapableProtocol.reset(status: status)
            let outcome = await sender(outbox, settings).flush()
            XCTAssertEqual(outcome.held, 1, "a \(status) must hold the report")
            XCTAssertEqual(outbox.pending(), [crash])
        }
    }

    func testAnOlderHubWithNoCrashRouteHoldsTheReport() async throws {
        // MUTATION: drop the report on 404.
        //
        // The hub runs on the customer's Mac and updates on THEIR schedule. A 404 means "not yet", not "never".
        let settings = try pairedSettings()
        let crash = report(signal: 11)
        let outbox = CrashOutbox(root: root)
        outbox.enqueue(crash)

        UnreachableCapableProtocol.reset(status: 404)
        let held = await sender(outbox, settings).flush().held
        XCTAssertEqual(held, 1)
        XCTAssertEqual(outbox.pending(), [crash])
    }

    func testEveryNonSuccessStatusHoldsTheReport() async throws {
        // The rule is one line — a report leaves the queue only on a 2xx — and this is it, stated as a list.
        let settings = try pairedSettings()
        let crash = report(signal: 11)
        let outbox = CrashOutbox(root: root)
        outbox.enqueue(crash)

        for status in [400, 422, 429, 500, 502, 503] {
            UnreachableCapableProtocol.reset(status: status)
            let outcome = await sender(outbox, settings).flush()
            XCTAssertEqual(outcome.held, 1, "a \(status) must hold the report")
            XCTAssertEqual(outbox.pending(), [crash], "a \(status) must not discard the report")
        }
    }

    func testAnyTwoHundredIsAcceptedAsDeliveredIncludingADuplicate() async throws {
        // The hub answers 201 for a new report and 200 for one it already holds, and a duplicate IS a success:
        // it is what lets the phone stop retrying a report whose first 2xx was lost in transit.
        let settings = try pairedSettings()
        for status in [200, 201, 202, 204] {
            // A fresh folder per status: the delivered ledger in `root` would otherwise refuse the second
            // enqueue of the same report, and the loop would be testing nothing after its first pass.
            let perStatus = root.appendingPathComponent("status-\(status)", isDirectory: true)
            let outbox = CrashOutbox(root: perStatus)
            XCTAssertTrue(outbox.enqueue(report(signal: 11)))
            UnreachableCapableProtocol.reset(status: status)
            let delivered = await sender(outbox, settings).flush().delivered
            XCTAssertEqual(delivered, 1, "status \(status)")
            XCTAssertTrue(outbox.pending().isEmpty, "status \(status)")
        }
    }

    // MARK: - Not paired yet: hold everything and send nothing

    func testWithNoHubConfiguredNothingIsSentAndNothingIsLost() async throws {
        // MUTATION: make `flush` proceed with a nil baseURL, or clear the queue when unconfigured.
        //
        // The first run of a fresh install has no hub. The report is real and must wait for pairing; firing a
        // request at nowhere would also burn a launch's network for certain failure.
        let unpaired = HubSettings(defaults: defaults, secrets: MemorySecretStore())
        let crash = report(signal: 11)
        let outbox = CrashOutbox(root: root)
        outbox.enqueue(crash)

        UnreachableCapableProtocol.reset(status: 201)
        let outcome = await sender(outbox, unpaired).flush()
        XCTAssertTrue(outcome.notConfigured)
        XCTAssertEqual(outcome.held, 1)
        XCTAssertEqual(outcome.delivered, 0)
        XCTAssertTrue(UnreachableCapableProtocol.requests.isEmpty, "nothing should have been attempted")
        XCTAssertEqual(outbox.pending(), [crash])
    }

    func testAnAddressWithNoTokenIsAlsoNotConfigured() async throws {
        // Half-paired: `HubSettings.address` is set but the Keychain has no token. Sending a crash stack with
        // no bearer token would be refused anyway, and the report must survive the attempt.
        let half = HubSettings(defaults: defaults, secrets: MemorySecretStore())
        half.address = "mac.local:8095"
        let outbox = CrashOutbox(root: root)
        outbox.enqueue(report(signal: 11))

        let outcome = await sender(outbox, half).flush()
        XCTAssertTrue(outcome.notConfigured)
        XCTAssertEqual(outcome.held, 1)
        XCTAssertTrue(UnreachableCapableProtocol.requests.isEmpty)
    }

    func testAnEmptyQueueDoesNothingAtAll() async throws {
        let settings = try pairedSettings()
        let outcome = await sender(CrashOutbox(root: root), settings).flush()
        XCTAssertEqual(outcome, CrashSender.Outcome())
        XCTAssertTrue(UnreachableCapableProtocol.requests.isEmpty, "an empty queue must not touch the network")
    }

    // MARK: - A backlog, and one stuck report in it

    func testAWholeBacklogIsDeliveredInOneFlush() async throws {
        let settings = try pairedSettings()
        let outbox = CrashOutbox(root: root)
        for s in [11, 6, 4] { outbox.enqueue(report(signal: s)) }

        UnreachableCapableProtocol.reset(status: 201)
        let outcome = await sender(outbox, settings).flush()
        XCTAssertEqual(outcome.delivered, 3)
        XCTAssertTrue(outbox.pending().isEmpty)
        XCTAssertEqual(UnreachableCapableProtocol.requests.count, 3)
    }

    func testEveryQueuedReportIsAttemptedEvenThoughTheFirstFails() async throws {
        // MUTATION: `return` or `break` out of the loop in `flush` on a failure.
        //
        // This is what makes "hold everything, even a 422" safe. If one undeliverable report could stop the
        // walk, a single stuck report would block every crash behind it for ever — turning the never-lost rule
        // into a never-delivered one.
        let settings = try pairedSettings()
        let outbox = CrashOutbox(root: root)
        for s in [11, 6, 4] {
            outbox.enqueue(report(signal: s))
            Thread.sleep(forTimeInterval: 0.01)
        }
        UnreachableCapableProtocol.reset(status: 422)
        let outcome = await sender(outbox, settings).flush()
        XCTAssertEqual(outcome.held, 3)
        XCTAssertEqual(UnreachableCapableProtocol.requests.count, 3,
                       "all three must be attempted; a failure on one cannot stop the others")
    }

    // MARK: - The request itself

    func testTheRequestIsAPostToTheHubsCrashRouteCarryingTheToken() throws {
        // MUTATION: change the path, the method, or drop the Authorization header.
        //
        // A crash stack names paths inside the app. The hub refuses an unauthenticated POST (401), which under
        // the hold-everything rule means the report is never delivered and never dropped.
        let base = try XCTUnwrap(HubSettings.baseURL(from: "mac.local:8095"))
        let req = CrashSender.request(base: base, token: "pp_test_token", body: Data("{}".utf8), timeout: 5)

        XCTAssertEqual(req.httpMethod, "POST")
        XCTAssertEqual(req.url?.path, "/v1/crashes")
        XCTAssertEqual(req.url?.port, 8095)
        XCTAssertEqual(req.value(forHTTPHeaderField: "Authorization"), "Bearer pp_test_token")
        XCTAssertEqual(req.value(forHTTPHeaderField: "Content-Type"), "application/json")
        XCTAssertEqual(req.httpBody, Data("{}".utf8))
    }

    func testTheRequestIsMarkedBackgroundSoItNeverCompetesWithTheCustomer() throws {
        let base = try XCTUnwrap(HubSettings.baseURL(from: "mac.local:8095"))
        let req = CrashSender.request(base: base, token: "t", body: Data(), timeout: 5)
        XCTAssertEqual(req.networkServiceType, .background)
    }


    func testTheSentBytesCarryTheHubsOwnKeyNames() async throws {
        // End to end: what actually goes over the wire is what `crashes.py` validates.
        let settings = try pairedSettings()
        let outbox = CrashOutbox(root: root)
        outbox.enqueue(report(signal: 11))
        UnreachableCapableProtocol.reset(status: 201)
        _ = await sender(outbox, settings).flush()

        let body = try XCTUnwrap(UnreachableCapableProtocol.bodies.last)
        let obj = try XCTUnwrap(try JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(obj["kind"] as? String, "crash")
        XCTAssertEqual(obj["build"] as? String, "12")
        XCTAssertEqual(obj["termination_reason"] as? String, "Namespace SIGNAL, Code 11")
        XCTAssertNotNil(obj["id"] as? String)
    }
}
