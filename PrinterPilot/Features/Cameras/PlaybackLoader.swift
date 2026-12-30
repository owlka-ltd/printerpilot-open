import Foundation

/// Loads a printer's recordings and the frame index of the selected one, and tracks the
/// scrub position. UI-free so it can be tested against MockHub.
///
/// The camera is ONE view whose timeline's right-hand edge is now. `isLive` says whether the
/// handle is at that edge (show the live stream) or somewhere in the recorded past.
@MainActor
final class PlaybackLoader: ObservableObject {
    enum Phase: Equatable { case loading, ready, empty, failed(String) }

    @Published private(set) var phase: Phase = .loading
    /// Whether the failure card may offer "Try again". False when the failure is a size or a transport limit: the same
    /// request would fail the same way, so the button would be a lie.
    @Published private(set) var failureCanRetry = true
    @Published private(set) var recordings: [Recording] = []
    @Published private(set) var selected: Recording?
    @Published private(set) var model: PlaybackModel?
    @Published var selectedIndex = 0
    @Published var isScrubbing = false
    /// True while the handle sits at "now": the live stream is what is on screen.
    @Published private(set) var isLive = true

    private let openedWith: HubAPI
    /// The connection at the moment of each load (review B2): recordings stopped loading after a home/away switch because the
    /// loader kept the hub it was opened with. nil keeps that hub.
    private let hubProvider: (@MainActor () -> HubAPI?)?
    private var hub: HubAPI { hubProvider?() ?? openedWith }
    private let printerId: String
    private let preferredJobId: String?
    private let openAtProblem: Bool
    private var refreshTask: Task<Void, Never>?
    /// How often a still-recording print is asked for its new end. A parameter so a test need not wait 15 s.
    private let refreshEvery: UInt64
    /// When set, the hub thins the index to this many evenly spaced frames (a card's timeline needs a few hundred, not
    /// the thousands a long print records). Nil asks for every frame, as the full-screen camera does.
    private let maxFrames: Int?

    init(hub: HubAPI, hubProvider: (@MainActor () -> HubAPI?)? = nil, printerId: String, preferredJobId: String? = nil,
         openAtProblem: Bool = false, refreshEvery: UInt64 = 15_000_000_000, maxFrames: Int? = nil) {
        self.refreshEvery = refreshEvery
        self.maxFrames = maxFrames
        self.openedWith = hub
        self.hubProvider = hubProvider
        self.printerId = printerId
        self.preferredJobId = preferredJobId
        self.openAtProblem = openAtProblem
    }

    var currentEntry: IndexEntry? {
        guard let m = model, m.entries.indices.contains(selectedIndex) else { return nil }
        return m.entries[selectedIndex]
    }

    func load() async {
        phase = .loading
        do {
            try PictureFaultInjection.failRecordingIfAsked(printerId: printerId)
            let list = try await hub.recordings(printerId: printerId).sorted { $0.startedAt > $1.startedAt }
            recordings = list
            guard !list.isEmpty else { phase = .empty; return }
            let pick = list.first { $0.jobId == preferredJobId }
                ?? list.first { $0.endedAt == nil }
                ?? list[0]
            // Opened from History for a particular print: start in the past, at that print.
            await select(pick, live: preferredJobId == nil)
        } catch {
            fail(error)
        }
    }

    private func fail(_ error: Error) {
        failureCanRetry = (error as? HubError)?.retryCanHelp ?? true
        phase = .failed(HubStore.describe(error))
    }

    /// - Parameter live: whether to land on "now". Only an in-progress recording has a "now".
    func select(_ recording: Recording, live: Bool? = nil) async {
        selected = recording
        do {
            let entries: [IndexEntry]
            // OPEN FAST, THEN FILL IN. A long print's whole index is thousands of entries (the SV08's was 11,270 = 2.7 MB, paged
            // over the relay) and the screen sat on a spinner until all of it arrived. A thinned index (first and last frame always
            // kept) is ~25x smaller and is all the scrubber can draw; the full one replaces it below without moving the handle.
            var thinFirst = false
            if let maxFrames { entries = try await hub.recordingIndex(jobId: recording.jobId, maxFrames: maxFrames) }
            else if let thin = try? await hub.recordingIndex(jobId: recording.jobId, maxFrames: Self.firstPaintFrames),
                    !thin.isEmpty {
                entries = thin
                thinFirst = thin.count >= Self.firstPaintFrames   // fewer means the thinned answer already IS everything
            } else { entries = try await hub.recordingIndex(jobId: recording.jobId) }
            // Built off the main thread (see `PlaybackModel`). A screen closed, or another recording picked, while it was
            // being built gets nothing: the answer is for a screen that has moved on.
            let m = await PlaybackModel.make(entries: entries, flags: recording.flags)
            guard !Task.isCancelled, selected?.jobId == recording.jobId else { return }
            model = m
            if m.isEmpty {
                phase = .empty
                return
            }
            let nowWanted = live ?? (recording.endedAt == nil)
            if nowWanted {
                selectedIndex = m.entries.count - 1      // newest frame
            } else if openAtProblem, let i = m.indexOfFirstProblem() {
                selectedIndex = i
            } else if recording.endedAt == nil || !openAtProblem {
                selectedIndex = m.entries.count - 1
            } else {
                selectedIndex = 0
            }
            isLive = nowWanted || (recording.endedAt == nil && selectedIndex == m.entries.count - 1)
            phase = .ready
            if thinFirst { await fillInFullIndex(for: recording) }
            startRefreshIfLive(recording)
        } catch {
            fail(error)
        }
    }

    /// How many evenly spaced frames the first paint asks for.
    static let firstPaintFrames = 400

    /// Replaces the thinned first-paint index with the whole one, keeping the handle on the same picture. A failure
    /// leaves the thinned index in place: coarser, never broken.
    private func fillInFullIndex(for recording: Recording) async {
        guard let full = try? await hub.recordingIndex(jobId: recording.jobId), !full.isEmpty,
              selected?.jobId == recording.jobId, !Task.isCancelled else { return }
        let m = await PlaybackModel.make(entries: full, flags: recording.flags)
        guard selected?.jobId == recording.jobId, !Task.isCancelled else { return }
        let wasLive = isLive
        let anchor = currentEntry?.at
        model = m
        selectedIndex = (wasLive || anchor == nil) ? m.entries.count - 1 : m.nearestIndex(to: anchor!)
    }

    // MARK: Moves

    /// Every move goes through here. Landing on the newest frame of an in-progress recording IS
    /// "now", so the handle snaps to live; anywhere else is the past.
    private func place(_ i: Int) {
        guard let m = model else { return }
        selectedIndex = min(max(i, 0), m.entries.count - 1)
        isLive = selected?.endedAt == nil && selectedIndex == m.entries.count - 1
    }

    func jump(toFraction f: Double) { if let m = model { place(m.index(atFraction: f)) } }

    func jumpToFirstProblem() {
        if let m = model, let i = m.indexOfFirstProblem() { place(i) }
    }

    @discardableResult
    func jump(toLayer layer: Int) -> Bool {
        guard let m = model, let i = m.index(forLayer: layer) else { return false }
        place(i)
        return true
    }

    func jump(to flag: Recording.Flag) {
        if let m = model { place(m.nearestIndex(to: flag.at)) }
    }

    func step(_ delta: Int) { place(selectedIndex + delta) }

    /// Back to the right-hand edge. If a print is running, that is its newest frame; if not, the
    /// live picture simply takes over.
    func backToLive() async {
        if let running = recordings.first(where: { $0.endedAt == nil }), running.jobId != selected?.jobId {
            await select(running, live: true)
        } else if let m = model {
            selectedIndex = m.entries.count - 1
        }
        isLive = true
    }

    /// The card's timeline: letting go goes back to now (the full-screen camera stays where the finger lifted).
    func releaseToLive() async {
        isScrubbing = false
        await backToLive()
    }

    // MARK: Live refresh of an in-progress recording

    private func startRefreshIfLive(_ r: Recording) {
        refreshTask?.cancel()
        guard r.endedAt == nil else { return }
        let every = refreshEvery
        refreshTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: every)
                await self?.refreshIndex()
            }
        }
    }

    func stop() { refreshTask?.cancel(); refreshTask = nil }

    private func refreshIndex() async {
        guard let r = selected, !isScrubbing, let old = model, let last = old.entries.last,
              let tail = try? await hub.recordingIndex(jobId: r.jobId, since: last.at) else { return }
        // Only the new end was fetched (over the relay the whole index of a long print is several answers every 15 s).
        // The merge and the rebuild run off the main thread; nothing is applied if the screen moved on meanwhile.
        let fresh = tail.filter { $0.at > last.at }
        guard !fresh.isEmpty else { return }
        let m = await PlaybackModel.make(entries: old.entries + fresh, flags: r.flags)
        guard !Task.isCancelled, !m.isEmpty, selected?.jobId == r.jobId, !isScrubbing,
              model?.entries.count == old.entries.count, model?.end == old.end else { return }
        let followLatest = selectedIndex >= old.entries.count - 1
        let anchor = currentEntry?.at
        model = m
        selectedIndex = (followLatest || isLive) ? m.entries.count - 1 : (anchor.map { m.nearestIndex(to: $0) } ?? 0)
    }

    deinit { refreshTask?.cancel() }
}
