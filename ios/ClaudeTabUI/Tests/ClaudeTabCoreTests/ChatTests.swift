import Foundation
import Testing
@testable import ClaudeTabCore

@Suite("Chat tab: contract and reducer")
struct ChatTests {
    func dec<T: Decodable>(_ t: T.Type, _ s: String) throws -> T { try ChatCodec.decode(t, Data(s.utf8)) }

    @Test func threadListDecodesAndToleratesMissingFields() throws {
        let r = try dec(ChatThreadsResponse.self, #"{"threads":[{"thread_id":"a","title":"Costume","updated":100,"status":"running","turns":3,"session":"live","job_id":"j1","owner":"Alex"},{"thread_id":"b"}],"kill_switch":true}"#)
        #expect(r.killSwitch)
        #expect(r.threads[0].jobId == "j1" && r.threads[0].dot == .working)
        #expect(r.threads[1].status == "idle" && r.threads[1].displayTitle == "New chat")
        let none = try dec(ChatThreadsResponse.self, "{}")
        #expect(none.threads.isEmpty && !none.killSwitch)
    }

    @Test func listIsNewestFirstAndDotsMatchStatus() throws {
        var s = ChatState()
        s.apply(threads: ChatThreadsResponse(threads: [
            ChatThreadSummary(threadId: "old", title: "o", updated: 1),
            ChatThreadSummary(threadId: "new", title: "n", updated: 9, status: "needs_answer"),
            ChatThreadSummary(threadId: "rest", title: "r", updated: 5, session: "resting")]))
        #expect(s.threads.map(\.threadId) == ["new", "rest", "old"])
        #expect(s.threads[0].dot == .waiting && s.threads[1].dot == .resting && s.threads[2].dot == .idle)
    }

    @Test func turnsMergeByIndex() throws {
        var s = ChatState(); s.open("t")
        let t = { (n: Int) in ChatTurn(role: "assistant", text: "m\(n)") }
        let ok1000 = s.apply(thread: ChatThreadDetail(threadId: "t", transcript: [t(0), t(1)]))
        #expect(ok1000)
        #expect(s.nextTurnIndex == 2)
        // incremental: from 2 appends
        let ok9039 = s.apply(thread: ChatThreadDetail(threadId: "t", from: 2, transcript: [t(2)]))
        #expect(ok9039)
        #expect(s.turns.map(\.text) == ["m0", "m1", "m2"])
        // from 1 replaces the tail (the Mac rewrote its last turn)
        let ok9528 = s.apply(thread: ChatThreadDetail(threadId: "t", from: 1, transcript: [ChatTurn(role: "assistant", text: "x")]))
        #expect(ok9528)
        #expect(s.turns.map(\.text) == ["m0", "x"])
        // a gap is refused and changes nothing
        let ok4488 = s.apply(thread: ChatThreadDetail(threadId: "t", from: 7, transcript: [t(7)]))
        #expect(!ok4488)
        #expect(s.turns.count == 2)
        // another thread's answer is ignored
        s.apply(thread: ChatThreadDetail(threadId: "other", transcript: [t(0)]))
        #expect(s.turns.count == 2)
    }

    @Test func jobDecodesAndDrivesPolling() throws {
        let j = try dec(ChatJob.self, #"{"job_id":"j","thread_id":"t","state":"running","note":"Looking","elapsed_s":4.5,"steps":[{"tool":"ledger","state":"done"},{"tool":"send","state":"running"}],"live_text":"Hel"}"#)
        #expect(j.isActive && j.liveText == "Hel" && j.steps[1].tool == "send")
        var s = ChatState(); s.open("t")
        s.apply(thread: ChatThreadDetail(threadId: "t", status: "running", jobId: "j", transcript: []))
        #expect(s.shouldPoll && s.isBusy)
        s.apply(job: j)
        #expect(s.shouldPoll)
        s.apply(job: ChatJob(jobId: "j", threadId: "t", state: "done"))
        #expect(!s.shouldPoll && s.jobId == nil)
        s.jobGone(); #expect(s.job == nil)
    }

    @Test func aJobFromAnotherThreadIsIgnored() {
        var s = ChatState(); s.open("t")
        s.apply(job: ChatJob(jobId: "j", threadId: "zzz", state: "running"))
        #expect(s.job == nil)
    }

    @Test func unsentTextIsKeptUntilItSends() {
        var s = ChatState()
        s.open("t1")
        let p = PendingSend(clientId: "x", text: "hello")
        s.queue(p)
        s.markFailed("x", "offline")
        #expect(s.pending.first?.text == "hello" && s.pending.first?.failed == "offline")
        s.queue(PendingSend(clientId: "x", text: "hello"))        // retry with the same client id replaces, never duplicates
        #expect(s.pending.count == 1 && s.pending[0].failed == nil)
        s.markSent("x")
        #expect(s.pending.isEmpty)
    }

    /// Review finding: leaving the tab used to clear unsent messages, so a failed send was lost on Back.
    @Test func anUnsentMessageSurvivesLeavingTheTabAndOnlyShowsInItsOwnTab() {
        var s = ChatState()
        s.open("t1")
        s.queue(PendingSend(clientId: "x", threadId: "t1", text: "hello"))
        s.markFailed("x", "offline")
        s.close()
        s.open("t2")
        #expect(s.pending.isEmpty)                                   // not shown in another tab
        s.close()
        s.open("t1")
        #expect(s.pending.map(\.clientId) == ["x"] && s.pending[0].failed == "offline")
        s.markSent("x")
        #expect(s.allPending.isEmpty)
    }

    /// Review finding: a lost upload left Discard as the only way out, which drops the typed words too.
    @Test func aLostUploadIsUploadedAgainAndTheWordsCanGoWithoutTheFiles() throws {
        var s = ChatState()
        s.open("t1")
        s.queue(PendingSend(clientId: "x", threadId: "t1", text: "see this",
                            attachments: [PendingAttachment(localId: "L1", name: "a.jpg", data: Data([1, 2, 3])),
                                          PendingAttachment(localId: "L2", name: "b.txt", data: Data([4]))]))
        let ref = try dec(ChatAttachmentRef.self, #"{"attachment_id":"aid","name":"a.jpg","kind":"image","size_bytes":3}"#)
        s.markUploaded("x", attachment: "L1", ref)
        #expect(s.pending[0].attachments[0].uploaded?.attachmentId == "aid" && s.pending[0].attachments[1].uploaded == nil)
        s.forgetUploads("x")
        #expect(s.pending[0].attachments.allSatisfy { $0.uploaded == nil } && s.pending[0].attachments[0].data == Data([1, 2, 3]))
        s.dropAttachments("x")
        #expect(s.pending[0].attachments.isEmpty && s.pending[0].text == "see this")
    }

    @Test func updatedAcceptsEpochOrISO() throws {
        #expect(try dec(ChatThreadSummary.self, #"{"thread_id":"a","updated":12.5}"#).updated == 12.5)
        #expect(try dec(ChatThreadSummary.self, #"{"thread_id":"a","updated":"1970-01-01T00:01:40Z"}"#).updated == 100)
    }

    @Test func errorWordsForChat() {
        #expect(ChatErrors.words(status: 403, raw: "Approve this phone with: python3 -m sample_app chat-approve x").contains("chat-approve"))
        #expect(ChatErrors.words(status: 429, raw: "").contains("Wait"))
        #expect(ChatErrors.words(status: 500, raw: "") == "Something went wrong.")
    }

    // MARK: waiting for the user in Owlka (the new wire)

    @Test func owlkaWaitingDecodesOnThreadSummaryDetailAndJob() throws {
        let w = #""activity":{"working":false,"owlka_waiting":[{"id":"a1","title":"Send the email","delivered":true},{"id":"a2","title":"Pay","delivered":false,"future_key":1}]}"#
        let sum = try dec(ChatThreadSummary.self, #"{"thread_id":"t","# + w + "}")
        #expect(sum.activity?.owlkaWaiting?.map(\.id) == ["a1", "a2"] && sum.activity?.owlkaWaiting?[1].delivered == false)
        let det = try dec(ChatThreadDetail.self, #"{"thread_id":"t","transcript":[],"# + w + "}")
        #expect(det.activity?.owlkaWaiting?.first?.title == "Send the email")
        let job = try dec(ChatJob.self, #"{"job_id":"j","thread_id":"t","state":"running","# + w + "}")
        #expect(job.activity?.owlkaWaiting?.count == 2)
        // absent or empty = nothing waiting, and a thread that never heard of it still decodes
        #expect(try dec(ChatThreadDetail.self, #"{"thread_id":"t","transcript":[],"activity":{"working":true}}"#).activity?.owlkaWaiting == nil)
        #expect(ChatOwlkaWaiting.line(try dec(ChatActivity.self, #"{"owlka_waiting":[]}"#).owlkaWaiting) == nil)
        // a malformed entry never blanks the activity
        #expect(try dec(ChatThreadDetail.self, #"{"thread_id":"t","transcript":[],"activity":{"working":true,"owlka_waiting":"oops"}}"#).activity?.working == true)
    }

    @Test func owlkaWaitingLineWords() {
        let a = ChatOwlkaWaiting(id: "1", title: "Send the email"), b = ChatOwlkaWaiting(id: "2", title: "Pay", delivered: false)
        #expect(ChatOwlkaWaiting.line(nil) == nil && ChatOwlkaWaiting.line([]) == nil)
        #expect(ChatOwlkaWaiting.line([a]) == "Waiting for the owner in Owlka: Send the email")
        #expect(ChatOwlkaWaiting.line([b]) == "Not sent to Owlka yet, will retry: Pay")
        #expect(ChatOwlkaWaiting.line([a, a]) == "Waiting for the owner in Owlka (2 steps)")
        #expect(ChatOwlkaWaiting.line([a, b, b]) == "Waiting for the owner in Owlka (3 steps) · 2 not sent yet")
    }

    @Test func owlkaNotePayloadDecodesAndOffersRetryOnlyWhileNewest() throws {
        let note = try dec(ChatTurn.self, #"{"role":"assistant","text":"Approved, but it did not run.","payload":{"kind":"owlka","event":"approved_not_run","ask_id":"k9","step":"send x","retry_text":"Please send x again"}}"#)
        #expect(note.payload?.kind == "owlka" && note.payload?.owlkaEvent == "approved_not_run")
        #expect(note.payload?.askId == "k9" && note.payload?.step == "send x" && note.payload?.retryText == "Please send x again")
        var s = ChatState(); s.open("t")
        s.apply(thread: ChatThreadDetail(threadId: "t", transcript: [ChatTurn(role: "customer", text: "go"), note]))
        #expect(s.retryableOwlkaNote == 1)
        // an unsent message already queued hides it, and so does any later customer message
        s.queue(PendingSend(threadId: "t", text: "Please send x again"))
        #expect(s.retryableOwlkaNote == nil)
        s.allPending = []
        s.apply(thread: ChatThreadDetail(threadId: "t", transcript: [ChatTurn(role: "customer", text: "go"), note, ChatTurn(role: "customer", text: "later")]))
        #expect(s.retryableOwlkaNote == nil)
        // other events, and an empty retry_text, offer nothing
        let declined = try dec(ChatTurn.self, #"{"role":"assistant","text":"the owner said no.","payload":{"kind":"owlka","event":"declined","ask_id":"k","step":"s","retry_text":"x"}}"#)
        let empty = try dec(ChatTurn.self, #"{"role":"assistant","text":"n","payload":{"kind":"owlka","event":"approved_not_run","retry_text":"  "}}"#)
        for t in [declined, empty] {
            s.apply(thread: ChatThreadDetail(threadId: "t", transcript: [t]))
            #expect(s.retryableOwlkaNote == nil)
        }
        // the note is an ordinary assistant row
        #expect(ChatRow.rows([note]).count == 1)
    }

    // MARK: attachments

    @Test func chunkPlanCoversEveryByteInOrder() {
        let p = ChatAttachmentPlan(totalBytes: 1_000_000, chunkBytes: 393_216)
        #expect(p.chunks.map(\.index) == [0, 1, 2])
        #expect(p.chunks.map(\.length) == [393_216, 393_216, 213_568])
        #expect(p.chunks.map(\.offset) == [0, 393_216, 786_432])
        #expect(ChatAttachmentPlan(totalBytes: 393_216, chunkBytes: 393_216).chunks.count == 1)
        #expect(ChatAttachmentPlan(totalBytes: 0, chunkBytes: 100).chunks.isEmpty)
        #expect(ChatAttachmentPlan(totalBytes: 10, chunkBytes: 0).chunks.count == 1)     // a bad chunk size falls back to the default
    }

    @Test func attachmentLimitsAndScaling() {
        #expect(ChatAttachmentPlan.problem(size: 0) != nil)
        #expect(ChatAttachmentPlan.problem(size: 8 * 1024 * 1024 + 1) == nil)            // the old 8 MB limit is gone
        #expect(ChatAttachmentPlan.problem(size: 8 * 1024 * 1024 + 1, max: 8 * 1024 * 1024)?.contains("8 MB") == true)
        #expect(ChatAttachmentPlan.problem(size: 5000) == nil)
        let s = ChatAttachmentPlan.scaledSize(width: 4032, height: 3024)
        #expect(s.width == 2048 && s.height == 1536)
        let small = ChatAttachmentPlan.scaledSize(width: 800, height: 600)
        #expect(small.width == 800 && small.height == 600)
    }

    @Test func attachedFileDecodesOnACustomerTurn() throws {
        let t = try dec(ChatTurn.self, #"{"role":"customer","text":"look","payload":{"who":"Robin","attached_file":{"attachment_id":"a1","name":"x.jpg","kind":"image","size_bytes":1234}}}"#)
        let f = try #require(t.payload?.attachedFiles.first)
        #expect(f.attachmentId == "a1" && f.isImage && f.sizeBytes == 1234 && f.name == "x.jpg")
        let plain = try dec(ChatTurn.self, #"{"role":"customer","text":"hi"}"#)
        #expect(plain.payload?.attachedFiles.isEmpty ?? true)
        let txt = try dec(ChatTurn.self, #"{"role":"customer","text":"hi","payload":{"attached_file":{"attachment_id":"b","kind":"text"}}}"#)
        #expect(txt.payload?.attachedFiles.first?.isImage == false)
        // several files: `attached_files` wins over the single `attached_file`
        let many = try dec(ChatTurn.self, #"{"role":"customer","text":"hi","payload":{"attached_file":{"attachment_id":"a"},"attached_files":[{"attachment_id":"a","kind":"image"},{"attachment_id":"b","kind":"image"}]}}"#)
        #expect(many.payload?.attachedFiles.map(\.attachmentId) == ["a", "b"])
    }

    @Test func uploadedAttachmentSurvivesAFailedSend() {
        var s = ChatState(); s.open("t")
        let p = PendingSend(clientId: "c1", threadId: "t", text: "hi", attachments: [PendingAttachment(localId: "L", name: "p.jpg", data: Data([1, 2]))])
        s.queue(p)
        s.markUploaded("c1", attachment: "L", ChatAttachedFile(attachmentId: "a9", name: "p.jpg", kind: "image"))
        s.markFailed("c1", "offline")
        let kept = s.pendingSend("c1")
        #expect(kept?.text == "hi" && kept?.attachments.first?.data == Data([1, 2]) && kept?.attachments.first?.uploaded?.attachmentId == "a9")
        #expect(kept?.clientId == "c1")
    }

    @Test func pieceDecodes() throws {
        let p = try dec(ChatAttachmentPiece.self, #"{"attachment_id":"a","offset":0,"length":3,"data_b64":"AQID","done":true}"#)
        #expect(Data(base64Encoded: p.dataB64) == Data([1, 2, 3]) && p.done)
    }
}


@Suite struct ChatLandingTests {
    @Test func noChatsStartsANewOne() {
        #expect(ChatLanding.choose([]) == .create)
    }

    @Test func otherwiseTheMostRecentlyUpdatedChatOpens() {
        let ts = [ChatThreadSummary(threadId: "old", title: "o", updated: 100), ChatThreadSummary(threadId: "newest", title: "n", updated: 300),
                  ChatThreadSummary(threadId: "mid", title: "m", updated: 200)]
        #expect(ChatLanding.choose(ts) == .open("newest"))
    }
}

/// Records every request; answers a thread read with an empty page. UX sweep (user.chat.never-lose-message): an unsent
/// message held on the phone is opened at landing, before the hub is asked. MUTATION: make `openUnsentIfNothingOpen` return
/// false -> nothing open, the message is off screen.
@Test func anUnsentMessageIsOpenedFromThePhoneWithNoHub() {
    var s = ChatState()
    s.queue(PendingSend(threadId: "t9", text: "This must not be lost", failed: "Can't reach the hub."))
    let opened = s.openUnsentIfNothingOpen()   // a mutating call cannot sit inside #expect
    #expect(opened)
    #expect(s.openThreadId == "t9")
    #expect(s.pending.map(\.text) == ["This must not be lost"])
    #expect(s.strip.contains { $0.threadId == "t9" })
    // Something already open is never taken away from the customer.
    var o = ChatState()
    o.open("t1")
    o.queue(PendingSend(threadId: "t9", text: "x"))
    let openedOver = o.openUnsentIfNothingOpen()
    #expect(!openedOver)
    #expect(o.openThreadId == "t1")
}

final class RecordingTransport: ChatTransport, @unchecked Sendable {
    private let lock = NSLock()
    private var _paths: [String] = []
    var paths: [String] { lock.withLock { _paths } }
    func send(_ method: String, _ path: String, json: Data?, timeout: TimeInterval) async throws -> Data {
        lock.withLock { _paths.append("\(method) \(path)") }
        return Data(#"{"thread_id":"t1","transcript":[]}"#.utf8)
    }
    func status(of error: Error) -> Int? { nil }
    func message(for error: Error) -> String { "" }
}

@Suite("Chat tab: a thread read is always paged (the relay refuses an answer over ~1 MiB)")
struct ThreadPagingTests {
    /// MUTATION: send no query when `from` is 0 or nil (the old code) -> the first read asks for the WHOLE thread, red.
    @Test func everyThreadReadSendsPaged() async throws {
        let t = RecordingTransport()
        let api = ChatAPI(t)
        _ = try await api.thread("t1")
        _ = try await api.thread("t1", from: 0)
        _ = try await api.thread("t1", from: 12)
        _ = try await api.thread("t1", from: -3)
        #expect(t.paths == ["GET /v1/chat/threads/t1?paged=1&from=0", "GET /v1/chat/threads/t1?paged=1&from=0",
                            "GET /v1/chat/threads/t1?paged=1&from=12", "GET /v1/chat/threads/t1?paged=1&from=0"])
    }
}

/// A PHOTO DRAWN TWICE IN A SENT MESSAGE, on PrinterPilot and on another app.
@Suite("Chat tab: every photo is drawn once")
struct PhotoOnceTests {
    func dec<T: Decodable>(_ t: T.Type, _ s: String) throws -> T { try ChatCodec.decode(t, Data(s.utf8)) }

    /// The server took the first file from both `file` and `files` and stored it twice (the PrinterPilot hub did).
    /// MUTATION: `attachedFiles = many` (no `once`) -> two files, red.
    @Test func aRepeatedAttachmentIdDecodesAsOneFile() throws {
        let t = try dec(ChatTurn.self, #"{"role":"customer","text":"look","payload":{"attached_file":{"attachment_id":"p1","kind":"image"},"attached_files":[{"attachment_id":"p1","name":"photo.jpg","kind":"image"},{"attachment_id":"p1","name":"photo.jpg","kind":"image"}]}}"#)
        #expect(t.payload?.attachedFiles.map(\.attachmentId) == ["p1"])
        // first kept, order kept, a genuinely different second photo kept
        let two = try dec(ChatTurn.self, #"{"role":"customer","text":"look","payload":{"attached_files":[{"attachment_id":"b","name":"first"},{"attachment_id":"a"},{"attachment_id":"b","name":"again"}]}}"#)
        #expect(two.payload?.attachedFiles.map(\.attachmentId) == ["b", "a"])
        #expect(two.payload?.attachedFiles.first?.name == "first")
        // an assistant's pictures, the same rule
        let reply = try dec(ChatTurn.self, #"{"role":"assistant","text":"here","payload":{"images":[{"attachment_id":"i"},{"attachment_id":"i"}]}}"#)
        #expect(reply.payload?.images.count == 1)
    }

    /// The client still names the first file as `file` too, for a server that knows only `file`.
    @Test func theSendStillCarriesFileForOldServers() async throws {
        final class Body: ChatTransport, @unchecked Sendable {
            var json: [String: Any] = [:]
            func send(_ method: String, _ path: String, json: Data?, timeout: TimeInterval) async throws -> Data {
                if let json { self.json = (try JSONSerialization.jsonObject(with: json) as? [String: Any]) ?? [:] }
                return Data(#"{"job_id":"j","thread_id":"t","state":"running"}"#.utf8)
            }
            func status(of error: Error) -> Int? { nil }
            func message(for error: Error) -> String { "" }
        }
        let b = Body()
        try await ChatAPI(b).send("t", message: "hi", clientId: "c", attachmentIds: ["p1", "p2"])
        #expect((b.json["file"] as? [String: Any])?["attachment_id"] as? String == "p1")
        #expect((b.json["files"] as? [[String: Any]])?.compactMap { $0["attachment_id"] as? String } == ["p1", "p2"])
    }

    private func photoTurn(_ ids: [String], text: String = "Here's a photo.") -> ChatTurn {
        ChatTurn(role: "customer", text: text, payload: ChatTurnPayload(attachedFiles: ids.map {
            ChatAttachedFile(attachmentId: $0, name: "photo.jpg", kind: "image") }))
    }

    /// Another app stores the photo ONCE, yet it showed twice: the unsent block (the phone's copy of the photo) was
    /// still up when the tab's poll brought the same message back as a turn. MUTATION: drop the `dropDelivered()` call
    /// in `apply(thread:)` -> the pending message stays beside its delivered turn, red.
    @Test func aPendingMessageTheServerAlreadyHoldsIsNotDrawnAgain() {
        var s = ChatState(); s.open("t")
        s.apply(thread: ChatThreadDetail(threadId: "t", transcript: [ChatTurn(role: "assistant", text: "Hello")]))
        let photo = PendingAttachment(localId: "L1", name: "photo.jpg", data: Data([1]),
                                      uploaded: ChatAttachedFile(attachmentId: "p1", name: "photo.jpg", kind: "image"))
        s.queue(PendingSend(clientId: "c1", text: "Here's a photo.", attachments: [photo]))
        #expect(s.pending.count == 1)
        // the poll brings it back before `send` has answered
        s.apply(thread: ChatThreadDetail(threadId: "t", status: "running", from: 1, transcript: [photoTurn(["p1"])]))
        #expect(s.pending.isEmpty, "the photo is on screen twice: once delivered, once 'Sending…'")
        #expect(s.turns.count == 2)
    }

    /// "Not sent" after a lost answer, or restored after the app closed mid-send: the same rule clears it once the thread
    /// shows it arrived. A file not uploaded yet, or a turn missing one of its files, is NOT this message.
    @Test func onlyTheSameMessageClearsAPendingOne() {
        var s = ChatState(); s.open("t")
        let done = { (id: String) in PendingAttachment(localId: "L\(id)", name: "p.jpg", data: Data([1]),
                                                       uploaded: ChatAttachedFile(attachmentId: id, name: "p.jpg", kind: "image")) }
        s.queue(PendingSend(clientId: "two", text: "two photos", failed: "Not sent", attachments: [done("a"), done("b")]))
        s.queue(PendingSend(clientId: "raw", text: "Here's a photo.", attachments: [PendingAttachment(localId: "L9", name: "p.jpg", data: Data([1]))]))
        s.apply(thread: ChatThreadDetail(threadId: "t", transcript: [photoTurn(["a"], text: "two photos"), photoTurn(["z"])]))
        #expect(Set(s.pending.map(\.clientId)) == ["two", "raw"], "a turn with only one of its two photos, or another photo, is not it")
        s.apply(thread: ChatThreadDetail(threadId: "t", from: 2, transcript: [photoTurn(["a", "b"], text: "two photos")]))
        #expect(s.pending.map(\.clientId) == ["raw"])
    }

    // MARK: never lose a message (independent review: words-only matching lost three ways)

    /// Review case 1: "ok" sent twice. The first "ok" is delivered (its send returned); the second is still pending when
    /// the first one's turn arrives. MUTATION: match words-only messages on their text -> the second "ok" is dropped, and
    /// when its own send then fails it is gone for good. Red.
    @Test func aSecondOkIsNotDroppedByTheFirstOnesTurn() {
        var s = ChatState(); s.open("t")
        s.apply(thread: ChatThreadDetail(threadId: "t", transcript: [ChatTurn(role: "assistant", text: "Shall I?")]))
        s.queue(PendingSend(clientId: "ok2", text: "ok"))
        s.apply(thread: ChatThreadDetail(threadId: "t", from: 1, transcript: [ChatTurn(role: "customer", text: "ok")]))
        #expect(s.pending.map(\.clientId) == ["ok2"])
        s.markFailed("ok2", "Not sent")
        #expect(s.pendingSend("ok2")?.failed == "Not sent", "still there, with Retry")
    }

    /// Review case 2: two "ok"s queued back to back; ONE turn arrives. Neither may go on that turn's say-so.
    @Test func oneTurnNeverClearsTwoQueuedOks() {
        var s = ChatState(); s.open("t")
        s.queue(PendingSend(clientId: "a", text: "ok"))
        s.queue(PendingSend(clientId: "b", text: "ok"))
        s.apply(thread: ChatThreadDetail(threadId: "t", transcript: [ChatTurn(role: "customer", text: "ok")]))
        #expect(s.pending.map(\.clientId) == ["a", "b"])
    }

    /// Review case 3: typed while the tab was still loading (no turns held yet), then the history arrives holding an
    /// old "ok". MUTATION: words matching with the queue-time turn count (0 here) -> the new "ok" is swallowed. Red.
    @Test func aMessageTypedWhileLoadingIsNotMatchedByOldHistory() {
        var s = ChatState(); s.open("t")
        s.queue(PendingSend(clientId: "new", text: "ok"))
        s.apply(thread: ChatThreadDetail(threadId: "t", transcript: [
            ChatTurn(role: "customer", text: "ok"), ChatTurn(role: "assistant", text: "Done.")]))
        #expect(s.pending.map(\.clientId) == ["new"])
    }

    /// One turn, one message: two pending photo messages that (by a retry or a bug) name the same upload id are cleared
    /// by ONE turn only once. MUTATION: drop the `spent` set -> both go, red.
    @Test func oneTurnClearsAtMostOnePendingMessage() {
        var s = ChatState(); s.open("t")
        let up = PendingAttachment(localId: "L", name: "p.jpg", data: Data([1]),
                                   uploaded: ChatAttachedFile(attachmentId: "p1", name: "p.jpg", kind: "image"))
        s.queue(PendingSend(clientId: "x", text: "look", attachments: [up]))
        s.queue(PendingSend(clientId: "y", text: "look", attachments: [up]))
        s.apply(thread: ChatThreadDetail(threadId: "t", transcript: [photoTurn(["p1"], text: "look")]))
        #expect(s.pending.map(\.clientId) == ["y"])
        s.apply(thread: ChatThreadDetail(threadId: "t", transcript: [photoTurn(["p1"], text: "look"), photoTurn(["p1"], text: "look")]))
        #expect(s.pending.isEmpty)
    }
}

/// WHEN THE CONVERSATION MAY MOVE ITSELF. The rule as a pure function; the hosted proof is
/// `ClaudeTabUITests.TranscriptScrollHostedTests` (iOS simulator).
@Suite("Chat tab: the transcript only moves for a reader at the bottom")
struct TranscriptScrollTests {
    /// MUTATION: leave `topInset` out (the old sum) -> a reader at the newest line under a 62 pt status bar reads 62 pt up.
    @Test func distanceCountsTheTopInset() {
        // measured on the simulator: content 2898, offset 2257.33, pane 640 of which 62 is the top inset
        let d = TranscriptScroll.distanceFromBottom(contentHeight: 2898, offsetY: 2257.33, containerHeight: 578, topInset: 62, bottomInset: 0)
        #expect(abs(d - 0.67) < 0.01)
        #expect(TranscriptScroll.distanceFromBottom(contentHeight: 1000, offsetY: 300, containerHeight: 600, topInset: 0, bottomInset: 0) == 100)
    }

    @Test func theButtonHasOwlkasHysteresis() {
        #expect(!TranscriptScroll.scrolledUp(distance: 96, wasScrolledUp: false))
        #expect(TranscriptScroll.scrolledUp(distance: 97, wasScrolledUp: false))
        #expect(TranscriptScroll.scrolledUp(distance: 25, wasScrolledUp: true))
        #expect(!TranscriptScroll.scrolledUp(distance: 24, wasScrolledUp: true))
    }

    /// MUTATION: `.resized` -> `.jump` whatever the distance (the old per-change `scrollTo`) -> red.
    @Test func contentGrowingMovesOnlyAReaderWhoWasAtTheBottom() {
        func move(_ d: Double, scrolling: Bool = false) -> TranscriptScroll.Move {
            TranscriptScroll.move(.resized(distanceBefore: d, distanceNow: d + 40), readerHasScrolled: true, userScrolling: scrolling)
        }
        #expect(move(0) == .jump)
        #expect(move(24) == .jump)
        #expect(move(25) == .stay, "a few lines up is reading, not following")
        #expect(move(60) == .stay, "under the button's 96 pt, still left alone")
        #expect(move(400) == .stay)
        #expect(move(0, scrolling: true) == .stay, "never fight his finger")
    }

    /// MUTATION: drop the `distanceNow <= atEndSlack` stay -> red. A jump to where he already is was written to the scroll
    /// position from inside the geometry callback, re-measured the lazy rows, and fed the next resize: opening a settled
    /// hand-over card froze the app for good (UX sweep).
    @Test func aResizeThatLeftHimAtTheEndDoesNotJump() {
        func move(before: Double, now: Double) -> TranscriptScroll.Move {
            TranscriptScroll.move(.resized(distanceBefore: before, distanceNow: now), readerHasScrolled: false, userScrolling: false)
        }
        #expect(move(before: 0, now: 0) == .stay, "the bottom anchor already kept him there")
        #expect(move(before: 0.5, now: 0.67) == .stay, "a fraction of a point from re-measuring is not growth")
        #expect(move(before: 0, now: 320) == .jump, "the card opened below him: follow it")
        #expect(move(before: 0, now: 20) == .jump, "one more line of a reply still follows")
    }

    @Test func hisOwnActsGoToTheBottomAndTheSettleStopsWhenHeReads() {
        for e: TranscriptScroll.Event in [.opened, .sent, .skipToBottom] {
            #expect(TranscriptScroll.move(e, readerHasScrolled: true, userScrolling: false) == .jump)
        }
        #expect(TranscriptScroll.move(.landed, readerHasScrolled: false, userScrolling: false) == .jump)
        #expect(TranscriptScroll.move(.settle, readerHasScrolled: false, userScrolling: false) == .jump)
        #expect(TranscriptScroll.move(.settle, readerHasScrolled: true, userScrolling: false) == .stay)
        #expect(TranscriptScroll.move(.settle, readerHasScrolled: false, userScrolling: true) == .stay)
    }
}
