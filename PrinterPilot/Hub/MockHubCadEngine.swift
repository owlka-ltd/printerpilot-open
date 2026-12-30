import Foundation
import simd

/// THE DEMO MAC'S DESIGN ENGINE FOR A LIST OF STEPS. It is NOT the real kernel. It fills a grid with each step's solid in order
/// (an `add` fills, a `cut` empties) and draws the boundary, so the demo shows a real box with a real hole cut through it and
/// the app's screens can be driven and tested with no Mac. Rounded edges, bevels and lettering are accepted and ignored here.
///
/// It refuses the way the hub does, with the hub's own sentences copied from `cad/schema.py`, so the screens that show a
/// refusal are exercised with the real words.
enum MockCadEngine {
    struct Refusal: Error { let message: String; var step: String? = nil }

    private struct Solid {
        let lo: SIMD3<Double>, hi: SIMD3<Double>
        let cut: Bool
        let contains: (SIMD3<Double>) -> Bool
    }

    private static func n(_ v: Any?, _ d: Double = 0) -> Double { (v as? NSNumber)?.doubleValue ?? d }
    private static func vec(_ v: Any?, _ d: [Double]) -> [Double] {
        guard let a = v as? [Any] else { return d }
        let out = a.map { n($0) }
        return out.count == d.count ? out : d
    }

    static func build(part: [String: Any]) throws -> Data {
        let ops = part["ops"] as? [[String: Any]] ?? []
        guard !ops.isEmpty else { throw Refusal(message: "The part has no steps, so there is nothing to build.") }
        if let first = ops.first, ["fillet", "chamfer", "emboss_text", "emboss_image"].contains(first["op"] as? String ?? "") || first["mode"] as? String == "cut" {
            throw Refusal(message: "The first step has to make something solid; it cannot round, cut or letter a part that does not exist yet.")
        }
        // A design that starts from a model (the hub's `mesh` step): first only, and no rounding, bevelling or hollowing after it,
        // in the hub's own words (cad/schema.py).
        for (i, o) in ops.enumerated() {
            let id = o["id"] as? String ?? "step", op = o["op"] as? String ?? ""
            if op == "mesh", i > 0 {
                throw Refusal(message: "The step '\(id)' (a model you already have): a design can start from a model you already have only as its FIRST step.", step: id)
            }
            if ops.first?["op"] as? String == "mesh", ["fillet", "chamfer", "hollow"].contains(op) {
                throw Refusal(message: "The step '\(id)': rounding edges, bevelling edges and hollowing work on shapes made here, but not on a model you started from, which is made of many small flat triangles with no edges or faces to pick. Holes, added shapes, lettering, pictures, copies and mirroring all work on it.", step: id)
            }
        }
        var solids: [Solid] = []
        for o in ops {
            let id = o["id"] as? String ?? "step", op = o["op"] as? String ?? ""
            let cut = o["mode"] as? String == "cut"
            let at = vec(o["at"], [0, 0, 0]), rot = n(o["rotate_z"]) * .pi / 180
            let a = SIMD3(at[0], at[1], at[2])
            func local(_ p: SIMD3<Double>) -> SIMD3<Double> {
                let d = p - a
                let c = cos(-rot), s = sin(-rot)
                return SIMD3(d.x * c - d.y * s, d.x * s + d.y * c, d.z)
            }
            func box(_ sx: Double, _ sy: Double, _ sz: Double, _ keep: @escaping (SIMD3<Double>) -> Bool = { _ in true }) -> Solid {
                let r = abs(sx * cos(rot)) + abs(sy * sin(rot)), q = abs(sx * sin(rot)) + abs(sy * cos(rot))
                return Solid(lo: SIMD3(a.x - r / 2, a.y - q / 2, a.z), hi: SIMD3(a.x + r / 2, a.y + q / 2, a.z + sz), cut: cut) { p in
                    let l = local(p)
                    return abs(l.x) <= sx / 2 && abs(l.y) <= sy / 2 && l.z >= 0 && l.z <= sz && keep(l)
                }
            }
            switch op {
            case "box":
                let s = vec(o["size"], [20, 20, 20]); solids.append(box(s[0], s[1], s[2]))
            case "cylinder":
                let d = n(o["diameter"], 20), h = n(o["height"], 20)
                solids.append(Solid(lo: SIMD3(a.x - d / 2, a.y - d / 2, a.z), hi: SIMD3(a.x + d / 2, a.y + d / 2, a.z + h), cut: cut) { p in
                    hypot(p.x - a.x, p.y - a.y) <= d / 2 && p.z >= a.z && p.z <= a.z + h
                })
            case "prism":
                let h = n(o["height"], 10)
                let pts = try outline(o["profile"], id: id)
                let xs = pts.map(\.0), ys = pts.map(\.1)
                let ext = max(abs(xs.min()!), abs(xs.max()!), abs(ys.min()!), abs(ys.max()!))
                solids.append(Solid(lo: SIMD3(a.x - ext, a.y - ext, a.z), hi: SIMD3(a.x + ext, a.y + ext, a.z + h), cut: cut) { p in
                    let l = local(p)
                    return l.z >= 0 && l.z <= h && inside(pts, l.x, l.y)
                })
            case "tray":
                let s = vec(o["size"], [60, 40, 15]), w = n(o["wall"], 2), f = n(o["floor"], 2)
                solids.append(box(s[0], s[1], s[2]) { l in !(abs(l.x) < s[0] / 2 - w && abs(l.y) < s[1] / 2 - w && l.z > f) })
            case "pot":
                let d = n(o["outer_diameter"], 40), h = n(o["height"], 40), w = n(o["wall"], 2), f = n(o["floor"], 2)
                solids.append(Solid(lo: SIMD3(a.x - d / 2, a.y - d / 2, a.z), hi: SIMD3(a.x + d / 2, a.y + d / 2, a.z + h), cut: cut) { p in
                    let r = hypot(p.x - a.x, p.y - a.y)
                    return r <= d / 2 && p.z >= a.z && p.z <= a.z + h && !(r < d / 2 - w && p.z > a.z + f)
                })
            case "divider":
                solids.append(box(n(o["length"], 40), n(o["thickness"], 2), n(o["height"], 20)))
            case "shape":
                let size = shapeSize(o["kind"] as? String ?? "", o["params"] as? [String: Any] ?? [:])
                solids.append(box(size[0], size[1], size[2]))
            case "mesh":
                // The demo Mac's stand-in for the customer's model: a 40 x 30 x 20 mm block, at its scale.
                let k = n(o["scale"], 1)
                solids.append(box(40 * k, 30 * k, 20 * k))
            case "logo":
                // The demo's stand-in for a multicolour logo: a flat plate the logo's width, three fifths as deep, backing plus colour.
                let w = n(o["width"], 60), t = n(o["base"], 1.2) + n(o["height"], 0.6)
                solids.append(box(w, w * 0.6, t))
            case "extrude", "revolve":
                // A constrained sketch: its closed outlines, solved as stored, stood up (extrude) or spun round (revolve).
                guard let sk = CadSketch(CadValue(json: o["sketch"])) else {
                    throw Refusal(message: "The step '\(id)': the sketch could not be read.", step: id)
                }
                let loops = CadSketchOutlines.loops(sk)
                guard !loops.isEmpty else {
                    throw Refusal(message: "The step '\(id)': in the sketch, there is no closed outline to build. Join the ends of the lines.", step: id)
                }
                let all = loops.flatMap { $0 }
                let ext = all.map { max(abs($0.x), abs($0.y)) }.max() ?? 1
                if op == "extrude" {
                    let h = n(o["height"], 10)
                    solids.append(Solid(lo: SIMD3(a.x - ext, a.y - ext, a.z), hi: SIMD3(a.x + ext, a.y + ext, a.z + h), cut: cut) { p in
                        let l = local(p)
                        return l.z >= 0 && l.z <= h && CadSketchOutlines.inside(SIMD2(l.x, l.y), loops)
                    })
                } else {
                    let top = all.map(\.y).max() ?? 1, rmax = all.map(\.x).max() ?? 1
                    let sweep = n(o["angle"], 360) * .pi / 180
                    solids.append(Solid(lo: SIMD3(a.x - rmax, a.y - rmax, a.z), hi: SIMD3(a.x + rmax, a.y + rmax, a.z + top), cut: cut) { p in
                        let l = local(p)
                        var t = atan2(l.y, l.x); if t < 0 { t += 2 * .pi }
                        return t <= sweep + 1e-9 && CadSketchOutlines.inside(SIMD2(hypot(l.x, l.y), l.z), loops)
                    })
                }
            case "loft":
                // The demo's loft: the bottom outline in the lower half and the top one in the upper half (a real Mac blends them).
                guard let b = CadSketch(CadValue(json: o["bottom"])), let t = CadSketch(CadValue(json: o["top"])) else {
                    throw Refusal(message: "The step '\(id)': the outlines could not be read.", step: id)
                }
                let lb = CadSketchOutlines.loops(b), lt = CadSketchOutlines.loops(t)
                guard lb.count == 1, lt.count == 1 else {
                    throw Refusal(message: "The step '\(id)': each outline must be exactly one closed outline.", step: id)
                }
                let h = n(o["height"], 30)
                let ext = (lb[0] + lt[0]).map { max(abs($0.x), abs($0.y)) }.max() ?? 1
                solids.append(Solid(lo: SIMD3(a.x - ext, a.y - ext, a.z), hi: SIMD3(a.x + ext, a.y + ext, a.z + h), cut: cut) { p in
                    let l = local(p)
                    guard l.z >= 0, l.z <= h else { return false }
                    return CadSketchOutlines.inside(SIMD2(l.x, l.y), l.z < h / 2 ? lb : lt)
                })
            case "sweep":
                // The demo's sweep: a round tube as wide as the profile, along the path drawn from the front (across, up).
                guard let pr = CadSketch(CadValue(json: o["profile"])), let pa = CadSketch(CadValue(json: o["path"])),
                      let pb = pr.bounds else {
                    throw Refusal(message: "The step '\(id)': the profile or the path could not be read.", step: id)
                }
                let r = max(pb.max.x - pb.min.x, pb.max.y - pb.min.y) / 2
                var segs: [(SIMD2<Double>, SIMD2<Double>)] = []
                for e in pa.entities {
                    if e.type == "line", let ends = pa.ends(e.id) { segs.append(ends) }
                    if e.type == "arc", let pts = CadSketchOutlines.arcPath(pa, e, 24) { for i in 1..<pts.count { segs.append((pts[i - 1], pts[i])) } }
                }
                guard !segs.isEmpty else { throw Refusal(message: "The step '\(id)': the path has nothing drawn.", step: id) }
                let all = segs.flatMap { [$0.0, $0.1] }
                let lo = all.reduce(SIMD2(Double.infinity, .infinity)) { simd_min($0, $1) } - r
                let hi = all.reduce(SIMD2(-Double.infinity, -.infinity)) { simd_max($0, $1) } + r
                solids.append(Solid(lo: SIMD3(a.x + lo.x, a.y - r, a.z + lo.y), hi: SIMD3(a.x + hi.x, a.y + r, a.z + hi.y), cut: cut) { p in
                    let q = SIMD2(p.x - a.x, p.z - a.z), dy = p.y - a.y
                    return segs.contains { s in
                        let d = s.1 - s.0, l2 = max(simd_length_squared(d), 1e-12)
                        let t = max(0, min(1, simd_dot(q - s.0, d) / l2))
                        let c = s.0 + d * t
                        return simd_length_squared(q - c) + dy * dy <= r * r
                    }
                })
            case "emboss_text":
                if (o["text"] as? String ?? "").trimmingCharacters(in: .whitespaces).isEmpty {
                    throw Refusal(message: "The step '\(id)' (raised or engraved lettering): the lettering cannot be empty.", step: id)
                }
            default: break                                              // fillet, chamfer, emboss_image: not drawn by the demo
            }
        }
        return try mesh(solids)
    }

    private static func shapeSize(_ kind: String, _ params: [String: Any]) -> [Double] {
        if let d = try? MockShapes.mesh(kind: kind, params: params), let s = STLStats(binary: d) { return s.size }
        return [20, 20, 20]
    }

    private static func outline(_ profile: Any?, id: String) throws -> [(Double, Double)] {
        let p = profile as? [String: Any] ?? [:]
        switch p["kind"] as? String {
        case "polygon":
            let pts = (p["points"] as? [Any] ?? []).compactMap { v -> (Double, Double)? in
                guard let a = v as? [Any], a.count == 2 else { return nil }
                return (n(a[0]), n(a[1]))
            }
            guard pts.count >= 3 else {
                throw Refusal(message: "The step '\(id)' (a flat shape stood up into a solid): the outline needs between 3 and 64 corner points, each given as two numbers.")
            }
            return pts
        case "regular_polygon":
            let sides = max(3, Int(n(p["sides"], 6))), r = n(p["diameter"], 30) / 2
            return (0..<sides).map { i in let t = 2 * Double.pi * Double(i) / Double(sides); return (r * cos(t), r * sin(t)) }
        case "rounded_rect":
            let w = n(p["width"], 30) / 2, d = n(p["depth"], 20) / 2
            return [(-w, -d), (w, -d), (w, d), (-w, d)]
        default:
            throw Refusal(message: "The step '\(id)' (a flat shape stood up into a solid): the outline must be one of: a list of corner points, a regular many-sided shape, or a rounded rectangle.")
        }
    }

    private static func inside(_ pts: [(Double, Double)], _ x: Double, _ y: Double) -> Bool {
        var c = false
        var j = pts.count - 1
        for i in pts.indices {
            if (pts[i].1 > y) != (pts[j].1 > y), x < (pts[j].0 - pts[i].0) * (y - pts[i].1) / (pts[j].1 - pts[i].1) + pts[i].0 { c.toggle() }
            j = i
        }
        return c
    }

    private static func mesh(_ solids: [Solid]) throws -> Data {
        let adds = solids.filter { !$0.cut }
        var lo = SIMD3<Double>(repeating: .infinity), hi = SIMD3<Double>(repeating: -.infinity)
        for s in adds { lo = simd_min(lo, s.lo); hi = simd_max(hi, s.hi) }
        let ext = hi - lo
        let cell = max(ext.x, ext.y, ext.z) / 64
        guard cell.isFinite, cell > 0 else { throw Refusal(message: "The part has no volume.") }
        let nx = Int((ext.x / cell).rounded(.up)), ny = Int((ext.y / cell).rounded(.up)), nz = Int((ext.z / cell).rounded(.up))
        var grid = [Bool](repeating: false, count: nx * ny * nz)
        func idx(_ x: Int, _ y: Int, _ z: Int) -> Int { (z * ny + y) * nx + x }
        for z in 0..<nz { for y in 0..<ny { for x in 0..<nx {
            let p = SIMD3(lo.x + (Double(x) + 0.5) * cell, lo.y + (Double(y) + 0.5) * cell, lo.z + (Double(z) + 0.5) * cell)
            var on = false
            for s in solids where s.contains(p) { on = !s.cut }
            grid[idx(x, y, z)] = on
        } } }
        func solid(_ x: Int, _ y: Int, _ z: Int) -> Bool { x >= 0 && y >= 0 && z >= 0 && x < nx && y < ny && z < nz && grid[idx(x, y, z)] }
        var tris: [[SIMD3<Float>]] = []
        func quad(_ a: SIMD3<Float>, _ b: SIMD3<Float>, _ c: SIMD3<Float>, _ d: SIMD3<Float>) { tris.append([a, b, c]); tris.append([a, c, d]) }
        let c = Float(cell), o = SIMD3<Float>(Float(lo.x), Float(lo.y), Float(lo.z))
        for z in 0..<nz { for y in 0..<ny { for x in 0..<nx where grid[idx(x, y, z)] {
            let p = o + SIMD3(Float(x), Float(y), Float(z)) * c
            let x0 = p.x, x1 = p.x + c, y0 = p.y, y1 = p.y + c, z0 = p.z, z1 = p.z + c
            if !solid(x - 1, y, z) { quad(SIMD3(x0, y0, z0), SIMD3(x0, y0, z1), SIMD3(x0, y1, z1), SIMD3(x0, y1, z0)) }
            if !solid(x + 1, y, z) { quad(SIMD3(x1, y0, z0), SIMD3(x1, y1, z0), SIMD3(x1, y1, z1), SIMD3(x1, y0, z1)) }
            if !solid(x, y - 1, z) { quad(SIMD3(x0, y0, z0), SIMD3(x1, y0, z0), SIMD3(x1, y0, z1), SIMD3(x0, y0, z1)) }
            if !solid(x, y + 1, z) { quad(SIMD3(x0, y1, z0), SIMD3(x0, y1, z1), SIMD3(x1, y1, z1), SIMD3(x1, y1, z0)) }
            if !solid(x, y, z - 1) { quad(SIMD3(x0, y0, z0), SIMD3(x0, y1, z0), SIMD3(x1, y1, z0), SIMD3(x1, y0, z0)) }
            if !solid(x, y, z + 1) { quad(SIMD3(x0, y0, z1), SIMD3(x1, y0, z1), SIMD3(x1, y1, z1), SIMD3(x0, y1, z1)) }
        } } }
        guard !tris.isEmpty else { throw Refusal(message: "Nothing is left of the part: the cuts take all of it away.") }
        var d = Data(count: 80)
        var count = UInt32(tris.count).littleEndian
        withUnsafeBytes(of: &count) { d.append(contentsOf: $0) }
        for t in tris {
            let nrm = simd_normalize(simd_cross(t[1] - t[0], t[2] - t[0]))
            for vec in [nrm] + t { for comp in [vec.x, vec.y, vec.z] { var bits = comp.bitPattern.littleEndian; withUnsafeBytes(of: &bits) { d.append(contentsOf: $0) } } }
            d.append(contentsOf: [0, 0])
        }
        return d
    }
}
