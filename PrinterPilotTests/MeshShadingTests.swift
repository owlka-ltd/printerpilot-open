import XCTest
import SceneKit
import simd
@testable import PrinterPilot

/// Smooth shading with a crease angle (the viewer drew flat-shaded, faceted blobs next to Bambu Handy).
final class MeshShadingTests: XCTestCase {
    private func data<T>(_ a: [T]) -> Data { a.withUnsafeBytes { Data($0) } }
    private func floats(_ d: Data) -> [Float] { d.withUnsafeBytes { Array($0.bindMemory(to: Float.self)) } }
    private func uints(_ d: Data) -> [UInt32] { d.withUnsafeBytes { Array($0.bindMemory(to: UInt32.self)) } }

    /// A UV sphere of radius 10: shared vertices, outward winding.
    private func sphere(rings: Int = 24, segs: Int = 32) -> (v: [Float], i: [UInt32]) {
        var v: [Float] = [0, 0, 10]
        for r in 1..<rings {
            let phi = Float.pi * Float(r) / Float(rings)
            for s in 0..<segs {
                let th = 2 * Float.pi * Float(s) / Float(segs)
                v += [10 * sin(phi) * cos(th), 10 * sin(phi) * sin(th), 10 * cos(phi)]
            }
        }
        v += [0, 0, -10]
        let south = UInt32(v.count / 3 - 1)
        func ring(_ r: Int, _ s: Int) -> UInt32 { UInt32(1 + (r - 1) * segs + (s % segs)) }
        var i: [UInt32] = []
        for s in 0..<segs { i += [0, ring(1, s), ring(1, s + 1)] }
        for r in 1..<(rings - 1) {
            for s in 0..<segs {
                i += [ring(r, s), ring(r + 1, s), ring(r + 1, s + 1), ring(r, s), ring(r + 1, s + 1), ring(r, s + 1)]
            }
        }
        for s in 0..<segs { i += [ring(rings - 1, s), south, ring(rings - 1, s + 1)] }
        return (v, i)
    }

    private let cubeV: [Float] = [0, 0, 0, 10, 0, 0, 10, 20, 0, 0, 20, 0, 0, 0, 30, 10, 0, 30, 10, 20, 30, 0, 20, 30]
    private let cubeI: [UInt32] = [0, 2, 1, 0, 3, 2, 4, 5, 6, 4, 6, 7, 0, 1, 5, 0, 5, 4, 1, 2, 6, 1, 6, 5, 2, 3, 7, 2, 7, 6, 3, 0, 4, 3, 4, 7]

    /// MUTATION: return zero normals (or skip the accumulation) and every dot product here is 0.
    func testASphereGetsSmoothRadialNormalsAndNoExtraVertices() throws {
        let s = sphere()
        let m = try XCTUnwrap(MeshShading.shade(positions: data(s.v), indices: data(s.i), vertexCount: s.v.count / 3, triangleCount: s.i.count / 3))
        XCTAssertEqual(m.vertexCount, s.v.count / 3, "a smooth surface costs no extra vertices")
        XCTAssertEqual(m.triangleCount, s.i.count / 3, "and the triangle count never changes")
        let p = floats(m.positions), n = floats(m.normals)
        XCTAssertEqual(n.count, p.count)
        for k in 0..<(p.count / 3) {
            let radial = simd_normalize(SIMD3(p[3 * k], p[3 * k + 1], p[3 * k + 2]))
            let normal = SIMD3(n[3 * k], n[3 * k + 1], n[3 * k + 2])
            XCTAssertEqual(simd_length(normal), 1, accuracy: 1e-3)
            XCTAssertGreaterThan(simd_dot(radial, normal), 0.98, "vertex \(k) leans along the surface, not off it")
        }
    }

    /// MUTATION: raise the crease angle to 180 and the cube's corners are blended into diagonals with 8 vertices; drop the vertex
    /// split and `vertexCount` stays 8.
    func testACubesEdgesStaySharpBecauseCornersAreSplitPerFace() throws {
        let m = try XCTUnwrap(MeshShading.shade(positions: data(cubeV), indices: data(cubeI), vertexCount: 8, triangleCount: 12))
        XCTAssertEqual(m.vertexCount, 24, "each corner is three vertices, one per face that meets there")
        XCTAssertEqual(m.triangleCount, 12)
        let n = floats(m.normals)
        for k in 0..<24 {
            let v = [abs(n[3 * k]), abs(n[3 * k + 1]), abs(n[3 * k + 2])]
            XCTAssertEqual(v.max() ?? 0, 1, accuracy: 1e-4, "every normal is a face's own normal, never a blend of two faces")
        }
        let idx = uints(m.indices)
        XCTAssertTrue(idx.allSatisfy { Int($0) < m.vertexCount })
        for t in 0..<12 {
            let a = Int(idx[3 * t]), b = Int(idx[3 * t + 1])
            XCTAssertEqual(n[3 * a], n[3 * b], accuracy: 1e-5)
            XCTAssertEqual(n[3 * a + 1], n[3 * b + 1], accuracy: 1e-5)
            XCTAssertEqual(n[3 * a + 2], n[3 * b + 2], accuracy: 1e-5)
        }
    }

    func testNormalsFaceOutwardForOutwardWinding() throws {
        let m = try XCTUnwrap(MeshShading.shade(positions: data(cubeV), indices: data(cubeI), vertexCount: 8, triangleCount: 12))
        let p = floats(m.positions), n = floats(m.normals)
        let centre = SIMD3<Float>(5, 10, 15)
        for k in 0..<24 {
            let out = SIMD3(p[3 * k], p[3 * k + 1], p[3 * k + 2]) - centre
            XCTAssertGreaterThan(simd_dot(out, SIMD3(n[3 * k], n[3 * k + 1], n[3 * k + 2])), 0)
        }
    }

    func testAPartWhoseArraysDoNotMatchItsCountsOrPointPastTheVerticesIsRefused() {
        XCTAssertNil(MeshShading.shade(positions: data(cubeV), indices: data(cubeI), vertexCount: 9, triangleCount: 12))
        XCTAssertNil(MeshShading.shade(positions: data(cubeV), indices: data(cubeI), vertexCount: 8, triangleCount: 11))
        var bad = cubeI; bad[5] = 8
        XCTAssertNil(MeshShading.shade(positions: data(cubeV), indices: data(bad), vertexCount: 8, triangleCount: 12))
        XCTAssertNil(MeshShading.shade(positions: Data(), indices: Data(), vertexCount: 0, triangleCount: 0))
    }

    func testADegenerateTriangleDoesNotPoisonItsNeighboursNormals() throws {
        let v = cubeV + [0, 0, 0]
        let i = cubeI + [0, 8, 8]
        let m = try XCTUnwrap(MeshShading.shade(positions: data(v), indices: data(i), vertexCount: 9, triangleCount: 13))
        XCTAssertTrue(floats(m.normals).allSatisfy { $0.isFinite })
    }

    /// MUTATION: build the geometry without the `.normal` source and SceneKit lights every triangle flat again.
    func testTheSceneGeometryCarriesTheNormals() throws {
        let part = ModelPreview3MF.Part(colour: "#D4B1DD", vertexCount: 8, triangleCount: 12, vertices: data(cubeV), indices: data(cubeI))
        let g = try XCTUnwrap(ColouredModelScene.geometry(for: part))
        let normals = g.sources(for: .normal)
        XCTAssertEqual(normals.count, 1)
        XCTAssertEqual(normals.first?.vectorCount, g.sources(for: .vertex).first?.vectorCount)
        XCTAssertEqual(g.elements.first?.primitiveCount, 12)
    }
}
