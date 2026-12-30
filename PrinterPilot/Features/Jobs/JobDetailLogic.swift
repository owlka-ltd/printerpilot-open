import Foundation

// WHAT THE JOB DETAIL SCREEN SAYS, AND WHAT IT LEAVES OUT.
//
// The hub already records nearly all of it (the print ledger). This file turns one print's records into rows, and has ONE
// rule that matters more than any other: **a fact the hub did not record is not drawn.** Not blank, not "unknown", not a
// default. A print made before a field existed simply has fewer rows, and that is the honest picture. Everything here is
// UI-free so the rule can be tested.
//
// THREAT MODEL, stated so nobody reviews it against one it never claimed: this guards against ACCIDENTS (a guessed nozzle,
// a missing bed reading drawn as a flat one, a diagnosis the app made up). It is not a defence against a hub that lies.

// MARK: - The rows

struct JobDetail: Equatable {
    enum Tone: Equatable { case neutral, good, warning, bad, info }

    enum Row: Equatable {
        case fact(label: String, value: String)
        /// One loaded filament. The colour is a colour on screen; the hex string is never printed.
        case filament(slot: String?, type: String?, brand: String?, colourHex: String?, spool: String?)
        case event(at: Date, text: String, tone: Tone)
        /// A muted sentence that is itself a recorded fact (for example "The hub recorded no pauses ...").
        case note(String)
        /// The bed reading for this print. The status is the ledger's; the view fetches the mesh for `captured` and the
        /// final wording follows what comes back (a `captured` with no usable grid degrades to `failed`, never to flat).
        case bed(attemptId: String, status: BedMeshRecord.State)
    }

    struct Section: Equatable, Identifiable {
        var id: String
        var title: String
        var rows: [Row]
    }

    var title: String
    var headline: String
    var headlineTone: Tone
    var sections: [Section]
    /// Whether the ledger had a record of this print at all. Older prints have none, and the screen still works.
    var hasLedgerRecord: Bool
    /// The slicer settings the file was named after ("0.2mm layer, 2 walls, 15% infill"), shown muted under the title. Nil when
    /// the file has a real name.
    var subtitle: String? = nil

    func section(_ id: String) -> Section? { sections.first { $0.id == id } }

    /// THE HEADLINE PILL, FROM THE PRINTER AS IT IS NOW. The recording says "Printing now" for as long as the print is open, and
    /// a PAUSED print is still open, so Print details said "Printing now" while Jobs and Printers said "Paused". While the print is
    /// live (`LiveControlsLogic.isLive`) the printer's own state wins; otherwise the recorded headline stands.
    func liveHeadline(run: PrintRun, printer: Printer?) -> (text: String, tone: Tone) {
        if LiveControlsLogic.isLive(run: run, printer: printer), printer?.state == .paused { return ("Paused", .warning) }
        return (headline, headlineTone)
    }
}

// MARK: - Reading the ledger a page at a time

/// THE JOB SCREEN READS ONLY AS FAR BACK AS ITS OWN PRINT. It used to ask for the newest 200 prints in one reply, which on The
/// user's SV08 Max was 52 MB (nearly all ETA history) and took the phone over three minutes; the relay refuses a frame over 1 MiB. A
/// hub thins that history (a page of 50 is ~100 KB) and pages with `before`; this asks for pages, newest first, until one reaches
/// back past the print's start.
///
/// A hub without the ledger throws, which ends the walk with what was read so far. A hub that predates `before` answers
/// the first page every time, spotted because the second page brings no print not already seen: the walk then makes the
/// ONE read such a hub has always answered (`whole`, the newest 200), so a print further back than one page is still found.
enum JobDetailLedgerPaging {
    static let pageSize = 50
    /// 10 pages = 500 prints back, the most the hub would ever have sent in one list.
    static let maxPages = 10

    static func query(printerId: String, limit: Int, before: String?) -> [(String, String)] {
        var q = [("printer_id", printerId), ("limit", String(limit))]
        if let before, !before.isEmpty { q.append(("before", before)) }
        return q
    }

    /// Every attempt read, newest first, ending with the first page that reaches back before `back` (less
    /// `JobDetailMatch.startSlack`, the most an attempt can start ahead of its recording).
    static func collect(back: Date, page fetch: (String?) async throws -> [LedgerAttempt],
                        whole: () async throws -> [LedgerAttempt]) async -> [LedgerAttempt] {
        var all: [LedgerAttempt] = []
        var seen = Set<String>()
        var before: String?
        let floor = back.addingTimeInterval(-JobDetailMatch.startSlack)
        for _ in 0..<maxPages {
            guard let page = try? await fetch(before) else { break }
            let fresh = page.filter { seen.insert($0.attemptId).inserted }
            if fresh.isEmpty, before != nil {           // `before` was ignored: an older hub
                return (try? await whole()) ?? all
            }
            all += fresh
            guard !fresh.isEmpty, page.count >= pageSize, let last = page.last,
                  !page.contains(where: { $0.startedAt < floor }) else { break }
            before = last.attemptId
        }
        return all
    }
}

// MARK: - Finding the ledger's record of a print

/// The History row comes from the RECORDER (it knows the file, the pictures and the flags); the facts about the print come
/// from the LEDGER. They are two stores with no shared key, so they are joined here, and a join that is not certain
/// joins to nothing.
enum JobDetailMatch {
    /// An attempt opens in the same recorder tick as its recording, so the two differ by well under this. Kept small so a short orphan attempt cannot reach back into the previous print.
    static let startSlack: TimeInterval = 10

    /// Every attempt that belongs to this print, oldest first. More than one when the hub restarted mid-print: the
    /// ledger opens a new attempt then, as the recorder opens a new segment, and `JobDetailBuilder` reads them as one.
    ///
    /// An attempt that names its recording belongs to the print that recording is part of, and to no other. One that does
    /// not (still open, or closed by a restart) is placed by its start time: not before the print began, and strictly
    /// before it ended, so the NEXT print's attempt, which starts the moment this one ends, is never claimed.
    static func attempts(for run: PrintRun, in all: [LedgerAttempt], now: Date = Date()) -> [LedgerAttempt] {
        guard let printer = run.printerId else { return [] }
        let segmentIds = Set(run.segments.map(\.jobId) + [run.printId])
        let end = run.endedAt ?? now
        return all.filter { a in
            guard a.printerId == printer else { return false }
            if let rec = a.recordingId, !rec.isEmpty { return segmentIds.contains(rec) }
            return a.startedAt >= run.startedAt.addingTimeInterval(-startSlack) && a.startedAt < end
        }
        .sorted { $0.startedAt < $1.startedAt }
    }

    /// One attempt that stands for the whole print. Identity (printer, nozzle, filaments, bed) comes from the first
    /// attempt that has it, because that is the one that saw the print begin; the ending comes from the last, because
    /// that is the one that saw it end; the things that happened are all of them, in time order.
    static func merged(_ attempts: [LedgerAttempt]) -> LedgerAttempt? {
        guard let first = attempts.first, let last = attempts.last else { return nil }
        func firstValue<T>(_ f: (LedgerAttempt) -> T?) -> T? { attempts.lazy.compactMap(f).first }
        var m = first
        m.brand = firstValue(\.brand); m.model = firstValue(\.model); m.variant = firstValue(\.variant)
        m.firmwareVersion = firstValue(\.firmwareVersion)
        m.nozzleDiameter = firstValue(\.nozzleDiameter); m.nozzleType = firstValue(\.nozzleType)
        m.nozzleStatus = firstValue(\.nozzleStatus)
        m.chamberTempAtStart = firstValue(\.chamberTempAtStart); m.ambientIfKnown = firstValue(\.ambientIfKnown)
        m.source = firstValue(\.source); m.orcaVersion = firstValue(\.orcaVersion)
        m.materials = attempts.first { !$0.materials.isEmpty }?.materials ?? []
        // The bed that counts is the one read when the print began. A later attempt's reading was taken mid-print.
        m.bedMeshStatus = first.bedMeshStatus
        m.endedAt = last.endedAt
        m.outcome = last.outcome
        m.usableObjects = last.usableObjects; m.attemptedObjects = last.attemptedObjects
        m.failureClass = last.failureClass; m.failureDetail = last.failureDetail
        m.failedAtLayer = last.failedAtLayer; m.failedAtHeightMm = last.failedAtHeightMm
        m.failedAtElapsedS = last.failedAtElapsedS
        m.endState = last.endState; m.outcomeSource = last.outcomeSource
        m.commands = attempts.flatMap(\.commands).sorted { $0.at < $1.at }
        m.etaPredictions = attempts.flatMap(\.etaPredictions).sorted { $0.at < $1.at }
        if attempts.contains(where: { $0.interventionLog != nil }) {
            m.interventionLog = attempts.flatMap { $0.interventionLog ?? [] }.sorted { $0.at < $1.at }
        }
        let counts = attempts.compactMap(\.interventions)
        m.interventions = counts.isEmpty ? nil : counts.reduce(0, +)
        // Pauses add up across the pieces of one print, like interventions; nil only when no piece said anything.
        let pauseCounts = attempts.compactMap(\.pauses)
        m.pauses = pauseCounts.isEmpty ? nil : pauseCounts.reduce(0, +)
        let pausedSeconds = attempts.compactMap(\.pausedS)
        m.pausedS = pausedSeconds.isEmpty ? nil : pausedSeconds.reduce(0, +)
        // The per-pause log and the blind-spot figures add up the same way. Nil when no piece sent them (an older hub).
        if attempts.contains(where: { $0.pauseLog != nil }) {
            m.pauseLog = attempts.flatMap { $0.pauseLog ?? [] }.sorted { $0.at < $1.at }
        }
        let unwatched = attempts.compactMap(\.pausedUnwatchedS)
        m.pausedUnwatchedS = unwatched.isEmpty ? nil : unwatched.reduce(0, +)
        let blind = attempts.compactMap(\.pausedHasBlindSpot)
        m.pausedHasBlindSpot = blind.isEmpty ? nil : blind.contains(true)
        return m
    }
}

// MARK: - Words

/// Every token the hub hands us, turned into a sentence once, here. Nothing raw reaches the screen, and a token we do not
/// know is shown humanised rather than hidden, so a new hub word is visible instead of silently lost.
enum JobDetailWords {
    /// How many pauses to report, from the ONE source both screens use. The hub's count (the ledger) wins when it saw
    /// any; the recording's `printing -> paused` flags are only the fallback for a print the hub has no count for.
    /// The History row and this screen both call it, so they cannot say two different numbers.
    static func pauseCount(hub: Int?, flags: Int) -> Int {
        if let hub, hub > 0 { return hub }
        return flags
    }

    /// "3 times, 12 minutes in total". Nil when nothing was paused.
    ///
    /// When the hub could not see the printer for a meaningful part of the paused time, the total is worded as what the
    /// hub could tell and the unseen time is named: "3 times, 5 hours in total as far as the hub could tell (it could
    /// not see the printer for 40 minutes of that)". A duration is never asserted past what was watched.
    static func pausedSentence(count: Int?, seconds: Double?, flagCount: Int,
                               unwatchedSeconds: Double? = nil, blindSpot: Bool = false) -> String? {
        let ledger = (count ?? 0) > 0 ? count : nil
        guard let n = ledger ?? (flagCount > 0 ? flagCount : nil) else { return nil }
        let times = n == 1 ? "1 time" : "\(n) times"
        guard ledger != nil, let s = seconds, s > 0 else { return times }
        if blindSpot, let u = unwatchedSeconds, u > 0 {
            return "\(times), \(pausedLength(s)) in total as far as the hub could tell (it could not see the printer for \(pausedLength(u)) of that)"
        }
        return "\(times), \(pausedLength(s)) in total"
    }

    /// WHY the print paused, in one line, from the hub's per-pause record. Nil when there is no record to read (an older
    /// hub, or no pause). A pause nobody recorded a reason for is SAID to be unexplained, never guessed at: most records
    /// are this case, and the line must not read as if something was missed.
    static func pauseWhy(_ log: [LedgerAttempt.PauseRecord]?) -> String? {
        guard let log, !log.isEmpty else { return nil }
        let printer = log.filter { $0.why == "printer" && !($0.said ?? "").isEmpty }.count
        let hub = log.filter { $0.why == "hub" }.count
        // The hub read these from the printer's own log or filament sensor when the pause began.
        let noted = log.filter { ($0.why == "printer_command" || $0.why == "sensor") && !($0.said ?? "").isEmpty }.count
        let unknown = log.count - printer - hub - noted
        if unknown == log.count {
            return log.count == 1 ? "The printer did not say why" : "The printer did not say why for any of the \(log.count)"
        }
        var parts: [String] = []
        if printer > 0 { parts.append("the printer explained \(printer)") }
        if hub > 0 { parts.append("\(hub) paused from PrinterPilot") }
        if noted > 0 { parts.append("the printer's records explained \(noted)") }
        if unknown > 0 { parts.append("the printer did not say why for \(unknown)") }
        let joined = parts.joined(separator: "; ")
        return joined.prefix(1).uppercased() + joined.dropFirst()
    }

    /// One pause as a line of the timeline. The printer's words are quoted exactly as it sent them.
    static func pauseEvent(_ p: LedgerAttempt.PauseRecord) -> String {
        let at = p.layer.map { " (layer \($0))" } ?? ""
        switch p.why {
        case "printer" where !(p.said ?? "").isEmpty:
            return "Paused\(at). The printer said: \u{201C}\(p.said ?? "")\u{201D}"
        case "hub":
            return "Paused from PrinterPilot\(at)"
        case "printer_command", "sensor":
            if let said = p.said, !said.isEmpty { return "Paused\(at). \(said)" }
            return "Paused\(at). The printer did not say why"
        default:
            return "Paused\(at). The printer did not say why"
        }
    }

    static func pausedLength(_ seconds: Double) -> String {
        if seconds < 60 { return "under a minute" }
        let m = Int((seconds / 60).rounded())
        if m < 60 { return m == 1 ? "1 minute" : "\(m) minutes" }
        let h = m / 60, r = m % 60
        let hours = h == 1 ? "1 hour" : "\(h) hours"
        return r == 0 ? hours : "\(hours) \(r) minute\(r == 1 ? "" : "s")"
    }

    static func humanised(_ token: String) -> String {
        let s = token.replacingOccurrences(of: "_", with: " ").trimmingCharacters(in: .whitespaces)
        return s.isEmpty ? s : s.prefix(1).uppercased() + s.dropFirst()
    }

    /// Only the ledger outcomes that say MORE than the History row already does. `success`, `failed` and `unknown` add
    /// nothing to Finished / Failed / Result not recorded, and where they disagree the row (what the printer reported)
    /// wins, so this returns nil for them.
    static func moreSpecificOutcome(_ ledger: String?) -> String? {
        switch ledger {
        case "cancelled_by_user": return "Cancelled by you"
        case "cancelled_by_printer": return "Stopped by the printer"
        case "partial": return "Partly usable"
        default: return nil
        }
    }

    /// "about 2 hours in", from the printer's own recorded print clock. Nil when none was recorded or it is not a
    /// positive number: absence says nothing, and zero is never shown.
    static func howFarIn(_ seconds: Double?) -> String? {
        guard let s = seconds, s > 0, s.isFinite else { return nil }
        if s < 60 { return "under a minute in" }
        let minutes = Int((s / 60).rounded())
        if minutes < 60 { return "about \(minutes) minute\(minutes == 1 ? "" : "s") in" }
        let hours = Int((s / 3600).rounded())
        return "about \(hours) hour\(hours == 1 ? "" : "s") in"
    }

    /// The printer's own verdict, learned AFTER the hub missed the end. Only `reconciled` qualifies: a verdict seen live
    /// is already on the recording, and an unknown provenance is not claimed. Never flattened to "success".
    static func confirmedLater(endState: String?, source: String?) -> (text: String, tone: JobDetail.Tone)? {
        guard source == "reconciled" else { return nil }
        switch endState {
        case "complete": return ("Finished (confirmed later)", .good)
        case "cancelled": return ("Cancelled (confirmed later)", .warning)
        case "error": return ("Failed (confirmed later)", .bad)
        default: return nil
        }
    }

    static func failureClass(_ c: String) -> String { humanised(c) }

    static func source(_ s: String) -> String {
        switch s {
        case "project": return "A Library project"
        case "imported_gcode": return "A G-code file you imported"
        case "printer_sdcard": return "Already on the printer"
        default: return s.hasPrefix("reprint:") ? "A reprint of an earlier attempt" : humanised(s)
        }
    }

    static func photoCaption(state: String) -> String {
        switch state {
        case "complete": return "The finished plate"
        case "in_progress": return "The plate right now"
        case "cancelled", "error": return "The last picture before it stopped"
        default: return "The last picture the hub took"
        }
    }

    /// WHY there is no nozzle row's worth of facts, in the words of the ledger's own `nozzle_status`. Only the four states that
    /// are an answer are spelled out: `captured` means the diameter or type is there to show, and `not_recorded` (a print from
    /// before the ledger knew nozzles) means nothing was ever asked, so there is nothing to say and no row is drawn.
    static func nozzleStatus(_ status: String?) -> String? {
        switch status {
        case "ambiguous": return "The printer gave no single nozzle to name"
        case "unsupported": return "This printer can't say what nozzle is fitted"
        case "unreachable": return "The hub couldn't reach the printer to ask when this print began"
        case "failed": return "The hub asked when this print began and the reading failed"
        default: return nil
        }
    }

    // MARK: Ask why

    /// "Ask why" sits under the section that tells what happened: "What happened during it" when the print has one, else
    /// "How it went". nil when neither exists, and then there is nowhere honest to put it.
    static func askAfterSection(in ids: [String]) -> String? {
        ids.contains("issues") ? "issues" : (ids.contains("went") ? "went" : nil)
    }

    static func askTitle(failed: Bool) -> String { failed ? "Ask why this print failed" : "Ask about this print" }

    static func askSuggestions(failed: Bool) -> [String] {
        failed ? ["Why did this print fail?", "What stopped it?"] : ["How did this print go?", "Did anything need my attention?"]
    }

    /// SAYS WHERE THE NUMBER CAME FROM, because on Klipper it is not a measurement.
    ///
    /// Klipper reports `extruder.nozzle_diameter` from the printer's CONFIG FILE -- whatever the owner last
    /// typed there. The user swaps nozzles. So "0.4 mm" on a Moonraker printer means "the config says 0.4", and
    /// if he fitted a 0.6 without editing the config, this row would confidently show the wrong thing on a print
    /// that went wrong because of it. A reviewer raised this and it is the difference between a fact and a lie
    /// wearing a fact's clothes.
    ///
    /// A Bambu printer reports the fitted nozzle over MQTT, so there the number stands on its own.
    static func nozzle(diameter: Double?, type: String?, family: String? = nil) -> String? {
        let d = diameter.map { String(format: "%g mm", $0) }
        let t = type.flatMap { $0.isEmpty ? nil : $0.replacingOccurrences(of: "_", with: " ") }
        let parts = [d, t].compactMap { $0 }
        guard !parts.isEmpty else { return nil }
        let value = parts.joined(separator: " ")
        // Only Klipper's value is config-derived. Anything else -- including a family we do not
        // recognise -- is left unqualified rather than carrying a caveat we cannot stand behind.
        return family == "moonraker" ? "\(value) (per printer config)" : value
    }

    /// "Pause sent", "Speed changed to 90%". The hub's ACTIONS vocabulary, closed in `executor.py`.
    static func command(_ action: String, args: [String: JSONScalar]?) -> String {
        func pct(_ label: String) -> String {
            if let n = args?["pct"]?.number { return "\(label) changed to \(Int(n.rounded()))%" }
            return "\(label) changed"
        }
        switch action {
        case "pause": return "Pause sent"
        case "resume": return "Resume sent"
        case "stop": return "Stop sent"
        case "speed": return pct("Speed")
        case "flow": return pct("Flow")
        case "fan": return "Fan changed"
        case "light": return "Light changed"
        case "temp": return "Temperature changed"
        case "start": return "Start sent"
        case "calibrate": return "Calibration started"
        case "gcode": return "G-code sent"
        case "jog": return "Print head moved"
        case "home": return "Axes homed"
        case "extrude": return "Filament moved"
        case "exclude_object": return "An object was skipped"
        default: return humanised(action)
        }
    }

    /// The executor's decision, in the words a person would use. `nil` for "sent": that is the unremarkable case and
    /// the line already says what was sent.
    static func commandOutcome(_ result: String?) -> String? {
        guard let r = result, !r.isEmpty else { return nil }
        let token = r.split(separator: " ").first.map(String.init) ?? r
        switch token {
        case "sent": return nil
        case "confirm_required": return "waited for your approval"
        case "blocked_state_mismatch": return "not sent, the printer was in a different state"
        case "blocked_kill_switch": return "not sent, the kill switch was on"
        case "blocked_offline", "failed_offline": return "not sent, the printer was offline"
        case "failed_driver", "failed_state_read": return "not sent, the printer did not accept it"
        default: return "not sent (" + humanised(token).lowercased() + ")"
        }
    }

    /// WHAT TO SAY WHEN THERE IS NOTHING TO SAY, which is complaint two of the user's three
    ///
    /// He was right, and this is the mechanism. Every print carries the recorder's own `print ended: …` flag,
    /// and this screen drops it, correctly, because the outcome pill says it better. When that was the ONLY
    /// flag -- a print the hub joined after it had already started, or a resumed recording -- the section had
    /// no rows, `add` skips an empty section, and **the screen he tapped into had nothing on it about the flag
    /// the row had just advertised.** The first sentence below already existed, and was gated behind "the
    /// LEDGER has a record of this print" -- the wrong store, since flags come from the recorder -- so the
    /// prints with the least to show were the ones shown least.
    ///
    /// So the section is now there for any ended print the hub holds any record of, and says which kind of
    /// nothing it is. Each wording is a statement about the RECORD, never about the print: "the hub recorded
    /// no reason" is a fact we hold, "nothing went wrong" is not.
    ///
    /// A clean print the hub watched from idle does NOT reach these sentences, and should not: it carries
    /// `idle -> printing` too, so its section reads "The printer started printing" and that is better than a
    /// note about nothing.
    static func nothingRecorded(_ kind: RecordingOutcome) -> String? {
        switch kind {
        // Still going. "Nothing happened" cannot be said about a print that has not finished.
        case .recording: return nil
        case .finished: return "Nothing was flagged while the hub was watching."
        case .failed: return "This print failed, and the hub recorded no reason for it. There is nothing more to show here."
        case .stopped: return "This print was cancelled, and the hub recorded nothing else about it."
        // Narrow on purpose. A ledger attempt may well have recorded the nozzle, the filaments and the bed --
        // those sections are drawn above this one. What is missing is specifically the ending.
        case .notRecorded: return "The hub didn't see this print end, so there is no record of how it finished."
        }
    }
}

// MARK: - How the estimate did

struct EstimateStory: Equatable {
    var firstTotal: TimeInterval
    var lastTotal: TimeInterval?
    /// Actual minus first estimate. nil unless the print finished: a print that was stopped has no "how long it took".
    var delta: TimeInterval?

    static let onTime: TimeInterval = 120

    /// From the ledger's predictions: each is an absolute finish time, so a total is that minus when the print began.
    /// A prediction that does not land after the start is a bad record and is ignored rather than shown as a negative.
    static func make(started: Date, predictions: [LedgerAttempt.EtaPrediction], actual: TimeInterval?, finished: Bool) -> EstimateStory? {
        let usable = predictions.filter { $0.predictedFinish > started }.sorted { $0.at < $1.at }
        guard let first = usable.first, let last = usable.last else { return nil }
        let firstTotal = first.predictedFinish.timeIntervalSince(started)
        let lastTotal = last.predictedFinish.timeIntervalSince(started)
        return EstimateStory(firstTotal: firstTotal,
                             lastTotal: abs(lastTotal - firstTotal) >= 60 ? lastTotal : nil,
                             delta: finished ? actual.map { $0 - firstTotal } : nil)
    }

    var verdict: String? {
        guard let d = delta else { return nil }
        if abs(d) <= Self.onTime { return "About what was estimated" }
        return d > 0 ? "\(Format.duration(d)) longer than first estimated" : "\(Format.duration(-d)) shorter than first estimated"
    }
}

// MARK: - Building the rows

enum JobDetailBuilder {
    static func title(of file: String) -> String {
        var s = file
        for ext in [".gcode.3mf", ".gcode", ".3mf"] where s.lowercased().hasSuffix(ext) { s.removeLast(ext.count); break }
        return s
    }

    static func build(run: PrintRun, attempts: [LedgerAttempt], printerName: String?, now: Date = Date()) -> JobDetail {
        let a = JobDetailMatch.merged(attempts)
        var sections: [JobDetail.Section] = []
        func add(_ id: String, _ title: String, _ rows: [JobDetail.Row]) {
            if !rows.isEmpty { sections.append(.init(id: id, title: title, rows: rows)) }
        }
        typealias Row = JobDetail.Row

        // What it was
        var what: [Row] = [.fact(label: "File", value: run.file)].filter { _ in !run.file.isEmpty }
        if let s = a?.source, !s.isEmpty { what.append(.fact(label: "Came from", value: JobDetailWords.source(s))) }
        if let v = a?.orcaVersion, !v.isEmpty { what.append(.fact(label: "Sliced with", value: "Orca \(v)")) }
        add("what", "What it was", what)

        // Which printer
        var machine: [Row] = []
        if let n = printerName, !n.isEmpty { machine.append(.fact(label: "Printer", value: n)) }
        if let a {
            let make = [a.brand, a.model, a.variant].compactMap { $0 }.filter { !$0.isEmpty }
            var seen = Set<String>()
            let joined = make.filter { seen.insert($0.lowercased()).inserted }.joined(separator: " ")
            if !joined.isEmpty, joined.lowercased() != (printerName ?? "").lowercased() {
                machine.append(.fact(label: "Machine", value: joined))
            }
            if let n = JobDetailWords.nozzle(diameter: a.nozzleDiameter, type: a.nozzleType, family: a.family) {
                machine.append(.fact(label: "Nozzle", value: n))
            } else if let why = JobDetailWords.nozzleStatus(a.nozzleStatus) {
                // The hub recorded WHY it has no nozzle for this print. A printer with four different nozzles shows no
                // row at all otherwise, which reads as "nobody asked" rather than "there is no single answer".
                machine.append(.fact(label: "Nozzle", value: why))
            }
            if let f = a.firmwareVersion, !f.isEmpty { machine.append(.fact(label: "Firmware", value: f)) }
            if let c = a.chamberTempAtStart { machine.append(.fact(label: "Chamber at the start", value: Format.temp(c))) }
            if let t = a.ambientIfKnown { machine.append(.fact(label: "Room at the start", value: Format.temp(t))) }
        }
        add("printer", "Which printer", machine)

        // How it went: the result, the objects, where it stopped, the time and how the estimate did
        let kind = run.outcomeKind
        // LIMITATION: this is the detail screen only. The Jobs LIST pill reads just the recording's state, so a print
        // shown here as "confirmed later" still reads "Result not recorded" in the list.
        // WHEN THE RECORDING DID NOT SEE THE END BUT THE PRINTER LATER SAID HOW IT ENDED, SAY THAT. The headline comes
        // from the recording; for a print whose end the hub missed it reads "Result not recorded" even though the ledger
        // holds the printer's own verdict. It is worded as learned late, never as seen live, and never from `outcome`.
        let late = kind == .notRecorded ? JobDetailWords.confirmedLater(endState: a?.endState, source: a?.outcomeSource) : nil
        let headline = JobDetailWords.moreSpecificOutcome(a?.outcome) ?? late?.text ?? kind.label(in: .print)
        let tone: JobDetail.Tone = late?.tone ?? (kind == .finished ? ((a?.outcome == "partial") ? .warning : .good)
            : kind == .failed ? .bad : kind == .recording ? .info : .warning)
        var went: [Row] = []
        if let usable = a?.usableObjects {
            if let tried = a?.attemptedObjects { went.append(.fact(label: "Parts", value: "\(usable) of \(tried) usable")) }
            else { went.append(.fact(label: "Parts", value: "\(usable) usable")) }
        }
        if a?.failedAtLayer != nil || a?.failedAtHeightMm != nil || JobDetailWords.howFarIn(a?.failedAtElapsedS) != nil {
            var where_: [String] = []
            if let l = a?.failedAtLayer { where_.append("layer \(l)") }
            if let h = a?.failedAtHeightMm { where_.append(String(format: "%.1f mm high", h)) }
            if let t = JobDetailWords.howFarIn(a?.failedAtElapsedS) { where_.append(t) }
            went.append(.fact(label: "Stopped at", value: where_.joined(separator: ", ")))
        }
        if let c = a?.failureClass, !c.isEmpty { went.append(.fact(label: "Kind of failure", value: JobDetailWords.failureClass(c))) }
        if let d = a?.failureDetail, !d.isEmpty { went.append(.fact(label: "What the hub noted", value: d)) }

        went.append(.fact(label: "Started", value: dayTime(run.startedAt)))
        if let end = run.endedAt { went.append(.fact(label: "Ended", value: dayTime(end))) }
        let took = run.endedAt != nil ? run.durationS : nil
        if let took { went.append(.fact(label: kind == .finished ? "Took" : "Ran for", value: Format.duration(took))) }
        else if kind == .recording { went.append(.fact(label: "Running for", value: Format.duration(now.timeIntervalSince(run.startedAt)))) }
        if let a, let story = EstimateStory.make(started: run.startedAt, predictions: a.etaPredictions,
                                                  actual: took, finished: kind == .finished) {
            went.append(.fact(label: "First estimate", value: Format.duration(story.firstTotal)))
            if let last = story.lastTotal { went.append(.fact(label: "Last estimate", value: Format.duration(last))) }
            if let v = story.verdict { went.append(.fact(label: "Against the estimate", value: v)) }
        }
        add("went", "How it went", went)

        // Made of
        let filaments: [Row] = (a?.materials ?? []).compactMap { m in
            let blank = [m.type, m.brand, m.colour, m.spoolId].allSatisfy { ($0 ?? "").isEmpty }
            return blank ? nil : .filament(slot: m.slot, type: nonEmpty(m.type), brand: nonEmpty(m.brand),
                                           colourHex: nonEmpty(m.colour), spool: nonEmpty(m.spoolId))
        }
        add("filaments", "What it was made of", filaments)

        // What happened during it
        add("issues", "What happened during it", issues(run: run, attempt: a))

        // The bed
        if let a, case let state = bedState(a.bedMeshStatus), state != .notRecorded {
            add("bed", "The bed it printed on", [.bed(attemptId: a.attemptId, status: state)])
        }

        // THE NAME OF THE THING, not of the file: a file called "0.2mm layer, 2 walls, 15% infill" is titled by the model's own title when
        // the hub knows it, and the settings words move to a muted line (`PrintName`). The real file name is still shown, as the file, in
        // "What it was".
        let name = PrintName.of(run)
        return JobDetail(title: name.title, headline: headline, headlineTone: tone,
                         sections: sections, hasLedgerRecord: a != nil, subtitle: name.detail)
    }

    static func bedState(_ status: String?) -> BedMeshRecord.State {
        switch status ?? "not_recorded" {
        case "captured": return .captured
        case "unsupported": return .unsupported
        case "unreachable": return .unreachable
        case "not_recorded": return .notRecorded
        default: return .failed
        }
    }

    // MARK: Issues

    /// The story of the print in the hub's own words: what the recorder flagged (a pause, an alert the printer raised),
    /// what was sent to the printer, and who had to step in. Nothing here is a diagnosis; where the hub gave a sentence
    /// it is shown as it was, and where it gave only a state change the change is worded, not explained.
    static func issues(run: PrintRun, attempt a: LedgerAttempt?) -> [JobDetail.Row] {
        typealias Row = JobDetail.Row
        var summary: [Row] = []
        var events: [Row] = []

        // The hub's own count (with how long) wins when it has one, because the length belongs to ITS count. Without it
        // the recording's flags still give a count. No pause in either source: no row at all.
        // The hub's count comes from the attempt when the ledger answered, else from the history list's own copy of it
        // (`run.pauses`), so a ledger fetch that failed does not make this screen say a different number from its row.
        let flagPauses = run.flags.filter { $0.kind == .pause }.count
        if let said = JobDetailWords.pausedSentence(count: a?.pauses ?? run.pauses, seconds: a?.pausedS ?? run.pausedS,
                                                    flagCount: flagPauses,
                                                    unwatchedSeconds: a?.pausedUnwatchedS ?? run.pausedUnwatchedS,
                                                    blindSpot: a?.pausedHasBlindSpot ?? run.pausedHasBlindSpot ?? false) {
            summary.append(.fact(label: "Paused", value: said))
        }
        let pauseLog = a?.pauseLog ?? []
        if let why = JobDetailWords.pauseWhy(a?.pauseLog) { summary.append(.fact(label: "Why it paused", value: why)) }
        for p in pauseLog { events.append(.event(at: p.at, text: JobDetailWords.pauseEvent(p), tone: .warning)) }
        // An error flag is either a state change ("printing -> error") or an alert the printer raised, in its own words.
        // Only the alerts are counted, so one failure is not reported twice.
        let errors = run.flags.filter { $0.kind == .error && !$0.text.contains(" -> ") }.count
        if errors > 0 { summary.append(.fact(label: "Errors raised", value: errors == 1 ? "1" : "\(errors)")) }

        if let a {
            let log = a.interventionLog
            if let log {
                let approvals = log.filter { $0.kind == "approval" }.count
                if approvals > 0 {
                    summary.append(.fact(label: "Needed your approval", value: approvals == 1 ? "1 time" : "\(approvals) times"))
                }
                for i in log where i.kind != nil && i.kind != "approval" {
                    events.append(.event(at: i.at, text: "You stepped in (\(JobDetailWords.humanised(i.kind ?? "").lowercased()))",
                                         tone: .neutral))
                }
            } else if let n = a.interventions, n > 0 {
                summary.append(.fact(label: "Needed you", value: n == 1 ? "1 time" : "\(n) times"))
            }
            for c in a.commands {
                var text = JobDetailWords.command(c.action, args: c.args)
                var tone: JobDetail.Tone = .neutral
                if let why = JobDetailWords.commandOutcome(c.result) { text += ", " + why; tone = .warning }
                events.append(.event(at: c.at, text: text, tone: tone))
            }
        }

        // ONE VOCABULARY, in `PrintFlags`, shared with the row that advertised the flag. A pause keeps its
        // short wording here because the layer is appended to it; everything else is the sentence `PrintFlags`
        // gives, so the row and this screen cannot describe the same flag two different ways.
        for f in run.flags where f.kind == .pause {
            let at = layerSuffix(f.layer)
            // The hub's own per-pause record replaces the recording's flags when it has one: it is the same
            // pauses, with the reason where one is known, and drawing both would list each pause twice.
            if !pauseLog.isEmpty { continue }
            // ITS OWN WORDS WHEN IT HAS THEM. Raised in review: `rowSummary` shows a spoken pause
            // ("Paused: filament nearly out on tool 2.") and this screen said only "Paused", so the row
            // said MORE than the screen behind it -- a smaller version of the exact complaint this change
            // answers. `printing -> paused`, which is all our own recorder writes, still reads "Paused".
            let said = PrintFlags.isBareTransition(f) || f.text.isEmpty ? "Paused" : PrintFlags.sentenceCase(f.text)
            events.append(.event(at: f.at, text: said + at, tone: .warning))
        }
        // Everything else, said once per thing that happened (`PrintFlags.timeline`): a lost connection is one line, not a
        // "went offline" and a "started printing" for a print that never stopped.
        for l in PrintFlags.timeline(run.flags) { events.append(.event(at: l.at, text: l.text, tone: l.tone)) }

        events.sort { eventTime($0) < eventTime($1) }
        let rows = summary + events
        // SAY SOMETHING once the print has ENDED and there is a record to say it from. Nothing here is
        // reassurance: each sentence is about what the RECORD holds, so a failure gets "the hub recorded no
        // reason" and never "nothing went wrong". See `JobDetailWords.nothingRecorded`.
        //
        // The gate used to be `a != nil` -- a LEDGER record -- and that was the wrong store to ask. Flags come
        // from the RECORDER, so a print the ledger never knew about could still have been watched closely, and
        // those are exactly the prints this screen went silent on. What it needs is a record from EITHER
        // store: one flag the recorder filed, or one ledger attempt. With neither, nothing is said, because
        // "nothing was flagged" cannot be made from a record we do not have
        // (`testAPrintWithNoLedgerRecordAndNoFlagsMakesNoClaimAboutHowItWent`).
        let haveSomeRecord = !run.flags.isEmpty || a != nil
        if rows.isEmpty, run.endedAt != nil, haveSomeRecord, let note = JobDetailWords.nothingRecorded(run.outcomeKind) {
            return [.note(note)]
        }
        return rows
    }

    private static func eventTime(_ r: JobDetail.Row) -> Date {
        if case .event(let at, _, _) = r { return at }
        return .distantPast
    }

    private static func layerSuffix(_ layer: Int?) -> String { layer.map { " (layer \($0))" } ?? "" }
    private static func nonEmpty(_ s: String?) -> String? { (s ?? "").isEmpty ? nil : s }

    static func dayTime(_ d: Date) -> String { dayTimeFormatter.string(from: d) }

    /// Made once (UX sweep): a new formatter per call cost every opening of Print details two, in the header's own first
    /// build, and one more per event row.
    private static let dayTimeFormatter: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "EEE d MMM, HH:mm"
        return f
    }()
}

// MARK: - A swatch's colour, as a person would say it (read aloud by VoiceOver, never printed as hex)

enum SwatchName {
    /// A plain colour word for a `#RRGGBB` string. Computed from the value alone: it describes the swatch, it does not
    /// claim anything about the filament (brand, finish, or what the spool is called).
    static func describe(_ hex: String) -> String? {
        let h = hex.trimmingCharacters(in: CharacterSet(charactersIn: "#"))
        guard h.count == 6, let v = UInt32(h, radix: 16) else { return nil }
        let r = Double((v >> 16) & 255) / 255, g = Double((v >> 8) & 255) / 255, b = Double(v & 255) / 255
        let mx = max(r, g, b), mn = min(r, g, b), d = mx - mn
        if mx < 0.15 { return "black" }
        if d < 0.1 { return mx > 0.88 ? "white" : (mx > 0.6 ? "light grey" : "grey") }
        var hue: Double
        if mx == r { hue = ((g - b) / d).truncatingRemainder(dividingBy: 6) }
        else if mx == g { hue = (b - r) / d + 2 }
        else { hue = (r - g) / d + 4 }
        hue *= 60; if hue < 0 { hue += 360 }
        let light = mx < 0.45 ? "dark " : ""
        switch hue {
        case ..<15, 345...: return light + (mn > 0.5 ? "pink" : "red")
        case ..<40: return mx < 0.65 ? "brown" : "orange"
        case ..<70: return light + "yellow"
        case ..<165: return light + "green"
        case ..<200: return light + "teal"
        case ..<255: return light + "blue"
        case ..<290: return light + "purple"
        default: return light + "pink"
        }
    }
}

// MARK: - A file's prints (File details)

/// Which recorded prints are THIS file's, for the File details screen.
///
/// The Files LIST row already says how the file last went (the hub reads the print ledger); the screen behind it said only Size
/// and Modified. This is the join that lets it say the rest, from the same `PrintRun`s the Print details screen is built on.
///
/// THE MATCH is the file's name with its extension and every non-alphanumeric removed (`LibraryMatch.key`), compared for
/// EQUALITY, on the one printer whose files are listed. Equality and not "contains": the recorder keeps the printer's own name
/// for a job, and on a Bambu that is sometimes the name WITHOUT its `.3mf` (`12x50mm 0.2mm layer, 5 walls, 15% infill` and
/// `12x50mm ... infill.3mf` are one file's two spellings, measured on the hub), so the extension has to be ignored. But a
/// substring rule would pin a print of `Owl_Beacon_U1_5h48m.gcode` on every file called `Owl`; this screen is the printer's own
/// file list, where the name is identity, so nothing looser is needed. A name that reduces to nothing matches nothing.
///
/// THREAT MODEL: ordinary mistakes (two spellings of one name). Not a defence against a hub that mislabels a print.
enum FileHistory {
    /// Every run of `fileName`, NEWEST first. Empty when none match, which is a statement about what the hub recorded.
    static func runs(for fileName: String, in all: [PrintRun]) -> [PrintRun] {
        let k = LibraryMatch.key(leaf(fileName))
        guard !k.isEmpty else { return [] }
        return all.filter { LibraryMatch.key(leaf($0.file)) == k }.sorted { $0.startedAt > $1.startedAt }
    }

    /// The last path component: Moonraker records a job as `folder/Name.gcode`, and the hub's own Files-list join strips the
    /// folder too, so this screen must agree or the list says "failed" while the file says "no recorded print".
    private static func leaf(_ name: String) -> String { name.split(separator: "/").last.map(String.init) ?? name }

    /// "3 pauses, 1 error" for the collapsed row, in the same counting `JobDetailBuilder.issues` uses (an error counts
    /// once: a state change `printing -> error` is not a second error). nil when the recorder flagged neither.
    static func tally(of run: PrintRun) -> String? {
        let pauses = run.flags.filter { $0.kind == .pause }.count
        let errors = run.flags.filter { $0.kind == .error && !$0.text.contains(" -> ") }.count
        var parts: [String] = []
        if pauses > 0 { parts.append(pauses == 1 ? "1 pause" : "\(pauses) pauses") }
        if errors > 0 { parts.append(errors == 1 ? "1 error" : "\(errors) errors") }
        return parts.isEmpty ? nil : parts.joined(separator: ", ")
    }

    static let loadingFailed = "This file's print history couldn't be loaded"
    static let nothingRecorded = "This hub has no recorded print of this file."
}

// MARK: - The pictures of a print

/// What the picture strip asks the hub for, and what it says when it cannot show one.
///
/// Before this, `JobDetailLoader.pictures()` fetched the WHOLE index of every segment (3.3 MB for the 14,377-frame print
/// on the hub), through a client whose limit is 15 seconds, inside `try?`. Any failure vanished, so the customer got a
/// screen with no video and no reason. A scrubber shows a few hundred stops at most, so the app now asks the hub for that
/// many, thins whatever comes back to that many again (a hub older than the `max` parameter sends everything), and says
/// why when it has nothing.
enum PictureSampling {
    /// The most stops on the rewind slider. 400 across a phone is under a point each; more is bytes for nothing.
    static let cap = 400

    /// At most `limit` entries, oldest first, evenly spaced by position, the first and the last always kept (the last IS
    /// the finished plate). Fewer than `limit` come back unchanged.
    static func thin(_ entries: [IndexEntry], to limit: Int = cap) -> [IndexEntry] {
        let sorted = entries.sorted { $0.at < $1.at }
        guard limit >= 2, sorted.count > limit else { return sorted }
        let n = sorted.count
        return (0..<limit).map { sorted[Int((Double($0) * Double(n - 1) / Double(limit - 1)).rounded())] }
    }
}

/// What the picture card shows, decided from what came back. Never a silent nothing.
enum PicturesOutcome: Equatable {
    /// Pictures to draw. `note` is set when some segments of the print could not be loaded.
    case shown(entries: [IndexEntry], note: String?)
    /// Nothing to draw and a sentence to say why. `canRetry` only when asking again could change the answer (a failed
    /// request), never for "the hub holds none".
    case unavailable(String, canRetry: Bool)

    private static func said(_ e: Error) -> String { (e as? HubError)?.message ?? e.localizedDescription }

    /// - Parameter results: one per segment that was asked for, in order.
    static func combine(run: PrintRun, results: [Result<[IndexEntry], Error>]) -> PicturesOutcome {
        var entries: [IndexEntry] = []
        var firstFailure: Error?
        var failed = 0
        for r in results {
            switch r {
            case .success(let e): entries += e
            case .failure(let e): failed += 1; firstFailure = firstFailure ?? e
            }
        }
        if !entries.isEmpty {
            // NO RAW HUB TEXT HERE. A running print's newest recording segment is not on the hub yet, so the hub answers "not
            // found" for it: that is the print still being recorded, not a fault, and the hub's parenthetical ("The hub does
            // not know about that.") means nothing to a customer. A running print says nothing; any other loss is one plain sentence.
            let stillRecording = run.state == "in_progress"
            let onlyNotFound = results.allSatisfy { r in
                guard case .failure(let e) = r else { return true }
                if case .notFound? = e as? HubError { return true }
                return false
            }
            let note = failed > 0 && !(stillRecording && onlyNotFound)
                ? "Some of this print's pictures couldn't be loaded, so the rewind skips that part."
                : nil
            return .shown(entries: PictureSampling.thin(entries), note: note)
        }
        if let firstFailure {
            if run.state == "in_progress", case .notFound? = firstFailure as? HubError {
                return .unavailable("This print's pictures aren't ready yet. They appear once the hub has recorded a little more.", canRetry: true)
            }
            return .unavailable("This print's pictures couldn't be loaded. \(said(firstFailure))",
                                canRetry: (firstFailure as? HubError)?.retryCanHelp ?? true)
        }
        // Asked and answered empty, or never asked because the hub counts no frames: two different truths.
        return .unavailable(run.frames == 0
            ? "The hub kept no pictures of this print."
            : "The hub no longer has the pictures of this print. It clears the oldest to make room for new ones.",
            canRetry: false)
    }
}


/// WHICH PRINT A TAP ON A RUNNING JOB OPENS. The Jobs "Printing now" row used to open
/// `runs.first { in_progress }`, and when the history had not loaded, or the hub's recorder had not filed the print yet, the tap
/// did NOTHING: no details and no live controls on the one print that is running. This always answers for a printer that is
/// printing: the recorded run when there is one, else a run made from what the printer itself reports.
enum JobDetailEntry {
    static func run(forPrinter printerId: String, runs: [PrintRun], printer: Printer?, now: Date = Date()) -> PrintRun? {
        let recorded = runs.filter { $0.printerId == printerId && $0.state == "in_progress" }.max { $0.startedAt < $1.startedAt }
        if let recorded { return recorded }
        guard let p = printer, p.state.isActiveJob, let job = p.job, !job.file.isEmpty else { return nil }
        let started = job.startedAt ?? now.addingTimeInterval(-(job.elapsedS ?? 0))
        var r = PrintRun(printId: "live-\(printerId)", file: job.file, startedAt: started, endedAt: nil,
                         durationS: job.elapsedS ?? max(0, now.timeIntervalSince(started)), state: "in_progress",
                         frames: 0, hasVideo: false, flags: [], segments: [])
        r.printerId = printerId
        return r
    }
}

// MARK: - The "Files" card of Print details

/// WHAT PRINT DETAILS SAYS ABOUT A PRINT'S FILES, decided in one pure place so it can be tested without a screen.
///
/// Prints sent by scripts said "files aren't available". The hub now fetches the G-code and links the model itself, and takes a little
/// while to do it. RULE: while the hub is still getting a file (`queued`, `fetching`, `waiting`) the screen says it is being fetched,
/// with a progress bar, and NEVER says the file is missing. A missing-file sentence belongs only to a state that has settled (`gone`,
/// `unsupported`, ...), and then it is the hub's own sentence, plainly.
struct PrintFilesCardContent: Equatable {
    enum Gcode: Equatable {
        /// The hub is still fetching. `progress` is nil when it cannot say how far (an indeterminate bar).
        case coming(sentence: String, progress: Double?)
        /// Kept, or settled in some other way: the hub's sentence, shown as it is (nil when it said none).
        case settled(sentence: String?)
    }

    /// "Model: Tall lighthouse" when the hub linked a model.
    var modelLine: String?
    /// How it was linked ("Matched by name: X.3mf."), or, with no model, why there is none.
    var modelSentence: String?
    var gcode: Gcode?

    var isComing: Bool { if case .coming = gcode { return true } else { return false } }

    /// Wording that says "missing". Never allowed beside a fetch in progress.
    static let missingWording = ["not on your mac", "isn't available", "isnt available", "aren't available", "arent available",
                                 "not available", "unavailable"]
    static let comingFallback = "Getting the G-code from the printer so the hub can keep it."

    static func make(_ files: PrintFiles?) -> PrintFilesCardContent? {
        guard let files else { return nil }
        var c = PrintFilesCardContent()
        if let s = files.source {
            let name = [s.name, s.file].compactMap { $0 }.first { !$0.isEmpty } ?? (s.path as NSString).lastPathComponent
            c.modelLine = "Model: \(name)"
            c.modelSentence = clean(s.sentence)
        } else {
            c.modelSentence = clean(files.sourceSentence)
        }
        if let g = files.gcode {
            if g.isComing {
                var said = clean(g.sentence) ?? comingFallback
                if missingWording.contains(where: { said.lowercased().contains($0) }) { said = comingFallback }
                var p: Double?
                if let d = g.done, let t = g.total, t > 0 { p = min(max(d / t, 0), 1) }
                c.gcode = .coming(sentence: said, progress: p)
            } else {
                c.gcode = .settled(sentence: clean(g.sentence))
            }
        }
        if c.modelLine == nil && c.modelSentence == nil && c.gcode == nil { return nil }
        return c
    }

    /// The G-code the layer preview should use: only when the hub holds it.
    static func keptGcodePath(_ files: PrintFiles?) -> String? {
        guard let g = files?.gcode, g.isKept else { return nil }
        return g.path
    }

    private static func clean(_ s: String?) -> String? {
        guard let t = s?.trimmingCharacters(in: .whitespacesAndNewlines), !t.isEmpty else { return nil }
        return t
    }
}
