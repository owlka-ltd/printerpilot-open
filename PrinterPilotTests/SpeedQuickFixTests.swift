import Combine
import Observation
import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// The SHARED cause of the iPhone freezes (review, section 2 problem 1, table A). Each test here fails with its fix
/// reverted; the mutation that breaks it is named on the test.
@MainActor
final class SpeedQuickFixTests: XCTestCase {

    private func printer(_ id: String, online: Bool = true, state: PrinterState = .printing) -> Printer {
        Printer(id: id, name: id.uppercased(), family: .bambu, brand: "Bambu", model: "A1", shape: .bedslinger,
                tier: .control, online: online, state: state, capabilities: ["pause"], speedFactor: 1, speedLevel: nil,
                flowFactor: nil, lightOn: nil)
    }

    private func speedTick(_ value: Double) -> Data {
        try! JSONSerialization.data(withJSONObject: ["speed_factor": value])
    }

    private func twoPrinterStore() -> HubStore {
        let store = HubStore()
        store.upsert(printer("a"))
        store.upsert(printer("b"))
        return store
    }

    // MARK: A1 - the merge runs off the main thread

    /// MUTATION: `HubStore.apply` merging inline on the main actor (the old `PrinterStream.merge` call).
    func testAStreamMergeRunsOffTheMainThread() async {
        let store = twoPrinterStore()
        let ranOnMain = SpeedLocked<Bool?>(nil)
        store.merger = { data, base in
            ranOnMain.set(Thread.isMainThread)
            return try PrinterStream.merge(partial: data, into: base)
        }
        await store.apply(speedTick(1.4), to: "a")
        XCTAssertEqual(ranOnMain.get(), false, "the JSON merge ran on the main thread")
        XCTAssertEqual(store.printer(id: "a")?.speedFactor, 1.4, "the merged value still reaches the store")
    }

    /// The real merge, end to end: an update that lands while a newer value arrived is merged onto the newer one.
    func testAnUpdateIsNotLostWhenThePrinterChangesDuringTheMerge() async {
        let store = twoPrinterStore()
        var renamed = printer("a"); renamed.name = "Renamed"
        store.merger = { data, base in
            Thread.sleep(forTimeInterval: 0.05)
            return try PrinterStream.merge(partial: data, into: base)
        }
        async let merged: Void = store.apply(speedTick(1.3), to: "a")
        try? await Task.sleep(nanoseconds: 10_000_000)
        store.upsert(renamed)                               // a poll landing while the merge runs
        await merged
        XCTAssertEqual(store.printer(id: "a")?.name, "Renamed", "the newer printer was overwritten by a stale merge")
        XCTAssertEqual(store.printer(id: "a")?.speedFactor, 1.3, "the update was lost")
    }

    // MARK: A2 - one printer's tick redraws only what shows it

    /// MUTATION: `printers` back to one `@Published` array (every tick sends `objectWillChange` to every screen), or
    /// `droppedOffline` re-assigned on every change.
    func testATickDoesNotNotifyEveryScreenHoldingTheStore() async {
        let store = twoPrinterStore()
        var notified = 0
        let watch = store.objectWillChange.sink { _ in notified += 1 }
        await store.apply(speedTick(1.2), to: "b")
        await store.apply(speedTick(1.1), to: "a")
        watch.cancel()
        XCTAssertEqual(notified, 0, "a printer tick told every screen holding the store to redraw")
    }

    /// MUTATION: `printer(id:)` reading the whole list (`printers.first { ... }`), so a page tracks every printer.
    func testAnotherPrintersTickDoesNotTouchThisPrintersPage() async {
        let store = twoPrinterStore()
        let pageA = SpeedLocked(false)
        withObservationTracking { _ = store.printer(id: "a") } onChange: { pageA.set(true) }
        await store.apply(speedTick(1.2), to: "b")
        XCTAssertFalse(pageA.get(), "printer A's page was told to redraw because printer B ticked")
        await store.apply(speedTick(1.3), to: "a")
        XCTAssertTrue(pageA.get(), "printer A's page must still hear about printer A")
    }

    /// MUTATION: `alertFeedIds` worked out from `printers` on read (`AlertFeed.items(printers: printers, ...)`), which
    /// would make every tab badge track every printer. A tab showing no printer (Make, Chat) must not redraw on a tick.
    /// (Swift Observation already skips an equal assignment, so the `!=` guard in `updateAlertIds` is belt and braces.)
    func testTheBellIdsDoNotChangeOnATick() async {
        let store = twoPrinterStore()
        let badge = SpeedLocked(false)
        withObservationTracking { _ = store.alertFeedIds } onChange: { badge.set(true) }
        await store.apply(speedTick(1.2), to: "b")
        XCTAssertFalse(badge.get(), "the tab badge was invalidated by a speed tick")
        store.upsert(printer("b", online: false, state: .offline))
        XCTAssertTrue(badge.get(), "a printer going offline adds a bell row; the badge must hear it")
        XCTAssertTrue(store.alertFeedIds.contains { $0.hasPrefix("b") })
    }

    /// The same promise through SwiftUI itself: a view holding the store as an `@EnvironmentObject` and showing printer
    /// A is NOT re-drawn when B ticks, and IS re-drawn when A does (so the printer page still updates).
    func testAHostedPrinterViewRedrawsOnlyForItsOwnPrinter() async {
        let store = twoPrinterStore()
        BodyCounter.count = 0
        let host = UIHostingController(rootView: OnePrinterProbe(id: "a").environmentObject(store))
        let window = hostWindow(host)
        defer { window.isHidden = true }
        await settle(host)
        let start = BodyCounter.count
        XCTAssertGreaterThan(start, 0, "setup: the probe view never drew")
        await store.apply(speedTick(1.2), to: "b")
        await store.apply(speedTick(1.25), to: "b")
        await settle(host)
        XCTAssertEqual(BodyCounter.count, start, "printer A's view redrew because printer B ticked")
        await store.apply(speedTick(1.4), to: "a")
        await settle(host)
        XCTAssertGreaterThan(BodyCounter.count, start, "printer A's view did not redraw for printer A's own update")
        XCTAssertEqual(BodyCounter.lastSpeed, 1.4)
    }

    /// The Combine stream that replaced `$printers` still reports every change (the alerts and Live Activity hang off it).
    func testThePrintersPublisherStillReportsTicks() async {
        let store = twoPrinterStore()
        var seen: [Double?] = []
        let watch = store.printersPublisher.sink { seen.append($0.first { $0.id == "a" }?.speedFactor) }
        await store.apply(speedTick(1.7), to: "a")
        watch.cancel()
        XCTAssertEqual(seen.last ?? nil, 1.7)
    }

    // MARK: A14 - Jobs does not re-sort history on every tick

    /// MUTATION: `SectionsMemo.sections` recomputing every call.
    func testJobsSectionsAreNotRecomputedForATemperatureTick() {
        let memo = JobsLogic.SectionsMemo()
        let runs = (0..<40).map { i in
            PrintRun(printId: "r\(i)", file: "f\(i).gcode", startedAt: Date(timeIntervalSince1970: TimeInterval(1_000 + i)),
                     endedAt: nil, durationS: 0, state: "completed", frames: 0, hasVideo: false, flags: [], segments: [])
        }
        var a = printer("a")
        _ = memo.sections(runs: runs, printers: [a], liveRowPrinterIds: ["a"])
        a.speedFactor = 1.3
        a.temps = Printer.Temps(nozzles: [], bed: Printer.Heater(current: 61, target: 60))
        let again = memo.sections(runs: runs, printers: [a], liveRowPrinterIds: ["a"])
        XCTAssertEqual(memo.computed, 1, "the whole history was re-sorted for a temperature tick")
        XCTAssertEqual(again.finished.first?.printId, "r39")
        a.online = false
        _ = memo.sections(runs: runs, printers: [a], liveRowPrinterIds: [])
        XCTAssertEqual(memo.computed, 2, "a printer going offline changes the sections and must recompute")
    }

    /// The real Jobs tab, hosted, with a printer that keeps ticking: the history is sorted once, not once per tick.
    /// MUTATION: `JobsView` calling `JobsLogic.sections` directly again instead of through its `SectionsMemo`.
    func testTheJobsTabDoesNotResortHistoryOnEveryTick() async {
        let store = HubStore()
        store.upsert(printer("a"))
        let runs = (0..<30).map { i in
            PrintRun(printId: "r\(i)", file: "f\(i).gcode", startedAt: Date(timeIntervalSince1970: TimeInterval(1_000 + i)),
                     endedAt: nil, durationS: 0, state: "completed", frames: 0, hasVideo: false, flags: [], segments: [])
        }
        let app = AppModel(settings: HubSettings(defaults: UserDefaults(suiteName: "pp-speed-\(UUID().uuidString)")!,
                                                 secrets: MemorySecretStore()),
                           arguments: [], pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                           identityStore: MemoryRelayIdentityStore(), makeRelayLink: { _ in FakeRelay() },
                           lanProbe: { _ in true }, watchRoutes: false)
        let view = JobsView(previewRuns: runs)
            .environmentObject(app).environmentObject(store).environmentObject(QueueModel())
            .environmentObject(AlertReadState(defaults: UserDefaults(suiteName: "pp-speed-a-\(UUID().uuidString)")!))
        let host = UIHostingController(rootView: view)
        let window = hostWindow(host)
        defer { window.isHidden = true }
        await settle(host)
        let sorted = JobsLogic.sortsRun
        XCTAssertGreaterThan(sorted, 0, "setup: the tab never drew its sections")
        for t in 1...4 { await store.apply(speedTick(1 + Double(t) / 10), to: "a"); await settle(host) }
        XCTAssertEqual(JobsLogic.sortsRun, sorted, "the Jobs tab re-sorted the whole history for printer ticks")
    }

    // MARK: A8 - the temperature graph is not rebuilt on every tick

    /// The real card, as the printer page draws it, fed a new printer value on every tick (temperatures and speed move)
    /// while the printer's own temperature history (what the chart draws) is unchanged.
    /// MUTATION: drop `.equatable()` and the `Equatable` conformance from `TempChart`.
    func testTheTemperatureChartIsNotRebuiltWhenItsLinesAreUnchanged() async throws {
        let hub = MockHub(ticking: false)
        var p = try await hub.printer(id: "sv08-max")
        XCTAssertNotNil(p.temps, "setup: the mock SV08 has heaters")
        let host = UIHostingController(rootView: TempGraphCard(printer: p, hub: hub))
        let window = hostWindow(host)
        defer { window.isHidden = true }
        await settle(host)
        try await Task.sleep(nanoseconds: 700_000_000)        // the printer's history arrives
        await settle(host)
        let built = TempChart.builds
        XCTAssertGreaterThan(built, 0, "setup: the chart never drew")
        for t in 1...4 {
            p.speedFactor = 1 + Double(t) / 10
            p.temps?.bed?.current = 60 + Double(t) / 10
            host.rootView = TempGraphCard(printer: p, hub: hub)
            await settle(host)
        }
        XCTAssertEqual(TempChart.builds, built, "the chart was rebuilt for ticks that did not change its lines")
    }

    // MARK: A3 - tab-bar icons are drawn once

    /// MUTATION: `templateImage` rendering a fresh image every call.
    func testTabIconsAreRenderedOnceAndReused() {
        let first = IconName.workbench.templateImage(size: 25, stroke: 1.9)
        let renders = TemplateIconCache.renders
        let second = IconName.workbench.templateImage(size: 25, stroke: 1.9)
        XCTAssertTrue(first === second, "the tab icon was drawn again instead of reused")
        XCTAssertEqual(TemplateIconCache.renders, renders)
        let other = IconName.workbench.templateImage(size: 25, stroke: 1.7)
        XCTAssertFalse(first === other, "a different stroke is a different picture")
    }

    // MARK: A4 - camera frames

    /// MUTATION: `MJPEGLoader.frames` back to an unbounded `AsyncThrowingStream`. Five frames arrive before the screen
    /// reads any; only the newest may be waiting.
    func testACameraThatFallsBehindGetsOnlyTheNewestFrame() async throws {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [FiveFramesProtocol.self]
        let stream = MJPEGLoader.frames(request: URLRequest(url: URL(string: "https://camera.test/live")!),
                                        configuration: config)
        try await Task.sleep(nanoseconds: 800_000_000)      // the reader is busy; everything arrives meanwhile
        var got: [Data] = []
        for try await f in stream { got.append(f) }
        XCTAssertEqual(got, [FiveFramesProtocol.frame(5)], "stale frames were queued for decoding")
    }

    /// The live camera screen's loader, fed by the mock hub's camera: every frame is decoded off the main thread.
    /// MUTATION: the reader decoding with `UIImage(data:)` inline again (the decoder is then never asked).
    func testLiveCameraFramesAreDecodedOffTheMainThread() async throws {
        let hub = MockHub(ticking: false)
        let loader = LiveCameraLoader()
        let onMain = SpeedLocked<Bool?>(nil)
        let running = Task {
            await loader.run(hub: hub, url: "/v1/cameras/sv08-max/live") { data in
                onMain.set(Thread.isMainThread)
                return FrameDecoder.decodeNow(data)
            }
        }
        defer { running.cancel() }
        for _ in 0..<40 where loader.frame == nil { try await Task.sleep(nanoseconds: 50_000_000) }
        XCTAssertNotNil(loader.frame, "setup: the mock camera sent no picture")
        XCTAssertEqual(onMain.get(), false, "a camera frame was decoded on the main thread")
    }

    // MARK: A6 - model pictures from disk

    /// MUTATION: `PictureMemo.get` synchronous again (the old one), called from the main actor as the tile does.
    func testAPictureFromDiskIsReadOffTheMainThread() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("speed-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let disk = PictureDiskCache(dir: dir)
        let memo = PictureMemo(disk: disk)
        let key = "speed-test-\(UUID().uuidString)"
        let img = UIGraphicsImageRenderer(size: CGSize(width: 8, height: 8)).image { c in
            UIColor.red.setFill(); c.fill(CGRect(x: 0, y: 0, width: 8, height: 8))
        }
        disk.set(key, PictureMemo.Entry(image: img, source: nil))
        disk.flush()
        let onMain = SpeedLocked<Bool?>(nil)
        disk.onRead = { onMain.set($0) }
        let back = await memo.get(key)
        XCTAssertNotNil(back, "the picture on disk was not found")
        XCTAssertEqual(back?.fromDisk, true)
        XCTAssertEqual(onMain.get(), false, "the disk cache was read on the main thread")
    }

    // MARK: A7 - the widget board

    /// MUTATION: `publishBoard` handing every board to `writeBoard` (which reads the file back to compare).
    func testAnUnchangedWidgetBoardTouchesNoFile() async {
        var writes = 0
        let controller = PrintActivityController(shape: .perPrint, writeBoard: { _ in writes += 1; return true },
                                                 reloadWidgets: {})
        let idle = [printer("a", state: .idle)]
        await controller.sync(printers: idle)
        await controller.sync(printers: idle, now: Date().addingTimeInterval(5))
        await controller.sync(printers: idle, now: Date().addingTimeInterval(10))
        XCTAssertEqual(writes, 1, "the widget file was read and compared on every update")
        await controller.sync(printers: idle + [printer("b", state: .idle)])
        XCTAssertEqual(writes, 2, "a real change must still reach the widget")
    }

    // MARK: A16 - formatters

    func testDateFormattersAreMadeOnce() {
        let cal = Calendar(identifier: .gregorian)
        XCTAssertTrue(Format.formatter("HH:mm", calendar: cal) === Format.formatter("HH:mm", calendar: cal))
        XCTAssertEqual(Format.clock(Date(timeIntervalSince1970: 0), calendar: {
            var c = Calendar(identifier: .gregorian); c.timeZone = TimeZone(identifier: "UTC")!; return c
        }()), "00:00")
    }

    // MARK: Helpers

    private func hostWindow(_ host: UIViewController) -> UIWindow {
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        window.rootViewController = host
        window.makeKeyAndVisible()
        return window
    }

    private func settle(_ host: UIViewController) async {
        host.view.layoutIfNeeded()
        try? await Task.sleep(nanoseconds: 300_000_000)
        host.view.layoutIfNeeded()
    }
}

/// A view standing in for a printer page: holds the store the way the app's screens do and shows one printer.
@MainActor
private enum BodyCounter {
    static var count = 0
    static var lastSpeed: Double?
}

private struct OnePrinterProbe: View {
    let id: String
    @EnvironmentObject var store: HubStore
    var body: some View {
        let p = store.printer(id: id)
        let _ = { BodyCounter.count += 1; BodyCounter.lastSpeed = p?.speedFactor }()
        Text("\(p?.name ?? "-") \(p?.speedFactor ?? 0)")
    }
}

/// A camera that sends five JPEG frames at once and closes.
final class FiveFramesProtocol: URLProtocol {
    static func frame(_ n: UInt8) -> Data { Data([0xFF, 0xD8, n, n, 0xFF, 0xD9]) }
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let response = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: "HTTP/1.1",
                                       headerFields: ["Content-Type": "multipart/x-mixed-replace; boundary=f"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        var body = Data()
        for n in 1...5 { body.append(Self.frame(UInt8(n))) }
        client?.urlProtocol(self, didLoad: body)
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

/// A value set from any thread and read back on the main one.
final class SpeedLocked<T>: @unchecked Sendable {
    private let lock = NSLock()
    private var value: T
    init(_ value: T) { self.value = value }
    func set(_ v: T) { lock.lock(); value = v; lock.unlock() }
    func get() -> T { lock.lock(); defer { lock.unlock() }; return value }
}
