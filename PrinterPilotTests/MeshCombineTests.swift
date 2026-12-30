import XCTest
@testable import PrinterPilot

/// "Cut into or add onto" a Library model on the phone: the client for the hub's `POST /v1/cad/mesh` (`meshwork.py` `combine`),
/// which had none anywhere. The result is a NEW Library model; the original is untouched.
///
/// Field names below are the hub's, read from `meshwork.combine` and `mesh_child._primitive`, not guessed.
@MainActor
final class MeshCombineTests: XCTestCase {
    /// The shape `combine` returns: `{model, summary, notes, editable:false, kind:"mesh", mesh_note, measured}`.
    private static let resultJSON = """
    {"model":{"detail":"STL file, 1 MB. In your PrinterPilot folder.","id":"m-5e1f","kind":"model","location":"folder",
      "name":"Cube (cut)","path":"/x/PrinterPilot/Cube (cut).stl"},
     "summary":"I cut into Cube, which removed 0.4 cm³. The new model is 20 x 20 x 20 mm and it is in your Library as a new file; the original is untouched.",
     "notes":["Cutting split the model into 2 separate pieces."],"editable":false,"kind":"mesh",
     "mesh_note":"\(MeshCombine.hubMeshWords)",
     "measured":{"size_mm":[20.0,20.0,20.0],"volume_mm3":7600.5,"volume_change_mm3":-392.7,"pieces":2,"triangles":412}}
    """

    private func canonical(_ o: [String: Any]) throws -> String {
        String(decoding: try JSONSerialization.data(withJSONObject: o, options: [.sortedKeys]), as: UTF8.self)
    }

    private func http(_ handler: @escaping (URLRequest, Data?) -> StubURLProtocol.Reply) -> HTTPHubClient {
        StubURLProtocol.reset()
        StubURLProtocol.handler = handler
        return HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
    }

    private func cylinderCut() -> MeshCombine.Draft {
        MeshCombine.Draft(op: "cut", toolKind: "shape", shape: "cylinder", diameter: "5", through: true, axis: "z")
    }

    // MARK: the request body is the hub's

    /// MUTATION: in `MeshTool.json` rename `diameter_mm` to `diameter`, or send `through` as the text "true" -> the hub reads no size.
    func testACutWithACylinderBuildsExactlyTheBodyTheHubReads() throws {
        var d = cylinderCut()
        d.atX = "3"; d.atZ = "-1.5"
        let r = try MeshCombine.request(baseId: "m-cube", draft: d, name: "Cube with a hole")
        XCTAssertEqual(try canonical(r.body), try canonical([
            "op": "cut", "base": ["model": "m-cube"], "name": "Cube with a hole",
            "tool": ["shape": "cylinder", "diameter_mm": 5.0, "through": true, "axis": "z"] as [String: Any],
            "at": ["x": 3.0, "z": -1.5],
        ] as [String: Any]))
    }

    /// MUTATION: in `MeshCombine.request` make `.model` use `["shape": id]`, or drop `rest_on` -> the other model or the stand-on-top is lost.
    func testAnAddOfAnotherModelBuildsExactlyTheBodyTheHubReads() throws {
        let d = MeshCombine.Draft(op: "add", toolKind: "model", toolModelId: "m-ring", atZ: "2", restOnTop: true, baseScale: "1.5", toolScale: "0.5")
        let r = try MeshCombine.request(baseId: "m-cube", draft: d, name: "  ")
        XCTAssertEqual(try canonical(r.body), try canonical([
            "op": "add", "base": ["model": "m-cube"], "tool": ["model": "m-ring"], "at": ["z": 2.0], "rest_on": "top",
            "base_scale": 1.5, "tool_scale": 0.5,
        ] as [String: Any]))
    }

    func testABoxASphereAndAnOpenEndedCylinderSendOnlyTheSizesTheirShapeUses() throws {
        let box = try MeshCombine.request(baseId: "b", draft: MeshCombine.Draft(shape: "box", width: "4", depth: "6", height: "9", axis: "x"), name: "")
        XCTAssertEqual(try canonical(box.body), try canonical([
            "op": "cut", "base": ["model": "b"],
            "tool": ["shape": "box", "width_mm": 4.0, "depth_mm": 6.0, "height_mm": 9.0, "axis": "x"] as [String: Any]] as [String: Any]))
        // A ball has no direction and no "through"; a stale axis/through from a cylinder must not leak into it.
        let ball = try MeshCombine.request(baseId: "b", draft: MeshCombine.Draft(op: "add", shape: "sphere", diameter: "8", through: true, axis: "y"), name: "")
        XCTAssertEqual(try canonical(ball.body), try canonical([
            "op": "add", "base": ["model": "b"], "tool": ["shape": "sphere", "diameter_mm": 8.0] as [String: Any]] as [String: Any]))
        // Not through: the length is sent, and "through" is left out (the hub's default).
        let blind = try MeshCombine.request(baseId: "b", draft: MeshCombine.Draft(shape: "cylinder", diameter: "3", height: "7"), name: "")
        XCTAssertEqual((blind.body["tool"] as? [String: Any])?["height_mm"] as? Double, 7)
        XCTAssertNil((blind.body["tool"] as? [String: Any])?["through"])
    }

    // MARK: bad numbers are refused in a sentence, before any request

    /// MUTATION: in `MeshCombine.number` use `Double(t) ?? 0` -> "abc" is sent as 0 and the hub is asked.
    func testABadNumberIsRefusedInASentenceAndNothingIsSent() async throws {
        let hub = MockHub(ticking: false)
        let m = ModelWorkModel(hub: { hub })
        await m.loadLibrary()
        m.choose(try XCTUnwrap(m.library.models.first { $0.id == "model-benchy" }))
        m.meshDraft = cylinderCut()
        m.meshDraft.diameter = "five"
        await m.combine()
        XCTAssertEqual(m.meshError, "“five” is not a number. Say how wide the cylinder is, in millimetres.")
        m.meshDraft.diameter = "5"; m.meshDraft.atY = "1,5"
        await m.combine()
        XCTAssertEqual(m.meshError, "“1,5” is not a number. Say how far to move it along y, in millimetres, or leave it empty.")
        m.meshDraft.atY = ""; m.meshDraft.through = false
        await m.combine()
        XCTAssertEqual(m.meshError, "Say how long the cylinder is, in millimetres, or choose right through.")
        m.meshDraft.toolKind = "model"
        await m.combine()
        XCTAssertEqual(m.meshError, "Choose the model to cut with.")
        let sent = await hub.meshCombineRequests
        XCTAssertTrue(sent.isEmpty, "a refusal here must send nothing")
        XCTAssertNil(m.meshDone)
    }

    // MARK: the answer, and the screen moving onto the new model

    func testTheRealResponseDecodesAndOnlyTheNumbersTheHubGaveAreDrawn() throws {
        let r = try HubCoding.decode(MeshCombineResult.self, from: Data(Self.resultJSON.utf8))
        XCTAssertEqual(r.model?.name, "Cube (cut)")
        XCTAssertEqual(r.editable, false)
        XCTAssertEqual(r.kind, "mesh")
        XCTAssertEqual(r.meshNote, MeshCombine.hubMeshWords)
        XCTAssertEqual(r.measured, MeshMeasured(sizeMm: [20, 20, 20], volumeMm3: 7600.5, volumeChangeMm3: -392.7, pieces: 2, triangles: 412))
        XCTAssertEqual(MeshCombine.measuredLines(r.measured),
                       ["Size: 20.0 × 20.0 × 20.0 mm", "Volume: 7.6 cm³", "Volume changed by -0.4 cm³", "2 separate pieces", "412 faces"])
        // The hub sends only the keys it has: nothing is made up for the rest.
        let partial = try HubCoding.decode(MeshCombineResult.self, from: Data(#"{"model":{"id":"m-1","name":"A"},"measured":{"volume_change_mm3":-10.0}}"#.utf8))
        XCTAssertEqual(MeshCombine.measuredLines(partial.measured), ["Volume changed by -0.0 cm³"])
        XCTAssertEqual(MeshCombine.measuredLines(nil), [])
    }

    /// MUTATION: in `ModelWorkModel.combine` leave `chosen = d.saved` out -> a further change applies to the original.
    func testMakingItSavesANewModelAndTheScreenMovesOntoItWithItsPicture() async throws {
        let hub = MockHub(ticking: false)
        let m = ModelWorkModel(hub: { hub })
        await m.loadLibrary()
        m.choose(try XCTUnwrap(m.library.models.first { $0.id == "model-benchy" }))
        m.meshDraft = cylinderCut()
        m.meshName = "Benchy with a hole"
        await m.combine()
        XCTAssertNil(m.meshError)
        let d = try XCTUnwrap(m.meshDone)
        XCTAssertEqual(d.saved.name, "Benchy with a hole")
        XCTAssertEqual(d.text, "Saved as “Benchy with a hole” in your Library. Your original, “3DBenchy”, is untouched.")
        XCTAssertEqual(m.chosen?.id, d.saved.id)
        XCTAssertNotEqual(d.saved.id, "model-benchy")
        XCTAssertEqual(d.saved.format, "STL")
        XCTAssertNotNil(d.saved.path, "the new model carries its path, so it has a picture")
        XCTAssertEqual(d.meshNote, MeshCombine.hubMeshWords, "the hub's own mesh note is shown after")
        XCTAssertNil(m.view, "what was read of the old model is stale")
        let sent = await hub.meshCombineRequests
        XCTAssertEqual(sent.count, 1)
        XCTAssertEqual(sent[0].baseId, "model-benchy")
        let lib = try await hub.library()
        XCTAssertTrue(lib.contains { $0.id == "model-benchy" }, "the original is still there")
        XCTAssertTrue(lib.contains { $0.id == d.saved.id })
    }

    // MARK: the real client, and a refusal

    /// MUTATION: in `HTTPHubClient.meshCombine` post to `/v1/cad/model/edit`, or change the method to PUT.
    func testTheHTTPClientHitsPostCadMeshWithTheBodyAndALongTimeout() async throws {
        let c = http { _, _ in .init(201, Self.resultJSON) }
        let req = try MeshCombine.request(baseId: "m-cube", draft: cylinderCut(), name: "")
        let r = try await c.meshCombine(req)
        XCTAssertEqual(r.model?.id, "m-5e1f")
        let seen = StubURLProtocol.seen
        XCTAssertEqual(seen.map { "\($0.request.httpMethod ?? "") \($0.request.url?.path ?? "")" }, ["POST /v1/cad/mesh"])
        let body = StubURLProtocol.json(seen[0].body)
        XCTAssertEqual(body["op"] as? String, "cut")
        XCTAssertEqual(body["base"] as? [String: String], ["model": "m-cube"])
        XCTAssertEqual((body["tool"] as? [String: Any])?["shape"] as? String, "cylinder")
        XCTAssertGreaterThanOrEqual(seen[0].request.timeoutInterval, 300, "up to two minutes behind other model jobs; 15 s would give up on a job the hub finishes")
        XCTAssertEqual(seen[0].request.value(forHTTPHeaderField: "Authorization"), "Bearer t")
    }

    /// MUTATION: in `ModelWorkModel.meshWords` replace `HubStore.describe(e)` with a canned "It failed." -> the reason and fix are lost.
    func testTheHubsRefusalIsShownWordForWordReasonThenFix() async throws {
        let reason = "The cutter does not touch the model, so nothing was cut."
        let fix = "Move it so it overlaps the model; its position is measured from the middle of the model."
        let c = http { _, _ in .init(422, #"{"fix":"\#(fix)","kind":"nothing_changed","reason":"\#(reason)"}"#) }
        let m = ModelWorkModel(hub: { c })
        m.choose(ModelWork.Choice(id: "m-1", name: "Cube", format: "STL", detail: "", problem: nil))
        m.meshDraft = cylinderCut()
        await m.combine()
        XCTAssertEqual(m.meshError, "\(reason) \(fix)")
        XCTAssertNil(m.meshDone)
        XCTAssertEqual(m.chosen?.id, "m-1", "a refused attempt leaves the screen on the model it was on")
    }

    func testAnOldHubAndAnAppThatStoppedWaitingAreSaidInWords() async {
        XCTAssertEqual(ModelWorkModel.meshWords(HubError.notFound), MeshCombine.tooOld)
        XCTAssertEqual(ModelWorkModel.meshWords(HubError.transport("The request timed out.")), MeshCombine.noAnswer)
        XCTAssertTrue(MeshCombine.noAnswer.contains("Look in your Library before trying again"))
    }

    // MARK: the flattening is said BEFORE committing

    /// MUTATION: delete `MeshCombine.flattenWarning` from `MeshCombineSection.form`, or move it below the "Make it" button.
    func testTheFlatteningIsSaidOnTheScreenBeforeTheButtonThatCommits() throws {
        XCTAssertTrue(MeshCombine.flattenWarning.contains("single mesh"))
        XCTAssertTrue(MeshCombine.flattenWarning.contains("colours"))
        XCTAssertTrue(MeshCombine.flattenWarning.contains("original stays exactly as it is"))
        // The view is drawn from these constants; this reads the view's source to pin that both are on it and come before "Make it".
        let src = try String(contentsOfFile: URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("PrinterPilot/Features/Make/ModelWorkView.swift").path, encoding: .utf8)
        let warn = try XCTUnwrap(src.range(of: "MeshCombine.flattenWarning"))
        let hubWords = try XCTUnwrap(src.range(of: "MeshCombine.hubMeshWords"))
        let make = try XCTUnwrap(src.range(of: "\"meshMake\""))
        XCTAssertLessThan(warn.lowerBound, make.lowerBound)
        XCTAssertLessThan(hubWords.lowerBound, make.lowerBound)
    }

    /// The hub's `MESH_WORDS` is copied into the app (it is shown before the hub has been asked anything). This fails if the hub's
    /// wording moves. Skipped where the hub source is not on disk (a device).
    func testTheHubWordsShownBeforeTheTapAreTheHubsOwn() throws {
        let hubSrc = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("hub/printerpilot_hub/cad/meshwork.py")
        guard let text = try? String(contentsOf: hubSrc, encoding: .utf8) else { throw XCTSkip("the hub source is not on this machine") }
        // The Python is two adjacent string literals; join them the way Python does.
        let start = try XCTUnwrap(text.range(of: "MESH_WORDS = ("))
        let rest = text[start.upperBound...]
        let end = try XCTUnwrap(rest.range(of: ")\n"))
        let literal = rest[..<end.lowerBound].components(separatedBy: "\n")
            .compactMap { line -> String? in
                guard let a = line.firstIndex(of: "\""), let b = line.lastIndex(of: "\""), a < b else { return nil }
                return String(line[line.index(after: a)..<b])
            }.joined()
        XCTAssertEqual(MeshCombine.hubMeshWords, literal)
    }
}
