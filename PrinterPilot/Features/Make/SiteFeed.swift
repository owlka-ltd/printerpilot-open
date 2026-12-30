import Foundation

/// OPENING "ONLINE MODELS" MUST NOT WAIT ON THE NETWORK. Measured on the live hub, the options (chips) appeared after a hub round trip and
/// the first results after a second one, 2 to 4 seconds on a warm hub and 2 to 11 on a cold one.
///
/// Three things make the screen draw at once, and none changes what is asked of either site:
///   1. THE OPTIONS ARE KNOWN. `SiteStaticHome` holds each site's own categories and sorts, drawn the instant the screen opens;
///      the hub's answer replaces them (the filter schema is the only part that needs the hub, and is simply absent until then).
///   2. THE LAST RESULTS ARE KEPT. `SiteFeedCache` stores the last default first page and the last hub answer for each site, so
///      the screen opens on what it showed last time and refreshes behind it.
///   3. THE FIRST PAGE IS ASKED FOR EARLY. `SiteFeedPrefetcher` asks the hub for the sites with a published API when the Make tab opens, before
///      the customer taps Online models (never MakerWorld or Printables, which are asked only when the person opens them). It asks the HUB, which paces, caches and obeys robots.txt as for any request.
///
/// THREAT MODEL: accidents (a stale list shown as if fresh, a loop hammering the hub). A kept page is only ever shown while the
/// refresh runs and is labelled as the last results if the refresh fails; the prefetcher runs at most once per site per
/// five minutes and ignores every failure, because opening the screen asks again and reports it.
enum SiteStaticHome {
    /// The two sites' own lists as the hub reported them (`GET /v1/sites/{site}/browse`). Not a contract: the hub's answer
    /// replaces this the moment it arrives, so a category the site adds or renames shows up on the first refresh.
    static func home(_ site: ModelSite) -> SiteHome {
        switch site {
        case .makerworld:
            return SiteHome(
                chips: [("trending", "Trending", "feed"), ("category:400", "Household", "category"), ("category:800", "Toys & Games", "category"),
                        ("category:700", "Tools", "category"), ("category:300", "Hobby & DIY", "category"), ("category:900", "3D Printer", "category"),
                        ("category:100", "Art", "category"), ("category:600", "Miniatures", "category"),
                        ("category:1000", "Props & Cosplays", "category"), ("category:200", "Fashion", "category"),
                        ("category:2000", "Generative 3D Model", "category"), ("category:500", "Education", "category")]
                    .map { SiteChip(id: $0.0, title: $0.1, kind: $0.2) },
                sorts: [("hotScore", "Trending"), ("boosts", "Boosts"), ("newUploads", "Newest"), ("downloadCount", "Downloads"),
                        ("likeCount", "Likes"), ("random", "Random")].map { SiteSort(id: $0.0, title: $0.1) },
                filters: [])
        case .printables:
            return SiteHome(
                chips: [("trending", "Trending", "feed"), ("newest", "Newest", "feed"), ("featured", "Featured", "feed"),
                        ("category:1", "3D Printers", "category"), ("category:13", "Art & Design", "category"),
                        ("category:76", "Costumes & Accessories", "category"), ("category:17", "Fashion", "category"),
                        ("category:21", "Gadgets", "category"), ("category:87", "Healthcare", "category"),
                        ("category:48", "Hobby & Makers", "category"), ("category:3", "Household", "category"),
                        ("category:90", "Learning", "category"), ("category:65", "Seasonal designs", "category"),
                        ("category:9", "Sports & Outdoor", "category"), ("category:101", "Tabletop Miniatures", "category"),
                        ("category:30", "Toys & Games", "category"), ("category:58", "World & Scans", "category")]
                    .map { SiteChip(id: $0.0, title: $0.1, kind: $0.2) },
                sorts: [("trending", "Trending"), ("newest", "Newest"), ("liked", "Likes"), ("downloads", "Downloads"),
                        ("makes", "Makes"), ("rating", "Top rated"), ("random", "Random")].map { SiteSort(id: $0.0, title: $0.1) },
                filters: [])
        case .thingiverse:
            // Categories come from the hub's answer; these are the feeds it always offers.
            return SiteHome(
                chips: [("popular", "Popular", "feed"), ("newest", "Newest", "feed"), ("featured", "Featured", "feed")]
                    .map { SiteChip(id: $0.0, title: $0.1, kind: $0.2) },
                sorts: [("popular", "Popular"), ("newest", "Newest"), ("makes", "Makes")].map { SiteSort(id: $0.0, title: $0.1) },
                filters: [SiteFilter(id: "tag", title: "Model tag", kind: .chips, options: [SiteFilterOption(id: "featured", title: "Featured")])])
        case .myminifactory:
            return SiteHome(
                chips: [("popular", "Popular", "feed"), ("newest", "Newest", "feed"), ("featured", "Featured", "feed")]
                    .map { SiteChip(id: $0.0, title: $0.1, kind: $0.2) },
                sorts: [("popularity", "Popular"), ("date", "Newest"), ("visits", "Most viewed")].map { SiteSort(id: $0.0, title: $0.1) },
                filters: [])
        }
    }
}

/// The last hub answers for each site, kept as JSON in Caches (the system may clear it, which costs only the head start).
final class SiteFeedCache: @unchecked Sendable {
    static let shared = SiteFeedCache(arguments: ProcessInfo.processInfo.arguments)
    private let dir: URL
    private let lock = NSLock()

    /// `--reset-ui-state` (UI tests only) empties it: a feed kept by an earlier test would otherwise be shown as "the last
    /// results" in place of the next test's own answer (or its failure and Try again).
    init(directory: URL? = nil, arguments: [String] = []) {
        dir = directory ?? FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("pp-site-feed", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        if arguments.contains("--reset-ui-state") { clear() }
    }

    private func file(_ kind: String, _ site: ModelSite) -> URL { dir.appendingPathComponent("\(kind)-\(site.rawValue).json") }

    func saveHome(_ home: SiteHome, site: ModelSite) { write(home, file("home", site)) }
    func home(site: ModelSite) -> SiteHome? {
        guard let h: SiteHome = read(file("home", site)), !h.chips.isEmpty else { return nil }
        return h
    }

    /// The first page of the DEFAULT feed (no search, chip, sort or filter). An empty page is never kept.
    func saveFirstPage(_ page: SiteCardPage, site: ModelSite) {
        guard !page.items.isEmpty else { return }
        var p = page
        p.stale = false
        write(p, file("page", site))
    }
    func firstPage(site: ModelSite) -> SiteCardPage? {
        guard let p: SiteCardPage = read(file("page", site)), !p.items.isEmpty else { return nil }
        return p
    }

    func clear() {
        lock.lock(); defer { lock.unlock() }
        for u in (try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)) ?? [] { try? FileManager.default.removeItem(at: u) }
    }

    private func write<T: Encodable>(_ value: T, _ url: URL) {
        lock.lock(); defer { lock.unlock() }
        guard let data = try? HubCoding.makeEncoder().encode(value) else { return }
        try? data.write(to: url, options: .atomic)
    }
    private func read<T: Decodable>(_ url: URL) -> T? {
        lock.lock(); defer { lock.unlock() }
        guard let data = try? Data(contentsOf: url) else { return nil }
        return try? HubCoding.decode(T.self, from: data)
    }
}

/// Asks the hub for the API sites' (`ModelSite.prefetched`) options and first page when the Make tab opens, and keeps the answers. Silent on any failure.
/// The caller passes nil for the demo hub (`MakeView`), so a demo never writes to the real memory of the last visit.
@MainActor
enum SiteFeedPrefetcher {
    static let minimumGap: TimeInterval = 300
    private static var last: [ModelSite: Date] = [:]

    /// For tests.
    static func reset() { last = [:] }

    static func run(hub: HubAPI?, cache: SiteFeedCache = .shared, now: Date = Date()) async {
        guard let hub else { return }
        for site in ModelSite.prefetched {
            if let t = last[site], now.timeIntervalSince(t) < minimumGap { continue }
            last[site] = now
            guard let home = try? await hub.siteHome(site: site.rawValue) else { continue }
            cache.saveHome(home, site: site)
            guard let page = try? await hub.siteModels(site: site.rawValue, query: SiteQuery()) else { continue }
            cache.saveFirstPage(page, site: site)
            SiteImagePipeline.shared.prefetch(page.items.compactMap(\.image), maxPixel: SiteImagePipeline.cardPixels)
        }
    }
}
