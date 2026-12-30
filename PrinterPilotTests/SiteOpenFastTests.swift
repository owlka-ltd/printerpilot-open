import SwiftUI
import XCTest
@testable import PrinterPilot

/// OPENING "ONLINE MODELS" IS INSTANT. Each test names the MUTATION that must turn it red.
@MainActor
final class SiteOpenFastTests: XCTestCase {
    private func feedDir() -> SiteFeedCache {
        SiteFeedCache(directory: FileManager.default.temporaryDirectory.appendingPathComponent("pp-feed-\(UUID().uuidString)"))
    }
    private func make(_ site: ModelSite = .makerworld, hub: MockHub = MockHub(ticking: false), feed: SiteFeedCache) -> SiteHomeModel {
        let session = SiteSession(hubProvider: { hub }, fetcher: MockSiteSessionFetcher(), defaults: UserDefaults(suiteName: UUID().uuidString)!)
        let cache = SitePageCache(directory: FileManager.default.temporaryDirectory.appendingPathComponent("pp-site-cache-\(UUID().uuidString)"))
        return SiteHomeModel(site: site, session: session, cache: cache, feed: feed)
    }

    /// The options are there BEFORE the hub has answered anything. MUTATION: stop seeding `home` in `init`/`seed` -> red.
    func testTheChipsAreThereBeforeTheHubAnswers() {
        for site in ModelSite.standard {
            let m = make(site, feed: feedDir())
            switch site {
            case .makerworld, .printables:
                XCTAssertGreaterThanOrEqual(m.chips.count, 12, "\(site): the site's own categories, with no request made")
                XCTAssertEqual(m.chips.first?.id, "trending")
            case .thingiverse, .myminifactory:
                // These two take their categories from the hub's answer; the feeds they always offer are there at once.
                XCTAssertEqual(m.chips.map(\.id), ["popular", "newest", "featured"], "\(site): its feeds, with no request made")
            }
            XCTAssertFalse(m.sorts.isEmpty)
            XCTAssertTrue(m.items.isEmpty, "no results are invented; only kept ones are shown")
        }
    }

    /// The last visit's results are shown at once, and the hub's answer replaces them.
    /// MUTATION: drop `saveFirstPage` in `reloadItems`, or the `seed` of `items` -> red.
    func testTheLastResultsAreShownAtOnceAndReplacedByTheHubsAnswer() async {
        let feed = feedDir()
        let first = make(feed: feed)
        await first.reload()
        let seen = first.items.map(\.id)
        XCTAssertFalse(seen.isEmpty)

        let second = make(feed: feed)
        XCTAssertEqual(second.items.map(\.id), seen, "opened on the last results, before any request")
        XCTAssertEqual(second.phase, .loaded)
        XCTAssertTrue(second.showingKept)
        await second.start()
        XCTAssertFalse(second.showingKept, "the hub answered, so these are current")
    }

    /// A refresh that fails keeps the last results and says why, instead of an error screen.
    /// MUTATION: delete `keepLastResults` from the two catch blocks -> the grid is replaced by the offline problem -> red.
    func testAFailedRefreshKeepsTheLastResultsAndSaysSo() async {
        let feed = feedDir()
        let first = make(feed: feed)
        await first.reload()
        let seen = first.items.map(\.id)

        let hub = MockHub(ticking: false)
        await hub.configureSites(hubDown: true)
        let second = make(hub: hub, feed: feed)
        await second.start()
        XCTAssertEqual(second.items.map(\.id), seen)
        XCTAssertEqual(second.phase, .loaded)
        XCTAssertTrue(second.notes.first?.hasPrefix("Showing the last results.") ?? false, "\(second.notes)")
    }

    /// Only the default feed is remembered: a search must not become the next visit's first screen.
    /// MUTATION: save regardless of `isDefaultFeed` -> red.
    func testASearchIsNotRememberedAsTheDefaultFeed() async {
        let feed = feedDir()
        let m = make(feed: feed)
        await m.reload()
        m.searchText = "katana"
        await m.submitSearch()
        XCTAssertFalse(m.isDefaultFeed)
        let kept = feed.firstPage(site: .makerworld)
        XCTAssertNotNil(kept)
        XCTAssertNotEqual(kept?.items.map(\.id), m.items.map(\.id), "the kept page is the default feed, not the search")
    }

    /// With no chip chosen the first chip is the one drawn as chosen (the sites open on it).
    /// MUTATION: make `selectedChip` return `chip` only -> red.
    func testTheFirstChipIsChosenUntilAnotherIs() async {
        let m = make(feed: feedDir())
        XCTAssertEqual(m.selectedChip, "trending")
        await m.select(chip: "category:400")
        XCTAssertEqual(m.selectedChip, "category:400")
    }

    // MARK: Prefetch

    /// MUTATION: drop the throttle, or the `saveFirstPage` call -> red.
    func testPrefetchKeepsTheAPISitesFirstPagesAndAsksOncePerFiveMinutes() async {
        SiteFeedPrefetcher.reset()
        let feed = feedDir()
        let hub = MockHub(ticking: false)
        let t = Date()
        await SiteFeedPrefetcher.run(hub: hub, cache: feed, now: t)
        for site in ModelSite.prefetched {
            XCTAssertNotNil(feed.home(site: site), "\(site) options kept")
            XCTAssertNotNil(feed.firstPage(site: site), "\(site) first page kept")
        }
        for site in [ModelSite.makerworld, .printables] { XCTAssertNil(feed.home(site: site), "\(site) is asked only when the person opens it") }
        let sites = ModelSite.prefetched.count  // one first page per prefetched site
        let asked = await hub.siteModelsCalls.count
        XCTAssertEqual(asked, sites)
        await SiteFeedPrefetcher.run(hub: hub, cache: feed, now: t.addingTimeInterval(60))
        let again = await hub.siteModelsCalls.count
        XCTAssertEqual(again, sites, "no second round inside five minutes")
        await SiteFeedPrefetcher.run(hub: hub, cache: feed, now: t.addingTimeInterval(301))
        let later = await hub.siteModelsCalls.count
        XCTAssertEqual(later, 2 * sites)
        SiteFeedPrefetcher.reset()
    }

    /// A hub that is down is not an error to a prefetch. MUTATION: `try` instead of `try?` -> the test crashes/fails.
    func testPrefetchAgainstADownHubKeepsNothingAndSaysNothing() async {
        SiteFeedPrefetcher.reset()
        let feed = feedDir()
        let hub = MockHub(ticking: false)
        await hub.configureSites(hubDown: true)
        await SiteFeedPrefetcher.run(hub: hub, cache: feed)
        XCTAssertNil(feed.home(site: .thingiverse))
        XCTAssertNil(feed.firstPage(site: .thingiverse))
        SiteFeedPrefetcher.reset()
    }

    // MARK: Layout

    /// ONE ROW. The chips share a single line and run off the right edge (they scroll); the quick filters and the sort and filter
    /// buttons sit in a second compact row under it, and the first results start high on the screen.
    /// MUTATION: put the chips back in `FlowLayout` (wrapped) -> they stack in several rows and the last one is on screen -> red.
    func testTheChipsAreOneHorizontallyScrollingRow() async {
        let hub = MockHub(ticking: false)
        let m = make(.makerworld, hub: hub, feed: feedDir())
        await m.reload()
        let found = await HostedUI.identifiers(in: NavigationStack {
            SiteHomeView(model: m, hubProvider: { hub }, onSendToMake: { _ in })
        }, size: CGSize(width: 390, height: 1600))
        var chips: [String: CGRect] = [:]
        for f in found where f.identifier.hasPrefix("siteChip-") { chips[f.identifier] = f.frame }
        XCTAssertGreaterThanOrEqual(chips.count, 3, "some chips are on screen: \(chips.keys.sorted())")
        XCTAssertEqual(Set(chips.values.map { Int($0.minY.rounded()) }).count, 1, "one row: \(chips.mapValues { $0.minY })")
        let all = m.chips.map { "siteChip-\($0.id)" }
        XCTAssertLessThan(chips.count, all.count, "the rest are off to the right, reached by scrolling")
        XCTAssertFalse(HostedUI.ids(found).contains("siteChip-\(m.chips.last!.id)"), "the last chip is not on screen without scrolling")
        let rowBottom = chips.values.map(\.maxY).max()!
        let quick = found.last { $0.identifier == "siteQuickPrinters" }?.frame
        XCTAssertNotNil(quick, "On my printers is in the row under the chips")
        XCTAssertGreaterThan(quick!.minY, rowBottom - 1)
        XCTAssertLessThan(quick!.minY - rowBottom, 24, "a compact second row")
        var cardTops: [String: CGFloat] = [:]
        for f in found where f.identifier.hasPrefix("siteCard-") { cardTops[f.identifier] = f.frame.minY }
        let firstCard = cardTops.values.min()
        XCTAssertNotNil(firstCard)
        XCTAssertLessThan(firstCard!, 360, "results start near the top of the screen (they began below 480 with the wrapped grid)")
    }

    // MARK: Search prompt, scrolling chrome, Mine

    /// MUTATION: put the literal "print in place" back, or stop following the site -> red.
    func testTheSearchBoxSaysWhatItSearches() {
        XCTAssertEqual(SiteHomeView.searchPrompt(.makerworld), "Search MakerWorld")
        XCTAssertEqual(SiteHomeView.searchPrompt(.printables), "Search Printables")
    }

    /// MUTATION: make `showsBackToTop` true at the top, or never -> red. About one screen scrolled shows it.
    func testBackToTopAppearsAfterAboutOneScreenAndTheHeaderGetsMaterialWhenAnythingIsUnderIt() {
        XCTAssertFalse(SiteScrollChrome.showsBackToTop(offset: 0, viewHeight: 800))
        XCTAssertFalse(SiteScrollChrome.showsBackToTop(offset: 300, viewHeight: 800))
        XCTAssertTrue(SiteScrollChrome.showsBackToTop(offset: 760, viewHeight: 800))
        XCTAssertTrue(SiteScrollChrome.showsBackToTop(offset: 3000, viewHeight: 800))
        XCTAssertFalse(SiteScrollChrome.headerNeedsMaterial(offset: 0))
        XCTAssertTrue(SiteScrollChrome.headerNeedsMaterial(offset: 40))
    }

    /// At the top there is no pill. MUTATION: draw it unconditionally -> red.
    func testNoBackToTopPillAtTheTop() async {
        let hub = MockHub(ticking: false)
        let m = make(.makerworld, hub: hub, feed: feedDir())
        await m.reload()
        let found = await HostedUI.identifiers(in: NavigationStack {
            SiteHomeView(model: m, hubProvider: { hub }, onSendToMake: { _ in })
        }, size: CGSize(width: 390, height: 1200))
        XCTAssertFalse(HostedUI.ids(found).contains("siteBackToTop"))
        XCTAssertTrue(HostedUI.ids(found).contains("siteSearch"))
    }

    /// A signed-out Mine list is a sign-in prompt, never "Nothing here". MUTATION: show `SiteEmpty` for it -> red.
    func testASignedOutMineListAsksToSignInAndNeverSaysNothingHere() async {
        let found = await HostedUI.identifiers(in: SiteMineEmpty(site: .makerworld, kind: .collections, signedIn: false,
                                                                 webURL: ModelSite.makerworld.homeURL, signIn: {}),
                                               size: CGSize(width: 390, height: 600))
        XCTAssertTrue(HostedUI.ids(found).contains("siteMineSignIn"))
        XCTAssertEqual(SiteMineSignIn.sentence(site: .makerworld, kind: .collections), "Sign in to MakerWorld to see your collections.")
        let signed = await HostedUI.identifiers(in: SiteMineEmpty(site: .makerworld, kind: .collections, signedIn: true,
                                                                  webURL: ModelSite.makerworld.homeURL, signIn: {}),
                                                size: CGSize(width: 390, height: 600))
        XCTAssertFalse(HostedUI.ids(signed).contains("siteMineSignIn"), "signed in and empty is honestly empty")
    }

    /// The site asking for a person is the sign-in case. MUTATION: drop `needsSignIn: true` -> red.
    func testTheSiteWantingAPersonIsASignInProblem() {
        let p = SiteProblem.from(SiteNeedsPerson(site: .makerworld), site: .makerworld)
        XCTAssertTrue(p.needsSignIn)
        XCTAssertFalse(SiteProblem.from(HubError.notConfigured, site: .makerworld).needsSignIn)
    }
}
