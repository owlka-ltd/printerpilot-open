import SwiftUI
import XCTest
@testable import PrinterPilot

/// THE REAL CASE, RENDERED: the Sample+Malta globes file for the Bambu H3C, as the hub answers for it (its queue row,
/// and its tools answer computed from the real file and the H3C's real tray report). Opt-in: skipped unless
/// `PP_REAL_DATA_DIR` holds `entry.json`, `tools.json` and `trays.json`; pictures go to `PP_SHOTS_DIR`. Renders only.
@MainActor
final class ReadyToPrintRealDataShots: XCTestCase {
    private func load<T: Decodable>(_ name: String, _ type: T.Type) throws -> T {
        guard let dir = ProcessInfo.processInfo.environment["PP_REAL_DATA_DIR"],
              let data = FileManager.default.contents(atPath: "\(dir)/\(name)") else {
            throw XCTSkip("PP_REAL_DATA_DIR not set; the real-data renders are opt-in")
        }
        return try HubCoding.makeDecoder().decode(T.self, from: data)
    }

    private func h3c(_ state: PrinterState, job: Printer.Job? = nil) -> Printer {
        Printer(id: "bambu-h3c", name: "Bambu H3C", family: .bambu, brand: "Bambu Lab", model: "H3C", shape: .corexy_enclosed,
                tier: .full, online: true, state: state, job: job, capabilities: ["start"])
    }

    func testTheGlobesStartSheetAndPrinterPage() async throws {
        let entry = try load("entry.json", QueueEntry.self)
        let tools = try load("tools.json", FileTools.self)
        let trays = try load("trays.json", [LoadedTray].self)
        let facts = PrintStartFacts(entry: entry, printerName: "Bambu H3C", tools: tools)
        let title = PrintName.of(file: entry.name).title
        let hub = MockHub(ticking: false)
        await hub.setQueueEntriesForTest([entry])
        let app = AppModel(hub: hub)
        await app.queue.refresh()
        func env<V: View>(_ v: V) -> some View {
            v.environmentObject(app).environmentObject(app.store).environmentObject(app.queue)
        }

        await RedesignShots.render("real-1-start-sheet", env(ColourMapSheet(trayTools: tools, trays: trays, fileName: title,
                                                                         picture: .queued(entry.id), facts: facts,
                                                                         startOnPrinter: entry.startOnPrinter) { _, _ in nil }),
                                   size: CGSize(width: 393, height: 1500))
        await RedesignShots.render("real-2-start-sheet-picking", env(ColourMapSheet(trayTools: tools, trays: trays, fileName: title,
                                                                                picture: .queued(entry.id), openRow: tools.tools.first?.tool,
                                                                                facts: facts) { _, _ in nil }),
                                   size: CGSize(width: 393, height: 2000))
        let job = Printer.Job(file: "Acorn_trinket.gcode.3mf", startedAt: nil, progress: 0.4, layer: nil, totalLayers: nil, etaAt: nil)
        await RedesignShots.render("real-3-start-sheet-busy", env(ColourMapSheet(trayTools: tools, trays: trays, fileName: title,
                                                                             picture: .queued(entry.id), facts: facts,
                                                                             blocked: "when Acorn trinket finishes, about 14:36") { _, _ in nil }),
                                   size: CGSize(width: 393, height: 1500))

        // The printer's own page card, idle (Print offered) and busy (says what it waits for).
        for (name, p) in [("real-4-printer-page-ready", h3c(.idle)), ("real-5-printer-page-busy", h3c(.printing, job: job))] {
            let card = PrinterReadyToPrint(printer: p).padding(16).frame(maxHeight: .infinity, alignment: .top)
                .background(Theme.bg)
                .environmentObject(app).environmentObject(app.store).environmentObject(app.queue)
            await RedesignShots.render(name, card, size: CGSize(width: 393, height: 420))
        }
        if entry.name.lowercased().contains("globes") {
            XCTAssertEqual(tools.tools.count, 4, "the globes file asks for four colours")
        }
    }

    /// THE H3C ROWS AND SHEET AFTER "UX is poor", on the live hub's own answers: the queue, the printers and the H3C's reel report, with
    /// the tray proposals the fixed hub computes for the Borealis light. Opt-in like the above; also needs `entries.json`, `printers.json`
    /// and `entry_failed.json`. Renders only.
    func testTheH3CJobsRowsAndColoursSheetAfterTheUXFix() async throws {
        let entries = try load("entries.json", [QueueEntry].self)
        let printers = try load("printers.json", [Printer].self)
        let failed = try load("entry_failed.json", QueueEntry.self)
        let tools = try load("tools.json", FileTools.self)
        let trays = try load("trays.json", [LoadedTray].self)
        // The hub's own pictures and print history (build 76's render showed mock placeholders and one demo print).
        struct Pic: Decodable { var path: String; var file: String; var source: String }
        let dir = ProcessInfo.processInfo.environment["PP_REAL_DATA_DIR"] ?? ""
        var pictures: [String: HubPicture] = [:]
        for p in (try? load("pictures.json", [Pic].self)) ?? [] {
            if let d = FileManager.default.contents(atPath: "\(dir)/\(p.file)") {
                pictures[p.path] = HubPicture(data: d, source: HubPicture.Source(rawValue: p.source))
            }
        }
        var history: [String: [PrintRun]] = [:]
        for p in printers {
            if var runs = try? load("prints_\(p.id).json", [PrintRun].self) {
                for i in runs.indices { runs[i].printerId = p.id }
                history[p.id] = runs
            }
        }
        func jobs(_ list: [QueueEntry]) async -> (AppModel, some View) {
            let hub = MockHub(ticking: false)
            await hub.setPrintersForTest(printers)
            await hub.setPicturesForTest(pictures)
            await hub.setPrintsForTest(history)
            await hub.setQueueEntriesForTest(list)
            let app = AppModel(hub: hub)
            await app.store.refresh()
            await app.queue.refresh()
            let v = JobsView(previewRuns: [])
                .environmentObject(app).environmentObject(app.store).environmentObject(app.queue)
                .environmentObject(AlertReadState(defaults: UserDefaults(suiteName: "pp-ux-\(UUID().uuidString)")!))
            return (app, v)
        }
        let (_, v1) = await jobs(entries)
        await RedesignShots.render("ux-1-jobs", v1, size: CGSize(width: 393, height: 1500), wait: 2.5)
        let (_, v2) = await jobs(entries.map { $0.id == failed.id ? failed : $0 })
        await RedesignShots.render("ux-2-jobs-send-failed", v2, size: CGSize(width: 375, height: 1500), wait: 2.5)

        let borealis = try XCTUnwrap(entries.first { $0.id == failed.id })
        let facts = PrintStartFacts(entry: borealis, printerName: "Bambu H3C", tools: tools)
        let hub = MockHub(ticking: false)
        await hub.setPicturesForTest(pictures)
        await hub.setQueueEntriesForTest([borealis])
        let app = AppModel(hub: hub)
        await app.queue.refresh()
        let sheet = ColourMapSheet(trayTools: tools, trays: trays, fileName: PrintName.of(file: borealis.name).title,
                                   picture: .queued(borealis.id), facts: facts, startOnPrinter: borealis.startOnPrinter,
                                   startOnPrinterSteps: borealis.startOnPrinterSteps, startFromApp: borealis.startFromApp) { _, _ in nil }
            .environmentObject(app).environmentObject(app.store).environmentObject(app.queue)
        await RedesignShots.render("ux-3-colours-sheet", sheet, size: CGSize(width: 393, height: 2300))
        XCTAssertEqual(tools.tools.count, 8, "the Borealis light asks for eight colours")
        XCTAssertTrue(tools.tools.allSatisfy { $0.suggestedHead != nil }, "every colour is proposed a reel")
    }
}
