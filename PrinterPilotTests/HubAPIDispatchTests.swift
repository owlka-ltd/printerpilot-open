import XCTest
@testable import PrinterPilot

/// A method that lives ONLY in `extension HubAPI` is dispatched statically: called through the protocol type, the
/// extension's "hub too old" default runs and the real client's version never does. Found live (the hub never saw
/// `/v1/print-files` from the phone). Each test calls through `HubAPI`, as every screen does.
/// MUTATION: delete the matching requirement from `protocol HubAPI` (HubClient.swift) and the test goes red.
final class HubAPIDispatchTests: XCTestCase {
    private func hub(_ reply: @escaping (URLRequest) -> StubURLProtocol.Reply) -> HubAPI {
        StubURLProtocol.reset()
        StubURLProtocol.handler = { r, _ in reply(r) }
        return HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
    }

    private func asked(_ path: String) -> Bool { StubURLProtocol.seen.contains { $0.request.url?.path == path } }

    func testPrintFilesReachesTheHub() async throws {
        let h = hub { _ in .init(200, #"{"gcode":{"state":"kept","name":"a.gcode","sentence":"Kept on this Mac."},"source":null,"source_sentence":null}"#) }
        _ = try? await h.printFiles(printerId: "sv08-max", file: "a.gcode", startedAt: nil)
        XCTAssertTrue(asked("/v1/print-files"))
    }

    func testFindOriginalReachesTheHub() async throws {
        let h = hub { _ in .init(200, #"{"query":"dragon","local":[],"online":[],"searched":[]}"#) }
        _ = try? await h.findOriginal(printerId: "sv08-max", file: "a.gcode", online: false)
        XCTAssertTrue(asked("/v1/print-files/find-original"))
    }

    func testLinkPrintFileReachesTheHub() async throws {
        let h = hub { _ in .init(200, #"{"gcode":{"state":"kept","name":"a.gcode","sentence":""},"source":null,"source_sentence":null}"#) }
        _ = try? await h.linkPrintFile(printerId: "sv08-max", file: "a.gcode", path: "/x.3mf", libraryId: nil, scale: 0.6)
        XCTAssertTrue(asked("/v1/print-files/link"))
    }

    func testGcodeSettingsReachesTheHub() async throws {
        let h = hub { _ in .init(200, #"{"settings":{"wall_loops":"3"},"count":1}"#) }
        _ = try? await h.gcodeSettings(path: "/x.gcode")
        XCTAssertTrue(asked("/v1/files/gcode/settings"))
    }

    func testGcodeInfoAndCheckReachTheHub() async throws {
        let h = hub { _ in .init(200, "{}") }
        _ = try? await h.gcodeInfo(path: "/x.gcode")
        _ = try? await h.gcodeCheck(path: "/x.gcode", printerId: "sv08-max")
        XCTAssertTrue(asked("/v1/files/gcode"))
        XCTAssertTrue(asked("/v1/files/gcode/check"))
    }

    func testCopiesFitReachesTheHub() async throws {
        let h = hub { _ in .init(200, #"{"ok":true,"headline":"Fits 9 on the U1","printers":[]}"#) }
        let a = try await h.copiesFit(FitsRequest(path: "/x.3mf"))
        XCTAssertTrue(asked("/v1/adapt/fits"))
        XCTAssertEqual(a.headline, "Fits 9 on the U1")
    }

    func testCopiesFitOnAnOlderHubIsNotFoundNotAnError() async throws {
        let h = hub { _ in .init(404, "{}") }
        do { _ = try await h.copiesFit(FitsRequest(path: "/x.3mf")); XCTFail("should throw") }
        catch { XCTAssertEqual(error as? HubError, .notFound) }
    }

    /// MUTATION: delete `printElsewhere` from `protocol HubAPI`; the extension's "hub too old" default then runs and nothing is asked.
    func testPrintElsewhereReachesTheHubAndDecodesTheAnswer() async throws {
        let json = #"""
        {"printed_on":{"id":"sv08-max","name":"SV08 Max"},"model":{"path":"library/z.3mf","name":"Borealis dragon"},"no_model":null,
         "colours_needed":2,"any":true,
         "printers":[{"id":"a1","name":"Bambu A1","state":"idle","online":true,"can":true,"when":"now","why":null,
                      "note":"Printing now. It waits in its queue until this printer is free.",
                      "colours":[{"tool":1,"hex":"#00AE42","name":"Green","material":"PLA"},{"tool":2,"hex":null,"name":null,"material":null}],
                      "colours_text":"Green PLA"},
                     {"id":"ender","name":"Ender","state":"error","online":true,"can":false,"when":null,"why":"Ender is in an error state.",
                      "note":null,"colours":[],"colours_text":""}]}
        """#
        let h = hub { _ in .init(200, json) }
        let a = try await h.printElsewhere(printerId: "sv08-max", file: "a.gcode", startedAt: nil)
        XCTAssertTrue(asked("/v1/print-elsewhere"))
        XCTAssertEqual(a.printedOn?.id, "sv08-max")
        XCTAssertEqual(a.model?.name, "Borealis dragon")
        XCTAssertEqual(a.coloursNeeded, 2)
        XCTAssertEqual(a.printers.map(\.id), ["a1", "ender"])
        XCTAssertEqual(a.printers[0].coloursText, "Green PLA", "colours_text is read (snake_case)")
        XCTAssertEqual(a.printers[0].colours.first?.tool, 1)
        XCTAssertEqual(a.printers[0].when, "now")
        XCTAssertFalse(a.printers[1].can)
        XCTAssertEqual(a.printers[1].why, "Ender is in an error state.")
    }

    /// A null model decodes (the sheet then shows `no_model`). MUTATION: make `model` non-optional -> red.
    func testPrintElsewhereWithNoModelDecodes() throws {
        let json = #"{"printed_on":{"id":"x","name":"X"},"model":null,"no_model":"The model isn't on your Mac.","colours_needed":null,"any":false,"printers":[]}"#
        let a = try HubCoding.decode(PrintElsewhere.self, from: Data(json.utf8))
        XCTAssertNil(a.model)
        XCTAssertEqual(a.noModel, "The model isn't on your Mac.")
        XCTAssertFalse(a.any)
        XCTAssertTrue(a.printers.isEmpty)
    }
}

/// "TRY THE CONTROLS AGAIN". A Bambu that refused one of the hub's own unsigned commands has some controls hidden; its
/// note carries `retry: true`, and the button under it asks the hub to forget the refusal (`POST
/// /v1/printers/{id}/controls/retry`) and puts the capabilities the hub answers onto the printer.
@MainActor
final class ControlsRetryTests: XCTestCase {
    private func hub(_ reply: @escaping (URLRequest) -> StubURLProtocol.Reply) -> HubAPI {
        StubURLProtocol.reset()
        StubURLProtocol.handler = { r, _ in reply(r) }
        return HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
    }

    private func a1(notes: [PrinterNote]) -> Printer {
        var p = Printer(id: "bambu-a1", name: "Bambu A1", family: .bambu, brand: "Bambu", model: "A1", shape: .bedslinger,
                        tier: .control, online: true, state: .printing, capabilities: ["status", "stop", "pause", "resume"],
                        speedFactor: 1, speedLevel: nil, flowFactor: nil, lightOn: nil)
        p.notes = notes
        return p
    }

    private let learnedNote = PrinterNote(id: "bambu-signed-commands-only", text: "This printer refused a command.", retry: true)

    /// MUTATION: delete `retryControls` from `protocol HubAPI`, or change its path.
    func testTheButtonPostsToTheRetryRoute() async throws {
        let h = hub { _ in .init(200, #"{"forgotten":true,"capabilities":["stop","skip_objects"]}"#) }
        let a = try await h.retryControls(printerId: "bambu-a1")
        let sent = StubURLProtocol.seen.first { $0.request.url?.path == "/v1/printers/bambu-a1/controls/retry" }
        XCTAssertEqual(sent?.request.httpMethod, "POST")
        XCTAssertEqual(a, ControlsRetryAnswer(forgotten: true, capabilities: ["stop", "skip_objects"]))
    }

    func testOnlyANoteMarkedRetryOffersTheButton() throws {
        let marked = try HubCoding.decode(PrinterNote.self, from: Data(#"{"id":"x","text":"t","retry":true,"level":"info"}"#.utf8))
        let plain = try HubCoding.decode(PrinterNote.self, from: Data(#"{"id":"x","text":"t","level":"info"}"#.utf8))
        XCTAssertTrue(marked.offersRetry)
        XCTAssertFalse(plain.offersRetry, "the printer's own fun bit note has no way back from the app")
    }

    /// MUTATION: drop the `p.capabilities = answer.capabilities` line in `ControlsRetry.run`.
    func testTheAnswersCapabilitiesReachThePrinterAndTheNoteGoes() async {
        let h = hub { r in
            r.url?.path == "/v1/printers/bambu-a1/controls/retry"
                ? .init(200, #"{"forgotten":true,"capabilities":["status","stop","pause","resume","skip_objects","speed"]}"#)
                : .init(404, "{}")                  // the re-fetch fails: the answer alone must already have landed
        }
        let store = HubStore()
        store.configure(hub: h)
        store.upsert(a1(notes: [learnedNote]))
        let problem = await ControlsRetry.run(printerId: "bambu-a1", hub: h, store: store)
        XCTAssertNil(problem)
        XCTAssertTrue(store.printer(id: "bambu-a1")?.can("skip_objects") == true)
        XCTAssertTrue(store.printer(id: "bambu-a1")?.can("speed") == true)
        XCTAssertEqual(store.printer(id: "bambu-a1")?.notes.isEmpty, true)
    }

    func testAnOlderHubSaysSoInPlainWords() async {
        let h = hub { _ in .init(404, "{}") }
        let store = HubStore()
        store.configure(hub: h)
        store.upsert(a1(notes: [learnedNote]))
        let problem = await ControlsRetry.run(printerId: "bambu-a1", hub: h, store: store)
        XCTAssertEqual(problem, "This hub cannot do that yet. The controls come back by themselves within 12 hours.")
        XCTAssertEqual(store.printer(id: "bambu-a1")?.notes, [learnedNote], "nothing changes when the hub could not do it")
    }

    func testNoHubIsSaidNotSent() async {
        let problem = await ControlsRetry.run(printerId: "bambu-a1", hub: nil, store: nil)
        XCTAssertEqual(problem, "Not connected to the hub. Nothing was changed.")
    }

    func testTheButtonSaysItInPlainWords() {
        XCTAssertEqual(ControlsRetry.buttonWords, "Try the controls again")
    }

    func testTheDemoHubDropsTheNoteToo() async throws {
        let mock = MockHub(ticking: false)
        let first = try await mock.printers().first!
        let a = try await mock.retryControls(printerId: first.id)
        XCTAssertFalse(a.forgotten, "a demo printer with no learned refusal has nothing to forget")
        let asked = await mock.retriedControls
        XCTAssertEqual(asked, [first.id])
    }
}

/// THE PRINTER STREAMS MUST NOT STARVE COMMANDS (UX sweep). Each printer holds a `/stream` open; on the shared session's
/// few connections per host, seven printers' streams left no connection for anything else, and Pause never reached the hub.
/// The app's client puts the streams on their own pool. End to end: `SweepPrintersUITests`.
/// MUTATION: make `stream(printerId:)` use `self.session`, or default `streamSession` to `session`, and this goes red.
final class PrinterStreamsOwnPoolTests: XCTestCase {
    func testTheAppsClientStreamsOnItsOwnPoolWithRoomForEveryPrinter() {
        let c = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t")
        XCTAssertFalse(c.streamSession === URLSession.shared, "printer streams share the requests' connections")
        XCTAssertGreaterThanOrEqual(c.streamSession.configuration.httpMaximumConnectionsPerHost, 16)
    }

    func testAnInjectedSessionStillCarriesEverything() {
        let s = StubURLProtocol.session()
        let c = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: s)
        XCTAssertTrue(c.streamSession === s)
    }
}
