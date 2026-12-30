import XCTest
@testable import PrinterPilot

/// Removing and renaming a model in Make.
///
/// These pin the parts a screenshot cannot: that the phone actually TOLD the Mac, that a model is not taken off
/// the screen until the Mac agrees, and that a failure produces a sentence rather than silence.
final class LibraryEditTests: XCTestCase {

    // MARK: the hub is really told

    @MainActor func testDeleteAsksTheHubAndTheModelStopsComingBack() async throws {
        let hub = MockHub()
        let before = try await hub.library()
        let candidate = before.first { !$0.isProject }
        let victim = try XCTUnwrap(candidate)

        try await hub.deleteModel(id: victim.id)

        let told = await hub.deletedModelIds
        XCTAssertEqual(told, [victim.id], "the phone must tell the Mac, not just redraw itself")
        let after = try await hub.library()
        XCTAssertFalse(after.contains { $0.id == victim.id }, "a deleted model must not return on the next read")
        XCTAssertEqual(after.count, before.count - 1)
    }

    @MainActor func testRenameChangesTheNameAndNothingElse() async throws {
        let hub = MockHub()
        let withFile = try await hub.library().first { $0.path != nil }
        let item = try XCTUnwrap(withFile)

        let updated = try await hub.renameModel(id: item.id, to: "  Snake toy  ")

        XCTAssertEqual(updated.name, "Snake toy", "the name is trimmed")
        // THE FILE DOES NOT MOVE. A model renamed after it was adapted must still open: `path` is what the adapt
        // flow and the 3D viewer are handed, and a rename that changed it would break both, silently.
        XCTAssertEqual(updated.path, item.path, "renaming changes the display name, never the stored file")
        let renames = await hub.renamedModels
        XCTAssertEqual(renames.map(\.name), ["Snake toy"])
        let after = try await hub.library()
        let renamed = after.first { $0.id == item.id }?.name
        XCTAssertEqual(renamed, "Snake toy")
    }

    @MainActor func testABlankNameIsRefusedBeforeItReachesTheMac() async throws {
        let hub = MockHub()
        let any = try await hub.library().first
        let item = try XCTUnwrap(any)
        do {
            _ = try await hub.renameModel(id: item.id, to: "   ")
            XCTFail("a blank name must be refused")
        } catch HubError.unprocessable {
            let renames = await hub.renamedModels
            XCTAssertTrue(renames.isEmpty, "nothing was renamed")
        }
    }

    // MARK: what the customer is told when it does not work

    /// EVERY FAILURE GETS A SENTENCE, and the sentence says what did NOT happen. "Deleted" and "we could not
    /// reach your Mac" must never look the same, because one of them means the file is still there.
    func testEveryFailureSaysWhatDidNotHappen() {
        let transport = PilotFolderLogic.editProblem(HubError.transport("gone"), verb: "delete", name: "Benchy")
        XCTAssertTrue(transport.contains("Benchy"), transport)
        XCTAssertTrue(transport.contains("not deleted"), transport)

        let renameTransport = PilotFolderLogic.editProblem(HubError.transport("gone"), verb: "rename", name: "Benchy")
        XCTAssertTrue(renameTransport.contains("not renamed"), renameTransport)

        // An OLD HUB, which has neither route, is a different thing from a broken one and says so.
        let old = PilotFolderLogic.editProblem(HubError.notFound, verb: "delete", name: "Benchy")
        XCTAssertTrue(old.lowercased().contains("update"), old)
        // "files" now, not "models": the same sentence serves the folder listing, which is where these two
        // actions live and a folder row is a file.
        XCTAssertTrue(old.contains("files"), old)

        // THE HUB'S OWN WORDS WIN. It refuses a design id with a sentence naming the screen to use instead;
        // paraphrasing that would send the customer to the wrong place.
        let refusal = HubError.unprocessable(PairingFailure(reason: "A design can't be deleted here.",
                                                            fix: "Remove it on the Design screen."))
        let said = PilotFolderLogic.editProblem(refusal, verb: "delete", name: "Bracket")
        XCTAssertEqual(said, "A design can't be deleted here. Remove it on the Design screen.")
    }

    /// A hub too old for these routes answers `notFound` rather than crashing or pretending it worked.
    func testAHubWithoutTheRoutesSaysSoRatherThanPretending() async {
        let old = OldHub()
        do {
            try await old.deleteModel(id: "x")
            XCTFail("an old hub must not report success")
        } catch HubError.notFound {
        } catch {
            XCTFail("unexpected: \(error)")
        }
        do {
            _ = try await old.renameModel(id: "x", to: "y")
            XCTFail("an old hub must not report success")
        } catch HubError.notFound {
        } catch {
            XCTFail("unexpected: \(error)")
        }
    }

    // MARK: the rename sheet's own rules

    func testSaveIsOffForNothingWorthSending() {
        // The sheet's rule, as the screen applies it: blank, unchanged, or past what the hub takes.
        func canSave(_ typed: String, current: String) -> Bool {
            let t = typed.trimmingCharacters(in: .whitespacesAndNewlines)
            return !t.isEmpty && t != current && t.count <= RenameModelSheet.maxLength
        }
        XCTAssertFalse(canSave("", current: "Benchy"))
        XCTAssertFalse(canSave("   ", current: "Benchy"))
        XCTAssertFalse(canSave("Benchy", current: "Benchy"), "the same name is not a change")
        XCTAssertFalse(canSave(String(repeating: "a", count: RenameModelSheet.maxLength + 1), current: "Benchy"))
        XCTAssertTrue(canSave("  Benchy 2  ", current: "Benchy"))
    }
}

/// A hub that implements nothing beyond the protocol's defaults: the shape of a hub installed before these
/// routes existed. Only the protocol's own required methods are written out; `deleteModel` and `renameModel`
/// come from the extension, which is the whole point of the test.
private final class OldHub: HubAPI, @unchecked Sendable {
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
