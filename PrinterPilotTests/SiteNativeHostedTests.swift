import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// The native MakerWorld and Printables screens, hosted in a real window against the demo hub (`HostedUI`). These are what
/// The user looks at, so they are checked as laid out, not as data.
@MainActor
final class SiteNativeHostedTests: XCTestCase {
    private func session(_ hub: MockHub) -> SiteSession {
        SiteSession(hubProvider: { hub }, fetcher: MockSiteSessionFetcher(), defaults: UserDefaults(suiteName: UUID().uuidString)!)
    }

    private func cards(_ found: [HostedUI.Found]) -> [HostedUI.Found] {
        // One per card id: a probe can report more than once as the layout settles; the last frame wins.
        var byId: [String: HostedUI.Found] = [:]
        for f in found where f.identifier.hasPrefix("siteCard-") { byId[f.identifier] = f }
        return Array(byId.values)
    }

    /// TWO COLUMNS, ONE CARD PER RESULT. "collapsing" matches six Printables fixtures.
    /// MUTATION: make `SiteCardGrid` one column, or drop the `ForEach`.
    func testTheHomeGridHasTwoColumnsAndOneCardPerModel() async {
        let hub = MockHub(ticking: false)
        let m = SiteHomeModel(site: .printables, session: session(hub))
        await m.reload()
        m.searchText = "collapsing"
        await m.submitSearch()
        XCTAssertEqual(m.items.count, 6)
        let found = await HostedUI.identifiers(in: NavigationStack {
            SiteHomeView(model: m, hubProvider: { hub }, onSendToMake: { _ in })
        }, size: CGSize(width: 390, height: 2400))
        let c = cards(found)
        XCTAssertEqual(c.count, 6, "one card per result: \(c.map(\.identifier))")
        let columns = Set(c.map { Int($0.frame.minX.rounded()) })
        XCTAssertEqual(columns.count, 2, "two columns: \(columns.sorted())")
        let ids = HostedUI.ids(found)
        XCTAssertTrue(ids.contains("siteSearch"))
        XCTAssertTrue(ids.contains("siteFilters"))
        // Printables' printer filter only matched G-code for that exact printer, so it is not offered (contract change); "Has a
        // ready-made print file" takes its place. MUTATION: show "On my printers" whatever the schema says.
        XCTAssertFalse(ids.contains("siteQuickPrinters"), "On my printers is NOT offered on Printables")
        XCTAssertTrue(ids.contains("siteQuickReadyFile"))
        XCTAssertTrue(ids.contains("siteQuickFilament"), "My filament is offered on Printables")
        XCTAssertFalse(ids.filter { $0.hasPrefix("siteCardFits-") }.isEmpty, "cards the hub says fit carry the badge")
    }

    /// MakerWorld signed out has no filament filter, so its quick chip is absent; Laser & Cut is never a chip.
    func testMakerWorldHomeHidesWhatTheSiteCannotDo() async {
        let hub = MockHub(ticking: false)
        let m = SiteHomeModel(site: .makerworld, session: session(hub))
        await m.reload()
        let found = await HostedUI.identifiers(in: NavigationStack {
            SiteHomeView(model: m, hubProvider: { hub }, onSendToMake: { _ in })
        }, size: CGSize(width: 390, height: 1600))
        let ids = HostedUI.ids(found)
        XCTAssertTrue(ids.contains("siteChip-household"))
        XCTAssertFalse(ids.contains { $0.lowercased().contains("laser") })
        XCTAssertFalse(ids.contains("siteQuickFilament"))
        XCTAssertTrue(ids.contains("siteQuickPrinters"))
        XCTAssertGreaterThanOrEqual(cards(found).count, 4)
    }

    /// The sheet draws ONLY the schema's filters. MUTATION: draw a fixed list instead of `SiteFilterState.shown(schema)`.
    func testTheFilterSheetShowsOnlyTheSchemasFilters() async {
        func shown(_ site: String) async -> Set<String> {
            let found = await HostedUI.identifiers(in: SiteFilterSheet(
                site: ModelSite(rawValue: site)!, schema: MockHub.mockHome(site: site).filters,
                printers: MockHub.mockSitesOverview.myPrinters, filaments: MockHub.mockSitesOverview.myFilaments,
                initial: SiteFilterState(), confirm: { _ in }), size: CGSize(width: 390, height: 2400))
            return Set(HostedUI.ids(found).filter { $0.hasPrefix("siteFilter-") })
        }
        let pr = await shown("printables")
        XCTAssertEqual(pr, ["siteFilter-ready_file", "siteFilter-my_filament", "siteFilter-licence"])
        let mw = await shown("makerworld")
        XCTAssertEqual(mw, ["siteFilter-tag", "siteFilter-printers", "siteFilter-nozzle", "siteFilter-colour",
                            "siteFilter-time", "siteFilter-weight", "siteFilter-licence"])
    }

    private func modelView(_ site: ModelSite, _ id: String, hub: MockHub, onSendToMake: @escaping (SiteBrowserModel.Handoff) -> Void = { _ in })
        async -> (SiteModelPageModel, some View) {
        let card = MockHub.mockCards(site: site.rawValue).first { $0.id == id }!
        let cache = SitePageCache(directory: FileManager.default.temporaryDirectory.appendingPathComponent("pp-site-cache-\(UUID().uuidString)"))
        let m = SiteModelPageModel(site: site, card: card, session: session(hub), overview: MockHub.mockSitesOverview, cache: cache)
        await m.load()
        // The page now draws the shared fit summary for a model the hub measured, and that view reads the app and the hub store
        // from the environment, as it does everywhere else in the real app.
        let app = AppModel(settings: HubSettings(), arguments: ["--mockhub"], pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                           identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
        return (m, NavigationStack { SiteModelView(model: m, hubProvider: { hub }, onSendToMake: onSendToMake) }
            .environmentObject(app).environmentObject(app.store).environmentObject(app.queue).environmentObject(app.lists))
    }

    /// The amber banner for a non-commercial licence, and the quiet chip for CC0. MUTATION: invert `notForCommercialUse`.
    func testTheNonCommercialBannerShowsForNCAndNotForCC0() async {
        let hub = MockHub(ticking: false)
        let (_, nc) = await modelView(.makerworld, MockHub.mwDragonId, hub: hub)
        let ncIds = HostedUI.ids(await HostedUI.identifiers(in: nc, size: CGSize(width: 390, height: 1400)))
        XCTAssertTrue(ncIds.contains("siteNCBanner"))
        XCTAssertFalse(ncIds.contains("siteLicenceChip"))
        XCTAssertTrue(ncIds.contains("siteAttribution"))
        XCTAssertTrue(ncIds.contains("sitePrintThis"))
        // The fit badges: green for the SV08 Max, red for the two it is too long for. MUTATION: drop `fitsRow` from the page.
        XCTAssertTrue(ncIds.contains("siteFit-sv08-max-fits"))
        XCTAssertTrue(ncIds.contains("siteFit-u1-too_big"))
        XCTAssertTrue(ncIds.contains("siteFit-a1-too_big"))
        let (_, cc0) = await modelView(.printables, "247558", hub: hub)
        let ccIds = HostedUI.ids(await HostedUI.identifiers(in: cc0, size: CGSize(width: 390, height: 1400)))
        XCTAssertFalse(ccIds.contains("siteNCBanner"))
        XCTAssertTrue(ccIds.contains("siteLicenceChip"))
        XCTAssertTrue(ccIds.contains("siteAttribution"))
    }

    /// THE FIT BADGES ARE ABOVE THE FOLD on the smallest iPhone (375 x 667), on both sites: the sticky Print this bar never
    /// covers them. MUTATION: move `fitsRow` back below `licence` and `stats`, or put the gallery back to a fixed 340 pt.
    func testTheFitBadgesAreAboveTheStickyBarOnASmallPhone() async {
        let hub = MockHub(ticking: false)
        for (site, id) in [(ModelSite.makerworld, MockHub.mwDragonId), (.printables, "247558")] {
            let (_, view) = await modelView(site, id, hub: hub)
            let found = await HostedUI.identifiers(in: view, size: CGSize(width: 375, height: 667))
            func last(_ id: String) -> CGRect? { found.last { $0.identifier == id }?.frame }
            guard let fits = last("siteFits"), let bar = last("siteBottomBar") else {
                XCTFail("\(site): fits \(String(describing: last("siteFits"))) bar \(String(describing: last("siteBottomBar")))"); continue
            }
            XCTAssertLessThanOrEqual(fits.maxY, bar.minY, "\(site): the fit badges (\(fits)) are under the sticky bar (\(bar))")
        }
    }

    /// A WIDE PHOTO MUST NOT WIDEN THE PAGE. On the live hub a panoramic picture pushed the whole model page past the screen and
    /// cut the title off at the left. MUTATION: make `SiteImageView.body` the picture itself rather than an overlay on a clear
    /// tile.
    func testAWidePictureKeepsThePageOnScreen() async {
        let hub = MockHub(ticking: false)
        let wide = UIGraphicsImageRenderer(size: CGSize(width: 1200, height: 200)).image { c in
            UIColor.orange.setFill(); c.fill(CGRect(x: 0, y: 0, width: 1200, height: 200))
        }
        let page = MockHub.mockPage(site: "printables", id: "247558")!
        // The gallery (1200 px) and a picture in the description (1000 px): the second is what widened the live page.
        for img in page.images ?? [] {
            SiteImagePipeline.shared.store(wide, for: img.url, maxPixel: 1200)
            SiteImagePipeline.shared.store(wide, for: img.url, maxPixel: 1000)
        }
        let (_, view) = await modelView(.printables, "247558", hub: hub)
        let found = await HostedUI.identifiers(in: view, size: CGSize(width: 375, height: 667))
        guard let title = found.last(where: { $0.identifier == "siteModelTitle" })?.frame else { return XCTFail("no title on screen") }
        XCTAssertGreaterThanOrEqual(title.minX, 0, "the title starts off the left edge: \(title)")
        XCTAssertLessThanOrEqual(title.maxX, 375.5, "the title runs off the right edge: \(title)")
    }

    /// Print this, on screen, reaches Make's hand-off. MUTATION: drop the view's `onChange(of: model.handoff?.id)`.
    func testPrintThisReachesTheMakeHandoff() async {
        let hub = MockHub(ticking: false)
        var handed: SiteBrowserModel.Handoff?
        let (m, view) = await modelView(.printables, "247558", hub: hub, onSendToMake: { handed = $0 })
        let host = UIHostingController(rootView: view)
        let window = UIWindow(windowScene: UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first!)
        window.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        window.rootViewController = host
        window.makeKeyAndVisible()
        try? await Task.sleep(nanoseconds: 400_000_000)
        await m.printThis()
        for _ in 0..<40 where handed == nil { try? await Task.sleep(nanoseconds: 50_000_000) }
        window.isHidden = true
        XCTAssertNotNil(handed, "Make was never handed the model")
        XCTAssertNotNil(handed?.inspection)
        XCTAssertEqual(handed?.item.name, "Sample wallet 01 (print in place)")
    }

    /// THE "..." SITS IN THE STICKY BAR BESIDE ADD TO LIBRARY, on the smallest phone, without pushing Print this off it.
    /// MUTATION: drop the `Menu` from `bottomBar`.
    func testTheMoreMenuIsInTheBottomBarBesideTheTwoButtons() async {
        let hub = MockHub(ticking: false)
        let (_, view) = await modelView(.printables, "247558", hub: hub)
        let found = await HostedUI.identifiers(in: view, size: CGSize(width: 375, height: 667))
        func last(_ id: String) -> CGRect? { found.last { $0.identifier == id }?.frame }
        guard let more = last("siteModelMore"), let bar = last("siteBottomBar"), let print = last("sitePrintThis") else {
            return XCTFail("more \(String(describing: last("siteModelMore"))) bar \(String(describing: last("siteBottomBar")))")
        }
        XCTAssertTrue(bar.insetBy(dx: -1, dy: -1).contains(more), "the menu (\(more)) is not in the bar (\(bar))")
        XCTAssertLessThan(more.maxX, print.minX, "the menu is not beside the buttons")
        XCTAssertLessThanOrEqual(print.maxX, 375.5, "Print this was pushed off the screen")
    }

    /// Add to list and Add to queue, on screen, OPEN THE SHARED SHEET with the Library item. MUTATION: drop
    /// `.modifier(SiteListQueueSheets(...))` from `SiteModelView`.
    func testAddToListAndQueueOpenTheSharedSheets() async {
        for queue in [false, true] {
            let hub = MockHub(ticking: false)
            let (m, view) = await modelView(.printables, "247558", hub: hub)
            let host = UIHostingController(rootView: view)
            let window = UIWindow(windowScene: UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first!)
            window.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
            window.rootViewController = host
            window.makeKeyAndVisible()
            try? await Task.sleep(nanoseconds: 400_000_000)
            if queue { await m.addToQueue() } else { await m.addToList() }
            var presented: UIViewController?
            for _ in 0..<40 where presented == nil {
                try? await Task.sleep(nanoseconds: 50_000_000)
                presented = host.presentedViewController
            }
            window.isHidden = true
            XCTAssertNotNil(presented, queue ? "the queue sheet never opened" : "the list sheet never opened")
        }
    }
}
