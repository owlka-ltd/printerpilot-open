import Foundation

// Everything the settings screen DECIDES, as pure functions, so it can be tested without a screen.
//
// THE APP CARRIES NO LIST OF SETTINGS (docs/SPEC-SETTINGS-PARITY.md). Every rule below reads a `SettingDef` the hub
// took from Orca: the type picks the control, `min`/`max` bound it, `sidetext` is the unit, `enum_values` are the
// choices. A setting Orca adds next release arrives with no app change. If a rule here ever names a particular
// setting, that is the bug.

// MARK: - Words for numbers and values

enum SettingText {
    /// 0.2 -> "0.2", 100.0 -> "100": no trailing ".0".
    static func number(_ d: Double) -> String {
        if d == d.rounded(), abs(d) < 1e15 { return String(Int(d)) }
        return String(format: "%g", d)
    }

    static func parse(_ s: String) -> Double? {
        let t = s.trimmingCharacters(in: .whitespaces)
        guard !t.isEmpty, let d = Double(t), d.isFinite else { return nil }
        return d
    }

    /// "mm or %" -> "mm". For a number that was typed without a percent sign.
    static func literalUnit(_ units: String?) -> String? {
        guard let u = units else { return nil }
        let first = u.components(separatedBy: " or ").first?.trimmingCharacters(in: .whitespaces)
        return (first?.isEmpty == false && first != "%") ? first : nil
    }

    /// Said in place of a printer's address or credential, which is never rendered. Named rather than blank, so
    /// it reads as a deliberate choice about a secret and not as a setting the app failed to load.
    static let withheld = "Not shown (it's a printer connection detail)"

    /// One element of a value, for a person: "0.2 mm", "15%", "On", "Gyroid", "Klipper".
    ///
    /// EVERY value the settings screen draws comes through here, which is why the credential check lives here
    /// and not at the five call sites: one of those five was missed when the print-host block was first locked
    /// down, and a check repeated five times is a check that will be four next time.
    static func display(_ def: SettingDef, element e: String) -> String {
        if def.hidesValue { return withheld }
        let t = e.trimmingCharacters(in: .whitespacesAndNewlines)
        if def.nullable, t == "nil" { return "Printer's own" }
        switch def.kind {
        case .bool: return t == "1" || t.lowercased() == "true" ? "On" : "Off"
        case .choice: return def.choiceLabel(for: t)
        case .percent: return t.isEmpty ? "—" : (t.hasSuffix("%") ? t : t + "%")
        case .floatOrPercent:
            if t.isEmpty { return "—" }
            if t.hasSuffix("%") { return t }
            return [t, literalUnit(def.units)].compactMap { $0 }.joined(separator: " ")
        case .int, .float:
            if t.isEmpty { return "—" }
            return [t, def.units].compactMap { $0 }.joined(separator: " ")
        case .text, .point:
            if t.isEmpty { return "—" }
            // A start-G-code is paragraphs of text: the row shows its first line, the detail screen the whole.
            return t.split(separator: "\n", omittingEmptySubsequences: true).first.map(String.init) ?? t
        }
    }

    static func display(_ def: SettingDef, value: SettingValue) -> String {
        if def.hidesValue { return withheld }       // not once per element: one sentence, whatever the shape
        return value.elements.map { display(def, element: $0) }.joined(separator: " · ")
    }
}

// MARK: - Validation: ranges come from the schema

enum SettingValidator {
    /// nil = acceptable. Otherwise a sentence for the person, naming the limit and its unit.
    static func problem(_ def: SettingDef, element raw: String) -> String? {
        let t = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if def.nullable, t == "nil" { return nil }          // "use the printer's own": how Orca stores a nullable setting
        switch def.kind {
        case .bool:
            return ["0", "1"].contains(t) ? nil : "Choose on or off."
        case .choice:
            return def.enumValues.contains(t) ? nil : "Choose one of the options Orca offers."
        case .int:
            guard let d = SettingText.parse(t), d == d.rounded() else { return "Enter a whole number." }
            return range(def, d, unit: def.units, upper: def.max)
        case .float:
            guard let d = SettingText.parse(t) else { return "Enter a number." }
            return range(def, d, unit: def.units, upper: def.max)
        case .percent:
            let n = t.hasSuffix("%") ? String(t.dropLast()) : t
            guard let d = SettingText.parse(n) else { return "Enter a percentage, such as 15%." }
            return range(def, d, unit: "%", upper: def.max)
        case .floatOrPercent:
            if t.hasSuffix("%") {
                guard let d = SettingText.parse(String(t.dropLast())) else { return "Enter a number, or a percentage such as 150%." }
                return range(def, d, unit: "%", upper: def.max)
            }
            guard let d = SettingText.parse(t) else { return "Enter a number, or a percentage such as 150%." }
            // A millimetre value has its own limit when Orca states one; otherwise the setting's one limit applies.
            let literalUpper: Double? = def.maxLiteral ?? def.max
            return range(def, d, unit: SettingText.literalUnit(def.units), upper: literalUpper)
        case .point:
            // `coPointsGroups` holds one group of points PER EXTRUDER in a single element, and this app has never
            // seen a non-empty one (`extruder_printable_area` is `[]` on a real Snapmaker U1). Checking it against
            // the one-point pattern rejected EVERY value, so the only point-groups setting Orca has could be
            // edited but never saved. It is kept verbatim and passed to Orca, which validates it properly and says
            // so in its own words if it refuses -- rather than inventing a parse for a shape never observed.
            if def.type == "coPointsGroups" { return nil }
            return pointProblem(def, element: t)
        case .text:
            return nil
        }
    }

    static func problem(_ def: SettingDef, value: SettingValue) -> String? {
        for e in value.elements { if let p = problem(def, element: e) { return p } }
        return nil
    }

    private static func range(_ def: SettingDef, _ d: Double, unit: String?, upper: Double?) -> String? {
        let u = unit.map { $0 == "%" ? "%" : " \($0)" } ?? ""
        if let lo = def.min, d < lo { return "\(def.title) must be at least \(SettingText.number(lo))\(u)." }
        if let hi = upper, d > hi { return "\(def.title) can be at most \(SettingText.number(hi))\(u)." }
        return nil
    }

    /// "Between 0 and 100 %", "At least 0.05 mm", or nil when Orca states no limit. Shown under the field so the
    /// limit is visible before it is hit.
    static func rangeNote(_ def: SettingDef) -> String? {
        guard [.int, .float, .percent, .floatOrPercent].contains(def.kind) else { return nil }
        let unit: String = def.kind == .percent ? "%" : (def.kind == .floatOrPercent ? (SettingText.literalUnit(def.units) ?? "") : (def.units ?? ""))
        let u = unit.isEmpty ? "" : (unit == "%" ? "%" : " \(unit)")
        let hi = def.kind == .floatOrPercent ? (def.maxLiteral ?? def.max) : def.max
        switch (def.min, hi) {
        case let (lo?, hi?): return "Between \(SettingText.number(lo)) and \(SettingText.number(hi))\(u)"
        case let (lo?, nil): return "At least \(SettingText.number(lo))\(u)"
        case let (nil, hi?): return "At most \(SettingText.number(hi))\(u)"
        default: return nil
        }
    }

    /// What to store for text the person typed: trimmed, and a percent setting always carries its "%" the way Orca's
    /// own files write it ("15%").
    static func normalised(_ def: SettingDef, element raw: String) -> String {
        let t = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if def.kind == .percent, !t.isEmpty, !t.hasSuffix("%") { return t + "%" }
        return t
    }
}

// MARK: - A setting with no value to start from

/// WHAT TO SAY when a setting can be changed but has no current value: no preset mentions it and OrcaSlicer
/// reports none either. The sentence has to match the control, because a switch and a picker cannot be empty.
///
/// "So it starts empty" was said for all of them until review pointed out it is false for those two: a switch
/// shows OFF and a picker shows its first choice, and the customer would read that as the value Orca is
/// using. It is not -- it is a starting position for them to set.
enum SettingNoValue {
    static func note(_ def: SettingDef) -> String {
        let lead = "Your presets don't mention this one and OrcaSlicer reports no value for it, "
        switch def.kind {
        case .bool:
            // The important half is the second sentence: shown off, and leaving it off sends nothing at all.
            return lead + "so nothing is being set. It is shown off as a starting point, not because OrcaSlicer "
                        + "has it off — turn it on to set it, and leaving it alone sends nothing."
        case .choice:
            return lead + "so nothing is being set. The first choice is shown as a starting point, not because "
                        + "OrcaSlicer is using it — pick one to set it."
        case .point:
            return lead + "so it starts at zero. What you enter is what gets used."
        default:
            return lead + "so it starts empty. What you enter is what gets used."
        }
    }
}

// MARK: - Why a setting cannot be changed

/// ONE PLAIN SENTENCE PER REASON, and never a greyed-out row with nothing said.
///
/// So every unchangeable setting says what it IS and why changing it is not a thing that exists -- not that the app failed
/// to understand it. The sentence is chosen by the `unsettable_class` the hub derived from the function in OrcaSlicer's own
/// source that declared the setting, so these are claims about Orca, not guesses.
enum SettingWhy {
    static func cannotChange(kind: String, title: String) -> String {
        switch kind {
        case "result":
            return "This is something OrcaSlicer works out, not something you set. It measures it while slicing "
                 + "and writes it into the G-code, so there is no value here to change."
        case "commandline":
            return "This is an instruction to OrcaSlicer rather than a print setting — the kind of thing you would "
                 + "type after the program's name. PrinterPilot sets these itself when it slices for you."
        case "transform":
            return "This moves, rotates or scales one object on the plate. You change it by moving the object "
                 + "itself, not from the settings list, and it is not saved with your print settings."
        case "state":
            return "This is OrcaSlicer's own running notes while it slices — which extruder it is on, where the "
                 + "nozzle is. It changes constantly during a print and means nothing to set in advance."
        case "placeholder":
            return "This is a placeholder you can use INSIDE your custom G-code, where it is replaced by the real "
                 + "value as the print runs. Edit your start or end G-code to use it; there is nothing to set here."
        case "resin":
            return "This belongs to a resin printer, which cures liquid with light. Your printer melts plastic "
                 + "filament, so OrcaSlicer never reads this one for it."
        case "bookkeeping":
            return "This is how OrcaSlicer keeps track of your presets — which one this is, what it was based on, "
                 + "which printers it suits. OrcaSlicer refuses to let it be changed from outside its own window, "
                 + "so changing it here would do nothing at all."
        case "connection":
            // Its own sentence because "preset bookkeeping" is simply untrue of an API key, and because this
            // is the one class whose VALUE is never shown either (`SettingDef.hidesValue`).
            return "This is how a slicer reaches a printer over the network — its address and sign-in. "
                 + "PrinterPilot uses the connection you set up when you added the printer, and keeps the "
                 + "sign-in in your Mac's Keychain, so it is not shown here and not changed here."
        default:
            return "OrcaSlicer does not treat this as a print setting, so a slice has no way to change it."
        }
    }

    /// A real print setting that Orca files under no preset. Named, so it does not read as a shrug. Deliberately
    /// carries no COUNT: how many are in this state is a measurement that moves, and a number written into a
    /// sentence is a number that goes stale silently.
    static let noPresetHoldsIt =
        "This is a real print setting, but OrcaSlicer does not keep it in any of the three files your presets are "
      + "made of, and it ignores it or recalculates it when PrinterPilot tries. Changing it would look like it "
      + "worked and would not, so it is shown as it is instead."
}

// MARK: - Points

// EDITING A POINT SETTING, as pure functions so the screen can be tested without a screen.
//
// Eleven of Orca's settings are points: the bed outline (`printable_area`), the bed-mesh corners, the
// per-extruder nozzle offsets, the exclude areas. They were reachable before only as a raw text box holding
// "270.5x271", which is not a control a person should have to type into, and a point setting whose value was an
// EMPTY LIST (`head_wrap_detect_zone`, `wrapping_exclude_area`) had no editor at all: the screen drew one field
// per existing value, and there were none, so there was no way to add the first one.
//
// WHAT ORCA ACTUALLY WRITES, measured from `--export-settings` on a real Snapmaker U1:
//
//   coPoint   bed_mesh_min      "3,3"                                       -- one pair, COMMA separated
//   coPoints  printable_area    ["0.5x1", "270.5x1", "270.5x271", "0.5x271"] -- a list of pairs, X separated
//
// The two types do not agree on the separator, so the separator is READ from the value and written back
// unchanged rather than normalised to a favourite. Normalising it would hand Orca a shape it did not use for
// that setting, and the whole point of this screen is that what gets sliced is what Orca accepts.

/// One point, and the separator Orca used for it.
struct SettingPoint: Equatable {
    var x: String
    var y: String
    /// "x" or ",", whichever the value arrived with. Never chosen by us when there is a value to copy.
    var separator: String

    init(x: String, y: String, separator: String = "x") {
        self.x = x
        self.y = y
        self.separator = separator
    }

    /// Reads "270.5x271" or "3,3". Returns nil for anything that is not two numbers, so a value we cannot
    /// understand is never silently reshaped into one we can.
    init?(_ raw: String) {
        let t = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return nil }
        for sep in ["x", ","] where t.contains(sep) {
            let parts = t.components(separatedBy: sep)
            guard parts.count == 2 else { continue }
            let a = parts[0].trimmingCharacters(in: .whitespaces)
            let b = parts[1].trimmingCharacters(in: .whitespaces)
            guard SettingText.parse(a) != nil, SettingText.parse(b) != nil else { continue }
            self.init(x: a, y: b, separator: sep)
            return
        }
        return nil
    }

    var text: String { "\(x)\(separator)\(y)" }

    /// For a person: "270.5, 271". The separator Orca stores is a wire detail, not something to read.
    var display: String { "\(x), \(y)" }
}

enum SettingPointList {
    /// The separator a setting's values use, taken from whichever of them can be read. Falls back to the one
    /// upstream's type implies: a `coPoint` is comma separated and a `coPoints` is x separated, measured.
    static func separator(_ def: SettingDef, elements: [String]) -> String {
        for e in elements {
            if let p = SettingPoint(e) { return p.separator }
        }
        return def.type == "coPoint" || def.type == "coPoint3" ? "," : "x"
    }

    /// Every element read as a point. An element we cannot read becomes nil and is left exactly as it was: the
    /// rule for anything only partly understood is preserve verbatim, never reshape.
    static func parse(_ elements: [String]) -> [SettingPoint?] {
        elements.map { SettingPoint($0) }
    }

    /// A point to add to a list, at the separator the list already uses. Zeroes rather than a guess at the bed
    /// size: the customer is about to type the real numbers, and 0,0 is in range for every point setting Orca
    /// declares a minimum for.
    static func blank(_ def: SettingDef, elements: [String]) -> SettingPoint {
        SettingPoint(x: "0", y: "0", separator: separator(def, elements: elements))
    }

    /// X AND Y AS TYPED, which is what the screen must hold while a point is half-written.
    ///
    /// Found by review. The editor used to keep only the joined value and re-read it on every keystroke.
    /// Backspace the X of "12x271" and the draft became "x271", which `SettingPoint.init?` cannot read, so
    /// the field fell back to a blank 0/0 -- and the next digit typed landed on that blank, so the Y the
    /// customer had already entered silently became 0. On `printable_area` that quietly moves a corner of the
    /// bed outline, which is the worst setting on the list for this to happen to.
    ///
    /// So the axes are held separately and only JOINED when both sides of every point parse. A half-typed
    /// point is a reason to withhold the change, never a reason to rewrite the other coordinate.
    static func axes(of elements: [String], def: SettingDef) -> [[String]] {
        elements.map { e in
            if let p = SettingPoint(e) { return [p.x, p.y] }
            return ["", ""]
        }
    }

    /// -> (what to store, nil) when every point is complete, or (nil, what to tell the customer) when one is
    /// not. Never returns a value built from a coordinate the customer did not type.
    /// `separator` is the one the value arrived with, which the caller knows and `axes` has thrown away. Left
    /// out, it falls back to the one upstream's type implies -- a `coPoint` is comma separated and a `coPoints`
    /// is x separated, both measured. Deriving it from `axes` would be a bug: re-joining them to look for a
    /// separator would always find the one used to re-join, so every `coPoint` would be rewritten as "3x3".
    static func join(_ def: SettingDef, axes: [[String]],
                     separator sep: String? = nil) -> (elements: [String]?, problem: String?) {
        let joiner = sep ?? separator(def, elements: [])
        var out: [String] = []
        for (i, pair) in axes.enumerated() {
            let x = pair.first?.trimmingCharacters(in: .whitespaces) ?? ""
            let y = pair.count > 1 ? pair[1].trimmingCharacters(in: .whitespaces) : ""
            let which = axes.count > 1 ? " of point \(i + 1)" : ""
            if x.isEmpty || y.isEmpty {
                return (nil, "Fill in both X and Y\(which).")
            }
            let text = "\(x)\(joiner)\(y)"
            if let problem = SettingValidator.pointProblem(def, element: text) {
                return (nil, axes.count > 1 ? "Point \(i + 1): \(problem)" : problem)
            }
            out.append(text)
        }
        return (out, nil)
    }
}

extension SettingValidator {
    /// nil = acceptable. Both numbers are checked against the setting's OWN min and max from the schema, the
    /// same bounds a float setting gets, so a bed outline cannot be set outside what Orca will take.
    static func pointProblem(_ def: SettingDef, element raw: String) -> String? {
        let t = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if t.isEmpty { return nil }
        if def.nullable, t == "nil" { return nil }
        guard let p = SettingPoint(t) else {
            return "Enter a point as two numbers, like 120\(SettingPointList.separator(def, elements: [t]))0."
        }
        for (axis, value) in [("X", p.x), ("Y", p.y)] {
            guard let d = SettingText.parse(value) else { return "\(axis) must be a number." }
            if let lo = def.min, d < lo { return "\(axis) must be at least \(SettingText.number(lo))." }
            if let hi = def.max, d > hi { return "\(axis) can be at most \(SettingText.number(hi))." }
        }
        return nil
    }
}

// MARK: - Comparing values

enum SettingCompare {
    /// "0.2" equals "0.20"; "15%" equals "15". Anything else compares as text. The same rule the hub's runner uses to
    /// decide whether an override took effect, so "changed" here and "applied" there cannot disagree.
    static func same(_ a: SettingValue, _ b: SettingValue) -> Bool {
        let x = a.elements, y = b.elements
        guard x.count == y.count else { return false }
        return zip(x, y).allSatisfy { sameElement($0, $1) }
    }

    static func sameElement(_ a: String, _ b: String) -> Bool {
        func num(_ s: String) -> Double? {
            var t = s.trimmingCharacters(in: .whitespaces)
            if t.hasSuffix("%") { t.removeLast() }
            return Double(t)
        }
        if let x = num(a), let y = num(b) { return x == y }
        return a == b
    }
}

// MARK: - The customer's changes

/// The settings the customer changed for this slice. It only ever holds a setting whose value DIFFERS from the preset:
/// setting one back to what the preset says removes it, so "N changed" never counts a change that is not one.
struct SlicerOverrides: Equatable {
    private(set) var values: [String: SettingValue] = [:]

    var count: Int { values.count }
    var isEmpty: Bool { values.isEmpty }
    func value(for key: String) -> SettingValue? { values[key] }
    func contains(_ key: String) -> Bool { values[key] != nil }

    mutating func set(_ key: String, to value: SettingValue, preset: SettingValue?) {
        if let preset, SettingCompare.same(value, preset) { values[key] = nil } else { values[key] = value }
    }
    mutating func reset(_ key: String) { values[key] = nil }
    mutating func resetAll() { values = [:] }

    /// Drop changes to settings the newly chosen presets do not hold (a slice would be refused for them) and changes
    /// that now equal the new preset. Returns the keys dropped as unusable, so the screen can say so.
    mutating func reconcile(with preset: SlicerPresetValues) -> [String] {
        var dropped: [String] = []
        for (k, v) in values {
            guard let base = preset.base(k) else { dropped.append(k); values[k] = nil; continue }
            if SettingCompare.same(v, base) { values[k] = nil }
        }
        return dropped.sorted()
    }
}

// MARK: - Finding 883 settings

enum SettingsLevelFilter: String, CaseIterable, Identifiable {
    case all, simple, advanced, expert
    var id: String { rawValue }
    var title: String {
        switch self { case .all: return "All"; case .simple: return "Simple"; case .advanced: return "Advanced"; case .expert: return "Expert" }
    }
    func allows(_ level: SettingLevel) -> Bool {
        switch self {
        case .all: return true
        case .simple: return level == .simple
        case .advanced: return level <= .advanced
        case .expert: return level <= .expert
        }
    }
}

struct SettingsQuery: Equatable {
    var text = ""
    var level: SettingsLevelFilter = .all
    var changedOnly = false
    /// Only what a slice can actually change with the chosen presets.
    var editableOnly = false

    var isFiltering: Bool {
        !text.trimmingCharacters(in: .whitespaces).isEmpty || level != .all || changedOnly || editableOnly
    }
}

struct SettingsSection: Identifiable, Equatable {
    var title: String
    var rows: [SettingDef]
    var id: String { title }
}

/// What a person can do with one setting right now, and if they cannot, why. A control that cannot work is never
/// shown as one.
enum SettingAvailability: Equatable {
    case editable
    /// Shown, searchable, not editable, with the reasons in words: Orca marks it read-only, or this Orca does not
    /// define it at all (a printer maker's own addition, which Orca ignores).
    case viewOnly(reasons: [String])
    /// An older hub that cannot say what Orca uses for a setting the presets do not mention. Such a setting could not
    /// be changed before the hub learned to write it into the right preset file.
    case notInPreset
    /// NOT A PRINT SETTING AT ALL, and `kind` says which of the several sorts it is, because they are not alike and
    /// one apology for all of them was wrong for nearly every one.
    ///
    /// Orca keeps 858 configuration keys in one file and only 637 of them are settings a slice can carry. The rest
    /// are command-line options, numbers Orca WORKS OUT and writes into the G-code, live state while it slices,
    /// placeholders for custom G-code, resin-printer options, and preset bookkeeping that upstream itself refuses on
    /// the command line. Previously, every one of them was shown under "the hub couldn't fully read how Orca defines
    /// this setting", which was untrue: the hub read them perfectly, and they are simply not settings.
    case notASliceSetting(kind: String)
    /// A real print setting that OrcaSlicer files under none of its three preset files, so there is nowhere for the
    /// hub to write a change to it. The sentence shown is `SettingWhy.noPresetHoldsIt`; how many settings are
    /// in this state is a measurement that moves with the Orca installed, so it is not recorded here.
    case noPresetHoldsIt
    /// The hub tried to ask Orca what it uses for the settings the presets are silent about and could not. Its words.
    case defaultsUnavailable(String)
    /// This hub cannot say what the presets hold (it predates `/v1/slicer/preset`), so nothing is claimed.
    case hubCannotSay
}

struct SettingsCatalog {
    let defs: [SettingDef]
    let preset: SlicerPresetValues?
    /// False when the hub has no `/v1/slicer/preset`: values are unknown, and nothing is editable.
    let hubReportsValues: Bool
    /// Lower-cased text to search, built once: the catalog is searched on every keystroke.
    private let haystack: [String: (title: String, key: String, rest: String)]

    /// How many settings the presets hold that the hub's settings list has no definition for (measured on a real
    /// Snapmaker U1 preset: 30, such as the per-filament retraction overrides). Shown view-only, never dropped.
    let undeclaredCount: Int

    init(schema: SlicerSchema, preset: SlicerPresetValues?, hubReportsValues: Bool = true) {
        var known = schema.keys
        // A setting a preset holds but the schema does not define is still the customer's setting. It is listed, with its
        // value and its key, and not editable: with no definition there is no type, unit or range to enforce, and
        // "preserved verbatim but read-only" is the rule for anything only partly understood (SPEC-SETTINGS-PARITY).
        var extra = 0
        for key in preset?.values.keys.sorted() ?? [] where known[key] == nil {
            known[key] = SettingDef(key: key, type: "coString", editable: false,
                                    reasons: ["Orca's definition of this setting is not in the hub's settings list"])
            extra += 1
        }
        self.undeclaredCount = extra
        let sorted = known.values.map { ($0, $0.title.lowercased()) }.sorted { ($0.1, $0.0.key) < ($1.1, $1.0.key) }
        self.defs = sorted.map(\.0)
        var hay: [String: (title: String, key: String, rest: String)] = [:]
        hay.reserveCapacity(sorted.count)
        for (d, title) in sorted {
            // `enumValues` is searched as well as `enumLabels` because the labels are Orca's own WORDING and the
            // schema that ships inside the hub carries none of it (Orca is AGPL-3.0, so the hub ships facts only).
            // The values are identifiers and they do ship, so searching "gyroid" finds the infill pattern.
            hay[d.key] = (title, d.key.lowercased().replacingOccurrences(of: "_", with: " "),
                          ([d.tooltip, d.category, d.units].compactMap { $0 } + d.enumLabels + d.enumValues)
                              .joined(separator: " ").lowercased())
        }
        self.haystack = hay
        self.preset = preset
        self.hubReportsValues = hubReportsValues && preset != nil
    }

    var total: Int { defs.count }

    /// Said under the settings list when your presets hold settings the hub's own list has no definition for. They are NOT
    /// dropped (they are listed, with their values, view-only), and the count is what tells a customer that some of what
    /// they see is only partly understood. nil when there are none: nothing is claimed.
    var undeclaredSentence: String? {
        guard undeclaredCount > 0 else { return nil }
        return undeclaredCount == 1
            ? "1 setting in your presets isn't in the hub's settings list, so it is shown view-only."
            : "\(undeclaredCount) settings in your presets aren't in the hub's settings list, so they are shown view-only."
    }

    /// What the setting is before the customer touches it: the preset's value, else what Orca itself uses.
    func baseValue(_ def: SettingDef) -> SettingValue? { preset?.base(def.key) }

    struct AvailabilityCounts: Equatable {
        var editable = 0, viewOnly = 0, notASliceSetting = 0, other = 0
    }

    /// A STARTING VALUE FOR A SETTING NO PRESET MENTIONS. 22 settings can be changed but have no value to show,
    /// because Orca neither keeps them in a preset nor reports one: `brim_ears`, `filament_colour`, both
    /// wipe-tower positions. The screen draws one field per value it has, so with no value it drew NOTHING and
    /// a setting that was offered as editable could not be typed into. One empty field of the right shape is
    /// what it needs; it is not a default, and nothing is sent until the customer types.
    func startingDraft(_ def: SettingDef) -> [String] {
        switch def.kind {
        case .bool: return ["0"]
        case .choice: return [def.enumValues.first ?? ""]
        // A point-groups value is one group per extruder and this app has never seen a non-empty one, so it
        // starts as an empty text field rather than a single point, whose shape would be wrong.
        case .point where def.type != "coPointsGroups": return [SettingPointList.blank(def, elements: []).text]
        default: return [""]
        }
    }

    /// How the listed settings divide: can be changed / shown view-only / not a slice setting at all / unknown.
    func availabilityCounts() -> AvailabilityCounts {
        var c = AvailabilityCounts()
        for d in defs {
            switch availability(d) {
            case .editable: c.editable += 1
            case .viewOnly: c.viewOnly += 1
            case .notASliceSetting: c.notASliceSetting += 1
            case .noPresetHoldsIt, .notInPreset, .defaultsUnavailable, .hubCannotSay: c.other += 1
            }
        }
        return c
    }

    /// WHAT CAN BE DONE WITH ONE SETTING, and it must agree with what the hub's runner will accept -- a screen that
    /// offers an edit the runner then refuses is worse than one that never offered it.
    ///
    /// The runner writes an override into the preset file that holds the setting; if no preset file holds it, it uses
    /// the setting's `scope` to decide which file to write it into, and with no scope it refuses the whole slice. So
    /// SCOPE, not "does Orca mention it", is the test for a setting the presets are silent about. Asking the old
    /// question cost both ways, measured on a real Snapmaker U1 against OrcaSlicer 2.4.2:
    ///
    ///  * 21 settings were offered that the runner would refuse the slice for -- Orca reports a value for them but
    ///    files them under no preset, so there was nowhere to write the change.
    ///  * 15 more were offered that Orca silently ignores, because upstream marks them `nocli`.
    ///  * and settings Orca does NOT report a value for were all refused, including 22 that a real Orca accepts
    ///    perfectly well once written into the right file (`brim_ears`, `filament_colour`, both wipe-tower
    ///    positions). Those now have a scope, measured against the real binary.
    func availability(_ def: SettingDef) -> SettingAvailability {
        if let p = preset, p.unrecognised.contains(def.key) {
            return .viewOnly(reasons: ["This version of OrcaSlicer does not define this setting (it comes from the printer maker's own profile), so Orca ignores it and changing it would do nothing."])
        }
        if !def.editable { return .viewOnly(reasons: def.reasons) }
        // Upstream's own answer to "is this a print setting", before anything about this printer is consulted: it is
        // a property of the setting, so a resin option is not a print setting on any machine.
        if !def.settable { return .notASliceSetting(kind: def.unsettableClass ?? "") }
        guard hubReportsValues, let p = preset else { return .hubCannotSay }
        if p.values[def.key] != nil { return .editable }        // a preset holds it: written in place
        if def.scope != nil { return .editable }                // no preset holds it, but we know which one to use
        if p.defaults != nil { return .noPresetHoldsIt }
        if let why = p.defaultsError { return .defaultsUnavailable(why) }
        return .notInPreset
    }

    /// The value in force: the customer's change if there is one, else the preset's.
    func current(_ def: SettingDef, _ overrides: SlicerOverrides) -> SettingValue? {
        overrides.value(for: def.key) ?? baseValue(def)
    }

    func isChanged(_ def: SettingDef, _ overrides: SlicerOverrides) -> Bool { overrides.contains(def.key) }

    /// Orca's own category when it has one. Otherwise the kind of preset that holds the setting. Otherwise "Other".
    /// Derived, never a hand-kept list.
    func sectionTitle(_ def: SettingDef) -> String {
        if let c = def.category, !c.isEmpty { return c }
        // The loaded preset is asked first because it is this printer's actual arrangement; the schema's own `scope`
        // is the fallback because it is there from the start. Before this, a setting with no Orca category had no
        // section until a slice had been run, so the first thing a customer saw was one "Other settings" heap of 546.
        switch preset?.source[def.key] ?? def.scope {
        case "process": return "More print settings"
        case "filament": return "Filament settings"
        case "machine": return "Printer settings"
        default: return "Other settings"
        }
    }

    /// Every setting matching the query, in the order they should be listed. An empty query matches everything, so
    /// the unfiltered list IS the schema: nothing the schema declares can be missing from it.
    func matching(_ q: SettingsQuery, _ overrides: SlicerOverrides) -> [SettingDef] {
        // "sparse_infill_density", pasted from a forum post, searches as three words: the key is matched with its
        // underscores read as spaces, so the query is too.
        let tokens = q.text.lowercased().replacingOccurrences(of: "_", with: " ")
            .split(whereSeparator: { $0.isWhitespace }).map(String.init)
        var scored: [(SettingDef, Int)] = []
        scored.reserveCapacity(defs.count)
        for d in defs {
            if !q.level.allows(d.level) { continue }
            if q.changedOnly && !isChanged(d, overrides) { continue }
            if q.editableOnly && availability(d) != .editable { continue }
            if tokens.isEmpty { scored.append((d, 0)); continue }
            guard let s = score(d, tokens) else { continue }
            scored.append((d, s))
        }
        if tokens.isEmpty { return scored.map(\.0) }
        return scored.sorted { $0.1 != $1.1 ? $0.1 < $1.1 : $0.0.title.lowercased() < $1.0.title.lowercased() }.map(\.0)
    }

    /// Lower is better. Every token must match somewhere: the name a person reads, then the key, then the description
    /// and the choices. nil = no match.
    private func score(_ d: SettingDef, _ tokens: [String]) -> Int? {
        guard let h = haystack[d.key] else { return nil }
        let (title, key, rest) = (h.title, h.key, h.rest)
        var total = 0
        for t in tokens {
            if title.hasPrefix(t) { total += 0 }
            else if title.contains(t) { total += 1 }
            else if key.contains(t) { total += 2 }
            else if rest.contains(t) { total += 4 }
            else { return nil }
        }
        return total
    }

    /// The sections in ORCA'S PAGE ORDER: the Print pages, then Filament, then Printer, as its settings dialog has them,
    /// each kind in the order its first setting comes in Orca's own layout (`ui_order`), then any section Orca has no order
    /// for by name, and the "Other" catch-all last. Unfiltered, the rows of a section follow Orca's order too; a search
    /// keeps its best-match order.
    func sections(_ q: SettingsQuery, _ overrides: SlicerOverrides) -> [SettingsSection] {
        var byTitle: [String: [SettingDef]] = [:]
        for d in matching(q, overrides) { byTitle[sectionTitle(d), default: []].append(d) }
        let ordered = q.text.trimmingCharacters(in: .whitespaces).isEmpty
        let built = byTitle.map { SettingsSection(title: $0.key, rows: ordered ? Self.inOrcaOrder($0.value) : $0.value) }
        return built.sorted { Self.sectionRank($0) < Self.sectionRank($1) }
    }

    /// (catch-all last, Print / Filament / Printer, Orca's first position, name).
    static func sectionRank(_ s: SettingsSection) -> (Int, Int, Int, String) {
        (s.title.hasPrefix("Other") ? 1 : 0, kindRank(s), s.rows.compactMap(\.uiOrder).min() ?? Int.max, s.title)
    }

    /// Print pages first, then Filament, then Printer, as Orca's dialog tabs are. From the section's own name ("Print: ...",
    /// the fallback "Filament settings"), else from which preset most of its settings live in.
    static func kindRank(_ s: SettingsSection) -> Int {
        let t = s.title.lowercased()
        if t.hasPrefix("print:") || t == "more print settings" { return 0 }
        if t.hasPrefix("filament") { return 1 }
        if t.hasPrefix("printer") { return 2 }
        let scopes = s.rows.compactMap(\.scope)
        let top = Dictionary(grouping: scopes, by: { $0 }).max { $0.value.count < $1.value.count }?.key
        switch top { case "process": return 0; case "filament": return 1; case "machine": return 2; default: return 3 }
    }

    /// Orca's order where it has one, then the rest by name.
    static func inOrcaOrder(_ rows: [SettingDef]) -> [SettingDef] {
        rows.sorted { a, b in
            switch (a.uiOrder, b.uiOrder) {
            case let (x?, y?): return x != y ? x < y : a.key < b.key
            case (_?, nil): return true
            case (nil, _?): return false
            default: return (a.title.lowercased(), a.key) < (b.title.lowercased(), b.key)
            }
        }
    }

    /// ORCA'S GROUPS as sub-headers of a section ("Walls", "Top and bottom shells", "Infill"), in the order Orca's page shows
    /// them, each group's settings in Orca's order. Settings in the section that Orca shows in no group come last under
    /// "More". A section where no setting carries a group (an older hub) keeps the key-word grouping it always had.
    static func orcaGroups(of rows: [SettingDef]) -> [SettingsSection] {
        guard rows.contains(where: { $0.groupTitle != nil }) else { return groups(of: rows) }
        var byGroup: [String: [SettingDef]] = [:]
        var loose: [SettingDef] = []
        for r in rows {
            if let g = r.groupTitle, !g.isEmpty { byGroup[g, default: []].append(r) } else { loose.append(r) }
        }
        var out = byGroup.map { SettingsSection(title: $0.key, rows: inOrcaOrder($0.value)) }
            .sorted { ($0.rows.compactMap(\.uiOrder).min() ?? Int.max, $0.title) < ($1.rows.compactMap(\.uiOrder).min() ?? Int.max, $1.title) }
        if !loose.isEmpty { out.append(SettingsSection(title: "More", rows: inOrcaOrder(loose))) }
        return out
    }

    /// Long sections are split by the first word of the key ("filament", "support", "wipe"), so 200 filament settings
    /// are a handful of groups rather than one scroll. A group of fewer than three joins "Miscellaneous". Mechanical:
    /// it reads the key, it does not know any setting by name.
    static func groups(of rows: [SettingDef], threshold: Int = 40) -> [SettingsSection] {
        guard rows.count > threshold else { return [SettingsSection(title: "", rows: rows)] }
        var byWord: [String: [SettingDef]] = [:]
        for r in rows { byWord[String(r.key.split(separator: "_").first ?? Substring(r.key)), default: []].append(r) }
        var out: [SettingsSection] = []
        var misc: [SettingDef] = []
        for (w, list) in byWord {
            if list.count >= 3 { out.append(SettingsSection(title: SettingDef.humanise(w), rows: list)) } else { misc += list }
        }
        out.sort { $0.title < $1.title }
        if !misc.isEmpty { out.append(SettingsSection(title: "Miscellaneous", rows: misc.sorted { $0.title.lowercased() < $1.title.lowercased() })) }
        return out
    }
}
