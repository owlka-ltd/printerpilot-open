import Foundation
import Testing
@testable import ClaudeTabCore

/// The Owlka parity rules: the status block's words, no tool rows, the tab strip, always one tab.
@Suite("Owlka parity")
struct OwlkaParityTests {
    func dec<T: Decodable>(_ t: T.Type, _ s: String) throws -> T { try ChatCodec.decode(t, Data(s.utf8)) }

    // MARK: the status block (ports of Owlka's wireFacts / elapsedLabel / friendlyModelName)

    @Test func elapsedReadsLikeOwlka() {
        #expect(ChatStatus.elapsedLabel(since: 0, now: 9) == "9s")
        #expect(ChatStatus.elapsedLabel(since: 0, now: 288) == "4m 48s")
        #expect(ChatStatus.elapsedLabel(since: 0, now: 3900) == "1h 05m")
        #expect(ChatStatus.elapsedLabel(since: 10, now: 5) == "0s")
    }

    @Test func modelNamesAreFriendly() {
        #expect(ChatStatus.friendlyModelName("claude-opus-5-5") == "Opus 5.5")
        #expect(ChatStatus.friendlyModelName("claude-opus-5[1m]") == "Opus 5 (1M context)")
        #expect(ChatStatus.friendlyModelName("opus") == "Opus")
        #expect(ChatStatus.friendlyModelName("claude-sonnet-4-5-20250929") == "Sonnet 4.5")
        #expect(ChatStatus.friendlyModelName("gpt-x") == nil)
    }

    @Test func theStatusBlockSaysWhatOwlkaSays() {
        let a = ChatActivity(working: true, turnStartedAt: 1000, lastReplyAt: 1011, lastSentAt: 1000, tasks: 1, agents: 1,
                             agentsDetail: [ChatAgentDetail(description: "Sample App strict field discipline", model: "claude-opus-5-5", startedAt: 1100)],
                             model: "claude-opus-5-5")
        #expect(ChatStatus.workingLine(a, busy: true, jobElapsed: nil, now: 1288) == "Working · 4m 48s")
        #expect(ChatStatus.lines(a, lastReplyAt: nil, lastSentAt: nil, now: 1288) == [
            "Replied 4m 37s ago", "1 task running (1 agent)", "Opus agent: Sample App strict field discipline", "Main agent: Opus 5.5"])
    }

    @Test func sentNotRepliedWhenThePersonSpokeLast() {
        let a = ChatActivity(lastReplyAt: 100, lastSentAt: 200)
        #expect(ChatStatus.lines(a, lastReplyAt: nil, lastSentAt: nil, now: 260) == ["Sent 1m 00s ago"])
    }

    @Test func anAbsentFieldSaysNothingNeverZero() {
        #expect(ChatStatus.lines(nil, lastReplyAt: nil, lastSentAt: nil, now: 5).isEmpty)
        #expect(ChatStatus.lines(ChatActivity(tasks: 0, agents: 0), lastReplyAt: nil, lastSentAt: nil, now: 5).isEmpty)
        #expect(ChatStatus.workingLine(nil, busy: false, jobElapsed: nil, now: 5) == nil)
        // an older server with no activity: "Replied" comes from the transcript, the job's elapsed drives Working
        #expect(ChatStatus.lines(nil, lastReplyAt: 0.0 + 40, lastSentAt: 30, now: 100) == ["Replied 1m 00s ago"])
        #expect(ChatStatus.workingLine(nil, busy: true, jobElapsed: 65, now: 1000) == "Working · 1m 05s")
    }

    @Test func manyAgentsAreCappedAtFiveWithElapsed() {
        let d = (1...7).map { ChatAgentDetail(description: "job \($0)", model: "sonnet", startedAt: 0) }
        let rows = ChatStatus.agentRows(d, now: 30)
        #expect(rows.count == 6 && rows[0] == "Sonnet agent: job 1 · 30s" && rows[5] == "+2 more agents")
        #expect(ChatStatus.agentRow(ChatAgentDetail(description: "", model: nil), now: 0, showElapsed: false) == "Agent")
    }

    @Test func activityDecodesFromTheEngineShape() throws {
        let t = try dec(ChatThreadSummary.self, #"{"thread_id":"a","created":5,"updated":9,"activity":{"working":false,"tasks":2,"agents":1,"agents_detail":[{"description":"x","model":"claude-opus-5-5","started_at":3}],"model":"opus","last_reply_at":8}}"#)
        #expect(t.created == 5 && t.activity?.tasks == 2 && t.activity?.agentsDetail?.first?.startedAt == 3)
        #expect(t.dot == .working)              // background work running: the tab is not idle
        let j = try dec(ChatJob.self, #"{"job_id":"j","thread_id":"a","state":"running","activity":{"working":true,"turn_started_at":1}}"#)
        #expect(j.activity?.turnStartedAt == 1)
    }

    // MARK: the transcript

    @Test func toolTurnsAreNotRowsButAreTheLatestSteps() {
        let turns = [ChatTurn(role: "customer", text: "q1"), ChatTurn(role: "tool", text: "old step", tool: "Bash"),
                     ChatTurn(role: "assistant", text: "a1"), ChatTurn(role: "customer", text: "q2"),
                     ChatTurn(role: "tool", text: "step 1", tool: "Read"), ChatTurn(role: "assistant", text: "progress"),
                     ChatTurn(role: "tool", text: "step 2", tool: "mcp__sample__create"), ChatTurn(role: "assistant", text: "  ")]
        let rows = ChatRow.rows(turns)
        #expect(rows.count == 4)                    // two YOU, two CLAUDE (the blank one is not a row)
        #expect(!rows.contains { if case .claude(_, let t) = $0 { return t.text.trimmingCharacters(in: .whitespaces).isEmpty }; return false })
        #expect(ChatRow.latestSteps(turns).map(\.text) == ["step 1", "step 2"])
    }

    @Test func customKindsGoToTheAppsRowHook() {
        let p = ChatTurn(role: "tool", text: "Do it?", payload: ChatTurnPayload(kind: "proposal"))
        let rows = ChatRow.rows([p], customKinds: ["proposal"])
        guard case .custom = rows.first else { Issue.record("expected a custom row"); return }
        #expect(ChatRow.rows([p]).isEmpty)          // not asked for: a tool turn is not drawn
    }

    // MARK: the tab strip and ALWAYS ONE TAB

    @Test func theStripIsOldestFirstAndDoesNotJumpWhenATabUpdates() {
        var s = ChatState()
        s.apply(threads: ChatThreadsResponse(threads: [
            ChatThreadSummary(threadId: "b", title: "B", created: 20, updated: 999),
            ChatThreadSummary(threadId: "a", title: "A", created: 10, updated: 50),
            ChatThreadSummary(threadId: "c", title: "C", created: 30, updated: 60)]))
        #expect(s.strip.map(\.threadId) == ["a", "b", "c"])
        s.insertNew(ChatThreadSummary(threadId: "d", title: "", created: 40))
        #expect(s.strip.last?.threadId == "d" && s.strip.last?.displayTitle == "New chat")
    }

    /// MUTATION: drop the `threadActivity` line in `apply(threads:)` -> red. An idle open conversation is not polled, so its
    /// hand-over card sat at "Sent" while Owlka picked it up and finished it (UX sweep).
    @Test func anIdleOpenConversationsHandOverCardMovesWithTheList() {
        var s = ChatState()
        func list(_ stage: ChatOwlkaJob.Stage) -> ChatThreadsResponse {
            ChatThreadsResponse(threads: [ChatThreadSummary(threadId: "a", title: "A", activity: ChatActivity(owlkaJobs: [
                ChatOwlkaJob(id: "task-1", title: "Show each print's time", stage: stage)]))])
        }
        s.apply(threads: list(.sent))
        s.open("a")
        #expect(s.activity?.owlkaJobs?.first?.stage == .sent)
        #expect(!s.shouldPoll, "idle: only the list poll reaches it")
        s.apply(threads: list(.pickedUp))
        #expect(s.activity?.owlkaJobs?.first?.stage == .pickedUp, "the card moved with the list")
        s.apply(threads: list(.done))
        #expect(s.activity?.owlkaJobs?.first?.stage == .done)
        // Another conversation's card never lands on the open one.
        s.apply(threads: ChatThreadsResponse(threads: [ChatThreadSummary(threadId: "b", title: "B", activity: ChatActivity(owlkaJobs: []))]))
        #expect(s.activity?.owlkaJobs?.first?.stage == .done)
    }

    @Test func closingATabOpensItsNeighbourOrANewOne() {
        #expect(ChatLanding.afterClosing("b", in: ["a", "b", "c"]) == .open("a"))
        #expect(ChatLanding.afterClosing("a", in: ["a", "b", "c"]) == .open("b"))
        #expect(ChatLanding.afterClosing("c", in: ["a", "b", "c"]) == .open("b"))
        #expect(ChatLanding.afterClosing("a", in: ["a"]) == .create)
        #expect(ChatLanding.afterClosing("zz", in: []) == .create)
    }

    @Test func aTabWithAQuestionNeedsYou() {
        #expect(ChatDot.of(status: "needs_answer", session: nil) == .waiting)
        #expect(ChatDot.of(status: "running", session: nil) == .working)
        #expect(ChatDot.of(status: "idle", session: nil) == .idle)
    }

    @Test func backgroundAgentsKeepThePollGoingAfterTheTurnEnds() {
        var s = ChatState(); s.open("t")
        s.apply(thread: ChatThreadDetail(threadId: "t", status: "idle", transcript: [], activity: ChatActivity(working: false, tasks: 1, agents: 1)))
        #expect(s.shouldPoll && !s.isBusy)
        s.apply(thread: ChatThreadDetail(threadId: "t", status: "idle", transcript: [], activity: ChatActivity(working: false, tasks: 0, agents: 0)))
        #expect(!s.shouldPoll)
    }

    @Test func severalFilesGoInOneMessage() {
        #expect(ChatAttachmentPlan.defaultMessage(images: 2, files: 0) == "Here are 2 photos.")
        #expect(ChatAttachmentPlan.defaultMessage(images: 1, files: 0) == "Here's a photo.")
        #expect(ChatAttachmentPlan.defaultMessage(images: 1, files: 1) == "Here are some files.")
    }

    @Test func anAppCanReadItsOwnPayloadKeysAndPagedThreadsSayWhereNextIs() throws {
        struct Mine: Decodable { var fix: String; var options: [String] }
        let t = try dec(ChatTurn.self, #"{"role":"assistant","text":"No.","payload":{"kind":"refusal","fix":"Heat the bed first.","options":["a","b"],"image":{"attachment_id":"x"}}}"#)
        #expect(t.payloadJSON?["fix"]?.string == "Heat the bed first.")
        #expect(t.payloadJSON?["image"]?["attachment_id"]?.string == "x")
        #expect(t.decodePayload(Mine.self)?.options == ["a", "b"])
        let d = try dec(ChatThreadDetail.self, #"{"thread_id":"t","from":0,"next_from":40,"transcript":[]}"#)
        #expect(d.nextFrom == 40)
        #expect(try dec(ChatThreadDetail.self, #"{"thread_id":"t","transcript":[]}"#).nextFrom == nil)
    }

    /// Review finding: an unsent message lived only in memory, so a force-quit lost the words and the photo. The store
    /// writes `allPending` to disk as JSON; this pins that it survives the trip whole.
    @Test func anUnsentMessageAndItsFilesSurviveBeingSavedAndRead() throws {
        let ref = ChatAttachedFile(attachmentId: "a1", name: "p.jpg", kind: "image", sizeBytes: 2)
        let p = PendingSend(clientId: "c", threadId: "t", text: "see this", failed: "offline",
                            attachments: [PendingAttachment(localId: "L", name: "p.jpg", data: Data([9, 8]), uploaded: ref),
                                          PendingAttachment(localId: "M", name: "q.txt", data: Data([7]))])
        let back = try JSONDecoder().decode([PendingSend].self, from: JSONEncoder().encode([p]))
        #expect(back == [p])
    }
}
