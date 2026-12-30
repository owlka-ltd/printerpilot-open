import Foundation

/// WHERE A "HANDED TO OWLKA" CARD SITS IN THE CONVERSATION.
///
/// THE CAUSE. The transcript drew every job card AFTER the last message, so a card handed over an hour ago stayed at the
/// bottom and each new message, his and the assistant's, was drawn ABOVE it: his newest words looked lost behind a card.
///
/// THE RULE. A card is a moment in the conversation, like a message: it is drawn under the turn that handed the request over
/// (the "handed" note carries the task id), else under the last turn at or before the moment it was sent. Later messages come
/// below it and it scrolls up with them. Its live progress is one small line in the status area (`ChatOwlkaJob.progressLine`).
public enum ChatJobPlacement {
    public struct Placed: Equatable, Sendable {
        /// Cards sent before every drawn row (drawn first).
        public var leading: [ChatOwlkaJob] = []
        /// Cards drawn directly under the row for that turn index (`ChatRow.id`), oldest first.
        public var after: [Int: [ChatOwlkaJob]] = [:]
        public init() {}
    }

    /// `drawn`: the turn indexes the transcript draws a row for (`ChatRow.id`), in order. A card whose anchor turn is not
    /// drawn (a tool step) goes under the nearest drawn row above it.
    public static func place(_ jobs: [ChatOwlkaJob], turns: [ChatTurn], drawn: [Int]) -> Placed {
        var out = Placed()
        let sortedDrawn = drawn.sorted()
        let ordered = jobs.enumerated().sorted { a, b in
            let ta = a.element.stageAt[.sent] ?? .infinity, tb = b.element.stageAt[.sent] ?? .infinity
            return ta == tb ? a.offset < b.offset : ta < tb
        }.map(\.element)
        for job in ordered {
            guard let anchor = anchorTurn(job, turns: turns),
                  let row = sortedDrawn.last(where: { $0 <= anchor }) else {
                out.leading.append(job)
                continue
            }
            out.after[row, default: []].append(job)
        }
        return out
    }

    /// The turn a card belongs under: the turn that handed it over, else the last turn at or before it was sent. nil: it
    /// came before every turn. A card with no time and no handing turn belongs at the end (it is the newest thing known).
    static func anchorTurn(_ job: ChatOwlkaJob, turns: [ChatTurn]) -> Int? {
        let ids = Set([job.taskId, job.id].compactMap { $0 }.filter { !$0.isEmpty })
        if !ids.isEmpty, let i = turns.firstIndex(where: { t in t.payload?.taskId.map(ids.contains) ?? false }) {
            return i
        }
        guard let sent = job.stageAt[.sent] else { return turns.isEmpty ? nil : turns.count - 1 }
        return turns.lastIndex { $0.at > 0 && $0.at <= sent }
    }
}

extension ChatOwlkaJob {
    /// The one small line in the status area for a hand-off still under way, so its progress is visible without the card
    /// being pinned: "Owlka has your request: Working (12 min so far)". nil when none is under way, and when one is waiting
    /// for him (`waitingLine` says that).
    public static func progressLine(_ jobs: [ChatOwlkaJob]?, now: Double) -> (line: String, jobId: String)? {
        let live = (jobs ?? []).filter { !$0.isSettled && $0.stage != .waitingForYou }
        guard waitingLine(jobs) == nil,
              let job = live.max(by: { ($0.stageAt[.sent] ?? 0) < ($1.stageAt[.sent] ?? 0) }) else { return nil }
        var line = "Owlka has your request: \(job.stage.title)"
        if let since = job.stageAt[job.stage] { line += " (\(minutes(max(0, now - since))) so far)" }
        if live.count > 1 { line += " · \(live.count) under way" }
        return (line, job.id)
    }
}
