import Foundation
import UserNotifications

/// The notification centre, wrapped so the rules below are testable without a phone.
protocol LocalNotificationCentre {
    func add(_ request: UNNotificationRequest) async throws
    func authorizationStatus() async -> UNAuthorizationStatus
    func requestAuthorization() async -> Bool
    func setBadge(_ count: Int) async
}

/// `add(_:)` is not restated: UNUserNotificationCenter already has an `async throws` one and
/// redeclaring it here would call itself.
extension UNUserNotificationCenter: LocalNotificationCentre {
    func authorizationStatus() async -> UNAuthorizationStatus { await notificationSettings().authorizationStatus }
    func requestAuthorization() async -> Bool {
        (try? await requestAuthorization(options: [.alert, .sound, .badge])) ?? false
    }
    func setBadge(_ count: Int) async { try? await setBadgeCount(max(0, count)) }
}

/// RAISES A REAL NOTIFICATION WHEN A PRINTER SAYS SOMETHING, so the alert reaches the phone with
/// the app in the background.
///
/// WHY LOCAL AS WELL AS PUSH. The hub can now send (`hub/printerpilot_hub/push.py`, driven by
/// `print_notices.py`), but only for print-state transitions and driver alerts, and only once a
/// customer has an Apple key set up — with none, the hub says so in a sentence and sends nothing.
/// So this is the other half: every alert the app sees while it is RUNNING, delivered whether or
/// not the app is in front. What neither half covers is an alert raised while the app is fully
/// suspended AND no Apple key exists; that gap is real and is not papered over.
///
/// WHEN PUSH DOES LAND, this must not double up. `AlertReadState.announcedIds` is the one ledger
/// both routes write: `AppDelegate` records a push's `alert_id` into it, so the next sweep here
/// skips what the push already said.
@MainActor
final class AlertNotifier {
    /// An alert older than this is history, not news. Without it, a first launch against a hub
    /// holding a day of alerts would fire a day of notifications at once.
    static let maxAge: TimeInterval = 15 * 60
    /// Most notifications we will raise in one sweep, NEWEST FIRST. A hub that returns forty
    /// alerts at once is a hub having a bad day, and forty banners is not how the customer should
    /// find out. The overflow is not lost and is not re-queued: every one of those rows is in the
    /// list, counted as unread, and on the icon badge. What it loses is a banner, which is the
    /// right thing to lose in a burst.
    static let maxPerSweep = 5

    private let centre: LocalNotificationCentre
    private let read: AlertReadState
    private let prefs: NotificationPrefs
    /// The last number written to the app icon, so an unchanged count costs nothing.
    private var lastBadge: Int?

    init(centre: LocalNotificationCentre = UNUserNotificationCenter.current(),
         read: AlertReadState, prefs: NotificationPrefs) {
        self.centre = centre
        self.read = read
        self.prefs = prefs
    }

    /// Which rows are worth a notification right now: new to us, not muted, and recent.
    /// Pure, so the whole rule is a unit test.
    static func due(_ items: [AlertFeedItem], now: Date, wasAnnounced: (String) -> Bool,
                    isOn: (NotificationPrefs.Event) -> Bool) -> [AlertFeedItem] {
        let fresh = items.filter { item in
            guard !wasAnnounced(item.id) else { return false }
            guard isOn(item.category.mutePreference) else { return false }
            let age = now.timeIntervalSince(item.at)
            // A negative age is a clock skew between the hub and the phone, not a future alert.
            return age <= maxAge
        }
        // SEVERITY FIRST, THEN NEWEST. Sorting by time alone meant eight prints finishing together
        // on a farm could fill all five slots and crowd out the one that FAILED -- the only row in
        // the set the customer actually had to act on. Errors, then warnings, then the rest.
        return fresh
            .sorted { lhs, rhs in
                let l = severity(lhs.level), r = severity(rhs.level)
                return l == r ? lhs.at > rhs.at : l > r
            }
            .prefix(maxPerSweep)
            .map { $0 }
    }

    private static func severity(_ level: AlertLevel) -> Int {
        switch level {
        case .error: return 2
        case .warn: return 1
        case .info: return 0
        }
    }

    /// Raise what is due, record it, and set the app icon's badge to the unread count.
    ///
    /// A MUTED CATEGORY STILL COUNTS AS ANNOUNCED. Otherwise un-muting "print finished" tomorrow
    /// would announce yesterday's finished prints, which is a re-engagement ping — the one thing
    /// these notifications must never be.
    func sweep(items: [AlertFeedItem], now: Date = Date()) async {
        await refreshBadge(items: items)
        // THE FAST EXIT COMES BEFORE THE AUTHORISATION CHECK. `authorizationStatus()` is a round
        // trip to the notification daemon, and this runs on every hub update -- several times a
        // second during a print. Nothing new means nothing to ask about.
        let candidates = items.filter { !read.wasAnnounced($0.id) && now.timeIntervalSince($0.at) <= Self.maxAge }
        guard !candidates.isEmpty else { return }
        // `.provisional` and `.ephemeral` can show notifications too, and `NotificationAuthorizer`
        // already treats them as granted. Requiring `.authorized` here meant a provisional grant
        // was authorised everywhere except the one place that actually raises anything.
        let status = await centre.authorizationStatus()
        guard status == .authorized || status == .provisional || status == .ephemeral else { return }

        var announced: [String] = []
        let due = Self.due(items, now: now, wasAnnounced: read.wasAnnounced, isOn: prefs.isOn)
        for item in due {
            do {
                try await centre.add(Self.request(for: item))
                announced.append(item.id)
            } catch {
                // NOT marked announced. A banner that iOS refused has not been delivered, and
                // recording it as announced would lose the alert for good; the next sweep retries.
                // It is still in the list and still counted as unread either way.
                continue
            }
        }
        // A MUTED OR OVERFLOWING ROW IS MARKED ANNOUNCED, AND A FAILED ONE IS NOT.
        //
        // Muted: otherwise un-muting "print finished" tomorrow would announce yesterday's finished
        // prints, which is a re-engagement ping — the one thing these must never be.
        // Overflowing: the sixth alert in one burst loses its BANNER on purpose; it keeps its row,
        // its unread mark and its place on the badge. Re-queueing it would turn a burst into a
        // drip-feed of banners instead of suppressing it.
        let spent = candidates.filter { item in
            announced.contains(item.id) || !prefs.isOn(item.category.mutePreference)
                || !due.contains(where: { $0.id == item.id })
        }
        read.markAnnounced(spent.map(\.id))
    }

    /// The app icon's number is the UNREAD count, so it goes when the list is read and not when
    /// the hub's alerts are deleted.
    ///
    /// Cached, because this is called on every hub update and `setBadgeCount` is a round trip to
    /// the notification daemon. During a print the count does not move for minutes at a time.
    func refreshBadge(items: [AlertFeedItem]) async {
        let count = read.unreadCount(items)
        guard count != lastBadge else { return }
        lastBadge = count
        await centre.setBadge(count)
    }

    static func request(for item: AlertFeedItem) -> UNNotificationRequest {
        let c = UNMutableNotificationContent()
        c.title = item.category.title
        c.subtitle = item.printerName
        var body = item.text
        if let job = item.jobName, !job.isEmpty, !item.text.contains(job) { body += "\n\(job)" }
        body += "\n\(item.category.advice)"
        c.body = body
        c.sound = item.level == .info ? nil : .default
        // One thread per printer, so a machine having a bad morning is one stack and not twelve
        // separate banners.
        c.threadIdentifier = item.printerId
        c.userInfo = ["printerId": item.printerId, "alertId": item.id, "category": item.category.rawValue]
        // `nil` trigger means deliver now. The identifier is the row's id, so the same alert can
        // never arrive twice even if the ledger is lost.
        return UNNotificationRequest(identifier: item.id, content: c, trigger: nil)
    }
}
