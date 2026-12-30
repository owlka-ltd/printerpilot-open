import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// THE REAL CHECK, against a real hub, through the app's own models: draw a bracket with the sketch editor's tools, hold it with
/// rules from the palette until the hub's solver says it is completely defined, extrude it, make a variable `width` drive a
/// dimension, change it, and see the built part follow. Writes one design on the hub, named so it can be found and removed.
///
/// Skipped unless `PP_LIVE_CAD_HUB` (e.g. http://127.0.0.1:8095) and `PP_LIVE_CAD_TOKEN` are set; with them set the test
/// network guard stands down. Screenshots go to `PP_SHOTS_DIR` when given.
@MainActor
final class CadSketchLiveTests: XCTestCase {
    private var hub: HubAPI?

    override func setUp() async throws {
        let e = ProcessInfo.processInfo.environment
        guard let u = e["PP_LIVE_CAD_HUB"].flatMap(URL.init(string:)), let t = e["PP_LIVE_CAD_TOKEN"] else {
            throw XCTSkip("set PP_LIVE_CAD_HUB and PP_LIVE_CAD_TOKEN to run against a real hub")
        }
        hub = HTTPHubClient(baseURL: u, token: t)
    }

    func testDrawConstrainExtrudeAndDriveItWithAVariable() async throws {
        let h = try XCTUnwrap(hub)
        let m = CadWorkbenchModel(hub: { h })
        await m.load()
        XCTAssertNil(m.loadProblem)
        let op = try XCTUnwrap(m.op("extrude"))
        let field = try XCTUnwrap(op.field("sketch"))
        let spec = try XCTUnwrap(field.sketch, "the live hub publishes its sketch rules")
        XCTAssertNotNil(m.vocabulary?.variables, "the live hub has variables")

        // 1. Draw an L-shaped bracket with the line tool: six taps round the outline, the last joining the first.
        let ed = CadSketchEditorModel(spec: spec, sketch: CadSketch(), solve: { try await h.cadSketchSolve(sketch: $0) })
        ed.tool = .line
        let corners: [SIMD2<Double>] = [[0, 0], [61, 0.5], [61, 8], [8, 8], [8, 41], [0, 41]].map { SIMD2($0[0], $0[1]) }
        for c in corners { ed.lineTap(c, reuse: nil) }
        let first = try XCTUnwrap(ed.sketch.pointIDs.first { ed.sketch.points[$0] == SIMD2(0, 0) })
        ed.lineTap(SIMD2(0, 0), reuse: first)
        await ed.settle()
        XCTAssertEqual(ed.sketch.entities.count, 6)
        XCTAssertEqual(ed.state, "under", ed.badge)
        print("LIVE after drawing:", ed.badge)

        // 2. Hold it with rules from the palette: pin the corner, then four lengths.
        func choose(_ ids: [String]) { ed.clearSelection(); ids.forEach(ed.toggle) }
        func rule(_ type: String) throws -> String {
            let o = try XCTUnwrap(ed.offered.first { $0.rule.type == type }, "\(type) offered for \(ed.selection)")
            return try XCTUnwrap(ed.apply(o))
        }
        choose([first]); _ = try rule("fixed")
        let lines = ed.sketch.entities.map(\.id)
        var lengths: [String: String] = [:]
        for (l, v) in zip([lines[0], lines[1], lines[3], lines[4]], [60.0, 8, 32, 8]) {
            choose([l]); let d = try rule("distance"); ed.setValue(d, v); lengths[l] = d
        }
        await ed.settle()
        XCTAssertEqual(ed.state, "exact", ed.badge)
        print("LIVE after rules:", ed.badge)
        shot("live-1-sketch-defined", CadSketchEditorView(title: "Bracket outline", model: ed) { _, _, _ in })

        // A deliberate conflict, to see it named, then taken away again.
        choose([lines[0]]); let clash = try rule("distance"); ed.setValue(clash, 70)
        await ed.settle()
        XCTAssertEqual(ed.state, "over", ed.badge)
        XCTAssertTrue(ed.isConflict(clash) || ed.solution?.conflicts.isEmpty == false, ed.badge)
        print("LIVE conflict:", ed.badge, ed.conflictSentences.map(\.text))
        shot("live-2-sketch-conflict", CadSketchEditorView(title: "Bracket outline", model: ed) { _, _, _ in })
        ed.selectRule(clash); ed.deleteSelection()
        await ed.settle()
        XCTAssertEqual(ed.state, "exact", ed.badge)

        // 3. Extrude it and build.
        m.draft.name = "PP test — sketch editor (delete me)"
        let e = try XCTUnwrap(m.addStep(op))
        m.draft.set("sketch", to: ed.sketch.value, in: e)
        m.draft.set("height", to: .number(6), in: e)
        let built_ = await m.build(); let built = try XCTUnwrap(built_, m.buildProblem ?? "")
        print("LIVE built:", built.design, built.sizeText ?? "")
        XCTAssertEqual(built.dimensionsMm?.first ?? 0, 60, accuracy: 0.2)

        // 4. A variable drives the bottom length.
        m.setVariable(CadVariableDraft(name: "width", value: 60))
        m.link("\(e).sketch.\(lengths[lines[0]]!)", to: "width")
        let linked_ = await m.build(); let linked = try XCTUnwrap(linked_, m.buildProblem ?? "")
        XCTAssertEqual(linked.variables.first { $0.name == "width" }?.value, 60)
        m.setVariable(CadVariableDraft(name: "width", value: 90))
        let changed_ = await m.build(); let changed = try XCTUnwrap(changed_, m.buildProblem ?? "")
        print("LIVE after width = 90:", changed.revision, changed.sizeText ?? "", changed.variables)
        XCTAssertEqual(changed.dimensionsMm?.first ?? 0, 90, accuracy: 0.2, "the part followed the variable")
        XCTAssertEqual(CadSketch(m.draft.step(e)?.values["sketch"])?.rule(lengths[lines[0]]!)?.value, 90)
        shot("live-3-step-editor", NavigationStack { CadStepEditorView(model: m, stepID: e, hub: { h }) }, wait: 4)
        shot("live-4-variables-card", List { CadVariablesSection(model: m, editing: .constant(nil), adding: .constant(false), deleting: .constant(nil)) }, wait: 1)
    }

    private func shot<V: View>(_ name: String, _ v: V, wait: TimeInterval = 1.5) {
        guard let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty else { return }
        let size = CGSize(width: 390, height: 844)
        let host = UIHostingController(rootView: v)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.rootViewController = host
        window.makeKeyAndVisible()
        RunLoop.current.run(until: Date().addingTimeInterval(wait))
        let img = UIGraphicsImageRenderer(size: size).image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        try? img.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
        window.isHidden = true
    }
}
