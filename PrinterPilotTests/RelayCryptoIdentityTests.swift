import CryptoKit
import XCTest
@testable import PrinterPilot

// The phone's half of the relay: crypto that must match the hub's byte for byte, and an identity that must never be
// replaced by accident. Vectors in `RelayCryptoTests` were produced by the hub's own `relay_crypto.py` and
// `relay_identity.py` with fixed seeds; a Swift implementation that differs in one constant fails here, where a
// round-trip test against itself would pass.

final class RelayCryptoTests: XCTestCase {
    private func seed(_ from: Int) -> Data { Data((from..<(from + 32)).map { UInt8($0) }) }
    private var aBox: Curve25519.KeyAgreement.PrivateKey { try! .init(rawRepresentation: seed(1)) }
    private var bBox: Curve25519.KeyAgreement.PrivateKey { try! .init(rawRepresentation: seed(101)) }
    private let aPub = "B6N8vBQgk8i3VdwbEOhstCY3StFqqFPtC9/AsrhtHHw="
    private let bPub = "VxR2nRFr92Q2rnS8eT0sMK0ZA8WaxSc4BcfiaYtBDDY="
    private let nonce = "MjM0NTY3ODk6Ozw9"
    private let ct = "FDeegMkosHdTFPKxikq8UwBQdcmwF0ScTDwBPmjU+rX1tslf"
    private let plain = Data(#"{"k":"req","id":"X"}"#.utf8)

    func testPublicKeysMatchTheHubsForTheSameSeeds() {
        XCTAssertEqual(aBox.publicKey.rawRepresentation.base64EncodedString(), aPub)
        XCTAssertEqual(bBox.publicKey.rawRepresentation.base64EncodedString(), bPub)
    }

    func testSealingProducesTheExactBytesTheHubProduces() throws {
        let s = try RelayCrypto.seal(plain, own: aBox, peerBoxPublic: bBox.publicKey.rawRepresentation,
                                     nonce: Data(base64Encoded: nonce))
        XCTAssertEqual(s.ciphertext.base64EncodedString(), ct, "ciphertext || tag, same KDF salt, info and layout as the hub")
    }

    func testTheHubsCiphertextOpensHere() throws {
        let out = try RelayCrypto.openB64(nonce: nonce, ciphertext: ct, own: bBox, peerBoxPublicB64: aPub)
        XCTAssertEqual(out, plain)
    }

    func testRoundTripBothWays() throws {
        let s = try RelayCrypto.sealB64(plain, own: aBox, peerBoxPublicB64: bPub)
        XCTAssertEqual(try RelayCrypto.openB64(nonce: s.nonce, ciphertext: s.ciphertext, own: bBox, peerBoxPublicB64: aPub), plain)
    }

    func testEveryFrameGetsAFreshNonce() throws {
        let a = try RelayCrypto.sealB64(plain, own: aBox, peerBoxPublicB64: bPub)
        let b = try RelayCrypto.sealB64(plain, own: aBox, peerBoxPublicB64: bPub)
        XCTAssertNotEqual(a.nonce, b.nonce)
        XCTAssertNotEqual(a.ciphertext, b.ciphertext, "a resent request must not be byte-identical, or the relay would drop it as a duplicate")
    }

    func testTamperedOrMisaddressedFramesDoNotOpen() throws {
        var bytes = Data(base64Encoded: ct)!
        bytes[0] ^= 1
        XCTAssertThrowsError(try RelayCrypto.openB64(nonce: nonce, ciphertext: bytes.base64EncodedString(), own: bBox, peerBoxPublicB64: aPub)) {
            XCTAssertEqual($0 as? RelayCryptoError, .authFailed)
        }
        let eavesdropper = Curve25519.KeyAgreement.PrivateKey()
        XCTAssertThrowsError(try RelayCrypto.openB64(nonce: nonce, ciphertext: ct, own: eavesdropper, peerBoxPublicB64: aPub),
                             "a third party (the relay) holds neither box key")
        XCTAssertThrowsError(try RelayCrypto.openB64(nonce: "AAAA", ciphertext: ct, own: bBox, peerBoxPublicB64: aPub))
        XCTAssertThrowsError(try RelayCrypto.openB64(nonce: nonce, ciphertext: "AAAA", own: bBox, peerBoxPublicB64: aPub))
        XCTAssertThrowsError(try RelayCrypto.openB64(nonce: nonce, ciphertext: ct, own: bBox, peerBoxPublicB64: "not base64!"))
    }

    func testTheHubsSignatureOverTheChallengeVerifiesAndOursVerifiesToo() throws {
        // CryptoKit's ed25519 signs with fresh randomness, so two correct signatures differ byte for byte and equality
        // against the hub's signature would be the wrong test. What interoperability needs is: same public key from the
        // same seed, the hub's signature over the challenge STRING verifies here, and ours verifies under the same key.
        // (The real relay accepting ours is shown live in `RelayLiveE2ETests`.)
        let ed = try Curve25519.Signing.PrivateKey(rawRepresentation: seed(201))
        let id = RelayIdentity(signing: ed)
        XCTAssertEqual(id.routingPublicKeyB64, "p/z33O1VMdWsOFzHvaGk630A1iSKf4+9jbvd9zoh0qA=")
        let hubsSignature = Data(base64Encoded: "ys8eGRGGV/YOrbkAvKr1ZOqYYI+p+FDNC3quhH+uQtONsbjRkkFIdNLrWjpD7Pwqu/9GeQKmaDyg7KdPv1iaBg==")!
        XCTAssertTrue(ed.publicKey.isValidSignature(hubsSignature, for: Data("challenge-abc".utf8)))
        XCTAssertFalse(ed.publicKey.isValidSignature(hubsSignature, for: Data("challenge-abd".utf8)))
        let ours = Data(base64Encoded: try id.signChallenge("challenge-abc"))!
        XCTAssertEqual(ours.count, 64)
        XCTAssertTrue(ed.publicKey.isValidSignature(ours, for: Data("challenge-abc".utf8)))
        XCTAssertFalse(ed.publicKey.isValidSignature(ours, for: Data(base64Encoded: "Y2hhbGxlbmdlLWFiYw==")! + Data([0])),
                       "and it is over the string's bytes, nothing else")
    }
}

/// `errSecMissingEntitlement`. The one status that can ONLY mean "this test host was built without
/// code signing", and so the only one it is honest to skip on.
private let errSecMissingEntitlementStatus: OSStatus = -34018

extension XCTestCase {
    /// Skip when the test host cannot reach the Keychain AT ALL for want of an entitlement.
    ///
    /// Deliberately narrow: it performs one harmless read against a scratch account and skips only on
    /// -34018. A Keychain that is present but misbehaving returns something else and the test runs and
    /// fails, which is what we want. If the probe unexpectedly SUCCEEDS, nothing is skipped.
    func skipIfTheHostHasNoKeychainEntitlement(file: StaticString = #filePath, line: UInt = #line) throws {
        let probe: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: "com.owlkaltd.printerpilot.entitlement.probe",
            kSecAttrAccount as String: "probe-\(UUID().uuidString)",
            kSecReturnData as String: true,
        ]
        let status = SecItemCopyMatching(probe as CFDictionary, nil)
        if status == errSecMissingEntitlementStatus {
            throw XCTSkip("""
                This test host has no Keychain entitlement (errSecMissingEntitlement, -34018), which \
                happens when it is built with CODE_SIGNING_ALLOWED=NO. The Keychain itself is not being \
                tested here; run this target signed to exercise it. Skipped rather than failed so a \
                permanently red test does not teach everyone to ignore red.
                """, file: file, line: line)
        }
    }
}

final class RelayIdentityTests: XCTestCase {
    func testAMissingIdentityIsCreatedOnceAndThenStable() throws {
        let store = MemoryRelayIdentityStore()
        let a = try RelayIdentityProvider.loadOrCreate(store)
        let b = try RelayIdentityProvider.loadOrCreate(store)
        XCTAssertEqual(a.routingPublicKeyB64, b.routingPublicKeyB64)
        XCTAssertEqual(a.boxPublicKeyB64, b.boxPublicKeyB64)
        XCTAssertNotNil(store.data)
    }

    func testADamagedIdentityFailsLoudlyAndIsNeverReplaced() {
        let junk = Data("not json".utf8)
        let store = MemoryRelayIdentityStore(junk)
        XCTAssertThrowsError(try RelayIdentityProvider.loadOrCreate(store)) { XCTAssertEqual($0 as? RelayIdentityError, .damaged) }
        XCTAssertEqual(store.data, junk, "a regenerated identity is a different phone: the damaged one is left alone")
        let short = Data(#"{"v":1,"signing_seed_b64":"AAAA","box_seed_b64":"AAAA"}"#.utf8)
        store.data = short
        XCTAssertThrowsError(try RelayIdentityProvider.loadOrCreate(store))
        XCTAssertEqual(store.data, short)
    }

    /// A store that cannot be read right now (a locked Keychain) is not the same as an empty one.
    private final class UnreadableStore: RelayIdentityStore {
        var created = 0
        func load() throws -> Data? { throw RelayIdentityError.unreadable(-25308) }
        func createIfAbsent(_ data: Data) throws -> Bool { created += 1; return true }
    }

    func testAnUnreadableKeychainIsNotTreatedAsEmptyAndMintsNothing() {
        let store = UnreadableStore()
        XCTAssertThrowsError(try RelayIdentityProvider.loadOrCreate(store))
        XCTAssertEqual(store.created, 0, "a background launch before first unlock must not create a second identity")
    }

    /// Two launches race: the loser must adopt the winner's key, not its own.
    private final class RacingStore: RelayIdentityStore {
        var winner = RelayIdentity()
        var calls = 0
        func load() throws -> Data? { calls += 1; return calls == 1 ? nil : winner.encoded() }
        func createIfAbsent(_ data: Data) throws -> Bool { false }
    }

    func testLosingTheCreationRaceAdoptsTheWinnersKey() throws {
        let store = RacingStore()
        let got = try RelayIdentityProvider.loadOrCreate(store)
        XCTAssertEqual(got.routingPublicKeyB64, store.winner.routingPublicKeyB64)
    }

    func testTheStoredFormIsTheHubsIdentityFile() throws {
        let id = RelayIdentity()
        let doc = try XCTUnwrap(try JSONSerialization.jsonObject(with: id.encoded()) as? [String: Any])
        XCTAssertEqual(Set(doc.keys), ["v", "signing_seed_b64", "box_seed_b64"])
        XCTAssertEqual(try RelayIdentity.decode(id.encoded()).routingPublicKeyB64, id.routingPublicKeyB64)
    }

    func testNothingPrintableRevealsAPrivateKey() {
        let id = RelayIdentity()
        let text = "\(id) \(String(reflecting: id)) \(id.shortName)"
        XCTAssertFalse(text.contains(id.signing.rawRepresentation.base64EncodedString()))
        XCTAssertFalse(text.contains(id.box.rawRepresentation.base64EncodedString()))
    }

    // The real Keychain, in the simulator. Unique account per run, removed afterwards.
    //
    // SKIPS, LOUDLY AND NARROWLY, WHEN THE TEST HOST HAS NO KEYCHAIN ENTITLEMENT.
    //
    // Built with `CODE_SIGNING_ALLOWED=NO` -- which is how every agent and CI run on this Mac builds
    // it -- the host has no keychain-access-group entitlement, and every Keychain call returns
    // `errSecMissingEntitlement` (-34018). That made this the only red test in an otherwise green
    // 873, on every single unsigned run, for a reason that has nothing to do with the code. I spent
    // part of a night proving it was not a regression before shipping a build: the file is
    // byte-identical to the one the previous shipped build was cut from, and running this same test
    // WITH signing passes.
    //
    // A permanent false red is the same disease as an alert nobody reads: it trains you to wave past
    // the colour, and the day it means something you will wave past that too. So it is skipped, not
    // failed -- but ONLY on -34018, which can mean nothing except "this host was not signed". Any
    // other Keychain error still fails, including a genuine break in `KeychainRelayIdentityStore`.
    func testTheRealKeychainCreatesOnceAndReturnsTheSameKeyAfterwards() throws {
        try skipIfTheHostHasNoKeychainEntitlement()
        let account = "test-\(UUID().uuidString)"
        defer { SecItemDelete([kSecClass as String: kSecClassGenericPassword,
                               kSecAttrService as String: "com.owlkaltd.printerpilot.relay.tests",
                               kSecAttrAccount as String: account] as CFDictionary) }
        let store = KeychainRelayIdentityStore(service: "com.owlkaltd.printerpilot.relay.tests", account: account)
        XCTAssertNil(try store.load(), "nothing there yet is nil, not an error")
        let first = try RelayIdentityProvider.loadOrCreate(store)
        let second = try RelayIdentityProvider.loadOrCreate(KeychainRelayIdentityStore(service: "com.owlkaltd.printerpilot.relay.tests", account: account))
        XCTAssertEqual(first.routingPublicKeyB64, second.routingPublicKeyB64, "a fresh store object (a relaunch) finds the same key")
        XCTAssertFalse(try store.createIfAbsent(Data("other".utf8)), "an existing item is never overwritten")
        XCTAssertEqual(try RelayIdentity.decode(try XCTUnwrap(try store.load())).routingPublicKeyB64, first.routingPublicKeyB64)
    }

    func testAPairingRecordOnlyCountsForTheIdentityThatMadeIt() throws {
        let secrets = MemorySecretStore()
        let store = SecretPairedHubStore(secrets: secrets)
        let me = RelayIdentity(), other = RelayIdentity()
        try store.save(PairedHub(relayURL: "https://r.example", hubRouting: "h", hubBox: "b", phoneRouting: me.routingPublicKeyB64))
        XCTAssertEqual(store.load(for: me)?.hubRouting, "h")
        XCTAssertNil(store.load(for: other), "a record restored onto a phone with a different key reads as unpaired, not as a pairing that never answers")
        store.clear()
        XCTAssertNil(store.load(for: me))
    }
}

final class RelayPieceTests: XCTestCase {
    func testULIDShape() {
        let a = ULID.make(now: Date(timeIntervalSince1970: 1_000_000)), b = ULID.make(now: Date(timeIntervalSince1970: 2_000_000))
        XCTAssertEqual(a.count, 26)
        XCTAssertTrue(a.allSatisfy { "0123456789ABCDEFGHJKMNPQRSTVWXYZ".contains($0) })
        XCTAssertLessThan(a, b, "ULIDs sort by time")
        XCTAssertNotEqual(ULID.make(), ULID.make())
    }

    func testTheWebSocketAddressIsDerivedTheWayTheHubDerivesIt() {
        XCTAssertEqual(URLSessionRelayLink.webSocketURL(for: URL(string: "https://other-relay.example.com")!)?.absoluteString, "wss://other-relay.example.com/ws")
        XCTAssertEqual(URLSessionRelayLink.webSocketURL(for: URL(string: "http://127.0.0.1:18471/")!)?.absoluteString, "ws://127.0.0.1:18471/ws")
        XCTAssertNil(URLSessionRelayLink.webSocketURL(for: URL(string: "ftp://x")!))
    }

    func testNothingTheCustomerCanSeeNamesAPrivateNetworkProduct() {
        var words: [String] = [
            RelayFailure.hubOffline(sent: true).message, RelayFailure.hubOffline(sent: false).message,
            RelayFailure.noAnswer(delivered: true, sent: true).message,
            RelayFailure.noAnswer(delivered: false, sent: true).message,
            RelayFailure.noAnswer(delivered: false, sent: false).message,
            RelayFailure.relayUnreachable("", sent: true).message, RelayFailure.relayUnreachable("", sent: false).message,
            RelayFailure.stopped.message, RelayPairingError.badPayload.message, RelayPairingError.noAnswer.message,
            RelayIdentityError.damaged.message, RelayIdentityError.unreadable(1).message, RelayIdentityError.unwritable(1).message,
            RelayLinkError.badURL.message, RelayLinkError.closed.message, RelayLinkError.timedOut.message,
        ]
        words.append(HubError.transport(RelayFailure.hubOffline(sent: true).message).message)
        for w in words { XCTAssertFalse(w.lowercased().contains("tailscale"), w) }
    }

    /// ONLY A REQUEST THAT NEVER LEFT THE PHONE MAY BE TOLD NOTHING HAPPENED.
    ///
    /// The review that found this put it plainly: the relay parks a frame for a sleeping Mac and replays it
    /// when the Mac wakes, and the `withdraw` that abandons it HAS NO REPLY. So "the request was cancelled.
    /// Nothing was changed" — which is what this file used to say — is a promise the code cannot keep, and
    /// on a printer the thing that arrives late is a pause or a cancel.
    ///
    /// These are pure functions of the case, so they are tested as such: every `sent: true` wording must
    /// admit the doubt, and every `sent: false` wording must be the only kind that denies it.
    func testOnlyARequestThatNeverLeftThePhoneIsToldNothingHappened() {
        let sent: [RelayFailure] = [.hubOffline(sent: true),
                                    .noAnswer(delivered: false, sent: true),
                                    .relayUnreachable("", sent: true)]
        for f in sent {
            XCTAssertFalse(f.message.contains("Nothing was changed"),
                           "the frame is at the relay and may be replayed: \(f.message)")
            XCTAssertTrue(f.message.contains("may still go through"), f.message)
            XCTAssertTrue(f.message.contains("Check before trying again"), f.message)
        }
        // "delivered" is the hub's own acknowledgement, so it has always admitted the doubt; it is here to
        // pin that it keeps doing so.
        XCTAssertTrue(RelayFailure.noAnswer(delivered: true, sent: true).message.contains("may still have gone through"))

        let notSent: [RelayFailure] = [.hubOffline(sent: false), .noAnswer(delivered: false, sent: false)]
        for f in notSent {
            XCTAssertTrue(f.message.contains("wasn't sent"), f.message)
            XCTAssertTrue(f.message.contains("Nothing was changed"), f.message)
            XCTAssertFalse(f.message.contains("may still"), f.message)
        }
        // Nothing sent and no relay reason to pass on, so this one just says what to do about it.
        let noReason = RelayFailure.relayUnreachable("", sent: false).message
        XCTAssertTrue(noReason.contains("Check your internet connection"), noReason)
        XCTAssertFalse(noReason.contains("may still"), noReason)

        // A reason the relay gave is shown verbatim when nothing was sent...
        XCTAssertEqual(RelayFailure.relayUnreachable("Down for maintenance.", sent: false).message, "Down for maintenance.")
        // ...and is KEPT, with the doubt added, when something was. The trap here was returning the relay's
        // reason alone: `lastError` is always set when a socket dies, so a verbatim-only branch meant the
        // honest sentence could never be reached in the case it was written for.
        let lost = RelayFailure.relayUnreachable("The relay closed the connection.", sent: true).message
        XCTAssertTrue(lost.hasPrefix("The relay closed the connection."), lost)
        XCTAssertTrue(lost.contains("already been sent"), lost)
        XCTAssertTrue(lost.contains("may still go through"), lost)
    }

    /// A read has nothing that could happen later, so none of its wordings may warn about that.
    /// MUTATION: make `readMessage` return `message`.
    func testARequestThatOnlyReadsNeverWarnsItMayStillGoThrough() {
        let all: [RelayFailure] = [.hubOffline(sent: true), .hubOffline(sent: false), .noAnswer(delivered: true, sent: true),
                                   .noAnswer(delivered: false, sent: true), .relayUnreachable("", sent: true),
                                   .relayUnreachable("The relay closed the connection.", sent: true), .stopped]
        for f in all {
            for words in ["may still", "Check before trying again", "already been sent", "Nothing was changed"] {
                XCTAssertFalse(f.readMessage.contains(words), f.readMessage)
            }
            XCTAssertFalse(f.readMessage.isEmpty)
        }
        XCTAssertEqual(RelayFailure.relayUnreachable("The relay closed the connection.", sent: true).readMessage,
                       "The relay closed the connection.")
    }

    func testPairingPayloadParsesWhatThePairRelayCommandPrints() throws {
        let k = Data(repeating: 7, count: 32).base64EncodedString()
        let line = #"{"v": 1, "relay": "https://other-relay.example.com", "hub": "\#(k)", "box": "\#(k)", "secret": "abc"}"#
        let p = try RelayPairingPayload.parse("Pairing payload (shown once, valid 15 minutes, works for one phone):\n" + line)
        XCTAssertEqual(p.relayURL.absoluteString, "https://other-relay.example.com")
        XCTAssertEqual(p.secret, "abc")
        for bad in ["", "hello", #"{"v":2}"#, line.replacingOccurrences(of: "abc", with: ""),
                    line.replacingOccurrences(of: "https", with: "ftp"),
                    line.replacingOccurrences(of: k, with: "AAAA")] {
            XCTAssertThrowsError(try RelayPairingPayload.parse(bad), bad)
        }
    }
}
