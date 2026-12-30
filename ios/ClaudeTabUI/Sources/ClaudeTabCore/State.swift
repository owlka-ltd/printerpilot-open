import Foundation

// MARK: unsent messages

/// A message typed but not yet confirmed by the server. Kept per tab until the server has it or the person removes it:
/// leaving the tab, or the Chat screen, never throws one away.
public struct PendingSend: Codable, Hashable, Sendable, Identifiable {
    public var clientId: String
    public var threadId: String
    public var text: String
    public var failed: String?
    /// Photos or files waiting to go with this message. Kept (bytes and, once uploaded, the server's id) until the send works.
    public var attachments: [PendingAttachment]
    /// Epoch seconds when the server answered 202 ("accepted"), else nil. ACCEPTED IS NOT SAVED (a 202, then the server
    /// failed to save the conversation, and the message was gone from the phone and from the transcript). An accepted message
    /// stays here, drawn as sent, until a loaded transcript holds a customer turn with its `client_id`.
    public var acceptedAt: Double?
    /// The job the 202 named, so "that job is over and the transcript still lacks the message" can be told.
    public var jobId: String?
    public var id: String { clientId }
    /// Accepted by the server and not yet seen in the saved transcript.
    public var isAwaitingConfirmation: Bool { acceptedAt != nil && failed == nil }
    public init(clientId: String = UUID().uuidString, threadId: String = "", text: String, failed: String? = nil,
                attachments: [PendingAttachment] = [], acceptedAt: Double? = nil, jobId: String? = nil) {
        self.clientId = clientId; self.threadId = threadId; self.text = text; self.failed = failed; self.attachments = attachments
        self.acceptedAt = acceptedAt; self.jobId = jobId
    }
}

// MARK: the transcript, as rows

/// What the transcript draws. Tool turns are NOT rows (no raw tool output in the transcript): they are the status block's tap-to-open
/// details. Mirrors the reference app's SummaryTranscriptView, which shows YOU / CLAUDE blocks only.
public enum ChatRow: Hashable, Sendable, Identifiable {
    case you(index: Int, turn: ChatTurn)
    case claude(index: Int, turn: ChatTurn)
    /// A turn kind the package does not draw itself (PrinterPilot's `proposal` tool turns): handed to the app's row hook.
    case custom(index: Int, turn: ChatTurn)

    public var id: Int {
        switch self { case .you(let i, _), .claude(let i, _), .custom(let i, _): i }
    }

    /// `customKinds`: payload kinds the app draws itself, whatever the role.
    public static func rows(_ turns: [ChatTurn], customKinds: Set<String> = []) -> [ChatRow] {
        var out: [ChatRow] = []
        for (i, t) in turns.enumerated() {
            if let k = t.payload?.kind, customKinds.contains(k) { out.append(.custom(index: i, turn: t)); continue }
            if t.isTool { continue }
            if t.isCustomer { out.append(.you(index: i, turn: t)) }
            else if !t.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !(t.payload?.shown.isEmpty ?? true) {
                out.append(.claude(index: i, turn: t))
            }
        }
        return out
    }

    /// The tool steps since the person's last message: what "what it did" opens to.
    public static func latestSteps(_ turns: [ChatTurn]) -> [ChatTurn] {
        var out: [ChatTurn] = []
        for t in turns.reversed() {
            if t.isCustomer { break }
            if t.isTool { out.append(t) }
        }
        return out.reversed()
    }
}

// MARK: always one tab

/// Where the Chat screen opens, and what it does when the open tab goes away. ALWAYS one tab open: the most recent, or a
/// new one when there are none. Never a bare list, never nothing.
public enum ChatLanding: Equatable, Sendable {
    case open(String)
    case create

    public static func choose(_ threads: [ChatThreadSummary]) -> ChatLanding {
        guard let t = threads.max(by: { $0.updated < $1.updated }) else { return .create }
        return .open(t.threadId)
    }

    /// After closing `closed`: the neighbour to its left in tab order, else the one to its right, else a new tab.
    public static func afterClosing(_ closed: String, in order: [String]) -> ChatLanding {
        guard let i = order.firstIndex(of: closed) else { return order.first.map { .open($0) } ?? .create }
        let rest = order.filter { $0 != closed }
        if rest.isEmpty { return .create }
        return .open(rest[max(0, min(i - 1, rest.count - 1))])
    }
}

// MARK: the reducer

/// Everything the Chat screen shows, as one value with pure updates, so the merging rules are tested rather than eyeballed.
public struct ChatState: Sendable {
    public var threads: [ChatThreadSummary] = []
    public var killSwitch = false

    // the open conversation
    public var openThreadId: String?
    public var title = ""
    public var status = "idle"
    public var turns: [ChatTurn] = []
    public var jobId: String?
    public var job: ChatJob?
    /// The open tab's activity as the thread last reported it (the job's own copy wins while a job runs).
    public var threadActivity: ChatActivity?
    /// Every unconfirmed send, across all tabs. `pending` is the open tab's.
    public var allPending: [PendingSend] = []
    /// Client ids `apply(thread:)` just marked "Didn't arrive" (the store drains this to start its auto-retry).
    public var newlyUnconfirmed: [String] = []
    /// Jobs the server said it no longer has (404).
    var goneJobs: Set<String> = []
    /// How long an accepted message may stay unconfirmed before a fresh transcript that lacks it fails it.
    public static let confirmWindow: TimeInterval = 120
    /// A job-ended verdict is not trusted until the 202 is this old.
    public static let confirmGrace: TimeInterval = 10
    public static let didNotArrive = "Didn't arrive. Tap Retry."
    public var pending: [PendingSend] { allPending.filter { $0.threadId == (openThreadId ?? "\u{0}") } }

    public init() {}

    // MARK: the list (the tab strip)

    public mutating func apply(threads r: ChatThreadsResponse) {
        threads = r.threads.sorted { $0.updated > $1.updated }
        killSwitch = r.killSwitch
        if let id = openThreadId, let t = threads.first(where: { $0.threadId == id }) {
            // The list knows a job the open thread has not heard of yet (a follow-up from the other phone).
            if t.status == "running", let j = t.jobId, jobId != j { jobId = j }
            if !t.title.isEmpty { title = t.title }
            // ITS HAND-OVER CARDS MOVE WHILE IT IS IDLE. An idle open conversation is not polled (`shouldPoll`), so a card on
            // screen stayed at "Sent" when Owlka picked the request up, worked on it and finished it, until the tab was
            // reopened. The list (every 5 s) carries the same activity the conversation's own read does (claude_tab
            // `activity_for`); a running reply's own activity still comes first (`activity`).
            if let a = t.activity { threadActivity = a }
        }
    }

    /// The tab strip, left to right: OLDEST FIRST by when the tab was made, as the reference app numbers its tabs 1, 2,
    /// 3... and a new tab appears on the right. Creation time never changes, so a busy tab never jumps along the strip.
    public var strip: [ChatThreadSummary] {
        threads.sorted { ($0.created ?? $0.updated, $0.threadId) < ($1.created ?? $1.updated, $1.threadId) }
    }

    public mutating func insertNew(_ t: ChatThreadSummary) {
        threads.removeAll { $0.threadId == t.threadId }
        threads.insert(t, at: 0)
    }

    public mutating func remove(_ id: String) { threads.removeAll { $0.threadId == id } }

    public mutating func rename(_ id: String, to title: String) {
        if let i = threads.firstIndex(where: { $0.threadId == id }) { threads[i].title = title }
        if openThreadId == id { self.title = title }
    }

    /// A tab's dot, with the open tab's live facts taken into account.
    public func dot(for t: ChatThreadSummary) -> ChatDot {
        if t.threadId == openThreadId {
            if status == "needs_answer" { return .waiting }
            if isBusy || (activity?.hasBackgroundWork ?? false) { return .working }
        }
        return ChatDot.of(status: t.status, session: t.session, activity: t.activity)
    }

    // MARK: the open conversation

    public mutating func open(_ id: String, title: String = "") {
        guard openThreadId != id else { return }
        openThreadId = id; self.title = title; status = "idle"; turns = []; jobId = nil; job = nil
        threadActivity = threads.first { $0.threadId == id }?.activity
    }

    public mutating func close() { openThreadId = nil; turns = []; job = nil; jobId = nil; threadActivity = nil }

    /// NEVER HIDE AN UNSENT MESSAGE BEHIND THE HUB. With nothing open, open the conversation of the newest message this phone
    /// still holds unsent, from the phone's own copy, before (and whether or not) the hub answers. Found by the UX sweep: a
    /// message marked Not sent, the app closed and opened while the Mac was asleep, and the Chat tab showed only "Opening
    /// your conversation…" then "Could not open a tab". The message was safe on disk but nowhere on screen, with no Retry,
    /// until the hub came back (user.chat.never-lose-message). The tab it gets until the hub's list arrives is named after
    /// the message. Returns whether it opened one.
    @discardableResult
    public mutating func openUnsentIfNothingOpen() -> Bool {
        guard openThreadId == nil, let p = allPending.last, !p.threadId.isEmpty else { return false }
        if !threads.contains(where: { $0.threadId == p.threadId }) {
            threads.append(ChatThreadSummary(threadId: p.threadId, title: String(p.text.prefix(40))))
        }
        open(p.threadId, title: threads.first { $0.threadId == p.threadId }?.title ?? "")
        return true
    }

    /// Returns false when the new turns do not join the ones held (a gap): the caller then reloads the whole thread.
    @discardableResult
    public mutating func apply(thread d: ChatThreadDetail, now: Double = Date().timeIntervalSince1970) -> Bool {
        guard d.threadId == openThreadId else { return true }
        if !d.title.isEmpty { title = d.title }
        status = d.status
        if let a = d.activity { threadActivity = a }
        let start = d.from ?? 0
        var ok = true
        if start <= 0 { turns = d.transcript }
        else if start <= turns.count { turns = Array(turns.prefix(start)) + d.transcript }
        else { ok = false }
        if let j = d.jobId { jobId = j } else if d.status != "running" { jobId = nil }
        if d.status != "running", let job, !job.isActive, job.state != "needs_answer" { self.job = nil }
        if ok { dropDelivered(); dropConfirmed(); failUnconfirmed(now: now) }
        if ok, let i = threads.firstIndex(where: { $0.threadId == d.threadId }) {
            threads[i].status = d.status
            if !d.title.isEmpty { threads[i].title = d.title }
            if let a = d.activity { threads[i].activity = a }
        }
        return ok
    }

    public mutating func apply(job j: ChatJob) {
        guard !j.threadId.isEmpty, j.threadId == openThreadId else { return }
        job = j
        if let a = j.activity { threadActivity = a }
        if j.isOver { jobId = nil }
    }

    /// The job id is gone on the server (it restarted): forget it and let the next thread load say if a new one runs.
    public mutating func jobGone() {
        if let j = jobId ?? job?.jobId { goneJobs.insert(j) }
        job = nil; jobId = nil
    }

    /// Where the next incremental load starts.
    public var nextTurnIndex: Int { turns.count }

    public var isBusy: Bool { status == "running" || (job?.isActive ?? false) }
    /// Poll while a job id is known and it has not finished, or the thread says it is running, or background agents run
    /// (their count changes, and their finishing can start a turn by itself).
    public var shouldPoll: Bool {
        guard openThreadId != nil else { return false }
        if activity?.hasBackgroundWork ?? false { return true }
        return (jobId != nil || isBusy) && !(job?.isOver ?? false) && job?.state != "needs_answer"
    }

    /// The facts for the status block: the running job's, else the thread's.
    public var activity: ChatActivity? { job?.activity ?? threadActivity }

    /// The latest assistant turn's time, for "Replied 4m ago" when the server sends no `last_reply_at`.
    public var lastReplyAt: Double? {
        turns.last { $0.role == "assistant" && $0.at > 0 }?.at
    }
    public var lastSentAt: Double? { turns.last { $0.isCustomer && $0.at > 0 }?.at }

    // MARK: sending

    /// Queued for the open tab unless the send names its own.
    public mutating func queue(_ p: PendingSend) {
        var p = p
        if p.threadId.isEmpty { p.threadId = openThreadId ?? "" }
        allPending.removeAll { $0.clientId == p.clientId }
        allPending.append(p)
    }
    /// Removes the message for good: he removed it, its tab was closed, or the saved transcript has it (`dropConfirmed`).
    /// NOT for a 202: that is `markAccepted`.
    public mutating func markSent(_ clientId: String) { allPending.removeAll { $0.clientId == clientId } }
    /// The server answered 202. The message stays, drawn as sent, until the transcript holds it (`dropConfirmed`).
    public mutating func markAccepted(_ clientId: String, jobId: String?, at now: Double = Date().timeIntervalSince1970) {
        guard let i = allPending.firstIndex(where: { $0.clientId == clientId }) else { return }
        allPending[i].failed = nil
        allPending[i].acceptedAt = now
        allPending[i].jobId = (jobId?.isEmpty ?? true) ? nil : jobId
    }
    public mutating func markFailed(_ clientId: String, _ why: String) {
        if let i = allPending.firstIndex(where: { $0.clientId == clientId }) { allPending[i].failed = why; allPending[i].acceptedAt = nil; allPending[i].jobId = nil }
    }
    /// The server has this file whole: a Retry names it and does not upload it again.
    public mutating func markUploaded(_ clientId: String, attachment localId: String, _ ref: ChatAttachmentRef) {
        guard let i = allPending.firstIndex(where: { $0.clientId == clientId }),
              let j = allPending[i].attachments.firstIndex(where: { $0.localId == localId }) else { return }
        allPending[i].attachments[j].uploaded = ref
    }
    /// The server no longer has the uploaded files (it restarted, or the tab's folder was swept): the next Retry uploads the
    /// bytes again instead of naming files that are gone. The files themselves are kept.
    public mutating func forgetUploads(_ clientId: String) {
        guard let i = allPending.firstIndex(where: { $0.clientId == clientId }) else { return }
        for j in allPending[i].attachments.indices { allPending[i].attachments[j].uploaded = nil }
    }
    /// "Send without the files": the words go, the files that could not be sent are dropped (the person chose this).
    public mutating func dropAttachments(_ clientId: String) {
        if let i = allPending.firstIndex(where: { $0.clientId == clientId }) { allPending[i].attachments = [] }
    }
    public mutating func markRetrying(_ clientId: String) {
        if let i = allPending.firstIndex(where: { $0.clientId == clientId }) { allPending[i].failed = nil; allPending[i].acceptedAt = nil; allPending[i].jobId = nil }
    }
    public func pendingSend(_ clientId: String) -> PendingSend? { allPending.first { $0.clientId == clientId } }

    /// NEVER DRAWN TWICE (a photo shown twice in a sent message, on another app too, whose server stores it once). The unsent block
    /// (his words and his photo, from the phone's own copy) is only taken away when `send` returns. Until then, and for good if that
    /// answer is lost (a timeout after the server took it, the app closed mid-send), the tab's poll can already have brought back the
    /// SAME message as a turn, so it was on screen twice: once delivered, once "Sending…" or "Not sent", each with the photo.
    ///
    /// ONLY A MESSAGE WITH FILES, MATCHED ON THEIR UPLOAD IDS, IS EVER DROPPED HERE. An upload id is issued once, for one
    /// file in one message, so a customer turn carrying every one of them can only be that message. Words alone prove
    /// nothing ("ok" twice, two "ok"s queued back to back, a message typed while the tab was still loading its history), and
    /// dropping an unsent message on a guess LOSES it if its own send then fails (independent review). So a
    /// words-only message is never dropped here: it goes only when its own `send` returns (`markSent`) or he removes it.
    ///
    /// ONE TURN, ONE MESSAGE: a turn that has been matched is spent, so it can never clear a second pending message.
    @discardableResult
    public mutating func dropDelivered() -> Bool {
        guard let open = openThreadId else { return false }
        var spent = Set<Int>()
        var kept: [PendingSend] = []
        for p in allPending {
            if p.threadId == open, let i = deliveredTurn(p, excluding: spent) { spent.insert(i); continue }
            kept.append(p)
        }
        guard kept.count != allPending.count else { return false }
        allPending = kept
        return true
    }

    /// THE REAL "SENT": the open tab's saved transcript holds a customer turn carrying the message's `client_id`. Any unsent
    /// entry matching is dropped (a late save of a message shown as "Not sent" included).
    ///
    /// ONLY A TURN CARRYING THE CLIENT ID CONFIRMS. There is no "this engine does not echo client_id" fallback: both servers
    /// that use this package have stored it on customer turns and a thread whose OLD turns lack one would make such a
    /// fallback drop a message that got a 202 and was never saved (the incident again). A message nothing confirms fails
    /// visibly instead (`failUnconfirmed`).
    @discardableResult
    public mutating func dropConfirmed() -> Bool {
        guard let open = openThreadId else { return false }
        let seen = Set(turns.filter(\.isCustomer).compactMap { $0.payload?.clientId }.filter { !$0.isEmpty })
        let before = allPending.count
        allPending.removeAll { $0.threadId == open && seen.contains($0.clientId) }
        return allPending.count != before
    }

    /// Called only on a fresh transcript that does not hold the message: an accepted message whose job is over (done, failed
    /// or gone) or that has waited `confirmWindow` seconds becomes "Didn't arrive" with Retry (same client id, so safe).
    @discardableResult
    public mutating func failUnconfirmed(now: Double = Date().timeIntervalSince1970) -> Bool {
        guard let open = openThreadId else { return false }
        var any = false
        for i in allPending.indices where allPending[i].threadId == open && allPending[i].isAwaitingConfirmation {
            let p = allPending[i]
            // `apply(thread:)` has already cleared `jobId` when the thread is no longer running, so "no job running" is the end.
            // Only once the 202 is `confirmGrace` old: a read already in flight before the 202, or a thread that still shows
            // not-running, must not raise a false "Didn't arrive".
            let age = now - (p.acceptedAt ?? now)
            let running = jobId != nil && !(job?.isOver ?? false)
            let jobEnded = age >= Self.confirmGrace && (p.jobId.map { goneJobs.contains($0) || !running } ?? false)
            guard jobEnded || age >= Self.confirmWindow else { continue }
            allPending[i].failed = Self.didNotArrive
            allPending[i].acceptedAt = nil
            newlyUnconfirmed.append(p.clientId)
            any = true
        }
        return any
    }

    /// The index of the customer turn that IS this pending message, or nil. Never for a words-only message, never before
    /// every file has its upload id, and never a turn in `spent`.
    func deliveredTurn(_ p: PendingSend, excluding spent: Set<Int>) -> Int? {
        guard !p.attachments.isEmpty else { return nil }
        let ids = p.attachments.compactMap { $0.uploaded?.attachmentId }.filter { !$0.isEmpty }
        guard ids.count == p.attachments.count else { return nil }
        let want = Set(ids)
        return turns.indices.first { i in
            !spent.contains(i) && turns[i].isCustomer
                && want.isSubset(of: Set((turns[i].payload?.attachedFiles ?? []).map(\.attachmentId)))
        }
    }

    // MARK: Owlka notes

    /// The newest "owlka" note with a Retry to offer: the last such note in the conversation, and only while no customer
    /// message came after it (so a Retry already used, or a later message, takes the button away). nil when there is none.
    public var retryableOwlkaNote: Int? {
        guard let i = turns.lastIndex(where: { $0.payload?.kind == "owlka" }) else { return nil }
        if turns[(i + 1)...].contains(where: \.isCustomer) { return nil }
        guard pending.isEmpty else { return nil }
        let t = turns[i]
        guard t.payload?.owlkaEvent == "approved_not_run",
              !(t.payload?.retryText ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
        return i
    }
}
