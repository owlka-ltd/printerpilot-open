import Foundation

// The adapt flow's wire types (docs/SPEC-ADAPT-FLOW.md). They mirror what `hub/printerpilot_hub/adapt/engine.py`
// actually returns, read from the code, not assumed.
//
// EVERY FIELD IS OPTIONAL ON THE WIRE (docs/HUB-API-EXTENSIONS.md). A hub that omits one degrades: the screen
// shows less, it does not fail to decode. Dictionaries with arbitrary keys (`intent_carried`,
// `unknown_settings`) are deliberately NOT decoded: the hub coder rewrites snake_case keys, which would mangle
// setting names, and the plan card shows a count taken from the engine's own sentences instead.

/// The options a refusal may offer AND the hub's `POST /v1/adapt/apply` accepts (`ADAPT_OPTIONS` in server.py).
/// Anything else the hub names is dropped here, because a button for it would be a promise the API refuses.
enum AdaptOption {
    static let oneColour = "one_colour"
    /// Bring the values the printer cannot take into its range and carry on. Offered by a refusal that names the
    /// value and the legal one beside it (hub `limits.py`), so saying yes is never a leap of faith.
    static let useNearestLegal = "use_nearest_legal"
    /// Send each of the file's colours to the nearest colour the printer has loaded (`materials.map_merge`).
    static let mergeColours = "merge_colours"
    static let supported: [String] = [oneColour, mergeColours, useNearestLegal]

    static func takeable(_ offered: [String]?) -> [String] { (offered ?? []).filter { supported.contains($0) } }

    /// Every part of a comma-joined option string is one the API takes. The hub accepts several at once because a file
    /// can be refused for more than one reason, and taking one offer must not drop another already taken.
    static func isTakeable(_ option: String) -> Bool {
        let parts = option.split(separator: ",").map(String.init)
        return !parts.isEmpty && parts.allSatisfy { supported.contains($0) }
    }

    /// The option string to send once `new` is taken on top of `taken`: both, once each, in a stable order.
    static func combined(_ taken: String?, adding new: String) -> String {
        var parts = (taken ?? "").split(separator: ",").map(String.init)
        if !parts.contains(new) { parts.append(new) }
        return parts.sorted().joined(separator: ",")
    }

    static func label(_ option: String) -> String {
        switch option {
        case oneColour: return "in one colour"
        case mergeColours: return "with its colours merged"
        case useNearestLegal: return "with the fix applied"
        default: return option
        }
    }

    /// The words on the refusal's button. A fix reads as a fix, not as "Adapt with the fix applied".
    static func buttonTitle(_ option: String) -> String {
        switch option {
        case useNearestLegal: return "Fix it and adapt"
        case mergeColours: return "Merge the closest colours"
        default: return "Adapt \(label(option))"
        }
    }
}

/// One printer's answer from `POST /v1/adapt/inspect` (`AdaptEngine._inspect_one`).
struct AdaptPrinterAnswer: Codable, Hashable, Identifiable {
    var id: String
    var name: String
    /// `ready_to_adapt`, `unknown_fit` or `cannot`. Anything else is treated as "not offered".
    var status: String?
    /// The one plain sentence for a printer that cannot take the model, or an uncertain fit.
    var reason: String?
    var options: [String]?
    var alreadyNative: Bool?
    var offer: String?
    /// What the hub measured when it refused (`AdaptEngine._inspect_one`). Only the colour counts are read here.
    var measurement: AdaptMeasurement?
    /// Present only where the customer has a real colour decision to make (two or more colours in the file AND two or
    /// more loaded). Absent for a one-colour file, a one-colour printer, a painted model and an offline printer.
    var colourMapping: AdaptColourMapping?
    /// What this printer calls one of its colour slots (`engine.slot_word`): "Tray" on a Bambu's AMS, "Head" on anything
    /// else, the word its own screens use (real-maker check). Absent from an older hub, so `slotName` falls back to
    /// "Head".
    var slotWord: String?

    init(id: String, name: String, status: String? = nil, reason: String? = nil, options: [String]? = nil,
         alreadyNative: Bool? = nil, offer: String? = nil, measurement: AdaptMeasurement? = nil,
         colourMapping: AdaptColourMapping? = nil, slotWord: String? = nil) {
        self.id = id; self.name = name; self.status = status; self.reason = reason
        self.options = options; self.alreadyNative = alreadyNative; self.offer = offer; self.measurement = measurement
        self.colourMapping = colourMapping; self.slotWord = slotWord
    }

    /// The word for a colour slot on this printer, never empty.
    var slotName: String { (slotWord?.isEmpty == false) ? slotWord! : "Head" }

    var isNative: Bool { alreadyNative == true }
    /// Only these two statuses can be adapted for. An unknown status offers nothing.
    var canAdapt: Bool { !isNative && (status == "ready_to_adapt" || status == "unknown_fit") }
    var takeableOptions: [String] { AdaptOption.takeable(options) }

    /// The printer has fewer colours than the file needs. The hub offers `one_colour` ONLY for that reason (it is the
    /// only place `materials.py` lists it), so the offer itself is the signal and the counts are a bonus: a hub that
    /// sends no counts still gets the colour question, just with the hub's own sentence.
    var colourShortfall: ColourShortfall? {
        guard !isNative, status == "cannot", takeableOptions.contains(AdaptOption.oneColour) else { return nil }
        return ColourShortfall(needed: measurement?.coloursNeeded,
                               available: [measurement?.coloursAvailable, measurement?.coloursLoaded].compactMap { $0 }.first { $0 > 0 },
                               holds: measurement?.printerHolds,
                               onlySomeLoaded: measurement?.coloursLoaded != nil || measurement?.coloursAreLoaded == true,
                               hubSentence: reason, painted: measurement?.painted == true,
                               canMerge: takeableOptions.contains(AdaptOption.mergeColours),
                               sources: measurement?.sources ?? [], targets: measurement?.targets ?? [],
                               suggested: measurement?.suggested ?? [:], mergeSentence: measurement?.mergeSentence)
    }
}

/// The colour numbers in an inspect refusal's `measurement`. Every other key in that object (heights, extents) is
/// ignored, and a key of an unexpected type reads as absent rather than failing the whole inspect answer.
struct AdaptMeasurement: Codable, Hashable {
    var coloursNeeded: Int?
    var coloursAvailable: Int?
    var coloursLoaded: Int?
    /// `single`, `tools` or `ams`: what kind of holder the count is about.
    var printerHolds: String?
    /// True when `coloursAvailable` is how many are LOADED, not how many the machine can hold (a Bambu AMS: the driver
    /// lists only occupied trays). The hub says so; this app does not guess from the printer's name.
    var coloursAreLoaded: Bool?
    /// The colours are painted onto the model's surface. The hub now remaps painted colour with the parts, so this no
    /// longer stops a merge; it is kept for the hub's own sentence.
    var painted: Bool?
    /// The file's colours, the printer's loaded ones, and the hub's nearest-colour assignment (file colour number to
    /// the loaded tool's slot). What the "sort them out myself" screen starts from.
    var sources: [AdaptSourceColour]?
    var targets: [AdaptTargetColour]?
    var suggested: [String: Int]?
    /// The hub's one-sentence merge preview: "Print in 4 colours: dark green + light green share tool 3".
    var mergeSentence: String?

    init(coloursNeeded: Int? = nil, coloursAvailable: Int? = nil, coloursLoaded: Int? = nil, printerHolds: String? = nil,
         coloursAreLoaded: Bool? = nil, painted: Bool? = nil, sources: [AdaptSourceColour]? = nil,
         targets: [AdaptTargetColour]? = nil, suggested: [String: Int]? = nil, mergeSentence: String? = nil) {
        self.mergeSentence = mergeSentence
        self.coloursNeeded = coloursNeeded; self.coloursAvailable = coloursAvailable
        self.coloursLoaded = coloursLoaded; self.printerHolds = printerHolds; self.coloursAreLoaded = coloursAreLoaded
        self.painted = painted; self.sources = sources; self.targets = targets; self.suggested = suggested
    }

    private enum Keys: String, CodingKey {
        case coloursNeeded, coloursAvailable, coloursLoaded, printerHolds, coloursAreLoaded, painted, sources, targets, suggested
        case mergeSentence = "merge_sentence"
    }
    init(from decoder: Decoder) throws {
        guard let c = try? decoder.container(keyedBy: Keys.self) else { return }
        coloursNeeded = try? c.decodeIfPresent(Int.self, forKey: .coloursNeeded)
        coloursAvailable = try? c.decodeIfPresent(Int.self, forKey: .coloursAvailable)
        coloursLoaded = try? c.decodeIfPresent(Int.self, forKey: .coloursLoaded)
        printerHolds = try? c.decodeIfPresent(String.self, forKey: .printerHolds)
        coloursAreLoaded = try? c.decodeIfPresent(Bool.self, forKey: .coloursAreLoaded)
        painted = try? c.decodeIfPresent(Bool.self, forKey: .painted)
        sources = try? c.decodeIfPresent([AdaptSourceColour].self, forKey: .sources)
        targets = try? c.decodeIfPresent([AdaptTargetColour].self, forKey: .targets)
        suggested = try? c.decodeIfPresent([String: Int].self, forKey: .suggested)
        mergeSentence = try? c.decodeIfPresent(String.self, forKey: .mergeSentence)
    }
}

/// One colour the FILE uses; `slot` is its number as the file counts them (1-based).
struct AdaptSourceColour: Codable, Hashable {
    var slot: Int
    var colour: String?
    var type: String?
}

/// One colour LOADED on the printer; `slot` is the tool the hub knows it as (0-based).
struct AdaptTargetColour: Codable, Hashable {
    var slot: Int
    var name: String?
    var colour: String?
    var type: String?
    /// How the hub knows what is in this tool: `tag` (an RFID tag), `printer` (set on its screen), `you_said` (the customer
    /// told us, `toldAt`), or `unknown` (the printer cannot say; opaque white with no identity is NOT a white spool).
    /// Nil on a hub that does not say, which is read as known, as it always was.
    var source: String?
    var toldAt: Double?

    var isUnknown: Bool { source == "unknown" }
}

/// A printer that has fewer colours than the file needs (N needed, M available).
struct ColourShortfall: Hashable {
    var needed: Int?
    /// M. Nil when the hub did not say, or said 0 (an unknown holder).
    var available: Int?
    var holds: String?
    /// True when M is "how many are loaded right now" (an AMS, or a toolchanger with empty heads), not a fixed capacity.
    var onlySomeLoaded: Bool
    var hubSentence: String?
    /// The colours are painted on. Informational: the hub merges and re-maps painted colour too.
    var painted = false
    /// The hub offered a merge (two or more loaded colours).
    var canMerge = false
    var sources: [AdaptSourceColour] = []
    var targets: [AdaptTargetColour] = []
    var suggested: [String: Int] = [:]
    /// The hub's merge preview in words, naming what would be merged. Nil on a hub that does not send one.
    var mergeSentence: String?
    /// Sorting by hand needs both lists and at least two colours to choose between. A painted file is no exception now:
    /// the hub moves painted colour along with the parts.
    var canSortByHand: Bool { !sources.isEmpty && targets.count >= 2 }
}

/// The part of `origin` the screens use.
struct AdaptOriginInfo: Codable, Hashable {
    var kind: String?
    var printerModel: String?
    var qualityId: String?
    var filamentCount: Int?
    /// The material of every filament the project lists, in order ("PLA", "PETG").
    var filamentTypes: [String]? = nil
}

/// `POST /v1/adapt/inspect` (`AdaptEngine.inspect`). `AdaptInspection` itself lives in HubModelsExtra.swift.
extension AdaptInspection {
    /// Every printer gets its own answer; one that cannot take the model never hides the others.
    var printerAnswers: [AdaptPrinterAnswer] { printers ?? [] }
    /// True when the file declares nothing about where it came from (an STL, or a 3MF with no settings).
    var hasNoOrigin: Bool { originKnown == false || (originKnown == nil && origin == nil && whyNoOrigin != nil) }
}

// MARK: - Apply and job

/// `POST /v1/adapt/apply` body. Nil fields are omitted, so `option` is sent only when the customer took one.
struct AdaptApplyRequest: Codable, Hashable {
    var path: String
    var printer: String
    var option: String?
    var modelRef: String?
    /// The customer's own words ("make this stronger"). The hub asks the AI for typed changes and checks every one.
    var request: String?
    /// Edits an earlier ask was accepted with, replayed with no AI. Leave one out to undo it.
    var asked: [AskEdit]?
    /// The customer's own assignment: the file's colour number (as text, 1-based) to the loaded tool's slot.
    var colourMap: [String: Int]?
    /// `false` converts the file and does NOT slice it (status `prepared`). Nil leaves it to the hub, which slices, so a
    /// caller that wants the old behaviour does not have to say so. The app's adapt flow always sends `false`: slicing
    /// is something the customer asks for.
    var slice: Bool?
    /// True only when `colourMap` is one the customer MADE (not the suggestion he accepted): only that tells the hub what
    /// is in his tools, and only that is remembered.
    var colourMapTold: Bool?

    init(path: String, printer: String, option: String? = nil, modelRef: String? = nil,
         request: String? = nil, asked: [AskEdit]? = nil, colourMap: [String: Int]? = nil, slice: Bool? = nil,
         colourMapTold: Bool? = nil) {
        self.colourMapTold = colourMapTold
        self.path = path; self.printer = printer; self.option = option; self.modelRef = modelRef
        self.request = request; self.asked = asked; self.colourMap = colourMap; self.slice = slice
    }
}

struct AdaptStep: Codable, Hashable {
    var step: String
    var detail: String?

    /// The engine's own step name, made readable: `read_origin` -> "Read origin".
    var title: String {
        let t = step.replacingOccurrences(of: "_", with: " ")
        return t.prefix(1).uppercased() + t.dropFirst()
    }
}

struct AdaptProgress: Codable, Hashable {
    var stage: String?
    var message: String?
    var elapsedS: Double?
}

struct AdaptNumbers: Codable, Hashable {
    var timeS: Double?
    var timeText: String?
    var filamentG: Double?
    var layers: Int?
    var heightMm: Double?
    var objectsOnPlate: Int?
    var plates: Int?
}

struct AdaptChange: Codable, Hashable {
    var kind: String?
    var weight: Double?
    var text: String
}

struct AdaptSwap: Codable, Hashable {
    var key: String
    var fromValue: JSONValue?
    var toValue: JSONValue?
    var group: String?
}

struct AdaptDropped: Codable, Hashable {
    var key: String
    var reason: String?
}

struct AdaptClamped: Codable, Hashable {
    var key: String
    var fromValue: JSONValue?
    var toValue: JSONValue?
}

struct AdaptRule: Codable, Hashable {
    var ruleName: String
}

struct AdaptSlotRemap: Codable, Hashable {
    var sourceSlot: Int?
    var sourceColour: String?
    var targetColour: String?
    var targetName: String?
    var match: String?
    var note: String?
}

/// The structured diff (`u1_prep.py`'s shape). The unclassified `unknown_preserved` is a list of key names.
struct AdaptDiff: Codable, Hashable {
    var identitySwaps: [AdaptSwap]?
    var gcodeSwaps: [AdaptSwap]?
    var keysDropped: [AdaptDropped]?
    var valuesClamped: [AdaptClamped]?
    var machineValuesReplaced: [AdaptSwap]?
    var unknownPreserved: [String]?
    var slotRemaps: [AdaptSlotRemap]?
    var rulesMatched: [AdaptRule]?
}

struct AdaptResult: Codable, Hashable {
    var ok: Bool?
    /// `ready`, `cannot` or `failed`.
    var status: String?
    var printerId: String?
    var printerName: String?
    var sourceName: String?
    var headline: String?
    var reason: String?
    var options: [String]?
    var origin: AdaptOriginInfo?
    var numbers: AdaptNumbers?
    var changes: [AdaptChange]?
    var diff: AdaptDiff?
    var warnings: [String]?
    /// The colour dots behind some warnings (`materials.warning_colours`). The sentence names the colours in words and
    /// carries no hex; the hexes arrive here so a dot can be drawn beside it. nil from a hub that does not send them.
    var materials: AdaptMaterialsDots?
    var steps: [AdaptStep]?
    /// Where the prepared file and its G-code sit ON THE HUB. Nothing here moves them to a printer.
    var adaptedPath: String?
    var gcodePath: String?
    /// What the AI was asked to do, and what became of it. nil when nothing was asked.
    var ai: AdaptAIInfo?
    /// The slice behind this result (`GET /v1/slicer/jobs/{id}`), which "why" questions are answered from.
    var sliceJobId: String?
    /// Only on a PREPARED result: the presets and overrides the engine chose, which the settings screen opens with.
    var sliceSetup: AdaptSliceSetup?

    /// A real, finished slice. `ok: false` is never ready, whatever else the hub says.
    var isReady: Bool { ok != false && status == "ready" }
    /// Converted and written, deliberately NOT sliced: there are no numbers and no G-code yet.
    var isPrepared: Bool { ok != false && status == "prepared" }
    var takeableOptions: [String] { AdaptOption.takeable(options) }
    /// The engine's own sentence for a refusal or a failure. Never a code.
    var sentence: String {
        for s in [reason, headline] { if let s, !s.trimmingCharacters(in: .whitespaces).isEmpty { return s } }
        return "This could not be adapted, and your hub did not say why."
    }
}

/// The only part of the hub's `materials` block this result needs: which hexes belong beside which warning.
struct AdaptMaterialsDots: Codable, Hashable {
    var warningColours: [AdaptWarningColours]?
}

/// `text` is exactly one of the result's `warnings`; `colours` are the "#RRGGBB" hexes to draw as dots beside it.
struct AdaptWarningColours: Codable, Hashable {
    var text: String
    var colours: [String]
}

extension AdaptResult {
    /// The dot colours for one warning sentence, in the order the hub gave them. Empty when it gave none.
    func dotColours(forWarning w: String) -> [String] {
        materials?.warningColours?.first(where: { $0.text == w })?.colours ?? []
    }
}

/// What the engine chose for a prepared file. `overrides` is a LIST of pairs because the phone's decoder rewrites the
/// keys of an object, which would turn `outer_wall_speed` into `outerWallSpeed`.
struct AdaptSliceSetup: Codable, Hashable {
    var vendor: String?
    var machine: String?
    var process: String?
    var filament: [String]?
    var overrides: [Pair]?
    var arrange: Bool?

    struct Pair: Codable, Hashable {
        var key: String
        var value: JSONValue
    }
}

/// The colour question for a printer where there is a real decision (`AdaptEngine._colour_mapping`): the file's colours,
/// the colours loaded, what the hub would do on its own, and WHY for each colour.
struct AdaptColourMapping: Codable, Hashable {
    var sources: [AdaptSourceColour]?
    var targets: [AdaptTargetColour]?
    var suggested: [String: Int]?
    var reasons: [String: String]?
    var warnings: [String]?
    /// `matched` (every tool is known and each colour went to the closest) or `file_order` (some tool is unknown, so the
    /// suggestion is the order the designer used). `basisSentence` says which in the hub's words.
    var basis: String?
    var basisSentence: String?
}

/// `POST /v1/adapt/apply` (202) and `GET /v1/adapt/jobs/{id}`.
struct AdaptJob: Codable, Hashable {
    var jobId: String
    /// `queued`, `running`, `done` or `failed`.
    var state: String
    var printer: String?
    var progress: AdaptProgress?
    var steps: [AdaptStep]?
    var result: AdaptResult?

    var isFinished: Bool { state == "done" || state == "failed" }
}
