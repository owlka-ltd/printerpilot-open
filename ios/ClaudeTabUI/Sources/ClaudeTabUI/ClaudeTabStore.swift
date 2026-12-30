#if os(iOS)
// iOS only: `swift test` on macOS builds this target too, and runs ClaudeTabCore's tests.
import ClaudeTabCore
import Foundation
import Observation
import UIKit
import VideoPrep

/// A photo, video or file chosen in the composer. Like the reference app, it starts uploading to the open tab the moment it
/// is picked, and its thumbnail says so: a progress ring, then "Ready" (or what went wrong). The bytes are kept until the
/// message that carries it is confirmed, so a Retry never loses it.
public struct StagedFile: Identifiable, Equatable {
    /// `preparing` = a video being compressed on the phone, 0...1, before its upload. `waiting`: the server could not be
    /// reached (or was failing), so the upload tries again BY ITSELF (`ChatAutoRetry`); the words are why. `failed` is a
    /// refusal ("Didn't send", the server's words): asked again slowly by itself too, and Send carries it as a message of its
    /// own (`send`). A file the PHONE refuses (too big, unreadable) is `failed` for good.
    public enum Phase: Equatable { case preparing(Double), uploading(Double), ready(ChatAttachmentRef), waiting(String), failed(String) }
    public let id: String
    public var name: String
    public var data: Data
    public var thumb: UIImage?
    public var isImage: Bool
    public var isVideo: Bool
    public var phase: Phase
    /// A file from Files kept in `ChatOutbox`, `data` mapped from it: the unsent list stores this path, not the bytes.
    public var localPath: String?
    public init(id: String = UUID().uuidString, name: String, data: Data, thumb: UIImage?, isImage: Bool, isVideo: Bool = false,
                phase: Phase = .uploading(0), localPath: String? = nil) {
        self.id = id; self.name = name; self.data = data; self.thumb = thumb; self.isImage = isImage; self.isVideo = isVideo
        self.phase = phase; self.localPath = localPath
    }
    public static func == (a: StagedFile, b: StagedFile) -> Bool { a.id == b.id && a.phase == b.phase && a.name == b.name }
    public var isReady: Bool { if case .ready = phase { return true }; return false }
    /// Still on its way (compressing or uploading): Send waits for it. A `waiting` file does NOT hold Send up: it goes with
    /// the message, which uploads it (and keeps trying by itself) on the way.
    public var isBusy: Bool {
        switch phase { case .preparing, .uploading: return true; default: return false }
    }
    var pending: PendingAttachment {
        if case .ready(let r) = phase { return PendingAttachment(localId: id, name: name, data: data, uploaded: r, localPath: localPath) }
        return PendingAttachment(localId: id, name: name, data: data, localPath: localPath)
    }
}

/// The chat's brain: talks to the server and feeds `ChatState`. The merging rules live in ChatState (tested); this moves
/// data, keeps ALWAYS ONE TAB open, polls while a tab works, and keeps each tab's draft and staged files.
@MainActor
@Observable
public final class ClaudeTabStore {
    public var state = ChatState()
    public var error: String?
    public var listLoaded = false
    /// True while the store is finding or making the first tab: the screen shows a spinner, never an empty conversation.
    public private(set) var landing = true
    /// A sentence about the open tab that is not an error, drawn where an error would be: today only "the conversation a
    /// notification was about has gone" (`open(threadId:)`). Cleared when another tab is opened or a message is sent.
    public var notice: String?
    /// The conversation a notification tap (or a link) asked for, while `open(threadId:)` is opening it. `land` and
    /// `ensureOneTab` stand aside meanwhile, so the most recent tab is never opened over the one that was asked for.
    private var requestedThread: String?
    /// 0...1 while a queued message's files go up, by the message's client id.
    public var uploadProgress: [String: Double] = [:]
    /// Files chosen but not sent yet, per tab.
    public var staged: [String: [StagedFile]] = [:]
    /// Bumped to ask the composer to take focus (a new tab, a prefill).
    public var focusRequest = 0
    /// Turn payload kinds the app draws itself through `ClaudeTabScreen`'s `customRow` (PrinterPilot: "proposal").
    public var customKinds: Set<String> = []
    /// The largest file the composer takes (the server's limit is the final word). PrinterPilot's hub takes bigger videos.
    public var maxAttachmentBytes = ChatAttachmentPlan.defaultMaxBytes
    /// Extra keys for a send's body (PrinterPilot: `context`), asked per send with the tab's id.
    public var extraSendBody: (@MainActor (String) -> [String: any Sendable])?

    public let api: ChatAPI
    private let draftsKey: String
    private var pollTask: Task<Void, Never>?
    private var pollToken = UUID()
    private var madeHere: [String: (ChatThreadSummary, Date)] = [:]
    private let images = NSCache<NSString, UIImage>()
    /// A video being read back, so its tile and a tap to play share one download.
    private var videoLoads: [String: Task<URL?, Never>] = [:]
    /// When a video's picture last failed to be had, by attachment id: tiles do not fetch it again until
    /// `ChatVideo.posterRetryAfter` has passed (a tap still does).
    private var posterMisses: [String: Date] = [:]
    /// At most `ChatVideo.posterFetchesAtOnce` videos read back for their pictures at a time.
    private let posterGate = FetchGate(limit: ChatVideo.posterFetchesAtOnce)
    /// The compress-and-upload work for each staged file, so removing its chip stops it (review of #445).
    private var stagedWork: [String: Task<Void, Never>] = [:]
    /// Unsent messages trying again by themselves after a failure that was not a refusal (`ChatAutoRetry`), by client id.
    private var autoRetry: [String: (round: Int, work: Task<Void, Never>?)] = [:]
    private var delivering: Set<String> = []
    /// The wait between automatic retries. Tests replace it so they do not sleep for real.
    var retrySleep: @Sendable (TimeInterval) async throws -> Void = { try await Task.sleep(nanoseconds: UInt64($0 * 1_000_000_000)) }

    /// `sleep` is for tests only (every retry wait, without sleeping for real); nil = the real clock.
    public init(transport: any ChatTransport, draftsKey: String = "claudeTab.drafts",
                sleep: (@Sendable (TimeInterval) async throws -> Void)? = nil) {
        self.api = ChatAPI(transport, sleep: sleep)
        if let sleep { self.retrySleep = sleep }
        self.draftsKey = draftsKey
        self.drafts = (UserDefaults.standard.dictionary(forKey: draftsKey) as? [String: String]) ?? [:]
        loadPending()
    }

    // MARK: unsent messages survive the app being closed

    private var pendingFile: URL {
        let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appendingPathComponent("\(draftsKey).unsent.json")
    }

    /// Saves run here, one at a time and in order, never on the main thread (a big file's JSON froze a tap: review of #445).
    private static let saveQueue = DispatchQueue(label: "claudeTab.savePending", qos: .utility)

    /// Written after every change to the unsent list: the words always, and the file bytes unless the server already has
    /// a big one (`PendingStore`), so nothing typed is lost to a force-quit.
    func savePending() {
        let all = state.allPending
        let url = pendingFile
        let cap = PendingStore.inlineBytes                 // a bigger file is kept by its path or server reference
        Self.saveQueue.async { PendingStore.write(all, to: url, maxInlineBytes: cap) }
    }

    /// Whatever was on its way when the app last closed comes back as "Not sent", with Retry.
    /// ...and each goes again by itself (`ChatAutoRetry`), as it would have had the app stayed open: never lose a message.
    /// The server keeps one message per client id, so one that did arrive before the app closed is not doubled.
    private func loadPending() {
        ChatOutbox.sweep()
        for var p in PendingStore.read(from: pendingFile).map(ChatOutbox.rehydrate) {
            // Accepted by the server, not yet seen in the transcript: stays "sent" until the transcript says (or fails it).
            if p.failed == nil && p.acceptedAt == nil { p.failed = "The app closed before this was sent." }
            state.queue(p)
            if p.isAwaitingConfirmation {
                // Never re-sent on its own: the server has it (202). Its thread's next load confirms it or fails it, and
                // the check below makes sure a load happens.
                scheduleConfirmCheck(p.clientId, thread: p.threadId, after: ChatState.confirmGrace)
            } else {
                scheduleAutoRetry(p.clientId, status: nil)
            }
        }
    }

    /// `ChatState.apply(thread:)`, and the unsent list saved again if a message in it turned out to be delivered already
    /// (so it does not come back as "Not sent" after the app is closed).
    @discardableResult
    private func applyThread(_ d: ChatThreadDetail) -> Bool {
        let before = state.allPending
        state.newlyUnconfirmed = []
        let ok = state.apply(thread: d)
        // Confirmed: the transcript has it, so its retries are over. "Didn't arrive": it goes again by itself, safely
        // (same client id), and its Retry stays on screen.
        for p in before where state.pendingSend(p.clientId) == nil { stopAutoRetry(p.clientId) }
        for p in before where state.pendingSend(p.clientId)?.isAwaitingConfirmation != true { cancelConfirmCheck(p.clientId) }
        for cid in state.newlyUnconfirmed { scheduleAutoRetry(cid, status: nil) }
        if state.allPending != before { savePending() }
        return ok
    }

    private func words(_ e: Error) -> String { api.transport.message(for: e) }
    private func status(_ e: Error) -> Int? { api.transport.status(of: e) }

    // MARK: drafts (per tab, kept across an app kill)

    public private(set) var drafts: [String: String]
    public func draft(_ thread: String) -> String { drafts[thread] ?? "" }
    public func setDraft(_ text: String, for thread: String) {
        if text.isEmpty { drafts.removeValue(forKey: thread) } else { drafts[thread] = text }
        UserDefaults.standard.set(drafts, forKey: draftsKey)
    }
    /// "Ask about this printer": put words in the open tab's composer and focus it.
    public func prefill(_ text: String) {
        guard let id = state.openThreadId else { return }
        setDraft(text, for: id)
        focusRequest += 1
    }

    // MARK: always one tab

    /// Open the most recent tab, or make one when there are none. Call once when the screen appears.
    public func land() async {
        if state.openThreadId != nil { landing = false; return }
        landing = true
        // An unsent message is on screen at once, with Retry, even with the hub unreachable (`openUnsentIfNothingOpen`).
        let fromPhone = state.openUnsentIfNothingOpen()
        await refreshList()
        // A tap is opening its own tab (it came before or during this read): that is the landing, and the screen stays on
        // "Opening your conversation…" until it is open, never flashing "Could not open a tab".
        if requestedThread != nil { return }
        if state.openThreadId == nil { await ensureOneTab() } else if fromPhone { await reload() }
        landing = false
    }

    /// The invariant: a tab is always open. Opens the most recent, or makes a new one.
    public func ensureOneTab() async {
        guard requestedThread == nil else { return }
        guard state.openThreadId == nil || !state.threads.contains(where: { $0.threadId == state.openThreadId }) else { return }
        switch ChatLanding.choose(state.threads) {
        case .open(let id): await select(id)
        case .create: await newTab()
        }
    }

    public func select(_ id: String) async {
        guard id != state.openThreadId else { return }
        notice = nil
        close()
        let title = state.threads.first { $0.threadId == id }?.title ?? ""
        state.open(id, title: title)
        await reload()
    }

    /// Open a tab a push named (it may not be in the list yet). WINS OVER THE LANDING: while it is opening, `land` does not open the
    /// most recent tab, whichever of the two the screen started first. A tab that has GONE (closed on another phone or on the
    /// computer, so the list no longer has it) is not opened as an empty conversation: the tab already open stays, or the most recent
    /// one opens, with `notice` saying why. The work runs in a task of its own, so a caller whose `.task(id:)` is cancelled by the
    /// very id it clears does not cancel the reads that open the tab.
    public func open(threadId: String) async {
        requestedThread = threadId
        if state.openThreadId == nil { landing = true }
        await Task { @MainActor in await self.openRequested(threadId) }.value
    }

    /// What a notification's conversation that has gone says.
    public static let goneNotice = "The conversation that notification was about has been closed, so you are on your latest one."

    private func openRequested(_ id: String) async {
        var listOk = true
        if !state.threads.contains(where: { $0.threadId == id }) { listOk = await refreshList() }
        guard requestedThread == id else { return }       // a later tap took over: it finishes the job
        requestedThread = nil
        defer { landing = false }
        // Only a list that loaded can say a tab has gone; offline, the tab is opened and its own read says what is wrong.
        if listOk, !state.threads.contains(where: { $0.threadId == id }) {
            await ensureOneTab()
            notice = Self.goneNotice
            return
        }
        await select(id)
        notice = nil
    }

    public func newTab() async {
        notice = nil
        do {
            let t = try await api.newThread()
            madeHere[t.threadId] = (t, Date())
            state.insertNew(t)
            error = nil
            close()
            state.open(t.threadId, title: t.title)
            focusRequest += 1
            await reload()
        } catch {
            self.error = words(error)
        }
    }

    /// Close a tab (its conversation is deleted, as closing a reference app tab ends it) and open its neighbour, or a
    /// new tab.
    public func closeTab(_ id: String) async {
        do {
            try await api.delete(id)
        } catch {
            self.error = status(error) == 409 ? "That tab is still working. Stop it first, then close it." : words(error)
            return
        }
        let order = state.strip.map(\.threadId)
        state.remove(id)
        staged[id] = nil
        setDraft("", for: id)
        for p in state.allPending where p.threadId == id { state.markSent(p.clientId) }   // the dialog said so
        savePending()
        if state.openThreadId == id {
            close()
            switch ChatLanding.afterClosing(id, in: order) {
            case .open(let next): await select(next)
            case .create: await newTab()
            }
        }
    }

    public func rename(_ id: String, to title: String) async {
        let t = title.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return }
        let before = state.threads.first { $0.threadId == id }?.title ?? ""
        state.rename(id, to: t)
        do { try await api.rename(id, title: t); error = nil }
        catch {
            state.rename(id, to: before)
            self.error = status(error) == 404 || status(error) == 405 ? "This server cannot rename tabs yet." : words(error)
        }
    }

    // MARK: the list

    /// True when the list was read (false: the server could not be reached or refused).
    @discardableResult
    public func refreshList() async -> Bool {
        do {
            let threads = try await api.threads()
            state.apply(threads: threads)
            // a tab made on this phone in the last few seconds survives a list fetched before it existed
            for (id, (t, at)) in madeHere where !state.threads.contains(where: { $0.threadId == id }) {
                if Date().timeIntervalSince(at) < 15 { state.threads.append(t) } else { madeHere[id] = nil }
            }
            listLoaded = true
            if state.openThreadId == nil || error?.isEmpty == false { error = nil }
            return true
        } catch {
            if status(error) != nil { self.error = words(error) }
            listLoaded = true
            return false
        }
    }

    private var missingOnce: String?

    /// The tab strip's own refresh while the screen is up, and the "always one tab" check when a tab vanished elsewhere.
    public func listLoop() async {
        while !Task.isCancelled {
            try? await Task.sleep(for: .seconds(5))
            if Task.isCancelled { return }
            await refreshList()
            guard listLoaded, !landing else { continue }
            if state.openThreadId == nil {
                await ensureOneTab()                      // a new tab could not be made earlier (offline): try again
            } else if error == nil, let open = state.openThreadId, !state.threads.contains(where: { $0.threadId == open }) {
                // Gone from the list (closed on another phone). Twice in a row, so a list fetched just before a new tab
                // existed never switches the person off the tab they just made.
                if missingOnce == open { missingOnce = nil; close(); await ensureOneTab() } else { missingOnce = open }
            } else { missingOnce = nil }
        }
    }

    // MARK: the open conversation

    /// The screen went away: stop polling (it catches up on `resume`).
    public func pause() { pollTask?.cancel(); pollTask = nil }
    public func resume() { if state.openThreadId != nil { Task { await reload() } } }

    public func close() {
        if state.openThreadId != nil { state.close() }
        pollTask?.cancel(); pollTask = nil
    }

    /// "Send again" on a job card that stalled or failed: asks about the SAME request (the server never makes a second job), then
    /// re-reads the conversation so the card shows what is true now. A failure is said in the tab's error line, never swallowed.
    public func resendOwlkaJob(_ jobId: String) async {
        guard let thread = state.openThreadId else { return }
        do {
            try await api.resendOwlkaJob(thread: thread, job: jobId)
            await reload()
        } catch {
            self.error = words(error)
        }
    }

    /// Whole thread, then (if a job runs) the job; the poll takes over from there.
    public func reload() async {
        guard let id = state.openThreadId else { return }
        do {
            let d = try await api.thread(id)
            guard id == state.openThreadId else { return }
            state.turns = []                                    // a full reload replaces, never merges
            applyThread(d)
            try await loadRest(id, after: d)
            if let j = state.jobId { await pullJob(j) }
            error = nil
        } catch {
            if id == state.openThreadId { self.error = words(error) }
        }
        startPolling()
    }

    private func pullJob(_ jobId: String) async {
        do { state.apply(job: try await api.job(jobId)) }
        catch where status(error) == 404 { state.jobGone() }   // the server restarted: the thread says if a new one runs
        catch { /* a blip: the next tick asks again */ }
    }

    func startPolling() {
        guard pollTask == nil, state.shouldPoll else { return }
        let token = UUID()
        pollToken = token
        pollTask = Task { [weak self] in
            while let self, !Task.isCancelled, self.state.shouldPoll {
                await self.tick()
                // background agents change slowly: a gentler poll once the turn itself is over
                try? await Task.sleep(for: .milliseconds(self.state.isBusy || self.state.jobId != nil ? 1500 : 4000))
            }
            if let self, self.pollToken == token {     // a cancelled, older poll never clears a newer one
                self.pollTask = nil
            }
        }
    }

    private func tick() async {
        guard let id = state.openThreadId else { return }
        var lostJob = false
        if let j = state.jobId {
            do { state.apply(job: try await api.job(j)) }
            catch where status(error) == 404 { state.jobGone(); lostJob = true }
            catch { /* offline for a moment: keep polling */ }
        }
        do {
            let d = try await api.thread(id, from: lostJob ? nil : state.nextTurnIndex)
            guard id == state.openThreadId else { return }
            if lostJob { state.turns = [] }
            if !applyThread(d) { await reload(); return }
            try await loadRest(id, after: d)
            error = nil
        } catch {
            if status(error) == nil { return }          // a network blip: keep polling quietly
            self.error = words(error)
        }
    }

    /// A size-paged server (PrinterPilot over the relay) answers part of a thread with `next_from`: keep asking until the tail.
    private func loadRest(_ id: String, after first: ChatThreadDetail) async throws {
        var next = first.nextFrom
        var guardCount = 0
        while let n = next, n > 0, guardCount < 200, id == state.openThreadId {
            guardCount += 1
            let d = try await api.thread(id, from: n)
            guard id == state.openThreadId else { return }
            if !applyThread(d) { return }
            next = d.nextFrom.flatMap { $0 > n ? $0 : nil }      // never loop on a server that repeats itself
        }
    }

    // MARK: staging files (uploaded as soon as they are picked)

    public func stage(_ file: StagedFile) {
        guard let thread = state.openThreadId else { return }
        // A VIDEO IS NOT HELD TO THE PHOTO LIMIT (`ChatVideo`): the server's `begin` says what it takes. Holding it to 8 MB
        // here was why a video said "Didn't send" while photos went (the owner).
        let name = file.isVideo && !ChatVideo.looksLikeVideo(file.name) ? file.name + ".mov" : file.name
        if let why = ChatVideo.problem(name: name, size: file.data.count, maxNonVideo: maxAttachmentBytes) {
            var f = file; f.phase = .failed(why); staged[thread, default: []].append(f); return
        }
        guard (staged[thread]?.count ?? 0) < ChatAttachmentPlan.maxPerMessage else {
            error = "That's the most files one message can carry (\(ChatAttachmentPlan.maxPerMessage))."
            return
        }
        staged[thread, default: []].append(file)
        let id = file.id
        stagedWork[id] = Task { await upload(id, thread: thread) }   // no "= nil" tail: it could wipe a newer task (retry by hand)
    }

    /// A VIDEO, picked as a FILE (never read whole into memory first): its chip shows at once with "Compressing NN%", then it is
    /// compressed the way the reference app does (`VideoPrep.prepare`: long side 1280, about 1.5 Mbit/s, HEVC where the phone
    /// can; the original when compressing would not help or fails) and uploads like any file. It is NEVER refused for its
    /// length: the server's own limit is the only one (longer videos must be sendable). `source` is a temp copy this store now
    /// owns and deletes.
    public func stageVideo(at source: URL, originalName: String?) {
        guard let thread = state.openThreadId else { try? FileManager.default.removeItem(at: source); return }
        guard (staged[thread]?.count ?? 0) < ChatAttachmentPlan.maxPerMessage else {
            error = "That's the most files one message can carry (\(ChatAttachmentPlan.maxPerMessage))."
            try? FileManager.default.removeItem(at: source)
            return
        }
        let f = StagedFile(name: VideoPrep.stagedName(originalName: originalName, compressed: false, sourceURL: source),
                           data: Data(), thumb: nil, isImage: false, isVideo: true, phase: .preparing(0))
        staged[thread, default: []].append(f)
        let id = f.id
        stagedWork[id] = Task {
            if let cg = await VideoPrep.poster(of: source), !Task.isCancelled {
                if let i = staged[thread]?.firstIndex(where: { $0.id == id }) { staged[thread]?[i].thumb = UIImage(cgImage: cg) }
            }
            let prepared = await VideoPrep.prepare(source: source, lifecycle: AppLifecycle.videoPrep) { frac in
                Task { @MainActor [weak self] in
                    guard let self, let i = self.staged[thread]?.firstIndex(where: { $0.id == id }),
                          case .preparing = self.staged[thread]?[i].phase else { return }
                    self.staged[thread]?[i].phase = .preparing(frac)
                }
            }
            print("[ClaudeTab] \(prepared.logLine)")
            let (data, compressed) = VideoPrep.open(prepared, source: source)
            // Removed while compressing (unstage cancels this task): nothing to send, nothing kept.
            guard !Task.isCancelled, let i = staged[thread]?.firstIndex(where: { $0.id == id }) else { return }
            guard !data.isEmpty else { staged[thread]?[i].phase = .failed("That video could not be read."); return }
            staged[thread]?[i].data = data
            staged[thread]?[i].name = VideoPrep.stagedName(originalName: originalName, compressed: compressed, sourceURL: source)
            staged[thread]?[i].phase = .uploading(0)
            await upload(id, thread: thread)
        }
    }

    /// A FILE PICKED FROM FILES, any kind and size. Copied into `ChatOutbox` off the main thread (the picker's URL is
    /// readable only inside its security scope), then mapped and staged like any file: its chip shows at once, the upload
    /// reads it a piece at a time. A video still goes the video way (`stageVideo`). The scope is opened here.
    public func stagePickedFile(_ url: URL) async {
        let name = url.lastPathComponent
        let scoped = url.startAccessingSecurityScopedResource()
        let kept: URL?
        do {
            kept = try await Task.detached(priority: .userInitiated) { try ChatOutbox.keep(url) }.value
        } catch {
            Self.log("could not keep \(name): \(error)")
            kept = nil
        }
        if scoped { url.stopAccessingSecurityScopedResource() }
        guard let kept, let data = try? ChatOutbox.map(kept) else { error = "\(name) could not be read."; return }
        let isImage = ChatAttachmentPlan.looksLikeImage(name)
        let thumb = isImage && data.count <= 40 * 1024 * 1024 ? UIImage(data: data) : nil
        stage(StagedFile(name: name, data: data, thumb: thumb, isImage: isImage, localPath: kept.path))
    }

    public func unstage(_ id: String) {
        stagedWork.removeValue(forKey: id)?.cancel()        // stops its compression or upload
        for k in staged.keys { staged[k]?.removeAll { $0.id == id } }
    }

    public func retryStaged(_ id: String) {
        guard let thread = state.openThreadId, let i = staged[thread]?.firstIndex(where: { $0.id == id }),
              !(staged[thread]?[i].data.isEmpty ?? true) else { return }
        staged[thread]?[i].phase = .uploading(0)
        stagedWork[id]?.cancel()
        stagedWork[id] = Task { await upload(id, thread: thread) }   // no "= nil" tail: it could wipe a newer task (retry by hand)
    }

    private func setPhase(_ id: String, thread: String, _ p: StagedFile.Phase) {
        guard let i = staged[thread]?.firstIndex(where: { $0.id == id }) else { return }
        staged[thread]?[i].phase = p
    }

    /// Uploads one staged file. A failure that is not a refusal does NOT end in "Didn't send": the chip says it is retrying
    /// and the upload goes again by itself (`ChatAutoRetry`) until it lands, the file is removed, or it is sent (the
    /// message then carries it). Only a refusal ends in `failed`.
    private func upload(_ id: String, thread: String) async {
        var round = 0
        while !Task.isCancelled {
            guard let f = staged[thread]?.first(where: { $0.id == id }) else { return }
            if await uploadOnce(f, id: id, thread: thread, round: &round) { return }
        }
    }

    /// One attempt. True when finished (uploaded, refused, cancelled, or gone); false to go round again after the wait.
    private func uploadOnce(_ f: StagedFile, id: String, thread: String, round: inout Int) async -> Bool {
        do {
            let ref = try await api.attach(thread: thread, name: f.name, data: f.data) { frac in
                Task { @MainActor [weak self] in
                    guard let self, let i = self.staged[thread]?.firstIndex(where: { $0.id == id }),
                          case .uploading = self.staged[thread]?[i].phase else { return }
                    self.staged[thread]?[i].phase = .uploading(frac)
                }
            }
            setPhase(id, thread: thread, .ready(ref))
            if ref.isImage, let img = UIImage(data: f.data) { images.setObject(img, forKey: ref.attachmentId as NSString) }
            if ref.isVideo, let poster = f.thumb { keepPoster(poster, for: ref.attachmentId) }   // its own sender never downloads it back
            return true
        } catch {
            if error is CancellationError || Task.isCancelled { return true }
            round += 1
            let code = status(error)
            guard let wait = ChatAutoRetry.delay(afterFailedRound: round, status: code) else { return true }
            // A refusal says "Didn't send" with the server's words, and is still asked again (slowly): the owner.
            setPhase(id, thread: thread, ChatAutoRetry.isRefusal(code) ? .failed(words(error)) : .waiting(words(error)))
            do { try await retrySleep(wait) } catch { return true }
            guard !Task.isCancelled, let i = staged[thread]?.firstIndex(where: { $0.id == id }) else { return true }
            switch staged[thread]?[i].phase {
            case .waiting?: staged[thread]?[i].phase = .uploading(0)
            case .failed?: break        // asked again quietly: it stays "Didn't send" (never busy), so Send can still take it
            default: return true                                                    // sent or retried by hand meanwhile
            }
            return false
        }
    }

    // MARK: sending

    /// Send what is in the composer: the words and every staged file. While Claude works this is a follow-up that joins
    /// the running turn, exactly as on a reference app tab.
    public func send(_ text: String) async {
        guard let open = state.openThreadId else { return }
        notice = nil
        if (staged[open] ?? []).contains(where: \.isBusy) {
            error = "Wait a moment: a file is still uploading."
            return
        }
        let all = staged[open] ?? []
        let files = all.filter { if case .failed = $0.phase { return false }; return true }
        // A file the server refused is not left behind in the composer when the words go (his photo sat at "Didn't send" while his
        // message went without it). It goes as a message of its own, kept in the unsent list and asked again by itself
        // (`ChatAutoRetry`) until the server takes it, so the words are never held up by it.
        let refused = all.filter(serverRefused)
        var t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if t.isEmpty, !files.isEmpty {
            t = ChatAttachmentPlan.defaultMessage(images: files.filter(\.isImage).count, files: files.filter { !$0.isImage }.count)
        }
        guard !t.isEmpty || !refused.isEmpty else { return }
        for f in files + refused where !f.isReady { stagedWork.removeValue(forKey: f.id)?.cancel() }   // the message uploads it now
        staged[open] = all.filter { f in if case .failed = f.phase { return !serverRefused(f) }; return false }
        if !t.isEmpty { setDraft("", for: open) }
        var sends: [PendingSend] = []
        if !t.isEmpty { sends.append(PendingSend(threadId: open, text: String(t.prefix(4000)), attachments: files.map(\.pending))) }
        if !refused.isEmpty {
            let words = ChatAttachmentPlan.defaultMessage(images: refused.filter(\.isImage).count,
                                                         files: refused.filter { !$0.isImage }.count)
            sends.append(PendingSend(threadId: open, text: words, attachments: refused.map(\.pending)))
        }
        for f in files + refused where f.isImage || f.isVideo { if let img = f.thumb { images.setObject(img, forKey: ("local-" + f.id) as NSString) } }
        for p in sends { state.queue(p) }
        savePending()
        for p in sends { await deliver(p) }
    }

    /// `failed` because the SERVER said no (its bytes are kept and the phone would send them), not because the phone did.
    func serverRefused(_ f: StagedFile) -> Bool {
        guard case .failed = f.phase, !f.data.isEmpty else { return false }
        return ChatVideo.problem(name: f.name, size: f.data.count, maxNonVideo: maxAttachmentBytes) == nil
    }

    /// The Retry button under an Owlka note: `text` goes as an ordinary new message of its own, the same queue, client id and
    /// delivery as the composer's send, but it takes none of the composer's staged files and leaves the typed draft alone.
    public func sendNote(_ text: String) async {
        guard let open = state.openThreadId else { return }
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return }
        let p = PendingSend(threadId: open, text: String(t.prefix(4000)))
        state.queue(p)
        savePending()
        await deliver(p)
    }

    public func retry(_ clientId: String) async {
        guard let p = state.pendingSend(clientId), !delivering.contains(clientId) else { return }
        state.markRetrying(clientId)
        savePending()
        await deliver(p)
    }

    public func discard(_ clientId: String) { stopAutoRetry(clientId); state.markSent(clientId); savePending() }

    private func stopAutoRetry(_ clientId: String) { autoRetry.removeValue(forKey: clientId)?.work?.cancel() }

    /// A send that failed without a refusal goes again by itself (`ChatAutoRetry`). Its "Not sent" and Retry stay on screen
    /// meanwhile, so a tap still works at once; the server keeps one message per client id, so a retry never doubles it.
    private func scheduleAutoRetry(_ clientId: String, status: Int?) {
        let round = (autoRetry[clientId]?.round ?? 0) + 1
        guard let wait = ChatAutoRetry.delay(afterFailedRound: round, status: status) else { stopAutoRetry(clientId); return }
        autoRetry[clientId]?.work?.cancel()
        let sleep = retrySleep
        let work = Task { [weak self] in
            do { try await sleep(wait) } catch { return }
            guard let self, !Task.isCancelled, self.state.pendingSend(clientId) != nil else { return }
            await self.retry(clientId)
        }
        autoRetry[clientId] = (round, work)
    }

    /// Keep the words, drop files the server will not take, and send.
    public func sendWithoutFiles(_ clientId: String) async {
        state.dropAttachments(clientId)
        await retry(clientId)
    }

    private func deliver(_ p: PendingSend) async {
        guard delivering.insert(p.clientId).inserted else { return }             // one delivery of a message at a time
        defer { delivering.remove(p.clientId) }
        let id = p.threadId                      // the tab it was typed in, even if another is open by now
        guard !id.isEmpty else { state.markFailed(p.clientId, "Open the tab again and tap Retry."); return }
        do {
            var ids: [String] = []
            for a in p.attachments {
                if let done = a.uploaded { ids.append(done.attachmentId); continue }   // never send the bytes twice
                if a.data.isEmpty { state.markFailed(p.clientId, PendingStore.notKeptWords); savePending(); return }
                if let why = ChatVideo.problem(name: a.name, size: a.data.count, maxNonVideo: maxAttachmentBytes) { state.markFailed(p.clientId, why); return }
                let cid = p.clientId
                uploadProgress[cid] = 0
                let ref = try await api.attach(thread: id, name: a.name, data: a.data) { f in
                    Task { @MainActor [weak self] in self?.uploadProgress[cid] = f }
                }
                uploadProgress[cid] = nil
                state.markUploaded(cid, attachment: a.localId, ref)
                ids.append(ref.attachmentId)
            }
            let extra = extraSendBody?(id) ?? [:]
            let job = try await api.send(id, message: p.text, clientId: p.clientId, attachmentIds: ids, extra: extra)
            // 202 is "accepted", NOT "saved": the message stays, drawn as sent, until a loaded transcript holds its client id
            // (`ChatState.dropConfirmed`) or it is failed as "Didn't arrive" (`failUnconfirmed`).
            state.markAccepted(p.clientId, jobId: job?.jobId)
            savePending()
            scheduleConfirmCheck(p.clientId, thread: id)
            guard id == state.openThreadId else { return }
            if let job, !job.jobId.isEmpty { state.jobId = job.jobId; state.status = "running"; state.apply(job: job) }
            error = nil
            if let d = try? await api.thread(id, from: state.nextTurnIndex), id == state.openThreadId {
                if !applyThread(d) { await reload() }
            }
            startPolling()
        } catch {
            uploadProgress[p.clientId] = nil
            // A send naming an upload the server no longer has (404/400/409 after a restart or sweep): forget the ids so
            // Retry uploads the kept bytes again rather than failing the same way for ever.
            if let s = status(error), [400, 404, 409].contains(s) { state.forgetUploads(p.clientId) }
            state.markFailed(p.clientId, words(error))
            cancelConfirmCheck(p.clientId)
            savePending()
            if !(error is CancellationError) { scheduleAutoRetry(p.clientId, status: status(error)) }
        }
    }

    /// Handle on each accepted message's confirm check, by client id.
    private var confirmChecks: [String: Task<Void, Never>] = [:]
    private func cancelConfirmCheck(_ clientId: String) { confirmChecks.removeValue(forKey: clientId)?.cancel() }

    /// An accepted message is never left "accepted" for ever. After `delay`, load its thread (a load confirms it, or, past the
    /// window or once its job has ended, fails it as "Didn't arrive"). If the thread is not open, or the load fails (offline),
    /// look again a little later, until the message is confirmed, failed or removed. Opening the tab loads it too.
    private func scheduleConfirmCheck(_ clientId: String, thread id: String, after delay: TimeInterval = ChatState.confirmWindow + 1) {
        cancelConfirmCheck(clientId)
        confirmChecks[clientId] = Task { [weak self] in
            var wait = delay
            while let self, !Task.isCancelled {
                do { try await self.retrySleep(wait) } catch { return }
                guard !Task.isCancelled, self.state.pendingSend(clientId)?.isAwaitingConfirmation == true else { break }
                if self.state.openThreadId == id { await self.reload() }
                guard self.state.pendingSend(clientId)?.isAwaitingConfirmation == true else { break }
                wait = ChatAutoRetry.delays.last ?? 30
            }
            if !Task.isCancelled { self?.confirmChecks.removeValue(forKey: clientId) }   // never a newer check's handle
        }
    }

    public func stop() async {
        guard let id = state.openThreadId else { return }
        do { try await api.stop(id); error = nil }
        catch { self.error = words(error) }
        startPolling()
    }

    // MARK: pictures

    /// A picture on a turn: memory, then the disk copy, then the server in pieces. nil if it cannot be had.
    public func image(thread: String, file: ChatAttachedFile) async -> UIImage? {
        let key = file.attachmentId as NSString
        if let hit = images.object(forKey: key) { return hit }
        let url = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("chat-att-\(file.attachmentId.filter { $0.isLetter || $0.isNumber || $0 == "-" })")
        if let d = try? Data(contentsOf: url), let img = UIImage(data: d) { images.setObject(img, forKey: key); return img }
        guard let d = try? await api.attachmentData(thread: thread, attachment: file.attachmentId), let img = UIImage(data: d) else { return nil }
        try? d.write(to: url)
        images.setObject(img, forKey: key)
        return img
    }

    func localImage(_ localId: String) -> UIImage? { images.object(forKey: ("local-" + localId) as NSString) }

    // MARK: videos
    //
    // A video's picture and bytes are cached on disk. Every read, write, download and frame grab runs OFF the main
    // thread (review of 93ec8f63: a 60 MB write on main would stall the chat), and a failure is logged, never hidden.

    nonisolated private static func cacheURL(_ name: String) -> URL {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent(name)
    }
    nonisolated private static func safe(_ id: String) -> String { id.filter { $0.isLetter || $0.isNumber || $0 == "-" } }
    nonisolated static func posterURL(_ id: String) -> URL { cacheURL("chat-poster-\(safe(id)).jpg") }
    nonisolated static func videoURL(_ file: ChatAttachedFile) -> URL {
        cacheURL("chat-video-\(safe(file.attachmentId)).\(ChatVideo.cacheExtension(for: file.name))")
    }
    nonisolated static func log(_ s: String) { print("[ClaudeTab] \(s)") }

    /// The poster on disk, if there is one (a bad one is logged and removed so it is made again).
    nonisolated private static func readPoster(_ url: URL) -> UIImage? {
        guard FileManager.default.fileExists(atPath: url.path) else { return nil }
        do {
            if let img = UIImage(data: try Data(contentsOf: url)) { return img }
            log("video poster \(url.lastPathComponent) is unreadable; removing it")
            do { try FileManager.default.removeItem(at: url) } catch { log("could not remove \(url.lastPathComponent): \(error)") }
        } catch { log("could not read video poster \(url.lastPathComponent): \(error)") }
        return nil
    }
    nonisolated private static func writePoster(_ img: UIImage, to url: URL) {
        guard let jpg = img.jpegData(compressionQuality: 0.8) else { log("could not encode video poster \(url.lastPathComponent)"); return }
        do { try jpg.write(to: url, options: .atomic) } catch { log("could not save video poster \(url.lastPathComponent): \(error)") }
    }
    nonisolated private static func makePoster(of url: URL) async -> UIImage? {
        guard let cg = await VideoPrep.poster(of: url, maxSide: 480) else { log("no picture could be taken from \(url.lastPathComponent)"); return nil }
        return UIImage(cgImage: cg)
    }

    /// A video's picture kept in memory, and on disk off the main thread (the composer's poster when this phone sent it,
    /// so its sender never downloads it back).
    func keepPoster(_ img: UIImage, for attachmentId: String) {
        images.setObject(img, forKey: ("poster-" + attachmentId) as NSString)
        posterMisses[attachmentId] = nil
        let url = Self.posterURL(attachmentId)
        Task.detached(priority: .utility) { Self.writePoster(img, to: url) }
    }

    /// A video's first picture (`VideoPrep.poster`, a frame 10% in) for the transcript: memory, then disk, then the video.
    /// The video is fetched for it only if it is small enough (`ChatVideo.fetchesPosterByItself`), at most
    /// `ChatVideo.posterFetchesAtOnce` at a time (a screen of video tiles must not start a download each), and not again
    /// for `ChatVideo.posterRetryAfter` after one failed (a tile scrolling back into view would re-download for ever).
    /// `fetch` (a tap) skips all three. nil if it cannot be had; the tile then shows the play mark on a plain ground.
    public func videoPoster(thread: String, file: ChatAttachedFile, fetch: Bool = false) async -> UIImage? {
        let id = file.attachmentId
        let key = ("poster-" + id) as NSString
        if let hit = images.object(forKey: key) { return hit }
        let posterURL = Self.posterURL(id), videoURL = Self.videoURL(file)
        let (onDisk, haveVideo) = await Task.detached(priority: .userInitiated) {
            (Self.readPoster(posterURL), FileManager.default.fileExists(atPath: videoURL.path))
        }.value
        if let onDisk { images.setObject(onDisk, forKey: key); return onDisk }
        var gated = false
        if !haveVideo && !fetch {
            guard ChatVideo.fetchesPosterByItself(sizeBytes: file.sizeBytes) else { return nil }
            if let at = posterMisses[id], !ChatVideo.mayRetryPoster(failedAt: at, now: Date()) { return nil }
            await posterGate.enter()
            gated = true
        }
        defer { if gated { posterGate.leave() } }
        if gated, Task.isCancelled { return nil }          // scrolled away while waiting its turn
        if let hit = images.object(forKey: key) { return hit }   // another tile made it meanwhile
        guard let url = await videoFile(thread: thread, file: file) else { return nil }
        guard let img = await Task.detached(priority: .userInitiated, operation: { await Self.makePoster(of: url) }).value else {
            posterMisses[id] = Date()
            return nil
        }
        images.setObject(img, forKey: key)
        posterMisses[id] = nil
        await Task.detached(priority: .utility) { Self.writePoster(img, to: posterURL) }.value
        return img
    }

    /// The video as a local file to play (and to take its picture from): the cached copy, else read back from the server
    /// in pieces STRAIGHT TO A FILE (`ChatAPI.downloadAttachment`, never held whole in memory), off the main thread, under
    /// its video extension (AVFoundation goes by it; the servers keep `.bin`). One download however many ask. nil if it
    /// cannot be had (logged, and remembered so tiles do not retry it at once).
    public func videoFile(thread: String, file: ChatAttachedFile) async -> URL? {
        let id = file.attachmentId
        if let running = videoLoads[id] { return await running.value }
        let url = Self.videoURL(file)
        let api = self.api
        let task = Task.detached(priority: .utility) { () -> URL? in
            if FileManager.default.fileExists(atPath: url.path) { return url }
            do {
                try await api.downloadAttachment(thread: thread, attachment: id, to: url)
                return url
            } catch {
                Self.log("video \(id) could not be read back: \(error)")
                return nil
            }
        }
        videoLoads[id] = task
        let out = await task.value
        videoLoads[id] = nil
        if out == nil { posterMisses[id] = Date() }
        return out
    }

    // MARK: files the assistant showed (claude_tab `show_file`)

    /// Where a shown file is kept on the phone: Caches/chat-shown-<id>/<its own name>, so QuickLook's title and the share
    /// sheet (Save to Files, Mail, AirDrop...) carry the real name and extension, not an id.
    nonisolated static func shownFileURL(_ file: ChatAttachedFile) -> URL {
        var name = file.name.replacingOccurrences(of: "/", with: "-").trimmingCharacters(in: .whitespacesAndNewlines)
        while name.hasPrefix(".") { name.removeFirst() }
        if name.isEmpty { name = "file" }
        return cacheURL("chat-shown-\(safe(file.attachmentId))").appendingPathComponent(name)
    }

    /// A shown picture or file as a local file to open and share: the cached copy, else read back in pieces straight to a
    /// file (`ChatAPI.downloadAttachment`), off the main thread. One download however many ask. nil if it cannot be had
    /// (logged). The tile asks up front, so a long-press has something to share at once.
    public func shownFile(thread: String, file: ChatAttachedFile) async -> URL? {
        let id = "shown-" + file.attachmentId
        if let running = videoLoads[id] { return await running.value }
        let url = Self.shownFileURL(file)
        let api = self.api
        let task = Task.detached(priority: .utility) { () -> URL? in
            if FileManager.default.fileExists(atPath: url.path) { return url }
            do {
                try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
                try await api.downloadAttachment(thread: thread, attachment: file.attachmentId, to: url)
                return url
            } catch {
                Self.log("shown file \(file.attachmentId) could not be read back: \(error)")
                return nil
            }
        }
        videoLoads[id] = task
        let out = await task.value
        videoLoads[id] = nil
        return out
    }

    // MARK: foreground

    public func foreground() async {
        Task.detached(priority: .utility) { ChatOutbox.sweep() }      // big picked files are not kept past `keepFor`
        await refreshList()
        if state.openThreadId != nil { await reload() } else { await ensureOneTab() }
    }
}
#endif
