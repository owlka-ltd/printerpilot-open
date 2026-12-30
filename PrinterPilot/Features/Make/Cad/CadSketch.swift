import Foundation
import CoreGraphics
import simd

/// A CONSTRAINED SKETCH, as the hub stores it in a `sketch` field (docs/HUB-API-CONTRACT.md, "Sketches"): named points, lines,
/// arcs and circles between them, and rules and measurements that hold them. This file is the whole of the sketch's logic with
/// no screen in it: reading and writing the hub's document, drawing tools that add geometry, which rules fit what is selected
/// (from the hub's own `takes` table), what a measurement reads in the drawing as it stands, and where each dimension is drawn.
///
/// WHAT THE APP DECIDES AND WHAT IT DOES NOT. The hub's solver decides where the points go and whether the rules agree. The app
/// only holds the drawing, moves a point under a finger until the hub answers, and makes up ids, which the hub treats as names.
struct CadSketch: Equatable {
    struct Entity: Equatable, Identifiable {
        var id: String
        /// `line`, `arc`, `circle`.
        var type: String
        var a: String?
        var b: String?
        var centre: String?
        var r: Double?
        /// Keys a newer hub added to an entity: kept and written back.
        var extras: [String: CadValue] = [:]

        var isCurve: Bool { type == "arc" || type == "circle" }
        /// Every point it names.
        var pointIDs: [String] { [centre, a, b].compactMap { $0 } }
        /// `point`, `line` or `curve`: the operand kind the hub's rule table speaks of.
        var kind: String { isCurve ? "curve" : "line" }
    }

    struct Rule: Equatable, Identifiable {
        var id: String
        var type: String
        var a: String?
        var b: String?
        var on: String?
        var value: Double?
        var extras: [String: CadValue] = [:]

        /// Every point or entity it names.
        var operands: [String] { [a, b, on].compactMap { $0 } }
    }

    var points: [String: SIMD2<Double>]
    var entities: [Entity]
    var rules: [Rule]
    /// Top-level keys the app does not edit (`plane`, anything newer), kept as they came.
    var extras: [String: CadValue]

    init(points: [String: SIMD2<Double>] = [:], entities: [Entity] = [], rules: [Rule] = [], extras: [String: CadValue] = [:]) {
        self.points = points; self.entities = entities; self.rules = rules; self.extras = extras
    }

    // MARK: The hub's document

    init?(_ v: CadValue?) {
        guard let o = v?.object, let pts = o["points"]?.object else { return nil }
        var p: [String: SIMD2<Double>] = [:]
        for (k, xy) in pts {
            guard let a = xy.array, a.count == 2, let x = a[0].number, let y = a[1].number else { return nil }
            p[k] = SIMD2(x, y)
        }
        points = p
        entities = (o["entities"]?.array ?? []).compactMap { e -> Entity? in
            guard let eo = e.object, let id = eo["id"]?.string, let t = eo["type"]?.string else { return nil }
            return Entity(id: id, type: t, a: eo["a"]?.string, b: eo["b"]?.string, centre: eo["centre"]?.string,
                          r: eo["r"]?.number,
                          extras: eo.filter { !["id", "type", "a", "b", "centre", "r"].contains($0.key) })
        }
        rules = (o["constraints"]?.array ?? []).compactMap { c -> Rule? in
            guard let co = c.object, let id = co["id"]?.string, let t = co["type"]?.string else { return nil }
            return Rule(id: id, type: t, a: co["a"]?.string, b: co["b"]?.string, on: co["on"]?.string, value: co["value"]?.number,
                        extras: co.filter { !["id", "type", "a", "b", "on", "value"].contains($0.key) })
        }
        extras = o.filter { !["points", "entities", "constraints"].contains($0.key) }
    }

    var value: CadValue {
        var o = extras
        o["points"] = .object(points.mapValues { .array([.number($0.x), .number($0.y)]) })
        o["entities"] = .array(entities.map { e in
            var d = e.extras
            d["id"] = .string(e.id); d["type"] = .string(e.type)
            if let a = e.a { d["a"] = .string(a) }
            if let b = e.b { d["b"] = .string(b) }
            if let c = e.centre { d["centre"] = .string(c) }
            if let r = e.r { d["r"] = .number(r) }
            return .object(d)
        })
        o["constraints"] = .array(rules.map { r in
            var d = r.extras
            d["id"] = .string(r.id); d["type"] = .string(r.type)
            if let a = r.a { d["a"] = .string(a) }
            if let b = r.b { d["b"] = .string(b) }
            if let on = r.on { d["on"] = .string(on) }
            if let v = r.value { d["value"] = .number(v) }
            return .object(d)
        })
        return .object(o)
    }

    /// The JSON body for `POST /v1/cad/sketch/solve`.
    var json: [String: Any] { (value.json as? [String: Any]) ?? [:] }

    // MARK: Looking things up

    func entity(_ id: String) -> Entity? { entities.first { $0.id == id } }
    func rule(_ id: String) -> Rule? { rules.first { $0.id == id } }
    func point(_ id: String?) -> SIMD2<Double>? { id.flatMap { points[$0] } }

    /// `point`, `line`, `curve`, or nil for a name that is in neither list.
    func kind(of id: String) -> String? {
        if points[id] != nil { return "point" }
        return entity(id)?.kind
    }

    /// Points in a stable order: by the number in their name, then by name ("p2" before "p10").
    var pointIDs: [String] { points.keys.sorted { Self.natural($0, $1) } }

    static func natural(_ a: String, _ b: String) -> Bool { a.compare(b, options: .numeric) == .orderedAscending }

    /// The radius of a circle, or of an arc (centre to its first end).
    func radius(of e: Entity) -> Double? {
        if e.type == "circle" { return e.r }
        guard let c = point(e.centre), let a = point(e.a) else { return nil }
        return simd_length(a - c)
    }

    /// The two ends of a line.
    func ends(_ lineID: String) -> (SIMD2<Double>, SIMD2<Double>)? {
        guard let e = entity(lineID), e.type == "line", let a = point(e.a), let b = point(e.b) else { return nil }
        return (a, b)
    }

    // MARK: Fresh names

    /// The next free name with this prefix: `p5`, `l3`, `d2`. Every point, entity and rule shares one namespace on the hub.
    func freshID(_ prefix: String) -> String {
        let taken = Set(points.keys).union(entities.map(\.id)).union(rules.map(\.id))
        var n = 1
        while taken.contains("\(prefix)\(n)") { n += 1 }
        return "\(prefix)\(n)"
    }

    // MARK: Drawing

    /// A new point, or the existing one `reuse` names. -> its id.
    mutating func addPoint(_ p: SIMD2<Double>, reuse: String? = nil) -> String {
        if let reuse, points[reuse] != nil { return reuse }
        let id = freshID("p")
        points[id] = p
        return id
    }

    @discardableResult
    mutating func addLine(from a: String, to b: String) -> String? {
        guard a != b, points[a] != nil, points[b] != nil else { return nil }
        let id = freshID("l")
        entities.append(Entity(id: id, type: "line", a: a, b: b))
        return id
    }

    /// An arc ANTICLOCKWISE from `a` to `b` round `centre`, as the hub draws it. `b` is moved onto the circle through `a`, so
    /// the arc starts out true and the solver has nothing to fight.
    @discardableResult
    mutating func addArc(centre c: String, from a: String, to b: String) -> String? {
        guard Set([c, a, b]).count == 3, let pc = points[c], let pa = points[a], let pb = points[b] else { return nil }
        let r = simd_length(pa - pc), d = pb - pc, len = simd_length(d)
        if r > 0, len > 0 { points[b] = pc + d / len * r }
        let id = freshID("a")
        entities.append(Entity(id: id, type: "arc", a: a, b: b, centre: c))
        return id
    }

    @discardableResult
    mutating func addCircle(centre c: String, r: Double) -> String? {
        guard points[c] != nil, r > 0 else { return nil }
        let id = freshID("c")
        entities.append(Entity(id: id, type: "circle", centre: c, r: r))
        return id
    }

    @discardableResult
    mutating func addRule(_ type: String, a: String? = nil, b: String? = nil, on: String? = nil, value: Double? = nil) -> String {
        let id = freshID(value == nil ? "k" : "d")
        rules.append(Rule(id: id, type: type, a: a, b: b, on: on, value: value))
        return id
    }

    /// Takes away points, entities and rules by name, and with them every rule that names something taken away and every point
    /// nothing uses any more. -> the rule ids that went, so a link to one of them can go too.
    @discardableResult
    mutating func remove(_ ids: Set<String>) -> Set<String> {
        let named = Set(ids.filter { points[$0] != nil })
        let goneEntities = entities.filter { ids.contains($0.id) || $0.pointIDs.contains(where: named.contains) }
        let goneEntityIDs = Set(goneEntities.map(\.id))
        entities.removeAll { goneEntityIDs.contains($0.id) }
        // The ends of what went, when nothing left uses them: a point is only ever drawn as part of a line, arc or circle.
        let used = Set(entities.flatMap(\.pointIDs))
        let gonePoints = named.union(goneEntities.flatMap(\.pointIDs).filter { !used.contains($0) })
        for p in gonePoints { points[p] = nil }
        let goneRules = Set(rules.filter { r in
            ids.contains(r.id) || r.operands.contains { gonePoints.contains($0) || goneEntityIDs.contains($0) }
        }.map(\.id))
        rules.removeAll { goneRules.contains($0.id) }
        return goneRules
    }

    /// Every rule naming this point or entity.
    func rules(touching id: String) -> [Rule] { rules.filter { $0.operands.contains(id) } }

    // MARK: What a measurement reads now

    /// The number a measurement rule holds in the drawing AS IT STANDS: a new measurement starts at this, so adding it moves
    /// nothing, and the customer then types the number they want. nil for a rule without a number or one that names nothing.
    func measured(_ r: Rule) -> Double? {
        func pair() -> (SIMD2<Double>, SIMD2<Double>)? {
            if let on = r.on, let e = ends(on) { return e }
            if let a = point(r.a), let b = point(r.b) { return (a, b) }
            return nil
        }
        switch r.type {
        case "distance": return pair().map { simd_length($0.1 - $0.0) }
        case "distance_x": return pair().map { $0.1.x - $0.0.x }
        case "distance_y": return pair().map { $0.1.y - $0.0.y }
        case "radius": return r.on.flatMap(entity).flatMap(radius(of:))
        case "diameter": return r.on.flatMap(entity).flatMap(radius(of:)).map { $0 * 2 }
        case "angle":
            guard let u = r.a.flatMap(ends), let v = r.b.flatMap(ends) else { return nil }
            return Self.angle(u.1 - u.0, v.1 - v.0)
        default: return nil
        }
    }

    /// The angle between two directions, 0...180 degrees.
    static func angle(_ u: SIMD2<Double>, _ v: SIMD2<Double>) -> Double? {
        let lu = simd_length(u), lv = simd_length(v)
        guard lu > 0, lv > 0 else { return nil }
        let c = max(-1, min(1, simd_dot(u, v) / (lu * lv)))
        return acos(c) * 180 / .pi
    }

    // MARK: Size

    /// The box round everything drawn, circles at their full size.
    var bounds: (min: SIMD2<Double>, max: SIMD2<Double>)? {
        var lo = SIMD2(Double.infinity, .infinity), hi = SIMD2(-Double.infinity, -.infinity)
        for p in points.values { lo = simd_min(lo, p); hi = simd_max(hi, p) }
        for e in entities where e.isCurve {
            if let c = point(e.centre), let r = radius(of: e) { lo = simd_min(lo, c - r); hi = simd_max(hi, c + r) }
        }
        return lo.x.isFinite ? (lo, hi) : nil
    }

    /// "4 lines, 1 circle", for a step's row.
    var summary: String {
        let n = { (t: String, word: String) -> String? in
            let k = entities.filter { $0.type == t }.count
            return k == 0 ? nil : "\(k) \(word)\(k == 1 ? "" : "s")"
        }
        let parts = [n("line", "line"), n("arc", "arc"), n("circle", "circle")].compactMap { $0 }
        return parts.isEmpty ? "Nothing drawn yet" : parts.joined(separator: ", ")
    }
}

// MARK: - Which rules fit what is selected

/// THE RULES PALETTE IS THE HUB'S TABLE, FILTERED. Each rule the vocabulary publishes says what it takes (`takes`, one or more
/// ways); a rule is offered when what is selected fits one of those ways, in the order it was selected. Nothing here names a rule.
enum CadSketchRules {
    /// How the selected things fill one of the rule's ways: operand field -> id. nil when they do not fit.
    static func fit(_ form: [String: String], selection: [String], in sketch: CadSketch) -> [String: String]? {
        guard form.count == selection.count else { return nil }
        let fields = ["a", "b", "on"].filter { form[$0] != nil } + form.keys.filter { !["a", "b", "on"].contains($0) }.sorted()
        // Selection order first (it decides which end is "a" for a signed distance), then every other order.
        for order in permutations(selection) {
            var out: [String: String] = [:]
            var ok = true
            for (f, id) in zip(fields, order) {
                guard let k = sketch.kind(of: id), accepts(form[f] ?? "", k) else { ok = false; break }
                out[f] = id
            }
            if ok { return out }
        }
        return nil
    }

    static func accepts(_ want: String, _ have: String) -> Bool { want.split(separator: "|").contains { String($0) == have } }

    /// Every rule that fits the selection, each with how it would be filled.
    static func offered(_ spec: CadSketchSpec, selection: [String], in sketch: CadSketch) -> [(rule: CadSketchSpec.RuleSpec, operands: [String: String])] {
        guard !selection.isEmpty else { return [] }
        return spec.rules.compactMap { r in
            for form in r.takes { if let f = fit(form, selection: selection, in: sketch) { return (r, f) } }
            return nil
        }
    }

    /// Adds the rule, a measurement starting at what the drawing measures now. -> its id, or nil if the hub's limit is reached.
    @discardableResult
    static func apply(_ r: CadSketchSpec.RuleSpec, operands: [String: String], to sketch: inout CadSketch, limit: Int) -> String? {
        guard sketch.rules.count < limit else { return nil }
        var rule = CadSketch.Rule(id: "", type: r.type, a: operands["a"], b: operands["b"], on: operands["on"])
        if r.hasValue {
            var v = sketch.measured(rule) ?? r.min ?? 0
            if let lo = r.min { v = max(v, lo) }
            if let hi = r.max { v = min(v, hi) }
            rule.value = (v * 100).rounded() / 100
        }
        return sketch.addRule(rule.type, a: rule.a, b: rule.b, on: rule.on, value: rule.value)
    }

    private static func permutations(_ a: [String]) -> [[String]] {
        guard a.count > 1 else { return [a] }
        var out: [[String]] = []
        for (i, x) in a.enumerated() {
            var rest = a; rest.remove(at: i)
            for p in permutations(rest) { out.append([x] + p) }
        }
        return out
    }
}

// MARK: - Outlines

/// The closed outlines a sketch makes, as polygons in millimetres (arcs and circles turned into short straight pieces). Used to
/// shade the inside on the canvas and the step's miniature, and by the demo Mac to build an extrude.
enum CadSketchOutlines {
    static func loops(_ s: CadSketch, segmentsPerCircle: Int = 48) -> [[SIMD2<Double>]] {
        var out: [[SIMD2<Double>]] = []
        // A piece of an outline: from one point to another, with the corners in between.
        struct Piece { let from: String; let to: String; let path: [SIMD2<Double>] }
        var pieces: [Piece] = []
        for e in s.entities {
            switch e.type {
            case "circle":
                guard let c = s.point(e.centre), let r = e.r, r > 0 else { continue }
                out.append((0..<segmentsPerCircle).map { k in
                    let t = Double(k) / Double(segmentsPerCircle) * 2 * .pi
                    return c + SIMD2(cos(t), sin(t)) * r
                })
            case "line":
                guard let a = e.a, let b = e.b, let pa = s.point(a), let pb = s.point(b) else { continue }
                pieces.append(Piece(from: a, to: b, path: [pa, pb]))
            case "arc":
                guard let a = e.a, let b = e.b, let pts = arcPath(s, e, segmentsPerCircle) else { continue }
                pieces.append(Piece(from: a, to: b, path: pts))
            default: continue
            }
        }
        var used = Array(repeating: false, count: pieces.count)
        for start in pieces.indices where !used[start] {
            used[start] = true
            var path = pieces[start].path
            let first = pieces[start].from
            var at = pieces[start].to
            var closed = false
            while true {
                if at == first { closed = true; break }
                guard let k = pieces.indices.first(where: { !used[$0] && (pieces[$0].from == at || pieces[$0].to == at) }) else { break }
                used[k] = true
                let p = pieces[k]
                let forward = p.from == at
                let pts = forward ? p.path : p.path.reversed()
                path.append(contentsOf: pts.dropFirst())
                at = forward ? p.to : p.from
            }
            if closed, path.count >= 4 { path.removeLast(); out.append(path) }
        }
        return out
    }

    /// The corners of an arc, anticlockwise from `a` to `b`.
    static func arcPath(_ s: CadSketch, _ e: CadSketch.Entity, _ perCircle: Int = 48) -> [SIMD2<Double>]? {
        guard let c = s.point(e.centre), let pa = s.point(e.a), let pb = s.point(e.b) else { return nil }
        let r = simd_length(pa - c)
        guard r > 0 else { return nil }
        let t0 = atan2(pa.y - c.y, pa.x - c.x)
        var t1 = atan2(pb.y - c.y, pb.x - c.x)
        while t1 <= t0 { t1 += 2 * .pi }
        let n = max(2, Int(Double(perCircle) * (t1 - t0) / (2 * .pi)))
        return (0...n).map { k in
            let t = t0 + (t1 - t0) * Double(k) / Double(n)
            return c + SIMD2(cos(t), sin(t)) * r
        }
    }

    /// Even-odd: inside an odd number of outlines (so an outline inside another is a hole, one inside a hole solid again).
    static func inside(_ p: SIMD2<Double>, _ loops: [[SIMD2<Double>]]) -> Bool {
        var count = 0
        for poly in loops {
            var c = false
            var j = poly.count - 1
            for i in poly.indices {
                let a = poly[i], b = poly[j]
                if (a.y > p.y) != (b.y > p.y), p.x < (b.x - a.x) * (p.y - a.y) / (b.y - a.y) + a.x { c.toggle() }
                j = i
            }
            if c { count += 1 }
        }
        return count % 2 == 1
    }
}
