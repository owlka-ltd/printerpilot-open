import Foundation

/// The demo hub's answer to "look inside this model" and "change this model", so the Model work screen shows something under
/// --mockhub. A 3MF is a realistic two-part model (a body and a lid, two colours); an STL is one part. An edit saves a NEW
/// Library model and leaves the original alone, as the real hub does.
extension MockHub {
    private static func twoPartReport(file: String, lidHeight: Double = 10) -> ModelReport {
        func box(_ x: Double, _ y: Double, _ z0: Double, _ z1: Double) -> ModelBBox {
            ModelBBox(min: [0, 0, z0], max: [x, y, z1], size: [x, y, z1 - z0])
        }
        let body = ModelPart(
            index: 1, name: "Body", role: "normal_part", printable: true, triangles: 4_120, bboxPlateMm: box(80, 60, 0, 40),
            watertight: true, volumePlateMm3: 96_000, extruder: 1, colour: "#FFFFFF",
            coloursUsed: ["1": ModelColourUse(triangles: 4_120, areaPlateMm2: 14_400, colour: "#FFFFFF")])
        let lid = ModelPart(
            index: 2, name: "Lid", role: "normal_part", printable: true, triangles: 980, bboxPlateMm: box(80, 60, 40, 40 + lidHeight),
            watertight: false, openEdges: 4, volumePlateMm3: nil, extruder: 2, colour: "#BDA071",
            coloursUsed: ["2": ModelColourUse(triangles: 980, areaPlateMm2: 5_200, colour: "#BDA071")])
        return ModelReport(
            file: file, frame: "plate", format: "3mf", savedBy: "BambuStudio-02.08.03.66", slicerVersion: "2.8.3.66",
            slicerCliWouldRefuse: true, partCount: 2, printingPartCount: 2,
            bboxPlateMm: box(80, 60, 0, 40 + lidHeight), triangles: 5_100, allWatertight: false, volumePlateMm3: nil,
            filamentColours: ["#FFFFFF", "#BDA071"],
            coloursUsed: ["1": ModelColourUse(triangles: 4_120, areaPlateMm2: 14_400, colour: "#FFFFFF"),
                          "2": ModelColourUse(triangles: 980, areaPlateMm2: 5_200, colour: "#BDA071")],
            parts: [body, lid], warnings: [], notes: [])
    }

    private static func stlReport(file: String) -> ModelReport {
        let b = ModelBBox(min: [0, 0, 0], max: [60, 31, 48], size: [60, 31, 48])
        let part = ModelPart(index: 1, name: file, role: "normal_part", printable: true, triangles: 225_000, bboxPlateMm: b,
                             watertight: true, volumePlateMm3: 15_500)
        return ModelReport(file: file, frame: "plate", format: "stl", partCount: 1, printingPartCount: 1, bboxPlateMm: b,
                           triangles: 225_000, allWatertight: true, volumePlateMm3: 15_500, parts: [part])
    }

    func modelInspect(modelId: String) async throws -> ModelInspection {
        try await hangIfAsked()
        modelInspectCalls.append(modelId)
        if let r = modelWorkReports[modelId] { return ModelInspection(report: r, summary: "\(r.file): 2 parts.") }
        guard let item = try await library().first(where: { $0.id == modelId && $0.kind == "model" }) else {
            throw HubError.server(status: 404, message: "I cannot find the model to look at. It may have been removed. Choose it again.")
        }
        let path = (item.path ?? "").lowercased()
        if path.hasSuffix(".stl") {
            let r = Self.stlReport(file: item.name)
            return ModelInspection(report: r, summary: "\(item.name): 1 part.")
        }
        guard path.hasSuffix(".3mf") else {
            throw HubError.server(status: 422, message: "The model to look at is not an STL or 3MF file, and I can only cut and join STL and 3MF models. Use an STL or 3MF copy of it.")
        }
        let r = Self.twoPartReport(file: item.name)
        return ModelInspection(report: r, summary: "\(item.name): 2 parts.")
    }

    func modelEdit(_ request: ModelEditRequest) async throws -> ModelEditResult {
        try await hangIfAsked()
        modelEditRequests.append(request)
        if let e = modelEditError { throw e }
        guard let base = try await library().first(where: { $0.id == request.modelId && $0.kind == "model" }) else {
            throw HubError.server(status: 404, message: "I cannot find the model to change. It may have been removed. Choose it again.")
        }
        // The whole-model verbs (turn, mirror, lay flat, split) work on an STL too, as on the real hub; a stretch or a hole needs parts.
        let wholeModelOnly = request.steps.allSatisfy { if case .stretch = $0 { return false }; if case .hole = $0 { return false }; return true }
        let isSTL = (base.path ?? "").lowercased().hasSuffix(".stl")
        guard (base.path ?? "").lowercased().hasSuffix(".3mf") || modelWorkReports[base.id] != nil || (wholeModelOnly && isSTL) else {
            throw HubError.server(status: 422, message: "Only a 3MF model can be changed this way, because an STL has no separate parts or colours to keep. Use the 3MF copy of the model.")
        }
        var lidHeight = 10.0
        var steps: [ModelStepReport] = []
        for s in request.steps {
            switch s {
            case let .stretch(part, axis, size, factor, _, _):
                guard part == 1 || part == 2 else {
                    throw HubError.server(status: 422, message: "There is no part \(part) in this model. Nothing was saved and your original model is untouched.")
                }
                if part == 2, axis == "z" { lidHeight = size.map { $0 } ?? (factor.map { 10 * $0 } ?? 10) }
                steps.append(ModelStepReport(op: "scale", part: part, axis: axis, factor: factor ?? (size.map { $0 / 10 } ?? 1),
                                             zonePlateMm: [41, 49]))
            case let .hole(part, axis, _, size, shape, depth, end, _, _):
                guard part == 1 || part == 2 else {
                    throw HubError.server(status: 422, message: "There is no part \(part) in this model. Nothing was saved and your original model is untouched.")
                }
                if size > 60 {
                    throw HubError.server(status: 422, message: "That hole is wider than Body itself is in that direction, so it cannot be cut into it. Nothing was saved and your original model is untouched.")
                }
                steps.append(ModelStepReport(op: "hole", part: part, axis: axis, shape: shape, sizeMm: size, entryPlateMm: 40,
                                             endPlateMm: end ?? (40 - (depth ?? 0)), depthPlateMm: depth ?? (end.map { 40 - $0 }),
                                             volumeRemovedPlateMm3: size * size * (depth ?? 5)))
            case let .rotate(axis, degrees):
                if degrees.truncatingRemainder(dividingBy: 360) == 0 {
                    throw HubError.server(status: 422, message: "Turning the model a whole number of times changes nothing. Choose another angle.")
                }
                var r = ModelStepReport(op: "rotate", axis: axis); r.degrees = degrees
                steps.append(r)
            case let .mirror(axis):
                steps.append(ModelStepReport(op: "mirror", axis: axis))
            case let .layFlat(point, normal):
                guard point.count == 3, normal.count == 3 else {
                    throw HubError.server(status: 422, message: "Lay flat needs the point you tapped and the direction of that surface.")
                }
                var r = ModelStepReport(op: "lay_flat"); r.faceHeightPlateMm = 0
                steps.append(r)
            case .split:
                var r = ModelStepReport(op: "split"); r.pieces = 2; r.objects = ["\(base.name) piece 1", "\(base.name) piece 2"]
                steps.append(r)
            case let .emboss(point, normal, text, size, depth, engraved):
                guard point.count == 3, normal.count == 3 else {
                    throw HubError.server(status: 422, message: "Lettering needs the point you tapped and the direction of that surface.")
                }
                if size > 40 {
                    throw HubError.server(status: 422, message: "The lettering could not go on Body there: only 61% of it would sit on the model; the rest would hang off an edge, over a gap, or where the surface drops away. Make it smaller or move it.")
                }
                var r = ModelStepReport(op: "emboss", part: 1, sizeMm: size)
                r.text = text; r.mode = engraved ? "engraved" : "raised"
                r.volumeChangePlateMm3 = (engraved ? -1 : 1) * Double(text.count) * size * size * 0.35 * depth
                steps.append(r)
            }
        }
        if wholeModelOnly && isSTL {
            // An STL stays an STL.
            let wanted = request.name.trimmingCharacters(in: .whitespacesAndNewlines)
            let stem = base.name.replacingOccurrences(of: ".stl", with: "")
            let name = wanted.isEmpty ? "\(stem) (turned)" : wanted
            let id = "edit-\(modelEditRequests.count)-\(base.id)"
            let report = Self.stlReport(file: name)
            modelWorkReports[id] = report
            let item = LibraryItem(id: id, name: name, kind: "model", detail: "STL file, 1 MB. In your PrinterPilot folder; removing it here does not delete the file.",
                                   updatedAt: now, path: "\(MockHub.mockFolder)/\(name).stl", sourceSite: "PrinterPilot", location: "folder")
            receiveGenerated(item)
            return ModelEditResult(model: ModelSavedItem(id: id, name: name, detail: item.detail, path: item.path),
                                   summary: "I changed \(stem) and saved the result as a new model in your Library; the original is untouched.",
                                   steps: steps, report: report)
        }
        let wanted = request.name.trimmingCharacters(in: .whitespacesAndNewlines)
        let stem = base.name.replacingOccurrences(of: ".3mf", with: "")
        let name = wanted.isEmpty ? "\(stem) (edited)" : wanted
        let id = "edit-\(modelEditRequests.count)-\(base.id)"
        let report = Self.twoPartReport(file: name, lidHeight: lidHeight)
        modelWorkReports[id] = report
        let item = LibraryItem(id: id, name: name, kind: "model", detail: "3MF file, 1 MB. In your PrinterPilot folder; removing it here does not delete the file.",
                               updatedAt: now, path: "\(MockHub.mockFolder)/\(name).3mf", sourceSite: "PrinterPilot", location: "folder")
        receiveGenerated(item)
        return ModelEditResult(
            model: ModelSavedItem(id: id, name: name, detail: item.detail, path: item.path),
            summary: "I changed \(stem) and saved the result as a new model in your Library; the original is untouched.",
            steps: steps, report: report)
    }

    // MARK: measure and STEP

    func modelMeasure(_ request: ModelMeasureRequest) async throws -> ModelMeasurement {
        modelMeasureRequests.append(request)
        guard try await library().contains(where: { $0.id == request.modelId }) else {
            throw HubError.server(status: 404, message: "I cannot find the model to measure. It may have been removed. Choose it again.")
        }
        // Snapping moves each point to a corner of the demo's 2 mm grid, which is what "nearest corner" means on a box.
        let a = request.snap ? request.a.map { ($0 / 2).rounded() * 2 } : request.a
        let b = request.snap ? request.b.map { ($0 / 2).rounded() * 2 } : request.b
        let d = zip(b, a).map { $0 - $1 }
        let dist = (d.map { $0 * $0 }.reduce(0, +)).squareRoot()
        return ModelMeasurement(distanceMm: dist, dxMm: d[0], dyMm: d[1], dzMm: d[2], a: a, b: b, snapped: request.snap)
    }

    /// A STEP file in the demo Library, for "Make printable" (added by `--mockhub-step-model`, or by a test).
    static let stepFixture = LibraryItem(id: "model-bracket-step", name: "Bracket", kind: "model",
                                         detail: "STEP file, 240 KB. In your PrinterPilot folder; removing it here does not delete the file.",
                                         path: "\(MockHub.mockFolder)/Bracket.step", location: "folder")

    func modelFromStep(modelId: String, name: String?) async throws -> MeshCombineResult {
        modelFromStepRequests.append(modelId)
        guard let base = try await library().first(where: { $0.id == modelId }) else {
            throw HubError.server(status: 404, message: "I cannot find that STEP file. It may have been removed. Choose it again.")
        }
        let p = (base.path ?? "").lowercased()
        guard p.hasSuffix(".step") || p.hasSuffix(".stp") else {
            throw HubError.server(status: 422, message: "That model is not a STEP file, so there is nothing to turn into a printable one.")
        }
        let wanted = (name ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let n = wanted.isEmpty ? base.name : wanted
        let id = "step-\(modelFromStepRequests.count)-\(base.id)"
        let item = LibraryItem(id: id, name: n, kind: "model", detail: "STL file, 310 KB. In your PrinterPilot folder; removing it here does not delete the file.",
                               updatedAt: now, path: "\(MockHub.mockFolder)/\(n).stl", sourceSite: "PrinterPilot", location: "folder")
        receiveGenerated(item)
        return MeshCombineResult(model: ModelSavedItem(id: id, name: n, detail: item.detail, path: item.path),
                                 summary: "I turned \(base.name) into a printable model and saved it in your Library; the STEP file is untouched.",
                                 notes: [], editable: false, kind: "mesh", meshNote: MeshCombine.hubMeshWords,
                                 measured: MeshMeasured(sizeMm: [40, 20, 30], volumeMm3: 9_800, volumeChangeMm3: nil, pieces: 1, triangles: 6_400))
    }
}
