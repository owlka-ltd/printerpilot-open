import Foundation

/// Notification preferences that actually do something.
///
/// Push is generated on the HUB (it works with the app closed), so a switch here does nothing
/// unless the hub knows about it. Every change is pushed to `PUT /v1/notification-prefs`, and
/// again whenever the hub connection is (re)made.
///
/// THE CAMERA CHECK IS THE EXCEPTION: the hub owns it. The phone reads it with `GET /v1/notification-prefs`
/// and changes ONE printer with `PUT /v1/notification-prefs/ai-check/{id}`; the whole-copy PUT carries no
/// intervals at all, so it can no longer override a value the desktop set. Only a hub that predates the GET
/// (it answers 404) is still sent the phone's local value with the whole copy. The app also applies the same switches to a
/// push that arrives while it is open (`shouldPresent`), for every printer, not just two.
@MainActor
final class NotificationPrefs: ObservableObject {
    enum Event: String, CaseIterable {
        case printStarted = "print_started"
        case printComplete = "print_complete"
        case printPaused = "print_paused"
        case printError = "print_error"
        case printCancelled = "print_cancelled"
        case customWatches = "custom_watches"
        case aiFailure = "ai_failure"
        case etaMethodChange = "eta_method_change"
        case connection = "connection"
        case firstLayerDone = "first_layer_done"
        case amsHumidity = "ams_humidity"

        var title: String {
            switch self {
            case .printStarted: return "Print started"
            case .printComplete: return "Print complete"
            case .printPaused: return "Paused or resumed"
            case .printError: return "Error"
            case .printCancelled: return "Cancelled"
            case .customWatches: return "Custom watches"
            case .aiFailure: return "Camera check: plate looks empty"
            case .etaMethodChange: return "ETA method changes"
            case .connection: return "Printer connection lost or back"
            case .firstLayerDone: return "First layer finished (with a photo)"
            case .amsHumidity: return "AMS getting damp"
            }
        }
        var detail: String {
            switch self {
            case .printStarted: return "When a print begins."
            case .printComplete: return "When a print finishes."
            case .printPaused: return "When a print pauses or resumes."
            case .printError: return "When a printer reports an error."
            case .printCancelled: return "When a print is cancelled."
            case .customWatches: return "Alerts you set up for a value or a layer."
            case .aiFailure: return "When the camera sees the plate suddenly look empty during a print."
            case .etaMethodChange: return "When the finish-time estimate gets better or worse."
            case .connection: return "When the hub loses a printer, or finds it again."
            case .firstLayerDone: return "When the first layer is down, so you can have a look before you leave it."
            case .amsHumidity: return "When an AMS holds filament that has gone damp, and when it finishes drying."
            }
        }
        var defaultOn: Bool { self != .printStarted }
    }

    static let defaultFrequency = 300

    @Published private(set) var events: [String: Bool]
    @Published private(set) var aiFrequency: [String: Int]
    /// What the hub last said (printer id -> camera check On). Empty until the first answer.
    @Published private(set) var aiCheckOn: [String: Bool] = [:]
    /// The hub's sentence when the last toggle was refused; cleared by the next attempt.
    @Published private(set) var aiCheckError: String?
    /// True once the hub has answered `GET /v1/notification-prefs`.
    private(set) var hubAnswered = false
    /// True once the hub answered that GET with a 404: an older hub, which still takes the local value.
    private(set) var legacyHub = false

    /// Wired by the app to the hub. Nil in a bare `NotificationPrefs` (tests, previews): nothing is fetched.
    var fetchFromHub: (() async throws -> HubNotificationPrefs)?
    var sendAICheck: ((String, Bool) async throws -> HubNotificationPrefs)?

    /// Called after every change. The app wires this to the hub.
    var onChange: ((NotificationPrefsPayload) -> Void)?
    /// Sends the whole copy to the hub. Set by the app; its failure is shown (`syncProblem`) rather than dropped (review B10:
    /// a switch the hub never heard about looked exactly like one it had).
    var sendToHub: ((NotificationPrefsPayload) async throws -> Void)?
    /// Why the last send did not reach the hub, in words. nil once a send works.
    @Published private(set) var syncProblem: String?

    /// One send, reporting its outcome. A cancelled send (the app replaced it) is not a failure.
    func deliver(_ payload: NotificationPrefsPayload) async {
        guard let send = sendToHub else { return }
        do {
            try await send(payload)
            syncProblem = nil
        } catch {
            if HubError.isCancellation(error) { return }
            syncProblem = "Your Mac did not get that change, so its notifications may not match these switches. "
                + "\((error as? HubError)?.message ?? error.localizedDescription)"
        }
    }

    private let defaults: UserDefaults
    private static let eventsKey = "notificationEvents"
    private static let frequencyKey = "aiCheckFrequency"

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        var e: [String: Bool] = [:]
        let stored = defaults.dictionary(forKey: Self.eventsKey) as? [String: Bool] ?? [:]
        for ev in Event.allCases { e[ev.rawValue] = stored[ev.rawValue] ?? ev.defaultOn }
        events = e
        aiFrequency = defaults.dictionary(forKey: Self.frequencyKey) as? [String: Int] ?? [:]
    }

    func isOn(_ e: Event) -> Bool { events[e.rawValue] ?? e.defaultOn }

    func set(_ e: Event, _ on: Bool) {
        events[e.rawValue] = on
        defaults.set(events, forKey: Self.eventsKey)
        changed()
    }

    func frequency(for printerId: String) -> Int { aiFrequency[printerId] ?? Self.defaultFrequency }

    func setFrequency(_ seconds: Int, for printerId: String) {
        aiFrequency[printerId] = seconds
        defaults.set(aiFrequency, forKey: Self.frequencyKey)
        changed()
    }

    /// Is the camera check On for this printer? The hub's answer when it has given one (an unlisted printer is On);
    /// before that, or on an older hub, the phone's stored value: 0 is Off and any minutes value is On, so a
    /// customer who chose "15 min" still reads as On.
    func isAICheckOn(_ printerId: String) -> Bool {
        if !legacyHub, let hubSays = aiCheckOn[printerId] { return hubSays }
        if !legacyHub && hubAnswered { return true }
        return frequency(for: printerId) != 0
    }

    /// Read the hub's copy (on connect, and when the screen opens). A 404 means an older hub: remember it, so the
    /// whole copy carries the local value again. Any other failure changes nothing.
    func refreshFromHub() async {
        guard let fetch = fetchFromHub else { return }
        do {
            let got = try await fetch()
            legacyHub = false
            hubAnswered = true
            aiCheckOn = got.aiCheckOn
        } catch HubError.notFound {
            legacyHub = true
        } catch {}
    }

    /// The toggle. Optimistic: the switch moves at once, and goes back with the hub's own sentence if the hub says no.
    func setAICheck(_ on: Bool, for printerId: String) async {
        aiCheckError = nil
        if legacyHub {
            // Older hub: today's behaviour. Keep a minutes value the customer already chose; Off is 0.
            let current = frequency(for: printerId)
            setFrequency(on ? (current == 0 ? Self.defaultFrequency : current) : 0, for: printerId)
            return
        }
        guard let send = sendAICheck else { return }
        let before = aiCheckOn[printerId]
        aiCheckOn[printerId] = on
        do {
            let got = try await send(printerId, on)
            hubAnswered = true
            aiCheckOn = got.aiCheckOn
            // Keep the local copy in step so a later fall back to an older hub starts from what he chose.
            aiFrequency[printerId] = on ? (frequency(for: printerId) == 0 ? Self.defaultFrequency : frequency(for: printerId)) : 0
            defaults.set(aiFrequency, forKey: Self.frequencyKey)
        } catch {
            if HubError.isCancellation(error) { aiCheckError = nil }
            else { aiCheckError = (error as? HubError)?.message ?? error.localizedDescription }
            if let before { aiCheckOn[printerId] = before } else { aiCheckOn.removeValue(forKey: printerId) }
        }
    }

    /// The whole copy. It carries `events` always, and the camera-check intervals ONLY for a hub too old to own them.
    func payload(printerIds: [String] = []) -> NotificationPrefsPayload {
        guard legacyHub else { return NotificationPrefsPayload(events: events, aiCheckIntervalS: nil) }
        var freq: [String: Int] = [:]
        for id in printerIds { freq[id] = frequency(for: id) }
        for (id, s) in aiFrequency { freq[id] = s }
        return NotificationPrefsPayload(events: events, aiCheckIntervalS: freq)
    }

    var printerIdsProvider: () -> [String] = { [] }

    private func changed() {
        let p = payload(printerIds: printerIdsProvider())
        onChange?(p)
        if sendToHub != nil { Task { await self.deliver(p) } }
    }

    /// Back to how a fresh install starts (used when the customer deletes their account).
    func resetToDefaults() {
        defaults.removeObject(forKey: Self.eventsKey)
        defaults.removeObject(forKey: Self.frequencyKey)
        events = Dictionary(uniqueKeysWithValues: Event.allCases.map { ($0.rawValue, $0.defaultOn) })
        aiFrequency = [:]
        aiCheckOn = [:]
        aiCheckError = nil
        syncProblem = nil
        hubAnswered = false
        legacyHub = false
    }

    /// Push everything to the hub now (call on connect).
    func syncNow() { changed() }

    /// On connect: learn what the hub has FIRST (so an older hub is recognised before the whole copy goes out), then
    /// push the event switches.
    func connectSync() async {
        await refreshFromHub()
        syncNow()
    }

    // MARK: Foreground filtering

    /// Which preference governs a push `event` name, or nil if we do not know it.
    static func preference(forEvent event: String) -> Event? {
        switch event {
        case "print_started": return .printStarted
        case "print_complete", "print_completed", "print_finished": return .printComplete
        case "print_paused", "print_resumed": return .printPaused
        case "print_error", "print_failed": return .printError
        case "print_cancelled", "print_canceled": return .printCancelled
        case "watch_triggered": return .customWatches
        case "ai_failure", "ai_failure_detected", "failure_detected": return .aiFailure
        case "eta_method_degraded", "eta_method_recovered", "eta_method_change": return .etaMethodChange
        case "connection_lost", "connection_restored": return .connection
        case "first_layer_done": return .firstLayerDone
        case "ams_humidity", "ams_damp", "ams_dry_done": return .amsHumidity
        // The run-out warning rides the paused-or-resumed switch: it is the pause coming (spec (d)).
        case "reel_runs_out": return .printPaused
        default: return nil
        }
    }

    /// Show a push that arrived while the app is open? Unknown events are shown rather than lost.
    func shouldPresent(userInfo: [AnyHashable: Any]) -> Bool {
        guard let name = userInfo["event"] as? String, let pref = Self.preference(forEvent: name) else { return true }
        return isOn(pref)
    }
}
