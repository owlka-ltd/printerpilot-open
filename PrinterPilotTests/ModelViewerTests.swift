import XCTest
import SceneKit
@testable import PrinterPilot

/// The 3D view: the scene it builds, where the camera goes, and a real picture of it. A picture is checked for being a
/// picture (something is drawn in the middle, nothing in a corner) because "the scene built" says nothing about whether a
/// customer would see a model.
@MainActor
final class ModelViewerTests: XCTestCase {
    private func box(_ w: Double = 40, _ d: Double = 30, _ h: Double = 20) -> Data {
        MockShapes.extrude([(-w / 2, -d / 2), (w / 2, -d / 2), (w / 2, d / 2), (-w / 2, d / 2)], height: h)
    }

    private func star() -> Data {
        MockShapes.extrude((0..<10).map { i in
            let r = i % 2 == 0 ? 30.0 : 13.0
            let a = Double.pi / 2 + Double.pi * Double(i) / 5
            return (r * cos(a), r * sin(a))
        }, height: 6)
    }

    private func solidNode(_ c: ModelViewerController) throws -> SCNNode {
        try XCTUnwrap(c.scene.rootNode.childNode(withName: "surface", recursively: true))
    }

    // MARK: Scene

    func testShowingAMeshBuildsASurfaceAndItsEdgesAndReportsItsSize() throws {
        let c = ModelViewerController()
        XCTAssertTrue(c.show(box()))
        XCTAssertEqual(c.size, SIMD3<Float>(40, 30, 20))
        _ = try solidNode(c)
        XCTAssertNotNil(c.scene.rootNode.childNode(withName: "edges", recursively: true))
        XCTAssertNotNil(c.scene.rootNode.childNode(withName: "grid", recursively: true))
        XCTAssertNotNil(c.scene.rootNode.childNode(withName: "bounds", recursively: true))
    }

    /// The hub is Z up, a renderer is Y up. A model that lies on its back is the failure to test for.
    func testAPartStandsUpRightOnTheGridWithItsHeightUp() throws {
        let c = ModelViewerController()
        c.show(box(40, 30, 20))
        let (lo, hi) = try solidNode(c).boundingBox
        XCTAssertEqual(lo.y, 0, accuracy: 0.001, "it rests on the grid")
        XCTAssertEqual(hi.y - lo.y, 20, accuracy: 0.001, "the hub's height is the scene's up")
        XCTAssertEqual(hi.x - lo.x, 40, accuracy: 0.001, "left to right is X")
        XCTAssertEqual(hi.z - lo.z, 30, accuracy: 0.001, "front to back is Z")
        XCTAssertEqual((lo.x + hi.x) / 2, 0, accuracy: 0.001, "centred")
        XCTAssertEqual((lo.z + hi.z) / 2, 0, accuracy: 0.001)
    }

    func testTheFrontOfAPartFacesTheCameraOnTheNearSide() throws {
        let c = ModelViewerController()
        c.show(box())
        c.setPreset(.front, animated: false)
        // the camera is on the +Z side, which is where the hub's "front" (-Y) lands
        XCTAssertGreaterThan(c.cameraNode.position.z, 0)
    }

    func testReplacingTheMeshKeepsOneModelAndKeepsTheViewUnlessTheSizeJumps() throws {
        let c = ModelViewerController()
        c.show(box(40, 30, 20))
        c.cameraNode.position = SCNVector3(11, 22, 33)               // the customer has turned it
        c.show(box(44, 30, 20))
        XCTAssertEqual(c.scene.rootNode.childNodes(passingTest: { n, _ in n.name == "surface" }).count, 1, "never two models")
        XCTAssertEqual(c.cameraNode.position.x, 11, accuracy: 0.001, "dragging a slider must not snap the view back")
        c.show(box(400, 300, 200))                                    // ten times bigger: reframe, or it is lost
        XCTAssertNotEqual(c.cameraNode.position.x, 11, accuracy: 0.5)
    }

    private func looksFromTheRightSide(_ preset: ViewPreset, _ p: SCNVector3) -> Bool {
        switch preset {
        case .top: return p.y > abs(p.x) * 20 && p.y > abs(p.z) * 20
        case .right: return p.x > 0 && abs(p.z) < 1
        case .front: return p.z > 0 && abs(p.x) < 1
        case .isometric: return p.x > 0 && p.y > 0 && p.z > 0
        }
    }

    func testCameraPresetsLookFromTheDirectionTheyAreNamed() {
        let c = ModelViewerController()
        c.show(box())
        for preset in ViewPreset.allCases {
            c.setPreset(preset, animated: false)
            XCTAssertTrue(looksFromTheRightSide(preset, c.cameraNode.position), "\(preset.title): \(c.cameraNode.position)")
            XCTAssertEqual(c.preset, preset)
        }
    }

    func testTheBoundsBoxAndWireframeAreToggles() throws {
        let c = ModelViewerController()
        c.show(box())
        let bounds = try XCTUnwrap(c.scene.rootNode.childNode(withName: "bounds", recursively: true))
        XCTAssertTrue(bounds.isHidden)
        c.showBounds = true
        XCTAssertFalse(bounds.isHidden)
        let surface = try solidNode(c)
        XCTAssertEqual(surface.geometry?.firstMaterial?.fillMode, .fill)
        c.wireframe = true
        XCTAssertEqual(surface.geometry?.firstMaterial?.fillMode, .lines)
        c.wireframe = false
        XCTAssertEqual(surface.geometry?.firstMaterial?.fillMode, .fill)
    }

    func testAnUnreadableMeshChangesNothing() {
        let c = ModelViewerController()
        c.show(box())
        XCTAssertFalse(c.show(Data("not a mesh".utf8)))
        XCTAssertEqual(c.size, SIMD3<Float>(40, 30, 20), "the last good model stays")
    }

    // MARK: Pictures

    private func pixelAlpha(_ image: UIImage, _ x: Int, _ y: Int) -> UInt8 {
        guard let cg = image.cgImage, let data = cg.dataProvider?.data, let ptr = CFDataGetBytePtr(data) else { return 0 }
        let bpp = cg.bitsPerPixel / 8
        let offset = y * cg.bytesPerRow + x * bpp
        // alpha is the last byte of RGBA or the first of ARGB: take the larger as "something is here"
        return max(ptr[offset + 3], ptr[offset])
    }

    private func save(_ image: UIImage, _ name: String) {
        guard let dir = ProcessInfo.processInfo.environment["PP_SNAPSHOT_DIR"], let png = image.pngData() else { return }
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        try? png.write(to: URL(fileURLWithPath: dir).appendingPathComponent("\(name).png"))
    }

    func testAThumbnailIsAPictureOfTheModelOnATransparentBackground() throws {
        guard MTLCreateSystemDefaultDevice() != nil else { throw XCTSkip("no Metal device in this environment") }
        let img = try XCTUnwrap(ShapeThumbnailRenderer.image(stl: star()))
        save(img, "thumb-star")
        XCTAssertEqual(Int(img.size.width * img.scale), 300)
        let cg = try XCTUnwrap(img.cgImage)
        XCTAssertGreaterThan(pixelAlpha(img, cg.width / 2, cg.height / 2), 200, "the model is in the middle")
        XCTAssertLessThan(pixelAlpha(img, 2, 2), 20, "the corner is clear, so the tile's own background shows through")
        XCTAssertLessThan(pixelAlpha(img, cg.width - 3, cg.height - 3), 20)
    }

    func testTheViewerSnapshotShowsTheModelAndDifferentModelsLookDifferent() throws {
        guard MTLCreateSystemDefaultDevice() != nil else { throw XCTSkip("no Metal device in this environment") }
        let a = ModelViewerController(); a.show(box()); a.showBounds = true
        let b = ModelViewerController(); b.show(star())
        let ia = try XCTUnwrap(a.snapshot(size: CGSize(width: 600, height: 450)))
        let ib = try XCTUnwrap(b.snapshot(size: CGSize(width: 600, height: 450)))
        save(ia, "viewer-box"); save(ib, "viewer-star")
        XCTAssertNotEqual(ia.pngData(), ib.pngData())
        XCTAssertNotEqual(ia.pngData()?.count, 0)
    }

    func testEveryPictureInTheCatalogueIsDrawnWithSomethingInIt() throws {
        guard MTLCreateSystemDefaultDevice() != nil else { throw XCTSkip("no Metal device in this environment") }
        let cat = MockShapes.catalogue()
        for s in cat.shapes {
            let stl = try MockShapes.mesh(kind: s.id, params: ShapeDraft(spec: s).params)
            let img = try XCTUnwrap(ShapeThumbnailRenderer.image(stl: stl), s.id)
            save(img, "thumb-\(s.id)")
            let cg = try XCTUnwrap(img.cgImage)
            XCTAssertGreaterThan(pixelAlpha(img, cg.width / 2, cg.height / 2), 200, "\(s.id) has nothing in the middle")
        }
    }
}
