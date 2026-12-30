import CryptoKit
import Foundation
import Security

/// The phone's identity on the relay: one ed25519 key (routing; signs the relay's challenge) and one
/// Curve25519 key (box; the end-to-end encryption). Same shape as the hub's `relay_identity.py`.
///
/// WHAT THE PHONE'S KEY IS: the phone's name on the relay and the thing the hub's pairing grants access to.
/// Losing it unpairs the phone; replacing it quietly would do the same with no message anywhere. So:
///  * a missing item is created, once, and never overwritten (`SecItemAdd` refuses a duplicate);
///  * an item that exists but cannot be used is a LOUD failure and is never replaced;
///  * a Keychain that cannot be READ right now (locked, interaction not allowed) is NOT "missing". Only
///    `errSecItemNotFound` means missing, so a background launch before first unlock cannot mint a second identity.
struct RelayIdentity {
    let signing: Curve25519.Signing.PrivateKey
    let box: Curve25519.KeyAgreement.PrivateKey

    init(signing: Curve25519.Signing.PrivateKey = .init(), box: Curve25519.KeyAgreement.PrivateKey = .init()) {
        self.signing = signing
        self.box = box
    }

    var routingPublicKeyB64: String { signing.publicKey.rawRepresentation.base64EncodedString() }
    var boxPublicKeyB64: String { box.publicKey.rawRepresentation.base64EncodedString() }

    /// The relay verifies a signature over the challenge STRING's UTF-8 bytes (auth.rs `verify_hello`).
    func signChallenge(_ challenge: String) throws -> String {
        try signing.signature(for: Data(challenge.utf8)).base64EncodedString()
    }

    /// Never includes a private half.
    var shortName: String { String(routingPublicKeyB64.prefix(8)) }

    // MARK: Storage form: the hub's identity file, `{"v":1,"signing_seed_b64":..,"box_seed_b64":..}`

    func encoded() -> Data {
        let doc: [String: Any] = ["v": 1,
                                  "signing_seed_b64": signing.rawRepresentation.base64EncodedString(),
                                  "box_seed_b64": box.rawRepresentation.base64EncodedString()]
        return (try? JSONSerialization.data(withJSONObject: doc, options: [.sortedKeys])) ?? Data()
    }

    static func decode(_ data: Data) throws -> RelayIdentity {
        guard let doc = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              let s = (doc["signing_seed_b64"] as? String).flatMap({ Data(base64Encoded: $0) }), s.count == 32,
              let b = (doc["box_seed_b64"] as? String).flatMap({ Data(base64Encoded: $0) }), b.count == 32,
              let signing = try? Curve25519.Signing.PrivateKey(rawRepresentation: s),
              let box = try? Curve25519.KeyAgreement.PrivateKey(rawRepresentation: b)
        else { throw RelayIdentityError.damaged }
        return RelayIdentity(signing: signing, box: box)
    }
}

enum RelayIdentityError: Error, Equatable {
    /// The stored identity exists and cannot be used. It is NOT replaced: a new identity is a different phone.
    case damaged
    /// The store could not be read right now. Not the same as missing; nothing is created.
    case unreadable(Int)
    case unwritable(Int)

    var message: String {
        switch self {
        case .damaged: return "This phone's secure pairing key is damaged. Pair it with your Mac again."
        case .unreadable: return "This phone's secure storage can't be read right now. Unlock the phone and try again."
        case .unwritable: return "This phone couldn't save its secure pairing key."
        }
    }
}

protocol RelayIdentityStore: AnyObject {
    /// nil = there is genuinely no item. Anything else that stops a read THROWS.
    func load() throws -> Data?
    /// Stores `data` only if nothing is there. Returns false if an item already existed (and leaves it alone).
    func createIfAbsent(_ data: Data) throws -> Bool
}

enum RelayIdentityProvider {
    static func loadOrCreate(_ store: RelayIdentityStore) throws -> RelayIdentity {
        if let existing = try store.load() { return try RelayIdentity.decode(existing) }
        let fresh = RelayIdentity()
        if try store.createIfAbsent(fresh.encoded()) { return fresh }
        // Lost a race with another launch: the winner's key is THE key.
        guard let winner = try store.load() else { throw RelayIdentityError.unreadable(Int(errSecItemNotFound)) }
        return try RelayIdentity.decode(winner)
    }
}

/// The Keychain item. `AfterFirstUnlockThisDeviceOnly` and not synchronizable, deliberately:
///  * It SURVIVES deleting and reinstalling the app (iOS keeps Keychain items), so a reinstall does not
///    unpair the phone. The pairing record lives in the Keychain beside it for the same reason.
///  * It does NOT travel in a backup to a different phone: a new phone is a new identity and pairs again,
///    rather than two phones claiming one key.
///  * Readable while the phone is locked after the first unlock, so background work can still use it.
///  * In the Keychain group the notification extension shares (`SharedKeychain.swift`), so a push's picture can be
///    fetched through the relay. An existing key is COPIED there the first time it is read, and the old copy goes only
///    after the copy reads back the same: the key is the phone's name on the relay, and losing it would unpair the phone.
final class KeychainRelayIdentityStore: RelayIdentityStore {
    private let service: String, account: String
    private let backend: KeychainBackend
    init(service: String = "com.owlkaltd.printerpilot.relay", account: String = "phone-identity-v1",
         backend: KeychainBackend = SecItemKeychain.relay) {
        self.service = service
        self.account = account
        self.backend = backend
    }

    func load() throws -> Data? {
        do { return try SharedKeychain.read(backend, service: service, account: account) }
        catch let k as KeychainStatus { throw RelayIdentityError.unreadable(Int(k.status)) }
    }

    func createIfAbsent(_ data: Data) throws -> Bool {
        do {
            return try SharedKeychain.createIfAbsent(backend, service: service, account: account, data: data,
                                                     accessible: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly as String)
        } catch let k as KeychainStatus { throw RelayIdentityError.unwritable(Int(k.status)) }
    }
}

extension SecItemKeychain {
    /// The relay identity's items are queried as not synchronizable, as they always were.
    static let relay = SecItemKeychain(synchronizable: false)
}

final class MemoryRelayIdentityStore: RelayIdentityStore {
    var data: Data?
    init(_ data: Data? = nil) { self.data = data }
    func load() throws -> Data? { data }
    func createIfAbsent(_ new: Data) throws -> Bool {
        if data != nil { return false }
        data = new
        return true
    }
}

// MARK: - The hub this phone is paired with

/// What pairing teaches the phone: where the relay is and which hub (routing key + box key) to talk to.
/// `phoneRouting` ties the record to the identity that made it, so a record that outlives its key
/// (restored to a different phone) reads as "not paired" rather than as a pairing that silently never answers.
struct PairedHub: Codable, Equatable {
    var relayURL: String
    var hubRouting: String
    var hubBox: String
    var phoneRouting: String
    var label: String = "Your Mac"
    var pairedAt: Date = Date()
}

protocol PairedHubStore: AnyObject {
    func load(for identity: RelayIdentity) -> PairedHub?
    func save(_ hub: PairedHub) throws
    func clear()
}

final class SecretPairedHubStore: PairedHubStore {
    static let account = "relay-paired-hub"
    private let secrets: SecretStore
    init(secrets: SecretStore = KeychainStore(service: "com.owlkaltd.printerpilot.relay")) { self.secrets = secrets }

    func load(for identity: RelayIdentity) -> PairedHub? {
        guard let text = secrets.read(Self.account), let data = text.data(using: .utf8),
              let hub = try? JSONDecoder().decode(PairedHub.self, from: data),
              hub.phoneRouting == identity.routingPublicKeyB64 else { return nil }
        return hub
    }

    func save(_ hub: PairedHub) throws {
        let data = try JSONEncoder().encode(hub)
        try secrets.write(String(decoding: data, as: UTF8.self), account: Self.account)
    }

    func clear() { secrets.delete(Self.account) }
}
