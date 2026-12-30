import XCTest
@testable import PrinterPilot

/// END TO END against the REAL relay and a REAL hub (the hub's own code over fake printers), driven by
/// `hub/scripts/relay_e2e_swift.py`. It is skipped unless that script's control address is passed in
/// (`TEST_RUNNER_PP_RELAY_E2E_CONTROL`), so an ordinary run neither needs a network nor counts it as a pass.
///
/// The Swift side does everything a phone does (pairs, requests, subscribes, drops its own socket, is told the Mac is
/// asleep) and the Python side owns the hub and reports what the hub actually did. Every phase reports to the script,
/// which prints the whole account at the end.
final class RelayLiveE2ETests: XCTestCase {
    private var control: URL!
    private var relayURL: URL!

    private func ctl(_ path: String, method: String = "GET", body: [String: Any]? = nil) async throws -> [String: Any] {
        var r = URLRequest(url: control.appendingPathComponent(path), timeoutInterval: 60)
        r.httpMethod = method
        if let body { r.httpBody = try JSONSerialization.data(withJSONObject: body) }
        let (d, _) = try await URLSession.shared.data(for: r)
        return (try JSONSerialization.jsonObject(with: d) as? [String: Any]) ?? [:]
    }

    private func say(_ s: String) async { _ = try? await ctl("report", method: "POST", body: ["line": s]) }

    func testPhoneToRealHubThroughTheRealRelay() async throws {
        let env = ProcessInfo.processInfo.environment
        guard let c = env["PP_RELAY_E2E_CONTROL"], let u = URL(string: c) else {
            throw XCTSkip("Live relay end-to-end only runs under hub/scripts/relay_e2e_swift.py")
        }
        control = u
        relayURL = URL(string: env["PP_RELAY_URL"] ?? "https://relay.example.com")!
        let link = URLSessionRelayLink(baseURL: relayURL)
        await say("relay: \(relayURL.absoluteString)")

        // ---- 1. The real relay refuses a bad signature and accepts a good one -----------------------------------
        let probe = RelayIdentity()
        do {
            let challenge = try await link.fetchChallenge()
            let sock = try await link.openSocket()
            var sig = try Data(base64Encoded: probe.signChallenge(challenge))!
            sig[0] ^= 0xFF
            try await sock.send(RelayJSON.text(["type": "hello", "pubkey_b64": probe.routingPublicKeyB64,
                                                "signed_challenge_b64": sig.base64EncodedString(), "challenge": challenge]))
            var verdict = "closed without a frame"
            if let reply = try? await RelayTime.race(timeout: 10, sleep: RelayTime.sleep, { try await sock.receive() }),
               let f = RelayJSON.object(reply) { verdict = "\(f["type"] ?? "?"): \(f["reason"] ?? "")" }
            sock.close()
            await say("1a. live relay, CORRUPTED signature  -> \(verdict)")
            XCTAssertFalse(verdict.hasPrefix("hello-ack"), "the real relay must refuse a bad signature")
            let good = try await RelayHandshake.connect(link: link, identity: probe)
            good.close()
            await say("1b. live relay, valid signature      -> hello-ack")
        }

        // ---- 2. Pair with the real hub, identity in the REAL Keychain ------------------------------------------
        let account = "e2e-\(UUID().uuidString)"
        let keychain = KeychainRelayIdentityStore(service: "com.owlkaltd.printerpilot.relay.e2e", account: account)
        defer { SecItemDelete([kSecClass as String: kSecClassGenericPassword,
                               kSecAttrService as String: "com.owlkaltd.printerpilot.relay.e2e",
                               kSecAttrAccount as String: account] as CFDictionary) }
        let me = try RelayIdentityProvider.loadOrCreate(keychain)
        let store = SecretPairedHubStore(secrets: MemorySecretStore())
        let pairingReply = try await ctl("pairing")
        let payloadText = try XCTUnwrap(pairingReply["payload"] as? String)
        let payload = try RelayPairingPayload.parse(payloadText)
        XCTAssertEqual(payload.relayURL.absoluteString, relayURL.absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/")))
        let paired = try await RelayPairing.pair(payload: payload, identity: me, link: link, store: store, timeout: 25)
        await say("2.  paired with the real hub through the real relay (phone key \(me.shortName)..., Keychain-backed)")

        // ---- 3. A real request, compared with the same call made directly over HTTP ------------------------------
        let outbox = MemoryRelayOutbox()
        var cfg = RelayTransport.Config()
        cfg.offlineGrace = 4
        cfg.requestTimeout = 25
        let transport = RelayTransport(identity: me, hub: paired, link: link, outbox: outbox, config: cfg)
        await transport.start()
        let up = await transport.waitUntilConnected(timeout: 20)
        XCTAssertTrue(up, "phone never connected to the live relay")
        let client = RelayHubClient(transport: transport)
        _ = try await ctl("reset", method: "POST")
        let viaRelay = try await transport.request(method: "GET", path: "/v1/printers")
        let direct = try await ctl("direct/printers")
        let relayObj = try JSONSerialization.jsonObject(with: viaRelay.body)
        XCTAssertEqual(viaRelay.status, 200)
        XCTAssertTrue((relayObj as AnyObject).isEqual(direct["body"] as AnyObject), "relay answer differs from the hub's own HTTP answer")
        let printers = try await client.printers()
        await say("3.  GET /v1/printers via relay == via HTTP (\(printers.count) printer: \(printers.first?.id ?? "?"), state \(printers.first?.state.rawValue ?? "?"))")
        XCTAssertEqual(printers.first?.id, "sv08-max")

        // ---- 4. Duplicate suppression, live: one id sent twice, the hub acts once ------------------------------------
        let cmd = Data(#"{"action":"pause","args":{},"expect_state":"printing"}"#.utf8)
        let t4 = Date()
        let a = try await transport.request(method: "POST", path: "/v1/printers/sv08-max/commands", bodyJSON: cmd, id: "E2E-SWIFT-DUP")
        await say("4a. first send answered \(a.status) in \(String(format: "%.2f", Date().timeIntervalSince(t4)))s")
        let b: RelayResponse
        do { b = try await transport.request(method: "POST", path: "/v1/printers/sv08-max/commands", bodyJSON: cmd, id: "E2E-SWIFT-DUP") }
        catch { await say("4b. SECOND send failed after \(String(format: "%.2f", Date().timeIntervalSince(t4)))s: \(error)"); throw error }
        let sent4 = try await ctl("counts")["sent"] as? Int
        await say("4.  one command id sent twice -> hub's driver saw \(sent4 ?? -1) command(s); answers equal: \(a == b)")
        XCTAssertEqual(sent4, 1)
        XCTAssertEqual(a, b)

        // ---- 5. Pushed status ---------------------------------------------------------------------------------------
        _ = try await ctl("reset", method: "POST")
        var it = client.stream(printerId: "sv08-max").makeAsyncIterator()
        let firstData = try await it.next()
        let first = try HubCoding.decode(Printer.self, from: try XCTUnwrap(firstData))
        _ = try await ctl("flip", method: "POST")
        var last = first
        for _ in 0..<40 where last.state != .paused {
            let next = try await it.next()
            last = try HubCoding.decode(Printer.self, from: try XCTUnwrap(next))
        }
        await say("5.  pushed status: first \(first.state.rawValue) -> after the hub changed \(last.state.rawValue)")
        XCTAssertEqual(first.state, .printing)
        XCTAssertEqual(last.state, .paused)

        // ---- 6. Reconnect with a request in flight ---------------------------------------------------------------
        _ = try await ctl("reset", method: "POST")
        let before = await transport.connectionCount
        let inflight = Task { try await transport.request(method: "POST", path: "/v1/printers/sv08-max/commands", bodyJSON: cmd, id: "E2E-SWIFT-INFLIGHT") }
        try await Task.sleep(nanoseconds: 30_000_000)
        await transport.dropConnection()                  // the phone's socket dies while the request is out
        let r6 = try await inflight.value
        let after = await transport.connectionCount
        let sent6 = try await ctl("counts")["sent"] as? Int
        await say("6.  socket dropped mid-request -> answer \(r6.status), reconnects \(after - before), hub ran it \(sent6 ?? -1) time(s)")
        XCTAssertEqual(r6.status, 200)
        XCTAssertEqual(sent6, 1, "the hub must carry the command out exactly once")
        XCTAssertGreaterThan(after, before)

        // ---- 7. The Mac is asleep ------------------------------------------------------------------------------------
        _ = try await ctl("reset", method: "POST")
        _ = try await ctl("hub/offline", method: "POST")
        let t0 = Date()
        var told = "NO ERROR"
        do {
            _ = try await transport.request(method: "POST", path: "/v1/printers/sv08-max/commands", bodyJSON: cmd, id: "E2E-SWIFT-ASLEEP")
        } catch let f as RelayFailure { told = "\(f)" }
        let took = Date().timeIntervalSince(t0)
        await say("7a. hub offline: request failed in \(String(format: "%.1f", took))s with \(told)")
        XCTAssertEqual(told, "hubOffline")
        _ = try await ctl("hub/online", method: "POST")
        try await Task.sleep(nanoseconds: 20_000_000_000)
        let sent7 = try await ctl("counts")["sent"] as? Int
        await say("7b. hub back online, waited 20s: the cancelled command ran \(sent7 ?? -1) time(s) (must be 0)")
        XCTAssertEqual(sent7, 0, "a request the customer was told was cancelled ran after the Mac woke")

        // ---- 8. The control: what the live relay does if the phone does NOT withdraw -----------------------------
        await transport.stop()
        var noWithdraw = cfg
        noWithdraw.withdrawAbandoned = false
        let t2 = RelayTransport(identity: me, hub: paired, link: link, outbox: MemoryRelayOutbox(), config: noWithdraw)
        await t2.start()
        let up2 = await t2.waitUntilConnected(timeout: 20)
        XCTAssertTrue(up2)
        _ = try await ctl("reset", method: "POST")
        _ = try await ctl("hub/offline", method: "POST")
        do { _ = try await t2.request(method: "POST", path: "/v1/printers/sv08-max/commands", bodyJSON: cmd, id: "E2E-SWIFT-NOWITHDRAW") }
        catch {}
        _ = try await ctl("hub/online", method: "POST")
        var ranLate = 0
        for _ in 0..<45 {
            try await Task.sleep(nanoseconds: 1_000_000_000)
            ranLate = (try await ctl("counts")["sent"] as? Int) ?? -1
            if ranLate > 0 { break }
        }
        await say("8.  CONTROL, no withdraw: after the Mac woke the stale command ran \(ranLate) time(s) (the relay replays it)")
        await t2.withdrawForTesting("E2E-SWIFT-NOWITHDRAW")       // leave nothing parked on the live relay
        await t2.stop()
        await say("done")
        _ = try? await ctl("done", method: "POST")
    }
}
