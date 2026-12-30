import Foundation

// Ask for anything (docs/HUB-API-CONTRACT.md, "Ask"). Wire types for the three asks, written from what
// `hub/printerpilot_hub/ask/` actually returns.
//
// THE APP NEVER DECIDES WHAT THE AI MAY DO. The hub validates every proposal against the shape catalogue's ranges, the
// slicer's intent map and the customer's locks, and refuses what is outside them. Everything here is for SHOWING what
// came back: what it chose, what it changed, what it refused and why, in the hub's own sentences.
//
// EVERY FIELD IS OPTIONAL ON THE WIRE, as elsewhere. Dictionaries with arbitrary keys are not decoded (the hub coder
// rewrites snake_case keys, which would mangle setting names); setting names here are VALUES, which are safe.

/// One typed edit the customer accepted: a setting name, a value and the reason. Sent back to the hub to replay a change
/// with no AI involved, and with one removed to undo it.
struct AskEdit: Codable, Hashable {
    var key: String
    var value: JSONValue
    var why: String
}

/// One thing a change did: what it is called, what it was, what it became, and why.
struct AskChange: Codable, Hashable, Identifiable {
    var key: String
    var label: String?
    var from: JSONValue?
    var to: JSONValue?
    var unit: String?
    var why: String?

    var id: String { key }
    var name: String { (label?.isEmpty == false ? label! : key) }

    /// "Wall count: 2 to 4 (more outlines make thin parts stronger)". A value the hub did not give reads "not set".
    var sentence: String {
        let u = (unit?.isEmpty == false) ? " \(unit!)" : ""
        let was = from.map { AskChange.show($0) } ?? "not set"
        var s = "\(name.prefix(1).uppercased() + name.dropFirst()): \(was) to \(to.map { AskChange.show($0) } ?? "not set")\(u)"
        if let w = why, !w.isEmpty { s += " (\(w))" }
        return s
    }

    static func show(_ v: JSONValue) -> String {
        switch v {
        case .string(let s): return s
        case .number(let d): return String(format: "%g", d)
        case .bool(let b): return b ? "on" : "off"
        case .array(let a): return a.map { show($0) }.joined(separator: ", ")
        case .null: return "none"
        }
    }
}

/// A change the hub looked at and refused, with its own reason. Shown, never hidden: a customer who asked for
/// something and got half of it should be told which half.
struct AskRefusedEdit: Codable, Hashable, Identifiable {
    var key: String
    var label: String?
    var proposed: String?
    var reason: String
    var id: String { key + "|" + reason }
    var name: String { (label?.isEmpty == false ? label! : key) }
}

/// `result.ai.asked` on an adapt result.
struct AdaptAsked: Codable, Hashable {
    var request: String?
    var rationale: String?
    var refused: String?
    var message: String?
    var changes: [AskChange]?
    var refusedEdits: [AskRefusedEdit]?
    /// The accepted edits in typed form: send them back as `asked` to replay, minus one to undo it.
    var edits: [AskEdit]?
    /// Changes the assistant wanted that were NOT applied because they need a yes this path cannot take. Shown as not
    /// applied, never dropped: the customer is told where to ask for them.
    var needsConfirmation: [AskHeldRow]?
}

/// A held change as the adapt path reports it. The Slice screen's `HeldChange` is the full version, with the tap that applies it.
struct AskHeldRow: Codable, Hashable, Identifiable {
    struct Gate: Codable, Hashable { var kind: String?; var reason: String? }
    struct Diff: Codable, Hashable { var added: [String]?; var removed: [String]? }
    var key: String
    var label: String?
    var sentence: String?
    var gate: Gate?
    var diff: Diff?
    var id: String { key }
    var name: String { (label?.isEmpty == false ? label! : key) }
}

struct AdaptAIInfo: Codable, Hashable {
    var used: Bool?
    var applied: [String]?
    var asked: AdaptAsked?
}

/// What the AI chose for a design, or for a change to one (`ai` on a revision, and on an unchanged answer).
struct AskedDesignInfo: Decodable, Hashable {
    var shape: String?
    var shapeName: String?
    var rationale: String?
    var refused: String?
    var changes: [AskChange]?
}

/// `POST /v1/ask/design`: a built, checked design, or the plain reason none was made.
struct AskedDesign: Decodable {
    let created: Bool
    let message: String
    let info: AskedDesignInfo?
    /// The same revision the menu route returns, with the hub's checks. nil when nothing was made.
    let revision: CadRevision?

    enum CodingKeys: String, CodingKey { case created, message, ai }

    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        created = (try? c.decode(Bool.self, forKey: .created)) ?? false
        message = (try? c.decode(String.self, forKey: .message)) ?? ""
        info = try? c.decode(AskedDesignInfo.self, forKey: .ai)
        revision = created ? try? CadRevision(from: d) : nil
    }

    init(created: Bool, message: String, info: AskedDesignInfo? = nil, revision: CadRevision? = nil) {
        self.created = created; self.message = message; self.info = info; self.revision = revision
    }
}

/// `POST /v1/cad/designs/{id}/revisions` with an `instruction`. `changed` is false when the AI declined or found nothing
/// it was allowed to change; the revision is then nil and `message` says why.
struct CadRevisionChange: Decodable {
    let changed: Bool
    let message: String
    let revision: CadRevision?

    enum CodingKeys: String, CodingKey { case changed, message }

    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        changed = (try? c.decode(Bool.self, forKey: .changed)) ?? false
        message = (try? c.decode(String.self, forKey: .message)) ?? ""
        revision = changed ? try? CadRevision(from: d) : nil
    }

    init(changed: Bool, message: String, revision: CadRevision? = nil) {
        self.changed = changed; self.message = message; self.revision = revision
    }
}

/// What a "why" is about. Each resolves to facts the hub recorded BEFORE any AI is asked.
enum AskWhySubject: Equatable {
    case check(design: String, revision: String)
    case slice(job: String)
    case print(attempt: String)
    case setting(key: String)
    /// A printer's own macros, chosen by the question. `source` names vendor files ALREADY downloaded with the customer's
    /// permission; `includeSecrets` shows values the hub would otherwise hide, and is the customer's choice alone.
    case printer(id: String, source: [VendorSourceRef], includeSecrets: Bool)

    var json: [String: Any] {
        switch self {
        case .check(let d, let r): return ["kind": "check", "id": d, "revision": r]
        case .slice(let j): return ["kind": "slice", "id": j]
        case .print(let a): return ["kind": "print", "id": a]
        case .setting(let k): return ["kind": "setting", "key": k]
        case .printer(let id, let source, let secrets):
            return ["kind": "printer", "printer": id, "include_secrets": secrets,
                    "source": source.map { ["repo": $0.repo, "path": $0.path] }]
        }
    }
}

struct AskFact: Decodable, Hashable, Identifiable {
    var label: String
    var value: JSONValue?
    var id: String { label }

    /// Only a simple value is shown inline; a structured one is represented by its label alone.
    var shownValue: String? {
        switch value {
        case .string(let s): return s
        case .number(let d): return String(format: "%g", d)
        case .bool(let b): return b ? "yes" : "no"
        default: return nil
        }
    }
}

struct AskFacts: Decodable, Hashable {
    var title: String?
    var facts: [AskFact]?
}

/// `POST /v1/ask/why`. `answered` is false when the hub had nothing recorded (it did not ask the AI) or the AI gave no
/// answer; `answer` is then the hub's own sentence. `facts` is what the answer rests on, shown so it can be checked.
struct AskWhyAnswer: Decodable, Hashable {
    var answered: Bool
    var answer: String
    var basedOn: [String]?
    var facts: AskFacts?
}

struct AskTopic: Decodable, Hashable {
    var can: String?
    var cannot: [String]?
}

/// `GET /v1/ask`: whether an AI is set up, and what can and cannot be asked, so a refusal can name what is possible.
struct AskCapabilities: Decodable, Hashable {
    var aiReady: Bool
    var aiNote: String?
    var design: AskTopic?
    var slice: AskTopic?
    var why: AskTopic?
}

// MARK: - What a change did to time and filament

enum AskDelta {
    /// Plain sentences comparing two real slices of the SAME file. Empty when either number is missing, because a
    /// difference needs both. A time change under half a minute reads as "about the same" rather than "+0 min".
    static func lines(before: AdaptNumbers?, after: AdaptNumbers?) -> [String] {
        guard let b = before, let a = after else { return [] }
        var out: [String] = []
        if let bt = b.timeS, let at = a.timeS {
            let d = at - bt
            if abs(d) < 30 { out.append("Print time is about the same (\(a.timeText ?? "unchanged")).") }
            else { out.append("Print time \(a.timeText ?? "") instead of \(b.timeText ?? ""), \(duration(abs(d))) \(d > 0 ? "longer" : "shorter").") }
        }
        if let bg = b.filamentG, let ag = a.filamentG {
            let d = ag - bg
            if abs(d) < 0.5 { out.append("Filament is about the same (\(String(format: "%g", ag)) g).") }
            else { out.append("Filament \(String(format: "%g", ag)) g instead of \(String(format: "%g", bg)) g, \(String(format: "%g", (abs(d) * 10).rounded() / 10)) g \(d > 0 ? "more" : "less").") }
        }
        return out
    }

    static func duration(_ s: Double) -> String {
        let m = Int((s / 60).rounded())
        if m < 60 { return "\(max(m, 1)) min" }
        return m % 60 == 0 ? "\(m / 60) h" : "\(m / 60) h \(m % 60) min"
    }
}

// MARK: - AI search

/// One result of AI search, as the hub's index holds it, with the AI's own words about it. Title, link and figures are the
/// index's; only `reason` and `direction` are the AI's.
struct AISearchItem: Decodable, Hashable, Identifiable {
    var id: String
    var site: String
    var title: String
    var url: String
    var thumbUrl: String?
    var summary: String?
    var category: String?
    var designer: String?
    var likes: Int?
    var downloads: Int?
    /// Why it fits (stage 1) or why it is close (stage 2).
    var reason: String?
    /// Stage 1 only: how it differs from the others.
    var direction: String?
    /// The designer's own print time in hours and the printer named in that file, when the listing has one. MOST HAVE NONE
    /// (1 in 14 sampled), and that is said in `timeNote`, never left as a blank that reads as "fast".
    var listedHours: Double?
    var listedFor: String?
    /// The hub's own sentence about print time. Always present.
    var timeNote: String?
}

struct AISearchIndexInfo: Decodable, Hashable {
    var items: Int
    var updatedAt: String?
}

/// `POST /v1/ask/ai-search` (stage 1) and `/similar` (stage 2). `curated` is true ONLY when the AI really chose `picks`;
/// false carries the hub's `reason` and no picks. `question` is the AI asking, at most once, which reading of an ambiguous
/// request was meant.
struct AISearchAnswer: Decodable, Hashable {
    var stage: Int
    var curated: Bool
    var picks: [AISearchItem]?
    var overview: String?
    var question: String?
    var terms: [String]?
    var reason: String?
    var index: AISearchIndexInfo?
    /// True when the AI could not choose and the hub searched its own index by keyword instead. `curated` is still false:
    /// nobody chose these. `terms` is then the keywords used and `searched` the sites the index holds.
    var keyword: Bool?
    var searched: [String]?
}

// MARK: - Asking the assistant (the full conversation: start one, send a turn, wait for the job)

struct ChatThreadRef: Decodable, Hashable { var threadId: String }
struct ChatTurnTicket: Decodable, Hashable { var jobId: String; var state: String }

/// A photo or file the hub is now holding for one conversation. `kind` is `image` or `text`: what the hub found when it
/// looked at the bytes, not what the phone called it. `promise` is the hub's own sentence about where it stays.
struct ChatAttachmentRef: Decodable, Hashable {
    var attachmentId: String
    var name: String?
    var kind: String?
    var sizeBytes: Int?
    var promise: String?
}

/// What the phone is allowed to send, mirrored from `chat/attachments.py` on the hub (which enforces it again). The two
/// numbers must agree: the hub's refusal and this one say the same limit in the same words.
enum ChatAttachmentLimits {
    static let mb = 1024 * 1024
    static let maxBytes = 4096 * mb
    /// The most raw bytes in one request. ~512 KB as JSON, ~700 KB sealed: inside the relay's 1 MiB frame with room to spare.
    static let chunkBytes = 384 * 1024
    /// Shown under a photo or file from the phone. Word for word `ATTACHMENT_PROMISE` in `chat/attachments.py` (a hub test
    /// reads this file and fails if they differ), because it is a promise about what the hub does.
    static let promise = "Your photo or file stays on this Mac. Its name is sent with your question to the AI you set up on this hub; the photo or file itself is only sent when the assistant looks at it to answer you. Nothing goes anywhere else."
    static var limitWords: String { "\(maxBytes / mb) MB" }
    static func tooBigWords(_ size: Int) -> String {
        "That is \(String(format: "%.1f", Double(size) / Double(mb))) MB. The most the assistant can take from your phone is \(limitWords), so a smaller photo or file is needed."
    }
    /// Videos go as the original file and the HUB sets their limit (`begin`'s `max_bytes`), so this one says the hub's number.
    static func videoTooBigWords(_ size: Int, most: Int) -> String {
        "That video is \(String(format: "%.1f", Double(size) / Double(mb))) MB. The most this hub takes is \(most / mb) MB, so a shorter video is needed."
    }
    /// A video by its name: mp4 / mov (and m4v), the forms the hub takes.
    static func isVideo(name: String) -> Bool {
        ["mp4", "mov", "m4v"].contains((name as NSString).pathExtension.lowercased())
    }
}

/// The three calls that put a phone's bytes on the hub. `post` is the transport's own JSON POST, so the SAME steps run
/// on the home network and through the relay and a test can drive either one.
enum ChatAttachmentUpload {
    private struct Begun: Decodable { var attachmentId: String; var chunkBytes: Int?; var maxBytes: Int? }

    static func run(thread: String, name: String, data: Data,
                    post: (String, [String: Any]) async throws -> Data) async throws -> ChatAttachmentRef {
        guard !data.isEmpty else { throw HubError.server(status: 422, message: "That file is empty, so there is nothing to send.") }
        // A VIDEO is not held to the phone's 8 MB: the hub decides (APP-CONTRACT-1C §4). It takes videos only with developer
        // mode on and the owner asking, says so in `begin`'s `max_bytes`, and otherwise refuses with a 413/415 and its reason,
        // which reaches the customer through `askCheck` word for word. The phone must not assume either way.
        let video = ChatAttachmentLimits.isVideo(name: name)
        guard video || data.count <= ChatAttachmentLimits.maxBytes else {
            throw HubError.server(status: 413, message: ChatAttachmentLimits.tooBigWords(data.count))
        }
        let base = "/v1/chat/threads/\(thread)/attachments"
        let begun = try HubCoding.decode(Begun.self, from: try await post(base, ["name": name, "size_bytes": data.count]))
        if video, let most = begun.maxBytes, data.count > most {
            throw HubError.server(status: 413, message: ChatAttachmentLimits.videoTooBigWords(data.count, most: most))
        }
        // Never trust the hub to ask for more than a relay frame holds.
        let step = max(1, min(begun.chunkBytes ?? ChatAttachmentLimits.chunkBytes, ChatAttachmentLimits.chunkBytes))
        var offset = 0
        var index = 0
        while offset < data.count {
            try Task.checkCancellation()
            let end = min(offset + step, data.count)
            _ = try await post("\(base)/\(begun.attachmentId)/chunks",
                               ["index": index, "data_b64": data.subdata(in: offset..<end).base64EncodedString()])
            offset = end
            index += 1
        }
        return try HubCoding.decode(ChatAttachmentRef.self, from: try await post("\(base)/\(begun.attachmentId)/complete", [:]))
    }
}

/// What a finished turn says. `text` is an answer or a refusal; `question` is the assistant asking the customer something.
struct ChatJobResult: Decodable, Hashable {
    var kind: String?
    var text: String?
    var question: String?
    var fix: String?
}

struct ChatJobStatus: Decodable, Hashable {
    var jobId: String
    var state: String
    var note: String?
    var result: ChatJobResult?
    /// The reply text being written right now (`live_text`). Absent on an older hub, and while nothing has been written.
    var liveText: String? = nil
    /// The three states a turn can end in. Anything else (`queued`, `running`) means keep waiting.
    var isFinished: Bool { state == "done" || state == "failed" || state == "needs_answer" }
}

/// A photo or file from the phone, already read into memory and checked against `ChatAttachmentLimits`.
struct ChatUpload: Equatable {
    var name: String
    var data: Data
}

enum AssistantReply: Equatable {
    case answer(String)
    /// The assistant needs something from the customer before it can answer. There is no screen to reply on yet, so it is shown.
    case question(String)
    /// The hub ACCEPTED the message and the turn then ended in a refusal (the AI failed, the allowance ran out, the 12-round
    /// limit). The hub's own sentence. A refusal BEFORE the message is taken (no AI set up is a 422 on the send) is not this:
    /// that is thrown, because nothing reached the hub.
    case refused(String)
    /// The hub accepted the message but the phone could not learn how the turn ended (the connection dropped, or the wait ran
    /// out). The message is on the hub and the answer may still arrive: the conversation shows it when it does.
    case pending
    /// The message WENT and is in the conversation, but the turn was cut off (a hub restart) before the assistant answered.
    /// Not a failure to send: telling the customer "not sent" would make them send it twice.
    case interrupted
    /// A follow-up sent while the assistant was still working: the hub took it into the running turn (`202` with the SAME job).
    /// Nothing to wait for here; the turn's own poller and the conversation refresh show the answer.
    case queued
}

// MARK: - Reading a conversation back (the whole thread, in pages)

/// One turn of a conversation as the hub stores it. Only what the screen needs is read: a tool turn's `payload` can be 200 KB of
/// file contents and none of it is kept. Every field is read leniently, so one odd value in one turn cannot make the whole
/// conversation unreadable (that would be a conversation that vanishes, which is the thing this exists to stop).
struct ChatTurnRecord: Decodable, Hashable {
    var role: String
    var text: String?
    var tool: String?
    var kind: String?            // an assistant turn's `payload.kind`: answer | question | refusal | progress (devd)
    var fix: String?             // a refusal's `payload.fix`
    var options: [String]?       // a question's `payload.options`
    var ok: Bool?                // a tool turn's `payload.ok`
    var attachedName: String?    // a customer turn's `payload.attached_file.name`
    /// An assistant turn's `payload.proposals`: commands the assistant could not send itself and is offering the customer.
    var proposals: [ChatProposal] = []
    /// `payload.source`: who wrote an assistant turn. `"devd"` is PrinterPilot's development runner filing progress or a
    /// question into the conversation (APP-CONTRACT-1C §1); nil is the assistant itself.
    var source: String?
    /// `payload.job_id`: the devd job a devd turn is about.
    var jobId: String?
    /// `payload.question`: a devd question's own words (its `text` is the note that carries it).
    var question: String?
    /// `payload.image`: a picture attached to an assistant turn (a screenshot devd took), fetched in pieces with
    /// `HubAPI.chatImage(thread:attachment:)`.
    var image: ChatTurnImage?

    var isDevd: Bool { source == "devd" }

    init(role: String, text: String? = nil, tool: String? = nil, kind: String? = nil, fix: String? = nil,
         options: [String]? = nil, ok: Bool? = nil, attachedName: String? = nil, proposals: [ChatProposal] = [],
         source: String? = nil, jobId: String? = nil, question: String? = nil, image: ChatTurnImage? = nil) {
        self.role = role; self.text = text; self.tool = tool; self.kind = kind; self.fix = fix
        self.options = options; self.ok = ok; self.attachedName = attachedName; self.proposals = proposals
        self.source = source; self.jobId = jobId; self.question = question; self.image = image
    }

    private enum Keys: String, CodingKey { case role, text, tool, payload }
    private struct Payload: Decodable {
        var kind: String?, fix: String?, options: [String]?, ok: Bool?, attachedFile: AttachedFile?
        var proposals: [ChatProposal] = []
        var source: String?, jobId: String?, question: String?, image: ChatTurnImage?
        struct AttachedFile: Decodable { var name: String? }
        enum K: String, CodingKey { case kind, fix, options, ok, attachedFile, proposals, source, jobId, question, image }
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: K.self)
            kind = try? c.decodeIfPresent(String.self, forKey: .kind)
            fix = try? c.decodeIfPresent(String.self, forKey: .fix)
            options = try? c.decodeIfPresent([String].self, forKey: .options)
            ok = try? c.decodeIfPresent(Bool.self, forKey: .ok)
            attachedFile = try? c.decodeIfPresent(AttachedFile.self, forKey: .attachedFile)
            // One unreadable proposal is dropped on its own; it must not take the readable ones, or the turn, with it.
            proposals = ((try? c.decodeIfPresent([ChatProposal.Lenient].self, forKey: .proposals)) ?? nil)?.compactMap(\.value) ?? []
            source = try? c.decodeIfPresent(String.self, forKey: .source)
            jobId = try? c.decodeIfPresent(String.self, forKey: .jobId)
            question = try? c.decodeIfPresent(String.self, forKey: .question)
            // A picture with no id cannot be fetched, so it is no picture (and never takes the turn with it).
            image = ((try? c.decodeIfPresent(ChatTurnImage.self, forKey: .image)) ?? nil).flatMap { $0.attachmentId.isEmpty ? nil : $0 }
        }
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self)
        role = try c.decode(String.self, forKey: .role)
        text = try? c.decodeIfPresent(String.self, forKey: .text)
        tool = try? c.decodeIfPresent(String.self, forKey: .tool)
        let p = (try? c.decodeIfPresent(Payload.self, forKey: .payload)) ?? nil
        kind = p?.kind; fix = p?.fix; options = p?.options; ok = p?.ok; attachedName = p?.attachedFile?.name; proposals = p?.proposals ?? []
        source = p?.source; jobId = p?.jobId; question = p?.question; image = p?.image
    }
}

/// `payload.image` on an assistant turn: `{"attachment_id", "name", "kind": "image"}`.
struct ChatTurnImage: Decodable, Hashable {
    var attachmentId: String
    var name: String?
    var kind: String?
}

/// One piece of a chat picture: `GET /v1/chat/threads/{id}/attachments/{aid}?offset=&length=` (APP-CONTRACT-1C §2).
struct ChatAttachmentPiece: Decodable, Hashable {
    var attachmentId: String?
    var name: String?
    var kind: String?
    var sizeBytes: Int?
    var offset: Int?
    var length: Int?
    var dataB64: String
    var done: Bool
}

/// Reading a chat picture back in pieces. The hub caps a piece at 393,216 bytes so that, sealed and base64'd, it fits one
/// relay frame; the SAME walk runs on the home network and through the relay. `fetch(offset, length)` is one request.
enum ChatAttachmentDownload {
    static let pieceBytes = 393_216
    /// Nothing the hub serves here is near this; it stops a hub that never says `done` from filling the phone's memory.
    static let maxTotalBytes = 64 * 1024 * 1024

    static func path(thread: String, attachment: String) -> String { "/v1/chat/threads/\(thread)/attachments/\(attachment)" }
    static func query(offset: Int, length: Int) -> [(name: String, value: String)] {
        [("offset", String(offset)), ("length", String(length))]
    }

    static func run(fetch: (_ offset: Int, _ length: Int) async throws -> ChatAttachmentPiece) async throws -> Data {
        var out = Data()
        while true {
            try Task.checkCancellation()
            let piece = try await fetch(out.count, pieceBytes)
            guard let bytes = Data(base64Encoded: piece.dataB64) else {
                throw HubError.server(status: 502, message: "The hub sent a picture piece that could not be read.")
            }
            out.append(bytes)
            if piece.done { return out }
            guard !bytes.isEmpty else { throw HubError.server(status: 502, message: "The hub's picture pieces did not advance.") }
            guard out.count <= maxTotalBytes else { throw HubError.server(status: 413, message: "That picture is too big to show.") }
        }
    }
}

extension HubAPI {
    /// A picture attached to an assistant turn, every piece joined.
    func chatImage(thread: String, attachment: String) async throws -> Data {
        try await ChatAttachmentDownload.run { offset, length in
            try await chatAttachmentPiece(thread: thread, attachment: attachment, offset: offset, length: length)
        }
    }
}

/// One page of `GET /v1/chat/threads/{id}?paged=1...`. The measurement list is not read (the screen shows none of it).
struct ChatThreadPage: Decodable, Hashable {
    var threadId: String
    var status: String?
    /// `job_id`: the running turn's job, while `status == "running"`. Absent on an older hub.
    var jobId: String? = nil
    var transcript: [ChatTurnRecord]
    var transcriptTotal: Int?
    var from: Int?
    var nextFrom: Int?
    var nextMeasuredFrom: Int?
}

/// One conversation in the list: `GET /v1/chat/threads`, newest activity first. No transcript.
struct ChatThreadSummary: Decodable, Hashable, Identifiable {
    var threadId: String
    var title: String?
    var status: String?
    var turns: Int?
    var updated: Double?
    /// The running turn's job (`job_id`), present while `status == "running"`. Absent on an older hub.
    var jobId: String? = nil
    var id: String { threadId }
    /// What the conversation is called on its tab: what was first said, or a plain name before anything was.
    var label: String {
        let t = (title ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return t.isEmpty ? "New conversation" : t
    }
}
struct ChatThreadList: Decodable { var threads: [ChatThreadSummary] }

/// A whole conversation, joined from its pages.
struct ChatThreadSnapshot: Equatable {
    var threadId: String
    /// `idle | running | interrupted | needs_answer`.
    var status: String
    var turns: [ChatTurnRecord]
    /// The running turn's job, when the hub names one.
    var jobId: String? = nil
    var isRunning: Bool { status == "running" }
}

/// THE ONLY PLACE A THREAD IS ASKED FOR. A thread read with no parameters is the whole transcript, and over the relay that is
/// refused once it passes about 1 MiB sealed (the hub answers 413, the same size every time, so "try again" can never work).
/// A thread only grows and one tool result can be 200 KB, so a short test thread works and a three-week-old one does not.
/// Every read therefore carries `paged=1` and walks the pages.
enum ChatThreadPaging {
    static func path(_ id: String) -> String { "/v1/chat/threads/\(id)" }
    /// The list of conversations (summaries only, no transcript, so it never grows with a conversation).
    static let listPath = "/v1/chat/threads"

    /// The query for one page. One string is the source of truth so that `paged=1` cannot be dropped from one client and
    /// kept in another.
    static func query(from: Int, measuredFrom: Int) -> [(name: String, value: String)] {
        "paged=1&from=\(from)&measured_from=\(measuredFrom)".split(separator: "&").map { pair in
            let kv = pair.split(separator: "=", maxSplits: 1).map(String.init)
            return (kv[0], kv[1])
        }
    }
}

extension HubAPI {
    /// The whole conversation, every page joined. `resuming` is what the caller already holds of THIS thread: a thread only
    /// ever gains turns at the end, so the walk starts after them instead of re-reading 200 KB tool results on every look. If
    /// the hub reports fewer turns than that, the thread is not the one that was held, and it is read again from the start.
    ///
    /// Only the turns are walked. The measurements come after the last turn in the hub's pages and nothing on screen uses
    /// them, so the walk stops at the last turn.
    func chatThread(id: String, resuming: ChatThreadSnapshot? = nil) async throws -> ChatThreadSnapshot {
        var turns = (resuming?.threadId == id ? resuming?.turns : nil) ?? []
        var from = turns.count
        var measuredFrom = 0
        var status = "idle"
        var jobId: String?
        var restarted = false
        var pages = 0
        while true {
            try Task.checkCancellation()
            let page = try await chatThreadPage(id: id, from: from, measuredFrom: measuredFrom)
            pages += 1
            status = page.status ?? status
            jobId = page.jobId ?? jobId
            if let total = page.transcriptTotal, total < from, !restarted {
                turns = []; from = 0; measuredFrom = 0; restarted = true      // not the thread we held: read it whole
                continue
            }
            turns += page.transcript
            guard let next = page.nextFrom else { break }
            guard next > from, pages < 2_000 else {
                throw HubError.server(status: 502, message: "The hub's conversation pages did not advance.")
            }
            from = next
            measuredFrom = page.nextMeasuredFrom ?? 0
        }
        return ChatThreadSnapshot(threadId: id, status: status, turns: turns, jobId: status == "running" ? jobId : nil)
    }
}

extension HubError {
    /// The hub answered that this conversation does not exist (pruned after 30 days, beyond the newest 40, or deleted).
    /// A GET says `notFound`; a POST goes through `askCheck` and says 404 in the hub's own words.
    var isConversationGone: Bool {
        switch self {
        case .notFound: return true
        case .server(let status, let message): return status == 404 && message.lowercased().contains("conversation")
        default: return false
        }
    }
}

extension AssistantReply {
    /// The reply a finished turn left in the thread: the assistant turn that comes AFTER the last thing the customer said.
    /// Nil while the turn has not ended (the last turn is the customer's, or a tool's).
    static func lastReply(in turns: [ChatTurnRecord]) -> AssistantReply? {
        guard let last = turns.last, last.role == "assistant" else { return nil }
        let words = last.text ?? ""
        switch last.kind {
        case "question": return .question(words)
        case "refusal":
            return .refused([words, last.fix ?? ""].filter { !$0.isEmpty }.joined(separator: " "))
        default: return .answer(words)
        }
    }
}

extension HubAPI {
    /// One question to the assistant, optionally about one file ON THE MAC (`filePath`, a path the hub listed; contents never
    /// travel, the hub reads the file itself and refuses a path outside the customer's own folders) OR one photo or file
    /// from this phone (`upload`, sent to the hub first, in pieces, over whichever connection is in use).
    ///
    /// `thread` names the conversation this belongs to, so the assistant can follow up on what was just said. Nil starts a new
    /// one; either way `onThread` is told the id the moment it is known, BEFORE the turn is sent, so a send that fails after the
    /// conversation was made still keeps it. If the hub no longer has `thread` (pruned, deleted) the question is asked in a
    /// fresh conversation instead of being refused for a reason the customer cannot do anything about.
    ///
    /// NO SHORT TIMEOUT: a turn is a loop of model calls and can legitimately run for minutes, which is why the hub answers
    /// 202 and a job. This polls the job rather than holding one request open, so a backgrounded phone loses nothing the hub
    /// still holds. There is NO give-up time by default: a turn can run an hour or more, and the poll
    /// ends when the job does or when the caller's task is cancelled (the conversation left the screen). `giveUpAfter` exists for tests.
    ///
    /// JOBS LIVE IN THE HUB'S MEMORY ONLY. After a hub restart the job is a 404, which is ordinary and not an error: the
    /// conversation is on disk, so the answer (or the fact that the turn was cut off) is read from the thread.
    func askAssistant(message: String, filePath: String?, upload: ChatUpload? = nil,
                      thread: String? = nil, onThread: ((String) -> Void)? = nil,
                      pollEvery: UInt64 = 1_500_000_000,
                      giveUpAfter: TimeInterval? = nil,
                      followUp: Bool = false) async throws -> AssistantReply {
        func begin(on id: String) async throws -> ChatTurnTicket {
            var attachmentId: String?
            if let upload {
                attachmentId = try await chatAttach(thread: id, name: upload.name, data: upload.data).attachmentId
            }
            return try await chatSendTurn(thread: id, message: message, filePath: filePath, attachmentId: attachmentId)
        }
        var threadId: String
        let ticket: ChatTurnTicket
        if let existing = thread {
            threadId = existing
            do { ticket = try await begin(on: existing) }
            catch let e as HubError where e.isConversationGone {
                threadId = try await chatNewThread().threadId
                onThread?(threadId)
                ticket = try await begin(on: threadId)
            }
        } else {
            threadId = try await chatNewThread().threadId
            onThread?(threadId)
            ticket = try await begin(on: threadId)
        }
        // FROM HERE THE MESSAGE IS ON THE HUB. Nothing below may report it as "not sent": whatever goes wrong while waiting,
        // the outcome is `pending`, and the conversation shows the answer if and when it arrives.
        if followUp { return .queued }
        var jobId = ticket.jobId
        let deadline = giveUpAfter.map { Date().addingTimeInterval($0) }
        do {
            while true {
                try Task.checkCancellation()
                do {
                    let status = try await chatJob(id: jobId)
                    if status.isFinished {
                        let r = status.result
                        switch status.state {
                        case "needs_answer": return .question(r?.question ?? r?.text ?? "The assistant has a question for you.")
                        case "failed":
                            let why = [r?.text, r?.fix].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " ")
                            return .refused(why.isEmpty ? "The assistant could not answer that." : why)
                        default: return .answer(r?.text ?? "")
                        }
                    }
                } catch HubError.notFound {
                    // The hub forgot the job (a restart, or more than 30 newer ones). The thread has the outcome.
                    let snap = try await chatThread(id: threadId)
                    if snap.isRunning {
                        // Still working (the interim turns are assistant turns too, so they are NOT the answer): follow the
                        // job the thread now names, which after a hub restart is a new one.
                        if let named = snap.jobId { jobId = named }
                    } else {
                        if let reply = AssistantReply.lastReply(in: snap.turns) { return reply }
                        return .interrupted
                    }
                }
                if let deadline, Date() >= deadline { return .pending }
                try await Task.sleep(nanoseconds: pollEvery)
            }
        } catch {
            return .pending
        }
    }
}

// MARK: - Several designs to choose from

/// One design the AI wrote, built and checked, offered but NOT yet a design (`POST /v1/ask/design/options`).
struct CadDesignOption: Decodable, Hashable, Identifiable {
    let n: Int
    let title: String
    /// The AI's one-line account of how this one goes about it.
    let approach: String?
    let pieces: Int?
    /// Width, depth, height in millimetres, measured off the built part.
    let dimensionsMm: [Double]?
    let volumeCm3: Double?
    let ready: Bool?
    /// The hub's sentence about its checks.
    let summary: String?
    var id: Int { n }

    /// "60 × 40 × 6 mm", from the measured part.
    var sizeText: String? {
        guard let d = dimensionsMm, d.count == 3 else { return nil }
        return d.map { ShapeFormat.number(($0 * 10).rounded() / 10) }.joined(separator: " × ") + " mm"
    }
}

/// The answer to "show me a few designs". `optionSet` nil means none got through, and `message` says why in the hub's words.
struct CadDesignOptions: Decodable {
    let optionSet: String?
    let message: String
    let options: [CadDesignOption]
    let notes: [String]
    /// The AI's own questions about the brief, and the hub's two closing questions.
    let questions: [String]
    let question: String?
    let otherwise: String?

    enum CodingKeys: String, CodingKey { case optionSet, message, options, notes, ai }
    private struct AI: Decodable { let questions: [String]?; let question: String?; let otherwise: String? }

    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        optionSet = try? c.decode(String.self, forKey: .optionSet)
        message = (try? c.decode(String.self, forKey: .message)) ?? ""
        options = (try? c.decode([CadDesignOption].self, forKey: .options)) ?? []
        notes = (try? c.decode([String].self, forKey: .notes)) ?? []
        let ai = try? c.decode(AI.self, forKey: .ai)
        questions = ai?.questions ?? []
        question = ai?.question
        otherwise = ai?.otherwise
    }

    init(optionSet: String?, message: String, options: [CadDesignOption], notes: [String] = [], questions: [String] = [],
         question: String? = nil, otherwise: String? = nil) {
        self.optionSet = optionSet; self.message = message; self.options = options; self.notes = notes
        self.questions = questions; self.question = question; self.otherwise = otherwise
    }
}


// MARK: AI search history (`GET /v1/ask/ai-search/history`, docs/HUB-API-CONTRACT.md)

/// One past AI search, as listed. Closing the sheet used to lose the results for good.
struct AISearchPast: Decodable, Hashable, Identifiable {
    var id: String
    var description: String
    var startedAt: Date
    var findCount: Int
    /// False when the run was cut short (the phone dropped, or it was stopped): what is stored is what had been found by then.
    var finished: Bool
}

struct AISearchPastList: Decodable { var searches: [AISearchPast] }

/// One past search with the exact wire events it emitted, each as the JSON payload `AISearchEvent.parse` reads.
struct AISearchPastFull: Equatable {
    var past: AISearchPast
    var events: [Data]

    static func decode(_ data: Data) throws -> AISearchPastFull {
        let past = try HubCoding.decode(AISearchPast.self, from: data)
        guard let o = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any], let evs = o["events"] as? [[String: Any]]
        else { throw HubError.decoding("The saved search came back in a form the app did not expect.") }
        return AISearchPastFull(past: past, events: evs.compactMap { try? JSONSerialization.data(withJSONObject: $0) })
    }
}

extension HubAPI {
    /// Clients that do not send a printer (the demo Mac, test doubles) answer as `askDesign(request:)` does.
    func askDesign(request: String, printer: String?) async throws -> AskedDesign { try await askDesign(request: request) }
}
