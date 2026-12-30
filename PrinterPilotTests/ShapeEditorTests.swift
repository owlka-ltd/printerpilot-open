import XCTest
@testable import PrinterPilot

/// The settings screen's model: what can be built, what the build sends, and what happens to the customer's work when the
/// Mac says no.
@MainActor
final class ShapeEditorTests: XCTestCase {
    private func spec(_ id: String) -> ShapeSpec { MockShapes.catalogue().spec(id)! }

    private func settle(_ m: ShapeEditorModel, timeout: TimeInterval = 5) async {
        let end = Date().addingTimeInterval(timeout)
        while m.preview.state == .working, Date() < end { try? await Task.sleep(nanoseconds: 10_000_000) }
    }

    func testOpeningTheScreenShowsTheShapeAtItsDefaultsWithItsOwnName() async {
        let hub = MockHub()
        let m = ShapeEditorModel(spec: spec("box"), hub: { hub }, debounce: 20_000_000)
        XCTAssertEqual(m.name, "Box")
        XCTAssertTrue(m.canBuild)
        m.start(); await settle(m)
        XCTAssertEqual(m.preview.current?.sizeText, "40 × 30 × 20 mm")
    }

    func testChangingASettingUpdatesThePreview() async throws {
        let hub = MockHub()
        let m = ShapeEditorModel(spec: spec("box"), hub: { hub }, debounce: 20_000_000)
        m.start(); await settle(m)
        m.draft.setNumber(try XCTUnwrap(m.draft.spec.params.first { $0.name == "height" }), 55)
        XCTAssertEqual(m.preview.state, .working, "asking begins as soon as a setting changes")
        await settle(m)
        XCTAssertEqual(m.preview.current?.sizeText, "40 × 30 × 55 mm")
    }

    /// MUTATION: delete the forwarding in `ShapeEditorModel.init` and the Build button stays lit while the Mac refuses.
    func testAScreenWatchingTheModelIsToldWhenThePreviewChanges() async throws {
        let hub = MockHub()
        let m = ShapeEditorModel(spec: spec("box"), hub: { hub }, debounce: 10_000_000)
        var told = 0
        let sub = m.objectWillChange.sink { told += 1 }
        m.start(); await settle(m)
        XCTAssertGreaterThan(told, 0, "the preview finishing must reach whoever draws the Build button")
        sub.cancel()
    }

    func testAnEmptyNameCannotBeBuiltAndSaysWhy() {
        let m = ShapeEditorModel(spec: spec("box"), hub: { nil })
        m.name = "   "
        XCTAssertFalse(m.canBuild)
        XCTAssertEqual(m.cannotBuildBecause, "Give it a name.")
    }

    /// The customer is told while the setting is still under their thumb, and Build is off, with the Mac's sentence.
    func testARefusedSettingTurnsBuildOffWithTheHubsWords() async throws {
        let hub = MockHub()
        let m = ShapeEditorModel(spec: spec("box"), hub: { hub }, debounce: 20_000_000)
        m.start(); await settle(m)
        m.draft.setNumber(try XCTUnwrap(m.draft.spec.params.first { $0.name == "corner_radius" }), 30)
        await settle(m)
        XCTAssertFalse(m.canBuild)
        XCTAssertTrue(try XCTUnwrap(m.cannotBuildBecause).contains("corner rounding"))
        m.draft.reset(try XCTUnwrap(m.draft.spec.params.first { $0.name == "corner_radius" }))
        await settle(m)
        XCTAssertTrue(m.canBuild)
    }

    func testBuildingSendsTheShapeAndEverySettingAndReturnsTheBuiltDesign() async throws {
        let hub = MockHub()
        let designs = DesignModel(hub: { hub })
        let m = ShapeEditorModel(spec: spec("star"), hub: { hub }, debounce: 20_000_000)
        m.name = "Sheriff badge"
        m.draft.setNumber(try XCTUnwrap(m.draft.spec.params.first { $0.name == "points" }), 6)
        let rev = await m.build(into: designs)
        let made = try XCTUnwrap(rev)
        XCTAssertEqual(made.name, "Sheriff badge")
        XCTAssertNotNil(made.dimensionsMm, "the size came back: the same decode bug that hid it is fixed")
        XCTAssertTrue(made.ready)
        let part = await hub.cadCreatedParts.first
        let op = try XCTUnwrap(((part?["ops"] as? [[String: Any]]))?.first)
        XCTAssertEqual(op["op"] as? String, "shape")
        XCTAssertEqual(op["kind"] as? String, "star")
        XCTAssertEqual((op["params"] as? [String: Any])?["points"] as? Int, 6)
        XCTAssertNotNil((op["params"] as? [String: Any])?["diameter"], "every setting is sent, not just the changed ones")
        XCTAssertEqual(made.shapeKind, "star", "what was built says which shape it is, so the result screen can draw it")
        XCTAssertEqual(made.shapeParams["points"], .number(6))
        XCTAssertEqual(designs.designs.count, 1, "the list of designs was reloaded")
        XCTAssertFalse(m.building)
    }

    func testAFailedBuildKeepsEverythingTheCustomerSetAndShowsTheReason() async throws {
        // a hub that is not there: the build fails, and the name and the numbers must survive it
        let designs = DesignModel(hub: { nil })
        let m = ShapeEditorModel(spec: spec("box"), hub: { nil })
        m.name = "My box"
        m.draft.setNumber(try XCTUnwrap(m.draft.spec.params.first { $0.name == "width" }), 77)
        let rev = await m.build(into: designs)
        XCTAssertNil(rev)
        XCTAssertEqual(m.buildProblem, "Connect your Mac first.")
        XCTAssertEqual(m.name, "My box")
        XCTAssertEqual(m.draft.number(try XCTUnwrap(m.draft.spec.params.first { $0.name == "width" })), 77)
    }

    func testADrawingThatCrossesItselfIsCaughtOnThePhoneBeforeTheMacIsAsked() async throws {
        let hub = MockHub()
        let m = ShapeEditorModel(spec: spec("draw_outline"), hub: { hub }, debounce: 20_000_000)
        let p = try XCTUnwrap(m.draft.spec.params.first { $0.kind == .points })
        m.draft.setPoints(p, [[-20, -20], [20, 20], [20, -20], [-20, 20]])      // a bow tie
        XCTAssertFalse(m.canBuild)
        XCTAssertTrue(try XCTUnwrap(m.sketchProblem).contains("crosses the line"))
        let designs = DesignModel(hub: { hub })
        let rev = await m.build(into: designs)
        XCTAssertNil(rev)
        let made = await hub.cadCreatedParts
        XCTAssertTrue(made.isEmpty, "nothing was sent")
    }

    func testBuildingRemembersTheShapeForNextTime() async throws {
        let suite = UserDefaults.standard
        let before = RecentShapes().ids
        defer { suite.set(before, forKey: "recentShapeIDs") }
        let hub = MockHub()
        let m = ShapeEditorModel(spec: spec("cylinder"), hub: { hub }, debounce: 20_000_000)
        _ = await m.build(into: DesignModel(hub: { hub }))
        XCTAssertEqual(RecentShapes().ids.first, "cylinder")
    }
}
