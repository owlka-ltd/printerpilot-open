import XCTest
@testable import PrinterPilot

/// Stage D: the numbers behind the Mainsail-grade bed screen. Every test names the mutant it catches.
final class BedMeshAnalysisTests: XCTestCase {
    /// A grid over a bed rectangle whose height is `f(x, y)` in bed millimetres.
    private func grid(rows: Int, cols: Int, min: [Double], max: [Double], probed: [[Double]] = [],
                      _ f: (Double, Double) -> Double) -> BedMesh {
        let h = (0..<rows).map { r in
            (0..<cols).map { c in
                f(min[0] + Double(c) / Double(cols - 1) * (max[0] - min[0]), min[1] + Double(r) / Double(rows - 1) * (max[1] - min[1]))
            }
        }
        return BedMesh(heights: h, minXY: min, maxXY: max, profileName: "t", probed: probed)
    }

    // MARK: Stats

    /// MUTANT: divide by n - 1 in `BedMeshStats.of` (sample deviation gives 0.1291), or drop a term from the mean.
    func testStatsAreLowestHighestRangeMeanAndPopulationDeviation() throws {
        let s = try XCTUnwrap(BedMeshStats.of(BedMesh(heights: [[0, 0.1], [0.2, 0.3]], minXY: [0, 0], maxXY: [10, 10])))
        XCTAssertEqual(s.lowest, 0); XCTAssertEqual(s.highest, 0.3)
        XCTAssertEqual(s.range, 0.3, accuracy: 1e-12)
        XCTAssertEqual(s.mean, 0.15, accuracy: 1e-12)
        XCTAssertEqual(s.standardDeviation, 0.0125.squareRoot(), accuracy: 1e-12)
        XCTAssertEqual(s.count, 4)
        XCTAssertNil(BedMeshStats.of([]))
        XCTAssertEqual(try XCTUnwrap(BedMeshStats.of([1, .nan, 3])).mean, 2, "a NaN is skipped, never spread into every number")
    }

    /// The statRows the screen shows: three decimals, signed where a sign means something.
    /// MUTANT: change a format to %.2f.
    func testStatRowsAreMillimetresToThreeDecimals() throws {
        let m = BedMesh(heights: [[-0.0671, 0.1], [0.2, 0.2202]], minXY: [0, 0], maxXY: [10, 10])
        let d = try XCTUnwrap(BedMeshDisplay.make(current: m, source: .smoothed, removeTilt: false))
        let rows = Dictionary(uniqueKeysWithValues: d.statRows.map { ($0.label, $0.value) })
        XCTAssertEqual(rows["Lowest"], "-0.067 mm")
        XCTAssertEqual(rows["Highest"], "+0.220 mm")
        XCTAssertEqual(rows["Range"], "0.287 mm")
        XCTAssertNotNil(rows["Mean"]); XCTAssertNotNil(rows["Standard deviation"])
    }

    // MARK: Verdict bands

    /// The bands are 0.05 / 0.10 / 0.20 / 0.40 mm (see `BedMeshVerdict`).
    /// MUTANT: move any boundary, or swap two band sentences.
    func testFlatnessBands() {
        XCTAssertEqual(BedMeshVerdict.flatness(range: 0.18), "Range 0.180 mm: flat enough for most prints.")
        XCTAssertTrue(BedMeshVerdict.flatness(range: 0.049).contains("very flat"))
        XCTAssertTrue(BedMeshVerdict.flatness(range: 0.05).contains("flat, fine for any print"))
        XCTAssertTrue(BedMeshVerdict.flatness(range: 0.099).contains("fine for any print"))
        XCTAssertTrue(BedMeshVerdict.flatness(range: 0.10).contains("flat enough for most prints"))
        XCTAssertTrue(BedMeshVerdict.flatness(range: 0.20).contains("uneven"))
        XCTAssertFalse(BedMeshVerdict.flatness(range: 0.20).contains("very uneven"))
        XCTAssertTrue(BedMeshVerdict.flatness(range: 0.40).contains("very uneven"))
        XCTAssertTrue(BedMeshVerdict.flatness(range: 0.12, label: "Range without tilt").hasPrefix("Range without tilt 0.120 mm:"))
    }

    /// MUTANT: move a change boundary (0.02 / 0.05 / 0.10).
    func testChangeBands() {
        XCTAssertTrue(BedMeshVerdict.change(largest: 0.019).contains("hardly changed"))
        XCTAssertTrue(BedMeshVerdict.change(largest: 0.02).contains("small change"))
        XCTAssertTrue(BedMeshVerdict.change(largest: 0.05).contains("noticeable"))
        XCTAssertTrue(BedMeshVerdict.change(largest: 0.10).contains("large change"))
        XCTAssertTrue(BedMeshVerdict.change(largest: 0.031).hasPrefix("Largest change 0.031 mm:"))
    }

    // MARK: Tilt

    /// A pure tilt is recovered exactly, and taking it away leaves a flat bed.
    /// MUTANT: swap `slopeX`/`slopeY` numerators in `BedPlane.fit`, or forget to re-add `mean`.
    func testAPlaneIsFittedExactlyAndRemovingItLeavesNothing() throws {
        let m = grid(rows: 7, cols: 9, min: [20, 30], max: [420, 380]) { x, y in 0.05 + 0.0004 * x - 0.0002 * y }
        let p = try XCTUnwrap(BedPlane.fit(m.points))
        XCTAssertEqual(p.slopeX, 0.0004, accuracy: 1e-12)
        XCTAssertEqual(p.slopeY, -0.0002, accuracy: 1e-12)
        XCTAssertEqual(p.z(x: 100, y: 200), 0.05 + 0.04 - 0.04, accuracy: 1e-12)
        let d = try XCTUnwrap(BedMeshDisplay.make(current: m, source: .smoothed, removeTilt: true))
        XCTAssertLessThan(d.stats.range, 1e-9, "a bed that is only tilted is flat once the tilt is taken away")
        XCTAssertTrue(d.verdict.hasPrefix("Range without tilt"))
        XCTAssertTrue(d.notes.contains { $0.contains("0.160 mm from left to right") && $0.contains("-0.070 mm from front to back") },
                      "the lean is said in millimetres across the mesh: \(d.notes)")
    }

    /// A bowl on a tilt: the tilt goes, the bowl stays.
    /// MUTANT: subtract the plane from the measured points but not the surface (or the reverse).
    func testRemovingTiltKeepsTheShapeAndMovesThePointsWithIt() throws {
        func bowl(_ x: Double, _ y: Double) -> Double { let dx = (x - 200) / 200, dy = (y - 200) / 200; return 0.1 * (dx * dx + dy * dy) }
        func tilted(_ x: Double, _ y: Double) -> Double { bowl(x, y) + 0.001 * x }
        let probed: [[Double]] = (0..<5).map { (r: Int) -> [Double] in
            (0..<5).map { (c: Int) -> Double in tilted(Double(c) * 100, Double(r) * 100) }
        }
        let m = grid(rows: 9, cols: 9, min: [0, 0], max: [400, 400], probed: probed) { x, y in bowl(x, y) + 0.001 * x }
        let raw = try XCTUnwrap(BedMeshDisplay.make(current: m, source: .smoothed, removeTilt: false))
        let flat = try XCTUnwrap(BedMeshDisplay.make(current: m, source: .smoothed, removeTilt: true))
        XCTAssertGreaterThan(raw.stats.range, 0.4, "tilt of 0.4 mm plus the bowl")
        XCTAssertEqual(flat.stats.range, 0.2, accuracy: 0.03, "the bowl itself is about 0.2 mm corner to middle")
        XCTAssertEqual(flat.points.count, 25)
        // The front-left measured point sits on the surface's front-left point, before and after.
        XCTAssertEqual(flat.points[0].z, flat.mesh.heights[0][0], accuracy: 1e-9)
        XCTAssertEqual(raw.points[0].z, raw.mesh.heights[0][0], accuracy: 1e-9)
        XCTAssertEqual(flat.points[24].z, flat.mesh.heights[8][8], accuracy: 1e-9)
    }

    func testAPlaneNeedsThreePointsNotOnALine() {
        XCTAssertNil(BedPlane.fit([BedPoint(x: 0, y: 0, z: 0), BedPoint(x: 1, y: 0, z: 1)]))
        XCTAssertNil(BedPlane.fit((0..<5).map { BedPoint(x: Double($0), y: Double($0), z: 0) }), "all on one line")
    }

    // MARK: Resampling

    /// Bilinear sampling reproduces any surface of the form a + bx + cy + dxy exactly, and never extrapolates.
    /// MUTANT: swap `tx`/`ty`, or let `height(of:)` clamp instead of returning nil outside.
    func testBilinearSamplingIsExactOnABilinearSurfaceAndNilOutside() throws {
        func f(_ x: Double, _ y: Double) -> Double { 0.01 + 0.0003 * x - 0.0007 * y + 0.000001 * x * y }
        let m = grid(rows: 5, cols: 4, min: [10, 20], max: [310, 420], f)
        for (x, y) in [(10.0, 20.0), (310.0, 420.0), (123.4, 56.7), (250, 400), (11, 419)] {
            XCTAssertEqual(try XCTUnwrap(BedMeshResample.height(of: m, x: x, y: y)), f(x, y), accuracy: 1e-12, "at \(x), \(y)")
        }
        XCTAssertNil(BedMeshResample.height(of: m, x: 9, y: 100))
        XCTAssertNil(BedMeshResample.height(of: m, x: 100, y: 421))
        XCTAssertNotNil(BedMeshResample.height(of: m, x: 310.005, y: 100), "float noise on the reported extent still counts as inside")
    }

    // MARK: Difference

    /// Same grid: plain subtraction, no resampling claimed.
    /// MUTANT: subtract the other way round.
    func testDifferenceOnTheSameGridIsSubtraction() throws {
        let now = BedMesh(heights: [[0.1, 0.2], [0.3, 0.4]], minXY: [0, 0], maxXY: [100, 100])
        let then = BedMesh(heights: [[0.0, 0.25], [0.3, 0.1]], minXY: [0, 0], maxXY: [100, 100])
        let d = try XCTUnwrap(BedMeshDifference.between(current: now, earlier: then))
        XCTAssertFalse(d.resampled); XCTAssertFalse(d.cropped)
        XCTAssertEqual(d.mesh.heights[0][0], 0.1, accuracy: 1e-12, "higher now: positive")
        XCTAssertEqual(d.mesh.heights[0][1], -0.05, accuracy: 1e-12, "lower now: negative")
        XCTAssertEqual(d.mesh.heights[1][1], 0.3, accuracy: 1e-12)
    }

    /// Different grids over different rectangles (the real case: two adaptive meshes). The earlier mesh is sampled at TODAY's
    /// points by bed position, and only the overlap is kept.
    /// MUTANT: subtract by index instead of resampling, or keep columns outside the earlier extent.
    func testDifferenceAcrossGridsResamplesByBedPositionAndCropsToTheOverlap() throws {
        func then(_ x: Double, _ y: Double) -> Double { 0.002 * x - 0.001 * y }
        let earlier = grid(rows: 6, cols: 11, min: [0, 0], max: [300, 250], then)
        // Today: a finer grid over X 100-400, Y 50-300, 0.05 mm higher everywhere than it was.
        let current = grid(rows: 11, cols: 13, min: [100, 50], max: [400, 300]) { x, y in then(x, y) + 0.05 }
        let d = try XCTUnwrap(BedMeshDifference.between(current: current, earlier: earlier))
        XCTAssertTrue(d.resampled); XCTAssertTrue(d.cropped)
        XCTAssertEqual(d.mesh.minX, 100, accuracy: 1e-9)
        XCTAssertEqual(d.mesh.maxX, 300, accuracy: 1e-9, "today's columns past X 300 have no earlier height")
        XCTAssertEqual(d.mesh.minY, 50, accuracy: 1e-9)
        XCTAssertEqual(d.mesh.maxY, 250, accuracy: 1e-9)
        XCTAssertEqual(d.mesh.cols, 9); XCTAssertEqual(d.mesh.rows, 9)
        for row in d.mesh.heights { for v in row { XCTAssertEqual(v, 0.05, accuracy: 1e-9) } }

        let shown = try XCTUnwrap(BedMeshDisplay.make(current: current, source: .smoothed, removeTilt: false, earlier: earlier, earlierName: "then"))
        XCTAssertTrue(shown.isDifference)
        XCTAssertTrue(shown.points.isEmpty, "no measured dots on a difference")
        XCTAssertTrue(shown.verdict.hasPrefix("Largest change 0.050 mm"))
        XCTAssertTrue(shown.notes.contains { $0.contains("bilinear") }, "says it resampled")
        XCTAssertTrue(shown.notes.contains { $0.contains("X 100 to 300 mm") }, "says which part is shown")
    }

    func testMeshesThatDoNotOverlapHaveNoDifference() {
        let a = grid(rows: 3, cols: 3, min: [0, 0], max: [100, 100]) { _, _ in 0 }
        let b = grid(rows: 3, cols: 3, min: [200, 200], max: [300, 300]) { _, _ in 0 }
        XCTAssertNil(BedMeshDifference.between(current: a, earlier: b))
        XCTAssertNil(BedMeshDisplay.make(current: a, source: .smoothed, removeTilt: false, earlier: b))
    }

    // MARK: Probed points and the probed-only surface

    /// MUTANT: draw the probed matrix with the smoothed grid's spacing, or ignore `source`.
    func testProbedPointsSpanTheMeshAndProbedOnlyDrawsThem() throws {
        let probed = [[0.0, 0.1, 0.2], [0.3, 0.4, 0.5]]
        let m = grid(rows: 5, cols: 7, min: [100, 50], max: [400, 250], probed: probed) { _, _ in 0.25 }
        let pts = m.probedPoints
        XCTAssertEqual(pts.count, 6)
        XCTAssertEqual(pts[0], BedPoint(x: 100, y: 50, z: 0))
        XCTAssertEqual(pts[2], BedPoint(x: 400, y: 50, z: 0.2))
        XCTAssertEqual(pts[5], BedPoint(x: 400, y: 250, z: 0.5))
        let smooth = try XCTUnwrap(BedMeshDisplay.make(current: m, source: .smoothed, removeTilt: false))
        XCTAssertEqual(smooth.mesh.cols, 7); XCTAssertEqual(smooth.points.count, 6)
        let only = try XCTUnwrap(BedMeshDisplay.make(current: m, source: .probed, removeTilt: false))
        XCTAssertEqual(only.mesh.cols, 3); XCTAssertEqual(only.mesh.rows, 2)
        XCTAssertEqual(only.stats.range, 0.5, accuracy: 1e-12)
        // No probed matrix: falls back to the smoothed surface, and says so.
        let none = try XCTUnwrap(BedMeshDisplay.make(current: grid(rows: 3, cols: 3, min: [0, 0], max: [1, 1]) { x, _ in x },
                                                     source: .probed, removeTilt: false))
        XCTAssertEqual(none.mesh.cols, 3)
        XCTAssertTrue(none.notes.contains { $0.contains("did not send its measured points") })
    }

    /// The hub's `probed` key reaches the model; an older reply without it still decodes.
    /// MUTANT: drop `probed` from `BedMesh.CodingKeys`.
    func testTheProbedMatrixIsDecoded() throws {
        let json = #"{"profile":"adaptive","mesh":[[0,0.1],[0.2,0.3]],"probed":[[0,0.3],[0.1,0.2]],"min":[1,2],"max":[3,4]}"#
        let m = try HubCoding.makeDecoder().decode(BedMesh.self, from: Data(json.utf8))
        XCTAssertEqual(m.probed, [[0, 0.3], [0.1, 0.2]])
        let old = try HubCoding.makeDecoder().decode(BedMesh.self, from: Data(#"{"mesh":[[0,1],[2,3]]}"#.utf8))
        XCTAssertTrue(old.probed.isEmpty)
        XCTAssertNil(old.probedMesh)
    }

    // MARK: The flat map

    /// Back of the bed at the top: a tap in the top-left corner is the BACK-left point.
    /// MUTANT: drop the `rows - 1 -` flip in `pick`, or in `BedMeshMapImage.render`.
    func testTheMapPutsTheBackOfTheBedAtTheTop() throws {
        let m = BedMesh(heights: [[1, 2, 3], [4, 5, 6]], minXY: [0, 0], maxXY: [200, 100])
        let tl = try XCTUnwrap(BedMeshMapGeometry.pick(m, nx: 0.01, ny: 0.01))
        XCTAssertEqual(tl.point, BedPoint(x: 0, y: 100, z: 4))
        let br = try XCTUnwrap(BedMeshMapGeometry.pick(m, nx: 0.99, ny: 0.99))
        XCTAssertEqual(br.point, BedPoint(x: 200, y: 0, z: 3))
        let mid = BedMeshMapGeometry.position(of: m, x: 100, y: 100)
        XCTAssertEqual(mid.x, 0.5, accuracy: 1e-12); XCTAssertEqual(mid.y, 0.25, accuracy: 1e-12)
        // Round trip: a point's position picks that point.
        let back = try XCTUnwrap(BedMeshMapGeometry.pick(m, nx: mid.x, ny: mid.y))
        XCTAssertEqual(back.point, BedPoint(x: 100, y: 100, z: 5))
        XCTAssertEqual(BedMeshMapGeometry.readout(tl.point, measured: true, difference: false), "X 0.0 mm, Y 100.0 mm: +4.000 mm (measured)")

        let img = try XCTUnwrap(BedMeshMapImage.render(BedMesh(heights: [[-1, -1], [1, 1]], minXY: [0, 0], maxXY: [1, 1])))
        var px = [UInt8](repeating: 0, count: 16)
        let ctx = try XCTUnwrap(CGContext(data: &px, width: 2, height: 2, bitsPerComponent: 8, bytesPerRow: 8,
                                          space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
        ctx.draw(img, in: CGRect(x: 0, y: 0, width: 2, height: 2))
        // CGContext memory is top row first: the back row (high, red) is on top.
        XCTAssertGreaterThan(Int(px[0]), Int(px[2]) + 100, "top-left is red (the high back row): \(px[0...3])")
        XCTAssertGreaterThan(Int(px[10]), Int(px[8]) + 100, "bottom-left is blue (the low front row): \(px[8...11])")
    }

    // MARK: Compare list

    /// Only prints with a captured mesh are offered, newest first, named by time and file.
    /// MUTANT: drop the `captured` filter, or sort oldest first.
    func testEarlierMeshesAreCapturedOnesNewestFirst() throws {
        let t0 = Date(timeIntervalSince1970: 1_760_000_000)
        func a(_ id: String, _ dt: TimeInterval, _ status: String?, _ file: String?) -> LedgerAttempt {
            var x = LedgerAttempt(attemptId: id, printerId: "p", startedAt: t0.addingTimeInterval(dt), bedMeshStatus: status)
            x.printerFile = file
            return x
        }
        let list = BedMeshEarlier.from([a("old", 0, "captured", "a.gcode"), a("none", 50, "unsupported", nil),
                                        a("new", 100, "captured", "Saxons_Helmet_120pct_SV08Max_PLA_0.2_17h.gcode")])
        XCTAssertEqual(list.map(\.attemptId), ["new", "old"])
        XCTAssertTrue(list[0].title.hasSuffix("· Saxons_Helmet_120pct_SV08Ma…"), list[0].title)
        XCTAssertFalse(list[0].title.contains(".gcode"))

        let json = #"[{"attempt_id":"x","printer_id":"p","started_at":"2025-04-09T23:22:44Z","bed_mesh_status":"captured","printer_file":"f.gcode"}]"#
        let decoded = try HubCoding.makeDecoder().decode([LedgerAttempt].self, from: Data(json.utf8))
        XCTAssertEqual(decoded.first?.printerFile, "f.gcode")

        // The light read used by "Compare": the four keys, and a record whose OTHER fields it could not even decode still reads.
        let heavy = #"[{"attempt_id":"y","printer_id":"p","started_at":"2025-04-08T17:28:36Z","bed_mesh_status":"captured","printer_file":"g.gcode","eta_predictions":[{"at":"not a date"}],"interventions":"many"}]"#
        let light = try HubCoding.makeDecoder().decode(LossyList<LedgerMeshEntry>.self, from: Data(heavy.utf8)).items
        XCTAssertEqual(light.map(\.attemptId), ["y"])
        XCTAssertEqual(BedMeshEarlier.from(light).first?.file, "g.gcode")
    }
}
