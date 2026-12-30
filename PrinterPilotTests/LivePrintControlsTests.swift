import SwiftUI
import XCTest
@testable import PrinterPilot

/// THE LIVE PRINT CONTROLS. The user, on "Print details" for a print that was printing on the U1
///
/// Pinned in three layers:
///  1. the rules (`LiveControlsLogic`) -- when a print's page is live, what each head is called, when flow is offered;
///  2. the send path -- a confirmed cancel or skip is ONE question to him, not two, and nothing else is auto-answered;
///  3. the screens, hosted in a real window -- a running print's page draws the controls, a finished one draws none, the
///     printer's page still draws them, a Bambu gets its four speed settings and no flow.
@MainActor
final class LivePrintControlsTests: XCTestCase {
    override func setUp() { StubURLProtocol.reset() }

    private func printer(id: String = "u1", family: PrinterFamily = .moonraker, state: PrinterState = .printing,
                         tier: CapabilityTier = .control, online: Bool = true, file: String? = "Macaroon_fidget-U1-9up.gcode",
                         caps: [String] = ["status", "pause", "resume", "stop", "speed", "temps", "fans", "light",
                                           "skip_objects", "z_offset"],
                         flow: Double? = 1.0, speedLevel: String? = nil, lightOn: Bool? = nil) -> Printer {
        var p = Printer(id: id, name: id.uppercased(), family: family, brand: "Snapmaker", model: "U1", shape: .toolchanger,
                        tier: tier, online: online, state: state, capabilities: caps, speedFactor: 1.0, speedLevel: speedLevel,
                        flowFactor: flow, lightOn: lightOn)
        if let file {
            p.job = .init(file: file, startedAt: nil, progress: 0.4, layer: nil, totalLayers: nil, etaAt: nil, etaConfidence: nil,
                          thumbnailUrl: nil, plasticG: nil, toolsUsed: [0])
        }
        return p
    }

    private func run(_ state: String = "in_progress", file: String = "Macaroon_fidget-U1-9up.gcode",
                     printerId: String = "u1") -> PrintRun {
        PrintRun(printId: "r1", file: file, startedAt: Date(timeIntervalSince1970: 1_767_000_000), endedAt: nil, durationS: 600,
                 state: state, frames: 0, hasVideo: false, flags: [], segments: [], printerId: printerId)
    }

    // MARK: 1. the rules

    /// MUTANT: drop `run.state == "in_progress"`, `p.state.isActiveJob`, `!p.isOffline`, `p.tier != .watch` or `sameFile`.
    func testAPrintsPageIsLiveOnlyWhileThatPrintIsRunningOnAPrinterWeControl() {
        XCTAssertTrue(LiveControlsLogic.isLive(run: run(), printer: printer()))
        XCTAssertTrue(LiveControlsLogic.isLive(run: run(), printer: printer(state: .paused)), "paused is still a print to control")
        XCTAssertFalse(LiveControlsLogic.isLive(run: run("complete"), printer: printer()), "a finished print gets no buttons")
        XCTAssertFalse(LiveControlsLogic.isLive(run: run(), printer: printer(state: .idle)))
        XCTAssertFalse(LiveControlsLogic.isLive(run: run(), printer: printer(online: false)))
        XCTAssertFalse(LiveControlsLogic.isLive(run: run(), printer: printer(tier: .watch)))
        XCTAssertFalse(LiveControlsLogic.isLive(run: run(), printer: nil))
        XCTAssertFalse(LiveControlsLogic.isLive(run: run(file: "something_else.gcode"), printer: printer()),
                       "a stale running row must not grow buttons that act on a DIFFERENT print")
        XCTAssertTrue(LiveControlsLogic.isLive(run: run(file: "gcodes/Macaroon_fidget-U1-9up.gcode"), printer: printer()),
                      "the same file seen through a folder is the same print")
        XCTAssertTrue(LiveControlsLogic.isLive(run: run(), printer: printer(file: nil)), "no job file reported: trust the hub's row")
    }

    func testEachHeadIsNamedTheWayTheU1NamesThem() {
        XCTAssertEqual(LiveControlsLogic.nozzleTitle(index: 0, count: 1), "Nozzle")
        XCTAssertEqual((0..<4).map { LiveControlsLogic.nozzleTitle(index: $0, count: 4) }, ["Head 1", "Head 2", "Head 3", "Head 4"])
    }

    /// MUTANT: make `offersFlow` ignore `flowFactor`.
    func testFlowIsOfferedOnlyWhenThePrinterSaidItsFlow() {
        XCTAssertTrue(LiveControlsLogic.offersFlow(printer()))
        XCTAssertFalse(LiveControlsLogic.offersFlow(printer(flow: nil)), "a Bambu has no flow command; an old hub sent no value")
        XCTAssertFalse(LiveControlsLogic.offersFlow(printer(state: .idle)))
    }

    func testTheTemperatureNoteSaysTheHubsBand() {
        XCTAssertEqual(LiveControlsLogic.tempNote(heater: "nozzle", printing: true),
                       "During a print, 170 to 300° goes straight through. Off, or lower, asks you first.")
        XCTAssertEqual(LiveControlsLogic.tempNote(heater: "bed", printing: true),
                       "During a print, 40 to 110° goes straight through. Off, or lower, asks you first.")
        XCTAssertEqual(LiveControlsLogic.lightLine(true), "The light is on.")
        XCTAssertNil(LiveControlsLogic.lightLine(nil), "no reading, no claim")
    }

    // MARK: 2. the send path

    private static let card = #"{"confirm_token":"tok-1","expires_in_s":60,"card":{"title":"Confirm: stop","what_happens":"Stop.","why_risky":"Cannot be undone."}}"#

    private func hubAnswering428ThenOK() -> HTTPHubClient {
        StubURLProtocol.handler = { _, body in
            StubURLProtocol.json(body)["confirm_token"] == nil ? .init(428, Self.card) : .init(200, #"{"ok":true}"#)
        }
        return HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
    }

    /// MUTANT: drop the `alreadyConfirmed` branch in `PrinterCommandModel.submit` (he is asked twice), or make it answer
    /// every card (then a plain run would be auto-approved, which the next test catches).
    func testACancelHeAlreadyConfirmedIsOneQuestionNotTwo() async {
        let p = printer()
        let model = PrinterCommandModel(hub: hubAnswering428ThenOK(), printerId: p.id, printerProvider: { p })
        await model.runConfirmed("stop")
        XCTAssertNil(model.pending, "no second card for the cancel he just confirmed")
        XCTAssertEqual(StubURLProtocol.seen.count, 2)
        let resend = StubURLProtocol.json(StubURLProtocol.seen.last?.body)
        XCTAssertEqual(resend["confirm_token"] as? String, "tok-1")
        XCTAssertEqual(resend["expect_state"] as? String, "printing", "still state-bound")
        XCTAssertEqual(resend["action"] as? String, "stop")
        XCTAssertEqual(model.banner?.kind, .success)
    }

    func testAnOrdinaryControlThatTheHubCardsStillShowsTheCard() async {
        let p = printer()
        let model = PrinterCommandModel(hub: hubAnswering428ThenOK(), printerId: p.id, printerProvider: { p })
        await model.run("temp", args: ["heater": .string("nozzle"), "target": .number(0)])
        XCTAssertNotNil(model.pending, "a heater turned off mid-print is the hub's question to put to him")
        XCTAssertEqual(StubURLProtocol.seen.count, 1, "nothing auto-answered")
    }

    // MARK: 3. the screens

    private func app() async -> AppModel {
        let a = AppModel(settings: HubSettings(), arguments: ["--mockhub"],
                         pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                         identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
        await a.store.refresh()
        return a
    }

    private func drawn<V: View>(_ v: V, _ a: AppModel, height: CGFloat = 4000) async -> Set<String> {
        let view = v.environmentObject(a).environmentObject(a.store).environmentObject(a.queue)
        return HostedUI.ids(await HostedUI.identifiers(in: view, size: CGSize(width: 390, height: height), wait: 2.0))
    }

    private static let liveControls: Set<String> = ["pauseButton", "stopButton", "speedSlider", "flowSlider", "zOffsetCloser",
                                                    "nozzleRow", "bedRow", "lightOn", "lightState", "liveSkipObjects"]

    /// THE SCREEN THE USER WAS LOOKING AT. MUTANT: delete the `LivePrintControls` block from `JobDetailView`.
    func testARunningPrintsPageDrawsEveryControl() async throws {
        let a = await app()
        let p = try XCTUnwrap(a.store.printer(id: "sv08-max"))
        XCTAssertEqual(p.state, .printing)
        let r = run(file: p.job?.file ?? "", printerId: p.id)
        let ids = await drawn(JobDetailView(run: r, printer: p, model: nil, hub: a.hub), a)
        let missing = Self.liveControls.subtracting(ids)
        XCTAssertTrue(missing.isEmpty, "missing on a running print's page: \(missing.sorted()); drawn: \(ids.sorted())")
        XCTAssertFalse(ids.contains("homeAll"), "moving the head is not a mid-print control")
    }

    func testAPausedFourHeadPrintGetsResumeAndEveryHead() async throws {
        let a = await app()
        let p = try XCTUnwrap(a.store.printer(id: "u1"))
        XCTAssertEqual(p.state, .paused)
        let ids = await drawn(JobDetailView(run: run(file: p.job?.file ?? "", printerId: p.id), printer: p, model: nil, hub: a.hub), a)
        XCTAssertTrue(ids.isSuperset(of: ["resumeButton", "stopButton", "nozzleRow-0", "nozzleRow-1", "nozzleRow-2", "nozzleRow-3"]),
                      "drawn: \(ids.sorted())")
        XCTAssertFalse(ids.contains("pauseButton"))
    }

    func testAFinishedPrintsPageDrawsNoControls() async throws {
        let a = await app()
        let p = try XCTUnwrap(a.store.printer(id: "sv08-max"))
        let ids = await drawn(JobDetailView(run: run("complete", file: "benchy_petg.gcode", printerId: p.id), printer: p,
                                            model: nil, hub: a.hub), a)
        XCTAssertTrue(ids.isDisjoint(with: Self.liveControls), "a finished print is history: \(ids.intersection(Self.liveControls))")
    }

    /// MUTANT: drop `LivePrintControls` from `PrinterDetailContent`.
    func testThePrintersOwnPageStillDrawsThemWithTheIdleCards() async throws {
        let a = await app()
        let ids = await drawn(NavigationStack { PrinterDetailView(printerId: "sv08-max") }, a)
        // Redesign: Pause and Stop are the page's PINNED bar (phone-02), not a card in the list; the controls are the Control
        // section's, and "Skip an object" sits there too, offered only when the file names its objects.
        XCTAssertTrue(ids.isSuperset(of: ["barPause", "barStop", "speedSlider", "zOffsetCloser", "nozzleRow"]),
                      "drawn: \(ids.sorted())")
        let p = a.store.printer(id: "sv08-max")!
        XCTAssertEqual(ids.contains("liveSkipObjects"), ControlLogic.offersSkip(p))
    }

    /// Bambu Handy's four speed settings, and no flow (a Bambu has no flow command, so the slider would only refuse).
    /// MUTANT: drop the `printer.family == .bambu` branch in `TuningCard`.
    func testABambuGetsItsFourSpeedsAndNoFlow() async {
        let a1 = printer(id: "a1", family: .bambu, flow: nil, speedLevel: "Standard")
        let view = ScrollView { TuningCard(printer: a1, run: { _, _ in }).padding() }
        let ids = HostedUI.ids(await HostedUI.identifiers(in: view))
        XCTAssertTrue(ids.isSuperset(of: ["speedLevel-Silent", "speedLevel-Standard", "speedLevel-Sport", "speedLevel-Ludicrous"]),
                      "drawn: \(ids.sorted())")
        XCTAssertTrue(ids.isDisjoint(with: ["speedSlider", "flowSlider"]))
    }

    func testAKlipperPrinterWithNoFlowReadingGetsNoFlowSlider() async {
        let view = ScrollView { TuningCard(printer: printer(flow: nil), run: { _, _ in }).padding() }
        let ids = HostedUI.ids(await HostedUI.identifiers(in: view))
        XCTAssertTrue(ids.contains("speedSlider") && !ids.contains("flowSlider"), "drawn: \(ids.sorted())")
    }
}
