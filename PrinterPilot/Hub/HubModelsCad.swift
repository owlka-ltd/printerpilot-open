import Foundation

/// Designs made on the Mac, in the app's words.
///
/// The hub builds real geometry with a pinned kernel and answers `/v1/cad/*`. Until now the app had no way to
/// see any of it, which is why the user's list of what is missing started with "no cad" even though the engine
/// was there: a feature nobody can reach has not shipped.

struct CadDesignSummary: Decodable, Identifiable, Equatable {
    let id: String
    let name: String
    let createdAt: Date?
    /// The newest revision. A design always has at least one; the hub deletes a design that fails to
    /// build its first revision rather than leaving an empty one.
    let head: String
    let revisions: Int

    // NO RAW KEY FOR `createdAt`. `HubCoding.makeDecoder` already applies `.convertFromSnakeCase`,
    // which rewrites the wire's `created_at` to `createdAt` BEFORE CodingKeys matching -- so
    // spelling the snake_case name here meant it could never match, and the decode is a `try?`,
    // so every design silently had no date. Same mechanism that made `cadIsAvailable()` always
    // answer "no engine". Converted twice is converted wrong.
    enum CodingKeys: String, CodingKey { case id, name, head, revisions, createdAt }

    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decode(String.self, forKey: .name)
        head = try c.decode(String.self, forKey: .head)
        revisions = (try? c.decode(Int.self, forKey: .revisions)) ?? 1
        createdAt = (try? c.decode(String.self, forKey: .createdAt)).flatMap(ISO8601DateFormatter().date(from:))
    }

    init(id: String, name: String, createdAt: Date? = nil, head: String = "r1", revisions: Int = 1) {
        self.id = id; self.name = name; self.createdAt = createdAt; self.head = head; self.revisions = revisions
    }
}

/// One of the hub's checks on a built shape, already written as a sentence a customer can read. The app
/// does not compose its own wording from the status: the hub knows WHY something failed and the app
/// does not, so inventing a sentence here would be the app claiming knowledge it has not got.
struct CadCheck: Decodable, Equatable, Identifiable {
    let check: String
    let status: String
    let sentence: String

    var id: String { check }
    var passed: Bool { status == "pass" }
    /// "I could not tell", which is a different thing from a failure and must not be shown as one.
    var unknown: Bool { status != "pass" && status != "fail" }
}

struct CadRevision: Decodable, Equatable {
    let design: String
    let revision: String
    let name: String
    /// Width, depth, height in millimetres.
    let dimensionsMm: [Double]?
    let volumeCm3: Double?
    /// The hub's own summary of whether this is ready to print, in plain English.
    let summary: String?
    let ready: Bool
    let checks: [CadCheck]
    /// When the whole design is ONE catalogue shape (what the picker builds), which shape and with which settings. The
    /// result screen draws it from these, so a built design is seen as a model and not only described. nil for anything else.
    let shapeKind: String?
    let shapeParams: [String: ShapeValue]
    /// `customer`, `generator` or `ai`: who made this version. An AI version is marked as one, with what it chose.
    let source: String?
    /// The words this version was made from ("a hook that holds a broom handle"), as the customer gave them.
    let intent: String?
    /// The version this one was made from, which is untouched. What "undo" goes back to.
    let previous: String?
    /// What the AI chose or changed in this version, if it did. Computed by the hub from the part, not from the AI's own account.
    let ai: AskedDesignInfo?
    /// The whole part as the hub holds it (`{"schema", "name", "ops": [...]}`), with the hub's own key spelling. This is what the
    /// step editor opens, so a design can be edited step by step whatever made it. nil when the hub did not send one.
    ///
    /// READ RAW (`CadRevision.decode(_:)`): decoded through `HubCoding` its object KEYS go through the snake-case conversion,
    /// which cannot be undone for every key -- a link `box_2.size.0` came back as `box2.size.0` and a sketch point `P1` as
    /// `_p1`. The transports overwrite it from the reply's own bytes.
    var partDocument: CadValue?
    /// The design's named numbers as the hub worked them out (hub): each one's value, its formula, and the hub's sentence
    /// when it could not be worked out. `[]` from a design without any, and from an older hub.
    var variables: [CadVariable] = []
    /// The file formats the hub can export this version in ("stl", "3mf", "step", "glb"), from its `files` list.
    let exportFormats: [String]
    /// What the hub says the customer should know about this build, in its own words (a 3MF's colours not kept when a design
    /// starts from it, its parts joined). Empty for most. Shown as it came.
    var notes: [String] = []

    // These keys are camelCase on purpose, even though the hub sends snake_case. `HubCoding.makeDecoder` uses
    // `.convertFromSnakeCase`, which rewrites "dimensions_mm" to "dimensionsMm" BEFORE it looks for a matching CodingKey, so a
    // key declared with the raw value "dimensions_mm" can never match, and `try?` hides the failure. Do not "fix" these.
    enum CodingKeys: String, CodingKey {
        // NO RAW SNAKE_CASE HERE EITHER. Third instance of the same bug, found by a reviewer after
        // the first two were fixed and I had already written that this one was done. The hub sends
        // `dimensions_mm` and `volume_cm3` (cad/service.py), `HubCoding` converts them before
        // matching, and both are read with `try?` -- so every built design silently had no size and
        // no volume, on every transport.
        //
        // `source`, `intent`, `previous` and `ai` came with the ask layer: who made this revision,
        // what was asked for, what it replaced, and the AI's own account of it. Resolving this
        // file's merge by taking one side dropped them while KEEPING the lines that decode them,
        // so the build failed. Both sides' keys belong here.
        case design, revision, name, ready, summary, checks, dimensionsMm, volumeCm3, part
        case source, intent, previous, ai, files, notes, variables
    }

    private struct Part: Decodable {
        struct Op: Decodable {
            let op: String?
            let kind: String?
            let params: [String: Scalar]?
        }
        struct Scalar: Decodable {
            let value: ShapeValue
            init(from d: Decoder) throws {
                let c = try d.singleValueContainer()
                if let b = try? c.decode(Bool.self) { value = .flag(b) }
                else if let n = try? c.decode(Double.self) { value = .number(n) }
                else if let s = try? c.decode(String.self) { value = .text(s) }
                else { value = .points(try c.decode([[Double]].self)) }
            }
        }
        let ops: [Op]
    }

    /// The decoder has already turned "corner_radius" into "cornerRadius" in the dictionary's keys; put them back.
    private static func snake(_ s: String) -> String {
        var out = ""
        for ch in s { if ch.isUppercase { out += "_" + ch.lowercased() } else { out.append(ch) } }
        return out
    }

    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        design = try c.decode(String.self, forKey: .design)
        revision = try c.decode(String.self, forKey: .revision)
        name = (try? c.decode(String.self, forKey: .name)) ?? "Design"
        dimensionsMm = try? c.decode([Double].self, forKey: .dimensionsMm)
        volumeCm3 = try? c.decode(Double.self, forKey: .volumeCm3)
        summary = try? c.decode(String.self, forKey: .summary)
        ready = (try? c.decode(Bool.self, forKey: .ready)) ?? false
        checks = (try? c.decode([CadCheck].self, forKey: .checks)) ?? []
        let ops = (try? c.decode(Part.self, forKey: .part))?.ops ?? []
        if ops.count == 1, ops[0].op == "shape", let kind = ops[0].kind {
            shapeKind = kind
            shapeParams = Dictionary(uniqueKeysWithValues: (ops[0].params ?? [:]).map { (Self.snake($0.key), $0.value.value) })
        } else { shapeKind = nil; shapeParams = [:] }
        source = try? c.decode(String.self, forKey: .source)
        intent = try? c.decode(String.self, forKey: .intent)
        previous = try? c.decode(String.self, forKey: .previous)
        ai = try? c.decode(AskedDesignInfo.self, forKey: .ai)
        partDocument = (try? c.decode(CadValue.Restored.self, forKey: .part))?.value
        exportFormats = ((try? c.decode([String: String].self, forKey: .files)) ?? [:]).keys.sorted()
        notes = (try? c.decode([String].self, forKey: .notes)) ?? []
        variables = (try? c.decode([CadVariable].self, forKey: .variables)) ?? []
    }

    /// THE ONE WAY a transport reads a revision: decoded as usual, then the part document taken again from the reply's own bytes
    /// so its keys (step ids in links, sketch point ids) are exactly the hub's.
    static func decode(_ data: Data) throws -> CadRevision {
        var r = try HubCoding.makeDecoder().decode(CadRevision.self, from: data)
        if let o = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any], let part = o["part"] {
            r.partDocument = CadValue(json: part)
        }
        return r
    }

    init(design: String, revision: String, name: String, dimensionsMm: [Double]? = nil,
         volumeCm3: Double? = nil, summary: String? = nil, ready: Bool = false, checks: [CadCheck] = []) {
        self.design = design; self.revision = revision; self.name = name
        self.dimensionsMm = dimensionsMm; self.volumeCm3 = volumeCm3
        self.summary = summary; self.ready = ready; self.checks = checks
        shapeKind = nil; shapeParams = [:]
        source = nil; intent = nil; previous = nil; ai = nil
        partDocument = nil; exportFormats = []
    }

    /// "40 x 40 x 20 mm", or nil when the hub did not say. Whole millimetres unless the number needs
    /// more: a tray that is 40 mm wide should not read "40.0".
    var sizeText: String? {
        guard let d = dimensionsMm, d.count == 3 else { return nil }
        let parts = d.map { v -> String in
            v == v.rounded() ? String(Int(v)) : String(format: "%.1f", v)
        }
        return parts.joined(separator: " × ") + " mm"
    }
}

/// Just enough of `/v1/cad/vocabulary` to tell whether the Mac can design at all. The full vocabulary
/// is large and the app does not need it: the question being asked is "is the engine there", and the
/// answer is whether this decodes.
struct CadVocabulary: Decodable, Equatable {
    let schema: Int
    let maxSteps: Int
    // No CodingKeys: `HubCoding` decodes with `.convertFromSnakeCase`, so the hub's `max_steps` already arrives as
    // `maxSteps`. An explicit `"max_steps"` raw value never matches, which made `cadIsAvailable()` false against a
    // REAL hub on every transport, so the design screens stayed dark with a working engine installed.
    enum CodingKeys: String, CodingKey { case schema, maxSteps }
}
