import XCTest
@testable import PrinterPilot

/// "WHAT THE ASSISTANT REMEMBERS" (hub: chat/memory.py). Each test names the line that turns it red.
@MainActor
final class AssistantMemoryTests: XCTestCase {
    private func loaded(_ hub: MockHub) async -> AssistantMemoryModel {
        let m = AssistantMemoryModel()
        m.configure(hub: hub)
        await m.load()
        return m
    }

    /// MUTATION: in `ChatMemoryNote.init(from:)`, drop the `fromConversation` or `saved` line. The field reads nil.
    func testTheRealHubShapeDecodes() throws {
        let json = """
        {"notes":[{"id":7,"text":"Likes PETG.","topic":"materials","saved":1760000000.5,"from_conversation":"abc"},
                  {"id":8,"text":"No brim."},
                  {"nonsense":true}],
         "count":2,"promise":"Kept on your Mac."}
        """
        let list = try HubCoding.decode(ChatMemoryList.self, from: Data(json.utf8))
        XCTAssertEqual(list.notes.map(\.id), [7, 8], "one odd row must not hide the rest")
        XCTAssertEqual(list.notes[0].topic, "materials")
        XCTAssertEqual(list.notes[0].fromConversation, "abc")
        XCTAssertEqual(list.notes[0].saved, Date(timeIntervalSince1970: 1760000000.5))
        XCTAssertNil(list.notes[1].topic); XCTAssertNil(list.notes[1].saved)
        XCTAssertEqual(list.promise, "Kept on your Mac.")
    }

    /// MUTATION: in `forget`, move `notes.removeAll` above the `try await`. A failed delete would look done (see next test).
    func testADeletedNoteLeavesTheListOnlyAfterTheHubSaidYes() async {
        let hub = MockHub(ticking: false)
        let m = await loaded(hub)
        XCTAssertEqual(m.notes.count, 3)
        let ok = await m.forget(m.notes[0])
        XCTAssertTrue(ok)
        XCTAssertEqual(m.notes.map(\.id), [2, 3])
        let again = try? await hub.chatMemory()
        XCTAssertEqual(again?.notes.map(\.id), [2, 3], "the hub really forgot it")
    }

    /// MUTATION: in `forget`, remove the `notes.removeAll` from the success path only after the `try await` -- or set it in the
    /// `catch`. The note vanishes though the hub kept it.
    func testAFailedDeleteKeepsTheNoteAndSaysWhy() async {
        let hub = MockHub(ticking: false)
        let m = await loaded(hub)
        let gone = ChatMemoryNote(id: 99, text: "x")   // the hub does not have it: it answers 404 in words
        let ok = await m.forget(gone)
        XCTAssertFalse(ok)
        XCTAssertEqual(m.notes.count, 3)
        XCTAssertEqual(m.failure, "That note is already gone.", "the hub's own sentence, via HubStore.describe")
    }

    /// MUTATION: in `forgetAll`, remove `notes = []`. The list stays full after the hub emptied.
    func testForgetEverythingEmptiesTheList() async {
        let hub = MockHub(ticking: false)
        let m = await loaded(hub)
        let ok = await m.forgetAll()
        XCTAssertTrue(ok)
        XCTAssertTrue(m.notes.isEmpty)
        let n = try? await hub.chatMemory().notes.count
        XCTAssertEqual(n, 0)
    }

    /// MUTATION: in `load`, remove the `catch HubError.notFound` arm. The old hub reads as a generic failure.
    func testAnOldHubIsToldSoInWords() async {
        let m = AssistantMemoryModel()
        m.configure(hub: OldHubWithoutMemory())
        await m.load()
        XCTAssertEqual(m.phase, .unavailable("This hub is too old to show this. Update PrinterPilot on your Mac."))
    }

    /// The real client against the hub's own paths (`server.py`: GET /v1/chat/memory, DELETE /v1/chat/memory/{id},
    /// DELETE /v1/chat/memory). MUTATION: any wrong method or path in `HTTPHubClient`'s three calls.
    func testTheDirectClientUsesTheHubsOwnRoutes() async throws {
        StubURLProtocol.reset()
        let body = #"{"notes":[{"id":7,"text":"the user prints PLA at 65 C on the SV08","topic":"printing","saved":1760000000.0,"from_conversation":null}],"count":1,"promise":"Kept on this Mac."}"#
        StubURLProtocol.handler = { req, _ in
            req.httpMethod == "GET" ? .init(200, body) : .init(200, req.url?.path == "/v1/chat/memory" ? #"{"deleted":1}"# : #"{"deleted":7}"#)
        }
        let c = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
        let list = try await c.chatMemory()
        XCTAssertEqual(list.notes.map(\.id), [7])
        try await c.chatForgetMemory(id: 7)
        let n = try await c.chatForgetAllMemory()
        XCTAssertEqual(n, 1)
        XCTAssertEqual(StubURLProtocol.seen.map { "\($0.request.httpMethod ?? "") \($0.request.url?.path ?? "")" },
                       ["GET /v1/chat/memory", "DELETE /v1/chat/memory/7", "DELETE /v1/chat/memory"])
    }
}

/// A hub that predates the routes: every default answers 404.
private final class OldHubWithoutMemory: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    func printers() async throws -> [Printer] { [] }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { Catalogue(brands: []) }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
    func imageData(urlString: String) async throws -> Data { Data() }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func health() async throws -> HubHealth { throw HubError.notFound }
}
