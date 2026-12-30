import Foundation
import SwiftUI

// THE NATIVE MAKERWORLD AND PRINTABLES SCREENS: the parts that decide things, kept out of the views so they can be tested. The hub
// fetches; these decide what to ask it for and what to show.

// MARK: - Filters

/// The stops a range slider moves between, the site's own (MakerWorld's Print Time and Total Weight sliders). The last stop is
/// "no limit". A range at its ends sends nothing: an open end is OMITTED, never sent as a number (contract).
enum SiteRangeStops {
    static let minutes: [Int?] = [1, 5, 15, 30, 60, 120, 300, 600, 1440, 2880, 4320, nil]
    static let grams: [Int?] = [1, 10, 25, 50, 75, 100, 250, 500, 750, 1000, 2000, nil]

    static func stops(for filter: SiteFilter) -> [Int?] {
        switch (filter.unit ?? "").lowercased() {
        case "g", "gram", "grams": return grams
        default: return minutes
        }
    }

    static func label(_ value: Int?, unit: String?) -> String {
        guard let v = value else { return "\u{221E}" }
        if (unit ?? "").lowercased().hasPrefix("g") { return v >= 1000 ? "\(v / 1000)kg" : "\(v)g" }
        if v >= 1440 { return "\(v / 1440)d" }
        if v >= 60 { return "\(v / 60)h" }
        return "\(v) min"
    }
}

/// What the customer chose in the filter sheet. Keyed by the schema's filter ids, so a choice for a filter the site does not
/// have can never be sent: `params(schema:)` walks the SCHEMA, not this.
struct SiteFilterState: Equatable {
    /// Multi-choice filters (`chips`, `printers`): filter id -> chosen option ids (printer ids for `printers`).
    var multi: [String: Set<String>] = [:]
    /// Single-choice filters (`single`, `filament`): filter id -> the one chosen option.
    var single: [String: String] = [:]
    /// Range filters: filter id -> (lower stop index, upper stop index).
    var ranges: [String: SiteRange] = [:]

    struct SiteRange: Equatable { var lower: Int; var upper: Int }

    var isEmpty: Bool { multi.values.allSatisfy(\.isEmpty) && single.isEmpty && ranges.isEmpty }

    /// The query parameters for the hub, in its names. ONLY filters present in `schema` are read.
    func params(schema: [SiteFilter]) -> [String: String] {
        var out: [String: String] = [:]
        for f in schema {
            switch f.kind {
            case .chips, .printers:
                if let chosen = multi[f.id], !chosen.isEmpty { out[f.id] = chosen.sorted().joined(separator: ",") }
            case .single, .filament:
                if let v = single[f.id], !v.isEmpty { out[f.id] = v }
            case .toggle:
                if single[f.id] != nil { out[f.id] = "1" }
            case .range:
                guard let r = ranges[f.id] else { continue }
                let stops = SiteRangeStops.stops(for: f)
                if r.lower > 0, r.lower < stops.count, let v = stops[r.lower] { out["\(f.id)_min"] = String(v) }
                if r.upper < stops.count - 1, r.upper >= 0, let v = stops[r.upper] { out["\(f.id)_max"] = String(v) }
            case .unknown:
                continue
            }
        }
        return out
    }

    /// How many filters are in force, for the badge on the Filters button. A range at both ends counts as none.
    func count(schema: [SiteFilter]) -> Int {
        var n = 0
        for f in schema {
            switch f.kind {
            case .chips, .printers: if !(multi[f.id] ?? []).isEmpty { n += 1 }
            case .single, .filament, .toggle: if single[f.id] != nil { n += 1 }
            case .range:
                if let r = ranges[f.id], r.lower > 0 || r.upper < SiteRangeStops.stops(for: f).count - 1 { n += 1 }
            case .unknown: break
            }
        }
        return n
    }

    /// The schema's filters that the sheet draws: every known kind, nothing else. A filter the site cannot do is not in the
    /// schema, so it is not drawn; an unknown kind from a newer hub is skipped rather than drawn wrong.
    static func shown(_ schema: [SiteFilter]) -> [SiteFilter] { schema.filter { $0.kind != .unknown } }

    // The two quick chips above the grid. Each is the SAME filter as in the sheet, toggled in one tap.

    static func printersFilter(_ schema: [SiteFilter]) -> SiteFilter? { schema.first { $0.kind == .printers } }
    static func filamentFilter(_ schema: [SiteFilter]) -> SiteFilter? { schema.first { $0.kind == .filament } }

    func onMyPrinters(_ schema: [SiteFilter], mine: [SitePrinter]) -> Bool {
        guard let f = Self.printersFilter(schema), !mine.isEmpty else { return false }
        return Set(mine.map(\.id)).isSubset(of: multi[f.id] ?? [])
    }

    mutating func toggleOnMyPrinters(_ schema: [SiteFilter], mine: [SitePrinter]) {
        guard let f = Self.printersFilter(schema) else { return }
        if onMyPrinters(schema, mine: mine) { multi[f.id] = [] } else { multi[f.id] = Set(mine.map(\.id)) }
    }

    /// Printables' "Has a ready-made print file" (`ready_file`): a toggle, shown as a quick chip when the schema has it.
    static func readyFileFilter(_ schema: [SiteFilter]) -> SiteFilter? { schema.first { $0.kind == .toggle && $0.id == "ready_file" } }

    func hasReadyFile(_ schema: [SiteFilter]) -> Bool { Self.readyFileFilter(schema).map { single[$0.id] != nil } ?? false }

    mutating func toggleReadyFile(_ schema: [SiteFilter]) {
        guard let f = Self.readyFileFilter(schema) else { return }
        single[f.id] = single[f.id] == nil ? "1" : nil
    }

    func usesMyFilament(_ schema: [SiteFilter]) -> Bool {
        guard let f = Self.filamentFilter(schema) else { return false }
        return single[f.id] != nil
    }

    mutating func toggleMyFilament(_ schema: [SiteFilter]) {
        guard let f = Self.filamentFilter(schema) else { return }
        if single[f.id] != nil { single[f.id] = nil } else {
            // "Both" when the site offers it, as that is what "my filament" means; else the first option it has.
            single[f.id] = f.options?.first { $0.id == "both" }?.id ?? f.options?.first?.id ?? "both"
        }
    }
}

// MARK: - Which profile or file "Print this" takes

/// What "Print this" will add: a MakerWorld print profile or a Printables file.
enum SitePrintChoice: Equatable {
    case profile(SiteProfile)
    case file(SiteFile)

    var id: String {
        switch self {
        case .profile(let p): return p.id
        case .file(let f): return f.id
        }
    }

    var title: String {
        switch self {
        case .profile(let p): return p.title ?? p.printer ?? "Print profile"
        case .file(let f): return f.name
        }
    }
}

enum SitePick {
    /// The profile to print: one made for HIS printer that uses filament he has loaded, then one for his printer, then one with
    /// his filament, then the first (MakerWorld lists its default first). Nil only when there are none.
    static func bestProfile(_ profiles: [SiteProfile]) -> SiteProfile? {
        func score(_ p: SiteProfile) -> Int {
            (p.matches?.printerId != nil ? 2 : 0) + (p.matches?.filament == true ? 1 : 0)
        }
        guard let top = profiles.map(score).max() else { return nil }
        return profiles.first { score($0) == top }
    }

    /// The file to print from Printables: a G-code sliced for one of HIS printers, then a 3MF (it keeps settings), then an STL,
    /// then a STEP, then the first. A G-code for someone else's printer is never preferred over a model file.
    static func bestFile(_ files: [SiteFile], printers: [SitePrinter]) -> SiteFile? {
        func isMine(_ f: SiteFile) -> Bool {
            guard f.kind == "gcode", let p = f.printer?.lowercased() else { return false }
            return printers.contains { mine in
                let n = mine.name.lowercased()
                return p == n || p.contains(n) || n.contains(p)
            }
        }
        if let g = files.first(where: isMine) { return g }
        for kind in ["3mf", "stl", "step"] { if let f = files.first(where: { $0.kind == kind }) { return f } }
        return files.first { $0.kind != "gcode" } ?? files.first
    }

    /// A profile made for HIS printer first; then a file; then any profile. NOT "any profile first": on Printables the hub
    /// lists the designer's G-codes as profiles (live hub: "BonkersBenchy_PLA_8m.bgcode" for a Prusa MK4S), and Print this
    /// taking someone else's G-code over the model file would hand Make a file it cannot use on his printers.
    static func best(for page: SiteModelPage, printers: [SitePrinter]) -> SitePrintChoice? {
        let profiles = page.profiles ?? []
        if let p = profiles.first(where: { $0.matches?.printerId != nil }) { return .profile(bestProfile(profiles) ?? p) }
        if let f = bestFile(page.files ?? [], printers: printers) { return .file(f) }
        if let p = bestProfile(profiles) { return .profile(p) }
        return nil
    }

    /// The badge on a profile: "Fits your Bambu A1" / "Uses your PLA". Nil when neither is true.
    static func badge(for profile: SiteProfile, printers: [SitePrinter], filaments: [SiteFilament]) -> String? {
        if let id = profile.matches?.printerId, let p = printers.first(where: { $0.id == id }) { return "Fits your \(p.name)" }
        // Measured by the hub to fit one of his printers, though it was made for another.
        if let id = profile.matches?.fits?.first(where: { f in printers.contains { $0.id == f } }),
           let p = printers.first(where: { $0.id == id }) { return "Fits your \(p.name)" }
        if profile.matches?.filament == true {
            let mat = profile.colours?.compactMap(\.material).first ?? filaments.compactMap(\.material).first ?? "filament"
            return "Uses your \(mat)"
        }
        return nil
    }

    /// True when the customer must say yes before printing: the designer does not allow commercial use.
    static func needsPersonalUseConfirm(_ licence: SiteLicence?) -> Bool { licence?.commercialOk == false }
}

// MARK: - Saved model pages (offline)

/// The last 30 model pages this phone opened, kept so a page opens with no hub and no network ("Saved copy").
/// Plain JSON files in Caches: the system may clear them, which costs only the offline copy.
final class SitePageCache: @unchecked Sendable {
    static let shared = SitePageCache()
    static let limit = 30

    private let dir: URL
    private let lock = NSLock()

    init(directory: URL? = nil) {
        dir = directory ?? FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("pp-site-pages", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    }

    private func file(_ site: String, _ id: String) -> URL { dir.appendingPathComponent("\(SitesWire.seg(site))-\(SitesWire.seg(id)).json") }

    func save(_ page: SiteModelPage) {
        lock.lock(); defer { lock.unlock() }
        guard let data = try? HubCoding.makeEncoder().encode(page) else { return }
        try? data.write(to: file(page.site, page.id), options: .atomic)
        trim()
    }

    func page(site: String, id: String) -> SiteModelPage? {
        lock.lock(); defer { lock.unlock() }
        guard let data = try? Data(contentsOf: file(site, id)) else { return nil }
        guard var p = try? HubCoding.decode(SiteModelPage.self, from: data) else { return nil }
        p.stale = true
        return p
    }

    /// Most recent first.
    func recent(site: String? = nil) -> [SiteCard] {
        lock.lock(); defer { lock.unlock() }
        return entries().compactMap { url -> SiteCard? in
            guard let d = try? Data(contentsOf: url), let p = try? HubCoding.decode(SiteModelPage.self, from: d) else { return nil }
            return site == nil || p.site == site ? p.card : nil
        }
    }

    func clear() {
        lock.lock(); defer { lock.unlock() }
        for u in entries() { try? FileManager.default.removeItem(at: u) }
    }

    private func entries() -> [URL] {
        let urls = (try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: [.contentModificationDateKey])) ?? []
        func date(_ u: URL) -> Date { (try? u.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast }
        return urls.filter { $0.pathExtension == "json" }.sorted { date($0) > date($1) }
    }

    private func trim() {
        for u in entries().dropFirst(Self.limit) { try? FileManager.default.removeItem(at: u) }
    }
}

// MARK: - The home screen

@MainActor
final class SiteHomeModel: ObservableObject {
    enum Phase: Equatable {
        case loading
        case loaded
        /// The hub or the site refused; the sentence and the web page are the way through.
        case failed(SiteProblem)
        /// The hub could not be reached: recently viewed models are shown as saved copies.
        case offline(SiteProblem)
    }

    @Published private(set) var site: ModelSite
    @Published private(set) var overview: SitesOverview?
    @Published private(set) var home: SiteHome? { didSet { noteTiming() } }
    @Published private(set) var items: [SiteCard] = [] { didSet { noteTiming() } }
    @Published private(set) var cursor: String?
    @Published private(set) var total: Int?
    @Published private(set) var notes: [String] = []
    @Published private(set) var phase: Phase = .loading
    @Published private(set) var loadingMore = false
    /// A failure loading the NEXT page. The grid stays; this line says why, with a retry.
    @Published private(set) var moreProblem: String?
    @Published private(set) var savedCopies: [SiteCard] = []

    @Published var searchText = ""
    @Published private(set) var submittedSearch = ""
    @Published var chip: String?
    @Published var sort: String?
    @Published var filters = SiteFilterState()
    /// "Mine" (likes, collections, downloads): only when the customer's session for this site is known to work.
    @Published var mine: SiteMineKind? { didSet { if mine != .collections { openCollection = nil; collections = [] } } }
    /// MakerWorld "Mine: Collections": the person's folders (name, count, cover), and the one opened, whose models fill `items`.
    @Published private(set) var collections: [SiteCollection] = []
    @Published private(set) var openCollection: SiteCollection?
    /// A "Mine" request was ANSWERED by the site (not refused for a sign-in), so an empty list is genuinely empty and the
    /// customer is signed in, whatever the hub's own browser says.
    @Published private(set) var mineAnswered = false
    /// MakerWorld's collections are folders to open; every other "Mine" list is models.
    var minesAreFolders: Bool { mine == .collections && site == .makerworld && openCollection == nil }

    #if DEBUG
    /// TIME TO FIRST CONTENT, measured inside the app (XCUITest's own waiting for the app to go idle inflates anything it
    /// times). Milliseconds from this model's creation (the customer tapping Online models) to the first chip being known and to
    /// the first card being known, appended to `site-open-timing.txt` in the app's tmp. DEBUG builds only; read by the harness.
    private let openedAt = CFAbsoluteTimeGetCurrent()
    private var chipsAt: Double?
    private var cardsAt: Double?
    func noteTiming() {
        let now = (CFAbsoluteTimeGetCurrent() - openedAt) * 1000
        if chipsAt == nil, !(home?.chips ?? []).isEmpty { chipsAt = now }
        if cardsAt == nil, !items.isEmpty {
            cardsAt = now
            let line = "site=\(site.rawValue) chips_ms=\(Int(chipsAt ?? now)) cards_ms=\(Int(now))\n"
            let url = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("site-open-timing.txt")
            if let h = try? FileHandle(forWritingTo: url) { h.seekToEndOfFile(); h.write(Data(line.utf8)); try? h.close() }
            else { try? line.write(to: url, atomically: true, encoding: .utf8) }
        }
    }
    #else
    @inline(__always) func noteTiming() {}
    #endif

    let session: SiteSession
    private let cache: SitePageCache
    private let feed: SiteFeedCache?
    private var generation = 0
    /// True while the grid shows the LAST visit's results and the hub has not yet answered this time. If the refresh then fails
    /// those results stay, with a line saying so, rather than being replaced by an error.
    private(set) var showingKept = false
    /// Cards within this many of the end trigger the next page, so it is there before the customer reaches it.
    static let prefetchDistance = 6

    /// `feed` is the memory of the last visit (see `SiteFeed.swift`). It defaults to the shared one, except on the demo hub, so a
    /// test or a screenshot of the demo never inherits another run's results.
    init(site: ModelSite, session: SiteSession, cache: SitePageCache = .shared, feed: SiteFeedCache? = nil) {
        self.site = site
        self.session = session
        self.cache = cache
        self.feed = feed ?? ((session.hub?.isMock ?? true) ? nil : SiteFeedCache.shared)
        seed(for: site)
        noteTiming()
    }

    /// THE FIRST PAINT: the site's options at once (the last the hub gave, else the site's own list) and, when this phone has
    /// seen the default feed before, those results. `reload` then asks the hub and replaces them.
    private func seed(for site: ModelSite) {
        guard feed != nil else { return }
        home = feed?.home(site: site) ?? SiteStaticHome.home(site)
        if let page = feed?.firstPage(site: site) {
            items = Self.dedupe(page.items)
            cursor = page.cursor
            total = page.total
            phase = .loaded
            showingKept = true
        }
    }

    /// The chip drawn as chosen: the one picked, else the first (the sites' default feed is their first chip).
    var selectedChip: String? { chip ?? chips.first?.id }

    /// No search, chip, sort, filter or "Mine": the feed the sites open on, the only one kept for the next visit.
    var isDefaultFeed: Bool { submittedSearch.isEmpty && chip == nil && sort == nil && filters.count(schema: schema) == 0 && mine == nil }

    var schema: [SiteFilter] { home?.filters ?? [] }
    var myPrinters: [SitePrinter] { overview?.myPrinters ?? [] }

    /// The site's chips, minus Laser & Cut: PrinterPilot drives 3D printers, and a laser model cannot be printed.
    var chips: [SiteChip] {
        (home?.chips ?? []).filter { c in
            let t = c.title.lowercased()
            return !(t.contains("laser") || c.id.lowercased().contains("laser"))
        }
    }

    /// The sorts on offer: the site's, plus Relevance while searching (MakerWorld's search adds it).
    var sorts: [SiteSort] {
        var s = home?.sorts ?? []
        if !submittedSearch.isEmpty, !s.contains(where: { $0.id == "score" || $0.title == "Relevance" }) {
            s.insert(SiteSort(id: site == .makerworld ? "score" : "relevance", title: "Relevance"), at: 0)
        }
        return s
    }

    var filterCount: Int { filters.count(schema: schema) }
    var showsOnMyPrinters: Bool { SiteFilterState.printersFilter(schema) != nil && !myPrinters.isEmpty }
    var showsMyFilament: Bool { SiteFilterState.filamentFilter(schema) != nil }
    /// Printables' replacement for "On my printers" (its printer filter only matched G-code for that exact printer).
    var showsReadyFile: Bool { SiteFilterState.readyFileFilter(schema) != nil }
    /// The hub has seen this site signed in. NOT the same as "a request through the phone's session worked": a signed-out
    /// session answers public pages perfectly well, which is how "Mine" came to be offered, and to answer "nothing here",
    /// to a customer who was never signed in.
    var knownSignedIn: Bool { overview?.sites.first { $0.site == site.rawValue }?.signedIn == true }
    var showsMine: Bool { site.hasAccountLists && (session.sessionWorks(site) || overview?.sites.first { $0.site == site.rawValue }?.signedIn == true) }

    var query: SiteQuery {
        SiteQuery(q: submittedSearch, chip: submittedSearch.isEmpty ? chip : nil, sort: sort, cursor: nil,
                  filters: filters.params(schema: schema))
    }

    // MARK: Loading

    func start() async {
        if home == nil || items.isEmpty || showingKept { await reload() }
    }

    func switchSite(_ s: ModelSite) async {
        guard s != site else { return }
        site = s
        ModelSite.remember(s)
        home = nil; items = []; cursor = nil; total = nil; notes = []; showingKept = false
        chip = nil; sort = nil; filters = SiteFilterState(); mine = nil
        searchText = ""; submittedSearch = ""
        seed(for: s)
        await reload()
    }

    func submitSearch() async {
        submittedSearch = searchText.trimmingCharacters(in: .whitespacesAndNewlines)
        if submittedSearch.isEmpty, sort == "score" || sort == "relevance" { sort = nil }
        mine = nil
        await reloadItems()
    }

    func select(chip id: String?) async {
        chip = (chip == id) ? nil : id
        mine = nil
        submittedSearch = ""; searchText = ""
        await reloadItems()
    }

    func select(sort id: String) async { sort = id; await reloadItems() }

    func apply(filters new: SiteFilterState) async { filters = new; await reloadItems() }

    func toggleOnMyPrinters() async { filters.toggleOnMyPrinters(schema, mine: myPrinters); await reloadItems() }
    func toggleMyFilament() async { filters.toggleMyFilament(schema); await reloadItems() }
    func toggleReadyFile() async { filters.toggleReadyFile(schema); await reloadItems() }
    func show(mine kind: SiteMineKind?) async {
        mine = kind; openCollection = nil; collections = []; items = []; mineAnswered = false
        await reloadItems()
    }

    func open(collection: SiteCollection) async {
        openCollection = collection; items = []; cursor = nil; total = nil
        await reloadItems()
    }

    func closeCollection() async {
        openCollection = nil; items = []; cursor = nil
        await reloadItems()
    }

    /// Pull to refresh, and the first load: the home (chips, sorts, schema), his printers, then the first page.
    func reload() async {
        generation += 1
        let gen = generation
        phase = .loading
        let site = self.site
        guard let hub = session.hub else {
            await fallBackToSaved(SiteProblem.from(HubError.notConfigured, site: site))
            return
        }
        do {
            async let ov = try? hub.sitesOverview()
            let h = try await session.run(site, as: SiteHome.self) { try await $0.siteHome(site: site.rawValue) }
            let o = await ov
            guard gen == generation else { return }
            home = h
            if !h.chips.isEmpty { feed?.saveHome(h, site: site) }
            if let o { overview = o }
            await reloadItems()
        } catch {
            guard gen == generation else { return }
            let problem = SiteProblem.from(error, site: site)
            if keepLastResults(because: problem) { return }
            await fallBackToSaved(problem)
        }
    }

    /// A new first page for the current choices (search, chip, sort, filters). Old results stay on screen until it answers.
    func reloadItems() async {
        generation += 1
        let gen = generation
        cursor = nil
        moreProblem = nil
        if items.isEmpty { phase = .loading }
        do {
            let page = try await fetchPage(cursor: nil)
            guard gen == generation else { return }
            items = Self.dedupe(page.items)
            cursor = page.cursor
            total = page.total
            notes = page.notes ?? []
            if mine != nil { mineAnswered = true }
            if minesAreFolders { collections = page.collections ?? [] }
            phase = .loaded
            showingKept = false
            if isDefaultFeed { feed?.saveFirstPage(page, site: site) }
            SiteImagePipeline.shared.prefetch(page.items.compactMap(\.image), maxPixel: SiteImagePipeline.cardPixels)
        } catch {
            guard gen == generation else { return }
            let problem = SiteProblem.from(error, site: site)
            if keepLastResults(because: problem) { return }
            items = []
            await fallBackToSaved(problem)
        }
    }

    /// The refresh failed while the screen is showing the last visit's results: keep them and say why, in a line above them,
    /// instead of replacing a screenful of models with an error. False (and nothing changed) when no kept results are showing.
    private func keepLastResults(because problem: SiteProblem) -> Bool {
        guard showingKept, !items.isEmpty else { return false }
        notes = ["Showing the last results. \(problem.sentence)"]
        phase = .loaded
        return true
    }

    /// Called as each card appears. Loads the next page once the customer is within `prefetchDistance` of the end.
    func cardAppeared(at index: Int) async {
        guard Self.shouldLoadMore(appearedIndex: index, count: items.count, cursor: cursor, busy: loadingMore || moreProblem != nil) else { return }
        await loadMore()
    }

    nonisolated static func shouldLoadMore(appearedIndex: Int, count: Int, cursor: String?, busy: Bool) -> Bool {
        guard let cursor, !cursor.isEmpty, !busy, count > 0 else { return false }
        return appearedIndex >= count - prefetchDistance
    }

    func loadMore() async {
        guard let next = cursor, !loadingMore else { return }
        let gen = generation
        loadingMore = true
        moreProblem = nil
        defer { loadingMore = false }
        do {
            let page = try await fetchPage(cursor: next)
            guard gen == generation else { return }
            items = Self.dedupe(items + page.items)
            cursor = page.cursor
            if let t = page.total { total = t }
            // THE NEXT PAGE'S PICTURES, fetched now, so scrolling into them does not wait on the network.
            SiteImagePipeline.shared.prefetch(page.items.compactMap(\.image), maxPixel: SiteImagePipeline.cardPixels)
        } catch {
            guard gen == generation else { return }
            moreProblem = SiteProblem.from(error, site: site).sentence
        }
    }

    func retryMore() async { moreProblem = nil; await loadMore() }

    private func fetchPage(cursor: String?) async throws -> SiteCardPage {
        let site = self.site
        if let kind = mine {
            let collectionId = site == .makerworld && kind == .collections ? openCollection?.id : nil
            return try await session.run(site, as: SiteCardPage.self, context: ["mine": kind.rawValue]) {
                try await $0.siteMine(site: site.rawValue, kind: kind, cursor: cursor, collection: collectionId)
            }
        }
        var q = query
        q.cursor = cursor
        return try await session.run(site, as: SiteCardPage.self) { try await $0.siteModels(site: site.rawValue, query: q) }
    }

    /// Something refused: the sentence and the web page, and under them the models recently viewed here, so the screen is
    /// never empty. From the hub's `/v1/sites/recent` when the hub answers (the site is what failed), else from this phone's own
    /// saved pages (the hub is what failed: `.offline`).
    private func fallBackToSaved(_ problem: SiteProblem) async {
        let site = self.site
        var saved: [SiteCard] = []
        if !problem.offline, let hub = session.hub, let recent = try? await hub.siteRecent() {
            saved = recent.filter { $0.site == site.rawValue }
        }
        if saved.isEmpty { saved = cache.recent(site: site.rawValue) }
        savedCopies = saved
        phase = problem.offline ? .offline(problem) : .failed(problem)
    }

    /// A model that appears on two pages (the list moved under us) is shown once.
    nonisolated static func dedupe(_ cards: [SiteCard]) -> [SiteCard] {
        var seen = Set<String>()
        return cards.filter { seen.insert("\($0.site)/\($0.id)").inserted }
    }

    /// The same page on the site, for "Open in browser": the search, else the home.
    var webURL: URL {
        if !submittedSearch.isEmpty, let u = site.searchURL(submittedSearch) { return u }
        return site.homeURL
    }
}

/// Short counts for cards: 1.6K, 12K, 1.2M.
enum SiteCount {
    static func short(_ n: Int?) -> String {
        guard let n else { return "" }
        if n >= 1_000_000 { return trim(Double(n) / 1_000_000) + "M" }
        if n >= 1_000 { return trim(Double(n) / 1_000) + "K" }
        return "\(n)"
    }
    private static func trim(_ v: Double) -> String {
        v >= 10 ? String(Int(v.rounded())) : String(format: "%.1f", v).replacingOccurrences(of: ".0", with: "")
    }
}
