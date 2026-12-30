import XCTest
@testable import PrinterPilot

/// "Send to Make" has to MEAN Make.
///
/// Before this, the browser stayed open behind a banner reading "Added X to Make" while the model sat in the
/// Library four taps from anything, and the banner's wording named a screen the model had not reached. The
/// requirements ledger carries that as D8/E9.
final class SendToMakeTests: XCTestCase {

    private func tempFile(_ name: String, bytes: Int = 64) throws -> URL {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("pp-site-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let f = dir.appendingPathComponent(name)
        try Data(repeating: 7, count: bytes).write(to: f)
        addTeardownBlock { try? FileManager.default.removeItem(at: dir) }
        return f
    }

    // MARK: the handover

    /// MUTANT: stop setting `handoff` (the browser stays open behind a banner, which is the old behaviour).
    @MainActor func testADownloadedModelIsHandedToMakeWithWhatTheHubSaidAboutIt() async throws {
        let hub = MockHub()
        let model = SiteBrowserModel(site: .makerworld, hubProvider: { hub })
        let file = try tempFile("snake.3mf")

        await model.captured(file: file, filename: "snake.3mf", pageURL: URL(string: "https://makerworld.com/en/models/1"),
                             pageTitle: "Snake fidget - MakerWorld")

        let handoff = try XCTUnwrap(model.handoff, "the browser must hand the model over, not stop at a banner")
        XCTAssertEqual(handoff.item.name, "Snake fidget")
        XCTAssertNotNil(handoff.item.path, "Make needs a path to open anything")
        // ASKED BEFORE HANDING OVER, so Make does not open on an empty sheet while the hub thinks about it.
        XCTAssertNotNil(handoff.inspection, "the hub's answer travels with the model")
        let asked = await hub.inspectCalls
        XCTAssertEqual(asked.count, 1)
    }

    /// The downloaded file goes WITH the model, so "Save a copy" survives the browser closing — and closing the
    /// browser must not delete the file out from under the screen that now owns it.
    /// MUTANT: leave `heldCopy` set after the handover (`cleanUp` then deletes the handed-over file).
    @MainActor func testTheDownloadedFileSurvivesTheBrowserClosing() async throws {
        let hub = MockHub()
        let model = SiteBrowserModel(site: .makerworld, hubProvider: { hub })
        let file = try tempFile("snake.3mf")

        await model.captured(file: file, filename: "snake.3mf", pageURL: nil, pageTitle: nil)
        let carried = try XCTUnwrap(model.handoff?.file)
        XCTAssertEqual(carried, file)

        model.cleanUp()                                   // the sheet closing

        XCTAssertTrue(FileManager.default.fileExists(atPath: carried.path),
                      "the file was handed over, so the browser must not delete it")
        XCTAssertNil(model.heldCopy, "and the browser must not still claim to own it")
    }

    /// A hub with no adapt engine has nowhere to send the customer, so the browser stays where they are shopping.
    /// MUTANT: hand over regardless (the browser closes for nothing, mid-browse).
    @MainActor func testAHubThatCannotAdaptKeepsTheCustomerOnThePage() async throws {
        let hub = MockHub(adaptUnavailable: true)
        let model = SiteBrowserModel(site: .makerworld, hubProvider: { hub })

        await model.captured(file: try tempFile("snake.3mf"), filename: "snake.3mf", pageURL: nil, pageTitle: nil)

        XCTAssertNil(model.handoff, "there is nothing to open, so do not close the browser")
        guard case .added = model.phase else { return XCTFail("\(model.phase)") }
    }

    /// THE WORDING. "Added X to Make" named a screen the model had not reached (ledger D8).
    /// MUTANT: restore "Added \(n) to Make".
    @MainActor func testTheFallbackBannerDoesNotClaimTheModelReachedMake() async throws {
        let hub = MockHub(adaptUnavailable: true)
        let model = SiteBrowserModel(site: .makerworld, hubProvider: { hub })
        await model.captured(file: try tempFile("snake.3mf"), filename: "snake.3mf", pageURL: nil, pageTitle: nil)

        let said = try XCTUnwrap(model.statusSentence)
        XCTAssertTrue(said.contains("Library"), said)
        XCTAssertFalse(said.contains("to Make"), "it is in the Library, which is not Make: \(said)")
    }

    // MARK: which printer, and when it does not need to ask

    /// ONE printer with ONE thing it could do is not a question. — so with one, it must not ask.
    /// MUTANT: return the first action whenever there is one (it would auto-adapt with two printers on screen).
    @MainActor func testOnePrinterWithOneOptionIsNotAQuestionAndTwoPrintersAre() {
        func flow(_ printers: [AdaptPrinterAnswer]) -> AdaptFlowModel {
            AdaptFlowModel(path: "p", name: "n", inspection: AdaptInspection(hubSentence: "s", printers: printers),
                           hubProvider: { nil })
        }
        let one = AdaptPrinterAnswer(id: "u1", name: "U1", status: "ready_to_adapt")
        let two = AdaptPrinterAnswer(id: "sv08", name: "SV08 Max", status: "ready_to_adapt")

        XCTAssertEqual(flow([one]).soleAction?.printerId, "u1", "one printer, one thing to do: just do it")
        XCTAssertNil(flow([one, two]).soleAction, "two printers is a question, and it must be asked")
        XCTAssertNil(flow([]).soleAction)
    }

    /// A model ALREADY prepared for the only printer has nothing to do, so there is nothing to start either.
    /// MUTANT: treat a native printer's row as an action.
    @MainActor func testAModelAlreadyPreparedForTheOnlyPrinterStartsNothing() {
        let native = AdaptPrinterAnswer(id: "u1", name: "U1", alreadyNative: true)
        let flow = AdaptFlowModel(path: "p", name: "n",
                                  inspection: AdaptInspection(hubSentence: "Prepared for your U1.", printers: [native]),
                                  hubProvider: { nil })
        XCTAssertNil(flow.soleAction)
    }

    /// Opening a Library model to LOOK at it must never start a slice. Auto-start is only for the handover.
    /// MUTANT: drop the `autoAdapt` flag and always act on `soleAction`.
    @MainActor func testTappingALibraryRowDoesNotStartAdaptingOnItsOwn() async throws {
        let hub = MockHub()
        let inspection = try await hub.inspectAdapt(path: "library/models/x/a.3mf")
        let flow = AdaptFlowModel(path: "library/models/x/a.3mf", name: "a", inspection: inspection,
                                  hubProvider: { hub }, pollInterval: 0.01)
        await flow.start()
        XCTAssertEqual(flow.phase, .offer, "it offers; it does not act")
        let applied = await hub.applyCalls
        XCTAssertTrue(applied.isEmpty, "nothing was sliced")
    }

    // MARK: a tap that did nothing

    /// SAID, NEVER SILENT. A download control that starts nothing used to leave the customer looking at a page
    /// that had not changed, with no way to tell a broken button from a slow one.
    /// MUTANT: never set the failed phase when the watch fires.
    @MainActor func testADownloadControlThatStartsNothingSaysSo() async throws {
        let model = SiteBrowserModel(site: .makerworld, hubProvider: { MockHub() })
        let said = SiteBrowserModel.nothingHappened(label: "Send STL/CAD to Make", site: .makerworld)
        XCTAssertTrue(said.contains("Send STL/CAD to Make"), said)
        XCTAssertTrue(said.contains("MakerWorld"), said)
        // The two ordinary reasons, named so the customer can act rather than just be told it failed.
        XCTAssertTrue(said.lowercased().contains("signed-in") || said.lowercased().contains("sign in"), said)
        XCTAssertTrue(said.contains("3MF"), said)
        XCTAssertEqual(model.phase, .browsing)
    }

    /// A download that DID start must not be told it did nothing.
    /// MUTANT: stop cancelling the watch in `downloadStarted`.
    @MainActor func testAStartedDownloadCancelsTheWatch() async throws {
        let model = SiteBrowserModel(site: .makerworld, hubProvider: { MockHub() })
        model.sendTapped("Send 3MF to Make")
        model.downloadStarted("snake.3mf")
        // Long enough that a watch left running would have fired by now, were it not cancelled.
        try await Task.sleep(nanoseconds: 300_000_000)
        guard case .downloading = model.phase else { return XCTFail("\(model.phase)") }
    }

    /// The watch is generous on purpose: MakerWorld builds the STL set on the fly, so a slow answer is normal and
    /// a short watch would cry wolf on a download that was about to work.
    func testTheWatchIsLongEnoughToBeHonest() {
        XCTAssertGreaterThanOrEqual(SiteBrowserModel.tapWatchSeconds, 10)
    }

    // MARK: searching the sites

    /// The sites' own search pages are what the site pages load for a search (AI search and Search both), so these have to be real.
    /// Both shapes were MEASURED in a real browser; a plain HTTP client gets 403 from both sites.
    /// MUTANT: swap the two query parameter names.
    func testEachSiteSearchesWithItsOwnQueryParameter() throws {
        let p = try XCTUnwrap(ModelSite.printables.searchURL("owl on the shelf"))
        XCTAssertEqual(p.host, "www.printables.com")
        XCTAssertEqual(p.path, "/search/models")
        XCTAssertEqual(p.query, "q=owl%20on%20the%20shelf")

        let m = try XCTUnwrap(ModelSite.makerworld.searchURL("owl on the shelf"))
        XCTAssertEqual(m.host, "makerworld.com")
        XCTAssertEqual(m.path, "/en/search/models")
        XCTAssertEqual(m.query, "keyword=owl%20on%20the%20shelf")

        // Both stay on the site, so `ModelSite.owning` still claims the page and the sign-in banner is right.
        XCTAssertEqual(ModelSite.owning(p), .printables)
        XCTAssertEqual(ModelSite.owning(m), .makerworld)
    }

    /// An empty search is not a search, and must not navigate anywhere.
    func testAnEmptySearchGoesNowhere() {
        XCTAssertNil(ModelSite.makerworld.searchURL(""))
        XCTAssertNil(ModelSite.printables.searchURL("   "))
    }

    /// "Search both": each site's browser opens straight on ITS OWN results page for the same words, and a blank search
    /// opens home rather than a results page for nothing. MUTANT: start on `homeURL` always, or swap the sites' URLs.
    @MainActor func testSearchBothOpensEachSiteOnItsOwnResults() throws {
        for site in ModelSite.allCases {
            let hit = SiteBrowserModel(site: site, search: "dragon", hubProvider: { nil })
            XCTAssertEqual(hit.startURL, site.searchURL("dragon"))
            XCTAssertNotEqual(hit.startURL, site.homeURL)
            XCTAssertEqual(SiteBrowserModel(site: site, search: "  ", hubProvider: { nil }).startURL, site.homeURL)
            XCTAssertEqual(SiteBrowserModel(site: site, hubProvider: { nil }).startURL, site.homeURL, "no search is the old behaviour")
        }
        XCTAssertEqual(SearchBothSheet.terms("  dragon \n"), "dragon")
        XCTAssertNil(SearchBothSheet.terms("   "))
    }

    // MARK: the two doors

    /// The user's own structure, tightened by him So the count is EXACTLY two and the first door holds EXACTLY three, and
    /// both are asserted as whole lists rather than by `contains` -- a third door and a fourth option are precisely what
    /// drifted back in last time, and `contains` cannot see either.
    ///
    /// The thing that would otherwise quietly rot is an option drifting into the wrong door, or slicing creeping
    /// back in as a door of its own.
    /// MUTANT: add a third door, add a fourth option to door one, put `online` under "new", or add a `slice`
    /// door back.
    func testTheMenuIsTwoDoorsAndSlicingIsNotOneOfThem() {
        let doors = MakeSource.doors(cadReady: true, meshyReady: false)
        XCTAssertEqual(doors.map(\.id), [MakeDoor.newId, MakeDoor.openId],
                       "two doors and nothing else: Recent files was a third and is now a list behind door two")
        XCTAssertEqual(doors[0].options.map(\.id), ["ask", "cad"],
                       "with no Meshy key on the hub the Meshy row is absent, and there are no past files")
        XCTAssertEqual(MakeSource.doors(cadReady: true, meshyReady: true)[0].options.map(\.id), ["ask", "meshy", "cad"],
                       "three options behind 'build something new' when the hub holds a Meshy key")
        XCTAssertEqual(doors[1].options.map(\.id), ["prepare", "online", "findboth"])
        XCTAssertEqual(MakeDoor.recentCount, 20)
        let everything = doors.flatMap(\.options).map(\.id)
        XCTAssertFalse(everything.contains("slice"),
                       "slicing is something you do to a model you have, not a way to get one")
    }

    /// THE WORDS ON THE TWO DOORS ARE HIS. The old pair said "Make something new" and "Open something already made",
    /// which is the same idea in someone else's words -- and he has now asked for this screen twice, so the wording
    /// is the part he will check.
    /// MUTANT: reword either door title.
    func testTheDoorsAreWordedTheWayHeAskedFor() {
        let doors = MakeSource.doors(cadReady: true, meshyReady: false)
        XCTAssertEqual(doors[0].title, "Build something new")
        XCTAssertEqual(doors[1].title, "Open something that exists")
        XCTAssertEqual(doors[1].options.first { $0.id == "prepare" }?.title, "Browse somewhere else")
    }

    /// A row that is not built says so and cannot be tapped. An absent row reads as "this app cannot do that";
    /// a row that opens nothing is worse again.
    /// Meshy appears only when the hub holds a key, and its tap always opens the Meshy sheet.
    func testNothingOffersATapThatOpensNothing() {
        for door in MakeSource.doors(cadReady: false, meshyReady: false) + MakeSource.doors(cadReady: false, meshyReady: true) {
            for option in door.options where option.isTappable {
                XCTAssertTrue(["ask", "meshy", "cad", "designs", "prepare", "online", "findboth"].contains(option.id),
                              "\(option.id) is tappable but has nothing to open")
            }
        }
    }

    /// No row on the Make screen is called "Search ...", and the two sites are named for themselves. (The AI search row is his own named
    /// feature and does not start with the word.)
    /// MUTANT / REVERT: title the Printables or MakerWorld row "Search Printables" / "Search MakerWorld" again.
    func testNoRowOnTheMakeScreenStartsWithSearch() throws {
        let rows = MakeSource.doors(cadReady: true, meshyReady: false).flatMap(\.options)
        for row in rows {
            XCTAssertFalse(row.title.lowercased().hasPrefix("search"), "Make row \"\(row.title)\" starts with Search")
        }
        XCTAssertEqual(rows.first { $0.id == "online" }?.title, "Browse online models")
    }

    /// ONE GATEWAY TO THE TWO SITES. The separate Printables and MakerWorld rows are gone; one row opens the browser, which
    /// carries the toggle. MUTANT / REVERT: put either old row back, or rename the new one.
    func testThereIsOneBrowseOnlineModelsRowAndNoPerSiteRows() throws {
        let rows = MakeSource.doors(cadReady: true, meshyReady: true).flatMap(\.options)
        XCTAssertEqual(rows.filter { $0.id == "online" }.count, 1)
        XCTAssertFalse(rows.contains { $0.id == "printables" || $0.id == "makerworld" }, "no per-site rows")
        XCTAssertFalse(rows.contains { $0.title == "Printables" || $0.title == "MakerWorld" })
        let row = try XCTUnwrap(rows.first { $0.id == "online" })
        XCTAssertEqual(row.title, "Browse online models")
        XCTAssertTrue(row.blurb.contains("MakerWorld") && row.blurb.contains("Printables") && row.blurb.contains("Make"), row.blurb)
        XCTAssertTrue(row.isTappable)
    }

    /// The browser opens on the site last used, MakerWorld by default, and the screen is titled "Online models".
    /// MUTANT: make `lastUsed` always return `.printables`; drop `remember` from `switchSite`; retitle the screen
    /// with the site name.
    @MainActor func testTheGatewayOpensOnTheLastSiteUsedAndDefaultsToMakerWorld() async throws {
        let d = try XCTUnwrap(UserDefaults(suiteName: "online-models-\(UUID().uuidString)"))
        XCTAssertEqual(ModelSite.lastUsed(d), .makerworld, "first time: MakerWorld")
        ModelSite.remember(.printables, d)
        XCTAssertEqual(ModelSite.lastUsed(d), .printables)
        // Thingiverse became a real site, so the unknown word has to be one we never offer.
        d.set("cults3d", forKey: ModelSite.lastUsedKey)
        XCTAssertEqual(ModelSite.lastUsed(d), .makerworld, "a word we do not know falls back, never crashes")
        d.set("thingiverse", forKey: ModelSite.lastUsedKey)
        XCTAssertEqual(ModelSite.lastUsed(d), .thingiverse, "every site we offer is remembered")
        XCTAssertEqual(SiteHomeView.screenTitle, "Online models")
    }
}
