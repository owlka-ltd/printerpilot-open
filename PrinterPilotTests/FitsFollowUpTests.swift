import SwiftUI
import XCTest
@testable import PrinterPilot

/// Follow-ups to "how many fit": the site-model footnote, the summary on the surfaces that lacked it, and the honest "too
/// big" for a model that comes in sized files. Each test names the MUTATION that must turn it red.
@MainActor
final class FitsFollowUpTests: XCTestCase {
    override func setUp() { FitsModel.forgetAll(); FitsModel.resetThrottle() }

    private func app() async -> AppModel {
        let a = AppModel(settings: HubSettings(), arguments: ["--mockhub"], pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                         identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
        await a.store.refresh()
        return a
    }
    private func env<V: View>(_ v: V, _ a: AppModel) -> some View {
        v.environmentObject(a).environmentObject(a.store).environmentObject(a.queue)
    }

    private static let noEstimate = #"""
    {"ok":true,"headline":"Fits 2 on the SV08 Max","estimate_note":"The time and weight come with Prepare, which slices the plate when you ask.","printers":[
      {"printer_id":"sv08-max","name":"SV08 Max","fits":2,"gap_mm":6,"edge_margin_mm":8,"kept_clear":[],
       "layout":[{"angle":0,"x":20,"y":20,"polygon":[[10,10],[30,10],[30,30],[10,30]]}],
       "bed":{"polygon":[[0,0],[100,0],[100,100],[0,100]],"size_mm":[100,100],"kept_clear":[]},
       "estimate":null,"long":false,"why_long":"","suggest":null,"reason":null}]}
    """#

    // MARK: 1. the footnote

    /// MUTATION: return the hub's note whatever `allowsPrepare` says, or drop the replacement in `wording`.
    func testASiteModelsFootnoteNeverPointsAtAPrepareButton() throws {
        let a = try HubCoding.decode(FitsAnswer.self, from: Data(Self.noEstimate.utf8))
        let p = a.printers[0]
        XCTAssertEqual(FitsLogic.noEstimateLine(p, answer: a, allowsPrepare: true), a.estimateNote, "a Library model keeps the hub's words")
        let site = try XCTUnwrap(FitsLogic.noEstimateLine(p, answer: a, allowsPrepare: false))
        XCTAssertFalse(site.contains("with Prepare"), site)
        XCTAssertTrue(site.contains("add it to your library"), site)
        // The weight-from-a-kept-print sentence says the same thing in its own words.
        var withBasis = p
        withBasis.estimate = FitsEstimate(grams: 120, seconds: nil, basis: "Weight from your print on the A1; the time comes with Prepare.")
        XCTAssertTrue(try XCTUnwrap(FitsLogic.estimateLine(withBasis, count: 2, allowsPrepare: true)).contains("comes with Prepare"))
        XCTAssertFalse(try XCTUnwrap(FitsLogic.estimateLine(withBasis, count: 2, allowsPrepare: false)).contains("with Prepare"))
    }

    /// MUTATION: in `FitsPrinterSection.estimate`, stop passing `allowsPrepare` to `noEstimateLine`.
    func testTheSheetOnASitePageUsesTheSiteFootnote() async throws {
        let a = try HubCoding.decode(FitsAnswer.self, from: Data(Self.noEstimate.utf8))
        let source = ModelSource.hubPath("/m.3mf", name: "m.3mf")
        let model = await app()
        func ids(_ allows: Bool) async -> Set<String> {
            HostedUI.ids(await HostedUI.identifiers(in: env(FitsSheet(answer: a, source: source, allowsPrepare: allows, hubProvider: { nil }, onPrepared: { _ in }), model),
                                                    size: CGSize(width: 390, height: 2400), wait: 1.5))
        }
        let site = await ids(false), lib = await ids(true)
        XCTAssertTrue(site.contains("fitsEstimateNote-sv08-max"), "the note is drawn. Drawn: \(site.sorted())")
        XCTAssertFalse(site.contains("fitsEstimateNotePointsAtPrepare-sv08-max"), "and it does not point at a Prepare button")
        XCTAssertTrue(lib.contains("fitsEstimateNotePointsAtPrepare-sv08-max"), "a Library model keeps the hub's words. Drawn: \(lib.sorted())")
    }

    // MARK: 2. the surfaces that lacked the summary

    /// MUTATION: delete the `FitsSummaryView` line from `PilotFolderView.row`.
    func testALibraryListRowSaysHowManyFitInOneQuietLine() async {
        let a = await app()
        let ids = HostedUI.ids(await HostedUI.identifiers(in: env(NavigationStack { PilotFolderView() }, a), size: CGSize(width: 390, height: 2400), wait: 4))
        XCTAssertTrue(ids.contains("fitsSummaryCompact"), "Drawn: \(ids.sorted().prefix(30))")
        XCTAssertFalse(ids.contains("fitsSummary"), "a row gets the compact form, not the glass pill")
    }

    /// MUTATION: delete the `FitsSummaryView` in `ModelWorkView.detailPart`.
    func testTheModelWorkSheetSaysHowManyFit() async {
        let a = await app()
        let choice = ModelWork.Choice(id: "m-1", name: "Owl.3mf", format: "3MF", detail: "", problem: nil, path: "/lib/Owl.3mf", kind: "3mf")
        let ids = HostedUI.ids(await HostedUI.identifiers(in: env(ModelWorkSheet(preselected: choice), a), size: CGSize(width: 390, height: 2000), wait: 2.5))
        XCTAssertTrue(ids.contains("fitsSummary"), "Drawn: \(ids.sorted().prefix(30))")
    }

    /// MUTATION: delete the `FitsSummaryView` in `ArrivalSheet.addedBody`.
    func testTheArrivalSheetSaysHowManyFitOnceTheFileIsAdded() async throws {
        let a = await app()
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("pp-fu-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = InboxStore(root: dir)
        let src = FileManager.default.temporaryDirectory.appendingPathComponent("pp-src-\(UUID().uuidString)")
        try Data("model bytes".utf8).write(to: src)
        let item = try store.add(InboxItem(kind: .file, filename: "owl.3mf"), payload: src)
        let arrivals = ArrivalsModel(store: store, hubProvider: { a.hub })
        arrivals.refresh()
        let before = HostedUI.ids(await HostedUI.identifiers(in: env(ArrivalSheet(item: item).environmentObject(arrivals), a), size: CGSize(width: 390, height: 2000), wait: 1.5))
        XCTAssertFalse(before.contains("fitsSummary"), "nothing to count before the file is on the hub")
        await arrivals.add(item)
        guard case .added = arrivals.phase else { return XCTFail("the mock hub did not accept the file: \(arrivals.phase)") }
        let ids = HostedUI.ids(await HostedUI.identifiers(in: env(ArrivalSheet(item: item).environmentObject(arrivals), a), size: CGSize(width: 390, height: 2000), wait: 2.5))
        XCTAssertTrue(ids.contains("fitsSummary"), "Drawn: \(ids.sorted().prefix(30))")
    }

    /// A screen of rows must not make the Mac read every file at once. MUTATION: drop the `throttled` wait in `FitsModel.load`.
    func testRowsAskThePacedWayAndAtMostTwoAtATime() async {
        XCTAssertTrue(FitsModel.tryEnter()); XCTAssertTrue(FitsModel.tryEnter())
        XCTAssertFalse(FitsModel.tryEnter(), "the third ask waits")
        let hub = MockHub()
        let m = FitsModel(); m.hubProvider = { hub }
        let task = Task { await m.load(source: .hubPath("/a.3mf", name: "a.3mf"), printerIds: ["u1"], version: "t", throttled: true) }
        try? await Task.sleep(nanoseconds: 700_000_000)
        let waiting = await hub.fitsCalls.count
        XCTAssertEqual(waiting, 0, "both places taken: nothing reached the hub")
        FitsModel.leave()
        await task.value
        let done = await hub.fitsCalls.count
        XCTAssertEqual(done, 1)
        FitsModel.resetThrottle()
    }

    // MARK: 3. a model that comes in sized files

    private func fit(smaller: SiteSmallerFile?) -> SiteFit {
        SiteFit(printerId: "u1", name: "U1", verdict: .tooBig, copies: 0, basis: "x", smaller: smaller)
    }

    /// MUTATION: say "Too big" whatever `smaller` holds.
    func testAFlatTooBigBecomesASmallerFileFitsWhenTheHubSaysOneDoes() {
        XCTAssertEqual(SiteFitWords.tooBig(fit(smaller: nil)), "Too big for the U1")
        XCTAssertEqual(SiteFitWords.tooBig(fit(smaller: SiteSmallerFile(name: "pegboard-200.stl", copies: 2))), "A smaller file fits the U1")
    }

    // MARK: 4. MakerWorld cannot be counted without a sign-in

    private func mwFits(copies: Int?) -> SiteFits {
        SiteFits(printers: [SiteFit(printerId: "sv08", name: "SV08 Max", verdict: .fits, copies: copies, basis: nil, smaller: nil)], headline: nil)
    }

    /// MUTATION: return `.pills` for a count-less MakerWorld row (the bug), or ignore `settled` (pills flash first).
    func testACountlessMakerWorldRowSaysWhyOnceMeasuringHasFinishedAndNeverShowsBarePills() {
        let note = "Can't count how many fit: MakerWorld only gives its files to a signed-in account."
        XCTAssertEqual(SiteFitWords.fitsRow(site: .makerworld, fits: mwFits(copies: nil), counted: false, settled: true), .note(note))
        XCTAssertEqual(SiteFitWords.fitsRow(site: .makerworld, fits: mwFits(copies: nil), counted: false, settled: false), .waiting)
    }

    /// MUTATION: apply the note to Printables, or to a MakerWorld page whose count the phone did get.
    func testPrintablesAndACountedPageKeepTheirPills() {
        XCTAssertEqual(SiteFitWords.fitsRow(site: .printables, fits: mwFits(copies: nil), counted: false, settled: true), .pills)
        XCTAssertEqual(SiteFitWords.fitsRow(site: .makerworld, fits: mwFits(copies: nil), counted: true, settled: true), .pills)
        XCTAssertEqual(SiteFitWords.fitsRow(site: .makerworld, fits: mwFits(copies: 4), counted: false, settled: true), .pills)
    }

    /// MUTATION: drop `smaller` from `SiteFit` (the hub's field is then lost on the way in).
    func testTheHubsSmallerFileFieldDecodes() throws {
        let json = #"{"printers":[{"printer_id":"u1","name":"U1","verdict":"too_big","copies":0,"basis":"b","smaller":{"name":"p-200.stl","copies":3}}]}"#
        let f = try HubCoding.decode(SiteFits.self, from: Data(json.utf8))
        XCTAssertEqual(f.printers[0].smaller, SiteSmallerFile(name: "p-200.stl", copies: 3))
        let old = try HubCoding.decode(SiteFits.self, from: Data(#"{"printers":[{"printer_id":"u1","name":"U1","verdict":"too_big"}]}"#.utf8))
        XCTAssertNil(old.printers[0].smaller, "an older hub sends none")
    }
}
