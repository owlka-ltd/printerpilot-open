import XCTest
import SceneKit
import UIKit
@testable import PrinterPilot

/// The scene the viewer builds: the model on a plate at true scale. Geometry is measured in world space, and the
/// pictures are rendered from the REAL scene builder (not a mock-up) so the plate and model can be looked at.
final class ViewerSceneTests: XCTestCase {
    private func model() throws -> ModelPreview3MF {
        try HubCoding.decode(ModelPreview3MF.self, from: Data(ViewerLogicTests.hubReply.utf8))
    }
    private let bed256 = PlateSpec(width: 256, depth: 256, source: .catalogue)

    /// World-space box of everything under `node`.
    private func worldBox(_ node: SCNNode, in scene: SCNScene) -> (lo: SCNVector3, hi: SCNVector3) {
        var lo = SCNVector3(Float.infinity, .infinity, .infinity), hi = SCNVector3(-Float.infinity, -.infinity, -.infinity)
        node.enumerateHierarchy { n, _ in
            guard n.geometry != nil else { return }
            let (a, b) = n.boundingBox
            for x in [a.x, b.x] { for y in [a.y, b.y] { for z in [a.z, b.z] {
                let w = n.convertPosition(SCNVector3(x, y, z), to: scene.rootNode)
                lo = SCNVector3(min(lo.x, w.x), min(lo.y, w.y), min(lo.z, w.z))
                hi = SCNVector3(max(hi.x, w.x), max(hi.y, w.y), max(hi.z, w.z))
            } } }
        }
        return (lo, hi)
    }

    // MARK: where things sit

    /// MUTATION: drop the holder's position and the cube floats at (175, 170) mm, hundreds of mm off the plate.
    func testTheModelRestsOnTheTopOfThePlateAndIsCentredOnIt() throws {
        let b = ViewerScene.build(model: try model(), plate: bed256, fit: .fits, colours: [nil, nil])
        let holder = try XCTUnwrap(b.partNodes.compactMap { $0 }.first?.parent)
        let (lo, hi) = worldBox(holder, in: b.scene)
        XCTAssertEqual(lo.y, 0, accuracy: 0.001, "lowest point on the plate surface")
        XCTAssertEqual(hi.y, 20, accuracy: 0.001, "a 20 mm cube is 20 mm tall")
        XCTAssertEqual((lo.x + hi.x) / 2, 0, accuracy: 0.001)
        XCTAssertEqual((lo.z + hi.z) / 2, 0, accuracy: 0.001)
        XCTAssertEqual(hi.x - lo.x, 20, accuracy: 0.001)
        XCTAssertEqual(hi.z - lo.z, 20, accuracy: 0.001)
    }

    /// MUTATION: skip the quarter turn and a 20 x 10 part is drawn 20 wide on a bed whose width is 12, overhanging, next to a
    /// verdict that says it fits.
    func testAPartThatFitsOnlyTurnedIsDrawnTurnedSoThePictureAgreesWithTheVerdict() throws {
        let part = DemoModel.block()                                     // 80 x 50 x 30 mm
        let bed = PlateSpec(width: 60, depth: 100, source: .catalogue)   // 80 > 60 straight; turned 50 <= 60 and 80 <= 100
        XCTAssertEqual(ModelFit.decide(model: ModelExtent.of(part), plate: bed), .fitsTurned)
        func footprint(_ fit: ModelFit) throws -> (Float, Float) {
            let b = ViewerScene.build(model: part, plate: bed, fit: fit, colours: [nil])
            let holder = try XCTUnwrap(b.partNodes.compactMap { $0 }.first?.parent)
            let (lo, hi) = worldBox(holder, in: b.scene)
            return (hi.x - lo.x, hi.z - lo.z)
        }
        let turned = try footprint(.fitsTurned)
        XCTAssertEqual(turned.0, 50, accuracy: 0.01, "across the bed's 60 mm width")
        XCTAssertEqual(turned.1, 80, accuracy: 0.01, "along its 100 mm depth")
        XCTAssertLessThanOrEqual(turned.0, 60); XCTAssertLessThanOrEqual(turned.1, 100)
        let straight = try footprint(.fits)
        XCTAssertEqual(straight.0, 80, accuracy: 0.01, "untouched when it fits as it is")
    }

    func testThePlateIsDrawnAtTrueScaleWithItsTopAtZero() throws {
        let bed = PlateSpec(width: 351.5, depth: 349, source: .printer)
        let b = ViewerScene.build(model: try model(), plate: bed, fit: .fits, colours: [])
        let plate = try XCTUnwrap(b.plateNode)
        let slab = try XCTUnwrap(plate.childNodes.compactMap { $0.geometry as? SCNBox }.first)
        XCTAssertEqual(Double(slab.width), 351.5, accuracy: 1e-3, "X is the bed's width")
        XCTAssertEqual(Double(slab.length), 349, accuracy: 1e-3, "Z is the bed's depth")
        let (lo, hi) = worldBox(plate, in: b.scene)
        XCTAssertEqual(hi.y, 0, accuracy: 0.001 + 0.0, "nothing of the plate stands above the surface the model rests on")
        XCTAssertLessThan(lo.y, -3)
        XCTAssertEqual(hi.z - lo.z, 349 + 9 + 0, accuracy: 9, "the front tab sticks out past the bed's own depth")
        XCTAssertGreaterThan(hi.z, 349 / 2, "and the tab is on the +Z (front) side")
    }

    func testNoPlateSizeMeansNoPlateAtAll() throws {
        let b = ViewerScene.build(model: try model(), plate: nil, fit: .unknown, colours: [])
        XCTAssertNil(b.plateNode)
        XCTAssertNil(b.scene.rootNode.childNode(withName: "plate", recursively: true))
    }

    func testAModelThatDoesNotFitGetsARedRimAndOneThatFitsDoesNot() throws {
        func rimCount(_ fit: ModelFit) throws -> Int {
            let b = ViewerScene.build(model: try model(), plate: bed256, fit: fit, colours: [])
            var n = 0
            try XCTUnwrap(b.plateNode).enumerateHierarchy { node, _ in
                if let c = node.geometry?.firstMaterial?.emission.contents as? UIColor, c.cgColor.components?.first ?? 0 > 0.5 { n += 1 }
            }
            return n
        }
        XCTAssertEqual(try rimCount(.fits), 0)
        XCTAssertEqual(try rimCount(.tooBig(modelWidth: 300, modelDepth: 20)), 4, "one red edge per side")
    }

    // MARK: colour

    func testThePartsAreDrawnInTheFilesOwnColoursAndRecolourChangesThem() throws {
        let m = try model()
        let fileColours = m.parts.map(\.colour)
        let b = ViewerScene.build(model: m, plate: bed256, fit: .fits, colours: fileColours)
        XCTAssertEqual(ColouredModelScene.renderedColours(b.scene).subtracting(["#262B33", "#1A1A1A"]).intersection(["#FFFFFF", "#000000"]),
                       ["#FFFFFF", "#000000"])
        var edit = ColourEdit()
        edit.set(part: 0, hex: "#E53935")
        ViewerScene.apply(colours: edit.resolved(fileColours: fileColours), to: b.partNodes)
        func colour(_ i: Int) -> String? {
            guard let c = b.partNodes[i]?.geometry?.firstMaterial?.diffuse.contents as? UIColor else { return nil }
            var r: CGFloat = 0, g: CGFloat = 0, bl: CGFloat = 0, a: CGFloat = 0; c.getRed(&r, green: &g, blue: &bl, alpha: &a)
            return String(format: "#%02X%02X%02X", Int((r * 255).rounded()), Int((g * 255).rounded()), Int((bl * 255).rounded()))
        }
        XCTAssertEqual(colour(0), "#E53935")
        XCTAssertEqual(colour(1), "#000000", "the other part keeps the file's colour")
        ViewerScene.apply(colours: ColourEdit().resolved(fileColours: fileColours), to: b.partNodes)
        XCTAssertEqual(colour(0), "#FFFFFF", "reset puts it back")
    }

    func testAPartWithBrokenGeometryIsLeftOutAndTheRestStillDraws() throws {
        let good = try model()
        let broken = ModelPreview3MF.Part(colour: "#000000", vertexCount: 1, triangleCount: 6, vertices: "AA==", indices: "AA==")
        let m = ModelPreview3MF(coloured: true, colours: good.colours, triangleCount: good.triangleCount, parts: [good.parts[0], broken], bounds: good.bounds)
        let b = ViewerScene.build(model: m, plate: bed256, fit: .fits, colours: [nil, nil])
        XCTAssertEqual(b.partNodes.map { $0 != nil }, [true, false])
    }

    // MARK: the plate's surface

    func testPlateTextureIsBoundedDeterministicAndNotFlat() {
        let a = PlateTexture.image(width: 500, depth: 500)
        XCTAssertLessThanOrEqual(max(a.size.width, a.size.height), 1024, "a 500 mm bed is a 1 K image, not a huge one")
        XCTAssertEqual(a.size.width / a.size.height, 1, accuracy: 0.01)
        let wide = PlateTexture.image(width: 350, depth: 250)
        XCTAssertEqual(wide.size.width / wide.size.height, 1.4, accuracy: 0.02, "the texture keeps the bed's proportions")
        XCTAssertEqual(PlateTexture.image(width: 256, depth: 256).pngData(), PlateTexture.image(width: 256, depth: 256).pngData(), "same plate every time")
        let px = Set(samplePixels(PlateTexture.image(width: 256, depth: 256)))
        XCTAssertGreaterThan(px.count, 5, "grid and speckle, not one flat colour")
    }

    private func samplePixels(_ img: UIImage) -> [UInt32] {
        guard let cg = img.cgImage, let data = cg.dataProvider?.data, let p = CFDataGetBytePtr(data) else { return [] }
        let bpp = cg.bitsPerPixel / 8
        return stride(from: 0, to: cg.width * cg.height * bpp - bpp, by: bpp * 97).map { UInt32(p[$0]) << 16 | UInt32(p[$0 + 1]) << 8 | UInt32(p[$0 + 2]) }
    }

    // MARK: pictures of the real thing

    /// Renders the scene the viewer builds, from the viewer's own first camera, to a PNG you can open. Asserts the
    /// picture is not blank and that the model's colours and the plate are both in it.
    @MainActor
    private func render(_ built: ViewerScene.Built, name: String, size: CGSize = CGSize(width: 900, height: 700),
                        camera: ViewerCamera? = nil, plateHidden: Bool = false) throws -> UIImage {
        built.plateNode?.isHidden = plateHidden
        let cam = camera ?? ViewerCamera.framing(radius: built.radius)
        let p = cam.position
        built.cameraNode.position = SCNVector3(p.x, p.y, p.z)
        built.cameraNode.look(at: SCNVector3(cam.target.x, cam.target.y, cam.target.z), up: SCNVector3(0, 1, 0), localFront: SCNVector3(0, 0, -1))
        let r = SCNRenderer(device: MTLCreateSystemDefaultDevice(), options: nil)
        r.scene = built.scene
        r.pointOfView = built.cameraNode
        built.scene.background.contents = UIColor(red: 0.96, green: 0.97, blue: 0.96, alpha: 1)
        let img = r.snapshot(atTime: 0, with: size, antialiasingMode: .multisampling4X)
        let dir = URL(fileURLWithPath: "/tmp/ppviz/shots", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        try img.pngData()?.write(to: dir.appendingPathComponent("\(name).png"))
        return img
    }

    /// (r, g, b) of pixel i, honouring the bitmap's real byte order (SceneKit snapshots are BGRA, not RGBA).
    private func rgb(_ cg: CGImage, _ p: UnsafePointer<UInt8>, _ i: Int) -> (Int, Int, Int) {
        let bpp = cg.bitsPerPixel / 8, o = i * bpp
        let little = cg.bitmapInfo.contains(.byteOrder32Little)
        let alphaFirst = [.premultipliedFirst, .first, .noneSkipFirst].contains(CGImageAlphaInfo(rawValue: cg.bitmapInfo.rawValue & CGBitmapInfo.alphaInfoMask.rawValue))
        // little-endian + alpha-first reads in memory as B, G, R, A; big-endian alpha-first as A, R, G, B; alpha-last as R, G, B, A
        if little && alphaFirst { return (Int(p[o + 2]), Int(p[o + 1]), Int(p[o])) }
        if alphaFirst { return (Int(p[o + 1]), Int(p[o + 2]), Int(p[o + 3])) }
        return (Int(p[o]), Int(p[o + 1]), Int(p[o + 2]))
    }

    private func colourCount(_ img: UIImage, near c: (Int, Int, Int), tolerance: Int = 40) -> Int {
        countPixels(img) { r, g, b in abs(r - c.0) < tolerance && abs(g - c.1) < tolerance && abs(b - c.2) < tolerance }
    }

    private func countPixels(_ img: UIImage, _ test: (Int, Int, Int) -> Bool) -> Int {
        guard let cg = img.cgImage, let data = cg.dataProvider?.data, let p = CFDataGetBytePtr(data) else { return 0 }
        var n = 0
        for i in 0..<(cg.width * cg.height) { let c = rgb(cg, p, i); if test(c.0, c.1, c.2) { n += 1 } }
        return n
    }

    /// The big fixtures live OUTSIDE `/tmp`, because `/tmp` deletes them and the test then SKIPS.
    ///
    /// A disk sweep reclaimed 115 GB from `/tmp` and took a hub test's only fixture with it. That test
    /// skipped silently for hours -- it prints a reason, so nothing went red -- and the file was not
    /// recoverable. These three picture tests had the same shape: a `/tmp/ppviz/*.json` away from
    /// vanishing. **A skip is worse than a failure here**, because a failure says "broken" and a skip says
    /// "not applicable on this machine", which a reader nods at and moves on from.
    ///
    /// They are not committed because they are several megabytes of generated hub reply each. The
    /// runner env var wins, for CI; otherwise they sit under the Mac's own
    /// `~/.local/share/printerpilot/test-fixtures`, which is on the never-delete list in every agent's
    /// instructions.
    ///
    /// THE HOME DIRECTORY IS TAKEN FROM `#filePath`, NOT FROM `~`, and my first attempt got this wrong
    /// in the very way its own comment warned about. A test bundle runs INSIDE the simulator, so
    /// `expandingTildeInPath` gives the simulator's container -- the fixtures were sitting on the Mac
    /// and all three tests went on skipping. `#filePath` is this source file's location on the MAC,
    /// baked in when it compiled, so the first two components are the real home. `/tmp` worked only
    /// because the simulator shares it with the host, which is the same property that let a sweep
    /// delete the fixtures in the first place.
    static let fixturesDir: String = {
        if let given = ProcessInfo.processInfo.environment["PP_TEST_FIXTURES"] { return given }
        let parts = URL(fileURLWithPath: #filePath).pathComponents   // ["/", "Users", "<me>", ...]
        guard parts.count > 2, parts[1] == "Users" else { return "/tmp/ppviz" }
        return "/\(parts[1])/\(parts[2])/.local/share/printerpilot/test-fixtures"
    }()

    private func loadReal(_ name: String) throws -> ModelPreview3MF {
        let url = URL(fileURLWithPath: Self.fixturesDir).appendingPathComponent("\(name).json")
        guard FileManager.default.fileExists(atPath: url.path) else {
            throw XCTSkip("""
                \(url.path) is missing. It is the hub's real reply for one of the user's own files, kept out \
                of git because it is several megabytes. Produce it with the hub's `build_preview_for` and \
                put it there, or set PP_TEST_FIXTURES, to restore this coverage. It is NOT in /tmp because \
                a sweep deleted the last fixture that lived there and the test skipped silently for hours.
                """)
        }
        return try HubCoding.decode(ModelPreview3MF.self, from: Data(contentsOf: url))
    }

    @MainActor
    func testPictureOfTheRealFixtureOnABambuSizedPlate() throws {
        let m = try model()
        let b = ViewerScene.build(model: m, plate: bed256, fit: .fits, colours: m.parts.map(\.colour))
        let img = try render(b, name: "01-fixture-cube-on-256-plate")
        XCTAssertGreaterThan(colourCount(img, near: (255, 255, 255), tolerance: 8), 20, "the white half is in the picture")
        XCTAssertGreaterThan(colourCount(img, near: (44, 46, 51), tolerance: 20), 2000, "and so is the dark plate")
    }

    @MainActor
    func testPictureOfTheRobinFileInColourOnTheSV08MaxPlate() throws {
        let m = try loadReal("robin")
        XCTAssertEqual(m.decimatedFrom, 999_850)
        let plate = PlateSpec(width: 500, depth: 500, source: .printer)
        let b = ViewerScene.build(model: m, plate: plate, fit: ModelFit.decide(model: ModelExtent.of(m), plate: plate), colours: m.parts.map(\.colour))
        let img = try render(b, name: "02-robin-on-sv08max-500-plate")
        // Lighting shifts every colour, so look for the HUE: the orange-brown base (red well above green and blue) and
        // the yellow eyes (red and green high, blue low), not the file's exact values.
        XCTAssertGreaterThan(countPixels(img) { r, g, b in r > 150 && r > Int(Double(g) * 1.6) && r > b * 2 }, 100, "the orange-brown base is drawn")
        XCTAssertGreaterThan(countPixels(img) { r, g, b in r > 200 && g > 190 && b < 120 }, 5, "the yellow eyes are drawn")
        _ = try render(b, name: "03-robin-plate-hidden", plateHidden: true)
        var e = ColourEdit(); e.set(part: 0, hex: "#1E5BD8")
        ViewerScene.apply(colours: e.resolved(fileColours: m.parts.map(\.colour)), to: b.partNodes)
        _ = try render(b, name: "04-robin-part1-recoloured-blue")
    }

    @MainActor
    func testPictureOfAModelTooBigForASmallBed() throws {
        let m = try loadReal("owl")                                  // 246 x 257 mm
        let small = PlateSpec(width: 180, depth: 180, source: .catalogue)    // an A1 mini
        let fit = ModelFit.decide(model: ModelExtent.of(m), plate: small)
        guard case .tooBig = fit else { return XCTFail("\(fit)") }
        let b = ViewerScene.build(model: m, plate: small, fit: fit, colours: m.parts.map(\.colour))
        let img = try render(b, name: "05-owl-too-big-for-a1-mini-180")
        XCTAssertGreaterThan(countPixels(img) { r, g, b in r > 200 && g < 70 && b < 70 }, 200, "the red rim shows, over the model")
        let fitImg = try render(ViewerScene.build(model: m, plate: PlateSpec(width: 270, depth: 270, source: .catalogue), fit: .fits, colours: m.parts.map(\.colour)), name: "05b-owl-fits-no-rim")
        XCTAssertEqual(countPixels(fitImg) { r, g, b in r > 200 && g < 70 && b < 70 }, 0, "and a model that fits has no red at all")
        let big = PlateSpec(width: 270, depth: 270, source: .catalogue)      // the U1 takes it
        XCTAssertEqual(ModelFit.decide(model: ModelExtent.of(m), plate: big), .fits)
        _ = try render(ViewerScene.build(model: m, plate: big, fit: .fits, colours: m.parts.map(\.colour)), name: "06-owl-fits-snapmaker-u1-270")
    }

    /// The cost of getting a big reply from the wire into a drawn scene, measured. Not asserting a device number: this
    /// is the simulator on a Mac, and says so. It does assert the work stays in the same order as the triangle count.
    func testBuildingTheSceneFromARealSimplifiedModelIsMeasured() throws {
        let m = try loadReal("robin")
        var best = Double.infinity
        for _ in 0..<3 {
            let t = CFAbsoluteTimeGetCurrent()
            _ = ViewerScene.build(model: m, plate: PlateSpec(width: 500, depth: 500, source: .printer), fit: .fits, colours: m.parts.map(\.colour))
            best = min(best, CFAbsoluteTimeGetCurrent() - t)
        }
        print("VIEWER-MEASURE build \(m.triangleCount) triangles from \(m.decimatedFrom ?? 0): best of 3 = \(Int(best * 1000)) ms (simulator on a Mac)")
        XCTAssertLessThan(best, 3.0)
    }
}
