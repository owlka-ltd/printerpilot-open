import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// THE ONE MODEL PAGE (redesign; mockups phone-07, 08a, 08, 09, 15, 16). Each test names the MUTATION that turns it red.

@MainActor
enum ModelPageFixture {
    static let path = "/Users/alex/PrinterPilot/Slinky slipper v2.3mf"
    static let red = "#D83A3A", white = "#F2F0EA"

    /// Two parts, red then white, 64 x 38 x 112 mm.
    static func twoColour() -> ModelPreview3MF {
        ModelPreview3MF(coloured: true, colours: [red, white], triangleCount: 24,
                        parts: [DemoModel.box(0, 0, 0, 64, 38, 90, colour: red), DemoModel.box(0, 0, 90, 64, 38, 112, colour: white)],
                        bounds: .init(min: [0, 0, 0], max: [64, 38, 112]))
    }

    static func app(_ hub: MockHub) async -> AppModel {
        await hub.setPreviewReply(twoColour())
        let app = AppModel(hub: hub)
        await app.store.refresh()
        await app.queue.refresh()
        return app
    }

    static func page(_ app: AppModel, printer: String? = "u1") -> ModelPageModel {
        ModelPageModel(request: ModelPageRequest(path: path, name: "Slinky slipper v2.3mf", printerId: printer,
                                                 subtitle: "Your model · made 14 Nov"),
                       hubProvider: { app.hub }, printersProvider: { app.store.printers },
                       saveDelayNanos: 0, slicePollInterval: 0.05,
                       pause: { s in try? await Task.sleep(nanoseconds: UInt64(s * 1_000_000_000)) })
    }

    /// The U1 with its reels swapped round (what the white-newts print did between confirming and starting).
    static func swapped(_ printers: [Printer]) -> [Printer] {
        printers.map { p in
            guard p.id == "u1" else { return p }
            var q = p
            q.materials = p.materials.reversed().enumerated().map { i, m in
                var m = m; m.slot = FlexString(String(i)); m.tool = i; return m
            }
            return q
        }
    }

    static func waitFor(_ what: String, timeout: TimeInterval = 5, _ cond: () -> Bool) async {
        let t0 = Date()
        while !cond() && Date().timeIntervalSince(t0) < timeout { try? await Task.sleep(nanoseconds: 20_000_000) }
        XCTAssertTrue(cond(), "timed out waiting for \(what)")
    }
}

// MARK: - The button's rules (pure)

@MainActor
final class ModelPageButtonTests: XCTestCase {
    typealias L = ModelPageLogic

    /// STEP 1 NEVER OFFERS SLICE, and before he confirms there is no button at all.
    /// MUTATION: return `.slice` from step `.model` when confirmed, or drop the `guard confirmed` -> red.
    func testNoSliceBeforeConfirmAndNoneOnStepOne() {
        XCTAssertEqual(L.action(step: .model, confirmed: false, slice: .none, sliceCurrent: true, printerName: "U1"), .next)
        XCTAssertEqual(L.action(step: .model, confirmed: true, slice: .none, sliceCurrent: true, printerName: "U1"), .next,
                       "step 1 is Next even when confirmed: Slice lives on Settings")
        for step in [ModelPageState.Step.settings, .preview] {
            let a = L.action(step: step, confirmed: false, slice: .none, sliceCurrent: true, printerName: "U1")
            XCTAssertEqual(a, .confirmFirst)
            XCTAssertNil(a.title, "no button before confirming, only the line")
            XCTAssertEqual(L.action(step: step, confirmed: false, slice: .done, sliceCurrent: true, printerName: "U1"), .confirmFirst,
                           "a kept slice is not printable once the confirmation has gone")
        }
        XCTAssertEqual(L.action(step: .settings, confirmed: true, slice: .none, sliceCurrent: true, printerName: "Snapmaker U1").title,
                       "Slice for Snapmaker U1")
        XCTAssertEqual(L.hint(.confirmFirst, step: .settings, slicedAt: nil),
                       "Slice appears here once you have confirmed the printer and colours above")
        XCTAssertEqual(L.hint(.next, step: .model, slicedAt: nil), "Slice appears once you have confirmed the printer and colours")
    }

    /// Slicing -> Cancel; done -> Print; a change after -> Slice again; failed -> Slice again with the settings kept.
    /// MUTATION: drop the `.slicing` first line (a second Slice tap could start a second slice) -> red.
    func testTheButtonFollowsTheSlice() {
        XCTAssertEqual(L.action(step: .settings, confirmed: true, slice: .slicing(percent: 41), sliceCurrent: true, printerName: "U1"), .cancelSlicing)
        XCTAssertEqual(L.action(step: .model, confirmed: true, slice: .slicing(percent: nil), sliceCurrent: true, printerName: "U1"), .cancelSlicing,
                       "whatever the step, a running slice is never offered again")
        XCTAssertEqual(L.action(step: .preview, confirmed: true, slice: .done, sliceCurrent: true, printerName: "U1"), .print)
        XCTAssertEqual(L.action(step: .preview, confirmed: true, slice: .done, sliceCurrent: false, printerName: "U1"), .sliceAgain(afterFailure: false))
        XCTAssertEqual(L.action(step: .settings, confirmed: true, slice: .failed, sliceCurrent: true, printerName: "U1"), .sliceAgain(afterFailure: true))
        XCTAssertEqual(L.hint(.sliceAgain(afterFailure: true), step: .settings, slicedAt: nil), "Your settings and colour choices are kept")
    }

    /// THE MATCH FOLLOWS WHAT THE PRINTER REPORTS, not the model's colour order (the white-newts lesson).
    /// MUTATION: in `propose`, pair colour i with loaded[i] -> white goes on head 1 (red) -> red.
    func testColoursAreMatchedToWhatIsLoadedNotTheModelsOrder() async throws {
        let printers = try await MockHub(ticking: false).printers()
        let u1 = try XCTUnwrap(printers.first { $0.id == "u1" })
        let loaded = L.loaded(u1)
        XCTAssertEqual(loaded.map(\.place), ["Head 1", "Head 2", "Head 3", "Head 4"])
        // The model lists WHITE first.
        let picks = L.propose(modelColours: ["#F2F0EA", "#D83A3A"], loaded: loaded)
        XCTAssertEqual(picks.map(\.slot), ["2", "0"], "white on the white head (3), red on the red head (1)")
        XCTAssertEqual(L.reportSentence(printer: u1, loaded: loaded), "The U1 reports head 1 Red, 2 Black, 3 White, 4 Blue.")
    }

    /// A confirmation holds only for the same printer, the same matches and EXACTLY what the printer reported.
    /// MUTATION: compare only `printerId` in `confirmationHolds` -> the swapped-reels case passes -> red.
    func testAConfirmationIsVoidWhenThePrinterReportsSomethingElse() async throws {
        let printers = try await MockHub(ticking: false).printers()
        let u1 = try XCTUnwrap(printers.first { $0.id == "u1" })
        let swappedU1 = try XCTUnwrap(ModelPageFixture.swapped(printers).first { $0.id == "u1" })
        let choices = L.propose(modelColours: ["#D83A3A"], loaded: L.loaded(u1))
        let c = ModelPageState.Confirmed(printerId: "u1", colours: choices, loaded: L.loadedSignature(u1), at: Date())
        XCTAssertTrue(L.confirmationHolds(c, printerId: "u1", signature: L.loadedSignature(u1), choices: choices))
        XCTAssertFalse(L.confirmationHolds(c, printerId: "u1", signature: L.loadedSignature(swappedU1), choices: choices), "reels swapped")
        XCTAssertFalse(L.confirmationHolds(c, printerId: "sv08-max", signature: L.loadedSignature(u1), choices: choices), "other printer")
        var other = choices; other[0].slot = "3"
        XCTAssertFalse(L.confirmationHolds(c, printerId: "u1", signature: L.loadedSignature(u1), choices: other), "another head chosen")
    }

    /// The preview's checks: a pass is a green tick; a bed under 50° is a problem with its fix.
    /// MUTATION: `b >= 50` -> `b > 60` -> red.
    func testTheChecksSayPassesAsTicks() {
        let ok = PreviewChecks.lines(bed: 60, confirmed: true, colourCount: 2, printer: "U1", warnings: [])
        XCTAssertEqual(ok.map(\.ok), [true, true])
        XCTAssertEqual(ok.map(\.text), ["Bed is 60°, above the 50° minimum", "Both colours are loaded on the U1"])
        let cold = PreviewChecks.lines(bed: 35, confirmed: true, colourCount: 1, printer: "U1", warnings: ["Thin walls"])
        XCTAssertEqual(cold.map(\.ok), [false, true, false])
        XCTAssertEqual(ModelPageBed.key(forPlate: "Cool Plate"), "cool_plate_temp")
        // Grams per colour from the slice's own line (MUTATION: ignore `perFilament` -> "118 g filament" -> red); never a made-up split.
        XCTAssertEqual(PreviewGrams.split(total: 117.9, perFilament: [96.03, 21.87], colours: ["#D83A3A", "#F2F0EA"]).map { "\($0.amount) \($0.label)" },
                       ["96 g red", "22 g white"])
        XCTAssertEqual(PreviewGrams.split(total: 117.9, perFilament: nil, colours: ["#D83A3A", "#F2F0EA"]).map(\.label), ["filament"])
        XCTAssertEqual(ModelPageBed.key(forPlate: "Textured PEI Plate"), "textured_plate_temp")
    }

    /// Slicing must not need the filament colour on a printer that does not say what it holds.
    /// MUTATION: `nothingToConfirm` always false -> red; drop `oneColour` or `loaded.isEmpty` -> red.
    func testAPrinterThatReportsNoFilamentHasNothingToConfirmForAOneColourModel() async throws {
        let printers = try await MockHub(ticking: false).printers()
        var p = try XCTUnwrap(printers.first { $0.id == "sv08-max" })
        p.materials = []
        XCTAssertTrue(ModelPageLogic.nothingToConfirm(printer: p, loaded: [], oneColour: true))
        XCTAssertFalse(ModelPageLogic.nothingToConfirm(printer: p, loaded: [], oneColour: false), "several colours still need a head each")
        XCTAssertFalse(ModelPageLogic.nothingToConfirm(printer: nil, loaded: [], oneColour: true))
        var off = p; off.online = false
        XCTAssertFalse(ModelPageLogic.nothingToConfirm(printer: off, loaded: [], oneColour: true), "an offline printer is not one that does not say")
        let red = [ModelPageLogic.Loaded(slot: "0", place: "Head 1", hex: "#FF0000", name: "PLA")]
        XCTAssertFalse(ModelPageLogic.nothingToConfirm(printer: p, loaded: red, oneColour: true), "a printer that reports is still checked")
        XCTAssertEqual(ModelPageLogic.unreportedSentence(printer: p, sliceFor: "Generic PETG"),
                       "The SV08 Max doesn\u{2019}t say what filament is loaded, so there is nothing to match. "
                       + "It will be sliced for Generic PETG. Load that before you print, in any colour.")
        let line = PreviewChecks.lines(bed: 65, confirmed: true, sliceFor: "Generic PETG", colourCount: 1, printer: "SV08 Max", warnings: []).last
        XCTAssertEqual(line?.text, "Sliced for Generic PETG", "never \"The colour is loaded\": nobody knows that")
    }

    /// A lost slice offers "Slice again" only when it would do something: `startSlice` refuses until printer and colours are
    /// confirmed, so before that the button was dead (iPhone sweep).
    /// MUTATION: return "Slice again" whatever `confirmed` is -> red.
    func testALostSliceOffersSliceAgainOnlyOnceItCanSlice() {
        XCTAssertNil(ModelPageLogic.lostSliceAction(confirmed: false))
        XCTAssertEqual(ModelPageLogic.lostSliceAction(confirmed: true), "Slice again")
    }

    /// user.prep.colours-match-heads on the iPhone: a colour on a head loaded with a clearly different colour is warned on its row,
    /// and the confirm asks for an explicit "anyway". The Mac has done this; the phone confirmed silently (iPhone sweep). Same
    /// colour, or a colour the printer did not report, is never warned.
    /// MUTATION: `clearlyDifferent` always false -> red; always true -> red.
    func testAColourOnAHeadOfAClearlyDifferentColourIsWarnedAndTheConfirmSaysAnyway() {
        let loaded = [ModelPageLogic.Loaded(slot: "0", place: "Head 1", hex: "#7CB342", name: "PLA"),
                      ModelPageLogic.Loaded(slot: "1", place: "Head 2", hex: "#FFFFFF", name: "PLA"),
                      ModelPageLogic.Loaded(slot: "2", place: "Head 3", hex: nil, name: "PLA")]
        let purpleOnGreen = ModelPageState.ColourChoice(colour: "#6A1B9A", slot: "0")
        let greenOnGreen = ModelPageState.ColourChoice(colour: "#7CB342", slot: "0")
        let whiteOnWhite = ModelPageState.ColourChoice(colour: "#FAFAFA", slot: "1")
        let purpleOnUnknown = ModelPageState.ColourChoice(colour: "#6A1B9A", slot: "2")
        let warning = ModelPageLogic.mismatchWarning(purpleOnGreen, loaded: loaded)
        XCTAssertNotNil(warning)
        XCTAssertTrue(warning?.contains("head 1") == true && warning?.contains("a different colour") == true, warning ?? "")
        XCTAssertNil(ModelPageLogic.mismatchWarning(greenOnGreen, loaded: loaded))
        XCTAssertNil(ModelPageLogic.mismatchWarning(whiteOnWhite, loaded: loaded))
        XCTAssertNil(ModelPageLogic.mismatchWarning(purpleOnUnknown, loaded: loaded), "a colour the printer did not report is not a mismatch")
        XCTAssertEqual(ModelPageLogic.confirmTitle(choices: [greenOnGreen, whiteOnWhite], loaded: loaded),
                       "These are right: confirm printer and colours")
        XCTAssertEqual(ModelPageLogic.confirmTitle(choices: [greenOnGreen, purpleOnGreen], loaded: loaded), "Use these colours anyway")
    }
}

// MARK: - The page against the mock hub

@MainActor
final class ModelPageFlowTests: XCTestCase {
    private func opened(_ hub: MockHub, printer: String? = "u1") async -> (AppModel, ModelPageModel) {
        let app = await ModelPageFixture.app(hub)
        let page = ModelPageFixture.page(app, printer: printer)
        await page.open()
        return (app, page)
    }

    /// NOTHING SLICES BEFORE HE CONFIRMS, whatever is pressed. MUTATION: drop `guard confirmed` in `startSlice` -> red.
    func testNothingSlicesBeforeTheConfirmation() async {
        let hub = MockHub(ticking: false)
        let (_, page) = await opened(hub)
        XCTAssertEqual(page.modelColours, [ModelPageFixture.red, ModelPageFixture.white])
        XCTAssertEqual(page.action, .next)
        await page.pressButton()
        XCTAssertEqual(page.state.step, .settings)
        XCTAssertEqual(page.action, .confirmFirst)
        await page.pressButton()
        await page.startSlice()
        let calls = await hub.sliceCalls.count
        XCTAssertEqual(calls, 0, "no slice was asked of the hub")
        page.confirm()
        XCTAssertTrue(page.confirmed)
        XCTAssertEqual(page.action, .slice(printer: "Snapmaker U1"))
    }

    /// A RELOADED HEAD CLEARS THE CONFIRMATION, and the colours are matched again to what is loaded now.
    /// MUTATION: delete `state.confirmed = nil` from `reconcileChoices`, or keep the old slots in `printersChanged` -> red.
    func testTheConfirmationClearsWhenTheLoadedColoursChange() async {
        let (app, page) = await opened(MockHub(ticking: false))
        page.go(.settings)
        page.confirm()
        XCTAssertTrue(page.confirmed)
        XCTAssertEqual(page.choices.map(\.slot), ["0", "2"], "red on head 1, white on head 3")
        page.printersChanged(ModelPageFixture.swapped(app.store.printers))
        XCTAssertFalse(page.confirmed)
        XCTAssertNil(page.state.confirmed)
        XCTAssertEqual(page.action, .confirmFirst, "Slice is gone again")
        XCTAssertNotNil(page.clearedNote)
        XCTAssertEqual(page.choices.map(\.slot), ["3", "1"], "now blue,white,black,red: red is head 4, white head 2")
    }

    /// Choosing another printer clears it too. MUTATION: drop `state.confirmed = nil` from `choosePrinter` -> red.
    func testChangingThePrinterClearsTheConfirmation() async {
        let (_, page) = await opened(MockHub(ticking: false))
        page.confirm()
        XCTAssertTrue(page.confirmed)
        await page.choosePrinter("sv08-max")
        XCTAssertFalse(page.confirmed)
        XCTAssertEqual(page.state.printerId, "sv08-max")
    }

    /// THE WHOLE WAY: a one-colour model on a printer that reports no filament slices with no confirm press; the two-colour
    /// model on the same printer does not, and is told why. MUTATION: drop `nothingToConfirm ||` from `confirmed` -> red.
    func testAOneColourModelSlicesOnAPrinterThatReportsNoFilament() async {
        for several in [false, true] {
            let hub = MockHub(ticking: false)
            let app = await ModelPageFixture.app(hub)
            if !several {
                await hub.setPreviewReply(ModelPreview3MF(coloured: true, colours: [ModelPageFixture.white], triangleCount: 12,
                                                          parts: [DemoModel.box(0, 0, 0, 29, 29, 69, colour: ModelPageFixture.white)],
                                                          bounds: .init(min: [0, 0, 0], max: [29, 29, 69])))
                await hub.setInspectReply(AdaptInspection(origin: AdaptOriginInfo(kind: "3mf", filamentCount: 1, filamentTypes: ["PLA"]),
                                                          originKnown: true, printers: []))
            }
            let silent = app.store.printers.map { p -> Printer in var q = p; if p.id == "sv08-max" { q.materials = [] }; return q }
            let page = ModelPageModel(request: ModelPageRequest(path: ModelPageFixture.path, name: "Fidget.3mf", printerId: "sv08-max"),
                                      hubProvider: { app.hub }, printersProvider: { silent }, saveDelayNanos: 0, slicePollInterval: 0.05)
            await page.open()
            page.go(.settings)
            await ModelPageFixture.waitFor("presets") { page.slice.cannotSliceReason == nil }
            XCTAssertEqual(page.nothingToConfirm, !several)
            if several {
                XCTAssertEqual(page.action, .confirmFirst)
                page.confirm()
                XCTAssertTrue(page.confirmProblem?.contains("can't be matched") == true, page.confirmProblem ?? "no reason given")
            } else {
                XCTAssertNil(page.state.confirmed, "nobody confirmed anything")
                guard case .slice = page.action else { XCTFail("no Slice: \(page.action)"); continue }
            }
            await page.pressButton()
            let calls = await hub.sliceCalls.count
            XCTAssertEqual(calls, several ? 0 : 1)
        }
    }

    /// THE MODEL'S OWN MATERIAL, SAID ON THE PAGE (a PETG part was sliced as Generic PLA with nothing to say so).
    /// Four listed, the first used: every slot is sent PETG. No TPU profile: refused in words, never another material's.
    /// MUTATION: drop `sliceForTheModelsMaterial` -> PLA -> red; drop `noProfileFor` or `printsInTheFirst` -> it is offered Slice -> red.
    func testASilentPrinterSlicesForTheModelsOwnMaterial() async {
        for (types, used, sent) in [(["PETG"], [1], ["Generic PETG @System"]),
                                    (["PETG", "PLA", "PLA", "PLA"], [1], Array(repeating: "Generic PETG @System", count: 4)),
                                    (["PLA", "PLA", "PETG", "PLA"], [3], []),     // head 3 of a one-head printer: still asked
                                    (["TPU"], [1], [])] {
            let hub = MockHub(ticking: false)
            let app = await ModelPageFixture.app(hub)
            await hub.setPreviewReply(ModelPreview3MF(coloured: true, colours: [ModelPageFixture.white], triangleCount: 12,
                                                      parts: [DemoModel.box(0, 0, 0, 29, 29, 69, colour: ModelPageFixture.white)],
                                                      bounds: .init(min: [0, 0, 0], max: [29, 29, 69])))
            var i = AdaptInspection(origin: AdaptOriginInfo(kind: "3mf", filamentCount: types.count, filamentTypes: types), originKnown: true, printers: [])
            i.coloursUsed = used
            await hub.setInspectReply(i)
            let silent = app.store.printers.map { p -> Printer in var q = p; if p.id == "sv08-max" { q.materials = [] }; return q }
            let page = ModelPageModel(request: ModelPageRequest(path: ModelPageFixture.path, name: "Clip.3mf", printerId: "sv08-max"),
                                      hubProvider: { app.hub }, printersProvider: { silent }, saveDelayNanos: 0, slicePollInterval: 0.05)
            await page.open()
            page.go(.settings)
            await page.pressButton()
            let bodies = await hub.sliceCalls
            if sent.isEmpty {
                XCTAssertEqual(page.action, .confirmFirst)
                page.confirm()
                XCTAssertTrue(page.confirmProblem?.contains(types == ["TPU"] ? "no TPU profile for the SV08 Max" : "Slice it in PrinterPilot on your Mac") == true, page.confirmProblem ?? "no reason")
                XCTAssertEqual(bodies.count, 0)
            } else {
                XCTAssertEqual(bodies.first.map { $0.filamentList.count > 1 ? $0.filamentList : [$0.filament] }, sent, "\(types)")
            }
        }
        // A word of its own: PLA never finds PLA-CF, and an unverified profile is not one.
        let list = [SlicerPresetEntry(name: "Generic PLA-CF @System", vendor: "O", compatibility: .yes, variant: ""),
                    SlicerPresetEntry(name: "Generic TPU @System", vendor: "O", compatibility: .unverified, variant: ""),
                    SlicerPresetEntry(name: "Sovol SV08 Max PETG @SV08", vendor: "S", compatibility: .yes, variant: "")]
        XCTAssertNil(ModelPageLogic.filamentPreset(for: "PLA", in: list))
        XCTAssertNil(ModelPageLogic.filamentPreset(for: "TPU", in: list))
        XCTAssertEqual(ModelPageLogic.filamentPreset(for: "PETG", in: list), "Sovol SV08 Max PETG @SV08")
    }

    /// The Max is off when the page opens and is switched on after: the slice still becomes the model's own material.
    /// MUTATION: drop the call from `printersChanged` -> it stays Generic PLA -> red.
    func testAPrinterThatComesOnWithThePageOpenSlicesForTheModelsMaterial() async {
        let hub = MockHub(ticking: false)
        let app = await ModelPageFixture.app(hub)
        await hub.setPreviewReply(ModelPreview3MF(coloured: true, colours: [ModelPageFixture.white], triangleCount: 12,
                                                  parts: [DemoModel.box(0, 0, 0, 29, 29, 69, colour: ModelPageFixture.white)],
                                                  bounds: .init(min: [0, 0, 0], max: [29, 29, 69])))
        await hub.setInspectReply(AdaptInspection(origin: AdaptOriginInfo(kind: "3mf", filamentCount: 1, filamentTypes: ["PETG"]),
                                                  originKnown: true, printers: []))
        func max(online: Bool) -> [Printer] {
            app.store.printers.map { p in var q = p; if p.id == "sv08-max" { q.materials = []; q.online = online }; return q }
        }
        let page = ModelPageModel(request: ModelPageRequest(path: ModelPageFixture.path, name: "Clip.3mf", printerId: "sv08-max"),
                                  hubProvider: { app.hub }, printersProvider: { max(online: false) }, saveDelayNanos: 0, slicePollInterval: 0.05)
        await page.open()
        XCTAssertFalse(page.nothingToConfirm, "off: it may well say what it holds once it is on")
        page.printersChanged(max(online: true))
        await ModelPageFixture.waitFor("the model's material") { page.slice.filament == "Generic PETG @System" }
        XCTAssertTrue(page.nothingToConfirm)
    }

    /// A MODEL THAT COULD NOT BE READ HAS AN UNKNOWN NUMBER OF COLOURS, NOT ONE: no Slice without a confirm.
    /// MUTATION: drop `modelLoad == .ready` from `nothingToConfirm` -> red.
    func testAModelThatCouldNotBeReadIsNotTakenForOneColour() async {
        let hub = MockHub(ticking: false)
        let app = await ModelPageFixture.app(hub)
        await hub.setPreviewFails(true)
        let silent = app.store.printers.map { p -> Printer in var q = p; if p.id == "sv08-max" { q.materials = [] }; return q }
        let page = ModelPageModel(request: ModelPageRequest(path: ModelPageFixture.path, name: "Fidget.3mf", printerId: "sv08-max"),
                                  hubProvider: { app.hub }, printersProvider: { silent }, saveDelayNanos: 0, slicePollInterval: 0.05)
        await page.open()
        page.go(.settings)
        XCTAssertFalse(page.nothingToConfirm)
        XCTAssertEqual(page.action, .confirmFirst)
    }

    /// "Print on a different printer" opens the page on THAT printer even when the page kept another one for this model.
    /// MUTATION: drop the `request.choosesPrinter` branch in `ModelPageModel.open` -> the kept printer wins -> red.
    func testAnExplicitPrinterBeatsTheKeptOne() async {
        let hub = MockHub(ticking: false)
        let app = await ModelPageFixture.app(hub)
        let first = ModelPageFixture.page(app, printer: "u1")
        await first.open()
        await first.choosePrinter("sv08-max")          // kept for this model
        let req = ModelPageRequest(path: ModelPageFixture.path, name: "Slinky slipper v2.3mf", printerId: "u1", choosesPrinter: true)
        let page = ModelPageModel(request: req, hubProvider: { app.hub }, printersProvider: { app.store.printers },
                                  saveDelayNanos: 0, slicePollInterval: 0.05)
        await page.open()
        XCTAssertEqual(page.state.printerId, "u1")
    }

    /// A SECOND SLICE TAP IS IGNORED: two taps in a row ask the hub once, and the button is Cancel while it runs.
    /// MUTATION: drop the `.slicing` guard in `startSlice` AND `SliceFlowModel.slice`'s `stage != .slicing` -> 2 calls -> red.
    func testASecondSliceTapStartsNothing() async {
        let hub = MockHub(ticking: false, slicerMode: .hold)
        let (_, page) = await opened(hub)
        page.go(.settings)
        page.confirm()
        await ModelPageFixture.waitFor("presets") { page.slice.cannotSliceReason == nil }
        async let a: Void = page.pressButton()
        async let b: Void = page.pressButton()
        _ = await (a, b)
        await page.pressButton()            // by now the button is "Cancel slicing"
        let calls = await hub.sliceCalls.count
        XCTAssertLessThanOrEqual(calls, 1)
        XCTAssertEqual(calls, 1, "the first tap sliced: confirmed=\(page.confirmed) problem=\(page.slice.problem ?? "-") why=\(page.slice.cannotSliceReason ?? "-") stage=\(page.slice.stage)")
        XCTAssertEqual(page.action, .slice(printer: "Snapmaker U1"), "the third tap was Cancel, not another slice")
    }

    /// A SLICE IS MADE WITH THE CONFIRMED PRINTER, and finishing moves the page to Preview with Print.
    func testAFinishedSliceLandsOnPreviewWithPrint() async {
        let hub = MockHub(ticking: false)
        let (_, page) = await opened(hub)
        page.go(.settings)
        page.confirm()
        await ModelPageFixture.waitFor("presets") { page.slice.cannotSliceReason == nil }
        await page.pressButton()
        await ModelPageFixture.waitFor("the slice") { page.slice.stage == .done }
        await ModelPageFixture.waitFor("preview") { page.state.step == .preview }
        XCTAssertEqual(page.action, .print)
        let sent = await hub.sliceCalls.first
        XCTAssertEqual(sent?.printerId, "u1")
        XCTAssertEqual(sent?.modelPath, ModelPageFixture.path)
        // Changing a setting afterwards makes it "Slice again".
        page.slice.setOverride("wall_loops", to: .one("4"))
        XCTAssertEqual(page.action, .sliceAgain(afterFailure: false))
    }

    /// A SLICE STARTED ON THE FULL SLICE SCREEN ("More slice settings", which drives the page's own slice flow) is kept on the
    /// page like one the page started, so a page closed mid-slice follows it when reopened; and it does not move the page to
    /// Preview, which would close that screen under him. It was never written down (iPhone sweep).
    /// MUTATION: drop the adoption in `sliceMoved` -> red (no job kept); drop the `sliceFromFullScreen` check -> red (step moves).
    func testASliceFromTheFullSliceScreenIsKeptOnThePageAndFollowedAfterAReopen() async throws {
        let hub = MockHub(ticking: false)
        let (app, page) = await opened(hub)
        page.go(.settings)
        page.confirm()
        await ModelPageFixture.waitFor("presets") { page.slice.cannotSliceReason == nil }
        await page.slice.slice()                    // what the full slice screen's Slice does
        let id = try XCTUnwrap(page.slice.jobId)
        await ModelPageFixture.waitFor("the slice") { page.slice.stage == .done }
        await ModelPageFixture.waitFor("the job kept") { page.state.sliceJob == id && page.state.slicedAt != nil }
        XCTAssertEqual(page.state.step, .settings, "the step under the full slice screen stays put")
        await page.waitForSave()
        let kept = await hub.storedModelPageJSON(ModelPageLogic.key(path: ModelPageFixture.path))
        let stored = try XCTUnwrap(kept)
        XCTAssertEqual(stored["slice_job"] as? String, id, "the job is on the hub's kept page")
        let again = ModelPageFixture.page(app, printer: nil)
        await again.open()
        XCTAssertEqual(again.state.sliceJob, id, "a reopened page knows the slice")
        await ModelPageFixture.waitFor("the reopened page follows it") { again.slice.jobId == id && again.slice.stage == .done }
        let calls = await hub.sliceCalls.count
        XCTAssertEqual(calls, 1, "following it sliced nothing again")
    }

    /// THE PAGE SURVIVES THE APP BEING CLOSED: step, printer, confirmation, colours and settings round-trip through the hub's
    /// store as JSON in the contract's names, and a second page (the app reopened, or the Mac) opens where this one was.
    /// MUTATION: skip `scheduleSave` in `confirm`, or drop the kept-state read in `open` -> red.
    func testThePageRoundTripsThroughTheHub() async throws {
        let hub = MockHub(ticking: false)
        let (app, page) = await opened(hub)
        page.go(.settings)
        page.confirm()
        await ModelPageFixture.waitFor("presets") { page.slice.cannotSliceReason == nil }
        page.slice.setOverride("wall_loops", to: .one("4"))
        page.settingsChanged()
        await page.waitForSave()
        let stored = await hub.storedModelPageJSON(ModelPageLogic.key(path: ModelPageFixture.path))
        let json = try XCTUnwrap(stored)
        XCTAssertEqual(json["step"] as? String, "settings")
        XCTAssertEqual(json["printer_id"] as? String, "u1")
        let confirmed = try XCTUnwrap(json["confirmed"] as? [String: Any])
        XCTAssertEqual(confirmed["printer_id"] as? String, "u1")
        XCTAssertEqual((confirmed["colours"] as? [[String: Any]])?.count, 2)
        XCTAssertEqual((json["settings"] as? [String: Any])?["wall_loops"] as? String, "4")
        XCTAssertEqual(json["preset"] as? String, page.slice.process, "the Mac's name for the print profile is written too")
        XCTAssertEqual(json["filament_preset"] as? String, page.slice.filament)

        let again = ModelPageFixture.page(app, printer: nil)
        await again.open()
        XCTAssertEqual(again.state.step, .settings)
        XCTAssertTrue(again.confirmed, "the confirmation still holds: nothing the printer reports changed")
        XCTAssertEqual(again.slice.overrides.value(for: "wall_loops"), .one("4"))
        XCTAssertEqual(again.action, .slice(printer: "Snapmaker U1"))
    }

    /// THE COLOURS HE CONFIRMED REACH THE PRINT (the white-newts lesson), by the Mac's own path: the hub's colour question in
    /// the FILE's numbering, the confirmed match sent to `/v1/adapt/apply` (`slice: false`, `colour_map`), and the PREPARED
    /// project sliced, so the hub writes the answer down against the file and the queue's Start hands it to the printer
    /// (hub: `test_the_phones_model_page_path_carries_the_confirmed_heads_to_the_start`).
    /// MUTATION: skip `prepareColours` in `startSlice` (no apply; the original model is sliced) -> red.
    func testTheConfirmedColoursAreWhatTheFileIsPreparedWith() async {
        let hub = MockHub(ticking: false, adaptMode: .colours)
        let (_, page) = await opened(hub)
        XCTAssertEqual(page.choices.map(\.source), [1, 2, 3, 4], "the rows are the file's own colours, in its numbering")
        page.go(.settings)
        // He moves the file's colour 4 (white) onto head 1, whatever the proposal was.
        page.choose(slot: "0", forColour: 3)
        page.confirm()
        XCTAssertTrue(page.confirmed)
        await ModelPageFixture.waitFor("presets") { page.slice.cannotSliceReason == nil }
        let want = ModelPageLogic.colourMap(page.choices)
        XCTAssertEqual(want?["4"], 0)
        await page.pressButton()
        let apply = await hub.applyCalls.last
        XCTAssertEqual(apply?.colourMap, want, "the confirmed match is what the file is prepared with")
        XCTAssertEqual(apply?.slice, false, "prepared, not sliced, by the adapt step")
        XCTAssertEqual(apply?.printer, "u1")
        let sliced = await hub.sliceCalls.first
        XCTAssertNotNil(sliced)
        XCTAssertNotEqual(sliced?.modelPath, ModelPageFixture.path, "the PREPARED project is sliced, not the original")
        XCTAssertEqual(sliced?.filamentList.count, 4, "one filament per colour, as prepared")
    }

    /// CANCEL REALLY STOPS THE SLICE: the hub is asked to stop that job (`POST /v1/slicer/jobs/{id}/cancel`).
    /// MUTATION: drop the `cancelSlice` call from `cancelSlicing` -> red.
    func testCancelAsksTheHubToStopThatSlice() async {
        let hub = MockHub(ticking: false, slicerMode: .hold)
        let (_, page) = await opened(hub)
        page.go(.settings)
        page.confirm()
        await ModelPageFixture.waitFor("presets") { page.slice.cannotSliceReason == nil }
        await page.pressButton()
        await ModelPageFixture.waitFor("slicing") { page.slice.jobId != nil }
        let id = page.slice.jobId
        XCTAssertEqual(page.action, .cancelSlicing)
        await page.pressButton()
        var cancels: [String] = []
        for _ in 0..<50 { cancels = await hub.sliceCancels; if !cancels.isEmpty { break }; try? await Task.sleep(nanoseconds: 20_000_000) }
        XCTAssertEqual(cancels, [id].compactMap { $0 })
        XCTAssertEqual(page.action, .slice(printer: "Snapmaker U1"), "back to Slice, nothing kept")
        XCTAssertNil(page.state.sliceJob)
    }

    /// A hub with no model-page store (older) still gives a working page that starts at step 1.
    func testAnOlderHubStillOpensThePage() async {
        let hub = MockHub(ticking: false)
        await hub.setModelPagesAvailable(false)
        let (_, page) = await opened(hub)
        XCTAssertEqual(page.state.step, .model)
        page.go(.settings)
        page.confirm()
        await page.waitForSave()
        XCTAssertTrue(page.confirmed)
    }

    // MARK: What closing the page loses ("Ask the chat" asks first only then)

    /// Settings kept on the Mac come back when the model is opened again, so there is nothing to ask.
    /// MUTATION: do not set `keptSettings` after a save -> red at "it is saved".
    func testASavedSettingIsNotLostByClosing() async {
        let hub = MockHub(ticking: false)
        let (app, page) = await opened(hub)
        await ModelPageFixture.waitFor("presets") { page.slice.preset != nil }
        XCTAssertFalse(page.losesSettingsOnClose, "opening alone changes nothing")
        page.slice.setOverride("wall_loops", to: .one("7"))
        page.settingsChanged()
        await page.waitForSave()
        XCTAssertFalse(page.losesSettingsOnClose, "it is saved")
        let again = ModelPageFixture.page(app)
        await again.open()
        await ModelPageFixture.waitFor("the kept setting") { again.slice.overrides.value(for: "wall_loops") == .one("7") }
        XCTAssertFalse(again.losesSettingsOnClose)
    }

    /// MUTATION: drop the `keptSettings` comparison from `losesSettingsOnClose`.
    func testASettingTheHubCouldNotKeepIsLostByClosing() async {
        let hub = MockHub(ticking: false)
        await hub.setModelPagesAvailable(false)
        let (_, page) = await opened(hub)
        await ModelPageFixture.waitFor("presets") { page.slice.preset != nil }
        XCTAssertFalse(page.losesSettingsOnClose)
        page.slice.setOverride("wall_loops", to: .one("7"))
        page.settingsChanged()
        await page.waitForSave()
        XCTAssertTrue(page.losesSettingsOnClose)
    }

    /// Painting and the plate's layout are not in what the page keeps. MUTATION: make `hasChangesThatAreNotKept` always false.
    func testPaintingAndPlateLayoutAreLostByClosing() async {
        let (_, page) = await opened(MockHub(ticking: false))
        await ModelPageFixture.waitFor("presets") { page.slice.preset != nil }
        page.slice.setPaint([PaintStroke(kind: .supports, mode: .block, radiusMm: 2, points: [SIMD3(0, 0, 0)])])
        XCTAssertTrue(page.losesSettingsOnClose, "painting")
        page.slice.setPaint([])
        XCTAssertFalse(page.losesSettingsOnClose)
        page.slice.plateOptions.copies = 3
        XCTAssertTrue(page.losesSettingsOnClose, "copies")
        page.slice.plateOptions = SlicePlateOptions()
        page.slice.plateOptions.plate = 2
        XCTAssertFalse(page.slice.hasChangesThatAreNotKept, "the chosen plate is kept")
    }

    /// A slice kept on the hub is FOLLOWED when the page opens again, never started again.
    /// MUTATION: drop `slice.resume` from `startSlicer` -> the reopened page is not Print -> red.
    func testAKeptSliceIsPickedUpNotRedone() async {
        let hub = MockHub(ticking: false)
        let (app, page) = await opened(hub)
        page.go(.settings)
        page.confirm()
        await ModelPageFixture.waitFor("presets") { page.slice.cannotSliceReason == nil }
        await page.pressButton()
        await ModelPageFixture.waitFor("the slice") { page.slice.stage == .done && page.state.slicedAt != nil }
        await page.waitForSave()
        let again = ModelPageFixture.page(app)
        await again.open()
        await ModelPageFixture.waitFor("the kept slice") { again.slice.stage == .done }
        XCTAssertEqual(again.action, .print)
        let calls = await hub.sliceCalls.count
        XCTAssertEqual(calls, 1, "reopening followed the kept slice; it did not slice again")
    }
}

// MARK: - The print sheet's rules

final class PrintSheetLogicTests: XCTestCase {
    /// START IS GREY UNTIL THE PLATE BOX IS TICKED (phone-10). MUTATION: drop `plateClear` from `startEnabled` -> red.
    func testStartIsGreyUntilThePlateIsTicked() {
        XCTAssertFalse(PrintSheetLogic.startEnabled(choice: .now, plateClear: false, sending: false, finished: false, printerReady: true, hasFile: true))
        XCTAssertTrue(PrintSheetLogic.startEnabled(choice: .now, plateClear: true, sending: false, finished: false, printerReady: true, hasFile: true))
        XCTAssertFalse(PrintSheetLogic.startEnabled(choice: .now, plateClear: true, sending: false, finished: false, printerReady: false, hasFile: true),
                       "print now on a busy printer is not offered")
        XCTAssertTrue(PrintSheetLogic.startEnabled(choice: .queue, plateClear: true, sending: false, finished: false, printerReady: false, hasFile: true),
                      "it can still go in that printer's queue")
        XCTAssertFalse(PrintSheetLogic.startEnabled(choice: .now, plateClear: true, sending: true, finished: false, printerReady: true, hasFile: true),
                       "a second tap while sending does nothing")
        XCTAssertEqual(PrintSheetLogic.startHint(choice: .now, plateClear: false, printerReady: true, printer: "U1"),
                       "Start stays grey until the plate box is ticked")
        XCTAssertEqual(PrintSheetLogic.otherPrintersLine(others: ["Sovol SV08 Max", "Bambu H3C"]),
                       "SV08 Max or H3C. It goes back to Settings to be sliced for that printer and its colours.")
    }
}

// MARK: - Screens and the stall test

@MainActor
final class ModelPageScreenTests: XCTestCase {
    /// PUSHED, as in the app (Make or Jobs pushes it), so the back button is drawn as in phone-07/08.
    private func host(_ app: AppModel, _ page: ModelPageModel) -> some View {
        let gate = PushGate()
        gate.shown = true
        return PushHost(gate: gate, page: page)
            .environmentObject(app).environmentObject(app.store).environmentObject(app.queue)
    }

    /// Every model-page mockup, drawn from the real view: phone-07, 08a, 08, 15, 16, 09.
    func testEveryModelPageScreenIsDrawn() async {
        // phone-07: step 1.
        var app = await ModelPageFixture.app(MockHub(ticking: false))
        var page = ModelPageFixture.page(app)
        await page.open()
        let found07 = await HostedUI.identifiers(in: host(app, page), size: RedesignShots.size, wait: 1.5)
        XCTAssertTrue(HostedUI.ids(found07).contains("modelPageButton-next"), "\(HostedUI.ids(found07))")
        XCTAssertFalse(HostedUI.ids(found07).contains { $0.hasPrefix("modelPageButton-slice") }, "no Slice on step 1")
        await RedesignShots.render("phone-07-model-page", host(app, page))

        // phone-08a: Settings, not confirmed: no button.
        page.go(.settings)
        await ModelPageFixture.waitFor("presets") { page.slice.catalog != nil }
        let found08a = await HostedUI.identifiers(in: host(app, page), size: RedesignShots.size, wait: 1.5)
        XCTAssertFalse(HostedUI.ids(found08a).contains { $0.hasPrefix("modelPageButton") }, "no button before confirming: \(HostedUI.ids(found08a))")
        await RedesignShots.render("phone-08a-settings-unconfirmed", host(app, page))

        // phone-08: confirmed -> Slice for Snapmaker U1.
        page.confirm()
        let found08 = await HostedUI.identifiers(in: host(app, page), size: RedesignShots.size, wait: 1.5)
        XCTAssertTrue(HostedUI.ids(found08).contains("modelPageButton-slice"), "\(HostedUI.ids(found08))")
        await RedesignShots.render("phone-08-model-settings", host(app, page))

        // phone-15: slicing.
        app = await ModelPageFixture.app(MockHub(ticking: false, slicerMode: .hold))
        page = ModelPageFixture.page(app)
        await page.open()
        page.go(.settings)
        page.confirm()
        await ModelPageFixture.waitFor("presets") { page.slice.cannotSliceReason == nil }
        await page.pressButton()
        await ModelPageFixture.waitFor("slicing") { page.slice.stage == .slicing && page.slice.job != nil }
        await RedesignShots.render("phone-15-state-slicing", host(app, page))
        page.cancelSlicing()

        // phone-16: slice failed.
        app = await ModelPageFixture.app(MockHub(ticking: false, slicerMode: .sliceFails))
        page = ModelPageFixture.page(app)
        await page.open()
        page.go(.settings)
        page.confirm()
        await ModelPageFixture.waitFor("presets") { page.slice.cannotSliceReason == nil }
        await page.pressButton()
        await ModelPageFixture.waitFor("the failure") { if case .failed = page.slice.stage { return true }; return false }
        let found16 = await HostedUI.identifiers(in: host(app, page), size: RedesignShots.size, wait: 1.5)
        XCTAssertTrue(HostedUI.ids(found16).contains("modelSliceFailed"))
        XCTAssertTrue(HostedUI.ids(found16).contains("modelPageButton-sliceAgain"))
        await RedesignShots.render("phone-16-state-slice-failed", host(app, page))

        // phone-09: preview after a slice.
        app = await ModelPageFixture.app(MockHub(ticking: false))
        page = ModelPageFixture.page(app)
        await page.open()
        page.go(.settings)
        page.confirm()
        await ModelPageFixture.waitFor("presets") { page.slice.cannotSliceReason == nil }
        await page.pressButton()
        await ModelPageFixture.waitFor("preview") { page.state.step == .preview && page.slice.stage == .done }
        let found09 = await HostedUI.identifiers(in: host(app, page), size: RedesignShots.size, wait: 2.5)
        XCTAssertTrue(HostedUI.ids(found09).contains("modelPageButton-print"))
        XCTAssertTrue(HostedUI.ids(found09).contains("modelCheckOk"))
        await RedesignShots.render("phone-09-model-preview", host(app, page), wait: 2.5)

        // phone-10: the print sheet, ticked.
        await RedesignShots.render("phone-10-print-sheet",
                                   PrintSheet(model: page, onDifferentPrinter: {})
                                       .environmentObject(app).environmentObject(app.store).environmentObject(app.queue))
    }

    /// THE PAGE ANSWERS WHILE IT LOADS (100 ms rule; the repeat complaint). The model, the slicer's settings and the layers all load while
    /// the main thread keeps drawing; the step bar is tapped throughout.
    /// MUTATION: decode the model or build the settings catalog synchronously in `open` -> a long gap -> red.
    func testTheModelPageNeverStallsWhileItLoads() async throws {
        let app = await ModelPageFixture.app(MockHub(ticking: false))
        let page = ModelPageFixture.page(app)
        // The page is PUSHED onto a screen already showing, as in the app: the window and the stack exist first.
        let gate = PushGate()
        let hostView = UIHostingController(rootView: PushHost(gate: gate, page: page)
            .environmentObject(app).environmentObject(app.store).environmentObject(app.queue))
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: RedesignShots.size)
        window.rootViewController = hostView
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        try await Task.sleep(nanoseconds: 500_000_000)
        let meter = ModelPageStallMeter()
        meter.start()
        gate.shown = true
        let t0 = Date()
        while Date().timeIntervalSince(t0) < 10, page.slice.catalog == nil || page.modelLoad == .loading {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        let loadedAt = Date().timeIntervalSince(t0)
        for s in [ModelPageState.Step.settings, .preview, .model, .settings] {
            page.go(s)
            try await Task.sleep(nanoseconds: 120_000_000)
        }
        meter.stop()
        print("MODELPAGE-STALL gaps=\(meter.gaps.map { "\(Int($0.at * 1000))ms:+\(Int($0.gap * 1000))" }) loaded=\(Int(loadedAt * 1000))")
        XCTAssertNotNil(page.slice.catalog, "the settings arrived (otherwise this measured nothing)")
        XCTAssertLessThan(meter.worst, 0.25, "the main thread went \(Int(meter.worst * 1000)) ms without drawing")
    }
}

/// Pushes the page from outside the view.
@MainActor final class PushGate: ObservableObject { @Published var shown = false }

struct PushHost: View {
    @ObservedObject var gate: PushGate
    let page: ModelPageModel
    var body: some View {
        NavigationStack {
            Text("Make").navigationDestination(isPresented: $gate.shown) { ModelPageView(model: page) }
        }
    }
}

/// The longest gap between two frames of the main run loop: the longest a tap could go unanswered.
@MainActor
final class ModelPageStallMeter: NSObject {
    private var link: CADisplayLink?
    private var last: CFTimeInterval = 0
    private(set) var worst: CFTimeInterval = 0
    func start() {
        last = CACurrentMediaTime()
        let l = CADisplayLink(target: self, selector: #selector(tick))
        l.add(to: .main, forMode: .common)
        link = l
    }
    func stop() { link?.invalidate(); link = nil; worst = max(worst, CACurrentMediaTime() - last) }
    private(set) var gaps: [(at: CFTimeInterval, gap: CFTimeInterval)] = []
    private var t0: CFTimeInterval = CACurrentMediaTime()
    @objc private func tick() {
        let now = CACurrentMediaTime()
        if now - last > 0.1 { gaps.append((last - t0, now - last)) }
        worst = max(worst, now - last)
        last = now
    }
}
