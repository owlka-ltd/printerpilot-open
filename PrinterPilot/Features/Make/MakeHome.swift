import ClaudeTabUI
import SwiftUI

/// MAKE, AS REDESIGNED (phone-06): ONE search box across your models and every model site
/// (`ModelSite.standard`); your models; the sites' results each with "Fits ..." for your printers; and Bring your own, where only "From a file" is
/// live (Shapes, Sketch and Describe it are drawn greyed and marked Later: deferred until the print path is solid). Every
/// result opens the ONE model page; a site result opens the site's own page first, whose "Print this" lands on the model page.
///
/// Each site loads and fails on its own: "MakerWorld didn't answer" with Try again leaves Printables and your models showing.
@MainActor
final class MakeHomeModel: ObservableObject {
    enum Filter: String, CaseIterable, Identifiable {
        case all, mine, makerworld, printables, thingiverse, myminifactory
        var id: String { rawValue }
        var title: String {
            switch self { case .all: return "All"; case .mine: return "Mine"; default: return site?.title ?? rawValue }
        }
        /// The chips are named for the sites (`ModelSite`'s own raw values), so All and Mine are the only two with none.
        var site: ModelSite? { ModelSite(rawValue: rawValue) }
    }

    enum SiteState: Equatable {
        case loading
        case loaded([SiteCard], total: Int?)
        /// The site answered with a refusal or not at all: the hub's words, and Try again.
        case failed(String)
        /// No hub to ask.
        case needsConnection
    }

    /// The sites the one search box covers: all four standard ones. The redesign carried over only MakerWorld and Printables, so
    /// Thingiverse and MyMiniFactory were a tap deeper. Thingiverse and MyMiniFactory need a key on the hub; a hub that says it has
    /// none (`needs_key`), or does not list a site (switched off there), leaves that site out here, so nobody is shown a site that cannot answer. A hub that has not said yet, or
    /// could not be asked, shows all four.
    @Published private(set) var sites: [ModelSite] = ModelSite.standard
    static func sites(in overview: SitesOverview?) -> [ModelSite] {
        let without = Set((overview?.sites ?? []).filter { $0.needsKey == true }.compactMap { ModelSite(rawValue: $0.site) })
        return ModelSite.visible(in: overview).filter { !without.contains($0) }
    }
    var filters: [Filter] { Filter.allCases.filter { f in f.site.map(sites.contains) ?? true } }
    static let searchKey = "pp.make.search"

    @Published var query: String
    @Published var filter: Filter = .all
    @Published private(set) var models: [PilotFile] = []
    @Published private(set) var modelsLoaded = false
    @Published private(set) var modelsProblem: String?
    @Published private(set) var siteStates: [ModelSite: SiteState] = [:]

    private let hubProvider: () -> HubAPI?
    private let defaults: UserDefaults
    private var searchTask: Task<Void, Never>?
    private let debounce: UInt64

    /// MakerWorld's listing goes through the phone's own session when the hub says so (`fetch_via_client`): the same path the
    /// native site screens take. nil (tests) asks the hub only.
    private let session: SiteSession?

    init(hubProvider: @escaping () -> HubAPI?, session: SiteSession? = nil, defaults: UserDefaults = .standard,
         debounceNanos: UInt64 = 350_000_000, arguments: [String] = ProcessInfo.processInfo.arguments) {
        self.hubProvider = hubProvider
        self.session = session
        self.defaults = defaults
        self.debounce = debounceNanos
        // `--reset-ui-state` (UI tests only) starts with an empty box, so one test's words cannot hide the next test's models.
        if arguments.contains("--reset-ui-state") { defaults.removeObject(forKey: Self.searchKey) }
        // THE SEARCH WORDS SURVIVE A CLOSE (section 5); the results are fetched again.
        query = defaults.string(forKey: Self.searchKey) ?? ""
    }

    var words: String { query.trimmingCharacters(in: .whitespacesAndNewlines) }

    /// Your models that match the words: every word somewhere in the name. No words: the most recently used first.
    var matchingModels: [PilotFile] { MakeHomeLogic.match(models, words: words) }

    /// The sites' results interleaved (MakerWorld, Printables, Thingiverse...), so no site buries the others.
    var siteCards: [SiteCard] {
        let lists = sites.filter { filter == .all || filter.site == $0 }.map { site -> [SiteCard] in
            if case .loaded(let c, _) = siteStates[site] { return c }
            return []
        }
        return MakeHomeLogic.interleave(lists)
    }

    var siteTotal: Int {
        sites.filter { filter == .all || filter.site == $0 }.reduce(0) { n, site in
            if case .loaded(let c, let total) = siteStates[site] { return n + (total ?? c.count) }
            return n
        }
    }

    func start() async {
        await withTaskGroup(of: Void.self) { g in
            g.addTask { await self.loadModels() }
            g.addTask { await self.searchSites() }
            g.addTask { await self.loadSites() }
        }
    }

    /// Typing: the words are kept at once, the sites asked once the typing pauses.
    func queryChanged() {
        defaults.set(query, forKey: Self.searchKey)
        searchTask?.cancel()
        let delay = debounce
        searchTask = Task { [weak self] in
            if delay > 0 { try? await Task.sleep(nanoseconds: delay) }
            guard !Task.isCancelled else { return }
            await self?.searchSites()
        }
    }

    func clear() {
        query = ""
        queryChanged()
    }

    func loadModels() async {
        guard let hub = hubProvider() else { modelsLoaded = true; return }
        do {
            models = try await hub.folderFiles().items
            modelsProblem = nil
        } catch HubError.notFound {
            modelsProblem = nil
        } catch {
            // Your models from the last visit stay on screen; the line says why they may be out of date.
            modelsProblem = HubStore.describe(error)
        }
        modelsLoaded = true
    }

    /// Which sites this hub can search, asked as Make opens and on a pull, beside the searches and never before them: the hub's
    /// answer can be slow, and no search waits for it. A hub that cannot say keeps all four.
    private func loadSites() async {
        guard let overview = try? await hubProvider()?.sitesOverview() else { return }
        let now = Self.sites(in: overview)
        if now != sites { sites = now }
        if let s = filter.site, !now.contains(s) { filter = .all }
    }

    func searchSites() async {
        await withTaskGroup(of: Void.self) { g in
            for site in sites { g.addTask { await self.search(site) } }
        }
    }

    func search(_ site: ModelSite) async {
        guard let hub = hubProvider() else { siteStates[site] = .needsConnection; return }
        let words = self.words
        if siteStates[site] == nil || !(words.isEmpty) { siteStates[site] = .loading }
        // No words: the site's own first page, which Make already keeps from its last visit (`SiteFeedCache`).
        if words.isEmpty, let kept = SiteFeedCache.shared.firstPage(site: site), case .loading? = siteStates[site] {
            siteStates[site] = .loaded(Array(kept.items.prefix(MakeHomeLogic.perSite)), total: nil)
        }
        do {
            let q = SiteQuery(q: words)
            let page: SiteCardPage
            if let session {
                page = try await session.run(site, as: SiteCardPage.self) { try await $0.siteModels(site: site.rawValue, query: q) }
            } else {
                page = try await hub.siteModels(site: site.rawValue, query: q)
            }
            guard words == self.words else { return }          // he typed on; a newer search owns the grid
            siteStates[site] = .loaded(Array(page.items.prefix(MakeHomeLogic.perSite)), total: words.isEmpty ? nil : page.total)
        } catch is CancellationError {
        } catch {
            guard words == self.words else { return }
            siteStates[site] = .failed(MakeHomeLogic.siteProblem(site, error))
        }
    }
}

/// PULL DOWN ON MAKE RE-READS WHAT IS ON THE SCREEN. It re-read only the Library and the folder behind From a file, and redesign
/// Make's top is neither: his models and both sites' results are `MakeHomeModel`'s, which a pull never asked again, so a pull
/// changed nothing he could see (sweep). Now it asks for all of them.
///
/// IN A TASK OF ITS OWN. SwiftUI cancels a `.refreshable` action's task when the screen redraws under it, and `load` redraws it
/// (`loaded`, `items`): every request after that point failed at once as cancelled and never reached the hub (sweep: the Library
/// was re-read, his models never were). The pull still waits for the whole re-read before its spinner goes.
enum MakePullToRefresh {
    @MainActor
    static func run(home: MakeHomeModel, load: @escaping @MainActor () async -> Void,
                    reloadFolder: @escaping @MainActor () -> Void) async {
        await Task { @MainActor in
            await load()
            reloadFolder()
            await home.start()
        }.value
    }
}

/// Make's rules, pure so they are pinned.
enum MakeHomeLogic {
    /// How many results each site shows on Make (the rest are a tap away on the site's own screen).
    static let perSite = 6
    /// On All: two of his models and one result from each of the four sites; a chip shows more.
    static let modelsShown = 2
    static let resultsOnAll = 4

    static func match(_ files: [PilotFile], words: String) -> [PilotFile] {
        let ws = words.lowercased().split(separator: " ").map(String.init).filter { !$0.isEmpty }
        let models = files.filter { ($0.kind ?? "") != "gcode" }
        let hit = ws.isEmpty ? models : models.filter { f in
            let name = f.name.lowercased()
            return ws.allSatisfy { name.contains($0) }
        }
        return hit.sorted { ($0.lastOpened ?? $0.lastPrinted ?? $0.modified ?? .distantPast) > ($1.lastOpened ?? $1.lastPrinted ?? $1.modified ?? .distantPast) }
    }

    static func interleave(_ lists: [[SiteCard]]) -> [SiteCard] {
        var out: [SiteCard] = []
        let n = lists.map(\.count).max() ?? 0
        for i in 0..<n { for l in lists where i < l.count { out.append(l[i]) } }
        return out
    }

    /// "Fits all 3 printers", "Fits the U1 and the SV08 Max", or nil when the hub did not say (no claim is made).
    static func fits(_ card: SiteCard, printers: [Printer]) -> String? {
        guard let ids = card.fits, !ids.isEmpty, !printers.isEmpty else { return nil }
        let mine = printers.filter { ids.contains($0.id) }
        if mine.isEmpty { return nil }
        if mine.count == printers.count { return printers.count == 1 ? "Fits your printer" : "Fits all \(printers.count) printers" }
        let names = mine.map { PrinterShortName.of($0.name) }
        return "Fits the " + (names.count == 1 ? names[0] : names.dropLast().joined(separator: ", ") + " and " + names.last!)
    }

    /// "MakerWorld · ★ 4.8 · 12k prints".
    static func siteLine(_ card: SiteCard) -> String {
        var parts = [ModelSite(rawValue: card.site)?.title ?? card.site]
        if let r = card.rating, r > 0 { parts.append("\u{2605} \(String(format: "%.1f", r))") }
        if let p = card.prints, p > 0 { parts.append("\(SiteCount.short(p).lowercased()) prints") }
        else if let d = card.downloads, d > 0 { parts.append("\(SiteCount.short(d).lowercased()) downloads") }
        return parts.joined(separator: " · ")
    }

    /// "Yours · printed 14 Nov", "Yours · made 14 Nov".
    static func modelLine(_ f: PilotFile) -> String {
        let fmt = DateFormatter()
        fmt.setLocalizedDateFormatFromTemplate("d MMM")
        if let p = f.lastPrinted { return "Yours · printed \(fmt.string(from: p))" }
        if let m = f.modified { return "Yours · made \(fmt.string(from: m))" }
        return "Yours"
    }

    /// The section heading: "MODEL SITES · 64 RESULTS", or the one site when the chip narrows it.
    static func sitesHeading(filter: MakeHomeModel.Filter, total: Int, searching: Bool) -> String {
        let name = filter.site?.title ?? "Model sites"
        guard searching else { return name + " · popular now" }
        return "\(name) · \(total) result\(total == 1 ? "" : "s")"
    }

    /// A site's failure, in plain words, with no codes.
    static func siteProblem(_ site: ModelSite, _ error: Error) -> String {
        if case HubError.notFound = error { return "\(site.title) can't be searched from your Mac yet." }
        return "\(site.title) didn't answer."
    }
}

// MARK: - The sections

/// The top of Make: the search box and its chips, your models, the sites' results and Bring your own. Laid out to phone-06.
struct MakeHomeSections: View {
    @ObservedObject var model: MakeHomeModel
    let printers: [Printer]
    let connected: Bool
    let onOpenModel: (PilotFile) -> Void
    let onFromAFile: () -> Void
    let onBrowse: (ModelSite) -> Void
    /// Shapes (the shape library), Sketch (the step-by-step workbench, which holds the sketch pad) and Describe it (the AI builds
    /// a design from words). All three are live. Never grey a working feature.
    let onShapes: () -> Void
    let onSketch: () -> Void
    let onDescribe: () -> Void
    /// Meshy (only when the hub reports it available) and Logo from a picture (only when the Mac's design engine can make one):
    /// the two entries of the old "Build something new" door that the redesign left without a way in.
    var meshyReady = false
    var logoReady = false
    var onMeshy: () -> Void = {}
    var onLogo: () -> Void = {}
    /// WHAT WAS BEHIND "FROM A FILE" AND NOWHERE ELSE. The redesign kept his PrinterPilot folder, CAD (reopen a design, step by
    /// step), "Change a model", AI search and "Browse somewhere else", but only behind the "From a file" tile, whose name promises
    /// none of them. Each is now a named row on Make itself. See `MakeHomeTools`.
    var onTool: (MakeHomeTools.Tool) -> Void = { _ in }
    /// Whether the Mac's design engine is installed: the CAD row says so when it is not (it is never hidden or greyed).
    var cadReady = true

    private let columns = [GridItem(.flexible(), spacing: 12), GridItem(.flexible(), spacing: 12)]
    @FocusState private var searching: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            // The UX sweep times Back from a model page to Make's home reappearing (user.resp.make-model-open-100ms).
            searchBox.stallProbe("makeHome")
            chips
            if model.filter == .all || model.filter == .mine { yourModels }
            if model.filter != .mine { siteResults }
            bringYourOwn
            yourFilesAndTools
        }
    }

    private var searchBox: some View {
        HStack(spacing: 10) {
            LineIcon(name: .search, size: 19, stroke: 1.8, color: Theme.muted)
            TextField("Search models", text: $model.query)
                .font(.pp(.regular, 17)).foregroundStyle(Theme.text)
                .lineLimit(1)
                .frame(maxWidth: .infinity)
                .submitLabel(.search)
                .autocorrectionDisabled()
                .focused($searching)
                .onChange(of: model.query) { _, _ in model.queryChanged() }
                // A NEW SEARCH STARTS CLEAN (maker test): tapping back into the box kept the last words and typing added to
                // them. The old words are selected on focus, so typing replaces them and a tap at the end still edits.
                .onChange(of: searching) { _, on in if MakeSearchFocus.selectsAll(focused: on, query: model.query) { MakeSearchFocus.selectAll() } }
                .accessibilityLabel("Search models")
                .accessibilityIdentifier("makeSearch")
            if !model.query.isEmpty {
                Button { model.clear() } label: { LineIcon(name: .x, size: 16, stroke: 1.8, color: Theme.muted) }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Clear the search")
                    .accessibilityIdentifier("makeSearchClear")
            }
        }
        .padding(.horizontal, 16).frame(height: 52)
        .background(RoundedRectangle(cornerRadius: 18, style: .continuous).fill(Theme.surface))
        .overlay(RoundedRectangle(cornerRadius: 18, style: .continuous).strokeBorder(Theme.border, lineWidth: 1.5))
        // A tap on the box (or its clear button) keeps the keyboard; a tap anywhere else on Make puts it away (RootView).
        .keepsKeyboardOnTap()
        .uiProbe("makeSearch")
    }

    /// The chips: All, Mine and one per site. They scroll sideways when the text is large, so they never widen the screen.
    private var chips: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(model.filters) { f in
                    let on = model.filter == f
                    Button { model.filter = f } label: {
                        Text(f.title).font(.pp(.medium, 15)).foregroundStyle(Theme.text)
                            .lineLimit(1).fixedSize()
                            .padding(.horizontal, 13).frame(height: 38)
                            .background(Capsule().fill(on ? Theme.chip : Theme.surface))
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(on ? .isSelected : [])
                    .accessibilityIdentifier("makeFilter-\(f.rawValue)")
                }
            }
        }
        .scrollBounceBehavior(.basedOnSize, axes: .horizontal)
    }

    // MARK: Your models

    @ViewBuilder private var yourModels: some View {
        let list = model.matchingModels
        let searching = !model.words.isEmpty
        heading(searching ? "Your models · \(list.count) match\(list.count == 1 ? "" : "es")" : "Your models")
        if !connected && model.models.isEmpty {
            line("Connect your hub in Settings to see your models here.")
        } else if model.modelsLoaded && list.isEmpty {
            line(searching ? "None of your models match \u{201C}\(model.words)\u{201D}." : "Nothing here yet. Bring one in from a file, or find one below.")
        } else if !model.modelsLoaded && list.isEmpty {
            SkeletonTiles()
        } else {
            LazyVGrid(columns: columns, alignment: .leading, spacing: 18) {
                ForEach(list.prefix(model.filter == .mine ? 40 : MakeHomeLogic.modelsShown)) { f in
                    Button { onOpenModel(f) } label: {
                        Tile(title: PrintName.of(file: f.name).title, line: MakeHomeLogic.modelLine(f), fits: nil) {
                            FilePicture(request: .file(path: f.path, kind: f.kind, large: true), width: 170, height: 112, corner: 18, opens: false)
                        }
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("makeModel-\(f.name)")
                }
            }
            .uiProbe("makeYourModels")
        }
        if let why = model.modelsProblem { line(why) }
    }

    // MARK: The sites

    @ViewBuilder private var siteResults: some View {
        heading(MakeHomeLogic.sitesHeading(filter: model.filter, total: model.siteTotal, searching: !model.words.isEmpty))
        let cards = model.siteCards
        if !cards.isEmpty {
            LazyVGrid(columns: columns, alignment: .leading, spacing: 18) {
                ForEach(cards.prefix(model.filter == .all ? MakeHomeLogic.resultsOnAll : cards.count), id: \.self) { card in
                    SiteLink(.model(card)) {
                        Tile(title: card.title, line: MakeHomeLogic.siteLine(card), fits: MakeHomeLogic.fits(card, printers: printers)) {
                            Color.clear.frame(height: 112).overlay(SiteImageView(url: card.image, opens: false)).clipped()
                                .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
                        }
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("makeSiteResult-\(card.site)-\(card.id)")
                }
            }
            .uiProbe("makeSiteResults")
        }
        // EACH SITE SAYS ITS OWN PROBLEM, with its own Try again; the other site and your models stay on screen.
        ForEach(model.sites.filter { model.filter == .all || model.filter.site == $0 }, id: \.self) { site in
            switch model.siteStates[site] {
            case .failed(let why):
                siteProblem(site, why)
            case .needsConnection:
                line("\(site.title) needs a connection to your Mac.")
            case .loading where cards.isEmpty:
                SkeletonTiles()
            case .loaded(let c, _) where c.isEmpty && !model.words.isEmpty:
                line("Nothing on \(site.title) matches \u{201C}\(model.words)\u{201D}.")
            default:
                EmptyView()
            }
        }
        // Four links do not fit across a phone, so they scroll sideways like the chips.
        ScrollView(.horizontal, showsIndicators: false) { HStack(spacing: 14) {
            ForEach(model.sites.filter { model.filter == .all || model.filter.site == $0 }, id: \.self) { site in
                Button("All of \(site.title)") { onBrowse(site) }
                    .font(.ppCaptionSemi).foregroundStyle(Theme.markStrong).lineLimit(1).fixedSize()
                    .accessibilityIdentifier("makeBrowse-\(site.rawValue)")
            }
        } }
        .scrollBounceBehavior(.basedOnSize, axes: .horizontal)
    }

    private func siteProblem(_ site: ModelSite, _ why: String) -> some View {
        HStack(spacing: 10) {
            LineIcon(name: .alert, size: 16, stroke: 2, color: Theme.danger)
            Text(why).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 6)
            Button("Try again") { Task { await model.search(site) } }
                .ppSmall()
                .accessibilityIdentifier("makeSiteRetry-\(site.rawValue)")
        }
        .padding(12)
        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.surface))
        .accessibilityElement(children: .contain)      // so the card's id does not overwrite Try again's own
        .accessibilityIdentifier("makeSiteProblem-\(site.rawValue)")
        .uiProbe("makeSiteProblem-\(site.rawValue)")
    }

    // MARK: Bring your own

    /// ONE GRID OF THREE, so five or six tiles fill whole rows. It was a row of four plus a second row holding Meshy or Logo
    /// alone beside three empty slots, which read as a cut-off tile.
    @ViewBuilder private var bringYourOwn: some View {
        heading("Bring your own")
        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 10), count: 3), spacing: 10) {
            Button(action: onFromAFile) {
                VStack(spacing: 8) {
                    Image(systemName: "doc").font(.system(size: 22)).foregroundStyle(Theme.markStrong)
                    Text("From a file").font(.pp(.medium, 14)).foregroundStyle(Theme.text).lineLimit(1).minimumScaleFactor(0.8)
                }
                .frame(maxWidth: .infinity).frame(height: 86)
                .background(RoundedRectangle(cornerRadius: 20, style: .continuous).fill(Theme.surface))
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("makeFromAFile")
            .uiProbe("makeFromAFile")
            tile("Shapes", "hexagon", onShapes)
            tile("Sketch", "pencil", onSketch)
            tile("Describe it", "sparkle", onDescribe)
            if meshyReady { tile("Meshy", "wand.and.stars", onMeshy) }
            if logoReady { tile("Logo", "photo", onLogo) }
        }
    }

    /// His folder, CAD and the model tools, each named, on Make itself (see `onTool`).
    @ViewBuilder private var yourFilesAndTools: some View {
        heading("Your files and tools")
        VStack(spacing: 8) {
            ForEach(MakeHomeTools.rows(cadReady: cadReady)) { row in
                Button { onTool(row.tool) } label: {
                    HStack(spacing: 12) {
                        Image(systemName: row.symbol).font(.system(size: 19)).foregroundStyle(Theme.markStrong)
                            .frame(width: 28)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(row.title).font(.pp(.medium, 15)).foregroundStyle(Theme.text)
                            Text(row.blurb).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        }
                        Spacer(minLength: 6)
                        LineIcon(name: .chevron, size: 14, stroke: 2, color: Theme.muted)
                    }
                    .padding(.horizontal, 14).padding(.vertical, 12)
                    .background(RoundedRectangle(cornerRadius: 18, style: .continuous).fill(Theme.surface))
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityElement(children: .combine)
                .accessibilityIdentifier("makeTool-\(row.tool.rawValue)")
                .uiProbe("makeTool-\(row.tool.rawValue)")
            }
        }
    }

    private func tile(_ title: String, _ symbol: String, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            VStack(spacing: 8) {
                Image(systemName: symbol).font(.system(size: 22)).foregroundStyle(Theme.markStrong)
                Text(title).font(.pp(.medium, 14)).foregroundStyle(Theme.text).lineLimit(1).minimumScaleFactor(0.75)
            }
            .frame(maxWidth: .infinity).frame(height: 86)
            .background(RoundedRectangle(cornerRadius: 20, style: .continuous).fill(Theme.surface))
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("makeTile-\(title)")
        .uiProbe("makeTile-\(title)")
    }

    // MARK: Pieces

    private func heading(_ text: String) -> some View {
        Text(text.uppercased()).font(.pp(.semibold, 13)).tracking(1.2).foregroundStyle(Theme.muted)
            .padding(.top, 6)
            .accessibilityAddTraits(.isHeader)
    }

    private func line(_ text: String) -> some View {
        Text(text).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
    }
}

/// One result: the picture, the name, the line under it, and "Fits ..." in green when the hub said so.
private struct Tile<Picture: View>: View {
    let title: String
    let line: String
    let fits: String?
    @ViewBuilder let picture: () -> Picture

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            picture()
                .frame(maxWidth: .infinity).frame(height: 112)
                .background(RoundedRectangle(cornerRadius: 18, style: .continuous).fill(Theme.chartSurface))
                .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
            Text(title).font(.pp(.semibold, 15)).foregroundStyle(Theme.text).lineLimit(1).padding(.top, 4)
            Text(line).font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1)
            if let fits { Text(fits).font(.ppCaptionSemi).foregroundStyle(Theme.success).lineLimit(1) }
        }
        .contentShape(Rectangle())
    }
}

private struct SkeletonTiles: View {
    var body: some View {
        HStack(spacing: 12) {
            ForEach(0..<2, id: \.self) { _ in
                VStack(alignment: .leading, spacing: 6) {
                    Shimmer().frame(height: 112).clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
                    Shimmer().frame(width: 110, height: 12).clipShape(Capsule())
                }
            }
        }
        .accessibilityLabel("Loading")
    }
}


/// THE ROWS UNDER "YOUR FILES AND TOOLS" on Make, pure so the set is pinned (`MakeHomeToolsTests`): every one of these was reachable
/// only behind the "From a file" tile redesign, and the user could not find them. None is ever hidden or greyed; a CAD row on a Mac
/// without the design engine says so in its line.
enum MakeHomeTools {
    enum Tool: String, CaseIterable {
        /// His PrinterPilot folder: every model file, sortable by last printed or opened (`PilotFolderView`).
        case folder
        /// CAD: reopen a design to change it, or build one step by step (`DesignView`).
        case design
        /// Turn, lay flat, measure, cut a hole, open a STEP file (`ModelWorkSheet`).
        case change
        /// Describe what you want and let AI curate a shortlist (`AISearchSheet`).
        case aiSearch
        /// A file on the Mac outside the folder, Google Drive, Dropbox, OneDrive, or this phone (`PrepareFileSheet`).
        case elsewhere
    }

    struct Row: Identifiable, Equatable {
        let tool: Tool
        let title: String
        let blurb: String
        let symbol: String
        var id: String { tool.rawValue }
    }

    static func rows(cadReady: Bool) -> [Row] {
        [
            Row(tool: .folder, title: "Your PrinterPilot folder",
                blurb: "Every model you have, sorted by when you last printed or opened it.", symbol: "folder"),
            Row(tool: .design, title: "Design a part (CAD)",
                blurb: cadReady ? "Reopen a design to change it, or build one step by step."
                                : "Reopen or build a design. Your Mac's design engine isn't installed yet.",
                symbol: "cube.transparent"),
            Row(tool: .change, title: "Change a model",
                blurb: "Turn it, lay it flat, measure it, cut a hole, or open a STEP file.", symbol: "slider.horizontal.3"),
            Row(tool: .aiSearch, title: "AI search",
                blurb: "Describe what you want and let AI curate a shortlist for you to review.", symbol: "sparkle.magnifyingglass"),
            Row(tool: .elsewhere, title: "Browse somewhere else",
                blurb: "Your Mac, Google Drive, Dropbox or OneDrive, or this phone.", symbol: "externaldrive"),
        ]
    }
}

/// The search box selects its old words when it is tapped, so a new search replaces them. Pure rule plus the one UIKit call.
enum MakeSearchFocus {
    static func selectsAll(focused: Bool, query: String) -> Bool { focused && !query.isEmpty }
    @MainActor static func selectAll() {
        // After the field has become first responder, or there is nothing to select yet.
        DispatchQueue.main.async { UIApplication.shared.sendAction(#selector(UIResponder.selectAll(_:)), to: nil, from: nil, for: nil) }
    }
}
