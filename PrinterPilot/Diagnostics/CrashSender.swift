import Foundation
import OSLog

/// Delivers queued crash reports to the hub, and keeps every one it could not deliver.
///
/// THE RULE IS ONE LINE: **a report leaves the queue only on a 2xx.** Everything else -- the Mac asleep, the
/// phone on mobile data, the hub not yet paired, an older hub with no `/v1/crashes` route, a 500 -- holds the
/// report for a later attempt. Each of those looks like a permanent refusal at the moment it happens and is
/// not one:
///
///  * **401 / 403** is the normal state of a phone that has not been paired yet. The report predates pairing;
///    discarding it would lose the crash of a customer whose first run crashed.
///  * **404** is a hub that has not been updated. It updates on the customer's schedule, not ours.
///  * **400 / 422** is our own bug on one side or the other, and it is still the only copy of that crash.
///
/// A STUCK REPORT CANNOT BLOCK THE OTHERS, which is what makes "hold everything" safe: `flush` walks the
/// whole queue and a failure on one report does not stop the next. A report that genuinely can never be
/// delivered therefore sits there harmlessly until `CrashOutbox.maxPending` evicts it as the oldest.
/// Where a crash report can go RIGHT NOW besides the address saved in Settings. A phone paired by code has no saved
/// address, so without this its reports had nowhere to go and the crashes that mattered most were never delivered.
struct CrashRoute {
    /// A home-network door the app is using (found on the Wi-Fi), with its token.
    var lan: (url: URL, token: String)?
    /// Sends the encoded report through the relay and returns the hub's HTTP status, or nil when nothing answered.
    /// Present whenever the relay connection exists, which is exactly when the customer is out of the house.
    var relay: (@Sendable (Data) async -> Int?)?
}
typealias CrashRouteProvider = @Sendable () async -> CrashRoute

struct CrashSender {

    private static let log = Logger(subsystem: "com.owlkaltd.printerpilot", category: "crash-sender")

    /// What one `flush` did. Returned rather than logged-and-forgotten so a test can assert on it.
    struct Outcome: Equatable {
        var delivered = 0
        /// Still queued: it will be tried again on a later launch.
        var held = 0
        /// No hub address or no token, so nothing was attempted. Not a failure: pairing has not happened yet.
        var notConfigured = false
    }

    let outbox: CrashOutbox
    let settings: HubSettings
    let session: URLSession
    /// Short on purpose. A crash report is never urgent and must never make a launch feel slow.
    let timeout: TimeInterval

    /// Asked at each flush, because the answer changes as the phone moves between networks.
    let routeProvider: CrashRouteProvider?

    init(outbox: CrashOutbox, settings: HubSettings, session: URLSession = .hub, timeout: TimeInterval = 20,
         routeProvider: CrashRouteProvider? = nil) {
        self.routeProvider = routeProvider
        self.outbox = outbox
        self.settings = settings
        self.session = session
        self.timeout = timeout
    }

    static func request(base: URL, token: String, body: Data, timeout: TimeInterval) -> URLRequest {
        var r = URLRequest(url: base.appendingPathComponent("v1/crashes"), timeoutInterval: timeout)
        r.httpMethod = "POST"
        r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        r.setValue("application/json", forHTTPHeaderField: "Accept")
        r.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        r.httpBody = body
        // A crash report must never compete with what the customer is doing right now.
        r.networkServiceType = .background
        return r
    }

    /// Tries every queued report once. Never throws: see `CrashReporter` for why.
    @discardableResult
    func flush() async -> Outcome {
        var outcome = Outcome()
        let reports = outbox.pending()
        guard !reports.isEmpty else { return outcome }

        // The saved address wins (it is what the customer set), then one the app found, then the relay.
        //
        // UNLESS THE PLATFORM WILL NOT LOAD THE SAVED ONE. A saved address ATS refuses (`CleartextReach`) is not a
        // preference, it is a shut door: preferring it here skipped the found address entirely and spent an attempt
        // on a request that never left the phone. Same invariant as `AppModel.loadableSavedLAN`; the fallback chain
        // below is otherwise untouched.
        let extra = await routeProvider?() ?? CrashRoute()
        var lan: (url: URL, token: String)?
        if let saved = settings.baseURL, !settings.token.isEmpty, CleartextReach.permitsLoad(saved) {
            lan = (HubTLS.shared.secured(saved), settings.token)
        } else {
            lan = extra.lan
        }
        let relay = extra.relay
        guard lan != nil || relay != nil else {
            outcome.notConfigured = true
            outcome.held = reports.count
            return outcome
        }

        for report in reports {
            guard let body = try? report.encoded() else {
                // Encoding a report that was DECODED from disk a moment ago should be impossible. Held
                // rather than dropped, because this branch being reachable at all means something is wrong
                // with our understanding, not with the report.
                outcome.held += 1
                continue
            }
            var status: Int?
            if let lan {
                let request = Self.request(base: lan.url, token: lan.token, body: body, timeout: timeout)
                do {
                    let (_, response) = try await session.data(for: request)
                    status = (response as? HTTPURLResponse)?.statusCode
                } catch {
                    status = nil
                }
            }
            // Not a 2xx on the home network (or no home network at all): the relay reaches the Mac from anywhere.
            if !(status.map { (200..<300).contains($0) } ?? false), let relay {
                status = await relay(body)
            }
            if let status, (200..<300).contains(status) {
                outbox.markDelivered(id: report.id)
                outcome.delivered += 1
            } else {
                outcome.held += 1
                Self.log.notice("holding crash report \(report.id, privacy: .public) — hub answered \(status.map(String.init) ?? "nothing", privacy: .public)")
            }
        }
        return outcome
    }
}
