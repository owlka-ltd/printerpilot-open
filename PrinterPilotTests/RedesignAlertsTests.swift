import SwiftUI
import UserNotifications
import XCTest
@testable import PrinterPilot

/// The bell (phone-19), the failure alert (phone-05, 17) and the notification's buttons (phone-18).
@MainActor
final class RedesignAlertsTests: XCTestCase {
    /// THE CATEGORY IDS AND BUTTONS ARE THE HUB'S (print_notices.PUSH_CATEGORIES). Stop is foreground: a print is never
    /// stopped from the lock screen. MUTANT: rename a category, drop a button, or make Stop act in the background.
    func testNotificationCategoriesMatchTheHubAndStopOpensTheApp() {
        let cats = Dictionary(uniqueKeysWithValues: NotificationActions.categories().map { ($0.identifier, $0) })
        XCTAssertEqual(Set(cats.keys), ["PP_RUNOUT", "PP_PAUSED", "PP_PLATE_EMPTY", "PP_PRINTER"])
        XCTAssertEqual(cats["PP_RUNOUT"]?.actions.map(\.title), ["Load filament", "Resume"])
        XCTAssertEqual(cats["PP_PAUSED"]?.actions.map(\.title), ["Resume", "Stop…"])
        XCTAssertEqual(cats["PP_PLATE_EMPTY"]?.actions.map(\.title), ["Pause", "Stop…", "It's fine"])
        XCTAssertEqual(cats["PP_PRINTER"]?.actions.count, 0)
        for c in cats.values {
            for a in c.actions {
                if a.identifier == NotificationActions.ID.stop || a.identifier == NotificationActions.ID.load {
                    XCTAssertTrue(a.options.contains(.foreground), "\(a.title) opens the app")
                } else {
                    XCTAssertTrue(a.options.contains(.authenticationRequired), "\(a.title) needs the phone unlocked")
                    XCTAssertFalse(a.options.contains(.foreground))
                }
            }
        }
    }

    /// Each button means what the card's button means. MUTANT: Stop mapped to a send.
    func testEachNotificationButtonMapsToTheCardsMeaning() {
        let info: [AnyHashable: Any] = ["printer_id": "h3c", "alert_id": "h3c|plate-empty"]
        XCTAssertEqual(NotificationActions.intent(action: NotificationActions.ID.stop, info: info), .confirmStop(printerId: "h3c"))
        XCTAssertEqual(NotificationActions.intent(action: NotificationActions.ID.load, info: info), .openFilament(printerId: "h3c"))
        XCTAssertEqual(NotificationActions.intent(action: NotificationActions.ID.resume, info: info), .send(action: "resume", printerId: "h3c"))
        XCTAssertEqual(NotificationActions.intent(action: NotificationActions.ID.pause, info: info), .send(action: "pause", printerId: "h3c"))
        XCTAssertEqual(NotificationActions.intent(action: NotificationActions.ID.itsFine, info: info),
                       .clearAlert(printerId: "h3c", alertId: "plate-empty"))
        XCTAssertEqual(NotificationActions.intent(action: "unknown", info: info), .open)
    }

    /// A plate-empty push's plain tap opens its one-screen alert; other pushes do not. MUTANT: category ignored.
    func testACheckPushOpensTheFailureAlert() {
        XCTAssertEqual(NotificationTap.checkAlert(in: ["aps": ["category": "PP_PLATE_EMPTY"], "printer_id": "sv", "alert_id": "sv|plate-empty"]),
                       AlertOpenRequest(printerId: "sv", alertId: "plate-empty"))
        XCTAssertNil(NotificationTap.checkAlert(in: ["aps": ["category": "PP_PAUSED"], "printer_id": "sv"]))
    }

    /// "It's fine" is sent at once and can be UNDONE any time its bell row is there, through the hub's restore route; when the
    /// printer no longer reports it, the row says so. MUTANT: Undo removes the row without asking the hub, or calls clear again.
    func testItsFineIsSentAndUndoAsksTheHubToRestoreIt() async {
        var ps = RedesignFixtures.printers()
        ps[1].alerts = [.init(id: FlexString("plate-empty"), at: Date(), level: .error, text: "The plate looks empty.")]
        let hub = MockHub(ticking: false)
        await hub.replacePrinters(ps)
        let undo = FineUndo()
        let card = OverviewCard(id: "sv08-max|plate_empty|plate-empty", printerId: "sv08-max", printerName: "SV", kind: "plate_empty",
                                severity: "check", title: "Nothing seems to be on the plate", alertId: "plate-empty")
        let problem = await undo.answer(card: card, alertId: "plate-empty", said: "It's fine", hub: { hub }, after: {})
        XCTAssertNil(problem)
        let cleared = await hub.clearedAlertIds
        XCTAssertEqual(cleared, ["plate-empty"], "sent at once, for that one alert")
        XCTAssertTrue(undo.isPending(card.id), "the card is hidden and the bell keeps a row")
        let live1 = await hub.db[1].alerts.count
        XCTAssertEqual(live1, 0)
        await undo.undo(cardId: card.id, hub: { hub }, after: {})
        let restored = await hub.restoredAlertIds
        XCTAssertEqual(restored, ["plate-empty"], "Undo asks the hub to show it again")
        XCTAssertFalse(undo.isPending(card.id))
        let live2 = await hub.db[1].alerts.map(\.id.value)
        XCTAssertEqual(live2, ["plate-empty"], "the alert is back")
        // A second Undo for something the printer no longer reports says so instead of pretending.
        _ = await undo.answer(card: card, alertId: "plate-empty", said: "It's fine", hub: { hub }, after: {})
        undo.restore = { _, _, _ in false }
        await undo.undo(cardId: card.id, hub: { hub }, after: {})
        XCTAssertEqual(undo.answered.first?.note, "The printer no longer reports this, so there is nothing to show again.")
    }

    /// Seen is not fixed. MUTANT: a read live alert shown as Fixed.
    func testSeenIsNotFixed() {
        XCTAssertEqual(BellStatus.forLive(read: true), .seenNotFixed)
        XCTAssertEqual(BellStatus.forLive(read: false), .unread)
        let rec = AlertFeedItem(id: "p|recovered|a|1", printerId: "p", printerName: "P", jobName: nil, category: .printFinished,
                                level: .info, text: "x", at: Date(), derived: false, recovered: true)
        XCTAssertEqual(BellStatus.forHistory(rec), .fixed)
        XCTAssertEqual(BellStatus.seenNotFixed.words, "Seen, not fixed")
    }

    /// The bell lists open cards with their buttons, and a live alert with a card is drawn once.
    func testTheBellShowsOpenCardsWithTheirButtons() async {
        var ps = RedesignFixtures.printers()
        ps[1].alerts = [.init(id: FlexString("plate-empty"), at: Date().addingTimeInterval(-120), level: .error,
                              text: "The plate looks empty.")]
        let (app, _) = await RedesignFixtures.app(ps)
        let view = RedesignFixtures.env(AlertsView(), app)
        let found = await HostedUI.identifiers(in: view, size: CGSize(width: 393, height: 1400), wait: 1.5)
        let ids = HostedUI.ids(found)
        XCTAssertTrue(ids.contains("bellCard-paused_runout"), "\(ids.sorted())")
        XCTAssertTrue(ids.contains("bellCard-plate_empty"))
        XCTAssertTrue(ids.contains("cardButton-its_fine"))
        await RedesignFixtures.shot("phone-19-bell-alerts", view, wait: 1.5)
    }

    /// phone-05: the failure alert has the camera, Pause, Stop print, Live camera and It's fine.
    func testTheFailureAlertScreen() async {
        var ps = RedesignFixtures.printers()
        ps[1].alerts = [.init(id: FlexString("plate-empty"), at: Date().addingTimeInterval(-120), level: .error,
                              text: "The plate looks empty.")]
        ps[1].job?.objects = .init(total: 6, skipped: 0, skippedNames: nil, current: nil)
        let (app, hub) = await RedesignFixtures.app(ps)
        guard let card = app.store.overviewState.overview?.cards(for: "sv08-max").first(where: { $0.kind == "plate_empty" }) else {
            return XCTFail("no plate card")
        }
        XCTAssertEqual(AlertOpenRequest(printerId: "sv08-max", alertId: "plate-empty").card(in: app.store.overviewState.overview)?.id, card.id)
        let view = RedesignFixtures.env(FailureAlertView(card: card, store: app.store, hub: hub), app)
        let found = await HostedUI.identifiers(in: view, wait: 1.5)
        let ids = HostedUI.ids(found)
        XCTAssertTrue(ids.contains("failureAlert"))
        // The headline is the card's title and the body sits under it, not joined into one sentence.
        XCTAssertEqual(card.title, "Nothing seems to be on the plate")
        // The empty-plate card does not offer skip_object, so there is no "Skip that object" even though the file names six.
        XCTAssertFalse(FailureAlertView.offersSkip(card: card, printer: app.store.printer(id: "sv08-max")))
        var withSkip = card
        withSkip.buttons.append(.init(action: "skip_object", label: "Skip that object"))
        XCTAssertTrue(FailureAlertView.offersSkip(card: withSkip, printer: app.store.printer(id: "sv08-max")))
        await RedesignFixtures.shot("phone-05-failure-alert", view, wait: 1.5)
    }

    /// THE LIVE ACTIVITY'S BUTTONS: Pause and Resume act in place through the app's command path; Stop… opens the app at the
    /// confirm and never stops by itself. MUTANT: StopPrintIntent.openAppWhenRun = false, or routed to a send.
    func testLiveActivityIntentsRouteLikeTheCardsButtons() async {
        XCTAssertTrue(StopPrintIntent.openAppWhenRun, "Stop opens the app")
        XCTAssertFalse(PausePrintIntent.openAppWhenRun)
        XCTAssertFalse(ResumePrintIntent.openAppWhenRun)
        XCTAssertEqual(StopPrintIntent(printerId: "sv").route, .confirmStop(printerId: "sv"))
        XCTAssertEqual(PausePrintIntent(printerId: "sv").route, .pause(printerId: "sv"))
        XCTAssertEqual(ResumePrintIntent(printerId: "sv").route, .resume(printerId: "sv"))
        // The same meaning as the notification's buttons, so one handler serves both doors.
        for r in [PrintActivityIntents.Route.pause(printerId: "sv"), .resume(printerId: "sv"), .confirmStop(printerId: "sv")] {
            let viaNotification = NotificationActions.intent(action: r.notificationAction, info: ["printer_id": r.printerId])
            switch r {
            case .pause: XCTAssertEqual(viaNotification, .send(action: "pause", printerId: "sv"))
            case .resume: XCTAssertEqual(viaNotification, .send(action: "resume", printerId: "sv"))
            case .confirmStop: XCTAssertEqual(viaNotification, .confirmStop(printerId: "sv"))
            }
        }
        // perform() hands the route to the app's handler and nothing else.
        var got: [PrintActivityIntents.Route] = []
        let old = PrintActivityIntents.handler
        PrintActivityIntents.handler = { got.append($0) }
        _ = try? await StopPrintIntent(printerId: "sv").perform()
        _ = try? await PausePrintIntent(printerId: "sv").perform()
        PrintActivityIntents.handler = old
        XCTAssertEqual(got, [.confirmStop(printerId: "sv"), .pause(printerId: "sv")])
    }
}
