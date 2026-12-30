import Foundation

/// The wire shapes of `POST /v1/cad/mesh` (hub `cad/meshwork.py` `MeshWork.combine`, route `server.py cad_mesh_combine`): cut into,
/// or add onto, a model the customer has as a mesh. The result is a NEW Library model; the original is never touched.
///
/// Decoded with `HubCoding` (snake_case keys), so the property names are the camelCase of the hub's keys.

/// What the hub measured on the finished model. EVERY field optional: the hub sends only the ones it has (`measured` is built from
/// whichever of the five keys the child reported), and the screen draws only those.
struct MeshMeasured: Decodable, Equatable, Sendable {
    var sizeMm: [Double]?
    var volumeMm3: Double?
    var volumeChangeMm3: Double?
    var pieces: Int?
    var triangles: Int?

    private enum Keys: String, CodingKey { case sizeMm, volumeMm3, volumeChangeMm3, pieces, triangles }
    init(sizeMm: [Double]? = nil, volumeMm3: Double? = nil, volumeChangeMm3: Double? = nil, pieces: Int? = nil, triangles: Int? = nil) {
        self.sizeMm = sizeMm; self.volumeMm3 = volumeMm3; self.volumeChangeMm3 = volumeChangeMm3
        self.pieces = pieces; self.triangles = triangles
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self)
        sizeMm = try? c.decodeIfPresent([Double].self, forKey: .sizeMm)
        volumeMm3 = try? c.decodeIfPresent(Double.self, forKey: .volumeMm3)
        volumeChangeMm3 = try? c.decodeIfPresent(Double.self, forKey: .volumeChangeMm3)
        pieces = try? c.decodeIfPresent(Int.self, forKey: .pieces)
        triangles = try? c.decodeIfPresent(Int.self, forKey: .triangles)
    }
}

/// `POST /v1/cad/mesh` (201). `model` is the NEW Library entry. `meshNote` is the hub's own words about what a mesh is.
struct MeshCombineResult: Decodable, Equatable, Sendable {
    var model: ModelSavedItem?
    var summary: String?
    var notes: [String]
    var editable: Bool?
    var kind: String?
    var meshNote: String?
    var measured: MeshMeasured?

    private enum Keys: String, CodingKey { case model, summary, notes, editable, kind, meshNote, measured }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self)
        model = try? c.decodeIfPresent(ModelSavedItem.self, forKey: .model)
        summary = try? c.decodeIfPresent(String.self, forKey: .summary)
        notes = (try? c.decodeIfPresent([String].self, forKey: .notes)) ?? []
        editable = try? c.decodeIfPresent(Bool.self, forKey: .editable)
        kind = try? c.decodeIfPresent(String.self, forKey: .kind)
        meshNote = try? c.decodeIfPresent(String.self, forKey: .meshNote)
        measured = try? c.decodeIfPresent(MeshMeasured.self, forKey: .measured)
    }
    init(model: ModelSavedItem?, summary: String? = nil, notes: [String] = [], editable: Bool? = false, kind: String? = "mesh",
         meshNote: String? = nil, measured: MeshMeasured? = nil) {
        self.model = model; self.summary = summary; self.notes = notes; self.editable = editable; self.kind = kind
        self.meshNote = meshNote; self.measured = measured
    }
}

/// The tool: a shape the hub builds from sizes, or another Library model.
enum MeshTool: Equatable, Sendable {
    /// `shape` is box, cylinder or sphere. Only the sizes that shape uses are non-nil. `through` and `axis` apply to box and
    /// cylinder (a sphere has neither); `through` omits the height, the hub making the tool as long as the model plus a margin.
    case shape(shape: String, diameterMm: Double?, widthMm: Double?, depthMm: Double?, heightMm: Double?, through: Bool, axis: String?)
    case model(id: String)

    var json: [String: Any] {
        switch self {
        case let .shape(shape, d, w, dp, h, through, axis):
            var s: [String: Any] = ["shape": shape]
            if let d { s["diameter_mm"] = d }
            if let w { s["width_mm"] = w }
            if let dp { s["depth_mm"] = dp }
            if let h { s["height_mm"] = h }
            if through { s["through"] = true }
            if let axis { s["axis"] = axis }
            return s
        case let .model(id):
            return ["model": id]
        }
    }
}

/// The whole body of `POST /v1/cad/mesh`. Built by `MeshCombine.request` from what was typed, never from numbers computed here.
struct MeshCombineRequest: Equatable, Sendable {
    /// "cut" or "add".
    var op: String
    var baseId: String
    var tool: MeshTool
    /// Offsets in mm from the MIDDLE of the model, each only if typed. The hub reads `at` as `{x, y, z}` and takes a missing key as 0.
    var at: [String: Double]
    var restOnTop: Bool
    var baseScale: Double?
    var toolScale: Double?
    var name: String

    var body: [String: Any] {
        var b: [String: Any] = ["op": op, "base": ["model": baseId], "tool": tool.json]
        if !at.isEmpty { b["at"] = at }
        if restOnTop { b["rest_on"] = "top" }
        if let baseScale { b["base_scale"] = baseScale }
        if let toolScale { b["tool_scale"] = toolScale }
        let n = name.trimmingCharacters(in: .whitespacesAndNewlines)
        if !n.isEmpty { b["name"] = n }
        return b
    }
}
