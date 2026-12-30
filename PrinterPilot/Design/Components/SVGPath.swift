import SwiftUI

/// Minimal SVG path-data parser so the brand's icon paths (24x24 grid, from owlka-brand
/// `ICON_PATHS`) can be used verbatim. Supports M L H V C S Q A Z in absolute and relative
/// form. Arcs are converted to cubic Beziers, so there is no clockwise/anticlockwise
/// ambiguity between SVG's y-down sweep flag and CoreGraphics.
enum SVGPath {
    static func path(_ d: String) -> Path {
        var p = Parser(Array(d.unicodeScalars))
        return p.run()
    }

    private struct Parser {
        let s: [Unicode.Scalar]
        var i = 0
        var path = Path()
        var cur = CGPoint.zero
        var start = CGPoint.zero
        var lastCtrl: CGPoint?       // for S
        var lastQCtrl: CGPoint?

        init(_ s: [Unicode.Scalar]) { self.s = s }

        mutating func run() -> Path {
            var cmd: Character = " "
            while true {
                skipSep()
                guard i < s.count else { break }
                let ch = Character(s[i])
                if ch.isLetter { cmd = ch; i += 1; if cmd == "z" || cmd == "Z" { close(); continue } }
                else if cmd == " " { break }
                else if cmd == "M" { cmd = "L" } else if cmd == "m" { cmd = "l" }   // implicit lineto
                guard apply(cmd) else { break }
            }
            return path
        }

        mutating func close() {
            path.closeSubpath()
            cur = start
            lastCtrl = nil; lastQCtrl = nil
        }

        mutating func apply(_ c: Character) -> Bool {
            let rel = c.isLowercase
            let o = rel ? cur : .zero
            switch c.uppercased().first! {
            case "M":
                guard let x = num(), let y = num() else { return false }
                cur = CGPoint(x: o.x + x, y: o.y + y); start = cur
                path.move(to: cur); lastCtrl = nil; lastQCtrl = nil
            case "L":
                guard let x = num(), let y = num() else { return false }
                cur = CGPoint(x: o.x + x, y: o.y + y); path.addLine(to: cur); lastCtrl = nil; lastQCtrl = nil
            case "H":
                guard let x = num() else { return false }
                cur = CGPoint(x: o.x + x, y: cur.y); path.addLine(to: cur); lastCtrl = nil; lastQCtrl = nil
            case "V":
                guard let y = num() else { return false }
                cur = CGPoint(x: cur.x, y: o.y + y); path.addLine(to: cur); lastCtrl = nil; lastQCtrl = nil
            case "C":
                guard let x1 = num(), let y1 = num(), let x2 = num(), let y2 = num(), let x = num(), let y = num() else { return false }
                let c1 = CGPoint(x: o.x + x1, y: o.y + y1), c2 = CGPoint(x: o.x + x2, y: o.y + y2)
                cur = CGPoint(x: o.x + x, y: o.y + y)
                path.addCurve(to: cur, control1: c1, control2: c2); lastCtrl = c2; lastQCtrl = nil
            case "S":
                guard let x2 = num(), let y2 = num(), let x = num(), let y = num() else { return false }
                let c1 = lastCtrl.map { CGPoint(x: 2 * cur.x - $0.x, y: 2 * cur.y - $0.y) } ?? cur
                let c2 = CGPoint(x: o.x + x2, y: o.y + y2)
                cur = CGPoint(x: o.x + x, y: o.y + y)
                path.addCurve(to: cur, control1: c1, control2: c2); lastCtrl = c2; lastQCtrl = nil
            case "Q":
                guard let x1 = num(), let y1 = num(), let x = num(), let y = num() else { return false }
                let c1 = CGPoint(x: o.x + x1, y: o.y + y1)
                cur = CGPoint(x: o.x + x, y: o.y + y)
                path.addQuadCurve(to: cur, control: c1); lastQCtrl = c1; lastCtrl = nil
            case "A":
                guard let rx = num(), let ry = num(), let rot = num(), let large = flag(), let sweep = flag(),
                      let x = num(), let y = num() else { return false }
                let end = CGPoint(x: o.x + x, y: o.y + y)
                arc(to: end, rx: rx, ry: ry, rotation: rot, large: large, sweep: sweep)
                cur = end; lastCtrl = nil; lastQCtrl = nil
            default:
                return false
            }
            return true
        }

        // MARK: tokens

        mutating func skipSep() {
            while i < s.count, s[i] == " " || s[i] == "," || s[i] == "\n" || s[i] == "\t" { i += 1 }
        }

        mutating func flag() -> Bool? {
            skipSep()
            guard i < s.count, s[i] == "0" || s[i] == "1" else { return nil }
            defer { i += 1 }
            return s[i] == "1"
        }

        mutating func num() -> CGFloat? {
            skipSep()
            let begin = i
            if i < s.count, s[i] == "-" || s[i] == "+" { i += 1 }
            var sawDot = false
            while i < s.count {
                let c = s[i]
                if c.value >= 48, c.value <= 57 { i += 1 }
                else if c == ".", !sawDot { sawDot = true; i += 1 }
                else { break }
            }
            if i < s.count, s[i] == "e" || s[i] == "E" {
                i += 1
                if i < s.count, s[i] == "-" || s[i] == "+" { i += 1 }
                while i < s.count, s[i].value >= 48, s[i].value <= 57 { i += 1 }
            }
            guard i > begin, let v = Double(String(String.UnicodeScalarView(s[begin..<i]))) else { i = begin; return nil }
            return CGFloat(v)
        }

        // MARK: arc -> cubic Beziers (SVG implementation notes F.6.5)

        mutating func arc(to end: CGPoint, rx rx0: CGFloat, ry ry0: CGFloat, rotation: CGFloat, large: Bool, sweep: Bool) {
            var rx = abs(rx0), ry = abs(ry0)
            if rx == 0 || ry == 0 || end == cur { path.addLine(to: end); return }
            let phi = rotation * .pi / 180
            let cosP = cos(phi), sinP = sin(phi)
            let dx = (cur.x - end.x) / 2, dy = (cur.y - end.y) / 2
            let x1p = cosP * dx + sinP * dy
            let y1p = -sinP * dx + cosP * dy
            let lambda = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry)
            if lambda > 1 { let k = sqrt(lambda); rx *= k; ry *= k }
            let num = rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p
            let den = rx * rx * y1p * y1p + ry * ry * x1p * x1p
            var coef = den == 0 ? 0 : sqrt(max(0, num / den))
            if large == sweep { coef = -coef }
            let cxp = coef * rx * y1p / ry
            let cyp = -coef * ry * x1p / rx
            let cx = cosP * cxp - sinP * cyp + (cur.x + end.x) / 2
            let cy = sinP * cxp + cosP * cyp + (cur.y + end.y) / 2
            func angle(_ ux: CGFloat, _ uy: CGFloat, _ vx: CGFloat, _ vy: CGFloat) -> CGFloat {
                let a = atan2(ux * vy - uy * vx, ux * vx + uy * vy)
                return a
            }
            let theta1 = angle(1, 0, (x1p - cxp) / rx, (y1p - cyp) / ry)
            var dTheta = angle((x1p - cxp) / rx, (y1p - cyp) / ry, (-x1p - cxp) / rx, (-y1p - cyp) / ry)
            if !sweep && dTheta > 0 { dTheta -= 2 * .pi }
            if sweep && dTheta < 0 { dTheta += 2 * .pi }

            let segments = max(1, Int(ceil(abs(dTheta) / (.pi / 2) - 1e-9)))
            let delta = dTheta / CGFloat(segments)
            let t = 4.0 / 3.0 * tan(delta / 4)
            func point(_ a: CGFloat) -> CGPoint {
                let x = rx * cos(a), y = ry * sin(a)
                return CGPoint(x: cosP * x - sinP * y + cx, y: sinP * x + cosP * y + cy)
            }
            func deriv(_ a: CGFloat) -> CGPoint {
                let x = -rx * sin(a), y = ry * cos(a)
                return CGPoint(x: cosP * x - sinP * y, y: sinP * x + cosP * y)
            }
            var a = theta1
            for _ in 0..<segments {
                let b = a + delta
                let p1 = point(a), p2 = point(b)
                let d1 = deriv(a), d2 = deriv(b)
                path.addCurve(to: p2,
                              control1: CGPoint(x: p1.x + t * d1.x, y: p1.y + t * d1.y),
                              control2: CGPoint(x: p2.x - t * d2.x, y: p2.y - t * d2.y))
                a = b
            }
        }
    }
}
