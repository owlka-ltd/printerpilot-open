import Foundation

// claude_tab's wire contract (GET/POST /v1/chat/...). Every optional field may be missing and a missing required field gets a
// harmless default: a server one version ahead or behind must never blank the tab. Moved here from another app's SampleAppCore
// (Chat.swift, builds 7-8) so the apps that share it decode the same bytes the same way.

extension KeyedDecodingContainer {
    func lenient<T: Decodable>(_ k: Key, _ d: T) -> T { (try? decodeIfPresent(T.self, forKey: k)) ?? d }
    func opt<T: Decodable>(_ k: Key) -> T? { (try? decodeIfPresent(T.self, forKey: k)) ?? nil }
}

/// A JSON scalar of any kind, read as text ("money": true / "£12" / 12 all arrive as something).
public struct FlexScalar: Decodable, Hashable, Sendable {
    public var text: String
    public init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if let b = try? c.decode(Bool.self) { text = b ? "true" : "false" }
        else if let i = try? c.decode(Int.self) { text = String(i) }
        else if let d = try? c.decode(Double.self) { text = String(d) }
        else if let s = try? c.decode(String.self) { text = s }
        else { text = "" }
    }
}

public enum ChatCodec {
    public static let decoder: JSONDecoder = {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }()
    public static func decode<T: Decodable>(_ t: T.Type, _ data: Data) throws -> T { try decoder.decode(t, from: data) }
}

enum ChatTime {
    /// Epoch seconds, or an ISO string, or nothing.
    static func read<K: CodingKey>(_ c: KeyedDecodingContainer<K>, _ k: K) -> Double {
        if let d = try? c.decodeIfPresent(Double.self, forKey: k) { return d }
        if let s = try? c.decodeIfPresent(String.self, forKey: k) {
            if let d = Double(s) { return d }
            if let date = ISO8601DateFormatter().date(from: s) { return date.timeIntervalSince1970 }
        }
        return 0
    }
    static func readOpt<K: CodingKey>(_ c: KeyedDecodingContainer<K>, _ k: K) -> Double? {
        let v = read(c, k)
        return v > 0 ? v : nil
    }
}

// MARK: activity (the status block's facts)

/// One sub-agent still working in a tab: the reference app's `agents_detail` row.
public struct ChatAgentDetail: Decodable, Hashable, Sendable {
    public var description: String
    public var model: String?
    public var startedAt: Double?
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        description = c.lenient(.description, ""); model = c.opt(.model); startedAt = ChatTime.readOpt(c, .startedAt)
    }
    enum CodingKeys: String, CodingKey { case description, model, startedAt }
    public init(description: String, model: String? = nil, startedAt: Double? = nil) {
        self.description = description; self.model = model; self.startedAt = startedAt
    }
}

/// One step waiting for the user in Owlka (`activity.owlka_waiting`). `delivered == false`: Owlka has not taken it yet and the
/// server will retry. The card itself is in Owlka; the line offers "Open in Owlka" (`OwlkaWaitingLine`).
public struct ChatOwlkaWaiting: Decodable, Hashable, Sendable {
    public var id: String
    public var title: String
    public var delivered: Bool
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = c.lenient(.id, ""); title = c.lenient(.title, ""); delivered = c.lenient(.delivered, true)
    }
    enum CodingKeys: String, CodingKey { case id, title, delivered }
    public init(id: String, title: String, delivered: Bool = true) { self.id = id; self.title = title; self.delivered = delivered }

    /// The one line the open tab shows, or nil when nothing is waiting.
    public static func line(_ items: [ChatOwlkaWaiting]?) -> String? {
        guard let items, !items.isEmpty else { return nil }
        if items.count == 1 {
            let i = items[0]
            return i.delivered ? "Waiting for the owner in Owlka: \(i.title)" : "Not sent to Owlka yet, will retry: \(i.title)"
        }
        let unsent = items.filter { !$0.delivered }.count
        return "Waiting for the owner in Owlka (\(items.count) steps)" + (unsent > 0 ? " · \(unsent) not sent yet" : "")
    }
}

/// A REQUEST HANDED TO OWLKA, AS A JOB CARD (`activity.owlka_jobs`, PrinterPilot redesign):
/// the request in his words, five stages each with its time, one line for the current stage, Open in Owlka, and Send again when
/// it stalled or failed. The card is status only; the approval itself happens in Owlka. Additive: a server without it sends
/// nothing and no card is drawn.
public struct ChatOwlkaJob: Decodable, Hashable, Sendable, Identifiable {
    public enum Stage: String, CaseIterable, Sendable {
        case sent, pickedUp = "picked_up", working, waitingForYou = "waiting_for_you", done

        public var title: String {
            switch self {
            case .sent: return "Sent"
            case .pickedUp: return "Picked up"
            case .working: return "Working"
            case .waitingForYou: return "Waiting for you"
            case .done: return "Done"
            }
        }
    }

    public var id: String
    public var title: String
    public var stage: Stage
    /// When each stage was reached, epoch seconds. A stage not reached yet is absent.
    public var stageAt: [Stage: Double]
    public var stalled: Bool
    public var failed: String?
    public var line: String
    /// "Send again" is offered (it asks about the SAME request, never a second job).
    public var resend: Bool
    public var taskId: String?

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = c.lenient(.id, ""); title = c.lenient(.title, "")
        stage = Stage(rawValue: c.lenient(.stage, "sent")) ?? .sent
        // `stage_at`'s keys are the stages' own wire words; the snake-case decoder leaves dictionary keys alone.
        let raw: [String: Double] = c.lenient(.stageAt, [:])
        var at: [Stage: Double] = [:]
        for (k, v) in raw { if let s = Stage(rawValue: k) { at[s] = v } }
        stageAt = at
        stalled = c.lenient(.stalled, false)
        failed = c.opt(.failed)
        line = c.lenient(.line, "")
        resend = c.lenient(.resend, false)
        taskId = c.opt(.taskId)
    }
    enum CodingKeys: String, CodingKey { case id, title, stage, stageAt, stalled, failed, line, resend, taskId }

    public init(id: String, title: String, stage: Stage, stageAt: [Stage: Double] = [:], stalled: Bool = false, failed: String? = nil,
                line: String = "", resend: Bool = false, taskId: String? = nil) {
        self.id = id; self.title = title; self.stage = stage; self.stageAt = stageAt; self.stalled = stalled
        self.failed = failed; self.line = line; self.resend = resend; self.taskId = taskId
    }

    /// Nothing more is going to happen on this card without the owner asking: it is done, it failed, or it never got picked
    /// up. A settled card is drawn as ONE line (tap to open it), so an old hand-off cannot fill the whole chat (a 9-day-old
    /// card did, and there was "no way out" of the tab).
    public var isSettled: Bool { stage == .done || failed != nil || stalled }

    /// The one word the collapsed line ends with.
    public var settledWord: String {
        if stage == .done { return "Done" }
        if failed != nil { return "Did not go through" }
        return "Not picked up"
    }

    /// Each stage as the card draws it: done (a tick and its time), current (how long it has been there), or still to come.
    public enum StepState: Equatable, Sendable { case done(String), current(String), toCome }

    /// The five steps in order. A done stage shows its clock time ("13:22"), except Working, which shows how long it took
    /// ("41 min"); the current stage shows how long so far ("6 min so far"). "Done" is never "current": done is done.
    public func steps(now: Double, clock: (Double) -> String) -> [(Stage, StepState)] {
        let all = Stage.allCases
        let currentIndex = all.firstIndex(of: stage) ?? 0
        return all.enumerated().map { i, s in
            if i < currentIndex || (s == .done && stage == .done) {
                if s == .working, let start = stageAt[.working], let next = all[(i + 1)...].compactMap({ stageAt[$0] }).first {
                    return (s, .done(Self.minutes(next - start)))
                }
                return (s, .done(stageAt[s].map(clock) ?? ""))
            }
            if i == currentIndex {
                let since = stageAt[s].map { Self.minutes(max(0, now - $0)) + " so far" } ?? ""
                return (s, .current(since))
            }
            return (s, .toCome)
        }
    }

    static func minutes(_ s: Double) -> String {
        let m = Int((s / 60).rounded())
        if m < 1 { return "under a min" }
        if m < 60 { return "\(m) min" }
        return "\(m / 60) h \(m % 60) min"
    }

    /// "1 request waiting for you" for the status line, or nil when none waits.
    public static func waitingLine(_ jobs: [ChatOwlkaJob]?) -> String? {
        let n = (jobs ?? []).filter { $0.stage == .waitingForYou }.count
        guard n > 0 else { return nil }
        return n == 1 ? "1 request waiting for you" : "\(n) requests waiting for you"
    }
}

/// What the status block under the latest turn says, as claude_tab reports it on a thread and on a job. Every field is
/// optional: ABSENT means "this server cannot say", and the block then says nothing about it, never zero.
public struct ChatActivity: Decodable, Hashable, Sendable {
    public var working: Bool?
    public var turnStartedAt: Double?
    public var lastReplyAt: Double?
    public var lastSentAt: Double?
    public var tasks: Int?
    public var agents: Int?
    public var agentsDetail: [ChatAgentDetail]?
    public var model: String?
    /// Steps waiting for the user in Owlka. Absent or empty: nothing is.
    public var owlkaWaiting: [ChatOwlkaWaiting]?
    /// Requests handed to Owlka from this conversation, as job cards. Absent: the server does not send them.
    public var owlkaJobs: [ChatOwlkaJob]?
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        owlkaWaiting = c.opt(.owlkaWaiting)
        owlkaJobs = c.opt(.owlkaJobs)
        working = c.opt(.working); turnStartedAt = ChatTime.readOpt(c, .turnStartedAt)
        lastReplyAt = ChatTime.readOpt(c, .lastReplyAt); lastSentAt = ChatTime.readOpt(c, .lastSentAt)
        tasks = c.opt(.tasks); agents = c.opt(.agents); agentsDetail = c.opt(.agentsDetail); model = c.opt(.model)
    }
    enum CodingKeys: String, CodingKey { case working, turnStartedAt, lastReplyAt, lastSentAt, tasks, agents, agentsDetail, model, owlkaWaiting, owlkaJobs }
    public init(working: Bool? = nil, turnStartedAt: Double? = nil, lastReplyAt: Double? = nil, lastSentAt: Double? = nil,
                tasks: Int? = nil, agents: Int? = nil, agentsDetail: [ChatAgentDetail]? = nil, model: String? = nil,
                owlkaWaiting: [ChatOwlkaWaiting]? = nil, owlkaJobs: [ChatOwlkaJob]? = nil) {
        self.owlkaWaiting = owlkaWaiting
        self.owlkaJobs = owlkaJobs
        self.working = working; self.turnStartedAt = turnStartedAt; self.lastReplyAt = lastReplyAt; self.lastSentAt = lastSentAt
        self.tasks = tasks; self.agents = agents; self.agentsDetail = agentsDetail; self.model = model
    }
    /// Background work going on in the tab (agents or other tasks).
    public var hasBackgroundWork: Bool { (tasks ?? 0) > 0 || (agents ?? 0) > 0 }
}

// MARK: threads (tabs)

public struct ChatThreadSummary: Decodable, Hashable, Sendable, Identifiable {
    public var threadId: String
    public var title: String
    public var created: Double?
    public var updated: Double
    public var status: String          // idle | running | interrupted | needs_answer
    public var turns: Int
    public var session: String?        // live | resting
    public var jobId: String?
    public var owner: String?
    public var activity: ChatActivity?
    public var id: String { threadId }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        threadId = c.lenient(.threadId, "")
        title = c.lenient(.title, "")
        created = ChatTime.readOpt(c, .created)
        updated = ChatTime.read(c, .updated)
        status = c.lenient(.status, "idle")
        turns = c.lenient(.turns, 0)
        session = c.opt(.session); jobId = c.opt(.jobId); owner = c.opt(.owner); activity = c.opt(.activity)
    }
    enum CodingKeys: String, CodingKey { case threadId, title, created, updated, status, turns, session, jobId, owner, activity }

    public init(threadId: String, title: String, created: Double? = nil, updated: Double = 0, status: String = "idle", turns: Int = 0,
                session: String? = nil, jobId: String? = nil, owner: String? = nil, activity: ChatActivity? = nil) {
        self.threadId = threadId; self.title = title; self.created = created; self.updated = updated; self.status = status; self.turns = turns
        self.session = session; self.jobId = jobId; self.owner = owner; self.activity = activity
    }

    public var dot: ChatDot { ChatDot.of(status: status, session: session, activity: activity) }
    public var displayTitle: String { ChatTitle.display(title) }
}

public enum ChatTitle {
    /// A tab with no title yet (nothing said in it) is "New chat". The server names a tab from its first message.
    public static func display(_ title: String) -> String {
        let t = title.trimmingCharacters(in: .whitespacesAndNewlines)
        return t.isEmpty ? "New chat" : t
    }
}

/// A tab's status dot: working, needs you, or idle.
public enum ChatDot: String, Sendable {
    case working, waiting, resting, idle
    public static func of(status: String, session: String?, activity: ChatActivity? = nil) -> ChatDot {
        if status == "needs_answer" { return .waiting }
        if status == "running" || activity?.working == true || (activity?.hasBackgroundWork ?? false) { return .working }
        return session == "resting" ? .resting : .idle
    }
    public var label: String {
        switch self { case .working: "Working"; case .waiting: "Needs you"; case .resting: "Resting"; case .idle: "Idle" }
    }
}

public struct ChatThreadsResponse: Decodable, Sendable {
    public var threads: [ChatThreadSummary]
    public var killSwitch: Bool
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        threads = c.lenient(.threads, [])
        killSwitch = c.lenient(.killSwitch, false)
    }
    enum CodingKeys: String, CodingKey { case threads, killSwitch }
    public init(threads: [ChatThreadSummary], killSwitch: Bool = false) { self.threads = threads; self.killSwitch = killSwitch }
}

// MARK: turns

public struct ChatTurnPayload: Decodable, Hashable, Sendable {
    public var kind: String?           // progress | answer | question | refusal | proposal (PrinterPilot) | owlka
    /// `kind == "owlka"` (a note from the app about a step that went to the owner in the reference app): declined |
    /// approved_not_run | paused | not_delivered, which ask and step it was about, and for `approved_not_run` the words that send
    /// the request again.
    public var owlkaEvent: String?
    public var askId: String?
    public var step: String?
    public var retryText: String?
    public var who: String?            // customer turns: who typed it (another app: Alex | Robin)
    /// Customer turns: the phone's id for the message (`claude_tab.service.customer_payload`), echoed once the server SAVED it.
    public var clientId: String?
    /// Customer turns: every photo or file sent with the message. Read from `attached_files`, else the single `attached_file`.
    public var attachedFiles: [ChatAttachedFile]
    /// Assistant turns: pictures the assistant attached (read back through the same attachment endpoint).
    public var images: [ChatAttachedFile]
    /// Assistant turns: any other file the assistant SHOWED the person (a PDF, a model, a zip: claude_tab's `show_file`),
    /// read back through the same endpoint and opened in QuickLook. Pictures it showed are in `images`.
    public var files: [ChatAttachedFile]
    /// Everything the assistant attached to this turn, pictures first, each once.
    public var shown: [ChatAttachedFile] { ChatAttachedFile.once(images + files) }
    public var ok: Bool?
    /// `kind == "owlka_task"`: the reference app task this turn is about (the "handed" turn is where its job card is
    /// drawn).
    public var taskId: String?
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        kind = c.opt(.kind); who = c.opt(.who); clientId = c.opt(.clientId); taskId = c.opt(.taskId)
        owlkaEvent = c.opt(.event); askId = c.opt(.askId); step = c.opt(.step); retryText = c.opt(.retryText)
        let many: [ChatAttachedFile] = c.lenient(.attachedFiles, [])
        if !many.isEmpty { attachedFiles = ChatAttachedFile.once(many) }
        else if let one: ChatAttachedFile = c.opt(.attachedFile) { attachedFiles = [one] }
        else { attachedFiles = [] }
        images = ChatAttachedFile.once(c.lenient(.images, []))
        files = ChatAttachedFile.once(c.lenient(.files, []))
        ok = c.opt(.ok)
    }
    enum CodingKeys: String, CodingKey { case kind, event, askId, step, retryText, who, clientId, attachedFile, attachedFiles, images, files, ok, taskId }
    public init(kind: String? = nil, who: String? = nil, attachedFiles: [ChatAttachedFile] = [],
                images: [ChatAttachedFile] = [], owlkaEvent: String? = nil, askId: String? = nil, step: String? = nil,
                retryText: String? = nil, clientId: String? = nil, files: [ChatAttachedFile] = [], taskId: String? = nil) {
        self.files = files
        self.taskId = taskId
        self.clientId = clientId
        self.owlkaEvent = owlkaEvent; self.askId = askId; self.step = step; self.retryText = retryText
        self.kind = kind; self.who = who; self.attachedFiles = attachedFiles; self.images = images
    }
}

public struct ChatTurn: Decodable, Hashable, Sendable {
    public var role: String            // customer | assistant | tool
    public var at: Double
    public var text: String
    public var tool: String?
    public var payload: ChatTurnPayload?
    /// The whole payload as sent, for an app's own keys (see `ChatJSON`).
    public var payloadJSON: ChatJSON?
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        role = c.lenient(.role, "assistant"); at = ChatTime.read(c, .at); text = c.lenient(.text, "")
        tool = c.opt(.tool); payload = c.opt(.payload); payloadJSON = c.opt(.payload)
    }
    enum CodingKeys: String, CodingKey { case role, at, text, tool, payload }
    public init(role: String, text: String, at: Double = 0, tool: String? = nil, payload: ChatTurnPayload? = nil) {
        self.role = role; self.text = text; self.at = at; self.tool = tool; self.payload = payload
    }
    public var isCustomer: Bool { role == "customer" }
    public var isTool: Bool { role == "tool" }
}

public struct ChatThreadDetail: Decodable, Sendable {
    public var threadId: String
    public var title: String
    public var status: String
    public var jobId: String?
    public var owner: String?
    public var from: Int?
    public var transcript: [ChatTurn]
    public var activity: ChatActivity?
    /// A size-paged answer (PrinterPilot over the relay): more turns remain from this index. nil = this is the tail.
    public var nextFrom: Int?
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        threadId = c.lenient(.threadId, ""); title = c.lenient(.title, ""); status = c.lenient(.status, "idle")
        jobId = c.opt(.jobId); owner = c.opt(.owner); from = c.opt(.from)
        transcript = c.lenient(.transcript, []); activity = c.opt(.activity); nextFrom = c.opt(.nextFrom)
    }
    enum CodingKeys: String, CodingKey { case threadId, title, status, jobId, owner, from, transcript, activity, nextFrom }
    public init(threadId: String, title: String = "", status: String = "idle", jobId: String? = nil,
                from: Int? = nil, transcript: [ChatTurn], activity: ChatActivity? = nil) {
        self.threadId = threadId; self.title = title; self.status = status; self.jobId = jobId; self.owner = nil
        self.from = from; self.transcript = transcript; self.activity = activity
    }
}

// MARK: jobs

public struct ChatStep: Decodable, Hashable, Sendable {
    public var tool: String
    public var state: String           // running | done | refused | asked
    public var message: String?
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        tool = c.lenient(.tool, ""); state = c.lenient(.state, "done"); message = c.opt(.message)
    }
    enum CodingKeys: String, CodingKey { case tool, state, message }
    public init(tool: String, state: String, message: String? = nil) {
        self.tool = tool; self.state = state; self.message = message
    }
}

public struct ChatJobResult: Decodable, Hashable, Sendable {
    public var kind: String?
    public var text: String?
    public var question: String?
    public var options: [String]
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        kind = c.opt(.kind); text = c.opt(.text); question = c.opt(.question)
        options = c.lenient(.options, [])
    }
    enum CodingKeys: String, CodingKey { case kind, text, question, options }
}

public struct ChatJob: Decodable, Hashable, Sendable {
    public var jobId: String
    public var threadId: String
    public var state: String           // queued | running | done | failed | needs_answer
    public var note: String?
    public var elapsedS: Double
    public var steps: [ChatStep]
    public var liveText: String?
    public var result: ChatJobResult?
    public var activity: ChatActivity?
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        jobId = c.lenient(.jobId, ""); threadId = c.lenient(.threadId, ""); state = c.lenient(.state, "queued")
        note = c.opt(.note); elapsedS = c.lenient(.elapsedS, 0); steps = c.lenient(.steps, [])
        liveText = c.opt(.liveText); result = c.opt(.result); activity = c.opt(.activity)
    }
    enum CodingKeys: String, CodingKey { case jobId, threadId, state, note, elapsedS, steps, liveText, result, activity }
    public init(jobId: String, threadId: String, state: String, note: String? = nil, steps: [ChatStep] = [], liveText: String? = nil,
                elapsedS: Double = 0, activity: ChatActivity? = nil) {
        self.jobId = jobId; self.threadId = threadId; self.state = state; self.note = note; self.elapsedS = elapsedS
        self.steps = steps; self.liveText = liveText; self.result = nil; self.activity = activity
    }
    /// queued / running keep the poll going; needs_answer waits for a tap; done / failed are over.
    public var isActive: Bool { state == "queued" || state == "running" }
    public var isOver: Bool { state == "done" || state == "failed" }
}

// MARK: photos and files (POST/GET /v1/chat/threads/<id>/attachments...)

/// A picture or file attached to a turn, as the server describes it.
public struct ChatAttachedFile: Codable, Hashable, Sendable {
    public var attachmentId: String
    public var name: String
    public var kind: String            // image | text | file | video
    public var sizeBytes: Int
    public var isImage: Bool { kind == "image" }
    /// The server's `kind`, or, from a server that does not say, a video name (mov, mp4, ...).
    public var isVideo: Bool { kind == "video" || (kind != "image" && ChatVideo.looksLikeVideo(name)) }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        attachmentId = c.lenient(.attachmentId, ""); name = c.lenient(.name, "file"); kind = c.lenient(.kind, "text")
        sizeBytes = c.lenient(.sizeBytes, 0)
    }
    enum CodingKeys: String, CodingKey { case attachmentId, name, kind, sizeBytes }
    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(attachmentId, forKey: .attachmentId); try c.encode(name, forKey: .name)
        try c.encode(kind, forKey: .kind); try c.encode(sizeBytes, forKey: .sizeBytes)
    }
    public init(attachmentId: String, name: String, kind: String, sizeBytes: Int = 0) {
        self.attachmentId = attachmentId; self.name = name; self.kind = kind; self.sizeBytes = sizeBytes
    }

    /// Each file ONCE, first kept, order kept (a photo drawn twice in a sent message). A server that took the first file from both `file`
    /// and `files` (which `ChatAPI.send` still sends, for servers that know only `file`) stored it twice in `attached_files`. The same id
    /// is the same file, so it is drawn once, whatever the server kept.
    public static func once(_ files: [ChatAttachedFile]) -> [ChatAttachedFile] {
        var seen = Set<String>()
        return files.filter { seen.insert($0.attachmentId).inserted }
    }
}

/// What `.../complete` returns: the server has the file whole.
public typealias ChatAttachmentRef = ChatAttachedFile

/// A file waiting to go with a message. `uploaded` is set once the server has every byte, so a Retry does not upload twice.
public struct PendingAttachment: Codable, Hashable, Sendable, Identifiable {
    public var localId: String
    public var name: String
    public var data: Data
    public var uploaded: ChatAttachmentRef?
    /// Where a big file picked from Files is kept on the phone (`ChatOutbox`), so the unsent list on disk carries its PATH,
    /// not gigabytes of JSON, and a Retry after the app closed maps it back (`ChatOutbox.rehydrate`). nil for a photo.
    public var localPath: String?
    public var id: String { localId }
    public init(localId: String = UUID().uuidString, name: String, data: Data, uploaded: ChatAttachmentRef? = nil,
                localPath: String? = nil) {
        self.localId = localId; self.name = name; self.data = data; self.uploaded = uploaded; self.localPath = localPath
    }
    public var looksLikeImage: Bool { ChatAttachmentPlan.looksLikeImage(name) }
}

struct ChatAttachmentStart: Decodable {
    var attachmentId: String
    var chunkBytes: Int
    var maxBytes: Int
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        attachmentId = try c.decode(String.self, forKey: .attachmentId)
        chunkBytes = c.lenient(.chunkBytes, ChatAttachmentPlan.defaultChunkBytes)
        maxBytes = c.lenient(.maxBytes, ChatAttachmentPlan.defaultMaxBytes)
    }
    enum CodingKeys: String, CodingKey { case attachmentId, chunkBytes, maxBytes }
}

/// One piece of a picture read back: `GET .../attachments/<aid>?offset=&length=`.
public struct ChatAttachmentPiece: Decodable, Sendable {
    public var offset: Int
    public var length: Int
    public var dataB64: String
    public var done: Bool
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        offset = c.lenient(.offset, 0); length = c.lenient(.length, 0); dataB64 = c.lenient(.dataB64, ""); done = c.lenient(.done, true)
    }
    enum CodingKeys: String, CodingKey { case offset, length, dataB64, done }
}

/// How a file is cut into pieces for upload. Pure, so the indexes and sizes are tested.
public struct ChatAttachmentPlan: Equatable, Sendable {
    public static let defaultChunkBytes = 393_216
    /// ANY FILE UP TO 4 GB (it was 8 MB, pictures and text only). The server's `begin` is the final word, and the Mac's
    /// free space the real limit. Big files are memory-mapped from `ChatOutbox`, never read whole.
    public static let defaultMaxBytes = 4096 * 1024 * 1024
    /// The reference app stages several files at once; this is the most one message carries.
    public static let maxPerMessage = 6
    public struct Chunk: Equatable, Sendable { public var index: Int; public var offset: Int; public var length: Int }
    public var chunks: [Chunk]
    public init(totalBytes: Int, chunkBytes: Int) {
        let size = chunkBytes > 0 ? chunkBytes : Self.defaultChunkBytes
        var out: [Chunk] = []
        var off = 0
        while off < totalBytes { out.append(Chunk(index: out.count, offset: off, length: min(size, totalBytes - off))); off += size }
        chunks = out
    }
    /// Said before a byte is sent. nil = fine. The server's own limit (`max_bytes`) is the final word.
    public static func problem(size: Int, max: Int = defaultMaxBytes) -> String? {
        if size <= 0 { return "That file is empty." }
        if size > max {
            let words = max >= 1 << 30 ? "\(max >> 30) GB" : "\(max / 1_048_576) MB"
            return "That file is too big (the limit is \(words))."
        }
        return nil
    }
    /// What the message says when the person attached something and typed nothing.
    public static func defaultMessage(images: Int, files: Int) -> String {
        switch (images, files) {
        case (1, 0): return "Here's a photo."
        case (let n, 0) where n > 1: return "Here are \(n) photos."
        case (0, 1): return "Here's a file."
        default: return "Here are some files."
        }
    }
    /// Long side capped so a photo stays well under the limit.
    public static func scaledSize(width: Double, height: Double, maxSide: Double = 2048) -> (width: Double, height: Double) {
        let long = max(width, height)
        guard long > maxSide, long > 0 else { return (width, height) }
        let f = maxSide / long
        return ((width * f).rounded(), (height * f).rounded())
    }
    public static func looksLikeImage(_ name: String) -> Bool {
        ["jpg", "jpeg", "png", "gif", "webp", "heic"].contains((name as NSString).pathExtension.lowercased())
    }
}

// MARK: any JSON (an app's own payload keys)

/// Any JSON value. A turn keeps its whole payload as this, so an app can read keys the package does not know
/// (PrinterPilot: `options`, `fix`, `question`, `source`, `image`, `proposals`): `turn.payloadJSON?["fix"]?.string`,
/// or decode a struct of its own with `turn.decodePayload(MyType.self)`.
public enum ChatJSON: Codable, Hashable, Sendable {
    case null, bool(Bool), number(Double), string(String), array([ChatJSON]), object([String: ChatJSON])

    public init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() { self = .null }
        else if let b = try? c.decode(Bool.self) { self = .bool(b) }
        else if let n = try? c.decode(Double.self) { self = .number(n) }
        else if let s = try? c.decode(String.self) { self = .string(s) }
        else if let a = try? c.decode([ChatJSON].self) { self = .array(a) }
        else if let o = try? c.decode([String: ChatJSON].self) { self = .object(o) }
        else { self = .null }
    }
    public func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        switch self {
        case .null: try c.encodeNil()
        case .bool(let b): try c.encode(b)
        case .number(let n): try c.encode(n)
        case .string(let s): try c.encode(s)
        case .array(let a): try c.encode(a)
        case .object(let o): try c.encode(o)
        }
    }
    public subscript(key: String) -> ChatJSON? { if case .object(let o) = self { return o[key] }; return nil }
    public var string: String? { if case .string(let s) = self { return s }; return nil }
    public var array: [ChatJSON]? { if case .array(let a) = self { return a }; return nil }
}

public extension ChatTurn {
    /// The payload decoded as the app's own type (the wire's snake_case keys read as camelCase). nil if absent or unreadable.
    func decodePayload<T: Decodable>(_ t: T.Type) -> T? {
        guard let p = payloadJSON, let d = try? JSONEncoder().encode(p) else { return nil }
        return try? ChatCodec.decode(t, d)
    }
}
