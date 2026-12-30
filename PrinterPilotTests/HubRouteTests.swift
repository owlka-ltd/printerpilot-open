import XCTest
@testable import PrinterPilot

/// Which road the app takes to the Mac: home network, or the relay. The failure these pin is a phone away from home
/// showing "Can't reach the hub" because `AppModel` could only ever build the home-network client.
@MainActor
final class HubRouteTests: XCTestCase {
    private func settings(lan: Bool) -> HubSettings {
        let s = HubSettings(defaults: UserDefaults(suiteName: "pp-route-\(UUID().uuidString)")!, secrets: MemorySecretStore())
        if lan { try? s.connect(address: "127.0.0.1:1", token: "pp_tok", hubName: "My Mac") }
        return s
    }

    /// A phone whose pairing is saved, with the stores a real launch would read.
    private func pairedStores() throws -> (SecretPairedHubStore, MemoryRelayIdentityStore, RelayIdentity) {
        let id = RelayIdentity()
        let identities = MemoryRelayIdentityStore(id.encoded())
        let hubs = SecretPairedHubStore(secrets: MemorySecretStore())
        try hubs.save(PairedHub(relayURL: "https://relay.test", hubRouting: RelayIdentity().routingPublicKeyB64,
                                hubBox: RelayIdentity().boxPublicKeyB64, phoneRouting: id.routingPublicKeyB64))
        return (hubs, identities, id)
    }

    private func model(lan: Bool, paired: (SecretPairedHubStore, MemoryRelayIdentityStore, RelayIdentity)?,
                       probe: @escaping (HubAPI) async -> Bool? = { _ in true }) -> AppModel {
        AppModel(settings: settings(lan: lan), arguments: [],
                 pairedStore: paired?.0 ?? SecretPairedHubStore(secrets: MemorySecretStore()),
                 identityStore: paired?.1 ?? MemoryRelayIdentityStore(),
                 makeRelayLink: { _ in FakeRelay() }, lanProbe: probe, watchRoutes: false)
    }

    // MARK: the branch that did not exist

    func testASavedPairingMakesTheAppBuildTheRelayClient() throws {
        let app = model(lan: false, paired: try pairedStores())
        XCTAssertTrue(app.hub is RelayHubClient, "a phone with a saved pairing and no home address must use the relay")
        XCTAssertEqual(app.route, .relay)
        XCTAssertTrue(app.isConfigured)
        XCTAssertFalse(app.usingDemoHub, "the simulator must not swap in the demo hub for a paired phone")
    }

    func testNoPairingKeepsTheHomeNetworkClient() {
        let app = model(lan: true, paired: nil)
        XCTAssertTrue(app.hub is HTTPHubClient, "the LAN path must be exactly what it was")
        XCTAssertEqual(app.route, .lan)
        XCTAssertFalse(app.relayPaired)
    }

    func testNeitherConfiguredBuildsNoHub() {
        let app = model(lan: false, paired: nil)
        XCTAssertNil(app.route)
    }

    func testAPairingForADifferentPhoneKeyIsNotUsed() throws {
        let (hubs, _, _) = try pairedStores()
        let app = AppModel(settings: settings(lan: true), arguments: [], pairedStore: hubs,
                           identityStore: MemoryRelayIdentityStore(RelayIdentity().encoded()),   // another phone's key
                           makeRelayLink: { _ in FakeRelay() }, watchRoutes: false)
        XCTAssertFalse(app.relayPaired)
        XCTAssertEqual(app.route, .lan)
    }

    func testLaunchWithBothRoutesTriesTheHomeNetworkFirst() throws {
        let app = model(lan: true, paired: try pairedStores())
        XCTAssertEqual(app.route, .lan, "unprobed means the home network, as before the relay existed")
        XCTAssertTrue(app.hub is HTTPHubClient)
    }

    // MARK: prefer whichever works

    /// MADE DETERMINISTIC, with every assertion unchanged. This test spent 50 seconds of real wall clock without
    /// asserting one thing about time, and in build 12 it was SIGKILLed mid-run — the recorded failure is `Test
    /// crashed with signal kill`, with no assertion message and no duration, and it was the ONLY crash in a bundle of
    /// 1200-odd tests. It was not a broken tree: the same unmodified test passed in isolation three times, at 50.223
    /// s, 50.162 s and 50.191 s. That spread of 0.06 s across a machine at load 4 and at load 37 is the tell — the 50
    /// seconds is not work that goes slowly under load, it is two FIXED timeouts, so load never changed the duration
    /// and only ever changed the odds of something reaping a 50-second process.
    ///
    /// Where the 50 seconds went: `reselectRoute()` awaits `store.refresh()` on whichever hub it just switched to,
    /// and the old fixtures made BOTH legs wait out a timeout. `pairedStores()` saves a `PairedHub` whose hub keys
    /// are freshly minted and so unrelated to the `FakeRelay` standing in for that hub, so the relay leg parked
    /// every request until `offlineGrace` (30 s) expired; and `192.168.1.5:8095` is routable-looking but absent, so
    /// the home leg then paid a full TCP connect timeout. Neither wait was the subject of a single assertion.
    ///
    /// So the stand-in relay now IS the hub this phone is paired to (`relay.pairedHub(for:)`) and the home address is
    /// a closed port, refused at once — exactly what the sibling test below already does, and for the same reason.
    /// Nothing here ever depended on those waits: `reselectRoute()` sets `route` and `hub` from the probe's answer
    /// BEFORE it awaits the refresh, so what is pinned is unchanged and is still the whole of the failover contract —
    /// the probe says home is gone, so take the relay; the probe says home is back, so take it back.
    func testAwayFromHomeTheRelayTakesOverAndTheHomeNetworkReturns() async throws {
        let me = RelayIdentity(), relay = FakeRelay()
        relay.handler = { _, _, _, _ in (200, ["ok": true]) }
        let hubs = SecretPairedHubStore(secrets: MemorySecretStore())
        try hubs.save(relay.pairedHub(for: me))
        let s = HubSettings(defaults: UserDefaults(suiteName: "pp-route-\(UUID().uuidString)")!, secrets: MemorySecretStore())
        try s.connect(address: "127.0.0.1:1", token: "pp_tok", hubName: "My Mac")   // a closed port: refused at once
        var homeAnswers = false
        // A throwaway push suite. It fixes no bug this test has today: `registerPushIfNeeded()` is the only reader
        // of `pushDefaults`, and with `watchRoutes: false` nothing here calls it. It is so that if this test ever
        // does reach that call, it cannot touch the simulator's shared defaults. The other tests in this file that
        // build `AppModel` directly already pass a throwaway suite for the same reason.
        let app = AppModel(settings: s, arguments: [], pairedStore: hubs,
                           identityStore: MemoryRelayIdentityStore(me.encoded()), makeRelayLink: { _ in relay },
                           lanProbe: { _ in homeAnswers }, watchRoutes: false,
                           pushDefaults: UserDefaults(suiteName: "pp-route-p-\(UUID().uuidString)")!)
        XCTAssertEqual(app.route, .lan, "both routes configured starts on the home network, as the launch test pins")
        await app.reselectRoute()
        XCTAssertEqual(app.route, .relay)
        XCTAssertTrue(app.hub is RelayHubClient)
        homeAnswers = true
        await app.reselectRoute()
        XCTAssertEqual(app.route, .lan)
        XCTAssertTrue(app.hub is HTTPHubClient)
    }

    /// The failover has to happen BY ITSELF. Every other test here calls `reselectRoute()` by hand, so deleting that
    /// call from `startRouteWatch` would leave them all green while the app never once failed over on a real phone:
    /// the customer walks out of the house and the screen just says it cannot reach the hub, for ever.
    func testThePhoneFailsOverOnItsOwnWithoutAnyoneCallingReselect() async throws {
        // The stand-in relay must BE the paired hub, and the home address must fail FAST. With unrelated keys the
        // relay leg parks every request until its grace expires, and with a plausible-looking LAN address the home
        // leg waits on a real TCP timeout: that is why the two older tests in this class take 35 and 50 seconds.
        // Here the loop has to go round several times, so a stalled `store.refresh()` inside `reselectRoute` would
        // stop it getting to the next probe at all.
        let me = RelayIdentity(), relay = FakeRelay()
        relay.handler = { _, _, _, _ in (200, ["ok": true]) }
        let hubs = SecretPairedHubStore(secrets: MemorySecretStore())
        try hubs.save(relay.pairedHub(for: me))
        let s = HubSettings(defaults: UserDefaults(suiteName: "pp-route-\(UUID().uuidString)")!, secrets: MemorySecretStore())
        try s.connect(address: "127.0.0.1:1", token: "pp_tok", hubName: "My Mac")   // a closed port: refused at once
        let home = Box(); home.code = 1                                   // 1 = the home network answers
        let app = AppModel(settings: s, arguments: [], pairedStore: hubs,
                           identityStore: MemoryRelayIdentityStore(me.encoded()), makeRelayLink: { _ in relay },
                           lanProbe: { _ in home.code == 1 }, watchRoutes: true,
                           pushDefaults: UserDefaults(suiteName: "pp-route-p-\(UUID().uuidString)")!,
                           routeCheckSeconds: 0.05)
        XCTAssertEqual(app.route, .lan)

        home.code = 0                                                     // the phone leaves the house
        for _ in 0..<100 where app.route != .relay { try await Task.sleep(nanoseconds: 50_000_000) }
        XCTAssertEqual(app.route, .relay, "the watch loop must re-probe and move to the relay with nobody asking it to")

        home.code = 1                                                     // and home again
        for _ in 0..<100 where app.route != .lan { try await Task.sleep(nanoseconds: 50_000_000) }
        XCTAssertEqual(app.route, .lan, "and it must come back to the home network by itself too")
    }

    /// MUTATION: `await` the crash flush inline in `startRouteWatch` again. A phone with queued reports and a Mac that
    /// does not answer then stalls route selection, push registration and every later pass for minutes.
    func testQueuedCrashReportsThatCannotBeDeliveredDoNotStallTheRouteWatch() async throws {
        let me = RelayIdentity(), relay = FakeRelay()
        relay.handler = { _, _, _, _ in (200, ["ok": true]) }
        let hubs = SecretPairedHubStore(secrets: MemorySecretStore())
        try hubs.save(relay.pairedHub(for: me))
        let s = HubSettings(defaults: UserDefaults(suiteName: "pp-route-\(UUID().uuidString)")!, secrets: MemorySecretStore())
        try s.connect(address: "127.0.0.1:1", token: "pp_tok", hubName: "My Mac")
        final class Counter: @unchecked Sendable { var probes = 0; var flushes = 0 }
        let c = Counter()
        let app = AppModel(settings: s, arguments: [], pairedStore: hubs,
                           identityStore: MemoryRelayIdentityStore(me.encoded()), makeRelayLink: { _ in relay },
                           lanProbe: { _ in c.probes += 1; return true }, watchRoutes: true,
                           pushDefaults: UserDefaults(suiteName: "pp-route-p-\(UUID().uuidString)")!,
                           routeCheckSeconds: 0.05,
                           crashPending: { 3 },
                           crashFlush: { c.flushes += 1; try? await Task.sleep(nanoseconds: 3_600_000_000_000) })   // never finishes
        for _ in 0..<100 where c.probes < 4 { try await Task.sleep(nanoseconds: 50_000_000) }
        XCTAssertGreaterThanOrEqual(c.probes, 4, "the loop kept going while a flush was stuck")
        XCTAssertEqual(c.flushes, 1, "and it did not start a second flush on top of the stuck one")
        _ = app
    }

    /// The probe takes up to three seconds and `useDemoHub()` does not cancel the watch loop, so the demo tap can
    /// land inside the probe. Without the re-check after the await, the switch would overwrite the demo hub with a
    /// real one while the screen still said demo: demo printers on screen, the customer's actual machine on the wire.
    func testTappingDemoDuringAProbeDoesNotSwapTheRealHubBackIn() async throws {
        let me = RelayIdentity(), relay = FakeRelay()
        relay.handler = { _, _, _, _ in (200, ["ok": true]) }
        let hubs = SecretPairedHubStore(secrets: MemorySecretStore())
        try hubs.save(relay.pairedHub(for: me))
        let s = HubSettings(defaults: UserDefaults(suiteName: "pp-route-\(UUID().uuidString)")!, secrets: MemorySecretStore())
        try s.connect(address: "127.0.0.1:1", token: "pp_tok", hubName: "My Mac")
        let letProbeAnswer = Box()                                        // 0 = the probe is still out
        let app = AppModel(settings: s, arguments: [], pairedStore: hubs,
                           identityStore: MemoryRelayIdentityStore(me.encoded()), makeRelayLink: { _ in relay },
                           lanProbe: { _ in
                               while letProbeAnswer.code == 0 { try? await Task.sleep(nanoseconds: 10_000_000) }
                               return false                               // the home network is gone: would pick the relay
                           }, watchRoutes: false,
                           pushDefaults: UserDefaults(suiteName: "pp-route-p-\(UUID().uuidString)")!)

        let switching = Task { await app.reselectRoute() }
        try await Task.sleep(nanoseconds: 150_000_000)                    // the probe is in flight
        app.useDemoHub()                                                  // the customer taps "try the demo"
        letProbeAnswer.code = 1
        await switching.value

        XCTAssertTrue(app.usingDemoHub, "the demo must survive a probe that finished after it")
        XCTAssertTrue(app.hub is MockHub, "the real hub must not be swapped in under a demo screen")
        XCTAssertNil(app.route, "and the route must stay where the demo left it")
    }

    func testTheConnectionIndicatorsKnowAboutTheRelay() {
        XCTAssertEqual(HubRoute.describe(url: nil, demo: false, relay: true), .relay,
                       "a phone with no saved address that is on the relay must not read \"Not connected\"")
        XCTAssertEqual(HubRoute.describe(url: nil, demo: false), .none)
        XCTAssertEqual(HubRoute.describe(url: nil, demo: true, relay: true), .demo)
        XCTAssertTrue(HubRoute.relay.title.contains("relay"))
    }

    func testChoosingIsPure() {
        XCTAssertNil(HubRouting.choose(lanConfigured: false, relayPaired: false, lanReachable: nil))
        XCTAssertEqual(HubRouting.choose(lanConfigured: true, relayPaired: false, lanReachable: false), .lan,
                       "with no relay there is nothing to switch to")
        XCTAssertEqual(HubRouting.choose(lanConfigured: false, relayPaired: true, lanReachable: nil), .relay)
        XCTAssertEqual(HubRouting.choose(lanConfigured: true, relayPaired: true, lanReachable: true), .lan)
        XCTAssertEqual(HubRouting.choose(lanConfigured: true, relayPaired: true, lanReachable: false), .relay)
    }

    // MARK: the customer is told which route, and why it failed

    func testTheRouteIsSaidInPlainEnglish() {
        XCTAssertEqual(ConnectionRoute.lan.summary, "Using your home Wi-Fi")
        XCTAssertTrue(ConnectionRoute.relay.summary.contains("works from anywhere"))
        for text in [ConnectionRoute.lan.summary, ConnectionRoute.relay.summary] {
            XCTAssertFalse(text.lowercased().contains("tailscale"), "never name a private-network product to a customer")
        }
    }

    func testTheFailureCardSaysWhatToDoWhenThereIsNoRelay() {
        let hint = HubRouting.failureHint(route: .lan, relayPaired: false, relayProblem: nil)
        XCTAssertTrue(hint.contains("open PrinterPilot once while you are at home"))
        XCTAssertTrue(HubRouting.failureHint(route: .relay, relayPaired: true, relayProblem: nil).contains("relay"))
        XCTAssertEqual(HubRouting.failureHint(route: .lan, relayPaired: false, relayProblem: "Key damaged."), "Key damaged.")
    }

    /// The relay hint must not assert a cause the app has not established. It read "Check your Mac is on, awake and
    /// online" while the Mac was on, awake, online and answering every request it was sent, and that sentence sent
    /// the investigation after the wrong machine.
    ///
    /// Mutation that turns this red: put any confident claim about the Mac back into the `.relay` branch.
    func testTheRelayHintDoesNotBlameTheMacItCannotSee() {
        let hint = HubRouting.failureHint(route: .relay, relayPaired: true, relayProblem: nil)
        XCTAssertTrue(hint.contains("relay"), "it should still say which road it tried")
        XCTAssertTrue(hint.lowercased().contains("cannot tell"), "and admit it does not know the cause")
        for claim in ["check your mac", "is on", "asleep", "offline", "awake"] {
            XCTAssertFalse(hint.lowercased().contains(claim), "the app cannot see this, so it must not assert it: \(claim)")
        }
    }

    /// The "not connected to your Mac yet" card (a phone with no relay pairing) shows these same measured facts, so a
    /// phone with Local Network switched off is told the switch to flip instead of "get on the same Wi-Fi".
    ///
    /// Mutation that turns this red: make `measuredProblem` return nil for `localNetworkDenied`.
    func testThePhoneWithNoRelayStillLearnsAboutLocalNetworkBeingOff() {
        XCTAssertNil(HubRouting.measuredProblem(relayProblem: nil, localNetworkDenied: false, savedAddressRefused: false))
        XCTAssertNil(HubRouting.measuredProblem(relayProblem: "", localNetworkDenied: false, savedAddressRefused: false))
        XCTAssertEqual(HubRouting.measuredProblem(relayProblem: nil, localNetworkDenied: true, savedAddressRefused: false),
                       HubRouting.localNetworkDeniedText)
        XCTAssertEqual(HubRouting.measuredProblem(relayProblem: nil, localNetworkDenied: false, savedAddressRefused: true),
                       HubRouting.savedAddressRefusedText)
        XCTAssertEqual(HubRouting.measuredProblem(relayProblem: "Key damaged.", localNetworkDenied: true, savedAddressRefused: true),
                       "Key damaged.")
    }

    /// The two measured facts outrank the generic route line, because each names something the customer can change.
    func testAMeasuredRefusalIsPreferredToTheGenericRouteLine() {
        let denied = HubRouting.failureHint(route: .relay, relayPaired: true, relayProblem: nil,
                                           localNetworkDenied: true)
        XCTAssertTrue(denied.contains("Local Network"))
        let refused = HubRouting.failureHint(route: .relay, relayPaired: true, relayProblem: nil,
                                            savedAddressRefused: true)
        XCTAssertTrue(refused.contains("Settings"))
        XCTAssertFalse(refused.lowercased().contains("transport security"), "plain English; he never typed that")
        // A damaged pairing key is still the most specific thing there is, so it stays on top.
        XCTAssertEqual(HubRouting.failureHint(route: .relay, relayPaired: true, relayProblem: "Key damaged.",
                                              localNetworkDenied: true, savedAddressRefused: true), "Key damaged.")
    }

    /// One sentence for one problem: the Connect screen and the Printers screen must not diverge.
    func testTheDeniedPermissionSentenceHasOnlyOneDefinition() {
        XCTAssertEqual(ConnectViewModel.blockedText, HubRouting.localNetworkDeniedText)
    }

    // MARK: pairing by itself

    func testTheMacsPairingAnswerIsParsedAndBearerAuthenticated() async throws {
        StubURLProtocol.reset()
        let mac = RelayIdentity()
        let json = #"{"v":1,"relay":"https://relay.test","hub":"\#(mac.routingPublicKeyB64)","box":"\#(mac.boxPublicKeyB64)","secret":"s3"}"#
        StubURLProtocol.handler = { _, _ in .init(200, json) }
        let p = await RelayEnrollment.fetchPayload(baseURL: URL(string: "http://mac.local:8095")!, token: "pp_tok",
                                                   session: StubURLProtocol.session())
        XCTAssertEqual(p?.hubRouting, mac.routingPublicKeyB64)
        let seen = try XCTUnwrap(StubURLProtocol.seen.first?.request)
        XCTAssertEqual(seen.httpMethod, "POST")
        XCTAssertEqual(seen.url?.path, "/v1/relay/pairing")
        XCTAssertEqual(seen.value(forHTTPHeaderField: "Authorization"), "Bearer pp_tok")
    }

    func testAMacWithTheRelayOffAnswersNothingUsable() async {
        StubURLProtocol.reset()
        StubURLProtocol.handler = { _, _ in .init(404, #"{"reason":"not switched on"}"#) }
        let p = await RelayEnrollment.fetchPayload(baseURL: URL(string: "http://mac.local:8095")!, token: "t",
                                                   session: StubURLProtocol.session())
        XCTAssertNil(p)
    }

    /// HERMETIC (this test used to hang for the 15-minute request floor, `AskTimeouts.floor`, which is why it only finished under
    /// `-test-timeouts-enabled`). `reselectRoute()` awaits `store.refresh()` after it switches to the relay. `pairedStores()` pairs to a
    /// random hub key that is NOT the stand-in relay's, so the relay parked the request for a hub that does not exist and the refresh
    /// waited out the floor, by design (no timeout under 15 minutes). The sibling test above already says so. Same fix: the stand-in
    /// relay IS the paired hub and answers at once, and the home address is a closed port. Nothing pinned changed: route and pairing are
    /// set before the refresh is awaited.
    /// MUTANT: go back to `pairedStores()` (unrelated keys): this test then sits for 15 minutes instead of finishing in about a second.
    func testSavingWithNothingChangedKeepsThePairingEvenAwayFromHome() async throws {
        let me = RelayIdentity(), relay = FakeRelay()
        relay.handler = { _, _, _, _ in (200, ["ok": true]) }
        let hubs = SecretPairedHubStore(secrets: MemorySecretStore())
        try hubs.save(relay.pairedHub(for: me))
        let s = HubSettings(defaults: UserDefaults(suiteName: "pp-route-\(UUID().uuidString)")!, secrets: MemorySecretStore())
        try s.connect(address: "127.0.0.1:1", token: "pp_tok", hubName: "My Mac")   // a closed port: refused at once
        let app = AppModel(settings: s, arguments: [], pairedStore: hubs,
                           identityStore: MemoryRelayIdentityStore(me.encoded()), makeRelayLink: { _ in relay },
                           lanProbe: { _ in false }, watchRoutes: false,
                           pushDefaults: UserDefaults(suiteName: "pp-route-p-\(UUID().uuidString)")!)
        await app.reselectRoute()
        XCTAssertEqual(app.route, .relay)
        app.settingsChanged()                                  // an idle tap on Save
        XCTAssertTrue(app.relayPaired, "an unchanged Save must not strand a phone that is away from home")
        XCTAssertEqual(app.route, .relay, "and it must not bounce back onto a home network that is not there")
    }

    func testSavingADifferentAddressDropsThePairing() throws {
        let app = model(lan: true, paired: try pairedStores())
        try app.settings.connect(address: "127.0.0.1:2", token: "other")
        app.settingsChanged()
        XCTAssertFalse(app.relayPaired)
    }

    func testACancelledProbeDoesNotMoveTheRoute() async throws {
        let app = model(lan: true, paired: try pairedStores(), probe: { _ in nil })
        await app.reselectRoute()
        XCTAssertEqual(app.route, .lan, "we did not find out; that is not the same as the Mac not answering")
    }

    func testTheRealProbeSaysNothingWhenItIsCancelledAndFalseWhenTheMacIsSilent() async {
        let cancelled = Task { await AppModel.probe(seconds: 30) { try? await Task.sleep(nanoseconds: 30_000_000_000); return true } }
        try? await Task.sleep(nanoseconds: 200_000_000)
        cancelled.cancel()
        let c = await cancelled.value
        XCTAssertNil(c, "cancelled while waiting: we did not find out")
        let silent = await AppModel.probe(seconds: 0.2) { try? await Task.sleep(nanoseconds: 30_000_000_000); return true }
        XCTAssertEqual(silent, false, "no answer in time is the Mac not answering")
        let answered = await AppModel.probe(seconds: 5) { true }
        XCTAssertEqual(answered, true)
    }

    func testChangingOrForgettingTheMacDropsTheSavedPairing() throws {
        let stores = try pairedStores()
        let app = model(lan: true, paired: stores)
        XCTAssertTrue(app.relayPaired)
        app.settings.clear()
        app.settingsChanged()
        XCTAssertFalse(app.relayPaired, "a forgotten Mac must not stay reachable through an old pairing")
        XCTAssertNil(app.route)
        XCTAssertNil(stores.0.load(for: stores.2))
    }
}

private final class Box: @unchecked Sendable {
    var value: [String: Any] = [:]
    var code = 200
}

/// Print-finished notifications depend on the hub holding this phone's push token. It used to be sent only to the home
/// address, once, when the token arrived: away from home it was lost without a word.
@MainActor
final class PushOverRelayTests: XCTestCase {
    private func defaults(token: String?) -> UserDefaults {
        let d = UserDefaults(suiteName: "pp-push-\(UUID().uuidString)")!
        if let token { d.set(token, forKey: PushRegistrar.tokenKey) }
        return d
    }

    private func relayModel(relay: FakeRelay, me: RelayIdentity, token: String?) throws -> AppModel {
        let hubs = SecretPairedHubStore(secrets: MemorySecretStore())
        try hubs.save(relay.pairedHub(for: me))
        let settings = HubSettings(defaults: UserDefaults(suiteName: "pp-push-s-\(UUID().uuidString)")!, secrets: MemorySecretStore())
        return AppModel(settings: settings, arguments: [], pairedStore: hubs,
                        identityStore: MemoryRelayIdentityStore(me.encoded()), makeRelayLink: { _ in relay },
                        watchRoutes: false, pushDefaults: defaults(token: token))
    }

    func testAPhoneOnTheRelayRegistersItsPushTokenThroughTheRelay() async throws {
        let me = RelayIdentity(), relay = FakeRelay()
        let box = Box()
        relay.handler = { _, path, _, b in
            if path == "/register-device" { box.value = (b as? [String: Any]) ?? [:] }
            return (200, ["ok": true, "devices": 1])
        }
        let app = try relayModel(relay: relay, me: me, token: "abcd1234abcd")
        XCTAssertEqual(app.route, .relay)
        for _ in 0..<50 where !relay.phoneConnected { try await Task.sleep(nanoseconds: 100_000_000) }
        await app.registerPushIfNeeded()
        XCTAssertEqual(relay.requestsSeen.filter { $0.path == "/register-device" && $0.method == "POST" }.count, 1,
                       "away from home the token must reach the hub through the relay")
        XCTAssertEqual(box.value["device_token"] as? String, "abcd1234abcd")
        XCTAssertEqual(box.value["bundle_id"] as? String, Bundle.main.bundleIdentifier)
        await app.registerPushIfNeeded()
        XCTAssertEqual(relay.requestsSeen.filter { $0.path == "/register-device" }.count, 1, "confirmed once is not repeated every pass")
    }

    func testARefusedRegistrationIsRetriedNotForgotten() async throws {
        let me = RelayIdentity(), relay = FakeRelay()
        let status = Box(); status.code = 500
        relay.handler = { _, _, _, _ in (status.code, ["ok": false]) }
        let app = try relayModel(relay: relay, me: me, token: "abcd1234abcd")
        for _ in 0..<50 where !relay.phoneConnected { try await Task.sleep(nanoseconds: 100_000_000) }
        await app.registerPushIfNeeded()
        status.code = 200
        await app.registerPushIfNeeded()
        XCTAssertEqual(relay.requestsSeen.filter { $0.path == "/register-device" }.count, 2)
    }

    private func registrations(_ relay: FakeRelay) -> Int { relay.requestsSeen.filter { $0.path == "/register-device" }.count }

    func testARotationDuringAnInFlightRegistrationIsNotLost() async throws {
        let me = RelayIdentity(), relay = FakeRelay()
        let d = defaults(token: "tokenAAAA1111")
        relay.handler = { _, path, _, b in
            guard path == "/register-device" else { return (404, [:]) }
            let tok = ((b as? [String: Any])?["device_token"] as? String) ?? ""
            return (tok == "tokenAAAA1111" ? 200 : 500, ["ok": tok == "tokenAAAA1111"])    // the new token's registration fails
        }
        let hubs = SecretPairedHubStore(secrets: MemorySecretStore()); try hubs.save(relay.pairedHub(for: me))
        let app = AppModel(settings: HubSettings(defaults: UserDefaults(suiteName: "pp-push-s-\(UUID().uuidString)")!, secrets: MemorySecretStore()),
                           arguments: [], pairedStore: hubs, identityStore: MemoryRelayIdentityStore(me.encoded()),
                           makeRelayLink: { _ in relay }, watchRoutes: false, pushDefaults: d)
        for _ in 0..<50 where !relay.phoneConnected { try await Task.sleep(nanoseconds: 100_000_000) }
        relay.holdAnswers = true
        let a = Task { await app.registerPushIfNeeded() }                  // registration A, in flight
        for _ in 0..<50 where registrations(relay) < 1 { try await Task.sleep(nanoseconds: 50_000_000) }
        d.set("tokenBBBB2222", forKey: PushRegistrar.tokenKey)            // the token rotates
        app.pushTokenChanged()                                            // registration B starts
        for _ in 0..<50 where registrations(relay) < 2 { try await Task.sleep(nanoseconds: 50_000_000) }
        relay.holdAnswers = false
        relay.releaseHeld()                                               // A answers 200, B answers 500
        await a.value
        try await Task.sleep(nanoseconds: 500_000_000)
        let before = registrations(relay)
        await app.registerPushIfNeeded()
        XCTAssertEqual(registrations(relay), before + 1, "A's 200 must not stand in for B: the hub still holds the old token, so B is tried again")
    }

    /// The ROUTE half of the same guard, which a comment in `AppModel` used to call untestable on the grounds that
    /// "a switch stops the old transport". That is true of the RELAY leg, which `makeRealHub` stops; it is NOT true of
    /// the HOME-NETWORK leg, which is a plain URLSession call a route switch does not cancel. So the late answer is
    /// real and this is the direction that bites: believing a 200 from the home network sets `pushConfirmedToken`, and
    /// every later pass then returns early having never told the relay-side hub this phone's token. The customer sees
    /// print-finished notifications simply stop, with nothing on screen to say why.
    func testALateHomeNetworkAnswerAfterTheRouteSwitchedIsNotBelieved() async throws {
        StubURLProtocol.reset()
        let gate = DispatchSemaphore(value: 0)
        StubURLProtocol.handler = { req, _ in
            // Held on URLSession's own queue, so the main actor stays free for the route switch below. The timeout is
            // so a wiring mistake fails this test instead of hanging the bundle.
            if req.url?.path == "/register-device" { _ = gate.wait(timeout: .now() + 10) }
            return .init(200, #"{"ok":true,"devices":1}"#)
        }
        let me = RelayIdentity(), relay = FakeRelay()
        relay.handler = { _, _, _, _ in (200, ["ok": true, "devices": 1]) }
        let d = defaults(token: "tokenAAAA1111")
        let hubs = SecretPairedHubStore(secrets: MemorySecretStore()); try hubs.save(relay.pairedHub(for: me))
        let s = HubSettings(defaults: UserDefaults(suiteName: "pp-push-s-\(UUID().uuidString)")!, secrets: MemorySecretStore())
        try s.connect(address: "127.0.0.1:1", token: "pp_tok", hubName: "My Mac")
        let home = Box(); home.code = 1                                   // 1 = the home network answers
        let app = AppModel(settings: s, arguments: [], pairedStore: hubs,
                           identityStore: MemoryRelayIdentityStore(me.encoded()), makeRelayLink: { _ in relay },
                           lanProbe: { _ in home.code == 1 }, watchRoutes: false, pushDefaults: d,
                           session: StubURLProtocol.session())
        XCTAssertEqual(app.route, .lan, "both routes exist and the home network is unprobed: it goes first")

        let inFlight = Task { await app.registerPushIfNeeded() }           // registration over the home network, held
        for _ in 0..<100 where !StubURLProtocol.seen.contains(where: { $0.request.url?.path == "/register-device" }) {
            try await Task.sleep(nanoseconds: 50_000_000)
        }
        home.code = 0                                                     // the phone leaves the house mid-request
        await app.reselectRoute()
        XCTAssertEqual(app.route, .relay, "the home network stopped answering, so the relay takes over")

        gate.signal()                                                     // the home network's 200 lands, late
        await inFlight.value
        for _ in 0..<50 where !relay.phoneConnected { try await Task.sleep(nanoseconds: 100_000_000) }
        let before = registrations(relay)
        await app.registerPushIfNeeded()
        XCTAssertEqual(registrations(relay), before + 1,
                       "the home network's late 200 said nothing about the relay, so the token must be sent again over it")
    }

    /// The TOKEN half of the guard, which the epoch half does NOT cover, and the case is reachable in ordinary use.
    /// `AppDelegate.didRegisterForRemoteNotifications` writes the new token into defaults and only THEN calls
    /// `pushTokenChanged()` — and only if `onPushToken` is set, which it is not until the first `.onAppear`. So a
    /// token can change with the epoch unmoved. The harm is customer-visible and sticky: a refusal about a token
    /// this phone no longer has would put "your Mac refused this phone's notification setup" on the Settings card
    /// and leave it there until the token or the Mac changes again.
    func testARefusalAboutATokenThePhoneNoLongerHasIsNotShownToTheCustomer() async throws {
        let me = RelayIdentity(), relay = FakeRelay()
        let d = defaults(token: "tokenAAAA1111")
        relay.handler = { _, path, _, b in
            guard path == "/register-device" else { return (404, [:]) }
            let tok = ((b as? [String: Any])?["device_token"] as? String) ?? ""
            return (tok == "tokenAAAA1111" ? 422 : 200, ["reason": "device_token must be the phone's push token."])
        }
        let hubs = SecretPairedHubStore(secrets: MemorySecretStore()); try hubs.save(relay.pairedHub(for: me))
        let app = AppModel(settings: HubSettings(defaults: UserDefaults(suiteName: "pp-push-s-\(UUID().uuidString)")!, secrets: MemorySecretStore()),
                           arguments: [], pairedStore: hubs, identityStore: MemoryRelayIdentityStore(me.encoded()),
                           makeRelayLink: { _ in relay }, watchRoutes: false, pushDefaults: d)
        for _ in 0..<50 where !relay.phoneConnected { try await Task.sleep(nanoseconds: 100_000_000) }
        relay.holdAnswers = true
        let a = Task { await app.registerPushIfNeeded() }                  // A, in flight, will be refused 422
        for _ in 0..<50 where registrations(relay) < 1 { try await Task.sleep(nanoseconds: 50_000_000) }
        // The token changes with NO epoch bump: exactly what the AppDelegate does before `onPushToken` exists.
        d.set("tokenBBBB2222", forKey: PushRegistrar.tokenKey)
        relay.holdAnswers = false
        relay.releaseHeld()
        await a.value
        XCTAssertNil(app.pushProblem,
                     "the 422 was about a token this phone no longer has, so it must not be reported against the new one")
    }

    func testADefinitiveRefusalIsReportedAndStopsRetryingUntilTheTokenChanges() async throws {
        let me = RelayIdentity(), relay = FakeRelay()
        relay.handler = { _, _, _, _ in (422, ["reason": "device_token must be the phone's push token."]) }
        let d = defaults(token: "tokenAAAA1111")
        let hubs = SecretPairedHubStore(secrets: MemorySecretStore()); try hubs.save(relay.pairedHub(for: me))
        let app = AppModel(settings: HubSettings(defaults: UserDefaults(suiteName: "pp-push-s-\(UUID().uuidString)")!, secrets: MemorySecretStore()),
                           arguments: [], pairedStore: hubs, identityStore: MemoryRelayIdentityStore(me.encoded()),
                           makeRelayLink: { _ in relay }, watchRoutes: false, pushDefaults: d)
        for _ in 0..<50 where !relay.phoneConnected { try await Task.sleep(nanoseconds: 100_000_000) }
        await app.registerPushIfNeeded()
        XCTAssertEqual(registrations(relay), 1)
        XCTAssertTrue(app.pushProblem?.contains("422") == true, "the customer-visible state must say it failed")
        await app.registerPushIfNeeded()
        await app.registerPushIfNeeded()
        XCTAssertEqual(registrations(relay), 1, "a refusal does not get better by asking again every 20 seconds")
        d.set("tokenBBBB2222", forKey: PushRegistrar.tokenKey)
        app.pushTokenChanged()
        try await Task.sleep(nanoseconds: 700_000_000)
        XCTAssertEqual(registrations(relay), 2, "a new token is a new chance")
    }

    func testAServerErrorKeepsRetryingAndReportsNothing() async throws {
        let me = RelayIdentity(), relay = FakeRelay()
        relay.handler = { _, _, _, _ in (503, ["ok": false]) }
        let app = try relayModel(relay: relay, me: me, token: "tokenAAAA1111")
        for _ in 0..<50 where !relay.phoneConnected { try await Task.sleep(nanoseconds: 100_000_000) }
        await app.registerPushIfNeeded()
        await app.registerPushIfNeeded()
        XCTAssertEqual(registrations(relay), 2)
        XCTAssertNil(app.pushProblem)
    }

    func testNoTokenMeansNothingIsSent() async throws {
        let me = RelayIdentity(), relay = FakeRelay()
        let app = try relayModel(relay: relay, me: me, token: nil)
        await app.registerPushIfNeeded()
        XCTAssertTrue(relay.requestsSeen.isEmpty)
    }

    func testTheHomeNetworkRegistrationIsUnchanged() throws {
        let s = HubSettings(defaults: UserDefaults(suiteName: "pp-push-\(UUID().uuidString)")!, secrets: MemorySecretStore())
        try s.connect(address: "10.1.2.3:8095", token: "tok")
        let req = try XCTUnwrap(PushRegistrar.request(token: "deadbeef", settings: s))
        XCTAssertEqual(req.url?.absoluteString, "http://10.1.2.3:8095/register-device")
        let sent = StubURLProtocol.json(req.httpBody)
        XCTAssertEqual(sent["device_token"] as? String, "deadbeef")
        XCTAssertNil(PushRegistrar.body(token: ""))
    }
}

/// `CleartextReach` is a MODEL of Apple's `NSAllowsLocalNetworking` rule, and a model that drifts from the platform
/// hands back the exact bug it was written to prevent. So the first test here does not check the model against a list
/// someone typed: it checks it against a REAL `URLSession` on this device, case by case, and fails if the two ever
/// disagree. That test is the authority. The pure ones below are documentation of the cases that matter.
///
/// Why this is worth a real network test. The cameras died because a saved Tailscale address became unloadable, and the
/// first attempt to confirm that was run against a **macOS** bundle, where `NSAllowsLocalNetworking` ALLOWS `100.64/10`
/// — the opposite of the iOS answer. A measurement taken on the wrong platform is a confident lie, and the only defence
/// is to measure where the app actually runs.
@MainActor
final class CleartextReachTests: XCTestCase {

    /// -1022: ATS refused a cleartext or weak-TLS load.
    private static let atsBlocked = NSURLErrorAppTransportSecurityRequiresSecureConnection

    /// HERMETIC: every probe goes through a loopback proxy this test owns, so none of these made-up hosts is ever contacted
    /// and no timeout is waited out. ATS still decides on the URL asked for, before any connection.
    private var proxy: LocalProxyStub!
    override func setUp() async throws {
        proxy = try LocalProxyStub()
        try await proxy.start()
    }
    override func tearDown() async throws { proxy.stop() }

    /// Did ATS — and nothing else — stop this load? Anything else (here: a 200 from the test's own proxy) means it was permitted.
    private func atsRefuses(_ urlString: String) async throws -> Bool { try await proxy.atsRefuses(urlString) }

    /// Hosts chosen so none of them exists: an allowed one fails with a network error, never an answer, so the test
    /// does not depend on the user's Wi-Fi or on any machine being switched on.
    private static let cases: [String] = [
        // refused: the shared range Tailscale hands out, and its MagicDNS name
        "http://100.64.1.2:8095/v1/health",
        "http://100.126.9.9:8095/v1/health",
        "http://pp-probe.tailnet-probe.ts.net:8095/v1/health",
        // refused: ordinary public names and addresses, and one octet outside 172.16/12
        "http://pp-probe.example.com/v1/health",
        "http://172.32.1.1:8095/v1/health",
        // permitted: the hub at home, in every shape the app can produce
        "http://192.168.50.26:8095/v1/health",
        "http://10.1.2.3:8095/v1/health",
        "http://172.20.1.1:8095/v1/health",
        "http://169.254.1.2:8095/v1/health",
        "http://127.0.0.1:8099/v1/health",
        "http://pp-probe.local:8095/v1/health",
        "http://pp-probe:8095/v1/health",
        // permitted: TLS is not a cleartext question
        "https://pp-probe.example.com/v1/health",
        // IPv6, BOTH SIDES. Without these the drift test covered only v4 and the model could be quietly wrong about
        // a whole address family — the dimension-not-covered failure. Loopback, link-local and unique-local are the
        // shapes a hub at home takes; the 2000::/3 case is ordinary public IPv6 and must be refused.
        "http://[::1]:8099/v1/health",
        "http://[fe80::1]:8095/v1/health",
        "http://[fd00::1]:8095/v1/health",
        "http://[fc00::1]:8095/v1/health",
        "http://[2001:4860:4860::8888]:8095/v1/health",
    ]

    /// THE DRIFT GUARD. Mutation that turns it red: add `100.64/10` to the permitted ranges in `CleartextReach`, or
    /// remove `NSAllowsLocalNetworking` from `Info.plist`.
    func testTheModelAgreesWithRealATSOnThisDevice() async throws {
        for address in Self.cases {
            let url = try XCTUnwrap(URL(string: address))
            let refusedForReal = try await atsRefuses(address)
            let modelPermits = CleartextReach.permitsLoad(url)
            XCTAssertEqual(modelPermits, !refusedForReal,
                           "CleartextReach and the platform disagree about \(address): the model says "
                           + "\(modelPermits ? "permitted" : "refused") and ATS says "
                           + "\(refusedForReal ? "refused" : "permitted"). One of them is wrong and it is probably "
                           + "the model — fix CleartextReach, do not relax Info.plist.")
        }
    }

    // MARK: the cases that matter, without a network

    /// The address the user's phone actually held. Mutation: treat `100.x` as private.
    func testATailscaleAddressIsNotLoadable() {
        XCTAssertFalse(CleartextReach.permitsCleartext(host: "100.64.10.20"))
        XCTAssertFalse(CleartextReach.permitsCleartext(host: "100.64.0.1"))
        XCTAssertFalse(CleartextReach.permitsCleartext(host: "100.127.255.254"))
        XCTAssertFalse(CleartextReach.permitsCleartext(host: "my-mac-1.example-tailnet.ts.net"))
    }

    /// The hub at home must keep working, in every shape `HubFinder` and `HubSettings` can produce.
    func testTheHubAtHomeIsLoadable() {
        for host in ["192.168.50.21", "10.0.0.5", "172.16.0.1", "172.31.255.254", "169.254.1.1",
                     "127.0.0.1", "my-mac.local", "my-mac.local.", "my-mac",
                     "::1", "0:0:0:0:0:0:0:1", "[fe80::1]", "fe80::1%en0", "fd00::1", "[fc00::1]"] {
            XCTAssertTrue(CleartextReach.permitsCleartext(host: host), "\(host) is a hub at home and must be reachable")
        }
    }

    /// Boundaries, because an off-by-one here silently either breaks a real hub or permits the public internet.
    func testTheRangeEdges() {
        XCTAssertFalse(CleartextReach.permitsCleartext(host: "172.15.255.255"))
        XCTAssertTrue(CleartextReach.permitsCleartext(host: "172.16.0.0"))
        XCTAssertTrue(CleartextReach.permitsCleartext(host: "172.31.255.255"))
        XCTAssertFalse(CleartextReach.permitsCleartext(host: "172.32.0.0"))
        XCTAssertFalse(CleartextReach.permitsCleartext(host: "99.64.1.1"))
        XCTAssertFalse(CleartextReach.permitsCleartext(host: "11.0.0.1"))
        // Public IPv6, and the nibble either side of fe80::/10 and fc00::/7.
        XCTAssertFalse(CleartextReach.permitsCleartext(host: "2001:4860:4860::8888"))
        XCTAssertFalse(CleartextReach.permitsCleartext(host: "fec0::1"))
        XCTAssertFalse(CleartextReach.permitsCleartext(host: "fb00::1"))
    }

    /// A NAME that merely looks numeric is a name. Mutation: parse octets with a prefix match and `10.example.com`
    /// becomes a permitted cleartext host on the public internet.
    func testANameThatLooksNumericIsStillAName() {
        XCTAssertFalse(CleartextReach.permitsCleartext(host: "10.example.com"))
        XCTAssertFalse(CleartextReach.permitsCleartext(host: "192.168.evil.com"))
        XCTAssertFalse(CleartextReach.permitsCleartext(host: "127.0.0.1.example.com"))
        XCTAssertFalse(CleartextReach.permitsCleartext(host: "192.168.1"))
        XCTAssertFalse(CleartextReach.permitsCleartext(host: "192.168.1.256"))
    }

    /// `https` is never refused for being cleartext, and a URL with no host (`mailto:`) is not a hub address and is
    /// left to the network layer rather than refused here.
    func testTLSAndTheHostlessAreLeftAlone() throws {
        XCTAssertTrue(CleartextReach.permitsLoad(try XCTUnwrap(URL(string: "https://anything.example.com/x"))))
        XCTAssertTrue(CleartextReach.permitsLoad(try XCTUnwrap(URL(string: "mailto:alex@example.com"))))
    }

    /// The whole regression in one line: the address the user's phone had saved, on the default port, refused. Mutation:
    /// permit `100.64/10` anywhere in `CleartextReach`.
    func testTheSavedTailscaleURLIsRefused() throws {
        XCTAssertFalse(CleartextReach.permitsLoad(try XCTUnwrap(URL(string: "http://100.64.10.20/x"))))
        XCTAssertFalse(CleartextReach.permitsLoad(try XCTUnwrap(URL(string: "http://100.64.10.20:8095/v1/health"))))
        XCTAssertFalse(CleartextReach.permitsLoad(
            try XCTUnwrap(URL(string: "http://my-mac-1.example-tailnet.ts.net:8095/v1/health"))))
    }
}
