import Foundation

/// WHAT KIND OF THING HAPPENED.
///
/// The hub's contract carries only `{id, at, level, text}` for an alert
/// (`docs/HUB-API-CONTRACT.md:40`, `hub/printerpilot_hub/models.py:220-222`) — there is no
/// category on the wire. So the category is DERIVED from the text here, and `PrinterAlert.kind`
/// is accepted and WINS when the hub starts sending it, so the prose matching below is a
/// fallback with an expiry rather than the permanent answer.
///
/// Why these cases and not the hub's nine event names: the event names are what the hub decides
/// to PUSH (`hub/printerpilot_hub/state.py:21-22`). A customer reading the list wants to know
/// "ran out of filament" and "the printer is not answering" apart, and the hub files both under
/// `print_error` / `connection`. The mute switch still rides on the hub's vocabulary
/// (`mutePreference`), because inventing a tenth switch the hub has never heard of would be a
/// toggle that does nothing.
enum AlertCategory: String, CaseIterable, Hashable {
    case printFinished
    case printFailed
    case printPaused
    case printCancelled
    case filamentRunout
    case printerOffline
    case errorCode
    case aiFailure
    case needsAttention

    /// The headline. Short, because the alert's own text follows it.
    var title: String {
        switch self {
        case .printFinished: return "Print finished"
        case .printFailed: return "Print failed"
        case .printPaused: return "Print paused"
        case .printCancelled: return "Print cancelled"
        case .filamentRunout: return "Filament ran out"
        case .printerOffline: return "Printer offline"
        case .errorCode: return "Printer error"
        case .aiFailure: return "Camera check"
        case .needsAttention: return "Needs attention"
        }
    }

    /// WHAT TO DO ABOUT IT. The user asked for this on every row: an alert that only says what happened
    /// leaves the customer to work out the next move on a phone, away from the machine.
    var advice: String {
        switch self {
        case .printFinished: return "Take the plate off when you are ready. The bed is still hot."
        case .printFailed: return "Open the printer to see what happened before you start anything else."
        case .printPaused: return "Resume it from the printer's page once you have dealt with the reason."
        case .printCancelled: return "Clear the plate before the next print."
        case .filamentRunout: return "Load a new spool, then resume from the printer's page."
        case .printerOffline: return "Check the printer is on and on your Wi-Fi, then try again."
        case .errorCode: return "Read the error, then clear it before printing again."
        case .aiFailure: return "Look at the camera. If the print is fine, carry on."
        case .needsAttention: return "Open the printer's page to see the whole picture."
        }
    }

    /// THE ACTIONS ON THE ROW ITSELF (review C6, C16). The advice used to send him to "the printer's page" to clear an error
    /// that page had no Clear for, and promised an offline printer would "reappear on its own", which is untrue when its address
    /// moved. Every row whose advice names an action carries the button for it. Only live rows get them: an "Earlier" note has
    /// nothing left to do.
    var rowActions: [AlertRowAction] {
        switch self {
        case .errorCode: return [.clear]
        case .printerOffline: return [.tryAgain]
        default: return []
        }
    }

    var icon: IconName {
        switch self {
        case .printFinished: return .check
        case .printFailed, .errorCode, .needsAttention: return .alert
        case .printPaused: return .pause
        case .printCancelled: return .stop
        case .filamentRunout: return .layers
        case .printerOffline: return .wifi
        case .aiFailure: return .eye
        }
    }

    /// WHICH SWITCH MUTES IT. Deliberately the hub's own event vocabulary rather than a new one:
    /// `NotificationPrefs` sends these names to `PUT /v1/notification-prefs` and the hub reads
    /// exactly them (`state.py:25-30`). Filament runout and an error code both ride on the Error
    /// switch because that is how the hub files them; giving them their own switch would be a
    /// control the hub would ignore.
    var mutePreference: NotificationPrefs.Event {
        switch self {
        case .printFinished: return .printComplete
        case .printFailed, .errorCode, .filamentRunout: return .printError
        case .printPaused: return .printPaused
        case .printCancelled: return .printCancelled
        case .printerOffline: return .connection
        case .aiFailure: return .aiFailure
        case .needsAttention: return .printError
        }
    }
}

/// A button on an alert row. `clear` clears THAT printer's live alerts on the hub (scope `.live`, as the Needs-you row does);
/// `tryAgain` asks the hub for the printers again.
enum AlertRowAction: String, Equatable { case clear, tryAgain }

/// The words for a Clear the hub refused (review B10): it was `try?` everywhere, so a refusal left the alerts up with no reason.
enum ClearAlertsWords {
    static func failed(_ error: Error) -> String {
        "Couldn't clear that: \((error as? HubError)?.message ?? error.localizedDescription) Nothing was removed. Try again."
    }
}

/// One row in the notification centre.
struct AlertFeedItem: Identifiable, Hashable {
    let id: String
    let printerId: String
    let printerName: String
    /// The file that was printing when this happened, when the app can still see it.
    let jobName: String?
    let category: AlertCategory
    let level: AlertLevel
    let text: String
    let at: Date
    /// True when this row describes a CONDITION rather than an event: the hub's own transient
    /// alerts (`offline`, `driver-error` — `hub/printerpilot_hub/state.py:19`) and the app's
    /// stand-in for them. A condition has no honest timestamp: the hub stamps `now_iso()` on
    /// every poll, so the only time available is "when it last looked". Not rendered, and not
    /// forgotten by Clear, because Clear deletes the hub's STORED alerts and these were never
    /// stored (`state.py:109` refuses to persist them).
    let derived: Bool
    /// True when this row says a problem has STOPPED (see `AlertFeed.isRecovery`). A recovery is a
    /// record, not a request: it is drawn quietly under "Earlier", never counted, never unread and
    /// never announced. Defaulted so existing call sites are unchanged.
    var recovered: Bool = false
    /// The picture frozen with this alert's push (wave 3): drawn as a 56 pt thumbnail that opens full size. Nil when none.
    var pictureUrl: String? = nil

    /// THE TIME COLUMN, FOR EVERY ROW. A stored alert says how long ago it happened. A derived condition ("not answering") has no
    /// honest start time, but it IS true right now, so it says "Now" rather than leaving its row the only one without a time.
    func timeText(now: Date = Date()) -> String { derived ? "Now" : Format.relative(at, now: now) }

    /// THE BODY, unless it only repeats the headline ("Filament ran out" under "Filament ran out"). Compared without case,
    /// punctuation or surrounding space. Nil means draw nothing.
    func bodyText() -> String? {
        func norm(_ s: String) -> String {
            s.lowercased().components(separatedBy: CharacterSet.alphanumerics.inverted).filter { !$0.isEmpty }.joined(separator: " ")
        }
        let body = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return body.isEmpty || norm(body) == norm(category.title) || norm(body) == norm("Resolved") ? nil : body
    }
}

enum AlertFeed {
    /// THE HUB'S OWN WORD FOR "THIS IS A CONDITION, NOT AN EVENT".
    ///
    /// `hub/printerpilot_hub/state.py:19` declares `TRANSIENT_ALERT_PREFIXES = ("offline",
    /// "driver-error")`, and the hub treats them specially in both directions: it refuses to
    /// PERSIST them (`state.py:109`) and it appends the live ones to whatever it returns
    /// (`state.py:119`). `manager.py` mints them — `{"id": "offline", ...}` when a driver is not
    /// connected, `{"id": "driver-error", ...}` when `status()` threw.
    ///
    /// They matter here for three separate reasons, each of which was a bug:
    ///
    /// 1. **Their id is a CONSTANT**, so `<printer>|offline` is the same row every poll. That is
    ///    what makes the read/announced ledger need clearing on recovery (below), or the second
    ///    outage is silent.
    /// 2. **Their `at` is `now_iso()` every poll**, so the timestamp moves. It is not rendered.
    /// 3. **The app must not ALSO derive its own offline row.** It used to, and the derived id was
    ///    `<printer>|offline` — byte for byte the id the hub's own row gets. Two rows, the same
    ///    `Identifiable` id in one `ForEach`, and a badge reading 2 for one unreachable printer.
    static let transientPrefixes = ["offline", "driver-error"]

    static func isTransient(alertId: String) -> Bool {
        transientPrefixes.contains { alertId.hasPrefix($0) }
    }

    /// The id of the app's own offline row, used only when the hub supplied none.
    static func offlineId(printerId: String) -> String { "\(printerId)|offline" }

    /// Remembered ids for CONDITIONS that are no longer true, so the ledger can drop them.
    ///
    /// Keyed by prefix rather than by listing the ids, because on recovery the alerts are gone and
    /// there is nothing left to list. Covers `driver-error` as well as `offline`: both have a
    /// constant id, so without this the second driver failure on a printer would arrive already
    /// read and with no notification.
    static func recoveredTransientIds(printers: [Printer], remembered: Set<String>) -> [String] {
        // WHAT "RECOVERED" MEANS: the condition is no longer being reported. NOT "the printer looks
        // healthy" -- that was the first version and it was wrong, because a printer sitting in
        // `.error` with a live `driver-error` alert is `online` and not `.offline`, so it read as
        // healthy and had its condition cleared on every poll. Cleared every poll means announced
        // every poll: the exact flood this ledger exists to prevent.
        //
        // So the test is the live alerts themselves, which is the only thing that actually knows.
        var live = Set<String>()
        for p in printers {
            for a in p.alerts where isTransient(alertId: a.id.value) {
                live.insert("\(p.id)|\(a.id.value)")
            }
            if !p.online || p.state == .offline { live.insert(offlineId(printerId: p.id)) }
        }
        return remembered.filter { id in isTransientRowId(id) && !live.contains(id) }
    }

    /// Is this a remembered row id for a CONDITION (`<printer>|offline`, `<printer>|driver-error`)
    /// rather than for an event? Only conditions are ever forgotten on recovery.
    static func isTransientRowId(_ id: String) -> Bool {
        guard let sep = id.firstIndex(of: "|") else { return false }
        return isTransient(alertId: String(id[id.index(after: sep)...]))
    }

    /// A RESOLVED NOTE THAT ASKS NOTHING OF THE CUSTOMER.
    ///
    /// The card he objected to read *"Needs attention. Recording is working again just now. Earlier: No
    /// pictures have been saved ..."*: a fault that had already mended itself, wearing a warning
    /// triangle and an unread dot, and offering "Open the printer's page" as the next step. Nothing is
    /// left to do, so it must not be a card that asks for him. These endings are recoveries:
    ///
    /// * `recording_back`, `plate_back` -- the hub's own watch saw it come right.
    /// * `no_longer_reported` (and the older `recovered`) -- the printer stopped reporting it.
    /// * `job_ended`, `print_ended` -- the print the note belonged to is over.
    /// * `evicted` -- pushed off a full list; it says nothing about the printer.
    ///
    /// **`print_failed` IS NOT ONE OF THEM.** "This stopped your print" is bad news the customer may not
    /// have had, and `cleared_by_hand` is already hidden. An UNKNOWN or missing resolution is not a
    /// recovery either: the safe way to be wrong is to show him something, not to hide it.
    static let recoveryResolutions: Set<String> = ["recording_back", "plate_back", "no_longer_reported",
                                                   "recovered", "job_ended", "print_ended", "evicted"]

    static func isRecovery(_ a: PrinterAlert) -> Bool {
        guard !a.isLive, let r = a.resolution else { return false }
        return recoveryResolutions.contains(r)
    }

    /// WHICH PRINTERS A BELL CLEAR MUST TELL THE HUB ABOUT: every printer with anything on the screen,
    /// live rows OR "Earlier" rows. It used to be live rows only, so a printer holding nothing but old notes
    /// was never asked to forget them and the notes could not be removed.
    static func printersToClear(_ printers: [Printer]) -> [Printer] {
        printers.filter { !$0.alerts.isEmpty || !$0.alertHistory.filter { $0.dismissed != true }.isEmpty }
    }

    /// Every row that needs the customer, newest first. Recoveries are NOT in here: they are in `history`. `droppedOffline` is `HubStore.droppedOffline`: printers that went
    /// offline while the app was watching and that the customer has not dismissed.
    static func items(printers: [Printer], droppedOffline: Set<String> = [], now: Date = Date()) -> [AlertFeedItem] {
        var out: [AlertFeedItem] = []
        for p in printers {
            for a in p.alerts where !isRecovery(a) {
                out.append(AlertFeedItem(id: "\(p.id)|\(a.id.value)",
                                         printerId: p.id,
                                         printerName: p.name,
                                         jobName: p.job?.file,
                                         category: category(for: a),
                                         level: a.level,
                                         text: a.text,
                                         at: a.at,
                                         // A hub transient carries `now_iso()` on every poll, so
                                         // its time is "when the hub last looked", not when the
                                         // condition began. Same as a derived row: not rendered.
                                         derived: isTransient(alertId: a.id.value),
                                         pictureUrl: a.pictureUrl))
            }
            if let off = offlineItem(for: p, droppedOffline: droppedOffline, now: now) { out.append(off) }
        }
        return out.sorted { lhs, rhs in
            lhs.at == rhs.at ? lhs.id < rhs.id : lhs.at > rhs.at
        }
    }

    /// NOTES THAT HAVE AGED OUT OF THE LIVE LIST, for the bell's "Earlier" section.
    ///
    /// The hub keeps a resolved note in `alerts` for a week, then moves it to `alert_history` (and
    /// does the same for one that was pushed off a full list). Without drawing that list a note
    /// simply vanishes from the bell at the week mark, which is the never-lose-a-message rule broken
    /// from the other end, and the hub's own docs name it as the open soft spot.
    ///
    /// **HISTORY IS NEVER ATTENTION.** This is a separate list on purpose and must not be fed to the
    /// badge, the unread ledger or the notifier: those are built from `items`.
    ///
    /// * Rows he dismissed himself (`dismissed`, or `cleared_by_hand` from a hub that predates the flag) are left out. Showing them would make Clear
    ///   look like it did nothing. The hub still has them.
    /// * A row whose id is also in `alerts` is left out, so a note is never drawn twice.
    /// * The time shown is when it ENDED (`resolvedAt`), newest first, because a history row's text
    ///   carries no age (the hub leaves it out so the snapshot does not change every minute).
    static func history(printers: [Printer]) -> [AlertFeedItem] {
        var out: [AlertFeedItem] = []
        for p in printers {
            let current = Set(p.alerts.map { $0.id.value })
            // RECOVERIES STILL SITTING IN THE LIVE LIST: the record is kept, quietly, here. Skipped when the
            // same alert is standing again (the live row says everything) or he already dismissed it.
            let standing = Set(p.alerts.filter(\.isLive).map { $0.id.value })
            for a in p.alerts where isRecovery(a) && !standing.contains(a.id.value) && a.dismissed != true {
                let ended = a.resolvedAt ?? a.at
                out.append(AlertFeedItem(id: "\(p.id)|recovered|\(a.id.value)|\(Int(ended.timeIntervalSince1970))",
                                         printerId: p.id, printerName: p.name, jobName: nil,
                                         category: category(for: a), level: .info, text: a.text,
                                         at: ended, derived: false, recovered: true))
            }
            for a in p.alertHistory where !current.contains(a.id.value) && a.dismissed != true && a.resolution != "cleared_by_hand" {
                let ended = a.resolvedAt ?? a.at
                out.append(AlertFeedItem(id: "\(p.id)|history|\(a.id.value)|\(Int(ended.timeIntervalSince1970))",
                                         printerId: p.id, printerName: p.name, jobName: nil,
                                         category: category(for: a), level: a.level, text: a.text,
                                         at: ended, derived: false, recovered: isRecovery(a)))
            }
        }
        return out.sorted { $0.at == $1.at ? $0.id < $1.id : $0.at > $1.at }
    }

    /// The offline row, ONLY when the hub did not already send one.
    ///
    /// The hub normally does: `manager._printer_raw` emits `{"id": "offline", ...}` for a printer whose
    /// driver is not connected, and `state.merge_alerts` passes it straight through. But a driver that
    /// reports `online: false` in a successful `status()` produces no such alert, and then the one
    /// category the user named by name would have no row at all. So this fills that gap and ONLY that gap
    /// — emitting it unconditionally is what produced the duplicate-id bug.
    private static func offlineItem(for p: Printer, droppedOffline: Set<String>, now: Date) -> AlertFeedItem? {
        let isOff = !p.online || p.state == .offline
        // Only report a printer the app currently cannot see. A printer in `droppedOffline` that
        // has come back is NeedsYou's business (it offers a dismiss); it is not news here.
        guard isOff else { return nil }
        guard !p.alerts.contains(where: { isTransient(alertId: $0.id.value) }) else { return nil }
        return AlertFeedItem(id: offlineId(printerId: p.id),
                             printerId: p.id,
                             printerName: p.name,
                             jobName: p.job?.file,
                             category: .printerOffline,
                             level: .warn,
                             text: "\(p.name) is not answering.",
                             at: now,
                             derived: true)
    }

    /// The hub's `kind` wins when it is there. Otherwise match the prose, MOST SPECIFIC FIRST:
    /// "Paused on layer 188: the white spool ... is nearly empty" is a pause, and "Filament ran
    /// out, 34% in" is a runout, and only the order below tells them apart.
    static func category(for alert: PrinterAlert) -> AlertCategory {
        if let k = alert.kind, let known = mapHubKind(k) { return known }
        let byWords = categoryFromWords(alert)
        // A PRINTER HEALTH MESSAGE IS NEVER THE OUTCOME OF A PRINT. Bambu's HMS 0500_0500_0001_0007, "MQTT Command
        // verification failed", matched "failed" below and the user got "Print failed" for an A1 that was printing fine.
        // Whether a print failed, finished or was cancelled is the hub's `kind` (above) or the printer's state, never the
        // words of an `hms-` alert.
        if alert.id.value.hasPrefix("hms-"), [.printFailed, .printFinished, .printCancelled].contains(byWords) {
            return alert.level == .error ? .errorCode : .needsAttention
        }
        return byWords
    }

    private static func categoryFromWords(_ alert: PrinterAlert) -> AlertCategory {
        // THE TRANSIENT ID PREFIX BEATS THE PROSE, because it is the hub's own vocabulary rather
        // than a sentence we are guessing at. The hub's offline row reads "The hub is still trying
        // to reach this printer", which matches none of the keyword lists below and was therefore
        // filed as "Needs attention" — sitting next to a real "Printer offline" row saying the
        // same thing in different words.
        if alert.id.value.hasPrefix("offline") { return .printerOffline }
        if alert.id.value.hasPrefix("driver-error") { return .errorCode }
        let t = alert.text.lowercased()
        if containsAny(t, ["ran out", "run out", "runout", "out of filament", "filament out", "no filament"]) {
            return .filamentRunout
        }
        if containsAny(t, ["offline", "not answering", "unreachable", "lost connection", "disconnected", "cannot reach"]) {
            return .printerOffline
        }
        if containsAny(t, ["cancelled", "canceled"]) { return .printCancelled }
        if containsAny(t, ["paused", "pausing", "on hold"]) { return .printPaused }
        if containsAny(t, ["camera check", "looks like it is failing", "spaghetti", "came loose", "detach"]) {
            return .aiFailure
        }
        if containsAny(t, ["hms", "error code", "fault code"]) { return .errorCode }
        if containsAny(t, ["failed", "failure", "aborted"]) { return .printFailed }
        // WHOLE WORDS ONLY (H3C): "The slice file is INCOMPLETE" was a substring match for "complete", so a file the
        // printer refused at the start was announced as "Print finished" with "Take the plate off".
        if containsAnyWord(t, ["finished", "complete", "completed", "done printing"]) { return .printFinished }
        if alert.level == .error { return .errorCode }
        return .needsAttention
    }

    /// The hub's nine event names (`state.py:21-22`), should it ever stamp one on an alert.
    private static func mapHubKind(_ raw: String) -> AlertCategory? {
        switch raw.lowercased() {
        case "print_complete", "print_completed", "print_finished": return .printFinished
        case "print_error", "print_failed": return .printFailed
        case "print_paused", "print_resumed": return .printPaused
        case "print_cancelled", "print_canceled": return .printCancelled
        case "filament_runout", "filament_out": return .filamentRunout
        case "connection", "connection_lost", "connection_restored": return .printerOffline
        case "hms", "error_code": return .errorCode
        case "ai_failure", "ai_failure_detected", "failure_detected": return .aiFailure
        default: return nil
        }
    }

    private static func containsAny(_ haystack: String, _ needles: [String]) -> Bool {
        needles.contains { haystack.contains($0) }
    }

    /// `needles` as whole words ("complete" does not match "incomplete").
    static func containsAnyWord(_ haystack: String, _ needles: [String]) -> Bool {
        needles.contains { needle in
            haystack.range(of: "\\b" + NSRegularExpression.escapedPattern(for: needle) + "\\b",
                           options: .regularExpression) != nil
        }
    }

    /// Rows the customer has not seen. Order is preserved.
    static func unread(_ items: [AlertFeedItem], readIds: Set<String>) -> [AlertFeedItem] {
        items.filter { !readIds.contains($0.id) }
    }

    /// Rows whose category is muted in Settings. Used for the NOTIFICATION, never for the list:
    /// the list is the record of what the printers did and hiding rows from it would make a
    /// muted switch look like a printer that never spoke.
    static func announceable(_ items: [AlertFeedItem], isOn: (NotificationPrefs.Event) -> Bool) -> [AlertFeedItem] {
        items.filter { isOn($0.category.mutePreference) }
    }
}
