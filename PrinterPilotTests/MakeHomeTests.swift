import SwiftUI
import XCTest
@testable import PrinterPilot

/// MAKE, REDESIGNED (phone-06). Each test names the MUTATION that turns it red.
@MainActor
final class MakeHomeTests: XCTestCase {
    private func file(_ name: String, opened: TimeInterval? = nil) -> PilotFile {
        PilotFile(path: "/Users/alex/PrinterPilot/\(name)", name: name, kind: (name as NSString).pathExtension, kindWord: nil, size: 10,
                  sizeText: "10 B", modified: nil, lastOpened: opened.map { Date(timeIntervalSince1970: $0) }, lastPrinted: nil,
                  hasThumbnail: true)
    }

    /// ONE SEARCH ACROSS YOUR MODELS: every word must be in the name, newest first; G-code is not a model.
    /// MUTATION: `allSatisfy` -> `contains` (any word) -> "fidget spinner" matches the tree -> red.
    func testYourModelsMatchEveryWordNewestFirst() {
        let files = [file("Corkscrew tree.3mf", opened: 10), file("Christmas fidget tree.3mf", opened: 20),
                     file("Fidget spinner.3mf", opened: 30), file("Christmas fidget.gcode", opened: 40)]
        XCTAssertEqual(MakeHomeLogic.match(files, words: "christmas fidget").map(\.name), ["Christmas fidget tree.3mf"])
        XCTAssertEqual(MakeHomeLogic.match(files, words: "").map(\.name),
                       ["Fidget spinner.3mf", "Christmas fidget tree.3mf", "Corkscrew tree.3mf"])
    }

    /// "Fits ..." is said only when the hub said so, about HIS printers.
    /// MUTATION: return "Fits all" when `fits` is nil -> red.
    func testFitsIsOnlyWhatTheHubSaid() async throws {
        let printers = Array(try await MockHub(ticking: false).printers().prefix(3))
        let all = SiteCard(site: "makerworld", id: "1", title: "Spinner", fits: printers.map(\.id))
        XCTAssertEqual(MakeHomeLogic.fits(all, printers: printers), "Fits all 3 printers")
        let one = SiteCard(site: "makerworld", id: "2", title: "Big", fits: [printers[1].id])
        XCTAssertEqual(MakeHomeLogic.fits(one, printers: printers), "Fits the \(PrinterShortName.of(printers[1].name))")
        XCTAssertNil(MakeHomeLogic.fits(SiteCard(site: "printables", id: "3", title: "Unknown", fits: nil), printers: printers))
        XCTAssertEqual(MakeHomeLogic.interleave([[all, one], [SiteCard(site: "printables", id: "9", title: "P")]]).map(\.id), ["1", "9", "2"])
        XCTAssertEqual(MakeHomeLogic.sitesHeading(filter: .all, total: 64, searching: true), "Model sites · 64 results")
    }

    /// EVERY MODEL SITE IS A CHIP AND IS SEARCHED, except one whose key this hub says it does not have. MUTATION: `sites` back to MakerWorld
    /// and Printables, or drop the `needsKey` check -> red.
    func testEverySiteIsOnMakeUnlessTheHubHasNoKeyForIt() async {
        let m = MakeHomeModel(hubProvider: { MockHub(ticking: false) }, defaults: UserDefaults(suiteName: UUID().uuidString)!, debounceNanos: 0)
        await m.start()
        XCTAssertEqual(m.filters.map(\.title), ["All", "Mine", "MakerWorld", "Printables", "Thingiverse", "MyMiniFactory"])
        XCTAssertEqual(Set(m.siteStates.keys), Set(ModelSite.standard), "each one was asked")
        XCTAssertEqual(Set(m.siteCards.prefix(MakeHomeLogic.resultsOnAll).map(\.site)), Set(ModelSite.standard.map(\.rawValue)), "All shows one from each")
        let info = { (s: String, needs: Bool) in SiteInfo(site: s, title: s, native: true, needsKey: needs, whyNot: "busy", signedIn: nil, webUrl: nil) }
        let noKey = SitesOverview(sites: [info("makerworld", false), info("thingiverse", true), info("myminifactory", false)], myPrinters: [], myFilaments: [])
        // Thingiverse has no key; Printables is not in the hub's list at all (switched off there), so neither is offered.
        XCTAssertEqual(MakeHomeModel.sites(in: noKey), [.makerworld, .myminifactory])
        XCTAssertEqual(MakeHomeModel.sites(in: nil), ModelSite.standard)
    }

    /// THE SEARCH WORDS SURVIVE A CLOSE (section 5). MUTATION: drop the `defaults.set` in `queryChanged` -> red.
    func testTheSearchWordsAreKept() {
        let d = UserDefaults(suiteName: "pp-make-\(UUID().uuidString)")!
        let m = MakeHomeModel(hubProvider: { nil }, defaults: d, debounceNanos: 0)
        m.query = "christmas fidget"
        m.queryChanged()
        XCTAssertEqual(MakeHomeModel(hubProvider: { nil }, defaults: d).query, "christmas fidget")
    }

    /// PULL DOWN re-reads his models (and the sites) on Make's top, not only the Library and the folder behind the door.
    /// MUTATION: drop `await home.start()` from `MakePullToRefresh.run` -> the failed first read is never retried -> red.
    func testPullToRefreshReReadsYourModels() async {
        let hub = MockHub(ticking: false)
        await hub.setFolderFilesFails(FilesFailure(status: 503, reason: "The hub is busy.", fix: ""))
        let home = MakeHomeModel(hubProvider: { hub }, defaults: UserDefaults(suiteName: UUID().uuidString)!, debounceNanos: 0)
        await home.loadModels()
        XCTAssertNotNil(home.modelsProblem, "the first read failed")
        var loaded = 0, folder = 0
        await MakePullToRefresh.run(home: home, load: { loaded += 1 }, reloadFolder: { folder += 1 })
        XCTAssertNil(home.modelsProblem, "the pull read his models again")
        XCTAssertFalse(home.models.isEmpty)
        XCTAssertEqual([loaded, folder], [1, 1], "and still re-read the Library and the folder")
    }

    /// A pull whose own task SwiftUI cancels part-way (it does, when the screen redraws mid-refresh) still re-reads his models:
    /// the steps after `load` run in a task that was not cancelled, so their requests reach the hub.
    /// MUTATION: run the steps directly in `MakePullToRefresh.run` instead of in a `Task` of their own -> cancelled -> red.
    func testAPullCancelledMidwayStillReReadsYourModels() async {
        let home = MakeHomeModel(hubProvider: { MockHub(ticking: false) }, defaults: UserDefaults(suiteName: UUID().uuidString)!,
                                 debounceNanos: 0)
        var cancelledAfterLoad: Bool?
        var pull: Task<Void, Never>?
        let started = AsyncStream<Void>.makeStream()
        pull = Task { @MainActor in
            for await _ in started.stream { break }                 // `pull` is set before the refresh starts
            // The refresh's OWN task is cancelled while `load` runs, as SwiftUI does when the screen redraws.
            await MakePullToRefresh.run(home: home, load: { pull?.cancel() },
                                        reloadFolder: { cancelledAfterLoad = Task.isCancelled })
        }
        started.continuation.yield()
        await pull?.value
        XCTAssertTrue(pull?.isCancelled ?? false, "the refresh's own task was cancelled")
        XCTAssertEqual(cancelledAfterLoad, false, "the re-read after load ran in a task SwiftUI's cancel did not reach")
        XCTAssertTrue(home.modelsLoaded && !home.models.isEmpty, "and his models were read")
    }

    /// `--reset-ui-state` (UI tests only) starts Make with an empty search box and no kept site feed, so one sweep test's
    /// "dragon" cannot hide the next test's tree, and a kept MakerWorld page cannot stand in for a failed feed's Try again.
    /// MUTATION: drop the `--reset-ui-state` line in `MakeHomeModel.init` or in `SiteFeedCache.init` -> red.
    func testResetUIStateEmptiesTheSearchAndTheKeptFeed() {
        let d = UserDefaults(suiteName: "pp-make-\(UUID().uuidString)")!
        d.set("dragon", forKey: MakeHomeModel.searchKey)
        XCTAssertEqual(MakeHomeModel(hubProvider: { nil }, defaults: d, arguments: []).query, "dragon", "kept without the flag")
        XCTAssertEqual(MakeHomeModel(hubProvider: { nil }, defaults: d, arguments: ["--uitesting", "--reset-ui-state"]).query, "")
        XCTAssertNil(d.string(forKey: MakeHomeModel.searchKey), "and the kept words are gone")

        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("pp-feed-\(UUID().uuidString)")
        SiteFeedCache(directory: dir).saveFirstPage(SiteCardPage(items: [SiteCard(site: "makerworld", id: "1", title: "Flexi")]),
                                                    site: .makerworld)
        XCTAssertNotNil(SiteFeedCache(directory: dir).firstPage(site: .makerworld), "kept without the flag")
        XCTAssertNil(SiteFeedCache(directory: dir, arguments: ["--reset-ui-state"]).firstPage(site: .makerworld))
    }

    /// A SITE THAT FAILS SAYS SO ON ITS OWN, with Try again, and nothing else is lost; no hub at all: "needs a connection".
    /// MUTATION: set every site's state from the first failure -> red.
    func testEachSiteFailsOnItsOwn() async {
        let hub = MockHub(ticking: false)
        await hub.configureSites(hubDown: true)
        let m = MakeHomeModel(hubProvider: { hub }, defaults: UserDefaults(suiteName: UUID().uuidString)!, debounceNanos: 0)
        await m.start()
        XCTAssertFalse(m.models.isEmpty, "your models still show")
        guard case .failed(let why) = m.siteStates[.makerworld] else { return XCTFail("\(String(describing: m.siteStates))") }
        XCTAssertEqual(why, "MakerWorld didn't answer.", "plain words, no codes")
        await hub.configureSites()
        await m.search(.makerworld)
        if case .loaded(let c, _) = m.siteStates[.makerworld] { XCTAssertFalse(c.isEmpty) } else { XCTFail("Try again worked") }
        let none = MakeHomeModel(hubProvider: { nil }, defaults: UserDefaults(suiteName: UUID().uuidString)!)
        await none.start()
        XCTAssertEqual(none.siteStates[.printables], .needsConnection)
    }

    /// EVERY TOOL THE "FROM A FILE" DOOR HID IS NAMED ON MAKE, AND CAD IS NEVER HIDDEN. MUTATION: gate the design row on
    /// `cadReady` (never grey out or hide a feature) -> the no-engine list loses it -> red.
    func testTheFolderAndCadAreRowsOnMakeWhateverTheMac() {
        for ready in [true, false] {
            XCTAssertEqual(MakeHomeTools.rows(cadReady: ready).map(\.tool), [.folder, .design, .change, .aiSearch, .elsewhere])
        }
        XCTAssertTrue(MakeHomeTools.rows(cadReady: false)[1].blurb.contains("isn't installed"))
        XCTAssertEqual(MakeHomeTools.rows(cadReady: true)[0].title, "Your PrinterPilot folder")
    }

    /// The screen (phone-06): search, the chips, your models, the sites' results with Fits, Bring your own: From a file and three live tiles.
    /// MUTATION: grey Shapes again (drop its `tile`) -> the probe goes -> red.
    func testTheMakeScreenIsDrawn() async {
        let hub = MockHub(ticking: false)
        let app = AppModel(hub: hub)
        await app.store.refresh()
        let view = MakeView()
            .environmentObject(app).environmentObject(app.store).environmentObject(app.queue).environmentObject(app.lists)
            .environmentObject(app.arrivals).environmentObject(app.alertsRead)
        let found = await HostedUI.identifiers(in: view, size: CGSize(width: 393, height: 1600), wait: 2.5)
        let ids = HostedUI.ids(found)
        for id in ["makeSearch", "makeYourModels", "makeSiteResults", "makeFromAFile", "makeTile-Shapes", "makeTile-Sketch", "makeTile-Describe it"] {
            XCTAssertTrue(ids.contains(id), "\(id) missing: \(ids.sorted())")
        }
        // HIS FOLDER, CAD AND THE MODEL TOOLS ARE ON MAKE ITSELF. MUTATION: drop `yourFilesAndTools` from the body -> red.
        for t in MakeHomeTools.Tool.allCases {
            XCTAssertTrue(ids.contains("makeTool-\(t.rawValue)"), "makeTool-\(t.rawValue) missing: \(ids.sorted())")
        }
        await RedesignShots.render("phone-06-make-find", view, wait: 2.5)
        await RedesignShots.render("phone-06-make-find-tall", view, size: CGSize(width: 393, height: 1700), wait: 3)
    }
}
