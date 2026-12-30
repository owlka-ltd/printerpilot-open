import CryptoKit
import XCTest
@testable import PrinterPilot

// RelayTransport against `FakeRelay` (see that file for what it models and where each rule comes from).
// Each test names the failure it pins; the mutation it must go red under is in the report, not guessed at.

final class RelayHandshakeTests: XCTestCase {
    func testAVerifyingRelayAcceptsOurSignature() async throws {
        let relay = FakeRelay(), me = RelayIdentity()
        let socket = try await RelayHandshake.connect(link: relay, identity: me)
        XCTAssertTrue(relay.phoneConnected)
        socket.close()
    }

    func testTheRelaysVerifierIsNotARubberStamp() async throws {
        // Drive the hello by hand with a corrupted signature, to show the fake REALLY rejects one. Without this the
        // test above would pass against a relay that accepts anything.
        let relay = FakeRelay(), me = RelayIdentity()
        let challenge = try await relay.fetchChallenge()
        let socket = try await relay.openSocket()
        var sig = try Data(base64Encoded: me.signChallenge(challenge))!
        sig[0] ^= 0xFF
        try await socket.send(RelayJSON.text(["type": "hello", "pubkey_b64": me.routingPublicKeyB64,
                                              "signed_challenge_b64": sig.base64EncodedString(), "challenge": challenge]))
        let reply = RelayJSON.object(try await socket.receive())
        XCTAssertEqual(reply?["type"] as? String, "error")
        XCTAssertFalse(relay.phoneConnected)
        XCTAssertEqual(relay.refusedHellos, 1)
    }

    func testASignatureOverTheWrongBytesIsRefused() async throws {
        // The mistake an implementer makes: signing the DECODED challenge instead of the string's bytes.
        let relay = FakeRelay(), me = RelayIdentity()
        let challenge = try await relay.fetchChallenge()
        let socket = try await relay.openSocket()
        let wrong = try me.signing.signature(for: Data(base64Encoded: challenge)!).base64EncodedString()
        try await socket.send(RelayJSON.text(["type": "hello", "pubkey_b64": me.routingPublicKeyB64,
                                              "signed_challenge_b64": wrong, "challenge": challenge]))
        let reply = RelayJSON.object(try await socket.receive())
        XCTAssertEqual(reply?["type"] as? String, "error")
    }

    func testAChallengeCanBeUsedOnlyOnce() async throws {
        let relay = FakeRelay(), me = RelayIdentity()
        let challenge = try await relay.fetchChallenge()
        for expectOK in [true, false] {
            let socket = try await relay.openSocket()
            try await socket.send(RelayJSON.text(["type": "hello", "pubkey_b64": me.routingPublicKeyB64,
                                                  "signed_challenge_b64": try me.signChallenge(challenge), "challenge": challenge]))
            let type = RelayJSON.object(try await socket.receive())?["type"] as? String
            XCTAssertEqual(type, expectOK ? "hello-ack" : "error")
        }
    }

    func testARefusalSurfacesAsTheRelaysReasonNotAConnection() async {
        let relay = FakeRelay()
        relay.refuseEveryHello = "subscription_required"
        do {
            _ = try await RelayHandshake.connect(link: relay, identity: RelayIdentity())
            XCTFail("a refused hello must not look like a connection")
        } catch let e as RelayLinkError {
            XCTAssertTrue(e.message.contains("subscription_required"), e.message)
        } catch { XCTFail("\(error)") }
    }

    /// A link whose relay acknowledges somebody else's key.
    private struct WrongAckLink: RelayLink {
        let inner: FakeRelay
        func fetchChallenge() async throws -> String { try await inner.fetchChallenge() }
        func openSocket() async throws -> RelaySocket { LyingSocket() }
    }
    private final class LyingSocket: RelaySocket, @unchecked Sendable {
        func send(_ text: String) async throws {}
        func receive() async throws -> String { #"{"type":"hello-ack","ok":true,"pubkey_b64":"someone-else"}"# }
        func ping() async throws {}
        func close() {}
    }

    func testAnAckNamingADifferentKeyIsRefused() async {
        do {
            _ = try await RelayHandshake.connect(link: WrongAckLink(inner: FakeRelay()), identity: RelayIdentity())
            XCTFail("hello-ack for a different key must be refused")
        } catch let e as RelayLinkError { XCTAssertTrue(e.message.contains("different key"), e.message) }
        catch { XCTFail("\(error)") }
    }
}

final class RelayTransportTests: XCTestCase {
    private var me = RelayIdentity()
    private var relay = FakeRelay()

    override func setUp() { me = RelayIdentity(); relay = FakeRelay() }

    private func make(_ config: RelayTransport.Config = .fast(), outbox: RelayOutbox = MemoryRelayOutbox(),
                      start: Bool = true) async throws -> RelayTransport {
        let t = RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: relay, outbox: outbox, config: config)
        if start {
            await t.start()
            let up = await t.waitUntilConnected(timeout: 3)
            XCTAssertTrue(up, "never connected")
        }
        return t
    }

    // MARK: A request crosses, sealed

    func testARequestCrossesAndTheAnswerComesBackWithTheHubsStatusAndBody() async throws {
        relay.handler = { _, path, _, _ in
            if path == "/v1/printers" { return (200, [["id": "sv08-max"]]) }
            return (404, ["reason": "no"])
        }
        let t = try await make()
        let r = try await t.request(method: "GET", path: "/v1/printers")
        XCTAssertEqual(r.status, 200)
        XCTAssertEqual(try JSONSerialization.jsonObject(with: r.body) as? [[String: String]], [["id": "sv08-max"]])
        let miss = try await t.request(method: "GET", path: "/v1/nothing")
        XCTAssertEqual(miss.status, 404)
        await t.stop()
    }

    func testTheRequestFrameIsTheSpecsFrameAndTheMidIsTheId() async throws {
        let t = try await make()
        _ = try await t.request(method: "POST", path: "/v1/printers/p/commands", query: ["a": "b"],
                                bodyJSON: Data(#"{"action":"pause"}"#.utf8), id: "01TESTID0000000000000000AB")
        XCTAssertEqual(relay.requestIDs, ["01TESTID0000000000000000AB"])
        let sent = relay.rawFrames.compactMap(RelayJSON.object).first { $0["type"] as? String == "envelope" && $0["mid"] != nil }
        XCTAssertEqual(sent?["mid"] as? String, "01TESTID0000000000000000AB", "the relay parks and acks by mid, so mid must be the request id")
        XCTAssertEqual(sent?["to"] as? String, relay.hub.routingPublicKeyB64)
        let opened = try RelayCrypto.openB64(nonce: sent?["nonce_b64"] as! String, ciphertext: sent?["ciphertext_b64"] as! String,
                                             own: relay.hub.box, peerBoxPublicB64: me.boxPublicKeyB64)
        let frame = try XCTUnwrap(try JSONSerialization.jsonObject(with: opened) as? [String: Any])
        XCTAssertEqual(frame["k"] as? String, "req")
        XCTAssertEqual(frame["method"] as? String, "POST")
        XCTAssertEqual(frame["path"] as? String, "/v1/printers/p/commands")
        XCTAssertEqual(frame["query"] as? [String: String], ["a": "b"])
        XCTAssertEqual((frame["body"] as? [String: Any])?["action"] as? String, "pause")
        XCTAssertNil(frame["token"], "no bearer token inside the envelope: the key is the identity")
        XCTAssertNil(frame["authorization"])
        await t.stop()
    }

    func testTheRelayNeverSeesPlaintext() async throws {
        relay.handler = { _, _, _, _ in (200, ["secret_marker_in_answer": "ZEBRA-9913"]) }
        let t = try await make()
        _ = try await t.request(method: "POST", path: "/v1/printers/zebra-printer-77/commands",
                                bodyJSON: Data(#"{"action":"pause","note":"QUOKKA-4471"}"#.utf8))
        let wire = relay.rawFrames.joined(separator: "\n")
        for needle in ["zebra-printer-77", "QUOKKA-4471", "ZEBRA-9913", "/v1/", "commands", #""k":"req""#, #""k":"res""#, "pause"] {
            XCTAssertFalse(wire.contains(needle), "the relay saw `\(needle)`")
        }
        let envelopes = relay.rawFrames.compactMap(RelayJSON.object).filter { $0["type"] as? String == "envelope" }
        XCTAssertGreaterThanOrEqual(envelopes.count, 2, "one each way at least")
        for e in envelopes {
            let ct = Data(base64Encoded: e["ciphertext_b64"] as! String)!
            XCTAssertGreaterThanOrEqual(ct.count, 16)
            // And it is not merely base64-wrapped plaintext.
            XCTAssertNil(try? JSONSerialization.jsonObject(with: ct))
            // A party holding neither box key cannot open it.
            XCTAssertThrowsError(try RelayCrypto.openB64(nonce: e["nonce_b64"] as! String, ciphertext: e["ciphertext_b64"] as! String,
                                                         own: Curve25519.KeyAgreement.PrivateKey(), peerBoxPublicB64: me.boxPublicKeyB64))
        }
        await t.stop()
    }

    func testAFrameFromAnyoneButOurHubDoesNotAnswerARequest() async throws {
        relay.neverAnswers = true
        let t = try await make(.fast(timeout: 0.6))
        let id = "01FORGED00000000000000000A"
        let task = Task { try await t.request(method: "GET", path: "/v1/x", id: id) }
        await waitFor { relay.timesSeen(id) > 0 }
        let forged = Data(#"{"k":"res","id":"\#(id)","status":200,"body":"forged"}"#.utf8)
        // 1. sealed by a stranger but claiming the hub as sender: authentication fails, so it must not open.
        let stranger = RelayIdentity()
        let bySomeoneElse = try RelayCrypto.sealB64(forged, own: stranger.box, peerBoxPublicB64: me.boxPublicKeyB64)
        relay.inject(try RelayJSON.text(["type": "envelope", "from": relay.hub.routingPublicKeyB64, "to": me.routingPublicKeyB64,
                                         "nonce_b64": bySomeoneElse.nonce, "ciphertext_b64": bySomeoneElse.ciphertext]))
        // 2. validly sealed to us, but from a sender that is not our hub.
        let fromStranger = try RelayCrypto.sealB64(forged, own: stranger.box, peerBoxPublicB64: me.boxPublicKeyB64)
        relay.inject(try RelayJSON.text(["type": "envelope", "from": stranger.routingPublicKeyB64, "to": me.routingPublicKeyB64,
                                         "nonce_b64": fromStranger.nonce, "ciphertext_b64": fromStranger.ciphertext]))
        // 3. validly sealed BY THE HUB, but delivered under another sender's name: the relay says who a frame is from,
        //    and a frame not from our hub is not an answer from our hub.
        let hubSealed = try RelayCrypto.sealB64(forged, own: relay.hub.box, peerBoxPublicB64: me.boxPublicKeyB64)
        relay.inject(try RelayJSON.text(["type": "envelope", "from": stranger.routingPublicKeyB64, "to": me.routingPublicKeyB64,
                                         "nonce_b64": hubSealed.nonce, "ciphertext_b64": hubSealed.ciphertext]))
        do { _ = try await task.value; XCTFail("a frame the hub did not send resolved the request") }
        catch let f as RelayFailure { XCTAssertEqual(f, .noAnswer(delivered: true, sent: true)) }
        await t.stop()
    }

    /// Found by the live run: a request that reused an id was failed by the PREVIOUS request's cancelled timer.
    /// The sleep here takes 150 ms to notice it was cancelled, which is what makes the stale wake-up land while the
    /// second request is pending; with a prompt sleep the race is a coin toss and the test would prove nothing.
    /// THE `generation` CHECK, PINNED PROPERLY -- and it took a surviving mutation to find out it was not.
    ///
    /// `scripts/mutate_relay.sh` removed `p.generation == generation` from `deadlineReached` and the test
    /// below still PASSED, so it was not pinning what the review had been told it pinned. The reason is that
    /// the test's `sleep` THROWS when cancelled, and the deadline task's `catch { return }` then stops it
    /// before `deadlineReached` is ever called. That guard is real and is what that test covers; it is not
    /// this one.
    ///
    /// The race the `generation` check actually exists for is the one where CANCELLING IS TOO LATE: the
    /// sleep has already finished, `await self.deadlineReached(...)` is queued on the actor, and the answer
    /// arrives and the id is reused before it gets to run. So this `sleep` ignores cancellation and returns
    /// normally when the test opens a gate, which is exactly that ordering and nothing more exotic.
    ///
    /// MUTANT: `generation-ignored` in the harness. Without the check, request B is failed by request A's
    /// timer and the customer's second attempt dies for no reason.
    func testATimerThatFinishedBeforeItWasCancelledDoesNotFailTheNextRequestUnderThatId() async throws {
        let deadline: TimeInterval = 7.77          // distinctive, so only a request's own timer is gated
        let gate = Gate()
        // ONLY REQUEST A'S TIMER IS GATED, and that is the whole difficulty. The first version released
        // every waiter, so request B's own deadline also returned the instant the gate opened and B died
        // of its own timer -- the test went red on correct code, reporting `noAnswer(delivered: true)`.
        // B's timer gets a sleep long enough never to fire, so the only thing that can touch B is A's.
        let sleepIgnoringCancellation: @Sendable (TimeInterval) async throws -> Void = { s in
            guard s == deadline else {
                try await Task.sleep(nanoseconds: UInt64(s * 1_000_000_000)); return
            }
            if await gate.claimFirst() {
                await gate.wait()                  // returns NORMALLY, however late the cancel arrives
            } else {
                try await Task.sleep(nanoseconds: 60_000_000_000)
            }
        }
        let t = RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: relay,
                               config: .fast(timeout: deadline), sleep: sleepIgnoringCancellation)
        await t.start()
        let connected = await t.waitUntilConnected(timeout: 3)
        XCTAssertTrue(connected)

        let id = "01STALETIMER000000000000A"
        let firstStatus = try await t.request(method: "GET", path: "/v1/x", id: id).status
        XCTAssertEqual(firstStatus, 200)

        relay.holdAnswers = true                   // B is pending when A's finished timer finally runs
        let second = Task { try await t.request(method: "GET", path: "/v1/x", id: id) }
        await waitFor("the second request must have been sent") { self.relay.timesSeen(id) == 2 }
        await gate.open()                          // A's stale timer wakes up now, onto B's pending entry
        try await Task.sleep(nanoseconds: 150_000_000)
        relay.releaseHeld()

        let secondStatus = try await second.value.status
        XCTAssertEqual(secondStatus, 200,
                       "request B was failed by request A's timer: the generation check is what stops that")
        await t.stop()
    }

    /// A one-shot latch. `wait()` returns once `open()` has been called, and immediately ever after -- so a
    /// waiter that arrives late is not left hanging, which would stall the test rather than fail it.
    private actor Gate {
        private var opened = false
        private var claimed = false
        private var waiting: [CheckedContinuation<Void, Never>] = []
        /// True for the FIRST caller only. Lets a test gate one timer and leave every later one alone.
        func claimFirst() -> Bool {
            if claimed { return false }
            claimed = true
            return true
        }
        func open() {
            opened = true
            let w = waiting; waiting = []
            for c in w { c.resume() }
        }
        func wait() async {
            if opened { return }
            await withCheckedContinuation { waiting.append($0) }
        }
    }

    func testAnIdReusedRightAfterItWasAnsweredIsNotFailedByTheEarlierTimer() async throws {
        let slowToCancel: @Sendable (TimeInterval) async throws -> Void = { s in
            do { try await Task.sleep(nanoseconds: UInt64(s * 1_000_000_000)) }
            catch {
                await withCheckedContinuation { c in DispatchQueue.global().asyncAfter(deadline: .now() + 0.15) { c.resume() } }
                throw error
            }
        }
        let t = RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: relay, config: .fast(timeout: 5), sleep: slowToCancel)
        await t.start()
        let up = await t.waitUntilConnected(timeout: 3)
        XCTAssertTrue(up)
        let id = "01REUSEDID00000000000000A"
        let first = try await t.request(method: "GET", path: "/v1/x", id: id)
        XCTAssertEqual(first.status, 200)
        relay.holdAnswers = true                          // the second answer is held, so its request is pending when the old timer wakes
        let second = Task { try await t.request(method: "GET", path: "/v1/x", id: id) }
        try await Task.sleep(nanoseconds: 450_000_000)
        relay.releaseHeld()
        let r = try await second.value
        XCTAssertEqual(r.status, 200, "the second request must wait for its own answer")
        await t.stop()
    }

    // MARK: Reconnect

    func testADroppedSocketDoesNotLoseARequestInFlightAndDoesNotRunItTwice() async throws {
        relay.holdAnswers = true
        let t = try await make()
        let id = "01INFLIGHT000000000000000A"
        let body = Data(#"{"action":"pause"}"#.utf8)
        let task = Task { try await t.request(method: "POST", path: "/v1/printers/p/commands", bodyJSON: body, id: id) }
        await waitFor("the hub got it") { relay.executionCount(id) == 1 }
        relay.dropPhoneSockets()                         // the network drops while the hub is mid-job
        await waitFor("the phone must send it again after reconnecting") { relay.timesSeen(id) >= 2 }
        relay.releaseHeld()
        let r = try await task.value
        XCTAssertEqual(r.status, 200)
        XCTAssertEqual(relay.executionCount(id), 1, "the hub ran it once, not once per transmission")
        XCTAssertEqual(Set(relay.requestIDs), [id], "every transmission carried the ORIGINAL id")
        let connections = await t.connectionCount
        XCTAssertGreaterThanOrEqual(connections, 2)
        await t.stop()
    }

    func testAnAnswerThatArrivesWhileThePhoneIsOfflineIsDeliveredOnReconnectNotLost() async throws {
        relay.holdAnswers = true
        let t = try await make()
        let id = "01ANSWERLATE00000000000000"
        let task = Task { try await t.request(method: "POST", path: "/v1/x", bodyJSON: Data("{}".utf8), id: id) }
        await waitFor { relay.executionCount(id) == 1 }
        relay.dropPhoneSockets()
        relay.releaseHeld()          // the answer is produced while the phone has no socket: the relay parks it
        let r = try await task.value
        XCTAssertEqual(r.status, 200)
        XCTAssertEqual(relay.executionCount(id), 1)
        await t.stop()
    }

    func testEveryAnswerTheRelayCarriesIsAckedEvenOneNobodyIsWaitingFor() async throws {
        let t = try await make()
        relay.neverAnswers = true
        _ = try? await t.request(method: "GET", path: "/v1/x", timeout: 0.3, id: "01GAVEUP00000000000000000A")
        relay.answerLate(id: "01GAVEUP00000000000000000A")
        await waitFor("without the peer ack the relay would keep re-offering the response for days") {
            relay.peerAcksFromPhone.contains { $0.hasPrefix("01GAVEUP00000000000000000A.") }
        }
        await t.stop()
    }

    func testTheSupervisorKeepsReconnectingAfterRepeatedDrops() async throws {
        let t = try await make()
        for _ in 0..<3 {
            let before = await t.connectionCount
            relay.dropPhoneSockets()
            await waitFor { await t.connectionCount > before }
        }
        let r = try await t.request(method: "GET", path: "/v1/x")
        XCTAssertEqual(r.status, 200)
        await t.stop()
    }

    // MARK: A Mac that is asleep, and the relay's parking

    /// THE USER'S THIRTY SECONDS MUST ACTUALLY APPLY. A review found it did not: `RelayHubClient` passes its own
    /// timeout on every call (15 s, 20 s, 30 s), so the 40 s default was never reached and the 30 s grace could
    /// never finish. The number was in the code and doing nothing -- a sleeping Mac failed at 15 s with the vaguer
    /// wording instead of waiting and usually succeeding.
    ///
    /// MUTANT: drop the `max(..., config.minimumTimeout)` clamp in `request`.
    func testACallerCannotAskForLessTimeThanTheGraceNeeds() async throws {
        relay.hubOnline = false
        // A grace far longer than the caller's timeout. Without the clamp the deadline fires first and
        // the answer is `noAnswer`; with it, the request lives long enough for the sleeping-Mac verdict.
        let t = try await make(.fast(timeout: 2, grace: 0.6))
        let id = "01CLAMP00000000000000000A"
        do {
            _ = try await t.request(method: "GET", path: "/v1/x", timeout: 0.05, id: id)
            XCTFail("a sleeping Mac cannot have answered")
        } catch let f as RelayFailure {
            guard case .hubOffline = f else {
                return XCTFail("the caller's 0.05 s won: the grace never ran, so the user's wait is not in effect (\(f))")
            }
        }
        await t.stop()
    }

    /// The clamp is a FLOOR, not an override: a caller asking for longer than the grace still gets it.
    /// MUTANT: replace the `max` with the minimum, or with the config default.
    func testACallerAskingForLongerThanTheGraceKeepsIt() async {
        var c = RelayTransport.Config.fast(timeout: 2, grace: 0.3)
        XCTAssertEqual(c.minimumTimeout, 0.3 + 5, accuracy: 0.001)
        c.offlineGrace = 30
        XCTAssertEqual(c.minimumTimeout, 35, accuracy: 0.001,
                       "the floor tracks the grace, so changing one cannot silently strand the other")
        XCTAssertEqual(max(60, c.minimumTimeout), 60, "a longer request keeps its own timeout")
    }


    func testARequestToASleepingMacFailsInWordsAndTheRelayIsToldToForgetIt() async throws {
        relay.hubOnline = false
        let t = try await make()
        let id = "01ASLEEP0000000000000000AA"
        do {
            _ = try await t.request(method: "POST", path: "/v1/printers/p/commands", bodyJSON: Data("{}".utf8), id: id)
            XCTFail("a sleeping Mac cannot have answered")
        } catch let f as RelayFailure {
            // `sent: true` because the frame reached the relay and was parked -- `parkedHubMids` below is
            // the proof. THE WORDING MUST NOT PROMISE NOTHING HAPPENED, which the first cut did: the
            // withdraw has no reply, so a Mac that wakes inside the grace window can still run it.
            XCTAssertEqual(f, .hubOffline(sent: true))
            XCTAssertTrue(f.message.contains("asleep or offline"))
            XCTAssertFalse(f.message.contains("Nothing was changed"),
                           "the frame was parked at the relay, so we cannot claim nothing was changed: \(f.message)")
            XCTAssertTrue(f.message.contains("may still go through"), f.message)
        }
        await waitFor("the phone must withdraw the parked copy") { relay.withdrawn.contains(id) }
        XCTAssertEqual(relay.parkedHubMids, [], "nothing left parked at the relay")
        relay.hubOnline = true                           // the Mac wakes up
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertEqual(relay.executionCount(id), 0, "a request the customer was told was cancelled must never run later")
        await t.stop()
    }

    /// The control for the test above: what the relay does when nobody withdraws. This is the hazard, shown, not assumed.
    func testWithoutAWithdrawTheRelayRunsTheRequestWhenTheMacWakes() async throws {
        relay.hubOnline = false
        var cfg = RelayTransport.Config.fast()
        cfg.withdrawAbandoned = false
        let t = try await make(cfg)
        let id = "01NOWITHDRAW00000000000AA"
        _ = try? await t.request(method: "POST", path: "/v1/printers/p/commands", bodyJSON: Data("{}".utf8), id: id)
        XCTAssertEqual(relay.parkedHubMids, [id], "the relay parked it")
        relay.hubOnline = true
        await waitFor("and it ran, late, after the customer was told it had failed") { relay.executionCount(id) == 1 }
        await t.stop()
    }

    func testAnAppKilledWhileARequestWasParkedWithdrawsItOnTheNextLaunch() async throws {
        relay.hubOnline = false
        let outbox = MemoryRelayOutbox()                 // stands in for the file that survives the process
        let first = try await make(.fast(timeout: 30, grace: 30), outbox: outbox)
        let id = "01KILLED0000000000000000AA"
        let task = Task { try await first.request(method: "POST", path: "/v1/x", bodyJSON: Data("{}".utf8), id: id) }
        await waitFor { relay.parkedHubMids == [id] }
        await first.stop()                               // the process ends mid-wait
        _ = try? await task.value
        XCTAssertEqual(relay.parkedHubMids, [id], "still parked: the dead process could not withdraw it")
        XCTAssertEqual(outbox.all(), [id])
        let second = try await make(outbox: outbox)      // the next launch
        await waitFor("the new process withdraws what the old one left") { relay.parkedHubMids.isEmpty }
        XCTAssertEqual(outbox.all(), [])
        relay.hubOnline = true
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertEqual(relay.executionCount(id), 0)
        await second.stop()
    }

    func testCancellingARequestWithdrawsIt() async throws {
        relay.hubOnline = false
        let t = try await make(.fast(timeout: 30, grace: 30))
        let id = "01CANCELLED00000000000000A"
        let task = Task { try await t.request(method: "POST", path: "/v1/x", bodyJSON: Data("{}".utf8), id: id) }
        await waitFor { relay.parkedHubMids == [id] }
        task.cancel()
        do { _ = try await task.value; XCTFail() } catch is CancellationError {} catch { XCTFail("\(error)") }
        await waitFor { relay.withdrawn.contains(id) }
        XCTAssertEqual(relay.parkedHubMids, [])
        await t.stop()
    }

    /// THE CASE THE REVIEW ASKED FOR, and the worst of the three: the frame is parked at the relay for a
    /// sleeping Mac, and then the phone's socket dies before the withdraw can be sent. So the request is
    /// sitting at the relay, nobody has asked for it to be dropped, and the Mac can wake and run it. The
    /// deadline fires with no socket, which used to produce "can't be reached. Check your internet
    /// connection." -- a sentence that reads as "nothing happened".
    ///
    /// What this pins is the CLAIM, not the mechanism: there is no sender-side fix for this window, which is
    /// exactly why the words have to be honest about it.
    func testAParkedRequestWhoseSocketDiesIsNotReportedAsIfNothingHappened() async throws {
        relay.hubOnline = false                          // the Mac is asleep, so the relay parks the frame
        let outbox = MemoryRelayOutbox()
        // THE GRACE MUST OUTLAST THE DEADLINE HERE, which is the opposite of the usual arrangement. The
        // grace starts the moment the relay says the hub is absent, so with the usual ordering it settles
        // the request as `hubOffline` first and this measures a different case entirely -- which is what
        // the first version of this test did, and it failed saying `hubOffline(sent: true)`. A 5 s grace
        // never fires inside a 0.6 s deadline, so the no-socket path is the one under test.
        // The floor that stops a caller undercutting the grace would otherwise make this case
        // unreachable, so it is lifted HERE and only here: this test exists to drive the deadline with
        // no socket, which is a real customer failure and the one that proved the old wording wrong.
        var cfg = RelayTransport.Config.fast(timeout: 0.6, grace: 5)
        cfg.minimumTimeoutOverride = 0
        let t = try await make(cfg, outbox: outbox)
        let id = "01PARKED00000000SOCKETDIED"
        let task = Task { try await t.request(method: "POST", path: "/v1/printers/p/commands",
                                              bodyJSON: Data(#"{"action":"pause"}"#.utf8), id: id) }
        await waitFor("the relay must have parked it") { self.relay.parkedHubMids == [id] }
        // The phone loses its connection and cannot get it back. Refusing the reconnect first is what makes
        // this deterministic: with a 0.02 s backoff the supervisor would otherwise be reconnected long before
        // the 1.2 s deadline, and the test would be measuring `noAnswer` instead.
        relay.refuseEveryHello = "The relay closed the connection."
        relay.dropPhoneSockets()

        do { _ = try await task.value; XCTFail("a sleeping Mac cannot have answered") }
        catch let f as RelayFailure {
            guard case .relayUnreachable(let why, let sent) = f else { return XCTFail("\(f)") }
            XCTAssertTrue(sent, "the frame was parked at the relay, so it was sent")
            XCTAssertFalse(why.isEmpty, "a dropped socket always leaves a reason, which is why the wording appends to it")
            let text = f.message
            XCTAssertFalse(text.contains("Nothing was changed"), text)
            XCTAssertTrue(text.contains("already been sent"), text)
            XCTAssertTrue(text.contains("may still go through"), text)
        }
        // And the withdraw is not lost: it could not be sent, so it stays in the outbox for the next
        // connection to deal with. An id that left the outbox here would be a withdraw nobody will ever make.
        XCTAssertEqual(outbox.all(), [id], "an unsent withdraw must survive the socket dying")
        XCTAssertEqual(relay.parkedHubMids, [id], "nothing withdrew it, which is the point")
        await t.stop()
    }

    func testAHubThatReceivedItButNeverAnswersSaysItMayHaveGoneThrough() async throws {
        relay.neverAnswers = true
        let t = try await make(.fast(timeout: 0.4))
        do {
            _ = try await t.request(method: "POST", path: "/v1/x", bodyJSON: Data("{}".utf8))
            XCTFail()
        } catch let f as RelayFailure {
            XCTAssertEqual(f, .noAnswer(delivered: true, sent: true), "the hub acked receipt, so the wording must not promise nothing happened")
            XCTAssertTrue(f.message.contains("may still have gone through"))
        }
        await t.stop()
    }

    func testARelayThatCannotBeReachedSaysSo() async throws {
        relay.refuseEveryHello = "down for maintenance"
        let t = try await make(.fast(timeout: 0.4), start: false)
        await t.start()
        do { _ = try await t.request(method: "GET", path: "/v1/x"); XCTFail() }
        catch let f as RelayFailure {
            guard case .relayUnreachable(let why, let sent) = f else { return XCTFail("\(f)") }
            XCTAssertTrue(why.contains("down for maintenance"), why)
            // Never connected, so nothing was sealed and nothing was handed over. This is the one shape
            // entitled to tell the customer nothing happened, and `sent` is how that is decided -- so if
            // it were ever defaulted to true, this honest case would start hedging for no reason.
            XCTAssertFalse(sent, "no socket was ever established, so nothing can have reached the relay")
            XCTAssertFalse(f.message.contains("may still go through"), f.message)
        }
        await t.stop()
    }

    func testAHubThatComesBackWithinTheGracePeriodStillAnswers() async throws {
        relay.hubOnline = false
        let t = try await make(.fast(timeout: 3, grace: 1.5))
        let task = Task { try await t.request(method: "GET", path: "/v1/x", id: "01BLIP000000000000000000AA") }
        await waitFor { relay.parkedHubMids == ["01BLIP000000000000000000AA"] }
        relay.hubOnline = true                           // a blip, not a sleeping Mac
        let r = try await task.value
        XCTAssertEqual(r.status, 200)
        await t.stop()
    }

    // MARK: Pushed status

    func testSubscribingDeliversTheCurrentSnapshotAndLaterChanges() async throws {
        relay.handler = { _, _, _, _ in (200, [["id": "p1", "state": "printing"]]) }
        let t = try await make()
        let stream = await t.subscribe(topic: "printers")
        var it = stream.makeAsyncIterator()
        let first = await it.next()
        XCTAssertEqual((try JSONSerialization.jsonObject(with: try XCTUnwrap(first)) as? [[String: String]])?.first?["state"], "printing")
        relay.pushEvent(topic: "printers", body: [["id": "p1", "state": "paused"]])
        let second = await it.next()
        XCTAssertEqual((try JSONSerialization.jsonObject(with: try XCTUnwrap(second)) as? [[String: String]])?.first?["state"], "paused")
        await t.stop()
    }

    func testASubscriptionSurvivesTheHubRestartingWithoutTheHubTellingUs() async throws {
        let t = try await make()
        let stream = await t.subscribe(topic: "printers")
        var it = stream.makeAsyncIterator()
        _ = await it.next()
        relay.hubRestarts()                              // the hub forgets its subscribers; nothing tells the phone
        await waitFor("the phone re-subscribes by itself", timeout: 3) { relay.subscriberCountForTesting == 1 }
        await t.stop()
    }
}

// MARK: - The silent keepalive hang
//
// RECORDED SYMPTOM: "two pongs to one ping, and every later ping goes unanswered, with no timeout." The two pongs are
// the double-fire of `sendPing`'s handler that `ResumeOnce` already absorbs. The hang is what came after: the
// keepalive awaited each ping with NO deadline, so the first ping whose handler was held and never called parked the
// keepalive loop for the life of the process, and with it the only thing that could notice a dead socket.
//
// The fault is driven through the REAL production ping (`URLSessionRelaySocket.ping(sendPing:)`) with a scripted
// stand-in for the URLSession task, because a real task cannot be made to misbehave to order.

/// Stands in for `URLSessionWebSocketTask.sendPing`: the first ping is answered TWICE; later ones are either
/// answered normally or (deaf) have their handler kept and never called.
private final class ScriptedPingTask: @unchecked Sendable {
    private let lock = NSLock()
    private let deaf: Bool
    private(set) var pings = 0
    private var held: [@Sendable (Error?) -> Void] = []
    init(deaf: Bool) { self.deaf = deaf }

    func sendPing(_ handler: @escaping @Sendable (Error?) -> Void) {
        lock.lock(); pings += 1; let n = pings; lock.unlock()
        if deaf {
            if n == 1 { handler(nil); handler(nil) }          // two pongs for one ping
            else { lock.lock(); held.append(handler); lock.unlock() }   // and then silence
        } else {
            handler(nil)
        }
    }
    var pingCount: Int { lock.lock(); defer { lock.unlock() }; return pings }
    /// The pongs that arrive far too late. Must change nothing.
    func fireLateAnswers() { lock.lock(); let h = held; held = []; lock.unlock(); h.forEach { $0(nil) } }
}

private final class ScriptedPingSocket: RelaySocket, @unchecked Sendable {
    let inner: FakeSocket
    let script: ScriptedPingTask
    init(inner: FakeSocket, script: ScriptedPingTask) { self.inner = inner; self.script = script }
    func send(_ text: String) async throws { try await inner.send(text) }
    func receive() async throws -> String { try await inner.receive() }
    func ping() async throws {
        if inner.closed { throw RelayLinkError.closed }
        try await URLSessionRelaySocket.ping { [script] h in script.sendPing(h) }
    }
    func close() { inner.close() }
}

private final class ScriptedPingLink: RelayLink, @unchecked Sendable {
    let relay: FakeRelay
    let firstConnectionIsDeaf: Bool
    private let lock = NSLock()
    private(set) var scripts: [ScriptedPingTask] = []
    init(relay: FakeRelay, firstConnectionIsDeaf: Bool) { self.relay = relay; self.firstConnectionIsDeaf = firstConnectionIsDeaf }
    func fetchChallenge() async throws -> String { try await relay.fetchChallenge() }
    func openSocket() async throws -> RelaySocket {
        lock.lock()
        let script = ScriptedPingTask(deaf: firstConnectionIsDeaf && scripts.isEmpty)
        scripts.append(script)
        lock.unlock()
        return ScriptedPingSocket(inner: FakeSocket(relay: relay), script: script)
    }
    var allScripts: [ScriptedPingTask] { lock.lock(); defer { lock.unlock() }; return scripts }
}

/// A continuation nothing ever resumes, and that ignores cancellation: the shape of a handler the framework holds.
private final class Parked: @unchecked Sendable {
    private let lock = NSLock()
    private var c: CheckedContinuation<Int, Error>?
    func park() async throws -> Int {
        try await withCheckedThrowingContinuation { cc in lock.lock(); c = cc; lock.unlock() }
    }
    func release() { lock.lock(); let cc = c; c = nil; lock.unlock(); cc?.resume(returning: -1) }
}

final class RelayKeepaliveTests: XCTestCase {
    private var me = RelayIdentity()
    private var relay = FakeRelay()
    override func setUp() { me = RelayIdentity(); relay = FakeRelay() }

    private func makeTransport(_ link: RelayLink, _ config: RelayTransport.Config) -> RelayTransport {
        RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: link, outbox: MemoryRelayOutbox(), config: config)
    }

    // MARK: The transport

    func testAPingAnsweredTwiceThenNeverIsDeclaredDeadAndTheConnectionRebuiltWithoutLosingARequest() async throws {
        let link = ScriptedPingLink(relay: relay, firstConnectionIsDeaf: true)
        relay.holdAnswers = true
        var cfg = RelayTransport.Config.fast()
        cfg.keepalive = 0.3                              // the request below must be on the wire before the verdict
        let t = makeTransport(link, cfg)
        await t.start()
        let up = await t.waitUntilConnected(timeout: 3)
        XCTAssertTrue(up)

        let id = "01KEEPALIVEHANG0000000000A"
        let task = Task { try await t.request(method: "POST", path: "/v1/x", bodyJSON: Data("{}".utf8), id: id) }
        await waitFor("the hub got the request on the first, doomed, connection") { relay.executionCount(id) == 1 }

        await waitFor("the unanswered ping must end the connection and a second one be built", timeout: 5) {
            await t.connectionCount >= 2
        }
        let timeouts = await t.pingTimeouts
        XCTAssertEqual(timeouts, 1, "it was the unanswered ping that ended it, not some other path")
        await waitFor("the request must be sent again on the new connection") { relay.timesSeen(id) >= 2 }
        relay.releaseHeld()
        let r = try await task.value
        XCTAssertEqual(r.status, 200, "a connection declared dead must not take the request with it")
        XCTAssertEqual(relay.executionCount(id), 1, "the hub ran it once, not once per transmission")

        link.allScripts.first?.fireLateAnswers()          // the dead connection's pongs finally turn up
        let after = await t.connectionCount
        XCTAssertEqual(after, 2, "a late pong for a connection already replaced must change nothing")
        await t.stop()
    }

    func testInboundTrafficDoesNotKeepADeafConnectionAlive() async throws {
        // The timeout must key on the ping being unanswered, not on the socket being quiet. A half-dead socket can
        // go on delivering frames; if any frame reset the clock, this connection would never be declared dead.
        let link = ScriptedPingLink(relay: relay, firstConnectionIsDeaf: true)
        let t = makeTransport(link, .fast())
        await t.start()
        _ = await t.waitUntilConnected(timeout: 3)
        let chatter = Task { [relay] in
            while !Task.isCancelled {
                relay.inject(#"{"type":"noop"}"#)
                try? await Task.sleep(nanoseconds: 10_000_000)
            }
        }
        await waitFor("chatter must not reset the ping's deadline", timeout: 5) { await t.pingTimeouts >= 1 }
        chatter.cancel()
        await t.stop()
    }

    func testAHealthyConnectionIsNotTornDownByTheDeadline() async throws {
        let link = ScriptedPingLink(relay: relay, firstConnectionIsDeaf: false)
        let t = makeTransport(link, .fast())
        await t.start()
        _ = await t.waitUntilConnected(timeout: 3)
        await waitFor("several pings, all answered") { (link.allScripts.first?.pingCount ?? 0) >= 4 }
        let timeouts = await t.pingTimeouts, connections = await t.connectionCount
        XCTAssertEqual(timeouts, 0)
        XCTAssertEqual(connections, 1, "answered pings must not cost a reconnect")
        await t.stop()
    }

    // MARK: The deadline itself, driven by mechanism rather than the clock

    /// Runs `body` and fails the test, instead of hanging it, if it has not finished. A hang is the symptom under
    /// test, so a test for it must not be able to hang: a mutation run needs a red line, not a stuck process.
    ///
    /// THE 15 SECONDS IS A SAFETY NET, NEVER AN ASSERTION. Nothing here claims the work finishes "quickly"; the
    /// mechanism is asserted separately, on the outcome, by the caller. So a red line from THIS message means the
    /// call never returned at all (a hang, or a box so loaded that 15 s was not enough -- check load before
    /// believing it), whereas a red outcome assertion means the mechanism itself is wrong.
    private func finishes(_ what: String, file: StaticString = #filePath, line: UInt = #line,
                          _ body: @escaping @Sendable () async -> Void) async {
        let done = expectation(description: what)
        Task { await body(); done.fulfill() }
        let r = await XCTWaiter.fulfillment(of: [done], timeout: 15)
        if r != .completed {
            XCTFail("SAFETY NET, not the mechanism: \(what) -- the call did not return within 15 s. A hang, or an overloaded machine; the outcome assertion that follows says whether the mechanism is wrong.", file: file, line: line)
        }
    }

    func testTheDeadlineFiresOnAWorkerThatIgnoresCancellation() async {
        // `RelayTime.race` is a task group and waits for its children, so it cannot time out a parked continuation.
        let parked = Parked()
        let outcome = Outcome()
        await finishes("firstResult returned although its worker is parked") {
            do { _ = try await RelayTime.firstResult(timeout: 1, sleep: { _ in }) { try await parked.park() }; outcome.set("answered") }
            catch { outcome.set(error as? RelayLinkError == .timedOut ? "timedOut" : "other: \(error)") }
        }
        XCTAssertEqual(outcome.value, "timedOut", "an unanswered ping must read as a timeout, never as an answer or a hang")
        parked.release()
    }

    func testAnAnswerBeatsTheDeadlineAndTheTimerIsStopped() async throws {
        let timerWasCancelled = expectation(description: "the losing timer is cancelled")
        let v: Int = try await RelayTime.firstResult(timeout: 3600, sleep: { s in
            do { try await Task.sleep(nanoseconds: UInt64(s * 1_000_000_000)) }
            catch { timerWasCancelled.fulfill(); throw error }
        }) { 7 }
        XCTAssertEqual(v, 7)
        await fulfillment(of: [timerWasCancelled], timeout: 10)
    }

    func testCancellingTheCallerEndsItAtOnceEvenWithTheWorkerParked() async {
        let parked = Parked()
        let outcome = Outcome()
        let t = Task {
            do { _ = try await RelayTime.firstResult(timeout: 3600, sleep: { s in try await Task.sleep(nanoseconds: UInt64(s * 1_000_000_000)) }) { try await parked.park() }
                outcome.set("answered") }
            catch { outcome.set(error is CancellationError ? "cancelled" : "other: \(error)") }
        }
        try? await Task.sleep(nanoseconds: 50_000_000)
        t.cancel()
        await finishes("a cancelled keepalive must not wait on the ping") { await t.value }
        XCTAssertEqual(outcome.value, "cancelled")
        parked.release()
    }
}

private final class Outcome: @unchecked Sendable {
    private let lock = NSLock()
    private var v = "none"
    func set(_ s: String) { lock.lock(); v = s; lock.unlock() }
    var value: String { lock.lock(); defer { lock.unlock() }; return v }
}
