import XCTest
@testable import PrinterPilot

/// The slice journey end to end against `MockHub`, whose answers are the real hub's JSON shapes
/// (`PrinterPilot/Hub/MockHubSlicer.swift`). What each test pins is a thing the customer would otherwise see go wrong:
/// a control that does nothing, a made-up reason, a setting that cannot be reached, a message that vanishes.
@MainActor
final class SliceFlowTests: XCTestCase {

    private func make(_ mode: MockSlicer.Mode = .normal, printer: String = "u1", path: String = "/Users/alex/Desktop/benchy.3mf",
                      queued: @escaping () -> Void = {}, maxMisses: Int = 3) async throws -> (SliceFlowModel, MockHub) {
        let hub = MockHub(ticking: false, slicerMode: mode)
        let printers = try await hub.printers()
        let model = SliceFlowModel(path: path, name: (path as NSString).lastPathComponent, hubProvider: { hub },
                                   printersProvider: { printers }, preferredPrinter: printer, onQueued: queued,
                                   pollInterval: 0, maxMisses: maxMisses, pause: { _ in })
        return (model, hub)
    }

    private func settle(_ m: SliceFlowModel) async { await m.waitUntilSettled() }

    // MARK: Setup

    func testItOpensOnTheChosenPrinterWithSensibleDefaultsAndEverySettingLoaded() async throws {
        let (m, _) = try await make()
        await m.start()
        XCTAssertEqual(m.stage, .setup)
        XCTAssertEqual(m.printerId, "u1")
        XCTAssertEqual(m.machine, "Snapmaker U1 (0.4 nozzle)")
        XCTAssertEqual(m.process, "0.20 Standard @Snapmaker U1 (0.4 nozzle)")
        XCTAssertEqual(m.filament, "Generic PLA @System", "the plain PLA, even though a brand's own PLA is listed first (as on the real list)")
        XCTAssertNil(m.cannotSliceReason)
        XCTAssertEqual(m.schema?.count, MockSlicer.schemaKeys.count)
        XCTAssertEqual(m.preset?.values["layer_height"], .one("0.20"))
        // Every setting the hub declared, plus the two the preset holds that the schema has no definition for.
        XCTAssertEqual(m.catalog?.total, MockSlicer.schemaKeys.count + 2, "the settings screen has every setting the hub declared")
        XCTAssertEqual(m.catalog?.undeclaredCount, 2)
    }

    func testChoosingADifferentPresetReloadsWhatTheSettingsHold() async throws {
        let (m, _) = try await make()
        await m.start()
        await m.choose(process: "0.12 Fine @Snapmaker U1 (0.4 nozzle)")
        XCTAssertEqual(m.preset?.process, "0.12 Fine @Snapmaker U1 (0.4 nozzle)")
        XCTAssertEqual(m.preset?.values["layer_height"], .one("0.12"), "the values follow the preset, not the first load")
        await m.choose(filament: "Generic PETG @System")
        XCTAssertEqual(m.preset?.values["filament_type"], .many(["PETG", "PETG"]))
    }

    /// REAL BEHAVIOUR, measured: Orca refuses a 0.4 mm print profile on a 0.6 mm machine ("not compatible"). A different
    /// nozzle moves the profile with it. REVERT: drop the re-default in `choose(machine:)` and the profile stays 0.4.
    func testChoosingAnotherNozzleMovesThePrintProfileToOneMadeForIt() async throws {
        let (m, _) = try await make()
        await m.start()
        await m.choose(process: "0.12 Fine @Snapmaker U1 (0.4 nozzle)")
        await m.choose(machine: "Snapmaker U1 (0.6 nozzle)")
        XCTAssertEqual(m.process, "0.20 Standard @Snapmaker U1 (0.6 nozzle)")
        XCTAssertEqual(m.preset?.values["nozzle_diameter"], .many(["0.6"]))
        // A profile that already fits is left alone.
        await m.choose(machine: "Snapmaker U1 (0.4 nozzle)")
        XCTAssertEqual(m.process, "0.20 Standard @Snapmaker U1 (0.4 nozzle)")
    }

    func testMachineTagsAndFit() {
        XCTAssertEqual(SliceFlowModel.machineTag("Snapmaker U1 (0.4 nozzle)"), "(0.4 nozzle)")
        XCTAssertNil(SliceFlowModel.machineTag("Sovol SV08 MAX 0.4 nozzle"), "no parentheses, no tag")
        XCTAssertTrue(SliceFlowModel.fits("0.20 Standard @Snapmaker U1 (0.4 nozzle)", machine: "Snapmaker U1 (0.4 nozzle)"))
        XCTAssertFalse(SliceFlowModel.fits("0.20 Standard @Snapmaker U1 (0.6 nozzle)", machine: "Snapmaker U1 (0.4 nozzle)"))
        XCTAssertTrue(SliceFlowModel.fits("anything", machine: nil), "with nothing to go on, everything fits")
        XCTAssertTrue(SliceFlowModel.fits("0.20mm Standard @SV08", machine: "Sovol SV08 MAX 0.4 nozzle"))
    }

    func testChoosingAnotherPrinterStartsOverWithThatPrintersPresets() async throws {
        let (m, _) = try await make()
        await m.start()
        await m.choosePrinter("sv08-max")
        XCTAssertEqual(m.printerId, "sv08-max")
        XCTAssertEqual(m.machine, "Sovol SV08 MAX 0.4 nozzle")
        XCTAssertEqual(m.process, "0.20 Standard @SV08")
    }

    func testAPrinterOrcaHasNoProfilesForCannotBeSlicedAndSaysSoInsteadOfOfferingAButton() async throws {
        let (m, hub) = try await make(printer: "k1-max")
        await m.start()
        XCTAssertTrue(m.presets?.hasNoProfiles == true)
        let why = try XCTUnwrap(m.cannotSliceReason)
        XCTAssertTrue(why.contains("no profiles for Creality K1 Max"), why)
        await m.slice()
        XCTAssertEqual(m.stage, .setup, "Slice did nothing, and the screen said why")
        let calls = await hub.sliceCalls
        XCTAssertTrue(calls.isEmpty, "nothing was sent to the hub")
    }

    func testWithNoPrinterThereIsNothingToSliceForAndTheScreenSaysSo() async throws {
        let hub = MockHub(ticking: false)
        let m = SliceFlowModel(path: "/a.stl", name: "a.stl", hubProvider: { hub }, printersProvider: { [] }, pause: { _ in })
        await m.start()
        guard case .blocked(let b) = m.stage else { return XCTFail("\(m.stage)") }
        XCTAssertEqual(b.title, "No printer yet")
    }

    // MARK: A Mac that cannot slice

    func testAHubWithoutTheSlicerIsBlockedWithAnInstruction() async throws {
        let (m, _) = try await make(.unavailable)
        await m.start()
        guard case .blocked(let b) = m.stage else { return XCTFail("\(m.stage)") }
        XCTAssertEqual(b.title, "Your Mac can't slice yet")
        XCTAssertTrue(b.message.contains("Update the PrinterPilot hub"), b.message)
    }

    func testAHubThatHasNotGeneratedTheSchemaSaysSoInItsOwnWords() async throws {
        let (m, _) = try await make(.noSchema)
        await m.start()
        guard case .blocked(let b) = m.stage else { return XCTFail("\(m.stage)") }
        XCTAssertTrue(b.message.contains("No Orca settings schema has been generated"), b.message)
        XCTAssertTrue(b.message.contains("slicer.schema"), "and its fix, so it can be done: \(b.message)")
    }

    /// A hub from before `/v1/slicer/preset`: slicing works, but the app cannot tell which settings a preset holds, so it
    /// offers none as editable. REVERT: treat a missing preset route as "everything is editable" and this fails.
    func testAHubThatCannotSayWhatPresetsHoldStillSlicesButOffersNoEdits() async throws {
        let (m, hub) = try await make(.noPresetValues)
        await m.start()
        XCTAssertEqual(m.stage, .setup)
        XCTAssertTrue(m.hubCannotSayValues)
        let cat = try XCTUnwrap(m.catalog)
        XCTAssertEqual(cat.total, MockSlicer.schemaKeys.count, "every setting is still there to read")
        // Every setting the hub could otherwise offer. A setting that is not a print setting at ALL still says so
        // rather than blaming the hub: that is a fact about the setting, true whatever this hub can report.
        XCTAssertTrue(cat.defs.filter { $0.editable && $0.settable }.allSatisfy { cat.availability($0) == .hubCannotSay })
        XCTAssertEqual(cat.availability(cat.defs.first { $0.key == "datadir" }!), .notASliceSetting(kind: "commandline"))
        XCTAssertNil(m.cannotSliceReason)
        await m.slice(); await settle(m)
        XCTAssertEqual(m.stage, .done)
        let calls = await hub.sliceCalls
        XCTAssertTrue(calls[0].overrides.isEmpty)
    }

    // MARK: The settings the presets never mention

    /// The bar, end to end through the model: a setting the preset is silent about is shown with Orca's own value,
    /// can be changed, is sent, and the plan card compares against Orca's value. REVERT: ignore `defaults` in
    /// `SlicerPresetValues.base` and the first assertion fails.
    func testASettingThePresetNeverMentionsCanBeChangedAndTheCardComparesAgainstOrcasOwnValue() async throws {
        let (m, hub) = try await make()
        await m.start()
        let cat = try XCTUnwrap(m.catalog)
        let seam = try XCTUnwrap(cat.defs.first { $0.key == "seam_position" })
        XCTAssertEqual(cat.availability(seam), .editable)
        XCTAssertEqual(cat.baseValue(seam), .one("aligned"), "Orca's own value, not a blank")
        XCTAssertNil(m.preset?.values["seam_position"], "and the preset really is silent about it")
        m.setOverride("seam_position", to: .one("back"))
        await m.slice(); await settle(m)
        let calls = await hub.sliceCalls
        XCTAssertEqual(calls[0].overrides, ["seam_position": .one("back")])
        let plan = try XCTUnwrap(m.plan)
        XCTAssertEqual(plan.changes.first?.old, .one("aligned"))
        XCTAssertEqual(plan.changes.first?.new, .one("back"))
    }

    /// The mock now holds both kinds of low-confidence setting, as the real hub's output does: one the hub merely doubts
    /// (editable, with a note) and one Orca itself marks read-only (view-only).
    func testADoubtedSettingIsEditableAndAnOrcaReadOnlyOneIsNot() async throws {
        let (m, _) = try await make()
        await m.start()
        let cat = try XCTUnwrap(m.catalog)
        let doubted = try XCTUnwrap(cat.defs.first { $0.key == "bed_exclude_area" })
        XCTAssertFalse(doubted.confident); XCTAssertEqual(cat.availability(doubted), .editable)
        let readonly = try XCTUnwrap(cat.defs.first { $0.key == "printer_technology" })
        guard case .viewOnly(let why) = cat.availability(readonly) else { return XCTFail("Orca's read-only stays read-only") }
        XCTAssertTrue(why.joined().contains("read-only"))
    }

    func testPerExtruderSettingsThePresetNeverMentionsKeepTheirShape() async throws {
        let (m, _) = try await make()
        await m.start()
        let d = try XCTUnwrap(m.catalog?.defs.first { $0.key == "fan_min_speed" })
        XCTAssertEqual(m.catalog?.baseValue(d), .many(["100", "100"]), "the list shape the hub reported, so an edit stays a list")
    }

    func testWhatIsNotASliceSettingAndWhatOrcaIgnoresAreSaidNotOffered() async throws {
        let (m, _) = try await make()
        await m.start()
        let cat = try XCTUnwrap(m.catalog)
        // Each says WHICH sort of not-a-setting it is, so the screen can explain it in its own words rather than
        // under one apology about the hub not understanding it.
        XCTAssertEqual(cat.availability(cat.defs.first { $0.key == "arrange" }!), .notASliceSetting(kind: "transform"))
        XCTAssertEqual(cat.availability(cat.defs.first { $0.key == "datadir" }!), .notASliceSetting(kind: "commandline"))
        XCTAssertEqual(cat.availability(cat.defs.first { $0.key == "bbl_use_printhost" }!),
                       .notASliceSetting(kind: "bookkeeping"), "upstream refuses it on the command line")
        guard case .viewOnly = cat.availability(cat.defs.first { $0.key == "wall_infill_order" }!) else { return XCTFail("a setting this Orca does not define") }
    }

    func testTheCountsTheScreenStatesAddUpToEverySetting() async throws {
        let (m, _) = try await make()
        await m.start()
        let cat = try XCTUnwrap(m.catalog)
        let c = cat.availabilityCounts()
        XCTAssertEqual(c.editable + c.viewOnly + c.notASliceSetting + c.other, cat.total)
        XCTAssertEqual(c.other, 0, "with the hub fully able, nothing is left unexplained")
        XCTAssertGreaterThan(c.editable, c.notASliceSetting)
    }

    /// A hub that cannot ask Orca what it uses for a setting its presets are silent about can still CHANGE
    /// that setting, as long as the schema says which preset file holds it -- that is all the runner needs to
    /// write it. What is lost without the check run is the "was" value to compare against, not the edit.
    ///
    /// `scope` reaches the app only because this hub's own schema carries it, so a hub that offers one is a
    /// hub whose runner knows what to do with it; the two shipped together.
    func testAHubThatCannotYetAskOrcaCanStillChangeASettingItKnowsThePresetFileFor() async throws {
        let (m, _) = try await make(.noDefaults)
        await m.start()
        XCTAssertEqual(m.stage, .setup)
        let cat = try XCTUnwrap(m.catalog)
        let seam = try XCTUnwrap(cat.defs.first { $0.key == "seam_position" })
        XCTAssertEqual(seam.scope, "process", "the schema says which file holds it")
        XCTAssertEqual(cat.availability(seam), .editable)
        XCTAssertNil(cat.baseValue(seam), "with no check run there is no value to show, and none is invented")
        XCTAssertEqual(cat.availability(cat.defs.first { $0.key == "layer_height" }!), .editable)
        // A setting with NO scope is still not offered: there would be nowhere to write it.
        XCTAssertEqual(cat.availability(SettingDef(key: "nowhere", type: "coBool")), .notInPreset)
    }

    func testWhenOrcaFailedTheCheckRunTheHubsWordsReachTheSettingsScreen() async throws {
        let (m, _) = try await make(.defaultsFail)
        await m.start()
        let cat = try XCTUnwrap(m.catalog)
        let why = "OrcaSlicer failed with exit code 232 and printed no explanation."
        // A setting whose preset file IS known stays changeable: the failed check run costs the "was" value,
        // not the edit. The hub's words still reach the screen through the banner, which is what this is for.
        XCTAssertEqual(cat.availability(cat.defs.first { $0.key == "seam_position" }!), .editable)
        // One with no scope has nowhere to be written, so the hub's own words are shown on the row instead.
        XCTAssertEqual(cat.availability(SettingDef(key: "nowhere", type: "coBool")), .defaultsUnavailable(why))
        XCTAssertEqual(m.preset?.defaultsError, why)
    }

    // MARK: Slicing

    func testSlicingAsThePresetIsReturnsTheNumbersAndNoPlan() async throws {
        let (m, hub) = try await make()
        await m.start()
        await m.slice(); await settle(m)
        XCTAssertEqual(m.stage, .done)
        let r = try XCTUnwrap(m.job?.result)
        XCTAssertEqual(r.predictedTimeS, MockSlicer.baseSeconds)
        XCTAssertEqual(r.layerCount, 250)
        XCTAssertNil(m.plan, "nothing changed, so there is nothing to compare")
        let calls = await hub.sliceCalls
        XCTAssertEqual(calls.count, 1)
        XCTAssertEqual(calls[0].modelPath, "/Users/alex/Desktop/benchy.3mf", "the hub is handed the path on the Mac, nothing is uploaded")
        XCTAssertEqual(calls[0].printerId, "u1")
        XCTAssertEqual(calls[0].machine, "Snapmaker U1 (0.4 nozzle)")
        XCTAssertEqual(calls[0].vendor, "Snapmaker")
    }

    /// The customer's changes reach the hub as `overrides` under Orca's own key names, and what they did comes back.
    func testChangedSettingsAreSentAndTheCardSaysWhatTheyDid() async throws {
        let (m, hub) = try await make()
        await m.start()
        m.setOverride("layer_height", to: .one("0.12"))
        m.setOverride("sparse_infill_density", to: .one("25%"))
        XCTAssertEqual(m.overrides.count, 2)
        await m.slice(); await settle(m)
        XCTAssertEqual(m.stage, .done)
        let calls = await hub.sliceCalls
        XCTAssertEqual(calls[0].overrides, ["layer_height": .one("0.12"), "sparse_infill_density": .one("25%")])
        let plan = try XCTUnwrap(m.plan, "changed settings get a plan card")
        XCTAssertEqual(plan.changes.map(\.key), ["layer_height", "sparse_infill_density"])
        XCTAssertEqual(plan.changes.first?.label, "Layer height")
        XCTAssertEqual(plan.changes.first?.old, .one("0.20"))
        XCTAssertEqual(plan.time.delta, 1200)
        XCTAssertEqual(m.job?.result?.overrideEffects["layer_height"]?.applied, true)
    }

    func testSettingAChangeBackToThePresetSendsNothing() async throws {
        let (m, hub) = try await make()
        await m.start()
        m.setOverride("wall_loops", to: .one("5"))
        m.setOverride("wall_loops", to: .one("3"))          // the preset's own value
        await m.slice(); await settle(m)
        let calls = await hub.sliceCalls
        XCTAssertTrue(calls[0].overrides.isEmpty)
    }

    func testTheHubRefusingARequestStaysOnSetupWithItsWordsAndTheListOfRefusedChanges() async throws {
        let (m, _) = try await make(.refuseSlice)
        await m.start()
        m.setOverride("wall_loops", to: .one("5"))
        await m.slice()
        XCTAssertEqual(m.stage, .setup)
        let p = try XCTUnwrap(m.problem)
        XCTAssertTrue(p.contains("Some requested changes were refused."), p)
        XCTAssertTrue(p.contains("Wall loops is locked"), p)
        XCTAssertEqual(m.overrides.count, 1, "nothing the customer set was lost")
    }

    /// The hub's printer-limits check refuses a layer height of 0 at the tap, before Orca runs (a 422 with `limit_issues`).
    /// That is a FAILED SLICE naming its setting (docs/ACTIONS.md user.prep.failed-slice-names-setting): the failed card, with
    /// the hub's words and "Open that setting" on layer_height, never a bare problem line. REVERT the catch in
    /// `SliceFlowModel.slice()` and the stage stays .setup with only `problem` set, and this fails.
    func testAPrinterLimitRefusalIsAFailedSliceThatNamesTheSetting() async throws {
        let (m, hub) = try await make(.refuseAtLimit)
        await m.start()
        m.setOverride("layer_height", to: .one("0"))
        await m.slice()
        guard case .failed(let e) = m.stage else { return XCTFail("a refusal at the printer's limit is a failed slice: \(m.stage)") }
        XCTAssertNil(m.problem, "not a bare problem line as well")
        XCTAssertEqual(e.kind, SliceFailureDetail.printerLimit)
        XCTAssertTrue(e.namesASetting)
        XCTAssertTrue(e.message.contains("no less than 0.08 mm"), e.message)
        XCTAssertTrue(e.message.contains("Use 0.08 mm"), "the hub's fix is in the words: \(e.message)")
        XCTAssertEqual(e.recognised, "layer_height", "only the STOP names the setting, not the look")
        let schema = SlicerSchema(orcaTag: "", keys: ["layer_height": SettingDef(key: "layer_height", type: "coFloat", label: "Layer height")], renameMap: [:])
        XCTAssertEqual(SliceFailureView.settingNamed(in: e, schema: schema), "Layer height")
        XCTAssertNil(m.job, "nothing was sliced")
        let calls = await hub.sliceCalls
        XCTAssertEqual(calls.count, 1, "the hub was asked once")
        XCTAssertEqual(m.overrides.count, 1, "nothing the customer set was lost")
        // A refusal that names no setting stays a problem line (the refused-change 422 above).
        XCTAssertNil(SliceFailureDetail.refused(SlicerFailure(status: 422, reason: "Some requested changes were refused.", fix: "")))
    }

    // MARK: When Orca fails

    /// The runner's typed error, shown as it is. REVERT: make `finish` build its own sentence and the message differs.
    func testAFailedSliceShowsExactlyWhatTheHubSaidAndNothingElse() async throws {
        let (m, _) = try await make(.sliceFails)
        await m.start()
        await m.slice(); await settle(m)
        guard case .failed(let e) = m.stage else { return XCTFail("\(m.stage)") }
        XCTAssertEqual(e.kind, "conflict")
        XCTAssertEqual(e.message, "Orca found a slicing-result conflict on the plate (objects collide or overlap on the same G-code path). Orca's own message is attached.")
        XCTAssertEqual(e.recognised, "gcode path conflicts found")
        XCTAssertEqual(e.exitCode, 252)
        XCTAssertTrue(e.stderr.contains("object 1 and object 2"), "Orca's own output travels with it")
        XCTAssertNil(m.plan)
    }

    func testTheFailureNamesTheSettingOrcaRefused() {
        let schema = SlicerSchema(orcaTag: "", keys: ["layer_height": SettingDef(key: "layer_height", type: "coFloat", label: "Layer height")], renameMap: [:])
        let e = SliceFailureDetail(kind: "invalid_setting", message: "OrcaSlicer refused a setting value as invalid, so nothing was sliced.", exitCode: 238,
                                   recognised: "Param values in 3mf/config error: layer_height: invalid value -1.000000", stdout: "", stderr: "", log: "")
        XCTAssertEqual(SliceFailureView.settingNamed(in: e, schema: schema), "Layer height")
        var other = e; other.kind = "nonzero_exit"
        XCTAssertNil(SliceFailureView.settingNamed(in: other, schema: schema), "only when Orca itself named a setting")
        XCTAssertNil(SliceFailureView.settingNamed(in: e, schema: SlicerSchema(orcaTag: "", keys: [:], renameMap: [:])))
    }

    // MARK: When the hub goes quiet

    func testAHubThatForgotTheJobSaysSoAndOffersAnotherGo() async throws {
        let (m, _) = try await make(.forgetsJob)
        await m.start()
        await m.slice(); await settle(m)
        guard case .lost(let why) = m.stage else { return XCTFail("\(m.stage)") }
        XCTAssertTrue(why.contains("no longer has this slice"), why)
        m.again()
        XCTAssertEqual(m.stage, .setup)
    }

    func testALostConnectionGivesUpAfterSeveralMissesAndNeverPollsForever() async throws {
        let (m, _) = try await make(.dropsConnection, maxMisses: 3)
        await m.start()
        await m.slice(); await settle(m)
        guard case .lost(let why) = m.stage else { return XCTFail("\(m.stage)") }
        XCTAssertTrue(why.contains("Lost touch with the hub"), why)
    }

    func testAGoingBackKeepsEverythingTheCustomerSet() async throws {
        let (m, _) = try await make()
        await m.start()
        await m.choose(process: "0.12 Fine @Snapmaker U1 (0.4 nozzle)")
        m.setOverride("wall_loops", to: .one("5"))
        await m.slice(); await settle(m)
        m.again()
        XCTAssertEqual(m.stage, .setup)
        XCTAssertEqual(m.process, "0.12 Fine @Snapmaker U1 (0.4 nozzle)")
        XCTAssertEqual(m.overrides.value(for: "wall_loops"), .one("5"))
        XCTAssertNil(m.job); XCTAssertNil(m.plan)
    }

    // MARK: The queue

    /// The result goes into the queue by the path the hub reported, for the printer it was sliced for: the queue route
    /// reads that path on the Mac. REVERT: pass `adaptJob` or drop `preparedFor` and the mock (like the hub) refuses.
    func testAddingToTheQueueSendsTheSlicedFilesPathAndThePrinterItWasMadeFor() async throws {
        var told = 0
        let (m, hub) = try await make(queued: { told += 1 })
        await m.start()
        await m.slice(); await settle(m)
        await m.addToQueue()
        XCTAssertEqual(m.queueAdd, .added)
        XCTAssertEqual(told, 1, "the Queue tab is told to look again")
        let q = try await hub.queue()
        let entry = try XCTUnwrap(q.entries.last)
        XCTAssertEqual(entry.name, "benchy")
        XCTAssertEqual(entry.targetPrinter, "u1")
        XCTAssertEqual(entry.preparedFor?.printerId, "u1")
        XCTAssertNil(entry.adaptJob)
    }

    func testAQueueThatRefusesIsSaidInTheHubsWords() async throws {
        let hub = MockHub(ticking: false, queueUnavailable: false)
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: "/a.stl", name: "a.stl", hubProvider: { hub }, printersProvider: { printers }, preferredPrinter: "u1",
                               pollInterval: 0, pause: { _ in })
        await m.start()
        await m.slice(); await m.waitUntilSettled()
        await hub.setQueueAvailable(false)
        await m.addToQueue()
        guard case .failed(let why) = m.queueAdd else { return XCTFail("\(m.queueAdd)") }
        XCTAssertFalse(why.isEmpty)
        XCTAssertEqual(m.stage, .done, "the slice itself is not lost")
    }

    // MARK: Words

    func testResultNumbersReadAsAPersonWouldSayThem() {
        XCTAssertEqual(SliceResultText.time(11_520), "3h 12m")
        XCTAssertEqual(SliceResultText.time(nil), "Unknown", "no estimate is unknown, never zero")
        XCTAssertEqual(SliceResultText.grams(28.44), "28.4 g")
        XCTAssertEqual(SliceResultText.metres(9520), "9.5 m")
        XCTAssertEqual(SliceResultText.height(50), "50 mm")
        XCTAssertNil(SliceResultText.cost(0))
        XCTAssertEqual(SliceResultText.signedTime(600), "+10m")
        XCTAssertEqual(SliceResultText.signedTime(-3_600), "-1h 0m")
        XCTAssertNil(SliceResultText.signedTime(0))
        XCTAssertEqual(SliceResultText.signedGrams(-2.1), "-2.1 g")
        XCTAssertNil(SliceResultText.signedGrams(0.01), "a change too small to matter is not reported as one")
    }

    func testAChangeOrcaDidNotTakeIsSaidInASentence() {
        let job = try! SlicerWire.job(from: Data(#"{"job_id":"x","state":"done","result":{"ok":true,"override_effects":{"wall_loops":{"requested":"9","resolved":"3","applied":false}}}}"#.utf8))
        let lines = SliceResultView.warningLines(job: job, label: { $0 == "wall_loops" ? "Wall loops" : $0 })
        XCTAssertEqual(lines, ["Orca did not use your change to Wall loops: you asked for 9 and it used 3."])
    }

    func testAMultiPlateFileSaysWhichPlateGoesToTheQueue() {
        let job = try! SlicerWire.job(from: Data(#"{"job_id":"x","state":"done","result":{"ok":true,"plate_count":3,"gcode_path":"/x/plate_1.gcode"}}"#.utf8))
        XCTAssertEqual(SliceResultView.warningLines(job: job, label: { $0 }),
                       ["This file has 3 plates. Orca sliced all of them, and the first plate is what goes to the queue."])
        let one = try! SlicerWire.job(from: Data(#"{"job_id":"x","state":"done","result":{"ok":true,"plate_count":1}}"#.utf8))
        XCTAssertTrue(SliceResultView.warningLines(job: one, label: { $0 }).isEmpty, "an ordinary file gets no such line")
    }

    func testDefaultsPreferTheCommonChoiceButNeverPickSomethingOrcaCouldNotConfirm() {
        func e(_ n: String, _ c: SlicerPresetEntry.Compatibility = .yes, v: String = "") -> SlicerPresetEntry {
            SlicerPresetEntry(name: n, vendor: "V", compatibility: c, variant: v)
        }
        XCTAssertEqual(SliceFlowModel.defaultProcess([e("0.12 Fine"), e("0.20mm Standard"), e("0.28 Draft")]), "0.20mm Standard")
        XCTAssertEqual(SliceFlowModel.defaultProcess([e("0.20mm Standard", .unverified), e("0.12 Fine")]), "0.12 Fine", "an unconfirmed one is not the default")
        XCTAssertEqual(SliceFlowModel.defaultProcess([e("0.20mm Standard", .unverified)]), "0.20mm Standard", "but if it is all there is, it is offered")
        XCTAssertEqual(SliceFlowModel.defaultProcess([e("0.20 Standard @X (0.6 nozzle)"), e("0.20 Standard @X (0.4 nozzle)")], machine: "X (0.4 nozzle)"),
                       "0.20 Standard @X (0.4 nozzle)", "the profile made for the chosen nozzle, even when another is listed first")
        XCTAssertEqual(SliceFlowModel.defaultProcess([e("0.20 Standard @X (0.6 nozzle)")], machine: "X (0.4 nozzle)"), "0.20 Standard @X (0.6 nozzle)",
                       "and if none was made for it, something is still offered rather than nothing")
        XCTAssertEqual(SliceFlowModel.defaultFilament([e("Generic PETG"), e("Generic PLA")]), "Generic PLA")
        XCTAssertEqual(SliceFlowModel.defaultMachine([e("U1 0.6", v: "0.6"), e("U1 0.4", v: "0.4")]), "U1 0.4")
        XCTAssertNil(SliceFlowModel.defaultMachine([]))
    }

    // MARK: Asking the assistant

    private func ask(changes: [[String: Any]] = [], held: [[String: Any]] = [], started: Bool = true,
                     presets: [String: String] = [:]) -> Data {
        let o: [String: Any] = ["started": started, "message": "Tried \(changes.count) change(s).", "changes": changes,
                                "ai": ["refused": NSNull(), "refused_edits": [Any](), "needs_confirmation": held, "presets": presets]]
        return try! JSONSerialization.data(withJSONObject: o)
    }
    private func change(_ key: String, _ label: String, from: Any?, to: String) -> [String: Any] {
        ["key": key, "label": label, "from": from ?? NSNull(), "to": to, "unit": "", "why": "a reason people can read",
         "sentence": "\(label): \(from.map { "\($0)" } ?? "not set") to \(to). a reason people can read"]
    }
    private let script = "G28\nM300 S440 P200\n"
    private func heldScript(value: String? = nil) -> [String: Any] {
        let v = value ?? script
        return ["key": "machine_start_gcode", "label": "Start G-code", "from": "G28\n", "to": v, "why": "beep when it begins",
                "sentence": "Start G-code: 1 line(s) added, 0 removed. beep when it begins",
                "diff": ["added": ["M300 S440 P200"], "removed": [String]()],
                "gate": ["kind": "printer_commands", "reason": "This is a safety check, not a limit: this is a script of commands your printer runs."],
                "edit": ["key": "machine_start_gcode", "value": v, "why": "beep when it begins"],
                "confirm": ["key": "machine_start_gcode", "value": v]]
    }

    /// REVERT: stop `adopt` putting the assistant's values into `overrides` and "only what I changed" stays empty while the
    /// slice used them: the settings screen and the slice disagree.
    func testWhatTheAssistantChangesLandsInOnlyWhatIChangedAndTheSliceStarts() async throws {
        let (m, hub) = try await make()
        await m.start()
        await m.ask("make it stronger")
        XCTAssertEqual(m.overrides.value(for: "wall_loops"), .one("4"))
        XCTAssertEqual(m.askOutcome?.applied.map(\.key), ["wall_loops"])
        XCTAssertEqual(m.stage, .slicing)
        let call = await hub.askCalls.first
        XCTAssertEqual(call?.askText, "make it stronger")
        await settle(m)
        XCTAssertEqual(m.stage, .done)
    }

    /// THE HARD RULE: nothing vanishes silently. REVERT: drop `held` from the outcome and the change is neither applied nor on screen.
    func testAHeldChangeIsOnScreenAsNotAppliedAndIsNotInTheSettings() async throws {
        let (m, hub) = try await make()
        await hub.scriptAsk([ask(changes: [], held: [heldScript()], started: false)])
        await m.start()
        await m.ask("beep at the start")
        XCTAssertEqual(m.askOutcome?.held.map(\.key), ["machine_start_gcode"])
        XCTAssertNil(m.overrides.value(for: "machine_start_gcode"), "held means not applied")
        XCTAssertEqual(m.stage, .setup, "nothing was sliced")
        XCTAssertEqual(m.askOutcome?.held.first?.diff?.added, ["M300 S440 P200"])
    }

    /// THE YES IS THE EXACT VALUE. The mock refuses, as the hub does, a proposal whose pair was not sent back unchanged.
    /// REVERT: build the `confirmed` pair from the key and a re-typed value in `apply(held:)` and the mock answers 422.
    func testApplyingAHeldChangeSendsTheHubsOwnConfirmationBack() async throws {
        let (m, hub) = try await make()
        await hub.scriptAsk([ask(changes: [], held: [heldScript()], started: false)])
        await m.start()
        await m.ask("beep at the start")
        let h = try XCTUnwrap(m.askOutcome?.held.first)
        await m.apply(held: h)
        XCTAssertNil(m.askProblem)
        let sent = await hub.sliceCalls.last
        XCTAssertEqual(sent?.confirmed, [h.confirm])
        XCTAssertEqual(sent?.proposals.first?.value, script)
        XCTAssertEqual(m.overrides.value(for: "machine_start_gcode"), .one(script), "now in only what I changed")
        XCTAssertEqual(m.askOutcome?.held.count, 0)
        XCTAssertEqual(m.askOutcome?.applied.map(\.key), ["machine_start_gcode"])
        XCTAssertEqual(m.stage, .slicing)
        await settle(m)
    }

    func testLeavingAHeldChangeOutKeepsItOnScreenAsLeftOut() async throws {
        let (m, hub) = try await make()
        await hub.scriptAsk([ask(held: [heldScript()], started: false)])
        await m.start()
        await m.ask("beep")
        m.leaveOut(held: try XCTUnwrap(m.askOutcome?.held.first))
        XCTAssertEqual(m.askOutcome?.held.count, 0)
        XCTAssertEqual(m.askOutcome?.leftOut.count, 1, "declined, and still said")
        XCTAssertNil(m.overrides.value(for: "machine_start_gcode"))
    }

    /// The hub decided the order (most important first). REVERT: sort `applied` by label or key and this fails.
    func testTheChangeListKeepsTheHubsOrder() async throws {
        let (m, hub) = try await make()
        await hub.scriptAsk([ask(changes: [change("wall_loops", "Wall loops", from: 2, to: "4"),
                                           change("layer_height", "Layer height", from: 0.2, to: "0.16"),
                                           change("brim_width", "Brim width", from: nil, to: "5")])])
        await m.start()
        await m.ask("stronger")
        XCTAssertEqual(m.askOutcome?.applied.map(\.key), ["wall_loops", "layer_height", "brim_width"])
        await settle(m)
    }

    /// UNDO puts back exactly what was there: the customer's own earlier change, or nothing. REVERT: use `reset` for
    /// every key and the customer's own 5 walls is lost.
    func testUndoPutsBackTheCustomersOwnValueAndNotJustTheDefault() async throws {
        let (m, hub) = try await make()
        await hub.scriptAsk([ask(changes: [change("wall_loops", "Wall loops", from: 5, to: "4"),
                                           change("brim_width", "Brim width", from: nil, to: "5")])])
        await m.start()
        m.setOverride("wall_loops", to: .one("5"))   // the mock preset holds 3, so 5 is a real change of his
        await m.ask("stronger")
        await settle(m)
        XCTAssertEqual(m.overrides.value(for: "wall_loops"), .one("4"))
        await m.undoAsk()
        XCTAssertEqual(m.overrides.value(for: "wall_loops"), .one("5"), "the customer's own change survives the undo")
        XCTAssertNil(m.overrides.value(for: "brim_width"))
        XCTAssertNil(m.askOutcome)
        XCTAssertNotNil(m.askNote)
    }

    /// A PRESET SWITCH DROPS THE CUSTOMER'S OWN OVERRIDES that equal, or have no place in, the new preset, and the assistant
    /// caused that switch, so undo must give them back. His 0.12 layer height equals the 0.12 Fine preset's own value, so
    /// switching to it drops his override; the assistant then sets 0.10. Undo has to return the 0.20 preset AND his 0.12.
    /// REVERT: drop `overridesBeforePresets` (or restore the overrides before the presets) and his 0.12 is lost, silently.
    func testUndoAfterAPresetSwitchGivesBackTheCustomersOwnOverrideThatTheSwitchDropped() async throws {
        let (m, hub) = try await make()
        let fine = "0.12 Fine @Snapmaker U1 (0.4 nozzle)"
        await hub.scriptAsk([ask(changes: [change("layer_height", "Layer height", from: "0.12", to: "0.10")], presets: ["process": fine])])
        await m.start()
        let standard = m.process
        m.setOverride("layer_height", to: .one("0.12"))        // his own; the 0.20 preset holds 0.20, so it is a real change
        XCTAssertEqual(m.overrides.value(for: "layer_height"), .one("0.12"))
        await m.ask("make it finer")
        XCTAssertEqual(m.process, fine, "the assistant switched the print profile")
        XCTAssertEqual(m.overrides.value(for: "layer_height"), .one("0.10"))
        await settle(m)
        await m.undoAsk()
        XCTAssertEqual(m.process, standard, "the profile is back")
        XCTAssertEqual(m.overrides.value(for: "layer_height"), .one("0.12"), "and so is the value he set himself")
        XCTAssertNil(m.askOutcome)
    }
}
