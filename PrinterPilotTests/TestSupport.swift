import Foundation
import Network
import ObjectiveC
import XCTest
@testable import PrinterPilot

/// URLProtocol that answers every request from a closure, so HTTPHubClient can be tested
/// end to end (headers, body, status handling) without a network.
final class StubURLProtocol: URLProtocol {
    struct Reply {
        var status: Int
        var body: Data
        init(_ status: Int, _ json: String = "{}") { self.status = status; self.body = Data(json.utf8) }
    }
    /// Requests arrive on the loader's own threads, several at once, while the test reads and clears the list: every touch of
    /// either is under this lock.
    private static let lock = NSLock()
    nonisolated(unsafe) private static var lockedHandler: ((URLRequest, Data?) -> Reply)?
    nonisolated(unsafe) private static var lockedSeen: [(request: URLRequest, body: Data?)] = []

    static var handler: ((URLRequest, Data?) -> Reply)? {
        get { lock.withLock { lockedHandler } }
        set { lock.withLock { lockedHandler = newValue } }
    }
    static var seen: [(request: URLRequest, body: Data?)] {
        get { lock.withLock { lockedSeen } }
        set { lock.withLock { lockedSeen = newValue } }
    }

    static func reset() { lock.withLock { lockedHandler = nil; lockedSeen = [] } }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        let body = Self.readBody(request)
        let answer = Self.lock.withLock {           // recorded and looked up in one step; answered outside the lock
            Self.lockedSeen.append((request, body))
            return Self.lockedHandler
        }
        let reply = answer?(request, body) ?? Reply(500)
        if reply.status == 0 {                 // nothing is listening there
            client?.urlProtocol(self, didFailWithError: URLError(.cannotConnectToHost))
            return
        }
        let resp = HTTPURLResponse(url: request.url!, statusCode: reply.status, httpVersion: "HTTP/1.1",
                                   headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: resp, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: reply.body)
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

    static func session() -> URLSession {
        let c = URLSessionConfiguration.ephemeral
        c.protocolClasses = [StubURLProtocol.self]
        return URLSession(configuration: c)
    }

    static func json(_ data: Data?) -> [String: Any] {
        guard let data, let o = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return [:] }
        return o
    }
}

/// Contract-shaped JSON samples (HUB-API-CONTRACT.md v1).
enum Fixtures {
    static let printerJSON = """
    {
      "id": "sv08-max", "name": "SV08 Max", "colour": "#3DC8D2",
      "family": "moonraker", "brand": "Sovol", "model": "SV08 Max", "shape": "corexy_enclosed",
      "tier": "full", "online": true, "state": "printing",
      "job": {
        "file": "owl.gcode", "started_at": "2025-09-19T08:00:00Z", "progress": 0.63,
        "layer": 412, "total_layers": 655, "eta_at": "2025-09-19T13:30:00.500Z", "eta_confidence": 0.8,
        "thumbnail_url": "/v1/jobs/1/thumb.jpg", "plastic_g": 212.5, "tools_used": [0]
      },
      "temps": {
        "nozzles": [{"id": 0, "current": 249.6, "target": 250}],
        "bed": {"current": 99.8, "target": 100},
        "chamber": null
      },
      "materials": [
        {"slot": 0, "tool": 0, "colour_hex": "#E8E8EC", "type": "PETG", "name": "White", "remaining_pct": null, "active": true}
      ],
      "cameras": [{"id": "sv08-cam", "name": "SV08", "live_url": "/v1/cameras/sv08-cam/live", "snapshot_url": "/v1/cameras/sv08-cam/snapshot"}],
      "alerts": [{"id": "a1", "at": "2025-09-19T09:00:00Z", "level": "warn", "text": "Careful"}],
      "capabilities": ["status", "camera", "pause", "resume", "stop"]
    }
    """

    static let idlePrinterJSON = """
    {"id":"a1","name":"A1","family":"bambu","brand":"Bambu Lab","model":"A1","shape":"bedslinger",
     "tier":"watch","online":false,"state":"offline","job":null,
     "temps":{"nozzles":[],"bed":{"current":0,"target":0},"chamber":null},
     "materials":[],"cameras":[],"alerts":[],"capabilities":["status"]}
    """

    static let cardJSON = """
    {"confirm_token": "tok-123", "card": {"title": "Change a heater", "what_happens": "Heats the nozzle.", "why_risky": "Mid-print."}}
    """

    static func printer(state: PrinterState = .printing, caps: [String] = ["pause", "resume", "stop", "temps", "gcode_console"]) -> Printer {
        Printer(id: "p1", name: "P1", family: .moonraker, brand: "Sovol", model: "SV08", shape: .corexy_enclosed,
                tier: .full, online: true, state: state, capabilities: caps)
    }
}


// MARK: - No test reaches the live hub, the relay or a LAN address

/// THE TRIPWIRE. No unit test may reach the user's LIVE hub (port 8095 on this Mac), a relay (`relay.*`) or an address on a LAN
/// (192.168/16, 10/8, 172.16/12, 169.254/16, `*.local`). `AppTransportSecurityTests` made a real GET to 127.0.0.1:8095 (the live hub
/// answered 401 and logged it) and its other requests waited out real network timeouts until the runner SIGTERMed the test process. This is
/// what desktop #310 did for the desktop.
///
/// HOW IT CANNOT BE FORGOTTEN. It is installed once, at test-bundle load, as the bundle's NSPrincipalClass (`PPLiveNetworkGuard`;
/// build setting `INFOPLIST_KEY_NSPrincipalClass` on the PrinterPilotTests target). It then (a) registers `LiveNetworkTripwire` for
/// `URLSession.shared`, and (b) makes every `URLSessionConfiguration.default` and `.ephemeral` carry the tripwire, so a new test
/// that builds its own session is covered with no step to remember. A request to a forbidden address is failed AT ONCE with
/// "cannot connect" (it never leaves the process) and the test that made it is FAILED with the address named.
///
/// WHAT IT DOES NOT COVER, honestly: a session whose test sets `protocolClasses` itself (the stubs do, which is the point),
/// WebSocket tasks and raw `NWConnection`s do not go through URLProtocol. Those must be hermetic by their own construction.
/// Threat model: accidents (a new test with a plausible-looking address), not a test written to evade it.
///
/// OPT-IN: a run driven by `hub/scripts/relay_e2e_swift.py` or `z_offset_rig_server.py` passes its control address in the
/// environment and is MEANT to reach a real relay / a local rig; the guard stands down for that whole run.
/// To prove the guard works, see `LiveNetworkGuardTests`.
@objc(PPLiveNetworkGuard)
final class LiveNetworkGuard: NSObject, XCTestObservation {
    nonisolated(unsafe) static var violations: [String] = []
    private static let lock = NSLock()

    /// True for the two scripted runs that deliberately use a real relay or rig.
    static var optedIn: Bool {
        let e = ProcessInfo.processInfo.environment
        return e["PP_RELAY_E2E_CONTROL"] != nil || e["PP_Z_OFFSET_RIG"] != nil || e["PP_LIVE_CAD_HUB"] != nil
    }

    static func isForbidden(_ url: URL?) -> Bool {
        guard let url, let host = url.host?.lowercased() else { return false }
        // Names the standards reserve (RFC 2606) never resolve, so `hub.test:8095` cannot reach anything.
        if host.hasSuffix(".test") || host.hasSuffix(".invalid") || host.hasSuffix(".example") { return false }
        if url.port == 8095 { return true }                                  // the hub's port: the user's live hub is on it
        if host.hasPrefix("relay.") { return true }                           // a relay
        if host.hasSuffix(".local") || host.hasSuffix(".local.") { return true }
        let o = host.split(separator: ".").compactMap { Int($0) }
        if o.count == 4 {
            if o[0] == 10 || (o[0] == 192 && o[1] == 168) || (o[0] == 169 && o[1] == 254) || (o[0] == 172 && (16...31).contains(o[1])) { return true }
            // 100.64.0.0/10: Tailscale, which is how the hub and the Mac mini are reached.
            if o[0] == 100 && (64...127).contains(o[1]) { return true }
        }
        // IPv6 (`URL.host` gives it without brackets): loopback ::1, link-local fe80::/10, unique-local fc00::/7.
        if host.contains(":") {
            let h = host.hasPrefix("[") ? String(host.dropFirst().dropLast()) : host
            if h == "::1" { return true }
            if let first = h.split(separator: ":", omittingEmptySubsequences: false).first, let v = Int(first, radix: 16) {
                if (0xfe80...0xfebf).contains(v) || (0xfc00...0xfdff).contains(v) { return true }
            }
        }
        return false
    }

    /// A test running right now, and whether it is PROVOKING a refusal on purpose (`LiveNetworkGuardTests`).
    nonisolated(unsafe) static var testRunning = false
    nonisolated(unsafe) static var provoking = false

    /// Called from the tripwire the moment a forbidden request is made. The test is failed THEN, while it is still running:
    /// XCTest refuses an issue recorded after a test has finished (it aborts the runner), so this cannot wait for the end.
    static func record(_ url: URL?) {
        lock.lock(); violations.append(url?.absoluteString ?? "?"); let fail = testRunning && !provoking; lock.unlock()
        if fail {
            XCTFail("this test tried to reach the live hub, the relay or a LAN address: \(url?.absoluteString ?? "?"). "
                    + "Use StubURLProtocol.session() (or LocalProxyStub for an ATS question) so nothing leaves the process.")
        }
    }

    private static var installed = false

    override init() {
        super.init()
        guard !Self.installed else { return }
        Self.installed = true
        XCTestObservationCenter.shared.addTestObserver(self)
        URLProtocol.registerClass(LiveNetworkTripwire.self)
        for sel in [#selector(getter: URLSessionConfiguration.default), #selector(getter: URLSessionConfiguration.ephemeral)] {
            guard let m = class_getClassMethod(URLSessionConfiguration.self, sel) else { continue }
            typealias Orig = @convention(c) (AnyObject, Selector) -> URLSessionConfiguration
            let orig = unsafeBitCast(method_getImplementation(m), to: Orig.self)
            let block: @convention(block) (AnyObject) -> URLSessionConfiguration = { me in
                let c = orig(me, sel)
                c.protocolClasses = [LiveNetworkTripwire.self] + (c.protocolClasses ?? [])
                return c
            }
            method_setImplementation(m, imp_implementationWithBlock(block))
        }
    }

    func testCaseWillStart(_ testCase: XCTestCase) {
        Self.lock.lock(); Self.violations = []; Self.testRunning = true; Self.lock.unlock()
    }

    func testCaseDidFinish(_ testCase: XCTestCase) {
        Self.lock.lock(); Self.testRunning = false; Self.provoking = false; Self.lock.unlock()
    }
}

final class LiveNetworkTripwire: URLProtocol {
    override class func canInit(with request: URLRequest) -> Bool {
        !LiveNetworkGuard.optedIn && LiveNetworkGuard.isForbidden(request.url)
    }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        LiveNetworkGuard.record(request.url)
        client?.urlProtocol(self, didFailWithError: URLError(.cannotConnectToHost))
    }
    override func stopLoading() {}
}

// MARK: - Asking ATS a question without a network

/// A throwaway HTTP proxy the TEST owns, on an ephemeral loopback port. ATS is decided on the URL the app asked for, before any
/// connection; if it allows the load the request is then sent to the configured proxy, which is this listener. So "allowed" is
/// proved by a request arriving HERE (nothing left the process, the live hub on 8095 was never touched), and "refused" by
/// -1022 with nothing arriving here. This replaces probing made-up hosts and waiting out real network timeouts.
final class LocalProxyStub: @unchecked Sendable {
    private let listener: NWListener
    private let queue = DispatchQueue(label: "pp.localproxystub")
    private let lock = NSLock()
    private var lines: [String] = []
    private(set) var port: UInt16 = 0

    /// The request lines this proxy received (`GET http://10.1.2.3:8095/v1/health HTTP/1.1`).
    var requestLines: [String] { lock.lock(); defer { lock.unlock() }; return lines }

    init() throws { listener = try NWListener(using: .tcp, on: .any) }

    func start() async throws {
        listener.newConnectionHandler = { [weak self] c in self?.serve(c) }
        try await withCheckedThrowingContinuation { (k: CheckedContinuation<Void, Error>) in
            nonisolated(unsafe) var done = false
            listener.stateUpdateHandler = { [weak self] st in
                guard !done else { return }
                switch st {
                case .ready: done = true; self?.port = self?.listener.port?.rawValue ?? 0; k.resume()
                case .failed(let e): done = true; k.resume(throwing: e)
                default: break
                }
            }
            listener.start(queue: queue)
        }
    }

    func stop() { listener.cancel() }

    private func serve(_ c: NWConnection) {
        c.start(queue: queue)
        c.receive(minimumIncompleteLength: 1, maximumLength: 16384) { [weak self] data, _, _, _ in
            if let data, let text = String(data: data, encoding: .utf8), let first = text.split(separator: "\r\n").first {
                self?.lock.lock(); self?.lines.append(String(first)); self?.lock.unlock()
            }
            let reply = "HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok"
            c.send(content: Data(reply.utf8), contentContext: .finalMessage, isComplete: true, completion: .contentProcessed { _ in c.cancel() })
        }
    }

    /// A session whose every HTTP request goes to this proxy. `protocolClasses = []` stands the tripwire down on purpose: the
    /// destination is a loopback listener this test owns, whatever URL is asked for.
    func session(timeout: TimeInterval = 5) -> URLSession {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.protocolClasses = []
        cfg.timeoutIntervalForRequest = timeout
        cfg.requestCachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        cfg.connectionProxyDictionary = ["HTTPEnable": 1, "HTTPProxy": "127.0.0.1", "HTTPPort": Int(port)]
        return URLSession(configuration: cfg)
    }

    /// Did ATS - and nothing else - stop this load? (-1022). Anything else, including a 200 from this proxy, means it was allowed.
    func atsRefuses(_ urlString: String) async throws -> Bool {
        let url = try XCTUnwrap(URL(string: urlString))
        do {
            _ = try await session().data(from: url)
            return false
        } catch {
            return (error as NSError).code == NSURLErrorAppTransportSecurityRequiresSecureConnection
        }
    }
}
