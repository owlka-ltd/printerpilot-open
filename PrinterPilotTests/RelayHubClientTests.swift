import XCTest
@testable import PrinterPilot

// `RelayHubClient` is a `HubAPI`: the screens must not be able to tell it from `HTTPHubClient`. These tests drive both
// with the SAME hub answers and require the same results, because the spec forbids the second route having its own
// error vocabulary.

final class RelayHubClientTests: XCTestCase {
    private var me = RelayIdentity()
    private var relay = FakeRelay()
    private var transport: RelayTransport!
    private var client: RelayHubClient!

    override func setUp() async throws {
        me = RelayIdentity()
        relay = FakeRelay()
        transport = RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: relay, config: .fast())
        await transport.start()
        let up = await transport.waitUntilConnected(timeout: 3)
        XCTAssertTrue(up)
        client = RelayHubClient(transport: transport)
        StubURLProtocol.reset()
    }

    override func tearDown() async throws { await transport.stop() }

    private func json(_ s: String) -> Any { try! JSONSerialization.jsonObject(with: Data(s.utf8), options: [.fragmentsAllowed]) }
    private func http() -> HTTPHubClient {
        HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
    }

    // MARK: Same answer, same model

    func testPrintersDecodeToTheSameModelAsOverHTTP() async throws {
        let body = "[\(Fixtures.printerJSON), \(Fixtures.idlePrinterJSON)]"
        relay.handler = { _, _, _, _ in (200, self.json(body)) }
        StubURLProtocol.handler = { _, _ in .init(200, body) }
        let viaRelay = try await client.printers()
        let viaHTTP = try await http().printers()
        XCTAssertEqual(viaRelay, viaHTTP)
        XCTAssertEqual(viaRelay.count, 2)
        XCTAssertEqual(relay.requestsSeen.first?.path, "/v1/printers")
        XCTAssertEqual(relay.requestsSeen.first?.method, "GET")
    }

    func testAPushedUpdateAndAPollProduceTheSamePrinter() async throws {
        let body = "[\(Fixtures.printerJSON)]"
        relay.handler = { _, _, _, _ in (200, self.json(body)) }
        let polled = try await client.printers().first
        var it = client.stream(printerId: "sv08-max").makeAsyncIterator()
        let pushedData = try await it.next()
        let pushed = try HubCoding.decode(Printer.self, from: try XCTUnwrap(pushedData))
        XCTAssertEqual(polled, pushed, "the spec requires the pushed and polled routes to land in the same model state")
    }

    func testStreamYieldsOnlyThePrinterAskedFor() async throws {
        relay.handler = { _, _, _, _ in (200, self.json("[\(Fixtures.idlePrinterJSON), \(Fixtures.printerJSON)]")) }
        var it = client.stream(printerId: "sv08-max").makeAsyncIterator()
        let pData = try await it.next()
        let p = try HubCoding.decode(Printer.self, from: try XCTUnwrap(pData))
        XCTAssertEqual(p.id, "sv08-max")
    }

    func testEveryErrorStatusReadsTheSameWhicheverWayItArrived() async throws {
        let cases: [(Int, String)] = [(401, "{}"), (403, "{}"), (404, "{}"), (503, "{}"), (500, #"{"reason":"boom"}"#),
                                      (422, #"{"reason":"Not a printer","fix":"Check the address"}"#), (502, #"{"reason":"bad gateway"}"#)]
        for (status, body) in cases {
            relay.handler = { _, _, _, _ in (status, self.json(body)) }
            StubURLProtocol.handler = { _, _ in .init(status, body) }
            var relayError: HubError?, httpError: HubError?
            do { _ = try await client.printers() } catch { relayError = error as? HubError }
            do { _ = try await http().printers() } catch { httpError = error as? HubError }
            XCTAssertNotNil(relayError, "status \(status)")
            XCTAssertEqual(relayError, httpError, "status \(status)")
        }
    }

    func testCommandOutcomesMatchHTTP() async throws {
        let cmd = CommandRequest(action: "pause", expectState: .printing)
        let cases: [(Int, String)] = [(200, "{}"), (200, #"{"response":"ok T:21"}"#), (409, #"{"reason":"state changed"}"#),
                                      (428, Fixtures.cardJSON), (503, "{}")]
        for (status, body) in cases {
            relay.handler = { _, _, _, _ in (status, self.json(body)) }
            StubURLProtocol.handler = { _, _ in .init(status, body) }
            let a = try await client.send(cmd, to: "sv08-max")
            let b = try await http().send(cmd, to: "sv08-max")
            XCTAssertEqual(a, b, "status \(status)")
        }
        let last = relay.requestsSeen.last
        XCTAssertEqual(last?.method, "POST")
        XCTAssertEqual(last?.path, "/v1/printers/sv08-max/commands")
    }

    func testTheCommandBodyIsTheSameJSONTheHTTPClientSends() async throws {
        var seenBody: Any?
        relay.handler = { _, _, _, body in seenBody = body; return (200, [String: Any]()) }
        _ = try await client.send(CommandRequest(action: "temp", args: ["heater": .string("nozzle"), "target": .number(260)],
                                                 expectState: .printing), to: "p")
        let b = try XCTUnwrap(seenBody as? [String: Any])
        XCTAssertEqual(b["action"] as? String, "temp")
        XCTAssertEqual(b["expect_state"] as? String, "printing")
        XCTAssertEqual((b["args"] as? [String: Any])?["target"] as? Double, 260)
    }

    func testQueueRefusalsCarryTheHubsOwnWordsAndAMissingQueueIsNotFound() async throws {
        relay.handler = { _, _, _, _ in (409, self.json(#"{"reason":"Not enough room","fix":"Delete a file"}"#)) }
        StubURLProtocol.handler = { _, _ in .init(409, #"{"reason":"Not enough room","fix":"Delete a file"}"#) }
        var a: QueueFailure?, b: QueueFailure?
        do { _ = try await client.startQueued(id: "e1", printerId: nil) } catch { a = error as? QueueFailure }
        do { _ = try await http().startQueued(id: "e1", printerId: nil) } catch { b = error as? QueueFailure }
        XCTAssertEqual(a, b)
        XCTAssertEqual(a?.message, "Not enough room Delete a file")
        relay.handler = { _, _, _, _ in (404, self.json("{}")) }
        do { _ = try await client.queue(); XCTFail() } catch { XCTAssertEqual(error as? HubError, .notFound) }
    }

    func testQueryAndMethodsTravelAsTheHTTPClientSendsThem() async throws {
        relay.handler = { _, _, _, _ in (200, [String: Any]()) }
        _ = try await client.deletePrinter(id: "p9", keepHistory: true)
        XCTAssertEqual(relay.requestsSeen.last?.method, "DELETE")
        XCTAssertEqual(relay.requestsSeen.last?.path, "/v1/printers/p9")
        var q: [String: String] = [:]
        relay.handler = { _, _, query, _ in q = query; return (200, [String: Any]()) }
        _ = try await client.deletePrinter(id: "p9", keepHistory: false)
        XCTAssertEqual(q, ["keep_history": "false"])
    }

    // MARK: Pictures

    func testASnapshotComesBackAsTheBytesTheHubSent() async throws {
        let jpeg = Data([0xFF, 0xD8, 1, 2, 3, 0xFF, 0xD9])
        relay.handler = { _, path, _, _ in
            path == "/v1/cameras/c1/snapshot" ? (200, ["content_type": "image/jpeg", "data_b64": jpeg.base64EncodedString()]) : (404, [String: Any]())
        }
        let a = try await client.imageData(urlString: "/v1/cameras/c1/snapshot")
        XCTAssertEqual(a, jpeg)
        let b = try await client.imageData(urlString: "http://192.168.1.5:8095/v1/cameras/c1/snapshot")
        XCTAssertEqual(b, jpeg, "an absolute address reduces to the path: over the relay there is one hub")
    }

    func testACameraThatIsNotAnsweringKeepsTheHubsWords() async throws {
        relay.handler = { _, _, _, _ in (503, self.json(#"{"reason":"Camera is busy","fix":"Try again"}"#)) }
        do { _ = try await client.imageData(urlString: "/v1/cameras/c1/snapshot"); XCTFail() }
        catch { XCTAssertEqual(error as? HubError, .cameraUnavailable(reason: "Camera is busy", fix: "Try again")) }
    }

    // MARK: AI and design routes (these were silently "not available" over the relay)

    func testTheAIRoutesGoThroughTheRelay() async throws {
        relay.handler = { method, path, _, _ in
            switch (method, path) {
            case ("GET", "/v1/llm/providers"): return (200, self.json(#"{"default":"claude","providers":[]}"#))
            case ("POST", "/v1/llm/probe/claude"): return (200, self.json(#"{"ok":true}"#))
            case ("DELETE", "/v1/llm/providers/claude"): return (200, [String: Any]())
            default: return (404, self.json(#"{"reason":"no"}"#))
            }
        }
        let list = try await client.llmProviders()
        XCTAssertEqual(list.default, "claude")
        let probe = try await client.probeLLMProvider(id: "claude")
        XCTAssertTrue(probe.ok)
        try await client.removeLLMProvider(id: "claude")
        XCTAssertEqual(relay.requestsSeen.map { "\($0.method) \($0.path)" },
                       ["GET /v1/llm/providers", "POST /v1/llm/probe/claude", "DELETE /v1/llm/providers/claude"])
    }

    func testTheDesignEngineIsAskedForOverTheRelayNotAssumedAbsent() async throws {
        relay.handler = { _, path, _, _ in
            path == "/v1/cad/vocabulary" ? (200, self.json(#"{"schema":1,"max_steps":40}"#)) : (503, self.json(#"{"reason":"x"}"#))
        }
        let up = await client.cadIsAvailable()
        XCTAssertTrue(up)
        relay.handler = { _, _, _, _ in (503, self.json(#"{"reason":"The design engine is not installed."}"#)) }
        let down = await client.cadIsAvailable()
        XCTAssertFalse(down)
    }

    // MARK: What is not carried yet says so

    func testWhatTheRelayDoesNotCarryYetSaysSoInPlainWords() async throws {
        // A transport limit is a typed refusal with words, never `notFound`: that renders as "update your hub".
        let needsDirect: (Error) -> Bool = { e in
            guard case let HubError.needsDirectConnection(m) = e else { return false }
            return !m.lowercased().contains("tailscale") && m.contains("direct connection")
        }
        do { _ = try await client.importModel(fileURL: nil, origin: ModelOrigin(clientId: "c1", kind: "bookmark")); XCTFail() }
        catch { XCTAssertTrue(needsDirect(error), "\(error)") }
        do { _ = try await client.preview3MF(fileURL: URL(fileURLWithPath: "/tmp/x.3mf")); XCTFail() }
        catch { XCTAssertTrue(needsDirect(error), "\(error)") }
        do { _ = try await client.downloadMacFile(path: "/a/b.stl", name: "b.stl"); XCTFail() }
        catch { XCTAssertTrue(needsDirect(error), "\(error)") }
        XCTAssertTrue(relay.requestsSeen.isEmpty, "a refusal must not send anything to the hub")
        // `liveFrames` USED TO BE ON THIS LIST and deliberately is not any more: camera pictures now travel
        // as discrete sealed `ev` frames on the `camera:<id>` topic. See CameraFramesOverTheRelayTests.
    }

    // MARK: Camera pictures over the relay

    func testCameraPicturesArriveAsSealedEventFrames() async throws {
        let jpeg = Data([0xFF, 0xD8, 0x11, 0x22, 0x33])
        var it = client.liveFrames(urlString: "/v1/cameras/c1/live").makeAsyncIterator()
        let pump = Task {
            // Give the subscription a moment to register before the first push.
            try? await Task.sleep(nanoseconds: 200_000_000)
            await relay.pushEvent(topic: "camera:c1", body: ["jpeg_b64": jpeg.base64EncodedString()])
        }
        let first = try await it.next()
        pump.cancel()
        XCTAssertEqual(first, jpeg, "the picture must arrive as the bytes the hub sent")
    }

    /// No picture YET is a wait, not an error. This is the property the old LANHomeTests camera test assumed the
    /// opposite of (it expected an immediate refusal and, once pictures moved to a topic, hung for ever).
    /// Everything here is bounded, so a regression fails instead of hanging.
    ///
    /// Mutation that turns this red: give `RelayHubClient.liveFrames` a deadline that finishes the stream (or throws)
    /// when no picture has arrived after a short time.
    func testNoPictureYetMeansKeepWaitingNotAnError() async throws {
        let jpeg = Data([0xFF, 0xD8, 0x42])
        final class Box: @unchecked Sendable { var result: Result<Data?, Error>? }
        let box = Box()
        let reader = Task {
            var it = client.liveFrames(urlString: "/v1/cameras/c1/live").makeAsyncIterator()
            do { box.result = .success(try await it.next()) } catch { box.result = .failure(error) }
        }
        try await Task.sleep(nanoseconds: 1_500_000_000)
        XCTAssertNil(box.result, "silence from the camera for 1.5 s ended the stream: \(String(describing: box.result))")
        relay.pushEvent(topic: "camera:c1", body: ["jpeg_b64": jpeg.base64EncodedString()])
        var waited = 0
        while box.result == nil && waited < 100 { try await Task.sleep(nanoseconds: 50_000_000); waited += 1 }
        reader.cancel()
        guard case .success(let got)? = box.result else { return XCTFail("no picture after the push: \(String(describing: box.result))") }
        XCTAssertEqual(got, jpeg, "having waited, the first picture still arrives")
    }

    func testACameraProblemReachesTheScreenInTheHubsOwnWords() async throws {
        var it = client.liveFrames(urlString: "/v1/cameras/c1/live").makeAsyncIterator()
        let pump = Task {
            try? await Task.sleep(nanoseconds: 200_000_000)
            await relay.pushEvent(topic: "camera:c1", body: ["problem": [
                "reason": "The printer's camera is not responding.",
                "fix": "The camera service may be switched off."]])
        }
        do {
            _ = try await it.next()
            XCTFail("a problem must surface as a refusal, not as silence")
        } catch {
            XCTAssertEqual(error as? HubError,
                           .cameraUnavailable(reason: "The printer's camera is not responding.",
                                              fix: "The camera service may be switched off."))
        }
        pump.cancel()
    }

    func testOnlyACameraLivePathBecomesATopic() {
        XCTAssertEqual(RelayHubClient.cameraId(fromLiveUrl: "/v1/cameras/sv08-max-cam/live"), "sv08-max-cam")
        XCTAssertEqual(RelayHubClient.cameraId(fromLiveUrl: "http://h:8095/v1/cameras/a1-cam/live"), "a1-cam")
        for bad in ["/v1/cameras/c1/snapshot", "/v1/cameras//live", "/v1/cameras/c1",
                    "/v1/printers/p1/stream", "/v1/cameras/c1/live/extra", "nonsense"] {
            XCTAssertNil(RelayHubClient.cameraId(fromLiveUrl: bad), "accepted \(bad)")
        }
    }

    func testASleepingMacReachesTheScreenAsATransportErrorInPlainEnglish() async throws {
        relay.hubOnline = false
        do { _ = try await client.printers(); XCTFail() }
        catch let HubError.transport(message) {
            XCTAssertTrue(message.contains("asleep or offline"), message)
            // Listing the printers only reads. MUTATION: use `f.message` for every method in `RelayHubClient.call`.
            XCTAssertFalse(message.contains("may still"), message)
        }
        // A change to the printers DOES warn: it may be carried out when the Mac wakes.
        do { _ = try await client.setPrinterOrder(["a"]); XCTFail() }
        catch let HubError.transport(message) { XCTAssertTrue(message.contains("may still go through"), message) }
        // WAITED FOR, NOT ASSERTED ON THE SPOT, and the distinction cost a build.
        //
        // The withdraw that clears a parked frame is a fire-and-forget message to the relay with no reply
        // (`RelayTransport.sendWithdraw`: *"It has no reply, so it is best effort"*), so the fake relay
        // clears `parkedHubMids` a moment AFTER `printers()` has already thrown. Asserting synchronously
        // was a race that the assert happened to win on an idle Mac and lost at load 48: it passed in
        // 0.290s and failed in 0.292s on byte-identical source, which is the tell — the test's own work did
        // not change, only what else was running.
        //
        // Every equivalent assertion in `RelayTransportTests` already waits (`await waitFor("the new
        // process withdraws what the old one left") { relay.parkedHubMids.isEmpty }`). This one was the
        // outlier. NOTHING IS WEAKENED: the condition is identical and a withdraw that never arrives still
        // fails, it just gets the 3 seconds the asynchronous path actually needs.
        await waitFor("and the request is not left parked behind the error") { relay.parkedHubMids.isEmpty }
    }
}

final class RelayPairingTests: XCTestCase {
    private let me = RelayIdentity()
    private func payload(_ relay: FakeRelay) -> RelayPairingPayload {
        RelayPairingPayload(relayURL: URL(string: "https://relay.test")!, hubRouting: relay.hub.routingPublicKeyB64,
                            hubBox: relay.hub.boxPublicKeyB64, secret: "one-time")
    }

    func testPairingWithTheRightCodeSavesTheRecord() async throws {
        let relay = FakeRelay()
        relay.pairingSecret = "one-time"
        let store = SecretPairedHubStore(secrets: MemorySecretStore())
        let paired = try await RelayPairing.pair(payload: payload(relay), identity: me, link: relay, store: store, timeout: 2)
        XCTAssertEqual(paired.hubRouting, relay.hub.routingPublicKeyB64)
        XCTAssertEqual(store.load(for: me), paired)
        XCTAssertTrue(relay.pairingSecret == nil, "the code is single use")
        let wire = relay.rawFrames.joined()
        XCTAssertFalse(wire.contains("one-time"), "the pairing code travels sealed, never in the clear")
    }

    func testAWrongCodeIsRefusedInWordsAndNothingIsSaved() async {
        let relay = FakeRelay()
        relay.pairingSecret = "something-else"
        let store = SecretPairedHubStore(secrets: MemorySecretStore())
        do {
            _ = try await RelayPairing.pair(payload: payload(relay), identity: me, link: relay, store: store, timeout: 2)
            XCTFail()
        } catch let e as RelayPairingError {
            XCTAssertEqual(e, .refused("That pairing code is wrong or has expired."))
        } catch { XCTFail("\(error)") }
        XCTAssertNil(store.load(for: me))
    }

    func testAMacThatIsNotThereIsNotPairedAndSaysSo() async {
        let relay = FakeRelay()
        relay.pairingSecret = "one-time"
        relay.hubOnline = false
        let store = SecretPairedHubStore(secrets: MemorySecretStore())
        do {
            _ = try await RelayPairing.pair(payload: payload(relay), identity: me, link: relay, store: store, timeout: 0.4, resendEvery: 0.1)
            XCTFail()
        } catch let e as RelayPairingError { XCTAssertEqual(e, .noAnswer) } catch { XCTFail("\(error)") }
        XCTAssertNil(store.load(for: me))
    }

    func testAPairedPhoneCanThenMakeARequest() async throws {
        let relay = FakeRelay()
        relay.pairingSecret = "one-time"
        let store = SecretPairedHubStore(secrets: MemorySecretStore())
        let paired = try await RelayPairing.pair(payload: payload(relay), identity: me, link: relay, store: store, timeout: 2)
        let t = RelayTransport(identity: me, hub: paired, link: relay, config: .fast())
        await t.start()
        let r = try await t.request(method: "GET", path: "/v1/health")
        XCTAssertEqual(r.status, 200)
        await t.stop()
    }
}
