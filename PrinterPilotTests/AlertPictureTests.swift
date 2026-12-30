import SwiftUI
import XCTest
@testable import PrinterPilot

/// Wave 3 in the app: the picture a push carried, on its alert row, its bell card and the Home strip; and the two new reel
/// strips (`ams_damp`, `reel_runs_out`).
final class AlertPictureTests: XCTestCase {
    private func overview(_ cardJSON: String) throws -> HubOverview {
        let json = """
        {"at": "2026-12-14T10:00:00Z", "verdict": {"tone": "needs", "headline": "One printer needs you"},
         "printers": [], "cards": [\(cardJSON)]}
        """
        return try HubCoding.decode(HubOverview.self, from: Data(json.utf8))
    }

    // MARK: The wire

    func testACardCarriesItsPictureAndAnOldHubsCardHasNone() throws {
        let with = try overview(#"{"id": "c1", "printer_id": "a1", "kind": "paused", "severity": "paused", "title": "A1 is paused", "picture_url": "/v1/notices/n1/picture", "buttons": []}"#)
        XCTAssertEqual(with.cards.first?.pictureUrl, "/v1/notices/n1/picture")
        XCTAssertEqual(with.cards.first.flatMap(NoticeCardRules.picture), "/v1/notices/n1/picture")
        let old = try overview(#"{"id": "c1", "printer_id": "a1", "kind": "paused", "severity": "paused", "title": "A1 is paused", "buttons": []}"#)
        XCTAssertNil(old.cards.first?.pictureUrl)
        let empty = try overview(#"{"id": "c1", "kind": "paused", "severity": "paused", "title": "t", "picture_url": "", "buttons": []}"#)
        XCTAssertNil(empty.cards.first.flatMap(NoticeCardRules.picture), "an empty string is no picture")
    }

    func testAnAlertRowCarriesThePictureOfItsPush() throws {
        let alert = try HubCoding.decode(PrinterAlert.self, from: Data(#"""
            {"id": "print-complete", "at": "2026-12-14T10:00:00Z", "level": "info", "text": "Print finished",
             "picture_url": "/v1/notices/n9/picture"}
            """#.utf8))
        XCTAssertEqual(alert.pictureUrl, "/v1/notices/n9/picture")
        var p = MockHub.fixturePrinters(now: Date()).first!
        p.alerts = [alert]
        let item = try XCTUnwrap(AlertFeed.items(printers: [p]).first { $0.id.hasSuffix("|print-complete") })
        XCTAssertEqual(item.pictureUrl, "/v1/notices/n9/picture")
        XCTAssertEqual(NoticeCardRules.picture(item), "/v1/notices/n9/picture")
        var recovered = item
        recovered.recovered = true
        XCTAssertNil(NoticeCardRules.picture(recovered), "a 'Resolved' record draws no picture")
    }

    // MARK: The new strips

    private func card(_ kind: String, buttons: [OverviewCard.Button]) -> OverviewCard {
        var c = OverviewCard(id: "h3c|\(kind)|a", printerId: "h3c", printerName: "Bambu H3C", kind: kind, severity: "check",
                             title: "H3C: AMS 1 is getting damp (46%)", alertId: "ams-damp-1", buttons: buttons)
        c.placement = "beside"
        return c
    }

    func testTheReelStripsOpenTheFilamentSectionAndEveryOtherCardItsPrinter() {
        XCTAssertEqual(NoticeCardRules.opens(card("ams_damp", buttons: [])), .filament)
        XCTAssertEqual(NoticeCardRules.opens(card("reel_runs_out", buttons: [])), .filament)
        XCTAssertNil(NoticeCardRules.opens(card("paused_runout", buttons: [])))
        XCTAssertNil(NoticeCardRules.opens(card("alert", buttons: [])))
    }

    func testTheDampStripKeepsDismissAndIveDriedItBesideThePrint() {
        let c = card("ams_damp", buttons: [.init(action: "dismiss", label: "Dismiss", args: ["alert_id": "ams-damp-1"]),
                                           .init(action: "dried_it", label: "I've dried it", args: ["alert_id": "ams-damp-1#done"])])
        var p = MockHub.fixturePrinters(now: Date()).first { $0.state == .printing }!
        p.id = "h3c"
        let drawn = CardAction.drawable(c, printer: p, beneathPrintingCard: true)
        XCTAssertEqual(drawn.map(\.0.label), ["Dismiss", "I've dried it"], "both kept on the strip under the printing card")
        XCTAssertEqual(drawn.map(\.1), [.clearOne(alertId: "ams-damp-1"), .clearOne(alertId: "ams-damp-1#done")],
                       "each answers the alert its own button names")
        XCTAssertFalse(HomeCardChoice.replacesPrinter(c, printing: true), "beside the print, never in place of it")
    }

    func testTheRunsOutStripHasOnlyDismiss() {
        let c = card("reel_runs_out", buttons: [.init(action: "dismiss", label: "Dismiss", args: ["alert_id": "runs-out-2"])])
        XCTAssertEqual(CardAction.drawable(c).map(\.1), [.clearOne(alertId: "runs-out-2")])
    }

    func testTheBellSaysDoneForIveDriedItNotDismissed() {
        XCTAssertEqual(FineWords.pill("I've dried it"), "Done")
        XCTAssertEqual(FineWords.line("I've dried it"), "You marked this done.")
        XCTAssertEqual(FineWords.pill("Dismiss"), "Dismissed")
        XCTAssertEqual(FineWords.line("Dismiss"), "You dismissed this.")
        XCTAssertEqual(FineWords.pill("It's fine"), "It’s fine")
    }

    func testThePictureIsNamedForVoiceOver() {
        XCTAssertEqual(NoticeCardRules.pictureLabel(printerName: "A1"),
                       "Picture of A1 when this happened. Double-tap to open it full size.")
        XCTAssertEqual(NoticeCardRules.pictureLabel(printerName: nil),
                       "Picture of the printer when this happened. Double-tap to open it full size.")
    }

    // MARK: On screen

    /// The bell: a card from a push with a picture, and a plain alert row with one, each draw a 56 pt thumbnail.
    @MainActor
    func testTheBellDrawsThePictureOnTheCardAndOnTheRow() async throws {
        var ps = RedesignFixtures.printers()
        let u1 = ps.firstIndex { $0.id == "u1" }!
        ps[u1].alerts = [PrinterAlert(id: FlexString("print-complete"), at: Date().addingTimeInterval(-60), level: .info,
                                      text: "Print finished: Egg top", pictureUrl: "mock://snapshot/u1/notice-done")]
        let (app, _) = await RedesignFixtures.app(ps)
        let view = RedesignFixtures.env(AlertsView(), app)
        let found = await HostedUI.identifiers(in: view, size: CGSize(width: 393, height: 1600), wait: 1.5)
        let ids = HostedUI.ids(found)
        XCTAssertTrue(ids.contains("noticePicture-card"), "the H3C run-out card's picture: \(ids.sorted())")
        XCTAssertTrue(ids.contains("noticePicture-row"), "the U1's finished row's picture: \(ids.sorted())")
        for p in found where p.identifier.hasPrefix("noticePicture") {
            XCTAssertEqual(p.frame.width, 56, accuracy: 0.5)
            XCTAssertEqual(p.frame.height, 56, accuracy: 0.5)
        }
        XCTAssertTrue(HostedUI.ids(found).contains("bellCard-paused_runout"), "the card is still drawn with its buttons")
        await RedesignFixtures.shot("wave3-bell-pictures", view, size: CGSize(width: 393, height: 1000), wait: 1.5)
    }

    /// The Home strip under a printing card: the picture beside the words, the words open the Filament section.
    @MainActor
    func testTheReelStripDrawsItsPictureAndOpensFilament() async throws {
        let (app, _) = await RedesignFixtures.app(RedesignFixtures.printers())
        var c = card("reel_runs_out", buttons: [.init(action: "dismiss", label: "Dismiss", args: ["alert_id": "runs-out-2"])])
        c.printerId = "sv08-max"
        c.title = "SV08 Max: the reel runs out at about 74% (around 03:40)"
        c.body = "Load a fresh reel before then, or the printer will pause for it."
        c.pictureUrl = "mock://snapshot/sv08-max/notice"
        let hub = try XCTUnwrap(app.hub)
        let view = RedesignFixtures.env(ActionCardView(card: c, style: .page, store: app.store, hub: hub, beneathPrintingCard: true), app)
        let found = await HostedUI.identifiers(in: view, size: CGSize(width: 393, height: 400), wait: 1.2)
        let ids = HostedUI.ids(found)
        XCTAssertTrue(ids.contains("noticePicture-strip"), "\(ids.sorted())")
        XCTAssertTrue(ids.contains("cardButton-dismiss"))
        XCTAssertTrue(ids.contains("pageActionCard-reel_runs_out"))
        XCTAssertTrue(ids.contains("stripOpens-reel_runs_out"), "the words open the Filament section")
        await RedesignFixtures.shot("wave3-strip-runs-out", view, size: CGSize(width: 393, height: 300), wait: 1.2)
    }
}
