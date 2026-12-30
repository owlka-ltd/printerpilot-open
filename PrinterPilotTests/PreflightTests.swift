import XCTest
@testable import PrinterPilot

// The pre-flight check, as the APP sees it.
//
// The hub does the checking (hub/printerpilot_hub/preflight.py, and hub/tests/test_preflight.py pins the checks themselves
// against capabilities captured from an SV08 Max and Snapmaker U1). What is pinned HERE is the app's half of
// the promise:
//
//  * a refusal reaches the screen in the hub's own words, saying what IS wrong and what to do about it;
//  * "Send anyway" appears for a pre-flight stop and for NOTHING else, because agreeing cannot make room on a
//    full printer and offering it there would be a button that does nothing;
//  * a clean file costs one tap and shows no wall of green ticks;
//  * a check that could not run is shown as unknown, never as a warning.

private func decode<T: Decodable>(_ t: T.Type, _ json: String) throws -> T {
    try HubCoding.decode(t, from: Data(json.utf8))
}

final class PreflightDecodingTests: XCTestCase {
    /// Verbatim from the hub: an SV08 Max file sent to the Snapmaker U1, which is the case the user named. Both stops
    /// are real and were produced against his two machines.
    let blocked = """
    {"blocked":true,
     "headline":"This file was prepared for Sovol SV08 MAX, and it starts the print with START_PRINT, which Snapmaker U1 does not have -- so the print would stop on its first line. And 1 other thing will stop it.",
     "stop":[{"check":"commands","severity":"stop",
              "sentence":"This file was prepared for Sovol SV08 MAX, and it starts the print with START_PRINT, which Snapmaker U1 does not have -- so the print would stop on its first line.",
              "fix":"Slice the file again with Snapmaker U1 chosen as the printer. The file was not sent and nothing on Snapmaker U1 was changed.",
              "measurement":{"unlisted":["START_PRINT"],"count":1,"prepared_for":"Sovol SV08 MAX"}},
             {"check":"travel","severity":"stop",
              "sentence":"This print does not fit on Snapmaker U1: it reaches X 483.9mm, past the 271.0mm it can reach.",
              "fix":"Make it smaller, move it on the plate, or send it to a bigger printer.","measurement":{}}],
     "look":[{"check":"nozzle","severity":"look","sentence":"This file was sliced for a 0.4mm nozzle and Snapmaker U1 says it has a 0.6mm one fitted.",
              "fix":"If you have changed the nozzle and not told the printer, this is nothing.","measurement":{}}],
     "skipped":[{"check":"bed_clear","severity":"skipped","sentence":"The hub did not check whether the bed is clear.",
                 "fix":"This printer has no camera, so nobody could look.","measurement":{}}]}
    """

    func testTheHubsPreflightShapeDecodes() throws {
        let p = try decode(Preflight.self, blocked)
        XCTAssertTrue(p.blocked)
        XCTAssertEqual(p.stop.count, 2)
        XCTAssertEqual(p.stop.map(\.check), ["commands", "travel"])
        XCTAssertEqual(p.look.map(\.check), ["nozzle"])
        XCTAssertEqual(p.skipped.map(\.check), ["bed_clear"])
        XCTAssertTrue(p.stop[0].sentence.contains("START_PRINT"))
        XCTAssertTrue(p.stop[1].sentence.contains("271.0mm"), "the limit the customer is up against must survive decoding")
    }

    func testEveryStopAndWarningCarriesBothASentenceAndAFix() throws {
        // NEVER refuse without naming the problem AND the remedy.
        let p = try decode(Preflight.self, blocked)
        for f in p.stop + p.look + p.skipped {
            XCTAssertFalse(f.sentence.isEmpty, "\(f.check) must say what is wrong")
            XCTAssertFalse(f.fix.isEmpty, "\(f.check) must say what to do about it")
        }
    }

    func testAMissingPreflightIsAbsentRatherThanAFalseAllClear() throws {
        // An older hub sends no `preflight` key at all. That must read as "not checked", never as "checked and
        // clean", and it must not make the transfer fail to decode.
        let t = try decode(QueueTransfer.self, #"{"entry_id":"a","printer_id":"p","state":"uploading"}"#)
        XCTAssertNil(t.preflight)
    }

    func testAnEmptyReportIsNotBlocked() throws {
        let p = try decode(Preflight.self, #"{"blocked":false,"headline":"Nothing wrong found.","stop":[],"look":[],"skipped":[]}"#)
        XCTAssertFalse(p.blocked)
        XCTAssertTrue(p.notesAfterSending.isEmpty, "a clean file has nothing to read after sending")
    }

    func testOnlyAPreflightStopCanBeSentAnyway() throws {
        // The scoping rule, as a unit. A 507 (no room) and a 502 (unreachable) are not things agreeing fixes:
        // the hub refuses the override for both by design, so a button there would do nothing.
        let p = try decode(Preflight.self, blocked)
        XCTAssertTrue(QueueFailure(status: 412, reason: "r", fix: "f", preflight: p).canSendAnyway)
        XCTAssertFalse(QueueFailure(status: 507, reason: "no room", fix: "f").canSendAnyway)
        XCTAssertFalse(QueueFailure(status: 502, reason: "offline", fix: "f").canSendAnyway)
        let clean = try decode(Preflight.self, #"{"blocked":false,"stop":[],"look":[],"skipped":[]}"#)
        XCTAssertFalse(QueueFailure(status: 412, reason: "r", fix: "f", preflight: clean).canSendAnyway,
                       "a report that is not blocked offers nothing to overrule")
        // BOTH HALVES OF THE GUARD, not just the report. A mutation showed that checking `blocked` alone was
        // protected only by the hub never attaching a report to another refusal. If one ever rode along on a
        // 507, agreeing still could not make room.
        XCTAssertFalse(QueueFailure(status: 507, reason: "no room", fix: "f", preflight: p).canSendAnyway,
                       "a full printer is not something the customer can agree past, report or no report")
        XCTAssertFalse(QueueFailure(status: 502, reason: "offline", fix: "f", preflight: p).canSendAnyway)
    }

    func testWarningsAndSkipsAreShownAfterSendingButWarningsComeFirst() throws {
        let p = try decode(Preflight.self, blocked)
        XCTAssertEqual(p.notesAfterSending.map(\.check), ["nozzle", "bed_clear"],
                       "what might go wrong is read before what nobody checked")
    }
}

// MARK: - The model, and the one tap

/// A hub that refuses the first Start with a pre-flight stop and accepts the second when told to send anyway.
/// It records what it was asked, so "the override was actually passed on" is a fact and not an assumption.
/// `MockHub` is an actor and cannot be subclassed, so this follows `RefusingQueueHub` in QueueTests.swift and
/// leans on the test-only `HubAPI` defaults for everything it does not care about.
private final class PreflightRefusingHub: HubAPI, @unchecked Sendable {
    var asked: [Bool] = []
    let report: Preflight
    /// What the refusal looks like. Defaults to the pre-flight stop; a test can make it a 507 to check that
    /// the override is scoped to the status and not merely to the presence of a report.
    var refusalStatus = 412
    var refusalReason: String?
    private let entries: [QueueEntry]

    init(report: Preflight) {
        self.report = report
        self.entries = [QueueEntry(id: "q-cable", name: "Cable clip", sizeBytes: 2_000_000)]
    }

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
        QueueSnapshot(entries: entries,
                      ready: [QueueReady(printerId: "core-one", printerName: "SV08 Max",
                                         entryId: "q-cable", entryName: "Cable clip",
                                         message: "SV08 Max is free. Start Cable clip?")])
    }

    func startQueued(id: String, printerId: String?, sendAnyway: Bool) async throws -> QueueTransfer {
        asked.append(sendAnyway)
        guard sendAnyway || !report.blocked else {
            throw QueueFailure(status: refusalStatus, reason: refusalReason ?? report.headline,
                               fix: report.stop.first?.fix ?? "", preflight: report)
        }
        return QueueTransfer(entryId: id, printerId: printerId ?? "core-one", printerName: "SV08 Max",
                             fileName: "Owl.gcode", state: .uploading, preflight: report)
    }

    func queueTransfer(id: String) async throws -> QueueTransfer {
        QueueTransfer(entryId: id, printerId: "core-one", printerName: "SV08 Max",
                      fileName: "Owl.gcode", state: .started, preflight: report)
    }
}

private func stopReport() -> Preflight {
    Preflight(blocked: true,
              headline: "This file was prepared for Sovol SV08 MAX, and it starts the print with START_PRINT, which Snapmaker U1 does not have -- so the print would stop on its first line.",
              stop: [.init(check: "commands", severity: "stop",
                           sentence: "This file was prepared for Sovol SV08 MAX, and it starts the print with START_PRINT, which Snapmaker U1 does not have -- so the print would stop on its first line.",
                           fix: "Slice the file again with Snapmaker U1 chosen as the printer. The file was not sent.")],
              look: [], skipped: [])
}

@MainActor
final class PreflightModelTests: XCTestCase {
    private func model(_ hub: HubAPI) -> QueueModel {
        let m = QueueModel(notifier: ReadyNotifier(post: { _, _ in }), pollIntervalNanos: 1_000_000)
        m.configure(hub: hub)
        return m
    }

    func testAPreflightStopIsShownAndOfferedAsSendAnyway() async {
        let hub = PreflightRefusingHub(report: stopReport())
        let m = model(hub)
        await m.refresh()
        await m.start("q-cable", on: "core-one")

        XCTAssertEqual(hub.asked, [false], "the first tap must never send anyway on its own")
        XCTAssertNil(m.transfers["q-cable"], "nothing was sent")
        let shown = m.blockedBy["q-cable"]
        XCTAssertNotNil(shown, "the report behind the refusal must be kept, or the screen has nothing to show")
        XCTAssertTrue(shown?.stop.first?.sentence.contains("START_PRINT") == true)
        XCTAssertFalse(shown?.stop.first?.fix.isEmpty == true, "a refusal must say how to fix it")
    }

    func testSendAnywayPassesTheOverrideOnAndTheSendHappens() async {
        let hub = PreflightRefusingHub(report: stopReport())
        let m = model(hub)
        await m.refresh()
        await m.start("q-cable", on: "core-one")
        XCTAssertNotNil(m.blockedBy["q-cable"])

        await m.start("q-cable", on: "core-one", sendAnyway: true)
        XCTAssertEqual(hub.asked, [false, true], "the override must reach the hub")
        XCTAssertEqual(m.transfers["q-cable"]?.state, .uploading)
        XCTAssertNil(m.blockedBy["q-cable"], "once it is sent there is nothing left to overrule")
    }

    func testARefusalThatIsNotAPreflightStopIsNotOfferedAsSendAnyway() async {
        // MockHub refuses q-dragon for lack of room. Agreeing cannot make room, so no override is offered.
        let m = model(MockHub(ticking: false))
        await m.refresh()
        await m.start("q-dragon", on: "core-one")
        XCTAssertNotNil(m.startProblems["q-dragon"], "the refusal is still shown in words")
        XCTAssertNil(m.blockedBy["q-dragon"], "a full printer is not something the customer can agree past")
    }

    /// THE VERSION THAT ACTUALLY PINS THE GUARD. The test above passed with `canSendAnyway` hardwired to
    /// `true`, so it pinned nothing: a no-room refusal carries no report, and `blockedBy[id] = nil` removes
    /// the key either way, so the button stayed away for the wrong reason. Here the refusal carries a BLOCKED
    /// report on a 507 -- the only shape where the guard itself is the thing keeping the button away.
    func testAFullPrinterIsNotOfferedAsSendAnywayEvenIfItCarriesAReport() async {
        let report = stopReport()
        let hub = PreflightRefusingHub(report: report)
        hub.refusalStatus = 507
        hub.refusalReason = "Cable clip is 412 MB, but SV08 Max has only 1 MB free."
        let m = model(hub)
        await m.refresh()
        await m.start("q-cable", on: "core-one")

        XCTAssertEqual(m.startProblems["q-cable"]?.contains("only 1 MB free"), true, "the reason is still shown")
        XCTAssertNil(m.blockedBy["q-cable"], "no override on a full printer, report or no report")
        XCTAssertNil(m.transfers["q-cable"], "and nothing was sent")
    }

    func testACleanSendCarriesNoWarningsToRead() async {
        let hub = PreflightRefusingHub(report: Preflight(blocked: false, headline: "Nothing wrong found."))
        let m = model(hub)
        await m.refresh()
        await m.start("q-cable", on: "core-one", sendAnyway: true)
        XCTAssertNil(m.blockedBy["q-cable"])
        XCTAssertEqual(m.transfers["q-cable"]?.preflight?.notesAfterSending.count, 0,
                       "a clean file is one tap, not a wall of ticks")
    }
}
