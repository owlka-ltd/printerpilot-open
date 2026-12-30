import XCTest
@testable import PrinterPilot

/// The phone's half of the key fingerprint the customer compares at pairing.
///
/// THE VECTORS BELOW ARE COPIED FROM `hub/tests/test_hub_key_fingerprint.py` AND MUST NOT DRIFT. Two
/// implementations that each agree only with themselves would show a customer two different codes for
/// one hub, teaching them that a mismatch is normal — worse than no fingerprint at all, because the
/// check would then be reliably ignored in the one case it exists for. `RelayCryptoTests` pins the
/// envelope the same way and for the same reason: "two correct-looking implementations that differ in
/// one constant would both pass their own tests and never talk to each other."
final class HubKeyFingerprintTests: XCTestCase {
    private static let routing = Data((0..<32).map { UInt8($0) }).base64EncodedString()
    private static let box = Data((32..<64).map { UInt8($0) }).base64EncodedString()
    private static let zeros = Data(repeating: 0, count: 32).base64EncodedString()
    private static let ones = Data(repeating: 0xFF, count: 32).base64EncodedString()

    func testTheVectorsTheHubProduces() {
        let vectors: [(String, String, String)] = [
            (Self.routing, Self.box, "GZ7ZQ-85D9E"),
            (Self.zeros, Self.zeros, "PWNGB-4PMJD"),
            (Self.ones, Self.ones, "T7V6S-G2YQW"),
            (Self.box, Self.routing, "6Z2XJ-YVYHD"),
        ]
        for (routing, box, expected) in vectors {
            XCTAssertEqual(HubKeyFingerprint.of(routingB64: routing, boxB64: box), expected,
                           "this must equal what hub_key_fingerprint.py produces for the same keys")
        }
    }

    func testTheTwoKeysAreNotInterchangeable() {
        // Both keys arrive from the relay by the same route, so authenticating one and not the other
        // would leave the other substitutable.
        XCTAssertNotEqual(HubKeyFingerprint.of(routingB64: Self.routing, boxB64: Self.box),
                          HubKeyFingerprint.of(routingB64: Self.box, boxB64: Self.routing))
    }

    func testASubstitutedKeyProducesADifferentFingerprint() throws {
        // The whole point: this is what the customer's eyes are for.
        let honest = try XCTUnwrap(HubKeyFingerprint.of(routingB64: Self.routing, boxB64: Self.box))
        for keyIndex in 0..<2 {
            for byteIndex in [0, 31] {
                var keys = [Data(base64Encoded: Self.routing)!, Data(base64Encoded: Self.box)!]
                keys[keyIndex][byteIndex] ^= 0x01
                let swapped = HubKeyFingerprint.of(routingB64: keys[0].base64EncodedString(),
                                                   boxB64: keys[1].base64EncodedString())
                XCTAssertNotEqual(swapped, honest,
                                  "a flipped bit in key \(keyIndex) byte \(byteIndex) went unnoticed")
            }
        }
    }

    func testShapeIsTenCharactersInTwoGroupsFromTheNoConfusablesAlphabet() throws {
        let got = try XCTUnwrap(HubKeyFingerprint.of(routingB64: Self.routing, boxB64: Self.box))
        XCTAssertEqual(got.count, 11)
        XCTAssertEqual(Array(got)[5], "-")
        let body = got.replacingOccurrences(of: "-", with: "")
        XCTAssertEqual(body.count, HubKeyFingerprint.length)
        XCTAssertTrue(body.allSatisfy { PairCode.alphabet.contains($0) })
        // Read aloud and compared by eye, so the confusable characters must not be in it.
        for c in "ILO01" { XCTAssertFalse(PairCode.alphabet.contains(c), "\(c) is confusable") }
    }

    func testAKeyThatIsNotThirtyTwoBytesOfBase64GetsNoFingerprint() {
        // A plausible-looking code for an unusable key would have the customer compare two strings and
        // learn nothing, so there must be no fingerprint at all rather than a fallback.
        let short = Data(repeating: 0, count: 31).base64EncodedString()
        let long = Data(repeating: 0, count: 33).base64EncodedString()
        XCTAssertNil(HubKeyFingerprint.of(routingB64: short, boxB64: Self.box))
        XCTAssertNil(HubKeyFingerprint.of(routingB64: Self.routing, boxB64: long))
        XCTAssertNil(HubKeyFingerprint.of(routingB64: "not base64 at all!", boxB64: Self.box))
        XCTAssertNil(HubKeyFingerprint.of(routingB64: "", boxB64: ""))
    }

    func testAPayloadFromTheRelayGetsTheSameFingerprintAsItsRawKeys() throws {
        let payload = RelayPairingPayload(relayURL: URL(string: "https://relay.example.com")!,
                                          hubRouting: Self.routing, hubBox: Self.box, secret: "s")
        XCTAssertEqual(HubKeyFingerprint.of(payload: payload),
                       HubKeyFingerprint.of(routingB64: Self.routing, boxB64: Self.box))
    }

    /// The scenario, written out: a relay that answers a pair-code lookup with its OWN keypair.
    func testARelayThatSubstitutesItsOwnKeysCannotMatchTheHubsFingerprint() throws {
        let hubFingerprint = try XCTUnwrap(HubKeyFingerprint.of(routingB64: Self.routing, boxB64: Self.box))
        // A relay minting fresh keys cannot choose what fingerprint they produce.
        for _ in 0..<50 {
            let rogueRouting = Data((0..<32).map { _ in UInt8.random(in: 0...255) }).base64EncodedString()
            let rogueBox = Data((0..<32).map { _ in UInt8.random(in: 0...255) }).base64EncodedString()
            XCTAssertNotEqual(HubKeyFingerprint.of(routingB64: rogueRouting, boxB64: rogueBox),
                              hubFingerprint)
        }
    }
}
