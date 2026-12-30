import Foundation

// THE RULES BEHIND THE 15 NOVEMBER REDESIGN, pure so each is a unit test.
// The hub decides WHAT is true (verdict, cards, buttons); these decide only how old it is and what a tap does with it.

/// HOW OLD THE NEWS IS. Counted on the phone from the hub's `heard_at`, so a printer goes "not connecting" by itself if the
/// hub falls silent too (section 2).
enum Freshness: Equatable {
    case fresh      // within 20 s: green dot, "Updated just now"
    case stale      // over 20 s, NOT CONNECTING: the card goes grey, numbers are shown "at 21:41", and the line names it
    case unknown    // never heard

    /// ONE line. The app's own, whatever a hub sends: an older one still says 10 and 30.
    static let limitS: TimeInterval = 20

    /// Age of a printer's news: device now − skew − heard_at, where skew is the phone's clock minus the hub's.
    static func age(heardAt: Date?, now: Date, skew: TimeInterval) -> TimeInterval? {
        guard let heardAt else { return nil }
        return max(0, now.timeIntervalSince(heardAt) - skew)
    }

    static func of(age: TimeInterval?) -> Freshness {
        guard let age else { return .unknown }
        return age <= limitS ? .fresh : .stale
    }

    /// "3 s", "4 min", "2 h": the same words as the hub's `age_words`.
    static func words(_ age: TimeInterval) -> String {
        let s = max(0, Int(age))
        if s < 60 { return "\(s) s" }
        if s < 3600 { return "\(s / 60) min" }
        return "\(s / 3600) h"
    }

    /// "Updated just now" (no counter while it is fine: printers report on their own rhythms, so seconds jumped about),
    /// then "Not connecting · last heard 35 s ago".
    static func updatedLine(_ age: TimeInterval?) -> String {
        guard let age else { return "Not heard from yet" }
        return of(age: age) == .stale ? "Not connecting · last heard \(words(age)) ago" : "Updated just now"
    }

    /// The newest of the two times the hub has given for one printer: its own `heard_at` on the printer (streamed) and the
    /// overview's row. Either may be missing from an older hub.
    static func heardAt(printer: Printer?, row: HubOverview.Row?) -> Date? {
        switch (printer?.heardAt, row?.heardAt) {
        case let (a?, b?): return max(a, b)
        case let (a?, nil): return a
        case let (nil, b?): return b
        default: return nil
        }
    }

    var isStale: Bool { self == .stale }
}

/// THE ONE LINE AT THE TOP OF PRINTERS, as drawn. The hub's words, with the app's own age.
struct VerdictLine: Equatable {
    enum Tone: Equatable { case fine, needs, unknown, offline, empty }
    var tone: Tone
    var headline: String
    var detail: String?
    var freshness: Freshness
    /// "Updated just now" (fine / needs), nil when the line already says who is not connecting.
    var updated: String?
    /// Where a tap goes: the first printer that needs you.
    var firstPrinter: String?

    /// - Parameters:
    ///   - ages: each printer's age AT THE HUB'S NEWEST ANSWER (`OverviewState.ageAtAnswer`), never counting this phone's delay.
    ///   - sinceAnswer: how long ago that answer arrived; only the "last heard" words add it.
    ///   - updating: the answer is over 20 s old and a fresh one is being asked for.
    ///   - unreachable: the hub cannot be reached at all (phone-14).
    ///   - receivedAt: when the answer on screen arrived, for "Showing 21:38".
    static func resolve(_ o: HubOverview, ages: [String: TimeInterval?], unreachable: Bool, receivedAt: Date?,
                        sinceAnswer: TimeInterval = 0, updating: Bool = false,
                        clock: (Date) -> String = Format.clockTime) -> VerdictLine {
        let counted = o.printers.filter { $0.group != "off" }
        if unreachable {
            let showing = receivedAt.map { " Showing \(clock($0))." } ?? ""
            return VerdictLine(tone: .offline, headline: "Can't reach your Mac.\(showing)", detail: "Nothing here is live.",
                               freshness: .stale, updated: nil, firstPrinter: nil)
        }
        // OUR OWN LINK IS BEHIND (just reopened, a dropped stream): the hub's words, and no printer is judged by it.
        if updating {
            let tone: Tone = o.verdict.tone == "needs" ? .needs : (o.verdict.tone == "empty" ? .empty
                : (o.verdict.tone == "unknown" ? .unknown : .fine))
            return VerdictLine(tone: tone, headline: o.verdict.headline, detail: o.verdict.detail, freshness: .unknown,
                               updated: "Updating…", firstPrinter: o.verdict.firstPrinter)
        }
        // NOT CONNECTING: over the 20 s line by this phone's count, or, with no time at all, the hub's own flag.
        let out = counted.filter { row in
            if let age = ages[row.id] ?? nil { return Freshness.of(age: age) == .stale }
            return row.stale
        }
        let up = counted.filter { row in !out.contains { $0.id == row.id } }
        let oldest = counted.compactMap { ages[$0.id] ?? nil }.max()
        let fresh: Freshness = out.isEmpty ? Freshness.of(age: oldest) : .stale
        let updated = out.isEmpty ? Freshness.updatedLine(oldest) : nil
        let offLine = o.printers.filter { $0.group == "off" }.map { "\($0.name) is off." }
        switch o.verdict.tone {
        case "needs":
            // The hub's words, unless a printer is (or was, when the hub answered) not connecting: then this phone's own.
            var detail = o.verdict.detail
            if !out.isEmpty || counted.contains(where: \.stale) {
                let fine = up.filter { !["needs_you", "check_needed", "done"].contains($0.group) }.count
                var parts: [String] = []
                if fine > 0 { parts.append(fine == 1 ? "The other one is fine." : "The other \(fine) are fine.") }
                if !out.isEmpty { parts.append(notConnecting(out) + ".") }
                parts += offLine
                detail = parts.isEmpty ? nil : parts.joined(separator: " ")
            }
            return VerdictLine(tone: .needs, headline: o.verdict.headline, detail: detail, freshness: fresh,
                               updated: updated, firstPrinter: o.verdict.firstPrinter)
        case "empty":
            return VerdictLine(tone: .empty, headline: o.verdict.headline, detail: o.verdict.detail, freshness: .fresh,
                               updated: nil, firstPrinter: nil)
        default:
            // NOT CONNECTING WINS OVER FINE: never say "all fine" about a printer that has not been heard from.
            if !out.isEmpty {
                var parts: [String] = []
                // THREE OR MORE are counted, and named in the smaller line: four long names filled the screen.
                let counts = out.count >= 3 && !up.isEmpty
                if counts { parts.append(listed(out.map { shortName($0.name) }) + ".") }
                // A time only when it is ONE printer's: with several out it was the oldest one's, beside a card saying another.
                if out.count == 1, let age = ages[out[0].id] ?? nil {
                    parts.append("Last heard \(Freshness.words(age + sinceAnswer)) ago.")
                }
                if !up.isEmpty { parts.append("\(listed(up.map { shortName($0.name) })) \(up.count == 1 ? "is" : "are") up to date.") }
                return VerdictLine(tone: .unknown, headline: counted.count == 1 ? "\(out[0].name) isn't connecting"   // the only one: its whole name
                                       : (up.isEmpty ? "None of your printers are connecting"
                                          : (counts ? "\(out.count) printers aren't connecting" : notConnecting(out))),
                                   detail: parts.isEmpty ? nil : parts.joined(separator: " "), freshness: .stale, updated: nil,
                                   firstPrinter: out.first?.id)
            }
            var headline = o.verdict.headline, detail = o.verdict.detail
            if o.verdict.tone == "unknown" {
                // The hub's answer had one out; this phone has heard from it since.
                let n = counted.count
                headline = n == 0 ? "Nothing is switched on"
                    : (n == 1 ? "Your printer is fine" : (n == 2 ? "Both printers are fine" : "All \(n) printers are fine"))
                detail = offLine.isEmpty ? nil : offLine.joined(separator: " ")
            }
            return VerdictLine(tone: .fine, headline: headline, detail: detail, freshness: fresh, updated: updated,
                               firstPrinter: nil)
        }
    }

    /// "SV08 Max", "SV08 Max and A1", "U1, H3C and A1".
    static func listed(_ names: [String]) -> String {
        guard let last = names.last, names.count > 1 else { return names.first ?? "" }
        return names.dropLast().joined(separator: ", ") + " and " + last
    }

    private static func notConnecting(_ rows: [HubOverview.Row]) -> String {
        "\(listed(rows.map { shortName($0.name) })) \(rows.count == 1 ? "isn't" : "aren't") connecting"
    }

    /// "Sovol SV08 Max" -> "SV08 Max": the maker's name is dropped when the model still says which printer it is.
    static func shortName(_ name: String) -> String {
        let makers = ["Sovol ", "Bambu Lab ", "Bambu ", "Snapmaker ", "Prusa ", "Creality ", "Elegoo ", "Anycubic "]
        for m in makers where name.hasPrefix(m) && name.count >= m.count + 2 { return String(name.dropFirst(m.count)) }
        return name
    }
}

/// WHAT EACH HUB BUTTON DOES IN THIS APP. Every action is mapped to a path the app already had (the contract's table); a
/// word this build does not know is HIDDEN, never drawn as a button that does nothing.
enum CardAction: Equatable {
    case pause, resume
    /// Always asks first, naming what is lost.
    case stop
    case loadFilament
    case openCamera
    case skipObject
    /// It's fine / Dismiss: clears that ONE alert on the hub.
    case clearOne(alertId: String?)
    /// Clear: every live alert on that printer.
    case clearAll
    case dealtWith
    /// FIRMWARE_RESTART through the hub's own approval card.
    case restart
    case restartAndReheat
    /// After a heater fault: asks first, then the same approval card (approves it himself).
    case restartAnyway
    case planResume
    case seeError
    case findAgain
    case checkNotifications
    case killSwitchHelp

    static let known: Set<String> = ["pause", "resume", "stop", "load_filament", "open_camera", "skip_object", "its_fine",
                                     "dismiss", "clear", "dealt_with", "restart", "restart_and_reheat", "restart_anyway",
                                     "plan_resume", "see_error", "find_again", "check_notifications", "kill_switch_help",
                                     "dried_it", "done"]

    static func from(_ b: OverviewCard.Button, card: OverviewCard) -> CardAction? {
        switch b.action {
        case "pause": return .pause
        case "resume": return .resume
        case "stop": return .stop
        case "load_filament": return .loadFilament
        case "open_camera": return .openCamera
        case "skip_object": return .skipObject
        case "its_fine", "dismiss": return .clearOne(alertId: b.args?["alert_id"] ?? card.alertId)
        // "I've dried it" on the AMS damp card (wave 3) answers the card's alert through the same door as Dismiss. CONTRACT
        // with the hub: it is the hub's `args.alert_id` on each button that says which one to clear (done vs snoozed); the
        // phone adds no new request.
        case "dried_it", "done": return .clearOne(alertId: b.args?["alert_id"] ?? card.alertId)
        case "clear": return .clearAll
        case "dealt_with": return .dealtWith
        case "restart": return .restart
        case "restart_and_reheat": return .restartAndReheat
        case "restart_anyway": return .restartAnyway
        case "plan_resume": return .planResume
        case "see_error": return .seeError
        case "find_again": return .findAgain
        case "check_notifications": return .checkNotifications
        case "kill_switch_help": return .killSwitchHelp
        default: return nil
        }
    }

    /// The buttons this build can honour, in the hub's order. Unknown words are dropped.
    static func drawable(_ card: OverviewCard) -> [(OverviewCard.Button, CardAction)] {
        card.buttons.compactMap { b in from(b, card: card).map { (b, $0) } }
    }

    /// The buttons that WORK on this printer (robustness, principle 3: every button must actually work). A printer that reports
    /// its capabilities and lacks the one a button needs (a Bambu with no "stop" route, say) does not get that button; the
    /// card's words carry the real way out. A printer that reports NO capabilities (not loaded yet) filters nothing, so a
    /// half-loaded printer never loses its buttons. Also: a print paused with BOTH heaters off is not simply resumable, so
    /// "Check before resuming" leads and Resume steps back (`PauseWords.allCold`). Pure.
    static func drawable(_ card: OverviewCard, printer: Printer?, beneathPrintingCard: Bool = false) -> [(OverviewCard.Button, CardAction)] {
        var out = drawable(card)
        guard let printer else { return out }
        if !printer.capabilities.isEmpty {
            out = out.filter { _, a in
                switch a {
                case .pause: return printer.can("pause")
                case .resume: return printer.can("resume")
                case .stop: return printer.can("stop")
                case .skipObject: return printer.can("skip_objects")
                default: return true
                }
            }
        }
        if printer.state == .paused, printer.job?.paused?.allCold == true,
           out.contains(where: { if case .resume = $0.1 { return true }; return false }) {
            if let i = out.firstIndex(where: { if case .planResume = $0.1 { return true }; return false }) {
                var b = out[i].0; b.style = "primary"; out[i].0 = b
            } else {
                let b = OverviewCard.Button(action: "plan_resume", label: "Check before resuming", style: "primary")
                out.insert((b, .planResume), at: 0)
            }
            out = out.map { b, a in
                if case .resume = a, b.style == "primary" { var n = b; n.style = "normal"; return (n, a) }
                return (b, a)
            }
        }
        // A "check needed" card (the plate looks empty, say) keeps its Pause and Stop even under the printing card: the user's call was
        // that the warning itself carries them (user.safe.empty-plate-pause-stop). The polish meant to stop Resume / Stop being said
        // twice, and took the check card's Pause and Stop with it (found by the UX sweep).
        if beneathPrintingCard, card.severity != "check" {
            // The printing card just above carries the print's own Pause / Resume / Stop: not said twice (polish).
            out = out.filter { _, a in
                switch a {
                case .pause, .resume, .stop: return false
                default: return true
                }
            }
        }
        return out
    }

    /// True for a button that must ask "are you sure" before acting, whatever the hub sent: Stop always does
    /// (section 4), and anything the hub gave a `confirm` for.
    static func asksFirst(_ b: OverviewCard.Button, _ a: CardAction) -> Bool {
        if case .stop = a { return true }
        if case .restartAnyway = a { return true }
        return b.confirm != nil
    }

    /// The printer command a button sends, if it sends one. Restarts are G-code through the hub's own approval card.
    var command: (action: String, args: [String: JSONValue])? {
        switch self {
        case .pause: return ("pause", [:])
        case .resume: return ("resume", [:])
        case .stop: return ("stop", [:])
        case .restart, .restartAndReheat, .restartAnyway: return ("gcode", ["line": .string("FIRMWARE_RESTART")])
        default: return nil
        }
    }

    /// Why a hub card is the right thing to draw: the overview is there and not from a hub too old to send it.
    static let killSwitchHelpText = "The kill switch is turned off on the Mac the hub runs on, by deleting the files "
        + "kill_switch_printerpilot and kill_switch in the .claude folder in your home folder. It is yours to switch, so the app never does it."
}

/// A TAP ALWAYS ENDS AS ONE OF THREE (section 2): Done, Refused or Can't tell. Plus the fourth thing a tap can be, which is
/// not a tap at all: the hub cannot be reached, so nothing was sent.
enum SendEnding: Equatable {
    case sending(verb: String)
    /// "Paused. The printer confirmed at 21:42:33."
    case done(String)
    /// "Not paused. The printer refused." + its reason. Nothing changed.
    case refused(title: String, reason: String)
    /// No answer in 10 s. Open camera · Ask the printer again (which re-reads, never resends).
    case cantTell(String)
    /// "Not connected. Pause was not sent."
    case notConnected(String)

    static let answerWithin: TimeInterval = 10

    /// The state a command is confirmed by. Stop is confirmed by the print having ended.
    static func confirmed(action: String, state: PrinterState) -> Bool {
        switch action {
        case "pause": return state == .paused
        case "resume": return state == .printing
        case "stop": return !state.isActiveJob
        default: return true
        }
    }

    static func pastTense(_ action: String) -> String {
        switch action {
        case "pause": return "Paused"
        case "resume": return "Resumed"
        case "stop": return "Stopped"
        default: return "Done"
        }
    }

    static func participle(_ action: String) -> String {
        switch action {
        case "pause": return "paused"
        case "resume": return "resumed"
        case "stop": return "stopped"
        default: return "done"
        }
    }

    static func verb(_ action: String) -> String {
        switch action {
        case "pause": return "Pause"
        case "resume": return "Resume"
        case "stop": return "Stop"
        case "light": return "Light"
        default: return "That"
        }
    }

    static func done(_ action: String, at: Date) -> SendEnding {
        .done("\(pastTense(action)). The printer confirmed at \(Format.clockSeconds(at)).")
    }

    static func refused(_ action: String, reason: String) -> SendEnding {
        .refused(title: "Not \(participle(action)). The printer refused.", reason: reason + (reason.hasSuffix(".") ? "" : ".") + " Nothing changed.")
    }

    /// The hub's generic refusal ("The printer would not do that right now.") said for a RESUME in a run-out pause means the
    /// sensor still reads empty (maker test). An older hub says only the generic sentence, so the phone says why.
    static let genericRefusal = "The printer would not do that right now."
    static func plainReason(_ action: String, _ reason: String, printer: Printer?) -> String {
        guard action == "resume", reason.hasPrefix(genericRefusal.dropLast()),
              let p = printer, p.state == .paused, p.pauseReason?.isRunout == true else { return reason }
        return "\(p.name) still reads no filament. Load filament, then press Resume again"
    }

    static func cantTellFor(_ action: String) -> SendEnding {
        .cantTell("Can't tell if it \(participle(action)). No answer in \(Int(answerWithin)) s.")
    }

    static func notConnectedFor(_ action: String) -> SendEnding {
        .notConnected("Not connected. \(verb(action)) was not sent.")
    }

    var isSending: Bool { if case .sending = self { return true } else { return false } }
}

/// LOCKED WHILE PRINTING, UNLOCK LETS ONE COMMAND THROUGH ONCE (phone-21, section 4). It re-locks straight after that one
/// command is used, or 15 minutes after it was unlocked if it is not used. It never bypasses the hub: the command still goes
/// through the ordinary path, which may still show the hub's own approval card.
struct UnlockOnce: Equatable {
    enum Command: String, CaseIterable, Identifiable {
        case homeAll, raiseHead, extrude, restart
        var id: String { rawValue }
        var title: String {
            switch self {
            case .homeAll: return "Home all axes"
            case .raiseHead: return "Raise the head 10 mm"
            case .extrude: return "Extrude 5 mm"
            case .restart: return "Restart the printer"
            }
        }
        var risk: String {
            switch self {
            case .homeAll: return "Moves the head across the part"
            case .raiseHead: return "Leaves a mark where it lifts off"
            case .extrude: return "Leaves a blob on the part"
            case .restart: return "Ends this print"
            }
        }
        /// The EXISTING command each one is (the same requests as the Movement, Extrusion and restart buttons).
        var request: (action: String, args: [String: JSONValue]) {
            switch self {
            case .homeAll: return ("home", ["axes": .string("ALL")])
            case .raiseHead: return ("jog", ["axis": .string("Z"), "distance": .number(10)])
            case .extrude: return ("extrude", ["length": .number(5), "speed": .number(5)])
            case .restart: return ("gcode", ["line": .string("FIRMWARE_RESTART")])
            }
        }
    }

    static let window: TimeInterval = 15 * 60

    private(set) var unlocked: Command?
    private(set) var unlockedAt: Date?

    mutating func unlock(_ c: Command, at now: Date) { unlocked = c; unlockedAt = now }

    /// Is `c` let through right now?
    func allows(_ c: Command, now: Date) -> Bool {
        guard unlocked == c, let at = unlockedAt else { return false }
        return now.timeIntervalSince(at) < Self.window
    }

    /// Takes the one pass. Returns true exactly once per unlock; it locks again whatever the answer.
    mutating func consume(_ c: Command, now: Date) -> Bool {
        let ok = allows(c, now: now)
        if ok || (unlockedAt.map { now.timeIntervalSince($0) >= Self.window } ?? false) { relock() }
        return ok
    }

    mutating func expireIfDue(now: Date) {
        if let at = unlockedAt, now.timeIntervalSince(at) >= Self.window { relock() }
    }

    mutating func relock() { unlocked = nil; unlockedAt = nil }

    /// "This lets through one “Raise the head 10 mm”, on this printer, once."
    static func promise(_ c: Command) -> String { "This lets through one “\(c.title)”, on this printer, once." }
}

/// THE BED IS NEVER UNDER 50° WHILE A PRINT IS RUNNING OR PAUSED. No unlock for it. Off
/// (0) is always allowed, behind a confirm that names the cost; anything is allowed once the printer is idle.
enum BedGuard {
    static let floor: Double = 50

    enum Verdict: Equatable { case allowed, offAsksFirst, refused(String) }

    static func check(target: Double, state: PrinterState) -> Verdict {
        guard state.isActiveJob else { return .allowed }
        if target <= 0 { return .offAsksFirst }
        if target < floor { return .refused("The bed can't go under 50° while it prints. Pick 50° or more, or Off.") }
        return .allowed
    }

    /// The lowest value the bed control offers mid-print (it stops at 50, with Off as a separate button).
    static func minimum(state: PrinterState) -> Double { state.isActiveJob ? floor : 0 }
}

/// WHAT A STOP CONFIRM SAYS WAS LOST. The hub's words when it sent them; otherwise worked out from the print.
enum StopWords {
    static func lost(_ p: Printer?) -> String? {
        guard let s = p?.job?.elapsedS, s >= 60 else { return nil }
        let m = Int(s / 60)
        return m >= 60 ? "\(m / 60) h \(m % 60) m" : "\(m) min"
    }

    static func body(_ p: Printer?) -> String {
        if let lost = lost(p) { return "You lose \(lost) of printing. A stopped print cannot be carried on." }
        return "A stopped print cannot be carried on."
    }

    static func notSure(_ p: Printer?) -> String {
        if let t = p?.temps?.bed?.target, t >= 50 { return "Not sure? Pause keeps the bed at \(Int(t))° while you look." }
        return "Not sure? Pause it while you look."
    }
}

/// WHICH CARD A PRINTER GETS ON THE HOME SCREEN. "One card per printer: the printer that needs you IS its needs-you card." But
/// an `info` card (notifications not arriving) is not something the printer needs from you, and the hub does not count it as
/// needing you either (`overview.group_of` ignores info). Found by the UX sweep: on a hub that cannot push, pausing then
/// resuming a print raised "Print notifications are not reaching your phone" on that printer, and from then on its printing
/// card (camera, percent, time left, Pause / Stop / Light) was replaced by that notice. A printing printer keeps its printing
/// card; the notice stays in Alerts, and an idle printer still shows it as before.
///
/// ROBUSTNESS, principle 1: *A problem sits BESIDE the print, never in place of it.* A recorder or camera fault replaced the
/// whole H3C printing card, hiding its progress and finish time for a day. While a printer prints or is paused, EVERY card
/// about it is drawn as a strip under the printing card (the hub says `placement: "beside"`; an older hub does not say, and
/// the answer is the same). An idle, done or broken printer still shows its card in place of its row.
enum HomeCardChoice {
    static func overviewCardReplacesPrinter(severity: String, printing: Bool) -> Bool {
        !printing
    }

    /// The same answer for a whole card, honouring the hub's own `placement` when it says "replace" for a non-printing printer.
    static func replacesPrinter(_ card: OverviewCard, printing: Bool) -> Bool {
        overviewCardReplacesPrinter(severity: card.severity, printing: printing)
    }
}

/// THE PICTURE AND THE TAP OF A CARD (wave 3). Pure, so each is a unit test.
///
/// * A card from a push that carried a picture (`picture_url`, the frame frozen at the event) shows it as a 56 pt thumbnail
///   beside its words, which opens full size. Beside, never instead: the printing card above it is untouched.
/// * The two new strips are about reels, so tapping their words opens the printer's Filament section rather than the top of
///   its page: `ams_damp` ("AMS 1 is getting damp (46%)") and `reel_runs_out` ("Head 2 runs out at about 74%"). Both sit
///   beside the print like every other card while it prints (`HomeCardChoice`), and keep their Dismiss.
enum NoticeCardRules {
    static let thumbnailSide: Double = 56
    static let reelKinds: Set<String> = ["ams_damp", "reel_runs_out"]

    /// The picture to draw, or nil. An empty string from the hub is no picture.
    static func picture(_ card: OverviewCard) -> String? {
        guard let u = card.pictureUrl?.trimmingCharacters(in: .whitespaces), !u.isEmpty else { return nil }
        return u
    }

    static func picture(_ item: AlertFeedItem) -> String? {
        guard !item.recovered, let u = item.pictureUrl?.trimmingCharacters(in: .whitespaces), !u.isEmpty else { return nil }
        return u
    }

    /// Where a tap on the card's words goes, when it is not the top of the printer's page.
    static func opens(_ card: OverviewCard) -> PrinterSection? {
        reelKinds.contains(card.kind) ? .filament : nil
    }

    /// The thumbnail's spoken name: what the picture is of, never "image".
    static func pictureLabel(printerName: String?) -> String {
        let who = printerName.flatMap { $0.isEmpty ? nil : $0 } ?? "the printer"
        return "Picture of \(who) when this happened. Double-tap to open it full size."
    }
}

/// WORDS ABOUT A PAUSED PRINT, from `job.paused` (robustness). Pure.
enum PauseWords {
    /// Both heaters are OFF, as the hub says. An unknown heater is never "cold".
    static func allCold(_ p: Printer) -> Bool { p.state == .paused && p.job?.paused?.allCold == true }

    /// "nozzle cold, bed off" / "nozzle hot, bed hot" / "nozzle cold" / nil when the hub said nothing about either.
    static func heaters(_ pause: Printer.JobPause) -> String? {
        var parts: [String] = []
        if let n = pause.nozzleHot { parts.append(n ? "nozzle hot" : "nozzle cold") }
        if let b = pause.bedHot { parts.append(b ? "bed hot" : "bed off") }
        return parts.isEmpty ? nil : parts.joined(separator: ", ")
    }

    /// "Paused 3 h · nozzle cold, bed off". Nil when the hub sent no `job.paused`. The time is dropped when `since` is unknown.
    static func line(_ p: Printer, now: Date = Date(), skew: TimeInterval = 0) -> String? {
        guard p.state == .paused, let pause = p.job?.paused else { return nil }
        var head = "Paused"
        if let since = pause.since, let age = Freshness.age(heardAt: since, now: now, skew: skew), age >= 60 {
            head += " \(Freshness.words(age))"
        }
        return [head, heaters(pause)].compactMap { $0 }.joined(separator: " · ")
    }

    /// THE REASON, SAID ONCE (polish): the pause reason under the "Paused 3 h" line, or nil when a hub card for the same printer
    /// (the strip beside the print, or the needs-you card) already says it. "Says it" is: its title or body is the reason's words,
    /// or the reason's words are inside it, ignoring case and end punctuation. A card that only says "Paused, waiting for you."
    /// does not carry the reason, so the line stays. Pure.
    static func reasonNotRepeated(_ pause: Printer.JobPause?, cardTexts: [String?]) -> String? {
        guard let reason = reason(pause) else { return nil }
        func norm(_ t: String) -> String {
            t.lowercased().trimmingCharacters(in: CharacterSet.alphanumerics.inverted)
        }
        let r = norm(reason)
        guard !r.isEmpty else { return nil }
        for t in cardTexts.compactMap({ $0 }).map(norm) where t.count >= 12 {
            if t.contains(r) || r.contains(t) { return nil }
        }
        return reason
    }

    /// WHY, in the hub's words for the lock screen and the widget, which have no room for a finish time that is not coming:
    /// "Paused: colour change" / the hub's own text. Nil when the hub said nothing.
    static func reason(_ pause: Printer.JobPause?) -> String? {
        guard let pause else { return nil }
        if let t = pause.text, !t.isEmpty { return t }
        switch pause.kind {
        case "colour_change": return "Paused for a colour change"
        case "runout": return "Paused: out of filament"
        case "user": return "Paused by you"
        case "error": return "Paused: the printer reported a problem"
        case "door": return "Paused: door open"
        default: return nil
        }
    }
}

/// THE NEXT PLANNED PAUSE (a colour change), from `job.next_pause`, in ONE sentence for the printer page, the printing card,
/// the Lock Screen and the widget. The hub's own `text` wins (it names the range and the basis); otherwise it is built from the
/// time. Nil when there is none, or when the time has already gone by (the pause is happening, or the forecast is stale).
enum NextPauseWords {
    static func line(_ pause: Printer.NextPause?, now: Date = Date(), calendar: Calendar = .current) -> String? {
        guard let pause else { return nil }
        if let at = pause.at, at < now.addingTimeInterval(-120) { return nil }
        if let t = pause.text, !t.isEmpty { return t }
        guard let at = pause.at else { return nil }
        let label = (pause.label?.isEmpty == false ? pause.label! : "Pause")
        let when = calendar.isDate(at, inSameDayAs: now) ? Format.clockTime(at) : Format.weekdayTime(at, calendar: calendar)
        return "\(label) at about \(when)"
    }

    /// The short form for a tight slot: "Colour change ~22:30".
    static func short(_ pause: Printer.NextPause?, now: Date = Date(), calendar: Calendar = .current) -> String? {
        guard let pause, let at = pause.at, at >= now.addingTimeInterval(-120) else { return nil }
        let label = (pause.label?.isEmpty == false ? pause.label! : "Pause")
        let when = calendar.isDate(at, inSameDayAs: now) ? Format.clockTime(at) : Format.weekdayTime(at, calendar: calendar)
        return "\(label) ~\(when)"
    }
}

/// DONE, TAKE IT OFF (robustness). A finished print whose part is still on the plate is not "Ready": the next print would land
/// on it. The hub's group says `done`; the plate says `occupied`.
enum DoneState {
    static func isDone(_ p: Printer, row: HubOverview.Row?) -> Bool {
        if p.state.isActiveJob || p.isOffline { return false }
        if row?.isDone == true { return true }
        return p.plate?.isOccupied == true && p.state.isIdle
    }

    /// "Take the part off, then tap Plate cleared."
    static let instruction = "Take the part off, then tap Plate cleared."

    static func line(_ p: Printer, now: Date = Date()) -> String {
        let what = p.job.map { PrintName.of($0).title } ?? p.plate?.file ?? "the print"
        var s = "Done: \(what)"
        if let ended = p.job?.endedAt ?? p.lastPrint?.endedAt, now.timeIntervalSince(ended) >= 60 {
            s += " · finished \(Freshness.words(now.timeIntervalSince(ended))) ago"
        }
        return s
    }

    static func notUpdatedWords(_ error: Error) -> String {
        if let e = error as? HubError, case .notFound = e { return "Your Mac needs updating before it can do this. Nothing changed." }
        return "Could not tell your Mac. Nothing changed. Try again."
    }
}

/// THE MATERIAL WORDS UNDER A PRINTING CARD'S NAME (robustness). It read "pla PLA" (the name lower-cased, then the type, both
/// from one reel) and told nothing on a multi-colour print. Now: one colour says the reel once, several say how many. Pure.
enum PrintSubtitle {
    /// "Generic PLA", "PLA", "3 colours", or nil when nothing is known.
    static func material(_ p: Printer) -> String? {
        let used = usedMaterials(p)
        let colours = Set(used.compactMap { $0.colourHex?.lowercased() })
        let count = max(colours.count, used.isEmpty ? (p.job?.toolsUsed?.count ?? 0) : 0)
        if count >= 2 { return "\(count) colours" }
        guard let mat = used.first ?? p.materials.first(where: { $0.active }) ?? p.materials.first else { return nil }
        return reel(mat)
    }

    /// The reels the print uses: those on a tool the job names; else the one that is active.
    static func usedMaterials(_ p: Printer) -> [Printer.Material] {
        guard let tools = p.job?.toolsUsed, tools.count >= 1 else { return [] }
        let set = Set(tools)
        let m = p.materials.filter { $0.tool.map(set.contains) ?? false }
        return m
    }

    /// One reel in words, once: the name when it already carries the type ("Generic PLA"), else the type, else the name.
    static func reel(_ m: Printer.Material) -> String? {
        let name = m.name?.trimmingCharacters(in: .whitespaces).nilIfEmpty
        let type = m.type?.trimmingCharacters(in: .whitespaces).nilIfEmpty
        switch (name, type) {
        case let (n?, t?):
            return n.lowercased().contains(t.lowercased()) ? n : "\(n) \(t)"
        case let (n?, nil): return n
        case let (nil, t?): return t
        default: return nil
        }
    }
}

private extension String {
    var nilIfEmpty: String? { isEmpty ? nil : self }
}

/// The print's STAGE in words ("Heating the bed", "Paused: filament ran out"), for the stat where "Printing 0%" used to sit
/// while a Bambu heated and levelled. Shown only when it says something the layer count does not: the very start of a print,
/// or a pause. Nil from a hub that does not send `job.stage`. Pure.
enum PrintCardStage {
    static func words(_ job: Printer.Job, state: PrinterState) -> String? {
        guard let s = job.stage?.trimmingCharacters(in: .whitespaces), !s.isEmpty else { return nil }
        // A stage that only says "Paused: ..." repeats the badge, the pause line and the strip, and is cut off in a stat column.
        if state == .paused { return s.lowercased().hasPrefix("paused") ? nil : s }
        if state == .printing, job.progress < 0.01, (job.layer ?? 0) <= 1 { return s }
        return nil
    }
}

/// THE TWO FINISH FIGURES, ONE SOURCE FOR EVERY SCREEN (robustness, principle 2). The home card and the printer's page each
/// worked these out on their own; they now share this, so "left" and "finishes" cannot disagree between screens, and a finish
/// time the hub says it cannot trust (`finish_confidence: "unknown"`) is drawn as a dash and "working it out" on both.
enum PrintFigures {
    struct Finish: Equatable {
        var left: String
        var finishes: String
        var unknown: Bool
        /// Two or more days off: the words are too long to sit in the row, so they get their own line (`columns`).
        var later: Bool = false
    }

    /// The finish as a figure in the row, or as a line of its own under it, never both. `greyed`: the printer is not
    /// connecting, so the time is only what it would be if the print were still going.
    static func columns(_ f: Finish, greyed: Bool) -> (column: (value: String, label: String)?, line: String?) {
        if f.later && !f.unknown {
            return (nil, "Finishes \(f.finishes)" + (greyed ? ", if still going" : ""))
        }
        return ((f.finishes, greyed ? "if still going" : (f.unknown ? "working it out" : "finishes")), nil)
    }

    static func finish(_ job: Printer.Job?, now: Date = Date(), calendar: Calendar = .current) -> Finish {
        guard let job else { return Finish(left: "–", finishes: "–", unknown: false) }
        if job.finishConfidence == "unknown" { return Finish(left: "–", finishes: "–", unknown: true) }
        let left = job.remainingS.map { hm($0) } ?? (job.etaAt.map { hm($0.timeIntervalSince(now)) } ?? "–")
        let finishes = job.etaAt.map {
            FinishWords.text($0, now: now, calendar: calendar) ?? Format.clock($0, calendar: calendar)
        } ?? "–"
        let later = job.etaAt.map { FinishWords.isLaterDay($0, now: now, calendar: calendar) } ?? false
        return Finish(left: left, finishes: finishes, unknown: false, later: later)
    }

    static func hm(_ s: TimeInterval) -> String {
        let m = max(0, Int(s / 60))
        return m >= 60 ? "\(m / 60) h \(m % 60) m" : "\(m) m"
    }
}
