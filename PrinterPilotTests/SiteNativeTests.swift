import XCTest
@testable import PrinterPilot

/// MAKERWORLD AND PRINTABLES AS NATIVE SCREENS. The rules that decide things, against the demo hub and a fake web session. The
/// screens themselves are in `SiteNativeHostedTests`.

// MARK: - Every site call reaches the hub (protocol requirements, not extension defaults)

/// MUTATION: delete any `site…` requirement from `protocol HubAPI` and its test goes red (the extension default runs instead).
final class SiteAPIDispatchTests: XCTestCase {
    private func hub(_ reply: @escaping (URLRequest) -> StubURLProtocol.Reply) -> HubAPI {
        StubURLProtocol.reset()
        StubURLProtocol.handler = { r, _ in reply(r) }
        return HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
    }

    private func asked(_ path: String) -> URLRequest? { StubURLProtocol.seen.first { $0.request.url?.path == path }?.request }

    func testEverySiteRouteReachesTheHub() async throws {
        let h = hub { _ in .init(200, #"{"items":[],"cursor":null,"designer":{"id":"d","name":"D"},"site":"printables","id":"1","title":"T","chips":[],"sorts":[],"filters":[],"sites":[],"item":{"id":"x","name":"x","kind":"model"}}"#) }
        _ = try? await h.sitesOverview()
        _ = try? await h.siteHome(site: "printables")
        _ = try? await h.siteModels(site: "printables", query: SiteQuery(q: "dragon"))
        _ = try? await h.siteModel(site: "printables", id: "2138")
        _ = try? await h.siteFits(site: "printables", id: "2138")
        _ = try? await h.siteComments(site: "printables", id: "2138", cursor: "c2")
        _ = try? await h.siteDesigner(site: "printables", id: "hugo", cursor: nil)
        _ = try? await h.siteMine(site: "makerworld", kind: .likes, cursor: nil, collection: nil)
        _ = try? await h.siteNormalise(site: "makerworld", kind: .cards, payload: Data("{}".utf8), context: Data("{}".utf8))
        _ = try? await h.siteRecent()
        _ = try? await h.siteAdd(site: "printables", id: "2138", request: SiteAddRequest(fileId: "f1"))
        for path in ["/v1/sites", "/v1/sites/printables/browse", "/v1/sites/printables/models", "/v1/sites/printables/models/2138", "/v1/sites/printables/models/2138/fits",
                     "/v1/sites/printables/models/2138/comments", "/v1/sites/printables/designers/hugo", "/v1/sites/makerworld/mine/likes",
                     "/v1/sites/makerworld/normalise", "/v1/sites/recent", "/v1/sites/printables/models/2138/add"] {
            XCTAssertNotNil(asked(path), "\(path) never reached the hub")
        }
        XCTAssertEqual(asked("/v1/sites/printables/models")?.url?.query, "q=dragon")
        XCTAssertEqual(asked("/v1/sites/printables/models/2138/comments")?.url?.query, "cursor=c2")
        let add = StubURLProtocol.seen.first { $0.request.url?.path == "/v1/sites/printables/models/2138/add" }
        XCTAssertEqual(StubURLProtocol.json(add?.body)["file_id"] as? String, "f1")
        let norm = StubURLProtocol.seen.first { $0.request.url?.path == "/v1/sites/makerworld/normalise" }
        XCTAssertEqual(StubURLProtocol.json(norm?.body)["kind"] as? String, "cards")
    }

    /// The 409 is the hub's instruction, not an error to show. MUTATION: drop the 409 case in `SitesWire.result`.
    func testA409IsAnInstructionToFetchInThePhonesSession() async {
        let h = hub { _ in .init(409, #"{"fetch_via_client":{"site":"makerworld","origin":"https://makerworld.com","method":"GET","path":"/api/v1/x"},"kind":"cards","context":{"offset":24,"notes":["n"]}}"#) }
        do {
            _ = try await h.siteMine(site: "makerworld", kind: .likes, cursor: nil, collection: nil)
            XCTFail("a 409 must throw the instruction")
        } catch let f as SiteClientFetch {
            XCTAssertEqual(f.path, "/api/v1/x")
            XCTAssertEqual(f.kind, "cards", "the envelope's kind is carried on the instruction")
            let ctx = f.context.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            XCTAssertEqual((ctx?["offset"] as? NSNumber)?.intValue, 24, "the envelope's context is kept, numbers as numbers")
        } catch { XCTFail("wrong error \(error)") }
    }

    /// A backed-off site names the page to open instead. MUTATION: map 503 to `killSwitch` unconditionally.
    func testABackedOffSiteCarriesItsFallbackPage() async {
        let h = hub { _ in .init(503, #"{"error":"MakerWorld asked us to slow down.","fix":"Try again later.","fallback_url":"https://makerworld.com/en"}"#) }
        do {
            _ = try await h.siteHome(site: "makerworld")
            XCTFail("expected a refusal")
        } catch let b as SiteBackedOff {
            XCTAssertEqual(b.fallbackUrl, "https://makerworld.com/en")
            XCTAssertEqual(SiteProblem.from(b, site: .makerworld).webURL.absoluteString, "https://makerworld.com/en")
        } catch { XCTFail("wrong error \(error)") }
    }

    /// THE LIVE HUB'S SHAPE (Printables 3161, 3D BENCHY), trimmed: a comment author with no `id`, the designer's G-codes as
    /// profiles with string ids, and files. The first live model page failed to decode on the author.
    /// MUTATION: delete `SitePerson.init(from:)`; or put "any profile first" back in `SitePick.best`.
    func testALiveModelPageDecodesAndPrintThisTakesTheModelFile() throws {
        let json = #"""
        {"site":"printables","id":"3161","title":"3D BENCHY","url":"https://www.printables.com/model/3161-3d-benchy",
         "images":[{"url":"https://media.printables.com/a.jpg","thumb":"https://media.printables.com/a.webp"}],
         "designer":{"id":"16","name":"Prusa Research","avatar":null,"url":"https://www.printables.com/@Prusa3D"},
         "description":[{"type":"p","text":"Author: CreativeTools"}],
         "licence":{"code":"CC0","name":"Creative Commons — Public Domain","commercial_ok":true,"remix_ok":true,"note":""},
         "stats":{"likes":22730,"downloads":585605,"prints":null,"makes":9095,"rating":4.94,"ratings":4173,"comments":9795},
         "profiles":[{"id":"gcode:240956","title":"BonkersBenchy_PLA_8m.bgcode","printer":"Prusa MK4S","nozzle_mm":0.4,"seconds":504,
                      "grams":6.0,"plates":null,"colours":[],"needs_ams":null,"matches":{"printer_id":null,"filament":null}}],
         "files":[{"id":"stl:49068","name":"3dbenchy.stl","kind":"stl","size":11285384}],
         "comments_preview":[{"id":"4045","author":{"name":"maker_23","avatar":null},"text":"Looks great.","rating":5,"is_make":false,
                              "images":[],"created":"2019-09-24T06:16:25.958209+00:00"}],
         "tags":["boat"],"category":"3D Printers / Test Models","materials":["PLA"],"paid":false,"stale":false,
         "source":{"site":"printables","url":"https://www.printables.com/model/3161-3d-benchy","id":"3161"}}
        """#
        let page = try HubCoding.decode(SiteModelPage.self, from: Data(json.utf8))
        XCTAssertEqual(page.commentsPreview?.first?.author?.name, "maker_23")
        XCTAssertEqual(SitePick.best(for: page, printers: MockHub.mockSitesOverview.myPrinters)?.id, "stl:49068",
                       "a G-code for someone else's printer is not what Print this takes")
    }

    /// Ids arrive as numbers from MakerWorld. MUTATION: make `SiteCard.id` a plain `String` with no `@LenientString`.
    func testNumericIdsDecode() throws {
        let json = #"{"items":[{"site":"makerworld","id":148368,"title":"Dragon","designer":{"id":9000000015,"name":"maker_59"}}],"cursor":40}"#
        let page = try HubCoding.decode(SiteCardPage.self, from: Data(json.utf8))
        XCTAssertEqual(page.items.first?.id, "148368")
        XCTAssertEqual(page.items.first?.designer?.id, "9000000015")
        XCTAssertEqual(page.cursor, "40")
    }
}

// MARK: - Filters

final class SiteFilterStateTests: XCTestCase {
    private let schema = MockHub.mockHome(site: "makerworld").filters
    private let printablesSchema = MockHub.mockHome(site: "printables").filters

    /// Ranges: open ends are OMITTED, inner stops are sent in the hub's units. MUTATION: always emit `time_min`.
    func testRangesSendOnlyTheirClosedEnds() {
        var s = SiteFilterState()
        s.ranges["time"] = .init(lower: 1, upper: 5)                       // 5 min .. 2 h
        s.ranges["weight"] = .init(lower: 0, upper: 3)                     // open .. 50 g
        let p = s.params(schema: schema)
        XCTAssertEqual(p["time_min"], "5")
        XCTAssertEqual(p["time_max"], "120")
        XCTAssertNil(p["weight_min"], "the bottom stop is the open end and is not sent")
        XCTAssertEqual(p["weight_max"], "50")
        s.ranges["time"] = .init(lower: 0, upper: SiteRangeStops.minutes.count - 1)
        XCTAssertNil(s.params(schema: schema)["time_min"])
        XCTAssertNil(s.params(schema: schema)["time_max"], "infinity is not a number to send")
    }

    func testChoicesBecomeTheHubsParameters() {
        var s = SiteFilterState()
        s.multi["nozzle"] = ["0.6", "0.4"]
        s.multi["printers"] = ["a1"]
        s.multi["licence"] = ["BY", "CC0"]
        s.single["colour"] = "single"
        let p = s.params(schema: schema)
        XCTAssertEqual(p["nozzle"], "0.4,0.6")
        XCTAssertEqual(p["printers"], "a1")
        XCTAssertEqual(p["licence"], "BY,CC0")
        XCTAssertEqual(p["colour"], "single")
        XCTAssertEqual(s.count(schema: schema), 4)
    }

    /// A filter the site's schema does not have is NEVER sent, even if a choice for it survives a site switch.
    /// MUTATION: build `params` from `multi`/`single` instead of walking the schema.
    func testAFilterAbsentFromTheSchemaIsNeverSent() {
        var s = SiteFilterState()
        s.multi["nozzle"] = ["0.4"]                   // MakerWorld has it; Printables (in this stand-in) does not
        s.ranges["time"] = .init(lower: 2, upper: 4)
        s.single["my_filament"] = "both"               // Printables has it; MakerWorld (signed out) does not
        let pr = s.params(schema: printablesSchema)
        XCTAssertNil(pr["nozzle"]); XCTAssertNil(pr["time_min"]); XCTAssertNil(pr["time_max"])
        XCTAssertEqual(pr["my_filament"], "both")
        XCTAssertNil(s.params(schema: schema)["my_filament"])
        XCTAssertEqual(s.count(schema: printablesSchema), 1)
    }

    func testTheQuickChipsAreTheSameFilters() {
        var s = SiteFilterState()
        let mine = MockHub.mockSitesOverview.myPrinters
        s.toggleOnMyPrinters(schema, mine: mine)
        XCTAssertEqual(s.params(schema: schema)["printers"], "a1,sv08-max,u1")
        XCTAssertTrue(s.onMyPrinters(schema, mine: mine))
        s.toggleOnMyPrinters(schema, mine: mine)
        XCTAssertNil(s.params(schema: schema)["printers"])
        // Printables has no printer filter (contract change): "On my printers" does nothing there...
        s.toggleOnMyPrinters(printablesSchema, mine: mine)
        XCTAssertNil(s.params(schema: printablesSchema)["printers"])
        // ...and "Has a ready-made print file" is `ready_file=1`. MUTATION: send the toggle's option id instead of 1.
        s.toggleReadyFile(printablesSchema)
        XCTAssertEqual(s.params(schema: printablesSchema)["ready_file"], "1")
        XCTAssertNil(s.params(schema: schema)["ready_file"], "MakerWorld has no such filter")
        s.toggleReadyFile(printablesSchema)
        XCTAssertNil(s.params(schema: printablesSchema)["ready_file"])
        s.toggleMyFilament(printablesSchema)
        XCTAssertEqual(s.params(schema: printablesSchema)["my_filament"], "both")
        var mw = SiteFilterState()
        mw.toggleMyFilament(schema)
        XCTAssertTrue(mw.isEmpty, "MakerWorld (signed out) has no filament filter, so the quick chip does nothing")
    }
}

// MARK: - The home: pagination, prefetch, chips, offline

@MainActor
final class SiteHomeModelTests: XCTestCase {
    private func make(_ site: ModelSite = .printables, hub: MockHub = MockHub(ticking: false)) -> (SiteHomeModel, MockHub, SitePageCache) {
        let cache = SitePageCache(directory: FileManager.default.temporaryDirectory.appendingPathComponent("pp-site-cache-\(UUID().uuidString)"))
        let session = SiteSession(hubProvider: { hub }, fetcher: MockSiteSessionFetcher(), defaults: UserDefaults(suiteName: UUID().uuidString)!)
        return (SiteHomeModel(site: site, session: session, cache: cache), hub, cache)
    }

    /// A browser pushed under the site home hands the model to Make and does NOT also close itself: Make closes the whole
    /// site stack and opens the model page, and the browser's own late close used to shut that page (sweep). Anywhere
    /// else (Make's own search results) nothing else closes it, so it still does.
    /// MUTATION: drop `handoffClosesTheSiteScreens: true` from `SiteNavContext.underSiteHome` -> red.
    func testABrowserUnderTheSiteHomeLeavesClosingToMake() {
        let hub = MockHub(ticking: false)
        let session = SiteSession(hubProvider: { hub }, fetcher: MockSiteSessionFetcher(), defaults: UserDefaults(suiteName: UUID().uuidString)!)
        let home = SiteNavContext.underSiteHome(session: session, overview: { nil }, hubProvider: { hub }, onSendToMake: { _ in })
        XCTAssertFalse(home.browserClosesItselfAfterHandoff)
        let plain = SiteNavContext(session: session, overview: { nil }, hubProvider: { hub }, onSendToMake: { _ in })
        XCTAssertTrue(plain.browserClosesItselfAfterHandoff)
    }

    /// "Browse online models" reopens on the site he last switched to. MUTATION: drop `ModelSite.remember(s)` from
    /// `switchSite` -- red.
    func testTogglingTheSiteIsRememberedForNextTime() async {
        let before = UserDefaults.standard.string(forKey: ModelSite.lastUsedKey)
        defer { if let b = before { UserDefaults.standard.set(b, forKey: ModelSite.lastUsedKey) }
                else { UserDefaults.standard.removeObject(forKey: ModelSite.lastUsedKey) } }
        ModelSite.remember(.makerworld)
        let (m, _, _) = make(.makerworld)
        await m.switchSite(.printables)
        XCTAssertEqual(ModelSite.lastUsed(), .printables)
    }

    /// MUTATION: in `loadMore`, replace `items + page.items` with `page.items`, or stop sending the cursor.
    func testPagesFollowTheCursorAndAppend() async {
        let (m, hub, _) = make()
        await m.reload()
        XCTAssertEqual(m.phase, .loaded)
        XCTAssertEqual(m.items.count, MockHub.mockPageSize)
        XCTAssertEqual(m.cursor, "12")
        await m.loadMore()
        XCTAssertEqual(m.items.count, 24)
        XCTAssertEqual(m.cursor, "24")
        let cursors = await hub.siteModelsCalls.map { $0.query.cursor }
        XCTAssertEqual(cursors, [nil, "12"])
        await m.loadMore(); await m.loadMore()
        XCTAssertEqual(m.items.count, 40)
        XCTAssertNil(m.cursor, "the last page ends the list")
        await m.loadMore()
        let calls = await hub.siteModelsCalls.count
        XCTAssertEqual(calls, 4, "no request after the end")
        XCTAssertEqual(Set(m.items.map(\.id)).count, m.items.count)
    }

    /// MUTATION: change `prefetchDistance` to 0, or drop the `busy` guard.
    func testTheNextPageIsAskedForSixCardsFromTheEnd() {
        XCTAssertFalse(SiteHomeModel.shouldLoadMore(appearedIndex: 5, count: 12, cursor: "12", busy: false))
        XCTAssertTrue(SiteHomeModel.shouldLoadMore(appearedIndex: 6, count: 12, cursor: "12", busy: false))
        XCTAssertFalse(SiteHomeModel.shouldLoadMore(appearedIndex: 11, count: 12, cursor: "12", busy: true))
        XCTAssertFalse(SiteHomeModel.shouldLoadMore(appearedIndex: 11, count: 12, cursor: nil, busy: false))
    }

    func testFiltersSearchAndSortReachTheQuery() async {
        let (m, hub, _) = make(.makerworld)
        await m.reload()
        var f = SiteFilterState()
        f.ranges["time"] = .init(lower: 0, upper: 4)
        f.multi["printers"] = ["sv08-max"]
        await m.apply(filters: f)
        await m.select(sort: "likeCount")
        m.searchText = "katana"
        await m.submitSearch()
        let last = await hub.siteModelsCalls.last?.query
        XCTAssertEqual(last?.q, "katana")
        XCTAssertEqual(last?.sort, "likeCount")
        XCTAssertEqual(last?.filters["time_max"], "60")
        XCTAssertEqual(last?.filters["printers"], "sv08-max")
        XCTAssertNil(last?.chip, "a search is not limited to a chip")
        XCTAssertFalse(m.notes.isEmpty, "the hub's note about MakerWorld having no SV08 Max profiles is shown")
        XCTAssertTrue(m.sorts.contains { $0.title == "Relevance" }, "searching adds Relevance")
    }

    /// MUTATION: drop the laser filter in `chips`.
    func testLaserAndCutIsNeverOffered() async {
        let (m, _, _) = make(.makerworld)
        await m.reload()
        XCTAssertTrue(MockHub.mockHome(site: "makerworld").chips.contains { $0.title == "Laser & Cut" }, "the fixture does carry it")
        XCTAssertFalse(m.chips.contains { $0.title.lowercased().contains("laser") })
        XCTAssertFalse(m.chips.isEmpty)
    }

    /// The hub cannot be reached: the saved copies on this phone are shown, never an empty screen.
    /// MUTATION: in `fallBackToSaved`, leave `savedCopies` empty.
    func testOfflineShowsSavedCopies() async {
        let (m, hub, cache) = make()
        cache.save(MockHub.mockPage(site: "printables", id: "2138")!)
        await hub.configureSites(hubDown: true)
        await m.reload()
        guard case .offline(let p) = m.phase else { return XCTFail("expected offline, got \(m.phase)") }
        XCTAssertTrue(p.sentence.contains("Can't reach your hub"))
        XCTAssertEqual(m.savedCopies.map(\.id), ["2138"])
    }

    /// Every refusal names the website. MUTATION: drop `webURL` handling in `SiteProblem.from` for `SiteBackedOff`.
    func testARefusalIsASentenceAndAWayThrough() async {
        let (m, hub, _) = make(.makerworld)
        await hub.configureSites(backedOff: true)
        await m.reload()
        guard case .failed(let p) = m.phase else { return XCTFail("expected failed") }
        XCTAssertTrue(p.sentence.contains("slow down"))
        XCTAssertEqual(p.webURL.host, "makerworld.com")
    }

    /// Thingiverse with no app key on the hub: every call is a 503 with the website as `fallback_url`. The screen shows the
    /// sentence and opens THAT page, never asks for a key. MUTATION: drop `webURL` handling for `SiteBackedOff`, or let
    /// `siteGate` hand back makerworld's address for every site.
    func testThingiverseWithoutAKeyFallsBackToItsWebsite() async {
        let (m, hub, _) = make(.thingiverse)
        await hub.configureSites(backedOff: true)
        await m.reload()
        guard case .failed(let p) = m.phase else { return XCTFail("expected failed") }
        XCTAssertTrue(p.sentence.hasPrefix("Thingiverse"), p.sentence)
        XCTAssertEqual(p.webURL.host, "www.thingiverse.com")
        XCTAssertFalse(p.needsSignIn, "no key and no sign-in is ever asked of the customer")
        XCTAssertEqual(SiteProblem.from(SiteBackedOff(error: "x", fix: "", fallbackUrl: nil), site: .thingiverse).webURL,
                       URL(string: "https://www.thingiverse.com/"), "with no address given, the site's home")
        // The wire: a 503 carrying fallback_url becomes SiteBackedOff with that address.
        do {
            _ = try SitesWire.result(status: 503, data: Data(#"{"error":"Thingiverse is not set up on this hub.","fallback_url":"https://www.thingiverse.com/"}"#.utf8))
            XCTFail("a 503 must throw")
        } catch let b as SiteBackedOff {
            XCTAssertEqual(b.fallbackUrl, "https://www.thingiverse.com/")
        } catch { XCTFail("wrong error \(error)") }
    }

    /// His lists are not offered on a site that has none. MUTATION: drop `site.hasAccountLists &&` from `showsMine`.
    func testThingiverseHasNoMineEntryPoint() async {
        // A session that "worked" is what turns Mine on for the other sites; for Thingiverse it must still not.
        let defaults = UserDefaults(suiteName: UUID().uuidString)!
        for site in ModelSite.allCases { defaults.set(true, forKey: "siteSessionWorked.\(site.rawValue)") }
        let hub = MockHub(ticking: false)
        let session = SiteSession(hubProvider: { hub }, fetcher: MockSiteSessionFetcher(), defaults: defaults)
        let cache = SitePageCache(directory: FileManager.default.temporaryDirectory.appendingPathComponent("pp-site-cache-\(UUID().uuidString)"))
        let tv = SiteHomeModel(site: .thingiverse, session: session, cache: cache)
        let pr = SiteHomeModel(site: .printables, session: session, cache: cache)
        XCTAssertFalse(tv.showsMine)
        XCTAssertTrue(pr.showsMine, "control: the same session shows Mine on a site that has lists")
        XCTAssertFalse(ModelSite.thingiverse.hasAccountLists)
    }

    /// MyMiniFactory's 403 on add carries the model's page: the sentence and that page, not a dead end. MUTATION: send the home page
    /// instead of `fallbackUrl`, or let the 403 body fall through to a bare HubError.
    func testMyMiniFactoryAddIsAWayToItsPage() async throws {
        do {
            _ = try SitesWire.result(status: 403, data: Data(#"{"error":"Sign in to download.","kind":"sign_in","fix":"Tap Download.","fallback_url":"https://www.myminifactory.com/object/3d-print-x-9"}"#.utf8))
            XCTFail("403 must throw")
        } catch let b as SiteBackedOff {
            XCTAssertEqual(SiteProblem.from(b, site: .myminifactory).webURL.absoluteString, "https://www.myminifactory.com/object/3d-print-x-9")
        }
        let (m, hub, _) = make(.myminifactory)
        _ = m
        do { _ = try await hub.siteAdd(site: "myminifactory", id: "586928", request: SiteAddRequest()); XCTFail("must refuse") }
        catch let b as SiteBackedOff { XCTAssertTrue(b.fallbackUrl?.contains("/object/") == true) }
    }

    /// The feeds are the hub's three, the filter is Featured only. MUTATION: remove the `.thingiverse` branch of `SiteStaticHome`.
    func testThingiverseStaticHomeHasItsFeedsAndOnlyAFeaturedFilter() {
        let h = SiteStaticHome.home(.thingiverse)
        XCTAssertEqual(h.chips.map(\.id), ["popular", "newest", "featured"])
        XCTAssertEqual(h.filters.map(\.id), ["tag"])
        XCTAssertEqual(h.filters.first?.options?.map(\.id), ["featured"])
    }
}

// MARK: - Print this

@MainActor
final class SitePrintThisTests: XCTestCase {
    private let printers = MockHub.mockSitesOverview.myPrinters

    /// MUTATION: return `profiles.first` from `bestProfile`.
    func testTheBestProfileFitsHisPrinterAndFilament() {
        let dragon = MockHub.mockPage(site: "makerworld", id: MockHub.mwDragonId)!
        XCTAssertEqual(dragon.profiles?.first?.id, "381359", "the fixture's first profile is a P1S one")
        XCTAssertEqual(SitePick.bestProfile(dragon.profiles ?? [])?.id, "6138935", "the A1 profile is his")
        XCTAssertEqual(SitePick.badge(for: dragon.profiles![1], printers: printers, filaments: []), "Fits your Bambu A1")
        let none = [SiteProfile(id: "a", title: nil, printer: nil, nozzleMm: nil, seconds: nil, grams: nil, plates: nil, colours: nil, needsAms: nil, matches: nil),
                    SiteProfile(id: "b", title: nil, printer: nil, nozzleMm: nil, seconds: nil, grams: nil, plates: nil, colours: nil, needsAms: nil, matches: nil)]
        XCTAssertEqual(SitePick.bestProfile(none)?.id, "a", "no match: the site's default (first)")
    }

    /// MUTATION: return `files.first` from `bestFile`.
    func testTheBestFileIsAGcodeForHisPrinterElseA3MF() {
        let page = MockHub.mockPage(site: "printables", id: "2138")!
        XCTAssertEqual(SitePick.bestFile(page.files ?? [], printers: printers)?.kind, "gcode")
        XCTAssertEqual(SitePick.bestFile(page.files ?? [], printers: [SitePrinter(id: "k", name: "Creality K1")])?.kind, "3mf",
                       "someone else's G-code is never preferred")
    }

    private func pageModel(_ site: ModelSite, _ id: String, hub: MockHub, fetcher: MockSiteSessionFetcher? = nil,
                           cache: SitePageCache? = nil) -> SiteModelPageModel {
        let card = MockHub.mockCards(site: site.rawValue).first { $0.id == id }!
        let session = SiteSession(hubProvider: { hub }, fetcher: fetcher ?? MockSiteSessionFetcher(), defaults: UserDefaults(suiteName: UUID().uuidString)!)
        let cache = cache ?? SitePageCache(directory: FileManager.default.temporaryDirectory.appendingPathComponent("pp-site-cache-\(UUID().uuidString)"))
        return SiteModelPageModel(site: site, card: card, session: session, overview: MockHub.mockSitesOverview, cache: cache)
    }

    /// A model the designer does not allow commercial use of asks first, and NOTHING is downloaded before the answer.
    /// MUTATION: drop the `notForCommercialUse` check in `start(open:)`.
    func testANonCommercialModelAsksBeforeAnythingHappens() async {
        let hub = MockHub(ticking: false)
        let m = pageModel(.makerworld, MockHub.mwDragonId, hub: hub)
        await m.load()
        XCTAssertTrue(m.notForCommercialUse)
        await m.printThis()
        XCTAssertTrue(m.confirmingPersonalUse)
        var adds = await hub.siteAddCalls.count
        XCTAssertEqual(adds, 0, "nothing is added before the customer says yes")
        await m.confirmPersonalUse()
        adds = await hub.siteAddCalls.count
        XCTAssertEqual(adds, 1)
        XCTAssertNotNil(m.handoff)
    }

    /// MyMiniFactory files say `download: "site"`: the button says so, nothing is sent to the hub's add, and the page is the way
    /// on. The fit check's 422 is shown as its sentence. MUTATION: drop `needsSiteDownload` from `start`, or the `download` field.
    func testMyMiniFactoryDownloadsOnItsPageAndSaysSo() async {
        let hub = MockHub(ticking: false)
        let m = pageModel(.myminifactory, "586928", hub: hub)
        await m.load()
        XCTAssertEqual(m.page.files?.first?.download, "site")
        XCTAssertTrue(m.needsSiteDownload)
        XCTAssertEqual(m.primaryLabel, "Download on MyMiniFactory")
        XCTAssertNotNil(m.fitsNote, "the fit check's 422 is its sentence")
        XCTAssertNil(m.fits)
        await m.printThis()
        let calls = await hub.siteAddCalls
        XCTAssertEqual(calls.count, 0, "no add is attempted for a file only his own session can fetch")
        XCTAssertEqual(m.actionProblem?.webURL.host, "www.myminifactory.com")
        XCTAssertTrue(m.actionProblem?.sentence.contains("signed-in") == true)
        XCTAssertNil(m.handoff)
        let tv = pageModel(.thingiverse, "7633413", hub: hub)
        await tv.load()
        XCTAssertEqual(tv.primaryLabel, "Print this", "other sites are unchanged")
    }

    /// Thingiverse has no print profiles: the page offers its STL files and Print this adds one, by the `file:` id.
    /// MUTATION: make `SitePick.best` return nil when `profiles` is empty, or have the mock hand back profiles.
    func testAThingiversePageWithNoProfilesOffersItsStlFilesAndAddsOne() async {
        let hub = MockHub(ticking: false)
        let m = pageModel(.thingiverse, "7633413", hub: hub)
        await m.load()
        let page = m.page
        XCTAssertEqual(page.profiles?.count ?? 0, 0)
        XCTAssertEqual(page.files?.map(\.kind), ["stl", "stl"])
        XCTAssertEqual(page.designer?.id, "CreativeTools", "a Thingiverse designer id is a username")
        guard case .file(let f)? = SitePick.best(for: page, printers: printers) else { return XCTFail("expected a file choice") }
        XCTAssertTrue(f.id.hasPrefix("file:"))
        await m.printThis()
        let calls = await hub.siteAddCalls
        XCTAssertEqual(calls.first?.site, "thingiverse")
        XCTAssertEqual(calls.first?.request.fileId, f.id)
        XCTAssertNil(calls.first?.request.profileId)
        XCTAssertNotNil(m.handoff, "the file opens in Make exactly as a Printables file does")
    }

    /// One tap: add, ask what it was prepared for, hand to Make. MUTATION: skip `inspectAdapt`, or never set `handoff`.
    func testPrintThisHandsTheModelToMakeWithItsInspection() async {
        let hub = MockHub(ticking: false)
        let m = pageModel(.printables, "247558", hub: hub)               // index 0: CC0
        await m.load()
        XCTAssertFalse(m.notForCommercialUse)
        await m.printThis()
        XCTAssertFalse(m.confirmingPersonalUse, "a CC0 model asks nothing")
        let calls = await hub.siteAddCalls
        XCTAssertEqual(calls.first?.request.fileId, "247558-gcode", "the SV08 Max G-code was the best match")
        let h = try? XCTUnwrap(m.handoff)
        XCTAssertNotNil(h?.item.path)
        XCTAssertNotNil(h?.inspection, "Make opens with the hub's answer already in hand")
        let inspected = await hub.inspectCalls
        XCTAssertEqual(inspected, [h?.item.path].compactMap { $0 })
        let applied = await hub.applyCalls.count
        XCTAssertEqual(applied, 0, "Print this never prepares or slices on its own")
    }

    /// "Does it fit": asked after the page, kept for the badges. MUTATION: drop `await loadFits()` from `load`.
    func testFitsAreMeasuredAfterThePageLoads() async {
        let hub = MockHub(ticking: false)
        let m = pageModel(.makerworld, MockHub.mwDragonId, hub: hub)
        await m.load()
        XCTAssertEqual(m.fits?.printers.map(\.verdict), [.fits, .tooBig, .tooBig])
        XCTAssertEqual(m.fits?.headline, "Fits your SV08 Max")
        XCTAssertFalse(m.measuringFits)
        let p = MockHub.mockPage(site: "makerworld", id: "900001")!.profiles![1]
        XCTAssertEqual(SitePick.badge(for: p, printers: printers, filaments: []), "Fits your SV08 Max",
                       "a P1S profile the hub measured to fit his SV08 says so")
    }

    /// MakerWorld: the signed file address comes from the phone's own session and is passed to `/add`.
    func testMakerWorldPassesTheSessionsSignedAddress() async {
        let hub = MockHub(ticking: false)
        let fetcher = MockSiteSessionFetcher()
        let m = pageModel(.makerworld, "900000", hub: hub, fetcher: fetcher)     // CC0 in the fixture
        await m.load()
        await m.printThis()
        XCTAssertTrue(fetcher.calls.contains { $0.path == "/api/v1/design-service/instance/90000001/f3mf?type=download" })
        let req = await hub.siteAddCalls.first?.request
        XCTAssertEqual(req?.profileId, "90000001")
        XCTAssertEqual(req?.downloadUrl, "https://makerworld.bblmw.com/mock/model.3mf")
    }

    /// "Add to Library" adds and does NOT open Make.
    func testAddToLibraryDoesNotOpenMake() async {
        let hub = MockHub(ticking: false)
        let m = pageModel(.printables, "2138", hub: hub)
        await m.load()
        await m.addToLibrary()
        XCTAssertNotNil(m.addedToLibrary)
        XCTAssertNil(m.handoff)
        await m.openAddedInMake()
        XCTAssertNotNil(m.handoff, "the toast's Open hands it to Make")
    }

    /// NOTHING CHOSEN, NOTHING SENT (938881): the page did not load, so there is no profile, and five taps of Add to Library each POSTed
    /// an empty pick and got "That print profile is not on this model's page". Now no add is sent and the page's own problem is shown.
    /// MUTATION: drop the `choice == nil` guard in `start` -> an add call is made -> red.
    func testAddWithNoPageSendsNothingAndSaysWhy() async {
        let hub = MockHub(ticking: false)
        await hub.configureSites(hubDown: true)
        let m = pageModel(.makerworld, MockHub.mwDragonId, hub: hub)
        await m.load()
        XCTAssertFalse(m.loaded)
        XCTAssertNil(m.choice)
        await m.addToLibrary()
        await m.printThis()
        let calls = await hub.siteAddCalls
        XCTAssertEqual(calls.count, 0, "no blind add reaches the hub")
        XCTAssertNotNil(m.actionProblem)
        XCTAssertFalse(m.actionProblem?.sentence.contains("not on this model's page") == true, m.actionProblem?.sentence ?? "")
    }

    /// Offline: the copy this phone saved opens, badged. MUTATION: drop the cache fallback in `load`.
    func testAModelPageOpensOfflineFromItsSavedCopy() async {
        let hub = MockHub(ticking: false)
        let cache = SitePageCache(directory: FileManager.default.temporaryDirectory.appendingPathComponent("pp-site-cache-\(UUID().uuidString)"))
        let m = pageModel(.printables, "2138", hub: hub, cache: cache)
        await m.load()
        XCTAssertFalse(m.isSavedCopy)
        await hub.configureSites(hubDown: true)
        let again = pageModel(.printables, "2138", hub: hub, cache: cache)
        await again.load()
        XCTAssertTrue(again.isSavedCopy)
        XCTAssertEqual(again.page.files?.count, 3, "the whole saved page, not just the card")
        XCTAssertEqual(again.problem?.offline, true)
    }
}

// MARK: - The model page decodes whatever one part of it looks like

/// 938881 "Large Earth Globe for LED Lamp 001": the hub sent one profile's `photo` as `{url, by}` and the whole page failed to decode
/// ("Your hub's answer about this wasn't in a shape this app knows"), which also left Add to Library with no profile. The JSON below is the
/// live answer's shape, cut down, through the REAL client and `HubCoding`.
final class SiteModelPageDecodeTests: XCTestCase {
    private func hub(_ body: String) -> HubAPI {
        StubURLProtocol.reset()
        StubURLProtocol.handler = { _, _ in .init(200, body) }
        return HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
    }

    private let globe = #"""
    {"site":"makerworld","id":"938881","title":"Large Earth Globe for LED Lamp 001",
     "url":"https://makerworld.com/en/models/938881-large-earth-globe-for-led-lamp-001",
     "images":[{"url":"https://makerworld.bblmw.com/a.jpg","thumb":"https://makerworld.bblmw.com/a_t.jpg"}],
     "designer":{"id":"3102302334","name":"PeterMakesThings"},
     "description":[{"type":"p","text":"A 220mm globe."},{"type":"img","url":"https://makerworld.bblmw.com/b.jpg"}],
     "licence":{"code":"Standard Digital File License","commercial_ok":false},
     "stats":{"likes":2643,"downloads":5816,"prints":1267,"makes":null,"rating":null,"ratings":null,"comments":293},
     "profiles":[
       {"id":"904236","title":"PLA 2 colour with PLA support, 0.2mm layer","printer":"X1 Carbon","nozzle_mm":0.4,"seconds":52875,
        "grams":330.0,"plates":1,"colours":[{"material":"PLA","colour":"#FFFFFF"}],"needs_ams":true,
        "matches":{"printer_id":"bambu-a1","filament":false,"fits":["sv08-max"]},"downloads":3611,"prints":835},
       {"id":"2249881","title":"Full height LED Light strip compatible base","printer":"P1S","nozzle_mm":0.4,"seconds":6887,
        "grams":39.0,"plates":1,"colours":[],"needs_ams":false,"matches":{"printer_id":null,"filament":null},
        "photo":{"url":"https://makerworld.bblmw.com/p.jpg","by":"Coffee & TV"},"by":"Coffee & TV"},
       {"id":"555","title":"string photo","photo":"https://makerworld.bblmw.com/q.jpg","photo_by":"Someone"},
       {"title":"a profile with no id at all"}],
     "files":[{"id":"profile:904236","name":"globe.3mf","kind":"3mf","size":null,"needs_sign_in":true},{"name":"no id"}],
     "comments_preview":[{"id":"4320624","author":{"name":"AD3DLAB"},"text":"hello","rating":null,"is_make":false,"images":[]},
                         {"id":{"odd":true}}],
     "tags":["globe"],"category":"Decor / Household","paid":false,"stale":false,"some_new_section":{"x":[1,2]},
     "source":{"site":"makerworld","url":"https://makerworld.com/en/models/938881","id":"938881"}}
    """#

    /// MUTATION: make `photo` a plain `String?` decode again, or decode `profiles` as `[SiteProfile]` -> red.
    func testTheGlobePageDecodesWithEveryProfileItCanRead() async throws {
        let page = try await hub(globe).siteModel(site: "makerworld", id: "938881")
        XCTAssertEqual(page.title, "Large Earth Globe for LED Lamp 001")
        XCTAssertEqual(page.profiles?.map(\.id), ["904236", "2249881", "555"], "only the profile with no id is left out")
        XCTAssertEqual(page.profiles?[1].photo, "https://makerworld.bblmw.com/p.jpg")
        XCTAssertEqual(page.profiles?[1].photoBy, "Coffee & TV")
        XCTAssertEqual(page.profiles?[2].photo, "https://makerworld.bblmw.com/q.jpg")
        XCTAssertEqual(page.profiles?[2].photoBy, "Someone")
        XCTAssertEqual(page.files?.map(\.id), ["profile:904236"])
        XCTAssertEqual(page.commentsPreview?.map(\.id), ["4320624"])
        XCTAssertEqual(page.licence?.commercialOk, false)
    }

    /// The best pick on the decoded page is a profile THE HUB LISTS, so Add to Library names one it can find.
    func testTheBestPickIsAProfileOnThePage() async throws {
        let page = try await hub(globe).siteModel(site: "makerworld", id: "938881")
        guard case .profile(let p)? = SitePick.best(for: page, printers: MockHub.mockSitesOverview.myPrinters) else {
            return XCTFail("expected a profile choice")
        }
        XCTAssertTrue(["904236", "2249881", "555"].contains(p.id), p.id)
    }

    /// A section in a shape the app does not know is left out; the page still opens. MUTATION: decode `stats` strictly -> red.
    func testAnOddSectionCostsThatSectionOnly() async throws {
        let odd = globe.replacingOccurrences(of: #""stats":{"likes":2643"#, with: #""stats":{"likes":"lots""#)
        let page = try await hub(odd).siteModel(site: "makerworld", id: "938881")
        XCTAssertNil(page.stats)
        XCTAssertEqual(page.profiles?.count, 3)
    }

    /// The phone's saved copy round-trips through the same encoder and decoder (`SitePageCache`).
    func testASavedPageRoundTrips() throws {
        let page = try HubCoding.decode(SiteModelPage.self, from: Data(globe.utf8))
        let again = try HubCoding.decode(SiteModelPage.self, from: try HubCoding.makeEncoder().encode(page))
        XCTAssertEqual(again.profiles?[1].photoBy, "Coffee & TV")
        XCTAssertEqual(again, page)
    }
}

// MARK: - The phone's own session: 409, sign-in, single retry

@MainActor
final class SiteSessionTests: XCTestCase {
    private func session(_ hub: MockHub, _ fetcher: MockSiteSessionFetcher) -> SiteSession {
        SiteSession(hubProvider: { hub }, fetcher: fetcher, defaults: UserDefaults(suiteName: UUID().uuidString)!)
    }

    /// The hub says "fetch it yourself": the phone fetches in its session and the raw answer goes to `/normalise`.
    /// MUTATION: in `SiteSession.run`, rethrow the `SiteClientFetch` instead of fetching.
    func testA409IsFetchedInThePhonesSessionAndNormalised() async throws {
        let hub = MockHub(ticking: false)
        await hub.configureSites(modelViaClient: true)
        let fetcher = MockSiteSessionFetcher()
        fetcher.answers = [SiteClientAnswer(status: 200, body: Data(#"{"id":148368,"title":"raw"}"#.utf8), contentType: "application/json")]
        let s = session(hub, fetcher)
        let page = try await s.run(.makerworld, as: SiteModelPage.self, context: ["id": MockHub.mwDragonId]) {
            try await $0.siteModel(site: "makerworld", id: MockHub.mwDragonId)
        }
        XCTAssertEqual(page.title, "Sample dragon 02")
        XCTAssertEqual(fetcher.calls.map(\.path), ["/api/v1/design-service/design/148368"])
        let norm = await hub.siteNormaliseCalls
        XCTAssertEqual(norm.first?.kind, .model)
        XCTAssertEqual(norm.first.map { String(data: $0.payload, encoding: .utf8) }, #"{"id":148368,"title":"raw"}"#)
        XCTAssertEqual(s.signInCount, 0)
    }

    /// THE 409's CONTEXT GOES BACK TO /normalise. The hub pages a client-fetched listing by the `offset` it put there; dropping
    /// it normalised page 2 as page 1, the cursor repeated and the feed stopped growing.
    /// MUTATION: in `SiteSession.run`, pass `mergedContext(hub: nil, ...)`, or stop keeping `context` in `SitesWire.result`.
    func testA409sContextReachesNormaliseSoPagesMoveOn() async {
        let hub = MockHub(ticking: false)
        await hub.configureSites(listViaClient: true)
        let s = session(hub, MockSiteSessionFetcher())
        let m = SiteHomeModel(site: .makerworld, session: s,
                              cache: SitePageCache(directory: FileManager.default.temporaryDirectory.appendingPathComponent("pp-site-cache-\(UUID().uuidString)")))
        await m.reload()
        XCTAssertEqual(m.cursor, "12")
        await m.loadMore()
        await m.loadMore()
        let offsets = await hub.siteNormaliseCalls.map { ($0.context["offset"] as? NSNumber)?.intValue }
        XCTAssertEqual(offsets, [0, 12, 24], "each page is normalised at its own offset")
        XCTAssertEqual(m.items.count, 36)
        XCTAssertEqual(Set(m.items.map(\.id)).count, 36, "no page repeated")
        XCTAssertEqual(m.cursor, "36", "the cursor moves on")
        XCTAssertEqual(m.notes, ["Fetched through your own MakerWorld session."], "the hub's notes survive the round trip")
    }

    func testTheHubsContextWinsOverTheCallers() throws {
        let merged = SitesWire.mergedContext(hub: Data(#"{"offset":24,"notes":["n"]}"#.utf8), caller: ["offset": "0", "id": "7"])
        let obj = try XCTUnwrap(JSONSerialization.jsonObject(with: merged) as? [String: Any])
        XCTAssertEqual((obj["offset"] as? NSNumber)?.intValue, 24)
        XCTAssertEqual(obj["id"] as? String, "7")
        XCTAssertEqual(obj["notes"] as? [String], ["n"])
    }

    /// 403: the site's own sign-in page is shown, and the request is tried ONCE more after it closes.
    /// MUTATION: retry without asking, or retry in a loop.
    func testA403ShowsSignInThenRetriesOnce() async throws {
        let hub = MockHub(ticking: false)
        let fetcher = MockSiteSessionFetcher()
        fetcher.answers = [SiteClientAnswer(status: 403, body: Data("<html>Just a moment...</html>".utf8), contentType: "text/html"),
                           SiteClientAnswer(status: 200, body: Data(#"{"hits":[]}"#.utf8), contentType: "application/json")]
        let s = session(hub, fetcher)
        let task = Task { try await s.run(.makerworld, as: SiteCardPage.self) { try await $0.siteMine(site: "makerworld", kind: .likes, cursor: nil, collection: nil) } }
        for _ in 0..<50 where s.signIn == nil { try await Task.sleep(nanoseconds: 20_000_000) }
        XCTAssertEqual(s.signIn?.site, .makerworld, "the sign-in sheet is asked for")
        XCTAssertEqual(fetcher.calls.count, 1, "nothing is retried while the customer is on the page")
        s.signInClosed()
        let page = try await task.value
        XCTAssertFalse(page.items.isEmpty)
        XCTAssertEqual(fetcher.calls.count, 2)
        XCTAssertEqual(s.signInCount, 1)
        XCTAssertTrue(s.sessionWorks(.makerworld), "Mine is offered once the session has worked")
    }

    /// Still refused after the one sign-in: a sentence and the web page, no third try.
    func testStillRefusedAfterSignInStops() async {
        let hub = MockHub(ticking: false)
        let fetcher = MockSiteSessionFetcher()
        fetcher.answers = [SiteClientAnswer(status: 403, body: Data("no".utf8), contentType: "text/html"),
                           SiteClientAnswer(status: 401, body: Data("no".utf8), contentType: "text/html")]
        let s = session(hub, fetcher)
        let task = Task { try await s.run(.printables, as: SiteCardPage.self) { try await $0.siteMine(site: "printables", kind: .likes, cursor: nil, collection: nil) } }
        for _ in 0..<50 where s.signIn == nil { try? await Task.sleep(nanoseconds: 20_000_000) }
        s.signInClosed()
        do {
            _ = try await task.value
            XCTFail("expected a refusal")
        } catch {
            XCTAssertTrue(error is SiteNeedsPerson)
            XCTAssertEqual(SiteProblem.from(error, site: .printables).webURL, ModelSite.printables.signInURL)
        }
        XCTAssertEqual(fetcher.calls.count, 2)
        XCTAssertEqual(s.signInCount, 1)
    }

    func testAnswersThatNeedAPerson() {
        XCTAssertTrue(SiteClientAnswer(status: 403, body: Data(), contentType: "").needsPerson)
        XCTAssertTrue(SiteClientAnswer(status: 200, body: Data("<html>".utf8), contentType: "text/html").needsPerson)
        XCTAssertFalse(SiteClientAnswer(status: 200, body: Data("{}".utf8), contentType: "application/json").needsPerson)
        XCTAssertFalse(SiteClientAnswer(status: 500, body: Data("{}".utf8), contentType: "application/json").needsPerson)
    }

    /// The real fetcher refuses a hub-named origin that is neither site. MUTATION: drop the `ModelSite.owning` guard.
    func testTheWebSessionOnlyLoadsTheTwoSites() async {
        do {
            _ = try await WKSiteSessionFetcher().fetch(SiteClientFetch(site: "makerworld", origin: "https://example.com", path: "/x"))
            XCTFail("expected a refusal")
        } catch { XCTAssertEqual(error as? SiteFetchError, .notASite("https://example.com")) }
    }
}

// MARK: - Add to list / Add to queue from a site model

/// "Add to list" and "Add to queue" on a site model: into the Library through the same `/add` as Add to Library, then the
/// resulting Library item handed to the SHARED list and queue code (`ListsModel.add`, `QueueModel.add` via
/// `ListSubject.queueRequest`), exactly what a Library row in Make does.
@MainActor
final class SiteAddToListQueueTests: XCTestCase {
    private func cache() -> SitePageCache {
        SitePageCache(directory: FileManager.default.temporaryDirectory.appendingPathComponent("pp-site-cache-\(UUID().uuidString)"))
    }
    private func session(_ hub: MockHub) -> SiteSession {
        SiteSession(hubProvider: { hub }, fetcher: MockSiteSessionFetcher(), defaults: UserDefaults(suiteName: UUID().uuidString)!)
    }
    private func card(_ site: ModelSite, _ id: String) -> SiteCard { MockHub.mockCards(site: site.rawValue).first { $0.id == id }! }
    private func pageModel(_ site: ModelSite, _ id: String, hub: MockHub) -> SiteModelPageModel {
        SiteModelPageModel(site: site, card: card(site, id), session: session(hub), overview: MockHub.mockSitesOverview, cache: cache())
    }

    /// Library first, with the best match, then the Library item onto a list. MUTATION: set `listSubject` to a `.link` of the
    /// page instead of the Library item, or skip `siteAdd` for `.list`.
    func testAddToListAddsTheBestMatchToTheLibraryThenPutsThatLibraryItemOnTheList() async throws {
        let hub = MockHub(ticking: false)
        let m = pageModel(.printables, "247558", hub: hub)                     // CC0
        await m.load()
        await m.addToList()
        let calls = await hub.siteAddCalls
        XCTAssertEqual(calls.count, 1)
        XCTAssertEqual(calls.first?.request.fileId, "247558-gcode", "the same best match Print this takes")
        let subject = try XCTUnwrap(m.listSubject, "the list sheet was never handed anything")
        let lib = try await hub.library()
        XCTAssertNotNil(subject.libraryId)
        XCTAssertTrue(lib.contains { $0.id == subject.libraryId }, "the subject is the Library item the add returned")
        XCTAssertNil(m.handoff, "Add to list never opens Make")
        XCTAssertNil(m.queueSubject)
        // The shared list code takes it from here.
        let lists = ListsModel()
        lists.configure(hub: hub)
        let r = await lists.add(subject)
        XCTAssertTrue(r.succeeded, r.message)
        XCTAssertTrue(lists.defaultList?.items.contains { $0.libraryId == subject.libraryId } == true)
    }

    /// Queue: the Library item becomes a "Needs preparing" queue row. Nothing is prepared or sliced. MUTATION: set
    /// `queueSubject` from a `.link`, or route `.queue` into the Make hand-off.
    func testAddToQueueQueuesTheLibraryItemAndNeverPrepares() async throws {
        let hub = MockHub(ticking: false)
        let m = pageModel(.printables, "2138", hub: hub)
        await m.load()
        XCTAssertFalse(m.notForCommercialUse)
        await m.addToQueue()
        let subject = try XCTUnwrap(m.queueSubject)
        XCTAssertNil(m.listSubject)
        XCTAssertNil(m.handoff)
        let q = QueueModel()
        q.configure(hub: hub)
        let entry = await q.add(subject.queueRequest(queue: nil))
        XCTAssertEqual(entry?.libraryId, subject.libraryId)
        let applied = await hub.applyCalls.count
        let inspected = await hub.inspectCalls.count
        XCTAssertEqual(applied, 0, "adding to a queue never prepares or slices")
        XCTAssertEqual(inspected, 0, "nor does it ask Make's question")
    }

    /// NON-COMMERCIAL: both ask first, as Print this does, and nothing is downloaded before the answer. MUTATION: limit the
    /// licence check in `start(_:)` to `.make`.
    func testANonCommercialModelAsksBeforeListOrQueue() async {
        for destination in [SiteModelPageModel.Destination.list, .queue] {
            let hub = MockHub(ticking: false)
            let m = pageModel(.makerworld, MockHub.mwDragonId, hub: hub)
            await m.load()
            XCTAssertTrue(m.notForCommercialUse)
            await m.start(destination)
            XCTAssertTrue(m.confirmingPersonalUse, "\(destination): no question asked")
            var adds = await hub.siteAddCalls.count
            XCTAssertEqual(adds, 0, "\(destination): added before the customer said yes")
            XCTAssertNil(m.listSubject); XCTAssertNil(m.queueSubject)
            await m.confirmPersonalUse()
            adds = await hub.siteAddCalls.count
            XCTAssertEqual(adds, 1)
            XCTAssertNotNil(destination == .list ? m.listSubject : m.queueSubject, "\(destination): Continue did not finish it")
            XCTAssertNil(m.handoff, "\(destination): Continue finished a different action (Print this)")
        }
    }

    /// FAILURE IS A SENTENCE AND A WAY THROUGH: the site's page. No sheet opens on nothing. MUTATION: drop the `catch` that sets
    /// `actionProblem`, or set the subject before `siteAdd` returns.
    func testAFailedAddSaysWhyAndOffersTheSitesPage() async {
        let hub = MockHub(ticking: false)
        let m = pageModel(.printables, "247558", hub: hub)
        await m.load()
        await hub.configureSites(backedOff: true)
        await m.addToList()
        XCTAssertNil(m.listSubject)
        let p = m.actionProblem
        XCTAssertNotNil(p)
        XCTAssertFalse(p?.sentence.isEmpty ?? true)
        XCTAssertEqual(p?.webURL.host, "www.printables.com")
    }

    /// A long press on a CARD runs the same road through the same page model. MUTATION: skip `load()` in `SiteCardActions.run`
    /// (the card has no files, so the best match is lost), or skip `start`.
    func testACardsMenuReadsThePageThenAddsTheBestMatchAndHandsOverTheLibraryItem() async throws {
        let hub = MockHub(ticking: false)
        let actions = SiteCardActions()
        await actions.run(card(.printables, "247558"), .queue, session: session(hub), overview: MockHub.mockSitesOverview, cache: cache())
        let calls = await hub.siteAddCalls
        XCTAssertEqual(calls.first?.request.fileId, "247558-gcode", "the card's action took the page's best match")
        XCTAssertNotNil(try XCTUnwrap(actions.current?.queueSubject).libraryId)
        XCTAssertNil(actions.busySentence)
    }

    /// A card whose page will not load says so with the site's page, and adds nothing. MUTATION: drop the `!m.loaded` guard.
    func testACardWhosePageWillNotLoadAddsNothing() async {
        let hub = MockHub(ticking: false)
        await hub.configureSites(hubDown: true)
        let actions = SiteCardActions()
        await actions.run(card(.printables, "2138"), .list, session: session(hub), overview: MockHub.mockSitesOverview, cache: cache())
        let adds = await hub.siteAddCalls.count
        XCTAssertEqual(adds, 0)
        XCTAssertNil(actions.current?.listSubject)
        XCTAssertNotNil(actions.current?.actionProblem?.sentence)
    }
}

// MARK: - "How many fit" on a model that is not in the Library (measure)

/// The page asks the hub to MEASURE a file of the model (`siteMeasure`), after the page is up, and the existing fit summary then
/// counts copies of the returned path. Quiet by contract: no sign-in sheet, no error, nothing added to the Library.
@MainActor
final class SiteMeasureTests: XCTestCase {
    private func pageModel(_ site: ModelSite, _ id: String, hub: MockHub, fetcher: MockSiteSessionFetcher? = nil) -> (SiteModelPageModel, SiteSession) {
        let fetcher = fetcher ?? MockSiteSessionFetcher()
        let card = MockHub.mockCards(site: site.rawValue).first { $0.id == id }!
        let session = SiteSession(hubProvider: { hub }, fetcher: fetcher, defaults: UserDefaults(suiteName: UUID().uuidString)!)
        let cache = SitePageCache(directory: FileManager.default.temporaryDirectory.appendingPathComponent("pp-site-cache-\(UUID().uuidString)"))
        return (SiteModelPageModel(site: site, card: card, session: session, overview: MockHub.mockSitesOverview, cache: cache), session)
    }

    /// Runs `body`, but if it is still waiting after `seconds` (a sign-in sheet that nobody will ever close) fails and lets it go,
    /// so the broken behaviour is a RED test and not a hung run.
    private func within(_ seconds: Double, _ session: SiteSession, _ body: @escaping @MainActor () async -> Void) async {
        var finished = false
        let t = Task { @MainActor in await body(); finished = true }
        let deadline = Date().addingTimeInterval(seconds)
        while !finished && Date() < deadline { try? await Task.sleep(for: .milliseconds(50)) }
        if !finished { XCTFail("waited on a sign-in sheet that was never asked for"); session.signInClosed() }
        await t.value
    }

    /// Printables needs nothing from the phone: one ask, the page's best file, no signed link.
    /// MUTATION: delete the `loadMeasured()` call in `SiteModelPageModel.load`.
    func testPrintablesIsMeasuredOnceAfterThePageLoads() async {
        let hub = MockHub(ticking: false)
        let (m, session) = pageModel(.printables, "247558", hub: hub)
        await m.load()
        let calls = await hub.siteMeasureCalls
        XCTAssertEqual(calls.count, 1)
        XCTAssertEqual(calls.first?.request.fileId, "247558-gcode", "the page's best match, as Print this takes")
        XCTAssertNil(calls.first?.request.downloadUrl)
        XCTAssertEqual(m.measured?.path, "/mock/measured/printables-247558.3mf")
        XCTAssertEqual(session.signInCount, 0)
        let adds = await hub.siteAddCalls.count
        XCTAssertEqual(adds, 0, "measuring adds nothing to the Library")
    }

    /// MakerWorld: the hub's 409 means "fetch the signed link in your session"; the phone does that and asks AGAIN, once, with it.
    /// MUTATION: in `SiteMeasure.resolve`, return nil from the `SiteClientFetch` catch (no retry), or drop `retry.downloadUrl`.
    func testMakerWorldFetchesTheSignedLinkQuietlyAndAsksAgainOnce() async {
        let hub = MockHub(ticking: false)
        let fetcher = MockSiteSessionFetcher()
        let (m, session) = pageModel(.makerworld, MockHub.mwDragonId, hub: hub, fetcher: fetcher)
        await m.load()
        let calls = await hub.siteMeasureCalls
        XCTAssertEqual(calls.count, 2, "one ask that is told to fetch, one retry")
        XCTAssertNil(calls[0].request.downloadUrl)
        XCTAssertEqual(calls[1].request.downloadUrl, "https://makerworld.bblmw.com/mock/model.3mf")
        XCTAssertEqual(calls[1].request.profileId, calls[0].request.profileId, "the same profile, the page's choice")
        XCTAssertNotNil(calls[0].request.profileId)
        XCTAssertEqual(fetcher.calls.count, 1)
        XCTAssertTrue(fetcher.calls[0].path.contains("/f3mf"))
        XCTAssertNotNil(m.measured)
        XCTAssertEqual(session.signInCount, 0)
    }

    /// If MakerWorld wants a sign-in, the summary is simply absent: no sheet, no second ask, no problem card.
    /// MUTATION: drop `quietly: true` in `SiteMeasure.resolve` (the sign-in sheet is raised and this test goes red).
    func testMakerWorldWantingASignInShowsNothingAndNeverOpensTheSheet() async {
        let hub = MockHub(ticking: false)
        let fetcher = MockSiteSessionFetcher()
        // The phone's session answers "sign in" to the signed-link request.
        fetcher.answers = [SiteClientAnswer(status: 401, body: Data("<html>sign in</html>".utf8), contentType: "text/html")]
        let (m, session) = pageModel(.makerworld, MockHub.mwDragonId, hub: hub, fetcher: fetcher)
        await within(3, session) { await m.load() }
        XCTAssertNil(m.measured)
        XCTAssertEqual(session.signInCount, 0, "a summary nobody asked for must not pop a sign-in")
        XCTAssertNil(session.signIn)
        XCTAssertNil(m.actionProblem)
        XCTAssertTrue(m.loaded)
        let calls = await hub.siteMeasureCalls.count
        XCTAssertEqual(calls, 1, "the retry is not made without a link")
    }

    /// 422 (nothing measurable) and an older hub (404) both leave the summary off, without a word.
    /// MUTATION: make `resolve` rethrow, or set a problem, on a generic error.
    func testARefusalOrAnOldHubShowsNothing() async {
        let hub = MockHub(ticking: false)
        await hub.configureSiteMeasure(refuses: true)
        let (m, _) = pageModel(.printables, "247558", hub: hub)
        await m.load()
        XCTAssertNil(m.measured)
        XCTAssertNil(m.actionProblem)
        XCTAssertTrue(m.loaded, "the page itself is unaffected")
        let old = MockHub(ticking: false)
        let (m2, _) = pageModel(.printables, "247558", hub: old)
        await old.configureSites(unavailable: true)
        let h: HubAPI = old
        let direct = await SiteMeasure.resolve(site: .printables, id: "247558", request: SiteAddRequest(), hub: h, session: SiteSession(hubProvider: { old }))
        XCTAssertNil(direct)
        XCTAssertNil(m2.measured)
    }

    /// The customer's "Change" pick is what is measured. MUTATION: ignore `choice` in `measureRequest`.
    func testTheChosenProfileIsTheOneMeasured() async {
        let hub = MockHub(ticking: false)
        let (m, _) = pageModel(.makerworld, MockHub.mwDragonId, hub: hub)
        await m.load()
        let other = m.choices.compactMap { c -> SiteProfile? in if case .profile(let p) = c, c != m.choice { return p } else { return nil } }.first
        m.chosen = other.map { .profile($0) }
        XCTAssertEqual(m.measureRequest.profileId, other?.id)
        XCTAssertNotNil(other)
        await m.loadMeasured()
        let calls = await hub.siteMeasureCalls
        XCTAssertEqual(calls.last?.request.profileId, other?.id)
    }

    /// The route and its 409. MUTATION: rename the path in `HTTPHubClient.siteMeasure`, or drop the 409 case.
    func testTheRouteBodyAndTheFetchInstruction() async throws {
        StubURLProtocol.reset()
        StubURLProtocol.handler = { r, _ in
            .init(200, #"{"path":"/lib/.cache/2138.3mf","name":"2138.3mf","file_id":"f1"}"#)
        }
        let h = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
        let got = try await h.siteMeasure(site: "printables", id: "2138", request: SiteAddRequest(fileId: "f1"))
        XCTAssertEqual(got.path, "/lib/.cache/2138.3mf"); XCTAssertEqual(got.fileId, "f1")
        let seen = try XCTUnwrap(StubURLProtocol.seen.first)
        XCTAssertEqual(seen.request.url?.path, "/v1/sites/printables/models/2138/measure")
        XCTAssertEqual(seen.request.httpMethod, "POST")
        XCTAssertEqual(StubURLProtocol.json(seen.body)["file_id"] as? String, "f1")

        StubURLProtocol.reset()
        StubURLProtocol.handler = { _, _ in
            .init(409, #"{"fetch_via_client":{"site":"makerworld","origin":"https://makerworld.com","method":"GET","path":"/api/v1/x"},"kind":"download","context":{"profile_id":"381359"}}"#)
        }
        do {
            _ = try await h.siteMeasure(site: "makerworld", id: "148368", request: SiteAddRequest())
            XCTFail("a 409 must throw the instruction")
        } catch let f as SiteClientFetch {
            XCTAssertEqual(f.kind, "download")
            XCTAssertEqual(SiteMeasure.profileId(of: f), "381359")
        }
    }
}

/// MAKERWORLD "MINE: COLLECTIONS" (signed in on the phone, yet the list showed nothing). The folders come from the PHONE's own MakerWorld
/// session; each shows its name, count and cover; tapping one lists its models. Each test names the MUTATION that turns it red.
@MainActor
final class SiteMineCollectionsTests: XCTestCase {
    private func model(_ fetcher: MockSiteSessionFetcher, hub: MockHub = MockHub(ticking: false)) -> SiteHomeModel {
        let session = SiteSession(hubProvider: { hub }, fetcher: fetcher, defaults: UserDefaults(suiteName: UUID().uuidString)!)
        let cache = SitePageCache(directory: FileManager.default.temporaryDirectory.appendingPathComponent("pp-site-cache-\(UUID().uuidString)"))
        let feed = SiteFeedCache(directory: FileManager.default.temporaryDirectory.appendingPathComponent("pp-feed-\(UUID().uuidString)"))
        return SiteHomeModel(site: .makerworld, session: session, cache: cache, feed: feed)
    }
    private func json(_ s: String) -> SiteClientAnswer { SiteClientAnswer(status: 200, body: Data(s.utf8), contentType: "application/json") }

    /// The hub's page carries the folders, with a name, a count and a cover. MUTATION: drop `collections` from `SiteCardPage` -> red.
    func testTheHubsPageDecodesFoldersWithNameCountAndCover() throws {
        let raw = #"{"items":[],"collections":[{"id":"11","title":"Benchy tests","count":7,"image":"https://makerworld.bblmw.com/a.jpg"},{"id":"12","title":"Secret","count":1,"private":true}]}"#
        let page = try HubCoding.decode(SiteCardPage.self, from: Data(raw.utf8))
        XCTAssertEqual(page.collections?.map(\.title), ["Benchy tests", "Secret"])
        XCTAssertEqual(page.collections?.first?.countLine, "7 models")
        XCTAssertEqual(page.collections?.last?.countLine, "1 model")
        XCTAssertEqual(page.collections?.first?.image, "https://makerworld.bblmw.com/a.jpg")
        XCTAssertEqual(page.collections?.last?.private, true)
    }

    /// Opening Collections fetches the FOLDER list in the phone's session, shows the folders, and tapping one fetches ITS models
    /// from the same session. MUTATION: ask for the liked-models list instead / never pass the folder id -> red.
    func testFoldersThenOneFoldersModelsAreFetchedInThePhonesSession() async throws {
        let fetcher = MockSiteSessionFetcher()
        fetcher.answers = [json(#"{"hits":[{"id":11,"title":"Benchy tests","designCnt":7}]}"#), json(#"{"total":0,"hits":[]}"#)]
        let m = model(fetcher)
        await m.show(mine: .collections)
        XCTAssertEqual(m.collections.map(\.title), ["Benchy tests", "Gridfinity"], "the folders, from the hub's normalised answer")
        XCTAssertTrue(m.items.isEmpty)
        XCTAssertTrue(m.minesAreFolders)
        XCTAssertTrue(m.mineAnswered, "the site answered, so an empty list would be genuinely empty")
        XCTAssertEqual(fetcher.calls.first?.path, "/api/v1/design-service/my/favorites/listlite")

        await m.open(collection: try XCTUnwrap(m.collections.first))
        XCTAssertEqual(m.openCollection?.id, "11")
        XCTAssertFalse(m.minesAreFolders)
        XCTAssertTrue(fetcher.calls.last?.path.hasPrefix("/api/v1/design-service/favorites/11/designs") == true, fetcher.calls.last?.path ?? "")
        XCTAssertFalse(m.items.isEmpty, "the folder's models")

        await m.closeCollection()
        XCTAssertNil(m.openCollection)
        XCTAssertEqual(m.collections.count, 2, "back to the folders")
    }

    /// Leaving Collections for another list or the feed forgets the open folder. MUTATION: remove the `didSet` on `mine` -> red.
    func testLeavingCollectionsForgetsTheOpenFolder() async {
        let m = model(MockSiteSessionFetcher())
        await m.show(mine: .collections)
        await m.open(collection: SiteCollection(id: "11", title: "x"))
        await m.show(mine: .likes)
        XCTAssertNil(m.openCollection)
        XCTAssertTrue(m.collections.isEmpty)
        await m.show(mine: .collections)
        await m.open(collection: SiteCollection(id: "12", title: "y"))
        await m.select(chip: "trending")                    // a chip leaves "Mine" by setting `mine = nil`
        XCTAssertNil(m.mine)
        XCTAssertNil(m.openCollection, "a folder opened before the chip must not stay open behind it")
        XCTAssertTrue(m.collections.isEmpty)
    }

    /// A signed-out session (401) still asks him to sign in; it is never reported as an empty list.
    func testASignedOutSessionStillAsksForSignIn() async throws {
        let fetcher = MockSiteSessionFetcher()
        fetcher.answers = [SiteClientAnswer(status: 401, body: Data("{}".utf8), contentType: "application/json"),
                           SiteClientAnswer(status: 401, body: Data("{}".utf8), contentType: "application/json")]
        let m = model(fetcher)
        let task = Task { await m.show(mine: .collections) }
        for _ in 0..<100 where m.session.signIn == nil { try await Task.sleep(nanoseconds: 20_000_000) }
        m.session.signInClosed()
        await task.value
        XCTAssertFalse(m.mineAnswered)
        guard case .failed(let p) = m.phase else { return XCTFail("expected the sign-in problem, got \(m.phase)") }
        XCTAssertTrue(p.needsSignIn)
    }
}
