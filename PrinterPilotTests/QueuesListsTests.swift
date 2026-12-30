import XCTest
@testable import PrinterPilot

// Named queues and lists (docs/HUB-API-CONTRACT.md, "Named queues, adding from anywhere, the plan" and "Lists"). The rules
// pinned here:
//  * every field the hub could leave out decodes to a default, so an older hub does not break the screen, and a hub that does
//    not have the routes says "update the hub" instead of showing an empty list;
//  * the Jobs tab is one section per queue, in HIS queue order, and nothing is ever dropped from the screen;
//  * a reorder names ONE queue and carries only its jobs;
//  * a just-prepared file is added with `replaces`, so it takes the model row's place;
//  * NOTHING in this feature starts a print: only an explicit `start` reaches `startQueued`.

private func decode<T: Decodable>(_ t: T.Type, _ json: String) throws -> T {
    try HubCoding.decode(t, from: Data(json.utf8))
}

/// A named-queue view exactly as hub/printerpilot_hub/print_queue.py + queue_plan.py produce it.
private let richView = """
{"queues":[
   {"id":"q-xmas","name":"Christmas batch","printers":["sv08-max","u1"],"all_printers":false,"entry_ids":["e-tree","e-snow"],"implicit":false},
   {"id":"queue-sv08","name":"SV08 Max","printers":["sv08-max"],"all_printers":false,"entry_ids":[],"implicit":true},
   {"id":"queue-all","name":"All printers","printers":"all","all_printers":true,"entry_ids":["e-link"],"implicit":true}],
 "entries":[
   {"id":"e-link","name":"Articulated dragon","size_bytes":0,"kind":"link","queue_id":"queue-all","startable":false,
    "url":"https://makerworld.com/en/models/12345","site":"makerworld","thumbnail_url":"https://x/y.jpg",
    "plan":{"printer_id":null,"printer_name":null,"time_s":null,"grams":null,"needs":"Needs downloading and preparing for a printer first.","warnings":[]}},
   {"id":"e-tree","name":"Christmas tree","size_bytes":5400000,"kind":"file","queue_id":"q-xmas","startable":true,"target_printer":null,
    "plan":{"printer_id":"sv08-max","printer_name":"SV08 Max","time_s":7800,"time_basis":"The slicer's estimate.","grams":148.2,
            "starts_at":"2025-06-17T10:00:00Z","done_at":"2025-06-17T12:10:00Z",
            "colours":{"rows":[{"need":{"hex":"#1E7B3C","type":"PLA"},"slot":0,"loaded":{"hex":"#1B6B38","type":"PLA","name":"Green"},"match":{"band":"good"}},
                               {"need":{"hex":"#C8102E","type":"PLA"},"slot":null,"loaded":null,"match":null}],
                       "warning":"Needs 2 colours; SV08 Max has 1 loaded.","note":null},
            "fit":null,"filament":{"verdict":"tight","sentence":"Green PLA is tight for this job."},"needs":null,
            "warnings":["Needs 2 colours; SV08 Max has 1 loaded.","Green PLA is tight for this job."]}},
   {"id":"e-snow","name":"Snowflake coasters","size_bytes":0,"kind":"model","queue_id":"q-xmas","startable":false,"library_id":"model-1",
    "plan":{"printer_id":"sv08-max","printer_name":"SV08 Max","needs":"Needs preparing for SV08 Max first.","warnings":[]}}],
 "ready":[{"printer_id":"sv08-max","printer_name":"SV08 Max","entry_id":"e-tree","entry_name":"Christmas tree",
           "message":"SV08 Max is free. Start Christmas tree?","queue_id":"q-xmas","queue_name":"Christmas batch"}],
 "forecast":{"queues":[{"queue_id":"q-xmas","done_by":"2025-06-17T12:10:00Z","unknown":1,"note":"1 job has no time yet, so the finish is not known."},
                       {"queue_id":"queue-sv08","done_by":null,"timed_done_by":"2025-06-17T11:00:00Z","unknown":0,"note":null}],
             "printers":[{"printer_id":"sv08-max","entry_ids":["e-tree"],"next_entry_id":"e-tree","done_by":"2025-06-17T12:10:00Z","note":null}],
             "basis":"Times assume each job starts the moment the one before it finishes.","as_of":"2025-06-17T09:00:00Z"}}
"""

final class QueuesListsDecodingTests: XCTestCase {
    /// MUTATION: in `QueueInfo.init(from:)` drop the `"all"` branch (so a queue linked to all printers decodes with no printers
    /// and `allPrinters == false`) and `testNamedQueueViewDecodes` fails on the All printers queue.
    func testNamedQueueViewDecodes() throws {
        let s = try decode(QueueSnapshot.self, richView)
        XCTAssertEqual(s.queues.map(\.name), ["Christmas batch", "SV08 Max", "All printers"], "his order is kept")
        XCTAssertEqual(s.queues[0].printers, ["sv08-max", "u1"])
        XCTAssertFalse(s.queues[0].allPrinters)
        XCTAssertTrue(s.queues[2].allPrinters, "\"printers\":\"all\" means every printer")
        XCTAssertEqual(s.queues[2].printers, [])
        XCTAssertTrue(try decode(QueueInfo.self, #"{"id":"x","name":"X","printers":"all"}"#).allPrinters, "the word alone is enough")
        let tree = try XCTUnwrap(s.entries.first { $0.id == "e-tree" })
        XCTAssertEqual(tree.kind, .file)
        XCTAssertEqual(tree.queueId, "q-xmas")
        XCTAssertEqual(tree.plan?.printerName, "SV08 Max")
        XCTAssertEqual(tree.plan?.timeS, 7800)
        XCTAssertEqual(tree.plan?.grams ?? 0, 148.2, accuracy: 0.01)
        XCTAssertEqual(tree.plan?.colours?.rows.count, 2)
        XCTAssertNil(tree.plan?.colours?.rows[1].loaded, "a colour with nothing loaded for it")
        XCTAssertEqual(tree.plan?.allWarnings.count, 2)
        let snow = try XCTUnwrap(s.entries.first { $0.id == "e-snow" })
        XCTAssertEqual(snow.kind, .model)
        XCTAssertTrue(snow.needsPreparing)
        XCTAssertFalse(snow.startable)
        XCTAssertEqual(snow.libraryId, "model-1")
        let link = try XCTUnwrap(s.entries.first { $0.id == "e-link" })
        XCTAssertEqual(link.kind, .link)
        XCTAssertEqual(link.url, "https://makerworld.com/en/models/12345")
        XCTAssertEqual(s.ready.first?.queueName, "Christmas batch")
        XCTAssertEqual(s.forecast?.queues.first?.unknown, 1)
        XCTAssertNotNil(s.forecast?.queues.first?.doneBy)
        XCTAssertNil(s.forecast?.queues[1].doneBy, "null done_by stays nil: the hub could not say")
        XCTAssertNotNil(s.forecast?.queues[1].timedDoneBy, "timed_done_by decodes; absent it is nil (queue 0)")
        XCTAssertNil(s.forecast?.queues[0].timedDoneBy)
        XCTAssertEqual(s.forecast?.printers.first?.nextEntryId, "e-tree")
        XCTAssertEqual(s.forecast?.basis, "Times assume each job starts the moment the one before it finishes.")
    }

    /// The payload from before named queues: no queues, no forecast, no kinds, no plan. Everything defaults, and it is NOT an error.
    /// MUTATION: make `QueueEntry.init(from:)` `decode` (not `decodeIfPresent`) the `kind` key and this throws.
    func testAnOldHubPayloadDecodesWithDefaults() throws {
        let s = try decode(QueueSnapshot.self, """
        {"entries":[{"id":"a","name":"Owl.gcode","size_bytes":9,"target_printer":"sv08-max"}],"ready":[]}
        """)
        XCTAssertEqual(s.queues, [])
        XCTAssertNil(s.forecast)
        let e = s.entries[0]
        XCTAssertEqual(e.kind, .file)
        XCTAssertTrue(e.startable, "an old hub's rows are all startable files")
        XCTAssertEqual(e.queueId, "")
        XCTAssertNil(e.plan)
        XCTAssertFalse(e.needsPreparing)
    }

    func testAnUnknownKindIsAFileNotAnError() throws {
        let e = try decode(QueueEntry.self, #"{"id":"a","name":"A","kind":"hologram"}"#)
        XCTAssertEqual(e.kind, .file)
    }

    func testAPlanWithOnlySomeFieldsDecodes() throws {
        let p = try decode(EntryPlan.self, #"{"time_s":600}"#)
        XCTAssertEqual(p.timeS, 600)
        XCTAssertNil(p.printerName)
        XCTAssertEqual(p.warnings, [])
        XCTAssertNil(QueueText.timeAndWeight(EntryPlan(timeS: nil, grams: nil)), "no time and no weight: nothing to say")
    }

    func testListsDecodeAndCreatedIsEitherAListIdOrABool() throws {
        let s = try decode(ListsSnapshot.self, """
        {"lists":[{"id":"l1","name":"To print","default":true,"items":[
            {"id":"i1","kind":"library","added_at":"2025-06-17T09:00:00Z","picture_url":"/v1/lists/l1/items/i1/picture",
             "title":"Tall lighthouse","detail":"3MF","missing":false,"library_id":"m1","path":"x.3mf"},
            {"id":"i2","kind":"link","picture_url":null,"title":"Dragon","detail":"MakerWorld","missing":false,
             "url":"https://makerworld.com/en/models/1","site":"makerworld"}]},
          {"id":"l2","name":"Christmas","default":false,"items":[]}],"created":"l2"}
        """)
        XCTAssertEqual(s.lists.map(\.name), ["To print", "Christmas"])
        XCTAssertTrue(s.lists[0].isDefault)
        XCTAssertEqual(s.lists[0].items.map(\.kind), [.library, .link])
        XCTAssertEqual(s.lists[0].items[0].libraryId, "m1")
        XCTAssertNil(s.lists[0].items[1].pictureUrl)
        XCTAssertEqual(s.createdListId, "l2")
        let dup = try decode(ListsSnapshot.self, #"{"lists":[],"item":"i1","created":false}"#)
        XCTAssertTrue(dup.alreadyThere, "created:false = it was already on that list")
        XCTAssertNil(dup.createdListId)
        let fresh = try decode(ListsSnapshot.self, #"{"lists":[],"item":"i9","created":true}"#)
        XCTAssertFalse(fresh.alreadyThere)
        XCTAssertEqual(try decode(ListsSnapshot.self, "{}").lists, [], "a bare answer is an empty view, decoded")
    }

    /// An item with nothing but an id still decodes; a missing model is flagged.
    func testAListItemWithFewFieldsDecodes() throws {
        let i = try decode(ListItem.self, #"{"id":"x","kind":"library","missing":true}"#)
        XCTAssertTrue(i.missing)
        XCTAssertEqual(i.title, "")
        XCTAssertEqual(try decode(ListItem.self, #"{"id":"y","kind":"newkind"}"#).kind, .link)
    }
}

final class QueueSectionsTests: XCTestCase {
    private func e(_ id: String, _ q: String = "") -> QueueEntry { QueueEntry(id: id, name: id, sizeBytes: 1, queueId: q) }

    /// One section per queue, in the QUEUES' order (not the entries'), each holding its own jobs in print order.
    /// MUTATION: in `QueueSections.group` iterate `entries` instead of each queue's `entryIds`, or sort queues by name, and the
    /// section order / job order assertions fail.
    func testSectionsFollowTheQueueOrderAndEachQueuesPrintOrder() {
        let queues = [QueueInfo(id: "b", name: "B", entryIds: ["b2", "b1"]), QueueInfo(id: "a", name: "A", entryIds: ["a1"])]
        let entries = [e("a1", "a"), e("b1", "b"), e("b2", "b")]
        let s = QueueSections.group(queues: queues, entries: entries)
        XCTAssertEqual(s.map(\.id), ["b", "a"], "his queue order, not alphabetical and not the entries' order")
        XCTAssertEqual(s[0].entries.map(\.id), ["b2", "b1"], "print order comes from entry_ids")
        XCTAssertEqual(s[1].entries.map(\.id), ["a1"])
    }

    func testAnEmptyQueueStillGetsASection() {
        let s = QueueSections.group(queues: [QueueInfo(id: "a", name: "A"), QueueInfo(id: "b", name: "B", entryIds: ["x"])],
                                    entries: [e("x", "b")])
        XCTAssertEqual(s.map(\.id), ["a", "b"])
        XCTAssertTrue(s[0].entries.isEmpty)
    }

    /// A job no queue mentions is shown in a last section. Nothing is ever hidden from the screen.
    /// MUTATION: delete the `orphans` block in `QueueSections.group` and this fails.
    func testAJobNoQueueMentionsIsStillShown() {
        let s = QueueSections.group(queues: [QueueInfo(id: "a", name: "A", entryIds: ["a1"])], entries: [e("a1", "a"), e("lost", "gone")])
        XCTAssertEqual(s.last?.entries.map(\.id), ["lost"])
        XCTAssertEqual(s.flatMap(\.entries).count, 2)
    }

    func testAHubWithNoNamedQueuesIsOneUpNextSection() {
        let s = QueueSections.group(queues: [], entries: [e("a"), e("b")])
        XCTAssertEqual(s.count, 1)
        XCTAssertEqual(s[0].queue.name, "Up next")
        XCTAssertEqual(s[0].entries.map(\.id), ["a", "b"])
        XCTAssertEqual(QueueSections.group(queues: [], entries: []), [])
    }

    func testRowsCarryingOnlyTheirQueueIdFallBackToIt() {
        let s = QueueSections.group(queues: [QueueInfo(id: "a", name: "A")], entries: [e("1", "a"), e("2", "a")])
        XCTAssertEqual(s[0].entries.map(\.id), ["1", "2"])
    }
}

final class QueueWordsForQueuesTests: XCTestCase {
    private func p(_ id: String, _ name: String) -> Printer {
        var x = Fixtures.printer(state: .idle); x.id = id; x.name = name; return x
    }
    private let now = Date(timeIntervalSince1970: 1_790_000_000)

    /// A queue whose caption would repeat its own name has NO caption ("SV08 Max" over "SV08 Max" on the live app).
    /// MUTATION: return `feeds(...)` unconditionally from `feedsLine` (all the nil cases go red); compare case-sensitively or
    /// without trimming (the third and fourth go red).
    func testFeedsLineIsNilWhenItWouldRepeatTheName() {
        let ps = [p("sv", "SV08 Max"), p("two", "SV08 Two")]
        XCTAssertNil(QueueText.feedsLine(QueueInfo(id: "a", name: "SV08 Max", printers: ["sv"]), printers: ps))
        XCTAssertNil(QueueText.feedsLine(QueueInfo(id: "a", name: "All printers", allPrinters: true), printers: ps))
        XCTAssertNil(QueueText.feedsLine(QueueInfo(id: "a", name: "sv08 MAX", printers: ["sv"]), printers: ps), "case-insensitive")
        XCTAssertNil(QueueText.feedsLine(QueueInfo(id: "a", name: "  SV08 Max ", printers: ["sv"]), printers: ps), "trimmed")
        XCTAssertEqual(QueueText.feedsLine(QueueInfo(id: "a", name: "Evening", printers: ["sv"]), printers: ps), "SV08 Max")
        XCTAssertEqual(QueueText.feedsLine(QueueInfo(id: "a", name: "SV08 Max", printers: ["sv", "two"]), printers: ps), "SV08 Max, SV08 Two",
                       "a different caption is kept")
        XCTAssertEqual(QueueText.feedsLine(QueueInfo(id: "a", name: "Evening", allPrinters: true), printers: ps), "All printers")
    }

    /// The header draws no caption line for such a queue. MUTATION: revert `QueueSectionHeader` to `Text(QueueText.feeds(...))`.
    @MainActor func testTheHeaderDrawsNoRepeatedCaption() async {
        let ps = [p("sv", "SV08 Max")]
        func ids(_ q: QueueInfo) async -> Set<String> {
            let section = QueueSection(queue: q, entries: [])
            return HostedUI.ids(await HostedUI.identifiers(in: QueueSectionHeader(section: section, printers: ps, forecast: nil)))
        }
        let same = await ids(QueueInfo(id: "a", name: "SV08 Max", printers: ["sv"]))
        XCTAssertTrue(same.contains("queueHeader-a")); XCTAssertFalse(same.contains("queueFeeds-a"))
        let different = await ids(QueueInfo(id: "b", name: "Evening", printers: ["sv"]))
        XCTAssertTrue(different.contains("queueFeeds-b"))
    }

    /// ALL FOUR places that draw the caption go through `feedsLine`: the Jobs header, Manage queues, the queue picker and the
    /// Add to queue sheet. MUTATION: put `QueueText.feeds(` back at any one of them.
    func testNoScreenDrawsTheRawCaption() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        for f in ["QueueSectionViews", "ManageQueuesSheet", "QueuePickerSheet", "AddToQueueSheet"] {
            let s = try String(contentsOf: root.appendingPathComponent("PrinterPilot/Features/Queue/\(f).swift"), encoding: .utf8)
            XCTAssertTrue(s.contains("QueueText.feedsLine("), "\(f) must use feedsLine")
            XCTAssertFalse(s.contains("QueueText.feeds("), "\(f) draws the raw caption")
        }
    }

    /// MUTATION: return `q.printers.joined` without the `allPrinters` check, or print ids instead of names; the three cases fail.
    func testWhichPrintersAQueueFeeds() {
        let ps = [p("sv", "SV08 Max"), p("two", "SV08 Two")]
        XCTAssertEqual(QueueText.feeds(QueueInfo(id: "a", name: "A", printers: ["sv"]), printers: ps), "SV08 Max")
        XCTAssertEqual(QueueText.feeds(QueueInfo(id: "a", name: "A", printers: ["sv", "two"]), printers: ps), "SV08 Max, SV08 Two")
        XCTAssertEqual(QueueText.feeds(QueueInfo(id: "a", name: "A", allPrinters: true), printers: ps), "All printers")
        XCTAssertEqual(QueueText.feeds(QueueInfo(id: "a", name: "A"), printers: ps), "No printers")
    }

    /// "Everything done by <time>" from forecast.queues, or the hub's own note when it could not say; an empty queue says nothing.
    /// MUTATION: return the time even when `doneBy` is nil (force-unwrap a made-up date), or skip the note branch; fails.
    func testEverythingDoneByUsesTheForecastOrItsNote() {
        let q = QueueInfo(id: "q", name: "Q", entryIds: ["a"])
        let done = QueueForecast(queues: [.init(queueId: "q", doneBy: now.addingTimeInterval(3600))])
        XCTAssertTrue(QueueText.doneBy(queue: q, forecast: done, now: now)?.hasPrefix("Everything done by ") == true)
        let unknown = QueueForecast(queues: [.init(queueId: "q", doneBy: nil, unknown: 1, note: "1 job has no time yet, so the finish is not known.")])
        XCTAssertEqual(QueueText.doneBy(queue: q, forecast: unknown, now: now), "1 job has no time yet, so the finish is not known.")
        let partial = QueueForecast(queues: [.init(queueId: "q", doneBy: nil, timedDoneBy: now.addingTimeInterval(3600), unknown: 1,
                                                   note: "Not counting 1 job not prepared or not timed yet.")])
        let text = QueueText.doneBy(queue: q, forecast: partial, now: now) ?? ""
        XCTAssertTrue(text.hasPrefix("Done by ") && text.hasSuffix(". Not counting 1 job not prepared or not timed yet."), text)
        XCTAssertNil(QueueText.doneBy(queue: QueueInfo(id: "q", name: "Q"), forecast: done, now: now), "an empty queue is done by nothing")
        XCTAssertNil(QueueText.doneBy(queue: q, forecast: nil, now: now))
    }

    func testTimeAndWeightNameThePrinterThatWouldTakeIt() {
        let plan = EntryPlan(printerName: "SV08 Max", timeS: 7800, grams: 148.2)
        XCTAssertEqual(QueueText.timeAndWeight(plan), "2h 10m, 148 g on SV08 Max")
    }

    func testTheNextUpLine() {
        let e = QueueEntry(id: "e", name: "Christmas_tree.gcode", sizeBytes: 1)
        XCTAssertEqual(QueueText.nextUp(e, doneBy: nil, now: now), "Ready to print: Christmas tree")
        XCTAssertTrue(QueueText.nextUp(e, doneBy: now.addingTimeInterval(600), now: now).contains(", done by "))
        // A refused job at the head: its reason, never a finish time (UX sweep).
        var stuck = e
        stuck.stuck = .init(reason: "The printer refused it.", fix: "Try again", fixAction: "retry")
        let line = QueueText.nextUp(stuck, doneBy: now.addingTimeInterval(600), now: now)
        XCTAssertEqual(line, "Ready to print: Christmas tree, can't start yet: The printer refused it.")
        XCTAssertFalse(line.contains("done by"))
    }

    func testWhatAModelOrLinkNeeds() {
        let m = QueueEntry(id: "m", name: "M", sizeBytes: 0, kind: .model)
        XCTAssertEqual(QueueText.whatItNeeds(m), "Needs preparing for a printer first.")
        var withSentence = m; withSentence.plan = EntryPlan(needs: "Needs preparing for SV08 Max first.")
        XCTAssertEqual(QueueText.whatItNeeds(withSentence), "Needs preparing for SV08 Max first.", "the hub's own sentence wins")
        XCTAssertNil(QueueText.whatItNeeds(QueueEntry(id: "f", name: "F", sizeBytes: 1)), "a file needs nothing")
    }
}

// MARK: - The requests that go over the wire

final class QueueRoutesTests: XCTestCase {
    /// A scoped reorder names the queue and carries exactly that queue's ids.
    /// MUTATION: build `QueueOrderRequest(order: order)` without `queue:` in `QueueRoutes.reorder`; `queue` is then missing.
    func testAScopedReorderNamesOneQueue() {
        let c = QueueRoutes.reorder(["b", "a"], queueId: "q-xmas")
        XCTAssertEqual(c.method, "PUT"); XCTAssertEqual(c.path, "/v1/queue/order")
        XCTAssertEqual(c.json?["queue"] as? String, "q-xmas")
        XCTAssertEqual(c.json?["order"] as? [String], ["b", "a"])
    }

    func testQueueManagementRoutes() {
        let make = QueueRoutes.createQueue(name: "Christmas batch", printers: .printers(["sv", "u1"]))
        XCTAssertEqual(make.method, "POST"); XCTAssertEqual(make.path, "/v1/queues")
        XCTAssertEqual(make.json?["name"] as? String, "Christmas batch")
        XCTAssertEqual(make.json?["printers"] as? [String], ["sv", "u1"])
        XCTAssertEqual(QueueRoutes.createQueue(name: "X", printers: .all).json?["printers"] as? String, "all")
        let edit = QueueRoutes.editQueue(id: "q", name: nil, printers: .all)
        XCTAssertEqual(edit.method, "PATCH"); XCTAssertEqual(edit.path, "/v1/queues/q")
        XCTAssertNil(edit.json?["name"], "an unchanged name is not sent")
        XCTAssertEqual(edit.json?["printers"] as? String, "all")
        XCTAssertEqual(QueueRoutes.orderQueues(["b", "a"]).path, "/v1/queues/order")
        XCTAssertEqual(QueueRoutes.orderQueues(["b", "a"]).json?["order"] as? [String], ["b", "a"])
        let del = QueueRoutes.deleteQueue(id: "q", moveTo: "other")
        XCTAssertEqual(del.method, "DELETE"); XCTAssertEqual(del.path, "/v1/queues/q"); XCTAssertEqual(del.query, ["move_to": "other"])
        XCTAssertEqual(QueueRoutes.deleteQueue(id: "q", moveTo: nil).query, [:])
        let move = QueueRoutes.editEntry(id: "e", QueueEntryEdit(queue: "q2"))
        XCTAssertEqual(move.method, "PATCH"); XCTAssertEqual(move.path, "/v1/queue/e")
        XCTAssertEqual(move.json?["queue"] as? String, "q2"); XCTAssertNil(move.json?["name"])
    }

    func testAddFromAnywhereRequestShapes() {
        let lib = QueueRoutes.add(ListSubject.library(id: "m1", title: "Lighthouse").queueRequest(queue: "q1")).json
        XCTAssertEqual(lib?["library_id"] as? String, "m1"); XCTAssertEqual(lib?["queue"] as? String, "q1")
        XCTAssertNil(lib?["url"])
        let link = QueueRoutes.add(ListSubject.link(url: "https://makerworld.com/en/models/1", title: "Dragon", thumbnailUrl: "https://x/y.jpg")
                                    .queueRequest(queue: nil)).json
        XCTAssertEqual(link?["url"] as? String, "https://makerworld.com/en/models/1")
        XCTAssertEqual(link?["title"] as? String, "Dragon"); XCTAssertEqual(link?["thumbnail_url"] as? String, "https://x/y.jpg")
        XCTAssertNil(link?["queue"], "no queue chosen: the hub's default")
        let pf = QueueRoutes.add(AddToQueueRequest(name: "Lamp.gcode", queue: "q-u1", printerFile: .init(printer: "u1", path: "gcodes/Lamp.gcode"))).json
        XCTAssertEqual((pf?["printer_file"] as? [String: Any])?["printer"] as? String, "u1")
        XCTAssertEqual((pf?["printer_file"] as? [String: Any])?["path"] as? String, "gcodes/Lamp.gcode")
        let rep = QueueRoutes.add(AddToQueueRequest(adaptJob: "job9", name: "Coasters", replaces: "e-snow")).json
        XCTAssertEqual(rep?["adapt_job"] as? String, "job9"); XCTAssertEqual(rep?["replaces"] as? String, "e-snow")
    }

    func testListRoutes() {
        XCTAssertEqual(ListRoutes.all().path, "/v1/lists")
        XCTAssertEqual(ListRoutes.create(name: "Gifts").json?["name"] as? String, "Gifts")
        XCTAssertEqual(ListRoutes.rename(id: "l", name: "G").method, "PATCH")
        XCTAssertEqual(ListRoutes.delete(id: "l").method, "DELETE")
        XCTAssertEqual(ListRoutes.order(["b", "a"]).path, "/v1/lists/order")
        let add = ListRoutes.add(id: "l", ListSubject.library(id: "m1", title: "x").listRequest)
        XCTAssertEqual(add.path, "/v1/lists/l/items"); XCTAssertEqual(add.json?["library_id"] as? String, "m1")
        let addLink = ListRoutes.add(id: "l", ListSubject.link(url: "https://www.printables.com/model/1", title: "T", thumbnailUrl: nil).listRequest)
        XCTAssertEqual(addLink.json?["url"] as? String, "https://www.printables.com/model/1"); XCTAssertNil(addLink.json?["library_id"])
        let mv = ListRoutes.move(id: "l", item: "i", to: "l2")
        XCTAssertEqual(mv.path, "/v1/lists/l/items/i"); XCTAssertEqual(mv.json?["list"] as? String, "l2")
        XCTAssertEqual(ListRoutes.orderItems(id: "l", ["b", "a"]).path, "/v1/lists/l/items/order")
        XCTAssertEqual(ListRoutes.remove(id: "l", item: "i").method, "DELETE")
    }

    /// The prepared file takes the model row's place: the request carries `replaces`. An ordinary add does not.
    /// MUTATION: return nil (or drop `replaces:`) in `AdaptQueueing.replacementRequest`; both assertions fail.
    func testAPreparedFileIsAddedWithReplaces() {
        let r = AdaptQueueing.replacementRequest(jobId: "job9", name: "Coasters", replaces: "e-snow")
        XCTAssertEqual(r?.replaces, "e-snow")
        XCTAssertEqual(r?.adaptJob, "job9")
        XCTAssertNil(AdaptQueueing.replacementRequest(jobId: "job9", name: "Coasters", replaces: nil), "no row to replace: the ordinary add")
    }
}

// MARK: - The clients: these reach the hub, over HTTP and over the relay

final class QueueClientRoutesTests: XCTestCase {
    private func http() -> HubAPI {
        StubURLProtocol.reset()
        return HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
    }

    /// Each new call, made THROUGH `HubAPI` as every screen makes it, reaches the hub and not the "hub too old" default.
    /// MUTATION: delete `func reorderQueue(_ order: [String], queueId: String)` from `protocol HubAPI` (leaving the extension default)
    /// and the reorder assertion fails: the default answers notFound and the hub never sees the request.
    func testEveryNewCallReachesTheHubOverHTTP() async throws {
        let h = http()
        StubURLProtocol.handler = { r, _ in
            r.url?.path.hasPrefix("/v1/lists") == true ? .init(200, #"{"lists":[]}"#) : .init(200, #"{"entries":[],"ready":[],"queues":[]}"#)
        }
        _ = try await h.editQueueEntry(id: "e", QueueEntryEdit(queue: "q"))
        _ = try await h.reorderQueue(["a"], queueId: "q")
        _ = try await h.createQueue(name: "N", printers: .all)
        _ = try await h.editQueue(id: "q", name: "M", printers: nil)
        _ = try await h.deleteQueue(id: "q", moveTo: "r")
        _ = try await h.orderQueues(["a"])
        _ = try await h.lists()
        _ = try await h.createList(name: "G")
        _ = try await h.renameList(id: "l", name: "H")
        _ = try await h.deleteList(id: "l")
        _ = try await h.orderLists(["l"])
        _ = try await h.addToList(id: "l", ListAddRequest(libraryId: "m"))
        _ = try await h.removeFromList(id: "l", item: "i")
        _ = try await h.moveListItem(id: "l", item: "i", to: "l2")
        _ = try await h.orderListItems(id: "l", ["i"])
        let seen = StubURLProtocol.seen.map { "\($0.request.httpMethod ?? "") \($0.request.url?.path ?? "")" }
        XCTAssertEqual(seen, [
            "PATCH /v1/queue/e", "PUT /v1/queue/order", "POST /v1/queues", "PATCH /v1/queues/q", "DELETE /v1/queues/q",
            "PUT /v1/queues/order", "GET /v1/lists", "POST /v1/lists", "PATCH /v1/lists/l", "DELETE /v1/lists/l",
            "PUT /v1/lists/order", "POST /v1/lists/l/items", "DELETE /v1/lists/l/items/i", "PATCH /v1/lists/l/items/i",
            "PUT /v1/lists/l/items/order"])
        XCTAssertEqual(StubURLProtocol.seen[4].request.url?.query, "move_to=r", "the delete carries where the jobs go")
        XCTAssertEqual(StubURLProtocol.json(StubURLProtocol.seen[1].body)["queue"] as? String, "q", "the reorder names its queue")
    }

    /// A hub without the routes says "update the hub" (notFound), never an empty list. A hub that answers with WORDS is
    /// the hub talking, and its sentence is kept.
    /// MUTATION: make `HTTPHubClient.listResult` map every 404 to ListFailure (or to an empty snapshot); the first assertion fails.
    func testAnOlderHubIsNotFoundAndARefusalKeepsItsWords() async {
        let h = http()
        StubURLProtocol.handler = { _, _ in .init(404, "404: Not Found") }
        do { _ = try await h.lists(); XCTFail("must throw") } catch HubError.notFound {} catch { XCTFail("\(error)") }
        do { _ = try await h.createQueue(name: "x", printers: .all); XCTFail("must throw") } catch HubError.notFound {} catch { XCTFail("\(error)") }
        StubURLProtocol.handler = { _, _ in .init(409, #"{"reason":"To print is your main list, so it cannot be deleted.","fix":"You can rename it."}"#) }
        do { _ = try await h.deleteList(id: "l"); XCTFail("must throw") }
        catch let f as ListFailure {
            XCTAssertEqual(f.status, 409)
            XCTAssertEqual(f.message, "To print is your main list, so it cannot be deleted. You can rename it.")
        } catch { XCTFail("\(error)") }
        StubURLProtocol.handler = { _, _ in .init(503, #"{"reason":"Your lists file is damaged.","fix":"Restore it from a backup."}"#) }
        do { _ = try await h.lists(); XCTFail("must throw") }
        catch let f as ListFailure { XCTAssertEqual(f.status, 503, "a damaged lists file is never shown as an empty set") }
        catch { XCTFail("\(error)") }
    }
}

final class QueueRelayRoutesTests: XCTestCase {
    private var me = RelayIdentity()
    private var relay = FakeRelay()
    private var transport: RelayTransport!
    private var client: RelayHubClient!

    override func setUp() async throws {
        me = RelayIdentity()
        relay = FakeRelay()
        transport = RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: relay, config: .fast())
        await transport.start()
        let up = await transport.waitUntilConnected(timeout: 3)
        XCTAssertTrue(up)
        client = RelayHubClient(transport: transport)
    }
    override func tearDown() async throws { await transport.stop() }

    /// An earlier lesson: the relay client's version must be what runs. Through `HubAPI`, every new call reaches the relay.
    /// MUTATION: delete `func lists() async throws -> ListsSnapshot` from `protocol HubAPI`: the relay never sees `/v1/lists`.
    func testEveryNewCallReachesTheHubOverTheRelay() async throws {
        let api: HubAPI = client
        var bodies: [Any] = []
        var queries: [[String: String]] = []
        relay.handler = { _, path, query, body in
            bodies.append(body); queries.append(query)
            let obj: Any = path.hasPrefix("/v1/lists") ? ["lists": [Any]()] : ["entries": [Any](), "ready": [Any](), "queues": [Any]()]
            return (200, obj)
        }
        _ = try await api.editQueueEntry(id: "e", QueueEntryEdit(queue: "q"))
        _ = try await api.reorderQueue(["a"], queueId: "q")
        _ = try await api.deleteQueue(id: "q", moveTo: "r")
        _ = try await api.lists()
        _ = try await api.addToList(id: "l", ListAddRequest(url: "https://makerworld.com/en/models/1", title: "T"))
        let seen = relay.requestsSeen.map { "\($0.method) \($0.path)" }
        XCTAssertEqual(seen, ["PATCH /v1/queue/e", "PUT /v1/queue/order", "DELETE /v1/queues/q", "GET /v1/lists", "POST /v1/lists/l/items"])
        XCTAssertEqual((bodies[1] as? [String: Any])?["queue"] as? String, "q")
        XCTAssertEqual(queries[2], ["move_to": "r"])
    }

    func testAnOlderHubOverTheRelayIsNotFound() async {
        relay.handler = { _, _, _, _ in (404, [String: Any]()) }
        do { _ = try await client.lists(); XCTFail("must throw") } catch { XCTAssertEqual(error as? HubError, .notFound) }
    }
}
