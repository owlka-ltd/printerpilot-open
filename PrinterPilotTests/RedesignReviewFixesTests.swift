import SwiftUI
import XCTest
@testable import PrinterPilot

/// The independent review of the iPhone redesign (CHANGES REQUESTED). Each test names the MUTATION that turns it red.
@MainActor
final class RedesignReviewFixesTests: XCTestCase {
    private func opened(_ hub: MockHub) async -> (AppModel, ModelPageModel) {
        let app = await ModelPageFixture.app(hub)
        let page = ModelPageFixture.page(app)
        await page.open()
        return (app, page)
    }

    /// 1. THE COLOURS CHANGED WHILE THE HUB PREPARED THEM: nothing slices. MUTATION: drop the re-check after `prepareColours`.
    func testColoursChangedDuringPreparingStopTheSlice() async {
        let hub = MockHub(ticking: false, adaptMode: .colours)
        let (app, page) = await opened(hub)
        page.go(.settings)
        page.confirm()
        await ModelPageFixture.waitFor("presets") { page.slice.cannotSliceReason == nil }
        let press = Task { await page.pressButton() }
        await ModelPageFixture.waitFor("preparing") { page.preparing }
        page.printersChanged(ModelPageFixture.swapped(app.store.printers))     // a reel swapped on the U1 meanwhile
        await press.value
        let sliced = await hub.sliceCalls.count
        XCTAssertEqual(sliced, 0, "a file prepared for colours he no longer has confirmed is never sliced")
        XCTAssertNotNil(page.prepareProblem)
        XCTAssertFalse(page.confirmed)
    }

    /// 2. NO COLOUR QUESTION, NO MULTI-COLOUR SLICE: his head choices would be dropped. MUTATION: slice when `colourMapping` is nil.
    func testAMultiColourModelIsNotSlicedWithoutTheColourQuestion() async {
        let hub = MockHub(ticking: false, adaptUnavailable: true)
        let (_, page) = await opened(hub)
        XCTAssertTrue(page.inspectionFailed)
        page.go(.settings)
        page.confirm()
        XCTAssertTrue(page.confirmed)
        await ModelPageFixture.waitFor("presets") { page.slice.cannotSliceReason == nil }
        await page.pressButton()
        let sliced = await hub.sliceCalls.count
        XCTAssertEqual(sliced, 0)
        XCTAssertEqual(page.prepareProblem, ModelPageModel.inspectionWords, "said, with Try again beside it")
    }

    /// 3 + 7. PRINT ONLY FOR WHAT HE CONFIRMED, AND NEVER UNDER 50°. MUTATION: drop `confirmed` from `printable`, or the bed check
    /// from `action` -> red.
    func testPrintNeedsAConfirmedCurrentSliceWithAWarmBed() async {
        let hub = MockHub(ticking: false)
        let (app, page) = await opened(hub)
        page.go(.settings)
        page.confirm()
        await ModelPageFixture.waitFor("presets") { page.slice.cannotSliceReason == nil }
        await page.pressButton()
        await ModelPageFixture.waitFor("the slice") { page.slice.stage == .done }
        XCTAssertTrue(page.printable)
        page.printersChanged(ModelPageFixture.swapped(app.store.printers))
        XCTAssertFalse(page.printable, "the reels changed after slicing: the sheet's Start is grey and its tap re-checks")
        XCTAssertFalse(PrintSheetLogic.startEnabled(choice: .now, plateClear: true, sending: false, finished: false,
                                                    printerReady: true, hasFile: page.printable))
        XCTAssertEqual(ModelPageLogic.action(step: .preview, confirmed: true, slice: .done, sliceCurrent: true, printerName: "U1", bed: 35),
                       .coldBed(35))
        XCTAssertEqual(ModelPageLogic.action(step: .preview, confirmed: true, slice: .done, sliceCurrent: true, printerName: "U1", bed: 60),
                       .print)
        XCTAssertTrue(ModelPageLogic.hint(.coldBed(35), step: .preview, slicedAt: nil)?.contains("50° or more") == true)
    }

    /// 4. A notification's "Stop…" on a cold launch asks once the printer has arrived. MUTATION: key the task on the request alone.
    func testStopFromANotificationWaitsForThePrinter() {
        XCTAssertFalse(StopFromNotification.shouldAsk(requested: "u1", printerId: "u1", active: nil), "not loaded yet")
        XCTAssertTrue(StopFromNotification.shouldAsk(requested: "u1", printerId: "u1", active: true))
        XCTAssertFalse(StopFromNotification.shouldAsk(requested: "u1", printerId: "sv08-max", active: true))
        XCTAssertNotEqual(StopFromNotification.key(requested: "u1", active: nil), StopFromNotification.key(requested: "u1", active: true),
                          "the printer's arrival re-runs the task")
    }

    /// 5. A lock-screen button that did not do what it said is told, never dropped. MUTATION: return nil for `.refused`.
    func testANotificationButtonThatDidNotWorkSaysSo() {
        XCTAssertNil(NotificationActions.report(verb: "pause", printer: "U1", ending: .done("Paused."), needsApproval: false))
        XCTAssertEqual(NotificationActions.report(verb: "resume", printer: "U1", ending: nil, needsApproval: true)?.title,
                       "\(SendEnding.verb("resume").capitalized) needs your OK")
        XCTAssertEqual(NotificationActions.report(verb: "pause", printer: "U1", ending: .refused(title: "Not paused", reason: "The printer refused"),
                                                  needsApproval: false),
                       NotificationActions.Report(title: "Not paused", body: "The printer refused"))
        XCTAssertNotNil(NotificationActions.report(verb: "pause", printer: "U1", ending: .notConnected("Not connected. Pause was not sent."),
                                                   needsApproval: false))
        XCTAssertNotNil(NotificationActions.report(verb: "pause", printer: "U1", ending: nil, needsApproval: false),
                        "no answer at all is said too")
    }

    /// 6. EVERY SLICE DOOR IS THE ONE MODEL PAGE, starting from the door's own file, printer and prepared choices.
    /// MUTATION: put `SliceSheet(model:` back in any of the five screens, or drop `seed:` from `ModelPageSheet`.
    func testEverySliceDoorOpensTheModelPage() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("PrinterPilot")
        var doors: [String] = []
        let e = FileManager.default.enumerator(at: root, includingPropertiesForKeys: nil)
        while let f = e?.nextObject() as? URL {
            guard f.pathExtension == "swift", f.lastPathComponent != "SliceSheet.swift" else { continue }
            if try String(contentsOf: f, encoding: .utf8).contains("SliceSheet(model:") { doors.append(f.lastPathComponent) }
        }
        XCTAssertEqual(doors, [], "a Slice that skips the printer and colour confirmation")
        let seed = SliceFlowModel.SliceSeed(printerId: "u1", vendor: nil, machine: "M", process: "P", filaments: ["A", "B"],
                                            overrides: [], note: "")
        let flow = SliceFlowModel(path: "/x.3mf", name: "x.3mf", hubProvider: { nil }, printersProvider: { [] }, preferredPrinter: "sv08-max",
                                  seed: seed)
        XCTAssertEqual(flow.startPrinter, "u1", "a prepared file opens on the printer it was prepared for")
        let page = ModelPageModel(request: ModelPageRequest(path: flow.modelPath, name: flow.modelName, printerId: flow.startPrinter),
                                  hubProvider: { nil }, printersProvider: { [] }, seed: flow.seed)
        XCTAssertEqual(page.slice.seed, seed, "and with what the adapt chose")
    }

    /// 8. A STUCK JOB THE HUB SAYS CAN SIMPLY BE TRIED AGAIN: "Try again" (the queue's own Start) beside Remove.
    /// MUTATION: drop the `.retry` case from the stuck row -> no Try again -> red.
    func testAStuckJobCanBeTriedAgain() async throws {
        let e = try HubCoding.makeDecoder().decode(QueueEntry.self, from: Data("""
        {"id":"q-r","name":"Tray.gcode","target_printer":"core-one","queue_id":"queue-core-one",
         "stuck":{"reason":"The printer refused the start.","fix":"Try again","fix_action":"retry"}}
        """.utf8))
        XCTAssertEqual(e.stuck?.fixAction, .retry)
        let hub = MockHub(ticking: false)
        await hub.setQueueEntriesForTest([e])
        let app = AppModel(hub: hub)
        await app.store.refresh()
        await app.queue.refresh()
        let view = JobsView(previewRuns: [])
            .environmentObject(app).environmentObject(app.store).environmentObject(app.queue)
            .environmentObject(AlertReadState(defaults: UserDefaults(suiteName: "pp-rv-\(UUID().uuidString)")!))
        let ids = HostedUI.ids(await HostedUI.identifiers(in: view, size: CGSize(width: 393, height: 2200), wait: 2))
        XCTAssertTrue(ids.contains("queueStuckRetry-q-r"), "\(ids.sorted())")
        XCTAssertTrue(ids.contains("queueStuckRemove-q-r"))
        XCTAssertFalse(ids.contains("queueStart-q-r"), "no plain Start on a stuck row")
    }
}
