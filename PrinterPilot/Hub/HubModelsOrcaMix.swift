import Foundation

// THE ORCASLICER VERSION CHECK, THE 2.5 PREVIEW, COLOUR MIXING, A PRESET FROM A SPOOLMAN SPOOL AND A LOGO'S COLOURS
// (docs/HUB-API-CONTRACT.md: "Slicer" `orca_version_check`, "The OrcaSlicer preview, behind a flag", "Colour mixing, through
// the preview only", "A filament preset from a Spoolman spool", "A multicolour logo").
//
// EVERY FIELD HERE IS OPTIONAL ON THE WIRE. A hub older than any of these sends nothing, and the app then shows nothing:
// no warning, no preview list, no mixing, no Spoolman button, no colour list. Parsed by hand like the rest of the slicer
// wire, because the compare summary is keyed by Orca's own setting names.

// MARK: - Is the OrcaSlicer on the Mac the one the settings list is for?

/// `orca_version_check`: `matches == false` means the hub refuses every slice until they match; `nil` means it could not
/// tell (nothing is refused). `message` and `fix` are the hub's own sentences and are shown as they came.
struct OrcaVersionCheck: Equatable {
    var installed: String?
    var settingsFor: String?
    var matches: Bool?
    var message: String
    var fix: String

    init(installed: String? = nil, settingsFor: String? = nil, matches: Bool?, message: String, fix: String = "") {
        self.installed = installed; self.settingsFor = settingsFor; self.matches = matches
        self.message = message; self.fix = fix
    }

    init?(json: Any?) {
        guard let o = json as? [String: Any] else { return nil }
        self.init(installed: o["installed"] as? String, settingsFor: o["settings_for"] as? String,
                  matches: o["matches"] as? Bool, message: (o["message"] as? String) ?? "", fix: (o["fix"] as? String) ?? "")
    }

    /// What the slice screen says when Slice is off for this reason: both of the hub's sentences.
    var refusal: String { [message, fix].filter { !$0.isEmpty }.joined(separator: " ") }
}

/// `orca_preview` from `GET /v1/slicer/version`: the newer OrcaSlicer kept BESIDE the normal one, for comparing only.
struct OrcaPreviewInfo: Equatable {
    var on: Bool
    /// "2.5.0-beta".
    var settingsFor: String?
    var profilesNote: String?
    /// The preview app against the preview list. Only while the preview is on.
    var versionCheck: OrcaVersionCheck?

    init(on: Bool, settingsFor: String? = nil, profilesNote: String? = nil, versionCheck: OrcaVersionCheck? = nil) {
        self.on = on; self.settingsFor = settingsFor; self.profilesNote = profilesNote; self.versionCheck = versionCheck
    }

    /// "2.5" from "2.5.0-beta": the short name the buttons use.
    var shortVersion: String {
        guard let v = settingsFor else { return "the preview" }
        let parts = v.split(separator: "-").first.map { $0.split(separator: ".") } ?? []
        return parts.prefix(2).joined(separator: ".")
    }

    /// The preview can actually slice: it is on and its own app is not known to be the wrong version.
    var canSlice: Bool { on && versionCheck?.matches != false }
}

/// Can this hub mix colours? From `can_mix`, `can_mix_reason` and `can_mix_fix` of `GET /v1/slicer/version`. The hub slices with
/// OrcaSlicer 2.5.1 and takes a mix as an ordinary slice; `available == false` means it is set back to 2.4.2. The reason and the
/// fix are the hub's own plain-English sentences, shown as they came.
struct MixAvailability: Equatable {
    var available: Bool
    var reason: String?
    var fix: String?
    /// The hub's `mix_engine` when it answered for one printer (`?printer=<id>`, hub): "bambu_studio" on a printer Bambu
    /// Studio slices (the H3C), whose mixing does not depend on the hub's OrcaSlicer. nil from a hub that did not say.
    var engine: String?

    init(available: Bool, reason: String? = nil, fix: String? = nil, engine: String? = nil) {
        self.available = available; self.reason = reason; self.fix = fix; self.engine = engine
    }

    /// Bambu Studio mixes for this printer (the H3C).
    var byBambuStudio: Bool { engine == SlicerPresets.bambuStudio }

    /// What the slice screen says under the disabled row: the reason, then the fix.
    var explanation: String { [reason, fix].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " ") }
}

/// Can this hub compare a slice on two OrcaSlicers? From `can_compare`, `can_compare_reason`, `can_compare_fix`, `compare_with`,
/// `compare_name` and `compare_engine` of `GET /v1/slicer/version` (hub). The hub slices on the OrcaSlicer it uses and on the
/// other one installed; `available == false` is words from the hub (the H3C, only Bambu Studio slices it; the other OrcaSlicer is
/// not installed). nil = an older hub: no row.
struct CompareAvailability: Equatable {
    var available: Bool
    var reason: String?
    var fix: String?
    /// The other OrcaSlicer's version ("2.4.2"); nil for a printer Bambu Studio slices.
    var with: String?
    /// "OrcaSlicer 2.4.2".
    var name: String?
    var engine: String?
    /// The OrcaSlicer the hub itself slices with ("2.5.1"), from `orca_choice.version`.
    var hubVersion: String?
    /// `compare_note` (`?printer=<id>`): said under the row BEFORE the tap, e.g. the other OrcaSlicer has no presets for this
    /// printer and borrows the hub's. nil = nothing to say.
    var note: String?

    init(available: Bool, reason: String? = nil, fix: String? = nil, with: String? = nil, name: String? = nil,
         engine: String? = nil, hubVersion: String? = nil, note: String? = nil) {
        self.note = note
        self.available = available; self.reason = reason; self.fix = fix; self.with = with; self.name = name
        self.engine = engine; self.hubVersion = hubVersion
    }

    /// The reason, then the fix, as the hub said them.
    var explanation: String { [reason, fix].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " ") }
}

/// `GET /v1/slicer/version`, the parts the app reads.
struct SlicerVersionInfo: Equatable {
    var versionCheck: OrcaVersionCheck?
    var preview: OrcaPreviewInfo?
    /// nil when the hub does not say and nothing implies mixing works: the row stays hidden.
    var mixAvailability: MixAvailability?
    /// nil from a hub that does not send `can_compare`: the Compare row stays hidden.
    var compareAvailability: CompareAvailability?

    init(versionCheck: OrcaVersionCheck?, preview: OrcaPreviewInfo?, mixAvailability: MixAvailability? = nil,
         compareAvailability: CompareAvailability? = nil) {
        self.versionCheck = versionCheck; self.preview = preview; self.mixAvailability = mixAvailability
        self.compareAvailability = compareAvailability
    }
}

// MARK: - The 2.5 settings list

/// `GET /v1/slicer/schema?orca=preview`: the preview's own settings list, and what differs from today's.
struct PreviewSchema: Equatable {
    var schema: SlicerSchema
    var message: String
    var newKeys: Set<String>
    var removedKeys: [String]
    /// key -> (type today, type in the preview)
    var changedType: [String: [String]]
    var versionCheck: OrcaVersionCheck?

    enum Change: String, CaseIterable, Identifiable {
        case all, new, changed, removed
        var id: String { rawValue }
    }

    func change(of key: String) -> Change? {
        if newKeys.contains(key) { return .new }
        if changedType[key] != nil { return .changed }
        return nil
    }
}

// MARK: - Comparing a slice on both

/// One row of a comparison: the figure on today's OrcaSlicer and on the preview.
struct CompareRow: Equatable {
    var normal: Double?
    var preview: Double?
    var same: Bool
    var changePct: Double?

    init(normal: Double?, preview: Double?, same: Bool, changePct: Double? = nil) {
        self.normal = normal; self.preview = preview; self.same = same; self.changePct = changePct
    }

    init(json: Any?) {
        let o = (json as? [String: Any]) ?? [:]
        func num(_ k: String) -> Double? { (o[k] as? NSNumber).flatMap { CFGetTypeID($0) == CFBooleanGetTypeID() ? nil : $0.doubleValue } }
        self.init(normal: num("normal"), preview: num("preview"), same: (o["same"] as? Bool) ?? false, changePct: num("change_pct"))
    }
}

struct CompareSettingChange: Equatable, Identifiable {
    var key: String
    var label: String
    var normal: String
    var preview: String
    var id: String { key }
}

/// `summary` of `GET /v1/slicer/compare/{id}`, once both slices are done.
struct CompareSummary: Equatable {
    var normalOrca: String
    var previewOrca: String
    var printTimeS: CompareRow
    var filamentG: CompareRow
    var gramsPerFilament: [CompareRow]
    var toolChanges: CompareRow
    var layers: CompareRow
    var bedFirstLayerC: CompareRow
    var bedOtherLayersC: CompareRow
    var nozzleFirstC: CompareRow
    var settingsChanged: [CompareSettingChange]
    var onlyInPreview: Int
    var onlyInNormal: Int
    /// The hub's plain-English difference, in its order. Shown as it came.
    var sentences: [String]
}

struct CompareStatus: Equatable {
    enum State: String { case running, done, failed }
    var id: String
    var state: State
    var message: String
    var profilesNote: String?
    var summary: CompareSummary?

    var isFinished: Bool { state != .running }
}

// MARK: - Colour mixing

/// ONE MIXED COLOUR on a slice: two or three of this slice's filaments (1-based) as thin alternating layers.
struct MixRequest: Equatable {
    enum ApplyTo: Equatable {
        case model
        case objects([Int])
    }
    var components: [Int]
    var ratio: [Double]
    /// Two components only: the first one's share at the bottom and at the top. Needs fine layers (the hub switches them on).
    var gradient: (from: [Double], to: [Double])?
    var fineLayers: Bool
    var applyTo: ApplyTo

    init(components: [Int], ratio: [Double], gradient: (from: [Double], to: [Double])? = nil, fineLayers: Bool = false,
         applyTo: ApplyTo = .model) {
        self.components = components; self.ratio = ratio; self.gradient = gradient
        self.fineLayers = fineLayers; self.applyTo = applyTo
    }

    static func == (a: MixRequest, b: MixRequest) -> Bool {
        a.components == b.components && a.ratio == b.ratio && a.fineLayers == b.fineLayers && a.applyTo == b.applyTo
            && a.gradient?.from == b.gradient?.from && a.gradient?.to == b.gradient?.to
    }

    /// Fine layers are what is printed: asked for, or forced by a gradient.
    var printsFineLayers: Bool { fineLayers || gradient != nil }

    var wire: [String: Any] {
        var o: [String: Any] = ["components": components, "ratio": ratio, "fine_layers": printsFineLayers]
        if let g = gradient { o["gradient"] = ["from": g.from, "to": g.to] } else { o["gradient"] = NSNull() }
        switch applyTo {
        case .model: o["apply_to"] = "model"
        case .objects(let ids): o["apply_to"] = ids.map { ["object": $0] }
        }
        return o
    }
}

/// How close a predicted colour is to the one asked for, in the hub's words.
struct MixCloseness: Equatable {
    var deltaE: Double?
    var band: String
    var phrase: String

    init?(json: Any?) {
        guard let o = json as? [String: Any] else { return nil }
        deltaE = (o["delta_e"] as? NSNumber)?.doubleValue
        band = (o["band"] as? String) ?? ""
        phrase = (o["phrase"] as? String) ?? ""
    }
}

struct MixSuggestion: Equatable, Identifiable {
    var components: [Int]
    var ratio: [Double]
    var predicted: String
    var closeness: MixCloseness?
    var sentence: String
    var id: String { components.map(String.init).joined(separator: "+") + "@" + ratio.map { String(format: "%.1f", $0) }.joined(separator: ":") }
}

struct MixPreview: Equatable {
    var components: [Int]
    var ratio: [Double]
    var printedRatio: [Double]
    var predicted: String
    var closeness: MixCloseness?
    var note: String?
}

/// `POST /v1/slicer/mix/suggest`.
struct MixSuggestAnswer: Equatable {
    var suggestions: [MixSuggestion]
    var preview: MixPreview?
    var assumption: String
    /// "bambu_recipes" when the suggestions are Bambu's own MEASURED colour recipes (the H3C, asked with its `printer`),
    /// "prediction" when the hub fell back to its own arithmetic for such a printer, nil from any other answer.
    var source: String? = nil
    /// Where the suggestions come from, in the hub's words (with `source`).
    var basis: String? = nil
    /// The hub's note on the recipes (Bambu measured them with fine layers).
    var note: String? = nil

    /// The suggestions are Bambu's measured recipes.
    var measured: Bool { source == "bambu_recipes" }
}

/// What `POST /v1/slicer/mix/suggest` is asked.
struct MixSuggestQuery: Equatable {
    var target: String?
    /// Filament number (1-based, head 1 first) and its colour.
    var filaments: [(slot: Int, colour: String)]
    var maxComponents: Int = 3
    var fineLayers: Bool = false
    var preview: (components: [Int], ratio: [Double])?
    /// The printer the mix is for. On the H3C the hub then suggests from Bambu's own measured colour recipes. nil sends no key.
    var printer: String? = nil

    static func == (a: MixSuggestQuery, b: MixSuggestQuery) -> Bool {
        a.target == b.target && a.filaments.map(\.slot) == b.filaments.map(\.slot) && a.filaments.map(\.colour) == b.filaments.map(\.colour)
            && a.maxComponents == b.maxComponents && a.fineLayers == b.fineLayers
            && a.preview?.components == b.preview?.components && a.preview?.ratio == b.preview?.ratio && a.printer == b.printer
    }

    func body() throws -> Data {
        var o: [String: Any] = ["filaments": filaments.map { ["slot": $0.slot, "colour": $0.colour] },
                                "max_components": maxComponents, "fine_layers": fineLayers]
        if let target { o["target"] = target }
        if let printer { o["printer"] = printer }
        if let p = preview { o["preview"] = ["components": p.components, "ratio": p.ratio] }
        return try JSONSerialization.data(withJSONObject: o)
    }
}

/// One way of printing a mix: how many extra tool changes and how much longer, in the hub's words.
struct MixCost: Equatable {
    var toolChanges: Int?
    var extraTimeS: Int?
    var sentence: String

    init?(json: Any?) {
        guard let o = json as? [String: Any] else { return nil }
        toolChanges = (o["tool_changes"] as? NSNumber)?.intValue
        extraTimeS = (o["extra_time_s"] as? NSNumber)?.intValue
        sentence = (o["sentence"] as? String) ?? ""
    }
    init(toolChanges: Int?, extraTimeS: Int?, sentence: String) {
        self.toolChanges = toolChanges; self.extraTimeS = extraTimeS; self.sentence = sentence
    }
}

/// `POST /v1/slicer/mix/estimate`: the cost of each mix BEFORE anything is sliced.
struct MixEstimate: Equatable {
    struct PerMix: Equatable {
        var layers: Int?
        /// "whole_layers" or "fine_layers": which one this mix will print with.
        var chosen: String
        var wholeLayers: MixCost?
        var fineLayers: MixCost?
        /// The cost of the way it will actually print.
        var chosenCost: MixCost? { chosen == "fine_layers" ? fineLayers : (wholeLayers ?? fineLayers) }
    }
    var perMix: [PerMix]
    var notes: [String]
    var basis: String
}

/// What `POST /v1/slicer/mix/estimate` is asked.
struct MixEstimateQuery: Equatable {
    var mix: [MixRequest]
    var modelPath: String?
    var heightMm: Double?
    var filaments: Int?
    var machine: String?
    var printer: String?

    func body() throws -> Data {
        var o: [String: Any] = ["mix": mix.map(\.wire)]
        if let modelPath { o["model_path"] = modelPath } else if let heightMm { o["height_mm"] = heightMm }
        if let filaments { o["filaments"] = filaments }
        if let machine { o["machine"] = machine }
        if let printer { o["printer"] = printer }
        return try JSONSerialization.data(withJSONObject: o)
    }
}

/// `mix` on a slicing job: what was mixed, what it was predicted to cost, and (from the finished file) what it really did.
struct SliceMixReport: Equatable {
    struct Slot: Equatable {
        var slot: Int
        var components: [Int]
        var printedRatio: [Double]
        var predictedColour: String?
    }
    var slots: [Slot]
    var notes: [String]
    var estimateSentence: String?
    /// `actual.sentences`, read off the finished G-code: the real extra tool changes and time.
    var actualSentences: [String]
    var extraToolChanges: Int?
    var extraTimeS: Int?
}

// MARK: - Spoolman

/// `GET /v1/printers/{id}/filament/spoolman`.
struct SpoolmanList: Equatable {
    struct Spool: Equatable, Identifiable {
        var id: Int
        var material: String?
        var name: String?
        var brand: String?
        var colourHex: String?
        var remainingG: Double?
        var archived: Bool
        /// `make_preset`: nil from a hub older than the route (no button).
        var makePreset: MakePreset?

        struct MakePreset: Equatable {
            var eligible: Bool
            var presetId: String?
            var presetName: String?
            var whyNot: String?
        }

        /// "Polymaker PLA Galaxy Black".
        var title: String {
            let words = [brand, material, name].compactMap { $0?.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
            return words.isEmpty ? "Spool #\(id)" : words.joined(separator: " ")
        }
    }
    var available: Bool
    var spools: [Spool]
    var note: String?
}

/// `POST /v1/slicer/my-presets/from-spool`.
struct SpoolPresetResult: Equatable {
    struct Line: Equatable { var label: String; var value: String }
    var preset: MyPreset
    var created: Bool
    var parentName: String?
    var set: [Line]
    var notes: [String]
}

/// Whether the hub says this printer has Spoolman (`spoolman` on `GET /v1/printers/{id}/filament`).
struct SpoolmanPresence: Decodable, Equatable {
    var available: Bool
}

// MARK: - Finding a filament profile (any vendor's) to import as My preset

/// One hit of `GET /v1/slicer/filament-profiles/search`: a filament Orca ships, from any vendor.
struct FilamentProfileHit: Equatable, Identifiable {
    var name: String
    var brand: String?
    var material: String?
    var vendor: String
    var vendorName: String?
    /// With `vendor`, what an import names.
    var profile: String
    var nozzleFirst: Double?
    var nozzleOther: Double?
    /// Plate -> (first layer, other layers), only the plates the profile heats.
    var bed: [(plate: String, first: Double?, other: Double?)]
    var density: Double?
    /// nil without a printer.
    var compatible: Bool?
    /// false: the slicer has no profile of that material for the printer, so it cannot be imported for it.
    var importable: Bool?
    /// The hub's sentences about what an import will do.
    var notes: [String]
    var id: String { vendor + "/" + profile }

    static func == (a: Self, b: Self) -> Bool { a.id == b.id && a.notes == b.notes && a.compatible == b.compatible }

    /// "Works with this printer as is", or the hub's own note.
    var fitLine: String? {
        if compatible == true { return "Works with this printer as is." }
        return notes.first
    }
}

struct FilamentProfileSearch: Equatable {
    var total: Int
    var note: String?
    var results: [FilamentProfileHit]
}

/// `POST /v1/slicer/my-presets/from-profile`.
struct ProfilePresetResult: Equatable {
    struct Line: Equatable { var label: String; var value: String; var why: String? }
    var preset: MyPreset
    var created: Bool
    var parentName: String?
    var asIs: Bool
    var copied: [Line]
    var adapted: [Line]
    var kept: [Line]
    var notes: [String]
}

// MARK: - A logo's colours

/// `LogoColour` (docs/HUB-API-CONTRACT.md, "A multicolour logo"): one colour of the picture and the head that prints it.
struct LogoColour: Equatable, Identifiable {
    var colour: Int
    var hex: String
    var head: Int?
    var areaMm2: Double?
    var role: String
    /// The reel it goes on is a visibly different colour.
    var far: Bool
    var reelHex: String?
    var reelName: String?
    /// The hub's sentence for this colour, shown as it came.
    var words: String
    var id: Int { colour }
}

/// `GET /v1/cad/designs/{id}/revisions/{rev}/colours?printer=`.
struct LogoColours: Equatable {
    var colours: [LogoColour]
    /// Where each colour would go on that printer's reels NOW. nil without a printer, or when the printer has not said.
    var now: [LogoColour]?
    var differs: Bool
    var nowNote: String?
    var notes: [String]
    var minFeatureMm: Double?

    /// What the screen lists: the reels as they are now when the hub could say, else as the file was built.
    var shown: [LogoColour] { now ?? colours }
}

// MARK: - Wire

enum OrcaMixWire {
    private static func object(_ data: Data) throws -> [String: Any] {
        guard let o = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else {
            throw HubError.decoding("The hub's answer was not what the app expected.")
        }
        return o
    }
    private static func num(_ v: Any?) -> Double? {
        guard let n = v as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID() else { return nil }
        return n.doubleValue
    }
    private static func nums(_ v: Any?) -> [Double] { ((v as? [Any]) ?? []).compactMap(num) }
    private static func ints(_ v: Any?) -> [Int] { ((v as? [Any]) ?? []).compactMap { num($0).map { Int($0) } } }
    private static func text(_ v: Any?) -> String? {
        if let s = v as? String { return s }
        if let n = num(v) { return n == n.rounded() ? String(Int(n)) : String(n) }
        if let a = v as? [Any] { return a.compactMap { text($0) }.joined(separator: ", ") }
        return nil
    }

    static func version(from data: Data) throws -> SlicerVersionInfo {
        let o = try object(data)
        var preview: OrcaPreviewInfo?
        if let p = o["orca_preview"] as? [String: Any] {
            preview = OrcaPreviewInfo(on: (p["on"] as? Bool) ?? false, settingsFor: p["settings_for"] as? String,
                                      profilesNote: p["profiles_note"] as? String,
                                      versionCheck: OrcaVersionCheck(json: p["orca_version_check"]))
        }
        // `can_mix` is the answer. A hub that predates it: mixing works if it slices with 2.5 (`orca_choice.version`) or its preview
        // is on; otherwise unknown, and the row stays hidden.
        func nonEmpty(_ v: Any?) -> String? { (v as? String).flatMap { $0.isEmpty ? nil : $0 } }
        var mixing: MixAvailability?
        if let can = o["can_mix"] as? Bool {
            mixing = MixAvailability(available: can, reason: nonEmpty(o["can_mix_reason"]), fix: nonEmpty(o["can_mix_fix"]),
                                     engine: nonEmpty(o["mix_engine"]))
        } else if let v = (o["orca_choice"] as? [String: Any])?["version"] as? String, v.hasPrefix("2.5") {
            mixing = MixAvailability(available: true)
        } else if preview?.on == true {
            mixing = MixAvailability(available: true)
        }
        var comparing: CompareAvailability?
        if let can = o["can_compare"] as? Bool {
            let with = nonEmpty(o["compare_with"])
            comparing = CompareAvailability(available: can, reason: nonEmpty(o["can_compare_reason"]), fix: nonEmpty(o["can_compare_fix"]),
                                            with: with, name: nonEmpty(o["compare_name"]) ?? with.map { "OrcaSlicer \($0)" },
                                            engine: nonEmpty(o["compare_engine"]),
                                            hubVersion: nonEmpty((o["orca_choice"] as? [String: Any])?["version"]),
                                            note: nonEmpty(o["compare_note"]))
        }
        return SlicerVersionInfo(versionCheck: OrcaVersionCheck(json: o["orca_version_check"]), preview: preview, mixAvailability: mixing,
                                 compareAvailability: comparing)
    }

    static func previewSchema(from data: Data) throws -> PreviewSchema {
        let schema = try SlicerWire.schema(from: data)
        let o = try object(data)
        let p = (o["preview"] as? [String: Any]) ?? [:]
        let d = (p["differences"] as? [String: Any]) ?? [:]
        var changed: [String: [String]] = [:]
        for (k, v) in (d["changed_type"] as? [String: Any]) ?? [:] { changed[k] = (v as? [String]) ?? [] }
        return PreviewSchema(schema: schema, message: (p["message"] as? String) ?? "",
                             newKeys: Set((d["new"] as? [String]) ?? []), removedKeys: (d["removed"] as? [String]) ?? [],
                             changedType: changed, versionCheck: OrcaVersionCheck(json: o["orca_version_check"]))
    }

    static func compare(from data: Data) throws -> CompareStatus {
        let o = try object(data)
        guard let id = o["compare_id"] as? String else { throw HubError.decoding("The comparison had no id.") }
        var summary: CompareSummary?
        if let s = o["summary"] as? [String: Any] {
            let settings = (s["settings"] as? [String: Any]) ?? [:]
            let counts = (settings["counts"] as? [String: Any]) ?? [:]
            let changed = ((settings["changed"] as? [[String: Any]]) ?? []).compactMap { c -> CompareSettingChange? in
                guard let key = c["key"] as? String else { return nil }
                return CompareSettingChange(key: key, label: (c["label"] as? String) ?? key,
                                            normal: text(c["normal"]) ?? "", preview: text(c["preview"]) ?? "")
            }
            summary = CompareSummary(
                normalOrca: (s["normal_orca"] as? String) ?? "", previewOrca: (s["preview_orca"] as? String) ?? "",
                printTimeS: CompareRow(json: s["print_time_s"]), filamentG: CompareRow(json: s["filament_g"]),
                gramsPerFilament: ((s["grams_per_filament"] as? [Any]) ?? []).map { CompareRow(json: $0) },
                toolChanges: CompareRow(json: s["tool_changes"]), layers: CompareRow(json: s["layers"]),
                bedFirstLayerC: CompareRow(json: s["bed_first_layer_c"]), bedOtherLayersC: CompareRow(json: s["bed_other_layers_c"]),
                nozzleFirstC: CompareRow(json: s["nozzle_first_c"]), settingsChanged: changed,
                onlyInPreview: (counts["only_in_preview"] as? NSNumber)?.intValue ?? ((settings["only_in_preview"] as? [Any])?.count ?? 0),
                onlyInNormal: (counts["only_in_normal"] as? NSNumber)?.intValue ?? ((settings["only_in_normal"] as? [Any])?.count ?? 0),
                sentences: (s["sentences"] as? [String]) ?? [])
        }
        return CompareStatus(id: id, state: CompareStatus.State(rawValue: (o["state"] as? String) ?? "") ?? .running,
                             message: (o["message"] as? String) ?? "", profilesNote: o["profiles_note"] as? String,
                             summary: summary)
    }

    static func suggest(from data: Data) throws -> MixSuggestAnswer {
        let o = try object(data)
        let suggestions = ((o["suggestions"] as? [[String: Any]]) ?? []).compactMap { s -> MixSuggestion? in
            guard let predicted = s["predicted"] as? String else { return nil }
            return MixSuggestion(components: ints(s["components"]), ratio: nums(s["ratio"]), predicted: predicted,
                                 closeness: MixCloseness(json: s["closeness"]), sentence: (s["sentence"] as? String) ?? "")
        }
        var preview: MixPreview?
        if let p = o["preview"] as? [String: Any], let predicted = p["predicted"] as? String {
            preview = MixPreview(components: ints(p["components"]), ratio: nums(p["ratio"]),
                                 printedRatio: nums(p["printed_ratio"] ?? p["ratio"]), predicted: predicted,
                                 closeness: MixCloseness(json: p["closeness"]),
                                 note: (p["note_printed"] as? String) ?? (p["note"] as? String))
        }
        func nonEmpty(_ v: Any?) -> String? { (v as? String).flatMap { $0.trimmingCharacters(in: .whitespaces).isEmpty ? nil : $0 } }
        return MixSuggestAnswer(suggestions: suggestions, preview: preview, assumption: (o["assumption"] as? String) ?? "",
                                source: nonEmpty(o["source"]), basis: nonEmpty(o["basis"]), note: nonEmpty(o["note"]))
    }

    static func estimate(from data: Data) throws -> MixEstimate {
        let o = try object(data)
        let per = ((o["per_mix"] as? [[String: Any]]) ?? []).map { m in
            MixEstimate.PerMix(layers: (m["layers"] as? NSNumber)?.intValue, chosen: (m["chosen"] as? String) ?? "whole_layers",
                               wholeLayers: MixCost(json: m["whole_layers"]), fineLayers: MixCost(json: m["fine_layers"]))
        }
        return MixEstimate(perMix: per, notes: (o["notes"] as? [String]) ?? [], basis: (o["basis"] as? String) ?? "")
    }

    /// `mix` on a job (`GET /v1/slicer/jobs/{id}`); nil when the job mixed nothing.
    static func jobMix(_ v: Any?) -> SliceMixReport? {
        guard let m = v as? [String: Any] else { return nil }
        let slots = ((m["slots"] as? [[String: Any]]) ?? []).map { s in
            SliceMixReport.Slot(slot: (s["slot"] as? NSNumber)?.intValue ?? 0, components: ints(s["components"]),
                                printedRatio: nums(s["printed_ratio"] ?? s["ratio"]), predictedColour: s["predicted_colour"] as? String)
        }
        let est = m["estimate"] as? [String: Any]
        let actual = m["actual"] as? [String: Any]
        return SliceMixReport(slots: slots, notes: (m["notes"] as? [String]) ?? [], estimateSentence: est?["sentence"] as? String,
                              actualSentences: (actual?["sentences"] as? [String]) ?? [],
                              extraToolChanges: (actual?["extra_tool_changes"] as? NSNumber)?.intValue,
                              extraTimeS: (actual?["extra_time_s"] as? NSNumber)?.intValue)
    }

    static func spoolman(from data: Data) throws -> SpoolmanList {
        let o = try object(data)
        let spools = ((o["spools"] as? [[String: Any]]) ?? []).compactMap { s -> SpoolmanList.Spool? in
            guard let id = num(s["id"]).map({ Int($0) }) else { return nil }
            var make: SpoolmanList.Spool.MakePreset?
            if let mp = s["make_preset"] as? [String: Any] {
                make = .init(eligible: (mp["eligible"] as? Bool) ?? false, presetId: mp["preset_id"] as? String,
                             presetName: mp["preset_name"] as? String, whyNot: mp["why_not"] as? String)
            }
            return SpoolmanList.Spool(id: id, material: s["material"] as? String, name: s["name"] as? String,
                                      brand: s["brand"] as? String, colourHex: s["colour_hex"] as? String,
                                      remainingG: num(s["remaining_g"]), archived: (s["archived"] as? Bool) ?? false,
                                      makePreset: make)
        }
        return SpoolmanList(available: (o["available"] as? Bool) ?? false, spools: spools, note: o["note"] as? String)
    }

    static func spoolPreset(from data: Data) throws -> SpoolPresetResult {
        let o = try object(data)
        guard let pj = o["preset"] as? [String: Any], let preset = SlicerWire.myPreset(json: pj) else {
            throw HubError.decoding("The hub's answer had no preset in it.")
        }
        let set = ((o["set"] as? [[String: Any]]) ?? []).compactMap { l -> SpoolPresetResult.Line? in
            guard let label = (l["label"] as? String) ?? (l["key"] as? String) else { return nil }
            return .init(label: label, value: text(l["value"]) ?? "")
        }
        return SpoolPresetResult(preset: preset, created: (o["created"] as? Bool) ?? true,
                                 parentName: (o["parent"] as? [String: Any])?["name"] as? String, set: set,
                                 notes: (o["notes"] as? [String]) ?? [])
    }

    static func profileSearch(from data: Data) throws -> FilamentProfileSearch {
        let o = try object(data)
        let hits = ((o["results"] as? [[String: Any]]) ?? []).compactMap { h -> FilamentProfileHit? in
            guard let name = h["name"] as? String, let profile = h["profile"] as? String else { return nil }
            let noz = (h["nozzle_c"] as? [String: Any]) ?? [:]
            let bed = ((h["bed_c"] as? [String: Any]) ?? [:]).compactMap { k, v -> (plate: String, first: Double?, other: Double?)? in
                guard let b = v as? [String: Any] else { return nil }
                return (k, num(b["first_layer"]), num(b["other_layers"]))
            }.sorted { $0.plate < $1.plate }
            return FilamentProfileHit(name: name, brand: h["brand"] as? String, material: h["material"] as? String,
                                      vendor: (h["vendor"] as? String) ?? "", vendorName: h["vendor_name"] as? String, profile: profile,
                                      nozzleFirst: num(noz["first_layer"]), nozzleOther: num(noz["other_layers"]), bed: bed,
                                      density: num(h["density_g_cm3"]), compatible: h["compatible"] as? Bool,
                                      importable: h["importable"] as? Bool, notes: (h["notes"] as? [String]) ?? [])
        }
        return FilamentProfileSearch(total: (o["total"] as? NSNumber)?.intValue ?? hits.count, note: o["note"] as? String, results: hits)
    }

    static func profilePreset(from data: Data) throws -> ProfilePresetResult {
        let o = try object(data)
        guard let pj = o["preset"] as? [String: Any], let preset = SlicerWire.myPreset(json: pj) else {
            throw HubError.decoding("The hub's answer had no preset in it.")
        }
        func lines(_ k: String) -> [ProfilePresetResult.Line] {
            ((o[k] as? [[String: Any]]) ?? []).compactMap { l in
                guard let label = (l["label"] as? String) ?? (l["key"] as? String) else { return nil }
                return .init(label: label, value: text(l["value"]) ?? "", why: l["why"] as? String)
            }
        }
        let parent = o["parent"] as? [String: Any]
        return ProfilePresetResult(preset: preset, created: (o["created"] as? Bool) ?? true, parentName: parent?["name"] as? String,
                                   asIs: (parent?["matched"] as? String) == "as_is", copied: lines("copied"),
                                   adapted: lines("adapted"), kept: lines("kept"), notes: (o["notes"] as? [String]) ?? [])
    }

    private static func logoColour(_ c: [String: Any]) -> LogoColour? {
        guard let n = num(c["colour"]).map({ Int($0) }), let hex = c["hex"] as? String else { return nil }
        let reel = c["reel"] as? [String: Any]
        return LogoColour(colour: n, hex: hex, head: num(c["head"] ?? c["extruder"]).map { Int($0) }, areaMm2: num(c["area_mm2"]),
                          role: (c["role"] as? String) ?? "colour", far: (c["far"] as? Bool) ?? false,
                          reelHex: reel?["hex"] as? String, reelName: reel?["name"] as? String, words: (c["words"] as? String) ?? "")
    }

    static func logoColours(from data: Data) throws -> LogoColours {
        let o = try object(data)
        let now = (o["now"] as? [[String: Any]]).map { $0.compactMap(logoColour) }
        return LogoColours(colours: ((o["colours"] as? [[String: Any]]) ?? []).compactMap(logoColour), now: now,
                           differs: (o["differs"] as? Bool) ?? false, nowNote: o["now_note"] as? String,
                           notes: (o["notes"] as? [String]) ?? [], minFeatureMm: num(o["min_feature_mm"]))
    }
}

// MARK: - Plain words for the screens (shared by every screen that shows these, so the Mac app can mirror them)

/// The hub's own prediction, done on the phone so the swatch follows the slider at once (`slicer/mixing.py`
/// `preview_colour`: the colours averaged in proportion to the ratio, in LINEAR light). The hub's answer replaces it when it
/// arrives (it also knows which ratio Orca can really print), so this only has to be the same formula.
enum MixColour {
    static func rgb(_ hex: String) -> (Double, Double, Double) {
        var h = hex.trimmingCharacters(in: .whitespaces)
        if h.hasPrefix("#") { h.removeFirst() }
        let v = UInt32(h.prefix(6), radix: 16) ?? 0
        return (Double((v >> 16) & 0xFF) / 255, Double((v >> 8) & 0xFF) / 255, Double(v & 0xFF) / 255)
    }
    private static func lin(_ c: Double) -> Double { c <= 0.04045 ? c / 12.92 : pow((c + 0.055) / 1.055, 2.4) }
    private static func srgb(_ c: Double) -> Double { c <= 0.0031308 ? c * 12.92 : 1.055 * pow(c, 1 / 2.4) - 0.055 }

    static func predict(_ hexes: [String], _ ratio: [Double]) -> String {
        let total = max(ratio.reduce(0, +), 0.0001)
        var r = 0.0, g = 0.0, b = 0.0
        for (h, w) in zip(hexes, ratio) {
            let c = rgb(h)
            r += lin(c.0) * w / total; g += lin(c.1) * w / total; b += lin(c.2) * w / total
        }
        func byte(_ x: Double) -> Int { Int((min(max(srgb(x), 0), 1) * 255).rounded()) }
        return String(format: "#%02X%02X%02X", byte(r), byte(g), byte(b))
    }
}

enum MixWords {
    /// "60:40" from [60, 40]; "33:33:34" for three.
    static func ratio(_ r: [Double]) -> String {
        let total = r.reduce(0, +)
        guard total > 0 else { return "" }
        return r.map { String(Int(($0 / total * 100).rounded())) }.joined(separator: ":")
    }

    /// "About 1 h 12 min" / "About 46 min".
    static func duration(_ s: Int?) -> String? {
        guard let s, s > 0 else { return nil }
        let m = Int((Double(s) / 60).rounded())
        return m >= 60 ? "\(m / 60) h \(m % 60) min" : "\(max(1, m)) min"
    }
}
