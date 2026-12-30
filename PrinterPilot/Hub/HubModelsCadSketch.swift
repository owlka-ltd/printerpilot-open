import Foundation

/// What the hub publishes about a SKETCH field (`GET /v1/cad/vocabulary`, a field of kind `sketch`): what can be drawn, every
/// rule with the operands it takes and whether it carries a measurement, and the limits. THE EDITOR IS BUILT FROM THIS: the
/// tools, the rules palette, the range a typed measurement may take. Nothing about a rule is typed into the app except how to
/// draw its glyph.
///
/// Parsed by hand from `JSONSerialization` output, never through `HubCoding`: `operand_kinds` is an object keyed by kind
/// (`line|curve`), and `.convertFromSnakeCase` would rewrite keys the editor matches on.
struct CadSketchSpec: Equatable {
    struct EntitySpec: Equatable, Identifiable {
        /// `line`, `arc`, `circle`.
        let type: String
        /// The hub's words: "a straight line between two points".
        let what: String
        /// The point fields it names, in order: `["a", "b"]`, `["centre", "a", "b"]`.
        let points: [String]
        var id: String { type }
    }

    struct RuleSpec: Equatable, Identifiable {
        let type: String
        /// The hub's words: "keeps two lines parallel".
        let what: String
        /// Each way the rule can be given: operand field (`a`, `b`, `on`) -> kind (`point`, `line`, `curve`, `line|curve`).
        let takes: [[String: String]]
        /// It carries a measurement (`value`), shown as a dimension on the drawing.
        let hasValue: Bool
        let min: Double?
        let max: Double?
        /// `mm` or `degrees`.
        let unit: String
        var id: String { type }
    }

    /// `flat` (seen from above), `side` (seen from the front) or `across` (looking along a sweep's path).
    let drawnOn: String
    /// What the drawing must be (hub, #377): `outlines` (closed outlines, holes allowed), `outline` (exactly one closed
    /// outline) or `path` (one OPEN chain of lines and arcs). A hub from before it says nothing: `outlines`.
    let draws: String
    /// The hub's own sentence for that shape ("one open line of lines and arcs joined end to end ...").
    let shapeWords: String
    /// The hub's axes sentence for this field.
    let axes: String
    let entities: [EntitySpec]
    let rules: [RuleSpec]
    /// `point` -> "a point", `curve` -> "an arc or a circle", ...
    let operandKinds: [String: String]
    let maxPoints: Int
    let maxEntities: Int
    let maxRules: Int
    /// How far from the sketch's middle anything may be, in millimetres.
    let extent: Double

    /// A HALF CROSS-SECTION spun round the middle line (a revolve): nothing may cross across = 0. A sweep's path is also drawn
    /// from the side but is a path, not a half section, and may go either way (the hub's own test, `cad/schema.py`).
    var isHalfSection: Bool { drawnOn == "side" && draws == "outlines" }
    /// An open path, never filled and never expected to close.
    var isPath: Bool { draws == "path" }
    func rule(_ type: String) -> RuleSpec? { rules.first { $0.type == type } }
    func entity(_ type: String) -> EntitySpec? { entities.first { $0.type == type } }

    init?(json o: [String: Any]) {
        guard let rules = o["constraints"] as? [[String: Any]] else { return nil }
        drawnOn = o["drawn_on"] as? String ?? "flat"
        let draws = o["draws"] as? String ?? ((o["open_paths"] as? Bool) == true ? "path" : "outlines")
        self.draws = draws
        shapeWords = (o["path"] as? String) ?? (o["one"] as? String) ?? (o["holes"] as? String) ?? ""
        axes = o["axes"] as? String ?? ""
        entities = (o["entities"] as? [[String: Any]] ?? []).compactMap { e in
            guard let t = e["type"] as? String else { return nil }
            return EntitySpec(type: t, what: e["what"] as? String ?? t, points: e["points"] as? [String] ?? [])
        }
        self.rules = rules.compactMap { r in
            guard let t = r["type"] as? String else { return nil }
            return RuleSpec(type: t, what: r["what"] as? String ?? t,
                            takes: (r["takes"] as? [[String: Any]] ?? []).map { $0.compactMapValues { $0 as? String } },
                            hasValue: r["value"] as? Bool ?? false,
                            min: (r["min"] as? NSNumber)?.doubleValue, max: (r["max"] as? NSNumber)?.doubleValue,
                            unit: r["unit"] as? String ?? "")
        }
        operandKinds = (o["operand_kinds"] as? [String: Any] ?? [:]).compactMapValues { $0 as? String }
        let limits = o["limits"] as? [String: Any] ?? [:]
        maxPoints = (limits["points"] as? NSNumber)?.intValue ?? 64
        maxEntities = (limits["entities"] as? NSNumber)?.intValue ?? 64
        maxRules = (limits["constraints"] as? NSNumber)?.intValue ?? 200
        extent = (limits["extent"] as? NSNumber)?.doubleValue ?? 600
    }

    init(drawnOn: String, draws: String = "outlines", axes: String = "", entities: [EntitySpec], rules: [RuleSpec],
         operandKinds: [String: String] = [:], maxPoints: Int = 64, maxEntities: Int = 64, maxRules: Int = 200, extent: Double = 600) {
        self.drawnOn = drawnOn; self.draws = draws; self.shapeWords = ""; self.axes = axes; self.entities = entities
        self.rules = rules; self.operandKinds = operandKinds
        self.maxPoints = maxPoints; self.maxEntities = maxEntities; self.maxRules = maxRules; self.extent = extent
    }
}

/// The vocabulary's `variables` object: the grammar and the limits of named numbers and formulas.
struct CadVariablesSpec: Equatable {
    let what: String
    let functions: [String]
    let constants: [String]
    let maxCharacters: Int
    let maxVariables: Int
    let maxLinks: Int

    init(json o: [String: Any]) {
        what = o["what"] as? String ?? ""
        functions = o["functions"] as? [String] ?? []
        constants = o["constants"] as? [String] ?? []
        let l = o["limits"] as? [String: Any] ?? [:]
        maxCharacters = (l["characters"] as? NSNumber)?.intValue ?? 120
        maxVariables = (l["variables"] as? NSNumber)?.intValue ?? 40
        maxLinks = (l["links"] as? NSNumber)?.intValue ?? 200
    }

    /// A name the hub takes: like a step id, and not `pi` or a function. nil when fine, else why not, in words.
    func problem(withName name: String, taken: [String]) -> String? {
        if name.isEmpty { return "Give it a name." }
        if name.range(of: #"^[a-z][a-z0-9_]{0,31}$"#, options: .regularExpression) == nil {
            return "A name starts with a small letter and has only small letters, digits and _ (up to 32)."
        }
        if functions.contains(name) || constants.contains(name) || name == "var" { return "'\(name)' is already a word in formulas. Choose another name." }
        if taken.contains(name) { return "There is already a variable called '\(name)'." }
        return nil
    }
}

/// One variable as the hub reports it on a revision (`variables: [{name, value, formula, problem}]`): its worked-out value,
/// and the hub's sentence when it could not be worked out.
struct CadVariable: Decodable, Equatable, Identifiable {
    let name: String
    let value: Double?
    let formula: String?
    let problem: String?
    var id: String { name }

    init(name: String, value: Double?, formula: String? = nil, problem: String? = nil) {
        self.name = name; self.value = value; self.formula = formula; self.problem = problem
    }

    static func list(_ any: Any?) -> [CadVariable] {
        (any as? [[String: Any]] ?? []).compactMap { v in
            guard let n = v["name"] as? String else { return nil }
            return CadVariable(name: n, value: (v["value"] as? NSNumber)?.doubleValue,
                               formula: v["formula"] as? String, problem: v["problem"] as? String)
        }
    }
}

/// `POST /v1/cad/sketch/solve` -> where every point now is, each circle's radius, and how far the sketch is from defined.
struct CadSketchSolution: Equatable {
    var points: [String: SIMD2<Double>]
    var radii: [String: Double]
    var dof: Int
    /// `exact`, `under`, `over`, `failed`.
    var state: String
    /// Points (and circles whose radius) that can still move.
    var free: [String]
    /// Rules that cannot all be true together.
    var conflicts: [String]
    /// The hub's sentence for the customer.
    var words: String

    var solved: Bool { state == "exact" || state == "under" }

    /// Parsed with `JSONSerialization`: the keys of `points` and `radii` are the sketch's own ids (`p1`, `Top_2`), which
    /// `HubCoding`'s snake-case conversion would rewrite.
    static func parse(_ data: Data) throws -> CadSketchSolution {
        guard let o = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any], let state = o["state"] as? String else {
            throw HubError.decoding("The sketch came back in a form the app did not expect.")
        }
        var pts: [String: SIMD2<Double>] = [:]
        for (k, v) in o["points"] as? [String: Any] ?? [:] {
            if let a = v as? [NSNumber], a.count == 2 { pts[k] = SIMD2(a[0].doubleValue, a[1].doubleValue) }
        }
        return CadSketchSolution(points: pts,
                                 radii: (o["radii"] as? [String: Any] ?? [:]).compactMapValues { ($0 as? NSNumber)?.doubleValue },
                                 dof: (o["dof"] as? NSNumber)?.intValue ?? 0, state: state,
                                 free: o["free"] as? [String] ?? [], conflicts: o["conflicts"] as? [String] ?? [],
                                 words: o["words"] as? String ?? "")
    }
}
