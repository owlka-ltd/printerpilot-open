import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// Four things are pinned, because four different things could be wrong:
///   1. the WIRE: what is sent (one of count / fill, snake case) and what a refusal looks like when it comes back;
///   2. the RULES: what the control does with an answer, a refusal, an older hub, a second ask (never multiplied);
///   3. the SCREEN: that the control is on the viewer and that tapping it really redraws the plate (a real view in a real
///      window, driven through its accessibility elements, not a method call into the model);
///   4. the SPEC: nothing here slices. The mock records every slice, and the count stays zero.
@MainActor
final class CopiesTests: XCTestCase {
    private func app() -> AppModel {
        AppModel(settings: HubSettings(), arguments: ["--mockhub"], pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                 identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
    }

    private func model(_ source: ModelSource, hub: MockHub, printer: String? = "u1") -> CopiesModel {
        let m = CopiesModel(source: source)
        m.hubProvider = { hub }
        m.printerProvider = { printer }
        m.debounce = .milliseconds(1)
        return m
    }

    private static let job = ModelSource.adaptJob("job-1", name: "Macaroon")
    private static let file = ModelSource.hubPath("/lib/Macaroon.3mf", name: "Macaroon.3mf")

    // MARK: 1. the wire

    func testARequestSendsExactlyOneOfCountAndFillInSnakeCase() throws {
        func json(_ r: CopiesRequest) throws -> [String: Any] {
            try JSONSerialization.jsonObject(with: HubCoding.makeEncoder().encode(r)) as! [String: Any]
        }
        let n = try json(CopiesRequest(adaptJob: "j1", count: 6))
        XCTAssertEqual(n["adapt_job"] as? String, "j1"); XCTAssertEqual(n["count"] as? Int, 6)
        XCTAssertNil(n["fill"], "the hub refuses a request that says both"); XCTAssertNil(n["path"])
        let f = try json(CopiesRequest(path: "/a.3mf", printer: "u1", fill: true))
        XCTAssertEqual(f["fill"] as? Bool, true); XCTAssertNil(f["count"]); XCTAssertEqual(f["printer"] as? String, "u1")
    }

    func testTheHubsAnswerAndItsRefusalDecode() throws {
        let ok = Data(#"{"ok":true,"path":"/x/d-copies.3mf","placed":9,"max_fit":9,"set_size_mm":[74.9,74.6],"gap_mm":8.0,"edge_margin_mm":3.0,"kept_clear":[],"objects_per_copy":1,"bed_mm":[270.0,270.0],"headline":"Filled the plate: 9 copies fit on the U1's 270 x 270 mm bed.","filled":true,"requested":null}"#.utf8)
        let r = try HubCoding.decode(CopiesResult.self, from: try HTTPHubClient.copiesResult(status: 200, data: ok))
        XCTAssertEqual(r.placed, 9); XCTAssertEqual(r.maxFit, 9); XCTAssertEqual(r.path, "/x/d-copies.3mf"); XCTAssertEqual(r.bedMm, [270, 270])
        let no = Data(#"{"reason":"Only 9 of the 12 copies fit on the U1's 270 x 270 mm bed.","fix":"Ask for 9 or fewer, or use fill the plate.","max_fit":9}"#.utf8)
        XCTAssertThrowsError(try HTTPHubClient.copiesResult(status: 422, data: no)) { e in
            let f = e as? CopiesFailure
            XCTAssertEqual(f?.maxFit, 9); XCTAssertTrue(f?.reason.hasPrefix("Only 9 of the 12") == true)
            XCTAssertEqual(f?.message, "Only 9 of the 12 copies fit on the U1's 270 x 270 mm bed. Ask for 9 or fewer, or use fill the plate.")
        }
        XCTAssertThrowsError(try HTTPHubClient.copiesResult(status: 404, data: Data("{}".utf8))) { XCTAssertEqual($0 as? HubError, .notFound) }
    }

    /// The broken-model page read "(PrinterPilot.CopiesFailure error 1.)": it shows an error by its description.
    /// MUTATION: make `CopiesFailure` a plain `Error` again.
    func testARefusalShownByItsDescriptionIsTheHubsSentence() {
        let e: Error = CopiesFailure(status: 422, reason: "This model could not be read.", fix: "Try another file.")
        XCTAssertEqual(HubStore.describe(e), "This model could not be read. Try another file.")
        let silent: Error = CopiesFailure(status: 500, reason: "", fix: "")
        XCTAssertFalse(HubStore.describe(silent).contains("CopiesFailure"), HubStore.describe(silent))
    }

    // MARK: 2. the rules

    func testWhichFilesCanBeCopied() {
        XCTAssertTrue(CopiesLogic.supports(Self.job))
        XCTAssertTrue(CopiesLogic.supports(Self.file))
        XCTAssertTrue(CopiesLogic.supports(.hubPath("/a/b.STL", name: "b")))
        XCTAssertFalse(CopiesLogic.supports(.hubPath("/a/b.gcode", name: "b")), "G-code holds no model to multiply")
        XCTAssertFalse(CopiesLogic.supports(.localFile(URL(fileURLWithPath: "/tmp/part.step"))))
        XCTAssertEqual(CopiesLogic.label(1), "1 copy"); XCTAssertEqual(CopiesLogic.label(9), "9 copies")
        XCTAssertNil(CopiesLogic.offer(maxFit: 0, current: 1), "nothing fits: there is nothing to offer")
        XCTAssertNil(CopiesLogic.offer(maxFit: 4, current: 4)); XCTAssertEqual(CopiesLogic.offer(maxFit: 9, current: 1), 9)
    }

    func testCopiesOnAPreparedFileAskTheJobAndRedrawTheSameFile() async {
        let hub = MockHub(ticking: false); let m = model(Self.job, hub: hub)
        await m.ask(count: 6, fill: false)
        let calls = await hub.copiesCalls
        XCTAssertEqual(calls, [CopiesRequest(adaptJob: "job-1", count: 6)], "a job is named by its id, with no path and no printer")
        XCTAssertEqual(m.placed, 6); XCTAssertEqual(m.wanted, 6); XCTAssertEqual(m.revision, 1)
        XCTAssertEqual(m.effective, Self.job, "the job keeps its id: the hub swaps the file it will slice")
        XCTAssertEqual(m.phase, .idle); XCTAssertNotNil(m.note)
    }

    func testFillThePlateAsksForFillAndShowsHowManyFit() async {
        let hub = MockHub(ticking: false); let m = model(Self.job, hub: hub)
        await m.ask(count: nil, fill: true)
        let calls = await hub.copiesCalls
        XCTAssertEqual(calls, [CopiesRequest(adaptJob: "job-1", fill: true)])
        XCTAssertEqual(m.placed, 9, "the demo U1 holds nine"); XCTAssertEqual(m.wanted, 9, "the stepper moves to what fit")
        XCTAssertTrue(m.note?.hasPrefix("Filled the plate") == true)
    }

    func testTooManyIsRefusedInWordsOffersTheNumberThatFitsAndChangesNothing() async {
        let hub = MockHub(ticking: false); let m = model(Self.job, hub: hub)
        await m.ask(count: 4, fill: false)
        let rev = m.revision
        await m.ask(count: 12, fill: false)
        guard case .refused(let why, let fit) = m.phase else { return XCTFail("expected a refusal, got \(m.phase)") }
        XCTAssertTrue(why.hasPrefix("Only 9 of the 12 copies fit")); XCTAssertEqual(fit, 9)
        XCTAssertEqual(m.placed, 4, "the plate is still the four it was"); XCTAssertEqual(m.wanted, 4, "and so is the stepper")
        XCTAssertEqual(m.revision, rev, "a refusal must not redraw anything")
        XCTAssertEqual(m.offerCount, 9)
        m.useOffer()
        try? await Task.sleep(for: .milliseconds(150))
        XCTAssertEqual(m.placed, 9); XCTAssertEqual(m.phase, .idle)
    }

    func testAFileOnTheMacGetsANewPlateForTheChosenPrinterAndAskingAgainStartsFromTheOriginal() async {
        let hub = MockHub(ticking: false); let m = model(Self.file, hub: hub, printer: "u1")
        await m.ask(count: 6, fill: false)
        XCTAssertEqual(m.effective, .hubPath("/lib/Macaroon.3mf#copies=6", name: "Macaroon.3mf"), "the tools now open the plate with the copies on it")
        await m.ask(count: 4, fill: false)
        let calls = await hub.copiesCalls
        XCTAssertEqual(calls.map(\.path), ["/lib/Macaroon.3mf", "/lib/Macaroon.3mf"], "the second ask is from the original, not from the six")
        XCTAssertEqual(calls.map(\.printer), ["u1", "u1"])
        let before = calls.count
        await m.ask(count: 1, fill: false)
        let after = await hub.copiesCalls.count
        XCTAssertEqual(after, before, "one copy is the original: nothing to ask")
        XCTAssertEqual(m.effective, Self.file); XCTAssertEqual(m.placed, 1)
    }

    func testAnUnknownPrinterIsAskedForNotGuessed() async {
        let hub = MockHub(ticking: false); let m = model(Self.file, hub: hub, printer: nil)
        await m.ask(count: 3, fill: false)
        guard case .failed(let words) = m.phase else { return XCTFail("\(m.phase)") }
        XCTAssertTrue(words.contains("Choose which printer"))
        let n = await hub.copiesCalls.count
        XCTAssertEqual(n, 0)
    }

    func testAnOlderHubHidesTheControlInsteadOfShowingAnError() async {
        let hub = MockHub(ticking: false); await MainActor.run {}
        let m = model(Self.job, hub: hub)
        await hubSet(hub, unavailable: true)
        XCTAssertTrue(m.isAvailable)
        await m.ask(count: 3, fill: false)
        XCTAssertFalse(m.isAvailable); XCTAssertEqual(m.phase, .idle)
    }

    private func hubSet(_ hub: MockHub, unavailable: Bool) async { await hub.setCopiesUnavailable(unavailable) }

    func testAPlateLaidOutForOnePrinterIsLaidOutAgainWhenAnotherIsChosen() async {
        let hub = MockHub(ticking: false); let m = model(Self.file, hub: hub, printer: "u1")
        await m.ask(count: nil, fill: true)
        XCTAssertEqual(m.placed, 9)
        m.printerProvider = { "sv08-max" }
        m.printerChanged()
        try? await Task.sleep(for: .milliseconds(200))
        XCTAssertEqual(m.placed, 30, "filled again for the bigger bed")
        let last = await hub.copiesCalls.last
        XCTAssertEqual(last?.fill, true); XCTAssertEqual(last?.printer, "sv08-max")
    }

    func testAPreparedFilesSettingsFollowItsPlateToItsNewPath() async {
        PreparedSeeds.reset()
        var r = AdaptResult(); r.status = "prepared"; r.ok = true; r.adaptedPath = "/adapted/d.3mf"; r.printerId = "u1"
        r.sliceSetup = AdaptSliceSetup(vendor: "Snapmaker", machine: "m", process: "p", filament: ["f"], overrides: [], arrange: false)
        PreparedSeeds.register(r)
        XCTAssertNotNil(PreparedSeeds.seed(forPath: "/adapted/d.3mf"))
        PreparedSeeds.carry(from: "/adapted/d.3mf", to: "/adapted/d-copies-ab12.3mf")
        XCTAssertNotNil(PreparedSeeds.seed(forPath: "/adapted/d-copies-ab12.3mf"), "the settings open on the plate with copies exactly as on the prepared file")
        PreparedSeeds.carry(from: "/nope", to: "/x")
        XCTAssertNil(PreparedSeeds.seed(forPath: "/x"))
        PreparedSeeds.reset()
    }

    /// MUTANT: `viewerSource` returns `.hubPath` always -> copies on a prepared card would build a plate the slice never uses.
    func testThePreparedCardShowsTheJobSoCopiesChangeWhatItSlices() {
        XCTAssertEqual(AdaptPlanCard.viewerSource(prepared: true, jobId: "j9", path: "/a.3mf", name: "D"), .adaptJob("j9", name: "D"))
        XCTAssertEqual(AdaptPlanCard.viewerSource(prepared: false, jobId: "j9", path: "/a.3mf", name: "D"), .hubPath("/a.3mf", name: "D"),
                       "a finished slice is a file, not a preparation")
        XCTAssertEqual(AdaptPlanCard.viewerSource(prepared: true, jobId: nil, path: "/a.3mf", name: "D"), .hubPath("/a.3mf", name: "D"))
    }

    // MARK: 3. the screen

    private let size = CGSize(width: 390, height: 760)

    /// Every accessibility element under a view, found the way VoiceOver finds them.
    private func allElements(_ root: UIView) -> [NSObject] {
        var out: [NSObject] = []
        func walk(_ o: AnyObject, _ depth: Int) {
            guard depth < 24 else { return }
            if let n = o as? NSObject { out.append(n) }
            if let v = o as? UIView { for s in v.subviews { walk(s, depth + 1) } }
            for e in ((o as? NSObject)?.accessibilityElements ?? []) { if let e = e as AnyObject? { walk(e, depth + 1) } }
            if let n = o as? NSObject, n.accessibilityElements == nil {
                let c = n.accessibilityElementCount()
                if c != NSNotFound { for i in 0..<max(0, c) { if let e = n.accessibilityElement(at: i) { walk(e as AnyObject, depth + 1) } } }
            }
        }
        walk(root, 0)
        return out
    }

    /// Taps whichever matching node is the real control: SwiftUI exposes the same label on the button and on the text inside it.
    private func tap(_ id: String, in h: UIViewController) -> Bool {
        allElements(h.view).filter { ident($0) == id || $0.accessibilityLabel == id }
            .contains { $0.accessibilityActivate() }
    }

    private func ident(_ o: NSObject) -> String? { (o as? UIAccessibilityIdentification)?.accessibilityIdentifier }

    private func host<V: View>(_ content: V) -> (UIWindow, UIHostingController<V>) {
        if let h = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW), let f = dlsym(h, "_AXSSetAutomationEnabled") {
            unsafeBitCast(f, to: (@convention(c) (Bool) -> Void).self)(true)     // SwiftUI builds its nodes only then, as under VoiceOver
        }
        let h = UIHostingController(rootView: content)
        h.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let w = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        w.frame = CGRect(origin: .zero, size: size)
        w.rootViewController = h
        w.makeKeyAndVisible()
        return (w, h)
    }

    private func find(_ id: String, in h: UIViewController, wait: TimeInterval = 6) async -> NSObject? {
        let deadline = Date().addingTimeInterval(wait)
        repeat {
            h.view.layoutIfNeeded()
            if let e = allElements(h.view).first(where: { ident($0) == id || $0.accessibilityLabel == id }) { return e }
            try? await Task.sleep(for: .milliseconds(120))
        } while Date() < deadline
        let ids = allElements(h.view).compactMap { ident($0) }.filter { !$0.isEmpty }
        let img = UIGraphicsImageRenderer(size: size).image { _ in h.view.window?.drawHierarchy(in: CGRect(origin: .zero, size: size), afterScreenUpdates: true) }
        try? img.pngData()?.write(to: URL(fileURLWithPath: "/tmp/ppfp/shot-\(id).png"))
        print("COPIES-DIAG looking for \(id); identifiers on screen: \(ids)")
        return nil
    }

    private func viewer(_ a: AppModel, showsCopies: Bool = true) -> some View {
        NavigationStack {
            ModelViewer(source: .adaptJob("job-1", name: "Macaroon"), preferredPrinterId: "u1", showsCopies: showsCopies)
        }
        .environmentObject(a).environmentObject(a.store).environmentObject(a.queue)
    }

    /// MUTANT: set `showsCopies` default false / delete the `CopiesControl` line in `ModelViewer.scene`.
    func testTheViewerCarriesTheCopiesControlAndPrepareDoesNot() async {
        let a = app(); await a.store.refresh()
        let (w, h) = host(viewer(a))
        defer { w.isHidden = true }
        let stepper = await find("copiesStepper-Increment", in: h)
        let fill = await find("Fill the plate", in: h)
        XCTAssertNotNil(stepper, "the stepper is on the file view"); XCTAssertNotNil(fill, "so is Fill the plate")
        let (w2, h2) = host(viewer(a, showsCopies: false))
        defer { w2.isHidden = true }
        _ = await find("modelViewer", in: h2)
        XCTAssertNil(allElements(h2.view).first { ident($0) == "copiesStepper-Increment" }, "where the next step works on the original, it is not offered")
    }

    /// The real UIKit stepper SwiftUI puts on screen. Driven the way a finger does: its value moves and it sends its action.
    private func stepper(in h: UIViewController) -> UIStepper? {
        func walk(_ v: UIView) -> UIStepper? {
            if let s = v as? UIStepper { return s }
            for sub in v.subviews { if let s = walk(sub) { return s } }
            return nil
        }
        return walk(h.view)
    }

    private func shot(_ w: UIWindow) -> UIImage {
        UIGraphicsImageRenderer(size: size).image { _ in w.drawHierarchy(in: CGRect(origin: .zero, size: size), afterScreenUpdates: true) }
    }

    /// Pixels (in the given rows, in points) that differ between two renders.
    private func differing(_ a: UIImage, _ b: UIImage, rows: Range<Int>) -> Int {
        func raw(_ i: UIImage) -> (d: [UInt8], w: Int, h: Int) {
            let cg = i.cgImage!; let w = cg.width, h = cg.height
            var d = [UInt8](repeating: 0, count: w * h * 4)
            CGContext(data: &d, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4, space: CGColorSpaceCreateDeviceRGB(),
                      bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
            return (d, w, h)
        }
        let (x, y) = (raw(a), raw(b)); let sc = Int(a.scale); var n = 0
        for row in (rows.lowerBound * sc)..<min(rows.upperBound * sc, x.h) {
            for col in 0..<x.w {
                let i = (row * x.w + col) * 4
                if abs(Int(x.d[i]) - Int(y.d[i])) > 12 || abs(Int(x.d[i + 1]) - Int(y.d[i + 1])) > 12 || abs(Int(x.d[i + 2]) - Int(y.d[i + 2])) > 12 { n += 1 }
            }
        }
        return n
    }

    private func press(_ s: UIStepper, times: Int) {
        for _ in 0..<times { s.value += 1; s.sendActions(for: .valueChanged) }
    }

    /// The point of the screen: moving the stepper asks the hub, never slices, and the viewer draws the plate AGAIN with the
    /// hub's own sentence about it. (The "Fill the plate" button is only checked to be on screen: a SwiftUI button cannot be
    /// tapped from a unit test, and its model call is pinned in `testFillThePlateAsksForFillAndShowsHowManyFit`.)
    /// MUTANT: drop `copies.revision` from the `.task(id:)` in `ModelViewer` -> no second `previewModel` -> red.
    func testMovingTheStepperRedrawsThePlateAndSlicesNothing() async throws {
        let a = app(); await a.store.refresh()
        let hub = try XCTUnwrap(a.hub as? MockHub)
        let (w, h) = host(viewer(a))
        defer { w.isHidden = true }
        _ = await find("copiesStepper-Increment", in: h)
        let s = try XCTUnwrap(stepper(in: h), "SwiftUI's Stepper is a UIStepper on screen")
        let drawnBefore = await hub.previewRequests.count
        XCTAssertGreaterThanOrEqual(drawnBefore, 1)
        try? await Task.sleep(for: .milliseconds(1200))
        let before = shot(w)
        let live = try XCTUnwrap(stepper(in: h), "the stepper after the picture settled")
        _ = s
        press(live, times: 1)
        let deadline = Date().addingTimeInterval(8)
        while Date() < deadline, await hub.previewRequests.count <= drawnBefore { try? await Task.sleep(for: .milliseconds(100)) }
        let asked = await hub.copiesCalls
        XCTAssertEqual(asked, [CopiesRequest(adaptJob: "job-1", count: 2)])
        let reqs = await hub.previewRequests
        XCTAssertGreaterThan(reqs.count, drawnBefore, "the plate was drawn again after the copies were laid out")
        XCTAssertEqual(reqs.last, PreviewModelRequest(path: nil, adaptJob: "job-1"))
        try? await Task.sleep(for: .milliseconds(1500))
        let after = shot(w)
        try? after.pngData()?.write(to: URL(fileURLWithPath: "/tmp/ppfp/shot-after.png"))
        XCTAssertGreaterThan(differing(before, after, rows: 300..<620), 2500, "a second copy is drawn on the plate: the picture changed")
        let sliced = await hub.preparedSliceCalls
        XCTAssertTrue(sliced.isEmpty, "asking for copies must never slice")
        let drawnNow = try await hub.previewModel(path: nil, adaptJob: "job-1")
        XCTAssertEqual(drawnNow.parts.count, 2 * DemoModel.lighthouse().parts.count, "what the viewer is given now holds both copies")
    }

    func testTheDemoPlateHoldsEveryCopyAndGrowsItsBounds() {
        let one = DemoModel.lighthouse(), four = DemoModel.tiled(one, copies: 4)
        XCTAssertEqual(four.parts.count, 4 * one.parts.count)
        XCTAssertEqual(four.triangleCount, 4 * one.triangleCount)
        XCTAssertGreaterThan(four.bounds!.max[0], one.bounds!.max[0] + 70)
        XCTAssertGreaterThan(four.bounds!.max[1], one.bounds!.max[1] + 70)
    }

    /// A run of taps on "+" is ONE question about the final number, not one per tap.
    /// MUTANT: remove the `Task.sleep` in `setWanted` -> three questions -> red.
    func testThreeTapsOnPlusAreOneQuestionForTheFinalNumber() async throws {
        let a = app(); await a.store.refresh()
        let hub = try XCTUnwrap(a.hub as? MockHub)
        let (w, h) = host(viewer(a))
        defer { w.isHidden = true }
        _ = await find("copiesStepper-Increment", in: h)
        let s = try XCTUnwrap(stepper(in: h))
        for _ in 0..<3 { press(s, times: 1); try? await Task.sleep(for: .milliseconds(120)) }   // a real run of taps, not one instant
        let deadline = Date().addingTimeInterval(8)
        while Date() < deadline, await hub.copiesCalls.isEmpty { try? await Task.sleep(for: .milliseconds(100)) }
        try? await Task.sleep(for: .milliseconds(900))
        let calls = await hub.copiesCalls
        XCTAssertEqual(calls, [CopiesRequest(adaptJob: "job-1", count: 4)], "1 + 3 taps = 4, asked once")
    }

    // MARK: 5. 3D from a PRINT always shows that print

    private func printSheet(_ a: AppModel, probe: @escaping @MainActor (String, CGRect) -> Void) -> some View {
        PrintRenderSheet(request: PrintRenderRequest(printerId: "sv08", file: MockHub.linkedDragonFile),
                         hubProvider: { [weak a] in a?.hub })
            .environmentObject(a).environmentObject(a.store).environmentObject(a.queue).environmentObject(a.arrivals)
            .environment(\.uiProbe, probe)
    }

    private func waitFor(_ ok: @escaping () -> Bool, _ seconds: TimeInterval) async -> Bool {
        let deadline = Date().addingTimeInterval(seconds)
        while Date() < deadline { if ok() { return true }; try? await Task.sleep(for: .milliseconds(150)) }
        return ok()
    }

    /// MUTANT: drop `plate: request.plateRef` from the "See it in 3D" button in PrintRenderSheet (the open then draws ONE dragon
    /// with the copies editor), or drop the `!isPrintView` from `copiesOffered`.
    func testSee3DFromAPrintShowsAllSixteenCopiesEveryTimeAndNeverTheCopiesEditor() async {
        let a = app(); await a.store.refresh()
        var seen = Set<String>()
        let (w, h) = host(printSheet(a) { id, f in if f.width > 0 { seen.insert(id) } })
        defer { w.isHidden = true }
        for open in 1...3 {
            seen = []
            _ = await find("See it in 3D", in: h)
            XCTAssertTrue(tap("See it in 3D", in: h), "open \(open): tapped")
            let got = await waitFor({ seen.contains("viewerPlateCopies-16-skipped-4") }, 20)
            XCTAssertTrue(got, "open \(open): 16 copies, 4 skipped, not one model. Probed: \(seen.sorted())")
            XCTAssertFalse(seen.contains("viewerCopiesEditor"), "open \(open): a print has no copies editor")
            let up = h.presentedViewController
            XCTAssertNotNil(up, "open \(open): the viewer is a sheet")
            await up?.dismiss(animated: false)
            try? await Task.sleep(for: .milliseconds(1200))
            XCTAssertNil(h.presentedViewController, "open \(open): closed")
        }
    }

    /// MUTANT: remove the retry loop in `ModelViewerModel.loadLayout` (one dropped request then leaves ONE model).
    func testADroppedPlateAnswerIsAskedAgainSoTheCopiesStillComeBack() async {
        let hub = MockHub(); await hub.failNextPlateLayouts(2)
        let vm = ModelViewerModel()
        await vm.loadLayout(PlateRef(printerId: "sv08", file: MockHub.linkedDragonFile), hub: hub, pauses: [1_000_000, 1_000_000, 1_000_000])
        XCTAssertEqual(vm.layout?.instances.count, 16)
        XCTAssertTrue(vm.layoutSettled)
        XCTAssertEqual(vm.layout?.skippedCount, 4)
    }

    func testAPlateThatNeverAnswersIsSaidNotQuietlyDrawnAsAFile() async {
        let hub = MockHub(); await hub.failNextPlateLayouts(99)
        let vm = ModelViewerModel()
        await vm.loadLayout(PlateRef(printerId: "sv08", file: MockHub.linkedDragonFile), hub: hub, pauses: [1_000_000])
        XCTAssertNil(vm.layout); XCTAssertTrue(vm.layoutSettled)
        XCTAssertEqual(vm.layoutNote, PlateCopiesNote.unavailable)
    }

    func testEveryWayOfOpeningThreeDFromAPrintCarriesThePlate() {
        let r = PrintRenderRequest(printerId: "sv08", file: MockHub.linkedDragonFile)
        XCTAssertEqual(r.plateRef, PlateRef(printerId: "sv08", file: MockHub.linkedDragonFile))
    }
}
