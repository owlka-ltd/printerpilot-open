import Foundation

/// The shape library, as the Mac publishes it (`GET /v1/cad/shapes`).
///
/// THE APP KNOWS NO SHAPE BY NAME. Every control on the picker and the settings screen is drawn from what the hub says:
/// the shape's name, its settings, each setting's unit, range, step and default, which settings only matter when another
/// is switched on, and which are drawn by finger. A shape added on the Mac appears here with no change to the app.
/// `HubModelsShapesTests` decodes the hub's real catalogue so a drift in the contract fails a test, not a customer.

enum ShapeValue: Equatable {
    case number(Double)
    case flag(Bool)
    case text(String)
    case points([[Double]])

    /// What goes into the part document sent to the hub.
    var json: Any {
        switch self {
        case .number(let n): return n == n.rounded() && abs(n) < 1e9 ? NSNumber(value: Int(n)) : NSNumber(value: n)
        case .flag(let b): return b
        case .text(let s): return s
        case .points(let p): return p
        }
    }

    var number: Double? { if case .number(let n) = self { return n } else { return nil } }
    var flag: Bool? { if case .flag(let b) = self { return b } else { return nil } }
    var text: String? { if case .text(let s) = self { return s } else { return nil } }
    var points: [[Double]]? { if case .points(let p) = self { return p } else { return nil } }

    init?(json value: Any?) {
        switch value {
        case let n as NSNumber where CFGetTypeID(n) == CFBooleanGetTypeID(): self = .flag(n.boolValue)
        case let n as NSNumber: self = .number(n.doubleValue)
        case let s as String: self = .text(s)
        case let p as [[Double]]: self = .points(p)
        case let p as [[NSNumber]]: self = .points(p.map { $0.map(\.doubleValue) })
        default: return nil
        }
    }
}

struct ShapeChoice: Decodable, Equatable, Hashable, Identifiable {
    let value: String
    let label: String
    var id: String { value }
}

struct ShapeCondition: Decodable, Equatable {
    let param: String
    let equals: ShapeValue

    enum CodingKeys: String, CodingKey { case param, equals }
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        param = try c.decode(String.self, forKey: .param)
        if let b = try? c.decode(Bool.self, forKey: .equals) { equals = .flag(b) } else { equals = .text(try c.decode(String.self, forKey: .equals)) }
    }
}

struct ShapeParam: Decodable, Identifiable, Equatable {
    enum Kind: String, Decodable { case num, int, bool, choice, points }

    let name: String
    let kind: Kind
    /// Plain English, already lower case: "wall thickness".
    let label: String
    /// "mm", "degrees", "%" or empty for a count or a switch.
    let unit: String
    let min: Double
    let max: Double
    let step: Double
    let defaultValue: ShapeValue
    let choices: [ShapeChoice]
    let help: String
    let when: ShapeCondition?
    let group: String
    // Drawn points only
    let minPoints: Int
    let maxPoints: Int
    let extent: Double
    /// How a drawn list of points is read: "closed", "smooth", "open" or "profile" (half a section to spin).
    let drawing: String

    var rightHalf: Bool { drawing == "profile" }
    var id: String { name }

    // camelCase on purpose: `HubCoding` converts the hub's snake_case keys BEFORE they are matched, so a key written
    // as "min_points" here would never match anything.
    enum CodingKeys: String, CodingKey {
        case name, kind, label, unit, min, max, step, choices, help, when, group, extent, minPoints, maxPoints, drawing
        case defaultValue = "default"
    }

    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        name = try c.decode(String.self, forKey: .name)
        kind = try c.decode(Kind.self, forKey: .kind)
        label = try c.decode(String.self, forKey: .label)
        unit = (try? c.decode(String.self, forKey: .unit)) ?? ""
        switch kind {
        case .num, .int:
            min = try c.decode(Double.self, forKey: .min)
            max = try c.decode(Double.self, forKey: .max)
            defaultValue = .number(try c.decode(Double.self, forKey: .defaultValue))
        case .bool:
            min = 0; max = 1
            defaultValue = .flag(try c.decode(Bool.self, forKey: .defaultValue))
        case .choice:
            min = 0; max = 0
            defaultValue = .text(try c.decode(String.self, forKey: .defaultValue))
        case .points:
            min = 0; max = 0
            defaultValue = .points(try c.decode([[Double]].self, forKey: .defaultValue))
        }
        step = (try? c.decode(Double.self, forKey: .step)) ?? (kind == .int ? 1 : 1)
        choices = (try? c.decode([ShapeChoice].self, forKey: .choices)) ?? []
        help = (try? c.decode(String.self, forKey: .help)) ?? ""
        when = try? c.decode(ShapeCondition.self, forKey: .when)
        group = (try? c.decode(String.self, forKey: .group)) ?? ""
        minPoints = (try? c.decode(Int.self, forKey: .minPoints)) ?? 0
        maxPoints = (try? c.decode(Int.self, forKey: .maxPoints)) ?? 0
        extent = (try? c.decode(Double.self, forKey: .extent)) ?? 300
        drawing = (try? c.decode(String.self, forKey: .drawing)) ?? ""
    }

    init(name: String, kind: Kind, label: String, unit: String = "mm", min: Double = 0, max: Double = 0, step: Double = 1,
         defaultValue: ShapeValue, choices: [ShapeChoice] = [], help: String = "", when: ShapeCondition? = nil,
         group: String = "", minPoints: Int = 0, maxPoints: Int = 0, extent: Double = 300, drawing: String = "") {
        self.name = name; self.kind = kind; self.label = label; self.unit = unit; self.min = min; self.max = max
        self.step = step; self.defaultValue = defaultValue; self.choices = choices; self.help = help; self.when = when
        self.group = group; self.minPoints = minPoints; self.maxPoints = maxPoints; self.extent = extent; self.drawing = drawing
    }
}

struct ShapeParamGroup: Identifiable, Equatable {
    let title: String
    let params: [ShapeParam]
    var id: String { title }
}

struct ShapeSpec: Decodable, Identifiable, Equatable, Hashable {
    let id: String
    let name: String
    let category: String
    let blurb: String
    let keywords: String
    let params: [ShapeParam]

    static func == (a: ShapeSpec, b: ShapeSpec) -> Bool { a.id == b.id && a.params == b.params }
    func hash(into h: inout Hasher) { h.combine(id) }

    /// The settings in the order the hub gave them, grouped under the hub's own headings ("Size", "Holes", ...). A group
    /// keeps the place of its first setting, so the screen reads the way the hub's author laid it out.
    var groups: [ShapeParamGroup] {
        var order: [String] = []
        var by: [String: [ShapeParam]] = [:]
        for p in params {
            let g = p.group
            if by[g] == nil { order.append(g) }
            by[g, default: []].append(p)
        }
        return order.map { ShapeParamGroup(title: $0, params: by[$0] ?? []) }
    }

    /// Does this shape start from a drawing? Then the picker says so and the settings screen opens the sketch pad.
    var isSketch: Bool { params.contains { $0.kind == .points } }
}

struct ShapeCategory: Decodable, Identifiable, Equatable, Hashable {
    let id: String
    let name: String
    let blurb: String
    /// An SF Symbol name the hub suggests. The app falls back to a cube for one it does not have.
    let symbol: String
    let count: Int
}

struct ShapeCatalogue: Decodable, Equatable {
    /// Changes whenever anything in the catalogue does. It keys the app's cache of thumbnails.
    let version: String
    let units: String
    let categories: [ShapeCategory]
    let shapes: [ShapeSpec]

    func spec(_ id: String) -> ShapeSpec? { shapes.first { $0.id == id } }
    func shapes(in category: String) -> [ShapeSpec] { shapes.filter { $0.category == category } }

    /// Every word the customer types must appear (as the start of a word) in the shape's name, its category, its
    /// keywords or its blurb. Name matches rank first, so typing "gear" puts "Spur gear" above something that merely
    /// mentions a gear. An empty query is everything, in the hub's order.
    func search(_ query: String) -> [ShapeSpec] {
        let terms = query.lowercased().split(whereSeparator: { !$0.isLetter && !$0.isNumber }).map(String.init)
        guard !terms.isEmpty else { return shapes }
        let cats = Dictionary(uniqueKeysWithValues: categories.map { ($0.id, $0.name.lowercased()) })
        func words(_ s: String) -> [String] { s.lowercased().split(whereSeparator: { !$0.isLetter && !$0.isNumber }).map(String.init) }
        var scored: [(ShapeSpec, Int, Int)] = []
        for (i, s) in shapes.enumerated() {
            let name = words(s.name), keys = words(s.keywords), blurb = words(s.blurb), cat = words(cats[s.category] ?? "")
            var total = 0
            var ok = true
            for t in terms {
                if name.contains(where: { $0.hasPrefix(t) }) { total += name.first == t ? 6 : 4 }
                else if keys.contains(where: { $0.hasPrefix(t) }) { total += 3 }
                else if cat.contains(where: { $0.hasPrefix(t) }) { total += 2 }
                else if blurb.contains(where: { $0.hasPrefix(t) }) { total += 1 }
                else { ok = false; break }
            }
            if ok { scored.append((s, total, i)) }
        }
        return scored.sorted { $0.1 != $1.1 ? $0.1 > $1.1 : $0.2 < $1.2 }.map(\.0)
    }
}

// MARK: - The customer's settings for one shape

/// What the customer has chosen for one shape, with the hub's ranges enforced as they choose.
///
/// A number can only be set inside its range: a value outside it is moved to the nearest end and snapped to the
/// setting's step, so the customer cannot ask for something the hub would refuse for being out of range. What it can
/// still refuse is a COMBINATION ("a 20 mm hole leaves no wall"), which only the hub's own rule can judge; the live
/// preview shows that sentence the moment it happens.
struct ShapeDraft: Equatable {
    let spec: ShapeSpec
    private(set) var values: [String: ShapeValue]

    init(spec: ShapeSpec) {
        self.spec = spec
        var v: [String: ShapeValue] = [:]
        for p in spec.params { v[p.name] = p.defaultValue }
        values = v
    }

    /// A draft holding settings that already exist (a step of a design being edited). A value the shape does not have, or of
    /// the wrong kind, is ignored and the setting keeps its default; one outside its range is moved inside it.
    init(spec: ShapeSpec, params: [String: Any]) {
        self.init(spec: spec)
        for p in spec.params {
            guard let v = ShapeValue(json: params[p.name]) else { continue }
            switch (p.kind, v) {
            case (.num, .number(let n)), (.int, .number(let n)): values[p.name] = .number(Self.snap(n, p))
            case (.bool, .flag), (.points, .points): values[p.name] = v
            case (.choice, .text(let t)) where p.choices.contains { $0.value == t }: values[p.name] = v
            default: break
            }
        }
    }

    func value(_ p: ShapeParam) -> ShapeValue { values[p.name] ?? p.defaultValue }
    func number(_ p: ShapeParam) -> Double { value(p).number ?? p.defaultValue.number ?? 0 }
    func flag(_ p: ShapeParam) -> Bool { value(p).flag ?? false }
    func text(_ p: ShapeParam) -> String { value(p).text ?? "" }
    func points(_ p: ShapeParam) -> [[Double]] { value(p).points ?? [] }

    /// Is this setting relevant right now? A setting that only matters when another is switched on is hidden otherwise.
    func isVisible(_ p: ShapeParam) -> Bool {
        guard let w = p.when, let other = spec.params.first(where: { $0.name == w.param }) else { return true }
        return value(other) == w.equals
    }

    func isDefault(_ p: ShapeParam) -> Bool { value(p) == p.defaultValue }
    var isAllDefault: Bool { spec.params.allSatisfy(isDefault) }

    mutating func setNumber(_ p: ShapeParam, _ x: Double) {
        guard p.kind == .num || p.kind == .int else { return }
        values[p.name] = .number(Self.snap(x, p))
    }
    mutating func setFlag(_ p: ShapeParam, _ b: Bool) { if p.kind == .bool { values[p.name] = .flag(b) } }
    mutating func setChoice(_ p: ShapeParam, _ v: String) {
        if p.kind == .choice, p.choices.contains(where: { $0.value == v }) { values[p.name] = .text(v) }
    }
    mutating func setPoints(_ p: ShapeParam, _ pts: [[Double]]) { if p.kind == .points { values[p.name] = .points(pts) } }
    mutating func reset(_ p: ShapeParam) { values[p.name] = p.defaultValue }
    mutating func resetAll() { for p in spec.params { values[p.name] = p.defaultValue } }

    /// Inside the range, and on the step grid measured from the minimum so 0.25 steps stay 0.25 steps. Whole numbers
    /// for a count. A step that would leave a gap before the maximum still lets the maximum itself through.
    static func snap(_ x: Double, _ p: ShapeParam) -> Double {
        guard x.isFinite else { return p.defaultValue.number ?? p.min }
        var v = Swift.min(Swift.max(x, p.min), p.max)
        if p.kind == .int { return v.rounded() }
        if p.step > 0, v < p.max { v = p.min + ((v - p.min) / p.step).rounded() * p.step }
        v = Swift.min(Swift.max(v, p.min), p.max)
        return (v * 1000).rounded() / 1000
    }

    /// The `params` object of a shape step.
    var params: [String: Any] {
        var out: [String: Any] = [:]
        for p in spec.params { out[p.name] = value(p).json }
        return out
    }

    /// The part document that starts a design from this shape.
    func part(name: String) -> [String: Any] {
        ["schema": 1, "name": name,
         "description": "Made in PrinterPilot from the \(spec.name.lowercased()) shape.",
         "ops": [["id": "body", "op": "shape", "kind": spec.id, "params": params] as [String: Any]]]
    }
}

enum ShapeFormat {
    /// "40", "2.5", "0.15": no trailing zeros, and a number that is whole reads whole.
    static func number(_ v: Double) -> String {
        if v == v.rounded() { return String(Int(v)) }
        var s = String(format: "%.3f", v)
        while s.hasSuffix("0") { s.removeLast() }
        return s
    }

    static func withUnit(_ v: Double, _ p: ShapeParam) -> String {
        switch p.unit {
        case "": return number(v)
        case "%": return number(v) + "%"
        case "degrees": return number(v) + "°"
        default: return number(v) + " " + p.unit
        }
    }
}

// MARK: - What the hub sends for pictures

///
/// Lists of `{id, ...}` and never an object keyed by shape id: `HubCoding` rewrites snake_case keys, dictionary keys
/// included, so "spur_gear" would arrive as "spurGear" and the shape would be lost.
struct ShapeThumbnailsPage: Decodable, Equatable {
    struct Thumb: Decodable, Equatable { let id: String; let stl: String }
    struct Failure: Decodable, Equatable { let id: String; let reason: String }

    let version: String
    /// How many shapes have no picture yet, anywhere in the catalogue. While it is above zero the app asks again.
    let pending: Int
    /// A shape the hub could not build, with the hub's reason. Never silently left out.
    let failed: [Failure]
    /// A base64 STL per shape.
    let thumbs: [Thumb]
    /// Pictures that are ready but did not fit in this answer.
    let more: [String]
}

/// A binary STL read for its size, its volume and its triangle count.
///
/// The size and volume of a preview are measured from the mesh the phone was given rather than read from response
/// headers: a request that goes through the relay carries a body and a content type and nothing else, so a header would
/// be there at home and missing away from it.
struct STLStats: Equatable {
    let triangles: Int
    /// Smallest and largest corner, in millimetres.
    let min: [Double]
    let max: [Double]
    let volumeMm3: Double

    var size: [Double] { zip(max, min).map { $0 - $1 } }

    init?(binary data: Data) {
        guard data.count >= 84 else { return nil }
        let n = Int(data.withUnsafeBytes { $0.loadUnaligned(fromByteOffset: 80, as: UInt32.self) }.littleEndian)
        guard n > 0, data.count == 84 + 50 * n else { return nil }
        var lo = [Double](repeating: .infinity, count: 3), hi = [Double](repeating: -.infinity, count: 3)
        var vol = 0.0
        data.withUnsafeBytes { raw in
            func f(_ off: Int) -> Double { Double(Float(bitPattern: raw.loadUnaligned(fromByteOffset: off, as: UInt32.self).littleEndian)) }
            for t in 0..<n {
                let base = 84 + 50 * t + 12                       // skip the 12-byte normal
                var v: [[Double]] = []
                for k in 0..<3 {
                    let p = [f(base + 12 * k), f(base + 12 * k + 4), f(base + 12 * k + 8)]
                    for a in 0..<3 { lo[a] = Swift.min(lo[a], p[a]); hi[a] = Swift.max(hi[a], p[a]) }
                    v.append(p)
                }
                // signed volume of the tetrahedron from the origin to this triangle
                vol += (v[0][0] * (v[1][1] * v[2][2] - v[1][2] * v[2][1])
                        - v[0][1] * (v[1][0] * v[2][2] - v[1][2] * v[2][0])
                        + v[0][2] * (v[1][0] * v[2][1] - v[1][1] * v[2][0])) / 6
            }
        }
        triangles = n; min = lo; max = hi; volumeMm3 = abs(vol)
    }
}

struct ShapePreview: Equatable {
    let stl: Data
    let stats: STLStats

    /// nil when the bytes are not a binary STL: a preview that cannot be read is a failure, not a blank picture.
    init?(stl: Data) {
        guard let s = STLStats(binary: stl) else { return nil }
        self.stl = stl; stats = s
    }

    /// Width, depth, height in millimetres.
    var sizeMm: [Double] { stats.size }
    var volumeCm3: Double { stats.volumeMm3 / 1000 }
    var sizeText: String { sizeMm.map(ShapeFormat.number).joined(separator: " × ") + " mm" }
}
