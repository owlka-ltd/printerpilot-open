import XCTest
import Metal
@testable import PrinterPilot

/// The bed mesh, as decisions rather than as a picture.
///
/// A review approved this branch and noted that nothing tested it, which was fair: the comments said
/// the logic was "kept out of the view so it is testable" and then nothing tested it. These are the
/// three things that would actually hurt someone if they broke.
final class BedMeshTests: XCTestCase {
    private func mesh(_ h: [[Double]]) -> BedMesh {
        BedMesh(heights: h, minXY: [0, 0], maxXY: [200, 200], profileName: "test")
    }

    /// A REAL-SIZE MESH BUILDS AT ONCE. The SV08 Max reports 175 x 166 points; `lowest`/`highest` flatten the whole grid on each
    /// access, and the scene builder read them per vertex, so on the live printer the 3D sheet never opened (simulator).
    ///
    /// MUTANT: put `mesh.lowest` / `mesh.highest` back inside the per-vertex loop of `BedMeshScene.scene(for:)`.
    func testARealSizeMeshBuildsItsSceneQuickly() {
        let rows = (0..<166).map { y in (0..<175).map { x in sin(Double(x) / 20) * cos(Double(y) / 20) * 0.3 } }
        let big = mesh(rows)
        let start = Date()
        let scene = BedMeshScene.scene(for: big)
        let took = Date().timeIntervalSince(start)
        XCTAssertFalse(scene.rootNode.childNodes.isEmpty, "the mesh is drawn")
        XCTAssertLessThan(took, 5, "29,000 points must not cost seconds of main-thread work (took \(took) s)")
    }

    /// THE PICTURE IS DRAWN ONCE PER DISTINCT MESH. The cache key is what makes "once" true: it must change when any height does (or the
    /// picture would be stale) and must NOT change for a rename or a fresh copy of the same numbers (or every page open re-renders).
    ///
    /// MUTANT: leave the heights out of `BedMeshPreviewLogic.cacheKey` (fails the changed-height line), or add `profileName` to it (fails the rename line).
    func testTheCacheKeyFollowsTheHeightsAndNothingElse() {
        let a = mesh([[0, 0.1, 0.2], [0.3, 0.4, 0.5]])
        XCTAssertEqual(BedMeshPreviewLogic.cacheKey(a), BedMeshPreviewLogic.cacheKey(mesh([[0, 0.1, 0.2], [0.3, 0.4, 0.5]])), "same numbers, same key")
        let renamed = BedMesh(heights: a.heights, minXY: a.minXY, maxXY: a.maxXY, profileName: "other")
        XCTAssertEqual(BedMeshPreviewLogic.cacheKey(a), BedMeshPreviewLogic.cacheKey(renamed), "a rename does not change the picture")
        XCTAssertNotEqual(BedMeshPreviewLogic.cacheKey(a), BedMeshPreviewLogic.cacheKey(mesh([[0, 0.1, 0.2], [0.3, 0.4, 0.5000001]])), "one height changed")
        XCTAssertNotEqual(BedMeshPreviewLogic.cacheKey(mesh([[0, 0.1, 0.2, 0.3], [0.4, 0.5, 0.6, 0.7]])),
                          BedMeshPreviewLogic.cacheKey(mesh([[0, 0.1], [0.2, 0.3], [0.4, 0.5], [0.6, 0.7]])), "same values, different grid shape")
        let wider = BedMesh(heights: a.heights, minXY: [0, 0], maxXY: [300, 200])
        XCTAssertNotEqual(BedMeshPreviewLogic.cacheKey(a), BedMeshPreviewLogic.cacheKey(wider), "a different bed extent frames differently")
    }

    /// THE KEY UNDER THE PICTURE: signed millimetres, so a bed that is entirely above flat does not label its lowest point "0" or unsigned,
    /// and the flat marker only exists when flat is actually inside the range.
    ///
    /// MUTANT: drop the `+` from the format strings (fails the high text), or remove the `lowest <= 0 && highest >= 0` test from `legend`.
    func testTheLegendSaysLowFlatHighInMillimetres() {
        let live = BedMeshPreviewLogic.legend(lowest: -0.077, highest: 0.366)
        XCTAssertEqual(live.lowText, "-0.077 mm low")
        XCTAssertEqual(live.highText, "+0.366 mm high")
        XCTAssertTrue(live.flatText.contains("flat"))
        XCTAssertEqual(try XCTUnwrap(live.flatPosition), 0.077 / 0.443, accuracy: 1e-9, "zero sits a sixth of the way along")
        let allHigh = BedMeshPreviewLogic.legend(lowest: 0.1, highest: 0.4)
        XCTAssertEqual(allHigh.lowText, "+0.100 mm low", "the lowest point of a high bed is still above flat, and says so")
        XCTAssertNil(allHigh.flatPosition, "flat is off the end of the scale: no marker claiming the bed touches it")
        XCTAssertNil(BedMeshPreviewLogic.legend(lowest: 0, highest: 0).flatPosition, "a perfectly flat mesh has no scale to place a marker on")
    }

    /// The numbers handed to the page are the mesh's own, computed once.
    func testTheSpecCarriesTheMeshsRangeAndSentence() {
        let s = BedMeshPreviewLogic.spec(for: mesh([[0, -0.2], [0.3, 0.1]]))
        XCTAssertEqual(s.legend.lowest, -0.2); XCTAssertEqual(s.legend.highest, 0.3)
        XCTAssertEqual(s.summary, "0.500 mm between the lowest and highest point, across 2 × 2 measurements.")
    }

    /// THE STILL PICTURE REALLY DRAWS, off the main thread, on a real-size mesh, and shows the surface (not a blank). Skipped where there is no GPU.
    ///
    /// MUTANT: skip `renderer.scene = built.scene` in `BedMeshSnapshot.render` (blank, fails the pixel check), or return `full` instead of `trimmed(...)` (fails the margin check).
    func testASnapshotOfARealSizeMeshIsDrawnAndNotBlank() throws {
        try XCTSkipIf(MTLCreateSystemDefaultDevice() == nil, "no GPU")
        let rows = (0..<166).map { y in (0..<175).map { x in sin(Double(x) / 20) * cos(Double(y) / 20) * 0.3 } }
        let big = mesh(rows)
        let done = expectation(description: "snapshot")
        var image: UIImage?
        var took = 0.0
        DispatchQueue.global().async {
            let start = Date()
            image = BedMeshSnapshot.render(big)
            took = Date().timeIntervalSince(start)
            done.fulfill()
        }
        wait(for: [done], timeout: 30)
        let img = try XCTUnwrap(image, "a picture came back")
        print("BEDMESH snapshot took \(took) s")
        XCTAssertGreaterThan(Int(img.size.width * img.scale), 500)
        XCTAssertLessThan(img.size.width * img.scale, BedMeshPreviewLogic.pixelSize.width * 0.95, "the empty margin is trimmed off, not shipped")
        // Count pixels that are not fully transparent: the surface covers a good part of the frame.
        let cg = try XCTUnwrap(img.cgImage)
        var data = [UInt8](repeating: 0, count: cg.width * cg.height * 4)
        let ctx = CGContext(data: &data, width: cg.width, height: cg.height, bitsPerComponent: 8, bytesPerRow: cg.width * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: cg.width, height: cg.height))
        var drawn = 0
        for i in stride(from: 3, to: data.count, by: 4) where data[i] > 0 { drawn += 1 }
        XCTAssertGreaterThan(Double(drawn) / Double(cg.width * cg.height), 0.15, "the surface fills a good part of the picture")
    }

    /// A RAGGED MATRIX MUST NOT BE DRAWN. The index buffer walks the grid as if every row were the
    /// length of the first, so a short row makes SceneKit read past the vertex buffer. That is a memory
    /// fault, not a wrong colour.
    ///
    /// MUTANT: drop the `allSatisfy` from `isUsable`.
    func testARaggedMeshIsRefusedRatherThanDrawn() {
        XCTAssertFalse(mesh([[0, 0, 0], [0, 0]]).isUsable, "a short row would be read past the end")
        XCTAssertTrue(mesh([[0, 0, 0], [0, 0, 0]]).isUsable)
    }

    /// Too small to be a surface. Also the pre-measurement state, where every value is absent.
    /// MUTANT: lower either bound to 1.
    func testAMeshTooSmallToBeASurfaceIsRefused() {
        XCTAssertFalse(mesh([]).isUsable)
        XCTAssertFalse(mesh([[0.1]]).isUsable)
        XCTAssertFalse(mesh([[0.1, 0.2]]).isUsable, "one row is a line, not a surface")
    }

    /// THE COLOUR SCALE IS CENTRED ON TRUE ZERO, not on the middle of the data. A bed that is entirely
    /// 0.1 to 0.4 mm HIGH is all high; recentring would paint its lowest part blue and say the opposite
    /// of the truth.
    ///
    /// MUTANT: scale by `(highest - lowest)` and offset by `lowest`, which is the obvious and wrong way.
    func testZeroIsAlwaysTheMiddleOfTheColourScale() {
        // An all-high bed: nothing in it may come out blue.
        let lowest = 0.1, highest = 0.4
        for v in [0.1, 0.2, 0.3, 0.4] {
            var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
            BedMeshScene.colour(for: v, lowest: lowest, highest: highest).getRed(&r, green: &g, blue: &b, alpha: &a)
            XCTAssertGreaterThanOrEqual(r, b, "every point is above flat, so none may read as low: \(v)")
        }
        // And a true zero is the pale midpoint whatever the extremes are.
        var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
        BedMeshScene.colour(for: 0, lowest: -0.3, highest: 0.5).getRed(&r, green: &g, blue: &b, alpha: &a)
        XCTAssertEqual(r, 1, accuracy: 0.001)
        XCTAssertEqual(g, 1, accuracy: 0.001)
        XCTAssertEqual(b, 1, accuracy: 0.001)
    }

    /// The sentence under the picture carries the REAL millimetres, because the picture's height is
    /// exaggerated. It must also not grade the bed: what counts as flat depends on the nozzle and the
    /// first layer, and the app knows neither.
    ///
    /// MUTANT: have `summary` report the exaggerated figure, or add a verdict word.
    func testTheSummaryGivesRealMillimetresAndNoVerdict() {
        let m = mesh([[-0.077, 0.1], [0.2, 0.366]])
        XCTAssertTrue(m.summary.contains("0.443"), m.summary)   // 0.366 - (-0.077)
        for verdict in ["good", "poor", "bad", "excellent", "fine"] {
            XCTAssertFalse(m.summary.lowercased().contains(verdict), "no grading: \(m.summary)")
        }
    }

    /// Exaggeration scales with the bed, so the picture reads the same on a 180 mm printer and a 500 mm
    /// one. MUTANT: return a constant.
    func testExaggerationScalesWithTheBedNotTheNumbers() {
        let small = BedMeshScene.heightExaggeration(range: 0.4, bedWidth: 180)
        let large = BedMeshScene.heightExaggeration(range: 0.4, bedWidth: 500)
        XCTAssertGreaterThan(large, small, "a bigger bed needs more exaggeration to read the same")
        XCTAssertEqual(0.4 * small, 180 / 6, accuracy: 0.001, "the tallest feature stands a sixth of the bed proud")
        XCTAssertEqual(BedMeshScene.heightExaggeration(range: 0, bedWidth: 200), 1,
                       "a perfectly flat bed must not divide by zero")
    }
}

/// The ways into the Make tab.
final class MakeSourceTests: XCTestCase {
    /// Every option, flattened, whichever door it is behind.
    private func every(cadReady: Bool = true, meshyReady: Bool = false) -> [MakeSource] {
        MakeSource.doors(cadReady: cadReady, meshyReady: meshyReady).flatMap(\.options)
    }

    /// MakerWorld and Printables are reached through ONE real, tappable gateway row, "Browse online models" (id `online`), not
    /// "soon" placeholders and not two peer rows. The gateway's behaviour is pinned in `OnlineModelsGatewayTests`; what matters
    /// HERE is that the way in exists exactly once, works, and that the per-site rows have not crept back.
    /// MUTANT: put the gateway back to `.notYet`, drop it, or re-add a `makerworld` / `printables` row.
    func testMakerWorldAndPrintablesAreReachedThroughOneRealGateway() {
        let gateways = every().filter { $0.id == "online" }
        XCTAssertEqual(gateways.count, 1)
        for s in gateways {
            XCTAssertEqual(s.readiness, .ready)
            XCTAssertTrue(s.isTappable, "\(s.id) must open something")
        }
        XCTAssertTrue(every().filter { $0.id == "makerworld" || $0.id == "printables" }.isEmpty,
                      "the two sites are behind the one gateway, not rows of their own")
    }

    /// Designing is offered only when the Mac's engine is actually installed. The hub answers 503
    /// without it, so offering the button regardless would be a button that always fails.
    /// MUTANT: always report `.ready`.
    func testDesignIsOnlyOfferedWhenTheMacCanDoIt() {
        let ready = every(cadReady: true).first { $0.id == "cad" }!
        XCTAssertEqual(ready.readiness, .ready)
        let notReady = every(cadReady: false).first { $0.id == "cad" }!
        guard case .needsSetUp(let note) = notReady.readiness else {
            return XCTFail("a Mac without the engine must say so, got \(notReady.readiness)")
        }
        XCTAssertTrue(note.lowercased().contains("installed"), note)
    }

    // MESHY'S ROW IS PINNED IN `MeshyTests`, NOT HERE, and the duplicate that used to sit at this spot was
    // deleted rather than fixed. It asserted `.notYet` and `isTappable == false`; `make/meshy` built the
    // feature and made the row `.needsSetUp` and tappable (the tap opens Settings at the key field), but did
    // not update this copy -- so the two tests asserted opposite things about one value. One source of truth
    // is the fix; `MeshyTests.testTheRowOpensOnlyWhenAKeyIsStoredAndOtherwiseSaysWhereToPutOne` is it.

    /// THE DESK TIDY IS NOT A MENU ROW, and it is not anything: the user It had already come off the top menu and survived
    /// as a worked example inside the AI page; that example, its screen, its models and its two hub routes are now
    /// deleted.
    ///
    /// The test is KEPT, because what it guards is unchanged and is now stronger: nothing may put a desk tidy
    /// back on the menu. A unit test cannot see the rest of the deletion -- naming a deleted type would stop
    /// this file compiling, so "it is gone" is proved by the build and by
    /// `TwoDoorsUITests.testTheDeskTidyIsUnreachableFromEitherDoor`, which walks the screens a customer can
    /// actually reach.
    /// MUTANT: add a `desk` row to either door.
    func testTheDeskTidyIsNotOnTheTopMenu() {
        XCTAssertTrue(every().allSatisfy { $0.id != "desk" },
                      "a feature the user dropped as too niche must not reappear as a menu row")
    }

    /// A DESIGN YOU MADE IS A FILE ON YOUR MAC, so it is not a menu item beside "browse somewhere else". Past work still
    /// never sits behind "make something new". The designs screen is reached by the `makeDesigns` line in `MakeView`,
    /// which is not a `MakeSource` at all.
    /// MUTANT: put a `designs` option back on either door.
    func testNoDoorHasADesignsRowOfItsOwn() {
        for ready in [true, false] {
            for door in MakeSource.doors(cadReady: ready, meshyReady: false) {
                XCTAssertFalse(door.options.contains { $0.id == "designs" }, "door \(door.id)")
            }
        }
    }
}
