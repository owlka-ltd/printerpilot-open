import SwiftUI
import XCTest
@testable import PrinterPilot

/// HOW MANY FIT ON EACH PRINTER. Pinned: the wire (decoding with and without the optional fields, an older hub hiding the line), that the
/// call goes through the protocol, that the hub's headline is shown as written, that the preview numbers the copies in the order the hub
/// listed them, that "Prepare N" asks `addCopies` for the chosen count and printer and opens the file it returns, and the arithmetic of the
/// "this plate is too long" offer.
@MainActor
final class FitsTests: XCTestCase {
    override func setUp() { FitsModel.forgetAll(); CopiesPlates.forgetAll() }

    private static let full = #"""
    {"ok":true,"headline":"Fits 36 on the SV08 Max · 9 on the Snapmaker U1","objects_per_copy":1,"set_size_mm":[75,75],"scale":1.0,
     "estimates_from":"evidence","estimate_note":null,
     "printers":[
      {"printer_id":"sv08-max","name":"SV08 Max","fits":2,"gap_mm":6,"edge_margin_mm":8,"kept_clear":["Purge line"],
       "layout":[{"angle":0,"x":20,"y":20,"polygon":[[10,10],[30,10],[30,30],[10,30]]},{"angle":0,"x":50,"y":20,"polygon":[[40,10],[60,10],[60,30],[40,30]]}],
       "bed":{"polygon":[[0,0],[100,0],[100,100],[0,100]],"size_mm":[100,100],"kept_clear":[{"what":"Purge line","polygon":[[0,92],[100,92],[100,100],[0,100]]}]},
       "estimate":null,"long":false,"why_long":"","suggest":null,"reason":null},
      {"printer_id":"u1","name":"Snapmaker U1","fits":9,"layout":[],"bed":null,"kept_clear":[],
       "estimate":{"grams":730.0,"seconds":187200,"basis":"From your 9-copy print of this model on the Snapmaker U1."},
       "long":true,"why_long":"A full plate is about 52 hours.","suggest":4,"reason":null}]}
    """#

    // MARK: 1. the wire

    func testTheAnswerDecodesWithEveryField() throws {
        let a = try HubCoding.decode(FitsAnswer.self, from: Data(Self.full.utf8))
        XCTAssertTrue(a.headline.hasPrefix("Fits 36 on the SV08 Max"))
        XCTAssertEqual(a.printers.map(\.printerId), ["sv08-max", "u1"])
        let sv = a.printers[0]
        XCTAssertEqual(sv.fits, 2); XCTAssertEqual(sv.layout.count, 2); XCTAssertEqual(sv.bed?.keptClear.first?.what, "Purge line")
        XCTAssertEqual(sv.bed?.sizeMm, [100, 100]); XCTAssertEqual(sv.keptClear, ["Purge line"]); XCTAssertNil(sv.estimate)
        let u1 = a.printers[1]
        XCTAssertEqual(u1.estimate?.seconds, 187200); XCTAssertEqual(u1.estimate?.grams, 730)
        XCTAssertTrue(u1.long); XCTAssertEqual(u1.suggest, 4); XCTAssertNil(u1.bed)
        XCTAssertEqual(a.estimatesFrom, "evidence")
    }

    func testTheAnswerDecodesWithOnlyTheRequiredFields() throws {
        let a = try HubCoding.decode(FitsAnswer.self, from: Data(#"{"headline":"Fits 4","printers":[{"printer_id":"p"}]}"#.utf8))
        let p = a.printers[0]
        XCTAssertEqual(p.name, "p"); XCTAssertEqual(p.fits, 0); XCTAssertTrue(p.layout.isEmpty); XCTAssertNil(p.bed)
        XCTAssertFalse(p.long); XCTAssertNil(p.estimate); XCTAssertNil(p.suggest)
        XCTAssertFalse(FitsLogic.shows(a), "no printer's plate is known, so nothing is drawn")
    }

    func testCopiesNowDecodesTheLayoutAndBedWhenPresentAndNotWhenAbsent() throws {
        let old = try HubCoding.decode(CopiesResult.self, from: Data(#"{"placed":3,"path":"/x.3mf"}"#.utf8))
        XCTAssertNil(old.layout); XCTAssertNil(old.bed); XCTAssertFalse(old.hasDrawing)
        let new = try HubCoding.decode(CopiesResult.self, from: Data(#"{"placed":1,"layout":[{"angle":0,"x":1,"y":2,"polygon":[[0,0],[1,0],[1,1]]}],"bed":{"polygon":[[0,0],[9,0],[9,9]],"size_mm":[9,9],"kept_clear":[]}}"#.utf8))
        XCTAssertEqual(new.layout?.count, 1); XCTAssertEqual(new.bed?.sizeMm, [9, 9]); XCTAssertTrue(new.hasDrawing)
    }

    func testTheRequestIsSnakeCaseAndNamesOneFileOrOneJob() throws {
        func json(_ r: FitsRequest) throws -> [String: Any] {
            try JSONSerialization.jsonObject(with: HubCoding.makeEncoder().encode(r)) as! [String: Any]
        }
        let p = try json(FitsRequest(path: "/a.3mf", printers: ["u1"], gapMm: 6))
        XCTAssertEqual(p["path"] as? String, "/a.3mf"); XCTAssertEqual(p["printers"] as? [String], ["u1"]); XCTAssertEqual(p["gap_mm"] as? Double, 6)
        XCTAssertNil(p["adapt_job"])
        let j = try json(FitsRequest(adaptJob: "job-1"))
        XCTAssertEqual(j["adapt_job"] as? String, "job-1"); XCTAssertNil(j["path"])
    }

    func testAnOlderHubHidesTheLineAndARefusalKeepsTheHubsWords() throws {
        XCTAssertThrowsError(try HTTPHubClient.fitsResult(status: 404, data: Data("{}".utf8))) { XCTAssertEqual($0 as? HubError, .notFound) }
        XCTAssertThrowsError(try HTTPHubClient.fitsResult(status: 422, data: Data(#"{"reason":"This file has several plates.","fix":"Pick one."}"#.utf8))) {
            XCTAssertEqual(($0 as? CopiesFailure)?.message, "This file has several plates. Pick one.")
        }
    }

    // MARK: 2. the call goes through the protocol, and the line shows what the hub said

    func testTheCallReachesTheMockThroughTheProtocol() async throws {
        let hub: HubAPI = MockHub()
        let a = try await hub.copiesFit(FitsRequest(path: "/lib/macaroon.3mf"))
        XCTAssertEqual(a.headline, "Fits 36 on the SV08 Max \u{00B7} 9 on the Snapmaker U1 \u{00B7} 9 on the Bambu A1")
        let seen = await (hub as! MockHub).fitsCalls
        XCTAssertEqual(seen.count, 1)
    }

    func testTheHeadlineIsShownVerbatimAndAskedOncePerFile() async throws {
        let hub = MockHub()
        let m = FitsModel(); m.hubProvider = { hub }
        let source = ModelSource.hubPath("/lib/macaroon.3mf", name: "macaroon.3mf")
        await m.load(source: source, printerIds: ["u1", "sv08-max", "a1"], version: nil)
        XCTAssertEqual(m.answer?.headline, "Fits 36 on the SV08 Max \u{00B7} 9 on the Snapmaker U1 \u{00B7} 9 on the Bambu A1")
        // A second model object for the same file, the same printers in another order: the session's answer, no second question.
        let again = FitsModel(); again.hubProvider = { hub }
        await again.load(source: source, printerIds: ["a1", "sv08-max", "u1"], version: nil)
        let first = await hub.fitsCalls
        XCTAssertEqual(first.count, 1)
        // The file changed (a new version) or another printer set is a new question.
        await again.load(source: source, printerIds: ["a1", "sv08-max", "u1"], version: "v2")
        await again.load(source: source, printerIds: ["u1"], version: "v2")
        let snap_fitsCalls = await hub.fitsCalls
        XCTAssertEqual(snap_fitsCalls.count, 3)
        XCTAssertEqual(snap_fitsCalls.last?.printers, ["u1"])
    }

    func testAnOlderHubAndAPhoneOnlyFileShowNothing() async throws {
        let old = MockHub(); await old.setCopiesUnavailable(true)
        let m = FitsModel(); m.hubProvider = { old }
        await m.load(source: .hubPath("/a.3mf", name: "a.3mf"), printerIds: ["u1"], version: nil)
        XCTAssertEqual(m.phase, .hidden); XCTAssertFalse(FitsLogic.shows(m.answer))
        let hub = MockHub()
        let n = FitsModel(); n.hubProvider = { hub }
        await n.load(source: .localFile(URL(fileURLWithPath: "/tmp/a.3mf")), printerIds: ["u1"], version: nil)
        let snap_fitsCalls = await hub.fitsCalls
        XCTAssertEqual(n.phase, .hidden); XCTAssertTrue(snap_fitsCalls.isEmpty, "a file only on the phone is never sent to the hub")
        let g = FitsModel(); g.hubProvider = { hub }
        await g.load(source: .hubPath("/a.gcode", name: "a.gcode"), printerIds: ["u1"], version: nil)
        XCTAssertEqual(g.phase, .hidden)
    }

    func testAPreparedJobIsAskedByItsJobId() async throws {
        let hub = MockHub()
        let m = FitsModel(); m.hubProvider = { hub }
        await m.load(source: .adaptJob("job-7", name: "x"), printerIds: ["u1", "a1"], version: nil)
        let snap_fitsCalls = await hub.fitsCalls
        XCTAssertEqual(snap_fitsCalls.first?.adaptJob, "job-7"); XCTAssertNil(snap_fitsCalls.first?.path)
        XCTAssertEqual(m.answer?.printers.map(\.printerId), ["u1"], "a prepared file is answered for its one printer")
    }

    func testEveryPlateUnknownShowsNothingAtAll() {
        let a = FitsAnswer(headline: "I do not know the size of any printer's bed, so I cannot say how many fit.",
                           printers: [FitsPrinter(printerId: "p", name: "P", fits: 0, bed: nil, reason: "unknown")])
        XCTAssertFalse(FitsLogic.shows(a))
        XCTAssertFalse(FitsLogic.shows(nil))
    }

    // MARK: 3. the drawing

    func testTheNumbersFollowTheLayoutOrderNotTheirPosition() {
        // The hub lists front row first, left to right. Numbers are the position in THAT list, whatever the coordinates say.
        func copy(_ x: Double, _ y: Double) -> FitsPlacement {
            FitsPlacement(angle: 0, x: x, y: y, polygon: [[x - 5, y - 5], [x + 5, y - 5], [x + 5, y + 5], [x - 5, y + 5]])
        }
        let layout = [copy(20, 10), copy(50, 10), copy(20, 40), copy(50, 40)]
        let labels = PlateGeometry.labels(layout)
        XCTAssertEqual(labels.map(\.number), [1, 2, 3, 4])
        XCTAssertEqual(labels.map { $0.centre[0] }, [20, 50, 20, 50])
        XCTAssertEqual(labels.map { $0.centre[1] }, [10, 10, 40, 40])
    }

    func testTheFrontOfTheBedIsAtTheBottomOfTheDrawing() throws {
        let bed = FitsBed(polygon: [[0, 0], [200, 0], [200, 100], [0, 100]], sizeMm: [200, 100])
        let g = try XCTUnwrap(PlateGeometry(bed: bed))
        let size = CGSize(width: 400, height: 200)
        XCTAssertEqual(g.aspect, 2)
        XCTAssertEqual(g.point([0, 0], drawn: size), CGPoint(x: 0, y: 200), "y = 0 is the front, drawn at the bottom")
        XCTAssertEqual(g.point([200, 100], drawn: size), CGPoint(x: 400, y: 0))
    }

    /// MUTANT: delete the `plate(bed)` call (or the section) in `FitsPrinterSection.body` -> red.
    func testThePreviewSectionRendersWithItsNumbersAndKeepOut() async throws {
        if let h = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW), let f = dlsym(h, "_AXSSetAutomationEnabled") {
            unsafeBitCast(f, to: (@convention(c) (Bool) -> Void).self)(true)     // SwiftUI builds its nodes only then, as under VoiceOver
        }
        let a = try HubCoding.decode(FitsAnswer.self, from: Data(Self.full.utf8))
        let host = UIHostingController(rootView: FitsSheet(answer: a, source: .hubPath("/m.3mf", name: "m.3mf"), hubProvider: { nil }, onPrepared: { _ in })
            .environmentObject(AppModel(settings: HubSettings(), arguments: ["--mockhub"], pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                                        identityStore: MemoryRelayIdentityStore(), watchRoutes: false)))
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(x: 0, y: 0, width: 390, height: 2000)     // tall enough that the first section is on screen
        window.rootViewController = host; window.makeKeyAndVisible()
        defer { window.isHidden = true }
        // Found the way VoiceOver finds them: SwiftUI identifiers live on accessibility nodes, not on UIViews.
        // SwiftUI's own nodes answer `accessibilityIdentifier` without declaring the protocol, so ask by selector.
        func ident(_ n: NSObject) -> String? {
            if let i = (n as? UIAccessibilityIdentification)?.accessibilityIdentifier { return i }
            return n.responds(to: NSSelectorFromString("accessibilityIdentifier")) ? n.value(forKey: "accessibilityIdentifier") as? String : nil
        }
        func nodes() -> [NSObject] {
            var out: [NSObject] = []
            func walk(_ o: AnyObject, _ depth: Int) {
                guard depth < 28 else { return }
                if let n = o as? NSObject { out.append(n) }
                if let v = o as? UIView { for s in v.subviews { walk(s, depth + 1) } }
                for e in ((o as? NSObject)?.accessibilityElements ?? []) { if let e = e as AnyObject? { walk(e, depth + 1) } }
                if let n = o as? NSObject, n.accessibilityElements == nil {
                    let c = n.accessibilityElementCount()
                    if c != NSNotFound { for i in 0..<max(0, c) { if let e = n.accessibilityElement(at: i) { walk(e as AnyObject, depth + 1) } } }
                }
            }
            walk(host.view, 0)
            return out
        }
        func node(_ id: String) async -> NSObject? {
            let deadline = Date().addingTimeInterval(6)
            repeat {
                host.view.layoutIfNeeded()
                if let n = nodes().first(where: { ident($0) == id }) { return n }
                try? await Task.sleep(for: .milliseconds(120))
            } while Date() < deadline
            print("FITS-DIAG looking for \(id); on screen:", nodes().compactMap { ident($0) }.filter { !$0.isEmpty })
            return nil
        }
        let section = await node("fitsSection-sv08-max")
        XCTAssertNotNil(section, "the SV08 Max has its own section")
        let plate = await node("fitsPlate-sv08-max")
        XCTAssertEqual(plate?.accessibilityLabel, "The plate with 2 copies, numbered in order from the front left.",
                       "the preview is drawn with every copy of the layout, numbered")
        let kept = await node("fitsKeptClear-sv08-max")
        XCTAssertNotNil(kept, "the kept-clear area is listed under the plate")
    }

    // MARK: 4. Prepare N

    func testPrepareAsksForTheChosenCountAndPrinterAndGivesTheReturnedFile() async throws {
        let hub = MockHub()
        let made = try await FitsPreparer.prepare(source: .hubPath("/lib/macaroon.3mf", name: "macaroon.3mf"), printerId: "u1", count: 7, hub: hub)
        let snap_copiesCalls = await hub.copiesCalls
        XCTAssertEqual(snap_copiesCalls.count, 1)
        XCTAssertEqual(snap_copiesCalls[0].count, 7); XCTAssertEqual(snap_copiesCalls[0].printer, "u1")
        XCTAssertEqual(snap_copiesCalls[0].path, "/lib/macaroon.3mf"); XCTAssertNil(snap_copiesCalls[0].fill); XCTAssertNil(snap_copiesCalls[0].adaptJob)
        XCTAssertEqual(made.path, "/lib/macaroon.3mf#copies=7")
        let flow = try XCTUnwrap(FitsPreparer.flow(for: made, hubProvider: { hub }))
        XCTAssertEqual(flow.path, "/lib/macaroon.3mf#copies=7", "the Make flow opens THE NEW FILE, not the original")
        let snap_preparedSliceCalls = await hub.preparedSliceCalls
        XCTAssertTrue(snap_preparedSliceCalls.isEmpty, "nothing is sliced")
        XCTAssertEqual(CopiesPlates.entry(for: made.path!)?.count, 7)
        XCTAssertEqual(CopiesPlates.entry(for: made.path!)?.original, "/lib/macaroon.3mf")
    }

    func testPrepareOnAPreparedJobUsesTheJobForm() async throws {
        let hub = MockHub()
        let made = try await FitsPreparer.prepare(source: .adaptJob("job-3", name: "x"), printerId: "u1", count: 4, hub: hub)
        let snap_copiesCalls = await hub.copiesCalls
        XCTAssertEqual(snap_copiesCalls.first?.adaptJob, "job-3"); XCTAssertNil(snap_copiesCalls.first?.path); XCTAssertNil(snap_copiesCalls.first?.printer)
        XCTAssertEqual(made.adaptJob, "job-3"); XCTAssertNil(made.path)
    }

    func testPrepareShowsTheHubsRefusalInItsWords() async {
        let hub = MockHub()
        do {
            _ = try await FitsPreparer.prepare(source: .hubPath("/m.3mf", name: "m"), printerId: "u1", count: 40, hub: hub)
            XCTFail("the mock refuses 40 on the U1")
        } catch let f as FitsPreparer.Failure {
            XCTAssertTrue(f.message.hasPrefix("Only 9 of the 40 copies fit"), f.message)
        } catch { XCTFail("\(error)") }
        let snap_preparedSliceCalls = await hub.preparedSliceCalls
        XCTAssertTrue(snap_preparedSliceCalls.isEmpty)
    }

    func testTheCountControlRunsFromOneToWhatFitsAndStartsFull() throws {
        let a = try HubCoding.decode(FitsAnswer.self, from: Data(Self.full.utf8))
        XCTAssertEqual(FitsLogic.range(a.printers[0]), 1...2)
        XCTAssertEqual(FitsLogic.clamp(50, a.printers[0]), 2); XCTAssertEqual(FitsLogic.clamp(0, a.printers[0]), 1)
        XCTAssertNil(FitsLogic.range(FitsPrinter(printerId: "x", name: "X", fits: 0)))
        XCTAssertEqual(FitsLogic.prepareTitle(count: 9, printer: a.printers[1]), "Prepare 9 for the Snapmaker U1")
    }

    func testTheEstimateLineScalesWithTheCountAndSaysWhereItCameFrom() throws {
        let a = try HubCoding.decode(FitsAnswer.self, from: Data(Self.full.utf8))
        var u1 = a.printers[1]; u1.bed = FitsBed(polygon: [[0, 0], [1, 0], [1, 1]], sizeMm: [1, 1])
        XCTAssertEqual(FitsLogic.estimateLine(u1, count: 9), "About 52 h \u{00B7} 730 g. From your 9-copy print of this model on the Snapmaker U1.")
        XCTAssertEqual(FitsLogic.estimateLine(u1, count: 4), "About 23 h \u{00B7} 324 g. From your 9-copy print of this model on the Snapmaker U1.")
        XCTAssertNil(FitsLogic.estimateLine(a.printers[0], count: 1), "no evidence, no figure")
        let note = FitsAnswer(headline: "h", printers: [], estimateNote: "The time and weight come with Prepare.")
        XCTAssertEqual(FitsLogic.noEstimateLine(a.printers[0], answer: note), "The time and weight come with Prepare.")
    }

    // MARK: 5. a sliced plate that is too long

    func testTheLongPlateSuggestionIsTheLargestCountUnderADayAndAReel() {
        // 9 copies, 52 h and 730 g: 5.78 h each. 4 copies is 23.1 h, 5 is 28.9 h.
        let l = FitsLogic.longPlate(copies: 9, seconds: 187_200, grams: 730)
        XCTAssertEqual(l?.suggested, 4)
        XCTAssertEqual(l?.sentence, "This plate is about 52 h / 730 g.")
        XCTAssertEqual(l?.buttonTitle, "Use 4 copies")
        // Weight decides: 12 copies, 20 h, 1200 g -> 100 g each -> 9 copies is 900 g, 10 is 1000 g.
        XCTAssertEqual(FitsLogic.longPlate(copies: 12, seconds: 72_000, grams: 1200)?.suggested, 9)
        // Exactly at the limits is not over.
        XCTAssertNil(FitsLogic.longPlate(copies: 4, seconds: 86_400, grams: 960))
        XCTAssertEqual(FitsLogic.longPlate(copies: 4, seconds: 86_401, grams: 100)?.suggested, 3)
    }

    func testTheLongPlateEdgeCases() {
        XCTAssertNil(FitsLogic.longPlate(copies: nil, seconds: 999_999, grams: 5000), "the count is not known, so nothing")
        XCTAssertNil(FitsLogic.longPlate(copies: 1, seconds: 999_999, grams: 5000), "one copy has nothing to take off")
        XCTAssertNil(FitsLogic.longPlate(copies: 9, seconds: nil, grams: nil), "unknown time and weight")
        XCTAssertEqual(FitsLogic.longPlate(copies: 9, seconds: nil, grams: 1800)?.suggested, 4, "weight alone decides: 200 g each")
        XCTAssertEqual(FitsLogic.longPlate(copies: 9, seconds: nil, grams: 1800)?.sentence, "This plate is about 1800 g.")
        XCTAssertEqual(FitsLogic.longPlate(copies: 9, seconds: 180_000, grams: nil)?.suggested, 4, "time alone decides")
        XCTAssertEqual(FitsLogic.longPlate(copies: 2, seconds: 200_000, grams: nil)?.suggested, 1, "never below one")
        XCTAssertNil(FitsLogic.longPlate(copies: 9, seconds: 0, grams: 0))
    }

    func testUseMCopiesAsksAgainFromTheOriginalAndSlicesNothing() async throws {
        let hub = MockHub()
        CopiesPlates.record(plate: "/lib/d#copies=9", original: "/lib/d.3mf", count: 9, printerId: "u1")
        let flow = SliceFlowModel(path: "/lib/d#copies=9", name: "d", hubProvider: { hub }, printersProvider: { [] })
        XCTAssertEqual(flow.modelPath, "/lib/d#copies=9")
        await flow.useCopies(4)
        let snap_copiesCalls = await hub.copiesCalls
        XCTAssertEqual(snap_copiesCalls.count, 1)
        XCTAssertEqual(snap_copiesCalls[0].path, "/lib/d.3mf", "asked from the ORIGINAL, never from the plate")
        XCTAssertEqual(snap_copiesCalls[0].count, 4); XCTAssertEqual(snap_copiesCalls[0].printer, "u1")
        XCTAssertEqual(flow.modelPath, "/lib/d.3mf#copies=4")
        XCTAssertEqual(flow.stage, .setup)
        XCTAssertEqual(flow.copiesNote, "Now 4 copies on the plate. Nothing is sliced yet: slice again when you're ready.")
        let snap_preparedSliceCalls = await hub.preparedSliceCalls
        XCTAssertTrue(snap_preparedSliceCalls.isEmpty)
        XCTAssertEqual(CopiesPlates.entry(for: flow.modelPath)?.count, 4)
    }

    func testAFileWhoseCopyCountIsUnknownGetsNoOffer() {
        let flow = SliceFlowModel(path: "/lib/other.3mf", name: "o", hubProvider: { nil }, printersProvider: { [] })
        XCTAssertNil(flow.longPlate)
    }

    // MARK: 6. the viewer

    func testTheViewerShowsTheFitsLineOnlyForAFileTheHubCanRead() {
        XCTAssertTrue(FitsLogic.supports(.hubPath("/a.3mf", name: "a")))
        XCTAssertTrue(FitsLogic.supports(.hubPath("/a.STL", name: "a")))
        XCTAssertTrue(FitsLogic.supports(.adaptJob("j", name: "a")))
        XCTAssertFalse(FitsLogic.supports(.hubPath("/a.gcode", name: "a")))
        XCTAssertFalse(FitsLogic.supports(.localFile(URL(fileURLWithPath: "/tmp/a.3mf"))))
    }
}

// MARK: - Fits for a model that is not in the Library: counts, no "Prepare N"

@MainActor
final class FitsAllowsPrepareTests: XCTestCase {
    override func setUp() { FitsModel.forgetAll() }

    private static let answer = #"""
    {"ok":true,"headline":"Fits 2 on the SV08 Max","printers":[
      {"printer_id":"sv08-max","name":"SV08 Max","fits":2,"gap_mm":6,"edge_margin_mm":8,"kept_clear":[],
       "layout":[{"angle":0,"x":20,"y":20,"polygon":[[10,10],[30,10],[30,30],[10,30]]}],
       "bed":{"polygon":[[0,0],[100,0],[100,100],[0,100]],"size_mm":[100,100],"kept_clear":[]},
       "estimate":null,"long":false,"why_long":"","suggest":null,"reason":null}]}
    """#

    private func ids(allowsPrepare: Bool?) async throws -> Set<String> {
        let a = try HubCoding.decode(FitsAnswer.self, from: Data(Self.answer.utf8))
        let app = AppModel(settings: HubSettings(), arguments: ["--mockhub"], pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                           identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
        let source = ModelSource.hubPath("/m.3mf", name: "m.3mf")
        // nil: the argument is OMITTED, which is how every existing caller builds it.
        let sheet = allowsPrepare.map { FitsSheet(answer: a, source: source, allowsPrepare: $0, hubProvider: { nil }, onPrepared: { _ in }) }
            ?? FitsSheet(answer: a, source: source, hubProvider: { nil }, onPrepared: { _ in })
        return HostedUI.ids(await HostedUI.identifiers(in: sheet.environmentObject(app), size: CGSize(width: 390, height: 2400), wait: 1.5))
    }

    /// MUTATION: make `offersPrepare` ignore `allowsPrepare`.
    func testThePureRule() throws {
        let a = try HubCoding.decode(FitsAnswer.self, from: Data(Self.answer.utf8))
        let p = a.printers[0]
        XCTAssertTrue(FitsLogic.offersPrepare(allowsPrepare: true, printer: p))
        XCTAssertFalse(FitsLogic.offersPrepare(allowsPrepare: false, printer: p))
    }

    /// MUTATION: in `FitsPrinterSection.controls`, draw the button whatever `allowsPrepare` says -> the second assertion goes red.
    /// MUTATION: drop the `if !allowsPrepare` note in `FitsSheet` -> the first goes red.
    func testNoPrepareButtonAndAMutedLineWhenTheModelIsNotInTheLibrary() async throws {
        let off = try await ids(allowsPrepare: false)
        XCTAssertTrue(off.contains("fitsCount-sv08-max"), "the count is still shown. Drawn: \(off.sorted())")
        XCTAssertTrue(off.contains("fitsUsePrintThis"), "the sheet says where to prepare copies")
        XCTAssertFalse(off.contains("fitsPrepare-sv08-max"), "no Prepare N for a model that is not in the Library")
    }

    /// Existing callers are unchanged. MUTATION: default `allowsPrepare` to false.
    func testTheDefaultStillOffersPrepare() async throws {
        let on = try await ids(allowsPrepare: nil)
        XCTAssertTrue(on.contains("fitsPrepare-sv08-max"), "Drawn: \(on.sorted())")
        XCTAssertFalse(on.contains("fitsUsePrintThis"))
        // The default of the summary view itself.
        let v = FitsSummaryView(path: "/a.3mf")
        XCTAssertTrue(v.allowsPrepare)
        XCTAssertTrue(FitsSummaryView(source: .hubPath("/a.3mf", name: "a.3mf")).allowsPrepare)
        XCTAssertFalse(FitsSummaryView(path: "/a.3mf", allowsPrepare: false).allowsPrepare)
    }
}
