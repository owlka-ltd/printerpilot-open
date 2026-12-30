import XCTest
@testable import PrinterPilot

/// The sketch pad's rules. The crossing cases are the same ones `hub/tests/test_cad_shapes.py` checks on the Mac, so the pad
/// and the hub cannot disagree about which drawings are acceptable.
final class SketchGeometryTests: XCTestCase {
    // MARK: Crossing, the same cases as the hub

    func testSegmentsCrossExactlyAsTheHubSays() {
        let c = SketchDocument.segmentsCross
        XCTAssertTrue(c(CGPoint(x: 0, y: 0), CGPoint(x: 10, y: 10), CGPoint(x: 0, y: 10), CGPoint(x: 10, y: 0)))
        XCTAssertFalse(c(CGPoint(x: 0, y: 0), CGPoint(x: 10, y: 0), CGPoint(x: 0, y: 5), CGPoint(x: 10, y: 5)))
        XCTAssertTrue(c(CGPoint(x: 0, y: 0), CGPoint(x: 10, y: 0), CGPoint(x: 5, y: 0), CGPoint(x: 15, y: 0)), "collinear overlap")
        XCTAssertTrue(c(CGPoint(x: 0, y: 0), CGPoint(x: 10, y: 0), CGPoint(x: 10, y: 0), CGPoint(x: 10, y: 10)), "touching at an end")
        XCTAssertFalse(c(CGPoint(x: 0, y: 0), CGPoint(x: 1, y: 1), CGPoint(x: 2, y: 2), CGPoint(x: 3, y: 3)), "collinear, apart")
    }

    func testABowTieIsRefusedWithTheTwoLinesNamedAndAHouseIsFine() {
        let bow = doc([[-20, -20], [20, 20], [20, -20], [-20, 20]])
        let p = bow.problem
        XCTAssertEqual(p?.segments, [0, 2])
        XCTAssertEqual(p?.message, "The line from point 1 to 2 crosses the line from point 3 to 4. Move a point so the outline does not cross itself.")
        XCTAssertNil(doc([[-25, -20], [25, -20], [25, 10], [0, 30], [-25, 10]]).problem)
        XCTAssertTrue(doc([[-25, -20], [25, -20], [25, 10]]).isBuildable, "a triangle is the least there can be")
    }

    func testTheOtherWaysADrawingFails() {
        XCTAssertEqual(doc([]).problem?.message, "Tap to place the first point.")
        XCTAssertEqual(doc([[0, 0]]).problem?.message, "Add 2 more points (it needs at least 3).")
        XCTAssertEqual(doc([[0, 0], [10, 0]]).problem?.message, "Add 1 more point (it needs at least 3).")
        XCTAssertEqual(doc([[0, 0], [10, 0], [20, 0]]).problem?.message, "Those points enclose almost no area.")
        XCTAssertEqual(doc([[0, 0], [0, 0.05], [5, 5]]).problem?.message, "Points 1 and 2 are in the same place. Move one of them.")
    }

    func testALineAndAProfileHaveTheirOwnRules() {
        XCTAssertNil(doc([[0, 0], [40, 0]], .open, min: 2).problem, "two points are a line")
        XCTAssertNotNil(doc([[0, 0], [10, 0], [10, 10], [5, 0]], .open, min: 2).problem, "a line may not cross itself either")
        XCTAssertNil(doc([[0, 0], [10, 0], [10, 10], [5, 10], [5, 4]], .open, min: 2).problem, "a hook shape does not cross itself")
        let flat = doc([[0, 0], [0.5, 0], [0, 9]], .profile)
        XCTAssertEqual(flat.problem?.message, "The profile is flat against the middle line, so there is nothing to spin.")
        XCTAssertNil(doc([[0, 0], [10, 0], [10, 20], [0, 20]], .profile).problem)
    }

    // MARK: Editing

    func testATapAddsAPointAtTheEndAndOneNearALineGoesIntoThatLine() {
        var d = doc([[0, 0], [40, 0], [40, 40]])
        d.snap = 0
        XCTAssertEqual(d.add(at: CGPoint(x: 20, y: 1), nearEdgeWithin: 3), 1, "put into the line between point 1 and 2")
        XCTAssertEqual(d.points, [[0, 0], [20, 1], [40, 0], [40, 40]])
        XCTAssertEqual(d.add(at: CGPoint(x: -30, y: 30), nearEdgeWithin: 3), 4, "far from every line: the end")
        XCTAssertEqual(d.count, 5)
        // the closing line counts for a closed outline, not for an open one
        var closed = doc([[0, 0], [40, 0], [40, 40]]); closed.snap = 0
        XCTAssertEqual(closed.add(at: CGPoint(x: 19, y: 20), nearEdgeWithin: 2), 3, "onto the closing line, after the last point")
        var open = doc([[0, 0], [40, 0], [40, 40]], .open, min: 2); open.snap = 0
        XCTAssertEqual(open.add(at: CGPoint(x: 19, y: 20), nearEdgeWithin: 2), 3)
        XCTAssertEqual(open.points.last, [19, 20], "an open line has no closing line to insert into: it is appended")
    }

    func testThereIsAMostAndALeast() {
        var d = doc([[0, 0], [10, 0], [0, 10]], max: 4)
        XCTAssertNotNil(d.add(at: CGPoint(x: 10, y: 10), nearEdgeWithin: 0))
        XCTAssertNil(d.add(at: CGPoint(x: 50, y: 50), nearEdgeWithin: 0), "the fifth point is refused")
        XCTAssertFalse(d.canAdd)
        XCTAssertTrue(d.remove(3))
        XCTAssertFalse(d.remove(2), "it cannot go below its least")
        XCTAssertEqual(d.count, 3)
    }

    func testPointsAreKeptInsideWhatTheHubAccepts() {
        var d = doc([[0, 0], [10, 0], [0, 10]], extent: 100)
        d.snap = 0
        d.move(1, to: CGPoint(x: 500, y: -500))
        XCTAssertEqual(d.points[1], [100, -100], "within the hub's limit either way")
        var spin = doc([[0, 0], [10, 0], [0, 10]], .profile)
        spin.move(2, to: CGPoint(x: -20, y: 30))
        XCTAssertEqual(spin.points[2], [0, 30], "a profile cannot cross its middle line")
    }

    func testSnappingPutsPointsOnTheGridAndTypedNumbersAreNeverSnapped() {
        var d = doc([[0, 0], [10, 0], [0, 10]])
        d.snap = 5
        d.move(0, to: CGPoint(x: 11.9, y: -2.4))
        XCTAssertEqual(d.points[0], [10, 0])
        d.snap = 0
        d.move(0, to: CGPoint(x: 11.9, y: -2.4))
        XCTAssertEqual(d.points[0], [11.9, -2.4])
    }

    func testTheNearestPointWithinReachIsHit() {
        let d = doc([[0, 0], [10, 0], [5, 8]])
        XCTAssertEqual(d.hit(CGPoint(x: 9, y: 1), radius: 3), 1)
        XCTAssertNil(d.hit(CGPoint(x: 30, y: 30), radius: 3))
    }

    // MARK: Measuring and curves

    func testSizeAndAreaAreInMillimetres() {
        let d = doc([[0, 0], [40, 0], [40, 30], [0, 30]])
        XCTAssertEqual(d.size?.width, 40)
        XCTAssertEqual(d.size?.height, 30)
        XCTAssertEqual(d.area, 1200, accuracy: 1e-9)
        XCTAssertNil(doc([[0, 0]]).size)
    }

    func testASmoothCurveGoesThroughEveryPointAndClosesOnItself() {
        let d = doc([[30, 0], [15, 26], [-15, 24], [-30, 0], [-12, -26], [14, -24]], .smooth)
        let curve = d.smoothCurve(samplesPerSegment: 10)
        XCTAssertEqual(curve.count, 60)
        for (i, p) in d.points.enumerated() {
            XCTAssertEqual(Double(curve[i * 10].x), p[0], accuracy: 1e-9, "the curve passes through point \(i + 1)")
            XCTAssertEqual(Double(curve[i * 10].y), p[1], accuracy: 1e-9)
        }
    }

    func testTheHubsOwnDefaultDrawingsAreAllAcceptable() throws {
        let c = try ShapeModelsTests.realCatalogue()
        for s in c.shapes {
            for p in s.params where p.kind == .points {
                let d = SketchDocument(param: p, points: p.defaultValue.points ?? [])
                XCTAssertNil(d.problem, "\(s.id) starts from a drawing the pad itself would refuse: \(d.problem?.message ?? "")")
            }
        }
    }
}

private extension SketchGeometryTests {
    func doc(_ pts: [[Double]], _ mode: SketchDocument.Mode = .closed, min: Int = 3, max: Int = 64, extent: Double = 300) -> SketchDocument {
        SketchDocument(points: pts, mode: mode, minPoints: min, maxPoints: max, extent: extent)
    }
}
