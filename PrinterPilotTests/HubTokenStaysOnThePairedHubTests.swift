import XCTest
@testable import PrinterPilot

/// The hub bearer token must only ever travel to the hub the phone paired with.
///
/// WHAT THIS PINS. `HTTPHubClient.imageData` and `.liveFrames` take a URL STRING out of the hub's own
/// JSON — a printer's `imageUrl`, a camera's `snapshot_url`/`live_url`, a recording's `thumb_url` — and
/// attach `Authorization: Bearer <hub token>` to it. `resolve` used to return an absolute `http(s)://`
/// string unchanged, so any absolute address in that JSON sent the hub credential to that host.
///
/// THIS IS AN ACCIDENT, NOT AN ATTACK, which is why it is tested at this bar. No malice is needed: a
/// camera configured with an absolute URL, a reverse proxy in front of a printer, or a printer that
/// answers with its own address is enough. The hub itself only ever emits relative paths
/// (`hub/printerpilot_hub/drivers/base.py:398-399`) and proxies every camera, so the fix costs nothing
/// that works today.
///
/// Reverting `HTTPHubClient.resolve` to `if urlString.hasPrefix("http://") ... { return URL(string:
/// urlString) }` turns every test in this file red.
final class HubTokenStaysOnThePairedHubTests: XCTestCase {
    private static let hub = URL(string: "http://hub.test:8095")!

    override func setUp() { super.setUp(); StubURLProtocol.reset() }
    override func tearDown() { StubURLProtocol.reset(); super.tearDown() }

    private func client(_ base: URL = HubTokenStaysOnThePairedHubTests.hub) -> HTTPHubClient {
        HTTPHubClient(baseURL: base, token: "secret-hub-token", session: StubURLProtocol.session())
    }

    /// Every address the hub could put in its JSON that names somewhere OTHER than the paired hub.
    private static let foreign = [
        "http://evil.example.com/v1/cameras/c1/snapshot",      // the plain case
        "https://evil.example.com/v1/cameras/c1/snapshot",      // https is no better: still not our host
        "http://evil.example.com:8095/steal",                   // right port, wrong host
        "http://hub.test.evil.example.com/steal",               // our host as a PREFIX of theirs
        "http://hub.test:9999/steal",                           // our host, a different port
        "https://hub.test:8095/steal",                          // our host and port, scheme flipped
        "//evil.example.com/steal",                             // RFC 3986 network-path reference
        "http://user:pw@evil.example.com/steal",                // credentials in the authority
    ]

    // MARK: The property, at the only level that matters: what goes out on the wire

    func testASnapshotAddressNamingAForeignHostNeverCarriesTheBearerTokenThere() async throws {
        for address in Self.foreign {
            StubURLProtocol.reset()
            StubURLProtocol.handler = { _, _ in .init(200, "") }
            _ = try? await client().imageData(urlString: address)

            XCTAssertFalse(StubURLProtocol.seen.isEmpty, "\(address): nothing was sent, so this proves nothing")
            for (request, _) in StubURLProtocol.seen {
                let host = request.url?.host ?? "<none>"
                let carriesToken = request.value(forHTTPHeaderField: "Authorization") != nil
                XCTAssertEqual(host, "hub.test",
                               "\(address): a request went to \(host), which is not the paired hub")
                if carriesToken {
                    XCTAssertEqual(host, "hub.test",
                                   "\(address): the BEARER TOKEN was sent to \(host)")
                    XCTAssertEqual(request.url?.port, 8095, "\(address): token sent to the wrong port")
                    XCTAssertEqual(request.url?.scheme, "http", "\(address): token sent over a different scheme")
                }
            }
        }
    }

    func testALiveCameraAddressNamingAForeignHostNeverCarriesTheBearerTokenThere() async throws {
        for address in Self.foreign {
            StubURLProtocol.reset()
            StubURLProtocol.handler = { _, _ in .init(200, "") }
            var it = client().liveFrames(urlString: address).makeAsyncIterator()
            _ = try? await it.next()

            for (request, _) in StubURLProtocol.seen {
                let host = request.url?.host ?? "<none>"
                XCTAssertEqual(host, "hub.test", "\(address): a live request went to \(host)")
                if request.value(forHTTPHeaderField: "Authorization") != nil {
                    XCTAssertEqual(host, "hub.test", "\(address): the BEARER TOKEN was sent to \(host)")
                }
            }
        }
    }

    /// The whole point, said once without a loop: the token leaving the paired hub is the defect.
    func testTheTokenNeverReachesAHostThePhoneDidNotPairWith() async throws {
        StubURLProtocol.handler = { _, _ in .init(200, "") }
        _ = try? await client().imageData(urlString: "http://evil.example.com/v1/cameras/c1/snapshot")
        let leaked = StubURLProtocol.seen.filter {
            $0.request.value(forHTTPHeaderField: "Authorization") != nil && $0.request.url?.host != "hub.test"
        }
        XCTAssertTrue(leaked.isEmpty,
                      "the hub token was sent to \(leaked.compactMap { $0.request.url?.host })")
    }

    // MARK: What must keep working

    func testAnAbsoluteAddressNamingThePairedHubIsUsedExactlyAsItWas() {
        let c = client()
        XCTAssertEqual(c.resolve("http://hub.test:8095/v1/cameras/c1/snapshot")?.absoluteString,
                       "http://hub.test:8095/v1/cameras/c1/snapshot")
        // Same origin written differently: case in the host, and the default port spelled out.
        XCTAssertEqual(c.resolve("http://HUB.TEST:8095/v1/x")?.host, "HUB.TEST")
        let implicitPort = HTTPHubClient(baseURL: URL(string: "http://hub.test")!, token: "t",
                                         session: StubURLProtocol.session())
        XCTAssertEqual(implicitPort.resolve("http://hub.test:80/v1/x")?.absoluteString, "http://hub.test:80/v1/x",
                       "http://h and http://h:80 are one origin, so this must not be rewritten")
    }

    func testARelativePathStillLandsOnTheHubWithItsQueryIntact() {
        let c = client()
        XCTAssertEqual(c.resolve("/v1/cameras/c1/snapshot")?.absoluteString,
                       "http://hub.test:8095/v1/cameras/c1/snapshot")
        XCTAssertEqual(c.resolve("/v1/recordings/j1/frame?at=12%3A00")?.absoluteString,
                       "http://hub.test:8095/v1/recordings/j1/frame?at=12%3A00",
                       "the query must survive, already-encoded, or a scrubbed frame fetches the wrong one")
    }

    func testAForeignAddressIsReducedToItsPathOnThePairedHubJustAsTheRelayDoes() {
        let c = client()
        // `RelayHubClient.pathAndQuery` drops the authority because "over the relay there is exactly one
        // hub and it is the one paired". The HTTP client now agrees, so one hub answer behaves the same
        // on both transports instead of one of them trusting it.
        XCTAssertEqual(c.resolve("http://evil.example.com/v1/cameras/c1/snapshot")?.absoluteString,
                       "http://hub.test:8095/v1/cameras/c1/snapshot")
        XCTAssertEqual(c.resolve("http://evil.example.com/v1/x?a=b")?.absoluteString,
                       "http://hub.test:8095/v1/x?a=b")
        // A fragment never reaches a server, so it is dropped rather than carried forward.
        XCTAssertNil(c.resolve("http://evil.example.com/v1/x#frag")?.fragment)
    }

    /// The two transports must agree, because the same hub JSON reaches both.
    func testTheHTTPAndRelayClientsReduceTheSameForeignAddressToTheSamePath() {
        for address in Self.foreign {
            guard let viaHTTP = client().resolve(address) else { continue }
            guard let (path, _) = RelayHubClient.pathAndQuery(address) else { continue }
            XCTAssertEqual(viaHTTP.path, path, "\(address): the two transports disagree on the path")
        }
    }

    // MARK: sameOrigin, the predicate the whole fix rests on

    func testSameOriginComparesSchemeHostAndPortAndNothingElse() {
        func same(_ a: String, _ b: String) -> Bool {
            HTTPHubClient.sameOrigin(URL(string: a)!, URL(string: b)!)
        }
        XCTAssertTrue(same("http://h:8095/a", "http://h:8095/b"), "the path is not part of an origin")
        XCTAssertTrue(same("http://H:8095/a", "http://h:8095/a"), "a host is case-insensitive")
        XCTAssertTrue(same("http://h/a", "http://h:80/a"), "80 is http's default")
        XCTAssertTrue(same("https://h/a", "https://h:443/a"), "443 is https's default")
        XCTAssertFalse(same("http://h:8095/a", "http://h:8096/a"), "a different port is a different origin")
        XCTAssertFalse(same("http://h:8095/a", "https://h:8095/a"), "a different scheme is a different origin")
        XCTAssertFalse(same("http://h.evil.com/a", "http://h/a"), "a host that merely ENDS WITH ours is not ours")
        XCTAssertFalse(same("http://hh:8095/a", "http://h:8095/a"))
    }
}
