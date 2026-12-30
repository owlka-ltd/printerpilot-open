import SceneKit
import SwiftUI
import XCTest
@testable import PrinterPilot

/// The fixes responsiveness audit (`ResponsivenessTourUITests`), each held where a unit test can hold it. Every mesh here is the
/// user-sized (`MockOwnerSized`): 178 x 178 smoothed heights over 60 x 60 probed points, the largest bed in an SV08's ledger.
@MainActor
final class ResponsivenessFixesTests: XCTestCase {
    private func ms(_ since: CFTimeInterval) -> Double { (CACurrentMediaTime() - since) * 1000 }

    /// The bed's cache key was recomputed from all ~31,000 heights on EVERY redraw of the bed sheet and the printer page
    /// (231 ms of the printer page's opening, most of the bed sheet's). It is now worked out once, when the mesh is made.
    /// REVERT: make `cacheKey` compute from the heights again and 200 calls take seconds, not microseconds.
    func testTheBedMeshKeyIsWorkedOutOnceNotOnEveryRedraw() {
        let mesh = MockOwnerSized.mesh(seed: 3)
        let t0 = CACurrentMediaTime()
        var keys = Set<String>()
        for _ in 0..<200 { keys.insert(BedMeshPreviewLogic.cacheKey(mesh)) }
        XCTAssertEqual(keys.count, 1)
        XCTAssertLessThan(ms(t0), 20, "200 redraws asked for the key")
        // And it still tells meshes apart, as the picture cache needs.
        XCTAssertNotEqual(BedMeshPreviewLogic.cacheKey(mesh), BedMeshPreviewLogic.cacheKey(MockOwnerSized.mesh(seed: 4)))
    }

    /// The bed's 3D scene used to be built inside `makeUIView`, on the main thread, as the sheet opened. It is now built off
    /// it: the first layout puts up an EMPTY scene view, and the scene arrives in it a moment later.
    /// REVERT: put `ViewerSceneView(makeBuilt: { BedMeshScene.built(...) })` back in `BedMeshSceneView` and the SceneKit
    /// view has its scene straight after the first layout, built on the main thread.
    func testTheBedSceneIsBuiltOffTheMainThreadAndStillArrives() async throws {
        let mesh = MockOwnerSized.mesh(seed: 1)
        let host = UIHostingController(rootView: BedMeshSceneView(mesh: mesh).frame(width: 390, height: 500))
        let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 500))
        window.rootViewController = host
        let t0 = CACurrentMediaTime()
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        let firstLayout = ms(t0)
        func scn(_ v: UIView) -> SCNView? { v as? SCNView ?? v.subviews.lazy.compactMap(scn).first }
        XCTAssertNil(scn(host.view)?.scene, "the first layout did not build the scene on the main thread (\(Int(firstLayout)) ms)")
        var waited = 0
        while scn(host.view)?.scene == nil && waited < 100 {
            try await Task.sleep(nanoseconds: 100_000_000)
            host.view.layoutIfNeeded()
            waited += 1
        }
        let view = try XCTUnwrap(scn(host.view), "the scene view is there")
        XCTAssertNotNil(view.scene?.rootNode.childNode(withName: BedMeshScene.contentNodeName, recursively: false), "with the surface in it")
        window.isHidden = true
    }

    /// The paint screen indexed every triangle of the model into its brush grid on the main thread as it opened: 1.4 s of a
    /// 1.8 s freeze for a 400,000-triangle model. `startOffMain` builds it elsewhere; the session has no canvas until it is
    /// ready, and then has all of it. REVERT: build the canvas inline in `startOffMain` and it is there before the first await.
    func testThePaintCanvasIsBuiltOffTheMainThread() async {
        let model = MockOwnerSized.model()
        let s = PaintSession()
        let job = Task { await s.startOffMain(preview: model, strokes: []) }
        await Task.yield()
        XCTAssertNil(s.canvas, "the canvas was not built on the main thread")
        await job.value
        XCTAssertEqual(s.canvas?.triangleCount, model.triangleCount, "and it holds the whole model")
    }

    /// A model the size of a real one opens in the viewer with its scene built off the main thread, and the scene arrives.
    func testA400kTriangleModelIsBuiltOffTheMainThreadInTheViewer() async throws {
        // The first 3D view of a process also starts Metal: about 0.2 s in the simulator, whatever the model. Start it with an
        // empty view first, so what is timed below is this model and not that.
        let warm = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 500))
        let empty = SCNView(frame: warm.bounds)
        empty.scene = SCNScene()
        empty.antialiasingMode = .multisampling4X
        warm.addSubview(empty)
        warm.makeKeyAndVisible()
        warm.layoutIfNeeded()
        try await Task.sleep(nanoseconds: 1_000_000_000)
        warm.isHidden = true
        let model = MockOwnerSized.model()
        let host = UIHostingController(rootView: ViewerSceneView(model: model, plate: nil, fit: .fits, showPlate: false,
                                                                 colours: model.parts.map(\.colour), buildsOffMain: true)
            .frame(width: 390, height: 500))
        let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 500))
        window.rootViewController = host
        let t0 = CACurrentMediaTime()
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        let firstLayout = ms(t0)
        func scn(_ v: UIView) -> SCNView? { v as? SCNView ?? v.subviews.lazy.compactMap(scn).first }
        XCTAssertNil(scn(host.view)?.scene, "nothing was built on the main thread")
        XCTAssertLessThan(firstLayout, 150, "the first layout returned at once")
        var waited = 0
        while scn(host.view)?.scene == nil && waited < 200 {
            try await Task.sleep(nanoseconds: 100_000_000); waited += 1
        }
        XCTAssertNotNil(scn(host.view)?.scene, "the model arrived")
        window.isHidden = true
    }

    /// A chat picture whose row scrolled away while it was coming used to be marked "Picture unavailable" for good: the
    /// cancelled fetch was taken for a failure. Found by the tour (every picture in a 60-turn conversation said it).
    /// A cancelled load now leaves no state, so the row asks again when it is back; a real failure still says so.
    /// REVERT: drop the `Task.isCancelled` line in `ChatPictureStore.load` and the state is `.failed`.
    func testACancelledPictureLoadIsNotAFailure() async {
        let png = UIGraphicsImageRenderer(size: CGSize(width: 4, height: 4)).pngData { $0.fill(CGRect(x: 0, y: 0, width: 4, height: 4)) }
        let store = ChatPictureStore { _, _ in
            try await Task.sleep(nanoseconds: 2_000_000_000)
            return png
        }
        let row = Task { await store.load(thread: "t", attachment: "a") }
        try? await Task.sleep(nanoseconds: 100_000_000)
        row.cancel()
        await row.value
        XCTAssertNil(store.state(thread: "t", attachment: "a"), "nothing recorded: the row will ask again")
        let quick = ChatPictureStore { _, _ in png }
        await quick.load(thread: "t", attachment: "a")
        if case .loaded? = quick.state(thread: "t", attachment: "a") {} else { XCTFail("and a load that finishes shows it") }
    }

    /// The printer page's charts are Equatable, so the page's redraw on every printer report no longer rebuilds an unchanged
    /// chart (opening and closing the bed sheet used to rebuild all three: ~260 ms each time). REVERT: drop the conformance
    /// and this does not compile; drop the `.equatable()` in `PrinterAnalyticsSection` and the tour's bed steps fail.
    func testTheChartsAreComparedRatherThanRebuilt() {
        let d = (0..<120).map { SpeedGraphEntry(alpha: Double($0) / 100, layer: $0, optimalPct: 100, status: $0 < 60 ? "past" : "future") }
        XCTAssertEqual(SpeedProfileChart(data: d, currentSpeedPct: 90), SpeedProfileChart(data: d, currentSpeedPct: 90))
        XCTAssertNotEqual(SpeedProfileChart(data: d, currentSpeedPct: 90), SpeedProfileChart(data: d, currentSpeedPct: 80))
        XCTAssertEqual(ComplexityChart(data: d), ComplexityChart(data: d))
    }
}

/// A swipe button with `role: .destructive` makes the List take the row away AT ONCE. When the button only ASKS first, the row
/// is still in the data, the List's count is one short, and UIKit stops the app ("invalid number of items in section"): found by
/// a tap test deleting a design's variable. Such a button is a plain one tinted red; the row goes when the data does.
///
/// Checked on the source, because the crash depends on timing and a hosted List does not reproduce it every time.
final class AskFirstSwipeTests: XCTestCase {
    func testASwipeThatAsksFirstIsNotDestructive() throws {
        let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("PrinterPilot")
        let files = try XCTUnwrap(FileManager.default.enumerator(at: app, includingPropertiesForKeys: nil)).compactMap { $0 as? URL }
            .filter { $0.pathExtension == "swift" }
        XCTAssertGreaterThan(files.count, 50, "the app's source is there to read")
        let asks = try NSRegularExpression(pattern: #"\b(removing|deleting|requestDelete)\b"#)
        var swipes = 0, wrong: [String] = []
        for f in files {
            let lines = try String(contentsOf: f, encoding: .utf8).components(separatedBy: "\n")
            for i in lines.indices where lines[i].contains(".swipeActions") && !lines[i].contains("///") {
                swipes += 1
                for l in lines[i...min(i + 3, lines.count - 1)] where l.contains("role: .destructive")
                    && asks.firstMatch(in: l, range: NSRange(l.startIndex..., in: l)) != nil {
                    wrong.append("\(f.lastPathComponent):\(i + 1)")
                }
            }
        }
        XCTAssertGreaterThanOrEqual(swipes, 6, "the swipe buttons were found")
        XCTAssertEqual(wrong, [], "these swipes ask first, so they must not be destructive")
    }
}
