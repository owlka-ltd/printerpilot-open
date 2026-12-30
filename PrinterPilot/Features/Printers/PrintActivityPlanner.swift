import Foundation

/// TURNS PRINTERS INTO LIVE ACTIVITY CONTENTS, and nothing else. No ActivityKit in here, so every
/// rule below is a unit test rather than something only a phone can check.
///
/// WHERE THE ETA COMES FROM. The hub makes it. The driver computes `eta_at`, `eta_str`,
/// `remaining_s`, `eta_method` and `eta_confidence` (0...1), and `analytics.overlay()` may then
/// replace all of them with the speed daemon's. `eta_method` is any of `prior` / `slicer` /
/// `prior+slicer` / `blend` / `pace` (Moonraker), `gcode` (Bambu) or `daemon` (the overlay) — see
/// `docs/HUB-API-EXTENSIONS.md` §1. This file does not read those fields itself
/// — it calls `EtaInfo.printEta`, which is the SAME function the printer's page and the printer
/// list use. Nothing here invents a finish time and nothing here can disagree with the app.
enum PrintActivityPlanner {
    /// One snapshot per printer that is printing or paused, in a stable order (the order the hub
    /// returned them) so a fleet tile does not reshuffle its rows between updates.
    static func snapshots(for printers: [Printer], now: Date = Date()) -> [PrintSnapshot] {
        printers.compactMap { snapshot(for: $0, now: now) }
    }

    static func snapshot(for printer: Printer, now: Date = Date()) -> PrintSnapshot? {
        guard printer.state.isActiveJob, let job = printer.job else { return nil }
        return PrintSnapshot(printerId: printer.id,
                             printerName: printer.name,
                             colourHex: printer.colour ?? "",
                             fileName: job.file,
                             progress: quantisedProgress(job.progress),
                             layer: job.layer,
                             totalLayers: job.totalLayers,
                             eta: quantised(EtaInfo.printEta(job: job, now: now)),
                             stateLabel: printer.state.label,
                             outcome: nil,
                             pauseNote: pauseNote(printer, now: now),
                             nextPauseNote: printer.state == .printing ? NextPauseWords.short(job.nextPause, now: now) : nil)
    }

    /// "Paused for a colour change · nozzle cold, bed off", or nil when the hub said neither why nor what is hot.
    static func pauseNote(_ printer: Printer, now: Date) -> String? {
        guard printer.state == .paused, let pause = printer.job?.paused else { return nil }
        let parts = [PauseWords.reason(pause), PauseWords.heaters(pause)].compactMap { $0 }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    /// PROGRESS IS ROUNDED TO A WHOLE PERCENT, AND THAT IS THE UPDATE THROTTLE.
    ///
    /// The hub streams progress continuously, so an un-rounded figure means a new snapshot several
    /// times a second — and the Live Activity, the board file and `WidgetCenter` would all be
    /// rewritten each time, for a change no screen can draw. iOS throttles frequent Live Activity
    /// updates and the widget refresh budget is finite, so this is not only tidiness.
    ///
    /// Rounding to the DISPLAY's own granularity means every suppressed update was invisible by
    /// definition: a snapshot is equal to the last one exactly when the screen would look the same,
    /// so `PrintActivityController` and `PrintBoardStore.write` get their change detection free.
    static func quantisedProgress(_ raw: Double) -> Double {
        (min(max(raw, 0), 1) * 100).rounded() / 100
    }

    /// Same argument for the finish time, which is shown to the minute.
    static func quantised(_ eta: PrintEta) -> PrintEta {
        guard let at = eta.at else { return eta }
        return PrintEta(quality: eta.quality, at: Date(timeIntervalSince1970: (at.timeIntervalSince1970 / 60).rounded() * 60))
    }

    // MARK: Per-print shape

    static func attributes(for printer: Printer) -> PrintActivityAttributes {
        PrintActivityAttributes(shape: .perPrint, printerId: printer.id)
    }

    static func content(for snapshot: PrintSnapshot, now: Date = Date(),
                        printerCount: Int = 0) -> PrintActivityAttributes.ContentState {
        PrintActivityAttributes.ContentState(prints: [snapshot], updatedAt: now,
                                             printerCount: printerCount, runningCount: 1)
    }

    // MARK: Fleet shape

    static var fleetAttributes: PrintActivityAttributes {
        PrintActivityAttributes(shape: .fleet, printerId: "")
    }

    /// The fleet tile's contents, or nil when nothing is running. Capped at `fleetRowLimit`, and
    /// the cap keeps the prints finishing SOONEST: a row the customer has to act on next is worth
    /// more than one finishing tomorrow. Prints with no finish time sort last rather than first,
    /// because "we do not know" is not "imminent".
    ///
    /// BOTH COUNTS ARE CARRIED, AND `runningCount` IS THE UNCAPPED ONE. The rows are capped; the
    /// count must not be, or a sixth printer would be invisible AND uncounted, and the Island would
    /// say "5/6" while six were running. `printerCount` is every printer the customer has, so the
    /// Island can say "two of your three" rather than a bare number that cannot tell a quiet
    /// printer from a printer that is not there.
    static func fleetContent(for printers: [Printer], now: Date = Date()) -> PrintActivityAttributes.ContentState? {
        let ordered = orderedSnapshots(for: printers, now: now)
        guard !ordered.isEmpty else { return nil }
        return PrintActivityAttributes.ContentState(prints: Array(ordered.prefix(PrintActivityShape.fleetRowLimit)),
                                                    updatedAt: now,
                                                    printerCount: printers.count,
                                                    runningCount: ordered.count)
    }

    /// EVERY running print, soonest finish first, UNCAPPED. What the shared board carries: a cap
    /// here would make the widget's "+2 more printing" under-count, and a count that is wrong is
    /// worse than no count. The cap belongs to each renderer, which knows its own space.
    ///
    /// Prints with no finish time sort LAST rather than first, because "we do not know" is not
    /// "imminent" — but they are never dropped, because dropping one would hide a running printer.
    static func orderedSnapshots(for printers: [Printer], now: Date = Date()) -> [PrintSnapshot] {
        snapshots(for: printers, now: now).sorted { lhs, rhs in
            switch (lhs.eta.at, rhs.eta.at) {
            case let (l?, r?): return l == r ? lhs.printerId < rhs.printerId : l < r
            case (nil, _?): return false
            case (_?, nil): return true
            case (nil, nil): return lhs.printerId < rhs.printerId
            }
        }
    }

    // MARK: How a print ends

    /// HOW A WATCHED PRINT ENDED, or nil while it is still running. `.lostTrack` is deliberately
    /// NOT returned here: a printer going offline is not an outcome the printer reported, and the
    /// controller decides that case for itself.
    static func outcome(for printer: Printer) -> PrintActivityOutcome? {
        switch printer.state {
        case .complete: return .finished
        case .error: return .failed
        case .cancelled: return .cancelled
        case .printing, .paused, .idle, .offline, .unknown: return nil
        }
    }

    /// The terminal snapshot: the same print, frozen, with the outcome set and the finish time
    /// dropped. Progress is pinned to 1.0 for a finished print and LEFT WHERE IT STOPPED
    /// otherwise, because "failed at 34 %" is the useful fact and "failed at 100 %" is wrong.
    static func ended(_ snapshot: PrintSnapshot, outcome: PrintActivityOutcome) -> PrintSnapshot {
        var s = snapshot
        s.outcome = outcome
        s.eta = .unknown
        if outcome == .finished { s.progress = 1 }
        return s
    }

    /// THE SAME TERMINAL SNAPSHOT, BUT FROM WHAT THE PRINTER SAYS NOW rather than from the last
    /// figures this app happened to write down.
    ///
    /// WHY IT MATTERS. `PrintActivityController` builds its final card from `lastContent`, which is
    /// the last content the APP produced. With the app closed the card is kept current by pushes
    /// from the hub (`hub/printerpilot_hub/print_notices.py`), and those never touch `lastContent` —
    /// so a print that ran for forty minutes while the phone was in a pocket ended on the
    /// percentage it had when the app was last awake. "Failed at 34 %" is the useful fact and this
    /// file already says so; "failed at 10 %" because that is the last number we personally saw is
    /// the same lie with a different cause.
    ///
    /// THE FILE NAME IS THE GUARD, and it is there to stop the opposite error. If the printer has
    /// already moved on to a different print, its live job describes THAT print, and copying it onto
    /// the card for the one that ended would put a brand-new filename under the word "Cancelled".
    /// So the refresh happens only while the printer is still on the same file; otherwise the row
    /// keeps its own figures, which is what happened before.
    static func ended(_ snapshot: PrintSnapshot, outcome: PrintActivityOutcome,
                      printer: Printer?) -> PrintSnapshot {
        guard let job = printer?.job, job.file == snapshot.fileName else {
            return ended(snapshot, outcome: outcome)
        }
        var s = snapshot
        s.progress = quantisedProgress(job.progress)
        s.layer = job.layer
        s.totalLayers = job.totalLayers
        return ended(s, outcome: outcome)
    }
}
