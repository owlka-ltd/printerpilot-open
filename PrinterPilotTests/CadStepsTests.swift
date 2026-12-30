import XCTest
@testable import PrinterPilot

/// Designing by steps: the vocabulary as the phone reads it, the list of steps, and the field editors' logic.
///
/// The vocabulary is `Fixtures/cad-vocabulary.json`, written by the hub's own `cad_schema.vocabulary()`, so these test the
/// app's reading of what the Mac really serves and not of a vocabulary the app made up.
final class CadStepsTests: XCTestCase {
    static func realVocabulary() throws -> CadVocabularyDoc {
        let url = try XCTUnwrap(Bundle(for: CadStepsTests.self).url(forResource: "cad-vocabulary", withExtension: "json"),
                                "the fixture is not in the test bundle: add Fixtures/cad-vocabulary.json to PrinterPilotTests")
        return try CadVocabularyDoc.parse(Data(contentsOf: url))
    }

    // MARK: The vocabulary

    func testEveryOperationInTheHubsVocabularyIsReadInTheHubsOrder() throws {
        let v = try Self.realVocabulary()
        XCTAssertEqual(v.ops.map(\.id), ["box", "cylinder", "prism", "tray", "pot", "divider", "fillet", "chamfer",
                                         "emboss_text", "shape", "emboss_image", "hole", "extrude", "revolve", "loft", "sweep", "mesh",
                                         "repeat_row", "repeat_circle", "mirror", "hollow", "logo"])
        XCTAssertEqual(v.maxSteps, 60)
        XCTAssertEqual(v.op("emboss_text")?.what, "raised or engraved lettering", "an id with an underscore keeps its spelling")
        XCTAssertNotNil(v.axesText)
    }

    /// THE SNAKE_CASE TRAP, for a field: ranges and defaults are read by value.
    func testFieldRangesDefaultsAndChoicesAreReadByValue() throws {
        let v = try Self.realVocabulary()
        let size = try XCTUnwrap(v.op("box")?.field("size"))
        XCTAssertEqual(size.kind, .vec3)
        XCTAssertEqual(size.min, 0.4); XCTAssertEqual(size.max, 600)
        XCTAssertTrue(size.required)
        let mode = try XCTUnwrap(v.op("box")?.field("mode"))
        XCTAssertEqual(mode.choices, ["add", "cut"])
        XCTAssertEqual(mode.defaultValue, .string("add"))
        XCTAssertEqual(try XCTUnwrap(v.op("pot")?.field("sides")).kind, .int)
        XCTAssertEqual(try XCTUnwrap(v.op("emboss_image")?.field("invert")).kind, .bool)
        XCTAssertEqual(try XCTUnwrap(v.op("emboss_text")?.field("text")).kind, .text)
        XCTAssertEqual(try XCTUnwrap(v.op("prism")?.field("profile")).kind, .profile)
        XCTAssertEqual(try XCTUnwrap(v.op("shape")?.field("params")).kind, .params)
        XCTAssertEqual(try XCTUnwrap(v.op("emboss_image")?.field("asset")).kind, .asset)
        XCTAssertEqual(try XCTUnwrap(v.op("emboss_text")?.field("offset")).kind, .vec2)
        XCTAssertGreaterThanOrEqual(try XCTUnwrap(v.op("shape")?.field("kind")).choices.count, 80, "the whole shape catalogue is one choice")
    }

    /// Add and cut: exactly the operations whose `mode` can be `cut`. Lettering has a `mode` too (raised or engraved) and is not one.
    func testWhichStepsCanCutIsReadFromTheHub() throws {
        let v = try Self.realVocabulary()
        XCTAssertEqual(Set(v.ops.filter(\.hasMode).map(\.id)), ["box", "cylinder", "prism", "shape", "extrude", "revolve",
                                                                 "loft", "sweep"])
    }

    /// The hub's `extrude` and `revolve` steps carry a constrained sketch (kind "sketch"), edited by the sketch editor (round 2,
    /// `CadSketchTests`). It reads as the sketch kind with its description, a new step carries the hub's default sketch untouched
    /// (a 40 x 20 rectangle, so the part builds), and the step's other fields are still ordinary editable ones.
    func testASketchFieldIsTheSketchKindKeptAsTheHubsDefaultAndTheOtherFieldsStillEdit() throws {
        let v = try Self.realVocabulary()
        let op = try XCTUnwrap(v.op("extrude"))
        let sketch = try XCTUnwrap(op.field("sketch"))
        XCTAssertEqual(sketch.kind, .sketch)
        XCTAssertNotNil(sketch.sketch, "with the hub's description of what can be drawn")
        XCTAssertEqual(try XCTUnwrap(op.field("height")).kind, .num)
        XCTAssertEqual(try XCTUnwrap(op.field("at")).kind, .vec3)
        XCTAssertEqual(try XCTUnwrap(op.field("mode")).choices, ["add", "cut"])
        let step = CadPartDraft().newStep(op)
        XCTAssertEqual(step.values["sketch"], sketch.defaultValue, "the hub's default sketch, not dropped and not invented")
        XCTAssertEqual(step.values["sketch"]?.object?["entities"]?.array?.count, 4)
        XCTAssertEqual(step.values["mode"], .string("add"))
        XCTAssertEqual(try XCTUnwrap(v.op("revolve")?.field("sketch")).kind, .sketch)
    }

    /// `loft` (two sketches and a height) and `sweep` (a profile and an open path) arrive the same way: each sketch is the
    /// sketch kind (edited by the sketch editor) kept as the hub's default, so a step added here still builds, and the ordinary fields still edit.
    func testLoftAndSweepKeepTheHubsDefaultSketchesAndTheirOtherFieldsEdit() throws {
        let v = try Self.realVocabulary()
        let loft = try XCTUnwrap(v.op("loft"))
        XCTAssertEqual(try XCTUnwrap(loft.field("bottom")).kind, .sketch)
        XCTAssertEqual(try XCTUnwrap(loft.field("top")).kind, .sketch)
        XCTAssertEqual(try XCTUnwrap(loft.field("height")).kind, .num)
        XCTAssertNil(loft.field("ruled"), "no smooth/ruled switch until a loft can have middle outlines")
        let step = CadPartDraft().newStep(loft)
        XCTAssertEqual(step.values["bottom"], try XCTUnwrap(loft.field("bottom")).defaultValue)
        XCTAssertEqual(step.values["top"]?.object?["entities"]?.array?.count, 4)
        let sweep = try XCTUnwrap(v.op("sweep"))
        XCTAssertEqual(try XCTUnwrap(sweep.field("path")).kind, .sketch)
        let swept = CadPartDraft().newStep(sweep)
        XCTAssertEqual(swept.values["path"], try XCTUnwrap(sweep.field("path")).defaultValue)
        XCTAssertEqual(swept.values["profile"]?.object?["entities"]?.array?.count, 1, "a circle")
        XCTAssertEqual(swept.values["mode"], .string("add"))
    }

    /// If someone adds an operation to the hub tomorrow it must appear with no app change.
    func testAnOperationTheAppHasNeverSeenIsOffered() throws {
        let json = #"{"schema":1,"max_steps":9,"conventions":{},"steps":{"zeta":{"what":"a wedge","fields":[{"name":"angle","what":"slope","kind":"num","required":true,"unit":"degrees","min":1,"max":89},{"name":"colour","what":"paint","kind":"swatch","required":false}]},"alpha":{"what":"a gem","fields":[]}}}"#
        let v = try CadVocabularyDoc.parse(Data(json.utf8))
        XCTAssertEqual(v.ops.map(\.id), ["zeta", "alpha"], "the hub's order, not alphabetical")
        let step = CadPartDraft().newStep(try XCTUnwrap(v.op("zeta")))
        XCTAssertEqual(step.values["angle"], .number(20))
        XCTAssertEqual(try XCTUnwrap(v.op("zeta")?.field("colour")).kind, .other("swatch"), "an unknown field type is kept, not dropped")
    }

    func testAnAnswerThatIsNotAVocabularyIsRefused() {
        XCTAssertThrowsError(try CadVocabularyDoc.parse(Data("{}".utf8)))
        XCTAssertThrowsError(try CadVocabularyDoc.parse(Data("not json".utf8)))
    }

    /// The fixture and the demo Mac's copy are both written by hub/scripts/export_cad_vocabulary.py, and
    /// hub/tests/test_cad_vocabulary_fixture.py fails when either is not what the hub's `cad.schema.vocabulary()` returns now.
    func testTheDemoMacOffersTheSameVocabularyAsTheFixture() throws {
        let mock = try CadVocabularyDoc.parse(Data(MockCadVocabulary.json.utf8))
        XCTAssertEqual(mock, try Self.realVocabulary(), "run hub/scripts/export_cad_vocabulary.py")
    }

    // MARK: Outlines: every limit is the hub's

    private func profileField() throws -> CadFieldSpec { try XCTUnwrap(Self.realVocabulary().op("prism")?.field("profile")) }

    func testAnOutlinesKindsLimitsAndNumbersAreReadFromTheHub() throws {
        let f = try profileField()
        XCTAssertEqual(f.profiles.map(\.kind), ["polygon", "regular_polygon", "rounded_rect"])
        let poly = try XCTUnwrap(f.profiles.first)
        XCTAssertEqual(poly.what, "a list of corner points")
        XCTAssertEqual(poly.minPoints, 3); XCTAssertEqual(poly.maxPoints, 64); XCTAssertEqual(poly.extent, 600)
        let rr = try XCTUnwrap(f.profiles.first { $0.kind == "rounded_rect" })
        XCTAssertEqual(rr.fields.map(\.name), ["width", "depth", "radius"])
        XCTAssertEqual(rr.fields.first { $0.name == "radius" }?.max, 300)
        XCTAssertEqual(f.profiles.first { $0.kind == "regular_polygon" }?.fields.first?.max, 12)
    }

    /// THE REVIEWER'S FINDING: the pad said "5 of 1,000 points" while the hub takes 64. It is now whatever the hub published.
    func testTheSketchPadsLimitsAreTheHubsAndNotTheAppsOwn() throws {
        let poly = try profileField().profiles.first
        let p = CadFieldBridge.padParam(label: "outline", points: [[0, 0]], polygon: poly)
        XCTAssertEqual(p.minPoints, 3); XCTAssertEqual(p.maxPoints, 64); XCTAssertEqual(p.extent, 600)
        let doc = SketchDocument(param: p, points: (0..<64).map { [Double($0), 0] })
        XCTAssertFalse(doc.canAdd, "the 65th corner cannot be drawn: the hub would refuse it")
        let other = CadProfileSpec(kind: "polygon", what: "x", minPoints: 4, maxPoints: 9, extent: 80, fields: [])
        XCTAssertEqual(CadFieldBridge.padParam(label: "o", points: [], polygon: other).maxPoints, 9, "a changed hub limit changes the pad")
    }

    func testSwitchingOutlineKindUsesTheHubsRangesForTheNewKind() throws {
        let f = try profileField()
        let start = CadProfile(kind: .polygon, points: [[0, 0], [900, 0], [0, 20]])
        let rr = start.switched(to: .roundedRect, fields: try XCTUnwrap(f.profiles.first { $0.kind == "rounded_rect" }).fields)
        XCTAssertEqual(rr.numbers["width"], 600, "900 is moved into the hub's range")
        XCTAssertEqual(Set(rr.numbers.keys), ["width", "depth", "radius"])
        let poly = start.switched(to: .regularPolygon, fields: try XCTUnwrap(f.profiles.first { $0.kind == "regular_polygon" }).fields)
        XCTAssertEqual(poly.numbers["diameter"], 600)
        XCTAssertEqual(poly.numbers["sides"], 6)
    }

    func testKeyOrderIsReadFromTheText() {
        let j = #"{"a":1,"steps":{"z":{"k":1},"m":[1,{"x":2}],"b":"s,\"t\"","a":null},"c":2}"#
        XCTAssertEqual(JSONKeyOrder.keys(in: Data(j.utf8), at: ["steps"]), ["z", "m", "b", "a"])
        XCTAssertEqual(JSONKeyOrder.keys(in: Data(j.utf8), at: []), ["a", "steps", "c"])
        XCTAssertEqual(JSONKeyOrder.keys(in: Data(#"{"q"\#u{3a}1,"he said \"hi\"":2}"#.utf8), at: []), ["q", #"he said "hi""#])
        XCTAssertEqual(JSONKeyOrder.keys(in: Data("{broken".utf8), at: ["steps"]), [])
    }

    // MARK: A design that starts from a model (hub)

    /// MUTATION: stop reading `starts_from_model` -> the start step is offered in the add-step list; ignore `not_after` -> rounding
    /// is offered after a model, which the hub refuses.
    func testTheStepThatStartsFromAModelIsReadAndNeverOffered() throws {
        let v = try Self.realVocabulary()
        let start = try XCTUnwrap(v.ops.first { $0.startsFromModel }, "the hub marks one step as starting from a model")
        XCTAssertEqual(start.id, "mesh")
        XCTAssertEqual(start.fields.map(\.kind).prefix(2), [.model, .text])
        XCTAssertEqual(Set(start.notAfter), ["fillet", "chamfer", "hollow"])
        XCTAssertEqual(v.ops.filter(\.startsFromModel).count, 1)
        let fresh = v.addable(after: []).map(\.id)
        XCTAssertFalse(fresh.contains("mesh"), "only Change this model makes it")
        // Every step but the two that start a design some other way: the model (Change this model) and the multicolour logo
        // (`only_step`, made from Make's "Logo from a picture").
        XCTAssertFalse(fresh.contains("logo"), "a logo is the whole design and starts from Logo from a picture")
        XCTAssertEqual(fresh.count, v.ops.count - 2)
        let base = CadStep(id: "model", op: "mesh", values: ["model": .string(String(repeating: "a", count: 64)), "name": .string("Owl sign")])
        let after = v.addable(after: [base]).map(\.id)
        XCTAssertFalse(after.contains("fillet")); XCTAssertFalse(after.contains("chamfer")); XCTAssertFalse(after.contains("hollow"))
        XCTAssertTrue(after.contains("cylinder") && after.contains("emboss_text") && after.contains("mirror"))
        XCTAssertTrue(v.addable(after: [CadStep(id: "b", op: "box", values: [:])]).map(\.id).contains("fillet"))
    }

    /// The step reads "Start from <the model's name>", and only its place, turn and size are shown to change.
    func testAStartFromAModelStepIsTitledByItsModelAndShowsOnlyItsPlace() throws {
        let v = try Self.realVocabulary()
        let op = try XCTUnwrap(v.op("mesh"))
        var s = CadPartDraft().newStep(op)
        s.values["model"] = .string(String(repeating: "a", count: 64)); s.values["name"] = .string("Owl sign")
        XCTAssertEqual(CadStepText.title(s, op: op, catalogue: nil), "Start from Owl sign")
        XCTAssertEqual(CadStepText.editableFields(of: op).map(\.name), ["at", "rotate_z", "scale"])
        XCTAssertEqual(CadStepText.facts(s, op: op), "", "nothing changed from where it started, and the hash is never shown")
        s.values["scale"] = .number(1.5)
        XCTAssertEqual(CadStepText.facts(s, op: op), "size (1 keeps it as it is) 1.5")
        s.values["name"] = .string("  ")
        XCTAssertEqual(CadStepText.title(s, op: op, catalogue: nil), "Start from a model you already have")
    }

    // MARK: Starting values come from the hub's ranges

    /// THE RULE THAT NO LIMIT LIVES IN THE APP: whatever a new step starts as is inside the range the hub published, for every
    /// number of every operation.
    func testEveryStartingNumberIsInsideTheHubsRangeForEveryOperation() throws {
        let v = try Self.realVocabulary()
        for op in v.ops {
            let step = CadPartDraft().newStep(op)
            for f in op.fields where f.kind == .num || f.kind == .int || f.kind == .vec2 || f.kind == .vec3 {
                guard let value = step.values[f.name] else { XCTAssertFalse(f.required, "\(op.id).\(f.name) is required and has no starting value"); continue }
                let numbers = value.number.map { [$0] } ?? (value.array ?? []).compactMap(\.number)
                XCTAssertEqual(numbers.count, f.arity, "\(op.id).\(f.name)")
                for n in numbers {
                    XCTAssertGreaterThanOrEqual(n, f.min ?? -.infinity, "\(op.id).\(f.name)")
                    XCTAssertLessThanOrEqual(n, f.max ?? .infinity, "\(op.id).\(f.name)")
                }
            }
        }
    }

    func testANewStepCarriesTheHubsDefaultsAndStartsAsAdd() throws {
        let v = try Self.realVocabulary()
        let box = CadPartDraft().newStep(try XCTUnwrap(v.op("box")))
        XCTAssertEqual(box.values["mode"], .string("add"))
        XCTAssertEqual(box.values["at"], .array([.number(0), .number(0), .number(0)]))
        XCTAssertEqual(box.values["corner_radius"], .number(0))
        XCTAssertFalse(box.cuts)
        let fillet = CadPartDraft().newStep(try XCTUnwrap(v.op("fillet")))
        XCTAssertEqual(fillet.values["edges"], .string("vertical"), "a required choice starts as the hub's first")
        XCTAssertEqual(CadProfile(CadPartDraft().newStep(try XCTUnwrap(v.op("prism"))).values["profile"])?.kind, .polygon)
    }

    func testAShapeStepTakesItsKindAndSettingsFromTheCatalogue() throws {
        let v = try Self.realVocabulary()
        let spec = try XCTUnwrap(MockShapes.catalogue().spec("star"))
        let s = CadPartDraft().newStep(try XCTUnwrap(v.op("shape")), shapeKind: "star",
                                       shapeParams: ShapeDraft(spec: spec).params.mapValues { CadValue(json: $0) })
        XCTAssertEqual(s.values["kind"], .string("star"))
        XCTAssertEqual(s.values["params"]?.object?["points"], .number(5))
    }

    // MARK: The list

    private func draft(_ ops: [String]) throws -> CadPartDraft {
        let v = try Self.realVocabulary()
        var d = CadPartDraft(name: "T")
        for o in ops { d.add(d.newStep(try XCTUnwrap(v.op(o)))) }
        return d
    }

    func testIdsAreUniqueAndInTheShapeTheHubAccepts() throws {
        let d = try draft(["box", "box", "box", "emboss_text"])
        XCTAssertEqual(d.steps.map(\.id), ["box", "box_2", "box_3", "emboss_text"])
        let re = try NSRegularExpression(pattern: "^[a-z][a-z0-9_]{0,31}$")
        for s in d.steps { XCTAssertEqual(re.numberOfMatches(in: s.id, range: NSRange(s.id.startIndex..., in: s.id)), 1, s.id) }
        XCTAssertEqual(CadPartDraft().freshID(for: "9 Weird-Name!"), "step9_weird_name_")
    }

    func testDeleteDuplicateAndReorder() throws {
        var d = try draft(["box", "cylinder", "tray"])
        XCTAssertEqual(d.duplicate(id: "cylinder"), "cylinder_2")
        XCTAssertEqual(d.steps.map(\.id), ["box", "cylinder", "cylinder_2", "tray"], "the copy sits after the original")
        d.remove(id: "box")
        XCTAssertEqual(d.steps.map(\.id), ["cylinder", "cylinder_2", "tray"])
        d.moveDown(id: "cylinder"); XCTAssertEqual(d.steps.map(\.id), ["cylinder_2", "cylinder", "tray"])
        d.moveUp(id: "tray"); XCTAssertEqual(d.steps.map(\.id), ["cylinder_2", "tray", "cylinder"])
        d.moveUp(id: "cylinder_2"); XCTAssertEqual(d.steps.map(\.id), ["cylinder_2", "tray", "cylinder"], "the first cannot go up")
        d.moveDown(id: "cylinder"); XCTAssertEqual(d.steps.map(\.id), ["cylinder_2", "tray", "cylinder"], "the last cannot go down")
        XCTAssertNil(d.duplicate(id: "nope"))
    }

    /// `List.onMove` semantics: the destination is an index in the list as it was.
    func testDraggingAStepMovesItWhereItWasDropped() throws {
        var d = try draft(["box", "cylinder", "tray", "pot"])
        d.move(from: IndexSet(integer: 0), to: 3)                       // drop box between tray and pot
        XCTAssertEqual(d.steps.map(\.id), ["cylinder", "tray", "box", "pot"])
        d.move(from: IndexSet(integer: 3), to: 0)                       // drop pot at the top
        XCTAssertEqual(d.steps.map(\.id), ["pot", "cylinder", "tray", "box"])
        d.move(from: IndexSet(integer: 1), to: 4)                       // drop at the very end
        XCTAssertEqual(d.steps.map(\.id), ["pot", "tray", "box", "cylinder"])
    }

    func testInsertingAfterAStepPutsItThere() throws {
        var d = try draft(["box", "tray"])
        d.add(CadStep(id: "x", op: "box", values: [:]), after: 0)
        XCTAssertEqual(d.steps.map(\.id), ["box", "x", "tray"])
    }

    func testSettingAValueChangesOnlyThatStep() throws {
        var d = try draft(["box", "box"])
        d.set("mode", to: .string("cut"), in: "box_2")
        XCTAssertFalse(d.step("box")!.cuts)
        XCTAssertTrue(d.step("box_2")!.cuts)
    }

    // MARK: The document

    func testTheDocumentIsWhatTheHubExpects() throws {
        var d = try draft(["box", "cylinder"])
        d.name = "Plug"; d.schema = 1
        d.set("mode", to: .string("cut"), in: "cylinder")
        let doc = d.document()
        XCTAssertEqual(doc["schema"] as? Int, 1)
        XCTAssertEqual(doc["name"] as? String, "Plug")
        let ops = try XCTUnwrap(doc["ops"] as? [[String: Any]])
        XCTAssertEqual(ops.map { $0["id"] as? String }, ["box", "cylinder"])
        XCTAssertEqual(ops.map { $0["op"] as? String }, ["box", "cylinder"])
        XCTAssertEqual(ops[1]["mode"] as? String, "cut")
        XCTAssertEqual((ops[0]["size"] as? [Any])?.count, 3)
        let wire = try JSONSerialization.data(withJSONObject: doc)
        XCTAssertTrue(String(decoding: wire, as: UTF8.self).contains("\"size\":[20,20,20]"), "whole numbers go as whole numbers")
    }

    func testAPartDocumentOpensAndWritesBackWithNothingLost() throws {
        let src = #"{"schema":1,"name":"Cup","description":"keep me","future_key":{"a":[1,2]},"ops":[{"id":"body","op":"pot","outer_diameter":40,"height":50,"wall":2,"floor":2,"sides":0,"at":[0,0,0],"rotate_z":0},{"id":"hole","op":"cylinder","diameter":8,"height":60,"at":[0,0,0],"mode":"cut"}]}"#
        let value = try HubCoding.decode(CadValue.Restored.self, from: Data(src.utf8)).value
        let d = try XCTUnwrap(CadPartDraft(partDocument: value))
        XCTAssertEqual(d.name, "Cup")
        XCTAssertEqual(d.steps.map(\.id), ["body", "hole"])
        XCTAssertEqual(d.steps[0].values["rotate_z"], .number(0), "HubCoding's rotateZ is put back to the hub's rotate_z")
        XCTAssertEqual(d.steps[0].values["outer_diameter"], .number(40))
        XCTAssertTrue(d.steps[1].cuts)
        let back = d.document()
        XCTAssertEqual(back["description"] as? String, "keep me", "a key the app does not edit survives")
        XCTAssertNotNil(back["future_key"])
        let again = try XCTUnwrap(CadPartDraft(partDocument: CadValue(json: back)))
        XCTAssertEqual(again, d)
    }

    func testAnUnreadablePartDoesNotOpen() {
        XCTAssertNil(CadPartDraft(partDocument: nil))
        XCTAssertNil(CadPartDraft(partDocument: .object(["ops": .array([.object(["op": .string("box")])])])), "a step with no id is not a step")
    }

    // MARK: What the list says about a step

    func testTheListShowsTheHubsWordsAndWhatWasChosen() throws {
        let v = try Self.realVocabulary()
        var s = CadPartDraft().newStep(try XCTUnwrap(v.op("box")))
        XCTAssertEqual(CadStepText.title(s, op: v.op("box"), catalogue: nil), "A box")
        XCTAssertEqual(CadStepText.facts(s, op: v.op("box")), "size 20 × 20 × 20 mm", "everything still at its default is left out")
        s.values["corner_radius"] = .number(2.5)
        s.values["at"] = .array([.number(5), .number(0), .number(10)])
        XCTAssertEqual(CadStepText.facts(s, op: v.op("box")), "size 20 × 20 × 20 mm · position 5 × 0 × 10 mm · corner rounding 2.5 mm")
        let star = CadPartDraft().newStep(try XCTUnwrap(v.op("shape")), shapeKind: "star", shapeParams: [:])
        XCTAssertEqual(CadStepText.title(star, op: v.op("shape"), catalogue: MockShapes.catalogue()), "Star", "a shape is named by the catalogue")
        XCTAssertEqual(CadStepText.title(star, op: v.op("shape"), catalogue: nil), "A ready-made shape")
        XCTAssertEqual(CadStepText.title(s, op: nil, catalogue: nil), "box", "an operation the hub no longer lists still shows")
    }

    func testAProfileIsDescribed() throws {
        XCTAssertEqual(CadStepText.profile(CadProfile.starter.value), "4 points, 30 × 30 mm")
        XCTAssertEqual(CadStepText.profile(CadProfile(kind: .regularPolygon, numbers: ["sides": 6, "diameter": 30]).value), "6 sides, 30 mm across")
        XCTAssertEqual(CadStepText.profile(CadProfile(kind: .roundedRect, numbers: ["width": 40, "depth": 20, "radius": 3]).value), "40 × 20 mm")
    }

    // MARK: Fields

    func testASliderIsTheRangeTheHubPublished() throws {
        let v = try Self.realVocabulary()
        let f = try XCTUnwrap(v.op("tray")?.field("wall"))
        let p = CadFieldBridge.param(f, label: f.label)
        XCTAssertEqual(p.min, 0.4); XCTAssertEqual(p.max, 30)
        XCTAssertEqual(p.unit, "mm"); XCTAssertEqual(p.label, "wall thickness")
        let sides = CadFieldBridge.param(try XCTUnwrap(v.op("pot")?.field("sides")), label: "sides")
        XCTAssertEqual(sides.kind, .int); XCTAssertEqual(sides.max, 12)
        let turn = try XCTUnwrap(v.op("box")?.field("rotate_z"))
        XCTAssertEqual(turn.unit, "degrees"); XCTAssertEqual(turn.min, -360)
    }

    func testANumberIsKeptInsideTheHubsRange() throws {
        let v = try Self.realVocabulary()
        let wall = try XCTUnwrap(v.op("tray")?.field("wall"))
        XCTAssertEqual(wall.clamp(99), 30)
        XCTAssertEqual(wall.clamp(-5), 0.4)
        XCTAssertEqual(wall.clamp(2.25), 2.25)
        XCTAssertEqual(wall.clamp(.nan), wall.min, "a number that is not a number is moved to the range")
        XCTAssertEqual(try XCTUnwrap(v.op("pot")?.field("sides")).clamp(5.6), 6, "a count is whole")
    }

    func testAChoiceHasTheHubsValuesAndAddOrCutIsAChoice() throws {
        let v = try Self.realVocabulary()
        let edges = CadFieldBridge.param(try XCTUnwrap(v.op("fillet")?.field("edges")), label: "which edges")
        XCTAssertEqual(edges.choices.map(\.value), ["vertical", "top", "bottom", "all"])
        let mode = CadFieldBridge.param(try XCTUnwrap(v.op("box")?.field("mode")), label: "add or cut")
        XCTAssertEqual(mode.choices.map(\.value), ["add", "cut"])
        XCTAssertEqual(mode.choices.map(\.label), ["Add", "Cut"])
    }

    // MARK: Outlines

    func testSwitchingTheKindOfOutlineKeepsTheSize() {
        var p = CadProfile.starter
        p = p.switched(to: .regularPolygon)
        XCTAssertEqual(p.numbers["diameter"], 30); XCTAssertEqual(p.numbers["sides"], 6)
        p = p.switched(to: .roundedRect)
        XCTAssertEqual(p.numbers["width"], 30); XCTAssertEqual(p.numbers["radius"], 0)
        p = p.switched(to: .polygon)
        XCTAssertEqual(p.kind, .polygon); XCTAssertEqual(p.points.count, 4)
    }

    func testAPolygonRoundTripsThroughTheDocument() throws {
        let tri = CadProfile(kind: .polygon, points: [[0, 0], [30, 0], [15, 26]])
        XCTAssertEqual(CadProfile(tri.value), tri)
        XCTAssertEqual(tri.value.object?["points"]?.array?.count, 3)
        XCTAssertNil(tri.value.object?["sides"], "only the fields of that kind are sent")
        let rr = CadProfile(kind: .roundedRect, numbers: ["width": 40, "depth": 20, "radius": 3])
        XCTAssertEqual(CadProfile(rr.value), rr)
    }

    // MARK: What an edit becomes

    private func base() throws -> CadPartDraft {
        var d = try draft(["box", "cylinder", "tray"])
        d.name = "T"
        return d
    }

    func testNoChangeIsNothing() throws {
        let b = try base()
        XCTAssertEqual(b.plan(against: b), .nothing)
    }

    func testChangingNumbersIsOneVersionOfTheSameDesign() throws {
        let b = try base()
        var d = b
        d.set("height", to: .number(33), in: "cylinder")
        d.set("mode", to: .string("cut"), in: "cylinder")
        guard case .revise(.set(let values)) = d.plan(against: b) else { return XCTFail("\(d.plan(against: b))") }
        XCTAssertEqual(values, ["cylinder.height": .number(33), "cylinder.mode": .string("cut")])
    }

    func testAddingAtTheEndIsAnAddAndRemovingIsARemove() throws {
        let b = try base()
        var added = b
        added.add(added.newStep(try XCTUnwrap(Self.realVocabulary().op("pot"))))
        guard case .revise(.add(let ops)) = added.plan(against: b) else { return XCTFail() }
        XCTAssertEqual(ops.count, 1); XCTAssertEqual(ops[0]["id"], .string("pot"))
        var removed = b
        removed.remove(id: "cylinder")
        XCTAssertEqual(removed.plan(against: b), .revise(.remove(ids: ["cylinder"])))
    }

    /// What the simple changes cannot say -- a reorder, a step inserted in the middle, two kinds of change at once, a rename, a
    /// step whose kind changed -- is the WHOLE LIST as `replace`: still a version of the same design, never a new design (E2).
    /// MUTATION: put back any `return .newDesign(...)` for these in `plan(against:)` and this fails.
    func testWhatTheSimpleChangesCannotSayIsTheWholeListAsOneVersion() throws {
        let b = try base()
        func replaced(_ d: CadPartDraft, file: StaticString = #filePath, line: UInt = #line) -> (ids: [String], name: String?)? {
            guard case .revise(.replace(let ops, let name, _, _)) = d.plan(against: b) else {
                XCTFail("\(d.plan(against: b))", file: file, line: line); return nil
            }
            return (ops.compactMap { $0["id"]?.string }, name)
        }
        var moved = b; moved.moveUp(id: "tray")
        XCTAssertEqual(replaced(moved)?.ids, ["box", "tray", "cylinder"])
        XCTAssertNil(replaced(moved)?.name, "the name did not change, so none is sent")
        var middle = b
        middle.add(middle.newStep(try XCTUnwrap(Self.realVocabulary().op("pot"))), after: 0)
        XCTAssertEqual(replaced(middle)?.ids, ["box", "pot", "cylinder", "tray"])
        var both = b
        both.remove(id: "tray"); both.set("height", to: .number(9), in: "cylinder")
        XCTAssertEqual(replaced(both)?.ids, ["box", "cylinder"])
        var renamed = b; renamed.name = "Other"
        XCTAssertEqual(replaced(renamed)?.name, "Other")
        var rekinded = b
        rekinded.steps[1].op = "box"
        XCTAssertEqual(replaced(rekinded)?.ids, ["box", "cylinder", "tray"])
        var lessened = b
        let k = try XCTUnwrap(lessened.steps[0].values.keys.first)
        lessened.steps[0].values[k] = nil
        XCTAssertNotNil(replaced(lessened), "a setting taken away is said by the whole list")
    }

    /// `replace` on the wire: the hub's spelling, every step with its id and op, and the name only when it is sent.
    func testAReplaceIsWrittenTheWayTheHubReadsIt() throws {
        let b = try base()
        var moved = b; moved.moveUp(id: "tray")
        guard case .revise(let change) = moved.plan(against: b) else { return XCTFail() }
        let json = change.json
        XCTAssertEqual(json["type"] as? String, "replace")
        let ops = try XCTUnwrap(json["ops"] as? [[String: Any]])
        XCTAssertEqual(ops.map { $0["id"] as? String }, ["box", "tray", "cylinder"])
        XCTAssertEqual(ops.map { $0["op"] as? String }, ["box", "tray", "cylinder"])
        XCTAssertNil(json["name"])
        XCTAssertEqual(CadChange.replace(ops: [], name: "N").json["name"] as? String, "N")
    }

    /// Only a description changed by hand (the app has no editor for one) still cannot be a version.
    func testOnlyAChangedDescriptionIsANewDesign() throws {
        let b = try base()
        var d = b; d.extras["description"] = .string("new")
        guard case .newDesign = d.plan(against: b) else { return XCTFail() }
    }
}
