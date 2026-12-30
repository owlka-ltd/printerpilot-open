import Foundation
import os
import UIKit

/// One step a screen took, for the record: what happened and when. CONTENT-FREE by construction: an event name the code
/// chose (`camera.close.tap`) and a monotonic time, nothing the customer typed, no file name, no printer, no address.
struct Breadcrumb: Codable, Equatable, Sendable {
    /// A fixed name from the code, never built from data.
    var event: String
    /// Milliseconds of `ProcessInfo.systemUptime`: monotonic, so the gaps between steps are true even across a clock change.
    var ms: Int
}

/// THE LAST FEW STEPS THE INTERFACE TOOK, so the next "I tapped it and nothing happened" names itself.
///
/// WHY THIS EXISTS. His screen recording shows the camera's X swelling under his finger six or seven times over three seconds while
/// the screen stayed open and the app kept drawing every frame. It never reproduced in the simulator, so the cause is a likely one
/// (`GlassIconButton`), not a measured one. These steps say, next time, whether the button's action ran, whether the close was asked
/// for, and when the screen actually went.
///
/// A small ring held in memory, on the main thread. It leaves the phone only inside an `ignored_tap` report, which goes to
/// the customer's own hub like every crash report (`CrashReporter.file`), never to a service.
@MainActor
enum UIBreadcrumbs {
    static let cap = 40
    private(set) static var trail: [Breadcrumb] = []
    /// The clock, replaceable by a test.
    static var now: () -> Int = { Int(ProcessInfo.processInfo.systemUptime * 1000) }
    private static let log = Logger(subsystem: "com.owlkaltd.printerpilot", category: "ui-steps")

    static func note(_ event: String) {
        let crumb = Breadcrumb(event: event, ms: now())
        trail.append(crumb)
        if trail.count > cap { trail.removeFirst(trail.count - cap) }
        log.info("\(event, privacy: .public) at \(crumb.ms, privacy: .public)")
    }

    static func reset() { trail = [] }
}

/// Watches ONE close button: the second tap of a close that has not happened within `patience` is an ignored tap.
/// Pure, so the rule is a test and not a hope.
struct CloseTapWatch: Equatable {
    static let patience = 1_000
    private(set) var firstTapMs: Int?
    private(set) var reported = false

    /// A tap on the close button. Returns how long the first tap has gone unanswered when THIS tap proves the close was
    /// ignored (once per showing of the screen), or nil.
    mutating func tapped(at ms: Int) -> Int? {
        guard let first = firstTapMs else { firstTapMs = ms; return nil }
        let waited = ms - first
        guard waited >= Self.patience, !reported else { return nil }
        reported = true
        return waited
    }

    /// The screen went: the close worked, whatever happened before.
    mutating func gone() { firstTapMs = nil; reported = false }
}

extension CrashReport {
    /// The report for a close button that was tapped and did not close: which control, how long it was ignored, and the
    /// recent steps. Described with the RUNNING build, because there is no MetricKit payload here to take it from.
    static func ignoredTap(control: String, ignoredForMs: Int, trail: [Breadcrumb], at date: Date = Date(),
                           info: [String: Any]? = Bundle.main.infoDictionary) -> CrashReport {
        var r = CrashReport(kind: .ignoredTap)
        r.ignoredControl = control
        r.ignoredForMs = ignoredForMs
        r.breadcrumbs = trail
        r.occurredAt = ISO8601DateFormatter().string(from: date)
        r.appVersion = info?["CFBundleShortVersionString"] as? String
        r.build = info?["CFBundleVersion"] as? String
        r.osVersion = "iOS \(ProcessInfo.processInfo.operatingSystemVersionString)"
        var sys = utsname()
        uname(&sys)
        r.device = withUnsafeBytes(of: &sys.machine) { String(decoding: $0.prefix { $0 != 0 }, as: UTF8.self) }
        return r.finalised()
    }
}
