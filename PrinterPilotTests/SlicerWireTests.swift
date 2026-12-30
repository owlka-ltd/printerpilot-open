import XCTest
@testable import PrinterPilot

/// The slicer's wire shapes (`/v1/slicer/*`), the client calls that carry them, and what each failure says.
/// Every sample is the JSON the real hub writes (`Schema.to_dict`, `presets_for`, `Job.to_dict`, `build_plan_card`,
/// `slicer_preset`), not a Swift shortcut.
final class SlicerWireTests: XCTestCase {
    private func data(_ s: String) -> Data { Data(s.utf8) }

    // MARK: Names survive

    /// THE BUG THIS CLASS EXISTS FOR. `HubCoding` converts snake_case to camelCase, dictionary keys included, so a
    /// setting called `sparse_infill_density` would arrive as `sparseInfillDensity` and every lookup by Orca's own name
    /// would silently miss. REVERT: decode these with `HubCoding.decode` and this test fails.
    func testSettingNamesKeepTheirSpellingInEveryDictionary() throws {
        let schema = try SlicerWire.schema(from: data(#"{"orca_tag":"v2.4.2","keys":{"sparse_infill_density":{"type":"coPercent","editable":true}}}"#))
        XCTAssertNotNil(schema.keys["sparse_infill_density"])
        XCTAssertNil(schema.keys["sparseInfillDensity"])

        let values = try SlicerWire.presetValues(from: data(#"{"machine":{"name":"M"},"process":{"name":"P"},"filament":[{"name":"F"}],"values":{"outer_wall_speed":"60"},"source":{"outer_wall_speed":"process"}}"#))
        XCTAssertEqual(values.values["outer_wall_speed"], .one("60"))
        XCTAssertEqual(values.source["outer_wall_speed"], "process")

        let job = try SlicerWire.job(from: data(#"{"job_id":"j","state":"done","request":{"overrides":{"wall_loops":"4"}},"result":{"ok":true,"override_effects":{"wall_loops":{"requested":"4","resolved":"4","applied":true}}}}"#))
        XCTAssertEqual(job.overrides["wall_loops"], .one("4"))
        XCTAssertEqual(job.result?.overrideEffects["wall_loops"]?.applied, true)
    }

    func testSettingValuesAreAStringOrAListOfStrings() {
        XCTAssertEqual(SettingValue(json: "0.2"), .one("0.2"))
        XCTAssertEqual(SettingValue(json: ["220", "225"]), .many(["220", "225"]))
        XCTAssertEqual(SettingValue(json: NSNumber(value: 0.2)), .one("0.2"))
        XCTAssertEqual(SettingValue(json: NSNumber(value: 4)), .one("4"))
        XCTAssertEqual(SettingValue(json: NSNumber(value: true)), .one("1"), "a JSON boolean is how Orca writes on")
        XCTAssertEqual(SettingValue(json: [220, 225]), .many(["220", "225"]))
        XCTAssertNil(SettingValue(json: NSNull()))
        // A list of lists keeps its text rather than losing the setting.
        if case .one(let s)? = SettingValue(json: [["1", "2"], ["3"]]) { XCTAssertTrue(s.contains("1")) } else { XCTFail("nested list dropped") }
    }

    // MARK: Schema

    func testSchemaFieldsCarryTheMeaningOfASetting() throws {
        let json = """
        {"orca_tag":"v2.4.2","rename_map":{"a":"b"},"keys":{
         "layer_height":{"key":"layer_height","type":"coFloat","label":"Layer height","tooltip":"Slicing height.","category":"Quality","level":"simple","min":0,"sidetext":"mm","confidence":"medium","editable":true},
         "sparse_infill_pattern":{"type":"coEnum","label":"Pattern","enum_values":["grid","gyroid"],"enum_labels":["Grid","Gyroid"],"editable":true,"level":"advanced"},
         "bridge_line_width":{"type":"coFloatOrPercent","sidetext":"mm or %","min":0,"max":100,"max_literal":10,"editable":true},
         "bbl_use_printhost":{"type":"coBool","editable":false,"reasons":["no label"]},
         "ro":{"type":"coString","editable":true,"readonly":true}}}
        """
        let s = try SlicerWire.schema(from: data(json))
        XCTAssertEqual(s.orcaTag, "v2.4.2")
        XCTAssertEqual(s.renameMap, ["a": "b"])
        let h = s.keys["layer_height"]!
        XCTAssertEqual([h.title, h.category, h.units], ["Layer height", "Quality", "mm"])
        XCTAssertEqual(h.kind, .float); XCTAssertEqual(h.level, .simple); XCTAssertEqual(h.min, 0); XCTAssertNil(h.max)
        let e = s.keys["sparse_infill_pattern"]!
        XCTAssertEqual(e.kind, .choice); XCTAssertEqual(e.choiceLabel(for: "gyroid"), "Gyroid")
        XCTAssertEqual(e.choiceLabel(for: "mystery"), "mystery", "an option Orca no longer lists shows as it is")
        let b = s.keys["bridge_line_width"]!
        XCTAssertEqual(b.kind, .floatOrPercent); XCTAssertEqual(b.maxLiteral, 10)
        let low = s.keys["bbl_use_printhost"]!
        XCTAssertFalse(low.confident, "the hub is not sure of it")
        XCTAssertTrue(low.editable, "but its doubt is not Orca's own read-only flag: the customer may change it, with a note")
        XCTAssertEqual(low.reasons, ["no label"])
        XCTAssertEqual(low.title, "Bbl use printhost", "no label: the key, made readable")
        XCTAssertFalse(s.keys["ro"]!.editable, "Orca's own readonly flag wins over the hub's editable")
    }

    func testConfidentIsReadFromItsOwnFieldAndFallsBackToEditableForAnOlderHub() throws {
        let s = try SlicerWire.schema(from: data("""
        {"orca_tag":"v2.4.2","keys":{
         "unlabelled":{"type":"coBool","editable":true,"confident":false,"reasons":["no label"]},
         "sure":{"type":"coBool","editable":true,"confident":true},
         "old_hub_unsure":{"type":"coBool","editable":false,"reasons":["no label"]},
         "old_hub_sure":{"type":"coBool","editable":true}}}
        """))
        XCTAssertFalse(s.keys["unlabelled"]!.confident, "editable by hand, still kept from the AI helper")
        XCTAssertTrue(s.keys["unlabelled"]!.editable)
        XCTAssertTrue(s.keys["sure"]!.confident)
        XCTAssertFalse(s.keys["old_hub_unsure"]!.confident, "an older hub's editable was its confidence")
        XCTAssertTrue(s.keys["old_hub_sure"]!.confident)
        XCTAssertFalse(s.keys["unlabelled"]!.showsDoubtNote, "a missing label alone is not worth a warning")
        XCTAssertTrue(SettingDef(key: "k", type: "coBool", confident: false, reasons: ["no label", "enum with no readable values"]).showsDoubtNote)
        XCTAssertTrue(SettingDef(key: "k", type: "coBool", confident: false, reasons: ["enum with no readable values"]).showsDoubtNote)
        XCTAssertFalse(s.keys["sure"]!.showsDoubtNote)
    }

    func testAnEmptyOrWrongSchemaIsAnErrorNotAnEmptyList() {
        XCTAssertThrowsError(try SlicerWire.schema(from: data("[]")))
        XCTAssertThrowsError(try SlicerWire.schema(from: data(#"{"orca_tag":"x"}"#)), "no keys: not 'zero settings'")
    }

    // MARK: Presets

    func testPresetsKeepWhatOrcaCouldNotConfirm() throws {
        let p = try SlicerWire.presets(from: data("""
        {"printer":"u1","matched_models":[{"vendor":"Snapmaker","model":"Snapmaker U1"}],
         "machine":[{"name":"U1 0.4","vendor":"Snapmaker","printer_variant":"0.4","nozzle_diameter":["0.4"]}],
         "process":[{"name":"0.20 Std","vendor":"Snapmaker","compatible":"yes"},{"name":"0.28 Draft","vendor":"Snapmaker","compatible":"unverified"}],
         "filament":[{"name":"PLA","vendor":"Orca","compatible":"yes"}]}
        """))
        XCTAssertFalse(p.hasNoProfiles)
        XCTAssertEqual(p.machine.first?.variant, "0.4")
        XCTAssertEqual(p.machine.first?.compatibility, .yes, "a machine carries no `compatible`; it is not 'unverified'")
        XCTAssertEqual(p.process.map(\.compatibility), [.yes, .unverified])
    }

    func testNoMatchedModelsMeansNoProfilesForThisPrinter() throws {
        let p = try SlicerWire.presets(from: data(#"{"printer":"x","matched_models":[],"machine":[],"process":[],"filament":[]}"#))
        XCTAssertTrue(p.hasNoProfiles)
    }

    // MARK: What Orca uses for settings the presets are silent about

    func testDefaultsAndUnrecognisedSettingsArriveWithTheirNamesIntact() throws {
        let v = try SlicerWire.presetValues(from: data("""
        {"machine":{"name":"M"},"process":{"name":"P"},"filament":[{"name":"F"}],"values":{"wall_loops":"3"},
         "source":{"wall_loops":"process","enable_support":"process","filament_flow_ratio":"filament"},
         "defaults":{"enable_support":"0","filament_flow_ratio":["0.98"]},"unrecognised":["wall_infill_order"]}
        """))
        XCTAssertEqual(v.defaults?["enable_support"], .one("0"))
        XCTAssertEqual(v.defaults?["filament_flow_ratio"], .many(["0.98"]))
        XCTAssertEqual(v.unrecognised, ["wall_infill_order"])
        XCTAssertEqual(v.base("wall_loops"), .one("3")); XCTAssertEqual(v.base("enable_support"), .one("0"))
        XCTAssertNil(v.base("arrange")); XCTAssertNil(v.defaultsError)
    }

    func testAHubThatCouldNotAskOrcaSaysWhyAndHasNoDefaultsAtAll() throws {
        let v = try SlicerWire.presetValues(from: data(#"{"machine":{"name":"M"},"process":{"name":"P"},"filament":[{"name":"F"}],"values":{},"source":{},"defaults_error":"OrcaSlicer failed with exit code 232."}"#))
        XCTAssertNil(v.defaults, "nil, not empty: empty would claim there is nothing to change")
        XCTAssertEqual(v.defaultsError, "OrcaSlicer failed with exit code 232.")
    }

    func testAnOlderHubThatSendsNoDefaultsKeyReadsAsNoDefaults() throws {
        let v = try SlicerWire.presetValues(from: data(#"{"machine":{"name":"M"},"process":{"name":"P"},"filament":[{"name":"F"}],"values":{},"source":{}}"#))
        XCTAssertNil(v.defaults); XCTAssertNil(v.defaultsError); XCTAssertTrue(v.unrecognised.isEmpty)
    }

    // MARK: Jobs

    func testARunningJobWithNoPercentHasNoPercent() throws {
        let j = try SlicerWire.job(from: data(#"{"job_id":"a","state":"running","phase":"baseline","progress":{"stage":"slicing","percent":null,"message":"","elapsed_s":3.5},"request":{"model":"cube.stl","machine":"M","process":"P","filament":["F"],"overrides":{}},"has_plan":false}"#))
        XCTAssertEqual(j.state, .running); XCTAssertNil(j.percent); XCTAssertEqual(j.phase, "baseline")
        XCTAssertFalse(j.isFinished); XCTAssertEqual(j.filament, ["F"])
    }

    /// The hub's own notes ride on the JOB (`job.warnings`: the brim it turned off, the plate it chose) and Orca's on the result;
    /// the Preview shows both, once each. REVERT: read only `result.warnings` and the brim note is missing.
    func testAllWarningsCarriesTheHubsNotesAndOrcasOnce() throws {
        let brim = "No brim: PrinterPilot turned off the preset's automatic brim, so there is nothing to trim."
        let j = try SlicerWire.job(from: data(#"{"job_id":"a","state":"done","warnings":["\#(brim)","Orca: thin wall"],"result":{"ok":true,"warnings":["Orca: thin wall"]}}"#))
        XCTAssertEqual(j.allWarnings, [brim, "Orca: thin wall"])
        let orcaOnly = try SlicerWire.job(from: data(#"{"job_id":"b","state":"done","result":{"ok":true,"warnings":["Orca: thin wall"]}}"#))
        XCTAssertEqual(orcaOnly.allWarnings, ["Orca: thin wall"])
    }

    func testAnUnknownJobStateIsFinishedSoNothingPollsForever() throws {
        let j = try SlicerWire.job(from: data(#"{"job_id":"a","state":"exploded"}"#))
        XCTAssertEqual(j.state, .unknown); XCTAssertTrue(j.isFinished); XCTAssertFalse(j.succeeded)
    }

    func testAFailedJobCarriesOrcasTypedErrorVerbatim() throws {
        let j = try SlicerWire.job(from: data("""
        {"job_id":"a","state":"failed","result":{"ok":false,"error":{"kind":"invalid_setting","message":"OrcaSlicer refused a setting value as invalid, so nothing was sliced.","exit_code":238,"recognised":"layer_height: invalid value -1.000000","stdout":"","stderr":"Param values in 3mf/config error: \\nlayer_height: invalid value -1.000000","log":"L"}}}
        """))
        let e = try XCTUnwrap(j.result?.error)
        XCTAssertEqual(e.kind, "invalid_setting"); XCTAssertEqual(e.exitCode, 238)
        XCTAssertEqual(e.recognised, "layer_height: invalid value -1.000000")
        XCTAssertTrue(e.stderr.contains("Param values")); XCTAssertTrue(e.hasRawOutput)
        XCTAssertFalse(j.succeeded)
    }

    func testADoneJobCarriesTheNumbers() throws {
        let j = try SlicerWire.job(from: data("""
        {"job_id":"a","state":"done","has_plan":true,"warnings":["w1"],"result":{"ok":true,"gcode_path":"/x/plate_1.gcode","predicted_time_s":11520,"filament_g":28.4,"filament_mm":9520.5,"layer_count":250,"object_height_mm":50,"plate_count":1,"warnings":[]}}
        """))
        let r = try XCTUnwrap(j.result)
        XCTAssertEqual(r.gcodePath, "/x/plate_1.gcode"); XCTAssertEqual(r.predictedTimeS, 11520)
        XCTAssertEqual(r.filamentG, 28.4); XCTAssertEqual(r.layerCount, 250); XCTAssertEqual(r.objectHeightMm, 50)
        XCTAssertTrue(j.succeeded); XCTAssertTrue(j.hasPlan); XCTAssertEqual(j.warnings, ["w1"])
    }

    func testAJobDoneWithAViolationStillCounts() throws {
        let j = try SlicerWire.job(from: data(#"{"job_id":"a","state":"done_with_violations","result":{"ok":true}}"#))
        XCTAssertEqual(j.state, .doneWithViolations); XCTAssertTrue(j.succeeded)
    }

    func testThePlanCardReadsDeltasChangesAndRisks() throws {
        let p = try SlicerWire.plan(from: data("""
        {"job_id":"a","plan":{"ok":true,"summary":"1 setting(s) changed.","changes":[{"key":"wall_loops","label":"Wall loops","old":"2","new":"4","why":null,"unexplained":true}],
         "not_applied":[{"key":"x","reason":"no effect"}],
         "deltas":{"time_s":{"before":100,"after":160,"delta":60},"grams":{"before":10,"after":12,"delta":2},"layers":{"before":5,"after":5,"delta":0}},
         "risks":{"baseline":{"flags":[]},"candidate":{"flags":[{"kind":"long_bridge","layer":12,"message":"A long bridge."}]}}}}
        """))
        XCTAssertEqual(p.changes.first?.old, .one("2")); XCTAssertEqual(p.changes.first?.new, .one("4"))
        XCTAssertEqual(p.time.delta, 60); XCTAssertEqual(p.grams.delta, 2)
        XCTAssertEqual(p.risks.map(\.message), ["A long bridge."]); XCTAssertEqual(p.notApplied, ["no effect"])
    }

    // MARK: What each status says

    /// The printer-limits 422 (`limits.py` via `slicer_slice`): the STOP issues' keys are kept, a LOOK is not.
    func testALimitRefusalKeepsTheKeysOfTheSettingsThatStoppedIt() {
        XCTAssertThrowsError(try SlicerWire.result(status: 422, data: data(MockSlicer.limitRefusal))) {
            let f = $0 as? SlicerFailure
            XCTAssertEqual(f?.limitKeys, ["layer_height"])
            XCTAssertTrue(f?.message.contains("no less than 0.08 mm") == true, f?.message ?? "")
        }
        XCTAssertThrowsError(try SlicerWire.result(status: 422, data: data(#"{"reason":"model_path is required.","fix":""}"#))) {
            XCTAssertEqual(($0 as? SlicerFailure)?.limitKeys, [])
        }
    }

    func testAMissingRouteIsNotFoundButTheHubsOwn404WordsAreKept() {
        // aiohttp's plain 404 (no reason) and the relay tunnel's wrapped "404: Not Found" both mean: no such route.
        XCTAssertThrowsError(try SlicerWire.result(status: 404, data: data("{}"))) { XCTAssertEqual($0 as? HubError, .notFound) }
        XCTAssertThrowsError(try SlicerWire.result(status: 404, data: data(#"{"reason":"404: Not Found","fix":""}"#))) { XCTAssertEqual($0 as? HubError, .notFound) }
        // "No schema has been generated" is a real answer from a hub that HAS the route.
        XCTAssertThrowsError(try SlicerWire.result(status: 404, data: data(#"{"reason":"No Orca settings schema has been generated on this hub yet.","fix":"Run the generator."}"#))) {
            let f = $0 as? SlicerFailure
            XCTAssertEqual(f?.status, 404)
            XCTAssertEqual(f?.message, "No Orca settings schema has been generated on this hub yet. Run the generator.")
        }
    }

    func testARefusedSliceListsEachRefusedChange() {
        let body = #"{"reason":"Some requested changes were refused.","fix":"Fix or remove them.","rejected":[{"key":"wall_loops","reason":"Wall loops is locked.","kind":"locked"}]}"#
        XCTAssertThrowsError(try SlicerWire.result(status: 422, data: data(body))) {
            let f = $0 as? SlicerFailure
            XCTAssertEqual(f?.rejected, [.init(key: "wall_loops", reason: "Wall loops is locked.")])
            XCTAssertEqual(f?.message, "Some requested changes were refused. Fix or remove them. Wall loops is locked.")
        }
    }

    func testTooLargeOverTheRelayKeepsTheHubsWords() {
        let body = #"{"reason":"That answer is too large to send to your phone from outside your home network.","fix":"Try again on the same Wi-Fi as your Mac."}"#
        XCTAssertThrowsError(try SlicerWire.result(status: 413, data: data(body))) {
            XCTAssertEqual(($0 as? SlicerFailure)?.status, 413)
            XCTAssertTrue(($0 as? SlicerFailure)?.message.contains("too large") == true)
        }
    }

    func testAnUnauthorisedSliceIsTheSameErrorAsEverywhereElse() {
        XCTAssertThrowsError(try SlicerWire.result(status: 401, data: data("{}"))) { XCTAssertEqual($0 as? HubError, .unauthorized) }
    }

    func testAFailureWithNoBodyStillSaysSomething() {
        XCTAssertThrowsError(try SlicerWire.result(status: 500, data: Data())) {
            XCTAssertEqual(($0 as? SlicerFailure)?.message, "The hub could not do that (error 500).")
        }
    }

    // MARK: The request

    func testTheSliceBodyCarriesOverridesUnderTheirOwnNames() throws {
        let req = SliceRequest(modelPath: "/Users/alex/a.stl", printerId: "u1", vendor: "Snapmaker", machine: "M", process: "P",
                               filament: "F", overrides: ["wall_loops": .one("4"), "nozzle_temperature": .many(["215", "215"])])
        let o = StubURLProtocol.json(try req.body())
        XCTAssertEqual(o["model_path"] as? String, "/Users/alex/a.stl")
        XCTAssertEqual(o["printer"] as? String, "u1"); XCTAssertEqual(o["vendor"] as? String, "Snapmaker")
        let ov = o["overrides"] as? [String: Any]
        XCTAssertEqual(ov?["wall_loops"] as? String, "4")
        XCTAssertEqual(ov?["nozzle_temperature"] as? [String], ["215", "215"])
        XCTAssertNil(o["wallLoops"])
    }

    func testNoChangesMeansNoOverridesKeyAndNoVendorMeansNone() throws {
        let o = StubURLProtocol.json(try SliceRequest(modelPath: "/a.stl", printerId: "u1", vendor: nil, machine: "M", process: "P",
                                                      filament: "F", overrides: [:]).body())
        XCTAssertNil(o["overrides"]); XCTAssertNil(o["vendor"])
    }

    // MARK: The HTTP client

    private func http() -> HTTPHubClient {
        HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
    }

    /// A preset called "eSUN PLA+" must reach the hub as "eSUN PLA+". `URLComponents` leaves "+" alone and the hub reads
    /// it as a space, so the query is escaped by hand. REVERT: use `queryItems` and the plus disappears.
    func testPresetNamesWithPlusAmpersandAndAtSurviveTheQueryString() async throws {
        StubURLProtocol.reset()
        StubURLProtocol.handler = { _, _ in .init(200, #"{"machine":{"name":"M"},"process":{"name":"P"},"filament":[{"name":"F"}],"values":{},"source":{}}"#) }
        _ = try await http().slicerPresetValues(printerId: "u1", machine: "Snapmaker U1 (0.4 nozzle)", process: "0.20mm Standard @Snapmaker U1",
                                                 filament: "eSUN PLA+ & friends")
        let url = try XCTUnwrap(StubURLProtocol.seen.last?.request.url?.absoluteString)
        XCTAssertTrue(url.contains("filament=eSUN%20PLA%2B%20%26%20friends"), url)
        let comps = URLComponents(string: url)
        XCTAssertEqual(comps?.queryItems?.first { $0.name == "filament" }?.value, "eSUN PLA+ & friends", "the hub decodes it back")
        XCTAssertEqual(comps?.queryItems?.first { $0.name == "process" }?.value, "0.20mm Standard @Snapmaker U1")
        XCTAssertEqual(comps?.queryItems?.first { $0.name == "machine" }?.value, "Snapmaker U1 (0.4 nozzle)")
    }

    /// The same bug lived in every call that carries a name or a path, not only the slicer's: a folder called "C++ Models"
    /// reached the hub as "C   Models". It is fixed where the URL is built, so FILE BROWSING is covered too.
    /// REVERT: go back to `comps.queryItems = query` in `HTTPHubClient.url` and this fails.
    func testAFolderWithAPlusInItsNameSurvivesFileBrowsing() async throws {
        StubURLProtocol.reset()
        StubURLProtocol.handler = { _, _ in .init(200, #"{"path":"/Users/alex/C++ Models","name":"C++ Models","parent":null,"entries":[],"truncated":false}"#) }
        _ = try await http().listFolder(path: "/Users/alex/C++ Models & more")
        let url = try XCTUnwrap(StubURLProtocol.seen.last?.request.url?.absoluteString)
        XCTAssertTrue(url.contains("C%2B%2B"), url)
        XCTAssertFalse(url.contains("C++"), "a literal plus would be read as a space")
        XCTAssertEqual(URLComponents(string: url)?.queryItems?.first?.value, "/Users/alex/C++ Models & more")
        XCTAssertEqual(StubURLProtocol.seen.last?.request.url?.path, "/v1/files/list")
    }

    func testQueryEncodingKeepsSlashesReadableAndEscapesTheSeparators() {
        let q = HTTPHubClient.encodeQuery([URLQueryItem(name: "path", value: "/a/b c"), URLQueryItem(name: "k", value: "x=1&y=2#z;w")])
        XCTAssertEqual(q, "path=/a/b%20c&k=x%3D1%26y%3D2%23z%3Bw")
    }

    func testHTTPCallsHitTheRoutesTheHubServes() async throws {
        StubURLProtocol.reset()
        StubURLProtocol.handler = { r, _ in
            switch r.url?.path ?? "" {
            case "/v1/slicer/schema": return .init(200, #"{"orca_tag":"t","keys":{"a_b":{"type":"coBool","editable":true}}}"#)
            case "/v1/slicer/presets": return .init(200, #"{"matched_models":[],"machine":[],"process":[],"filament":[]}"#)
            case "/v1/slicer/slice": return .init(202, #"{"job_id":"j1","state":"queued"}"#)
            case "/v1/slicer/jobs/j1": return .init(200, #"{"job_id":"j1","state":"running"}"#)
            case "/v1/slicer/jobs/j1/plan": return .init(200, #"{"job_id":"j1","plan":{"summary":"s","changes":[]}}"#)
            default: return .init(404)
            }
        }
        let c = http()
        _ = try await c.slicerSchema(); _ = try await c.slicerPresets(printerId: "u1")
        let j = try await c.startSlice(SliceRequest(modelPath: "/a.stl", printerId: "u1", vendor: nil, machine: "M", process: "P", filament: "F", overrides: [:]))
        _ = try await c.sliceJob(id: j.id); _ = try await c.slicePlan(jobId: j.id)
        let seen = StubURLProtocol.seen.map { "\($0.request.httpMethod ?? "") \($0.request.url?.path ?? "")" }
        XCTAssertEqual(seen, ["GET /v1/slicer/schema", "GET /v1/slicer/presets", "POST /v1/slicer/slice",
                              "GET /v1/slicer/jobs/j1", "GET /v1/slicer/jobs/j1/plan"])
        XCTAssertEqual(StubURLProtocol.seen[1].request.url?.query, "printer=u1")
        XCTAssertEqual(StubURLProtocol.json(StubURLProtocol.seen[2].body)["model_path"] as? String, "/a.stl")
    }

    func testAHubWithoutTheSlicerIsNotFoundOnEveryCall() async {
        StubURLProtocol.reset()
        StubURLProtocol.handler = { _, _ in .init(404, "404: Not Found") }
        do { _ = try await http().slicerSchema(); XCTFail() } catch { XCTAssertEqual(error as? HubError, .notFound) }
    }
}

/// The same answers over the relay must give the same models and the same words, and the query must travel as a
/// dictionary (so the "+" problem cannot exist there).
final class SlicerRelayTests: XCTestCase {
    private var me = RelayIdentity()
    private var relay = FakeRelay()
    private var transport: RelayTransport!
    private var client: RelayHubClient!

    override func setUp() async throws {
        me = RelayIdentity()
        relay = FakeRelay()
        transport = RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: relay, config: .fast())
        await transport.start()
        let up = await transport.waitUntilConnected(timeout: 3)
        XCTAssertTrue(up)
        client = RelayHubClient(transport: transport)
        StubURLProtocol.reset()
    }

    override func tearDown() async throws { await transport.stop() }

    private func json(_ s: String) -> Any { try! JSONSerialization.jsonObject(with: Data(s.utf8), options: [.fragmentsAllowed]) }
    private func http() -> HTTPHubClient {
        HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
    }

    func testTheSchemaIsTheSameModelOverTheRelayAndOverHTTP() async throws {
        let body = #"{"orca_tag":"v2.4.2","keys":{"sparse_infill_density":{"type":"coPercent","label":"Sparse infill density","min":0,"max":100,"sidetext":"%","editable":true}}}"#
        relay.handler = { _, _, _, _ in (200, self.json(body)) }
        StubURLProtocol.handler = { _, _ in .init(200, body) }
        let a = try await client.slicerSchema()
        let b = try await http().slicerSchema()
        XCTAssertEqual(a, b)
        XCTAssertNotNil(a.keys["sparse_infill_density"], "names survive the relay's JSON round trip too")
        XCTAssertEqual(relay.requestsSeen.last?.path, "/v1/slicer/schema")
    }

    func testPresetValuesTravelAsAQueryDictionaryWithTheRawName() async throws {
        var q: [String: String] = [:]
        relay.handler = { _, _, query, _ in q = query; return (200, self.json(#"{"machine":{"name":"M"},"process":{"name":"P"},"filament":[{"name":"F"}],"values":{},"source":{}}"#)) }
        _ = try await client.slicerPresetValues(printerId: "u1", machine: "M", process: "P", filament: "eSUN PLA+")
        XCTAssertEqual(q["filament"], "eSUN PLA+")
        XCTAssertEqual(q["printer"], "u1")
    }

    func testASliceRequestIsJSONOverTheRelayWithOverridesIntact() async throws {
        var seen: Any = [String: Any]()
        relay.handler = { method, path, _, body in
            if method == "POST", path == "/v1/slicer/slice" { seen = body }
            return (202, self.json(#"{"job_id":"j9","state":"queued"}"#))
        }
        let j = try await client.startSlice(SliceRequest(modelPath: "/Users/alex/a.stl", printerId: "u1", vendor: nil, machine: "M",
                                                         process: "P", filament: "F", overrides: ["layer_height": .one("0.12")]))
        XCTAssertEqual(j.id, "j9")
        let o = seen as? [String: Any]
        XCTAssertEqual((o?["overrides"] as? [String: Any])?["layer_height"] as? String, "0.12")
        XCTAssertEqual(o?["model_path"] as? String, "/Users/alex/a.stl")
    }

    /// ALL SIX slicer methods must be implemented by the relay client, which is the one the customer's phone uses. A method
    /// the relay client lacks silently inherits the protocol's "not available" default (`HubError.notFound`). Each call
    /// here must reach the hub and decode; REVERT: delete any one relay method and its line fails with `.notFound`.
    func testEverySlicerMethodReachesTheHubOverTheRelay() async throws {
        relay.handler = { _, path, _, _ in
            switch path {
            case "/v1/slicer/schema": return (200, self.json(#"{"orca_tag":"t","keys":{"a_b":{"type":"coBool","editable":true}}}"#))
            case "/v1/slicer/presets": return (200, self.json(#"{"matched_models":[],"machine":[],"process":[],"filament":[]}"#))
            case "/v1/slicer/preset": return (200, self.json(#"{"machine":{"name":"M"},"process":{"name":"P"},"filament":[{"name":"F"}],"values":{},"source":{}}"#))
            case "/v1/slicer/slice": return (202, self.json(#"{"job_id":"j1","state":"queued"}"#))
            case "/v1/slicer/jobs/j1": return (200, self.json(#"{"job_id":"j1","state":"running"}"#))
            case "/v1/slicer/jobs/j1/plan": return (200, self.json(#"{"job_id":"j1","plan":{"summary":"s","changes":[]}}"#))
            default: return (404, self.json(#"{"reason":"404: Not Found","fix":""}"#))
            }
        }
        _ = try await client.slicerSchema()
        _ = try await client.slicerPresets(printerId: "u1")
        _ = try await client.slicerPresetValues(printerId: "u1", machine: "M", process: "P", filament: "F")
        let j = try await client.startSlice(SliceRequest(modelPath: "/a.stl", printerId: "u1", vendor: nil, machine: "M", process: "P", filament: "F", overrides: [:]))
        _ = try await client.sliceJob(id: j.id)
        _ = try await client.slicePlan(jobId: j.id)
        XCTAssertEqual(relay.requestsSeen.map(\.path), ["/v1/slicer/schema", "/v1/slicer/presets", "/v1/slicer/preset", "/v1/slicer/slice",
                                                       "/v1/slicer/jobs/j1", "/v1/slicer/jobs/j1/plan"])
    }

    /// The relay refuses a frame over about 1 MiB and the hub answers 413 in words. The screen must be able to say them.
    func testAnAnswerTheRelayWouldRefuseArrivesAsTheHubsWords() async throws {
        relay.handler = { _, _, _, _ in (413, self.json(#"{"reason":"That answer is too large to send to your phone from outside your home network.","fix":"Try again on the same Wi-Fi as your Mac."}"#)) }
        do { _ = try await client.slicerSchema(); XCTFail("should have thrown") } catch let f as SlicerFailure {
            XCTAssertEqual(f.status, 413)
            XCTAssertTrue(f.message.contains("same Wi-Fi"), f.message)
        }
    }

    func testAHubWithoutTheSlicerIsNotFoundOverTheRelayToo() async throws {
        relay.handler = { _, _, _, _ in (404, self.json(#"{"reason":"404: Not Found","fix":""}"#)) }
        do { _ = try await client.slicerPresets(printerId: "u1"); XCTFail() } catch { XCTAssertEqual(error as? HubError, .notFound) }
    }

    // MARK: The assistant's answer (`POST /v1/ask/slice`)

    private func hubAnswer(_ name: String) throws -> Data {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().appendingPathComponent("Fixtures/ask-wire/\(name).json")
        return try Data(contentsOf: url)
    }

    /// The fixture is the hub's REAL answer (written by `hub/tests/test_ask_reach.py` with `WRITE_ASK_WIRE=1`), so a hub that
    /// changes this shape fails there and a decoder that drifts fails here. REVERT: read `confirm` as `edit` and the
    /// last assertion fails; drop the `held` parse and a held change vanishes from the screen.
    func testAHeldChangeIsDecodedWithTheExactLinesAndTheConfirmationTheHubGave() throws {
        let a = try SlicerWire.askAnswer(from: try hubAnswer("slice-ask-held"))
        XCTAssertTrue(a.started)
        XCTAssertEqual(a.changes.map(\.key), ["wall_loops"], "the ordinary change is applied")
        let h = try XCTUnwrap(a.held.first, "the script change is HELD, and shown")
        XCTAssertEqual(a.held.count, 1)
        XCTAssertEqual(h.key, "machine_start_gcode")
        XCTAssertEqual(h.gateKind, "printer_commands")
        XCTAssertTrue(h.gateReason.contains("safety check, not a limit"), "the card says it is a safety check")
        XCTAssertEqual(h.diff?.added, ["G28", "M300 S440 P200"])
        XCTAssertEqual(h.confirm, AskConfirm(key: "machine_start_gcode", value: "G28\nM300 S440 P200\n"))
        XCTAssertEqual(h.edit.value, h.confirm.value, "what is applied is exactly what was confirmed")
        XCTAssertNotNil(a.job)
    }

    func testTheRequestCarriesTheAssistantsFieldsAndNothingElseUnlessAsked() throws {
        let plain = SliceRequest(modelPath: "/a.stl", printerId: "p", vendor: nil, machine: "m", process: "q", filament: "f", overrides: [:])
        let o = try XCTUnwrap(JSONSerialization.jsonObject(with: try plain.body()) as? [String: Any])
        XCTAssertNil(o["request"]); XCTAssertNil(o["proposals"]); XCTAssertNil(o["confirmed"])
        var asked = plain
        asked.askText = "stronger"
        asked.proposals = [AskProposal(key: "k", value: "v", why: "because")]
        asked.confirmed = [AskConfirm(key: "k", value: "v")]
        let b = try XCTUnwrap(JSONSerialization.jsonObject(with: try asked.body()) as? [String: Any])
        XCTAssertEqual(b["request"] as? String, "stronger")
        XCTAssertEqual((b["confirmed"] as? [[String: String]])?.first, ["key": "k", "value": "v"])
        XCTAssertEqual((b["proposals"] as? [[String: String]])?.first?["why"], "because")
    }

    /// The route is `/v1/ask/slice` and rides the same funnel as every other ask, so it cannot go under the floor.
    func testAskSliceUsesTheAskRouteAtItsOwnLimit() async throws {
        StubURLProtocol.reset()
        StubURLProtocol.handler = { _, _ in StubURLProtocol.Reply(404, "{}") }
        let c = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
        _ = try? await c.askSlice(SliceRequest(modelPath: "/a.stl", printerId: "p", vendor: nil, machine: "m", process: "q",
                                               filament: "f", overrides: [:], askText: "stronger"))
        let r = try XCTUnwrap(StubURLProtocol.seen.first?.request)
        XCTAssertEqual(r.url?.path, "/v1/ask/slice")
        XCTAssertEqual(r.httpMethod, "POST")
        XCTAssertEqual(r.timeoutInterval, AskTimeouts.askSlice)
        StubURLProtocol.reset()
    }
}
