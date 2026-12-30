import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// THE "REAL MAKER" FINDINGS. A fresh agent used the iPhone app on a made-up workshop before the TestFlight build that goes to
/// the user. Each test names the MUTATION that turns it red.

private func printer(_ id: String, _ name: String, _ state: PrinterState, online: Bool = true,
                     caps: [String] = ["pause", "resume", "stop", "gcode_console"]) -> Printer {
    Printer(id: id, name: name, family: .moonraker, brand: "Sovol", model: "SV08", shape: .corexy_enclosed,
            tier: .full, online: online, state: state, capabilities: caps)
}

// MARK: 1. Pause on the home screen: the cards hold still under the finger

final class HomeOrderHoldTests: XCTestCase {
    private let a = printer("a", "A", .printing), b = printer("b", "B", .printing), c = printer("c", "C", .idle)

    /// Pause on A moves A to "needs you", which sorts it first: B slides into A's spot. Held, the drawn order does not move.
    /// MUTATION: return `live` from `HomeOrderHold.apply` -> B is first -> red.
    func testATapFreezesTheOrderForAFewSeconds() {
        let t0 = Date()
        var hold = HomeOrderHold()
        hold.hold(["a", "b", "c"], now: t0)
        let liveAfterPause = [b, a, c]
        XCTAssertEqual(hold.apply(liveAfterPause, now: t0.addingTimeInterval(1)).map(\.id), ["a", "b", "c"])
        XCTAssertEqual(hold.apply(liveAfterPause, now: t0.addingTimeInterval(HomeOrderHold.seconds - 0.1)).map(\.id), ["a", "b", "c"])
    }

    /// It settles once he stops touching. MUTATION: `isHeld` always true -> red.
    func testTheOrderSettlesAfterTheHold() {
        let t0 = Date()
        var hold = HomeOrderHold()
        hold.hold(["a", "b", "c"], now: t0)
        XCTAssertEqual(hold.apply([b, a, c], now: t0.addingTimeInterval(HomeOrderHold.seconds + 0.1)).map(\.id), ["b", "a", "c"])
    }

    /// A run of taps keeps the FIRST frozen order (a second tap must not freeze the already-moved order), and extends the hold.
    /// MUTATION: always assign `ids = order` in `hold` -> the second tap freezes B-first -> red.
    func testASecondTapKeepsTheFirstOrder() {
        let t0 = Date()
        var hold = HomeOrderHold()
        hold.hold(["a", "b", "c"], now: t0)
        hold.hold(["b", "a", "c"], now: t0.addingTimeInterval(4))
        XCTAssertEqual(hold.apply([b, a, c], now: t0.addingTimeInterval(9)).map(\.id), ["a", "b", "c"], "extended from the second tap")
    }

    /// A printer that appears goes after the held ones; one that went is dropped.
    func testNewPrintersGoLastAndGoneOnesAreDropped() {
        let t0 = Date()
        var hold = HomeOrderHold()
        hold.hold(["a", "b"], now: t0)
        XCTAssertEqual(hold.apply([c, b], now: t0.addingTimeInterval(1)).map(\.id), ["b", "c"])
    }

    /// The home draws `shown` and freezes it on a tap anywhere in a card. Source-read.
    /// MUTATION: draw `ordered` in the ForEach, or drop the gesture -> red.
    func testTheHomeDrawsTheHeldOrder() throws {
        let root = URL(fileURLWithPath: "\(#filePath)").deletingLastPathComponent().deletingLastPathComponent()
        let s = try String(contentsOf: root.appendingPathComponent("PrinterPilot/Features/Printers/PrintersHome.swift"), encoding: .utf8)
        XCTAssertTrue(s.contains("ForEach(shown, id: \\.id)"))
        XCTAssertTrue(s.contains(".simultaneousGesture(TapGesture().onEnded { hold.hold(shown.map(\\.id), now: Date()) })"))
    }
}

// MARK: 2. Print on a different printer

final class PrintElsewherePickTests: XCTestCase {
    /// Every other printer is listed with its state; a busy, paused, broken or offline one is greyed with its reason, ready first.
    /// MUTATION: drop the `.printing` case's `why` -> the printing printer is pickable -> red.
    func testEachPrinterSaysWhereItIs() {
        var busy = printer("max", "SV08 Max", .printing)
        busy.job = .init(file: "Borealis_dragon.gcode", startedAt: nil, progress: 0.4)
        let list = [printer("from", "U1", .printing), busy, printer("garage", "SV08 (garage)", .paused),
                    printer("ender", "Ender", .error), printer("prusa", "Prusa", .offline, online: false),
                    printer("voron", "Voron", .complete), printer("a1", "Bambu A1", .idle)]
        let rows = PrintElsewherePick.rows(list, excluding: "from")
        XCTAssertEqual(rows.map(\.id), ["voron", "a1", "max", "garage", "ender", "prusa"], "ready first, the one it is on is not listed")
        XCTAssertEqual(rows.filter(\.can).map(\.id), ["voron", "a1"])
        let byId = Dictionary(uniqueKeysWithValues: rows.map { ($0.id, $0) })
        XCTAssertEqual(byId["max"]?.state, "Printing")
        XCTAssertTrue(byId["max"]?.why?.contains("Borealis dragon") == true, byId["max"]?.why ?? "")
        XCTAssertEqual(byId["garage"]?.state, "Needs you")
        XCTAssertEqual(byId["ender"]?.state, "Needs you")
        XCTAssertEqual(byId["prusa"]?.state, "Offline")
        XCTAssertTrue(rows.allSatisfy { $0.can || ($0.why?.isEmpty == false) }, "every greyed row says why")
    }

    /// A printer the hub says needs you is greyed even when its state reads idle.
    func testAnIdlePrinterThatNeedsYouIsGreyed() {
        let r = PrintElsewherePick.rows([printer("v", "Voron", .idle)], excluding: nil, needsYou: ["v"])
        XCTAssertEqual(r.first?.state, "Needs you")
        XCTAssertFalse(r.first?.can ?? true)
    }

    /// Picking opens the page ALREADY on that printer: `choosesPrinter` is set. A greyed row opens nothing.
    /// MUTATION: drop `choosesPrinter: true` from `PrintElsewherePick.request` -> red.
    func testPickingOpensThePageOnThatPrinter() {
        let ready = PrintElsewherePick.row(printer("v", "Voron", .idle))
        let req = PrintElsewherePick.request(path: "/m/Newt.3mf", name: "Newt", row: ready)
        XCTAssertEqual(req?.printerId, "v")
        XCTAssertEqual(req?.choosesPrinter, true)
        XCTAssertNil(PrintElsewherePick.request(path: "/m/Newt.3mf", name: "Newt", row: PrintElsewherePick.row(printer("x", "X", .printing))))
    }

    /// A Library entry that is itself a G-code is not a model: nothing to make again. The page used to open on it ("Size: Not
    /// known", a white dot, "Couldn't open this model"). MUTATION: drop the `isGcode` checks in `PrepareAgain.source` -> red.
    func testAGcodeIsNotAModelToMakeAgain() {
        let lib = [LibraryItem(id: "g", name: "Spring newt", kind: "model", path: "/f/Spring_newt_print_in_place_SV08Max.gcode"),
                   LibraryItem(id: "m", name: "Dragon.3mf", kind: "model", path: "/f/Dragon.3mf")]
        XCTAssertNil(PrepareAgain.source(for: QueueEntry(id: "1", name: "Spring newt", sizeBytes: 1, libraryId: "g"), library: lib))
        XCTAssertNil(PrepareAgain.source(for: QueueEntry(id: "2", name: "Spring_newt_print_in_place_SV08Max.gcode", sizeBytes: 1), library: lib))
        XCTAssertEqual(PrepareAgain.source(for: QueueEntry(id: "3", name: "Dragon_SV08Max_0.2mm.gcode", sizeBytes: 1), library: lib)?.id, "m")
        XCTAssertTrue(PrintElsewherePick.noModel("Spring newt", madeFor: "SV08 Max").contains("original model isn't in your Library"))
    }

    /// The Jobs menu says "Print on a different printer", never the nested "Prepare again for…". Source-read.
    func testTheMenuSaysWhatItIsFor() throws {
        let root = URL(fileURLWithPath: "\(#filePath)").deletingLastPathComponent().deletingLastPathComponent()
        let s = try String(contentsOf: root.appendingPathComponent("PrinterPilot/Features/Jobs/JobsView.swift"), encoding: .utf8)
        XCTAssertTrue(s.contains("Button(\"Print on a different printer\") { elsewhere = ElsewhereAsk("))
        XCTAssertFalse(s.contains("Menu(\"Prepare again for…\")"))
    }
}

@MainActor
final class PrintElsewherePageTests: XCTestCase {
    /// HE JUST PICKED THE PRINTER, so the page opens at printer and colours, on it, with the model's real colours and size.
    /// MUTATION: drop `if state.step == .model { state.step = .settings }` in `ModelPageModel.open` -> step 1 -> red.
    func testThePageOpensOnThePickedPrinterAtPrinterAndColours() async {
        let hub = MockHub(ticking: false)
        let app = await ModelPageFixture.app(hub)
        let req = ModelPageRequest(path: ModelPageFixture.path, name: "Slinky slipper v2.3mf", printerId: "u1", choosesPrinter: true,
                                   subtitle: "For Snapmaker U1")
        let page = ModelPageModel(request: req, hubProvider: { app.hub }, printersProvider: { app.store.printers },
                                  saveDelayNanos: 0, slicePollInterval: 0.05)
        await page.open()
        XCTAssertEqual(page.state.printerId, "u1")
        XCTAssertEqual(page.state.step, .settings, "not asked \"Next: printer and colours\" for the printer he just picked")
        XCTAssertEqual(page.sizeMm, [64, 38, 112], "the model's real size")
        XCTAssertEqual(page.modelColours.compactMap { $0 }.count, 2, "the model's own colours, not a white dot")
    }

    /// Opened any other way, the page still starts at the model (step 1).
    func testAnOrdinaryOpenStillStartsAtTheModel() async {
        let hub = MockHub(ticking: false)
        let app = await ModelPageFixture.app(hub)
        let page = ModelPageFixture.page(app, printer: "u1")
        await page.open()
        XCTAssertEqual(page.state.step, .model)
    }
}

// MARK: 3. Load filament on a run-out card

final class RunoutLoadTests: XCTestCase {
    private func catalog(_ names: [String]) -> CommandCatalog {
        CommandCatalog(commands: names.map { .init(name: $0, help: "", macro: true, hidden: false, kind: "macro", asksFirst: false) },
                       zOffsetSave: nil)
    }

    private func runout() -> Printer {
        var p = printer("garage", "SV08 (garage)", .paused)
        p.pauseReason = PauseReason(kind: "runout", text: "Filament ran out")
        return p
    }

    /// The card's Load sends the printer's own LOAD_FILAMENT in a run-out pause on a one-nozzle printer (the Mac's rule).
    /// MUTATION: return nil from `RunoutLoad.line` -> the card opens the page again instead of loading -> red.
    func testARunoutPauseLoadsWithThePrintersOwnMacro() {
        XCTAssertEqual(RunoutLoad.line(runout(), catalog: catalog(["LOAD_FILAMENT", "RESUME"])), "LOAD_FILAMENT")
    }

    /// Not offered (the Filament section opens instead): no macro, not a run-out, printing, or several heads.
    func testItIsNotSentWhenItShouldNotBe() {
        XCTAssertNil(RunoutLoad.line(runout(), catalog: catalog(["RESUME"])))
        XCTAssertNil(RunoutLoad.line(runout(), catalog: nil))
        var userPause = runout(); userPause.pauseReason = PauseReason(kind: "user")
        XCTAssertNil(RunoutLoad.line(userPause, catalog: catalog(["LOAD_FILAMENT"])))
        XCTAssertNil(RunoutLoad.line(printer("p", "P", .printing), catalog: catalog(["LOAD_FILAMENT"])))
        var heads = runout()
        heads.materials = (0..<4).map { Printer.Material(slot: FlexString("\($0)"), tool: $0, colourHex: nil, type: "PLA", name: nil,
                                                          remainingPct: nil, active: $0 == 0) }
        XCTAssertNil(RunoutLoad.line(heads, catalog: catalog(["LOAD_FILAMENT"])), "which head is not known here")
        XCTAssertEqual(RunoutLoad.words(.loaded), "Loaded. When it comes out of the nozzle clean, press Resume.")
    }

    /// Resume refused in a run-out pause says why in plain words, even from a hub that only says the generic sentence.
    /// MUTATION: return `reason` unchanged from `SendEnding.plainReason` -> red.
    func testAResumeRefusalSaysTheFilamentIsStillOut() {
        let r = SendEnding.plainReason("resume", SendEnding.genericRefusal, printer: runout())
        XCTAssertEqual(r, "SV08 (garage) still reads no filament. Load filament, then press Resume again")
        XCTAssertEqual(SendEnding.plainReason("pause", SendEnding.genericRefusal, printer: runout()), SendEnding.genericRefusal)
        XCTAssertEqual(SendEnding.plainReason("resume", "The printer has to be homed first.", printer: runout()),
                       "The printer has to be homed first.")
    }
}

// MARK: 4. The search box

@MainActor
final class MakeSearchBoxTests: XCTestCase {
    private func textFields(in v: UIView) -> [UITextField] {
        (v as? UITextField).map { [$0] } ?? v.subviews.flatMap { textFields(in: $0) }
    }

    /// A NEW SEARCH STARTS CLEAN: tapping into the box selects the old words, so typing replaces them; and it has a label.
    /// MUTATION: drop the `.onChange(of: searching)` -> nothing is selected -> red. Drop `.accessibilityLabel` -> red.
    func testFocusSelectsTheOldWordsAndTheBoxIsLabelled() async throws {
        let d = UserDefaults(suiteName: "pp.search.\(UUID())")!
        let model = MakeHomeModel(hubProvider: { nil }, defaults: d, debounceNanos: 0)
        model.query = "dragon"
        let hub = MockHub(ticking: false)
        let app = AppModel(hub: hub)
        let view = MakeHomeSections(model: model, printers: [], connected: false, onOpenModel: { _ in }, onFromAFile: {},
                                    onBrowse: { _ in }, onShapes: {}, onSketch: {}, onDescribe: {})
            .environmentObject(app).environmentObject(app.store).environmentObject(app.queue)
        let host = UIHostingController(rootView: ScrollView { view })
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        try await Task.sleep(nanoseconds: 600_000_000)
        let field = try XCTUnwrap(textFields(in: host.view).first { $0.text == "dragon" }, "the search box")
        // SwiftUI keeps the label on its own accessibility element, which a hosted test cannot read (see HostedUI), so the label
        // is pinned by reading the source.
        let root = URL(fileURLWithPath: "\(#filePath)").deletingLastPathComponent().deletingLastPathComponent()
        let src = try String(contentsOf: root.appendingPathComponent("PrinterPilot/Features/Make/MakeHome.swift"), encoding: .utf8)
        XCTAssertTrue(src.contains(".accessibilityLabel(\"Search models\")\n                .accessibilityIdentifier(\"makeSearch\")"))
        XCTAssertTrue(field.becomeFirstResponder())
        try await Task.sleep(nanoseconds: 600_000_000)
        let sel = try XCTUnwrap(field.selectedTextRange)
        XCTAssertEqual(field.offset(from: sel.start, to: sel.end), "dragon".count, "the old words are selected")
        field.resignFirstResponder()
    }
}

// MARK: 5. Each reason once

final class SiteFitReasonsTests: XCTestCase {
    /// "cannot tell without the file" was said seven times, once per printer. Now once, naming them all.
    /// MUTATION: return one line per printer from `SiteFitWords.reasons` -> 2 lines become 3 -> red.
    func testASharedReasonIsSaidOnce() {
        let none = SiteFitWords.noSizeBasis
        let fits = [SiteFit(printerId: "max", name: "SV08 Max", verdict: .unknown, copies: nil, basis: none),
                    SiteFit(printerId: "u1", name: "Snapmaker U1", verdict: .unknown, copies: nil, basis: none),
                    SiteFit(printerId: "a1", name: "Bambu A1", verdict: .fits, copies: nil, basis: "Made for a 256 x 256 mm bed."),
                    SiteFit(printerId: "voron", name: "Voron", verdict: .unknown, copies: nil, basis: "PrinterPilot does not know how tall it is."),
                    SiteFit(printerId: "ender", name: "Ender", verdict: .unknown, copies: nil, basis: none)]
        let lines = SiteFitWords.reasons(fits)
        XCTAssertEqual(lines.count, 2, "\(lines)")
        XCTAssertEqual(lines[0], "Can't tell yet if it fits SV08 Max, Snapmaker U1 or Ender: its print profiles are for printers "
                       + "PrinterPilot has no size for, and the model itself hasn't been measured yet.")
        XCTAssertEqual(lines[1], "Voron: PrinterPilot does not know how tall it is.")
        XCTAssertFalse(lines.joined().contains("Bambu A1"), "a printer it fits has no reason line")
    }
}

// MARK: 6. Emergency stop without scrolling

@MainActor
final class EmergencyStopFirstTests: XCTestCase {
    /// While printing, Emergency stop is the FIRST row of Control, above the speed and flow sliders, on the first screen.
    /// MUTATION: move `emergencyRow` back to the end of `ControlSection` -> it lands below the sliders, off the screen -> red.
    func testEmergencyStopIsAboveTheSlidersWhilePrinting() async {
        let hub = MockHub(ticking: false)
        let app = AppModel(hub: hub)
        let p = printer("max", "SV08 Max", .printing, caps: ["pause", "resume", "stop", "speed", "flow", "fans", "temps", "gcode_console"])
        let view = ScrollView {
            ControlSection(printer: p, store: app.store, hub: hub, zOffsetSave: nil, openSkip: {}).padding(Theme.pad)
        }.environmentObject(app).environmentObject(app.store)
        let found = await HostedUI.identifiers(in: view, size: CGSize(width: 390, height: 844), wait: 1.2)
        guard let stop = found.first(where: { $0.identifier == "emergencyStop" }) else {
            return XCTFail("emergency stop not on the first screen: \(HostedUI.ids(found).sorted())")
        }
        if let speed = found.first(where: { $0.identifier == "speedSlider" }) {
            XCTAssertLessThan(stop.frame.minY, speed.frame.minY, "emergency stop is above the speed slider")
        }
        XCTAssertTrue(ControlLogic.emergencyFirst(p))
        var bambu = p; bambu.family = .bambu
        XCTAssertFalse(ControlLogic.emergencyFirst(bambu), "a Bambu has no emergency stop here")
    }
}
