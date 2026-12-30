import Foundation

/// MAINSAIL-GRADE BED MESH: the numbers and the transformations behind the bed screen, with no view in sight so every one
/// of them is testable.
///
/// What is here: the measured points as points on the bed; lowest / highest / range / mean / standard deviation; a plain
/// sentence about how flat that is; the best-fit tilt and the surface with it taken away; a mesh resampled onto another
/// mesh's points; and the difference between today's bed and the bed as it was when an earlier print began.
///
/// Everything works in BED MILLIMETRES, never in grid indices. Klipper's adaptive meshes cover only the part of the bed a print
/// uses, so two meshes from two prints usually cover different rectangles at different spacings (on an SV08 Max: 109 x 91
/// points over X 132-368, Y 106-394 against 166 x 175 over X 22-476, Y 32-468). Comparing index [3][4] of one with [3][4] of the
/// other would subtract two different places on the bed.

/// One point on the bed: where it is, in bed millimetres, and its height in millimetres.
struct BedPoint: Equatable {
    let x: Double
    let y: Double
    let z: Double
}

extension BedMesh {
    var minX: Double { minXY.first ?? 0 }
    var minY: Double { minXY.count > 1 ? minXY[1] : 0 }
    var maxX: Double { maxXY.first ?? 0 }
    var maxY: Double { maxXY.count > 1 ? maxXY[1] : 0 }

    /// Bed X of a column. The grid spans `minXY`...`maxXY` evenly, first point to last point, as Klipper lays it out.
    func x(col: Int) -> Double { cols > 1 ? minX + Double(col) / Double(cols - 1) * (maxX - minX) : minX }
    /// Bed Y of a row (row 0 is the FRONT of the bed, the lowest Y).
    func y(row: Int) -> Double { rows > 1 ? minY + Double(row) / Double(rows - 1) * (maxY - minY) : minY }

    /// Every grid point as a point on the bed.
    var points: [BedPoint] {
        guard isUsable else { return [] }
        var out: [BedPoint] = []
        out.reserveCapacity(rows * cols)
        for r in 0..<rows { let y = y(row: r); for c in 0..<cols { out.append(BedPoint(x: x(col: c), y: y, z: heights[r][c])) } }
        return out
    }

    /// The probed matrix as a mesh of its own (the same extent, coarser), or nil when the printer did not send one or it is malformed.
    var probedMesh: BedMesh? {
        let m = BedMesh(heights: probed, minXY: minXY, maxXY: maxXY, profileName: profileName, probed: probed)
        return m.isUsable ? m : nil
    }

    /// The points the probe actually measured, on the bed.
    var probedPoints: [BedPoint] { probedMesh?.points ?? [] }

    /// The same grid with every height replaced. The measured points are carried through the same function, so a transform of
    /// the surface (tilt taken away) moves the dots drawn on it with it.
    func mapped(_ f: (BedPoint) -> Double) -> BedMesh {
        func apply(_ g: [[Double]]) -> [[Double]] {
            let r = g.count, c = g.first?.count ?? 0
            guard r >= 1, c >= 1 else { return g }
            return g.enumerated().map { (ri, row) in
                let y = r > 1 ? minY + Double(ri) / Double(r - 1) * (maxY - minY) : minY
                return row.enumerated().map { (ci, z) in
                    let x = c > 1 ? minX + Double(ci) / Double(c - 1) * (maxX - minX) : minX
                    return f(BedPoint(x: x, y: y, z: z))
                }
            }
        }
        return BedMesh(heights: apply(heights), minXY: minXY, maxXY: maxXY, profileName: profileName, probed: apply(probed))
    }
}

// MARK: - The numbers

/// Lowest, highest, range, mean and standard deviation of a set of heights, in millimetres.
struct BedMeshStats: Equatable {
    let lowest: Double
    let highest: Double
    let mean: Double
    /// POPULATION standard deviation (divide by n, not n - 1): the mesh is the whole bed as measured, not a sample of some
    /// larger set of beds, so there is nothing to correct for. On a 9,919-point mesh the two differ in the fifth decimal.
    let standardDeviation: Double
    let count: Int
    var range: Double { highest - lowest }

    /// nil for no values. Non-finite values are skipped rather than allowed to turn every number into NaN.
    static func of(_ values: [Double]) -> BedMeshStats? {
        var n = 0, sum = 0.0, lo = Double.infinity, hi = -Double.infinity
        for v in values where v.isFinite { n += 1; sum += v; lo = min(lo, v); hi = max(hi, v) }
        guard n > 0 else { return nil }
        let mean = sum / Double(n)
        var sq = 0.0
        for v in values where v.isFinite { sq += (v - mean) * (v - mean) }
        return BedMeshStats(lowest: lo, highest: hi, mean: mean, standardDeviation: (sq / Double(n)).squareRoot(), count: n)
    }

    static func of(_ mesh: BedMesh) -> BedMeshStats? { of(mesh.heights.flatMap { $0 }) }
}

/// The plain sentence under the numbers.
///
/// THE BANDS, AND WHY THEY ARE THESE. A bed mesh exists so the printer can follow the bed's shape on the first layer, so the
/// question a range answers is "how much is the mesh being asked to correct". The bands are set against a 0.2 mm first layer on
/// a 0.4 mm nozzle, by far the most common setup and what both of the user's Klipper printers run:
///   * under 0.05 mm  -- less than a quarter of the first layer. The mesh has almost nothing to do.
///   * under 0.10 mm  -- half a first layer. Klipper corrects this without anyone ever seeing it.
///   * under 0.20 mm  -- up to one first layer. Corrected, and the usual state of a large bed; "flat enough for most prints".
///   * under 0.40 mm  -- up to two first layers. Still corrected, but the printer is tilting the nozzle path a lot and a
///                       wide first layer can show it; levelling is worth a look.
///   * 0.40 mm and up -- more than two first layers. Worth levelling before a big print.
/// These are GUIDANCE and the sentence says "most prints", never "pass" or "fail": what is flat enough depends on the nozzle,
/// the first layer and the part, which the app does not know. The millimetres are always shown beside it.
enum BedMeshVerdict {
    static func flatness(range: Double, label: String = "Range") -> String {
        let mm = String(format: "%.3f mm", range)
        let words: String
        switch range {
        case ..<0.05: words = "very flat, the mesh has almost nothing to correct"
        case ..<0.10: words = "flat, fine for any print"
        case ..<0.20: words = "flat enough for most prints"
        case ..<0.40: words = "uneven; the mesh corrects it, but a wide first layer may show it, so levelling the bed is worth a look"
        default: words = "very uneven; worth levelling the bed before a big print"
        }
        return "\(label) \(mm): \(words)."
    }

    /// For a DIFFERENCE between two meshes, the number that matters is the largest change anywhere, either way.
    ///
    /// Bands: a Klipper probe repeats to about 0.005-0.02 mm, and a bed measured hot versus warm moves by a few hundredths, so
    /// under 0.02 mm is "the same bed measured twice"; under 0.05 mm is ordinary print-to-print movement; under 0.10 mm (half a
    /// first layer) is noticeable; beyond that the bed, its sheet or its mounting has moved.
    static func change(largest: Double) -> String {
        let mm = String(format: "%.3f mm", largest)
        let words: String
        switch largest {
        case ..<0.02: words = "the bed has hardly changed; that is within what the probe repeats to"
        case ..<0.05: words = "a small change, normal from one print to the next"
        case ..<0.10: words = "a noticeable change; worth measuring again before a big print"
        default: words = "a large change; the bed, its sheet or its mounting has moved"
        }
        return "Largest change \(mm): \(words)."
    }
}

// MARK: - Tilt

/// The flat plane that best fits a set of points (least squares): `z = mean + slopeX * (x - centreX) + slopeY * (y - centreY)`.
///
/// Taking it away shows the bed's own SHAPE (a bowl, a ridge, one low corner) with the overall lean removed. The lean is what
/// levelling screws or Klipper's Z tilt adjust; the shape is what is left after them. Both are corrected by the mesh.
struct BedPlane: Equatable {
    let centreX: Double
    let centreY: Double
    let mean: Double
    /// Millimetres of height per millimetre along X and along Y.
    let slopeX: Double
    let slopeY: Double

    func z(x: Double, y: Double) -> Double { mean + slopeX * (x - centreX) + slopeY * (y - centreY) }

    /// nil when the points do not span a plane (fewer than three, or all on one line).
    ///
    /// Centred on the points' own middle before solving, so the 3 x 3 normal equations collapse to a 2 x 2 one with no
    /// big-number cancellation (bed coordinates are hundreds of mm, heights hundredths).
    static func fit(_ points: [BedPoint]) -> BedPlane? {
        let pts = points.filter { $0.x.isFinite && $0.y.isFinite && $0.z.isFinite }
        guard pts.count >= 3 else { return nil }
        let n = Double(pts.count)
        let cx = pts.reduce(0) { $0 + $1.x } / n, cy = pts.reduce(0) { $0 + $1.y } / n, cz = pts.reduce(0) { $0 + $1.z } / n
        var sxx = 0.0, sxy = 0.0, syy = 0.0, sxz = 0.0, syz = 0.0
        for p in pts {
            let dx = p.x - cx, dy = p.y - cy, dz = p.z - cz
            sxx += dx * dx; sxy += dx * dy; syy += dy * dy; sxz += dx * dz; syz += dy * dz
        }
        let det = sxx * syy - sxy * sxy
        guard abs(det) > 1e-12 * max(sxx * syy, 1e-300) else { return nil }
        return BedPlane(centreX: cx, centreY: cy, mean: cz,
                        slopeX: (sxz * syy - syz * sxy) / det, slopeY: (syz * sxx - sxz * sxy) / det)
    }
}

// MARK: - Resampling and the difference between two meshes

enum BedMeshResample {
    /// How far outside a mesh's extent a point may sit and still count as inside: floating-point noise in the extents the
    /// printer reports (SV08 says 368.17600000000004), not a licence to extrapolate.
    static let tolerance = 0.01

    /// The mesh's height at a bed position, by BILINEAR interpolation between its four nearest points: a weighted blend, the
    /// nearer a point the more it counts. nil outside the mesh: a height is never invented for a place it did not measure.
    static func height(of mesh: BedMesh, x: Double, y: Double) -> Double? {
        guard mesh.isUsable else { return nil }
        let w = mesh.maxX - mesh.minX, d = mesh.maxY - mesh.minY
        guard w > 0, d > 0,
              x >= mesh.minX - tolerance, x <= mesh.maxX + tolerance,
              y >= mesh.minY - tolerance, y <= mesh.maxY + tolerance else { return nil }
        let fx = min(max((x - mesh.minX) / w, 0), 1) * Double(mesh.cols - 1)
        let fy = min(max((y - mesh.minY) / d, 0), 1) * Double(mesh.rows - 1)
        let c0 = min(Int(fx.rounded(.down)), mesh.cols - 2), r0 = min(Int(fy.rounded(.down)), mesh.rows - 2)
        let tx = fx - Double(c0), ty = fy - Double(r0)
        let h = mesh.heights
        let front = h[r0][c0] * (1 - tx) + h[r0][c0 + 1] * tx
        let back = h[r0 + 1][c0] * (1 - tx) + h[r0 + 1][c0 + 1] * tx
        return front * (1 - ty) + back * ty
    }

    /// Two meshes share a grid when they have the same shape over the same extent: then index [r][c] is the same place on both.
    static func sameGrid(_ a: BedMesh, _ b: BedMesh) -> Bool {
        a.rows == b.rows && a.cols == b.cols
            && abs(a.minX - b.minX) <= tolerance && abs(a.minY - b.minY) <= tolerance
            && abs(a.maxX - b.maxX) <= tolerance && abs(a.maxY - b.maxY) <= tolerance
    }
}

/// `current - earlier`, on the CURRENT mesh's points. Positive means the bed is higher there now than it was.
struct BedMeshDifference: Equatable {
    let mesh: BedMesh
    /// The earlier mesh was on a different grid, so its heights were estimated at this mesh's points (bilinear).
    let resampled: Bool
    /// Only part of the current mesh is covered by the earlier one, so only that part is shown.
    let cropped: Bool

    /// nil when the meshes overlap in fewer than 2 x 2 of the current mesh's points: there is nothing to compare.
    static func between(current: BedMesh, earlier: BedMesh) -> BedMeshDifference? {
        guard current.isUsable, earlier.isUsable else { return nil }
        if BedMeshResample.sameGrid(current, earlier) {
            let h = zip(current.heights, earlier.heights).map { zip($0, $1).map { $0 - $1 } }
            return BedMeshDifference(mesh: BedMesh(heights: h, minXY: current.minXY, maxXY: current.maxXY, profileName: current.profileName),
                                     resampled: false, cropped: false)
        }
        let t = BedMeshResample.tolerance
        let cols = (0..<current.cols).filter { let x = current.x(col: $0); return x >= earlier.minX - t && x <= earlier.maxX + t }
        let rows = (0..<current.rows).filter { let y = current.y(row: $0); return y >= earlier.minY - t && y <= earlier.maxY + t }
        // Both are contiguous runs: a grid's columns are evenly spaced and the earlier extent is one interval.
        guard cols.count >= 2, rows.count >= 2, let c0 = cols.first, let c1 = cols.last, let r0 = rows.first, let r1 = rows.last else { return nil }
        var h: [[Double]] = []
        h.reserveCapacity(rows.count)
        for r in r0...r1 {
            let y = current.y(row: r)
            var row: [Double] = []
            row.reserveCapacity(cols.count)
            for c in c0...c1 {
                guard let then = BedMeshResample.height(of: earlier, x: current.x(col: c), y: y) else { return nil }
                row.append(current.heights[r][c] - then)
            }
            h.append(row)
        }
        let mesh = BedMesh(heights: h, minXY: [current.x(col: c0), current.y(row: r0)],
                           maxXY: [current.x(col: c1), current.y(row: r1)], profileName: current.profileName)
        return BedMeshDifference(mesh: mesh, resampled: true, cropped: rows.count < current.rows || cols.count < current.cols)
    }
}

// MARK: - What the screen draws

/// Which surface: Klipper's smoothed one (interpolated between the probe points) or the probe points alone.
enum BedMeshSource: String, CaseIterable, Identifiable {
    case smoothed, probed
    var id: String { rawValue }
    var title: String { self == .smoothed ? "Smoothed" : "Probed only" }
}

/// Everything the bed screen draws for one choice of options, worked out once.
struct BedMeshDisplay: Equatable {
    /// The surface to draw (smoothed or probed; tilt removed or not; or the difference from an earlier mesh).
    let mesh: BedMesh
    /// The measured points, in the same frame as `mesh` (tilt removed with it). Empty when comparing.
    let points: [BedPoint]
    let stats: BedMeshStats
    let verdict: String
    /// Plain sentences saying what is being shown and what was done to it.
    let notes: [String]
    let isDifference: Bool

    /// `earlier` is the mesh recorded when an earlier print began, `earlierName` how to name it ("the start of Saxon_Helmet, 21 Oct").
    static func make(current: BedMesh, source: BedMeshSource, removeTilt: Bool,
                     earlier: BedMesh? = nil, earlierName: String? = nil) -> BedMeshDisplay? {
        guard current.isUsable else { return nil }
        var notes: [String] = []
        let probedNow = current.probedMesh
        var surface = current
        if source == .probed {
            if let p = probedNow { surface = p } else { notes.append("This printer did not send its measured points, so the smoothed surface is shown.") }
        }
        var points = source == .probed && probedNow != nil ? surface.points : current.probedPoints
        var isDifference = false

        if let earlier {
            var then = earlier
            if source == .probed {
                if let p = earlier.probedMesh { then = p } else { notes.append("The earlier mesh has no measured points kept, so its smoothed surface is used.") }
            }
            guard let diff = BedMeshDifference.between(current: surface, earlier: then) else {
                return nil
            }
            surface = diff.mesh
            points = []
            isDifference = true
            let name = earlierName ?? "the earlier mesh"
            notes.append("Showing how the bed changed since \(name): red is higher now than then, blue is lower now, pale is unchanged.")
            if diff.resampled {
                notes.append("The two meshes were measured on different grids, so the earlier heights were estimated at today's points by blending its four nearest points (bilinear).")
            }
            if diff.cropped {
                notes.append(String(format: "Only the part of the bed both meshes cover is shown: X %.0f to %.0f mm, Y %.0f to %.0f mm.",
                                    surface.minX, surface.maxX, surface.minY, surface.maxY))
            }
        }

        var tiltPlane: BedPlane?
        if removeTilt, let plane = BedPlane.fit(surface.points) {
            tiltPlane = plane
            surface = surface.mapped { $0.z - plane.z(x: $0.x, y: $0.y) }
            points = points.map { BedPoint(x: $0.x, y: $0.y, z: $0.z - plane.z(x: $0.x, y: $0.y)) }
            let acrossX = plane.slopeX * (surface.maxX - surface.minX), acrossY = plane.slopeY * (surface.maxY - surface.minY)
            notes.append(String(format: "Tilt removed: the best-fit flat plane is taken away, so this is the bed's own shape. "
                                + "It leaned %.3f mm from left to right and %.3f mm from front to back (%@).",
                                acrossX, acrossY, isDifference ? "the change in lean between the two" : "levelling or Z tilt adjusts that part"))
        }

        guard let stats = BedMeshStats.of(surface) else { return nil }
        let verdict: String
        if isDifference {
            verdict = BedMeshVerdict.change(largest: max(abs(stats.lowest), abs(stats.highest)))
        } else {
            verdict = BedMeshVerdict.flatness(range: stats.range, label: tiltPlane != nil ? "Range without tilt" : "Range")
        }
        return BedMeshDisplay(mesh: surface, points: points, stats: stats, verdict: verdict, notes: notes, isDifference: isDifference)
    }

    /// "Lowest", "-0.067 mm" and so on, in the order the screen shows them.
    var statRows: [(label: String, value: String)] {
        [("Lowest", String(format: "%+.3f mm", stats.lowest)),
         ("Highest", String(format: "%+.3f mm", stats.highest)),
         ("Range", String(format: "%.3f mm", stats.range)),
         // A mean of -0.0000004 (tilt removed) must not read "-0.000": rounded to the shown precision first.
         ("Mean", String(format: "%+.3f mm", abs(stats.mean) < 0.0005 ? 0 : stats.mean)),
         ("Standard deviation", String(format: "%.3f mm", stats.standardDeviation))]
    }
}

// MARK: - The flat map's geometry

/// Where things sit on the flat map. Each grid point owns one equal cell (the map is drawn a pixel per point), so point
/// (row, col) is centred at ((col + 0.5) / cols, ...). The BACK of the bed (highest Y) is at the TOP, as you look down at it
/// standing in front of the printer, which is how Mainsail and Fluidd draw it.
enum BedMeshMapGeometry {
    /// Normalised position (0...1, top-left origin) of a bed position on the map of `mesh`.
    static func position(of mesh: BedMesh, x: Double, y: Double) -> (x: Double, y: Double) {
        let w = mesh.maxX - mesh.minX, d = mesh.maxY - mesh.minY
        let fc = w > 0 ? (x - mesh.minX) / w * Double(mesh.cols - 1) : 0
        let fr = d > 0 ? (y - mesh.minY) / d * Double(mesh.rows - 1) : 0
        return ((fc + 0.5) / Double(mesh.cols), 1 - (fr + 0.5) / Double(mesh.rows))
    }

    /// The grid point under a tap at a normalised position (0...1, top-left origin).
    static func pick(_ mesh: BedMesh, nx: Double, ny: Double) -> (row: Int, col: Int, point: BedPoint)? {
        guard mesh.isUsable else { return nil }
        let col = min(max(Int((nx * Double(mesh.cols)).rounded(.down)), 0), mesh.cols - 1)
        let rowFromTop = min(max(Int((ny * Double(mesh.rows)).rounded(.down)), 0), mesh.rows - 1)
        let row = mesh.rows - 1 - rowFromTop
        return (row, col, BedPoint(x: mesh.x(col: col), y: mesh.y(row: row), z: mesh.heights[row][col]))
    }

    /// The readout for a picked point.
    static func readout(_ p: BedPoint, measured: Bool, difference: Bool) -> String {
        let what = difference ? "change" : (measured ? "measured" : "smoothed")
        return String(format: "X %.1f mm, Y %.1f mm: %+.3f mm (%@)", p.x, p.y, p.z, what)
    }
}
