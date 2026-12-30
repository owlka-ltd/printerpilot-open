import XCTest
@testable import ClaudeTabCore

/// A REQUEST HANDED TO OWLKA, AS A JOB CARD (PrinterPilot redesign, section 7; the hub's
/// `claude_tab/owlka_tasks.job_cards`). Each test names the MUTATION that turns it red.
final class OwlkaJobCardTests: XCTestCase {
    private let json = """
    {"working": false, "owlka_jobs": [{"id": "task-1", "title": "Make speed changes work on the A1", "stage": "waiting_for_you",
      "stage_at": {"sent": 1000, "picked_up": 1060, "working": 1120, "waiting_for_you": 3580}, "stalled": false, "failed": null,
      "line": "Waiting for you in Owlka.", "resend": false, "task_id": "task-1"}]}
    """

    /// The hub's JSON decodes, stage names and all. MUTATION: decode `stage_at` with converted keys -> the times vanish -> red.
    func testTheHubsJobCardsDecode() throws {
        let a = try ChatCodec.decode(ChatActivity.self, Data(json.utf8))
        let job = try XCTUnwrap(a.owlkaJobs?.first)
        XCTAssertEqual(job.stage, .waitingForYou)
        XCTAssertEqual(job.stageAt[.pickedUp], 1060)
        XCTAssertEqual(job.title, "Make speed changes work on the A1")
        XCTAssertEqual(ChatOwlkaJob.waitingLine(a.owlkaJobs), "1 request waiting for you")
        // An older server sends no jobs: nothing is drawn and nothing breaks.
        XCTAssertNil(try ChatCodec.decode(ChatActivity.self, Data(#"{"working": true}"#.utf8)).owlkaJobs)
    }

    /// FIVE STAGES, EACH WITH ITS TIME: done stages show when (Working shows how long), the current one how long so far, the
    /// rest nothing. MUTATION: mark every stage up to and including the current one as done -> red.
    func testTheFiveStagesSayWhatIsTrueNow() throws {
        let job = try XCTUnwrap(try ChatCodec.decode(ChatActivity.self, Data(json.utf8)).owlkaJobs?.first)
        let steps = job.steps(now: 3580 + 360, clock: { "t\(Int($0))" })
        XCTAssertEqual(steps.map(\.0), [.sent, .pickedUp, .working, .waitingForYou, .done])
        XCTAssertEqual(steps.map(\.1), [.done("t1000"), .done("t1060"), .done("41 min"), .current("6 min so far"), .toCome])
        let done = ChatOwlkaJob(id: "j", title: "x", stage: .done, stageAt: [.sent: 0, .done: 600])
        XCTAssertEqual(done.steps(now: 900, clock: { "t\(Int($0))" }).last?.1, .done("t600"), "done is done, never 'so far'")
        XCTAssertNil(ChatOwlkaJob.waitingLine([done]))
    }

    /// A card with nothing more to happen (done, failed, never picked up) is "settled" and drawn as one line; one still moving
    /// or waiting for him is not. MUTATION: make `isSettled` always false -> the 9-day-old card fills the chat again -> red.
    func testASettledCardIsOneThatCannotChangeWithoutHim() {
        XCTAssertTrue(ChatOwlkaJob(id: "a", title: "x", stage: .done).isSettled)
        XCTAssertTrue(ChatOwlkaJob(id: "b", title: "x", stage: .working, failed: "boom").isSettled)
        XCTAssertTrue(ChatOwlkaJob(id: "c", title: "x", stage: .sent, stalled: true).isSettled)
        XCTAssertFalse(ChatOwlkaJob(id: "d", title: "x", stage: .sent).isSettled)
        XCTAssertFalse(ChatOwlkaJob(id: "e", title: "x", stage: .waitingForYou).isSettled, "his OK is still wanted: shown in full")
        XCTAssertEqual(ChatOwlkaJob(id: "c", title: "x", stage: .sent, stalled: true).settledWord, "Not picked up")
    }
}
