import XCTest
@testable import PrinterPilot

// The print queue (docs/HUB-API-CONTRACT.md, "Queue"). The rules pinned here:
//  * the app says what the queue is for when it is empty, and never confuses "empty" with "this hub has no queue";
//  * a refusal (above all "the file does not fit") reaches the screen in the hub's own words and the entry stays;
//  * nothing starts without a tap;
//  * one nudge when a printer becomes free, grouped, never repeated.

private func decode<T: Decodable>(_ t: T.Type, _ json: String) throws -> T {
    try HubCoding.decode(t, from: Data(json.utf8))
}

final class QueueDecodingTests: XCTestCase {
    /// The workshop once seeded `prepared_for` with only the id, and the Jobs tab said "The queue isn't available".
    func testAJobWhosePreparedForHasOnlyAnIdStillDecodes() throws {
        let s = try decode(QueueSnapshot.self, """
        {"entries":[{"id":"a","name":"Brim test","prepared_for":{"printer_id":"voron-bench"},
                     "problem":{"reason":"refused","fix":"Remove it.","at":"2024-12-03T11:56:04Z"},
                     "stuck":{"reason":"refused","fix":"Remove it.","fix_action":"retry"}}]}
        """)
        XCTAssertEqual(s.entries.first?.preparedFor?.printerId, "voron-bench")
        XCTAssertEqual(s.entries.first?.stuck?.fixAction, .retry)
    }
    /// One job the app cannot read must not hide every other job.
    func testOneUnreadableJobDoesNotHideTheRest() throws {
        let s = try decode(QueueSnapshot.self, """
        {"entries":[{"id":"bad"},{"id":"good","name":"Lid","size_bytes":1}]}
        """)
        XCTAssertEqual(s.entries.map(\.id), ["good"])
    }

    /// The exact shape hub/printerpilot_hub/print_queue.py produces.
    let snapshot = """
    {"entries":[{"id":"01ABC","name":"Owl Nightlight","size_bytes":412000000,"target_printer":null,
       "prepared_for":{"printer_id":"sv08-max","name":"SV08 Max","brand":"Sovol","model":"SV08 Max"},
       "adapt_job":"j1","added_at":"2024-10-18T18:45:13Z",
       "problem":{"reason":"Owl.gcode is 412 MB, but SV08 Max has only 380 MB free.","fix":"Free some space.","at":"2024-10-18T18:50:00Z"},
       "transfer":{"entry_id":"01ABC","printer_id":"sv08-max","printer_name":"SV08 Max","file_name":"Owl.gcode",
         "state":"refused","sent_bytes":0,"total_bytes":412000000,"free_bytes":380000000,
         "reason":"Owl.gcode is 412 MB, but SV08 Max has only 380 MB free.","fix":"Free some space."}}],
     "ready":[{"printer_id":"sv08-max","printer_name":"SV08 Max","entry_id":"01ABC","entry_name":"Owl Nightlight",
       "message":"SV08 Max is free. Start Owl Nightlight?"}]}
    """

    func testTheHubsQueueShapeDecodes() throws {
        let s = try decode(QueueSnapshot.self, snapshot)
        XCTAssertEqual(s.entries.count, 1)
        let e = s.entries[0]
        XCTAssertNil(e.targetPrinter, "null target = any printer that can print it")
        XCTAssertEqual(e.preparedFor?.model, "SV08 Max")
        XCTAssertEqual(e.transfer?.state, .refused)
        XCTAssertEqual(e.transfer?.freeBytes, 380_000_000)
        XCTAssertEqual(s.ready.first?.message, "SV08 Max is free. Start Owl Nightlight?")
        XCTAssertNotNil(e.addedAt)
    }

    func testAnUnknownTransferStateIsFinishedNotFatal() throws {
        let t = try decode(QueueTransfer.self, #"{"entry_id":"a","printer_id":"p","state":"quantum"}"#)
        XCTAssertEqual(t.state, .unknown)
        XCTAssertFalse(t.isActive, "an unknown state must never keep the screen polling for ever")
    }

    func testAnEmptyOrBareSnapshotDecodes() throws {
        XCTAssertEqual(try decode(QueueSnapshot.self, #"{"entries":[],"ready":[]}"#), QueueSnapshot())
        XCTAssertEqual(try decode(QueueSnapshot.self, "{}"), QueueSnapshot())
    }
}

final class QueueWordsTests: XCTestCase {
    private func printer(_ id: String, _ name: String) -> Printer {
        Printer(id: id, name: name, family: .moonraker, brand: "Sovol", model: "SV08 Max", shape: .corexy_enclosed,
                tier: .full, online: true, state: .idle)
    }
    private let made = QueueEntry.PreparedFor(printerId: "sv08-max", name: "SV08 Max", brand: "Sovol", model: "SV08 Max")

    func testAnEmptyQueueSaysWhatTheQueueIsFor() {
        XCTAssertTrue(QueueText.emptyMessage.contains("what to print next"))
        XCTAssertTrue(QueueText.emptyMessage.contains("never starts a print on its own"))
        XCTAssertNotEqual(QueueText.emptyTitle, "Empty", "not just a statement that it is empty")
    }

    func testTargetIsReadableForAnyAndForANamedPrinter() {
        let any = QueueEntry(id: "1", name: "x", sizeBytes: 1, preparedFor: made)
        XCTAssertEqual(QueueText.target(any, printers: []), "Prints on any Sovol SV08 Max")
        let named = QueueEntry(id: "1", name: "x", sizeBytes: 1, targetPrinter: "sv08-max", preparedFor: made)
        XCTAssertEqual(QueueText.target(named, printers: [printer("sv08-max", "Workshop SV08")]), "Prints on Workshop SV08")
        let bare = QueueEntry(id: "1", name: "x", sizeBytes: 1)
        XCTAssertEqual(QueueText.target(bare, printers: []), "Prints on any printer that can take it")
    }

    func testNoInternalTokenReachesTheScreen() {
        let all = [QueueTransfer.State.checking, .uploading, .starting, .started].map {
            QueueText.transfer(QueueTransfer(entryId: "a", printerId: "p", printerName: "SV08 Max", fileName: "f", state: $0,
                                             sentBytes: 50, totalBytes: 100))
        }
        for line in all {
            XCTAssertTrue(line.contains("SV08 Max"), line)
            for token in ["entry_id", "printer_id", "adapt", "unknown", "optional", "nil", "state"] {
                XCTAssertFalse(line.lowercased().contains(token), "'\(token)' leaked into: \(line)")
            }
        }
        XCTAssertEqual(all[1], "Sending to SV08 Max, 50%.")
    }

    func testAProblemShowsTheHubsWordsEvenWithNoLiveTransfer() {
        let kept = QueueEntry(id: "1", name: "x", sizeBytes: 1, problem: .init(reason: "It is too big.", fix: "Free space."))
        XCTAssertEqual(QueueText.problem(kept), "It is too big. Free space.")
        XCTAssertNil(QueueText.problem(QueueEntry(id: "1", name: "x", sizeBytes: 1)))
        var live = kept
        live.transfer = QueueTransfer(entryId: "1", printerId: "p", printerName: "P", fileName: "f", state: .failed,
                                      reason: "Lost contact.", fix: "Check the printer.")
        XCTAssertEqual(QueueText.problem(live), "Lost contact. Check the printer.", "the freshest words win")
    }

    func testSizesAreInPlainUnits() {
        XCTAssertEqual(QueueText.size(412_000_000), "412 MB")
        XCTAssertEqual(QueueText.size(3_000_000), "3 MB")
    }
}

@MainActor
final class ReadyNotifierTests: XCTestCase {
    private func r(_ printer: String, _ entry: String, _ name: String = "Owl") -> QueueReady {
        QueueReady(printerId: printer, printerName: printer.uppercased(), entryId: entry, entryName: name,
                   message: "\(printer.uppercased()) is free. Start \(name)?")
    }

    func testTheFirstSnapshotOnlySetsTheBaseline() {
        let n = ReadyNotifier(post: { _, _ in XCTFail("nothing was true BEFORE the app opened") })
        XCTAssertNil(n.process(ready: [r("a", "1")]))
    }

    func testANewlyFreePrinterIsToldAboutOnceInThePlainSentence() {
        var posted: [(String, String)] = []
        let n = ReadyNotifier(post: { posted.append(($0, $1)) })
        n.process(ready: [])
        n.process(ready: [r("sv", "1", "Owl Nightlight")])
        n.process(ready: [r("sv", "1", "Owl Nightlight")])
        n.process(ready: [r("sv", "1", "Owl Nightlight")])
        XCTAssertEqual(posted.count, 1, "a refresh must never repeat a nudge")
        XCTAssertEqual(posted[0].1, "SV is free. Start Owl Nightlight?")
    }

    func testSeveralAtOnceAreGroupedIntoOne() {
        var posted: [(String, String)] = []
        let n = ReadyNotifier(post: { posted.append(($0, $1)) })
        n.process(ready: [])
        n.process(ready: [r("a", "1"), r("b", "2")])
        XCTAssertEqual(posted.count, 1, "never one per printer")
        XCTAssertEqual(posted[0].0, "2 printers are free")
    }

    func testAPrinterThatBecomesFreeAgainIsToldAboutAgain() {
        var count = 0
        let n = ReadyNotifier(post: { _, _ in count += 1 })
        n.process(ready: [])
        n.process(ready: [r("a", "1")])
        n.process(ready: [])
        n.process(ready: [r("a", "2")])
        XCTAssertEqual(count, 2)
    }

    func testReconnectingStartsAFreshBaseline() {
        var count = 0
        let n = ReadyNotifier(post: { _, _ in count += 1 })
        n.process(ready: [])
        n.reset()
        n.process(ready: [r("a", "1")])
        XCTAssertEqual(count, 0)
    }
}

@MainActor
final class QueueModelTests: XCTestCase {
    private func model(_ hub: HubAPI) -> QueueModel {
        let m = QueueModel(notifier: ReadyNotifier(post: { _, _ in }), pollIntervalNanos: 1_000_000)
        m.configure(hub: hub)
        return m
    }

    func testTheMockQueueLoadsWithAReadyPrinter() async {
        let m = model(MockHub(ticking: false))
        await m.refresh()
        XCTAssertEqual(m.phase, .ready)
        XCTAssertEqual(m.entries.map(\.id), ["q-dragon", "q-cable"])
        XCTAssertEqual(m.ready.map(\.message), ["Prusa Core One is free. Start Dragon, full plate?"], "one printer, one prompt, the job that is next")
    }

    func testAHubWithNoQueueIsSaidInWordsNotShownAsAnEmptyQueue() async {
        let m = model(MockHub(ticking: false, queueUnavailable: true))
        await m.refresh()
        guard case .unavailable(let why) = m.phase else { return XCTFail("must not read as an empty queue: \(m.phase)") }
        XCTAssertTrue(why.contains("does not have a queue"), why)
        XCTAssertTrue(m.entries.isEmpty)
    }

    func testAFileThatDoesNotFitIsRefusedVisiblyAndStaysInTheQueue() async {
        let m = model(MockHub(ticking: false))
        await m.refresh()
        await m.start("q-dragon", on: "core-one")
        let why = try? XCTUnwrap(m.startProblems["q-dragon"])
        XCTAssertEqual(why?.hasPrefix("Dragon, full plate is 412 MB, but Prusa Core One has only 380 MB free."), true, why ?? "")
        XCTAssertTrue(why?.contains("Nothing was sent and nothing was deleted.") == true)
        XCTAssertEqual(m.entries.map(\.id), ["q-dragon", "q-cable"], "the entry stays where it was")
        XCTAssertNotNil(QueueText.problem(m.entries[0]), "and the row itself says why, after a refresh")
        XCTAssertNil(m.transfers["q-dragon"], "nothing was sent")
    }

    func testStartFollowsTheSendAndTheJobLeavesTheQueue() async throws {
        let m = model(MockHub(ticking: false))
        await m.refresh()
        await m.start("q-cable", on: "core-one")
        XCTAssertNil(m.startProblems["q-cable"])
        for _ in 0..<200 where m.entries.contains(where: { $0.id == "q-cable" }) { try await Task.sleep(nanoseconds: 5_000_000) }
        XCTAssertEqual(m.entries.map(\.id), ["q-dragon"], "once it is on a printer it is no longer next")
        XCTAssertEqual(m.transfers["q-cable"]?.state, .started)
    }

    func testNothingStartsWithoutATap() async throws {
        let hub = MockHub(ticking: false)
        let m = model(hub)
        await m.refresh()
        await m.refresh()
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertTrue(m.transfers.isEmpty, "a free printer and a job next produce a prompt, never a send")
        let t = try? await hub.queueTransfer(id: "q-cable")
        XCTAssertNil(t, "the hub has no transfer either")
    }

    func testRemoveAndReorderAndTheirRefusals() async {
        let hub = MockHub(ticking: false)
        let m = model(hub)
        await m.refresh()
        await m.move(from: IndexSet(integer: 1), to: 0)
        XCTAssertEqual(m.entries.map(\.id), ["q-cable", "q-dragon"])
        let again = (try? await hub.queue().entries.map(\.id)) ?? []
        XCTAssertEqual(again, ["q-cable", "q-dragon"], "the hub holds the new order")
        await m.remove(m.entries[0])
        XCTAssertEqual(m.entries.map(\.id), ["q-dragon"])
    }

    func testAFailedReorderPutsTheListBackAndSaysWhy() async {
        let m = model(RefusingQueueHub())
        await m.refresh()
        XCTAssertEqual(m.entries.map(\.id), ["a", "b"])
        await m.move(from: IndexSet(integer: 1), to: 0)
        XCTAssertEqual(m.entries.map(\.id), ["a", "b"], "refused, so the list must not pretend it moved")
        XCTAssertEqual(m.notice, "The queue changed while you were reordering it. Pull down to refresh the queue, then drag again. Nothing was changed.")
    }

    func testAFailedRemoveKeepsTheEntryVisible() async {
        let m = model(RefusingQueueHub())
        await m.refresh()
        // Since #520 (f7486c92) Remove has an Undo window: the row goes at once and the hub is only told when the
        // window closes (commitRemoval). A refusal at that point puts the row back with the reason.
        await m.remove(m.entries[0])
        XCTAssertEqual(m.entries.map(\.id), ["b"], "the row goes at once, while the Undo window is open")
        await m.commitRemoval()
        XCTAssertEqual(m.entries.map(\.id), ["a", "b"], "the hub refused, so the entry is back")
        XCTAssertNotNil(m.notice)
    }

    func testAddingFromAPreparedFileQueuesItAsAnyOrAsANamedPrinter() async {
        let hub = MockHub(ticking: false)
        let m = model(hub)
        await m.refresh(); await m.refreshCandidates()
        XCTAssertEqual(m.candidates.map(\.adaptJob), ["adapt-badge", "adapt-stand"])
        let ok = await m.add(m.candidates[0], printer: nil)
        XCTAssertTrue(ok)
        XCTAssertEqual(m.entries.last?.name, "PTA badge")
        XCTAssertNil(m.entries.last?.targetPrinter)
        XCTAssertEqual(m.candidates.map(\.adaptJob), ["adapt-stand"], "already queued, so no longer offered")
    }
}

/// A hub whose queue works for reading and refuses every change, in the hub's own words.
private final class RefusingQueueHub: HubAPI, @unchecked Sendable {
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

    func queue() async throws -> QueueSnapshot {
        QueueSnapshot(entries: [QueueEntry(id: "a", name: "A", sizeBytes: 1), QueueEntry(id: "b", name: "B", sizeBytes: 1)])
    }
    func reorderQueue(_ order: [String]) async throws -> QueueSnapshot {
        throw QueueFailure(status: 409, reason: "The queue changed while you were reordering it.",
                           fix: "Pull down to refresh the queue, then drag again. Nothing was changed.")
    }
    func removeFromQueue(id: String) async throws {
        throw QueueFailure(status: 409, reason: "That job is being sent to a printer right now.", fix: "Wait for it to finish.")
    }
}

final class QueueClientTests: XCTestCase {
    private func client() -> HTTPHubClient {
        StubURLProtocol.reset()
        return HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
    }

    func testANoRoomRefusalCarriesTheHubsSentenceAndSizes() async {
        let c = client()
        StubURLProtocol.handler = { _, _ in
            .init(507, #"{"reason":"Owl.gcode is 412 MB, but SV08 Max has only 380 MB free.","fix":"Free some space.","file_bytes":412000000,"free_bytes":380000000}"#)
        }
        do {
            _ = try await c.startQueued(id: "01ABC", printerId: nil)
            XCTFail("a 507 must throw")
        } catch let f as QueueFailure {
            XCTAssertEqual(f.status, 507)
            XCTAssertEqual(f.reason, "Owl.gcode is 412 MB, but SV08 Max has only 380 MB free.")
            XCTAssertEqual(f.message, "Owl.gcode is 412 MB, but SV08 Max has only 380 MB free. Free some space.")
        } catch { XCTFail("\(error)") }
    }

    func testAnOlderHubWithNoQueueRouteIsNotFoundNotARefusal() async {
        let c = client()
        StubURLProtocol.handler = { _, _ in .init(404, "404: Not Found") }
        do { _ = try await c.queue(); XCTFail("must throw") }
        catch HubError.notFound {} catch { XCTFail("\(error)") }
    }

    func testAHubAnswer404WithWordsIsARefusalNotAMissingFeature() async {
        let c = client()
        StubURLProtocol.handler = { _, _ in .init(404, #"{"reason":"That job is not in the queue any more.","fix":"Pull down to refresh the queue."}"#) }
        do { try await c.removeFromQueue(id: "x"); XCTFail("must throw") }
        catch let f as QueueFailure { XCTAssertEqual(f.reason, "That job is not in the queue any more.") }
        catch { XCTFail("\(error)") }
    }

    func testRequestsMatchTheContract() async throws {
        let c = client()
        StubURLProtocol.handler = { req, _ in
            switch (req.httpMethod ?? "", req.url?.path ?? "") {
            case ("POST", "/v1/queue"):
                return .init(201, #"{"id":"1","name":"A","size_bytes":5}"#)
            case ("PUT", "/v1/queue/order"): return .init(200, #"{"entries":[],"ready":[]}"#)
            case ("POST", "/v1/queue/1/start"):
                return .init(202, #"{"entry_id":"1","printer_id":"p","printer_name":"P","file_name":"f","state":"uploading","sent_bytes":0,"total_bytes":5}"#)
            default: return .init(500)
            }
        }
        _ = try await c.addToQueue(AddToQueueRequest(adaptJob: "j1", printer: nil, name: nil))
        XCTAssertEqual(StubURLProtocol.json(StubURLProtocol.seen.last?.body)["adapt_job"] as? String, "j1")
        XCTAssertNil(StubURLProtocol.json(StubURLProtocol.seen.last?.body)["printer"], "no printer = any printer that can print it")
        _ = try await c.addToQueue(AddToQueueRequest(adaptJob: "j1", printer: "sv08-max", name: nil))
        XCTAssertEqual(StubURLProtocol.json(StubURLProtocol.seen.last?.body)["printer"] as? String, "sv08-max")
        _ = try await c.reorderQueue(["b", "a"])
        XCTAssertEqual(StubURLProtocol.json(StubURLProtocol.seen.last?.body)["order"] as? [String], ["b", "a"])
        let t = try await c.startQueued(id: "1", printerId: "p")
        XCTAssertEqual(t.state, .uploading)
        XCTAssertEqual(StubURLProtocol.seen.last?.request.url?.path, "/v1/queue/1/start")
        XCTAssertEqual(StubURLProtocol.seen.last?.request.value(forHTTPHeaderField: "Authorization"), "Bearer t")
    }
}

// MARK: - G-code as a first-class file
//
// WHAT THESE PIN, with the mutation that turns each red:
//  * a file that names exactly ONE of the customer's printers is queued for it WITHOUT asking;
//  * a printer picked against the file's header is flagged BEFORE the file is queued, and only the customer can add it;
//  * a picture the hub is still drawing (202) is asked for again, on a schedule that ends, and is not a failure;
//  * the wire shapes of the two new routes.

private let sv08 = GcodeInfo.Fit(printerId: "sv08", printerName: "SV08 Max", fit: "match")
private func other(_ id: String, _ name: String, fit: String = "mismatch") -> GcodeInfo.Fit {
    GcodeInfo.Fit(printerId: id, printerName: name, fit: fit,
                  sentence: fit == "mismatch" ? "This file says it was prepared for Sovol SV08 MAX, and you are sending it to \(name)." : "",
                  consequence: fit == "mismatch" ? "On \(name) the print will most likely stop on its first line." : "",
                  fix: fit == "mismatch" ? "Slice it again with \(name) chosen." : "")
}
private let fleet: [(id: String, name: String)] = [("sv08", "SV08 Max"), ("u1", "U1"), ("a1", "A1")]

@MainActor
final class GcodeChoiceTests: XCTestCase {
    private final class Spy {
        var added: [String] = []
        var checks: [String] = []
        var infoCalls = 0
    }

    private func make(_ spy: Spy, info: Result<GcodeInfo, Error>, check: @escaping (String) async throws -> Preflight = { _ in Preflight() },
                      addOK: Bool = true) -> GcodeChoiceModel {
        GcodeChoiceModel(path: "/Users/t/Documents/PrinterPilot/x.gcode", name: "x", printers: fleet,
                         info: { _ in spy.infoCalls += 1; return try info.get() },
                         check: { _, pid in spy.checks.append(pid); return try await check(pid) },
                         add: { _, _, pid in spy.added.append(pid); return addOK },
                         problem: { "The hub could not add that file." })
    }
    private func info(_ fits: [GcodeInfo.Fit]) -> GcodeInfo {
        GcodeInfo(name: "x.gcode", slicedFor: "Sovol SV08 MAX", slicedForSentence: "This was prepared for a Sovol SV08 MAX.", printers: fits)
    }
    private let looks = Preflight(blocked: false, headline: "This should print. 1 thing is worth a look first.",
                                  look: [.init(check: "prepared_for", severity: "look",
                                               sentence: "This file says it was prepared for Sovol SV08 MAX, and you are sending it to U1.",
                                               fix: "Slice it again with U1 chosen.")])

    func testAFileThatNamesExactlyOneOfYourPrintersIsQueuedForItWithoutAsking() async {
        let spy = Spy()
        let m = make(spy, info: .success(info([sv08, other("u1", "U1"), other("a1", "A1")])))
        let queued = await m.start()
        XCTAssertTrue(queued)
        XCTAssertEqual(spy.added, ["sv08"])
        XCTAssertTrue(spy.checks.isEmpty, "nothing was picked, so nothing is checked: the file named its printer")
    }

    /// MUTATION: in `GcodeInfo.onlyMatch`, return `m.first` instead of requiring `m.count == 1`. Two printers of one
    /// model then get the file queued for whichever the hub listed first.
    func testTwoMatchingPrintersIsAQuestionNotAGuess() async {
        let spy = Spy()
        let m = make(spy, info: .success(info([sv08, GcodeInfo.Fit(printerId: "sv08b", printerName: "SV08 Two", fit: "match")])))
        let queued = await m.start()
        XCTAssertFalse(queued)
        XCTAssertTrue(spy.added.isEmpty)
    }

    func testAFileThatDoesNotSayIsAskedAboutAndEveryPrinterIsListed() async {
        let spy = Spy()
        // The hub mentions only one printer; the list must still hold all three.
        let m = make(spy, info: .success(info([other("u1", "U1", fit: "unknown")])))
        _ = await m.start()
        guard case .choose(let rows) = m.phase else { return XCTFail("expected the list") }
        XCTAssertEqual(Set(rows.map(\.printerId)), ["sv08", "u1", "a1"])
    }

    /// A hub from before this feature answers 404. MUTATION: rethrow instead of falling back; the sheet dies on an
    /// older hub instead of asking the old question.
    func testAnOlderHubFallsBackToTheOldQuestion() async {
        let spy = Spy()
        let m = make(spy, info: .failure(HubError.notFound))
        let queued = await m.start()
        XCTAssertFalse(queued)
        guard case .choose(let rows) = m.phase else { return XCTFail("expected the list") }
        XCTAssertEqual(rows.count, 3)
        XCTAssertTrue(rows.allSatisfy { $0.fit == "unknown" }, "no flag is invented when the hub could not say")
    }

    /// MUTATION: in `pick`, call `commit` straight after the check without the `.review` branch. The wrong printer
    /// is queued silently and the assertion on `added` fails.
    func testAWrongPrinterIsFlaggedBeforeAnythingIsQueuedAndOnlyTheCustomerCanAddIt() async {
        let spy = Spy()
        let m = make(spy, info: .success(info([other("u1", "U1"), other("a1", "A1"), other("zz", "ZZ", fit: "unknown")])),
                     check: { _ in self.looks })
        _ = await m.start()
        let queued = await m.pick("u1")
        XCTAssertFalse(queued)
        XCTAssertEqual(spy.checks, ["u1"])
        XCTAssertTrue(spy.added.isEmpty, "flagged means NOT queued until the customer says so")
        guard case .review(let r) = m.phase else { return XCTFail("expected the review") }
        XCTAssertEqual(r.printerName, "U1")
        XCTAssertTrue(r.findings[0].sentence.contains("Sovol SV08 MAX") && r.findings[0].sentence.contains("U1"))
        XCTAssertFalse(r.wouldBeStopped)
        let added = await m.addAnyway(r)
        XCTAssertTrue(added)
        XCTAssertEqual(spy.added, ["u1"])
    }

    func testChoosingAnotherReturnsToTheListWithNothingQueued() async {
        let spy = Spy()
        let m = make(spy, info: .success(info([other("u1", "U1")])), check: { _ in self.looks })
        _ = await m.start()
        _ = await m.pick("u1")
        m.chooseAnother()
        guard case .choose = m.phase else { return XCTFail("expected the list") }
        XCTAssertTrue(spy.added.isEmpty)
    }

    func testAStopIsSaidToBeAStop() async {
        let spy = Spy()
        let stop = Preflight(blocked: true, headline: "It would stop on its first line.",
                             stop: [.init(check: "commands", severity: "stop", sentence: "START_PRINT is not known to U1.", fix: "Slice it again.")])
        let m = make(spy, info: .success(info([other("u1", "U1")])), check: { _ in stop })
        _ = await m.start()
        _ = await m.pick("u1")
        guard case .review(let r) = m.phase else { return XCTFail("expected the review") }
        XCTAssertTrue(r.wouldBeStopped)
    }

    func testACleanCheckQueuesItAtOnce() async {
        let spy = Spy()
        let m = make(spy, info: .success(info([sv08, sv08b])), check: { _ in Preflight(headline: "Nothing wrong found.") })
        _ = await m.start()
        let queued = await m.pick("sv08")
        XCTAssertTrue(queued)
        XCTAssertEqual(spy.added, ["sv08"])
    }
    private var sv08b: GcodeInfo.Fit { GcodeInfo.Fit(printerId: "sv08b", printerName: "SV08 Two", fit: "match") }

    /// The full check could not run (older hub, printer would not answer). The instant answer is still true.
    /// MUTATION: delete the `else if let f = fit, f.isMismatch` branch; the wrong printer is then queued silently.
    func testWhenTheFullCheckCannotRunTheInstantAnswerStillFlagsTheWrongPrinter() async {
        let spy = Spy()
        let m = make(spy, info: .success(info([other("u1", "U1")])), check: { _ in throw HubError.notFound })
        _ = await m.start()
        let queued = await m.pick("u1")
        XCTAssertFalse(queued)
        XCTAssertTrue(spy.added.isEmpty)
        guard case .review = m.phase else { return XCTFail("expected the review") }
    }

    func testWhenTheFullCheckCannotRunAndTheFileDoesNotSayTheFileIsStillQueued() async {
        let spy = Spy()
        let m = make(spy, info: .success(info([other("u1", "U1", fit: "unknown")])), check: { _ in throw HubError.notFound })
        _ = await m.start()
        let queued = await m.pick("u1")
        XCTAssertTrue(queued, "a check that could not run must never be the reason a file cannot be added")
    }

    /// "Add without checking" on a slow 400 MB check queues once, and the abandoned check does not queue it again.
    /// MUTATION: have `pick` fall through to `commit` after the guard when the phase changed; `added` holds it twice.
    func testSkippingASlowCheckQueuesOnceAndTheLateCheckAddsNothing() async {
        let spy = Spy()
        var release: CheckedContinuation<Void, Never>?
        let m = make(spy, info: .success(info([sv08, sv08b])), check: { _ in
            await withCheckedContinuation { release = $0 }
            return Preflight(headline: "Nothing wrong found.")
        })
        _ = await m.start()
        let picking = Task { await m.pick("sv08") }
        while release == nil { await Task.yield() }
        let skipped = await m.skipCheck("sv08")
        XCTAssertTrue(skipped)
        release?.resume()
        let late = await picking.value
        XCTAssertFalse(late)
        XCTAssertEqual(spy.added, ["sv08"])
    }

    func testAFailedAddIsSaidInTheHubsWordsAndTheListComesBack() async {
        let spy = Spy()
        let m = make(spy, info: .success(info([sv08, sv08b])), check: { _ in Preflight() }, addOK: false)
        _ = await m.start()
        _ = await m.pick("sv08")
        guard case .failed(let why) = m.phase else { return XCTFail("expected a failure") }
        XCTAssertEqual(why, "The hub could not add that file.")
        m.chooseAnother()
        guard case .choose = m.phase else { return XCTFail("expected the list") }
    }
}

final class GcodeWireTests: XCTestCase {
    override func setUp() { super.setUp(); StubURLProtocol.reset() }
    override func tearDown() { StubURLProtocol.reset(); super.tearDown() }
    private func client() -> HTTPHubClient {
        HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "tok", session: StubURLProtocol.session())
    }

    /// The exact shape `hub/printerpilot_hub/gcode_open.py` produces.
    func testTheHubsOpenAnswerDecodes() throws {
        let json = """
        {"name":"o.gcode","size_bytes":123,"sliced_for":"Sovol SV08 MAX","sliced_for_sentence":"This was prepared for a Sovol SV08 MAX.",
         "nozzle_mm":0.4,"filament_types":["PLA"],"grams":412.4,"time_s":16500,"layers":109,"height_mm":21.9,"sliced_at":1.0,
         "preview":{"state":"rendering","source":null,"url":"/v1/files/thumbnail?path=x","sentence":"The hub is drawing a picture of this file. Look again shortly."},
         "printers":[{"printer_id":"sv08-max","printer_name":"SV08 Max","fit":"match","sentence":"This file was prepared for Sovol SV08 MAX.","consequence":"","fix":""},
                     {"printer_id":"u1","printer_name":"U1","fit":"mismatch","sentence":"This file says it was prepared for Sovol SV08 MAX, and you are sending it to U1.","consequence":"On U1 the print will most likely stop on its first line, or print wrongly.","fix":"If that is deliberate, carry on."}]}
        """
        let g = try HubCoding.decode(GcodeInfo.self, from: Data(json.utf8))
        XCTAssertEqual(g.onlyMatch?.printerId, "sv08-max")
        XCTAssertEqual(g.printers[1].isMismatch, true)
        XCTAssertEqual(g.preview.state, "rendering")
        XCTAssertEqual(PilotFolderLogic.gcodeFacts(g), "412 g of filament, 4 h 35 min, 109 layers")
    }

    func testABareAnswerDecodesToNothingInsteadOfFailing() throws {
        let g = try HubCoding.decode(GcodeInfo.self, from: Data("{}".utf8))
        XCTAssertNil(g.onlyMatch)
        XCTAssertEqual(PilotFolderLogic.gcodeFacts(g), "", "a figure the file does not carry is left out, never shown as zero")
    }

    func testOpenAsksForThePathAndTheCheckAsksForThePrinterToo() async throws {
        StubURLProtocol.handler = { req, _ in
            req.url?.path == "/v1/files/gcode/check"
                ? .init(200, #"{"blocked":false,"headline":"Nothing wrong found.","stop":[],"look":[],"skipped":[]}"#)
                : .init(200, #"{"name":"x","printers":[]}"#)
        }
        _ = try await client().gcodeInfo(path: "/a b/x.gcode")
        let r = try await client().gcodeCheck(path: "/a b/x.gcode", printerId: "u1")
        XCTAssertFalse(r.blocked)
        let urls = StubURLProtocol.seen.map { $0.request.url! }
        XCTAssertEqual(urls[0].path, "/v1/files/gcode")
        XCTAssertEqual(URLComponents(url: urls[0], resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == "path" }?.value, "/a b/x.gcode")
        XCTAssertEqual(urls[1].path, "/v1/files/gcode/check")
        XCTAssertEqual(URLComponents(url: urls[1], resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == "printer" }?.value, "u1")
        XCTAssertEqual(StubURLProtocol.seen[0].request.value(forHTTPHeaderField: "Authorization"), "Bearer tok")
    }

    func testAHubThatDoesNotKnowTheRouteIsNotFoundNotAFailure() async {
        StubURLProtocol.handler = { _, _ in .init(404, "{}") }
        do { _ = try await client().gcodeInfo(path: "/x.gcode"); XCTFail("expected notFound") }
        catch { XCTAssertEqual(error as? HubError, .notFound) }
    }

    /// MUTATION: delete `if http.statusCode == 202 { throw Self.notReady(data) }` in `HTTPHubClient.imageData`. The
    /// JSON body is then returned as if it were a picture, which the tile cannot draw and never asks about again.
    func testA202OnAPictureIsNotReadyAndCarriesTheHubsSentence() async {
        StubURLProtocol.handler = { _, _ in .init(202, #"{"reason":"The hub is drawing a picture of this file.","fix":"x","preview":"rendering"}"#) }
        do { _ = try await client().imageData(urlString: "/v1/files/thumbnail?path=x"); XCTFail("expected not ready") }
        catch { XCTAssertEqual(error as? PictureNotReady, PictureNotReady(sentence: "The hub is drawing a picture of this file.")) }
    }

    func testA404OnAPictureIsStillJustNoPicture() async {
        StubURLProtocol.handler = { _, _ in .init(404, #"{"reason":"nothing to draw","fix":""}"#) }
        do { _ = try await client().imageData(urlString: "/v1/files/thumbnail?path=x"); XCTFail("expected an error") }
        catch { XCTAssertFalse(error is PictureNotReady) }
    }
}

final class PictureRetryTests: XCTestCase {
    private struct Scripted: Error {}

    /// MUTATION: make `fetch` rethrow `PictureNotReady` at once instead of waiting. The first call throws and the
    /// tile shows its icon for ever, which is the bug.
    func testAPictureBeingDrawnIsAskedForAgainAndThenArrives() async throws {
        var answers: [Result<Data, Error>] = [.failure(PictureNotReady(sentence: "drawing")), .failure(PictureNotReady(sentence: "drawing")),
                                              .success(Data([1, 2, 3]))]
        var said: [String?] = []
        var slept: [TimeInterval] = []
        let data = try await PictureRetry.fetch({ try answers.removeFirst().get() }, onDrawing: { said.append($0) },
                                                sleep: { slept.append($0) })
        XCTAssertEqual(data, Data([1, 2, 3]))
        XCTAssertEqual(slept, [6, 6])
        XCTAssertEqual(said, ["drawing", "drawing", nil], "the tile is told, and told when it is over")
    }

    /// MUTATION: make `delay(attempt:)` return `30` for every attempt (delete the `giveUpAfter` test). The loop never
    /// ends and a folder of twenty files asks the hub for ever.
    func testItStopsAskingAfterTenMinutesAndTheWaitNeverExceedsHalfAMinute() async {
        var slept: [TimeInterval] = []
        do {
            _ = try await PictureRetry.fetch({ throw PictureNotReady(sentence: "drawing") }, onDrawing: { _ in },
                                             sleep: { slept.append($0); if slept.count > 200 { throw Scripted() } })
            XCTFail("expected it to give up")
        } catch {
            XCTAssertTrue(error is PictureNotReady, "it gave up, rather than looping: \(error)")
        }
        XCTAssertLessThanOrEqual(slept.reduce(0, +), PictureRetry.giveUpAfter)
        XCTAssertGreaterThan(slept.reduce(0, +), PictureRetry.giveUpAfter - 30, "it waited out the whole allowance")
        XCTAssertLessThanOrEqual(slept.max() ?? 0, 30)
        XCTAssertEqual(slept, slept.sorted(), "the wait only ever grows")
        XCTAssertLessThan(slept.count, 40, "a request count the hub can live with: \(slept.count)")
    }

    func testAnyOtherFailureIsThrownAtOnceWithoutWaiting() async {
        var slept = 0
        do {
            _ = try await PictureRetry.fetch({ throw HubError.notFound }, onDrawing: { _ in }, sleep: { _ in slept += 1 })
            XCTFail("expected notFound")
        } catch { XCTAssertEqual(error as? HubError, .notFound) }
        XCTAssertEqual(slept, 0, "a 404 is an answer, not a reason to wait")
    }

    /// The tile left the screen: asking stops, with a cancellation and not by running out of schedule. The wait here
    /// swallows cancellation on purpose, so ONLY the check inside `fetch` can end it early.
    /// MUTATION: delete `try Task.checkCancellation()` in `PictureRetry.fetch`; it then keeps asking until the schedule
    /// ends and throws `PictureNotReady`, not `CancellationError`.
    func testAnOffscreenTileStopsAsking() async {
        let t = Task {
            try await PictureRetry.fetch({ throw PictureNotReady(sentence: "drawing") }, onDrawing: { _ in },
                                         sleep: { _ in try? await Task.sleep(nanoseconds: 8_000_000) })
        }
        try? await Task.sleep(nanoseconds: 40_000_000)
        t.cancel()
        switch await t.result {
        case .success: XCTFail("it cannot succeed")
        case .failure(let e): XCTAssertTrue(e is CancellationError, "it should have stopped on cancellation, got \(e)")
        }
    }
}


/// The blank "Which printer?" screen (fixed in 4f2b7d2, undone once by a branch that did not have the fix). The
/// destination must be built from the VALUE it was pushed with. A unit test cannot push a screen, so this reads the
/// source, as `DeadEndsWiredTests` does, and says so: it pins the shape, not the rendering.
/// REVERT: put `.navigationDestination(isPresented: Binding(get: { gcode != nil } ...` back in `QueueAddSheet`, or
/// make `gcode` an optional tuple again.
final class GcodeDestinationShapeTests: XCTestCase {
    private func source(file: StaticString = #filePath) throws -> String {
        let root = URL(fileURLWithPath: "\(file)").deletingLastPathComponent().deletingLastPathComponent()
        return try String(contentsOf: root.appendingPathComponent("PrinterPilot/Features/Queue/AddToQueueSheet.swift"), encoding: .utf8)
    }
    func testTheWhichPrinterDestinationIsBuiltFromTheValueItWasPushedWith() throws {
        let src = try source()
        XCTAssertTrue(src.contains(".navigationDestination(item: $gcode)"), "the destination must take the route value")
        XCTAssertTrue(src.contains("@State private var gcode: GcodeRoute?"), "the state must carry the file, not an optional tuple")
        XCTAssertFalse(src.contains("Binding(get: { gcode != nil }"), "the destination re-reads optional state again: the blank screen is back")
    }
    func testARouteIsIdentifiedByItsFile() {
        XCTAssertEqual(GcodeRoute(path: "/a/x.gcode", name: "x").id, "/a/x.gcode")
    }
}
