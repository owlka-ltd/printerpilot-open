import SwiftUI
import UIKit
import XCTest
import WebKit
@testable import PrinterPilot

/// Six things that shipped and passed their suites while being connected to nothing. Each test here fails when the
/// connection is cut again. Where a connection lives inside a SwiftUI `body` (which a unit test cannot render) the test
/// reads the source for the call, and says so.
final class DeadEndsWiredTests: XCTestCase {
    private func source(_ relative: String, file: StaticString = #filePath) throws -> String {
        let root = URL(fileURLWithPath: "\(file)").deletingLastPathComponent().deletingLastPathComponent()
        return try String(contentsOf: root.appendingPathComponent(relative), encoding: .utf8)
    }

    // MARK: 1. a download opened in a popup

    /// The popup is a `WKNavigationDelegate`; WebKit asks it, by selector, what to do with a response and who takes a download.
    /// REVERT: delete `decidePolicyFor response` or either `didBecome download` from `SitePopup`.
    @MainActor func testThePopupAnswersTheThreeQuestionsAboutADownload() {
        let popup = SitePopup(configuration: WKWebViewConfiguration()) {}
        for sel in ["webView:decidePolicyForNavigationResponse:decisionHandler:",
                    "webView:navigationResponse:didBecomeDownload:",
                    "webView:navigationAction:didBecomeDownload:"] {
            XCTAssertTrue(popup.responds(to: Selector(sel)), "the popup has no answer for \(sel): a download there vanishes")
        }
    }

    /// One decision serves both web views: a file the server sends as an attachment, or in a type the view cannot show, is
    /// downloaded; a page is shown. REVERT: make `responsePolicy` return `.allow`.
    func testAnAttachmentIsDownloadedAndAPageIsShown() {
        let url = URL(string: "https://makerworld.com/files/abc")!
        func response(_ headers: [String: String]) -> URLResponse {
            HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: headers)!
        }
        XCTAssertEqual(SiteWebView.responsePolicy(response(["Content-Disposition": "attachment; filename=\"a.3mf\""]), canShow: false), .download)
        XCTAssertEqual(SiteWebView.responsePolicy(response(["Content-Disposition": "attachment"]), canShow: true), .download)
        XCTAssertEqual(SiteWebView.responsePolicy(response(["Content-Type": "text/html"]), canShow: true), .allow)
    }

    // MARK: 2. Settings' download opens Make

    private func handoff() -> SiteBrowserModel.Handoff {
        SiteBrowserModel.Handoff(item: LibraryItem(id: "m1", name: "Turnip", kind: "model"), inspection: nil, file: nil)
    }

    /// Settings leaves the model with the app; Make may take it only after the Settings sheet has finished closing, and
    /// only once. (The pure rule is also run without a build by `scripts/run_pure_dead_end_checks.sh`.)
    /// REVERT: make `take` ignore whether the sheet is gone, or `handOver` a no-op.
    @MainActor func testAModelHandedOverFromSettingsIsTakenOnlyAfterTheSheetIsGoneAndOnlyOnce() {
        let arrivals = ArrivalsModel(store: nil)
        XCTAssertNil(arrivals.takeHandoff())
        let h = handoff()
        arrivals.handOver(h)
        XCTAssertFalse(arrivals.handoffReady)
        XCTAssertNil(arrivals.takeHandoff(), "the sheet is still closing")
        arrivals.settingsDidDismiss()
        XCTAssertTrue(arrivals.handoffReady)
        XCTAssertEqual(arrivals.takeHandoff(), h)
        XCTAssertNil(arrivals.takeHandoff(), "a handed-over model opens once")
    }

    /// Settings no longer offers Meshy, MakerWorld or Printables (four times). Source-level, so it runs without a simulator.
    /// REVERT: put the `openMeshy` / `openSiteAccounts` row, or its models, back in `SettingsHomeView`.
    func testSettingsDoesNotOfferMeshyOrSiteAccounts() throws {
        let settings = try source("PrinterPilot/Features/Settings/SettingsHomeView.swift")
        for banned in ["id: \"openMeshy\"", "id: \"openSiteAccounts\"", "MeshySettingsView", "SiteAccountsView", "MeshyKeyModel"] {
            XCTAssertFalse(settings.contains(banned), "Settings must not offer \(banned)")
        }
        // And the Meshy page itself has no account link either: there is no key to manage from the phone (hard rule: a
        // customer is never asked for an API key). REVERT: put the "Account" link back.
        let meshyPage = try source("PrinterPilot/Features/Make/MeshyViews.swift")
        for banned in ["NavigationLink(\"Account\")", "meshyAccount", "MeshySettingsView", "MeshyConnectSheet", "MeshyKeyModel"] {
            XCTAssertFalse(meshyPage.contains(banned), "the Meshy page must not carry \(banned)")
        }
    }

    /// THE SITE PAGES ARE JUST THE SITE. Our own search box, the two sign-in sentences, the Sign out button and the sheet-style
    /// Done must stay GONE; a merge brought a removed control back on this very screen once.
    /// REVERT: put `siteSearchField`, `siteBrowserSignOut`, `siteBrowserDone`, `SiteSignIn` or `NavigationStack {` back
    /// in `SiteBrowserView`, or present it with `.sheet(item: $browsing)` again in `MakeView`.
    func testTheSitePagesCarryNoChromeOfOurs() throws {
        let browser = try source("PrinterPilot/Features/Make/SiteBrowserView.swift")
        for banned in ["siteSearchField", "Search \\(model.site.title)", "siteBrowserSignOut", "Sign out", "forgetSignIn", "siteBrowserDone",
                       "Button(\"Done\")", "siteSignInState", "SiteSignIn", "signIn.sentence"] {
            XCTAssertFalse(browser.contains(banned), "the site page must not carry \(banned)")
        }
        // the page itself has no navigation container (the sign-in popup further down is a sheet and has its own)
        let page = String(browser[..<browser.range(of: "/// Holds the web view")!.lowerBound])
        XCTAssertFalse(page.contains("NavigationStack"), "the site page is pushed, not wrapped in its own stack")
        let sites = try source("PrinterPilot/Features/Make/ModelSites.swift")
        for banned in ["Looks signed in to", "Sign in to \\(site.title) on the page below"] {
            XCTAssertFalse(sites.contains(banned), "the banner sentence \(banned) must not come back")
        }
        let make = try source("PrinterPilot/Features/Make/MakeView.swift")
        XCTAssertTrue(make.contains(".navigationDestination(item: $browsing)"), "the site is a page of the app")
        XCTAssertFalse(make.contains(".sheet(item: $browsing"), "the site must not be presented as a popup")
        // the store that keeps the login, and no user-agent change that makes Cloudflare's check fail
        XCTAssertTrue(browser.contains("config.websiteDataStore = .default()"))
        XCTAssertFalse(browser.contains("customUserAgent"))
        XCTAssertFalse(browser.contains("applicationNameForUserAgent"))
        XCTAssertTrue(browser.contains("SiteCookieKeeper"), "session cookies are kept alive")
    }

    /// The call sites live in `body`. REVERT: pass nothing from the Settings screen, or give `onSendToMake` a default again.
    func testEveryBrowserCallerSaysWhatSendToMakeDoes() throws {
        let browser = try source("PrinterPilot/Features/Make/SiteBrowserView.swift")
        XCTAssertFalse(browser.contains("onSendToMake: @escaping (SiteBrowserModel.Handoff) -> Void = "),
                       "a default is how Settings shipped doing nothing")
        let make = try source("PrinterPilot/Features/Make/MakeView.swift")
        XCTAssertTrue(make.contains("arrivals.takeHandoff()"), "Make must take what Settings handed over")
        XCTAssertFalse(make.contains("Task.sleep(nanoseconds: 700_000_000)"), "observe the dismissal, never time it")
        // Both places that present Settings must say when it is gone, or the hand-over is never ready.
        XCTAssertTrue(make.contains("arrivals.settingsDidDismiss()"))
        XCTAssertTrue(try source("PrinterPilot/Features/Printers/PrintersView.swift").contains("arrivals.settingsDidDismiss()"))
        let root = try source("PrinterPilot/Features/RootView.swift")
        XCTAssertTrue(root.contains("arrivals.handoffReady"), "the app must move to Make")
    }

    // MARK: 3. off the home network

    /// REVERT: delete the `.needsDirectConnection` case from `SiteBrowserModel.words`.
    func testTheDirectConnectionSentenceReachesTheCustomerAndNotARetryThatCannotWork() {
        let say = "Adding a file from this phone needs a direct connection to your Mac. Join the same Wi-Fi as your Mac and try again."
        XCTAssertEqual(SiteBrowserModel.words(for: HubError.needsDirectConnection(say)), say)
        XCTAssertFalse(SiteBrowserModel.words(for: HubError.needsDirectConnection(say)).contains("didn't accept"))
    }

    // MARK: 4. Settings reads the real hub

    /// REVERT: make `connectHub` assign nothing.
    @MainActor func testTheHelpersModelIsGivenTheHubAndSoDoesNotReadNoHub() async {
        let model = AIHelpersModel()
        await model.load()
        XCTAssertEqual(model.phase, .noHub, "the default really is hubless, so the next assertion means something")
        let hub = MockHub(now: Date(timeIntervalSince1970: 1_790_000_000), ticking: false)
        SettingsHomeView.connectHub(aiHelpers: model, to: { hub })
        await model.load()
        XCTAssertNotEqual(model.phase, .noHub)
    }

    /// The call lives in a `.task` in `body`. REVERT: delete the call there.
    func testSettingsActuallyCallsConnectHubBeforeLoading() throws {
        let s = try source("PrinterPilot/Features/Settings/SettingsHomeView.swift")
        let connect = try XCTUnwrap(s.range(of: "Self.connectHub(aiHelpers: aiHelpers"))
        let load = try XCTUnwrap(s.range(of: "await aiHelpers.load()"))
        XCTAssertLessThan(connect.lowerBound, load.lowerBound)
    }

    // MARK: 5. Parts: N of M usable

    func testTheUsableEntryNeverOffersWhatTheHubRefuses() {
        var e = UsablePartsEntry(recordedUsable: nil, recordedAttempted: nil)
        XCTAssertEqual(e.sentence, "1 of 1 usable")
        e.setAttempted(4); e.setUsable(9)
        XCTAssertEqual(e.usable, 4)
        e.setAttempted(2)
        XCTAssertEqual(e.usable, 2, "lowering the total pulls the usable count down with it")
        e.setAttempted(0); XCTAssertEqual(e.attempted, 1)
        e.setUsable(-3); XCTAssertEqual(e.usable, 0)
        let known = UsablePartsEntry(recordedUsable: 71, recordedAttempted: 75)
        XCTAssertEqual(known.sentence, "71 of 75 usable")
    }

    func testTheQuestionIsAskedOnlyOfAnEndedPrintTheHubRecorded() {
        typealias E = UsablePartsEntry
        XCTAssertTrue(E.isOffered(attemptId: "a", outcome: .finished))
        XCTAssertTrue(E.isOffered(attemptId: "a", outcome: .failed))
        XCTAssertTrue(E.isOffered(attemptId: "a", outcome: .stopped))
        XCTAssertFalse(E.isOffered(attemptId: "a", outcome: .recording))
        XCTAssertFalse(E.isOffered(attemptId: nil, outcome: .finished), "nothing to attach the answer to")
    }

    /// The whole chain on the app side: the answer goes to the hub against the print's own attempt, the screen re-reads
    /// the record, and "Parts: 3 of 4 usable" appears. REVERT: make `saveUsable` return early, or send a different id.
    @MainActor func testGivingTheAnswerMakesThePartsLineAppear() async throws {
        let hub = MockHub(now: Date(timeIntervalSince1970: 1_790_000_000), ticking: false)
        let run = try await hub.prints(printerId: "u1").first { $0.printId == "u1-0416" }!
        let loader = JobDetailLoader(run: run, printerName: "P", hub: hub)
        await loader.load()
        func partsRow() -> JobDetail.Row? {
            loader.detail.sections.flatMap(\.rows).first { if case .fact("Parts", _) = $0 { return true } else { return false } }
        }
        XCTAssertNil(partsRow(), "nothing has been answered yet")
        loader.setAttempted(4); loader.setUsable(3)
        await loader.saveUsable()
        XCTAssertNil(loader.usableProblem)
        XCTAssertEqual(partsRow(), .fact(label: "Parts", value: "3 of 4 usable"))
        let held = await hub.usableAnswers[try XCTUnwrap(loader.askAttemptId)]
        XCTAssertEqual(held?.usable, 3)
        XCTAssertEqual(held?.attempted, 4)
    }

    /// The card lives in `body`. REVERT: remove the card from `JobDetailView`.
    func testTheJobScreenActuallyShowsTheCard() throws {
        let s = try source("PrinterPilot/Features/Jobs/JobDetailView.swift")
        XCTAssertTrue(s.contains("UsablePartsCard(loader: loader)"))
        XCTAssertTrue(s.contains("UsablePartsEntry.isOffered("))
    }
}

// MARK: - The review's iPhone quick fixes (dead ends, silent failures, double actions, home/away)

/// Every test names the fix it pins and fails with that fix reverted. Section and C/B numbers are the review's
/// (found in a design review).
@MainActor
final class ReviewQuickFixTests: XCTestCase {
    private func printer(_ id: String, state: PrinterState, alerts: [PrinterAlert] = [], caps: [String] = ["gcode_console"],
                         cameras: Bool = false) -> Printer {
        Printer(id: id, name: id.uppercased(), family: .moonraker, brand: "Sovol", model: "SV08", shape: .corexy_enclosed,
                tier: .control, online: true, state: state, job: nil,
                cameras: cameras ? [.init(id: "\(id)-cam", name: id, liveUrl: "mock://live/\(id)", snapshotUrl: "mock://snapshot/\(id)")] : [],
                alerts: alerts, capabilities: caps)
    }
    private func alert(_ id: String, _ text: String, level: AlertLevel = .error) -> PrinterAlert {
        PrinterAlert(id: FlexString(id), at: Date().addingTimeInterval(-30), level: level, text: text)
    }
    private func source(_ relative: String, file: StaticString = #filePath) throws -> String {
        let root = URL(fileURLWithPath: "\(file)").deletingLastPathComponent().deletingLastPathComponent()
        return try String(contentsOf: root.appendingPathComponent(relative), encoding: .utf8)
    }
    private func host<V: View>(_ v: V, app: AppModel) async -> Set<String> {
        HostedUI.ids(await HostedUI.identifiers(in: NavigationStack { v }
            .environmentObject(app).environmentObject(app.store).environmentObject(app.queue).environmentObject(app.lists)
            .environmentObject(app.prefs).environmentObject(app.arrivals)
            .environmentObject(AlertReadState(defaults: UserDefaults(suiteName: "pp-qf-\(UUID().uuidString)")!))))
    }
    private func app(with printers: [Printer]) async -> (AppModel, MockHub) {
        let hub = MockHub(ticking: false)
        await hub.replacePrinters(printers)
        let app = AppModel(hub: hub)
        await app.store.refresh()
        return (app, hub)
    }

    // MARK: C4 / C37 / C5: a shutdown always has Restart, an error row can always be closed

    /// REVERT: drop the `isKlipperShutdown` branch in `PrinterGroups.needsYou` and an idle fault ("It needs a restart before the
    /// next print") or an emergency stop has no restart anywhere.
    func testAKlipperShutdownWithNoPrintStillOffersRestart() {
        let p = printer("sv", state: .error, alerts: [alert("klippy-shutdown", "Shut down: it hit a fault and stopped itself.")])
        XCTAssertEqual(PrinterGroups.needsYou(printers: [p]).first?.actions.first, .restart)
        // No console capability: nothing can be sent, so nothing is offered.
        let bambu = printer("a1", state: .error, alerts: [alert("klippy-error", "Shut down.")], caps: [])
        XCTAssertFalse(PrinterGroups.needsYou(printers: [bambu]).first?.actions.contains(.restart) ?? true)
        // An ordinary print error is still not a restart.
        let plain = printer("u1", state: .error, alerts: [alert("print-error", "Heater failed")])
        XCTAssertFalse(PrinterGroups.needsYou(printers: [plain]).first?.actions.contains(.restart) ?? true)
    }

    /// REVERT: drop the `.dealtWith` action or the `dealtWith` filter and "Stopped with an error." can never be closed.
    func testAnErrorRowWithNothingToClearCanBeMarkedDealtWithAndComesBackOnTheNextFault() {
        let p = printer("sv", state: .error)
        let row = PrinterGroups.needsYou(printers: [p]).first
        XCTAssertEqual(row?.message, "Stopped with an error.")
        XCTAssertEqual(row?.actions, [.dealtWith])
        XCTAssertTrue(PrinterGroups.needsYou(printers: [p], dealtWith: ["sv"]).isEmpty)
        XCTAssertEqual(DealtWith.prune(["sv"], printers: [p]), ["sv"], "still in error: still dealt with")
        XCTAssertEqual(DealtWith.prune(["sv"], printers: [printer("sv", state: .idle)]), [], "left the error: forgotten")
    }

    /// REVERT: remove the `didSet` prune or `markDealtWith` in `HubStore`, and the row either never hides or never returns.
    func testTheStoreForgetsDealtWithOnceThePrinterRecovers() {
        let store = HubStore()
        store.upsert(printer("sv", state: .error))
        store.markDealtWith(id: "sv")
        XCTAssertEqual(store.dealtWith, ["sv"])
        store.upsert(printer("sv", state: .idle))
        XCTAssertTrue(store.dealtWith.isEmpty)
    }

    /// C3. THE PRINTER'S OWN PAGE carries the row and its Restart. REVERT: take `PrinterPageNeedsYou` out of
    /// `PrinterDetailContent.body` and the page shows the shutdown text with no button (the probe is never laid out).
    func testThePrinterPageShowsTheRestartRowForAShutDownPrinter() async {
        let shut = printer("sv", state: .error, alerts: [alert("klippy-shutdown", "Shut down: it hit a fault and stopped itself.")])
        let (app, _) = await app(with: [shut, printer("u1", state: .idle)])
        let ids = await host(PrinterDetailView(printerId: "sv"), app: app)
        // Redesign: the hub's card sits at the top of the page's Now section, with its Restart button.
        XCTAssertTrue(ids.contains("pageActionCard-needs_restart"), "\(ids.sorted())")
        XCTAssertTrue(ids.contains("cardButton-restart"), "the restart is on the page itself")
    }

    // MARK: B4: stale data says so

    /// REVERT: make `Staleness.note` return nil, or drop `lastHeard` from `HubStore.refresh`.
    func testQuietHubIsShownAsStale() async {
        XCTAssertNil(Staleness.note(lastHeard: Date(), now: Date(), hasPrinters: true))
        XCTAssertNil(Staleness.note(lastHeard: Date().addingTimeInterval(-600), now: Date(), hasPrinters: false))
        let note = Staleness.note(lastHeard: Date().addingTimeInterval(-185), now: Date(), hasPrinters: true)
        XCTAssertEqual(note, "Last heard from your Mac 3 minutes ago, so this may be out of date.")
        let (app, _) = await app(with: [printer("sv", state: .idle)])
        XCTAssertNotNil(app.store.lastHeard, "a successful look is the hub being heard")
        let stale = await HostedUI.identifiers(in: StaleNote(lastHeard: { Date().addingTimeInterval(-300) }, hasPrinters: { true }))
        XCTAssertTrue(HostedUI.ids(stale).contains("staleNote"))
        let fresh = await HostedUI.identifiers(in: StaleNote(lastHeard: { Date() }, hasPrinters: { true }))
        XCTAssertFalse(HostedUI.ids(fresh).contains("staleNote"))
    }

    // MARK: C6 / C16: the alert row carries its action

    /// REVERT: make `rowActions` return [] (or restore "It will reappear on its own") and the bell rows are dead ends again.
    func testAlertRowsCarryTheActionTheirAdviceNames() async {
        func item(_ c: AlertCategory) -> AlertFeedItem {
            AlertFeedItem(id: "sv|\(c)", printerId: "sv", printerName: "SV", jobName: nil, category: c, level: .error,
                          text: "x", at: Date(), derived: false)
        }
        XCTAssertFalse(AlertCategory.printerOffline.advice.contains("on its own"))
        let clear = HostedUI.ids(await HostedUI.identifiers(in: AlertRowActions(item: item(.errorCode))))
        XCTAssertTrue(clear.contains("alertClear-sv|errorCode"), "\(clear)")
        let retry = HostedUI.ids(await HostedUI.identifiers(in: AlertRowActions(item: item(.printerOffline))))
        XCTAssertTrue(retry.contains("alertTryAgain-sv|printerOffline"), "\(retry)")
        var resolved = item(.errorCode); resolved.recovered = true
        let none = HostedUI.ids(await HostedUI.identifiers(in: AlertRowActions(item: resolved)))
        XCTAssertTrue(none.isEmpty, "a resolved note has nothing left to do")
    }

    // MARK: C7 / C8 / C25 / C9: "slice it again" comes with Prepare again; a waiting job says why

    private let bedFloorReason = "Dragon.gcode heats the bed to only 35°C. PrinterPilot does not print with the bed under 50°C, because the first layer will not stick."
    private let bedFloorFix = "Slice it again for a build plate whose bed temperature is 50°C or more (for PLA on the SV08 Max that is the High Temp Plate, 65°C), or raise the bed temperature in the slicer settings."

    /// REVERT: drop the "Prepare again" branch from `QueueEntryDetails`, or make `PrepareAgainText` match nothing.
    func testABedFloorRowOffersPrepareAgainAndKeepsTheRule() async {
        var e = QueueEntry(id: "q1", name: "Dragon.gcode", sizeBytes: 10, problem: .init(reason: bedFloorReason, fix: bedFloorFix))
        XCTAssertTrue(PrepareAgainText.isBedFloor(entry: e))
        XCTAssertTrue(PrepareAgainText.asks(entry: e))
        let ids = HostedUI.ids(await HostedUI.identifiers(in: QueueEntryDetails(entry: e, onPrepareAgain: {})))
        XCTAssertTrue(ids.contains("queuePrepareAgain-q1"), "\(ids)")
        let none = HostedUI.ids(await HostedUI.identifiers(in: QueueEntryDetails(entry: e, onPrepareAgain: nil)))
        XCTAssertTrue(none.contains("queuePrepareAgainFromMake-q1"), "no model found: it says where to go instead")
        e.problem = .init(reason: "The printer is full.", fix: "Free some space.")
        XCTAssertFalse(PrepareAgainText.asks(entry: e))
    }

    /// REVERT: change `PrepareAgain.source` to return nil, and Prepare again has nothing to open.
    func testPrepareAgainFindsTheModelTheFileWasMadeFrom() {
        let lib = [LibraryItem(id: "m1", name: "Dragon.3mf", kind: "model", path: "/lib/Dragon.3mf"),
                   LibraryItem(id: "m2", name: "Cube.3mf", kind: "model", path: "/lib/Cube.3mf")]
        XCTAssertEqual(PrepareAgain.source(for: QueueEntry(id: "a", name: "x.gcode", sizeBytes: 1, libraryId: "m2"), library: lib)?.id, "m2")
        XCTAssertEqual(PrepareAgain.source(for: QueueEntry(id: "b", name: "Dragon_PLA_0.2.gcode", sizeBytes: 1), library: lib)?.id, "m1")
        XCTAssertNil(PrepareAgain.source(for: QueueEntry(id: "c", name: "Unknown.gcode", sizeBytes: 1), library: lib))
    }

    /// A job refused for the bed floor is not offered Start again: since the per-printer Jobs the hub marks it `stuck` and
    /// the row carries "Prepare again" (decision 3b, `JobsByPrinterTests`); on a hub without `stuck`, the row's
    /// `QueueEntryDetails` offers Prepare again from the refusal's words, opening the model page. Source-read.
    /// REVERT: drop the `QueueEntryDetails(` call or its `onPrepareAgain` from `JobsView.nextRow`.
    func testTheReadyCardReplacesStartOnABedFloorRefusal() throws {
        let jobs = try source("PrinterPilot/Features/Jobs/JobsView.swift")
        XCTAssertTrue(jobs.contains("QueueEntryDetails(entry:"))
        XCTAssertTrue(jobs.contains("onPrepareAgain: PrepareAgain.source(for: e, library: library) == nil ? nil : { prepareAgainOnPage(e"))
        XCTAssertFalse(jobs.contains("Skip to"), "decision 3b: no skip past a stuck job")
        let add = try source("PrinterPilot/Features/Queue/AddToQueueSheet.swift")
        XCTAssertTrue(add.contains("PrepareAgainText.isBedFloor(why)"), "adding a cold-bed G-code no longer loops on 'Choose a printer'")
    }

    /// C9. REVERT: drop `blockedReason` from `QueueEntry` (or its row) and a job that cannot start says nothing.
    func testAQueuedJobThatCannotStartSaysWhy() async throws {
        let json = #"{"id":"q2","name":"Tree.gcode","size_bytes":5,"blocked_reason":"SV08 Max is paused."}"#
        let e = try HubCoding.decode(QueueEntry.self, from: Data(json.utf8))
        XCTAssertEqual(e.blockedReason, "SV08 Max is paused.")
        let old = try HubCoding.decode(QueueEntry.self, from: Data(#"{"id":"q3","name":"A.gcode"}"#.utf8))
        XCTAssertNil(old.blockedReason, "an older hub sends nothing and the row is unchanged")
        let ids = HostedUI.ids(await HostedUI.identifiers(in: QueueEntryDetails(entry: e)))
        XCTAssertTrue(ids.contains("queueBlocked-q2"), "\(ids)")
    }

    // MARK: C12 / C13: plain words

    /// REVERT: restore `String(describing: error)` in `HubCoding.decode`, or the "(500)" message.
    func testNoDecodeDumpsOrBareStatusCodesReachTheScreen() {
        do {
            _ = try HubCoding.decode(QueueEntry.self, from: Data(#"{"name":"no id"}"#.utf8))
            XCTFail("should not decode")
        } catch {
            let m = (error as? HubError)?.message ?? ""
            XCTAssertFalse(m.contains("CodingKeys") || m.contains("keyNotFound"), m)
            XCTAssertEqual(m, HubError.versionMismatchWords)
        }
        XCTAssertEqual(HubError.decoding(#"keyNotFound(CodingKeys(stringValue: "id", intValue: nil))"#).message, HubError.versionMismatchWords)
        XCTAssertEqual(HubError.decoding("The slicer's answer was not what the app expected.").message,
                       "The slicer's answer was not what the app expected.", "a sentence someone wrote is kept")
        XCTAssertFalse(HubError.server(status: 500, message: "").message.contains("500"))
        XCTAssertTrue(HubError.server(status: 500, message: "").message.contains("Try again"))
    }

    // MARK: B9: Print again says why it did not start

    /// REVERT: make `ReprintWords.refusal` return its input, or put back the `_ = try await app.hub?.send` that discarded it.
    func testPrintAgainExplainsAStartThePrinterWasNotReadyFor() throws {
        let done = printer("sv", state: .complete)
        let words = ReprintWords.refusal(ReprintWords.stateChanged, printer: done)
        XCTAssertTrue(words.contains("only just finished") && words.contains("Nothing was sent"), words)
        XCTAssertEqual(ReprintWords.refusal("Other reason.", printer: done), "Other reason.")
        let sheet = try source("PrinterPilot/Features/Jobs/ReprintSheet.swift")
        XCTAssertFalse(sheet.contains("_ = try await app.hub?.send"), "the hub's answer to a start is never thrown away")
    }

    // MARK: B6: Slice twice starts one slice

    /// REVERT: remove the `startingSlice` guard from `SliceFlowModel.slice()` and two taps start two slices.
    func testTwoQuickSliceTapsStartOneSlice() async throws {
        let hub = MockHub(ticking: false)
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: "/Users/alex/Desktop/benchy.3mf", name: "benchy.3mf", hubProvider: { hub },
                               printersProvider: { printers }, preferredPrinter: "u1", onQueued: {},
                               pollInterval: 0, maxMisses: 3, pause: { _ in })
        await m.start()
        XCTAssertNil(m.cannotSliceReason)
        async let a: Void = m.slice()
        async let b: Void = m.slice()
        _ = await (a, b)
        let calls = await hub.sliceCalls.count
        XCTAssertEqual(calls, 1)
        XCTAssertFalse(m.startingSlice)
    }

    // MARK: B8 / C1: a notification tap closes what is open and opens the printer

    /// REVERT: drop `dismissPresented()` from `NotificationTap.handle`, or the `printer_id` spelling.
    func testANotificationTapClosesSheetsAndOpensThePrinter() {
        var closed = 0
        let saved = NotificationTap.dismissPresented
        NotificationTap.dismissPresented = { closed += 1 }
        defer { NotificationTap.dismissPresented = saved }
        let app = AppModel(hub: MockHub(ticking: false))
        NotificationTap.handle(["event": "print_complete", "print": "sv08-0931", "printer_id": "sv08-max"], app: app)
        XCTAssertEqual(app.showPrinterId, "sv08-max")
        XCTAssertEqual(closed, 1)
        app.showPrinterId = nil
        NotificationTap.handle(["event": "print_complete", "print": "u1-1", "printerId": "u1"], app: app)
        XCTAssertEqual(app.showPrinterId, "u1")
        NotificationTap.handle(["event": "something"], app: app)
        XCTAssertEqual(closed, 2, "a tap that opens nothing closes nothing")
    }

    // MARK: B10: a switch the hub never heard about says so

    /// REVERT: put back `Task { try? await hub.updateNotificationPrefs(payload) }` in `AppModel.wirePrefs`.
    func testANotificationSwitchTheHubRefusedIsShown() async {
        let app = AppModel(hub: ScriptedHub([]))     // its updateNotificationPrefs throws
        XCTAssertNil(app.prefs.syncProblem)
        app.prefs.set(.printStarted, true)
        for _ in 0..<50 where app.prefs.syncProblem == nil { try? await Task.sleep(nanoseconds: 20_000_000) }
        XCTAssertNotNil(app.prefs.syncProblem)
    }

    // MARK: B1 / B2: a screen sends through the CURRENT connection

    /// REVERT: make `PrinterCommandModel.hub` the hub it was opened with and Pause goes to the old route after a switch.
    func testACommandGoesToTheConnectionInUseNowNotTheOneTheScreenOpenedWith() async {
        let home = ScriptedHub([]), away = ScriptedHub([])
        var current: HubAPI = home
        let p = printer("sv", state: .printing)
        let m = PrinterCommandModel(hub: home, hubProvider: { current }, printerId: "sv", printerProvider: { p })
        current = away
        await m.run("pause")
        XCTAssertEqual(home.sent.count, 0)
        XCTAssertEqual(away.sent.map(\.action), ["pause"])
    }

    /// REVERT: make `PlaybackLoader.hub` the hub it was opened with.
    func testRecordingsLoadThroughTheConnectionInUseNow() async {
        let opened = ScriptedHub([])                 // no recordings
        let now = MockHub(ticking: false)            // has recordings
        let l = PlaybackLoader(hub: opened, hubProvider: { now }, printerId: "sv08-max")
        await l.load()
        XCTAssertNotEqual(l.phase, .empty)
        XCTAssertFalse(l.recordings.isEmpty)
    }

    /// The app's own screens pass the provider. Source-read, because the call sites are view initialisers.
    func testEveryCommandScreenAsksTheStoreForTheCurrentHub() throws {
        for f in ["Features/Detail/LivePrintControls.swift", "Features/Detail/ObjectSkipView.swift", "Features/Files/FilesView.swift",
                  "Features/Console/ConsoleView.swift", "Features/Printers/NeedsYouView.swift", "Features/Detail/PrinterPanels.swift"] {
            let s = try source("PrinterPilot/" + f)
            XCTAssertTrue(s.contains("hubProvider: { [weak store] in store?.hub }"), f)
        }
    }

    // MARK: C22: no connection is a Try again, not a dead card

    /// REVERT: make the no-hub case `.refused` again and the card can never be tried again.
    func testAProposalThatCouldNotReachTheHubCanBeTriedAgain() async {
        var hub: HubAPI? = nil
        let c = ChatProposalController(hub: { hub })
        let p = ChatProposal(printerId: "sv", action: "pause", state: .printing, title: "Pause", whatHappens: "Pauses.")
        await c.accept("t1", p)
        guard case .unreachable = c.status("t1") else { return XCTFail("\(c.status("t1"))") }
        let ids = HostedUI.ids(await HostedUI.identifiers(in: ChatProposalCard(proposal: p, status: c.status("t1"), actionable: true)))
        XCTAssertTrue(ids.contains("chatProposalTryAgain"))
        let scripted = ScriptedHub([])
        hub = scripted
        await c.accept("t1", p)
        XCTAssertEqual(scripted.sent.map(\.action), ["pause"], "the second tap sends")
    }

    // MARK: B5: the camera and Issues outlive the card

    /// The Printers screen presents them, so a card replaced when the print pauses or ends cannot take them with it.
    /// Source-read (presentation is in `body`). REVERT: remove `CardPresentationHost` from `PrintersView`.
    func testTheCardCameraIsPresentedByTheScreenNotTheCard() throws {
        let screen = try source("PrinterPilot/Features/Printers/PrintersView.swift")
        XCTAssertTrue(screen.contains(".modifier(CardPresentationHost(presented: $cardPresented, store: store))"))
        let card = try source("PrinterPilot/Features/Printers/PrinterRows.swift")
        XCTAssertTrue(card.contains("if let presenter { presenter(CardPresentation(printer: printer, what: .camera("))
    }
}
