import Foundation
import CoreGraphics

/// The sketch pad's rules, with no screen in them: what a tap does to a list of points, what a drag does, and when the
/// result is a drawing the Mac can build.
///
/// The check for "this outline crosses itself" is the SAME ONE the hub makes (`defs_sketch.outline_problem`), word for
/// word where it can be, so the pad can say so while a finger is still moving and the Mac never has to refuse a drawing it
/// was handed. Points are millimetres, [across, back] from the middle of the sketch.
struct SketchDocument: Equatable {
    enum Mode: String { case closed, smooth, open, profile }

    private(set) var points: [[Double]]
    let mode: Mode
    let minPoints: Int
    let maxPoints: Int
    /// A point may be this far from the middle, either way (the hub's own limit).
    let extent: Double
    /// Snap to this many millimetres when it is above zero.
    var snap: Double = 0

    init(points: [[Double]], mode: Mode, minPoints: Int, maxPoints: Int, extent: Double = 300) {
        self.points = points; self.mode = mode; self.minPoints = minPoints; self.maxPoints = maxPoints; self.extent = extent
    }

    init(param: ShapeParam, points: [[Double]]) {
        self.init(points: points, mode: Mode(rawValue: param.drawing) ?? .closed,
                  minPoints: param.minPoints, maxPoints: param.maxPoints, extent: param.extent)
    }

    var isClosed: Bool { mode != .open }

    // MARK: Editing

    /// A point as it will be stored: inside the hub's limits, on the snap grid, and for a profile, never left of the middle line.
    func tidy(_ p: CGPoint) -> [Double] {
        var x = Double(p.x), y = Double(p.y)
        if snap > 0 { x = (x / snap).rounded() * snap; y = (y / snap).rounded() * snap }
        if mode == .profile { x = max(x, 0) }
        x = min(max(x, -extent), extent); y = min(max(y, -extent), extent)
        return [(x * 100).rounded() / 100, (y * 100).rounded() / 100]
    }

    var canAdd: Bool { points.count < maxPoints }
    var canRemove: Bool { points.count > minPoints }

    /// Add a point where the finger went down. Near an existing line it goes INTO that line, between its two ends, so an
    /// outline can be reshaped without rebuilding it; anywhere else it is added at the end. -> the new point's index.
    @discardableResult
    mutating func add(at p: CGPoint, nearEdgeWithin tolerance: Double) -> Int? {
        guard canAdd else { return nil }
        let q = tidy(p)
        if points.count >= 2 {
            var best: (Int, Double)?
            let segments = isClosed && points.count >= 3 ? points.count : points.count - 1
            for i in 0..<segments {
                let d = Self.distance(from: CGPoint(x: q[0], y: q[1]), toSegment: pt(i), pt((i + 1) % points.count))
                if d <= tolerance, d < (best?.1 ?? .infinity) { best = (i, d) }
            }
            if let (i, _) = best { points.insert(q, at: i + 1); return i + 1 }
        }
        points.append(q)
        return points.count - 1
    }

    mutating func move(_ index: Int, to p: CGPoint) {
        guard points.indices.contains(index) else { return }
        points[index] = tidy(p)
    }

    @discardableResult
    mutating func remove(_ index: Int) -> Bool {
        guard canRemove, points.indices.contains(index) else { return false }
        points.remove(at: index)
        return true
    }

    mutating func replace(_ new: [[Double]]) { points = new }
    mutating func clear() { points = [] }

    func pt(_ i: Int) -> CGPoint { CGPoint(x: points[i][0], y: points[i][1]) }

    /// The index of the point nearest `p` within `radius` millimetres, if any.
    func hit(_ p: CGPoint, radius: Double) -> Int? {
        var best: (Int, Double)?
        for i in points.indices {
            let d = hypot(Double(pt(i).x - p.x), Double(pt(i).y - p.y))
            if d <= radius, d < (best?.1 ?? .infinity) { best = (i, d) }
        }
        return best?.0
    }

    // MARK: Checking

    struct Problem: Equatable {
        let message: String
        /// The two lines to draw in red, as the index of each line's first point; empty for a problem that is not a crossing.
        let segments: [Int]
    }

    var count: Int { points.count }

    /// Why this cannot be built yet, in a sentence, or nil when it can. Written to match the hub's own sentences.
    var problem: Problem? {
        if points.count < minPoints {
            let more = minPoints - points.count
            return Problem(message: points.isEmpty ? "Tap to place the first point."
                           : "Add \(more) more point\(more == 1 ? "" : "s") (it needs at least \(minPoints)).", segments: [])
        }
        let n = points.count
        for i in 0..<n {
            let j = (i + 1) % n
            if (isClosed || j != 0), hypot(pt(i).x - pt(j).x, pt(i).y - pt(j).y) < 0.2 {
                return Problem(message: "Points \(i + 1) and \(j + 1) are in the same place. Move one of them.", segments: [])
            }
        }
        let segs = isClosed ? n : n - 1
        for i in 0..<segs {
            for j in (i + 1)..<max(segs, i + 1) {
                if isClosed && (j == i + 1 || (i == 0 && j == segs - 1)) { continue }
                if !isClosed && j == i + 1 { continue }
                if Self.segmentsCross(pt(i), pt((i + 1) % n), pt(j), pt((j + 1) % n)) {
                    return Problem(message: "The line from point \(i + 1) to \((i + 1) % n + 1) crosses the line from point \(j + 1) to \((j + 1) % n + 1). Move a point so the outline does not cross itself.",
                                   segments: [i, j])
                }
            }
        }
        if isClosed, abs(area) < 1 { return Problem(message: "Those points enclose almost no area.", segments: []) }
        if mode == .profile, (points.map { $0[0] }.max() ?? 0) < 1 {
            return Problem(message: "The profile is flat against the middle line, so there is nothing to spin.", segments: [])
        }
        return nil
    }

    var isBuildable: Bool { problem == nil }

    /// Signed area of the outline in square millimetres.
    var area: Double {
        guard points.count >= 3 else { return 0 }
        var s = 0.0
        for i in points.indices { let j = (i + 1) % points.count; s += points[i][0] * points[j][1] - points[j][0] * points[i][1] }
        return s / 2
    }

    /// Width and height of the drawing in millimetres, or nil with fewer than two points.
    var size: (width: Double, height: Double)? {
        guard points.count >= 2 else { return nil }
        let xs = points.map { $0[0] }, ys = points.map { $0[1] }
        return (xs.max()! - xs.min()!, ys.max()! - ys.min()!)
    }

    // MARK: Geometry

    static func segmentsCross(_ a: CGPoint, _ b: CGPoint, _ c: CGPoint, _ d: CGPoint) -> Bool {
        func orient(_ p: CGPoint, _ q: CGPoint, _ r: CGPoint) -> Double {
            Double((q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x))
        }
        func on(_ p: CGPoint, _ q: CGPoint, _ r: CGPoint) -> Bool {
            min(p.x, q.x) - 1e-9 <= r.x && r.x <= max(p.x, q.x) + 1e-9 && min(p.y, q.y) - 1e-9 <= r.y && r.y <= max(p.y, q.y) + 1e-9
        }
        let o1 = orient(a, b, c), o2 = orient(a, b, d), o3 = orient(c, d, a), o4 = orient(c, d, b)
        if ((o1 > 0) != (o2 > 0)) && ((o3 > 0) != (o4 > 0)) && o1 != 0 && o2 != 0 && o3 != 0 && o4 != 0 { return true }
        return (o1 == 0 && on(a, b, c)) || (o2 == 0 && on(a, b, d)) || (o3 == 0 && on(c, d, a)) || (o4 == 0 && on(c, d, b))
    }

    static func distance(from p: CGPoint, toSegment a: CGPoint, _ b: CGPoint) -> Double {
        let dx = Double(b.x - a.x), dy = Double(b.y - a.y)
        let len2 = dx * dx + dy * dy
        if len2 == 0 { return hypot(Double(p.x - a.x), Double(p.y - a.y)) }
        let t = max(0, min(1, (Double(p.x - a.x) * dx + Double(p.y - a.y) * dy) / len2))
        return hypot(Double(p.x - a.x) - t * dx, Double(p.y - a.y) - t * dy)
    }

    /// A smooth curve through the points (Catmull-Rom), as many short straight pieces as it takes to look round.
    /// The hub draws its own spline through the same points; this is the preview of it while drawing.
    func smoothCurve(samplesPerSegment: Int = 14) -> [CGPoint] {
        let n = points.count
        guard n >= 3 else { return points.indices.map { pt($0) } }
        var out: [CGPoint] = []
        for i in 0..<n {
            let p0 = pt((i - 1 + n) % n), p1 = pt(i), p2 = pt((i + 1) % n), p3 = pt((i + 2) % n)
            for s in 0..<samplesPerSegment {
                let t = CGFloat(s) / CGFloat(samplesPerSegment), t2 = t * t, t3 = t2 * t
                func c(_ a: CGFloat, _ b: CGFloat, _ cc: CGFloat, _ d: CGFloat) -> CGFloat {
                    0.5 * ((2 * b) + (-a + cc) * t + (2 * a - 5 * b + 4 * cc - d) * t2 + (-a + 3 * b - 3 * cc + d) * t3)
                }
                out.append(CGPoint(x: c(p0.x, p1.x, p2.x, p3.x), y: c(p0.y, p1.y, p2.y, p3.y)))
            }
        }
        return out
    }
}
