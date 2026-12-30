import Foundation

/// CUT INTO, OR ADD ONTO, a model in the Library: the words, the typed form and the request for `POST /v1/cad/mesh`
/// (hub `cad/meshwork.py` `combine`). The result is a NEW Library model; the original is never touched.
///
/// THE RULES THIS KEEPS (the same as `ModelWork`'s):
///  * What was typed is held as TEXT and parsed here, once, when "Make it" is tapped. A bad number is a sentence and nothing is sent.
///  * Ranges are NOT judged here (a hole bigger than the model, a size over 1,000 mm): the hub judges them in its own words.
///  * A refusal is the hub's `reason` then `fix`, verbatim.
///  * Only the measurements the hub sent are drawn.
///  * The flattening is said BEFORE the customer commits, and the hub's own words (`MESH_WORDS`) are shown again after.
///  * It touches no printer.
enum MeshCombine {
    /// The hub's `MESH_WORDS` (meshwork.py), word for word. The hub sends it back as `mesh_note`; it is shown here BEFORE the tap
    /// because the customer has to know it before committing. `MeshCombineTests` compares this with the hub's source.
    static let hubMeshWords = "This is a mesh now, not a PrinterPilot design. You can print it, and cut or join it again, but you cannot change its sizes afterwards the way you can with a design made here."

    /// What this app adds, in its own voice, about what the flattening loses. Everything true of `combine`: the result is written
    /// as one STL mesh (`lib_name + ".stl"`), and an STL carries no parts and no colours.
    static let flattenWarning = "The new model is one single mesh, saved as an STL. Separate parts and colours in the original are not kept in it. Your original stays exactly as it is."

    static let positionHelp = "Where the shape goes is measured from the middle of the model, in millimetres. Leave a box empty to keep it at the middle. A cut right through the model is centred for you along the way it goes through."
    static let slowNote = "This saves a new model in your Library and leaves the original as it is. It can take up to two minutes on a big model. Nothing is sent to a printer."
    static let tooOld = "This hub is too old to cut into or add onto models. Update PrinterPilot on your Mac."
    /// What is said when the app stopped waiting. The hub is not told to stop, so a retry now could make a second model.
    static let noAnswer = "The hub did not answer in time, and it may still be working on this. Look in your Library before trying again: if it finishes, the new model appears there."

    static let shapes: [ModelWork.FormChoice] = [
        .init(value: "cylinder", label: "Cylinder"), .init(value: "box", label: "Box"), .init(value: "sphere", label: "Ball"),
    ]

    // MARK: what the form holds, as TEXT

    struct Draft: Equatable {
        /// "cut" or "add".
        var op = "cut"
        /// "shape" or "model".
        var toolKind = "shape"
        /// "cylinder", "box" or "sphere".
        var shape = "cylinder"
        var diameter = ""
        var width = ""
        var depth = ""
        var height = ""
        /// Right through the model: no height needed.
        var through = false
        /// "x", "y" or "z": the way the shape points.
        var axis = "z"
        /// The Library model to cut with / add.
        var toolModelId = ""
        var atX = ""
        var atY = ""
        var atZ = ""
        var restOnTop = false
        var baseScale = ""
        var toolScale = ""
    }

    // MARK: the request

    private static func number(_ text: String, _ what: String) throws -> Double {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if t.isEmpty { throw ModelWork.Refusal(message: "\(what).") }
        guard let v = Double(t), v.isFinite else { throw ModelWork.Refusal(message: "“\(t)” is not a number. \(what).") }
        return v
    }

    private static func optional(_ text: String, _ what: String) throws -> Double? {
        text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? nil : try number(text, what)
    }

    /// The body for `POST /v1/cad/mesh`, or the first thing wrong with what was typed.
    static func request(baseId: String, draft d: Draft, name: String) throws -> MeshCombineRequest {
        guard d.op == "cut" || d.op == "add" else { throw ModelWork.Refusal(message: "Choose whether to cut into the model or add onto it.") }
        let verb = d.op == "cut" ? "cut with" : "add"
        let tool: MeshTool
        switch d.toolKind {
        case "model":
            let id = d.toolModelId.trimmingCharacters(in: .whitespacesAndNewlines)
            if id.isEmpty { throw ModelWork.Refusal(message: "Choose the model to \(verb).") }
            tool = .model(id: id)
        case "shape":
            let axis = d.axis.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            guard ["x", "y", "z"].contains(axis) else { throw ModelWork.Refusal(message: "Choose the way the shape points, x, y or z.") }
            switch d.shape {
            case "cylinder":
                let dia = try number(d.diameter, "Say how wide the cylinder is, in millimetres")
                let h = d.through ? nil : try number(d.height, "Say how long the cylinder is, in millimetres, or choose right through")
                tool = .shape(shape: "cylinder", diameterMm: dia, widthMm: nil, depthMm: nil, heightMm: h, through: d.through, axis: axis)
            case "box":
                let w = try number(d.width, "Say how wide the box is, in millimetres")
                let dp = try number(d.depth, "Say how deep the box is, in millimetres")
                let h = d.through ? nil : try number(d.height, "Say how tall the box is, in millimetres, or choose right through")
                tool = .shape(shape: "box", diameterMm: nil, widthMm: w, depthMm: dp, heightMm: h, through: d.through, axis: axis)
            case "sphere":
                let dia = try number(d.diameter, "Say how wide the ball is, in millimetres")
                tool = .shape(shape: "sphere", diameterMm: dia, widthMm: nil, depthMm: nil, heightMm: nil, through: false, axis: nil)
            default:
                throw ModelWork.Refusal(message: "“\(d.shape)” is not a shape. Choose a cylinder, a box or a ball.")
            }
        default:
            throw ModelWork.Refusal(message: "Choose whether to use a shape or another model.")
        }
        var at: [String: Double] = [:]
        if let x = try optional(d.atX, "Say how far to move it along x, in millimetres, or leave it empty") { at["x"] = x }
        if let y = try optional(d.atY, "Say how far to move it along y, in millimetres, or leave it empty") { at["y"] = y }
        if let z = try optional(d.atZ, "Say how far to move it along z, in millimetres, or leave it empty") { at["z"] = z }
        let baseScale = try optional(d.baseScale, "Say what to multiply the model's size by, or leave it empty")
        var toolScale: Double?
        if case .model = tool { toolScale = try optional(d.toolScale, "Say what to multiply the other model's size by, or leave it empty") }
        var rest = false
        if case let .shape(_, _, _, _, _, through, _) = tool { rest = d.restOnTop && !through }
        else { rest = d.restOnTop }
        return MeshCombineRequest(op: d.op, baseId: baseId, tool: tool, at: at, restOnTop: rest, baseScale: baseScale,
                                  toolScale: toolScale, name: name)
    }

    // MARK: the answer

    struct Done: Equatable {
        var title: String
        /// "Saved as “X” in your Library. Your original, “Y”, is untouched."
        var text: String
        /// The hub's own sentence about what it did.
        var hubSummary: String?
        var notes: [String]
        /// The hub's `mesh_note`, as it sent it.
        var meshNote: String?
        /// One line per measurement the hub gave. Nothing is invented for one it did not.
        var measured: [String]
        var saved: ModelWork.Choice
    }

    static func measuredLines(_ m: MeshMeasured?) -> [String] {
        guard let m else { return [] }
        var out: [String] = []
        if let s = m.sizeMm, let t = ModelWork.sizeText(s) { out.append("Size: \(t)") }
        if let v = m.volumeMm3, v.isFinite { out.append("Volume: \(ModelWork.volumeText(v))") }
        if let c = m.volumeChangeMm3, c.isFinite { out.append("Volume changed by \(ModelWork.volumeText(c))") }
        if let p = m.pieces { out.append(p == 1 ? "1 piece" : "\(ModelWork.thousands(p)) separate pieces") }
        if let t = m.triangles { out.append("\(ModelWork.plural(t, "face", "faces"))") }
        return out
    }

    /// The hub's answer, drawn. An answer that names no new model is an error that says it may still have saved.
    static func done(_ r: MeshCombineResult, originalName: String) -> Result<Done, ModelWork.Refusal> {
        func cannot(_ why: String) -> ModelWork.Refusal {
            ModelWork.Refusal(message: "The hub's answer could not be read (\(why)). If it finished, the new model is in your Library.")
        }
        guard let item = r.model else { return .failure(cannot("it did not name the new model")) }
        if item.id.isEmpty { return .failure(cannot("the new model has no id")) }
        let format = item.path.flatMap(ModelWork.formatOf(path:)) ?? "STL"
        let saved = ModelWork.Choice(id: item.id, name: item.name, format: format, detail: item.detail ?? "", problem: nil,
                                     path: item.path, kind: format.lowercased())
        return .success(Done(title: "Saved as a new model",
                             text: "Saved as “\(item.name)” in your Library. Your original, “\(originalName)”, is untouched.",
                             hubSummary: r.summary, notes: r.notes, meshNote: r.meshNote, measured: measuredLines(r.measured),
                             saved: saved))
    }
}
