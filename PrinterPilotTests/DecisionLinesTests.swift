import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// TELL THEM AT THE MOMENT THEY DECIDE (from his Bambu Handy screen recording).
///
/// 1. A printer row says what that printer is doing ("Printing, about 2 h left"), so a printer is not picked, set up and
///    queued for without ever being told it is mid-print. `PrinterNow` words it; `PrinterNowLine` draws it.
/// 2. Colour is a labelled row (`ColoursRow`) on the screens where the customer commits, and it opens THE viewer's
///    colour picker on this model for this printer.
///
/// The rules are pure and tested as arithmetic. What the customer SEES is checked by hosting the real views in a real
/// window and reading pixels, as `ScreenBackgroundTests` does: an accessibility query certified a keyboard button this
/// week that his phone never drew. Set `PP_SHOTS_DIR` to keep the pictures.
@MainActor
final class DecisionLinesTests: XCTestCase {
    private let now = Date(timeIntervalSince1970: 1_767_000_000)

    private func printer(_ state: PrinterState, online: Bool = true, remaining: TimeInterval? = nil,
                         progress: Double = 0.5) -> Printer {
        var p = Printer.stub(id: "u1", online: online)
        p.state = state
        if let remaining {
            p.job = Printer.Job(file: "a.gcode", startedAt: now.addingTimeInterval(-3600), progress: progress, layer: nil,
                                totalLayers: nil, etaAt: now.addingTimeInterval(remaining), etaConfidence: nil, thumbnailUrl: nil,
                                plasticG: nil, toolsUsed: nil)
        }
        return p
    }

    private func line(_ p: Printer?, refreshed: Date? = nil, at: Date? = nil) -> PrinterNow.Line? {
        PrinterNow.line(for: p, lastRefreshed: refreshed ?? now.addingTimeInterval(-10), now: at ?? now)
    }

    // MARK: - 1. The words

    /// MUTATION: drop the `.printing` ETA branch (return "Printing" always).
    func testAPrintingPrinterSaysHowLongIsLeft() {
        XCTAssertEqual(line(printer(.printing, remaining: 7_200))?.text, "Printing, about 2 h left")
        XCTAssertEqual(line(printer(.printing, remaining: 2_700))?.text, "Printing, about 45 min left")
        XCTAssertEqual(line(printer(.printing, remaining: 5_400))?.text, "Printing, about 1.5 h left")
        XCTAssertEqual(line(printer(.printing))?.text, "Printing", "no job and no ETA: say only what is known")
    }

    /// MUTATION: map `.paused` to "Printing".
    func testEachKnownStateHasItsOwnPlainWords() {
        XCTAssertEqual(line(printer(.idle))?.text, "Ready")
        XCTAssertEqual(line(printer(.complete))?.text, "Ready", "a Bambu FINISH is idle too")
        XCTAssertEqual(line(printer(.cancelled))?.text, "Ready")
        XCTAssertEqual(line(printer(.paused, remaining: 600))?.text, "Paused")
        XCTAssertEqual(line(printer(.idle, online: false))?.text, "Offline", "an unreachable printer is not 'Idle'")
        XCTAssertEqual(line(printer(.offline))?.text, "Offline")
        XCTAssertEqual(line(printer(.error))?.text, "Has an error")
    }

    /// MUTATION: delete the `lastRefreshed` guard, or the `.unknown` case.
    func testARowThatCannotKnowSaysNothing() {
        XCTAssertNil(line(nil), "no printer")
        XCTAssertNil(line(printer(.unknown)), "a state the app does not understand is not 'Idle'")
        XCTAssertNil(PrinterNow.line(for: printer(.idle), lastRefreshed: nil, now: now), "never heard from the hub")
        XCTAssertNil(line(printer(.idle), refreshed: now.addingTimeInterval(-PrinterNow.staleAfter - 1)),
                     "a stale 'Idle' on a printer that has since started is worse than silence")
        XCTAssertNotNil(line(printer(.idle), refreshed: now.addingTimeInterval(-PrinterNow.staleAfter + 1)))
    }

    /// Informs, never discourages: nothing but the text colour depends on `busy`, and only a running print is busy.
    func testOnlyAPrintInProgressIsBusyAndNothingIsAWarning() {
        XCTAssertEqual(line(printer(.printing, remaining: 600))?.busy, true)
        XCTAssertEqual(line(printer(.paused))?.busy, true)
        XCTAssertEqual(line(printer(.idle))?.busy, false)
        XCTAssertEqual(line(printer(.idle, online: false))?.busy, false)
    }

    // MARK: - The harness

    private let size = CGSize(width: 390, height: 1100)

    private func render<V: View>(_ name: String, _ content: V, wait: TimeInterval = 0.6) async -> UIImage {
        let host = UIHostingController(rootView: content)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.backgroundColor = .white
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        // Task.sleep, not RunLoop.run: a view's `.task` is main-actor work, and spinning the run loop does not run it.
        try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
        let image = UIGraphicsImageRenderer(size: size).image { _ in
            window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
        }
        window.isHidden = true
        return image
    }

    private func rgba(_ image: UIImage) -> (data: [UInt8], w: Int, h: Int) {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(),
                            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        return (data, w, h)
    }

    /// Pixels that are text ink (dark) in a band of the picture. Counts what was DRAWN, not what was declared.
    private func darkInk(_ image: UIImage, rows: ClosedRange<Int>) -> Int {
        let (d, w, h) = rgba(image)
        let s = Int(image.scale)
        var n = 0
        for y in max(0, rows.lowerBound * s)...min(h - 1, rows.upperBound * s) {
            for x in 0..<w {
                let i = (y * w + x) * 4
                if Int(d[i]) < 110 && Int(d[i + 1]) < 110 && Int(d[i + 2]) < 110 { n += 1 }
            }
        }
        return n
    }

    /// Like `darkInk` but also counts the muted grey of secondary text ("Ready" is muted, not dark).
    private func textInk(_ image: UIImage, rows: ClosedRange<Int>) -> Int {
        let (d, w, h) = rgba(image)
        let s = Int(image.scale)
        var n = 0
        for y in max(0, rows.lowerBound * s)...min(h - 1, rows.upperBound * s) {
            for x in 0..<w {
                let i = (y * w + x) * 4
                if Int(d[i]) < 170 && Int(d[i + 1]) < 170 && Int(d[i + 2]) < 170 { n += 1 }
            }
        }
        return n
    }

    private func liveStore() async -> (HubStore, MockHub) {
        let hub = MockHub(ticking: false)
        let store = HubStore()
        store.configure(hub: hub)
        await store.refresh()
        return (store, hub)
    }

    private func sliceSetup(store: HubStore, hub: MockHub, printer: String = "u1") async throws -> SliceFlowModel {
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: "/Users/alex/benchy.3mf", name: "benchy.3mf", hubProvider: { hub },
                               printersProvider: { printers }, preferredPrinter: printer, pollInterval: 0, maxMisses: 3, pause: { _ in })
        await m.start()
        XCTAssertEqual(m.stage, .setup)
        return m
    }

    private func setupScreen(_ m: SliceFlowModel, _ store: HubStore) -> some View {
        NavigationStack {
            ScrollView { SliceSetupView(model: m).padding(Theme.pad) }.ppScreen()
        }
        .environmentObject(store)
    }

    // MARK: - 2. What is drawn: the slice sheet's printer rows

    /// The real row, in a real window. With a live store the Snapmaker U1's row carries a second line; with a store that
    /// has never heard from the hub the same row is shorter. Both are measured in pixels, and the first picture is the one
    /// to look at (`PP_SHOTS_DIR`).
    /// MUTATION: delete `PrinterNowLine(printerId: p.id)` from `SliceSetupView.printerRow`.
    func testTheSliceSheetPrinterRowDrawsTheLiveLineAndAnUnheardRowDrawsNone() async throws {
        let (live, hub) = await liveStore()
        let m = try await sliceSetup(store: live, hub: hub)
        let with = await render("slice-printer-rows-live", setupScreen(m, live))
        let silent = HubStore()                      // never refreshed: cannot know
        let without = await render("slice-printer-rows-unheard", setupScreen(m, silent))
        let band = 120...520
        let a = darkInk(with, rows: band), b = darkInk(without, rows: band)
        XCTAssertGreaterThan(a, b + 150, "the live store's rows should carry extra text in the printer list: \(a) vs \(b) dark pixels")
        // The two pictures differ only because of the line: the unheard rows are the same rows, shorter.
        XCTAssertNotNil(PrinterNow.line(for: live.printer(id: "u1"), lastRefreshed: live.lastRefreshed), "the fixture printer has a state")
        XCTAssertNil(PrinterNow.line(for: silent.printer(id: "u1"), lastRefreshed: silent.lastRefreshed))
    }

    // MARK: - The queue's "Which printer?" rows (a G-code file)

    private func gcodeChoice(_ app: AppModel, _ store: HubStore) -> some View {
        NavigationStack { GcodePrinterChoice(path: "/Users/alex/x.gcode", name: "x.gcode") }
            .environmentObject(app).environmentObject(store).environmentObject(app.queue)
    }

    /// A store with the printers but no word from the hub: `upsert` adds printers and never stamps `lastRefreshed`.
    private func unheardStore(from live: HubStore) -> HubStore {
        let s = HubStore()
        for p in live.printers { s.upsert(p) }
        return s
    }

    /// MUTATION: delete `PrinterNowLine(printerId: r.printerId)` from `GcodePrinterChoice.content`.
    func testTheQueuesWhichPrinterRowsDrawTheLiveLine() async throws {
        let hub = MockHub(ticking: false)
        let app = AppModel(hub: hub)
        await app.store.refresh()
        let live = app.store
        let with = await render("gcode-choice-live", gcodeChoice(app, live), wait: 2.5)
        let without = await render("gcode-choice-unheard", gcodeChoice(app, unheardStore(from: live)), wait: 2.5)
        let a = darkInk(with, rows: 100...700), b = darkInk(without, rows: 100...700)
        XCTAssertGreaterThan(a, b + 150, "live rows should carry extra text: \(a) vs \(b) dark pixels")
    }

    // MARK: - 3. What is loaded, on the screens where the customer commits

    private func spoolsRow(_ store: HubStore, printer: String) -> some View {
        ScrollView { VStack { LoadedSpoolsRow(printerId: printer) }.padding(Theme.pad) }.ppScreen()
            .environmentObject(store)
    }

    /// How many pixels are close to a colour, in a band of the picture.
    private func near(_ image: UIImage, _ r: Int, _ g: Int, _ b: Int, rows: ClosedRange<Int> = 0...1099) -> Int {
        let (d, w, h) = rgba(image)
        let s = Int(image.scale)
        var n = 0
        for y in max(0, rows.lowerBound * s)...min(h - 1, rows.upperBound * s) {
            for x in 0..<w {
                let i = (y * w + x) * 4
                if abs(Int(d[i]) - r) < 6 && abs(Int(d[i + 1]) - g) < 6 && abs(Int(d[i + 2]) - b) < 6 { n += 1 }
            }
        }
        return n
    }

    /// The U1 has four spools loaded, one of them #4285F4. The row draws them as dots and names them; a printer with
    /// none loaded, and a store that has not heard from the hub, get no row at all.
    /// MUTATION: delete the `!spools.isEmpty` guard; delete the staleness guard in `LoadedSpoolsRow.spools`.
    func testTheLoadedSpoolsRowShowsTheSpoolsAndNothingWhenItCannotKnow() async throws {
        let (live, _) = await liveStore()
        let withSpools = await render("spools-row-u1", spoolsRow(live, printer: "u1"))
        let noSpools = await render("spools-row-a1-none", spoolsRow(live, printer: "a1"))
        let unheard = await render("spools-row-u1-unheard", spoolsRow(unheardStore(from: live), printer: "u1"))
        XCTAssertGreaterThan(near(withSpools, 66, 133, 244, rows: 0...400), 40, "the U1's blue spool is drawn as a dot")
        XCTAssertEqual(near(noSpools, 66, 133, 244, rows: 0...400), 0)
        XCTAssertGreaterThan(darkInk(withSpools, rows: 0...400), darkInk(noSpools, rows: 0...400) + 100,
                             "the row's words are drawn for the U1 and not for a printer with no spools")
        XCTAssertEqual(darkInk(unheard, rows: 0...400), darkInk(noSpools, rows: 0...400), "an unheard store draws nothing")
        XCTAssertEqual(near(unheard, 66, 133, 244, rows: 0...400), 0)
    }

    // MARK: - 4. The queue confirmation (`AddToQueueSheet`)

    private func queueConfirm(_ app: AppModel, _ store: HubStore, printer: String) -> some View {
        let c = QueueCandidate(adaptJob: "job1", name: "bracket.3mf", printerId: printer, printerName: "x", sizeBytes: 1_000_000)
        return NavigationStack { AddToQueueSheet(candidate: c) }
            .environmentObject(app).environmentObject(store).environmentObject(app.queue)
    }

    /// The "Where can it print?" row names ONE printer and now says what it is doing; the loaded-spools row sits under
    /// the choices. An unheard store draws neither.
    /// MUTATION: delete `if let printerId { PrinterNowLine(...) }` from `choice`; delete `LoadedSpoolsRow(...)` from the sheet.
    func testTheQueueConfirmationSaysWhatThePrinterIsDoingAndWhatIsLoaded() async throws {
        let hub = MockHub(ticking: false)
        let app = AppModel(hub: hub)
        await app.store.refresh()
        let live = app.store
        let with = await render("queue-confirm-u1-live", queueConfirm(app, live, printer: "u1"))
        let without = await render("queue-confirm-u1-unheard", queueConfirm(app, unheardStore(from: live), printer: "u1"))
        XCTAssertGreaterThan(near(with, 66, 133, 244, rows: 100...700), 40, "the U1's blue spool dot is on the confirmation")
        XCTAssertEqual(near(without, 66, 133, 244, rows: 100...700), 0)
        XCTAssertGreaterThan(darkInk(with, rows: 100...700), darkInk(without, rows: 100...700) + 400,
                             "the live sheet carries the state line AND the spools row in words")
        // The state line on its OWN: the Core One has no spools loaded, so there is no spools row to account for the
        // extra ink, and the only thing a live store adds to its "Only this printer." row is "Ready".
        let liveCore = await render("queue-confirm-core-live", queueConfirm(app, live, printer: "core-one"))
        let unheardCore = await render("queue-confirm-core-unheard", queueConfirm(app, unheardStore(from: live), printer: "core-one"))
        XCTAssertGreaterThan(textInk(liveCore, rows: 100...700), textInk(unheardCore, rows: 100...700) + 60,
                             "the 'Where can it print?' row carries the state line when nothing else differs")
    }

    // MARK: - 5. The slice result

    /// The real `SliceResultView`, reached by really slicing against the mock hub. The loaded-spools row is on it, above
    /// "Add to queue", for the printer that was sliced for.
    /// MUTATION: delete `LoadedSpoolsRow(printerId: model.printerId)` from `SliceResultView`.
    func testTheSliceResultSaysWhatIsLoadedInThePrinterItWasSlicedFor() async throws {
        let (live, hub) = await liveStore()
        let m = try await sliceSetup(store: live, hub: hub)
        await m.slice(); await m.waitUntilSettled()
        XCTAssertEqual(m.stage, .done)
        let screen = { (store: HubStore) in
            NavigationStack { ScrollView { SliceResultView(model: m).padding(Theme.pad) }.ppScreen() }.environmentObject(store)
        }
        let with = await render("slice-result-live", screen(live))
        let without = await render("slice-result-unheard", screen(unheardStore(from: live)))
        XCTAssertGreaterThan(near(with, 66, 133, 244), 40, "the U1's blue spool dot is on the slice result")
        XCTAssertEqual(near(without, 66, 133, 244), 0, "an unheard store draws no spools row")
    }

    // MARK: - Every idle printer says "Ready"

    /// MUTATION: map `.complete` back to "Done" in `PrinterState.label`.
    func testEveryIdlePrinterIsReadyWhateverTheFirmwareCallsIt() {
        for s in [PrinterState.idle, .complete, .cancelled] { XCTAssertEqual(s.label, "Ready", "\(s)") }
        XCTAssertEqual(PrinterState.printing.label, "Printing")
        XCTAssertEqual(PrinterState.paused.label, "Paused")
        XCTAssertEqual(PrinterState.error.label, "Error")
        XCTAssertEqual(PrinterState.offline.label, "Offline")
    }

    /// MUTATION: drop the `lastPrint` branch in `Printer.lastPrintLine`, or the `state.isIdle` guard.
    func testTheSecondLineSaysHowTheLastPrintEndedAndWhen() throws {
        let json = #"{"outcome":"complete","ended_at":"2025-12-29T07:20:00Z","file":"a.3mf","display_name":"a"}"#
        let lp = try HubCoding.makeDecoder().decode(Printer.LastPrint.self, from: Data(json.utf8))
        var a1 = printer(.complete)
        a1.lastPrint = lp
        let at = lp.endedAt!.addingTimeInterval(2 * 3600 + 120)
        XCTAssertEqual(a1.lastPrintLine(now: at), "Last print finished 2h ago")
        a1.state = .idle                                   // the same after a restart: the hub remembers
        XCTAssertEqual(a1.lastPrintLine(now: at), "Last print finished 2h ago")
        a1.lastPrint?.outcome = "cancelled"
        XCTAssertEqual(a1.lastPrintLine(now: lp.endedAt!.addingTimeInterval(300)), "Last print cancelled 5 min ago")
        a1.lastPrint?.outcome = "error"
        XCTAssertEqual(a1.lastPrintLine(now: lp.endedAt!.addingTimeInterval(3 * 86_400)), "Last print failed 3 days ago")
        a1.state = .printing
        XCTAssertNil(a1.lastPrintLine(now: at), "a live print has its own card")
        a1.state = .idle; a1.online = false
        XCTAssertNil(a1.lastPrintLine(now: at), "an offline printer says Offline, nothing else")
    }

    /// An older hub sends no `last_print`: the printer's own word, without a time. A plain idle printer says nothing more.
    func testWithoutTheHubsRecordTheFirmwaresOwnEndIsUsed() {
        XCTAssertEqual(printer(.complete).lastPrintLine(now: now), "Last print finished")
        XCTAssertEqual(printer(.cancelled).lastPrintLine(now: now), "Last print cancelled")
        XCTAssertNil(printer(.idle).lastPrintLine(now: now))
    }

}
