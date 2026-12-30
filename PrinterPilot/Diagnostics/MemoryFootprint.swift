import Foundation
import os
import UIKit

/// How much memory the app is holding, in the unit iOS judges it by.
///
/// `phys_footprint` is the figure Xcode's memory gauge, `footprint(1)` and jetsam all use: dirty plus compressed
/// pages, not the resident size `ps` shows. It is what a suspended app is killed over, which is why every figure in
/// this file is in it.
///
/// WHY THIS EXISTS. The user's phone had reported 14 `memory_pressure` exits in a day and nothing else, and the only way to
/// see what the app weighed was to rebuild and measure in a simulator. This is the part that stays behind: the MetricKit
/// translator puts the OS's own peak and suspended figures in every exit report, and the memory tour
/// (`scripts/memory_tour.sh`) reads this same number off a simulator run, screen by screen.
enum MemoryFootprint {
    /// Megabytes held now, or nil if the kernel would not say.
    static func currentMB() -> Double? {
        var info = task_vm_info_data_t()
        var count = mach_msg_type_number_t(MemoryLayout<task_vm_info_data_t>.size / MemoryLayout<integer_t>.size)
        let kr = withUnsafeMutablePointer(to: &info) {
            $0.withMemoryRebound(to: integer_t.self, capacity: Int(count)) {
                task_info(mach_task_self_, task_flavor_t(TASK_VM_INFO), $0, &count)
            }
        }
        guard kr == KERN_SUCCESS else { return nil }
        return Double(info.phys_footprint) / 1_048_576
    }

    /// Megabytes the app may still allocate before iOS ends it (0 on the simulator, which has no limit to report).
    static func headroomMB() -> Double {
        Double(os_proc_available_memory()) / 1_048_576
    }

    /// Logged to the unified log under `com.owlkaltd.printerpilot` / `memory`, so a tethered phone or a sysdiagnose
    /// shows what the app weighed at the moments that matter. Not sent anywhere.
    private static let log = Logger(subsystem: "com.owlkaltd.printerpilot", category: "memory")
    static func note(_ moment: String) {
        guard let mb = currentMB() else { return }
        log.info("footprint \(moment, privacy: .public): \(Int(mb)) MB, headroom \(Int(headroomMB())) MB")
    }
}

// MARK: - The on-device probe

/// One reading of the app's own memory, taken when the app goes to the background or iOS warns it.
///
/// WHY THIS EXISTS. The user's phone reports 7 to 14 `memory_pressure` exits a day and NO `memory_resource_limit`
/// ones, so the app is not breaking a limit of its own; iOS is reclaiming a suspended app because the whole phone
/// is short. Whether OUR SIZE is a factor in being picked has never been measured on the phone: the 113-139 MB
/// figure came from a simulator with about 25 MB of UI-test harness inside it, and the three MetricKit numbers were
/// never collected on a build that carried them. This records the real ones.
///
///  * `footprintMB` at the moment of `didEnterBackground`, before anything is released.
///  * `settledMB` about two seconds later, after the image cache and the streams have let go: the figure iOS weighs
///    while the app is suspended.
///  * `headroomMB` from `os_proc_available_memory()`: what the app could still allocate. On a phone, footprint plus
///    headroom IS this app's ceiling, which is the one fact that says whether 100-odd MB is anywhere near it.
///    The simulator reports 0, and 0 is read as "not measured", never as "no room".
struct MemorySample: Codable, Equatable, Sendable {
    var at: Double                 // seconds since 1970
    var event: String              // "background" or "warning"
    var footprintMB: Int
    var settledMB: Int?
    var headroomMB: Int
}

/// A few numbers about a few numbers, so a report stays small and the hub can show it on one line.
struct MemorySpread: Codable, Equatable, Sendable {
    var min: Int
    var median: Int
    var max: Int

    init?(_ values: [Int]) {
        guard !values.isEmpty else { return nil }
        let v = values.sorted()
        min = v[0]; max = v[v.count - 1]; median = v[v.count / 2]
    }

    enum CodingKeys: String, CodingKey { case min, median, max }
}

/// What the probe saw in one reporting window, in the wire format (snake_case, like the rest of `CrashReport`).
struct BackgroundMemorySummary: Codable, Equatable, Sendable {
    var backgroundings: Int
    var warnings: Int
    var footprintMb: MemorySpread?
    var settledMb: MemorySpread?
    /// Smallest headroom seen at a background moment. Absent when the phone never reported one (simulator).
    var minHeadroomMb: Int?

    enum CodingKeys: String, CodingKey {
        case backgroundings, warnings
        case footprintMb = "footprint_mb"
        case settledMb = "settled_mb"
        case minHeadroomMb = "min_headroom_mb"
    }

    /// Pure: the samples inside [from, to], summarised, or nil when there are none (a quiet window files nothing).
    static func summarise(_ samples: [MemorySample], from: Date, to: Date) -> BackgroundMemorySummary? {
        let inside = samples.filter { $0.at >= from.timeIntervalSince1970 && $0.at <= to.timeIntervalSince1970 }
        guard !inside.isEmpty else { return nil }
        let bg = inside.filter { $0.event == "background" }
        let headrooms = bg.map(\.headroomMB).filter { $0 > 0 }
        return BackgroundMemorySummary(
            backgroundings: bg.count,
            warnings: inside.filter { $0.event == "warning" }.count,
            footprintMb: MemorySpread(bg.map(\.footprintMB)),
            settledMb: MemorySpread(bg.compactMap(\.settledMB)),
            minHeadroomMb: headrooms.min())
    }
}

/// The samples, kept on disk between launches (a reclaimed app is gone before MetricKit reports on it).
struct MemorySampleLog {
    static let key = "pp.memorySamples"
    static let cap = 80
    let defaults: UserDefaults

    static var standard: MemorySampleLog { MemorySampleLog(defaults: .standard) }

    func all() -> [MemorySample] {
        guard let data = defaults.data(forKey: Self.key) else { return [] }
        return (try? JSONDecoder().decode([MemorySample].self, from: data)) ?? []
    }

    func append(_ s: MemorySample) {
        var list = all(); list.append(s)
        if list.count > Self.cap { list.removeFirst(list.count - Self.cap) }
        if let data = try? JSONEncoder().encode(list) { defaults.set(data, forKey: Self.key) }
    }

    /// Adds the settled figure to the newest background sample.
    func settleLast(_ mb: Int, after at: Double) {
        var list = all()
        guard let i = list.lastIndex(where: { $0.event == "background" && $0.at == at }) else { return }
        list[i].settledMB = mb
        if let data = try? JSONEncoder().encode(list) { defaults.set(data, forKey: Self.key) }
    }
}

/// Subscribes to the app's own lifecycle and fills the log. Nothing is sent from here; `MetricKitTranslator` reads the
/// log when it builds a report. Every failure is swallowed: this must never be able to hurt the app it measures.
enum MemoryProbe {
    nonisolated(unsafe) private static var started = false
    nonisolated(unsafe) static var log = MemorySampleLog.standard

    @MainActor static func start() {
        guard !started else { return }
        started = true
        let centre = NotificationCenter.default
        centre.addObserver(forName: UIApplication.didEnterBackgroundNotification, object: nil, queue: .main) { _ in
            MainActor.assumeIsolated { recordBackground() }
        }
        centre.addObserver(forName: UIApplication.didReceiveMemoryWarningNotification, object: nil, queue: .main) { _ in
            let now = Date().timeIntervalSince1970
            log.append(MemorySample(at: now, event: "warning", footprintMB: Int(MemoryFootprint.currentMB() ?? 0),
                                    settledMB: nil, headroomMB: Int(MemoryFootprint.headroomMB())))
        }
    }

    @MainActor private static func recordBackground() {
        let now = Date().timeIntervalSince1970
        log.append(MemorySample(at: now, event: "background", footprintMB: Int(MemoryFootprint.currentMB() ?? 0),
                                settledMB: nil, headroomMB: Int(MemoryFootprint.headroomMB())))
        // A second reading once the cache purge and the stream shutdown have taken effect. A background task keeps
        // the process alive for it; the reading is lost, harmlessly, if iOS ends the task first.
        var task = UIBackgroundTaskIdentifier.invalid
        task = UIApplication.shared.beginBackgroundTask(withName: "pp-memory-settle") {
            UIApplication.shared.endBackgroundTask(task)
        }
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 2_000_000_000)
            if let mb = MemoryFootprint.currentMB() { log.settleLast(Int(mb), after: now) }
            if task != .invalid { UIApplication.shared.endBackgroundTask(task) }
        }
    }
}
