import Foundation

/// The demo hub's answer to "cut into / add onto this model", so the screen shows something under --mockhub. Like the real hub it
/// saves a NEW Library model (an STL) and leaves the original alone, and its words are the hub's own.
extension MockHub {
    func meshCombine(_ request: MeshCombineRequest) async throws -> MeshCombineResult {
        try await hangIfAsked()
        meshCombineRequests.append(request)
        if let e = meshCombineError { throw e }
        let items = try await library()
        guard let base = items.first(where: { $0.id == request.baseId && $0.kind == "model" }) else {
            throw HubError.server(status: 404, message: "I cannot find the model to change. It may have been removed. Choose it again.")
        }
        if case let .model(id) = request.tool, !items.contains(where: { $0.id == id && $0.kind == "model" }) {
            throw HubError.server(status: 404, message: "I cannot find the second shape. It may have been removed. Choose it again.")
        }
        let stem = base.name.replacingOccurrences(of: ".stl", with: "").replacingOccurrences(of: ".3mf", with: "")
        let wanted = request.name.trimmingCharacters(in: .whitespacesAndNewlines)
        let name = wanted.isEmpty ? "\(stem) (\(request.op == "cut" ? "cut" : "joined"))" : wanted
        let id = "mesh-\(meshCombineRequests.count)-\(base.id)"
        let item = LibraryItem(id: id, name: name, kind: "model", detail: "STL file, 1 MB. In your PrinterPilot folder; removing it here does not delete the file.",
                               updatedAt: now, path: "\(MockHub.mockFolder)/\(name).stl", sourceSite: "PrinterPilot", location: "folder")
        receiveGenerated(item)
        let change = request.op == "cut" ? -1_200.0 : 800.0
        let say = request.op == "cut" ? "I cut into \(stem), which removed 1.2 cm³." : "I added to \(stem), which added 0.8 cm³."
        return MeshCombineResult(
            model: ModelSavedItem(id: id, name: name, detail: item.detail, path: item.path),
            summary: say + " The new model is 60 x 31 x 48 mm and it is in your Library as a new file; the original is untouched.",
            notes: [], editable: false, kind: "mesh", meshNote: MeshCombine.hubMeshWords,
            measured: MeshMeasured(sizeMm: [60, 31, 48], volumeMm3: 15_500 + change, volumeChangeMm3: change, pieces: 1, triangles: 225_000))
    }
}
