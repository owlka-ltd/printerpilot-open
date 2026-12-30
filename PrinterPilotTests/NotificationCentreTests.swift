import UserNotifications
import XCTest
@testable import PrinterPilot

/// The notification centre: what the list carries, what gets announced, and what "unread" means.
@MainActor
final class NotificationCentreTests: XCTestCase {
    private let now = Date(timeIntervalSince1970: 1_767_000_000)

    private func alert(_ level: AlertLevel, _ text: String, id: String = UUID().uuidString,
                       ago: TimeInterval = 60, kind: String? = nil) -> PrinterAlert {
        PrinterAlert(id: FlexString(id), at: now.addingTimeInterval(-ago), level: level, text: text, kind: kind)
    }

    private func printer(_ id: String = "sv08", name: String? = nil, state: PrinterState = .printing,
                         online: Bool = true, alerts: [PrinterAlert] = [], file: String? = "bracket.gcode") -> Printer {
        Printer(id: id, name: name ?? id.uppercased(), family: .moonraker, brand: "B", model: "M",
                shape: .corexy_enclosed, tier: .control, online: online, state: state,
                job: file.map { .init(file: $0, startedAt: nil, progress: 0.5) },
                alerts: alerts)
    }

    private func scratchDefaults(_ name: String = UUID().uuidString) -> UserDefaults {
        let d = UserDefaults(suiteName: "pp.tests.\(name)")!
        d.removePersistentDomain(forName: "pp.tests.\(name)")
        return d
    }

    // MARK: History (aged-out notes) is drawn but is never attention

    private func historical(_ id: String, resolution: String = "no_longer_reported", dismissed: Bool? = nil,
                            endedAgo: TimeInterval = 3600) -> PrinterAlert {
        PrinterAlert(id: FlexString(id), at: now.addingTimeInterval(-endedAgo - 600), level: .info,
                     text: "Filament jam. No longer reported.", live: false,
                     resolvedAt: now.addingTimeInterval(-endedAgo), resolution: resolution, dismissed: dismissed)
    }

    func testHistoryRowsAreListedNewestEndedFirstAndNeverCounted() {
        let p = printer(alerts: [alert(.warn, "Hot", id: "live")])
        var withHistory = p
        withHistory.alertHistory = [historical("old", endedAgo: 7200), historical("newer", endedAgo: 60)]
        XCTAssertEqual(AlertFeed.history(printers: [withHistory]).map(\.text).count, 2)
        XCTAssertTrue(AlertFeed.history(printers: [withHistory]).first!.at > AlertFeed.history(printers: [withHistory]).last!.at)
        // The unread ledger and the badge are built from `items`, which must not see history at all.
        XCTAssertEqual(AlertFeed.items(printers: [withHistory], now: now).count, 1)
    }

    func testANoteHeDismissedDoesNotComeBackAsHistory() {
        var p = printer()
        p.alertHistory = [historical("a", dismissed: true), historical("b", resolution: "cleared_by_hand"), historical("c")]
        XCTAssertEqual(AlertFeed.history(printers: [p]).count, 1, "Clear must not look like it did nothing")
    }

    func testAHistoryRowAlsoInTheLiveListIsNotDrawnTwice() {
        var p = printer(alerts: [alert(.info, "x", id: "same")])
        p.alertHistory = [historical("same")]
        XCTAssertTrue(AlertFeed.history(printers: [p]).isEmpty)
    }

    func testAHubWithNoHistoryKeyDecodesToEmptyHistory() throws {
        let json = #"{"id":"p","name":"P","family":"moonraker","shape":"corexy_enclosed","tier":"control","online":true,"state":"idle"}"#
        XCTAssertEqual(try HubCoding.decode(Printer.self, from: Data(json.utf8)).alertHistory, [])
    }

    // MARK: What a row carries

    /// The user's list: the printer name, the job name, the time, and what to do about it.
    func testEveryRowNamesThePrinterTheJobTheTimeAndWhatToDo() {
        let p = printer("sv08", name: "SV08 Max", alerts: [alert(.error, "Thermal runaway on the hotend.")])
        let rows = AlertFeed.items(printers: [p], now: now)
        XCTAssertEqual(rows.count, 1)
        let r = rows[0]
        XCTAssertEqual(r.printerName, "SV08 Max")
        XCTAssertEqual(r.jobName, "bracket.gcode", "a row with no job name cannot say which print broke")
        XCTAssertEqual(r.at, now.addingTimeInterval(-60))
        XCTAssertFalse(r.category.advice.isEmpty, "every row must say what to do about it")
        XCTAssertFalse(r.category.title.isEmpty)
    }

    func testEveryCategoryHasATitleAnAdviceAndAMuteSwitch() {
        for c in AlertCategory.allCases {
            XCTAssertFalse(c.title.isEmpty, "\(c) has no title")
            XCTAssertFalse(c.advice.isEmpty, "\(c) does not say what to do")
            XCTAssertNotNil(NotificationPrefs.Event(rawValue: c.mutePreference.rawValue),
                            "\(c) mutes on a switch the hub has never heard of")
        }
    }

    // MARK: Classification

    /// The two fixture alerts both mention a spool. Only one of them is a runout, and only the
    /// ORDER of the matching rules tells them apart.
    func testARunoutIsNotFiledAsAPauseAndAPauseIsNotFiledAsARunout() {
        XCTAssertEqual(AlertFeed.category(for: alert(.error, "Filament ran out, 34% in. The print stopped on layer 71.")),
                       .filamentRunout)
        XCTAssertEqual(AlertFeed.category(for: alert(.warn, "Paused on layer 188: the white spool on tool 2 is nearly empty.")),
                       .printPaused, "nearly empty is not out")
    }

    func testTheCategoriesOwnerNamedAreAllReachable() {
        XCTAssertEqual(AlertFeed.category(for: alert(.info, "Print finished after 5h 36m.")), .printFinished)
        XCTAssertEqual(AlertFeed.category(for: alert(.error, "Print failed: the first layer did not stick.")), .printFailed)
        XCTAssertEqual(AlertFeed.category(for: alert(.info, "Print cancelled from the printer's screen.")), .printCancelled)
        XCTAssertEqual(AlertFeed.category(for: alert(.error, "HMS 0300-0100-0002-0001: nozzle temperature malfunction.")), .errorCode)
        XCTAssertEqual(AlertFeed.category(for: alert(.warn, "The camera check thinks something came loose.")), .aiFailure)
        XCTAssertEqual(AlertFeed.category(for: alert(.warn, "Lost connection to the printer.")), .printerOffline)
        XCTAssertEqual(AlertFeed.category(for: alert(.warn, "Bed levelling needs doing.")), .needsAttention)
    }

    /// H3C: a file the printer refused at the start was announced as "Print finished" with "Take the plate off",
    /// because "inCOMPLETE" contains "complete". MUTANT: match the finished words with `containsAny` again. A1: HMS
    /// 0500_0500_0001_0007 "Fatal fault: MQTT Command verification failed" was announced as "Print failed" while the
    /// print carried on. A health message is never a print's outcome. MUTANT: drop the `hms-` guard in
    /// `AlertFeed.category(for:)`.
    func testAnHmsThatSaysFailedIsNotAFailedPrint() {
        let verify = alert(.error, "Fatal fault: MQTT Command verification failed. Please update Studio/Suite (including "
                           + "the network plugin) or Handy to the latest version, then restart the software and try again.",
                           id: "hms-0500_0500_0001_0007")
        XCTAssertEqual(AlertFeed.category(for: verify), .errorCode)
        let quiet = alert(.info, "Bambu A1 refused a command from PrinterPilot: it only takes commands from Bambu's own "
                          + "apps. The print itself is not affected.", id: "hms-0500_0500_0001_0007")
        XCTAssertEqual(AlertFeed.category(for: quiet), .needsAttention)
        // The hub's own `kind` still wins, and a runout HMS is still a runout.
        XCTAssertEqual(AlertFeed.category(for: alert(.error, "x failed", id: "print-error-1", kind: "print_failed")), .printFailed)
        XCTAssertEqual(AlertFeed.category(for: alert(.error, "Serious problem: AMS lite Slot 1 filament has run out",
                                                     id: "hms-1200_2000_0002_0001")), .filamentRunout)
    }

    func testAnIncompleteFileIsNotAFinishedPrint() {
        let refused = alert(.error, "The printer reported a problem: The slice file is incomplete. Please re-slice the model.")
        XCTAssertNotEqual(AlertFeed.category(for: refused), .printFinished)
        XCTAssertEqual(AlertFeed.category(for: refused), .errorCode)
        XCTAssertEqual(AlertFeed.category(for: alert(.info, "Print complete.")), .printFinished)
    }

    /// Matching prose is a fallback with an expiry. The moment the hub stamps a kind, it wins.
    func testAKindFromTheHubBeatsTheProse() {
        let a = alert(.info, "Paused on layer 12.", kind: "print_complete")
        XCTAssertEqual(AlertFeed.category(for: a), .printFinished,
                       "the hub's own word must override the text match")
    }

    func testAnUnknownKindFallsBackToTheProseRatherThanVanishing() {
        let a = alert(.error, "Filament ran out, 34% in.", kind: "something_new_the_app_has_not_met")
        XCTAssertEqual(AlertFeed.category(for: a), .filamentRunout)
    }

    // MARK: The offline row the hub never stores

    /// `hub/printerpilot_hub/state.py:19` deliberately does not persist offline alerts, so before
    /// this a printer that had stopped answering had no row at all.
    func testAnOfflinePrinterGetsARowEvenThoughTheHubStoresNone() {
        let rows = AlertFeed.items(printers: [printer("a1", name: "Bambu A1", state: .offline, online: false, file: nil)],
                                   now: now)
        XCTAssertEqual(rows.count, 1)
        XCTAssertEqual(rows[0].category, .printerOffline)
        XCTAssertTrue(rows[0].derived)
        XCTAssertEqual(rows[0].id, "a1|offline", "the id must be stable or reading it will not stick")
    }

    func testAPrinterThatCameBackGetsNoOfflineRow() {
        let back = printer("a1", state: .idle, online: true, file: nil)
        XCTAssertTrue(AlertFeed.items(printers: [back], droppedOffline: ["a1"], now: now).isEmpty,
                      "a printer that is answering again is not news here")
    }

    /// THE REVIEWER CAUGHT THIS: the hub DOES send a row for an unreachable printer.
    /// `manager._printer_raw` mints `{"id": "offline", ...}` when a driver is not connected and
    /// `state.merge_alerts` appends it to what it returns (`state.py:119`). The app derived its own
    /// row as well, with the id `<printer>|offline` -- byte for byte the id the hub's row gets.
    /// Two rows, the same `Identifiable` id in one `ForEach`, and a badge reading 2 for one
    /// unreachable printer.
    func testAnOfflinePrinterGetsExactlyOneRowWhenTheHubSendsItsOwn() {
        let hubRow = PrinterAlert(id: FlexString("offline"), at: now, level: .warn,
                                  text: "The hub is still trying to reach this printer.")
        let p = printer("a1", name: "Bambu A1", state: .offline, online: false,
                        alerts: [hubRow], file: nil)
        let rows = AlertFeed.items(printers: [p], now: now)
        XCTAssertEqual(rows.count, 1, "the hub's row and a derived one are the same row")
        XCTAssertEqual(Set(rows.map(\.id)).count, rows.count, "duplicate Identifiable ids in a ForEach")
        XCTAssertEqual(rows[0].category, .printerOffline,
                       "\"still trying to reach\" matches no keyword, so it used to read Needs attention")
        XCTAssertTrue(rows[0].derived, "a condition has no honest timestamp and must not render one")
    }

    /// The hub's `driver-error` row is a condition too, and it was being filed by its prose.
    func testTheHubsDriverErrorRowIsClassifiedByItsIdNotItsWording() {
        let row = PrinterAlert(id: FlexString("driver-error"), at: now, level: .error,
                               text: "Status failed: TimeoutError")
        let rows = AlertFeed.items(printers: [printer("sv08", alerts: [row])], now: now)
        XCTAssertEqual(rows.count, 1)
        XCTAssertEqual(rows[0].category, .errorCode)
        XCTAssertTrue(rows[0].derived)
    }

    /// A driver-error has a CONSTANT id and a fresh `at` on every poll, so clearing the ledger only
    /// for `|offline` meant the second driver failure on a printer arrived already read and silent.
    func testASecondDriverErrorIsAnnouncedAgainAfterTheDriverRecovered() {
        let read = AlertReadState(defaults: scratchDefaults("driver"))
        let broken = printer("sv08", alerts: [PrinterAlert(id: FlexString("driver-error"), at: now,
                                                           level: .error, text: "Status failed: OSError")])
        let healthy = printer("sv08", state: .printing, online: true)

        let first = AlertFeed.items(printers: [broken], now: now)
        read.markRead(first)
        read.markAnnounced(first.map(\.id))

        read.forget(AlertFeed.recoveredTransientIds(printers: [healthy], remembered: read.remembered))

        let second = AlertFeed.items(printers: [broken], now: now.addingTimeInterval(600))
        XCTAssertEqual(read.unreadCount(second), 1, "the second driver failure must be unread again")
        XCTAssertFalse(read.wasAnnounced(second[0].id))
    }

    func testRecoveryClearsNothingForAPrinterStillInTrouble() {
        let read = AlertReadState(defaults: scratchDefaults("still"))
        read.markAnnounced(["sv08|driver-error", "a1|offline"])
        let both = [printer("sv08", state: .error, online: true,
                            alerts: [PrinterAlert(id: FlexString("driver-error"), at: now, level: .error, text: "x")]),
                    printer("a1", state: .offline, online: false, file: nil)]
        XCTAssertTrue(AlertFeed.recoveredTransientIds(printers: both, remembered: read.remembered).isEmpty,
                      "clearing while still broken would re-announce the same condition every poll")
    }

    /// A real alert keeps its ledger entry when the printer recovers: it is an EVENT, and it
    /// happened, so re-announcing it would be a second banner for one occurrence.
    func testRecoveryDoesNotForgetOrdinaryAlerts() {
        let read = AlertReadState(defaults: scratchDefaults("events"))
        read.markAnnounced(["sv08|a-1", "sv08|offline"])
        let healthy = printer("sv08", state: .printing, online: true)
        let cleared = AlertFeed.recoveredTransientIds(printers: [healthy], remembered: read.remembered)
        XCTAssertEqual(cleared, ["sv08|offline"], "only the condition is forgotten")
    }

    /// Offline, back, offline again is TWO pieces of news. The row id is the same both times, so
    /// without clearing the ledger on recovery the second outage would be silent.
    func testASecondOutageIsAnnouncedAgainAfterThePrinterCameBack() {
        let read = AlertReadState(defaults: scratchDefaults("outage"))
        let down = printer("a1", state: .offline, online: false, file: nil)
        let up = printer("a1", state: .idle, online: true, file: nil)

        let first = AlertFeed.items(printers: [down], now: now)
        XCTAssertEqual(read.unreadCount(first), 1)
        read.markRead(first)
        read.markAnnounced(first.map(\.id))
        XCTAssertEqual(read.unreadCount(first), 0)

        // It answers again.
        read.forget(AlertFeed.recoveredTransientIds(printers: [up], remembered: read.remembered))

        let second = AlertFeed.items(printers: [down], now: now.addingTimeInterval(600))
        XCTAssertEqual(read.unreadCount(second), 1, "the second outage must be unread again")
        XCTAssertFalse(read.wasAnnounced(second[0].id), "and must be announceable again")
    }

    func testRowsAreNewestFirstAcrossEveryPrinter() {
        let a = printer("a", alerts: [alert(.info, "older", id: "o", ago: 600)])
        let b = printer("b", alerts: [alert(.info, "newer", id: "n", ago: 10)])
        XCTAssertEqual(AlertFeed.items(printers: [a, b], now: now).map(\.text), ["newer", "older"])
    }

    // MARK: Unread

    /// The badge used to be `printers.reduce(0) { $0 + $1.alerts.count }` and the only way to
    /// clear it was Clear, which DELETES the alerts on the hub.
    func testReadingTheListClearsTheBadgeWithoutDeletingAnything() {
        let read = AlertReadState(defaults: scratchDefaults())
        let p = printer(alerts: [alert(.error, "one", id: "1"), alert(.warn, "two", id: "2")])
        let rows = AlertFeed.items(printers: [p], now: now)
        XCTAssertEqual(read.unreadCount(rows), 2)
        read.markRead(rows)
        XCTAssertEqual(read.unreadCount(rows), 0, "the badge must clear on reading")
        XCTAssertEqual(AlertFeed.items(printers: [p], now: now).count, 2, "nothing was thrown away")
    }

    func testAnAlertArrivingAfterTheListWasReadIsStillUnread() {
        let read = AlertReadState(defaults: scratchDefaults())
        let p = printer(alerts: [alert(.error, "one", id: "1")])
        read.markRead(AlertFeed.items(printers: [p], now: now))
        let later = printer(alerts: [alert(.error, "one", id: "1"), alert(.warn, "two", id: "2", ago: 5)])
        XCTAssertEqual(read.unreadCount(AlertFeed.items(printers: [later], now: now)), 1)
    }

    func testUnreadSurvivesARelaunch() {
        let defaults = scratchDefaults("relaunch")
        let p = printer(alerts: [alert(.error, "one", id: "1"), alert(.warn, "two", id: "2")])
        let rows = AlertFeed.items(printers: [p], now: now)
        AlertReadState(defaults: defaults).markRead([rows[0]])
        XCTAssertEqual(AlertReadState(defaults: defaults).unreadCount(rows), 1,
                       "what was read must still be read after a relaunch")
    }

    func testTheRememberedSetIsCappedSoItCannotGrowForever() {
        let fresh = (0..<10).map { "fresh-\($0)" }
        let all = Set((0..<(AlertReadState.maxRemembered + 50)).map { "old-\($0)" }).union(fresh)
        let pruned = AlertReadState.prune(all, keeping: fresh)
        XCTAssertLessThanOrEqual(pruned.count, AlertReadState.maxRemembered)
        for id in fresh { XCTAssertTrue(pruned.contains(id), "the ids we were just told about must survive") }
    }

    // MARK: What gets announced

    private func prefsAllOn() -> NotificationPrefs {
        let p = NotificationPrefs(defaults: scratchDefaults("prefs-on"))
        for e in NotificationPrefs.Event.allCases { p.set(e, true) }
        return p
    }

    func testAMutedCategoryIsNotAnnouncedAndTheRestStillAre() {
        let prefs = prefsAllOn()
        prefs.set(.printComplete, false)
        let rows = AlertFeed.items(printers: [
            printer("a", alerts: [alert(.info, "Print finished after 5h.", id: "done", ago: 30)]),
            printer("b", alerts: [alert(.error, "Filament ran out.", id: "out", ago: 30)]),
        ], now: now)
        let due = AlertNotifier.due(rows, now: now, wasAnnounced: { _ in false }, isOn: prefs.isOn)
        XCTAssertEqual(due.map(\.id).sorted(), ["b|out"],
                       "turning off just print-finished must leave the runout alone")
    }

    /// A 30-second poll re-reads the same alerts. Without a ledger that is a banner every 30 s.
    func testAnAlertIsAnnouncedOnceNoMatterHowOftenWePoll() {
        let read = AlertReadState(defaults: scratchDefaults("announce"))
        let prefs = prefsAllOn()
        let rows = AlertFeed.items(printers: [printer(alerts: [alert(.error, "Filament ran out.", id: "x", ago: 30)])],
                                   now: now)
        let first = AlertNotifier.due(rows, now: now, wasAnnounced: read.wasAnnounced, isOn: prefs.isOn)
        XCTAssertEqual(first.count, 1)
        read.markAnnounced(first.map(\.id))
        XCTAssertTrue(AlertNotifier.due(rows, now: now, wasAnnounced: read.wasAnnounced, isOn: prefs.isOn).isEmpty,
                      "the same alert must not be announced twice")
    }

    /// A first launch against a hub holding a day of alerts must not fire a day of banners.
    func testHistoryIsNotAnnouncedOnAFirstLaunch() {
        let old = AlertFeed.items(printers: [printer(alerts: [alert(.error, "Failed overnight.", id: "old",
                                                                   ago: 6 * 3_600)])], now: now)
        XCTAssertTrue(AlertNotifier.due(old, now: now, wasAnnounced: { _ in false }, isOn: { _ in true }).isEmpty,
                      "an alert from six hours ago is history, not news")
    }

    func testABurstIsCappedToAHandfulOfBanners() {
        let alerts = (0..<20).map { alert(.error, "fault \($0)", id: "f\($0)", ago: 30) }
        let rows = AlertFeed.items(printers: [printer(alerts: alerts)], now: now)
        let due = AlertNotifier.due(rows, now: now, wasAnnounced: { _ in false }, isOn: { _ in true })
        XCTAssertEqual(due.count, AlertNotifier.maxPerSweep)
        XCTAssertEqual(rows.count, 20, "the overflow is still in the list, which is where it must stay")
    }

    /// A farm finishing eight prints at once could fill all five banner slots with "finished" and
    /// crowd out the one that FAILED -- the only row in the set needing action.
    func testAFailureBeatsFiveFinishesForTheLastBannerSlot() {
        var alerts = (0..<8).map { alert(.info, "Print finished \($0).", id: "done\($0)", ago: 30) }
        alerts.append(alert(.error, "Print failed: it came off the bed.", id: "bad", ago: 31))
        let rows = AlertFeed.items(printers: [printer(alerts: alerts)], now: now)
        let due = AlertNotifier.due(rows, now: now, wasAnnounced: { _ in false }, isOn: { _ in true })
        XCTAssertEqual(due.count, AlertNotifier.maxPerSweep)
        XCTAssertEqual(due.first?.id, "sv08|bad", "the failure must take the first slot, not the newest finish")
    }

    /// A banner iOS refused has NOT been delivered. Marking it announced would lose the alert for
    /// good; the next sweep has to retry it.
    func testABannerIosRefusedIsRetriedOnTheNextSweep() async {
        let centre = FakeNotificationCentre(status: .authorized, failAdds: true)
        let read = AlertReadState(defaults: scratchDefaults("refused"))
        let rows = AlertFeed.items(printers: [printer(alerts: [alert(.error, "Filament ran out.", id: "x", ago: 30)])],
                                   now: now)
        await AlertNotifier(centre: centre, read: read, prefs: prefsAllOn()).sweep(items: rows, now: now)
        XCTAssertFalse(read.wasAnnounced(rows[0].id), "a refused banner is not a delivery")

        centre.failAdds = false
        await AlertNotifier(centre: centre, read: read, prefs: prefsAllOn()).sweep(items: rows, now: now)
        XCTAssertEqual(centre.added.count, 1, "the retry must actually send it")
        XCTAssertTrue(read.wasAnnounced(rows[0].id))
    }

    /// A provisional grant can show notifications, and `NotificationAuthorizer` already counts it
    /// as granted. Requiring `.authorized` in the sweep made it authorised everywhere except the
    /// one place that raises anything.
    func testAProvisionalGrantStillGetsItsBanners() async {
        let centre = FakeNotificationCentre(status: .provisional)
        let read = AlertReadState(defaults: scratchDefaults("prov"))
        let rows = AlertFeed.items(printers: [printer(alerts: [alert(.error, "Filament ran out.", id: "x", ago: 30)])],
                                   now: now)
        await AlertNotifier(centre: centre, read: read, prefs: prefsAllOn()).sweep(items: rows, now: now)
        XCTAssertEqual(centre.added.count, 1)
    }

    /// `authorizationStatus()` is a round trip to the notification daemon and the sweep runs on
    /// every hub update -- several times a second during a print.
    func testASweepWithNothingNewAsksTheSystemNothing() async {
        let centre = FakeNotificationCentre(status: .authorized)
        let read = AlertReadState(defaults: scratchDefaults("quiet"))
        let rows = AlertFeed.items(printers: [printer(alerts: [alert(.error, "old", id: "x", ago: 6 * 3_600)])],
                                   now: now)
        await AlertNotifier(centre: centre, read: read, prefs: prefsAllOn()).sweep(items: rows, now: now)
        XCTAssertEqual(centre.statusChecks, 0, "nothing new means nothing to ask about")
    }

    /// The badge is written on every hub update, and during a print the count does not move.
    func testTheBadgeIsWrittenOnceForAnUnchangedCount() async {
        let centre = FakeNotificationCentre(status: .authorized)
        let read = AlertReadState(defaults: scratchDefaults("badge"))
        let notifier = AlertNotifier(centre: centre, read: read, prefs: prefsAllOn())
        let rows = AlertFeed.items(printers: [printer(alerts: [alert(.error, "x", id: "x", ago: 30)])], now: now)
        await notifier.sweep(items: rows, now: now)
        await notifier.sweep(items: rows, now: now)
        await notifier.sweep(items: rows, now: now)
        XCTAssertEqual(centre.badgeWrites, 1, "an unchanged badge must cost nothing")
    }

    func testTheNotificationItselfCarriesThePrinterTheFileAndTheAdvice() {
        let p = printer("sv08", name: "SV08 Max", alerts: [alert(.error, "Filament ran out.", id: "x", ago: 30)])
        let row = AlertFeed.items(printers: [p], now: now)[0]
        let request = AlertNotifier.request(for: row)
        XCTAssertEqual(request.identifier, row.id, "the identifier must dedupe a repeat at the iOS level")
        XCTAssertEqual(request.content.subtitle, "SV08 Max")
        XCTAssertEqual(request.content.title, AlertCategory.filamentRunout.title)
        XCTAssertTrue(request.content.body.contains("bracket.gcode"), "which print: \(request.content.body)")
        XCTAssertTrue(request.content.body.contains(AlertCategory.filamentRunout.advice),
                      "what to do: \(request.content.body)")
        XCTAssertEqual(request.content.threadIdentifier, "sv08")
        XCTAssertEqual(request.content.userInfo["printerId"] as? String, "sv08",
                       "a tap must be able to find the printer")
    }

    func testAnInfoAlertIsSilentAndAnErrorIsNot() {
        let info = AlertFeed.items(printers: [printer("a", alerts: [alert(.info, "Print finished.", id: "i")])], now: now)[0]
        let err = AlertFeed.items(printers: [printer("b", alerts: [alert(.error, "Thermal runaway.", id: "e")])], now: now)[0]
        XCTAssertNil(AlertNotifier.request(for: info).content.sound)
        XCTAssertNotNil(AlertNotifier.request(for: err).content.sound)
    }

    // MARK: The sweep, end to end

    func testTheSweepAnnouncesOnlyOnceAndSetsTheBadgeToTheUnreadCount() async {
        let centre = FakeNotificationCentre(status: .authorized)
        let read = AlertReadState(defaults: scratchDefaults("sweep"))
        let notifier = AlertNotifier(centre: centre, read: read, prefs: prefsAllOn())
        let rows = AlertFeed.items(printers: [printer(alerts: [alert(.error, "Filament ran out.", id: "x", ago: 30)])],
                                   now: now)
        await notifier.sweep(items: rows, now: now)
        XCTAssertEqual(centre.added.count, 1)
        XCTAssertEqual(centre.badge, 1, "the icon badge is the unread count")
        await notifier.sweep(items: rows, now: now)
        XCTAssertEqual(centre.added.count, 1, "a second sweep of the same alerts must add nothing")
    }

    /// Nothing may be raised before the customer has said yes, and the badge is still kept right
    /// so the bell is correct whether or not they ever do.
    func testNothingIsRaisedWithoutAuthorisation() async {
        let centre = FakeNotificationCentre(status: .notDetermined)
        let read = AlertReadState(defaults: scratchDefaults("unauth"))
        let notifier = AlertNotifier(centre: centre, read: read, prefs: prefsAllOn())
        let rows = AlertFeed.items(printers: [printer(alerts: [alert(.error, "Filament ran out.", id: "x", ago: 30)])],
                                   now: now)
        await notifier.sweep(items: rows, now: now)
        XCTAssertTrue(centre.added.isEmpty)
        XCTAssertEqual(centre.badge, 1)
        XCTAssertFalse(centre.didRequestAuthorization,
                       "the sweep must never be the thing that asks: that is the customer's moment")
    }

    /// Asked at the wrong moment, a decline is permanent.
    func testAuthorisationIsAskedOnceAndNotAgainAfterADecline() async {
        let fresh = FakeNotificationCentre(status: .notDetermined, grant: true)
        _ = await NotificationAuthorizer.requestIfNeeded(centre: fresh, onGrant: {})
        XCTAssertTrue(fresh.didRequestAuthorization)

        let denied = FakeNotificationCentre(status: .denied)
        let ok = await NotificationAuthorizer.requestIfNeeded(centre: denied, onGrant: {})
        XCTAssertFalse(ok)
        XCTAssertFalse(denied.didRequestAuthorization, "iOS will not re-prompt; asking again is noise")

        let already = FakeNotificationCentre(status: .authorized)
        let alreadyOK = await NotificationAuthorizer.requestIfNeeded(centre: already, onGrant: {})
        XCTAssertTrue(alreadyOK)
        XCTAssertFalse(already.didRequestAuthorization)
    }

    // MARK: A muted alert must not come back as a ping later

    /// Un-muting "print finished" tomorrow must not announce yesterday's finished prints:
    /// nothing re-engagement-shaped is ever sent.
    func testUnmutingACategoryDoesNotAnnounceWhatWasMuted() async {
        let centre = FakeNotificationCentre(status: .authorized)
        let read = AlertReadState(defaults: scratchDefaults("unmute"))
        let prefs = prefsAllOn()
        prefs.set(.printComplete, false)
        let notifier = AlertNotifier(centre: centre, read: read, prefs: prefs)
        let rows = AlertFeed.items(printers: [printer(alerts: [alert(.info, "Print finished.", id: "d", ago: 30)])],
                                   now: now)
        await notifier.sweep(items: rows, now: now)
        XCTAssertTrue(centre.added.isEmpty)

        prefs.set(.printComplete, true)
        await AlertNotifier(centre: centre, read: read, prefs: prefs).sweep(items: rows, now: now)
        XCTAssertTrue(centre.added.isEmpty, "a muted alert is spent, not stored up")
    }
}

/// Stands in for `UNUserNotificationCenter`, which cannot be driven from a unit test.
final class FakeNotificationCentre: LocalNotificationCentre, @unchecked Sendable {
    private(set) var added: [UNNotificationRequest] = []
    private(set) var badge = 0
    private(set) var badgeWrites = 0
    private(set) var statusChecks = 0
    private(set) var didRequestAuthorization = false
    /// Stands in for iOS refusing to schedule, which `UNUserNotificationCenter.add` reports by
    /// throwing.
    var failAdds = false
    private var status: UNAuthorizationStatus
    private let grant: Bool

    struct Refused: Error {}

    init(status: UNAuthorizationStatus, grant: Bool = false, failAdds: Bool = false) {
        self.status = status
        self.grant = grant
        self.failAdds = failAdds
    }

    func add(_ request: UNNotificationRequest) async throws {
        if failAdds { throw Refused() }
        added.append(request)
    }
    func authorizationStatus() async -> UNAuthorizationStatus {
        statusChecks += 1
        return status
    }
    func requestAuthorization() async -> Bool {
        didRequestAuthorization = true
        if grant { status = .authorized }
        return grant
    }
    func setBadge(_ count: Int) async {
        badge = count
        badgeWrites += 1
    }
}
