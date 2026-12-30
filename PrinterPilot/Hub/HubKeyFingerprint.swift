import CryptoKit
import Foundation

/// A short, human-comparable name for a hub's PUBLIC KEYS, so a customer can see that the keys the
/// phone received are the keys the Mac actually has.
///
/// THE HOLE THIS CLOSES. On the pair-by-code route the hub's keys reach the phone FROM THE RELAY:
/// `PairCode.lookup` POSTs the 12 characters to `/pair-code/lookup` and the relay answers with the
/// deeplink, whose `desktop` (routing) and `desktop_box` (X25519) values the phone then trusts.
/// `PairCode.payload(fromDeeplink:)` validates them only as "32 bytes of base64", so at that ONE
/// moment a dishonest or compromised relay could answer with its own keypair, pair itself with the
/// Mac, and sit in the middle reading everything afterwards. Nothing later would notice: after
/// pairing the key is pinned in the Keychain, so steady state is sound. It is a one-moment hole, and
/// it is the one that undercuts the end-to-end encryption promise made to customers.
///
/// The LAN and QR routes are unaffected — there the payload comes straight off the Mac — but they
/// show the same fingerprint, because a check the customer only meets in the risky case is a check
/// they have never practised.
///
/// WHY A FINGERPRINT AND NOT SOMETHING CLEVERER. The relay cannot be asked to police this: it is the
/// thing being distrusted. The two ends have no shared secret before pairing, which is the whole
/// point of pairing. So the customer carries one bit of information across a channel the relay cannot
/// touch — their own eyes, looking at two screens. That needs no relay change, which is also why it
/// is safe to ship while an App Store review is in flight.
///
/// WHAT IT DOES NOT DO: nothing forces the customer to look. This makes substitution DETECTABLE by
/// someone who compares, not impossible. Pinning the key on first use already stops a later swap.
enum HubKeyFingerprint {
    /// Domain separation, so this digest can never be confused with any other the product computes.
    /// Versioned because changing the derivation changes what two screens show, and two PrinterPilots
    /// that disagree would teach customers to ignore a mismatch.
    static let context = Data("printerpilot.hub.key.v1".utf8)

    /// 10 characters, in two groups of five. The alphabet is `PairCode.alphabet`: 31 symbols with
    /// `I`, `L`, `O`, `0` and `1` already removed, because this is read aloud and compared by eye.
    ///
    /// 31^10 is about 2^49.5. That is the cost to an attacker of GRINDING a keypair whose fingerprint
    /// matches a hub's — they cannot choose the target's fingerprint, so a near miss is no use. Ten
    /// characters is the length chosen for a glance; 64 hex characters is more bits and gets compared
    /// by nobody, which is fewer bits in practice.
    static let length = 10

    /// `routingB64` and `boxB64` are the payload's `hub` and `box` — both 32-byte X25519/Ed25519
    /// public keys, base64. BOTH are covered: they arrive by the same route, so authenticating one
    /// and not the other would leave the other substitutable.
    ///
    /// Nil if either key is not 32 bytes of base64. A fingerprint is never invented for a key that
    /// failed to parse: showing a plausible-looking code for an unusable key is worse than showing
    /// none, because the customer would compare two strings and learn nothing.
    static func of(routingB64: String, boxB64: String) -> String? {
        guard let routing = Data(base64Encoded: routingB64), routing.count == 32,
              let box = Data(base64Encoded: boxB64), box.count == 32
        else { return nil }
        var digest = SHA256()
        digest.update(data: context)
        digest.update(data: routing)
        digest.update(data: box)
        return encode(Data(digest.finalize()))
    }

    static func of(payload: RelayPairingPayload) -> String? {
        of(routingB64: payload.hubRouting, boxB64: payload.hubBox)
    }

    /// The first eight bytes of the digest, big-endian, written base-31 in the no-confusables
    /// alphabet. Taken from a UInt64 rather than byte-by-byte on purpose: `byte % 31` would make the
    /// first eight symbols of the alphabet 12% more likely than the rest, and a fingerprint with a
    /// visible skew is a fingerprint with fewer bits than its length claims. The residual bias from
    /// 2^64 mod 31^10 is under one part in 10^10.
    private static func encode(_ digest: Data) -> String {
        let alphabet = Array(PairCode.alphabet)
        var n = digest.prefix(8).reduce(UInt64(0)) { ($0 << 8) | UInt64($1) }
        let radix = UInt64(alphabet.count)
        var out: [Character] = []
        for _ in 0..<length {
            out.append(alphabet[Int(n % radix)])
            n /= radix
        }
        let s = String(out)
        let mid = s.index(s.startIndex, offsetBy: length / 2)
        return "\(s[s.startIndex..<mid])-\(s[mid...])"
    }
}
