import SwiftUI
import XCTest
@testable import PrinterPilot

/// JOBS, GROUPED PER PRINTER (redesign, phone-11) and the user's decision 3b (the queue never skips a stuck job). Each test names
/// the MUTATION that turns it red.
@MainActor
final class JobsByPrinterTests: XCTestCase {
    static func entries() -> [QueueEntry] {
        let now = Date()
        let sv08 = QueueEntry.PreparedFor(printerId: "sv08-max", name: "SV08 Max", brand: "Sovol", model: "SV08 Max")
        let u1 = QueueEntry.PreparedFor(printerId: "u1", name: "Snapmaker U1", brand: "Snapmaker", model: "U1")
        let core = QueueEntry.PreparedFor(printerId: "core-one", name: "Prusa Core One", brand: "Prusa", model: "Core One")
        return [
            QueueEntry(id: "q-spinner", name: "Fidget spinner x12.gcode", sizeBytes: 1, targetPrinter: "sv08-max", preparedFor: sv08,
                       queueId: "queue-sv08-max",
                       plan: EntryPlan(printerId: "sv08-max", startsAt: now.addingTimeInterval(6_480))),
            QueueEntry(id: "q-tray", name: "Poop tray, left exit.gcode", sizeBytes: 1, targetPrinter: "u1", preparedFor: u1,
                       queueId: "queue-u1", libraryId: "model-gridfinity",
                       stuck: .init(reason: "can't start: this file's bed is only 35°", fix: "Prepare again at 50° or more",
                                    fixAction: "prepare_again")),
            QueueEntry(id: "q-behind", name: "Lid.gcode", sizeBytes: 1, targetPrinter: "u1", preparedFor: u1, queueId: "queue-u1",
                       blockedReason: "Waiting: Poop tray is ahead of it and can't start. Fix that job or remove it, and this one moves up."),
            QueueEntry(id: "q-slipper", name: "Slinky slipper v2 x2.gcode", sizeBytes: 1, targetPrinter: "core-one", preparedFor: core,
                       queueId: "queue-core-one"),
        ]
    }

    /// ONE GROUP PER PRINTER, IN THE PRINTERS ORDER, each job under the printer it is lined up for; every printer present.
    /// MUTATION: group by `queueId` instead of `printerId(for:)`, or sort the groups by name -> red.
    func testOneGroupPerPrinterInThePrintersOrder() async throws {
        let printers = try await MockHub(ticking: false).printers()
        let groups = JobsByPrinter.groups(printers: printers, entries: Self.entries(), queues: MockHub.fixtureQueues(), running: [])
        XCTAssertEqual(groups.map(\.printerId), printers.map(\.id))
        XCTAssertEqual(groups.first { $0.printerId == "u1" }?.next.map(\.id), ["q-tray", "q-behind"], "queue order kept")
        XCTAssertEqual(groups.first { $0.printerId == "core-one" }?.next.map(\.id), ["q-slipper"])
        // A job no single printer is lined up for goes in "Any printer", last.
        let any = QueueEntry(id: "q-any", name: "Benchy.gcode", sizeBytes: 1, queueId: "queue-all")
        XCTAssertEqual(JobsByPrinter.groups(printers: printers, entries: [any], queues: MockHub.fixtureQueues(), running: []).last?.printerName,
                       "Any printer")
    }

    /// DECISION 3b: a stuck job says why and carries its fix; the job behind it says it waits; nothing offers a skip.
    /// MUTATION: check `ready` before `stuck` in `state` -> a stuck job could show Start -> red.
    func testAStuckJobCarriesItsFixAndNothingSkipsIt() {
        let e = Self.entries()
        let stuck = JobsByPrinter.state(e[1], ready: ["q-tray"], ahead: nil)
        XCTAssertEqual(stuck, .stuck(reason: "can't start: this file's bed is only 35°", fix: .prepareAgain))
        XCTAssertEqual(JobsByPrinter.state(e[2], ready: [], ahead: "Poop tray"),
                       .waiting("Waiting: Poop tray is ahead of it and can't start. Fix that job or remove it, and this one moves up."))
        XCTAssertEqual(JobsByPrinter.state(e[3], ready: ["q-slipper"], ahead: nil), .ready)
        XCTAssertEqual(QueueEntry.Stuck(reason: "x", fixAction: "remove").fixAction, .remove)
        if case .availableAfter(let w) = JobsByPrinter.state(e[0], ready: [], ahead: "Corkscrew tree") {
            XCTAssertTrue(w.hasPrefix("available after Corkscrew tree, about "), w)
        } else { XCTFail("waits behind the print running now") }
    }

    /// The `stuck` field decodes from the hub's own JSON (snake_case), and an empty reason is not a stuck job.
    /// MUTATION: drop `stuck` decoding from `QueueEntry.init(from:)` -> red.
    func testStuckDecodesFromTheHub() throws {
        let json = """
        {"id":"q1","name":"Tray.gcode","size_bytes":1,"stuck":{"reason":"Can't start: this file's bed is only 35°","fix":"Prepare it again","fix_action":"prepare_again"}}
        """
        let e = try HubCoding.makeDecoder().decode(QueueEntry.self, from: Data(json.utf8))
        XCTAssertEqual(e.stuck?.fixAction, .prepareAgain)
        XCTAssertEqual(e.stuck?.reason, "Can't start: this file's bed is only 35°")
        let blank = try HubCoding.makeDecoder().decode(QueueEntry.self, from: Data(#"{"id":"q2","name":"x","stuck":{"reason":""}}"#.utf8))
        XCTAssertNil(blank.stuck)
    }

    /// Reordering only inside one printer's group, and only when that group is exactly one queue in its order.
    /// MUTATION: return the first entry's queue without the order check -> red.
    func testReorderStaysInsideOnePrintersGroup() {
        let e = Self.entries()
        let g = JobsByPrinter.Group(printerId: "u1", printerName: "U1", now: nil, next: [e[1], e[2]])
        let q = QueueInfo(id: "queue-u1", name: "U1", printers: ["u1"], implicit: true)
        XCTAssertEqual(JobsByPrinter.reorderQueue(g, sections: [QueueSection(queue: q, entries: [e[1], e[2]])]), "queue-u1")
        let other = QueueEntry(id: "q-x", name: "x", sizeBytes: 1, queueId: "queue-u1")
        XCTAssertNil(JobsByPrinter.reorderQueue(g, sections: [QueueSection(queue: q, entries: [e[1], other, e[2]])]),
                     "the queue holds a job of another group between them: a move here would not be a move inside the group")
    }

    /// The screen (phone-11): a group per printer, the paused printer's fix on its Now row, the stuck row's fix and Remove,
    /// Start on the ready job, and History.
    func testTheJobsScreenIsDrawn() async {
        let hub = MockHub(ticking: false)
        await hub.setQueueEntriesForTest(Self.entries())
        let app = AppModel(hub: hub)
        await app.store.refresh()
        await app.store.refreshOverview()
        await app.queue.refresh()
        let view = JobsView(previewRuns: [])
            .environmentObject(app).environmentObject(app.store).environmentObject(app.queue)
            .environmentObject(AlertReadState(defaults: UserDefaults(suiteName: "pp-jobs-\(UUID().uuidString)")!))
        let found = await HostedUI.identifiers(in: view, size: CGSize(width: 393, height: 2200), wait: 2.5)
        let ids = HostedUI.ids(found)
        // The paused U1's Now row carries the hub's own card buttons (the same ActionCardView as Printers and the bell), not a
        // single "Open printer". MUTATION: drop the `ActionCardView` from `nowRow` -> no card buttons in Jobs -> red.
        for id in ["jobsGroup-sv08-max", "jobsGroup-u1", "jobsGroup-core-one", "queueStuckFix-q-tray", "queueStuckRemove-q-tray",
                   "queueStart-q-slipper", "jobsHistory", "jobsNowCard-u1", "cardButton-resume"] {
            XCTAssertTrue(ids.contains(id), "\(id) missing: \(ids.sorted())")
        }
        XCTAssertFalse(ids.contains("jobsNowFix-u1"), "with the hub's card there, no separate Open printer button")
        XCTAssertFalse(ids.contains("queueStart-q-tray"), "a stuck job is never offered Start")
        XCTAssertFalse(ids.contains("queueStart-q-behind"), "nor the job behind it (decision 3b)")
        let ys = ["jobsGroup-sv08-max", "jobsGroup-u1", "jobsGroup-k1-max", "jobsGroup-core-one"].compactMap { id in found.last { $0.identifier == id }?.frame.minY }
        XCTAssertEqual(ys, ys.sorted(), "the groups run in the Printers order")
        await RedesignShots.render("phone-11-jobs", view, wait: 2.5)
    }
}
