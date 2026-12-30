import Foundation
import Network

/// A hub the phone found announcing itself on the Wi-Fi (Bonjour `_printerpilot._tcp`).
struct DiscoveredHub: Equatable, Sendable {
    static let serviceType = "_printerpilot._tcp"
    var name: String
    var host: String      // the Mac's `.local` name
    var port: Int
    var ip: String?       // its address, kept as a second try in case the name does not resolve
    /// The hub's relay routing public key, if it announced one. A HINT for skipping other Macs, never proof.
    var hubId: String?

    /// Reads the hub's announcement. Nil if it does not say where the hub is, or says something unusable.
    init?(name: String, txt: [String: String]) {
        guard let host = txt["host"], !host.isEmpty else { return nil }
        let port = Int(txt["port"] ?? "") ?? HubSettings.defaultPort
        guard (1...65535).contains(port), HubSettings.baseURL(from: host) != nil, !host.contains("/") else { return nil }
        self.name = txt["name"] ?? name
        self.host = host
        self.port = port
        if let id = txt["id"], !id.isEmpty { self.hubId = id }
        if let ip = txt["ip"], !ip.isEmpty, !ip.contains("/"), HubSettings.baseURL(from: ip) != nil { self.ip = ip }
    }

    /// How to reach it, best first, written the way `HubSettings.address` is.
    var addresses: [String] {
        [Self.format(host, port), ip.map { Self.format($0, port) }].compactMap { $0 }
    }

    static func format(_ host: String, _ port: Int) -> String {
        port == HubSettings.defaultPort ? host : "\(host):\(port)"
    }
}

struct HubSearch: Equatable, Sendable {
    var hubs: [DiscoveredHub] = []
    /// The phone was not allowed to look at the local network (iPhone Settings > PrinterPilot > Local Network).
    var blocked = false
}

protocol HubFinder: Sendable {
    func search(timeout: TimeInterval) async -> HubSearch
}

/// Looks for the hub with Bonjour. Returns shortly after the first hub appears, or empty after `timeout`.
final class BonjourHubFinder: HubFinder {
    /// kDNSServiceErr_PolicyDenied: the customer said no to the Local Network question.
    static let policyDenied: Int32 = -65570

    func search(timeout: TimeInterval) async -> HubSearch {
        await withCheckedContinuation { cont in
            let run = Run(cont)
            let queue = DispatchQueue(label: "printerpilot.hubfinder")
            let browser = NWBrowser(for: .bonjourWithTXTRecord(type: DiscoveredHub.serviceType, domain: nil), using: .tcp)
            run.browser = browser
            browser.stateUpdateHandler = { state in
                switch state {
                case .waiting(let error), .failed(let error):
                    if case .dns(let code) = error, code == Self.policyDenied { run.finish(blocked: true) }
                    else if case .failed = state { run.finish(blocked: false) }
                default: break
                }
            }
            browser.browseResultsChangedHandler = { results, _ in
                var hubs: [DiscoveredHub] = []
                for r in results {
                    guard case .service(let name, _, _, _) = r.endpoint,
                          case .bonjour(let record) = r.metadata,
                          let hub = DiscoveredHub(name: name, txt: record.dictionary) else { continue }
                    hubs.append(hub)
                }
                run.found(hubs, queue: queue)
            }
            browser.start(queue: queue)
            queue.asyncAfter(deadline: .now() + timeout) { run.finish(blocked: false) }
        }
    }

    private final class Run: @unchecked Sendable {
        private let lock = NSLock()
        /// `NWBrowser`'s state and result handlers fire repeatedly BY DESIGN, and the timeout below fires as
        /// well, so three independent callers can reach `finish`. This used to be guarded by a hand-rolled
        /// lock-and-nil here -- correct, but a second copy of the invariant that killed `ping()`, sitting in
        /// the one place a reader would not think to check it. One tested implementation instead.
        private let once: ResumeOnce<HubSearch, Never>
        private var hubs: [DiscoveredHub] = []
        private var graceStarted = false
        var browser: NWBrowser?
        init(_ c: CheckedContinuation<HubSearch, Never>) {
            // A dropped callback means no hub was found, which is also what "nothing answered" looks like.
            once = ResumeOnce(c, whenDropped: .success(HubSearch()))
        }

        func found(_ new: [DiscoveredHub], queue: DispatchQueue) {
            lock.lock(); hubs = new
            let start = !new.isEmpty && !graceStarted
            if start { graceStarted = true }
            lock.unlock()
            // A second hub on the same Wi-Fi announces within a moment of the first.
            if start { queue.asyncAfter(deadline: .now() + 0.8) { self.finish(blocked: false) } }
        }

        func finish(blocked: Bool) {
            lock.lock()
            let result = HubSearch(hubs: hubs, blocked: blocked && hubs.isEmpty)
            lock.unlock()
            // Only the caller that actually resumed cancels the browser; the losers return having done nothing.
            guard once.resume(returning: result) else { return }
            browser?.cancel()
        }
    }
}

extension DiscoveredHub {
    /// What the customer sees. They know their Mac by its name; they have never seen an address.
    var title: String { "PrinterPilot on \(name)" }
}

extension DiscoveredHub {
    /// The Mac's Bonjour name without `.local`.
    var hostLabel: String { host.hasSuffix(".local") ? String(host.dropLast(".local".count)) : host }

    /// One button title per hub, and no two alike. Two Macs can carry the same display name ("the user's Mac"), and two
    /// identical buttons are a coin flip. Names that are already different are left exactly as they are; a clash is told
    /// apart by the Mac's network name, then by its address, then by a number as a last resort.
    static func titles(for hubs: [DiscoveredHub]) -> [String] {
        var titles = hubs.map(\.title)
        func clashing() -> Set<String> { Set(Dictionary(grouping: titles, by: { $0 }).filter { $1.count > 1 }.keys) }
        var clash = clashing()
        guard !clash.isEmpty else { return titles }
        for (i, h) in hubs.enumerated() where clash.contains(titles[i]) { titles[i] += " (\(h.hostLabel))" }
        clash = clashing()
        for (i, h) in hubs.enumerated() where clash.contains(titles[i]) { if let ip = h.ip { titles[i] += " (\(ip))" } }
        clash = clashing()
        var seen: [String: Int] = [:]
        for i in titles.indices where clash.contains(titles[i]) { seen[titles[i], default: 0] += 1; titles[i] += " #\(seen[titles[i]]!)" }
        return titles
    }
}
