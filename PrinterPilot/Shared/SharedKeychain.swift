import Foundation
import Security

// THE SIGN-IN, SHARED WITH THE NOTIFICATION EXTENSION (wave 3, picture notifications).
//
// The hub's bearer token, the phone's relay identity, the pairing record and the home-network credential used to live in
// the Keychain with NO access group, which means "this app only": the notification extension that fetches a push's
// picture could not read any of them. They now live in the access group `<team>.com.owlkaltd.printerpilot.shared`, which
// the app and the extension both list in `keychain-access-groups`. Every provisioning profile on the team already grants
// `<team>.*`, so this needs nothing new at Apple.
//
// THE MOVE IS A COPY, AND A FAILED COPY MUST NEVER SIGN ANYONE OUT. Each item moves the first time the app reads it:
//   1. the item is ADDED to the shared group (same bytes, same accessibility);
//   2. it is READ BACK from the shared group and compared;
//   3. only when the read-back matches is the old copy deleted.
// If any step fails the old copy stays where it was and is what the app keeps using. The app then works exactly as before
// and the extension simply cannot see the item, so a push arrives as text without its picture.
//
// Fresh installs and new writes go straight to the shared group. A build with no entitlement (an unsigned test host, or a
// profile that somehow lacks the group) finds no shared group at all and behaves exactly as the app always did.
//
// THREAT MODEL: accidents in ordinary use (an interrupted launch, a locked phone, a profile without the group). Not a
// defence against another app: the group is this team's own.

/// Where secrets live. The real one is the Keychain; tests use an in-memory one.
protocol SecretStore: AnyObject {
    func read(_ account: String) -> String?
    func write(_ value: String, account: String) throws
    func delete(_ account: String)
}

/// A Keychain call that did not succeed, with Apple's status code. `errSecItemNotFound` is never thrown: missing is nil.
struct KeychainStatus: Error, Equatable {
    let status: OSStatus
    var message: String { "Keychain write failed (\(status))." }
}

/// One copy of a generic-password item, as found, in whichever access group holds it.
struct KeychainCopy: Equatable {
    var group: String
    var data: Data
    /// `kSecAttrAccessible`, so a moved copy keeps the old one's rule (a relay key stays this-device-only).
    var accessible: String?
}

/// The four Keychain operations the stores need, so the move can be tested without a signed test host (every agent and CI
/// run builds the tests unsigned, where the real Keychain answers -34018 to everything).
protocol KeychainBackend: AnyObject {
    /// The shared access group, or nil when this process cannot use one.
    var sharedGroup: String? { get }
    /// Every copy of the item this process can see. Empty when there is none. Throws on anything else (a locked phone).
    func copies(service: String, account: String) throws -> [KeychainCopy]
    /// `group` nil = the process's default group.
    func add(service: String, account: String, data: Data, group: String?, accessible: String) -> OSStatus
    /// `group` nil = every copy.
    func update(service: String, account: String, data: Data, group: String?) -> OSStatus
    /// `group` nil = every copy.
    func delete(service: String, account: String, group: String?) -> OSStatus
}

/// The rules of the move, over any backend. Pure apart from the backend it is given.
enum SharedKeychain {
    /// The group's name without the team prefix, as written in the entitlements.
    static let groupSuffix = "com.owlkaltd.printerpilot.shared"

    /// The item's bytes, or nil when there is none. Moves an old copy into the shared group on the way (see the file
    /// comment); whatever happens to the move, the bytes returned are the ones the app had.
    static func read(_ b: KeychainBackend, service: String, account: String) throws -> Data? {
        let all = try b.copies(service: service, account: account)
        guard let shared = b.sharedGroup else { return all.first?.data }
        if let moved = all.first(where: { $0.group == shared }) {
            // A copy left behind by a move whose delete did not happen: tidied now, but ONLY when it is the same bytes.
            for old in all where old.group != shared && old.data == moved.data {
                _ = b.delete(service: service, account: account, group: old.group)
            }
            return moved.data
        }
        guard let old = all.first else { return nil }
        move(b, service: service, account: account, old: old, to: shared)
        return old.data
    }

    /// Copy, read back, and only then delete. Returns true when the item now lives only in the shared group.
    @discardableResult
    static func move(_ b: KeychainBackend, service: String, account: String, old: KeychainCopy, to shared: String) -> Bool {
        let accessible = old.accessible ?? (kSecAttrAccessibleAfterFirstUnlock as String)
        let added = b.add(service: service, account: account, data: old.data, group: shared, accessible: accessible)
        guard added == errSecSuccess || added == errSecDuplicateItem else { return false }
        guard let back = try? b.copies(service: service, account: account).first(where: { $0.group == shared }),
              back.data == old.data else { return false }
        return b.delete(service: service, account: account, group: old.group) == errSecSuccess
    }

    /// Writes the value. In the shared group when there is one: updated in place, or added. Old copies elsewhere are
    /// removed only AFTER the new one is safely written. A failed write throws and leaves every existing copy untouched.
    static func write(_ b: KeychainBackend, service: String, account: String, data: Data, accessible: String) throws {
        let group = b.sharedGroup
        var status = b.update(service: service, account: account, data: data, group: group)
        if status == errSecItemNotFound {
            status = b.add(service: service, account: account, data: data, group: group, accessible: accessible)
        }
        guard status == errSecSuccess else { throw KeychainStatus(status: status) }
        guard let group else { return }
        for old in (try? b.copies(service: service, account: account)) ?? [] where old.group != group {
            _ = b.delete(service: service, account: account, group: old.group)
        }
    }

    /// Adds only when nothing is there (the relay identity: never overwritten). True = added; false = one already existed.
    static func createIfAbsent(_ b: KeychainBackend, service: String, account: String, data: Data,
                               accessible: String) throws -> Bool {
        if try !b.copies(service: service, account: account).isEmpty { return false }
        let status = b.add(service: service, account: account, data: data, group: b.sharedGroup, accessible: accessible)
        switch status {
        case errSecSuccess: return true
        case errSecDuplicateItem: return false
        default: throw KeychainStatus(status: status)
        }
    }
}

/// The real Keychain.
final class SecItemKeychain: KeychainBackend {
    static let shared = SecItemKeychain()

    private let lock = NSLock()
    /// nil = not asked yet (or the last probe could not run); .some(nil) = this process has no shared group.
    private var resolved: String??
    private let synchronizable: Bool?

    /// `synchronizable` nil = not part of the query (the hub token's items never set it); false = the relay identity's.
    init(synchronizable: Bool? = nil) { self.synchronizable = synchronizable }

    /// Found by adding a throwaway item with no group and reading back where the Keychain put it: the first entry of
    /// `keychain-access-groups`, with the team prefix filled in. Only an answer that IS our group is believed. A probe that
    /// could not run (a phone still locked at launch) is not remembered, so the next read asks again.
    var sharedGroup: String? {
        lock.lock(); defer { lock.unlock() }
        if let resolved { return resolved }
        let (group, settled) = Self.probeGroup()
        if settled { resolved = .some(group) }
        return group
    }

    /// (the group, whether that answer is final). A probe the Keychain refused is not final.
    static func probeGroup() -> (String?, Bool) {
        let base: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                   kSecAttrService as String: "com.owlkaltd.printerpilot.group-probe",
                                   kSecAttrAccount as String: "probe-\(UUID().uuidString)"]
        var add = base
        add[kSecValueData as String] = Data("probe".utf8)
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlock
        add[kSecReturnAttributes as String] = true
        var out: AnyObject?
        let status = SecItemAdd(add as CFDictionary, &out)
        SecItemDelete(base as CFDictionary)
        // -34018: this process has no Keychain entitlement at all (an unsigned test host). Final: it will not grow one.
        if status == -34018 { return (nil, true) }
        guard status == errSecSuccess, let attrs = out as? [String: Any],
              let group = attrs[kSecAttrAccessGroup as String] as? String else { return (nil, false) }
        return (group.hasSuffix("." + SharedKeychain.groupSuffix) ? group : nil, true)
    }

    private func base(_ service: String, _ account: String, _ group: String?) -> [String: Any] {
        var q: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                kSecAttrService as String: service,
                                kSecAttrAccount as String: account]
        if let synchronizable { q[kSecAttrSynchronizable as String] = synchronizable }
        if let group { q[kSecAttrAccessGroup as String] = group }
        return q
    }

    func copies(service: String, account: String) throws -> [KeychainCopy] {
        var q = base(service, account, nil)
        q[kSecReturnData as String] = true
        q[kSecReturnAttributes as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitAll
        var out: AnyObject?
        let status = SecItemCopyMatching(q as CFDictionary, &out)
        if status == errSecItemNotFound { return [] }
        guard status == errSecSuccess else { throw KeychainStatus(status: status) }
        let rows = (out as? [[String: Any]]) ?? []
        return rows.compactMap { r in
            guard let data = r[kSecValueData as String] as? Data else { return nil }
            return KeychainCopy(group: r[kSecAttrAccessGroup as String] as? String ?? "",
                                data: data, accessible: r[kSecAttrAccessible as String] as? String)
        }
    }

    func add(service: String, account: String, data: Data, group: String?, accessible: String) -> OSStatus {
        var q = base(service, account, group)
        q[kSecValueData as String] = data
        q[kSecAttrAccessible as String] = accessible
        return SecItemAdd(q as CFDictionary, nil)
    }

    func update(service: String, account: String, data: Data, group: String?) -> OSStatus {
        SecItemUpdate(base(service, account, group) as CFDictionary, [kSecValueData as String: data] as CFDictionary)
    }

    func delete(service: String, account: String, group: String?) -> OSStatus {
        SecItemDelete(base(service, account, group) as CFDictionary)
    }
}

/// A `SecretStore` on the Keychain, in the shared group (see the file comment).
final class KeychainStore: SecretStore {
    private let service: String
    private let backend: KeychainBackend
    init(service: String = "com.owlkaltd.printerpilot", backend: KeychainBackend = SecItemKeychain.shared) {
        self.service = service
        self.backend = backend
    }

    func read(_ account: String) -> String? {
        guard let d = try? SharedKeychain.read(backend, service: service, account: account) else { return nil }
        return String(data: d, encoding: .utf8)
    }

    func write(_ value: String, account: String) throws {
        try SharedKeychain.write(backend, service: service, account: account, data: Data(value.utf8),
                                 accessible: kSecAttrAccessibleAfterFirstUnlock as String)
    }

    func delete(_ account: String) { _ = backend.delete(service: service, account: account, group: nil) }
}

final class MemorySecretStore: SecretStore {
    private var items: [String: String] = [:]
    func read(_ account: String) -> String? { items[account] }
    func write(_ value: String, account: String) throws { items[account] = value }
    func delete(_ account: String) { items[account] = nil }
}

// MARK: - The home-network door, for the notification extension

/// WHERE THE EXTENSION KNOCKS FIRST. The address and token the app last used on the home network, so a push's picture can
/// be fetched straight from the Mac when the phone is at home; otherwise the extension goes through the relay. Kept in the
/// shared Keychain group rather than an App Group: it carries a bearer token, and a Keychain item is the place for one
/// (it also means the extension needs no App Group, which Apple's API cannot assign to a new bundle id).
struct NotificationDoor: Codable, Equatable {
    var url: String
    var token: String

    static let service = "com.owlkaltd.printerpilot.notify"
    static let account = "lan-door"

    static func load(_ store: SecretStore = KeychainStore(service: service)) -> NotificationDoor? {
        guard let text = store.read(account), let d = text.data(using: .utf8) else { return nil }
        return try? JSONDecoder().decode(NotificationDoor.self, from: d)
    }

    /// Saves only when it changed, so a route check every 20 s does not rewrite the Keychain every 20 s.
    static func save(_ door: NotificationDoor?, _ store: SecretStore = KeychainStore(service: service)) {
        guard let door else { store.delete(account); return }
        if load(store) == door { return }
        guard let d = try? JSONEncoder().encode(door) else { return }
        try? store.write(String(decoding: d, as: UTF8.self), account: account)
    }
}
