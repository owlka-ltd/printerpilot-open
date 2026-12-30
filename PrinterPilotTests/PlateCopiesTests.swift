import SceneKit
import XCTest
@testable import PrinterPilot

/// EVERY COPY ON THE PLATE, AND EVERY RENDER OPENS 3D.
@MainActor
final class PlateCopiesTests: XCTestCase {
    private func box() throws -> ModelPreview3MF {
        try STLReader.parse(MockShapes.extrude([(-10, -10), (10, -10), (10, 10), (-10, 10)], height: 20))
    }

    private func layout(skipped: Set<Int> = []) -> PlateLayout {
        PlateLayout(available: true, instances: (0..<4).map { n in
            .init(name: "d\(n)", x: 100 + Double(n % 2) * 200, y: 100 + Double(n / 2) * 200, scale: 0.5, skipped: skipped.contains(n))
        })
    }

    private func copies(_ b: ViewerScene.Built) -> [SCNNode] {
        b.scene.rootNode.childNodes.filter { $0.name == "copy" || $0.name == "copy-skipped" }
    }

    // MARK: the wire

    func testTheHubsAnswerDecodesAndABadRowIsDroppedNotTheWholePlate() throws {
        let json = """
        {"available": true, "scale": 0.6, "instances": [
          {"name": "a", "x": 10, "y": 20, "rotation_deg": 90, "scale": 0.6, "skipped": true},
          {"name": "broken"},
          {"name": "c", "x": 30, "y": 40}]}
        """
        let l = try HubCoding.decode(PlateLayout.self, from: Data(json.utf8))
        XCTAssertEqual(l.instances.map(\.name), ["a", "c"])
        XCTAssertEqual(l.instances[0].rotationDeg, 90); XCTAssertTrue(l.instances[0].skipped)
        XCTAssertEqual(l.instances[1].scale, 1); XCTAssertFalse(l.instances[1].skipped)
        XCTAssertTrue(l.drawsCopies)
    }

    func testOneObjectOrNotAvailableDrawsNoCopies() {
        XCTAssertFalse(PlateLayout(available: false, why: "one object").drawsCopies)
        XCTAssertFalse(PlateLayout(available: true, instances: [.init(name: "a", x: 1, y: 1)]).drawsCopies)
    }

    /// The hub's real answer for the live 16-dragon job, trimmed to two copies: every key the hub sends, including the ones the
    /// phone ignores (`polygon`, `source`, `height`), through the app's own decoder.
    func testTheHubsRealAnswerShapeDecodes() throws {
        let json = """
        {"available": true, "scale": 0.66667, "height": 21.86, "source": {"path": "/m/Z.3mf", "name": "Z"},
         "instances": [{"name": "d60_01.stl_id_0_copy_0", "x": 74.895, "y": 82.411, "rotation_deg": 0, "scale": 0.66667,
                        "skipped": false, "polygon": [[21.5, 77.4], [22.1, 68.9]]},
                       {"name": "d60_02.stl_id_1_copy_0", "x": 74.895, "y": 194.137, "rotation_deg": 0, "scale": 0.66667,
                        "skipped": false, "polygon": [[21.5, 189.1]]}]}
        """
        let l = try HubCoding.decode(PlateLayout.self, from: Data(json.utf8))
        XCTAssertTrue(l.drawsCopies); XCTAssertEqual(l.instances.count, 2)
        XCTAssertEqual(l.instances[1].y, 194.137, accuracy: 0.0001); XCTAssertEqual(l.instances[0].scale, 0.66667, accuracy: 0.00001)
    }

    // MARK: the placement

    func testKlipperYTowardTheBackRunsAwayFromTheCamera() {
        let bed = (width: 500.0, depth: 500.0)
        let front = PlateScenePlacement.position(of: .init(name: "f", x: 250, y: 0), bed: bed, centre: (0, 0))
        let back = PlateScenePlacement.position(of: .init(name: "b", x: 250, y: 500), bed: bed, centre: (0, 0))
        XCTAssertEqual(front.z, 250, accuracy: 0.01, "y = 0 is the front, +Z, toward the camera")
        XCTAssertEqual(back.z, -250, accuracy: 0.01)
        XCTAssertEqual(front.x, 0, accuracy: 0.01)
    }

    // MARK: the scene

    func testEveryCopyIsDrawnAndSkippedOnesAreGrey() throws {
        let m = try box()
        let b = ViewerScene.build(model: m, plate: PlateSpec(width: 400, depth: 400, source: .printer), fit: .fits, colours: [nil],
                                  layout: layout(skipped: [3]))
        let nodes = copies(b)
        XCTAssertEqual(nodes.count, 4, "one node per copy, not one model")
        XCTAssertEqual(nodes.filter { $0.name == "copy-skipped" }.count, 1)
        let skipped = try XCTUnwrap(nodes.first { $0.name == "copy-skipped" })
        var grey = false
        skipped.enumerateHierarchy { n, _ in
            if let c = n.geometry?.firstMaterial?.diffuse.contents as? UIColor, c == ViewerScene.skippedGrey { grey = true }
        }
        XCTAssertTrue(grey)
        // The live copies share ONE geometry, so sixteen wyverns cost the memory of one.
        let live = nodes.filter { $0.name == "copy" }
        var geometries = Set<ObjectIdentifier>()
        for n in live { n.enumerateHierarchy { c, _ in if let g = c.geometry { geometries.insert(ObjectIdentifier(g)) } } }
        XCTAssertEqual(geometries.count, 1)
        XCTAssertEqual(Double(live[0].scale.x), 0.5, accuracy: 0.001)
    }

    func testWithoutALayoutTheModelIsDrawnOnceAsAlways() throws {
        let b = ViewerScene.build(model: try box(), plate: nil, fit: .unknown, colours: [nil])
        XCTAssertTrue(copies(b).isEmpty)
    }

    func testTheCameraFramesEveryCopyNotOne() throws {
        let m = try box()
        let one = ViewerScene.build(model: m, plate: nil, fit: .unknown, colours: [nil])
        let many = ViewerScene.build(model: m, plate: nil, fit: .unknown, colours: [nil], layout: layout())
        XCTAssertGreaterThan(many.radius, one.radius)
    }

    // MARK: which model, and the plate request

    func testAPrintsViewerAsksForItsPlateAndAModelFileDoesNot() {
        let ref = ModelAccess.plateRef(file: "16x Wyverns.gcode", printerId: "sv08")
        XCTAssertEqual(ref, PlateRef(printerId: "sv08", file: "16x Wyverns.gcode"))
        XCTAssertNil(ModelAccess.plateRef(file: "Dragon.3mf", printerId: "sv08"))
        XCTAssertNil(ModelAccess.plateRef(file: "x.gcode", printerId: nil))
        // A running Jobs row names its file with NO extension (the live bug: the plate was never asked for).
        XCTAssertEqual(ModelAccess.plateRef(file: "16x_Wyverns_60pct_SV08Max", printerId: "sv08"),
                       PlateRef(printerId: "sv08", file: "16x_Wyverns_60pct_SV08Max"))
        XCTAssertNil(ModelAccess.plateRef(file: "Dragon.stl", printerId: "sv08"))
    }

    func testTheHubsLinkedModelCarriesThePlateRequest() {
        let files = PrintFiles(gcode: nil, source: .init(libraryId: nil, path: "/m/Borealis.3mf", name: "Borealis", file: "Borealis.3mf",
                                                         how: "picked", sentence: nil), sourceSentence: nil)
        let r = ModelAccess.linked(files: files, printerId: "sv08", file: "16x.gcode")
        XCTAssertEqual(r?.plate, PlateRef(printerId: "sv08", file: "16x.gcode"))
    }

    func testTheMockHubsDragonPlateHasSixteenCopiesAndFourSkipped() async throws {
        let l = try await MockHub().plateLayout(printerId: "sv08-max", file: MockHub.dragonFile, startedAt: nil)
        XCTAssertEqual(l.instances.count, 16); XCTAssertEqual(l.skippedCount, 4)
    }

    // MARK: a render always opens 3D

    func testResolverFindsTheModelBehindAFileAPrintAndAPreparedJob() async throws {
        let hub = MockHub()
        let file = await ModelResolver.resolve(.file(path: "/lib/Kitty.3mf", name: "Kitty.3mf"), hub: hub)
        XCTAssertEqual(file?.source, .hubPath("/lib/Kitty.3mf", name: "Kitty.3mf"))
        let job = await ModelResolver.resolve(.adaptJob("j1", name: "Dragon"), hub: hub)
        XCTAssertEqual(job?.source, .adaptJob("j1", name: "Dragon"))
        let printed = await ModelResolver.resolve(.print(printerId: "p", file: "phone_stand.gcode", startedAt: nil), hub: hub)
        XCTAssertEqual(printed?.source.hubPathValue, "library/models/model-lighthouse/tall-lighthouse.3mf")
        XCTAssertEqual(printed?.plate, PlateRef(printerId: "p", file: "phone_stand.gcode"))
    }

    func testResolverSaysNoModelRatherThanGuessing() async {
        let none = await ModelResolver.resolve(.none, hub: MockHub())
        XCTAssertNil(none)
        let unknown = await ModelResolver.resolve(.print(printerId: "p", file: "mystery.gcode", startedAt: nil), hub: MockHub(), library: { [] })
        XCTAssertNil(unknown)
    }

    func testEveryKindOfTileNamesWhatItIsAPictureOf() {
        XCTAssertEqual(PictureRequest.file(path: "/a/Kitty.3mf", kind: "3mf").modelHint, .file(path: "/a/Kitty.3mf", name: "Kitty.3mf"))
        XCTAssertEqual(PictureRequest.currentJob(printerId: "sv08", file: "d.gcode").modelHint,
                       .print(printerId: "sv08", file: "d.gcode", startedAt: nil))
        XCTAssertEqual(PictureRequest.printerFile(printerId: "u1", path: "dir/x.gcode").modelHint,
                       .print(printerId: "u1", file: "x.gcode", startedAt: nil))
        XCTAssertEqual(PictureRequest.remote("https://x/y.png", whyNone: "none").modelHint, .none, "a website's picture stays a picture")
    }

    /// A real picture of sixteen copies, four of them grey, drawn offscreen. Always checks that grey and coloured pixels are both
    /// present; writes the PNG when `PP_SHOT_DIR` is set (the screenshot of the skipped case, which no live print has right now).
    func testSixteenCopiesWithFourGreyRenderToARealPicture() throws {
        let star = MockShapes.extrude((0..<10).map { i in
            let r = i % 2 == 0 ? 60.0 : 25.0, a = Double.pi / 2 + Double.pi * Double(i) / 5
            return (r * cos(a), r * sin(a))
        }, height: 30)
        let m = try STLReader.parse(star)
        let l = PlateLayout(available: true, instances: (0..<16).map { n in
            .init(name: "d\(n)", x: 75 + Double(n / 4) * 116.7, y: 82 + Double(n % 4) * 111.7, scale: 0.8, skipped: n >= 12)
        })
        let b = ViewerScene.build(model: m, plate: PlateSpec(width: 500, depth: 505, source: .printer), fit: .fits,
                                  colours: ["#E8C020"], layout: l)
        let cam = ViewerCamera.framing(radius: b.radius)
        let p = cam.position
        b.cameraNode.position = SCNVector3(p.x, p.y, p.z)
        b.cameraNode.look(at: SCNVector3(0, 0, 0), up: SCNVector3(0, 1, 0), localFront: SCNVector3(0, 0, -1))
        let r = SCNRenderer(device: MTLCreateSystemDefaultDevice(), options: nil)
        r.scene = b.scene; r.pointOfView = b.cameraNode; r.autoenablesDefaultLighting = false
        let img = r.snapshot(atTime: 0, with: CGSize(width: 800, height: 800), antialiasingMode: .multisampling4X)
        if let dir = ProcessInfo.processInfo.environment["PP_SHOT_DIR"], let png = img.pngData() {
            try png.write(to: URL(fileURLWithPath: dir + "/plate-16-copies-4-skipped-grey.png"))
        }
        let cg = try XCTUnwrap(img.cgImage)
        let data = try XCTUnwrap(cg.dataProvider?.data as Data?)
        var yellow = 0, grey = 0
        let bpp = cg.bitsPerPixel / 8
        for o in stride(from: 0, to: data.count - 3, by: bpp * 7) {
            let (c0, c1, c2) = (Int(data[o]), Int(data[o + 1]), Int(data[o + 2]))
            if max(c0, c1, c2) - min(c0, c1, c2) > 90 { yellow += 1 }      // saturated: the colour of a live copy, in either byte order
            if abs(c0 - c1) < 6 && abs(c1 - c2) < 6 && c0 > 70 && c0 < 190 { grey += 1 }
        }
        XCTAssertGreaterThan(yellow, 50, "the live copies are coloured")
        XCTAssertGreaterThan(grey, 50, "the skipped copies are grey")
    }
}
