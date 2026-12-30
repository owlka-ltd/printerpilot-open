import Foundation

// AI SEARCH: describe what you want; the AI shows a varied spread; you point at one; it finds ones close to that.
//
// THE SHAPE. The phone does no searching and reads no website. It asks the customer's own Mac (`POST /v1/ask/ai-search`),
// whose AI judges candidates from a search index the Mac holds, and shows the answer:
//   STAGE 1 (spread): a deliberately varied set, each with how it differs, an overview, and sometimes one question when the
//   request was ambiguous. The customer looks, and can open any result on its own site.
//   STAGE 2 (close): "More like this" on one result asks the AI for a TIGHT set near it (`/similar`), with what "close"
//   meant for that pick. The first list stays on screen while that is prepared.
// The AI works from real index entries only; the hub drops any id it made up. Titles, links and figures shown are the
// index's, never the AI's.
//
// THE HONEST LABEL. "AI picked these" is shown ONLY for an answer whose `curated` is true. Anything else (no AI set up, an
// empty index, nothing matching, the Mac unreachable) becomes `.plain`: the customer's own words searched on both sites, with
// a sentence on top saying why the AI did not choose. There is no path that shows an uncurated list as chosen.

struct AISearchSpread: Equatable {
    var description: String
    var items: [AISearchItem]
    var overview: String
    /// The AI asking, at most once, which reading of an ambiguous request was meant. Empty when it had no doubt.
    var question: String
    var indexInfo: AISearchIndexInfo?
}

struct AISearchClose: Equatable {
    var chosen: AISearchItem
    /// Empty, with `reason`, when the AI could not find anything close.
    var items: [AISearchItem]
    var overview: String
    var reason: String
}

struct PlainResults: Equatable {
    /// The words the plain two-tab results are searched with: the customer's own.
    var terms: String
    /// Why the AI did not choose, shown above the results.
    var reason: String
}

/// The AI could not choose, so the Mac's own index was searched by keyword. Not a shortlist and never labelled as one.
struct KeywordResults: Equatable {
    /// The words searched (subject words from the customer's sentence), never the sentence.
    var terms: [String]
    var items: [AISearchItem]
    /// Why the AI did not choose, in the hub's words.
    var reason: String
    /// The sites the index holds (raw names, e.g. "makerworld"). Only these were searched.
    var searched: [String]
}

enum AISearchPhase: Equatable {
    case idle
    case working(String)
    case spread(AISearchSpread)
    case close(AISearchSpread, AISearchClose)
    case keyword(KeywordResults)
    case plain(PlainResults)
    /// The agentic, streamed search (`AISearchLive.swift`). What `start` runs.
    case live(AISearchLive)
}

@MainActor
final class AISearchModel: ObservableObject {
    @Published private(set) var phase: AISearchPhase = .idle
    /// While stage 2 is being prepared: whose "close ones" are being looked for. The spread stays on screen meanwhile.
    @Published private(set) var closingTitle: String?
    /// A stage-2 failure sentence shown under the spread, which stays where it is.
    @Published private(set) var closeProblem: String?

    /// Past searches, newest first (the hub keeps them). Shown under the box when the sheet is idle.
    @Published private(set) var past: [AISearchPast] = []
    /// The id being opened, so its row can show it is working.
    @Published private(set) var openingPast: String?
    /// Why a past search could not be opened or deleted.
    @Published private(set) var pastProblem: String?

    private let hubProvider: () -> HubAPI?
    private var task: Task<Void, Never>?
    /// Which task `task` is. A finishing task clears the handle ONLY if it is still the current one: a cancelled task's
    /// tail must not clear its successor's handle, which would make the successor uncancellable.
    private var taskToken = UUID()

    init(hubProvider: @escaping () -> HubAPI?) { self.hubProvider = hubProvider }

    static func cleaned(_ raw: String) -> String? {
        let t = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        return t.isEmpty ? nil : t
    }

    func start(_ raw: String) {
        guard let description = Self.cleaned(raw), task == nil else { return }
        let token = UUID()
        taskToken = token
        task = Task { [weak self] in
            await self?.runLive(description)
            self?.finish(token)
        }
    }

    /// Reads the hub's list of past searches. A failure leaves the list as it was: history is a convenience, never a blocker.
    func loadPast() async {
        guard let hub = hubProvider() else { return }
        if let rows = try? await hub.aiSearchHistory(), !Task.isCancelled { past = rows }
    }

    func openPast(_ id: String) {
        guard task == nil else { return }
        let token = UUID()
        taskToken = token
        task = Task { [weak self] in
            await self?.runOpenPast(id)
            self?.finish(token)
        }
    }

    /// Rebuilds a stored search's results screen (same cards, links and "More like this" as the live one).
    func runOpenPast(_ id: String) async {
        guard let hub = hubProvider() else { pastProblem = "Your Mac isn't connected."; return }
        pastProblem = nil
        openingPast = id
        defer { if !Task.isCancelled { openingPast = nil } }
        do {
            let full = try await hub.aiSearchHistoryEntry(id: id)
            if Task.isCancelled { return }
            phase = .live(AISearchLive.replay(description: full.past.description, events: full.events, finished: full.past.finished))
        } catch {
            if HubError.isCancellation(error) || Task.isCancelled { return }
            if case HubError.notFound = error { pastProblem = "That search is no longer on your Mac."; past.removeAll { $0.id == id } }
            else { pastProblem = Self.sentence(error) }
        }
    }

    func deletePast(_ id: String) {
        let kept = past
        past.removeAll { $0.id == id }
        Task { [weak self] in
            guard let self, let hub = self.hubProvider() else { return }
            do { try await hub.aiSearchHistoryDelete(id: id) }
            catch {
                if case HubError.notFound = error { return }       // already gone is what was asked for
                self.past = kept
                self.pastProblem = Self.sentence(error)
            }
        }
    }

    /// The streamed search. Every event is applied the moment it arrives, so a find is on screen while the run continues.
    /// For a test, or any caller that needs to wait for it.
    func runLive(_ description: String) async {
        var live = AISearchLive(description: description)
        guard let hub = hubProvider() else {
            live.stage = .failed("Your Mac isn't connected, so the AI can't be asked.")
            phase = .live(live)
            return
        }
        phase = .live(live)
        do {
            for try await payload in hub.aiSearchStream(description: description) {
                if Task.isCancelled { return }
                live.apply(AISearchEvent.parse(payload))
                phase = .live(live)
            }
            if Task.isCancelled { return }
            live.streamEnded(note: "The connection to your Mac ended before the search was finished.")
        } catch {
            if HubError.isCancellation(error) || Task.isCancelled { return }
            let words = Self.refusal(error)
            if live.finds.isEmpty && live.summary == nil { live.stage = .failed(words) } else { live.streamEnded(note: words) }
        }
        phase = .live(live)
    }

    /// The sentence for a search the hub would not run or could not finish. The hub's own words, EXCEPT a 429, which is a
    /// number to the customer: it means a search is already running.
    static func refusal(_ error: Error) -> String {
        if case HubError.server(let status, let message) = error {
            if status == 429 { return "A search is already running on your Mac. Wait for it to finish, then search again." }
            return message
        }
        return sentence(error)
    }

    /// "Stop looking": ends the stream (the hub stops searching) and keeps what was found, marked as partial. With nothing found
    /// there is nothing to keep, so it is the same as starting over.
    func stop() {
        task?.cancel()
        task = nil
        guard case .live(var live) = phase, live.isRunning, !live.finds.isEmpty else { return reset() }
        live.streamEnded(note: "You stopped it.")
        phase = .live(live)
    }

    func findSimilar(to item: AISearchItem) {
        if case .live(let live) = phase {
            guard !live.isRunning, task == nil else { return }
            let token = UUID()
            taskToken = token
            task = Task { [weak self] in
                await self?.runSimilarLive(live, item)
                self?.finish(token)
            }
            return
        }
        guard case .spread(let spread) = phase, task == nil else { return }
        let token = UUID()
        taskToken = token
        task = Task { [weak self] in
            await self?.runSimilar(spread, item)
            self?.finish(token)
        }
    }

    /// How many searches have wound up. Lets a test wait for "that one has finished" rather than guess with a clock.
    private(set) var finishedCount = 0

    private func finish(_ token: UUID) {
        finishedCount += 1
        if taskToken == token { task = nil }
    }

    func backToSpread() {
        if case .close(let spread, _) = phase { phase = .spread(spread) }
    }

    func reset() {
        task?.cancel()
        task = nil
        closingTitle = nil
        closeProblem = nil
        phase = .idle
    }

    func cancel() { task?.cancel(); task = nil }

    /// Stage 1. For a test, or any caller that needs to wait for it.
    func run(_ description: String) async {
        guard let hub = hubProvider() else {
            return fallback(description, "Your Mac isn't connected, so the AI can't be asked.")
        }
        phase = .working("Choosing a varied set from the search index…")
        do {
            let a = try await hub.askAISearch(description: description)
            if Task.isCancelled { return }
            if !a.curated, a.keyword == true {
                phase = .keyword(KeywordResults(terms: a.terms ?? SearchKeywords.extract(description), items: a.picks ?? [],
                                                reason: Self.nonEmpty(a.reason) ?? "The AI did not choose anything.",
                                                searched: a.searched ?? []))
                return
            }
            guard a.curated, let picks = a.picks, !picks.isEmpty else {
                return fallback(description, Self.nonEmpty(a.reason) ?? "The AI did not choose anything.")
            }
            phase = .spread(AISearchSpread(description: description, items: picks, overview: a.overview ?? "",
                                           question: a.question ?? "", indexInfo: a.index))
        } catch {
            if HubError.isCancellation(error) || Task.isCancelled { return }
            fallback(description, Self.sentence(error))
        }
    }

    /// "More like this" on a streamed result. The results on screen stay exactly where they are whatever happens: a refusal or an
    /// empty answer becomes a sentence under them, never a blank screen and never "that does not exist".
    func runSimilarLive(_ live: AISearchLive, _ item: AISearchItem) async {
        guard let hub = hubProvider() else { closeProblem = "Your Mac isn't connected."; return }
        closeProblem = nil
        closingTitle = item.title
        defer { if !Task.isCancelled { closingTitle = nil } }
        do {
            let a = try await hub.askAISearchSimilar(description: live.description, id: item.id)
            if Task.isCancelled { return }
            guard a.curated, let picks = a.picks, !picks.isEmpty else {
                closeProblem = Self.nonEmpty(a.reason) ?? Self.noSimilar
                return
            }
            var l = live
            l.similar = AISearchClose(chosen: item, items: picks, overview: a.overview ?? "", reason: "")
            phase = .live(l)
        } catch {
            if HubError.isCancellation(error) || Task.isCancelled { return }
            if case HubError.server(404, _) = error { closeProblem = Self.noSimilar } else { closeProblem = Self.sentence(error) }
        }
    }

    static let noSimilar = "I couldn't find more like that one just now. The results above are still good."

    /// Stage 2.
    func runSimilar(_ spread: AISearchSpread, _ item: AISearchItem) async {
        guard let hub = hubProvider() else { closeProblem = "Your Mac isn't connected."; return }
        closeProblem = nil
        closingTitle = item.title
        // A cancelled search (reset, or the sheet closing) has already cleared this itself; it must not clear a NEWER one's.
        defer { if !Task.isCancelled { closingTitle = nil } }
        do {
            let a = try await hub.askAISearchSimilar(description: spread.description, id: item.id)
            if Task.isCancelled { return }
            guard a.curated, let picks = a.picks, !picks.isEmpty else {
                closeProblem = Self.nonEmpty(a.reason) ?? "The AI did not find anything close to that one."
                return
            }
            phase = .close(spread, AISearchClose(chosen: item, items: picks, overview: a.overview ?? "", reason: ""))
        } catch {
            if HubError.isCancellation(error) || Task.isCancelled { return }
            closeProblem = Self.sentence(error)
        }
    }

    private func fallback(_ description: String, _ reason: String) {
        // The sites' own boxes are keyword boxes: a sentence in one finds nothing (Printables: "No items found"). Subject words only.
        phase = .plain(PlainResults(terms: SearchKeywords.terms(description), reason: reason))
    }

    private static func nonEmpty(_ s: String?) -> String? { (s?.isEmpty == false) ? s : nil }

    static func sentence(_ error: Error) -> String {
        (error as? HubError)?.message ?? error.localizedDescription
    }
}

extension AISearchItem {
    var modelSite: ModelSite { ModelSite(rawValue: site) ?? .printables }
    var link: URL? { URL(string: url) }

    /// "1.6K likes · 16.2K downloads", or nil when the index has neither.
    var figures: String? {
        let parts = [likes.map { "\(Self.short($0)) likes" }, downloads.map { "\(Self.short($0)) downloads" }].compactMap { $0 }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    static func short(_ n: Int) -> String {
        n >= 1000 ? String(format: "%.1fK", Double(n) / 1000) : "\(n)"
    }
}
