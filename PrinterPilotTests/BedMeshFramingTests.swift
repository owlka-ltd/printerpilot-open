import SceneKit
import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// THE BED MESH 3D VIEW FILLS ITS VIEW (the surface was "a small thin sliver in the middle of a big empty sheet").
///
/// Three layers, because three things could be wrong: the framing numbers (pure), the picture SceneKit really draws from that
/// camera (offscreen render, counted in pixels), and that the view carries the model viewer's gestures.
@MainActor
final class BedMeshFramingTests: XCTestCase {
    /// A 200 mm bed with a 0.4 mm bow.
    private func bowl(n: Int = 30, size: Double = 200, depth: Double? = nil) -> BedMesh {
        let rows = (0..<n).map { y in (0..<n).map { x -> Double in
            let u = Double(x) / Double(n - 1) - 0.5, v = Double(y) / Double(n - 1) - 0.5
            return 0.4 * (u * u + v * v) * 4 - 0.1
        } }
        return BedMesh(heights: rows, minXY: [0, 0], maxXY: [size, depth ?? size], profileName: "t")
    }

    // MARK: - 1. The numbers

    /// The farthest-out corner sits at the fill fraction, not short of it (a tiny picture) and not beyond it (a clipped one).
    /// MUTATION: `fill` -> 0.5 (picture too small), or `camera` using a fixed `distance`.
    func testTheFarthestCornerReachesTheFillFractionAndNothingIsClipped() {
        for (w, d, h) in [(Float(200), Float(200), Float(33)), (350, 350, 58), (169, 400, 28), (400, 120, 66)] {
            let cam = BedMeshFraming.camera(width: w, depth: d, height: h)
            let c = BedMeshFraming.projectedCorners(of: cam, width: w, depth: d, height: h)
            let worst = c.map { max(abs($0.x), abs($0.y)) }.max()!
            XCTAssertEqual(worst, BedMeshFraming.fill, accuracy: 0.005, "\(w)x\(d)x\(h)")
            XCTAssertTrue(c.allSatisfy { $0.z > 0 }, "every corner is in front of the camera")
        }
    }

    /// The mesh's projected size fills at least 70 percent of the view's shorter side.
    /// MUTATION: `fill` -> 0.5.
    func testTheSurfaceFillsMostOfTheShorterSide() {
        for (w, d, h) in [(Float(200), Float(200), Float(33)), (350, 350, 58), (169, 400, 28)] {
            let cam = BedMeshFraming.camera(width: w, depth: d, height: h)
            let c = BedMeshFraming.projectedCorners(of: cam, width: w, depth: d, height: h)
            let spanX = c.map(\.x).max()! - c.map(\.x).min()!
            let spanY = c.map(\.y).max()! - c.map(\.y).min()!
            // the view's shorter side is 2 units wide in these coordinates
            XCTAssertGreaterThanOrEqual(max(spanX, spanY) / 2, 0.7, "\(w)x\(d)x\(h)")
        }
    }

    /// Distance grows in step with the mesh: twice the bed, twice as far (the framing is scale-free).
    /// MUTATION: add a constant to `distance`.
    func testDistanceScalesWithTheSizeOfTheMesh() {
        let a = BedMeshFraming.camera(width: 200, depth: 200, height: 33).distance
        let b = BedMeshFraming.camera(width: 400, depth: 400, height: 66).distance
        XCTAssertEqual(b / a, 2, accuracy: 0.001)
        // And it is a real distance for this field of view: a 200 mm bed cannot be framed from closer than half its width over tan(half fov).
        XCTAssertGreaterThan(a, 100 / tan(ViewerCamera.fieldOfView * .pi / 360) * 0.5)
    }

    /// Three-quarters, from the front-left, above: the camera sits at -X, +Z (front) and +Y.
    /// MUTATION: `yaw` -> +0.6, or `pitch` -> 0.
    func testTheOpeningViewIsFromTheFrontLeftAndAbove() {
        let cam = BedMeshFraming.camera(width: 200, depth: 200, height: 33)
        XCTAssertLessThan(cam.position.x, 0, "left")
        XCTAssertGreaterThan(cam.position.z, 0, "front")
        XCTAssertGreaterThan(cam.position.y, 0, "above")
    }

    /// The built scene hands the viewer that same framing as its home (what a double tap returns to), and keeps the exaggeration.
    /// MUTATION: build without `home:`.
    func testTheBuiltSceneOpensAndResetsToTheFraming() {
        let mesh = bowl()
        let built = BedMeshScene.built(for: mesh)
        let d = BedMeshScene.dimensions(for: mesh)
        XCTAssertEqual(built.home, BedMeshFraming.camera(width: Float(d.width), depth: Float(d.depth), height: Float(d.height)))
        XCTAssertEqual(d.height, 200.0 / 6.0, accuracy: 0.001, "the exaggeration that existed before is unchanged: a sixth of the bed")
        XCTAssertEqual(d.exaggeration, BedMeshScene.heightExaggeration(range: mesh.range, bedWidth: 200))
    }

    // MARK: - 2. The picture

    private func render(_ mesh: BedMesh, size: CGSize) throws -> CGRect {
        let built = BedMeshScene.built(for: mesh)
        built.scene.background.contents = UIColor.black
        let cam = built.home!
        let p = cam.position
        built.cameraNode.position = SCNVector3(p.x, p.y, p.z)
        built.cameraNode.look(at: SCNVector3(cam.target.x, cam.target.y, cam.target.z), up: SCNVector3(0, 1, 0), localFront: SCNVector3(0, 0, -1))
        // the viewer measures the field of view along the shorter side
        built.cameraNode.camera?.projectionDirection = size.width < size.height ? .horizontal : .vertical
        let r = SCNRenderer(device: MTLCreateSystemDefaultDevice(), options: nil)
        r.scene = built.scene
        r.pointOfView = built.cameraNode
        let image = r.snapshot(atTime: 0, with: size, antialiasingMode: .none)
        guard let cg = image.cgImage else { throw XCTSkip("no offscreen renderer here") }
        let w = cg.width, h = cg.height
        var px = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &px, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        var minX = w, minY = h, maxX = -1, maxY = -1
        for y in 0..<h { for x in 0..<w {
            let i = (y * w + x) * 4
            if Int(px[i]) + Int(px[i + 1]) + Int(px[i + 2]) > 60 { minX = min(minX, x); maxX = max(maxX, x); minY = min(minY, y); maxY = max(maxY, y) }
        } }
        guard maxX >= 0 else { return .zero }
        return CGRect(x: minX, y: minY, width: maxX - minX + 1, height: maxY - minY + 1)
    }

    /// WHAT IS ACTUALLY DRAWN, in pixels, in a square, a wide (sideways) and a tall view: the surface covers at least 70 percent of the
    /// shorter side and touches no edge. The old camera drew a sliver.
    /// MUTATION: `fill` -> 0.5 (fails the 70 percent), `fill` -> 1.6 (fails the edge check).
    func testTheRenderedSurfaceFillsTheViewWithoutTouchingTheEdges() throws {
        for size in [CGSize(width: 400, height: 400), CGSize(width: 600, height: 300), CGSize(width: 300, height: 560)] {
            let box = try render(bowl(), size: size)
            XCTAssertFalse(box.isEmpty, "something is drawn at \(size)")
            let shorter = min(size.width, size.height)
            XCTAssertGreaterThanOrEqual(max(box.width, box.height) / shorter, 0.7, "box \(box) in \(size)")
            XCTAssertGreaterThan(box.minX, 0, "\(size)"); XCTAssertGreaterThan(box.minY, 0, "\(size)")
            XCTAssertLessThan(box.maxX, size.width, "\(size)"); XCTAssertLessThan(box.maxY, size.height, "\(size)")
        }
    }

    // MARK: - 3. The gestures

    /// The view is the model viewer's gesture view: one-finger orbit, two-finger pan, pinch, double tap.
    /// MUTATION: make `BedMeshSceneView` a bare `SCNView` with `allowsCameraControl`.
    func testTheViewCarriesTheModelViewersGestures() async throws {
        let host = UIHostingController(rootView: BedMeshSceneView(mesh: bowl()).frame(width: 390, height: 500))
        let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 500))
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        try await Task.sleep(nanoseconds: 400_000_000)
        func scn(_ v: UIView) -> SCNView? { v as? SCNView ?? v.subviews.lazy.compactMap(scn).first }
        let view = try XCTUnwrap(scn(host.view))
        let g = view.gestureRecognizers ?? []
        let pans = g.compactMap { $0 as? UIPanGestureRecognizer }
        XCTAssertTrue(pans.contains { $0.minimumNumberOfTouches == 1 && $0.maximumNumberOfTouches == 1 }, "one finger orbits")
        XCTAssertTrue(pans.contains { $0.minimumNumberOfTouches == 2 }, "two fingers pan")
        XCTAssertTrue(g.contains { $0 is UIPinchGestureRecognizer }, "pinch zooms")
        XCTAssertTrue(g.contains { ($0 as? UITapGestureRecognizer)?.numberOfTapsRequired == 2 }, "double tap resets")
        window.isHidden = true
    }
}
