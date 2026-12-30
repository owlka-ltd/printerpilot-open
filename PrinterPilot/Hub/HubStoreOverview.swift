import Foundation
import Observation

/// THE HUB'S ONE ANSWER, held for every screen (redesign, `GET /v1/overview`).
///
/// Observed on its own (Swift Observation), like the per-printer cells: the verdict line and the cards redraw when the
/// ANSWER changes, never because a temperature ticked. Every property is assigned only when it differs.
@MainActor @Observable
final class OverviewState {
    /// The last answer, live or from the last launch (`fromLastLaunch`).
    private(set) var overview: HubOverview?
    /// When this phone received it, by the phone's clock.
    private(set) var receivedAt: Date?
    /// Phone clock minus hub clock at the moment it arrived. Ages are counted with it, so a Mac whose clock is a minute out
    /// does not make every printer look a minute stale (`Freshness.age`).
    private(set) var skew: TimeInterval = 0
    /// The hub answered 404: too old to serve the overview. The app then works "Needs you" out itself, as before.
    private(set) var unsupported = false
    /// The answer on screen came from the cache written by an earlier launch, not from the hub this time.
    private(set) var fromLastLaunch = false
    /// The printers as they were when that answer was kept, for drawing them greyed while the hub cannot be reached.
    private(set) var lastKnownPrinters: [Printer] = []
    /// When the hub last answered anything (a list or this) and when it last failed to.
    private(set) var lastSuccessAt: Date?
    private(set) var lastFailureAt: Date?
    /// When the Mac was first asked something it has not answered. ONLY AN ANSWER ends it (or leaving the screen): a question
    /// that is cancelled, or replaced because the app changed roads, neither ends nor restarts the wait. It used to, and a
    /// silent Mac said "Updating…" for minutes and never "Can't reach your Mac".
    private(set) var waitingSince: Date?
    /// Which road to the Mac this is, counted up at each change and each time the app is left. A question asked before that
    /// says nothing about now, however it ends: a late failure is not this road's, and a late answer is older news.
    @ObservationIgnored private(set) var road = 0

    func apply(_ o: HubOverview, receivedAt now: Date, printers: [Printer]) {
        if overview != o { overview = o }
        receivedAt = now
        let s = now.timeIntervalSince(o.at)
        if abs(s - skew) > 0.5 { skew = s }
        if unsupported { unsupported = false }
        if fromLastLaunch { fromLastLaunch = false }
        if lastKnownPrinters != printers { lastKnownPrinters = printers }
        noteSuccess(at: now)
    }

    func markUnsupported() { if !unsupported { unsupported = true }; if overview != nil { overview = nil } }
    func noteSuccess(at now: Date) { if waitingSince != nil { waitingSince = nil }; lastSuccessAt = now; if lastFailureAt != nil { lastFailureAt = nil } }
    func noteFailure(at now: Date, road asked: Int) {
        guard asked == road else { return }
        if lastFailureAt == nil { lastFailureAt = now }
    }
    func noteAsked(at now: Date) { if waitingSince == nil { waitingSince = now } }
    /// The Mac answered with the printers. Its overview is asked next, so the wait goes on only if one is already out.
    func noteAnswered(at now: Date, stillAsking: Bool) {
        let since = stillAsking ? now : nil
        if waitingSince != since { waitingSince = since }
    }
    /// The same Mac by another road (home network <-> relay). A failure there is not this road's, but the silence goes on.
    func changeRoad() {
        road += 1
        if waitingSince == nil, let f = lastFailureAt { waitingSince = f }
        if lastFailureAt != nil { lastFailureAt = nil }
    }
    /// Leaving the screen: what was waiting or failed then says nothing about the link when the app comes back.
    /// A question still out then usually fails as the app wakes, so it is counted as an earlier road's.
    func pause() { road += 1; if waitingSince != nil { waitingSince = nil }; if lastFailureAt != nil { lastFailureAt = nil } }

    func restore(_ kept: LastKnown) {
        overview = kept.overview
        receivedAt = kept.receivedAt
        skew = kept.skew
        lastKnownPrinters = kept.printers
        fromLastLaunch = true
    }

    func reset() {
        road += 1
        overview = nil; receivedAt = nil; skew = 0; unsupported = false; fromLastLaunch = false
        lastKnownPrinters = []; lastSuccessAt = nil; lastFailureAt = nil; waitingSince = nil
    }

    /// IS THE HUB UNREACHABLE, as far as this phone can tell? True once a look has failed and nothing has succeeded since,
    /// or when the only answer on screen is last launch's. Display only: nothing is cancelled when it flips.
    func hubUnreachable(now: Date, staleAfter: TimeInterval) -> Bool {
        if let f = lastFailureAt {
            return now.timeIntervalSince(f) >= 0 && (lastSuccessAt.map { $0 < f } ?? true)
        }
        if fromLastLaunch, let r = receivedAt { return now.timeIntervalSince(r) > staleAfter }
        return false
    }

    /// THE PHONE'S OWN LINK, kept apart from any printer's: a printer is never blamed for the phone's delay.
    enum Link: Equatable { case current, updating, unreachable }

    /// `current` while the newest answer is under 20 s old. Older: `updating` while a fresh one is being asked for, and
    /// `unreachable` once a look has failed, or has gone 20 s unanswered. The second is DISPLAY ONLY (no request is
    /// cancelled): requests may run 15 minutes, so a silent Mac would otherwise sit on "Updating…". With the app open a
    /// Mac that falls silent is called unreachable within 30 s (10 s to the next look, 20 s unanswered).
    func link(now: Date) -> Link {
        if let f = lastFailureAt, now >= f, lastSuccessAt.map({ $0 < f }) ?? true { return .unreachable }
        guard let receivedAt, now.timeIntervalSince(receivedAt) > Freshness.limitS else { return .current }
        if let w = waitingSince, now.timeIntervalSince(w) > Freshness.limitS { return .unreachable }
        return .updating
    }

    /// A printer's age WHEN THE HUB LAST ANSWERED, both times on the hub's clock. This is what "not connecting" is judged
    /// from. With no answer to judge by (an older hub), the age now.
    func ageAtAnswer(heardAt: Date?, now: Date) -> TimeInterval? {
        guard let at = overview?.at else { return Freshness.age(heardAt: heardAt, now: now, skew: skew) }
        return Freshness.age(heardAt: heardAt, now: at, skew: 0)
    }

    private func sinceAnswer(now: Date) -> TimeInterval { receivedAt.map { max(0, now.timeIntervalSince($0)) } ?? 0 }

    /// The words for one printer, on its page and card.
    func freshnessWords(heardAt: Date?, now: Date) -> (words: String, fine: Bool) {
        guard let age = ageAtAnswer(heardAt: heardAt, now: now) else { return (Freshness.updatedLine(nil), false) }
        if Freshness.of(age: age) == .stale { return (Freshness.updatedLine(age + sinceAnswer(now: now)), false) }
        switch link(now: now) {
        case .current: return (Freshness.updatedLine(age), true)
        case .updating: return ("Updating…", false)
        case .unreachable: return ("Can't reach your Mac", false)
        }
    }

    /// What is on screen about this printer is NOT its news now: it is not connecting, or the phone's own link is behind. Then
    /// `freshnessWords` say so and no green "On track" or "Ready" stands beside them. Never heard at all (an older hub sends
    /// no time) is not this: there is nothing to judge by.
    func isBehind(heardAt: Date?, now: Date) -> Bool {
        Freshness.of(age: ageAtAnswer(heardAt: heardAt, now: now)) == .stale || link(now: now) != .current
    }

    /// The line at the top of Printers, now. `heardAt` gives the newest time known for a row's printer.
    func verdictLine(_ o: HubOverview, now: Date, heardAt: (HubOverview.Row) -> Date?) -> VerdictLine {
        var ages: [String: TimeInterval?] = [:]
        for row in o.printers { ages[row.id] = ageAtAnswer(heardAt: heardAt(row), now: now) }
        let link = link(now: now)
        return VerdictLine.resolve(o, ages: ages, unreachable: link == .unreachable, receivedAt: receivedAt,
                                   sinceAnswer: sinceAnswer(now: now), updating: link == .updating)
    }

    /// What is kept between launches.
    struct LastKnown: Codable {
        var overview: HubOverview
        var receivedAt: Date
        var skew: TimeInterval
        var printers: [Printer]
    }
}

extension HubStore {
    /// How often the answer is asked again while the app is showing. The verdict's AGE ticks every second on its own; this
    /// only brings in new cards and a new verdict, and a printer change asks sooner (`overviewMayHaveChanged`).
    static let overviewPollSeconds: UInt64 = 10

    static var defaultLastKnownURL: URL? {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first?
            .appendingPathComponent("printerpilot-last-overview.json")
    }

    func configureOverview(sameHub: Bool, hasHub: Bool) {
        overviewTask?.cancel(); overviewTask = nil
        if sameHub && hasHub { return }
        let firstLook = overviewState.receivedAt == nil
        overviewState.reset()
        guard hasHub, let url = lastKnownURL else { return }
        // A DIFFERENT hub's answer is not this hub's: forget it. On the first configure (launch), paint last time's answer.
        if firstLook, let data = try? Data(contentsOf: url),
           let kept = try? HubCoding.makeDecoder().decode(OverviewState.LastKnown.self, from: data) {
            overviewState.restore(kept)
        } else if !firstLook {
            try? FileManager.default.removeItem(at: url)
        }
    }

    /// Asks the hub for its answer once. A 404 means an older hub: the app falls back to its own "Needs you".
    func refreshOverview() async {
        // One at a time ON THIS ROAD: one still out on a road the app has left must not hold back the new road's.
        let road = overviewState.road
        guard let hub, overviewInFlight != road else { return }
        overviewInFlight = road
        overviewState.noteAsked(at: Date())
        defer { if overviewInFlight == road { overviewInFlight = nil } }
        do {
            let o = try await hub.overview()
            guard road == overviewState.road else { return }      // the new road's question is out; its answer counts
            let now = Date()
            overviewState.apply(o, receivedAt: now, printers: printers)
            saveLastKnown(o, receivedAt: now)
        } catch {
            if HubError.isCancellation(error) || Task.isCancelled { return }
            guard road == overviewState.road else { return }
            if let h = error as? HubError, h == .notFound { overviewState.markUnsupported(); overviewState.noteSuccess(at: Date()); return }
            overviewState.noteFailure(at: Date(), road: road)
        }
    }

    func startOverviewPoll() {
        overviewTask?.cancel()
        overviewTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: HubStore.overviewPollSeconds * 1_000_000_000)
                if Task.isCancelled { return }
                await self?.refreshOverview()
            }
        }
    }

    /// A printer's alerts, state or reachability changed: the cards may have too. Asked a moment later, once.
    func overviewMayHaveChanged() {
        guard hub != nil, !overviewState.unsupported, overviewKick == nil else { return }
        overviewKick = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 600_000_000)
            guard let self, !Task.isCancelled else { return }
            self.overviewKick = nil
            await self.refreshOverview()
        }
    }

    private func saveLastKnown(_ o: HubOverview, receivedAt: Date) {
        guard let url = lastKnownURL else { return }
        let kept = OverviewState.LastKnown(overview: o, receivedAt: receivedAt, skew: overviewState.skew, printers: printers)
        Task.detached(priority: .utility) {
            if let data = try? HubCoding.makeEncoder().encode(kept) { try? data.write(to: url, options: .atomic) }
        }
    }
}
