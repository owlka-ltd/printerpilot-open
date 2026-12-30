import XCTest
@testable import PrinterPilot

/// Finding the Mac by the account. The hub's half is `hub/tests/test_account_discovery.py`; the two files pin the SAME
/// vectors, so a drift on either side breaks one of them instead of shipping a phone the hub always refuses.
///
/// Every test names the mutation that must turn it red.
@MainActor
final class AccountDiscoveryTests: XCTestCase {
    private let k1 = Data(repeating: 1, count: 32).base64EncodedString()
    private let k2 = Data(repeating: 2, count: 32).base64EncodedString()
    private let k3 = Data(repeating: 3, count: 32).base64EncodedString()
    private let k4 = Data(repeating: 4, count: 32).base64EncodedString()

    // MARK: the binding

    /// Mutation: change the context string, the field order or the hex encoding in `AccountBinding.nonce`.
    func testTheNonceMatchesTheHubsVector() {
        XCTAssertEqual(AccountBinding.nonce(phoneRouting: k1, phoneBox: k2, hubRouting: k3),
                       "bc737265610c2dd2e102706c6bcddce6ea78885a1857d143273339967e5dad75")
    }

    /// Mutation: leave any ONE of the three keys out of the hash. Each line changes exactly one key.
    func testEachOfTheThreeKeysChangesTheNonce() {
        let base = AccountBinding.nonce(phoneRouting: k1, phoneBox: k2, hubRouting: k3)
        XCTAssertNotEqual(AccountBinding.nonce(phoneRouting: k4, phoneBox: k2, hubRouting: k3), base, "phone routing key")
        XCTAssertNotEqual(AccountBinding.nonce(phoneRouting: k1, phoneBox: k4, hubRouting: k3), base, "phone box key")
        XCTAssertNotEqual(AccountBinding.nonce(phoneRouting: k1, phoneBox: k2, hubRouting: k4), base, "hub routing key")
    }

    /// Mutation: drop the 32-byte checks, so a short key is hashed as it is.
    func testAKeyThatIsNotThirtyTwoBytesIsNotHashed() {
        let short = Data(repeating: 1, count: 31).base64EncodedString()
        XCTAssertNil(AccountBinding.nonce(phoneRouting: short, phoneBox: k2, hubRouting: k3))
        XCTAssertNil(AccountBinding.nonce(phoneRouting: k1, phoneBox: "not base64!", hubRouting: k3))
    }

    /// Mutation: change the HMAC input, the key, or the alphabet mapping.
    func testTheDirectoryCodeMatchesTheHubsVector() {
        XCTAssertEqual(AccountBinding.directoryCode(provider: "apple", sub: "001.abc.1234", slot: 0), "GB789VPPFVMJ")
        XCTAssertEqual(AccountBinding.directoryCode(provider: "apple", sub: "001.abc.1234", slot: 1), "ZJZ2YCHHV6TE")
        XCTAssertTrue(PairCode.isWellFormed(AccountBinding.directoryCode(provider: "apple", sub: "x", slot: 0)))
    }

    func testTheSubjectAndNonceAreReadFromAToken() {
        func b64(_ o: [String: Any]) -> String {
            Data(try! JSONSerialization.data(withJSONObject: o)).base64EncodedString()
                .replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
        }
        let t = "\(b64(["alg": "RS256"])).\(b64(["sub": "001.abc", "nonce": "n1"])).sig"
        XCTAssertEqual(AccountBinding.subject(ofIdentityToken: t), "001.abc")
        XCTAssertEqual(AccountBinding.claims(ofIdentityToken: t)?["nonce"] as? String, "n1")
        XCTAssertNil(AccountBinding.subject(ofIdentityToken: "garbage"))
    }

    // MARK: the directory

    private func link(_ id: RelayIdentity, extra: String = "&acct=1") -> String {
        "printerpilot://pair?desktop=\(enc(id.routingPublicKeyB64))&desktop_box=\(enc(id.boxPublicKeyB64))&relay=https%3A%2F%2Frelay.test\(extra)"
    }
    private func enc(_ s: String) -> String {
        s.addingPercentEncoding(withAllowedCharacters: CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~")) ?? s
    }

    /// Mutation: accept a link with a `secret=` (or without `acct=1`). A one-time code must never be mistaken for a
    /// directory answer, and an entry must never be able to carry a secret the phone would then send.
    func testOnlyAnAccountEntryWithNoSecretIsAccepted() {
        let mac = RelayIdentity()
        XCTAssertEqual(HubDirectoryEntry.parse(deeplink: link(mac))?.hubRouting, mac.routingPublicKeyB64)
        XCTAssertNil(HubDirectoryEntry.parse(deeplink: link(mac, extra: "&acct=1&secret=abc")))
        XCTAssertNil(HubDirectoryEntry.parse(deeplink: link(mac, extra: "&secret=abc")))
        XCTAssertNil(HubDirectoryEntry.parse(deeplink: link(mac, extra: "")), "no acct=1")
    }

    /// Mutation: stop at a revoked (410) slot, or keep asking past the first empty one.
    func testLookupSkipsAForgottenSlotAndStopsAtTheFirstEmptyOne() async {
        let a = RelayIdentity(), b = RelayIdentity()
        let c0 = AccountBinding.directoryCode(provider: "apple", sub: "S", slot: 0)
        let c1 = AccountBinding.directoryCode(provider: "apple", sub: "S", slot: 1)
        let c2 = AccountBinding.directoryCode(provider: "apple", sub: "S", slot: 2)
        StubURLProtocol.reset()
        StubURLProtocol.handler = { _, body in
            let code = StubURLProtocol.json(body)["code"] as? String
            if code == c0 { return .init(410, #"{"error":"code_revoked"}"#) }
            if code == c1 { return .init(200, #"{"deeplink":"\#(self.link(b))"}"#) }
            return .init(404, #"{"error":"no_such_code"}"#)
        }
        _ = a; _ = c2
        let out = await AccountDirectory.lookup(provider: "apple", sub: "S", relay: URL(string: "https://relay.test")!, session: StubURLProtocol.session())
        XCTAssertEqual(out, .found([HubDirectoryEntry(relayURL: URL(string: "https://relay.test")!, hubRouting: b.routingPublicKeyB64, hubBox: b.boxPublicKeyB64)]))
        XCTAssertEqual(StubURLProtocol.seen.count, 3, "slot 0 (gone), slot 1 (found), slot 2 (empty, stop)")
    }

    func testAnAccountWithNoMacIsSaidPlainly() async {
        StubURLProtocol.reset()
        StubURLProtocol.handler = { _, _ in .init(404, #"{"error":"no_such_code"}"#) }
        let out = await AccountDirectory.lookup(provider: "apple", sub: "S", relay: URL(string: "https://relay.test")!, session: StubURLProtocol.session())
        XCTAssertEqual(out, .none)
    }

    // MARK: pairing, end to end against the stand-in relay and hub

    /// A hub that behaves like `_pair_by_account`: owner required, nonce must be the one bound to these three keys.
    private func hubCheck(owner: String?, relay: FakeRelay) {
        relay.accountCheck = { token, phone, phoneBox, hubRouting in
            guard let owner else { return "This Mac has not been set up yet." }
            let claims = AccountBinding.claims(ofIdentityToken: token)
            guard claims?["nonce"] as? String == AccountBinding.nonce(phoneRouting: phone, phoneBox: phoneBox, hubRouting: hubRouting)
            else { return "That sign-in was not made for this phone and this Mac." }
            return claims?["sub"] as? String == owner ? "" : "This PrinterPilot belongs to a different account."
        }
    }
    private func token(sub: String, nonce: String?) -> String {
        func b64(_ o: [String: Any]) -> String {
            Data(try! JSONSerialization.data(withJSONObject: o)).base64EncodedString()
                .replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
        }
        var c: [String: Any] = ["sub": sub]
        if let nonce { c["nonce"] = nonce }
        return "\(b64(["alg": "RS256"])).\(b64(c)).sig-SECRET-MARKER"
    }
    private func entry(_ relay: FakeRelay) -> HubDirectoryEntry {
        HubDirectoryEntry(relayURL: URL(string: "https://relay.test")!, hubRouting: relay.hub.routingPublicKeyB64, hubBox: relay.hub.boxPublicKeyB64)
    }

    /// Mutation: have `pairByAccount` send the one-time `secret` path, or skip saving the record.
    func testTheOwnersBoundTokenPairsAndTheRecordIsSaved() async throws {
        let relay = FakeRelay(), me = RelayIdentity()
        hubCheck(owner: "001.abc", relay: relay)
        let store = SecretPairedHubStore(secrets: MemorySecretStore())
        let nonce = try XCTUnwrap(AccountBinding.nonce(phoneRouting: me.routingPublicKeyB64, phoneBox: me.boxPublicKeyB64, hubRouting: relay.hub.routingPublicKeyB64))
        let t = token(sub: "001.abc", nonce: nonce)
        let paired = try await RelayPairing.pairByAccount(entry: entry(relay), provider: "apple", identityToken: t, identity: me, link: relay, store: store, timeout: 2)
        XCTAssertEqual(store.load(for: me), paired)
        XCTAssertEqual(relay.peers[me.routingPublicKeyB64], me.boxPublicKeyB64)
    }

    /// END-TO-END ENCRYPTION. Mutation: send the pairing body unsealed. The relay carried every frame; the token, the
    /// account and the nonce must appear in none of them.
    func testTheRelayNeverSeesTheTokenTheAccountOrTheNonce() async throws {
        let relay = FakeRelay(), me = RelayIdentity()
        hubCheck(owner: "001.abc", relay: relay)
        let nonce = try XCTUnwrap(AccountBinding.nonce(phoneRouting: me.routingPublicKeyB64, phoneBox: me.boxPublicKeyB64, hubRouting: relay.hub.routingPublicKeyB64))
        _ = try await RelayPairing.pairByAccount(entry: entry(relay), provider: "apple", identityToken: token(sub: "001.abc", nonce: nonce),
                                                 identity: me, link: relay, store: SecretPairedHubStore(secrets: MemorySecretStore()), timeout: 2)
        let wire = relay.rawFrames.joined()
        XCTAssertFalse(wire.isEmpty)
        for secret in ["SECRET-MARKER", "001.abc", nonce, "identity_token"] {
            XCTAssertFalse(wire.contains(secret), "\(secret) crossed the relay in the clear")
        }
    }

    /// Mutation: have the phone bind its token to anything other than the hub it is pairing with.
    func testATokenBoundToAnotherMacIsRefusedAndNothingIsSaved() async throws {
        let relay = FakeRelay(), me = RelayIdentity()
        hubCheck(owner: "001.abc", relay: relay)
        let store = SecretPairedHubStore(secrets: MemorySecretStore())
        let wrong = try XCTUnwrap(AccountBinding.nonce(phoneRouting: me.routingPublicKeyB64, phoneBox: me.boxPublicKeyB64, hubRouting: k4))
        do {
            _ = try await RelayPairing.pairByAccount(entry: entry(relay), provider: "apple", identityToken: token(sub: "001.abc", nonce: wrong),
                                                     identity: me, link: relay, store: store, timeout: 2)
            XCTFail("a token bound to another hub must not pair")
        } catch let e as RelayPairingError { XCTAssertTrue(e.message.contains("not made for this phone"), e.message) }
        XCTAssertNil(store.load(for: me))
    }

    /// THE LAN-ONLY CLAIM, phone side. Mutation: make any phone-side path try to claim. The Mac has no owner: the
    /// pairing is refused in words that send the customer to the home Wi-Fi, and nothing is saved.
    func testAMacWithNoOwnerRefusesAndTheAnswerSendsTheCustomerHome() async throws {
        let relay = FakeRelay(), me = RelayIdentity()
        hubCheck(owner: nil, relay: relay)
        let store = SecretPairedHubStore(secrets: MemorySecretStore())
        do {
            _ = try await RelayPairing.pairByAccount(entry: entry(relay), provider: "apple", identityToken: token(sub: "001.abc", nonce: "x"),
                                                     identity: me, link: relay, store: store, timeout: 2)
            XCTFail()
        } catch let e as RelayPairingError { XCTAssertTrue(e.message.contains("not been set up"), e.message) }
        XCTAssertNil(store.load(for: me))
        XCTAssertTrue(relay.peers.isEmpty)
    }

    /// Mutation: clear the saved pairing when the relay cannot be reached. Losing a network must cost nothing.
    func testLosingAndRegainingTheNetworkKeepsTheAccountPairing() async throws {
        let relay = FakeRelay(), me = RelayIdentity()
        hubCheck(owner: "001.abc", relay: relay)
        let mem = MemorySecretStore()
        let store = SecretPairedHubStore(secrets: mem)
        let nonce = try XCTUnwrap(AccountBinding.nonce(phoneRouting: me.routingPublicKeyB64, phoneBox: me.boxPublicKeyB64, hubRouting: relay.hub.routingPublicKeyB64))
        let paired = try await RelayPairing.pairByAccount(entry: entry(relay), provider: "apple", identityToken: token(sub: "001.abc", nonce: nonce),
                                                          identity: me, link: relay, store: store, timeout: 2)
        // The network goes away: the relay refuses every connection, and a request fails in words.
        relay.refuseEveryHello = "no network"
        let down = RelayTransport(identity: me, hub: paired, link: relay, config: .fast(timeout: 0.4))
        await down.start()
        do { _ = try await down.request(method: "GET", path: "/v1/health"); XCTFail() } catch is RelayFailure {}
        await down.stop()
        XCTAssertEqual(SecretPairedHubStore(secrets: mem).load(for: me), paired, "the record outlives the outage (and an app relaunch)")
        // It comes back: the SAME record, read fresh, with no sign-in and no code, answers.
        relay.refuseEveryHello = nil
        let back = RelayTransport(identity: me, hub: try XCTUnwrap(SecretPairedHubStore(secrets: mem).load(for: me)), link: relay, config: .fast())
        await back.start()
        let r = try await back.request(method: "GET", path: "/v1/health")
        XCTAssertEqual(r.status, 200)
        await back.stop()
    }

    // MARK: the app, with a stand-in for Apple's sheet

    @MainActor final class FakeSigner: AccountSigner {
        var nonces: [String?] = []
        var make: (String?) -> String
        var cancel = false
        init(_ make: @escaping (String?) -> String) { self.make = make }
        func identityToken(nonce: String?) async throws -> String {
            nonces.append(nonce)
            if cancel { throw AccountSignInError.cancelled }
            return make(nonce)
        }
    }

    private func appModel(relay: FakeRelay, signer: FakeSigner, remembered: String?) -> (AppModel, MemorySecretStore) {
        let mem = MemorySecretStore()
        if let remembered { try? mem.write(remembered, account: AppModel.accountSubKey) }
        let app = AppModel(settings: HubSettings(defaults: UserDefaults(suiteName: "pp-acct-\(UUID().uuidString)")!, secrets: MemorySecretStore()),
                           arguments: [], pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                           identityStore: MemoryRelayIdentityStore(), makeRelayLink: { _ in relay },
                           watchRoutes: false, pushDefaults: UserDefaults(suiteName: "pp-acct-p-\(UUID().uuidString)")!,
                           session: StubURLProtocol.session())
        app.accountSigner = signer
        app.accountMemory = mem
        return (app, mem)
    }

    private func directory(answering relay: FakeRelay) {
        StubURLProtocol.reset()
        let link = self.link(relay.hub)
        StubURLProtocol.handler = { _, body in
            StubURLProtocol.json(body)["code"] as? String == AccountBinding.directoryCode(provider: "apple", sub: "001.abc", slot: 0)
                ? .init(200, #"{"deeplink":"\#(link)"}"#) : .init(404, #"{"error":"no_such_code"}"#)
        }
    }

    /// With the account remembered, recovery needs ONE Apple prompt, and that prompt carries the binding nonce.
    /// Mutation: ask Apple without the nonce (pass nil), or look the account up under a different provider string.
    func testARememberedAccountRecoversWithOneBoundPrompt() async throws {
        let relay = FakeRelay()
        hubCheck(owner: "001.abc", relay: relay)
        directory(answering: relay)
        let signer = FakeSigner { n in self.token(sub: "001.abc", nonce: n) }
        let (app, _) = appModel(relay: relay, signer: signer, remembered: "001.abc")
        let result = await app.pairByAccount()
        XCTAssertEqual(result, .paired)
        XCTAssertEqual(signer.nonces.count, 1)
        XCTAssertNotNil(signer.nonces[0], "the only prompt must carry the binding nonce")
        XCTAssertEqual(relay.peers.count, 1)
    }

    /// A phone that has never signed in here: the first prompt only learns who (no nonce, never sent to the Mac), the
    /// second is the bound one. Mutation: send the unbound first token to the Mac.
    func testAnUnknownAccountCostsOneThrowawayPromptThenTheBoundOne() async throws {
        let relay = FakeRelay()
        hubCheck(owner: "001.abc", relay: relay)
        directory(answering: relay)
        let signer = FakeSigner { n in self.token(sub: "001.abc", nonce: n) }
        let (app, mem) = appModel(relay: relay, signer: signer, remembered: nil)
        let first = await app.pairByAccount()
        XCTAssertEqual(first, .paired)
        XCTAssertEqual(signer.nonces.count, 2)
        XCTAssertNil(signer.nonces[0]); XCTAssertNotNil(signer.nonces[1])
        XCTAssertEqual(mem.read(AppModel.accountSubKey), "001.abc", "remembered, so next time is one prompt")
        XCTAssertFalse(relay.rawFrames.joined().contains("001.abc"))
    }

    /// Mutation: report a cancelled sheet as a failure. The customer chose that; it says nothing.
    func testCancellingAppleSaysNothingAndPairsNothing() async {
        let relay = FakeRelay()
        let signer = FakeSigner { _ in "" }; signer.cancel = true
        let (app, _) = appModel(relay: relay, signer: signer, remembered: nil)
        let outcome = await app.pairByAccount()
        XCTAssertEqual(outcome, .cancelled)
        XCTAssertTrue(relay.peers.isEmpty)
    }

    /// Mutation: skip the "did the nonce survive" check. If iOS stopped carrying it the hub would refuse with words
    /// that blame the customer; the phone says what actually happened and sends nothing.
    func testATokenWithoutTheNonceIsNotSentToTheMac() async {
        let relay = FakeRelay()
        hubCheck(owner: "001.abc", relay: relay)
        directory(answering: relay)
        let signer = FakeSigner { _ in self.token(sub: "001.abc", nonce: nil) }
        let (app, _) = appModel(relay: relay, signer: signer, remembered: "001.abc")
        guard case .problem(let m) = await app.pairByAccount() else { return XCTFail() }
        XCTAssertTrue(m.contains("didn't carry"), m)
        XCTAssertTrue(relay.peers.isEmpty)
    }

    func testAnAccountWithNoPublishedMacSendsTheCustomerHomeOnce() async {
        let relay = FakeRelay()
        StubURLProtocol.reset()
        StubURLProtocol.handler = { _, _ in .init(404, #"{"error":"no_such_code"}"#) }
        let signer = FakeSigner { n in self.token(sub: "001.abc", nonce: n) }
        let (app, _) = appModel(relay: relay, signer: signer, remembered: "001.abc")
        guard case .problem(let m) = await app.pairByAccount() else { return XCTFail() }
        XCTAssertTrue(m.contains("same Wi-Fi"), m)
        XCTAssertTrue(signer.nonces.isEmpty, "nothing to bind to, so no second prompt")
    }
}
