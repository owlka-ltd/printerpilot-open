import Foundation
import MetricKit

/// Turns MetricKit's objects into `CrashReport`s.
///
/// WHAT METRICKIT ACTUALLY GIVES US, measured against the iOS 26.2 SDK headers rather than assumed:
///
///  * `MXDiagnosticPayload` carries five diagnostic arrays -- crashes, hangs, app launches, CPU exceptions
///    and disk-write exceptions -- each with a real `MXCallStackTree`.
///  * **It does NOT arrive "on the next launch".** `MXMetricManagerSubscriber` is documented as called
///    "atleast once per day when the app is running", and a payload "covers a 24 hour period". The at-launch
///    route is `MXMetricManager.sharedManager.pastDiagnosticPayloads`, which is a plain array readable
///    immediately -- which is why `CrashReporter` drains it on every launch instead of waiting to be called.
///  * **There is no watchdog diagnostic.** Watchdog terminations and out-of-memory kills appear ONLY as
///    counters on `MXAppExitMetric` (`cumulativeAppWatchdogExitCount` and friends), on the METRIC payload,
///    with no call stack. They are translated as `kind == .exitCounts` so that "iOS killed us for being
///    unresponsive" is still sayable, rather than being dressed up as a crash with an empty stack.
///
/// Everything that decides what is SENT is a plain-value function below, so it can be tested: an
/// `MXCrashDiagnostic` cannot be constructed in a test, and a translator that only existed as methods on
/// MetricKit types would be untestable by construction.
enum MetricKitTranslator {

    static let iso: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f
    }()

    // MARK: - Pure pieces (tested directly)

    /// The build / phone / OS block, from a diagnostic's own metadata.
    ///
    /// `regionFormat` is available here and is deliberately NOT carried: it is the customer's locale, it says
    /// nothing about a crash, and the rule for this payload is that it contains only what a diagnosis needs.
    static func describe(_ report: inout CrashReport, appVersion: String?, build: String?, osVersion: String?,
                         device: String?, architecture: String?, isTestFlight: Bool?, lowPowerMode: Bool?) {
        report.appVersion = appVersion
        report.build = build
        report.osVersion = osVersion
        report.device = device
        report.architecture = architecture
        report.isTestFlight = isTestFlight
        report.lowPowerMode = lowPowerMode
    }

    /// Non-zero exit counters only. A report of twenty zeroes says nothing and would be filed every day for
    /// ever; the id is a content hash, so a payload with nothing in it must produce NO report rather than an
    /// identical empty one.
    static func exitCounts(watchdog: Int, memoryResourceLimit: Int, badAccess: Int, illegalInstruction: Int,
                           abnormal: Int, cpuResourceLimit: Int, memoryPressure: Int) -> [String: Int] {
        let all = ["watchdog": watchdog, "memory_resource_limit": memoryResourceLimit,
                   "bad_access": badAccess, "illegal_instruction": illegalInstruction,
                   "abnormal": abnormal, "cpu_resource_limit": cpuResourceLimit,
                   "memory_pressure": memoryPressure]
        return all.filter { $0.value > 0 }
    }

    /// Whole MiB for the peak, one decimal for nothing: a figure like 312.4817 says more than anyone knows. Zero or
    /// negative is "the OS did not measure", and is absent rather than reported as a tiny app.
    static func megabytes(fromBytes bytes: Double?) -> Double? {
        guard let bytes, bytes > 0 else { return nil }
        return (bytes / 1_048_576).rounded()
    }

    /// A day in which the app peaked at or above this is worth a report even with no exit counted: it is the early
    /// sight of the next memory kill, filed before the phone has been killed over it. A normal day in the simulator
    /// tour peaks near 250 MB, so this is well clear of one.
    static let memoryAlarmMB = 400.0

    /// Whether this payload earns a report. Exits always do; memory alone does only past `memoryAlarmMB`. A report of
    /// nothing is not filed, so a quiet day stays quiet.
    ///
    /// A window in which the on-device probe took readings earns one too, with or without an exit: a quiet day's real
    /// footprint is half of the comparison, and one small report a day is the price of having it.
    static func earnsReport(counts: [String: Int], peakMB: Double?, probe: BackgroundMemorySummary? = nil) -> Bool {
        !counts.isEmpty || (peakMB ?? 0) >= memoryAlarmMB || probe != nil
    }

    // MARK: - Diagnostic payloads

    static func reports(from payload: MXDiagnosticPayload) -> [CrashReport] {
        let when = iso.string(from: payload.timeStampEnd)
        var out: [CrashReport] = []
        for d in payload.crashDiagnostics ?? [] { out.append(report(from: d, at: when)) }
        for d in payload.hangDiagnostics ?? [] { out.append(report(from: d, at: when)) }
        for d in payload.appLaunchDiagnostics ?? [] { out.append(report(from: d, at: when)) }
        for d in payload.cpuExceptionDiagnostics ?? [] { out.append(report(from: d, kind: .cpuException, at: when)) }
        for d in payload.diskWriteExceptionDiagnostics ?? [] { out.append(report(from: d, kind: .diskWriteException, at: when)) }
        return out
    }

    static func report(from crash: MXCrashDiagnostic, at when: String?) -> CrashReport {
        var r = base(.crash, crash, at: when)
        r.exceptionType = crash.exceptionType?.intValue
        r.exceptionCode = crash.exceptionCode?.intValue
        r.signal = crash.signal?.intValue
        r.terminationReason = crash.terminationReason
        r.virtualMemoryRegionInfo = crash.virtualMemoryRegionInfo
        // THE REDACTION. `arguments` and `composedMessage` are handed in and dropped; see
        // `CrashReport.redactedExceptionReason` for why that is not optional.
        let reason = crash.exceptionReason
        let safe = CrashReport.redactedExceptionReason(
            className: reason?.className, exceptionName: reason?.exceptionName,
            exceptionType: reason?.exceptionType, formatString: reason?.formatString,
            composedMessage: reason?.composedMessage, arguments: reason?.arguments)
        r.exceptionName = safe.name
        r.exceptionClassName = safe.className
        r.exceptionReasonType = safe.type
        r.exceptionFormatString = safe.formatString
        attach(&r, crash.callStackTree)
        return r.finalised()
    }

    static func report(from hang: MXHangDiagnostic, at when: String?) -> CrashReport {
        var r = base(.hang, hang, at: when)
        r.hangDurationMs = hang.hangDuration.converted(to: .milliseconds).value
        attach(&r, hang.callStackTree)
        return r.finalised()
    }

    static func report(from launch: MXAppLaunchDiagnostic, at when: String?) -> CrashReport {
        var r = base(.launchHang, launch, at: when)
        r.launchDurationMs = launch.launchDuration.converted(to: .milliseconds).value
        attach(&r, launch.callStackTree)
        return r.finalised()
    }

    /// CPU and disk-write exceptions. Both are `MXDiagnostic` subclasses whose extra fields are totals we do
    /// not need to name a crash, so only the shared part plus the stack is taken.
    static func report(from d: MXDiagnostic, kind: CrashReport.Kind, at when: String?) -> CrashReport {
        var r = base(kind, d, at: when)
        if let cpu = d as? MXCPUExceptionDiagnostic { attach(&r, cpu.callStackTree) }
        if let disk = d as? MXDiskWriteExceptionDiagnostic { attach(&r, disk.callStackTree) }
        return r.finalised()
    }

    // MARK: - Metric payloads (the only route to watchdog / out-of-memory)

    static func reports(from payload: MXMetricPayload) -> [CrashReport] {
        guard let exits = payload.applicationExitMetrics else { return [] }
        let fg = exits.foregroundExitData
        let bg = exits.backgroundExitData
        let counts = exitCounts(
            watchdog: fg.cumulativeAppWatchdogExitCount + bg.cumulativeAppWatchdogExitCount,
            memoryResourceLimit: fg.cumulativeMemoryResourceLimitExitCount + bg.cumulativeMemoryResourceLimitExitCount,
            badAccess: fg.cumulativeBadAccessExitCount + bg.cumulativeBadAccessExitCount,
            illegalInstruction: fg.cumulativeIllegalInstructionExitCount + bg.cumulativeIllegalInstructionExitCount,
            abnormal: fg.cumulativeAbnormalExitCount + bg.cumulativeAbnormalExitCount,
            cpuResourceLimit: bg.cumulativeCPUResourceLimitExitCount,
            memoryPressure: bg.cumulativeMemoryPressureExitCount)
        let peakMB = megabytes(fromBytes: payload.memoryMetrics?.peakMemoryUsage.converted(to: .bytes).value)
        let suspendedMB = megabytes(fromBytes: payload.memoryMetrics?.averageSuspendedMemory.averageMeasurement
            .converted(to: .bytes).value)
        let probe = BackgroundMemorySummary.summarise(MemoryProbe.log.all(), from: payload.timeStampBegin,
                                                      to: payload.timeStampEnd)
        guard earnsReport(counts: counts, peakMB: peakMB, probe: probe) else { return [] }

        var r = CrashReport(kind: .exitCounts)
        r.peakMemoryMb = peakMB
        r.suspendedMemoryMb = suspendedMB
        r.backgroundMemory = probe
        r.occurredAt = iso.string(from: payload.timeStampEnd)
        let meta = payload.metaData
        describe(&r, appVersion: payload.latestApplicationVersion, build: meta?.applicationBuildVersion,
                 osVersion: meta?.osVersion, device: meta?.deviceType, architecture: meta?.platformArchitecture,
                 isTestFlight: meta?.isTestFlightApp, lowPowerMode: meta?.lowPowerModeEnabled)
        r.exitCounts = counts
        return [r.finalised()]
    }

    // MARK: - Shared

    /// The fields every diagnostic has. `applicationVersion` comes from the DIAGNOSTIC, not from the running
    /// app: a payload can span an app update, and the header says so explicitly -- "each MXDiagnostic subclass
    /// will contain its own application version string ... should be inspected prior to processing".
    private static func base(_ kind: CrashReport.Kind, _ d: MXDiagnostic, at when: String?) -> CrashReport {
        var r = CrashReport(kind: kind)
        r.occurredAt = when
        let meta = d.metaData
        describe(&r, appVersion: d.applicationVersion, build: meta.applicationBuildVersion,
                 osVersion: meta.osVersion, device: meta.deviceType, architecture: meta.platformArchitecture,
                 isTestFlight: meta.isTestFlightApp, lowPowerMode: meta.lowPowerModeEnabled)
        return r
    }

    private static func attach(_ r: inout CrashReport, _ tree: MXCallStackTree) {
        let parsed = CrashReport.stack(fromJSON: tree.jsonRepresentation())
        r.callStack = parsed.stack
        r.callStackTruncated = parsed.truncated ? true : nil
    }
}
