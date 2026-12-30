import SceneKit
import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// Drag handles on the live model (`CadHandles.swift`): which steps get them, how a drag becomes numbers, that a drag of any
/// length is ONE undo, where the handles are drawn, and that a finger on a handle is found and measured in plate millimetres.
@MainActor
final class CadHandlesTests: XCTestCase {

    // MARK: Fixtures

    /// A 20 x 10 x 6 mm block, its footprint centred on (5, -3) and its base at z = 1, so the viewer's shift is not zero.
    private static let block: Data = {
        let (x0, x1, y0, y1, z0, z1): (Float, Float, Float, Float, Float, Float) = (-5, 15, -8, 2, 1, 7)
        let v: [SIMD3<Float>] = [[x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0], [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]]
        let faces: [(Int, Int, Int)] = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
                                        (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
        return CadLiveEditingTests.stl(v, faces)
    }()

    private func field(_ name: String, _ kind: String, lo: Double, hi: Double, unit: String = "mm") -> [String: Any] {
        ["name": name, "kind": kind, "what": name, "min": lo, "max": hi, "unit": unit]
    }

    /// The hub's real field names and ranges for these three steps (`cad/schema.py`).
    private lazy var vocab: CadVocabularyDoc = {
        let at: [String: Any] = ["name": "at", "kind": "vec3", "what": "position", "min": -1000, "max": 1000, "default": [0, 0, 0], "unit": "mm"]
        let rot: [String: Any] = ["name": "rotate_z", "kind": "num", "what": "turn", "min": -360, "max": 360, "default": 0, "unit": "degrees"]
        let doc: [String: Any] = ["schema": 1, "steps": [
            "box": ["what": "a box", "fields": [field("size", "vec3", lo: 0.4, hi: 600), at, rot]],
            "cylinder": ["what": "a cylinder", "fields": [field("diameter", "num", lo: 0.4, hi: 600), at]],
            "fillet": ["what": "rounded edges", "fields": [field("radius", "num", lo: 0.2, hi: 30)]],
        ]]
        return try! CadVocabularyDoc.parse(JSONSerialization.data(withJSONObject: doc))
    }()

    private func step(_ op: String, _ values: [String: CadValue] = [:]) -> CadStep { CadStep(id: op, op: op, values: values) }

    // MARK: Which steps have handles

    /// MUTATION: return a placement for any step (drop the `at` guard) and the rounding gets handles it cannot use.
    func testOnlyAStepWithAPositionHasHandlesAndOnlyAStepThatTurnsHasARing() {
        let box = CadPlacement.of(step("box", ["at": .array([.number(4), .number(-2), .number(1)]), "rotate_z": .number(30)]), op: vocab.op("box"))
        XCTAssertEqual(box, CadPlacement(at: SIMD3(4, -2, 1), rotateZ: 30))
        XCTAssertEqual(CadPlacement.of(step("box"), op: vocab.op("box")), CadPlacement(at: .zero, rotateZ: 0), "the hub's defaults when unset")
        XCTAssertEqual(CadPlacement.of(step("cylinder"), op: vocab.op("cylinder"))?.rotateZ, nil, "a cylinder cannot be turned: no ring")
        XCTAssertNil(CadPlacement.of(step("fillet"), op: vocab.op("fillet")), "rounded edges have nothing to move")
        XCTAssertNil(CadPlacement.of(step("box"), op: nil), "an operation the hub no longer lists")
    }

    // MARK: A drag becomes numbers

    func testADragSnapsToHalfMillimetresAndFiveDegreesAndStaysInTheHubsRange() {
        let o = vocab.op("box")!
        let start = CadPlacement(at: SIMD3(1, 2, 0), rotateZ: 170)
        let slid = CadHandleMath.apply(.slid(SIMD2(3.37, -1.12)), to: start, atField: o.field("at"), rotField: o.field("rotate_z"))
        XCTAssertEqual(slid.at, SIMD3(4.5, 1, 0))
        XCTAssertEqual(CadHandleMath.apply(.lifted(2.26), to: start, atField: o.field("at"), rotField: nil).at.z, 2.5)
        XCTAssertEqual(CadHandleMath.apply(.slid(SIMD2(5000, 0)), to: start, atField: o.field("at"), rotField: nil).at.x, 1000,
                       "never past the hub's published range")
        let turned = CadHandleMath.apply(.turned(22), to: start, atField: nil, rotField: o.field("rotate_z"))
        XCTAssertEqual(turned.rotateZ, -170, "170 + 22 snaps to 190, written as -170")
        XCTAssertEqual(CadHandleMath.apply(.turned(40), to: CadPlacement(at: .zero, rotateZ: nil), atField: nil, rotField: nil).rotateZ, nil,
                       "a step that cannot turn is not given a turn")
    }

    /// Crossing the back of the ring is a small turn, not a whole one.
    func testTheRingTakesTheShortWayRound() {
        XCTAssertEqual(CadHandleMath.delta(from: 170, to: -170), 20)
        XCTAssertEqual(CadHandleMath.delta(from: -170, to: 170), -20)
        XCTAssertEqual(CadHandleMath.angle(of: SIMD2(0, 5), around: .zero), 90, accuracy: 1e-9)
    }

    func testTheArrowMeasuresTheFingerAlongItsDirectionOnScreen() {
        // One millimetre up is 4 points up the screen (y grows downward).
        XCTAssertEqual(CadHandleMath.lift(translation: CGPoint(x: 3, y: -20), perMm: CGVector(dx: 0, dy: -4)), 5, accuracy: 1e-9)
        XCTAssertEqual(CadHandleMath.lift(translation: CGPoint(x: 50, y: 0), perMm: CGVector(dx: 0, dy: -4)), 0, accuracy: 1e-9,
                       "sideways along a vertical arrow lifts nothing")
    }

    // MARK: One drag, one undo

    /// A drag that lasts five seconds is still ONE undo, and it never joins the edit before it.
    /// MUTATION: delete `dragStart == nil` from the draft's `didSet` (or the `record` in `.ended`) and undo walks the drag back in
    /// pieces, or takes the size change with it.
    func testADragOfAnyLengthIsOneUndoAndUndoPutsTheStepBack() async throws {
        var clock = Date(timeIntervalSince1970: 0)
        let hub = MockHub()
        let m = CadWorkbenchModel(hub: { hub }, preview: CadLivePreview(delay: 0, fetch: { p, d in try await hub.cadPreviewPart(part: p, design: d) }),
                                  now: { clock })
        await m.load()
        let box = try XCTUnwrap(m.addStep(m.op("box")!))
        clock += 5
        m.draft.set("size", to: .array([.number(30), .number(20), .number(10)]), in: box)
        let sized = m.draft
        clock += 0.2                                             // within the coalescing window of the size change
        m.handle(.began(.slide), on: box)
        for i in 1...50 {
            clock += 0.1
            m.handle(.slid(SIMD2(Double(i) * 0.4, 0)), on: box)
        }
        m.handle(.ended, on: box)
        XCTAssertEqual(m.placement(of: box)?.at, SIMD3(20, 0, 0), "the step's own field followed the finger, snapped")
        XCTAssertEqual(m.draft.step(box)?.values["size"], .array([.number(30), .number(20), .number(10)]), "only the position moved")
        m.undo()
        XCTAssertEqual(m.draft, sized, "one undo takes the whole drag back and nothing else")
        m.undo()
        XCTAssertNotEqual(m.draft.step(box)?.values["size"], .array([.number(30), .number(20), .number(10)]),
                          "the size change is its own undo")
    }

    func testTurningWritesTheTurnAndAStepWithNoPositionIgnoresHandles() async throws {
        let m = CadWorkbenchModel(hub: { MockHub() })
        await m.load()
        let box = try XCTUnwrap(m.addStep(m.op("box")!))
        m.handle(.began(.turn), on: box); m.handle(.turned(47), on: box); m.handle(.ended, on: box)
        XCTAssertEqual(m.draft.step(box)?.values["rotate_z"], .number(45))
        let before = m.draft
        let fillet = try XCTUnwrap(m.addStep(m.op("fillet")!))
        let withFillet = m.draft
        XCTAssertNil(m.placement(of: fillet))
        m.handle(.began(.slide), on: fillet); m.handle(.slid(SIMD2(10, 10)), on: fillet); m.handle(.ended, on: fillet)
        XCTAssertEqual(m.draft, withFillet, "nothing to move")
        XCTAssertNotEqual(before, withFillet)
    }

    // MARK: Where the handles are drawn

    private func hosted(_ c: ModelViewerController) -> (UIWindow, SCNView) {
        let host = UIHostingController(rootView: ModelViewerView(controller: c).frame(width: 360, height: 300))
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(x: 0, y: 0, width: 360, height: 300)
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.3))
        return (window, c.view!)
    }

    /// The handles sit at the step's HUB position, in the frame of the mesh on screen, which the viewer has moved to centre it.
    /// MUTATION: place the handles at `sceneSpace(at)` without subtracting the mesh's shift and the slide point is 5 mm off.
    func testHandlesAreDrawnAtTheStepsPositionInTheFrameOfTheMeshOnScreen() throws {
        let c = ModelViewerController()
        XCTAssertTrue(c.show(Self.block))
        let p = CadPlacement(at: SIMD3(5, -3, 1), rotateZ: 0)          // the block's own footprint middle, on its base
        c.setHandles(p)
        let node = try XCTUnwrap(c.handleNodeForTests)
        XCTAssertEqual(node.position.x, 0, accuracy: 1e-4); XCTAssertEqual(node.position.y, 0, accuracy: 1e-4)
        XCTAssertEqual(node.position.z, 0, accuracy: 1e-4, "the middle of the base is the middle of the grid")
        let back = try XCTUnwrap(c.hubPoint(scene: try XCTUnwrap(c.scenePoint(hub: SIMD3(12, 7, -4)))))
        XCTAssertEqual(back.x, 12, accuracy: 1e-4); XCTAssertEqual(back.y, 7, accuracy: 1e-4); XCTAssertEqual(back.z, -4, accuracy: 1e-4)
        XCTAssertNotNil(node.childNodes.first { $0.name == "handle-turn" }, "a step that turns has a ring")
        c.setHandles(CadPlacement(at: .zero, rotateZ: nil))
        XCTAssertNil(c.handleNodeForTests?.childNodes.first { $0.name == "handle-turn" }, "a step that cannot turn has none")
        c.setHandles(nil)
        XCTAssertNil(c.handleNodeForTests)
    }

    /// A finger on the disc is found as the disc, and a point of the screen is measured back to the plate millimetres it shows.
    /// MUTATION: return nil from `handle(at:)`, or use the unturned `rootNode` without the handle root, and this fails.
    func testAFingerOnAHandleIsFoundAndAScreenPointIsMeasuredOnThePlate() throws {
        let c = ModelViewerController()
        let (window, v) = hosted(c)
        defer { window.isHidden = true }
        XCTAssertTrue(c.show(Self.block))
        c.setHandles(CadPlacement(at: SIMD3(5, -3, 1), rotateZ: 0))
        RunLoop.current.run(until: Date().addingTimeInterval(0.2))
        c.refreshHandleScreenPoints()
        let slide = try XCTUnwrap(c.handleScreenPoints[.slide])
        XCTAssertTrue(v.bounds.contains(slide), "the disc is on screen at \(slide)")
        XCTAssertEqual(c.handle(at: slide), .slide)
        XCTAssertEqual(c.handle(at: try XCTUnwrap(c.handleScreenPoints[.lift])), .lift)
        XCTAssertNil(c.handle(at: CGPoint(x: 4, y: 4)), "a corner of the view is no handle")
        // A known plate point, projected to the screen, comes back as the same plate point.
        let s = v.projectPoint(try XCTUnwrap(c.scenePoint(hub: SIMD3(9, 1, 1))))
        let onPlate = try XCTUnwrap(ModelViewerView.Coordinator.onPlate(v, c, at: CGPoint(x: CGFloat(s.x), y: CGFloat(s.y)), height: 1))
        XCTAssertEqual(onPlate.x, 9, accuracy: 0.05); XCTAssertEqual(onPlate.y, 1, accuracy: 0.05)
        XCTAssertLessThan(ModelViewerView.Coordinator.screenPerMm(v, c, at: SIMD3(5, -3, 1)).dy, 0, "up the model is up the screen")
    }

    // MARK: Pixels

    private func count(_ img: UIImage, near colour: UIColor) -> Int {
        guard let cg = img.cgImage else { return 0 }
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
        colour.getRed(&r, green: &g, blue: &b, alpha: &a)
        let t = (Int(r * 255), Int(g * 255), Int(b * 255))
        var n = 0
        for i in stride(from: 0, to: data.count, by: 4) where abs(Int(data[i]) - t.0) < 24 && abs(Int(data[i + 1]) - t.1) < 24 && abs(Int(data[i + 2]) - t.2) < 24 {
            n += 1
        }
        return n
    }

    /// The handles are really drawn, over the model, in their three colours; and nothing of them is drawn once taken away.
    /// MUTATION: build the handles without adding them to the scene, or let the model hide them (depth test on), and the blue
    /// count falls to zero.
    func testTheHandlesAreDrawnInTheirColoursOverTheModel() throws {
        let c = ModelViewerController()
        XCTAssertTrue(c.show(Self.block))
        let size = CGSize(width: 360, height: 300)
        let bare = try XCTUnwrap(c.snapshot(size: size))
        c.setHandles(CadPlacement(at: SIMD3(5, -3, 1), rotateZ: 0))
        let drawn = try XCTUnwrap(c.snapshot(size: size))
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? drawn.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/cad-handles-snapshot.png"))
        }
        XCTAssertGreaterThan(count(drawn, near: CadHandleNodes.slideColour), 40, "the blue disc")
        XCTAssertGreaterThan(count(drawn, near: CadHandleNodes.liftColour), 20, "the green arrow")
        XCTAssertGreaterThan(count(drawn, near: CadHandleNodes.turnColour), 20, "the orange ring")
        XCTAssertLessThan(count(bare, near: CadHandleNodes.liftColour), 5, "no green without handles")
        c.setHandles(nil)
        let gone = try XCTUnwrap(c.snapshot(size: size))
        XCTAssertLessThan(count(gone, near: CadHandleNodes.liftColour), 5, "taken away, nothing is left")
    }

    /// The edited step is drawn over the design in orange, in the design's frame; nil takes it away.
    /// MUTATION: build the highlight with its own shift (`shift: nil`) and it lands off the block, or drop `addChildNode` and no
    /// orange is drawn.
    func testTheEditedStepIsDrawnInOrangeOverTheDesign() throws {
        let c = ModelViewerController()
        XCTAssertTrue(c.show(Self.block))
        let size = CGSize(width: 360, height: 300)
        let orange = UIColor(red: 0.98, green: 0.58, blue: 0.16, alpha: 1)
        XCTAssertLessThan(count(try XCTUnwrap(c.snapshot(size: size)), near: orange), 5)
        c.setHighlight(Self.block)
        XCTAssertTrue(c.hasHighlight)
        let lit = try XCTUnwrap(c.snapshot(size: size))
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? lit.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/cad-step-highlight-snapshot.png"))
        }
        // Half see-through over blue-grey: count anything clearly orange-ish (red high, blue low).
        let cg = try XCTUnwrap(lit.cgImage)
        var data = [UInt8](repeating: 0, count: cg.width * cg.height * 4)
        let ctx = CGContext(data: &data, width: cg.width, height: cg.height, bitsPerComponent: 8, bytesPerRow: cg.width * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: cg.width, height: cg.height))
        var warm = 0
        for i in stride(from: 0, to: data.count, by: 4) where Int(data[i]) - Int(data[i + 2]) > 60 { warm += 1 }
        XCTAssertGreaterThan(warm, 2000, "the step is drawn in orange")
        let hubBox = try XCTUnwrap(c.scenePoint(hub: SIMD3(5, -3, 1)))
        XCTAssertEqual(hubBox.x, 0, accuracy: 1e-4, "the same frame as the design")
        c.setHighlight(nil)
        XCTAssertFalse(c.hasHighlight)
    }

    func testThePositionLineSaysWhereTheStepIs() {
        XCTAssertEqual(CadHandleText.position(CadPlacement(at: SIMD3(12.5, 0, 4), rotateZ: 45)), "At x 12.5, y 0, z 4 mm, turned 45°.")
        XCTAssertEqual(CadHandleText.position(CadPlacement(at: SIMD3(-1, 2, 0), rotateZ: nil)), "At x -1, y 2, z 0 mm.")
    }
}
