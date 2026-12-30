import Foundation

/// The wire to the relay, as small as it can be so the protocol logic above it can be tested without a network.
/// Production is `URLSessionRelayLink`; tests substitute a scripted one.
protocol RelaySocket: AnyObject, Sendable {
    func send(_ text: String) async throws
    /// The next text frame. Throws when the socket closes or fails, which is how the caller learns it is dead.
    func receive() async throws -> String
    func ping() async throws
    func close()
}

protocol RelayLink: Sendable {
    /// `GET /challenge`: a one-shot nonce.
    func fetchChallenge() async throws -> String
    /// The WebSocket upgrade (`GET /ws`). The relay's own docs and the hub's client both use GET.
    func openSocket() async throws -> RelaySocket
}

enum RelayLinkError: Error, Equatable {
    case badURL
    case challengeRefused(Int)
    case malformed(String)
    case refused(String)     // the relay answered the hello with an error frame
    case closed
    case timedOut

    var message: String {
        switch self {
        case .badURL: return "The relay address is not valid."
        case .challengeRefused(let s): return "The relay answered with an error (\(s))."
        case .malformed(let m): return m
        case .refused(let m): return m
        case .closed: return "The relay closed the connection."
        case .timedOut: return "The relay did not answer in time."
        }
    }
}

final class URLSessionRelayLink: RelayLink, @unchecked Sendable {
    let baseURL: URL
    private let session: URLSession

    init(baseURL: URL, session: URLSession = URLSession(configuration: .ephemeral)) {
        self.baseURL = baseURL
        self.session = session
    }

    /// `https://relay.example.com` -> `wss://relay.example.com/ws`; plain http -> ws. Same rule as the hub's `ws_url`.
    static func webSocketURL(for base: URL) -> URL? {
        guard var c = URLComponents(url: base, resolvingAgainstBaseURL: false) else { return nil }
        switch c.scheme?.lowercased() {
        case "https": c.scheme = "wss"
        case "http": c.scheme = "ws"
        default: return nil
        }
        c.path = (c.path.hasSuffix("/") ? String(c.path.dropLast()) : c.path) + "/ws"
        return c.url
    }

    func fetchChallenge() async throws -> String {
        var req = URLRequest(url: baseURL.appendingPathComponent("challenge"), timeoutInterval: 15)
        req.httpMethod = "GET"
        let (data, resp) = try await session.data(for: req)
        guard let http = resp as? HTTPURLResponse else { throw RelayLinkError.malformed("The relay's answer was not HTTP.") }
        guard http.statusCode == 200 else { throw RelayLinkError.challengeRefused(http.statusCode) }
        guard let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              let c = obj["challenge"] as? String, !c.isEmpty
        else { throw RelayLinkError.malformed("The relay's challenge was not what the app expected.") }
        return c
    }

    func openSocket() async throws -> RelaySocket {
        guard let url = Self.webSocketURL(for: baseURL) else { throw RelayLinkError.badURL }
        let task = session.webSocketTask(with: url)
        task.maximumMessageSize = 2 * 1024 * 1024      // the relay caps a message at 1 MiB
        task.resume()
        return URLSessionRelaySocket(task: task)
    }
}

final class URLSessionRelaySocket: RelaySocket, @unchecked Sendable {
    private let task: URLSessionWebSocketTask
    init(task: URLSessionWebSocketTask) { self.task = task }

    func send(_ text: String) async throws { try await task.send(.string(text)) }

    func receive() async throws -> String {
        while true {
            switch try await task.receive() {
            case .string(let s): return s
            case .data: continue          // the relay speaks text frames only
            @unknown default: continue
            }
        }
    }

    func ping() async throws {
        try await Self.ping { [task] handler in task.sendPing(pongReceiveHandler: handler) }
    }

    /// The ping, with the send separated out so a test can drive the handler itself.
    ///
    /// `URLSessionWebSocketTask.sendPing(pongReceiveHandler:)` CAN INVOKE ITS HANDLER MORE THAN ONCE.
    ///
    /// WHAT IS PROVEN, and what is not. Proven: four build-12 crash reports trap inside
    /// `CheckedContinuation.resume(throwing:)` from this closure. Each `ping()` call makes a FRESH continuation
    /// that only this one closure can see, and that trap means one thing only -- a second resume -- so the closure
    /// ran at least twice, the second time with an error. NOT proven: WHY the task does it. Eleven scenarios
    /// against a real task on macOS Foundation each delivered exactly one call (a ping outstanding when the peer
    /// sent RST or FIN, a ping after the socket was already dead, a pong followed immediately by RST or by a close
    /// frame, two and five pongs for one ping, an unsolicited pong, `task.cancel()`, `cancelWithCloseCode`,
    /// `invalidateAndCancel`). So the likely trigger is iOS-specific or needs a condition not reachable from a test
    /// server, and the guard deliberately does not depend on knowing it. The user is pinned to the relay over the
    /// internet all day, so every connection blip is a draw on this.
    ///
    /// The real task cannot be made to misbehave to order, so the double-fire is driven through this seam
    /// instead (`RelaySocketPingTests`). `ResumeOnce` makes the second call a no-op rather than a SIGTRAP, and
    /// its dropped-callback answer means a handler released without firing surfaces as a thrown `.closed`
    /// instead of wedging the keepalive loop in `RelayTransport.session` forever -- that loop has no timeout
    /// of its own and treats a throw as "reconnect", which is the right response to a dead socket.
    static func ping(sendPing: (@escaping @Sendable (Error?) -> Void) -> Void) async throws {
        try await withCheckedThrowingContinuation { (c: CheckedContinuation<Void, Error>) in
            let once = ResumeOnce(c, whenDropped: .failure(RelayLinkError.closed))
            sendPing { error in
                if let error { once.resume(throwing: error) } else { once.resume() }
            }
        }
    }

    func close() { task.cancel(with: .goingAway, reason: nil) }
}

// MARK: - Handshake

enum RelayHandshake {
    /// `GET /challenge` -> sign -> open the socket -> `hello` -> `hello-ack`. Returns a socket that is authenticated
    /// as `identity`. Mirrors `RelayClient._session` in the hub. Any failure closes the socket it opened.
    static func connect(link: RelayLink, identity: RelayIdentity, timeout: TimeInterval = 15,
                        sleep: @escaping @Sendable (TimeInterval) async throws -> Void = RelayTime.sleep) async throws -> RelaySocket {
        let challenge = try await link.fetchChallenge()
        let socket = try await link.openSocket()
        do {
            let hello: [String: Any] = ["type": "hello", "pubkey_b64": identity.routingPublicKeyB64,
                                        "signed_challenge_b64": try identity.signChallenge(challenge),
                                        "challenge": challenge]
            try await socket.send(RelayJSON.text(hello))
            let reply = try await RelayTime.race(timeout: timeout, sleep: sleep) { try await socket.receive() }
            guard let frame = RelayJSON.object(reply) else {
                throw RelayLinkError.malformed("The relay sent a handshake reply that is not JSON.")
            }
            if frame["type"] as? String == "error" {
                let reason = (frame["reason"] as? String) ?? "unknown reason"
                throw RelayLinkError.refused("The relay refused the connection: \(reason)")
            }
            guard frame["type"] as? String == "hello-ack", frame["ok"] as? Bool == true else {
                throw RelayLinkError.malformed("The relay's handshake reply was not what the app expected.")
            }
            guard frame["pubkey_b64"] as? String == identity.routingPublicKeyB64 else {
                throw RelayLinkError.malformed("The relay acknowledged a different key than this phone's.")
            }
            return socket
        } catch {
            socket.close()
            throw error
        }
    }
}

// MARK: - Small shared helpers

enum RelayJSON {
    static func text(_ obj: [String: Any]) throws -> String {
        let d = try JSONSerialization.data(withJSONObject: obj, options: [.sortedKeys, .withoutEscapingSlashes])
        return String(decoding: d, as: UTF8.self)
    }
    static func object(_ text: String) -> [String: Any]? {
        (try? JSONSerialization.jsonObject(with: Data(text.utf8))) as? [String: Any]
    }
}

enum RelayTime {
    static let sleep: @Sendable (TimeInterval) async throws -> Void = { s in
        try await Task.sleep(nanoseconds: UInt64(max(0, s) * 1_000_000_000))
    }

    /// Runs `work`, and gives up on it with `timedOut` once `sleep(timeout)` returns -- WITHOUT waiting for `work`
    /// to finish. That last clause is the whole reason this exists next to `race`.
    ///
    /// `race` is a task group, and a task group does not return until EVERY child has finished: cancelling the
    /// loser only asks it to stop. A child parked inside a `CheckedContinuation` (which is exactly what
    /// `URLSessionRelaySocket.ping` is, waiting on a handler the framework may never call) ignores that request,
    /// so `race` would sit on the dead ping forever and the timeout would be a timeout that cannot fire.
    ///
    /// Here the two contenders are loose tasks and the caller waits on a `ResumeOnce`, so the first answer wins
    /// and the loser is cancelled and abandoned. An abandoned `work` that is stuck stays stuck until its owner
    /// (the socket) is closed, which the caller does next; the late answer, if one ever comes, is dropped.
    static func firstResult<T: Sendable>(timeout: TimeInterval,
                                         sleep: @escaping @Sendable (TimeInterval) async throws -> Void,
                                         _ work: @escaping @Sendable () async throws -> T) async throws -> T {
        let tasks = ContenderTasks()
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { (c: CheckedContinuation<T, Error>) in
                let once = ResumeOnce(c, whenDropped: .failure(RelayLinkError.closed))
                let worker = Task {
                    do { if once.resume(returning: try await work()) { tasks.cancelAll() } }
                    catch { if once.resume(throwing: error) { tasks.cancelAll() } }
                }
                let timer = Task {
                    do {
                        try await sleep(timeout)
                        if once.resume(throwing: RelayLinkError.timedOut) { tasks.cancelAll() }
                    } catch { /* cancelled because the work finished first, or the caller went away */ }
                }
                tasks.set([worker, timer], onCancelResume: { once.resume(throwing: CancellationError()) })
            }
        } onCancel: {
            tasks.callerCancelled()
        }
    }

    /// Runs `work`, or throws `timedOut` if it takes longer than `timeout`.
    static func race<T: Sendable>(timeout: TimeInterval,
                                  sleep: @escaping @Sendable (TimeInterval) async throws -> Void,
                                  _ work: @escaping @Sendable () async throws -> T) async throws -> T {
        try await withThrowingTaskGroup(of: T.self) { group in
            group.addTask { try await work() }
            group.addTask {
                try await sleep(timeout)
                throw RelayLinkError.timedOut
            }
            defer { group.cancelAll() }
            guard let first = try await group.next() else { throw RelayLinkError.timedOut }
            return first
        }
    }
}

/// The two loose tasks of `RelayTime.firstResult`, cancellable from either side and safe if the caller is
/// cancelled before the tasks exist.
final class ContenderTasks: @unchecked Sendable {
    private let lock = NSLock()
    private var tasks: [Task<Void, Never>] = []
    private var resumeCancelled: (@Sendable () -> Void)?
    private var callerGone = false

    func set(_ t: [Task<Void, Never>], onCancelResume: @escaping @Sendable () -> Void) {
        lock.lock()
        tasks = t; resumeCancelled = onCancelResume
        let gone = callerGone
        lock.unlock()
        if gone { callerCancelled() }
    }
    func cancelAll() {
        lock.lock(); let t = tasks; lock.unlock()
        t.forEach { $0.cancel() }
    }
    func callerCancelled() {
        lock.lock(); callerGone = true; let r = resumeCancelled; lock.unlock()
        cancelAll()
        r?()
    }
}

// MARK: - ULID

/// 26 characters of Crockford base32: 48 bits of millisecond time then 80 random bits. The spec says a request `id`
/// is a ULID minted by the caller; the relay caps `mid` at 64 and the hub caps an id at 64.
enum ULID {
    private static let alphabet = Array("0123456789ABCDEFGHJKMNPQRSTVWXYZ")

    static func make(now: Date = Date()) -> String {
        var ms = UInt64(max(0, now.timeIntervalSince1970 * 1000))
        var out = [Character](repeating: "0", count: 26)
        for i in stride(from: 9, through: 0, by: -1) { out[i] = alphabet[Int(ms & 31)]; ms >>= 5 }
        for i in 10..<26 { out[i] = alphabet[Int.random(in: 0..<32)] }
        return String(out)
    }
}
