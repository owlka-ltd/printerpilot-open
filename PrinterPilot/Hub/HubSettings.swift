import Foundation

// `SecretStore`, `KeychainStore` and `MemorySecretStore` live in `Shared/SharedKeychain.swift`, which the notification
// extension compiles too: the hub token is kept in the Keychain group the two share.

/// Hub address (UserDefaults, key `hubAddress`) and pair token (Keychain).
/// This is the ONE place the hub host is configured; push registration reads it from here.
final class HubSettings {
    static let addressKey = "hubAddress"
    static let hubNameKey = "hubName"
    static let tokenAccount = "hub-pair-token"
    static let defaultPort = 8095

    private let defaults: UserDefaults
    private let secrets: SecretStore

    init(defaults: UserDefaults = .standard, secrets: SecretStore = KeychainStore()) {
        self.defaults = defaults
        self.secrets = secrets
    }

    var address: String {
        get { defaults.string(forKey: Self.addressKey) ?? "" }
        set {
            let new = newValue.trimmingCharacters(in: .whitespacesAndNewlines)
            // A name belongs to the hub it came from. Pointing the app at a different address by hand must not
            // leave "Connected to My Mac" over some other machine.
            if new != address { defaults.removeObject(forKey: Self.hubNameKey) }
            defaults.set(new, forKey: Self.addressKey)
        }
    }

    /// The name of the hub that ACCEPTED this phone ("My Mac"), as that hub gave it. Empty when the phone
    /// was connected by hand, where the address is all there is.
    var hubName: String { defaults.string(forKey: Self.hubNameKey) ?? "" }

    /// Who is signed in, as Apple gave it. Empty when unknown, which is the normal case for anyone who
    /// signed in before the app started asking, and for anyone who chose to hide their name.
    ///
    /// Kept on the PHONE and never sent to the hub. The hub identifies people by Apple's subject id and
    /// has no use for a name; this exists so the customer sees themselves in Settings instead of a URL.
    var signedInName: String {
        get { defaults.string(forKey: Self.signedInNameKey) ?? "" }
        set { defaults.set(newValue, forKey: Self.signedInNameKey) }
    }
    private static let signedInNameKey = "signedInName"

    var token: String {
        get { secrets.read(Self.tokenAccount) ?? "" }
    }

    func setToken(_ value: String) throws {
        let t = value.trimmingCharacters(in: .whitespacesAndNewlines)
        if t.isEmpty { secrets.delete(Self.tokenAccount); return }
        do { try secrets.write(t, account: Self.tokenAccount) } catch let k as KeychainStatus {
            throw HubError.transport(k.message)
        }
    }

    /// Saves a hub found by signing in: the token first, then the address, so a Keychain failure leaves the
    /// previous (working) setup exactly as it was.
    func connect(address: String, token: String, hubName: String? = nil) throws {
        try setToken(token)
        self.address = address
        if let name = hubName?.trimmingCharacters(in: .whitespacesAndNewlines), !name.isEmpty {
            defaults.set(name, forKey: Self.hubNameKey)
        } else {
            defaults.removeObject(forKey: Self.hubNameKey)
        }
    }

    var isConfigured: Bool { baseURL != nil && !token.isEmpty }

    /// `mini.local`, `mini.local:8095`, `http://host:8095` and `https://host` are all accepted.
    var baseURL: URL? { Self.baseURL(from: address) }

    static func baseURL(from raw: String) -> URL? { HubAddress.baseURL(from: raw, defaultPort: defaultPort) }

    /// Owner installs: `deploy_to_phone.sh` can bake the hub's ADDRESS into the build
    /// (`PP_HUB_ADDRESS` -> `PPHubBootstrapAddress` in Info.plist). On first launch, if no hub is
    /// configured yet, it is copied into UserDefaults once so a fresh install lands on the right
    /// hub. A build without the setting carries the unexpanded literal or an empty string and
    /// seeds nothing.
    ///
    /// THE TOKEN IS DELIBERATELY NOT SEEDED THIS WAY (PR #3 review). It used to be: `PP_HUB_TOKEN` became
    /// `PPHubBootstrapToken` in the bundle's Info.plist. An Info.plist inside an app bundle is plaintext
    /// and readable by anyone who has the bundle, so in anything distributed that is a working credential
    /// for the owner's hub handed to every downloader. A `#if DEBUG` read-guard was tried first and
    /// REJECTED as insufficient: it stops the app USING the value but the value is still in the file, so
    /// the secret still shipped and the comment claiming otherwise was the dangerous part.
    ///
    /// So no secret goes into the bundle at all, in any configuration. The address is not a secret
    /// and is all that is seeded; the token is entered once in Settings (or taken from the pairing
    /// flow). That costs one paste per fresh install and removes the whole class of mistake, which
    /// is the right trade now that this app is aimed at the App Store.
    ///
    /// Still `#if DEBUG`, for a smaller reason: a shipped build should carry no dev shortcut at
    /// all, even a harmless one.
    func bootstrapFromBundleIfNeeded(_ info: [String: Any]? = Bundle.main.infoDictionary) {
        #if DEBUG
        guard !isConfigured,
              let address = info?["PPHubBootstrapAddress"] as? String,
              !address.isEmpty, !address.contains("$(")
        else { return }
        self.address = address
        #endif
    }

    /// Forgets the hub entirely (used by "Disconnect").
    func clear() {
        // The NAME goes too. It belongs to whoever signed in, not to the phone: without this a
        // different Apple ID signing in afterwards, with a hidden name, would be greeted by the
        // previous person's.
        defaults.removeObject(forKey: Self.signedInNameKey)
        defaults.removeObject(forKey: Self.addressKey)
        defaults.removeObject(forKey: Self.hubNameKey)
        secrets.delete(Self.tokenAccount)
    }
}
