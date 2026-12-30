import CryptoKit
import Foundation

/// Who is at an address on the Wi-Fi, asked before anything is sent to it, and how to talk to it from then on.
///
/// THREAT MODEL, stated so it is not reviewed against one it never claimed. This stops the phone sending its token to the
/// wrong machine (another PrinterPilot Mac, an address the router reassigned), and, once the Mac has an encrypted door, stops
/// anyone else on the network reading or changing what the two say. It is not a defence against someone who holds the Mac's
/// private key. A phone meeting an encrypted door for the FIRST time cannot tell a Mac that has none from one whose answer
/// was cut short on the way; after that first time it can, and refuses.
enum HubIdentityCheck {
    /// Must equal `LAN_IDENTITY_CONTEXT` in the hub's server.py. A different string fails every check, loudly.
    static let context = Data("printerpilot.lan.identity.v1".utf8)

    /// Pure: does `sig` prove that the holder of `expectedRouting` signed this nonce, and is the key the one we pinned?
    /// `expectedRouting` comes from the Keychain pairing record, never from the network.
    static func isValid(routing: String, sig: String, nonce: String, expectedRouting: String) -> Bool {
        guard routing == expectedRouting,
              let keyBytes = Data(base64Encoded: routing), keyBytes.count == 32,
              let sigBytes = Data(base64Encoded: sig),
              let key = try? Curve25519.Signing.PublicKey(rawRepresentation: keyBytes) else { return false }
        return key.isValidSignature(sigBytes, for: context + Data(nonce.utf8))
    }

    /// Must equal `lan_tls.CONTEXT` in the hub.
    static let tlsContext = Data("printerpilot.lan.tls.v1".utf8)
    /// Must equal `LAN_BOX_CONTEXT` in the hub's server.py.
    static let boxContext = Data("printerpilot.lan.box.v1".utf8)

    /// What a machine said about itself, every part of it signed by `routing` over the phone's own nonce.
    struct Answer: Equatable {
        var routing: String
        /// The hub's encrypted door, if it has one.
        var door: HubDoor?
        /// The hub signed that it has no encrypted door right now. Not the same as saying nothing about one.
        var noDoor = false
        /// The key a sign-in is sealed to, if the hub can take one.
        var box: String?
    }

    /// Pure. nil unless the holder of `expectedRouting` (or, when that is nil, of the key it names itself) signed this
    /// nonce. `tls` and `box` are believed only with their own signatures; a hub too old for them simply has none.
    static func read(_ data: Data, nonce: String, expectedRouting: String?) -> Answer? {
        guard let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              let routing = obj["routing"] as? String, let sig = obj["sig"] as? String,
              isValid(routing: routing, sig: sig, nonce: nonce, expectedRouting: expectedRouting ?? routing) else { return nil }
        func signed(_ field: String, _ context: Data, _ said: String) -> Bool {
            guard let key = Data(base64Encoded: routing).flatMap({ try? Curve25519.Signing.PublicKey(rawRepresentation: $0) }),
                  let sig = (obj[field] as? String).flatMap({ Data(base64Encoded: $0) }) else { return false }
            return key.isValidSignature(sig, for: context + Data(nonce.utf8) + Data([0]) + Data(said.utf8))
        }
        var out = Answer(routing: routing)
        if let tls = obj["tls"] as? [String: Any], let port = tls["port"] as? Int, let sha = tls["sha256"] as? String,
           (1...65535).contains(port), signed("tls_sig", tlsContext, "\(port):\(sha)") {
            out.door = HubDoor(routing: routing, port: port, sha256: sha)
        } else if obj["tls"] is NSNull {
            out.noDoor = signed("tls_sig", tlsContext, "none")
        }
        if let box = obj["box"] as? String, signed("box_sig", boxContext, box) { out.box = box }
        return out
    }

    /// Asks the machine at `base` to sign a fresh nonce. Sends NO credential: that is the point of doing this first.
    static func ask(_ base: URL, expectedRouting: String?, session: URLSession) async -> Answer? {
        let nonce = UUID().uuidString
        var comps = URLComponents(url: base.appendingPathComponent("v1/lan/identity"), resolvingAgainstBaseURL: false)
        comps?.queryItems = [URLQueryItem(name: "nonce", value: nonce)]
        guard let url = comps?.url else { return nil }
        var req = URLRequest(url: url, timeoutInterval: 3)
        req.httpMethod = "GET"
        guard let (data, resp) = try? await session.data(for: req),
              (resp as? HTTPURLResponse)?.statusCode == 200 else { return nil }
        return read(data, nonce: nonce, expectedRouting: expectedRouting)
    }

    /// Is the machine at `base` the paired Mac, and may this phone use it? Moves the address to its encrypted door on the
    /// way when it has one.
    static func verifyOnNetwork(base: URL, expectedRouting: String, session: URLSession? = nil, tls: HubTLS = .shared) async -> Bool {
        switch await tls.check(base, expecting: expectedRouting, session: session) {
        case .secure, .plain: return true
        case .refused, .lostDoor: return false
        }
    }
}

extension HubTLS {
    enum Reach: Equatable {
        /// Use it, encrypted (`secured(_:)` now says how).
        case secure
        /// Use it as it is: it is the right machine, and it has never offered this phone an encrypted door that works, or
        /// signed that it has none now, or the customer is signing in to it.
        case plain
        /// The right machine, reached encrypted before, and now it cannot be. Send nothing.
        case lostDoor
        /// Not proven to be the right machine, or no answer. Send nothing.
        case refused
    }

    /// Asks who is at a plain address, and settles how to talk to it. No credential is sent.
    ///  * `expecting`: the hub's relay key, when the phone knows it; else the one it met at this address before.
    ///  * `meetingAnew`: the customer is signing in here on purpose, so whichever hub answers is the one they mean.
    @discardableResult
    func check(_ base: URL, expecting: String?, meetingAnew: Bool = false, session given: URLSession? = nil) async -> Reach {
        let session = given ?? self.session
        let known = door(for: base)
        let expected = expecting ?? (meetingAnew ? nil : known?.routing)
        // The door it already has, first: nothing plain is sent while that works.
        if let known, expected == nil || expected == known.routing, let url = Self.address(of: known, at: base),
           await HubIdentityCheck.ask(url, expectedRouting: known.routing, session: session) != nil {
            remember(known, for: base)
            return .secure
        }
        guard let said = await HubIdentityCheck.ask(base, expectedRouting: expected, session: session) else {
            endPlain(base)
            return .refused
        }
        if let door = said.door, let url = Self.address(of: door, at: base) {
            let works = await whileTrying(door, at: base) {
                await HubIdentityCheck.ask(url, expectedRouting: said.routing, session: session) != nil
            }
            if works { remember(door, for: base); return .secure }
        }
        if said.noDoor { usePlainForNow(base, .signed); return .plain }
        // Plain only for the sign-in itself; `signedInAgain` settles it once that has worked.
        if meetingAnew { usePlainForNow(base, .signingIn(routing: said.routing, offered: said.door)); return .plain }
        endPlain(base)
        if customerAllowsPlain(routing: said.routing) { return .plain }
        if hasSecured(routing: said.routing) { return .lostDoor }
        if known != nil { forget(base) }
        return .plain
    }
}
