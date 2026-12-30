import Foundation

/// One queue and the jobs in it, in print order.
struct QueueSection: Identifiable, Equatable {
    var queue: QueueInfo
    var entries: [QueueEntry]
    var id: String { queue.id }
}

/// Grouping the hub's flat list into one section per queue, in HIS queue order. Pure, so the order rules are tests.
enum QueueSections {
    /// The hub's `entry_ids` give each queue's print order. A hub that has no named queues sends none, and then everything is
    /// one section called "Up next" (the screen as it was before queues were named). A job the queues do not mention is shown
    /// in a last section rather than hidden: nothing is ever dropped from the screen.
    static func group(queues: [QueueInfo], entries: [QueueEntry]) -> [QueueSection] {
        guard !queues.isEmpty else {
            let all = QueueInfo(id: "", name: "Up next", allPrinters: true, entryIds: entries.map(\.id), implicit: true)
            return entries.isEmpty ? [] : [QueueSection(queue: all, entries: entries)]
        }
        let byId = Dictionary(entries.map { ($0.id, $0) }, uniquingKeysWith: { a, _ in a })
        var placed = Set<String>()
        var out: [QueueSection] = []
        for q in queues {
            var mine: [QueueEntry] = []
            for id in q.entryIds {
                if let e = byId[id], !placed.contains(id) { mine.append(e); placed.insert(id) }
            }
            // A hub that sent `queue_id` on the rows but no `entry_ids`: fall back to the rows' own queue, in list order.
            if q.entryIds.isEmpty {
                for e in entries where e.queueId == q.id && !placed.contains(e.id) { mine.append(e); placed.insert(e.id) }
            }
            out.append(QueueSection(queue: q, entries: mine))
        }
        let orphans = entries.filter { !placed.contains($0.id) }
        if !orphans.isEmpty {
            out.append(QueueSection(queue: QueueInfo(id: "", name: "Other jobs", allPrinters: true,
                                                     entryIds: orphans.map(\.id), implicit: true), entries: orphans))
        }
        return out
    }
}

extension QueueText {
    static let hubTooOld = "This hub is too old for named queues. Update the PrinterPilot hub on your Mac. Your queue is not empty: the hub could not be asked."
    static let neverStarts = "The queue never starts a print on its own. Only you can see whether the bed is clear, so a printer that is free asks first."

    /// "SV08 Max", "SV08 Max, SV08 Two", "All printers".
    static func feeds(_ q: QueueInfo, printers: [Printer]) -> String {
        if q.allPrinters { return "All printers" }
        let names = q.printers.map { id in printers.first { $0.id == id }?.name ?? id }
        return names.isEmpty ? "No printers" : names.joined(separator: ", ")
    }

    /// THE CAPTION UNDER A QUEUE'S NAME, or nil when it would only say the name again. A queue called "SV08 Max" that feeds the
    /// SV08 Max read "SV08 Max" over "SV08 Max" (and "All printers" over "All printers"), which is noise on a phone. Compared
    /// trimmed and case-insensitively. Every place that draws the caption uses this, never `feeds` directly.
    static func feedsLine(_ q: QueueInfo, printers: [Printer]) -> String? {
        let line = feeds(q, printers: printers)
        func norm(_ s: String) -> String { s.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() }
        return norm(line) == norm(q.name) ? nil : line
    }

    /// "17:40" today, "17:40 +1" tomorrow, then "Saturday 2nd at 17:40" (`FinishWords`).
    static func when(_ date: Date, now: Date = Date(), calendar: Calendar = .current) -> String {
        FinishWords.text(date, now: now, calendar: calendar) ?? Format.weekdayTime(date, calendar: calendar)
    }

    /// "Everything done by 17:40", or the hub's note when it could not say. Empty queue: nil.
    static func doneBy(queue q: QueueInfo, forecast: QueueForecast?, now: Date = Date()) -> String? {
        guard !q.entryIds.isEmpty else { return nil }
        guard let f = forecast?.queues.first(where: { $0.queueId == q.id }) else { return nil }
        if let d = f.doneBy { return "Everything done by \(when(d, now: now))" }
        // done_by null but the timed jobs have a finish: "Done by X" and the hub's note (what is not counted).
        if let d = f.timedDoneBy {
            let t = "Done by \(when(d, now: now))"
            if let n = f.note, !n.isEmpty { return "\(t). \(n)" }
            return t
        }
        if let n = f.note, !n.isEmpty { return n }
        return nil
    }

    /// "2h 10m, 148 g" for the printer that would take a job; nil when the hub has neither.
    static func timeAndWeight(_ p: EntryPlan?) -> String? {
        guard let p else { return nil }
        var bits: [String] = []
        if let s = p.timeS, s > 0 { bits.append(Format.duration(TimeInterval(s))) }
        if let g = p.grams, g > 0 { bits.append("\(Int(g.rounded())) g") }
        guard !bits.isEmpty else { return nil }
        let on = p.printerName.map { " on \($0)" } ?? ""
        return bits.joined(separator: ", ") + on
    }

    /// One plain line about where a row will print, for rows the hub planned.
    static func whatItNeeds(_ e: QueueEntry) -> String? {
        guard e.needsPreparing else { return nil }
        if let n = e.plan?.needs, !n.isEmpty { return n }
        return e.kind == .link ? "Needs downloading and preparing for a printer first." : "Needs preparing for a printer first."
    }
}

extension QueueText {
    /// The Printers card's one line: "Next up: Christmas tree", with when it would finish if the hub knows.
    static func nextUp(_ entry: QueueEntry, doneBy: Date?, now: Date = Date()) -> String {
        let name = PrintName.of(file: entry.name).title
        // A REFUSED JOB GETS NO FINISH TIME. It cannot start until it is fixed, and the queue waits behind it; "done by
        // 16:08" on it was a promise nothing could keep (found by the UX sweep). It says why instead.
        if let stuck = entry.stuck { return "Ready to print: \(name), can't start yet: \(stuck.reason)" }
        guard let d = doneBy else { return "Ready to print: \(name)" }
        return "Ready to print: \(name), done by \(when(d, now: now))"
    }
}

/// A queued site link being prepared from the Jobs tab. The site page hands the downloaded model over when it closes; the sheet's
/// `onDismiss` then picks that up and opens the prepare flow IN THE LINK'S PLACE (`replaces`).
struct LinkPrepare: Identifiable {
    let id = UUID()
    let site: ModelSite
    let url: String
    let replaces: String

    struct Done { var handoff: SiteBrowserModel.Handoff; var replaces: String }
    /// One slot, taken once: a hand-over is consumed by the sheet's dismissal and never replayed.
    @MainActor private static var pending: Done?
    @MainActor func received(_ h: SiteBrowserModel.Handoff) { Self.pending = Done(handoff: h, replaces: replaces) }
    @MainActor static func takeHandoff() -> Done? { defer { pending = nil }; return pending }
}

enum AdaptQueueing {
    /// What "Add to the queue" posts when the file was prepared FROM a queue row (a model or link waiting in a queue): the same
    /// request with `replaces`, so the hub puts the prepared file in that row's queue and place and the row goes. nil = an
    /// ordinary add, which keeps the old candidate route.
    static func replacementRequest(jobId: String, name: String, replaces: String?) -> AddToQueueRequest? {
        replaces.map { AddToQueueRequest(adaptJob: jobId, name: name, replaces: $0) }
    }
}
