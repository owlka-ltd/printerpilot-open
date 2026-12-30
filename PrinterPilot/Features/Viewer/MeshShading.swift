import Foundation
import simd

/// SMOOTH SHADING FOR THE MODEL VIEWER.
///
/// The 3D view was "woeful" next to Bambu Handy on the same dragon. The hub sends positions and triangle indices only, and the
/// viewer gave SceneKit no normals, so every triangle lit flat and a dense scaly mesh read as faceted blobs. This builds a normal
/// for every vertex, with a CREASE ANGLE: a corner takes the (angle-weighted) average of the faces around it that lean less than
/// `creaseDegrees` from its own face, and a face that leans more than that is not blended in. Scales and rounded forms come out
/// smooth, and a cube's edge stays sharp.
///
/// A vertex that sits on a crease is split: one copy per smooth group, each with its own normal, so a sharp edge costs a few
/// extra vertices and a smooth surface costs none. The triangle count never changes.
///
/// Pure data in, pure data out, no SceneKit: it runs on a background thread and is tested without a view.
struct ShadedMesh: Equatable {
    /// little-endian float32 x, y, z triples (the file's vertices, then one extra copy per split).
    let positions: Data
    /// little-endian float32 unit normals, one per position.
    let normals: Data
    /// little-endian uint32 triples.
    let indices: Data
    let vertexCount: Int
    let triangleCount: Int
}

enum MeshShading {
    /// Faces that lean more than this from each other are a deliberate edge and are not blended. 40 degrees keeps a scale's
    /// ridge crisp and a sphere smooth; Bambu Studio's own viewer uses about the same.
    static let creaseDegrees: Float = 40

    /// nil when the arrays do not match the counts they claim, or an index points past the vertices (a bad part is dropped,
    /// never drawn as garbage and never a crash).
    static func shade(positions: Data, indices: Data, vertexCount: Int, triangleCount: Int,
                      creaseDegrees: Float = MeshShading.creaseDegrees) -> ShadedMesh? {
        guard vertexCount > 0, triangleCount > 0,
              positions.count == vertexCount * 12, indices.count == triangleCount * 12 else { return nil }
        let nTri = triangleCount, nVert = vertexCount
        var pos = [Float](repeating: 0, count: nVert * 3)
        pos.withUnsafeMutableBytes { positions.copyBytes(to: $0) }
        var idx = [UInt32](repeating: 0, count: nTri * 3)
        idx.withUnsafeMutableBytes { indices.copyBytes(to: $0) }
        for i in idx where i >= UInt32(nVert) { return nil }
        let cosCrease = cos(creaseDegrees * .pi / 180)

        // Face normals, and the angle each face makes at each of its three corners (the weight of its vote there).
        var faceN = [Float](repeating: 0, count: nTri * 3)
        var cornerW = [Float](repeating: 0, count: nTri * 3)
        pos.withUnsafeBufferPointer { p in
            func v(_ i: UInt32) -> SIMD3<Float> { let o = Int(i) * 3; return SIMD3(p[o], p[o + 1], p[o + 2]) }
            for t in 0..<nTri {
                let a = v(idx[3 * t]), b = v(idx[3 * t + 1]), c = v(idx[3 * t + 2])
                let ab = b - a, ac = c - a, bc = c - b
                let n = simd_cross(ab, ac)
                let len = simd_length(n)
                guard len.isFinite, len > 1e-20 else { continue }        // a sliver votes for nothing
                let u = n / len
                faceN[3 * t] = u.x; faceN[3 * t + 1] = u.y; faceN[3 * t + 2] = u.z
                func angle(_ x: SIMD3<Float>, _ y: SIMD3<Float>) -> Float {
                    let d = simd_length(x) * simd_length(y)
                    return d > 0 ? acos(min(max(simd_dot(x, y) / d, -1), 1)) : 0
                }
                cornerW[3 * t] = angle(ab, ac)
                cornerW[3 * t + 1] = angle(-ab, bc)
                cornerW[3 * t + 2] = angle(-ac, -bc)
            }
        }

        // The corners around each vertex, as a flat list per vertex (CSR).
        var start = [Int32](repeating: 0, count: nVert + 1)
        for i in idx { start[Int(i) + 1] += 1 }
        for v in 0..<nVert { start[v + 1] += start[v] }
        var fill = start
        var around = [Int32](repeating: 0, count: nTri * 3)
        for c in 0..<(nTri * 3) {
            let v = Int(idx[c]); around[Int(fill[v])] = Int32(c); fill[v] += 1
        }

        // Smooth groups per vertex. Group 0 reuses the vertex itself; each further group is appended as a new vertex.
        var nrm = [Float](repeating: 0, count: nVert * 3)
        var extraPos: [Float] = [], extraNrm: [Float] = []
        var newIndex = idx
        var repN: [SIMD3<Float>] = [], sum: [SIMD3<Float>] = [], outIndex: [Int] = [], cornerGroup: [Int] = []
        for v in 0..<nVert {
            repN.removeAll(keepingCapacity: true); sum.removeAll(keepingCapacity: true); outIndex.removeAll(keepingCapacity: true); cornerGroup.removeAll(keepingCapacity: true)
            let lo = Int(start[v]), hi = Int(start[v + 1])
            for k in lo..<hi {
                let c = Int(around[k]), t = c / 3
                let fn = SIMD3<Float>(faceN[3 * t], faceN[3 * t + 1], faceN[3 * t + 2])
                if fn == .zero { cornerGroup.append(-1); continue }
                var g = -1
                for j in 0..<repN.count where simd_dot(repN[j], fn) >= cosCrease { g = j; break }
                if g < 0 { g = repN.count; repN.append(fn); sum.append(.zero) }
                sum[g] += fn * max(cornerW[c], 1e-4)
                cornerGroup.append(g)
            }
            let groups = max(repN.count, 1)
            for g in 0..<groups {
                let s = g < sum.count ? sum[g] : .zero
                let l = simd_length(s)
                let n = l > 1e-12 ? s / l : SIMD3<Float>(0, 0, 1)
                if g == 0 {
                    nrm[3 * v] = n.x; nrm[3 * v + 1] = n.y; nrm[3 * v + 2] = n.z
                    outIndex.append(v)
                } else {
                    outIndex.append(nVert + extraNrm.count / 3)
                    extraNrm.append(contentsOf: [n.x, n.y, n.z])
                    extraPos.append(contentsOf: [pos[3 * v], pos[3 * v + 1], pos[3 * v + 2]])
                }
            }
            if groups > 1 {
                for k in lo..<hi {
                    let g = cornerGroup[k - lo]
                    newIndex[Int(around[k])] = UInt32(g <= 0 ? v : outIndex[g])
                }
            }
        }
        let total = nVert + extraNrm.count / 3
        func data(_ a: [Float], _ b: [Float]) -> Data {
            var d = Data(capacity: (a.count + b.count) * 4)
            for arr in [a, b] { arr.withUnsafeBytes { d.append(contentsOf: $0) } }
            return d
        }
        return ShadedMesh(positions: data(pos, extraPos), normals: data(nrm, extraNrm),
                          indices: newIndex.withUnsafeBytes { Data($0) },
                          vertexCount: total, triangleCount: nTri)
    }
}
