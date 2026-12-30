import Foundation

/// The design language, as the hub publishes it (`GET /v1/cad/vocabulary`), and the other CAD answers the step editor needs.
///
/// THE APP KNOWS NO OPERATION BY NAME. The list of things you can add to a design, every field of each, each field's
/// label, unit, range, default and choices, all arrive from the Mac. An operation added there tomorrow appears in the
/// add-step picker with no change to the app. `CadVocabularyTests` decodes the hub's real vocabulary (a fixture written
/// from `cad_schema.vocabulary()` itself), so a drift in the contract fails a test, not a customer.

/// A piece of JSON that keeps its shape. A step is a document the hub validates, and its fields differ per operation, so
/// the app holds it as the hub wrote it instead of owning a second copy of the schema.
enum CadValue: Equatable {
    case null
    case bool(Bool)
    case number(Double)
    case string(String)
    case array([CadValue])
    case object([String: CadValue])

    var number: Double? { if case .number(let n) = self { return n } else { return nil } }
    var bool: Bool? { if case .bool(let b) = self { return b } else { return nil } }
    var string: String? { if case .string(let s) = self { return s } else { return nil } }
    var array: [CadValue]? { if case .array(let a) = self { return a } else { return nil } }
    var object: [String: CadValue]? { if case .object(let o) = self { return o } else { return nil } }

    /// What goes into the JSON sent to the hub. Whole numbers go as whole numbers: "5", not "5.0".
    var json: Any {
        switch self {
        case .null: return NSNull()
        case .bool(let b): return b
        case .number(let n): return n == n.rounded() && abs(n) < 1e9 ? NSNumber(value: Int(n)) : NSNumber(value: n)
        case .string(let s): return s
        case .array(let a): return a.map(\.json)
        case .object(let o): return o.mapValues(\.json)
        }
    }

    /// From `JSONSerialization` output.
    init(json value: Any?) {
        switch value {
        case let n as NSNumber where CFGetTypeID(n) == CFBooleanGetTypeID(): self = .bool(n.boolValue)
        case let n as NSNumber: self = .number(n.doubleValue)
        case let s as String: self = .string(s)
        case let a as [Any]: self = .array(a.map { CadValue(json: $0) })
        case let o as [String: Any]: self = .object(o.mapValues { CadValue(json: $0) })
        default: self = .null
        }
    }

    // MARK: Decoding through `HubCoding`

    private struct Key: CodingKey {
        var stringValue: String
        var intValue: Int? { nil }
        init?(stringValue: String) { self.stringValue = stringValue }
        init?(intValue: Int) { return nil }
    }

    /// `HubCoding` decodes with `.convertFromSnakeCase`, which also rewrites the keys of a free-form object: the hub's
    /// `rotate_z` arrives as `rotateZ`. A step must go back to the hub with its own spelling, so it is put back here.
    /// (A key the hub wrote in camelCase would be altered by this, and the hub has none.)
    static func snake(_ s: String) -> String {
        var out = ""
        for ch in s { if ch.isUppercase { out += "_" + ch.lowercased() } else { out.append(ch) } }
        return out
    }

    /// Decode any JSON value, restoring snake_case keys.
    struct Restored: Decodable {
        let value: CadValue
        init(from d: Decoder) throws {
            if let c = try? d.container(keyedBy: Key.self) {
                var o: [String: CadValue] = [:]
                for k in c.allKeys { o[CadValue.snake(k.stringValue)] = try c.decode(Restored.self, forKey: k).value }
                value = .object(o); return
            }
            if var u = try? d.unkeyedContainer() {
                var a: [CadValue] = []
                while !u.isAtEnd { a.append(try u.decode(Restored.self).value) }
                value = .array(a); return
            }
            let s = try d.singleValueContainer()
            if s.decodeNil() { value = .null }
            else if let b = try? s.decode(Bool.self) { value = .bool(b) }
            else if let n = try? s.decode(Double.self) { value = .number(n) }
            else { value = .string(try s.decode(String.self)) }
        }
    }
}

// MARK: - The vocabulary

struct CadFieldSpec: Equatable, Identifiable {
    enum Kind: Equatable {
        case num, int, bool, choice, text, vec2, vec3, profile, params, asset
        /// The model a design STARTS FROM (hub): the fingerprint of a Library file the hub copied into the design. Never
        /// edited here: the step shows "Start from <name>", and only its place and size can be changed.
        case model
        /// A constrained drawing (hub): points, lines, arcs and circles held by rules and measurements, solved on the hub. The
        /// field publishes what can be drawn and every rule (`CadSketchSpec`), so the editor is built from that.
        case sketch
        /// A kind a newer hub has and this app does not. The step still lists it, and says so, rather than hiding the field.
        case other(String)

        init(_ raw: String) {
            switch raw {
            case "num": self = .num
            case "int": self = .int
            case "bool": self = .bool
            case "choice": self = .choice
            case "text": self = .text
            case "vec2": self = .vec2
            case "vec3": self = .vec3
            case "profile": self = .profile
            case "params": self = .params
            case "asset": self = .asset
            case "model": self = .model
            case "sketch": self = .sketch
            default: self = .other(raw)
            }
        }
    }

    let name: String
    /// Plain English as the hub wrote it, lower case: "wall thickness".
    let label: String
    let kind: Kind
    let required: Bool
    /// "mm", "degrees", or empty.
    let unit: String
    let min: Double?
    let max: Double?
    let choices: [String]
    let defaultValue: CadValue?
    /// For an outline (`profile`) field: the kinds of outline the hub takes, with the limits and numbers of each. Empty from a
    /// hub that does not publish them.
    var profiles: [CadProfileSpec] = []
    /// For a `sketch` field: what can be drawn and every rule, as the hub publishes them. nil from a hub that does not (then the
    /// field is shown as needing a newer PrinterPilot, and kept as it is).
    var sketch: CadSketchSpec? = nil

    var id: String { name }

    /// How many numbers a vector holds.
    var arity: Int { kind == .vec3 ? 3 : (kind == .vec2 ? 2 : 1) }

    /// A number moved inside the hub's range (whole for a count). This only keeps a slider or a typed number from leaving
    /// the range the hub published; whether a COMBINATION is allowed is the hub's to say when the part is built.
    func clamp(_ x: Double) -> Double {
        guard x.isFinite else { return defaultNumber ?? min ?? 0 }
        var v = x
        if let lo = min { v = Swift.max(v, lo) }
        if let hi = max { v = Swift.min(v, hi) }
        if kind == .int { v = v.rounded() }
        return (v * 1000).rounded() / 1000
    }

    var defaultNumber: Double? { defaultValue?.number }
}

/// One kind of outline, as the hub describes it: its words, and EITHER the limits of a free-form list of corner points OR the
/// numbers it is made of, each with its own range.
struct CadProfileSpec: Equatable, Identifiable {
    let kind: String
    /// "a list of corner points", "a rounded rectangle"
    let what: String
    let minPoints: Int?
    let maxPoints: Int?
    /// How far a corner point may be from the middle, in millimetres.
    let extent: Double?
    let fields: [CadFieldSpec]
    var id: String { kind }
}

struct CadOpSpec: Equatable, Identifiable {
    let id: String
    /// "a box", "rounded edges": the hub's own words for what this step is.
    let what: String
    let fields: [CadFieldSpec]
    /// The step a design STARTS FROM A MODEL with (the hub's `starts_from_model`). It is made by "Change this model", never from
    /// the add-step list, it can only be first, and it cannot be deleted or duplicated here.
    var startsFromModel = false
    /// The kinds of step the hub will not do after this one (rounding, bevelling, hollowing after a model): left out of the
    /// add-step list, so it never offers what the hub refuses.
    var notAfter: [String] = []
    /// May only be the FIRST step (the hub's `first_only`): never offered once a design has steps.
    var firstOnly = false
    /// Is the WHOLE design when used (the hub's `only_step`, the multicolour logo): never offered beside other steps, and a
    /// design that has it is offered nothing more.
    var onlyStep = false

    func field(_ name: String) -> CadFieldSpec? { fields.first { $0.name == name } }
    /// This step can take material away as well as add it: it has the hub's `add` / `cut` choice.
    var hasMode: Bool { field("mode")?.choices.contains("cut") == true }
}

struct CadVocabularyDoc: Equatable {
    let schema: Int
    let maxSteps: Int
    /// The hub's own statement of its conventions, shown to the customer as written.
    let conventions: [(key: String, text: String)]
    /// In the order the hub lists them.
    let ops: [CadOpSpec]
    /// Named numbers and formulas (hub). nil from a hub that has none: the Variables card and every link chip hide.
    var variables: CadVariablesSpec? = nil

    static func == (a: CadVocabularyDoc, b: CadVocabularyDoc) -> Bool {
        a.schema == b.schema && a.maxSteps == b.maxSteps && a.ops == b.ops && a.variables == b.variables
            && a.conventions.map(\.text) == b.conventions.map(\.text)
    }

    func op(_ id: String) -> CadOpSpec? { ops.first { $0.id == id } }

    /// What the add-step list offers for a design whose steps are `steps`: every operation except the one that starts from a
    /// model (only "Change this model" makes that), and, after such a start, none the hub says cannot follow it.
    ///
    /// The vocabulary's `only_step` and `first_only` are honoured too (hub): a logo is the whole design, so it is never in this
    /// list (beside other steps the hub refuses it, and on a blank design its picture has nowhere to go until a design exists),
    /// and a design that IS a logo is offered nothing more. A logo starts from Make's "Logo from a picture", which makes the
    /// design, stores the picture with it and then sets the logo step. A `first_only` step is offered only first.
    func addable(after steps: [CadStep]) -> [CadOpSpec] {
        if steps.contains(where: { op($0.op)?.onlyStep == true }) { return [] }
        let start = steps.first.flatMap { op($0.op) }.flatMap { $0.startsFromModel ? $0 : nil }
        return ops.filter { o in
            !o.startsFromModel && !(start?.notAfter.contains(o.id) ?? false)
                && !o.onlyStep && !(o.firstOnly && !steps.isEmpty)
        }
    }

    /// The hub's axes sentence ("X is left to right, Y is front to back, Z is up"), if it gave one.
    var axesText: String? { conventions.first { $0.key == "axes" }?.text }

    enum ParseError: Error, Equatable { case notAVocabulary }

    /// Parsed by hand, not through `HubCoding`: the steps are an object KEYED BY OPERATION, and the snake_case rewrite would
    /// turn `emboss_text` into `embossText` and lose the hub's order. Plain JSON, with the key order read from the text.
    static func parse(_ data: Data) throws -> CadVocabularyDoc {
        guard let root = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              let steps = root["steps"] as? [String: Any], !steps.isEmpty else { throw ParseError.notAVocabulary }
        let order = JSONKeyOrder.keys(in: data, at: ["steps"])
        let ids = order.filter { steps[$0] != nil } + steps.keys.filter { !order.contains($0) }.sorted()
        let ops: [CadOpSpec] = ids.compactMap { id in
            guard let o = steps[id] as? [String: Any] else { return nil }
            let fields = (o["fields"] as? [[String: Any]] ?? []).compactMap(field)
            return CadOpSpec(id: id, what: o["what"] as? String ?? id, fields: fields,
                             startsFromModel: o["starts_from_model"] as? Bool ?? false, notAfter: o["not_after"] as? [String] ?? [],
                             firstOnly: o["first_only"] as? Bool ?? false, onlyStep: o["only_step"] as? Bool ?? false)
        }
        let conv = (root["conventions"] as? [String: Any]) ?? [:]
        let convOrder = JSONKeyOrder.keys(in: data, at: ["conventions"])
        let convKeys = convOrder.filter { conv[$0] != nil } + conv.keys.filter { !convOrder.contains($0) }.sorted()
        return CadVocabularyDoc(schema: root["schema"] as? Int ?? 1, maxSteps: root["max_steps"] as? Int ?? 60,
                                conventions: convKeys.compactMap { k in (conv[k] as? String).map { (k, $0) } }, ops: ops,
                                variables: (root["variables"] as? [String: Any]).map(CadVariablesSpec.init(json:)))
    }

    private static func field(_ f: [String: Any]) -> CadFieldSpec? {
        guard let name = f["name"] as? String, let kind = f["kind"] as? String else { return nil }
        let d: CadValue? = f["default"].map { CadValue(json: $0) }
        let profiles: [CadProfileSpec] = (f["profiles"] as? [[String: Any]] ?? []).compactMap { p in
            guard let k = p["kind"] as? String else { return nil }
            let pts = p["points"] as? [String: Any]
            return CadProfileSpec(kind: k, what: p["what"] as? String ?? k, minPoints: (pts?["min"] as? NSNumber)?.intValue,
                                  maxPoints: (pts?["max"] as? NSNumber)?.intValue, extent: (pts?["extent"] as? NSNumber)?.doubleValue,
                                  fields: (p["fields"] as? [[String: Any]] ?? []).compactMap(field))
        }
        return CadFieldSpec(name: name, label: f["what"] as? String ?? name, kind: .init(kind),
                            required: f["required"] as? Bool ?? false, unit: f["unit"] as? String ?? "",
                            min: (f["min"] as? NSNumber)?.doubleValue, max: (f["max"] as? NSNumber)?.doubleValue,
                            choices: f["choices"] as? [String] ?? [], defaultValue: d, profiles: profiles,
                            sketch: (f["sketch"] as? [String: Any]).flatMap(CadSketchSpec.init(json:)))
    }
}

/// The order of an object's keys as they appear in the JSON TEXT, which a dictionary does not keep. Only used to put the
/// operations in the order the hub lists them. Any malformed input gives `[]`, and the caller falls back to sorting.
enum JSONKeyOrder {
    static func keys(in data: Data, at path: [String]) -> [String] {
        var p = KeyScanner(bytes: [UInt8](data))
        return p.keys(at: path) ?? []
    }

    private struct KeyScanner {
        let bytes: [UInt8]
        var i = 0
        init(bytes: [UInt8]) { self.bytes = bytes }

        mutating func ws() { while i < bytes.count, [0x20, 0x0A, 0x0D, 0x09].contains(bytes[i]) { i += 1 } }

        mutating func string() -> String? {
            guard i < bytes.count, bytes[i] == 0x22 else { return nil }
            let start = i; i += 1
            while i < bytes.count {
                if bytes[i] == 0x5C { i += 2; continue }
                if bytes[i] == 0x22 { i += 1; break }
                i += 1
            }
            guard i <= bytes.count else { return nil }
            let slice = Data(bytes[start..<i])
            return (try? JSONSerialization.jsonObject(with: slice, options: .fragmentsAllowed)) as? String
        }

        mutating func skipValue() -> Bool {
            ws()
            guard i < bytes.count else { return false }
            switch bytes[i] {
            case 0x22: return string() != nil
            case 0x7B, 0x5B:
                let open = bytes[i], close: UInt8 = open == 0x7B ? 0x7D : 0x5D
                i += 1; ws()
                if i < bytes.count, bytes[i] == close { i += 1; return true }
                while i < bytes.count {
                    if open == 0x7B { guard string() != nil else { return false }; ws(); guard i < bytes.count, bytes[i] == 0x3A else { return false }; i += 1 }
                    guard skipValue() else { return false }
                    ws()
                    guard i < bytes.count else { return false }
                    if bytes[i] == 0x2C { i += 1; ws(); continue }
                    if bytes[i] == close { i += 1; return true }
                    return false
                }
                return false
            default:
                while i < bytes.count, ![0x2C, 0x7D, 0x5D, 0x20, 0x0A, 0x0D, 0x09].contains(bytes[i]) { i += 1 }
                return true
            }
        }

        /// The keys of the object found by following `path` from the top, in text order.
        mutating func keys(at path: [String]) -> [String]? {
            ws()
            guard i < bytes.count, bytes[i] == 0x7B else { return nil }
            i += 1; ws()
            var found: [String] = []
            if i < bytes.count, bytes[i] == 0x7D { return path.isEmpty ? [] : nil }
            while i < bytes.count {
                guard let key = string() else { return nil }
                ws(); guard i < bytes.count, bytes[i] == 0x3A else { return nil }; i += 1
                if let head = path.first, key == head {
                    return keys(at: Array(path.dropFirst()))
                }
                found.append(key)
                guard skipValue() else { return nil }
                ws(); guard i < bytes.count else { return nil }
                if bytes[i] == 0x2C { i += 1; ws(); continue }
                break
            }
            return path.isEmpty ? found : nil
        }
    }
}

// MARK: - One design, its versions

/// One version in a design's history. `GET /v1/cad/designs/{id}`.
struct CadVersion: Decodable, Equatable, Identifiable {
    let id: String
    let seq: Int?
    let parent: String?
    let createdAt: String?
    /// `customer`, `generator` or `ai`.
    let source: String?
    /// What was done, in the hub's words ("Added a box.").
    let intent: String?
    let name: String?
    let sizeMm: [Double]?
    let volumeMm3: Double?
    let ok: Bool?
    /// Why this version could not be built, in the hub's words.
    let problem: String?

    // camelCase on purpose: HubCoding converts the hub's snake_case keys before matching.
    enum CodingKeys: String, CodingKey { case id, seq, parent, createdAt, source, intent, name, sizeMm, volumeMm3, ok, problem }

    var sizeText: String? {
        guard let d = sizeMm, d.count == 3 else { return nil }
        return d.map { ShapeFormat.number(($0 * 10).rounded() / 10) }.joined(separator: " × ") + " mm"
    }
}

struct CadDesignDetail: Decodable, Equatable {
    let id: String
    let name: String?
    let head: String?
    /// The hub's note when the newest version is not the one it would open.
    let headNote: String?
    let revisions: [CadVersion]
    enum CodingKeys: String, CodingKey { case id, name, head, headNote, revisions }
}

/// A picture uploaded to a design, for an `emboss_image` step. `POST /v1/cad/designs/{id}/assets`.
struct CadAsset: Decodable, Equatable {
    let asset: String
    let kind: String
    let bytes: Int
}

/// The print-time job (`POST .../print-time`, then `GET /v1/cad/jobs/{id}`).
struct CadJobInfo: Decodable, Equatable {
    struct Time: Decodable, Equatable {
        let status: String
        let seconds: Double?
        let hours: Double?
        /// The hub's sentence, which says what it measured or why it could not.
        let sentence: String
    }
    struct Item: Decodable, Equatable {
        let label: String?
        let revision: String?
        let printTime: Time?
        enum CodingKeys: String, CodingKey { case label, revision, printTime }
    }
    let jobId: String
    let kind: String?
    /// `queued`, `running`, `done` or `failed`.
    let state: String
    let message: String?
    let items: [Item]
    enum CodingKeys: String, CodingKey { case jobId, kind, state, message, items }

    var finished: Bool { state == "done" || state == "failed" }
}

/// One edit to an existing design, in the hub's own change vocabulary (`POST .../revisions` with `change`).
enum CadChange: Equatable {
    case add(ops: [[String: CadValue]])
    case set(values: [String: CadValue])
    case remove(ids: [String])
    /// THE WHOLE STEP LIST, as the editor now has it (hub, plan E2): a step inserted in the middle, steps reordered, a step's
    /// kind changed, several kinds of change at once. Still a new VERSION of the same design, never a new design. `name`
    /// renames the part when it differs from the last version's.
    case replace(ops: [[String: CadValue]], name: String?, variables: [CadValue]? = nil, links: [String: String]? = nil)

    var json: [String: Any] {
        switch self {
        case .add(let ops): return ["type": "add", "ops": ops.map { CadValue.object($0).json }]
        case .set(let v): return ["type": "set", "values": v.mapValues(\.json)]
        case .remove(let ids): return ["type": "remove", "ids": ids]
        case .replace(let ops, let name, let variables, let links):
            var o: [String: Any] = ["type": "replace", "ops": ops.map { CadValue.object($0).json }]
            if let name { o["name"] = name }
            // Left out, the hub keeps what the design had; sent (even empty), it is the design's whole set from now on.
            if let variables { o["variables"] = variables.map(\.json) }
            if let links { o["links"] = links }
            return o
        }
    }
}

/// The hub refusing to PREVIEW a step list (`POST /v1/cad/preview` with `part`): its own sentence, and which step it was about.
///
/// The hub says which step in one of two ways: `{reason, step}` when a step could not be built (the step's id), or
/// `{reason, problems: [{path: "ops[i].field", reason}]}` when a step failed its checks (the step's place in the list). Both are
/// turned into the step's ID here, against the list that was sent, so the screen can mark the row without knowing the wire.
struct CadPreviewRefusal: Error, Equatable {
    var message: String
    /// The id of the step the hub named, or nil when it named none (a refusal about the whole part).
    var step: String?
    /// A part with variables is refused WITH them, each carrying the hub's sentence about it in `problem`.
    var variables: [CadVariable] = []

    /// nil when `data` is not a refusal body at all.
    static func parse(_ data: Data, sentIDs: [String]) -> CadPreviewRefusal? {
        guard let o = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { return nil }
        let problems = o["problems"] as? [[String: Any]] ?? []
        let reason = (o["reason"] as? String) ?? (problems.first?["reason"] as? String) ?? ""
        guard !reason.isEmpty else { return nil }
        let vars = CadVariable.list(o["variables"])
        if let s = o["step"] as? String, !s.isEmpty { return CadPreviewRefusal(message: reason, step: s, variables: vars) }
        for p in problems {
            if let path = p["path"] as? String, let i = index(inPath: path), sentIDs.indices.contains(i) {
                return CadPreviewRefusal(message: reason, step: sentIDs[i], variables: vars)
            }
        }
        return CadPreviewRefusal(message: reason, step: nil, variables: vars)
    }

    /// `ops[3].size` -> 3. Anything else -> nil.
    static func index(inPath path: String) -> Int? {
        guard path.hasPrefix("ops["), let close = path.firstIndex(of: "]") else { return nil }
        return Int(path[path.index(path.startIndex, offsetBy: 4)..<close])
    }
}
