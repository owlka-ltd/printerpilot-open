import CryptoKit
import XCTest
@testable import PrinterPilot

/// A made-up hub as seen from the Wi-Fi: its keys, its encrypted door, and what of it works right now.
private final class WifiHub: @unchecked Sendable {
    var me = RelayIdentity()
    var door: (port: Int, sha: String)? = (8098, String(repeating: "ab", count: 32))
    var doorAnswers = true
    var plainAnswers = true
    var hasBox = true
    /// Its encrypted door did not open, and it signs that it has none. (`door = nil` alone is a hub too old to say.)
    var saysNoDoor = false
    /// Changes what is SENT after it was signed, as a machine in the middle would.
    var tamper: (inout [String: Any]) -> Void = { _ in }
    /// Everything that is not the identity question. (request, body) -> reply
    var rest: (URLRequest, Data?) -> StubURLProtocol.Reply = { _, _ in .init(200, "{}") }

    var routing: String { me.routingPublicKeyB64 }
    private func sign(_ context: String, _ nonce: String, _ said: String?) -> String {
        var d = Data(context.utf8) + Data(nonce.utf8)
        if let said { d += Data([0]) + Data(said.utf8) }
        return (try! me.signing.signature(for: d)).base64EncodedString()
    }

    func reply(_ r: URLRequest, _ body: Data?) -> StubURLProtocol.Reply {
        let encrypted = r.url?.scheme == "https"
        if encrypted {
            guard let door, doorAnswers, r.url?.port == door.port else { return .init(0) }
        } else if !plainAnswers { return .init(0) }
        guard r.url?.path == "/v1/lan/identity" else { return rest(r, body) }
        let n = URLComponents(url: r.url!, resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == "nonce" }?.value ?? ""
        var o: [String: Any] = ["routing": routing, "sig": sign("printerpilot.lan.identity.v1", n, nil)]
        if hasBox {
            o["box"] = me.boxPublicKeyB64
            o["box_sig"] = sign("printerpilot.lan.box.v1", n, me.boxPublicKeyB64)
        }
        if let door {
            o["tls"] = ["port": door.port, "sha256": door.sha]
            o["tls_sig"] = sign("printerpilot.lan.tls.v1", n, "\(door.port):\(door.sha)")
        } else if saysNoDoor {
            o["tls"] = NSNull()
            o["tls_sig"] = sign("printerpilot.lan.tls.v1", n, "none")
        }
        tamper(&o)
        return .init(200, String(decoding: try! JSONSerialization.data(withJSONObject: o), as: UTF8.self))
    }
}

private func plainRequests() -> [URLRequest] { StubURLProtocol.seen.map(\.request).filter { $0.url?.scheme == "http" } }
/// What THIS test sent in the clear besides the identity question, in words: the address, and whose token went with it.
///
/// The list is shared by every test, and an earlier test's app can outlive it (`HubStore`'s printer streams hold their store and
/// keep retrying), so each test's tokens are its own (`mine`). A request carrying some OTHER token is that app's: printed and
/// left out. One with a token of ours is a leak. One with NO token cannot be shown to be anyone else's, so it counts too.
private func plainBesidesTheQuestion(mine: [String], in requests: [URLRequest]? = nil) -> [String] {
    var ours: [String] = []
    for r in requests ?? plainRequests() where r.url?.scheme == "http" && r.url?.path != "/v1/lan/identity" {
        let sent = r.value(forHTTPHeaderField: "Authorization")
        let line = "\(r.httpMethod ?? "GET") \(r.url?.absoluteString ?? "?")"
        if let sent, !mine.contains(where: { sent == "Bearer \($0)" }) {
            print("STRAY, not this test's: \(line) with another test's token")
        } else {
            ours.append("\(line) \(sent == nil ? "with no token" : "WITH THIS TEST'S TOKEN")")
        }
    }
    return ours
}

/// Marks the moment the phone LEARNS a Mac's encrypted door: `HubTLS` saves it as it starts using it. Until then plain is how any
/// older Mac is reached (opening, the app hands over its lock-screen start token that way); from then on nothing of ours may be.
private final class DoorMoment: SecretStore, @unchecked Sendable {
    private let inner = MemorySecretStore(), lock = NSLock()
    private var at: Int?
    func read(_ account: String) -> String? { inner.read(account) }
    func write(_ value: String, account: String) throws {
        let sent = StubURLProtocol.seen.count
        lock.withLock { if at == nil { at = sent } }
        try inner.write(value, account: account)
    }
    func delete(_ account: String) { inner.delete(account) }
    /// Every request sent before that moment, and every one since. The test must not clear the list.
    var sent: (before: [URLRequest], since: [URLRequest])? {
        let all = StubURLProtocol.seen.map(\.request)
        return lock.withLock { at }.map { (Array(all.prefix($0)), Array(all.dropFirst($0))) }
    }
}

/// The rules of the encrypted door on the home network (`HubTLS`). The certificate check itself, over real TLS, is
/// `tools/hub_tls_check` (it needs a listening server, which a unit test may not have).
final class HubTLSTests: XCTestCase {
    private let home = URL(string: "http://mini.local:8095")!
    private var hub = WifiHub()
    private var store = MemorySecretStore()
    private var tls: HubTLS!
    private let session = StubURLProtocol.session()

    override func setUp() {
        StubURLProtocol.reset()
        hub = WifiHub(); store = MemorySecretStore(); tls = HubTLS(store: store)
        StubURLProtocol.handler = { [unowned self] r, b in self.hub.reply(r, b) }
    }
    override func tearDown() { StubURLProtocol.reset() }

    private func check(_ url: URL? = nil, expecting: String? = nil, anew: Bool = false) async -> HubTLS.Reach {
        await tls.check(url ?? home, expecting: expecting ?? (anew ? nil : hub.routing), meetingAnew: anew, session: session)
    }

    // MARK: moving to it

    func testAPairedPhoneMovesToTheEncryptedDoorByItself() async {
        XCTAssertEqual(tls.secured(home), home)
        let r = await check()
        XCTAssertEqual(r, .secure)
        XCTAssertEqual(tls.secured(home).absoluteString, "https://mini.local:8098")
        XCTAssertEqual(tls.secured(home.appendingPathComponent("v1/printers")).absoluteString, "https://mini.local:8098/v1/printers")
        XCTAssertTrue(StubURLProtocol.seen.allSatisfy { $0.request.value(forHTTPHeaderField: "Authorization") == nil }, "no credential is sent to ask")
    }

    func testItIsRememberedAcrossLaunches() async {
        _ = await check()
        XCTAssertEqual(HubTLS(store: store).secured(home).scheme, "https")
    }

    func testAnOlderMacIsUsedAsItAlwaysWas() async {
        hub.door = nil; hub.hasBox = false
        let r = await check()
        XCTAssertEqual(r, .plain)
        XCTAssertEqual(tls.secured(home), home)
    }

    /// A port something on the way blocks must not cost a phone that worked its connection.
    func testADoorThatDoesNotOpenIsNotMovedTo() async {
        hub.doorAnswers = false
        let r = await check()
        XCTAssertEqual(r, .plain)
        XCTAssertEqual(tls.secured(home), home)
    }

    // MARK: never going back

    func testOnceEncryptedAPhoneNeverGoesBackToPlain() async {
        _ = await check()
        for breakIt in [{ (h: WifiHub) in h.door = nil }, { $0.doorAnswers = false }, { $0.doorAnswers = false; $0.tamper = { $0["tls"] = nil } }] {
            mend(hub); breakIt(hub)
            let r = await check()
            XCTAssertEqual(r, .lostDoor)
            XCTAssertEqual(tls.secured(home).scheme, "https")
        }
    }

    /// The router gave the Mac a new address: the rule goes with the Mac, not the address.
    func testTheRuleFollowsTheMacToANewAddress() async {
        _ = await check()
        hub.tamper = { $0["tls"] = nil }
        let r = await check(URL(string: "http://192.168.1.40:8095")!)
        XCTAssertEqual(r, .lostDoor)
    }

    // MARK: when the Mac says it has no encrypted door

    func testAMacThatSignsItHasNoDoorIsUsedPlainOnlyUntilItHasOne() async {
        _ = await check()
        hub.door = nil; hub.saysNoDoor = true
        let failed = await check()
        XCTAssertEqual(failed, .plain)
        XCTAssertEqual(tls.secured(home), home)
        XCTAssertEqual(HubTLS(store: store).secured(home).scheme, "https", "nothing about it is kept: a relaunch asks again")
        mend(hub)
        let back = await check()
        XCTAssertEqual(back, .secure)
        XCTAssertEqual(tls.secured(home).scheme, "https")
    }

    func testAPlainAnswerIsGoodForOneQuestionOnly() async {
        _ = await check()
        hub.door = nil; hub.saysNoDoor = true
        _ = await check()
        hub.saysNoDoor = false
        let r = await check()
        XCTAssertEqual(r, .lostDoor)
        XCTAssertEqual(tls.secured(home).scheme, "https")
    }

    /// Unsigned, signed by somebody else, kept from an earlier question, or carrying the signature of something else.
    func testATamperedNoDoorAnswerIsRefused() async {
        _ = await check()
        hub.door = nil; hub.saysNoDoor = true
        var old: Any?
        hub.tamper = { old = $0["tls_sig"] }
        _ = await check()
        XCTAssertNotNil(old)
        let other = RelayIdentity()
        let forged = (try! other.signing.signature(for: Data("printerpilot.lan.tls.v1none".utf8))).base64EncodedString()
        for change in [{ (o: inout [String: Any]) in o["tls_sig"] = nil }, { $0["tls_sig"] = forged }, { $0["tls_sig"] = old },
                       { $0["tls_sig"] = $0["sig"] }, { $0["tls"] = nil }] {
            hub.tamper = change
            let r = await check()
            XCTAssertEqual(r, .lostDoor)
            XCTAssertEqual(tls.secured(home).scheme, "https")
        }
    }

    func testWhileTheDoorWorksNothingPlainIsSent() async {
        _ = await check()
        StubURLProtocol.seen = []
        let r = await check()
        XCTAssertEqual(r, .secure)
        XCTAssertTrue(plainRequests().isEmpty)
    }

    func testAMacThatMovedItsDoorIsFollowed() async {
        _ = await check()
        hub.door = (9123, String(repeating: "cd", count: 32))
        let r = await check()
        XCTAssertEqual(r, .secure)
        XCTAssertEqual(tls.secured(home).port, 9123)
        XCTAssertEqual(tls.door(for: home)?.sha256, String(repeating: "cd", count: 32))
    }

    // MARK: who says so

    func testAChangedPortOrCertificateIsNotBelieved() async {
        for change in [{ (o: inout [String: Any]) in o["tls"] = ["port": 1, "sha256": String(repeating: "ab", count: 32)] },
                       { $0["tls"] = ["port": 8098, "sha256": String(repeating: "00", count: 32)] },
                       { $0["tls_sig"] = nil }] {
            hub.tamper = change
            let r = await check()
            XCTAssertEqual(r, .plain)
            XCTAssertNil(tls.door(for: home))
        }
    }

    func testAnotherMachineIsRefused() async {
        let r = await check(expecting: RelayIdentity().routingPublicKeyB64)
        XCTAssertEqual(r, .refused)
    }

    /// Mutation: drop `door?.routing` from what is expected, and a phone with no relay pairing takes any hub it meets.
    func testAPhoneWithNoPairingHoldsTheAddressToTheHubItMetThere() async {
        _ = await check()
        hub = WifiHub(); hub.door = (9000, String(repeating: "ee", count: 32))
        let r = await tls.check(home, expecting: nil, session: session)
        XCTAssertEqual(r, .refused)
    }

    /// ...until the customer signs in at that address again, which is them saying "this one".
    func testSigningInAgainMeetsAReplacedMac() async {
        _ = await check()
        hub = WifiHub(); hub.door = (9000, String(repeating: "ee", count: 32))
        let r = await check(anew: true)
        XCTAssertEqual(r, .secure)
        XCTAssertEqual(tls.secured(home).port, 9000)
        hub = WifiHub(); hub.door = nil
        let old = await check(anew: true)
        XCTAssertEqual(old, .plain)
        tls.signedInAgain(at: home)
        XCTAssertEqual(tls.secured(home), home, "an older Mac put in its place is reachable")
    }

    // MARK: signing in again keeps what is known

    func testSigningInWhileTheDoorIsOutOfReachIsPlainForNowAndKeepsTheCertificate() async {
        _ = await check()
        let known = tls.door(for: home)
        hub.doorAnswers = false
        _ = await check(anew: true)
        tls.signedInAgain(at: home)
        XCTAssertEqual(tls.secured(home), home)
        let still = await check()
        XCTAssertEqual(still, .plain, "and it stays so while the door is out of reach")
        XCTAssertEqual(tls.door(for: home), known)

        let relaunched = HubTLS(store: store)
        XCTAssertEqual(relaunched.secured(home).scheme, "https", "this session only")
        let asked = await relaunched.check(home, expecting: hub.routing, session: session)
        XCTAssertEqual(asked, .lostDoor)

        hub.doorAnswers = true
        let back = await check()
        XCTAssertEqual(back, .secure)
        XCTAssertEqual(tls.secured(home).scheme, "https")
        hub.doorAnswers = false
        let after = await check()
        XCTAssertEqual(after, .lostDoor, "the permission ended when the door answered")
    }

    func testSigningInToAMacWithANewCertificateKeepsTheNewOne() async {
        _ = await check()
        hub.door = (8098, String(repeating: "cd", count: 32)); hub.doorAnswers = false
        _ = await check(anew: true)
        tls.signedInAgain(at: home)
        XCTAssertEqual(tls.door(for: home)?.sha256, String(repeating: "cd", count: 32))
    }

    // MARK: the certificate

    func testAKnownDoorAcceptsItsOwnCertificateAndNoOther() {
        let cert = Data("certificate".utf8), sha = SHA256.hash(data: cert).map { String(format: "%02x", $0) }.joined()
        tls.remember(HubDoor(routing: "r", port: 8098, sha256: sha), for: home)
        XCTAssertEqual(tls.verdict(host: "Mini.local", port: 8098, certificate: cert), .accept)
        XCTAssertEqual(tls.verdict(host: "mini.local", port: 8098, certificate: Data("another".utf8)), .refuse)
        XCTAssertEqual(tls.verdict(host: "mini.local", port: 8098, certificate: nil), .refuse)
        // Everything that is not a hub's door keeps the system's own rules.
        XCTAssertEqual(tls.verdict(host: "relay.example", port: 443, certificate: cert), .notAHub)
        XCTAssertEqual(tls.verdict(host: "mini.local", port: 443, certificate: cert), .notAHub)
    }

    func testTheLiveCameraAndTheStreamsUseTheSameCheck() {
        XCTAssertTrue(HTTPHubClient.printerStreams.delegate === HubTLS.shared)
        XCTAssertTrue(URLSession.hub.delegate === HubTLS.shared)
    }

    /// The hub's half is `test_lan_tls.py::genuine` and `lan_tls.CONTEXT`.
    func testTheWordsBothSidesSignAreTheSame() {
        XCTAssertEqual(HubIdentityCheck.tlsContext, Data("printerpilot.lan.tls.v1".utf8))
        XCTAssertEqual(HubIdentityCheck.boxContext, Data("printerpilot.lan.box.v1".utf8))
    }

    private func mend(_ h: WifiHub) { h.doorAnswers = true; h.saysNoDoor = false; h.tamper = { _ in }; h.door = (8098, String(repeating: "ab", count: 32)) }
}

/// The app moving to the encrypted door while it is running.
@MainActor
final class HubTLSInTheAppTests: XCTestCase {
    private var hub = WifiHub()
    /// XCTest makes a new instance for every test, so these are different in each one.
    private let saved = "pp_saved_\(UUID().uuidString)", fresh = "pp_fresh_\(UUID().uuidString)", picture = "pp_picture_\(UUID().uuidString)"
    private var tokens: [String] { [saved, fresh, picture] }
    override func setUp() { StubURLProtocol.reset(); hub = WifiHub(); let h = hub; StubURLProtocol.handler = { h.reply($0, $1) } }
    override func tearDown() { StubURLProtocol.reset() }

    private struct Finder: HubFinder {
        let hubs: [DiscoveredHub]
        func search(timeout: TimeInterval) async -> HubSearch { HubSearch(hubs: hubs) }
    }

    private func app(saved: String?, relay: FakeRelay? = nil, found: [DiscoveredHub] = [], tls: HubTLS,
                     secrets: MemorySecretStore = MemorySecretStore(),
                     probe: @escaping (HubAPI) async -> Bool? = { _ in true }) throws -> AppModel {
        let s = HubSettings(defaults: UserDefaults(suiteName: "pp-tls-\(UUID().uuidString)")!, secrets: MemorySecretStore())
        if let saved { try s.connect(address: saved, token: self.saved) }
        let me = RelayIdentity()
        let paired = SecretPairedHubStore(secrets: MemorySecretStore())
        if let relay {
            relay.handler = { _, _, _, _ in (200, [Any]()) }
            try paired.save(relay.pairedHub(for: me))
        }
        let fresh = self.fresh
        let a = AppModel(settings: s, arguments: [], pairedStore: paired, identityStore: MemoryRelayIdentityStore(me.encoded()),
                         makeRelayLink: { _ in relay ?? FakeRelay() }, lanProbe: probe, watchRoutes: false,
                         session: StubURLProtocol.session(), tls: tls, hubFinder: Finder(hubs: found),
                         fetchLANCredential: { _ in fresh }, lanSecrets: secrets, crashPending: { 0 }, crashFlush: {})
        a.doorStore = MemorySecretStore()
        return a
    }

    func testAPhoneAtHomeMovesOverWithoutBeingAsked() async throws {
        let a = try app(saved: "mini.local", tls: HubTLS(store: MemorySecretStore()))
        XCTAssertEqual((a.hub as? HTTPHubClient)?.baseURL.scheme, "http")
        await a.secureHomeConnection(force: true)
        XCTAssertEqual((a.hub as? HTTPHubClient)?.baseURL.absoluteString, "https://mini.local:8098")
        StubURLProtocol.seen = []
        _ = try? await a.hub?.health()
        await a.secureHomeConnection()
        XCTAssertTrue(plainRequests().isEmpty, "nothing plain after that")
    }

    func testTheNextLaunchStartsEncrypted() async throws {
        let store = MemorySecretStore()
        let first = try app(saved: "mini.local", tls: HubTLS(store: store))
        await first.secureHomeConnection(force: true)
        let next = try app(saved: "mini.local", tls: HubTLS(store: store))
        XCTAssertEqual((next.hub as? HTTPHubClient)?.baseURL.scheme, "https")
    }

    func testAnOlderMacKeepsWorkingAndIsNotAskedEveryPass() async throws {
        hub.door = nil
        let a = try app(saved: "mini.local", tls: HubTLS(store: MemorySecretStore()))
        await a.secureHomeConnection(force: true)
        let asked = StubURLProtocol.seen.count
        await a.secureHomeConnection()
        XCTAssertEqual(StubURLProtocol.seen.count, asked)
        XCTAssertEqual((a.hub as? HTTPHubClient)?.baseURL.scheme, "http")
        XCTAssertNil(a.connectionProblem)
    }

    func testAPhoneWithNoRelayIsToldWhenTheDoorStopsWorking() async throws {
        let a = try app(saved: "mini.local", tls: HubTLS(store: MemorySecretStore()))
        await a.secureHomeConnection(force: true)
        hub.doorAnswers = false
        await a.secureHomeConnection()
        XCTAssertEqual(a.connectionProblem, AppModel.doorProblemText)
        XCTAssertEqual((a.hub as? HTTPHubClient)?.baseURL.scheme, "https")
        hub.doorAnswers = true
        await a.secureHomeConnection()
        XCTAssertNil(a.connectionProblem)
    }

    func testAPhoneWithNoRelayCarriesOnWhenTheMacSignsThatItsDoorFailed() async throws {
        let a = try app(saved: "mini.local", tls: HubTLS(store: MemorySecretStore()))
        await a.secureHomeConnection(force: true)
        let door = hub.door
        hub.door = nil; hub.saysNoDoor = true
        await a.secureHomeConnection()
        XCTAssertEqual((a.hub as? HTTPHubClient)?.baseURL.scheme, "http")
        XCTAssertNil(a.connectionProblem)
        hub.door = door
        await a.secureHomeConnection()
        XCTAssertEqual((a.hub as? HTTPHubClient)?.baseURL.scheme, "https", "back as soon as it is offered")
    }

    /// The same for a paired phone with an address of its own: home again within two passes, encrypted again in one.
    func testAPairedPhoneComesHomePlainThenEncrypted() async throws {
        let relay = FakeRelay()
        hub.me = relay.hub
        let wifi = hub
        let a = try app(saved: "mini.local", relay: relay, tls: HubTLS(store: MemorySecretStore()), probe: { client in
            guard let url = (client as? HTTPHubClient)?.baseURL else { return false }
            return url.scheme == "http" || wifi.door != nil
        })
        await a.secureHomeConnection(force: true)
        let door = hub.door
        hub.door = nil; hub.saysNoDoor = true
        await a.reselectRoute()
        XCTAssertEqual(a.route, .relay)
        await a.reselectRoute()
        XCTAssertEqual(a.route, .lan)
        XCTAssertEqual((a.hub as? HTTPHubClient)?.baseURL.scheme, "http")
        hub.door = door
        await a.secureHomeConnection()
        XCTAssertEqual((a.hub as? HTTPHubClient)?.baseURL.scheme, "https")
    }

    /// The Mac was put back to a version from before the encrypted door.
    func testRolledBackWithNoRelayTheCustomerIsToldAndNothingIsSent() async throws {
        let a = try app(saved: "mini.local", tls: HubTLS(store: MemorySecretStore()))
        await a.secureHomeConnection(force: true)
        hub.door = nil
        StubURLProtocol.seen = []
        await a.secureHomeConnection()
        XCTAssertEqual(a.connectionProblem, AppModel.doorProblemText)
        XCTAssertFalse(AppModel.doorProblemText.contains("sign out"), "once is a hiccup")
        await a.secureHomeConnection()
        XCTAssertEqual(a.connectionProblem, AppModel.doorProblemText)
        await a.secureHomeConnection()
        XCTAssertEqual(a.connectionProblem, AppModel.doorProblemPersistsText)
        XCTAssertEqual(plainBesidesTheQuestion(mine: tokens), [])
    }

    func testRolledBackWithARelayThePhoneCarriesOnThroughItAndSaysNothing() async throws {
        let relay = FakeRelay()
        hub.me = relay.hub
        let moment = DoorMoment()
        let a = try app(saved: "mini.local", relay: relay, tls: HubTLS(store: moment), probe: { client in
            (client as? HTTPHubClient)?.baseURL.scheme == "http"          // only the plain port is there now
        })
        _ = try? await a.hub?.health()
        await a.secureHomeConnection(force: true)
        hub.door = nil
        for _ in 0..<3 { await a.secureHomeConnection(); await a.reselectRoute() }
        XCTAssertEqual(a.route, .relay)
        XCTAssertNil(a.connectionProblem)
        let sent = try XCTUnwrap(moment.sent)
        XCTAssertTrue(plainBesidesTheQuestion(mine: tokens, in: sent.before).contains { $0.contains("/v1/health") }, "plain is allowed before the door is known")
        XCTAssertEqual(plainBesidesTheQuestion(mine: tokens, in: sent.since), [], "nothing of ours in the clear once it is")
    }

    /// WHAT IS STILL HOLDING THE OLD CONNECTION AT THE SWITCH: a screen or stream that took the client before the door was known,
    /// and the app itself between learning the door and replacing its client. Each asks where to go as it sends, so the
    /// lock-screen start token, a request, a picture and an address from the hub's own JSON all go encrypted.
    /// MUTATION: build the address in `HTTPHubClient` from `baseURL` again -> red.
    func testAConnectionMadeBeforeTheDoorWasKnownSendsNothingPlainAfterIt() async throws {
        let moment = DoorMoment(), tls = HubTLS(store: moment), home = URL(string: "http://mini.local:8095")!
        let a = try app(saved: "mini.local", tls: tls)
        let old = try XCTUnwrap(a.hub as? HTTPHubClient)
        _ = try? await old.registerLiveActivityStartToken("aa", device: "phone")
        // The door is learned; the app has not replaced its client yet.
        let reach = await tls.check(home, expecting: hub.routing, session: StubURLProtocol.session())
        XCTAssertEqual(reach, .secure)
        XCTAssertTrue(a.hub as? HTTPHubClient === old)
        _ = try? await old.registerLiveActivityStartToken("aa", device: "phone")
        _ = try? await old.health()
        _ = try? await old.imageData(urlString: "/v1/cameras/x/snapshot")
        _ = try? await old.imageData(urlString: "http://mini.local:8095/v1/cameras/y/snapshot")
        let sent = try XCTUnwrap(moment.sent)
        XCTAssertTrue(plainBesidesTheQuestion(mine: tokens, in: sent.before).contains { $0.contains("live-activity-start-token") }, "allowed before")
        XCTAssertEqual(plainBesidesTheQuestion(mine: tokens, in: sent.since), [])
        let encrypted = Set(sent.since.filter { $0.url?.scheme == "https" && $0.url?.port == 8098 }.compactMap { $0.url?.path })
        XCTAssertTrue(encrypted.isSuperset(of: ["/v1/live-activity-start-token", "/v1/health", "/v1/cameras/x/snapshot", "/v1/cameras/y/snapshot"]), "\(encrypted)")
    }

    // MARK: the check itself

    /// A REAL LEAK IS CAUGHT, sent by the app itself: the Mac signs that it has no door, the app goes plain (allowed there), and
    /// its next request carries this test's token in the clear. In a test where plain is not allowed, that is this same line.
    func testTheCheckSeesTheAppsOwnTokenSentInTheClear() async throws {
        let moment = DoorMoment()
        let a = try app(saved: "mini.local", tls: HubTLS(store: moment))
        _ = try? await a.hub?.health()
        await a.secureHomeConnection(force: true)
        _ = try? await a.hub?.health()
        let sent = try XCTUnwrap(moment.sent)
        XCTAssertTrue(plainBesidesTheQuestion(mine: tokens, in: sent.before).contains { $0.contains("/v1/health") }, "plain is allowed before the door is known")
        XCTAssertEqual(plainBesidesTheQuestion(mine: tokens, in: sent.since), [], "nothing of ours in the clear once it is")
        hub.door = nil; hub.saysNoDoor = true
        await a.secureHomeConnection()
        XCTAssertEqual((a.hub as? HTTPHubClient)?.baseURL.scheme, "http")
        StubURLProtocol.seen = []
        _ = try? await a.hub?.health()
        XCTAssertTrue(plainBesidesTheQuestion(mine: tokens).contains("GET http://mini.local:8095/v1/health WITH THIS TEST'S TOKEN"),
                      "\(plainBesidesTheQuestion(mine: tokens))")
    }

    /// Another test's app, still retrying, is left out by its token and by nothing else: same Mac, same address. No token at all
    /// is not an excuse.
    func testTheCheckLeavesOutOnlyARequestWithAnotherTestsToken() async throws {
        let home = URL(string: "http://mini.local:8095")!, session = StubURLProtocol.session()
        _ = try? await HTTPHubClient(baseURL: home, token: "pp_saved_\(UUID().uuidString)", session: session).health()
        XCTAssertFalse(plainRequests().isEmpty, "it was sent, and in the clear")
        XCTAssertEqual(plainBesidesTheQuestion(mine: tokens), [])
        _ = try? await HTTPHubClient(baseURL: home, token: saved, session: session).health()
        _ = try await session.data(from: home.appendingPathComponent("v1/printers"))
        XCTAssertEqual(plainBesidesTheQuestion(mine: tokens), ["GET http://mini.local:8095/v1/health WITH THIS TEST'S TOKEN",
                                                               "GET http://mini.local:8095/v1/printers with no token"])
    }

    /// Signing out and in again is the way back, all the way to a working connection, now and after a relaunch.
    func testSigningInAgainRecoversARolledBackMac() async throws {
        let store = MemorySecretStore(), tls = HubTLS(store: store)
        let a = try app(saved: "mini.local", tls: tls)
        await a.secureHomeConnection(force: true)
        hub.door = nil; hub.hasBox = false
        await a.secureHomeConnection()
        XCTAssertNotNil(a.connectionProblem)
        a.settings.clear(); a.settingsChanged()

        hub.rest = { r, _ in r.url?.path == "/v1/pair" ? .init(200, #"{"token":"pp_again","hub":"Mac"}"#) : .init(200, "{}") }
        let claimer = HTTPHubClaimer(session: StubURLProtocol.session(), tls: tls, identityStore: MemoryRelayIdentityStore(RelayIdentity().encoded()))
        guard case .signedIn(let token, _, _) = await claimer.signIn(address: "mini.local", provider: "apple", identityToken: "t")
        else { return XCTFail("not signed in") }
        try a.settings.connect(address: "mini.local", token: token)
        a.settingsChanged()
        await a.secureHomeConnection(force: true)
        await a.secureHomeConnection(force: true)
        XCTAssertNil(a.connectionProblem)
        XCTAssertEqual((a.hub as? HTTPHubClient)?.baseURL.scheme, "http")
        XCTAssertEqual(HubTLS(store: store).secured(URL(string: "http://mini.local:8095")!).scheme, "http")
        XCTAssertNotNil(tls.door(for: URL(string: "http://mini.local:8095")!), "the certificate is kept")
        hub.door = (8098, String(repeating: "ab", count: 32))
        await a.secureHomeConnection()
        XCTAssertEqual((a.hub as? HTTPHubClient)?.baseURL.scheme, "https", "encrypted again on the next pass after the Mac is updated")
    }

    /// The encrypted door missed its first answer after a new address was saved: the next pass asks again, not one ten minutes on.
    /// MUTATION: drop `lastDoorCheck = nil` after `signedInAgain` -> red.
    func testANewAddressThatMissedItsDoorIsAskedAgainOnTheNextPass() async throws {
        let a = try app(saved: nil, tls: HubTLS(store: MemorySecretStore()))
        try a.settings.connect(address: "mini.local", token: saved)
        a.settingsChanged()
        hub.doorAnswers = false
        await a.secureHomeConnection()
        XCTAssertEqual((a.hub as? HTTPHubClient)?.baseURL.scheme, "http")
        hub.doorAnswers = true
        await a.secureHomeConnection()
        XCTAssertEqual((a.hub as? HTTPHubClient)?.baseURL.scheme, "https")
    }

    func testOnlySettingsSaysAConnectionIsNotEncryptedAndOnlyWhenItIsTrue() async throws {
        let door = hub.door
        hub.door = nil
        let a = try app(saved: "mini.local", tls: HubTLS(store: MemorySecretStore()))
        await a.secureHomeConnection(force: true)
        XCTAssertEqual(a.connectionWords(reaching: true), "Connected without encryption")
        XCTAssertEqual(a.connectionWords(reaching: false), a.currentRouteKind.title, "not connected at all")
        XCTAssertNil(a.connectionProblem, "nothing on the main screens")
        hub.door = door
        await a.secureHomeConnection(force: true)
        XCTAssertEqual(a.connectionWords(reaching: true), a.currentRouteKind.title)
        hub.door = nil
        a.useDemoHub()
        XCTAssertEqual(a.connectionWords(reaching: true), a.currentRouteKind.title)
    }

    // MARK: a notification's picture

    /// The extension runs without the app, so it cannot know what the app was told: it asks the Mac itself.
    func testANoticePictureStillLoadsWhenTheMacSignsItHasNoDoor() async throws {
        let tls = HubTLS(store: MemorySecretStore()), home = URL(string: "http://mini.local:8095")!
        await tls.check(home, expecting: hub.routing, session: StubURLProtocol.session())
        hub.rest = { _, _ in .init(200, "picture") }
        hub.door = nil; hub.saysNoDoor = true
        let road = LANPictureRoute(base: home, token: picture, session: StubURLProtocol.session(), tls: tls)
        let got = try await road.picture(path: "/v1/notices/n/picture", timeout: 5)
        XCTAssertEqual(String(decoding: got, as: UTF8.self), "picture")
        XCTAssertEqual(tls.secured(home).scheme, "https", "for that one picture only")
    }

    func testANoticePictureIsNeverFetchedPlainOnAnUnsignedAnswer() async throws {
        let tls = HubTLS(store: MemorySecretStore()), home = URL(string: "http://mini.local:8095")!
        await tls.check(home, expecting: hub.routing, session: StubURLProtocol.session())
        hub.door = nil
        StubURLProtocol.seen = []
        let road = LANPictureRoute(base: home, token: picture, session: StubURLProtocol.session(), tls: tls)
        do { _ = try await road.picture(path: "/v1/notices/n/picture", timeout: 5); XCTFail("fetched") } catch {}
        XCTAssertEqual(plainBesidesTheQuestion(mine: tokens), [])
    }

    /// Saved encrypted, the extension could not work out the plain address to ask at.
    func testTheExtensionIsGivenThePlainAddress() async throws {
        let a = try app(saved: "mini.local", tls: HubTLS(store: MemorySecretStore())), store = MemorySecretStore()
        a.doorStore = store
        await a.secureHomeConnection(force: true)
        XCTAssertEqual((a.hub as? HTTPHubClient)?.baseURL.scheme, "https")
        XCTAssertEqual(NotificationDoor.load(store)?.url, "http://mini.local:8095")
    }

    /// Only a sign-in that worked: one that did not leaves the phone insisting on the encrypted door.
    func testASignInThatFailsChangesNothing() async throws {
        let tls = HubTLS(store: MemorySecretStore()), home = URL(string: "http://mini.local:8095")!
        await tls.check(home, expecting: hub.routing, session: StubURLProtocol.session())
        hub.door = nil
        hub.rest = { _, _ in .init(403, #"{"reason":"no","fix":""}"#) }
        let claimer = HTTPHubClaimer(session: StubURLProtocol.session(), tls: tls, identityStore: MemoryRelayIdentityStore(RelayIdentity().encoded()))
        _ = await claimer.signIn(address: "mini.local", provider: "apple", identityToken: "t")
        XCTAssertEqual(tls.secured(home).scheme, "https")
    }

    /// A token that crossed the Wi-Fi in the clear is replaced (through the relay) once the encrypted door is in use.
    func testAPhoneThatFindsItsMacUsesTheDoorAndANewToken() async throws {
        let secrets = MemorySecretStore(), relay = FakeRelay()
        hub.me = relay.hub                                 // the Mac on the Wi-Fi IS the paired one
        try secrets.write("pp_used_in_the_clear", account: "lan-credential:\(hub.routing)")
        let found = DiscoveredHub(name: "Mac", txt: ["host": "mini.local", "port": "8095"])!
        let a = try app(saved: nil, relay: relay, found: [found], tls: HubTLS(store: MemorySecretStore()), secrets: secrets)
        await a.reselectRoute(force: true)
        XCTAssertEqual(a.route, .lan)
        XCTAssertEqual((a.hub as? HTTPHubClient)?.baseURL.absoluteString, "https://mini.local:8098")
        XCTAssertEqual(secrets.read("lan-credential-tls:\(hub.routing)"), fresh)
        XCTAssertNil(secrets.read("lan-credential:\(hub.routing)"))
        // The door fails and the Mac signs so: the phone stays at home, and the token no longer counts as unseen.
        hub.door = nil; hub.saysNoDoor = true
        await a.reselectRoute(force: true)
        XCTAssertEqual((a.hub as? HTTPHubClient)?.baseURL.scheme, "http")
        XCTAssertNil(secrets.read("lan-credential-tls:\(hub.routing)"))
    }

    /// Proving who is there can change which door it is reached by. The reachability check right after must use the new one:
    /// asking at the old one says "not reachable" and drops a phone that is at home onto the relay.
    func testTheReachabilityCheckUsesTheDoorJustProved() async throws {
        let relay = FakeRelay(); let hub = self.hub
        hub.me = relay.hub
        let found = DiscoveredHub(name: "Mac", txt: ["host": "mini.local", "port": "8095"])!
        let a = try app(saved: nil, relay: relay, found: [found], tls: HubTLS(store: MemorySecretStore()),
                        probe: { api in ((api as? HTTPHubClient)?.baseURL.scheme == "https") == (hub.door != nil) })
        await a.reselectRoute(force: true)
        XCTAssertEqual(a.route, .lan)
        hub.door = nil; hub.saysNoDoor = true
        await a.reselectRoute()
        XCTAssertEqual(a.route, .lan)
        XCTAssertEqual((a.hub as? HTTPHubClient)?.baseURL.scheme, "http")
    }

    func testAPairedPhoneStaysOnTheRelayRatherThanGoPlain() async throws {
        let store = MemorySecretStore(), relay = FakeRelay()
        hub.me = relay.hub
        let found = DiscoveredHub(name: "Mac", txt: ["host": "mini.local", "port": "8095"])!
        let a = try app(saved: nil, relay: relay, found: [found], tls: HubTLS(store: store))
        await a.reselectRoute(force: true)
        XCTAssertEqual(a.route, .lan)
        hub.tamper = { $0["tls"] = nil }; hub.doorAnswers = false
        await a.reselectRoute(force: true)
        XCTAssertEqual(a.route, .relay)
        StubURLProtocol.seen = []
        await a.reselectRoute(force: true)
        XCTAssertEqual(a.route, .relay)
        XCTAssertEqual(plainBesidesTheQuestion(mine: tokens), [], "only the question is ever asked in the clear")
    }
}

/// Signing in, tied to this phone and that Mac (`SignInTie`; the hub's half is `lan_signin.py`).
@MainActor
final class SignInTieTests: XCTestCase {
    private var hub = WifiHub()
    private var phone = RelayIdentity()
    override func setUp() { StubURLProtocol.reset(); hub = WifiHub(); phone = RelayIdentity(); let h = hub; StubURLProtocol.handler = { h.reply($0, $1) } }
    override func tearDown() { StubURLProtocol.reset() }

    private var claimer: HTTPHubClaimer {
        HTTPHubClaimer(session: StubURLProtocol.session(), tls: HubTLS(store: MemorySecretStore()),
                       identityStore: MemoryRelayIdentityStore(phone.encoded()))
    }
    private struct Finder: HubFinder {
        func search(timeout: TimeInterval) async -> HubSearch {
            HubSearch(hubs: [DiscoveredHub(name: "Mac", txt: ["host": "mini.local", "port": "8095"])!])
        }
    }
    /// A token as Apple would sign it, with (or without) the nonce it was asked for.
    private func token(nonce: String?) -> String {
        var claims = ["sub": "alex"]; claims["nonce"] = nonce
        let mid = try! JSONSerialization.data(withJSONObject: claims).base64EncodedString()
            .replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
        return "e30.\(mid).sig"
    }
    /// The hub's half: open what the phone sealed, and seal the answer back.
    private func answerSignIn(as sealer: RelayIdentity? = nil) -> (URLRequest, Data?) -> StubURLProtocol.Reply {
        let me = hub.me, from = sealer ?? hub.me
        return { _, body in
            guard let o = (try? JSONSerialization.jsonObject(with: body ?? Data())) as? [String: String], let box = o["box"],
                  let inside = try? RelayCrypto.openB64(nonce: o["nonce_b64"]!, ciphertext: o["ciphertext_b64"]!, own: me.box, peerBoxPublicB64: box),
                  let said = (try? JSONSerialization.jsonObject(with: inside)) as? [String: String], said["k"] == "lan-pair",
                  let nonce = AccountBinding.claims(ofIdentityToken: said["identity_token"]!)?["nonce"] as? String,
                  nonce == AccountBinding.nonce(phoneRouting: said["routing"]!, phoneBox: box, hubRouting: me.routingPublicKeyB64)
            else { return .init(400, #"{"reason":"no","fix":""}"#) }
            let back = try! JSONSerialization.data(withJSONObject: ["k": "lan-paired", "token": "pp_tied", "hub": "Mac", "claimed": true] as [String: Any])
            let s = try! RelayCrypto.sealB64(back, own: from.box, peerBoxPublicB64: box)
            return .init(200, #"{"hub":"Mac","claimed":true,"sealed":{"nonce_b64":"\#(s.nonce)","ciphertext_b64":"\#(s.ciphertext)"}}"#)
        }
    }
    private func model() -> (ConnectViewModel, HubSettings) {
        let s = HubSettings(defaults: UserDefaults(suiteName: "pp-tie-\(UUID().uuidString)")!, secrets: MemorySecretStore())
        let m = ConnectViewModel(finder: Finder(), claimer: claimer)
        m.attach(settings: s) {}
        return (m, s)
    }

    func testTheSignInIsTiedToThisPhoneAndThatMacAndNeverReadableOnTheWay() async throws {
        hub.rest = answerSignIn()
        let (m, s) = model()
        await m.look()
        let nonce = try XCTUnwrap(m.signInNonce)
        let t = token(nonce: nonce)
        m.signedIn(provider: "apple", identityToken: t)
        await m.setUp()
        XCTAssertEqual(m.step, .connected)
        XCTAssertEqual(s.token, "pp_tied")
        let sent = StubURLProtocol.seen.filter { $0.request.url?.path == "/v1/pair" }
        XCTAssertEqual(sent.count, 1)
        XCTAssertFalse(String(decoding: sent[0].body ?? Data(), as: UTF8.self).contains(t))
        XCTAssertEqual(sent[0].request.url?.scheme, "https")
    }

    func testAnOlderMacIsSignedInToTheOlderWay() async {
        hub.hasBox = false; hub.door = nil
        hub.rest = { _, b in StubURLProtocol.json(b)["identity_token"] != nil ? .init(200, #"{"token":"pp_old","hub":"Mac"}"#) : .init(400) }
        let (m, s) = model()
        await m.look()
        XCTAssertNil(m.signInNonce)
        m.signedIn(provider: "apple", identityToken: token(nonce: nil))
        await m.setUp()
        XCTAssertEqual(s.token, "pp_old")
    }

    func testAnAnswerSealedBySomeoneElseIsNotBelieved() async {
        hub.rest = answerSignIn(as: RelayIdentity())
        let (m, s) = model()
        await m.look()
        m.signedIn(provider: "apple", identityToken: token(nonce: m.signInNonce))
        await m.setUp()
        XCTAssertNotEqual(m.step, .connected)
        XCTAssertTrue(s.token.isEmpty)
    }

    /// A Mac that took a sealed sign-in seals its answer. One that comes back open did not come from that Mac.
    func testAnOpenAnswerToASealedSignInIsNotBelieved() async {
        hub.rest = { _, _ in .init(200, #"{"k":"lan-paired","token":"pp_open","hub":"Mac","claimed":true}"#) }
        let (m, s) = model()
        await m.look()
        m.signedIn(provider: "apple", identityToken: token(nonce: m.signInNonce))
        await m.setUp()
        XCTAssertNotEqual(m.step, .connected)
        XCTAssertTrue(s.token.isEmpty)
    }

    /// Sent the older way it would be refused by the Mac with words that blame the customer.
    func testATokenTiedToSomethingElseIsNotUsed() async {
        let (m, _) = model()
        await m.look()
        m.signedIn(provider: "apple", identityToken: token(nonce: "for-another-mac"))
        XCTAssertFalse(m.signedIn)
        XCTAssertNotNil(m.message)
    }
}
