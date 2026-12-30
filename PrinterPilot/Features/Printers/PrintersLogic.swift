import Foundation

/// One thing that needs the customer, as an action rather than a notice.
struct NeedsYouItem: Identifiable, Equatable {
    enum Kind: Int, Equatable { case error, paused, wentOffline, alert }
    enum Action: Equatable {
        case resume, openCamera, clearAlerts, retry, dismiss
        /// The printer stopped ITSELF mid-print and its heaters are off: restart it (through the approval card) and let the
        /// hub bring the bed back to the print's temperature once Klipper is ready.
        case restartAndReheat
        /// Opens a short explanation that a resume is done with Claude in chat. It automates nothing.
        case planResume
        /// KLIPPER IS SHUT DOWN WITH NO PRINT TO SAVE (a fault while idle, after a finished print, after an emergency stop).
        /// The same FIRMWARE_RESTART through the same approval card as `restartAndReheat`; there is no bed to bring back, so
        /// it does not promise one. Before this the row said "it needs a restart" and offered nothing (review C4, C37).
        case restart
        /// "Stopped with an error." with nothing to clear: hides the row on this phone until the printer leaves the error
        /// state (`HubStore.dealtWith`). It sends nothing to the hub or the printer (review C5).
        case dealtWith
    }

    let printerId: String
    let printerName: String
    let kind: Kind
    /// What happened, in plain words.
    let message: String
    /// Where it stopped ("Layer 71 / 210 . 34%"), when there is a job.
    let progressNote: String?
    /// One or two buttons that do the thing.
    let actions: [Action]
    var id: String { "\(printerId)|\(kind.rawValue)" }
}

/// How the Printers screen sorts the fleet. Pure, so the rules are tested without a screen.
///
/// * Needs you: error and paused printers, any other printer carrying a warning or error alert,
///   and printers that dropped offline since the app saw them online.
/// * On track: online and printing, nothing wrong.
/// * Ready: everything online that is not working (idle, done, cancelled), then offline printers.
///
/// A printer in error or paused appears ONLY in Needs you; a printer that is printing with a
/// warning appears in both (it is still on track, and the warning wants an answer).
enum PrinterGroups {
    /// - Parameter dealtWith: printers whose error row the customer marked as dealt with (`HubStore.dealtWith`). Their
    ///   `.error` row is left out; every other row is unaffected.
    static func needsYou(printers: [Printer], droppedOffline: Set<String> = [], dealtWith: Set<String> = []) -> [NeedsYouItem] {
        var items: [NeedsYouItem] = []
        for p in printers {
            if p.isOffline {
                if droppedOffline.contains(p.id) {
                    items.append(NeedsYouItem(printerId: p.id, printerName: p.name, kind: .wentOffline,
                                              message: "Lost contact. It was online a moment ago.",
                                              progressNote: nil, actions: [.retry, .dismiss]))
                }
                continue
            }
            // NEEDS YOU IS FOR ACTIVE PROBLEMS. Whether an alert is active is the hub's `live` flag
            // (`PrinterAlert.isLive`); it used to be a side effect of the hub serving a resolved alert at level
            // `info`, which this strip happens to skip. The level test stays, but for what it was always for: a live
            // `info` message (a Klipper M117, say) is a notice for the bell, not a problem that needs him.
            let active = alertsAboutTheCurrentPrint(p).filter(\.isLive)
            let serious = active.filter { $0.level != .info }.sorted { $0.at > $1.at }
            let latest = serious.first?.text
            let hasCamera = !p.cameras.isEmpty
            // Clear on a Needs-you card dismisses live problems only (see `AlertClearScope.live`), so it is
            // offered only when there is one. A printer carrying nothing but resolved notes has nothing to clear here.
            let hasAlerts = p.alerts.contains(where: \.isLive)
            switch p.state {
            case .error:
                if dealtWith.contains(p.id) { continue }
                var actions: [NeedsYouItem.Action] = []
                // A PRINTER THAT STOPPED ITSELF MID-PRINT (hub `shutdown_incident`, RCA). The hub stamps that alert with `kind:
                // printer_shutdown` and writes the whole message; this shows it instead of the raw Klipper text and puts the
                // restart FIRST, because the bed is cooling and about fifteen minutes is all there is. Only a printer that takes a
                // typed G-code line can be restarted from here, so a Bambu's fault gets the message and no restart button.
                let shutdown = serious.first(where: { $0.kind == PrinterAlert.printerShutdownKind })
                if shutdown != nil, p.can("gcode_console") {
                    actions.append(.restartAndReheat)
                    actions.append(.planResume)
                } else if p.can("gcode_console"), active.contains(where: { isKlipperShutdown($0) }) {
                    // ANY OTHER SHUTDOWN (review C4): Klipper itself reports shutdown or error (`klippy-shutdown` /
                    // `klippy-error`, minted by the hub's Moonraker driver) and no print was cut short. The message says it
                    // needs a restart, so the row carries one.
                    actions.append(.restart)
                }
                if hasCamera { actions.append(.openCamera) }
                if hasAlerts { actions.append(.clearAlerts) }
                // A ROW THAT CAN ALWAYS BE CLOSED (review C5). With nothing live to clear, "Stopped with an error." had no way
                // off the screen at all; this hides it here until the printer leaves the error state.
                if !hasAlerts { actions.append(.dealtWith) }
                items.append(NeedsYouItem(printerId: p.id, printerName: p.name, kind: .error,
                                          message: shutdown?.text ?? latest ?? "Stopped with an error.",
                                          progressNote: progressNote(p), actions: actions))
            case .paused:
                var actions: [NeedsYouItem.Action] = []
                if p.can("resume") { actions.append(.resume) }
                if hasCamera { actions.append(.openCamera) }
                items.append(NeedsYouItem(printerId: p.id, printerName: p.name, kind: .paused,
                                          message: latest ?? "Paused, waiting for you.",
                                          progressNote: progressNote(p), actions: actions))
            default:
                guard let text = latest else { continue }
                var actions: [NeedsYouItem.Action] = []
                if hasCamera { actions.append(.openCamera) }
                actions.append(.clearAlerts)
                items.append(NeedsYouItem(printerId: p.id, printerName: p.name, kind: .alert,
                                          message: text, progressNote: progressNote(p), actions: actions))
            }
        }
        return items.enumerated()
            .sorted { ($0.element.kind.rawValue, $0.offset) < ($1.element.kind.rawValue, $1.offset) }
            .map(\.element)
    }

    /// THE ALERTS THAT ARE ABOUT THE PRINT THIS PRINTER IS DOING NOW.
    ///
    /// WHAT THIS FIXES. The user's Printers screen read in Needs you, and listed the same printer under On
    /// track as with a finish time nineteen hours away. Both halves came from here: the message is the newest
    /// serious alert and the progress note is the LIVE job, so an alert from one print was stapled to another
    /// print's progress.
    ///
    /// Which of the two was true: the printing. `0300400C` is Bambu's code for *"The task was
    /// canceled"*, it was raised at 19:13:55Z, and the print it belongs to ended at 19:13:58Z. The
    /// job on the screen beside it started at 19:32:34Z — a different print, nineteen minutes later.
    /// The hub keeps a driver alert in `hub_state.json` until the customer clears it
    /// (`HubState.alerts`), with the timestamp it was FIRST seen, so a cancelled task goes on
    /// introducing itself as this printer's current condition for as long as the file survives.
    ///
    /// NOTHING IS HIDDEN. This filters what may claim the printer "needs you" RIGHT NOW. The alert
    /// is still in `Printer.alerts`, so the bell still counts it and the notification centre still
    /// lists it — with its own timestamp, where it reads as the history it is. Clearing it from
    /// there works exactly as before.
    ///
    /// ONLY WHILE THE PRINTER IS ACTUALLY PRINTING, and only when the hub dated the job. A printer
    /// that is stopped — `.error`, `.paused`, `.cancelled`, idle — keeps EVERY alert, because its
    /// alerts are about the print that just stopped and the reason is the most useful thing the row
    /// can carry. (Scoping `.paused` as well was the first cut of this, and it cost a paused printer
    /// its reason: "Filament ran out" became the generic "Paused, waiting for you.") A printer that
    /// is mid-print is the only case where an old error contradicts what the printer is doing.
    /// With no `started_at` there is nothing to compare against and every alert is kept, which fails
    /// towards telling him.
    ///
    /// THE SIXTY SECONDS ARE NOT SLOP. `started_at` on a Bambu is *"first seen by the hub"*
    /// (`hub/printerpilot_hub/drivers/bambu.py`), not the instant the printer began, so an alert
    /// raised in the first moments of a print can carry a stamp a little earlier than the job's. A
    /// minute of lead-in keeps those; it is nowhere near the nineteen minutes above.
    ///
    /// WHAT THIS STILL GETS WRONG, STATED RATHER THAN DISCOVERED LATER. A driver alert's id is its CODE
    /// (`hms-{hid}`, `print-error-{err:08X}` — `drivers/bambu.py`), and `HubState.alerts` keeps the first-seen
    /// stamp and ignores a repeat of a known id until the customer clears it. So the SAME code recurring during
    /// a later print still wears the old stamp, and this will keep it out of Needs you while the printer is
    /// printing. The bell and the notification centre still carry it, so it is not lost. The real fix is at the
    /// source — the hub stamping an alert with the job it belongs to, which `PrinterAlert.kind` is the
    /// precedent for — and that is a wire-contract change to put to the user rather than take unilaterally,
    /// because what he reported was the opposite failure and this removes it. Reopen it the first time an
    /// uncleared code recurs mid-print and the strip stays quiet.
    static func alertsAboutTheCurrentPrint(_ p: Printer) -> [PrinterAlert] {
        guard p.state == .printing, let started = p.job?.startedAt else { return p.alerts }
        let from = started.addingTimeInterval(-alertLeadIn)
        return p.alerts.filter { $0.at >= from }
    }

    /// See `alertsAboutTheCurrentPrint`.
    static let alertLeadIn: TimeInterval = 60

    /// The hub's ids for "Klipper is shut down or in error right now" (`shutdown_incident.KLIPPY_ALERT_IDS`).
    static let klipperShutdownAlertIds: Set<String> = ["klippy-shutdown", "klippy-error"]

    static func isKlipperShutdown(_ a: PrinterAlert) -> Bool {
        a.kind == PrinterAlert.printerShutdownKind || klipperShutdownAlertIds.contains(a.id.value)
    }

    private static func progressNote(_ p: Printer) -> String? {
        guard let job = p.job else { return nil }
        let pct = Format.percent(job.progress)
        if let l = Format.layer(job) { return "\(l) . \(pct)" }
        return pct
    }

    /// Online and printing. Paused and error printers are in Needs you instead.
    static func onTrack(_ printers: [Printer]) -> [Printer] {
        printers.filter { !$0.isOffline && $0.state == .printing }
    }

    /// A print that has STOPPED with its job still on the printer (paused, or failed with the job still loaded). These keep their
    /// row in Needs you, which is where the alert and Resume live, and ALSO get the full printer card under it: a stopped print
    /// is exactly when the camera, the render and the flagged timeline matter most.
    static func stoppedWithJob(_ printers: [Printer]) -> [Printer] {
        printers.filter { !$0.isOffline && [.paused, .error].contains($0.state) && $0.job != nil }
    }

    /// Online printers that are not working and not in trouble.
    static func ready(_ printers: [Printer]) -> [Printer] {
        printers.filter { !$0.isOffline && [.idle, .complete, .cancelled, .unknown].contains($0.state) }
    }

    static func offline(_ printers: [Printer]) -> [Printer] { printers.filter(\.isOffline) }

    /// Every alert the bell counts. The strip and the bell list both read `Printer.alerts`.
}

/// Which printers went from online to offline since the app last saw them, until they return
/// or the customer dismisses it.
enum OfflineWatch {
    static func update(dropped: Set<String>, old: [Printer], new: [Printer]) -> Set<String> {
        var out = dropped.filter { id in new.first(where: { $0.id == id })?.isOffline ?? false }
        for p in new where p.isOffline {
            if let before = old.first(where: { $0.id == p.id }), !before.isOffline { out.insert(p.id) }
        }
        return out
    }
}

/// The current print order across printers, derived from live printer state. There is no
/// scheduler behind it yet: it says what finishes when, and what is free now.
enum QueuePlan {
    struct Row: Identifiable, Equatable {
        let printerId: String
        let printerName: String
        let file: String
        let progress: Double
        let finish: Date?
        /// THE FINISH, IN WORDS, from `EtaInfo.etaSlot`: the SAME call the Printers screen and the
        /// printer's page make, so a print never reads one time on Printers and another on Jobs. `finish` is only for ordering.
        var finishWords: String? = nil
        /// False when the words are not a clock time ("Finishing", "Working it out").
        var finishIsTime: Bool = false
        let isPaused: Bool
        /// THE NAME TO SHOW (`PrintName`): the model's name, never the slicer settings.
        var title: String = ""
        /// The slicer-settings words under the title, when the file was named after them.
        var detail: String? = nil
        var id: String { printerId }
    }

    struct Plan: Equatable {
        var running: [Row]
        var free: [String]            // printer names that are online and idle
        var lastFinish: Date?
        /// The clock time of the row that finishes last, worded by the same function as every other screen.
        var lastFinishWords: String? = nil
    }

    static func derive(printers: [Printer], now: Date = Date()) -> Plan {
        var rows: [Row] = []
        for p in printers where !p.isOffline && p.state.isActiveJob {
            guard let job = p.job else { continue }
            let finish = EtaInfo.resolve(job: job, now: now)?.finish
            let slot = EtaInfo.etaSlot(job: job, now: now)
            let name = PrintName.of(job)
            rows.append(Row(printerId: p.id, printerName: p.name,
                            file: job.file.replacingOccurrences(of: ".gcode", with: "").replacingOccurrences(of: ".3mf", with: ""),
                            progress: job.progress, finish: finish,
                            finishWords: slot?.words, finishIsTime: slot?.labelled ?? false,
                            isPaused: p.state == .paused,
                            title: name.title, detail: name.detail))
        }
        rows.sort { a, b in
            switch (a.finish, b.finish) {
            case let (x?, y?): return x < y
            case (_?, nil): return true
            default: return false
            }
        }
        let free = PrinterGroups.ready(printers).map(\.name)
        let last = rows.filter { $0.finish != nil }.max { $0.finish! < $1.finish! }
        return Plan(running: rows, free: free, lastFinish: last?.finish,
                    lastFinishWords: (last?.finishIsTime ?? false) ? last?.finishWords : nil)
    }
}

/// THE MANAGE-PRINTERS LIST, as pure functions.
///
/// What "works" means with twenty printers of one model, all called the same thing:
///
/// * **The order never moves.** Sorted by name (numbers in their natural order, so "Voron 2" comes
///   before "Voron 10"), then by id. Never by state, because a row that jumps when a printer goes
///   offline is a row you tap the wrong one of.
/// * **Every row says which one it is.** `identity` is the printer's address when it has one, plus the
///   last four characters of its id. The id suffix is what survives two printers sharing a name AND an
///   address (a hub bridging twenty machines), and unlike a position number it does not change when a
///   neighbour is removed.
/// * Rename and removal go to the hub by id and then through `HubStore.upsert` / `remove`, which are
///   keyed by id; the `HubStore` test below covers that.
/// * **New printers default to a name nobody else has** ("Voron 2", "Voron 3", ...), so they are
///   distinguishable from the first moment, not after the customer has found time to rename twenty.
enum PrinterRoster {
    /// Stable display order. See the type comment for why not by state.
    static func sorted(_ printers: [Printer]) -> [Printer] {
        printers.sorted { a, b in
            let c = a.name.compare(b.name, options: [.caseInsensitive, .numeric])
            if c != .orderedSame { return c == .orderedAscending }
            return a.id < b.id
        }
    }

    /// The last `length` letters and digits of the id, upper-cased: short enough to read aloud.
    static func shortId(_ id: String, length: Int = 4) -> String {
        let tail = id.filter { $0.isLetter || $0.isNumber }.suffix(length)
        return tail.isEmpty ? "----" : String(tail).uppercased()
    }

    /// The shortest tag length (at least 4) that gives every distinct id its own tag. Ids that share a
    /// suffix lengthen the tag only as far as needed.
    static func tagLength(for printers: [Printer]) -> Int {
        let ids = Set(printers.map(\.id))
        let longest = ids.map { $0.filter { $0.isLetter || $0.isNumber }.count }.max() ?? 4
        var n = 4
        while n < longest, Set(ids.map { shortId($0, length: n) }).count < ids.count { n += 1 }
        return n
    }

    /// The line under a printer's name that tells it apart from its twins. Pass the whole list so a
    /// shared id suffix lengthens the tag instead of two rows reading the same.
    static func identity(_ p: Printer, among printers: [Printer] = []) -> String {
        var parts: [String] = []
        if let h = p.host?.trimmingCharacters(in: .whitespaces), !h.isEmpty { parts.append(h) }
        parts.append("#" + shortId(p.id, length: printers.isEmpty ? 4 : tagLength(for: printers)))
        return parts.joined(separator: " · ")
    }

    /// The first free name of the form "Base", "Base 2", "Base 3". Case-insensitive, so "voron" and
    /// "Voron" count as the same name.
    static func defaultName(base: String, existing: [String]) -> String {
        let b = base.trimmingCharacters(in: .whitespacesAndNewlines)
        let taken = Set(existing.map { $0.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() })
        if b.isEmpty { return b }
        if !taken.contains(b.lowercased()) { return b }
        var n = 2
        while taken.contains("\(b) \(n)".lowercased()) { n += 1 }
        return "\(b) \(n)"
    }

    enum NameCheck: Equatable {
        case ok(String)
        case empty
        case taken(by: String)

        var message: String? {
            switch self {
            case .ok: return nil
            case .empty: return "Give it a name."
            case .taken(let other): return "Another printer is already called \(other). Pick a name that tells them apart."
            }
        }
    }

    /// Whether `proposed` may become printer `id`'s name. Trimmed; not empty; not another printer's name
    /// (its own current name is fine, so saving unchanged is not an error).
    static func checkName(_ proposed: String, for id: String, among printers: [Printer]) -> NameCheck {
        let t = proposed.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return .empty }
        if let clash = printers.first(where: { $0.id != id && $0.name.compare(t, options: .caseInsensitive) == .orderedSame }) {
            return .taken(by: clash.name)
        }
        return .ok(t)
    }
}

/// Coming back to the printer that was open when iOS ended the app.
///
/// The Printers tab pushes ONE printer's page onto its stack. Its id is kept in scene storage; this decides, once the
/// printers have loaded, whether to push it again. Pure, so the rules are testable without a screen.
enum OpenPrinterRestore {
    /// - Returns: the id to push, or nil to push nothing.
    ///  * Something asked for a printer (a notification tap, a Live Activity): that request wins, so nothing here.
    ///  * Nothing loaded yet: nil, and the caller keeps the stored id and asks again when printers arrive.
    ///  * One printer: the tab already IS that printer's page (`PrintersView.statusContent`), so pushing would stack it.
    ///  * A printer that has since been removed: nil. The caller clears the stored id.
    static func idToReopen(stored: String, printerIds: [String], pendingRequest: String?) -> String? {
        guard !stored.isEmpty, pendingRequest == nil, printerIds.count > 1, printerIds.contains(stored) else { return nil }
        return stored
    }

    /// Whether the stored id can be forgotten: printers are known and it is not among them (or only one remains).
    static func shouldForget(stored: String, printerIds: [String]) -> Bool {
        !stored.isEmpty && !printerIds.isEmpty && (printerIds.count == 1 || !printerIds.contains(stored))
    }
}

/// THE PROGRESS BAR ON A PRINTING CARD SPANS THE WHOLE PRINT (a U1 on "Layer 3/1040" drew a full bar, the "now" dot at the far right,
/// labels L0 L1 L2 L3).
///
/// ROOT CAUSE: the card reused the camera recording's timeline, whose span is the frames recorded SO FAR, so "now" was
/// always the right end whatever the print had done. On the card the bar is 0 to the whole print. The part already printed is
/// where recorded frames and flags live (and the only part a finger can scrub); the rest is an empty track.
///
/// Pure, so a test pins the arithmetic.
enum CardBar {
    /// Where "now" sits on the whole print, 0...1. Layers first (3 of 1040 is 0.3%), then the printer's own progress, then
    /// elapsed / (elapsed + remaining). nil only when none of them is known.
    static func nowFraction(layer: Int?, totalLayers: Int?, progress: Double?, elapsedS: Double?, remainingS: Double?) -> Double? {
        if let l = layer, let t = totalLayers, t > 0 { return clamp(Double(l) / Double(t)) }
        if let p = progress, p.isFinite { return clamp(p) }
        if let e = elapsedS, let r = remainingS, e >= 0, r >= 0, e + r > 0 { return clamp(e / (e + r)) }
        return nil
    }

    static func nowFraction(job: Printer.Job) -> Double? {
        nowFraction(layer: job.layer, totalLayers: job.totalLayers, progress: job.progress,
                    elapsedS: job.elapsedS, remainingS: job.remainingS)
    }

    /// Layer labels across the whole print: 0, a quarter, half, three quarters, all. Empty when the total is unknown or tiny.
    static func axis(totalLayers: Int?, count: Int = 5) -> [(layer: Int, fraction: Double)] {
        guard let t = totalLayers, t > 0, count > 1 else { return [] }
        return (0..<count).map { k in (t * k / (count - 1), Double(k) / Double(count - 1)) }
    }

    /// A finger at `x` (0...1 across the WHOLE bar) can only land on recorded frames: clamp to the printed part, then
    /// rescale to the recording's own 0...1 that `PlaybackLoader.jump(toFraction:)` expects.
    static func recordingFraction(forBar x: Double, now: Double) -> Double {
        guard now > 0 else { return 0 }
        return clamp(min(clamp(x), now) / now)
    }

    /// Where a recording position (0...1 of the recorded frames) sits on the whole bar.
    static func barPosition(forRecording f: Double, now: Double) -> Double { clamp(f) * clamp(now) }

    private static func clamp(_ v: Double) -> Double { min(max(v.isFinite ? v : 0, 0), 1) }
}

/// "Mark as dealt with" on an error row (review C5) lasts only while that printer stays in error: once it leaves, the id is
/// forgotten, so the next fault is shown again. Pure, so a test pins it.
enum DealtWith {
    static func prune(_ ids: Set<String>, printers: [Printer]) -> Set<String> {
        ids.filter { id in printers.first { $0.id == id }?.state == .error }
    }
}

/// HONEST ABOUT FRESHNESS (review B4). When the hub goes quiet the cards kept saying "Printing 45%" as if live. The store
/// hears from the hub at least every 30 s while it can (the poll), and on every stream update, so three missed polls means
/// what is on screen may be out of date, and the screen says so. Pure, so a test pins the rule.
enum Staleness {
    static let threshold: TimeInterval = 90

    /// The sentence to show, or nil when the data is fresh (or there is nothing on screen to be stale).
    static func note(lastHeard: Date?, now: Date, hasPrinters: Bool) -> String? {
        guard hasPrinters, let last = lastHeard else { return nil }
        let age = now.timeIntervalSince(last)
        guard age >= threshold else { return nil }
        return "Last heard from your Mac \(words(age)) ago, so this may be out of date."
    }

    static func words(_ age: TimeInterval) -> String {
        let s = max(0, Int(age))
        if s < 120 { return "\(s) seconds" }
        if s < 7200 { return "\(s / 60) minutes" }
        return "\(s / 3600) hours"
    }
}

/// The body of `PUT /v1/printers/order` and its answer: `{order: [id]}`.
struct PrinterOrderBody: Codable, Equatable { var order: [String] }

/// THE ONE SHARED PRINTER ORDER (hub `GET/PUT /v1/printers/order`). Pure functions, so the rules are tested without a screen.
/// The hub serves `/v1/printers` already in this order; these are for the moment between a drag and the hub's answer.
enum PrinterOrder {
    /// `printers` in the order of `ids`. A printer `ids` does not name keeps its place after the named ones; an id with no
    /// printer is ignored. Never drops or duplicates a printer.
    static func apply(_ ids: [String], to printers: [Printer]) -> [Printer] {
        var byId: [String: Printer] = [:]
        for p in printers where byId[p.id] == nil { byId[p.id] = p }
        var out: [Printer] = []
        var used = Set<String>()
        for id in ids {
            if let p = byId[id], used.insert(id).inserted { out.append(p) }
        }
        for p in printers where used.insert(p.id).inserted { out.append(p) }
        return out
    }

    /// The order after dragging `dragged` onto `target`: it takes the target's place, and the ones between slide over. Dragging
    /// down lands AFTER the target and dragging up lands BEFORE it, which is what a finger expects. Unknown ids change nothing.
    static func moving(_ ids: [String], dragged: String, onto target: String) -> [String] {
        guard dragged != target, let from = ids.firstIndex(of: dragged), let to = ids.firstIndex(of: target) else { return ids }
        var out = ids
        out.remove(at: from)
        out.insert(dragged, at: to)
        return out
    }

    /// What a drag carries. Prefixed so a drop from another app (plain text) is never mistaken for a printer.
    static let dragPrefix = "printerpilot-printer:"
    static func payload(_ id: String) -> String { dragPrefix + id }
    static func id(fromPayload s: String) -> String? { s.hasPrefix(dragPrefix) ? String(s.dropFirst(dragPrefix.count)) : nil }
}
