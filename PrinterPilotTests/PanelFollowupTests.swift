import XCTest
@testable import PrinterPilot

/// Three follow-ups to the printer page panels: no Delete on the file being printed; "Save changed settings and restart"
/// never while printing or paused; and no "Printer not found" flash when the route to the Mac changes.
@MainActor
final class PanelFollowupTests: XCTestCase {
    private func printer(_ state: PrinterState, job file: String?) async throws -> Printer {
        var p = try await MockHub(ticking: false).printer(id: "sv08-max")
        p.state = state
        if let file { p.job?.file = file } else { p.job = nil }
        return p
    }

    // MARK: delete

    /// MUTATION: make `offersDelete` ignore `isPrintingFile`.
    func testDeleteIsNotOfferedForTheFileBeingPrintedOrPaused() async throws {
        for state in [PrinterState.printing, .paused] {
            let p = try await printer(state, job: "16x_Wyverns_60pct_SV08Max.gcode")
            XCTAssertFalse(PanelLogic.offersDelete("16x_Wyverns_60pct_SV08Max.gcode", printer: p), "\(state)")
            XCTAssertFalse(PanelLogic.offersDelete("old/16x_Wyverns_60pct_SV08Max.gcode", printer: p), "a folder does not hide it")
            XCTAssertTrue(PanelLogic.offersDelete("benchy.gcode", printer: p), "other files can still be deleted mid-print")
        }
        let idle = try await printer(.complete, job: "16x_Wyverns_60pct_SV08Max.gcode")
        XCTAssertTrue(PanelLogic.offersDelete("16x_Wyverns_60pct_SV08Max.gcode", printer: idle), "once it has finished, it can go")
    }

    func testABambuJobNamedWithoutItsExtensionStillMatches() async throws {
        let p = try await printer(.printing, job: "Dragon")
        XCTAssertTrue(PanelLogic.isPrintingFile("/cache/Dragon.gcode.3mf", printer: p))
        XCTAssertTrue(PanelLogic.isPrintingFile("/cache/Dragon.3mf", printer: p))
        XCTAssertFalse(PanelLogic.isPrintingFile("/cache/Dragonfly.3mf", printer: p))
    }

    // MARK: save config

    /// MUTATION: drop `!p.state.isActiveJob` and `isIdle` from `offersSaveConfig`.
    func testSaveConfigIsNeverOfferedWhilePrintingOrPaused() async throws {
        for state in [PrinterState.printing, .paused] {
            let busy = try await printer(state, job: "x.gcode")
            XCTAssertFalse(PanelLogic.offersSaveConfig(pending: true, printer: busy), "\(state)")
        }
        let idle = try await printer(.idle, job: nil)
        XCTAssertTrue(PanelLogic.offersSaveConfig(pending: true, printer: idle))
        XCTAssertFalse(PanelLogic.offersSaveConfig(pending: false, printer: idle))
        XCTAssertFalse(PanelLogic.offersSaveConfig(pending: nil, printer: idle))
    }

    /// The question was asked on an idle printer; a print started before he answered. The send is bound to the state he was
    /// asked in, so the hub refuses it (409) instead of the auto-answered card carrying SAVE_CONFIG into a print.
    func testAConfirmedIdleOnlyActionIsRefusedIfAPrintStartedMeanwhile() async throws {
        let hub = MockHub(ticking: false)
        let now = try await hub.printer(id: "sv08-max")      // printing in the demo hub
        let model = PrinterCommandModel(hub: hub, printerId: "sv08-max", printerProvider: { now })
        await model.runConfirmed("gcode", args: ["line": .string("SAVE_CONFIG")], askedWhile: .idle)
        XCTAssertEqual(model.lastResult?.error, PrinterCommandModel.stateChangedError)
        let sent = await hub.sentLog
        XCTAssertFalse(sent.contains { $0.command.action == "gcode" }, "nothing reached the printer")
    }

    // MARK: no "Printer not found" flash

    /// MUTATION: remove `if keepPrinters { return }` from `HubStore.configure`.
    func testARouteChangeKeepsThePrintersOnScreen() async {
        let hub = MockHub(ticking: false)
        let store = HubStore()
        store.configure(hub: hub)
        await store.refresh()
        XCTAssertNotNil(store.printer(id: "sv08-max"))
        var gaps = 0
        let watch = store.printersPublisher.sink { if $0.first(where: { $0.id == "sv08-max" }) == nil { gaps += 1 } }
        store.configure(hub: hub, sameHub: true)          // home network <-> relay
        await store.refresh()
        watch.cancel()
        XCTAssertEqual(gaps, 0, "the SV08 vanished for a moment during a route switch")
        XCTAssertEqual(store.phase, .ready)
    }

    func testADifferentHubStillStartsEmpty() async {
        let store = HubStore()
        store.configure(hub: MockHub(ticking: false))
        await store.refresh()
        store.configure(hub: MockHub(ticking: false))
        XCTAssertTrue(store.printers.isEmpty, "another Mac's printers are not these")
    }

    func testNotFoundOnlyAfterTheGraceAndOnlyWhenTheHubAnswered() {
        let t0 = Date()
        XCTAssertFalse(PrinterPageLogic.showsNotFound(missingSince: t0, now: t0.addingTimeInterval(3), storeReady: true))
        XCTAssertFalse(PrinterPageLogic.showsNotFound(missingSince: t0, now: t0.addingTimeInterval(60), storeReady: false))
        XCTAssertTrue(PrinterPageLogic.showsNotFound(missingSince: t0, now: t0.addingTimeInterval(PrinterPageLogic.missingGrace),
                                                     storeReady: true))
    }
}
