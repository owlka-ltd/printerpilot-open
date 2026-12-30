import ClaudeTabCore
import XCTest

/// A hand-off card sits
/// where it was handed over, and every later message comes BELOW it.
final class JobPlacementTests: XCTestCase {
    private func turn(_ role: String, _ text: String, at: Double, taskId: String? = nil) -> ChatTurn {
        ChatTurn(role: role, text: text, at: at, payload: taskId.map { ChatTurnPayload(kind: "owlka_task", taskId: $0) })
    }

    /// The user's shape: he asks, the assistant hands it to Owlka, then he and the assistant talk on. The card goes under the
    /// handing turn (index 1), not after the last message (index 3).
    /// MUTATION: draw every card after the last row (the old pinned-to-bottom transcript) -> the card is under row 3, red.
    func testACardSitsUnderTheTurnThatHandedItOverNotUnderTheNewestMessage() {
        let turns = [
            turn("customer", "Download it via the app", at: 100),
            turn("assistant", "Passing this to Owlka.", at: 110, taskId: "task-a"),
            turn("customer", "Are the right files in the library now?", at: 500),
            turn("assistant", "Both are there.", at: 520),
        ]
        let job = ChatOwlkaJob(id: "task-a", title: "x", stage: .pickedUp, stageAt: [.sent: 111, .pickedUp: 200], taskId: "task-a")
        let placed = ChatJobPlacement.place([job], turns: turns, drawn: [0, 1, 2, 3])
        XCTAssertEqual(placed.after[1]?.map(\.id), ["task-a"])
        XCTAssertNil(placed.after[3], "the card is pinned under the newest message again")
        XCTAssertTrue(placed.leading.isEmpty)
    }

    /// No handing turn found (an outbox hand-off, an old server): by time, under the last turn at or before it was sent.
    func testWithoutAHandingTurnItGoesByWhenItWasSent() {
        let turns = [turn("customer", "a", at: 100), turn("assistant", "b", at: 200), turn("customer", "c", at: 300)]
        let job = ChatOwlkaJob(id: "out-1", title: "x", stage: .sent, stageAt: [.sent: 250])
        XCTAssertEqual(ChatJobPlacement.place([job], turns: turns, drawn: [0, 1, 2]).after[1]?.map(\.id), ["out-1"])
    }

    /// The handing turn is a tool step (not drawn): the card goes under the nearest drawn row above it.
    func testAnUndrawnAnchorFallsBackToTheRowAbove() {
        let turns = [turn("customer", "a", at: 100), turn("tool", "ran", at: 110, taskId: "task-b"), turn("assistant", "b", at: 120)]
        let job = ChatOwlkaJob(id: "task-b", title: "x", stage: .working, stageAt: [.sent: 110], taskId: "task-b")
        XCTAssertEqual(ChatJobPlacement.place([job], turns: turns, drawn: [0, 2]).after[0]?.map(\.id), ["task-b"])
    }

    /// Sent before the first loaded turn: drawn first, never last.
    func testACardOlderThanEveryTurnLeads() {
        let turns = [turn("customer", "a", at: 500)]
        let job = ChatOwlkaJob(id: "old", title: "x", stage: .done, stageAt: [.sent: 10, .done: 20])
        let placed = ChatJobPlacement.place([job], turns: turns, drawn: [0])
        XCTAssertEqual(placed.leading.map(\.id), ["old"])
        XCTAssertTrue(placed.after.isEmpty)
    }

    /// Two cards under one turn keep the order they were sent in.
    func testTwoCardsUnderOneTurnAreOldestFirst() {
        let turns = [turn("customer", "a", at: 100)]
        let late = ChatOwlkaJob(id: "late", title: "x", stage: .sent, stageAt: [.sent: 300])
        let early = ChatOwlkaJob(id: "early", title: "x", stage: .sent, stageAt: [.sent: 200])
        XCTAssertEqual(ChatJobPlacement.place([late, early], turns: turns, drawn: [0]).after[0]?.map(\.id), ["early", "late"])
    }

    /// The handing turn's task id is read off the wire (`payload.task_id`).
    func testTheHandingTurnsTaskIdIsDecoded() throws {
        let json = #"{"role":"assistant","text":"Passing this to Owlka.","at":1,"payload":{"kind":"owlka_task","event":"handed","task_id":"task-z"}}"#
        XCTAssertEqual(try ChatCodec.decode(ChatTurn.self, Data(json.utf8)).payload?.taskId, "task-z")
    }

    /// Progress stays visible as ONE small line while the card scrolls away with the conversation.
    func testAHandOffUnderWayHasOneProgressLine() {
        let job = ChatOwlkaJob(id: "j", title: "x", stage: .working, stageAt: [.sent: 0, .working: 60])
        let p = ChatOwlkaJob.progressLine([job], now: 60 + 12 * 60)
        XCTAssertEqual(p?.line, "Owlka has your request: Working (12 min so far)")
        XCTAssertEqual(p?.jobId, "j")
        XCTAssertNil(ChatOwlkaJob.progressLine([ChatOwlkaJob(id: "d", title: "x", stage: .done)], now: 0), "a done card has no line")
        let waiting = ChatOwlkaJob(id: "w", title: "x", stage: .waitingForYou)
        XCTAssertNil(ChatOwlkaJob.progressLine([job, waiting], now: 0), "the waiting line already speaks")
    }
}
