import Foundation

// AI SEARCH, LIVE. A few searches are planned, run and judged in steps, and good finds are shown as they are found.
//
// The hub (`POST /v1/ask/ai-search/stream`, docs/HUB-API-CONTRACT.md) plans queries, runs them through each site's own
// search, and emits one server-sent event per step. This file is the phone's reading of those events and nothing else: no
// searching, no ranking, no padding. The summary is the hub's and is shown exactly as long as the hub made it.

/// One event of the stream, parsed from its JSON payload. Types the phone does not know become `.unknown` and are ignored, so a
/// newer hub that adds an event cannot break an older phone.
enum AISearchEvent: Equatable {
    case started(sites: [String])
    case plan(round: Int, queries: [String])
    case find(AISearchItem, n: Int)
    case searched(query: String, site: String, searchesDone: Int, finds: Int)
    case siteUnavailable(site: String, reason: String, kind: String)
    case warning(String)
    case error(String, fix: String)
    case concluding(finds: Int, reason: String)
    case summary(picks: [AISearchItem], overview: String, rankedBy: String, of: Int)
    case done(stoppedBecause: String)
    /// Synthesised by the RELAY client only (`RelayHubClient.aiSearchStream`), never sent by a hub. It says: this search's results
    /// arrive together, not one at a time, so the screen must not claim to be still looking. See `AISearchEvent.runEvents`.
    case answeredAtOnce
    case unknown

    static func parse(_ data: Data) -> AISearchEvent {
        guard let o = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any], let type = o["type"] as? String else { return .unknown }
        func str(_ k: String) -> String { (o[k] as? String) ?? "" }
        func int(_ k: String) -> Int { (o[k] as? Int) ?? 0 }
        func item(_ any: Any?) -> AISearchItem? {
            guard let d = any as? [String: Any], let raw = try? JSONSerialization.data(withJSONObject: d) else { return nil }
            return try? HubCoding.decode(AISearchItem.self, from: raw)
        }
        switch type {
        case "started": return .started(sites: (o["sites"] as? [String]) ?? [])
        case "plan": return .plan(round: int("round"), queries: (o["queries"] as? [String]) ?? [])
        case "find":
            guard let it = item(o["item"]) else { return .unknown }
            return .find(it, n: int("n"))
        case "searched": return .searched(query: str("query"), site: str("site"), searchesDone: int("searches_done"), finds: int("finds"))
        case "site_unavailable": return .siteUnavailable(site: str("site"), reason: str("reason"), kind: str("kind"))
        case "warning": return .warning(str("reason"))
        case "error": return .error(str("reason"), fix: str("fix"))
        case "concluding": return .concluding(finds: int("finds"), reason: str("reason"))
        case "summary":
            let picks = ((o["picks"] as? [Any]) ?? []).compactMap(item)
            return .summary(picks: picks, overview: str("overview"), rankedBy: str("ranked_by"), of: int("of"))
        case "done": return .done(stoppedBecause: str("stopped_because"))
        case "answered_at_once": return .answeredAtOnce
        default: return .unknown
        }
    }
}

/// A site the hub could not search, in the hub's own sentence.
struct AISearchSiteProblem: Equatable {
    var site: String
    var reason: String
    var kind: String

    var sentence: String {
        let name = ModelSite(rawValue: site)?.title ?? site
        return reason.isEmpty ? "\(name) did not answer." : "\(name) did not answer. \(reason)"
    }
}

/// The hub's final pick across every search and both sites. `picks` is exactly what the hub sent: never padded to ten.
struct AISearchSummary: Equatable {
    var picks: [AISearchItem]
    var overview: String
    var rankedBy: String
    /// How many finds it chose from.
    var of: Int
}

struct AISearchLive: Equatable {
    enum Stage: Equatable {
        /// Searching. More finds may arrive. A partial list.
        case looking
        /// Searching is over; the hub is choosing the best from everything found. Not yet the answer.
        case choosing
        /// The summary has arrived (or the run ended). The answer.
        case finished
        /// The run ended without a summary: the connection dropped, or the customer stopped it. The words say which.
        case interrupted(String)
        /// Nothing was searched: the hub refused, or the AI could not plan. The hub's words.
        case failed(String)
    }

    var description: String
    var stage: Stage = .looking
    /// In the order they arrived, which is the order the hub judged them.
    var finds: [AISearchItem] = []
    var summary: AISearchSummary?
    var siteProblems: [AISearchSiteProblem] = []
    var searchesDone = 0
    var queries: [String] = []
    var sawAnyEvent = false
    /// "More like this" for one result: a tight set near it, shown under the results, which stay where they are.
    var similar: AISearchClose?
    /// Sets of results the AI could not judge (the hub's `warning`), with its sentence. A run where every set fails to judge
    /// otherwise looks like "nothing matched", which is false: nothing was looked at.
    var unjudged = 0
    var unjudgedReason = ""
    /// True when this search is ONE answer rather than a live stream (the relay route). Everything the screen says that
    /// implies "still looking" is replaced when this is set.
    var arrivesAllAtOnce = false

    /// The one sentence the customer gets when the search is not live. Plain words, no mention of how it travels.
    static let allAtOnceNote = "You're away from your Mac's Wi-Fi, so the results all arrive together when the search is done, not one at a time."

    init(description: String) { self.description = description }

    mutating func apply(_ e: AISearchEvent) {
        if case .unknown = e { return }
        sawAnyEvent = true
        switch e {
        case .started, .unknown: break
        case .answeredAtOnce: arrivesAllAtOnce = true
        case .warning(let reason):
            unjudged += 1
            if !reason.isEmpty { unjudgedReason = reason }
        case .plan(_, let qs):
            for q in qs where !queries.contains(q) { queries.append(q) }
        case .find(let item, _):
            if !finds.contains(where: { $0.id == item.id }) { finds.append(item) }
        case .searched(_, _, let done, _):
            searchesDone = max(searchesDone, done)
        case .siteUnavailable(let site, let reason, let kind):
            // One sentence per site: a second report from the same site replaces the first.
            siteProblems.removeAll { $0.site == site }
            siteProblems.append(AISearchSiteProblem(site: site, reason: reason, kind: kind))
        case .error(let reason, let fix):
            // `fix` is where the hub puts what to do next, and for an out-of-allowance refusal, when it comes back.
            let base = reason.isEmpty ? "The AI did not answer, so nothing was searched." : reason
            stage = .failed(fix.isEmpty ? base : "\(base) \(fix)")
        case .concluding:
            if stage == .looking { stage = .choosing }
        case .summary(let picks, let overview, let rankedBy, let of):
            summary = AISearchSummary(picks: picks, overview: overview, rankedBy: rankedBy, of: of)
            stage = .finished
        case .done:
            if stage == .looking || stage == .choosing { stage = .finished }
        }
    }

    /// The stream ended. If the hub never said it was done, what is on screen is a partial answer and must say so.
    mutating func streamEnded(note: String) {
        switch stage {
        case .looking, .choosing: stage = .interrupted(note)
        default: break
        }
    }

    var isRunning: Bool { stage == .looking || stage == .choosing }

    // MARK: What the screen says. The view renders these and invents no words of its own for the state.

    /// The line at the top of the results. Different for every stage, so a partial list can never read as the answer.
    var headline: String {
        switch stage {
        case .looking:
            // One answer is on its way, nothing is arriving piece by piece: say we are waiting, not that we are finding.
            if arrivesAllAtOnce { return "Searching…" }
            return finds.isEmpty ? "Looking… nothing good yet."
                : "Still looking. \(finds.count) good \(finds.count == 1 ? "one" : "ones") so far."
        case .choosing:
            return "Done looking. Choosing the best of the \(finds.count) I found…"
        case .finished:
            if arrivesAllAtOnce, let s = summary, !s.picks.isEmpty { return "Here are the best \(s.picks.count) of \(max(s.of, finds.count))." }
            guard let s = summary else { return finds.isEmpty ? "Finished. I found nothing worth showing." : "Finished. Here is everything I found." }
            // No picks with an overview: the overview is the hub's own account (nothing matched, or it could not tell), so the
            // headline claims no result of its own.
            if s.picks.isEmpty { return s.overview.isEmpty ? "Finished. I found nothing worth showing." : "The search is over. Read below." }
            return "Finished. The best \(s.picks.count) of \(max(s.of, finds.count))."
        case .interrupted(let why):
            return "I did not finish. \(why) This is only part of what I found."
        case .failed(let why):
            return why
        }
    }

    /// The label on the button that ends a search in progress.
    var stopLabel: String { arrivesAllAtOnce ? "Stop" : "Stop looking" }

    /// True only while more may still arrive: a spinner means "not the answer yet".
    var showsSpinner: Bool { isRunning }

    /// What the list of finds is called. While looking it is explicitly provisional.
    var findsTitle: String {
        switch stage {
        case .looking: return arrivesAllAtOnce ? "Found" : "Found so far (still looking)"
        case .choosing: return "Everything found"
        case .finished: return summary?.picks.isEmpty == false ? "Also found" : "Everything found"
        case .interrupted: return "Found before it stopped"
        case .failed: return "Found before it stopped"
        }
    }

    /// The finds shown in the list under the summary: once a summary exists, the ones it did not pick.
    var otherFinds: [AISearchItem] {
        guard let s = summary else { return finds }
        let picked = Set(s.picks.map(\.id))
        return finds.filter { !picked.contains($0.id) }
    }

    /// The sentence that says this search is not live, or nil when it is.
    var allAtOnceSentence: String? { arrivesAllAtOnce ? Self.allAtOnceNote : nil }

    var siteSentences: [String] { siteProblems.map(\.sentence) }

    /// The hub's sentence about results the AI could not judge, with how many, or nil when there were none.
    var unjudgedSentence: String? {
        guard unjudged > 0 else { return nil }
        let base = unjudgedReason.isEmpty ? "The AI could not judge one set of results, so that set was skipped." : unjudgedReason
        return unjudged > 1 ? "\(base) (\(unjudged) sets in all.)" : base
    }
}

extension AISearchEvent {
    /// The relay carries one answer per request and cannot hold a stream open, so a search over it is `POST /v1/ask/ai-search/run`:
    /// the hub runs the SAME agentic search the stream does (same loop, same courtesy toward the sites) to the end and answers
    /// `{"events": [...]}` in the stream's own wire form. This turns that into the payloads the screen already parses, in order.
    /// Nothing is invented here: every event is the hub's. Only the leading `answered_at_once` (added by the caller) is the phone's.
    static func runEvents(from body: Data) throws -> [Data] {
        guard let o = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any], let events = o["events"] as? [[String: Any]]
        else { throw HubError.decoding("The search came back in a form the app did not expect.") }
        return events.compactMap { try? JSONSerialization.data(withJSONObject: $0) }
    }
}

extension AISearchLive {
    /// A stored search, rebuilt by feeding its events through the SAME parser and `apply` the live stream uses, so the cards, the
    /// summary and the links cannot differ from the screen the customer saw. A run the hub recorded as cut short (or one with no
    /// `done`) ends as `.interrupted`, which says so: it is only part of what was found.
    static func replay(description: String, events: [Data], finished: Bool) -> AISearchLive {
        var live = AISearchLive(description: description)
        for e in events { live.apply(AISearchEvent.parse(e)) }
        live.streamEnded(note: finished ? "It ended before it said it was done."
                                        : "That search was cut short, for example because the screen was closed.")
        return live
    }
}
