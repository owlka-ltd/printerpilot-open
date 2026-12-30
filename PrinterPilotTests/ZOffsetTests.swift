import SwiftUI
import XCTest
@testable import PrinterPilot

/// The Z-offset nudge on the live print screen (wave 1c).
///
/// FOUR THINGS ARE PINNED, EACH BY A DIFFERENT TEST:
///  * the request each button builds is the one the HUB's own test posts to a real hub (`hub/tests/test_z_offset_route.py`),
///    because both read `Fixtures/z-offset-wire.json` and neither carries its own idea of it;
///  * the card is on screen only while printing or paused, on a printer that declared `z_offset`;
///  * the buttons go through the state-bound command path (`PrinterCommandModel`), not around it;
///  * the real thing: with a local hub running (`hub/scripts/z_offset_rig_server.py`) the same requests go over HTTP to the
///    REAL hub and the offset comes back on the printer through the app's own decoder.
@MainActor
final class ZOffsetTests: XCTestCase {
    override func setUp() { StubURLProtocol.reset() }

    private struct Wire: Decodable {
        struct Req: Decodable { let label: String; let adjust: Double; let body: Body }
        struct Body: Decodable { let action: String; let args: [String: String] }
        let requests: [Req]
    }

    private func wire() throws -> [Wire.Req] {
        let url = try XCTUnwrap(Bundle(for: ZOffsetTests.self).url(forResource: "z-offset-wire", withExtension: "json"),
                                "z-offset-wire.json is not in the test bundle")
        return try JSONDecoder().decode(Wire.self, from: Data(contentsOf: url)).requests
    }

    private func printer(state: PrinterState = .printing, caps: [String] = ["status", "pause", "resume", "z_offset"],
                         online: Bool = true, z: Double? = -0.04) -> Printer {
        Printer(id: "u1", name: "U1", family: .moonraker, brand: "Snapmaker", model: "U1", shape: .toolchanger,
                tier: .control, online: online, state: state, capabilities: caps, zOffset: z)
    }

    // MARK: the request

    /// MUTANT: change `MOVE=1` to `MOVE=0`, or the step to 0.1, or the sign of "Closer" in `ZOffsetCard.send`.
    func testEveryButtonBuildsExactlyTheRequestTheHubTestPosts() throws {
        let reqs = try wire()
        XCTAssertEqual(reqs.count, 4, "two step sizes, two directions")
        XCTAssertEqual(Set(reqs.map { abs($0.adjust) }), Set(ZOffsetLogic.steps), "the fixture and the card offer the same steps")
        for r in reqs {
            let got = ZOffsetLogic.request(adjust: r.adjust)
            XCTAssertEqual(got.action, r.body.action, r.label)
            XCTAssertEqual(got.args, r.body.args.mapValues { JSONValue.string($0) }, r.label)
        }
    }

    func testTheStepSizesAreTheTwoOwnerAskedFor() {
        XCTAssertEqual(ZOffsetLogic.steps, [0.01, 0.05])
        XCTAssertEqual(ZOffsetLogic.line(adjust: -0.01), "SET_GCODE_OFFSET Z_ADJUST=-0.01 MOVE=1")
        XCTAssertEqual(ZOffsetLogic.line(adjust: 0.05), "SET_GCODE_OFFSET Z_ADJUST=0.05 MOVE=1")
    }

    func testNoStepEverExceedsTheHubsOwnLimit() {
        XCTAssertTrue(ZOffsetLogic.steps.allSatisfy { $0 <= ZOffsetLogic.hubLimit })
    }

    // MARK: when it is offered

    /// MUTANT: drop `p.state.isActiveJob` from `isOffered`, or the `can("z_offset")` test.
    func testItIsOfferedOnlyWhilePrintingOrPausedOnAPrinterThatDeclaresIt() {
        XCTAssertTrue(ZOffsetLogic.isOffered(for: printer(state: .printing)))
        XCTAssertTrue(ZOffsetLogic.isOffered(for: printer(state: .paused)))
        for s in [PrinterState.idle, .complete, .cancelled, .error] {
            XCTAssertFalse(ZOffsetLogic.isOffered(for: printer(state: s)), "\(s) is not a print in progress")
        }
        XCTAssertFalse(ZOffsetLogic.isOffered(for: printer(caps: ["status", "pause", "resume", "gcode_console"])),
                       "a printer that did not declare z_offset is not offered a nudge, even with a console")
        XCTAssertFalse(ZOffsetLogic.isOffered(for: printer(online: false)))
    }

    func testTheOffsetIsSaidInWordsAndAMissingOneIsSaidToo() {
        XCTAssertEqual(ZOffsetLogic.currentLine(-0.04), "Offset now -0.04 mm")
        XCTAssertEqual(ZOffsetLogic.currentLine(0.1), "Offset now +0.10 mm")
        XCTAssertEqual(ZOffsetLogic.currentLine(0), "Offset now +0.00 mm")
        XCTAssertTrue(ZOffsetLogic.currentLine(nil).contains("not reported"))
    }

    // MARK: what is on screen

    private func card(_ p: Printer) -> some View {
        ScrollView { ZOffsetCard(printer: p, run: { _, _ in }).padding() }
    }

    /// MUTANT: remove `ZOffsetCard(...)` from `PrinterDetailView.controls`, or its `isOffered` guard.
    func testTheCardIsDrawnWithBothButtonsAndTheLiveOffset() async {
        let ids = HostedUI.ids(await HostedUI.identifiers(in: card(printer())))
        XCTAssertTrue(ids.isSuperset(of: ["zOffsetCloser", "zOffsetFurther", "zOffsetStep", "zOffsetLive"]), "drawn: \(ids)")
    }

    func testTheCardIsAbsentWhenIdleOrWhenTheDriverDoesNotDeclareIt() async {
        for p in [printer(state: .idle), printer(caps: ["status", "pause", "resume"])] {
            let ids = HostedUI.ids(await HostedUI.identifiers(in: card(p)))
            XCTAssertTrue(ids.isDisjoint(with: ["zOffsetCloser", "zOffsetFurther"]), "drawn: \(ids)")
        }
    }

    func testThePrinterPageActuallyHostsTheCard() async {
        let app = AppModel(settings: HubSettings(), arguments: ["--mockhub"],
                           pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                           identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
        await app.store.refresh()
        let p = try? XCTUnwrap(app.store.printers.first { $0.state == .printing && $0.can("z_offset") })
        XCTAssertNotNil(p, "the mock hub's printing printer declares z_offset")
        guard let p else { return }
        let page = NavigationStack { PrinterDetailView(printerId: p.id) }
            .environmentObject(app).environmentObject(app.store).environmentObject(app.queue)
        let ids = HostedUI.ids(await HostedUI.identifiers(in: page, size: CGSize(width: 390, height: 3000), wait: 2.0))
        XCTAssertTrue(ids.contains("zOffsetCloser"), "the live print screen offers the nudge; drawn: \(ids.sorted().prefix(40))")
    }

    // MARK: the send path

    /// The buttons' closure is `run`; wired as the screen wires it, a tap becomes a state-bound POST to the commands route.
    func testATapIsAStateBoundPostToTheHubsCommandsRoute() async throws {
        let reqs = try wire()
        StubURLProtocol.handler = { _, _ in .init(200) }
        let hub = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "tok", session: StubURLProtocol.session())
        let p = printer()
        let model = PrinterCommandModel(hub: hub, printerId: p.id, printerProvider: { p })
        for r in reqs {
            let sent = ZOffsetLogic.request(adjust: r.adjust)
            await model.run(sent.action, args: sent.args)
        }
        XCTAssertEqual(StubURLProtocol.seen.count, 4)
        for (seen, r) in zip(StubURLProtocol.seen, reqs) {
            XCTAssertEqual(seen.request.url?.path, "/v1/printers/u1/commands")
            let body = StubURLProtocol.json(seen.body)
            XCTAssertEqual(body["action"] as? String, r.body.action)
            XCTAssertEqual((body["args"] as? [String: String]), r.body.args)
            XCTAssertEqual(body["expect_state"] as? String, "printing", "bound to the state the screen showed")
        }
    }

    // MARK: against the real hub

    /// The real chain, when a local hub is running:
    ///   `python3 hub/scripts/z_offset_rig_server.py`  prints  {"hub","token","klipper"}
    ///   `TEST_RUNNER_PP_Z_OFFSET_RIG='<hub>|<token>|<klipper>' xcodebuild test ...`
    /// Each fixture request goes over HTTP to the REAL hub, which sends it to a fake Klipper that applies it; the printer then
    /// comes back through THIS app's decoder with the offset moved, and the fake printer's own record shows the exact line.
    func testTheRealHubAppliesEveryRequestAndTheNewOffsetDecodesOnThePrinter() async throws {
        guard let spec = ProcessInfo.processInfo.environment["PP_Z_OFFSET_RIG"], spec.split(separator: "|").count == 3 else {
            throw XCTSkip("no local hub: run hub/scripts/z_offset_rig_server.py and pass PP_Z_OFFSET_RIG=<hub>|<token>|<klipper>")
        }
        let parts = spec.split(separator: "|").map(String.init)
        let hub = HTTPHubClient(baseURL: try XCTUnwrap(URL(string: parts[0])), token: parts[1])
        let klipper = try XCTUnwrap(URL(string: parts[2]))

        var current = try await hub.printer(id: "u1")
        XCTAssertTrue(current.can("z_offset"), "the real hub declares the capability")
        XCTAssertEqual(current.state, .printing)
        XCTAssertTrue(ZOffsetLogic.isOffered(for: current), "and so the card is offered for it")
        var z = try XCTUnwrap(current.zOffset, "the real hub reports the live offset and this app decodes it")

        let model = PrinterCommandModel(hub: hub, printerId: "u1", printerProvider: { current })
        var expectedLines: [String] = []
        for r in try wire() {
            let sent = ZOffsetLogic.request(adjust: r.adjust)
            await model.run(sent.action, args: sent.args)
            XCTAssertNil(model.lastResult?.error, "\(r.label): \(model.lastResult?.error ?? "")")
            XCTAssertNil(model.pending, "\(r.label): the real hub asked for a card; a nudge must pass without one")
            expectedLines.append(r.body.args["line"] ?? "")
            current = try await hub.printer(id: "u1")
            z += r.adjust
            XCTAssertEqual(try XCTUnwrap(current.zOffset), z, accuracy: 0.0006, r.label)
        }
        let (data, _) = try await URLSession.shared.data(from: klipper.appendingPathComponent("_posted"))
        let posted = (try JSONSerialization.jsonObject(with: data) as? [String: Any])?["posted"] as? [String]
        XCTAssertEqual(posted, expectedLines, "the fake printer received exactly these lines, in order, once each")
    }
}
