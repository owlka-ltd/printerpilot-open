import Foundation

// Parity additions to the hub contract. Everything here is NOT in HUB-API-CONTRACT v1; each
// endpoint is specified in docs/HUB-API-EXTENSIONS.md so the hub can follow. Keys are snake_case.

// MARK: - Analytics (the daemon's ETA engine and speed/complexity profile)

struct SpeedGraphEntry: Codable, Hashable, Identifiable {
    var alpha: Double
    var layer: Int
    var optimalPct: Int
    /// "past", "current" or "future"
    var status: String
    var id: Int { layer }
}

struct EtaHistoryEntry: Codable, Hashable, Identifiable {
    var elapsedH: Double
    var finishStr: String
    /// Unix seconds.
    var finishTs: Double
    var progress: Double
    var remainingH: Double
    var id: Double { elapsedH }
}

struct PrinterAnalytics: Codable, Hashable {
    var speedGraph: [SpeedGraphEntry]
    var etaHistory: [EtaHistoryEntry]

    init(speedGraph: [SpeedGraphEntry] = [], etaHistory: [EtaHistoryEntry] = []) {
        self.speedGraph = speedGraph; self.etaHistory = etaHistory
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        speedGraph = try c.decodeIfPresent([SpeedGraphEntry].self, forKey: .speedGraph) ?? []
        etaHistory = try c.decodeIfPresent([EtaHistoryEntry].self, forKey: .etaHistory) ?? []
    }
    var isEmpty: Bool { speedGraph.isEmpty && etaHistory.isEmpty }
}

// MARK: - Object skip

struct PrintObjectsResponse: Codable, Hashable {
    struct Bed: Codable, Hashable { var width: Double; var height: Double }
    struct Object: Codable, Hashable {
        var name: String
        var center: [Double]
        var polygon: [[Double]]
        /// A name a person can read ("Dragon 3") and the object's number on the plate. Both are NEW hub fields and both are
        /// optional: an older hub sends neither and the app falls back to `shortName` and plate order.
        var label: String?
        var number: Int?
        init(name: String, center: [Double], polygon: [[Double]], label: String? = nil, number: Int? = nil) {
            self.name = name; self.center = center; self.polygon = polygon; self.label = label; self.number = number
        }
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: Keys.self)
            name = try c.decode(String.self, forKey: .name)
            center = try c.decode([Double].self, forKey: .center)
            polygon = try c.decodeIfPresent([[Double]].self, forKey: .polygon) ?? []
            // `try?` on purpose: a label or number of an unexpected shape must cost the decoration, never the whole plate.
            label = ((try? c.decodeIfPresent(String.self, forKey: .label)) ?? nil).flatMap { $0.trimmingCharacters(in: .whitespaces).isEmpty ? nil : $0 }
            number = (try? c.decodeIfPresent(Int.self, forKey: .number)) ?? nil
        }
        enum Keys: String, CodingKey { case name, center, polygon, label, number }
    }
    var bed: Bed?
    var currentObject: String?
    var excluded: [String]
    var objects: [Object]

    init(bed: Bed?, currentObject: String?, excluded: [String], objects: [Object]) {
        self.bed = bed; self.currentObject = currentObject; self.excluded = excluded; self.objects = objects
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        bed = try c.decodeIfPresent(Bed.self, forKey: .bed)
        currentObject = try c.decodeIfPresent(String.self, forKey: .currentObject)
        excluded = try c.decodeIfPresent([String].self, forKey: .excluded) ?? []
        objects = try c.decodeIfPresent([Object].self, forKey: .objects) ?? []
    }
}

/// An object on the bed, ready to draw.
struct PrintObject: Identifiable, Equatable {
    var id: String { name }
    let name: String
    let center: CGPoint
    let polygon: [CGPoint]
    var isExcluded: Bool
    var isCurrentlyPrinting: Bool
    /// The hub's readable name, when it sent one.
    var label: String? = nil
    /// The number drawn on the map and in the list, 1-based. Set by `from` (hub number or plate order).
    var number: Int = 0

    /// What a person calls it: the hub's label, else the name made short.
    var displayName: String { label ?? shortName }

    static func from(_ r: PrintObjectsResponse) -> [PrintObject] {
        let objs: [PrintObject] = r.objects.compactMap { o in
            guard o.center.count == 2 else { return nil }
            return PrintObject(
                name: o.name,
                center: CGPoint(x: o.center[0], y: o.center[1]),
                polygon: o.polygon.compactMap { $0.count == 2 ? CGPoint(x: $0[0], y: $0[1]) : nil },
                isExcluded: r.excluded.contains(o.name),
                isCurrentlyPrinting: o.name == r.currentObject,
                label: o.label)
        }
        // The hub's numbers are used only when EVERY object has one and no two share one: a half-numbered plate would
        // put two objects behind the same badge. Otherwise the plate is numbered front row first.
        let hubNumbers = zip(r.objects.filter { $0.center.count == 2 }, objs).map { $0.0.number }
        let usable = hubNumbers.allSatisfy { ($0 ?? 0) > 0 } && Set(hubNumbers.compactMap { $0 }).count == objs.count
        var numbered = objs
        if usable {
            for i in numbered.indices { numbered[i].number = hubNumbers[i] ?? 0 }
        } else {
            for (rank, idx) in plateOrder(objs).enumerated() { numbered[idx].number = rank + 1 }
        }
        return numbered.sorted { $0.number < $1.number }
    }

    /// Indices of `objs` in plate order: front row first (smallest y), left to right inside a row. Objects whose centres
    /// differ in y by less than half an object's height are one row, so a row of copies that is a hair off true is
    /// still read left to right instead of in a zig-zag.
    static func plateOrder(_ objs: [PrintObject]) -> [Int] {
        guard !objs.isEmpty else { return [] }
        let heights = objs.map { o -> CGFloat in
            let ys = o.polygon.map(\.y)
            return (ys.max() ?? 0) - (ys.min() ?? 0)
        }.filter { $0 > 0 }.sorted()
        let tolerance = heights.isEmpty ? 5 : max(heights[heights.count / 2] / 2, 1)
        let byY = objs.indices.sorted { objs[$0].center.y < objs[$1].center.y }
        var rows: [[Int]] = []
        var rowStart: CGFloat = 0
        for i in byY {
            if rows.isEmpty || objs[i].center.y - rowStart > tolerance {
                rows.append([i]); rowStart = objs[i].center.y
            } else { rows[rows.count - 1].append(i) }
        }
        return rows.flatMap { $0.sorted { objs[$0].center.x < objs[$1].center.x } }
    }

    /// True when `query` is this object's number, or part of its label or name. An empty query matches everything.
    func matches(_ query: String) -> Bool {
        let q = query.trimmingCharacters(in: .whitespaces).lowercased()
        if q.isEmpty { return true }
        return String(number) == q || displayName.lowercased().contains(q) || name.lowercased().contains(q)
    }

    /// "Cube_ID_3_copy_0" reads as "Object 4"; other names keep their last three words.
    var shortName: String { Self.shortName(of: name) }

    /// The same rule for a name that arrives on its own (the skipped list on a running print has names and no geometry).
    static func shortName(of name: String) -> String {
        if let range = name.range(of: "ID_(\\d+)", options: [.regularExpression, .caseInsensitive]) {
            let digits = name[range].filter(\.isNumber)
            return "Object \((Int(digits) ?? 0) + 1)"
        }
        let parts = name.split(separator: "_")
        return parts.count > 2 ? parts.suffix(3).joined(separator: " ") : name
    }
}

// MARK: - Files and recent prints

struct HubFile: Codable, Hashable, Identifiable {
    var path: String
    var name: String
    var size: Int
    var modified: Date
    /// The hub's note on whether this is the good file (see `FileVerdict`). `nil` means nothing is known worth saying.
    var verdict: FileVerdict? = nil
    /// What the hub keeps of this file (its copy of the G-code, and the model it is linked to). Nil from an older hub.
    var kept: PrintFiles? = nil
    var id: String { path }

    var sizeString: String {
        if size < 1024 { return "\(size) B" }
        if size < 1024 * 1024 { return String(format: "%.1f KB", Double(size) / 1024) }
        return String(format: "%.1f MB", Double(size) / (1024 * 1024))
    }
}

struct FileMetadata: Codable, Hashable {
    var estimatedTimeS: Double?
    var filamentTotalMm: Double?
    var filamentWeightG: Double?
    var layerHeight: Double?
    var objectHeight: Double?
    var slicer: String?
    var thumbnailUrl: String?
}

struct JobSummary: Codable, Hashable, Identifiable {
    var jobId: String
    var file: String
    /// "completed", "cancelled", "error", ...
    var status: String
    var startedAt: Date?
    var endedAt: Date?
    var durationS: Double
    var id: String { jobId }
}

// MARK: - Notification preferences (pushed to the hub, which does the filtering)

struct NotificationPrefsPayload: Codable, Hashable {
    /// Event name -> wanted. Names: print_started, print_complete, print_paused, print_error,
    /// print_cancelled, custom_watches, ai_failure, eta_method_change, connection.
    var events: [String: Bool]
    /// Printer id -> camera-check interval in seconds (0 = off). NIL (the normal case) leaves the key OUT of the body:
    /// the hub owns the camera check, and a phone that sent its own copy on every change overrode what the desktop
    /// set. Only a hub too old to have `GET /v1/notification-prefs` is sent this, so its old behaviour is unchanged.
    var aiCheckIntervalS: [String: Int]?
}

/// What `GET /v1/notification-prefs` and `PUT /v1/notification-prefs/ai-check/{id}` answer. `aiCheckOn` lists only
/// printers with a stored value; a printer it does not list is On.
struct HubNotificationPrefs: Codable, Hashable {
    var events: [String: Bool]
    var aiCheckIntervalS: [String: Int]
    var aiCheckOn: [String: Bool]

    init(events: [String: Bool] = [:], aiCheckIntervalS: [String: Int] = [:], aiCheckOn: [String: Bool] = [:]) {
        self.events = events; self.aiCheckIntervalS = aiCheckIntervalS; self.aiCheckOn = aiCheckOn
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        events = try c.decodeIfPresent([String: Bool].self, forKey: .events) ?? [:]
        aiCheckIntervalS = try c.decodeIfPresent([String: Int].self, forKey: .aiCheckIntervalS) ?? [:]
        // A hub that sent only the intervals still tells us On or Off: 0 is Off, anything else is On.
        aiCheckOn = try c.decodeIfPresent([String: Bool].self, forKey: .aiCheckOn)
            ?? aiCheckIntervalS.mapValues { $0 != 0 }
    }
}

// MARK: - Console

struct ConsoleEntry: Identifiable, Equatable {
    let id = UUID()
    let at: Date
    let command: String
    let response: String
    let isError: Bool
}

// MARK: - Library (Make tab)

/// One model or project in the customer's Library. NOT in HUB-API-CONTRACT v1: a hub without
/// `GET /v1/library` answers 404 and the Make tab shows its empty state.
struct LibraryItem: Codable, Hashable, Identifiable {
    var id: String
    var name: String
    /// "model" or "project"; anything else is treated as a model.
    var kind: String
    var detail: String?
    var thumbnailUrl: String?
    var updatedAt: Date?
    // Added with model import (docs/HUB-API-EXTENSIONS.md section 5). All optional.
    /// Hub-side path of the stored file, the argument to `POST /v1/adapt/inspect`. Nil for a bookmark.
    var path: String?
    /// True for a link we have NOT downloaded: url, site, title, author, licence, thumbnail and nothing else.
    var bookmark: Bool?
    var sourceUrl: String?
    var sourceSite: String?
    var author: String?
    var license: String?
    /// Where the file lives: "stored" (the hub's own copy: removing the model deletes it), "folder" (in the
    /// customer's PrinterPilot folder) or "in_place" (left where the customer keeps it). The last two are never
    /// deleted by removing the model from the Library. Nil from an older hub, which only had "stored".
    var location: String?

    var isProject: Bool { kind == "project" }
    /// True when removing this model from the Library leaves the file alone.
    var keepsFile: Bool { location == "folder" || location == "in_place" }
    var isBookmark: Bool { bookmark == true }

    init(id: String, name: String, kind: String, detail: String? = nil, thumbnailUrl: String? = nil, updatedAt: Date? = nil,
         path: String? = nil, bookmark: Bool? = nil, sourceUrl: String? = nil, sourceSite: String? = nil,
         author: String? = nil, license: String? = nil, location: String? = nil) {
        self.id = id; self.name = name; self.kind = kind; self.detail = detail
        self.thumbnailUrl = thumbnailUrl; self.updatedAt = updatedAt
        self.path = path; self.bookmark = bookmark; self.sourceUrl = sourceUrl; self.sourceSite = sourceSite
        self.author = author; self.license = license; self.location = location
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decode(String.self, forKey: .name)
        kind = try c.decodeIfPresent(String.self, forKey: .kind) ?? "model"
        detail = try c.decodeIfPresent(String.self, forKey: .detail)
        thumbnailUrl = try c.decodeIfPresent(String.self, forKey: .thumbnailUrl)
        updatedAt = try c.decodeIfPresent(Date.self, forKey: .updatedAt)
        path = try c.decodeIfPresent(String.self, forKey: .path)
        bookmark = try c.decodeIfPresent(Bool.self, forKey: .bookmark)
        sourceUrl = try c.decodeIfPresent(String.self, forKey: .sourceUrl)
        sourceSite = try c.decodeIfPresent(String.self, forKey: .sourceSite)
        author = try c.decodeIfPresent(String.self, forKey: .author)
        license = try c.decodeIfPresent(String.self, forKey: .license)
        location = try c.decodeIfPresent(String.self, forKey: .location)
    }
}

/// Where a model came from, sent with `POST /v1/library/models`. Attribution travels with the model.
struct ModelOrigin: Codable, Hashable {
    /// Idempotency key: the inbox item id. Re-sending the same id must not create a second entry.
    var clientId: String
    /// "file" or "bookmark".
    var kind: String
    var filename: String?
    var sourceUrl: String?
    var sourceSite: String?
    var title: String?
    var author: String?
    var license: String?
    var thumbnailUrl: String?
}

/// `POST /v1/adapt/inspect` -> what a model was prepared for. Every field optional: the adapt engine
/// is another piece of work and its answer may grow. We show `summary` if there is one.
struct AdaptInspection: Codable, Hashable {
    var summary: String?
    var sourcePrinter: String?
    /// The real hub's `POST /v1/adapt/inspect` answers with `sentence` (plus `origin`, `printers`, ...).
    /// `summary` / `source_printer` are the shape this app first assumed; both are still read.
    var hubSentence: String?
    /// The offer's raw material (SPEC-ADAPT-FLOW section 2 step 2). All optional: a hub that sends only a
    /// sentence still gets its sentence shown, with no per-printer rows.
    var origin: AdaptOriginInfo?
    var originKnown: Bool?
    var whyNoOrigin: String?
    var printers: [AdaptPrinterAnswer]?
    /// The filament numbers the model really prints in (a project can list four and use one). nil: not known, never "one".
    var coloursUsed: [Int]? = nil

    enum CodingKeys: String, CodingKey {
        case summary, sourcePrinter, origin, originKnown, whyNoOrigin, printers, coloursUsed
        case hubSentence = "sentence"
    }

    init(summary: String? = nil, sourcePrinter: String? = nil, hubSentence: String? = nil,
         origin: AdaptOriginInfo? = nil, originKnown: Bool? = nil, whyNoOrigin: String? = nil,
         printers: [AdaptPrinterAnswer]? = nil) {
        self.summary = summary; self.sourcePrinter = sourcePrinter; self.hubSentence = hubSentence
        self.origin = origin; self.originKnown = originKnown; self.whyNoOrigin = whyNoOrigin; self.printers = printers
    }

    /// One plain sentence for the customer, or nil when the hub had nothing to say.
    var sentence: String? {
        if let s = hubSentence?.trimmingCharacters(in: .whitespacesAndNewlines), !s.isEmpty { return s }
        if let s = summary?.trimmingCharacters(in: .whitespacesAndNewlines), !s.isEmpty { return s }
        if let p = sourcePrinter?.trimmingCharacters(in: .whitespacesAndNewlines), !p.isEmpty { return "This was prepared for \(p)." }
        return nil
    }
}

/// `GET /v1/library` -> `{"items": [...]}`; a bare array is accepted too.
struct LibraryResponse: Codable, Hashable {
    var items: [LibraryItem]
    init(items: [LibraryItem]) { self.items = items }
    init(from decoder: Decoder) throws {
        if let arr = try? [LibraryItem](from: decoder) { items = arr; return }
        let c = try decoder.container(keyedBy: CodingKeys.self)
        items = try c.decodeIfPresent([LibraryItem].self, forKey: .items) ?? []
    }
}

/// How much filament is left on a reel (`GET /v1/printers/{id}/filament`; see
/// `hub/printerpilot_hub/filament.py` and docs/HUB-API-CONTRACT.md "Filament").
///
/// THE ONE RULE THIS FILE EXISTS TO KEEP. The hub never sends a figure it does not have: `remaining` is
/// **null** for a reel whose level is not known, never 0, and never the last guess dressed up as the answer.
/// `FilamentLeft` below carries that distinction all the way to the screen, because "0 g left" shown for a reel
/// we simply have not worked out is the worst possible rendering of this feature -- it is a wrong number that
/// looks like a measurement. Nothing in the app may collapse `nil` to zero.

/// One reel, as the hub describes it. Only the fields the printer page actually shows are decoded; the hub sends
/// more (draws, questions, runout detail) and this type deliberately does not reach for them.
struct FilamentReel: Decodable, Equatable, Identifiable {
    var id: String
    var name: String
    /// `active`, `empty` or `retired`.
    var state: String
    var material: String
    /// `weighed`, `label`, `spoolman`, `counted`, `printer_reported`, `empty` or `unknown`. Never shown raw.
    var confidence: String
    /// ONE PLAIN SENTENCE from the hub, shown to the customer VERBATIM. It is the only thing that lets a figure
    /// be traced back to where it came from, so it is never re-shortened, re-worded or truncated in the app: the
    /// hub is the single place that decides how honest the sentence is.
    var confidenceText: String
    /// `nil` MEANS NOT KNOWN. See the note at the top of this file.
    var remaining: Remaining?
    /// What the count last came to, when `remaining` is nil. Shown ONLY as what we last thought, never as the
    /// answer, and never in the place where a real figure would go.
    var lastEstimateG: Double?
    var startWeightG: Double
    /// "given by you", "the spool's own tag", "assumed: ..." or "Spoolman".
    var startWeightSource: String
    var spoolWeightG: Double?
    /// The colour saved on this reel's record (`colour_hex`, `#RRGGBB`), when there is one. Nil from a hub that does not send it.
    var colourHex: String? = nil

    struct Remaining: Decodable, Equatable {
        var grams: Double
        var metres: Double
        /// An ASSUMED margin, not a measured one. The hub's `margin_basis` says so in words.
        var marginG: Double
        var marginM: Double
    }

    /// What the screen should show. The only place `remaining == nil` is turned into something displayable.
    var left: FilamentLeft {
        // Order matters: an empty reel is a TRUE zero (the printer ran out, or the customer said so), which is a
        // different thing from not knowing, and it is checked first so it can never fall through to `.notKnown`.
        if state == "empty" { return .empty }
        guard state == "active", let r = remaining else { return .notKnown(lastEstimateG: lastEstimateG) }
        return .known(grams: r.grams, metres: r.metres, marginG: r.marginG)
    }
}

/// What is left on a reel, in the three states the screen can be in. There is no fourth state and no default:
/// a reel is a figure we have, a nothing we are sure of, or an admission that we do not know.
enum FilamentLeft: Equatable {
    /// A figure we actually have. `marginG` is the hub's assumed margin.
    case known(grams: Double, metres: Double, marginG: Double)
    /// Known, and known to be nothing. The printer ran out on this reel or the customer said it is finished.
    case empty
    /// NO FIGURE. `lastEstimateG` is what the count last came to, if anything, and is not the answer.
    case notKnown(lastEstimateG: Double?)

    /// True when this must not be drawn as a confident value. Used by the row to pick its styling, so that
    /// "Not known" cannot end up looking identical to a real reading.
    var isUncertain: Bool {
        if case .notKnown = self { return true }
        return false
    }

    /// The headline, in the slot where a number goes. **`.notKnown` deliberately returns no digits at all** --
    /// that is the whole point of the type, and the test
    /// `unknownNeverRendersADigitInTheHeadline` pins it.
    var headline: String {
        switch self {
        case .known(let grams, let metres, let marginG):
            return "about \(Self.g(grams)) left (\(Self.m(metres)) m), give or take \(Self.g(marginG))"
        case .empty:
            return "Empty"
        case .notKnown:
            return "Not known"
        }
    }

    /// The quieter second line, when there is one. For `.notKnown` it is the last count, said as exactly that.
    var aside: String? {
        switch self {
        case .known, .empty:
            return nil
        case .notKnown(let last):
            guard let last else { return nil }
            return "Last worked out at about \(Self.g(last)); that is not the answer, only what the count had got to."
        }
    }

    static func g(_ v: Double) -> String { "\(Int(v.rounded())) g" }
    static func m(_ v: Double) -> String { v >= 10 ? "\(Int(v.rounded()))" : String(format: "%.1f", v) }
}

/// The reels in one printer's slots (`GET /v1/printers/{id}/filament`).
///
/// OUR RECORDS DRIVE THIS, NOT THE PRINTER'S SLOT REPORT. The printer's own report is an ENRICHMENT -- it places
/// and names reels when it offers one -- and never a precondition for showing what is left. Hanging the screen
/// off a slot report would mean the feature worked only on printers that already half-do it themselves, which is
/// backwards: **the machines that tell you least are the ones where our tracking is worth most.** A real Sovol
/// SV08 Max reports `print_task_config` and `filament_detect` as `{}`, so it names no slots at all, and the hub
/// still tracks its filament to 0.0008% of the slicer's plan.
struct PrinterFilament: Decodable, Equatable {
    var printerId: String
    var slots: [Slot]
    /// Whether this printer has Spoolman (`spoolman.available`). nil from a hub that does not say; the Spoolman list is then
    /// never asked for, so a printer without Spoolman costs no extra request.
    var spoolman: SpoolmanPresence? = nil

    struct Slot: Decodable, Equatable, Identifiable {
        var slot: Int
        /// `nil` when no reel has been set up for this slot.
        var reel: FilamentReel?
        var canAdopt: Bool
        /// What the PRINTER says is in this slot, when it says anything. `nil` means the slot exists only because
        /// we hold a reel for it -- the single-extruder case -- and so there is no slot number the printer ever
        /// gave us to show.
        var loaded: Loaded?
        /// The printer's own name for this slot ("AMS 1, slot 5"), from a hub that sends one. `slot` is the hub's key
        /// for filing reels and can be a number nobody has on their printer (516 on the Bambu H3C).
        var label: String? = nil
        /// WAVE 3 (d): when this reel will run out (`forecast`). Nil from a hub that predates it and for a reel with no honest answer.
        var forecast: Forecast? = nil
        // WAVE 3 (a), a printer that stores no colour (SV08 Max): the hub's verdict on whether tapping this slot may save a colour on
        // ITS reel record (`colour_settable`), where the colour lives (`colour_saved_in`, "hub" or nil) and the sentence to show
        // under the picker (`colour_note`). All nil from a hub that predates them: no button.
        var colourSettable: Bool? = nil
        var colourNotSettableWhy: String? = nil
        var colourSavedIn: String? = nil
        var colourNote: String? = nil
        /// A reel set on the printer itself: true when the hub wants to know how full it is (`fullness_ask`). Optional so a hub that
        /// predates it, which sends neither field, still decodes; read through `asksFullness`.
        var fullnessAsk: Bool? = nil
        /// The hub's own buttons for that question ("Full", "¾", "½", "¼"), null unless `fullnessAsk`.
        var fullnessChoices: [FullnessChoice]? = nil
        var id: Int { slot }

        struct FullnessChoice: Decodable, Equatable, Identifiable {
            var fraction: Double
            var label: String
            var id: Double { fraction }
        }

        /// The question is shown only when the hub asks AND sent at least one usable choice (a fraction of a reel, a label to
        /// show). A line with nothing to tap is worse than no line.
        var fullnessLine: [FullnessChoice]? {
            guard fullnessAsk == true else { return nil }
            let ok = (fullnessChoices ?? []).filter {
                $0.fraction.isFinite && $0.fraction > 0 && $0.fraction <= 1
                    && !$0.label.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            }
            return ok.isEmpty ? nil : ok
        }

        /// `slots[].forecast`. Read leniently: an odd shape costs the line, never the filament card.
        struct Forecast: Decodable, Equatable {
            struct ThisPrint: Decodable, Equatable {
                enum CodingKeys: String, CodingKey { case verdict, atProgress, at, basis }
                var verdict: String? = nil
                var atProgress: Double? = nil
                var at: Date? = nil
                var basis: String? = nil
                init(verdict: String? = nil, atProgress: Double? = nil, at: Date? = nil, basis: String? = nil) {
                    self.verdict = verdict; self.atProgress = atProgress; self.at = at; self.basis = basis
                }
                init(from decoder: Decoder) throws {
                    guard let c = try? decoder.container(keyedBy: CodingKeys.self) else { return }
                    verdict = (try? c.decodeIfPresent(String.self, forKey: .verdict)).flatMap { $0 }
                    atProgress = (try? c.decodeIfPresent(Double.self, forKey: .atProgress)).flatMap { $0 }
                    at = (try? c.decodeIfPresent(Date.self, forKey: .at)).flatMap { $0 }
                    basis = (try? c.decodeIfPresent(String.self, forKey: .basis)).flatMap { $0 }
                }
            }
            struct Usual: Decodable, Equatable {
                enum CodingKeys: String, CodingKey { case days, perDayG, prints, basis }
                var days: Double? = nil
                var perDayG: Double? = nil
                var prints: Int? = nil
                var basis: String? = nil
                init(days: Double? = nil, perDayG: Double? = nil, prints: Int? = nil, basis: String? = nil) {
                    self.days = days; self.perDayG = perDayG; self.prints = prints; self.basis = basis
                }
                init(from decoder: Decoder) throws {
                    guard let c = try? decoder.container(keyedBy: CodingKeys.self) else { return }
                    days = (try? c.decodeIfPresent(Double.self, forKey: .days)).flatMap { $0 }
                    perDayG = (try? c.decodeIfPresent(Double.self, forKey: .perDayG)).flatMap { $0 }
                    prints = (try? c.decodeIfPresent(Int.self, forKey: .prints)).flatMap { $0 }
                    basis = (try? c.decodeIfPresent(String.self, forKey: .basis)).flatMap { $0 }
                }
            }
            enum CodingKeys: String, CodingKey { case thisPrint, usual }
            var thisPrint: ThisPrint? = nil
            var usual: Usual? = nil
            init(thisPrint: ThisPrint? = nil, usual: Usual? = nil) { self.thisPrint = thisPrint; self.usual = usual }
            init(from decoder: Decoder) throws {
                guard let c = try? decoder.container(keyedBy: CodingKeys.self) else { return }
                thisPrint = (try? c.decodeIfPresent(ThisPrint.self, forKey: .thisPrint)).flatMap { $0 }
                usual = (try? c.decodeIfPresent(Usual.self, forKey: .usual)).flatMap { $0 }
            }
        }

        /// What to call this slot on screen: the printer's own name when the hub gave one, else "Slot <n>".
        var placeName: String {
            if let l = label?.trimmingCharacters(in: .whitespaces), !l.isEmpty { return l }
            // Counted from 1, as the Filament section's slot rows above it are (FilamentLogic.title): the U1's fourth head
            // read "Slot 4" in one row and "Slot 3" in the next (UX sweep).
            return "Slot \(slot + 1)"
        }

        /// Only presence and the few fields worth showing are decoded; the hub sends more.
        struct Loaded: Decodable, Equatable {
            var type: String?
            var name: String?
            var remainingPct: Double?
        }
    }

    /// Only the slots that have a reel, in slot order: the ones with a figure to show.
    var withReels: [Slot] { slots.filter { $0.reel != nil }.sorted { $0.slot < $1.slot } }

    /// The rows to render: every slot we hold a reel for (show what is left, whether or not the printer named it)
    /// plus any the printer reports as loaded with no reel yet (offer to add one). A slot that is neither -- empty
    /// on the printer and unknown to us -- gets no row.
    ///
    /// When this is EMPTY the screen still offers a single "Add one", because one extruder means one reel and a
    /// customer who tells us what is loaded should see what is left. See `FilamentLeftRows`.
    var rows: [Slot] { slots.filter { $0.reel != nil || $0.canAdopt || $0.fullnessLine != nil }.sorted { $0.slot < $1.slot } }

    /// Whether the PRINTER names its slots at all. A single-extruder machine that reports none gets no slot
    /// labels: showing "Slot 0" would be putting a number in the printer's mouth.
    var printerNamesSlots: Bool { slots.contains { $0.loaded != nil } }

    /// Show slot labels when the printer names its slots, or when there is more than one reel to tell apart.
    /// A printer that genuinely reports several slots is unaffected by any of this.
    var showsSlotLabels: Bool { printerNamesSlots || rows.count > 1 }

    /// The slot a FIRST reel goes into on a printer that names none. Zero is the single extruder's own tool
    /// index, which is what the hub's own `fit()` resolves to when exactly one reel is assigned -- it is not an
    /// invented number, and it is never shown.
    static let singleExtruderSlot = 0
}

/// How full a reel set on the printer is: `PUT /v1/printers/{id}/filament/{slot}/fullness`. The hub starts counting that reel.
/// Encoded with the hub's own snake_case words, which for this body is the single word `fraction`.
struct FilamentFullness: Encodable, Equatable {
    var fraction: Double
}

/// A weight from the kitchen scales. One of the two edits that exist; it outranks every estimate and resets the
/// drift (`POST /v1/filament/reels/{id}/weigh`).
struct FilamentWeighIn: Encodable {
    /// The filament alone.
    var remainingG: Double?
    /// The whole reel on the scales. Needs the empty spool's weight, which the hub refuses without.
    var grossWeightG: Double?
    var spoolWeightG: Double?
}

/// Only `material` is required; the hub defaults the rest and says in words what it assumed (`POST
/// /v1/filament/reels`).
struct FilamentNewReel: Encodable {
    var material: String
    var colour: String?
    var brand: String?
    var startWeightG: Double?
    var printerId: String?
    var slot: Int?
}
