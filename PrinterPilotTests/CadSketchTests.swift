import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// The constrained sketch editor (docs/HUB-API-CONTRACT.md, "Sketches"): the vocabulary's sketch field, the hub's document read
/// and written without losing a name, the rules palette filtered from the hub's own table, the drawing tools, solving after the
/// finger lifts with the answer written back, conflicts named with their sentence, and the dimensions drawn ON the canvas.
/// Each test names the mutation it catches.
@MainActor
final class CadSketchTests: XCTestCase {

    private var vocab: CadVocabularyDoc { try! CadVocabularyDoc.parse(Data(MockCadVocabulary.json.utf8)) }
    private var extrudeField: CadFieldSpec { vocab.op("extrude")!.field("sketch")! }
    private var spec: CadSketchSpec { extrudeField.sketch! }
    private var rect: CadSketch { CadSketch(extrudeField.defaultValue)! }

    // MARK: The vocabulary

    /// MUTATION: delete `case "sketch": self = .sketch` -> the field is `.other("sketch")` and the editor never opens.
    func testTheHubsSketchFieldDecodesWithEveryRule() throws {
        XCTAssertEqual(extrudeField.kind, .sketch)
        XCTAssertEqual(spec.drawnOn, "flat")
        XCTAssertEqual(spec.rules.count, 17)
        XCTAssertEqual(spec.entities.map(\.type), ["line", "arc", "circle"])
        let d = try XCTUnwrap(spec.rule("distance"))
        XCTAssertTrue(d.hasValue); XCTAssertEqual(d.unit, "mm"); XCTAssertEqual(d.min, 0); XCTAssertEqual(d.max, 5000)
        XCTAssertEqual(spec.rule("angle")?.unit, "degrees")
        XCTAssertFalse(spec.rule("parallel")!.hasValue)
        XCTAssertEqual(spec.rule("horizontal")?.takes.count, 2, "a line, or two points")
        XCTAssertEqual(spec.maxPoints, 64); XCTAssertEqual(spec.extent, 600)
        XCTAssertEqual(vocab.op("revolve")?.field("sketch")?.sketch?.drawnOn, "side")
        XCTAssertTrue(vocab.op("revolve")!.field("sketch")!.sketch!.isHalfSection)
        XCTAssertEqual(vocab.variables?.functions.contains("sqrt"), true)
        XCTAssertEqual(vocab.variables?.maxVariables, 40)
    }

    /// An older hub: no `variables`, and a sketch field without its description is kept but not edited.
    func testAnOlderVocabularyHasNoVariablesAndAnUndescribedSketchIsNotEditable() throws {
        let json = #"{"schema":1,"max_steps":60,"steps":{"extrude":{"what":"x","fields":[{"name":"sketch","kind":"sketch","what":"outline"}]}}}"#
        let v = try CadVocabularyDoc.parse(Data(json.utf8))
        XCTAssertNil(v.variables)
        XCTAssertEqual(v.op("extrude")?.field("sketch")?.kind, .sketch)
        XCTAssertNil(v.op("extrude")?.field("sketch")?.sketch)
    }

    // MARK: The document

    func testTheHubsDocumentGoesBackAsItCameWithEveryName() throws {
        var k = rect
        k.points["Top_2"] = SIMD2(1, 2)
        k.extras["newer"] = .string("kept")
        let back = try XCTUnwrap(CadSketch(k.value))
        XCTAssertEqual(back, k)
        XCTAssertEqual(back.points["Top_2"], SIMD2(1, 2))
        XCTAssertEqual(rect.rules.first { $0.id == "d1" }?.value, 40)
    }

    /// MUTATION: drop the raw overwrite in `CadRevision.decode` -> `box_2.size.0` comes back as `box2.size.0` and `P1` as `_p1`.
    func testARevisionsPartKeepsLinkKeysAndSketchIDsExactly() throws {
        let json = #"""
        {"design":"d","revision":"r1","name":"N","ready":true,"checks":[],
         "variables":[{"name":"width","value":50,"formula":null,"problem":null}],
         "part":{"schema":1,"name":"N","ops":[{"id":"box_2","op":"box","size":[1,2,3]},
                 {"id":"e","op":"extrude","height":5,"sketch":{"points":{"P1":[0,0],"p_2":[1,0]},"entities":[],"constraints":[]}}],
                 "variables":[{"name":"width","value":50}],"links":{"box_2.size.0":"width","e.sketch.d1":"width/2"}}}
        """#
        let r = try CadRevision.decode(Data(json.utf8))
        let d = try XCTUnwrap(CadPartDraft(partDocument: r.partDocument))
        XCTAssertEqual(d.links["box_2.size.0"], "width")
        XCTAssertEqual(d.links["e.sketch.d1"], "width/2")
        let k = try XCTUnwrap(CadSketch(d.step("e")?.values["sketch"]))
        XCTAssertEqual(Set(k.points.keys), ["P1", "p_2"])
        XCTAssertEqual(r.variables, [CadVariable(name: "width", value: 50)])
        XCTAssertEqual(d.variables, [CadVariableDraft(name: "width", value: 50, formula: nil)])
    }

    func testTheSolversAnswerKeepsItsIDs() throws {
        let data = Data(#"{"points":{"Top_2":[1,2]},"radii":{"c_1":4},"dof":2,"state":"under","free":["Top_2"],"conflicts":[],"words":"2 more"}"#.utf8)
        let s = try CadSketchSolution.parse(data)
        XCTAssertEqual(s.points["Top_2"], SIMD2(1, 2))
        XCTAssertEqual(s.radii["c_1"], 4)
        XCTAssertEqual(s.dof, 2); XCTAssertTrue(s.solved); XCTAssertEqual(s.free, ["Top_2"])
    }

    // MARK: The rules palette

    /// MUTATION: make `CadSketchRules.accepts` return true -> a single line is offered "parallel" and this fails.
    func testThePaletteOffersOnlyTheRulesThatFitWhatIsChosen() {
        let k = rect
        func offered(_ sel: [String]) -> Set<String> { Set(CadSketchRules.offered(spec, selection: sel, in: k).map(\.rule.type)) }
        XCTAssertEqual(offered(["l1"]), ["horizontal", "vertical", "distance", "distance_x", "distance_y"])
        XCTAssertEqual(offered(["l1", "l2"]), ["parallel", "perpendicular", "equal", "angle"])
        XCTAssertEqual(offered(["p1", "l2"]), ["point_on", "midpoint"])
        XCTAssertEqual(offered(["p1", "p3"]), ["coincident", "horizontal", "vertical", "distance", "distance_x", "distance_y"])
        XCTAssertEqual(offered(["p1"]), ["fixed"])
        XCTAssertTrue(offered([]).isEmpty)
        var c = k; let centre = c.addPoint(SIMD2(5, 5)); let circle = c.addCircle(centre: centre, r: 3)!
        XCTAssertEqual(Set(CadSketchRules.offered(spec, selection: [circle], in: c).map(\.rule.type)), ["radius", "diameter"])
        XCTAssertEqual(Set(CadSketchRules.offered(spec, selection: [circle, "l1"], in: c).map(\.rule.type)), ["tangent"])
    }

    /// The order things were tapped decides which end is "a": a signed distance across is b minus a.
    func testANewMeasurementStartsAtWhatTheDrawingMeasuresInTappedOrder() throws {
        var k = rect
        let across = try XCTUnwrap(spec.rule("distance_x"))
        let fit = try XCTUnwrap(CadSketchRules.fit(across.takes[0], selection: ["p2", "p1"], in: k))
        XCTAssertEqual(fit["a"], "p2"); XCTAssertEqual(fit["b"], "p1")
        let id = try XCTUnwrap(CadSketchRules.apply(across, operands: fit, to: &k, limit: 200))
        XCTAssertEqual(k.rule(id)?.value, -40, "p1 is 40 mm left of p2")
        XCTAssertTrue(id.hasPrefix("d"))
    }

    // MARK: Drawing

    private func editor(_ k: CadSketch = CadSketch(), spec s: CadSketchSpec? = nil,
                        solve: CadSketchEditorModel.Solve? = nil) -> CadSketchEditorModel {
        CadSketchEditorModel(spec: s ?? spec, sketch: k, delay: 0, solve: solve, pause: { _ in })
    }

    /// Four taps and a tap back on the first point: a closed outline of four lines on four points, the level and upright ones held so.
    /// MUTATION: in `lineTap`, always carry on from the end -> the closing tap leaves a chain open and `lineStart` set.
    func testTheLineToolDrawsAClosedOutlineAndHoldsLevelLinesLevel() async {
        let m = editor()
        m.tool = .line
        m.lineTap(SIMD2(0, 0), reuse: nil)
        m.lineTap(SIMD2(40, 0.4), reuse: nil)
        m.lineTap(SIMD2(40, 20), reuse: nil)
        m.lineTap(SIMD2(0, 20), reuse: nil)
        let first = m.sketch.pointIDs.first { m.sketch.points[$0] == SIMD2(0, 0) }!
        m.lineTap(SIMD2(0, 0), reuse: first)
        XCTAssertEqual(m.sketch.entities.count, 4)
        XCTAssertEqual(m.sketch.points.count, 4)
        XCTAssertNil(m.lineStart, "joining the first point finishes the outline")
        XCTAssertEqual(CadSketchOutlines.loops(m.sketch).count, 1)
        XCTAssertEqual(m.sketch.rules.filter { $0.type == "horizontal" }.count, 2)
        XCTAssertEqual(m.sketch.rules.filter { $0.type == "vertical" }.count, 2)
        XCTAssertEqual(m.sketch.points.values.filter { $0.x == 40 }.map(\.y).sorted(), [0, 20], "the nearly level line was made level")
        m.undo()
        XCTAssertEqual(m.sketch.entities.count, 3, "each line is one undo")
    }

    /// A revolve's sketch is half a cross-section: no point may cross the middle line.
    /// MUTATION: drop `if spec.isHalfSection { q.x = max(0, q.x) }` -> the dragged point goes to -12.
    func testOnASideSketchNothingCrossesTheMiddleLine() {
        let side = vocab.op("revolve")!.field("sketch")!
        let m = editor(CadSketch(side.defaultValue)!, spec: side.sketch!)
        m.beginDrag("p2")
        m.drag("p2", to: SIMD2(-12, 3))
        m.endDrag()
        XCTAssertEqual(m.sketch.points["p2"]?.x, 0)
        m.tool = .line
        m.lineTap(SIMD2(-5, 30), reuse: nil)
        XCTAssertEqual(m.lineStartPosition?.x, 0)
    }

    // MARK: Loft and sweep (hub #377): what each field draws

    func testLoftAndSweepFieldsSayWhatTheyDraw() throws {
        let loft = try XCTUnwrap(vocab.op("loft")), sweep = try XCTUnwrap(vocab.op("sweep"))
        for f in ["bottom", "top"] {
            let s = try XCTUnwrap(loft.field(f)?.sketch)
            XCTAssertEqual(s.draws, "outline"); XCTAssertFalse(s.isPath); XCTAssertFalse(s.isHalfSection)
        }
        let path = try XCTUnwrap(sweep.field("path")?.sketch), profile = try XCTUnwrap(sweep.field("profile")?.sketch)
        XCTAssertEqual(path.drawnOn, "side"); XCTAssertTrue(path.isPath)
        XCTAssertFalse(path.isHalfSection, "a path drawn from the side is not a half cross-section")
        XCTAssertFalse(path.shapeWords.isEmpty)
        XCTAssertEqual(profile.drawnOn, "across"); XCTAssertEqual(profile.draws, "outline")
        XCTAssertEqual(spec.draws, "outlines", "an extrude takes outlines with holes")
    }

    /// A sweep's path is OPEN and may go left of (0, 0): no "join the ends" warning, no clamping. One that closes is told so.
    /// MUTATION: `isHalfSection` back to `drawnOn == "side"` -> the dragged path end is held at 0 and this fails; MUTATION: drop
    /// the `isPath` branch of `shapeNote` -> the closing path is not reported.
    func testASweepPathIsOpenMayGoEitherWayAndIsToldWhenItCloses() throws {
        let f = try XCTUnwrap(vocab.op("sweep")?.field("path"))
        let m = editor(CadSketch(f.defaultValue)!, spec: f.sketch!)
        XCTAssertNil(m.shapeNote, "an open path is exactly what is wanted")
        XCTAssertTrue(CadSketchOutlines.loops(m.sketch).isEmpty)
        m.beginDrag("p4"); m.drag("p4", to: SIMD2(-30, 40)); m.endDrag()
        XCTAssertEqual(m.sketch.points["p4"]?.x, -30, "a path may cross the upright line through (0, 0)")
        m.tool = .line
        m.lineTap(SIMD2(-30, 40), reuse: "p4"); m.lineTap(SIMD2(0, 0), reuse: "p1")
        XCTAssertNotNil(m.shapeNote, "a path that closes on itself is reported")
        XCTAssertTrue(m.shapeNote!.contains("closes"), m.shapeNote!)
    }

    func testALoftOutlineWithTwoPiecesIsToldItNeedsExactlyOne() throws {
        let f = try XCTUnwrap(vocab.op("loft")?.field("top"))
        let m = editor(CadSketch(f.defaultValue)!, spec: f.sketch!)
        XCTAssertNil(m.shapeNote)
        m.tool = .circle
        m.circleDrag(centre: SIMD2(40, 40), reuse: nil, edge: SIMD2(45, 40))
        XCTAssertEqual(m.shapeNote, "This needs exactly one closed outline: no holes and no separate pieces.")
        let extrude = editor(rect)
        extrude.tool = .circle
        extrude.circleDrag(centre: SIMD2(0, 0), reuse: nil, edge: SIMD2(5, 0))
        XCTAssertNil(extrude.shapeNote, "an extrude takes a hole")
    }

    // MARK: Solving

    private func answer(_ state: String = "exact", points: [String: SIMD2<Double>] = [:], radii: [String: Double] = [:],
                        dof: Int = 0, free: [String] = [], conflicts: [String] = [], words: String = "Every point is held in place: this sketch is completely defined.") -> CadSketchSolution {
        CadSketchSolution(points: points, radii: radii, dof: dof, state: state, free: free, conflicts: conflicts, words: words)
    }

    /// Nothing is sent while the finger moves; one solve when it lifts, and its points and radii are written back.
    /// MUTATION: delete the write-back loop in `adopt` -> p3 stays where it was dragged and this fails.
    func testItSolvesWhenTheFingerLiftsAndWritesTheAnswerBack() async throws {
        var k = rect
        let c = k.addPoint(SIMD2(20, 10)); let circle = k.addCircle(centre: c, r: 3)!
        var sent: [[String: Any]] = []
        let m = editor(k, solve: { body in
            sent.append(body)
            return self.answer(points: ["p3": SIMD2(40, 20)], radii: [circle: 4.5])
        })
        m.beginDrag("p3")
        for x in stride(from: 41.0, through: 55, by: 1) { m.drag("p3", to: SIMD2(x, 26)) }
        XCTAssertEqual(sent.count, 0, "nothing is sent while the finger moves")
        XCTAssertEqual(m.sketch.points["p3"], SIMD2(55, 26), "the point follows the finger at once")
        m.endDrag()
        await m.settle()
        XCTAssertEqual(sent.count, 1)
        let sentPoints = try XCTUnwrap(sent.first?["points"] as? [String: Any])
        XCTAssertEqual((sentPoints["p3"] as? [Double]) ?? [], [55, 26], "the drawing as dragged is what the hub solves")
        XCTAssertEqual(m.sketch.points["p3"], SIMD2(40, 20))
        XCTAssertEqual(m.sketch.entity(circle)?.r, 4.5)
        XCTAssertEqual(m.state, "exact")
        XCTAssertEqual(m.badge, "Every point is held in place: this sketch is completely defined.")
        m.undo()
        XCTAssertEqual(m.sketch.points["p3"], rect.points["p3"], "undo goes back to before the drag")
    }

    /// An answer for a drawing that changed while it was asked for is not written over the newer drawing.
    /// MUTATION: drop `self.sketch == sent` from the guard -> the stale answer moves p1 and this fails.
    func testAnAnswerForAnOlderDrawingIsThrownAway() async {
        var m: CadSketchEditorModel!
        m = editor(rect, solve: { _ in
            m.sketch.points["p1"] = SIMD2(-30, -30)                 // the customer kept drawing while the hub worked
            return self.answer(points: ["p1": SIMD2(-20, -10), "p2": SIMD2(20, -10)])
        })
        m.scheduleSolve()
        await m.settle()
        XCTAssertEqual(m.sketch.points["p1"], SIMD2(-30, -30))
        XCTAssertNil(m.solution)
    }

    /// Rules that cannot all be true are red, named, with what each does in the hub's words. The drawing is left as drawn.
    func testConflictingRulesAreNamedWithTheirSentence() async throws {
        var k = rect
        k.addRule("distance", on: "l1", value: 55)
        let extra = k.rules.last!.id
        let m = editor(k, solve: { _ in
            self.answer("over", points: ["p1": SIMD2(0, 0)], conflicts: [extra],
                        words: "The rule \(extra) cannot be true together with the others. Remove or change it.")
        })
        m.scheduleSolve()
        await m.settle()
        XCTAssertTrue(m.isConflict(extra))
        XCTAssertFalse(m.isConflict("d1"))
        XCTAssertEqual(m.sketch.points["p1"], rect.points["p1"], "a drawing the rules cannot fit is left as drawn")
        let line = try XCTUnwrap(m.conflictSentences.first)
        XCTAssertEqual(line.id, extra)
        XCTAssertTrue(line.text.contains("sets the straight distance between two points, or the length of a line (55 mm)"), line.text)
        XCTAssertEqual(m.badge, "The rule \(extra) cannot be true together with the others. Remove or change it.")
    }

    func testAnOlderMacSaysSoInWordsAndTheDrawingStillWorks() async {
        let m = editor(rect, solve: { _ in throw HubError.notFound })
        m.scheduleSolve()
        await m.settle()
        XCTAssertEqual(m.badge, CadSketchEditorModel.needsNewerHub)
        XCTAssertNil(m.state)
        m.setValue("d1", 60)
        XCTAssertEqual(m.sketch.rule("d1")?.value, 60)
    }

    /// Typing a measurement keeps it in the hub's range; taking a line away takes its rules and their links with it.
    func testValuesStayInRangeAndDeletingTakesRulesAndLinksAlong() {
        let m = CadSketchEditorModel(spec: spec, sketch: rect, links: ["d1": "width"], delay: 0, solve: nil, pause: { _ in })
        m.setValue("d2", -4)
        XCTAssertEqual(m.sketch.rule("d2")?.value, 0, "a distance is never below the hub's 0")
        m.toggle("l1")
        m.deleteSelection()
        XCTAssertNil(m.sketch.entity("l1"))
        XCTAssertNil(m.sketch.rule("d1"), "the length of a line that is gone")
        XCTAssertNil(m.sketch.rule("k2"))
        XCTAssertNil(m.links["d1"], "and the link to it")
        XCTAssertNotNil(m.sketch.points["p1"], "p1 is still the end of l4")
    }

    // MARK: The demo Mac's solver

    func testTheDemoSolverAgreesWithTheHubOnTheDefaultRectangle() throws {
        let exact = MockSketchSolver.solve(rect)
        XCTAssertEqual(exact.state, "exact"); XCTAssertEqual(exact.dof, 0)
        var under = rect; under.rules.removeAll { $0.id == "d1" }
        let u = MockSketchSolver.solve(under)
        XCTAssertEqual(u.state, "under"); XCTAssertEqual(u.dof, 1)
        XCTAssertEqual(Set(u.free), ["p2", "p3"])
        XCTAssertEqual(u.words, "1 more measurement or rule would fix this sketch completely. These can still move: p2, p3.")
        var changed = rect; changed.rules[changed.rules.firstIndex { $0.id == "d1" }!].value = 60
        let c = MockSketchSolver.solve(changed)
        XCTAssertEqual(c.points["p2"]!.x, 40, accuracy: 1e-6, "p1 is pinned at -20, so a 60 mm side ends at 40")
        var over = rect; over.addRule("distance", on: "l1", value: 55)
        let o = MockSketchSolver.solve(over)
        XCTAssertEqual(o.state, "over")
        XCTAssertTrue(o.conflicts.contains(over.rules.last!.id))
    }

    // MARK: Dimensions on the canvas

    /// A measurement is drawn as a dimension BY the line it measures, not only listed.
    /// MUTATION: return [] from `CadSketchLayout.dimensions` -> no label on the canvas.
    func testEachMeasurementIsADimensionBesideWhatItMeasures() throws {
        let f = SketchFrame(scale: 4, origin: CGPoint(x: 200, y: 200))
        let dims = CadSketchLayout.dimensions(rect, frame: f, formulas: ["d2": "depth"])
        XCTAssertEqual(dims.map(\.id).sorted(), ["d1", "d2"])
        let d1 = try XCTUnwrap(dims.first { $0.id == "d1" })
        XCTAssertEqual(d1.text, "40")
        // l1 is the bottom edge (y = -10 mm, screen y 240), from x -20 to 20 mm: its label sits below it, centred.
        XCTAssertEqual(d1.label.x, 200, accuracy: 0.5)
        XCTAssertGreaterThan(d1.label.y, 240)
        XCTAssertEqual(d1.arrows.count, 2)
        XCTAssertEqual(dims.first { $0.id == "d2" }?.text, "20 = depth", "a linked measurement shows its formula")
        let glyphs = CadSketchLayout.glyphs(rect, frame: f)
        XCTAssertEqual(Set(glyphs.map(\.text)), ["⚲", "H", "V"])
        let m = editor(rect)
        XCTAssertEqual(m.hit(d1.label, frame: f, dimensions: dims, glyphs: glyphs), .dimension("d1"))
    }

    // MARK: Hosted: the editor as drawn

    private func solvedModel() -> CadSketchEditorModel {
        var k = rect
        k.rules.removeAll { $0.id == "d1" }
        return editor(k, solve: { _ in
            self.answer("under", points: k.points, dof: 1, free: ["p2", "p3"],
                        words: "1 more measurement or rule would fix this sketch completely. These can still move: p2, p3.")
        })
    }

    /// MUTATION: delete the dimension overlay `ForEach(dims)` -> the label is not laid out on the canvas.
    func testHostedTheMeasurementIsOnTheCanvasWithTheBadge() async throws {
        let m = solvedModel()
        let found = await HostedUI.identifiers(in: CadSketchEditorView(title: "Outline", model: m) { _, _, _ in }, wait: 1.5)
        let ids = HostedUI.ids(found)
        XCTAssertTrue(ids.contains("cadSketchDim-d2"), "\(ids)")
        XCTAssertTrue(ids.contains("cadSketchBadge"))
        let canvasLabel = try XCTUnwrap(found.last { $0.identifier == "cadSketchDim-d2" })
        let p2 = try XCTUnwrap(found.last { $0.identifier == "cadSketchPoint-p2" })
        let p3 = try XCTUnwrap(found.last { $0.identifier == "cadSketchPoint-p3" })
        // l2 runs upright from p2 to p3; its length is drawn beside it, between the two ends.
        XCTAssertGreaterThan(canvasLabel.frame.midY, min(p2.frame.midY, p3.frame.midY))
        XCTAssertLessThan(canvasLabel.frame.midY, max(p2.frame.midY, p3.frame.midY))
        XCTAssertEqual(m.badge, "1 more measurement or rule would fix this sketch completely. These can still move: p2, p3.")
    }

    /// Points that can still move are drawn in a different colour from held ones.
    /// MUTATION: draw every point in `Theme.text` -> the free point's pixel is not orange.
    func testHostedFreePointsAreDrawnOrange() async throws {
        let m = solvedModel()
        m.scheduleSolve(); await m.settle()                       // the render below holds the main actor, so solve first
        XCTAssertEqual(m.state, "under")
        var probes: [String: CGRect] = [:]
        let view = CadSketchEditorView(title: "Outline", model: m) { _, _, _ in }
            .environment(\.uiProbe, { id, rect in probes[id] = rect })
        let img = render(view)
        let free = try XCTUnwrap(probes["cadSketchPoint-p2"]), held = try XCTUnwrap(probes["cadSketchPoint-p1"])
        let f = pixel(img, CGPoint(x: free.midX, y: free.midY)), h = pixel(img, CGPoint(x: held.midX, y: held.midY))
        XCTAssertGreaterThan(f.r, 200, "free point is orange: \(f)"); XCTAssertLessThan(f.b, 120, "\(f)")
        XCTAssertLessThan(h.r, 90, "held point is dark: \(h)")
    }

    private func render<V: View>(_ content: V, size: CGSize = CGSize(width: 390, height: 844)) -> UIImage {
        let host = UIHostingController(rootView: content)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(1.0))
        let image = UIGraphicsImageRenderer(size: size).image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/sketch-editor-free-points.png"))
        }
        window.isHidden = true
        return image
    }

    private func pixel(_ image: UIImage, _ p: CGPoint) -> (r: Int, g: Int, b: Int) {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height, s = CGFloat(w) / image.size.width
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        let x = Int(p.x * s), y = Int(p.y * s), i = (y * w + x) * 4
        return (Int(data[i]), Int(data[i + 1]), Int(data[i + 2]))
    }
}

/// Pictures of the round's screens on the demo Mac, for the pull request. Only with `PP_SHOTS_DIR` set.
@MainActor
final class CadSketchShotsTests: XCTestCase {
    func testShotsOfTheSketchEditorAndVariables() async throws {
        guard let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty else { throw XCTSkip("no PP_SHOTS_DIR") }
        let hub = MockHub()
        let m = CadWorkbenchModel(hub: { hub })
        await m.load()
        m.draft.name = "Bracket"
        let e = try XCTUnwrap(m.addStep(try XCTUnwrap(m.op("extrude"))))
        m.setVariable(CadVariableDraft(name: "width", value: 50))
        m.setVariable(CadVariableDraft(name: "half", value: nil, formula: "width / 2"))
        m.link("\(e).sketch.d1", to: "width")
        _ = await m.build()
        let field = try XCTUnwrap(m.op("extrude")?.field("sketch"))
        let k = try XCTUnwrap(CadSketch(m.draft.step(e)?.values["sketch"]))
        let ed = CadSketchEditorModel(spec: field.sketch!, sketch: k, links: ["d1": "width"], variables: m.variablesForLinking,
                                      variablesSpec: m.vocabulary?.variables, delay: 0,
                                      solve: { try MockSketchSolver.solve($0) }, pause: { _ in })
        ed.scheduleSolve(); await ed.settle()
        shot(dir, "mock-1-sketch-editor-linked", CadSketchEditorView(title: "Outline, seen from above", model: ed) { _, _, _ in })
        var under = k; under.rules.removeAll { $0.id == "d2" }
        let ed2 = CadSketchEditorModel(spec: field.sketch!, sketch: under, delay: 0, solve: { try MockSketchSolver.solve($0) }, pause: { _ in })
        ed2.scheduleSolve(); await ed2.settle()
        ed2.toggle("l2")
        shot(dir, "mock-2-sketch-under-palette", CadSketchEditorView(title: "Outline, seen from above", model: ed2) { _, _, _ in })
        m.refreshPreview(); await m.preview.settle()
        shot(dir, "mock-3-variables-card", List { CadVariablesSection(model: m, editing: .constant(nil), adding: .constant(false), deleting: .constant(nil)) })
        shot(dir, "mock-4-step-editor", NavigationStack { CadStepEditorView(model: m, stepID: e, hub: { hub }) }, size: CGSize(width: 390, height: 1800))
    }

    private func shot<V: View>(_ dir: String, _ name: String, _ v: V, size: CGSize = CGSize(width: 390, height: 844)) {
        let host = UIHostingController(rootView: v)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.rootViewController = host
        window.makeKeyAndVisible()
        RunLoop.current.run(until: Date().addingTimeInterval(1.5))
        let img = UIGraphicsImageRenderer(size: size).image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        try? img.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
        window.isHidden = true
    }
}
