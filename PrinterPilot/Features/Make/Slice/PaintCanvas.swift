import SceneKit
import UIKit

/// THE PAINT AS THE PHONE DRAWS IT (PLAN C3), on the hub's preview of the model (`POST /v1/preview/model`, plate millimetres).
///
/// A stroke is a run of balls of paint ("dabs") along the finger's path, spaced at most half the brush radius apart so the
/// line has no gaps. A triangle of the preview that a brush covers only partly is cut in four at its edge midpoints near the
/// brush's edge, the same way the hub cuts the real mesh (`hub/printerpilot_hub/slicer/paint.py`), so what is drawn follows
/// the brush rather than the preview's triangles. Later dabs paint over earlier ones; Erase takes paint off. Each kind
/// (supports, seam) is its own layer, as in OrcaSlicer.
///
/// What is drawn is a PREVIEW of the paint: the hub paints the file's own triangles with the same strokes, and a simplified
/// preview of a very detailed model sits a little off the true surface. The brush is a ball, so a small offset is absorbed.
struct PaintCanvas {
    struct Dab: Equatable {
        var centre: SIMD3<Float>
        var radius: Float
        var state: UInt8
        var order: Int
    }

    typealias Tri = (SIMD3<Float>, SIMD3<Float>, SIMD3<Float>)

    /// The preview's triangles, flat.
    private(set) var tris: [Tri] = []
    private var triGrid: [SIMD3<Int32>: [Int]] = [:]
    private var bigTris: [Int] = []
    private let cell: Float
    /// Bigger than this, a preview triangle is cut down for drawing; never smaller than this.
    static let maxDepth = 7
    static let minLeafMm: Float = 0.3

    private(set) var strokes: [PaintStroke] = []
    private var dabs: [PaintKind: [Dab]] = [:]
    /// For each kind, the painted pieces of each touched triangle: (corners, state). State 0 pieces are not kept.
    private(set) var pieces: [PaintKind: [Int: [(Tri, UInt8)]]] = [:]
    /// Bumped on every change, so the scene redraws the overlay only when it changed.
    private(set) var version = 0

    init(preview: ModelPreview3MF) {
        var all: [Tri] = []
        for part in preview.parts {
            let n = part.vertexCount, t = part.triangleCount
            guard part.vertices.count >= n * 12, part.indices.count >= t * 12 else { continue }
            let v: [Float] = part.vertices.withUnsafeBytes { Array($0.bindMemory(to: Float.self).prefix(n * 3)) }
            let ix: [UInt32] = part.indices.withUnsafeBytes { Array($0.bindMemory(to: UInt32.self).prefix(t * 3)) }
            func p(_ i: UInt32) -> SIMD3<Float>? {
                let k = Int(i)
                return k < n ? SIMD3(v[3 * k], v[3 * k + 1], v[3 * k + 2]) : nil
            }
            for j in 0..<t {
                if let a = p(ix[3 * j]), let b = p(ix[3 * j + 1]), let c = p(ix[3 * j + 2]) { all.append((a, b, c)) }
            }
        }
        self.init(triangles: all)
    }

    init(triangles: [Tri]) {
        tris = triangles
        var lo = SIMD3<Float>(repeating: .greatestFiniteMagnitude), hi = -lo
        for t in triangles { for q in [t.0, t.1, t.2] { lo = simd_min(lo, q); hi = simd_max(hi, q) } }
        let diag = triangles.isEmpty ? 100 : simd_length(hi - lo)
        cell = max(1, diag / 48)
        for (i, t) in triangles.enumerated() {
            let a = Self.key(simd_min(simd_min(t.0, t.1), t.2), cell), b = Self.key(simd_max(simd_max(t.0, t.1), t.2), cell)
            let span = (b &- a) &+ 1
            if Int(span.x) * Int(span.y) * Int(span.z) > 64 { bigTris.append(i); continue }
            for x in a.x...b.x { for y in a.y...b.y { for z in a.z...b.z { triGrid[SIMD3(x, y, z), default: []].append(i) } } }
        }
    }

    private static func key(_ p: SIMD3<Float>, _ cell: Float) -> SIMD3<Int32> {
        SIMD3(Int32((p.x / cell).rounded(.down)), Int32((p.y / cell).rounded(.down)), Int32((p.z / cell).rounded(.down)))
    }

    var isEmpty: Bool { strokes.isEmpty }
    var triangleCount: Int { tris.count }

    // MARK: Strokes

    /// The points of a drag from `a` to `b` (both on the model), spaced at most half the radius apart. `b` is always the last.
    static func dabPoints(from a: SIMD3<Double>, to b: SIMD3<Double>, radius: Double) -> [SIMD3<Double>] {
        let d = simd_length(b - a)
        let step = max(radius / 2, 0.05)
        let n = Int((d / step).rounded(.up))
        guard n > 1 else { return [b] }
        return (1...n).map { a + (b - a) * (Double($0) / Double(n)) }
    }

    /// A finger that jumps further than this between two hits has left the model and come back somewhere else (or crossed
    /// a gap): the two are not joined, so no paint lands in the air between them.
    static func joins(_ a: SIMD3<Double>, _ b: SIMD3<Double>, radius: Double) -> Bool { simd_length(b - a) <= max(4 * radius, 2) }

    /// `filament`: the colour brush's filament (1 = the first); ignored by every other kind.
    mutating func begin(kind: PaintKind, mode: PaintMode, radius: Double, at p: SIMD3<Double>, filament: Int? = nil) {
        let s = PaintStroke(kind: kind, mode: mode, radiusMm: radius, points: [p],
                            filament: kind == .colour && mode == .enforce ? filament : nil)
        strokes.append(s)
        add(kind: kind, Dab(centre: SIMD3<Float>(p), radius: Float(radius), state: s.state, order: dabs[kind, default: []].count))
    }

    mutating func extend(to p: SIMD3<Double>) {
        guard var s = strokes.last, let last = s.points.last else { return }
        let pts = Self.joins(last, p, radius: s.radiusMm) ? Self.dabPoints(from: last, to: p, radius: s.radiusMm) : [p]
        for q in pts {
            if let prev = s.points.last, simd_length(q - prev) < s.radiusMm / 8 { continue }       // a still finger adds nothing
            s.points.append(q)
            add(kind: s.kind, Dab(centre: SIMD3<Float>(q), radius: Float(s.radiusMm), state: s.state,
                                  order: dabs[s.kind, default: []].count))
        }
        strokes[strokes.count - 1] = s
    }

    /// Take the last stroke back. -> false when there was none.
    @discardableResult mutating func undo() -> Bool {
        guard !strokes.isEmpty else { return false }
        replace(with: Array(strokes.dropLast()))
        return true
    }

    mutating func clear(_ kind: PaintKind? = nil) {
        replace(with: kind.map { k in strokes.filter { $0.kind != k } } ?? [])
    }

    /// Start again from these strokes (the slice screen keeps them while the paint screen is closed).
    mutating func replace(with list: [PaintStroke]) {
        strokes = []; dabs = [:]; pieces = [:]
        version += 1
        for s in list {
            guard let first = s.points.first else { continue }
            strokes.append(PaintStroke(id: s.id, kind: s.kind, mode: s.mode, radiusMm: s.radiusMm, points: [first], filament: s.filament))
            add(kind: s.kind, Dab(centre: SIMD3<Float>(first), radius: Float(s.radiusMm), state: s.state,
                                  order: dabs[s.kind, default: []].count))
            var t = strokes[strokes.count - 1]
            for q in s.points.dropFirst() {
                t.points.append(q)
                add(kind: s.kind, Dab(centre: SIMD3<Float>(q), radius: Float(s.radiusMm), state: s.state,
                                      order: dabs[s.kind, default: []].count))
            }
            strokes[strokes.count - 1] = t
        }
    }

    func count(_ kind: PaintKind) -> Int { strokes.filter { $0.kind == kind }.count }

    // MARK: Which triangles

    private func near(_ d: Dab) -> [Int] {
        let a = Self.key(d.centre - d.radius, cell), b = Self.key(d.centre + d.radius, cell)
        var seen = Set<Int>()
        for x in a.x...b.x { for y in a.y...b.y { for z in a.z...b.z { for i in triGrid[SIMD3(x, y, z)] ?? [] { seen.insert(i) } } } }
        for i in bigTris { seen.insert(i) }
        return seen.filter { Self.distance2(d.centre, tris[$0]) <= d.radius * d.radius }
    }

    private mutating func add(kind: PaintKind, _ d: Dab) {
        dabs[kind, default: []].append(d)
        let list = dabs[kind] ?? []
        for i in near(d) {
            let t = tris[i]
            let lo = simd_min(simd_min(t.0, t.1), t.2), hi = simd_max(simd_max(t.0, t.1), t.2)
            let over = list.filter { q in all(lo - q.radius .<= q.centre) && all(q.centre .<= hi + q.radius)
                && Self.distance2(q.centre, t) <= q.radius * q.radius }
            var out: [(Tri, UInt8)] = []
            Self.paint(t, over, depth: 0, into: &out)
            pieces[kind, default: [:]][i] = out.isEmpty ? nil : out
        }
        version += 1
    }

    /// The pieces of `t` the dabs leave painted (last dab wins), cut like the hub cuts the real mesh.
    static func paint(_ t: Tri, _ ds: [Dab], depth: Int, into out: inout [(Tri, UInt8)]) {
        var partial = false
        var state: UInt8 = 0
        var any = false
        for d in ds {
            let r2 = d.radius * d.radius
            let inside = simd_length_squared(t.0 - d.centre) <= r2 && simd_length_squared(t.1 - d.centre) <= r2
                && simd_length_squared(t.2 - d.centre) <= r2
            if inside { state = d.state; any = true; partial = false }
            else if distance2(d.centre, t) <= r2 { partial = true; any = true }
        }
        if !any { return }
        let edge = max(simd_length(t.0 - t.1), simd_length(t.1 - t.2), simd_length(t.2 - t.0))
        let minLeaf = max(minLeafMm, 0.25 * (ds.map(\.radius).min() ?? 1))
        if !partial || depth >= maxDepth || edge <= minLeaf {
            if partial {
                let c = (t.0 + t.1 + t.2) / 3
                state = 0
                for d in ds where simd_length_squared(c - d.centre) <= d.radius * d.radius { state = d.state }
            }
            if state != 0 { out.append((t, state)) }
            return
        }
        let a = (t.0 + t.1) / 2, b = (t.1 + t.2) / 2, c = (t.2 + t.0) / 2
        for k in [(t.0, a, c), (a, t.1, b), (b, t.2, c), (a, b, c)] { paint(k, ds, depth: depth + 1, into: &out) }
    }

    /// Squared distance from `p` to the triangle (Ericson, Real-Time Collision Detection 5.1.5).
    static func distance2(_ p: SIMD3<Float>, _ t: Tri) -> Float {
        let (a, b, c) = t
        let ab = b - a, ac = c - a, ap = p - a
        let d1 = simd_dot(ab, ap), d2 = simd_dot(ac, ap)
        if d1 <= 0 && d2 <= 0 { return simd_length_squared(p - a) }
        let bp = p - b
        let d3 = simd_dot(ab, bp), d4 = simd_dot(ac, bp)
        if d3 >= 0 && d4 <= d3 { return simd_length_squared(p - b) }
        let vc = d1 * d4 - d3 * d2
        if vc <= 0 && d1 >= 0 && d3 <= 0 { return simd_length_squared(p - (a + ab * (d1 / (d1 - d3)))) }
        let cp = p - c
        let d5 = simd_dot(ab, cp), d6 = simd_dot(ac, cp)
        if d6 >= 0 && d5 <= d6 { return simd_length_squared(p - c) }
        let vb = d5 * d2 - d1 * d6
        if vb <= 0 && d2 >= 0 && d6 <= 0 { return simd_length_squared(p - (a + ac * (d2 / (d2 - d6)))) }
        let va = d3 * d6 - d5 * d4
        if va <= 0 && (d4 - d3) >= 0 && (d5 - d6) >= 0 {
            return simd_length_squared(p - (b + (c - b) * ((d4 - d3) / ((d4 - d3) + (d5 - d6)))))
        }
        let den = 1 / (va + vb + vc)
        return simd_length_squared(p - (a + ab * (vb * den) + ac * (vc * den)))
    }

    /// Painted area of one kind and state, mm² (for the summary, and the tests).
    func area(_ kind: PaintKind, state: UInt8) -> Double {
        var s = 0.0
        for (_, list) in pieces[kind] ?? [:] {
            for (t, st) in list where st == state { s += Double(simd_length(simd_cross(t.1 - t.0, t.2 - t.0))) / 2 }
        }
        return s
    }
}

/// The colours of the paint, and what each one means in words (reads colours in words). The colour brush draws each filament in
/// ITS OWN colour (the hub's hex for it) and names it in words; the other kinds use fixed meaning colours.
enum PaintColours {
    /// Filament number -> its colour, for the colour brush.
    typealias Palette = [Int: UIColor]

    static func palette(_ filaments: [PaintFilament]) -> Palette {
        Dictionary(filaments.map { ($0.number, $0.colourHex.map { UIColor(hex: $0) } ?? UIColor(white: 0.5, alpha: 1)) },
                   uniquingKeysWith: { a, _ in a })
    }

    static let fuzzy = UIColor(red: 0.58, green: 0.30, blue: 0.86, alpha: 1)                // purple

    static func colour(_ kind: PaintKind, state: UInt8, palette: Palette = [:]) -> UIColor {
        switch (kind, state) {
        case (.supports, 1): return UIColor(red: 0.16, green: 0.74, blue: 0.33, alpha: 1)    // green
        case (.supports, _): return UIColor(red: 0.90, green: 0.22, blue: 0.24, alpha: 1)    // red
        case (.seam, 1): return UIColor(red: 0.20, green: 0.48, blue: 0.96, alpha: 1)        // blue
        case (.seam, _): return UIColor(red: 0.96, green: 0.60, blue: 0.08, alpha: 1)        // orange
        case (.colour, _): return palette[Int(state)] ?? UIColor(white: 0.5, alpha: 1)
        case (.fuzzySkin, _): return fuzzy
        }
    }

    static func legend(_ kind: PaintKind, filaments: [PaintFilament] = []) -> [(colour: UIColor, words: String)] {
        switch kind {
        case .supports: return [(colour(.supports, state: 1), "Green: support here"), (colour(.supports, state: 2), "Red: never support here")]
        case .seam: return [(colour(.seam, state: 1), "Blue: put the seam here"), (colour(.seam, state: 2), "Orange: never put the seam here")]
        case .colour:
            let p = palette(filaments)
            return filaments.map { (colour(.colour, state: UInt8(clamping: $0.number), palette: p), $0.words) }
        case .fuzzySkin: return [(fuzzy, "Purple: fuzzy skin here")]
        }
    }

    /// The overlay node for one kind: the painted pieces, lifted a hair off the surface so they draw over it, in the holder's
    /// (plate) space so they turn with the model. nil when nothing of that kind is painted.
    static func node(_ canvas: PaintCanvas, kind: PaintKind, lift: Float, palette: Palette = [:]) -> SCNNode? {
        guard let byTri = canvas.pieces[kind], !byTri.isEmpty else { return nil }
        let root = SCNNode()
        let states = Set(byTri.values.flatMap { $0.map(\.1) }).sorted()
        for state in states {
            var pos: [SIMD3<Float>] = [], nor: [SIMD3<Float>] = []
            for (_, list) in byTri {
                for (t, st) in list where st == state {
                    var n = simd_cross(t.1 - t.0, t.2 - t.0)
                    let l = simd_length(n)
                    if l <= 0 { continue }
                    n /= l
                    for q in [t.0, t.1, t.2] { pos.append(q + n * lift); nor.append(n) }
                }
            }
            if pos.isEmpty { continue }
            let vs = SCNGeometrySource(vertices: pos.map { SCNVector3($0.x, $0.y, $0.z) })
            let ns = SCNGeometrySource(normals: nor.map { SCNVector3($0.x, $0.y, $0.z) })
            let el = SCNGeometryElement(indices: (0..<UInt32(pos.count)).map { $0 }, primitiveType: .triangles)
            let g = SCNGeometry(sources: [vs, ns], elements: [el])
            let m = SCNMaterial()
            m.diffuse.contents = colour(kind, state: state, palette: palette)
            m.lightingModel = .lambert
            m.isDoubleSided = true
            g.materials = [m]
            root.addChildNode(SCNNode(geometry: g))
        }
        return root
    }

    /// Put `kind`'s paint on the model shown by `built`, replacing what was there. Skips the work when nothing changed.
    static func apply(_ canvas: PaintCanvas, kind: PaintKind, palette: Palette = [:], to built: ViewerScene.Built) {
        guard let holder = built.partNodes.compactMap({ $0 }).first?.parent else { return }
        let tag = "paint-\(kind.rawValue)-\(canvas.version)-\(palette.count)"
        if holder.childNodes.contains(where: { $0.name == tag }) { return }
        holder.childNodes.filter { $0.name?.hasPrefix("paint-") == true }.forEach { $0.removeFromParentNode() }
        let lift = max(0.05, Float(built.radius) / 2000)
        guard let n = node(canvas, kind: kind, lift: lift, palette: palette) else { return }
        n.name = tag
        holder.addChildNode(n)
    }
}
