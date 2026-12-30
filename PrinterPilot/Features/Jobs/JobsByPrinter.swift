import SwiftUI

/// JOBS, GROUPED PER PRINTER (redesign, phone-11): one group per printer in the Printers
/// order, each with Now (what it is printing or paused on) and Next (its own queue: "available after ...", or why a job cannot start
/// with the fix button and Remove), then History.
///
/// THE USER'S DECISION 3b: the queue never skips a stuck job. A stuck row carries the hub's reason, its fix (`prepare_again` opens the model
/// page for that printer, `remove` takes it off) and Remove; there is no "skip to the next job". Jobs are reordered inside one printer's
/// group only; moving one to another printer is "Prepare again for ...", because it has to be sliced for it.
enum JobsByPrinter {
    struct Group: Identifiable, Equatable {
        /// nil = the jobs no single printer is lined up for yet ("Any printer").
        var printerId: String?
        var printerName: String
        var now: QueuePlan.Row?
        var next: [QueueEntry]
        var id: String { printerId ?? "any" }
    }

    /// The printer a queued job is lined up for: the one it must print on, else the one the hub's plan picked, else the only printer
    /// its queue feeds, else the one it was prepared for. nil when it could go to any of several.
    static func printerId(for e: QueueEntry, queues: [QueueInfo]) -> String? {
        if let t = e.targetPrinter { return t }
        if let p = e.plan?.printerId { return p }
        if let q = queues.first(where: { $0.id == e.queueId }), !q.allPrinters, q.printers.count == 1 { return q.printers[0] }
        return e.preparedFor?.printerId
    }

    /// One group per printer, in the order the Printers tab shows them, every printer present (an idle one says "ready" or has
    /// nothing next); jobs for no single printer last. Queue order is kept inside a group.
    static func groups(printers: [Printer], entries: [QueueEntry], queues: [QueueInfo], running: [QueuePlan.Row]) -> [Group] {
        var out = printers.map { p in
            Group(printerId: p.id, printerName: p.name, now: running.first { $0.printerId == p.id }, next: [])
        }
        var any: [QueueEntry] = []
        // A file the printer is printing right now is that printer's Now row, not something still to print.
        for e in entries where e.printingNow == nil {
            if let pid = printerId(for: e, queues: queues), let i = out.firstIndex(where: { $0.printerId == pid }) {
                out[i].next.append(e)
            } else {
                any.append(e)
            }
        }
        if !any.isEmpty { out.append(Group(printerId: nil, printerName: "Any printer", now: nil, next: any)) }
        return out
    }

    /// What the group's pill says about the printer (phone-11: "On track", "Paused", "Ready").
    static func pill(_ p: Printer?) -> (String, Color) {
        guard let p else { return ("Queued", Theme.muted) }
        if p.isOffline { return ("Off", Theme.muted) }
        switch p.state {
        case .printing: return ("On track", Theme.success)
        case .paused: return ("Paused", Theme.warning)
        case .error: return ("Needs you", Theme.danger)
        default: return ("Ready", Theme.success)
        }
    }

    /// The line under a NOW row: "Now · 62% · 1 h 48 m left · finishes 23:30", or "Now · paused at 41%".
    static func nowLine(_ r: QueuePlan.Row, remaining: TimeInterval?, now: Date = Date(), calendar: Calendar = .current) -> String {
        let pct = "\(Int((r.progress * 100).rounded()))%"
        if r.isPaused { return "paused at \(pct)" }
        var parts = [pct]
        if let s = remaining, s > 0 { parts.append("\(Format.duration(s)) left") }
        if let f = r.finish { parts.append("finishes \(finishWords(f, now: now, calendar: calendar))") }
        return parts.joined(separator: " · ")
    }

    /// A finish (or the start that follows one) in words; a day already gone keeps the bare clock time.
    private static func finishWords(_ at: Date, now: Date = Date(), calendar: Calendar = .current) -> String {
        FinishWords.text(at, now: now, calendar: calendar) ?? Format.clock(at, calendar: calendar)
    }

    /// The button on a paused NOW row: the printer's own page, named for what is needed there. A run-out pause is "Load filament"
    /// (the printer page's Filament section, where Load is allowed in exactly that state).
    static func pausedFix(_ p: Printer?) -> String {
        let live = (p?.alerts ?? []).filter { $0.live != false && $0.resolvedAt == nil }
        let words = live.map { ($0.kind ?? "") + " " + $0.text }.joined(separator: " ").lowercased()
        if words.contains("runout") || words.contains("run-out") || words.contains("ran out") || words.contains("filament") {
            return "Load filament"
        }
        return "Open printer"
    }

    enum NextState: Equatable {
        /// Decision 3b: it cannot start as it is; its queue waits behind it.
        case stuck(reason: String, fix: QueueEntry.Stuck.FixAction)
        /// Ready to print, and its printer is free: Print is offered.
        case ready
        /// READY TO PRINT, NOT YET: the file is prepared for this printer; the sentence says what it waits for (the print
        /// running now, the printer being off).
        case readyLater(String)
        /// A model or a link: it has to be prepared for a printer first.
        case needsPreparing(String)
        /// The hub's own sentence for why it waits.
        case waiting(String)
        /// When it is expected to start.
        case availableAfter(String)
    }

    /// `ahead` is the title of what this job waits behind: the print running now, or the job before it.
    ///
    /// `printer` (the group's printer): EVERY PREPARED FILE IS READY TO PRINT ON ITS OWN. Previously, only the first job in
    /// a printer's line was offered Start, so a second file prepared for a free printer read "available after ..." and
    /// could not be printed from the app at all. With the printer given, any startable file is `.ready` when the printer is
    /// free and can start prints, else `.readyLater` saying why. Without it (older callers), the hub's `ready` alone
    /// decides, as before.
    static func state(_ e: QueueEntry, ready: Set<String>, ahead: String?, printer: Printer? = nil) -> NextState {
        if let s = e.stuck { return .stuck(reason: s.reason, fix: s.fixAction) }
        if ready.contains(e.id) { return .ready }
        if e.needsPreparing { return .needsPreparing(e.plan?.needs ?? "Needs preparing for a printer first.") }
        if let p = printer, e.startable { return readyState(e, printer: p, ahead: ahead) }
        if let why = e.blockedReason { return .waiting(why) }
        let after = ahead.map { "available after \($0)" } ?? "next on this printer"
        if let at = e.plan?.startsAt { return .availableAfter("\(after), about \(finishWords(at))") }
        return .availableAfter(after)
    }

    /// A prepared file on its own printer: ready now, or what it is waiting for, in plain words.
    static func readyState(_ e: QueueEntry, printer p: Printer, ahead: String?) -> NextState {
        if p.isOffline { return .readyLater("\(p.name) is off. Turn it on to print this.") }
        if e.startOnPrinter != nil { return .readyLater(onPrinterLine(e, printer: p)) }
        if let why = e.blockedReason { return .readyLater(why) }
        if !p.can("start") {
            return .readyLater("PrinterPilot can't start prints on the \(p.name) yet. Start it from the printer's own screen.")
        }
        switch p.state {
        case .idle, .complete, .cancelled:
            return .ready
        case .printing:
            let what = p.job.map { PrintName.of($0).title } ?? ahead ?? "its print"
            if let left = p.job?.remainingS, left > 0 {
                return .readyLater("when \(what) finishes, about \(finishWords(Date().addingTimeInterval(left)))")
            }
            return .readyLater("when \(what) finishes")
        case .paused:
            return .readyLater("\(p.name) is paused. Finish or stop that print first.")
        case .error:
            return .readyLater("\(p.name) needs you first. Open the printer.")
        case .offline, .unknown:
            return .readyLater("\(p.name) isn't answering right now.")
        }
    }

    /// ONE SHORT LINE for a file started on the printer's own screen (each H3C row carried a six-line how-to). Where the file is, and
    /// that it starts on the printer. The steps and the Developer Mode text are in the start sheet, said once; a failed send is its own
    /// line under this one.
    static func onPrinterLine(_ e: QueueEntry, printer p: Printer) -> String {
        // The group header already names the printer, so the line does not.
        guard let l = e.loaded else { return "start it on the printer's screen" }
        if l.isOnPrinter { return "start it on the printer" }
        if l.isSending {
            if let s = l.sentBytes, let t = l.totalBytes, t > 0 { return "sending to the printer · \(Int(100 * Double(s) / Double(t)))%" }
            return "sending to the printer"
        }
        return "not on the printer yet"
    }

    /// The hub's sentence about the file's copy on the printer, when the status line has not already said it: always a
    /// failed send (its reason), never "On the Bambu H3C, ready to print." under "on the Bambu H3C · start it on the printer".
    static func loadedLine(_ e: QueueEntry) -> String? {
        guard let l = e.loaded, let words = l.sentence?.trimmingCharacters(in: .whitespaces), !words.isEmpty else { return nil }
        if l.failed { return words }
        return e.startOnPrinter == nil ? words : nil
    }

    /// THE JOBS HEADER, HONEST (over two H3C jobs nobody had started). A time is said only for prints that are running; jobs not yet
    /// started are counted, never folded into a finish time.
    static func headerLine(lastFinishWords: String?, notStarted: Int) -> String {
        let jobs = notStarted == 1 ? "1 job" : "\(notStarted) jobs"
        switch (lastFinishWords, notStarted) {
        case (let w?, 0):
            let t = FinishWords.tightened(w)
            return t == w ? "Everything done by \(w)" : "All done by \(t)"
        // One line in the top bar at phone width up to ~29 characters (the narrowest phone takes two), so only the honest part: when the
        // printing stops. The jobs not yet started are each on screen below with their own status.
        case (let w?, _): return "Printing till \(FinishWords.tightened(w))"
        case (nil, 0): return ""
        case (nil, _): return "\(jobs) not started"
        }
    }

    /// The reorder a printer's group allows: only when every job in it sits in ONE queue, in that queue's order, so a move inside the
    /// group is exactly a move inside that queue (the hub's own reorder). Otherwise the group cannot be reordered from here.
    static func reorderQueue(_ g: Group, sections: [QueueSection]) -> String? {
        guard g.next.count > 1, let q = g.next.first?.queueId, g.next.allSatisfy({ $0.queueId == q }),
              let section = sections.first(where: { $0.id == q }), section.entries.map(\.id) == g.next.map(\.id) else { return nil }
        return q
    }
}

/// The group's header: the printer's picture, its name and the pill.
struct JobsGroupHeader: View {
    let group: JobsByPrinter.Group
    let printer: Printer?
    /// The grip that starts a reorder (nil for "Any printer"). Only this is draggable, never the jobs below.
    var store: HubStore? = nil

    var body: some View {
        HStack(spacing: 14) {
            if let p = printer {
                PrinterPhotoOffMain(printer: p).frame(width: 40, height: 40)
            } else {
                LineIcon(name: .queue, size: 22, stroke: 1.8, color: Theme.muted).frame(width: 40, height: 40)
            }
            Text(group.printerName).font(.pp(.semibold, 17)).foregroundStyle(Theme.text).lineLimit(1)
            Spacer(minLength: 8)
            let (word, colour) = JobsByPrinter.pill(printer)
            HStack(spacing: 6) {
                Circle().fill(colour).frame(width: 8, height: 8)
                Text(word).font(.ppCaptionSemi).foregroundStyle(colour == Theme.warning ? Theme.text : colour)
            }
            .padding(.horizontal, 12).padding(.vertical, 6)
            .background(Capsule().fill(colour.opacity(0.14)))
            if let store, let pid = group.printerId { PrinterDragHandle(id: pid, store: store).padding(.trailing, -10) }
        }
        .accessibilityElement(children: .contain)
        .accessibilityAddTraits(.isHeader)
        .uiProbe("jobsGroup-\(group.id)")
    }
}
