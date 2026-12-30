import XCTest
@testable import PrinterPilot

/// The shape catalogue as the phone reads it. The catalogue is decoded from `Fixtures/shape-catalogue.json`, which is the
/// hub's REAL catalogue exported by `hub/scripts/export_shape_catalogue.py` (and pinned to it by a hub test), so these are
/// tests of the app's decoder against what the Mac actually serves, not against a shape the app made up.
final class ShapeModelsTests: XCTestCase {
    static func realCatalogue() throws -> ShapeCatalogue {
        let url = try XCTUnwrap(Bundle(for: ShapeModelsTests.self).url(forResource: "shape-catalogue", withExtension: "json"),
                                "the fixture is not in the test bundle: add Fixtures/shape-catalogue.json to PrinterPilotTests")
        return try HubCoding.decode(ShapeCatalogue.self, from: Data(contentsOf: url))
    }

    // MARK: Decoding

    func testTheRealCatalogueDecodesWholeAndInTheHubsOrder() throws {
        let c = try Self.realCatalogue()
        XCTAssertGreaterThanOrEqual(c.shapes.count, 80)
        XCTAssertEqual(c.categories.count, 10)
        XCTAssertEqual(c.categories.first?.id, "basic", "the order is the hub's: beginners first")
        XCTAssertEqual(c.categories.map(\.count).reduce(0, +), c.shapes.count, "every shape is counted in exactly one category")
        XCTAssertEqual(Set(c.shapes.map(\.category)), Set(c.categories.map(\.id)))
        XCTAssertEqual(Set(c.shapes.map(\.id)).count, c.shapes.count, "ids are unique")
        XCTAssertEqual(c.units, "millimetres and degrees")
    }

    /// THE SNAKE_CASE TRAP. `HubCoding` rewrites snake_case keys to camelCase BEFORE matching a CodingKey, so a key written
    /// as "min_points" never matches and `try?` hides it. Drawn-point limits and the drawing kind come over as snake_case,
    /// so they are checked by value, not just for not crashing.
    func testSnakeCaseKeysAreReallyRead() throws {
        let c = try Self.realCatalogue()
        let outline = try XCTUnwrap(c.spec("draw_outline")?.params.first { $0.kind == .points })
        XCTAssertEqual(outline.minPoints, 3)
        XCTAssertEqual(outline.maxPoints, 64)
        XCTAssertEqual(outline.drawing, "closed")
        XCTAssertEqual(outline.extent, 300)
        let spin = try XCTUnwrap(c.spec("draw_spin")?.params.first { $0.kind == .points })
        XCTAssertTrue(spin.rightHalf, "a profile to spin is drawn on one side of the middle line")
        XCTAssertEqual(c.spec("draw_smooth")?.params.first { $0.kind == .points }?.drawing, "smooth")
        XCTAssertEqual(c.spec("draw_stroke")?.params.first { $0.kind == .points }?.drawing, "open")
    }

    func testEveryParameterDecodesWithARangeAndADefaultInsideIt() throws {
        for s in try Self.realCatalogue().shapes {
            XCTAssertFalse(s.params.isEmpty, s.id)
            for p in s.params {
                XCTAssertFalse(p.label.isEmpty, "\(s.id).\(p.name)")
                switch p.kind {
                case .num, .int:
                    XCTAssertLessThan(p.min, p.max, "\(s.id).\(p.name)")
                    let d = try XCTUnwrap(p.defaultValue.number, "\(s.id).\(p.name) default is a number")
                    XCTAssertTrue((p.min...p.max).contains(d), "\(s.id).\(p.name) default \(d) outside \(p.min)...\(p.max)")
                    XCTAssertGreaterThan(p.step, 0, "\(s.id).\(p.name)")
                case .bool: XCTAssertNotNil(p.defaultValue.flag, "\(s.id).\(p.name)")
                case .choice:
                    XCTAssertGreaterThanOrEqual(p.choices.count, 2, "\(s.id).\(p.name)")
                    XCTAssertTrue(p.choices.contains { $0.value == p.defaultValue.text }, "\(s.id).\(p.name)")
                case .points:
                    XCTAssertNotNil(p.defaultValue.points, "\(s.id).\(p.name)")
                    XCTAssertTrue((p.minPoints...p.maxPoints).contains(p.defaultValue.points?.count ?? 0), "\(s.id).\(p.name)")
                    XCTAssertFalse(p.drawing.isEmpty, "\(s.id).\(p.name) says how it is drawn")
                }
                if let w = p.when {
                    XCTAssertTrue(s.params.contains { $0.name == w.param }, "\(s.id).\(p.name) depends on a setting that exists")
                }
            }
        }
    }

    func testUnitsComeFromTheHubAndAreShownWithTheNumber() throws {
        let c = try Self.realCatalogue()
        let width = try XCTUnwrap(c.spec("box")?.params.first { $0.name == "width" })
        XCTAssertEqual(width.unit, "mm")
        XCTAssertEqual(ShapeFormat.withUnit(40, width), "40 mm")
        let angle = try XCTUnwrap(c.spec("sector")?.params.first { $0.name == "angle" })
        XCTAssertEqual(ShapeFormat.withUnit(90, angle), "90°")
        let pct = try XCTUnwrap(c.spec("star")?.params.first { $0.name == "inner_percent" })
        XCTAssertEqual(ShapeFormat.withUnit(45, pct), "45%")
        let teeth = try XCTUnwrap(c.spec("spur_gear")?.params.first { $0.name == "teeth" })
        XCTAssertEqual(ShapeFormat.withUnit(20, teeth), "20", "a count has no unit")
    }

    func testTheCatalogueSurvivesBeingKeptOnThePhoneAndReadBack() throws {
        let c = try Self.realCatalogue()
        let back = try HubCoding.decode(ShapeCatalogue.self, from: c.rawJSON)
        XCTAssertEqual(back, c, "the cache must read back as the same catalogue or the picker changes after a restart")
    }

    // MARK: Settings are enforced as they are chosen

    private func draft(_ id: String) throws -> ShapeDraft { ShapeDraft(spec: try XCTUnwrap(Self.realCatalogue().spec(id))) }

    func testADraftStartsAtTheHubsDefaults() throws {
        let d = try draft("box")
        XCTAssertTrue(d.isAllDefault)
        XCTAssertEqual(d.params["width"] as? Int, 40)
        XCTAssertEqual(d.params["corner_radius"] as? Int, 0)
    }

    func testANumberIsKeptInsideItsRangeAndOnItsStep() throws {
        var d = try draft("box")
        let w = try XCTUnwrap(d.spec.params.first { $0.name == "width" })     // 2...300, step 1
        d.setNumber(w, 1); XCTAssertEqual(d.number(w), 2, "below the range goes to the bottom of it")
        d.setNumber(w, 301); XCTAssertEqual(d.number(w), 300)
        d.setNumber(w, 41.4); XCTAssertEqual(d.number(w), 41, "on the step")
        d.setNumber(w, .nan); XCTAssertEqual(d.number(w), 40, "nonsense falls back to the default, never a crash")
        let r = try XCTUnwrap(d.spec.params.first { $0.name == "edge_round" })   // 0...20, step 0.5
        d.setNumber(r, 2.3); XCTAssertEqual(d.number(r), 2.5)
        d.setNumber(r, 20); XCTAssertEqual(d.number(r), 20, "the top of the range is always reachable")
        let big = try XCTUnwrap(d.spec.params.first { $0.name == "corner_radius" })   // 0...50, step 1
        d.setNumber(big, 2.3); XCTAssertEqual(d.number(big), 2)
        var s = try draft("star")
        let teeth = try XCTUnwrap(s.spec.params.first { $0.name == "points" })    // an int, 3...16
        s.setNumber(teeth, 6.6); XCTAssertEqual(s.number(teeth), 7)
        s.setNumber(teeth, 2); XCTAssertEqual(s.number(teeth), 3)
        XCTAssertTrue(s.params["points"] is Int, "a count goes to the hub as a whole number")
    }

    func testAChoiceTakesOnlyWhatTheHubOffers() throws {
        var d = try draft("prism")
        let m = try XCTUnwrap(d.spec.params.first { $0.name == "measure" })
        d.setChoice(m, "flats"); XCTAssertEqual(d.text(m), "flats")
        d.setChoice(m, "diagonal"); XCTAssertEqual(d.text(m), "flats", "an unknown choice is refused, not stored")
    }

    func testASettingThatOnlyMattersWhenAnotherIsOnIsHiddenUntilThen() throws {
        var d = try draft("pot")
        let drain = try XCTUnwrap(d.spec.params.first { $0.name == "drain" })
        let hole = try XCTUnwrap(d.spec.params.first { $0.name == "drain_hole" })
        XCTAssertTrue(d.flag(drain), "the default has a drainage hole")
        XCTAssertTrue(d.isVisible(hole))
        d.setFlag(drain, false)
        XCTAssertFalse(d.isVisible(hole), "no drainage hole, so no setting for how wide it is")
        XCTAssertNotNil(d.params["drain_hole"], "it is still sent: the hub fills and checks every setting")
    }

    func testResetPutsOneOrAllBackToTheDefault() throws {
        var d = try draft("box")
        let w = try XCTUnwrap(d.spec.params.first { $0.name == "width" })
        d.setNumber(w, 100)
        XCTAssertFalse(d.isDefault(w)); XCTAssertFalse(d.isAllDefault)
        d.reset(w); XCTAssertTrue(d.isAllDefault)
        d.setNumber(w, 100); d.resetAll(); XCTAssertTrue(d.isAllDefault)
    }

    func testTheDraftBecomesTheShapeStepTheHubExpects() throws {
        var d = try draft("spur_gear")
        d.setNumber(try XCTUnwrap(d.spec.params.first { $0.name == "teeth" }), 24)
        let part = d.part(name: "My gear")
        XCTAssertEqual(part["name"] as? String, "My gear")
        XCTAssertEqual(part["schema"] as? Int, 1)
        let op = try XCTUnwrap((part["ops"] as? [[String: Any]])?.first)
        XCTAssertEqual(op["id"] as? String, "body")
        XCTAssertEqual(op["op"] as? String, "shape")
        XCTAssertEqual(op["kind"] as? String, "spur_gear")
        let params = try XCTUnwrap(op["params"] as? [String: Any])
        XCTAssertEqual(params["teeth"] as? Int, 24)
        XCTAssertEqual(params["module"] as? Double, 2, "a whole-number size still goes as a number")
        // and it is real JSON the hub can read, ints as ints
        let text = String(decoding: try JSONSerialization.data(withJSONObject: part, options: [.sortedKeys]), as: UTF8.self)
        XCTAssertTrue(text.contains("\"teeth\":24"), text)
        XCTAssertFalse(text.contains("\"teeth\":24.0"), text)
    }

    func testDrawnPointsGoToTheHubAsPairsOfNumbers() throws {
        var d = try draft("draw_outline")
        let p = try XCTUnwrap(d.spec.params.first { $0.kind == .points })
        d.setPoints(p, [[0, 0], [10, 0], [0, 10]])
        let params = d.params
        XCTAssertEqual(params["outline"] as? [[Double]], [[0, 0], [10, 0], [0, 10]])
    }

    // MARK: Search

    func testSearchPutsANameMatchAboveAMentionAndFindsByKeyword() throws {
        let c = try Self.realCatalogue()
        XCTAssertTrue(c.search("gear").prefix(2).map(\.id).contains("spur_gear"), "shapes NAMED gear come before ones that merely mention it")
        XCTAssertTrue(c.search("pen").contains { $0.id == "pot" }, "keywords find a pen pot by 'pen'")
        XCTAssertTrue(c.search("cable clip").contains { $0.id == "cable_clip" }, "every word must match")
        XCTAssertEqual(c.search("cable clip").first?.id, "cable_clip")
        XCTAssertTrue(c.search("HEX").map(\.id).contains("nut"), "case does not matter")
        XCTAssertTrue(c.search("ho").map(\.id).contains("wall_hook"), "a word may be typed only as far as it has got")
        XCTAssertEqual(c.search("   ").count, c.shapes.count, "an empty search is everything")
        XCTAssertTrue(c.search("zzzz").isEmpty)
        XCTAssertTrue(c.search("gear xyzzy").isEmpty, "one word that matches nothing rules a shape out")
    }

    func testEveryShapeCanBeFoundByItsOwnName() throws {
        let c = try Self.realCatalogue()
        for s in c.shapes {
            XCTAssertTrue(c.search(s.name).contains { $0.id == s.id }, "\(s.name) is not found by its own name")
        }
    }

    func testSearchCanBeNarrowedToACategory() throws {
        let c = try Self.realCatalogue()
        var q = ShapePickerQuery(text: "box")
        guard case .matches(let all) = q.results(in: c) else { return XCTFail() }
        q.category = "enclosures"
        guard case .matches(let inCat) = q.results(in: c) else { return XCTFail() }
        XCTAssertTrue(inCat.allSatisfy { $0.category == "enclosures" })
        XCTAssertLessThan(inCat.count, all.count)
        XCTAssertTrue(inCat.contains { $0.id == "project_box" })
    }

    func testBrowsingGroupsByCategoryInTheHubsOrderAndSkipsEmptyOnes() throws {
        let c = try Self.realCatalogue()
        guard case .sections(let all) = ShapePickerQuery().results(in: c) else { return XCTFail() }
        XCTAssertEqual(all.map(\.category.id), c.categories.map(\.id))
        XCTAssertEqual(all.flatMap(\.shapes).count, c.shapes.count)
        guard case .sections(let one) = ShapePickerQuery(text: "", category: "mechanical").results(in: c) else { return XCTFail() }
        XCTAssertEqual(one.map(\.category.id), ["mechanical"])
    }

    // MARK: Meshes

    func testAMeshIsMeasuredForSizeAndVolume() throws {
        let stl = MockShapes.extrude([(-20, -15), (20, -15), (20, 15), (-20, 15)], height: 20)
        let s = try XCTUnwrap(STLStats(binary: stl))
        XCTAssertEqual(s.triangles, 16)
        XCTAssertEqual(s.size, [40, 30, 20])
        XCTAssertEqual(s.volumeMm3, 24_000, accuracy: 0.5)
        let p = try XCTUnwrap(ShapePreview(stl: stl))
        XCTAssertEqual(p.sizeText, "40 × 30 × 20 mm")
        XCTAssertEqual(p.volumeCm3, 24, accuracy: 0.001)
        XCTAssertNil(ShapePreview(stl: Data("solid not binary".utf8)), "unreadable bytes are a failure, not a blank picture")
        XCTAssertNil(ShapePreview(stl: stl.dropLast(10)), "a truncated file is refused")
    }

    // MARK: The decode trap that was already in the app

    /// The result screen draws the model from the revision's own part. Its settings come back as dictionary KEYS, which the
    /// snake_case conversion would also rewrite ("corner_radius" -> "cornerRadius") and the hub would then refuse.
    func testABuiltShapeCarriesItsSettingsBackWithTheirOwnNames() throws {
        let json = #"""
        {"design":"d-1","revision":"r1","name":"Box","dimensions_mm":[40,30,20],"volume_cm3":24,"ready":true,"summary":"ok","checks":[],
         "part":{"schema":1,"name":"Box","ops":[{"id":"body","op":"shape","kind":"box","params":{"width":40,"corner_radius":2.5,"hollow":true,"measure":"flats","outline":[[0,0],[1,1],[2,0]]},"at":[0,0,0]}]}}
        """#
        let rev = try HubCoding.decode(CadRevision.self, from: Data(json.utf8))
        XCTAssertEqual(rev.shapeKind, "box")
        XCTAssertEqual(rev.shapeParams["corner_radius"], .number(2.5), "the hub's own spelling, not cornerRadius")
        XCTAssertEqual(rev.shapeParams["hollow"], .flag(true))
        XCTAssertEqual(rev.shapeParams["measure"], .text("flats"))
        XCTAssertEqual(rev.shapeParams["outline"], .points([[0, 0], [1, 1], [2, 0]]))
        let two = #"{"design":"d","revision":"r1","name":"x","checks":[],"part":{"ops":[{"id":"a","op":"shape","kind":"box","params":{}},{"id":"b","op":"fillet"}]}}"#
        XCTAssertNil(try HubCoding.decode(CadRevision.self, from: Data(two.utf8)).shapeKind, "a design of several steps is not drawn from one shape")
    }

    /// The same trap one level up: `CadVocabulary` is how the app asks "is the design engine installed?". Its "max_steps" key
    /// never matched, so on a real hub the answer was always no.
    func testTheEngineIsRecognisedWhenTheHubAnswersItsVocabulary() throws {
        let v = try HubCoding.decode(CadVocabulary.self, from: Data(#"{"schema":1,"max_steps":60,"steps":{}}"#.utf8))
        XCTAssertEqual(v.maxSteps, 60)
    }

    /// `CadRevision` and `CadDesignSummary` named their keys "dimensions_mm", "volume_cm3" and "created_at". Under
    /// `HubCoding` those never matched, `try?` swallowed it, and a built design showed no size and no volume. The hub's own
    /// answer (from hub/tests) is decoded here.
    func testABuiltDesignShowsItsSizeAndVolume() throws {
        let json = #"""
        {"design":"d-1","revision":"r1","name":"My gear","dimensions_mm":[44.0,44.0,8.0],"volume_cm3":6.25,"ready":true,
         "summary":"It should print well.","checks":[{"check":"solid","status":"pass","sentence":"The shape is a sound solid."}]}
        """#
        let rev = try HubCoding.decode(CadRevision.self, from: Data(json.utf8))
        XCTAssertEqual(rev.dimensionsMm, [44, 44, 8])
        XCTAssertEqual(rev.sizeText, "44 × 44 × 8 mm")
        XCTAssertEqual(rev.volumeCm3, 6.25)
        let list = try HubCoding.decode([CadDesignSummary].self,
                                        from: Data(#"[{"id":"d-1","name":"My gear","created_at":"2026-10-03T10:00:00Z","head":"r1","revisions":2}]"#.utf8))
        XCTAssertNotNil(list.first?.createdAt)
    }
}
