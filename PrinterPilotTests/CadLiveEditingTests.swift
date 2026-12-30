import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// Plan E1 + E2: the step list is drawn as it stands while it is edited (`CadLivePreview`), a refusal marks the step it is about,
/// every edit is a version of the same design, undo and redo walk the draft, and any older version can be gone back to.
@MainActor
final class CadLiveEditingTests: XCTestCase {

    // MARK: Fixtures

    private static let cube: Data = {
        // A 10 mm cube as a binary STL: enough for `ShapePreview` to measure.
        let v: [SIMD3<Float>] = [[0, 0, 0], [10, 0, 0], [10, 10, 0], [0, 10, 0], [0, 0, 10], [10, 0, 10], [10, 10, 10], [0, 10, 10]]
        let faces: [(Int, Int, Int)] = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
                                        (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
        return stl(v, faces)
    }()

    static func stl(_ v: [SIMD3<Float>], _ faces: [(Int, Int, Int)]) -> Data {
        var d = Data(count: 80)
        var n = UInt32(faces.count); d.append(Data(bytes: &n, count: 4))
        for (a, b, c) in faces {
            var floats: [Float] = [0, 0, 0] + [v[a], v[b], v[c]].flatMap { [$0.x, $0.y, $0.z] }
            d.append(Data(bytes: &floats, count: 48))
            var attr: UInt16 = 0; d.append(Data(bytes: &attr, count: 2))
        }
        return d
    }

    private func draft(_ ids: [String], name: String = "T") -> CadPartDraft {
        CadPartDraft(name: name, steps: ids.map { CadStep(id: $0, op: "box", values: ["size": .array([.number(10), .number(10), .number(10)])]) })
    }

    /// Records every fetch; each answers after `wait[i]` seconds (0 if not given) with the cube.
    @MainActor final class Recorder {
        var parts: [[String: Any]] = []
        var wait: [Double] = []
        var fail: CadPreviewRefusal?
        func fetch(_ part: [String: Any], _ design: String?) async throws -> ShapePreview {
            let i = parts.count
            parts.append(part)
            let w = i < wait.count ? wait[i] : 0
            // NOT cancellable, like a transport that does not drop a request it has sent: the answer still comes back.
            if w > 0 { await withCheckedContinuation { c in DispatchQueue.main.asyncAfter(deadline: .now() + w) { c.resume() } } }
            if let fail { throw fail }
            return ShapePreview(stl: CadLiveEditingTests.cube)!
        }
        var ids: [[String]] { parts.map { ($0["ops"] as? [[String: Any]] ?? []).compactMap { $0["id"] as? String } } }
    }

    private func preview(_ r: Recorder, delay: Double = 0.15) -> CadLivePreview {
        CadLivePreview(delay: delay, fetch: { part, design in try await r.fetch(part, design) })
    }

    private func wait(_ seconds: Double) async { try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000)) }

    // MARK: Debounce and cancel

    /// A drag sends a change per tick; only the list it settles on is built.
    /// MUTATION: drop the check after the pause (`!Task.isCancelled, g == self.generation`) and three fetches go out. Dropping the
    /// pause alone does NOT fail this (measured): the superseded tasks still meet that check before they fetch.
    func testChangesInQuickSuccessionBuildOnlyTheLastList() async {
        let r = Recorder(), p = preview(r)
        p.request(draft(["a"]), design: nil)
        p.request(draft(["a", "b"]), design: nil)
        p.request(draft(["a", "b", "c"]), design: nil)
        XCTAssertEqual(p.state, .waiting)
        await p.settle()
        XCTAssertEqual(r.ids, [["a", "b", "c"]], "one build, of the list the editing settled on")
        XCTAssertEqual(p.state, .ready)
        XCTAssertNotNil(p.mesh)
    }

    /// An answer for a list that is no longer the newest is thrown away, even when it arrives last.
    /// MUTATION: remove the guard after the fetch (`!Task.isCancelled, g == self.generation`) and the slow, stale mesh is drawn
    /// over the new one.
    func testAStaleAnswerIsDroppedAndNeverDrawnOverANewerOne() async {
        let r = Recorder(), p = preview(r, delay: 0.01)
        r.wait = [0.4, 0]
        p.request(draft(["old"]), design: nil)
        await wait(0.1)                                 // the first build is now in flight on the "Mac"
        XCTAssertEqual(p.state, .building)
        p.request(draft(["new"]), design: nil)
        await p.settle()
        let drawnAfterNew = p.meshCount
        await wait(0.5)                                 // the slow, stale answer has come back by now
        XCTAssertEqual(r.ids, [["old"], ["new"]])
        XCTAssertEqual(p.meshCount, drawnAfterNew, "the stale answer did not replace the picture")
        XCTAssertEqual(p.requested?.steps.map(\.id), ["new"])
        XCTAssertEqual(p.state, .ready)
    }

    func testAnUnchangedListIsNotAskedForTwiceButRetryAsksAgain() async {
        let r = Recorder(), p = preview(r, delay: 0)
        p.request(draft(["a"]), design: "d1"); await p.settle()
        p.request(draft(["a"]), design: "d1"); await p.settle()
        XCTAssertEqual(r.parts.count, 1)
        p.retry(draft(["a"]), design: "d1"); await p.settle()
        XCTAssertEqual(r.parts.count, 2)
    }

    func testAnEmptyListDrawsNothingAndAsksNothing() async {
        let r = Recorder(), p = preview(r, delay: 0)
        p.request(draft([]), design: nil); await p.settle()
        XCTAssertEqual(p.state, .idle); XCTAssertNil(p.mesh); XCTAssertTrue(r.parts.isEmpty)
    }

    /// A refused list keeps the last good picture and names the step, so the customer still sees the part while it is marked.
    func testARefusalNamesTheStepAndKeepsTheLastGoodPicture() async {
        let r = Recorder(), p = preview(r, delay: 0)
        p.request(draft(["a"]), design: nil); await p.settle()
        r.fail = CadPreviewRefusal(message: "The step 'b' (a box): too big.", step: "b")
        p.request(draft(["a", "b"]), design: nil); await p.settle()
        XCTAssertEqual(p.state, .failed("The step 'b' (a box): too big.", step: "b"))
        XCTAssertEqual(p.failingStep, "b")
        XCTAssertNotNil(p.mesh, "the last picture that built is kept")
    }

    // MARK: The hub's refusal on the wire

    func testTheHubsTwoRefusalShapesBothBecomeAStepId() {
        let built = Data(#"{"reason":"The step 'fillet' (rounded edges): 30 mm is too big.","fix":"Change the step named above.","step":"fillet"}"#.utf8)
        XCTAssertEqual(CadPreviewRefusal.parse(built, sentIDs: ["box", "fillet"]),
                       CadPreviewRefusal(message: "The step 'fillet' (rounded edges): 30 mm is too big.", step: "fillet"))
        let checked = Data(#"{"reason":"The step 'box' (a box): the size must be between 0.4 and 600 mm, not -20.","fix":"Fix the steps named above.","problems":[{"path":"ops[1].size","reason":"x"}]}"#.utf8)
        XCTAssertEqual(CadPreviewRefusal.parse(checked, sentIDs: ["base", "lid"])?.step, "lid", "ops[1] is the second step sent")
        let whole = Data(#"{"reason":"The part has no steps."}"#.utf8)
        XCTAssertEqual(CadPreviewRefusal.parse(whole, sentIDs: []), CadPreviewRefusal(message: "The part has no steps.", step: nil))
        XCTAssertNil(CadPreviewRefusal.parse(Data("not json".utf8), sentIDs: []))
        XCTAssertEqual(CadPreviewRefusal.index(inPath: "ops[12].at"), 12)
        XCTAssertNil(CadPreviewRefusal.index(inPath: "name"))
    }

    func testA422FromThePreviewIsThrownAsTheStepRefusalAndOtherStatusesAreNot() {
        let part: [String: Any] = ["ops": [["id": "box"], ["id": "hole"]]]
        let body = Data(#"{"reason":"bad","problems":[{"path":"ops[1].diameter","reason":"bad"}]}"#.utf8)
        XCTAssertThrowsError(try HTTPHubClient.partPreviewCheck(status: 422, data: body, part: part)) {
            XCTAssertEqual($0 as? CadPreviewRefusal, CadPreviewRefusal(message: "bad", step: "hole"))
        }
        XCTAssertThrowsError(try HTTPHubClient.partPreviewCheck(status: 503, data: Data(#"{"reason":"not set up"}"#.utf8), part: part)) {
            XCTAssertNil($0 as? CadPreviewRefusal)
        }
        XCTAssertNoThrow(try HTTPHubClient.partPreviewCheck(status: 200, data: Data(), part: part))
        XCTAssertEqual(HTTPHubClient.partPreviewBody(part: part, design: "d")["design"] as? String, "d")
        XCTAssertNil(HTTPHubClient.partPreviewBody(part: part, design: nil)["design"])
    }

    // MARK: Undo and redo

    func testUndoAndRedoWalkTheHistoryAndANewEditClearsRedo() {
        var h = CadEditHistory<Int>(coalesce: 0)
        let t = Date(timeIntervalSince1970: 0)
        h.note(before: 1, after: 2, at: t)
        h.note(before: 2, after: 3, at: t.addingTimeInterval(1))
        XCTAssertEqual(h.undo(current: 3), 2)
        XCTAssertEqual(h.undo(current: 2), 1)
        XCTAssertNil(h.undo(current: 1))
        XCTAssertEqual(h.redo(current: 1), 2)
        h.note(before: 2, after: 9, at: t.addingTimeInterval(5))
        XCTAssertFalse(h.canRedo, "a new edit after an undo starts a new branch")
        XCTAssertEqual(h.undo(current: 9), 2)
    }

    /// MUTATION: remove the coalescing `return` in `note` and a drag becomes one undo per tick.
    func testADragIsOneUndo() {
        var h = CadEditHistory<Int>(coalesce: 0.8)
        let t = Date(timeIntervalSince1970: 0)
        for i in 0..<20 { h.note(before: 10 + i, after: 11 + i, at: t.addingTimeInterval(Double(i) * 0.03)) }
        XCTAssertEqual(h.past, [10], "twenty ticks of one drag")
        h.note(before: 30, after: 40, at: t.addingTimeInterval(5))
        XCTAssertEqual(h.past, [10, 30], "a pause starts a new entry")
        XCTAssertEqual(h.undo(current: 40), 30)
        h.note(before: 30, after: 31, at: t.addingTimeInterval(5.1))
        XCTAssertEqual(h.past, [10, 30], "an undo ends the run, so the next edit is its own entry")
    }

    /// The window is measured from the START of the run. MUTATION: refresh the run's time on every change (the old `lastAt`) and
    /// a steady trickle of edits 0.5 s apart stays one undo entry forever, so this goes red.
    func testASlowTrickleOfEditsDoesNotMergeForever() {
        var h = CadEditHistory<Int>(coalesce: 0.8)
        let t = Date(timeIntervalSince1970: 0)
        for i in 0..<6 { h.note(before: i, after: i + 1, at: t.addingTimeInterval(Double(i) * 0.5)) }
        // Runs start at 0.0 (covers 0.0, 0.5), 1.0 (1.0, 1.5), 2.0 (2.0, 2.5).
        XCTAssertEqual(h.past, [0, 2, 4])
    }

    // MARK: An older hub

    private func oldHubPreview(_ error: Error, calls: @escaping () -> Void) -> CadLivePreview {
        CadLivePreview(delay: 0, fetch: { _, _ in calls(); throw error })
    }

    /// An older hub that does not take `part` says so ONCE, in plain words, and later edits do not ask again or flicker.
    /// MUTATION: drop the `hubTooOld` short-circuit in `request` and the fetch count rises (and `state` passes through
    /// `.waiting`); map nothing in `isOldHubPreview` and the sentence is the hub's raw error.
    func testAnOldHubThatCannotPreviewAStepListSaysSoOnce() async {
        let said = "Live preview needs a newer PrinterPilot on your Mac."
        for failure in [HubError.notFound, HubError.server(status: 404, message: "Not Found"),
                        HubError.server(status: 422, message: "kind is required")] {
            var fetches = 0
            let p = oldHubPreview(failure) { fetches += 1 }
            p.request(draft(["a"]), design: nil)
            await p.settle()
            XCTAssertEqual(p.state, .failed(said, step: nil), "\(failure)")
            p.request(draft(["a", "b"]), design: nil)
            XCTAssertEqual(p.state, .failed(said, step: nil), "an edit does not flicker through waiting")
            await p.settle()
            p.request(draft(["a", "b", "c"]), design: nil)
            await p.settle()
            XCTAssertEqual(fetches, 1, "asked once, not on every edit")
            p.retry(draft(["a"]), design: nil)
            await p.settle()
            XCTAssertEqual(fetches, 2, "Try again does ask again")
        }
        // Another kind of failure is still the hub's own words, and is retried on the next edit.
        var fetches = 0
        let p = oldHubPreview(HubError.server(status: 500, message: "The engine fell over.")) { fetches += 1 }
        p.request(draft(["a"]), design: nil); await p.settle()
        p.request(draft(["a", "b"]), design: nil); await p.settle()
        XCTAssertEqual(p.state, .failed("The engine fell over.", step: nil))
        XCTAssertEqual(fetches, 2)
    }

    func testTheHistoryIsCapped() {
        var h = CadEditHistory<Int>(limit: 3, coalesce: 0)
        for i in 0..<10 { h.note(before: i, after: i + 1, at: Date(timeIntervalSince1970: Double(i))) }
        XCTAssertEqual(h.past, [7, 8, 9])
    }

    private func workbench(_ hub: MockHub, clock: @escaping () -> Date = Date.init) async -> CadWorkbenchModel {
        let m = CadWorkbenchModel(hub: { hub }, preview: CadLivePreview(delay: 0, fetch: { p, d in try await hub.cadPreviewPart(part: p, design: d) }),
                                  now: clock)
        await m.load()
        return m
    }

    /// Undo on the workbench brings back a deleted step; redo deletes it again; loading the hub's language is not an edit.
    func testTheWorkbenchUndoesAndRedoesEdits() async throws {
        var clock = Date(timeIntervalSince1970: 0)
        let m = await workbench(MockHub(), clock: { clock })
        XCTAssertFalse(m.canUndo, "loading the vocabulary is not something to undo")
        let box = try XCTUnwrap(m.addStep(m.op("box")!))
        clock += 5
        let cyl = try XCTUnwrap(m.addStep(m.op("cylinder")!))
        clock += 5
        m.draft.remove(id: cyl)
        XCTAssertEqual(m.draft.steps.map(\.id), [box])
        m.undo()
        XCTAssertEqual(m.draft.steps.map(\.id), [box, cyl])
        XCTAssertTrue(m.canRedo)
        m.redo()
        XCTAssertEqual(m.draft.steps.map(\.id), [box])
        m.undo(); m.undo()
        XCTAssertEqual(m.draft.steps.map(\.id), [box])
        m.undo()
        XCTAssertTrue(m.draft.steps.isEmpty)
        XCTAssertFalse(m.canUndo)
    }

    // MARK: The live picture against the demo Mac

    func testTheWorkbenchPreviewsTheListAsItStandsAndMarksTheFailingStep() async throws {
        let hub = MockHub()
        let m = await workbench(hub)
        _ = m.addStep(m.op("box")!)
        m.refreshPreview(); await m.preview.settle()
        XCTAssertEqual(m.preview.state, .ready)
        let text = try XCTUnwrap(m.addStep(m.op("emboss_text")!))
        m.refreshPreview(); await m.preview.settle()
        XCTAssertEqual(m.preview.failingStep, text)
        XCTAssertEqual(m.preview.problem, "The step '\(text)' (raised or engraved lettering): the lettering cannot be empty.")
        XCTAssertEqual(m.stepNumber(of: text), 2)
        let calls = await hub.cadPartPreviewCalls
        XCTAssertEqual(calls.count, 2)
        XCTAssertEqual(calls[0]["name"] as? String, "Preview", "a placeholder name: the hub wants one, nothing is saved")
        let created = await hub.cadCreated
        XCTAssertTrue(created.isEmpty, "previewing saves nothing")
    }

    // MARK: Going back to any version

    func testGoingBackToAnOlderVersionIsANewVersionAndTheScreenEditsFromIt() async throws {
        let hub = MockHub()
        let m = await workbench(hub)
        m.draft.name = "Cup"
        _ = m.addStep(m.op("box")!); _ = m.addStep(m.op("cylinder")!)
        let first = await m.build(); _ = try XCTUnwrap(first)
        m.draft.remove(id: "cylinder")
        let second = await m.build(); _ = try XCTUnwrap(second)
        XCTAssertEqual(m.headRevision, "r2")
        let reverted = await m.revert(to: "r1")
        let rev = try XCTUnwrap(reverted)
        XCTAssertEqual(rev.revision, "r3", "a new version, nothing deleted")
        XCTAssertEqual(m.draft.steps.map(\.id), ["box", "cylinder"])
        XCTAssertEqual(m.headRevision, "r3")
        XCTAssertFalse(m.changedSinceBuild)
        let reverts = await hub.askRevertCalls
        XCTAssertEqual(reverts.map(\.to), ["r1"])
        let d = try await hub.cadDesign(id: "mock-1")
        XCTAssertEqual(d.revisions.map(\.id), ["r1", "r2", "r3"])
        XCTAssertEqual(d.revisions.last?.intent, "Went back to an earlier version.")
        m.undo()
        XCTAssertEqual(m.draft.steps.map(\.id), ["box"], "undo brings back the steps from before going back")
    }

    func testARefusedGoBackSaysTheHubsWordsAndChangesNothing() async throws {
        let hub = MockHub()
        let m = await workbench(hub)
        m.draft.name = "Cup"
        _ = m.addStep(m.op("box")!)
        let first = await m.build(); _ = try XCTUnwrap(first)
        let r = await m.revert(to: "r9")
        XCTAssertNil(r)
        XCTAssertNotNil(m.revertProblem)
        XCTAssertEqual(m.headRevision, "r1")
    }

    // MARK: What is drawn (hosted view, real pixels)

    private let size = CGSize(width: 390, height: 300)

    private func render<V: View>(_ name: String, _ content: V) -> UIImage {
        let host = UIHostingController(rootView: content)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.backgroundColor = .white
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.5))
        let image = UIGraphicsImageRenderer(size: size).image { _ in
            window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
        }
        window.isHidden = true
        return image
    }

    /// Pixels close to the app's danger red (#E04848).
    private func redPixels(_ image: UIImage) -> Int {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        var n = 0
        for i in stride(from: 0, to: data.count, by: 4) {
            let r = Int(data[i]), g = Int(data[i + 1]), b = Int(data[i + 2])
            if abs(r - 0xE0) < 30 && abs(g - 0x48) < 40 && abs(b - 0x48) < 40 { n += 1 }
        }
        return n
    }

    /// The card marks a refused list in red, with the hub's words, over the last good picture; a list that built has no red.
    /// MUTATION: drop the danger stroke and the heading from `CadLiveModelCard` and the failing card is no redder than the good one.
    func testTheModelCardMarksARefusedListInRedAndAGoodOneNot() async {
        let r = Recorder()
        let good = preview(r, delay: 0)
        good.request(draft(["a"]), design: nil); await good.settle()
        let bad = preview(r, delay: 0)
        r.fail = CadPreviewRefusal(message: "The step 'b' (a box): the size must be between 0.4 and 600 mm, not -20.", step: "b")
        bad.request(draft(["a", "b"]), design: nil); await bad.settle()
        XCTAssertEqual(bad.failingStep, "b")
        func card(_ p: CadLivePreview) -> some View {
            CadLiveModelCard(preview: p, stepNumber: { $0 == "b" ? 2 : nil }).padding(16).background(Color.white)
        }
        let goodRed = redPixels(render("cad-live-card-good", card(good)))
        let badRed = redPixels(render("cad-live-card-refused", card(bad)))
        XCTAssertLessThan(goodRed, 40, "a list that built is not marked")
        XCTAssertGreaterThan(badRed, goodRed + 400, "the refused list is outlined and headed in red (\(badRed) vs \(goodRed))")
        XCTAssertEqual(CadLiveModelCard.heading(step: "b", number: 2), "Step 2 can't be built")
        XCTAssertEqual(CadLiveModelCard.heading(step: nil, number: nil), "This can't be built yet")
    }
}
