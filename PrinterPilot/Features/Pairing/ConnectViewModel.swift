import Foundation

/// Connecting the phone to the hub. The customer signs in with Apple once and taps once. The address is found by
/// the phone (Bonjour); the hub checks the sign-in itself and records the account as its owner. Nothing here ever
/// shows a code, a token, an address or a choice of Mac.
///
///   look()            -> found | notFound | blocked           (searching the Wi-Fi, in the background)
///   signedIn(with:)   -> the phone holds Apple's identity token for a few minutes
///   setUp()           -> try each hub found; the first that accepts this account wins
///
/// Nothing here leaves the customer at a dead end: when no hub is found there is always "look again" and a way out
/// to the Advanced address entry in Settings.
@MainActor
final class ConnectViewModel: ObservableObject {
    enum Search: Equatable { case looking, found, notFound, blocked }
    enum Step: Equatable { case idle, connecting, connected }

    /// Apple's identity token lives about ten minutes and the hub refuses a stale one, so one the phone has held
    /// longer than this is dropped and the customer signs in again (a sheet, no typing) rather than being refused.
    static let credentialLifetime: TimeInterval = 5 * 60

    @Published private(set) var search: Search = .looking
    @Published private(set) var step: Step = .idle
    @Published private(set) var message: String?
    @Published private(set) var signedIn = false

    private(set) var hubs: [DiscoveredHub] = []
    /// Said above the button when exactly one hub answered: that is the one a tap will use.
    var hubTitle: String? { hubs.count == 1 ? hubs[0].title : nil }
    /// More than one hub answered, so the screen lists them and the customer taps the right one.
    var needsChoice: Bool { hubs.count > 1 }
    /// What each button says, in the same order as `hubs`. Never two alike.
    var choiceTitles: [String] { DiscoveredHub.titles(for: hubs) }
    /// The hub that accepted this phone, in the hub's own words. Nil until one has.
    @Published private(set) var connectedTo: String?

    private let finder: HubFinder
    private let claimer: HubClaimer
    private let clock: () -> Date
    private var settings: HubSettings?
    private var onConnected: (() -> Void)?
    private var credential: (provider: String, token: String, at: Date, tie: SignInTie?)?
    /// Ready before the button is tapped, because Apple wants the nonce when its sheet opens. Only when exactly one hub
    /// answered: with two the customer has not said which yet, and the sign-in is made the older way.
    private var tie: SignInTie?
    /// What to ask Apple to put in the identity token, if anything.
    var signInNonce: String? { tie?.nonce }

    init(finder: HubFinder = BonjourHubFinder(), claimer: HubClaimer = HTTPHubClaimer(), clock: @escaping () -> Date = Date.init) {
        self.finder = finder
        self.claimer = claimer
        self.clock = clock
    }

    /// Called once by the screen, which owns the settings and knows what to do when connected.
    func attach(settings: HubSettings, onConnected: @escaping () -> Void) {
        self.settings = settings
        self.onConnected = onConnected
    }

    // MARK: Looking for the hub

    func look(timeout: TimeInterval = 6) async {
        search = .looking
        apply(await finder.search(timeout: timeout))
        tie = nil
        guard hubs.count == 1 else { return }
        for address in hubs[0].addresses {
            if let t = await claimer.tie(address: address) { tie = t; break }
        }
    }

    private func apply(_ r: HubSearch) {
        hubs = r.hubs
        search = r.blocked ? .blocked : (r.hubs.isEmpty ? .notFound : .found)
    }

    // MARK: Signing in

    func signedIn(provider: String, identityToken: String, name: String? = nil) {
        // What the token SAYS decides, not what was asked for. Untied is the older way; tied to something other than the
        // hub on screen now (it changed while Apple's sheet was open) is of no use to anyone, so ask again.
        let carried = AccountBinding.claims(ofIdentityToken: identityToken)?["nonce"] as? String
        guard carried == nil || carried == tie?.nonce else { return signInFailed(cancelled: false) }
        credential = (provider, identityToken, clock(), carried == nil ? nil : tie)
        signedIn = true
        message = nil
        // Kept the moment it arrives, because Apple hands the name over on the FIRST authorisation and
        // never again. Only overwritten when there is something to overwrite it with: a later sign-in
        // returns nil, and letting that erase a name we already have would be losing it twice.
        if let name, !name.isEmpty { settings?.signedInName = name }
    }

    /// Apple's sheet failed. Cancelling is the customer's choice and says nothing.
    func signInFailed(cancelled: Bool) {
        signedIn = false
        credential = nil
        message = cancelled ? nil : "Sign in did not work. Try again."
    }

    var canSetUp: Bool { signedIn && step != .connecting }

    // MARK: Setting up

    func setUp(hub chosen: DiscoveredHub? = nil) async {
        guard step != .connecting else { return }
        guard let cred = credential, clock().timeIntervalSince(cred.at) < Self.credentialLifetime else {
            credential = nil; signedIn = false
            message = "Your sign-in timed out. Sign in again."
            return
        }
        step = .connecting
        message = nil
        defer { if step == .connecting { step = .idle } }

        if hubs.isEmpty { apply(await finder.search(timeout: 4)) }
        guard !hubs.isEmpty else {
            message = search == .blocked ? Self.blockedText : Self.notFoundText
            return
        }
        // Which hub? One answered: that one. More than one: only the one the customer chose.
        let target: [DiscoveredHub]
        if let chosen { target = [chosen] }
        else if hubs.count == 1 { target = hubs }
        else {
            message = "More than one PrinterPilot answered on this Wi-Fi. Tap the Mac your printers are on."
            return
        }

        var refusals: [(status: Int, message: String)] = []
        var tooOld = false, unreachable = false
        for hub in target {
            for address in hub.addresses {
                let answer: ClaimOutcome
                if let tie = cred.tie {
                    answer = await claimer.signIn(address: address, provider: cred.provider, identityToken: cred.token, tie: tie)
                } else {
                    answer = await claimer.signIn(address: address, provider: cred.provider, identityToken: cred.token)
                }
                switch answer {
                case .signedIn(let token, let hubName, _):
                    let name = hubName ?? hub.name
                    do { try settings?.connect(address: address, token: token, hubName: name) }
                    catch { message = "Your hub accepted you but this phone could not save the connection. Try again."; return }
                    connectedTo = name
                    step = .connected
                    onConnected?()
                    return
                case .refused(let status, let text):
                    refusals.append((status, text))
                case .tooOld:
                    tooOld = true
                case .unreachable:
                    unreachable = true
                    continue            // same hub, next way of reaching it
                }
                break                   // the hub answered; another address of it would say the same
            }
        }
        message = Self.explain(refusals: refusals, tooOld: tooOld, unreachable: unreachable)
    }

    /// One sentence for the customer. Hubs that answered speak first, most useful word first: a hub that belongs to
    /// someone else says so (403); a sign-in the hub could not check says so (401/503); then the rest.
    static func explain(refusals: [(status: Int, message: String)], tooOld: Bool, unreachable: Bool) -> String {
        for status in [403, 503, 401, 429, 400, 404, 410] {
            if let hit = refusals.first(where: { $0.status == status }) { return hit.message }
        }
        if tooOld { return "Your hub is too old to sign in with an account. Update PrinterPilot Hub on your Mac, then try again." }
        if unreachable { return "Found your hub but could not reach it. Check that it is running on your Mac, then try again." }
        return notFoundText
    }

    static let notFoundText = "Could not find your hub on this Wi-Fi. Check that your Mac is on and on the same Wi-Fi as this phone, then try again."
    /// The Printers screen shows this same sentence when the route watch hits the same refusal, so it is defined once
    /// in `HubRouting` and read from there rather than written out twice.
    static let blockedText = HubRouting.localNetworkDeniedText
}


/// "Forget this Mac": the owner hands the hub back, so it can be set up again by anyone, and this phone is signed
/// out of it. It only ever signs the phone out once the hub has said it released; if anything goes wrong the phone
/// is left exactly as it was, still connected, with a sentence about what to do.
@MainActor
final class ForgetMacModel: ObservableObject {
    enum State: Equatable { case idle, working, failed(String) }
    @Published private(set) var state: State = .idle
    private let releaser: HubReleaser

    init(releaser: HubReleaser = ForgetMacModel.defaultReleaser()) { self.releaser = releaser }

    nonisolated static func defaultReleaser() -> HubReleaser {
        #if DEBUG
        // UI tests only (`--uitesting`): answer as a hub would, so the screen can be driven without one.
        let a = ProcessInfo.processInfo.arguments
        if a.contains("--uitesting") {
            if a.contains("--stub-release-refused") {
                return StubReleaser(.refused("Only the account that owns this PrinterPilot can forget it. Sign in with the account you set it up with."))
            }
            if a.contains("--stub-release-ok") { return StubReleaser(.released) }
        }
        #endif
        return HTTPHubReleaser()
    }

    /// Said BEFORE it happens: what it does, and what it does not touch.
    static func title(hubName: String) -> String { "Forget \(hubName)?" }
    static func explanation(hubName: String) -> String {
        // EVERY phone, not just this one. `release` revokes the account's tokens on the hub, so a partner's
        // or a child's phone signed in with the same account loses access at the same moment and finds out
        // by being refused. Saying "this phone" was not false about this phone, and was the wrong thing to
        // leave someone believing before they tap.
        "This makes \(hubName) available for someone to set up again, and signs out every phone that uses "
            + "your account with it, not just this one. Your printers and their history on that Mac are not touched."
    }

    /// Returns whether the Mac was forgotten (and the phone signed out).
    func forget(settings: HubSettings) async -> Bool {
        guard state != .working, settings.isConfigured else { return false }
        state = .working
        let name = settings.hubName.isEmpty ? "that Mac" : settings.hubName
        switch await releaser.release(address: settings.address, token: settings.token) {
        case .released:
            settings.clear()
            state = .idle
            return true
        case .refused(let why):
            state = .failed(why)
        case .noAccountHere(let why):
            // UNCHANGED BEHAVIOUR, split out of `refused`. Forgetting a Mac is asking to release that Mac, and
            // a phone with no account on it cannot. "Delete my account" asks a different question and gets a
            // different answer (see `PhoneAccountActions.deleteAccount`). Disconnect is the way out here.
            state = .failed("\(why) Use Disconnect to sign this phone out of \(name).")
        case .tooOld:
            state = .failed("\(name) runs a version of PrinterPilot Hub that cannot be forgotten from a phone. Update it on the Mac, or use Disconnect to only sign this phone out.")
        case .unreachable:
            state = .failed("Could not reach \(name). Forgetting needs this phone on the same Wi-Fi as that Mac. Try again there, or use Disconnect to only sign this phone out.")
        }
        return false
    }
}

#if DEBUG
private struct StubReleaser: HubReleaser {
    let outcome: ReleaseOutcome
    init(_ outcome: ReleaseOutcome) { self.outcome = outcome }
    func release(address: String, token: String) async -> ReleaseOutcome { outcome }
}
#endif
