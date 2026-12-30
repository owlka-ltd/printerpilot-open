// THE PORTABLE HALF OF THE DATA LAYER: Foundation only, no ActivityKit, no SwiftUI, no UIKit.
//
// WHY THE SPLIT IS NOT COSMETIC. ActivityKit DOES NOT EXIST ON watchOS -- `import ActivityKit`
// against the watchOS SDK fails with "no such module", measured, not assumed. So every type a
// watch complication would need has to live apart from `PrintActivityAttributes`, or the
// complication cannot compile and "the watch is a small addition" is a claim rather than a fact.
//
// Everything in this file compiles on iOS, watchOS and in a widget extension. `PrintBoard.swift`
// is the same. Between them they are the whole of "what is printing, how far through, and when
// will it be done", and they are what all four surfaces read.
import Foundation

/// HOW MUCH THE FINISH TIME IS WORTH. Carried on the wire into the Live Activity so the lock
/// screen never has to guess, and so it cannot print a confident clock time from a bad estimate.
///
/// The user has already caught an ETA in the past once (the U1 showed a finish time eleven minutes ago at
/// 0.5 % done). The hub's fix for that is on an unmerged branch (`eta/blend-the-sources`,
/// `hub/printerpilot_hub/analytics.py:259-260`), so the app refuses it on its own in `EtaInfo.printEta`.
enum PrintEtaQuality: String, Codable, Hashable, Sendable {
    /// A finish time the app stands behind.
    case exact
    /// The same finish time, marked as a rough one. Deliberately still a single clock time and not a span:
    /// the app's own screens show the time plus a "Rough guess" chip (wording the user settled), and a lock
    /// screen reading "done 21:25-21:55" beside an app reading "ETA 21:40" would look like two different
    /// answers. Same instant everywhere, different chrome.
    case rough
    /// No finish time worth showing. NO NUMBER IS CARRIED AT ALL, so no renderer can leak one.
    case estimating
    /// Past the estimate with the print nearly done. Truthful without a number.
    case finishing
}

/// A finish time and what it is worth. Produced in ONE place — `EtaInfo.printEta(job:now:)`,
/// which is built on `EtaInfo.resolve`, the same function the printer's page and the printer list
/// already use. That is deliberate: a Live Activity whose number disagrees with the app's is the
/// exact failure a competitor already ships and admits to.
struct PrintEta: Codable, Hashable, Sendable {
    var quality: PrintEtaQuality
    /// `nil` for `.estimating` and `.finishing`.
    var at: Date?

    static let unknown = PrintEta(quality: .estimating, at: nil)
}

/// ONE RUNNING PRINT. The unit of everything: a per-print Live Activity carries one of these, a
/// fleet tile carries several, and a home-screen widget or a watch complication would read the
/// same struct. Nothing in it is specific to a lock screen.
struct PrintSnapshot: Codable, Hashable, Identifiable, Sendable {
    var printerId: String
    var printerName: String
    /// `Printer.colour`, e.g. "#F28C2E". Empty when the hub gave none.
    var colourHex: String
    var fileName: String
    /// 0...1.
    var progress: Double
    var layer: Int?
    var totalLayers: Int?
    var eta: PrintEta
    /// "Printing", "Paused" — the printer's own word for what it is doing.
    var stateLabel: String
    /// Set on the last update, when the print has ended. The card then shows this and nothing
    /// else: a progress bar on a finished print is a lie that lingers on the lock screen.
    var outcome: PrintActivityOutcome?
    /// Why a PAUSED print is stopped, in a few words ("Paused for a colour change · nozzle cold, bed off"). Absent from a hub that
    /// does not send `job.paused` and from an older push; a paused print then shows what it always did.
    var pauseNote: String? = nil
    /// The next planned pause, short ("Colour change ~22:30"), from `job.next_pause`. Absent when there is none.
    var nextPauseNote: String? = nil

    var id: String { printerId }
    var paused: Bool { stateLabel == PrinterStateLabel.paused }

    /// IS THIS PRINT BEHIND BECAUSE SOMETHING WENT WRONG, rather than merely slow?
    ///
    /// A print that is late because it stopped must not read the same as a print that is late because it is
    /// going slowly. The glanceable surfaces answer that with AMBER, and this is the predicate that turns it on
    /// — so there is one definition of "wants you" and the Island, the lock screen and the widget cannot
    /// disagree about it.
    ///
    /// WHAT COUNTS: paused (the printer has stopped and is waiting for a person — a filament runout left the
    /// user's U1 dead for 3.3 hours and nothing told him), failed, and lost track.
    ///
    /// WHAT DOES NOT, DELIBERATELY: a rough or absent finish time. "We are not sure when this ends"
    /// is slow or unknown, not broken, and amber on every un-estimated print is amber that means
    /// nothing. Nor does `.finished` or `.cancelled`: a finish is good news and a cancellation is
    /// something the customer did on purpose.
    var needsAttention: Bool {
        if let outcome { return outcome == .failed || outcome == .lostTrack }
        return paused
    }
}

/// The one string the app and the extension both compare against, rather than each spelling
/// "Paused" for themselves.
enum PrinterStateLabel {
    static let paused = "Paused"
}

/// How a print ended, in words a customer reads rather than a state machine's name.
enum PrintActivityOutcome: String, Codable, Hashable, Sendable {
    case finished
    case failed
    case cancelled
    /// The app stopped watching (the printer went offline, or it was unpaired) without seeing an end.
    case lostTrack

    var headline: String {
        switch self {
        case .finished: return "Finished"
        case .failed: return "Failed"
        case .cancelled: return "Cancelled"
        case .lostTrack: return "Lost track"
        }
    }

    var detail: String {
        switch self {
        case .finished: return "Take the plate off when you are ready."
        case .failed: return "Open the printer to see what happened."
        case .cancelled: return "Clear the plate before the next print."
        case .lostTrack: return "The printer stopped answering. Open PrinterPilot to check."
        }
    }
}

/// WHEN A PRINT OR A QUEUE WILL FINISH, IN WORDS, for every screen. A bare clock time for a finish two days off reads as
/// tonight, so the day is judged by CALENDAR DAY in the viewer's time zone, never by hours:
///
/// * today: "21:38"
/// * the next day: "21:38 +1"
/// * any later day: "Thursday 31st at 21:38", or "Thu 31st 21:38" where there is truly no room (`tight`)
///
/// Nil for a day already gone: each screen keeps its own wording for that. The same table of cases
/// (`tests/fixtures/finish_time_cases.json`) holds the TypeScript, Rust and Python versions to the same words.
enum FinishWords {
    private static let weekdays = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]

    /// Gregorian in the caller's zone, so a device set to another calendar cannot change the day number.
    private static func gregorian(_ calendar: Calendar) -> Calendar {
        var c = Calendar(identifier: .gregorian)
        c.timeZone = calendar.timeZone
        return c
    }

    /// Whole calendar days from `now`'s day to `at`'s day. Negative for a day already gone.
    static func daysAhead(_ at: Date, now: Date, calendar: Calendar = .current) -> Int {
        let c = gregorian(calendar)
        return c.dateComponents([.day], from: c.startOfDay(for: now), to: c.startOfDay(for: at)).day ?? 0
    }

    /// The long form applies: too wide to be one of a row of figures.
    static func isLaterDay(_ at: Date, now: Date, calendar: Calendar = .current) -> Bool {
        daysAhead(at, now: now, calendar: calendar) >= 2
    }

    static func ordinal(_ day: Int) -> String {
        if (11...13).contains(day % 100) { return "\(day)th" }
        switch day % 10 {
        case 1: return "\(day)st"
        case 2: return "\(day)nd"
        case 3: return "\(day)rd"
        default: return "\(day)th"
        }
    }

    static func text(_ at: Date, now: Date, calendar: Calendar = .current, tight: Bool = false) -> String? {
        let ahead = daysAhead(at, now: now, calendar: calendar)
        guard ahead >= 0 else { return nil }
        let p = gregorian(calendar).dateComponents([.weekday, .day, .hour, .minute], from: at)
        let time = String(format: "%02d:%02d", p.hour ?? 0, p.minute ?? 0)
        if ahead == 0 { return time }
        if ahead == 1 { return time + " +1" }
        let name = weekdays[((p.weekday ?? 1) - 1) % 7]
        let day = ordinal(p.day ?? 1)
        return tight ? "\(name.prefix(3)) \(day) \(time)" : "\(name) \(day) at \(time)"
    }

    /// The long words in the tight form, for a line that cannot wrap: "Thursday 31st at 21:38" to "Thu 31st 21:38".
    /// Every other wording comes back unchanged.
    static func tightened(_ words: String) -> String {
        guard let day = weekdays.first(where: { words.hasPrefix($0 + " ") }), words.contains(" at ") else { return words }
        return "\(day.prefix(3))\(words.dropFirst(day.count))".replacingOccurrences(of: " at ", with: " ")
    }

    /// What VoiceOver says: "plus one" means nothing read aloud.
    static func spoken(_ words: String) -> String {
        words.hasSuffix(" +1") ? String(words.dropLast(3)) + " tomorrow" : words
    }
}

/// The words on the lock screen. In the shared file so the phrasing cannot drift between the
/// app's own screens and the Live Activity.
enum PrintActivityText {
    static func clock(_ d: Date, calendar: Calendar = .current) -> String {
        let f = DateFormatter()
        f.calendar = calendar
        f.timeZone = calendar.timeZone
        f.dateFormat = "HH:mm"
        return f.string(from: d)
    }

    static func weekday(_ d: Date, calendar: Calendar = .current) -> String {
        let f = DateFormatter()
        f.calendar = calendar
        f.timeZone = calendar.timeZone
        f.locale = Locale(identifier: "en_GB")
        f.dateFormat = "EEE"
        return f.string(from: d)
    }

    /// "21:40", "04:04 +1", "Thu 31st 04:04", or nil when there is no number to show. These are the lock screen,
    /// the Island and the widgets, where there is no room for the long form (`FinishWords`).
    ///
    /// The day is NOT optional dressing: "done 04:04" on a fourteen-hour print reads as four
    /// o'clock this morning, which has already gone.
    static func stamp(_ eta: PrintEta, now: Date = Date(), calendar: Calendar = .current) -> String? {
        guard let at = eta.at else { return nil }
        return FinishWords.text(at, now: now, calendar: calendar, tight: true)
            ?? weekday(at, calendar: calendar) + " " + clock(at, calendar: calendar)
    }

    /// "done 21:40", "done 04:04 +1", "estimating", "finishing". Always a TIME OF DAY, never a duration.
    static func eta(_ eta: PrintEta, now: Date = Date(), calendar: Calendar = .current) -> String {
        switch eta.quality {
        case .finishing: return "finishing"
        case .estimating: return "estimating"
        case .exact, .rough:
            guard let s = stamp(eta, now: now, calendar: calendar) else { return "estimating" }
            return "done " + s
        }
    }

    /// The finish time for a COMPACT lock-screen row: "23:29", "~09:16 +1", "finishing",
    /// "estimating". A compact row sits beside prints that end on different days, so the day is kept:
    /// "~09:16" on a print ending tomorrow reads as this morning. The tilde is the rough-estimate mark,
    /// as on the Island, where there is no room for the words "Rough estimate".
    static func etaRow(_ eta: PrintEta, now: Date = Date(), calendar: Calendar = .current) -> String {
        switch eta.quality {
        case .finishing: return "finishing"
        case .estimating: return "estimating"
        case .exact, .rough:
            guard let s = stamp(eta, now: now, calendar: calendar) else { return "estimating" }
            return eta.quality == .rough ? "~" + s : s
        }
    }

    /// `etaRow` for the narrowest slots: "--:--" rather than the word "estimating", and a day already gone keeps
    /// the bare clock time.
    static func etaCompact(_ eta: PrintEta, now: Date = Date(), calendar: Calendar = .current) -> String {
        switch eta.quality {
        case .finishing: return "finishing"
        case .estimating: return "--:--"
        case .exact, .rough:
            guard let at = eta.at else { return "--:--" }
            let words = FinishWords.text(at, now: now, calendar: calendar, tight: true) ?? clock(at, calendar: calendar)
            return eta.quality == .rough ? "~" + words : words
        }
    }

    /// `etaCompact`, shaped for the one slot that has a hard width: the Dynamic Island's compact
    /// trailing region (`PrintIslandMetrics.compactWidth`, 44 pt).
    ///
    /// ONE WORD DIFFERS AND IT IS NOT DRIFT. "finishing" measures 47 pt at the Island's fixed type
    /// size, so "soon" says the same thing in half the width. And a finish on another day is TWO
    /// SHORT LINES, because one line does not fit and the day must not be the part that is lost:
    /// "21:40" over "+1", or "Thu 31st" over "21:40".
    static func etaIsland(_ eta: PrintEta, now: Date = Date(), calendar: Calendar = .current) -> String {
        if eta.quality == .finishing { return "soon" }
        let words = etaCompact(eta, now: now, calendar: calendar)
        guard eta.quality != .estimating, let at = eta.at else { return words }
        let ahead = FinishWords.daysAhead(at, now: now, calendar: calendar)
        guard ahead > 0 else { return words }
        let time = (eta.quality == .rough ? "~" : "") + clock(at, calendar: calendar)
        if ahead == 1 { return time + "\n+1" }
        let day = gregorianDay(at, calendar: calendar)
        return "\(weekday(at, calendar: calendar)) \(FinishWords.ordinal(day))\n\(time)"
    }

    private static func gregorianDay(_ d: Date, calendar: Calendar) -> Int {
        var c = Calendar(identifier: .gregorian)
        c.timeZone = calendar.timeZone
        return c.component(.day, from: d)
    }

    /// The warning beside a rough estimate, or nil. Same judgement as the app's own "Rough guess"
    /// chip: say it only when it is worth saying, because a note on every print says nothing.
    static func etaCaveat(_ eta: PrintEta) -> String? {
        eta.quality == .rough ? "Rough estimate" : nil
    }

    static func percent(_ progress: Double) -> String {
        "\(Int((min(max(progress, 0), 1) * 100).rounded()))%"
    }

    static func layers(_ s: PrintSnapshot) -> String? {
        // A file that reports no layers (the hub sends 0 of 0) says nothing, never "layer 0 of 0".
        let total = (s.totalLayers ?? 0) > 0 ? s.totalLayers : nil
        guard let l = s.layer, l > 0 || total != nil else { return nil }
        if let t = total { return "layer \(l) of \(t)" }
        return "layer \(l)"
    }

    /// The fleet tile's own headline: how many prints, and when the last of them is done.
    static func fleetSummary(_ prints: [PrintSnapshot], now: Date = Date(),
                             calendar: Calendar = .current) -> String {
        let running = prints.filter { $0.outcome == nil }
        guard !running.isEmpty else { return "Nothing running" }
        let count = running.count == 1 ? "1 printing" : "\(running.count) printing"
        let latest = running.compactMap(\.eta.at).max()
        guard let latest, let s = stamp(PrintEta(quality: .exact, at: latest), now: now, calendar: calendar) else {
            return count
        }
        return "\(count), all done by \(s)"
    }
}

/// Words shared by every tile and card, in the shared file so the app, its tests and the widget
/// extension all read the same phrasing.
enum PrintSurfaceText {
    /// The right-hand figure: the percentage while it runs, the outcome once it is over, and the
    /// percentage prefixed with "Paused" when it is paused — because 63 % that is not moving reads
    /// exactly like 63 % that is.
    static func headline(_ p: PrintSnapshot) -> String {
        if let outcome = p.outcome { return outcome.headline }
        let pct = PrintActivityText.percent(p.progress)
        return p.paused ? "Paused \(pct)" : pct
    }

    /// "done 21:40", or the outcome's advice once it has ended.
    ///
    /// A PAUSED print shows WHY it stopped, not a finish time that stopped being true when it paused. Without the hub's reason
    /// it keeps the old line.
    static func whenDone(_ p: PrintSnapshot, now: Date) -> String {
        if let outcome = p.outcome { return outcome.detail }
        if p.paused, let note = p.pauseNote, !note.isEmpty { return note }
        var s = PrintActivityText.eta(p.eta, now: now)
        if let caveat = PrintActivityText.etaCaveat(p.eta) { s += " (\(caveat.lowercased()))" }
        if !p.paused, let next = p.nextPauseNote, !next.isEmpty { s += " · \(next)" }
        return s
    }

    // MARK: The Dynamic Island's compact pair
    //
    // A widget has no run loop, so nothing in it can scroll or animate (WidgetKit renders static snapshots).
    //
    // So: the leading region names ONE print and says how many are running; the trailing region
    // gives that same print's finish time; the expanded region, which has room, lists them all.
    // Nothing here moves, because nothing here can.

    /// WHICH PRINT THE COMPACT PAIR IS ABOUT. One name fits, so the choice has to be the right one.
    ///
    /// A print that WANTS something comes first, whatever its finish time — that is the whole point
    /// of the amber: if the Island is amber it must name the printer that has stopped, or the colour
    /// is a riddle. Failing that it is the soonest to finish, which is what `orderedSnapshots`
    /// already sorted to the front and is the print the customer deals with next.
    ///
    /// The name, the colour and the finish time in the compact pair are therefore all about the SAME
    /// print, which is what makes it readable as a sentence: "U1, paused, 2 of 3 printing".
    static func islandLead(_ prints: [PrintSnapshot]) -> PrintSnapshot? {
        prints.first(where: \.needsAttention) ?? prints.first
    }

    /// "2/3" — two of your three printers are printing — or nil when it would say nothing.
    ///
    /// NIL FOR A SINGLE PRINTER, deliberately: "1/1" is three characters that tell him what he
    /// already knows, in the narrowest space on the screen, at the cost of the printer's name. Nil
    /// too when the printer count is absent (an older hub's push, see `ContentState.init(from:)`),
    /// because a count built from a zero would be a lie.
    ///
    /// `max` is a floor and not a tidy-up: if the counts ever disagree — a push that crossed a
    /// printer being added — "3/2" is nonsense, and showing "3/3" is wrong by less.
    static func islandCount(running: Int, printerCount: Int) -> String? {
        guard running > 0, printerCount > 1 else { return nil }
        return "\(running)/\(max(running, printerCount))"
    }

    /// The compact trailing region: the lead print's finish time, or what is wrong with it.
    ///
    /// A CLOCK TIME ON A PAUSED PRINT IS A LIE THE SIZE OF THE PAUSE. The printer is not moving, so
    /// whatever the hub last estimated is drifting by a minute a minute; "Paused" in the slot where a time
    /// would go is the honest answer and it is the one the user needed.
    ///
    /// TWO WORDS ARE SHORTENED, AND THESE ARE THE MEASUREMENTS THAT DECIDED IT, at the Island's
    /// fixed type size against the 44 pt budget: "Lost track" is 58 pt and becomes "Lost";
    /// "Stopped" is 46.2 pt and becomes "Ended". "Halted" fits at 36 pt and was rejected — it reads
    /// as a synonym of "Paused", which is a different state in this very list. The full words are on
    /// the row directly below in the expanded Island and on the lock screen, where there is room.
    static func islandTrailing(_ p: PrintSnapshot, now: Date = Date(), calendar: Calendar = .current) -> String {
        switch p.outcome {
        case .failed: return "Failed"
        case .lostTrack: return "Lost"
        case .cancelled: return "Ended"
        case .finished: return "Done"
        case nil: return p.paused ? "Paused" : PrintActivityText.etaIsland(p.eta, now: now, calendar: calendar)
        }
    }

    /// THE LAST LINE WHEN THERE ARE MORE PRINTS THAN ROWS: "+3 more · all done by Thu 14:01", or nil
    /// when every running print has a row. Above six printers the lock screen has no room for the
    /// summary on top, so the summary moves here rather than being lost. On a stale card it says when
    /// it last heard instead, because "all done by" from old figures is a confident claim it has not
    /// earned.
    static func fleetOverflow(_ prints: [PrintSnapshot], shown: Int, running: Int, now: Date,
                              stale: Bool = false, calendar: Calendar = .current) -> String? {
        guard let more = islandOverflow(shown: shown, running: running) else { return nil }
        let count = "+\(running - shown) more"
        if stale { return "\(count) · last heard \(PrintActivityText.clock(now, calendar: calendar))" }
        let latest = prints.filter { $0.outcome == nil }.compactMap(\.eta.at).max()
        guard let latest,
              let s = PrintActivityText.stamp(PrintEta(quality: .exact, at: latest), now: now, calendar: calendar)
        else { return more }
        return "\(count) · all done by \(s)"
    }

    /// The expanded region's "and the rest" line, or nil when every running print has a row.
    static func islandOverflow(shown: Int, running: Int) -> String? {
        let hidden = running - shown
        return hidden > 0 ? "+\(hidden) more printing" : nil
    }
}

/// Where a tap on a Live Activity or a widget goes. Parsed by `ImportURLPolicy` on the way back
/// in, like every other `printerpilot://` link — and built here, in the one file both sides see,
/// so the builder and the parser cannot drift.
enum PrintActivityLink {
    static func url(printerId: String) -> URL? {
        var c = URLComponents()
        c.scheme = "printerpilot"
        c.host = "printer"
        c.queryItems = [URLQueryItem(name: "id", value: printerId)]
        return c.url
    }
}
