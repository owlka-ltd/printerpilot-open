import CryptoKit
import Foundation

/// The encrypted door to the Mac on the home network.
///
/// The hub shows a certificate nobody has signed, because nobody could sign one for a machine on somebody's Wi-Fi. What
/// vouches for it is the hub's relay key, which this phone already holds from pairing: the hub signs "this port, this
/// certificate" with it (`HubTLS.check`, HubIdentityCheck.swift). From then on the phone accepts that one certificate at that one
/// address and no other. The customer does nothing and sees nothing.
///
/// THE RULE: once a hub has been reached this way the phone does not go back to the plain address because of what an
/// answer there leaves out. If the encrypted door stops working the phone asks the hub again, over the same signed question,
/// and failing that uses the relay. Two things let it in plain: the hub SIGNS, over this phone's fresh nonce, that it has no
/// encrypted door right now (kept in memory only, asked again every pass); or the customer signs in again. Either ends the
/// moment the encrypted door answers. The saved certificate is only ever replaced by one the same hub signed, or dropped
/// because a different hub is at that address. Kept in the shared Keychain group so the notification extension obeys it too, and so it outlives a reinstall
/// exactly as the pairing does.
struct HubDoor: Codable, Equatable {
    /// The hub's relay key: whose door this is.
    var routing: String
    var port: Int
    /// SHA-256 of the certificate (DER), lower-case hex.
    var sha256: String
    /// The customer signed in again while this hub offered no encrypted door (it was put back to an older version). Plain is
    /// allowed until the door answers again; the certificate is kept, so nothing else can be taken for it.
    var plainAccepted: Bool?
}

final class HubTLS: NSObject, URLSessionDelegate, @unchecked Sendable {
    static let shared = HubTLS(store: defaultStore())
    static let account = "hub-doors"

    private static func defaultStore() -> SecretStore {
        #if DEBUG
        // Tests drive throwaway hubs that reuse one address with a new certificate each run: nothing may outlive the run.
        if ProcessInfo.processInfo.arguments.contains("--uitesting") || NSClassFromString("XCTestCase") != nil { return MemorySecretStore() }
        #endif
        return KeychainStore(service: "com.owlkaltd.printerpilot.hub-tls")
    }

    private let store: SecretStore
    private let lock = NSLock()
    /// By plain address ("host:port"), which is what Settings and Bonjour know.
    private var doors: [String: HubDoor] = [:]
    /// Announced and signed, being tried for the first time. Accepted by the certificate check, never used for real calls.
    private var trying: [String: HubDoor] = [:]
    /// Addresses to use plain for now although their hub has been reached encrypted (THE RULE, above). Never saved.
    private var plainFor: [String: Plain] = [:]
    enum Plain: Equatable {
        /// The hub signed that it has no encrypted door.
        case signed
        /// The customer is signing in to this hub, which offered this door, or none.
        case signingIn(routing: String, offered: HubDoor?)
    }
    /// Hubs the customer signed in to while the door they offered could not be reached: plain until it can, or the app restarts.
    private var plainThisSession: Set<String> = []

    init(store: SecretStore) {
        self.store = store
        super.init()
        reload()
    }

    /// Requests to the hub go through this. For any other server it behaves exactly as `URLSession.shared` does.
    private(set) lazy var session = URLSession(configuration: .default, delegate: self, delegateQueue: nil)

    /// Another process (the app) may have written since (the notification extension is kept alive between pushes).
    func reload() {
        guard let text = store.read(Self.account), let d = text.data(using: .utf8),
              let saved = try? JSONDecoder().decode([String: HubDoor].self, from: d) else { return }
        lock.lock(); doors = saved; lock.unlock()
    }

    // MARK: Addresses

    static func key(_ url: URL) -> String? {
        guard let host = url.host?.lowercased(), !host.isEmpty else { return nil }
        return "\(host.hasSuffix(".") ? String(host.dropLast()) : host):\(url.port ?? 80)"
    }

    /// The address to USE for a hub: the encrypted one once this phone has reached it, the plain one until then.
    func secured(_ url: URL) -> URL {
        guard url.scheme?.lowercased() == "http", let door = door(for: url), !isPlainForNow(url) else { return url }
        return Self.address(of: door, at: url) ?? url
    }

    static func address(of door: HubDoor, at plain: URL) -> URL? {
        var c = URLComponents(url: plain, resolvingAgainstBaseURL: false)
        c?.scheme = "https"
        c?.port = door.port
        return c?.url
    }

    func door(for url: URL) -> HubDoor? {
        guard let k = Self.key(url) else { return nil }
        lock.lock(); defer { lock.unlock() }
        return doors[k]
    }

    /// Has this phone ever reached THIS hub encrypted, at any address? The router may since have moved it.
    func hasSecured(routing: String) -> Bool {
        lock.lock(); defer { lock.unlock() }
        return doors.values.contains { $0.routing == routing }
    }

    /// This door has just answered: use it, and everything that allowed plain for its hub is over.
    func remember(_ door: HubDoor, for url: URL) {
        guard let k = Self.key(url) else { return }
        change { doors in
            plainFor[k] = nil
            plainThisSession.remove(door.routing)
            for (other, d) in doors where d.routing == door.routing { doors[other]?.plainAccepted = nil }
            doors[k] = door
            doors[k]?.plainAccepted = nil
        }
    }

    /// Every write goes through here: `body` under the lock, then saved if it changed anything.
    private func change(_ body: (inout [String: HubDoor]) -> Void) {
        lock.lock()
        let before = doors
        body(&doors)
        let all = doors
        lock.unlock()
        guard all != before, let d = try? JSONEncoder().encode(all) else { return }
        try? store.write(String(decoding: d, as: UTF8.self), account: Self.account)
    }

    func isPlainForNow(_ url: URL) -> Bool {
        guard let k = Self.key(url) else { return false }
        lock.lock(); defer { lock.unlock() }
        guard plainFor[k] == nil else { return true }
        guard let d = doors[k] else { return false }
        return d.plainAccepted == true || plainThisSession.contains(d.routing)
    }

    /// Has the customer let this hub in plain by signing in again?
    func customerAllowsPlain(routing: String) -> Bool {
        lock.lock(); defer { lock.unlock() }
        return plainThisSession.contains(routing) || doors.values.contains { $0.routing == routing && $0.plainAccepted == true }
    }

    func usePlainForNow(_ url: URL, _ why: Plain) {
        guard let k = Self.key(url) else { return }
        lock.lock(); plainFor[k] = why; lock.unlock()
    }

    func endPlain(_ url: URL) {
        guard let k = Self.key(url) else { return }
        lock.lock(); plainFor[k] = nil; lock.unlock()
    }

    /// The customer's sign-in at this address worked: the hub there is the one they mean, as it is now.
    func signedInAgain(at url: URL) {
        guard let k = Self.key(url) else { return }
        change { doors in
            guard case .signingIn(let routing, let offered) = plainFor[k] else { return }
            plainFor[k] = nil
            if let d = doors[k], d.routing != routing { doors[k] = nil }              // a different hub
            for (at, d) in doors where d.routing == routing {
                doors[at] = offered ?? d                                              // the certificate it signs for now
                doors[at]?.plainAccepted = offered == nil ? true : nil
            }
            if offered != nil { plainThisSession.insert(routing) }
        }
    }

    /// This address belongs to a different hub now, proven by its key.
    func forget(_ url: URL) {
        guard let k = Self.key(url) else { return }
        change { $0[k] = nil }
    }

    /// Lets one unproven door through the certificate check while `body` tries it.
    func whileTrying<T>(_ door: HubDoor, at url: URL, _ body: () async -> T) async -> T {
        guard let k = Self.key(url) else { return await body() }
        setTrying(door, k)
        let out = await body()
        setTrying(nil, k)
        return out
    }

    private func setTrying(_ door: HubDoor?, _ key: String) { lock.lock(); trying[key] = door; lock.unlock() }

    // MARK: The certificate check

    enum Verdict: Equatable { case accept, refuse, notAHub }

    /// `notAHub`: not an address this phone knows as a hub's encrypted door, so the system's own rules apply (the relay,
    /// Apple). A known door accepts its own certificate and nothing else, however well signed.
    func verdict(host: String, port: Int, certificate: Data?) -> Verdict {
        let h = host.lowercased()
        lock.lock()
        let known = [doors, trying].flatMap { $0.filter { $0.value.port == port && $0.key == "\(h):\(Self.plainPort($0.key))" }.values }
        lock.unlock()
        guard !known.isEmpty else { return .notAHub }
        guard let certificate else { return .refuse }
        let seen = SHA256.hash(data: certificate).map { String(format: "%02x", $0) }.joined()
        return known.contains { $0.sha256 == seen } ? .accept : .refuse
    }

    private static func plainPort(_ key: String) -> String { key.split(separator: ":").last.map(String.init) ?? "" }

    /// Any session that talks to the hub answers with this, including ones with a delegate of their own (the live camera).
    func answer(_ challenge: URLAuthenticationChallenge) -> (URLSession.AuthChallengeDisposition, URLCredential?) {
        let space = challenge.protectionSpace
        guard space.authenticationMethod == NSURLAuthenticationMethodServerTrust, let trust = space.serverTrust else {
            return (.performDefaultHandling, nil)
        }
        let leaf = (SecTrustCopyCertificateChain(trust) as? [SecCertificate])?.first.map { SecCertificateCopyData($0) as Data }
        switch verdict(host: space.host, port: space.port, certificate: leaf) {
        case .accept: return (.useCredential, URLCredential(trust: trust))
        case .refuse: return (.cancelAuthenticationChallenge, nil)
        case .notAHub: return (.performDefaultHandling, nil)
        }
    }

    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        let (what, credential) = answer(challenge)
        completionHandler(what, credential)
    }
}

extension URLSession {
    /// THE session for requests to the hub. `URLSession.shared` cannot reach the encrypted door.
    static var hub: URLSession { HubTLS.shared.session }
}
