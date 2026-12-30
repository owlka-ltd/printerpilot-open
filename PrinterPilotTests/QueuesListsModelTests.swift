import SwiftUI
import XCTest
@testable import PrinterPilot

// QueueModel and ListsModel against the mock hub (which follows the real hub's rules), the scoped reorder against a stubbed hub
// (so the REQUEST is what is read), and the never-auto-start rule. The screens are in QueuesListsScreenTests.

private func decode<T: Decodable>(_ t: T.Type, _ json: String) throws -> T {
    try HubCoding.decode(t, from: Data(json.utf8))
}

@MainActor
final class NamedQueueModelTests: XCTestCase {
    private func model(_ hub: HubAPI) -> QueueModel {
        let m = QueueModel(notifier: ReadyNotifier(post: { _, _ in }), pollIntervalNanos: 1_000_000)
        m.configure(hub: hub)
        return m
    }
    private func rich() async -> (QueueModel, MockHub) {
        let hub = MockHub(ticking: false, richQueues: true)
        let m = model(hub)
        await m.refresh()
        return (m, hub)
    }

    func testTheRichMockHasAQueuePerPrinterAndHisNamedOnes() async {
        let (m, _) = await rich()
        XCTAssertEqual(m.phase, .ready)
        XCTAssertEqual(m.sections.first?.queue.name, "Christmas batch", "his queue order: the named one is first")
        XCTAssertEqual(m.sections.last?.queue.name, "All printers")
        let xmas = m.sections[0]
        XCTAssertEqual(xmas.queue.printers, ["sv08-max", "u1"], "a queue linked to two printers")
        XCTAssertEqual(xmas.entries.map(\.id), ["q-tree", "q-snowflakes"])
        XCTAssertEqual(Set(m.entries.map(\.kind)), [.file, .printerFile, .model, .link])
    }

    // MARK: Reorder is scoped to one queue

    /// A drag inside one queue sends THAT queue's id and only THAT queue's jobs, in the new order; the other queues' jobs are not in
    /// the request. Against the real hub a whole-list request would also move other queues' rows.
    /// MUTATION: in `QueueModel.move(from:to:inQueue:)` send `hub.reorderQueue(ids)` (the whole-list form) for a named queue; the
    /// PUT then has no `queue` key and this fails. Or build `ids` from `entries` instead of the section: other queues' ids appear.
    func testDraggingInsideOneQueueSendsOnlyThatQueuesJobs() async throws {
        StubURLProtocol.reset()
        let hub = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
        var swapped = false
        StubURLProtocol.handler = { r, _ in
            if r.httpMethod == "PUT" { swapped = true }
            var json = richView
            if swapped { json = json.replacingOccurrences(of: #""entry_ids":["e-tree","e-snow"]"#, with: #""entry_ids":["e-snow","e-tree"]"#) }
            return .init(200, json)
        }
        let m = model(hub)
        await m.refresh()
        XCTAssertEqual(m.sections[0].entries.map(\.id), ["e-tree", "e-snow"])
        await m.move(from: IndexSet(integer: 1), to: 0, inQueue: "q-xmas")
        let puts = StubURLProtocol.seen.filter { $0.request.httpMethod == "PUT" }
        XCTAssertEqual(puts.count, 1)
        let body = StubURLProtocol.json(puts[0].body)
        XCTAssertEqual(puts[0].request.url?.path, "/v1/queue/order")
        XCTAssertEqual(body["queue"] as? String, "q-xmas")
        XCTAssertEqual(body["order"] as? [String], ["e-snow", "e-tree"], "exactly that queue's jobs, and not the link in All printers")
        XCTAssertEqual(m.sections[0].entries.map(\.id), ["e-snow", "e-tree"])
    }

    /// A drag that goes nowhere sends nothing, and neither does a drag in a queue that does not exist.
    /// MUTATION: delete `guard ids != before else { return }` in `QueueModel.move(from:to:inQueue:)`: a PUT is sent for a no-op drag.
    func testADragThatChangesNothingSendsNothing() async {
        StubURLProtocol.reset()
        let hub = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
        StubURLProtocol.handler = { _, _ in .init(200, richView) }
        let m = model(hub)
        await m.refresh()
        await m.move(from: IndexSet(integer: 0), to: 0, inQueue: "q-xmas")
        await m.move(from: IndexSet(integer: 0), to: 1, inQueue: "no-such-queue")
        XCTAssertEqual(StubURLProtocol.seen.filter { $0.request.httpMethod == "PUT" }.count, 0)
        XCTAssertEqual(m.sections[0].entries.map(\.id), ["e-tree", "e-snow"])
    }

    func testReorderingInOneQueueLeavesTheOthersAlone() async {
        let (m, hub) = await rich()
        let before = Dictionary(uniqueKeysWithValues: m.sections.map { ($0.id, $0.entries.map(\.id)) })
        await m.move(from: IndexSet(integer: 1), to: 0, inQueue: "q-christmas")
        XCTAssertEqual(m.sections[0].entries.map(\.id), ["q-snowflakes", "q-tree"])
        for s in m.sections where s.id != "q-christmas" { XCTAssertEqual(s.entries.map(\.id), before[s.id], s.queue.name) }
        let startCalls = await hub.startCalls
        XCTAssertEqual(startCalls, [])
    }

    // MARK: Move, rename, replace

    /// MUTATION: have `MockHub.editQueueEntry` leave the job where it is instead of putting it LAST in the new queue.
    func testMovingAJobPutsItLastInTheOtherQueue() async {
        let (m, _) = await rich()
        await m.moveEntry("q-tree", toQueue: "queue-sv08-max")
        XCTAssertNil(m.notice)
        XCTAssertEqual(m.sections.first { $0.id == "queue-sv08-max" }?.entries.map(\.id), ["q-stand", "q-tree"])
        XCTAssertEqual(m.sections.first { $0.id == "q-christmas" }?.entries.map(\.id), ["q-snowflakes"])
    }

    func testAMoveTheHubRefusesChangesNothingAndSaysWhy() async {
        let (m, _) = await rich()
        await m.moveEntry("q-tree", toQueue: "queue-u1")       // prepared for an SV08 Max; that queue feeds a Snapmaker U1
        XCTAssertTrue(m.notice?.contains("none of Snapmaker U1's printers is one") == true, m.notice ?? "no notice")
        XCTAssertEqual(m.entries.first { $0.id == "q-tree" }?.queueId, "q-christmas")
    }

    func testRenamingAJob() async {
        let (m, _) = await rich()
        await m.rename(entry: "q-stand", to: "Phone stand, black")
        XCTAssertEqual(m.entries.first { $0.id == "q-stand" }?.name, "Phone stand, black")
        await m.rename(entry: "q-stand", to: "   ")
        XCTAssertEqual(m.entries.first { $0.id == "q-stand" }?.name, "Phone stand, black", "a blank name is not sent")
    }

    /// The prepared file takes the model row's place: same queue, same position, and the model row is gone.
    /// MUTATION: have the mock append instead of replacing in place (or ignore `replaces`); the position and the "row is gone"
    /// assertions fail. The REQUEST half is `QueueRoutesTests.testAPreparedFileIsAddedWithReplaces`.
    func testAPreparedFileTakesTheModelRowsPlace() async {
        let (m, hub) = await rich()
        await m.move(from: IndexSet(integer: 1), to: 0, inQueue: "q-christmas")      // the model row is FIRST, so "in place" is not "at the end"
        let at = m.sections[0].entries.firstIndex { $0.id == "q-snowflakes" }
        XCTAssertEqual(at, 0)
        let req = AdaptQueueing.replacementRequest(jobId: "adapt-badge", name: "Snowflake coasters", replaces: "q-snowflakes")!
        let made = await m.add(req)
        XCTAssertNotNil(made, m.notice ?? "")
        XCTAssertFalse(m.entries.contains { $0.id == "q-snowflakes" }, "the model row is gone")
        let xmas = m.sections[0].entries
        XCTAssertEqual(xmas.firstIndex { $0.id == made?.id }, at, "in the same place")
        XCTAssertEqual(made?.queueId, "q-christmas", "in the same queue")
        let replaced = await hub.replacedLog
        XCTAssertEqual(replaced, ["q-snowflakes"])
        XCTAssertTrue(made?.startable == true && made?.kind == .file, "and it is now a file that can be started by a tap")
    }

    // MARK: Adding from anywhere

    func testAddingEachKindOfThing() async {
        let (m, _) = await rich()
        let model = await m.add(ListSubject.library(id: "model-lighthouse", title: "Tall lighthouse").queueRequest(queue: "queue-all"))
        XCTAssertEqual(model?.kind, .model, "a Library model that is not G-code is queued as 'needs preparing'")
        XCTAssertEqual(model?.queueId, "queue-all")
        let gcode = await m.add(ListSubject.library(id: "gcode-phone-stand", title: "phone_stand.gcode").queueRequest(queue: "queue-sv08-max"))
        XCTAssertEqual(gcode?.kind, .file, "a G-code file is queued ready")
        let file = await m.add(AddToQueueRequest(name: "Lamp 2.gcode", printerFile: .init(printer: "u1", path: "gcodes/Lamp 2.gcode")))
        XCTAssertEqual(file?.kind, .printerFile)
        XCTAssertEqual(file?.queueId, "queue-u1", "a printer's file defaults to that printer's own queue")
        let link = await m.add(ListSubject.link(url: "https://www.printables.com/model/77", title: "Snowflake", thumbnailUrl: "https://x/y.jpg")
                                .queueRequest(queue: "q-christmas"))
        XCTAssertEqual(link?.kind, .link)
        XCTAssertEqual(link?.site, "printables")
        XCTAssertEqual(link?.queueId, "q-christmas")
        XCTAssertEqual(link?.needsPreparing, true)
    }

    func testAddingToAQueueThatDoesNotExistSaysSo() async {
        let (m, _) = await rich()
        let r = await m.add(AddToQueueRequest(queue: "gone", libraryId: "model-lighthouse"))
        XCTAssertNil(r)
        XCTAssertEqual(m.notice, "No such queue. Pull down to refresh your queues.")
    }

    // MARK: Managing the queues

    func testCreateEditOrderAndDeleteAQueue() async {
        let (m, _) = await rich()
        let id = await m.createQueue(name: "Gifts", printers: .printers(["a1", "k1-max"]))
        XCTAssertNotNil(id)
        XCTAssertEqual(m.queues.last?.name, "Gifts")
        XCTAssertEqual(m.queues.last?.printers, ["a1", "k1-max"])
        let renamed = await m.editQueue(id!, name: "Gifts 2026", printers: .all)
        XCTAssertTrue(renamed)
        XCTAssertEqual(m.queues.last?.name, "Gifts 2026")
        XCTAssertEqual(m.queues.last?.allPrinters, true)
        await m.orderQueues(from: IndexSet(integer: m.queues.count - 1), to: 0)
        XCTAssertEqual(m.queues.first?.id, id, "reordered: it is first, so it is the first offered to a free printer")
        let deleted = await m.deleteQueue(id!, moveTo: nil)
        XCTAssertTrue(deleted, "an empty queue deletes without a destination")
        XCTAssertFalse(m.queues.contains { $0.id == id })
    }

    /// A queue with jobs cannot just vanish: without a destination the hub refuses and says so, and nothing moves.
    /// MUTATION: in `MockHub.deleteQueue` drop the 409 guard; the first assertion fails (and a real hub would lose the jobs).
    func testDeletingAQueueWithJobsNeedsWhereTheyGo() async {
        let (m, _) = await rich()
        let refused = await m.deleteQueue("q-christmas", moveTo: nil)
        XCTAssertFalse(refused)
        XCTAssertTrue(m.notice?.contains("Choose a queue to move them to") == true, m.notice ?? "")
        XCTAssertTrue(m.queues.contains { $0.id == "q-christmas" })
        let ok = await m.deleteQueue("q-christmas", moveTo: "queue-all")
        XCTAssertTrue(ok)
        XCTAssertFalse(m.queues.contains { $0.id == "q-christmas" })
        XCTAssertEqual(m.sections.first { $0.id == "queue-all" }?.entries.suffix(2).map(\.id), ["q-tree", "q-snowflakes"],
                       "its jobs went to the end of the other queue, in order")
    }

    // MARK: The Printers card

    func testNextUpComesFromTheForecast() async {
        let (m, _) = await rich()
        let sv = m.nextUp(for: "sv08-max")
        XCTAssertEqual(sv?.entry.id, "q-tree", "the first job that printer would take, in his queue order")
        XCTAssertNotNil(sv?.doneBy)
        XCTAssertNil(m.nextUp(for: "a1"), "a printer with nothing next has no line")
        XCTAssertNil(m.nextUp(for: "no-such-printer"))
    }

    // MARK: An older hub

    func testAHubWithNoQueueSaysUpdateTheHubNotEmpty() async {
        let m = model(MockHub(ticking: false, queueUnavailable: true))
        await m.refresh()
        guard case .unavailable(let why) = m.phase else { return XCTFail("\(m.phase)") }
        XCTAssertTrue(why.contains("Update the hub"), why)
        XCTAssertTrue(m.entries.isEmpty)
        await m.moveEntry("x", toQueue: "y")
        XCTAssertEqual(m.notice, QueueText.hubTooOld, "a mutation the hub does not know says update the hub")
    }

    func testAHubWithQueuesButNoNamedQueueRoutesSaysUpdateTheHub() async {
        final class OldNamedHub: HubAPI, @unchecked Sendable {      // answers the whole-list queue, knows nothing newer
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
            func queue() async throws -> QueueSnapshot { QueueSnapshot(entries: [QueueEntry(id: "a", name: "A", sizeBytes: 1)]) }
        }
        let m = model(OldNamedHub())
        await m.refresh()
        XCTAssertEqual(m.sections.map(\.queue.name), ["Up next"], "the old screen: one section")
        await m.moveEntry("a", toQueue: "b")
        XCTAssertEqual(m.notice, QueueText.hubTooOld)
        let made = await m.createQueue(name: "X", printers: .all)
        XCTAssertNil(made)
        XCTAssertEqual(m.notice, QueueText.hubTooOld)
    }

    // MARK: Nothing here starts a print

    /// THE RULE: the queue never starts a print by itself. Refreshing, adding every kind of thing, moving, reordering, renaming,
    /// relinking, deleting a queue and removing a job make NO call to `startQueued`, even though a printer here is idle and has a
    /// job it could take. Only an explicit `start` (a tap) reaches it.
    /// MUTATION: make `QueueModel.moveEntry` (or `add`, or `refresh`) call `hub.startQueued(...)`; `startCalls` is then not empty.
    func testNothingButATapEverStartsAPrint() async {
        let (m, hub) = await rich()
        XCTAssertFalse(m.ready.isEmpty, "a printer IS free and has a job it could take: the temptation is real")
        await m.refresh()
        await m.refreshCandidates()
        _ = await m.add(ListSubject.library(id: "gcode-phone-stand", title: "p").queueRequest(queue: "queue-sv08-max"))
        _ = await m.add(AddToQueueRequest(name: "L.gcode", printerFile: .init(printer: "u1", path: "gcodes/L.gcode")))
        _ = await m.add(ListSubject.link(url: "https://makerworld.com/en/models/9", title: "T", thumbnailUrl: nil).queueRequest(queue: nil))
        await m.moveEntry("q-cable", toQueue: "queue-core-one")
        await m.move(from: IndexSet(integer: 1), to: 0, inQueue: "q-christmas")
        await m.rename(entry: "q-stand", to: "Stand")
        let q = await m.createQueue(name: "Z", printers: .all)
        _ = await m.editQueue(q!, name: "Z2", printers: nil)
        await m.orderQueues(from: IndexSet(integer: 0), to: 2)
        _ = await m.deleteQueue(q!, moveTo: nil)
        if let e = m.entries.first(where: { $0.id == "q-link" }) { await m.remove(e) }
        let none = await hub.startCalls
        XCTAssertEqual(none, [], "no start call came from anything but a tap")
        XCTAssertTrue(m.transfers.isEmpty)
        await m.start("q-cable", on: nil)
        let one = await hub.startCalls
        XCTAssertEqual(one, ["q-cable"], "the tap is the only thing that starts one")
    }

    /// A model or link is never startable, even by a tap: the hub refuses with "prepare it first".
    func testAModelRowCannotBeStarted() async {
        let (m, hub) = await rich()
        await m.start("q-snowflakes", on: "sv08-max")
        let calls = await hub.startCalls
        XCTAssertEqual(calls, ["q-snowflakes"], "the tap reached the hub")
        XCTAssertTrue(m.startProblems["q-snowflakes"]?.contains("has not been prepared yet") == true, m.startProblems["q-snowflakes"] ?? "")
        XCTAssertTrue(m.transfers.isEmpty)
    }
}

@MainActor
final class ListsModelTests: XCTestCase {
    private func model(_ hub: HubAPI) async -> ListsModel {
        let m = ListsModel()
        m.configure(hub: hub)
        await m.refresh()
        return m
    }

    func testTheListsLoadWithTheDefaultFirst() async {
        let m = await model(MockHub(ticking: false, richQueues: true))
        XCTAssertEqual(m.phase, .ready)
        XCTAssertEqual(m.lists.map(\.name), ["To print", "Christmas"])
        XCTAssertEqual(m.defaultList?.id, "list-to-print")
    }

    /// Adding puts the thing on the DEFAULT list when no list is named, says which, and says "already on" the second time.
    /// MUTATION: have `ListsModel.add` ignore `alreadyThere` (always `.added`); the second assertion fails.
    func testAddingToTheDefaultListAndTheSecondTimeBeingAlreadyThere() async {
        let m = await model(MockHub(ticking: false, richQueues: true))
        let s = ListSubject.library(id: "model-benchy-petg", title: "Benchy PETG")
        let first = await m.add(s)
        XCTAssertEqual(first, .added(listName: "To print"))
        XCTAssertEqual(first.message, "Added to To print.")
        let again = await m.add(s)
        XCTAssertEqual(again, .alreadyThere(listName: "To print"))
        XCTAssertEqual(m.defaultList?.items.filter { $0.libraryId == "model-benchy-petg" }.count, 1, "never twice")
    }

    func testAddingALinkToANewList() async {
        let m = await model(MockHub(ticking: false, richQueues: true))
        let r = await m.addToNewList(.link(url: "https://makerworld.com/en/models/5", title: "Turnip", thumbnailUrl: nil), named: "Halloween")
        XCTAssertEqual(r, .added(listName: "Halloween"))
        XCTAssertEqual(m.lists.last?.name, "Halloween")
        XCTAssertEqual(m.lists.last?.items.first?.title, "Turnip")
        XCTAssertEqual(m.lists.last?.items.first?.kind, .link)
    }

    /// The hub's reason for refusing to delete the main list is shown as it is, and the list stays.
    func testTheDefaultListCannotBeDeletedAndTheHubSaysWhy() async {
        let m = await model(MockHub(ticking: false, richQueues: true))
        await m.delete("list-to-print")
        XCTAssertEqual(m.notice, "To print is your main list, so it cannot be deleted. You can rename it, or delete another list.")
        XCTAssertTrue(m.lists.contains { $0.id == "list-to-print" })
        await m.delete("list-christmas")
        XCTAssertNil(m.notice)
        XCTAssertEqual(m.lists.map(\.id), ["list-to-print"])
    }

    func testRenameMoveRemoveAndReorder() async {
        let m = await model(MockHub(ticking: false, richQueues: true))
        await m.rename("list-christmas", to: "Xmas 2026")
        XCTAssertEqual(m.list("list-christmas")?.name, "Xmas 2026")
        await m.move(item: "li-benchy", from: "list-christmas", to: "list-to-print")
        XCTAssertEqual(m.list("list-to-print")?.items.last?.id, "li-benchy", "moved to the END of the other list")
        XCTAssertFalse(m.list("list-christmas")?.items.contains { $0.id == "li-benchy" } ?? true)
        await m.remove(item: "li-dragon", from: "list-to-print")
        XCTAssertFalse(m.list("list-to-print")?.items.contains { $0.id == "li-dragon" } ?? true)
        await m.moveItems(in: "list-to-print", from: IndexSet(integer: 0), to: 2)
        XCTAssertEqual(m.list("list-to-print")?.items.map(\.id), ["li-gridfinity", "li-lighthouse", "li-benchy"])
        await m.moveLists(from: IndexSet(integer: 1), to: 0)
        XCTAssertEqual(m.lists.first?.id, "list-christmas")
    }

    /// An older hub has no lists: say so, never "no lists". An add fails with the same words.
    /// MUTATION: map `HubError.notFound` to `lists = []; phase = .ready` in `ListsModel.refresh`; the phase assertion fails.
    func testAnOlderHubSaysUpdateTheHubAndIsNeverShownAsEmpty() async {
        let m = await model(MockHub(ticking: false, listsUnavailable: true))
        XCTAssertEqual(m.phase, .unavailable(ListsModel.hubTooOld))
        XCTAssertTrue(ListsModel.hubTooOld.contains("Update the PrinterPilot hub"))
        XCTAssertTrue(m.lists.isEmpty)
        let r = await m.add(.library(id: "model-benchy", title: "Benchy"))
        XCTAssertEqual(r, .failed(ListsModel.hubTooOld))
    }

    /// "Queue this" is a separate deliberate step: it queues the item (by Library id, or by link) and leaves the list as it was.
    func testQueueThisFromAListLeavesTheListAndStartsNothing() async throws {
        let hub = MockHub(ticking: false, richQueues: true)
        let lists = await model(hub)
        let queue = QueueModel(notifier: ReadyNotifier(post: { _, _ in }))
        queue.configure(hub: hub)
        await queue.refresh()
        let lighthouse = try XCTUnwrap(lists.list("list-to-print")?.items.first { $0.id == "li-lighthouse" })
        XCTAssertEqual(lighthouse.subject.libraryId, "model-lighthouse")
        let made = await queue.add(lighthouse.subject.queueRequest(queue: "queue-all"))
        XCTAssertEqual(made?.libraryId, "model-lighthouse")
        let dragon = try XCTUnwrap(lists.list("list-to-print")?.items.first { $0.id == "li-dragon" })
        XCTAssertNil(dragon.subject.libraryId)
        let link = await queue.add(dragon.subject.queueRequest(queue: "q-christmas"))
        XCTAssertEqual(link?.url, "https://makerworld.com/en/models/12345")
        await lists.refresh()
        XCTAssertEqual(lists.list("list-to-print")?.items.count, 3, "the list is untouched")
        let calls = await hub.startCalls
        XCTAssertEqual(calls, [])
    }

    /// Reordering items names the list and carries that list's items only (the request, not the mock).
    func testReorderingItemsSendsThatListsItemsInOrder() async throws {
        StubURLProtocol.reset()
        let hub = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
        let view = """
        {"lists":[{"id":"l1","name":"To print","default":true,"items":[{"id":"a","kind":"link","title":"A"},{"id":"b","kind":"link","title":"B"}]},
                  {"id":"l2","name":"Other","default":false,"items":[{"id":"z","kind":"link","title":"Z"}]}]}
        """
        StubURLProtocol.handler = { _, _ in .init(200, view) }
        let m = await model(hub)
        await m.moveItems(in: "l1", from: IndexSet(integer: 1), to: 0)
        let put = try XCTUnwrap(StubURLProtocol.seen.last)
        XCTAssertEqual(put.request.httpMethod, "PUT")
        XCTAssertEqual(put.request.url?.path, "/v1/lists/l1/items/order")
        XCTAssertEqual(StubURLProtocol.json(put.body)["order"] as? [String], ["b", "a"], "only list l1's items")
    }
}

// MARK: - Site pages and the editor

final class SiteAndEditorLogicTests: XCTestCase {
    func testWhichPagesAreAModelsPage() {
        XCTAssertTrue(SitePageInfo.isModelPage(URL(string: "https://makerworld.com/en/models/12345-articulated-dragon")))
        XCTAssertTrue(SitePageInfo.isModelPage(URL(string: "https://www.printables.com/model/777-snowflake")))
        XCTAssertFalse(SitePageInfo.isModelPage(URL(string: "https://makerworld.com/en/search/models?keyword=dragon")), "a search is not a model")
        XCTAssertFalse(SitePageInfo.isModelPage(URL(string: "https://makerworld.com/en")))
        XCTAssertFalse(SitePageInfo.isModelPage(URL(string: "https://example.com/models/1")), "not one of the two sites")
        XCTAssertFalse(SitePageInfo.isModelPage(nil))
    }

    func testThePageBecomesAListSubjectWithTheSitesTailCutOff() {
        let s = SitePageInfo.subject(url: URL(string: "https://makerworld.com/en/models/1")!, title: "Dragon - MakerWorld", thumbnail: "https://x/y.jpg")
        XCTAssertEqual(s.title, "Dragon")
        XCTAssertEqual(s.url, "https://makerworld.com/en/models/1")
        XCTAssertEqual(s.thumbnailUrl, "https://x/y.jpg")
        XCTAssertNil(s.libraryId)
        XCTAssertEqual(SitePageInfo.subject(url: URL(string: "https://www.printables.com/model/1")!, title: nil, thumbnail: nil).title, "Printables")
    }

    /// A queue that feeds no printer would never be offered to one, so the editor will not save it.
    /// MUTATION: return `.printers([])` instead of nil in `QueueEditorLogic.links` when nothing is chosen; the first assertion fails.
    func testTheQueueEditorNeedsAtLeastOnePrinterOrAll() {
        XCTAssertNil(QueueEditorLogic.links(all: false, selected: [], printerOrder: ["a", "b"]))
        XCTAssertEqual(QueueEditorLogic.links(all: true, selected: [], printerOrder: ["a"]), .all)
        XCTAssertEqual(QueueEditorLogic.links(all: false, selected: ["b", "a"], printerOrder: ["a", "b", "c"]), .printers(["a", "b"]),
                       "in the order his printers are listed, whatever order he tapped them")
        XCTAssertFalse(QueueEditorLogic.canSave(name: "  ", all: true, selected: []))
        XCTAssertFalse(QueueEditorLogic.canSave(name: "X", all: false, selected: []))
        XCTAssertTrue(QueueEditorLogic.canSave(name: "X", all: false, selected: ["a"]))
    }

    func testQueuePickerOffersThePrintersOwnQueueFirst() {
        let qs = [QueueInfo(id: "xmas", name: "Xmas", printers: ["a", "b"]), QueueInfo(id: "own", name: "A", printers: ["a"]),
                  QueueInfo(id: "all", name: "All", allPrinters: true), QueueInfo(id: "other", name: "B", printers: ["b"])]
        XCTAssertEqual(QueuePickerSheet.choices(qs, feeding: "a").map(\.id), ["own", "xmas", "all"], "only queues that feed it, its own first")
        XCTAssertEqual(QueuePickerSheet.choices(qs, feeding: nil).map(\.id), ["xmas", "own", "all", "other"], "no printer named: every queue, his order")
    }

    func testListCounts() {
        XCTAssertEqual(ListsLogic.countText(0), "Empty")
        XCTAssertEqual(ListsLogic.countText(1), "1 model")
        XCTAssertEqual(ListsLogic.countText(4), "4 models")
    }
}

/// The named-queue view shared with `QueuesListsDecodingTests` (that file's `richView` is file-private).
private let richView = """
{"queues":[
   {"id":"q-xmas","name":"Christmas batch","printers":["sv08-max","u1"],"all_printers":false,"entry_ids":["e-tree","e-snow"],"implicit":false},
   {"id":"queue-all","name":"All printers","printers":"all","all_printers":true,"entry_ids":["e-link"],"implicit":true}],
 "entries":[
   {"id":"e-link","name":"Articulated dragon","size_bytes":0,"kind":"link","queue_id":"queue-all","startable":false,"url":"https://makerworld.com/en/models/12345"},
   {"id":"e-tree","name":"Christmas tree","size_bytes":5400000,"kind":"file","queue_id":"q-xmas","startable":true},
   {"id":"e-snow","name":"Snowflake coasters","size_bytes":0,"kind":"model","queue_id":"q-xmas","startable":false,"library_id":"model-1"}],
 "ready":[]}
"""
