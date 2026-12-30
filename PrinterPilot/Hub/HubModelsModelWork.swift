import Foundation

/// The wire shapes of `POST /v1/cad/model/inspect` and `POST /v1/cad/model/edit` (hub `cad/meshwork.py`), and the typed request
/// the phone sends. Ported from the Mac app's `desktop/src-tauri/src/modelwork.rs`, which is the spec.
///
/// LOSSY WHERE THE MAC IS LOSSY. A part, or a step of an edit, is decoded on its own (`ModelLossy`), so one the app cannot read
/// is a row that says so and the others are still drawn. A field that is ABSENT is fine (the hub withholds a volume it cannot
/// give); a field of the WRONG TYPE makes that one part unreadable, exactly as serde does on the Mac.
///
/// Decoded with `HubCoding` (snake_case keys), so the property names here are the camelCase of the hub's keys.

struct ModelBBox: Decodable, Equatable, Sendable {
    var min: [Double]
    var max: [Double]
    var size: [Double]

    private enum Keys: String, CodingKey { case min, max, size }
    init(min: [Double] = [], max: [Double] = [], size: [Double] = []) { self.min = min; self.max = max; self.size = size }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self)
        min = try c.decodeIfPresent([Double].self, forKey: .min) ?? []
        max = try c.decodeIfPresent([Double].self, forKey: .max) ?? []
        size = try c.decodeIfPresent([Double].self, forKey: .size) ?? []
    }
}

struct ModelColourUse: Decodable, Equatable, Sendable {
    var triangles: Int?
    var areaPlateMm2: Double?
    var colour: String?
}

struct ModelPart: Decodable, Equatable, Sendable {
    var index: Int?
    var name: String
    var role: String
    var printable: Bool?
    var triangles: Int?
    var bboxPlateMm: ModelBBox?
    var watertight: Bool?
    var openEdges: Int
    var nonManifoldEdges: Int
    var inconsistentEdges: Int
    var volumePlateMm3: Double?
    var extruder: Int?
    var colour: String?
    var coloursUsed: [String: ModelColourUse]
    var areaIsApproximate: Bool
    var splitPaintedTriangles: Int

    private enum Keys: String, CodingKey {
        case index, name, role, printable, triangles, bboxPlateMm, watertight, openEdges, nonManifoldEdges, inconsistentEdges
        case volumePlateMm3, extruder, colour, coloursUsed, areaIsApproximate, splitPaintedTriangles
    }

    init(index: Int? = nil, name: String = "", role: String = "normal_part", printable: Bool? = true, triangles: Int? = nil,
         bboxPlateMm: ModelBBox? = nil, watertight: Bool? = nil, openEdges: Int = 0, nonManifoldEdges: Int = 0,
         inconsistentEdges: Int = 0, volumePlateMm3: Double? = nil, extruder: Int? = nil, colour: String? = nil,
         coloursUsed: [String: ModelColourUse] = [:], areaIsApproximate: Bool = false, splitPaintedTriangles: Int = 0) {
        self.index = index; self.name = name; self.role = role; self.printable = printable; self.triangles = triangles
        self.bboxPlateMm = bboxPlateMm; self.watertight = watertight; self.openEdges = openEdges
        self.nonManifoldEdges = nonManifoldEdges; self.inconsistentEdges = inconsistentEdges
        self.volumePlateMm3 = volumePlateMm3; self.extruder = extruder; self.colour = colour; self.coloursUsed = coloursUsed
        self.areaIsApproximate = areaIsApproximate; self.splitPaintedTriangles = splitPaintedTriangles
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self)
        index = try c.decodeIfPresent(Int.self, forKey: .index)
        name = try c.decodeIfPresent(String.self, forKey: .name) ?? ""
        role = try c.decodeIfPresent(String.self, forKey: .role) ?? ""
        printable = try c.decodeIfPresent(Bool.self, forKey: .printable)
        triangles = try c.decodeIfPresent(Int.self, forKey: .triangles)
        bboxPlateMm = try c.decodeIfPresent(ModelBBox.self, forKey: .bboxPlateMm)
        watertight = try c.decodeIfPresent(Bool.self, forKey: .watertight)
        openEdges = try c.decodeIfPresent(Int.self, forKey: .openEdges) ?? 0
        nonManifoldEdges = try c.decodeIfPresent(Int.self, forKey: .nonManifoldEdges) ?? 0
        inconsistentEdges = try c.decodeIfPresent(Int.self, forKey: .inconsistentEdges) ?? 0
        volumePlateMm3 = try c.decodeIfPresent(Double.self, forKey: .volumePlateMm3)
        extruder = try c.decodeIfPresent(Int.self, forKey: .extruder)
        colour = try c.decodeIfPresent(String.self, forKey: .colour)
        coloursUsed = try c.decodeIfPresent([String: ModelColourUse].self, forKey: .coloursUsed) ?? [:]
        areaIsApproximate = try c.decodeIfPresent(Bool.self, forKey: .areaIsApproximate) ?? false
        splitPaintedTriangles = try c.decodeIfPresent(Int.self, forKey: .splitPaintedTriangles) ?? 0
    }
}

/// One element of a list, decoded on its own: a failure is kept as a note, never thrown, so the siblings still decode.
struct ModelLossy<T: Decodable & Sendable>: Decodable, Sendable {
    var value: T?
    /// The element's own `name`, when it had a readable one.
    var name: String?
    var problem: String?

    private enum NameKey: String, CodingKey { case name }

    init(from decoder: Decoder) throws {
        do {
            value = try T(from: decoder)
            name = nil; problem = nil
        } catch {
            value = nil
            name = (try? decoder.container(keyedBy: NameKey.self))?.decodeIfPresentLenient(String.self, forKey: .name)
            problem = String(describing: error)
        }
    }
}

private extension KeyedDecodingContainer {
    func decodeIfPresentLenient<V: Decodable>(_ t: V.Type, forKey k: Key) -> V? { (try? decodeIfPresent(t, forKey: k)) ?? nil }
}

struct ModelReport: Decodable, Equatable, Sendable {
    var file: String
    var frame: String?
    var format: String?
    var savedBy: String?
    var slicerVersion: String?
    var slicerCliWouldRefuse: Bool
    var title: String?
    var partCount: Int?
    var printingPartCount: Int?
    var bboxPlateMm: ModelBBox?
    var triangles: Int?
    var allWatertight: Bool?
    var volumePlateMm3: Double?
    var filamentColours: [String]
    var coloursUsed: [String: ModelColourUse]
    var parts: [ModelLossy<ModelPart>]
    var warnings: [String]
    var notes: [String]

    private enum Keys: String, CodingKey {
        case file, frame, format, savedBy, slicerVersion, slicerCliWouldRefuse, title, partCount, printingPartCount, bboxPlateMm
        case triangles, allWatertight, volumePlateMm3, filamentColours, coloursUsed, parts, warnings, notes
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self)
        file = try c.decodeIfPresent(String.self, forKey: .file) ?? ""
        frame = try c.decodeIfPresent(String.self, forKey: .frame)
        format = try c.decodeIfPresent(String.self, forKey: .format)
        savedBy = try c.decodeIfPresent(String.self, forKey: .savedBy)
        slicerVersion = try c.decodeIfPresent(String.self, forKey: .slicerVersion)
        slicerCliWouldRefuse = try c.decodeIfPresent(Bool.self, forKey: .slicerCliWouldRefuse) ?? false
        title = try c.decodeIfPresent(String.self, forKey: .title)
        partCount = try c.decodeIfPresent(Int.self, forKey: .partCount)
        printingPartCount = try c.decodeIfPresent(Int.self, forKey: .printingPartCount)
        bboxPlateMm = try c.decodeIfPresent(ModelBBox.self, forKey: .bboxPlateMm)
        triangles = try c.decodeIfPresent(Int.self, forKey: .triangles)
        allWatertight = try c.decodeIfPresent(Bool.self, forKey: .allWatertight)
        volumePlateMm3 = try c.decodeIfPresent(Double.self, forKey: .volumePlateMm3)
        filamentColours = try c.decodeIfPresent([String].self, forKey: .filamentColours) ?? []
        coloursUsed = try c.decodeIfPresent([String: ModelColourUse].self, forKey: .coloursUsed) ?? [:]
        parts = try c.decodeIfPresent([ModelLossy<ModelPart>].self, forKey: .parts) ?? []
        warnings = try c.decodeIfPresent([String].self, forKey: .warnings) ?? []
        notes = try c.decodeIfPresent([String].self, forKey: .notes) ?? []
    }

    init(file: String = "", frame: String? = "plate", format: String? = "3mf", savedBy: String? = nil, slicerVersion: String? = nil,
         slicerCliWouldRefuse: Bool = false, title: String? = nil, partCount: Int? = nil, printingPartCount: Int? = nil,
         bboxPlateMm: ModelBBox? = nil, triangles: Int? = nil, allWatertight: Bool? = nil, volumePlateMm3: Double? = nil,
         filamentColours: [String] = [], coloursUsed: [String: ModelColourUse] = [:], parts: [ModelPart] = [],
         warnings: [String] = [], notes: [String] = []) {
        self.file = file; self.frame = frame; self.format = format; self.savedBy = savedBy; self.slicerVersion = slicerVersion
        self.slicerCliWouldRefuse = slicerCliWouldRefuse; self.title = title; self.partCount = partCount
        self.printingPartCount = printingPartCount; self.bboxPlateMm = bboxPlateMm; self.triangles = triangles
        self.allWatertight = allWatertight; self.volumePlateMm3 = volumePlateMm3; self.filamentColours = filamentColours
        self.coloursUsed = coloursUsed; self.warnings = warnings; self.notes = notes
        self.parts = parts.map { ModelLossy(value: $0) }
    }
}

extension ModelLossy {
    init(value: T) { self.value = value; self.name = nil; self.problem = nil }
}

/// `POST /v1/cad/model/inspect`. The report is required: an answer with none is an error, never an empty model.
struct ModelInspection: Decodable, Equatable, Sendable {
    var report: ModelReport
    var summary: String?
    var frame: String?
    init(report: ModelReport, summary: String? = nil, frame: String? = "plate") { self.report = report; self.summary = summary; self.frame = frame }
}

extension ModelLossy: Equatable where T: Equatable {
    static func == (l: ModelLossy, r: ModelLossy) -> Bool { l.value == r.value && l.name == r.name && l.problem == r.problem }
}

/// The Library entry an edit made.
struct ModelSavedItem: Decodable, Equatable, Sendable {
    var id: String
    var name: String
    var detail: String?
    var path: String?
}

struct ModelMoved: Decodable, Equatable, Sendable {
    var name: String
    var shiftPlateMm: Double?
}

/// One step as the hub did it (hub `meshwork.edit` -> `steps`). Every field optional: the hub's account of a step is told back
/// in whatever numbers it carried.
struct ModelStepReport: Decodable, Equatable, Sendable {
    var op: String
    var part: Int?
    var axis: String
    var factor: Double?
    var zonePlateMm: [Double]
    var moved: [ModelMoved]
    var shape: String?
    var sizeMm: Double?
    var entryPlateMm: Double?
    var endPlateMm: Double?
    var depthPlateMm: Double?
    var volumeRemovedPlateMm3: Double?
    var warnings: [String]
    /// rotate: how far it was turned.
    var degrees: Double? = nil
    /// lay_flat: how high the laid-down face sits when another part of the model is lower (0 or nil: on the bed).
    var faceHeightPlateMm: Double? = nil
    /// split: how many pieces, and their names.
    var pieces: Int? = nil
    var objects: [String] = []
    /// emboss: what the lettering says, raised or engraved, and how much it added (positive) or took out (negative).
    var text: String? = nil
    var mode: String? = nil
    var volumeChangePlateMm3: Double? = nil

    private enum Keys: String, CodingKey {
        case op, part, axis, factor, zonePlateMm, moved, shape, sizeMm, entryPlateMm, endPlateMm, depthPlateMm, volumeRemovedPlateMm3, warnings
        case degrees, faceHeightPlateMm, pieces, objects, text, mode, volumeChangePlateMm3
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self)
        op = try c.decodeIfPresent(String.self, forKey: .op) ?? ""
        part = try c.decodeIfPresent(Int.self, forKey: .part)
        axis = try c.decodeIfPresent(String.self, forKey: .axis) ?? ""
        factor = try c.decodeIfPresent(Double.self, forKey: .factor)
        zonePlateMm = try c.decodeIfPresent([Double].self, forKey: .zonePlateMm) ?? []
        moved = try c.decodeIfPresent([ModelMoved].self, forKey: .moved) ?? []
        shape = try c.decodeIfPresent(String.self, forKey: .shape)
        sizeMm = try c.decodeIfPresent(Double.self, forKey: .sizeMm)
        entryPlateMm = try c.decodeIfPresent(Double.self, forKey: .entryPlateMm)
        endPlateMm = try c.decodeIfPresent(Double.self, forKey: .endPlateMm)
        depthPlateMm = try c.decodeIfPresent(Double.self, forKey: .depthPlateMm)
        volumeRemovedPlateMm3 = try c.decodeIfPresent(Double.self, forKey: .volumeRemovedPlateMm3)
        warnings = try c.decodeIfPresent([String].self, forKey: .warnings) ?? []
        degrees = try? c.decodeIfPresent(Double.self, forKey: .degrees)
        faceHeightPlateMm = try? c.decodeIfPresent(Double.self, forKey: .faceHeightPlateMm)
        pieces = try? c.decodeIfPresent(Int.self, forKey: .pieces)
        objects = (try? c.decodeIfPresent([String].self, forKey: .objects)) ?? []
        text = try? c.decodeIfPresent(String.self, forKey: .text)
        mode = try? c.decodeIfPresent(String.self, forKey: .mode)
        volumeChangePlateMm3 = try? c.decodeIfPresent(Double.self, forKey: .volumeChangePlateMm3)
    }
    init(op: String, part: Int? = nil, axis: String = "", factor: Double? = nil, zonePlateMm: [Double] = [], moved: [ModelMoved] = [],
         shape: String? = nil, sizeMm: Double? = nil, entryPlateMm: Double? = nil, endPlateMm: Double? = nil,
         depthPlateMm: Double? = nil, volumeRemovedPlateMm3: Double? = nil, warnings: [String] = []) {
        self.op = op; self.part = part; self.axis = axis; self.factor = factor; self.zonePlateMm = zonePlateMm; self.moved = moved
        self.shape = shape; self.sizeMm = sizeMm; self.entryPlateMm = entryPlateMm; self.endPlateMm = endPlateMm
        self.depthPlateMm = depthPlateMm; self.volumeRemovedPlateMm3 = volumeRemovedPlateMm3; self.warnings = warnings
    }
}

/// `POST /v1/cad/model/edit` (201). `model` is the NEW Library entry; the original is untouched.
struct ModelEditResult: Decodable, Equatable, Sendable {
    var model: ModelSavedItem?
    /// The hub's own sentence about what it did ("I changed X and saved the result as a new model...").
    var summary: String?
    var steps: [ModelLossy<ModelStepReport>]
    var report: ModelReport?
    var notes: [String]
    /// The hub's warnings about the whole edit (pieces now overlap, the laid-down face does not reach the bed).
    var warnings: [String] = []

    private enum Keys: String, CodingKey { case model, summary, steps, report, notes, warnings }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self)
        model = try? c.decodeIfPresent(ModelSavedItem.self, forKey: .model)
        summary = try? c.decodeIfPresent(String.self, forKey: .summary)
        steps = (try? c.decodeIfPresent([ModelLossy<ModelStepReport>].self, forKey: .steps)) ?? []
        report = try? c.decodeIfPresent(ModelReport.self, forKey: .report)
        notes = (try? c.decodeIfPresent([String].self, forKey: .notes)) ?? []
        warnings = (try? c.decodeIfPresent([String].self, forKey: .warnings)) ?? []
    }
    init(model: ModelSavedItem?, summary: String? = nil, steps: [ModelStepReport] = [], report: ModelReport?, notes: [String] = [],
         warnings: [String] = []) {
        self.model = model; self.summary = summary; self.steps = steps.map { ModelLossy(value: $0) }; self.report = report; self.notes = notes
        self.warnings = warnings
    }
}

// MARK: - the request

/// One change, ready to send. Built by `ModelWork.buildSteps` from what was typed, never from numbers the screen computed.
enum ModelStep: Equatable, Sendable {
    /// `uniform` is the hub's `zone: "uniform"`; false leaves the choice to the hub (the key is omitted).
    case stretch(part: Int, axis: String, toSizeMm: Double?, factor: Double?, stretchExtruder: Int?, uniform: Bool)
    /// `minusSide` sends `direction: "-"`; the hub's default (+) is omitted.
    case hole(part: Int, axis: String, at: [Double], sizeMm: Double, shape: String, depthMm: Double?, endMm: Double?,
              minusSide: Bool, wallExtruder: Int?)
    // THE WHOLE-MODEL VERBS (hub, plan E5). They work on an STL too, always in the plate frame, and the hub settles the result
    // back on the bed afterwards.
    /// Turn the whole model `degrees` about the plate's `axis` (right-handed), about the middle of its bounding box.
    case rotate(axis: String, degrees: Double)
    /// Mirror the whole model across the plane through its middle, square to `axis` (`x`: left becomes right).
    case mirror(axis: String)
    /// The point the phone tapped and that surface's outward direction, plate mm: the face there is turned to face down.
    case layFlat(point: [Double], normal: [Double])
    /// Every separate piece becomes its own object in one new 3MF. LAST only.
    case split
    /// Lettering where the phone was tapped (hub): the point and that surface's outward direction, plate mm, what it says, its
    /// letter height and depth, raised or engraved. Works on an STL too.
    case emboss(point: [Double], normal: [Double], text: String, sizeMm: Double, depthMm: Double, engraved: Bool)

    /// The JSON object for `steps`, key for key what `modelwork.rs build_steps` produces.
    var json: [String: Any] {
        switch self {
        case let .stretch(part, axis, size, factor, extruder, uniform):
            var s: [String: Any] = ["op": "scale", "part": part, "axis": axis]
            if let size { s["to_size_mm"] = size }
            if let factor { s["factor"] = factor }
            if let extruder { s["stretch_extruder"] = extruder }
            if uniform { s["zone"] = "uniform" }
            return s
        case let .hole(part, axis, at, size, shape, depth, end, minus, wall):
            var s: [String: Any] = ["op": "hole", "part": part, "axis": axis, "at": at, "size_mm": size, "shape": shape]
            if let depth { s["depth_mm"] = depth }
            if let end { s["end_mm"] = end }
            if minus { s["direction"] = "-" }
            if let wall { s["wall_extruder"] = wall }
            return s
        case let .rotate(axis, degrees): return ["op": "rotate", "axis": axis, "degrees": degrees]
        case let .mirror(axis): return ["op": "mirror", "axis": axis]
        case let .layFlat(point, normal): return ["op": "lay_flat", "point": point, "normal": normal]
        case .split: return ["op": "split"]
        case let .emboss(point, normal, text, size, depth, engraved):
            return ["op": "emboss", "point": point, "normal": normal, "text": text, "size_mm": size, "depth_mm": depth,
                    "mode": engraved ? "engraved" : "raised"]
        }
    }
}

/// `POST /v1/cad/model/measure`: two points on the model, plate mm. Reads only.
struct ModelMeasureRequest: Equatable, Sendable {
    var modelId: String
    var a: [Double]
    var b: [Double]
    /// Move each point to the nearest corner of the model first.
    var snap: Bool

    var body: [String: Any] { ["base": ["model": modelId], "a": a, "b": b, "snap": snap, "frame": "plate"] }
}

/// The hub's answer: the straight-line distance and the signed difference along each axis (`b - a`), with the points it used.
struct ModelMeasurement: Decodable, Equatable, Sendable {
    var distanceMm: Double
    var dxMm: Double
    var dyMm: Double
    var dzMm: Double
    var a: [Double]
    var b: [Double]
    /// True when the hub moved the points to corners (`snapped` was not null).
    var snapped: Bool
    var summary: String?

    private enum Keys: String, CodingKey { case distanceMm, dxMm, dyMm, dzMm, a, b, snapped, summary }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self)
        distanceMm = try c.decode(Double.self, forKey: .distanceMm)
        dxMm = try c.decodeIfPresent(Double.self, forKey: .dxMm) ?? 0
        dyMm = try c.decodeIfPresent(Double.self, forKey: .dyMm) ?? 0
        dzMm = try c.decodeIfPresent(Double.self, forKey: .dzMm) ?? 0
        a = try c.decodeIfPresent([Double].self, forKey: .a) ?? []
        b = try c.decodeIfPresent([Double].self, forKey: .b) ?? []
        // `snapped` is an object or null; only whether it is there matters to the screen.
        snapped = (try? c.decodeNil(forKey: .snapped)) == false && c.contains(.snapped)
        summary = try? c.decodeIfPresent(String.self, forKey: .summary)
    }
    init(distanceMm: Double, dxMm: Double, dyMm: Double, dzMm: Double, a: [Double], b: [Double], snapped: Bool, summary: String? = nil) {
        self.distanceMm = distanceMm; self.dxMm = dxMm; self.dyMm = dyMm; self.dzMm = dzMm
        self.a = a; self.b = b; self.snapped = snapped; self.summary = summary
    }
}

/// The whole body of `POST /v1/cad/model/edit`: a model, the steps, and a name only if one was typed.
struct ModelEditRequest: Equatable, Sendable {
    var modelId: String
    var name: String
    var steps: [ModelStep]

    var body: [String: Any] {
        var b: [String: Any] = ["base": ["model": modelId], "steps": steps.map(\.json)]
        let n = name.trimmingCharacters(in: .whitespacesAndNewlines)
        if !n.isEmpty { b["name"] = n }
        return b
    }
}

/// Bodies for the model routes that are not a `steps` list.
enum ModelWorkWire {
    static func fromStepBody(modelId: String, name: String?) -> [String: Any] {
        var b: [String: Any] = ["base": ["model": modelId]]
        if let n = name?.trimmingCharacters(in: .whitespacesAndNewlines), !n.isEmpty { b["name"] = n }
        return b
    }
}
