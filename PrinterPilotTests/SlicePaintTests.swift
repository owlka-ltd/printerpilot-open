import SceneKit
import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// C3 on the phone: painting supports and seam on the model, sent the way `POST /v1/slicer/slice` takes it (`paint`, plate
/// millimetres; hub/printerpilot_hub/slicer/paint.py). Each test names the change that makes it fail (REVERT).
@MainActor
final class SlicePaintTests: XCTestCase {
    private func make(path: String = "/Users/alex/Desktop/two-cubes.3mf") async throws -> (SliceFlowModel, MockHub) {
        let hub = MockHub(ticking: false)
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: path, name: (path as NSString).lastPathComponent, hubProvider: { hub },
                               printersProvider: { printers }, preferredPrinter: "u1", pollInterval: 0, maxMisses: 3, pause: { _ in })
        await m.start()
        await m.loadObjects()
        return (m, hub)
    }

    private func hit(_ x: Double, _ y: Double, _ z: Double) -> ModelPick.Hit { .init(point: SIMD3(x, y, z), normal: SIMD3(0, 0, 1)) }

    /// The top face of the demo block (80 x 50 x 30 mm) is two big triangles: painting part of it must cut them.
    private func blockCanvas() -> PaintCanvas { PaintCanvas(preview: DemoModel.block()) }

    // MARK: the wire

    /// REVERT: drop `if !paint.isEmpty { o["paint"] = ... }` from `SliceRequest.body()` and the hub never hears of it.
    func testStrokesAreSentInTheHubsShapeAndNoPaintSendsNoKey() throws {
        var req = SliceRequest(modelPath: "/m.stl", printerId: "u1", vendor: nil, machine: "M", process: "P", filament: "F", overrides: [:])
        var body = try XCTUnwrap(JSONSerialization.jsonObject(with: req.body()) as? [String: Any])
        XCTAssertNil(body["paint"], "nothing painted: the request is exactly as before")
        req.paint = [PaintStroke(kind: .supports, mode: .block, radiusMm: 2.5, points: [SIMD3(1.23456, 2, 3), SIMD3(4, 5, 6)]),
                     PaintStroke(kind: .seam, mode: .enforce, radiusMm: 1, points: [SIMD3(0, 10, 5)])]
        body = try XCTUnwrap(JSONSerialization.jsonObject(with: req.body()) as? [String: Any])
        let paint = try XCTUnwrap(body["paint"] as? [[String: Any]])
        XCTAssertEqual(paint.map { $0["kind"] as? String }, ["supports", "seam"])
        XCTAssertEqual(paint.map { $0["mode"] as? String }, ["block", "enforce"])
        XCTAssertEqual(paint[0]["radius_mm"] as? Double, 2.5)
        XCTAssertEqual(paint[0]["points"] as? [[Double]], [[1.235, 2, 3], [4, 5, 6]])
    }

    /// The hub's own reply (server.py `slicer_objects`). REVERT: drop `paint:` from `sliceObjects(from:)` and no painting
    /// is offered by a hub that can paint.
    func testTheHubSaysWhatItCanPaintAndAnOlderHubOffersNothing() throws {
        let json: [String: Any] = ["model": "m.stl", "kind": "stl", "project": false, "objects": [],
                                   "paint": ["kinds": ["supports", "seam"], "modes": ["enforce", "block", "erase"],
                                             "radius_mm": [0.2, 100], "max_points": 20000, "frame": "plate_mm"]]
        let got = try SlicerWire.sliceObjects(from: JSONSerialization.data(withJSONObject: json))
        XCTAssertEqual(got.paint?.kinds, [.supports, .seam])
        XCTAssertEqual(got.paint?.radiusMm, 0.2...100)
        var old = json; old["paint"] = nil
        XCTAssertNil(try SlicerWire.sliceObjects(from: JSONSerialization.data(withJSONObject: old)).paint)
        old["paint"] = ["kinds": ["supports"], "modes": ["enforce"], "radius_mm": [0.2, 100], "frame": "object_local"]
        XCTAssertNil(try SlicerWire.sliceObjects(from: JSONSerialization.data(withJSONObject: old)).paint,
                     "a different frame would put the paint in the wrong place: not offered")
    }

    func testTheButtonsAndLegendSayWhatEachColourMeansInWords() {
        XCTAssertEqual(PaintMode.enforce.title(.supports), "Support here")
        XCTAssertEqual(PaintMode.block.title(.supports), "No support")
        XCTAssertEqual(PaintMode.enforce.title(.seam), "Seam here")
        XCTAssertEqual(PaintColours.legend(.supports).map(\.words), ["Green: support here", "Red: never support here"])
        XCTAssertEqual(PaintColours.legend(.seam).map(\.words), ["Blue: put the seam here", "Orange: never put the seam here"])
        // The hub switches support on for painted green only when it is off (paint.py support_plan); the screen says so.
        XCTAssertTrue(PaintWords.support.contains("places you painted only"))
        XCTAssertEqual(PaintWords.strokes(1, .supports), "1 support stroke")
        XCTAssertEqual(PaintWords.strokes(3, .seam), "3 seam strokes")
    }

    // MARK: the brush

    /// REVERT: return `[b]` from `dabPoints` and a quick drag paints dots with gaps between them.
    func testADragLaysDabsNoMoreThanHalfABrushApart() {
        let pts = PaintCanvas.dabPoints(from: SIMD3(0, 0, 0), to: SIMD3(10, 0, 0), radius: 2)
        XCTAssertEqual(pts.last, SIMD3(10, 0, 0))
        var prev = SIMD3<Double>(0, 0, 0)
        for p in pts { XCTAssertLessThanOrEqual(simd_length(p - prev), 1.0 + 1e-9); prev = p }
        XCTAssertFalse(PaintCanvas.joins(SIMD3(0, 0, 0), SIMD3(30, 0, 0), radius: 2), "a jump across a gap is not joined")
    }

    /// REVERT: paint whole triangles only (skip the four-way cut) and a 10 mm brush on the block's top face colours half of
    /// it (1,000 mm2), not a disc.
    func testPartOfABigTriangleIsPaintedAsADiscNotTheWholeTriangle() {
        var c = blockCanvas()
        c.begin(kind: .supports, mode: .enforce, radius: 10, at: SIMD3(40, 25, 30))
        let area = c.area(.supports, state: 1)
        XCTAssertEqual(area, Double.pi * 100, accuracy: 60, "a 10 mm brush on a flat face paints about a disc: \(area)")
        XCTAssertEqual(c.area(.seam, state: 1), 0, "each kind is its own layer")
    }

    /// Later strokes win, Erase takes paint off, and undo takes back exactly the last stroke.
    func testLaterStrokesWinEraseRemovesAndUndoTakesBackTheLastStroke() {
        var c = blockCanvas()
        c.begin(kind: .supports, mode: .enforce, radius: 10, at: SIMD3(40, 25, 30))
        let green = c.area(.supports, state: 1)
        c.begin(kind: .supports, mode: .block, radius: 5, at: SIMD3(40, 25, 30))
        XCTAssertEqual(c.area(.supports, state: 2), Double.pi * 25, accuracy: 25)
        XCTAssertLessThan(c.area(.supports, state: 1), green - 50, "the red disc painted over the green")
        c.begin(kind: .supports, mode: .erase, radius: 20, at: SIMD3(40, 25, 30))
        XCTAssertEqual(c.area(.supports, state: 1) + c.area(.supports, state: 2), 0, accuracy: 1)
        XCTAssertTrue(c.undo())
        XCTAssertEqual(c.area(.supports, state: 2), Double.pi * 25, accuracy: 25, "undo brings back what the eraser took")
        XCTAssertEqual(c.strokes.count, 2)
        c.clear(.supports)
        XCTAssertTrue(c.strokes.isEmpty)
        XCTAssertFalse(c.undo())
    }

    /// A drag that starts off the model begins where it first touches it, and the stroke is handed to the slice on lift-off.
    /// REVERT: drop `flow?.setPaint(...)` from `.ended` and nothing painted ever reaches the slice.
    func testADragOnTheModelBecomesAStrokeOnTheSlice() async throws {
        let (m, _) = try await make()
        let s = PaintSession()
        s.flow = m
        s.start(canvas: blockCanvas())
        s.kind = .seam; s.mode = .enforce; s.radiusMm = 2
        s.touch(.moved(hit(10, 0, 5)))                      // the finger came onto the front face mid-drag
        s.touch(.moved(hit(15, 0, 5)))                      // finger moves arrive a few mm apart
        s.touch(.moved(hit(20, 0, 5)))
        s.touch(.ended)
        XCTAssertEqual(m.paintStrokes.count, 1)
        let st = try XCTUnwrap(m.paintStrokes.first)
        XCTAssertEqual(st.kind, .seam); XCTAssertEqual(st.mode, .enforce)
        XCTAssertEqual(st.points.first, SIMD3(10, 0, 5)); XCTAssertEqual(st.points.last, SIMD3(20, 0, 5))
        XCTAssertGreaterThanOrEqual(st.points.count, 10, "filled in at most a radius apart")
        s.dab(hit(40, 25, 30))
        XCTAssertEqual(m.paintStrokes.count, 2, "a tap is one dab")
        s.undo()
        XCTAssertEqual(m.paintStrokes.count, 1)
        XCTAssertEqual(m.paintSummary, "Painted: 1 seam stroke")
    }

    // MARK: the journey

    /// REVERT: drop `request.paint = paintStrokes` from `slice()` and the hub slices without the painting.
    func testThePaintingGoesWithTheSliceAndNothingIsSlicedWhilePainting() async throws {
        let (m, hub) = try await make()
        XCTAssertNotNil(m.paintCapabilities, "the demo hub, like the real one, says it can paint")
        m.setPaint([PaintStroke(kind: .supports, mode: .enforce, radiusMm: 3, points: [SIMD3(40, 25, 30)])])
        let before = await hub.sliceCalls.count
        XCTAssertEqual(before, 0, "painting slices nothing")
        await m.slice()
        let calls = await hub.sliceCalls
        let sent = try XCTUnwrap(calls.last)
        XCTAssertEqual(sent.paint.map(\.kind), [.supports])
        XCTAssertEqual(sent.paint.first?.points, [SIMD3(40, 25, 30)])
    }

    /// Painting belongs to ONE file's frame. REVERT: drop `paintStrokes = []` from `objectsContextChanged` and a new model
    /// is sliced with paint meant for the old one, in the wrong place.
    func testChangingThePlateOrModelDropsThePainting() async throws {
        let (m, _) = try await make()
        m.setPaint([PaintStroke(kind: .seam, mode: .block, radiusMm: 3, points: [SIMD3(1, 2, 3)])])
        m.plateOptions.plate = 2
        XCTAssertTrue(m.paintStrokes.isEmpty)
        XCTAssertNil(m.paintSummary)
    }

    // MARK: drawn

    private func count(_ image: UIImage, _ match: (Int, Int, Int) -> Bool) -> Int {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        var n = 0
        for i in stride(from: 0, to: data.count, by: 4) where match(Int(data[i]), Int(data[i + 1]), Int(data[i + 2])) { n += 1 }
        return n
    }

    private static func green(_ r: Int, _ g: Int, _ b: Int) -> Bool { g > 110 && g > r + 50 && g > b + 50 }
    private static func red(_ r: Int, _ g: Int, _ b: Int) -> Bool { r > 130 && r > g + 70 && r > b + 70 }

    /// THE PAINT SCREEN'S MODEL, AS DRAWN. Hosts the real `PaintCanvasCard` (the shared viewer with painting on) in a real
    /// window, paints the demo block's top face, and reads the SceneKit view's pixels: painted green shows green, painted
    /// red shows red, and an unpainted model shows neither (it is grey).
    /// REVERT: drop `PaintColours.apply` from the card's `update`, or draw every piece in one colour.
    func testPaintedAreasAreDrawnOnTheModelInTheirColours() async throws {
        let s = PaintSession()
        s.start(canvas: blockCanvas())
        let preview = DemoModel.block()
        let size = CGSize(width: 390, height: 420)
        let host = UIHostingController(rootView: PaintCanvasCard(session: s, preview: preview, problem: nil, height: 400)
            .padding(8).background(Color.white))
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        func shot(_ name: String) async throws -> UIImage {
            host.view.setNeedsLayout(); host.view.layoutIfNeeded()
            func find(_ v: UIView) -> SCNView? { (v as? SCNView) ?? v.subviews.lazy.compactMap(find).first }
            // The card builds its scene OFF the main thread (responsiveness audit) and hands it back with a main-queue
            // block. This test is itself running in a main-queue block, so spinning the run loop here would never run it: it
            // has to SUSPEND (Task.sleep) for the scene to arrive.
            let deadline = Date().addingTimeInterval(15)
            while find(host.view)?.scene == nil && Date() < deadline { try await Task.sleep(nanoseconds: 100_000_000) }
            try await Task.sleep(nanoseconds: 600_000_000)
            let image = try XCTUnwrap(find(host.view), "the card hosts a SceneKit view").snapshot()
            if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
                try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
                try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
            }
            return image
        }
        let plain = try await shot("paint-none")
        XCTAssertLessThan(count(plain, Self.green), 30)
        XCTAssertLessThan(count(plain, Self.red), 30)
        s.radiusMm = 15
        s.dab(hit(40, 25, 30))
        let painted = try await shot("paint-support-here")
        let g = count(painted, Self.green)
        XCTAssertGreaterThan(g, 1500, "the green disc on the top face is drawn: \(g) green pixels")
        s.mode = .block; s.radiusMm = 8
        s.dab(hit(40, 25, 30))
        let blocked = try await shot("paint-no-support")
        XCTAssertGreaterThan(count(blocked, Self.red), 500, "the red disc painted over it is drawn")
        XCTAssertLessThan(count(blocked, Self.green), g, "and covers part of the green")
    }

    /// The controls under the model: Supports/Seam, the brush's three modes in words, its size, and the legend's colour dots.
    /// REVERT: drop the legend from `PaintControls` and no green or red is left on the controls at all.
    func testTheControlsShowTheLegendInColourAndWords() throws {
        let s = PaintSession()
        s.start(canvas: blockCanvas())
        s.dab(hit(40, 25, 30))
        let size = CGSize(width: 390, height: 300)
        let host = UIHostingController(rootView: PaintControls(session: s).padding(16).background(Color.white))
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.4))
        let image = UIGraphicsImageRenderer(size: size).image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/paint-controls.png"))
        }
        XCTAssertGreaterThan(count(image, Self.green), 40, "the green dot of the legend")
        XCTAssertGreaterThan(count(image, Self.red), 40, "the red dot of the legend (and the destructive Clear)")
    }

    // MARK: colour and fuzzy skin (C3b)

    private static let twoFilaments = [PaintFilament(number: 1, colourHex: "#FFFFFF", name: "white", preset: "PLA"),
                                       PaintFilament(number: 2, colourHex: "#D62828", name: "red", preset: "PLA")]

    /// REVERT: drop `o["filament"]` from `PaintStroke.wire` and the hub refuses every colour stroke ("which filament").
    func testColourAndFuzzyStrokesAreSentInTheHubsShape() throws {
        var req = SliceRequest(modelPath: "/m.stl", printerId: "u1", vendor: nil, machine: "M", process: "P", filament: "F", overrides: [:])
        req.paint = [PaintStroke(kind: .colour, mode: .enforce, radiusMm: 2, points: [SIMD3(1, 2, 3)], filament: 2),
                     PaintStroke(kind: .colour, mode: .erase, radiusMm: 2, points: [SIMD3(1, 2, 3)], filament: 2),
                     PaintStroke(kind: .fuzzySkin, mode: .enforce, radiusMm: 4, points: [SIMD3(0, 10, 5)])]
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: req.body()) as? [String: Any])
        let paint = try XCTUnwrap(body["paint"] as? [[String: Any]])
        XCTAssertEqual(paint.map { $0["kind"] as? String }, ["colour", "colour", "fuzzy_skin"])
        XCTAssertEqual(paint[0]["filament"] as? Int, 2)
        XCTAssertNil(paint[1]["filament"], "erase puts the model's own filament back: no filament is named")
        XCTAssertNil(paint[2]["filament"])
        XCTAssertEqual(req.paint.map(\.state), [2, 0, 1], "a colour stroke's state is its filament, as Orca writes it")
    }

    /// The hub's colour picker (server.py `slicer_objects` with the slice's presets). REVERT: drop `paintFilaments:` from
    /// `sliceObjects(from:)` and the brush has no filament to paint with, so Colour is never offered.
    func testTheHubsFilamentsAreReadWithTheirColoursInWords() throws {
        var json: [String: Any] = ["model": "m.stl", "kind": "stl", "project": false, "objects": [],
                                   "paint": ["kinds": ["supports", "seam", "colour", "fuzzy_skin"], "modes": ["enforce", "block", "erase"],
                                             "radius_mm": [0.2, 100], "max_points": 20000, "frame": "plate_mm", "filament_limit": 4,
                                             "filaments": [["number": 1, "colour": "#000000", "name": "black", "preset": "PLA"],
                                                           ["number": 2, "colour": "#FFFFFF", "name": "white", "preset": "PLA"]]]]
        let got = try SlicerWire.sliceObjects(from: JSONSerialization.data(withJSONObject: json))
        XCTAssertEqual(got.paint?.kinds, [.supports, .seam, .colour, .fuzzySkin])
        XCTAssertEqual(got.paintFilaments?.limit, 4)
        XCTAssertEqual(got.paintFilaments?.filaments.map(\.words), ["Filament 1: black", "Filament 2: white"])
        XCTAssertEqual(got.paintFilaments?.canPaintColour, true)
        json["paint"] = ["kinds": ["supports", "seam"], "modes": ["enforce", "block", "erase"], "radius_mm": [0.2, 100], "frame": "plate_mm"]
        let old = try SlicerWire.sliceObjects(from: JSONSerialization.data(withJSONObject: json))
        XCTAssertEqual(old.paint?.kinds, [.supports, .seam], "an older hub offers what it can")
        XCTAssertNil(old.paintFilaments)
    }

    /// Colour needs two filaments to choose between; colour and fuzzy skin have no "never here" (the hub refuses one).
    /// REVERT: offer `PaintKind.allCases` and a one-filament slice shows a Colour brush that can only paint filament 1.
    func testColourIsOfferedOnlyWithTwoFilamentsAndEachKindHasTheHubsModes() {
        let s = PaintSession()
        s.hubKinds = [.supports, .seam, .colour, .fuzzySkin]
        s.filaments = [Self.twoFilaments[0]]
        XCTAssertEqual(s.kinds, [.supports, .seam, .fuzzySkin])
        s.filaments = Self.twoFilaments
        XCTAssertEqual(s.kinds, [.supports, .seam, .colour, .fuzzySkin])
        XCTAssertEqual(PaintKind.colour.modes, [.enforce, .erase])
        XCTAssertEqual(PaintKind.fuzzySkin.modes, [.enforce, .erase])
        s.mode = .block
        s.kind = .fuzzySkin
        XCTAssertEqual(s.mode, .enforce, "a kind without \"never here\" never keeps it")
        XCTAssertEqual(PaintMode.enforce.title(.colour), "Paint")
        XCTAssertEqual(PaintMode.enforce.title(.fuzzySkin), "Fuzzy here")
        XCTAssertEqual(PaintColours.legend(.colour, filaments: Self.twoFilaments).map(\.words), ["Filament 1: white", "Filament 2: red"])
        XCTAssertEqual(PaintColours.legend(.fuzzySkin).map(\.words), ["Purple: fuzzy skin here"])
        XCTAssertTrue(PaintWords.note(.fuzzySkin).contains("painted places only"))
        XCTAssertEqual(PaintWords.strokes(2, .colour), "2 colour strokes")
        XCTAssertEqual(PaintWords.strokes(1, .fuzzySkin), "1 fuzzy skin stroke")
    }

    /// REVERT: begin a colour stroke with `mode.state` and every filament paints as filament 1.
    func testTheColourBrushPaintsWithTheChosenFilamentAndLaterFilamentsWin() {
        var c = blockCanvas()
        c.begin(kind: .colour, mode: .enforce, radius: 10, at: SIMD3(40, 25, 30), filament: 3)
        XCTAssertEqual(c.area(.colour, state: 3), Double.pi * 100, accuracy: 60)
        XCTAssertEqual(c.area(.colour, state: 1), 0)
        c.begin(kind: .colour, mode: .enforce, radius: 5, at: SIMD3(40, 25, 30), filament: 2)
        XCTAssertEqual(c.area(.colour, state: 2), Double.pi * 25, accuracy: 25)
        XCTAssertLessThan(c.area(.colour, state: 3), Double.pi * 100 - 50)
        c.begin(kind: .fuzzySkin, mode: .enforce, radius: 10, at: SIMD3(40, 25, 30))
        XCTAssertEqual(c.area(.fuzzySkin, state: 1), Double.pi * 100, accuracy: 60, "fuzzy skin is its own layer")
        XCTAssertEqual(c.area(.colour, state: 2), Double.pi * 25, accuracy: 25)
        // Undo replays the strokes: each keeps its own filament.
        XCTAssertTrue(c.undo())
        XCTAssertEqual(c.area(.colour, state: 2), Double.pi * 25, accuracy: 25)
        XCTAssertEqual(c.strokes.map(\.filament), [3, 2])
    }

    /// The paint screen asks the hub which filaments THIS slice has, and a colour stroke goes with the slice naming its
    /// filament. REVERT: drop `presets:` from `loadPaintFilaments` (the hub then lists none) or `request.paint`.
    func testTheSlicesFilamentsAreAskedForAndAColourStrokeGoesWithTheSlice() async throws {
        let (m, hub) = try await make()
        XCTAssertNil(m.paintFilaments)
        await m.loadPaintFilaments()
        let fs = try XCTUnwrap(m.paintFilaments)
        XCTAssertEqual(fs.filaments.map(\.words), ["Filament 1: black", "Filament 2: white", "Filament 3: coral", "Filament 4: coral"])
        m.setPaint([PaintStroke(kind: .colour, mode: .enforce, radiusMm: 3, points: [SIMD3(40, 25, 30)], filament: 2),
                    PaintStroke(kind: .fuzzySkin, mode: .enforce, radiusMm: 3, points: [SIMD3(40, 0, 10)])])
        XCTAssertEqual(m.paintSummary, "Painted: 1 colour stroke, 1 fuzzy skin stroke")
        await m.slice()
        let calls = await hub.sliceCalls
        let sent = try XCTUnwrap(calls.last)
        XCTAssertEqual(sent.paint.map(\.kind), [.colour, .fuzzySkin])
        XCTAssertEqual(sent.paint.first?.filament, 2)
    }

    private static func paintedRed(_ r: Int, _ g: Int, _ b: Int) -> Bool { r > 130 && r > g + 70 && r > b + 70 }
    private static func purple(_ r: Int, _ g: Int, _ b: Int) -> Bool { b > 120 && r > 80 && b > g + 60 && r > g + 30 }

    /// THE COLOUR AND FUZZY PAINT, AS DRAWN: the real card in a real window. A dab with filament 2 (red here) shows red on the
    /// grey model, and a fuzzy-skin dab shows purple. REVERT: draw colour paint from the fixed meaning colours (or without
    /// the session's palette) and no red appears.
    func testColourPaintIsDrawnInTheFilamentsOwnColourAndFuzzySkinInPurple() async throws {
        let s = PaintSession()
        s.hubKinds = [.supports, .seam, .colour, .fuzzySkin]
        s.filaments = Self.twoFilaments
        s.start(canvas: blockCanvas())
        let size = CGSize(width: 390, height: 420)
        let host = UIHostingController(rootView: PaintCanvasCard(session: s, preview: DemoModel.block(), problem: nil, height: 400)
            .padding(8).background(Color.white))
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        func shot(_ name: String) async throws -> UIImage {
            host.view.setNeedsLayout(); host.view.layoutIfNeeded()
            func find(_ v: UIView) -> SCNView? { (v as? SCNView) ?? v.subviews.lazy.compactMap(find).first }
            // The card builds its scene OFF the main thread (responsiveness audit) and hands it back with a main-queue
            // block. This test is itself running in a main-queue block, so spinning the run loop here would never run it: it
            // has to SUSPEND (Task.sleep) for the scene to arrive.
            let deadline = Date().addingTimeInterval(15)
            while find(host.view)?.scene == nil && Date() < deadline { try await Task.sleep(nanoseconds: 100_000_000) }
            try await Task.sleep(nanoseconds: 600_000_000)
            let image = try XCTUnwrap(find(host.view), "the card hosts a SceneKit view").snapshot()
            if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
                try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
                try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
            }
            return image
        }
        let none = count(try await shot("paint-colour-none"), Self.paintedRed)
        XCTAssertLessThan(none, 30)
        s.kind = .colour; s.filament = 2; s.radiusMm = 15
        s.dab(hit(40, 25, 30))
        let red = count(try await shot("paint-colour-filament-2"), Self.paintedRed)
        XCTAssertGreaterThan(red, 1500, "the disc painted with filament 2 is drawn in its red: \(red) pixels")
        s.kind = .fuzzySkin; s.radiusMm = 15
        s.dab(hit(40, 25, 30))
        let purple = count(try await shot("paint-fuzzy-skin"), Self.purple)
        XCTAssertGreaterThan(purple, 1500, "the fuzzy-skin disc is drawn purple: \(purple) pixels")
    }

    /// The colour brush's controls: the filament picker's dots in each filament's own colour, the legend in words.
    /// REVERT: drop `PaintFilamentPicker` from `PaintControls` (or the colour legend) and no red is left on the controls.
    func testTheColourControlsShowEachFilamentsColourAndName() throws {
        let s = PaintSession()
        s.hubKinds = [.supports, .seam, .colour, .fuzzySkin]
        s.filaments = Self.twoFilaments
        s.kind = .colour; s.filament = 1
        s.start(canvas: blockCanvas())
        let size = CGSize(width: 390, height: 360)
        let host = UIHostingController(rootView: PaintControls(session: s).padding(16).background(Color.white))
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.4))
        let image = UIGraphicsImageRenderer(size: size).image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/paint-colour-controls.png"))
        }
        // two red dots (the picker's filament 2 and the legend's), each about 12-18 pt across at 3x
        XCTAssertGreaterThan(count(image, Self.paintedRed), 600, "filament 2's red dots on the picker and the legend")
        s.kind = .supports
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.4))
        let supports = UIGraphicsImageRenderer(size: size).image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
        XCTAssertLessThan(count(supports, Self.paintedRed), count(image, Self.paintedRed),
                          "the picker is shown for the colour brush only")
    }
}
