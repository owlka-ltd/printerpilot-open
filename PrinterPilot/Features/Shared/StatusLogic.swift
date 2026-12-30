import SwiftUI

/// Pure helpers behind the status screens (colouring, ETA, route naming). Kept free of UI
/// so the rules from the old app can be tested exactly.
enum TempHealth {
    enum Level { case neutral, good, warm, hot }

    /// Green within 2 degrees of target, red more than 5 over, otherwise orange; no target is neutral.
    static func level(temp: Double, target: Double?) -> Level {
        guard let target, target > 0 else { return .neutral }
        if abs(temp - target) <= 2 { return .good }
        if temp > target + 5 { return .hot }
        return .warm
    }

    static func color(temp: Double, target: Double?) -> Color {
        switch level(temp: temp, target: target) {
        case .neutral: return Theme.text
        case .good: return Theme.success
        case .warm: return Theme.external
        case .hot: return Theme.danger
        }
    }

    /// System sensors: MCU orange above 70, host above 75, U1 chamber above 55.
    static func mcuIsHot(_ t: Double) -> Bool { t > 70 }
    static func hostIsHot(_ t: Double) -> Bool { t > 75 }
    static func chamberIsHot(_ t: Double) -> Bool { t > 55 }
}

enum EtaInfo {
    enum Confidence: String { case high, medium, low, unknown }

    /// Hub gives either a label ("high") or a number 0-1.
    static func confidence(_ raw: String?) -> Confidence {
        guard let raw, !raw.isEmpty else { return .unknown }
        if let n = Double(raw) { return n >= 0.75 ? .high : (n >= 0.4 ? .medium : .low) }
        return Confidence(rawValue: raw.lowercased()) ?? .unknown
    }

    static func color(_ c: Confidence) -> Color {
        switch c {
        case .high: return Theme.success
        case .medium: return Theme.warning
        case .low: return Theme.external
        case .unknown: return Theme.muted
        }
    }

    /// The short phrase for a list row: how far to trust the finish time. Nil when the hub gave no
    /// confidence, so nothing is claimed that is not known. Never the raw token.
    static func confidenceWord(_ c: Confidence) -> String? {
        switch c {
        case .high: return "Reliable"
        case .medium: return "Fairly sure"
        case .low: return "Rough guess"
        case .unknown: return nil
        }
    }

    /// The full sentence for the printer's own page.
    static func confidenceSentence(_ c: Confidence) -> String? {
        switch c {
        case .high: return "You can rely on this finish time."
        case .medium: return "This finish time is probably close."
        case .low: return "This finish time is only a rough guess."
        case .unknown: return nil
        }
    }

    /// THE SENTENCE UNDER THE FINISH TIME, and the hub owns it when it sends one.
    ///
    /// `job.etaBasis` is `eta_blend`'s own account of the number — the weights it used, which instrument
    /// corroborated it, and any caveat ("running at 300% speed, which your history does not record").
    /// Nothing here can reconstruct that from a single token, so nothing here tries: the component that
    /// computed the weights is the one that describes them.
    ///
    /// `methodSentence` stays as the fallback for a hub too old to send a basis, for a driver that does not
    /// build one (Bambu), and for the speed-daemon overlay, which replaces the estimate and therefore drops
    /// the basis that described it.
    ///
    /// AND FOR THE APP'S OWN PACE FALLBACK. `resolve` computes a finish time itself when the hub sends none
    /// (`paceRemaining`), and the hub's sentence describes a number the hub did not supply, so it must not be
    /// printed under one the app worked out. The hub sends `eta_basis` only alongside an ETA today, so this
    /// guard is not reachable from any live hub — it is here because the guarantee belongs next to the words
    /// it governs, not in a driver two repositories away, and because the overlay has already shown what a
    /// sentence outliving its number looks like.
    static func basisSentence(job: Printer.Job, method: String) -> String {
        let fromTheHub = job.etaAt != nil || job.remainingS != nil
        if fromTheHub, let basis = job.etaBasis?.trimmingCharacters(in: .whitespacesAndNewlines), !basis.isEmpty {
            return basis
        }
        return methodSentence(method)
    }

    /// Why the estimate is what it is, in plain words, from the method token ALONE. An unrecognised method
    /// says so generically rather than leaking the hub's token.
    ///
    /// EVERY TOKEN ANY DRIVER EMITS IS NAMED HERE. Previously, this knew `daemon`, `gcode` and `pace` while
    /// Moonraker — the SV08 Max, the Snapmaker U1 and the K1 Max, i.e. every Klipper printer — was emitting
    /// `prior`, `slicer`, `prior+slicer`, `blend` and `pace`. Four of the five fell through to "Estimated by
    /// the app.", so the time was right and the explanation was a shrug.
    ///
    /// Each sentence names its INSTRUMENT and claims no more than that instrument earned. A lone basis is
    /// capped at 0.60 confidence in `eta_blend` precisely so that "Reliable" means two instruments agreeing,
    /// so none of these may read as corroborated: `prior+slicer` says the number rests on both WITHOUT
    /// saying they agree, because `eta_blend` uses both whenever both exist and adds its own "do not agree"
    /// caveat when they disagree. That caveat is in `etaBasis` and cannot be in a token.
    static func methodSentence(_ method: String) -> String {
        switch method {
        case "daemon": return "Worked out by PrinterPilot from the print's progress so far."
        case "gcode": return "Calculated from the print file."
        case "pace": return "Worked out from how fast the print has gone so far."
        case "prior": return "Worked out from your own past runs of this file."
        case "slicer": return "Calculated from the slicer's estimate for this file."
        case "prior+slicer": return "Worked out from your own past runs of this file and the slicer's estimate."
        case "blend": return "Worked out from the earlier estimate for this file and how fast the print has gone so far."
        default: return "Estimated by the app."
        }
    }

    /// Below this much progress the app will not extrapolate a finish time of its own. MIRRORS
    /// `PACE_ONLY_FLOOR` in `hub/printerpilot_hub/eta_blend.py`, and for the same measured reason: the first layers
    /// of a big print are a large share of the clock and a small share of the work, and M73 reports whole percents
    /// besides, so `elapsed / progress` at 1 % is wrong by +/-50 % before it is wrong by anything else.
    ///
    /// THIS FALLBACK WAS THE SECOND HALF OF THE LOCK SCREEN'S FIVE-DAY ESTIMATE. The hub had correctly said nothing
    /// ("estimating") for the SV08 at 1.01 % of a 28 h 35 m file, 1.3 h in; this function then divided 1.3 h by
    /// 0.0101 and put "all done by Sun 03:35" on a Monday, because the hub's silence is exactly when it runs. A hub
    /// that declines to answer is telling the app it cannot tell, and the app's job is to say so too.
    static let paceFloor = 0.05

    /// Pace ETA: used when the hub gives no ETA. Needs at least `paceFloor` progress and more than 30 s elapsed.
    /// remaining = elapsed / progress - elapsed
    static func paceRemaining(elapsedS: Double?, progress: Double) -> TimeInterval? {
        guard let elapsedS, progress >= paceFloor, elapsedS > 30 else { return nil }
        return max(0, elapsedS / progress - elapsedS)
    }

    struct Resolved: Equatable {
        var finish: Date
        var remaining: TimeInterval
        /// Whatever the driver said — `prior` / `slicer` / `prior+slicer` / `blend` / `pace` (Moonraker),
        /// `gcode` (Bambu), `daemon` (the speed-daemon overlay) — or "unknown" when the ETA names no
        /// method (never guessed). Turned into words by `methodSentence`, which knows all seven.
        var method: String
    }

    /// The ETA to show: the hub's if it has one, else the client pace fallback, else nothing.
    static func resolve(job: Printer.Job, now: Date = Date()) -> Resolved? {
        if let eta = job.etaAt {
            return Resolved(finish: eta, remaining: eta.timeIntervalSince(now), method: job.etaMethod ?? "unknown")
        }
        if let r = job.remainingS {
            return Resolved(finish: now.addingTimeInterval(r), remaining: r, method: job.etaMethod ?? "unknown")
        }
        let elapsed = job.elapsedS ?? job.startedAt.map { now.timeIntervalSince($0) }
        if let r = paceRemaining(elapsedS: elapsed, progress: job.progress) {
            return Resolved(finish: now.addingTimeInterval(r), remaining: r, method: "pace")
        }
        return nil
    }

    /// THE ONE FINISH TIME, FOR EVERY SURFACE: the printer's page, the printer list, and the
    /// lock-screen Live Activity. Built on `resolve` above, so there is a single instant and a
    /// single source (the hub's `eta_at`, else its `remaining_s`, else the client pace fallback).
    ///
    /// A competitor ships a Live Activity whose percentage disagrees with its own dashboard
    /// because the two poll separately, and says so in its release notes. The way not to ship
    /// that is to have one function, which this is.
    ///
    /// TWO REFUSALS, and they are why this exists rather than callers using `resolve` directly:
    ///
    /// 1. **A finish time that has already passed, on a print that is not nearly done** becomes
    ///    `.estimating` and CARRIES NO NUMBER. This is the bug the user caught: the U1 reported a finish
    ///    eleven minutes in the past while the print was 0.5 % done. The hub-side fix is on an unmerged
    ///    branch (`eta/blend-the-sources`), so the refusal lives here too.
    /// 2. **A finish time that has passed on a print that IS nearly done** becomes `.finishing` —
    ///    true, and without a number that contradicts itself.
    ///
    /// A poor `eta_confidence` is NOT a refusal. It is `.rough`, which is the same instant marked
    /// as a guess, matching the "Rough guess" chip the app already shows.
    static func printEta(job: Printer.Job, now: Date = Date()) -> PrintEta {
        // THE HUB SAYS THE FINISH TIME CANNOT BE TRUSTED YET (`finish_confidence: "unknown"`: the file's header contradicts the
        // file, e.g. a 1 h test cut carrying a 23 h header). Draw "Working it out", never a confident wrong clock time.
        if job.finishConfidence == "unknown" { return .unknown }
        guard let resolved = resolve(job: job, now: now) else { return .unknown }
        if resolved.remaining <= 0 {
            return PrintEta(quality: job.progress >= nearlyDone ? .finishing : .estimating, at: nil)
        }
        let confident = confidence(job.etaConfidence?.value) == .high
        return PrintEta(quality: confident ? .exact : .rough, at: resolved.finish)
    }

    /// Progress at or above which a finish time that has already passed means "finishing" rather
    /// than "we have lost the thread".
    static let nearlyDone = 0.97

    /// What the ETA slot on the printer's page and in the printer list should SAY. The words are made here from
    /// the resolved instant, in the phone's own zone and calendar day (`FinishWords`). The hub's pre-formatted
    /// `eta_str` is not used: it is worded in the hub's zone, as of when the status was made.
    ///
    /// `labelled` is false when the words are not a time ("Finishing"), because "ETA Finishing"
    /// reads like a fault in the app.
    static func etaSlot(job: Printer.Job, now: Date = Date(),
                        calendar: Calendar = .current) -> (words: String, labelled: Bool)? {
        let eta = printEta(job: job, now: now)
        switch eta.quality {
        case .estimating: return ("Working it out", false)
        case .finishing: return ("Finishing", false)
        case .exact, .rough:
            guard let at = eta.at else { return nil }
            return (FinishWords.text(at, now: now, calendar: calendar) ?? Format.weekdayTime(at, calendar: calendar), true)
        }
    }

    /// Drift of the ETA over a print: positive = finishing later than first predicted.
    static func drift(_ history: [EtaHistoryEntry]) -> (seconds: Double, label: String)? {
        guard history.count >= 2, let first = history.first, let last = history.last else { return nil }
        let d = last.finishTs - first.finishTs
        let m = Int(abs(d) / 60)
        let dir = d > 0 ? "late" : "early"
        let label = m < 2 ? "stable" : (m < 60 ? "\(m)m \(dir)" : "\(m / 60)h\(m % 60)m \(dir)")
        return (d, label)
    }
}

/// WHAT A PRINTER IS DOING, IN ONE SHORT LINE, FOR A ROW WHERE THE CUSTOMER CHOOSES A PRINTER.
///
/// From his Bambu Handy recording: Handy shows "Printer is busy" under the printer on its prepare screen, before anything is
/// committed. Ours showed a name and a model, so a printer could be picked, set up and queued for without ever saying it was
/// mid-print. The hub already streams this state into `HubStore`; this only words it.
///
/// INFORMS, NEVER DISCOURAGES. Queueing for a busy printer is what a queue is for, so a busy printer gets no warning
/// colour and no icon; `busy` only lets the row print the line in the main text colour instead of the muted one.
///
/// SAYS NOTHING WHEN IT CANNOT KNOW: no printer, an `unknown` state, or a store that has not heard from the hub for
/// `staleAfter` seconds (the 30 s poll refreshes `lastRefreshed`, so two minutes of silence means the poll is failing
/// and the state on screen is old). A stale "Idle" on a printer that is mid-print is worse than no line.
enum PrinterNow {
    struct Line: Equatable {
        var text: String
        var busy: Bool
    }

    static let staleAfter: TimeInterval = 120

    static func line(for printer: Printer?, lastRefreshed: Date?, now: Date = Date()) -> Line? {
        guard let printer, let lastRefreshed, now.timeIntervalSince(lastRefreshed) <= staleAfter else { return nil }
        if !printer.online || printer.state == .offline { return Line(text: "Offline", busy: false) }
        switch printer.state {
        case .idle, .complete, .cancelled: return Line(text: "Ready", busy: false)     // one word for every idle printer
        case .printing:
            guard let job = printer.job else { return Line(text: "Printing", busy: true) }
            let eta = EtaInfo.printEta(job: job, now: now)
            switch eta.quality {
            case .exact, .rough:
                if let at = eta.at { return Line(text: "Printing, about \(left(at.timeIntervalSince(now))) left", busy: true) }
                return Line(text: "Printing", busy: true)
            case .finishing: return Line(text: "Printing, nearly done", busy: true)
            case .estimating: return Line(text: "Printing", busy: true)
            }
        case .paused: return Line(text: "Paused", busy: true)
        case .error: return Line(text: "Has an error", busy: false)
        case .offline, .unknown: return nil
        }
    }

    /// "45 min", "1.5 h", "2 h": rounded, because the line says "about".
    static func left(_ seconds: TimeInterval) -> String {
        let m = Int((max(0, seconds) / 60).rounded())
        if m < 60 { return "\(max(m, 1)) min" }
        let h = (Double(m) / 60 * 2).rounded() / 2
        return h == h.rounded() ? "\(Int(h)) h" : String(format: "%.1f h", h)
    }
}

/// Which way the app is reaching the hub, named in plain words.
enum HubRoute {
    case demo
    case home       // private LAN address or .local
    // NO `tailscale` CASE, deliberately. `SPEC-TRANSPORT.md` §3.5 says the same in terms: no customer-facing string may name
    // Tailscale. A hand-typed 100.64/10 or *.ts.net address is just an address the customer typed, so it reads as `remote`
    // like any other non-private one. Nothing in the relay path ever produced this case anyway — `relay` is returned before
    // the host is even looked at.
    case remote
    case relay      // through PrinterPilot's relay: the app's own route, whatever the saved address says
    case none

    /// `relay`: the app is on the relay route. Without it a relay-only phone (no saved address) read "Not connected".
    static func describe(url: URL?, demo: Bool, relay: Bool = false) -> HubRoute {
        if demo { return .demo }
        if relay { return .relay }
        guard let host = url?.host?.lowercased() else { return .none }
        if host.hasSuffix(".local") || host == "localhost" { return .home }
        let p = host.split(separator: ".").compactMap { Int($0) }
        if p.count == 4 {
            if p[0] == 10 || (p[0] == 192 && p[1] == 168) || (p[0] == 172 && (16...31).contains(p[1])) { return .home }
        }
        return .remote
    }

    var title: String {
        switch self {
        case .demo: return "Demo hub (built in)"
        case .home: return "Home network"
        case .remote: return "Internet"
        case .relay: return "PrinterPilot relay (from anywhere)"
        case .none: return "Not connected"
        }
    }
    var short: String {
        switch self {
        case .demo: return "Demo"
        case .home: return "Home Wi-Fi"
        case .remote: return "Remote"
        case .relay: return "Relay"
        case .none: return "Offline"
        }
    }
    var icon: IconName {
        switch self {
        case .demo: return .spark
        case .home: return .wifi
        case .remote, .relay: return .globe
        case .none: return .plug
        }
    }
}

/// Removes keys the old direct-to-printer app wrote, once. The old app stored the Bambu access
/// code in plain UserDefaults; this deletes it.
enum LegacyMigration {
    static let versionKey = "ppLegacyMigrationVersion"
    static let current = 1

    static let staleKeys: [String] = [
        "sv08Host", "sv08Port", "sv08CameraPort", "u1Host", "u1Port", "u1CameraPort",
        "macMiniHost", "macMiniPort", "macMiniAuthToken", "ipMigrationVersion",
        "a1Host", "a1Serial", "a1AccessCode", "serverHost",
    ]

    @discardableResult
    static func run(defaults: UserDefaults = .standard) -> [String] {
        guard defaults.integer(forKey: versionKey) < current else { return [] }
        let removed = staleKeys.filter { defaults.object(forKey: $0) != nil }
        for k in staleKeys { defaults.removeObject(forKey: k) }
        defaults.set(current, forKey: versionKey)
        return removed
    }
}

/// The speed and flow sliders: whether a value is the printer's live reading or only a starting point.
enum TuningLogic {
    /// Slider position to start from: the live reading (clamped into range) or, with none, `fallback`.
    static func start(live: Double?, range: ClosedRange<Double>, fallback: Double = 100) -> Double {
        guard let live else { return fallback }
        return min(max(live, range.lowerBound), range.upperBound)
    }

    /// Apply does something only if the slider has moved off the printer's live value.
    /// With no live reading we cannot tell, so it stays available.
    static func canApply(value: Double, live: Double?) -> Bool {
        guard let live else { return true }
        return Int(value.rounded()) != Int(live.rounded())
    }

    static func applyTitle(value: Double, live: Double?) -> String {
        canApply(value: value, live: live) ? "Apply \(Int(value.rounded()))%" : "Already \(Int(value.rounded()))%"
    }

    static func liveLine(_ live: Double?, noReading: String) -> String {
        live.map { "Printer is at \(Int($0.rounded()))% right now" } ?? noReading
    }
}
