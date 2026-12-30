import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// Variables and links (docs/HUB-API-CONTRACT.md, "Variables and formulas"), the sketch editor's way into a design, and the colour
/// mix on an ask. Against the demo Mac where a whole loop is the point. Each test names the mutation it catches.
@MainActor
final class CadVariablesTests: XCTestCase {

    private func model(_ hub: MockHub) async -> CadWorkbenchModel {
        let m = CadWorkbenchModel(hub: { hub })
        await m.load()
        return m
    }

    private func draft(_ vars: [CadVariableDraft], links: [String: String] = [:]) -> CadPartDraft {
        CadPartDraft(name: "Bracket", steps: [CadStep(id: "box_2", op: "box", values: ["size": .array([.number(40), .number(20), .number(10)])])],
                     variables: vars, links: links)
    }

    // MARK: The change sent

    /// A variable given a new number is the hub's own `var.<name>` set.
    /// MUTATION: return `replace` for every variable change -> this fails on the change type.
    func testANewNumberForAVariableIsAVarSet() {
        let base = draft([CadVariableDraft(name: "width", value: 50), CadVariableDraft(name: "wall", value: 2)], links: ["box_2.size.0": "width"])
        var d = base
        d.variables[0].value = 80
        XCTAssertEqual(d.plan(against: base), .revise(.set(values: ["var.width": .number(80)])))
    }

    /// A new variable, a formula, or a new link: the whole set, in a replace. Unchanged ones are left out (the hub keeps them).
    func testAddedVariablesAndLinksGoWholeInAReplace() throws {
        let base = draft([CadVariableDraft(name: "width", value: 50)])
        var d = base
        d.variables.append(CadVariableDraft(name: "half", value: nil, formula: "width/2"))
        guard case .revise(.replace(_, _, let vars, let links)) = d.plan(against: base) else { return XCTFail("\(d.plan(against: base))") }
        XCTAssertEqual(vars?.count, 2)
        XCTAssertEqual(vars?[1], .object(["name": .string("half"), "formula": .string("width/2")]), "a formula goes as a formula only")
        XCTAssertNil(links, "links did not change, so they are left out")
        var l = base
        l.links["box_2.size.0"] = "width"
        guard case .revise(.replace(_, _, let v2, let l2)) = l.plan(against: base) else { return XCTFail() }
        XCTAssertNil(v2)
        XCTAssertEqual(l2, ["box_2.size.0": "width"])
        let json = CadChange.replace(ops: [], name: nil, variables: [], links: [:]).json
        XCTAssertNotNil(json["variables"], "an empty list is sent: it means 'none from now on'")
    }

    /// A link to a step that is gone, or to a sketch measurement that is gone, is never sent (the hub refuses a link to nothing).
    /// MUTATION: use `links` instead of `liveLinks` in `document()` -> the dead links reach the hub.
    func testDeadLinksAreNotSent() throws {
        var k = CadSketch(); let a = k.addPoint(SIMD2(0, 0)), b = k.addPoint(SIMD2(10, 0)); let l = k.addLine(from: a, to: b)!
        let d1 = k.addRule("distance", on: l, value: 10)
        var d = draft([CadVariableDraft(name: "w", value: 10)],
                      links: ["box_2.size.0": "w", "gone.wall": "w", "e.sketch.\(d1)": "w", "e.sketch.d99": "w"])
        d.steps.append(CadStep(id: "e", op: "extrude", values: ["sketch": k.value, "height": .number(5)]))
        let sent = try XCTUnwrap(d.document()["links"] as? [String: String])
        XCTAssertEqual(sent, ["box_2.size.0": "w", "e.sketch.\(d1)": "w"])
        XCTAssertNil(draft([]).document()["variables"], "a design without variables is written as before")
    }

    func testRemovingAVariableTakesTheLinksThatNameIt() async {
        let m = await model(MockHub())
        m.draft = draft([CadVariableDraft(name: "width", value: 50), CadVariableDraft(name: "wall", value: 2)],
                        links: ["box_2.size.0": "width * 2", "box_2.size.1": "wall"])
        XCTAssertEqual(m.followers(of: "width"), 1)
        m.removeVariable("width")
        XCTAssertEqual(m.draft.links, ["box_2.size.1": "wall"])
        XCTAssertEqual(m.draft.variables.map(\.name), ["wall"])
    }

    func testAPreviewRefusalCarriesTheHubsSentencePerVariable() {
        let body = Data(#"{"reason":"'a' depends on 'b', which depends on 'a'.","problems":[{"path":"variables.a","reason":"x"}],"variables":[{"name":"a","value":null,"formula":"b","problem":"'a' depends on 'b', which depends on 'a'."}]}"#.utf8)
        let r = CadPreviewRefusal.parse(body, sentIDs: [])
        XCTAssertEqual(r?.variables.first?.problem, "'a' depends on 'b', which depends on 'a'.")
    }

    // MARK: The whole loop on the demo Mac

    /// Draw an extrude, make its length follow `width`, build; change `width`, build again: the part follows.
    /// MUTATION: drop the adopt-the-hub's-part block in `build()` -> the sketch's measurement still reads 50 after the change.
    func testAVariableDrivesASketchMeasurementAndThePartFollows() async throws {
        let hub = MockHub()
        let m = await model(hub)
        m.draft.name = "Bracket"
        let e = try XCTUnwrap(m.addStep(try XCTUnwrap(m.op("extrude"))))
        m.setVariable(CadVariableDraft(name: "width", value: 50))
        m.link("\(e).sketch.d1", to: "width")
        let first = try await XCTUnwrapAsync(await m.build())
        XCTAssertNil(m.buildProblem)
        XCTAssertEqual(first.dimensionsMm?.first ?? 0, 50, accuracy: 2.5, "the sketch's length follows width")
        XCTAssertEqual(first.variables.first?.value, 50)
        XCTAssertEqual(CadSketch(m.draft.step(e)?.values["sketch"])?.rule("d1")?.value, 50, "the hub's number is in the field")

        m.setVariable(CadVariableDraft(name: "width", value: 80))
        let second = try await XCTUnwrapAsync(await m.build())
        let change = await hub.cadChangeCalls.last?.change
        XCTAssertEqual(change?["type"] as? String, "set")
        XCTAssertEqual((change?["values"] as? [String: Any])?["var.width"] as? Int, 80)
        XCTAssertEqual(second.dimensionsMm?.first ?? 0, 80, accuracy: 2.5)
        XCTAssertEqual(CadSketch(m.draft.step(e)?.values["sketch"])?.rule("d1")?.value, 80)
        XCTAssertFalse(m.changedSinceBuild)
    }

    /// Every sketch field is handled by its own name: a loft's `top` and a sweep's `path` follow variables through
    /// `<step>.<field>.<rule id>` exactly as an extrude's `sketch` does, and both build on the demo Mac.
    /// MUTATION: make `CadLinks.pruned` keep only `.sketch.` links -> the loft link is dropped and the top stays 20 mm.
    func testALoftAndASweepFollowVariablesByFieldName() async throws {
        let hub = MockHub()
        let m = await model(hub)
        m.draft.name = "Vase and handle"
        let loft = try XCTUnwrap(m.addStep(try XCTUnwrap(m.op("loft"))))
        m.setVariable(CadVariableDraft(name: "top_w", value: 30))
        m.link("\(loft).top.d1", to: "top_w")
        XCTAssertEqual(m.draft.liveLinks["\(loft).top.d1"], "top_w")
        let first = await m.build()
        XCTAssertNotNil(first, m.buildProblem ?? "")
        XCTAssertEqual(CadSketch(m.draft.step(loft)?.values["top"])?.rule("d1")?.value, 30)

        let h2 = MockHub()
        let s = await model(h2)
        s.draft.name = "Handle"
        let sweep = try XCTUnwrap(s.addStep(try XCTUnwrap(s.op("sweep"))))
        s.setVariable(CadVariableDraft(name: "up", value: 35))
        s.link("\(sweep).path.d1", to: "up")
        let built = await s.build()
        let rev = try XCTUnwrap(built, s.buildProblem ?? "")
        XCTAssertEqual(CadSketch(s.draft.step(sweep)?.values["path"])?.rule("d1")?.value, 35)
        XCTAssertGreaterThan(rev.dimensionsMm?[2] ?? 0, 35, "the handle rises the 35 mm the path now goes up, plus the bend")
    }

    // MARK: Hosted

    /// The Variables card is on the step list from a Mac that has variables; an extrude's step has the sketch and link chips.
    /// MUTATION: delete `if model.hasVariables { CadVariablesSection(...) }` -> no Add a variable.
    func testHostedTheVariablesCardAndTheSketchRowAreThere() async throws {
        let hub = MockHub()
        let m = await model(hub)
        m.draft.name = "Bracket"
        let e = try XCTUnwrap(m.addStep(try XCTUnwrap(m.op("extrude"))))
        m.setVariable(CadVariableDraft(name: "width", value: 50))
        m.link("\(e).height", to: "width / 5")
        let size = CGSize(width: 390, height: 1800)
        let step = HostedUI.ids(await HostedUI.identifiers(in: NavigationStack { CadStepEditorView(model: m, stepID: e, hub: { hub }) },
                                                           size: size, wait: 1.2))
        XCTAssertTrue(step.contains("cadEditSketch"), "\(step.sorted())")
        XCTAssertTrue(step.contains("cadLinkChip-\(e).height"), "\(step.sorted())")
        XCTAssertTrue(step.contains("cadLinkChip-\(e).at.0"), "every number of a position can follow a variable")
        // The step list itself, opened on the built design, as the customer reaches it.
        let built = await m.build()
        let card = HostedUI.ids(await HostedUI.identifiers(in: CadWorkbenchView(hub: { hub }, opening: built), size: size, wait: 2.0))
        XCTAssertTrue(card.contains("cadAddVariable"), "\(card.sorted())")
        XCTAssertTrue(card.contains("cadVariable-width"), "\(card.sorted())")
    }

    // MARK: The colour mix on an ask

    /// "Make it stronger" with a mixed colour chosen is a slice WITH that mix (it used to be dropped without a word).
    /// MUTATION: delete `carryMix(&req, filament: f)` from `ask(_:)` -> the ask reaches the hub with no mix.
    func testAnAskCarriesTheChosenColourMix() async throws {
        let hub = MockHub(ticking: false)
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: "/Users/alex/Desktop/owl.3mf", name: "owl.3mf", hubProvider: { hub },
                               printersProvider: { printers }, preferredPrinter: "u1", onQueued: {},
                               pollInterval: 0, maxMisses: 3, pause: { _ in })
        await m.start()
        await m.waitForVersion()
        XCTAssertTrue(m.canMix)
        m.setMix(MixRequest(components: [2, 3], ratio: [60, 40]), estimate: nil, predicted: "#8A8A8C")
        await m.ask("make it stronger")
        let calls = await hub.askCalls
        let sent = try XCTUnwrap(calls.last)
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: sent.body()) as? [String: Any])
        XCTAssertEqual(body["request"] as? String, "make it stronger")
        let mix = try XCTUnwrap((body["mix"] as? [[String: Any]])?.first, "the ask carries the mix")
        XCTAssertEqual(mix["components"] as? [Int], [2, 3])
        XCTAssertNil(body["orca"], "a mix is an ordinary slice: no orca key")
        XCTAssertEqual((body["filament"] as? [String])?.count, 4, "one filament per head, as on Slice")
    }
}

func XCTUnwrapAsync<T>(_ v: T?, file: StaticString = #filePath, line: UInt = #line) async throws -> T {
    try XCTUnwrap(v, file: file, line: line)
}
