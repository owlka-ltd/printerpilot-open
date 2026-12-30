import Foundation
import CoreGraphics
import simd

/// Millimetres to screen points and back, for a drawing canvas: `scale` points per millimetre, `origin` where (0, 0) is, Y up.
/// Shared by the sketch pad (`SketchPadView`) and the constrained sketch editor, so both draw the same grid the same way.
struct SketchFrame: Equatable {
    var scale: CGFloat
    var origin: CGPoint

    func screen(_ p: SIMD2<Double>) -> CGPoint { CGPoint(x: origin.x + CGFloat(p.x) * scale, y: origin.y - CGFloat(p.y) * scale) }
    func mm(_ s: CGPoint) -> SIMD2<Double> { SIMD2(Double((s.x - origin.x) / scale), Double((origin.y - s.y) / scale)) }
}

/// WHERE EACH RULE IS DRAWN ON THE CANVAS. A measurement is a real dimension -- extension lines, a dimension line with arrows,
/// and its number in a label -- the way a CAD drawing shows it; a rule without a number is a small glyph by what it holds. Pure
/// geometry in screen points, so the canvas draws from it and a tap is hit-tested against the same rectangles.
enum CadSketchLayout {
    struct Dimension: Identifiable, Equatable {
        let id: String
        var lines: [[CGPoint]]
        /// Arrow tips and the direction each points.
        var arrows: [(tip: CGPoint, dir: CGVector)]
        var arc: (centre: CGPoint, radius: CGFloat, from: Double, to: Double)?
        var label: CGPoint
        var text: String
        var rect: CGRect

        static func == (a: Dimension, b: Dimension) -> Bool { a.id == b.id && a.label == b.label && a.text == b.text }
    }

    struct Glyph: Identifiable, Equatable {
        let id: String
        let text: String
        var at: CGPoint
        var rect: CGRect { CGRect(x: at.x - 11, y: at.y - 10, width: 22, height: 20) }
    }

    static let offset: CGFloat = 26

    /// The text in a dimension's label: "40", "R 6", "⌀ 12", "90°", and when the number follows a variable, its formula after it.
    static func text(_ r: CadSketch.Rule, formula: String?) -> String {
        let v = r.value.map { ShapeFormat.number(($0 * 100).rounded() / 100) } ?? "?"
        let base: String
        switch r.type {
        case "radius": base = "R \(v)"
        case "diameter": base = "⌀ \(v)"
        case "angle": base = "\(v)°"
        default: base = v
        }
        guard let f = formula, !f.isEmpty else { return base }
        return "\(base) = \(f)"
    }

    static func labelRect(_ c: CGPoint, _ text: String) -> CGRect {
        let w = CGFloat(text.count) * 7.4 + 16
        return CGRect(x: c.x - w / 2, y: c.y - 11, width: w, height: 22)
    }

    /// Every measurement's dimension. `formulas` is rule id -> the formula it follows.
    static func dimensions(_ s: CadSketch, frame f: SketchFrame, formulas: [String: String] = [:]) -> [Dimension] {
        let mid: SIMD2<Double> = s.bounds.map { ($0.min + $0.max) / 2 } ?? .zero
        let centre = f.screen(mid)
        var out: [Dimension] = []
        for r in s.rules where r.value != nil {
            let text = Self.text(r, formula: formulas[r.id])
            switch r.type {
            case "distance", "distance_x", "distance_y":
                var pa: SIMD2<Double>?, pb: SIMD2<Double>?
                if let on = r.on, let e = s.ends(on) { pa = e.0; pb = e.1 } else { pa = s.point(r.a); pb = s.point(r.b) }
                guard let a0 = pa, let b0 = pb else { continue }
                let a = f.screen(a0), b = f.screen(b0)
                if r.type == "distance" {
                    out.append(aligned(r.id, a, b, centre: centre, text: text))
                } else if r.type == "distance_x" {
                    // Level: above whichever point is higher on screen.
                    let y = min(a.y, b.y) - offset
                    out.append(along(r.id, a, b, p: CGPoint(x: a.x, y: y), q: CGPoint(x: b.x, y: y), text: text))
                } else {
                    // Upright: to the right of whichever point is further right.
                    let x = max(a.x, b.x) + offset
                    out.append(along(r.id, a, b, p: CGPoint(x: x, y: a.y), q: CGPoint(x: x, y: b.y), text: text))
                }
            case "radius", "diameter":
                guard let e = r.on.flatMap(s.entity), let c = s.point(e.centre), let rad = s.radius(of: e) else { continue }
                // Point the leader at 45 degrees up and right, or for an arc at the middle of its sweep.
                var t = Double.pi / 4
                if e.type == "arc", let pa = s.point(e.a), let pb = s.point(e.b) {
                    let t0 = atan2(pa.y - c.y, pa.x - c.x)
                    var t1 = atan2(pb.y - c.y, pb.x - c.x)
                    while t1 <= t0 { t1 += 2 * .pi }
                    t = (t0 + t1) / 2
                }
                let dir = SIMD2(cos(t), sin(t))
                let cs = f.screen(c), edge = f.screen(c + dir * rad)
                let far = f.screen(c - dir * rad)
                let out1 = CGPoint(x: edge.x + CGFloat(dir.x) * 30, y: edge.y - CGFloat(dir.y) * 30)
                let lab = CGPoint(x: out1.x + (dir.x >= 0 ? 6 : -6) + (dir.x >= 0 ? labelRect(.zero, text).width / 2 : -labelRect(.zero, text).width / 2), y: out1.y)
                let tipDir = CGVector(dx: edge.x - cs.x, dy: edge.y - cs.y)
                var d = Dimension(id: r.id, lines: [[r.type == "diameter" ? far : cs, edge, out1]], arrows: [(edge, tipDir)],
                                  arc: nil, label: lab, text: text, rect: labelRect(lab, text))
                if r.type == "diameter" { d.arrows.append((far, CGVector(dx: -tipDir.dx, dy: -tipDir.dy))) }
                out.append(d)
            case "angle":
                guard let u = r.a.flatMap(s.ends), let v = r.b.flatMap(s.ends) else { continue }
                out.append(angle(r.id, u, v, frame: f, text: text))
            default:
                continue
            }
        }
        return spread(out)
    }

    /// A dimension parallel to the line from `a` to `b`, set off to the side away from the middle of the drawing.
    private static func aligned(_ id: String, _ a: CGPoint, _ b: CGPoint, centre: CGPoint, text: String) -> Dimension {
        let dx = b.x - a.x, dy = b.y - a.y, len = max(hypot(dx, dy), 0.001)
        var n = CGVector(dx: -dy / len, dy: dx / len)
        let m = CGPoint(x: (a.x + b.x) / 2, y: (a.y + b.y) / 2)
        if (m.x - centre.x) * n.dx + (m.y - centre.y) * n.dy < 0 { n = CGVector(dx: -n.dx, dy: -n.dy) }
        let p = CGPoint(x: a.x + n.dx * offset, y: a.y + n.dy * offset), q = CGPoint(x: b.x + n.dx * offset, y: b.y + n.dy * offset)
        return along(id, a, b, p: p, q: q, text: text)
    }

    /// Extension lines from `a` to `p` and `b` to `q`, the dimension line `p`-`q` with arrows, and the label at its middle.
    private static func along(_ id: String, _ a: CGPoint, _ b: CGPoint, p: CGPoint, q: CGPoint, text: String) -> Dimension {
        func ext(_ from: CGPoint, _ to: CGPoint) -> [CGPoint] {
            let dx = to.x - from.x, dy = to.y - from.y, l = max(hypot(dx, dy), 0.001)
            return [CGPoint(x: from.x + dx / l * 4, y: from.y + dy / l * 4), CGPoint(x: to.x + dx / l * 5, y: to.y + dy / l * 5)]
        }
        let lab = CGPoint(x: (p.x + q.x) / 2, y: (p.y + q.y) / 2)
        return Dimension(id: id, lines: [ext(a, p), ext(b, q), [p, q]],
                         arrows: [(p, CGVector(dx: p.x - q.x, dy: p.y - q.y)), (q, CGVector(dx: q.x - p.x, dy: q.y - p.y))],
                         arc: nil, label: lab, text: text, rect: labelRect(lab, text))
    }

    /// An arc between two lines where they meet (or would meet), the number on its middle.
    private static func angle(_ id: String, _ u: (SIMD2<Double>, SIMD2<Double>), _ v: (SIMD2<Double>, SIMD2<Double>),
                              frame f: SketchFrame, text: String) -> Dimension {
        let du = u.1 - u.0, dv = v.1 - v.0
        let cross = du.x * dv.y - du.y * dv.x
        var meet: SIMD2<Double>
        if abs(cross) < 1e-9 {
            meet = (u.0 + u.1 + v.0 + v.1) / 4
        } else {
            let t = ((v.0.x - u.0.x) * dv.y - (v.0.y - u.0.y) * dv.x) / cross
            meet = u.0 + du * t
        }
        // Each line's direction pointing AWAY from the meeting point, towards its far end.
        func away(_ l: (SIMD2<Double>, SIMD2<Double>)) -> SIMD2<Double> {
            simd_length(l.0 - meet) > simd_length(l.1 - meet) ? l.0 - meet : l.1 - meet
        }
        let a1 = away(u), a2 = away(v)
        var t1 = atan2(a1.y, a1.x), t2 = atan2(a2.y, a2.x)
        if t2 < t1 { swap(&t1, &t2) }
        if t2 - t1 > .pi { let k = t1; t1 = t2; t2 = k + 2 * .pi }
        let c = f.screen(meet), radius: CGFloat = 34
        let tm = (t1 + t2) / 2
        let lab = CGPoint(x: c.x + CGFloat(cos(tm)) * (radius + 18), y: c.y - CGFloat(sin(tm)) * (radius + 18))
        return Dimension(id: id, lines: [], arrows: [], arc: (c, radius, t1, t2), label: lab, text: text, rect: labelRect(lab, text))
    }

    /// Labels that would sit on top of one another are moved apart, down the screen, so every number can be read and tapped.
    private static func spread(_ dims: [Dimension]) -> [Dimension] {
        var placed: [Dimension] = []
        for var d in dims {
            var tries = 0
            while placed.contains(where: { $0.rect.insetBy(dx: -2, dy: -2).intersects(d.rect) }), tries < 8 {
                d.label.y += 24; d.rect = labelRect(d.label, d.text); tries += 1
            }
            placed.append(d)
        }
        return placed
    }

    // MARK: Glyphs

    /// The mark each rule without a number is drawn with. Not a rule list: a rule this does not know is drawn as its first letter.
    static func symbol(_ type: String) -> String {
        switch type {
        case "coincident": return "●"
        case "fixed": return "⚲"
        case "horizontal": return "H"
        case "vertical": return "V"
        case "parallel": return "∥"
        case "perpendicular": return "⊥"
        case "equal": return "="
        case "tangent": return "T"
        case "point_on": return "◦"
        case "symmetric": return "⇋"
        case "midpoint": return "M"
        default: return String(type.prefix(1)).uppercased()
        }
    }

    /// Where each rule without a number is drawn: by the middle of the line it holds, or by the point. Several on one place are
    /// stacked side by side.
    static func glyphs(_ s: CadSketch, frame f: SketchFrame) -> [Glyph] {
        var count: [String: Int] = [:]
        var out: [Glyph] = []
        let centre = f.screen(s.bounds.map { ($0.min + $0.max) / 2 } ?? .zero)
        for r in s.rules where r.value == nil {
            var anchor: SIMD2<Double>?
            var key = ""
            var nudge = CGVector(dx: 12, dy: -14)
            if let on = r.on, let e = s.ends(on) {
                anchor = (e.0 + e.1) / 2; key = on
                let d = f.screen(e.1), c = f.screen(e.0)
                let len = max(hypot(d.x - c.x, d.y - c.y), 0.001)
                nudge = CGVector(dx: -(d.y - c.y) / len * 14, dy: (d.x - c.x) / len * 14)
                // On the INSIDE of the drawing: a line's length is drawn on its outside, so the two never sit on each other.
                let m = CGPoint(x: (c.x + d.x) / 2, y: (c.y + d.y) / 2)
                if (centre.x - m.x) * nudge.dx + (centre.y - m.y) * nudge.dy < 0 { nudge = CGVector(dx: -nudge.dx, dy: -nudge.dy) }
            } else if let on = r.on, let e = s.entity(on), let c = s.point(e.centre), let rad = s.radius(of: e) {
                anchor = c + SIMD2(-rad * 0.7, rad * 0.7); key = on
            } else if let a = r.a, let b = r.b, let u = s.ends(a), let v = s.ends(b) {
                anchor = (u.0 + u.1 + v.0 + v.1) / 4; key = a + b
            } else if let a = r.a, let p = s.point(a) {
                anchor = p; key = a
            } else if let a = r.a, let e = s.ends(a) {
                anchor = (e.0 + e.1) / 2; key = a
            }
            guard let at = anchor else { continue }
            let k = count[key, default: 0]; count[key] = k + 1
            let base = f.screen(at)
            out.append(Glyph(id: r.id, text: symbol(r.type),
                             at: CGPoint(x: base.x + nudge.dx + CGFloat(k) * 22, y: base.y + nudge.dy)))
        }
        return out
    }
}
