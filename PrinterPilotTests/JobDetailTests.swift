import XCTest
import SwiftUI
@testable import PrinterPilot

/// The job detail screen: what it shows, and above all what it does NOT show. A fact the hub never recorded must not
/// appear (not blank, not "unknown", not a default), because an app that guesses a nozzle is worse than one that is quiet.
///
/// The two JSON fixtures were produced by the hub's own `Ledger` (not typed by hand), so the keys and null-handling are the
/// real ones: `RICH` is a fully recorded print, `SPARSE` is what a print from before these fields reads back as.
final class JobDetailTests: XCTestCase {
    static let richJSON = #"""
{
 "attempt_id": "01M428YDCY05E5Z25XZ3EP2353",
 "supersedes": null,
 "started_at": "2025-07-11T03:14:01Z",
 "project_revision": null,
 "source": "imported_gcode",
 "model_ref": null,
 "gcode_sha256": null,
 "settings_sha256": null,
 "cad_engine": null,
 "printer_id": "sv08-max",
 "family": "moonraker",
 "brand": "Sovol",
 "model": "SV08 Max",
 "variant": null,
 "firmware_version": "v0.12.0",
 "nozzle_diameter": 0.4,
 "nozzle_type": "hardened_steel",
 "chamber_temp_at_start": 34.5,
 "ambient_if_known": null,
 "bed_mesh_sha256": "8bcc935e96ebdfd46fbd460a6be60863e53a0d07854d6ccf24ae01c9ef8ba142",
 "bed_mesh_status": "captured",
 "blessed_tuple": {
  "orca_version": "2.3.1",
  "profiles_version": null,
  "schema_version": null,
  "intent_map_version": null
 },
 "ended_at": "2025-07-11T14:34:01Z",
 "outcome": "cancelled_by_user",
 "usable_objects": null,
 "attempted_objects": null,
 "failure_class": "clog",
 "failure_detail": "Extruder clicking",
 "failed_at_layer": 156,
 "failed_at_height_mm": 31.2,
 "failed_at_elapsed_s": null,
 "recording_id": "sv08-max-20250711T031401",
 "superseded_by": null,
 "interventions": 1,
 "materials": [
  {
   "slot": "0",
   "type": "PETG",
   "brand": null,
   "colour": "#E8E8EC",
   "spool_id": null
  },
  {
   "slot": "1",
   "type": "PLA",
   "brand": "Polymaker",
   "colour": "#E04848",
   "spool_id": "s7"
  }
 ],
 "commands": [
  {
   "at": "2025-07-11T05:00:00Z",
   "action": "speed",
   "args": {
    "pct": 90
   },
   "approval_card_id": null,
   "state_before": "printing",
   "result": "sent (200)"
  },
  {
   "at": "2025-07-11T13:00:00Z",
   "action": "stop",
   "args": {},
   "approval_card_id": "abcd1234abcd1234",
   "state_before": "paused",
   "result": "confirm_required (428)"
  }
 ],
 "eta_predictions": [
  {
   "at": "2025-07-11T03:14:30Z",
   "predicted_finish": "2025-07-11T12:14:01Z",
   "method": "printer"
  },
  {
   "at": "2025-07-11T08:00:00Z",
   "predicted_finish": "2025-07-11T14:24:01Z",
   "method": "printer"
  }
 ],
 "intervention_log": [
  {
   "at": "2025-07-11T13:00:10Z",
   "kind": "approval"
  }
 ]
}
"""#
    static let sparseJSON = #"""
{
 "attempt_id": "01M428YDD00RNA7C76DQE8B8FF",
 "supersedes": null,
 "started_at": "2025-07-08T03:14:01Z",
 "project_revision": null,
 "source": null,
 "model_ref": null,
 "gcode_sha256": null,
 "settings_sha256": null,
 "cad_engine": null,
 "printer_id": "u1",
 "family": "u1",
 "brand": "Snapmaker",
 "model": "U1",
 "variant": null,
 "firmware_version": null,
 "nozzle_diameter": null,
 "nozzle_type": null,
 "chamber_temp_at_start": null,
 "ambient_if_known": null,
 "bed_mesh_sha256": null,
 "bed_mesh_status": "not_recorded",
 "blessed_tuple": {
  "orca_version": null,
  "profiles_version": null,
  "schema_version": null,
  "intent_map_version": null
 },
 "ended_at": "2025-07-08T05:14:01Z",
 "outcome": "unknown",
 "usable_objects": null,
 "attempted_objects": null,
 "failure_class": null,
 "failure_detail": null,
 "failed_at_layer": null,
 "failed_at_height_mm": null,
 "failed_at_elapsed_s": null,
 "recording_id": null,
 "superseded_by": null,
 "interventions": 0,
 "materials": [],
 "commands": [],
 "eta_predictions": [],
 "intervention_log": []
}
"""#

    // MARK: Helpers

    private let t0 = Date(timeIntervalSince1970: 1_790_000_000)

    private func printRun(state: String = "complete", file: String = "benchy_petg.gcode", printer: String? = "sv08-max",
                     started: Date? = nil, took: TimeInterval = 5400, flags: [Recording.Flag] = [],
                     segments: [String] = ["job-1"], open: Bool = false) -> PrintRun {
        let start = started ?? t0
        return PrintRun(printId: segments[0], file: file, startedAt: start, endedAt: open ? nil : start.addingTimeInterval(took),
                        durationS: took, state: state, frames: 10, hasVideo: false, flags: flags,
                        segments: segments.map { .init(jobId: $0, startedAt: start, endedAt: nil, frames: 1, outcome: nil) },
                        printerId: printer)
    }

    private func attempt(_ id: String = "a1", printer: String = "sv08-max", start: Date? = nil, end: Date? = nil,
                         recording: String? = nil, outcome: String? = nil, nozzle: Double? = nil, nozzleType: String? = nil,
                         materials: [LedgerAttempt.Material] = [], commands: [LedgerAttempt.Command] = [],
                         etas: [LedgerAttempt.EtaPrediction] = [], bed: String? = nil,
                         interventions: Int? = nil, log: [LedgerAttempt.Intervention]? = nil) -> LedgerAttempt {
        LedgerAttempt(attemptId: id, printerId: printer, startedAt: start ?? t0, endedAt: end, outcome: outcome,
                      nozzleDiameter: nozzle, nozzleType: nozzleType, recordingId: recording, bedMeshStatus: bed,
                      interventions: interventions, interventionLog: log, materials: materials, commands: commands,
                      etaPredictions: etas)
    }

    private func labels(_ d: JobDetail) -> [String] {
        d.sections.flatMap(\.rows).compactMap { if case .fact(let l, _) = $0 { return l } else { return nil } }
    }
    private func value(_ d: JobDetail, _ label: String) -> String? {
        for r in d.sections.flatMap(\.rows) { if case .fact(let l, let v) = r, l == label { return v } }
        return nil
    }
    private func flag(_ kind: FlagKind, _ text: String, at: TimeInterval = 100, layer: Int? = nil) -> Recording.Flag {
        .init(at: t0.addingTimeInterval(at), layer: layer, kind: kind, text: text)
    }

    // MARK: Decoding what the hub really sends

    func testTheHubsOwnRichAttemptDecodesWithEveryFactItHolds() throws {
        let a = try HubCoding.decode(LedgerAttempt.self, from: Data(Self.richJSON.utf8))
        XCTAssertEqual(a.printerId, "sv08-max")
        XCTAssertEqual(a.nozzleDiameter, 0.4)
        XCTAssertEqual(a.nozzleType, "hardened_steel")
        XCTAssertEqual(a.orcaVersion, "2.3.1")
        XCTAssertEqual(a.bedMeshStatus, "captured")
        XCTAssertEqual(a.materials.map(\.slot), ["0", "1"])
        XCTAssertEqual(a.materials[1].brand, "Polymaker")
        XCTAssertEqual(a.materials[1].spoolId, "s7")
        XCTAssertEqual(a.commands.map(\.action), ["speed", "stop"])
        XCTAssertEqual(a.commands[0].args?["pct"]?.number, 90)
        XCTAssertEqual(a.etaPredictions.count, 2)
        XCTAssertEqual(a.interventionLog?.map(\.kind), ["approval"])
        XCTAssertEqual(a.failedAtLayer, 156)
        XCTAssertEqual(a.failedAtHeightMm, 31.2)
    }

    func testAPrintFromBeforeTheFieldsReadsBackAsAbsenceNotZero() throws {
        let a = try HubCoding.decode(LedgerAttempt.self, from: Data(Self.sparseJSON.utf8))
        XCTAssertNil(a.nozzleDiameter); XCTAssertNil(a.nozzleType); XCTAssertNil(a.firmwareVersion)
        XCTAssertNil(a.chamberTempAtStart); XCTAssertNil(a.orcaVersion); XCTAssertNil(a.usableObjects)
        XCTAssertTrue(a.materials.isEmpty); XCTAssertTrue(a.etaPredictions.isEmpty)
        XCTAssertEqual(a.bedMeshStatus, "not_recorded")
    }

    func testAnOlderHubThatSendsOnlyTheInterventionCountStillDecodes() throws {
        var obj = try JSONSerialization.jsonObject(with: Data(Self.richJSON.utf8)) as! [String: Any]
        obj.removeValue(forKey: "intervention_log")
        let a = try HubCoding.decode(LedgerAttempt.self, from: try JSONSerialization.data(withJSONObject: obj))
        XCTAssertNil(a.interventionLog)
        XCTAssertEqual(a.interventions, 1)
    }

    func testOneUnreadableAttemptDoesNotTakeTheRestOfTheListWithIt() throws {
        let rich = Self.richJSON
        let list = "[\(rich), {\"attempt_id\": 7}, 12, \(Self.sparseJSON)]"
        let items = try HubCoding.decode(LossyList<LedgerAttempt>.self, from: Data(list.utf8)).items
        XCTAssertEqual(items.count, 2)
    }

    // MARK: Honest absence

    func testASparseAttemptDrawsOnlyWhatItHolds() throws {
        let a = try HubCoding.decode(LedgerAttempt.self, from: Data(Self.sparseJSON.utf8))
        let r = printRun(state: "complete", printer: "u1", started: a.startedAt, took: 7200)
        let d = JobDetailBuilder.build(run: r, attempts: [a], printerName: "Snapmaker U1")
        let ids = d.sections.map(\.id)
        XCTAssertFalse(ids.contains("filaments"), "no filaments were recorded, so there is no filaments section")
        XCTAssertFalse(ids.contains("bed"), "not_recorded is no claim either way: nothing is drawn, and certainly not a flat bed")
        XCTAssertEqual(d.section("issues")?.rows, [.note("Nothing was flagged while the hub was watching.")],
                       "a recorded, finished print with nothing in its record says exactly that and no more")
        let all = labels(d)
        for absent in ["Nozzle", "Firmware", "Chamber at the start", "Room at the start", "Parts", "First estimate",
                       "Last estimate", "Against the estimate", "Sliced with", "Came from", "Kind of failure"] {
            XCTAssertFalse(all.contains(absent), "\(absent) was never recorded and must not appear")
        }
        XCTAssertEqual(value(d, "Printer"), "Snapmaker U1")
        XCTAssertEqual(value(d, "Took"), "2h 0m")
    }

    func testNothingTheScreenSaysIsAPlaceholderWord() throws {
        for json in [Self.sparseJSON, Self.richJSON] {
            let a = try HubCoding.decode(LedgerAttempt.self, from: Data(json.utf8))
            let d = JobDetailBuilder.build(run: printRun(state: "complete"), attempts: [a], printerName: "Printer")
            for row in d.sections.flatMap(\.rows) {
                if case .fact(_, let v) = row {
                    for bad in ["unknown", "n/a", "null", "nil", "none", "--"] {
                        XCTAssertFalse(v.lowercased() == bad, "a fact row read '\(v)'")
                    }
                }
            }
        }
    }

    func testAPrintWithNoLedgerRecordStillShowsWhatTheHistoryRowKnows() {
        let r = printRun(state: "error", file: "phone_stand.gcode", flags: [flag(.error, "Heater fault", layer: 12)])
        let d = JobDetailBuilder.build(run: r, attempts: [], printerName: "SV08 Max")
        XCTAssertFalse(d.hasLedgerRecord)
        XCTAssertEqual(d.headline, "Failed")
        XCTAssertEqual(value(d, "File"), "phone_stand.gcode")
        XCTAssertEqual(value(d, "Printer"), "SV08 Max")
        XCTAssertEqual(d.sections.map(\.id), ["what", "printer", "went", "issues"])
        XCTAssertNil(value(d, "Nozzle"))
        XCTAssertNil(d.section("filaments")); XCTAssertNil(d.section("bed"))
    }

    func testAPrintWithNoLedgerRecordAndNoFlagsMakesNoClaimAboutHowItWent() {
        let d = JobDetailBuilder.build(run: printRun(), attempts: [], printerName: "SV08 Max")
        XCTAssertNil(d.section("issues"), "'nothing went wrong' is a claim, and with no record there is nothing to make it from")
    }

    // MARK: Nozzle, filaments

    func testNozzleShowsDiameterAndTypeAndAnyOneAloneAndNothingWhenNeither() {
        XCTAssertEqual(JobDetailWords.nozzle(diameter: 0.4, type: "hardened_steel"), "0.4 mm hardened steel")
        XCTAssertEqual(JobDetailWords.nozzle(diameter: 0.6, type: nil), "0.6 mm")
        XCTAssertEqual(JobDetailWords.nozzle(diameter: nil, type: "brass"), "brass")
        XCTAssertNil(JobDetailWords.nozzle(diameter: nil, type: nil))
        XCTAssertNil(JobDetailWords.nozzle(diameter: nil, type: ""))
    }

    /// A U1 with four different nozzles has no single nozzle to name, and the hub records `ambiguous` to say exactly that. The
    /// app did not decode the word, so the row was simply absent, which reads as "nobody asked".
    /// REVERT: drop the `else if` for `nozzleStatus` in `JobDetailBuilder` and every row below is nil.
    func testNozzleStatusSaysWhyThereIsNoNozzleInsteadOfDrawingNothing() throws {
        func nozzle(_ status: String?, d: Double? = nil) -> String? {
            var a = attempt(nozzle: d); a.nozzleStatus = status
            return value(JobDetailBuilder.build(run: printRun(), attempts: [a], printerName: nil), "Nozzle")
        }
        for s in ["ambiguous", "unsupported", "unreachable", "failed"] {
            XCTAssertEqual(nozzle(s), JobDetailWords.nozzleStatus(s), s)
            XCTAssertFalse(try XCTUnwrap(nozzle(s)).isEmpty)
        }
        XCTAssertEqual(nozzle("ambiguous"), "The printer gave no single nozzle to name", "said in words, and without claiming more than the hub does")
        XCTAssertFalse(try XCTUnwrap(nozzle("ambiguous")).lowercased().contains("several"), "a single-nozzle printer is also recorded as ambiguous")
        // `captured` with nothing to show, a print from before the feature, no status, and a word we do not know: no row.
        for s in ["captured", "not_recorded", nil, "something_new"] { XCTAssertNil(nozzle(s), String(describing: s)) }
        // A nozzle that WAS read is shown as itself, whatever else the status says.
        XCTAssertEqual(nozzle("ambiguous", d: 0.4), "0.4 mm")
    }

    /// `family` was declared on `LedgerAttempt`, missing from `CodingKeys` and never assigned, so it was nil on the phone and the
    /// "(per printer config)" caveat could never be drawn. This goes from the hub's wire JSON to the Nozzle row the user reads.
    /// REVERT: remove `family` from `CodingKeys` or its assignment in `init(from:)` and three assertions fail
    /// (moonraker's family, its caveat, and bambu's family). Measured: 52 pass before, 51 pass and 1 fails after,
    /// total unchanged at 52, so the signal is a real failure and not a test dying silently.
    func testFamilyIsDecodedAndTheKlipperNozzleCaveatReachesTheScreen() throws {
        func nozzleRow(family: String) throws -> (LedgerAttempt, String?) {
            let json = #"{"attempt_id":"x","printer_id":"sv08-max","started_at":"2025-07-11T03:14:01Z","family":"\#(family)","nozzle_diameter":0.4,"nozzle_type":"brass"}"#
            let a = try HubCoding.decode(LedgerAttempt.self, from: Data(json.utf8))
            let merged = try XCTUnwrap(JobDetailMatch.merged([a]))
            return (a, value(JobDetailBuilder.build(run: printRun(), attempts: [merged], printerName: nil), "Nozzle"))
        }
        let (klipper, klipperRow) = try nozzleRow(family: "moonraker")
        XCTAssertEqual(klipper.family, "moonraker")
        XCTAssertEqual(klipperRow, "0.4 mm brass (per printer config)")
        let (bambu, bambuRow) = try nozzleRow(family: "bambu")
        XCTAssertEqual(bambu.family, "bambu")
        XCTAssertEqual(bambuRow, "0.4 mm brass", "a printer that reports its own nozzle carries no caveat")
    }

    func testNozzleStatusIsDecodedFromTheHubsOwnWord() throws {
        let json = #"{"attempt_id":"x","printer_id":"u1","started_at":"2025-07-11T03:14:01Z","nozzle_status":"ambiguous","nozzle_diameter":null,"nozzle_type":null}"#
        let a = try HubCoding.decode(LedgerAttempt.self, from: Data(json.utf8))
        XCTAssertEqual(a.nozzleStatus, "ambiguous")
        XCTAssertNil(a.nozzleDiameter)
    }

    /// The first of a restarted print's attempts is the one that saw it begin, so it is the one whose nozzle story counts.
    func testARestartedPrintKeepsTheNozzleStatusOfTheAttemptThatSawItBegin() {
        var first = attempt("a1", end: t0.addingTimeInterval(100)); first.nozzleStatus = "ambiguous"
        var second = attempt("a2", start: t0.addingTimeInterval(110))
        second.nozzleStatus = "unreachable"
        XCTAssertEqual(JobDetailMatch.merged([first, second])?.nozzleStatus, "ambiguous")
    }

    // MARK: Ask why

    /// REVERT: set `askAttemptId` to nil in `JobDetailLoader.load` and the failed print loses its ask.
    @MainActor
    func testAskWhyIsOfferedForAPrintTheHubRecordedAndNotForOneItDidNot() async throws {
        let hub = MockHub(now: Date(timeIntervalSince1970: 1_790_000_000), ticking: false)
        func loader(_ printer: String, _ job: String) async throws -> JobDetailLoader {
            let run = try await hub.prints(printerId: printer).first { $0.printId == job }!
            let l = JobDetailLoader(run: run, printerName: "P", hub: hub)
            await l.load()
            return l
        }
        let failed = try await loader("u1", "u1-0416")
        XCTAssertEqual(failed.askAttemptId, "01MOCKSTAND", "the id the hub's `print` subject resolves")
        let old = try await loader("a1", "a1-0210")
        XCTAssertNil(old.askAttemptId, "no ledger record, nothing the hub could answer from, so no ask is offered")
    }

    func testTheAskIsTitledForWhatHappenedAndPlacedUnderTheStory() {
        XCTAssertEqual(JobDetailWords.askTitle(failed: true), "Ask why this print failed")
        XCTAssertEqual(JobDetailWords.askTitle(failed: false), "Ask about this print")
        XCTAssertEqual(JobDetailWords.askAfterSection(in: ["what", "went", "issues", "bed"]), "issues")
        XCTAssertEqual(JobDetailWords.askAfterSection(in: ["what", "went"]), "went")
        XCTAssertNil(JobDetailWords.askAfterSection(in: ["what"]))
        XCTAssertFalse(JobDetailWords.askSuggestions(failed: true).isEmpty)
    }

    /// The `print` subject the screen sends is the one the hub's route reads: `{"kind": "print", "id": <attempt id>}`.
    func testThePrintSubjectIsWhatTheHubsRouteExpects() {
        let j = AskWhySubject.print(attempt: "01ABC").json
        XCTAssertEqual(j["kind"] as? String, "print")
        XCTAssertEqual(j["id"] as? String, "01ABC")
    }

    func testFilamentsComeOutPerSlotWithTheirColourAndNeverAHexString() throws {
        let a = try HubCoding.decode(LedgerAttempt.self, from: Data(Self.richJSON.utf8))
        let d = JobDetailBuilder.build(run: printRun(), attempts: [a], printerName: "SV08 Max")
        let rows = d.section("filaments")!.rows
        XCTAssertEqual(rows.count, 2)
        guard case .filament(let slot, let type, let brand, let hex, let spool) = rows[1] else { return XCTFail() }
        XCTAssertEqual([slot, type, brand, hex, spool], ["1", "PLA", "Polymaker", "#E04848", "s7"])
        XCTAssertNotNil(Color(recordedHex: hex), "the colour is drawn as a colour")
        XCTAssertEqual(SwatchName.describe("#E04848"), "red")
    }

    func testAnEmptyFilamentRecordIsDroppedRatherThanDrawnAsABlankRow() {
        let a = attempt(materials: [.init(slot: "0", type: nil, brand: nil, colour: nil, spoolId: nil),
                                    .init(slot: "1", type: "PLA", brand: nil, colour: nil, spoolId: nil)])
        let d = JobDetailBuilder.build(run: printRun(), attempts: [a], printerName: nil)
        XCTAssertEqual(d.section("filaments")?.rows.count, 1)
    }

    func testABadColourValueIsNoColourNotBlack() {
        XCTAssertNil(Color(recordedHex: "not-a-colour")); XCTAssertNil(Color(recordedHex: "#12")); XCTAssertNil(Color(recordedHex: nil))
        XCTAssertNil(SwatchName.describe("zzz"))
        XCTAssertEqual(SwatchName.describe("#000000"), "black")
        XCTAssertEqual(SwatchName.describe("#FFFFFF"), "white")
    }

    // MARK: Time and the estimate

    func testEstimatedNineHoursTookElevenTwentyIsSaidAsTwoHoursTwentyLonger() {
        let etas = [LedgerAttempt.EtaPrediction(at: t0.addingTimeInterval(30), predictedFinish: t0.addingTimeInterval(9 * 3600), method: nil),
                    LedgerAttempt.EtaPrediction(at: t0.addingTimeInterval(6 * 3600), predictedFinish: t0.addingTimeInterval(11 * 3600 + 10 * 60), method: nil)]
        let r = printRun(state: "complete", took: 11 * 3600 + 20 * 60)
        let d = JobDetailBuilder.build(run: r, attempts: [attempt(etas: etas)], printerName: nil)
        XCTAssertEqual(value(d, "First estimate"), "9h 0m")
        XCTAssertEqual(value(d, "Last estimate"), "11h 10m")
        XCTAssertEqual(value(d, "Took"), "11h 20m")
        XCTAssertEqual(value(d, "Against the estimate"), "2h 20m longer than first estimated")
    }

    func testAPrintThatBeatItsEstimateAndOneThatMatchedIt() {
        func verdict(took: TimeInterval) -> String? {
            let etas = [LedgerAttempt.EtaPrediction(at: t0, predictedFinish: t0.addingTimeInterval(3600), method: nil)]
            return value(JobDetailBuilder.build(run: printRun(took: took), attempts: [attempt(etas: etas)], printerName: nil), "Against the estimate")
        }
        XCTAssertEqual(verdict(took: 2700), "15m shorter than first estimated")
        XCTAssertEqual(verdict(took: 3650), "About what was estimated")
    }

    func testAStoppedPrintGetsNoVerdictBecauseItNeverGotToTheEnd() {
        let etas = [LedgerAttempt.EtaPrediction(at: t0, predictedFinish: t0.addingTimeInterval(9 * 3600), method: nil)]
        let d = JobDetailBuilder.build(run: printRun(state: "cancelled", took: 3600), attempts: [attempt(etas: etas)], printerName: nil)
        XCTAssertEqual(value(d, "First estimate"), "9h 0m")
        XCTAssertEqual(value(d, "Ran for"), "1h 0m")
        XCTAssertNil(value(d, "Against the estimate"), "comparing one hour of a nine hour print with its estimate would be nonsense")
        XCTAssertNil(value(d, "Took"))
    }

    func testAPredictionThatLandsBeforeThePrintStartedIsBadDataAndIsIgnored() {
        let etas = [LedgerAttempt.EtaPrediction(at: t0, predictedFinish: t0.addingTimeInterval(-60), method: nil)]
        let d = JobDetailBuilder.build(run: printRun(), attempts: [attempt(etas: etas)], printerName: nil)
        XCTAssertNil(value(d, "First estimate"))
    }

    func testHundredsOfPredictionsAreSummarisedNotListed() {
        let etas = (0..<400).map { LedgerAttempt.EtaPrediction(at: t0.addingTimeInterval(Double($0) * 10),
                                                               predictedFinish: t0.addingTimeInterval(3600 + Double($0) * 0.1), method: nil) }
        let d = JobDetailBuilder.build(run: printRun(took: 4000), attempts: [attempt(etas: etas)], printerName: nil)
        XCTAssertFalse(d.sections.flatMap(\.rows).contains { if case .event = $0 { return true } else { return false } },
                       "400 predictions are not 400 rows")
        XCTAssertEqual(value(d, "First estimate"), "1h 0m")
        XCTAssertNil(value(d, "Last estimate"), "a drift of forty seconds is not a different estimate")
    }

    func testARunningPrintSaysHowLongItHasBeenRunningAndGivesNoVerdict() {
        let d = JobDetailBuilder.build(run: printRun(state: "in_progress", open: true), attempts: [], printerName: nil,
                                       now: t0.addingTimeInterval(7200))
        XCTAssertEqual(d.headline, "Printing now")
        XCTAssertEqual(value(d, "Running for"), "2h 0m")
        XCTAssertNil(value(d, "Ended"))
    }

    // MARK: Which attempt belongs to which print

    func testAnAttemptThatNamesItsRecordingBelongsToThatPrintAndNoOther() {
        let r = printRun(segments: ["job-1", "job-2"])
        let mine = attempt("mine", recording: "job-2")
        let elsewhere = attempt("else", recording: "job-99")       // same time window, different print
        XCTAssertEqual(JobDetailMatch.attempts(for: r, in: [elsewhere, mine]).map(\.attemptId), ["mine"])
    }

    func testTheNextPrintsAttemptStartingTheMomentThisOneEndsIsNotClaimed() {
        let r = printRun(took: 3600)
        let next = attempt("next", start: r.endedAt!)                // same tick: the file changed
        let inside = attempt("inside", start: t0.addingTimeInterval(5))
        XCTAssertEqual(JobDetailMatch.attempts(for: r, in: [next, inside]).map(\.attemptId), ["inside"])
    }

    func testAnAttemptWithoutARecordingIsPlacedByItsStartAndItsPrinter() {
        let r = printRun()
        XCTAssertEqual(JobDetailMatch.attempts(for: r, in: [attempt("a", start: t0.addingTimeInterval(-5))]).count, 1)
        XCTAssertEqual(JobDetailMatch.attempts(for: r, in: [attempt("early", start: t0.addingTimeInterval(-60))]).count, 0)
        XCTAssertEqual(JobDetailMatch.attempts(for: r, in: [attempt("other", printer: "u1")]).count, 0)
    }

    func testARunWithNoPrinterMatchesNothing() {
        XCTAssertTrue(JobDetailMatch.attempts(for: printRun(printer: nil), in: [attempt()]).isEmpty)
    }

    func testAHubRestartMidPrintReadsAsOnePrintWithEveryThingThatHappened() {
        let cmd1 = LedgerAttempt.Command(at: t0.addingTimeInterval(100), action: "pause", args: nil, stateBefore: nil, result: "sent (200)")
        let cmd2 = LedgerAttempt.Command(at: t0.addingTimeInterval(2000), action: "resume", args: nil, stateBefore: nil, result: "sent (200)")
        let first = attempt("first", start: t0, recording: nil, outcome: "unknown", nozzle: 0.4, nozzleType: "brass",
                            materials: [.init(slot: "0", type: "PLA", brand: nil, colour: "#FFFFFF", spoolId: nil)],
                            commands: [cmd1], bed: "captured", interventions: 1, log: [.init(at: t0.addingTimeInterval(100), kind: "approval")])
        let second = attempt("second", start: t0.addingTimeInterval(1000), end: t0.addingTimeInterval(3000), recording: "job-3",
                             outcome: "success", commands: [cmd2], bed: "unreachable", interventions: 0, log: [])
        let m = JobDetailMatch.merged([first, second])!
        XCTAssertEqual(m.attemptId, "first")
        XCTAssertEqual(m.nozzleDiameter, 0.4, "identity comes from the attempt that saw the print begin")
        XCTAssertEqual(m.materials.count, 1)
        XCTAssertEqual(m.bedMeshStatus, "captured", "the bed that counts is the one read at the start, not the restart's")
        XCTAssertEqual(m.outcome, "success", "the ending comes from the attempt that saw it end")
        XCTAssertEqual(m.endedAt, t0.addingTimeInterval(3000))
        XCTAssertEqual(m.commands.map(\.action), ["pause", "resume"])
        XCTAssertEqual(m.interventions, 1)
        XCTAssertEqual(m.interventionLog?.count, 1)
        XCTAssertNil(JobDetailMatch.merged([]))
    }

    // MARK: Issues, in the hub's own words

    func testThreePausesAndAnErrorTellTheStoryAndTheEndOfPrintFlagIsNotRepeated() {
        let flags = [flag(.pause, "printing -> paused", at: 100, layer: 40),
                     flag(.state, "paused -> printing", at: 200, layer: 40),
                     flag(.pause, "printing -> paused", at: 300, layer: 60),
                     flag(.state, "paused -> printing", at: 400, layer: 60),
                     flag(.pause, "printing -> paused", at: 500, layer: 80),
                     flag(.error, "Extruder not feeding: check the filament path", at: 600, layer: 80),
                     flag(.state, "print ended: error", at: 700, layer: 80)]
        let d = JobDetailBuilder.build(run: printRun(state: "error", flags: flags), attempts: [attempt()], printerName: nil)
        XCTAssertEqual(value(d, "Paused"), "3 times")
        XCTAssertEqual(value(d, "Errors raised"), "1")
        let events = d.section("issues")!.rows.compactMap { r -> String? in if case .event(_, let t, _) = r { return t } else { return nil } }
        XCTAssertEqual(events.count, 6, "three pauses, two resumes, one error; 'print ended' is the headline")
        XCTAssertTrue(events.contains("Extruder not feeding: check the filament path (layer 80)"), "the hub's sentence, verbatim")
        XCTAssertEqual(events.filter { $0 == "Resumed (layer 40)" }.count, 1)
        XCTAssertFalse(events.contains { $0.contains("print ended") })
    }

    // MARK: Pauses from the hub's ledger

    private func pausedRow(_ a: LedgerAttempt?, flags: [Recording.Flag] = []) -> String? {
        value(JobDetailBuilder.build(run: printRun(flags: flags), attempts: a.map { [$0] } ?? [], printerName: nil), "Paused")
    }

    func testThePausesTheHubRecordedAreSaidWithHowLongInTotal() throws {
        let json = #"{"attempt_id":"a1","printer_id":"snapmaker-u1","started_at":"2025-07-25T14:26:27Z","pauses":3,"paused_s":740}"#
        let a = try HubCoding.decode(LedgerAttempt.self, from: Data(json.utf8))
        XCTAssertEqual(a.pauses, 3); XCTAssertEqual(a.pausedS, 740)
        XCTAssertEqual(pausedRow(a), "3 times, 12 minutes in total")
    }

    func testOnePauseAnHourLongAndAShortOneAreWorded() {
        XCTAssertEqual(pausedRow(LedgerAttempt(attemptId: "a", printerId: "p", startedAt: t0, pauses: 1, pausedS: 3900)), "1 time, 1 hour 5 minutes in total")
        XCTAssertEqual(pausedRow(LedgerAttempt(attemptId: "a", printerId: "p", startedAt: t0, pauses: 2, pausedS: 7200)), "2 times, 2 hours in total")
        XCTAssertEqual(pausedRow(LedgerAttempt(attemptId: "a", printerId: "p", startedAt: t0, pauses: 1, pausedS: 33)), "1 time, under a minute in total")
    }

    func testAPrintWithNoPausesSaysNothingAboutPausesWhateverTheSource() {
        XCTAssertNil(pausedRow(LedgerAttempt(attemptId: "a", printerId: "p", startedAt: t0, pauses: 0, pausedS: 0)))
        XCTAssertNil(pausedRow(LedgerAttempt(attemptId: "a", printerId: "p", startedAt: t0)))
        XCTAssertNil(pausedRow(nil))
        XCTAssertNil(pausedRow(LedgerAttempt(attemptId: "a", printerId: "p", startedAt: t0, pauses: 0, pausedS: 500)),
                     "a length with no count is contradictory data and is not shown")
    }

    func testNoReasonIsEverInventedForAPause() {
        let said = pausedRow(LedgerAttempt(attemptId: "a", printerId: "p", startedAt: t0, pauses: 2, pausedS: 600)) ?? ""
        for word in ["because", "fault", "jam", "you paused", "by the printer", "runout"] {
            XCTAssertFalse(said.lowercased().contains(word), word)
        }
    }

    func testWithoutALedgerLengthTheRecordingsCountStillShowsAlone() {
        let flags = [flag(.pause, "printing -> paused", at: 100), flag(.pause, "printing -> paused", at: 300)]
        XCTAssertEqual(pausedRow(LedgerAttempt(attemptId: "a", printerId: "p", startedAt: t0), flags: flags), "2 times")
    }

    func testAHubRestartMidPrintAddsUpThePausesOfEveryPiece() {
        let one = LedgerAttempt(attemptId: "one", printerId: "p", startedAt: t0, pauses: 1, pausedS: 300)
        let two = LedgerAttempt(attemptId: "two", printerId: "p", startedAt: t0.addingTimeInterval(1000), pauses: 2, pausedS: 420)
        let m = JobDetailMatch.merged([one, two])!
        XCTAssertEqual(m.pauses, 3); XCTAssertEqual(m.pausedS, 720)
        XCTAssertEqual(JobDetailWords.pausedSentence(count: m.pauses, seconds: m.pausedS, flagCount: 0), "3 times, 12 minutes in total")
        XCTAssertNil(JobDetailMatch.merged([attempt("x"), attempt("y")])!.pauses, "no piece said anything: still absence, not zero")
    }

    // MARK: Why it paused, and the blind spot
    //
    // The hub now records the printer's own words, or that it sent the pause itself, and otherwise NOTHING. Most records are the
    // nothing case.

    private func pr(_ why: String?, said: String? = nil, layer: Int? = 10, at: TimeInterval = 100) -> LedgerAttempt.PauseRecord {
        .init(at: t0.addingTimeInterval(at), layer: layer, why: why, said: said)
    }
    private func events(_ d: JobDetail) -> [String] {
        d.section("issues")?.rows.compactMap { r -> String? in if case .event(_, let t, _) = r { return t } else { return nil } } ?? []
    }
    private func detail(_ log: [LedgerAttempt.PauseRecord], flags: [Recording.Flag] = []) -> JobDetail {
        let a = LedgerAttempt(attemptId: "a", printerId: "sv08-max", startedAt: t0, pauses: log.count, pausedS: Double(60 * log.count), pauseLog: log)
        return JobDetailBuilder.build(run: printRun(flags: flags), attempts: [a], printerName: nil)
    }

    func testThePauseLogTheHubSendsDecodesIncludingWhatThePrinterSaid() throws {
        let json = #"{"attempt_id":"a1","printer_id":"snapmaker-u1","started_at":"2025-07-25T14:26:27Z","pauses":1,"paused_s":300,"paused_unwatched_s":0,"paused_has_blind_spot":false,"pause_log":[{"at":"2025-07-25T15:00:00Z","ended_at":"2025-07-25T15:05:00Z","duration_s":300,"layer":40,"why":"printer","said":"extruder[1]: state: preload_fail, error: residual_filament!","unwatched_s":0}]}"#
        let a = try HubCoding.decode(LedgerAttempt.self, from: Data(json.utf8))
        XCTAssertEqual(a.pauseLog?.first?.why, "printer")
        XCTAssertEqual(a.pauseLog?.first?.said, "extruder[1]: state: preload_fail, error: residual_filament!")
        XCTAssertEqual(a.pausedHasBlindSpot, false)
    }

    /// MUTATION: make `pauseWhy` return nil (or a default reason) when every `why` is nil and this goes red.
    func testAPauseNobodyRecordedAReasonForSaysSoAndNothingMore() {
        let d = detail([pr(nil)])
        XCTAssertEqual(value(d, "Why it paused"), "The printer did not say why")
        XCTAssertEqual(events(d), ["Paused (layer 10). The printer did not say why"])
        XCTAssertEqual(JobDetailWords.pauseWhy([pr(nil), pr(nil), pr(nil)]), "The printer did not say why for any of the 3")
        for word in ["filament", "runout", "jam", "you paused", "by you", "button"] {
            XCTAssertFalse((value(d, "Why it paused") ?? "").lowercased().contains(word), word)
            XCTAssertFalse(events(d).joined().lowercased().contains(word), word)
        }
    }

    /// MUTATION: drop the `said` branch of `pauseEvent` and the printer's sentence disappears.
    func testThePrintersOwnWordsAreQuotedExactly() {
        let said = "extruder[1]: state: preload_fail, error: residual_filament!"
        let d = detail([pr("printer", said: said, layer: 57)])
        XCTAssertEqual(events(d), ["Paused (layer 57). The printer said: \u{201C}\(said)\u{201D}"])
        XCTAssertEqual(value(d, "Why it paused"), "The printer explained 1")
    }

    /// MUTATION: treat `why == "hub"` as unknown and this goes red.
    func testAPauseThisHubSentIsSaidToBeFromPrinterPilotAndNotFromYou() {
        let d = detail([pr("hub")])
        XCTAssertEqual(events(d), ["Paused from PrinterPilot (layer 10)"])
        XCTAssertEqual(value(d, "Why it paused"), "1 paused from PrinterPilot")
        XCTAssertFalse(events(d).joined().contains("you"), "the hub cannot tell the app from the assistant, so it never says 'you'")
    }

    func testMixedReasonsAreCountedEachWay() {
        let log = [pr("printer", said: "AMS lite slot 3 filament may be tangled or stuck.", at: 100), pr("hub", at: 200), pr(nil, at: 300)]
        XCTAssertEqual(JobDetailWords.pauseWhy(log), "The printer explained 1; 1 paused from PrinterPilot; the printer did not say why for 1")
    }

    func testAPrinterReasonWithNoWordsIsNotCountedAsExplained() {
        XCTAssertEqual(JobDetailWords.pauseWhy([pr("printer", said: nil)]), "The printer did not say why")
        XCTAssertEqual(JobDetailWords.pauseWhy([pr("printer", said: "")]), "The printer did not say why")
    }

    func testAnOlderHubWithNoPauseLogGetsNoWhyRowAtAll() {
        XCTAssertNil(JobDetailWords.pauseWhy(nil))
        XCTAssertNil(JobDetailWords.pauseWhy([]))
        let a = LedgerAttempt(attemptId: "a", printerId: "sv08-max", startedAt: t0, pauses: 2, pausedS: 600)
        let d = JobDetailBuilder.build(run: printRun(), attempts: [a], printerName: nil)
        XCTAssertNil(value(d, "Why it paused"), "no record to read is not the same as 'did not say'")
    }

    /// MUTATION: delete the `if !pauseLog.isEmpty { continue }` line and each pause is listed twice.
    func testTheHubsPauseRecordReplacesTheRecordingsFlagsInsteadOfDuplicatingThem() {
        let flags = [flag(.pause, "printing -> paused", at: 100, layer: 10), flag(.state, "paused -> printing", at: 160, layer: 10)]
        let withLog = events(detail([pr(nil)], flags: flags))
        XCTAssertEqual(withLog.filter { $0.hasPrefix("Paused") }.count, 1)
        XCTAssertEqual(withLog.filter { $0.hasPrefix("Resumed") }.count, 1, "resumes still come from the recording")
    }

    func testAnAttemptWithoutALogStillShowsTheRecordingsPauseFlags() {
        let flags = [flag(.pause, "printing -> paused", at: 100, layer: 10)]
        let a = LedgerAttempt(attemptId: "a", printerId: "sv08-max", startedAt: t0, pauses: 1, pausedS: 60)
        let d = JobDetailBuilder.build(run: printRun(flags: flags), attempts: [a], printerName: nil)
        XCTAssertEqual(events(d), ["Paused (layer 10)"])
    }

    func testAHubRestartMidPrintJoinsThePauseLogsInTimeOrder() {
        let one = LedgerAttempt(attemptId: "one", printerId: "p", startedAt: t0, pauses: 1, pausedS: 60, pauseLog: [pr(nil, at: 500)],
                                pausedUnwatchedS: 100, pausedHasBlindSpot: false)
        let two = LedgerAttempt(attemptId: "two", printerId: "p", startedAt: t0.addingTimeInterval(1000), pauses: 1, pausedS: 60,
                                pauseLog: [pr("hub", at: 100)], pausedUnwatchedS: 200, pausedHasBlindSpot: true)
        let m = JobDetailMatch.merged([one, two])!
        XCTAssertEqual(m.pauseLog?.map(\.why), ["hub", nil] as [String?])
        XCTAssertEqual(m.pausedUnwatchedS, 300)
        XCTAssertEqual(m.pausedHasBlindSpot, true)
        XCTAssertNil(JobDetailMatch.merged([attempt("x"), attempt("y")])!.pauseLog, "no piece sent a log: absence, not an empty log")
    }

    // The blind spot. The hub decides when it matters (see test_pause_truth.py); the clients only word it.

    /// MUTATION: ignore `blindSpot` in `pausedSentence` and the caveat disappears.
    func testAPauseThatSpansAHubBlindSpotDoesNotAssertTheFullDuration() {
        let s = JobDetailWords.pausedSentence(count: 2, seconds: 18_000, flagCount: 0, unwatchedSeconds: 2_400, blindSpot: true)
        XCTAssertEqual(s, "2 times, 5 hours in total as far as the hub could tell (it could not see the printer for 40 minutes of that)")
    }

    /// MUTATION: apply the caveat whenever `unwatchedSeconds` is non-zero (ignore the hub's verdict) and this goes red.
    func testASmallUnseenStretchTheHubDidNotFlagLeavesTheSentenceAlone() {
        XCTAssertEqual(JobDetailWords.pausedSentence(count: 1, seconds: 114_800, flagCount: 0, unwatchedSeconds: 240, blindSpot: false),
                       "1 time, 31 hours 53 minutes in total")
    }

    func testAFlaggedBlindSpotWithNothingToNameIsNotWordedAtAll() {
        XCTAssertEqual(JobDetailWords.pausedSentence(count: 1, seconds: 600, flagCount: 0, unwatchedSeconds: nil, blindSpot: true), "1 time, 10 minutes in total")
        XCTAssertEqual(JobDetailWords.pausedSentence(count: 1, seconds: 600, flagCount: 0, unwatchedSeconds: 0, blindSpot: true), "1 time, 10 minutes in total")
    }

    func testTheCaveatReachesTheScreen() {
        let a = LedgerAttempt(attemptId: "a", printerId: "sv08-max", startedAt: t0, pauses: 1, pausedS: 7_200, pausedUnwatchedS: 3_600, pausedHasBlindSpot: true)
        let d = JobDetailBuilder.build(run: printRun(), attempts: [a], printerName: nil)
        XCTAssertEqual(value(d, "Paused"), "1 time, 2 hours in total as far as the hub could tell (it could not see the printer for 1 hour of that)")
    }

    // One source for the list and the detail.

    /// MUTATION: make `pauseCount` return `flags` always and the hub's count is ignored.
    func testThePauseCountPrefersTheHubsAndFallsBackToTheRecordings() {
        XCTAssertEqual(JobDetailWords.pauseCount(hub: 3, flags: 2), 3)
        XCTAssertEqual(JobDetailWords.pauseCount(hub: nil, flags: 2), 2)
        XCTAssertEqual(JobDetailWords.pauseCount(hub: 0, flags: 2), 2, "the same fallback the detail always had")
        XCTAssertEqual(JobDetailWords.pauseCount(hub: 0, flags: 0), 0)
    }

    /// The case this exists for: the ledger fetch failed, so the detail has no attempt. It must say what the LIST row says.
    func testWithoutAnAttemptTheDetailUsesTheCountTheListRowCarried() {
        var run = printRun(flags: [flag(.pause, "printing -> paused", at: 100)])
        run.pauses = 3; run.pausedS = 720
        XCTAssertEqual(value(JobDetailBuilder.build(run: run, attempts: [], printerName: nil), "Paused"), "3 times, 12 minutes in total")
    }

    func testAStateChangeToErrorIsNotCountedAsASecondError() {
        let flags = [flag(.error, "printing -> error", at: 10), flag(.error, "Heater fault", at: 11)]
        let d = JobDetailBuilder.build(run: printRun(state: "error", flags: flags), attempts: [], printerName: nil)
        XCTAssertEqual(value(d, "Errors raised"), "1")
    }

    func testApprovalsAreCountedAndTheirCommandsReadAsWhatHappened() throws {
        let a = try HubCoding.decode(LedgerAttempt.self, from: Data(Self.richJSON.utf8))
        let d = JobDetailBuilder.build(run: printRun(), attempts: [a], printerName: nil)
        XCTAssertEqual(value(d, "Needed your approval"), "1 time")
        let events = d.section("issues")!.rows.compactMap { r -> String? in if case .event(_, let t, _) = r { return t } else { return nil } }
        XCTAssertEqual(events, ["Speed changed to 90%", "Stop sent, waited for your approval"])
    }

    func testARefusedCommandSaysSoInWordsAndASentOneSaysNothingExtra() {
        XCTAssertNil(JobDetailWords.commandOutcome("sent (200)"))
        XCTAssertEqual(JobDetailWords.commandOutcome("blocked_kill_switch (503)"), "not sent, the kill switch was on")
        XCTAssertEqual(JobDetailWords.commandOutcome("failed_offline (502)"), "not sent, the printer was offline")
        XCTAssertEqual(JobDetailWords.commandOutcome("something_new (500)"), "not sent (something new)", "a word we do not know is still visible")
        XCTAssertNil(JobDetailWords.commandOutcome(nil))
    }

    func testEveryActionTheHubCanSendHasAPlainSentence() {
        for a in ["pause", "resume", "stop", "speed", "flow", "fan", "light", "temp", "start", "calibrate", "gcode", "jog", "home",
                  "extrude", "exclude_object"] {
            let s = JobDetailWords.command(a, args: nil)
            XCTAssertFalse(s.contains("_"), "\(a) -> \(s)")
            XCTAssertNotEqual(s, JobDetailWords.humanised(a), "\(a) has its own wording")
        }
    }

    func testARecordedPrintWithNothingHappeningSaysSoAsARecordedFactOnly() {
        let d = JobDetailBuilder.build(run: printRun(), attempts: [attempt()], printerName: nil)
        XCTAssertEqual(d.section("issues")?.rows, [.note("Nothing was flagged while the hub was watching.")])
    }

    /// CHANGED, and the old assertion was `XCTAssertNil(d.section("issues"))`.
    ///
    /// Silence was the thing he complained about. A failed print with an empty flag list used to get NO section at
    /// all, so the screen he tapped into said nothing whatsoever about what happened — while the row he tapped had
    /// just shown him a flag count.
    ///
    /// The rule that produced the old assertion survives intact: **no reassurance above a failure.** It is
    /// just enforced on the WORDS now rather than by showing nothing. Each sentence is a statement about the
    /// record ("the hub recorded no reason"), never about the print ("nothing went wrong").
    ///
    /// MUTATION: point every arm of `JobDetailWords.nothingRecorded` at the `.finished` sentence. "Nothing was
    /// flagged while the hub was watching" under a Failed pill is the contradiction this guards.
    func testAFailedOrStoppedPrintWithNothingFlaggedSaysSoWithoutReassuringHim() throws {
        for state in ["error", "cancelled", "not_recorded"] {
            let d = JobDetailBuilder.build(run: printRun(state: state), attempts: [attempt()], printerName: nil)
            let rows = try XCTUnwrap(d.section("issues")?.rows, "\(state): the screen must say which kind of nothing this is")
            guard case .note(let note) = try XCTUnwrap(rows.first) else { return XCTFail("\(state): expected a note") }
            XCTAssertEqual(rows.count, 1)
            XCTAssertFalse(note.contains("Nothing was flagged"),
                           "\(state): that sentence is for a print that FINISHED; here it reads as reassurance")
            for word in ["fine", "went well", "no problems", "nothing went wrong"] {
                XCTAssertFalse(note.lowercased().contains(word), "\(state): \(note) reassures")
            }
            XCTAssertTrue(note.contains("recorded") || note.contains("didn't see"),
                          "\(state): \(note) must be a claim about the record, not about the print")
        }
    }

    /// THE EXACT SHAPE OF COMPLAINT TWO. A print the hub joined after it had already started carries ONE
    /// recorder flag, `print ended: complete` -- there was no `idle -> printing` tick to see. Put that
    /// together with a print the LEDGER has no record of (anything from before the ledger existed) and the row
    /// advertised a flag, this screen dropped it, correctly, and the `a != nil` gate on the explanatory note
    /// then withheld the one sentence that would have closed the loop. The prints with least to show were
    /// shown least.
    ///
    /// MUTATION: put `a != nil` back on the note in `JobDetailBuilder.issues`. This goes red and the tap is
    /// silent again.
    func testAPrintTheLedgerNeverRecordedStillExplainsItsOwnFlag() throws {
        let r = printRun(state: "complete", flags: [flag(.state, "print ended: complete")])
        let d = JobDetailBuilder.build(run: r, attempts: [], printerName: nil)
        XCTAssertFalse(d.hasLedgerRecord, "no attempts at all — that is the premise")
        XCTAssertEqual(d.section("issues")?.rows, [.note("Nothing was flagged while the hub was watching.")])
    }

    /// OUR OWN RECORDER NEVER FILES `printing -> complete`: `error` and `complete` are outside
    /// `ACTIVE_STATES`, so the tick that reaches them ends the job before the transition block runs. This
    /// pins the arm that exists for an older or third-party hub that DOES file it, so such a flag is dropped
    /// rather than listed as an event under a pill already reading Finished.
    ///
    /// MUTATION: delete the `case "complete", "cancelled": return nil` arm of `PrintFlags.sentence`.
    func testTheOutcomeIsNeverListedTwiceAsAnEventUnderItsOwnPill() {
        let r = printRun(state: "complete", flags: [flag(.state, "print ended: complete"),
                                                    flag(.state, "printing -> complete", at: 200)])
        let d = JobDetailBuilder.build(run: r, attempts: [attempt()], printerName: nil)
        XCTAssertEqual(d.section("issues")?.rows, [.note("Nothing was flagged while the hub was watching.")])
    }

    /// Raised in review: the ROW shows a spoken pause's own sentence, and this screen used to say only "Paused", so the
    /// row said more than the screen behind it — the same complaint the user made, one size down. `MockHubFixtures`
    /// files exactly such a pause.
    ///
    /// MUTATION: put the `.pause` arm of `JobDetailBuilder.issues` back to a flat `"Paused" + at`.
    func testAPausesOwnSentenceReachesTheScreenBehindTheRowThatShowedIt() throws {
        let r = printRun(state: "complete", flags: [
                   flag(.pause, "Paused: filament nearly out on tool 2.", at: 100, layer: 188),
                   flag(.pause, "printing -> paused", at: 200, layer: 200),
                   flag(.state, "print ended: complete", at: 300)])
        let d = JobDetailBuilder.build(run: r, attempts: [attempt()], printerName: nil)
        let events: [String] = try XCTUnwrap(d.section("issues")).rows.compactMap {
            if case .event(_, let t, _) = $0 { return t } else { return nil }
        }
        XCTAssertEqual(events, ["Paused: filament nearly out on tool 2. (layer 188)",
                                "Paused (layer 200)"],
                       "its own words when it has them; our recorder's wordless transition stays 'Paused'")
        // And the row and the screen now agree about the first one.
        XCTAssertEqual(PrintFlags.rowSummary(r)?.sentence, "Paused twice",
                       "two pauses, so the ROW counts — the sentences are here, which is the point")
    }

    /// Every shape in this list is one the hub can really file, except `printing -> error`, which is here to
    /// pin the wording an older or third-party hub would get (ours ends the job before filing it).
    ///
    /// MUTATION: in `JobDetailBuilder.issues`, send `.state` and `.error` flags back through their old raw
    /// text (`f.text`) instead of `PrintFlags.sentence`. The recorder's own log lines reach the screen.
    func testEveryEventOnTheScreenIsASentenceAndNeverTheRecordersLogLine() throws {
        let r = printRun(state: "error", flags: [
                   flag(.state, "idle -> printing", at: 10),
                   flag(.pause, "printing -> paused", at: 100, layer: 42),
                   flag(.state, "paused -> printing", at: 150),
                   flag(.state, PrintFlags.hubRestartText, at: 200),
                   flag(.error, "printing -> error", at: 300),
                   flag(.error, "Filament runout on extruder 1", at: 301),
                   flag(.state, "print ended: error", at: 400)])
        let d = JobDetailBuilder.build(run: r, attempts: [attempt()], printerName: nil)
        let events: [String] = try XCTUnwrap(d.section("issues")).rows.compactMap {
            if case .event(_, let t, _) = $0 { return t } else { return nil }
        }
        XCTAssertEqual(events, ["Started printing",
                                "Paused (layer 42)",
                                "Resumed",
                                "The hub restarted, and carried on recording this print",
                                "The printer went into an error state",
                                "Filament runout on extruder 1"])
        for e in events {
            XCTAssertFalse(e.contains(" -> "), "a raw transition reached the screen: \(e)")
            XCTAssertFalse(e.lowercased().hasPrefix("print ended"), "the outcome is the pill's job: \(e)")
        }
    }

    func testNoNothingHappenedClaimOnAPrintStillRunning() {
        let d = JobDetailBuilder.build(run: printRun(state: "in_progress", open: true), attempts: [attempt()], printerName: nil)
        XCTAssertNil(d.section("issues"), "it is not over, so 'nothing happened' cannot be said yet")
    }

    func testAnOlderHubsInterventionCountAloneIsStillSaid() {
        let d = JobDetailBuilder.build(run: printRun(), attempts: [attempt(interventions: 2)], printerName: nil)
        XCTAssertEqual(value(d, "Needed you"), "2 times")
    }

    // MARK: The result

    func testTheLedgerOnlyOverridesTheRowWhenItSaysSomethingMore() {
        func head(_ state: String, _ outcome: String?) -> String {
            JobDetailBuilder.build(run: printRun(state: state), attempts: [attempt(outcome: outcome)], printerName: nil).headline
        }
        XCTAssertEqual(head("cancelled", "cancelled_by_user"), "Cancelled by you")
        XCTAssertEqual(head("complete", "partial"), "Partly usable")
        XCTAssertEqual(head("error", "success"), "Failed", "what the printer reported wins over a looser ledger word")
        XCTAssertEqual(head("cancelled", "unknown"), "Cancelled")
        XCTAssertEqual(head("not_recorded", nil), "Result not recorded")
    }

    func testWhereAFailureStoppedAndTheHubsNoteAreShownVerbatim() throws {
        let a = try HubCoding.decode(LedgerAttempt.self, from: Data(Self.richJSON.utf8))
        let d = JobDetailBuilder.build(run: printRun(state: "cancelled"), attempts: [a], printerName: nil)
        XCTAssertEqual(value(d, "Stopped at"), "layer 156, 31.2 mm high")
        XCTAssertEqual(value(d, "Kind of failure"), "Clog")
        XCTAssertEqual(value(d, "What the hub noted"), "Extruder clicking")
    }

    // MARK: How far in a failure got, and an end learned late

    private func failedAttempt(layer: Int? = nil, elapsed: Double? = nil, endState: String? = nil, source: String? = nil) -> LedgerAttempt {
        LedgerAttempt(attemptId: "f1", printerId: "sv08-max", startedAt: t0, endedAt: nil, outcome: "failed",
                      failedAtLayer: layer, failedAtElapsedS: elapsed, endState: endState, outcomeSource: source)
    }

    /// REVERT: drop the `howFarIn` clause in `JobDetailBuilder` and the first two assertions go red.
    func testAFailureSaysHowFarInItGotAndOnlyWhatTheHubRecorded() {
        func stopped(_ a: LedgerAttempt) -> String? {
            value(JobDetailBuilder.build(run: printRun(state: "error"), attempts: [a], printerName: nil), "Stopped at")
        }
        XCTAssertEqual(stopped(failedAttempt(layer: 340, elapsed: 7312)), "layer 340, about 2 hours in")
        XCTAssertEqual(stopped(failedAttempt(elapsed: 1500)), "about 25 minutes in", "elapsed alone is still useful")
        XCTAssertEqual(stopped(failedAttempt(layer: 4)), "layer 4", "a printer with no print clock gets the layer and nothing invented")
        XCTAssertNil(stopped(failedAttempt()), "an older record has no line at all")
        XCTAssertNil(stopped(failedAttempt(elapsed: 0)), "a zero is not shown")
    }

    func testHowFarInIsWordedForAPerson() {
        XCTAssertEqual(JobDetailWords.howFarIn(30), "under a minute in")
        XCTAssertEqual(JobDetailWords.howFarIn(3600), "about 1 hour in")
        XCTAssertEqual(JobDetailWords.howFarIn(31 * 3600), "about 31 hours in")
        XCTAssertNil(JobDetailWords.howFarIn(nil)); XCTAssertNil(JobDetailWords.howFarIn(-5))
    }

    /// REVERT: drop the `late` clause in `JobDetailBuilder` and the headlines read "Result not recorded" again.
    func testAnEndTheHubMissedButThePrinterLaterConfirmedIsSaidAsLearnedLate() {
        func head(_ state: String, _ end: String?, _ src: String?) -> String {
            JobDetailBuilder.build(run: printRun(state: state), attempts: [failedAttempt(endState: end, source: src)], printerName: nil).headline
        }
        XCTAssertEqual(head("not_recorded", "complete", "reconciled"), "Finished (confirmed later)")
        XCTAssertEqual(head("not_recorded", "cancelled", "reconciled"), "Cancelled (confirmed later)")
        XCTAssertEqual(head("not_recorded", "error", "reconciled"), "Failed (confirmed later)")
        XCTAssertEqual(head("not_recorded", nil, "not_observed"), "Result not recorded", "nothing was learned, so nothing is claimed")
        XCTAssertEqual(head("not_recorded", "complete", nil), "Result not recorded", "an unknown provenance is not claimed")
        XCTAssertEqual(head("not_recorded", "complete", "printer"), "Result not recorded", "a verdict seen live is never labelled confirmed later")
        XCTAssertEqual(head("not_recorded", "complete", "not_observed"), "Result not recorded", "only `reconciled` is a late confirmation")
        XCTAssertEqual(head("complete", "cancelled", "reconciled"), "Finished", "the recording wins where it saw the end itself")
    }

    func testPartsAreOnlyShownAsFarAsTheyAreKnown() {
        func parts(_ u: Int?, _ t: Int?) -> String? {
            var a = attempt(); a.usableObjects = u; a.attemptedObjects = t
            return value(JobDetailBuilder.build(run: printRun(), attempts: [a], printerName: nil), "Parts")
        }
        XCTAssertEqual(parts(71, 75), "71 of 75 usable")
        XCTAssertEqual(parts(3, nil), "3 usable")
        XCTAssertNil(parts(nil, 75), "75 attempted with no usable count is not a result")
        XCTAssertNil(parts(nil, nil))
    }

    // MARK: The bed: five states, and none of them is a flat bed

    func testEachOfTheFiveBedStatesIsTreatedAsItself() {
        func section(_ status: String?) -> JobDetail.Section? {
            JobDetailBuilder.build(run: printRun(), attempts: [attempt(bed: status)], printerName: nil).section("bed")
        }
        for (status, state) in [("captured", BedMeshRecord.State.captured), ("unsupported", .unsupported),
                                ("unreachable", .unreachable), ("failed", .failed)] {
            guard case .bed(_, let got)? = section(status)?.rows.first else { return XCTFail(status) }
            XCTAssertEqual(got, state)
        }
        XCTAssertNil(section("not_recorded"), "predates the feature: no claim")
        XCTAssertNil(section(nil), "a missing status is not_recorded")
    }

    func testAWordForTheBedWeDoNotKnowIsAFailureNeverACaptureAndNeverFlat() {
        guard case .bed(_, let got)? = JobDetailBuilder.build(run: printRun(), attempts: [attempt(bed: "from_the_future")], printerName: nil)
            .section("bed")?.rows.first else { return XCTFail() }
        XCTAssertEqual(got, .failed)
    }

    func testACapturedBedWithNoUsableGridDegradesToFailedNotToFlat() throws {
        let empty = try HubCoding.decode(BedMeshRecord.self, from: Data(#"{"status":"captured","mesh":{"mesh":[],"min":[0,0],"max":[1,1]}}"#.utf8))
        XCTAssertEqual(empty.state, .failed)
        let missing = try HubCoding.decode(BedMeshRecord.self, from: Data(#"{"status":"captured","mesh":null}"#.utf8))
        XCTAssertEqual(missing.state, .failed)
        let good = try HubCoding.decode(BedMeshRecord.self, from: Data(#"{"status":"captured","mesh":{"mesh":[[0,0.1],[0.1,0]],"min":[0,0],"max":[500,500]}}"#.utf8))
        XCTAssertEqual(good.state, .captured)
        for (s, want) in [("unsupported", BedMeshRecord.State.unsupported), ("unreachable", .unreachable),
                          ("not_recorded", .notRecorded), ("nonsense", .failed)] {
            let r = try HubCoding.decode(BedMeshRecord.self, from: Data(#"{"status":"\#(s)","mesh":null}"#.utf8))
            XCTAssertEqual(r.state, want)
        }
    }

    func testNoBedSentenceEverImpliesTheBedWasFlat() {
        for s in [BedWords.unsupported, BedWords.unreachable, BedWords.failed, BedWords.couldNotLoad] {
            XCTAssertFalse(s.lowercased().contains("is flat") || s.lowercased().contains("was flat") || s.lowercased().contains("perfect"), s)
        }
        XCTAssertTrue(BedWords.unsupported.contains("not the same as a flat bed"))
    }

    // MARK: The demo hub lines up with the screen

    func testTheDemoHubsRecordsJoinTheirPrintsAndOneHasNoRecordAtAll() async throws {
        let hub = MockHub(now: Date(timeIntervalSince1970: 1_790_000_000), ticking: false)
        func detail(_ printer: String, _ job: String) async throws -> JobDetail {
            let run = try await hub.prints(printerId: printer).first { $0.printId == job }!
            let a = JobDetailMatch.attempts(for: run, in: try await hub.ledgerAttempts(printerId: printer))
            return JobDetailBuilder.build(run: run, attempts: a, printerName: "P")
        }
        let benchy = try await detail("sv08-max", "sv08-0931")
        XCTAssertTrue(benchy.hasLedgerRecord)
        XCTAssertEqual(value(benchy, "Nozzle"), "0.4 mm hardened steel")
        XCTAssertEqual(value(benchy, "Against the estimate"), "10m longer than first estimated")
        let stand = try await detail("u1", "u1-0416")
        XCTAssertEqual(stand.headline, "Failed")
        XCTAssertEqual(value(stand, "Paused"), nil, "the demo's recording flagged no pause for this print")
        guard case .bed(_, .unreachable)? = stand.section("bed")?.rows.first else { return XCTFail("the bed could not be read") }
        let old = try await detail("a1", "a1-0210")
        XCTAssertFalse(old.hasLedgerRecord)
        XCTAssertNil(old.section("filaments"))
    }

    func testTheDemoRunningPrintsAreNotMixedUpWithEachOthersAttempts() async throws {
        let hub = MockHub(now: Date(timeIntervalSince1970: 1_790_000_000), ticking: false)
        let run = try await hub.prints(printerId: "u1").first { $0.state == "in_progress" }!
        let a = JobDetailMatch.attempts(for: run, in: try await hub.ledgerAttempts(printerId: "u1"), now: Date(timeIntervalSince1970: 1_790_000_000))
        XCTAssertEqual(a.map(\.attemptId), ["01MOCKRUN2"])
    }
}

// MARK: - File details: a file's prints, and the pictures of a print

final class FileHistoryTests: XCTestCase {
    private let t0 = Date(timeIntervalSince1970: 1_790_000_000)

    private func run(_ file: String, id: String, hoursAgo: Double, flags: [Recording.Flag] = [], frames: Int = 10,
                     segments: [PrintRun.Segment]? = nil) -> PrintRun {
        let start = t0.addingTimeInterval(-hoursAgo * 3600)
        return PrintRun(printId: id, file: file, startedAt: start, endedAt: start.addingTimeInterval(600), durationS: 600,
                        state: "error", frames: frames, hasVideo: false, flags: flags,
                        segments: segments ?? [.init(jobId: id, startedAt: start, endedAt: nil, frames: frames, outcome: nil)],
                        printerId: "bambu-a1")
    }

    private func entries(_ n: Int) -> [IndexEntry] {
        (0..<n).map { IndexEntry(at: t0.addingTimeInterval(Double($0)), layer: $0, state: .printing, thumbUrl: "t\($0)", frameUrl: "f\($0)") }
    }

    // --- which prints are this file's

    func testAFileFindsEveryRunNewestFirstAcrossTheRecordersTwoSpellings() {
        // Real names from the hub's recorder: the same Bambu file, with and without its extension.
        let name = "12x50mm 0.2mm layer, 5 walls, 15% infill.3mf"
        let all = [run("12x50mm 0.2mm layer, 5 walls, 15% infill", id: "old", hoursAgo: 30),
                   run("12x50mm 0.2mm layer, 5 walls, 15% infill.3mf", id: "newest", hoursAgo: 1),
                   run("Glow Visors.3mf", id: "other", hoursAgo: 2),
                   run("12x50mm 0.2mm layer, 5 walls, 15% infill.3mf", id: "mid", hoursAgo: 10)]
        XCTAssertEqual(FileHistory.runs(for: name, in: all).map(\.printId), ["newest", "mid", "old"])
    }

    func testAFolderOnTheRecordedNameDoesNotHideTheFile() {
        // Moonraker records `folder/Name.gcode`; the Files list row (hub side) strips the folder, so this screen must too.
        let all = [run("kids/Paddle v2.gcode", id: "a", hoursAgo: 1)]
        XCTAssertEqual(FileHistory.runs(for: "Paddle v2.gcode", in: all).map(\.printId), ["a"])
        XCTAssertEqual(FileHistory.runs(for: "kids/Paddle v2.gcode", in: all).map(\.printId), ["a"])
    }

    func testAShortNameIsNotFoundInsideALongOne() {
        let all = [run("Owl_Beacon_U1_5h48m.gcode", id: "a", hoursAgo: 1)]
        XCTAssertEqual(FileHistory.runs(for: "Owl.gcode", in: all), [], "equality, never contains")
        XCTAssertEqual(FileHistory.runs(for: "...", in: all), [], "a name that reduces to nothing matches nothing")
    }

    func testTheTallyCountsPausesAndErrorsTheWayPrintDetailsDoes() {
        let flags: [Recording.Flag] = [
            .init(at: t0, layer: 1, kind: .pause, text: "printing -> paused"),
            .init(at: t0, layer: 2, kind: .pause, text: "printing -> paused"),
            .init(at: t0, layer: 3, kind: .error, text: "printing -> error"),       // a state change, not a second error
            .init(at: t0, layer: 3, kind: .error, text: "Filament tangled"),
            .init(at: t0, layer: 3, kind: .state, text: "offline -> printing")]
        XCTAssertEqual(FileHistory.tally(of: run("f.3mf", id: "x", hoursAgo: 1, flags: flags)), "2 pauses, 1 error")
        XCTAssertNil(FileHistory.tally(of: run("f.3mf", id: "y", hoursAgo: 1)))
    }

    // --- the pictures

    func testThinningKeepsFirstAndLastAndNeverMoreThanTheCap() {
        let thin = PictureSampling.thin(entries(14_377))
        XCTAssertEqual(thin.count, PictureSampling.cap)
        XCTAssertEqual(thin.first?.layer, 0)
        XCTAssertEqual(thin.last?.layer, 14_376, "the last picture IS the finished plate")
        XCTAssertEqual(PictureSampling.thin(entries(30)).count, 30, "a short print is untouched")
    }

    func testAFailedRequestIsSaidAndCanBeRetried() {
        let r = run("f.3mf", id: "x", hoursAgo: 1)
        let out = PicturesOutcome.combine(run: r, results: [.failure(HubError.transport("The request timed out."))])
        guard case .unavailable(let why, let canRetry) = out else { return XCTFail("a failure must not read as 'no pictures'") }
        XCTAssertTrue(why.contains("couldn't be loaded") && why.contains("timed out"), why)
        XCTAssertTrue(canRetry)
    }

    func testASizeFailureIsSaidAndOffersNoRetry() {
        let r = run("f.3mf", id: "x", hoursAgo: 1)
        let out = PicturesOutcome.combine(run: r, results: [.failure(HubError.server(status: 413, message: "Too large. Open it on the same Wi-Fi."))])
        guard case .unavailable(let why, let canRetry) = out else { return XCTFail() }
        XCTAssertTrue(why.contains("same Wi-Fi"), why)
        XCTAssertFalse(canRetry, "the same request is the same size next time")
    }

    func testNoPicturesIsTwoDifferentSentencesAndNeitherOffersARetry() {
        let none = PicturesOutcome.combine(run: run("f.3mf", id: "x", hoursAgo: 1, frames: 0), results: [])
        let gone = PicturesOutcome.combine(run: run("f.3mf", id: "x", hoursAgo: 1, frames: 50), results: [.success([])])
        guard case .unavailable(let a, false) = none, case .unavailable(let b, false) = gone else { return XCTFail() }
        XCTAssertTrue(a.contains("kept no pictures"), a)
        XCTAssertTrue(b.contains("no longer has"), b)
    }

    func testOneBadSegmentKeepsTheGoodOnesAndSaysSo() {
        let r = run("f.3mf", id: "x", hoursAgo: 1)
        let out = PicturesOutcome.combine(run: r, results: [.success(entries(5)), .failure(HubError.notFound)])
        guard case .shown(let e, let note) = out else { return XCTFail() }
        XCTAssertEqual(e.count, 5)
        XCTAssertNotNil(note)
    }

    // --- the loader: what it ASKS the hub for, and what it does with a failure

    @MainActor func testTheLoaderAsksForAThinnedIndexAndSurfacesAFailure() async {
        let seg = { (id: String) in PrintRun.Segment(jobId: id, startedAt: self.t0, endedAt: nil, frames: 14_377, outcome: nil) }
        let r = run("f.3mf", id: "big", hoursAgo: 1, frames: 14_377, segments: [seg("big")])

        let ok = IndexStubHub(result: .success(entries(900)))
        let a = JobDetailLoader(run: r, printerName: "A1", hub: ok)
        await a.load()
        XCTAssertEqual(ok.askedMaxFrames, [PictureSampling.cap], "must ask for a range-limited index, not the whole one")
        XCTAssertEqual(a.photos?.entries.count, PictureSampling.cap)
        XCTAssertNil(a.picturesProblem)

        let bad = IndexStubHub(result: .failure(HubError.transport("The request timed out.")))
        let b = JobDetailLoader(run: r, printerName: "A1", hub: bad)
        await b.load()
        XCTAssertNil(b.photos)
        XCTAssertTrue(b.picturesProblem?.contains("timed out") == true, "a failure must reach the screen, not vanish in try?")
        XCTAssertTrue(b.picturesCanRetry)
    }
}

private final class IndexStubHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    let result: Result<[IndexEntry], Error>
    var askedMaxFrames: [Int] = []
    init(result: Result<[IndexEntry], Error>) { self.result = result }
    func printers() async throws -> [Printer] { [] }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { Catalogue(brands: []) }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { try result.get() }
    func recordingIndex(jobId: String, maxFrames: Int) async throws -> [IndexEntry] { askedMaxFrames.append(maxFrames); return try result.get() }
    func imageData(urlString: String) async throws -> Data { Data() }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func health() async throws -> HubHealth { throw HubError.notFound }
}


// MARK: - Print details, honest (build 29, a live A1 print)

final class PrintDetailsHonestTests: XCTestCase {
    /// The first flag of the fixture print, at 15:23:38 UTC.
    private let base = Date(timeIntervalSince1970: 1_792_337_018)
    private func f(_ text: String, _ secs: TimeInterval, layer: Int?, kind: FlagKind = .state) -> Recording.Flag {
        .init(at: base.addingTimeInterval(secs), layer: layer, kind: kind, text: text)
    }
    private func hms(_ h: Int, _ m: Int, _ s: Int) -> TimeInterval {
        let at: Int = h * 3600 + m * 60 + s
        let origin: Int = 15 * 3600 + 23 * 60 + 38
        return TimeInterval(at - origin)
    }

    /// The seven flags recorder.sqlite holds for the A1 print, times and layers as measured.
    private var a1Flags: [Recording.Flag] {
        [f("idle -> printing", hms(15, 23, 38), layer: 0),
         f("offline -> printing", hms(19, 23, 41), layer: 16),
         f("printing -> offline", hms(19, 41, 32), layer: nil),
         f("offline -> printing", hms(19, 41, 43), layer: 17),
         f("printing -> offline", hms(21, 16, 17), layer: nil),
         f("offline -> printing", hms(21, 16, 18), layer: 23),
         f("offline -> printing", hms(21, 38, 32), layer: 25)]
    }
    private func run(_ flags: [Recording.Flag]) -> PrintRun {
        PrintRun(printId: "a1", file: "0.2mm layer, 2 walls, 15% infill.gcode.3mf", startedAt: base, endedAt: nil, durationS: 3600,
                 state: "in_progress", frames: 0, hasVideo: false, flags: flags, segments: [], printerId: "a1")
    }
    private func lines(_ flags: [Recording.Flag]) -> [String] {
        let d = JobDetailBuilder.build(run: run(flags), attempts: [], printerName: nil)
        return (d.section("issues")?.rows ?? []).compactMap { if case .event(_, let t, _) = $0 { return t } else { return nil } }
    }

    /// MUTATION: in `PrintFlags.timeline` make `offline -> printing` fall through to `sentence(for:)` (the old wording),
    /// or stop consuming the return flag after a collapsed gap.
    func testTheRealA1TimelineIsFiveQuietLinesAndNeverRestartsAPrintThatNeverStopped() {
        let got = lines(a1Flags)
        XCTAssertEqual(got, ["Started printing (layer 0)",
                             "Back in contact; still printing (layer 16)",
                             "Lost contact for a few seconds; the print carried on (layer 17)",
                             "Lost contact for a few seconds; the print carried on (layer 23)",
                             "Back in contact; still printing (layer 25)"])
        XCTAssertEqual(got.filter { $0.lowercased().contains("started") }.count, 1)
        XCTAssertFalse(got.contains { $0.contains("went offline") })
    }

    /// MUTATION: say "Started printing" for every way into printing instead of only the first.
    func testOnlyTheFirstWayIntoPrintingSaysStarted() {
        let got = lines([f("idle -> printing", 0, layer: 0), f("idle -> printing", 600, layer: 50)])
        XCTAssertEqual(got, ["Started printing (layer 0)", "Printing again (layer 50)"])
    }

    /// MUTATION: return nil/"" from `lostContactWords` for the minute and hour bands, or drop the <60 s band.
    func testHowLongContactWasLostIsSaidInHumanUnits() {
        XCTAssertEqual(PrintFlags.lostContactWords(11), "a few seconds")
        XCTAssertEqual(PrintFlags.lostContactWords(59), "a few seconds")
        XCTAssertEqual(PrintFlags.lostContactWords(300), "5 min")
        XCTAssertEqual(PrintFlags.lostContactWords(3600), "1h")
        XCTAssertEqual(PrintFlags.lostContactWords(3900), "1h 5m")
        let got = lines([f("idle -> printing", 0, layer: 0), f("printing -> offline", 100, layer: nil), f("offline -> printing", 400, layer: 9)])
        XCTAssertEqual(got.last, "Lost contact for 5 min; the print carried on (layer 9)")
    }

    /// MUTATION: make the no-return branch emit nothing, or the old "The printer went offline".
    func testContactLostAndNeverRegainedSaysSo() {
        let got = lines([f("idle -> printing", 0, layer: 0), f("printing -> offline", 100, layer: 12)])
        XCTAssertEqual(got.last, "Lost contact with the printer (layer 12)")
    }

    func testAPauseAndResumeKeepTheirWords() {
        let got = lines([f("idle -> printing", 0, layer: 0), f("printing -> paused", 50, layer: 5, kind: .pause),
                         f("paused -> printing", 90, layer: 5)])
        XCTAssertEqual(got, ["Started printing (layer 0)", "Paused (layer 5)", "Resumed (layer 5)"])
    }

    func testTheHeaderIsTheModelsNameWithTheSettingsMutedUnderIt() {
        let d = JobDetailBuilder.build(run: run([]), attempts: [], printerName: nil)
        XCTAssertEqual(d.title, PrintName.unnamed)
        XCTAssertEqual(d.subtitle, "0.2mm layer, 2 walls, 15% infill")
        var named = run([]); named.file = "x.gcode.3mf"; named.displayName = "Dragon"; named.displayDetail = "0.2mm layer"
        let d2 = JobDetailBuilder.build(run: named, attempts: [], printerName: nil)
        XCTAssertEqual(d2.title, "Dragon"); XCTAssertEqual(d2.subtitle, "0.2mm layer")
    }

    // MARK: the recorded settings

    func testTheSettingsAnswerKeepsOrcasOwnKeyNames() throws {
        let json = #"{"attempt_id":"A","settings":{"sparse_infill_density":"15%","enable_support":0,"nozzle_temperature":[220],"x":true},"count":4}"#
        let r = try PrintSettingsRecord.parse(Data(json.utf8))
        XCTAssertEqual(r.attemptId, "A")
        XCTAssertEqual(r.settings.map(\.key), ["enable_support", "nozzle_temperature", "sparse_infill_density", "x"])
        XCTAssertEqual(r.settings.first { $0.key == "nozzle_temperature" }?.value, "220")
        XCTAssertEqual(r.settings.first { $0.key == "x" }?.value, "yes")
        XCTAssertThrowsError(try PrintSettingsRecord.parse(Data("{}".utf8)))
    }

    func testAnAttemptSaysWhetherTheHubHoldsItsSettings() throws {
        func attempt(_ extra: String) throws -> LedgerAttempt {
            try HubCoding.decode(LedgerAttempt.self, from: Data(("{\"attempt_id\":\"a\",\"printer_id\":\"p\",\"started_at\":\"2025-07-11T03:14:01Z\"" + extra + "}").utf8))
        }
        XCTAssertFalse(try attempt("").hasRecordedSettings)
        XCTAssertFalse(try attempt(#","settings_sha256":null"#).hasRecordedSettings)
        XCTAssertTrue(try attempt(#","settings_sha256":"abc""#).hasRecordedSettings)
        XCTAssertFalse(try attempt(#","settings_sha256":"abc","settings_status":"not_recorded""#).hasRecordedSettings)
    }

    func testKeySettingsComeFirstUnderPlainLabelsAndSearchFindsTheRest() throws {
        let r = try MockHub.fixtureSettingsRecord()
        let keys = SlicedWithLogic.keyLines(r)
        XCTAssertEqual(keys.first?.label, "Layer height")
        XCTAssertEqual(keys.first { $0.key == "enable_support" }?.value, "Off")
        XCTAssertEqual(keys.first { $0.key == "brim_type" }?.value, "None")
        XCTAssertEqual(keys.first { $0.key == "hot_plate_temp" }?.value, "60 °C")
        XCTAssertEqual(SlicedWithLogic.filter(r, "GYROID").map(\.key), ["sparse_infill_pattern"])
        XCTAssertEqual(SlicedWithLogic.filter(r, "").count, r.settings.count)
        XCTAssertTrue(SlicedWithLogic.readOnlyNote.contains("To change them, open the model in Make."))
    }

    /// MUTATION: never assign `recordedSettings` in `JobDetailLoader.load`.
    @MainActor func testTheLoaderKnowsAboutSettingsBeforeTheButtonIsDrawn() async throws {
        let hub = MockHub(now: Date(timeIntervalSince1970: 1_790_000_000), ticking: false)
        let withSettings = try await hub.prints(printerId: "sv08-max").first { $0.printId == "sv08-0931" }!
        let l1 = JobDetailLoader(run: withSettings, printerName: "P", hub: hub)
        XCTAssertNil(l1.recordedSettings, "nothing is known until the load")
        await l1.load()
        XCTAssertEqual(l1.recordedSettings?.settings.count, MockHub.fixtureSettings.count)
        let without = try await hub.prints(printerId: "u1").first { $0.printId == "u1-0416" }!
        let l2 = JobDetailLoader(run: without, printerName: "P", hub: hub)
        await l2.load()
        XCTAssertNil(l2.recordedSettings)
    }

    // MARK: which print a tap on the running job opens

    private func livePrinter(_ file: String? = "Owl.gcode") -> Printer {
        var p = Printer(id: "a1", name: "A1", family: .bambu, brand: "Bambu", model: "A1", shape: .bedslinger,
                        tier: .control, online: true, state: .printing, capabilities: ["pause"], speedFactor: 1, speedLevel: nil,
                        flowFactor: nil, lightOn: nil)
        if let file {
            p.job = .init(file: file, startedAt: base, progress: 0.4, layer: nil, totalLayers: nil, etaAt: nil, etaConfidence: nil,
                          thumbnailUrl: nil, plasticG: nil, toolsUsed: nil, elapsedS: 1200)
        }
        return p
    }

    /// MUTATION: return nil instead of the synthesised run when no recorded run matches.
    func testTappingTheRunningJobAlwaysOpensSomethingForAPrintingPrinter() {
        let live = JobDetailEntry.run(forPrinter: "a1", runs: [], printer: livePrinter())
        XCTAssertEqual(live?.file, "Owl.gcode")
        XCTAssertEqual(live?.state, "in_progress")
        XCTAssertEqual(live?.printerId, "a1")
        XCTAssertEqual(live.map { LiveControlsLogic.isLive(run: $0, printer: livePrinter()) }, true, "and it carries the live controls")
        let recorded = run([])
        XCTAssertEqual(JobDetailEntry.run(forPrinter: "a1", runs: [recorded], printer: livePrinter())?.printId, "a1")
        XCTAssertNil(JobDetailEntry.run(forPrinter: "a1", runs: [], printer: nil))
        var idle = livePrinter(); idle.state = .idle
        XCTAssertNil(JobDetailEntry.run(forPrinter: "a1", runs: [], printer: idle))
    }

    /// THE WIRING, not just the helper: the "Printing now" row's tap must go through `JobDetailEntry.run`, or the helper above
    /// is tested and unused and the tap is dead until the history loads (as on build 29).
    /// MUTATION: put back `detail = runs.first { $0.printerId == row.printerId && $0.state == "in_progress" }`.
    func testThePrintingNowRowTapGoesThroughTheNeverDeadEntry() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        let src = try String(contentsOf: root.appendingPathComponent("PrinterPilot/Features/Jobs/JobsView.swift"), encoding: .utf8)
        XCTAssertTrue(src.contains("JobDetailEntry.run(forPrinter: row.printerId"), "the running row must open via JobDetailEntry")
        XCTAssertFalse(src.contains("detail = runs.first { $0.printerId == row.printerId"), "the old lookup is a dead tap before history loads")
    }
}

extension MockHub {
    static func fixtureSettingsRecord() throws -> PrintSettingsRecord {
        try PrintSettingsRecord.parse(JSONSerialization.data(withJSONObject: ["attempt_id": "x", "settings": MockHub.fixtureSettings]))
    }
}


// MARK: - The ledger list, thinned and paged

/// The hub's list was 52 MB on the SV08 Max (nearly all ETA history) and took the phone over three minutes; the relay refuses
/// a frame over 1 MiB. A hub sends only the few predictions the estimate rows read, and pages with `before`.
final class LedgerLightListTests: XCTestCase {
    /// Produced by the hub's own `Ledger.attempts(eta="ends")` (what `GET /v1/ledger/attempts` now sends by default) for a
    /// print with 303 predictions: two that finish before the start, 300 real ones drifting later, one bad one last.
    static let lightJSON = #"""
[
 {
  "ambient_if_known": null,
  "attempt_id": "01M5P6RZ3G1X8NWJY966PKNXZ3",
  "attempted_objects": null,
  "bed_mesh_sha256": null,
  "bed_mesh_status": "not_recorded",
  "blessed_tuple": {
   "intent_map_version": null,
   "orca_version": null,
   "profiles_version": null,
   "schema_version": null
  },
  "brand": "Sovol",
  "cad_engine": null,
  "chamber_temp_at_start": null,
  "commands": [],
  "end_state": null,
  "ended_at": "2025-07-29T11:55:00Z",
  "eta_predictions": [
   {
    "at": "2025-07-29T09:00:10Z",
    "method": "blend",
    "predicted_finish": "2025-07-29T08:55:00Z"
   },
   {
    "at": "2025-07-29T09:00:30Z",
    "method": "blend",
    "predicted_finish": "2025-07-29T11:00:00Z"
   },
   {
    "at": "2025-07-29T09:50:20Z",
    "method": "blend",
    "predicted_finish": "2025-07-29T11:59:48Z"
   },
   {
    "at": "2025-07-29T09:51:40Z",
    "method": "blend",
    "predicted_finish": "2025-07-29T08:00:00Z"
   }
  ],
  "events": [],
  "failed_at_elapsed_s": null,
  "failed_at_height_mm": null,
  "failed_at_layer": null,
  "failure_class": null,
  "failure_detail": null,
  "family": "moonraker",
  "firmware_version": null,
  "fragments": [],
  "gcode_sha256": null,
  "intervention_log": [],
  "interventions": 0,
  "materials": [],
  "model": "SV08 Max",
  "model_ref": null,
  "nozzle_diameter": null,
  "nozzle_status": "not_recorded",
  "nozzle_type": null,
  "observed_from": "not_recorded",
  "outcome": "success",
  "outcome_source": null,
  "pause_log": [],
  "paused_has_blind_spot": false,
  "paused_s": 0,
  "paused_unwatched_s": 0,
  "pauses": 0,
  "printer_file": null,
  "printer_id": "sv08-max",
  "printer_job_id": null,
  "printer_started_at": null,
  "printing_s": 10500,
  "printing_s_source": "derived",
  "project_revision": null,
  "recording_id": "sv08-max-20250729T090000",
  "restarts": 0,
  "settings_sha256": null,
  "settings_status": "not_recorded",
  "source": null,
  "started_at": "2025-07-29T09:00:00Z",
  "superseded_by": null,
  "supersedes": null,
  "unreachable_s": 0,
  "unreachable_spells": 0,
  "usable_objects": null,
  "variant": null,
  "wall_s": 10500
 }
]
"""#

    private let t0 = Date(timeIntervalSince1970: 1_753_779_600)          // 2025-07-29T09:00:00Z, the print's start

    /// The same 303 predictions, built here: what the list carried before the hub thinned it.
    private func fullHistory() -> [LedgerAttempt.EtaPrediction] {
        var p: [LedgerAttempt.EtaPrediction] = [
            .init(at: t0.addingTimeInterval(10), predictedFinish: t0.addingTimeInterval(-300), method: "blend"),
            .init(at: t0.addingTimeInterval(20), predictedFinish: t0.addingTimeInterval(-60), method: "blend")]
        p += (0..<300).map { i in .init(at: t0.addingTimeInterval(30 + 10 * Double(i)),
                                        predictedFinish: t0.addingTimeInterval(7200 + 12 * Double(i)), method: "blend") }
        p.append(.init(at: t0.addingTimeInterval(3100), predictedFinish: t0.addingTimeInterval(-3600), method: "blend"))
        return p
    }

    private func printRun() -> PrintRun {
        PrintRun(printId: "sv08-max-20250729T090000", file: "bracket.gcode", startedAt: t0, endedAt: t0.addingTimeInterval(10_500),
                 durationS: 10_500, state: "complete", frames: 10, hasVideo: false, flags: [],
                 segments: [.init(jobId: "sv08-max-20250729T090000", startedAt: t0, endedAt: nil, frames: 10, outcome: nil)],
                 printerId: "sv08-max")
    }

    func testTheJobScreenDecodesTheLightListAndDrawsTheSameEstimateAsTheFullOne() throws {
        let light = try HubCoding.decode(LossyList<LedgerAttempt>.self, from: Data(Self.lightJSON.utf8)).items
        XCTAssertEqual(light.count, 1)
        XCTAssertEqual(light[0].etaPredictions.count, 4, "the hub's thinned history must decode, every prediction of it")
        var full = light[0]
        full.etaPredictions = fullHistory()
        XCTAssertEqual(full.etaPredictions.count, 303)

        let r = printRun()
        let fromLight = JobDetailBuilder.build(run: r, attempts: JobDetailMatch.attempts(for: r, in: light), printerName: "SV08 Max")
        let fromFull = JobDetailBuilder.build(run: r, attempts: JobDetailMatch.attempts(for: r, in: [full]), printerName: "SV08 Max")
        XCTAssertTrue(fromLight.hasLedgerRecord)
        XCTAssertEqual(fromLight, fromFull, "the thinned list must draw exactly what the full one did")
        let went = try XCTUnwrap(fromLight.section("went")).rows
        XCTAssertTrue(went.contains(.fact(label: "First estimate", value: Format.duration(7200))), "\(went)")
        XCTAssertTrue(went.contains(.fact(label: "Last estimate", value: Format.duration(7200 + 12 * 299))), "\(went)")
    }

    func testAPageOfTheLiveSizeFitsOneRelayFrame() throws {
        // Fifty copies of a real thinned attempt: one page as the job screen asks for it.
        let one = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(Self.lightJSON.utf8)) as? [[String: Any]]).first!
        let page = try JSONSerialization.data(withJSONObject: Array(repeating: one, count: JobDetailLedgerPaging.pageSize))
        XCTAssertLessThan(page.count, 1_048_576)
        XCTAssertEqual(try HubCoding.decode(LossyList<LedgerAttempt>.self, from: page).items.count, JobDetailLedgerPaging.pageSize)
    }

    // --- paging

    private func attempts(_ n: Int, newestAt: Date) -> [LedgerAttempt] {
        (0..<n).map { i in LedgerAttempt(attemptId: String(format: "A%04d", n - i), printerId: "sv08-max",
                                         startedAt: newestAt.addingTimeInterval(-3600 * Double(i))) }
    }

    func testPagingWalksBackOnlyAsFarAsThePrint() async {
        let all = attempts(180, newestAt: t0)                    // newest first, an hour apart
        var asked: [String?] = []
        let back = t0.addingTimeInterval(-3600 * 70)             // the print is the 71st newest
        let got = await JobDetailLedgerPaging.collect(back: back, page: { before in
            asked.append(before)
            let start = before.flatMap { b in all.firstIndex { $0.attemptId == b }.map { $0 + 1 } } ?? 0
            return Array(all[start..<min(start + JobDetailLedgerPaging.pageSize, all.count)])
        }, whole: { XCTFail("a hub that pages must never be asked for the whole list"); return [] })
        XCTAssertEqual(asked, [nil, all[49].attemptId], "two pages reach back past the 71st print, and no more are asked for")
        XCTAssertEqual(got.map(\.attemptId), all.prefix(100).map(\.attemptId))
        XCTAssertTrue(got.contains { $0.startedAt == back })
    }

    func testAnOlderHubThatIgnoresBeforeGetsTheOneReadItAlwaysAnswered() async {
        let all = attempts(180, newestAt: t0)
        var pages = 0, wholes = 0
        let got = await JobDetailLedgerPaging.collect(back: t0.addingTimeInterval(-3600 * 120), page: { _ in
            pages += 1; return Array(all.prefix(JobDetailLedgerPaging.pageSize))   // `before` ignored
        }, whole: { wholes += 1; return all })
        XCTAssertEqual(pages, 2)
        XCTAssertEqual(wholes, 1)
        XCTAssertEqual(got.count, 180)
    }

    func testAHubWithNoLedgerLeavesNothingAndARecentPrintTakesOnePage() async {
        let none = await JobDetailLedgerPaging.collect(back: t0, page: { _ in throw HubError.notFound }, whole: { [] })
        XCTAssertTrue(none.isEmpty)
        var pages = 0
        let recent = await JobDetailLedgerPaging.collect(back: t0, page: { _ in
            pages += 1; return self.attempts(JobDetailLedgerPaging.pageSize, newestAt: self.t0.addingTimeInterval(3600))
        }, whole: { [] })
        XCTAssertEqual(pages, 1)
        XCTAssertEqual(recent.count, JobDetailLedgerPaging.pageSize)
    }

    func testThePageQueryCarriesBeforeOnlyWhenThereIsOne() {
        XCTAssertEqual(JobDetailLedgerPaging.query(printerId: "p", limit: 50, before: nil).map { "\($0.0)=\($0.1)" },
                       ["printer_id=p", "limit=50"])
        XCTAssertEqual(JobDetailLedgerPaging.query(printerId: "p", limit: 50, before: "A1").map { "\($0.0)=\($0.1)" },
                       ["printer_id=p", "limit=50", "before=A1"])
    }
}
