import Foundation
import simd

/// A binary STL turned into what a renderer wants: positions, SMOOTH-WHERE-IT-SHOULD-BE normals, and the sharp edges.
///
/// WHY THE APP READS THE FILE ITSELF. Model I/O reads an STL fine (the Library's preview uses it, and
/// `STLMeshTests` checks the two agree on size) but an STL is a bag of triangles that share no vertices, so Model I/O
/// shades every one flat and a cylinder looks like a prism. A CAD viewer shades a curved surface smooth and a crease
/// sharp. That needs the triangles welded together and a normal chosen per corner: smooth across a gentle bend, split at a
/// crease. Both steps are here, in plain Swift on plain arrays, so they run in a unit test with no GPU.
///
/// COORDINATES ARE THE HUB'S: millimetres, X to the right, Y away from you, Z up. Turning that into a renderer's
/// Y-up space is the viewer's job, not this file's.
struct STLMesh {
    /// Three per triangle, in file order.
    private(set) var positions: [SIMD3<Float>] = []
    /// One per corner, parallel to `positions`.
    private(set) var normals: [SIMD3<Float>] = []
    /// Pairs of ends of every edge where two faces meet at more than `creaseDegrees`, or where the surface just stops.
    private(set) var featureEdges: [(SIMD3<Float>, SIMD3<Float>)] = []
    private(set) var minimum = SIMD3<Float>(repeating: .infinity)
    private(set) var maximum = SIMD3<Float>(repeating: -.infinity)

    var triangleCount: Int { positions.count / 3 }
    var size: SIMD3<Float> { maximum - minimum }
    var center: SIMD3<Float> { (maximum + minimum) / 2 }

    /// Faces meeting at less than this angle are drawn as one smooth surface; at more, as an edge.
    static let creaseDegrees: Float = 32
    /// A mesh bigger than this is refused: a preview is light by construction, and a surprise is a bug to see, not hang on.
    static let maxTriangles = 200_000

    init?(binary data: Data, creaseDegrees: Float = STLMesh.creaseDegrees) {
        guard data.count >= 84 else { return nil }
        let n = Int(data.withUnsafeBytes { $0.loadUnaligned(fromByteOffset: 80, as: UInt32.self) }.littleEndian)
        guard n > 0, n <= Self.maxTriangles, data.count == 84 + 50 * n else { return nil }

        var pos = [SIMD3<Float>](); pos.reserveCapacity(3 * n)
        data.withUnsafeBytes { raw in
            func f(_ off: Int) -> Float { Float(bitPattern: raw.loadUnaligned(fromByteOffset: off, as: UInt32.self).littleEndian) }
            for t in 0..<n {
                let base = 84 + 50 * t + 12
                for k in 0..<3 { pos.append(SIMD3(f(base + 12 * k), f(base + 12 * k + 4), f(base + 12 * k + 8))) }
            }
        }
        guard pos.allSatisfy({ $0.x.isFinite && $0.y.isFinite && $0.z.isFinite }) else { return nil }
        for p in pos { minimum = simd_min(minimum, p); maximum = simd_max(maximum, p) }
        positions = pos

        // Weld: corners within a tenth of a micron are one vertex.
        var ids: [SIMD3<Int32>: Int] = [:]
        var corner = [Int](repeating: 0, count: pos.count)
        for (i, p) in pos.enumerated() {
            let key = SIMD3<Int32>(Int32((p.x * 1e4).rounded()), Int32((p.y * 1e4).rounded()), Int32((p.z * 1e4).rounded()))
            if let id = ids[key] { corner[i] = id } else { let id = ids.count; ids[key] = id; corner[i] = id }
        }

        // Face normals, left unnormalised so a big face outweighs a sliver when they are summed at a vertex.
        var faceN = [SIMD3<Float>](repeating: .zero, count: n)
        var unit = [SIMD3<Float>](repeating: .zero, count: n)
        for t in 0..<n {
            let c = simd_cross(pos[3 * t + 1] - pos[3 * t], pos[3 * t + 2] - pos[3 * t])
            faceN[t] = c
            let l = simd_length(c)
            unit[t] = l > 1e-12 ? c / l : .zero
        }
        var around = [[Int]](repeating: [], count: ids.count)
        for t in 0..<n { for k in 0..<3 { around[corner[3 * t + k]].append(t) } }

        let cosCrease = cos(creaseDegrees * .pi / 180)
        var nrm = [SIMD3<Float>](repeating: .zero, count: pos.count)
        for t in 0..<n {
            for k in 0..<3 {
                var sum = SIMD3<Float>.zero
                for u in around[corner[3 * t + k]] where simd_dot(unit[t], unit[u]) >= cosCrease { sum += faceN[u] }
                let l = simd_length(sum)
                nrm[3 * t + k] = l > 1e-12 ? sum / l : unit[t]
            }
        }
        normals = nrm

        // Sharp edges: an edge shared by one face, or by two that meet at more than the crease angle.
        var edgeFaces: [SIMD2<Int>: [Int]] = [:]
        for t in 0..<n {
            for k in 0..<3 {
                let a = corner[3 * t + k], b = corner[3 * t + (k + 1) % 3]
                if a == b { continue }
                edgeFaces[SIMD2(Swift.min(a, b), Swift.max(a, b)), default: []].append(t)
            }
        }
        var edges: [(SIMD3<Float>, SIMD3<Float>)] = []
        var firstCorner = [Int](repeating: -1, count: ids.count)
        for i in 0..<pos.count where firstCorner[corner[i]] < 0 { firstCorner[corner[i]] = i }
        for (e, faces) in edgeFaces {
            let sharp: Bool
            if faces.count == 2 { sharp = simd_dot(unit[faces[0]], unit[faces[1]]) < cosCrease } else { sharp = true }
            if sharp { edges.append((pos[firstCorner[e.x]], pos[firstCorner[e.y]])) }
        }
        featureEdges = edges
    }
}
