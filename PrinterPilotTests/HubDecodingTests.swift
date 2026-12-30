import XCTest
@testable import PrinterPilot

final class HubDecodingTests: XCTestCase {
    func testPrinterDecodesContractJSON() throws {
        let p = try HubCoding.decode(Printer.self, from: Data(Fixtures.printerJSON.utf8))
        XCTAssertEqual(p.id, "sv08-max")
        XCTAssertEqual(p.family, .moonraker)
        XCTAssertEqual(p.shape, .corexy_enclosed)
        XCTAssertEqual(p.tier, .full)
        XCTAssertEqual(p.state, .printing)
        XCTAssertEqual(p.job?.layer, 412)
        XCTAssertEqual(p.job?.totalLayers, 655)
        XCTAssertEqual(p.job?.plasticG, 212.5)
        XCTAssertEqual(p.job?.toolsUsed, [0])
        XCTAssertEqual(p.job?.etaConfidence?.value, "0.8", "numeric eta_confidence is accepted")
        XCTAssertNotNil(p.job?.etaAt, "fractional-second ISO date parses")
        XCTAssertEqual(p.temps?.nozzles.first?.id.value, "0", "numeric nozzle id is accepted")
        XCTAssertEqual(p.temps?.nozzles.first?.target, 250)
        XCTAssertNil(p.temps?.chamber)
        XCTAssertEqual(p.materials.first?.colourHex, "#E8E8EC")
        XCTAssertNil(p.materials.first?.remainingPct)
        XCTAssertTrue(p.materials.first?.active ?? false)
        XCTAssertEqual(p.cameras.first?.liveUrl, "/v1/cameras/sv08-cam/live")
        XCTAssertEqual(p.alerts.first?.level, .warn)
        XCTAssertTrue(p.can("pause"))
        XCTAssertFalse(p.can("start"))
    }

    /// The hub's skipped-objects fields (hub `parse_status`): `job.objects` and `job.eta_note`.
    func testJobDecodesSkippedObjectsAndTheNote() throws {
        let json = Fixtures.printerJSON.replacingOccurrences(
            of: "\"tools_used\": [0]",
            with: "\"tools_used\": [0], \"eta_note\": \"7 of 75 objects skipped, finish time adjusted\", "
                + "\"objects\": {\"total\": 75, \"skipped\": 7, \"skipped_names\": [\"A\"], \"current\": \"B\"}")
        let job = try XCTUnwrap(try HubCoding.decode(Printer.self, from: Data(json.utf8)).job)
        XCTAssertEqual(job.objects?.total, 75)
        XCTAssertEqual(job.objects?.skipped, 7)
        XCTAssertEqual(job.objects?.skippedNames, ["A"])
        XCTAssertEqual(job.etaNote, "7 of 75 objects skipped, finish time adjusted")
        XCTAssertEqual(Format.skippedObjects(job), "7 of 75 objects skipped")
    }

    /// The hub sent the NAMES of the skipped objects and no screen read them: the card said "7 objects" and never which.
    /// REVERT: return nil from `Format.skippedNames` and every assertion here fails.
    func testTheNamesOfSkippedObjectsAreSaidInTheObjectListsWords() throws {
        var job = try XCTUnwrap(try HubCoding.decode(Printer.self, from: Data(Fixtures.printerJSON.utf8)).job)
        job.objects = .init(total: 75, skipped: 2, skippedNames: ["owl_arm_ID_3_copy_0", "owl_arm_ID_8_copy_0"], current: nil)
        XCTAssertEqual(Format.skippedNames(job), "Object 4 and Object 9")
        job.objects = .init(total: 75, skipped: 1, skippedNames: ["owl_arm_ID_3_copy_0"], current: nil)
        XCTAssertEqual(Format.skippedNames(job), "Object 4")
        job.objects = .init(total: 75, skipped: 3, skippedNames: ["a_ID_0_x", "a_ID_1_x", "a_ID_2_x"], current: nil)
        XCTAssertEqual(Format.skippedNames(job), "Object 1, Object 2 and Object 3")
        job.objects = .init(total: 75, skipped: 10, skippedNames: (0..<10).map { "a_ID_\($0)_x" }, current: nil)
        XCTAssertEqual(Format.skippedNames(job), "Object 1, Object 2, Object 3, Object 4, Object 5, Object 6, Object 7, Object 8 and 2 more",
                       "a long list is capped and says how many it left out")
        job.objects = .init(total: 75, skipped: 2, skippedNames: ["Bracket", "Plain name"], current: nil)
        XCTAssertEqual(Format.skippedNames(job), "Bracket and Plain name", "a name with no ID in it is shown as the hub gave it")
    }

    /// NOTHING INVENTED: no names from the hub means no names line, not an empty one and not a guess from the count.
    func testNoNamesFromTheHubMeansNoNamesLine() throws {
        var job = try XCTUnwrap(try HubCoding.decode(Printer.self, from: Data(Fixtures.printerJSON.utf8)).job)
        job.objects = .init(total: 75, skipped: 7, skippedNames: nil, current: nil)
        XCTAssertNil(Format.skippedNames(job))
        job.objects = .init(total: 75, skipped: 7, skippedNames: [], current: nil)
        XCTAssertNil(Format.skippedNames(job))
        job.objects = nil
        XCTAssertNil(Format.skippedNames(job))
    }

    func testAJobWithoutSkippedObjectsSaysNothingAboutThem() throws {
        let job = try XCTUnwrap(try HubCoding.decode(Printer.self, from: Data(Fixtures.printerJSON.utf8)).job)
        XCTAssertNil(job.objects)
        XCTAssertNil(job.etaNote)
        XCTAssertNil(Format.skippedObjects(job))
        // a printer that reports its objects but has skipped none: counts exist, no wording
        var j = job
        j.objects = .init(total: 75, skipped: 0, skippedNames: nil, current: nil)
        XCTAssertNil(Format.skippedObjects(j))
    }

    func testOfflinePrinterWithNullJobDecodes() throws {
        let p = try HubCoding.decode(Printer.self, from: Data(Fixtures.idlePrinterJSON.utf8))
        XCTAssertNil(p.job)
        XCTAssertTrue(p.isOffline)
        XCTAssertEqual(p.tier, .watch)
    }

    func testPrinterListDecodes() throws {
        let json = "[\(Fixtures.printerJSON),\(Fixtures.idlePrinterJSON)]"
        let list = try HubCoding.decode([Printer].self, from: Data(json.utf8))
        XCTAssertEqual(list.map(\.id), ["sv08-max", "a1"])
    }

    func testUnknownEnumValuesDoNotBreakTheFloor() throws {
        let json = Fixtures.printerJSON
            .replacingOccurrences(of: "\"printing\"", with: "\"warming_up\"")
            .replacingOccurrences(of: "\"moonraker\"", with: "\"newbrand\"")
        let p = try HubCoding.decode(Printer.self, from: Data(json.utf8))
        XCTAssertEqual(p.state, .unknown)
        XCTAssertEqual(p.family, .unknown)
    }

    func testMissingCollectionsDefaultToEmpty() throws {
        let json = """
        {"id":"x","name":"X","family":"octoprint","brand":"B","model":"M","shape":"bedslinger","tier":"watch","online":true,"state":"idle"}
        """
        let p = try HubCoding.decode(Printer.self, from: Data(json.utf8))
        XCTAssertEqual(p.materials, [])
        XCTAssertEqual(p.cameras, [])
        XCTAssertEqual(p.alerts, [])
        XCTAssertEqual(p.capabilities, [])
    }

    func testBadDateIsAnError() {
        let json = Fixtures.printerJSON.replacingOccurrences(of: "2025-09-19T08:00:00Z", with: "yesterday")
        XCTAssertThrowsError(try HubCoding.decode(Printer.self, from: Data(json.utf8)))
    }

    func testDiscoverDecodes() throws {
        let json = """
        [{"family":"bambu","brand":"Bambu Lab","model":"P1S","shape":"corexy_enclosed","host":"192.0.2.41",
          "serial":"01P0","name_hint":"P1S-0042","already_paired":false},
         {"family":"moonraker","brand":"Sovol","model":"SV08","shape":"corexy_open","host":"192.0.2.9",
          "serial":null,"name_hint":"sv08","already_paired":true}]
        """
        let d = try HubCoding.decode([DiscoveredPrinter].self, from: Data(json.utf8))
        XCTAssertEqual(d.count, 2)
        XCTAssertEqual(d[0].serial, "01P0")
        XCTAssertEqual(d[0].nameHint, "P1S-0042")
        XCTAssertNil(d[1].serial)
        XCTAssertTrue(d[1].alreadyPaired)
    }

    func testCatalogueDecodesWrappedAndBareShapes() throws {
        let brandJSON = """
        {"id":"bambu","name":"Bambu Lab","models":[{"id":"a1","name":"A1","family":"bambu","shape":"bedslinger",
          "fields":["access_code","serial"],
          "pairing_steps":[{"text":"Open Settings","image_key":"menu_network"},{"text":"Read the code"}]}]}
        """
        let wrapped = try HubCoding.decode(Catalogue.self, from: Data("{\"brands\":[\(brandJSON)]}".utf8))
        let bare = try HubCoding.decode(Catalogue.self, from: Data("[\(brandJSON)]".utf8))
        XCTAssertEqual(wrapped, bare)
        let m = try XCTUnwrap(wrapped.brands.first?.models.first)
        XCTAssertEqual(m.fields, ["access_code", "serial"])
        XCTAssertEqual(m.pairingSteps.count, 2)
        XCTAssertEqual(m.pairingSteps[0].imageKey, "menu_network")
        XCTAssertNil(m.pairingSteps[1].imageKey)
    }

    func testRecordingsAndIndexDecode() throws {
        let rec = """
        [{"job_id":"j1","file":"a.gcode","started_at":"2025-08-08T08:00:00Z","ended_at":null,"outcome":null,
          "frames":120,"has_video":false,
          "flags":[{"at":"2025-08-08T09:00:00Z","layer":188,"kind":"pause","text":"Paused"},
                   {"at":"2025-08-08T09:05:00Z","layer":null,"kind":"mystery","text":"?"}]}]
        """
        let r = try HubCoding.decode([Recording].self, from: Data(rec.utf8))
        XCTAssertNil(r[0].endedAt)
        XCTAssertEqual(r[0].flags.count, 2)
        XCTAssertEqual(r[0].flags[0].kind, .pause)
        XCTAssertEqual(r[0].flags[1].kind, .other)
        XCTAssertNil(r[0].flags[1].layer)

        let idx = """
        [{"at":"2025-08-08T08:00:05Z","layer":1,"state":"printing","thumb_url":"/v1/recordings/j1/thumb/1","frame_url":"/v1/recordings/j1/frame/1"}]
        """
        let e = try HubCoding.decode([IndexEntry].self, from: Data(idx.utf8))
        XCTAssertEqual(e[0].thumbUrl, "/v1/recordings/j1/thumb/1")
        XCTAssertEqual(e[0].state, .printing)
    }

    func testHealthDecodes() throws {
        let json = """
        {"version":"1.0","uptime_s":42.5,"drivers":{"moonraker":"ok","bambu":"error"},
         "recorder":{"writing":true,"free_gb":150.2,"used_gb":3.1},"kill_switch":true}
        """
        let h = try HubCoding.decode(HubHealth.self, from: Data(json.utf8))
        XCTAssertTrue(h.killSwitch)
        XCTAssertEqual(h.recorder?.freeGb, 150.2)
        XCTAssertEqual(h.drivers["bambu"], "error")
        XCTAssertNil(h.recorder?.capGb)                                   // an older hub: no cap in the answer
        XCTAssertEqual(RecordingSpace.text(h.recorder), "3.1 GB")
    }

    func testRecordingSpaceReadsUsedOfCap() throws {
        let json = """
        {"version":"1.0","drivers":{},"recorder":{"writing":true,"free_gb":150.2,"used_gb":12.4,"cap_gb":25.0},
         "kill_switch":false}
        """
        let h = try HubCoding.decode(HubHealth.self, from: Data(json.utf8))
        XCTAssertEqual(RecordingSpace.text(h.recorder), "12 GB of 25 GB")
        XCTAssertEqual(RecordingSpace.text(.init(writing: true, freeGb: nil, usedGb: 6.21, capGb: 25)), "6.2 GB of 25 GB")
        XCTAssertNil(RecordingSpace.text(nil))
    }

    func testCommandRequestEncodesContractKeys() throws {
        let req = CommandRequest(action: "speed", args: ["pct": .number(120)], expectState: .printing, confirmToken: "t")
        let obj = StubURLProtocol.json(try HubCoding.makeEncoder().encode(req))
        XCTAssertEqual(obj["action"] as? String, "speed")
        XCTAssertEqual(obj["expect_state"] as? String, "printing")
        XCTAssertEqual(obj["confirm_token"] as? String, "t")
        XCTAssertEqual((obj["args"] as? [String: Any])?["pct"] as? Double, 120)
        let noToken = StubURLProtocol.json(try HubCoding.makeEncoder().encode(CommandRequest(action: "pause", expectState: .paused)))
        XCTAssertNil(noToken["confirm_token"], "no token key when there is no token")
    }

    // MARK: Streaming

    func testSSELineParsing() {
        XCTAssertNil(PrinterStream.payload(fromLine: ": keep-alive"))
        XCTAssertNil(PrinterStream.payload(fromLine: "event: printer"))
        XCTAssertNil(PrinterStream.payload(fromLine: "data:"))
        XCTAssertEqual(PrinterStream.payload(fromLine: "data: {\"a\":1}"), Data("{\"a\":1}".utf8))
        XCTAssertEqual(PrinterStream.payload(fromLine: "data:{\"a\":1}"), Data("{\"a\":1}".utf8))
    }

    func testPartialUpdateMergesDeeply() throws {
        let base = try HubCoding.decode(Printer.self, from: Data(Fixtures.printerJSON.utf8))
        let partial = """
        {"state":"paused","job":{"progress":0.7,"layer":460},"temps":{"bed":{"current":90}}}
        """
        let merged = try PrinterStream.merge(partial: Data(partial.utf8), into: base)
        XCTAssertEqual(merged.state, .paused)
        XCTAssertEqual(merged.job?.progress, 0.7)
        XCTAssertEqual(merged.job?.layer, 460)
        XCTAssertEqual(merged.job?.totalLayers, 655, "untouched nested fields survive")
        XCTAssertEqual(merged.job?.file, "owl.gcode")
        XCTAssertEqual(merged.temps?.bed?.current, 90)
        XCTAssertEqual(merged.temps?.bed?.target, 100, "untouched sibling survives")
        XCTAssertEqual(merged.temps?.nozzles.first?.current, 249.6)
        XCTAssertEqual(merged.name, "SV08 Max")
    }

    func testPartialUpdateWithNullClearsJob() throws {
        let base = try HubCoding.decode(Printer.self, from: Data(Fixtures.printerJSON.utf8))
        let merged = try PrinterStream.merge(partial: Data("{\"state\":\"idle\",\"job\":null}".utf8), into: base)
        XCTAssertNil(merged.job)
        XCTAssertEqual(merged.state, .idle)
    }

    func testMJPEGFrameSplitterAcrossChunks() {
        var s = JPEGFrameSplitter()
        let a: [UInt8] = [0xFF, 0xD8, 1, 2, 3, 0xFF, 0xD9]
        let b: [UInt8] = [0xFF, 0xD8, 9, 9, 0xFF, 0xD9]
        let stream = Data("--frame\r\nContent-Type: image/jpeg\r\n\r\n".utf8) + Data(a) + Data("\r\n--frame\r\n\r\n".utf8) + Data(b)
        // feed in awkward 5-byte chunks, including splitting the markers
        var frames: [Data] = []
        var i = 0
        while i < stream.count {
            let end = min(i + 5, stream.count)
            frames += s.feed(stream.subdata(in: i..<end))
            i = end
        }
        XCTAssertEqual(frames, [Data(a), Data(b)])
    }
}

// MARK: - Filament: how much is left on a reel
//
// THE BLOCKING QUESTION for this feature is whether an unknown figure can ever reach the screen looking like a
// confident number. The hub is careful (`remaining` is null, never 0, for a reel it has not worked out) and these
// tests pin that the APP is equally careful all the way to the words on the row.
//
// Every JSON string below is the shape `hub/printerpilot_hub/filament.py` really sends, and the
// `confidence_text` sentences are its real sentences, not paraphrases.
extension HubDecodingTests {
    private static func reelJSON(state: String = "active", confidence: String = "counted",
                                 remaining: String = #"{"grams": 276.1, "metres": 90.4, "margin_g": 37.2, "margin_m": 12.2}"#,
                                 lastEstimate: String = "null",
                                 text: String = "Worked out by taking 3 prints off the starting figure you gave.") -> String {
        """
        {"id": "01REEL", "name": "Polymaker PETG White", "state": "\(state)", "material": "PETG",
         "confidence": "\(confidence)", "confidence_text": "\(text)",
         "remaining": \(remaining), "last_estimate_g": \(lastEstimate),
         "start_weight_g": 1000, "start_weight_source": "given by you", "spool_weight_g": 190}
        """
    }

    private func reel(_ json: String) throws -> FilamentReel {
        try HubCoding.decode(FilamentReel.self, from: Data(json.utf8))
    }

    /// THE test. MUTATION: give `FilamentLeft.headline` any digits in the `.notKnown` case -- return
    /// "0 g", or fall back to `lastEstimateG` -- and this fails.
    func testFilamentUnknownNeverRendersADigitInTheHeadline() throws {
        for last in ["null", "31.4", "0"] {
            let r = try reel(Self.reelJSON(confidence: "unknown", remaining: "null", lastEstimate: last,
                                           text: "Not known: slot 2 may have a different reel in it."))
            XCTAssertEqual(r.left, .notKnown(lastEstimateG: last == "null" ? nil : Double(last)))
            let headline = r.left.headline
            XCTAssertEqual(headline, "Not known")
            XCTAssertFalse(headline.contains(where: \.isNumber),
                           "an unknown reel put a number where a real figure goes: \(headline)")
            XCTAssertTrue(r.left.isUncertain, "and it must be styleable as uncertain, not drawn as a reading")
        }
    }

    /// A null `remaining` is NOT KNOWN, and must not become zero anywhere in the decode.
    /// MUTATION: default `remaining` to `.init(grams: 0, ...)` and this fails on the first assertion.
    func testFilamentNilRemainingIsNotKnownRatherThanZero() throws {
        let r = try reel(Self.reelJSON(confidence: "unknown", remaining: "null"))
        XCTAssertNil(r.remaining, "the hub sends null and the model keeps it null")
        guard case .notKnown = r.left else { return XCTFail("a null figure must be .notKnown, got \(r.left)") }
        XCTAssertNotEqual(r.left, .empty, "not knowing is not the same as being empty")
    }

    /// An empty reel is a TRUE zero -- the printer ran out -- and is a different thing from not knowing.
    /// MUTATION: drop the `state == "empty"` branch and an empty reel falls through to "Not known", which
    /// would tell the customer we have no idea about a reel we know is finished.
    func testFilamentEmptyIsATrueZeroAndReadsDifferentlyFromUnknown() throws {
        let empty = try reel(Self.reelJSON(state: "empty", confidence: "empty",
                                           remaining: #"{"grams": 0, "metres": 0, "margin_g": 0, "margin_m": 0}"#,
                                           text: "The printer ran out of filament on this reel, so it is empty."))
        XCTAssertEqual(empty.left, .empty)
        XCTAssertEqual(empty.left.headline, "Empty")
        XCTAssertFalse(empty.left.isUncertain, "we are sure it is empty")
        let unknown = try reel(Self.reelJSON(confidence: "unknown", remaining: "null"))
        XCTAssertNotEqual(empty.left.headline, unknown.left.headline,
                          "empty and not-known must never read the same on screen")
    }

    /// A retired reel carries a stale figure in the JSON; it must not be shown as current.
    /// MUTATION: drop `state == "active"` from the guard and a retired reel shows its old number.
    func testFilamentARetiredReelShowsNoFigure() throws {
        let r = try reel(Self.reelJSON(state: "retired"))
        XCTAssertNotNil(r.remaining, "the figure is still in the payload")
        XCTAssertEqual(r.left, .notKnown(lastEstimateG: nil), "but it is not what is left now")
    }

    /// A real figure always carries its margin, so it never reads as more precise than it is.
    /// MUTATION: drop the "give or take" clause from `.known` and this fails.
    func testFilamentAKnownFigureIsNeverBare() throws {
        let r = try reel(Self.reelJSON())
        XCTAssertEqual(r.left, .known(grams: 276.1, metres: 90.4, marginG: 37.2))
        XCTAssertEqual(r.left.headline, "about 276 g left (90 m), give or take 37 g")
        XCTAssertNil(r.left.aside)
        XCTAssertFalse(r.left.isUncertain)
    }

    /// The last count may be shown, but only as what it is. MUTATION: return the estimate from `headline`
    /// instead of `aside`, and `testFilamentUnknownNeverRendersADigitInTheHeadline` fails too.
    func testFilamentTheLastCountIsLabelledAsNotTheAnswer() throws {
        let r = try reel(Self.reelJSON(confidence: "unknown", remaining: "null", lastEstimate: "31.4"))
        let aside = try XCTUnwrap(r.left.aside)
        XCTAssertTrue(aside.contains("31 g"))
        XCTAssertTrue(aside.contains("not the answer"), "the number must be disowned where it appears: \(aside)")
        XCTAssertFalse(r.left.headline.contains("31"))
    }

    /// The hub's sentence is the only thing that lets a figure be traced to a source, so it is passed through
    /// untouched. MUTATION: shorten, re-word or truncate `confidenceText` anywhere in the app and this fails.
    func testFilamentTheHubsSentenceIsPassedThroughVerbatim() throws {
        let sentence = "A full reel of 1000 g. Nothing told PrinterPilot what this reel started with, so that is "
            + "an assumption, not a measurement and not even a label."
        let r = try reel(Self.reelJSON(confidence: "label", text: sentence))
        XCTAssertEqual(r.confidenceText, sentence)
    }

    /// A row is a slot with a reel (show what is left) or one the printer reports loaded with no reel yet (offer
    /// to add one). A slot that is neither gets no row, so a printer the customer has not touched shows nothing.
    /// MUTATION: filter `rows` on `reel != nil` only, and entering a FRESH reel becomes unreachable from the
    /// phone -- the sheet's new-reel branch would exist with nothing able to open it.
    func testFilamentARowIsAReelOrAnOfferToAddOne() throws {
        let json = """
        {"printer_id": "u1", "slots": [
          {"slot": 2, "reel": \(Self.reelJSON()), "can_adopt": false},
          {"slot": 0, "reel": null, "can_adopt": true},
          {"slot": 3, "reel": null, "can_adopt": false}]}
        """
        let f = try HubCoding.decode(PrinterFilament.self, from: Data(json.utf8))
        XCTAssertEqual(f.withReels.map(\.slot), [2], "only slot 2 has a figure")
        XCTAssertEqual(f.rows.map(\.slot), [0, 2], "slot 0 is offered; slot 3 is empty on the printer, so no row")
        XCTAssertNil(f.rows.first?.reel, "the offer row carries no reel, which is what opens the new-reel edit")
        // A real Sovol SV08 Max reports no slots of its own, so an empty list is the ORDINARY answer, not a fault.
        let none = try HubCoding.decode(PrinterFilament.self,
                                        from: Data(#"{"printer_id": "sv08-max", "slots": []}"#.utf8))
        XCTAssertTrue(none.rows.isEmpty, "a printer with no slots is not an error")
    }

    /// A weigh-in goes up in the hub's own field names. MUTATION: drop `convertToSnakeCase` and the hub
    /// refuses the body, because `remainingG` is not a field it knows.
    func testFilamentAWeighInEncodesTheHubsFieldNames() throws {
        let data = try HubCoding.makeEncoder().encode(FilamentWeighIn(remainingG: 412.5, grossWeightG: nil,
                                                                      spoolWeightG: nil))
        let json = try XCTUnwrap(try JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertEqual(json["remaining_g"] as? Double, 412.5)
        XCTAssertNil(json["gross_weight_g"], "an absent weight is absent, not null")
        let fresh = try HubCoding.makeEncoder().encode(FilamentNewReel(
            material: "PLA", colour: nil, brand: nil, startWeightG: 500, printerId: "u1", slot: 2))
        let freshJSON = try XCTUnwrap(try JSONSerialization.jsonObject(with: fresh) as? [String: Any])
        XCTAssertEqual(freshJSON["material"] as? String, "PLA")
        XCTAssertEqual(freshJSON["start_weight_g"] as? Double, 500)
        XCTAssertEqual(freshJSON["printer_id"] as? String, "u1")
        XCTAssertEqual(freshJSON["slot"] as? Int, 2)
    }

    /// The demo hub must carry the awkward state too, or no preview and no UI test ever meets it.
    /// MUTATION: give every mock reel a tidy figure and this fails.
    func testFilamentTheDemoHubIncludesAReelWhoseLevelIsNotKnown() async throws {
        let u1 = try await MockHub(ticking: false).printerFilament(printerId: "u1")
        let states = u1.withReels.compactMap { $0.reel?.left }
        XCTAssertTrue(states.contains(where: { $0.isUncertain }),
                      "the demo hub shows only tidy numbers, so the unknown row is never seen")
        XCTAssertTrue(states.contains(where: { if case .known = $0 { return true } else { return false } }))
    }
}

// MARK: - Filament: the demo must not claim capabilities the firmware lacks, and our records drive the screen
extension HubDecodingTests {
    /// A FIXTURE MUST NOT LIE ABOUT THE DEVICE. Only a Bambu AMS tray reports a per-slot level: `bambu.py` reads
    /// `tray.remain`, `moonraker.py` sets `remaining_pct` to None unconditionally, and there is no Creality or
    /// PrusaLink driver in the hub at all. So a demo printer may carry a percentage ONLY if its family is Bambu.
    ///
    /// This is the class of defect that already cost us once: a U1 camera stub accepted a payload the real
    /// firmware refuses and passed 14 tests and two independent reviews before a live probe caught it. This
    /// asserts the PROPERTY for every demo printer, not that one fixture's numbers changed -- a new fixture
    /// inventing a percentage fails here even if nobody remembers why.
    func testTheDemoNeverShowsAPerSlotPercentageAPrinterCannotReport() async throws {
        let printers = try await MockHub(ticking: false).printers()
        XCTAssertFalse(printers.isEmpty)
        for p in printers {
            for m in p.materials where m.remainingPct != nil {
                XCTAssertEqual(p.family, .bambu,
                               "\(p.id) (\(p.family)) claims slot \(m.slot.value) is at "
                               + "\(m.remainingPct!)%, but only a Bambu AMS tray reports a level")
            }
        }
        // And the U1 specifically, because that is the one a live probe measured: four slots, no levels.
        let u1 = try XCTUnwrap(printers.first { $0.id == "u1" })
        XCTAssertEqual(u1.materials.count, 4, "the real U1 reports four slots")
        XCTAssertTrue(u1.materials.allSatisfy { $0.remainingPct == nil },
                      "a real U1 reports no per-slot level through Moonraker")
    }

    /// THE SV08 ASSERTION. A real Sovol SV08 Max answers `print_task_config` and `filament_detect` as `{}`, so it
    /// names NO slots and reports NO materials -- and the hub still tracks its filament to 0.0008% of the
    /// slicer's plan. A reel must therefore be reachable and correctable on it.
    ///
    /// MUTATION: make `FilamentLeftRows` render only `filament.rows`, or gate the card on the printer's slot
    /// report, and the SV08 case below has no row and no way in -- the feature would exist only for printers
    /// that already half-do it themselves.
    func testAPrinterThatNamesNoSlotsStillGetsAReelAndNoInventedSlotLabel() throws {
        // What the hub sends for an SV08 Max before any reel exists: it knows the printer, and has nothing.
        let bare = try HubCoding.decode(PrinterFilament.self,
                                        from: Data(#"{"printer_id": "sv08-max", "slots": []}"#.utf8))
        XCTAssertTrue(bare.rows.isEmpty, "nothing to show yet")
        XCTAssertFalse(bare.printerNamesSlots, "the printer named no slots")
        XCTAssertFalse(bare.showsSlotLabels, "so no slot label may be shown")
        XCTAssertEqual(PrinterFilament.singleExtruderSlot, 0, "one extruder means one reel, in tool 0")

        // After the customer adds one: the slot exists because WE hold a reel, with no `loaded` from the printer.
        let tracked = try HubCoding.decode(PrinterFilament.self, from: Data("""
        {"printer_id": "sv08-max", "slots": [
          {"slot": 0, "reel": \(Self.reelJSON()), "can_adopt": false, "loaded": null}]}
        """.utf8))
        XCTAssertEqual(tracked.rows.count, 1, "our own record puts a row on screen")
        XCTAssertEqual(tracked.rows.first?.reel?.left, .known(grams: 276.1, metres: 90.4, marginG: 37.2))
        XCTAssertFalse(tracked.printerNamesSlots, "the printer still names nothing")
        XCTAssertFalse(tracked.showsSlotLabels, "and we must not put 'Slot 0' in its mouth")
    }

    /// A printer that genuinely reports slots must behave exactly as before: labels on, placed by the printer.
    /// MUTATION: return false from `printerNamesSlots` and a four-slot U1 loses the numbers that tell its reels
    /// apart.
    func testAPrinterThatDoesNameItsSlotsStillShowsThem() throws {
        let u1 = try HubCoding.decode(PrinterFilament.self, from: Data("""
        {"printer_id": "u1", "slots": [
          {"slot": 0, "reel": \(Self.reelJSON()), "can_adopt": false,
           "loaded": {"type": "PLA", "name": "Generic PLA", "remaining_pct": null}},
          {"slot": 2, "reel": null, "can_adopt": true,
           "loaded": {"type": "PLA", "name": "Snapmaker PLA", "remaining_pct": null}}]}
        """.utf8))
        XCTAssertTrue(u1.printerNamesSlots)
        XCTAssertTrue(u1.showsSlotLabels)
        XCTAssertEqual(u1.rows.map(\.slot), [0, 2])
        XCTAssertNil(u1.slots.first?.loaded?.remainingPct, "and Moonraker still reports no level")
    }

    /// Two reels we hold on a printer that names nothing still need telling apart, so labels come back on.
    /// MUTATION: drop the `rows.count > 1` arm and two reels become indistinguishable on screen.
    func testTwoReelsOnASilentPrinterGetLabelsBecauseTheyMustBeToldApart() throws {
        let two = try HubCoding.decode(PrinterFilament.self, from: Data("""
        {"printer_id": "sv08-max", "slots": [
          {"slot": 0, "reel": \(Self.reelJSON()), "can_adopt": false, "loaded": null},
          {"slot": 1, "reel": \(Self.reelJSON()), "can_adopt": false, "loaded": null}]}
        """.utf8))
        XCTAssertFalse(two.printerNamesSlots)
        XCTAssertTrue(two.showsSlotLabels, "ours or not, two rows need distinguishing")
    }
}

// "How full is this reel?" for a reel set on the printer's own screen (wave 3, fullness). The hub asks with `fullness_ask` and
// sends its own four buttons; the phone shows the line only then, PUTs the tapped fraction, and shows a refusal whole.
// The mutation each test was run against is beside it.
final class FilamentFullnessTests: XCTestCase {
    private func http() -> HTTPHubClient {
        StubURLProtocol.reset()
        return HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
    }

    private static let choices = #"[{"fraction": 1.0, "label": "Full"}, {"fraction": 0.75, "label": "¾"}, {"fraction": 0.5, "label": "½"}, {"fraction": 0.25, "label": "¼"}]"#

    private func decode(_ slot: String) throws -> PrinterFilament {
        try HubCoding.decode(PrinterFilament.self, from: Data(#"{"printer_id": "u1", "slots": [\#(slot)]}"#.utf8))
    }

    // MUTATION: read `fullness_ask` from another key, or never decode `fullness_choices`: the line is nil.
    func testTheHubsQuestionAndItsFourChoicesDecodeAndGiveARowEvenWhenNothingCanBeAdopted() throws {
        let f = try decode(#"{"slot": 2, "reel": null, "can_adopt": false, "loaded": {"type": "PLA", "name": "Overture"}, "fullness_ask": true, "fullness_choices": \#(Self.choices)}"#)
        XCTAssertEqual(f.rows.map(\.slot), [2], "a slot the hub asks about is a row")
        XCTAssertEqual(f.rows[0].fullnessLine?.map(\.label), ["Full", "¾", "½", "¼"])
        XCTAssertEqual(f.rows[0].fullnessLine?.map(\.fraction), [1.0, 0.75, 0.5, 0.25])
    }

    // MUTATION: drop the `fullnessAsk == true` guard, so choices alone draw the line.
    func testNoLineWhenTheHubDoesNotAskOrIsAnOlderHubOrSentNothingUsable() throws {
        XCTAssertNil(try decode(#"{"slot": 0, "reel": null, "can_adopt": true, "fullness_ask": false, "fullness_choices": \#(Self.choices)}"#).slots[0].fullnessLine)
        XCTAssertNil(try decode(#"{"slot": 0, "reel": null, "can_adopt": true}"#).slots[0].fullnessLine, "an older hub sends neither field")
        XCTAssertNil(try decode(#"{"slot": 0, "reel": null, "can_adopt": true, "fullness_ask": true, "fullness_choices": [{"fraction": 9, "label": "Lots"}, {"fraction": 0.5, "label": " "}]}"#).slots[0].fullnessLine)
        XCTAssertEqual(try decode(#"{"slot": 0, "reel": null, "can_adopt": false}"#).rows.count, 0, "and a slot nobody asks about and cannot adopt is still no row")
    }

    // MUTATION: PUT to /filament/fullness, use POST, drop the slot from the path, or send the label instead of the fraction.
    func testATapPutsTheFractionToTheSlotAndTheAnswerIsTheUpdatedRow() async throws {
        let c = http()
        StubURLProtocol.handler = { _, _ in .init(200, #"{"slot": 3, "reel": null, "can_adopt": false, "fullness_ask": false, "fullness_choices": null}"#) }
        let row = try await c.setFullness(printerId: "u1", slot: 3, fraction: 0.75)
        let seen = StubURLProtocol.seen[0]
        XCTAssertEqual(seen.request.httpMethod, "PUT")
        XCTAssertEqual(seen.request.url!.path, "/v1/printers/u1/filament/3/fullness")
        XCTAssertEqual(StubURLProtocol.json(try XCTUnwrap(seen.body)) as NSDictionary, ["fraction": 0.75] as NSDictionary)
        XCTAssertNil(row.fullnessLine, "the answered row no longer asks")
    }

    // MUTATION: use plain `check`: a 409 keeps only the reason and a 422 becomes a pairing sentence.
    func testARefusalIsTheHubsReasonAndFixWholeFor409And422() async throws {
        let c = http()
        for status in [409, 422] {
            StubURLProtocol.handler = { _, _ in .init(status, #"{"reason": "Slot 4 already has a reel.", "fix": "Weigh that reel instead."}"#) }
            do {
                _ = try await c.setFullness(printerId: "u1", slot: 4, fraction: 0.5)
                XCTFail("a refusal must throw")
            } catch {
                XCTAssertEqual((error as? HubError)?.message, "Slot 4 already has a reel. Weigh that reel instead.", "status \(status)")
            }
        }
    }

    // The mock hub (and the workshop line) adopts the slot on a tap, so the row stops asking and shows a counted figure.
    // MUTATION: leave `fullnessAsk` set on the returned slot, or take grams from a fixed number rather than the fraction.
    func testTheMockHubCountsTheReelFromTheFractionAndRefusesASecondAnswer() async throws {
        let hub = MockHub()
        let before = try await hub.printerFilament(printerId: "u1")
        XCTAssertEqual(before.rows.last?.fullnessLine?.count, 4, "the fixture shows the line so it can be seen")
        let slot = try XCTUnwrap(before.rows.last).slot
        let row = try await hub.setFullness(printerId: "u1", slot: slot, fraction: 0.5)
        XCTAssertNil(row.fullnessLine)
        XCTAssertEqual(row.reel?.left, .known(grams: 500, metres: 167.8, marginG: 50))
        let after = try await hub.printerFilament(printerId: "u1")
        XCTAssertNil(after.slots.first { $0.slot == slot }?.fullnessLine)
        do { _ = try await hub.setFullness(printerId: "u1", slot: slot, fraction: 0.5); XCTFail("already has a reel") } catch {}
    }
}
