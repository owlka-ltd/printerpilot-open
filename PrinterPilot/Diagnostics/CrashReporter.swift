import Foundation
import MetricKit
import OSLog

/// Crash reporting for PrinterPilot: MetricKit in, the customer's own hub out.
///
/// Two crashes that day had no nameable cause. This is what makes the next one nameable.
///
/// ## Why MetricKit and nothing else
///
/// `NSSetUncaughtExceptionHandler` misses every Swift runtime trap -- a force-unwrap of nil, an array index
/// out of range, an arithmetic overflow -- which is most of what actually kills a Swift app. Installing
/// signal handlers to catch those means running non-reentrant code on a dying process, which is unsafe and
/// is itself a source of crashes. MetricKit is the OS doing the capture out of process, so there is no
/// in-process handler to go wrong, and it is part of iOS: no dependency, no SDK, nothing phoning anyone.
///
/// ## Why nothing leaves the customer's machine
///
/// Reports go to THIS customer's hub on THEIR Mac. `docs/POLICY-LICENCES.md`: the iPhone binary has zero
/// third-party code and staying there costs nothing. A crash service would add a dependency tree and a
/// privacy disclosure that contradicts the shape of the product, which is that their Mac is the backend.
///
/// ## Why it drains `pastDiagnosticPayloads` instead of waiting
///
/// `didReceiveDiagnosticPayloads` is documented as arriving "atleast once per day", not next launch. Waiting
/// for it would have meant today's crashes were nameable tomorrow. `pastDiagnosticPayloads` is readable
/// immediately on launch, so both routes are wired and the outbox's content-hash dedupe makes reading the
/// same payload on twenty launches cost one report.
///
/// ## Why every failure here is swallowed, and why that is correct exactly here
///
/// **A crash reporter that crashes the app is worse than no crash reporter.** It would turn one crash into a
/// launch loop the customer cannot escape, and the thing that broke would be the thing meant to explain what
/// broke. So every entry point catches, logs and returns; no error from this subsystem is ever raised into
/// the app.
///
/// **DO NOT "fix" that by propagating these errors.** This is the deliberate exception to the project's
/// usual rule that a swallowed error is a bug. The signal is not lost -- it goes to `OSLog` under
/// `com.owlkaltd.printerpilot`, and a report the hub never took stays in the outbox and is counted.
///
/// Honest about the limit: this covers Swift errors and bad values. A Swift runtime TRAP inside this code
/// could still take the process down, because no `catch` in the language can stop one. The defence against
/// that is that this code force-unwraps nothing, subscripts nothing and asserts nothing -- not a `try`.
final class CrashReporter: NSObject, MXMetricManagerSubscriber {

    private static let log = Logger(subsystem: "com.owlkaltd.printerpilot", category: "crash-reporter")

    /// The one the app uses. Built lazily so nothing touches the disk until `start()`.
    static let shared = CrashReporter()

    private let outbox: CrashOutbox
    private let settings: HubSettings
    private let session: URLSession
    private var started = false
    /// Set by `AppModel` once it exists. Where a report can go when no address is saved in Settings.
    nonisolated(unsafe) var routeProvider: CrashRouteProvider?

    init(outbox: CrashOutbox = CrashOutbox(), settings: HubSettings = HubSettings(),
         session: URLSession = .hub) {
        self.outbox = outbox
        self.settings = settings
        self.session = session
        super.init()
    }

    /// Subscribe, collect whatever MetricKit is already holding, and try to deliver the backlog.
    ///
    /// Safe to call more than once; only the first call does anything. Returns immediately -- the collecting
    /// and sending happen off the main thread, because a launch must not wait for either.
    func start() {
        guard !started else { return }
        started = true
        MXMetricManager.shared.add(self)
        Task { @MainActor in MemoryProbe.start() }
        Task.detached(priority: .utility) { [weak self] in
            self?.collectPast()
            await self?.flush()
        }
    }

    /// Whatever MetricKit has kept for us, read at launch rather than waited for. See the type docs.
    func collectPast() {
        let manager = MXMetricManager.shared
        ingest(diagnostics: manager.pastDiagnosticPayloads, metrics: manager.pastPayloads)
    }

    @discardableResult
    func flush() async -> CrashSender.Outcome {
        let sender = CrashSender(outbox: outbox, settings: settings, session: session, routeProvider: routeProvider)
        let outcome = await sender.flush()
        if outcome.delivered > 0 || outcome.held > 0 {
            Self.log.notice("crash reports: \(outcome.delivered, privacy: .public) delivered, \(outcome.held, privacy: .public) held")
        }
        return outcome
    }

    func pendingCount() -> Int { outbox.pendingCount() }

    /// A report the app made itself (an ignored tap), queued and sent now. Same outbox, same hub, same hold-until-2xx.
    func file(_ report: CrashReport) {
        guard outbox.enqueue(report) else { return }
        Task.detached(priority: .utility) { [weak self] in await self?.flush() }
    }

    // MARK: - MXMetricManagerSubscriber
    //
    // Both are called on a background queue by MetricKit, and both are spelled `didReceive(_:)` IN SWIFT,
    // overloaded on the payload type. The Objective-C selectors are `didReceiveDiagnosticPayloads:` and
    // `didReceiveMetricPayloads:`, and writing those names in Swift is a compile error:
    // `@available(swift, obsoleted: 3, renamed: "didReceive(_:)")`.
    //
    // This file carried the Objective-C names until the whole-target type-check was run, and the per-file
    // check that preceded it could not see it either: the protocol conformance only has to be satisfied
    // when the type is compiled against the module, and a probe that merely PASSES an
    // `MXMetricManagerSubscriber` as an argument — which is what was written — never checks that this type
    // implements the right methods. Had it compiled, these would simply never have been called.

    func didReceive(_ payloads: [MXDiagnosticPayload]) {
        ingest(diagnostics: payloads, metrics: [])
        Task.detached(priority: .utility) { [weak self] in await self?.flush() }
    }

    func didReceive(_ payloads: [MXMetricPayload]) {
        ingest(diagnostics: [], metrics: payloads)
        Task.detached(priority: .utility) { [weak self] in await self?.flush() }
    }

    // MARK: - Internals

    /// Translate and queue. One payload that cannot be read must not cost the others, so each is taken on its
    /// own and a failure is logged and stepped over.
    private func ingest(diagnostics: [MXDiagnosticPayload], metrics: [MXMetricPayload]) {
        var queued = 0
        for payload in diagnostics {
            for report in MetricKitTranslator.reports(from: payload) where outbox.enqueue(report) { queued += 1 }
        }
        for payload in metrics {
            for report in MetricKitTranslator.reports(from: payload) where outbox.enqueue(report) { queued += 1 }
        }
        if queued > 0 {
            Self.log.notice("queued \(queued, privacy: .public) new crash/diagnostic report(s) for the hub")
        }
    }
}
