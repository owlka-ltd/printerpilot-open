import CryptoKit
import Foundation

/// Pairing the phone with a hub through the relay. Wire shape is the hub's `_on_pair_attempt` and the test
/// client's `PhoneClient.pair`: the phone sends ONE envelope whose ciphertext is `phone_box_pubkey(32) || sealed body`,
/// sealed to the hub's box key, carrying the one-time secret from `pair-relay`. The hub answers `pair-ok` or
/// `pair-refused`, sealed. The relay sees the phone's public box key and nothing else.
struct RelayPairingPayload: Equatable {
    var relayURL: URL
    var hubRouting: String
    var hubBox: String
    var secret: String

    /// The JSON the hub's `pair-relay` prints: `{"v":1,"relay":..,"hub":..,"box":..,"secret":..}`.
    /// Tolerates the explanatory line `pair-relay` prints before it: the JSON object is taken from the first `{`.
    static func parse(_ text: String) throws -> RelayPairingPayload {
        guard let start = text.firstIndex(of: "{"), let end = text.lastIndex(of: "}"), start < end,
              let obj = RelayJSON.object(String(text[start...end])),
              obj["v"] as? Int == 1,
              let relay = (obj["relay"] as? String).flatMap({ URL(string: $0) }),
              ["https", "http"].contains(relay.scheme?.lowercased() ?? ""), relay.host != nil,
              let hub = obj["hub"] as? String, Data(base64Encoded: hub)?.count == 32,
              let box = obj["box"] as? String, Data(base64Encoded: box)?.count == 32,
              let secret = obj["secret"] as? String, !secret.isEmpty
        else { throw RelayPairingError.badPayload }
        return RelayPairingPayload(relayURL: relay, hubRouting: hub, hubBox: box, secret: secret)
    }
}

enum RelayPairingError: Error, Equatable {
    case badPayload
    case refused(String)
    case noAnswer
    case link(String)

    var message: String {
        switch self {
        case .badPayload: return "That pairing code isn't one this app recognises."
        case .refused(let m): return m
        case .noAnswer: return "Your Mac didn't answer. Check it is on, awake and online, then try again."
        case .link(let m): return m
        }
    }
}

/// What the phone shows the hub to be let in. Both are sealed to the hub's box key before they leave the phone.
enum PairCredential: Equatable {
    /// The one-time secret from `pair-relay`, or the 12-character code's deeplink.
    case secret(String)
    /// An identity token whose `nonce` binds (this phone's routing key, this phone's box key, the hub's routing key).
    /// See `AccountBinding`. The hub will accept it only from the account that owns it, and can never be CLAIMED by it.
    case account(provider: String, identityToken: String)
}

enum RelayPairing {
    /// Pairs by account. The entry came from the relay's directory, so it holds public keys and no secret.
    static func pairByAccount(entry: HubDirectoryEntry, provider: String, identityToken: String,
                              identity: RelayIdentity, link: RelayLink, store: PairedHubStore,
                              label: String = "iPhone", timeout: TimeInterval = 20, resendEvery: TimeInterval = 5,
                              sleep: @escaping @Sendable (TimeInterval) async throws -> Void = RelayTime.sleep) async throws -> PairedHub {
        let payload = RelayPairingPayload(relayURL: entry.relayURL, hubRouting: entry.hubRouting, hubBox: entry.hubBox, secret: "")
        return try await pair(payload: payload, identity: identity, link: link, store: store, label: label,
                              timeout: timeout, resendEvery: resendEvery, sleep: sleep,
                              credential: .account(provider: provider, identityToken: identityToken))
    }

    /// Connects, pairs, and on success saves the record. Nothing is saved on any failure.
    static func pair(payload: RelayPairingPayload, identity: RelayIdentity, link: RelayLink,
                     store: PairedHubStore, label: String = "iPhone",
                     timeout: TimeInterval = 20, resendEvery: TimeInterval = 5,
                     sleep: @escaping @Sendable (TimeInterval) async throws -> Void = RelayTime.sleep,
                     credential: PairCredential? = nil) async throws -> PairedHub {
        guard let hubBox = Data(base64Encoded: payload.hubBox) else { throw RelayPairingError.badPayload }
        let socket: RelaySocket
        do { socket = try await RelayHandshake.connect(link: link, identity: identity, sleep: sleep) }
        catch let e as RelayLinkError { throw RelayPairingError.link(e.message) }
        catch { throw RelayPairingError.link("Can't reach the PrinterPilot relay. Check your internet connection.") }
        defer { socket.close() }

        func sendPair() async throws {
            var body: [String: Any] = ["k": "pair", "routing": identity.routingPublicKeyB64, "label": label]
            // Lets the hub retire this phone's earlier pairings instead of keeping every old one alive. A hub that
            // does not know the field ignores it, so this is safe against an older hub.
            if let installID = InstallID.current() { body["install_id"] = installID }
            switch credential ?? .secret(payload.secret) {
            case .secret(let secret): body["secret"] = secret
            case .account(let provider, let token): body["provider"] = provider; body["identity_token"] = token
            }
            let plain = try JSONSerialization.data(withJSONObject: body)
            let sealed = try RelayCrypto.seal(plain, own: identity.box, peerBoxPublic: hubBox)
            let blob = identity.box.publicKey.rawRepresentation + sealed.ciphertext
            try await socket.send(RelayJSON.text(["type": "envelope", "to": payload.hubRouting,
                                                  "nonce_b64": sealed.nonce.base64EncodedString(),
                                                  "ciphertext_b64": blob.base64EncodedString()]))
        }
        try await sendPair()
        // The relay does not park a frame with no `mid`, so a pairing sent while the hub is briefly away is simply
        // lost. The hub treats a repeat from an already-paired phone as "say pair-ok again", so repeating is safe.
        let resender = Task {
            while !Task.isCancelled {
                try await sleep(resendEvery)
                try await sendPair()
            }
        }
        defer { resender.cancel() }

        let hubRouting = payload.hubRouting, hubBoxB64 = payload.hubBox, ownBox = identity.box
        do {
            try await RelayTime.race(timeout: timeout, sleep: sleep) { () -> Void in
                while true {
                    let text = try await socket.receive()
                    guard let f = RelayJSON.object(text), f["type"] as? String == "envelope",
                          f["from"] as? String == hubRouting,
                          let n = f["nonce_b64"] as? String, let c = f["ciphertext_b64"] as? String,
                          let plain = try? RelayCrypto.openB64(nonce: n, ciphertext: c, own: ownBox, peerBoxPublicB64: hubBoxB64),
                          let frame = RelayJSON.object(String(decoding: plain, as: UTF8.self))
                    else { continue }
                    switch frame["k"] as? String {
                    case "pair-ok": return
                    case "pair-refused":
                        let reason = (frame["reason"] as? String) ?? "That pairing code is wrong or has expired."
                        let fix = (frame["fix"] as? String) ?? ""
                        throw RelayPairingError.refused(fix.isEmpty ? reason : "\(reason) \(fix)")
                    default: continue
                    }
                }
            }
        } catch RelayLinkError.timedOut {
            throw RelayPairingError.noAnswer
        } catch let e as RelayPairingError {
            throw e
        } catch {
            throw RelayPairingError.link("The connection to the relay dropped while pairing. Try again.")
        }

        let paired = PairedHub(relayURL: payload.relayURL.absoluteString, hubRouting: payload.hubRouting,
                               hubBox: payload.hubBox, phoneRouting: identity.routingPublicKeyB64)
        try store.save(paired)
        return paired
    }
}


/// A random id made once and kept in the Keychain beside the relay identity, so it survives deleting and reinstalling the app.
/// It names the install, not the person: it is random and carries nothing else. nil if the Keychain cannot be written.
enum InstallID {
    static func current(store: SecretStore = KeychainStore(service: "com.owlkaltd.printerpilot.relay")) -> String? {
        let account = "install-id-v1"
        if let existing = store.read(account), !existing.isEmpty { return existing }
        let fresh = UUID().uuidString
        do { try store.write(fresh, account: account) } catch { return nil }
        return fresh
    }
}
