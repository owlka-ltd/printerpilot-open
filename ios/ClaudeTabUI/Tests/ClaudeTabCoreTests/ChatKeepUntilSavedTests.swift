import Testing
import Foundation
@testable import ClaudeTabCore

/// A 202 is "accepted", not "saved": the message stays until the saved transcript holds its client id.
@Suite struct ChatKeepUntilSavedTests {
    func dec<T: Decodable>(_ t: T.Type, _ s: String) throws -> T { try ChatCodec.decode(t, Data(s.utf8)) }
    func mine(_ cid: String?) -> ChatTurn {
        ChatTurn(role: "customer", text: "follow-up", payload: ChatTurnPayload(who: "Alex", clientId: cid))
    }
    func openState(_ p: PendingSend = PendingSend(clientId: "c1", threadId: "t", text: "follow-up")) -> ChatState {
        var s = ChatState(); s.open("t"); s.queue(p); return s
    }
    func thread(_ turns: [ChatTurn], status: String = "running", job: String? = "j") -> ChatThreadDetail {
        ChatThreadDetail(threadId: "t", status: status, jobId: job, transcript: turns)
    }

    @Test func clientIdDecodesOnACustomerTurn() throws {
        let t = try dec(ChatTurn.self, #"{"role":"customer","text":"hi","payload":{"who":"Alex","client_id":"abc"}}"#)
        #expect(t.payload?.clientId == "abc")
    }

    @Test func staysAfter202ThenIsConfirmedByTheTranscript() {
        var s = openState()
        s.markAccepted("c1", jobId: "j", at: 1000)
        #expect(s.pending.count == 1 && s.pending[0].isAwaitingConfirmation && s.pending[0].failed == nil)
        // a transcript without it: still there, not failed (job still running, inside the window)
        s.apply(thread: thread([mine("older")]), now: 1010)
        #expect(s.pending.count == 1 && s.pending[0].failed == nil)
        // the transcript has it
        s.apply(thread: thread([mine("older"), mine("c1")]), now: 1010)
        #expect(s.pending.isEmpty)
    }

    @Test func notDrawnTwiceOnceTheTranscriptHasIt() {
        var s = openState()
        s.markAccepted("c1", jobId: "j", at: 1000)
        s.apply(thread: thread([mine("c1")]), now: 1010)
        #expect(s.turns.filter(\.isCustomer).count == 1)
        #expect(s.pending.isEmpty)   // the same mutation that brought the turn took the phone's copy away
    }

    @Test func missingAfterTheJobEndsFailsWithRetryAndRetryKeepsTheClientId() {
        var s = openState()
        s.markAccepted("c1", jobId: "j", at: 1000)
        s.apply(thread: thread([mine("older")], status: "idle", job: nil), now: 1010)
        let p = s.pending[0]
        #expect(p.failed == ChatState.didNotArrive && !p.isAwaitingConfirmation)
        #expect(s.newlyUnconfirmed == ["c1"])
        s.markRetrying("c1")
        #expect(s.pending[0].clientId == "c1" && s.pending[0].failed == nil && s.pending[0].acceptedAt == nil)
        s.markAccepted("c1", jobId: "j2", at: 2000)
        s.apply(thread: thread([mine("older"), mine("c1")]), now: 1010)
        #expect(s.pending.isEmpty)
    }

    @Test func missingAfterTheWindowFailsEvenWhileTheJobRuns() {
        var s = openState()
        s.markAccepted("c1", jobId: "j", at: 1000)
        s.apply(thread: thread([mine("older")]), now: 1010)
        #expect(s.failUnconfirmed(now: 1000 + ChatState.confirmWindow - 1) == false)
        #expect(s.failUnconfirmed(now: 1000 + ChatState.confirmWindow) == true)
        #expect(s.pending[0].failed == ChatState.didNotArrive)
    }

    @Test func aGoneJobFailsIt() {
        var s = openState()
        s.markAccepted("c1", jobId: "j", at: 1000)
        s.apply(thread: thread([mine("older")]))        // running
        s.jobGone()
        s.apply(thread: thread([mine("older")]), now: 1010)
        #expect(s.pending[0].failed == ChatState.didNotArrive)
    }

    @Test func anOldThreadWithoutClientIdsNeverDropsAnUnsavedMessage() {
        var s = openState()
        s.markAccepted("c1", jobId: "j", at: 1000)
        // customer turns exist but none carries a client_id (a thread from before this change), and the message is not
        // among them
        s.apply(thread: thread([mine(nil), mine(nil)]), now: 1010)
        #expect(s.pending.count == 1)                        // still there, not dropped
        s.apply(thread: thread([mine(nil), mine(nil)], status: "idle", job: nil), now: 1020)
        #expect(s.pending.count == 1 && s.pending[0].failed == ChatState.didNotArrive)
    }

    @Test func aJobEndedVerdictWaitsForTheGracePeriod() {
        var s = openState()
        s.markAccepted("c1", jobId: "j", at: 1000)
        s.apply(thread: thread([mine("older")], status: "idle", job: nil), now: 1000 + ChatState.confirmGrace - 1)
        #expect(s.pending[0].failed == nil && s.pending[0].isAwaitingConfirmation)
        s.apply(thread: thread([mine("older")], status: "idle", job: nil), now: 1000 + ChatState.confirmGrace)
        #expect(s.pending[0].failed == ChatState.didNotArrive)
    }

    @Test func failingClearsTheJobId() {
        var s = openState()
        s.markAccepted("c1", jobId: "j", at: 1000)
        s.markFailed("c1", "x")
        #expect(s.pending[0].jobId == nil && s.pending[0].acceptedAt == nil)
    }

    @Test func noCustomerTurnsAtAllIsNotTheLegacyCase() {
        var s = openState()
        s.markAccepted("c1", jobId: "j", at: 1000)
        s.apply(thread: thread([], status: "idle", job: nil), now: 1010)
        #expect(s.pending.count == 1 && s.pending[0].failed == ChatState.didNotArrive)
    }

    @Test func anOldPendingFileWithoutTheNewFieldsStillReads() throws {
        let p = try JSONDecoder().decode(PendingSend.self, from: Data(#"{"clientId":"x","threadId":"t","text":"hi","attachments":[]}"#.utf8))
        #expect(p.acceptedAt == nil && p.jobId == nil)
    }
}
