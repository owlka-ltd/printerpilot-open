import CryptoKit
import Foundation
import XCTest
@testable import PrinterPilot

/// An in-memory stand-in for the relay AND a hub, for the transport tests. It models only what the real relay
/// and the real hub do that the phone depends on, each cross-checked against their source:
///  * relay `hello`: verifies the ed25519 signature over the challenge STRING and refuses a bad one (auth.rs);
///  * routing by public key, adding `from`; sealed bodies are never opened by the relay;
///  * a frame with a `mid` for an ABSENT peer is PARKED and re-offered when that peer next says hello; the sender gets
///    a `peer-offline` control frame; a frame without a `mid` is simply dropped (routing.rs `route_frame`);
///  * `withdraw` drops a parked frame its sender parked (routing.rs `route_withdraw`);
///  * the hub: peer ack for every mid, a repeated non-GET id is answered from the first call and never run twice
///    (tunnel.py), `sub` is answered with a snapshot.
/// The REAL relay and hub are exercised by `RelayLiveE2ETests`; this exists so each failure mode can be forced.
final class FakeSocket: RelaySocket, @unchecked Sendable {
    private let lock = NSLock()
    private let stream: AsyncThrowingStream<String, Error>
    private let continuation: AsyncThrowingStream<String, Error>.Continuation
    private var iterator: AsyncThrowingStream<String, Error>.Iterator
    weak var relay: FakeRelay?
    var phoneKey: String?
    private(set) var closed = false

    init(relay: FakeRelay) {
        self.relay = relay
        var c: AsyncThrowingStream<String, Error>.Continuation!
        stream = AsyncThrowingStream { c = $0 }
        continuation = c
        iterator = stream.makeAsyncIterator()
    }

    func push(_ text: String) { continuation.yield(text) }

    func send(_ text: String) async throws {
        if closed { throw RelayLinkError.closed }
        relay?.received(text, from: self)
    }
    func receive() async throws -> String {
        guard let next = try await iterator.next() else { throw RelayLinkError.closed }
        return next
    }
    func ping() async throws { if closed { throw RelayLinkError.closed } }
    func close() {
        lock.lock()
        let was = closed
        closed = true
        lock.unlock()
        if !was {
            continuation.finish(throwing: RelayLinkError.closed)
            relay?.socketClosed(self)
        }
    }
}

final class FakeRelay: RelayLink, @unchecked Sendable {
    let hub = RelayIdentity()
    private let lock = NSLock()

    // Relay state
    private var challenges = Set<String>()
    private var online: [String: FakeSocket] = [:]
    private(set) var seen: [String] = []                       // every raw frame that crossed, either way
    private(set) var parkedForHub: [(mid: String, from: String, wire: [String: Any])] = []
    private var parkedForPhone: [String: [[String: Any]]] = [:]
    private(set) var withdrawn: [String] = []
    private(set) var helloCount = 0
    private(set) var refusedHellos = 0
    var hubOnline = true { didSet { if hubOnline && !oldValue { replayParkedToHub() } } }
    var refuseEveryHello: String?

    // Hub state
    var pairingSecret: String?
    /// (token, phone routing, phone box, hub routing) -> "" to accept, else the refusal. nil = the Mac has no owner.
    var accountCheck: ((String, String, String, String) -> String)?
    private(set) var peers: [String: String] = [:]             // phone routing -> phone box
    var handler: (String, String, [String: String], Any) -> (Int, Any) = { _, _, _, _ in (200, [String: Any]()) }
    private(set) var requestsSeen: [(id: String, method: String, path: String)] = []
    private(set) var executions: [String: Int] = [:]
    private var answers: [String: (Int, Any)] = [:]
    var holdAnswers = false
    private var held: [(phone: String, id: String)] = []
    private var subscribers = Set<String>()
    var neverAnswers = false
    private(set) var peerAcksFromPhone: [String] = []

    // MARK: RelayLink

    func fetchChallenge() async throws -> String {
        let c = Data((0..<32).map { _ in UInt8.random(in: 0...255) }).base64EncodedString()
        lock.lock(); challenges.insert(c); lock.unlock()
        return c
    }

    func openSocket() async throws -> RelaySocket { FakeSocket(relay: self) }

    // MARK: Test controls

    func dropPhoneSockets() {
        lock.lock(); let sockets = Array(online.values); lock.unlock()
        sockets.forEach { $0.close() }
    }
    var phoneConnected: Bool { lock.lock(); defer { lock.unlock() }; return !online.isEmpty }
    var parkedHubMids: [String] { lock.lock(); defer { lock.unlock() }; return parkedForHub.map(\.mid) }
    var rawFrames: [String] { lock.lock(); defer { lock.unlock() }; return seen }
    func executionCount(_ id: String) -> Int { lock.lock(); defer { lock.unlock() }; return executions[id] ?? 0 }
    var totalExecutions: Int { lock.lock(); defer { lock.unlock() }; return executions.values.reduce(0, +) }
    func timesSeen(_ id: String) -> Int { lock.lock(); defer { lock.unlock() }; return requestsSeen.filter { $0.id == id }.count }
    var requestIDs: [String] { lock.lock(); defer { lock.unlock() }; return requestsSeen.map(\.id) }

    /// The hub process restarting: it forgets who is subscribed. The phone is never told.
    func hubRestarts() { lock.lock(); subscribers.removeAll(); lock.unlock() }

    var subscriberCountForTesting: Int { lock.lock(); defer { lock.unlock() }; return subscribers.count }

    /// Puts a raw text frame on the connected phone's socket, as a misbehaving network or relay might.
    func inject(_ text: String) {
        lock.lock(); let socks = Array(online.values); lock.unlock()
        socks.forEach { $0.push(text) }
    }

    /// The hub produces an answer for `id` now, whether or not anyone is still waiting for it.
    func answerLate(id: String, status: Int = 200, body: Any = [String: Any]()) {
        lock.lock(); answers[id] = (status, body); let phone = online.keys.first; lock.unlock()
        if let phone { sendAnswer(id: id, to: phone) }
    }

    func releaseHeld() {
        lock.lock(); let items = held; held = []; lock.unlock()
        for item in items { sendAnswer(id: item.id, to: item.phone) }
    }

    func pushEvent(topic: String, body: Any) {
        lock.lock(); let to = Array(subscribers); lock.unlock()
        for phone in to { toPhone(phone, ["k": "ev", "topic": topic, "body": body], mid: nil) }
    }

    // MARK: Relay

    func received(_ text: String, from socket: FakeSocket) {
        lock.lock(); seen.append(text); lock.unlock()
        guard let f = RelayJSON.object(text), let type = f["type"] as? String else { return }
        if socket.phoneKey == nil {
            hello(f, type: type, socket: socket)
            return
        }
        guard let phone = socket.phoneKey else { return }
        switch type {
        case "envelope":
            guard f["to"] as? String == hub.routingPublicKeyB64 else { return }
            let mid = f["mid"] as? String
            lock.lock(); let up = hubOnline; lock.unlock()
            if up { hubReceives(f, from: phone) } else {
                if let mid {
                    var wire = f; wire["from"] = phone; wire.removeValue(forKey: "mid"); wire["mid"] = mid
                    lock.lock()
                    parkedForHub.removeAll { $0.mid == mid }          // a same-mid hold is refreshed, not duplicated
                    parkedForHub.append((mid, phone, wire))
                    lock.unlock()
                }
                socket.push((try? RelayJSON.text(["type": "peer-offline", "to": hub.routingPublicKeyB64])) ?? "")
            }
        case "withdraw":
            guard let mid = f["mid"] as? String else { return }
            lock.lock()
            withdrawn.append(mid)
            parkedForHub.removeAll { $0.mid == mid && $0.from == phone }
            lock.unlock()
        case "relay-ack":
            if let mid = f["mid"] as? String { lock.lock(); peerAcksFromPhone.append(mid); lock.unlock() }
        default: break
        }
    }

    private func hello(_ f: [String: Any], type: String, socket: FakeSocket) {
        lock.lock(); helloCount += 1; lock.unlock()
        func refuse(_ reason: String) {
            lock.lock(); refusedHellos += 1; lock.unlock()
            socket.push((try? RelayJSON.text(["type": "error", "reason": reason])) ?? "")
        }
        if let why = refuseEveryHello { return refuse(why) }
        guard type == "hello", let pub = f["pubkey_b64"] as? String, let challenge = f["challenge"] as? String,
              let sigB64 = f["signed_challenge_b64"] as? String, let sig = Data(base64Encoded: sigB64),
              let raw = Data(base64Encoded: pub), let key = try? Curve25519.Signing.PublicKey(rawRepresentation: raw)
        else { return refuse("hello parse error") }
        lock.lock(); let known = challenges.remove(challenge) != nil; lock.unlock()
        guard known else { return refuse("challenge missing, expired, or already used") }
        guard key.isValidSignature(sig, for: Data(challenge.utf8)) else { return refuse("signature verify failed") }
        socket.phoneKey = pub
        lock.lock()
        online[pub] = socket
        let backlog = parkedForPhone.removeValue(forKey: pub) ?? []
        lock.unlock()
        socket.push((try? RelayJSON.text(["type": "hello-ack", "ok": true, "pubkey_b64": pub])) ?? "")
        for wire in backlog { socket.push((try? RelayJSON.text(wire)) ?? "") }
    }

    func socketClosed(_ s: FakeSocket) {
        lock.lock()
        if let k = s.phoneKey, online[k] === s { online.removeValue(forKey: k) }
        lock.unlock()
    }

    private func replayParkedToHub() {
        lock.lock(); let items = parkedForHub; parkedForHub = []; lock.unlock()
        for item in items { hubReceives(item.wire, from: item.from) }
    }

    // MARK: Hub

    private func hubReceives(_ env: [String: Any], from phone: String) {
        guard let n = env["nonce_b64"] as? String, let c = env["ciphertext_b64"] as? String else { return }
        lock.lock(); let box = peers[phone]; lock.unlock()
        guard let box else { return pairAttempt(env, from: phone, nonce: n, ciphertext: c) }
        guard let plain = try? RelayCrypto.openB64(nonce: n, ciphertext: c, own: hub.box, peerBoxPublicB64: box),
              let frame = (try? JSONSerialization.jsonObject(with: plain)) as? [String: Any] else { return }
        if let mid = env["mid"] as? String {
            sendRaw(to: phone, ["type": "relay-ack", "to": phone, "mid": mid, "hop": "peer"])
        }
        switch frame["k"] as? String {
        case "req":
            guard let id = frame["id"] as? String, let method = frame["method"] as? String,
                  let path = frame["path"] as? String else { return }
            lock.lock(); requestsSeen.append((id, method, path)); lock.unlock()
            serve(frame, id: id, method: method, path: path, phone: phone)
        case "sub":
            guard frame["on"] as? Bool == true else {
                lock.lock(); subscribers.remove(phone); lock.unlock()
                return
            }
            lock.lock(); subscribers.insert(phone); lock.unlock()
            let snapshot = handler("GET", "/v1/printers", [:], NSNull()).1
            toPhone(phone, ["k": "ev", "topic": "printers", "body": snapshot], mid: nil)
        default: break
        }
    }

    private func serve(_ frame: [String: Any], id: String, method: String, path: String, phone: String) {
        lock.lock()
        if neverAnswers { lock.unlock(); return }
        let isHeld = held.contains(where: { $0.id == id })
        let fresh = method == "GET" || (answers[id] == nil && !isHeld)
        if fresh {
            executions[id, default: 0] += 1
            let query = (frame["query"] as? [String: String]) ?? [:]
            let result = handler(method, path, query, frame["body"] ?? NSNull())
            answers[id] = result
            if holdAnswers { held.append((phone, id)); lock.unlock(); return }
            lock.unlock()
            sendAnswer(id: id, to: phone)
        } else if answers[id] != nil && !isHeld {
            lock.unlock()
            sendAnswer(id: id, to: phone)                // a repeat: the FIRST answer, not a second run
        } else {
            lock.unlock()                                // still held: it will be sent at release
        }
    }

    private func sendAnswer(id: String, to phone: String) {
        lock.lock(); let a = answers[id]; lock.unlock()
        guard let a else { return }
        toPhone(phone, ["k": "res", "id": id, "status": a.0, "body": a.1], mid: "\(id).\(UInt32.random(in: 0...UInt32.max))")
    }

    private func pairAttempt(_ env: [String: Any], from phone: String, nonce: String, ciphertext: String) {
        guard let blob = Data(base64Encoded: ciphertext), blob.count > 32 else { return }
        let phoneBox = blob.prefix(32).base64EncodedString()
        let sealed = blob.dropFirst(32).base64EncodedString()
        guard let plain = try? RelayCrypto.openB64(nonce: nonce, ciphertext: sealed, own: hub.box, peerBoxPublicB64: phoneBox),
              let body = (try? JSONSerialization.jsonObject(with: plain)) as? [String: Any],
              body["k"] as? String == "pair", body["routing"] as? String == phone else { return }
        if let token = body["identity_token"] as? String {
            // The hub's account path (relay_client._pair_by_account): refuse unless `accountCheck` says yes. The check
            // is handed exactly what the real hub can observe: the token, the sender's keys and its OWN routing key.
            let why = accountCheck?(token, phone, phoneBox, hub.routingPublicKeyB64) ?? "This Mac has not been set up yet."
            if why.isEmpty { lock.lock(); peers[phone] = phoneBox; lock.unlock() }
            toPhone(phone, why.isEmpty ? ["k": "pair-ok"] : ["k": "pair-refused", "reason": why], mid: nil, boxOverride: phoneBox)
            return
        }
        lock.lock()
        let ok = body["secret"] as? String == pairingSecret && pairingSecret != nil
        if ok { peers[phone] = phoneBox; pairingSecret = nil }
        lock.unlock()
        toPhone(phone, ok ? ["k": "pair-ok"] : ["k": "pair-refused", "reason": "That pairing code is wrong or has expired."],
                mid: nil, boxOverride: phoneBox)
    }

    // MARK: Delivery to the phone

    private func sendRaw(to phone: String, _ obj: [String: Any]) {
        guard let text = try? RelayJSON.text(obj) else { return }
        lock.lock(); seen.append(text); let sock = online[phone]; lock.unlock()
        sock?.push(text)
    }

    private func toPhone(_ phone: String, _ frame: [String: Any], mid: String?, boxOverride: String? = nil) {
        lock.lock(); let box = boxOverride ?? peers[phone]; lock.unlock()
        guard let box, let plain = try? JSONSerialization.data(withJSONObject: frame),
              let sealed = try? RelayCrypto.sealB64(plain, own: hub.box, peerBoxPublicB64: box) else { return }
        var env: [String: Any] = ["type": "envelope", "from": hub.routingPublicKeyB64, "to": phone,
                                  "nonce_b64": sealed.nonce, "ciphertext_b64": sealed.ciphertext]
        if let mid { env["mid"] = mid }
        guard let text = try? RelayJSON.text(env) else { return }
        lock.lock(); seen.append(text)
        if let sock = online[phone] {
            lock.unlock()
            sock.push(text)
        } else {
            if mid != nil { parkedForPhone[phone, default: []].append(env) }      // held until the phone says hello
            lock.unlock()
        }
    }

    /// The wire form a paired phone and this hub use, ready for `RelayTransport`.
    func pairedHub(for phone: RelayIdentity, relayURL: String = "https://relay.test") -> PairedHub {
        lock.lock(); peers[phone.routingPublicKeyB64] = phone.boxPublicKeyB64; lock.unlock()
        return PairedHub(relayURL: relayURL, hubRouting: hub.routingPublicKeyB64, hubBox: hub.boxPublicKeyB64,
                         phoneRouting: phone.routingPublicKeyB64)
    }
}

extension RelayTransport.Config {
    /// Short timings so the failure paths run in a fraction of a second.
    static func fast(timeout: TimeInterval = 2, grace: TimeInterval = 0.25) -> Self {
        var c = RelayTransport.Config()
        c.requestTimeout = timeout
        c.offlineGrace = grace
        c.keepalive = 0.1
        c.pongTimeout = 0.2
        c.helloTimeout = 1
        c.backoffMin = 0.02
        c.backoffMax = 0.1
        c.resubscribeEvery = 0.2
        return c
    }
}

func eventually(_ timeout: TimeInterval = 3, _ condition: () async -> Bool) async -> Bool {
    let end = Date().addingTimeInterval(timeout)
    while Date() < end {
        if await condition() { return true }
        try? await Task.sleep(nanoseconds: 10_000_000)
    }
    return await condition()
}

extension XCTestCase {
    func waitFor(_ message: String = "condition not reached in time", timeout: TimeInterval = 3,
                 file: StaticString = #filePath, line: UInt = #line, _ condition: () async -> Bool) async {
        let ok = await eventually(timeout, condition)
        XCTAssertTrue(ok, message, file: file, line: line)
    }
}
