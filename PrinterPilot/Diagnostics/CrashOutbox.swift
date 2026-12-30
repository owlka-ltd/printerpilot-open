import Foundation
import OSLog

/// Crash reports waiting to reach the hub, held on disk so they survive the relaunch.
///
/// WHY THIS EXISTS AT ALL. MetricKit hands a crash over on a LATER run of the app, and the hub is the
/// customer's own Mac -- which may be asleep, on another network, or not yet paired at the moment the phone
/// finally has the report. A report sent once and dropped on failure would be lost precisely in the case the
/// feature is for. So nothing is removed until the hub has said it has it.
///
/// ONE FILE PER REPORT, NAMED BY ITS CONTENT HASH. That gets three properties for free:
///
///  * **Dedupe.** `MXMetricManager.pastDiagnosticPayloads` still holds a payload on the next launch, so the
///    same crash is rebuilt every single launch. An identical report produces an identical id, so the second
///    enqueue is a no-op instead of a duplicate.
///  * **Crash-safety.** An append to a single combined file can be torn in half by the very crash being
///    reported. A whole-file atomic write per report cannot corrupt a sibling.
///  * **Partial progress.** Three reports, one of which the hub refuses: the other two still clear.
///
/// A DELIVERED LEDGER, SEPARATE FROM THE QUEUE. Deleting the file on delivery is not enough: the next launch
/// re-reads MetricKit, rebuilds the same report, finds no file and sends it again. So delivered ids are
/// remembered. It is bounded, and the bound is the one honest weakness here -- see `maxDeliveredIDs`.
///
/// NOTHING IN THIS TYPE THROWS. Every operation reports failure as a value and logs it. See `CrashReporter`
/// for why that is correct here rather than lazy.
final class CrashOutbox {

    private static let log = Logger(subsystem: "com.owlkaltd.printerpilot", category: "crash-outbox")

    /// How many undelivered reports to hold. Generous on purpose: MetricKit delivers at most a day of
    /// diagnostics at a time, so a phone in real trouble produces a handful a day, not hundreds.
    ///
    /// THIS IS THE ONLY PLACE A REPORT IS EVER DELETED, and it is said plainly rather than buried: past this
    /// count the OLDEST is dropped to make room. The alternative is letting a pathological loop fill the
    /// customer's phone, which breaks the app for the sake of a diagnostic about the app.
    ///
    /// Nowhere else in this type removes a file. A report that cannot be read yet is skipped and left alone;
    /// one that will not decode is renamed `.corrupt` rather than deleted. See `pending()` for why both of
    /// those used to be one `try?` that deleted either way.
    let maxPending: Int

    /// How many delivered ids to remember. Past this, the oldest are forgotten -- so a crash that recurs,
    /// identically, after more than this many OTHER reports have been delivered can be sent a second time.
    /// That is deliberate and it is the safe direction to fail: the hub's primary key is the same id, so a
    /// re-send is stored once and costs one request. Forgetting in the other direction would lose a report.
    let maxDeliveredIDs: Int

    private let root: URL
    private let fm: FileManager
    private let queue = DispatchQueue(label: "com.owlkaltd.printerpilot.crash-outbox")

    private var pendingDir: URL { root.appendingPathComponent("outbox", isDirectory: true) }
    private var deliveredFile: URL { root.appendingPathComponent("delivered.json") }

    /// The real location. `Application Support/Diagnostics`, not Documents: the customer never opens these
    /// and Documents is theirs. Tests pass their own `root`.
    static func defaultRoot(_ fm: FileManager = .default) -> URL {
        let base = fm.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? URL(fileURLWithPath: NSTemporaryDirectory())
        return base.appendingPathComponent("Diagnostics", isDirectory: true)
    }

    init(root: URL? = nil, fileManager: FileManager = .default,
         maxPending: Int = 64, maxDeliveredIDs: Int = 500) {
        self.fm = fileManager
        self.root = root ?? Self.defaultRoot(fileManager)
        self.maxPending = maxPending
        self.maxDeliveredIDs = maxDeliveredIDs
    }

    // MARK: - Writing

    /// Puts a report in the queue. `false` means it was already delivered or already queued -- both of which
    /// are the normal case on every launch after the first, not an error.
    ///
    /// The report must already be `finalised()`; an empty id is refused rather than written to a file called
    /// `.json`.
    @discardableResult
    func enqueue(_ report: CrashReport) -> Bool {
        guard !report.id.isEmpty else {
            Self.log.error("refusing a crash report with no id — it was not finalised()")
            return false
        }
        return queue.sync {
            if deliveredIDsLocked().contains(report.id) { return false }
            let file = pendingDir.appendingPathComponent("\(report.id).json")
            if fm.fileExists(atPath: file.path) { return false }
            do {
                try fm.createDirectory(at: pendingDir, withIntermediateDirectories: true)
                try report.encoded().write(to: file, options: .atomic)
            } catch {
                Self.log.error("could not queue crash report: \(error.localizedDescription, privacy: .public)")
                return false
            }
            trimPendingLocked()
            return true
        }
    }

    /// The hub has it. Removes the file and remembers the id so a rebuild of the same report is not re-sent.
    func markDelivered(id: String) {
        guard !id.isEmpty else { return }
        queue.sync {
            try? fm.removeItem(at: pendingDir.appendingPathComponent("\(id).json"))
            var ids = deliveredIDsLocked()
            guard !ids.contains(id) else { return }
            ids.append(id)
            if ids.count > maxDeliveredIDs { ids.removeFirst(ids.count - maxDeliveredIDs) }
            writeDeliveredLocked(ids)
        }
    }

    // MARK: - Reading

    /// Everything still waiting, oldest first, so a backlog clears in the order it happened.
    func pending() -> [CrashReport] {
        queue.sync {
            let urls = (try? fm.contentsOfDirectory(at: pendingDir,
                                                    includingPropertiesForKeys: [.contentModificationDateKey],
                                                    options: [.skipsHiddenFiles])) ?? []
            let decoder = JSONDecoder()
            return urls
                .filter { $0.pathExtension == "json" }
                .sorted { a, b in
                    let da = modified(a), db = modified(b)
                    // Last-path tiebreak keeps the order stable when two files share a timestamp, which they
                    // do when a launch drains several payloads at once.
                    return da == db ? a.lastPathComponent < b.lastPathComponent : da < db
                }
                .compactMap { url -> CrashReport? in
                    // "COULD NOT READ IT JUST NOW" AND "IT IS CORRUPT" ARE DIFFERENT, AND THE FIRST DRAFT OF
                    // THIS TREATED THEM THE SAME — one `try?` over both the read and the decode, deleting the
                    // file either way. That had a real way to lose the only copy of a crash report: MetricKit
                    // can launch the app in the BACKGROUND after a reboot, before the phone has been
                    // unlocked, and a file written with the default protection class cannot be read until
                    // first unlock. The read fails, and the report the feature exists for is deleted.
                    let data: Data
                    do {
                        data = try Data(contentsOf: url)
                    } catch {
                        // Left exactly where it is, to be read on an attempt that can read it.
                        Self.log.notice("skipping a crash report that cannot be read yet: \(url.lastPathComponent, privacy: .public)")
                        return nil
                    }
                    guard let report = try? decoder.decode(CrashReport.self, from: data) else {
                        // The bytes WERE read and do not decode. That can never be delivered, and leaving it
                        // in the queue would mislead every future count — but it is still not deleted, because
                        // a file we cannot parse may be one a later build can (a downgrade meeting a newer
                        // report's `kind` lands here). Set aside under `.corrupt`, which `pending()` and the
                        // eviction sweep both ignore because they only look at `.json`.
                        // Nothing sweeps `.corrupt` files, so they are unbounded in principle. Left that way
                        // deliberately: a report that will not decode should never happen, there is no count
                        // at which deleting one becomes the right answer, and they are a few KB each.
                        Self.log.error("setting aside a crash report that will not decode: \(url.lastPathComponent, privacy: .public)")
                        try? fm.moveItem(at: url, to: url.appendingPathExtension("corrupt"))
                        return nil
                    }
                    return report
                }
        }
    }

    func pendingCount() -> Int { pending().count }

    func hasDelivered(_ id: String) -> Bool { queue.sync { deliveredIDsLocked().contains(id) } }

    // MARK: - Internals (all called on `queue`)

    private func modified(_ url: URL) -> Date {
        (try? url.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate ?? .distantPast
    }

    private func deliveredIDsLocked() -> [String] {
        guard let data = try? Data(contentsOf: deliveredFile),
              let ids = try? JSONDecoder().decode([String].self, from: data) else { return [] }
        return ids
    }

    private func writeDeliveredLocked(_ ids: [String]) {
        do {
            try fm.createDirectory(at: root, withIntermediateDirectories: true)
            try JSONEncoder().encode(ids).write(to: deliveredFile, options: .atomic)
        } catch {
            // Losing this costs a duplicate send, which the hub deduplicates. It never costs a report.
            Self.log.error("could not record a delivered crash id: \(error.localizedDescription, privacy: .public)")
        }
    }

    private func trimPendingLocked() {
        let urls = ((try? fm.contentsOfDirectory(at: pendingDir,
                                                 includingPropertiesForKeys: [.contentModificationDateKey],
                                                 options: [.skipsHiddenFiles])) ?? [])
            .filter { $0.pathExtension == "json" }
        guard urls.count > maxPending else { return }
        let oldestFirst = urls.sorted { a, b in
            let da = modified(a), db = modified(b)
            return da == db ? a.lastPathComponent < b.lastPathComponent : da < db
        }
        for url in oldestFirst.prefix(urls.count - maxPending) {
            Self.log.error("crash outbox full at \(self.maxPending, privacy: .public); dropping the oldest report \(url.lastPathComponent, privacy: .public)")
            try? fm.removeItem(at: url)
        }
    }
}
