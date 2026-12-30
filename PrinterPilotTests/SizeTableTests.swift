import XCTest
@testable import PrinterPilot

/// SIZE VS HOW MANY FIT.
///
/// Pinned: the wire (what is sent, what the hub's real answer decodes to), the rules (which sizes are sweet spots, how a time and a
/// weight are said, the headline), the model (rows arrive progressively, the estimate is waited for, a printer change drops what is
/// in flight, a refused slice leaves the counts standing), and the viewer hand-off (a tapped row asks for THAT size, even one copy).
@MainActor
final class SizeTableTests: XCTestCase {
    private func model(hub: MockHub, current: Double = 1, printer: String = "sv08-max") -> SizeTableModel {
        let m = SizeTableModel(path: "/lib/Macaroon.3mf", name: "Macaroon", currentScale: current,
                               printers: [.init(id: "sv08-max", name: "SV08 Max"), .init(id: "u1", name: "Snapmaker U1"),
                                          .init(id: "a1", name: "Bambu A1")], printerId: printer)
        m.hubProvider = { hub }
        m.pollEvery = .milliseconds(5)
        return m
    }

    private func settled(_ m: SizeTableModel, timeout: Double = 3) async {
        let end = Date().addingTimeInterval(timeout)
        while (m.counting || m.estimateState == .working) && Date() < end { try? await Task.sleep(for: .milliseconds(10)) }
    }

    // MARK: the wire

    func testTheRequestsAreSnakeCaseAndOmitWhatWasNotAsked() throws {
        func json<T: Encodable>(_ v: T) throws -> [String: Any] {
            try JSONSerialization.jsonObject(with: HubCoding.makeEncoder().encode(v)) as! [String: Any]
        }
        let t = try json(SizeTableRequest(path: "/a.3mf", printer: "u1", scales: [0.9, 1], scale: 1, gapMm: 8))
        XCTAssertEqual(t["path"] as? String, "/a.3mf"); XCTAssertEqual(t["printer"] as? String, "u1")
        XCTAssertEqual(t["scales"] as? [Double], [0.9, 1]); XCTAssertEqual(t["gap_mm"] as? Double, 8)
        XCTAssertNil(try json(SizeTableRequest(path: "/a.3mf", printer: "u1"))["scales"])
        let c = try json(CopiesRequest(path: "/a.3mf", printer: "u1", count: 9, scale: 0.9))
        XCTAssertEqual(c["scale"] as? Double, 0.9)
        XCTAssertNil(try json(CopiesRequest(path: "/a.3mf", printer: "u1", count: 9))["scale"], "no size asked, none sent")
    }

    func testTheHubsRealAnswersDecode() throws {
        let table = Data(#"{"ok":true,"printer_id":"sv08-max","name":"SV08 Max","rows":[{"scale":0.9,"fits":8,"footprint_mm":[140.4,135.9],"largest_mm":140.4,"height_mm":29.5},{"scale":1.0,"fits":5,"footprint_mm":[156.0,151.4],"largest_mm":156.0,"height_mm":32.8}],"gap_mm":18.0,"insight":"Shrinking to 90% fits 8 instead of 5.","scale":1.0}"#.utf8)
        let t = try HubCoding.decode(SizeTableAnswer.self, from: try HTTPHubClient.fitsResult(status: 200, data: table))
        XCTAssertEqual(t.rows.map(\.fits), [8, 5]); XCTAssertEqual(t.rows[1].largestMm, 156.0); XCTAssertEqual(t.insight, "Shrinking to 90% fits 8 instead of 5.")
        let est = Data(#"{"ok":true,"state":"done","message":"","rows":{"0.9":{"scale":0.9,"grams":64.1,"seconds":14300,"basis":"calibrated","calibrated":true,"from":"the slicer's estimate, adjusted to match your 16-copy print at 60% on the SV08 Max"},"1.0":{"scale":1.0,"grams":null,"seconds":null,"basis":null,"calibrated":false,"from":""}},"accuracy":"About 25%.","slice_count":2,"history_count":1}"#.utf8)
        let e = try HubCoding.decode(SizeEstimateAnswer.self, from: try HTTPHubClient.fitsResult(status: 200, data: est))
        XCTAssertEqual(e.state, "done"); XCTAssertEqual(e.rows.map(\.scale), [0.9, 1.0], "sorted by size, whatever order the hub sent")
        XCTAssertEqual(e.rows[0].grams, 64.1); XCTAssertTrue(e.rows[0].calibrated); XCTAssertNil(e.rows[1].grams); XCTAssertEqual(e.sliceCount, 2)
        let refused = Data(#"{"reason":"No such printer.","fix":""}"#.utf8)
        XCTAssertThrowsError(try HTTPHubClient.fitsResult(status: 404, data: refused)) { XCTAssertEqual(($0 as? CopiesFailure)?.reason, "No such printer.") }
    }

    // MARK: the rules

    func testTheStepsAreFiftyToOneThirtyInFivesAndKeepTheCurrentSize() {
        let s = SizeTableLogic.steps(current: 1)
        XCTAssertEqual(s.first, 0.5); XCTAssertEqual(s.last, 1.3); XCTAssertEqual(s.count, 17)
        XCTAssertEqual(SizeTableLogic.steps(current: 0.93).count, 18); XCTAssertTrue(SizeTableLogic.steps(current: 0.93).contains(0.93))
        let order = SizeTableLogic.askOrder(s, current: 1)
        XCTAssertEqual(order.first?.first, 1.0, "the row he is looking for comes first"); XCTAssertEqual(order.flatMap { $0 }.count, 17)
    }

    func testSweetSpotsAreTheBiggestSizeThatGetsMoreThanNow() {
        let counts = [(0.8, 9), (0.85, 9), (0.9, 8), (0.95, 5), (1.0, 5), (1.1, 4)].map { SizeTableRow(scale: $0.0, fits: $0.1) }
        let rows = SizeTableLogic.rows(counts: counts, estimate: [], current: 1.0)
        XCTAssertEqual(rows.filter(\.isSweetSpot).map(\.scale), [0.85, 0.9], "85% is the largest that fits 9; 90% the largest that fits 8")
        XCTAssertEqual(rows.first { $0.scale == 0.85 }?.delta, 4); XCTAssertEqual(rows.first { $0.scale == 1.1 }?.delta, -1)
        XCTAssertNil(rows.first { $0.isCurrent }?.delta); XCTAssertEqual(rows.filter(\.isCurrent).count, 1)
        XCTAssertEqual(SizeTableLogic.sweetSpotLabel(rows.first { $0.scale == 0.85 }!), "85%: 9 fit (+4)")
    }

    func testPlateFiguresAreThePerPieceFiguresTimesTheCount() {
        let counts = [SizeTableRow(scale: 0.9, fits: 8), SizeTableRow(scale: 1.0, fits: 5)]
        let est = [SizeEstimateRow(scale: 0.9, grams: 60, seconds: 14000, basis: "slicer"), SizeEstimateRow(scale: 1.0, grams: 82, seconds: 17000, basis: "slicer")]
        let r = SizeTableLogic.rows(counts: counts, estimate: est, current: 1)
        XCTAssertEqual(r[0].plateGrams, 480); XCTAssertEqual(r[0].plateSeconds, 112000); XCTAssertEqual(r[1].plateGrams, 410)
        XCTAssertNil(SizeTableLogic.rows(counts: counts, estimate: [], current: 1)[0].plateGrams, "no estimate yet: no number, never a zero")
    }

    func testTimesAndWeightsAreSaidRoundedAndABlankIsADash() {
        XCTAssertEqual(SizeTableLogic.duration(2400), "40 min"); XCTAssertEqual(SizeTableLogic.duration(5.0 * 3600), "5 h")
        XCTAssertEqual(SizeTableLogic.duration(5.4 * 3600), "5.5 h"); XCTAssertEqual(SizeTableLogic.duration(31.2 * 3600), "31 h")
        XCTAssertEqual(SizeTableLogic.duration(100 * 3600), "4 d 4 h"); XCTAssertEqual(SizeTableLogic.duration(96 * 3600), "4 d")
        XCTAssertEqual(SizeTableLogic.duration(nil), "\u{2013}"); XCTAssertEqual(SizeTableLogic.duration(0), "\u{2013}")
        XCTAssertEqual(SizeTableLogic.grams(82.4), "82 g"); XCTAssertEqual(SizeTableLogic.grams(1234), "1.2 kg"); XCTAssertEqual(SizeTableLogic.grams(nil), "\u{2013}")
        XCTAssertEqual(SizeTableLogic.deltaLabel(4), "+4"); XCTAssertEqual(SizeTableLogic.deltaLabel(-2), "\u{2212}2"); XCTAssertEqual(SizeTableLogic.deltaLabel(0), "")
    }

    func testTheHeadlineSaysWhatShrinkingBuysAndHowFarGrowingStaysFree() {
        func rows(_ p: [(Double, Int)]) -> [SizeTableRow] { p.map { SizeTableRow(scale: $0.0, fits: $0.1) } }
        // The same cases the hub pins (hub/tests/test_adapt_sizes.py), so the demo and the real answer read alike.
        XCTAssertEqual(SizeTableLogic.insight(rows: rows([(0.8, 9), (0.9, 8), (1.0, 5), (1.1, 5), (1.2, 4)]), current: 1),
                       "Shrinking to 90% fits 8 instead of 5. Growing to 110% still fits 5.")
        XCTAssertTrue(SizeTableLogic.insight(rows: rows([(0.9, 5), (1.0, 5), (1.1, 4)]), current: 1).contains("no smaller size"))
        XCTAssertTrue(SizeTableLogic.insight(rows: rows([(0.8, 3), (0.9, 1), (1.0, 0)]), current: 1).hasPrefix("Too big at 100%: 90% is the largest"))
        XCTAssertEqual(SizeTableLogic.insight(rows: rows([(1.0, 0), (1.1, 0)]), current: 1), "It does not fit at any size in this table.")
    }

    func testTheFootnoteNamesTheRowsThatMatchAPastPrintAndAdmitsARoughOne() {
        let counts = [SizeTableRow(scale: 0.6, fits: 16), SizeTableRow(scale: 1.0, fits: 5)]
        let cal = SizeTableLogic.rows(counts: counts, estimate: [SizeEstimateRow(scale: 0.6, grams: 29, seconds: 8000, basis: "history", calibrated: true),
                                                                  SizeEstimateRow(scale: 1.0, grams: 82, seconds: 17000, basis: "slicer")], current: 1)
        XCTAssertTrue(SizeTableLogic.basisNote(cal)?.contains("Matched to your past prints: 60%") == true)
        let rough = SizeTableLogic.rows(counts: counts, estimate: [SizeEstimateRow(scale: 1.0, grams: 82, seconds: 17000, basis: "rough")], current: 1)
        XCTAssertTrue(SizeTableLogic.basisNote(rough)?.contains("could be well out") == true)
        XCTAssertNil(SizeTableLogic.basisNote(SizeTableLogic.rows(counts: counts, estimate: [], current: 1)))
    }

    func testOnlyAModelFileByPathCanBeAsked() {
        XCTAssertTrue(SizeTableLogic.supports(.hubPath("/lib/a.3mf", name: "a"))); XCTAssertTrue(SizeTableLogic.supports(.hubPath("/lib/a.STL", name: "a")))
        XCTAssertFalse(SizeTableLogic.supports(.hubPath("/lib/a.gcode", name: "a")))
        XCTAssertFalse(SizeTableLogic.supports(.adaptJob("j", name: "a")), "a prepared job keeps the size it was prepared at")
    }

    // MARK: the model

    func testTheTableFillsWithCountsTheHeadlineAndThenTheEstimate() async {
        let hub = MockHub(ticking: false); let m = model(hub: hub)
        m.start()
        await settled(m)
        XCTAssertEqual(m.counts.count, 17); XCTAssertEqual(m.estimateState, .done); XCTAssertEqual(m.estimates.count, 17)
        let row = m.rows.first { $0.scale == 1.0 }
        XCTAssertNotNil(row?.plateSeconds); XCTAssertEqual(m.printerName, "SV08 Max")
        XCTAssertNotNil(m.headline); XCTAssertNotNil(m.accuracy)
        let calls = await hub.sizeTableCalls
        XCTAssertEqual(calls.first?.scales?.first, 1.0, "the current size is asked first"); XCTAssertGreaterThan(calls.count, 2, "asked a few sizes at a time, so the table fills as it goes")
        XCTAssertEqual(calls.last?.scales?.count, 17, "the last ask is for every size, for the one-line headline")
        XCTAssertTrue(calls.allSatisfy { $0.printer == "sv08-max" && $0.path == "/lib/Macaroon.3mf" })
    }

    func testTheEstimateIsAskedAgainUntilTheSlicerIsDone() async {
        let hub = MockHub(ticking: false); await hub.setSizeEstimate(waits: 3)
        let m = model(hub: hub)
        m.start()
        await settled(m)
        let calls = await hub.sizeEstimateCalls
        XCTAssertEqual(calls.count, 4, "three running answers, then done"); XCTAssertEqual(Set(calls.map(\.scales.count)), [17])
        XCTAssertEqual(m.estimateState, .done)
    }

    func testARefusedSliceLeavesTheCountsStandingAndSaysWhy() async {
        let hub = MockHub(ticking: false); await hub.setSizeEstimate(waits: 0, fails: true)
        let m = model(hub: hub)
        m.start()
        await settled(m)
        XCTAssertEqual(m.counts.count, 17, "the counts do not depend on the slicer")
        guard case .unavailable(let why) = m.estimateState else { return XCTFail("expected unavailable, got \(m.estimateState)") }
        XCTAssertTrue(why.contains("could not slice")); XCTAssertNil(m.rows.first?.plateSeconds, "no number is invented")
    }

    func testChoosingAnotherPrinterAsksAgainForThatPrinterAndDropsTheOld() async {
        let hub = MockHub(ticking: false); let m = model(hub: hub)
        m.start(); await settled(m)
        let big = m.rows.first { $0.scale == 1.0 }?.fits ?? 0
        m.selected = 1.0
        m.choose("u1")
        XCTAssertNil(m.selected); XCTAssertTrue(m.counts.isEmpty, "the SV08's rows are not shown under the U1's name")
        await settled(m)
        let small = m.rows.first { $0.scale == 1.0 }?.fits ?? 99
        XCTAssertLessThan(small, big, "the U1's plate is smaller")
        let est = await hub.sizeEstimateCalls
        XCTAssertEqual(est.last?.printer, "u1")
    }

    func testADroppedConnectionIsAskedAgainAndOnlyAHubRefusalIsFinal() async {
        let hub = MockHub(ticking: false); await hub.setSizeTableDrops(2)
        let m = model(hub: hub); m.retryEvery = .milliseconds(1)
        m.start(); await settled(m)
        XCTAssertNil(m.problem, "two dropped asks, then the table came"); XCTAssertEqual(m.counts.count, 17)
        let dropped = MockHub(ticking: false); await dropped.setSizeTableDrops(99)
        let m2 = model(hub: dropped); m2.retryEvery = .milliseconds(1)
        m2.start(); await settled(m2)
        XCTAssertTrue(m2.problem?.contains("connection") == true, "after the retries the words say what happened"); XCTAssertTrue(m2.counts.isEmpty)
        let calls = await dropped.sizeTableCalls
        XCTAssertEqual(calls.count, 3, "asked three times for the first chunk, not for ever")
    }

    func testAnOlderHubSaysSoInsteadOfShowingAnEmptyTable() async {
        let hub = MockHub(ticking: false); await hub.setCopiesUnavailable(true)
        let m = model(hub: hub)
        m.start(); await settled(m)
        XCTAssertTrue(m.problem?.contains("Update the PrinterPilot hub") == true); XCTAssertTrue(m.counts.isEmpty)
    }

    // MARK: the viewer hand-off

    private func copiesModel(_ hub: MockHub) -> CopiesModel {
        let c = CopiesModel(source: .hubPath("/lib/Macaroon.3mf", name: "Macaroon.3mf"))
        c.hubProvider = { hub }; c.printerProvider = { "u1" }; c.debounce = .milliseconds(1)
        return c
    }

    func testATappedRowAsksForThatSizeAndEvenOneCopyAtASizeIsWrittenNotSkipped() async {
        let hub = MockHub(ticking: false); let c = copiesModel(hub)
        await c.ask(count: 1, fill: false, scale: 0.9)
        let calls = await hub.copiesCalls
        XCTAssertEqual(calls.count, 1, "one copy at 90% is not the original, so the hub is asked"); XCTAssertEqual(calls.first?.scale, 0.9)
        XCTAssertEqual(c.scale, 0.9); XCTAssertNotEqual(c.effective, .hubPath("/lib/Macaroon.3mf", name: "Macaroon.3mf"))
        await c.ask(count: 4, fill: false)
        let later = await hub.copiesCalls
        XCTAssertEqual(later.last?.scale, 0.9, "the stepper keeps the size")
    }

    func testGoingBackToTheFilesOwnSizeIsOneAskAndLeavesTheOriginal() async {
        let hub = MockHub(ticking: false); let c = copiesModel(hub)
        await c.ask(count: 1, fill: false, scale: 0.9)
        await c.ask(count: 1, fill: false, scale: 1)
        XCTAssertEqual(c.scale, 1); XCTAssertEqual(c.effective, .hubPath("/lib/Macaroon.3mf", name: "Macaroon.3mf"))
        let calls = await hub.copiesCalls
        XCTAssertEqual(calls.count, 1, "back to 100% with one copy is the original: nothing to ask")
    }

    /// "Back to 100%" with more copies on the plate than fit at 100%: 100%, with as many as fit, and it says how many. The hub
    /// refuses the whole number, and the button used to stop there with the size unchanged (seen with 64 at 50%).
    /// MUTATION: in `resetScale`, ask without `orAsManyAsFit`.
    func testBackToFullSizeKeepsAsManyCopiesAsFitAndSaysHowMany() async {
        let hub = MockHub(ticking: false); let c = copiesModel(hub)
        await c.ask(count: 36, fill: false, scale: 0.5)
        XCTAssertEqual(c.placed, 36); XCTAssertEqual(c.scale, 0.5)
        c.resetScale()
        for _ in 0..<200 where c.scale != 1 || c.phase != .idle { try? await Task.sleep(for: .milliseconds(10)) }
        XCTAssertEqual(c.scale, 1, "the button does what it says")
        XCTAssertEqual(c.placed, 9, "with as many as the demo U1 holds at 100%"); XCTAssertEqual(c.wanted, 9)
        XCTAssertEqual(c.note, "9 fit at 100%.")
        XCTAssertEqual(c.phase, .idle, "not a refusal")
        let asked = await hub.copiesCalls.map(\.count)
        XCTAssertEqual(asked, [36, 36, 9], "all of them first, then the number the hub said fits")
    }

    /// When they all fit, nothing is dropped. And typing a number that does not fit is still refused, never quietly made smaller.
    func testBackToFullSizeKeepsEveryCopyThatFits() async {
        let hub = MockHub(ticking: false); let c = copiesModel(hub)
        await c.ask(count: 4, fill: false, scale: 0.5)
        c.resetScale()
        for _ in 0..<200 where c.scale != 1 || c.phase != .idle { try? await Task.sleep(for: .milliseconds(10)) }
        XCTAssertEqual(c.scale, 1); XCTAssertEqual(c.placed, 4)
        await c.ask(count: 12, fill: false)
        XCTAssertEqual(c.placed, 4)
        guard case .refused = c.phase else { return XCTFail("asking for too many is still refused: \(c.phase)") }
    }

    func testARefusedSizeLeavesTheOldSizeInPlace() async {
        let hub = MockHub(ticking: false); let c = copiesModel(hub)
        await c.ask(count: 4, fill: false, scale: 0.9)
        await c.ask(count: 40, fill: false, scale: 0.7)       // the demo U1 holds eighteen at 70%
        XCTAssertEqual(c.scale, 0.9, "a refusal changes nothing, the size included"); XCTAssertEqual(c.placed, 4)
    }

    func testAPreparedJobCannotBeScaled() async {
        let hub = MockHub(ticking: false)
        let c = CopiesModel(source: .adaptJob("job-1", name: "Macaroon"))
        c.hubProvider = { hub }
        XCTAssertFalse(c.canScale); c.use(scale: 0.9, count: 4)
        try? await Task.sleep(for: .milliseconds(50))
        let calls = await hub.copiesCalls
        XCTAssertTrue(calls.isEmpty)
    }

    func testTheFitsLineIsKeyedByTheSizeSoItNeverDescribesAnotherSize() {
        let s = ModelSource.hubPath("/lib/a.3mf", name: "a")
        XCTAssertNotEqual(FitsModel.key(source: s, printerIds: ["u1"], version: nil, scale: 1), FitsModel.key(source: s, printerIds: ["u1"], version: nil, scale: 0.9))
        XCTAssertEqual(FitsModel.request(source: s, printerIds: [], scale: 0.9)?.scale, 0.9)
        XCTAssertNil(FitsModel.request(source: s, printerIds: [], scale: 1)?.scale)
    }

    // MARK: "Prepare N at X%"

    func testPreparingClosesTheTableOnceThePlateIsWritten() async {
        let hub = MockHub(ticking: false)
        var made: [FitsPrepared] = [], closed = 0
        let problem = await SizeTablePrepare.run(source: .hubPath("/lib/Cube.3mf", name: "Cube"), printerId: "sv08-max",
                                                 count: 20, scale: 0.5, hub: hub,
                                                 onPrepare: { made.append($0); XCTAssertEqual(closed, 0, "handed over before it closes") },
                                                 close: { closed += 1 })
        XCTAssertNil(problem)
        XCTAssertEqual(made.map(\.count), [20])
        XCTAssertEqual(made.map(\.scale), [0.5])
        XCTAssertEqual(closed, 1)
    }

    func testARefusedPrepareKeepsTheTableOpenAndSaysWhy() async {
        let hub = MockHub(ticking: false)
        var made = 0, closed = 0
        let problem = await SizeTablePrepare.run(source: .hubPath("/lib/Cube.3mf", name: "Cube"), printerId: "sv08-max",
                                                 count: 200, scale: 0.5, hub: hub,
                                                 onPrepare: { _ in made += 1 }, close: { closed += 1 })
        XCTAssertTrue(problem?.hasPrefix("Only 120 of the 200 copies fit") == true, problem ?? "nil")
        XCTAssertEqual(made, 0)
        XCTAssertEqual(closed, 0)
    }

}
