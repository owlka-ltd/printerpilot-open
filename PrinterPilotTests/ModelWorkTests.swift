import XCTest
@testable import PrinterPilot

/// "Look inside a model" and "change a part" on the phone: the port of the Mac app's `desktop/src-tauri/src/modelwork.rs`
/// (its unit tests and its wire fixture `tests/fixtures/modelwork_wire.json` are where the numbers and sentences below come from).
///
/// The Mac must never have a capability the phone lacks.
@MainActor
final class ModelWorkTests: XCTestCase {
    // MARK: fixtures (shapes taken from the Mac's wire fixture / the hub's own responses)

    /// A trimmed `inspect` answer: three parts. Part 2 is a real-shaped part with gaps (the hub withholds its volume).
    private static let inspectJSON = """
    {"frame":"plate","summary":"Garden gnome (as it sits on the plate): 3 parts.","report":{
      "all_watertight":false,"file":"Garden gnome","format":"3mf","frame":"plate","part_count":3,"printing_part_count":2,
      "triangles":1500,"saved_by":"BambuStudio-02.08.03.66","slicer_version":"2.8.3.66","slicer_cli_would_refuse":true,
      "bbox_plate_mm":{"min":[68.0,46.676,0.0],"max":[188.0,209.324,10.554],"size":[120.0,162.648,10.554]},
      "filament_colours":["#FFFFFF","#BDA071"],
      "colours_used":{"1":{"area_plate_mm2":15952.68,"colour":"#FFFFFF","triangles":1000},"unassigned":{"triangles":3}},
      "notes":["Bambu Studio recorded part of this model as imported from inches."],"warnings":[],
      "parts":[
        {"index":1,"name":"Lebkuchenmann v4-SOLID-1","role":"normal_part","printable":true,"triangles":1000,"watertight":true,
         "volume_plate_mm3":67314.943,"extruder":1,"colour":"#FFFFFF","open_edges":0,"non_manifold_edges":0,"inconsistent_edges":0,
         "area_is_approximate":false,"split_painted_triangles":0,
         "bbox_plate_mm":{"min":[68.0,46.676,0.0],"max":[188.0,209.324,6.94],"size":[120.0,162.648,6.94]},
         "colours_used":{"1":{"area_plate_mm2":13859.21,"colour":"#FFFFFF","triangles":600},"2":{"area_plate_mm2":10563.6,"colour":"#BDA071","triangles":400}}},
        {"index":2,"name":"Button","role":"normal_part","printable":true,"triangles":300,"watertight":false,"open_edges":4,
         "non_manifold_edges":1,"inconsistent_edges":0,"area_is_approximate":true,"split_painted_triangles":2,"extruder":2,"colour":"#BDA071",
         "bbox_plate_mm":{"min":[133.0,173.0,6.9],"max":[143.0,183.0,10.5],"size":[10.12,10.12,3.614]},"colours_used":{}},
        {"index":3,"name":"Support blocker","role":"support_blocker","printable":false,"triangles":200,"watertight":true,"volume_plate_mm3":10.0}
      ]}}
    """

    private static let editJSON = """
    {"frame":"plate","model":{"detail":"3MF file, 3 MB. In your PrinterPilot folder.","id":"m-ece9afa317ca","kind":"model","location":"folder",
      "name":"Pencil topper","path":"/x/PrinterPilot/Pencil topper.3mf"},
     "notes":["A note from the child."],
     "summary":"I changed Garden gnome and saved the result as a new model in your Library; the original is untouched. 15 parts.",
     "report":{"all_watertight":true,"file":"Pencil topper","format":"3mf","frame":"plate","part_count":2,"triangles":10,
       "parts":[{"index":1,"name":"Lebkuchenmann v4-SOLID-1","role":"normal_part","printable":true,"watertight":true}]},
     "steps":[
      {"axis":"z","factor":9.4999972,"op":"scale","part":1,"zone_plate_mm":[3.46988029,4.77108535],
       "moved":[{"index":2,"name":"A","shift_plate_mm":11.06},{"index":3,"name":"B","shift_plate_mm":11.06}],
       "warnings":["1 triangles of the held colours touch the stretched colour where it moved."]},
      {"axis":"y","depth_plate_mm":50.18347,"end_plate_mm":133.8709,"entry_plate_mm":83.68743,"op":"hole","part":1,"shape":"hex",
       "size_mm":7.8,"volume_removed_plate_mm3":2661.839,"warnings":[]}]}
    """

    private func inspection() throws -> ModelInspection {
        try HubCoding.decode(ModelInspection.self, from: Data(Self.inspectJSON.utf8))
    }

    private func stretch() -> ModelWork.Draft {
        ModelWork.Draft(op: "scale", part: "1", axis: "z", by: "size", amount: "18", extruder: "2")
    }
    private func hexHole() -> ModelWork.Draft {
        ModelWork.Draft(op: "hole", part: "1", axis: "y", across: "128", up: "9", size: "7.8", shape: "hex", reach: "end", distance: "133.8709")
    }

    private func canonical(_ o: [String: Any]) throws -> String {
        String(decoding: try JSONSerialization.data(withJSONObject: o, options: [.sortedKeys]), as: UTF8.self)
    }

    private func http(_ handler: @escaping (URLRequest, Data?) -> StubURLProtocol.Reply) -> HTTPHubClient {
        StubURLProtocol.reset()
        StubURLProtocol.handler = handler
        return HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
    }

    // MARK: the inspection

    /// MUTATION: in `ModelWork.inspectView` change the `volume` fallback "Not given" to "0.0 cm³" -> the gap part shows a made-up number.
    func testTheHubsReportIsDrawnInTheNumbersItMeasured() throws {
        let v = ModelWork.inspectView(try inspection().report, modelName: "x")
        XCTAssertEqual(v.title, "Garden gnome")
        XCTAssertEqual(v.tiles.first { $0.id == "parts" }?.value, "2 print, 3 in all")
        XCTAssertEqual(v.tiles.first { $0.id == "size" }?.value, "120.0 × 162.6 × 10.6 mm")
        XCTAssertEqual(v.tiles.first { $0.id == "faces" }?.value, "1,500")
        XCTAssertEqual(v.tiles.first { $0.id == "volume" }?.value, "Not given", "a gap makes the hub withhold the total; it is not zero")
        XCTAssertEqual(v.tiles.first { $0.id == "watertight" }?.value, "Some parts are not watertight")
        XCTAssertEqual(v.subtitle, "Made in BambuStudio-02.08.03.66")
        XCTAssertEqual(v.slicerNote, "Saved by a newer Bambu Studio (2.8.3.66) than Orca's command line accepts; it needs a version stamp before slicing.")
        XCTAssertEqual(v.notes, ["Bambu Studio recorded part of this model as imported from inches."])
        XCTAssertEqual(v.colours.map(\.label), ["Extruder 1", "No colour assigned"])
        XCTAssertEqual(v.colours[0].area, "159.5 cm²")
        let body = v.parts[0], button = v.parts[1], blocker = v.parts[2]
        XCTAssertEqual(body.volume, "67.3 cm³")
        XCTAssertEqual(body.faces, "1,000 faces")
        XCTAssertEqual(body.bounds, "x 68.0 to 188.0 · y 46.7 to 209.3 · z 0.0 to 6.9 mm")
        XCTAssertEqual(button.volume, "Not given")
        XCTAssertEqual(button.gaps, "4 open edges, 1 edge shared by more than two faces")
        XCTAssertEqual(button.approximate, "Areas are approximate: 2 triangles are hand-painted.")
        XCTAssertEqual(blocker.role, "Support blocker")
    }

    /// MUTATION: make `LossyModelPart` rethrow instead of catching (use `[ModelPart]` for `ModelReport.parts`) -> the whole report fails to decode.
    func testOnePartTheAppCannotReadIsARowAndTheOthersStillDraw() throws {
        var obj = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(Self.inspectJSON.utf8)) as? [String: Any])
        var report = try XCTUnwrap(obj["report"] as? [String: Any])
        var parts = try XCTUnwrap(report["parts"] as? [Any])
        parts[1] = ["index": 2, "name": "Button", "triangles": "lots"]
        parts[2] = "not even an object"
        report["parts"] = parts; obj["report"] = report
        let i = try HubCoding.decode(ModelInspection.self, from: try JSONSerialization.data(withJSONObject: obj))
        let v = ModelWork.inspectView(i.report, modelName: "x")
        XCTAssertEqual(v.parts.count, 3)
        XCTAssertNil(v.parts[0].unreadable)
        XCTAssertEqual(v.parts[0].volume, "67.3 cm³", "the readable part still draws")
        XCTAssertEqual(v.parts[1].name, "Button")
        XCTAssertNotNil(v.parts[1].unreadable)
        XCTAssertEqual(v.parts[2].name, "Part 3")
        XCTAssertNotNil(v.parts[2].unreadable)
    }

    /// MUTATION: delete the `printable != false` / `role == "normal_part"` filter in `editForm` -> a modifier and a non-printed part are offered to stretch.
    func testOnlyOrdinaryPrintedPartsAreOfferedToChangeAndTheFormUsesTheModelsOwnColours() throws {
        let v = ModelWork.inspectView(try inspection().report, modelName: "x")
        let form = try XCTUnwrap(v.edit)
        XCTAssertEqual(form.parts.map(\.value), ["1", "2"])
        XCTAssertEqual(form.parts[0].label, "1. Lebkuchenmann v4-SOLID-1")
        XCTAssertEqual(form.extruders.map(\.label), ["Extruder 1 (#FFFFFF)", "Extruder 2 (#BDA071)"])
        XCTAssertEqual(form.maxSteps, 8)
        XCTAssertEqual(form.axes.first { $0.value == "y" }?.acrossLabel, "Centre along x (mm)")
        XCTAssertNil(v.cannotEdit)
    }

    /// MUTATION: in `inspectView` drop the `format == "3mf"` condition on `edit` -> an STL is offered an edit form.
    func testAnSTLIsLookedInsideButOffersNoEditAndSaysWhy() async throws {
        let hub = MockHub(ticking: false)
        let m = ModelWorkModel(hub: { hub })
        await m.loadLibrary()
        let stl = try XCTUnwrap(m.library.models.first { $0.id == "model-benchy" })
        XCTAssertEqual(stl.format, "STL")
        m.choose(stl)
        await m.lookInside()
        let v = try XCTUnwrap(m.view)
        XCTAssertNil(v.edit)
        XCTAssertEqual(v.cannotEdit, "Only a 3MF model can be changed here, because an STL has no separate parts or colours to keep.")
        XCTAssertTrue(m.drafts.isEmpty)
        await m.make()
        let sent = await hub.modelEditRequests
        XCTAssertTrue(sent.isEmpty, "nothing is sent for an STL")
    }

    // MARK: the request

    /// MUTATION: in `ModelStep.json` rename `to_size_mm` to `to_size`, or in `buildSteps` read `across`/`up` into `at` in the other order -> this body differs.
    func testThePencilTopperTypedIntoTheFormIsTheRequestTheHubAccepted() throws {
        let steps = try ModelWork.buildSteps([stretch(), hexHole()])
        let sent = ModelEditRequest(modelId: "m-94dd13f6c4c7", name: "Pencil topper", steps: steps).body
        let expected: [String: Any] = [
            "base": ["model": "m-94dd13f6c4c7"], "name": "Pencil topper",
            "steps": [
                ["axis": "z", "op": "scale", "part": 1, "stretch_extruder": 2, "to_size_mm": 18.0] as [String: Any],
                ["at": [128.0, 9.0], "axis": "y", "end_mm": 133.8709, "op": "hole", "part": 1, "shape": "hex", "size_mm": 7.8] as [String: Any],
            ],
        ]
        XCTAssertEqual(try canonical(sent), try canonical(expected))
    }

    /// MUTATION: in `ModelEditRequest.body` drop the `isEmpty` check -> a blank name is sent as "".
    func testANameIsSentOnlyWhenOneWasTyped() throws {
        let steps = try ModelWork.buildSteps([stretch()])
        XCTAssertNil(ModelEditRequest(modelId: "m", name: "", steps: steps).body["name"])
        XCTAssertNil(ModelEditRequest(modelId: "m", name: "   ", steps: steps).body["name"])
        XCTAssertEqual(ModelEditRequest(modelId: "m", name: "  Tall one ", steps: steps).body["name"] as? String, "Tall one")
    }

    /// MUTATION: in `ModelStep.json` send `zone: "auto"` / `direction: "+"` always -> the hub's own choice is overridden.
    func testWhatWasLeftAtTheHubsChoiceIsLeftOutOfTheRequest() throws {
        var plain = ModelWork.Draft(op: "scale", part: "1", axis: "z", by: "factor", amount: "1.5")
        XCTAssertEqual(try canonical(try ModelWork.buildSteps([plain])[0].json), #"{"axis":"z","factor":1.5,"op":"scale","part":1}"#)
        plain.zone = "uniform"
        XCTAssertEqual(try ModelWork.buildSteps([plain])[0].json["zone"] as? String, "uniform")
        var h = hexHole()
        h.reach = "depth"; h.distance = "5"; h.direction = "-"; h.wallExtruder = "3"
        let j = try ModelWork.buildSteps([h])[0].json
        XCTAssertEqual(j["direction"] as? String, "-")
        XCTAssertEqual(j["wall_extruder"] as? Int, 3)
        XCTAssertEqual(j["depth_mm"] as? Double, 5)
        XCTAssertNil(j["end_mm"], "depth or end, never both")
        h.direction = "+"
        XCTAssertNil(try ModelWork.buildSteps([h])[0].json["direction"], "+ is the hub's default")
    }

    /// MUTATION: in `ModelWork.number` accept `Double(t) ?? 0` -> "eighteen" becomes 0 and is sent.
    func testSomethingThatIsNotANumberIsSaidInASentenceAndNothingIsSent() async throws {
        var s = stretch(); s.amount = ""
        XCTAssertThrowsError(try ModelWork.buildSteps([s])) {
            XCTAssertEqual(($0 as? ModelWork.Refusal)?.message, "Change 1: Say how long, in millimetres, the part should be along that axis.")
        }
        s.amount = "eighteen"
        let said = "Change 1: “eighteen” is not a number. Say how long, in millimetres, the part should be along that axis."
        XCTAssertThrowsError(try ModelWork.buildSteps([s])) { XCTAssertEqual(($0 as? ModelWork.Refusal)?.message, said) }
        var h = hexHole(); h.up = "9,5"
        XCTAssertThrowsError(try ModelWork.buildSteps([stretch(), h])) {
            XCTAssertTrue(($0 as? ModelWork.Refusal)?.message.hasPrefix("Change 2: “9,5” is not a number.") == true)
        }
        for bad in ["NaN", "inf", "-inf", "1e999"] {
            var x = stretch(); x.amount = bad
            XCTAssertThrowsError(try ModelWork.buildSteps([x]), "\(bad) is not a size")
        }
        // and through the screen: the refusal is shown and the hub is never asked
        let hub = MockHub(ticking: false)
        let m = ModelWorkModel(hub: { hub })
        await m.loadLibrary()
        m.choose(try XCTUnwrap(m.library.models.first { $0.id == "model-gridfinity" }))
        await m.lookInside()
        m.drafts[0].amount = "eighteen"
        await m.make()
        XCTAssertEqual(m.editError, said)
        let sent = await hub.modelEditRequests
        XCTAssertTrue(sent.isEmpty, "a bad number is refused before any request")
        XCTAssertNil(m.done)
    }

    /// MUTATION: delete the `drafts.count > maxSteps` guard in `buildSteps`, or the empty-list guard.
    func testAnIncompleteFormIsRefusedBeforeTheHubIsAsked() {
        func msg(_ d: [ModelWork.Draft]) -> String? { do { _ = try ModelWork.buildSteps(d); return nil } catch { return (error as? ModelWork.Refusal)?.message } }
        XCTAssertEqual(msg([]), "Add at least one change.")
        var s = stretch(); s.axis = ""
        XCTAssertEqual(msg([s]), "Change 1: choose an axis, x, y or z.")
        s = stretch(); s.op = "melt"
        XCTAssertEqual(msg([s]), "Change 1: choose whether to stretch a part or cut a hole.")
        var h = hexHole(); h.reach = ""
        XCTAssertTrue(msg([h])?.contains("how deep the hole goes or where it stops") == true)
        s = stretch(); s.part = "the body"
        XCTAssertTrue(msg([s])?.contains("is not a whole number") == true)
        XCTAssertTrue(msg(Array(repeating: stretch(), count: 9))?.hasPrefix("That is more than 8 changes at once.") == true)
        XCTAssertNil(msg(Array(repeating: stretch(), count: 8)))
        // how big is the verbs' to judge: a zero or a negative is sent for the hub to refuse in its words
        s = stretch(); s.amount = "0"
        XCTAssertNil(msg([s]))
    }

    // MARK: the answer

    /// MUTATION: in `editDone` drop `path: item.path, kind: format.lowercased()` from the `Choice` -> the new model has no picture until the Library reloads.
    func testTheSavedModelCarriesItsPathAndKindSoItsPictureShowsAtOnce() throws {
        let r = try HubCoding.decode(ModelEditResult.self, from: Data(Self.editJSON.utf8))
        let d = try ModelWork.editDone(r, originalName: "Garden gnome").get()
        XCTAssertEqual(d.saved.path, "/x/PrinterPilot/Pencil topper.3mf")
        XCTAssertEqual(d.saved.kind, "3mf")
        XCTAssertEqual(d.saved.format, "3MF")
    }

    /// MUTATION: in `editDone` build `text` from the original's name only, or drop `hubSummary: r.summary`.
    func testASavedEditNamesTheNewModelShowsTheHubsSummaryAndTellsEachStepBack() throws {
        let r = try HubCoding.decode(ModelEditResult.self, from: Data(Self.editJSON.utf8))
        let d = try ModelWork.editDone(r, originalName: "Garden gnome").get()
        XCTAssertEqual(d.title, "Saved as a new model")
        XCTAssertEqual(d.text, "Saved as “Pencil topper” in your Library. Your original, “Garden gnome”, is untouched.")
        XCTAssertEqual(d.saved.id, "m-ece9afa317ca")
        XCTAssertEqual(d.saved.name, "Pencil topper")
        XCTAssertTrue(try XCTUnwrap(d.hubSummary).hasPrefix("I changed Garden gnome and saved the result as a new model"))
        XCTAssertEqual(d.lines[0].text, "Stretched Lebkuchenmann v4-SOLID-1 along z: the band from 3.5 to 4.8 mm was made 9.50 times longer. 2 parts attached to it moved 11.1 mm along z to stay on.")
        XCTAssertEqual(d.lines[0].warnings, ["1 triangles of the held colours touch the stretched colour where it moved."])
        XCTAssertEqual(d.lines[1].text, "Cut a hexagonal hole into Lebkuchenmann v4-SOLID-1, 7.8 mm across the flats, from 83.7 to 133.9 mm along y (50.2 mm deep). It took out 2.7 cm³.")
        XCTAssertTrue(d.result.notes.contains("A note from the child."))
    }

    /// MUTATION: make `editDone` return `.failure("The change failed")` for a missing report -> it claims failure though the hub may have saved.
    func testAnAnswerTheAppCannotReadNeverSaysTheEditFailed() throws {
        let r = try HubCoding.decode(ModelEditResult.self, from: Data(#"{"summary":"x"}"#.utf8))
        guard case .failure(let f) = ModelWork.editDone(r, originalName: "m") else { return XCTFail("an answer with no report is an error") }
        XCTAssertTrue(f.message.contains("If it saved the change, the new model is in your Library."), f.message)
        XCTAssertFalse(f.message.lowercased().contains("failed"))
    }

    // MARK: the flow, against the demo hub

    /// MUTATION: make `choose` call the hub (inspect), or have `loadLibrary` inspect the first model -> the call log is not empty before the tap.
    func testNothingIsAskedOfTheHubUntilTheTapThatAsks() async throws {
        let hub = MockHub(ticking: false)
        let m = ModelWorkModel(hub: { hub })
        await m.loadLibrary()
        m.choose(try XCTUnwrap(m.library.models.first { $0.id == "model-gridfinity" }))
        var calls = await hub.modelInspectCalls
        XCTAssertTrue(calls.isEmpty, "choosing a model reads nothing")
        await m.lookInside()
        calls = await hub.modelInspectCalls
        XCTAssertEqual(calls, ["model-gridfinity"])
        XCTAssertEqual(m.view?.parts.map(\.name), ["Body", "Lid"], "the demo hub's two-part model")
        let edits = await hub.modelEditRequests
        XCTAssertTrue(edits.isEmpty)
    }

    /// MUTATION: in `ModelWorkModel.make` leave `chosen = d.saved` out -> a further change applies to the original.
    func testMakingAChangeSavesANewModelAndTheScreenMovesOntoIt() async throws {
        let hub = MockHub(ticking: false)
        let m = ModelWorkModel(hub: { hub })
        await m.loadLibrary()
        m.choose(try XCTUnwrap(m.library.models.first { $0.id == "model-gridfinity" }))
        await m.lookInside()
        m.drafts[0].amount = "30"
        m.newName = "Taller lid"
        await m.make()
        XCTAssertNil(m.editError)
        let d = try XCTUnwrap(m.done)
        XCTAssertEqual(d.saved.name, "Taller lid")
        XCTAssertTrue(d.text.contains("“Taller lid”"))
        XCTAssertEqual(m.chosen?.id, d.saved.id)
        let sent = await hub.modelEditRequests
        XCTAssertEqual(sent.count, 1)
        XCTAssertEqual(sent[0].modelId, "model-gridfinity")
        XCTAssertEqual(try canonical(sent[0].body), try canonical(["base": ["model": "model-gridfinity"], "name": "Taller lid",
                                                                   "steps": [["axis": "z", "op": "scale", "part": 1, "to_size_mm": 30.0] as [String: Any]]]))
        let lib = try await hub.library()
        XCTAssertTrue(lib.contains { $0.id == "model-gridfinity" }, "the original is still there")
        XCTAssertTrue(lib.contains { $0.id == d.saved.id }, "and the new model is in the Library")
    }

    // MARK: the real client, and a refusal

    /// MUTATION: in `HTTPHubClient.modelEdit` post to `/v1/cad/model/inspect`, or change the method to PUT.
    func testTheHTTPClientHitsTheTwoRoutesWithTheBodiesTheHubTakes() async throws {
        let c = http { req, _ in
            req.url?.path == "/v1/cad/model/inspect" ? .init(200, Self.inspectJSON) : .init(201, Self.editJSON)
        }
        let i = try await c.modelInspect(modelId: "m-94dd13f6c4c7")
        XCTAssertEqual(i.report.partCount, 3)
        let steps = try ModelWork.buildSteps([stretch(), hexHole()])
        let e = try await c.modelEdit(ModelEditRequest(modelId: "m-94dd13f6c4c7", name: "Pencil topper", steps: steps))
        XCTAssertEqual(e.model?.name, "Pencil topper")
        let seen = StubURLProtocol.seen
        XCTAssertEqual(seen.map { "\($0.request.httpMethod ?? "") \($0.request.url?.path ?? "")" },
                       ["POST /v1/cad/model/inspect", "POST /v1/cad/model/edit"])
        XCTAssertEqual(StubURLProtocol.json(seen[0].body)["base"] as? [String: String], ["model": "m-94dd13f6c4c7"])
        XCTAssertEqual(StubURLProtocol.json(seen[1].body)["name"] as? String, "Pencil topper")
        XCTAssertEqual((StubURLProtocol.json(seen[1].body)["steps"] as? [[String: Any]])?.count, 2)
        XCTAssertGreaterThanOrEqual(seen[1].request.timeoutInterval, 300, "these take minutes; the ordinary 15 s would give up on a job the hub finishes")
        XCTAssertEqual(seen[1].request.value(forHTTPHeaderField: "Authorization"), "Bearer t")
    }

    /// MUTATION: in `ModelWorkModel.editWords` replace `HubStore.describe(e)` with a canned "The change failed." -> the reason and fix are lost.
    func testTheHubsRefusalIsShownWordForWordReasonThenFix() async throws {
        let reason = "Give either how deep the hole goes or where it ends, not both and not neither."
        let fix = "Nothing was saved and your original model is untouched."
        let c = http { req, _ in
            req.url?.path == "/v1/cad/model/inspect" ? .init(200, Self.inspectJSON)
                : .init(422, #"{"fix":"\#(fix)","kind":"refused","reason":"\#(reason)"}"#)
        }
        let m = ModelWorkModel(hub: { c })
        m.choose(ModelWork.Choice(id: "m-1", name: "Garden gnome", format: "3MF", detail: "", problem: nil))
        await m.lookInside()
        m.drafts[0].amount = "18"
        await m.make()
        XCTAssertEqual(m.editError, "\(reason) \(fix)")
        XCTAssertNil(m.done)
        // the same, for inspect
        let c2 = http { _, _ in .init(422, #"{"fix":"It may have been moved or deleted on your Mac. Add it to your Library again.","kind":"bad_request","reason":"The file for the model to look at is no longer there."}"#) }
        let m2 = ModelWorkModel(hub: { c2 })
        m2.choose(ModelWork.Choice(id: "m-gone", name: "Gone", format: "3MF", detail: "", problem: nil))
        await m2.lookInside()
        XCTAssertEqual(m2.viewError, "The file for the model to look at is no longer there. It may have been moved or deleted on your Mac. Add it to your Library again.")
    }

    // MARK: the Library and the way in from a file

    /// MUTATION: in `libraryView` drop the `path` nil branch -> a model whose file has gone vanishes instead of saying so; or count `.gcode` as a model.
    func testTheLibraryListsStlAnd3mfModelsCountsTheRestAndKeepsAModelWhoseFileHasGone() {
        let items = [
            LibraryItem(id: "a", name: "Cube", kind: "model", detail: "STL file", path: "/f/cube.stl"),
            LibraryItem(id: "b", name: "Box", kind: "model", detail: "3MF file", path: "/f/box.3MF"),
            LibraryItem(id: "c", name: "Gone", kind: "model", detail: "The file for this model is no longer there.", path: nil),
            LibraryItem(id: "d", name: "owl.gcode", kind: "model", detail: "G-code", path: "/f/owl.gcode"),
            LibraryItem(id: "e", name: "Project", kind: "project"),
        ]
        let v = ModelWork.libraryView(items)
        XCTAssertEqual(v.models.map(\.id), ["a", "b", "c"])
        XCTAssertEqual(v.models.map(\.format), ["STL", "3MF", ""])
        XCTAssertEqual(v.models[2].problem, "The file for this model is no longer there.")
        XCTAssertEqual(v.countText, "2 models you can look inside")
        XCTAssertEqual(v.othersNote, "2 other items in your Library are not listed: only STL and 3MF models can be looked inside.")
        XCTAssertNil(v.emptyTitle)
        XCTAssertEqual(ModelWork.libraryView([]).emptyTitle, "No models yet")
    }

    /// MUTATION: in `CadOptionsSheet.resolve` return `.found` for any path, or hide the option (return nil) when the file is not in the Library.
    func testAFilesModelIsFoundInTheLibraryByItsHubPathOrTheOptionSaysItIsNotThere() async {
        let items = [LibraryItem(id: "m-1", name: "Owl", kind: "model", detail: "3MF", path: "/lib/Owl.3mf")]
        let found = await CadOptionsSheet.resolve(source: .hubPath("/lib/Owl.3mf", name: "Owl.3mf"), name: "") { items }
        XCTAssertEqual(found, .found(ModelWork.Choice(id: "m-1", name: "Owl", format: "3MF", detail: "3MF", problem: nil,
                                                            path: "/lib/Owl.3mf", kind: "3mf")))
        let missing = await CadOptionsSheet.resolve(source: .hubPath("/elsewhere/Other.3mf", name: "Other.3mf"), name: "") { items }
        XCTAssertEqual(missing, .notIn("Other.3mf is not in your Library, so there is no model to look inside. Add it to your Library first, then open this again."))
        let none = await CadOptionsSheet.resolve(source: nil, name: "Foo.gcode") { items }
        guard case .notIn(let why) = none else { return XCTFail("no model behind the file") }
        XCTAssertTrue(why.hasPrefix("Foo.gcode is not in your Library"))
        let down = await CadOptionsSheet.resolve(source: .hubPath("/lib/Owl.3mf", name: "Owl.3mf"), name: "") { throw HubError.transport("down") }
        guard case .notIn(let w) = down else { return XCTFail("a Library that cannot be read is said, not treated as found") }
        XCTAssertTrue(w.contains("down"))
    }

    /// MUTATION: delete the `cadOptionLookInside` button from `CadOptionsSheet`, or the `Build a new shape` one.
    func testTheCadOptionsSheetOffersBothThingsByAccessibilityId() async {
        let a = AppModel(settings: HubSettings(), arguments: ["--mockhub"],
                         pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                         identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
        let sheet = CadOptionsSheet(source: .hubPath("/lib/x.3mf", name: "x.3mf"), name: "x.3mf", onPick: { _ in }).environmentObject(a)
        let ids = HostedUI.ids(await HostedUI.identifiers(in: sheet, size: CGSize(width: 390, height: 844), wait: 1.5))
        XCTAssertTrue(ids.contains("cadOptionBuild"), "\(ids.sorted())")
        XCTAssertTrue(ids.contains("cadOptionLookInside"), "\(ids.sorted())")
        XCTAssertTrue(ids.contains("cadOptionChange"), "Change this model, which opens the design steps: \(ids.sorted())")
        XCTAssertTrue(ids.contains("cadOptionNotInLibrary"), "a file not in the Library is told so in a sentence, not hidden: \(ids.sorted())")
    }
}
