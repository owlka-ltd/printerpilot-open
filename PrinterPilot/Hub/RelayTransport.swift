import CryptoKit
import Foundation

/// The phone's side of docs/SPEC-TRANSPORT.md section 5: the hub's v1 HTTP API carried as sealed request and
/// response envelopes over the Owlka relay. It is the Swift twin of the hub's `relay_client.py` and speaks the same
/// framing; nothing here invents a parallel one.
///
/// THREAT MODEL, stated so it is not reviewed against one it never claimed. This defends against ACCIDENTS and an
/// honest network: a dropped socket, a sleeping Mac, an app killed mid-request, a relay that parks and replays. The
/// relay can see routing keys, sizes and timing and nothing else (every body is sealed to the hub's box key). It is
/// not a defence against a hostile phone OS.

struct RelayResponse: Equatable {
    var status: Int
    /// The JSON body exactly as the hub produced it (`null` when it had none).
    var body: Data
}

/// Why a request did not produce an answer, and — the part that took a review round to get right —
/// how much we are entitled to claim about whether it happened anyway.
///
/// WE CANNOT PROMISE "NOTHING WAS CHANGED" ONCE THE FRAME HAS LEFT THE PHONE, and the first cut of
/// this file did exactly that. The relay PARKS a frame for a hub that is not connected and replays it
/// when the Mac wakes, for up to 31 days. Abandoning a request sends a `withdraw`, which **has no
/// reply**: a hub that wakes inside the grace period, or a withdraw that is still sitting in the
/// outbox because the socket died, both end with the command running after the customer was told it
/// had been cancelled. On a 3D printer that is a pause or a cancel arriving hours late at a machine
/// in a state nobody is watching.
///
/// So every uncertain case carries `sent`: whether the sealed frame was actually handed to the relay.
/// `sent: false` is the only case entitled to say nothing happened, and it is a real case — a request
/// made with no socket, or one whose send failed. `sent: true` says "we have asked for it to be
/// dropped, and you should check", which is the truth. See `docs/SPEC-TRANSPORT.md` §7.
enum RelayFailure: Error, Equatable {
    /// The relay told us the hub is not connected and it did not come back within the grace period.
    case hubOffline(sent: Bool)
    /// No answer by the deadline. `delivered` = the hub acknowledged receiving it, so it MAY have been carried out.
    case noAnswer(delivered: Bool, sent: Bool)
    case relayUnreachable(String, sent: Bool)
    case stopped

    /// Plain English for the customer. No network jargon, and never the name of a private-network product.
    var message: String {
        /// The sentence an uncertain outcome ends on when there was still a connection to ask over.
        /// "Asked" rather than "cancelled", because the withdraw is a request to the relay with no
        /// acknowledgement, not a guarantee.
        let mayStillRun = "We've asked your Mac to drop it, but we can't confirm that, so it may still "
            + "go through when it wakes. Check before trying again."
        /// And when there was NOT. This is the case the review caught: the frame was handed over and
        /// parked, then the socket died, so the withdraw could not even be sent — it waits in the outbox
        /// for the next connection. Saying "we've asked" here would be the same false promise one step
        /// along, so this says what is actually true.
        let willAskLater = "We'll ask it to drop the request as soon as we can reach it, but it may still "
            + "go through when it wakes. Check before trying again."
        switch self {
        case .hubOffline(sent: false):
            return "Your Mac is asleep or offline, so the request wasn't sent. Nothing was changed."
        case .hubOffline(sent: true):
            return "Your Mac is asleep or offline. " + mayStillRun
        case .noAnswer(delivered: true, _):
            return "Your Mac received the request but didn't answer in time. It may still have gone through, so check before trying again."
        case .noAnswer(delivered: false, sent: false):
            return "Your Mac didn't answer in time, and the request wasn't sent. Nothing was changed."
        case .noAnswer(delivered: false, sent: true):
            return "Your Mac didn't answer in time. " + mayStillRun
        case .relayUnreachable(let why, let sent):
            // THE DOUBT IS APPENDED TO THE RELAY'S OWN REASON, NEVER INSTEAD OF IT -- and this is the
            // second time this case was got wrong. The first cut returned `why` verbatim whenever it was
            // non-empty, and `why` on a dropped socket is `lastError`, which is ALWAYS set there ("The
            // relay closed the connection."). So the sentence that admits the request may still run would
            // have been unreachable in precisely the case it was written for. The reason explains why we
            // lost touch; it says nothing about the request, which may be parked and waiting for the Mac.
            let reason = why.isEmpty ? "PrinterPilot can't be reached." : why
            guard sent else {
                return why.isEmpty ? reason + " Check your internet connection." : reason
            }
            return reason + " Your request had already been sent. " + willAskLater
        case .stopped:
            return "The connection to your Mac was closed."
        }
    }

    /// The words for a request that only READS (a GET). Nothing can "still go through" and there is nothing to check before
    /// trying again, so it says only why there was no answer: a file that would not open used to warn as if it had sent
    /// something to a printer.
    var readMessage: String {
        switch self {
        case .hubOffline: return "Your Mac is asleep or offline."
        case .noAnswer: return "Your Mac didn't answer in time."
        case .relayUnreachable(let why, _):
            return why.isEmpty ? "PrinterPilot can't be reached. Check your internet connection." : why
        case .stopped: return message
        }
    }
}

/// Request ids that were sent and have no final outcome yet. Its one job: when the app is killed (or the socket dies)
/// while a request is parked at the relay for a sleeping Mac, the next launch WITHDRAWS it, so it cannot run hours
/// later on a Mac the customer has long stopped waiting on.
protocol RelayOutbox: AnyObject, Sendable {
    func add(_ id: String)
    func remove(_ id: String)
    func all() -> [String]
}

final class MemoryRelayOutbox: RelayOutbox, @unchecked Sendable {
    private let lock = NSLock()
    private var ids: [String] = []
    func add(_ id: String) { lock.lock(); defer { lock.unlock() }; if !ids.contains(id) { ids.append(id) } }
    func remove(_ id: String) { lock.lock(); defer { lock.unlock() }; ids.removeAll { $0 == id } }
    func all() -> [String] { lock.lock(); defer { lock.unlock() }; return ids }
}

final class FileRelayOutbox: RelayOutbox, @unchecked Sendable {
    private let lock = NSLock()
    private let url: URL
    private var ids: [String]
    init(url: URL) {
        self.url = url
        self.ids = ((try? Data(contentsOf: url)).flatMap { try? JSONDecoder().decode([String].self, from: $0) }) ?? []
    }
    private func persist() {
        try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        if let d = try? JSONEncoder().encode(ids) { try? d.write(to: url, options: .atomic) }
    }
    func add(_ id: String) {
        lock.lock(); defer { lock.unlock() }
        if !ids.contains(id) { ids.append(id); if ids.count > 200 { ids.removeFirst(ids.count - 200) }; persist() }
    }
    func remove(_ id: String) {
        lock.lock(); defer { lock.unlock() }
        if ids.contains(id) { ids.removeAll { $0 == id }; persist() }
    }
    func all() -> [String] { lock.lock(); defer { lock.unlock() }; return ids }
}

actor RelayTransport {
    /// The deadline each path's most recent request was given. For tests; nothing in the product reads it.
    private(set) var limitsByPath: [String: TimeInterval] = [:]

    struct Config {
        /// A backstop, not the normal verdict. `offlineGrace` is what decides a sleeping Mac, and it has to be
        /// able to run its full length first, so this sits beyond it rather than cutting it short.
        var requestTimeout: TimeInterval = 40
        /// After the relay says the hub is not connected, how long a request waits for it to come back before failing.
        ///
        /// THIRTY SECONDS, NOT FOUR. on the four the first cut used He is right, and the trade runs the way he says. A short
        /// grace is not safer — it just reaches a verdict sooner and more often reaches the WRONG one: the Mac wakes a moment
        /// later, so the customer was told it failed while the relay still holds the request, which is the window that can
        /// run it late. Waiting lets the request simply succeed, and the reconnect retries land inside the wait instead of
        /// after the answer.
        var offlineGrace: TimeInterval = 30
        /// Lets a TEST drive the deadline path, which the floor otherwise makes unreachable.
        ///
        /// Not a production knob, and it earns its place by what it costs to leave out: with the floor
        /// always `offlineGrace + 5`, no caller can ever produce a deadline shorter than the grace, so
        /// the socket-died-while-parked case -- a real customer failure, and the one that proved the
        /// wording wrong -- could not be tested at all. A test affordance that keeps a real test
        /// possible is worth more than the purity of having none.
        var minimumTimeoutOverride: TimeInterval?

        /// No request may be given less than this, whatever its caller asked for. It is the grace plus
        /// enough room for `graceReached` to actually settle it, so the sleeping-Mac answer is the one
        /// the customer gets rather than a deadline firing first.
        var minimumTimeout: TimeInterval { minimumTimeoutOverride ?? (offlineGrace + 5) }
        var keepalive: TimeInterval = 25
        /// How long ONE ping may go unanswered before the connection is declared dead and rebuilt. Keyed on that
        /// ping's own pong and on nothing else: inbound traffic does not reset it, because a half-dead socket can
        /// keep delivering buffered frames while every pong is gone. 15 s sits inside the relay's own 50 s idle
        /// death and the hub's 25 s heartbeat, so the phone notices no later than either side does.
        var pongTimeout: TimeInterval = 15
        var helloTimeout: TimeInterval = 15
        var backoffMin: TimeInterval = 1
        var backoffMax: TimeInterval = 60
        var stableAfter: TimeInterval = 30
        /// `sub on` is idempotent and each one makes the hub push a fresh snapshot. Repeating it is how a subscription
        /// survives the HUB restarting, which the phone is never told about.
        ///
        /// **THE HUB TREATS THIS AS A HEARTBEAT. DO NOT RAISE IT ABOVE ABOUT 60 SECONDS.**
        /// `CAMERA_SUB_STALE_S` in `hub/printerpilot_hub/relay_client.py` is 185 s, which is three of these
        /// beats. A camera being watched through the relay is held open by the hub for as long as it keeps
        /// hearing `sub on`; three missed beats and it lets the camera go, because a phone that has gone
        /// away never sends `sub off` and the relay's `peer-offline` hint is explicitly droppable.
        ///
        /// So raising this to, say, 300 would make EVERY customer's camera drop mid-watch on a timer, about
        /// every three minutes, with nothing in this file to suggest why. Nothing enforces the relationship:
        /// the two numbers are in different languages and different build systems, and a cross-repo assertion
        /// that went stale would be worse than this comment. If a longer interval is ever genuinely wanted,
        /// the right fix is for `sub` to carry the phone's own interval so the hub derives its window instead
        /// of assuming it -- a wire-format change, and a deliberate one, not a constant edit.
        var resubscribeEvery: TimeInterval = 60
        /// Whether abandoning a request tells the relay to drop its parked copy. Only a test turns this off, to show
        /// what the relay does when nobody does.
        var withdrawAbandoned = true
    }

    private struct Pending {
        var frame: [String: Any]
        var continuation: CheckedContinuation<RelayResponse, Error>
        var delivered = false
        var transmissions = 0
        /// Whether a sealed copy was actually accepted by the socket. DELIBERATELY NOT `transmissions > 0`:
        /// that counter is incremented before the frame is sealed, so it counts an attempt that failed to
        /// seal or failed to send. This flag is the one the customer's wording depends on, so it means
        /// "the relay has it", nothing weaker. (`transmit` has no guard against running twice -- a repeat
        /// re-sends and the hub dedups by id -- so the counter is a record, not a lock.)
        var reachedRelay = false
        /// A sealed copy has been handed to the socket and we are still inside that `await`. Between
        /// `attempted` and `reachedRelay` the truth is UNKNOWN: the frame may yet flush and be parked.
        /// Without this a deadline landing in that window told the customer "the request wasn't sent.
        /// Nothing was changed", which is the one sentence this file exists to stop being wrong.
        var attempted = false
        /// Which attempt this is. A timer left over from an earlier request that reused the same id must not act on this one.
        var generation = 0
        var deadline: Task<Void, Never>?
        var grace: Task<Void, Never>?
    }

    private struct Subscriber {
        var topic: String
        var continuation: AsyncStream<Data>.Continuation
    }

    private let identity: RelayIdentity
    private let hub: PairedHub
    private let link: RelayLink
    private let outbox: RelayOutbox
    private var config: Config
    private let sleep: @Sendable (TimeInterval) async throws -> Void
    private let clock: @Sendable () -> Date

    private var runTask: Task<Void, Never>?
    private var socket: RelaySocket?
    private var pending: [String: Pending] = [:]
    private var subscribers: [UUID: Subscriber] = [:]
    private var hubOffline = false
    private var nextGeneration = 0
    private var stopped = false
    private(set) var lastError: String?
    private(set) var connectionCount = 0
    /// How many connections were torn down because a ping went unanswered. Diagnostic, and what a test asserts.
    private(set) var pingTimeouts = 0

    init(identity: RelayIdentity, hub: PairedHub, link: RelayLink, outbox: RelayOutbox = MemoryRelayOutbox(),
         config: Config = Config(), sleep: @escaping @Sendable (TimeInterval) async throws -> Void = RelayTime.sleep,
         clock: @escaping @Sendable () -> Date = { Date() }) {
        self.identity = identity
        self.hub = hub
        self.link = link
        self.outbox = outbox
        self.config = config
        self.sleep = sleep
        self.clock = clock
    }

    // MARK: Lifecycle

    func start() {
        guard runTask == nil, !stopped else { return }
        runTask = Task { await self.runLoop() }
    }

    func stop() {
        stopped = true
        runTask?.cancel()
        runTask = nil
        socket?.close()
        socket = nil
        for id in Array(pending.keys) { settle(id, .failure(RelayFailure.stopped), withdraw: false, keepInOutbox: true) }
        for s in subscribers.values { s.continuation.finish() }
        subscribers.removeAll()
    }

    var isConnected: Bool { socket != nil }
    func transmissions(of id: String) -> Int { pending[id]?.transmissions ?? 0 }
    var pendingIDs: [String] { Array(pending.keys) }

    /// Test hook: tell the relay to forget a parked request (used to leave nothing behind on a live relay).
    func withdrawForTesting(_ id: String) async { await sendWithdraw(id) }

    /// Test and diagnostics hook: kills the live socket as a network drop would. The supervisor reconnects.
    func dropConnection() { socket?.close() }

    func waitUntilConnected(timeout: TimeInterval) async -> Bool {
        let end = clock().addingTimeInterval(timeout)
        while clock() < end {
            if socket != nil { return true }
            try? await Task.sleep(nanoseconds: 20_000_000)
        }
        return socket != nil
    }

    // MARK: Requests

    /// One request through the hub's API. Resolves exactly once: with the hub's answer, or with a `RelayFailure`
    /// (or `CancellationError`). A socket drop in the middle does not fail it: the SAME id is sent again on reconnect,
    /// and the hub answers a repeated non-GET id with the first call's answer instead of running it twice.
    func request(method: String, path: String, query: [String: String] = [:], bodyJSON: Data? = nil,
                 timeout: TimeInterval? = nil, id: String? = nil) async throws -> RelayResponse {
        let id = id ?? ULID.make()
        // THE CALLER CANNOT UNDERCUT THE GRACE PERIOD, and a review found that every single one was.
        // `RelayHubClient` passes its own timeout on every call -- 15 s, 20 s, 30 s -- so the 40 s default was
        // never used and the 30 s grace could never finish. The user's number was in the code and doing
        // nothing: a sleeping Mac failed at 15 s with the vaguer "didn't answer in time" instead of waiting and
        // usually succeeding.
        //
        // Clamped HERE rather than at each call site, because fixing six call sites leaves the seventh
        // to reintroduce it. A caller's timeout says how long THEY are willing to wait; it does not get
        // to overrule how long a sleeping Mac is given to wake up.
        let limit = max(timeout ?? config.requestTimeout, config.minimumTimeout)
        // What the deadline below is actually given, per path, so a test can read the number that governs the request
        // rather than the number somebody meant. Last value per path; bounded by the number of routes.
        limitsByPath[path] = limit
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { (cont: CheckedContinuation<RelayResponse, Error>) in
                if Task.isCancelled { cont.resume(throwing: CancellationError()); return }
                if stopped { cont.resume(throwing: RelayFailure.stopped); return }
                var body: Any = NSNull()
                if let bodyJSON, !bodyJSON.isEmpty,
                   let parsed = try? JSONSerialization.jsonObject(with: bodyJSON, options: [.fragmentsAllowed]) { body = parsed }
                // NO `exp` ON THE WIRE. An earlier cut stamped one, meaning to let a hub refuse a request that
                // had outlived the customer's patience. It was removed in review as half-built surface: no hub
                // reads it, so it was inert; it is a wall-clock deadline set by the phone, so the moment a hub
                // DID read it, phone-to-Mac clock skew would start rejecting valid requests or the tolerance
                // would be wide enough not to matter; and §5 of the spec, which pins the envelope, never
                // listed it. Expiry belongs on the hub side with a stated skew rule, added with the half that
                // reads it. Nothing the customer is told leans on it (see `RelayFailure`).
                let queryValue: Any = query.isEmpty ? NSNull() : query
                let frame: [String: Any] = ["k": "req", "id": id, "method": method, "path": path,
                                            "query": queryValue, "body": body]
                var p = Pending(frame: frame, continuation: cont)
                nextGeneration += 1
                let generation = nextGeneration
                p.generation = generation
                p.deadline = Task { [sleep] in
                    // REDUNDANT, DELIBERATELY, and measured rather than assumed. A cancelled sleep throws
                    // and this returns, so a cancelled timer never calls `deadlineReached`. But removing it
                    // changes nothing either: cancellation only ever happens inside `settle`, which has
                    // already REMOVED the entry from `pending`, so `deadlineReached`'s own
                    // `guard let p = pending[id]` stops it anyway. Mutating this line kills no test, and no
                    // test can honestly be written for it -- the generation check and this one cover the
                    // same ground from two directions. Kept because it is one word and says the intent.
                    do { try await sleep(limit) } catch { return }
                    await self.deadlineReached(id, generation)
                }
                pending[id] = p
                outbox.add(id)
                if socket != nil { Task { await self.transmit(id) } }
            }
        } onCancel: {
            Task { await self.abandon(id, CancellationError()) }
        }
    }

    private func abandon(_ id: String, _ error: Error) { settle(id, .failure(error), withdraw: true) }

    private func deadlineReached(_ id: String, _ generation: Int) {
        guard let p = pending[id], p.generation == generation else { return }
        if socket == nil {
            settle(id, .failure(RelayFailure.relayUnreachable(lastError ?? "", sent: p.reachedRelay || p.attempted)), withdraw: true)
        } else {
            settle(id, .failure(RelayFailure.noAnswer(delivered: p.delivered, sent: p.reachedRelay || p.attempted)), withdraw: true)
        }
    }

    /// The single place a request ends. Cancels its timers, tells the relay to forget a parked copy when asked, and
    /// resumes the caller exactly once (removal from `pending` is what guarantees "once").
    private func settle(_ id: String, _ result: Result<RelayResponse, Error>, withdraw: Bool, keepInOutbox: Bool = false) {
        guard let p = pending.removeValue(forKey: id) else { return }
        p.deadline?.cancel()
        p.grace?.cancel()
        switch result {
        case .success(let r): p.continuation.resume(returning: r)
        case .failure(let e): p.continuation.resume(throwing: e)
        }
        if withdraw && config.withdrawAbandoned {
            Task { await self.sendWithdraw(id) }       // leaves the outbox once the relay has been told
        } else if !keepInOutbox {
            outbox.remove(id)
        }
    }

    private func transmit(_ id: String) async {
        guard var p = pending[id], let sock = socket else { return }
        p.transmissions += 1
        pending[id] = p
        guard let plain = try? JSONSerialization.data(withJSONObject: p.frame),
              let sealed = try? RelayCrypto.sealB64(plain, own: identity.box, peerBoxPublicB64: hub.hubBox) else {
            // Nothing left the phone, so this is one of the cases genuinely entitled to say so.
            settle(id, .failure(RelayFailure.relayUnreachable("This phone could not seal the request. Pair it with your Mac again.",
                                                             sent: false)),
                   withdraw: false)
            return
        }
        let env: [String: Any] = ["type": "envelope", "to": hub.hubRouting, "nonce_b64": sealed.nonce,
                                  "ciphertext_b64": sealed.ciphertext, "mid": id]
        if hubOffline { startGrace(id) }
        pending[id]?.attempted = true        // from here the answer to "was it sent" is not yet no
        // Recorded only on a SUCCESSFUL send: from here on the relay has the frame and may park and replay
        // it, so the customer must not be told nothing happened. `pending[id]?` because the request may have
        // been settled while this was awaiting, and a settled request has nothing left to record against.
        if await send(env, on: sock) { pending[id]?.reachedRelay = true }
    }

    /// `{"type":"withdraw"}` asks the relay to drop a frame it parked for an absent hub (relay `route_withdraw`). It is
    /// the sender-side half of "a request the customer has stopped waiting for must not run later". It has no reply,
    /// so it is best effort; a copy the hub already received is simply not parked any more and is unaffected.
    private func sendWithdraw(_ id: String) async {
        guard let sock = socket else { return }       // stays in the outbox; the next connection withdraws it
        if await send(["type": "withdraw", "to": hub.hubRouting, "mid": id], on: sock) { outbox.remove(id) }
    }

    @discardableResult
    private func send(_ obj: [String: Any], on sock: RelaySocket) async -> Bool {
        do {
            try await sock.send(try RelayJSON.text(obj))
            return true
        } catch {
            sock.close()          // the read loop sees it die and the supervisor reconnects
            return false
        }
    }

    private func startGrace(_ id: String) {
        guard var p = pending[id], p.grace == nil, !p.delivered else { return }
        let generation = p.generation
        p.grace = Task { [sleep, grace = config.offlineGrace] in
            do { try await sleep(grace) } catch { return }
            await self.graceReached(id, generation)
        }
        pending[id] = p
    }

    /// `!p.delivered` and `hubOffline` are a SECOND layer. `hubIsAlive()` cancels the grace task the
    /// moment the hub answers, so on the normal path this function does not run at all and mutating
    /// these conditions kills no test.
    ///
    /// NOT "unkillable", which an earlier version of this comment claimed. There is a real race -- the
    /// grace sleep has already woken and queued its actor hop when `hubIsAlive()` runs -- and in it
    /// these checks do the work, exactly as the generation check does for the deadline. A test using
    /// the gated-sleep technique from `testATimerThatFinishedBeforeItWasCancelled...` could reach it.
    /// It is not written yet, and the consequence if these were removed is a delivered request reported
    /// as failed with hedged wording, not a lost one.
    private func graceReached(_ id: String, _ generation: Int) {
        guard let p = pending[id], p.generation == generation, !p.delivered, hubOffline else { return }
        settle(id, .failure(RelayFailure.hubOffline(sent: p.reachedRelay || p.attempted)), withdraw: true)
    }

    private func hubIsAlive() {
        hubOffline = false
        for id in Array(pending.keys) {
            pending[id]?.grace?.cancel()
            pending[id]?.grace = nil
        }
    }

    // MARK: Subscriptions (the `sub` / `ev` frames)

    /// Pushed status for `topic` ("printers"): each element is one `ev` body as JSON.
    func subscribe(topic: String) -> AsyncStream<Data> {
        AsyncStream { continuation in
            let key = UUID()
            subscribers[key] = Subscriber(topic: topic, continuation: continuation)
            continuation.onTermination = { _ in Task { await self.unsubscribe(key) } }
            if socket != nil { Task { await self.sendSub(topic, on: true) } }
        }
    }

    private func unsubscribe(_ key: UUID) {
        guard let s = subscribers.removeValue(forKey: key) else { return }
        if !subscribers.values.contains(where: { $0.topic == s.topic }) { Task { await self.sendSub(s.topic, on: false) } }
    }

    private func sendSub(_ topic: String, on: Bool) async {
        await sendSealed(["k": "sub", "topic": topic, "on": on])
    }

    private func sendSealed(_ frame: [String: Any]) async {
        guard let sock = socket, let plain = try? JSONSerialization.data(withJSONObject: frame),
              let sealed = try? RelayCrypto.sealB64(plain, own: identity.box, peerBoxPublicB64: hub.hubBox) else { return }
        await send(["type": "envelope", "to": hub.hubRouting, "nonce_b64": sealed.nonce,
                    "ciphertext_b64": sealed.ciphertext], on: sock)
    }

    // MARK: Supervision

    private func runLoop() async {
        var delay = config.backoffMin
        while !Task.isCancelled {
            let started = clock()
            do {
                try await session()
                lastError = "The relay closed the connection."
            } catch is CancellationError {
                return
            } catch let e as RelayLinkError {
                lastError = e.message
            } catch {
                lastError = "The PrinterPilot relay can't be reached. Check your internet connection."
            }
            socket = nil
            if Task.isCancelled { return }
            if clock().timeIntervalSince(started) >= config.stableAfter { delay = config.backoffMin }
            try? await sleep(delay * Double.random(in: 0.8...1.2))
            delay = min(delay * 2, config.backoffMax)
        }
    }

    private func session() async throws {
        let sock = try await RelayHandshake.connect(link: link, identity: identity, timeout: config.helloTimeout, sleep: sleep)
        socket = sock
        lastError = nil
        connectionCount += 1
        defer { sock.close(); if socket === sock { socket = nil } }
        await onConnected(sock)
        let keepalive = Task { [sleep, config] in
            var sinceSub = 0.0
            while !Task.isCancelled {
                do {
                    try await sleep(config.keepalive)
                    do {
                        try await RelayTime.firstResult(timeout: config.pongTimeout, sleep: sleep) { try await sock.ping() }
                    } catch RelayLinkError.timedOut {
                        await self.notePingTimeout()
                        throw RelayLinkError.timedOut
                    }
                    sinceSub += config.keepalive
                    if sinceSub >= config.resubscribeEvery { sinceSub = 0; await self.resubscribeAll() }
                } catch { sock.close(); return }
            }
        }
        defer { keepalive.cancel() }
        while true {
            let text = try await sock.receive()
            await handle(text, on: sock)
        }
    }

    private func notePingTimeout() { pingTimeouts += 1 }

    private func resubscribeAll() async {
        for topic in Set(subscribers.values.map(\.topic)) { await sendSub(topic, on: true) }
    }

    private func onConnected(_ sock: RelaySocket) async {
        hubOffline = false          // a new connection knows nothing yet; the relay says so again if it matters
        // 1. Anything an earlier life of the app (or socket) left unresolved and is not being waited on now.
        for id in outbox.all() where pending[id] == nil { await sendWithdraw(id) }
        // 2. Subscriptions.
        await resubscribeAll()
        // 3. Every request still waiting goes again under its own id.
        for id in pending.keys.sorted() { await transmit(id) }
    }

    // MARK: Incoming

    private func handle(_ text: String, on sock: RelaySocket) async {
        guard let frame = RelayJSON.object(text), let type = frame["type"] as? String else { return }
        switch type {
        case "envelope": await handleEnvelope(frame)
        case "relay-ack":
            if frame["hop"] as? String == "peer", let mid = frame["mid"] as? String {
                pending[mid]?.delivered = true
                hubIsAlive()
            }
        case "peer-offline":
            hubOffline = true
            for id in Array(pending.keys) { startGrace(id) }
        case "error":
            lastError = (frame["reason"] as? String) ?? "The relay reported an error."
        default: break     // withdraw echoes, unknown future controls: ignored, as the relay's own notes require
        }
    }

    private func handleEnvelope(_ env: [String: Any]) async {
        guard env["from"] as? String == hub.hubRouting, env["unsealed"] as? Bool != true,
              let n = env["nonce_b64"] as? String, let c = env["ciphertext_b64"] as? String,
              let plain = try? RelayCrypto.openB64(nonce: n, ciphertext: c, own: identity.box, peerBoxPublicB64: hub.hubBox),
              let frame = (try? JSONSerialization.jsonObject(with: plain)) as? [String: Any]
        else { return }
        hubIsAlive()
        // The peer hop of the relay's two-hop ack. Sent for EVERY message the relay carries, including a response
        // to a request we already gave up on: without it the relay would keep re-offering that frame.
        if let mid = env["mid"] as? String, !mid.isEmpty, let sock = socket {
            await send(["type": "relay-ack", "to": hub.hubRouting, "mid": mid, "hop": "peer"], on: sock)
        }
        switch frame["k"] as? String {
        case "res":
            guard let id = frame["id"] as? String, let status = frame["status"] as? Int else { return }
            let bodyObj = frame["body"] ?? NSNull()
            let body = (try? JSONSerialization.data(withJSONObject: bodyObj, options: [.fragmentsAllowed])) ?? Data("null".utf8)
            settle(id, .success(RelayResponse(status: status, body: body)), withdraw: false)
        case "ev":
            guard let topic = frame["topic"] as? String,
                  let body = try? JSONSerialization.data(withJSONObject: frame["body"] ?? NSNull(), options: [.fragmentsAllowed])
            else { return }
            for s in subscribers.values where s.topic == topic { s.continuation.yield(body) }
        default: break
        }
    }
}
