import Security
import XCTest
@testable import PrinterPilot

/// The Keychain as the stores see it, with access groups, so the move into the shared group can be tested on an unsigned
/// test host (where the real Keychain answers -34018 to everything). One `Vault` can be seen by two "processes": the app
/// (its own group + the shared one) and the notification extension (its own group + the shared one).
final class FakeKeychain: KeychainBackend {
    struct Key: Hashable { let service: String, account: String, group: String }
    final class Vault { var items: [Key: (data: Data, accessible: String)] = [:] }

    let vault: Vault
    let visible: Set<String>
    let defaultGroup: String
    var sharedGroup: String?
    /// Adds into this group fail (an entitlement the profile does not grant, a full Keychain).
    var failAddTo: String?
    /// Adds into this group store different bytes (a read-back that does not match).
    var corruptAddTo: String?
    /// Every read fails as on a phone still locked after a restart.
    var locked = false
    var failDeleteIn: String?
    private(set) var calls: [String] = []

    init(vault: Vault = Vault(), own: String, shared: String?) {
        self.vault = vault
        self.defaultGroup = shared ?? own
        self.visible = Set([own] + (shared.map { [$0] } ?? []))
        self.sharedGroup = shared
    }

    func copies(service: String, account: String) throws -> [KeychainCopy] {
        calls.append("copies")
        if locked { throw KeychainStatus(status: errSecInteractionNotAllowed) }
        return vault.items.filter { $0.key.service == service && $0.key.account == account && visible.contains($0.key.group) }
            .sorted { $0.key.group < $1.key.group }
            .map { KeychainCopy(group: $0.key.group, data: $0.value.data, accessible: $0.value.accessible) }
    }

    func add(service: String, account: String, data: Data, group: String?, accessible: String) -> OSStatus {
        let g = group ?? defaultGroup
        calls.append("add \(g)")
        guard visible.contains(g) else { return -34018 }
        if failAddTo == g { return errSecIO }
        let k = Key(service: service, account: account, group: g)
        if vault.items[k] != nil { return errSecDuplicateItem }
        vault.items[k] = (corruptAddTo == g ? Data("garbled".utf8) : data, accessible)
        return errSecSuccess
    }

    func update(service: String, account: String, data: Data, group: String?) -> OSStatus {
        calls.append("update \(group ?? "*")")
        let keys = vault.items.keys.filter { $0.service == service && $0.account == account && visible.contains($0.group)
            && (group == nil || $0.group == group) }
        if keys.isEmpty { return errSecItemNotFound }
        for k in keys { vault.items[k]!.data = data }
        return errSecSuccess
    }

    func delete(service: String, account: String, group: String?) -> OSStatus {
        calls.append("delete \(group ?? "*")")
        if let g = group, failDeleteIn == g { return errSecIO }
        let keys = vault.items.keys.filter { $0.service == service && $0.account == account && visible.contains($0.group)
            && (group == nil || $0.group == group) }
        if keys.isEmpty { return errSecItemNotFound }
        for k in keys { vault.items[k] = nil }
        return errSecSuccess
    }

    func groups(_ service: String, _ account: String) -> [String] {
        vault.items.keys.filter { $0.service == service && $0.account == account }.map(\.group).sorted()
    }
}

final class SharedKeychainTests: XCTestCase {
    static let legacy = "TEAM.com.owlkaltd.printerpilot"
    static let shared = "TEAM.com.owlkaltd.printerpilot.shared"
    static let extensionOwn = "TEAM.com.owlkaltd.printerpilot.notifications"
    let service = "com.owlkaltd.printerpilot"
    let account = HubSettings.tokenAccount

    /// An install from before this change: the token sits in the app's own group, as every existing phone has it.
    private func oldInstall(_ k: FakeKeychain, token: String = "pp_owners_token",
                            accessible: String = kSecAttrAccessibleAfterFirstUnlock as String) {
        k.vault.items[.init(service: service, account: account, group: Self.legacy)] = (Data(token.utf8), accessible)
    }

    private func app(_ vault: FakeKeychain.Vault = .init(), shared: Bool = true) -> FakeKeychain {
        FakeKeychain(vault: vault, own: Self.legacy, shared: shared ? Self.shared : nil)
    }

    private func settings(_ k: FakeKeychain) -> HubSettings {
        let d = UserDefaults(suiteName: "pp-kc-\(UUID().uuidString)")!
        d.set("mini.local", forKey: HubSettings.addressKey)
        return HubSettings(defaults: d, secrets: KeychainStore(service: service, backend: k))
    }

    // MARK: The move

    func testAnOldItemIsCopiedIntoTheGroupAndTheOldOneGoesOnlyAfterTheCopyReadsBack() {
        let k = app()
        oldInstall(k)
        let s = settings(k)
        XCTAssertEqual(s.token, "pp_owners_token", "the existing install stays signed in")
        XCTAssertTrue(s.isConfigured)
        XCTAssertEqual(k.groups(service, account), [Self.shared], "moved into the shared group, old copy removed")
        let addAt = k.calls.firstIndex(of: "add \(Self.shared)")!
        let deleteAt = k.calls.firstIndex(of: "delete \(Self.legacy)")!
        XCTAssertLessThan(addAt, deleteAt, "copy first, delete after")
        XCTAssertTrue(k.calls[addAt..<deleteAt].contains("copies"), "the copy is read back before the old one is deleted")
        XCTAssertEqual(s.token, "pp_owners_token", "and the next read finds it in the group")
    }

    func testAFailedCopyNeverSignsOwnerOut() {
        let k = app()
        oldInstall(k)
        k.failAddTo = Self.shared
        let s = settings(k)
        XCTAssertEqual(s.token, "pp_owners_token")
        XCTAssertTrue(s.isConfigured, "still signed in")
        XCTAssertEqual(k.groups(service, account), [Self.legacy], "the old item is kept when the copy fails")
        XCTAssertFalse(k.calls.contains { $0.hasPrefix("delete") }, "nothing is deleted when the copy fails")
        XCTAssertEqual(s.token, "pp_owners_token", "and it keeps working on every later read")
    }

    func testACopyThatDoesNotReadBackTheSameKeepsTheOldItem() {
        let k = app()
        oldInstall(k)
        k.corruptAddTo = Self.shared
        let s = settings(k)
        XCTAssertEqual(s.token, "pp_owners_token", "the app keeps reading the bytes it had")
        XCTAssertTrue(k.groups(service, account).contains(Self.legacy), "a mismatched copy never costs the original")
    }

    func testAnOldCopyLeftByAnInterruptedMoveIsTidiedOnlyWhenItIsTheSame() {
        let k = app()
        oldInstall(k)
        k.vault.items[.init(service: service, account: account, group: Self.shared)] =
            (Data("pp_owners_token".utf8), kSecAttrAccessibleAfterFirstUnlock as String)
        XCTAssertEqual(settings(k).token, "pp_owners_token")
        XCTAssertEqual(k.groups(service, account), [Self.shared])

        let k2 = app()
        oldInstall(k2, token: "pp_old")
        k2.vault.items[.init(service: service, account: account, group: Self.shared)] =
            (Data("pp_new".utf8), kSecAttrAccessibleAfterFirstUnlock as String)
        XCTAssertEqual(settings(k2).token, "pp_new", "the group's copy wins")
        XCTAssertEqual(k2.groups(service, account), [Self.shared, Self.legacy].sorted(), "a DIFFERENT old copy is not deleted on a read")
    }

    func testWithNoSharedGroupNothingMovesAndEverythingWorksAsBefore() throws {
        let k = app(shared: false)
        oldInstall(k)
        let s = settings(k)
        XCTAssertEqual(s.token, "pp_owners_token")
        XCTAssertEqual(k.groups(service, account), [Self.legacy])
        try s.setToken("pp_rotated")
        XCTAssertEqual(s.token, "pp_rotated")
        XCTAssertEqual(k.groups(service, account), [Self.legacy])
    }

    func testAWriteGoesToTheGroupAndRemovesTheOldCopyOnlyAfterItSucceeded() throws {
        let k = app()
        oldInstall(k)
        let s = settings(k)
        try s.setToken("pp_new_hub")
        XCTAssertEqual(s.token, "pp_new_hub")
        XCTAssertEqual(k.groups(service, account), [Self.shared])

        let k2 = app()
        oldInstall(k2)
        k2.failAddTo = Self.shared
        let s2 = settings(k2)
        XCTAssertThrowsError(try s2.setToken("pp_new_hub")) { e in
            XCTAssertEqual((e as? HubError)?.message.contains("Keychain"), true, "the same words as before: \(e)")
        }
        XCTAssertEqual(k2.groups(service, account), [Self.legacy], "a failed write leaves the working token where it was")
        XCTAssertEqual(s2.token, "pp_owners_token", "still signed in")
    }

    func testALockedKeychainIsNotAnEmptyOneAndNothingIsWrittenOrDeleted() {
        let k = app()
        oldInstall(k)
        k.locked = true
        XCTAssertEqual(settings(k).token, "", "unreadable reads as no token, as it always did")
        XCTAssertFalse(k.calls.contains { $0.hasPrefix("add") || $0.hasPrefix("delete") })
        XCTAssertEqual(k.groups(service, account), [Self.legacy])
    }

    // MARK: The relay key: the phone's name on the relay

    func testTheRelayKeyMovesKeepsThisDeviceOnlyAndIsNeverReplaced() throws {
        let k = app()
        let mine = RelayIdentity()
        k.vault.items[.init(service: "com.owlkaltd.printerpilot.relay", account: "phone-identity-v1", group: Self.legacy)] =
            (mine.encoded(), kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly as String)
        let store = KeychainRelayIdentityStore(backend: k)
        let loaded = try RelayIdentityProvider.loadOrCreate(store)
        XCTAssertEqual(loaded.routingPublicKeyB64, mine.routingPublicKeyB64, "the same phone, not a new one")
        let moved = k.vault.items[.init(service: "com.owlkaltd.printerpilot.relay", account: "phone-identity-v1", group: Self.shared)]
        XCTAssertEqual(moved?.accessible, kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly as String,
                       "a moved key still never travels to another phone in a backup")
        XCTAssertEqual(k.groups("com.owlkaltd.printerpilot.relay", "phone-identity-v1"), [Self.shared])
        XCTAssertEqual(try RelayIdentityProvider.loadOrCreate(KeychainRelayIdentityStore(backend: k)).routingPublicKeyB64,
                       mine.routingPublicKeyB64)
    }

    func testAFailedRelayKeyMoveKeepsTheOldKeyAndMintsNoNewOne() throws {
        let k = app()
        let mine = RelayIdentity()
        k.vault.items[.init(service: "com.owlkaltd.printerpilot.relay", account: "phone-identity-v1", group: Self.legacy)] =
            (mine.encoded(), kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly as String)
        k.failAddTo = Self.shared
        let loaded = try RelayIdentityProvider.loadOrCreate(KeychainRelayIdentityStore(backend: k))
        XCTAssertEqual(loaded.routingPublicKeyB64, mine.routingPublicKeyB64)
        XCTAssertEqual(k.groups("com.owlkaltd.printerpilot.relay", "phone-identity-v1"), [Self.legacy])
    }

    func testALockedKeychainNeverMintsASecondRelayKey() {
        let k = app()
        k.locked = true
        XCTAssertThrowsError(try RelayIdentityProvider.loadOrCreate(KeychainRelayIdentityStore(backend: k))) {
            XCTAssertEqual($0 as? RelayIdentityError, .unreadable(Int(errSecInteractionNotAllowed)))
        }
        XCTAssertFalse(k.calls.contains { $0.hasPrefix("add") })
    }

    func testAFreshInstallCreatesTheRelayKeyInTheSharedGroup() throws {
        let k = app()
        _ = try RelayIdentityProvider.loadOrCreate(KeychainRelayIdentityStore(backend: k))
        XCTAssertEqual(k.groups("com.owlkaltd.printerpilot.relay", "phone-identity-v1"), [Self.shared])
    }

    // MARK: What the extension can see

    func testTheExtensionSeesTheSignInOnlyAfterTheAppHasMovedIt() throws {
        let vault = FakeKeychain.Vault()
        let appKC = app(vault)
        oldInstall(appKC)
        let extKC = FakeKeychain(vault: vault, own: Self.extensionOwn, shared: Self.shared)
        XCTAssertNil(KeychainStore(service: service, backend: extKC).read(account),
                     "before the app moves it, the extension cannot see the token (it gets no picture, the text still arrives)")
        XCTAssertEqual(settings(appKC).token, "pp_owners_token")
        XCTAssertEqual(KeychainStore(service: service, backend: extKC).read(account), "pp_owners_token")
    }

    func testTheDoorIsSavedOnlyWhenItChangesAndForgottenWithTheHub() {
        let store = MemorySecretStore()
        XCTAssertNil(NotificationDoor.load(store))
        NotificationDoor.save(NotificationDoor(url: "http://mini.local:8095", token: "t"), store)
        XCTAssertEqual(NotificationDoor.load(store), NotificationDoor(url: "http://mini.local:8095", token: "t"))
        NotificationDoor.save(nil, store)
        XCTAssertNil(NotificationDoor.load(store))
    }

    // MARK: The real Keychain, when this host is signed

    /// Starts from an OLD-STYLE item, written explicitly into the app's own group as every existing install has it, and reads it
    /// through the real store. With the shared group available it must move and still read; without one it must stay put and
    /// still read. Either way the sign-in survives. Skipped (narrowly) on an unsigned host, like the other real-Keychain tests.
    func testTheRealKeychainMovesAnOldStyleItemWithoutSigningOut() throws {
        try skipIfTheHostHasNoKeychainEntitlement()
        let real = SecItemKeychain()
        let svc = "com.owlkaltd.printerpilot.tests.move", acct = "token-\(UUID().uuidString)"
        defer { _ = real.delete(service: svc, account: acct, group: nil) }
        guard let shared = real.sharedGroup else {
            XCTAssertEqual(real.add(service: svc, account: acct, data: Data("old".utf8), group: nil,
                                   accessible: kSecAttrAccessibleAfterFirstUnlock as String), errSecSuccess)
            XCTAssertEqual(KeychainStore(service: svc, backend: real).read(acct), "old")
            return
        }
        let prefix = String(shared.dropLast(SharedKeychain.groupSuffix.count))
        let own = prefix + (Bundle.main.bundleIdentifier ?? "com.owlkaltd.printerpilot")
        XCTAssertEqual(real.add(service: svc, account: acct, data: Data("old".utf8), group: own,
                               accessible: kSecAttrAccessibleAfterFirstUnlock as String), errSecSuccess)
        XCTAssertEqual(KeychainStore(service: svc, backend: real).read(acct), "old", "still signed in")
        XCTAssertEqual(try real.copies(service: svc, account: acct).map(\.group), [shared], "moved, old copy gone")
        XCTAssertEqual(KeychainStore(service: svc, backend: real).read(acct), "old")
    }
}
