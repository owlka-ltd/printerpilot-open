import SwiftUI
import XCTest
@testable import PrinterPilot

/// The printer page's panels: the page "Printing >" opens has its own button under Issues, and it also holds the bed mesh and the
/// file viewers.
///
/// The wire shapes are decoded from `Fixtures/printer-panels.json`, which is the HUB'S OWN OUTPUT for an SV08 Max and U1
/// (`hub/tests/test_printer_panel_wire.py` fails if it goes stale), so a decode that passes here decodes his printers.
@MainActor
final class PrinterPanelsTests: XCTestCase {
    private func wire() throws -> [String: Any] {
        let url = try XCTUnwrap(Bundle(for: Self.self).url(forResource: "printer-panels", withExtension: "json"),
                                "printer-panels.json is not in the test bundle")
        return try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: Any])
    }

    private func decode<T: Decodable>(_ t: T.Type, _ printer: String, _ key: String) throws -> T {
        let p = try XCTUnwrap(try wire()[printer] as? [String: Any])
        let data = try JSONSerialization.data(withJSONObject: XCTUnwrap(p[key]))
        return try HubCoding.decode(t, from: data)
    }

    // MARK: the hub's real shapes decode

    func testEveryPanelShapeDecodesForBothRealPrinters() throws {
        for printer in ["sv08", "u1"] {
            let console = try decode(ConsoleLog.self, printer, "console")
            XCTAssertFalse(console.entries.isEmpty, printer)
            let cat = try decode(CommandCatalog.self, printer, "catalog")
            XCTAssertGreaterThan(cat.commands.count, 100, printer)
            XCTAssertEqual(cat.zOffsetSave, "Z_OFFSET_APPLY_PROBE", printer)
            let temps = try decode(TempHistory.self, printer, "temps_history")
            XCTAssertFalse(temps.sensors.isEmpty, printer)
            let sys = try decode(PrinterSystem.self, printer, "system")
            XCTAssertEqual(sys.klipper?.state, "ready", printer)
            XCTAssertNotNil(sys.host?.cpuTempC, printer)
            XCTAssertNotNil(sys.inputShaper?.x?.freqHz, printer)
            XCTAssertGreaterThan(sys.totals?.jobs ?? 0, 0, printer)
            _ = try decode(MeshProfiles.self, printer, "mesh_profiles")
            _ = try decode(EndstopReading.self, printer, "endstops")
        }
        let u1 = try decode(TempHistory.self, "u1", "temps_history")
        XCTAssertEqual(Array(u1.sensors.prefix(4).map(\.label)), ["Head 1", "Head 2", "Head 3", "Head 4"])
    }

    // MARK: macros

    func testMacroGroupsHideHelpersPutFilamentFirstAndAskForUnreadMacros() throws {
        let cat = try decode(CommandCatalog.self, "sv08", "catalog")
        let groups = PanelLogic.macroGroups(cat)
        XCTAssertEqual(groups.first?.kind, "filament")
        let all = groups.flatMap(\.commands)
        XCTAssertFalse(all.contains { $0.name.hasPrefix("_") }, "helper macros are not buttons")
        XCTAssertFalse(all.contains { !$0.macro }, "only the printer's own macros are buttons")
        let load = try XCTUnwrap(all.first { $0.name == "LOAD_FILAMENT" })
        XCTAssertTrue(load.asksFirst)
        let pause = try XCTUnwrap(all.first { $0.name == "PAUSE" })
        XCTAssertFalse(pause.asksFirst, "a command the profile already passes runs on one tap")
    }

    func testConsoleAutocomplete() throws {
        let cat = try decode(CommandCatalog.self, "sv08", "catalog")
        XCTAssertTrue(PanelLogic.suggestions(for: "quad", in: cat).contains("QUAD_GANTRY_LEVEL"))
        XCTAssertTrue(PanelLogic.suggestions(for: "BED_MESH", in: cat).contains("BED_MESH_CALIBRATE"))
        XCTAssertTrue(PanelLogic.suggestions(for: "", in: cat).isEmpty)
        XCTAssertTrue(PanelLogic.suggestions(for: "G28 X", in: cat).isEmpty, "nothing once the command word is finished")
        XCTAssertFalse(PanelLogic.suggestions(for: "C", in: cat).contains { $0.hasPrefix("_") })
        XCTAssertFalse(PanelLogic.suggestions(for: "_", in: cat).isEmpty, "helpers once the underscore is typed")
        XCTAssertLessThanOrEqual(PanelLogic.suggestions(for: "S", in: cat).count, 6)
    }

    func testConsoleHistoryKeepsTheNewestTwentyWithoutRepeats() {
        let d = UserDefaults(suiteName: "pp-console-\(UUID().uuidString)")!
        var h = ConsoleHistory(printerId: "p", defaults: d)
        for i in 0..<25 { h.push("M117 \(i)") }
        h.push("M117 10")
        XCTAssertEqual(h.lines.count, ConsoleHistory.cap)
        XCTAssertEqual(h.lines.first, "M117 10")
        XCTAssertEqual(h.lines.filter { $0 == "M117 10" }.count, 1)
        XCTAssertEqual(ConsoleHistory(printerId: "p", defaults: d).lines, h.lines, "kept on the phone")
        XCTAssertTrue(ConsoleHistory(printerId: "other", defaults: d).lines.isEmpty, "per printer")
    }

    // MARK: presets

    func testPresetsSetEveryHeadAndTheBedAndAreNotOfferedMidPrint() async throws {
        let hub = MockHub(ticking: false)
        var u1 = try await hub.printer(id: "u1")
        u1.state = .idle
        let reqs = PanelLogic.presetRequests(u1, nozzle: 240, bed: 80)
        XCTAssertEqual(reqs.count, (u1.temps?.nozzles.count ?? 0) + 1)
        if (u1.temps?.nozzles.count ?? 0) > 1 { XCTAssertNotNil(reqs[0]["tool"]) }
        XCTAssertEqual(reqs.last?["heater"], .string("bed"))
        XCTAssertTrue(PanelLogic.offersPresets(u1))
        u1.state = .printing
        XCTAssertFalse(PanelLogic.offersPresets(u1), "one tap of PLA on a PETG print would pass the hub unasked")
    }

    // MARK: deleting a file

    /// Asked once, in words, in the app; the hub's card for the same delete is answered for him; the file is gone.
    func testDeletingAFileAsksOnceThenRemovesExactlyThatFile() async throws {
        let hub = MockHub(ticking: false)
        let before = try await hub.files(printerId: "sv08-max")
        let victim = try XCTUnwrap(before.last)
        let p = try await hub.printer(id: "sv08-max")
        let model = PrinterCommandModel(hub: hub, printerId: "sv08-max", printerProvider: { p })
        await model.runConfirmed("delete_file", args: PanelLogic.deleteArgs(path: victim.path))
        XCTAssertNil(model.pending, "no second card for the decision he just made")
        let after = try await hub.files(printerId: "sv08-max")
        XCTAssertEqual(after.count, before.count - 1)
        XCTAssertFalse(after.contains { $0.path == victim.path })
    }

    func testAPlainDeleteRequestAlwaysGetsTheHubsCard() async throws {
        let hub = MockHub(ticking: false)
        let p = try await hub.printer(id: "core-one")
        let out = try await hub.send(CommandRequest(action: "delete_file", args: ["path": .string("x.gcode")], expectState: p.state),
                                     to: "core-one")
        guard case .needsConfirmation = out else { return XCTFail("delete must ask in every state, got \(out)") }
    }

    // MARK: the way in

    func testControlsButtonShowsOnEveryControllablePrinterWithAJob() async throws {
        let hub = MockHub(ticking: false)
        let sv = try await hub.printer(id: "sv08-max")
        XCTAssertTrue(CardControlsButton.shows(for: sv))
        var watch = sv
        watch.tier = .watch
        XCTAssertFalse(CardControlsButton.shows(for: watch))
        var nojob = sv
        nojob.job = nil
        XCTAssertFalse(CardControlsButton.shows(for: nojob))
    }

    // MARK: temperature graph fallback

    func testTheGraphFallsBackToWhatThePageHasSeen() async throws {
        let hub = MockHub(ticking: false)
        let p = try await hub.printer(id: "sv08-max")
        var local: [String: [Double]] = [:]
        local = TempGraphLogic.append(local, temps: p.temps)
        XCTAssertTrue(TempGraphLogic.series(history: nil, local: local, printer: p).isEmpty, "one reading is not a line")
        local = TempGraphLogic.append(local, temps: p.temps)
        let s = TempGraphLogic.series(history: nil, local: local, printer: p)
        XCTAssertEqual(s.first?.label, "Nozzle")
        for _ in 0..<200 { local = TempGraphLogic.append(local, temps: p.temps) }
        XCTAssertEqual(local["Nozzle"]?.count, TempGraphLogic.localCap)
    }

    // MARK: hosted: the sections are ON the page, and the button is ON the card

    private func app() async -> AppModel {
        let a = AppModel(settings: HubSettings(), arguments: ["--mockhub"],
                         pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                         identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
        await a.store.refresh()
        return a
    }

    func testThePrinterPageDrawsBedMeshFilesMacrosAndSystem() async {
        let a = await app()
        let page = NavigationStack { PrinterDetailView(printerId: "sv08-max") }
            .environmentObject(a).environmentObject(a.store).environmentObject(a.queue)
        // Redesign: the page is four sections, and these panels are behind More (Files, Bed mesh, Macros, Config), one tap
        // in, each the same view as before. So: the page carries the More doors, and the panels view draws them all.
        // 4,200 points tall: on iOS 27.2 the More list ends near 3,660 with the skip-objects row above it,
        // and `identifiers` reports only what lies wholly inside the window, so at 3,600 a list that is drawn read as missing.
        let ids = HostedUI.ids(await HostedUI.identifiers(in: page, size: CGSize(width: 390, height: 4200), wait: 3))
        XCTAssertTrue(ids.contains("moreList"), "the More section is on the page. Drawn: \(ids.sorted().prefix(60))")
        guard let hub = a.hub else { return XCTFail("no hub") }
        let catalog = try? await hub.commandCatalog(printerId: "sv08-max")
        let panels = ScrollView {
            PrinterPanels(printerId: "sv08-max", hub: hub, store: a.store, catalog: catalog,
                          catalogAsked: true, openConsole: {}, openSource: {})
        }
        .environmentObject(a).environmentObject(a.store).environmentObject(a.queue)
        let panelIds = HostedUI.ids(await HostedUI.identifiers(in: panels, size: CGSize(width: 390, height: 9000), wait: 3))
        for want in ["panelBedMesh", "panelFiles", "panelFileRow", "panelMacros", "panelSystem", "tempGraph", "deleteFile",
                     "macro-LOAD_FILAMENT"] {
            XCTAssertTrue(panelIds.contains(want), "\(want) is not drawn in the printer's panels. Drawn: \(panelIds.sorted().prefix(60))")
        }
    }

    /// MUTATION: delete the `CardControlsButton` line from `OnTrackCard.details`.
    func testTheCardCarriesAControlsButtonUnderIssues() async throws {
        for id in ["sv08-max", "u1"] {          // printing and paused
            let hub = MockHub(ticking: false)
            let app = AppModel(hub: hub)
            await app.store.refresh()
            let p = try XCTUnwrap(app.store.printers.first { $0.id == id })
            let view = NavigationStack {
                ScrollView { OnTrackCard(printer: p, hubOverride: hub).padding(.horizontal, Theme.pad) }
            }.environmentObject(app)
            let found = await HostedUI.identifiers(in: view, size: CGSize(width: 390, height: 1100), wait: 2.0)
            let controls = try XCTUnwrap(found.last { $0.identifier == "cardControls-\(id)" }, "no Controls button on \(id)'s card")
            if let issues = found.last(where: { $0.identifier == "cardIssues-\(id)" }) {
                XCTAssertGreaterThanOrEqual(controls.frame.minY, issues.frame.maxY - 0.5, "Controls sits UNDER Issues")
            }
        }
    }
}
