import Combine
import Foundation
import SwiftUI
import UIKit
import UserNotifications

/// Top-level app state: which hub we talk to, and the store of printers.
@MainActor
final class AppModel: ObservableObject {
    let settings: HubSettings
    let store = HubStore()
    let prefs: NotificationPrefs
    let queue = QueueModel()
    let lists = ListsModel()
    /// Which alerts the customer has seen, and which have already been announced.
    let alertsRead: AlertReadState
    @Published private(set) var hub: HubAPI?
    @Published private(set) var usingDemoHub = false
    /// Models arriving from the share sheet and `printerpilot://` links.
    let arrivals: ArrivalsModel
    /// The printer the app should show next, set by a tap on an alert, on a notification or on a
    /// Live Activity. `RootView` consumes it and sets it back to nil.
    @Published var showPrinterId: String?
    /// The chat conversation the app should open next, set by a tap on a devd notification (`event: dev_job`, carrying
    /// `thread_id`). `RootView` opens the Chat tab on it and sets it back to nil.
    @Published var showChatThreadId: String?

    /// Drives one Live Activity per running print. Held here because it has to outlive any one
    /// screen: the activity belongs to the print, not to whatever tab happens to be on top.
    let printActivities = PrintActivityController()
    private var alertNotifier: AlertNotifier?

    /// Which road the app is on right now, so Settings and the "can't reach" card can say so. nil = not connected.
    @Published private(set) var route: ConnectionRoute?
    /// Set only when the phone's own pairing key is damaged or unreadable: the one relay problem the customer must hear about.
    @Published private(set) var relayProblem: String?
    /// iOS refused to let the app look at the local network, so the phone CANNOT find its Mac at home however long it
    /// waits. `BonjourHubFinder` has always detected this (`kDNSServiceErr_PolicyDenied`) and `findHomeNetwork` threw
    /// the answer away, so the one failure the customer can actually fix was the one nothing ever said. A guard that
    /// cannot report its own failure is not a guard.
    @Published private(set) var localNetworkDenied = false

    private var mock: MockHub?
    private var cancellables = Set<AnyCancellable>()

    // The relay route. `pairedRecord` is what pairing saved: the phone's key and the Mac it talks to.
    private let pairedStore: PairedHubStore
    private let identityStore: RelayIdentityStore
    /// Pairing by account (AccountDiscovery.swift). Internal vars so tests can stand in for Apple's sheet and the Keychain.
    var accountSigner: AccountSigner = AppleAccountSigner()
    var accountMemory: SecretStore = KeychainStore(service: "com.owlkaltd.printerpilot.account")
    /// Where the notification extension finds the home-network door (`NotificationDoor`). Internal so a test can stand in.
    var doorStore: SecretStore = KeychainStore(service: NotificationDoor.service)
    @Published private(set) var isPairingByAccount = false
    private let makeRelayLink: (URL) -> RelayLink
    /// nil = the probe was cancelled or could not run: "we did not find out", which must never move the route.
    private let lanProbe: (HubAPI) async -> Bool?
    /// The home-network address + token the current hub was built from; a pairing is dropped only when THIS changes.
    private var connectedKey = ""
    private var pairedRecord: (identity: RelayIdentity, hub: PairedHub)?
    private var relayTransport: RelayTransport?
    private var routeTask: Task<Void, Never>?
    private var lastEnrollAttempt: Date?
    /// Whether the hub has accepted this phone's push token over the CURRENT route. Cleared whenever the route or the
    /// Mac changes and whenever a new token arrives, and the watch loop retries until it is true.
    private var pushConfirmedToken: String?
    /// A token the hub definitively refused. Not retried until the token (or the Mac) changes: asking again cannot help.
    private var pushRefusedToken: String?
    /// Bumped whenever the route or the Mac changes, so an answer to a request made over the OLD one is not believed.
    private var pushEpoch = 0
    /// One line for the customer when the hub has refused this phone's notification setup. nil = fine or unknown.
    @Published private(set) var pushProblem: String?
    private let pushDefaults: UserDefaults
    private let urlSession: URLSession
    /// The Mac's encrypted door on the home network (`HubTLS`).
    private let tls: HubTLS
    /// The address the client in use was built with. When the door moves, the client must follow.
    private var clientURL: URL?
    private var lastDoorCheck: Date?
    /// Settings were just changed by the customer: whichever hub answers at the saved address is the one they mean.
    private var meetingAnew = false
    /// The Mac has been reached encrypted before and now cannot be, so nothing is sent to it at home.
    @Published private(set) var doorProblem: String?
    /// The one sentence about what is wrong with this phone's connection, for the screens that explain a failure.
    var connectionProblem: String? { relayProblem ?? doorProblem }
    /// Passes in a row (about 20 s apart) that ended this way. One is a hiccup, and signing out would be bad advice for it.
    private var doorProblemPasses = 0
    static let doorProblemText = "The secure connection to your Mac didn't answer, so nothing was sent. Try again in a moment."
    static let doorProblemPersistsText = "The secure connection to your Mac still isn't working, so nothing was sent. "
        + "To reconnect, open Settings, sign out, then sign in again."
    /// Talking to the Mac on the home network without encryption: an older Mac, or one whose encrypted door is not open.
    var connectedUnencrypted: Bool { !usingDemoHub && route == .lan && clientURL?.scheme == "http" }
    /// The Connection row in Settings, the one place that mentions encryption. `reaching`: the Mac is answering now.
    func connectionWords(reaching: Bool) -> String {
        reaching && connectedUnencrypted ? "Connected without encryption" : currentRouteKind.title
    }
    /// MEASURED, so nobody re-argues it: one probe is `GET /v1/health`, 161 bytes of headers + 512 of body + about 150 of
    /// request, roughly 0.85 KB. Every 20 s is 180 an hour, about 150 KB an hour (about 230 KB with a fresh connection
    /// each time), and ONLY while the app is open AND both routes exist. Away from home the home address is a private
    /// one with no route over mobile data, so a probe sends nothing and fails at once or at the 3 s cap. The app
    /// declares no background modes, so iOS suspends it within seconds of leaving the screen and the loop stops by
    /// itself: nothing runs in the background and no backoff code is needed. Battery was NOT measured (no device here).
    static let routeCheckSeconds: UInt64 = 20
    /// The watch loop's own interval, so a test can drive the LOOP rather than only the step it calls by hand.
    /// Production never passes this. Without the seam, deleting `reselectRoute()` from `startRouteWatch` breaks
    /// nothing any test can see: the app would simply never fail over on its own, which is the whole feature.
    private let routeCheckNanos: UInt64
    var relayPaired: Bool { pairedRecord != nil }

    // Finding the Mac on the home Wi-Fi without being told its address (`LANHome.swift`).
    private let hubFinder: HubFinder
    private let verifyLANIdentity: (URL, String) async -> Bool
    private let fetchLANCredential: (RelayTransport) async -> String?
    private let lanCredentials: LANCredentialStore
    /// A home-network door the phone FOUND and PROVED belongs to the paired Mac. In memory only: the address is not
    /// remembered, because a router reassigns it; the next launch finds it again in about a second, over the relay
    /// meanwhile. A manually saved address (`settings`) always wins over this.
    private var foundLAN: (url: URL, token: String)?
    private var lastDiscovery: Date?
    /// Searching costs a few seconds of radio, so while the phone is only on the relay it searches at most this often
    /// (launch and coming back to the foreground always search). Also the fastest the phone can flip between routes.
    private let discoveryInterval: TimeInterval
    private let crashPending: () -> Int
    private let crashFlush: () async -> Void
    private var flushingCrashes = false

    /// Production init: picks the real hub from Settings, or the MockHub in the simulator
    /// (and whenever `--mockhub` is passed) so the simulator shows the real app.
    init(settings: HubSettings = HubSettings(), arguments: [String] = ProcessInfo.processInfo.arguments,
         pairedStore: PairedHubStore = SecretPairedHubStore(),
         identityStore: RelayIdentityStore = KeychainRelayIdentityStore(),
         makeRelayLink: @escaping (URL) -> RelayLink = { URLSessionRelayLink(baseURL: $0) },
         lanProbe: @escaping (HubAPI) async -> Bool? = AppModel.defaultLANProbe,
         watchRoutes: Bool = true,
         pushDefaults: UserDefaults = .standard,
         session: URLSession = .hub, tls: HubTLS = .shared,
         routeCheckSeconds: Double = Double(AppModel.routeCheckSeconds),
         hubFinder: HubFinder = BonjourHubFinder(),
         verifyLANIdentity: ((URL, String) async -> Bool)? = nil,
         fetchLANCredential: @escaping (RelayTransport) async -> String? = LANHome.fetchCredentialOverRelay,
         lanSecrets: SecretStore = KeychainStore(service: "com.owlkaltd.printerpilot.lan"),
         discoveryInterval: TimeInterval = 60,
         crashPending: @escaping () -> Int = { CrashReporter.shared.pendingCount() },
         crashFlush: @escaping () async -> Void = { _ = await CrashReporter.shared.flush() }) {
        self.crashPending = crashPending
        self.crashFlush = crashFlush
        self.hubFinder = hubFinder
        self.verifyLANIdentity = verifyLANIdentity
            ?? { await HubIdentityCheck.verifyOnNetwork(base: $0, expectedRouting: $1, session: session, tls: tls) }
        self.fetchLANCredential = fetchLANCredential
        self.lanCredentials = LANCredentialStore(secrets: lanSecrets)
        self.discoveryInterval = discoveryInterval
        self.routeCheckNanos = UInt64(max(0.001, routeCheckSeconds) * 1_000_000_000)
        #if DEBUG
        let settings = Self.seededAccountSettings(arguments: arguments) ?? settings
        #endif
        settings.bootstrapFromBundleIfNeeded()
        self.settings = settings
        self.prefs = NotificationPrefs()
        self.alertsRead = AlertReadState()
        self.arrivals = ArrivalsModel(store: AppModel.makeInbox(arguments: arguments))
        self.pushDefaults = pushDefaults
        self.urlSession = session
        self.tls = tls
        self.pairedStore = pairedStore
        self.identityStore = identityStore
        self.makeRelayLink = makeRelayLink
        self.lanProbe = lanProbe
        #if DEBUG
        // A UI test starts with no relay pairing left over from an earlier one. The pairing is kept in the Keychain,
        // which outlives a launch, and the made-up hub takes new relay keys every time it is reset: a kept pairing sends
        // to a hub that no longer exists, so one slow health probe switched the app to a relay nobody answered.
        if arguments.contains("--reset-ui-state") { pairedStore.clear() }
        #endif
        loadPairedRecord()
        connectedKey = Self.connectionKey(settings)
        if arguments.contains("--reset-ui-state") {
            UserDefaults.standard.removeObject(forKey: "printersSegment")
            // The tile pictures kept on disk since #184 are UI state too: without this a run that turns pictures off
            // (`--mockhub-no-pictures`) showed the pictures an earlier run had saved, so a test could not get a
            // picture-less tile.
            PictureDiskCache.shared?.removeAll()
        }
        var forceMock = arguments.contains("--mockhub")
        #if targetEnvironment(simulator)
        if !settings.isConfigured && pairedRecord == nil { forceMock = true }
        #endif
        if forceMock {
            let quiet = arguments.contains("--uitesting")
            // ONE PRINTER IS THE COMMON CUSTOMER, and the mock's five made it the
            // one configuration never seen on screen. `--mockhub-one` trims the
            // fixture to a single printer so the collapse in `PrintersView` (the
            // Printers tab BECOMES that printer's page) can actually be tested.
            let m = MockHub(ticking: !quiet, onlyFirstPrinter: arguments.contains("--mockhub-one"),
                            libraryUnavailable: arguments.contains("--mockhub-no-library"),
                            libraryFailsOnce: arguments.contains("--mockhub-library-fails-once"),
                            adaptUnavailable: arguments.contains("--mockhub-no-adapt"),
                            importUnavailable: arguments.contains("--mockhub-no-import"),
                            adaptMode: arguments.contains("--mockhub-adapt-hold") ? .hold
                                : arguments.contains("--mockhub-adapt-refuse") ? .refuseAfterClick
                                : arguments.contains("--mockhub-adapt-colours") ? .colours : .normal,
                            queueUnavailable: arguments.contains("--mockhub-no-queue"),
                            downCameras: arguments.contains("--mockhub-camera-down") ? ["u1"] : [],
                            hangsForever: Self.hangRequested(arguments),
                            slicerMode: Self.slicerMode(arguments),
                            skippedObjects: arguments.contains("--mockhub-skipped"),
                            fleetPrinting: arguments.lazy.compactMap { a -> Int? in
                                guard a.hasPrefix("--mockhub-fleet=") else { return nil }
                                return Int(a.dropFirst("--mockhub-fleet=".count))
                            }.first,
                            plateObjects: arguments.compactMap { $0.hasPrefix("--mockhub-objects=") ? Int($0.dropFirst("--mockhub-objects=".count)) : nil }.first ?? 0,
                            listsUnavailable: arguments.contains("--mockhub-no-lists"),
                            richQueues: arguments.contains("--mockhub-rich-queues"),
                            // The hub already holds a Meshy key (its owner set it on the Mac). Without this the demo hub
                            // has none, and the Meshy door is absent from Make: the phone never asks for a key.
                            meshyKeyStored: arguments.contains("--mockhub-meshy-key"),
                            u1Finished: arguments.contains("--mockhub-u1-finished"))
            mock = m
            hub = m
            usingDemoHub = true
            // A STEP file in the demo Library, so "Make printable" can be walked (UI tests).
            if arguments.contains("--mockhub-step-model") { Task { await m.receiveGenerated(MockHub.stepFixture) } }
        } else {
            hub = makeRealHub()
            // Only a real hub's answer is kept between launches (the demo's is made up, and tests must not share one).
            store.lastKnownURL = HubStore.defaultLastKnownURL
            store.keepPendingOrder(in: .standard)
        }
        let watch = watchRoutes && !forceMock
        wireFailureConfirmation()
        store.configure(hub: hub)
        queue.configure(hub: hub)
        lists.configure(hub: hub)
        LegacyMigration.run()
        wirePrefs()
        wireQueue()
        wireAlerts()
        arrivals.hubProvider = { [weak self] in self?.hub }
        if watch { startRouteWatch() }
    }

    /// How the mock slicer behaves, from the launch arguments: the states a real Mac can be in that the happy path never shows.
    private static func slicerMode(_ args: [String]) -> MockSlicer.Mode {
        if args.contains("--mockhub-no-slicer") { return .unavailable }
        if args.contains("--mockhub-slicer-no-schema") { return .noSchema }
        if args.contains("--mockhub-slicer-no-preset-values") { return .noPresetValues }
        if args.contains("--mockhub-slicer-no-profiles") { return .noProfiles }
        if args.contains("--mockhub-slicer-no-defaults") { return .noDefaults }
        if args.contains("--mockhub-slicer-defaults-fail") { return .defaultsFail }
        if args.contains("--mockhub-slice-fails") { return .sliceFails }
        if args.contains("--mockhub-slice-hold") { return .hold }
        if args.contains("--mockhub-slice-refuse") { return .refuseSlice }
        return .normal
    }

    /// `--mockhub-hang` is a test aid and exists only in debug builds; a shipped build cannot be told to hang.
    private static func hangRequested(_ arguments: [String]) -> Bool {
        #if DEBUG
        return arguments.contains("--mockhub-hang")
        #else
        return false
        #endif
    }

    /// The App Group inbox. Under UI tests it is a scratch folder, wiped on launch, so a test never sees
    /// another run's leftovers and never touches the real inbox; `--seed-inbox-*` then puts items in it.
    private static func makeInbox(arguments: [String]) -> InboxStore? {
        #if DEBUG
        if arguments.contains("--uitesting") {
            let dir = FileManager.default.temporaryDirectory.appendingPathComponent("pp-ui-inbox", isDirectory: true)
            try? FileManager.default.removeItem(at: dir)
            let store = InboxStore(root: dir)
            InboxSeeds.apply(arguments: arguments, to: store)
            return store
        }
        #endif
        return InboxStore.shared()
    }

    /// Test/preview init with an explicit hub.
    init(hub: HubAPI, settings: HubSettings = HubSettings(defaults: UserDefaults(suiteName: "pp-test-\(UUID().uuidString)")!,
                                                          secrets: MemorySecretStore()),
         prefsDefaults: UserDefaults = UserDefaults(suiteName: "pp-test-prefs-\(UUID().uuidString)")!,
         inbox: InboxStore? = nil) {
        self.routeCheckNanos = AppModel.routeCheckSeconds * 1_000_000_000
        self.settings = settings
        self.prefs = NotificationPrefs(defaults: prefsDefaults)
        self.alertsRead = AlertReadState(defaults: prefsDefaults)
        self.arrivals = ArrivalsModel(store: inbox)
        self.pushDefaults = prefsDefaults
        self.urlSession = .hub
        self.tls = .shared
        self.pairedStore = SecretPairedHubStore(secrets: MemorySecretStore())
        self.identityStore = MemoryRelayIdentityStore()
        self.makeRelayLink = { URLSessionRelayLink(baseURL: $0) }
        self.lanProbe = AppModel.defaultLANProbe
        self.hubFinder = BonjourHubFinder()
        self.verifyLANIdentity = { await HubIdentityCheck.verifyOnNetwork(base: $0, expectedRouting: $1) }
        self.fetchLANCredential = LANHome.fetchCredentialOverRelay
        self.lanCredentials = LANCredentialStore(secrets: MemorySecretStore())
        self.discoveryInterval = 60
        self.crashPending = { CrashReporter.shared.pendingCount() }
        self.crashFlush = { _ = await CrashReporter.shared.flush() }
        self.hub = hub
        self.usingDemoHub = hub.isMock
        wireFailureConfirmation()
        store.configure(hub: hub)
        queue.configure(hub: hub)
        lists.configure(hub: hub)
        wirePrefs()
        arrivals.hubProvider = { [weak self] in self?.hub }
        wireQueue()
        wireAlerts()
    }

    /// Every preference change goes to the hub; the hub generates the pushes, so a switch only
    /// works once the hub knows about it.
    private func wirePrefs() {
        prefs.printerIdsProvider = { [weak self] in self?.store.printers.map(\.id) ?? [] }
        // The send's failure is SHOWN in Settings (`NotificationPrefs.syncProblem`); it used to be `try?` (review B10).
        prefs.sendToHub = { [weak self] payload in
            guard let hub = self?.hub else { throw HubError.notConfigured }
            try await hub.updateNotificationPrefs(payload)
        }
        prefs.fetchFromHub = { [weak self] in
            guard let hub = self?.hub else { throw HubError.notConfigured }
            return try await hub.notificationPrefs()
        }
        prefs.sendAICheck = { [weak self] id, on in
            guard let hub = self?.hub else { throw HubError.notConfigured }
            return try await hub.setAICheck(printerId: id, on: on)
        }
    }

    /// The queue says who is free and what is next, and that depends on what the printers are doing, so it is
    /// asked again whenever any printer's state or reachability changes (not on every progress tick).
    private func wireQueue() {
        store.printersPublisher
            .map { $0.map { "\($0.id):\($0.state.rawValue):\($0.online)" }.joined(separator: ",") }
            .removeDuplicates()
            .dropFirst()
            .sink { [weak self] _ in Task { await self?.queue.refresh() } }
            .store(in: &cancellables)
    }

    /// THE ONE PLACE A PRINTER CHANGE TURNS INTO A NOTIFICATION OR A LOCK-SCREEN UPDATE.
    ///
    /// Driven off `HubStore.printers`, which every route into the app already updates: the slow
    /// poll, the per-printer SSE stream, and a reload after a command. So neither the bell nor the
    /// Live Activity depends on which screen the customer happens to be looking at.
    private func wireAlerts() {
        let notifier = AlertNotifier(centre: UNUserNotificationCenter.current(), read: alertsRead, prefs: prefs)
        alertNotifier = notifier
        // WHERE AN ACTIVITY'S PUSH TOKEN GOES. Without this the lock-screen card can only be updated while the app is in
        // the foreground, which is the one state in which the customer does not need it. A hub too old for the route
        // answers `notFound`; that is not an error and is not reported, because the card still works exactly as it did
        // before. `true` only once the hub has it; any other failure (no hub yet, a network or relay blip) is offered
        // again on the next sync, where until then it was swallowed and the card was unreachable by the hub for good.
        printActivities.handOverToken = { [weak self] printerId, token, activityId in
            guard let hub = self?.hub else { return false }
            do { try await hub.registerLiveActivity(printerId: printerId, token: token, activityId: activityId); return true }
            catch HubError.notFound { return true }
            catch { return false }
        }
        // THE HUB'S CHANNEL for a card this app starts. Any failure means "no channel": the card is then started with
        // a token, exactly as before, so a hub that is old or unreachable costs nothing new.
        printActivities.channelForNewCard = { [weak self] in
            guard let hub = self?.hub else { return nil }
            return try? await hub.liveActivityChannel()
        }
        printActivities.reportChannelCard = { [weak self] channelId, startedAt in
            guard let hub = self?.hub else { return false }
            do { _ = try await hub.reportLiveActivityChannelCard(channelId: channelId, startedAt: startedAt); return true }
            catch HubError.notFound { return true }
            catch { return false }
        }
        // THE TOKEN THAT LETS THE HUB START THE CARD (push-to-start), so a new print gets a lock-screen card without
        // the app being opened. `true` only once the hub has it; an old hub (`notFound`) is not retried on every
        // sync, and the card still starts when the app is opened, exactly as before.
        printActivities.handOverStartToken = { [weak self] token in
            guard let hub = self?.hub else { return false }
            let device = UIDevice.current.identifierForVendor?.uuidString ?? ""
            do { try await hub.registerLiveActivityStartToken(token, device: device); return true }
            catch HubError.notFound { return true }
            catch { return false }
        }
        store.printersPublisher
            .removeDuplicates()
            .sink { [weak self] printers in
                guard let self else { return }
                // A printer that is answering again clears its CONDITION rows from the ledger, so
                // the next outage -- and the next driver failure, which has a constant id too --
                // is news rather than a silent repeat.
                self.alertsRead.forget(AlertFeed.recoveredTransientIds(printers: printers,
                                                                       remembered: self.alertsRead.remembered))
                let items = AlertFeed.items(printers: printers, droppedOffline: self.store.droppedOffline)
                Task { @MainActor in
                    await notifier.sweep(items: items)
                    await self.printActivities.sync(printers: printers)
                }
            }
            .store(in: &cancellables)
    }

    /// "Delete my account": everything this phone remembers about the customer's printers goes,
    /// including the lock-screen cards and the home-screen widget's board. A stranger picking up
    /// the phone must not still see the last owner's file names.
    func resetAfterAccountDelete() async {
        prefs.resetToDefaults()
        alertsRead.reset()
        await printActivities.endAll()
    }

    /// Ask the app to show a printer. Set by an alert tap, a notification tap and a Live Activity tap.
    func showPrinter(_ id: String) {
        #if DEBUG
        StallLog.screen("printersNav", "showPrinter \(id) (was \(showPrinterId ?? "nil"))")
        #endif
        showPrinterId = id
    }
    /// A card asked for a SECTION of a printer's page (Load filament -> Filament, Skip that object -> Control's plate map).
    /// The page reads it, scrolls there and clears it. Set together with `showPrinterId`, which opens the page.
    @Published var openSection: PrinterSectionRequest?
    func showPrinter(_ id: String, at section: PrinterSection, openSkip: Bool = false) {
        openSection = PrinterSectionRequest(printerId: id, section: section, openSkip: openSkip)
        showPrinterId = id
    }
    /// A notification's Stop asked for the Stop confirm on this printer (never stops from the lock screen).
    @Published var confirmStopPrinterId: String?
    /// A notification or a check card asked to open the one-screen failure alert (phone-05) for this printer's alert.
    @Published var openAlert: AlertOpenRequest?

    /// Ask the app to open one chat conversation. Set by a devd notification tap.
    func showChat(_ threadId: String) { showChatThreadId = threadId }

    /// Put the app ICON's badge back in step after the customer reads the list. The sweep does
    /// this too, but it only runs when a printer says something, so without this the icon would
    /// keep its number for up to one poll after the bell was cleared.
    func refreshAlertBadge() {
        guard let alertNotifier else { return }
        let items = AlertFeed.items(printers: store.printers, droppedOffline: store.droppedOffline)
        Task { await alertNotifier.refreshBadge(items: items) }
    }

    /// Re-send preferences after (re)connecting.
    func syncPrefs() { Task { await prefs.connectSync() } }

    var isConfigured: Bool { hub != nil }

    /// Tells the store when a failure is CONFIRMED (see `ConnectionDisplay.isConfirmed`), so a failure card that is
    /// already up survives a route change. Reads the live flags at the moment of the question.
    private func wireFailureConfirmation() {
        store.confirmsFailure = { [weak self] error in
            guard let self else { return false }
            let measured = HubRouting.measuredProblem(relayProblem: self.connectionProblem,
                                                      localNetworkDenied: self.localNetworkDenied,
                                                      savedAddressRefused: self.savedAddressRefused) != nil
            return ConnectionDisplay.isConfirmed(error: error, relayPaired: self.relayPaired, measuredProblem: measured)
        }
    }

    // MARK: Routes: home network, or the relay

    /// THE BRANCH THAT WAS MISSING. Until it existed the app could only ever build the home-network client, so a phone
    /// off the home network got "Can't reach the hub" however well the relay worked. Both clients speak `HubAPI`, so
    /// nothing above this line knows which one it has.
    ///
    /// `lanReachable`: nil = not probed (launch: try the home network first, exactly as before the relay existed).
    private func makeRealHub(lanReachable: Bool? = nil) -> HubAPI? {
        if let old = relayTransport { relayTransport = nil; Task { await old.stop() } }
        let lan = lanClient()
        clientURL = lanEndpoint()?.url
        let choice = HubRouting.choose(lanConfigured: lan != nil, relayPaired: pairedRecord != nil, lanReachable: lanReachable)
        route = choice
        // The notification extension knocks on the home-network door the app last used, then tries the relay (wave 3). Kept
        // while the phone is away (the relay route); forgotten when there is no hub at all.
        switch choice {
        // By its plain address: the extension works out for itself, as the app does, which door to use there (`HubTLS`).
        case .lan: NotificationDoor.save(plainLANEndpoint().map { NotificationDoor(url: $0.url.absoluteString, token: $0.token) }, doorStore)
        case nil: NotificationDoor.save(nil, doorStore)
        case .relay: break
        }
        switch choice {
        case .lan: return lan
        case .relay: return relayClient()
        case nil: return nil
        }
    }

    static func connectionKey(_ s: HubSettings) -> String { "\(s.baseURL?.absoluteString ?? "")|\(s.token)" }

    private func lanClient() -> HubAPI? {
        guard let e = lanEndpoint() else { return nil }
        return HTTPHubClient(baseURL: e.url, token: e.token, session: urlSession, tls: tls)
    }

    /// The home-network door in use: the address saved in Settings if the app can actually load it, else the one the
    /// phone found on the Wi-Fi. Both this and `usingSavedLANAddress` now read ONE definition below. They used to
    /// each spell the condition out, and the two copies are exactly how a refused address stayed in use while the
    /// search that would have replaced it was skipped.
    private func lanEndpoint() -> (url: URL, token: String)? {
        plainLANEndpoint().map { (tls.secured($0.url), $0.token) }
    }

    /// The same door by its plain address, which is how it is known in Settings and on the Wi-Fi. Only for asking who is there.
    private func plainLANEndpoint() -> (url: URL, token: String)? {
        // A saved address that has stopped answering yields to a Mac the phone has since found; it is tried again
        // once the found address stops answering (`savedLANFailing`). While the found address works, only that
        // one is probed, so the saved one is not re-checked until then or until Settings change.
        if savedLANFailing, let found = foundLAN { return found }
        return loadableSavedLAN ?? foundLAN
    }

    /// The saved address is one iOS WILL load, but its last health probe got no answer. Without this, a saved
    /// `.local` name that stopped resolving (the Mac was renamed) left the phone on the relay at home for ever and
    /// never searched again, because the search only ran when no usable address was saved. Set and cleared ONLY by
    /// `reselectRoute`, which runs once per watch cycle, so the search it permits is rate-limited by
    /// `discoveryInterval` and never happens per request.
    private var savedLANFailing = false

    /// The address saved in Settings, but only when ATS will let the app load it. A saved address the platform refuses
    /// (`CleartextReach`) is NOT a connection the app has; treating it as one is what cost the user his cameras.
    private var loadableSavedLAN: (url: URL, token: String)? {
        guard let url = settings.baseURL, !settings.token.isEmpty, CleartextReach.permitsLoad(url) else { return nil }
        return (url, settings.token)
    }

    /// Sends queued crash reports in a task of their own. The outbox can hold dozens, each waiting up to 20 s on the
    /// home network and 30 s on the relay, so doing this inline would freeze route selection, push registration and
    /// every later pass for minutes exactly when the phone is struggling to find a route. One flush at a time.
    private func flushCrashReportsInBackground() {
        guard !flushingCrashes, crashPending() > 0 else { return }
        flushingCrashes = true
        Task { [weak self] in
            await self?.crashFlush()
            self?.flushingCrashes = false
        }
    }

    /// Where a crash report can go right now. Read by `CrashReporter` at each flush.
    func crashRoute() -> CrashRoute {
        var r = CrashRoute()
        r.lan = lanEndpoint()
        if let t = relayTransport {
            r.relay = { body in (try? await t.request(method: "POST", path: "/v1/crashes", bodyJSON: body, timeout: 30))?.status }
        }
        return r
    }

    /// The home-network address the app is using right now, saved or found. Screens describe the route from THIS, not
    /// from `settings.baseURL`, which is empty on a phone that found its Mac by itself and would read "Not connected".
    var lanURLInUse: URL? { lanEndpoint()?.url }

    /// How the app is connected, for every screen that says so. ONE place: the saved address if there is one, else the
    /// address the app found. Two screens each re-typing this expression is how a phone on the home Wi-Fi came to say
    /// "Not connected".
    var currentRouteKind: HubRoute {
        HubRoute.describe(url: settings.baseURL ?? lanURLInUse, demo: usingDemoHub, relay: route == .relay)
    }

    private var discovering = false

    /// A saved home-network address the app can actually use. An address saved in Settings that ATS will always
    /// refuse does NOT count: the phone must look for its Mac on the Wi-Fi exactly as though nothing were saved,
    /// which is the fix for the dead cameras. See `CleartextReach` for permanent versus transient.
    private var usingSavedLANAddress: Bool { loadableSavedLAN != nil }

    /// Settings holds an address, and the platform will never load it. Surfaced so the customer is told the one thing
    /// they can act on, instead of "Check your Mac is on" about a Mac that is fine.
    /// Derived from `loadableSavedLAN` rather than re-testing the address, so there is no second copy of the rule to
    /// drift: an address and token are present, yet nothing loadable came back, and the refusal is the only way that
    /// happens.
    var savedAddressRefused: Bool {
        settings.baseURL != nil && !settings.token.isEmpty && loadableSavedLAN == nil
    }

    private func relayClient() -> HubAPI? {
        guard let rec = pairedRecord, let url = URL(string: rec.hub.relayURL) else { return nil }
        let t = RelayTransport(identity: rec.identity, hub: rec.hub, link: makeRelayLink(url))
        relayTransport = t
        Task { await t.start() }
        return RelayHubClient(transport: t)
    }

    /// Reads the saved pairing. READ-ONLY on the Keychain: an identity is created only when pairing, never by launching.
    private func loadPairedRecord() {
        do {
            guard let data = try identityStore.load() else { pairedRecord = nil; return }
            let identity = try RelayIdentity.decode(data)
            relayProblem = nil
            pairedRecord = pairedStore.load(for: identity).map { (identity, $0) }
        } catch let e as RelayIdentityError {
            relayProblem = e.message
            pairedRecord = nil
        } catch {
            pairedRecord = nil
        }
    }

    /// The home network answers `/v1/health` within a few seconds, or it does not.
    static let defaultLANProbe: (HubAPI) async -> Bool? = { hub in
        await probe { (try? await hub.health()) != nil }
    }

    /// `check` answering within `seconds` is true; not answering is false; being cancelled while waiting is nil.
    static func probe(seconds: Double = 3, _ check: @escaping @Sendable () async -> Bool) async -> Bool? {
        let answered = await withTaskGroup(of: Bool.self) { group in
            group.addTask { await check() }
            group.addTask { try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000)); return false }
            let first = await group.next() ?? false
            group.cancelAll()
            return first
        }
        // A probe cancelled mid-flight reports failure from inside; that is not the Mac failing to answer.
        return Task.isCancelled ? nil : answered
    }

    /// Pairs through the relay by itself (asking the connected Mac for what it needs), then keeps choosing the better
    /// route: home network when it answers, relay when it does not.
    func startRouteWatch() {
        CrashReporter.shared.routeProvider = { [weak self] in await MainActor.run { self?.crashRoute() ?? CrashRoute() } }
        routeTask?.cancel()
        routeTask = Task { [weak self] in
            var first = true      // launch and every restart of the watch search at once
            while !Task.isCancelled {
                await self?.findMacToEnrolWith(force: first)
                await self?.secureHomeConnection(force: first)
                await self?.enrollThroughRelayIfNeeded()
                await self?.reselectRoute(force: first)
                first = false
                await self?.registerPushIfNeeded()
                // A report queued while no route existed (launch, a Mac asleep) goes as soon as one does.
                self?.flushCrashReportsInBackground()
                try? await Task.sleep(nanoseconds: self?.routeCheckNanos ?? Self.routeCheckSeconds * 1_000_000_000)
            }
        }
    }

    /// Moves the home connection to the Mac's encrypted door, by itself. Until a Mac has one (it updates in its own time) it
    /// is asked every ten minutes. Once the door is in use a paired phone's own probe watches it (`reselectRoute`); a phone
    /// with no relay has no other probe, so it asks here every pass.
    func secureHomeConnection(force: Bool = false) async {
        guard !usingDemoHub, route == .lan, let plain = plainLANEndpoint(), plain.url.scheme == "http" else { return }
        let using = tls.door(for: plain.url) != nil
        if !meetingAnew {
            // Plain for now, because the Mac signed that its door is missing: asked again every pass, so it ends when that does.
            if using, pairedRecord != nil, !tls.isPlainForNow(plain.url) { return }
            if !using, !force, let last = lastDoorCheck, Date().timeIntervalSince(last) < 600 { return }
        }
        lastDoorCheck = Date()
        let anew = meetingAnew && plain.url == loadableSavedLAN?.url
        meetingAnew = false
        let reach = await tls.check(plain.url, expecting: anew ? nil : pairedRecord?.hub.hubRouting, meetingAnew: anew,
                                    session: urlSession)
        guard !Task.isCancelled, !usingDemoHub, route == .lan else { return }
        if anew, reach == .plain {
            tls.signedInAgain(at: plain.url)
            lastDoorCheck = nil         // one missed answer must not leave a new address plain for ten minutes
        }
        doorProblemPasses = reach == .lostDoor && pairedRecord == nil ? doorProblemPasses + 1 : 0
        doorProblem = switch doorProblemPasses { case 0: nil; case 1, 2: Self.doorProblemText; default: Self.doorProblemPersistsText }
        if lanEndpoint()?.url != clientURL { await useHub(makeRealHub()) }
    }

    /// The same Mac by a different road or door: the screens keep what they have and carry on.
    private func useHub(_ new: HubAPI?) async {
        hub = new
        pushStateReset()
        store.configure(hub: hub, sameHub: true)
        queue.configure(hub: hub)
        lists.configure(hub: hub)
        await store.refresh()
        store.startStreaming()
    }

    /// Needs the home-network connection that already exists (so no sign-in and no typing), and a Mac that has the relay
    /// switched on (otherwise it answers 404 and we simply try again later). Retries are spaced out because every
    /// attempt makes the Mac mint a one-time secret.
    func enrollThroughRelayIfNeeded() async {
        // `lanEndpoint()` rather than `settings` directly, so this asks the door actually in use. Reading Settings
        // here would send the request to an address ATS refuses and get nothing, forever, every 120 s.
        guard pairedRecord == nil, !usingDemoHub, route == .lan, let door = lanEndpoint() else { return }
        if let last = lastEnrollAttempt, Date().timeIntervalSince(last) < 120 { return }
        lastEnrollAttempt = Date()
        guard let payload = await RelayEnrollment.fetchPayload(baseURL: door.url, token: door.token,
                                                              session: urlSession) else { return }
        do {
            try await completePairing(payload)
            replaceRefusedSavedAddressWithTheFoundOne()
        } catch let e as RelayIdentityError {
            relayProblem = e.message
        } catch {
            // The relay or the Mac was briefly unreachable; the next pass tries again.
        }
    }

    /// THE LOOP THIS CLOSES.
    ///
    /// A phone whose Settings address ATS refuses (a Tailscale `100.x` or `.ts.net` one) and that has no relay pairing
    /// was in a closed loop: `reselectRoute` and `findHomeNetwork` both return at once without a pairing (the pinned
    /// key they verify against comes FROM the pairing), and enrolment needed a working home-network door, which only
    /// the search could supply. Nothing ever searched, so nothing ever paired, so away from the house there was no
    /// route at all. (`0555397` fixed the search for an already-paired phone; the unpaired phone never reached it.)
    ///
    /// This is the way in. It asks the Wi-Fi for Macs, and uses the token the phone ALREADY holds, so nothing is
    /// typed. THREAT MODEL, stated so it is not reviewed against one it never claimed: this stops the token going to
    /// the wrong machine by accident. With no pairing there is no key pinned yet, so the best check available is
    /// that the machine proves it holds the key it ANNOUNCES (no credential is sent for that), and then that it
    /// accepts the token. A look-alike that announced a key it does hold would see a token it will refuse. The
    /// pairing it hands back pins the real key from then on, and every later pass verifies against THAT.
    func findMacToEnrolWith(force: Bool = false) async {
        guard !usingDemoHub, pairedRecord == nil, savedAddressRefused, foundLAN == nil, !discovering else { return }
        discovering = true
        defer { discovering = false }
        if !force, let last = lastDiscovery, Date().timeIntervalSince(last) < discoveryInterval { return }
        lastDiscovery = Date()
        let search = await hubFinder.search(timeout: 3)
        localNetworkDenied = search.blocked
        let token = settings.token
        guard !Task.isCancelled, !usingDemoHub, pairedRecord == nil, foundLAN == nil, !token.isEmpty else { return }
        for found in search.hubs {
            // Without an announced key there is nothing to hold the machine to, so it is not offered a token.
            // WHAT THIS CHECK IS, AND IS NOT. With no pairing there is no key pinned yet, so the strongest check
            // available is: the machine proves it holds the key it ANNOUNCES (`verifyLANIdentity`, no credential sent),
            // and then ACCEPTS the saved token. That stops the token reaching the wrong machine BY ACCIDENT (another
            // PrinterPilot Mac on the same Wi-Fi: it would refuse the token, and a Mac that cannot prove its key never
            // sees it). It is NOT a defence against a look-alike that holds its own key and wants the token, and it
            // does not claim to be: that is not the threat model here. The pairing this leads to pins the real key,
            // and every later pass verifies against THAT.
            guard let announced = found.hubId else { continue }
            for url in found.addresses.compactMap({ HubSettings.baseURL(from: $0) }) where CleartextReach.permitsLoad(url) {
                guard await verifyLANIdentity(url, announced) else { continue }
                guard await lanProbe(HTTPHubClient(baseURL: tls.secured(url), token: token, session: urlSession)) == true else { continue }
                guard !Task.isCancelled, !usingDemoHub, pairedRecord == nil, foundLAN == nil else { return }
                foundLAN = (url, token)
                hub = makeRealHub(lanReachable: true)
                pushStateReset()
                store.configure(hub: hub)
                queue.configure(hub: hub)
                lists.configure(hub: hub)
                await store.refresh()
                store.startStreaming()
                return
            }
        }
    }

    /// Once enrolment has worked there is a relay pairing to fall back on, so the unusable address in Settings can be
    /// replaced by the one that works, instead of staying there to be shown as a problem. ONLY a `.local` name: that
    /// is stable, whereas a numeric address is the router's to reassign, and saving one would turn a self-healing
    /// search into a stale setting. The token is unchanged, and `connectedKey` is brought up to date so that
    /// `settingsChanged` does not read this as the customer moving to a different Mac and DROP the new pairing.
    private func replaceRefusedSavedAddressWithTheFoundOne() {
        guard savedAddressRefused, let found = foundLAN, let host = found.url.host?.lowercased(),
              host.hasSuffix(".local"), CleartextReach.permitsLoad(found.url) else { return }
        let address = found.url.port.map { "\(host):\($0)" } ?? host
        guard (try? settings.connect(address: address, token: settings.token,
                                     hubName: settings.hubName.isEmpty ? nil : settings.hubName)) != nil else { return }
        connectedKey = Self.connectionKey(settings)
        foundLAN = nil
    }

    /// Pairs through the relay from a payload, however it arrived (the Mac at home, a 12-character code, a link tap).
    /// Nothing is saved on any failure.
    private func completePairing(_ payload: RelayPairingPayload) async throws {
        let identity = try RelayIdentityProvider.loadOrCreate(identityStore)
        let paired = try await RelayPairing.pair(payload: payload, identity: identity,
                                                 link: makeRelayLink(payload.relayURL), store: pairedStore)
        pairedRecord = (identity, paired)
        relayProblem = nil
    }

    /// Pairs with the 12 characters another phone is showing. Returns the problem in plain English, or nil on success.
    // `pairWithCode` IS DELETED, and that is the point rather than a tidy-up. It looked a code up and
    // paired in one call, which is the behaviour the fingerprint step exists to interrupt. Once the
    // screen moved to the two-step path nothing in the app called it any more, so what was left was an
    // unchecked door sitting next to the checked one, public on `AppModel` and named exactly what the
    // next person would reach for. A bypass nobody uses is still a bypass; the only way to be sure the
    // check cannot be skipped is for there to be no method that skips it.
    //
    // Use `lookUpPairCode` then `pairAfterCheckingFingerprint`.

    /// A looked-up code, held BEFORE the one-time secret is sent, so the customer can check the Mac's
    /// key fingerprint first.
    ///
    /// WHY THERE IS A STEP HERE AT ALL. On this route the hub's public keys come FROM THE RELAY, and
    /// `PairCode.payload(fromDeeplink:)` can only check they are 32 bytes of base64. A relay that
    /// answered with its own keypair would receive the secret sealed to ITSELF, pair itself with the
    /// Mac, and read everything after. Pairing used to happen the instant the lookup succeeded, so
    /// there was no moment at which anyone could have noticed. Confirming AFTER pairing would be too
    /// late: by then the secret has already been sent to whoever supplied the key.
    struct PairCandidate: Equatable {
        var payload: RelayPairingPayload
        /// Never optional: a candidate whose keys would not parse is refused in `lookUpPairCode` rather
        /// than carried to the screen, because there is nothing safe to pair with and a blank code to
        /// compare would read as a match.
        var keyFingerprint: String
    }

    /// Step one: look the code up and work out the fingerprint. Sends NOTHING to the Mac, which is the
    /// property that makes rejecting at step two free.
    func lookUpPairCode(_ raw: String) async -> Result<PairCandidate, PairingCodeError> {
        switch await PairCode.lookup(code: raw, session: urlSession) {
        case .failed(let message):
            return .failure(.init(message: message))
        case .found(let payload):
            guard let fingerprint = HubKeyFingerprint.of(payload: payload) else {
                return .failure(.init(message: "That code led to a Mac this app can't identify. Ask for a new one."))
            }
            return .success(.init(payload: payload, keyFingerprint: fingerprint))
        }
    }

    /// Step two, once the customer has compared the two screens. Named to say what has already
    /// happened, and deliberately NOT an overload of the private `completePairing(_:)` below it.
    func pairAfterCheckingFingerprint(_ candidate: PairCandidate) async -> String? {
        await pair(with: candidate.payload)
    }

    private func pair(with payload: RelayPairingPayload) async -> String? {
        do { try await completePairing(payload) }
        catch let e as RelayPairingError { return e.message }
        catch let e as RelayIdentityError { relayProblem = e.message; return e.message }
        catch { return "Couldn't finish connecting. Try again." }
        await startUsingNewPairing()
        return nil
    }

    /// A phone that had no Mac (or the demo one) now has a real route: build it and start watching.
    private func startUsingNewPairing() async {
        mock = nil
        usingDemoHub = false
        connectedKey = Self.connectionKey(settings)
        hub = makeRealHub()
        pushStateReset()
        store.configure(hub: hub)
        queue.configure(hub: hub)
        lists.configure(hub: hub)
        startRouteWatch()
        await store.refresh()
        store.startStreaming()
        await prefs.connectSync()
    }

    // MARK: Pairing by account (a phone that has lost its relay pairing, away from home)

    /// Remembers who this phone signed in as, so the next recovery needs ONE Apple prompt instead of two. The `sub` is
    /// the directory key, so it lives in the Keychain beside the relay identity rather than in UserDefaults.
    func rememberAccount(identityToken: String) {
        guard let sub = AccountBinding.subject(ofIdentityToken: identityToken) else { return }
        try? accountMemory.write(sub, account: Self.accountSubKey)
    }
    static let accountSubKey = "apple-sub"

    /// Gets the phone back onto its Mac through the relay using only the Apple account, with no Wi-Fi and no code.
    /// Returns the problem in plain English, or nil on success (or when the customer cancelled the Apple sheet).
    ///
    ///   1. who: the remembered account, else one Apple prompt whose token is used ONLY to learn the account;
    ///   2. where: the relay's directory, keyed by that account (public keys only);
    ///   3. prove: a SECOND Apple prompt whose nonce binds (this phone's routing key, box key, the hub's routing key)
    ///      and which is sealed to the hub. The hub accepts it only from the account that already owns it.
    ///
    /// It cannot claim a Mac. A Mac nobody has set up refuses, and the answer tells the customer to set it up once on
    /// the home Wi-Fi.
    func pairByAccount() async -> AccountPairResult {
        guard !isPairingByAccount else { return .cancelled }
        isPairingByAccount = true
        defer { isPairingByAccount = false }
        do {
            var sub = accountMemory.read(Self.accountSubKey)
            if sub == nil {
                let first = try await accountSigner.identityToken(nonce: nil)       // learn who; never sent anywhere
                sub = AccountBinding.subject(ofIdentityToken: first)
                if let sub { try? accountMemory.write(sub, account: Self.accountSubKey) }
            }
            guard let sub else { return .problem("Sign in did not work. Try again.") }
            let entries: [HubDirectoryEntry]
            switch await AccountDirectory.lookup(provider: "apple", sub: sub, session: urlSession) {
            case .failed(let m): return .problem(m)
            case .none:
                return .problem("Your Mac isn't visible from outside yet. Open PrinterPilot once on the same Wi-Fi as your Mac, and it will be found from anywhere after that.")
            case .found(let e): entries = e
            }
            let identity = try RelayIdentityProvider.loadOrCreate(identityStore)
            var lastProblem = "Couldn't finish connecting. Try again."
            for entry in entries {
                guard let nonce = AccountBinding.nonce(phoneRouting: identity.routingPublicKeyB64,
                                                       phoneBox: identity.boxPublicKeyB64, hubRouting: entry.hubRouting)
                else { continue }
                let token = try await accountSigner.identityToken(nonce: nonce)
                // If iOS ever stopped carrying the nonce through, the hub would refuse with a reason that sounds like the
                // customer's fault. Say what actually happened.
                guard AccountBinding.claims(ofIdentityToken: token)?["nonce"] as? String == nonce else {
                    return .problem("Apple's sign-in didn't carry what PrinterPilot needs. Update PrinterPilot and try again.")
                }
                do {
                    let paired = try await RelayPairing.pairByAccount(entry: entry, provider: "apple", identityToken: token,
                                                                      identity: identity, link: makeRelayLink(entry.relayURL),
                                                                      store: pairedStore)
                    pairedRecord = (identity, paired)
                    relayProblem = nil
                    await startUsingNewPairing()
                    return .paired
                } catch let e as RelayPairingError { lastProblem = e.message }
            }
            return .problem(lastProblem)
        } catch AccountSignInError.cancelled {
            return .cancelled
        } catch let e as AccountSignInError {
            return .problem(e.message ?? "Sign in did not work. Try again.")
        } catch let e as RelayIdentityError {
            relayProblem = e.message
            return .problem(e.message)
        } catch {
            return .problem("Couldn't finish connecting. Try again.")
        }
    }

    /// `printerpilot://pair?...`: the same deeplink a code resolves to, tapped directly. True when it was a pairing
    /// link (whether or not it was usable), so other links still reach the import path.
    func handlePairLink(_ url: URL) -> Bool {
        guard url.scheme == "printerpilot", url.host == "pair" else { return false }
        guard let payload = PairCode.payload(fromDeeplink: url.absoluteString) else {
            relayProblem = "That pairing link isn't one this version of PrinterPilot can use."
            return true
        }
        Task { [weak self] in if let problem = await self?.pair(with: payload) { self?.relayProblem = problem } }
        return true
    }

    /// `keyFingerprint` is the Mac's own ten characters for its public keys (`HubKeyFingerprint`), so
    /// this phone can show it beside the code. The phone TYPING the code derives the same value from the
    /// keys it was handed, and the customer compares the two screens.
    ///
    /// WHY THIS ONE IS OPTIONAL WHEN THE TYPING PHONE'S IS NOT, which is the asymmetry that matters:
    ///
    /// * The TYPING phone computes its own fingerprint from the keys in the payload. There is no field
    ///   for anyone to leave out: strip the keys and `PairCode.payload(fromDeeplink:)` refuses the
    ///   payload entirely; substitute them and the fingerprint simply differs, which is the whole
    ///   mechanism. `lookUpPairCode` returns a failure rather than a candidate if the keys will not
    ///   parse, so there is no path on which that phone pairs without having shown a fingerprint.
    ///
    /// * THIS phone receives the value from its OWN hub, over one of exactly two roads: the sealed relay tunnel,
    ///   where the body is inside the AEAD and the relay cannot alter or remove a field, or direct LAN http with
    ///   its bearer token. So a relay cannot switch this off either. The one real cause of absence is a hub
    ///   older than this change, which is a state a real Mac passes through because the hub updates
    ///   independently of the phone.
    ///
    /// Absence therefore means "this Mac is too old to produce one", and `ShowPairCodeCard` says that
    /// in those words. It must never render as blank space next to the code, because the other phone is
    /// meanwhile asking the customer to compare something, and nothing-to-compare is exactly how a
    /// customer learns to tap past the check.
    struct PairingCodeInfo: Equatable { var code: String; var expires: Date; var keyFingerprint: String? }
    struct PairingCodeError: Error, Equatable { var message: String }

    /// Asks the Mac, over whichever road is in use, for a code a second phone can type.
    func requestPairingCode() async -> Result<PairingCodeInfo, PairingCodeError> {
        var status = 0
        var data = Data()
        switch route {
        case .relay:
            guard let t = relayTransport, let r = try? await t.request(method: "POST", path: "/v1/relay/pairing-code") else {
                return .failure(.init(message: "Your Mac didn't answer. Check it is on, awake and online."))
            }
            (status, data) = (r.status, r.body)
        case .lan:
            guard let door = lanEndpoint() else { return .failure(.init(message: "This phone isn't connected to a Mac yet.")) }
            let base = door.url
            var req = URLRequest(url: base.appendingPathComponent("v1/relay/pairing-code"), timeoutInterval: 20)
            req.httpMethod = "POST"
            req.setValue("Bearer \(door.token)", forHTTPHeaderField: "Authorization")
            guard let (d, resp) = try? await urlSession.data(for: req), let http = resp as? HTTPURLResponse else {
                return .failure(.init(message: "Your Mac didn't answer. Check you are on the same Wi-Fi."))
            }
            (status, data) = (http.statusCode, d)
        case nil:
            return .failure(.init(message: "This phone isn't connected to a Mac yet."))
        }
        let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
        guard status == 200, let code = obj?["code"] as? String, let at = obj?["expires_at_unix"] as? Double else {
            return .failure(.init(message: (obj?["reason"] as? String) ?? "Your Mac couldn't make a code. Try again in a moment."))
        }
        return .success(.init(code: code, expires: Date(timeIntervalSince1970: at),
                              keyFingerprint: obj?["key_fingerprint"] as? String))
    }

    /// Tells the hub this phone's push token, over whichever road is in use. Registration used to go ONLY to the home
    /// address, once, when the token arrived: a token that arrived (or rotated) while the phone was away was lost
    /// without a word, and a phone with no home address never registered at all.
    func registerPushIfNeeded() async {
        guard !usingDemoHub, let token = pushDefaults.string(forKey: PushRegistrar.tokenKey), !token.isEmpty,
              token != pushConfirmedToken, token != pushRefusedToken else { return }
        let epoch = pushEpoch
        let status: Int?
        switch route {
        case .relay:
            guard let t = relayTransport, let body = PushRegistrar.body(token: token) else { return }
            status = (try? await t.request(method: "POST", path: "/register-device", bodyJSON: body))?.status
        case .lan:
            if let door = lanEndpoint() {
                status = await PushRegistrar.register(base: door.url, bearer: door.token, defaults: pushDefaults, session: urlSession)
            } else { status = nil }
        case nil:
            return
        }
        // The answer is about THIS token over THIS route. If either changed while we waited (a rotation, a route switch,
        // a new Mac) it says nothing about the current state, and believing it would leave the hub holding the old token
        // while the phone thinks it registered: silent missing notifications, the failure this exists to prevent.
        // BOTH halves are now pinned, each by the case the OTHER half does not cover:
        //  * ROUTE (`epoch`): `testALateHomeNetworkAnswerAfterTheRouteSwitchedIsNotBelieved`.
        //  * TOKEN (the defaults comparison): `testARefusalAboutATokenThePhoneNoLongerHasIsNotShownToTheCustomer`.
        //    A rotation through `pushTokenChanged()` bumps the epoch too, so that path alone does NOT pin this
        //    half — the reachable case is `AppDelegate` writing the new token into defaults BEFORE calling
        //    `pushTokenChanged()`, and not calling it at all until the first `.onAppear` has set `onPushToken`.
        // `testARotationDuringAnInFlightRegistrationIsNotLost` covers the ordinary rotation, via the epoch bump.
        // This comment used to claim the route half could not be tested because "a switch stops the old transport".
        // That is only true of the RELAY leg, which `makeRealHub` stops. The HOME-NETWORK leg above is a plain
        // URLSession call that a route switch does not cancel, so it can and does answer late, and that is the
        // direction that bites: a stale 200 from the home network would set `pushConfirmedToken`, and every later
        // pass would return at the guard above having never told the relay-side hub this phone's token.
        guard epoch == pushEpoch, pushDefaults.string(forKey: PushRegistrar.tokenKey) == token else { return }
        switch status {
        case 200?:
            pushConfirmedToken = token
            pushProblem = nil
        case let s? where (400..<500).contains(s) && s != 408 && s != 429:
            pushRefusedToken = token
            // SAYS WHAT HAPPENED, AND PROMISES NOTHING. This used to end "so print alerts may not arrive", which
            // implied they would arrive if this had worked. They would not: registering this token is the only half
            // that exists, and nothing on the Mac sends a notification yet (`state.py`: "Sending pushes is out of
            // scope", and `state.devices()` has no production caller). Describing a future state in the present
            // tense, to the customer, is the worst place to do it, so the clause is gone rather than reworded.
            pushProblem = "Your Mac refused this phone's notification setup (\(s)). Updating PrinterPilot on the Mac may fix it."
        default:
            break           // no answer, or a server error: the next pass tries again
        }
    }

    /// Forgets what was confirmed or refused: a different route or Mac may answer differently.
    private func pushStateReset() {
        pushConfirmedToken = nil
        pushRefusedToken = nil
        pushProblem = nil
        pushEpoch += 1
    }

    /// A new push token arrived from iOS.
    func pushTokenChanged() {
        pushRefusedToken = nil
        pushProblem = nil
        pushEpoch += 1
        Task { await registerPushIfNeeded() }
    }

    /// Only meaningful when both routes exist. Probes the home network and switches if the better route changed.
    ///
    /// `force`: launch and coming back to the foreground, where the phone may have just walked in or out of the house.
    func reselectRoute(force: Bool = false) async {
        guard !usingDemoHub, pairedRecord != nil else { return }
        if !usingSavedLANAddress || savedLANFailing { await findHomeNetwork(force: force) }
        guard var lan = lanClient() else { return }
        // Talking to the FOUND address, not the saved one: either nothing usable is saved, or the saved one has gone quiet.
        let viaFound = foundLAN != nil && (!usingSavedLANAddress || savedLANFailing)
        if viaFound, let rec = pairedRecord {
            // The address was proved once, a while ago. A router may since have handed it to a different machine, and
            // the probe below carries the token, so prove it again first. Nothing sensitive goes out until it answers.
            let still = await verifyLANIdentity(foundLAN!.url, rec.hub.hubRouting)
            if !still { await leaveFoundNetwork(); return }
            guard let found = foundLAN else { return }
            noteSentPlain(to: found.url, rec.hub.hubRouting)
            lan = lanClient() ?? lan                       // proving it may have changed which door it is reached by
        }
        guard let ok = await lanProbe(lan), !Task.isCancelled else { return }
        if !ok, viaFound { foundLAN = nil }
        // Only a probe of the SAVED address says anything about it.
        if !viaFound, usingSavedLANAddress { savedLANFailing = !ok }
        // CHECKED AGAIN AFTER THE PROBE, which takes up to three seconds. `useDemoHub()` can land inside that
        // window; it sets `route` to nil and does not cancel this loop, so without this line the switch below would
        // overwrite the demo hub with a real one while `usingDemoHub` was still true — the screen showing demo
        // printers while the app talks to the customer's actual machine.
        guard !usingDemoHub, let rec = pairedRecord else { return }
        let want = HubRouting.choose(lanConfigured: true, relayPaired: true, lanReachable: ok)
        if want != route || (want == .lan && lanEndpoint()?.url != clientURL) { await useHub(makeRealHub(lanReachable: ok)) }
        // AFTER the switch, so leaving the house is never slower for it: the saved address went quiet, and that may only be
        // the Mac's encrypted door having moved. If the Mac says where it is now, the next pass goes back to it.
        if !viaFound, usingSavedLANAddress, let saved = loadableSavedLAN, tls.door(for: saved.url) != nil {
            if ok { doorProblem = nil } else { _ = await verifyLANIdentity(saved.url, rec.hub.hubRouting) }
        }
    }

    /// Looks for the paired Mac on the local network. Adopts an address ONLY if the machine there proves it holds the
    /// private half of the routing key pinned at pairing, so another Mac advertising the same service is never used
    /// and never sent a token. Quiet when it finds nothing: the relay is still serving.
    private func findHomeNetwork(force: Bool) async {
        guard foundLAN == nil, !discovering, let rec = pairedRecord else { return }
        // One search at a time: launch and "came to the foreground" arrive together, and a second run would ask the Mac
        // for a second credential, which REPLACES the first and leaves this one holding a token the Mac has dropped.
        discovering = true
        defer { discovering = false }
        if !force, let last = lastDiscovery, Date().timeIntervalSince(last) < discoveryInterval { return }
        lastDiscovery = Date()
        let search = await hubFinder.search(timeout: 3)
        // RECORDED BEFORE THE GUARD BELOW, because the case worth reporting is the one where the search found
        // nothing. Reading it only on the success path is how this answer went missing in the first place.
        localNetworkDenied = search.blocked
        guard !Task.isCancelled, !usingDemoHub, foundLAN == nil, pairedRecord?.hub.hubRouting == rec.hub.hubRouting,
              let url = await LANHome.find(in: search, pinnedRouting: rec.hub.hubRouting, verify: verifyLANIdentity)
        else { return }
        guard foundLAN == nil else { return }
        var token = lanCredentials.token(for: rec.hub.hubRouting)
        // A token used before the encrypted door existed may have been read on the Wi-Fi: it is replaced, sealed, through
        // the relay. If the relay is not there right now the old one still works and this is tried again next time.
        let encrypted = tls.secured(url) != url
        if token == nil || (encrypted && !lanCredentials.neverSentPlain(rec.hub.hubRouting)),
           let t = relayTransport, let fresh = await fetchLANCredential(t) {
            lanCredentials.save(fresh, for: rec.hub.hubRouting, encrypted: encrypted)
            token = fresh
        }
        guard let token, pairedRecord?.hub.hubRouting == rec.hub.hubRouting else { return }
        noteSentPlain(to: url, rec.hub.hubRouting)
        let candidate = (url: url, token: token)
        // A token the Mac no longer accepts (it was reset) is dropped, so the next pass asks for a new one over the relay.
        if await lanProbe(HTTPHubClient(baseURL: tls.secured(url), token: token, session: urlSession)) == false {
            lanCredentials.forget(rec.hub.hubRouting)
            return
        }
        foundLAN = candidate
    }

    /// A token about to be used on a door that is plain for now no longer counts as never seen on the Wi-Fi.
    private func noteSentPlain(to url: URL, _ routing: String) {
        guard tls.secured(url) == url, lanCredentials.neverSentPlain(routing), let t = lanCredentials.token(for: routing) else { return }
        lanCredentials.save(t, for: routing)
    }

    /// The found address stopped proving itself: back to the relay at once, and look again later from scratch.
    private func leaveFoundNetwork() async {
        foundLAN = nil
        guard route == .lan else { return }
        await useHub(makeRealHub(lanReachable: false))
    }

    /// The phone came back to the foreground: it may have just walked in or out of the house.
    func appBecameActive() {
        guard !usingDemoHub else { return }
        guard pairedRecord != nil else {
            // No pairing yet: this is the moment the phone may have just walked in, and the only chance to get one.
            Task { [weak self] in
                await self?.findMacToEnrolWith(force: true)
                await self?.enrollThroughRelayIfNeeded()
            }
            return
        }
        Task { await reselectRoute(force: true) }
    }

    #if DEBUG
    /// `--uitesting --seed-account-hub`: start the app as a phone that signed in with an account to "My Mac",
    /// with no sign-in. IN MEMORY ONLY (a throwaway defaults suite and a memory secret store), so nothing is written
    /// to the simulator's Keychain or UserDefaults and no other test can inherit the connection. The address is a
    /// closed port, so nothing real is contacted.
    static func seededAccountSettings(arguments: [String],
                                      environment: [String: String] = ProcessInfo.processInfo.environment) -> HubSettings? {
        // `--uitesting --seed-live-hub`: a UI test pointed at a REAL hub, by address and token taken from the launch
        // environment (never the arguments, which are logged). In memory only, as below. DEBUG builds only.
        if arguments.contains("--uitesting"), arguments.contains("--seed-live-hub"),
           let address = environment["PP_SEED_HUB_ADDRESS"], let token = environment["PP_SEED_HUB_TOKEN"], !token.isEmpty {
            let s = HubSettings(defaults: UserDefaults(suiteName: "pp-seeded-\(UUID().uuidString)")!, secrets: MemorySecretStore())
            try? s.connect(address: address, token: token, hubName: "Live hub (test)")
            return s
        }
        guard arguments.contains("--uitesting"), arguments.contains("--seed-account-hub") else { return nil }
        let s = HubSettings(defaults: UserDefaults(suiteName: "pp-seeded-\(UUID().uuidString)")!, secrets: MemorySecretStore())
        try? s.connect(address: "127.0.0.1:1", token: "pp_seeded", hubName: "My Mac")
        return s
    }
    #endif

    /// Called after Settings saves a new address or token.
    func settingsChanged() {
        mock = nil
        usingDemoHub = false
        // A saved pairing belongs to the Mac it was made with. Changing or forgetting the hub drops it; the new hub
        // pairs itself again, and a forgotten one must stay forgotten rather than quietly staying reachable.
        // ONLY when the address or token actually changed: an idle tap on Save while away from home must not strand
        // a phone that cannot re-pair until it is back on the home network.
        let key = Self.connectionKey(settings)
        let changed = key != connectedKey
        connectedKey = key
        if changed {
            foundLAN = nil
            savedLANFailing = false
            meetingAnew = true
            lastDoorCheck = nil
            doorProblem = nil
            doorProblemPasses = 0
            if let rec = pairedRecord { lanCredentials.forget(rec.hub.hubRouting) }
            pairedStore.clear()
            pairedRecord = nil
            lastEnrollAttempt = nil
        }
        hub = makeRealHub(lanReachable: (!changed && route == .relay) ? false : nil)
        store.configure(hub: hub)
        queue.configure(hub: hub)
        lists.configure(hub: hub)
        pushStateReset()
        Task { await store.refresh(); store.startStreaming(); await prefs.connectSync() }
        startRouteWatch()
    }

    func useDemoHub() {
        let m = MockHub()
        mock = m
        hub = m
        usingDemoHub = true
        route = nil
        if let old = relayTransport { relayTransport = nil; Task { await old.stop() } }
        store.configure(hub: m)
        queue.configure(hub: m)
        lists.configure(hub: m)
        Task { await store.refresh(); store.startStreaming() }
    }
}

/// What a tap on one of our notifications asks for. One place reads the payload so the delegate and a test cannot disagree on
/// the keys. The hub spreads a push's `data` at the TOP level of the payload, beside `aps` and `event` (`push.py`).
enum NotificationTap {
    /// Pushes that open a conversation: devd's (`dev_job`), a safety-check card held open for the customer's OK (`chat_card`, sent by
    /// the hub as an Owlka card reaches the user's phone; the card's Approve / Not now are in the chat), and a reply that finished while
    /// the conversation was not on screen (`chat_reply`, the shared engine's reply-ready push, `hub/claude_tab/reply_alert.py`).
    static let chatEvents: Set<String> = ["dev_job", "chat_card", "chat_reply"]

    /// The conversation a chat push is about (`event` in `chatEvents`, `thread_id`), or nil.
    static func chatThread(in info: [AnyHashable: Any]) -> String? {
        guard let event = info["event"] as? String, chatEvents.contains(event),
              let id = info["thread_id"] as? String, !id.trimmingCharacters(in: .whitespaces).isEmpty else { return nil }
        return id
    }

    /// A tap that came before the app's model existed. COLD LAUNCH FROM A NOTIFICATION (a reply-ready push "opens on the last tab which
    /// was open before the app was shut"): iOS delivers the tap to the delegate as the app launches, possibly before `AppDelegate.app`
    /// is set (that waits for the first screen). Such a tap was dropped, and the tab iOS restored (`pp.selectedTab`) stayed. It is kept
    /// here and handled by `appReady`. Only the latest tap is kept.
    @MainActor static var pending: [AnyHashable: Any]?

    /// The model exists: a tap that was waiting for it goes where it says.
    @MainActor static func appReady(_ app: AppModel) {
        guard let info = pending else { return }
        pending = nil
        handle(info, app: app)
    }

    /// Acts on a tap: an alert is marked announced, a printer is shown, and a devd push opens its conversation in Chat.
    @MainActor static func handle(_ info: [AnyHashable: Any], app: AppModel?) {
        guard let app else { pending = info; return }
        // `alert_id` is what a hub-sent push would carry. Recording it means that when push
        // sending does land, the local sweep will not announce the same alert a second time.
        if let id = (info["alert_id"] ?? info["alertId"]) as? String {
            app.alertsRead.markAnnounced([id])
        }
        let printer = printerId(in: info)
        let thread = chatThread(in: info)
        // A TAP WITH A SHEET OPEN USED TO LOOK DEAD (review B8): the tab and the page changed UNDER the sheet. Anything
        // presented is closed first, so the tap lands where it says.
        if printer != nil || thread != nil { dismissPresented() }
        if let printer { app.showPrinter(printer) }
        if let thread { app.showChat(thread) }
        // A "check needed" push (an empty plate, plastic piling up) opens its one-screen alert over the printer.
        if let req = checkAlert(in: info) { app.openAlert = req }
    }

    /// The alert a "check needed" push is about (`aps.category` PP_PLATE_EMPTY), or nil.
    static func checkAlert(in info: [AnyHashable: Any]) -> AlertOpenRequest? {
        let category = (info["aps"] as? [AnyHashable: Any])?["category"] as? String
        guard category == "PP_PLATE_EMPTY" else { return nil }
        return AlertOpenRequest.parse(alertId: (info["alert_id"] ?? info["alertId"]) as? String, printerId: printerId(in: info))
    }

    /// The printer a push is about. `printerId` is the app's own key; `printer_id` is the hub's spelling, accepted so a
    /// print-finished push opens that printer whichever the hub sends (review C1).
    static func printerId(in info: [AnyHashable: Any]) -> String? {
        let raw = (info["printerId"] ?? info["printer_id"]) as? String
        guard let id = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !id.isEmpty else { return nil }
        return id
    }

    /// Closes every sheet and full-screen cover in the app's windows. A seam so a test can watch it.
    @MainActor static var dismissPresented: @MainActor () -> Void = {
        for scene in UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }) {
            for window in scene.windows where window.rootViewController?.presentedViewController != nil {
                window.rootViewController?.dismiss(animated: true)
            }
        }
    }
}
