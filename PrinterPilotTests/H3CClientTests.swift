import SwiftUI
import XCTest
@testable import PrinterPilot

// THE BAMBU H3C ON THE PHONE (HUB-API-EXTENSIONS §8 and §8b): which loaded tray prints each colour of a queued job, the
// tray choice when slicing directly, and the per-tool status. Every fixture here is the hub's own shape
// (`drivers/bambu.py` `tools_view`, `bambu_mapping.loaded_trays`, `print_queue.start`). No H3C is added to the default
// MockHub: other tests count its printers.

enum H3CFixtures {
    /// `GET /v1/queue/{id}/tools` on an H3C: three colours, five loaded trays. Tray 30 holds PETG (another material),
    /// tray 31 feeds PrintTool 4 when colour 2 was sliced for PrintTool 2, tray 40 is in an AMS the printer did not
    /// describe (not addressable).
    static let toolsJSON = """
    {"file": "dragon.gcode.3mf", "needs_mapping": true, "head_count": 5, "mapping_kind": "bambu_trays", "tool_count": 3,
     "heads": [
      {"head": 28, "colour_hex": "#FF0000", "type": "PLA", "name": "PLA Basic", "empty": false, "tool": 0, "ams_kind": "AMS 3H", "addressable": true},
      {"head": 29, "colour_hex": "#00FF00", "type": "PLA", "name": "PLA Basic", "empty": false, "tool": 1, "ams_kind": "AMS 3H", "addressable": true},
      {"head": 30, "colour_hex": "#0000FF", "type": "PETG", "name": "PETG HF", "empty": false, "tool": 2, "ams_kind": "AMS 3H", "addressable": true},
      {"head": 31, "colour_hex": "#FF0001", "type": "PLA", "name": "PLA Basic", "empty": false, "tool": 3, "ams_kind": "AMS 3H", "addressable": true},
      {"head": 40, "colour_hex": "#FFFFFF", "type": "PLA", "name": "PLA Basic", "empty": false, "tool": null, "ams_kind": null, "addressable": false}
     ],
     "tools": [
      {"tool": 0, "filament": 1, "needs_colour_hex": "#FF0000", "needs_type": "PLA", "sliced_for_tool": 0, "suggested_head": 28,
       "suggestion_basis": "chosen_when_sliced",
       "heads": [{"head": 28, "colour_band": "identical", "type_ok": true, "tool_ok": true},
                 {"head": 29, "colour_band": "look", "type_ok": true, "tool_ok": false},
                 {"head": 30, "colour_band": "look", "type_ok": false, "tool_ok": false},
                 {"head": 31, "colour_band": "near", "type_ok": true, "tool_ok": false},
                 {"head": 40, "colour_band": "look", "type_ok": true, "tool_ok": true}]},
      {"tool": 1, "filament": 2, "needs_colour_hex": "#FF0000", "needs_type": "PLA", "sliced_for_tool": 1, "suggested_head": 29,
       "suggestion_basis": "chosen_when_sliced",
       "heads": [{"head": 28, "colour_band": "identical", "type_ok": true, "tool_ok": false},
                 {"head": 29, "colour_band": "look", "type_ok": true, "tool_ok": true},
                 {"head": 30, "colour_band": "look", "type_ok": false, "tool_ok": false},
                 {"head": 31, "colour_band": "near", "type_ok": true, "tool_ok": false},
                 {"head": 40, "colour_band": null, "type_ok": true, "tool_ok": true}]},
      {"tool": 3, "filament": 4, "needs_colour_hex": "#0000FF", "needs_type": "PLA", "sliced_for_tool": 2, "suggested_head": 30,
       "suggestion_basis": "chosen_when_sliced",
       "heads": [{"head": 28, "colour_band": "look", "type_ok": true, "tool_ok": false},
                 {"head": 29, "colour_band": "look", "type_ok": true, "tool_ok": false},
                 {"head": 30, "colour_band": "identical", "type_ok": false, "tool_ok": true},
                 {"head": 31, "colour_band": "look", "type_ok": true, "tool_ok": false},
                 {"head": 40, "colour_band": "look", "type_ok": true, "tool_ok": true}]}
     ]}
    """

    /// `GET /v1/printers/{id}/trays`, for the labels.
    static let traysJSON = """
    {"printer": "h3c", "source": "printer_report", "verified_on_device": false, "trays": [
      {"slot": 28, "ams_id": 3, "slot_id": 0, "ams_kind": "AMS 3H", "mapping_id": 24, "tool": 0, "type": "PLA", "name": "PLA Basic", "colour_hex": "#FF0000", "filament_id": "GFA00", "remaining_pct": 80},
      {"slot": 29, "ams_id": 3, "slot_id": 1, "ams_kind": "AMS 3H", "mapping_id": 25, "tool": 1, "type": "PLA", "name": "PLA Basic", "colour_hex": "#00FF00", "filament_id": "GFA00", "remaining_pct": null},
      {"slot": 30, "ams_id": 3, "slot_id": 2, "ams_kind": "AMS 3H", "mapping_id": 26, "tool": 2, "type": "PETG", "name": "PETG HF", "colour_hex": "#0000FF", "filament_id": "GFG02", "remaining_pct": 55},
      {"slot": "garbage"}
    ]}
    """

    /// The file was not sliced by PrinterPilot: no rows, the hub's sentence.
    static let noteJSON = """
    {"file": "x.gcode.3mf", "needs_mapping": true, "head_count": 1, "mapping_kind": "bambu_trays", "tool_count": null,
     "note": "PrinterPilot did not slice this file for this printer, so it cannot say which tray each colour should come from.",
     "heads": [{"head": 28, "colour_hex": "#FF0000", "type": "PLA", "name": "PLA Basic", "empty": false, "tool": 0, "ams_kind": "AMS 3H", "addressable": true}],
     "tools": []}
    """

    static func tools(_ json: String = toolsJSON) throws -> FileTools { try HubCoding.decode(FileTools.self, from: Data(json.utf8)) }
    static func trays() throws -> [LoadedTray] { try HubCoding.decode(LoadedTrays.self, from: Data(traysJSON.utf8)).trays }

    /// Nine colours and nine loaded trays, every option usable: the widest the tray screen gets on an H3C.
    static func nine() -> (FileTools, [LoadedTray]) {
        let trays = (0..<9).map { i in
            LoadedTray(slot: 28 + i, amsId: 7, slotId: i, amsKind: "AMS 3H", mappingId: 28 + i, tool: i, type: "PLA",
                       name: "Bambu PLA Basic Gradient Long Name", colourHex: String(format: "#%02X%02X40", i * 25, 255 - i * 25),
                       remainingPct: 90 - i)
        }
        let heads = trays.map { FileTools.Head(head: $0.slot, colourHex: $0.colourHex, type: "PLA", name: $0.name, empty: false,
                                               tool: $0.tool, amsKind: "AMS 3H", addressable: true) }
        let rows = (0..<9).map { i in
            FileTools.Tool(tool: i, needsColourHex: trays[i].colourHex, needsType: "PLA", suggestedHead: 28 + i,
                           heads: trays.map { FileTools.HeadOption(head: $0.slot, colourBand: $0.slot == 28 + i ? "identical" : "look",
                                                                   typeOk: true, toolOk: true) },
                           filament: i + 1, slicedForTool: i)
        }
        return (FileTools(file: "nine.gcode.3mf", toolCount: 9, headCount: 9, needsMapping: true, heads: heads, tools: rows,
                          mappingKind: FileTools.bambuTrays), trays)
    }

    /// An H3C printer document: nine tools, the TPU tool among them, one not reported yet.
    static let printerJSON = """
    {"id": "h3c", "name": "H3C", "family": "bambu", "brand": "Bambu Lab", "model": "H3C", "shape": "toolchanger",
     "tier": "full", "online": true, "state": "idle", "capabilities": [],
     "tools": [
      {"index": 0, "label": "PrintTool 1", "filament_mm": 1.75, "purpose": null, "reported": true, "mounted": true, "present": true,
       "current": 212.4, "target": 220, "nozzle_mm": 0.4, "nozzle_type": "hardened_steel", "colour_hex": "#FF0000", "filament_id": "GFA00",
       "ams_slot": {"unit": 7, "tray": 0}},
      {"index": 1, "label": "PrintTool 2", "filament_mm": 1.75, "reported": true, "mounted": false, "current": null, "target": null,
       "nozzle_mm": 0.4, "colour_hex": null},
      {"index": 7, "label": "PrintTool 8", "filament_mm": 2.85, "purpose": "TPU", "reported": false, "mounted": null,
       "current": null, "target": null},
      {"index": "not a number"}
     ]}
    """

    static func printer(model: String = "H3C", tools: [Printer.PrintTool] = []) -> Printer {
        var p = Printer(id: "h3c", name: "H3C", family: .bambu, brand: "Bambu Lab", model: model, shape: .toolchanger,
                        tier: .full, online: true, state: .idle)
        p.tools = tools
        return p
    }

    static func nineTools() -> [Printer.PrintTool] {
        (0..<9).map { (i: Int) -> Printer.PrintTool in
            let tpu = i == 7
            let current: Double? = i == 8 ? nil : 200 + Double(i)
            let target: Double = i == 0 ? 220 : 0
            let colour: String? = i == 3 ? nil : "#336699"
            return Printer.PrintTool(index: i, filamentMm: tpu ? 2.85 : 1.75, purpose: tpu ? "TPU" : nil, reported: i != 8,
                                     mounted: i == 0, current: current, target: target,
                                     nozzleMm: 0.4, nozzleType: "hardened_steel", colourHex: colour)
        }
    }
}

// MARK: - Decoding

final class H3CDecodingTests: XCTestCase {
    /// MUTATION: drop any of the new keys from `FileTools`' decoder; the matching assertion goes red.
    func testTheTrayToolsShapeDecodes() throws {
        let t = try H3CFixtures.tools()
        XCTAssertTrue(t.isTrayMapping)
        XCTAssertEqual(t.mappingKind, "bambu_trays")
        XCTAssertEqual(t.heads.map(\.head), [28, 29, 30, 31, 40])
        XCTAssertEqual(t.heads[0].tool, 0)
        XCTAssertEqual(t.heads[0].amsKind, "AMS 3H")
        XCTAssertEqual(t.heads[4].addressable, false)
        XCTAssertNil(t.heads[4].tool)
        XCTAssertEqual(t.tools.map(\.filament), [1, 2, 4])
        XCTAssertEqual(t.tools.map(\.filamentNumber), [1, 2, 4])
        XCTAssertEqual(t.tools[1].slicedForTool, 1)
        XCTAssertEqual(t.tools[0].suggestionBasis, "chosen_when_sliced")
        XCTAssertEqual(t.tools[0].heads[2].typeOk, false)
        XCTAssertEqual(t.tools[0].heads[1].toolOk, false)
        XCTAssertEqual(t.tools[0].heads[3].colourBand, "near")
        XCTAssertNil(t.tools[1].heads[4].colourBand, "null band is nil, not a string")
        XCTAssertNil(t.note)
    }

    func testTheNoteShapeDecodesWithNoRows() throws {
        let t = try H3CFixtures.tools(H3CFixtures.noteJSON)
        XCTAssertTrue(t.isTrayMapping)
        XCTAssertTrue(t.tools.isEmpty)
        XCTAssertEqual(t.note?.hasPrefix("PrinterPilot did not slice this file"), true)
    }

    /// A shape nobody expected still decodes: wrong types cost the field, never the answer.
    func testAnUnknownShapeDoesNotThrow() throws {
        let odd = #"{"file": 3, "needs_mapping": "yes", "mapping_kind": 7, "note": [], "heads": {"a": 1}, "tools": "none", "extra": {"x": [1]}}"#
        let t = try H3CFixtures.tools(odd)
        XCTAssertFalse(t.isTrayMapping)
        XCTAssertFalse(t.needsMapping)
        XCTAssertTrue(t.tools.isEmpty)
        XCTAssertNil(t.note)
        // An older U1 answer has none of the new keys, and is not tray mode.
        let u1 = try H3CFixtures.tools(ColourMapTests.fixtureJSON)
        XCTAssertFalse(u1.isTrayMapping)
        XCTAssertNil(u1.tools[0].filament)
        XCTAssertEqual(u1.tools[0].filamentNumber, 1, "tool + 1 when the hub did not say")
    }

    func testTheTraysAnswerDecodesAndDropsOnlyAnUnreadableTray() throws {
        let trays = try H3CFixtures.trays()
        XCTAssertEqual(trays.map(\.slot), [28, 29, 30], "the garbage row is dropped, the list is kept")
        XCTAssertEqual(trays[0].placeLabel, "AMS 4, slot 1")
        XCTAssertEqual(trays[0].remainingPct, 80)
        XCTAssertNil(trays[1].remainingPct)
        XCTAssertEqual(trays[2].filamentId, "GFG02")
        XCTAssertEqual(LoadedTray(slot: 12).placeLabel, "Tray 12", "no AMS numbers: the hub's own slot number")
    }

    /// MEASURED on the real H3C: its AMS 3H rack is `ams_id` 32, so the hub keys tray 4 as slot 516 and working the name out
    /// here gives "AMS 33, slot 5". The hub now names it. MUTATION: drop the `label` branch of `placeLabel`, `Slot.placeName`,
    /// or the decoding of `label`, and the user's rows read "Slot 516" / "AMS 33" again.
    func testTheHubsOwnSlotNameWinsOnTrayAndFilamentRows() throws {
        let trays = try HubCoding.decode(LoadedTrays.self, from: Data(#"""
        {"trays": [{"slot": 516, "ams_id": 32, "slot_id": 4, "label": "AMS 1, slot 5", "type": "PLA"},
                   {"slot": 517, "ams_id": 32, "slot_id": 5, "type": "ABS"}]}
        """#.utf8)).trays
        XCTAssertEqual(trays[0].placeLabel, "AMS 1, slot 5")
        XCTAssertEqual(trays[1].placeLabel, "AMS 33, slot 6", "an older hub with no label: the old rule")
        let f = try HubCoding.decode(PrinterFilament.self, from: Data(#"""
        {"printer_id": "bambu-h3c", "slots": [
          {"slot": 516, "label": "AMS 1, slot 5", "reel": null, "can_adopt": true, "loaded": {"type": "PLA"}},
          {"slot": 517, "reel": null, "can_adopt": true, "loaded": {"type": "ABS"}}]}
        """#.utf8))
        // The fallback counts from 1, as the Filament section's slot rows do (`Slot.placeName`).
        XCTAssertEqual(f.rows.map(\.placeName), ["AMS 1, slot 5", "Slot 518"])
        let p = try HubCoding.decode(Printer.Material.self, from: Data(#"""
        {"slot": 516, "label": "AMS 1, slot 5", "active": false}
        """#.utf8))
        XCTAssertEqual(p.label, "AMS 1, slot 5")
    }

    /// MUTATION: drop `tools` from `Printer.init(from:)`; or decode a null temperature as 0.
    func testThePrinterDecodesItsToolsAndANullTemperatureIsNotZero() throws {
        let p = try HubCoding.decode(Printer.self, from: Data(H3CFixtures.printerJSON.utf8))
        XCTAssertEqual(p.tools.map(\.index), [0, 1, 7], "the unreadable row is dropped, the printer is kept")
        XCTAssertEqual(p.tools[0].current, 212.4)
        XCTAssertEqual(p.tools[0].mounted, true)
        XCTAssertEqual(p.tools[0].amsSlot?.unit, 7)
        XCTAssertEqual(p.tools[0].nozzleType, "hardened_steel")
        XCTAssertNil(p.tools[1].current, "null is not reported, never 0")
        XCTAssertNil(p.tools[1].target)
        XCTAssertEqual(p.tools[2].purpose, "TPU")
        XCTAssertEqual(p.tools[2].reported, false)
        XCTAssertEqual(PrintToolsCard.temperature(p.tools[1]), "—")
        XCTAssertEqual(PrintToolsCard.temperature(p.tools[0]), "212° / 220°")
        XCTAssertEqual(PrintToolsCard.purpose(p.tools[2]), "TPU 2.85 mm")
        XCTAssertEqual(PrintToolsCard.nozzle(p.tools[0]), "0.4 mm hardened steel")
        XCTAssertEqual(p.tools[0].title, "PrintTool 1")
        // Every other printer has none.
        let plain = try HubCoding.decode(Printer.self, from: Data(#"{"id":"a1","name":"A1","family":"bambu","shape":"bedslinger","tier":"full","online":true,"state":"idle"}"#.utf8))
        XCTAssertTrue(plain.tools.isEmpty)
    }

    /// MUTATION: drop the H3C line from `maxNozzle`.
    func testNozzleMaximum() {
        XCTAssertEqual(PrinterRules.maxNozzle(H3CFixtures.printer(model: "H3C")), 350)
        XCTAssertEqual(PrinterRules.maxNozzle(H3CFixtures.printer(model: "Bambu Lab h3c")), 350, "case-insensitive")
        XCTAssertEqual(PrinterRules.maxNozzle(H3CFixtures.printer(model: "SV08 Max")), 310)
        XCTAssertEqual(PrinterRules.maxNozzle(H3CFixtures.printer(model: "A1")), 300)
    }

    /// MUTATION: drop the H3C branch from `maxBed` -> red. The H3C's bed goes to 120 (`printer_limits.json`, the Mac app's
    /// `bed_max_for`); the iPhone editor used to stop at 110.
    func testBedMaximum() {
        XCTAssertEqual(PrinterRules.maxBed(H3CFixtures.printer(model: "H3C")), 120)
        XCTAssertEqual(PrinterRules.maxBed(H3CFixtures.printer(model: "Bambu Lab h3c")), 120, "case-insensitive")
        XCTAssertEqual(PrinterRules.maxBed(H3CFixtures.printer(model: "SV08 Max")), 110)
        XCTAssertEqual(PrinterRules.maxBed(H3CFixtures.printer(model: "A1")), 110)
    }
}

// MARK: - The wire

final class H3CQueueStartRequestTests: XCTestCase {
    private func json(_ r: QueueStartRequest) throws -> [String: Any] {
        try XCTUnwrap(JSONSerialization.jsonObject(with: HubCoding.makeEncoder().encode(r)) as? [String: Any])
    }

    /// THE PLAIN START IS UNCHANGED: exactly the two keys it always had.
    /// MUTATION: give `mappingConfirmed` (or either other new field) a non-nil default.
    func testThePlainStartCarriesNoNewKey() throws {
        let plain = try json(QueueStartRequest(printer: "core-one", sendAnyway: false))
        XCTAssertEqual(Set(plain.keys), ["printer", "send_anyway"])
        let anyway = try json(QueueStartRequest(printer: nil, sendAnyway: true))
        XCTAssertEqual(Set(anyway.keys), ["send_anyway"])
        let bytes = String(decoding: try HubCoding.makeEncoder().encode(QueueStartRequest(printer: "p", sendAnyway: false)), as: UTF8.self)
        XCTAssertFalse(bytes.contains("tray") || bytes.contains("mapping") || bytes.contains("colour"), bytes)
    }

    func testTheMappedStartCarriesTheTraysByFilamentNumber() throws {
        let m = try json(.mapped(printer: "h3c", sendAnyway: true, trays: ["1": 28, "4": 30], allowColourMismatch: true))
        XCTAssertEqual(m["printer"] as? String, "h3c")
        XCTAssertEqual(m["send_anyway"] as? Bool, true)
        XCTAssertEqual(m["mapping_confirmed"] as? Bool, true)
        XCTAssertEqual(m["allow_colour_mismatch"] as? Bool, true)
        XCTAssertEqual(m["trays"] as? [String: Int], ["1": 28, "4": 30])
        let no = try json(.mapped(printer: "h3c", sendAnyway: false, trays: ["1": 28], allowColourMismatch: false))
        XCTAssertEqual(no["allow_colour_mismatch"] as? Bool, false, "said, not omitted")
    }

    /// MUTATION: drop the new keys from `queueResult`'s `Words`.
    func testATrayRefusalCarriesItsFlags() {
        let body = #"{"reason":"Filament 2 was sliced as #FF0000 and the tray chosen holds #00FF00.","fix":"Choose the matching tray, or say to use this colour anyway.","filament":2,"slot":29,"colour_mismatch":true}"#
        XCTAssertThrowsError(try HTTPHubClient.queueResult(status: 422, data: Data(body.utf8))) { e in
            let f = e as? QueueFailure
            XCTAssertEqual(f?.colourMismatch, true)
            XCTAssertEqual(f?.needsTrayConfirmation, false)
            XCTAssertEqual(f?.filament, 2)
            XCTAssertEqual(f?.slot, 29)
            XCTAssertEqual(f?.reason.hasPrefix("Filament 2"), true)
        }
        let confirm = #"{"reason":"Which tray each colour of Dragon comes from has not been confirmed.","fix":"Check the trays for each colour, then start it again.","needs_tray_confirmation":true}"#
        XCTAssertThrowsError(try HTTPHubClient.queueResult(status: 422, data: Data(confirm.utf8))) { e in
            XCTAssertEqual((e as? QueueFailure)?.needsTrayConfirmation, true)
            XCTAssertEqual((e as? QueueFailure)?.colourMismatch, false)
        }
        XCTAssertThrowsError(try HTTPHubClient.queueResult(status: 507, data: Data(#"{"reason":"Full.","fix":"Free space."}"#.utf8))) { e in
            XCTAssertEqual((e as? QueueFailure)?.needsTrayConfirmation, false)
            XCTAssertEqual((e as? QueueFailure)?.colourMismatch, false)
        }
    }

    /// The new routes reach the hub with the right paths, and the mapped start sends its keys.
    func testTheRoutesMatchTheContract() async throws {
        StubURLProtocol.reset()
        StubURLProtocol.handler = { req, _ in
            switch (req.httpMethod ?? "", req.url?.path ?? "") {
            case ("GET", "/v1/queue/e1/tools"): return .init(200, H3CFixtures.toolsJSON)
            case ("GET", "/v1/printers/h3c/trays"): return .init(200, H3CFixtures.traysJSON)
            case ("POST", "/v1/queue/e1/start"):
                return .init(202, #"{"entry_id":"e1","printer_id":"h3c","printer_name":"H3C","file_name":"f","state":"uploading","sent_bytes":0,"total_bytes":5}"#)
            default: return .init(500)
            }
        }
        let c = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
        let t = try await c.queueTools(id: "e1", printerId: "h3c")
        XCTAssertTrue(t.isTrayMapping)
        XCTAssertEqual(StubURLProtocol.seen.last?.request.url?.query, "printer=h3c")
        let trays = try await c.printerTrays(printerId: "h3c")
        XCTAssertEqual(trays.count, 3)
        _ = try await c.startQueuedMapped(id: "e1", .mapped(printer: "h3c", sendAnyway: false, trays: ["1": 28], allowColourMismatch: false))
        let sent = StubURLProtocol.json(StubURLProtocol.seen.last?.body)
        XCTAssertEqual(sent["mapping_confirmed"] as? Bool, true)
        XCTAssertEqual(sent["trays"] as? [String: Int], ["1": 28])
    }

    /// MUTATION: send `trays` unconditionally, or never.
    func testASliceCarriesTraysOnlyWhenSet() throws {
        var r = SliceRequest(modelPath: "/m.3mf", printerId: "h3c", vendor: nil, machine: "M", process: "P", filament: "F", overrides: [:])
        let plain = try XCTUnwrap(JSONSerialization.jsonObject(with: r.body()) as? [String: Any])
        XCTAssertNil(plain["trays"])
        r.trays = [28, 30]
        let mapped = try XCTUnwrap(JSONSerialization.jsonObject(with: r.body()) as? [String: Any])
        XCTAssertEqual(mapped["trays"] as? [Int], [28, 30])
    }
}

// MARK: - The tray screen's logic

@MainActor
final class H3CColourMapModelTests: XCTestCase {
    private func model() throws -> ColourMapModel { ColourMapModel(tools: try H3CFixtures.tools(), trays: try H3CFixtures.trays()) }

    /// MUTATION: key `trayChoice` by `tool` instead of `filament`; the "4" key turns into "3".
    func testTheChoiceIsKeyedByFilamentNumber() throws {
        let m = try model()
        XCTAssertTrue(m.isTrayMode)
        XCTAssertEqual(m.chosenHead(for: 0), 28, "the tray chosen when slicing is pre-selected")
        XCTAssertEqual(m.chosenHead(for: 1), 29)
        // Colour 3's suggestion (tray 30) now holds PETG: the hub would refuse it, so it is NOT pre-selected.
        XCTAssertNil(m.chosenHead(for: 3))
        XCTAssertNil(m.trayChoice)
        XCTAssertFalse(m.canStart)
        m.select(head: 40, for: 3)
        XCTAssertNil(m.chosenHead(for: 3), "tray 40 is not addressable")

        var t = try H3CFixtures.tools()
        t.tools[2].heads[3].toolOk = true            // tray 31 can print colour 3 (filament 4)
        let ok = ColourMapModel(tools: t, trays: [])
        ok.select(head: 31, for: 3)
        XCTAssertTrue(ok.canStart)
        XCTAssertEqual(ok.trayChoice, ["1": 28, "2": 29, "4": 31])
    }

    /// MUTATION: make `unavailableReason` return nil for any one of the three reasons.
    func testOptionsTheHubWouldRefuseAreShownButNotSelectable() throws {
        let m = try model()
        let row0 = m.rows[0], row2 = m.rows[2]
        XCTAssertEqual(m.unavailableReason(head: 30, for: row0), "Material doesn't match: PLA needed, PETG loaded")
        XCTAssertEqual(m.unavailableReason(head: 29, for: row0), "Feeds PrintTool 2; this colour was sliced for PrintTool 1")
        XCTAssertEqual(m.unavailableReason(head: 28, for: row2), "Feeds PrintTool 1; this colour was sliced for PrintTool 3")
        XCTAssertNotNil(m.unavailableReason(head: 40, for: row0), "not addressable")
        XCTAssertNil(m.unavailableReason(head: 28, for: row0))
        XCTAssertEqual(m.headNumbers(for: row0), [28, 29, 30, 31, 40], "every loaded tray is listed")
        m.select(head: 29, for: 0)
        XCTAssertEqual(m.chosenHead(for: 0), 28, "a refused option cannot be chosen")
        // A Klipper head screen is untouched by any of this.
        let u1 = ColourMapModel(tools: try H3CFixtures.tools(ColourMapTests.fixtureJSON))
        XCTAssertFalse(u1.isTrayMode)
        XCTAssertNil(u1.unavailableReason(head: 2, for: u1.rows[0]))
    }

    /// The colour mismatch is detected from the hub's band, and null counts as a mismatch.
    /// MUTATION: treat a nil band as a match, or put `same_family` in the OK set.
    func testAColourMismatchIsDetectedAndNamed() throws {
        let (nine, trays) = H3CFixtures.nine()
        let m = ColourMapModel(tools: nine, trays: trays)
        XCTAssertTrue(m.colourMismatches.isEmpty)
        XCTAssertNil(m.colourMismatchQuestion)
        XCTAssertEqual(m.trayChoice?["1"], 28)
        XCTAssertEqual(m.trayChoice?.count, 9)
        m.select(head: 30, for: 1)
        XCTAssertEqual(m.colourMismatches.map(\.row), [1])
        XCTAssertEqual(m.colourMismatchQuestion,
                       "Colour 2 needs \(trays[1].colourHex!) and tray AMS 8, slot 3 holds \(trays[2].colourHex!). Print with these colours anyway?")

        let t = try H3CFixtures.tools()
        let fixture = ColourMapModel(tools: t, trays: try H3CFixtures.trays())
        // Colour 2's suggestion (tray 29) is band "look": a mismatch. Colour 1's (28) is "identical": not.
        XCTAssertEqual(fixture.colourMismatches.map(\.row), [1])
        // A null band (tray 40 for colour 2) is a mismatch too, but 40 is not addressable; prove the null rule directly.
        var nullBand = t
        nullBand.tools[1].heads[4].typeOk = true
        nullBand.heads[4].addressable = true
        let n = ColourMapModel(tools: nullBand)
        n.select(head: 40, for: 1)
        XCTAssertEqual(n.chosenHead(for: 1), 40)
        XCTAssertTrue(n.colourMismatches.contains { $0.row == 1 && $0.slot == 40 })
        XCTAssertTrue(ColourMapModel.colourOKBands == ["identical", "same", "same_shade", "near"])
    }

    func testTraysAreLabelledFromTheTraysReadOrFallBack() throws {
        let m = try model()
        XCTAssertEqual(m.trayLabel(28), "AMS 4, slot 1")
        XCTAssertEqual(m.trayRemaining(28), "80% left")
        XCTAssertEqual(m.trayTool(28), "PrintTool 1")
        XCTAssertEqual(m.trayLabel(31), "Tray 31", "not in the trays read")
        let bare = ColourMapModel(tools: try H3CFixtures.tools(), trays: [])
        XCTAssertEqual(bare.trayLabel(28), "Tray 28")
        XCTAssertEqual(bare.trayTool(28), "PrintTool 1", "from the tools answer")
        XCTAssertEqual(bare.optionLabel(28), "Tray 28")
    }
}

// MARK: - Starting a queued job

/// A hub whose tools read fails the first time and works after, to prove the `needs_tray_confirmation` route.
private final class TrayStubHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    var toolsCalls = 0
    var failFirstToolsRead = true
    var plainStarts = 0
    var mapped: [QueueStartRequest] = []
    let tools: FileTools

    init(tools: FileTools) { self.tools = tools }

    func queueTools(id: String, printerId: String) async throws -> FileTools {
        toolsCalls += 1
        if failFirstToolsRead && toolsCalls == 1 { throw HubError.notFound }
        return tools
    }
    func printerTrays(printerId: String) async throws -> [LoadedTray] { throw HubError.notFound }
    func startQueued(id: String, printerId: String?, sendAnyway: Bool) async throws -> QueueTransfer {
        plainStarts += 1
        throw QueueFailure(status: 422, reason: "Which tray each colour of Dragon comes from has not been confirmed.",
                           fix: "Check the trays for each colour, then start it again.", needsTrayConfirmation: true)
    }
    func startQueuedMapped(id: String, _ request: QueueStartRequest) async throws -> QueueTransfer {
        mapped.append(request)
        throw QueueFailure(status: 422, reason: "PrinterPilot cannot start prints on H3C yet.",
                           fix: "The file was not sent. Start this job from the printer itself.")
    }
    func queue() async throws -> QueueSnapshot { throw HubError.notFound }

    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func printers() async throws -> [Printer] { [] }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { Catalogue(brands: []) }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
    func imageData(urlString: String) async throws -> Data { Data() }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func health() async throws -> HubHealth { throw HubError.notFound }
}

@MainActor
final class H3CQueueFlowTests: XCTestCase {
    private func model(_ hub: HubAPI) -> QueueModel {
        let m = QueueModel(notifier: ReadyNotifier(post: { _, _ in }), pollIntervalNanos: 1_000_000)
        m.configure(hub: hub)
        return m
    }

    /// AN H3C JOB OPENS THE TRAY SCREEN INSTEAD OF STARTING.
    /// MUTATION: start straight away in `QueueModel.start` (skip `trayQuestion`); `trayAsk` stays nil and a start is made.
    func testAnH3CJobOpensTheTraySheetAndStartsNothing() async throws {
        let hub = MockHub(ticking: false)
        await hub.setTrayMappingForTest(entry: "q-cable", tools: try H3CFixtures.tools(), printerId: "core-one", trays: try H3CFixtures.trays())
        let m = model(hub)
        await m.refresh()
        await m.start("q-cable", on: "core-one")
        let ask = try XCTUnwrap(m.trayAsk, "the tray screen is asked for")
        XCTAssertEqual(ask.entryId, "q-cable")
        XCTAssertEqual(ask.printerId, "core-one")
        XCTAssertEqual(ask.trays.map(\.slot), [28, 29, 30], "the labels read came with it")
        XCTAssertFalse(ask.sendAnyway)
        let starts = await hub.startCalls
        XCTAssertTrue(starts.isEmpty, "nothing was started")
        XCTAssertNil(m.transfers["q-cable"])
        XCTAssertFalse(m.starting.contains("q-cable"), "the busy state ends")

        // The sheet's Start sends the mapped body, and the transfer is followed as an ordinary start's.
        let refusal = await m.startMapped(ask, trays: ["1": 28, "2": 29, "4": 31], allowColourMismatch: true)
        XCTAssertNil(refusal)
        let calls = await hub.mappedStartCalls
        let req = try XCTUnwrap(calls.last?.request)
        XCTAssertEqual(req.mappingConfirmed, true)
        XCTAssertEqual(req.trays, ["1": 28, "2": 29, "4": 31])
        XCTAssertEqual(req.allowColourMismatch, true)
        XCTAssertEqual(req.printer, "core-one")
        XCTAssertEqual(req.sendAnyway, false)
        XCTAssertNotNil(m.transfers["q-cable"])
    }

    /// A NON-H3C JOB STARTS EXACTLY AS BEFORE (one read-only tools read first).
    func testAnOrdinaryJobStartsAsBefore() async throws {
        let hub = MockHub(ticking: false)
        let m = model(hub)
        await m.refresh()
        await m.start("q-cable", on: "core-one")
        XCTAssertNil(m.trayAsk)
        XCTAssertNil(m.startProblems["q-cable"])
        let starts = await hub.startCalls
        XCTAssertEqual(starts, ["q-cable"])
        let mapped = await hub.mappedStartCalls
        XCTAssertTrue(mapped.isEmpty)
        let reads = await hub.queueToolsCalls
        XCTAssertEqual(reads, ["q-cable"])
        XCTAssertNotNil(m.transfers["q-cable"])
    }

    /// A refusal inside the sheet comes back in the hub's words, with the colour flag; the sheet stays open (non-nil).
    func testARefusalInTheSheetIsTheHubsWordsAndMayBeAColourMismatch() async throws {
        let hub = MockHub(ticking: false)
        await hub.setTrayMappingForTest(entry: "q-cable", tools: try H3CFixtures.tools(), printerId: "core-one", trays: nil)
        await hub.setMappedStartRefusalsForTest([
            QueueFailure(status: 422, reason: "Filament 2 was sliced as #FF0000 and the tray chosen holds #00FF00.",
                         fix: "Choose the matching tray, or say to use this colour anyway.", colourMismatch: true, filament: 2, slot: 29),
        ])
        let m = model(hub)
        await m.refresh()
        await m.start("q-cable", on: "core-one")
        let ask = try XCTUnwrap(m.trayAsk)
        XCTAssertTrue(ask.trays.isEmpty, "the trays read failed: labels fall back, the question is still asked")
        let first = await m.startMapped(ask, trays: ["1": 28, "2": 29, "4": 31], allowColourMismatch: false)
        let refusal = try XCTUnwrap(first)
        XCTAssertTrue(refusal.colourMismatch)
        XCTAssertEqual(refusal.message, "Filament 2 was sliced as #FF0000 and the tray chosen holds #00FF00. Choose the matching tray, or say to use this colour anyway.")
        XCTAssertNil(m.transfers["q-cable"])
        // Said again with the yes: it goes.
        let second = await m.startMapped(ask, trays: ["1": 28, "2": 29, "4": 31], allowColourMismatch: true)
        XCTAssertNil(second)
    }

    /// AN ORDINARY START REFUSED WITH `needs_tray_confirmation` OPENS THE SHEET, never a dead end.
    /// MUTATION: drop the `needsTrayConfirmation` branch in `start`'s catch.
    func testANeedsTrayConfirmationRefusalOpensTheSheet() async throws {
        let stub = TrayStubHub(tools: try H3CFixtures.tools())
        let m = model(stub)
        await m.start("e1", on: "h3c")
        XCTAssertEqual(stub.plainStarts, 1, "the first tools read failed, so it started the ordinary way")
        XCTAssertEqual(stub.toolsCalls, 2, "and asked again when the hub said trays were needed")
        XCTAssertNotNil(m.trayAsk)
        XCTAssertNil(m.startProblems["e1"], "no refusal is left on the card: the sheet is the answer")
        // The withheld start capability is refused in plain words, inside the sheet.
        let refusal = await m.startMapped(try XCTUnwrap(m.trayAsk), trays: ["1": 28], allowColourMismatch: false)
        XCTAssertEqual(refusal?.message, "PrinterPilot cannot start prints on H3C yet. The file was not sent. Start this job from the printer itself.")
        XCTAssertEqual(refusal?.colourMismatch, false)
    }
}

// MARK: - Slicing directly for an H3C

@MainActor
final class H3CSliceTraysTests: XCTestCase {
    private func flow(engine: String?, trays: [LoadedTray]?) async throws -> (SliceFlowModel, MockHub) {
        let hub = MockHub(ticking: false)
        await hub.setSlicerEngineForTest(engine, printerId: "u1")
        await hub.setTrayMappingForTest(entry: "-", tools: nil, printerId: "u1", trays: trays)
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: "/Users/alex/Desktop/benchy.3mf", name: "benchy.3mf", hubProvider: { hub },
                               printersProvider: { printers }, preferredPrinter: "u1", pollInterval: 0, maxMisses: 3, pause: { _ in })
        await m.start()
        return (m, hub)
    }

    /// MUTATION: drop `request.trays = sendableTrays` in `slice()`, or send trays for an Orca printer.
    func testABambuStudioPrinterSlicesWithTheChosenTrays() async throws {
        let (m, hub) = try await flow(engine: "bambu_studio", trays: try H3CFixtures.trays())
        XCTAssertTrue(m.needsTrays)
        XCTAssertEqual(m.trayColourCount, 1)
        XCTAssertEqual(m.trayPick(forColour: 0), 28, "colour 1 starts on the first loaded tray")
        XCTAssertNil(m.cannotSliceReason)
        m.chooseTray(30, forColour: 0)
        await m.slice(); await m.waitUntilSettled()
        let sent = await hub.sliceCalls.last
        XCTAssertEqual(try XCTUnwrap(sent).trays, [30])
    }

    func testAnOrcaPrinterSendsNoTrays() async throws {
        let (m, hub) = try await flow(engine: nil, trays: try H3CFixtures.trays())
        XCTAssertFalse(m.needsTrays)
        await m.slice(); await m.waitUntilSettled()
        let sent = await hub.sliceCalls.last
        XCTAssertNil(try XCTUnwrap(sent).trays)
        XCTAssertNil(try XCTUnwrap(JSONSerialization.jsonObject(with: try XCTUnwrap(sent).body()) as? [String: Any])["trays"])
    }

    /// The trays read failed: one line says so and Slice stays off. MUTATION: drop `traysReason` from `cannotSliceReason`.
    func testAFailedTraysReadKeepsSliceOffAndSaysWhy() async throws {
        let (m, hub) = try await flow(engine: "bambu_studio", trays: nil)
        XCTAssertTrue(m.needsTrays)
        XCTAssertEqual(m.cannotSliceReason?.hasPrefix("Couldn't read which reels are loaded"), true, m.cannotSliceReason ?? "")
        let before = await hub.sliceCalls.count
        await m.slice()
        let after = await hub.sliceCalls.count
        XCTAssertEqual(after, before, "nothing is sliced")
    }

    func testEveryColourNeedsATray() async throws {
        let (m, _) = try await flow(engine: "bambu_studio", trays: try H3CFixtures.trays())
        m.chooseTray(nil, forColour: 0)
        XCTAssertEqual(m.cannotSliceReason, "Choose a tray for every colour.")
        XCTAssertNil(m.sendableTrays)
        let untold = LoadedTray(slot: 5, tool: nil, type: "PLA")
        XCTAssertNotNil(SliceFlowModel.trayUnavailable(untold), "a tray whose PrintTool is unknown cannot be picked")
    }
}

// MARK: - Laid out at iPhone SE width

@MainActor
final class H3CLayoutTests: XCTestCase {
    private let se = CGSize(width: 320, height: 2600)

    private func app() -> AppModel {
        AppModel(settings: HubSettings(), arguments: ["--mockhub"], pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                 identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
    }

    private func assertInside(_ f: HostedUI.Found, file: StaticString = #filePath, line: UInt = #line) {
        XCTAssertGreaterThanOrEqual(f.frame.minX, -0.5, f.identifier, file: file, line: line)
        XCTAssertLessThanOrEqual(f.frame.maxX, se.width + 0.5, f.identifier, file: file, line: line)
    }

    /// Nine colours, one picker open on nine trays, at 320 points: every row and every option is laid out inside the
    /// screen at a usable width, and Start is reachable.
    /// MUTATION: lay a row's two halves out without wrapping room (e.g. `.fixedSize()` on the row), or drop the probes.
    func testTheTraySheetWithNineColoursFitsAnSE() async {
        let (nine, trays) = H3CFixtures.nine()
        let sheet = ColourMapSheet(trayTools: nine, trays: trays, picture: .queued("e1"), openRow: 0) { _, _ in nil }
        let found = await HostedUI.identifiers(in: sheet.environmentObject(app()), size: se, wait: 1.5)
        let rows = found.filter { $0.identifier.hasPrefix("colourRow-") }
        XCTAssertEqual(Set(rows.map(\.identifier)).count, 9, "\(HostedUI.ids(found).sorted())")
        let options = found.filter { $0.identifier.hasPrefix("colourHead-0-") }
        XCTAssertEqual(Set(options.map(\.identifier)).count, 9, "every tray is an option")
        for f in rows + options {
            assertInside(f)
            XCTAssertGreaterThan(f.frame.width, 200, "\(f.identifier) is not squeezed: \(f.frame)")
        }
        XCTAssertTrue(HostedUI.ids(found).contains("colourMapStart"))
    }

    func testTheNoteShowsAndThereIsNoStart() async throws {
        let sheet = ColourMapSheet(trayTools: try H3CFixtures.tools(H3CFixtures.noteJSON), trays: [], picture: .queued("e1")) { _, _ in nil }
        let ids = HostedUI.ids(await HostedUI.identifiers(in: sheet.environmentObject(app()), size: se, wait: 1.2))
        XCTAssertTrue(ids.contains("colourMapNote"))
        XCTAssertFalse(ids.contains("colourMapStart"), "no choice can be sent, so no Start")
    }

    /// Nine PrintTools at 320 points: three to a row, every cell inside the screen and wide enough to read.
    /// MUTATION: lay the cells out in one HStack; each is then about 25 points wide.
    func testThePrintToolsCardWithNineToolsFitsAnSE() async {
        let card = PrintToolsCard(printer: H3CFixtures.printer(tools: H3CFixtures.nineTools())).padding(Theme.pad)
        let found = await HostedUI.identifiers(in: card, size: se, wait: 1.0)
        let cells = found.filter { $0.identifier.hasPrefix("printTool-") }
        XCTAssertEqual(Set(cells.map(\.identifier)).count, 9, "\(HostedUI.ids(found).sorted())")
        for f in cells {
            assertInside(f)
            XCTAssertGreaterThan(f.frame.width, 70, "\(f.identifier) is not squeezed: \(f.frame)")
        }
    }

    /// Nine reels wrap instead of running off the card. MUTATION: drop the wrapping branch in `MaterialsStrip`.
    func testNineSwatchesWrapInsideAnSE() async {
        var p = H3CFixtures.printer()
        p.materials = (0..<9).map { Printer.Material(slot: FlexString("\(28 + $0)"), tool: $0, colourHex: "#FF0000", type: "PLA",
                                                     name: nil, remainingPct: 80, active: $0 == 0) }
        let found = await HostedUI.identifiers(in: MaterialsStrip(printer: p).padding(Theme.pad), size: se, wait: 1.0)
        let swatches = found.filter { $0.identifier.hasPrefix("materialSwatch-") }
        XCTAssertEqual(Set(swatches.map(\.identifier)).count, 9, "every swatch is on screen: \(HostedUI.ids(found).sorted())")
        swatches.forEach { assertInside($0) }
    }

    /// Nine nozzle tiles and the bed: three to a row. MUTATION: drop the grid branch in `PrinterStatusSection.temps`.
    func testNineNozzleTilesAreNotCramped() async {
        var p = H3CFixtures.printer(tools: H3CFixtures.nineTools())
        p.temps = Printer.Temps(nozzles: (0..<9).map { Printer.Nozzle(id: FlexString("tool\($0)"), current: 200, target: 210) },
                                bed: Printer.Heater(current: 60, target: 60), chamber: nil)
        let found = await HostedUI.identifiers(in: PrinterStatusSection(printer: p).padding(Theme.pad).environmentObject(app()),
                                               size: se, wait: 1.0)
        let tiles = found.filter { $0.identifier.hasPrefix("tempTile-") }
        XCTAssertEqual(Set(tiles.map(\.identifier)).count, 10, "\(HostedUI.ids(found).sorted())")
        XCTAssertTrue(HostedUI.ids(found).contains("tempTile-PrintTool 9"))
        for f in tiles {
            assertInside(f)
            XCTAssertGreaterThan(f.frame.width, 60, "\(f.identifier) is not squeezed: \(f.frame)")
        }
    }
}
