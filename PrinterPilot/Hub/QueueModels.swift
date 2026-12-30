import Foundation

// The print queue (docs/HUB-API-CONTRACT.md, "Queue"). A queue is a list of what to print NEXT. It never starts a
// print by itself: a printer cannot know its bed is clear, so when one is free the hub says so (`ready`) and the
// customer starts the job with one tap. Keys are snake_case.

/// How far a Start has got. The hub keeps this in memory; the queue entry is the durable part.
struct QueueTransfer: Codable, Hashable {
    enum State: String, Codable {
        case checking, uploading, starting, started, refused, failed
        /// A state this app does not know. Treated as finished, so the screen can never poll forever.
        case unknown

        init(from decoder: Decoder) throws {
            let raw = try decoder.singleValueContainer().decode(String.self)
            self = State(rawValue: raw) ?? .unknown
        }
    }

    var entryId: String
    var printerId: String
    var printerName: String
    var fileName: String
    var state: State
    var sentBytes: Int
    var totalBytes: Int
    var freeBytes: Int?
    var reason: String
    var fix: String
    /// What the pre-flight check found. Carried on the transfer as well as on a refusal, so a warning or a
    /// skipped check still reaches the screen on a send that went ahead.
    var preflight: Preflight?

    var isActive: Bool { state == .checking || state == .uploading || state == .starting }
    var progress: Double { totalBytes > 0 ? min(max(Double(sentBytes) / Double(totalBytes), 0), 1) : 0 }

    init(entryId: String, printerId: String, printerName: String, fileName: String, state: State,
         sentBytes: Int = 0, totalBytes: Int = 0, freeBytes: Int? = nil, reason: String = "", fix: String = "",
         preflight: Preflight? = nil) {
        self.entryId = entryId; self.printerId = printerId; self.printerName = printerName; self.fileName = fileName
        self.state = state; self.sentBytes = sentBytes; self.totalBytes = totalBytes; self.freeBytes = freeBytes
        self.reason = reason; self.fix = fix; self.preflight = preflight
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        entryId = try c.decode(String.self, forKey: .entryId)
        printerId = try c.decode(String.self, forKey: .printerId)
        printerName = try c.decodeIfPresent(String.self, forKey: .printerName) ?? ""
        fileName = try c.decodeIfPresent(String.self, forKey: .fileName) ?? ""
        state = try c.decode(State.self, forKey: .state)
        sentBytes = try c.decodeIfPresent(Int.self, forKey: .sentBytes) ?? 0
        totalBytes = try c.decodeIfPresent(Int.self, forKey: .totalBytes) ?? 0
        freeBytes = try c.decodeIfPresent(Int.self, forKey: .freeBytes)
        reason = try c.decodeIfPresent(String.self, forKey: .reason) ?? ""
        fix = try c.decodeIfPresent(String.self, forKey: .fix) ?? ""
        preflight = try c.decodeIfPresent(Preflight.self, forKey: .preflight)
    }
}

struct QueueEntry: Codable, Hashable, Identifiable {
    struct PreparedFor: Codable, Hashable {
        var printerId: String
        var name: String
        var brand: String
        var model: String

        init(printerId: String, name: String, brand: String, model: String) {
            self.printerId = printerId; self.name = name; self.brand = brand; self.model = model
        }
        private enum CodingKeys: String, CodingKey { case printerId, name, brand, model }
        /// Only the printer id is essential. An entry missing a descriptive field used to fail the WHOLE queue as "this
        /// app and the hub don't match" (UX sweep); now it reads with that field blank.
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            printerId = try c.decode(String.self, forKey: .printerId)
            name = try c.decodeIfPresent(String.self, forKey: .name) ?? printerId
            brand = try c.decodeIfPresent(String.self, forKey: .brand) ?? ""
            model = try c.decodeIfPresent(String.self, forKey: .model) ?? ""
        }
    }
    /// Why the last Start did not happen, in the hub's own words. Stays on the entry until a Start works.
    struct Problem: Codable, Hashable {
        var reason: String
        var fix: String
    }

    /// What sort of thing the row is. `file` and `printer_file` can be started; `model` and `link` have to be prepared first.
    enum Kind: String, Codable, Hashable {
        case file, printerFile = "printer_file", model, link
        init(from decoder: Decoder) throws {
            let raw = (try? decoder.singleValueContainer().decode(String.self)) ?? "file"
            self = Kind(rawValue: raw) ?? .file
        }
    }

    var id: String
    var name: String
    var sizeBytes: Int
    /// nil = any printer that can print it. On a hub with named queues this is the queue's printer when it has exactly one.
    var targetPrinter: String?
    var preparedFor: PreparedFor?
    var adaptJob: String?
    var addedAt: Date?
    var problem: Problem?
    var transfer: QueueTransfer?
    // Named queues. Every one is optional or defaulted: an older hub sends none of them.
    var kind: Kind
    /// The queue this row is in. Empty from a hub that has no named queues.
    var queueId: String
    var startable: Bool
    var libraryId: String?
    var printerPath: String?
    /// Where the hub keeps a file job's own copy (hub): what its layers are opened from.
    var filePath: String?
    var url: String?
    var site: String?
    var thumbnailUrl: String?
    var plan: EntryPlan?
    /// WHY THIS JOB CANNOT START YET, in the hub's own words ("SV08 Max is offline"), when the hub says (review C9). Optional:
    /// a hub that does not send it leaves the row as it was.
    var blockedReason: String?
    /// THIS JOB CANNOT START AS IT IS, AND ITS QUEUE WAITS BEHIND IT (decision 3b: the queue never skips a refused job). The row
    /// carries the hub's reason and its fix button; there is no "skip to the next job". nil from a hub that does not send it, and for
    /// every job that can start.
    var stuck: Stuck?
    /// READY MEANS LOADED: the hub sends a prepared file to its printer when it is queued, not at start. nil from an older hub, or
    /// a job for no single printer.
    var loaded: Loaded?
    /// The printer printing this very file right now (started from the printer's own screen, say). The row is then
    /// not offered as ready: the Now row is that print.
    var printingNow: String?
    /// NEVER A DEAD END (hub): on a free printer PrinterPilot cannot start (a Bambu A1; an H3C refusing unsigned
    /// commands), the hub's words for starting it on the printer's own screen. nil when the app can start it.
    var startOnPrinter: String?
    /// The same, in two parts (hub): just the steps on the printer's screen, and how to let PrinterPilot start it instead. The Jobs row says
    /// neither (a six-line paragraph on every row); the start sheet says each once.
    var startOnPrinterSteps: String?
    var startFromApp: String?

    /// Where the hub's copy of a ready file stands on its printer (`loaded`, hub).
    struct Loaded: Codable, Hashable {
        var state: String
        var printerId: String?
        var printerName: String?
        var sentence: String?
        var sentBytes: Int?
        var totalBytes: Int?
        var isOnPrinter: Bool { state == "on_printer" }
        var isSending: Bool { state == "sending" }
        var failed: Bool { state == "failed" }
        init(state: String, printerId: String? = nil, printerName: String? = nil, sentence: String? = nil,
             sentBytes: Int? = nil, totalBytes: Int? = nil) {
            self.state = state; self.printerId = printerId; self.printerName = printerName; self.sentence = sentence
            self.sentBytes = sentBytes; self.totalBytes = totalBytes
        }
        private enum CodingKeys: String, CodingKey { case state, printerId, printerName, sentence, sentBytes, totalBytes }
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            state = (try? c.decodeIfPresent(String.self, forKey: .state)) ?? ""
            printerId = try? c.decodeIfPresent(String.self, forKey: .printerId)
            printerName = try? c.decodeIfPresent(String.self, forKey: .printerName)
            sentence = try? c.decodeIfPresent(String.self, forKey: .sentence)
            sentBytes = try? c.decodeIfPresent(Int.self, forKey: .sentBytes)
            totalBytes = try? c.decodeIfPresent(Int.self, forKey: .totalBytes)
        }
    }

    /// `stuck` on a queue row (`GET /v1/queue`, hub). `fixAction` names the fix button: `prepare_again` opens the model page
    /// for that printer, `remove` takes the job off the queue. An action this app does not know draws no fix button (Remove
    /// from queue is always on the row).
    struct Stuck: Codable, Hashable {
        enum FixAction: Equatable, Hashable { case prepareAgain, retry, remove, unknown(String) }
        var reason: String
        var fix: String
        var fixActionRaw: String
        var fixAction: FixAction {
            switch fixActionRaw {
            case "prepare_again": return .prepareAgain
            // A refused Start that can simply be tried again (hub): "Try again" is the queue's own Start.
            case "retry": return .retry
            case "remove": return .remove
            default: return .unknown(fixActionRaw)
            }
        }
        init(reason: String, fix: String = "", fixAction: String = "remove") {
            self.reason = reason; self.fix = fix; self.fixActionRaw = fixAction
        }
        private enum CodingKeys: String, CodingKey { case reason, fix, fixActionRaw = "fixAction" }
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            reason = (try? c.decodeIfPresent(String.self, forKey: .reason)) ?? ""
            fix = (try? c.decodeIfPresent(String.self, forKey: .fix)) ?? ""
            fixActionRaw = (try? c.decodeIfPresent(String.self, forKey: .fixActionRaw)) ?? ""
        }
    }

    /// A model or link that has to be prepared before it can print. Never started from here.
    var needsPreparing: Bool { kind == .model || kind == .link }

    init(id: String, name: String, sizeBytes: Int, targetPrinter: String? = nil, preparedFor: PreparedFor? = nil,
         adaptJob: String? = nil, addedAt: Date? = nil, problem: Problem? = nil, transfer: QueueTransfer? = nil,
         kind: Kind = .file, queueId: String = "", startable: Bool? = nil, libraryId: String? = nil,
         printerPath: String? = nil, url: String? = nil, site: String? = nil, thumbnailUrl: String? = nil,
         plan: EntryPlan? = nil, blockedReason: String? = nil, stuck: Stuck? = nil, loaded: Loaded? = nil,
         printingNow: String? = nil) {
        self.id = id; self.name = name; self.sizeBytes = sizeBytes; self.targetPrinter = targetPrinter
        self.preparedFor = preparedFor; self.adaptJob = adaptJob; self.addedAt = addedAt
        self.problem = problem; self.transfer = transfer
        self.kind = kind; self.queueId = queueId; self.startable = startable ?? !(kind == .model || kind == .link)
        self.libraryId = libraryId; self.printerPath = printerPath; self.url = url; self.site = site
        self.thumbnailUrl = thumbnailUrl; self.plan = plan; self.blockedReason = blockedReason
        self.stuck = stuck; self.loaded = loaded; self.printingNow = printingNow
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decode(String.self, forKey: .name)
        sizeBytes = try c.decodeIfPresent(Int.self, forKey: .sizeBytes) ?? 0
        targetPrinter = try c.decodeIfPresent(String.self, forKey: .targetPrinter)
        preparedFor = try c.decodeIfPresent(PreparedFor.self, forKey: .preparedFor)
        adaptJob = try c.decodeIfPresent(String.self, forKey: .adaptJob)
        addedAt = try c.decodeIfPresent(Date.self, forKey: .addedAt)
        problem = try c.decodeIfPresent(Problem.self, forKey: .problem)
        transfer = try c.decodeIfPresent(QueueTransfer.self, forKey: .transfer)
        kind = try c.decodeIfPresent(Kind.self, forKey: .kind) ?? .file
        queueId = try c.decodeIfPresent(String.self, forKey: .queueId) ?? ""
        startable = try c.decodeIfPresent(Bool.self, forKey: .startable) ?? !(kind == .model || kind == .link)
        libraryId = try c.decodeIfPresent(String.self, forKey: .libraryId)
        printerPath = try c.decodeIfPresent(String.self, forKey: .printerPath)
        filePath = try? c.decodeIfPresent(String.self, forKey: .filePath)
        url = try c.decodeIfPresent(String.self, forKey: .url)
        site = try c.decodeIfPresent(String.self, forKey: .site)
        thumbnailUrl = try c.decodeIfPresent(String.self, forKey: .thumbnailUrl)
        plan = try? c.decodeIfPresent(EntryPlan.self, forKey: .plan)
        let why = (try? c.decodeIfPresent(String.self, forKey: .blockedReason))??.trimmingCharacters(in: .whitespacesAndNewlines)
        blockedReason = (why?.isEmpty ?? true) ? nil : why
        // A stuck entry with no reason is not something the row can say, so it is read as not stuck.
        let st = (try? c.decodeIfPresent(Stuck.self, forKey: .stuck)) ?? nil
        stuck = (st?.reason.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ?? true) ? nil : st
        loaded = (try? c.decodeIfPresent(Loaded.self, forKey: .loaded)) ?? nil
        let now = (try? c.decodeIfPresent(String.self, forKey: .printingNow)) ?? nil
        printingNow = (now?.isEmpty ?? true) ? nil : now
        let onScreen = (try? c.decodeIfPresent(String.self, forKey: .startOnPrinter)) ?? nil
        startOnPrinter = (onScreen?.isEmpty ?? true) ? nil : onScreen
        let steps = (try? c.decodeIfPresent(String.self, forKey: .startOnPrinterSteps)) ?? nil
        startOnPrinterSteps = (steps?.isEmpty ?? true) ? nil : steps
        let fromApp = (try? c.decodeIfPresent(String.self, forKey: .startFromApp)) ?? nil
        startFromApp = (fromApp?.isEmpty ?? true) ? nil : fromApp
    }
}

/// What the hub worked out for one row: the printer that would most likely take it, how long and how much, and what the
/// colours and the reels loaded there mean for it. Every field is optional: a row the hub could not work out says so by
/// leaving things out, and the screen then says less rather than guessing.
struct EntryPlan: Codable, Hashable {
    struct Colour: Codable, Hashable {
        var hex: String?; var type: String?
        /// That colour's share of the print, and its plain name ("light blue"), from a hub that reads them.
        var grams: Double? = nil; var name: String? = nil
    }
    struct Loaded: Codable, Hashable { var hex: String?; var type: String?; var name: String? }
    struct Match: Codable, Hashable { var band: String? }
    struct ColourRow: Codable, Hashable {
        var need: Colour
        var slot: Int?
        var loaded: Loaded?
        var match: Match?
        /// True: the reel matched here carries no tag, so its colour is not known. Shown as "not sure", never as a match.
        var uncertain: Bool? = nil
    }
    struct Colours: Codable, Hashable {
        var rows: [ColourRow]
        var warning: String?
        var note: String?
        init(rows: [ColourRow] = [], warning: String? = nil, note: String? = nil) { self.rows = rows; self.warning = warning; self.note = note }
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            rows = try c.decodeIfPresent([ColourRow].self, forKey: .rows) ?? []
            warning = try c.decodeIfPresent(String.self, forKey: .warning)
            note = try c.decodeIfPresent(String.self, forKey: .note)
        }
    }
    struct Filament: Codable, Hashable { var verdict: String?; var sentence: String? }

    var printerId: String?
    var printerName: String?
    var timeS: Int?
    var timeBasis: String?
    var grams: Double?
    var startsAt: Date?
    var doneAt: Date?
    var colours: Colours?
    var fit: String?
    var filament: Filament?
    var needs: String?
    var warnings: [String]
    /// The highest bed temperature the file sets, in °C (hub). nil when unknown.
    var bedC: Double?

    init(printerId: String? = nil, printerName: String? = nil, timeS: Int? = nil, timeBasis: String? = nil,
         grams: Double? = nil, startsAt: Date? = nil, doneAt: Date? = nil, colours: Colours? = nil, fit: String? = nil,
         filament: Filament? = nil, needs: String? = nil, warnings: [String] = [], bedC: Double? = nil) {
        self.printerId = printerId; self.printerName = printerName; self.timeS = timeS; self.timeBasis = timeBasis
        self.grams = grams; self.startsAt = startsAt; self.doneAt = doneAt; self.colours = colours; self.fit = fit
        self.filament = filament; self.needs = needs; self.warnings = warnings; self.bedC = bedC
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        printerId = try c.decodeIfPresent(String.self, forKey: .printerId)
        printerName = try c.decodeIfPresent(String.self, forKey: .printerName)
        timeS = try c.decodeIfPresent(Int.self, forKey: .timeS)
        timeBasis = try c.decodeIfPresent(String.self, forKey: .timeBasis)
        grams = try c.decodeIfPresent(Double.self, forKey: .grams)
        startsAt = try? c.decodeIfPresent(Date.self, forKey: .startsAt)
        doneAt = try? c.decodeIfPresent(Date.self, forKey: .doneAt)
        colours = try? c.decodeIfPresent(Colours.self, forKey: .colours)
        fit = try c.decodeIfPresent(String.self, forKey: .fit)
        filament = try? c.decodeIfPresent(Filament.self, forKey: .filament)
        needs = try c.decodeIfPresent(String.self, forKey: .needs)
        warnings = try c.decodeIfPresent([String].self, forKey: .warnings) ?? []
        bedC = try? c.decodeIfPresent(Double.self, forKey: .bedC)
    }

    /// Every sentence worth showing for this row, once each, in plain text.
    var allWarnings: [String] {
        var out: [String] = []
        for w in warnings where !w.isEmpty && !out.contains(w) { out.append(w) }
        return out
    }
}

/// One named queue: where it prints, and its jobs' ids in print order.
struct QueueInfo: Codable, Hashable, Identifiable {
    var id: String
    var name: String
    /// Printer ids. Empty when `allPrinters`.
    var printers: [String]
    var allPrinters: Bool
    var entryIds: [String]
    var implicit: Bool

    init(id: String, name: String, printers: [String] = [], allPrinters: Bool = false, entryIds: [String] = [], implicit: Bool = false) {
        self.id = id; self.name = name; self.printers = printers; self.allPrinters = allPrinters
        self.entryIds = entryIds; self.implicit = implicit
    }
    private enum CodingKeys: String, CodingKey { case id, name, printers, allPrinters, entryIds, implicit }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decodeIfPresent(String.self, forKey: .name) ?? ""
        // `printers` is a list of ids, or the word "all".
        var all = try c.decodeIfPresent(Bool.self, forKey: .allPrinters) ?? false
        if let list = try? c.decodeIfPresent([String].self, forKey: .printers) { printers = list }
        else {
            printers = []
            if let word = try? c.decodeIfPresent(String.self, forKey: .printers), word == "all" { all = true }
        }
        allPrinters = all
        entryIds = try c.decodeIfPresent([String].self, forKey: .entryIds) ?? []
        implicit = try c.decodeIfPresent(Bool.self, forKey: .implicit) ?? false
    }
    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(id, forKey: .id); try c.encode(name, forKey: .name)
        if allPrinters { try c.encode("all", forKey: .printers) } else { try c.encode(printers, forKey: .printers) }
        try c.encode(allPrinters, forKey: .allPrinters); try c.encode(entryIds, forKey: .entryIds)
        try c.encode(implicit, forKey: .implicit)
    }
}

struct QueueForecast: Codable, Hashable {
    struct PerQueue: Codable, Hashable {
        var queueId: String
        var doneBy: Date?
        /// When the jobs that CAN be timed finish, set even when `doneBy` is null because some job is not prepared or not timed yet.
        var timedDoneBy: Date?
        var unknown: Int
        var note: String?
        init(queueId: String, doneBy: Date? = nil, timedDoneBy: Date? = nil, unknown: Int = 0, note: String? = nil) {
            self.queueId = queueId; self.doneBy = doneBy; self.timedDoneBy = timedDoneBy; self.unknown = unknown; self.note = note
        }
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            queueId = try c.decode(String.self, forKey: .queueId)
            doneBy = try? c.decodeIfPresent(Date.self, forKey: .doneBy)
            timedDoneBy = try? c.decodeIfPresent(Date.self, forKey: .timedDoneBy)
            unknown = try c.decodeIfPresent(Int.self, forKey: .unknown) ?? 0
            note = try c.decodeIfPresent(String.self, forKey: .note)
        }
    }
    struct PerPrinter: Codable, Hashable {
        var printerId: String
        var entryIds: [String]
        var nextEntryId: String?
        var doneBy: Date?
        var note: String?
        init(printerId: String, entryIds: [String] = [], nextEntryId: String? = nil, doneBy: Date? = nil, note: String? = nil) {
            self.printerId = printerId; self.entryIds = entryIds; self.nextEntryId = nextEntryId
            self.doneBy = doneBy; self.note = note
        }
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            printerId = try c.decode(String.self, forKey: .printerId)
            entryIds = try c.decodeIfPresent([String].self, forKey: .entryIds) ?? []
            nextEntryId = try c.decodeIfPresent(String.self, forKey: .nextEntryId)
            doneBy = try? c.decodeIfPresent(Date.self, forKey: .doneBy)
            note = try c.decodeIfPresent(String.self, forKey: .note)
        }
    }
    var queues: [PerQueue]
    var printers: [PerPrinter]
    /// The one sentence that says what the times assume. Shown once on screen.
    var basis: String
    var asOf: Date?

    init(queues: [PerQueue] = [], printers: [PerPrinter] = [], basis: String = "", asOf: Date? = nil) {
        self.queues = queues; self.printers = printers; self.basis = basis; self.asOf = asOf
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        queues = try c.decodeIfPresent([PerQueue].self, forKey: .queues) ?? []
        printers = try c.decodeIfPresent([PerPrinter].self, forKey: .printers) ?? []
        basis = try c.decodeIfPresent(String.self, forKey: .basis) ?? ""
        asOf = try? c.decodeIfPresent(Date.self, forKey: .asOf)
    }
}

/// "SV08 Max is free. Start Owl Nightlight?" The hub writes the sentence; the app shows it as it is.
struct QueueReady: Codable, Hashable, Identifiable {
    var printerId: String
    var printerName: String
    var entryId: String
    var entryName: String
    var message: String
    /// The queue the job is from (named queues). Empty from an older hub.
    var queueId: String = ""
    var queueName: String = ""
    var id: String { "\(printerId)/\(entryId)" }

    init(printerId: String, printerName: String, entryId: String, entryName: String, message: String,
         queueId: String = "", queueName: String = "") {
        self.printerId = printerId; self.printerName = printerName; self.entryId = entryId
        self.entryName = entryName; self.message = message; self.queueId = queueId; self.queueName = queueName
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        printerId = try c.decode(String.self, forKey: .printerId)
        printerName = try c.decodeIfPresent(String.self, forKey: .printerName) ?? ""
        entryId = try c.decode(String.self, forKey: .entryId)
        entryName = try c.decodeIfPresent(String.self, forKey: .entryName) ?? ""
        message = try c.decodeIfPresent(String.self, forKey: .message) ?? ""
        queueId = try c.decodeIfPresent(String.self, forKey: .queueId) ?? ""
        queueName = try c.decodeIfPresent(String.self, forKey: .queueName) ?? ""
    }

    /// THE SENTENCE FOR THE READY CARD, worded from the fields rather than the hub's string, so the file is named by the one
    /// name rule (`PrintName`: underscores are spaces) and can WRAP at a word. The hub's version carried the raw file name, a
    /// single unbroken word that ended the line "Start Dragon,…".
    var displayMessage: String {
        let name = PrintName.of(file: entryName).title
        guard !printerName.isEmpty, !entryName.isEmpty else { return message }
        return "\(printerName) is free. Start \(name)?"
    }
}

private struct LossyQueueEntry: Decodable {
    let value: QueueEntry?
    init(from decoder: Decoder) throws { value = try? QueueEntry(from: decoder) }
}

struct QueueSnapshot: Codable, Hashable {
    var entries: [QueueEntry]
    var ready: [QueueReady]
    /// Empty from a hub that has no named queues (then `QueueSections.group` makes one of all the entries).
    var queues: [QueueInfo]
    var forecast: QueueForecast?
    /// The id of the queue a create just made.
    var created: String?

    init(entries: [QueueEntry] = [], ready: [QueueReady] = [], queues: [QueueInfo] = [], forecast: QueueForecast? = nil,
         created: String? = nil) {
        self.entries = entries; self.ready = ready; self.queues = queues; self.forecast = forecast; self.created = created
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        // One job the app cannot read must not hide every other job (UX sweep): unreadable rows are left out, the rest are
        // kept.
        entries = (try c.decodeIfPresent([LossyQueueEntry].self, forKey: .entries) ?? []).compactMap(\.value)
        ready = try c.decodeIfPresent([QueueReady].self, forKey: .ready) ?? []
        queues = try c.decodeIfPresent([QueueInfo].self, forKey: .queues) ?? []
        forecast = try? c.decodeIfPresent(QueueForecast.self, forKey: .forecast)
        created = try? c.decodeIfPresent(String.self, forKey: .created)
    }
}

/// A prepared file that is ready to queue and not queued yet.
struct QueueCandidate: Codable, Hashable, Identifiable {
    var adaptJob: String
    var name: String
    var printerId: String
    var printerName: String
    var sizeBytes: Int
    var id: String { adaptJob }
}

struct AddToQueueRequest: Encodable, Equatable {
    /// A file the adapt flow prepared. nil when the request is for a G-code file chosen on the Mac (`path`).
    var adaptJob: String?
    /// nil = any printer that can print it (the key is left out).
    var printer: String?
    var name: String?
    /// A G-code file already on the hub's Mac, from the file browser. Needs `preparedFor`.
    var path: String? = nil
    /// The printer the G-code was sliced for. The hub will not guess: a file made for one machine can damage another.
    var preparedFor: String? = nil
    /// A queue id. Wins over `printer`; neither means the All printers queue.
    var queue: String? = nil
    /// A Library model (a G-code file is queued ready; anything else as "not prepared yet").
    var libraryId: String? = nil
    /// A file on a printer: started where it is, never uploaded.
    var printerFile: PrinterFileRef? = nil
    /// A MakerWorld or Printables page.
    var url: String? = nil
    var title: String? = nil
    var thumbnailUrl: String? = nil
    /// The model row a just-prepared file takes the place of (its position and its queue).
    var replaces: String? = nil

    struct PrinterFileRef: Encodable, Equatable { var printer: String; var path: String }
}

struct QueueOrderRequest: Encodable, Equatable {
    var order: [String]
    /// The queue being reordered. nil = the older whole-list form.
    var queue: String? = nil
}

/// `PATCH /v1/queue/{id}`: move a job to another queue (it goes last) and/or rename it.
struct QueueEntryEdit: Encodable, Equatable { var queue: String? = nil; var name: String? = nil }

/// Where a queue prints: the word "all", or a list of printer ids.
enum QueueLinks: Encodable, Equatable {
    case all
    case printers([String])
    func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        switch self {
        case .all: try c.encode("all")
        case .printers(let ids): try c.encode(ids)
        }
    }
}
struct QueueCreateRequest: Encodable, Equatable { var name: String; var printers: QueueLinks }
struct QueueEditRequest: Encodable, Equatable { var name: String? = nil; var printers: QueueLinks? = nil }
/// `sendAnyway` overrides a PRE-FLIGHT stop and nothing else: it does not make room on a full printer and does
/// not reach one that is offline. It is only ever sent after the customer has been shown what they are
/// overruling, so the app never asks anyone to agree to something it has not spelt out.
struct QueueStartRequest: Encodable, Equatable {
    var printer: String?
    var sendAnyway: Bool = false
    // THE MAPPED START on a multi-tool Bambu (the H3C, HUB-API-EXTENSIONS §8b). All three are nil on every ordinary
    // start, and a nil optional is OMITTED by the synthesised encoder, so the plain body stays byte-for-byte
    // `{"printer":..., "send_anyway":...}`. Pinned by `H3CQueueStartRequestTests`.
    /// True only once the customer has looked at the tray screen and pressed Start.
    var mappingConfirmed: Bool? = nil
    /// Filament number (as a string, the wire's own key) -> tray slot.
    var trays: [String: Int]? = nil
    /// True only after the customer said "use these colours" to a colour that does not match. Never a material.
    var allowColourMismatch: Bool? = nil

    /// The mapped start's body. Every key is spelt out, so the hub never has to guess what an absent one meant.
    static func mapped(printer: String?, sendAnyway: Bool, trays: [String: Int], allowColourMismatch: Bool) -> QueueStartRequest {
        QueueStartRequest(printer: printer, sendAnyway: sendAnyway, mappingConfirmed: true, trays: trays,
                          allowColourMismatch: allowColourMismatch)
    }
}

/// A refusal from the queue routes. `reason` and `fix` are the hub's plain-English words, shown as they are.
struct QueueFailure: Error, Equatable {
    var status: Int
    var reason: String
    var fix: String
    /// Present only when the hub refused because the PRE-FLIGHT check found something. That refusal is the one
    /// the customer can overrule, so the screen needs to tell it apart from a refusal it cannot.
    var preflight: Preflight?
    /// The hub refused an ordinary start because this printer needs the customer to confirm which tray each colour
    /// comes from (`needs_tray_confirmation`). The app answers by opening the tray screen, never with a dead end.
    var needsTrayConfirmation = false
    /// The refusal was ONLY that a chosen tray's colour differs (`colour_mismatch`): the one tray refusal the customer
    /// can overrule, by saying to use that colour anyway. A different material is never overrulable and never sets this.
    var colourMismatch = false
    /// Which filament and tray the hub was talking about, when it said.
    var filament: Int?
    var slot: Int?
    var message: String { [reason, fix].filter { !$0.isEmpty }.joined(separator: " ") }
    /// Can the customer send it anyway? Only a PRE-FLIGHT stop. A full printer or an unreachable one is not
    /// something agreeing can fix, and offering a button that cannot work is worse than offering none.
    ///
    /// BOTH HALVES ARE LOAD-BEARING, and the status half was added after a mutation test showed the guard was
    /// protected by coincidence rather than by itself. Checking only `blocked` relied on the hub never
    /// attaching a report to any other kind of refusal -- true today, because free space is checked before
    /// pre-flight runs, but nothing in the app enforced it. If a report ever rode along on a 507, the app
    /// would have offered "Send anyway" on a full printer, where the hub refuses the override by design
    /// (`test_send_anyway_does_not_get_past_a_full_printer`). Now it cannot.
    var canSendAnyway: Bool { status == Self.preflightStopStatus && preflight?.blocked == true }

    /// The one status that means "pre-flight found something that will stop this print" (`412`, from
    /// `QueueService.start`). Named so the pairing with the hub is visible rather than a bare number.
    static let preflightStopStatus = 412
}

/// What the hub found when it checked the file against the printer, just before sending it.
///
/// Three buckets, and `skipped` is deliberately NOT one of the severities: a check that could not run did not
/// pass, and showing it as a warning would claim a problem where there is only an unknown.
struct Preflight: Codable, Hashable {
    struct Finding: Codable, Hashable, Identifiable {
        var check: String
        var severity: String
        /// What IS wrong, in one plain sentence.
        var sentence: String
        /// What to do about it. Never empty on a stop or a warning.
        var fix: String
        var id: String { check }
    }

    var blocked: Bool
    /// One line. A clean file is one short sentence, not a wall of ticks.
    var headline: String
    var stop: [Finding]
    var look: [Finding]
    var skipped: [Finding]

    init(blocked: Bool = false, headline: String = "", stop: [Finding] = [],
         look: [Finding] = [], skipped: [Finding] = []) {
        self.blocked = blocked; self.headline = headline
        self.stop = stop; self.look = look; self.skipped = skipped
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        blocked = try c.decodeIfPresent(Bool.self, forKey: .blocked) ?? false
        headline = try c.decodeIfPresent(String.self, forKey: .headline) ?? ""
        stop = try c.decodeIfPresent([Finding].self, forKey: .stop) ?? []
        look = try c.decodeIfPresent([Finding].self, forKey: .look) ?? []
        skipped = try c.decodeIfPresent([Finding].self, forKey: .skipped) ?? []
    }

    /// Everything worth showing after a send that WENT AHEAD: the warnings, then what could not be checked.
    var notesAfterSending: [Finding] { look + skipped }
}

// MARK: - Words

/// Everything the Queue screen says about an entry, in one place so no internal token reaches the screen.
/// "Slice it again" / "Prepare it again": the words the hub uses when a file must be made again before it can print (the 50°C
/// bed floor, `hub/bed_floor.py`; a queue plan that fits none of the printers, `hub/queue_plan.py`). Wherever they appear the
/// row offers the Prepare flow for the model (review C7, C8, C25). THE BED FLOOR ITSELF IS UNCHANGED: this only finds the words.
enum PrepareAgainText {
    private static let asks = ["slice it again", "slice again", "prepare it again", "prepare again", "re-slice", "reslice"]

    static func asks(_ text: String?) -> Bool {
        guard let t = text?.lowercased() else { return false }
        return asks.contains { t.contains($0) }
    }

    /// The hub's 50°C bed-floor refusal (`bed_floor.refusal`): a Start can only repeat it, so it never offers one.
    static func isBedFloor(_ text: String?) -> Bool {
        guard let t = text?.lowercased() else { return false }
        return t.contains("bed under 50")
    }

    /// Does this queue row ask to be made again, by its kept problem or by a warning on its plan?
    static func asks(entry e: QueueEntry, startProblem: String? = nil) -> Bool {
        let texts = [startProblem, e.problem.map { "\($0.reason) \($0.fix)" }] + (e.plan?.allWarnings ?? []).map { Optional($0) }
        return texts.contains { asks($0) || isBedFloor($0) }
    }

    static func isBedFloor(entry e: QueueEntry, startProblem: String? = nil) -> Bool {
        isBedFloor(startProblem) || isBedFloor(e.problem.map { "\($0.reason) \($0.fix)" })
            || isBedFloor(e.transfer.map { "\($0.reason) \($0.fix)" })
    }
}

/// Which Library model a queued file was made from, so "Prepare again" can open it (review C7). Its own Library id first, then
/// the file's name matched the way the rest of the app matches it (`LibraryMatch`). nil: the app cannot find it.
enum PrepareAgain {
    /// The MODEL a queued file was made from: something that can be sliced again. A Library entry that is itself a G-code is not
    /// one (maker test: the page opened on a G-code, said "Size: Not known", showed a white dot for a green print and "Couldn't
    /// open this model"), so it is never returned.
    static func source(for e: QueueEntry, library: [LibraryItem]) -> LibraryItem? {
        if let id = e.libraryId, let item = library.first(where: { $0.id == id }), let path = item.path,
           !isGcode(path) { return item }
        guard let m = LibraryMatch.find(file: e.name, in: library.filter { !isGcode($0.path ?? "") }),
              m.path != nil else { return nil }
        return m
    }

    /// A sliced file (G-code, or a Bambu `.gcode.3mf`), not a model.
    static func isGcode(_ path: String) -> Bool {
        let p = path.lowercased()
        return [".gcode", ".gco", ".gc", ".bgcode", ".gcode.3mf"].contains { p.hasSuffix($0) }
    }
}

/// "Print on a different printer" from a queued job: every other printer, with what it is doing and, when it can't take the job
/// now, why. Greyed rows stay visible so he can see where everything is. Pure, so tests pin the words.
enum PrintElsewherePick {
    struct Row: Equatable, Identifiable {
        let id: String
        let name: String
        /// "Ready", "Printing", "Offline", "Needs you".
        let state: String
        /// nil when it can take the job now; else the plain reason.
        let why: String?
        var can: Bool { why == nil }
    }

    static func row(_ p: Printer, needsYou: Bool = false) -> Row {
        if p.isOffline {
            return Row(id: p.id, name: p.name, state: "Offline", why: "\(p.name) isn't answering, so it can't take a print now.")
        }
        switch p.state {
        case .printing:
            let what = p.job.map { " \(PrintName.of($0).title)" } ?? ""
            return Row(id: p.id, name: p.name, state: "Printing",
                       why: "Busy printing\(what). Pick it once that print is done.")
        case .paused:
            return Row(id: p.id, name: p.name, state: "Needs you", why: "A print is paused on it. Deal with that first.")
        case .error:
            return Row(id: p.id, name: p.name, state: "Needs you", why: "It reports a problem. Clear it on the Printers tab first.")
        case .unknown:
            return Row(id: p.id, name: p.name, state: "Not known", why: "It hasn't said what it is doing yet.")
        case .idle, .complete, .cancelled, .offline:
            if needsYou {
                return Row(id: p.id, name: p.name, state: "Needs you", why: "It is waiting for you (see the Printers tab) first.")
            }
            return Row(id: p.id, name: p.name, state: "Ready", why: nil)
        }
    }

    /// Ready printers first, then the rest, each in the shared printer order.
    static func rows(_ printers: [Printer], excluding: String?, needsYou: Set<String> = []) -> [Row] {
        let rows = printers.filter { $0.id != excluding }.map { row($0, needsYou: needsYou.contains($0.id)) }
        return rows.filter(\.can) + rows.filter { !$0.can }
    }

    /// When the queued file has no model to make again: said once, at the top, and nothing can be picked.
    static func noModel(_ fileName: String, madeFor: String?) -> String {
        "\(fileName) is a finished file made for \(madeFor ?? "one printer"), and its original model isn't in your Library, "
            + "so it can't be made for another printer. Add the 3MF or STL to your Library, then try again."
    }

    static func request(path: String, name: String, row: Row) -> ModelPageRequest? {
        guard row.can else { return nil }
        return ModelPageRequest(path: path, name: name, printerId: row.id, choosesPrinter: true, subtitle: "For \(row.name)")
    }
}

enum QueueText {
    /// The colour note under a row's dots, or nil when there are no dots or a warning already says it (the hub puts the
    /// "isn't sure what's loaded" note in `warnings` too, and build 76 showed it twice on every H3C row).
    static func colourNoteToShow(_ plan: EntryPlan?) -> String? {
        guard let c = plan?.colours, !c.rows.isEmpty, let note = c.note?.trimmingCharacters(in: .whitespaces), !note.isEmpty
        else { return nil }
        return (plan?.allWarnings ?? []).contains { $0.contains(note) } ? nil : note
    }

    static func size(_ bytes: Int) -> String {
        let f = ByteCountFormatter()
        f.countStyle = .file
        f.allowedUnits = [.useKB, .useMB, .useGB]
        return f.string(fromByteCount: Int64(bytes))
    }

    /// Where this job will print.
    static func target(_ e: QueueEntry, printers: [Printer]) -> String {
        if let id = e.targetPrinter { return "Prints on \(printers.first { $0.id == id }?.name ?? e.preparedFor?.name ?? "the printer you picked")" }
        if let pf = e.preparedFor {
            let kind = [pf.brand, pf.model].filter { !$0.isEmpty }.joined(separator: " ")
            if !kind.isEmpty { return "Prints on any \(kind)" }
        }
        return "Prints on any printer that can take it"
    }

    /// One line for a transfer in flight or finished. Empty when there is nothing to say.
    static func transfer(_ t: QueueTransfer) -> String {
        switch t.state {
        case .checking: return "Checking there is room on \(t.printerName)."
        case .uploading: return "Sending to \(t.printerName), \(Format.percent(t.progress))."
        case .starting: return "Starting the print on \(t.printerName)."
        case .started: return "Started on \(t.printerName)."
        case .refused, .failed: return [t.reason, t.fix].filter { !$0.isEmpty }.joined(separator: " ")
        case .unknown: return ""
        }
    }

    /// What to show for an entry that did not start: the live transfer's words, else what the hub kept.
    static func problem(_ e: QueueEntry) -> String? {
        if let t = e.transfer, (t.state == .refused || t.state == .failed) {
            let s = transfer(t)
            if !s.isEmpty { return s }
        }
        guard let p = e.problem else { return nil }
        return [p.reason, p.fix].filter { !$0.isEmpty }.joined(separator: " ")
    }

    /// The sentence for an empty queue: what the queue is FOR, not only that it is empty.
    static let emptyTitle = "Nothing lined up yet"
    static let emptyMessage = "The queue is your list of what to print next. Add a file you have prepared, and when a printer is free, the app asks if you want to start it. It never starts a print on its own, because only you can see whether the bed is clear."
}


// MARK: - Opening a G-code file

/// `GET /v1/files/gcode`: what a G-code file is, which printer it says it was sliced for, and how well it suits EACH
/// of the customer's printers. Every field the hub could leave out is optional or defaulted: a hub one version
/// older answers a 404 (so the app asks the old question), and a hub one version newer must not break this.
struct GcodeInfo: Decodable, Equatable {
    struct Fit: Decodable, Equatable, Identifiable {
        var printerId: String
        var printerName: String
        /// `match`, `mismatch` or `unknown`. UNKNOWN IS NOT A PROBLEM: it means the file does not say.
        var fit: String
        var sentence: String
        /// What will go wrong, in words. Empty unless `fit == "mismatch"`.
        var consequence: String
        var fix: String
        var id: String { printerId }
        private enum CodingKeys: String, CodingKey { case printerId, printerName, fit, sentence, consequence, fix }
        var isMatch: Bool { fit == "match" }
        var isMismatch: Bool { fit == "mismatch" }

        init(printerId: String, printerName: String, fit: String, sentence: String = "", consequence: String = "",
             fix: String = "") {
            self.printerId = printerId; self.printerName = printerName; self.fit = fit
            self.sentence = sentence; self.consequence = consequence; self.fix = fix
        }
        init(from d: Decoder) throws {
            let c = try d.container(keyedBy: CodingKeys.self)
            printerId = try c.decode(String.self, forKey: .printerId)
            printerName = try c.decodeIfPresent(String.self, forKey: .printerName) ?? printerId
            fit = try c.decodeIfPresent(String.self, forKey: .fit) ?? "unknown"
            sentence = try c.decodeIfPresent(String.self, forKey: .sentence) ?? ""
            consequence = try c.decodeIfPresent(String.self, forKey: .consequence) ?? ""
            fix = try c.decodeIfPresent(String.self, forKey: .fix) ?? ""
        }
    }
    struct Preview: Decodable, Equatable {
        /// `ready`, `rendering`, `failed` or `none`.
        var state: String
        var sentence: String
        private enum CodingKeys: String, CodingKey { case state, sentence }
        init(state: String = "none", sentence: String = "") { self.state = state; self.sentence = sentence }
        init(from d: Decoder) throws {
            let c = try d.container(keyedBy: CodingKeys.self)
            state = try c.decodeIfPresent(String.self, forKey: .state) ?? "none"
            sentence = try c.decodeIfPresent(String.self, forKey: .sentence) ?? ""
        }
    }

    var name: String
    var slicedFor: String?
    var slicedForSentence: String
    var grams: Double?
    var timeS: Int?
    var layers: Int?
    var preview: Preview
    var printers: [Fit]
    private enum CodingKeys: String, CodingKey { case name, slicedFor, slicedForSentence, grams, timeS, layers, preview, printers }

    init(name: String = "", slicedFor: String? = nil, slicedForSentence: String = "", grams: Double? = nil,
         timeS: Int? = nil, layers: Int? = nil, preview: Preview = Preview(), printers: [Fit] = []) {
        self.name = name; self.slicedFor = slicedFor; self.slicedForSentence = slicedForSentence
        self.grams = grams; self.timeS = timeS; self.layers = layers; self.preview = preview; self.printers = printers
    }
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        name = try c.decodeIfPresent(String.self, forKey: .name) ?? ""
        slicedFor = try c.decodeIfPresent(String.self, forKey: .slicedFor)
        slicedForSentence = try c.decodeIfPresent(String.self, forKey: .slicedForSentence) ?? ""
        grams = try c.decodeIfPresent(Double.self, forKey: .grams)
        timeS = try c.decodeIfPresent(Int.self, forKey: .timeS)
        layers = try c.decodeIfPresent(Int.self, forKey: .layers)
        preview = try c.decodeIfPresent(Preview.self, forKey: .preview) ?? Preview()
        printers = try c.decodeIfPresent([Fit].self, forKey: .printers) ?? []
    }

    /// The ONE printer the file says it was made for, when there is exactly one. Two matches (two printers of the
    /// same model) is a real question for the customer, and none means the file does not say or it is not theirs.
    var onlyMatch: Fit? {
        let m = printers.filter(\.isMatch)
        return m.count == 1 ? m[0] : nil
    }
}
