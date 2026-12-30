import Foundation
import simd

/// The demo Mac's design engine: a small shape library written as the JSON the REAL hub sends (`/v1/cad/shapes`) and decoded
/// through the same `HubCoding`, with a mesh builder behind it so the live preview, the thumbnails and a built design all
/// work with no Mac. It models the refusals that matter: a rounding too big for the box comes back as the hub's own
/// 422 sentence, so the screen that shows it can be exercised and tested.
enum MockShapes {
    static let catalogueJSON = #"""
    {"version":"mock-0001","units":"millimetres and degrees",
     "categories":[
       {"id":"basic","name":"Basic solids","blurb":"Blocks, balls, cones, pipes: where most things start.","symbol":"cube","count":2},
       {"id":"flat","name":"Flat shapes","blurb":"Outlines stood up into a plate: stars, hearts, arrows, ovals.","symbol":"star","count":1},
       {"id":"sketch","name":"Draw your own","blurb":"Sketch an outline, a line or a profile with your finger.","symbol":"pencil.and.scribble","count":1}],
     "shapes":[
       {"id":"box","name":"Box","category":"basic","blurb":"A solid block. Round the corners and edges as much as you like.","keywords":"cube block brick rectangle square cuboid slab",
        "params":[
          {"name":"width","kind":"num","label":"width (left to right)","default":40,"unit":"mm","min":2,"max":300,"step":1,"group":"Size"},
          {"name":"depth","kind":"num","label":"depth (front to back)","default":30,"unit":"mm","min":2,"max":300,"step":1,"group":"Size"},
          {"name":"height","kind":"num","label":"height","default":20,"unit":"mm","min":1,"max":300,"step":1,"group":"Size"},
          {"name":"corner_radius","kind":"num","label":"rounded upright corners","default":0,"unit":"mm","min":0,"max":50,"step":0.5,"group":"Finish"}]},
       {"id":"cylinder","name":"Cylinder","category":"basic","blurb":"A round post, disc or rod.","keywords":"round post disc rod column puck circle",
        "params":[
          {"name":"diameter","kind":"num","label":"width across","default":30,"unit":"mm","min":2,"max":300,"step":1,"group":"Size"},
          {"name":"height","kind":"num","label":"height","default":20,"unit":"mm","min":1,"max":300,"step":1,"group":"Size"},
          {"name":"hollow","kind":"bool","label":"hollow in the middle","default":false,"unit":"","group":"Finish"},
          {"name":"wall","kind":"num","label":"wall thickness","default":2,"unit":"mm","min":0.8,"max":20,"step":0.1,"when":{"param":"hollow","equals":true},"group":"Finish"}]},
       {"id":"star","name":"Star","category":"flat","blurb":"A star with 3 to 16 points.","keywords":"pentagram starburst badge christmas",
        "params":[
          {"name":"points","kind":"int","label":"number of points","default":5,"unit":"","min":3,"max":16,"step":1,"group":"Shape"},
          {"name":"diameter","kind":"num","label":"width across the points","default":60,"unit":"mm","min":10,"max":300,"step":1,"group":"Size"},
          {"name":"thickness","kind":"num","label":"thickness (how tall it stands)","default":5,"unit":"mm","min":0.6,"max":100,"step":0.5,"group":"Size"}]},
       {"id":"draw_outline","name":"Draw an outline","category":"sketch","blurb":"Draw any flat shape with straight sides, then stand it up to a height.","keywords":"sketch draw polygon freehand custom",
        "params":[
          {"name":"outline","kind":"points","label":"outline","default":[[-25,-20],[25,-20],[25,10],[0,30],[-25,10]],"unit":"mm","min_points":3,"max_points":64,"extent":300,"drawing":"closed","group":"Drawing"},
          {"name":"height","kind":"num","label":"height","default":10,"unit":"mm","min":0.6,"max":200,"step":0.5,"group":"Size"}]}]}
    """#

    static func catalogue() -> ShapeCatalogue {
        // swiftlint:disable:next force_try
        try! HubCoding.decode(ShapeCatalogue.self, from: Data(catalogueJSON.utf8))
    }

    // MARK: Meshes

    /// A binary STL of a flat outline stood up to a height: two caps (fanned from the middle, which is right for any outline
    /// that can be seen from its centre) and the sides.
    static func extrude(_ outline: [(Double, Double)], height: Double) -> Data {
        var tris: [[SIMD3<Float>]] = []
        let n = outline.count
        let cx = outline.map(\.0).reduce(0, +) / Double(n), cy = outline.map(\.1).reduce(0, +) / Double(n)
        func v(_ p: (Double, Double), _ z: Double) -> SIMD3<Float> { SIMD3(Float(p.0), Float(p.1), Float(z)) }
        let mid = (cx, cy)
        for i in 0..<n {
            let a = outline[i], b = outline[(i + 1) % n]
            tris.append([v(mid, height), v(a, height), v(b, height)])      // top
            tris.append([v(mid, 0), v(b, 0), v(a, 0)])                     // bottom
            tris.append([v(a, 0), v(b, 0), v(b, height)])                  // side
            tris.append([v(a, 0), v(b, height), v(a, height)])
        }
        var d = Data(count: 80)
        var count = UInt32(tris.count).littleEndian
        withUnsafeBytes(of: &count) { d.append(contentsOf: $0) }
        for t in tris {
            let nrm = simd_normalize(simd_cross(t[1] - t[0], t[2] - t[0]))
            for vec in [nrm] + t {
                for c in [vec.x, vec.y, vec.z] { var bits = c.bitPattern.littleEndian; withUnsafeBytes(of: &bits) { d.append(contentsOf: $0) } }
            }
            d.append(contentsOf: [0, 0])
        }
        return d
    }

    static func mesh(kind: String, params: [String: Any]) throws -> Data {
        func num(_ k: String, _ d: Double) -> Double { (params[k] as? NSNumber)?.doubleValue ?? d }
        switch kind {
        case "box":
            let w = num("width", 40), d = num("depth", 30), h = num("height", 20), r = num("corner_radius", 0)
            if r * 2 > min(w, d) {
                throw HubError.server(status: 422, message: "The step 'body' (the box): the corner rounding (\(ShapeFormat.number(r)) mm) is too big for a \(ShapeFormat.number(w)) x \(ShapeFormat.number(d)) mm box.")
            }
            return extrude([(-w / 2, -d / 2), (w / 2, -d / 2), (w / 2, d / 2), (-w / 2, d / 2)], height: h)
        case "cylinder":
            let d = num("diameter", 30), h = num("height", 20)
            var ring: [(Double, Double)] = []
            for i in 0..<36 {
                let a: Double = Double(i) / 36.0 * 2.0 * Double.pi
                ring.append((d / 2 * cos(a), d / 2 * sin(a)))
            }
            return extrude(ring, height: h)
        case "star":
            let n = Int(num("points", 5)), d = num("diameter", 60), h = num("thickness", 5)
            var tips: [(Double, Double)] = []
            for i in 0..<(2 * n) {
                let r: Double = i % 2 == 0 ? d / 2 : d / 2 * 0.45
                let a: Double = Double.pi / 2 + Double.pi * Double(i) / Double(n)
                tips.append((r * cos(a), r * sin(a)))
            }
            return extrude(tips, height: h)
        case "draw_outline":
            let pts = (params["outline"] as? [[Double]] ?? [[0, 0], [10, 0], [0, 10]]).map { ($0[0], $0[1]) }
            return extrude(pts, height: num("height", 10))
        default:
            throw HubError.server(status: 404, message: "I do not have a shape by that name.")
        }
    }

    static func revisionJSON(design: String, name: String, size: [Double], volumeCm3: Double, part: [String: Any] = [:]) -> Data {
        var obj: [String: Any] = [
            "design": design, "revision": "r1", "name": name, "dimensions_mm": size, "volume_cm3": volumeCm3, "ready": true,
            "summary": "It should print well.",
            "checks": [["check": "solid", "status": "pass", "sentence": "The shape is a sound solid."],
                       ["check": "one_piece", "status": "pass", "sentence": "It is one piece."],
                       ["check": "watertight", "status": "pass", "sentence": "The surface is sealed, with no holes or doubled edges."]]]
        if !part.isEmpty { obj["part"] = part }
        return (try? JSONSerialization.data(withJSONObject: obj)) ?? Data()
    }
}

extension MockHub {
    func cadShapes() async throws -> ShapeCatalogue { MockShapes.catalogue() }

    func cadShapeThumbnails(ids: [String]) async throws -> ShapeThumbnailsPage {
        let cat = MockShapes.catalogue()
        let wanted = ids.isEmpty ? cat.shapes.map(\.id) : ids
        var thumbs: [ShapeThumbnailsPage.Thumb] = []
        for id in wanted {
            guard let spec = cat.spec(id), let stl = try? MockShapes.mesh(kind: id, params: ShapeDraft(spec: spec).params) else { continue }
            thumbs.append(.init(id: id, stl: stl.base64EncodedString()))
        }
        return ShapeThumbnailsPage(version: cat.version, pending: 0, failed: [], thumbs: thumbs, more: [])
    }

    func cadPreview(kind: String, params: [String: Any]) async throws -> ShapePreview {
        recordPreview(kind: kind, params: params)
        let stl = try MockShapes.mesh(kind: kind, params: params)
        guard let p = ShapePreview(stl: stl) else { throw HubError.decoding("The mock mesh was not readable.") }
        return p
    }

    /// The whole step list, built and not saved: the same engine a build uses, so a preview and a build agree. A refusal names
    /// the step when the engine knows it, as the hub's `{reason, step}` does.
    func cadPreviewPart(part part0: [String: Any], design: String?) async throws -> ShapePreview {
        cadPartPreviewCalls.append(part0)
        let resolved = MockCadVariables.resolve(part0)
        if let r = resolved.refusal {
            throw CadPreviewRefusal(message: r, step: nil, variables: CadVariable.list(resolved.variables))
        }
        let part = resolved.part
        let ops = part["ops"] as? [[String: Any]] ?? []
        let stl: Data
        do {
            stl = ops.count == 1 && ops[0]["op"] as? String == "shape"
                ? try MockShapes.mesh(kind: ops[0]["kind"] as? String ?? "box", params: ops[0]["params"] as? [String: Any] ?? [:])
                : try MockCadEngine.build(part: part)
        } catch let r as MockCadEngine.Refusal {
            throw CadPreviewRefusal(message: r.message, step: r.step)
        }
        guard let p = ShapePreview(stl: stl) else { throw HubError.decoding("The mock mesh was not readable.") }
        return p
    }

    func createCadDesign(part: [String: Any], intent: String) async throws -> CadRevision {
        let id = "mock-\(cadCreatedCount + 1)"
        let name = part["name"] as? String ?? "Design"
        let stl = try mockBuild(part)
        let part = MockCadVariables.resolve(part).part
        recordCreated(CadDesignSummary(id: id, name: name, head: "r1", revisions: 1), part: part)
        cadHeadMesh[id] = stl
        cadVersionLog[id] = [mockVersionRecord(seq: 1, intent: intent, name: name, stl: stl)]
        cadVersionParts[id] = [part]
        return try mockRevision(design: id)
    }

    /// "Change this model": a design whose first step is the Library model, as the hub makes it (`from_model`).
    func createCadDesign(fromModel modelId: String) async throws -> CadRevision {
        guard let it = try await library().first(where: { $0.id == modelId && $0.kind == "model" }) else {
            throw HubError.server(status: 404, message: "I cannot find the model to start from in your Library.")
        }
        let file = ((it.path ?? it.name) as NSString).lastPathComponent
        let stem = (file as NSString).deletingPathExtension
        let part: [String: Any] = ["schema": 1, "name": stem, "ops": [[
            "id": "model", "op": "mesh", "model": String(repeating: "a", count: 64), "name": stem,
            "at": [0, 0, 0], "rotate_z": 0, "scale": 1]]]
        return try await createCadDesign(part: part, intent: "Started from \(stem), a model in your Library.")
    }

    func cadDesigns() async throws -> [CadDesignSummary] { cadCreated }

    /// The mock HAS a design engine -- that is the point of this file -- so it says yes. It used to answer
    /// `false` from a silent protocol default, which is precisely the bug that made the Make tab tell the
    /// user the engine needed setting up against a working hub.
    func cadIsAvailable() async -> Bool { true }

    /// A design the mock made can be reopened. Anything else is genuinely unknown to it, and says so.
    func cadRevision(design: String, revision: String) async throws -> CadRevision {
        guard cadCreated.contains(where: { $0.id == design }) else { throw HubError.notFound }
        return try mockRevision(design: design)
    }
}
