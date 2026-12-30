import SceneKit
import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

// Tests for the adapt flow (docs/SPEC-ADAPT-FLOW.md section 2). Each one names the behaviour it pins and what
// reverting that behaviour does to it. JSON samples are the shapes `hub/printerpilot_hub/adapt/engine.py` returns.

// MARK: - Decoding

final class AdaptDecodingTests: XCTestCase {
    private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        try HubCoding.decode(type, from: Data(json.utf8))
    }

    /// REVERT: drop `printers` from `AdaptInspection` (or rename its key) and `printerAnswers` is empty.
    func testInspectDecodesTheRealEnginesPerPrinterAnswers() throws {
        let r = try decode(AdaptInspection.self, #"""
        {"path":"/lib/owl.3mf","name":"owl.3mf","kind":"3mf","origin_known":true,"why_no_origin":null,
         "origin":{"kind":"3mf","printer_model":"Bambu Lab A1","filament_count":4},
         "sentence":"This was prepared for a Bambu Lab A1. You have a Snapmaker U1 and an SV08 Max.",
         "printers":[
          {"id":"u1","name":"Snapmaker U1","status":"ready_to_adapt","reason":null,"measurement":{},"options":[],"already_native":false,"offer":"Adapt it for your Snapmaker U1"},
          {"id":"max","name":"SV08 Max","status":"cannot","reason":"This uses 4 colours and your printer has one. I can print it in one colour instead.","measurement":{"colours_needed":4},"options":["one_colour"],"already_native":false}]}
        """#)
        XCTAssertEqual(r.sentence, "This was prepared for a Bambu Lab A1. You have a Snapmaker U1 and an SV08 Max.")
        XCTAssertEqual(r.printerAnswers.map(\.id), ["u1", "max"])
        XCTAssertTrue(r.printerAnswers[0].canAdapt)
        XCTAssertFalse(r.printerAnswers[1].canAdapt)
        XCTAssertEqual(r.printerAnswers[1].takeableOptions, ["one_colour"])
        XCTAssertEqual(r.origin?.printerModel, "Bambu Lab A1")
        XCTAssertFalse(r.hasNoOrigin)
    }

    /// A hub that knows nothing of the new fields must degrade, not error.
    /// REVERT: make any new field non-optional and the old-shape and empty-object decodes throw.
    func testAnOlderHubsInspectAnswerStillDecodes() throws {
        let sentenceOnly = try decode(AdaptInspection.self, #"{"sentence":"Made for a Bambu A1."}"#)
        XCTAssertEqual(sentenceOnly.sentence, "Made for a Bambu A1.")
        XCTAssertTrue(sentenceOnly.printerAnswers.isEmpty)
        let empty = try decode(AdaptInspection.self, "{}")
        XCTAssertNil(empty.sentence)
        let legacy = try decode(AdaptInspection.self, #"{"source_printer":"Sovol SV08 MAX"}"#)
        XCTAssertEqual(legacy.sentence, "This was prepared for Sovol SV08 MAX.")
    }

    func testAnSTLHasNoOrigin() throws {
        let r = try decode(AdaptInspection.self, #"""
        {"origin":null,"origin_known":false,"why_no_origin":"STL files are just a shape and carry no printer settings, so I cannot tell what this was prepared for.",
         "sentence":"STL files are just a shape and carry no printer settings, so I cannot tell what this was prepared for. You have a Snapmaker U1.","printers":[]}
        """#)
        XCTAssertTrue(r.hasNoOrigin)
    }

    /// REVERT: make `result`, `progress` or `steps` required and a freshly queued job fails to decode.
    func testAJobDecodesRunningWithNoResultAndFinishedWithOne() throws {
        let running = try decode(AdaptJob.self, #"{"job_id":"abc","state":"queued","printer":"u1"}"#)
        XCTAssertFalse(running.isFinished)
        XCTAssertNil(running.result)
        let done = try decode(AdaptJob.self, #"""
        {"job_id":"abc","state":"done","printer":"u1","progress":{"stage":"done","message":"Ready","elapsed_s":12.5},
         "steps":[{"step":"read_origin","detail":"x"}],
         "result":{"ok":true,"status":"ready","printer_name":"Snapmaker U1","numbers":{"time_s":3723,"time_text":"1 h 2 min","filament_g":3.2,"layers":10,"objects_on_plate":1},
                   "changes":[{"kind":"gcode","weight":100,"text":"a"}],"warnings":["w"],"diff":{"keys_dropped":[{"key":"k","reason":"r"}]}}}
        """#)
        XCTAssertTrue(done.isFinished)
        XCTAssertTrue(done.result?.isReady == true)
        XCTAssertEqual(done.result?.numbers?.timeText, "1 h 2 min")
        XCTAssertEqual(done.steps?.first?.title, "Read origin", "the engine's own step name, readable")
    }

    /// A job whose result says `ok: false` is never a plan, whatever else it says.
    /// REVERT: make `isReady` ignore `ok` and a violated slice presents as ready.
    func testOkFalseIsNeverReady() throws {
        let r = try decode(AdaptResult.self, #"{"ok":false,"status":"ready"}"#)
        XCTAssertFalse(r.isReady)
        XCTAssertEqual(AdaptFlowModel.outcome(of: AdaptJob(jobId: "j", state: "done", result: r)).isPlan, false)
    }

    func testARefusalWithOnlyAnUnsupportedOptionOffersNothing() throws {
        let r = try decode(AdaptResult.self, #"{"ok":false,"status":"cannot","reason":"No.","options":["split_plates"]}"#)
        XCTAssertEqual(r.takeableOptions, [])
    }
}

private extension AdaptFlowModel.Phase {
    var isPlan: Bool { if case .plan = self { return true }; return false }
    var plan: AdaptResult? { if case .plan(let r) = self { return r }; return nil }
    var refusal: AdaptResult? { if case .refused(let r) = self { return r }; return nil }
    var failure: String? { if case .failed(let m) = self { return m }; return nil }
    var working: AdaptFlowModel.Working? { if case .working(let w) = self { return w }; return nil }
}

// MARK: - HTTP

@MainActor
final class AdaptHTTPTests: XCTestCase {
    private func client() -> HTTPHubClient {
        StubURLProtocol.reset()
        return HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "tok", session: StubURLProtocol.session())
    }

    /// REVERT: encode `option` unconditionally (or drop it) and one of the two assertions fails.
    func testApplyPostsThePathAndPrinterAndSendsOptionOnlyWhenTaken() async throws {
        let c = client()
        StubURLProtocol.handler = { _, _ in .init(202, #"{"job_id":"j1","state":"queued","printer":"max"}"#) }
        let plain = try await c.applyAdapt(AdaptApplyRequest(path: "/lib/owl.3mf", printer: "max"))
        XCTAssertEqual(plain.jobId, "j1")
        let first = try XCTUnwrap(StubURLProtocol.seen.first)
        XCTAssertEqual(first.request.httpMethod, "POST")
        XCTAssertEqual(first.request.url?.path, "/v1/adapt/apply")
        XCTAssertEqual(StubURLProtocol.json(first.body)["path"] as? String, "/lib/owl.3mf")
        XCTAssertEqual(StubURLProtocol.json(first.body)["printer"] as? String, "max")
        XCTAssertNil(StubURLProtocol.json(first.body)["option"], "no option unless the customer took one")

        _ = try await c.applyAdapt(AdaptApplyRequest(path: "/lib/owl.3mf", printer: "max", option: "one_colour"))
        let second = try XCTUnwrap(StubURLProtocol.seen.last)
        XCTAssertEqual(StubURLProtocol.json(second.body)["option"] as? String, "one_colour")
    }

    func testJobIsPolledByIdAndA404IsNotFound() async throws {
        let c = client()
        StubURLProtocol.handler = { _, _ in .init(200, #"{"job_id":"j1","state":"running"}"#) }
        let j = try await c.adaptJob(id: "j1")
        XCTAssertEqual(j.state, "running")
        XCTAssertEqual(StubURLProtocol.seen.first?.request.url?.path, "/v1/adapt/jobs/j1")
        StubURLProtocol.handler = { _, _ in .init(404) }
        do { _ = try await c.adaptJob(id: "j1"); XCTFail() } catch { XCTAssertEqual(error as? HubError, .notFound) }
        do { _ = try await c.applyAdapt(AdaptApplyRequest(path: "p", printer: "x")); XCTFail() }
        catch { XCTAssertEqual(error as? HubError, .notFound, "a hub with no /v1/adapt degrades") }
    }

    /// Three misses in a row end the wait with one honest sentence instead of spinning forever.
    /// REVERT: remove the `misses` counter and this test never finishes (it would poll for ever).
    func testALostHubEndsThePollingHonestly() async throws {
        let c = client()
        StubURLProtocol.handler = { req, _ in
            req.httpMethod == "POST" ? .init(202, #"{"job_id":"j1","state":"running","printer":"u1"}"#) : .init(500)
        }
        let flow = AdaptFlowModel(path: "/lib/a.3mf", name: "a", inspection: Self.twoPrinters, hubProvider: { c },
                                        pollInterval: 0, maxMisses: 3, pause: { _ in })
        let u1 = flow.offerRows[0].printer
        await flow.adapt(printer: u1)
        let message = flow.phase.failure
        XCTAssertEqual(message, "Lost touch with your hub. The job may still be running there.")
        let gets = StubURLProtocol.seen.filter { $0.request.httpMethod == "GET" }.count
        XCTAssertEqual(gets, 3)
    }

    static let twoPrinters = AdaptInspection(hubSentence: "x", printers: [
        AdaptPrinterAnswer(id: "u1", name: "Snapmaker U1", status: "ready_to_adapt"),
        AdaptPrinterAnswer(id: "max", name: "SV08 Max", status: "ready_to_adapt")])
}

// MARK: - The offer

@MainActor
final class AdaptOfferTests: XCTestCase {
    private func flow(_ printers: [AdaptPrinterAnswer], hub: HubAPI? = nil) -> AdaptFlowModel {
        AdaptFlowModel(path: "/lib/x.3mf", name: "x", inspection: AdaptInspection(hubSentence: "s", printers: printers),
                       hubProvider: { hub })
    }

    /// THE PER-PRINTER REFUSAL MUST NOT SUPPRESS THE OTHERS.
    /// REVERT: make `offerRows` return [] (or no actions) when any printer is "cannot" and the U1 and A1 rows lose
    /// their buttons, failing the first two assertions.
    func testAPrinterThatCannotTakeItDoesNotHideTheOthers() {
        let f = flow([
            AdaptPrinterAnswer(id: "u1", name: "Snapmaker U1", status: "cannot",
                               reason: "This is 340 mm tall and your Snapmaker U1 tops out at 335 mm.", options: []),
            AdaptPrinterAnswer(id: "max", name: "SV08 Max", status: "ready_to_adapt"),
            AdaptPrinterAnswer(id: "a1", name: "Bambu A1", status: "ready_to_adapt")])
        let rows = f.offerRows
        XCTAssertEqual(rows.count, 3, "every printer keeps its own row")
        XCTAssertTrue(rows[0].actions.isEmpty, "the printer that cannot is not offered")
        XCTAssertEqual(rows[0].note, "This is 340 mm tall and your Snapmaker U1 tops out at 335 mm.", "the engine's own sentence, verbatim")
        XCTAssertEqual(rows[1].actions.map(\.label), ["Open in Make for SV08 Max"])
        XCTAssertEqual(rows[2].actions.map(\.label), ["Open in Make for Bambu A1"])
    }

    /// REVERT: stop filtering by `AdaptOption.supported` and `split_plates` becomes an action (the option check fails).
    func testOnlyAnOptionTheAPITakesIsOffered() {
        let f = flow([AdaptPrinterAnswer(id: "max", name: "SV08 Max", status: "cannot", reason: "4 colours.",
                                         options: ["split_plates", "one_colour"])])
        let only = AdaptPrinterAnswer(id: "m", name: "M", status: "cannot", reason: "x", options: ["split_plates"])
        XCTAssertTrue(flow([only]).offerRows[0].actions.isEmpty, "an option the API does not take offers nothing")
        // One tap, which asks; `split_plates` is never an action and no option is attached before the question.
        XCTAssertEqual(f.offerRows[0].actions.map(\.option), [nil])
        XCTAssertEqual(f.offerRows[0].actions[0].label, "Open in Make for SV08 Max")
        XCTAssertTrue(f.offerRows[0].actions[0].asksAboutColours)
    }

    /// The model itself refuses an option the API does not take, so no future screen can send one.
    /// REVERT: delete the `supported` guard in `adapt(printer:option:)` and the mock records a call.
    func testAnUnsupportedOptionIsNeverSent() async {
        let hub = MockHub(ticking: false)
        let f = flow([AdaptPrinterAnswer(id: "max", name: "SV08 Max", status: "cannot")], hub: hub)
        await f.adapt(printer: AdaptPrinterAnswer(id: "max", name: "SV08 Max"), option: "split_plates")
        let calls = await hub.applyCalls
        XCTAssertTrue(calls.isEmpty)
        XCTAssertEqual(f.phase, .offer)
    }

    /// REVERT: let `canAdapt` ignore `alreadyNative` and a printer the file is already for gets an Adapt button.
    func testAPrinterTheFileIsAlreadyForGetsNoButtonAndAnUnknownStatusOffersNothing() {
        let f = flow([
            AdaptPrinterAnswer(id: "a1", name: "Bambu A1", status: "ready_to_adapt", alreadyNative: true, offer: "Already prepared for your Bambu A1."),
            AdaptPrinterAnswer(id: "x", name: "Mystery", status: "something_new_from_a_newer_hub")])
        XCTAssertTrue(f.offerRows[0].actions.isEmpty)
        XCTAssertEqual(f.offerRows[0].note, "Already prepared for your Bambu A1.")
        XCTAssertTrue(f.offerRows[1].actions.isEmpty, "a status this app does not know offers nothing")
    }

    func testAnUncertainFitIsOfferedWithTheEnginesCaveat() {
        let f = flow([AdaptPrinterAnswer(id: "u1", name: "Snapmaker U1", status: "unknown_fit",
                                         reason: "I could not measure this model, so I cannot say whether it fits your Snapmaker U1.")])
        XCTAssertEqual(f.offerRows[0].actions.count, 1)
        XCTAssertTrue(f.offerRows[0].note?.contains("could not measure") == true)
    }

    /// The mock's offer for each file kind, decoded from the engine's shapes.
    /// REVERT: make the mock ignore the file name and the STL and tall cases collapse into the default.
    func testTheMockOffersTheThreeEngineShapes() async throws {
        let hub = MockHub(ticking: false)
        let threeMF = try await hub.inspectAdapt(path: "library/models/a/owl.3mf")
        XCTAssertEqual(threeMF.sentence, "This was prepared for a Bambu Lab A1. You have a Snapmaker U1 and an SV08 Max.")
        XCTAssertEqual(threeMF.printerAnswers.map(\.status), ["ready_to_adapt", "cannot"])
        XCTAssertEqual(threeMF.printerAnswers[1].takeableOptions, ["one_colour"])
        let stl = try await hub.inspectAdapt(path: "library/models/a/benchy.stl")
        XCTAssertTrue(stl.hasNoOrigin)
        XCTAssertTrue(stl.sentence?.contains("cannot tell what this was prepared for") == true)
        XCTAssertEqual(stl.printerAnswers.map(\.canAdapt), [true, true])
        let tall = try await hub.inspectAdapt(path: "library/models/a/tall-lighthouse.3mf")
        XCTAssertEqual(tall.printerAnswers.map(\.canAdapt), [false, true], "the U1 refuses, the Max still answers")
        XCTAssertEqual(tall.printerAnswers[0].reason, "This is 340 mm tall and your Snapmaker U1 tops out at 335 mm.")
    }
}

// MARK: - Open first, ask about colours second

/// Photographing build 18: the sheet offered "Adapt for X in one colour" on EVERY printer, including ones with four colours, and
/// put a colour decision in front of the one thing he asked for, which was to open the file.
@MainActor
final class OpenInMakeColourTests: XCTestCase {
    private static let sv08 = AdaptPrinterAnswer(
        id: "max", name: "SV08 Max", status: "cannot",
        reason: "This uses 12 colours and your printer has one. I can print it in one colour instead.", options: ["one_colour"],
        measurement: AdaptMeasurement(coloursNeeded: 12, coloursAvailable: 1, printerHolds: "single"))
    private static let u1 = AdaptPrinterAnswer(
        id: "u1", name: "Snapmaker U1", status: "cannot",
        reason: "This uses 12 colours and your printer has 4. I can print it in one colour instead.", options: ["one_colour"],
        measurement: AdaptMeasurement(coloursNeeded: 12, coloursAvailable: 4, printerHolds: "tools"))
    private static let a1 = AdaptPrinterAnswer(
        id: "a1", name: "Bambu A1", status: "cannot",
        reason: "This uses 12 colours and your printer has 4 loaded. I can print it in one colour instead.", options: ["one_colour"],
        measurement: AdaptMeasurement(coloursNeeded: 12, coloursAvailable: 4, printerHolds: "ams", coloursAreLoaded: true))

    private func flow(_ printers: [AdaptPrinterAnswer], hub: HubAPI? = nil) -> AdaptFlowModel {
        AdaptFlowModel(path: "/lib/x.3mf", name: "x", inspection: AdaptInspection(hubSentence: "s", printers: printers),
                       hubProvider: { hub })
    }

    /// The three printers in his photograph. The first step is the same on all three and carries no colour decision.
    /// REVERT: restore the old "Adapt for X in one colour" row and the label assertion fails on all three.
    func testEveryPrinterGetsOpenInMakeAndNoColourDecisionIsTheHeadline() {
        let rows = flow([Self.sv08, Self.u1, Self.a1]).offerRows
        XCTAssertEqual(rows.flatMap { $0.actions.map(\.label) },
                       ["Open in Make for SV08 Max", "Open in Make for Snapmaker U1", "Open in Make for Bambu A1"])
        XCTAssertEqual(rows.map { $0.actions.count }, [1, 1, 1], "one button per printer, not one per colour option")
        XCTAssertTrue(rows.allSatisfy { $0.note == nil }, "the hub's colour sentence is not the headline")
        XCTAssertTrue(rows.flatMap(\.actions).allSatisfy { $0.option == nil }, "nothing is converted by opening")
    }

    /// Tapping Open on a printer with fewer colours asks; it does not send anything.
    /// REVERT: make `adapt(_ action:)` ignore `asksAboutColours` and the hub sees an apply call here.
    func testTappingOpenOnAShortPrinterAsksAndSendsNothing() async {
        let hub = MockHub(ticking: false)
        let f = flow([Self.sv08], hub: hub)
        await f.adapt(f.offerRows[0].actions[0])
        XCTAssertEqual(f.phase, .offer)
        XCTAssertEqual(f.colourChoice?.printerId, "max")
        let calls = await hub.applyCalls
        XCTAssertTrue(calls.isEmpty, "a question is not a slice")
    }

    /// M >= N: no question at all. The printer is ready, so one tap goes straight to the work, with no option.
    /// REVERT: ask about colours for every printer and `colourChoice` is non-nil here.
    func testAPrinterThatHasEnoughColoursIsJustOpened() async {
        let hub = MockHub(ticking: false)
        let ready = AdaptPrinterAnswer(id: "u1", name: "Snapmaker U1", status: "ready_to_adapt")
        let f = flow([ready], hub: hub)
        await f.adapt(f.offerRows[0].actions[0])
        XCTAssertNil(f.colourChoice)
        let calls = await hub.applyCalls
        XCTAssertEqual(calls.map(\.option), [nil])
        XCTAssertEqual(calls.map(\.printer), ["u1"])
    }

    /// The question's words, per printer, from the hub's own counts. The A1 says "loaded" because that is what its
    /// count is; the U1 says "at once" because its count is the number of heads.
    /// REVERT: ignore `printerHolds` and the A1 and U1 sentences collapse into one.
    func testTheQuestionSaysWhatTheFileNeedsAndWhatThePrinterHas() {
        func sentence(_ p: AdaptPrinterAnswer) -> String? { p.colourShortfall.map { AdaptFlowModel.colourChoice(for: p, $0).sentence } }
        XCTAssertEqual(sentence(Self.sv08), "This uses 12 colours. Your SV08 Max prints one colour at a time.")
        XCTAssertEqual(sentence(Self.u1), "This uses 12 colours. Your Snapmaker U1 can print 4 at once.")
        XCTAssertEqual(sentence(Self.a1), "This uses 12 colours. Your Bambu A1 has 4 colours loaded right now.")
        let fewLoaded = AdaptPrinterAnswer(id: "u1", name: "Snapmaker U1", status: "cannot", options: ["one_colour"],
                                           measurement: AdaptMeasurement(coloursNeeded: 4, coloursLoaded: 2))
        XCTAssertEqual(sentence(fewLoaded), "This uses 4 colours. Your Snapmaker U1 has 2 colours loaded right now.")
    }

    /// A hub that sent no counts still gets the question, in the hub's own words.
    /// REVERT: require `needed` in `colourShortfall` and this row loses its button.
    func testAHubThatSendsNoCountsStillGetsTheQuestion() async {
        let bare = AdaptPrinterAnswer(id: "max", name: "SV08 Max", status: "cannot",
                                      reason: "Hub sentence.", options: ["one_colour"])
        let f = flow([bare])
        XCTAssertEqual(f.offerRows[0].actions.map(\.asksAboutColours), [true])
        await f.adapt(f.offerRows[0].actions[0])
        XCTAssertEqual(f.colourChoice?.sentence.contains("Hub sentence."), true)
    }

    /// A LOADED count is stated as a state, never as hardware: an A1 with one spool in a four-tray AMS lite does not
    /// "print one colour at a time". The hub says which kind of number it is; the app does not guess from the name.
    /// REVERT: ignore `coloursAreLoaded` and the one-spool A1 is told it prints one colour at a time.
    func testALoadedCountIsAStateAndACapacityIsHardware() {
        let oneSpool = AdaptPrinterAnswer(id: "a1", name: "Bambu A1", status: "cannot", options: ["one_colour"],
                                          measurement: AdaptMeasurement(coloursNeeded: 12, coloursAvailable: 1,
                                                                        printerHolds: "single", coloursAreLoaded: true))
        let c = AdaptFlowModel.colourChoice(for: oneSpool, oneSpool.colourShortfall!)
        XCTAssertEqual(c.sentence, "This uses 12 colours. Your Bambu A1 has 1 colour loaded right now.")
        XCTAssertNotNil(c.stateNote)
        XCTAssertFalse(c.sentence.contains("one colour at a time"))
        let sv = AdaptFlowModel.colourChoice(for: Self.sv08, Self.sv08.colourShortfall!)
        XCTAssertNil(sv.stateNote, "a capacity needs no caveat")
        XCTAssertNil(AdaptFlowModel.colourChoice(for: Self.u1, Self.u1.colourShortfall!).stateNote)
    }

    /// The one working answer sends exactly `one_colour`, for the printer that was asked about.
    /// REVERT: send no option from `openInOneColour` and the Max refuses again.
    func testOpeningInOneColourSendsThatOptionForThatPrinter() async {
        let hub = MockHub(ticking: false)
        let f = flow([Self.u1, Self.sv08], hub: hub)
        await f.adapt(f.offerRows[1].actions[0])
        await f.openInOneColour()
        let calls = await hub.applyCalls
        XCTAssertEqual(calls.map(\.option), ["one_colour"])
        XCTAssertEqual(calls.map(\.printer), ["max"])
        XCTAssertNil(f.colourChoice, "the question is gone once it is answered")
    }

    /// Going back to the printers drops the question.
    func testBackToThePrintersClosesTheQuestion() async {
        let f = flow([Self.sv08])
        await f.adapt(f.offerRows[0].actions[0])
        f.backToOffer()
        XCTAssertNil(f.colourChoice)
        XCTAssertEqual(f.phase, .offer)
    }

    /// One printer that needs the colour question is still a question: it must not be auto-started.
    /// REVERT: drop the `asksAboutColours` guard in `soleAction` and a lone SV08 Max is silently converted.
    func testAColourQuestionIsNeverAutoAnswered() {
        XCTAssertNil(flow([Self.sv08]).soleAction)
    }

    /// Only the plain "Open in Make" can start by itself. A lone offer that carries an OPTION (a fix, a colour answer) is
    /// the customer's to take, whatever the option is.
    /// REVERT: drop `action.option == nil` from `soleAction` and this lone fix is auto-started.
    func testALoneOptionedOfferIsNeverAutoStarted() {
        let fix = AdaptPrinterAnswer(id: "u1", name: "Snapmaker U1", status: "cannot", reason: "A value it cannot take.",
                                     options: ["use_nearest_legal"])
        let f = flow([fix])
        XCTAssertEqual(f.offerRows[0].actions.map(\.option), ["use_nearest_legal"], "the fixture really offers a fix")
        XCTAssertNil(f.soleAction)
    }

    // MARK: the three answers: merge, sort by hand, one colour

    private static let srcs = [AdaptSourceColour(slot: 1, colour: "#FF0000", type: "PLA"),
                               AdaptSourceColour(slot: 2, colour: "#00FF00", type: "PLA"),
                               AdaptSourceColour(slot: 3, colour: "#0000FF", type: "PLA")]
    private static let tgts = [AdaptTargetColour(slot: 0, name: "Red", colour: "#FF0000", type: "PLA"),
                               AdaptTargetColour(slot: 2, name: "Blue", colour: "#0000FF", type: "PLA")]
    private static func fourToTwo(painted: Bool = false) -> AdaptPrinterAnswer {
        AdaptPrinterAnswer(id: "u1", name: "Snapmaker U1", status: "cannot", reason: "r",
                           options: ["merge_colours", "one_colour"],
                           measurement: AdaptMeasurement(coloursNeeded: 3, coloursLoaded: 2, painted: painted,
                                                         sources: srcs, targets: tgts, suggested: ["1": 0, "2": 0, "3": 2],
                                                         mergeSentence: "Print in 2 colours: green + light green share tool 1"))
    }

    /// Merge is one of three real answers, and opening alone sends nothing.
    /// REVERT: drop `openMerged` or its option and the call list is empty or has no `merge_colours`.
    func testMergeSendsMergeColoursAndNothingElse() async {
        let hub = MockHub(ticking: false)
        let f = flow([Self.fourToTwo()], hub: hub)
        await f.adapt(f.offerRows[0].actions[0])
        let c = f.colourChoice
        XCTAssertEqual(c?.canMerge, true)
        XCTAssertEqual(c?.canSortByHand, true)
        var calls = await hub.applyCalls
        XCTAssertTrue(calls.isEmpty, "choosing the printer converts nothing")
        await f.openMerged()
        calls = await hub.applyCalls
        XCTAssertEqual(calls.map(\.option), ["merge_colours"])
        XCTAssertEqual(calls.map { $0.colourMap == nil }, [true])
    }

    /// Sorting by hand starts from the hub's nearest-colour merge, every row can change, and what is sent is exactly what
    /// is on screen.
    /// REVERT: ignore `suggested` in `beginSortingByHand` (the first assertion fails) or send the suggestion instead of
    /// `handMap` (the colourMap assertion fails).
    func testSortingByHandStartsFromTheMergeAndSendsWhatIsOnScreen() async {
        let hub = MockHub(ticking: false)
        let f = flow([Self.fourToTwo()], hub: hub)
        await f.adapt(f.offerRows[0].actions[0])
        f.beginSortingByHand()
        XCTAssertEqual(f.handMap, [1: 0, 2: 0, 3: 2])
        f.setHand(colour: 2, to: 2)
        f.setHand(colour: 3, to: 99)                       // not a loaded tool: ignored
        XCTAssertEqual(f.handMap, [1: 0, 2: 2, 3: 2])
        var calls = await hub.applyCalls
        XCTAssertTrue(calls.isEmpty)
        await f.openWithHandMap()
        calls = await hub.applyCalls
        XCTAssertEqual(calls.map(\.colourMap), [["1": 0, "2": 2, "3": 2]])
        XCTAssertEqual(calls.map(\.option), [nil], "a hand assignment is not also a merge")
        XCTAssertNil(f.handMap)
    }

    /// The assignment survives a retry (and so a re-slice from the plan card): the customer's choice is not quietly dropped.
    /// REVERT: drop `colourMap` from `lastApply` and the second call has none.
    func testTheHandAssignmentSurvivesARetry() async {
        let hub = MockHub(ticking: false)
        let f = flow([Self.fourToTwo()], hub: hub)
        await f.adapt(f.offerRows[0].actions[0])
        f.beginSortingByHand()
        await f.openWithHandMap()
        await f.retry()
        let calls = await hub.applyCalls
        XCTAssertEqual(calls.count, 2)
        XCTAssertEqual(calls.map(\.colourMap), [["1": 0, "2": 0, "3": 2], ["1": 0, "2": 0, "3": 2]])
    }

    /// A painted model is merged and sorted like any other (the hub moves the paint with the parts), and the merge button
    /// says WHAT it would merge in the hub's own words. REVERT: gate `canMerge` on `!s.painted` again, or drop
    /// `mergeSentence` from the choice, and this goes red.
    func testAPaintedModelIsMergedToo() async {
        let hub = MockHub(ticking: false)
        let f = flow([Self.fourToTwo(painted: true)], hub: hub)
        await f.adapt(f.offerRows[0].actions[0])
        XCTAssertEqual(f.colourChoice?.canMerge, true)
        XCTAssertEqual(f.colourChoice?.canSortByHand, true)
        XCTAssertNil(f.colourChoice?.paintedNote)
        XCTAssertEqual(f.colourChoice?.mergeSentence, "Print in 2 colours: green + light green share tool 1")
        await f.openMerged()
        let calls = await hub.applyCalls
        XCTAssertEqual(calls.map(\.option), ["merge_colours"])
    }

    /// The refusal's header is not a dead end when the hub offers something to do. REVERT: put "Not for your" back.
    func testTheRefusalHeaderSaysItNeedsASmallChange() {
        XCTAssertEqual(AdaptFlowModel.refusalHeader(options: ["merge_colours", "one_colour"], printer: "Snapmaker U1"),
                       "Needs a small change for your Snapmaker U1")
        XCTAssertEqual(AdaptFlowModel.refusalHeader(options: [], printer: "Snapmaker U1"), "Not for your Snapmaker U1")
        XCTAssertEqual(AdaptFlowModel.refusalHeader(options: ["use_nearest_legal"], printer: "U1"), "One setting your U1 can't take")
        XCTAssertEqual(AdaptOption.buttonTitle(AdaptOption.mergeColours), "Merge the closest colours")
    }

    /// A printer with ONE loaded colour is offered no merge (that is just one colour) and no sorting.
    func testOneLoadedColourOffersNeitherMergeNorSorting() {
        let one = AdaptPrinterAnswer(id: "a1", name: "Bambu A1", status: "cannot", options: ["one_colour"],
                                     measurement: AdaptMeasurement(coloursNeeded: 4, coloursAvailable: 1, coloursAreLoaded: true,
                                                                   sources: Self.srcs, targets: [Self.tgts[0]], suggested: ["1": 0]))
        let c = AdaptFlowModel.colourChoice(for: one, one.colourShortfall!)
        XCTAssertFalse(c.canMerge)
        XCTAssertFalse(c.canSortByHand)
    }

    /// The hub's shape for the colour lists decodes, and a malformed list reads as absent without failing the answer.
    /// REVERT: drop `sources`/`targets`/`suggested` from `AdaptMeasurement`.
    func testTheColourListsDecode() throws {
        let r = try HubCoding.decode(AdaptInspection.self, from: Data(#"""
        {"sentence":"s","printers":[{"id":"u1","name":"U1","status":"cannot","reason":"r","options":["one_colour","merge_colours"],
         "measurement":{"colours_needed":3,"colours_loaded":2,"painted":false,
          "sources":[{"slot":1,"colour":"#FF0000","type":"PLA"}],
          "targets":[{"slot":0,"name":"Red","colour":"#FF0000","type":"PLA"},{"slot":2,"name":null,"colour":"#0000FF","type":"PLA"}],
          "suggested":{"1":0}}},
         {"id":"b","name":"B","status":"cannot","reason":"r","options":["one_colour"],"measurement":{"sources":"nope","targets":5}}]}
        """#.utf8))
        let s = try XCTUnwrap(r.printerAnswers[0].colourShortfall)
        XCTAssertTrue(s.canMerge)
        XCTAssertEqual(s.targets.map(\.slot), [0, 2])
        XCTAssertEqual(s.suggested, ["1": 0])
        XCTAssertEqual(r.printerAnswers[1].colourShortfall?.sources.isEmpty, true)
    }

    /// The engine's real refusal shape, including the other keys a refusal's measurement can carry, decodes.
    /// REVERT: drop `measurement` from `AdaptPrinterAnswer` and the counts are nil.
    func testTheEnginesRefusalMeasurementDecodesAndOddKeysAreIgnored() throws {
        let r = try HubCoding.decode(AdaptInspection.self, from: Data(#"""
        {"sentence":"s","printers":[
         {"id":"a1","name":"Bambu A1","status":"cannot","reason":"r","options":["one_colour"],
          "measurement":{"colours_needed":12,"colours_available":4,"printer_holds":"ams","colours_are_loaded":true}},
         {"id":"u1","name":"U1","status":"cannot","reason":"r","options":[],
          "measurement":{"model_mm":340.5,"printer_mm":335,"colours_needed":"many"}},
         {"id":"x","name":"X","status":"cannot","reason":"r","options":["one_colour"],
          "measurement":{"colours_needed":3,"colours_available":0}}]}
        """#.utf8))
        let a = r.printerAnswers
        XCTAssertEqual(a[0].colourShortfall, ColourShortfall(needed: 12, available: 4, holds: "ams", onlySomeLoaded: true, hubSentence: "r"))
        XCTAssertNil(a[1].colourShortfall, "a height refusal is not a colour question")
        XCTAssertNil(a[2].colourShortfall?.available, "an unknown holder (0) is not a number of colours")
    }
}

// MARK: - Apply, progress, plan, one colour

@MainActor
final class AdaptFlowTests: XCTestCase {
    private func flow(_ hub: MockHub, path: String = "library/models/a/owl.3mf",
                      pause: @escaping @MainActor (Double) async -> Void = { _ in }) async throws -> AdaptFlowModel {
        let f = AdaptFlowModel(path: path, name: "Owl", hubProvider: { hub }, pollInterval: 0, pause: pause)
        await f.start()
        return f
    }

    /// REVERT: stop polling (return after the 202) and the phase stays `.working`, never `.plan`.
    func testApplyPollsToAPlanAndTouchesNoPrinter() async throws {
        let hub = MockHub(ticking: false)
        let f = try await flow(hub)
        XCTAssertEqual(f.phase, .offer)
        await f.adapt(f.offerRows[0].actions[0])
        let plan = try XCTUnwrap(f.phase.plan, "phase is \(f.phase)")
        XCTAssertEqual(plan.printerName, "Snapmaker U1")
        XCTAssertTrue(plan.isPrepared, "adapting prepares; slicing is a separate, explicit step")
        XCTAssertNil(plan.numbers)
        let calls = await hub.applyCalls
        XCTAssertEqual(calls.count, 1)
        XCTAssertEqual(calls[0].printer, "u1")
        XCTAssertNil(calls[0].option)
        let sent = await hub.sentLog
        XCTAssertTrue(sent.isEmpty, "the adapt flow sends nothing to any printer")
    }

    /// The progress screen shows the ENGINE'S step names, advancing between polls, and never looks stalled.
    /// REVERT: do not copy `job.steps` into `Working` and `seen` stays empty.
    func testProgressCarriesTheEnginesOwnStepNamesAsTheJobAdvances() async throws {
        let hub = MockHub(ticking: false)
        var seen: [[String]] = []
        var elapsed: [Double] = []
        var ref: AdaptFlowModel?
        let f = try await flow(hub, pause: { _ in
            if let w = ref?.phase.working { seen.append((w.steps).map(\.step)); elapsed.append(w.elapsed) }
        })
        ref = f
        await f.adapt(f.offerRows[0].actions[0])
        XCTAssertTrue(f.phase.isPlan)
        XCTAssertGreaterThanOrEqual(seen.count, 3)
        XCTAssertEqual(seen.first?.first, "start")
        XCTAssertTrue(seen.contains { $0.contains("read_origin") })
        XCTAssertTrue(seen.last!.count > seen.first!.count, "more of the engine's steps appear as it works")
        XCTAssertTrue(elapsed.last! > elapsed.first!, "elapsed time moves, so it never looks stalled")
    }

    /// The hold mode (used for the progress screenshot) really holds at the slice step.
    func testAHeldJobStaysOnTheSliceStep() async throws {
        let hub = MockHub(ticking: false, adaptMode: .hold)
        var polls = 0
        var task: Task<Void, Never>?
        let f = try await flow(hub, pause: { _ in
            polls += 1
            if polls == 6 { task?.cancel() }   // the hold never ends on its own; stop watching after six polls
        })
        task = Task { await f.adapt(f.offerRows[0].actions[0]) }
        await task?.value
        XCTAssertEqual(polls, 6, "it was still going after six polls: a held job does not finish")
        XCTAssertEqual(f.phase.working?.stage, "slice")
    }

    /// THE ONE-COLOUR ROUND TRIP. Max cannot take 4 colours; tapping the option re-applies with
    /// option "one_colour"; the engine then slices and warns that four colours became one.
    /// REVERT: stop passing `option` through `adapt(printer:option:)` and the mock refuses again, so `.plan` fails.
    func testTheOneColourOptionRoundTripsAndTheWarningSurvives() async throws {
        let hub = MockHub(ticking: false)
        let f = try await flow(hub)
        await f.adapt(f.offerRows[1].actions[0])
        XCTAssertNotNil(f.colourChoice, "the Max holds one colour: it asks first")
        await f.openInOneColour()
        let plan = try XCTUnwrap(f.phase.plan, "phase is \(f.phase)")
        XCTAssertTrue(plan.warnings?.contains { $0.contains("Printing all 4 colours in one") } == true,
                      "the warning that four colours became one reaches the plan card")
        let calls = await hub.applyCalls
        XCTAssertEqual(calls.map(\.option), ["one_colour"])
        XCTAssertEqual(calls.map(\.printer), ["sv08-max"])
    }

    /// A refusal AFTER the click shows the engine's sentence, offers only what the API takes, and the option works.
    /// REVERT: route `.cannot` results to `.failed` and `refusal` is nil; drop `choose(option:)` and the second half fails.
    func testARefusalAfterTheClickShowsTheSentenceAndTheOptionWorks() async throws {
        let hub = MockHub(ticking: false, adaptMode: .refuseAfterClick)
        let f = try await flow(hub)
        let max = f.offerRows[1].printer
        XCTAssertTrue(f.offerRows[1].actions.map(\.option) == [nil], "inspect said the Max was fine")
        await f.adapt(printer: max)
        let refusal = try XCTUnwrap(f.phase.refusal, "phase is \(f.phase)")
        XCTAssertEqual(refusal.sentence, "This uses 4 colours and your printer has one. I can print it in one colour instead.")
        XCTAssertEqual(refusal.takeableOptions, ["one_colour"])
        await f.choose(option: "one_colour")
        XCTAssertTrue(f.phase.isPlan, "phase is \(f.phase)")
        let calls = await hub.applyCalls
        XCTAssertEqual(calls.map(\.option), [nil, "one_colour"])
    }

    /// A failed job shows the engine's sentence, not a code or a state word.
    /// REVERT: show `job.state` and the failure text becomes "failed".
    func testAFailedJobShowsTheEnginesSentenceNotACode() throws {
        let job = try HubCoding.decode(AdaptJob.self, from: Data(#"""
        {"job_id":"j","state":"failed","result":{"ok":false,"status":"failed","headline":"I could not slice this for your Snapmaker U1. The slicer did not finish.","reason":"I could not slice this for your Snapmaker U1. The slicer did not finish."}}
        """#.utf8))
        XCTAssertEqual(AdaptFlowModel.outcome(of: job).failure, "I could not slice this for your Snapmaker U1. The slicer did not finish.")
        let noResult = try HubCoding.decode(AdaptJob.self, from: Data(#"{"job_id":"j","state":"failed","progress":{"message":"Unexpected error: boom"}}"#.utf8))
        XCTAssertEqual(AdaptFlowModel.outcome(of: noResult).failure, "Unexpected error: boom")
    }

    func testAHubWithNoAdaptLeavesTheFlowUnavailableAndNotFailed() async throws {
        let hub = MockHub(ticking: false, adaptUnavailable: true)
        let f = AdaptFlowModel(path: "library/models/a/owl.3mf", name: "Owl", hubProvider: { hub })
        await f.start()
        XCTAssertEqual(f.phase, .unavailable)
    }

    func testNoHubAtAllIsUnavailable() async {
        let f = AdaptFlowModel(path: "p", name: "n", hubProvider: { nil })
        await f.start()
        XCTAssertEqual(f.phase, .unavailable)
    }

    /// The arrival hands the engine's answer to the flow, and a hub without adapt produces no flow at all.
    /// REVERT: stop creating `adaptFlow` in `ArrivalsModel.add` and `flow` is nil.
    func testTheArrivalHandsTheOfferToTheFlow() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("pp-adapt-arrival-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = InboxStore(root: dir)
        let src = FileManager.default.temporaryDirectory.appendingPathComponent("pp-src-\(UUID().uuidString)")
        try Data("m".utf8).write(to: src)
        let item = try store.add(InboxItem(id: "arr-1", kind: .file, filename: "owl.3mf"), payload: src)
        let hub = MockHub(ticking: false)
        let m = ArrivalsModel(store: store, hubProvider: { hub })
        m.refresh()
        await m.add(item)
        let flow = try XCTUnwrap(m.adaptFlow)
        XCTAssertEqual(flow.phase, .offer)
        XCTAssertEqual(flow.offerRows.count, 2)
        m.finish()
        XCTAssertNil(m.adaptFlow)

        let item2 = try store.add(InboxItem(id: "arr-2", kind: .file, filename: "owl.3mf"), payload: src)
        let old = ArrivalsModel(store: store, hubProvider: { MockHub(ticking: false, adaptUnavailable: true) })
        old.refresh()
        await old.add(item2)
        XCTAssertNil(old.adaptFlow, "a hub with no /v1/adapt leaves the Library add exactly as it was")
        XCTAssertEqual(old.justAdded.count, 1)
    }
}

// MARK: - The plan card's words

final class PlanCardLogicTests: XCTestCase {
    private func result(_ json: String) throws -> AdaptResult { try HubCoding.decode(AdaptResult.self, from: Data(json.utf8)) }

    private var full: AdaptResult {
        get throws {
            let job = MockAdapt.job(id: "j", request: AdaptApplyRequest(path: "a.3mf", printer: "u1"), poll: 3, mode: .normal)
            return try XCTUnwrap(job.result)
        }
    }

    /// REVERT: show a zero for a missing number and the second assertion fails.
    func testMetricsShowOnlyWhatTheEngineMeasured() throws {
        let m = PlanCardLogic.metrics(try full.numbers)
        XCTAssertEqual(m.map(\.label), ["Print time", "Filament", "Layers", "On the plate"])
        XCTAssertEqual(m.map(\.value), ["9 h 45 min", "198 g", "312", "24"])
        let partial = try result(#"{"numbers":{"time_text":"1 h 2 min"}}"#)
        XCTAssertEqual(PlanCardLogic.metrics(partial.numbers).map(\.label), ["Print time"], "no invented zeros")
        XCTAssertTrue(PlanCardLogic.metrics(nil).isEmpty)
    }

    /// REVERT: sort ascending, or show all, and the leading three are wrong.
    func testTheBigChangesAreTheHeaviestThreeAndTheCountIsHonest() throws {
        let r = try full
        XCTAssertEqual(PlanCardLogic.changeCountSentence(r), "I changed 6 things.")
        let big = PlanCardLogic.bigChanges(r)
        XCTAssertEqual(big.map(\.kind), ["gcode", "colours", "intent"])
        XCTAssertEqual(PlanCardLogic.orderedChanges(r).count, 6)
        XCTAssertNil(PlanCardLogic.changeCountSentence(try result("{}")), "no changes, no claim of changes")
    }

    /// The diff, with the engine's reason for each line, lives BEHIND the disclosure.
    /// REVERT: drop `reason` from the "Left out" rows, or the clamped section, and these fail.
    func testAllChangesCarryTheEnginesReasons() throws {
        let sections = PlanCardLogic.sections(try full)
        let byTitle = Dictionary(uniqueKeysWithValues: sections.map { ($0.title, $0.rows) })
        XCTAssertEqual(byTitle["What I changed"]?.count, 6)
        let left = try XCTUnwrap(byTitle["Left out"])
        XCTAssertEqual(left.map(\.title), ["bbl_use_printhost", "timelapse_type"])
        XCTAssertEqual(left[0].why, "not in your printer's profile")
        let clamped = try XCTUnwrap(byTitle["Pulled inside your printer's limits"])
        XCTAssertEqual(clamped[0].title, "outer_wall_speed: 300 became 200")
        let colours = try XCTUnwrap(byTitle["Colours"])
        XCTAssertEqual(colours.count, 4)
        XCTAssertEqual(colours[3].why, "Match: poor. the nearest loaded spool is not very close")
        XCTAssertEqual(byTitle["Kept, not applied"]?.first?.title, "3 settings I don't recognise")
        XCTAssertNotNil(byTitle["Replaced with your Snapmaker U1's own"])
    }

    /// REVERT: drop `warnings` from `AdaptResult` and four colours becoming one is silently lost.
    func testTheFourColoursBecameOneWarningIsCarried() throws {
        let job = MockAdapt.job(id: "j", request: AdaptApplyRequest(path: "a.3mf", printer: "sv08-max", option: "one_colour"), poll: 3, mode: .normal)
        XCTAssertEqual(job.result?.warnings, ["Printing all 4 colours in one: Generic PLA."])
    }

    func testAJobThatIsNotDoneIsNeverAPlan() {
        let running = MockAdapt.job(id: "j", request: AdaptApplyRequest(path: "a.3mf", printer: "u1"), poll: 1, mode: .normal)
        XCTAssertFalse(running.isFinished)
        XCTAssertNil(running.result)
    }

    func testNoReasonSaysComingSoon() {
        XCTAssertFalse(AdaptFlowModel.askUnavailableReason.lowercased().contains("coming soon"))
    }
}

// MARK: - Fixing a value the printer cannot take

/// A refusal can now OFFER a fix (hub `limits.py`): the value, the legal one beside it, and a button that says yes.
/// Taking it must not drop an offer already taken for another reason.
final class AdaptLimitsOptionTests: XCTestCase {
    /// REVERT: take `use_nearest_legal` out of `AdaptOption.supported` and the refusal's button never appears.
    func testTheFixIsAnOfferTheAPITakes() {
        XCTAssertEqual(AdaptOption.takeable(["use_nearest_legal", "split_plates"]), ["use_nearest_legal"])
        XCTAssertEqual(AdaptOption.buttonTitle("use_nearest_legal"), "Fix it and adapt")
        XCTAssertEqual(AdaptOption.buttonTitle("one_colour"), "Adapt in one colour")
    }

    /// REVERT: have `combined` return only `new` and a file refused for colours and then for a value loses the colour answer.
    func testTakingASecondOfferKeepsTheFirst() {
        XCTAssertEqual(AdaptOption.combined(nil, adding: "use_nearest_legal"), "use_nearest_legal")
        XCTAssertEqual(AdaptOption.combined("one_colour", adding: "use_nearest_legal"), "one_colour,use_nearest_legal")
        XCTAssertEqual(AdaptOption.combined("use_nearest_legal,one_colour", adding: "one_colour"), "one_colour,use_nearest_legal",
                       "no duplicates, stable order")
    }

    /// REVERT: validate the whole string against `supported` instead of each part, and a joined option is refused.
    func testAJoinedOptionIsValidOnlyIfEveryPartIs() {
        XCTAssertTrue(AdaptOption.isTakeable("one_colour,use_nearest_legal"))
        XCTAssertTrue(AdaptOption.isTakeable("use_nearest_legal"))
        XCTAssertFalse(AdaptOption.isTakeable("one_colour,split_plates"))
        XCTAssertFalse(AdaptOption.isTakeable(""))
    }

    /// The refusal's own sentence names the value AND the fix, and is what the screen shows.
    /// REVERT: have the hub put only the problem in `reason` and the fix in `headline`; `sentence` prefers `reason`.
    func testTheRefusalSentenceCarriesTheFix() throws {
        let said = "The bed temperature is 110 °C and your Snapmaker U1 cannot heat its bed above 100 °C. Lower it to 100 °C."
        let json = #"{"ok":false,"status":"cannot","printer_name":"Snapmaker U1","reason":"\#(said)","headline":"\#(said)","options":["use_nearest_legal"]}"#
        let r = try HubCoding.decode(AdaptResult.self, from: Data(json.utf8))
        XCTAssertEqual(r.sentence, said)
        XCTAssertEqual(r.takeableOptions, ["use_nearest_legal"])
        XCTAssertFalse(r.isReady)
    }

    /// THE MENU SAYS WHAT THE PRINTER'S OWN SCREENS SAY: "Head 2" on a U1, "Tray 2" on a Bambu, never "Tool 2" (iPhone sweep:
    /// the hand-sort menu read "Tool 1..4" under the hub's own reason "Kept the file's order, so Head 1").
    /// REVERT: hard-code "Tool" in `targetName`, or drop `slot_word` from the decode, and these read "Tool".
    @MainActor func testTheColourSlotIsNamedWithThePrintersOwnWord() throws {
        let unknown = AdaptTargetColour(slot: 1, name: nil, colour: nil, type: nil, source: "unknown")
        let red = AdaptTargetColour(slot: 0, name: "Red", colour: "#FF0000", type: "PLA")
        XCTAssertEqual(AdaptOfferView.targetName(unknown, word: "Head"), "Head 2, colour not known")
        XCTAssertEqual(AdaptOfferView.targetName(red, word: "Tray"), "Tray 1, Red")
        let json = #"{"printers":[{"id":"u1","name":"Snapmaker U1","status":"ready_to_adapt","slot_word":"Head"},"# +
            #"{"id":"a1","name":"A1","status":"ready_to_adapt","slot_word":"Tray"},{"id":"old","name":"Old hub"}]}"#
        let answers = try HubCoding.decode(AdaptInspection.self, from: Data(json.utf8)).printerAnswers
        XCTAssertEqual(answers.map(\.slotName), ["Head", "Tray", "Head"], "an older hub that sends no word reads as Head")
        let m = AdaptColourMapping(sources: [AdaptSourceColour(slot: 1, colour: "#FF0000", type: "PLA")], targets: [red, unknown])
        XCTAssertEqual(AdaptFlowModel.mappingChoice(for: answers[1], m).slotWord, "Tray", "the question carries the A1's word")
        XCTAssertEqual(AdaptFlowModel.mappingChoice(for: answers[0], m).slotWord, "Head")
    }
}


// MARK: - Prepare, look, then slice
//
// Prepare changes the file and opens it in Make, where the render and every slicer setting can be looked at. Nothing is sliced
// until the person asks.

@MainActor
final class AdaptPrepareTests: XCTestCase {
    private func flow(_ hub: MockHub, path: String = "library/models/a/owl.3mf") async -> AdaptFlowModel {
        let f = AdaptFlowModel(path: path, name: "Owl", hubProvider: { hub }, pollInterval: 0, pause: { _ in })
        await f.start()
        return f
    }

    /// REVERT: send `slice: nil` (or true) from `adapt(printer:)` and the hub, here the mock, slices: the result is `ready`.
    func testPreparingConvertsButNeverSlices() async throws {
        let hub = MockHub(ticking: false)
        let f = await flow(hub)
        await f.adapt(f.offerRows[0].actions[0])
        let r = try XCTUnwrap(f.phase.plan, "phase is \(f.phase)")
        XCTAssertTrue(r.isPrepared)
        XCTAssertFalse(r.isReady)
        XCTAssertNil(r.numbers, "no print time or filament is shown for a file nobody has sliced")
        XCTAssertNil(r.gcodePath)
        let calls = await hub.applyCalls
        XCTAssertEqual(calls.count, 1)
        XCTAssertEqual(calls[0].slice, false, "the app asks the hub NOT to slice")
        let sliced = await hub.preparedSliceCalls
        XCTAssertTrue(sliced.isEmpty, "nothing was sliced as a side effect of preparing")
        XCTAssertNil(f.slicedJobId)
    }

    /// REVERT: call `sliceNow()` at the end of `adapt(printer:)` and `preparedSliceCalls` is not empty in the test above.
    /// REVERT: make `sliceNow()` a no-op and the sliced plan never arrives.
    func testSlicingHappensOnlyWhenAsked() async throws {
        let hub = MockHub(ticking: false)
        let f = await flow(hub)
        await f.adapt(f.offerRows[0].actions[0])
        let prepared = try XCTUnwrap(f.phase.plan)
        XCTAssertTrue(prepared.isPrepared)
        await f.sliceNow()
        let sliced = try XCTUnwrap(f.phase.plan)
        XCTAssertTrue(sliced.isReady)
        XCTAssertEqual(sliced.numbers?.timeText, "9 h 45 min")
        XCTAssertNotNil(f.slicedJobId, "the SLICED job is what the queue takes")
        XCTAssertNotEqual(f.slicedJobId, f.preparedJobId)
        let calls = await hub.preparedSliceCalls
        XCTAssertEqual(calls.count, 1, "exactly one slice, because he asked once")
    }

    /// The change explanations and the WORTH KNOWING notes must survive the move to a not-yet-sliced file.
    /// REVERT: build the prepared result without `changes`/`warnings`/`diff` and each assertion fails.
    func testThePreparedFileStillExplainsWhatItChanged() async throws {
        let hub = MockHub(ticking: false)
        let f = await flow(hub)
        await f.adapt(f.offerRows[0].actions[0])
        let r = try XCTUnwrap(f.phase.plan)
        XCTAssertEqual(PlanCardLogic.changeCountSentence(r), "I changed 6 things.")
        XCTAssertEqual(PlanCardLogic.bigChanges(r).count, 3)
        let sentence = "Nothing loaded is close to colour 4 (yellow); I used the nearest loaded spool (orange)."
        XCTAssertEqual(r.warnings, [sentence])
        XCTAssertFalse(sentence.contains("#"), "colours are said in words, never as hex codes")
        XCTAssertEqual(r.dotColours(forWarning: sentence), ["#F2C433", "#E8B820"], "the dots carry the real colours")
        XCTAssertEqual(r.dotColours(forWarning: "some other sentence"), [])
        let titles = PlanCardLogic.sections(r).map(\.title)
        XCTAssertTrue(titles.contains("What I changed"))
        XCTAssertTrue(titles.contains("Colours"))
        XCTAssertTrue(PlanCardLogic.metrics(r.numbers).isEmpty, "and still no numbers")
    }

    /// A hub that no longer holds the prepared file (it restarted) says so in words; the prepared plan stays.
    /// REVERT: let `sliceNow` swallow the failure and `sliceProblem` is nil, or clear the phase and `isPrepared` is lost.
    func testASliceThatCannotBeDoneKeepsThePreparedFileAndSaysWhy() async throws {
        var current = MockHub(ticking: false)
        let f = AdaptFlowModel(path: "library/models/a/owl.3mf", name: "Owl", hubProvider: { current }, pollInterval: 0, pause: { _ in })
        await f.start()
        await f.adapt(f.offerRows[0].actions[0])
        XCTAssertTrue(f.phase.plan?.isPrepared == true)
        current = MockHub(ticking: false)                       // a restarted hub: it has never heard of that job
        await f.sliceNow()
        XCTAssertTrue(try XCTUnwrap(f.sliceProblem).contains("no longer has this prepared file"))
        XCTAssertTrue(f.phase.plan?.isPrepared == true, "the prepared file is still what is on screen")
        XCTAssertNil(f.slicedJobId)
    }

    private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        try HubCoding.decode(type, from: Data(json.utf8))
    }

    // MARK: Request and wire

    func testTheRequestSaysSliceFalseAndOmitsItWhenUnspecified() throws {
        let enc = HubCoding.makeEncoder()
        let off = try JSONSerialization.jsonObject(with: enc.encode(AdaptApplyRequest(path: "a", printer: "u1", slice: false))) as? [String: Any]
        XCTAssertEqual(off?["slice"] as? Bool, false)
        let none = try JSONSerialization.jsonObject(with: enc.encode(AdaptApplyRequest(path: "a", printer: "u1"))) as? [String: Any]
        XCTAssertNil(none?["slice"])
        let told = try JSONSerialization.jsonObject(with: enc.encode(AdaptApplyRequest(path: "a", printer: "u1", colourMapTold: true))) as? [String: Any]
        XCTAssertEqual(told?["colour_map_told"] as? Bool, true)
    }

    func testAPreparedResultDecodesWithItsSetupAndKeepsSettingNamesIntact() throws {
        let r = try decode(AdaptResult.self, #"""
        {"ok":true,"status":"prepared","numbers":null,"adapted_path":"/x/a.3mf","gcode_path":null,
         "slice_setup":{"vendor":"Snapmaker","machine":"M","process":"P","filament":["A","B"],
                        "overrides":[{"key":"outer_wall_speed","value":"200"},{"key":"wall_loops","value":4}],"arrange":false}}
        """#)
        XCTAssertTrue(r.isPrepared)
        XCTAssertEqual(r.sliceSetup?.overrides?.map(\.key), ["outer_wall_speed", "wall_loops"], "snake_case setting names are not rewritten")
        XCTAssertEqual(r.sliceSetup?.filament, ["A", "B"])
    }

    func testSlicingAPreparedJobPostsToItsOwnRoute() async throws {
        StubURLProtocol.reset()
        let c = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "tok", session: StubURLProtocol.session())
        StubURLProtocol.handler = { _, _ in .init(202, #"{"job_id":"j2","state":"queued","printer":"u1"}"#) }
        let j = try await c.sliceAdaptJob(id: "j1")
        XCTAssertEqual(j.jobId, "j2")
        let seen = try XCTUnwrap(StubURLProtocol.seen.first)
        XCTAssertEqual(seen.request.httpMethod, "POST")
        XCTAssertEqual(seen.request.url?.path, "/v1/adapt/jobs/j1/slice")
    }

    // MARK: The colour question

    private func coloursHub() -> MockHub { MockHub(ticking: false, adaptMode: .colours) }

    /// FIRES: a multi-colour file, a printer with enough tools. The hub decides (`colour_mapping`); the app never invents it.
    /// REVERT: drop `asksAboutColours: p.colourMapping != nil` and the first assertion fails.
    func testTheColourQuestionIsAskedWhereTheHubSaysThereIsADecision() async throws {
        let hub = coloursHub()
        let f = await flow(hub)
        let u1 = try XCTUnwrap(f.offerRows.first { $0.printer.id == "u1" })
        XCTAssertTrue(u1.actions[0].asksAboutColours)
        await f.adapt(u1.actions[0])
        let hubCalls = await hub.applyCalls
        XCTAssertTrue(hubCalls.isEmpty, "asking sends nothing: the question comes BEFORE the preparation")
        let c = try XCTUnwrap(f.colourChoice)
        XCTAssertTrue(c.isSuggestion)
        XCTAssertTrue(c.fileOrder)
        XCTAssertTrue(try XCTUnwrap(c.basisSentence).contains("can't tell what is loaded"))
        XCTAssertEqual(c.reasons.count, 4)
        XCTAssertTrue(c.targets.allSatisfy(\.isUnknown), "an untagged spool is UNKNOWN, not white")
    }

    /// DOES NOT FIRE: no `colour_mapping` from the hub (a one-colour file, a one-colour printer, a painted model, an offline
    /// printer, a single printer answer for an STL). Preparing starts straight away on the sole action.
    /// REVERT: make `asksAboutColours` always true and this goes red.
    func testNoColourQuestionWhenTheHubSendsNone() async throws {
        let hub = MockHub(ticking: false)
        let f = await flow(hub)
        let u1 = try XCTUnwrap(f.offerRows.first { $0.printer.id == "u1" })
        XCTAssertFalse(u1.actions[0].asksAboutColours)
        let stl = await flow(MockHub(ticking: false), path: "library/models/a/cube.stl")
        XCTAssertTrue(stl.offerRows.allSatisfy { $0.actions.allSatisfy { !$0.asksAboutColours } }, "an STL has no colours to place")
    }

    /// Accepting the suggestion sends it EXPLICITLY (what he saw is what is used) and does NOT claim he told us anything.
    /// REVERT: send `told: true` from `useSuggestedColours` and `colourMapTold` becomes true, so the hub would remember a guess.
    func testAcceptingTheSuggestionSendsItExplicitlyAndIsNotRemembered() async throws {
        let hub = coloursHub()
        let f = await flow(hub)
        await f.adapt(try XCTUnwrap(f.offerRows.first { $0.printer.id == "u1" }).actions[0])
        await f.useSuggestedColours()
        let calls = await hub.applyCalls
        XCTAssertEqual(calls.count, 1)
        XCTAssertEqual(calls[0].colourMap, ["1": 0, "2": 1, "3": 2, "4": 3])
        XCTAssertNil(calls[0].colourMapTold)
        XCTAssertEqual(calls[0].slice, false)
        XCTAssertTrue(f.phase.plan?.isPrepared == true)
    }

    /// A map he makes himself IS a statement of what is in his tools, so the hub is told to remember it.
    /// REVERT: send `told: false` from `openWithHandMap` and `colourMapTold` is nil.
    func testAMapHeMakesHimselfIsMarkedAsToldAndUsesHisChoice() async throws {
        let hub = coloursHub()
        let f = await flow(hub)
        await f.adapt(try XCTUnwrap(f.offerRows.first { $0.printer.id == "u1" }).actions[0])
        f.beginSortingByHand()
        XCTAssertEqual(f.handMap, [1: 0, 2: 1, 3: 2, 4: 3], "starts as the suggestion")
        f.setHand(colour: 1, to: 2)
        await f.openWithHandMap()
        let calls = await hub.applyCalls
        XCTAssertEqual(calls[0].colourMap?["1"], 2)
        XCTAssertEqual(calls[0].colourMapTold, true)
    }

    // MARK: The settings, seeded

    override func setUp() async throws { PreparedSeeds.reset() }

    /// THE GAP THE VIEWER LEFT: settings opened from a file that is only a path (the viewer's "Slicer settings", a library
    /// row, a folder) must arrive with that file's values when this app prepared it.
    /// REVERT: stop calling `PreparedSeeds.register` after a prepare and the flow below has no seed and no overrides.
    func testSettingsOpenedFromAPreparedFileArriveWithThatFilesValues() async throws {
        let hub = MockHub(ticking: false)
        let f = await flow(hub)
        await f.adapt(f.offerRows[0].actions[0])
        let r = try XCTUnwrap(f.phase.plan)
        let path = try XCTUnwrap(r.adaptedPath)
        let app = AppModel(hub: hub)
        await app.store.refresh()
        let m = try await FileToolsRoute.flow(for: .hubPath(path, name: "Owl"), preferredPrinter: nil, app: app)
        await m.start()
        XCTAssertNotNil(m.seed, "the viewer's route knows this file was prepared")
        XCTAssertEqual(m.printerId, "u1", "the printer it was prepared for, not the first one in the list")
        XCTAssertEqual(m.overrides.value(for: "wall_loops"), .one("4"), "the converter's value is loaded, shown as a change")
        XCTAssertEqual(m.filamentList.count, 4)
        XCTAssertTrue(m.originNote.hasPrefix("Opened with the settings I prepared this file with"))
    }

    /// A file nobody prepared is exactly what it was, and says where its values come from.
    func testAFileThatWasNotPreparedOpensOnThePrintersProfileAndSaysSo() async throws {
        let hub = MockHub(ticking: false)
        let app = AppModel(hub: hub)
        await app.store.refresh()
        let m = try await FileToolsRoute.flow(for: .hubPath("library/models/a/benchy.3mf", name: "Benchy"), preferredPrinter: "u1", app: app)
        XCTAssertNil(m.seed)
        XCTAssertEqual(m.originNote, "These are your printer's own profile values.")
        let earlier = try await FileToolsRoute.flow(for: .hubPath("/Users/t/.local/share/printerpilot/adapt/ab12/owl-u1.3mf", name: "Owl"),
                                                    preferredPrinter: "u1", app: app)
        XCTAssertTrue(earlier.originNote.contains("the settings I prepared it with are not loaded here"),
                      "after a relaunch the registry is empty, and the screen must not imply the tweaks are still in")
    }

    private func seeded(_ hub: MockHub, filaments: [String]) async throws -> SliceFlowModel {
        let printers = try await hub.printers()
        let seed = SliceFlowModel.SliceSeed(printerId: "u1", vendor: "Snapmaker", machine: "Snapmaker U1 (0.4 nozzle)",
                                            process: "0.20 Standard @Snapmaker U1 (0.4 nozzle)", filaments: filaments,
                                            overrides: [("wall_loops", .one("7"))], note: "from the file")
        let m = SliceFlowModel(path: "/adapt/owl-u1.3mf", name: "owl-u1.3mf", hubProvider: { hub }, printersProvider: { printers },
                               preferredPrinter: "u1", pollInterval: 0, seed: seed, pause: { _ in })
        await m.start()
        return m
    }

    /// Opening a prepared file again puts its own values back, so a change to one of them is lost by closing.
    /// REVERT: do not set `openedWith` when the file's settings are applied.
    func testAChangeToASettingThePreparedFileCarriedIsKnown() async throws {
        let m = try await seeded(MockHub(ticking: false), filaments: ["A", "B", "C", "D"])
        XCTAssertEqual(m.overrides.value(for: "wall_loops"), .one("7"))
        XCTAssertFalse(m.changedACarriedSetting, "opening alone changes nothing")
        m.setOverride("wall_loops", to: .one("4"))
        XCTAssertTrue(m.changedACarriedSetting)
    }

    /// REVERT: ignore `seed` in `choosePrinter` and the machine/overrides are the defaults.
    func testTheSettingsOpenOnWhatTheEngineChoseNotOnDefaults() async throws {
        let hub = MockHub(ticking: false)
        let m = try await seeded(hub, filaments: ["A", "B", "C", "D"])
        XCTAssertEqual(m.modelPath, "/adapt/owl-u1.3mf", "the CONVERTED project, not the original")
        XCTAssertEqual(m.overrides.value(for: "wall_loops"), .one("7"), "what the converter carried shows as his changes")
        XCTAssertEqual(m.seededKeys, ["wall_loops"])
        XCTAssertTrue(m.hasFilamentList)
        XCTAssertEqual(m.filamentList, ["A", "B", "C", "D"])
    }

    /// One filament per colour reaches the slice, in order, and a hand-picked single filament replaces the list.
    /// REVERT: stop sending `filamentList` and the hub gets one filament for a four-colour file.
    func testASeededSliceSendsOneFilamentPerColourAndHisEditWins() async throws {
        let hub = MockHub(ticking: false)
        let m = try await seeded(hub, filaments: ["A", "B", "C", "D"])
        m.setOverride("wall_loops", to: .one("9"))                   // his edit over the converter's 7
        await m.slice()
        let sent = await hub.sliceCalls
        XCTAssertEqual(sent.count, 1)
        XCTAssertEqual(sent[0].filamentList, ["A", "B", "C", "D"])
        XCTAssertEqual(sent[0].overrides["wall_loops"], .one("9"), "his edit wins; nothing is put back")
        let body = try JSONSerialization.jsonObject(with: sent[0].body()) as? [String: Any]
        XCTAssertEqual(body?["filament"] as? [String], ["A", "B", "C", "D"])
    }

    func testAnUnseededFlowIsExactlyWhatItWas() async throws {
        let hub = MockHub(ticking: false)
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: "/a.3mf", name: "a.3mf", hubProvider: { hub }, printersProvider: { printers },
                               preferredPrinter: "u1", pollInterval: 0, pause: { _ in })
        await m.start()
        XCTAssertFalse(m.hasFilamentList)
        XCTAssertTrue(m.seededKeys.isEmpty)
        XCTAssertTrue(m.overrides.isEmpty)
        await m.slice()
        let body = try JSONSerialization.jsonObject(with: await hub.sliceCalls[0].body()) as? [String: Any]
        XCTAssertTrue(body?["filament"] is String, "one filament is still sent as before")
    }
}


// MARK: - What he actually SEES (hosted in a real window, real pixels)
//
// An accessibility query certified a keyboard button this week that his phone never drew, so these read the screen.

@MainActor
final class AdaptPreparedRenderTests: XCTestCase {
    private let size = CGSize(width: 390, height: 1600)     // tall, so the whole sheet is laid out and nothing is scrolled away

    private func prepared() async throws -> (AdaptFlowModel, AdaptResult, MockHub) {
        let hub = MockHub(ticking: false)
        let f = AdaptFlowModel(path: "library/models/a/owl.3mf", name: "Owl", hubProvider: { hub }, pollInterval: 0, pause: { _ in })
        await f.start()
        await f.adapt(f.offerRows[0].actions[0])
        guard case .plan(let r) = f.phase else { throw XCTSkip("no plan: \(f.phase)") }
        return (f, r, hub)
    }

    /// Yields the main actor (a plain RunLoop spin does not let SwiftUI's `.task` bodies run, which left the viewer on its spinner).
    private func pause(_ seconds: Double) async {
        try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
        RunLoop.current.run(until: Date().addingTimeInterval(0.05))
    }

    private func allViews(_ v: UIView) -> [UIView] { [v] + v.subviews.flatMap(allViews) }

    private func loadedApp(_ hub: MockHub) async -> AppModel {
        let app = AppModel(hub: hub)
        await app.store.refresh()                      // the printers, as the real app has them by the time a sheet is open
        return app
    }

    private func host<V: View>(_ content: V) -> (UIWindow, UIHostingController<V>) {
        let host = UIHostingController(rootView: content)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.backgroundColor = .white
        window.rootViewController = host
        window.makeKeyAndVisible()
        return (window, host)
    }

    private func snapshot(_ window: UIWindow) -> UIImage {
        UIGraphicsImageRenderer(size: size).image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
    }

    private func save(_ image: UIImage, _ name: String) {
        guard let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty else { return }
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
    }

    /// Fraction of pixels in `rect` (points) that differ clearly from the rect's own corner colour: "something is drawn".
    private func drawnFraction(_ image: UIImage, in rect: CGRect) -> Double {
        guard let cg = image.cgImage else { return 0 }
        let sc = image.scale
        let r = CGRect(x: rect.minX * sc, y: rect.minY * sc, width: rect.width * sc, height: rect.height * sc).integral
        guard let crop = cg.cropping(to: r) else { return 0 }
        let w = crop.width, h = crop.height
        var d = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &d, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4, space: CGColorSpaceCreateDeviceRGB(),
                            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(crop, in: CGRect(x: 0, y: 0, width: w, height: h))
        let bg = (Int(d[0]), Int(d[1]), Int(d[2]))
        var diff = 0
        for i in stride(from: 0, to: d.count, by: 4 * 7) {      // every 7th pixel is plenty
            if abs(Int(d[i]) - bg.0) + abs(Int(d[i + 1]) - bg.1) + abs(Int(d[i + 2]) - bg.2) > 60 { diff += 1 }
        }
        return Double(diff) / Double(d.count / 4 / 7)
    }

    /// THE RENDER IS ON THE PREPARED SHEET AND IT DRAWS THE MODEL. Finds the viewer's own SceneKit view in the window, then
    /// reads the pixels inside its frame.
    /// REVERT: take the `ModelViewer` out of `AdaptPlanCard` and there is no SCNView, so this fails on the first assertion.
    /// REVERT: draw no model (empty parts) and the frame is flat, so the fraction assertion fails.
    func testThePreparedSheetShowsARenderedModelWithRealPixels() async throws {
        let (f, r, hub) = try await prepared()
        let app = await loadedApp(hub)
        let (window, _) = host(ScrollView { AdaptPlanCard(model: f, result: r, onSettings: { _ in }, onQueue: nil).padding(16) }
                .environmentObject(app).environmentObject(app.store))
        defer { window.isHidden = true }
        var scn: SCNView?
        var fraction = 0.0
        let deadline = Date().addingTimeInterval(10)
        while Date() < deadline {
            await pause(0.3)
            scn = allViews(window).compactMap { $0 as? SCNView }.first
            if let scn, scn.window != nil {
                let frame = scn.convert(scn.bounds, to: window)
                fraction = drawnFraction(snapshot(window), in: frame)
                if fraction > 0.04 { break }
            }
        }
        save(snapshot(window), "prepared-sheet")
        let view = try XCTUnwrap(scn, "the prepared sheet has no 3D view at all: he would see no render")
        XCTAssertGreaterThan(view.bounds.height, 300, "and it is a real size, not a sliver")
        XCTAssertGreaterThan(fraction, 0.04, "the 3D view is on screen but nothing is drawn in it (\(fraction))")
    }

    /// The colour question as it is drawn: a suggestion, labelled, with a reason per colour, and the unknown tools hollow.
    /// (The words on it are asserted by the UI test, which can read them; this one saves what it looks like.)
    func testTheColourQuestionIsDrawn() async throws {
        let hub = MockHub(ticking: false, adaptMode: .colours)
        let f = AdaptFlowModel(path: "library/models/a/owl.3mf", name: "Owl", hubProvider: { hub }, pollInterval: 0, pause: { _ in })
        await f.start()
        await f.adapt(try XCTUnwrap(f.offerRows.first { $0.printer.id == "u1" }).actions[0])
        let app = await loadedApp(hub)
        let (window, _) = host(ScrollView { AdaptOfferView(model: f, onLeave: {}).padding(16) }
            .environmentObject(app).environmentObject(app.store))
        defer { window.isHidden = true }
        await pause(2.0)
        save(snapshot(window), "colour-question")
        let frame = CGRect(x: 0, y: 0, width: 390, height: 700)
        XCTAssertGreaterThan(drawnFraction(snapshot(window), in: frame), 0.02, "the colour question is actually drawn")
    }
}
