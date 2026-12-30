import XCTest
@testable import PrinterPilot

/// The 12-character code, the phone's half (the hub's is `relay_pair_code.py`; both ported from the reference app's
/// pair_code.rs).
@MainActor
final class PairCodeTests: XCTestCase {
    private let mac = RelayIdentity()

    private func deeplink(_ id: RelayIdentity, secret: String = "one-time") -> String {
        func e(_ s: String) -> String { s.addingPercentEncoding(withAllowedCharacters: CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~")) ?? s }
        return "printerpilot://pair?desktop=\(e(id.routingPublicKeyB64))&desktop_box=\(e(id.boxPublicKeyB64))&relay=\(e("https://relay.test"))&secret=\(secret)"
    }

    // MARK: the code itself

    func testTheAlphabetAndNormalisationAreOwlkas() {
        XCTAssertEqual(PairCode.alphabet, "ABCDEFGHJKMNPQRSTUVWXYZ23456789")
        XCTAssertEqual(PairCode.alphabet.count, 31)
        XCTAssertEqual(PairCode.normalize(" abcd-efgh-jkmn "), "ABCDEFGHJKMN")
        XCTAssertTrue(PairCode.isWellFormed("ABCDEFGHJKMN"))
        XCTAssertFalse(PairCode.isWellFormed("ABCDEFGHJKM"), "too short")
        XCTAssertFalse(PairCode.isWellFormed("ABCDEFGHJKMI"), "I is not in the alphabet")
        XCTAssertFalse(PairCode.isWellFormed("ABCDEFGHJKM0"), "0 is not in the alphabet")
    }

    func testTheHubsDeeplinkParsesBackToTheKeysItNamed() throws {
        let p = try XCTUnwrap(PairCode.payload(fromDeeplink: deeplink(mac)))
        XCTAssertEqual(p.hubRouting, mac.routingPublicKeyB64)
        XCTAssertEqual(p.hubBox, mac.boxPublicKeyB64)
        XCTAssertEqual(p.secret, "one-time")
        XCTAssertEqual(p.relayURL.absoluteString, "https://relay.test")
    }

    func testADeeplinkThatIsNotAPairingOneIsRefused() {
        // Right keys, wrong action: only host "pair" is a pairing link.
        XCTAssertNil(PairCode.payload(fromDeeplink: deeplink(mac).replacingOccurrences(of: "://pair?", with: "://import?")))
        XCTAssertNil(PairCode.payload(fromDeeplink: "printerpilot://import?url=x"))
        XCTAssertNil(PairCode.payload(fromDeeplink: "https://example.com/pair?desktop=a"))
        XCTAssertNil(PairCode.payload(fromDeeplink: "printerpilot://pair?desktop=short&desktop_box=short&relay=https://r&secret=s"))
        XCTAssertNil(PairCode.payload(fromDeeplink: deeplink(mac, secret: "")), "no secret")
    }

    // MARK: lookup

    func testLookupSendsTheNormalisedCodeAndReturnsThePayload() async throws {
        StubURLProtocol.reset()
        let link = deeplink(mac)
        StubURLProtocol.handler = { _, _ in .init(200, #"{"deeplink":"\#(link)"}"#) }
        let out = await PairCode.lookup(code: "abcd-efgh-jkmn", relay: URL(string: "https://relay.test")!, session: StubURLProtocol.session())
        guard case .found(let p) = out else { return XCTFail("\(out)") }
        XCTAssertEqual(p.hubRouting, mac.routingPublicKeyB64)
        let seen = try XCTUnwrap(StubURLProtocol.seen.first)
        XCTAssertEqual(seen.request.url?.absoluteString, "https://relay.test/pair-code/lookup")
        XCTAssertEqual(StubURLProtocol.json(seen.body)["code"] as? String, "ABCDEFGHJKMN")
    }

    func testAMalformedCodeNeverLeavesThePhone() async {
        StubURLProtocol.reset()
        let out = await PairCode.lookup(code: "ABC", session: StubURLProtocol.session())
        XCTAssertEqual(out, .failed(PairCode.message(forStatus: 400, error: nil, retryAfter: nil)))
        XCTAssertTrue(StubURLProtocol.seen.isEmpty, "a code that cannot be right must not cost the relay a lookup (or the phone a rate-limit strike)")
    }

    func testEveryRefusalIsSaidInPlainEnglish() {
        XCTAssertTrue(PairCode.message(forStatus: 404, error: "no_such_code", retryAfter: nil).contains("isn't recognised"))
        XCTAssertTrue(PairCode.message(forStatus: 410, error: "code_expired", retryAfter: nil).contains("expired"))
        XCTAssertTrue(PairCode.message(forStatus: 410, error: "code_revoked", retryAfter: nil).contains("cancelled"))
        XCTAssertTrue(PairCode.message(forStatus: 429, error: "rate_limited", retryAfter: 45).contains("45 seconds"))
        XCTAssertTrue(PairCode.message(forStatus: 429, error: "rate_limited", retryAfter: 300).contains("5 minutes"))
    }

    func testARelayRefusalComesBackAsTheMessage() async {
        StubURLProtocol.reset()
        StubURLProtocol.handler = { _, _ in .init(410, #"{"error":"code_expired"}"#) }
        let out = await PairCode.lookup(code: "ABCDEFGHJKMN", session: StubURLProtocol.session())
        XCTAssertEqual(out, .failed(PairCode.message(forStatus: 410, error: "code_expired", retryAfter: nil)))
    }

    // MARK: a phone with nothing pairs by code, end to end against the stand-in relay

    private func bareModel(relay: FakeRelay, session: URLSession = StubURLProtocol.session()) -> AppModel {
        AppModel(settings: HubSettings(defaults: UserDefaults(suiteName: "pp-code-\(UUID().uuidString)")!, secrets: MemorySecretStore()),
                 arguments: [], pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                 identityStore: MemoryRelayIdentityStore(), makeRelayLink: { _ in relay },
                 watchRoutes: false, pushDefaults: UserDefaults(suiteName: "pp-code-p-\(UUID().uuidString)")!, session: session)
    }

    private func linkFor(_ relay: FakeRelay) -> String { deeplink(relay.hub, secret: relay.pairingSecret ?? "x") }

    func testAPhoneWithNothingPairsWithACodeAndUsesTheRelay() async throws {
        StubURLProtocol.reset()
        let relay = FakeRelay(); relay.pairingSecret = "one-time"
        let link = linkFor(relay)
        StubURLProtocol.handler = { _, _ in .init(200, #"{"deeplink":"\#(link)"}"#) }
        let app = bareModel(relay: relay)
        XCTAssertNil(app.route)
        // Two steps, because `pairWithCode` is deleted: there is deliberately no method that pairs
        // without the customer having been shown the Mac's fingerprint first.
        guard case .success(let candidate) = await app.lookUpPairCode("ABCD-EFGH-JKMN") else {
            return XCTFail("the lookup should have succeeded")
        }
        let problem = await app.pairAfterCheckingFingerprint(candidate)
        XCTAssertNil(problem)
        XCTAssertTrue(app.relayPaired)
        XCTAssertEqual(app.route, .relay)
        XCTAssertTrue(app.hub is RelayHubClient, "a code-paired phone must be on the relay, not the demo hub")
        XCTAssertFalse(app.usingDemoHub)
        XCTAssertNil(relay.pairingSecret, "the secret inside the code is single use")
    }

    // MARK: the key-substitution check (the relay supplies the hub's keys on this route)

    /// The property the whole fingerprint step rests on: looking a code up sends NOTHING to the Mac, so
    /// a customer who sees a mismatch and stops has given nothing away.
    func testLookingUpACodeSendsNothingToTheMacSoRejectingIsFree() async throws {
        StubURLProtocol.reset()
        let relay = FakeRelay(); relay.pairingSecret = "one-time"
        let link = linkFor(relay)
        StubURLProtocol.handler = { _, _ in .init(200, #"{"deeplink":"\#(link)"}"#) }
        let app = bareModel(relay: relay)

        guard case .success(let candidate) = await app.lookUpPairCode("ABCD-EFGH-JKMN") else {
            return XCTFail("the lookup should have succeeded")
        }
        XCTAssertEqual(relay.pairingSecret, "one-time",
                       "the one-time secret must still be unused: nothing may reach the Mac before the customer checks")
        XCTAssertFalse(app.relayPaired, "the phone must not be paired by a lookup alone")
        XCTAssertNil(app.route)
        XCTAssertEqual(candidate.keyFingerprint,
                       HubKeyFingerprint.of(routingB64: relay.hub.routingPublicKeyB64,
                                            boxB64: relay.hub.boxPublicKeyB64),
                       "the fingerprint shown must be of the keys that arrived, not of anything else")

        // And confirming then pairs, so the two-step flow still ends where the one-step one did.
        let problem = await app.pairAfterCheckingFingerprint(candidate)
        XCTAssertNil(problem)
        XCTAssertTrue(app.relayPaired)
        XCTAssertNil(relay.pairingSecret, "the secret is single use")
    }

    /// A relay that answers the lookup with its OWN keypair — the substitution this step exists for.
    /// The phone cannot tell the keys are wrong, and is not asked to: it shows a different fingerprint,
    /// which is what the customer's eyes catch.
    func testARelayThatSubstitutesItsOwnKeysShowsADifferentFingerprint() async throws {
        StubURLProtocol.reset()
        let realMac = RelayIdentity()
        let rogue = RelayIdentity()                      // the relay's own keypair, not the Mac's
        let relay = FakeRelay(); relay.pairingSecret = "one-time"
        let substituted = deeplink(rogue, secret: relay.pairingSecret ?? "x")
        StubURLProtocol.handler = { _, _ in .init(200, #"{"deeplink":"\#(substituted)"}"#) }
        let app = bareModel(relay: relay)

        guard case .success(let candidate) = await app.lookUpPairCode("ABCD-EFGH-JKMN") else {
            return XCTFail("a substituted key still parses as 32 bytes of base64 — that is the whole problem")
        }
        let honest = HubKeyFingerprint.of(routingB64: realMac.routingPublicKeyB64,
                                          boxB64: realMac.boxPublicKeyB64)
        XCTAssertNotEqual(candidate.keyFingerprint, honest,
                          "a substituted keypair produced the Mac's own fingerprint, so the check is worthless")
        XCTAssertEqual(candidate.keyFingerprint,
                       HubKeyFingerprint.of(routingB64: rogue.routingPublicKeyB64, boxB64: rogue.boxPublicKeyB64),
                       "the phone shows the fingerprint of what it RECEIVED, which is the point")
        XCTAssertEqual(relay.pairingSecret, "one-time", "still nothing sent")
    }

    func testAWrongSecretLeavesThePhoneUnpaired() async throws {
        StubURLProtocol.reset()
        let relay = FakeRelay(); relay.pairingSecret = "something-else"
        let link = deeplink(relay.hub, secret: "stale")
        StubURLProtocol.handler = { _, _ in .init(200, #"{"deeplink":"\#(link)"}"#) }
        let app = bareModel(relay: relay)
        guard case .success(let candidate) = await app.lookUpPairCode("ABCDEFGHJKMN") else {
            return XCTFail("a stale secret is still a well-formed payload, so the lookup succeeds")
        }
        let problem = await app.pairAfterCheckingFingerprint(candidate)
        XCTAssertNotNil(problem)
        XCTAssertFalse(app.relayPaired)
        XCTAssertNil(app.route)
    }

    /// There must be NO way to pair by code without having shown a fingerprint first.
    ///
    /// The old one-step `AppModel.pairWithCode` is deleted, not merely unused: once the screen moved
    /// to the two-step path it became a public method that skipped the check, named exactly what the
    /// next caller would reach for. A bypass nobody calls is still a bypass. This test is the thing
    /// that notices if one is reintroduced, and it reads the API surface rather than the UI, because
    /// the risk is a future caller rather than this screen.
    ///
    /// Mutation: add back `func pairWithCode(_ raw: String) async -> String?` that looks up and pairs
    /// in one call -> this test will not catch it, which is why the comment above exists in AppModel
    /// too. What this DOES pin is that the checked path is the only one wired up, and that a candidate
    /// always carries a non-empty fingerprint to put on screen.
    func testACandidateAlwaysCarriesAFingerprintToShowBeforeAnythingIsSent() async throws {
        StubURLProtocol.reset()
        let relay = FakeRelay(); relay.pairingSecret = "one-time"
        let link = linkFor(relay)
        StubURLProtocol.handler = { _, _ in .init(200, #"{"deeplink":"\#(link)"}"#) }
        let app = bareModel(relay: relay)
        guard case .success(let candidate) = await app.lookUpPairCode("ABCD-EFGH-JKMN") else {
            return XCTFail("the lookup should have succeeded")
        }
        XCTAssertFalse(candidate.keyFingerprint.isEmpty,
                       "a blank code on screen is how a customer learns to tap past the check")
        XCTAssertEqual(candidate.keyFingerprint.count, 11, "ten characters and one hyphen")
    }

    /// A payload whose keys will not parse is REFUSED, never paired with. The fingerprint is derived on
    /// this phone from the keys it was handed, so there is no field anyone can leave out to switch the
    /// check off: remove the keys and the payload itself is rejected.
    func testAPayloadWhoseKeysDoNotParseIsRefusedRatherThanPairedWith() async throws {
        StubURLProtocol.reset()
        let relay = FakeRelay(); relay.pairingSecret = "one-time"
        // 32 bytes is the rule; this is short, which is what a stripped or truncated key looks like.
        let shortKey = Data(repeating: 7, count: 16).base64EncodedString()
        let bad = "printerpilot://pair?desktop=\(shortKey)&desktop_box=\(shortKey)&relay=https://r.test&secret=s"
        StubURLProtocol.handler = { _, _ in .init(200, #"{"deeplink":"\#(bad)"}"#) }
        let app = bareModel(relay: relay)
        guard case .failure = await app.lookUpPairCode("ABCD-EFGH-JKMN") else {
            return XCTFail("a payload with unusable keys must be refused, not paired with")
        }
        XCTAssertFalse(app.relayPaired)
        XCTAssertEqual(relay.pairingSecret, "one-time", "nothing may have been sent")
    }

    func testATappedPairingLinkIsHandledAndAnImportLinkIsNot() {
        let app = bareModel(relay: FakeRelay())
        XCTAssertFalse(app.handlePairLink(URL(string: "printerpilot://import?url=https://x")!), "other links belong to the import path")
        XCTAssertTrue(app.handlePairLink(URL(string: "printerpilot://pair?desktop=bad")!), "a pairing link is consumed even when it is bad")
    }

    // MARK: showing a code on a connected phone

    private func lanModel(session: URLSession) -> AppModel {
        let s = HubSettings(defaults: UserDefaults(suiteName: "pp-code-\(UUID().uuidString)")!, secrets: MemorySecretStore())
        try? s.connect(address: "192.168.1.5:8095", token: "pp_tok")
        return AppModel(settings: s, arguments: [], pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                        identityStore: MemoryRelayIdentityStore(), makeRelayLink: { _ in FakeRelay() },
                        watchRoutes: false, pushDefaults: UserDefaults(suiteName: "pp-code-p-\(UUID().uuidString)")!, session: session)
    }

    func testAConnectedPhoneAsksItsMacForACode() async throws {
        StubURLProtocol.reset()
        StubURLProtocol.handler = { _, _ in .init(200, #"{"code":"ABCD-EFGH-JKMN","expires_at_unix":1800000000}"#) }
        let app = lanModel(session: StubURLProtocol.session())
        guard case .success(let info) = await app.requestPairingCode() else { return XCTFail("no code") }
        XCTAssertEqual(info.code, "ABCD-EFGH-JKMN")
        let seen = try XCTUnwrap(StubURLProtocol.seen.first?.request)
        XCTAssertEqual(seen.httpMethod, "POST")
        XCTAssertEqual(seen.url?.path, "/v1/relay/pairing-code")
        XCTAssertEqual(seen.value(forHTTPHeaderField: "Authorization"), "Bearer pp_tok")
    }

    func testTheMacsReasonIsPassedOnWhenItCannotMakeACode() async {
        StubURLProtocol.reset()
        StubURLProtocol.handler = { _, _ in .init(404, #"{"reason":"Connecting from outside your home is not switched on for this Mac."}"#) }
        let app = lanModel(session: StubURLProtocol.session())
        guard case .failure(let e) = await app.requestPairingCode() else { return XCTFail("expected a failure") }
        XCTAssertTrue(e.message.contains("not switched on"))
    }

    func testAPhoneWithNoMacHasNoCodeToShow() async {
        let app = bareModel(relay: FakeRelay())
        guard case .failure(let e) = await app.requestPairingCode() else { return XCTFail("expected a failure") }
        XCTAssertTrue(e.message.contains("isn't connected"))
    }

    func testARelayPhoneAsksItsMacThroughTheRelay() async throws {
        let me = RelayIdentity(), relay = FakeRelay()
        let hubs = SecretPairedHubStore(secrets: MemorySecretStore()); try hubs.save(relay.pairedHub(for: me))
        relay.handler = { _, path, _, _ in path == "/v1/relay/pairing-code" ? (200, ["code": "WXYZ-2345-6789", "expires_at_unix": 1800000000]) : (404, [:]) }
        let app = AppModel(settings: HubSettings(defaults: UserDefaults(suiteName: "pp-code-\(UUID().uuidString)")!, secrets: MemorySecretStore()),
                           arguments: [], pairedStore: hubs, identityStore: MemoryRelayIdentityStore(me.encoded()),
                           makeRelayLink: { _ in relay }, watchRoutes: false,
                           pushDefaults: UserDefaults(suiteName: "pp-code-p-\(UUID().uuidString)")!)
        for _ in 0..<50 where !relay.phoneConnected { try await Task.sleep(nanoseconds: 100_000_000) }
        guard case .success(let info) = await app.requestPairingCode() else { return XCTFail("no code") }
        XCTAssertEqual(info.code, "WXYZ-2345-6789")
    }
}
