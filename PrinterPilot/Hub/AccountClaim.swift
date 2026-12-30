import Foundation

/// What the hub said when the phone signed in to it.
enum ClaimOutcome: Equatable, Sendable {
    /// The hub accepted the account and issued the token. `claimed` is true when this sign-in made the account the
    /// hub's owner (the first time), false when the owner came back.
    case signedIn(token: String, hubName: String?, claimed: Bool)
    /// The hub answered and said no. `message` is plain English, already.
    case refused(status: Int, message: String)
    /// There is a hub there but it does not know about accounts (an older version).
    case tooOld
    /// Nothing usable came back (no route to the host, timeout, rubbish).
    case unreachable(String)
}

/// Signs the phone in to a hub: `POST /v1/pair` with the identity token Apple gave the phone. No Bearer token is
/// sent, because getting one is the point. The hub checks the identity token itself; the phone is never trusted
/// to say who it is.
protocol HubClaimer: Sendable {
    func signIn(address: String, provider: String, identityToken: String) async -> ClaimOutcome
    /// Asks the hub, before the customer signs in, for what ties that sign-in to this phone and that hub. nil = a hub too
    /// old to take one, which is signed in to as it always was.
    func tie(address: String) async -> SignInTie?
    /// The same sign-in, tied and sealed. Only the hub it was made for can read or use it.
    func signIn(address: String, provider: String, identityToken: String, tie: SignInTie) async -> ClaimOutcome
}

extension HubClaimer {
    func tie(address: String) async -> SignInTie? { nil }
    func signIn(address: String, provider: String, identityToken: String, tie: SignInTie) async -> ClaimOutcome {
        .unreachable("This connection cannot carry a tied sign-in.")
    }
}

/// What makes a sign-in good for ONE phone and ONE hub (`lan_signin.py` is the other half). Apple copies `nonce` into the
/// identity token it signs, so the token itself says which phone's keys and which hub it was made for; the sign-in then
/// travels sealed to that hub, and so does its answer.
struct SignInTie: Sendable {
    let phone: RelayIdentity
    let hubRouting: String
    let hubBox: String
    let nonce: String

    init?(phone: RelayIdentity, hubRouting: String, hubBox: String) {
        guard let nonce = AccountBinding.nonce(phoneRouting: phone.routingPublicKeyB64, phoneBox: phone.boxPublicKeyB64,
                                               hubRouting: hubRouting) else { return nil }
        self.phone = phone
        self.hubRouting = hubRouting
        self.hubBox = hubBox
        self.nonce = nonce
    }

    func seal(provider: String, identityToken: String) throws -> [String: String] {
        let inside = try JSONSerialization.data(withJSONObject: ["k": "lan-pair", "routing": phone.routingPublicKeyB64,
                                                                 "provider": provider, "identity_token": identityToken])
        let s = try RelayCrypto.sealB64(inside, own: phone.box, peerBoxPublicB64: hubBox)
        return ["box": phone.boxPublicKeyB64, "nonce_b64": s.nonce, "ciphertext_b64": s.ciphertext]
    }

    /// The hub's 200, opened. nil when it was not sealed to this phone by that hub: whoever sent it, it is not believed.
    func open(_ body: Data) -> Data? {
        guard let obj = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any],
              let sealed = obj["sealed"] as? [String: String], let n = sealed["nonce_b64"], let c = sealed["ciphertext_b64"],
              let plain = try? RelayCrypto.openB64(nonce: n, ciphertext: c, own: phone.box, peerBoxPublicB64: hubBox),
              let inside = (try? JSONSerialization.jsonObject(with: plain)) as? [String: Any],
              inside["k"] as? String == "lan-paired" else { return nil }
        return plain
    }
}

struct HTTPHubClaimer: HubClaimer, @unchecked Sendable {
    var session: URLSession
    var timeout: TimeInterval
    /// nil only with a stand-in session (a test's stub), which has no encrypted door to go to.
    let tls: HubTLS?
    let identityStore: RelayIdentityStore

    init(session: URLSession = .hub, timeout: TimeInterval = 10, tls: HubTLS? = nil,
         identityStore: RelayIdentityStore = KeychainRelayIdentityStore()) {
        self.session = session
        self.timeout = timeout
        self.tls = tls ?? (session === URLSession.hub ? .shared : nil)
        self.identityStore = identityStore
    }

    func tie(address: String) async -> SignInTie? {
        guard let base = HubSettings.baseURL(from: address),
              let said = await HubIdentityCheck.ask(base, expectedRouting: nil, session: session), let box = said.box,
              let phone = try? RelayIdentityProvider.loadOrCreate(identityStore) else { return nil }
        return SignInTie(phone: phone, hubRouting: said.routing, hubBox: box)
    }

    func signIn(address: String, provider: String, identityToken: String) async -> ClaimOutcome {
        await post(address: address, body: ["provider": provider, "identity_token": identityToken], tie: nil)
    }

    func signIn(address: String, provider: String, identityToken: String, tie: SignInTie) async -> ClaimOutcome {
        guard let body = try? tie.seal(provider: provider, identityToken: identityToken) else {
            return .unreachable("This phone could not prepare the sign-in.")
        }
        return await post(address: address, body: body, tie: tie)
    }

    private func post(address: String, body: [String: String], tie: SignInTie?) async -> ClaimOutcome {
        guard let plain = HubSettings.baseURL(from: address) else { return .unreachable("That address does not look right.") }
        // The customer is signing in here on purpose, so a hub this phone has not met is welcome; one it HAS met encrypted
        // must still be reached that way.
        if let tls, await tls.check(plain, expecting: tie?.hubRouting, meetingAnew: true, session: session) == .refused, tls.door(for: plain) != nil {
            return .unreachable("The secure connection to that Mac is not working.")
        }
        let base = tls?.secured(plain) ?? plain
        var req = URLRequest(url: base.appendingPathComponent("v1/pair"), timeoutInterval: timeout)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        req.httpBody = try? JSONSerialization.data(withJSONObject: body)
        do {
            let (data, resp) = try await session.data(for: req)
            guard let http = resp as? HTTPURLResponse else { return .unreachable("Not an HTTP answer.") }
            if let tie, http.statusCode == 200 {
                guard let opened = tie.open(data) else { return .unreachable("That Mac's answer could not be read.") }
                return settled(Self.interpret(status: 200, body: opened), at: plain)
            }
            return settled(Self.interpret(status: http.statusCode, body: data), at: plain)
        } catch {
            tls?.endPlain(plain)
            return .unreachable((error as NSError).localizedDescription)
        }
    }

    /// Only a sign-in that WORKED changes how this phone talks to that Mac from now on.
    private func settled(_ outcome: ClaimOutcome, at plain: URL) -> ClaimOutcome {
        if case .signedIn = outcome { tls?.signedInAgain(at: plain) } else { tls?.endPlain(plain) }
        return outcome
    }

    /// An older hub answers EVERY unknown route with 401 `{"reason": "Not signed in."}` (or a bare 404). A hub that
    /// knows about accounts always says why in its own words, so those two are told apart and the old one is not
    /// blamed on the customer's sign-in.
    static func interpret(status: Int, body: Data) -> ClaimOutcome {
        let obj = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any]
        let reason = obj?["reason"] as? String
        let fix = obj?["fix"] as? String ?? ""
        func words() -> String? { reason.map { fix.isEmpty ? $0 : "\($0) \(fix)" } }
        switch status {
        case 200:
            guard let token = obj?["token"] as? String, !token.isEmpty else { return .unreachable("The hub's answer had no token.") }
            return .signedIn(token: token, hubName: obj?["hub"] as? String, claimed: obj?["claimed"] as? Bool ?? false)
        case 401 where reason == "Not signed in.", 404 where reason == nil, 405:
            return .tooOld
        case 400, 401, 403, 404, 410, 429, 503:
            guard let w = words() else { return .unreachable(HubError.serverTroubleWords) }
            return .refused(status: status, message: w)
        default:
            return .unreachable(HubError.serverTroubleWords)
        }
    }
}

// MARK: Forgetting a Mac

enum ReleaseOutcome: Equatable, Sendable {
    /// The hub is free again and this phone is signed out of it.
    case released
    /// The hub answered and said no, in plain English.
    case refused(String)
    /// An older hub with no way to be forgotten from a phone.
    case tooOld
    case unreachable(String)
    /// The hub answered, and the answer is that THIS PHONE HAS NO ACCOUNT ON IT to release: its token was
    /// made by hand on the Mac rather than by signing in, or the token has been revoked, or that Mac belongs
    /// to someone else's account. `String` is the hub's own reason.
    ///
    /// This is split out from `refused` because the same fact needs two different answers. "Forget this Mac"
    /// is asking to release the Mac, and cannot, so it reports the refusal -- unchanged. "Delete my account"
    /// is asking to delete an account, and there is no account here to delete, so refusing LOCKS THE CUSTOMER
    /// OUT of a thing Apple requires them to be able to do: a phone paired by hand could never finish a
    /// delete, with nothing on screen saying to sign out first.
    case noAccountHere(String)
}

/// "Forget this Mac": `POST /v1/release` with this phone's own Bearer token. The hub frees itself only for the
/// account that owns it, and answers 403 to anyone else, so the phone never decides who may do this.
protocol HubReleaser: Sendable {
    func release(address: String, token: String) async -> ReleaseOutcome
}

struct HTTPHubReleaser: HubReleaser {
    var session: URLSession = .hub
    var timeout: TimeInterval = 10

    func release(address: String, token: String) async -> ReleaseOutcome {
        guard let base = HubSettings.baseURL(from: address) else { return .unreachable("That address does not look right.") }
        var req = URLRequest(url: HubTLS.shared.secured(base).appendingPathComponent("v1/release"), timeoutInterval: timeout)
        req.httpMethod = "POST"
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        do {
            let (data, resp) = try await session.data(for: req)
            guard let http = resp as? HTTPURLResponse else { return .unreachable("Not an HTTP answer.") }
            return Self.interpret(status: http.statusCode, body: data)
        } catch {
            return .unreachable((error as NSError).localizedDescription)
        }
    }

    static func interpret(status: Int, body: Data) -> ReleaseOutcome {
        let obj = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any]
        let reason = obj?["reason"] as? String
        let fix = obj?["fix"] as? String ?? ""
        switch status {
        case 200:
            return (obj?["released"] as? Bool) == true ? .released : .unreachable("The hub's answer was not a release.")
        case 401:
            return .noAccountHere("This phone is no longer signed in to that Mac.")
        case 404 where reason == nil, 405:
            return .tooOld
        case 403:
            // Every 403 from `/v1/release` means the caller does not own that hub -- a hand-made `pair-app`
            // token, or another person's Mac. Either way there is no account of this customer's on it.
            return .noAccountHere(reason.map { fix.isEmpty ? $0 : "\($0) \(fix)" } ?? "That Mac would not let this phone forget it.")
        default:
            return .unreachable(HubError.serverTroubleWords)
        }
    }
}
