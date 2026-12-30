import SwiftUI
import XCTest
@testable import PrinterPilot

/// The information-architecture rules: what lands in Needs you, On track and Ready, the
/// offline-transition watch, the derived queue, the optional printer image and the Library.
final class PrintersIATests: XCTestCase {
    private func printer(_ id: String, state: PrinterState, online: Bool = true, alerts: [PrinterAlert] = [],
                         cameras: Bool = true, caps: [String] = ["resume"], job: Printer.Job? = nil) -> Printer {
        Printer(id: id, name: id.uppercased(), family: .moonraker, brand: "B", model: "M", shape: .corexy_enclosed,
                tier: .control, online: online, state: state, job: job,
                cameras: cameras ? [.init(id: "\(id)-cam", name: id, liveUrl: "mock://live/\(id)", snapshotUrl: "mock://snapshot/\(id)")] : [],
                alerts: alerts, capabilities: caps)
    }
    private func alert(_ level: AlertLevel, _ text: String, ago: TimeInterval = 60) -> PrinterAlert {
        PrinterAlert(id: FlexString(text), at: Date().addingTimeInterval(-ago), level: level, text: text)
    }
    private func job(_ progress: Double, layer: Int? = nil, total: Int? = nil, eta: Date? = nil) -> Printer.Job {
        .init(file: "part.gcode", startedAt: nil, progress: progress, layer: layer, totalLayers: total, etaAt: eta)
    }

    // MARK: Needs you

    func testNothingWrongMeansNoNeedsYouAtAll() {
        let ps = [printer("a", state: .printing, job: job(0.5)), printer("b", state: .idle), printer("c", state: .complete)]
        XCTAssertTrue(PrinterGroups.needsYou(printers: ps).isEmpty, "the strip is absent, never an empty header")
    }

    func testInfoAlertsDoNotNeedYou() {
        let ps = [printer("a", state: .printing, alerts: [alert(.info, "Print started")], job: job(0.2))]
        XCTAssertTrue(PrinterGroups.needsYou(printers: ps).isEmpty)
    }

    func testErrorRowNamesWhatHappenedAndOffersCameraAndClear() {
        let ps = [printer("a1", state: .error, alerts: [alert(.error, "Filament ran out, 34% in.")], job: job(0.34, layer: 71, total: 210))]
        let rows = PrinterGroups.needsYou(printers: ps)
        XCTAssertEqual(rows.count, 1)
        XCTAssertEqual(rows[0].kind, .error)
        XCTAssertEqual(rows[0].message, "Filament ran out, 34% in.")
        XCTAssertEqual(rows[0].actions, [.openCamera, .clearAlerts])
        XCTAssertEqual(rows[0].progressNote, "Layer 71 / 210 . 34%")
    }

    /// RCA. A printer that stopped ITSELF mid-print (the hub stamps the alert `printer_shutdown`) shows the hub's words, not
    /// Klipper's raw text, and offers the restart first. MUTATION: drop the `printerShutdownKind` branch in `needsYou` and
    /// the card reads the raw alert and has no restart button.
    func testAShutdownPrinterShowsTheHubsWordsAndOffersRestartAndReheatFirst() {
        var raw = alert(.error, "MCU 'mcu' shutdown: Move queue overflow", ago: 20)
        raw.kind = nil
        var hub = alert(.error, "SV08 Max shut down mid-print, the bed is cooling. The printer stopped itself.", ago: 60)
        hub.kind = PrinterAlert.printerShutdownKind
        let rows = PrinterGroups.needsYou(printers: [printer("sv", state: .error, alerts: [raw, hub],
                                                              caps: ["resume", "gcode_console"], job: job(0.4, layer: 43, total: 109))])
        XCTAssertEqual(rows.count, 1)
        XCTAssertEqual(rows[0].message, hub.text, "the hub's plain words win even though Klipper's own alert is newer")
        XCTAssertEqual(rows[0].actions, [.restartAndReheat, .planResume, .openCamera, .clearAlerts])
    }

    /// MUTATION: drop the `can("gcode_console")` test and a printer that cannot be sent a line is shown a Restart it cannot do.
    func testAShutdownPrinterThatTakesNoCommandsGetsTheMessageAndNoRestart() {
        var hub = alert(.error, "A1 stopped mid-print with a fault.")
        hub.kind = PrinterAlert.printerShutdownKind
        let rows = PrinterGroups.needsYou(printers: [printer("a1", state: .error, alerts: [hub], caps: ["resume"])])
        XCTAssertEqual(rows[0].message, hub.text)
        XCTAssertEqual(rows[0].actions, [.openCamera, .clearAlerts])
    }

    /// An ordinary Klipper error keeps its old card: no restart offered. MUTATION: offer the restart on every error.
    func testAnOrdinaryErrorStillGetsNoRestartButton() {
        let rows = PrinterGroups.needsYou(printers: [printer("sv", state: .error, alerts: [alert(.error, "Heater failed")],
                                                              caps: ["gcode_console"])])
        XCTAssertEqual(rows[0].actions, [.openCamera, .clearAlerts])
    }

    /// The explanation never claims PrinterPilot resumes anything. MUTATION: reword a step to promise automation.
    func testPlanAResumeExplainsAndAutomatesNothing() {
        let text = PlanResumeSheet.steps.joined(separator: " ")
        XCTAssertTrue(text.contains("chat with Claude") && text.contains("runbook"))
        XCTAssertFalse(text.lowercased().contains("automatically"))
    }

    func testPausedRowOffersResumeOnlyWhenThePrinterCanResume() {
        let can = PrinterGroups.needsYou(printers: [printer("a", state: .paused)])
        XCTAssertEqual(can.first?.actions, [.resume, .openCamera])
        let cannot = PrinterGroups.needsYou(printers: [printer("a", state: .paused, cameras: false, caps: [])])
        XCTAssertEqual(cannot.first?.actions, [], "a watch-only printer is never shown a Resume it cannot perform")
    }

    func testPrintingPrinterWithAWarningIsInBothNeedsYouAndOnTrack() {
        let ps = [printer("a", state: .printing, alerts: [alert(.warn, "Nozzle is cooler than asked.")], job: job(0.4))]
        XCTAssertEqual(PrinterGroups.needsYou(printers: ps).first?.kind, .alert)
        XCTAssertEqual(PrinterGroups.onTrack(ps).map(\.id), ["a"])
    }

    /// Paused and failed prints get the full card too, and keep their Needs you row.
    /// MUTATION: `stoppedWithJob` returns `[]`, or drops `.error`.
    func testStoppedPrintsGetTheFullCardAndKeepTheirNeedsYouRow() {
        let ps = [printer("p", state: .paused, job: job(0.4)), printer("e", state: .error, alerts: [alert(.error, "y")], job: job(0.3)),
                  printer("x", state: .error, alerts: [alert(.error, "no job")]), printer("r", state: .printing, job: job(0.5)),
                  printer("o", state: .paused, online: false, job: job(0.2))]
        XCTAssertEqual(PrinterGroups.stoppedWithJob(ps).map(\.id), ["p", "e"], "paused and failed WITH a job, online")
        XCTAssertEqual(Set(PrinterGroups.needsYou(printers: ps).map(\.printerId)).isSuperset(of: ["p", "e"]), true)
        XCTAssertEqual(PrinterGroups.onTrack(ps).map(\.id), ["r"], "a stopped print is never On track")
    }

    func testPausedAndErrorPrintersAreNotOnTrackAndEachAppearsOnce() {
        let ps = [printer("p", state: .paused, alerts: [alert(.warn, "x")]), printer("e", state: .error, alerts: [alert(.error, "y")])]
        XCTAssertTrue(PrinterGroups.onTrack(ps).isEmpty)
        XCTAssertEqual(PrinterGroups.needsYou(printers: ps).count, 2)
    }

    func testRowsAreOrderedErrorThenPausedThenOfflineThenAlert() {
        let ps = [
            printer("alerting", state: .printing, alerts: [alert(.warn, "w")], job: job(0.1)),
            printer("paused", state: .paused),
            printer("down", state: .offline, online: false),
            printer("broken", state: .error),
        ]
        let kinds = PrinterGroups.needsYou(printers: ps, droppedOffline: ["down"]).map(\.kind)
        XCTAssertEqual(kinds, [.error, .paused, .wentOffline, .alert])
    }

    func testLatestSeriousAlertIsTheMessage() {
        let ps = [printer("a", state: .error, alerts: [alert(.error, "old", ago: 900), alert(.error, "new", ago: 10), alert(.info, "newest info", ago: 1)])]
        XCTAssertEqual(PrinterGroups.needsYou(printers: ps).first?.message, "new")
    }

    // MARK: Needs you reads `live`, not `level`

    private func resolved(_ level: AlertLevel, _ text: String, live: Bool? = false, ago: TimeInterval = 60) -> PrinterAlert {
        PrinterAlert(id: FlexString(text), at: Date().addingTimeInterval(-ago), level: level, text: text,
                     live: live, resolvedAt: Date().addingTimeInterval(-30), resolution: "no_longer_reported")
    }

    func testAResolvedAlertNeverClaimsNeedsYouWhateverItsLevel() {
        // The old split leaned on the hub serving a resolved alert at `info`. A resolved ERROR must stay out too.
        let ps = [printer("a", state: .printing, alerts: [resolved(.error, "Filament jam, No longer reported.")], job: job(0.3))]
        XCTAssertTrue(PrinterGroups.needsYou(printers: ps).isEmpty)
    }

    func testAnOlderHubsResolvedRowThatStillSaysLiveIsNotAProblemEither() {
        let ps = [printer("a", state: .printing, alerts: [resolved(.warn, "Old jam", live: true)], job: job(0.3))]
        XCTAssertTrue(PrinterGroups.needsYou(printers: ps).isEmpty, "resolved_at beats a stray live: true")
    }

    func testALiveAlertBesideAResolvedOneIsTheOnlyThingOnTheCard() {
        let ps = [printer("a", state: .printing,
                          alerts: [resolved(.error, "Gone", ago: 5), alert(.warn, "Nozzle is cooler than asked.", ago: 300)], job: job(0.3))]
        let rows = PrinterGroups.needsYou(printers: ps)
        XCTAssertEqual(rows.map(\.message), ["Nozzle is cooler than asked."])
    }

    func testAnErrorPrinterWithOnlyResolvedNotesOffersNoClear() {
        // Clear on this card is `scope=live`; with nothing live it would be a button that does nothing. The card can still be
        // closed: "Mark as dealt with" (review C5), which is local and sends nothing.
        let ps = [printer("a", state: .error, alerts: [resolved(.info, "Gone")])]
        XCTAssertEqual(PrinterGroups.needsYou(printers: ps).first?.actions, [.openCamera, .dealtWith])
    }

    func testLiveFlagDecodesAndDefaultsToLive() throws {
        let json = #"""
        [{"id":"a","at":"2025-06-16T10:00:00Z","level":"info","text":"No longer reported, 20 min ago.",
          "resolved_at":"2025-06-16T10:05:00Z","resolution":"no_longer_reported","live":false},
         {"id":"b","at":"2025-06-16T10:00:00Z","level":"warn","text":"Hot"}]
        """#
        let a = try HubCoding.decode([PrinterAlert].self, from: Data(json.utf8))
        XCTAssertFalse(a[0].isLive)
        XCTAssertEqual(a[0].resolution, "no_longer_reported")
        XCTAssertTrue(a[1].isLive, "an alert from a hub that predates the flag is live")
    }

    // MARK: Ready and offline

    func testReadyAndOfflineGroups() {
        let ps = [printer("i", state: .idle), printer("d", state: .complete), printer("off", state: .offline, online: false),
                  printer("flagOff", state: .idle, online: false), printer("p", state: .printing, job: job(0.5))]
        XCTAssertEqual(PrinterGroups.ready(ps).map(\.id), ["i", "d"])
        XCTAssertEqual(PrinterGroups.offline(ps).map(\.id), ["off", "flagOff"])
        XCTAssertEqual(PrinterGroups.onTrack(ps).map(\.id), ["p"])
    }

    func testOfflinePrinterOnlyNeedsYouAfterItDroppedOut() {
        let down = printer("a", state: .offline, online: false)
        XCTAssertTrue(PrinterGroups.needsYou(printers: [down]).isEmpty, "already offline at launch is a slim bar, not an interruption")
        XCTAssertEqual(PrinterGroups.needsYou(printers: [down], droppedOffline: ["a"]).first?.actions, [.retry, .dismiss])
    }

    // MARK: Offline transitions

    func testOfflineWatchCatchesOnlineToOfflineAndForgetsOnReturn() {
        let up = printer("a", state: .printing, job: job(0.5))
        let down = printer("a", state: .offline, online: false)
        var dropped = OfflineWatch.update(dropped: [], old: [up], new: [down])
        XCTAssertEqual(dropped, ["a"])
        dropped = OfflineWatch.update(dropped: dropped, old: [down], new: [down])
        XCTAssertEqual(dropped, ["a"], "stays until it returns or is dismissed")
        dropped = OfflineWatch.update(dropped: dropped, old: [down], new: [up])
        XCTAssertTrue(dropped.isEmpty)
        XCTAssertTrue(OfflineWatch.update(dropped: [], old: [], new: [down]).isEmpty, "first sight offline is not a transition")
    }

    @MainActor func testStoreTracksADropAndDismissClearsIt() async throws {
        let hub = ListHub([printer("a", state: .printing, job: job(0.5))])
        let store = HubStore()
        store.configure(hub: hub)
        await store.refresh()
        hub.replace([printer("a", state: .offline, online: false)])
        await store.refresh()
        XCTAssertEqual(store.droppedOffline, ["a"])
        store.dismissOffline(id: "a")
        XCTAssertTrue(store.droppedOffline.isEmpty)
    }

    // MARK: Bell

    /// REWRITTEN with the notification centre. The bell used to show
    /// `PrinterGroups.alertCount` -- every alert the hub was holding -- so the only way to clear
    /// it was Clear, which DELETES them on the hub. That function is gone; the badge is the UNREAD
    /// count, and reading and deleting are separate acts.
    @MainActor func testBellCountsUnreadAlertsAndClearsOnReading() {
        let ps = [printer("a", state: .idle, alerts: [alert(.info, "1"), alert(.warn, "2")]),
                  printer("b", state: .error, alerts: [alert(.error, "3")])]
        let rows = AlertFeed.items(printers: ps)
        XCTAssertEqual(rows.count, 3, "the list behind the bell reads every printer")

        let suite = "pp.tests.bell-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        let read = AlertReadState(defaults: defaults)
        XCTAssertEqual(read.unreadCount(rows), 3, "nothing read yet")
        read.markRead(rows)
        XCTAssertEqual(read.unreadCount(rows), 0, "the badge clears on reading")
        XCTAssertEqual(AlertFeed.items(printers: ps).count, 3, "and nothing was deleted to do it")
    }

    // MARK: Queue

    func testQueueOrdersByFinishTimeAndListsFreePrinters() {
        let now = Date()
        let ps = [
            printer("late", state: .printing, job: job(0.2, eta: now.addingTimeInterval(9_000))),
            printer("soon", state: .printing, job: job(0.9, eta: now.addingTimeInterval(600))),
            printer("held", state: .paused, job: job(0.5)),
            printer("idle", state: .idle),
            printer("off", state: .offline, online: false, job: job(0.5)),
        ]
        let plan = QueuePlan.derive(printers: ps, now: now)
        XCTAssertEqual(plan.running.map(\.printerId).prefix(2), ["soon", "late"])
        XCTAssertTrue(plan.running.contains { $0.printerId == "held" && $0.isPaused })
        XCTAssertFalse(plan.running.contains { $0.printerId == "off" }, "an offline printer is not in the order")
        XCTAssertEqual(plan.free, ["IDLE"])
        XCTAssertEqual(plan.lastFinish, now.addingTimeInterval(9_000))
    }

    func testQueueIsEmptyWhenNothingIsPrinting() {
        let plan = QueuePlan.derive(printers: [printer("a", state: .idle)])
        XCTAssertTrue(plan.running.isEmpty)
        XCTAssertNil(plan.lastFinish)
    }

    // MARK: Printer image (optional, supplied by the hub)

    func testImageUrlIsOptionalSoAV1HubStillDecodes() throws {
        let v1 = #"{"id":"a","name":"A","family":"moonraker","shape":"corexy_enclosed","tier":"full","online":true,"state":"idle"}"#
        XCTAssertNil(try HubCoding.decode(Printer.self, from: Data(v1.utf8)).imageUrl)
        let v2 = #"{"id":"a","name":"A","family":"moonraker","shape":"corexy_enclosed","tier":"full","online":true,"state":"idle","image_url":"/v1/images/sv08.jpg"}"#
        XCTAssertEqual(try HubCoding.decode(Printer.self, from: Data(v2.utf8)).imageUrl, "/v1/images/sv08.jpg")
    }

    func testImageUrlSurvivesAStreamMerge() throws {
        var p = printer("a", state: .idle)
        p.imageUrl = "mock://printer/a"
        let merged = try PrinterStream.merge(partial: Data(#"{"state":"printing"}"#.utf8), into: p)
        XCTAssertEqual(merged.imageUrl, "mock://printer/a")
    }

    // MARK: Library

    func testLibraryDecodesObjectOrBareArrayAndToleratesMissingKind() throws {
        let obj = #"{"items":[{"id":"1","name":"Benchy"},{"id":"2","name":"Owl","kind":"project","updated_at":"2025-06-05T10:00:00Z"}]}"#
        let items = try HubCoding.decode(LibraryResponse.self, from: Data(obj.utf8)).items
        XCTAssertEqual(items.map(\.isProject), [false, true])
        let bare = #"[{"id":"1","name":"Benchy","kind":"model"}]"#
        XCTAssertEqual(try HubCoding.decode(LibraryResponse.self, from: Data(bare.utf8)).items.count, 1)
    }

    func testAHubWithoutALibraryDegradesToNotAvailable() async {
        do { _ = try await ScriptedHub([]).library(); XCTFail() } catch { XCTAssertEqual(error as? HubError, .notFound) }
    }

    func testMockHubServesTheMockFixtures() async throws {
        let hub = MockHub(ticking: false)
        let lib = try await hub.library()
        XCTAssertTrue(lib.contains { $0.isProject } && lib.contains { !$0.isProject })
        let ps = try await hub.printers()
        XCTAssertTrue(ps.contains { $0.state == .error }, "Needs you is exercised by an error printer")
        XCTAssertTrue(ps.contains { $0.imageUrl != nil } && ps.contains { $0.imageUrl == nil }, "both the image and the fallback paths")
        let data = try await hub.imageData(urlString: ps.first { $0.imageUrl != nil }!.imageUrl!)
        XCTAssertNotNil(UIImage(data: data))
    }
}

/// A hub whose printer list the test can swap, to drive HubStore through a transition.
private final class ListHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    private var list: [Printer]
    init(_ list: [Printer]) { self.list = list }
    func replace(_ new: [Printer]) { list = new }

    func printers() async throws -> [Printer] { list }
    func printer(id: String) async throws -> Printer { guard let p = list.first(where: { $0.id == id }) else { throw HubError.notFound }; return p }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { Catalogue(brands: []) }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
    func imageData(urlString: String) async throws -> Data { Data() }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func health() async throws -> HubHealth { throw HubError.notFound }
}

/// MANAGE PRINTERS WITH TWENTY IDENTICAL PRINTERS.
///
/// Every fixture here is the same model with the same name and different ids, because that is the case
/// the list has to survive: anything keyed on name or model would pick the wrong row, or all of them.
final class TwentyIdenticalPrintersTests: XCTestCase {
    private func twin(_ n: Int, name: String = "Voron", host: String? = nil) -> Printer {
        Printer(id: String(format: "printer-%02d-x%04d", n, n * 7), name: name, family: .moonraker, brand: "Voron", model: "2.4",
                shape: .corexy_enclosed, tier: .control, online: n % 3 != 0, state: n % 2 == 0 ? .idle : .printing,
                job: nil, cameras: [], alerts: [], capabilities: [], host: host)
    }
    private var twenty: [Printer] { (1...20).map { twin($0) } }

    // MARK: Order

    /// MUTATION: sort by state, by `online`, or by anything the printers' behaviour changes. A row that
    /// moves when a printer goes offline is a row you tap the wrong one of.
    func testOrderIsStableWhenStateChanges() {
        let before = PrinterRoster.sorted(twenty).map(\.id)
        var changed = twenty
        for i in changed.indices { changed[i].online.toggle(); changed[i].state = .error }
        XCTAssertEqual(PrinterRoster.sorted(changed).map(\.id), before)
    }

    /// MUTATION: drop the id tie-break. Identical names then sort in whatever order the input arrived,
    /// so a refresh that returns the hub's list in a different order would reshuffle the screen.
    func testOrderDoesNotDependOnInputOrder() {
        let forward = PrinterRoster.sorted(twenty).map(\.id)
        XCTAssertEqual(PrinterRoster.sorted(Array(twenty.reversed())).map(\.id), forward)
        XCTAssertEqual(PrinterRoster.sorted(twenty.shuffled()).map(\.id), forward)
        XCTAssertEqual(Set(forward).count, 20, "nothing dropped, nothing duplicated")
    }

    /// MUTATION: drop `.numeric` from the comparison.
    func testNumberedNamesSortNaturally() {
        let ps = [twin(1, name: "Voron 10"), twin(2, name: "Voron 2"), twin(3, name: "voron 1")]
        XCTAssertEqual(PrinterRoster.sorted(ps).map(\.name), ["voron 1", "Voron 2", "Voron 10"])
    }

    // MARK: Identity

    /// MUTATION: build `identity` from the name or the model only.
    func testEveryRowHasADistinctIdentityEvenWithOneNameAndNoAddress() {
        let all = twenty
        let lines = all.map { PrinterRoster.identity($0, among: all) }
        XCTAssertEqual(Set(lines).count, 20, "twenty identical printers must produce twenty different identity lines")
        XCTAssertTrue(lines.allSatisfy { $0.contains("#") })
    }

    /// Twenty ids that ALL end in the same four characters. MUTATION: fix the tag at four characters.
    func testIdsThatShareASuffixStillGetDistinctTags() {
        let ps = (1...20).map { n in
            Printer(id: String(format: "hub-%02d-same", n), name: "Voron", family: .moonraker, brand: "Voron", model: "2.4",
                    shape: .corexy_enclosed, tier: .control, online: true, state: .idle)
        }
        XCTAssertEqual(Set(ps.map { PrinterRoster.identity($0, among: ps) }).count, 20)
        XCTAssertGreaterThan(PrinterRoster.tagLength(for: ps), 4)
        // Ids that already differ in the last four keep the short tag.
        XCTAssertEqual(PrinterRoster.tagLength(for: twenty), 4)
    }

    func testIdentityShowsTheAddressWhenThereIsOne() {
        XCTAssertEqual(PrinterRoster.identity(twin(5, host: "192.0.2.5")), "192.0.2.5 · #0035")
        XCTAssertEqual(PrinterRoster.shortId(""), "----")
        XCTAssertEqual(PrinterRoster.shortId("ab-cd-ef12"), "EF12")
    }

    // MARK: Default names

    /// MUTATION: return the base unchanged. Twenty printers added in a row would all be "Voron 2.4".
    func testTwentyPrintersAddedInARowGetTwentyDifferentNames() {
        var names: [String] = []
        for _ in 1...20 { names.append(PrinterRoster.defaultName(base: "Voron 2.4", existing: names)) }
        XCTAssertEqual(Set(names.map { $0.lowercased() }).count, 20)
        XCTAssertEqual(names.first, "Voron 2.4")
        XCTAssertEqual(names[1], "Voron 2.4 2")
        XCTAssertEqual(names[19], "Voron 2.4 20")
    }

    func testDefaultNameFillsAGapAndIgnoresCase() {
        XCTAssertEqual(PrinterRoster.defaultName(base: "Voron", existing: ["voron", "Voron 3"]), "Voron 2")
        XCTAssertEqual(PrinterRoster.defaultName(base: "Voron", existing: ["Ender"]), "Voron")
    }

    // MARK: Rename

    /// MUTATION: skip the clash check, or compare case-sensitively.
    func testANameAnotherPrinterHasIsRefusedButYourOwnIsFine() {
        let ps = [twin(1, name: "Left"), twin(2, name: "Right")]
        XCTAssertEqual(PrinterRoster.checkName("left", for: ps[1].id, among: ps), .taken(by: "Left"))
        XCTAssertEqual(PrinterRoster.checkName("  Right ", for: ps[1].id, among: ps), .ok("Right"))
        XCTAssertEqual(PrinterRoster.checkName("   ", for: ps[1].id, among: ps), .empty)
        XCTAssertNotNil(PrinterRoster.checkName("left", for: ps[1].id, among: ps).message)
        XCTAssertNil(PrinterRoster.checkName("New", for: ps[1].id, among: ps).message)
    }

    /// With twenty identical names, a rename to something new is allowed, and then the same name is
    /// refused for the next one: the way to tell twenty printers apart is not a trap.
    func testRenamingTwinsOneAtATimeNeverCollides() {
        var ps = twenty
        for i in 0..<20 {
            let name = "Bench \(i + 1)"
            guard case .ok(let ok) = PrinterRoster.checkName(name, for: ps[i].id, among: ps) else { return XCTFail("refused \(name)") }
            ps[i].name = ok
        }
        XCTAssertEqual(Set(ps.map(\.name)).count, 20)
    }

    // MARK: The real store

    /// The store is what the screen actually reads. Rename arrives as `upsert` of the hub's reply and
    /// removal as `remove`; both are keyed by id and must leave the nineteen alone.
    @MainActor func testStoreRenameAndRemoveTouchOnlyTheOneByIdAndKeepTheOrder() {
        let store = HubStore()
        for p in twenty { store.upsert(p) }
        XCTAssertEqual(store.printers.count, 20)
        let order = PrinterRoster.sorted(store.printers).map(\.id)

        var renamed = store.printers[7]; renamed.name = "Corner"
        store.upsert(renamed)
        XCTAssertEqual(store.printers.count, 20, "a rename does not add a row")
        XCTAssertEqual(store.printers.filter { $0.name == "Corner" }.map(\.id), [renamed.id])
        XCTAssertEqual(store.printers.filter { $0.name == "Voron" }.count, 19)

        store.remove(id: store.printers[3].id)
        XCTAssertEqual(store.printers.count, 19)
        let remaining = PrinterRoster.sorted(store.printers).map(\.id)
        XCTAssertEqual(remaining.count, 19)
        XCTAssertTrue(Set(remaining).isSubset(of: Set(order)))
    }
}

/// EVERY ROW A PRINTER'S SCREEN OFFERS IS ONE ITS DRIVER CAN ACTUALLY SERVE.
///
/// A screen on the Bambu A1 once offered four rows that opened and then refused. A politer message is not the fix: a row is either something the printer can do, or it is not offered.
///
/// This class is the APP half of the rule. The hub half is
/// `hub/tests/test_capabilities_are_servable.py`, which holds every driver to declaring only what
/// it can serve; together they mean a row exists only when a real printer will answer it. Neither
/// half is sufficient alone -- the hub could tell the truth to a screen that ignored it, which is
/// exactly what happened, because three of these rows had no capability to ignore.
final class PrinterToolRowsTests: XCTestCase {
    /// The capability sets the user's three printers REALLY report, read from the live hub while all three
    /// were paired. Written down rather than invented, because the whole fault was a model of "a printer"
    /// that no printer matched.
    private static let a1Caps = ["status", "camera", "files", "pause", "resume", "stop", "speed",
                                 "fans", "temps", "light"]
    private static let sv08Caps = ["status", "camera", "files", "pause", "resume", "stop", "speed",
                                   "fans", "temps", "light", "start", "calibrate", "gcode_console",
                                   "jog", "extrude", "bed_mesh", "macros", "skip_objects"]
    private static let u1Caps = ["status", "camera", "files", "pause", "resume", "stop", "speed",
                                 "fans", "temps", "light", "gcode_console", "jog", "extrude",
                                 "bed_mesh", "macros", "skip_objects"]

    private func printer(_ caps: [String], state: PrinterState = .printing, online: Bool = true) -> Printer {
        Printer(id: "p", name: "P", family: .moonraker, brand: "B", model: "M", shape: .corexy_enclosed,
                tier: .control, online: online, state: state,
                job: .init(file: "a.gcode", startedAt: nil, progress: 0.5, layer: 1, totalLayers: 2, etaAt: nil),
                capabilities: caps)
    }

    // MARK: The rule itself

    /// THE TEST THAT STOPS A FOURTH OCCURRENCE. Exhaustive over every row rather than over the
    /// three that were broken: the fault was never "somebody got bed mesh wrong", it was that a row
    /// could exist with nothing relating it to reality. A row added later is covered the day it is
    /// added, because this walks `allCases`.
    func testNoRowIsEverOfferedWithoutItsOwnCapability() {
        for row in PrinterToolRow.allCases {
            let others = PrinterToolRow.allCases.map(\.capability).filter { $0 != row.capability }
            let p = printer(["status"] + others)
            XCTAssertFalse(PrinterToolRow.offered(for: p).contains(row),
                           "\(row.title) was offered to a printer that cannot serve \(row.capability). "
                           + "That row opens and then refuses, which is the whole fault.")
        }
    }

    /// The converse, so the fix cannot be "hide everything". A row withheld from a printer that CAN
    /// serve it is the opposite failure and costs the customer a feature they own.
    func testEveryRowIsOfferedWhenItsCapabilityIsPresent() {
        for row in PrinterToolRow.allCases {
            let p = printer(["status", row.capability])
            XCTAssertTrue(PrinterToolRow.offered(for: p).contains(row),
                          "\(row.title) was hidden from a printer that declares \(row.capability)")
        }
    }

    func testEveryRowOfferedToOwnersRealPrintersIsWithinThatPrintersCapabilities() {
        for caps in [Self.a1Caps, Self.sv08Caps, Self.u1Caps] {
            let p = printer(caps)
            for row in PrinterToolRow.offered(for: p) {
                XCTAssertTrue(p.can(row.capability),
                              "\(row.title) offered but \(row.capability) is not in \(caps)")
            }
        }
    }

    // MARK: The four rows the user tapped

    /// A Bambu A1, exactly as the hub reports it. Files stays -- the real A1 answers `/files` with its
    /// actual contents, verified live -- and the three that answered 404 are gone from the screen
    /// rather than present and apologetic.
    func testTheA1GetsFilesAndNoneOfTheThreeRowsThatRefused() {
        let rows = PrinterToolRow.offered(for: printer(Self.a1Caps))
        XCTAssertEqual(rows, [.files], "the A1 can serve files and nothing else on this card")
        for dead in [PrinterToolRow.bedMesh, .macros, .skipObjects, .console] {
            XCTAssertFalse(rows.contains(dead), "\(dead.title) must be absent on a Bambu, not dead")
        }
    }

    /// Both Klipper machines answered 200 on /bed-mesh, /config/macros and /objects, so they keep
    /// every row. The fix must not have cost them anything.
    func testTheKlipperPrintersKeepEveryRowTheyCanServe() {
        XCTAssertEqual(PrinterToolRow.offered(for: printer(Self.sv08Caps)),
                       [.files, .bedMesh, .macros, .skipObjects, .console])
        XCTAssertEqual(PrinterToolRow.offered(for: printer(Self.u1Caps)),
                       [.files, .bedMesh, .macros, .skipObjects, .console])
    }

    /// Skipping needs a plate on the bed. This is a question about RIGHT NOW, not about the machine,
    /// which is why it is the one row with a condition beyond its capability.
    func testSkipObjectsNeedsARunningPrintAsWellAsTheCapability() {
        XCTAssertTrue(PrinterToolRow.offered(for: printer(Self.sv08Caps, state: .printing)).contains(.skipObjects))
        XCTAssertFalse(PrinterToolRow.offered(for: printer(Self.sv08Caps, state: .idle)).contains(.skipObjects))
        XCTAssertFalse(PrinterToolRow.offered(for: printer(Self.sv08Caps, state: .complete)).contains(.skipObjects))
    }

    func testAnOfflinePrinterIsOfferedNothingAtAll() {
        XCTAssertTrue(PrinterToolRow.offered(for: printer(Self.sv08Caps, online: false)).isEmpty)
        XCTAssertTrue(PrinterToolRow.offered(for: printer(Self.sv08Caps, state: .offline)).isEmpty)
    }

    /// THE PROMISE ONE LEVEL DOWN. The files row is real on a Bambu, but its subtitle used to read
    /// "Browse, search and start a print" on every printer, and a Bambu cannot start one. An offered
    /// row must not describe something the printer cannot do either.
    func testTheFilesRowDoesNotPromiseAStartThePrinterCannotDo() {
        XCTAssertFalse(PrinterToolRow.files.subtitle(for: printer(Self.a1Caps)).contains("start"),
                       "the A1 cannot start a print; the row must not say it can")
        XCTAssertTrue(PrinterToolRow.files.subtitle(for: printer(Self.sv08Caps)).contains("start"),
                      "the SV08 can start a print, so the row should still say so")
    }

    /// Every row has a capability, and no two rows share one by accident.
    func testEveryRowNamesADistinctCapability() {
        let caps = PrinterToolRow.allCases.map(\.capability)
        XCTAssertEqual(Set(caps).count, caps.count, "two rows gate on the same capability")
        XCTAssertFalse(caps.contains("status"), "no row may gate on a capability every printer has")
        XCTAssertFalse(caps.contains(""), "a row with no capability is a row nothing can check")
    }

    // MARK: The chip that did nothing

    /// -- so the explanation is built from the printer's own capabilities and the tier word appears nowhere in
    /// the body.
    func testTheExplanationDescribesThisPrinterAndNotItsTier() {
        let a1 = printer(Self.a1Caps)
        let can = PrinterAbilities.can(a1)
        XCTAssertTrue(can.contains("browse the files on it"),
                      "the A1 really can browse files; the `control` tier summary never said so")
        XCTAssertFalse(can.contains("start a print from a file on it"))
        XCTAssertTrue(PrinterAbilities.cannot(a1).contains("start a print from a file on it"),
                      "the one thing he would try and cannot do should be named")

        let body = PrinterAbilities.sentence(can) + PrinterAbilities.sentence(PrinterAbilities.cannot(a1))
        for jargon in ["Full", "Control", "Watch", "tier", "capability"] {
            XCTAssertFalse(body.contains(jargon), "the explanation must not need the word \(jargon)")
        }
    }

    func testTheExplanationIsASentenceAndNotAList() {
        XCTAssertEqual(PrinterAbilities.sentence([]), "")
        XCTAssertEqual(PrinterAbilities.sentence(["see its camera"]), "See its camera.")
        XCTAssertEqual(PrinterAbilities.sentence(["see its camera", "stop a print"]),
                       "See its camera and stop a print.")
        XCTAssertEqual(PrinterAbilities.sentence(["a", "b", "c"]), "A, b and c.")
    }

    /// A watch-only printer has nothing to apologise for and nothing to boast of, but the sheet must
    /// still say something rather than opening blank.
    func testAWatchOnlyPrinterStillGetsAnAnswer() {
        let watch = printer(["status", "camera"])
        XCTAssertFalse(PrinterAbilities.can(watch).isEmpty, "it can at least show its camera")
        XCTAssertTrue(PrinterAbilities.cannot(watch).contains("browse the files on it"))
    }
}

/// The filament card's two halves must not contradict each other.
final class FilamentLoadedRowTests: XCTestCase {
    /// A Bambu A1 showed four coloured dots read live from its AMS Lite and, directly underneath, four
    /// rows reading "No reel set up". Both halves came from the same card. The dots are
    /// `printer.materials`; the rows are `/filament`, whose slots carry the hub's reel ledger (`reel`,
    /// empty until he adds one) AND the printer's own report (`loaded`). The row read only `reel` and
    /// announced an absence over a slot the printer had just described.
    func testASlotThePrinterHasDescribedDoesNotClaimNothingIsThere() {
        let said = FilamentLeftRows.notSetUpLabel(label: "Slot 0", loadedName: "PLA Matte")
        XCTAssertFalse(said.contains("no reel set up"),
                       "the printer told us what is loaded; the row must not deny it")
        XCTAssertTrue(said.contains("PLA Matte"), "say what the printer says is in there")
        XCTAssertTrue(said.contains("not being tracked"), "the honest gap is the LEVEL, not the reel")
    }

    /// The genuinely empty case is unchanged: an offer, not a warning.
    func testASlotThePrinterSaysNothingAboutStillOffersTracking() {
        let said = FilamentLeftRows.notSetUpLabel(label: "Slot 2", loadedName: nil)
        XCTAssertTrue(said.contains("no reel set up"))
        XCTAssertTrue(said.contains("Add one"))
    }

    /// NEVER A FIGURE. An AMS Lite reports `remain: 100` for any spool it cannot read -- all four of The
    /// user's slots report exactly 100, two with no RFID at all -- so 100 is a placeholder and printing it
    /// would invent the number this feature exists to track honestly.
    func testTheRowNeverQuotesALevelItWasNotMeasured() {
        let said = FilamentLeftRows.notSetUpLabel(label: "Slot 0", loadedName: "PLA Basic")
        XCTAssertFalse(said.contains("100"), "the AMS Lite's 100 is a placeholder, not a measurement")
        XCTAssertFalse(said.contains("%"))
    }

}

/// Coming back to the printer that was open when iOS ended the app (see `OpenPrinterRestore`).
final class OpenPrinterRestoreTests: XCTestCase {

    /// MUTATION: drop the `printerIds.contains(stored)` test, or return nil for a good id.
    func testTheOpenPrinterIsReopenedWhenItStillExists() {
        XCTAssertEqual(OpenPrinterRestore.idToReopen(stored: "u1", printerIds: ["sv08", "u1"], pendingRequest: nil), "u1")
    }

    /// MUTATION: remove the `printerIds.count > 1` condition: with one printer the tab IS its page and it would stack.
    func testOnePrinterIsNeverPushedOntoItself() {
        XCTAssertNil(OpenPrinterRestore.idToReopen(stored: "sv08", printerIds: ["sv08"], pendingRequest: nil))
    }

    /// MUTATION: remove the `pendingRequest == nil` condition: a notification tap would lose to a stale page.
    func testAnExplicitRequestBeatsTheRememberedPage() {
        XCTAssertNil(OpenPrinterRestore.idToReopen(stored: "u1", printerIds: ["sv08", "u1"], pendingRequest: "sv08"))
    }

    func testARemovedPrinterIsNotReopenedAndIsForgotten() {
        XCTAssertNil(OpenPrinterRestore.idToReopen(stored: "gone", printerIds: ["sv08", "u1"], pendingRequest: nil))
        XCTAssertTrue(OpenPrinterRestore.shouldForget(stored: "gone", printerIds: ["sv08", "u1"]))
    }

    /// Printers that have not loaded yet say nothing about the stored id: it must be KEPT, or the restore can never run.
    /// MUTATION: drop the `!printerIds.isEmpty` condition in `shouldForget`.
    func testNothingLoadedYetKeepsTheRememberedPage() {
        XCTAssertNil(OpenPrinterRestore.idToReopen(stored: "u1", printerIds: [], pendingRequest: nil))
        XCTAssertFalse(OpenPrinterRestore.shouldForget(stored: "u1", printerIds: []))
    }
}

/// THE USER'S PRINTERS LAYOUT, pinned on a REAL hosted view (`HostedUI`, frames in window coordinates): the printer photo is
/// the hero on the LEFT, the model render sits UNDER it and is big enough to read, the camera is on the RIGHT, the progress
/// bar is the camera's flagged, draggable timeline, the flags live behind an "Issues (N)" button rather than on the card,
/// and the render opens the model in Make. Each test names the mutation that turns it red.
@MainActor
final class PrinterCardLayoutTests: XCTestCase {
    private func hosted(_ id: String, mutate: ((inout Printer) -> Void)? = nil) async -> (Set<String>, [HostedUI.Found]) {
        let hub = MockHub(ticking: false)
        let app = AppModel(hub: hub)
        await app.store.refresh()
        guard var p = app.store.printers.first(where: { $0.id == id }) else { XCTFail("no mock printer \(id)"); return ([], []) }
        mutate?(&p)
        let view = NavigationStack {
            ScrollView { OnTrackCard(printer: p, hubOverride: hub).padding(.horizontal, Theme.pad) }
        }.environmentObject(app)
        let found = await HostedUI.identifiers(in: view, size: CGSize(width: 390, height: 1100), wait: 2.0)
        return (HostedUI.ids(found), found)
    }

    private func frame(_ found: [HostedUI.Found], _ id: String) -> CGRect? { found.last { $0.identifier == id }?.frame }

    /// MUTATIONS: swap `hero` and `render` in the left column (render no longer UNDER the hero); put `cameraSlot` in the left
    /// column (camera no longer RIGHT); shrink `Size.renderHeight` to 63 (the old thumbnail size).
    func testHeroIsLeftTheRenderIsUnderItAndReadableAndTheCameraIsRight() async throws {
        let (_, found) = await hosted("sv08-max")
        let hero = try XCTUnwrap(frame(found, "cardHero-sv08-max"), "the printer photo must be on the card")
        let render = try XCTUnwrap(frame(found, "cardRender-sv08-max"), "the model render must be on the card")
        let camera = try XCTUnwrap(frame(found, "cardCamera-sv08-max"), "the camera must be on the card")
        XCTAssertLessThanOrEqual(hero.maxY, render.minY + 0.5, "the render sits UNDER the printer photo")
        XCTAssertEqual(hero.midX, render.midX, accuracy: 1, "the render is in the same left column as the hero")
        XCTAssertGreaterThanOrEqual(camera.minX, hero.maxX, "the camera is to the RIGHT of the hero")
        XCTAssertGreaterThanOrEqual(camera.minX, render.maxX, "and to the right of the render")
        XCTAssertEqual(camera.minY, hero.minY, accuracy: 1, "camera and hero share the top row")
        XCTAssertGreaterThanOrEqual(render.width, 140, "big enough to read (don't shrink things to fit)")
        XCTAssertGreaterThanOrEqual(render.height, 140)
    }

    /// MUTATION: make `timeline(_:)` always draw `ThinProgress` (the old bar).
    func testTheProgressBarIsTheCameraTimelineOnceARecordingExists() async {
        let (ids, found) = await hosted("sv08-max")
        XCTAssertTrue(ids.contains("cardTimeline-sv08-max"), "the scrubbable timeline replaces the bar; found \(ids.sorted())")
        // (The plain bar IS drawn for the moment before the recording arrives, so its absence is not asserted here.)
        if let t = frame(found, "cardTimeline-sv08-max"), let r = frame(found, "cardRender-sv08-max") {
            XCTAssertGreaterThanOrEqual(t.minY, r.maxY - 0.5, "the timeline runs under the pictures, full width")
        }
    }

    /// No camera: no empty box, a sentence saying why, and the plain bar (there is nothing recorded to scrub).
    /// MUTATION: drop the `else` branch of `cameraSlot` (silently nothing), or draw `CardCamera` with no camera.
    func testAPrinterWithNoCameraSaysSoAndKeepsThePlainBar() async {
        let (ids, _) = await hosted("sv08-max") { $0.cameras = [] }
        XCTAssertFalse(ids.contains("cardCamera-sv08-max"))
        XCTAssertTrue(ids.contains("cardNoCamera-sv08-max"), "explain the missing camera in words")
        XCTAssertTrue(ids.contains("cardProgress-sv08-max"))
        XCTAssertTrue(ids.contains("cardHero-sv08-max") && ids.contains("cardRender-sv08-max"))
    }

    /// The flags are NOT listed on the card: an Issues button opens them in a sheet. The sheet half proves the
    /// `flagRow` probe is real, so the card's "no flag rows" is not a vacuous pass.
    /// MUTATIONS: list `RecordingFlagRow`s inline in `details`; drop `issuesButton`.
    func testFlagsLiveBehindAnIssuesButtonNotOnTheCard() async {
        let (ids, found) = await hosted("u1")
        XCTAssertTrue(ids.contains("cardIssues-u1"), "the card offers its issues; found \(ids.sorted())")
        XCTAssertFalse(found.contains { $0.identifier.hasPrefix("flagRow") }, "no flag is listed inline on the card")

        let hub = MockHub(ticking: false)
        let loader = PlaybackLoader(hub: hub, printerId: "u1", maxFrames: CardTimeline.maxFrames)
        await loader.load()
        let sheet = await HostedUI.identifiers(in: IssuesSheet(loader: loader, printerName: "U1", onOpenCameraAtProblem: {}),
                                               size: CGSize(width: 390, height: 844), wait: 1.5)
        XCTAssertEqual(Set(sheet.map(\.identifier).filter { $0.hasPrefix("flagRow") }).count, 2,
                       "the sheet lists both of the U1 recording's flags")
    }

    func testTheIssuesLabelCountsProblemsNotStateChanges() {
        let t = Date()
        let flags: [Recording.Flag] = [.init(at: t, layer: 10, kind: .state, text: "offline -> printing"),
                                       .init(at: t, layer: 20, kind: .ai, text: "stringing"),
                                       .init(at: t, layer: 30, kind: .pause, text: "paused")]
        XCTAssertEqual(CardTimeline.issuesLabel(flags), "Issues (2)")
        XCTAssertEqual(CardTimeline.issuesLabel([flags[0]]), "No issues · 1 note")
    }

    /// Dragging shows the recorded frame in the camera slot; letting go returns to live.
    /// MUTATIONS: `recordedFrame` returns nil always; `releaseToLive` stops calling `backToLive`.
    func testDraggingShowsTheRecordedFrameAndLettingGoReturnsToLive() async throws {
        let hub = MockHub(ticking: false)
        let l = PlaybackLoader(hub: hub, printerId: "sv08-max", maxFrames: CardTimeline.maxFrames)
        await l.load()
        XCTAssertEqual(l.phase, .ready)
        XCTAssertTrue(l.isLive)
        XCTAssertNil(CardTimeline.recordedFrame(l), "at rest the camera slot shows now")
        l.isScrubbing = true
        l.jump(toFraction: 0.2)
        let mid = try XCTUnwrap(CardTimeline.recordedFrame(l), "while dragging the slot shows the recording")
        XCTAssertEqual(mid.url, l.currentEntry?.thumbUrl, "the quick thumbnail while the finger is down")
        await l.releaseToLive()
        XCTAssertFalse(l.isScrubbing)
        XCTAssertTrue(l.isLive, "letting go returns to live")
        XCTAssertNil(CardTimeline.recordedFrame(l))
    }

    /// A print that has just started, with nothing recorded yet, must not show the PREVIOUS print's timeline and issues.
    /// MUTATION: `showsTimeline` without the `endedAt == nil` check.
    func testTheCardNeverShowsAFinishedPrintsTimeline() async {
        let hub = MockHub(ticking: false)
        let running = PlaybackLoader(hub: hub, printerId: "sv08-max", maxFrames: CardTimeline.maxFrames)
        await running.load()
        XCTAssertTrue(CardTimeline.showsTimeline(running))
        let finished = PlaybackLoader(hub: hub, printerId: "sv08-max", preferredJobId: "sv08-0931", maxFrames: CardTimeline.maxFrames)
        await finished.load()
        XCTAssertEqual(finished.selected?.jobId, "sv08-0931")
        XCTAssertFalse(CardTimeline.showsTimeline(finished), "a finished recording is not this print's timeline")
        finished.isScrubbing = true
        finished.jump(toFraction: 0.3)
        XCTAssertNil(CardTimeline.recordedFrame(finished))
    }

    /// MUTATION: `tickColor` returns `Theme.danger` for every kind (the old all-red ticks).
    func testOnlyProblemsAreRedTicksOnTheTimeline() {
        XCTAssertEqual(ScrubberView.tickColor(.error), Theme.danger)
        XCTAssertNotEqual(ScrubberView.tickColor(.state), Theme.danger, "a state change is a note, not a problem")
        XCTAssertNotEqual(ScrubberView.tickColor(.pause), ScrubberView.tickColor(.state))
    }

    // The render tap is decided by `PrintRenderTarget` and pinned in PrintRenderTests.

    /// An idle printer: the photo as the hero, and no camera box.
    func testAnIdlePrinterShowsItsHeroAndNoCamera() async {
        let hub = MockHub(ticking: false)
        let app = AppModel(hub: hub)
        await app.store.refresh()
        guard let p = app.store.printers.first(where: { !$0.state.isActiveJob && !$0.isOffline }) else {
            return XCTFail("the mock needs an idle printer")
        }
        let found = await HostedUI.identifiers(in: ReadyRow(printer: p).padding(16).environmentObject(app))
        XCTAssertTrue(HostedUI.ids(found).contains("readyHero-\(p.id)"))
        XCTAssertFalse(found.contains { $0.identifier.hasPrefix("cardCamera-") })
    }
}

// MARK: - The shared printer order (drag to reorder)

final class PrinterOrderLogicTests: XCTestCase {
    private func p(_ id: String) -> Printer {
        Printer(id: id, name: id, family: .moonraker, brand: "B", model: "M", shape: .corexy_enclosed, tier: .control,
                online: true, state: .idle, job: nil, cameras: [], alerts: [], capabilities: [])
    }

    /// MUTANT: drop printers the order does not name, or keep an id with no printer.
    func testApplyKeepsEveryPrinterOnceAndAppendsTheUnnamed() {
        let ps = ["a", "b", "c", "d"].map(p)
        XCTAssertEqual(PrinterOrder.apply(["c", "ghost", "a", "c"], to: ps).map(\.id), ["c", "a", "b", "d"])
        XCTAssertEqual(PrinterOrder.apply([], to: ps).map(\.id), ["a", "b", "c", "d"])
    }

    /// Dragging down lands after the target, up lands before it. MUTANT: always insert before, or swap the two.
    func testMovingFollowsTheFinger() {
        let ids = ["a", "b", "c", "d"]
        XCTAssertEqual(PrinterOrder.moving(ids, dragged: "a", onto: "c"), ["b", "c", "a", "d"])
        XCTAssertEqual(PrinterOrder.moving(ids, dragged: "d", onto: "b"), ["a", "d", "b", "c"])
        XCTAssertEqual(PrinterOrder.moving(ids, dragged: "a", onto: "a"), ids)
        XCTAssertEqual(PrinterOrder.moving(ids, dragged: "zz", onto: "a"), ids)
    }

    /// MUTANT: accept any dropped text as a printer id.
    func testOnlyOurOwnDragIsAPrinter() {
        XCTAssertEqual(PrinterOrder.id(fromPayload: PrinterOrder.payload("sv08-max")), "sv08-max")
        XCTAssertNil(PrinterOrder.id(fromPayload: "sv08-max"))
    }
}

@MainActor
final class PrinterOrderStoreTests: XCTestCase {
    private func ready() async -> (HubStore, MockHub) {
        let hub = MockHub(ticking: false)
        let store = HubStore()
        store.configure(hub: hub)
        await store.refresh()
        return (store, hub)
    }

    /// The drag shows at once, reaches the hub, and a later look returns the same order.
    /// MUTANT: do not call the hub, or apply the order only after the hub answers.
    func testADragShowsAtOnceAndIsSavedToTheHub() async throws {
        let (store, hub) = await ready()
        let ids = store.printers.map(\.id)
        XCTAssertGreaterThan(ids.count, 2)
        store.movePrinter(ids.last!, onto: ids.first!)
        let want = PrinterOrder.moving(ids, dragged: ids.last!, onto: ids.first!)
        XCTAssertEqual(store.printers.map(\.id), want, "applied before the hub has answered")
        await store.saveOrder()
        XCTAssertNil(store.pendingOrder)
        XCTAssertNil(store.orderSaveProblem)
        let saved = try await hub.printers().map(\.id)
        XCTAssertEqual(saved, want)
        await store.refresh()
        XCTAssertEqual(store.printers.map(\.id), want)
    }

    /// A failed save is SAID, the order stays on screen through a refresh, and a retry sends it.
    /// MUTANT: clear the pending order on failure, or let setPrinters take the hub's list as-is.
    func testAFailedSaveIsShownKeptAndRetried() async throws {
        let (store, hub) = await ready()
        let ids = store.printers.map(\.id)
        await hub.setPrintersFailure(.transport("down"))
        store.movePrinter(ids.last!, onto: ids.first!)
        let want = PrinterOrder.moving(ids, dragged: ids.last!, onto: ids.first!)
        await store.saveOrder()
        XCTAssertNotNil(store.orderSaveProblem, "a failure that nobody sees is a revert in disguise")
        XCTAssertEqual(store.printers.map(\.id), want)
        await hub.setPrintersFailure(nil)
        await store.refresh()                      // the hub still has the OLD order; the phone keeps the customer's
        XCTAssertEqual(store.printers.map(\.id), want)
        // The look above restarts the save by itself (fire and forget), so wait for it rather than race it.
        for _ in 0..<100 where store.pendingOrder != nil { try await Task.sleep(nanoseconds: 20_000_000) }
        XCTAssertNil(store.orderSaveProblem)
        XCTAssertNil(store.pendingOrder)
        let saved = try await hub.printers().map(\.id)
        XCTAssertEqual(saved, want)
    }

    /// An unsaved order survives a relaunch. MUTANT: do not write it down.
    func testAnUnsavedOrderIsKeptAcrossALaunch() async {
        let suite = UserDefaults(suiteName: "pp-order-\(UUID().uuidString)")!
        let (store, hub) = await ready()
        store.keepPendingOrder(in: suite)
        let ids = store.printers.map(\.id)
        await hub.setPrintersFailure(.transport("down"))
        store.movePrinter(ids.last!, onto: ids.first!)
        await store.saveOrder()
        let again = HubStore()
        again.keepPendingOrder(in: suite)
        XCTAssertEqual(again.pendingOrder, PrinterOrder.moving(ids, dragged: ids.last!, onto: ids.first!))
    }
}

@MainActor
final class PrinterOrderScreenTests: XCTestCase {
    private func render(_ app: AppModel) async -> [HostedUI.Found] {
        await HostedUI.identifiers(in: RedesignFixtures.env(PrintersView(isActive: true), app),
                                   size: CGSize(width: 393, height: 1800), wait: 1.5)
    }
    private func top(_ id: String, _ found: [HostedUI.Found]) -> CGFloat? { found.first { $0.identifier == id }?.frame.minY }

    /// A printer that needs you stays at the top, whatever was dragged; and the drag still works below it.
    /// MUTANT: put the plain shared order back in front of the state groups.
    func testAPrinterThatNeedsYouCannotBeDraggedBelowTheFold() async {
        let (app, _) = await RedesignFixtures.app(RedesignFixtures.printers())
        app.store.movePrinter("h3c", onto: "u1")          // the H3C is now LAST in the shared order
        XCTAssertEqual(app.store.printers.map(\.id).last, "h3c")
        let found = await render(app)
        // Since #577 (1408a52e) a paused printer is its PRINTING card with the hub's card as a strip beneath it, not a replacing
        // "actionCard-" (RedesignHomeScreenTests pins the same). So the H3C that needs you is `homePrinting-h3c`, and its strip
        // `pageActionCard-paused_runout` must sit between it and the next printer.
        guard let need = top("homePrinting-h3c", found), let strip = top("pageActionCard-paused_runout", found),
              let printing = top("homePrinting-sv08-max", found),
              let idle = top("homeIdle-u1", found) else { return XCTFail("cards missing: \(HostedUI.ids(found))") }
        XCTAssertLessThan(need, strip, "the strip is beneath its own printing card")
        XCTAssertLessThan(strip, printing, "the printer that needs you is still first, with its strip")
        XCTAssertLessThan(printing, idle)
    }

    /// Inside a group the shared order decides; across groups the state does. Pure.
    /// MUTANT: sort by name, or ignore the rank.
    func testHomeOrderIsStateGroupsThenTheSharedOrder() {
        func p(_ id: String) -> Printer {
            Printer(id: id, name: id, family: .moonraker, brand: "B", model: "M", shape: .corexy_enclosed, tier: .control,
                    online: true, state: .idle, job: nil, cameras: [], alerts: [], capabilities: [])
        }
        let rank: [String: (Int, Int)] = ["a": (2, 0), "b": (0, 2), "c": (2, 0), "d": (0, 1), "e": (1, 0)]
        let out = PrintersHomeOrder.arrange(["a", "b", "c", "d", "e"].map(p)) { rank[$0.id]! }
        XCTAssertEqual(out.map(\.id), ["d", "b", "e", "a", "c"])
    }

    /// ONLY the grip starts a reorder, and it sits clear of every control on its tile: the timeline scrub, the camera, Pause /
    /// Stop / Light, the card buttons. MUTANT: make the whole tile draggable again (no grip probe), or move the grip over a control.
    func testTheGripIsTheOnlyDragSourceAndSitsClearOfTheControls() async {
        let (app, _) = await RedesignFixtures.app(RedesignFixtures.printers())
        // A probe reports again after each layout pass; only the LAST report of each is where it finally sits.
        var last: [String: HostedUI.Found] = [:]
        for f in await render(app) { last[f.identifier] = f }
        let found = Array(last.values)
        let grips = found.filter { $0.identifier.hasPrefix("reorderHandle-") }
        XCTAssertEqual(Set(grips.map(\.identifier)), ["reorderHandle-h3c", "reorderHandle-sv08-max", "reorderHandle-u1"], "\(HostedUI.ids(found))")
        let controlWords = ["homeControls", "cardButton", "printSomething", "timeline", "camera", "pause", "stop", "light", "scrub"]
        for g in grips {
            for f in found where f.identifier != g.identifier && controlWords.contains(where: { f.identifier.lowercased().contains($0.lowercased()) }) {
                XCTAssertFalse(f.frame.intersects(g.frame), "\(g.identifier) \(g.frame) overlaps \(f.identifier) \(f.frame)")
            }
        }
        await RedesignFixtures.shot("order-grips", RedesignFixtures.env(PrintersView(isActive: true), app), wait: 1.5)
        // The tile itself must not be a drag source: `.draggable(` appears once in the Printers home, on the grip.
        let src = try? String(contentsOfFile: #filePath.replacingOccurrences(of: "PrinterPilotTests/PrintersIATests.swift", with: "PrinterPilot/Features/Printers/PrintersHome.swift"), encoding: .utf8)
        XCTAssertEqual(src?.components(separatedBy: ".draggable(").count, 2, "exactly one drag source in PrintersHome.swift")
    }
}
