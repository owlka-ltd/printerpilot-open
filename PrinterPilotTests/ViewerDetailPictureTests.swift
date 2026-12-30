import XCTest
import SceneKit
import UIKit
import MachO
@testable import PrinterPilot

/// Next to Bambu Handy on the same dragon (976,722 triangles; the phone drew 19,161). These render the REAL scene builder at an iPhone's
/// shape from the hub's real packed replies, once the way the app drew it before (the hub's 30,000-triangle relay preview, no normals, the
/// old lights) and once the way it draws now, and write both as PNGs.
///
/// The packed replies are the hub's own output for the user's files (`build_preview_for` + `pack_reply`, deflated), kept out of git like
/// the other fixtures: `~/.local/share/printerpilot/test-fixtures/ppm/{dragon,macaroon,pocketcat}.ppm` and
/// `{dragon,pocketcat}-relay30k.json`. A missing fixture SKIPS with the path, as the other picture tests do.
final class ViewerDetailPictureTests: XCTestCase {
    private var dir: URL { URL(fileURLWithPath: ViewerSceneTests.fixturesDir).appendingPathComponent("ppm") }
    private let shots = URL(fileURLWithPath: "/tmp/ppviz/detail", isDirectory: true)

    private func packed(_ name: String) throws -> (ModelPreview3MF, ms: Double) {
        let url = dir.appendingPathComponent("\(name).ppm")
        guard let blob = try? Data(contentsOf: url) else { throw XCTSkip("\(url.path) is missing: the user's file, packed by the hub's pack_reply") }
        let t = CFAbsoluteTimeGetCurrent()
        let m = try PackedPreview.unpack(blob)
        return (m, (CFAbsoluteTimeGetCurrent() - t) * 1000)
    }

    private func rss() -> Double {
        var info = mach_task_basic_info(); var n = mach_msg_type_number_t(MemoryLayout<mach_task_basic_info>.size / 4)
        let r = withUnsafeMutablePointer(to: &info) { $0.withMemoryRebound(to: integer_t.self, capacity: Int(n)) { task_info(mach_task_self_, task_flavor_t(MACH_TASK_BASIC_INFO), $0, &n) } }
        return r == KERN_SUCCESS ? Double(info.resident_size) / 1_048_576 : 0
    }

    private let phone = CGSize(width: 786, height: 1704)         // an iPhone 16 Pro at 2x

    @MainActor
    private func render(_ built: ViewerScene.Built, _ name: String, plateHidden: Bool = false, camera: ViewerCamera? = nil) throws -> UIImage {
        built.plateNode?.isHidden = plateHidden
        let cam = camera ?? ViewerCamera.framing(radius: built.radius)
        let p = cam.position
        built.cameraNode.position = SCNVector3(p.x, p.y, p.z)
        built.cameraNode.look(at: SCNVector3(cam.target.x, cam.target.y, cam.target.z), up: SCNVector3(0, 1, 0), localFront: SCNVector3(0, 0, -1))
        built.cameraNode.camera?.projectionDirection = .horizontal          // what ViewerSCNView does in portrait
        let r = SCNRenderer(device: MTLCreateSystemDefaultDevice(), options: nil)
        r.scene = built.scene; r.pointOfView = built.cameraNode
        built.scene.background.contents = UIColor(Theme.surface)
        let img = r.snapshot(atTime: 0, with: phone, antialiasingMode: .multisampling4X)
        try? FileManager.default.createDirectory(at: shots, withIntermediateDirectories: true)
        try img.pngData()?.write(to: shots.appendingPathComponent("\(name).png"))
        return img
    }

    /// The old way: the hub's relay-sized (clustered) preview, no normals (flat lighting), the old world lights.
    @MainActor
    private func legacy(_ m: ModelPreview3MF, plate: PlateSpec) -> ViewerScene.Built {
        let b = ViewerScene.build(model: m, plate: plate, fit: .fits, colours: m.parts.map(\.colour))
        for (i, part) in m.parts.enumerated() {
            guard let node = b.partNodes[i] else { continue }
            let g = SCNGeometry(sources: [SCNGeometrySource(data: part.vertices, semantic: .vertex, vectorCount: part.vertexCount,
                                                            usesFloatComponents: true, componentsPerVector: 3, bytesPerComponent: 4, dataOffset: 0, dataStride: 12)],
                                elements: [SCNGeometryElement(data: part.indices, primitiveType: .triangles, primitiveCount: part.triangleCount, bytesPerIndex: 4)])
            let mat = SCNMaterial(); mat.diffuse.contents = ColouredModelScene.colour(hex: part.colour) ?? ColouredModelScene.plain
            mat.lightingModel = .blinn; mat.isDoubleSided = true; g.materials = [mat]
            node.geometry = g
        }
        b.cameraNode.childNodes.forEach { $0.removeFromParentNode() }
        b.scene.rootNode.childNodes.filter { $0.light?.type == .ambient }.forEach { $0.removeFromParentNode() }
        ViewerScene.addLights(to: b.scene)
        return b
    }

    private func decodeRelay(_ name: String) throws -> ModelPreview3MF {
        let url = dir.appendingPathComponent("\(name)-relay30k.json")
        guard let d = try? Data(contentsOf: url) else { throw XCTSkip("\(url.path) is missing") }
        return try HubCoding.decode(ModelPreview3MF.self, from: d)
    }

    private let a1 = PlateSpec(width: 256, depth: 256, source: .catalogue)

    // MARK: the numbers

    /// What it costs, measured here (the simulator on a Mac, not an iPhone: the claim is the ORDER, and the printed numbers are the report).
    @MainActor
    func testTheDragonAtFullDetailLoadsAndIsMeasured() async throws {
        let before = rss()
        let (m, unpackMs) = try packed("dragon")
        XCTAssertEqual(m.triangleCount, 976_722, "every triangle of the file, not 19,161")
        XCTAssertNil(m.decimatedFrom)
        XCTAssertNil(PreviewNote.simplified(m))
        XCTAssertEqual(m.parts.map(\.triangleCount).reduce(0, +), 976_722)
        XCTAssertEqual(Set(m.parts.compactMap(\.colour)), ["#D4B1DD", "#FFF144", "#FFFFFF", "#161616"], "the file's own filament colours")
        let t = CFAbsoluteTimeGetCurrent()
        let shaded = await Task.detached { m.parts.map { MeshShading.shade(positions: $0.vertices, indices: $0.indices, vertexCount: $0.vertexCount, triangleCount: $0.triangleCount) } }.value
        let shadeMs = (CFAbsoluteTimeGetCurrent() - t) * 1000
        XCTAssertTrue(shaded.allSatisfy { $0 != nil })
        let t2 = CFAbsoluteTimeGetCurrent()
        let b = ViewerScene.build(model: m, plate: a1, fit: .fits, colours: m.parts.map(\.colour), meshes: shaded)
        let buildMs = (CFAbsoluteTimeGetCurrent() - t2) * 1000
        let verts = shaded.compactMap { $0?.vertexCount }.reduce(0, +)
        print("VIEWER-MEASURE dragon \(m.triangleCount) tri: unpack \(Int(unpackMs)) ms, shade (background) \(Int(shadeMs)) ms, scene build (main thread) \(Int(buildMs)) ms, vertices after crease split \(verts), resident \(Int(before)) -> \(Int(rss())) MB (simulator on a Mac)")
        XCTAssertLessThan(buildMs, 500, "the main thread only wraps data; the work was done in the background")
        _ = b
    }

    // MARK: the pictures

    @MainActor
    func testPicturesOfTheDragonBeforeAndAfter() async throws {
        let (full, _) = try packed("dragon")
        let old = try decodeRelay("dragon")
        XCTAssertEqual(old.triangleCount, 19_161)
        let oldImg = try render(legacy(old, plate: a1), "dragon-before-19k-flat")
        let shaded = full.parts.map { MeshShading.shade(positions: $0.vertices, indices: $0.indices, vertexCount: $0.vertexCount, triangleCount: $0.triangleCount) }
        let img = try render(ViewerScene.build(model: full, plate: a1, fit: .fits, colours: full.parts.map(\.colour), meshes: shaded), "dragon-after-full-detail")
        _ = try render(ViewerScene.build(model: full, plate: a1, fit: .fits, colours: full.parts.map(\.colour), meshes: shaded), "dragon-after-no-plate", plateHidden: true)
        // A close-up on the head: the white filament (eyes, teeth) is where the old picture showed a white patch.
        let built = ViewerScene.build(model: full, plate: a1, fit: .fits, colours: full.parts.map(\.colour), meshes: shaded)
        let whiteIndex = try XCTUnwrap(full.parts.firstIndex { $0.colour == "#FFFFFF" })
        let node = try XCTUnwrap(built.partNodes[whiteIndex])
        let (lo, hi) = node.boundingBox
        let head = node.convertPosition(SCNVector3((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, (lo.z + hi.z) / 2), to: built.scene.rootNode)
        var close = ViewerCamera.framing(radius: built.radius)
        close.target = SIMD3(head.x, head.y, head.z); close.distance = 70
        _ = try render(built, "dragon-after-closeup-white-parts", plateHidden: true, camera: close)
        let oldBuilt = legacy(old, plate: a1)
        _ = try render(oldBuilt, "dragon-before-closeup", plateHidden: true, camera: close)
        // The file's lilac (filament 1) and yellow (filament 3) are in the picture, as hues rather than exact values (lighting shifts them).
        func count(_ i: UIImage, _ f: (Int, Int, Int) -> Bool) -> Int { ViewerDetailPictureTests.count(i, f) }
        XCTAssertGreaterThan(count(img) { r, g, b in r > 150 && g > 150 && b > 150 && b > g + 8 && r > g + 4 }, 3000, "lilac scales")
        XCTAssertGreaterThan(count(img) { r, g, b in r > 190 && g > 170 && b < 110 }, 800, "yellow spines")
        XCTAssertGreaterThan(count(img) { r, g, b in r > 150 && g > 150 && b > 150 } , 1000)
        _ = oldImg
    }

    @MainActor
    func testPicturesOfTheMacaroonAndPocketCat() async throws {
        for (name, plate) in [("macaroon", PlateSpec(width: 270, depth: 270, source: .catalogue)), ("pocketcat", PlateSpec(width: 270, depth: 270, source: .catalogue))] {
            let (m, unpackMs) = try packed(name)
            let t = CFAbsoluteTimeGetCurrent()
            let shaded = m.parts.map { MeshShading.shade(positions: $0.vertices, indices: $0.indices, vertexCount: $0.vertexCount, triangleCount: $0.triangleCount) }
            let shadeMs = (CFAbsoluteTimeGetCurrent() - t) * 1000
            XCTAssertTrue(shaded.allSatisfy { $0 != nil })
            _ = try render(ViewerScene.build(model: m, plate: plate, fit: .fits, colours: m.parts.map(\.colour), meshes: shaded), "\(name)-after-full-detail")
            if name == "pocketcat", let old = try? decodeRelay(name) { _ = try render(legacy(old, plate: plate), "\(name)-before-flat") }
            print("VIEWER-MEASURE \(name) \(m.triangleCount) tri: unpack \(Int(unpackMs)) ms, shade \(Int(shadeMs)) ms, colours \(Set(m.parts.compactMap(\.colour)).sorted())")
        }
    }

    static func count(_ img: UIImage, _ test: (Int, Int, Int) -> Bool) -> Int {
        guard let cg = img.cgImage, let data = cg.dataProvider?.data, let p = CFDataGetBytePtr(data) else { return 0 }
        let bpp = cg.bitsPerPixel / 8
        let little = cg.bitmapInfo.contains(.byteOrder32Little)
        var n = 0
        for i in 0..<(cg.width * cg.height) {
            let o = i * bpp
            let (r, g, b) = little ? (Int(p[o + 2]), Int(p[o + 1]), Int(p[o])) : (Int(p[o + 1]), Int(p[o + 2]), Int(p[o + 3]))
            if test(r, g, b) { n += 1 }
        }
        return n
    }
}
