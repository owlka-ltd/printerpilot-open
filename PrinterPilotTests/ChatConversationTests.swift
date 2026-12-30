import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// THE ASSISTANT REMEMBERS. Chat is a tab with many conversations; each keeps what was said, and the thread is read back from the hub in
/// pages. Every test names a MUTATION that turns it red.

/// A hub that keeps conversations the way the real one does: each turn is appended to a thread, a thread is read in pages, jobs
/// can be forgotten (a restart), and a conversation can vanish. Nothing here touches a network.
private final class ScriptHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    struct Stored { var turns: [ChatTurnRecord] = []; var status = "idle"; var title = "" }
    var threads: [String: Stored] = [:]
    private(set) var created = 0
    private(set) var sent: [(thread: String, message: String, filePath: String?)] = []
    private(set) var pageFroms: [Int] = []
    private(set) var deleted: [String] = []
    var pageSize = 1000
    var jobsLost = false
    var failThreadReads = false
    var toolsPerTurn = 0
    var refuseOneTool = false
    var goneForTurns: Set<String> = []
    var failNextSend = false
    var failListReads = false
    var failJob = false
    var jobError: HubError?
    var jobRunsForever = false
    var noReply = false                     // accepted, but nothing stored after the customer's turn and still running
    var noAI = false
    var cutOff = false                      // the hub restarts mid-turn: only the customer's turn is stored
    var deleteError: HubError?
    var replyKind: String?                  // nil -> answer
    private var jobs = 0

    func chatNewThread() async throws -> ChatThreadRef {
        created += 1
        let id = "t\(created)"
        threads[id] = Stored()
        return ChatThreadRef(threadId: id)
    }
    func chatSendTurn(thread: String, message: String, filePath: String?, attachmentId: String?) async throws -> ChatTurnTicket {
        if noAI { throw HubError.server(status: 422, message: "No AI is set up on this hub. Sign in to Claude on the Mac.") }
        if failNextSend { failNextSend = false; throw HubError.server(status: 500, message: "The hub hiccupped.") }
        if goneForTurns.contains(thread) || threads[thread] == nil {
            throw HubError.server(status: 404, message: "That conversation is not on this hub any more.")
        }
        sent.append((thread, message, filePath))
        var st = threads[thread]!
        if st.title.isEmpty { st.title = message }
        st.turns.append(ChatTurnRecord(role: "customer", text: message))
        if noReply { st.status = "running"; threads[thread] = st; jobs += 1; return ChatTurnTicket(jobId: "j\(jobs)", state: "running") }
        if cutOff { st.status = "interrupted"; threads[thread] = st; jobs += 1; return ChatTurnTicket(jobId: "j\(jobs)", state: "running") }
        for i in 0..<toolsPerTurn {
            st.turns.append(ChatTurnRecord(role: "tool", text: "read it\nsecond line", tool: i == 0 ? "read_text_file" : "get_print_history",
                                           ok: !(refuseOneTool && i == 1)))
        }
        if failJob {
            st.turns.append(ChatTurnRecord(role: "assistant", text: "The AI ran out of allowance.", kind: "refusal", fix: "Try again later."))
        } else {
            st.turns.append(ChatTurnRecord(role: "assistant", text: "Answer to: \(message)", kind: replyKind))
        }
        threads[thread] = st
        jobs += 1
        return ChatTurnTicket(jobId: "j\(jobs)", state: "running")
    }
    func chatJob(id: String) async throws -> ChatJobStatus {
        if jobsLost { throw HubError.notFound }
        if let jobError { throw jobError }
        if jobRunsForever { return ChatJobStatus(jobId: id, state: "running", note: nil, result: nil) }
        if failJob {
            return ChatJobStatus(jobId: id, state: "failed", note: nil,
                                 result: ChatJobResult(kind: "refusal", text: "The AI ran out of allowance.", question: nil, fix: "Try again later."))
        }
        let last = threads.values.compactMap { $0.turns.last?.text }.last ?? ""
        return ChatJobStatus(jobId: id, state: "done", note: nil, result: ChatJobResult(kind: "answer", text: last, question: nil, fix: nil))
    }
    func chatAttach(thread: String, name: String, data: Data) async throws -> ChatAttachmentRef {
        ChatAttachmentRef(attachmentId: "a1", name: name, kind: "image", sizeBytes: data.count, promise: nil)
    }
    func chatThreadPage(id: String, from: Int, measuredFrom: Int) async throws -> ChatThreadPage {
        if failThreadReads { throw HubError.transport("down") }
        guard let t = threads[id] else { throw HubError.notFound }
        pageFroms.append(from)
        let slice = Array(t.turns.dropFirst(from).prefix(pageSize))
        let next: Int? = from + slice.count < t.turns.count ? from + slice.count : nil
        return ChatThreadPage(threadId: id, status: t.status, transcript: slice, transcriptTotal: t.turns.count,
                              from: from, nextFrom: next, nextMeasuredFrom: next == nil ? nil : 0)
    }
    func chatThreads() async throws -> [ChatThreadSummary] {
        if failListReads { throw HubError.transport("down") }
        return threads.keys.sorted(by: >).map { ChatThreadSummary(threadId: $0, title: threads[$0]!.title, status: threads[$0]!.status,
                                                         turns: threads[$0]!.turns.count, updated: 0) }
    }
    func chatDeleteThread(id: String) async throws {
        if let deleteError { throw deleteError }
        deleted.append(id)
        threads[id] = nil
    }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { MockHub.fixtureCatalogue }
    func printers() async throws -> [Printer] { [] }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
    func imageData(urlString: String) async throws -> Data { Data() }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func health() async throws -> HubHealth { throw HubError.notFound }
}

private extension ComposerModel.Status {
    var isNotSent: Bool { if case .notSent = self { return true }; return false }
}

@MainActor
final class ChatConversationTests: XCTestCase {
    private func sender(_ hub: ScriptHub) -> HubComposerSender { HubComposerSender(hub: { hub }) }

    private func scratchStore() -> ComposerDraftStore {
        let name = "pp-chat-\(UUID().uuidString)"
        let d = UserDefaults(suiteName: name)!
        d.removePersistentDomain(forName: name)
        return ComposerDraftStore(defaults: d)
    }

    private func say(_ model: ComposerModel, _ words: String) async {
        model.text = words
        await model.send()
    }

    private func words(_ items: [ConversationItem]) -> [String] {
        items.map { item in
            switch item {
            case .customer(_, let t, _): return "me: \(t)"
            case .assistant(_, let t, _): return "ai: \(t)"
            case .work: return "work"
            case .proposal: return "proposal"
            case .choices(_, let o): return "buttons: \(o.joined(separator: "|"))"
            case .picture(_, _, let i): return "picture: \(i.attachmentId)"
            }
        }
    }

    // MARK: 1. The reply stays

    /// A REPLY IS STILL THERE AFTER LEAVING THE TAB AND COMING BACK, even when the hub cannot be read on the way back.
    /// MUTATION A: in `refreshConversation`'s generic `catch`, clear `states[id]` / set `remote = []` -> the reply goes, red.
    /// MUTATION B: make `send()` skip `update(workKey) { ... tail.append(.assistant ...) }` and have the hub unreadable -> red.
    func testAReplyIsStillThereAfterLeavingAndComingBack() async {
        let hub = ScriptHub()
        let model = ComposerModel(sender: sender(hub), drafts: scratchStore())
        await say(model, "why is layer one rough?")
        XCTAssertEqual(words(model.conversation), ["me: why is layer one rough?", "ai: Answer to: why is layer one rough?"])
        hub.failThreadReads = true                                 // the hub cannot be read when the tab is opened again
        await model.opened()
        XCTAssertEqual(words(model.conversation), ["me: why is layer one rough?", "ai: Answer to: why is layer one rough?"],
                       "a failed read must not blank a conversation that is already on screen")
    }

    /// THE APP BEING ENDED: a new model built over the same store finds the same conversation on the hub.
    /// MUTATION: delete `drafts?.saveThread(made)` in `send()` (or the `loadThread()` in `init`) -> the new model starts empty, red.
    func testTheConversationComesBackAfterTheAppIsEnded() async {
        let hub = ScriptHub()
        let store = scratchStore()
        var first: ComposerModel? = ComposerModel(sender: sender(hub), drafts: store)
        await say(first!, "is the bed level?")
        first = nil
        let second = ComposerModel(sender: sender(hub), drafts: store)
        XCTAssertTrue(second.conversation.isEmpty, "nothing is on screen until it is read back")
        await second.opened()
        XCTAssertEqual(words(second.conversation), ["me: is the bed level?", "ai: Answer to: is the bed level?"])
    }

    // MARK: 2. One thread per conversation

    /// A SECOND MESSAGE GOES TO THE SAME THREAD.
    /// MUTATION: in `HubComposerSender.deliver` pass `thread: nil` -> a second conversation is made, red.
    func testASecondMessageGoesToTheSameThread() async {
        let hub = ScriptHub()
        let model = ComposerModel(sender: sender(hub), drafts: scratchStore())
        await say(model, "first")
        await say(model, "and a follow up")
        XCTAssertEqual(hub.created, 1, "one conversation, not one per message")
        XCTAssertEqual(hub.sent.map(\.thread), ["t1", "t1"])
        XCTAssertEqual(words(model.conversation).count, 4)
    }

    /// A SEND THAT FAILS AFTER THE CONVERSATION WAS MADE KEEPS IT: the retry does not leave an empty one behind.
    /// MUTATION: in `askAssistant` call `onThread` after `begin(on:)` instead of before -> the id is lost on failure, red.
    func testARetryAfterAFailedSendReusesTheConversationItMade() async {
        let hub = ScriptHub()
        hub.failNextSend = true
        let model = ComposerModel(sender: sender(hub), drafts: scratchStore())
        await say(model, "hello")
        guard case .notSent = model.status else { return XCTFail("the first send fails: \(model.status)") }
        XCTAssertEqual(model.text, "hello", "and the words are kept")
        XCTAssertEqual(model.selected, "t1", "the conversation that was made is kept")
        await model.send()
        XCTAssertEqual(hub.created, 1, "the retry went to the same conversation, not a second empty one")
        XCTAssertEqual(hub.sent.map(\.thread), ["t1"])
    }

    /// A CONVERSATION THE HUB HAS LOST (pruned, deleted) IS REPLACED, NOT REFUSED: the message still goes.
    /// MUTATION: delete the `catch let e as HubError where e.isConversationGone` in `askAssistant` -> "Not sent", red.
    func testAConversationTheHubLostIsReplacedAndTheMessageStillGoes() async {
        let hub = ScriptHub()
        let model = ComposerModel(sender: sender(hub), drafts: scratchStore())
        await say(model, "hello")
        hub.goneForTurns = ["t1"]
        await say(model, "are you there?")
        XCTAssertEqual(hub.sent.map(\.thread), ["t1", "t2"])
        XCTAssertEqual(model.selected, "t2")
        XCTAssertEqual(model.status.isNotSent, false)
    }

    // MARK: 3. Thread reads are paged

    /// A LONG THREAD IS READ IN PAGES AND JOINED WHOLE.
    /// MUTATION A: in `chatThread` `break` after the first page -> turns are missing, red.
    /// MUTATION B: in `chatThread` drop `from = next` -> the walk does not advance, throws, red.
    func testALongThreadIsReadInPagesAndJoinedWhole() async throws {
        let hub = ScriptHub()
        hub.pageSize = 3
        let id = try await hub.chatNewThread().threadId
        hub.threads[id]!.turns = (0..<10).map { ChatTurnRecord(role: $0 % 2 == 0 ? "customer" : "assistant", text: "turn \($0)") }
        let snap = try await hub.chatThread(id: id)
        XCTAssertEqual(snap.turns.map { $0.text ?? "" }, (0..<10).map { "turn \($0)" }, "every turn, in order, none dropped")
        XCTAssertEqual(hub.pageFroms, [0, 3, 6, 9], "four pages, each starting where the last ended")
    }

    /// A REREAD DOES NOT FETCH WHAT IT ALREADY HAS: a thread only grows at the end, and a 200 KB tool result is not re-sent.
    /// MUTATION: in `chatThread` start `from` at 0 whatever `resuming` holds -> pageFroms begins at 0 again, red.
    func testAReReadAsksOnlyForTheNewTurns() async throws {
        let hub = ScriptHub()
        hub.pageSize = 4
        let id = try await hub.chatNewThread().threadId
        hub.threads[id]!.turns = (0..<6).map { ChatTurnRecord(role: "customer", text: "turn \($0)") }
        let first = try await hub.chatThread(id: id)
        hub.threads[id]!.turns.append(ChatTurnRecord(role: "assistant", text: "turn 6"))
        let before = hub.pageFroms.count
        let second = try await hub.chatThread(id: id, resuming: first)
        XCTAssertEqual(Array(hub.pageFroms.dropFirst(before)), [6], "only the new end was asked for")
        XCTAssertEqual(second.turns.count, 7)
    }

    /// A THREAD THAT IS NOT THE ONE WE HELD (fewer turns than we have) IS READ AGAIN FROM THE START.
    /// MUTATION: delete the `total < from` restart in `chatThread` -> a stale cache is returned as the thread, red.
    func testAShorterThreadThanWeHoldIsReadFromTheStart() async throws {
        let hub = ScriptHub()
        let id = try await hub.chatNewThread().threadId
        hub.threads[id]!.turns = [ChatTurnRecord(role: "customer", text: "only")]
        let stale = ChatThreadSnapshot(threadId: id, status: "idle",
                                       turns: (0..<5).map { ChatTurnRecord(role: "customer", text: "old \($0)") })
        let snap = try await hub.chatThread(id: id, resuming: stale)
        XCTAssertEqual(snap.turns.map { $0.text ?? "" }, ["only"])
    }

    /// THE WIRE QUERY CARRIES paged=1. The relay refuses an unpaged long thread with 413.
    /// MUTATION: change "paged=1" to "paged=0" (or delete it) in `ChatThreadPaging.query` -> red.
    func testEveryThreadReadAsksForAPage() {
        let q = ChatThreadPaging.query(from: 6, measuredFrom: 0)
        XCTAssertTrue(q.contains { $0.name == "paged" && $0.value == "1" })
        XCTAssertTrue(q.contains { $0.name == "from" && $0.value == "6" })
        XCTAssertTrue(q.contains { $0.name == "measured_from" && $0.value == "0" })
    }

    /// A REAL-SHAPED PAGE DECODES: a 200 KB tool payload, a measured list and odd values are present and nothing is lost.
    /// MUTATION: in `ChatTurnRecord.Payload` rename the `attachedFile` key -> the file name is lost, red.
    func testARealShapedPageDecodes() throws {
        let big = String(repeating: "stepper_1: 0.123456\n", count: 10_000)
        let json: [String: Any] = [
            "thread_id": "abc", "status": "running", "turns": 3, "measurements": 1, "transcript_total": 3, "measured_total": 1,
            "from": 0, "measured_from": 0, "next_from": NSNull(), "next_measured_from": NSNull(),
            "transcript": [
                ["role": "customer", "at": 1.0, "text": "look at this", "payload": ["attached_file": ["name": "benchy.gcode", "path": "/x"]]],
                ["role": "tool", "at": 2.0, "text": "read it", "tool": "read_text_file",
                 "payload": ["ok": false, "message": "no", "data": ["text": big], "weird": [1, 2, ["a": NSNull()]]]],
                ["role": "assistant", "at": 3.0, "text": "I could not", "payload": ["kind": "refusal", "fix": "Sign in.", "findings": []]],
            ],
            "measured": [["ref": "o1", "what": "speed", "value": 1.5]],
        ]
        let page = try HubCoding.decode(ChatThreadPage.self, from: try JSONSerialization.data(withJSONObject: json))
        XCTAssertEqual(page.transcript.count, 3)
        XCTAssertEqual(page.transcript[0].attachedName, "benchy.gcode")
        XCTAssertEqual(page.transcript[1].ok, false)
        XCTAssertEqual(page.transcript[2].kind, "refusal")
        XCTAssertEqual(page.status, "running")
    }

    // MARK: 4. A forgotten job is not an error

    /// A 404 FROM A DEAD JOB FALLS BACK TO THE THREAD, where the answer is.
    /// MUTATION: delete the `catch HubError.notFound` in `askAssistant` -> the 404 escapes and the message "fails", red.
    func testADeadJobFallsBackToTheThreadInsteadOfShowingAnError() async {
        let hub = ScriptHub()
        hub.jobsLost = true
        let model = ComposerModel(sender: sender(hub), drafts: scratchStore())
        await say(model, "will this print?")
        XCTAssertEqual(model.status, .answered("Answer to: will this print?"), "the answer came from the thread")
        XCTAssertEqual(words(model.conversation), ["me: will this print?", "ai: Answer to: will this print?"])
        if case .notSent = model.status { XCTFail("a restart is ordinary, not an error to show") }
    }

    /// A TURN THE RESTART CUT OFF is reported as cut off: not as an answer, and not as a failure to send.
    /// MUTATION: return `.answer("")` (or `.refused(...)`) instead of `.interrupted` in the `!snap.isRunning` branch -> red.
    func testATurnCutOffByARestartSaysSo() async throws {
        let hub = ScriptHub()
        hub.jobsLost = true
        let id = try await hub.chatNewThread().threadId
        hub.threads[id]!.status = "interrupted"
        // The hub restarted before the assistant replied: the thread ends on the customer's turn.
        final class Cut: @unchecked Sendable {}
        let reply = try await CutOffHub(inner: hub, thread: id).askAssistant(message: "hi", filePath: nil, thread: id)
        XCTAssertEqual(reply, .interrupted)
    }

    /// A CUT-OFF TURN DID NOT FAIL TO SEND. The message is on the hub, so the screen says "Sent", clears the field, shows the
    /// message in the conversation, and never says "Not sent" (which would make the customer send it twice).
    /// MUTATION A: map `.interrupted` to `.failed(...)` in `HubComposerSender.deliver` -> status is notSent and the field keeps its text, red.
    /// MUTATION B: remove `.cutOff` from the delivered branch in `send()` -> the field is not cleared, red.
    func testACutOffTurnIsSentNotNotSent() async {
        let hub = ScriptHub()
        hub.cutOff = true
        hub.jobsLost = true
        let model = ComposerModel(sender: sender(hub), drafts: scratchStore())
        await say(model, "will it finish?")
        XCTAssertEqual(model.status, .cutOff)
        XCTAssertFalse(model.status.isNotSent)
        XCTAssertEqual(model.text, "", "it went, so the field is empty: the screen must not say it is still here")
        XCTAssertEqual(words(model.conversation), ["me: will it finish?"], "the message is in the conversation")
        XCTAssertEqual(model.conversationNote, "Sent, but the assistant was interrupted. Send it again to carry on.")
        XCTAssertFalse((model.conversationNote ?? "").contains("Not sent"))
    }

    /// A TURN THE HUB ACCEPTED AND THEN FAILED DID NOT FAIL TO SEND: the message is in the conversation, the field is empty, the
    /// hub's reason is the assistant's reply, and nothing says "Not sent".
    /// MUTATION A: map `.refused` to `.failed(reason:)` in `HubComposerSender.deliver` -> "Not sent", field keeps text, red.
    /// MUTATION B: drop `.assistantRefused` from the delivered branch of `send()` (compile-safe variant: skip the clear) -> red.
    func testATurnTheHubAcceptedAndThenFailedIsSentWithTheReasonShown() async {
        let hub = ScriptHub()
        hub.failJob = true
        let model = ComposerModel(sender: sender(hub), drafts: scratchStore())
        await say(model, "first message")
        XCTAssertEqual(model.status, .couldNotAnswer)
        XCTAssertFalse(model.status.isNotSent)
        XCTAssertEqual(model.text, "", "it went, so the field is empty")
        XCTAssertTrue(words(model.conversation).contains("me: first message"))
        guard case .assistant(_, let reply, .problem)? = model.conversation.last else { return XCTFail("\(model.conversation)") }
        XCTAssertEqual(reply, "The AI ran out of allowance. Try again later.", "the hub's own reason, where the customer reads the conversation")
    }

    /// LOSING THE CONNECTION WHILE WAITING IS NOT "NOT SENT" EITHER. The message is on the hub and the answer may still come.
    /// MUTATION A: make `askAssistant` rethrow instead of `return .pending` in its outer `catch` -> "Not sent", red.
    /// MUTATION B: map `.pending` to `.failed` in the sender -> red.
    func testALostConnectionWhileWaitingIsSentNotNotSent() async {
        let hub = ScriptHub()
        hub.noReply = true
        hub.jobError = .transport("The connection dropped.")
        hub.failThreadReads = true                           // and the conversation cannot be read right now either
        let model = ComposerModel(sender: sender(hub), drafts: scratchStore())
        await say(model, "are you there?")
        XCTAssertEqual(model.status, .waiting)
        XCTAssertFalse(model.status.isNotSent)
        XCTAssertEqual(model.text, "")
        XCTAssertEqual(words(model.conversation), ["me: are you there?"], "the message is still on screen")
        XCTAssertTrue(ComposerModel.waitingWords.hasPrefix("Sent"))
    }

    /// ...AND IF THE ANSWER IS THERE WHEN THE CONVERSATION IS READ BACK, THE SCREEN DOES NOT KEEP SAYING IT HAS NOT COME.
    /// MUTATION: delete the `status == .waiting` -> `.sent` fix-up in `send()` -> status stays `.waiting` with the answer shown, red.
    func testAWaitingStatusClearsWhenTheAnswerIsFound() async {
        let hub = ScriptHub()
        hub.jobError = .transport("The connection dropped.")     // the wait fails, but the hub stored the answer
        let model = ComposerModel(sender: sender(hub), drafts: scratchStore())
        await say(model, "what now?")
        XCTAssertEqual(words(model.conversation), ["me: what now?", "ai: Answer to: what now?"])
        XCTAssertEqual(model.status, .sent, "the answer is on screen, so nothing claims it has not come back")
    }

    /// RUNNING OUT OF WAITING IS `pending`, not an error.
    /// MUTATION: restore `throw HubError.server(status: 504, ...)` in place of `return .pending` at the deadline -> red.
    func testTheWaitRunningOutIsPendingNotAFailure() async throws {
        let hub = ScriptHub()
        hub.jobRunsForever = true
        let reply = try await hub.askAssistant(message: "slow one", filePath: nil, pollEvery: 1_000_000, giveUpAfter: 0.01)
        XCTAssertEqual(reply, .pending)
    }

    /// WHERE "NOT SENT" IS TRUE IT IS STILL SAID. No AI on the hub is a 422 on the send itself, BEFORE the hub stores anything,
    /// so the message really did not reach it: the first-run state says so and keeps the words.
    /// MUTATION: make `askAssistant` swallow errors from `begin(on:)` into `.pending` -> this says "Sent" about a message that
    /// never arrived, red.
    func testNoAIOnTheHubIsTruthfullyNotSent() async {
        let hub = ScriptHub()
        hub.noAI = true
        let model = ComposerModel(sender: sender(hub), drafts: scratchStore())
        await say(model, "my very first message")
        XCTAssertTrue(model.status.isNotSent)
        XCTAssertEqual(model.text, "my very first message", "and the words are kept, because they did not go")
        XCTAssertTrue(hub.sent.isEmpty, "the hub stored nothing")
        XCTAssertTrue(words(model.conversation).isEmpty, "so the conversation shows nothing")
        guard case .notSent(let why) = model.status else { return }
        XCTAssertTrue(why.contains("No AI is set up"), why)
    }

    /// CHOOSING AN OLDER CONVERSATION IS REMEMBERED: end the app and it is that one that comes back, not the last one written to.
    /// MUTATION: delete `drafts?.saveThread(id)` from `select(_:)` -> the store still names t2, red.
    func testTheConversationChosenIsTheOneThatComesBackAfterTheAppIsEnded() async {
        let hub = ScriptHub()
        let store = scratchStore()
        var first: ComposerModel? = ComposerModel(sender: sender(hub), drafts: store)
        await say(first!, "about the SV08")
        first!.startNewConversation()
        await say(first!, "about the U1")             // the store now names t2
        first!.select("t1")                           // and he goes back to the first
        first = nil
        let second = ComposerModel(sender: sender(hub), drafts: store)
        XCTAssertEqual(second.selected, "t1")
        await second.opened()
        XCTAssertEqual(words(second.conversation), ["me: about the SV08", "ai: Answer to: about the SV08"])
    }

    /// THE CHAT IS BUILT OVER THE REAL DRAFT STORE: if `RootView` passed no store, the draft and the chosen conversation would
    /// stop surviving the app being ended and every other test would still pass (they build their own model).
    /// MUTATION: drop `draftsKey:` from the `ClaudeTabStore` in `RootView.init` -> red. (`ReclaimUITests` proves the behaviour.)
    func testTheTabIsWiredToTheRealDraftStore() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("PrinterPilot/Features/RootView.swift")
        let text = try String(contentsOf: root, encoding: .utf8)
        // The reference app's chat (ClaudeTabUI) keeps each tab's draft under this key; a store built without the hub would
        // have no tabs.
        XCTAssertTrue(text.contains("ClaudeTabStore(transport: PPChatTransport(hub: { box.app?.hub }), draftsKey: \"pp.chat.drafts.v2\")"))
    }

    // MARK: 5. The conversation, and the work, as the customer reads it

    /// TOOL TURNS BECOME ONE LINE THAT SAYS TOOLS RAN. They are neither shown raw nor hidden.
    /// MUTATION A: make `build` drop `tool` turns -> no `.work` item, red (the work is hidden).
    /// MUTATION B: make `build` emit one item per tool turn -> two work items, red (a wall of machinery).
    func testToolWorkIsOneHonestLineBetweenTheMessages() {
        let items = ConversationItem.build(from: [
            ChatTurnRecord(role: "customer", text: "why slow?"),
            ChatTurnRecord(role: "tool", text: "read it\nmore", tool: "read_text_file", ok: true),
            ChatTurnRecord(role: "tool", text: "no such file", tool: "get_print_history", ok: false),
            ChatTurnRecord(role: "assistant", text: "Because of X.", kind: nil),
        ])
        XCTAssertEqual(items.count, 3)
        guard case .work(_, let steps) = items[1] else { return XCTFail("the middle item is the work") }
        XCTAssertEqual(steps.count, 2)
        XCTAssertEqual(ConversationItem.workSummary(steps), "Used tools: read text file, get print history (2 steps, 1 refused)")
        XCTAssertEqual(steps[0].note, "read it", "one line per step, never the raw payload")
    }

    /// A QUESTION SHOWS ITS OPTIONS; A REFUSAL SHOWS THE HUB'S FIX.
    /// MUTATION: ignore `options` / `fix` in `build` -> red.
    func testAQuestionAndARefusalKeepTheirExtraWords() {
        let items = ConversationItem.build(from: [
            ChatTurnRecord(role: "assistant", text: "Which printer?", kind: "question", options: ["SV08 Max", "U1"]),
            ChatTurnRecord(role: "assistant", text: "No AI is set up.", kind: "refusal", fix: "Sign in to Claude on the Mac."),
        ])
        guard case .assistant(_, let q, .question) = items[0], case .assistant(_, let r, .problem) = items[1] else { return XCTFail("\(items)") }
        XCTAssertEqual(q, "Which printer?\n\u{2022} SV08 Max\n\u{2022} U1")
        XCTAssertEqual(r, "No AI is set up. Sign in to Claude on the Mac.")
    }

    // MARK: 6. Many conversations

    /// A SECOND CONVERSATION IS GENUINELY SEPARATE: its own thread, its own transcript, and the first is untouched.
    /// MUTATION A: make `key` ignore `selected` (always `newKey`) -> the two share a transcript, red.
    /// MUTATION B: make `startNewConversation` keep `selected` -> the second message goes to the first thread, red.
    func testASecondConversationIsSeparateFromTheFirst() async {
        let hub = ScriptHub()
        let model = ComposerModel(sender: sender(hub), drafts: scratchStore())
        await say(model, "about the SV08")
        model.startNewConversation()
        XCTAssertTrue(model.conversation.isEmpty, "a new conversation starts empty")
        await say(model, "about the U1")
        XCTAssertEqual(hub.sent.map(\.thread), ["t1", "t2"])
        XCTAssertEqual(words(model.conversation), ["me: about the U1", "ai: Answer to: about the U1"])
        model.select("t1")
        XCTAssertEqual(words(model.conversation), ["me: about the SV08", "ai: Answer to: about the SV08"],
                       "the first conversation is as it was left")
        await say(model, "back to the SV08")
        XCTAssertEqual(hub.sent.last?.thread, "t1")
        XCTAssertEqual(model.conversations.map(\.threadId).sorted(), ["t1", "t2"])
    }

    /// DELETING A CONVERSATION DELETES IT ON THE HUB AND LEAVES THE CUSTOMER ON A NEW ONE.
    /// MUTATION A: skip `sender.deleteConversation` -> `hub.deleted` is empty, red.
    /// MUTATION B: skip `selected = nil` -> the deleted conversation stays on screen, red.
    func testDeletingTheConversationOnScreenRemovesItEverywhere() async {
        let hub = ScriptHub()
        let model = ComposerModel(sender: sender(hub), drafts: scratchStore())
        await say(model, "temporary")
        hub.failListReads = true            // so only the delete itself, not a list reread, can move the customer off it
        await model.deleteConversation("t1")
        XCTAssertEqual(hub.deleted, ["t1"])
        XCTAssertNil(model.selected)
        XCTAssertTrue(model.conversation.isEmpty)
        XCTAssertTrue(model.conversations.isEmpty)
    }

    /// WHEN THE HUB WON'T DELETE (a turn is running) THE CONVERSATION STAYS AND THE HUB'S WORDS ARE SHOWN.
    /// MUTATION: treat every error as success in `deleteConversation` -> it vanishes from screen, red.
    func testARefusedDeleteKeepsTheConversationAndSaysWhy() async {
        let hub = ScriptHub()
        let model = ComposerModel(sender: sender(hub), drafts: scratchStore())
        await say(model, "busy one")
        hub.deleteError = .server(status: 409, message: "I am still working on your last message in this conversation.")
        await model.deleteConversation("t1")
        XCTAssertEqual(model.selected, "t1")
        XCTAssertEqual(model.conversationNote, "I am still working on your last message in this conversation.")
        XCTAssertFalse(model.conversation.isEmpty)
    }

    // MARK: 7. "Ask about ..." lands in Chat with its subject

    /// A PRINTER'S "ASK ABOUT" OPENS A NEW CONVERSATION WITH THE SUBJECT, AND THE ASSISTANT IS TOLD.
    /// MUTATION A: drop `sentPrefix` from the message in `send()` -> the hub never hears the printer's name, red.
    /// MUTATION B: remove `startNewConversation()` from `receive(.printer)` -> it lands in the old conversation, red.
    func testAskingAboutAPrinterOpensANewConversationAboutIt() async {
        let hub = ScriptHub()
        let model = ComposerModel(sender: sender(hub), drafts: scratchStore())
        await say(model, "earlier chat")
        let centre = NotificationCenter()
        let token = centre.addObserver(forName: .askAbout, object: nil, queue: nil) { note in
            MainActor.assumeIsolated { _ = model.receive(note) }
        }
        defer { centre.removeObserver(token) }
        AskAbout.post(.printer(name: "SV08 Max"), centre: centre)
        XCTAssertNil(model.selected, "a different subject is a different conversation")
        XCTAssertEqual(model.context, .printer(name: "SV08 Max"))
        await say(model, "why is it stringing?")
        XCTAssertEqual(hub.sent.last?.message, "Asking about SV08 Max: why is it stringing?")
        XCTAssertEqual(hub.sent.last?.thread, "t2")
        XCTAssertNil(model.context, "the subject is spent once it has been sent")
        model.select("t1")
        XCTAssertEqual(words(model.conversation).first, "me: earlier chat", "the earlier conversation is untouched")
    }

    /// A FILE'S "ASK ABOUT" ATTACHES THE FILE IN A NEW CONVERSATION AND ITS PATH REACHES THE HUB.
    /// MUTATION: make `receive(.file)` skip `attachMacFile` -> `filePath` is nil, red.
    func testAskingAboutAFileSendsItsPathInANewConversation() async {
        let hub = ScriptHub()
        let model = ComposerModel(sender: sender(hub), drafts: scratchStore())
        await say(model, "earlier chat")
        XCTAssertTrue(model.receive(.file(path: "/Users/t/benchy.gcode", name: "benchy.gcode")))
        XCTAssertNil(model.selected)
        await say(model, "why is layer 3 rough?")
        XCTAssertEqual(hub.sent.last?.filePath, "/Users/t/benchy.gcode")
        XCTAssertEqual(hub.sent.last?.thread, "t2")
    }

    // MARK: 8. The bubble is gone

    /// NO PATH STILL REACHES THE BUBBLE: no source file in the app defines or applies it.
    /// MUTATION: add `struct ComposerBubble: View {}` (or `.composerOverlay(`) anywhere under PrinterPilot/ -> red.
    func testTheSpeechBubbleIsGoneFromTheApp() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("PrinterPilot")
        let files = FileManager.default.enumerator(at: root, includingPropertiesForKeys: nil)!.compactMap { $0 as? URL }.filter { $0.pathExtension == "swift" }
        XCTAssertGreaterThan(files.count, 100, "the scan must actually be reading the app")
        for f in files {
            let text = try String(contentsOf: f, encoding: .utf8)
            for banned in ["ComposerBubble", "composerOverlay", "ComposerOverlay", "ComposerSheet", "composerContext(", "bubble.left.fill"] {
                XCTAssertFalse(text.contains(banned), "\(f.lastPathComponent) still mentions \(banned)")
            }
        }
    }

    // MARK: 9. The customer can SEE it

    private let size = CGSize(width: 390, height: 844)
    private let FIELD_Y = 760..<830
    private let STRIP_Y = 90..<170

    private func render<V: View>(_ content: V) -> UIImage {
        let host = UIHostingController(rootView: content)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.backgroundColor = .white
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.6))
        let image = UIGraphicsImageRenderer(size: size).image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/chat-\(UUID().uuidString.prefix(6)).png"))
        }
        window.isHidden = true
        return image
    }

    /// Counts pixels in `xRange` (points) that are close to the brand blue (the customer's bubble) and that are dark ink
    /// (text), in the transcript band (below the tab strip, above the input row).
    private func tally(_ image: UIImage, xRange: Range<Int>) -> (blue: Int, ink: Int) {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        let k = Int(image.scale)
        var blue = 0, ink = 0
        for y in (170 * k)..<(775 * k) {
            for x in (xRange.lowerBound * k)..<min(xRange.upperBound * k, w) {
                let i = (y * w + x) * 4
                let r = Int(data[i]), g = Int(data[i + 1]), b = Int(data[i + 2])
                if abs(r - 0x6B) < 12 && abs(g - 0xB5) < 12 && abs(b - 0xFF) < 12 { blue += 1 }
                if r < 90 && g < 90 && b < 90 { ink += 1 }
            }
        }
        return (blue, ink)
    }



    // MARK: 10. First contact (within minutes of getting the tab)

    /// A sender that does not answer until it is told to: the seconds in which the user watched the spinner with his message still
    /// sitting in the field.
    private final class GatedSender: ComposerSending, @unchecked Sendable {
        var gate: CheckedContinuation<ComposerSendResult, Never>?
        func deliver(_ message: ComposerMessage) async -> ComposerSendResult {
            await withCheckedContinuation { gate = $0 }
        }
        func release(_ r: ComposerSendResult) { gate?.resume(returning: r); gate = nil }
    }

    private func waitUntil(_ cond: () -> Bool) async {
        for _ in 0..<200 where !cond() { try? await Task.sleep(nanoseconds: 10_000_000) }
    }


    /// A sender that lets the test play the hub: it makes the conversation (as `askAssistant` does through `onThread`) when told
    /// to, and answers only when told to. Delivery stays pending in between, which is the minutes in which iOS can end the app.
    private final class MakingSender: ComposerSending, @unchecked Sendable {
        var gate: CheckedContinuation<ComposerSendResult, Never>?
        var message: ComposerMessage?
        func deliver(_ message: ComposerMessage) async -> ComposerSendResult {
            self.message = message
            return await withCheckedContinuation { gate = $0 }
        }
        func hubMakes(_ id: String) { message?.conversation.made(id) }
        func release(_ r: ComposerSendResult) { gate?.resume(returning: r); gate = nil }
    }

    /// THE CONVERSATION IS WRITTEN DOWN WHEN THE HUB MAKES IT, NOT WHEN DELIVERY ENDS. Delivery here never finishes.
    /// MUTATION A: delete the `handle.onMade = { ... }` block in `send()` -> the store is still empty mid-send, red.
    /// MUTATION B: in `ConversationHandle.made` drop the `onMade?(id)` call -> same, red.
    func testTheConversationIsSavedTheMomentTheHubMakesIt() async {
        let sender = MakingSender()
        let store = scratchStore()
        let model = ComposerModel(sender: sender, drafts: store)
        model.text = "load the wyverns"
        let sending = Task { await model.send() }
        await waitUntil { sender.gate != nil }
        XCTAssertNil(store.loadThread(), "nothing exists before the hub makes it")
        sender.hubMakes("t7")
        await waitUntil { store.loadThread() != nil }
        XCTAssertEqual(store.loadThread(), "t7", "saved while delivery is still pending")
        XCTAssertEqual(model.status, .sending, "and the send is still in flight")
        sender.release(.answered("On it."))
        await sending.value
        XCTAssertEqual(store.loadThread(), "t7")
    }

    /// THE REAL PATH, END TO END: the app is ended while a message to a BRAND-NEW conversation is waiting on the assistant.
    /// On relaunch he lands in the conversation that holds the message (not an empty one), the transcript shows it, and the
    /// draft is still there, so the duplicate is visible rather than hidden.
    /// MUTATION A: delete the `handle.onMade = { ... }` block in `send()` (the old behaviour) -> relaunch selects nothing, red.
    /// MUTATION B: in `HubComposerSender.deliver` pass `onThread: { handle.threadId = $0 }` -> same, red.
    func testRelaunchMidSendOnANewConversationLandsInTheConversationHoldingTheMessage() async {
        let hub = ScriptHub()
        hub.jobRunsForever = true                           // the assistant never answers: the app is ended during the wait
        let store = scratchStore()
        let model = ComposerModel(sender: sender(hub), drafts: store)
        model.text = "is the bed level?"
        let sending = Task { await model.send() }
        await waitUntil { hub.sent.count == 1 && store.loadThread() != nil }
        XCTAssertEqual(model.status, .sending)
        // The app is ended here: a new model over the same store, and the old one never finishes.
        let relaunched = ComposerModel(sender: sender(hub), drafts: store)
        XCTAssertEqual(relaunched.selected, "t1", "lands in the conversation the hub made, not a fresh empty one")
        XCTAssertEqual(relaunched.text, "is the bed level?", "the unconfirmed message is still in the field")
        await relaunched.opened()
        XCTAssertEqual(words(relaunched.conversation).first, "me: is the bed level?",
                       "and the transcript shows it went, so sending it again is a choice he can see")
        sending.cancel()
        await sending.value
    }

    /// AN EXISTING CONVERSATION IS UNCHANGED: a second message goes to the same one, the store keeps naming it throughout, and
    /// no second conversation is made.
    /// MUTATION: in `askAssistant` call `onThread` for an existing `thread` too with a new id -> the store changes, red.
    func testAnExistingConversationStaysSavedThroughAMidSend() async {
        let hub = ScriptHub()
        let store = scratchStore()
        let model = ComposerModel(sender: sender(hub), drafts: store)
        await say(model, "first")
        XCTAssertEqual(store.loadThread(), "t1")
        hub.jobRunsForever = true
        model.text = "second"
        let sending = Task { await model.send() }
        await waitUntil { hub.sent.count == 2 }
        XCTAssertEqual(store.loadThread(), "t1")
        XCTAssertEqual(hub.created, 1)
        XCTAssertEqual(ComposerModel(sender: sender(hub), drafts: store).selected, "t1")
        sending.cancel()
        await sending.value
    }

    /// MOVING AWAY MID-SEND DOES NOT DRAG THE STORE BACK: if he opens another conversation while this one is sending, the
    /// store keeps naming the one he is looking at.
    /// MUTATION: delete `self.selected == startedAs` from the guard in `send()`'s `onMade` -> the store flips to t7, red.
    func testMovingAwayMidSendDoesNotChangeWhichConversationIsSaved() async {
        let sender = MakingSender()
        let store = scratchStore()
        let model = ComposerModel(sender: sender, drafts: store)
        model.text = "hello"
        let sending = Task { await model.send() }
        await waitUntil { sender.gate != nil }
        model.select("t2")
        sender.hubMakes("t7")
        for _ in 0..<20 { await Task.yield() }
        try? await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertEqual(store.loadThread(), "t2")
        sender.release(.answered("ok"))
        await sending.value
    }

    /// Dark pixels in the input row (below the transcript, above the home indicator).
    private func fieldInk(_ image: UIImage) -> Int {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        let k = Int(image.scale)
        var ink = 0
        for y in (FIELD_Y.lowerBound * k)..<(FIELD_Y.upperBound * k) {
            for x in (60 * k)..<(330 * k) {
                let i = (y * w + x) * 4
                if data[i] < 90 && data[i + 1] < 90 && data[i + 2] < 90 { ink += 1 }
            }
        }
        return ink
    }

    /// A MESSAGE THAT DID NOT GO COMES BACK INTO THE FIELD, with what he typed meanwhile after it, and attachments and subject.
    /// MUTATION: delete `putBack()` from the `.failed` branch -> the words are gone and the message is lost, red.
    func testAMessageThatDidNotGoComesBackIntoTheField() async {
        let gated = GatedSender()
        let store = scratchStore()
        let model = ComposerModel(sender: gated, drafts: store)
        model.attachMacFile(path: "/a/b.gcode", name: "b.gcode")
        model.text = "first words"
        let sending = Task { await model.send() }
        await waitUntil { gated.gate != nil }
        XCTAssertEqual(store.load(), "first words", "while in flight the SAVED copy is kept, so ending the app mid-send loses nothing")
        model.text = "typed meanwhile"
        gated.release(.failed(reason: "The hub hiccupped."))
        await sending.value
        XCTAssertEqual(model.text, "first words\ntyped meanwhile")
        XCTAssertEqual(model.attachments.map(\.name), ["b.gcode"])
        XCTAssertEqual(store.load(), "first words\ntyped meanwhile")
    }

    /// A DELIVERED MESSAGE NEVER COMES BACK AS A DRAFT, not on screen and not after the app is ended.
    /// MUTATION: delete `drafts?.save(text)` in the delivered branch -> the store still holds the sent words, red.
    func testADeliveredMessageLeavesNoDraftBehind() async {
        let store = scratchStore()
        let model = ComposerModel(sender: sender(ScriptHub()), drafts: store)
        await say(model, "hello there")
        XCTAssertEqual(model.text, "")
        XCTAssertEqual(store.load(), "")
        XCTAssertEqual(ComposerModel(sender: sender(ScriptHub()), drafts: store).text, "")
    }


    /// Horizontal extent, in points, of brand-blue pixels in the tab strip.
    private func chipBlueWidth(_ image: UIImage) -> Int {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        let k = Int(image.scale)
        var lo = Int.max, hi = Int.min
        for y in (STRIP_Y.lowerBound * k)..<(STRIP_Y.upperBound * k) {
            for x in 0..<w {
                let i = (y * w + x) * 4
                if abs(Int(data[i]) - 0x6B) < 12 && abs(Int(data[i + 1]) - 0xB5) < 12 && abs(Int(data[i + 2]) - 0xFF) < 12 {
                    lo = min(lo, x); hi = max(hi, x)
                }
            }
        }
        return hi >= lo ? (hi - lo) / k : 0
    }
}

/// A hub whose thread ends on the customer's turn and whose job is gone: what a restart mid-turn leaves behind.
private final class CutOffHub: HubAPI, @unchecked Sendable {
    let inner: ScriptHub
    let thread: String
    init(inner: ScriptHub, thread: String) { self.inner = inner; self.thread = thread }
    var isMock: Bool { true }
    func chatSendTurn(thread: String, message: String, filePath: String?, attachmentId: String?) async throws -> ChatTurnTicket {
        inner.threads[thread]?.turns.append(ChatTurnRecord(role: "customer", text: message))
        return ChatTurnTicket(jobId: "gone", state: "running")
    }
    func chatJob(id: String) async throws -> ChatJobStatus { throw HubError.notFound }
    func chatThreadPage(id: String, from: Int, measuredFrom: Int) async throws -> ChatThreadPage {
        try await inner.chatThreadPage(id: id, from: from, measuredFrom: measuredFrom)
    }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { MockHub.fixtureCatalogue }
    func printers() async throws -> [Printer] { [] }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
    func imageData(urlString: String) async throws -> Data { Data() }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func health() async throws -> HubHealth { throw HubError.notFound }
}


// MARK: - devd in the conversation (APP-CONTRACT-1C): Release / Not yet buttons, pictures, the dev_job push, videos

@MainActor
final class ChatDevdTests: XCTestCase {
    private func turns(_ rows: [[String: Any]]) throws -> [ChatTurnRecord] {
        try HubCoding.decode([ChatTurnRecord].self, from: JSONSerialization.data(withJSONObject: rows))
    }
    private static let devdQuestion: [String: Any] = [
        "role": "assistant", "text": "The change is ready. Release it?",
        "payload": ["kind": "question", "source": "devd", "job_id": "1022-abc123", "question": "Release it?",
                    "options": ["Release", "Not yet"]]]
    private static let modelQuestion: [String: Any] = [
        "role": "assistant", "text": "Which printer?", "payload": ["kind": "question", "options": ["SV08", "U1"]]]

    private func choices(_ items: [ConversationItem]) -> [(id: String, options: [String])] {
        items.compactMap { if case .choices(let id, let o) = $0 { return (id, o) } else { return nil } }
    }
    private func assistantWords(_ items: [ConversationItem]) -> [String] {
        items.compactMap { if case .assistant(_, let t, _) = $0 { return t } else { return nil } }
    }

    // MARK: Decoding

    /// MUTATION: drop `source` / `jobId` / `image` from `ChatTurnRecord.Payload` (or from the assignment in `init(from:)`) -> red.
    func testADevdTurnDecodesItsSourceJobAndPicture() throws {
        let t = try turns([[
            "role": "assistant", "text": "Here is the queue screen.",
            "payload": ["kind": "progress", "source": "devd", "job_id": "1022-abc123",
                        "image": ["attachment_id": "AbC123", "name": "queue-screen.jpg", "kind": "image"]]],
            Self.devdQuestion])
        XCTAssertEqual(t[0].source, "devd")
        XCTAssertTrue(t[0].isDevd)
        XCTAssertEqual(t[0].jobId, "1022-abc123")
        XCTAssertEqual(t[0].kind, "progress")
        XCTAssertEqual(t[0].image, ChatTurnImage(attachmentId: "AbC123", name: "queue-screen.jpg", kind: "image"))
        XCTAssertEqual(t[1].question, "Release it?")
        XCTAssertEqual(t[1].options, ["Release", "Not yet"])
        XCTAssertNil(t[1].image)
    }

    /// One odd picture must not make the turn (or the conversation) unreadable.
    /// MUTATION: decode `image` with `try` instead of `try?` -> the whole transcript throws, red.
    func testAnUnreadablePictureLeavesTheTurnReadable() throws {
        let t = try turns([["role": "assistant", "text": "hi", "payload": ["source": "devd", "image": ["name": 7]]],
                           ["role": "assistant", "text": "x", "payload": ["image": ["attachment_id": ""]]]])
        XCTAssertEqual(t.map(\.text), ["hi", "x"])
        XCTAssertNil(t[0].image)
        XCTAssertNil(t[1].image, "a picture with no id cannot be fetched, so it is no picture")
    }

    // MARK: Buttons only for the latest devd question

    /// MUTATION: delete the `case "question" where i == buttons` branch in `ConversationItem.build` -> no buttons, red.
    /// MUTATION: in `answerableDevdQuestion` drop `turns[q].isDevd` -> the model's question gets buttons, red.
    /// MUTATION: drop `status == "needs_answer"` -> an idle thread shows buttons, red.
    func testButtonsAreOnlyForTheLatestDevdQuestionWhileItWaits() throws {
        // An older devd question (answered), a model question (answered), and the latest devd question, unanswered.
        let t = try turns([Self.devdQuestion, ["role": "customer", "text": "Not yet"],
                           Self.modelQuestion, ["role": "customer", "text": "SV08"],
                           Self.devdQuestion])
        let items = ConversationItem.build(from: t, conversation: "c1", status: "needs_answer")
        let found = choices(items)
        XCTAssertEqual(found.count, 1, "one set of buttons, for the latest devd question only")
        XCTAssertEqual(found.first?.options, ["Release", "Not yet"])
        XCTAssertEqual(found.first?.id, "c1|c4")
        // Every other question keeps exactly today's rendering: its words with the options as bullet lines.
        let said = assistantWords(items)
        XCTAssertEqual(said[0], "The change is ready. Release it?\n\u{2022} Release\n\u{2022} Not yet")
        XCTAssertEqual(said[1], "Which printer?\n\u{2022} SV08\n\u{2022} U1")
        XCTAssertEqual(said[2], "The change is ready. Release it?", "the buttons carry the options, so they are not ALSO bullets")

        XCTAssertTrue(choices(ConversationItem.build(from: t, conversation: "c1", status: "idle")).isEmpty,
                      "not waiting on an answer: no buttons")
        XCTAssertTrue(choices(ConversationItem.build(from: t, conversation: "c1")).isEmpty, "no status known: no buttons")
    }

    /// The model asking its OWN question after devd's means the pending question is the model's: no buttons anywhere.
    func testAModelQuestionNeverGetsButtons() throws {
        let t = try turns([Self.devdQuestion, Self.modelQuestion])
        let items = ConversationItem.build(from: t, conversation: "c1", status: "needs_answer")
        XCTAssertTrue(choices(items).isEmpty)
        XCTAssertEqual(assistantWords(items).last, "Which printer?\n\u{2022} SV08\n\u{2022} U1")
    }

    /// A tap sends the option's words as an ordinary message, exactly as if typed, and leaves the field alone.
    /// MUTATION: make `choose` return without sending -> nothing reaches the hub, red.
    /// MUTATION: make `choose` send through `send()` after putting the option in the field -> the draft is lost, red.
    func testTappingReleaseSendsReleaseAsAnOrdinaryTurn() async throws {
        let hub = ScriptHub()
        hub.threads["t-devd"] = .init(turns: try turns([["role": "customer", "text": "Make the queue show time left."],
                                                        Self.devdQuestion]),
                                      status: "needs_answer", title: "Queue")
        let model = ComposerModel(sender: HubComposerSender(hub: { hub }))
        model.select("t-devd")
        await model.refreshConversation()
        guard let c = choices(model.conversation).first else { return XCTFail("the buttons are on screen") }
        model.text = "half-written words"
        await model.choose("Release", for: c.id)
        XCTAssertEqual(hub.sent.map(\.message), ["Release"])
        XCTAssertEqual(hub.sent.first?.thread, "t-devd")
        XCTAssertEqual(model.text, "half-written words", "the field is not touched by a button")
        XCTAssertTrue(model.chosen.contains(c.id))
        XCTAssertTrue(choices(model.conversation).isEmpty, "answered: the buttons are gone once the hub is read back")
        await model.choose("Release", for: c.id)
        XCTAssertEqual(hub.sent.count, 1, "one tap, one send")
    }

    /// A tap whose message does not go gives the buttons back, so it can be tapped again.
    /// MUTATION: delete `if case .notSent = status { chosen.remove(id) }` -> stuck dimmed, red.
    func testAFailedTapGivesTheButtonsBack() async throws {
        let hub = ScriptHub()
        hub.threads["t-devd"] = .init(turns: try turns([Self.devdQuestion]), status: "needs_answer", title: "Q")
        let model = ComposerModel(sender: HubComposerSender(hub: { hub }))
        model.select("t-devd")
        await model.refreshConversation()
        guard let c = choices(model.conversation).first else { return XCTFail("buttons") }
        hub.failNextSend = true
        await model.choose("Not yet", for: c.id)
        XCTAssertFalse(model.chosen.contains(c.id))
        XCTAssertEqual(model.text, "", "a button's words never land in the field")
    }

    // MARK: Pictures, fetched in pieces

    private func bytes(_ n: Int) -> Data { Data((0..<n).map { UInt8(truncatingIfNeeded: $0 &* 31 &+ 7) }) }

    /// MUTATION: in `ChatAttachmentDownload.run` return after the first piece -> short, red.
    /// MUTATION: keep fetching from offset 0 -> the walk does not advance (and the pieces repeat), red.
    /// MUTATION: ignore `done` and loop until an empty piece -> a fetch past the end, red.
    func testAPictureIsJoinedFromItsPiecesAndStopsAtDone() async throws {
        let all = bytes(1_000_000)
        var asked: [(Int, Int)] = []
        let got = try await ChatAttachmentDownload.run { offset, length in
            asked.append((offset, length))
            guard offset < all.count else { XCTFail("fetched past done"); throw HubError.notFound }
            let end = min(offset + length, all.count)
            return ChatAttachmentPiece(attachmentId: "a", name: nil, kind: "image", sizeBytes: all.count, offset: offset,
                                       length: end - offset, dataB64: all.subdata(in: offset..<end).base64EncodedString(),
                                       done: end >= all.count)
        }
        XCTAssertEqual(got, all)
        XCTAssertEqual(asked.map(\.0), [0, 393_216, 786_432])
        XCTAssertTrue(asked.allSatisfy { $0.1 == 393_216 }, "every request asks for at most the relay-safe piece")
    }

    /// A hub that never says `done` and sends nothing cannot spin the phone forever.
    func testAPieceThatDoesNotAdvanceIsAnError() async {
        do {
            _ = try await ChatAttachmentDownload.run { _, _ in
                ChatAttachmentPiece(attachmentId: nil, name: nil, kind: nil, sizeBytes: nil, offset: 0, length: 0, dataB64: "", done: false)
            }
            XCTFail("must throw")
        } catch {}
    }

    /// THE ROUTE, over BOTH roads: the home network and the relay ask for the same path and query and join the same bytes.
    /// MUTATION: break `chatAttachmentPiece`'s path or query in EITHER `HTTPHubClient` or `RelayHubClient` -> red.
    func testBothClientsFetchThePictureInPieces() async throws {
        let all = bytes(500_000)
        func answer(_ path: String, _ q: [String: String]) -> (Int, [String: Any]) {
            guard path == "/v1/chat/threads/t1/attachments/a1", let off = Int(q["offset"] ?? ""), let len = Int(q["length"] ?? "") else {
                return (404, ["reason": "no route \(path)"])
            }
            let end = min(off + len, all.count)
            return (200, ["attachment_id": "a1", "name": "x.jpg", "kind": "image", "size_bytes": all.count, "offset": off,
                          "length": end - off, "data_b64": all.subdata(in: off..<end).base64EncodedString(), "done": end >= all.count])
        }
        // Home network.
        StubURLProtocol.reset()
        defer { StubURLProtocol.reset() }
        StubURLProtocol.handler = { req, _ in
            let comps = URLComponents(url: req.url!, resolvingAgainstBaseURL: false)!
            let q = Dictionary(uniqueKeysWithValues: (comps.queryItems ?? []).map { ($0.name, $0.value ?? "") })
            let (status, body) = answer(comps.path, q)
            return StubURLProtocol.Reply(status, String(data: try! JSONSerialization.data(withJSONObject: body), encoding: .utf8)!)
        }
        let http = HTTPHubClient(baseURL: URL(string: "http://hub.test")!, token: "tok", session: StubURLProtocol.session())
        let viaHome = try await http.chatImage(thread: "t1", attachment: "a1")
        XCTAssertEqual(viaHome, all)
        XCTAssertEqual(StubURLProtocol.seen.count, 2)

        // Relay.
        let me = RelayIdentity()
        let relay = FakeRelay()
        relay.handler = { _, path, query, _ in answer(path, query) }
        let transport = RelayTransport(identity: me, hub: relay.pairedHub(for: me), link: relay, config: .fast())
        await transport.start()
        let up = await transport.waitUntilConnected(timeout: 3)
        XCTAssertTrue(up)
        let viaRelay = try await RelayHubClient(transport: transport).chatImage(thread: "t1", attachment: "a1")
        await transport.stop()
        XCTAssertEqual(viaRelay, all)
    }

    /// Fetched once and kept: a second look does not ask the hub again; a failure is said, not spun on.
    /// MUTATION: drop the `.loaded` early return in `ChatPictureStore.load` -> fetched twice, red.
    func testThePictureStoreKeepsWhatItFetchedAndSaysWhenItFailed() async {
        var calls = 0
        let png = UIGraphicsImageRenderer(size: CGSize(width: 4, height: 4)).pngData { $0.fill(CGRect(x: 0, y: 0, width: 4, height: 4)) }
        let store = ChatPictureStore { _, aid in
            calls += 1
            if aid == "bad" { throw HubError.notFound }
            return png
        }
        await store.load(thread: "t", attachment: "good")
        await store.load(thread: "t", attachment: "good")
        XCTAssertEqual(calls, 1)
        if case .loaded? = store.state(thread: "t", attachment: "good") {} else { XCTFail("loaded") }
        await store.load(thread: "t", attachment: "bad")
        XCTAssertEqual(store.state(thread: "t", attachment: "bad"), .failed)
    }

    /// A picture on an assistant turn becomes a picture row under its words.
    /// MUTATION: delete the `.picture` append in `ConversationItem.build` -> red.
    func testAPictureTurnShowsItsPicture() throws {
        let t = try turns([["role": "assistant", "text": "Here.", "payload": ["kind": "progress", "source": "devd",
                                                                               "image": ["attachment_id": "AbC", "kind": "image"]]]])
        let items = ConversationItem.build(from: t, conversation: "c1", status: "idle")
        XCTAssertEqual(items.count, 2)
        guard case .picture(_, let thread, let image) = items[1] else { return XCTFail("a picture row") }
        XCTAssertEqual(thread, "c1")
        XCTAssertEqual(image.attachmentId, "AbC")
    }

    // MARK: Rendering (hosted in a real window)

    /// devd's latest question while the tab waits: Release / Not yet as buttons under the CLAUDE block (ChatTab.swift's
    /// footer, drawn inside the shared package's block). The model's own question keeps its options as text.
    /// MUTATION: drop the `.buttons` branch in `ChatView.footerParts` -> no buttons, red.
    func testTheReleaseButtonsAreLaidOutAndOtherQuestionsHaveNone() async throws {
        let devd = try turns([Self.devdQuestion])[0]
        guard case .buttons(let opts)? = ChatView.footerParts(devd, isLatest: true, threadStatus: "needs_answer").first
        else { return XCTFail("devd's question has buttons") }
        let shown = HostedUI.ids(await HostedUI.identifiers(in: ChatChoiceButtons(options: opts, enabled: true) { _ in }))
        XCTAssertTrue(shown.isSuperset(of: ["chatChoice-0", "chatChoice-1"]), "shown: \(shown)")
        let stale = ChatView.footerParts(devd, isLatest: false, threadStatus: "needs_answer")
        XCTAssertFalse(stale.contains { if case .buttons = $0 { return true } else { return false } }, "an old question has no buttons")
        let model = try turns([Self.modelQuestion])[0]
        let parts = ChatView.footerParts(model, isLatest: true, threadStatus: "needs_answer")
        XCTAssertFalse(parts.contains { if case .buttons = $0 { return true } else { return false } }, "no uninvited buttons")
    }

    /// A picture that cannot be fetched says so in a line; it does not spin.
    /// MUTATION: map `.failed` to the spinner in `ChatPictureRow.ObservedPicture.content` (or make `store` a plain `let`) -> no line, red.
    func testAPictureThatCannotBeFetchedSaysSo() async throws {
        let rec = try turns([["role": "assistant", "text": "Here.", "payload": ["image": ["attachment_id": "gone"]]]])[0]
        guard case .picture(let image)? = ChatView.footerParts(rec, isLatest: true, threadStatus: "idle").first
        else { return XCTFail("a picture part") }
        let store = ChatPictureStore { _, _ in throw HubError.notFound }
        let shown = HostedUI.ids(await HostedUI.identifiers(in: ChatPictureRow(thread: "c1", image: image, store: store)))
        XCTAssertTrue(shown.contains("chatPictureUnavailable"), "shown: \(shown)")
    }

    // MARK: The dev_job push

    /// MUTATION: delete the `chatThread(in:)` line from `NotificationTap.handle` -> the tap opens nothing, red.
    /// MUTATION: read `threadId` instead of `thread_id` -> nil, red.
    func testADevdPushOpensItsConversation() {
        let info: [AnyHashable: Any] = ["aps": ["alert": ["title": "PrinterPilot", "body": "Ready to release"]],
                                        "event": "dev_job", "thread_id": "th-42", "job_id": "1022-abc123"]
        XCTAssertEqual(NotificationTap.chatThread(in: info), "th-42")
        let app = AppModel(settings: HubSettings(), arguments: ["--mockhub"],
                           pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                           identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
        NotificationTap.handle(info, app: app)
        XCTAssertEqual(app.showChatThreadId, "th-42")
        XCTAssertNil(app.showPrinterId, "a devd push is not about a printer")
    }

    /// A safety-check card pushed to the phone opens its conversation, where Approve / Not now are.
    /// MUTATION: drop "chat_card" from `NotificationTap.chatEvents` -> nil, red.
    func testACardPushOpensItsConversation() {
        let info: [AnyHashable: Any] = ["aps": ["alert": ["title": "PrinterPilot needs your OK", "body": "Copy a model"]],
                                        "event": "chat_card", "thread_id": "th-7"]
        XCTAssertEqual(NotificationTap.chatThread(in: info), "th-7")
        let app = AppModel(settings: HubSettings(), arguments: ["--mockhub"],
                           pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                           identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
        NotificationTap.handle(info, app: app)
        XCTAssertEqual(app.showChatThreadId, "th-7")
    }

    /// The reply-ready push opens the conversation whose reply it announces.
    /// MUTATION: drop "chat_reply" from `NotificationTap.chatEvents` -> nil, red.
    func testAReplyReadyPushOpensItsConversation() {
        let info: [AnyHashable: Any] = ["aps": ["alert": ["title": "PrinterPilot", "body": "The SV08 is levelled"]],
                                        "event": "chat_reply", "thread_id": "th-9"]
        XCTAssertEqual(NotificationTap.chatThread(in: info), "th-9")
        let app = AppModel(settings: HubSettings(), arguments: ["--mockhub"],
                           pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                           identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
        NotificationTap.handle(info, app: app)
        XCTAssertEqual(app.showChatThreadId, "th-9")
    }

    /// COLD LAUNCH FROM THE PUSH (the tap "opens on the last tab which was open before the app was shut"). The tap can reach the
    /// delegate before the first screen has set `AppDelegate.app`; it is kept and handled once the model exists, rather than dropped
    /// (which left the tab iOS restored on screen).
    /// MUTATION: delete `guard let app else { pending = info; return }` from `NotificationTap.handle` -> nothing is kept, red.
    /// MUTATION: delete the `didSet` on `AppDelegate.app` -> the kept tap is never handled, red.
    func testAReplyPushThatLaunchedTheAppOpensItsConversationOnceTheAppIsReady() {
        let saved = AppDelegate.app, savedDismiss = NotificationTap.dismissPresented
        defer { AppDelegate.app = saved; NotificationTap.pending = nil; NotificationTap.dismissPresented = savedDismiss }
        AppDelegate.app = nil
        NotificationTap.dismissPresented = {}
        let info: [AnyHashable: Any] = ["aps": ["alert": ["title": "PrinterPilot", "body": "Done"]],
                                        "event": "chat_reply", "thread_id": "th-cold"]
        // What the delegate does with the tap as the app launches (`userNotificationCenter(_:didReceive:)`).
        NotificationTap.handle(info, app: AppDelegate.app)
        let app = AppModel(settings: HubSettings(), arguments: ["--mockhub"],
                           pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                           identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
        XCTAssertNil(app.showChatThreadId)
        AppDelegate.app = app                         // what the first screen's `onAppear` does
        XCTAssertEqual(app.showChatThreadId, "th-cold", "the conversation the push was about")
        XCTAssertNil(NotificationTap.pending, "handled once, not again on the next launch")
        // A printer alert that launched the app still opens its printer the same way.
        AppDelegate.app = nil
        NotificationTap.handle(["event": "alert", "printerId": "sv08", "alert_id": "al-2"], app: AppDelegate.app)
        AppDelegate.app = app
        XCTAssertEqual(app.showPrinterId, "sv08")
    }

    /// The alert push is unchanged, and opens no conversation.
    func testAnAlertPushStillShowsItsPrinter() {
        let info: [AnyHashable: Any] = ["event": "alert", "printerId": "sv08", "alert_id": "al-1", "thread_id": "th-x"]
        XCTAssertNil(NotificationTap.chatThread(in: info), "only chat pushes open a conversation")
        let app = AppModel(settings: HubSettings(), arguments: ["--mockhub"],
                           pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                           identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
        NotificationTap.handle(info, app: app)
        XCTAssertEqual(app.showPrinterId, "sv08")
        XCTAssertNil(app.showChatThreadId)
    }

    // MARK: Video, original file, the hub's limit

    /// MUTATION: delete the `video ||` in `ChatAttachmentUpload.run` -> the 9 MB video is refused by the phone's 8 MB, red.
    func testAVideoIsNotHeldToThePhonesLimitAndGoesWhole() async throws {
        let video = bytes(9 * 1024 * 1024)
        var stored = Data()
        var begun: [String: Any]?
        let ref = try await ChatAttachmentUpload.run(thread: "t", name: "clip.mov", data: video) { path, json in
            switch path {
            case "/v1/chat/threads/t/attachments":
                begun = json
                return try JSONSerialization.data(withJSONObject: ["attachment_id": "v1", "chunk_bytes": 393_216, "max_bytes": 200 * 1024 * 1024])
            case "/v1/chat/threads/t/attachments/v1/chunks":
                stored.append(Data(base64Encoded: json["data_b64"] as! String)!)
                return try JSONSerialization.data(withJSONObject: ["received_bytes": stored.count])
            default:
                return try JSONSerialization.data(withJSONObject: ["attachment_id": "v1", "kind": "video", "size_bytes": stored.count])
            }
        }
        XCTAssertEqual(ref.attachmentId, "v1")
        XCTAssertEqual(stored, video, "the original bytes, unchanged")
        XCTAssertEqual(begun?["size_bytes"] as? Int, video.count)
    }

    /// The hub's `max_bytes` is the limit for a video: over it is refused before a byte is sent, in words naming the hub's number.
    /// A photo keeps the phone's own limit (4096 MB since #530).
    /// MUTATION: delete the `begun.maxBytes` check -> the chunks are sent, red.
    func testAVideoOverTheHubsLimitIsRefusedAndAPhotoKeepsTheEightMegabytes() async {
        var chunks = 0
        do {
            _ = try await ChatAttachmentUpload.run(thread: "t", name: "clip.mp4", data: bytes(3 * 1024 * 1024)) { path, _ in
                if path.hasSuffix("/chunks") { chunks += 1 }
                return try JSONSerialization.data(withJSONObject: ["attachment_id": "v1", "max_bytes": 2 * 1024 * 1024])
            }
            XCTFail("over the hub's limit must be refused")
        } catch HubError.server(let status, let words) {
            XCTAssertEqual(status, 413)
            XCTAssertTrue(words.contains("2 MB"), words)
        } catch { XCTFail("\(error)") }
        XCTAssertEqual(chunks, 0)

        // A photo keeps the phone's own limit, which is 4 GB since #530 (c5566a9b; it was 8 MB). A sparse file mapped into
        // memory stands in for 4 GB + 1 byte, so nothing that size is ever allocated.
        let sparse = FileManager.default.temporaryDirectory.appendingPathComponent("over-\(UUID().uuidString).jpg")
        FileManager.default.createFile(atPath: sparse.path, contents: nil)
        let h = try! FileHandle(forWritingTo: sparse)
        try! h.truncate(atOffset: UInt64(ChatAttachmentLimits.maxBytes + 1))
        try! h.close()
        defer { try? FileManager.default.removeItem(at: sparse) }
        let huge = try! Data(contentsOf: sparse, options: .alwaysMapped)
        XCTAssertEqual(ChatAttachmentLimits.limitWords, "4096 MB")
        var posted = 0
        do {
            _ = try await ChatAttachmentUpload.run(thread: "t", name: "photo.jpg", data: huge) { _, _ in
                posted += 1; return Data("{}".utf8)
            }
            XCTFail("a photo over the phone's limit must be refused")
        } catch HubError.server(let status, let words) {
            XCTAssertEqual(status, 413)
            XCTAssertTrue(words.contains("4096 MB"), words)
        } catch { XCTFail("\(error)") }
        XCTAssertEqual(posted, 0)
    }

    /// A video picked on the phone is prepared as the original file, unshrunk and over 8 MB.
    /// MUTATION: delete the video branch in `ComposerUploadPrep.file` -> refused at 8 MB, red.
    func testAVideoFileIsPreparedWhole() throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("pp-\(UUID().uuidString).mov")
        let data = bytes(9 * 1024 * 1024)
        try data.write(to: url)
        defer { try? FileManager.default.removeItem(at: url) }
        guard case .ready(let up) = ComposerUploadPrep.file(url) else { return XCTFail("a video must not be refused by the phone") }
        XCTAssertEqual(up.data, data)
        XCTAssertEqual(up.name, url.lastPathComponent)
    }
}

// MARK: - A chat tab behaves like a reference app tab: a running turn, follow-ups, progress, Stop

/// A hub whose one conversation is mid-turn. `finishAfter` polls later the turn ends with an answer; the job id is forgotten
/// (404) when `jobsLost`, as after a hub restart.
private final class RunningHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    var turns: [ChatTurnRecord] = [ChatTurnRecord(role: "customer", text: "build it")]
    var status = "running"
    var jobId: String? = "j1"
    var jobsLost = false
    var live: String?
    var stopError: HubError?
    private(set) var stops = 0
    private(set) var sentMessages: [String] = []
    private(set) var threadReads = 0

    func finish(_ words: String) {
        turns.append(ChatTurnRecord(role: "assistant", text: words, kind: "answer"))
        status = "idle"; jobId = nil
    }
    func chatSendTurn(thread: String, message: String, filePath: String?, attachmentId: String?) async throws -> ChatTurnTicket {
        sentMessages.append(message)
        turns.append(ChatTurnRecord(role: "customer", text: message))
        return ChatTurnTicket(jobId: jobId ?? "j2", state: "running")      // the SAME job while it runs
    }
    func chatJob(id: String) async throws -> ChatJobStatus {
        if jobsLost { throw HubError.notFound }
        return ChatJobStatus(jobId: id, state: "running", note: nil, result: nil, liveText: live)
    }
    func chatStop(thread: String) async throws {
        stops += 1
        if let stopError { throw stopError }
        finish("Stopped.")
    }
    func chatThreadPage(id: String, from: Int, measuredFrom: Int) async throws -> ChatThreadPage {
        threadReads += 1
        return ChatThreadPage(threadId: id, status: status, jobId: jobId, transcript: Array(turns.dropFirst(from)),
                              transcriptTotal: turns.count, from: from, nextFrom: nil, nextMeasuredFrom: nil)
    }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { MockHub.fixtureCatalogue }
    func printers() async throws -> [Printer] { [] }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
    func imageData(urlString: String) async throws -> Data { Data() }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func health() async throws -> HubHealth { throw HubError.notFound }
    func chatThreads() async throws -> [ChatThreadSummary] {
        [ChatThreadSummary(threadId: "t1", title: "build it", status: status, turns: turns.count, updated: 0, jobId: jobId)]
    }
}

@MainActor
final class ChatRunningTurnTests: XCTestCase {
    private func model(_ hub: RunningHub) -> ComposerModel {
        let suite = UserDefaults(suiteName: "ChatRunningTurnTests-\(UUID().uuidString)")!
        let drafts = ComposerDraftStore(defaults: suite)
        drafts.saveThread("t1")
        let m = ComposerModel(sender: HubComposerSender(hub: { hub }), drafts: drafts)
        m.watchEvery = 5_000_000
        return m
    }
    private func until(_ cond: () -> Bool) async {
        for _ in 0..<400 where !cond() { try? await Task.sleep(nanoseconds: 5_000_000) }
    }

    /// OLD HUBS STILL DECODE: the new fields are optional.
    /// MUTATION: make `ChatJobStatus.liveText` or `ChatThreadPage.jobId` non-optional -> the "absent" half throws, red.
    func testNewFieldsAreOptionalOnTheWire() throws {
        let withIt = try HubCoding.decode(ChatJobStatus.self, from: Data(#"{"job_id":"j","state":"running","live_text":"typing"}"#.utf8))
        XCTAssertEqual(withIt.liveText, "typing")
        let without = try HubCoding.decode(ChatJobStatus.self, from: Data(#"{"job_id":"j","state":"running"}"#.utf8))
        XCTAssertNil(without.liveText)
        let page = try HubCoding.decode(ChatThreadPage.self, from: Data(#"{"thread_id":"t","status":"running","job_id":"j9","transcript":[]}"#.utf8))
        XCTAssertEqual(page.jobId, "j9")
        let old = try HubCoding.decode(ChatThreadSummary.self, from: Data(#"{"thread_id":"t","status":"idle"}"#.utf8))
        XCTAssertNil(old.jobId)
    }

    /// A FOLLOW-UP INTO A RUNNING TURN IS ACCEPTED, NOT WAITED ON, and never "Not sent".
    /// MUTATION: delete `if followUp { return .queued }` in `askAssistant` -> this hangs polling a job that never ends, red.
    func testAFollowUpIsQueuedWithoutWaiting() async throws {
        let hub = RunningHub()
        let reply = try await hub.askAssistant(message: "and add a lid", filePath: nil, thread: "t1", pollEvery: 1_000_000, followUp: true)
        XCTAssertEqual(reply, .queued)
        XCTAssertEqual(hub.sentMessages, ["and add a lid"])
    }

    /// THERE IS NO 20-MINUTE GIVE-UP, AND A LOST JOB IS RE-ATTACHED, not answered with the interim text. The thread holds a
    /// progress turn (an assistant turn) while running; reading it as "the answer" was the trap.
    /// MUTATION: in the 404 branch, call `AssistantReply.lastReply` before checking `snap.isRunning` -> returns "Halfway there", red.
    func testALostJobFollowsTheThreadUntilItReallyEnds() async throws {
        let hub = RunningHub()
        hub.jobsLost = true
        hub.turns.append(ChatTurnRecord(role: "assistant", text: "Halfway there", kind: "progress"))
        Task { try? await Task.sleep(nanoseconds: 40_000_000); hub.finish("All done.") }
        let reply = try await hub.askAssistant(message: "go", filePath: nil, thread: "t1", pollEvery: 2_000_000)
        XCTAssertEqual(reply, .answer("All done."))
    }

    /// WHILE THE THREAD IS RUNNING: the field accepts a follow-up, Stop is offered, the transcript refreshes by itself (steps
    /// and progress appear), and the job's live text is the trailing line. All of it ends when the turn does.
    /// MUTATION: `canSend` back to `status != .sending && ...` is not what blocks here (status is idle), so the mutation is
    /// deleting `attachIfRunning()` from `refreshConversation` -> the progress line never appears, red.
    func testARunningConversationShowsProgressTakesFollowUpsAndEnds() async {
        let hub = RunningHub()
        let m = model(hub)
        await m.opened()
        XCTAssertTrue(m.isRunning)
        XCTAssertTrue(m.canStop)
        m.text = "also make it red"
        XCTAssertTrue(m.canSend, "a running conversation takes a follow-up")

        hub.turns.append(ChatTurnRecord(role: "tool", text: "slice it", tool: "slice_model", ok: true))
        hub.turns.append(ChatTurnRecord(role: "assistant", text: "Slicing now.", kind: "progress"))
        hub.live = "Almost there, just checking the"
        await until { m.conversation.contains { if case .assistant(_, "Slicing now.", _) = $0 { return true } else { return false } } }
        XCTAssertTrue(m.conversation.contains { if case .assistant(_, "Slicing now.", _) = $0 { return true } else { return false } },
                      "a progress message appears without being asked for")
        await until { if case .assistant(let id, _, _)? = m.conversation.last { return id == "live" } else { return false } }
        guard case .assistant("live", let words, _)? = m.conversation.last else { return XCTFail("no live line") }
        XCTAssertEqual(words, "Almost there, just checking the")

        await m.send()
        XCTAssertEqual(hub.sentMessages, ["also make it red"])
        if case .notSent = m.status { XCTFail("a follow-up into a running turn is never 'Not sent'") }

        hub.finish("Done.")
        await until { !m.isRunning }
        XCTAssertFalse(m.isRunning)
        XCTAssertFalse(m.canStop)
        XCTAssertFalse(m.conversation.contains { $0.id == "live" }, "the live line goes when the turn ends")
        m.stopWatching()
    }

    /// STOP asks the hub, and a 409 ("nothing is running") is not an error: the conversation is just read again.
    /// MUTATION: make `stop()` return on any error -> the 409 case leaves a note, red; delete the sender call -> `stops` is 0, red.
    func testStopAsksTheHubAndATooLate409IsQuiet() async {
        let hub = RunningHub()
        let m = model(hub)
        await m.opened()
        await m.stop()
        XCTAssertEqual(hub.stops, 1)
        XCTAssertFalse(m.isRunning, "the stopped turn ended and the refresh shows it")

        let late = RunningHub()
        late.stopError = .server(status: 409, message: "Nothing is running.")
        late.finish("Finished just before.")
        let m2 = model(late)
        await m2.opened()
        await m2.stop()
        XCTAssertNil(m2.conversationNote, "409 just refreshes")
        m2.stopWatching()
    }
}
