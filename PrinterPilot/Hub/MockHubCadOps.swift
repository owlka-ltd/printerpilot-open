import Foundation

/// The demo Mac's side of designing by steps: the vocabulary (the hub's real one), a design's versions, a change to an existing
/// design (add steps, set values, remove steps, the way the hub does it), the model as an STL, a picture upload, and a print time
/// that takes a couple of polls like the slicer does. See `MockCadEngine` for what the demo does and does not draw.
extension MockHub {
    func cadVocabulary() async throws -> CadVocabularyDoc {
        cadVocabularyCalls += 1
        return try CadVocabularyDoc.parse(Data(MockCadVocabulary.json.utf8))
    }

    // MARK: Building

    /// A single catalogue shape keeps the demo's exact shape meshes; anything else goes through the step engine.
    func mockBuild(_ part0: [String: Any]) throws -> Data {
        // Variables worked out and every linked number written in first, as the hub does on every parse.
        let resolved = MockCadVariables.resolve(part0)
        if let r = resolved.refusal { throw HubError.server(status: 422, message: r) }
        let part = resolved.part
        let ops = part["ops"] as? [[String: Any]] ?? []
        do {
            if ops.isEmpty { return try MockShapes.mesh(kind: "box", params: [:]) }
            if ops.count == 1, ops[0]["op"] as? String == "shape" {
                return try MockShapes.mesh(kind: ops[0]["kind"] as? String ?? "box", params: ops[0]["params"] as? [String: Any] ?? [:])
            }
            return try MockCadEngine.build(part: part)
        } catch let r as MockCadEngine.Refusal {
            throw HubError.server(status: 422, message: r.message)
        }
    }

    func mockVersionRecord(seq: Int, intent: String, name: String, stl: Data) -> [String: Any] {
        let stats = STLStats(binary: stl)
        return ["id": "r\(seq)", "seq": seq, "parent": seq > 1 ? "r\(seq - 1)" : NSNull(), "created_at": "2026-10-03T12:00:00Z",
                "source": "customer", "intent": intent, "name": name,
                "size_mm": (stats?.size ?? []).map { ($0 * 10).rounded() / 10 }, "volume_mm3": stats?.volumeMm3 ?? 0, "ok": true]
    }

    func mockRevision(design id: String) throws -> CadRevision {
        guard let i = cadCreated.firstIndex(where: { $0.id == id }), i < cadCreatedParts.count else { throw HubError.notFound }
        let resolved = MockCadVariables.resolve(cadCreatedParts[i])
        let part = resolved.part
        let stl = try cadHeadMesh[id] ?? mockBuild(part)
        let stats = STLStats(binary: stl)
        let log = cadVersionLog[id] ?? []
        let seq = log.count + (log.isEmpty ? 1 : 0)
        let data = MockShapes.revisionJSON(design: id, name: part["name"] as? String ?? "Design",
                                           size: (stats?.size ?? []).map { ($0 * 10).rounded() / 10 },
                                           volumeCm3: ((stats?.volumeMm3 ?? 0) / 10).rounded() / 100, part: part)
        var obj = (try JSONSerialization.jsonObject(with: data) as? [String: Any]) ?? [:]
        let base = "/v1/cad/designs/\(id)/revisions/r\(seq)/export?format="
        obj["revision"] = "r\(seq)"
        obj["seq"] = seq
        obj["source"] = "customer"
        obj["intent"] = log.last?["intent"] as? String
        obj["files"] = ["stl": base + "stl", "3mf": base + "3mf", "step": base + "step", "glb": base + "glb"]
        obj["variables"] = resolved.variables
        return try CadRevision.decode(JSONSerialization.data(withJSONObject: obj))
    }

    // MARK: Designs

    func cadDesign(id: String) async throws -> CadDesignDetail {
        guard let s = cadCreated.first(where: { $0.id == id }) else { throw HubError.notFound }
        let obj: [String: Any] = ["id": id, "name": s.name, "head": s.head, "revisions": cadVersionLog[id] ?? []]
        return try HubCoding.decode(CadDesignDetail.self, from: JSONSerialization.data(withJSONObject: obj))
    }

    func changeCadDesign(design: String, parent: String?, change: CadChange, intent: String?) async throws -> CadRevision {
        cadChangeCalls.append((design, parent, change.json))
        if let cadChangeFailure { throw cadChangeFailure }
        guard let i = cadCreated.firstIndex(where: { $0.id == design }), i < cadCreatedParts.count else { throw HubError.notFound }
        var part = cadCreatedParts[i]
        var ops = part["ops"] as? [[String: Any]] ?? []
        func refuse(_ m: String) -> HubError { HubError.server(status: 422, message: m) }
        let sentence: String
        switch change {
        case .add(let new):
            ops += new.map { $0.mapValues(\.json) }
            sentence = "Added \(new.count == 1 ? "a step" : "\(new.count) steps")."
        case .remove(let ids):
            for id in ids where !ops.contains(where: { $0["id"] as? String == id }) {
                throw refuse("There is no step called '\(id)' in this part to remove. Adjust the change and try again. Nothing was saved.")
            }
            ops.removeAll { ids.contains($0["id"] as? String ?? "") }
            sentence = "Removed \(ids.joined(separator: ", "))."
        case .set(let values):
            for (key, v) in values.sorted(by: { $0.key < $1.key }) {
                let sid = String(key.prefix(while: { $0 != "." })), tail = String(key.dropFirst(sid.count + 1))
                if sid == "var" {
                    // A variable given a number (a number replaces a formula), as the hub's `var.<name>`.
                    var vars = part["variables"] as? [[String: Any]] ?? []
                    guard let vi = vars.firstIndex(where: { $0["name"] as? String == tail }) else {
                        throw refuse("There is no variable called '\(tail)' in this part. Nothing was saved.")
                    }
                    vars[vi] = ["name": tail, "value": v.json]
                    part["variables"] = vars
                    continue
                }
                guard let k = ops.firstIndex(where: { $0["id"] as? String == sid }) else {
                    throw refuse("There is nothing called '\(key)' in this part to change. Adjust the change and try again. Nothing was saved.")
                }
                if tail.hasPrefix("params.") {
                    var p = ops[k]["params"] as? [String: Any] ?? [:]
                    p[String(tail.dropFirst(7))] = v.json
                    ops[k]["params"] = p
                } else {
                    guard ops[k][tail] != nil else {
                        throw refuse("There is nothing called '\(key)' in this part to change. Adjust the change and try again. Nothing was saved.")
                    }
                    ops[k][tail] = v.json
                }
            }
            sentence = "Changed \(values.keys.sorted().joined(separator: ", "))."
        case .replace(let new, let name, let variables, let links):
            if let variables { part["variables"] = variables.map(\.json) }
            if let links { part["links"] = links }
            // As the hub: the whole list, and a history sentence saying what moved.
            let oldIDs = ops.compactMap { $0["id"] as? String }, newIDs = new.compactMap { $0["id"]?.string }
            var words: [String] = []
            let added = newIDs.filter { !oldIDs.contains($0) }, removed = oldIDs.filter { !newIDs.contains($0) }
            if !added.isEmpty { words.append("added " + added.joined(separator: ", ")) }
            if !removed.isEmpty { words.append("removed " + removed.joined(separator: ", ")) }
            if oldIDs.filter(newIDs.contains) != newIDs.filter(oldIDs.contains) { words.append("put the steps in a new order") }
            ops = new.map { $0.mapValues(\.json) }
            if let name, !name.isEmpty { part["name"] = name }
            let joined = words.isEmpty ? "saved the steps" : words.joined(separator: "; ")
            sentence = joined.prefix(1).uppercased() + joined.dropFirst() + "."
        }
        part["ops"] = ops
        let stl = try mockBuild(part)
        part = MockCadVariables.resolve(part).part          // stored with every linked number written in, as the hub stores it
        let seq = (cadVersionLog[design]?.count ?? 1) + 1
        cadCreatedParts[i] = part
        cadVersionParts[design, default: []].append(part)
        cadHeadMesh[design] = stl
        cadVersionLog[design, default: []].append(mockVersionRecord(seq: seq, intent: intent ?? sentence, name: cadCreated[i].name, stl: stl))
        cadCreated[i] = CadDesignSummary(id: design, name: cadCreated[i].name, head: "r\(seq)", revisions: seq)
        return try mockRevision(design: design)
    }

    func addCadAsset(design: String, data: Data) async throws -> CadAsset {
        cadAssetCalls.append((design, data.count))
        guard cadCreated.contains(where: { $0.id == design }) else { throw HubError.notFound }
        guard data.count <= 1_048_576 else { throw HubError.server(status: 413, message: "That picture is over 1 MB. Use a smaller picture, or an SVG.") }
        let sha = String(repeating: String(format: "%02x", data.count % 251), count: 32)
        return CadAsset(asset: sha, kind: data.prefix(4) == Data([0x89, 0x50, 0x4E, 0x47]) ? "png" : "jpeg", bytes: data.count)
    }

    func cadExport(design: String, revision: String, format: String) async throws -> Data {
        cadExportCalls.append((design, revision, format))
        guard cadCreated.contains(where: { $0.id == design }) else { throw HubError.notFound }
        if format == "stl" {
            if let m = cadHeadMesh[design] { return m }
            guard let i = cadCreated.firstIndex(where: { $0.id == design }) else { throw HubError.notFound }
            return try mockBuild(cadCreatedParts[i])
        }
        return Data("mock \(format) file".utf8)
    }

    func cadPrintTime(design: String, revision: String) async throws -> CadJobInfo {
        cadPrintTimeCalls.append((design, revision))
        guard cadCreated.contains(where: { $0.id == design }) else { throw HubError.notFound }
        cadJobPolls = 0
        return try Self.job(state: "queued", sentence: nil)
    }

    func cadJob(id: String) async throws -> CadJobInfo {
        cadJobPolls += 1
        if cadJobPolls < 2 { return try Self.job(state: "running", sentence: nil) }
        return try Self.job(state: "done", sentence: "The slicer says it will take 1 h 12 min.")
    }

    private static func job(state: String, sentence: String?) throws -> CadJobInfo {
        let time: [String: Any] = sentence == nil
            ? ["status": "unknown", "seconds": NSNull(), "hours": NSNull(), "within_limit": NSNull(), "sentence": "Not measured yet."]
            : ["status": "pass", "seconds": 4320, "hours": 1.2, "within_limit": NSNull(), "sentence": sentence!]
        let obj: [String: Any] = ["job_id": "mock-job", "kind": "print_time", "state": state, "message": "", "elapsed_s": 1.0,
                                  "items": [["label": "Revision", "revision": "r1", "print_time": time]]]
        return try HubCoding.decode(CadJobInfo.self, from: JSONSerialization.data(withJSONObject: obj))
    }
}
