import CryptoKit
import XCTest
@testable import PrinterPilot

/// Every address these tests use (192.168.x.x, 10.x.x.x) is made up. Left on `URLSession.shared` a request to one waits
/// out its whole time limit, and since `AskTimeouts.floor` raised that to 900 s each test that reached the network waited
/// a quarter of an hour. This refuses at once, which is what a dead address looks like to the phone, without touching the
/// production time limits: a request's own `timeoutInterval` is never consulted because nothing is ever sent.
private final class RefusingURLProtocol: URLProtocol {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        client?.urlProtocol(self, didFailWithError: URLError(.cannotConnectToHost))
    }
    override func stopLoading() {}
    static func session() -> URLSession {
        let c = URLSessionConfiguration.ephemeral
        c.protocolClasses = [RefusingURLProtocol.self]
        return URLSession(configuration: c)
    }
}

/// A phone paired through the relay finds its own Mac on the Wi-Fi and moves to it. The danger is moving to the WRONG
/// machine, so the identity tests come first. Each test names the mutation that turns it red.
@MainActor
final class LANHomeTests: XCTestCase {
    // MARK: identity (pure)

    private func signed(by key: Curve25519.Signing.PrivateKey, nonce: String) -> String {
        (try! key.signature(for: HubIdentityCheck.context + Data(nonce.utf8))).base64EncodedString()
    }
    private func b64(_ k: Curve25519.Signing.PrivateKey) -> String { k.publicKey.rawRepresentation.base64EncodedString() }

    func testTheRealMacsSignatureIsAccepted() {
        let k = Curve25519.Signing.PrivateKey()
        XCTAssertTrue(HubIdentityCheck.isValid(routing: b64(k), sig: signed(by: k, nonce: "n1"), nonce: "n1", expectedRouting: b64(k)))
    }

    /// Mutation: compare only that the signature verifies under the key the machine SENT (not the pinned one).
    func testAnotherMacWithItsOwnValidSignatureIsRefused() {
        let mine = Curve25519.Signing.PrivateKey(), other = Curve25519.Signing.PrivateKey()
        XCTAssertFalse(HubIdentityCheck.isValid(routing: b64(other), sig: signed(by: other, nonce: "n1"), nonce: "n1", expectedRouting: b64(mine)))
    }

    /// Mutation: drop the signature check and trust a matching announced key. Anyone can copy a public key.
    func testSomeoneRepeatingTheRealPublicKeyWithoutTheSecretIsRefused() {
        let mine = Curve25519.Signing.PrivateKey(), impostor = Curve25519.Signing.PrivateKey()
        XCTAssertFalse(HubIdentityCheck.isValid(routing: b64(mine), sig: signed(by: impostor, nonce: "n1"), nonce: "n1", expectedRouting: b64(mine)))
    }

    /// Mutation: verify over a constant instead of the phone's fresh nonce (an old answer could be replayed).
    func testAnAnswerToADifferentNonceIsRefused() {
        let k = Curve25519.Signing.PrivateKey()
        XCTAssertFalse(HubIdentityCheck.isValid(routing: b64(k), sig: signed(by: k, nonce: "old"), nonce: "new", expectedRouting: b64(k)))
    }

    // MARK: finding and adopting

    private final class Calls: @unchecked Sendable {
        var verified: [(URL, String)] = []
        var searches = 0
        var credentialAsks = 0
        var probes = 0
        var sameMac: Set<String> = []          // hosts that prove they are the paired Mac
        var home = true                        // does the home network answer the health probe
    }

    private struct Finder: HubFinder {
        let calls: Calls
        let hubs: [DiscoveredHub]
        var blocked = false
        func search(timeout: TimeInterval) async -> HubSearch {
            calls.searches += 1
            return HubSearch(hubs: hubs, blocked: blocked)
        }
    }

    private func hub(_ ip: String, id: String? = nil, name: String = "Mac") -> DiscoveredHub {
        var txt = ["host": "\(name).local", "port": "8095", "ip": ip, "name": name]
        if let id { txt["id"] = id }
        return DiscoveredHub(name: name, txt: txt)!
    }

    private struct Rig { var app: AppModel; var calls: Calls; var pinned: String; var secrets: MemorySecretStore }

    /// `savedAddress`: what Settings already holds. nil is the phone this feature was written for (paired through the
    /// relay, never given an address); a value is the phone that ACTUALLY broke.
    private func rig(hubs: [DiscoveredHub], sameMac: Set<String>, secrets: MemorySecretStore = MemorySecretStore(),
                     interval: TimeInterval = 60, fetchGate: (@Sendable () async -> Void)? = nil,
                     savedAddress: String? = nil, blocked: Bool = false) throws -> Rig {
        let me = RelayIdentity()
        // A relay with a hub on the far end that ANSWERS. The model refreshes over the relay whenever its route changes,
        // and a relay nobody answers holds that request for the whole of its limit, which `AskTimeouts.floor` made 900 s.
        let relay = FakeRelay()
        relay.handler = { _, _, _, _ in (200, [Any]()) }
        let paired = relay.pairedHub(for: me)
        let pinned = paired.hubRouting
        let hubsStore = SecretPairedHubStore(secrets: MemorySecretStore())
        try hubsStore.save(paired)
        let calls = Calls(); calls.sameMac = sameMac
        let s = HubSettings(defaults: UserDefaults(suiteName: "pp-lanhome-\(UUID().uuidString)")!, secrets: MemorySecretStore())
        if let savedAddress { try s.connect(address: savedAddress, token: "pp_saved") }
        let app = AppModel(settings: s, arguments: [], pairedStore: hubsStore,
                           identityStore: MemoryRelayIdentityStore(me.encoded()), makeRelayLink: { _ in relay },
                           lanProbe: { _ in calls.probes += 1; return calls.home }, watchRoutes: false, session: RefusingURLProtocol.session(),
                           hubFinder: Finder(calls: calls, hubs: hubs, blocked: blocked),
                           verifyLANIdentity: { url, routing in calls.verified.append((url, routing)); return calls.sameMac.contains(url.host ?? "") },
                           fetchLANCredential: { _ in calls.credentialAsks += 1; await fetchGate?(); return "pp_found" },
                           lanSecrets: secrets, discoveryInterval: interval)
        return Rig(app: app, calls: calls, pinned: pinned, secrets: secrets)
    }

    func testAPairedPhoneWithNoSavedAddressStartsOnTheRelay() throws {
        let r = try rig(hubs: [], sameMac: [])
        XCTAssertEqual(r.app.route, .relay)
    }

    /// Mutation: delete the `findHomeNetwork` call from `reselectRoute` (the exact original fault).
    func testItFindsItsMacOnTheWifiAndMovesToIt() async throws {
        let r = try rig(hubs: [hub("192.168.1.9")], sameMac: ["192.168.1.9"])
        await r.app.reselectRoute(force: true)
        XCTAssertEqual(r.app.route, .lan)
        XCTAssertTrue(r.app.hub is HTTPHubClient)
        XCTAssertEqual(r.calls.verified.first?.1, r.pinned, "identity is checked against the key pinned at pairing, not a name or address")
    }

    /// THE IDENTITY PIN. Mutation: adopt the first announcement without calling the verifier, or ignore its answer.
    func testADifferentMacAdvertisingTheSameServiceIsNeverAdoptedOrGivenAToken() async throws {
        let r = try rig(hubs: [hub("192.168.1.77", name: "Other")], sameMac: [])      // answers, but cannot prove it is ours
        await r.app.reselectRoute(force: true)
        XCTAssertFalse(r.calls.verified.isEmpty, "it must have been challenged")
        XCTAssertEqual(r.app.route, .relay)
        XCTAssertTrue(r.app.hub is RelayHubClient)
        XCTAssertEqual(r.calls.credentialAsks, 0)
        XCTAssertEqual(r.calls.probes, 0, "no request carrying a token goes to a machine that did not prove itself")
        XCTAssertNil(r.secrets.read("lan-credential:\(r.pinned)"))
    }

    /// Mutation: drop the id filter in `LANHome.candidates`. The other Mac would be contacted for nothing.
    func testAnnouncementsForAnotherMacAreNotEvenContacted() async throws {
        let r = try rig(hubs: [hub("192.168.1.77", id: "SOMEONE-ELSES-KEY"), hub("192.168.1.9", id: nil)], sameMac: ["192.168.1.9"])
        await r.app.reselectRoute(force: true)
        XCTAssertFalse(r.calls.verified.contains { $0.0.host == "192.168.1.77" })
        XCTAssertEqual(r.app.route, .lan)
    }

    /// Mutation: skip the re-verification of an already-found address (a recycled address would receive the token).
    func testIfTheAddressNowBelongsToAnotherMachineItIsAbandonedBeforeAnyTokenIsSent() async throws {
        let r = try rig(hubs: [hub("192.168.1.9")], sameMac: ["192.168.1.9"])
        await r.app.reselectRoute(force: true)
        XCTAssertEqual(r.app.route, .lan)
        let probesBefore = r.calls.probes
        r.calls.sameMac = []                                   // the router gave that address to something else
        await r.app.reselectRoute()
        XCTAssertEqual(r.app.route, .relay)
        XCTAssertEqual(r.calls.probes, probesBefore, "the token-carrying probe must not run against it")
    }

    // MARK: leaving, returning, flapping

    /// Mutation: remove the interval check. Marginal Wi-Fi would flip the route every 20 s and search every time.
    func testItDoesNotSearchAgainStraightAwayButDoesWhenTheAppComesBackToTheForeground() async throws {
        let r = try rig(hubs: [], sameMac: [])
        await r.app.reselectRoute(force: true)
        await r.app.reselectRoute()
        await r.app.reselectRoute()
        XCTAssertEqual(r.calls.searches, 1, "on the relay, searching is rate limited")
        await r.app.reselectRoute(force: true)
        XCTAssertEqual(r.calls.searches, 2, "launch / foreground always searches")
    }

    /// Mutation: ignore a failed probe (route stays .lan), or never clear the found address after one (no new search).
    /// `sameMac` is KEPT, so the Mac still proves itself: only the failed probe can send the phone back to the relay.
    func testLeavingTheHouseFallsBackToTheRelay() async throws {
        let r = try rig(hubs: [hub("192.168.1.9")], sameMac: ["192.168.1.9"], interval: 0)
        await r.app.reselectRoute(force: true)
        XCTAssertEqual(r.app.route, .lan)
        let searches = r.calls.searches
        r.calls.home = false                                   // the health probe stops answering; identity still would
        await r.app.reselectRoute()
        XCTAssertEqual(r.app.route, .relay)
        XCTAssertTrue(r.app.hub is RelayHubClient)
        XCTAssertNil(r.app.lanURLInUse, "the old address must not be kept")
        await r.app.reselectRoute()
        XCTAssertGreaterThan(r.calls.searches, searches, "the next pass looks again from scratch instead of reusing the old address")
    }

    /// Mutation: never clear the found address on failure. Coming back would then reuse it with NO new search.
    func testAfterLeavingItComesBackByFindingTheMacAgain() async throws {
        let r = try rig(hubs: [hub("192.168.1.9")], sameMac: ["192.168.1.9"], interval: 0)
        await r.app.reselectRoute(force: true)
        r.calls.home = false
        await r.app.reselectRoute()
        XCTAssertEqual(r.app.route, .relay)
        let searches = r.calls.searches
        r.calls.home = true
        await r.app.reselectRoute(force: true)
        XCTAssertEqual(r.app.route, .lan)
        XCTAssertGreaterThan(r.calls.searches, searches)
    }

    /// Mutation: describe the route from `settings.baseURL` alone (the screen read "Not connected" at home).
    func testTheScreensCanDescribeAFoundRoute() async throws {
        let r = try rig(hubs: [hub("192.168.1.9")], sameMac: ["192.168.1.9"])
        XCTAssertNil(r.app.settings.baseURL)
        await r.app.reselectRoute(force: true)
        XCTAssertEqual(r.app.currentRouteKind, .home, "the property both screens read")
    }

    /// Mutation: drop the `discovering` guard. The fetch SUSPENDS on a gate so both passes are genuinely inside it at
    /// once; without that the `foundLAN == nil` re-check hides the mutation.
    func testTwoOverlappingSearchesAskForOneCredential() async throws {
        // `entered` says "a pass is inside the fetch" (AsyncStream: one consumer, the test). `release` is an actor
        // that lets EVERY waiter out when opened, because under the mutation two passes wait at once and an
        // AsyncStream has a single consumer (the second would wait for ever, turning a red test into a hang).
        // No shared mutable state without isolation, so nothing here needs `@unchecked Sendable`.
        actor Release {
            private var isOpen = false
            private var waiters: [CheckedContinuation<Void, Never>] = []
            func wait() async {
                if isOpen { return }
                await withCheckedContinuation { waiters.append($0) }
            }
            func open() { isOpen = true; waiters.forEach { $0.resume() }; waiters = [] }
        }
        let (entered, enteredSignal) = AsyncStream<Void>.makeStream()
        let release = Release()
        let r = try rig(hubs: [hub("192.168.1.9")], sameMac: ["192.168.1.9"],
                        fetchGate: { enteredSignal.yield(); await release.wait() })
        defer { Task { await release.open() } }                        // a failed assertion must not strand a fetch
        let a = Task { await r.app.reselectRoute(force: true) }
        Task { await a.value; enteredSignal.finish() }                 // if pass one ends without ever fetching, stop waiting and fail below
        for await _ in entered { break }
        XCTAssertEqual(r.calls.credentialAsks, 1, "the first pass is inside the fetch")
        let b = Task { await r.app.reselectRoute(force: true) }
        try await Task.sleep(nanoseconds: 300_000_000)                 // give the second pass every chance to also fetch
        await release.open()
        await a.value; await b.value
        XCTAssertEqual(r.calls.credentialAsks, 1, "a second search while one is fetching must not fetch again")
        XCTAssertEqual(r.app.route, .lan)
    }

    // MARK: credential

    /// Mutation: ask for a new token on every discovery (each ask replaces the Mac's copy and costs a relay round trip).
    func testTheCredentialIsAskedForOnceAndRemembered() async throws {
        let secrets = MemorySecretStore()
        let r = try rig(hubs: [hub("192.168.1.9")], sameMac: ["192.168.1.9"], secrets: secrets)
        await r.app.reselectRoute(force: true)
        XCTAssertEqual(r.calls.credentialAsks, 1)
        XCTAssertEqual(secrets.read("lan-credential:\(r.pinned)"), "pp_found")
    }

    /// Mutation: keep a token the Mac refuses. The phone would be stuck on the relay for ever with a dead token.
    func testATokenTheMacRefusesIsForgottenSoANewOneIsAsked() async throws {
        let secrets = MemorySecretStore()
        let r = try rig(hubs: [hub("192.168.1.9")], sameMac: ["192.168.1.9"], secrets: secrets)
        try secrets.write("pp_stale", account: "lan-credential:\(r.pinned)")
        r.calls.home = false                                   // the Mac verifies, but the token-carrying health call fails
        await r.app.reselectRoute(force: true)
        XCTAssertEqual(r.app.route, .relay)
        XCTAssertNil(secrets.read("lan-credential:\(r.pinned)"))
    }

    // MARK: the identity challenge on the wire

    private func pubB64(_ k: Curve25519.Signing.PrivateKey) -> String { k.publicKey.rawRepresentation.base64EncodedString() }

    private func nonce(in req: URLRequest) -> String {
        URLComponents(url: req.url!, resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == "nonce" }?.value ?? ""
    }

    /// MUTATION: in `HubIdentityCheck.verifyOnNetwork` use a constant nonce. The pure `isValid` tests cannot see this:
    /// the nonce is GENERATED and SENT here, and a constant one lets a recorded answer be replayed for ever.
    func testEachChallengeSendsAFreshNonceAndAcceptsOnlyAnAnswerToIt() async throws {
        let key = Curve25519.Signing.PrivateKey()
        StubURLProtocol.reset()
        StubURLProtocol.handler = { req, _ in
            let n = self.nonce(in: req)
            let body = #"{"routing":"\#(self.pubB64(key))","sig":"\#(self.signed(by: key, nonce: n))"}"#
            return .init(200, body)
        }
        let base = URL(string: "http://192.168.1.9:8095")!
        let first = await HubIdentityCheck.verifyOnNetwork(base: base, expectedRouting: pubB64(key), session: StubURLProtocol.session())
        let second = await HubIdentityCheck.verifyOnNetwork(base: base, expectedRouting: pubB64(key), session: StubURLProtocol.session())
        XCTAssertTrue(first); XCTAssertTrue(second)
        let sent = StubURLProtocol.seen.map { nonce(in: $0.request) }
        XCTAssertEqual(sent.count, 2)
        XCTAssertFalse(sent[0].isEmpty)
        XCTAssertNotEqual(sent[0], sent[1], "a constant nonce would let one recorded answer be replayed for ever")
        XCTAssertEqual(StubURLProtocol.seen.first?.request.value(forHTTPHeaderField: "Authorization"), nil, "no credential goes with the challenge")
    }

    /// MUTATION: accept any well-formed answer (a replayed one for an old nonce, or one from a different key).
    func testAStaleOrForeignAnswerIsRefusedOnTheWire() async throws {
        let key = Curve25519.Signing.PrivateKey(), other = Curve25519.Signing.PrivateKey()
        let base = URL(string: "http://192.168.1.9:8095")!
        StubURLProtocol.reset()
        let stale = #"{"routing":"\#(pubB64(key))","sig":"\#(signed(by: key, nonce: "an-older-nonce"))"}"#
        StubURLProtocol.handler = { _, _ in .init(200, stale) }
        let replayed = await HubIdentityCheck.verifyOnNetwork(base: base, expectedRouting: pubB64(key), session: StubURLProtocol.session())
        XCTAssertFalse(replayed)
        StubURLProtocol.handler = { req, _ in
            .init(200, #"{"routing":"\#(self.pubB64(other))","sig":"\#(self.signed(by: other, nonce: self.nonce(in: req)))"}"#)
        }
        let foreign = await HubIdentityCheck.verifyOnNetwork(base: base, expectedRouting: pubB64(key), session: StubURLProtocol.session())
        XCTAssertFalse(foreign, "a different Mac answering correctly is still not the paired one")
        StubURLProtocol.handler = { _, _ in .init(404, "{}") }
        let old = await HubIdentityCheck.verifyOnNetwork(base: base, expectedRouting: pubB64(key), session: StubURLProtocol.session())
        XCTAssertFalse(old, "a hub that does not have the route proves nothing")
    }

    // MARK: the camera message

    /// THE INTENT, kept: what a customer reads about their camera describes the CAMERA or the CONNECTION, and never
    /// guesses where the customer is standing. The app once blamed their location for something that was really about
    /// the route.
    ///
    /// WHAT CHANGED, and why this no longer expects "the relay cannot carry video". Since `f55f9c1` the relay DOES
    /// carry camera pictures (about two a second), so that sentence would now be false. The old version of this test
    /// asserted it, by calling `liveFrames` on a relay that was never started and expecting an immediate refusal.
    /// With pictures arriving on a topic, "no picture yet" is a wait, not a refusal, and that call hung for ever.
    /// This version drives a relay that is up and checks the two refusals the relay path can still produce.
    ///
    /// Mutations that turn this red: (1) put "You're away from home" (or "same Wi-Fi") into either default sentence in
    /// `RelayHubClient.liveFrames`; (2) restore "Live video can't travel through PrinterPilot's relay" there.
    func testTheCameraMessageDescribesTheConnectionNotTheLocation() async throws {
        let me = RelayIdentity()
        let relay = FakeRelay()
        let transport = RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: relay, config: .fast())
        await transport.start()
        let up = await transport.waitUntilConnected(timeout: 3)
        XCTAssertTrue(up)
        let client = RelayHubClient(transport: transport)

        func words(_ error: Error) -> String {
            guard case let HubError.cameraUnavailable(reason, fix) = error else { return "NOT A CAMERA REFUSAL: \(error)" }
            XCTAssertFalse(reason.isEmpty, "a refusal with no reason leaves a blank screen")
            XCTAssertFalse(fix.isEmpty, "a refusal must say what to do")
            return (reason + " " + fix).lowercased()
        }
        // Guessing where the customer is, or claiming a limit the relay no longer has.
        let forbidden = ["away from", "at home", "wi-fi", "wifi", "same network", "out of the house",
                         "can't travel", "cannot carry", "can't carry", "yet"]
        func assertDescribesTheConnection(_ m: String, _ what: String) {
            XCTAssertFalse(m.hasPrefix("not a camera refusal"), m)
            for f in forbidden { XCTAssertFalse(m.contains(f), "\(what) says \"\(f)\": \(m)") }
        }

        // 1. A path that names no camera: refused at once, in words.
        var bad = client.liveFrames(urlString: "/v1/cameras/c1/snapshot").makeAsyncIterator()
        do { _ = try await bad.next(); XCTFail("an address with no camera in it must be refused") }
        catch { assertDescribesTheConnection(words(error), "the unreadable-address refusal") }

        // 2. The hub reports a problem but gives no words of its own: the app's defaults are what the customer reads.
        var silent = client.liveFrames(urlString: "/v1/cameras/c1/live").makeAsyncIterator()
        let pump = Task {
            try? await Task.sleep(nanoseconds: 200_000_000)
            relay.pushEvent(topic: "camera:c1", body: ["problem": [String: String]()])
        }
        do { _ = try await silent.next(); XCTFail("a problem must surface as a refusal") }
        catch { assertDescribesTheConnection(words(error), "the default camera-problem refusal") }
        pump.cancel()
        await transport.stop()
    }

    // MARK: a saved address the platform refuses — the camera regression

    /// THE REGRESSION, pinned. The user's phone held a Tailscale address in Settings and every camera frame he ever saw
    /// arrived over it. Narrowing ATS made iOS refuse that address locally (`-1022`, no packet sent), so the phone fell to
    /// the relay, which cannot carry video. The come-home search was gated on having NO saved address, so the fix shipped for
    /// this very problem could never run on the one phone that had it.
    ///
    /// Mutation that turns this red: restore `if !usingSavedLANAddress` to mean "an address is present" rather than
    /// "a usable address is present" — i.e. drop the `CleartextReach` check from `loadableSavedLAN`.
    func testASavedAddressThePlatformWillNeverLoadStillSearchesForTheMacAtHome() async throws {
        // `sameMac` is the IP only, so the Mac is adopted at the address its TXT record advertises. Naming
        // `Mac.local` too makes the adopted URL an mDNS name that nothing in the simulator resolves, and the push
        // registration that follows then spends 15 s timing out for no benefit to what this test pins.
        let r = try rig(hubs: [hub("192.168.50.21")], sameMac: ["192.168.50.21"],
                        savedAddress: "100.64.10.20:8095")
        await r.app.reselectRoute(force: true)
        XCTAssertEqual(r.calls.searches, 1, "a refused address is a shut door; the phone must look for its Mac")
        XCTAssertEqual(r.app.route, .lan, "and having found it, use it — this is what restores live video")
    }

    /// The other side of the same line, so the fix cannot be "always search". A saved address the app CAN load is
    /// still trusted and must not trigger a Bonjour sweep on every route check.
    func testASavedAddressThePlatformAllowsIsUsedWithoutSearching() async throws {
        let r = try rig(hubs: [hub("192.168.50.21")], sameMac: ["192.168.50.21"],
                        savedAddress: "192.168.50.50:8095")
        await r.app.reselectRoute(force: true)
        XCTAssertEqual(r.calls.searches, 0, "nothing was wrong with the saved address, so nothing should be searched")
    }

    /// A refused saved address must not be handed to the hub client either, or the probe keeps failing against the
    /// dead door and the found Mac is never used. Mutation: leave `lanEndpoint` preferring `settings` unconditionally.
    func testTheRefusedAddressIsNotTheOneTheAppTalksTo() async throws {
        let r = try rig(hubs: [hub("192.168.50.21")], sameMac: ["192.168.50.21"],
                        savedAddress: "my-mac-1.example-tailnet.ts.net:8095")
        await r.app.reselectRoute(force: true)
        XCTAssertEqual(r.app.route, .lan)
        XCTAssertFalse(r.calls.verified.isEmpty, "the found Mac must be identity-checked before it is adopted")
    }

    // MARK: the refusal the customer can act on

    /// Mutation: drop `localNetworkDenied = search.blocked` from `findHomeNetwork`. The finder has always detected
    /// this and the answer was thrown away, which is a guard that cannot report its own failure.
    func testADeniedLocalNetworkPermissionIsReportedAndNotSwallowed() async throws {
        let r = try rig(hubs: [], sameMac: [], blocked: true)
        XCTAssertFalse(r.app.localNetworkDenied, "nothing has searched yet")
        await r.app.reselectRoute(force: true)
        XCTAssertTrue(r.app.localNetworkDenied, "the customer must be told the one thing they can change")
        XCTAssertTrue(HubRouting.failureHint(route: r.app.route, relayPaired: true, relayProblem: nil,
                                            localNetworkDenied: r.app.localNetworkDenied)
            .contains("Local Network"), "and it must reach the sentence the screen shows")
    }

    /// A search that simply found nothing is NOT a denied permission, so the phone must not tell the customer to go
    /// and turn on a switch that is already on.
    func testFindingNothingIsNotReportedAsADeniedPermission() async throws {
        let r = try rig(hubs: [], sameMac: [], blocked: false)
        await r.app.reselectRoute(force: true)
        XCTAssertFalse(r.app.localNetworkDenied)
    }

    // MARK: a phone with a refused saved address and NO pairing — the loop that kept it off the relay for ever

    /// THE CLOSED LOOP. Settings holds an address ATS refuses and the phone has never paired through the relay.
    /// `reselectRoute` and `findHomeNetwork` both returned at once without a pairing, and enrolment needs a working
    /// home-network door, so nothing ever searched, nothing ever paired, and away from the house there was no route
    /// at all. `0555397` fixed the search only for a phone that was ALREADY paired.
    private struct Bare {
        var app: AppModel; var calls: Calls; var mac: FakeRelay; var secrets: MemorySecretStore
        var settings: HubSettings; var pairedStore: SecretPairedHubStore
    }

    private func bare(hubs: [DiscoveredHub], sameMac: Set<String>, home: Bool = true, watch: Bool = false,
                      savedAddress: String = "100.64.10.20:8095") throws -> Bare {
        StubURLProtocol.reset()
        let mac = FakeRelay(); mac.pairingSecret = "one-time"
        let payload = #"{"v":1,"relay":"https://relay.test","hub":"\#(mac.hub.routingPublicKeyB64)","box":"\#(mac.hub.boxPublicKeyB64)","secret":"one-time"}"#
        StubURLProtocol.handler = { req, _ in
            req.url?.path == "/v1/relay/pairing" ? .init(200, payload) : .init(404)
        }
        let calls = Calls(); calls.sameMac = sameMac; calls.home = home
        let secrets = MemorySecretStore()
        let s = HubSettings(defaults: UserDefaults(suiteName: "pp-bare-\(UUID().uuidString)")!, secrets: MemorySecretStore())
        try s.connect(address: savedAddress, token: "pp_saved", hubName: "Home Mac")
        let store = SecretPairedHubStore(secrets: MemorySecretStore())
        let app = AppModel(settings: s, arguments: [], pairedStore: store,
                           identityStore: MemoryRelayIdentityStore(), makeRelayLink: { _ in mac },
                           lanProbe: { _ in calls.probes += 1; return calls.home }, watchRoutes: watch,
                           pushDefaults: UserDefaults(suiteName: "pp-bare-p-\(UUID().uuidString)")!,
                           session: StubURLProtocol.session(), routeCheckSeconds: 0.05,
                           hubFinder: Finder(calls: calls, hubs: hubs),
                           verifyLANIdentity: { url, routing in calls.verified.append((url, routing)); return calls.sameMac.contains(url.host ?? "") },
                           fetchLANCredential: { _ in calls.credentialAsks += 1; return "pp_found" },
                           lanSecrets: secrets, discoveryInterval: 60)
        return Bare(app: app, calls: calls, mac: mac, secrets: secrets, settings: s, pairedStore: store)
    }

    private func enrolRequests() -> [(request: URLRequest, body: Data?)] {
        StubURLProtocol.seen.filter { $0.request.url?.path == "/v1/relay/pairing" }
    }

    /// Mutation: delete `await self?.findMacToEnrolWith(force: first)` from `startRouteWatch`. Drives the real LOOP, so a
    /// working method nothing calls cannot pass. Red message: "the unpaired phone never got a relay pairing".
    func testTheWatchLoopPairsAPhoneWhoseSavedAddressIsRefused() async throws {
        let r = try bare(hubs: [hub("127.0.0.1", id: "KEY")], sameMac: ["127.0.0.1"], watch: true)
        XCTAssertFalse(r.app.relayPaired)
        for _ in 0..<100 where !r.app.relayPaired { try await Task.sleep(nanoseconds: 100_000_000) }
        XCTAssertTrue(r.app.relayPaired, "the unpaired phone never got a relay pairing")
    }

    /// Mutation: have `enrollThroughRelayIfNeeded` use `settings.baseURL` again. Red message: "enrolment went to the
    /// refused address".
    func testEnrolmentGoesToTheMacThePhoneFoundAndNotTheRefusedAddress() async throws {
        let r = try bare(hubs: [hub("127.0.0.1", id: "KEY")], sameMac: ["127.0.0.1"])
        await r.app.findMacToEnrolWith(force: true)
        XCTAssertEqual(r.app.route, .lan, "a found Mac is a home-network door")
        await r.app.enrollThroughRelayIfNeeded()
        XCTAssertTrue(r.app.relayPaired)
        let sent = enrolRequests()
        XCTAssertEqual(sent.count, 1)
        XCTAssertFalse(sent.contains { $0.request.url?.host == "100.64.10.20" }, "enrolment went to the refused address")
        XCTAssertEqual(sent.first?.request.url?.host, "127.0.0.1")
        XCTAssertEqual(sent.first?.request.value(forHTTPHeaderField: "Authorization"), "Bearer pp_saved",
                       "the token the phone already holds is what opens the door; nothing is typed")
    }

    /// The pairing it obtains is pinned to the REAL key from then on: the next pass verifies the found address against
    /// THAT, not against what was announced. Mutation: skip `reselectRoute`'s re-verification of a found address.
    func testOnceEnrolledTheFoundAddressIsVerifiedAgainstThePinnedKey() async throws {
        let r = try bare(hubs: [hub("127.0.0.1", id: "KEY")], sameMac: ["127.0.0.1"])
        await r.app.findMacToEnrolWith(force: true)
        await r.app.enrollThroughRelayIfNeeded()
        r.calls.verified.removeAll()
        await r.app.reselectRoute(force: true)
        XCTAssertEqual(r.calls.verified.first?.1, r.mac.hub.routingPublicKeyB64)
    }

    /// Mutation: drop the `verifyLANIdentity` guard in `findMacToEnrolWith`. Red: "a machine that could not prove its
    /// key was sent the token".
    func testAMachineThatCannotProveTheKeyItAnnouncesIsNeverSentTheToken() async throws {
        let r = try bare(hubs: [hub("127.0.0.1", id: "KEY")], sameMac: [])
        await r.app.findMacToEnrolWith(force: true)
        await r.app.enrollThroughRelayIfNeeded()
        XCTAssertFalse(r.calls.verified.isEmpty, "it must have been challenged")
        XCTAssertEqual(r.calls.probes, 0, "a machine that could not prove its key was sent the token")
        XCTAssertTrue(enrolRequests().isEmpty)
        XCTAssertFalse(r.app.relayPaired)
    }

    /// Mutation: replace `guard let announced = found.hubId else { continue }` with `let announced = found.hubId ?? ""`.
    func testAMacThatAnnouncesNoKeyIsNotOfferedTheToken() async throws {
        let r = try bare(hubs: [hub("127.0.0.1", id: nil)], sameMac: ["127.0.0.1"])
        await r.app.findMacToEnrolWith(force: true)
        XCTAssertTrue(r.calls.verified.isEmpty)
        XCTAssertEqual(r.calls.probes, 0)
        XCTAssertNil(r.app.route)
    }

    /// A Mac that proves its key but refuses the token (someone else's PrinterPilot) is not adopted.
    /// Mutation: ignore the probe's answer (`== true`).
    func testAMacThatRefusesTheTokenIsNotAdopted() async throws {
        let r = try bare(hubs: [hub("127.0.0.1", id: "KEY")], sameMac: ["127.0.0.1"], home: false)
        await r.app.findMacToEnrolWith(force: true)
        XCTAssertNil(r.app.route)
        XCTAssertFalse(r.app.relayPaired)
        XCTAssertTrue(enrolRequests().isEmpty)
    }

    /// The other side of the line, so this cannot become "always search": a saved address iOS WILL load is trusted.
    /// Mutation: drop `savedAddressRefused` from the guard of `findMacToEnrolWith`.
    func testAPhoneWhoseSavedAddressWorksDoesNotSearchForAnotherMac() async throws {
        let r = try bare(hubs: [hub("127.0.0.1", id: "KEY")], sameMac: ["127.0.0.1"], savedAddress: "192.168.50.50:8095")
        await r.app.findMacToEnrolWith(force: true)
        XCTAssertEqual(r.calls.searches, 0)
    }

    /// Mutation: delete `connectedKey = Self.connectionKey(settings)` from `replaceRefusedSavedAddressWithTheFoundOne`.
    /// `settingsChanged` would then read the new address as a different Mac and DROP the pairing just obtained.
    /// Red: "replacing the address dropped the pairing".
    func testTheRefusedAddressIsReplacedByTheWorkingOneWithoutLosingThePairing() async throws {
        let r = try bare(hubs: [hub("127.0.0.1", id: "KEY", name: "Mac")], sameMac: ["Mac.local", "mac.local", "127.0.0.1"])
        await r.app.findMacToEnrolWith(force: true)
        await r.app.enrollThroughRelayIfNeeded()
        XCTAssertTrue(r.app.relayPaired)
        XCTAssertEqual(r.settings.address, "mac.local:8095",
                       "a refused address left in Settings is shown to the customer as a problem")
        XCTAssertEqual(r.settings.token, "pp_saved")
        XCTAssertEqual(r.settings.hubName, "Home Mac")
        XCTAssertFalse(r.app.savedAddressRefused)
        r.app.settingsChanged()
        XCTAssertTrue(r.app.relayPaired, "replacing the address dropped the pairing")
    }

    /// Only a stable `.local` name is saved; a numeric address is the router's to reassign. Mutation: drop the
    /// `.local` suffix guard in `replaceRefusedSavedAddressWithTheFoundOne`.
    func testANumericAddressIsNeverSavedOverTheRefusedOne() async throws {
        let r = try bare(hubs: [hub("127.0.0.1", id: "KEY")], sameMac: ["127.0.0.1"])
        await r.app.findMacToEnrolWith(force: true)
        await r.app.enrollThroughRelayIfNeeded()
        XCTAssertTrue(r.app.relayPaired)
        XCTAssertEqual(r.settings.address, "100.64.10.20:8095", "a numeric address would go stale; the search covers it")
    }

    // MARK: a saved address that STOPS working is searched for again

    /// A paired phone whose saved `.local` name has gone stale used to sit on the relay at home for ever: the search
    /// only ran when no usable address was saved. Mutation: change `savedLANFailing = !ok` in `reselectRoute` to
    /// `savedLANFailing = false`. Red: "a saved address that stopped answering was never searched around".
    func testASavedAddressThatStopsAnsweringTriggersASearchForTheMac() async throws {
        let r = try rig(hubs: [hub("192.168.50.21")], sameMac: ["192.168.50.21"], savedAddress: "192.168.50.50:8095")
        r.calls.home = false
        await r.app.reselectRoute(force: true)
        XCTAssertEqual(r.app.route, .relay)
        XCTAssertEqual(r.calls.searches, 0, "a saved address that has not failed yet is trusted without a search")
        r.calls.home = true
        await r.app.reselectRoute(force: true)
        XCTAssertEqual(r.calls.searches, 1, "a saved address that stopped answering was never searched around")
        XCTAssertEqual(r.app.route, .lan)
        XCTAssertEqual(r.app.lanURLInUse?.host, "192.168.50.21", "the Mac it found, not the dead saved address")
    }

    /// Not chatty: a failing saved address is searched for at most once per discovery interval, however many watch
    /// cycles pass. Mutation: remove the `lastDiscovery` interval check in `findHomeNetwork`.
    func testAFailingSavedAddressIsNotSearchedForOnEveryCycle() async throws {
        let r = try rig(hubs: [], sameMac: [], savedAddress: "192.168.50.50:8095")
        r.calls.home = false
        await r.app.reselectRoute(force: true)       // marks the saved address as failing; no search yet
        await r.app.reselectRoute()                  // first search
        await r.app.reselectRoute()
        await r.app.reselectRoute()
        XCTAssertEqual(r.calls.searches, 1, "one search per interval, not one per cycle")
    }

    /// And it comes back: once the saved address answers again it is used, with no further search.
    func testASavedAddressThatAnswersAgainIsUsedAgain() async throws {
        let r = try rig(hubs: [], sameMac: [], savedAddress: "192.168.50.50:8095")
        r.calls.home = false
        await r.app.reselectRoute(force: true)
        XCTAssertEqual(r.app.route, .relay)
        r.calls.home = true
        await r.app.reselectRoute(force: true)
        XCTAssertEqual(r.app.route, .lan)
        XCTAssertEqual(r.app.lanURLInUse?.host, "192.168.50.50")
    }
}
