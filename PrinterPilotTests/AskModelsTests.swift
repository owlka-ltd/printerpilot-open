import XCTest
@testable import PrinterPilot

/// The phone reads what the hub sends for the three asks. The fixtures in `Fixtures/ask-wire/` are the hub's REAL answers,
/// written by the hub's own tests (`WRITE_ASK_WIRE=1`), and the hub fails a test if an answer changes shape, so a decoder
/// that drifts from the hub fails here or there and not on a customer's phone.
final class AskModelsTests: XCTestCase {
    private func fixture(_ name: String) throws -> Data {
        let url = try XCTUnwrap(Bundle(for: AskModelsTests.self).url(forResource: name, withExtension: "json"),
                                "the fixture \(name).json is not in the test bundle: add Fixtures/ask-wire/ to PrinterPilotTests")
        return try Data(contentsOf: url)
    }
    private func decode<T: Decodable>(_ type: T.Type, _ name: String) throws -> T {
        try HubCoding.decode(type, from: try fixture(name))
    }

    // MARK: design

    /// REVERT: drop `source`, `intent` or `ai` from `CadRevision` and an AI design stops saying it is one and what it chose.
    func testADesignTheAIMadeSaysSoAndWhatItChose() throws {
        let a = try decode(AskedDesign.self, "design-created")
        XCTAssertTrue(a.created)
        let rev = try XCTUnwrap(a.revision)
        XCTAssertEqual(rev.source, "ai")
        XCTAssertNil(rev.previous, "a first version has nothing before it")
        XCTAssertEqual(rev.intent, "a hook that holds a broom handle", "the customer's own words, as typed")
        XCTAssertEqual(rev.shapeKind, "wall_hook")
        XCTAssertEqual(rev.ai?.shape, "wall_hook")
        XCTAssertFalse(rev.checks.isEmpty, "the hub's checks come with it: an AI design is checked like any other")
        let c = try XCTUnwrap(rev.ai?.changes?.first)
        XCTAssertEqual(c.label, "how far the hook sticks out")
        XCTAssertEqual(c.sentence, "How far the hook sticks out: 30 to 40 mm (room for a handle)")
        XCTAssertEqual(a.info?.shapeName, rev.ai?.shapeName)
    }

    /// A refusal is a normal answer carrying the hub's own sentence, and it has no revision to show.
    /// REVERT: build a `revision` regardless of `created` and a refusal opens an empty result screen.
    func testARefusedDesignHasTheHubsSentenceAndNothingToShow() throws {
        let a = try decode(AskedDesign.self, "design-refused")
        XCTAssertFalse(a.created)
        XCTAssertNil(a.revision)
        XCTAssertTrue(a.message.hasSuffix("Nothing was made."), a.message)
    }

    func testAChangedRevisionNamesTheVersionItCameFromAndWhatChanged() throws {
        let r = try decode(CadRevisionChange.self, "revise-changed")
        XCTAssertTrue(r.changed)
        let rev = try XCTUnwrap(r.revision)
        XCTAssertNotNil(rev.previous, "undo goes back to this")
        XCTAssertEqual(rev.source, "ai")
        let c = try XCTUnwrap(rev.ai?.changes?.first)
        XCTAssertEqual(c.sentence, "How far the hook sticks out: 40 to 60 mm (longer)")
    }

    func testAnInstructionTheAICouldNotActOnIsNotAChange() throws {
        let r = try decode(CadRevisionChange.self, "revise-unchanged")
        XCTAssertFalse(r.changed)
        XCTAssertNil(r.revision)
        XCTAssertTrue(r.message.hasSuffix("Nothing was changed."), r.message)
    }

    func testARevertedVersionIsTheCustomersNotTheAIs() throws {
        let rev = try decode(CadRevision.self, "design-reverted")
        XCTAssertEqual(rev.source, "customer")
        XCTAssertNotNil(rev.previous)
        XCTAssertEqual(rev.intent, "Went back to an earlier version.")
    }

    // MARK: why and capabilities

    func testAnAnswerCarriesTheFactsItRestsOn() throws {
        let a = try decode(AskWhyAnswer.self, "why-answered")
        XCTAssertTrue(a.answered)
        XCTAssertTrue(a.basedOn?.contains("failure class") == true)
        let facts = try XCTUnwrap(a.facts?.facts)
        XCTAssertEqual(facts.first { $0.label == "failure class" }?.shownValue, "warp")
        XCTAssertEqual(facts.first { $0.label == "failed at layer" }?.shownValue, "40")
        XCTAssertNil(facts.first { $0.label == "slicer settings used" }?.shownValue, "a structured value is shown by its label only")
    }

    func testNothingRecordedIsAnAnswerThatSaysSo() throws {
        let a = try decode(AskWhyAnswer.self, "why-nothing")
        XCTAssertFalse(a.answered)
        XCTAssertTrue(a.answer.contains("nothing recorded"))
    }

    func testCapabilitiesSayWhatCanAndCannotBeAsked() throws {
        let c = try decode(AskCapabilities.self, "capabilities")
        XCTAssertFalse(c.aiReady)
        XCTAssertFalse((c.aiNote ?? "").isEmpty)
        XCTAssertFalse((c.design?.cannot ?? []).isEmpty)
        XCTAssertNotNil(c.slice?.can)
    }

    // MARK: slice

    /// REVERT: drop `ai` from `AdaptResult` and an ask finishes with no sign of what was changed.
    func testASliceAskCarriesTheTypedEditsTheChangesAndTheSliceBehindIt() throws {
        let job = try decode(AdaptJob.self, "adapt-asked")
        let r = try XCTUnwrap(job.result)
        XCTAssertTrue(r.isReady)
        let asked = try XCTUnwrap(r.ai?.asked)
        XCTAssertEqual(asked.request, "make this stronger")
        XCTAssertEqual(asked.edits?.first?.key, "wall_loops")
        XCTAssertEqual(asked.edits?.first?.value, .string("7"), "kept as the hub normalised it, to be sent back verbatim")
        let c = try XCTUnwrap(asked.changes?.first)
        XCTAssertEqual(c.name, "Wall count")
        XCTAssertNotNil(c.from)
        XCTAssertNotNil(r.sliceJobId, "what 'why' is answered from")
        XCTAssertTrue((r.changes ?? []).contains { $0.kind == "asked" && $0.text.contains("as you asked") })
    }

    // MARK: what goes to the hub

    func testAnApplyRequestSendsTheAskAndTheReplayAndNothingElseWhenOmitted() throws {
        let plain = try HubCoding.makeEncoder().encode(AdaptApplyRequest(path: "a.3mf", printer: "u1"))
        let obj = try XCTUnwrap(JSONSerialization.jsonObject(with: plain) as? [String: Any])
        XCTAssertNil(obj["request"])
        XCTAssertNil(obj["asked"])
        let ask = AdaptApplyRequest(path: "a.3mf", printer: "u1", request: "make it stronger",
                                    asked: [AskEdit(key: "wall_loops", value: .string("4"), why: "stronger")])
        let sent = try XCTUnwrap(JSONSerialization.jsonObject(with: try HubCoding.makeEncoder().encode(ask)) as? [String: Any])
        XCTAssertEqual(sent["request"] as? String, "make it stronger")
        let edits = try XCTUnwrap(sent["asked"] as? [[String: Any]])
        XCTAssertEqual(edits.first?["key"] as? String, "wall_loops", "a setting NAME is a value here, never a mangled key")
        XCTAssertEqual(edits.first?["value"] as? String, "4")
    }

    func testWhySubjectsMatchWhatTheHubExpects() {
        XCTAssertEqual(AskWhySubject.check(design: "d", revision: "r").json as? [String: String], ["kind": "check", "id": "d", "revision": "r"])
        XCTAssertEqual(AskWhySubject.slice(job: "j").json as? [String: String], ["kind": "slice", "id": "j"])
        XCTAssertEqual(AskWhySubject.print(attempt: "a").json as? [String: String], ["kind": "print", "id": "a"])
        XCTAssertEqual(AskWhySubject.setting(key: "wall_loops").json as? [String: String], ["kind": "setting", "key": "wall_loops"])
    }

    /// The hub's `reason` and `fix` are the sentence. A 503 here is NOT the kill switch.
    /// REVERT: route these through `check` and a missing design engine reads as "the kill switch is on".
    func testTheHubsOwnSentenceSurvivesForEveryRefusal() {
        let body = Data(#"{"reason":"No AI is set up on this hub.","fix":"Sign in to Claude on the Mac."}"#.utf8)
        for status in [422, 502, 503, 409] {
            XCTAssertThrowsError(try HTTPHubClient.askCheck(status: status, data: body)) { e in
                XCTAssertEqual(e as? HubError, .server(status: status, message: "No AI is set up on this hub. Sign in to Claude on the Mac."))
            }
        }
        XCTAssertThrowsError(try HTTPHubClient.askCheck(status: 401, data: body)) { XCTAssertEqual($0 as? HubError, .unauthorized) }
        XCTAssertThrowsError(try HTTPHubClient.askCheck(status: 500, data: Data())) {
            XCTAssertEqual(($0 as? HubError)?.message, "The hub could not do that, and did not say why.")
        }
        XCTAssertNoThrow(try HTTPHubClient.askCheck(status: 201, data: Data()))
    }

    // MARK: what a change did

    func testTheDeltaSaysWhatChangedToTimeAndFilamentAndNothingWhenItCannot() {
        let before = AdaptNumbers(timeS: 35100, timeText: "9 h 45 min", filamentG: 198)
        let after = AdaptNumbers(timeS: 37800, timeText: "10 h 30 min", filamentG: 211)
        XCTAssertEqual(AskDelta.lines(before: before, after: after), [
            "Print time 10 h 30 min instead of 9 h 45 min, 45 min longer.",
            "Filament 211 g instead of 198 g, 13 g more."])
        let less = AdaptNumbers(timeS: 34200, timeText: "9 h 30 min", filamentG: 184)
        XCTAssertEqual(AskDelta.lines(before: before, after: less), [
            "Print time 9 h 30 min instead of 9 h 45 min, 15 min shorter.",
            "Filament 184 g instead of 198 g, 14 g less."])
        XCTAssertEqual(AskDelta.lines(before: before, after: AdaptNumbers(timeS: 35110, timeText: "9 h 45 min", filamentG: 198.2)), [
            "Print time is about the same (9 h 45 min).", "Filament is about the same (198.2 g)."])
        XCTAssertEqual(AskDelta.lines(before: nil, after: after), [], "a difference needs both numbers")
        XCTAssertEqual(AskDelta.lines(before: AdaptNumbers(), after: AdaptNumbers()), [])
        XCTAssertEqual(AskDelta.duration(3600 * 2), "2 h")
    }

    func testAChangeReadsAsASentenceEvenWhenTheHubGaveNoBeforeValue() {
        let c = AskChange(key: "k", label: nil, from: nil, to: .bool(true), unit: nil, why: nil)
        XCTAssertEqual(c.sentence, "K: not set to on")
    }
}
