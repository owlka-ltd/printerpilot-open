import Foundation
import simd

/// THE DEMO MAC'S SKETCH SOLVER AND FORMULA ENGINE, so the sketch editor and the Variables card can be used with no Mac. It is
/// NOT the hub's (`cad/sketch.py`, `cad/formula.py`): a small damped least-squares solver with a numerical Jacobian, and a
/// closed recursive-descent formula reader. It answers in the hub's reply shape and its sentences (copied from `_words`), so the
/// screens are exercised with the real words. A real Mac's answer is the one that counts.
enum MockSketchSolver {
    private struct System {
        let sketch: CadSketch
        let pids: [String]
        let cids: [String]
        var skip: String?

        var x0: [Double] {
            pids.flatMap { [sketch.points[$0]!.x, sketch.points[$0]!.y] } + cids.map { sketch.entity($0)?.r ?? 1 }
        }

        func p(_ x: [Double], _ id: String?) -> SIMD2<Double>? {
            guard let id, let i = pids.firstIndex(of: id) else { return nil }
            return SIMD2(x[2 * i], x[2 * i + 1])
        }

        func radius(_ x: [Double], _ e: CadSketch.Entity) -> Double? {
            if e.type == "circle", let i = cids.firstIndex(of: e.id) { return x[2 * pids.count + i] }
            guard let c = p(x, e.centre), let a = p(x, e.a) else { return nil }
            return simd_length(a - c)
        }

        func line(_ x: [Double], _ id: String?) -> (SIMD2<Double>, SIMD2<Double>)? {
            guard let id, let e = sketch.entity(id), e.type == "line", let a = p(x, e.a), let b = p(x, e.b) else { return nil }
            return (a, b)
        }

        /// (owner, residual) for every row: each rule's own rows, and every arc's "both ends on one circle".
        func rows(_ x: [Double]) -> [(String, Double)] {
            var out: [(String, Double)] = []
            for e in sketch.entities where e.type == "arc" {
                if let c = p(x, e.centre), let a = p(x, e.a), let b = p(x, e.b) { out.append(("~" + e.id, simd_length(a - c) - simd_length(b - c))) }
            }
            for r in sketch.rules where r.id != skip {
                for v in residuals(r, x) { out.append((r.id, v)) }
            }
            return out
        }

        func pair(_ r: CadSketch.Rule, _ x: [Double]) -> (SIMD2<Double>, SIMD2<Double>)? {
            if let l = line(x, r.on) { return l }
            if let a = p(x, r.a), let b = p(x, r.b) { return (a, b) }
            return nil
        }

        func curve(_ id: String?, _ x: [Double]) -> (SIMD2<Double>, Double)? {
            guard let id, let e = sketch.entity(id), e.isCurve, let c = p(x, e.centre), let r = radius(x, e) else { return nil }
            return (c, r)
        }

        func residuals(_ r: CadSketch.Rule, _ x: [Double]) -> [Double] {
            let v = r.value ?? 0
            func dir(_ l: (SIMD2<Double>, SIMD2<Double>)) -> SIMD2<Double> { l.1 - l.0 }
            switch r.type {
            case "coincident":
                guard let a = p(x, r.a), let b = p(x, r.b) else { return [] }
                return [a.x - b.x, a.y - b.y]
            case "fixed":
                guard let a = p(x, r.a), let o = sketch.points[r.a ?? ""] else { return [] }
                return [a.x - o.x, a.y - o.y]
            case "horizontal": return pair(r, x).map { [$0.0.y - $0.1.y] } ?? []
            case "vertical": return pair(r, x).map { [$0.0.x - $0.1.x] } ?? []
            case "parallel", "perpendicular":
                guard let u = line(x, r.a), let w = line(x, r.b) else { return [] }
                let du = dir(u), dw = dir(w), n = max(simd_length(du) * simd_length(dw), 1e-9)
                return [r.type == "parallel" ? (du.x * dw.y - du.y * dw.x) / n : simd_dot(du, dw) / n]
            case "equal":
                if let u = line(x, r.a), let w = line(x, r.b) { return [simd_length(dir(u)) - simd_length(dir(w))] }
                if let c1 = curve(r.a, x), let c2 = curve(r.b, x) { return [c1.1 - c2.1] }
                return []
            case "tangent":
                if let c1 = curve(r.a, x), let c2 = curve(r.b, x) {
                    let d = simd_length(c1.0 - c2.0)
                    return [min(abs(d - (c1.1 + c2.1)), abs(d - abs(c1.1 - c2.1)))]
                }
                let lineID = sketch.entity(r.a ?? "")?.type == "line" ? r.a : r.b
                let curveID = lineID == r.a ? r.b : r.a
                guard let l = line(x, lineID), let c = curve(curveID, x) else { return [] }
                let d = dir(l), len = max(simd_length(d), 1e-9)
                let dist = abs((c.0.x - l.0.x) * d.y - (c.0.y - l.0.y) * d.x) / len
                return [dist - c.1]
            case "point_on":
                guard let a = p(x, r.a) else { return [] }
                if let l = line(x, r.on) {
                    let d = dir(l), len = max(simd_length(d), 1e-9)
                    return [((a.x - l.0.x) * d.y - (a.y - l.0.y) * d.x) / len]
                }
                if let c = curve(r.on, x) { return [simd_length(a - c.0) - c.1] }
                return []
            case "symmetric":
                guard let a = p(x, r.a), let b = p(x, r.b), let l = line(x, r.on) else { return [] }
                let d = dir(l), len = max(simd_length(d), 1e-9), m = (a + b) / 2
                return [((m.x - l.0.x) * d.y - (m.y - l.0.y) * d.x) / len, simd_dot(b - a, d) / len]
            case "midpoint":
                guard let a = p(x, r.a), let l = line(x, r.on) else { return [] }
                let m = (l.0 + l.1) / 2
                return [a.x - m.x, a.y - m.y]
            case "distance": return pair(r, x).map { [simd_length($0.1 - $0.0) - v] } ?? []
            case "distance_x": return pair(r, x).map { [($0.1.x - $0.0.x) - v] } ?? []
            case "distance_y": return pair(r, x).map { [($0.1.y - $0.0.y) - v] } ?? []
            case "radius": return curve(r.on, x).map { [$0.1 - v] } ?? []
            case "diameter": return curve(r.on, x).map { [2 * $0.1 - v] } ?? []
            case "angle":
                guard let u = line(x, r.a), let w = line(x, r.b), let t = CadSketch.angle(dir(u), dir(w)) else { return [] }
                // The nearer of the two meanings (v or 180 - v) to the drawing, as the hub does.
                let rad = Double.pi / 180
                return [abs(t - v) <= abs((180 - t) - v) ? (t - v) * rad : ((180 - t) - v) * rad]
            default: return []
            }
        }
    }

    static func solve(_ body: [String: Any]) throws -> CadSketchSolution {
        guard let sk = CadSketch(CadValue(json: body)) else {
            throw HubError.server(status: 422, message: "The sketch could not be read. Send points, entities and constraints.")
        }
        return solve(sk)
    }

    static func solve(_ sk: CadSketch) -> CadSketchSolution {
        let pids = sk.pointIDs, cids = sk.entities.filter { $0.type == "circle" }.map(\.id)
        let sys = System(sketch: sk, pids: pids, cids: cids)
        let (x, ok) = leastSquares(sys)
        let J = jacobian(sys, x)
        let n = x.count
        let (rank, null) = nullSpace(J, n)
        let dof = n - rank
        var free: [String] = []
        for (i, p) in pids.enumerated() where null.contains(where: { abs($0[2 * i]) > 1e-6 || abs($0[2 * i + 1]) > 1e-6 }) { free.append(p) }
        for (i, c) in cids.enumerated() where null.contains(where: { abs($0[2 * pids.count + i]) > 1e-6 }) { free.append(c) }
        var state = ok ? (dof == 0 ? "exact" : "under") : "failed"
        var conflicts: [String] = []
        if !ok {
            for r in sk.rules.reversed() {
                var s2 = sys; s2.skip = r.id
                if leastSquares(s2, iterations: 40).1 { conflicts.insert(r.id, at: 0) }
            }
            if !conflicts.isEmpty { state = "over" }
        }
        var pts: [String: SIMD2<Double>] = [:], radii: [String: Double] = [:]
        if ok {
            for (i, p) in pids.enumerated() { pts[p] = SIMD2(x[2 * i], x[2 * i + 1]) }
            for (i, c) in cids.enumerated() { radii[c] = x[2 * pids.count + i] }
        } else {
            pts = sk.points
            for c in cids { radii[c] = sk.entity(c)?.r }
        }
        return CadSketchSolution(points: pts, radii: radii, dof: dof, state: state, free: free, conflicts: conflicts,
                                 words: words(state, dof, free, conflicts))
    }

    /// The hub's sentences (`cad/sketch.py` `_words`).
    static func words(_ state: String, _ dof: Int, _ free: [String], _ conflicts: [String]) -> String {
        switch state {
        case "exact": return "Every point is held in place: this sketch is completely defined."
        case "under":
            let rest = free.isEmpty ? "" : " These can still move: \(free.joined(separator: ", "))."
            return "\(dof) more \(dof == 1 ? "measurement or rule" : "measurements or rules") would fix this sketch completely.\(rest)"
        case "over":
            if conflicts.count == 1 { return "The rule \(conflicts[0]) cannot be true together with the others. Remove or change it." }
            return "These rules cannot all be true at once: \(conflicts.joined(separator: ", ")). Removing or changing any one of them would let the sketch solve."
        default:
            return "I could not make every rule fit this drawing. Drag the points nearer to the shape you want, then solve again."
        }
    }

    private static func residual(_ s: System, _ x: [Double]) -> [Double] { s.rows(x).map(\.1) }

    private static func jacobian(_ s: System, _ x: [Double]) -> [[Double]] {
        let r0 = residual(s, x)
        var J = Array(repeating: Array(repeating: 0.0, count: x.count), count: r0.count)
        for j in x.indices {
            // Central differences: accurate enough that "can still move" is not decided by rounding noise.
            let h = 1e-5 * max(1, abs(x[j]))
            var up = x, down = x; up[j] += h; down[j] -= h
            let r1 = residual(s, up), r2 = residual(s, down)
            for i in r0.indices where i < r1.count && i < r2.count { J[i][j] = (r1[i] - r2[i]) / (2 * h) }
        }
        return J
    }

    /// Damped Gauss-Newton. -> (x, every row holds).
    private static func leastSquares(_ s: System, iterations: Int = 100) -> ([Double], Bool) {
        var x = s.x0
        var lambda = 1e-3
        for _ in 0..<iterations {
            let r = residual(s, x)
            if r.allSatisfy({ abs($0) < 1e-7 }) { return (x, true) }
            let J = jacobian(s, x)
            let n = x.count
            var A = Array(repeating: Array(repeating: 0.0, count: n), count: n), g = Array(repeating: 0.0, count: n)
            for i in r.indices { for a in 0..<n where J[i][a] != 0 { g[a] += J[i][a] * r[i]; for b in 0..<n { A[a][b] += J[i][a] * J[i][b] } } }
            for a in 0..<n { A[a][a] += lambda * max(A[a][a], 1e-9) + 1e-12 }
            guard let d = gauss(A, g.map { -$0 }) else { break }
            let y = zip(x, d).map(+)
            if residual(s, y).map({ $0 * $0 }).reduce(0, +) < r.map({ $0 * $0 }).reduce(0, +) { x = y; lambda = max(lambda / 3, 1e-9) }
            else { lambda *= 4; if lambda > 1e8 { break } }
        }
        return (x, residual(s, x).allSatisfy { abs($0) < 1e-6 })
    }

    private static func gauss(_ A0: [[Double]], _ b0: [Double]) -> [Double]? {
        var A = A0, b = b0
        let n = b.count
        for c in 0..<n {
            guard let p = (c..<n).max(by: { abs(A[$0][c]) < abs(A[$1][c]) }), abs(A[p][c]) > 1e-14 else { return nil }
            A.swapAt(c, p); b.swapAt(c, p)
            for r in (c + 1)..<max(n, c + 1) where r < n {
                let f = A[r][c] / A[c][c]
                if f == 0 { continue }
                for k in c..<n { A[r][k] -= f * A[c][k] }
                b[r] -= f * b[c]
            }
        }
        var x = Array(repeating: 0.0, count: n)
        for r in stride(from: n - 1, through: 0, by: -1) {
            var s = b[r]
            for k in (r + 1)..<max(n, r + 1) where k < n { s -= A[r][k] * x[k] }
            x[r] = s / A[r][r]
        }
        return x
    }

    /// Rank of J and a basis of its null space, by reduced row echelon form.
    private static func nullSpace(_ J0: [[Double]], _ n: Int) -> (Int, [[Double]]) {
        var J = J0
        var pivots: [Int] = []
        var row = 0
        let scale = max(J.flatMap { $0 }.map(abs).max() ?? 1, 1e-12)
        for c in 0..<n where row < J.count {
            guard let p = (row..<J.count).max(by: { abs(J[$0][c]) < abs(J[$1][c]) }), abs(J[p][c]) > 1e-8 * scale else { continue }
            J.swapAt(row, p)
            let pv = J[row][c]
            for k in 0..<n { J[row][k] /= pv }
            for r in 0..<J.count where r != row {
                let f = J[r][c]
                if f != 0 { for k in 0..<n { J[r][k] -= f * J[row][k] } }
            }
            pivots.append(c); row += 1
        }
        var basis: [[Double]] = []
        for f in 0..<n where !pivots.contains(f) {
            var v = Array(repeating: 0.0, count: n); v[f] = 1
            for (r, c) in pivots.enumerated() { v[c] = -J[r][f] }
            basis.append(v)
        }
        return (pivots.count, basis)
    }
}

/// A closed formula reader for the demo Mac: numbers, names, + - * / ^, brackets, and the hub's functions. Nothing is executed.
enum MockFormula {
    struct Failure: Error { let message: String }

    static func evaluate(_ text: String, _ vars: [String: Double]) throws -> Double {
        var p = Parser(chars: Array(text), vars: vars)
        let v = try p.expr()
        p.ws()
        guard p.i == p.chars.count else { throw Failure(message: "The formula '\(text)' could not be read.") }
        guard v.isFinite else { throw Failure(message: "The formula '\(text)' does not give a number.") }
        return v
    }

    private struct Parser {
        let chars: [Character]
        let vars: [String: Double]
        var i = 0

        mutating func ws() { while i < chars.count, chars[i] == " " { i += 1 } }
        mutating func expr() throws -> Double {
            var v = try term()
            while true {
                ws()
                guard i < chars.count, chars[i] == "+" || chars[i] == "-" else { return v }
                let op = chars[i]; i += 1
                let t = try term()
                v = op == "+" ? v + t : v - t
            }
        }
        mutating func term() throws -> Double {
            var v = try power()
            while true {
                ws()
                guard i < chars.count, chars[i] == "*" || chars[i] == "/" else { return v }
                let op = chars[i]; i += 1
                let t = try power()
                if op == "/" && t == 0 { throw Failure(message: "A formula divides by zero.") }
                v = op == "*" ? v * t : v / t
            }
        }
        mutating func power() throws -> Double {
            let b = try unary()
            ws()
            if i < chars.count, chars[i] == "^" { i += 1; return pow(b, try power()) }
            return b
        }
        mutating func unary() throws -> Double {
            ws()
            if i < chars.count, chars[i] == "-" { i += 1; return -(try unary()) }
            if i < chars.count, chars[i] == "+" { i += 1; return try unary() }
            return try atom()
        }
        mutating func atom() throws -> Double {
            ws()
            guard i < chars.count else { throw Failure(message: "A formula ends too soon.") }
            if chars[i] == "(" {
                i += 1
                let v = try expr(); ws()
                guard i < chars.count, chars[i] == ")" else { throw Failure(message: "A bracket is not closed.") }
                i += 1
                return v
            }
            if chars[i].isNumber || chars[i] == "." {
                let s = i
                while i < chars.count, chars[i].isNumber || chars[i] == "." { i += 1 }
                guard let v = Double(String(chars[s..<i])) else { throw Failure(message: "A number could not be read.") }
                return v
            }
            if chars[i].isLetter {
                let s = i
                while i < chars.count, chars[i].isLetter || chars[i].isNumber || chars[i] == "_" { i += 1 }
                let name = String(chars[s..<i])
                ws()
                if i < chars.count, chars[i] == "(" {
                    i += 1
                    var args = [try expr()]
                    ws()
                    while i < chars.count, chars[i] == "," { i += 1; args.append(try expr()); ws() }
                    guard i < chars.count, chars[i] == ")" else { throw Failure(message: "A bracket is not closed.") }
                    i += 1
                    return try call(name, args)
                }
                if name == "pi" { return .pi }
                guard let v = vars[name] else { throw Failure(message: "There is no variable called '\(name)'.") }
                return v
            }
            throw Failure(message: "The formula has '\(chars[i])' where a number or a name should be.")
        }
        func call(_ f: String, _ a: [Double]) throws -> Double {
            let d = Double.pi / 180
            switch (f, a.count) {
            case ("min", 1...): return a.min()!
            case ("max", 1...): return a.max()!
            case ("abs", 1): return abs(a[0])
            case ("round", 1): return a[0].rounded()
            case ("floor", 1): return a[0].rounded(.down)
            case ("ceil", 1): return a[0].rounded(.up)
            case ("sqrt", 1): return sqrt(a[0])
            case ("sin", 1): return sin(a[0] * d)
            case ("cos", 1): return cos(a[0] * d)
            case ("tan", 1): return tan(a[0] * d)
            default: throw Failure(message: "'\(f)' is not a function formulas know.")
            }
        }
    }
}

/// The demo Mac works a part's variables out and writes every linked number into its field, as the hub does on every parse.
enum MockCadVariables {
    struct Resolved {
        var part: [String: Any]
        /// `[{name, value, formula, problem}]`, the revision's `variables`.
        var variables: [[String: Any]]
        var refusal: String?
    }

    static func resolve(_ part0: [String: Any]) -> Resolved {
        var part = part0
        let defs = part["variables"] as? [[String: Any]] ?? []
        let links = part["links"] as? [String: String] ?? [:]
        guard !defs.isEmpty || !links.isEmpty else { return Resolved(part: part, variables: [], refusal: nil) }
        var values: [String: Double] = [:], problems: [String: String] = [:]
        var pending = defs
        // Each pass works out what it can; what is left after every pass that changed nothing depends on itself or on nothing.
        while true {
            var progressed = false
            for d in pending {
                guard let n = d["name"] as? String else { continue }
                if let f = d["formula"] as? String, !f.isEmpty {
                    if let v = try? MockFormula.evaluate(f, values) { values[n] = v; progressed = true }
                } else {
                    values[n] = (d["value"] as? NSNumber)?.doubleValue ?? 0; progressed = true
                }
            }
            pending.removeAll { values[$0["name"] as? String ?? ""] != nil }
            if pending.isEmpty || !progressed { break }
        }
        for d in pending {
            guard let n = d["name"] as? String, let f = d["formula"] as? String else { continue }
            do { _ = try MockFormula.evaluate(f, values) } catch let e as MockFormula.Failure { problems[n] = e.message } catch {}
            if problems[n] == nil || problems[n]!.contains("no variable") {
                problems[n] = "'\(n)' depends on a variable that depends on it, or on one that does not exist."
            }
        }
        var refusal: String? = problems.isEmpty ? nil : problems.values.sorted().first
        var ops = part["ops"] as? [[String: Any]] ?? []
        for (key, f) in links.sorted(by: { $0.key < $1.key }) {
            let parts = key.split(separator: ".").map(String.init)
            guard parts.count >= 2, let k = ops.firstIndex(where: { $0["id"] as? String == parts[0] }) else { continue }
            let v: Double
            do { v = try MockFormula.evaluate(f, values) } catch let e as MockFormula.Failure { refusal = refusal ?? e.message; continue } catch { continue }
            if parts.count == 2 {
                ops[k][parts[1]] = v
            } else if parts[1] == "params" {
                var p = ops[k]["params"] as? [String: Any] ?? [:]; p[parts[2]] = v; ops[k]["params"] = p
            } else if let i = Int(parts[2]), var a = ops[k][parts[1]] as? [Any], a.indices.contains(i) {
                a[i] = v; ops[k][parts[1]] = a
            } else if let skv = ops[k][parts[1]], var sk = CadSketch(CadValue(json: skv)),
                      let ri = sk.rules.firstIndex(where: { $0.id == parts[2] }) {
                sk.rules[ri].value = v
                let s = MockSketchSolver.solve(sk)
                if s.solved {
                    for (id, pt) in s.points { sk.points[id] = pt }
                    for (id, r) in s.radii { if let ei = sk.entities.firstIndex(where: { $0.id == id }) { sk.entities[ei].r = r } }
                }
                ops[k][parts[1]] = sk.json
            }
        }
        part["ops"] = ops
        part["variables"] = defs.map { d -> [String: Any] in
            var o = d
            if let n = d["name"] as? String, let v = values[n] { o["value"] = v }
            return o
        }
        let report: [[String: Any]] = defs.compactMap { d in
            guard let n = d["name"] as? String else { return nil }
            return ["name": n, "value": values[n] as Any? ?? NSNull(), "formula": d["formula"] as Any? ?? NSNull(),
                    "problem": problems[n] as Any? ?? NSNull()]
        }
        return Resolved(part: part, variables: report, refusal: refusal)
    }
}

extension MockHub {
    func cadSketchSolve(sketch: [String: Any]) async throws -> CadSketchSolution {
        cadSketchSolveCalls.append(sketch)
        return try MockSketchSolver.solve(sketch)
    }
}
