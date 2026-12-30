import SwiftUI

/// What a conversation was opened about, when a screen opened it ("Ask about this printer"). Shown above the field and ALSO
/// sent: `sentPrefix` leads the first message, because a line the assistant never sees is decoration. There is deliberately no
/// "general" or "unknown" case: a screen that cannot say what it is opens Chat with no subject.
enum ComposerContext: Equatable {
    case printer(name: String)

    /// The words on screen, or nil when they cannot be stated honestly (a printer with no name).
    var line: String? {
        switch self {
        case .printer(let name):
            let n = name.trimmingCharacters(in: .whitespacesAndNewlines)
            return n.isEmpty ? nil : "about \(n)"
        }
    }

    /// What leads the first message so the assistant knows the subject, or "" when it cannot be stated.
    var sentPrefix: String { line.map { "Asking \($0): " } ?? "" }
}

struct ComposerAttachment: Identifiable, Equatable {
    let id: UUID
    let name: String
    var photoData: Data?
    var fileURL: URL?
    /// A file that lives on the MAC, by the path the hub listed it under (set by "Ask about this file"): the hub reads the
    /// file itself, so nothing is uploaded. A photo or a file picked from the phone has no such path and is UPLOADED to the
    /// hub for the conversation instead (`HubAPI.chatAttach`), over the home network or the relay.
    var hubPath: String?

    /// True for the attachments whose bytes exist only on the phone, and so must be uploaded to be seen.
    var isPhoneOnly: Bool { hubPath == nil }

    /// A 3D model (not a photo, not a document): the kind of attachment the slicer settings and CAD options apply to.
    var isModelFile: Bool {
        ["stl", "3mf", "obj", "amf", "step", "stp"].contains((name as NSString).pathExtension.lowercased())
    }

    /// What the tools open on: the Mac's own copy by path, else the file on this phone (which the route hands to the Mac
    /// first). Nil for sliced G-code, which has no model to open settings on.
    var toolsSource: ModelSource? {
        if let hubPath { return FileToolsRoute.source(path: hubPath, name: name) }
        if let fileURL, !FileToolsRoute.isSlicedFile(fileURL.lastPathComponent) { return .localFile(fileURL) }
        return nil
    }
}

/// Which hub conversation a message belongs to. A reference, because the sender learns the id MID-SEND (it makes the
/// conversation, then sends the turn) and the model must keep it even when the send then fails: a retry goes to the same
/// conversation instead of leaving an empty one behind each time.
final class ConversationHandle: Equatable, @unchecked Sendable {
    var threadId: String?
    /// Told the moment the hub makes (or replaces) the conversation, which is MID-SEND. The model uses it to write the id down
    /// at once: delivery can take minutes, and if iOS ends the app in that time a relaunch must land in the conversation that
    /// holds the message, not in a fresh empty one with the draft sitting in the field.
    var onMade: (@Sendable (String) -> Void)?
    init(_ threadId: String? = nil) { self.threadId = threadId }
    func made(_ id: String) { threadId = id; onMade?(id) }
    static func == (a: ConversationHandle, b: ConversationHandle) -> Bool { a === b }
}

struct ComposerMessage: Equatable {
    var text: String
    var context: ComposerContext?
    var attachments: [ComposerAttachment]
    var conversation = ConversationHandle()
    /// Sent while the assistant was still working on the conversation: the hub folds it into the running turn, so the sender
    /// returns once it is accepted instead of waiting for the answer.
    var followUp = false
}

/// One thing on the sheet's transcript. Built from the hub's turns by `ConversationItem.build`.
///
/// THE CONVERSATION IS SHOWN; THE WORK IS REPRESENTED. The hub stores every tool call as its own turn, so the raw transcript is mostly
/// machinery (a tool turn can be 200 KB of file contents). What the user reads is what he said and what the assistant said. A run of
/// tool turns between them becomes ONE `.work` line that says tools were used, which ones, and how many steps were refused: compact, but
/// never hidden, and a tap opens the one-line note each step left.
enum ConversationItem: Identifiable, Equatable {
    enum Tone: Equatable { case answer, question, problem }
    struct Step: Equatable { let tool: String; let note: String; let refused: Bool }

    case customer(id: String, text: String, attached: String?)
    case assistant(id: String, text: String, tone: Tone)
    case work(id: String, steps: [Step])
    /// Something the assistant is offering that only the customer can accept, under the message that raised it. The id is
    /// stable across reads (conversation + turn + position) because what was decided about it is remembered by that id.
    case proposal(id: String, ChatProposal)
    /// The answers to devd's pending question, as buttons (asked for Release / Not yet buttons). ONLY for the latest devd question while
    /// the thread waits on an answer; every other question keeps its options as text, as before.
    case choices(id: String, options: [String])
    /// A picture attached to an assistant turn (devd's screenshot), shown under its words. `thread` is where it is fetched from.
    case picture(id: String, thread: String, image: ChatTurnImage)

    var id: String {
        switch self {
        case .customer(let id, _, _), .assistant(let id, _, _), .work(let id, _), .proposal(let id, _),
             .choices(let id, _), .picture(let id, _, _): return id
        }
    }

    /// The devd question whose options are buttons: the LAST assistant question in the thread, only if devd asked it, nothing
    /// was said after it, and the hub says the thread is waiting on an answer (APP-CONTRACT-1C §1). Nil otherwise.
    static func answerableDevdQuestion(in turns: [ChatTurnRecord], status: String?) -> Int? {
        guard status == "needs_answer",
              let q = turns.lastIndex(where: { $0.role == "assistant" && $0.kind == "question" }),
              turns[q].isDevd, !(turns[q].options ?? []).filter({ !$0.isEmpty }).isEmpty,
              !turns[(q + 1)...].contains(where: { $0.role == "customer" }) else { return nil }
        return q
    }

    /// The words on a `.work` line. Distinct tool names in the order first used, so "read the config" three times is one name
    /// and "3 steps". A refused step is counted out loud.
    static func workSummary(_ steps: [Step]) -> String {
        var names: [String] = []
        for s in steps { let n = humanTool(s.tool); if !names.contains(n) { names.append(n) } }
        let shown = names.prefix(4).joined(separator: ", ") + (names.count > 4 ? " and \(names.count - 4) more" : "")
        let refused = steps.filter(\.refused).count
        var words = "Used tools: \(shown) (\(steps.count) step\(steps.count == 1 ? "" : "s")"
        if refused > 0 { words += ", \(refused) refused" }
        return words + ")"
    }

    /// `read_text_file` -> "read text file". The hub's own tool name, made readable and nothing invented.
    static func humanTool(_ t: String) -> String {
        let n = t.replacingOccurrences(of: "_", with: " ").trimmingCharacters(in: .whitespaces)
        return n.isEmpty ? "a tool" : n
    }

    static func build(from turns: [ChatTurnRecord], conversation: String = "", status: String? = nil) -> [ConversationItem] {
        var out: [ConversationItem] = []
        let buttons = answerableDevdQuestion(in: turns, status: status)
        var run: [Step] = []
        var runStart = 0
        func flush() {
            if !run.isEmpty { out.append(.work(id: "w\(runStart)", steps: run)); run = [] }
        }
        for (i, t) in turns.enumerated() {
            switch t.role {
            case "tool":
                if run.isEmpty { runStart = i }
                let note = (t.text ?? "").split(whereSeparator: \.isNewline).first.map(String.init) ?? ""
                run.append(Step(tool: t.tool ?? "", note: String(note.prefix(160)), refused: t.ok == false))
            case "customer":
                flush()
                out.append(.customer(id: "t\(i)", text: t.text ?? "", attached: t.attachedName))
            case "assistant":
                flush()
                switch t.kind {
                case "question" where i == buttons:
                    // devd's note carries its question; the question is added only if the note does not already say it.
                    var words = t.text ?? ""
                    if let q = t.question, !q.isEmpty, !words.contains(q) { words = [words, q].filter { !$0.isEmpty }.joined(separator: "\n") }
                    out.append(.assistant(id: "t\(i)", text: words, tone: .question))
                    out.append(.choices(id: "\(conversation)|c\(i)", options: (t.options ?? []).filter { !$0.isEmpty }))
                case "question":
                    let opts = (t.options ?? []).filter { !$0.isEmpty }.map { "\u{2022} \($0)" }
                    out.append(.assistant(id: "t\(i)", text: ([t.text ?? ""] + opts).filter { !$0.isEmpty }.joined(separator: "\n"), tone: .question))
                case "refusal":
                    out.append(.assistant(id: "t\(i)", text: [t.text ?? "", t.fix ?? ""].filter { !$0.isEmpty }.joined(separator: " "), tone: .problem))
                default:
                    out.append(.assistant(id: "t\(i)", text: t.text ?? "", tone: .answer))
                }
                if let image = t.image, !conversation.isEmpty {
                    out.append(.picture(id: "\(conversation)|i\(i)", thread: conversation, image: image))
                }
                for (n, p) in t.proposals.enumerated() { out.append(.proposal(id: "\(conversation)|p\(i).\(n)", p)) }
            default: break
            }
        }
        flush()
        return out
    }
}

/// What happened to a message. Three outcomes and no fourth: nothing here can mean "probably went".
enum ComposerSendResult: Equatable {
    case delivered
    /// Delivered, and the assistant has answered (or asked something back). The words are shown in the sheet.
    case answered(String)
    /// The app has no hub to send to at all (not paired yet). Not an error of the customer's making and not a transient fault.
    case noModelYet
    /// Delivered, but the turn was cut off before the assistant answered. The message is in the conversation.
    case cutOff
    /// Delivered, and the assistant's turn ended in a refusal. The words are the hub's own.
    case assistantRefused(String)
    /// Delivered, but the phone lost track of how the turn ended (the connection dropped, or the wait ran out).
    case waiting
    case failed(reason: String)
}

/// The single seam through which a message leaves the composer.
protocol ComposerSending {
    func deliver(_ message: ComposerMessage) async -> ComposerSendResult
    /// Asks the hub to stop the running turn in this conversation. Throws `HubError.server(status: 409, ...)` when none is running.
    func stop(thread: String) async throws
    /// What the running turn has written so far (`live_text`), or nil. Never throws: it is a nicety.
    func liveText(job: String) async -> String?
    /// The conversation as the hub holds it, resuming from what the caller already has. Throws when it cannot be read.
    func conversation(_ id: String, resuming: ChatThreadSnapshot?) async throws -> ChatThreadSnapshot
    /// Every conversation on the hub, newest first.
    func conversations() async throws -> [ChatThreadSummary]
    func deleteConversation(_ id: String) async throws
    /// A picture attached to an assistant turn, every piece joined (`HubAPI.chatImage`).
    func picture(thread: String, attachment: String) async throws -> Data
}

extension ComposerSending {
    func stop(thread: String) async throws { throw HubError.notConfigured }
    func liveText(job: String) async -> String? { nil }
    func picture(thread: String, attachment: String) async throws -> Data { throw HubError.notConfigured }
    func conversations() async throws -> [ChatThreadSummary] { throw HubError.notConfigured }
    func deleteConversation(_ id: String) async throws { throw HubError.notConfigured }
    /// A sender with no hub behind it has no history to read.
    func conversation(_ id: String, resuming: ChatThreadSnapshot?) async throws -> ChatThreadSnapshot { throw HubError.notConfigured }
}

/// The real sender: `POST /v1/chat/threads` then `POST /v1/chat/threads/{id}/turns`, then it waits for the answer
/// (`HubAPI.askAssistant`). A file ON THE MAC travels as its path; the hub resolves it inside the customer's own file space
/// and the assistant reads it with the tool it already has.
///
/// A PHOTO OR A FILE FROM THE PHONE is uploaded to the hub for this conversation (`ComposerUploadPrep` readies it,
/// `HubAPI.chatAttach` sends it in pieces, the same way over the relay as at home) and the turn names it. What cannot be
/// sent is still SAID rather than dropped: a file over the limit, or one the phone cannot read, is refused out loud with
/// the message kept. One photo or file per message.
struct HubComposerSender: ComposerSending {
    /// Read at send time, so a hub paired after launch is seen. Nil until the app has one.
    var hub: @MainActor () -> HubAPI? = { nil }

    func deliver(_ message: ComposerMessage) async -> ComposerSendResult {
        if message.attachments.count > 1 { return .failed(reason: "The assistant can look at one photo or file at a time. Remove the others.") }
        let onMac = message.attachments.compactMap(\.hubPath)
        var upload: ChatUpload?
        if let phone = message.attachments.first(where: \.isPhoneOnly) {
            switch ComposerUploadPrep.prepare(phone) {
            case .ready(let u): upload = u
            case .refused(let words): return .failed(reason: words)
            }
        }
        guard let hub = await hub() else { return .noModelYet }
        do {
            let handle = message.conversation
            switch try await hub.askAssistant(message: message.text, filePath: onMac.first, upload: upload,
                                              thread: handle.threadId, onThread: { handle.made($0) },
                                              followUp: message.followUp) {
            case .answer(let words): return .answered(words)
            case .question(let words): return .answered(words)
            case .refused(let words): return .assistantRefused(words)
            case .interrupted: return .cutOff
            case .pending: return .waiting
            case .queued: return .delivered
            }
        } catch let e as HubError {
            if case .server(_, let words) = e, !words.isEmpty { return .failed(reason: words) }
            return .failed(reason: "The hub could not take that.")
        } catch {
            return .failed(reason: "The hub could not take that.")
        }
    }

    func stop(thread: String) async throws {
        guard let hub = await hub() else { throw HubError.notConfigured }
        try await hub.chatStop(thread: thread)
    }
    func liveText(job: String) async -> String? {
        guard let hub = await hub() else { return nil }
        return try? await hub.chatJob(id: job).liveText
    }
    func conversation(_ id: String, resuming: ChatThreadSnapshot?) async throws -> ChatThreadSnapshot {
        guard let hub = await hub() else { throw HubError.notConfigured }
        return try await hub.chatThread(id: id, resuming: resuming)
    }
    func conversations() async throws -> [ChatThreadSummary] {
        guard let hub = await hub() else { throw HubError.notConfigured }
        return try await hub.chatThreads()
    }
    func deleteConversation(_ id: String) async throws {
        guard let hub = await hub() else { throw HubError.notConfigured }
        try await hub.chatDeleteThread(id: id)
    }
    func picture(thread: String, attachment: String) async throws -> Data {
        guard let hub = await hub() else { throw HubError.notConfigured }
        return try await hub.chatImage(thread: thread, attachment: attachment)
    }
}

/// Readies a photo or file picked on the phone for upload, and enforces the size limit HERE so a too-big file is refused
/// before anything is read into memory or sent (the hub enforces the same limit again). Photos are shrunk and saved as
/// JPEG first: a camera photo is routinely over the limit and the assistant does not need 12 megapixels.
enum ComposerUploadPrep {
    enum Outcome: Equatable { case ready(ChatUpload), refused(String) }
    /// Longest side of a photo after shrinking. The assistant reads detail well below this.
    static let maxPhotoSide: CGFloat = 2048

    static func prepare(_ a: ComposerAttachment) -> Outcome {
        if let data = a.photoData { return photo(data, name: a.name) }
        if let url = a.fileURL { return file(url) }
        return .refused("There is nothing to send in that attachment.")
    }

    static func photo(_ data: Data, name: String) -> Outcome {
        guard let image = UIImage(data: data) else { return .refused("That photo could not be read.") }
        for (side, quality) in [(maxPhotoSide, 0.8), (1280, 0.6), (800, 0.5)] as [(CGFloat, CGFloat)] {
            guard let jpeg = scaled(image, longestSide: side).jpegData(compressionQuality: quality) else { break }
            if jpeg.count <= ChatAttachmentLimits.maxBytes {
                return .ready(ChatUpload(name: name.hasSuffix(".jpg") ? name : name + ".jpg", data: jpeg))
            }
        }
        return .refused(ChatAttachmentLimits.tooBigWords(data.count))
    }

    static func file(_ url: URL) -> Outcome {
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        // The size is read from the file's attributes, so an over-limit file is never loaded.
        guard let size = (try? url.resourceValues(forKeys: [.fileSizeKey]))?.fileSize else {
            return .refused("That file could not be read.")
        }
        // A VIDEO goes as the original file, unshrunk and not held to the phone's 8 MB: the hub's `begin` says what it takes
        // (APP-CONTRACT-1C §4). Mapped, not read, so a long video does not have to fit in the app's memory to be sent.
        if ChatAttachmentLimits.isVideo(name: url.lastPathComponent) {
            guard size > 0, let data = try? Data(contentsOf: url, options: .alwaysMapped) else { return .refused("That video could not be read.") }
            return .ready(ChatUpload(name: url.lastPathComponent, data: data))
        }
        if size > ChatAttachmentLimits.maxBytes { return .refused(ChatAttachmentLimits.tooBigWords(size)) }
        // Mapped, not read: any file up to the hub's limit (gigabytes) without filling the app's memory.
        guard let data = try? Data(contentsOf: url, options: .alwaysMapped) else { return .refused("That file could not be read.") }
        // A picture in a form the hub cannot read (HEIC from the Files app) is turned into a JPEG; anything else goes as is.
        if !isReadableImage(data), UIImage(data: data) != nil { return photo(data, name: url.deletingPathExtension().lastPathComponent) }
        return .ready(ChatUpload(name: url.lastPathComponent, data: data))
    }

    private static func isReadableImage(_ d: Data) -> Bool {
        let b = [UInt8](d.prefix(12))
        return b.starts(with: [0xFF, 0xD8, 0xFF]) || b.starts(with: [0x89, 0x50, 0x4E, 0x47]) || b.starts(with: [0x47, 0x49, 0x46])
            || (b.count >= 12 && b[0..<4] == [0x52, 0x49, 0x46, 0x46] && b[8..<12] == [0x57, 0x45, 0x42, 0x50])
    }

    private static func scaled(_ image: UIImage, longestSide: CGFloat) -> UIImage {
        let longest = max(image.size.width, image.size.height)
        guard longest > longestSide else { return image }
        let k = longestSide / longest
        let size = CGSize(width: (image.size.width * k).rounded(), height: (image.size.height * k).rounded())
        let format = UIGraphicsImageRendererFormat.default()
        format.scale = 1
        return UIGraphicsImageRenderer(size: size, format: format).image { _ in image.draw(in: CGRect(origin: .zero, size: size)) }
    }
}

/// Where the half-written message is kept between launches.
///
/// WHY IT EXISTS. iOS ends a suspended app whenever the phone is short of memory; the user's phone reported 7 to 14 of those a
/// day (`bg.cumulativeMemoryPressureExitCount`), and none of them is the app's fault or preventable. The draft lived only in
/// `ComposerModel.text`, so every one of them threw away whatever he had typed. "A message is never lost" has to survive the
/// process being ended, not just the sheet being closed.
///
/// Plain text only. Attachments hold security-scoped file URLs and picked photos, which cannot be restored from a
/// string; they are not saved, and the words are.
struct ComposerDraftStore {
    static let key = "composerDraftText"
    let defaults: UserDefaults

    /// The real one. `--reset-ui-state` (UI tests only) clears it so one test's draft cannot leak into the next.
    static func standard(arguments: [String] = ProcessInfo.processInfo.arguments) -> ComposerDraftStore {
        let store = ComposerDraftStore(defaults: .standard)
        if arguments.contains("--reset-ui-state") { store.save(""); store.saveThread(nil) }
        return store
    }

    func load() -> String { defaults.string(forKey: Self.key) ?? "" }

    /// The conversation the sheet is in, so it is the same one after the app is ended and reopened. Just an id: the words are
    /// on the hub, which keeps every conversation, and are read back from there.
    static let threadKey = "composerThreadId"
    func loadThread() -> String? { defaults.string(forKey: Self.threadKey) }
    func saveThread(_ id: String?) {
        if let id, !id.isEmpty { defaults.set(id, forKey: Self.threadKey) } else { defaults.removeObject(forKey: Self.threadKey) }
    }

    /// An empty draft removes the key rather than storing "", so a sent message leaves nothing behind.
    func save(_ text: String) {
        if text.isEmpty { defaults.removeObject(forKey: Self.key) } else { defaults.set(text, forKey: Self.key) }
    }
}

/// What "Ask about ..." carries from the screen that asked to the Chat tab.
enum ChatSubject: Equatable {
    case printer(name: String)
    /// A file ON THE MAC, by the path the hub listed it under.
    case file(path: String, name: String)
}

extension Notification.Name {
    /// Posted by a screen's "Ask about ..." button. userInfo: `subject` (a `ChatSubject`).
    static let askAbout = Notification.Name("pp.askAbout")
    /// "Ask the chat" met unsaved work that has a leave-or-stay question: the sheet on top asks it.
    static let askNeedsLeave = Notification.Name("pp.askNeedsLeave")
}

/// A screen's own "leave or stay" question, in its own words.
struct LeaveQuestion: Equatable {
    let title: String, message: String, leave: String, stay: String
    /// True whatever is held: an adapted file on screen, or several things at once.
    static let general = LeaveQuestion(title: "Leave this model?", message: "What you prepared here may be lost if you leave.",
                                       leave: "Leave it", stay: "Keep working")
}

/// Screens holding work that closing them would lose without a word. "Ask the chat" closes sheets, so it asks here first.
@MainActor enum UnsavedWork {
    private struct Holder { let question: LeaveQuestion?; let wait: String? }
    private static var holders: [UUID: Holder] = [:]
    static var any: Bool { !holders.isEmpty }
    /// The question to put before closing everything; nil when a screen holding work has none to ask.
    static var question: LeaveQuestion? {
        guard !holders.values.contains(where: { $0.question == nil }), let one = holders.values.first?.question else { return nil }
        return holders.values.allSatisfy { $0.question == one } ? one : .general
    }
    /// What to say when there is nothing to ask, because something is being made right now; nil when the user can be asked, or nothing is held.
    static var wait: String? {
        guard let busy = holders.values.first(where: { $0.question == nil }) else { return nil }
        return busy.wait ?? "Something here is still being made. Ask the chat when it's done."
    }
    static func set(_ id: UUID, holding: Bool, question: LeaveQuestion? = nil, wait: String? = nil) {
        holders[id] = holding ? Holder(question: question, wait: wait) : nil
    }

    /// The model sheets that are open, the one on top last. Only that one speaks: one underneath cannot show anything.
    private static var sheets: [UUID] = []
    static func sheetOpened(_ id: UUID) { if !sheets.contains(id) { sheets.append(id) } }
    static func sheetClosed(_ id: UUID) { sheets.removeAll { $0 == id } }
    static func isTop(_ id: UUID) -> Bool { sheets.last == id }
}

private struct HoldsUnsavedWork: ViewModifier {
    let holding: Bool
    let question: LeaveQuestion?
    let wait: String?
    @State private var id = UUID()
    func body(content: Content) -> some View {
        content
            .onAppear { UnsavedWork.set(id, holding: holding, question: question, wait: wait) }
            .onChange(of: holding) { _, now in UnsavedWork.set(id, holding: now, question: question, wait: wait) }
            .onChange(of: question) { _, now in UnsavedWork.set(id, holding: holding, question: now, wait: wait) }
            .onDisappear { UnsavedWork.set(id, holding: false) }
    }
}

extension View {
    func holdsUnsavedWork(_ holding: Bool, question: LeaveQuestion? = nil, wait: String? = nil) -> some View {
        modifier(HoldsUnsavedWork(holding: holding, question: question, wait: wait))
    }
}

/// The one place the request is built and posted, so a button and the receiver cannot disagree on the keys.
enum AskAbout {
    /// `leaving`: the user has already answered that unsaved work may go.
    static func post(_ subject: ChatSubject, leaving: Bool = false, centre: NotificationCenter = .default) {
        centre.post(name: .askAbout, object: nil, userInfo: ["subject": subject, "leaving": leaving])
    }
    static func isLeaving(_ note: Notification) -> Bool { note.userInfo?["leaving"] as? Bool ?? false }
    static func subject(from note: Notification) -> ChatSubject? { note.userInfo?["subject"] as? ChatSubject }

    /// Must the sheet on top speak first (ask, or say why not yet)? Only when opening Chat would close a sheet over unsaved work:
    /// with no sheet up nothing closes, so nothing can be lost.
    @MainActor static func needsLeave(_ note: Notification) -> Bool { !isLeaving(note) && UnsavedWork.any && sheetIsUp }

    @MainActor private static var roots: [UIViewController] {
        UIApplication.shared.connectedScenes.compactMap { ($0 as? UIWindowScene)?.keyWindow?.rootViewController }
    }
    @MainActor static var sheetIsUp: Bool { roots.contains { $0.presentedViewController != nil } }
    /// Chat is a tab UNDER any sheet: without this, "Ask the chat" on a sheet (the model page) changed nothing on screen.
    @MainActor static func closeSheets() { for r in roots { r.dismiss(animated: true) } }
}

/// Everything held for ONE conversation: what the hub said, plus what was said since the hub was last read.
private struct ConversationState {
    var snapshot: ChatThreadSnapshot?
    var remote: [ConversationItem] = []
    /// The message just sent and the reply just received, so neither waits on a second round trip and neither can vanish if
    /// reading the hub fails.
    var tail: [ConversationItem] = []
    var note: String?
    /// What the running turn has written so far (the job's `live_text`), shown as the trailing line while it runs.
    var live: String?
    var items: [ConversationItem] { remote + tail }
}

@MainActor final class ComposerModel: ObservableObject {
    enum Status: Equatable {
        case idle
        case sending
        case sent
        case notSent(String)
        /// Sent, and this is what the assistant said back.
        case answered(String)
        /// Sent, but the assistant was interrupted before answering.
        case cutOff
        /// Sent, and the assistant could not answer it; the conversation shows why, in the hub's words.
        case couldNotAnswer
        /// Sent, but the phone does not know yet how it ended.
        case waiting
    }
    static let cutOffWords = "Sent, but the assistant was interrupted. Send it again to carry on."
    static let couldNotAnswerWords = "Sent, but the assistant could not answer it. The reason is in the conversation above."
    static let waitingWords = "Sent, but the answer has not come back yet. The hub may still be working on it. Open this conversation again in a moment to see it."

    /// Every change is written through to `drafts`, so the words survive the app being ended while it is suspended.
    @Published var text = "" {
        didSet { if text != oldValue { drafts?.save(heldDraft.map { Self.joined($0, text) } ?? text) } }
    }
    /// The words of a message that is in flight. The FIELD is empty from the moment Send is pressed (so he cannot press it
    /// twice), but the SAVED draft keeps them until the hub has answered for them: if iOS ends the app mid-send the message
    /// is still there on relaunch (shown twice is better than gone). Nil when nothing is in flight.
    private var heldDraft: String?
    private static func joined(_ held: String, _ typed: String) -> String { typed.isEmpty ? held : held + "\n" + typed }
    @Published private(set) var attachments: [ComposerAttachment] = []
    @Published private(set) var status: Status = .idle
    /// What the NEXT message is about (set by an "Ask about ..." button). Sent with the first message, then cleared.
    @Published var context: ComposerContext?

    /// Every conversation on the hub, newest first: the tabs.
    @Published private(set) var conversations: [ChatThreadSummary] = []
    /// The conversation on screen. Nil is a new one that has not been started: the hub makes it when the first message goes.
    @Published private(set) var selected: String?
    /// What is on screen for `selected`.
    @Published private(set) var conversation: [ConversationItem] = []
    /// A sentence about the conversation itself (could not be loaded, is gone, a turn still running), or nil.
    @Published private(set) var conversationNote: String?
    /// The hub says the selected conversation is working on a turn right now. Messages sent meanwhile are follow-ups.
    @Published private(set) var isRunning = false
    /// Stop is offered while the selected conversation is working (or a message is on its way into one).
    var canStop: Bool { selected != nil && (isRunning || status == .sending) }
    private var watcher: Task<Void, Never>?
    private var watching: String?
    private var watchGen = 0
    /// How often the transcript is re-read while a turn runs, so new steps and progress messages appear.
    var watchEvery: UInt64 = 3_000_000_000

    private static let newKey = ""           // the not-yet-started conversation's slot in `states`
    private var states: [String: ConversationState] = [:]
    private var localCount = 0
    private var key: String { selected ?? Self.newKey }

    private let sender: ComposerSending
    private let drafts: ComposerDraftStore?
    /// `drafts` nil means nothing is persisted (previews and most tests). The app passes `ComposerDraftStore.standard()`.
    /// Answers to the assistant's proposals ("Do it" / "Not now"). Lives with the conversations so a card keeps its answer.
    let proposals: ChatProposalController
    /// Pictures in the conversation, fetched once and kept for the session.
    let pictures: ChatPictureStore
    /// The devd questions already answered with a button (by `choices` id), so their buttons go dim at once and cannot be
    /// tapped twice while the answer is on its way.
    @Published private(set) var chosen: Set<String> = []
    init(sender: ComposerSending = HubComposerSender(), drafts: ComposerDraftStore? = nil,
         proposals: ChatProposalController? = nil) {
        self.proposals = proposals ?? ChatProposalController()
        self.pictures = ChatPictureStore(fetch: { [sender] thread, aid in try await sender.picture(thread: thread, attachment: aid) })
        self.sender = sender
        self.drafts = drafts
        self.text = drafts?.load() ?? ""      // assigned in init, so `didSet` does not run and nothing is rewritten
        self.selected = drafts?.loadThread()
    }

    var canSend: Bool {
        // A running conversation takes follow-ups; a message merely in flight (not yet accepted) does not queue behind itself.
        (status != .sending || isRunning) && !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private func show() {
        let st = states[key]
        var shown = st?.items ?? []
        if let live = st?.live, !live.isEmpty { shown.append(.assistant(id: "live", text: live, tone: .answer)) }
        conversation = shown
        conversationNote = st?.note
        isRunning = (st?.snapshot?.isRunning ?? false)
            || (selected.flatMap { id in conversations.first { $0.threadId == id }?.status } == "running" && st?.snapshot == nil)
    }
    private func update(_ k: String, _ change: (inout ConversationState) -> Void) {
        var st = states[k] ?? ConversationState()
        change(&st)
        states[k] = st
        if k == key { show() }
    }

    // MARK: Which conversation

    /// Switches conversation. The draft stays where it is (it is one message in progress, not part of a conversation).
    func select(_ id: String?) {
        guard id != selected else { return }
        stopWatching()
        selected = id
        drafts?.saveThread(id)
        if status != .sending { status = .idle }
        show()
    }

    /// A new conversation: nothing is created on the hub until the first message goes, so tapping this never leaves an empty one.
    func startNewConversation() {
        states[Self.newKey] = nil
        context = nil
        select(nil)
        show()
    }

    /// Opening the Chat tab: the list, then the conversation on screen. Never throws and never blanks what is shown.
    func opened() async {
        await loadConversations()
        await refreshConversation()
        attachIfRunning()
    }

    // MARK: A running turn

    /// If the selected conversation is working (or a message is on its way), keep reading it every few seconds so the steps and
    /// progress messages appear, and ask the job for its live text. Idempotent: one watcher per conversation.
    func attachIfRunning() {
        guard let id = selected else { stopWatching(); return }
        guard isRunning || status == .sending else { return }
        if watching == id, watcher != nil { return }
        watcher?.cancel()
        watching = id
        watchGen += 1
        let gen = watchGen
        watcher = Task { [weak self] in await self?.watch(id, gen: gen) }
    }

    /// Called when the conversation leaves the screen or the app goes to the background.
    func stopWatching() {
        watcher?.cancel(); watcher = nil; watching = nil; watchGen += 1
    }

    private func watch(_ id: String, gen: Int) async {
        defer {
            if watchGen == gen {
                watcher = nil; watching = nil
                update(id) { $0.live = nil }
            }
        }
        while !Task.isCancelled, selected == id, watchGen == gen {
            await refreshProgress(id)
            let snap = states[id]?.snapshot
            let running = snap?.isRunning ?? false
            if running, let job = snap?.jobId {
                let words = await sender.liveText(job: job)
                if !Task.isCancelled { update(id) { $0.live = words } }
            } else {
                update(id) { $0.live = nil }
                if status != .sending { break }       // ended (and no send is still on its way in)
            }
            try? await Task.sleep(nanoseconds: watchEvery)
        }
    }

    /// One look at the hub's copy of the conversation while a turn runs. While a send is in flight the local bubble stays until
    /// the hub's copy has the same message; otherwise this is an ordinary refresh.
    private func refreshProgress(_ id: String) async {
        guard status == .sending else { await refreshConversation(); return }
        let held = states[id]?.snapshot
        guard let snap = try? await sender.conversation(id, resuming: held?.threadId == id ? held : nil) else { return }
        let before = held?.turns.count ?? 0
        let said = Set(snap.turns.dropFirst(before).filter { $0.role == "customer" }.compactMap(\.text))
        update(id) {
            $0.snapshot = snap
            $0.remote = ConversationItem.build(from: snap.turns, conversation: id, status: snap.status)
            $0.tail.removeAll { if case .customer(_, let t, _) = $0 { return said.contains(t) } else { return false } }
            $0.note = snap.isRunning ? Self.workingWords : nil
        }
    }

    static let workingWords = "The assistant is working on it. You can leave this open, close the app, or send a follow-up."

    /// Stop button: asks the hub to stop the running turn. The turn then ends normally with an answer saying it stopped. A 409
    /// means nothing was running any more, so the conversation is simply read again.
    func stop() async {
        guard let id = selected else { return }
        do {
            try await sender.stop(thread: id)
        } catch let e as HubError {
            if case .server(let code, _) = e, code == 409 { /* already over: just refresh */ }
            else { update(id) { $0.note = "The hub could not stop that just now." } ; return }
        } catch { update(id) { $0.note = "The hub could not stop that just now." }; return }
        await refreshProgress(id)
        attachIfRunning()
    }

    func loadConversations() async {
        guard let list = try? await sender.conversations() else { return }
        conversations = list
        if let s = selected, !list.contains(where: { $0.threadId == s }), status != .sending, states[s]?.tail.isEmpty ?? true {
            goneSelected(s)
        }
    }

    private func goneSelected(_ id: String) {
        states[id] = nil
        if selected == id { selected = nil; drafts?.saveThread(nil) }
        update(Self.newKey) { $0.note = "That conversation is no longer on the hub." }
    }

    /// Forgets one conversation, on the hub too. The hub says no (in words) while a turn is running in it.
    func deleteConversation(_ id: String) async {
        do {
            try await sender.deleteConversation(id)
        } catch let e as HubError {
            if e.isConversationGone { /* already gone: the same outcome */ }
            else if case .server(_, let words) = e, !words.isEmpty { update(key) { $0.note = words }; return }
            else { update(key) { $0.note = "The hub could not delete that conversation." }; return }
        } catch { update(key) { $0.note = "The hub could not delete that conversation." }; return }
        conversations.removeAll { $0.threadId == id }
        states[id] = nil
        if selected == id { selected = nil; drafts?.saveThread(nil); show() }
        await loadConversations()
    }

    /// Reads the selected conversation back from the hub. It is how a conversation survives the app being ended, and how an
    /// answer that arrived while the tab was elsewhere appears. A read that fails leaves the screen as it was.
    func refreshConversation() async {
        guard status != .sending, let id = selected else { return }
        do {
            let held = states[id]?.snapshot
            let snap = try await sender.conversation(id, resuming: held?.threadId == id ? held : nil)
            guard status != .sending else { return }                      // a send began while waiting: this read is stale
            defer { attachIfRunning() }
            update(id) {
                $0.snapshot = snap
                $0.remote = ConversationItem.build(from: snap.turns, conversation: id, status: snap.status)
                $0.tail = []
                $0.note = snap.isRunning ? Self.workingWords
                    : (snap.status == "interrupted" ? Self.cutOffWords : nil)
            }
        } catch let e as HubError where e.isConversationGone {
            goneSelected(id)
            await loadConversations()
        } catch {
            if (states[id]?.items.isEmpty ?? true) { update(id) { $0.note = "This conversation could not be loaded just now." } }
        }
    }

    // MARK: Attachments and subjects

    func attach(_ a: ComposerAttachment) { attachments.append(a) }
    /// A file on the Mac, to ask about. One at a time (the hub takes one), so a second replaces the first rather than
    /// stacking, and asking twice about the same file does not attach it twice.
    func attachMacFile(path: String, name: String) {
        attachments.removeAll { $0.hubPath != nil }
        attachments.append(ComposerAttachment(id: UUID(), name: name, hubPath: path))
    }
    func removeAttachment(_ id: UUID) { attachments.removeAll { $0.id == id } }
    /// An attachment that could not be added is said so, never dropped silently.
    func reportAttachmentFailure(_ message: String) { status = .notSent(message) }

    /// An "Ask about ..." button was pressed. The question is about a different thing from whatever is on screen, so it opens a
    /// NEW conversation with the subject attached and ready; the one that was on screen is untouched and one tab away.
    @discardableResult
    func receive(_ subject: ChatSubject) -> Bool {
        switch subject {
        case .printer(let name):
            guard ComposerContext.printer(name: name).line != nil else { return false }
            startNewConversation()
            context = .printer(name: name)
        case .file(let path, let name):
            guard !path.isEmpty else { return false }
            startNewConversation()
            attachMacFile(path: path, name: name.isEmpty ? (path as NSString).lastPathComponent : name)
        }
        return true
    }

    /// Handles the notification "Ask about ..." posts. False (and nothing changed) when it carries no usable subject.
    func receive(_ note: Notification) -> Bool {
        guard let subject = AskAbout.subject(from: note) else { return false }
        return receive(subject)
    }

    // MARK: Sending

    /// Sends the draft. The field empties the moment the message goes (it is in the conversation as a bubble); if the sender
    /// says it did NOT go, the words and attachments come back into the field and the screen says so.
    func send() async {
        guard canSend else { return }
        await send(raw: text, fromField: true)
    }

    /// One of devd's answer buttons was tapped: its words go as an ordinary message, exactly as if typed (the hub routes
    /// "Release" / "Not yet" itself). What is in the field is left alone. The buttons go dim at once and come back only if
    /// the message did not go.
    func choose(_ option: String, for id: String) async {
        let words = option.trimmingCharacters(in: .whitespacesAndNewlines)
        guard status != .sending, !words.isEmpty, !chosen.contains(id) else { return }
        chosen.insert(id)
        await send(raw: words, fromField: false)
        if case .notSent = status { chosen.remove(id) }
    }

    private func send(raw sentRaw: String, fromField: Bool) async {
        status = .sending
        let sentAttachments = fromField ? attachments : []
        let sentContext = fromField ? context : nil
        let startedAs = selected
        let startKey = key
        // The message has LEFT the field. It is on screen as a bubble in the conversation, and a copy in the field with a spinner
        // beside it is an invitation to send it twice. A send that fails puts it back, below.
        if fromField {
            heldDraft = sentRaw
            text = ""
            attachments.removeAll()
            context = nil
        }
        let words = sentRaw.trimmingCharacters(in: .whitespacesAndNewlines)
        // The subject leads the first message, so the assistant is told what "this" is.
        var message = ComposerMessage(text: (sentContext?.sentPrefix ?? "") + words,
                                      context: sentContext, attachments: sentAttachments,
                                      conversation: ConversationHandle(selected))
        message.followUp = isRunning && selected != nil
        let handle = message.conversation
        // WRITE THE CONVERSATION DOWN THE MOMENT THE HUB MAKES IT, not when delivery finishes (which is minutes later). Without
        // this, an app ended mid-send on a brand-new conversation relaunches into an empty "New conversation" with the draft in
        // the field, while the message that did go sits in another chip: nothing links them and he sends it again. Only if the
        // customer is still looking at the conversation the send began in; otherwise the store names the one he moved to.
        handle.onMade = { [weak self] id in
            Task { @MainActor [weak self] in
                guard let self, self.selected == startedAs else { return }
                self.drafts?.saveThread(id)
            }
        }
        // The customer's words go on screen at once, in the conversation, and come off again if they did not go.
        localCount += 1
        let pending = ConversationItem.customer(id: "local\(localCount)", text: message.text, attached: sentAttachments.first?.name)
        update(startKey) { $0.tail.append(pending); $0.note = nil }
        attachIfRunning()
        let result = await sender.deliver(message)
        var workKey = startKey
        if let made = handle.threadId, made != startedAs {
            // A conversation was made (or replaced because the hub had lost the old one). Keep it even if the send failed.
            var st = states[startKey] ?? ConversationState()
            states[startKey] = nil
            st.snapshot = nil; st.remote = []
            states[made] = st
            if selected == startedAs { selected = made; drafts?.saveThread(made) }
            workKey = made
            show()
        }
        // Settled one way or the other: the saved draft is whatever is in the field now.
        heldDraft = nil
        func putBack() {
            guard fromField else { return }       // a button's words were never in the field; its buttons come back instead
            // Nothing the customer typed meanwhile is lost: the unsent words come back FIRST, what he typed after follows.
            text = Self.joined(sentRaw, text)
            attachments = sentAttachments + attachments
            if context == nil { context = sentContext }
        }
        switch result {
        case .delivered, .answered, .cutOff, .assistantRefused, .waiting:
            drafts?.save(text)       // delivered: the saved copy goes (or becomes just what he has typed since)
            if case .answered(let reply) = result {
                status = .answered(reply)
                update(workKey) { $0.tail.append(.assistant(id: "local\(localCount)r", text: reply, tone: .answer)) }
            } else if case .cutOff = result { status = .cutOff
            } else if case .waiting = result { status = .waiting
            } else if case .assistantRefused(let why) = result {
                status = .couldNotAnswer
                update(workKey) { $0.tail.append(.assistant(id: "local\(localCount)r", text: why, tone: .problem)) }
            } else { status = .sent }
        case .noModelYet:
            update(workKey) { $0.tail.removeAll { $0.id == pending.id } }
            putBack()
            status = .notSent("Not sent. PrinterPilot can't reach an assistant yet. Your message is still here.")
        case .failed(let reason):
            update(workKey) { $0.tail.removeAll { $0.id == pending.id } }
            putBack()
            let why = reason.trimmingCharacters(in: .whitespacesAndNewlines)
            status = .notSent(why.isEmpty ? "Not sent. Something went wrong. Your message is still here."
                                          : "Not sent. \(why) Your message is still here.")
        }
        // Read the conversation back: it carries the work the assistant did, and (after a failed wait) a turn that did go.
        if selected == workKey, handle.threadId != nil {
            await refreshConversation()
            // "Not back yet" is only true until it is back: the read may have found the answer.
            if status == .waiting, case .assistant? = conversation.last { status = .sent }
        }
        else if let t = handle.threadId, states[t] != nil {
            // The customer moved to another conversation while this one was sending: refresh it on its own terms.
            if let snap = try? await sender.conversation(t, resuming: nil) {
                update(t) { $0.snapshot = snap; $0.remote = ConversationItem.build(from: snap.turns, conversation: t, status: snap.status); $0.tail = [] }
            }
        }
        await loadConversations()
    }
}
