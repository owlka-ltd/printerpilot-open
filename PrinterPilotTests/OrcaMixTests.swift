import SwiftUI
import XCTest
@testable import PrinterPilot

/// The OrcaSlicer version check, the 2.5 preview list and Compare, colour mixing, a preset from a Spoolman spool and a logo from a
/// picture (docs/HUB-API-CONTRACT.md). Each test names the mutation it catches.
@MainActor
final class OrcaMixTests: XCTestCase {

    private func ready(_ hub: MockHub, printer: String = "u1") async throws -> SliceFlowModel {
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: "/Users/alex/Desktop/owl.3mf", name: "owl.3mf", hubProvider: { hub },
                               printersProvider: { printers }, preferredPrinter: printer, onQueued: {},
                               pollInterval: 0, maxMisses: 3, pause: { _ in })
        await m.start()
        await m.waitForVersion()
        return m
    }

    // MARK: 1. The version check

    /// MUTATION: drop the `orcaCheck.matches == false` line from `cannotSliceReason` -> Slice stays on and this fails.
    func testADifferentOrcaSlicerTurnsSliceOffWithTheHubsOwnWords() async throws {
        let hub = MockHub(ticking: false)
        await hub.setOrca(matches: false)
        let m = try await ready(hub)
        XCTAssertEqual(m.orcaCheck?.matches, false)
        let why = try XCTUnwrap(m.cannotSliceReason)
        XCTAssertTrue(why.contains("OrcaSlicer 2.5.0 installed"), why)
        XCTAssertTrue(why.contains("Install OrcaSlicer 2.4.2"), "the fix is said too: \(why)")
    }

    /// "Could not tell" refuses nothing; matching says nothing.
    func testAVersionThatCannotBeReadRefusesNothing() async throws {
        let hub = MockHub(ticking: false)
        await hub.setOrca(matches: nil)
        let m = try await ready(hub)
        XCTAssertNil(m.orcaCheck?.matches)
        XCTAssertNil(m.cannotSliceReason)
    }

    /// An older hub without the route: nothing said, nothing offered (no preview, no mixing).
    func testAnOlderHubWithoutTheVersionRouteOffersNothingNew() async throws {
        let hub = MockHub(ticking: false)
        await hub.setOrcaVersionUnavailable()
        let m = try await ready(hub)
        XCTAssertNil(m.orcaCheck)
        XCTAssertFalse(m.previewOn)
        XCTAssertFalse(m.canMix)
        XCTAssertNil(m.cannotSliceReason)
    }

    /// The live hub's answer, trimmed. MUTATION: read `orca_preview` from the wrong key -> preview off.
    func testTheLiveVersionAnswerDecodes() throws {
        let json = #"{"current":{"orca_version":"2.4.2"},"orca_version_check":{"installed":"2.4.2","settings_for":"2.4.2","matches":true,"message":"OrcaSlicer 2.4.2 matches PrinterPilot's settings list.","fix":""},"orca_preview":{"on":true,"app":"/Applications/OrcaSlicer-2.5.0-beta.app","settings_for":"2.5.0-beta","used_for_normal_slicing":false,"profiles_note":"A preview slice uses the normal presets.","orca_version_check":{"installed":"2.5.0-beta","settings_for":"2.5.0-beta","matches":true,"message":"ok","fix":""}}}"#
        let v = try OrcaMixWire.version(from: Data(json.utf8))
        XCTAssertEqual(v.versionCheck?.matches, true)
        XCTAssertEqual(v.preview?.on, true)
        XCTAssertEqual(v.preview?.shortVersion, "2.5")
        XCTAssertEqual(v.preview?.canSlice, true)
        let old = try OrcaMixWire.version(from: Data(#"{"current":{}}"#.utf8))
        XCTAssertNil(old.versionCheck); XCTAssertNil(old.preview)
    }

    // MARK: 2. The 2.5 preview list and Compare

    /// MUTATION: read `differences.new` from another key, or drop the removed keys from `rows` -> the counts below fail.
    func testThePreviewListSaysWhatIsNewRemovedAndChanged() throws {
        let p = try OrcaMixWire.previewSchema(from: MockOrcaMix.previewSchemaData())
        XCTAssertEqual(p.schema.orcaTag, "v2.5.0-beta")
        XCTAssertTrue(p.message.contains("not use it for normal slicing"))
        let new = OrcaPreviewListModel.rows(p, filter: .new, query: "")
        XCTAssertEqual(Set(new.map(\.key)), ["adaptive_infill_mode", "enable_mixed_color_sublayer", "filament_is_mixed"])
        XCTAssertTrue(new.allSatisfy { $0.badge == "New" })
        XCTAssertEqual(OrcaPreviewListModel.rows(p, filter: .removed, query: "").map(\.key), ["gcode_comments"])
        let changed = OrcaPreviewListModel.rows(p, filter: .changed, query: "")
        XCTAssertEqual(changed.map(\.key), ["travel_speed"])
        XCTAssertEqual(changed.first?.detail, "Now one value per extruder")
        XCTAssertEqual(OrcaPreviewListModel.rows(p, filter: .new, query: "mixed").count, 2, "search narrows it")
    }

    /// MUTATION: stop polling (return after `startCompare`) -> it never reaches `.done`.
    func testCompareRunsBothSlicesToThePlainEnglishDifference() async throws {
        let hub = MockHub(ticking: false)
        let m = try await ready(hub)
        let r = try XCTUnwrap(m.compareRequest())
        XCTAssertTrue(r.mix.isEmpty)
        let c = OrcaCompareModel(hub: { hub }, request: r, pause: { _ in })
        await c.run()
        guard case .done(let s) = c.state else { return XCTFail("not done: \(c.state)") }
        XCTAssertEqual(s.normalOrca, "2.5.1")
        XCTAssertEqual(s.previewOrca, "2.4.2")
        let sent = try XCTUnwrap(JSONSerialization.jsonObject(with: r.body()) as? [String: Any])
        XCTAssertNil(sent["orca"], "a comparison sends no orca key")
        XCTAssertEqual(s.printTimeS.normal, 2875)
        XCTAssertFalse(s.printTimeS.same)
        XCTAssertTrue(s.sentences.first?.hasPrefix("Print time:") == true)
        XCTAssertEqual(s.settingsChanged.map(\.key), ["retraction_length", "travel_speed"])
        XCTAssertEqual(s.onlyInPreview, 2)
    }

    /// A comparison cannot carry a mix (the hub's 422): the screen says so instead of offering it.
    func testCompareIsOffWhileAMixIsSet() async throws {
        let hub = MockHub(ticking: false)
        let m = try await ready(hub)
        XCTAssertNil(m.cannotCompareReason)
        m.setMix(MixRequest(components: [1, 2], ratio: [50, 50]), estimate: nil, predicted: nil)
        XCTAssertNotNil(m.cannotCompareReason)
        XCTAssertNil(m.compareRequest())
    }

    // MARK: 3. Colour mixing

    /// MUTATION: delete the `if let mix` block in `slice()` -> no `mix`, no `orca: preview`, and one filament.
    func testAMixGoesOnTheSliceAsAPreviewSliceWithOneFilamentPerHead() async throws {
        let hub = MockHub(ticking: false)
        let m = try await ready(hub)
        XCTAssertTrue(m.canMix, "the U1 has four loaded filaments and the hub can mix")
        XCTAssertEqual(m.loadedFilaments.map(\.number), [1, 2, 3, 4])
        m.setMix(MixRequest(components: [2, 3], ratio: [60, 40]), estimate: nil, predicted: "#8A8A8C")
        await m.slice()
        await m.waitUntilSettled()
        let sliceCallsNow = await hub.sliceCalls
        let sent = try XCTUnwrap(sliceCallsNow.last)
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: sent.body()) as? [String: Any])
        XCTAssertNil(body["orca"], "a mix is an ordinary slice: no orca key")
        XCTAssertEqual(body["mix_compare"] as? Bool, true)
        let mix = try XCTUnwrap((body["mix"] as? [[String: Any]])?.first)
        XCTAssertEqual(mix["components"] as? [Int], [2, 3])
        XCTAssertEqual(mix["ratio"] as? [Double], [60, 40])
        XCTAssertEqual(mix["apply_to"] as? String, "model")
        XCTAssertEqual((body["filament"] as? [String])?.count, 4, "one filament per head")
        // And what mixing really did, read off the finished job.
        XCTAssertEqual(m.stage, .done)
        let report = try XCTUnwrap(m.job?.mix)
        XCTAssertFalse(report.actualSentences.isEmpty)
        XCTAssertEqual(report.extraToolChanges, 12)
    }

    /// No mix, no new keys: an ordinary slice is byte-for-byte what it was.
    func testNoMixSendsNoneOfTheNewKeys() throws {
        let r = SliceRequest(modelPath: "/m.3mf", printerId: "u1", vendor: nil, machine: "m", process: "p", filament: "f", overrides: [:])
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: r.body()) as? [String: Any])
        XCTAssertNil(body["mix"]); XCTAssertNil(body["orca"]); XCTAssertNil(body["mix_compare"])
    }

    /// A gradient is two components and forces fine layers; chosen objects go as `{object}`.
    func testAGradientForcesFineLayersAndObjectsGoByID() {
        let m = MixRequest(components: [1, 2], ratio: [50, 50], gradient: (from: [90, 10], to: [10, 90]), applyTo: .objects([5]))
        let w = m.wire
        XCTAssertEqual(w["fine_layers"] as? Bool, true)
        XCTAssertEqual((w["gradient"] as? [String: Any])?["from"] as? [Double], [90, 10])
        XCTAssertEqual((w["apply_to"] as? [[String: Int]])?.first?["object"], 5)
    }

    /// The live hub's suggest and estimate answers (U1 black + white), trimmed.
    func testTheLiveSuggestAndEstimateAnswersDecode() throws {
        let s = ##"{"target":"#808080","fine_layers":false,"assumption":"The colour shown is a prediction.","suggestions":[{"components":[1,2],"ratio":[77.78,22.22],"predicted":"#828282","delta_e":0.75,"closeness":{"delta_e":0.8,"band":"same","phrase":"the same colour"},"sentence":"filament 1 and filament 2 at 78:22 would print about #828282."}],"preview":{"ratio":[60.0,40.0],"printed_ratio":[60.0,40.0],"predicted":"#AAAAAA","closeness":{"delta_e":13.8,"band":"near","phrase":"close, a slightly different shade"},"components":[1,2]}}"##
        let a = try OrcaMixWire.suggest(from: Data(s.utf8))
        XCTAssertEqual(a.suggestions.first?.predicted, "#828282")
        XCTAssertEqual(a.suggestions.first?.closeness?.phrase, "the same colour")
        XCTAssertEqual(a.preview?.predicted, "#AAAAAA")
        XCTAssertEqual(a.preview?.components, [1, 2])
        let e = #"{"per_mix":[{"layers":100,"height_mm":20.0,"layer_height_mm":0.2,"whole_layers":{"tool_changes":99,"extra_time_s":2772,"sentence":"About 99 extra tool changes, roughly 46 more minutes."},"fine_layers":{"tool_changes":199,"extra_time_s":6965,"sentence":"About 200 extra tool changes, roughly 1.9 more hours."},"chosen":"whole_layers"}],"notes":[],"basis":"Counted."}"#
        let est = try OrcaMixWire.estimate(from: Data(e.utf8))
        XCTAssertEqual(est.perMix.first?.chosenCost?.toolChanges, 99)
        XCTAssertEqual(est.perMix.first?.chosenCost?.sentence, "About 99 extra tool changes, roughly 46 more minutes.")
    }

    /// MUTATION: make `loadEstimate` ask nothing -> no cost on screen before slicing.
    func testTheMixSheetShowsTheColourAndTheCostBeforeSlicing() async throws {
        let hub = MockHub(ticking: false)
        let m = try await ready(hub)
        let mix = MixColourModel(hub: { hub }, filaments: m.loadedFilaments, printerId: "u1", modelPath: m.modelPath,
                                 machine: m.machine, debounce: 0)
        mix.toggle(3)                                  // three components now
        XCTAssertEqual(mix.components, [1, 2, 3])
        XCTAssertEqual(mix.shares.reduce(0, +), 100, accuracy: 1)
        mix.changed()
        await mix.settle()
        XCTAssertNotNil(mix.predicted)
        XCTAssertTrue(mix.estimate?.perMix.first?.chosenCost?.sentence.hasPrefix("About") == true)
        let mixEstimateCallsNow = await hub.mixEstimateCalls
        let asked = try XCTUnwrap(mixEstimateCallsNow.last)
        XCTAssertEqual(asked.modelPath, m.modelPath, "the hub reads the model's height")
        XCTAssertEqual(asked.mix.first?.components, [1, 2, 3])
        // Match a colour: nearest first, and "Use" puts it on the mix.
        mix.mode = .match
        mix.target = Color(hex: "#7F2020")
        await mix.findMatches()
        let best = try XCTUnwrap(mix.suggestions.first)
        mix.use(best)
        XCTAssertEqual(mix.components, best.components)
        XCTAssertEqual(mix.mode, .pick)
    }

    /// The swatch follows the slider AT ONCE, worked out on the phone with the hub's formula; the hub is asked only after the
    /// slider settles. MUTATION: drop `predicted = localPrediction` from `changed()` -> the swatch waits for the hub.
    func testThePredictedColourFollowsTheSliderWithoutWaitingForTheHub() async throws {
        let hub = MockHub(ticking: false)
        let fils = [SliceFlowModel.LoadedFilament(number: 1, hex: "#000000", name: "Generic PLA", material: "PLA"),
                    SliceFlowModel.LoadedFilament(number: 2, hex: "#FFFFFF", name: "Generic PLA", material: "PLA")]
        let mix = MixColourModel(hub: { hub }, filaments: fils, printerId: "u1", modelPath: "/m.3mf", machine: nil, debounce: 30)
        XCTAssertEqual(mix.predicted, "#BCBCBC", "black and white 50:50 in linear light, as the hub says")
        mix.firstShare = 80
        XCTAssertEqual(mix.predicted, MixColour.predict(["#000000", "#FFFFFF"], [80, 20]))
        let asked = await hub.mixSuggestCalls
        XCTAssertTrue(asked.isEmpty, "the hub is not asked while the slider is still moving")
    }

    /// A head whose colour the printer does not report is listed, said in words, and never mixed as a made-up grey.
    func testAHeadWithNoReportedColourIsNotMixedAsAGuess() {
        let fils = [SliceFlowModel.LoadedFilament(number: 1, hex: nil, name: "PLA", material: "PLA"),
                    SliceFlowModel.LoadedFilament(number: 2, hex: "#FF0000", name: "Red PLA", material: "PLA"),
                    SliceFlowModel.LoadedFilament(number: 3, hex: "#0000FF", name: "Blue PLA", material: "PLA")]
        let mix = MixColourModel(hub: { nil }, filaments: fils, printerId: "u1", modelPath: "/m.3mf", machine: nil, debounce: 30)
        XCTAssertEqual(mix.components, [2, 3], "the heads with a colour are the ones offered first")
        mix.toggle(1)
        XCTAssertEqual(mix.components, [2, 3], "the head with no colour cannot be added")
    }

    // MARK: 4. Logo from a picture

    /// MUTATION: stop reading `only_step` -> the logo is offered beside other steps, which the hub refuses.
    func testTheLogoIsNeverOfferedBesideOtherStepsAndADesignThatIsALogoIsOfferedNothing() async throws {
        let v = try await MockHub().cadVocabulary()
        let logo = try XCTUnwrap(v.op("logo"))
        XCTAssertTrue(logo.onlyStep); XCTAssertTrue(logo.firstOnly)
        XCTAssertFalse(v.addable(after: []).map(\.id).contains("logo"))
        XCTAssertFalse(v.addable(after: [CadStep(id: "b", op: "box", values: [:])]).map(\.id).contains("logo"))
        XCTAssertEqual(v.addable(after: [CadStep(id: "logo", op: "logo", values: [:])]).count, 0)
    }

    /// The row is there only when the hub's vocabulary has the logo. MUTATION: drop `logoReady` from the condition.
    func testLogoFromAPictureIsOfferedOnlyByAHubThatHasIt() {
        func ids(_ logo: Bool) -> [String] {
            MakeSource.doors(cadReady: true, meshyReady: false, logoReady: logo).flatMap { $0.options.map(\.id) }
        }
        XCTAssertFalse(ids(false).contains("logo"))
        XCTAssertTrue(ids(true).contains("logo"))
        XCTAssertFalse(MakeSource.doors(cadReady: false, meshyReady: false, logoReady: true).flatMap { $0.options.map(\.id) }.contains("logo"))
    }

    /// The contract's route for a generic app: create, store the picture, replace the steps with ONE logo step, then the colours.
    /// MUTATION: send the change as `add` -> the design keeps its first box and the hub refuses the logo beside it.
    func testALogoIsMadeAsOneLogoStepAndItsColoursAreListed() async throws {
        let hub = MockHub(ticking: false)
        let printers = try await hub.printers()
        let flow = LogoFlowModel(hub: { hub }, printers: printers)
        XCTAssertNotNil(flow.cannotMakeReason)
        let png = UIGraphicsImageRenderer(size: CGSize(width: 8, height: 8)).pngData { c in
            UIColor.red.setFill(); c.fill(CGRect(x: 0, y: 0, width: 8, height: 8))
        }
        flow.choose(data: png, name: "owl.png")
        XCTAssertEqual(flow.name, "owl")
        flow.width = 80
        await flow.make()
        XCTAssertEqual(flow.stage, .made)
        let cadChangeCallsNow = await hub.cadChangeCalls
        let change = try XCTUnwrap(cadChangeCallsNow.last)
        XCTAssertEqual(change.change["type"] as? String, "replace")
        let ops = try XCTUnwrap(change.change["ops"] as? [[String: Any]])
        XCTAssertEqual(ops.count, 1)
        XCTAssertEqual(ops.first?["op"] as? String, "logo")
        XCTAssertEqual(ops.first?["width"] as? Double, 80)
        XCTAssertFalse((ops.first?["asset"] as? String ?? "").isEmpty, "the stored picture's hash")
        XCTAssertEqual(flow.colours?.shown.count, 3)
        XCTAssertEqual(flow.colours?.shown.first?.head, 1)
        let logoColourCallsNow = await hub.logoColourCalls
        let asked = try XCTUnwrap(logoColourCallsNow.last)
        XCTAssertEqual(asked.printer, flow.printerId)
        XCTAssertEqual(LogoFlowModel.headsText(flow.colours?.now ?? []), "1,2,3")
    }

    // MARK: 5. Spoolman

    /// MUTATION: stop decoding `spoolman` on the filament answer -> the list is never shown.
    func testThePrinterSaysWhetherItHasSpoolman() throws {
        let j = #"{"printer_id":"x","slots":[],"spoolman":{"available":true,"spools":[],"source":"spoolman"},"questions":[]}"#
        XCTAssertEqual(try HubCoding.decode(PrinterFilament.self, from: Data(j.utf8)).spoolman?.available, true)
        let old = #"{"printer_id":"x","slots":[]}"#
        XCTAssertNil(try HubCoding.decode(PrinterFilament.self, from: Data(old.utf8)).spoolman)
    }

    /// MUTATION: call nothing in `makePreset` -> no preset in My presets.
    func testMakeAPresetFromASpoolPutsItInMyPresetsAndSaysWhatItSet() async throws {
        let hub = MockHub(ticking: false)
        let s = SpoolmanSpoolsModel(printerId: "sv08-max", hub: { hub })
        await s.fetch()
        guard case .ready(let list) = s.load else { return XCTFail("\(s.load)") }
        XCTAssertEqual(list.spools.map(\.id), [7, 12, 15])
        XCTAssertEqual(list.spools.first { $0.id == 15 }?.makePreset?.eligible, false)
        let spool = try XCTUnwrap(list.spools.first)
        await s.makePreset(spool)
        guard case .made(let r)? = s.outcome[7] else { return XCTFail("\(String(describing: s.outcome[7]))") }
        XCTAssertTrue(r.created)
        XCTAssertTrue(r.notes.contains { $0.contains("50°C") })
        let mine = try await hub.myPresets(printerId: "sv08-max")
        XCTAssertTrue(mine.contains { $0.id == r.preset.id })
        // Again: the same ONE preset is refreshed.
        await s.makePreset(spool)
        guard case .made(let again)? = s.outcome[7] else { return XCTFail() }
        XCTAssertFalse(again.created)
        let count = try await hub.myPresets(printerId: "sv08-max").filter { $0.id == r.preset.id }.count
        XCTAssertEqual(count, 1)
    }

    // MARK: Hosted views: what is really on screen

    private func app() async -> AppModel {
        let a = AppModel(settings: HubSettings(), arguments: ["--mockhub"],
                         pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                         identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
        await a.store.refresh()
        return a
    }

    private func setupIDs(_ hub: MockHub) async throws -> Set<String> {
        let a = await app()
        let m = try await ready(hub)
        let view = NavigationStack { ScrollView { SliceSetupView(model: m).padding(16) } }
            .environmentObject(a).environmentObject(a.store).environmentObject(a.queue)
        return HostedUI.ids(await HostedUI.identifiers(in: view, size: CGSize(width: 390, height: 4000), wait: 1.5))
    }

    /// MUTATION: remove `OrcaVersionNote` from the setup screen -> the card is not drawn.
    func testHostedTheMismatchIsOnTheSetupScreenAndSliceIsOff() async throws {
        let bad = MockHub(ticking: false)
        await bad.setOrca(matches: false)
        let ids = try await setupIDs(bad)
        XCTAssertTrue(ids.contains("orcaVersionMismatch"), "\(ids.sorted())")
        XCTAssertTrue(ids.contains("sliceButtonOff"))
        let good = try await setupIDs(MockHub(ticking: false))
        XCTAssertFalse(good.contains("orcaVersionMismatch"))
        XCTAssertTrue(good.contains("sliceButtonOn"), "\(good.sorted())")
    }

    /// Mix a colour follows the hub's `can_mix`; Compare follows `can_compare`, never the (retired) preview.
    /// MUTATION: drop `SliceOrcaPreviewRows`, gate the mix row on the preview again, or drop the unavailable row -> red.
    func testHostedMixFollowsCanMixAndCompareFollowsThePreview() async throws {
        let on = try await setupIDs(MockHub(ticking: false))
        XCTAssertTrue(on.contains("sliceMixRow"), "\(on.sorted())")
        XCTAssertTrue(on.contains("sliceCompareRow"))
        XCTAssertTrue(on.contains("sliceCompareNote"), "the hub's note is under the row before the tap: \(on.sorted())")
        let offHub = MockHub(ticking: false)
        await offHub.setOrcaPreview(on: false)
        let off = try await setupIDs(offHub)
        XCTAssertTrue(off.contains("sliceMixRow"), "a 2.5.1 hub offers mixing with the preview off: \(off.sorted())")
        XCTAssertTrue(off.contains("sliceCompareRow"), "Compare is gated on can_compare, not the preview: \(off.sorted())")
        let oldHub = MockHub(ticking: false)
        await oldHub.setCanCompare(nil)
        let old = try await setupIDs(oldHub)
        XCTAssertFalse(old.contains("sliceCompareRow"), "an older hub sends no can_compare: no row")
        XCTAssertFalse(off.contains("sliceMixUnavailableReason"))
        let backHub = MockHub(ticking: false)
        await backHub.setOrcaPreview(on: false)
        await backHub.setCanMix(false)
        let back = try await setupIDs(backHub)
        XCTAssertTrue(back.contains("sliceMixUnavailableReason"), "a 2.4.2 hub says why, never hides: \(back.sorted())")
    }

    /// The chosen mix's cost is ON the setup screen before Slice.
    func testHostedTheChosenMixShowsItsCostBeforeSlicing() async throws {
        let hub = MockHub(ticking: false)
        let a = await app()
        let m = try await ready(hub)
        let est = try await hub.mixEstimate(MixEstimateQuery(mix: [MixRequest(components: [1, 2], ratio: [50, 50])], heightMm: 20, printer: "u1"))
        m.setMix(MixRequest(components: [1, 2], ratio: [50, 50]), estimate: est, predicted: "#7D3135")
        let view = NavigationStack { ScrollView { SliceSetupView(model: m).padding(16) } }
            .environmentObject(a).environmentObject(a.store).environmentObject(a.queue)
        let ids = HostedUI.ids(await HostedUI.identifiers(in: view, size: CGSize(width: 390, height: 4000), wait: 1.5))
        XCTAssertTrue(ids.contains("sliceMixCard"), "\(ids.sorted())")
        XCTAssertTrue(ids.contains("sliceMixCost"))
    }

    /// The Spoolman list is on the printer page of a printer that has Spoolman, with "Make a preset" per eligible spool.
    func testHostedSpoolmanSpoolsAreOnTheFilamentCardOnlyWithSpoolman() async throws {
        let a = await app()
        func ids(_ id: String) async -> Set<String> {
            let page = NavigationStack { PrinterDetailView(printerId: id) }
                .environmentObject(a).environmentObject(a.store).environmentObject(a.queue)
            return HostedUI.ids(await HostedUI.identifiers(in: page, size: CGSize(width: 390, height: 3000), wait: 2.5))
        }
        let sv = await ids("sv08-max")
        XCTAssertTrue(sv.contains("spoolmanSpools"), "\(sv.sorted().prefix(40))")
        XCTAssertTrue(sv.contains("spoolMakePreset-7"))
        XCTAssertFalse(sv.contains("spoolMakePreset-15"), "a spool with no material gets no button")
        let u1 = await ids("u1")
        XCTAssertFalse(u1.contains("spoolmanSpools"))
    }

    func testHostedTheLogoColoursAreListed() async throws {
        let c = try OrcaMixWire.logoColours(from: MockOrcaMix.logoColoursData(design: "d", revision: "r2", printer: "u1"))
        let ids = HostedUI.ids(await HostedUI.identifiers(in: ScrollView { LogoColoursCard(colours: c, problem: nil, printerName: "U1") }))
        XCTAssertTrue(ids.contains("logoColours"))
    }
}


// MARK: 6. The filament profile finder (My presets)

@MainActor
final class FilamentProfileFinderTests: XCTestCase {
    /// The real route's hit shape. MUTATION: read `nozzle_c` or `compatible` from the wrong key -> these fail.
    func testAHitDecodesWithItsTemperaturesAndFit() throws {
        let j = #"{"query":"polymaker","total":1,"results":[{"name":"Polymaker PLA Pro","brand":"Polymaker","material":"PLA","vendor":"OrcaFilamentLibrary","vendor_name":"Orca Filament Library","profile":"Polymaker PLA Pro @System","nozzle_c":{"first_layer":215,"other_layers":210,"range":[190,230]},"bed_c":{"Textured PEI Plate":{"first_layer":60,"other_layers":60}},"density_g_cm3":1.23,"diameter_mm":1.75,"compatible":true,"importable":true,"made_for":[],"variants":3,"also_in":[],"notes":[],"score":1}]}"#
        let r = try OrcaMixWire.profileSearch(from: Data(j.utf8))
        let h = try XCTUnwrap(r.results.first)
        XCTAssertEqual(h.nozzleFirst, 215); XCTAssertEqual(h.nozzleOther, 210)
        XCTAssertEqual(h.bed.first?.plate, "Textured PEI Plate")
        XCTAssertEqual(h.fitLine, "Works with this printer as is.")
        XCTAssertEqual(FilamentProfileWords.facts(h), "Nozzle 215 / 210 °C · Bed 60 °C (Textured PEI Plate) · 1.23 g/cm³")
    }

    /// MUTATION: make `probe` ignore the 404 -> the card would show on an older hub.
    func testTheFinderHidesOnAHubWithoutIt() async {
        let hub = MockHub(ticking: false)
        await hub.setProfileFinder(available: false)
        let f = FilamentProfileFinderModel(hub: { hub }, printerId: "u1")
        await f.probe()
        XCTAssertEqual(f.availability, .absent)
        let on = FilamentProfileFinderModel(hub: { MockHub(ticking: false) }, printerId: "u1")
        await on.probe()
        XCTAssertEqual(on.availability, .available)
    }

    /// Search, import, and the preset is in My presets with what was copied, changed and kept. MUTATION: drop the
    /// `presetFromProfile` call -> nothing is imported.
    func testSearchThenImportPutsItInMyPresetsAndSaysWhatChanged() async throws {
        let hub = MockHub(ticking: false)
        let f = FilamentProfileFinderModel(hub: { hub }, printerId: "u1")
        f.query = "bambu pla"
        await f.search()
        let hit = try XCTUnwrap(f.results.first)
        XCTAssertEqual(hit.name, "Bambu PLA Basic")
        XCTAssertEqual(hit.compatible, false)
        XCTAssertTrue(hit.fitLine?.contains("adapt it") == true)
        let made = await f.importProfile(hit)
        let r = try XCTUnwrap(made)
        XCTAssertFalse(r.asIs)
        XCTAssertTrue(r.adapted.contains { $0.value == "50" }, "the 35°C Cool Plate is raised to 50°C")
        XCTAssertFalse(r.kept.isEmpty)
        let mine = try await hub.myPresets(printerId: "u1")
        XCTAssertTrue(mine.contains { $0.id == r.preset.id })
        XCTAssertNotNil(f.imported[hit.id])
    }

    /// It is ON the My presets screen. MUTATION: remove `FilamentProfileFinderCard` from `MyPresetsView`.
    func testHostedTheFinderIsOnMyPresets() async throws {
        let hub = MockHub(ticking: false)
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: "/m.3mf", name: "m.3mf", hubProvider: { hub }, printersProvider: { printers },
                               preferredPrinter: "u1", pollInterval: 0, maxMisses: 3, pause: { _ in })
        await m.start()
        let ids = HostedUI.ids(await HostedUI.identifiers(in: NavigationStack { MyPresetsView(model: m) },
                                                         size: CGSize(width: 390, height: 2400), wait: 1.5))
        XCTAssertTrue(ids.contains("profileFinder"), "\(ids.sorted())")
    }
}

// MARK: - Colour mixing is gated on the hub's `can_mix`, not on the preview

@MainActor
final class MixAvailabilityTests: XCTestCase {
    private func parse(_ json: String) throws -> SlicerVersionInfo { try OrcaMixWire.version(from: Data(json.utf8)) }

    private func ready(_ hub: MockHub) async throws -> SliceFlowModel {
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: "/Users/alex/Desktop/owl.3mf", name: "owl.3mf", hubProvider: { hub },
                               printersProvider: { printers }, preferredPrinter: "u1", onQueued: {},
                               pollInterval: 0, maxMisses: 3, pause: { _ in })
        await m.start()
        await m.waitForVersion()
        return m
    }

    /// MUTATION: ignore `can_mix` in `OrcaMixWire.version` -> nil here.
    func testCanMixTrueParses() throws {
        let v = try parse(#"{"can_mix":true,"can_mix_reason":null,"can_mix_fix":null,"orca_preview":{"on":false}}"#)
        XCTAssertEqual(v.mixAvailability, MixAvailability(available: true))
    }

    func testCanMixFalseCarriesTheHubsReasonAndFix() throws {
        let v = try parse(#"{"can_mix":false,"can_mix_reason":"Colour mixing needs OrcaSlicer 2.5, and this hub is set back to OrcaSlicer 2.4.2. Normal slicing is not affected.","can_mix_fix":"To mix colours again, delete the file orca_use_2_4_2 in the hub's settings folder.","orca_choice":{"version":"2.4.2","set_back":true}}"#)
        XCTAssertEqual(v.mixAvailability?.available, false)
        XCTAssertTrue(v.mixAvailability?.explanation.contains("set back to OrcaSlicer 2.4.2") == true)
        XCTAssertTrue(v.mixAvailability?.explanation.contains("orca_use_2_4_2") == true)
    }

    /// An older hub with no `can_mix`: 2.5 in `orca_choice` means yes; the preview on means yes; neither means unknown.
    func testAbsentCanMixFallsBackToOrcaChoiceThenPreviewThenUnknown() throws {
        XCTAssertEqual(try parse(#"{"orca_choice":{"version":"2.5.1","set_back":false},"orca_preview":{"on":false}}"#).mixAvailability?.available, true)
        XCTAssertEqual(try parse(#"{"orca_preview":{"on":true}}"#).mixAvailability?.available, true)
        XCTAssertNil(try parse(#"{"orca_choice":{"version":"2.4.2"},"orca_preview":{"on":false}}"#).mixAvailability)
        XCTAssertNil(try parse(#"{"current":{"orca_version":"2.4.2"}}"#).mixAvailability)
    }

    /// The preview is OFF (retired) and the hub can mix: the row is offered. MUTATION: gate `canMix` on `orcaPreview` again.
    func testCanMixIsTrueWithThePreviewOff() async throws {
        let hub = MockHub(ticking: false)
        await hub.setOrcaPreview(on: false)
        let m = try await ready(hub)
        XCTAssertFalse(m.previewOn)
        XCTAssertTrue(m.canMix)
        XCTAssertNil(m.mixUnavailableReason)
    }

    func testAHubSetBackShowsTheReasonAndOffersNoMix() async throws {
        let hub = MockHub(ticking: false)
        await hub.setCanMix(false)
        let m = try await ready(hub)
        XCTAssertFalse(m.canMix)
        let why = try XCTUnwrap(m.mixUnavailableReason)
        XCTAssertTrue(why.contains("set back to OrcaSlicer 2.4.2"), why)
        XCTAssertTrue(why.contains("orca_use_2_4_2"), why)
    }

    func testAnUnknownHubHidesTheRowWithNoReason() async throws {
        let hub = MockHub(ticking: false)
        await hub.setOrcaVersionUnavailable()
        let m = try await ready(hub)
        XCTAssertFalse(m.canMix)
        XCTAssertNil(m.mixUnavailableReason)
    }

    /// MUTATION: put `o["orca"] = "preview"` back in `SliceRequest.body`.
    func testASliceWithAMixCarriesMixAndNoOrcaKey() throws {
        var r = SliceRequest(modelPath: "/m.3mf", printerId: "u1", vendor: nil, machine: "m", process: "p", filament: "f", overrides: [:])
        r.mix = [MixRequest(components: [1, 2], ratio: [50, 50])]
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: r.body()) as? [String: Any])
        XCTAssertNotNil(body["mix"])
        XCTAssertNil(body["orca"])
    }

    /// The suggest call does not depend on the preview being on.
    func testSuggestWorksWithThePreviewOff() async throws {
        let hub = MockHub(ticking: false)
        await hub.setOrcaPreview(on: false)
        let a = try await hub.mixSuggest(MixSuggestQuery(target: "#8A8A8C", filaments: [(1, "#FF0000"), (2, "#0000FF")]))
        XCTAssertFalse(a.suggestions.isEmpty)
    }
}

// MARK: - Colour mixing on the Bambu Lab H3C (Bambu Studio mixes there, hub)

@MainActor
final class H3CMixTests: XCTestCase {
    /// CMYKW in slots 1-5 of the AMS 3H rack, plus a tray with no colour and one whose PrintTool the printer did not say.
    static let cmykw: [LoadedTray] = [
        LoadedTray(slot: 5, mappingId: 4, tool: 1, type: "PLA", name: "PLA Basic", colourHex: "#FFFFFF", label: "AMS 1, slot 5"),
        LoadedTray(slot: 1, mappingId: 0, tool: 0, type: "PLA", name: "PLA Basic", colourHex: "#00AEEF", label: "AMS 1, slot 1"),
        LoadedTray(slot: 2, mappingId: 1, tool: 0, type: "PLA", name: "PLA Basic", colourHex: "#EC008C", label: "AMS 1, slot 2"),
        LoadedTray(slot: 3, mappingId: 2, tool: 1, type: "PLA", name: "PLA Basic", colourHex: "#FFF200", label: "AMS 1, slot 3"),
        LoadedTray(slot: 4, mappingId: 3, tool: 1, type: "PLA", name: "PLA Basic", colourHex: "#000000", label: "AMS 1, slot 4"),
        LoadedTray(slot: 6, mappingId: 5, tool: 1, type: "PLA", name: "PLA Basic", colourHex: nil, label: "AMS 1, slot 6"),
        LoadedTray(slot: 7, mappingId: 6, tool: nil, type: "PLA", name: "PLA Basic", colourHex: "#123456", label: "AMS 1, slot 7"),
    ]

    private func h3c(file: String = "bust.3mf", bambuInstalled: Bool = true, orcaMatches: Bool? = true) async throws -> (SliceFlowModel, MockHub) {
        let hub = MockHub(ticking: false)
        await hub.setSlicerEngineForTest(SlicerPresets.bambuStudio, printerId: "u1")
        await hub.setTrayMappingForTest(entry: "-", tools: nil, printerId: "u1", trays: Self.cmykw)
        await hub.setBambuStudioInstalled(bambuInstalled)
        await hub.setOrca(matches: orcaMatches)
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: "/Users/alex/Desktop/\(file)", name: file, hubProvider: { hub },
                               printersProvider: { printers }, preferredPrinter: "u1", onQueued: {},
                               pollInterval: 0, maxMisses: 3, pause: { _ in })
        await m.start()
        await m.waitForVersion()
        return (m, hub)
    }

    /// THE VERSION IS ASKED FOR THE PRINTER, and Bambu Studio's answer opens the row even when the hub's OrcaSlicer is the wrong
    /// version. MUTATION: call `slicerVersion()` without the printer, or keep the Orca version gate for the H3C -> red.
    func testTheH3CsOwnCanMixIsAskedForAndOrcasVersionDoesNotHoldItUp() async throws {
        let (m, hub) = try await h3c(orcaMatches: false)
        let asked = await hub.versionAskedFor
        XCTAssertEqual(asked.first ?? nil, "u1", "the first question is for the printer the screen opens on")
        XCTAssertEqual(m.mixAvailability?.engine, SlicerPresets.bambuStudio)
        XCTAssertTrue(m.canMix, "Bambu Studio mixes for the H3C whatever OrcaSlicer is installed")
    }

    /// THE FILAMENTS ARE THE COLOURED TRAYS, in slot order, numbered from 1, named by the hub's tray label.
    /// MUTATION: read `printer.materials` on the H3C, or keep the colourless / tool-less trays -> red.
    func testTheFilamentsToMixAreTheColouredTraysInSlotOrder() async throws {
        let (m, _) = try await h3c()
        XCTAssertEqual(m.loadedFilaments.map(\.tray), [1, 2, 3, 4, 5])
        XCTAssertEqual(m.loadedFilaments.map(\.number), [1, 2, 3, 4, 5])
        XCTAssertEqual(m.loadedFilaments.first?.placeName, "AMS 1, slot 1")
        XCTAssertEqual(m.mixSlicerName, "Bambu Studio")
    }

    /// THE MIXED SLICE SENDS EVERY TRAY (not the one the Trays picker chose), the mix numbered into that list, and no grown
    /// filament list. MUTATION: set `request.trays = sendableTrays` after `carryMix`, or grow `filamentList` -> red.
    func testAMixedH3CSliceSendsEveryTrayAndTheMix() async throws {
        let (m, hub) = try await h3c()
        m.chooseTray(3, forColour: 0)
        m.setMix(MixRequest(components: [2, 5], ratio: [30, 70]), estimate: nil, predicted: nil)
        await m.slice()
        await m.waitUntilSettled()
        let calls = await hub.sliceCalls
        let sent = try XCTUnwrap(calls.last)
        XCTAssertEqual(sent.trays, [1, 2, 3, 4, 5])
        XCTAssertEqual(sent.mix.first?.components, [2, 5])
        XCTAssertTrue(sent.filamentList.count <= 1, "the hub picks each tray's profile; no list is grown")
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: sent.body()) as? [String: Any])
        XCTAssertEqual(body["trays"] as? [Int], [1, 2, 3, 4, 5])
        XCTAssertEqual(body["mix_compare"] as? Bool, true)
        // Mixing off again: the Trays picker's one tray, as before.
        m.setMix(nil, estimate: nil, predicted: nil)
        await m.slice()
        await m.waitUntilSettled()
        let again = await hub.sliceCalls
        XCTAssertEqual(try XCTUnwrap(again.last).trays, [3])
    }

    /// WITH BAMBU STUDIO MISSING the row is shown disabled with the hub's reason and fix, never hidden.
    func testWithoutBambuStudioTheRowSaysWhyInTheHubsWords() async throws {
        let (m, _) = try await h3c(bambuInstalled: false)
        XCTAssertFalse(m.canMix)
        let why = try XCTUnwrap(m.mixUnavailableReason)
        XCTAssertTrue(why.hasPrefix("Colour mixing on this printer needs Bambu Studio"), why)
        XCTAssertTrue(why.contains("Bambu Studio 02.09"), why)
    }

    /// A LOOSE MODEL ON THE H3C takes one whole-model mix; a 3MF project may still pick objects.
    /// MUTATION: drop `mixWholeModelOnly`, or let `request` send objects for it -> red.
    func testALooseModelOnTheH3CIsMixedWhole() async throws {
        let (stl, hub) = try await h3c(file: "bust.stl")
        XCTAssertTrue(stl.mixWholeModelOnly)
        let mix = MixColourModel(hub: { hub }, filaments: stl.loadedFilaments, printerId: "u1", modelPath: stl.modelPath,
                                 machine: stl.machine, debounce: 0, wholeModelOnly: stl.mixWholeModelOnly)
        mix.objectIds = [1, 2]
        XCTAssertEqual(mix.request.applyTo, .model)
        let (project, _) = try await h3c(file: "bust.3mf")
        XCTAssertFalse(project.mixWholeModelOnly)
    }

    /// SUGGEST CARRIES THE PRINTER, and Bambu's measured recipes come back with the hub's basis.
    /// MUTATION: drop `printer` from the suggest query, or drop `basis` -> red.
    func testMatchingAColourOnTheH3CAsksForThePrinterAndShowsBambusBasis() async throws {
        let (m, hub) = try await h3c()
        let mix = MixColourModel(hub: { hub }, filaments: m.loadedFilaments, printerId: "u1", modelPath: m.modelPath,
                                 machine: m.machine, debounce: 0)
        mix.mode = .match
        mix.target = Color(hex: "#8E7CC3")
        await mix.findMatches()
        let calls = await hub.mixSuggestCalls
        let asked = try XCTUnwrap(calls.last)
        XCTAssertEqual(asked.printer, "u1")
        XCTAssertEqual(mix.basis, MockOrcaMix.bambuBasis)
        XCTAssertEqual(mix.recipeNote, MockOrcaMix.bambuNote)
        XCTAssertFalse(mix.suggestions.isEmpty)
    }

    /// The wire: `mix_engine`, and a suggest answer's `source`/`basis`/`note`.
    func testTheH3CWireDecodes() throws {
        let v = try OrcaMixWire.version(from: Data(#"{"can_mix":false,"can_mix_reason":"Colour mixing on this printer needs Bambu Studio.","can_mix_fix":"Install it.","mix_engine":"bambu_studio","mix_printer":"h3c"}"#.utf8))
        XCTAssertEqual(v.mixAvailability, MixAvailability(available: false, reason: "Colour mixing on this printer needs Bambu Studio.", fix: "Install it.", engine: "bambu_studio"))
        let a = try OrcaMixWire.suggest(from: Data(##"{"target":"#8E7CC3","source":"bambu_recipes","basis":"Bambu's own recipes.","note":"Measured with fine layers.","assumption":"","suggestions":[{"components":[1,2],"ratio":[40,60],"predicted":"#7F5FA0","sentence":"Bambu measured this."}]}"##.utf8))
        XCTAssertTrue(a.measured)
        XCTAssertEqual(a.basis, "Bambu's own recipes.")
        XCTAssertEqual(a.note, "Measured with fine layers.")
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: MixSuggestQuery(target: "#000000", filaments: [], printer: "h3c").body()) as? [String: Any])
        XCTAssertEqual(body["printer"] as? String, "h3c")
    }
}


// MARK: - Compare settings is gated on the hub's `can_compare`, not on the retired preview (hub)

@MainActor
final class CompareAvailabilityTests: XCTestCase {
    private func parse(_ json: String) throws -> SlicerVersionInfo { try OrcaMixWire.version(from: Data(json.utf8)) }

    private func ready(_ hub: MockHub, printer: String = "u1") async throws -> SliceFlowModel {
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: "/Users/alex/Desktop/owl.3mf", name: "owl.3mf", hubProvider: { hub },
                               printersProvider: { printers }, preferredPrinter: printer, onQueued: {},
                               pollInterval: 0, maxMisses: 3, pause: { _ in })
        await m.start()
        await m.waitForVersion()
        return m
    }

    /// MUTATION: ignore `can_compare` in `OrcaMixWire.version` -> nil here.
    func testCanCompareTrueParses() throws {
        let v = try parse(#"{"can_compare":true,"can_compare_reason":null,"can_compare_fix":null,"compare_with":"2.4.2","compare_name":"OrcaSlicer 2.4.2","compare_engine":"orcaslicer","orca_choice":{"version":"2.5.1"}}"#)
        XCTAssertEqual(v.compareAvailability, CompareAvailability(available: true, with: "2.4.2", name: "OrcaSlicer 2.4.2",
                                                                  engine: "orcaslicer", hubVersion: "2.5.1"))
    }

    func testCanCompareFalseCarriesTheHubsSentence() throws {
        let sentence = "Compare slices a file on two versions of OrcaSlicer, and this printer is sliced only by Bambu Studio, so there is no second slicer to compare with."
        let v = try parse(#"{"can_compare":false,"can_compare_reason":"\#(sentence)","can_compare_fix":null,"compare_with":null,"compare_name":null,"compare_engine":"bambu_studio"}"#)
        XCTAssertEqual(v.compareAvailability?.available, false)
        XCTAssertEqual(v.compareAvailability?.explanation, sentence)
        XCTAssertNil(v.compareAvailability?.with)
    }

    func testCompareNoteDecodesAndEmptyIsNil() throws {
        let note = "OrcaSlicer 2.4.2 has no presets for this printer, so it slices with the OrcaSlicer 2.5.1 presets."
        XCTAssertEqual(try parse(#"{"can_compare":true,"compare_with":"2.4.2","compare_note":"\#(note)"}"#).compareAvailability?.note, note)
        XCTAssertNil(try parse(#"{"can_compare":true,"compare_with":"2.4.2","compare_note":null}"#).compareAvailability?.note)
        XCTAssertNil(try parse(#"{"can_compare":true,"compare_with":"2.4.2","compare_note":""}"#).compareAvailability?.note)
    }

    /// The note is on the model before the tap while Compare can run, and gone when it cannot (the reason says why instead).
    /// MUTATION: drop the `available` guard in `compareNote` -> the disabled case fails.
    func testTheNoteShowsBeforeTheTapOnlyWhileCompareCanRun() async throws {
        let hub = MockHub(ticking: false)
        let m = try await ready(hub)
        XCTAssertEqual(m.compareNote, MockOrcaMix.compareNoteU1)
        await hub.setCanCompare(false)
        let off = try await ready(hub)
        XCTAssertNil(off.compareNote)
        await hub.setCanCompare(nil)
        let old = try await ready(hub)
        XCTAssertNil(old.compareNote)
    }

    func testAbsentCanCompareIsNil() throws {
        XCTAssertNil(try parse(#"{"orca_choice":{"version":"2.5.1"},"orca_preview":{"on":true},"can_mix":true}"#).compareAvailability)
    }

    /// The preview is OFF (retired) and the hub can compare: it is offered, named for the other OrcaSlicer, and sends no `orca`.
    /// MUTATION: gate `offersCompare` on `previewOn` again -> false here.
    func testCompareIsOfferedWithThePreviewOff() async throws {
        let hub = MockHub(ticking: false)
        await hub.setOrcaPreview(on: false)
        let m = try await ready(hub)
        XCTAssertFalse(m.previewOn)
        XCTAssertTrue(m.offersCompare)
        XCTAssertEqual(m.compareName, "OrcaSlicer 2.4.2")
        XCTAssertEqual(m.compareHubName, "OrcaSlicer 2.5.1")
        XCTAssertNil(m.cannotCompareReason)
        let r = try XCTUnwrap(m.compareRequest())
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: r.body()) as? [String: Any])
        XCTAssertNil(body["orca"])
        XCTAssertNil(body["mix"])
    }

    func testAnOlderHubOffersNoCompare() async throws {
        let hub = MockHub(ticking: false)
        await hub.setCanCompare(nil)
        let m = try await ready(hub)
        XCTAssertFalse(m.offersCompare)
    }

    /// The hub says it cannot (the other OrcaSlicer is missing): the row is off with the hub's reason and fix.
    func testCanCompareFalseDisablesWithTheHubsWords() async throws {
        let hub = MockHub(ticking: false)
        await hub.setCanCompare(false)
        let m = try await ready(hub)
        XCTAssertTrue(m.offersCompare)
        let why = try XCTUnwrap(m.cannotCompareReason)
        XCTAssertTrue(why.contains("OrcaSlicer 2.4.2 is not installed"), why)
        XCTAssertTrue(why.contains("Install OrcaSlicer 2.4.2"), why)
        XCTAssertNil(m.compareRequest())
    }

    /// The H3C (Bambu Studio only): disabled, with the hub's Bambu sentence.
    func testTheBambuPrinterCannotCompareAndSaysWhy() async throws {
        let hub = MockHub(ticking: false)
        await hub.setSlicerEngineForTest(SlicerPresets.bambuStudio, printerId: "u1")
        let m = try await ready(hub)
        XCTAssertEqual(m.compareAvailability?.available, false)
        XCTAssertEqual(m.cannotCompareReason, MockOrcaMix.compareBambuReason)
        XCTAssertNil(m.compareRequest())
    }

    func testAMixTurnsCompareOffInWords() async throws {
        let hub = MockHub(ticking: false)
        let m = try await ready(hub)
        m.setMix(MixRequest(components: [1, 2], ratio: [50, 50]), estimate: nil, predicted: nil)
        let why = try XCTUnwrap(m.cannotCompareReason)
        XCTAssertTrue(why.contains("cannot include a mixed colour"), why)
        XCTAssertTrue(why.contains("Remove the mix"), why)
        XCTAssertNil(m.compareRequest())
    }

    func testAWrongOrcaVersionTurnsCompareOff() async throws {
        let hub = MockHub(ticking: false)
        await hub.setOrca(matches: false)
        let m = try await ready(hub)
        XCTAssertEqual(m.cannotCompareReason, m.cannotSliceReason)
        XCTAssertNotNil(m.cannotCompareReason)
    }

    /// MUTATION: stop polling -> never .done. The hub's 422/409 refusals reach the sheet as .failed.
    func testTheCompareModelReachesDoneOn251Against242() async throws {
        let hub = MockHub(ticking: false)
        let m = try await ready(hub)
        let c = OrcaCompareModel(hub: { hub }, request: try XCTUnwrap(m.compareRequest()), pause: { _ in })
        await c.run()
        guard case .done(let s) = c.state else { return XCTFail("not done: \(c.state)") }
        XCTAssertEqual([s.normalOrca, s.previewOrca], ["2.5.1", "2.4.2"])
        XCTAssertTrue(s.sentences.first?.contains("OrcaSlicer 2.5.1") == true)
        XCTAssertEqual(c.profilesNote, "Each version sliced with its own presets, as it would if PrinterPilot used it.")
    }

    func testAHubThatCannotCompareRefusesTheRunInItsWords() async throws {
        let hub = MockHub(ticking: false)
        let m = try await ready(hub)
        let r = try XCTUnwrap(m.compareRequest())
        await hub.setCanCompare(false)
        let c = OrcaCompareModel(hub: { hub }, request: r, pause: { _ in })
        await c.run()
        guard case .failed(let why) = c.state else { return XCTFail("not failed: \(c.state)") }
        XCTAssertTrue(why.contains("not installed"), why)
    }
}
