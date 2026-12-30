import XCTest
import ModelIO
import simd
@testable import PrinterPilot

/// The reader that makes the preview look like CAD: smooth across a curved surface, sharp along a real edge.
final class STLMeshTests: XCTestCase {
    private func ring(_ n: Int, radius: Double) -> [(Double, Double)] {
        (0..<n).map { i in
            let a = Double(i) / Double(n) * 2 * Double.pi
            return (radius * cos(a), radius * sin(a))
        }
    }

    private func cube() -> STLMesh {
        STLMesh(binary: MockShapes.extrude([(-10, -10), (10, -10), (10, 10), (-10, 10)], height: 20))!
    }

    func testItReadsTheSizeAndEveryTriangle() {
        let m = cube()
        XCTAssertEqual(m.triangleCount, 16)
        XCTAssertEqual(m.size, SIMD3<Float>(20, 20, 20))
        XCTAssertEqual(m.positions.count, 48)
        XCTAssertEqual(m.normals.count, 48, "a normal for every corner")
    }

    func testARealEdgeIsKeptSharp() {
        // Every corner of a box sits where faces meet at 90 degrees: a flat face must keep its own normal at its corners
        // rather than blending with its neighbours, or the box would look like a pillow.
        let m = cube()
        var topCorners = 0
        for t in 0..<m.triangleCount {
            let a = m.positions[3 * t], b = m.positions[3 * t + 1], c = m.positions[3 * t + 2]
            let face = simd_normalize(simd_cross(b - a, c - a))
            guard face.z > 0.99 else { continue }
            for k in 0..<3 {
                XCTAssertEqual(m.normals[3 * t + k].z, 1, accuracy: 1e-4, "every corner of a top-face triangle has the top's normal")
                topCorners += 1
            }
        }
        XCTAssertEqual(topCorners, 12, "four triangles in the top face")
        XCTAssertEqual(m.featureEdges.count, 12, "a box has twelve edges and no others: the diagonals inside a flat face are not edges")
    }

    func testACurvedSurfaceIsShadedSmoothAndItsCapsStayFlat() {
        let m = STLMesh(binary: MockShapes.extrude(ring(36, radius: 15), height: 10))!
        var sideChecked = 0, capChecked = 0
        for (p, n) in zip(m.positions, m.normals) {
            if abs(n.z) > 0.999 { capChecked += 1; continue }
            // a side corner: its normal points straight out from the axis, which is what makes a cylinder look round
            let radial = simd_normalize(SIMD3<Float>(p.x, p.y, 0))
            if simd_length(SIMD2(p.x, p.y)) > 14, abs(p.z) < 1e-4 || abs(p.z - 10) < 1e-4 {
                XCTAssertGreaterThan(simd_dot(radial, n), 0.995, "the side is smooth, so each corner points outwards")
                sideChecked += 1
            }
        }
        XCTAssertGreaterThan(sideChecked, 100)
        XCTAssertGreaterThan(capChecked, 100)
        // the rim where a flat top meets a round side is a real edge, and the 36 straight edges up the side are not
        let rim = m.featureEdges.filter { abs($0.0.z - $0.1.z) < 1e-4 }
        XCTAssertEqual(rim.count, 72, "36 round the top and 36 round the bottom")
        XCTAssertEqual(m.featureEdges.filter { abs($0.0.z - $0.1.z) > 1 }.count, 0, "no line up the smooth side")
    }

    func testACreaseAngleDecidesWhatIsSmooth() {
        // A 6-sided prism's faces meet at 60 degrees: a crease. A 36-sided one meets at 10: smooth.
        let hex = STLMesh(binary: MockShapes.extrude(ring(6, radius: 15), height: 10))!
        XCTAssertEqual(hex.featureEdges.filter { abs($0.0.z - $0.1.z) > 1 }.count, 6, "six vertical edges stay sharp")
        let soft = STLMesh(binary: MockShapes.extrude(ring(6, radius: 15), height: 10), creaseDegrees: 75)!
        XCTAssertEqual(soft.featureEdges.filter { abs($0.0.z - $0.1.z) > 1 }.count, 0, "raise the angle and they blend")
    }

    func testNormalsAreUnitLengthAndPointOutwards() {
        let m = STLMesh(binary: MockShapes.extrude(ring(24, radius: 12), height: 8))!
        let c = m.center
        for (p, n) in zip(m.positions, m.normals) {
            XCTAssertEqual(simd_length(n), 1, accuracy: 1e-4)
            XCTAssertGreaterThan(simd_dot(n, simd_normalize(p - c)), -0.01, "a normal that points inwards would light the model from behind")
        }
    }

    func testBadFilesAreRefusedNotRenderedAsNothing() {
        XCTAssertNil(STLMesh(binary: Data()))
        XCTAssertNil(STLMesh(binary: Data(count: 83)))
        XCTAssertNil(STLMesh(binary: Data("solid x\nendsolid x\n".utf8)), "an ASCII STL is not what the hub sends")
        var d = MockShapes.extrude([(0, 0), (10, 0), (0, 10)], height: 5)
        d.removeLast(1)
        XCTAssertNil(STLMesh(binary: d), "a file whose length does not match its own count")
        var nan = MockShapes.extrude([(0, 0), (10, 0), (0, 10)], height: 5)
        nan.replaceSubrange(96..<100, with: [0, 0, 0xC0, 0x7F])        // a NaN where a coordinate should be
        XCTAssertNil(STLMesh(binary: nan), "a non-finite coordinate would poison the camera's framing")
    }

    /// The Library's preview reads STL through Model I/O. Both readers must agree on what is in the file, or one of them is wrong.
    func testItAgreesWithModelIOAboutTheSizeOfTheSameFile() throws {
        let data = MockShapes.extrude(ring(36, radius: 15), height: 10)
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("stlmesh-\(UUID().uuidString).stl")
        try data.write(to: url)
        defer { try? FileManager.default.removeItem(at: url) }
        let asset = MDLAsset(url: url)
        XCTAssertGreaterThan(asset.count, 0)
        let bb = asset.boundingBox
        let m = try XCTUnwrap(STLMesh(binary: data))
        XCTAssertEqual(Double(bb.maxBounds.x - bb.minBounds.x), Double(m.size.x), accuracy: 0.01)
        XCTAssertEqual(Double(bb.maxBounds.y - bb.minBounds.y), Double(m.size.y), accuracy: 0.01)
        XCTAssertEqual(Double(bb.maxBounds.z - bb.minBounds.z), Double(m.size.z), accuracy: 0.01)
    }
}
