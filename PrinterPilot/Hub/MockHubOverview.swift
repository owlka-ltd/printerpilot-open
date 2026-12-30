import Foundation

/// `GET /v1/overview` for the demo hub and tests: a Swift copy of the hub's `overview.py` catalogue, kept to the cards the
/// demo printers can reach. The real hub decides; this only lets the simulator and the hosted-view tests draw the same
/// answer the real one would give for the same printers.
extension MockHub {
    func overview() async throws -> HubOverview {
        try await hangIfAsked()
        if let printersFailure { throw printersFailure }
        guard overviewAvailable else { throw HubError.notFound }
        if let overviewOverride { return overviewOverride }
        return MockOverview.build(db, now: Date())
    }

    func restoreAlert(printerId: String, alertId: String) async throws -> Bool {
        guard let i = db.firstIndex(where: { $0.id == printerId }) else { throw HubError.notFound }
        restoredAlertIds.append(alertId)
        guard let h = db[i].alertHistory.firstIndex(where: { $0.id.value == alertId && $0.dismissed == true }) else { return false }
        var a = db[i].alertHistory.remove(at: h)
        a.dismissed = nil
        db[i].alerts.append(a)
        return true
    }

    /// The demo's "Try the controls again": drops the note that offered it, as the real hub does.
    func retryControls(printerId: String) async throws -> ControlsRetryAnswer {
        guard let i = db.firstIndex(where: { $0.id == printerId }) else { throw HubError.notFound }
        retriedControls.append(printerId)
        let had = db[i].notes.contains(where: \.offersRetry)
        db[i].notes.removeAll(where: \.offersRetry)
        return ControlsRetryAnswer(forgotten: had, capabilities: db[i].capabilities)
    }

    func clearAlert(printerId: String, alertId: String) async throws {
        guard let i = db.firstIndex(where: { $0.id == printerId }) else { throw HubError.notFound }
        clearedAlertIds.append(alertId)
        let going = db[i].alerts.filter { $0.id.value == alertId }.map { a -> PrinterAlert in var d = a; d.dismissed = true; return d }
        db[i].alerts.removeAll { $0.id.value == alertId }
        db[i].alertHistory.insert(contentsOf: going, at: 0)
    }
}

/// The hub's rules (`overview.py`), pure. Shared by the mock and by tests that need a realistic answer.
enum MockOverview {
    static let severityRank: [String: Int] = ["fault": 0, "lost": 0, "paused": 1, "check": 2, "idle": 3, "info": 4]

    static func stopConfirm(_ p: Printer) -> String {
        let mins = Int((p.job?.elapsedS ?? 0) / 60)
        if mins >= 60 { return "Stop the print on \(p.name) and lose \(mins / 60) h \(mins % 60) m of printing? It cannot be resumed." }
        if mins > 0 { return "Stop the print on \(p.name) and lose \(mins) min of printing? It cannot be resumed." }
        return "Stop the print on \(p.name)? It cannot be resumed."
    }

    static func card(_ p: Printer, kind: String, severity: String, title: String, body: String?, at: Date? = nil,
                     alertId: String? = nil, short: String, buttons: [OverviewCard.Button]) -> OverviewCard {
        OverviewCard(id: "\(p.id)|\(kind)|\(alertId ?? "")", printerId: p.id, printerName: p.name, kind: kind, severity: severity,
                     title: title, body: body, at: at, alertId: alertId, short: short, buttons: buttons)
    }

    /// A card from a push that carried a picture (wave 3): the hub puts the frozen frame on the card as `picture_url`, as it
    /// does for a pause and an error. The demo mirrors that for the run-out and heater-fault cards, so the thumbnail can be
    /// seen and tapped without a hub; any card whose alert names a picture carries it too.
    static let pictureKinds: Set<String> = ["paused_runout", "heater_fault"]

    static func cards(_ p: Printer) -> [OverviewCard] {
        cardsWithoutPictures(p).map { c in
            var c = c
            if let aid = c.alertId, let url = p.alerts.first(where: { $0.id.value == aid })?.pictureUrl {
                c.pictureUrl = url
            } else if pictureKinds.contains(c.kind) {
                c.pictureUrl = "mock://snapshot/\(p.id)/notice-\(c.kind)"
            }
            return c
        }
    }

    private static func cardsWithoutPictures(_ p: Printer) -> [OverviewCard] {
        typealias B = OverviewCard.Button
        let cam: [B] = p.cameras.isEmpty ? [] : [B(action: "open_camera", label: "Open camera")]
        let live = p.alerts.filter { $0.isLive && $0.level != .info }.sorted { $0.at > $1.at }
        guard p.online else { return [] }
        let canConsole = p.can("gcode_console")
        var bedWords = ""
        if let t = p.temps?.bed?.target, t >= 50 { bedWords = " The bed is holding at \(Int(t))°." }
        switch p.state {
        case .error:
            let top = live.first
            if canConsole, let a = live.first(where: { $0.kind == PrinterAlert.printerShutdownKind }) {
                return [card(p, kind: "printer_shutdown", severity: "fault", title: a.text, body: nil, at: a.at, alertId: a.id.value,
                             short: "shut down mid-print",
                             buttons: [B(action: "restart_and_reheat", label: "Restart and reheat the bed", style: "primary"),
                                       B(action: "plan_resume", label: "Plan a resume")] + cam)]
            }
            if canConsole, let a = live.first(where: { $0.text.lowercased().contains("heater") }) {
                return [card(p, kind: "heater_fault", severity: "fault", title: "Heater fault on \(p.name).",
                             body: "It was NOT restarted, because reheating a faulty heater is a fire risk.", at: a.at,
                             alertId: a.id.value, short: "heater fault",
                             buttons: cam + [B(action: "see_error", label: "See the error"),
                                             B(action: "restart_anyway", label: "Restart anyway", style: "danger",
                                               confirm: "Restart \(p.name) after a heater fault? Only do this if you have checked the heater. The nozzle is left cold."),
                                             B(action: "dealt_with", label: "Mark as dealt with")])]
            }
            if canConsole, let k = live.first(where: { ["klippy-shutdown", "klippy-error"].contains($0.id.value) }) {
                if k.text.contains("M112") || k.text.lowercased().contains("emergency stop") {
                    return [card(p, kind: "emergency_stop", severity: "fault", title: "Emergency stop sent.",
                                 body: "\(p.name) has stopped everything.", at: k.at, alertId: k.id.value, short: "emergency stop",
                                 buttons: [B(action: "restart", label: "Restart", style: "primary")])]
                }
                return [card(p, kind: "needs_restart", severity: "idle", title: "\(p.name) needs a restart before the next print",
                             body: k.text, at: k.at, alertId: k.id.value, short: "needs a restart",
                             buttons: [B(action: "restart", label: "Restart", style: "primary"), B(action: "dismiss", label: "Dismiss")])]
            }
            var btns = cam
            btns.append(top == nil ? B(action: "dealt_with", label: "Mark as dealt with") : B(action: "clear", label: "Clear"))
            if top != nil { btns.append(B(action: "dealt_with", label: "Mark as dealt with")) }
            return [card(p, kind: "error", severity: "fault", title: "\(p.name) stopped with an error", body: top?.text,
                         at: top?.at, alertId: top?.id.value, short: "stopped with an error", buttons: btns)]
        case .paused:
            let stop = B(action: "stop", label: "Stop", style: "danger", confirm: stopConfirm(p))
            let text = p.pauseReason?.text ?? live.first?.text
            if p.pauseReason?.isRunout == true {
                return [card(p, kind: "paused_runout", severity: "paused", title: "\(p.name) paused: filament ran out",
                             body: ((text ?? "") + bedWords).trimmingCharacters(in: .whitespaces), at: p.pauseReason?.at,
                             short: "paused, filament ran out",
                             buttons: [B(action: "load_filament", label: "Load filament", style: "primary"),
                                       B(action: "resume", label: "Resume"), stop])]
            }
            return [card(p, kind: "paused", severity: "paused", title: "\(p.name) is paused", body: text ?? "Paused, waiting for you.",
                         at: p.pauseReason?.at, short: "paused",
                         buttons: [B(action: "resume", label: "Resume", style: "primary")] + cam + [stop])]
        default:
            var out: [OverviewCard] = []
            for a in live {
                let aid = a.id.value
                if aid.hasPrefix("plate-empty") && p.state == .printing {
                    out.append(card(p, kind: "plate_empty", severity: "check", title: "Nothing seems to be on the plate", body: a.text,
                                    at: a.at, alertId: aid, short: "check needed",
                                    buttons: [B(action: "pause", label: "Pause", style: "primary"),
                                              B(action: "stop", label: "Stop print", style: "danger", confirm: stopConfirm(p))]
                                        + cam + [B(action: "its_fine", label: "It's fine", args: ["alert_id": aid])]))
                } else if aid == "offline" || aid == "driver-error" {
                    continue
                } else {
                    let sev = p.state == .printing ? "check" : "idle"
                    out.append(card(p, kind: "alert", severity: sev, title: a.text, body: nil, at: a.at, alertId: aid,
                                    short: sev == "check" ? "check needed" : "needs you",
                                    buttons: cam + [B(action: "dismiss", label: "Dismiss", args: ["alert_id": aid])]))
                }
            }
            return out.sorted { (severityRank[$0.severity] ?? 9) < (severityRank[$1.severity] ?? 9) }
        }
    }

    static func group(_ p: Printer, _ cards: [OverviewCard]) -> String {
        let real = cards.filter { $0.severity != "info" }
        if real.contains(where: { ["fault", "paused", "lost", "idle"].contains($0.severity) }) { return "needs_you" }
        if !real.isEmpty { return "check_needed" }
        if !p.online { return "off" }
        return p.state.isActiveJob ? "on_track" : "ready"
    }

    static func build(_ printers: [Printer], now: Date, heard: ((Printer) -> Date?)? = nil) -> HubOverview {
        var rows: [HubOverview.Row] = []
        for p in printers {
            let cs = cards(p)
            let rank = cs.map { severityRank[$0.severity] ?? 9 }.min() ?? 9
            rows.append(HubOverview.Row(id: p.id, name: p.name, group: group(p, cs),
                                        heardAt: heard?(p) ?? p.heardAt ?? (p.online ? now : nil),
                                        stale: false, rank: rank, short: cs.first?.short ?? "", cards: cs))
        }
        let counted = rows.filter { $0.group != "off" }
        let off = rows.filter { $0.group == "off" }.map { "\($0.name) is off." }.joined(separator: " ")
        let offLine: String? = off.isEmpty ? nil : off
        let needs = counted.filter(\.needsYou).sorted { $0.rank < $1.rank }
        let verdict: HubOverview.Verdict
        if rows.isEmpty {
            verdict = .init(tone: "empty", headline: "No printers yet", detail: nil, firstPrinter: nil)
        } else if let first = needs.first {
            let head = needs.count == 1 ? "1 needs you: \(first.name) \(first.short)"
                : "\(needs.count) need you: " + needs.prefix(3).map { "\($0.name) \($0.short)" }.joined(separator: ", ")
            let others = counted.count - needs.count
            let fine = others == 0 ? nil : (others == 1 ? "The other one is fine" : "The other \(others) are fine")
            let detail = [fine, offLine].compactMap { $0 }.joined(separator: " ")
            verdict = .init(tone: "needs", headline: head, detail: detail.isEmpty ? nil : detail, firstPrinter: first.id)
        } else if counted.isEmpty {
            verdict = .init(tone: "fine", headline: "Nothing is switched on", detail: offLine, firstPrinter: nil)
        } else {
            let n = counted.count
            let head = n == 1 ? "Your printer is fine" : (n == 2 ? "Both printers are fine" : "All \(n) printers are fine")
            verdict = .init(tone: "fine", headline: head, detail: offLine, firstPrinter: nil)
        }
        let flat = rows.flatMap(\.cards).sorted { (severityRank[$0.severity] ?? 9) < (severityRank[$1.severity] ?? 9) }
        return HubOverview(at: now, verdict: verdict, printers: rows, cards: flat)
    }
}
