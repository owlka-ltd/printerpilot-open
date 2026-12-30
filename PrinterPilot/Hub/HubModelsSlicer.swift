import Foundation

// The slicer on the Mac (`/v1/slicer/*`, docs/HUB-API-CONTRACT.md "Slicer"). The Mac runs OrcaSlicer; the phone asks
// for a slice, shows the settings Orca defines and shows the result.
//
// WHY THIS FILE PARSES BY HAND AND NOT THROUGH `HubCoding`. The hub keys whole dictionaries by SETTING NAME
// (`keys`, `values`, `overrides`, `override_effects`) and a setting name is a snake_case word such as
// `sparse_infill_density`. `HubCoding`'s decoder is `.convertFromSnakeCase`, which also rewrites dictionary keys, so
// that one would arrive as `sparseInfillDensity` and every lookup by the real name would quietly miss. Parsing through
// `JSONSerialization` keeps every key exactly as Orca spelled it. `SlicerWireTests` pins that.

// MARK: - A setting's value

/// A setting's value the way Orca stores it: one string, or a list of strings for a setting that has one value per
/// extruder. Orca's profile files carry every number as a string ("0.2", "15%"), so nothing here is numeric until a
/// screen needs it to be.
enum SettingValue: Hashable {
    case one(String)
    case many([String])

    init?(json: Any) {
        if let s = Self.scalar(json) { self = .one(s); return }
        guard let a = json as? [Any] else { return nil }
        let parts = a.compactMap(Self.scalar)
        if parts.count == a.count { self = .many(parts); return }
        // Nested lists (a few point-group settings): keep the text rather than dropping the setting.
        if let d = try? JSONSerialization.data(withJSONObject: a), let s = String(data: d, encoding: .utf8) {
            self = .one(s)
        } else {
            return nil
        }
    }

    private static func scalar(_ v: Any) -> String? {
        if let s = v as? String { return s }
        if let n = v as? NSNumber {
            if CFGetTypeID(n) == CFBooleanGetTypeID() { return n.boolValue ? "1" : "0" }
            return n.stringValue
        }
        return nil
    }

    var elements: [String] {
        switch self { case .one(let s): return [s]; case .many(let a): return a }
    }
    var isList: Bool { if case .many = self { return true }; return false }
    /// What goes on the wire: a string, or a list of strings.
    var wire: Any {
        switch self { case .one(let s): return s; case .many(let a): return a }
    }
    /// For a search or a plain readout. Per-extruder values are joined.
    var plainText: String { elements.joined(separator: ", ") }
}

// MARK: - The schema: what each setting IS

enum SettingKind: Equatable {
    case bool, int, float, percent, floatOrPercent, choice, text, point
}

enum SettingLevel: Int, Comparable, CaseIterable {
    case simple = 0, advanced, expert, develop, unspecified
    static func < (a: Self, b: Self) -> Bool { a.rawValue < b.rawValue }
    init(_ s: String?) {
        switch s?.lowercased() {
        case "simple": self = .simple
        case "advanced": self = .advanced
        case "expert": self = .expert
        case "develop": self = .develop
        default: self = .unspecified
        }
    }
}

/// One setting's definition, as the hub took it from Orca. Nothing here is written by the app.
struct SettingDef: Identifiable, Hashable {
    let key: String
    let type: String
    var label: String?
    var tooltip: String?
    var category: String?
    var level: SettingLevel
    var min: Double?
    var max: Double?
    var maxLiteral: Double?
    var enumValues: [String]
    var enumLabels: [String]
    var sidetext: String?
    var multiline: Bool
    /// Orca stores `nil` for "not set here, use the printer's own" (the per-filament retraction overrides). A real U1
    /// preset holds 13 settings that way, so `nil` is a legal value for these and not a typing mistake.
    var nullable: Bool = false
    /// May the customer change it at all. False only for what Orca itself marks read-only, and for a setting the app has
    /// no definition of. The hub's own doubt is NOT in here: see `confident`.
    var editable: Bool
    /// False when the hub is not sure how Orca defines this setting. The hub's own reasons, read from real schema
    /// output, are four: "no label", "type ... is not rendered generically" (points and point groups), "enum with no
    /// readable values", and "upstream marks it read-only". The first three mean the hub cannot draw a polished control,
    /// not that the setting is dangerous, so they are editable here with a note and Orca checks the value on every slice
    /// (it says in its own words if it refuses). The fourth is Orca's own read-only flag and is `editable == false`.
    /// A setting that is not confident is still kept away from the AI helper; that is the hub's rule and is unchanged.
    var confident: Bool
    /// Whether the detail screen warns that the hub is less sure. Not for a setting whose ONLY doubt is a missing
    /// upstream label: the app shows a derived name, there is nothing for the customer to act on, and a note on 105
    /// settings would teach people to ignore it on the point types and empty enums where it matters.
    var showsDoubtNote: Bool { !confident && reasons != ["no label"] }
    /// Why the hub is not sure of this setting, in its own words. Empty for a setting it understands fully.
    var reasons: [String]
    /// Which preset file Orca keeps this setting in -- `process`, `filament`, `machine`, or nil when the hub could not
    /// tell. Read from the schema, which takes it from Orca's own `Preset.cpp`.
    ///
    /// IT IS HOW AN UNCATEGORISED SETTING FINDS A SECTION TO LIVE IN. 546 of the 858 settings carry no Orca category,
    /// so without this they all land in one "Other settings" heap. `sectionTitle` used to get the same answer from the
    /// loaded preset, which meant the heap was what you saw until a slice had been run -- the schema knows it from the
    /// start, so now the sections are right immediately.
    var scope: String?
    /// COULD A SLICE EVER CARRY THIS SETTING? Upstream OrcaSlicer's own answer, which the hub reads from the
    /// function that declared the key and from upstream's `nocli` marker.
    ///
    /// Orca declares 858 configuration keys, and they are not all print settings. `print_time` is a RESULT Orca
    /// writes into the G-code. `datadir` is a command-line option. `exposure_time` belongs to a resin printer.
    /// `inherits` and the whole print-host block (an API key among them) are marked `nocli` by upstream, which
    /// refuses them on the command line the hub drives Orca with. None of those can be changed by slicing, and
    /// until then the app offered 15 of them anyway: the customer changed one, the slice ran, and nothing
    /// happened. Defaults to true so an older hub that does not send it behaves as it did.
    var settable: Bool = true
    /// WHICH KIND of not-a-setting it is, so the screen can say which in one plain sentence instead of one
    /// catch-all apology about the hub not understanding it. nil when `settable`.
    var unsettableClass: String?
    /// WHERE ORCA PUTS IT ON ITS SETTINGS PAGES (PLAN B2, hub #246): the group it sits in on its page, in our own words
    /// ("Walls", "Top and bottom shells"), and its place in Orca's own order across every page (`ui_order`). Both nil from an
    /// older hub and for a setting Orca shows on no page; the section then falls back to the key-word grouping.
    var groupTitle: String? = nil
    var uiOrder: Int? = nil

    /// THIS SETTING'S VALUE IS NEVER PUT ON SCREEN, because it is how to reach a printer -- an address, a
    /// user, a password, an API key.
    ///
    /// Found by review. Making the print-host block `settable: false` stopped it being OFFERED for editing, and
    /// that was mistaken for stopping it being SHOWN: the view-only row renders the value it is refusing to let
    /// you change. A Snapmaker U1's presets happen to hold none of these keys, so nothing appeared on a test
    /// phone -- but OrcaSlicer saves `printhost_apikey` into a user's own printer preset the moment they set up
    /// a network printer in Orca, and it would then have been drawn in plain text.
    ///
    /// Secrets belong in the Keychain and nowhere else: not in a settings list, not in a log, not in an error.
    /// The same key-name rule is asserted on the hub side by `test_no_credential_setting_is_ever_settable`, so
    /// the two cannot disagree about what counts. It deliberately covers the whole block rather than only the
    /// three keys that are obviously secret: hiding a port number costs nothing, and a second narrower list
    /// here would be one upstream rename away from leaking.
    var hidesValue: Bool { Self.hidesValue(key: key) }

    /// The KEY-ONLY form, for the two places that have a key and no definition: the slice result's
    /// "Orca did not use your change" sentence, and the plan card's fallback for a key the schema does not
    /// define. Both rendered the raw value, and neither consulted a `SettingDef` at all -- which is why the
    /// rule is keyed on the name and not on a flag the caller has to remember to look up.
    static func hidesValue(key: String) -> Bool {
        key.contains("printhost") || key == "print_host" || key == "printer_agent"
    }

    var id: String { key }

    var title: String {
        if let l = label?.trimmingCharacters(in: .whitespacesAndNewlines), !l.isEmpty { return l }
        return Self.humanise(key)
    }

    /// "sparse_infill_density" -> "Sparse infill density". Used only when Orca gave the setting no label.
    static func humanise(_ key: String) -> String {
        let words = key.split(separator: "_").map(String.init)
        guard let first = words.first else { return key }
        return ([first.prefix(1).uppercased() + first.dropFirst()] + words.dropFirst()).joined(separator: " ")
    }

    var kind: SettingKind {
        let base = type.hasPrefix("co") ? String(type.dropFirst(2)) : type
        switch base {
        case "Bool", "Bools": return .bool
        case "Int", "Ints": return .int
        case "Float", "Floats": return .float
        case "Percent", "Percents": return .percent
        case "FloatOrPercent", "FloatsOrPercents": return .floatOrPercent
        case "Enum", "Enums": return enumValues.isEmpty ? .text : .choice
        case "Point", "Points", "PointsGroups", "Point3": return .point
        default: return .text
        }
    }

    /// One value per extruder (or a list of points). `coFloats`, `coBools`, `coPoints`.
    var isList: Bool { type.hasSuffix("s") && type != "coPointsGroups" }

    var units: String? {
        guard let s = sidetext?.trimmingCharacters(in: .whitespaces), !s.isEmpty else { return nil }
        return s
    }

    func choiceLabel(for value: String) -> String {
        if let i = enumValues.firstIndex(of: value), i < enumLabels.count, !enumLabels[i].isEmpty { return enumLabels[i] }
        return value
    }

    init(key: String, type: String, label: String? = nil, tooltip: String? = nil, category: String? = nil,
         level: SettingLevel = .unspecified, min: Double? = nil, max: Double? = nil, maxLiteral: Double? = nil,
         enumValues: [String] = [], enumLabels: [String] = [], sidetext: String? = nil, multiline: Bool = false,
         nullable: Bool = false, editable: Bool = true, confident: Bool = true, reasons: [String] = [],
         scope: String? = nil, settable: Bool = true, unsettableClass: String? = nil,
         groupTitle: String? = nil, uiOrder: Int? = nil) {
        self.groupTitle = groupTitle; self.uiOrder = uiOrder
        self.nullable = nullable; self.scope = scope
        self.settable = settable; self.unsettableClass = unsettableClass
        self.key = key; self.type = type; self.label = label; self.tooltip = tooltip; self.category = category
        self.level = level; self.min = min; self.max = max; self.maxLiteral = maxLiteral
        self.enumValues = enumValues; self.enumLabels = enumLabels; self.sidetext = sidetext
        self.multiline = multiline; self.editable = editable; self.confident = confident; self.reasons = reasons
    }

    init?(key: String, json: [String: Any]) {
        guard let type = json["type"] as? String else { return nil }
        func num(_ k: String) -> Double? { (json[k] as? NSNumber)?.doubleValue }
        func text(_ k: String) -> String? {
            guard let s = json[k] as? String, !s.isEmpty else { return nil }
            return s
        }
        let readonly = (json["readonly"] as? Bool) ?? false
        self.init(key: key, type: type, label: text("label"), tooltip: text("tooltip"), category: text("category"),
                  level: SettingLevel(json["level"] as? String), min: num("min"), max: num("max"),
                  maxLiteral: num("max_literal"), enumValues: (json["enum_values"] as? [String]) ?? [],
                  enumLabels: (json["enum_labels"] as? [String]) ?? [], sidetext: text("sidetext"),
                  multiline: (json["multiline"] as? Bool) ?? false,
                  nullable: (json["nullable"] as? Bool) ?? false,
                  editable: !readonly, // A current hub says `confident` itself; its `editable` is the customer's by-hand rule and is true for a
                  // setting whose only doubt is a missing upstream label. An older hub sent no `confident`, and its
                  // `editable` WAS the confidence, so that is the fallback.
                  confident: (json["confident"] as? Bool) ?? (json["editable"] as? Bool) ?? false,
                  reasons: (json["reasons"] as? [String]) ?? [],
                  scope: text("scope"),
                  // An older hub sends neither, and for it every setting stays settable: it behaves as it did
                  // rather than hiding 221 settings behind a fact it never stated.
                  settable: (json["settable"] as? Bool) ?? true,
                  unsettableClass: text("unsettable_class"),
                  groupTitle: text("group_title"),
                  uiOrder: (json["ui_order"] as? NSNumber)?.intValue)
    }
}

struct SlicerSchema: Equatable {
    var orcaTag: String
    var keys: [String: SettingDef]
    var renameMap: [String: String]

    var count: Int { keys.count }
}

// MARK: - Presets

struct SlicerPresetEntry: Identifiable, Hashable {
    enum Compatibility: String { case yes, unverified }
    var name: String
    var vendor: String
    var compatibility: Compatibility
    /// For a machine preset: "0.4", from Orca's `printer_variant`. Empty otherwise.
    var variant: String
    var id: String { "\(vendor)/\(name)" }
}

struct SlicerPresets: Equatable {
    var matchedModels: [String]
    var machine: [SlicerPresetEntry]
    var process: [SlicerPresetEntry]
    var filament: [SlicerPresetEntry]
    /// Which slicer the hub will use for this printer: `"bambu_studio"` for a printer its catalogue routes to Bambu Studio
    /// (today only the H3C, HUB-API-EXTENSIONS §8b), nil (Orca) for every other. The hub's own routing decision.
    var engine: String? = nil
    /// Orca ships no profile for this printer. The three lists are empty and the screen says so.
    var hasNoProfiles: Bool { matchedModels.isEmpty }
    /// Sliced by Bambu Studio, so each colour of the slice is matched to a loaded TRAY (`trays` on the slice).
    var slicesWithTrays: Bool { engine == Self.bambuStudio }
    static let bambuStudio = "bambu_studio"
}

/// What the chosen presets hold, what Orca itself uses for everything they are silent about, and which preset FILE each
/// setting lives in. A setting can be changed exactly when it is in `values` OR in `defaults`.
struct SlicerPresetValues: Equatable {
    var vendor: String
    var machine: String
    var process: String
    var filament: String
    var values: [String: SettingValue]
    var source: [String: String]
    /// Orca's own value for every setting a slice can change that the presets do not mention. nil when the hub does
    /// not say (an older hub, or Orca could not be asked: see `defaultsError`).
    var defaults: [String: SettingValue]? = nil
    /// Why `defaults` is missing, in the hub's words, when it tried and could not.
    var defaultsError: String? = nil
    /// Held by a preset but not defined by this Orca at all (a printer maker's own addition): Orca ignores them.
    var unrecognised: Set<String> = []

    /// The value in force before the customer touches anything.
    func base(_ key: String) -> SettingValue? { values[key] ?? defaults?[key] }
}

// MARK: - Jobs

struct SliceFailureDetail: Equatable {
    var kind: String
    var message: String
    var exitCode: Int?
    /// A message Orca itself printed that the hub matched. Verbatim.
    var recognised: String?
    var stdout: String
    var stderr: String
    var log: String

    var hasRawOutput: Bool { ![stdout, stderr, log].allSatisfy { $0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty } }

    /// The kind the app gives a slice the HUB refused before Orca ran, because a setting is outside what the printer takes
    /// (hub `limits.py`, a 422 with `limit_issues`). `recognised` then holds the setting's key.
    static let printerLimit = "printer_limit"

    /// Does this failure name a setting the customer can open? Orca's own refusal of a value, or the hub's printer limits.
    var namesASetting: Bool { kind == "invalid_setting" || kind == Self.printerLimit }

    /// A slice the hub refused at the tap because a setting is outside the printer's limits: a failed slice like any other
    /// (nothing sliced, nothing sent), naming the setting so the page can offer "Open that setting". nil when the refusal
    /// names no setting.
    static func refused(_ f: SlicerFailure) -> SliceFailureDetail? {
        guard !f.limitKeys.isEmpty else { return nil }
        return SliceFailureDetail(kind: printerLimit, message: f.message, exitCode: nil, recognised: f.limitKeys.joined(separator: " "),
                                  stdout: "", stderr: "", log: "")
    }
}

struct OverrideEffect: Equatable {
    var requested: SettingValue?
    var resolved: SettingValue?
    var applied: Bool
}

struct SliceResult: Equatable {
    var ok: Bool
    var error: SliceFailureDetail?
    var gcodePath: String?
    var predictedTimeS: Int?
    var filamentG: Double?
    var filamentMm: Double?
    var filamentCost: Double?
    var layerCount: Int?
    var objectHeightMm: Double?
    var warnings: [String]
    var plateCount: Int
    var overrideEffects: [String: OverrideEffect]
    /// Grams for each filament, in slice order (`grams_per_filament`, hub). nil from an older hub or a file with no line.
    var gramsPerFilament: [Double]? = nil
}

struct SlicerJob: Equatable {
    enum State: String { case queued, running, done, doneWithViolations = "done_with_violations", failed, cancelled, unknown }

    var id: String
    var state: State
    /// "baseline" (the preset as it is) or "candidate" (with the customer's changes).
    var phase: String
    var stage: String
    var percent: Double?
    var message: String
    var elapsed: Double
    var model: String
    var machine: String
    var process: String
    var filament: [String]
    var overrides: [String: SettingValue]
    var hasPlan: Bool
    var result: SliceResult?
    var baseline: SliceResult?
    var planError: String?
    var warnings: [String]
    /// What the hub made this calibration job with (`request.calibration`), when it is one.
    var calibration: CalibrationRun? = nil
    /// The mixed colours on this slice and what they really cost (`mix`, hub). nil when nothing was mixed.
    var mix: SliceMixReport? = nil

    /// Done, failed, or a state this app does not know. An unknown state counts as finished so the screen can never
    /// poll forever.
    var isFinished: Bool { !(state == .queued || state == .running) }
    var succeeded: Bool { (state == .done || state == .doneWithViolations) && result?.ok == true }
}

struct SlicePlanChange: Equatable, Identifiable {
    var key: String
    var label: String
    var old: SettingValue?
    var new: SettingValue?
    var id: String { key }
}

struct SlicePlanDelta: Equatable {
    var before: Double?
    var after: Double?
    var delta: Double?
}

struct SliceRiskFlag: Equatable, Identifiable {
    var kind: String
    var message: String
    var layer: Int
    var id: String { "\(kind)-\(layer)-\(message.hashValue)" }
}

struct SlicePlan: Equatable {
    var summary: String
    var changes: [SlicePlanChange]
    var notApplied: [String]
    var time: SlicePlanDelta
    var grams: SlicePlanDelta
    var layers: SlicePlanDelta
    var risks: [SliceRiskFlag]
}

// MARK: - Requests and refusals

struct SliceRequest: Equatable {
    var modelPath: String
    var printerId: String
    var vendor: String?
    var machine: String
    var process: String
    var filament: String
    /// A multi-colour file slices with SEVERAL filaments, one per slot, in slot order. Empty (or one) means just `filament`.
    var filamentList: [String] = []
    var overrides: [String: SettingValue]
    /// What the customer said to the assistant (`POST /v1/ask/slice`). Nil for an ordinary slice.
    var askText: String?
    /// Changes the assistant proposed and the customer has said yes to, sent back with `confirmed`. The hub checks a
    /// proposal the way it checks anything the assistant asks for; a plain override is the customer's own and is not.
    var proposals: [AskProposal] = []
    var confirmed: [AskConfirm] = []
    /// What to do with the plate before slicing (which plate, arrange, orient, rotate, scale, copies). Left at its
    /// defaults, NO `plate` key is sent at all, so the hub slices exactly as it did before the app had these controls.
    var plate = SlicePlateOptions()
    /// One object's own settings and height ranges (PLAN C2). Empty sends no `objects` key, so the slice is as before.
    var objects: [SliceObjectRequest] = []
    /// Painting on the model (PLAN C3). Empty sends no `paint` key, so the slice is as before.
    var paint: [PaintStroke] = []
    /// Mixed colours (hub). Empty sends no `mix` or `mix_compare` key, so the slice is exactly as before. A mix is an ordinary
    /// slice: the hub slices with OrcaSlicer 2.5.1 and needs no `orca` key (it still accepts "preview" or "normal").
    var mix: [MixRequest] = []
    /// Also slice it WITHOUT the mix, so the result can say what mixing really added. Costs one more slice.
    var mixCompare = false
    /// A Bambu Studio printer (the H3C): one loaded tray slot per colour of the slice, in colour order. nil sends no
    /// `trays` key, so every other slice body is exactly as before.
    var trays: [Int]? = nil

    /// JSON by hand for the same reason the responses are parsed by hand: `overrides` is keyed by setting name.
    func body() throws -> Data {
        var o: [String: Any] = ["model_path": modelPath, "printer": printerId, "machine": machine,
                                "process": process, "filament": filamentList.count > 1 ? filamentList : filament]
        if let vendor { o["vendor"] = vendor }
        if !overrides.isEmpty { o["overrides"] = overrides.mapValues(\.wire) }
        if let askText { o["request"] = askText }
        if !proposals.isEmpty { o["proposals"] = proposals.map { ["key": $0.key, "value": $0.value, "why": $0.why] } }
        if !confirmed.isEmpty { o["confirmed"] = confirmed.map { ["key": $0.key, "value": $0.value] } }
        if let p = plate.wire { o["plate"] = p }
        if !objects.isEmpty { o["objects"] = objects.map(\.wire) }
        if !paint.isEmpty { o["paint"] = paint.map(\.wire) }
        if let trays { o["trays"] = trays }
        if !mix.isEmpty {
            o["mix"] = mix.map(\.wire)
            o["mix_compare"] = mixCompare
        }
        return try JSONSerialization.data(withJSONObject: o)
    }
}

/// THE PLATE CONTROLS ORCA ALREADY HAS (plan Stage C1). The hub has always taken `plate: {...}` on `POST /v1/slicer/slice`
/// and turned it into Orca's own command-line flags (`slicer/runner.py` `plate_args`); the app never sent it.
///
/// THE DEFAULTS ARE THE HUB'S DEFAULTS, and only a field the customer CHANGED is sent. That matters twice over: an untouched
/// screen must slice byte-for-byte as before, and the hub has its own rule for a field that is absent (a plate the app laid
/// out with copies is sliced with arrange OFF unless `arrange` is given), which an always-sent `arrange: true` would overrule.
struct SlicePlateOptions: Equatable {
    /// 0 = every plate in the file (Orca's `--slice 0`; the hub reports the first). N = only plate N, counted from 1.
    var plate = 0
    /// Orca packs the objects onto the plate (`--arrange 1`, the hub's default). Off keeps them where the file puts them.
    var arrange = true
    /// Orca turns each object to the side it prints best on (`--orient 1`). Off by default, as in the hub.
    var orient = false
    /// Degrees. Z turns the part on the plate; X and Y tip it over.
    var rotateZ = 0
    var rotateX = 0
    var rotateY = 0
    /// Size as a percentage; Orca takes a factor (`--scale 1.5`).
    var scalePercent = 100
    /// How many of the object to slice (`--clone-objects N`). For a single-object file such as an STL.
    var copies = 1

    var isDefault: Bool { self == SlicePlateOptions() }

    /// The `plate` object for the request: only what differs from the defaults, nil when nothing does.
    var wire: [String: Any]? {
        var o: [String: Any] = [:]
        if plate != 0 { o["plate"] = plate }
        if !arrange { o["arrange"] = false }
        if orient { o["orient"] = true }
        if rotateZ != 0 { o["rotate"] = rotateZ }
        if rotateX != 0 { o["rotate_x"] = rotateX }
        if rotateY != 0 { o["rotate_y"] = rotateY }
        if scalePercent != 100 { o["scale"] = Double(scalePercent) / 100 }
        if copies > 1 { o["clone_objects"] = String(copies) }
        return o.isEmpty ? nil : o
    }
}

/// One change the assistant proposed, in the form the hub takes it back.
struct AskProposal: Equatable { var key: String; var value: String; var why: String }

/// A yes. The hub gave this exact pair with the held change, and it is sent back UNCHANGED: a yes is bound to the
/// value the customer saw, so the app never builds one from a key alone.
struct AskConfirm: Equatable { var key: String; var value: String }

// MARK: - What the assistant did to a slice (`POST /v1/ask/slice`)

/// The exact lines a script change adds and removes, so the customer is asked about the lines and not about a name.
struct ScriptDiff: Equatable { var added: [String]; var removed: [String] }

/// A change the assistant made. Listed in the order the hub returned it, which is the order of what matters; the app
/// never re-sorts it.
struct AskedChange: Equatable, Identifiable {
    var id: String { key }
    var key: String
    var label: String
    var from: SettingValue?
    var to: SettingValue
    /// "Infill density: 15% to 40%. A denser inside makes it stronger", written by the hub.
    var sentence: String
    /// A different printer profile, print profile or filament rather than a setting.
    var isPreset: Bool
    var diff: ScriptDiff?
}

/// A change the assistant wanted to make that the hub did NOT apply, because it needs the customer's yes. It is shown
/// as not applied, with the exact value, and the one tap that applies it sends `confirm` back as it was given.
struct HeldChange: Equatable, Identifiable {
    var id: String { key }
    var key: String
    var label: String
    var sentence: String
    var why: String
    var gateKind: String
    /// The hub's own words, which say it is a safety check and not a limit.
    var gateReason: String
    var diff: ScriptDiff?
    var value: String
    var confirm: AskConfirm
    var edit: AskProposal { AskProposal(key: key, value: value, why: why) }
}

struct AskSliceAnswer: Equatable {
    var started: Bool
    var message: String
    var job: SlicerJob?
    var changes: [AskedChange]
    var held: [HeldChange]
    var refused: [SlicerFailure.Rejected]
    /// kind ("machine", "process", "filament") to the preset name the assistant switched to.
    var presets: [String: String]
    var refusedWords: String?
}

/// A refusal from a slicer route. `reason` and `fix` are the hub's words, shown as they are. A 422 on a slice can
/// carry `rejected`: one line per refused change.
struct SlicerFailure: Error, Equatable {
    struct Rejected: Equatable {
        var key: String
        var reason: String
        /// Where a per-object refusal applies ("object 2", "object 2, 20-30 mm"), in the hub's words. nil otherwise.
        var place: String? = nil
    }
    var status: Int
    var reason: String
    var fix: String
    var rejected: [Rejected] = []
    /// The keys of the settings the hub's printer-limits check STOPPED the slice on (`limit_issues` with severity "stop").
    var limitKeys: [String] = []

    var message: String {
        ([reason, fix].filter { !$0.isEmpty } + rejected.map { r in r.place.map { "\(r.reason) (\($0))" } ?? r.reason }).joined(separator: " ")
    }
}

// MARK: - Wire

enum SlicerWire {
    /// What a slicer route's status means. A 404 with no words (or aiohttp's own "404: Not Found", which is what a hub
    /// WITHOUT the route says) is `HubError.notFound`; a 404 with the hub's own reason is a real answer, such as "no
    /// schema has been generated yet", and keeps its words.
    static func result(status: Int, data: Data) throws -> Data {
        switch status {
        case 200..<300: return data
        case 401, 403: throw HubError.unauthorized
        default:
            let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
            let reason = obj?["reason"] as? String
            if status == 404, reason == nil || reason?.hasPrefix("404") == true { throw HubError.notFound }
            // `rejected` from a refused change; `refused` (with `where`: an object or a height range) from a refused
            // per-object setting (`slicer/object_settings.py`). Both are one sentence per setting, shown as they came.
            let rejected = ((obj?["rejected"] as? [[String: Any]]) ?? []).compactMap { r -> SlicerFailure.Rejected? in
                guard let reason = r["reason"] as? String else { return nil }
                return .init(key: (r["key"] as? String) ?? "", reason: reason)
            } + ((obj?["refused"] as? [[String: Any]]) ?? []).compactMap { r -> SlicerFailure.Rejected? in
                guard let reason = r["reason"] as? String else { return nil }
                return .init(key: (r["key"] as? String) ?? "", reason: reason, place: r["where"] as? String)
            }
            // `limit_issues` from the printer-limits check (hub `limits.py`): the settings that stopped the slice.
            let limitKeys = ((obj?["limit_issues"] as? [[String: Any]]) ?? []).compactMap { i -> String? in
                guard (i["severity"] as? String) == "stop", let k = i["key"] as? String, !k.isEmpty else { return nil }
                return k
            }
            throw SlicerFailure(status: status, reason: reason ?? "The hub could not do that (error \(status)).",
                                fix: (obj?["fix"] as? String) ?? "", rejected: rejected, limitKeys: limitKeys)
        }
    }

    private static func object(_ data: Data) throws -> [String: Any] {
        guard let o = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else {
            throw HubError.decoding("The slicer's answer was not what the app expected.")
        }
        return o
    }

    static func schema(from data: Data) throws -> SlicerSchema {
        let o = try object(data)
        guard let raw = o["keys"] as? [String: Any] else { throw HubError.decoding("The settings list had no settings in it.") }
        var keys: [String: SettingDef] = [:]
        for (k, v) in raw {
            if let d = v as? [String: Any], let def = SettingDef(key: k, json: d) { keys[k] = def }
        }
        let rename = (o["rename_map"] as? [String: String]) ?? [:]
        return SlicerSchema(orcaTag: (o["orca_tag"] as? String) ?? "", keys: keys, renameMap: rename)
    }

    static func presets(from data: Data) throws -> SlicerPresets {
        let o = try object(data)
        func entries(_ k: String) -> [SlicerPresetEntry] {
            ((o[k] as? [[String: Any]]) ?? []).compactMap { e in
                guard let name = e["name"] as? String else { return nil }
                let variant = (e["printer_variant"] as? String) ?? ""
                let c = SlicerPresetEntry.Compatibility(rawValue: (e["compatible"] as? String) ?? "yes") ?? .unverified
                return SlicerPresetEntry(name: name, vendor: (e["vendor"] as? String) ?? "", compatibility: c, variant: variant)
            }
        }
        let models = ((o["matched_models"] as? [[String: Any]]) ?? []).compactMap { $0["model"] as? String }
        return SlicerPresets(matchedModels: models, machine: entries("machine"), process: entries("process"),
                             filament: entries("filament"), engine: o["engine"] as? String)
    }

    static func presetValues(from data: Data) throws -> SlicerPresetValues {
        let o = try object(data)
        func name(_ k: String) -> String { ((o[k] as? [String: Any])?["name"] as? String) ?? "" }
        let filament = ((o["filament"] as? [[String: Any]])?.first?["name"] as? String) ?? ""
        var values: [String: SettingValue] = [:]
        for (k, v) in (o["values"] as? [String: Any]) ?? [:] { if let sv = SettingValue(json: v) { values[k] = sv } }
        let vendor = ((o["machine"] as? [String: Any])?["vendor"] as? String) ?? ""
        var defaults: [String: SettingValue]?
        if let d = o["defaults"] as? [String: Any] {
            defaults = [:]
            for (k, v) in d { if let sv = SettingValue(json: v) { defaults?[k] = sv } }
        }
        return SlicerPresetValues(vendor: vendor, machine: name("machine"), process: name("process"), filament: filament,
                                  values: values, source: (o["source"] as? [String: String]) ?? [:], defaults: defaults,
                                  defaultsError: o["defaults_error"] as? String,
                                  unrecognised: Set((o["unrecognised"] as? [String]) ?? []))
    }

    private static func failure(_ d: [String: Any]?) -> SliceFailureDetail? {
        guard let d else { return nil }
        return SliceFailureDetail(kind: (d["kind"] as? String) ?? "", message: (d["message"] as? String) ?? "",
                                  exitCode: (d["exit_code"] as? NSNumber)?.intValue, recognised: d["recognised"] as? String,
                                  stdout: (d["stdout"] as? String) ?? "", stderr: (d["stderr"] as? String) ?? "",
                                  log: (d["log"] as? String) ?? "")
    }

    private static func sliceResult(_ d: [String: Any]?) -> SliceResult? {
        guard let d else { return nil }
        func n(_ k: String) -> Double? { (d[k] as? NSNumber)?.doubleValue }
        var effects: [String: OverrideEffect] = [:]
        for (k, v) in (d["override_effects"] as? [String: Any]) ?? [:] {
            guard let e = v as? [String: Any] else { continue }
            effects[k] = OverrideEffect(requested: e["requested"].flatMap(SettingValue.init(json:)),
                                        resolved: e["resolved"].flatMap(SettingValue.init(json:)),
                                        applied: (e["applied"] as? Bool) ?? false)
        }
        return SliceResult(ok: (d["ok"] as? Bool) ?? false, error: failure(d["error"] as? [String: Any]),
                           gcodePath: d["gcode_path"] as? String, predictedTimeS: (d["predicted_time_s"] as? NSNumber)?.intValue,
                           filamentG: n("filament_g"), filamentMm: n("filament_mm"), filamentCost: n("filament_cost"),
                           layerCount: (d["layer_count"] as? NSNumber)?.intValue, objectHeightMm: n("object_height_mm"),
                           warnings: (d["warnings"] as? [String]) ?? [], plateCount: (d["plate_count"] as? NSNumber)?.intValue ?? 1,
                           overrideEffects: effects,
                           gramsPerFilament: (d["grams_per_filament"] as? [NSNumber])?.map(\.doubleValue))
    }

    static func job(from data: Data) throws -> SlicerJob {
        let o = try object(data)
        guard let id = o["job_id"] as? String else { throw HubError.decoding("The slicing job had no id.") }
        let progress = (o["progress"] as? [String: Any]) ?? [:]
        let req = (o["request"] as? [String: Any]) ?? [:]
        var overrides: [String: SettingValue] = [:]
        for (k, v) in (req["overrides"] as? [String: Any]) ?? [:] { if let sv = SettingValue(json: v) { overrides[k] = sv } }
        let filament: [String]
        if let list = req["filament"] as? [String] { filament = list } else if let one = req["filament"] as? String { filament = [one] } else { filament = [] }
        return SlicerJob(
            id: id, state: SlicerJob.State(rawValue: (o["state"] as? String) ?? "") ?? .unknown,
            phase: (o["phase"] as? String) ?? "candidate", stage: (progress["stage"] as? String) ?? "",
            percent: (progress["percent"] as? NSNumber)?.doubleValue, message: (progress["message"] as? String) ?? "",
            elapsed: (progress["elapsed_s"] as? NSNumber)?.doubleValue ?? 0,
            model: (req["model"] as? String) ?? "", machine: (req["machine"] as? String) ?? "",
            process: (req["process"] as? String) ?? "", filament: filament, overrides: overrides,
            hasPlan: (o["has_plan"] as? Bool) ?? false, result: sliceResult(o["result"] as? [String: Any]),
            baseline: sliceResult(o["baseline"] as? [String: Any]), planError: o["plan_error"] as? String,
            warnings: (o["warnings"] as? [String]) ?? [], calibration: calibrationRun(req["calibration"]),
            mix: OrcaMixWire.jobMix(o["mix"]))
    }

    /// The answer to `POST /v1/ask/slice`. Hand-parsed like the rest of this file.
    static func askAnswer(from data: Data) throws -> AskSliceAnswer {
        let o = try object(data)
        let ai = (o["ai"] as? [String: Any]) ?? [:]
        func diff(_ d: Any?) -> ScriptDiff? {
            guard let d = d as? [String: Any] else { return nil }
            return ScriptDiff(added: (d["added"] as? [String]) ?? [], removed: (d["removed"] as? [String]) ?? [])
        }
        func text(_ v: Any?) -> String { v.flatMap(SettingValue.init(json:))?.plainText ?? "" }
        let changes = ((o["changes"] as? [[String: Any]]) ?? []).compactMap { c -> AskedChange? in
            guard let key = c["key"] as? String, let to = (c["to"]).flatMap(SettingValue.init(json:)) else { return nil }
            return AskedChange(key: key, label: (c["label"] as? String) ?? key, from: (c["from"]).flatMap(SettingValue.init(json:)),
                               to: to, sentence: (c["sentence"] as? String) ?? "", isPreset: (c["kind"] as? String) == "preset",
                               diff: diff(c["diff"]))
        }
        let held = ((ai["needs_confirmation"] as? [[String: Any]]) ?? []).compactMap { h -> HeldChange? in
            guard let key = h["key"] as? String, let gate = h["gate"] as? [String: Any],
                  let c = h["confirm"] as? [String: Any], let ck = c["key"] as? String, c["value"] != nil else { return nil }
            let edit = (h["edit"] as? [String: Any]) ?? [:]
            return HeldChange(key: key, label: (h["label"] as? String) ?? key, sentence: (h["sentence"] as? String) ?? "",
                              why: (h["why"] as? String) ?? "", gateKind: (gate["kind"] as? String) ?? "",
                              gateReason: (gate["reason"] as? String) ?? "", diff: diff(h["diff"]),
                              value: text(edit["value"] ?? c["value"]), confirm: AskConfirm(key: ck, value: text(c["value"])))
        }
        let refused = ((ai["refused_edits"] as? [[String: Any]]) ?? []).compactMap { r -> SlicerFailure.Rejected? in
            guard let reason = r["reason"] as? String else { return nil }
            return .init(key: (r["label"] as? String) ?? (r["key"] as? String) ?? "", reason: reason)
        }
        var presets: [String: String] = [:]
        for (k, v) in (ai["presets"] as? [String: Any]) ?? [:] { if let name = v as? String { presets[k] = name } }
        var startedJob: SlicerJob?
        if let j = o["job"] as? [String: Any], let d = try? JSONSerialization.data(withJSONObject: j) { startedJob = try Self.job(from: d) }
        return AskSliceAnswer(started: (o["started"] as? Bool) ?? false, message: (o["message"] as? String) ?? "", job: startedJob,
                              changes: changes, held: held, refused: refused, presets: presets,
                              refusedWords: ai["refused"] as? String)
    }

    static func plan(from data: Data) throws -> SlicePlan {
        let top = try object(data)
        guard let p = top["plan"] as? [String: Any] else { throw HubError.decoding("The plan had no card in it.") }
        func delta(_ k: String) -> SlicePlanDelta {
            let d = ((p["deltas"] as? [String: Any])?[k] as? [String: Any]) ?? [:]
            return SlicePlanDelta(before: (d["before"] as? NSNumber)?.doubleValue, after: (d["after"] as? NSNumber)?.doubleValue,
                                  delta: (d["delta"] as? NSNumber)?.doubleValue)
        }
        let changes = ((p["changes"] as? [[String: Any]]) ?? []).compactMap { c -> SlicePlanChange? in
            guard let key = c["key"] as? String else { return nil }
            return SlicePlanChange(key: key, label: (c["label"] as? String) ?? key,
                                   old: c["old"].flatMap(SettingValue.init(json:)), new: c["new"].flatMap(SettingValue.init(json:)))
        }
        let candidate = ((p["risks"] as? [String: Any])?["candidate"] as? [String: Any])
        let flags = ((candidate?["flags"] as? [[String: Any]]) ?? []).compactMap { f -> SliceRiskFlag? in
            guard let m = f["message"] as? String else { return nil }
            return SliceRiskFlag(kind: (f["kind"] as? String) ?? "", message: m, layer: (f["layer"] as? NSNumber)?.intValue ?? 0)
        }
        let notApplied = ((p["not_applied"] as? [[String: Any]]) ?? []).compactMap { $0["reason"] as? String }
        return SlicePlan(summary: (p["summary"] as? String) ?? "", changes: changes, notApplied: notApplied,
                         time: delta("time_s"), grams: delta("grams"), layers: delta("layers"), risks: flags)
    }
}


extension SlicerJob {
    /// EVERYTHING THE HUB SAID ABOUT THIS SLICE, once each: its own notes on the job (the brim it turned off, the plate it chose,
    /// a limit worth a look, `SlicerService` `job.warnings`) and Orca's from the result. The model page's Preview read only
    /// Orca's, so "No brim: PrinterPilot turned off the preset's automatic brim" never reached it (iPhone sweep) while the slice
    /// sheet (`warningLines`) showed it.
    var allWarnings: [String] {
        var out: [String] = []
        for w in warnings + (result?.warnings ?? []) where !out.contains(w) { out.append(w) }
        return out
    }
}
