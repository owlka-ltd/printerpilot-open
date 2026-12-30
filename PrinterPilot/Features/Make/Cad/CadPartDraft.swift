import Foundation

/// A design as an ordered list of steps: the same feature-tree model Onshape and Fusion use, and the one the hub builds
/// from. This is the whole of the step list's logic, with no screen in it, so it can be tested without one.
///
/// WHAT THE APP DECIDES AND WHAT IT DOES NOT. The hub decides what a step IS: its fields, their ranges, their defaults, and
/// whether a set of steps can be built. The app only holds the list, reorders it, and keeps a number inside the range the
/// hub published. It never explains why a part was refused (the hub's sentence is shown as it came), and it holds no table of
/// operations. The ONE thing it has to make up is a step's id, which the hub wants as `^[a-z][a-z0-9_]{0,31}$` and treats as
/// an opaque name.

struct CadStep: Equatable, Identifiable {
    var id: String
    var op: String
    var values: [String: CadValue]

    func value(_ field: String) -> CadValue? { values[field] }

    /// This step cuts material away. Read from the step's own `mode`, which the hub defines.
    var cuts: Bool { values["mode"]?.string == "cut" }

    var document: [String: CadValue] {
        var d = values
        d["id"] = .string(id); d["op"] = .string(op)
        return d
    }

    /// nil when `doc` is not a step (no id or no operation).
    init?(document doc: CadValue) {
        guard let o = doc.object, let id = o["id"]?.string, let op = o["op"]?.string else { return nil }
        self.id = id; self.op = op
        values = o.filter { $0.key != "id" && $0.key != "op" }
    }

    init(id: String, op: String, values: [String: CadValue]) { self.id = id; self.op = op; self.values = values }
}

struct CadPartDraft: Equatable {
    var name: String
    var steps: [CadStep]
    /// The hub's schema number, echoed back so a document is never written for a language version it was not read in.
    var schema: Int
    /// Top-level keys the app does not edit (a description, or something a newer hub added). Kept and written back as they
    /// were, so opening a design here and saving it loses nothing.
    var extras: [String: CadValue]
    /// The design's named numbers (hub), in order.
    var variables: [CadVariableDraft] = []
    /// Numbers that follow a formula: `<step>.<field>[.<index>]`, `<step>.params.<name>`, `<step>.<sketch field>.<rule id>`
    /// -> formula.
    var links: [String: String] = [:]

    init(name: String = "", steps: [CadStep] = [], schema: Int = 1, extras: [String: CadValue] = [:],
         variables: [CadVariableDraft] = [], links: [String: String] = [:]) {
        self.name = name; self.steps = steps; self.schema = schema; self.extras = extras
        self.variables = variables; self.links = links
    }

    /// Opens a built design's part document. nil when it has no readable steps.
    init?(partDocument doc: CadValue?) {
        guard let o = doc?.object, let ops = o["ops"]?.array else { return nil }
        let steps = ops.compactMap(CadStep.init(document:))
        guard steps.count == ops.count else { return nil }
        self.init(name: o["name"]?.string ?? "", steps: steps, schema: Int(o["schema"]?.number ?? 1),
                  extras: o.filter { !["schema", "name", "ops", "variables", "links"].contains($0.key) },
                  variables: CadVariableDraft.list(o["variables"]),
                  links: (o["links"]?.object ?? [:]).compactMapValues(\.string))
    }

    /// The links that still point at a step and a measurement that exist.
    var liveLinks: [String: String] { CadLinks.pruned(links, steps: steps) }

    // MARK: The document the hub is sent

    func document(name override: String? = nil) -> [String: Any] {
        var d: [String: CadValue] = extras
        d["schema"] = .number(Double(schema))
        d["name"] = .string(override ?? name)
        d["ops"] = .array(steps.map { .object($0.document) })
        // Only when there are some: a design without variables is written exactly as before, for an older hub.
        if !variables.isEmpty { d["variables"] = .array(variables.map(\.document)) }
        let live = liveLinks
        if !live.isEmpty { d["links"] = .object(live.mapValues { .string($0) }) }
        return d.mapValues(\.json)
    }

    // MARK: Editing the list

    /// An id for a new step: the operation's own name, then `_2`, `_3`, ... in the shape the hub accepts.
    func freshID(for base: String) -> String {
        var stem = String(base.lowercased().map { ($0.isLetter && $0.isASCII) || ($0.isNumber && $0.isASCII) || $0 == "_" ? $0 : "_" }.prefix(24))
        if stem.isEmpty || !(stem.first!.isLetter) { stem = "step" + stem }
        let taken = Set(steps.map(\.id))
        if !taken.contains(stem) { return stem }
        var n = 2
        while taken.contains("\(stem)_\(n)") { n += 1 }
        return "\(stem)_\(n)"
    }

    /// Appends, or inserts after `index`.
    mutating func add(_ step: CadStep, after index: Int? = nil) {
        if let index, steps.indices.contains(index) { steps.insert(step, at: index + 1) } else { steps.append(step) }
    }

    mutating func remove(id: String) { steps.removeAll { $0.id == id } }

    /// -> the copy's id. The copy sits straight after the original.
    @discardableResult
    mutating func duplicate(id: String) -> String? {
        guard let i = steps.firstIndex(where: { $0.id == id }) else { return nil }
        var copy = steps[i]
        copy.id = freshID(for: steps[i].op)
        steps.insert(copy, at: i + 1)
        return copy.id
    }

    /// `List.onMove` semantics: `to` is the index in the list as it was before the move.
    mutating func move(from: IndexSet, to: Int) {
        let moving = from.sorted().map { steps[$0] }
        let before = from.filter { $0 < to }.count
        for i in from.sorted().reversed() { steps.remove(at: i) }
        steps.insert(contentsOf: moving, at: max(0, min(steps.count, to - before)))
    }

    mutating func moveUp(id: String) {
        guard let i = steps.firstIndex(where: { $0.id == id }), i > 0 else { return }
        steps.swapAt(i, i - 1)
    }

    mutating func moveDown(id: String) {
        guard let i = steps.firstIndex(where: { $0.id == id }), i < steps.count - 1 else { return }
        steps.swapAt(i, i + 1)
    }

    mutating func set(_ field: String, to value: CadValue, in id: String) {
        guard let i = steps.firstIndex(where: { $0.id == id }) else { return }
        steps[i].values[field] = value
    }

    func step(_ id: String) -> CadStep? { steps.first { $0.id == id } }

    // MARK: A new step

    /// A step with every field the hub has a default for, and a starting value for each field it REQUIRES and gives no default
    /// for. The starting values are only starting points, kept inside the hub's range and shown straight away for editing; the
    /// hub is the one that says whether the finished part builds.
    ///
    /// `shapeKind` / `shapeParams` are for the one operation that wraps the shape catalogue: which shape, and its settings.
    func newStep(_ op: CadOpSpec, shapeKind: String? = nil, shapeParams: [String: CadValue]? = nil) -> CadStep {
        var values: [String: CadValue] = [:]
        for f in op.fields {
            if f.kind == .params {
                if let shapeParams { values[f.name] = .object(shapeParams) }
                continue
            }
            if f.name == "kind", let shapeKind { values[f.name] = .string(shapeKind); continue }
            if let v = Self.starter(f) { values[f.name] = v }
        }
        return CadStep(id: freshID(for: op.id), op: op.id, values: values)
    }

    /// What a field starts as. A default the hub gave wins. Otherwise a required field gets something in range; an optional
    /// field with no default is left out.
    static func starter(_ f: CadFieldSpec) -> CadValue? {
        if let d = f.defaultValue { return d }
        guard f.required else { return nil }
        let guess = 20.0   // a first size to look at, moved into the hub's range; the hub's range is the real rule
        func inRange(_ x: Double) -> CadValue { .number(f.clamp(x)) }
        switch f.kind {
        case .num, .int: return inRange(guess)
        case .vec2: return .array([inRange(0), inRange(0)])
        case .vec3: return .array([inRange(guess), inRange(guess), inRange(guess)])
        case .choice: return f.choices.first.map { .string($0) }
        case .text: return .string("")
        case .bool: return .bool(false)
        case .profile: return CadProfile.starter.value
        case .asset, .params, .model, .sketch, .other: return nil
        }
    }
}

// MARK: - The change from one version to the next

/// How to turn an edited draft into a NEW VERSION of a design that already exists.
///
/// EVERY EDIT IS A VERSION OF THE SAME DESIGN (plan E2). The hub's simple changes (add steps at the end, set values, remove
/// steps) are still used when the edit is exactly one of them, because they are what an older hub understands and their history
/// sentences are the most specific. Anything else -- a step inserted in the middle, a reorder, a step whose kind or ready-made
/// shape changed, a setting taken away, a rename, or several kinds of change at once -- is sent as `replace`, the whole step
/// list, which the hub keeps as a new version too. Before `replace` existed these forked a NEW DESIGN, which left the customer
/// with two designs where they had meant one.
///
/// The one thing `replace` cannot carry is a changed top-level key the app does not edit (`extras`); the app never changes those,
/// so `newDesign` is only reachable from a draft built by hand.
enum CadChangePlan: Equatable {
    case nothing
    case revise(CadChange)
    /// Why it cannot be one version, in a sentence for the customer.
    case newDesign(why: String)
}

extension CadPartDraft {
    func plan(against base: CadPartDraft) -> CadChangePlan {
        if extras != base.extras { return .newDesign(why: "A changed description makes a new design.") }
        let varsChanged = variables != base.variables, linksChanged = liveLinks != base.liveLinks
        if self == base || (steps == base.steps && name == base.name && !varsChanged && !linksChanged) { return .nothing }
        // Variables and links go WHOLE in a replace, and only when they changed: left out, the hub keeps what the design had.
        let replace = CadChangePlan.revise(.replace(ops: steps.map(\.document), name: name != base.name ? name : nil,
                                                    variables: varsChanged ? variables.map(\.document) : nil,
                                                    links: linksChanged ? liveLinks : nil))
        if name != base.name { return replace }
        if varsChanged || linksChanged {
            // ONLY numbers given new numbers, nothing else: the hub's own `var.<name>` set, which says so in its history.
            let sameNames = variables.map(\.name) == base.variables.map(\.name)
            let numbersOnly = sameNames && !linksChanged && steps == base.steps
                && zip(variables, base.variables).allSatisfy { !$0.isFormula && !$1.isFormula }
            if numbersOnly {
                var values: [String: CadValue] = [:]
                for (v, old) in zip(variables, base.variables) where v != old { values["var.\(v.name)"] = .number(v.value ?? 0) }
                return .revise(.set(values: values))
            }
            return replace
        }

        let baseIDs = base.steps.map(\.id), mine = steps.map(\.id)
        let kept = mine.filter { baseIDs.contains($0) }
        let removed = baseIDs.filter { !mine.contains($0) }
        let added = steps.filter { !baseIDs.contains($0.id) }
        // Kept steps in their old relative order, and every new step after every kept one; otherwise only the whole list says it.
        if kept != baseIDs.filter({ kept.contains($0) }) { return replace }
        if let firstNew = mine.firstIndex(where: { !baseIDs.contains($0) }), mine[firstNew...].contains(where: { baseIDs.contains($0) }) {
            return replace
        }
        var changed: [String: CadValue] = [:]
        for s in steps {
            guard let old = base.step(s.id) else { continue }
            if old.op != s.op { return replace }
            if old.values.keys.contains(where: { s.values[$0] == nil }) { return replace }
            if let ok = old.values["kind"], let nk = s.values["kind"], ok != nk { return replace }
            for (k, v) in s.values where old.values[k] != v { changed["\(s.id).\(k)"] = v }
        }
        let kinds = (removed.isEmpty ? 0 : 1) + (changed.isEmpty ? 0 : 1) + (added.isEmpty ? 0 : 1)
        switch kinds {
        case 0: return .nothing
        case 1:
            if !removed.isEmpty { return .revise(.remove(ids: removed)) }
            if !changed.isEmpty { return .revise(.set(values: changed)) }
            return .revise(.add(ops: added.map(\.document)))
        default:
            return replace
        }
    }
}

// MARK: - The outline of a prism

/// An outline for a `prism` step: one of the three kinds the hub accepts.
///
/// WHAT THE HUB PUBLISHES AND WHAT THE APP KEEPS. The vocabulary describes each kind (`CadProfileSpec`): its words, the limits of a
/// list of corner points (how many, how far out), and the numbers of the other two with their ranges. The editor and the sketch
/// pad take every limit from there. The only things written here are the three kind names and, for switching kind, which numbers
/// carry over: they are keys of the hub's document, not limits.
struct CadProfile: Equatable {
    enum Kind: String, CaseIterable, Identifiable {
        case polygon, regularPolygon = "regular_polygon", roundedRect = "rounded_rect"
        var id: String { rawValue }
        /// Only for a hub that does not publish its outline kinds; otherwise the hub's `what` is used.
        var fallbackTitle: String {
            switch self {
            case .polygon: return "Corner points"
            case .regularPolygon: return "Many-sided shape"
            case .roundedRect: return "Rounded rectangle"
            }
        }
    }

    var kind: Kind
    var points: [[Double]]
    var numbers: [String: Double]

    init(kind: Kind, points: [[Double]] = [], numbers: [String: Double] = [:]) {
        self.kind = kind; self.points = points; self.numbers = numbers
    }

    /// The first outline a new prism has: a square to look at and reshape.
    static let starter = CadProfile(kind: .polygon, points: [[-15, -15], [15, -15], [15, 15], [-15, 15]])

    init?(_ v: CadValue?) {
        guard let o = v?.object, let k = o["kind"]?.string, let kind = Kind(rawValue: k) else { return nil }
        var nums: [String: Double] = [:]
        for (name, value) in o where name != "kind" && name != "points" { if let n = value.number { nums[name] = n } }
        self.init(kind: kind, points: (o["points"]?.array ?? []).map { ($0.array ?? []).compactMap(\.number) }, numbers: nums)
    }

    var value: CadValue {
        var o: [String: CadValue] = ["kind": .string(kind.rawValue)]
        switch kind {
        case .polygon: o["points"] = .array(points.map { .array($0.map { .number($0) }) })
        default: for (name, n) in numbers { o[name] = .number(n) }
        }
        return .object(o)
    }

    /// Switching kind keeps what carries over, and starts the new kind from an outline of about the same size so the part does
    /// not jump to something unrelated. `fields` are the new kind's numbers as the hub published them: a number the hub says
    /// the kind does not have is not invented, and one with a default starts there.
    func switched(to new: Kind, fields: [CadFieldSpec] = []) -> CadProfile {
        guard new != kind else { return self }
        let xs = points.map { $0[0] }, ys = points.map { $0[1] }
        let w = (xs.max() ?? 0) - (xs.min() ?? 0), d = (ys.max() ?? 0) - (ys.min() ?? 0)
        let across = max(w, d, numbers["diameter"] ?? 0, numbers["width"] ?? 0, 10)
        var out: [String: Double]
        switch new {
        case .polygon:
            return points.isEmpty ? CadProfile.starter : CadProfile(kind: .polygon, points: points)
        case .regularPolygon:
            out = ["sides": numbers["sides"] ?? 6, "diameter": across]
        case .roundedRect:
            out = ["width": numbers["width"] ?? (w > 0 ? w : across), "depth": numbers["depth"] ?? (d > 0 ? d : across),
                   "radius": numbers["radius"] ?? 0]
        }
        if !fields.isEmpty {
            var kept: [String: Double] = [:]
            for f in fields { kept[f.name] = f.clamp(out[f.name] ?? f.defaultNumber ?? f.min ?? 0) }
            out = kept
        }
        return CadProfile(kind: new, numbers: out)
    }
}
