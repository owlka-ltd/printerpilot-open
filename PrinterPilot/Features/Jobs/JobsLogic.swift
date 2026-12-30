import Foundation

/// The rules behind the Jobs tab, kept out of the views so they can be tested without drawing anything.
///
/// The tab is ONE timeline through the present: what is still to come runs forwards from now, what has
/// finished runs backwards from it. Threat model: this stops accidental mistakes (an old file sent to a
/// machine it was not made for); it is not built to resist someone deliberately working around it.
enum JobsLogic {
    /// THE KEPT FILE OF A PRINT THAT DID NOT FINISH, as a request to open its layers. The hub keeps the
    /// G-code of every print it recorded, and a stopped or failed one is the print a person most wants to look at, but its row
    /// offered only "Print again" and, when a model could be found, the model. Nil for a finished print whose model card is
    /// showing (Layers is on that card), and nil when the hub holds no copy of the file. A finished print with NO model known
    /// has no such card, so its kept file had no way in at all: it gets this one.
    static func keptFileLayers(outcome: RecordingOutcome, files: PrintFiles?, fallbackName: String, modelCard: Bool = true) -> LayerRequest? {
        guard outcome == .stopped || outcome == .failed || !modelCard, let path = PrintFilesCardContent.keptGcodePath(files) else { return nil }
        return LayerRequest(path: path, name: files?.gcode?.name ?? fallbackName)
    }


    // MARK: Order

    /// The blocks of the one scrolling list, top to bottom. Upcoming work first, then the present-moment
    /// divider, then what is printing right now, then what is finished (newest first).
    enum Block: Equatable {
        case ready, upNext, nowDivider, printingNow, free, finished
    }

    static func blocks(hasReady: Bool, showUpNext: Bool, hasRunning: Bool, hasFree: Bool, hasFinished: Bool) -> [Block] {
        var out: [Block] = []
        if hasReady { out.append(.ready) }
        if showUpNext { out.append(.upNext) }
        out.append(.nowDivider)
        if hasRunning { out.append(.printingNow) }
        if hasFree { out.append(.free) }
        if hasFinished { out.append(.finished) }
        return out
    }

    /// A PRINT THE HUB IS STILL RECORDING WHOSE PRINTER HAS NO LIVE ROW.
    ///
    /// Build 29: the same live print under "Printing now" AND inside "Finished · 47 prints" with a "Printing now" pill. The
    /// old rule kept an `in_progress` run in Finished whenever its printer had no live row (the printer dropped offline for a
    /// moment, or the store was mid-refresh), so one print stood in two sections.
    ///
    /// THE RULE: a print is in exactly ONE section, and an `in_progress` run is never in Finished. If the printer has a
    /// live row the run is absorbed by it; if not, the run gets its own row under "Printing now", drawn from the run and
    /// saying in words why the printer is not showing it.
    struct UnreportedRun: Equatable, Identifiable {
        var run: PrintRun
        /// The printer's name when it is still paired, else nil.
        var printerName: String?
        /// One short true sentence about why there is no live row.
        var sentence: String
        var id: String { run.printId }
    }

    struct Sections: Equatable {
        /// Runs still being recorded whose printer is not reporting a live job, newest first.
        var unreported: [UnreportedRun]
        /// Everything that has ended (never an `in_progress` run), newest first.
        var finished: [PrintRun]
    }

    /// How many times `sections` has sorted the history in this run. Read by tests (the Jobs tab must not sort on every
    /// printer tick, review A14).
    nonisolated(unsafe) static var sortsRun = 0

    /// `liveRowPrinterIds` are the printers that HAVE a live row (`QueuePlan.Plan.running`).
    static func sections(runs: [PrintRun], printers: [Printer], liveRowPrinterIds: Set<String>,
                         clock: (Date) -> String = { PrintActivityText.clock($0) }) -> Sections {
        sortsRun += 1
        var unreported: [UnreportedRun] = []
        var ended: [PrintRun] = []
        for r in runs {
            guard r.state == "in_progress" else { ended.append(r); continue }
            if let id = r.printerId, liveRowPrinterIds.contains(id) { continue }   // the live row IS this print
            let p = printers.first { $0.id == r.printerId }
            unreported.append(UnreportedRun(run: r, printerName: p?.name,
                                            sentence: unreportedSentence(printer: p, startedAt: clock(r.startedAt))))
        }
        return Sections(unreported: unreported.sorted { $0.run.startedAt > $1.run.startedAt },
                        finished: ended.sorted { $0.startedAt > $1.startedAt })
    }

    /// `sections`, remembered (review A14). The Jobs tab is redrawn on every update from a printing printer, and
    /// `sections` sorts the whole print history each time. What it reads from the printers is only their id, name,
    /// whether they are offline and whether they are on a job, so the answer is kept until one of those, the history,
    /// the live rows, or the day (the start-time words say "yesterday") changes.
    @MainActor
    final class SectionsMemo {
        struct PrinterFacts: Equatable {
            let id: String
            let name: String
            let offline: Bool
            let activeJob: Bool
        }
        private struct Key: Equatable {
            let runs: [PrintRun]
            let printers: [PrinterFacts]
            let live: Set<String>
            let day: Date
        }
        private var key: Key?
        private var value: Sections?
        /// How many times the sort actually ran. Read by tests.
        private(set) var computed = 0

        func sections(runs: [PrintRun], printers: [Printer], liveRowPrinterIds: Set<String>, now: Date = Date()) -> Sections {
            let k = Key(runs: runs,
                        printers: printers.map { PrinterFacts(id: $0.id, name: $0.name, offline: $0.isOffline,
                                                              activeJob: $0.state.isActiveJob) },
                        live: liveRowPrinterIds,
                        day: Calendar.current.startOfDay(for: now))
            if let value, k == key { return value }
            computed += 1
            let fresh = JobsLogic.sections(runs: runs, printers: printers, liveRowPrinterIds: liveRowPrinterIds)
            key = k
            value = fresh
            return fresh
        }
    }

    /// Why a print the hub is recording has no live row, short and true. Never claims more than is known.
    static func unreportedSentence(printer: Printer?, startedAt: String) -> String {
        guard let printer else {
            return "Started \(startedAt). This printer isn't reporting; the hub is still recording."
        }
        if printer.isOffline {
            return "Started \(startedAt). Out of contact with the printer; the hub is still recording."
        }
        if printer.state.isActiveJob {
            return "Started \(startedAt). The printer isn't sharing this job's details just now; the hub is still recording."
        }
        return "Started \(startedAt). The printer has stopped; the hub has not closed this record yet."
    }

    // MARK: Printing a finished job again

    enum Action: Equatable, CaseIterable {
        case printAgain, addToQueue, optimise

        var title: String {
            switch self {
            case .printAgain: return "Print again"
            case .addToQueue: return "Add to queue"
            case .optimise: return "Optimise for this printer"
            }
        }
    }

    /// The same make AND model. A file prepared for one machine can damage another, so anything short of a
    /// match, including a printer that is no longer paired, counts as a different type.
    static func sameType(_ a: Printer?, _ b: Printer) -> Bool {
        guard let a else { return false }
        func key(_ s: String) -> String { s.trimmingCharacters(in: .whitespaces).lowercased() }
        return key(a.brand) == key(b.brand) && key(a.model) == key(b.model) && !key(a.model).isEmpty
    }

    /// What a finished job offers on the printer chosen NOW. The same type as last time: print it again or
    /// queue it, using the file as it was. A different type: only "Optimise for this printer", which slices
    /// it afresh for that machine. The old G-code is never offered for a machine it was not made for.
    static func actions(for run: PrintRun, onto target: Printer, printedOn: Printer?) -> [Action] {
        guard run.state != "in_progress" else { return [] }
        return sameType(printedOn, target) ? [.printAgain, .addToQueue] : [.optimise]
    }

    // MARK: Finding the file again

    static func normalised(_ s: String) -> String {
        var t = s.lowercased()
        for ext in [".gcode", ".gco", ".gc", ".3mf", ".stl"] where t.hasSuffix(ext) { t = String(t.dropLast(ext.count)) }
        t = t.replacingOccurrences(of: "_", with: " ").replacingOccurrences(of: "-", with: " ")
        return t.split(whereSeparator: { $0 == " " }).joined(separator: " ")
    }

    /// The words that name a printer (its name, make and model, also run together: "SV08 Max" and "sv08max").
    /// The hub may tack these onto the end of a printed file's name.
    static func printerWords(_ printers: [Printer]) -> Set<String> {
        var out = Set<String>()
        for text in printers.flatMap({ [$0.name, $0.brand, $0.model] }) {
            let n = normalised(text)
            out.formUnion(n.split(separator: " ").map(String.init))
            out.insert(n.replacingOccurrences(of: " ", with: ""))
        }
        out.remove("")
        return out
    }

    /// Does a prepared file or model carry the name of this print? Err towards NO: a disabled button with a
    /// plain sentence is better than preparing the wrong model. It matches only when the names are the same,
    /// or the file's name is the model's name followed by nothing but printer words. "Dragon Wing" is not
    /// "Dragon", and "Dragon" is not "Dragon Wing".
    static func nameMatches(file: String, name: String, printerWords: Set<String> = []) -> Bool {
        let a = normalised(file).split(separator: " ").map(String.init)
        let b = normalised(name).split(separator: " ").map(String.init)
        guard !b.isEmpty, a.count >= b.count, Array(a.prefix(b.count)) == b else { return false }
        return a.dropFirst(b.count).allSatisfy { printerWords.contains($0) }
    }

    /// A prepared file that is ready to queue for this print, made for the same type as `target`.
    static func candidate(for run: PrintRun, in candidates: [QueueCandidate], onto target: Printer, printers: [Printer]) -> QueueCandidate? {
        let words = printerWords(printers)
        return candidates
            .filter { c in nameMatches(file: run.file, name: c.name, printerWords: words) && sameType(printers.first { $0.id == c.printerId }, target) }
            .max { $0.name.count < $1.name.count }
    }

    /// The model in the Library to prepare again.
    static func libraryItem(for run: PrintRun, in items: [LibraryItem], printers: [Printer]) -> LibraryItem? {
        let words = printerWords(printers)
        return items
            .filter { $0.path != nil && !$0.isBookmark && !$0.isProject && nameMatches(file: run.file, name: $0.name, printerWords: words) }
            .max { $0.name.count < $1.name.count }
    }

    /// THE PRINTER'S OWN COPY. The hub is not the only place the file can be.
    ///
    /// Every action on "Print again" was dead for `10x_Owl_Beacon_U1_5h48m.gcode` and the screen told him
    /// to go and prepare the model again — while **the printer still held that exact file, all 13 MB of
    /// it.** Starting it took one call to the printer. The app had simply never asked.
    ///
    /// MATCHED EXACTLY, not fuzzily, and that is deliberate. `candidate` and `libraryItem` match loosely
    /// because they are looking for a MODEL to re-slice, where "Dragon" and "Dragon Wing" are a judgement
    /// call. This is looking for the identical gcode that already ran: a near-match is a different file,
    /// and printing a different file because its name was close is far worse than offering nothing.
    static func fileOnPrinter(for run: PrintRun, in files: [HubFile]) -> HubFile? {
        files.first { $0.path == run.file } ?? files.first { $0.name == run.file }
    }

    /// Said when the file cannot be found again, in words.
    static let fileGoneMessage = "The file for this print isn't on your hub any more. Open the model in Make and prepare it again."

    /// Said when the hub has lost it but the printer has not. It names where the file is, because
    /// "it is on the printer" is the whole reason the button works.
    static let fileOnPrinterMessage = "Your hub no longer has this file, but the printer still does. This starts the printer's own copy."

    // MARK: The picture on a finished row

    /// What `ModelThumbnail` needs to draw a print: a path to ask for a picture, and the kind of file to fall
    /// back to when there is none.
    struct Thumbnail: Equatable {
        /// The file to ask `GET /v1/files/thumbnail` about. `nil` draws the kind icon alone.
        var path: String?
        /// "3mf", "stl" or "gcode", taken from the PRINTED file's name, so the fallback icon is right even
        /// when no path was found.
        var kind: String?
        /// False when the format cannot carry a picture, so no request is made that is certain to 404.
        var mayHavePicture: Bool
    }

    static func kind(ofFile file: String) -> String? {
        let s = file.lowercased()
        if s.hasSuffix(".3mf") { return s.hasSuffix(".gcode.3mf") ? "gcode" : "3mf" }
        if s.hasSuffix(".stl") { return "stl" }
        for ext in [".gcode", ".gco", ".gc"] where s.hasSuffix(ext) { return "gcode" }
        return nil
    }

    /// THE PICTURE FOR A FINISHED PRINT, and never a guess.
    ///
    /// In order: the file that actually printed, if the hub still holds it (its name matches a file in the
    /// PrinterPilot folder exactly); then the one file in that folder this print came from, found by the same
    /// name rule the 3D button uses, and only when there is exactly one; then the Library model of that name.
    /// Each step is the same file the customer would point at, which is why an icon from it is honest.
    ///
    /// Two files of the same name and nothing is shown. Guessing which of two models a print came from is
    /// how the wrong picture ends up labelled as the right one, and a kind icon is the better answer.
    ///
    /// What this is NOT: a picture OF this print. It is the picture inside the file as it is now, so a model
    /// re-sliced since shows its current render. That is the right trade -- the icon answers "which model is
    /// this row", and the plate as it actually came out is on the detail screen, photographed.
    static func thumbnail(for run: PrintRun, folder: [PilotFile], library: [LibraryItem]) -> Thumbnail {
        let fallbackKind = kind(ofFile: run.file)
        if let exact = folder.first(where: { $0.name == run.file }) {
            return Thumbnail(path: exact.path, kind: exact.kind ?? fallbackKind, mayHavePicture: exact.hasThumbnail)
        }
        let k = LibraryMatch.key(run.file)
        if !k.isEmpty {
            let hits = folder.filter { LibraryMatch.key($0.name) == k }
            if hits.count == 1 {
                return Thumbnail(path: hits[0].path, kind: hits[0].kind ?? fallbackKind, mayHavePicture: hits[0].hasThumbnail)
            }
            // AMBIGUOUS STOPS HERE; it does not fall through to the Library.
            //
            // Raised in review: the Library excludes projects and bookmarks, so of two folder files of the same
            // name it can narrow to one -- and then the step after this would confidently pick a file the step
            // before it had just refused to guess between. Once the folder says "two files answer to this
            // name", no later step knows better, and the kind icon is the honest answer.
            if hits.count > 1 { return Thumbnail(path: nil, kind: fallbackKind, mayHavePicture: false) }
        }
        if let m = LibraryMatch.find(file: run.file, in: library), let path = m.path {
            return Thumbnail(path: path, kind: kind(ofFile: m.name) ?? fallbackKind,
                             mayHavePicture: kind(ofFile: m.name) != "stl")
        }
        return Thumbnail(path: nil, kind: fallbackKind, mayHavePicture: false)
    }
}

// MARK: - What a print is CALLED

/// THE NAME OF A PRINT, everywhere it is shown. looking at Jobs: rows titled. A Bambu printer reports the job by
/// the name of the slicer PROFILE it was printed with when the file came from MakerWorld, so the title was the
/// settings and the model had no name at all.
///
/// THE RULE: the title is the model's name; the slicer settings, when the file was named after them, go underneath.
/// The hub decides (`hub/printerpilot_hub/print_name.py`) because only it can read the model's own title out of the
/// 3MF; this is the same rule for a hub too old to send `display_name`, and it never invents a name. A file whose
/// name is a real name keeps it, cleaned (`clean`): "Macaroon_fidget-U1-9up" reads "Macaroon fidget-U1-9up".
enum PrintName {
    /// Said when the only name the print has is its slicer settings and nobody recorded the model's own title.
    static let unnamed = "Unnamed model"

    /// The file name without its extension (and without the "1_" plate prefix a Bambu printer adds in its cache).
    static func stem(_ file: String) -> String {
        var s = (file as NSString).lastPathComponent
        for ext in [".gcode.3mf", ".gcode", ".gco", ".gc", ".3mf", ".stl"] where s.lowercased().hasSuffix(ext) {
            s.removeLast(ext.count); break
        }
        return s.trimmingCharacters(in: .whitespaces)
    }

    /// ONE NAME PER FILE: a real file name CLEANED for display. Underscores become spaces and runs of spaces collapse, so
    /// "phone_stand.gcode" reads "phone stand" and a long name can wrap at a word instead of breaking mid-word. Must match the
    /// hub's `print_name.clean` and the Mac's `print_name::clean`.
    static func clean(_ stem: String) -> String {
        stem.replacingOccurrences(of: "_", with: " ")
            .components(separatedBy: .whitespacesAndNewlines).filter { !$0.isEmpty }.joined(separator: " ")
    }

    /// True for a name that is only slicer settings: "0.2mm layer, 2 walls, 15% infill", "1_0.15mm layer, 1 walls,
    /// 19% infill". Must match the hub's `print_name.looks_like_settings` (pinned by both test suites).
    static func looksLikeSettings(_ stem: String) -> Bool {
        let s = stem.lowercased()
        let layer = s.range(of: #"^(\d+_)?\d+(\.\d+)?\s*mm\s+layer\b"#, options: .regularExpression) != nil
        let wallsInfill = s.range(of: #"\b\d+\s+walls?\b.*\b\d+(\.\d+)?%\s*infill\b"#, options: .regularExpression) != nil
        return layer || wallsInfill
    }

    /// (title, detail) for a print. `title` is never empty and never the settings; `detail` is the settings words when
    /// the file was named after them.
    static func of(file: String, displayName: String? = nil, displayDetail: String? = nil) -> (title: String, detail: String?) {
        if let n = displayName?.trimmingCharacters(in: .whitespaces), !n.isEmpty {
            let d = displayDetail?.trimmingCharacters(in: .whitespaces)
            return (n, (d?.isEmpty ?? true) ? nil : d)
        }
        let s = stem(file)
        if looksLikeSettings(s) {
            let detail = s.replacingOccurrences(of: #"^\d+_"#, with: "", options: .regularExpression)
            return (unnamed, detail)
        }
        let cleaned = clean(s)
        return (cleaned.isEmpty ? unnamed : cleaned, nil)
    }

    static func of(_ run: PrintRun) -> (title: String, detail: String?) {
        of(file: run.file, displayName: run.displayName, displayDetail: run.displayDetail)
    }

    static func of(_ job: Printer.Job) -> (title: String, detail: String?) {
        of(file: job.file, displayName: job.displayName, displayDetail: job.displayDetail)
    }
}

// MARK: - What a recorded flag MEANS

/// THE FLAGS, IN WORDS.
///
/// The row used to say **"2 flags"**, in red, beside a flag icon, and nothing else. Both halves of that were
/// wrong, and this is why.
///
/// WHAT THE HUB ACTUALLY WRITES. The `add_flag` calls in `hub/printerpilot_hub/recorder.py`, read against
/// `ACTIVE_STATES = ("printing", "paused")` in `models.py`, which decides which of them can ever fire:
///
/// | kind | text | what it means |
/// | --------- | ----------------------------------------- | ----------------------------------------------- |
/// | `state` | `idle -> printing` | the print started |
/// | `pause` | `printing -> paused` | it paused (`paused` is an ACTIVE state) |
/// | `state` | `paused -> printing` | it resumed |
/// | `error` | the printer's own alert text | the printer said this, in its own words |
/// | `state` | `recording resumed after a hub restart` | the hub restarted and carried on recording |
/// | `state` | `print ended: complete` / `cancelled` / `error` / `unknown` | how it ended |
///
/// **`print ended: …` is written on the way out of every print**, and `_end` clears `tr.job_id` in the same
/// block, so nothing else is filed on that tick. A clean print the hub watched from idle therefore carries
/// **two** flags -- `idle -> printing` and `print ended: complete` -- and one flag when the hub only joined
/// after the print was already running. Either way, at least one: **the row showed "2 flags" IN RED about a
/// flawless print.** The count was not information. It was the start and the outcome restated, in a colour
/// that said something had gone wrong.
///
/// TWO TRANSITIONS THIS HUB NEVER FILES, and `sentence(for:)` handles anyway. `error` is not an ACTIVE state,
/// so the tick that reaches it ends the job before the transition block runs: `printing -> error` and
/// `printing -> complete` are never written here. They are handled because an older or third-party hub may
/// write them, and because the alternative is putting a raw log line on screen. Do not read them as a
/// description of this hub. An error the printer EXPLAINS does reach the record: an alert raised while the
/// print was still active is filed with the printer's own text, and that is the path `rowSummary` leads with.
///
/// THE RULE HERE: a flag earns a place on the row only if it says something the outcome pill does not say already, and
/// what survives is shown AS WORDS. A number beside a coloured icon is a puzzle, and this type exists because the user
/// had to ask what the puzzle meant.
///
/// NOTHING HERE DIAGNOSES. Where the printer gave its own sentence that sentence is shown unchanged; where it gave
/// only a state change, this says the state changed and does not say why. A dead print was blamed on a cooling alarm
/// when the cause was filament runout: an invented cause is worse than an honest blank, so the blank is what this
/// returns.
///
/// Threat model: ordinary accidents -- a count that misleads, a cause nobody recorded. Not a hub that lies.
enum PrintFlags {

    /// `print ended: …`, filed on the way out of every print. The outcome pill already says this, in better
    /// words, so it is never news.
    static func isTheOutcomeRestated(_ flag: Recording.Flag) -> Bool {
        flag.text.lowercased().hasPrefix("print ended")
    }

    /// `printing -> paused` parsed into its two states, or `nil` for anything that is not exactly that shape.
    ///
    /// TWO SINGLE WORDS either side of ONE arrow, and the single-word part is load-bearing. A printer driver
    /// is free to put an arrow in an alert of its own ("Nozzle temp: 210 -> 0"), and a plain
    /// `text.contains(" -> ")` would read that as a state change -- so the row would announce "the printer
    /// didn't explain" while holding the printer's explanation, which is the one thing this type must never
    /// do.
    ///
    /// Nothing real is lost by being strict, and that is checked rather than assumed: the recorder writes
    /// `f"{tr.last_state} -> {st}"`, and `st` is validated against a CLOSED set of single words --
    /// `models.py`: `STATES = ("idle", "printing", "paused", "complete", "cancelled", "error", "offline")`,
    /// enforced at `models.py:196` -- so no state the hub will accept contains a space.
    static func transition(_ flag: Recording.Flag) -> (from: String, to: String)? {
        let parts = flag.text.components(separatedBy: " -> ")
        guard parts.count == 2, parts.allSatisfy({ !$0.isEmpty && !$0.contains(" ") }) else { return nil }
        return (parts[0], parts[1])
    }

    /// A bare state transition (`printing -> error`) as opposed to something the printer said in its own words.
    static func isBareTransition(_ flag: Recording.Flag) -> Bool { transition(flag) != nil }

    /// The recorder's exact wording when it picks a print back up after the hub restarts.
    static let hubRestartText = "recording resumed after a hub restart"

    static func isHubRestart(_ flag: Recording.Flag) -> Bool {
        flag.text.caseInsensitiveCompare(hubRestartText) == .orderedSame
    }

    /// The recorder's own "No pictures have been saved from <printer> for about N min while it is printing": a note about the CAMERA
    /// RECORDING, not about what this print made. It is noise on a row (three old A1 rows carried it); the detail screen still lists it,
    /// and the printer's own issues say it while it is true.
    static func isCameraRecordingGap(_ flag: Recording.Flag) -> Bool {
        flag.text.lowercased().hasPrefix("no pictures have been saved")
    }

    /// Every flag worth putting in front of someone. Only the outcome restated is dropped; a word we do not
    /// know survives, so a new hub flag becomes visible rather than silently swallowed.
    static func news(in flags: [Recording.Flag]) -> [Recording.Flag] {
        flags.filter { !isTheOutcomeRestated($0) }
    }

    // MARK: One line for the row

    struct Summary: Equatable {
        /// Plain English, already capitalised, short enough for a phone row.
        var sentence: String
        var tone: JobDetail.Tone
    }

    /// THE ONE LINE a finished row shows, or `nil` when this print has nothing to report -- and `nil` is the
    /// common case, which is the whole point: a clean print now says nothing instead of "1 flag" in red.
    ///
    /// One line means one fact, the worst one. Everything else is one tap away on the detail screen, which is
    /// where a list of events belongs.
    static func rowSummary(_ run: PrintRun) -> Summary? {
        let flags = news(in: run.flags).filter { !isCameraRecordingGap($0) }
        // An error the printer explained is the most useful thing on the screen, so it goes first and goes
        // unedited apart from its first letter.
        let spokenErrors = flags.filter { $0.kind == .error && !isBareTransition($0) }
        if spokenErrors.count == 1 { return Summary(sentence: sentenceCase(spokenErrors[0].text), tone: .bad) }
        if spokenErrors.count > 1 { return Summary(sentence: "\(spokenErrors.count) errors the printer reported", tone: .bad) }

        let pauseFlags = flags.filter { $0.kind == .pause }
        // THE HUB'S COUNT, the same one the detail screen shows (`JobDetailWords.pauseCount`). It used to be the recording's
        // flags alone, which are cut at every hub restart, so this row could say "twice" above a detail that said "3 times".
        let pauses = JobDetailWords.pauseCount(hub: run.pauses, flags: pauseFlags.count)
        // A PAUSE THAT CAME WITH ITS OWN SENTENCE SAYS IT, instead of being counted.
        //
        // Our own recorder files `printing -> paused`, which carries no information, so counting was all there was to
        // do with it. Same rule as the error path, one step down in severity. More than one and the count wins: the
        // detail screen lists each of them, and the row has one line.
        if pauses == 1, let spoken = pauseFlags.first, !isBareTransition(spoken), !spoken.text.isEmpty {
            return Summary(sentence: sentenceCase(spoken.text), tone: .warning)
        }
        // An error state with no explanation anywhere in the record. Saying so is worth a line: it tells him
        // the reason is missing rather than leaving him to look for one that was never written down.
        //
        // UNREACHABLE FROM OUR OWN HUB, and kept deliberately. `error` is not an ACTIVE state, so the recorder
        // ends the job before it can file `printing -> error` (see the table above). An older or third-party
        // hub can file it, and this is the honest line for it -- but do NOT read this branch as evidence that
        // our hub leaves errors unexplained. It does not file this flag at all.
        if flags.contains(where: { $0.kind == .error && isBareTransition($0) }) {
            return Summary(sentence: pauses > 0 ? "Paused \(times(pauses)), then stopped with an error the printer didn't explain"
                                                : "Stopped with an error the printer didn't explain",
                           tone: .bad)
        }
        if pauses > 0 { return Summary(sentence: "Paused \(times(pauses))", tone: .warning) }

        // Anything else that came with its own words: an AI note, or a flag from a newer hub than this app.
        if let spoken = flags.first(where: { !isBareTransition($0) && !isHubRestart($0) && !$0.text.isEmpty }) {
            return Summary(sentence: sentenceCase(spoken.text), tone: spoken.kind == .ai ? .info : .neutral)
        }
        if flags.contains(where: isHubRestart) {
            return Summary(sentence: "The hub restarted while this was printing", tone: .neutral)
        }
        return nil
    }

    // MARK: One flag, as a sentence

    /// ONE RECORDED FLAG, SAID OUT LOUD. `nil` for a flag that only restates the outcome.
    ///
    /// The printer's own words are never rewritten -- it knows what happened and this app does not. A state
    /// change is DESCRIBED and not explained: `printing -> error` becomes "The printer went into an error
    /// state" and claims nothing about why. The record may hold the reason in a DIFFERENT flag -- an alert
    /// raised while the print was still active carries the printer's own sentence -- so a "no reason given"
    /// here would contradict the line beside it.
    static func sentence(for flag: Recording.Flag) -> String? {
        if isTheOutcomeRestated(flag) { return nil }
        if isHubRestart(flag) { return "The hub restarted, and carried on recording this print" }
        guard let (from, to) = transition(flag) else { return sentenceCase(flag.text) }
        switch to {
        // The end of the print, which the outcome pill states and this must not state twice. Our own recorder
        // never files these (see the table above); this arm is for a hub that does.
        case "complete", "cancelled": return nil
        case "paused": return "The print paused"
        case "error": return "The printer went into an error state"
        case "offline": return "The printer went offline"
        case "idle": return from == "paused" ? "The printer went idle while paused" : "The printer went idle"
        case "printing", "running": return from == "paused" ? "Resumed" : "The printer started printing"
        default: return "The printer went from \(from) to \(to)"
        }
    }

    // MARK: The timeline, quietly

    struct TimelineLine: Equatable {
        var at: Date
        var text: String
        var tone: JobDetail.Tone
    }

    /// "a few seconds", "5 min", "1h 5m". Under a minute is not counted in seconds: a flicker is a flicker.
    static func lostContactWords(_ seconds: TimeInterval) -> String {
        if seconds < 60 { return "a few seconds" }
        if seconds < 3600 { return "\(Int((seconds / 60).rounded())) min" }
        let h = Int(seconds) / 3600, m = (Int(seconds) % 3600) / 60
        return m == 0 ? "\(h)h" : "\(h)h \(m)m"
    }

    /// WHAT HAPPENED DURING IT, said once per thing that happened. on a live A1 print that never stopped: the hub lost the printer
    /// three times, and each time the old wording said "The printer went offline" then "The printer started printing", six lines
    /// saying it restarted when it had not.
    ///
    ///  * only the FIRST way into printing says "Started printing";
    ///  * `printing -> offline` followed by `offline -> printing` is ONE line, "Lost contact for N; the print carried on";
    ///  * `offline -> printing` with no offline flag before it is "Back in contact; still printing" (a new segment after a
    ///    hub restart or a gap nobody saw), never "started";
    ///  * `printing -> offline` with nothing after it is "Lost contact with the printer".
    ///
    /// Pause-kind flags are skipped here: the caller words pauses itself, from the hub's own pause log where it has one.
    /// Every other flag is worded by `sentence(for:)`, unchanged.
    static func timeline(_ flags: [Recording.Flag]) -> [TimelineLine] {
        let sorted = flags.enumerated().sorted { ($0.element.at, $0.offset) < ($1.element.at, $1.offset) }.map(\.element)
        func suffix(_ l: Int?) -> String { l.map { " (layer \($0))" } ?? "" }
        func isPrinting(_ t: String) -> Bool { t == "printing" || t == "running" }
        var out: [TimelineLine] = []
        var consumed = Set<Int>()
        var startedSaid = false
        for (i, f) in sorted.enumerated() {
            if consumed.contains(i) || f.kind == .pause { continue }
            let tone: JobDetail.Tone = f.kind == .error ? .bad : f.kind == .ai ? .info : .neutral
            guard let (from, to) = transition(f) else {
                if let t = sentence(for: f) { out.append(.init(at: f.at, text: t + suffix(f.layer), tone: tone)) }
                continue
            }
            if to == "offline" {
                // The next state change decides whether this was a gap in the record or the end of contact.
                let next = sorted.indices.dropFirst(i + 1).first { transition(sorted[$0]) != nil }
                if let j = next, let (nf, nt) = transition(sorted[j]), nf == "offline", isPrinting(nt) || nt == "paused" {
                    let gap = lostContactWords(sorted[j].at.timeIntervalSince(f.at))
                    let layer = sorted[j].layer ?? f.layer
                    if isPrinting(nt) {
                        consumed.insert(j)
                        out.append(.init(at: f.at, text: "Lost contact for \(gap); the print carried on" + suffix(layer), tone: .neutral))
                    } else {
                        out.append(.init(at: f.at, text: "Lost contact for \(gap); the printer was paused when it came back" + suffix(layer), tone: .neutral))
                    }
                } else {
                    out.append(.init(at: f.at, text: "Lost contact with the printer" + suffix(f.layer), tone: .neutral))
                }
                continue
            }
            if isPrinting(to) {
                if from == "offline" {
                    out.append(.init(at: f.at, text: "Back in contact; still printing" + suffix(f.layer), tone: .neutral))
                } else if from == "paused" {
                    out.append(.init(at: f.at, text: "Resumed" + suffix(f.layer), tone: .neutral))
                } else if !startedSaid {
                    out.append(.init(at: f.at, text: "Started printing" + suffix(f.layer), tone: .neutral))
                } else {
                    out.append(.init(at: f.at, text: "Printing again" + suffix(f.layer), tone: .neutral))
                }
                startedSaid = true
                continue
            }
            if let t = sentence(for: f) { out.append(.init(at: f.at, text: t + suffix(f.layer), tone: tone)) }
        }
        return out
    }

    // MARK: Counting and casing

    /// "once", "twice", "3 times". Said the way a person says it.
    static func times(_ n: Int) -> String {
        switch n {
        case ..<1: return "no times"
        case 1: return "once"
        case 2: return "twice"
        default: return "\(n) times"
        }
    }

    /// The printer's sentence with a capital at the front and nothing else touched. A driver writes
    /// "filament ran out on head 3" and that is the sentence; only its first letter is ours.
    static func sentenceCase(_ s: String) -> String {
        let t = s.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let first = t.first else { return t }
        // Already capitalised, or starts with something that has no case (a code, a number): leave it alone.
        guard first.isLowercase else { return t }
        return first.uppercased() + t.dropFirst()
    }
}
