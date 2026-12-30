import SwiftUI
import XCTest
@testable import PrinterPilot

/// THE PRINTER PAGE IN FOUR SECTIONS (phone-02..04b, 20, 21) and its safety rules. Each test names its mutation.
@MainActor
final class RedesignControlRulesTests: XCTestCase {
    /// UNLOCK LETS ONE COMMAND THROUGH ONCE, then locks again; and on its own after 15 minutes unused.
    /// MUTANT: `consume` does not relock, or `allows` ignores the window, or allows a different command.
    func testUnlockLetsOneCommandThroughOnceAndRelocks() {
        var u = UnlockOnce()
        let t0 = Date()
        XCTAssertFalse(u.allows(.raiseHead, now: t0), "locked by default")
        u.unlock(.raiseHead, at: t0)
        XCTAssertFalse(u.allows(.homeAll, now: t0), "only the chosen command")
        XCTAssertTrue(u.allows(.raiseHead, now: t0.addingTimeInterval(60)))
        XCTAssertTrue(u.consume(.raiseHead, now: t0.addingTimeInterval(60)), "the one pass")
        XCTAssertFalse(u.consume(.raiseHead, now: t0.addingTimeInterval(61)), "once")
        XCTAssertNil(u.unlocked, "locked again straight after")

        u.unlock(.extrude, at: t0)
        XCTAssertFalse(u.allows(.extrude, now: t0.addingTimeInterval(15 * 60)), "15 minutes unused: locked")
        XCTAssertFalse(u.consume(.extrude, now: t0.addingTimeInterval(15 * 60 + 1)))
        XCTAssertNil(u.unlocked)
        u.unlock(.extrude, at: t0)
        u.expireIfDue(now: t0.addingTimeInterval(14 * 60))
        XCTAssertNotNil(u.unlocked)
        u.expireIfDue(now: t0.addingTimeInterval(15 * 60))
        XCTAssertNil(u.unlocked)
    }

    /// The unlocked commands are the EXISTING requests (the hub's allowlist and card still apply).
    func testUnlockCommandsAreTheExistingRequests() {
        XCTAssertEqual(UnlockOnce.Command.homeAll.request.action, "home")
        XCTAssertEqual(UnlockOnce.Command.raiseHead.request.action, "jog")
        XCTAssertEqual(UnlockOnce.Command.raiseHead.request.args["distance"], .number(10))
        XCTAssertEqual(UnlockOnce.Command.restart.request.args["line"], .string("FIRMWARE_RESTART"))
        XCTAssertEqual(UnlockOnce.promise(.raiseHead), "This lets through one “Raise the head 10 mm”, on this printer, once.")
    }

    /// THE BED NEVER GOES 1-49° WHILE PRINTING OR PAUSED; Off asks first; idle, anything.
    /// MUTANT: the floor check removed, or Off allowed without asking mid-print.
    func testBedOneToFortyNineIsRefusedWhilePrinting() {
        for s in [PrinterState.printing, .paused] {
            for t in [1.0, 35, 49, 49.9] {
                if case .refused = BedGuard.check(target: t, state: s) {} else { XCTFail("\(t)° must be refused while \(s)") }
            }
            XCTAssertEqual(BedGuard.check(target: 50, state: s), .allowed)
            XCTAssertEqual(BedGuard.check(target: 60, state: s), .allowed)
            XCTAssertEqual(BedGuard.check(target: 0, state: s), .offAsksFirst)
            XCTAssertEqual(BedGuard.minimum(state: s), 50)
        }
        XCTAssertEqual(BedGuard.check(target: 35, state: .idle), .allowed, "cooling down after a print is fine")
        XCTAssertEqual(BedGuard.check(target: 0, state: .idle), .allowed)
        XCTAssertEqual(BedGuard.minimum(state: .idle), 0)
    }

    /// Skip an object: a Klipper printer only when the file names its objects; a BAMBU whenever it can skip, because the hub
    /// never puts an object count on a Bambu's job (live A1: `job.objects` absent, so the old rule hid Skip on every Bambu).
    /// MUTANT: require `objects.total > 0` on every family again, or offer it on a Klipper file with none.
    func testSkipIsOfferedOnKlipperWhenTheFileNamesObjectsAndAlwaysOnABambu() {
        var p = RedesignFixtures.printers()[1]
        XCTAssertEqual(p.family, .moonraker)
        p.job?.objects = nil
        XCTAssertFalse(ControlLogic.offersSkip(p), "Klipper, no labelled objects: cannot skip")
        p.job?.objects = .init(total: 6, skipped: 0, skippedNames: nil, current: nil)
        XCTAssertTrue(ControlLogic.offersSkip(p))
        XCTAssertEqual(ControlLogic.skipLine(p), "6 on the plate · pick it on a plate map")
        p.state = .idle
        XCTAssertFalse(ControlLogic.offersSkip(p))

        var a1 = RedesignFixtures.printers()[1]
        a1.family = .bambu
        a1.job?.objects = nil
        XCTAssertTrue(ControlLogic.offersSkip(a1), "a Bambu reports no count; the plate map finds the objects")
        XCTAssertEqual(ControlLogic.skipLine(a1), "Pick it on a plate map")
        a1.capabilities.removeAll { $0 == "skip_objects" }
        XCTAssertFalse(ControlLogic.offersSkip(a1))
    }

    /// "layer 0 of 0" is never shown (the SV08 Max flow test). MUTANT: format the raw pair again.
    func testLayerWordsNeverSayLayerZeroOfZero() {
        var j = RedesignFixtures.printers()[1].job!
        j.layer = 0; j.totalLayers = 0
        XCTAssertNil(LayerWords.of(j)); XCTAssertNil(LayerWords.short(j))
        j.layer = 50; j.totalLayers = 443
        XCTAssertEqual(LayerWords.of(j), "layer 50 of 443"); XCTAssertEqual(LayerWords.short(j), "50 / 443")
        j.totalLayers = 0
        XCTAssertEqual(LayerWords.of(j), "layer 50")
    }

    /// The home card names the controls and hides the row for a watch-only printer. MUTANT: return nil always.
    func testHomeControlsDoorWords() {
        var p = RedesignFixtures.printers()[1]
        XCTAssertNotNil(HomeControlsDoor.words(p))
        XCTAssertTrue(HomeControlsDoor.words(p)!.hasPrefix("Controls"))
        p.tier = .watch
        XCTAssertNil(HomeControlsDoor.words(p))
    }

    /// THE USER'S DECISION 1a: Load is open during a run-out pause, and only then mid-print. MUTANT: the run-out clause removed.
    func testLoadIsOpenDuringARunOutPauseOnly() {
        var p = RedesignFixtures.printers()[1]
        let active = p.materials[0]
        XCTAssertFalse(FilamentLogic.canLoad(p, active), "printing from this slot: locked")
        p.state = .paused
        p.pauseReason = PauseReason(kind: "app")
        XCTAssertFalse(FilamentLogic.canLoad(p, active), "paused for another reason: still locked")
        p.pauseReason = PauseReason(kind: "runout")
        XCTAssertTrue(FilamentLogic.canLoad(p, active), "run-out pause: Load open")
        XCTAssertFalse(FilamentLogic.canRetract(p, active), "Retract is unchanged")
        p.state = .printing
    }

    /// The jump bar highlights the section whose top has scrolled up to the line.
    func testJumpBarFollowsTheScroll() {
        XCTAssertEqual(SectionScroll.current(tops: [.now: 0, .control: 600, .filament: 1200, .more: 1500]), .now)
        XCTAssertEqual(SectionScroll.current(tops: [.now: -700, .control: 20, .filament: 600, .more: 900]), .control)
        XCTAssertEqual(SectionScroll.current(tops: [.now: -1900, .control: -1300, .filament: -400, .more: 60]), .more)
    }
}

@MainActor
final class RedesignPrinterPageScreenTests: XCTestCase {
    private func page(_ app: AppModel, _ id: String) -> some View {
        RedesignFixtures.env(NavigationStack { PrinterDetailView(printerId: id) }, app)
    }

    /// EVERY CONTROL IS ON THE PAGE MID-PRINT, from the hub's real printer shape (no `job.objects` on a Bambu). MUTANT: hide TuningCard /
    /// HeatCard / FansCard / the skip row while printing, or require an object count on a Bambu again.
    func testMidPrintControlsAllShowOnABambuWithNoObjectCount() async {
        var ps = RedesignFixtures.printers()
        ps[1].family = .bambu
        ps[1].job?.objects = nil
        let (app, _) = await RedesignFixtures.app(ps)
        let ids = HostedUI.ids(await HostedUI.identifiers(in: page(app, "sv08-max"), size: CGSize(width: 393, height: 3600), wait: 2.5))
        for id in ["speedLive", "nozzleRow", "bedRow", "liveSkipObjects"] {
            XCTAssertTrue(ids.contains(id), "missing \(id): \(ids.sorted())")
        }
        XCTAssertTrue(ids.contains { $0.hasPrefix("fan-") || $0.hasPrefix("speedLevel-") }, "\(ids.sorted())")
    }

    /// phone-02..04b: the four sections in order, Now's "Nothing needs you", the pinned bar, the lock row, the More list.
    /// MUTANT: drop a section, or draw the move/home cards while printing.
    func testThePageHasFourSectionsInOrderAndLocksWhilePrinting() async {
        var ps = RedesignFixtures.printers()
        ps[1].job?.objects = .init(total: 6, skipped: 0, skippedNames: nil, current: nil)
        let (app, _) = await RedesignFixtures.app(ps)
        // 4,200 points tall: on iOS 27.2 the More list ends near 3,660 with the skip-objects row above it (as measured),
        // and `identifiers` reports only what lies wholly inside the window, so at 3,600 a list that is drawn read as missing.
        let found = await HostedUI.identifiers(in: page(app, "sv08-max"), size: CGSize(width: 393, height: 4200), wait: 2.5)
        let ids = HostedUI.ids(found)
        for id in ["pageStatusRow", "sectionJumpBar", "nothingNeedsYou", "nowPrintCard", "pinnedPrintBar", "barPause", "barStop",
                   "barLight", "liveSkipObjects", "lockRow", "moreList"] {
            XCTAssertTrue(ids.contains(id), "missing \(id): \(ids.sorted())")
        }
        XCTAssertFalse(ids.contains("homeAll"), "Home all is locked while printing")
        func y(_ id: String) -> CGFloat { found.first { $0.identifier == id }?.frame.minY ?? -1 }
        XCTAssertLessThan(y("nowPrintCard"), y("lockRow"))
        XCTAssertLessThan(y("lockRow"), y("moreList"))
        await RedesignFixtures.shot("phone-02-printer-now", page(app, "sv08-max"), wait: 2.0)
        for (name, section) in [("phone-03-printer-control", PrinterSection.control), ("phone-04-printer-filament", .filament),
                                ("phone-04b-printer-more", .more)] {
            app.openSection = PrinterSectionRequest(printerId: "sv08-max", section: section)
            await RedesignFixtures.shot(name, page(app, "sv08-max"), wait: 2.5)
        }
    }

    /// The paused H3C's page carries its hub card at the top of Now, with Load filament.
    func testAPrinterThatNeedsYouCarriesItsCardOnItsPage() async {
        let (app, _) = await RedesignFixtures.app(RedesignFixtures.printers())
        let ids = HostedUI.ids(await HostedUI.identifiers(in: page(app, "h3c"), size: CGSize(width: 393, height: 1600), wait: 2.0))
        XCTAssertTrue(ids.contains("pageActionCard-paused_runout"), "\(ids.sorted())")
        XCTAssertFalse(ids.contains("nothingNeedsYou"))
        await RedesignFixtures.shot("phone-04-filament-runout", page(app, "h3c"), size: CGSize(width: 393, height: 1600), wait: 2.0)
    }

    /// A watch-only printer says why there are no controls instead of hiding them (review gap 20; the Mac's
    /// `screens.test.tsx` pins the same words). MUTANT: drop the `tier == .watch` branch, or draw the controls anyway.
    func testAWatchOnlyPrinterExplainsWhyThereAreNoControls() async {
        var ps = RedesignFixtures.printers()
        ps[1].tier = .watch
        let (app, _) = await RedesignFixtures.app(ps)
        let ids = HostedUI.ids(await HostedUI.identifiers(in: page(app, "sv08-max"), size: CGSize(width: 393, height: 3600), wait: 2.5))
        XCTAssertTrue(ids.contains("watchOnlyNote"), "\(ids.sorted())")
        XCTAssertFalse(ids.contains("lockRow"), "no locked controls on a printer that has none")
    }

    /// Idle: Now is "Nothing printing" and the movement cards are unlocked.
    func testAnIdlePrinterShowsNothingPrintingAndUnlockedControls() async {
        let (app, _) = await RedesignFixtures.app(RedesignFixtures.printers())
        let ids = HostedUI.ids(await HostedUI.identifiers(in: page(app, "u1"), size: CGSize(width: 393, height: 3600), wait: 2.5))
        XCTAssertTrue(ids.contains("nowIdle"))
        XCTAssertFalse(ids.contains("lockRow"))
        XCTAssertFalse(ids.contains("pinnedPrintBar"), "nothing to pause, so no pinned bar")
    }

    /// The sheets and confirms, drawn for the mockup comparison.
    func testSheetsForTheMockups() async {
        await RedesignFixtures.shot("phone-21-unlock-sheet",
                                    UnlockSheet(printerName: "Sovol SV08 Max", offered: UnlockOnce.Command.allCases,
                                                onUnlock: { _ in }, onCancel: {}),
                                    size: CGSize(width: 393, height: 640), wait: 0.4)
        await RedesignFixtures.shot("phone-20-bed-off-confirm",
                                    RDConfirmDialog(title: "Turn the bed off while it prints?",
                                                    message: Text("As the plate cools the part can come loose, and ") + Text("this print may fail").bold()
                                                        + Text(". You can turn the bed back on, to 50° or more."),
                                                    confirmTitle: "Turn the bed off", confirmKind: .stop, cancelTitle: "Keep it at 60°",
                                                    footnote: "Off is always allowed. 1° to 49° is never allowed while printing.",
                                                    onConfirm: {}, onCancel: {}), wait: 0.3)
        let p = RedesignFixtures.printers()[1]
        await RedesignFixtures.shot("phone-17-stop-confirm",
                                    RDConfirmDialog(title: "Stop this print?", message: Text(StopWords.body(p)), note: StopWords.notSure(p),
                                                    confirmTitle: "Stop print", confirmIcon: .stop, cancelTitle: "Keep printing",
                                                    onConfirm: {}, onCancel: {}), wait: 0.3)
        XCTAssertEqual(StopWords.body(p), "You lose 3 h 28 m of printing. A stopped print cannot be carried on.")
        XCTAssertEqual(StopWords.notSure(p), "Not sure? Pause keeps the bed at 60° while you look.")
    }

    /// STALL: opening the printer page never holds the main thread for more than 250 ms (the responsiveness tour's line).
    /// MUTANT: build every section in the first turn (drop the staging) on a slow simulator, or decode on the main thread.
    func testOpeningThePrinterPageDoesNotStallTheMainThread() async {
        let (app, _) = await RedesignFixtures.app(RedesignFixtures.printers())
        final class Box: @unchecked Sendable {
            let lock = NSLock(); var list: [MainThreadWatchdog.Stall] = []
            func add(_ s: MainThreadWatchdog.Stall) { lock.withLock { list.append(s) } }
            var all: [MainThreadWatchdog.Stall] { lock.withLock { list } }
        }
        // Warm up once (first use of fonts and images), then measure a second opening.
        _ = await HostedUI.identifiers(in: page(app, "sv08-max"), wait: 1.0)
        let box = Box()
        let w = MainThreadWatchdog(thresholdMs: 250, interval: 0.005) { box.add($0) }
        w.start()
        _ = await HostedUI.identifiers(in: page(app, "sv08-max"), wait: 2.0)
        w.stop()
        XCTAssertTrue(box.all.isEmpty, "main-thread stalls over 250 ms while the page opened: \(box.all)")
    }

    /// phone-03b: the plate map draws one numbered dot per object and the button names the one picked.
    func testThePlateMapPicksOneObjectAndNamesIt() async {
        var ps = RedesignFixtures.printers()
        ps[1].job?.objects = .init(total: 6, skipped: 0, skippedNames: nil, current: nil)
        let (app, hub) = await RedesignFixtures.app(ps)
        let sheet = RedesignFixtures.env(SkipObjectSheet(printer: app.store.printer(id: "sv08-max")!, hub: hub, store: app.store), app)
        let found = await HostedUI.identifiers(in: sheet, wait: 1.5)
        XCTAssertTrue(HostedUI.ids(found).contains("plateMap"), "\(HostedUI.ids(found).sorted())")
        await RedesignFixtures.shot("phone-03b-skip-object", sheet, wait: 1.5)
        XCTAssertEqual(PlateMap.whereWords(CGPoint(x: 250, y: 40), bed: (500, 500)), "front middle")
        XCTAssertEqual(PlateMap.whereWords(CGPoint(x: 40, y: 460), bed: (500, 500)), "back left")
        XCTAssertGreaterThanOrEqual(PlateMap.dotRadius(count: 12, plate: CGSize(width: 300, height: 200)), 16)
    }

    /// phone-02 top bar: back, title, bell, gear; and the network row says where the phone is, in words.
    func testThePageHasItsOwnTopBarAndNetworkWords() async {
        XCTAssertEqual(PageNetwork.words(.home), "Home Wi-Fi")
        XCTAssertEqual(PageNetwork.words(.relay), "Away")
        XCTAssertEqual(PageNetwork.words(.remote), "Away")
        XCTAssertTrue(MoreSection.rows(for: RedesignFixtures.printers()[1]).contains(.ask), "Ask about this printer moved into More")
        // The demo U1 has a recording with two flags: the Now timeline draws them with the newest flag's words.
        let (app, _) = await RedesignFixtures.app(MockHub.fixturePrinters(now: Date()))
        let found = await HostedUI.identifiers(in: page(app, "u1"), size: CGSize(width: 393, height: 1400), wait: 3.0)
        XCTAssertTrue(HostedUI.ids(found).contains("flagTimeline"), "\(HostedUI.ids(found).sorted())")
        await RedesignFixtures.shot("phone-02-printer-now-flags", page(app, "u1"), wait: 3.0)
    }

    /// The timeline's flags sit where they happened along the print, coloured by kind, with words for all but state changes.
    /// MUTANT: flags placed by index, or the error colour lost.
    func testTimelineFlagsSitWhereTheyHappened() {
        let start = Date(timeIntervalSince1970: 0)
        var job = Printer.Job(file: "f", startedAt: start, progress: 0.62)
        job.etaAt = start.addingTimeInterval(1000)
        let flags = [Recording.Flag(at: start.addingTimeInterval(180), layer: nil, kind: .state, text: "Started"),
                     Recording.Flag(at: start.addingTimeInterval(440), layer: 90, kind: .pause, text: "Slowed for a thin wall"),
                     Recording.Flag(at: start.addingTimeInterval(2000), layer: nil, kind: .error, text: "Outside")]
        let t = TimelineFlags.of(job: job, flags: flags)
        XCTAssertEqual(t.count, 2, "a flag outside the print is dropped")
        XCTAssertEqual(t[0].at, 0.18, accuracy: 0.001)
        XCTAssertEqual(t[1].at, 0.44, accuracy: 0.001)
        XCTAssertNil(t[0].caption)
        XCTAssertTrue(t[1].caption?.hasSuffix("slowed for a thin wall") == true)
        XCTAssertEqual(TimelineFlags.recordingFraction(printFraction: 0.31, job: job), 0.5, accuracy: 0.001)
    }
}

/// The iPhone's "Filament" part: reel colours, humidity and run-out. Built on constructed JSON that
/// carries the newer fields; every test also runs against the same JSON WITHOUT them (an old hub).
@MainActor
final class Wave3FilamentTests: XCTestCase {
    private func printer(state: String = "idle", materials: String, extra: String = "") throws -> Printer {
        let json = """
        {"id":"a1","name":"A1","family":"bambu","brand":"Bambu Lab","model":"A1","shape":"bedslinger","tier":"full",
         "online":true,"state":"\(state)","materials":[\(materials)]\(extra)}
        """
        return try HubCoding.decode(Printer.self, from: Data(json.utf8))
    }

    private let typedIn = """
    {"slot":"2","colour_hex":"#1E90FF","type":"PLA","active":false,"label":"AMS 1, slot 3","colour_confirmed":false,
     "colour_settable":true}
    """
    private let rfid = """
    {"slot":"3","colour_hex":"#00AE42","type":"PLA","active":false,"label":"AMS 1, slot 4","colour_confirmed":true,
     "colour_settable":false,"colour_not_settable_why":"Colour read from the reel's tag"}
    """

    // MARK: (a) the button follows the hub's flag

    /// MUTANT: `offer` ignores `colour_settable` (a button on an RFID reel), or draws one for an old hub with no flag.
    func testTheButtonFollowsTheHubFlagAndAnOldHubGetsNone() throws {
        let p = try printer(materials: typedIn + "," + rfid)
        XCTAssertEqual(SlotColourLogic.offer(p, p.materials[0]), .button)
        XCTAssertEqual(SlotColourLogic.offer(p, p.materials[1]), .reason("Colour read from the reel's tag"))
        let old = try printer(materials: ##"{"slot":"2","colour_hex":"#1E90FF","type":"PLA","active":false,"colour_confirmed":false}"##)
        XCTAssertEqual(SlotColourLogic.offer(old, old.materials[0]), .none, "no flag from an old hub: no button, no sentence")
        XCTAssertNil(old.materials[0].runsOut)
        XCTAssertTrue(old.amsUnits.isEmpty)
    }

    /// MUTANT: the used-tray lock removed (a button on the reel the print is feeding).
    func testTheReelTheRunningPrintFeedsIsLocked() throws {
        let used = typedIn.replacingOccurrences(of: #""active":false"#, with: #""active":true"#)
        let p = try printer(state: "printing", materials: used + "," + typedIn.replacingOccurrences(of: #""slot":"2""#, with: #""slot":"1""#))
        XCTAssertEqual(SlotColourLogic.offer(p, p.materials[0]), .reason("Change this colour after the print"))
        XCTAssertEqual(SlotColourLogic.offer(p, p.materials[1]), .button, "another tray: allowed, the hub asks for the confirm card")
    }

    /// Decision 1 = yes: a U1 head is offered while idle, and NO head is offered while it prints or is paused.
    /// MUTANT: the U1 clause removed (a button on a head the job is not using, mid-print).
    func testAU1HeadIsOfferedOnlyWhenTheU1IsNotPrinting() throws {
        func u1(_ state: String) throws -> Printer {
            let m = ##"{"slot":"1","tool":1,"colour_hex":"#1E90FF","type":"PLA","active":false,"label":"Head 2","colour_confirmed":false,"colour_settable":true}"##
            let json = ##"{"id":"u1","name":"U1","family":"snapmaker2","brand":"Snapmaker","model":"U1","shape":"toolchanger","tier":"full","online":true,"state":"\##(state)","materials":[\##(m)]}"##
            return try HubCoding.decode(Printer.self, from: Data(json.utf8))
        }
        let idle = try u1("idle"), busy = try u1("printing"), paused = try u1("paused")
        XCTAssertEqual(SlotColourLogic.offer(idle, idle.materials[0]), .button)
        XCTAssertEqual(SlotColourLogic.offer(busy, busy.materials[0]), .reason("Change this after the print"))
        XCTAssertEqual(SlotColourLogic.offer(paused, paused.materials[0]), .reason("Change this after the print"))
    }

    func testTheCommandArgumentsAreTheHubsContract() {
        let a = SlotColourLogic.args(slot: "516", hex: "1e90ffFF")
        XCTAssertEqual(a?["slot"], .number(516))
        XCTAssertEqual(a?["colour_hex"], .string("#1E90FF"))
        XCTAssertNil(SlotColourLogic.args(slot: "nozzle", hex: "#1E90FF"))
        XCTAssertNil(SlotColourLogic.args(slot: "2", hex: "blue"))
    }

    func testThePaletteHas24NamedColoursAndNamesWhatIsLoaded() {
        XCTAssertEqual(SlotColourPalette.basic.count, 24)
        XCTAssertEqual(Set(SlotColourPalette.basic.map(\.hex)).count, 24)
        XCTAssertEqual(SlotColourPalette.name(of: "#1DAA3B"), "Green")
        XCTAssertEqual(SlotColourPalette.name(of: "#1DAA3BFF"), "Green")
    }

    func testSameAsAnotherReelIsThisPrintersFirstWithNoRepeatsAndAtMostEight() throws {
        let many = (0..<12).map { i in
            ##"{"slot":"\##(i)","colour_hex":"#\##(String(format: "%02X", i * 20))0000","type":"PLA","active":false}"##
        }.joined(separator: ",")
        let a = try printer(materials: many)
        var b = a; b.id = "other"
        let out = SlotColourPalette.loadedElsewhere(printers: [a, b], current: a, excluding: "3")
        XCTAssertEqual(out.count, 8)
        XCTAssertEqual(Set(out.map(\.hex)).count, 8)
        XCTAssertFalse(out.contains { $0.hex == "#3C0000" }, "the reel being changed is not offered as another reel")
    }

    // MARK: (a) saving, confirmation, the 10 second revert

    /// MUTANT: `observe` ignores the report (never confirms), or confirms on any change.
    func testTheTapShowsTheNewColourAtOnceAndThePrintersReportConfirmsIt() throws {
        let p = try printer(materials: typedIn)
        var t = SlotColourTracker()
        t.begin(slot: "2", hex: "#FF0000", old: "#1E90FF")
        XCTAssertEqual(t.shownHex(for: p.materials[0]), "#FF0000", "optimistic")
        XCTAssertTrue(t.isSaving("2"))
        XCTAssertTrue(t.observe(p.materials).isEmpty, "the old colour in the report is not a confirmation")
        let changed = try printer(materials: typedIn.replacingOccurrences(of: "#1E90FF", with: "#FF0000FF"))
        XCTAssertEqual(t.observe(changed.materials), ["2"])
        XCTAssertFalse(t.isSaving("2"))
    }

    /// MUTANT: the clock starts at the tap (a confirm card being read counts), or never fires.
    func testNoConfirmationIn10SecondsOfTheSendRevertsWithTheSentence() {
        var t = SlotColourTracker()
        let t0 = Date()
        t.begin(slot: "2", hex: "#FF0000", old: "#1E90FF")
        XCTAssertTrue(t.expire(now: t0.addingTimeInterval(600)).isEmpty, "not sent yet (a confirm card is open): no clock")
        t.sent(slot: "2", now: t0)
        XCTAssertTrue(t.expire(now: t0.addingTimeInterval(9.9)).isEmpty)
        XCTAssertEqual(t.expire(now: t0.addingTimeInterval(10)), ["2"])
        XCTAssertFalse(t.isSaving("2"))
        XCTAssertEqual(t.failed["2"]?.message, "The printer didn't take the new colour. Try again, or set it on the printer's screen.")
        XCTAssertEqual(t.failed["2"]?.hex, "#FF0000", "Try again re-sends the colour he chose")
        t.begin(slot: "2", hex: "#00FF00", old: "#1E90FF")
        XCTAssertNil(t.failed["2"], "the next attempt clears the old failure")
    }

    /// A confirm card swiped away fires neither button: every UNSENT colour goes back with no error, a sent one is left alone.
    /// MUTANT: `cancelUnsent` does nothing (the row stays on "Saving…" with a colour that was never sent).
    func testSwipingTheConfirmCardAwayCancelsEveryUnsentColourAndOnlyThose() {
        var t = SlotColourTracker()
        t.begin(slot: "1", hex: "#FF0000", old: "#1E90FF")
        t.begin(slot: "2", hex: "#00FF00", old: "#1E90FF")
        t.sent(slot: "2", now: Date())
        t.cancelUnsent()
        XCTAssertFalse(t.isSaving("1"), "never sent: back to the printer's colour")
        XCTAssertNil(t.failed["1"], "and no error")
        XCTAssertTrue(t.isSaving("2"), "already sent: still waiting for the printer's report")
    }

    func testDecliningTheConfirmCardLeavesNoFailureAndARefusalKeepsTheHubsWords() {
        var t = SlotColourTracker()
        t.begin(slot: "2", hex: "#FF0000", old: nil)
        t.cancel(slot: "2")
        XCTAssertFalse(t.isSaving("2")); XCTAssertNil(t.failed["2"])
        t.begin(slot: "2", hex: "#FF0000", old: nil)
        t.fail(slot: "2", message: "That reel is feeding the print")
        XCTAssertEqual(t.failed["2"]?.message, "That reel is feeding the print")
    }

    // MARK: (b) AMS humidity

    private let amsPrinter = """
    ,"ams_units":[
     {"unit":1,"label":"AMS 1","kind":"ams","humidity_pct":38,"temp_c":27.4,"sensor":true,
      "drying":{"active":true,"remaining_min":130,"temp_c":55,"material":"PETG"}},
     {"unit":2,"label":"AMS 2","kind":"ams_3h","humidity_pct":41,"sensor":true,"unverified":true,
      "zones":[{"zone":1,"slots":[0,1],"humidity_pct":38},{"zone":2,"slots":[2,3],"humidity_pct":41}]},
     {"unit":3,"label":"AMS lite","kind":"ams_lite","sensor":false}]
    """
    private let petg = ##"{"slot":"0","colour_hex":"#101010","type":"PETG","active":false,"label":"AMS 1, slot 1"}"##

    /// MUTANT: the line is drawn for a sensor-less AMS lite, or the zone form is lost.
    func testTheAmsLinesSayWhatThePrinterSaysAndTheLiteSaysNothing() throws {
        let p = try printer(materials: petg, extra: amsPrinter)
        XCTAssertEqual(p.amsUnits.count, 3)
        let one = FilamentLogic.amsLine(p.amsUnits[0], in: p)
        XCTAssertEqual(one?.text, "AMS 1 · 38% humidity · 27°C")
        XCTAssertEqual(one?.drying, "Drying: 2 h 10 m left")
        XCTAssertEqual(one?.damp, false, "38% is under the 40% line for PETG")
        let two = FilamentLogic.amsLine(p.amsUnits[1], in: p)
        XCTAssertEqual(two?.text, "AMS 2 · 38% / 41% (two zones)")
        XCTAssertEqual(two?.note, "(not yet checked against your printer)")
        XCTAssertNil(FilamentLogic.amsLine(p.amsUnits[2], in: p), "no sensor: no line at all, not 'not available'")
        XCTAssertEqual(FilamentLogic.amsLiteNote(p), "The AMS lite has no humidity sensor.")
        XCTAssertNil(FilamentLogic.amsLiteNote(try printer(materials: petg)), "an old hub: no note")
    }

    /// MUTANT: one threshold for every material.
    func testTheDampWordFollowsTheMostSensitiveMaterialLoaded() throws {
        let tpu = ##"{"slot":"0","colour_hex":"#101010","type":"TPU","active":false,"label":"AMS 1, slot 1"}"##
        let unit = #","ams_units":[{"unit":1,"label":"AMS 1","kind":"ams","humidity_pct":30,"sensor":true}]"#
        let sensitive = try printer(materials: tpu, extra: unit)
        XCTAssertEqual(FilamentLogic.amsLine(sensitive.amsUnits[0], in: sensitive)?.damp, true, "30% over the 25% line for TPU")
        let plain = try printer(materials: petg, extra: unit)
        XCTAssertEqual(FilamentLogic.amsLine(plain.amsUnits[0], in: plain)?.damp, false, "30% is under the 40% line for PETG")
    }

    // MARK: (d) run-out text

    /// MUTANT: a 'fine' or 'unknown' verdict draws the amber line.
    func testTheRunOutLineIsOnlyForAReelThatWillNotLast() throws {
        var tz = TimeZone(identifier: "UTC")!; tz = TimeZone(secondsFromGMT: 0) ?? tz
        func line(_ verdict: String, during: Bool = true) throws -> String? {
            let m = ##"{"slot":"0","type":"PLA","active":true,"runs_out":{"during_this_print":\##(during),"at":"2025-11-17T03:40:00Z","verdict":"\##(verdict)"}}"##
            return FilamentLogic.runsOutLine(try printer(materials: m).materials[0], timeZone: tz)
        }
        XCTAssertEqual(try line("will_run_out"), "Runs out during this print (around 03:40)")
        XCTAssertEqual(try line("tight"), "May run out during this print (around 03:40)")
        XCTAssertNil(try line("fine"))
        XCTAssertNil(try line("unknown"))
        XCTAssertNil(try line("will_run_out", during: false))
        let odd = try printer(materials: ##"{"slot":"0","type":"PLA","active":true,"runs_out":"soon"}"##)
        XCTAssertNil(FilamentLogic.runsOutLine(odd.materials[0]), "an odd shape costs the line, not the printer")
    }

    /// MUTANT: a rate from under 3 prints is shown, or "0 days".
    func testTheUsualRateIsAGuessWordedAsOneAndNeverFromOnePrint() throws {
        func f(_ days: Double, prints: Int) -> PrinterFilament.Slot.Forecast {
            .init(usual: .init(days: days, perDayG: 10, prints: prints))
        }
        XCTAssertEqual(FilamentLogic.usualLine(f(14, prints: 3)), "About 2 weeks at your usual rate (3 prints)")
        XCTAssertEqual(FilamentLogic.usualLine(f(4, prints: 5)), "About 4 days at your usual rate (5 prints)")
        XCTAssertNil(FilamentLogic.usualLine(f(14, prints: 2)))
        XCTAssertNil(FilamentLogic.usualLine(f(0, prints: 9)))
        XCTAssertNil(FilamentLogic.usualLine(nil))
        let json = ##"{"printer_id":"a1","slots":[{"slot":0,"can_adopt":false,"forecast":{"usual":{"days":14,"prints":3},"this_print":"x"}}]}"##
        let decoded = try HubCoding.decode(PrinterFilament.self, from: Data(json.utf8))
        XCTAssertEqual(decoded.slots[0].forecast?.usual?.prints, 3)
        XCTAssertNil(decoded.slots[0].forecast?.thisPrint?.verdict)
    }

    // MARK: the two new switches

    /// MUTANT: either switch off by default, or its push event not governed by it.
    func testTheTwoNewSwitchesAreOnByDefaultAndGoverntheirPushes() {
        let prefs = NotificationPrefs(defaults: UserDefaults(suiteName: "wave3-\(UUID().uuidString)")!)
        XCTAssertTrue(prefs.isOn(.firstLayerDone)); XCTAssertTrue(prefs.isOn(.amsHumidity))
        XCTAssertEqual(NotificationPrefs.Event.firstLayerDone.title, "First layer finished (with a photo)")
        XCTAssertEqual(NotificationPrefs.Event.amsHumidity.title, "AMS getting damp")
        XCTAssertEqual(NotificationPrefs.preference(forEvent: "first_layer_done"), .firstLayerDone)
        XCTAssertEqual(NotificationPrefs.preference(forEvent: "ams_damp"), .amsHumidity)
        XCTAssertEqual(NotificationPrefs.preference(forEvent: "reel_runs_out"), .printPaused)
        prefs.set(.amsHumidity, false)
        XCTAssertFalse(prefs.shouldPresent(userInfo: ["event": "ams_damp"]))
        XCTAssertEqual(prefs.events["first_layer_done"], true)
    }

    // MARK: the user's under-100 ms rule, as far as a unit test can reach

    /// The sheet's first layout, hosted in a real window, and the optimistic dot change, both under 100 ms. The real tap-to-pixel
    /// path needs a UI test; this pins the two parts this code owns. MUTANT: do the send before updating the state (the state
    /// change then waits on the network) is not reachable here, so the cost of the colour change itself is what is timed.
    func testTheSheetOpensAndTheDotChangesInUnder100Ms() async throws {
        let p = try printer(materials: typedIn)
        let m = p.materials[0]
        // dot update: begin() then what the row reads back
        let t0 = CFAbsoluteTimeGetCurrent()
        var tracker = SlotColourTracker()
        tracker.begin(slot: m.id, hex: "#FF0000", old: m.colourHex)
        XCTAssertEqual(tracker.shownHex(for: m), "#FF0000")
        let dotMs = (CFAbsoluteTimeGetCurrent() - t0) * 1000
        XCTAssertLessThan(dotMs, 100, "the dot changes at once")

        // sheet open: construct and lay out in a real window. The first layout in a process also pays SwiftUI's one-off start-up
        // (measured 104 ms cold on the simulator), which the app has long paid by the time a person can tap a swatch, so the
        // rule is asserted on the second; the cold figure is printed.
        func openOnce() -> Double {
            let sheet = SlotColourSheet(title: SlotColourLogic.sheetTitle(p, m), nowLine: SlotColourLogic.nowLine(m),
                                        currentHex: m.colourHex, others: SlotColourPalette.loadedElsewhere(printers: [p], current: p, excluding: m.id),
                                        onPick: { _ in })
            let t1 = CFAbsoluteTimeGetCurrent()
            let host = UIHostingController(rootView: sheet)
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
            window.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
            window.rootViewController = host
            window.makeKeyAndVisible()
            host.view.layoutIfNeeded()
            let ms = (CFAbsoluteTimeGetCurrent() - t1) * 1000
            window.isHidden = true
            return ms
        }
        let coldMs = openOnce()
        let sheetMs = openOnce()
        XCTAssertLessThan(sheetMs, 100, "the sheet's warm first layout took \(Int(sheetMs)) ms")
        print("WAVE3-TIMING sheetCold=\(Int(coldMs))ms sheetWarm=\(Int(sheetMs))ms dot=\(String(format: "%.3f", dotMs))ms")
    }
}

/// WAVE 3 (a), SV08 Max: a printer that stores no colour. The hub says so on the slot row of `GET /v1/printers/{id}/filament`
/// (`colour_saved_in: "hub"`); the same colour sheet then saves on the hub's reel record instead of sending the printer a command.
@MainActor
final class Wave3HubColourTests: XCTestCase {
    private let note = "Saved in PrinterPilot. The printer does not store colours."

    private func sv08(state: String = "idle") throws -> Printer {
        let json = ##"{"id":"sv08-max","name":"SV08 Max","family":"klipper","brand":"Sovol","model":"SV08 Max","shape":"corexy","tier":"full","online":true,"state":"\##(state)","materials":[]}"##
        return try HubCoding.decode(Printer.self, from: Data(json.utf8))
    }

    private func filament(flags: String, colour: String = "#1E90FF") throws -> PrinterFilament {
        let json = ##"""
        {"printer_id":"sv08-max","slots":[{"slot":0,"loaded":null,"can_adopt":false,"slot_unreported":true,\##(flags),
          "reel":{"id":"r1","name":"PETG White","state":"active","material":"PETG","confidence":"counted","confidence_text":"Counted.",
                  "remaining":{"grams":276.1,"metres":90.4,"margin_g":37.2,"margin_m":12.2},"last_estimate_g":null,
                  "start_weight_g":1000,"start_weight_source":"given by you","spool_weight_g":190,"colour_hex":"\##(colour)"}}]}
        """##
        return try HubCoding.decode(PrinterFilament.self, from: Data(json.utf8))
    }

    private let hubFlags = ##""colour_settable":true,"colour_not_settable_why":null,"colour_saved_in":"hub","colour_note":"Saved in PrinterPilot. The printer does not store colours.""##
    private func sole(_ p: Printer) -> Printer.Material {
        Printer.Material(slot: FlexString("nozzle"), tool: nil, colourHex: nil, type: nil, name: nil, remainingPct: nil, active: true)
    }

    /// MUTANT: `hubSave` ignores `colour_saved_in` / `colour_settable`, or drops the note.
    func testTheHubOffersASaveOnlyWhereItSaysItKeepsTheColour() throws {
        let p = try sv08()
        let m = sole(p)
        let on = SlotColourLogic.hubSave(try filament(flags: hubFlags), printer: p, material: m)
        XCTAssertEqual(on, SlotColourLogic.HubSave(slot: 0, note: note, hex: "#1E90FF"))
        let printerStores = ##""colour_settable":true,"colour_not_settable_why":null,"colour_saved_in":null,"colour_note":null"##
        XCTAssertNil(SlotColourLogic.hubSave(try filament(flags: printerStores), printer: p, material: m), "the printer keeps this colour: its own command")
        let notSettable = ##""colour_settable":false,"colour_not_settable_why":"x","colour_saved_in":"hub","colour_note":"n""##
        XCTAssertNil(SlotColourLogic.hubSave(try filament(flags: notSettable), printer: p, material: m))
        XCTAssertNil(SlotColourLogic.hubSave(try filament(flags: ##""can_adopt2":false"##), printer: p, material: m), "an old hub sends no flags: no button")
        XCTAssertNil(SlotColourLogic.hubSave(nil, printer: p, material: m))
    }

    /// MUTANT: the print-state locks apply to a hub colour, or the row has no button.
    func testAHubColourCanBeSetAnyTimeIncludingMidPrint() throws {
        for state in ["idle", "printing", "paused"] {
            let p = try sv08(state: state)
            let hub = SlotColourLogic.hubSave(try filament(flags: hubFlags), printer: p, material: sole(p))
            XCTAssertEqual(SlotColourLogic.offer(p, sole(p), hub: hub), .button, state)
        }
        // The same single, active nozzle with no hub offer keeps the old lock mid-print (an A1-style reel the print feeds).
        let p = try sv08(state: "printing")
        var m = sole(p); m.colourSettable = true
        XCTAssertEqual(SlotColourLogic.offer(p, m), .reason("Change this colour after the print"))
    }

    /// MUTANT: a hub colour goes out as a printer command, or a printer colour is saved on the hub.
    func testThePickedColourBecomesTheHubSaveOrThePrinterCommandNeverTheOther() throws {
        let p = try sv08()
        let hub = SlotColourLogic.hubSave(try filament(flags: hubFlags), printer: p, material: sole(p))
        XCTAssertEqual(SlotColourLogic.request(sole(p), hub: hub, hex: "1e90ff"), .hubSave(slot: 0, hex: "#1E90FF"))
        var tray = sole(p)
        tray = Printer.Material(slot: FlexString("3"), tool: nil, colourHex: "#00AE42", type: "PLA", name: nil, remainingPct: nil, active: false)
        XCTAssertEqual(SlotColourLogic.request(tray, hub: nil, hex: "#1E90FF"),
                       .printerCommand(args: ["slot": .number(3), "colour_hex": .string("#1E90FF")]))
        XCTAssertNil(SlotColourLogic.request(tray, hub: nil, hex: "not a colour"))
        XCTAssertNil(SlotColourLogic.request(sole(p), hub: hub, hex: "not a colour"))
    }

    /// MUTANT: `saveOnHub` swallows the refusal, shows its own words, or does not call the hub.
    func testASaveReachesTheHubAndARefusalComesBackInTheHubsWords() async throws {
        let hub = MockHub(ticking: false)
        let done = await SlotColourLogic.saveOnHub(hub, printerId: "sv08-max", slot: 0, hex: "#1E90FF")
        XCTAssertNil(done)
        let after = try await hub.printerFilament(printerId: "sv08-max")
        XCTAssertEqual(after.slots[0].reel?.colourHex, "#1E90FF", "the hub's reel record now holds the colour")
        let refused = await SlotColourLogic.saveOnHub(hub, printerId: "sv08-max", slot: 9, hex: "#1E90FF")
        XCTAssertEqual(refused, "There is no reel in that slot to give a colour to. Add the reel first, then set its colour.")
    }

    /// MUTANT: the 422/409 body is dropped to a bare status, or only the reason is kept.
    func testTheHubsRefusalKeepsBothTheSentenceAndTheNextStep() throws {
        let body = Data(##"{"reason":"This printer keeps the colour itself, so it cannot be saved in PrinterPilot.","fix":"Change it with the colour button on the slot, or on the printer's screen."}"##.utf8)
        for status in [422, 409] {
            XCTAssertThrowsError(try HTTPHubClient.checkColourSave(status: status, data: body)) { e in
                XCTAssertEqual(SlotColourLogic.hubSaveMessage(e),
                               "This printer keeps the colour itself, so it cannot be saved in PrinterPilot. Change it with the colour button on the slot, or on the printer's screen.")
            }
        }
        XCTAssertNoThrow(try HTTPHubClient.checkColourSave(status: 200, data: Data()))
        XCTAssertEqual(SlotColourLogic.hubSaveMessage(HubError.notFound).prefix(8), "This Pri")
    }

    /// The sheet draws the hub's sentence under the picker when it has one, and nothing for a printer-stored colour.
    /// MUTANT: drop the `note` branch in `SlotColourSheet` -> red.
    func testTheSheetShowsTheHubsNoteUnderThePicker() async throws {
        func sheet(note: String?) -> SlotColourSheet {
            SlotColourSheet(title: "Colour of the loaded reel", nowLine: "Now: Blue", currentHex: "#1E90FF", others: [], note: note, onPick: { _ in })
        }
        let with = HostedUI.ids(await HostedUI.identifiers(in: sheet(note: note), size: CGSize(width: 390, height: 2400)))
        let without = HostedUI.ids(await HostedUI.identifiers(in: sheet(note: nil), size: CGSize(width: 390, height: 2400)))
        XCTAssertTrue(with.contains("slotColourNote"))
        XCTAssertFalse(without.contains("slotColourNote"))
        XCTAssertTrue(with.contains("slotColourSheet"), "the probe works at all: the sheet itself was laid out")
    }
}
