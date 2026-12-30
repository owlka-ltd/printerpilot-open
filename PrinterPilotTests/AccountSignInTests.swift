import XCTest
@testable import PrinterPilot

/// Signing in to the hub with an account. Each test says, in its doc comment, the change that must turn it red.

// MARK: Test doubles

private final class FakeFinder: HubFinder, @unchecked Sendable {
    var results: [HubSearch]
    private(set) var calls = 0
    init(_ results: [HubSearch]) { self.results = results }
    func search(timeout: TimeInterval) async -> HubSearch {
        calls += 1
        return results.count > 1 ? results.removeFirst() : (results.first ?? HubSearch())
    }
}

private final class FakeClaimer: HubClaimer, @unchecked Sendable {
    var handler: (String) -> ClaimOutcome
    private(set) var calls: [(address: String, provider: String, token: String)] = []
    init(_ handler: @escaping (String) -> ClaimOutcome) { self.handler = handler }
    func signIn(address: String, provider: String, identityToken: String) async -> ClaimOutcome {
        calls.append((address, provider, identityToken))
        return handler(address)
    }
}

private final class FailingSecrets: SecretStore {
    func read(_ account: String) -> String? { nil }
    func write(_ value: String, account: String) throws { throw HubError.transport("no keychain") }
    func delete(_ account: String) {}
}

private func hub(_ name: String = "My Mac", host: String = "My-Mac", ip: String? = "192.168.50.21", port: Int = 8095) -> DiscoveredHub {
    var txt = ["v": "1", "host": "\(host).local", "port": "\(port)", "name": name]
    if let ip { txt["ip"] = ip }
    return DiscoveredHub(name: name, txt: txt)!
}

private func settings(secrets: SecretStore = MemorySecretStore()) -> HubSettings {
    HubSettings(defaults: UserDefaults(suiteName: "pp-accounts-\(UUID().uuidString)")!, secrets: secrets)
}

private let mine = ClaimOutcome.signedIn(token: "pp_real", hubName: "My Mac", claimed: true)
private let notMine = ClaimOutcome.refused(status: 403, message: "This PrinterPilot belongs to a different account. Sign in with the account you set it up with, or reset it from the Mac.")

private final class FakeReleaser: HubReleaser, @unchecked Sendable {
    var outcome: ReleaseOutcome
    private(set) var calls: [(address: String, token: String)] = []
    init(_ outcome: ReleaseOutcome) { self.outcome = outcome }
    func release(address: String, token: String) async -> ReleaseOutcome {
        calls.append((address, token)); return outcome
    }
}

// MARK: Finding the hub

final class DiscoveredHubTests: XCTestCase {
    /// Mutation: read the wrong TXT keys, drop the default-port formatting, or stop showing the Mac's name.
    func testReadsTheAnnouncementTheHubMakes() {
        let h = hub()
        XCTAssertEqual(h.host, "My-Mac.local")
        XCTAssertEqual(h.title, "PrinterPilot on My Mac")
        XCTAssertEqual(h.addresses, ["My-Mac.local", "192.168.50.21"], "the name first, the address as a second try")
        XCTAssertEqual(hub(port: 9000).addresses, ["My-Mac.local:9000", "192.168.50.21:9000"])
        XCTAssertEqual(hub(ip: nil).addresses, ["My-Mac.local"])
    }

    /// Mutation: accept an announcement with no `host`, or one carrying a path.
    func testAnAnnouncementThatSaysNothingUsefulIsIgnored() {
        XCTAssertNil(DiscoveredHub(name: "x", txt: [:]))
        XCTAssertNil(DiscoveredHub(name: "x", txt: ["host": ""]))
        XCTAssertNil(DiscoveredHub(name: "x", txt: ["host": "evil.local/../x"]))
        XCTAssertNil(DiscoveredHub(name: "x", txt: ["host": "a.local", "port": "99999"]))
        XCTAssertEqual(DiscoveredHub(name: "x", txt: ["host": "a.local"])?.port, 8095)
    }
}

// MARK: Talking to the hub

final class HubClaimerTests: XCTestCase {
    override func setUp() { StubURLProtocol.reset() }
    override func tearDown() { StubURLProtocol.reset() }
    private var claimer: HTTPHubClaimer { HTTPHubClaimer(session: StubURLProtocol.session()) }

    /// Mutation: send an Authorization header, post to another path, or send the identity token under another key.
    func testItSendsTheIdentityTokenToTheHubWithNoBearerToken() async throws {
        StubURLProtocol.handler = { _, _ in .init(200, #"{"token":"pp_abc","hub":"My Mac","claimed":true}"#) }
        let out = await claimer.signIn(address: "mini.local", provider: "apple", identityToken: "eyJ.apple.token")
        XCTAssertEqual(out, .signedIn(token: "pp_abc", hubName: "My Mac", claimed: true))
        let seen = try XCTUnwrap(StubURLProtocol.seen.first)
        XCTAssertEqual(seen.request.url?.absoluteString, "http://mini.local:8095/v1/pair")
        XCTAssertEqual(seen.request.httpMethod, "POST")
        XCTAssertNil(seen.request.value(forHTTPHeaderField: "Authorization"))
        let body = StubURLProtocol.json(seen.body)
        XCTAssertEqual(body["provider"] as? String, "apple")
        XCTAssertEqual(body["identity_token"] as? String, "eyJ.apple.token")
    }

    /// Mutation: show the status number instead of the hub's own words, or drop `fix`.
    func testARefusalCarriesTheHubsOwnSentences() async {
        StubURLProtocol.handler = { _, _ in .init(403, #"{"reason":"This PrinterPilot belongs to a different account.","fix":"Sign in with the account you set it up with."}"#) }
        let out = await claimer.signIn(address: "mini.local", provider: "apple", identityToken: "t")
        XCTAssertEqual(out, .refused(status: 403, message: "This PrinterPilot belongs to a different account. Sign in with the account you set it up with."))
    }

    /// Mutation: map every 401 to "too old". A hub that knows about accounts also answers 401 when it refuses the
    /// token itself, and telling the customer to update their hub would send them the wrong way.
    func testAnOlderHubIsToldApartFromAHubThatRefusedTheSignIn() async {
        StubURLProtocol.handler = { _, _ in .init(401, #"{"reason":"Not signed in.","fix":"Pair the app with the hub again."}"#) }
        let old = await claimer.signIn(address: "mini.local", provider: "apple", identityToken: "t")
        XCTAssertEqual(old, .tooOld)
        StubURLProtocol.handler = { _, _ in .init(404, "404: Not Found") }
        let bare = await claimer.signIn(address: "mini.local", provider: "apple", identityToken: "t")
        XCTAssertEqual(bare, .tooOld)
        StubURLProtocol.handler = { _, _ in .init(401, #"{"reason":"That sign-in was not recognised.","fix":"Sign in again on your phone and try once more."}"#) }
        let refused = await claimer.signIn(address: "mini.local", provider: "apple", identityToken: "t")
        XCTAssertEqual(refused, .refused(status: 401, message: "That sign-in was not recognised. Sign in again on your phone and try once more."))
    }

    /// Mutation: treat a 200 with no token, or an EMPTY token, as signed in (the phone would save nothing and say it worked).
    func testAnAnswerWithoutATokenIsNotASignIn() async {
        for body in ["{}", #"{"token":""}"#] {
            StubURLProtocol.handler = { _, _ in .init(200, body) }
            let out = await claimer.signIn(address: "mini.local", provider: "apple", identityToken: "t")
            guard case .unreachable = out else { return XCTFail("\(out)") }
        }
    }
}

// MARK: The whole flow

@MainActor
final class ConnectViewModelTests: XCTestCase {
    private var now = Date(timeIntervalSince1970: 1_800_000_000)

    private func model(_ finder: FakeFinder, _ claimer: HubClaimer, _ s: HubSettings,
                       connected: @escaping () -> Void = {}) -> ConnectViewModel {
        let m = ConnectViewModel(finder: finder, claimer: claimer, clock: { [unowned self] in self.now })
        m.attach(settings: s, onConnected: connected)
        return m
    }

    /// Mutation: skip `settings.connect`, skip `onConnected`, save the identity token instead of the hub's token,
    /// or forget where discovery found the hub.
    func testSignInThenOneTapAndYouAreIn() async {
        let s = settings()
        var connected = 0
        let c = FakeClaimer { _ in mine }
        let m = model(FakeFinder([HubSearch(hubs: [hub()])]), c, s) { connected += 1 }
        await m.look()
        XCTAssertEqual(m.search, .found)
        XCTAssertEqual(m.hubTitle, "PrinterPilot on My Mac")
        XCTAssertFalse(m.canSetUp, "nothing to tap until the customer has signed in")
        m.signedIn(provider: "apple", identityToken: "eyJ.identity")
        XCTAssertTrue(m.canSetUp)
        await m.setUp()
        XCTAssertEqual(m.step, .connected)
        XCTAssertEqual(connected, 1)
        XCTAssertEqual(s.token, "pp_real", "the hub's token, not Apple's identity token")
        XCTAssertEqual(s.address, "My-Mac.local", "the address came from discovery, nobody typed it")
        XCTAssertTrue(s.isConfigured)
        XCTAssertEqual(c.calls.map(\.token), ["eyJ.identity"])
        XCTAssertEqual(c.calls.map(\.provider), ["apple"])
        XCTAssertNil(m.message)
    }

    /// Mutation: let setUp() run without a credential (it would send an empty identity token).
    func testSetUpWithoutSigningInDoesNothingButSayWhatToDo() async {
        let c = FakeClaimer { _ in mine }
        let s = settings()
        let m = model(FakeFinder([HubSearch(hubs: [hub()])]), c, s)
        await m.look()
        await m.setUp()
        XCTAssertTrue(c.calls.isEmpty); XCTAssertFalse(s.isConfigured)
        XCTAssertNotNil(m.message)
    }

    /// Mutation: save anything on a refusal, or swallow the hub's sentence. A second account cannot take a hub
    /// that is already someone's, and the customer is told why in the hub's own words.
    func testAHubThatBelongsToSomeoneElseSavesNothingAndSaysSo() async {
        let s = settings()
        let m = model(FakeFinder([HubSearch(hubs: [hub()])]), FakeClaimer { _ in notMine }, s)
        await m.look(); m.signedIn(provider: "apple", identityToken: "t"); await m.setUp()
        XCTAssertNotEqual(m.step, .connected)
        XCTAssertFalse(s.isConfigured)
        XCTAssertTrue(m.message!.contains("belongs to a different account"))
    }

    // MARK: Two Macs on one Wi-Fi

    /// Two hubs, each remembering who owns it, behaving like the real ones: an unclaimed hub takes the first
    /// account that asks, and its owner is always let back in.
    private final class TwoHouseholdMacs: HubClaimer, @unchecked Sendable {
        var owner: [String: String] = [:]                       // host -> account
        private(set) var asked: [String] = []
        func signIn(address: String, provider: String, identityToken: String) async -> ClaimOutcome {
            let host = address.contains("iMac") || address == "192.168.50.50" ? "iMac" : "mini"
            asked.append(host)
            if let o = owner[host], o != identityToken { return notMine }
            owner[host] = identityToken
            return .signedIn(token: "pp_\(host)", hubName: host == "mini" ? "My Mac" : "Study iMac", claimed: true)
        }
    }
    private func twoHubs() -> [DiscoveredHub] {
        [hub("Study iMac", host: "iMac", ip: "192.168.50.50"), hub()]       // the iMac answers FIRST
    }

    /// Mutation: bind to the first hub that accepts (the old loop). The customer would be connected to the iMac
    /// they were never shown, which is the whole defect.
    func testWithTwoHubsNothingIsBoundUntilTheCustomerChooses() async {
        let s = settings(), c = TwoHouseholdMacs()
        let m = model(FakeFinder([HubSearch(hubs: twoHubs())]), c, s)
        await m.look(); m.signedIn(provider: "apple", identityToken: "t")
        XCTAssertTrue(m.needsChoice)
        XCTAssertNil(m.hubTitle, "the screen must not name one Mac while two answer")
        await m.setUp()
        XCTAssertNotEqual(m.step, .connected)
        XCTAssertFalse(s.isConfigured)
        XCTAssertTrue(c.asked.isEmpty, "neither Mac was asked, so neither was claimed")
        XCTAssertTrue(m.message!.contains("More than one") && m.message!.contains("Tap the Mac"))
    }

    /// Mutation: ask every hub after the customer chose one, or ask the wrong one.
    func testChoosingOneAsksOnlyThatHubAndShowsItsName() async {
        let s = settings(), c = TwoHouseholdMacs()
        let m = model(FakeFinder([HubSearch(hubs: twoHubs())]), c, s)
        await m.look(); m.signedIn(provider: "apple", identityToken: "alex")
        await m.setUp(hub: twoHubs()[1])
        XCTAssertEqual(m.step, .connected)
        XCTAssertEqual(c.asked, ["mini"], "the iMac was never asked, so it was never claimed")
        XCTAssertNil(c.owner["iMac"])
        XCTAssertEqual(s.address, "My-Mac.local")
        XCTAssertEqual(m.connectedTo, "My Mac")
        XCTAssertEqual(s.hubName, "My Mac")
    }

    /// THE RECOVERY PATH. The customer picks the wrong Mac, disconnects, and must be able to land on the other
    /// one without a terminal. Mutation: restore "first hub that accepts" (they land on the iMac again, because
    /// the iMac now knows them and answers first), or let Disconnect keep the old choice.
    func testAfterChoosingTheWrongMacDisconnectLandsSomewhereDifferent() async {
        let s = settings(), c = TwoHouseholdMacs()
        // first visit: picks the iMac by mistake
        var m = model(FakeFinder([HubSearch(hubs: twoHubs())]), c, s)
        await m.look(); m.signedIn(provider: "apple", identityToken: "alex")
        await m.setUp(hub: twoHubs()[0])
        XCTAssertEqual(s.address, "iMac.local"); XCTAssertEqual(s.hubName, "Study iMac")
        // Settings > Disconnect, then the connect card appears again, fresh
        s.clear()
        XCTAssertFalse(s.isConfigured); XCTAssertEqual(s.hubName, "")
        m = model(FakeFinder([HubSearch(hubs: twoHubs())]), c, s)
        await m.look(); m.signedIn(provider: "apple", identityToken: "alex")
        XCTAssertTrue(m.needsChoice, "the same list again, not an automatic rebind")
        await m.setUp()
        XCTAssertFalse(s.isConfigured, "a bare tap must not quietly go back to the iMac")
        await m.setUp(hub: twoHubs()[1])
        XCTAssertEqual(s.address, "My-Mac.local")
        XCTAssertEqual(s.hubName, "My Mac")
        XCTAssertTrue(s.isConfigured)
    }

    /// Mutation: when the customer's chosen hub refuses, quietly fall through to the other one.
    func testAChosenHubThatRefusesIsNotQuietlyReplacedByTheOther() async {
        let s = settings()
        let c = FakeClaimer { _ in notMine }
        let m = model(FakeFinder([HubSearch(hubs: twoHubs())]), c, s)
        await m.look(); m.signedIn(provider: "apple", identityToken: "t")
        await m.setUp(hub: twoHubs()[0])
        XCTAssertFalse(s.isConfigured)
        XCTAssertTrue(m.message!.contains("different account"))
        XCTAssertTrue(c.calls.allSatisfy { $0.address.hasPrefix("iMac") || $0.address == "192.168.50.50" })
    }

    /// Mutation: show the hub's discovered name in Settings instead of the one that accepted, or fail to
    /// save it. Settings reads this to say "Connected to ...".
    func testTheNameShownIsTheOneTheHubGave() async {
        let s = settings()
        let c = FakeClaimer { _ in .signedIn(token: "pp_x", hubName: "My Mac", claimed: false) }
        let m = model(FakeFinder([HubSearch(hubs: [hub("Some Other Label")])]), c, s)
        await m.look(); m.signedIn(provider: "apple", identityToken: "t"); await m.setUp()
        XCTAssertEqual(s.hubName, "My Mac"); XCTAssertEqual(m.connectedTo, "My Mac")
        let c2 = FakeClaimer { _ in .signedIn(token: "pp_x", hubName: nil, claimed: false) }
        let s2 = settings()
        let m2 = model(FakeFinder([HubSearch(hubs: [hub("Some Other Label")])]), c2, s2)
        await m2.look(); m2.signedIn(provider: "apple", identityToken: "t"); await m2.setUp()
        XCTAssertEqual(s2.hubName, "Some Other Label", "an older answer with no name falls back to what was discovered")
    }

    /// Mutation: leave the name behind on Disconnect, or when the address is changed by hand. "Connected to the user's Mac
    /// mini" over some other machine is a lie on the one screen that says where you are.
    func testTheNameBelongsToTheHubItCameFrom() throws {
        let s = settings()
        try s.connect(address: "My-Mac.local", token: "pp_x", hubName: "My Mac")
        XCTAssertEqual(s.hubName, "My Mac")
        s.address = "My-Mac.local"; XCTAssertEqual(s.hubName, "My Mac", "same address: still the same hub")
        s.address = "someone-else.local";  XCTAssertEqual(s.hubName, "", "a different address is a different hub")
        try s.connect(address: "a.local", token: "pp_y", hubName: "A")
        s.clear(); XCTAssertEqual(s.hubName, "")
        try s.connect(address: "b.local", token: "pp_z")
        XCTAssertEqual(s.hubName, "", "connected without a name shows no name")
        try s.connect(address: "c.local", token: "pp_1", hubName: "C")
        try s.connect(address: "c.local", token: "pp_2")
        XCTAssertEqual(s.hubName, "", "reconnecting to the same address with no name does not keep a stale one")
    }

    /// Mutation: save anything when nothing was found, or lose the way out. This is the dead-end test: with no hub
    /// the customer still has "look again" (the search runs again) and the Advanced address entry.
    func testFindingNothingLeavesSomewhereToGo() async {
        let s = settings()
        let finder = FakeFinder([HubSearch()])
        let c = FakeClaimer { _ in mine }
        let m = model(finder, c, s)
        await m.look()
        XCTAssertEqual(m.search, .notFound, "the screen shows 'look again' and the address way out in this state")
        m.signedIn(provider: "apple", identityToken: "t")
        await m.setUp()
        XCTAssertEqual(m.message, ConnectViewModel.notFoundText)
        XCTAssertTrue(m.message!.contains("same Wi-Fi") && m.message!.contains("try again"))
        XCTAssertEqual(finder.calls, 2, "setUp looked once more before giving up")
        XCTAssertTrue(c.calls.isEmpty); XCTAssertFalse(s.isConfigured)
        XCTAssertTrue(m.canSetUp, "still signed in: looking again and tapping again needs no second sign-in")
        await m.look()
        XCTAssertEqual(finder.calls, 3, "look again really looks again")
    }

    /// Mutation: stop retrying the search inside setUp(), so a hub that appears late is never used.
    func testAHubThatAppearsLateIsStillFoundWhenTheCustomerTaps() async {
        let finder = FakeFinder([HubSearch(), HubSearch(hubs: [hub()])])
        let m = model(finder, FakeClaimer { _ in mine }, settings())
        await m.look(); m.signedIn(provider: "apple", identityToken: "t")
        await m.setUp()
        XCTAssertEqual(m.step, .connected)
    }

    /// Mutation: report "not found" instead of the Local Network instruction when the phone was refused permission.
    func testRefusedLocalNetworkPermissionSaysWhereToTurnItOn() async {
        let m = model(FakeFinder([HubSearch(hubs: [], blocked: true)]), FakeClaimer { _ in mine }, settings())
        await m.look()
        XCTAssertEqual(m.search, .blocked)
        m.signedIn(provider: "apple", identityToken: "t"); await m.setUp()
        XCTAssertEqual(m.message, ConnectViewModel.blockedText)
        XCTAssertTrue(m.message!.contains("Local Network"))
    }

    /// Mutation: send a credential the phone has held past its life (the hub refuses it as run out), or never
    /// forget it. The customer is asked to sign in again instead of being refused by the hub.
    func testASignInThatHasGoneStaleIsNotSent() async {
        let c = FakeClaimer { _ in mine }
        let m = model(FakeFinder([HubSearch(hubs: [hub()])]), c, settings())
        await m.look(); m.signedIn(provider: "apple", identityToken: "t")
        now = now.addingTimeInterval(ConnectViewModel.credentialLifetime - 1)
        XCTAssertTrue(m.canSetUp)
        now = now.addingTimeInterval(2)
        await m.setUp()
        XCTAssertTrue(c.calls.isEmpty)
        XCTAssertFalse(m.signedIn, "the sign-in button comes back")
        XCTAssertTrue(m.message!.contains("Sign in again"))
    }

    /// Mutation: fall back to the numeric address on any answer, or never. Only a hub that could not be REACHED by
    /// name gets its second address tried; a hub that answered is not asked twice.
    func testItFallsBackToTheNumericAddressOnlyWhenTheNameDoesNotReachTheHub() async {
        let s = settings()
        let c = FakeClaimer { address in address == "192.168.50.21" ? mine : .unreachable("no route") }
        let m = model(FakeFinder([HubSearch(hubs: [hub()])]), c, s)
        await m.look(); m.signedIn(provider: "apple", identityToken: "t"); await m.setUp()
        XCTAssertEqual(c.calls.map(\.address), ["My-Mac.local", "192.168.50.21"])
        XCTAssertEqual(s.address, "192.168.50.21")
        let c2 = FakeClaimer { _ in notMine }
        let m2 = model(FakeFinder([HubSearch(hubs: [hub()])]), c2, settings())
        await m2.look(); m2.signedIn(provider: "apple", identityToken: "t"); await m2.setUp()
        XCTAssertEqual(c2.calls.count, 1, "an answer is an answer")
    }

    /// Mutation: report a hub that is too old as a wrong sign-in.
    func testAnOldHubIsToldApartFromARefusal() async {
        let m = model(FakeFinder([HubSearch(hubs: [hub()])]), FakeClaimer { _ in .tooOld }, settings())
        await m.look(); m.signedIn(provider: "apple", identityToken: "t"); await m.setUp()
        XCTAssertTrue(m.message!.contains("too old"))
    }

    /// Mutation: leave the old setup half-written when the Keychain refuses.
    func testIfThePhoneCannotSaveTheTokenTheOldSetupIsLeftAlone() async {
        let s = settings(secrets: FailingSecrets())
        s.address = "old.local"
        let m = model(FakeFinder([HubSearch(hubs: [hub()])]), FakeClaimer { _ in mine }, s)
        await m.look(); m.signedIn(provider: "apple", identityToken: "t"); await m.setUp()
        XCTAssertEqual(s.address, "old.local")
        XCTAssertNotEqual(m.step, .connected)
        XCTAssertTrue(m.message!.contains("could not save"))
    }

    /// Mutation: clear or overwrite the stored token / address when a sign-in is refused. The user's phone is connected by a
    /// long-lived token today and a failed attempt must not break it.
    func testAnExistingWorkingSetupSurvivesAFailedSignIn() async throws {
        let s = settings()
        try s.setToken("pp_long_lived_from_before"); s.address = "mini.local"
        XCTAssertTrue(s.isConfigured)
        let m = model(FakeFinder([HubSearch(hubs: [hub()])]), FakeClaimer { _ in notMine }, s)
        await m.look(); m.signedIn(provider: "apple", identityToken: "t"); await m.setUp()
        XCTAssertEqual(s.token, "pp_long_lived_from_before"); XCTAssertEqual(s.address, "mini.local"); XCTAssertTrue(s.isConfigured)
    }

    /// Mutation: treat the customer cancelling Apple's sheet as an error, or a real failure as silence.
    func testCancellingTheSignInSheetIsSilentAndAFailureIsNot() {
        let m = model(FakeFinder([HubSearch()]), FakeClaimer { _ in mine }, settings())
        m.signedIn(provider: "apple", identityToken: "t")
        m.signInFailed(cancelled: true)
        XCTAssertNil(m.message); XCTAssertFalse(m.signedIn)
        m.signInFailed(cancelled: false)
        XCTAssertEqual(m.message, "Sign in did not work. Try again.")
    }

    /// Mutation: let `explain` fall through to the first refusal in the list.
    func testRefusalPriority() {
        let msg = ConnectViewModel.explain(refusals: [(404, "a"), (401, "b"), (403, "c")], tooOld: false, unreachable: false)
        XCTAssertEqual(msg, "c")
        XCTAssertTrue(ConnectViewModel.explain(refusals: [], tooOld: false, unreachable: true).contains("could not reach it"))
    }

    /// Mutation: stop the Advanced route (address + token typed by hand) from configuring the app.
    func testTheAdvancedAddressAndTokenRouteStillConfiguresTheApp() throws {
        let s = settings()
        s.address = "mini.local:8095"; try s.setToken("pp_typed_by_hand")
        XCTAssertTrue(s.isConfigured)
    }
}


// MARK: Telling two Macs apart

final class HubTitlesTests: XCTestCase {
    /// Mutation: add a suffix to every title (names already different must be left alone), or return titles
    /// unchanged when two clash.
    func testDifferentNamesAreLeftAloneAndTheSameNameIsToldApart() {
        XCTAssertEqual(DiscoveredHub.titles(for: [hub("Study iMac", host: "iMac"), hub()]),
                       ["PrinterPilot on Study iMac", "PrinterPilot on My Mac"])
        let t = DiscoveredHub.titles(for: [hub("Home Mac", host: "Alexs-Mac"), hub("Home Mac", host: "Alexs-Mac-2")])
        XCTAssertEqual(t, ["PrinterPilot on Home Mac (Alexs-Mac)", "PrinterPilot on Home Mac (Alexs-Mac-2)"])
        XCTAssertEqual(Set(t).count, 2)
    }

    /// Mutation: only use the network name, so two Macs that announce the same one stay identical; or skip the
    /// final numbering when nothing else differs.
    func testWhenEvenTheNetworkNameMatchesTheAddressAndThenANumberDo() {
        let a = hub("Home Mac", host: "same", ip: "192.168.50.10"), b = hub("Home Mac", host: "same", ip: "192.168.50.11")
        XCTAssertEqual(Set(DiscoveredHub.titles(for: [a, b])).count, 2)
        XCTAssertTrue(DiscoveredHub.titles(for: [a, b])[0].contains("192.168.50.10"))
        let c = hub("Home Mac", host: "same", ip: nil), d = hub("Home Mac", host: "same", ip: nil)
        let t = DiscoveredHub.titles(for: [c, d])
        XCTAssertEqual(Set(t).count, 2, "nothing differs at all, so numbered: \(t)")
    }

    /// Mutation: only rename the SECOND of a clashing pair (the first would still read like a different Mac's
    /// title), or rename a hub that clashes with nothing in a list of three.
    func testOnlyTheClashingOnesAreRenamedInAList() {
        let t = DiscoveredHub.titles(for: [hub("Home Mac", host: "a"), hub("Study iMac", host: "iMac"), hub("Home Mac", host: "b")])
        XCTAssertEqual(t, ["PrinterPilot on Home Mac (a)", "PrinterPilot on Study iMac", "PrinterPilot on Home Mac (b)"])
    }

    /// Mutation: build the buttons from `hub.title` instead of the told-apart titles.
    @MainActor func testTheChoiceTheScreenShowsHasNoTwoAlike() async {
        let m = ConnectViewModel(finder: FakeFinder([HubSearch(hubs: [hub("Home Mac", host: "a"), hub("Home Mac", host: "b")])]),
                                 claimer: FakeClaimer { _ in mine })
        await m.look()
        XCTAssertTrue(m.needsChoice)
        XCTAssertEqual(Set(m.choiceTitles).count, 2)
    }
}

// MARK: Forgetting a Mac

final class HubReleaserTests: XCTestCase {
    override func setUp() { StubURLProtocol.reset() }
    override func tearDown() { StubURLProtocol.reset() }
    private var releaser: HTTPHubReleaser { HTTPHubReleaser(session: StubURLProtocol.session()) }

    /// Mutation: send no Bearer token, post to another path, or use GET.
    func testItPostsToReleaseWithThePhonesOwnToken() async throws {
        StubURLProtocol.handler = { _, _ in .init(200, #"{"released":true}"#) }
        let out = await releaser.release(address: "mini.local", token: "pp_mine")
        XCTAssertEqual(out, .released)
        let seen = try XCTUnwrap(StubURLProtocol.seen.first)
        XCTAssertEqual(seen.request.url?.absoluteString, "http://mini.local:8095/v1/release")
        XCTAssertEqual(seen.request.httpMethod, "POST")
        XCTAssertEqual(seen.request.value(forHTTPHeaderField: "Authorization"), "Bearer pp_mine")
    }

    /// Mutation: treat any 200 as released, or any 403 as released.
    func testOnlyAnExplicitReleaseCounts() async {
        StubURLProtocol.handler = { _, _ in .init(200, "{}") }
        let a = await releaser.release(address: "mini.local", token: "t")
        guard case .unreachable = a else { return XCTFail("\(a)") }
        // A 403 is `.noAccountHere`, not `.refused`. Every 403 from `/v1/release` means the caller does not own
        // that hub -- a hand-made `pair-app` token, or another person's Mac -- so there is no account of theirs
        // on it. Forgetting still reports the refusal; DELETING must not be blocked by it, or a hand-paired
        // phone can never finish a delete. The hub's own words are carried through either way.
        StubURLProtocol.handler = { _, _ in .init(403, #"{"reason":"Only the account that owns this PrinterPilot can forget it.","fix":"Sign in with the account you set it up with."}"#) }
        let b = await releaser.release(address: "mini.local", token: "t")
        XCTAssertEqual(b, .noAccountHere("Only the account that owns this PrinterPilot can forget it. Sign in with the account you set it up with."))
    }

    /// Mutation: report a hub with no such route as a signed-out phone, or the other way round. An OLD hub has
    /// no release route and nothing can be done from the phone; a signed-out phone simply has no account there.
    func testAnOldHubAndASignedOutPhoneAreToldApart() async {
        StubURLProtocol.handler = { _, _ in .init(404, "404: Not Found") }
        let old = await releaser.release(address: "mini.local", token: "t")
        XCTAssertEqual(old, .tooOld)
        StubURLProtocol.handler = { _, _ in .init(401, #"{"reason":"Not signed in."}"#) }
        let out = await releaser.release(address: "mini.local", token: "t")
        guard case .noAccountHere(let m) = out else { return XCTFail("\(out)") }
        XCTAssertFalse(m.isEmpty)
    }
}

@MainActor
final class ForgetMacTests: XCTestCase {
    private func connected(_ name: String? = "My Mac") throws -> HubSettings {
        let s = settings()
        try s.connect(address: "My-Mac.local", token: "pp_mine", hubName: name)
        return s
    }

    /// Mutation: leave the phone signed in after the hub released, or clear it without asking the hub.
    func testForgettingFreesTheHubAndSignsThePhoneOut() async throws {
        let s = try connected(), r = FakeReleaser(.released)
        let m = ForgetMacModel(releaser: r)
        let done = await m.forget(settings: s)
        XCTAssertTrue(done)
        XCTAssertFalse(s.isConfigured); XCTAssertEqual(s.hubName, ""); XCTAssertEqual(s.token, "")
        XCTAssertEqual(r.calls.map(\.address), ["My-Mac.local"]); XCTAssertEqual(r.calls.map(\.token), ["pp_mine"])
    }

    /// Mutation: sign the phone out when the hub refused, or could not be reached. The customer must be left
    /// connected, with a sentence, never half-forgotten.
    func testAnythingThatGoesWrongLeavesThePhoneExactlyAsItWas() async throws {
        // `.noAccountHere` is in this list deliberately. Splitting it out of `.refused` changed what DELETING
        // does with it, and must not have changed what FORGETTING does: a phone with no account on that Mac
        // still cannot release it, so it stays connected with a sentence rather than being half-forgotten.
        for outcome in [ReleaseOutcome.refused("Only the account that owns this PrinterPilot can forget it."),
                        .noAccountHere("This phone is no longer signed in to that Mac."),
                        .tooOld, .unreachable("timeout")] {
            let s = try connected()
            let m = ForgetMacModel(releaser: FakeReleaser(outcome))
            let done = await m.forget(settings: s)
            XCTAssertFalse(done)
            XCTAssertTrue(s.isConfigured); XCTAssertEqual(s.token, "pp_mine"); XCTAssertEqual(s.hubName, "My Mac")
            guard case .failed(let why) = m.state else { return XCTFail("\(outcome)") }
            XCTAssertFalse(why.isEmpty)
        }
    }

    /// Mutation: say nothing about the way out when the hub cannot be reached, or lose the Mac's name.
    func testTheFailureSentencesNameTheMacAndSayWhatToDo() async throws {
        let m = ForgetMacModel(releaser: FakeReleaser(.unreachable("x")))
        _ = await m.forget(settings: try connected())
        guard case .failed(let why) = m.state else { return XCTFail() }
        XCTAssertTrue(why.contains("My Mac") && why.contains("same Wi-Fi") && why.contains("Disconnect"))
    }

    /// Mutation: drop either half of the warning. The customer is told, before it happens, what it does and
    /// that their printers and history are not touched.
    func testTheWarningSaysWhatItDoesAndWhatItDoesNot() {
        let t = ForgetMacModel.explanation(hubName: "My Mac")
        XCTAssertTrue(t.contains("available for someone to set up again"))
        // EVERY phone, not just this one: release revokes the account's tokens, so a partner's phone signed in
        // with the same account loses access at the same moment. The old assertion read "signs this phone out",
        // which is what the sentence used to say and is the thing that was wrong about it.
        XCTAssertTrue(t.contains("signs out every phone that uses"), t)
        XCTAssertFalse(t.contains("signs this phone out"), "that wording understated what Forget does: \(t)")
        XCTAssertTrue(t.contains("printers and their history") && t.contains("not touched"))
        XCTAssertEqual(ForgetMacModel.title(hubName: "My Mac"), "Forget My Mac?")
    }

    /// Mutation: ask the hub when the phone is not connected, or twice at once.
    func testNothingIsAskedWhenThePhoneIsNotConnected() async {
        let r = FakeReleaser(.released)
        let done = await ForgetMacModel(releaser: r).forget(settings: settings())
        XCTAssertFalse(done); XCTAssertTrue(r.calls.isEmpty)
    }

    /// The whole recovery: wrongly bound to the iMac, forget it, and the iMac is free for its owner (or anyone).
    /// Mutation: skip the hub's release (the iMac stays claimed and its owner is locked out of it).
    func testForgettingTheWrongMacLeavesItClaimableAgain() async throws {
        let macs = HubOwners()
        let s = settings()
        let m = ConnectViewModel(finder: FakeFinder([HubSearch(hubs: [hub("Study iMac", host: "iMac", ip: nil)])]), claimer: macs)
        m.attach(settings: s, onConnected: {})
        await m.look(); m.signedIn(provider: "apple", identityToken: "alex"); await m.setUp()
        XCTAssertEqual(macs.owner["iMac"], "alex"); XCTAssertEqual(s.hubName, "Study iMac")
        let done = await ForgetMacModel(releaser: macs).forget(settings: s)
        XCTAssertTrue(done); XCTAssertNil(macs.owner["iMac"], "the flatmate can set it up")
        let flatmate = ConnectViewModel(finder: FakeFinder([HubSearch(hubs: [hub("Study iMac", host: "iMac", ip: nil)])]), claimer: macs)
        let fs = settings()
        flatmate.attach(settings: fs, onConnected: {})
        await flatmate.look(); flatmate.signedIn(provider: "apple", identityToken: "flatmate"); await flatmate.setUp()
        XCTAssertTrue(fs.isConfigured); XCTAssertEqual(macs.owner["iMac"], "flatmate")
    }

    /// Hubs that remember their owner, and release only for that owner (the real hub's rule).
    private final class HubOwners: HubClaimer, HubReleaser, @unchecked Sendable {
        var owner: [String: String] = [:]
        var tokens: [String: String] = [:]
        func signIn(address: String, provider: String, identityToken: String) async -> ClaimOutcome {
            let host = address.split(separator: ".").first.map(String.init) ?? address
            if let o = owner[host], o != identityToken { return notMine }
            owner[host] = identityToken; tokens["pp_\(host)"] = host
            return .signedIn(token: "pp_\(host)", hubName: "Study iMac", claimed: true)
        }
        func release(address: String, token: String) async -> ReleaseOutcome {
            guard let host = tokens[token], owner[host] != nil else { return .refused("Only the account that owns this PrinterPilot can forget it.") }
            owner[host] = nil; return .released
        }
    }
}
