import SwiftUI
import XCTest
@testable import PrinterPilot

// The screens, hosted in a real window (`HostedUI`): the Jobs tab as one section per queue, the Make tab's lists and one list's
// grid, and the Printers card's "Next up" line. Each names the mutation that turns it red.

@MainActor
final class QueuesListsScreenTests: XCTestCase {
    private func richApp() async -> AppModel {
        let app = AppModel(hub: MockHub(ticking: false, richQueues: true))
        await app.store.refresh()
        await app.queue.refresh()
        await app.lists.refresh()
        return app
    }

    private func jobs(_ app: AppModel) async -> [HostedUI.Found] {
        let view = JobsView(previewRuns: [])
            .environmentObject(app).environmentObject(app.store).environmentObject(app.queue)
            .environmentObject(AlertReadState(defaults: UserDefaults(suiteName: "pp-ql-\(UUID().uuidString)")!))
        return await HostedUI.identifiers(in: view, size: CGSize(width: 390, height: 4200), wait: 2.5)
    }

    private func y(_ found: [HostedUI.Found], _ id: String) -> CGFloat? { found.last { $0.identifier == id }?.frame.minY }

    // MARK: Jobs

    /// ONE GROUP PER PRINTER (redesign, replacing one section per queue): every printer in the Printers order, each named
    /// queue's jobs under the printer each is lined up for, the planned time on the row, and Add a file / Manage queues still
    /// reachable under History.
    /// MUTATION: group by queue again (no `jobsGroup-*` probes), or sort the groups by name (the order assertion fails).
    func testTheJobsTabIsOneSectionPerQueueInHisOrder() async {
        let app = await richApp()
        let found = await jobs(app)
        let ids = HostedUI.ids(found)
        let order = app.store.printers.map(\.id)
        for p in order { XCTAssertTrue(ids.contains("jobsGroup-\(p)"), "a group for \(p): \(ids.sorted())") }
        let ys = order.compactMap { y(found, "jobsGroup-\($0)") }
        XCTAssertEqual(ys, ys.sorted(), "groups run down the screen in the Printers order: \(ys)")
        // The Christmas tree is lined up for the SV08 Max: it sits in that group, above the U1's group.
        XCTAssertGreaterThan(y(found, "queueEntry-q-tree") ?? 0, y(found, "jobsGroup-sv08-max") ?? .infinity)
        XCTAssertLessThan(y(found, "queueEntry-q-tree") ?? .infinity, y(found, "jobsGroup-u1") ?? 0)
        XCTAssertTrue(ids.contains("queueEntry-q-stand"))
        XCTAssertTrue(ids.contains("jobsHistory"))
        let history = JobsView(previewRuns: [], showingHistory: true)
            .environmentObject(app).environmentObject(app.store).environmentObject(app.queue)
            .environmentObject(AlertReadState(defaults: UserDefaults(suiteName: "pp-ql-h-\(UUID().uuidString)")!))
        let h = HostedUI.ids(await HostedUI.identifiers(in: history, size: CGSize(width: 390, height: 1200), wait: 1.5))
        XCTAssertTrue(h.contains("queueManage"), "Manage queues is a button under History, not a tab: \(h)")
    }

    /// Each row says what the hub planned: time and weight on the printer that would take it, the colour match, warnings in plain
    /// text; a model or link says "Needs preparing" and has a Prepare button; a file does not.
    /// MUTATION: drop `QueueEntryDetails(entry: e, ...)` from `entryRow`: the time, colours, warning and Prepare probes vanish.
    /// Or show Prepare for every kind (remove the `needsPreparing` guard): `queuePrepare-q-tree` appears.
    func testARowShowsItsPlanItsWarningsAndPrepareOnlyWhereNeeded() async {
        let found = await jobs(await richApp())
        let ids = HostedUI.ids(found)
        XCTAssertTrue(ids.contains("queueTime-q-tree"), "time and weight for the printer that would take it")
        XCTAssertTrue(ids.contains("queueColours"), "needs vs loaded swatches")
        XCTAssertTrue(ids.contains("queueWarning-q-tree"), "the colour warning, in words")
        XCTAssertTrue(ids.contains("queueNeedsPreparing-q-snowflakes"))
        XCTAssertTrue(ids.contains("queuePrepare-q-snowflakes"), "a model has a Prepare button")
        XCTAssertTrue(ids.contains("queuePrepare-q-link"), "so does a link")
        XCTAssertFalse(ids.contains("queuePrepare-q-tree"), "a file that is ready does not")
        XCTAssertFalse(ids.contains("queueNeedsPreparing-q-tree"))
        XCTAssertTrue(ids.contains("queueEntry-q-lamp"), "a printer's own file is a row too")
    }

    /// Without named queues (an older hub) every job is still on the screen: a job no printer is lined up for is under "Any printer". Hosted over the
    /// real view with a hub that answers the old shape.
    /// MUTATION: in `QueueSections.group` return `[]` for a hub with no named queues (the `guard !queues.isEmpty` branch): the "Up next"
    /// header and the row go missing.
    func testAnOldHubStillGetsOneUpNextSection() async {
        final class OldHub: HubAPI, @unchecked Sendable {
            var isMock: Bool { true }
            func printers() async throws -> [Printer] { [] }
            func printer(id: String) async throws -> Printer { throw HubError.notFound }
            func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
            func discover() async throws -> [DiscoveredPrinter] { [] }
            func catalogue() async throws -> Catalogue { throw HubError.notFound }
            func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
            func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
            func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { throw HubError.notFound }
            func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
            func recordings(printerId: String) async throws -> [Recording] { [] }
            func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
            func imageData(urlString: String) async throws -> Data { Data() }
            func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
            func health() async throws -> HubHealth { throw HubError.notFound }
            func queue() async throws -> QueueSnapshot { QueueSnapshot(entries: [QueueEntry(id: "a", name: "Owl.gcode", sizeBytes: 5)]) }
        }
        let app = AppModel(hub: OldHub())
        await app.queue.refresh()
        let found = await jobs(app)
        XCTAssertTrue(HostedUI.ids(found).contains("jobsGroup-any"), "an old hub's jobs are listed under Any printer: \(HostedUI.ids(found).sorted())")
        XCTAssertTrue(HostedUI.ids(found).contains("queueEntry-a"))
    }

    // MARK: Make: lists

    private func hostedLists(_ app: AppModel, route: Binding<ListRoute?> = .constant(nil)) async -> [HostedUI.Found] {
        let view = ScrollView { ListsSection(open: route).padding(.horizontal, Theme.pad) }
            .environmentObject(app).environmentObject(app.lists)
        return await HostedUI.identifiers(in: view, size: CGSize(width: 390, height: 900), wait: 1.6)
    }

    /// A row per list, with its count, in the Make tab; a way to make a new one.
    /// MUTATION: draw the rows from `lists.lists.prefix(1)`, or leave `ListsSection` out of `MakeView`'s column: a row goes missing.
    func testMakeShowsAListRowPerListAndANewListButton() async {
        let found = await hostedLists(await richApp())
        let ids = HostedUI.ids(found)
        XCTAssertTrue(ids.contains("label-lists"))
        XCTAssertTrue(ids.contains("listRow-list-to-print") && ids.contains("listRow-list-christmas"), "\(ids.sorted())")
        XCTAssertTrue(ids.contains("listsNew"))
        XCTAssertLessThan(y(found, "listRow-list-to-print") ?? .infinity, y(found, "listRow-list-christmas") ?? 0, "his order")
    }

    /// An older hub: the section says so in words and draws NO list rows, never "no lists".
    /// MUTATION: treat `.unavailable` like `.ready` with an empty array: the message goes and the section looks like an empty set.
    func testAnOlderHubShowsAMessageInsteadOfLists() async {
        let app = AppModel(hub: MockHub(ticking: false, listsUnavailable: true))
        await app.lists.refresh()
        XCTAssertEqual(app.lists.phase, .unavailable(ListsModel.hubTooOld))
        let found = await hostedLists(app)
        let ids = HostedUI.ids(found)
        XCTAssertTrue(ids.contains("label-lists"), "the section is laid out")
        XCTAssertTrue(ids.contains("listsUnavailable"), "and it says the hub is too old")
        XCTAssertFalse(ids.contains { $0.hasPrefix("listRow-") })
    }

    /// One list opens as a PICTURE GRID: two columns, a tile per item.
    /// MUTATION: replace the `LazyVGrid` columns with a single column: the first two tiles stop sharing a row (same minY).
    func testAListOpensAsAPictureGrid() async {
        let app = await richApp()
        let view = NavigationStack { ListDetailView(listId: "list-to-print") }
            .environmentObject(app).environmentObject(app.lists).environmentObject(app.queue).environmentObject(app.store)
        let found = await HostedUI.identifiers(in: view, size: CGSize(width: 390, height: 900), wait: 2.0)
        let ids = HostedUI.ids(found)
        for i in ["li-lighthouse", "li-dragon", "li-gridfinity"] { XCTAssertTrue(ids.contains("listItem-\(i)"), "\(i): \(ids.sorted())") }
        let a = found.last { $0.identifier == "listItem-li-lighthouse" }!.frame
        let b = found.last { $0.identifier == "listItem-li-dragon" }!.frame
        let c = found.last { $0.identifier == "listItem-li-gridfinity" }!.frame
        XCTAssertEqual(a.minY, b.minY, accuracy: 1, "two tiles to a row")
        XCTAssertGreaterThan(b.minX, a.maxX - 1, "side by side")
        XCTAssertGreaterThan(c.minY, a.maxY - 1, "the third starts the next row")
    }

    // MARK: Printers

    private func readyPrinter(_ app: AppModel) -> Printer? { app.store.printers.first { !$0.state.isActiveJob && !$0.isOffline } }

    /// A running print's card carries ONE line, "Next up: <name>", from the forecast.
    /// MUTATION: delete `NextUpLine(printerId: printer.id, text: nextUp)` from `OnTrackCard.card`: the probe goes missing.
    func testARunningPrintersCardShowsNextUp() async throws {
        let app = await richApp()
        let sv = try XCTUnwrap(app.store.printers.first { $0.id == "sv08-max" })
        let next = try XCTUnwrap(app.queue.nextUp(for: "sv08-max"))
        let text = QueueText.nextUp(next.entry, doneBy: next.doneBy)
        XCTAssertTrue(text.hasPrefix("Ready to print: Christmas tree"), text)
        let hub = MockHub(ticking: false)
        let onTrack = NavigationStack { ScrollView { OnTrackCard(printer: sv, hubOverride: hub, nextUp: text).padding(.horizontal, Theme.pad) } }
            .environmentObject(app)
        let f1 = await HostedUI.identifiers(in: onTrack, size: CGSize(width: 390, height: 1100), wait: 2.0)
        XCTAssertTrue(HostedUI.ids(f1).contains("nextUp-sv08-max"), "\(HostedUI.ids(f1).sorted())")
    }

    /// An idle printer's row carries the line when there is a next job, and NO line when there is none.
    /// MUTATION: delete `NextUpLine(...)` from `ReadyRow.body` (the first assertion fails), or make `NextUpLine` draw "Next up: " when
    /// `text` is nil (the last fails).
    func testAnIdlePrintersRowShowsNextUpOnlyWhenThereIsSomething() async throws {
        let app = await richApp()
        let idle = try XCTUnwrap(readyPrinter(app))
        let withLine = await HostedUI.identifiers(in: ReadyRow(printer: idle, nextUp: "Ready to print: Dragon").padding(16).environmentObject(app))
        XCTAssertTrue(HostedUI.ids(withLine).contains("nextUp-\(idle.id)"))
        let without = await HostedUI.identifiers(in: ReadyRow(printer: idle, nextUp: nil).padding(16).environmentObject(app))
        XCTAssertTrue(HostedUI.ids(without).contains("readyHero-\(idle.id)"), "the card is laid out")
        XCTAssertFalse(HostedUI.ids(without).contains("nextUp-\(idle.id)"), "nothing next, no line")
    }
}
