import ClaudeTabUI
import SwiftUI

/// Where the native site screens can go next. One enum, so a push from anywhere in the stack lands on the same screens.
enum SiteRoute: Hashable {
    case model(SiteCard)
    case designer(ModelSite, SitePerson)
    case comments(ModelSite, String, [SiteComment])
    /// The real website in the in-app browser: "Open in browser", and the way through every refusal.
    case web(ModelSite, URL)
}

/// MAKERWORLD AND PRINTABLES, NATIVE: the home. Search, the site's interests as chips, sort and filters, then a two-column grid that
/// keeps loading as you scroll.
///
/// The website is one tap away in the toolbar ("Open in browser"), and every refusal on this screen is a sentence plus that
/// same page, so nothing here is a dead end.
struct SiteHomeView: View {
    @StateObject private var session: SiteSession
    @StateObject private var model: SiteHomeModel
    private let hubProvider: () -> HubAPI?
    private let onSendToMake: (SiteBrowserModel.Handoff) -> Void
    @State private var sorting = false
    @State private var filtering = false
    @FocusState private var searchFocused: Bool
    /// How far the results have scrolled (points past the top). Drives the "Back to top" pill and the header's material.
    @State private var scrollOffset: CGFloat = 0
    @State private var viewHeight: CGFloat = 800
    private static let topID = "siteTop"

    init(site: ModelSite, hubProvider: @escaping () -> HubAPI?, fetcher: SiteClientFetching? = nil,
         onSendToMake: @escaping (SiteBrowserModel.Handoff) -> Void) {
        let s = SiteSession(hubProvider: hubProvider, fetcher: fetcher)
        _session = StateObject(wrappedValue: s)
        _model = StateObject(wrappedValue: SiteHomeModel(site: site, session: s))
        self.hubProvider = hubProvider
        self.onSendToMake = onSendToMake
    }

    /// For tests and previews: a model already loaded.
    init(model: SiteHomeModel, hubProvider: @escaping () -> HubAPI?, onSendToMake: @escaping (SiteBrowserModel.Handoff) -> Void) {
        _session = StateObject(wrappedValue: model.session)
        _model = StateObject(wrappedValue: model)
        self.hubProvider = hubProvider
        self.onSendToMake = onSendToMake
    }

    /// The title of the browser screen. See `navigationTitle` below.
    static let screenTitle = "Online models"

    var body: some View {
        ScrollViewReader { proxy in
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 10) {
                Color.clear.frame(height: 0).id(Self.topID)
                switcher
                searchField
                if !model.chips.isEmpty { interests }
                controls
                ForEach(model.notes, id: \.self) { note in
                    SiteNote(text: note).uiProbe("siteNote")
                }
                content
            }
            .padding(.horizontal, Theme.pad)
            .padding(.bottom, 28)
        }
        .scrollDismissesKeyboard(.interactively)
        .onScrollGeometryChange(for: CGFloat.self) { max(0, $0.contentOffset.y + $0.contentInsets.top) } action: { _, y in scrollOffset = y }
        .onScrollGeometryChange(for: CGFloat.self) { $0.containerSize.height } action: { _, h in viewHeight = h }
        .overlay(alignment: .bottomTrailing) {
            if SiteScrollChrome.showsBackToTop(offset: scrollOffset, viewHeight: viewHeight) {
                Button { scrollToTop(proxy) } label: {
                    Label("Back to top", systemImage: "arrow.up").font(.ppCaptionSemi).foregroundStyle(Theme.text)
                        .padding(.horizontal, 14).padding(.vertical, 10)
                        .background(Capsule().fill(.regularMaterial).overlay(Capsule().stroke(Theme.border, lineWidth: 1)))
                }
                .buttonStyle(.plain)
                .padding(.trailing, Theme.pad).padding(.bottom, 96)       // clear of the floating tab bar
                .transition(.opacity.combined(with: .scale(scale: 0.9)))
                .accessibilityIdentifier("siteBackToTop")
                .uiProbe("siteBackToTop")
            }
        }
        .animation(.easeOut(duration: 0.18), value: SiteScrollChrome.showsBackToTop(offset: scrollOffset, viewHeight: viewHeight))
        // THE HEADER: once results scroll under it, a blurred material, so "Online models" and the buttons stay readable over
        // the model photos. At the top it stays clear, as before.
        .toolbarBackground(SiteScrollChrome.headerNeedsMaterial(offset: scrollOffset) ? .visible : .hidden, for: .navigationBar)
        .toolbarBackground(.ultraThinMaterial, for: .navigationBar)
        .refreshable { await model.reload() }
        .ppScreen()
        // "Online models", not the site's name: the toggle directly below already says which site, and the title used to
        // repeat it ("MakerWorld" over "MakerWorld | Printables").
        .navigationTitle(SiteHomeView.screenTitle)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            // Tapping the title goes to the top, as tapping the status bar does (that one the system provides).
            ToolbarItem(placement: .principal) {
                Text(SiteHomeView.screenTitle).font(.headline).foregroundStyle(Theme.text)
                    .onTapGesture { scrollToTop(proxy) }
                    .accessibilityAddTraits(.isHeader)
                    .accessibilityIdentifier("siteTitle")
            }
            ToolbarItem(placement: .topBarTrailing) {
                SiteLink(SiteRoute.web(model.site, model.webURL)) {
                    Label("Open in browser", systemImage: "safari")
                }
                .accessibilityIdentifier("siteOpenInBrowser")
            }
        }
        .modifier(SiteRouteHost())
        .environment(\.siteNav, SiteNavContext.underSiteHome(session: session, overview: { [model] in model.overview },
                                                              hubProvider: hubProvider, onSendToMake: onSendToMake))
        .sheet(isPresented: $sorting) {
            SiteSortSheet(sorts: model.sorts, selected: model.sort ?? model.sorts.first?.id) { id in
                sorting = false
                Task { await model.select(sort: id) }
            }
            .presentationDetents([.height(CGFloat(80 + 56 * max(model.sorts.count, 1)))])
        }
        .sheet(isPresented: $filtering) {
            SiteFilterSheet(site: model.site, schema: model.schema, printers: model.myPrinters,
                            filaments: model.overview?.myFilaments ?? [], initial: model.filters) { new in
                filtering = false
                Task { await model.apply(filters: new) }
            }
        }
        .siteSignInSheet(session: session, hubProvider: hubProvider, onSendToMake: onSendToMake)
        .task { await model.start() }
        }
    }

    private func scrollToTop(_ proxy: ScrollViewProxy) {
        withAnimation(.easeInOut(duration: 0.35)) { proxy.scrollTo(Self.topID, anchor: .top) }
    }

    /// The search box says what it searches. It used to read "print in place", which looked like a query somebody had
    /// typed.
    static func searchPrompt(_ site: ModelSite) -> String { "Search \(site.title)" }

    // MARK: Top

    private var switcher: some View {
        AppSegmentedPicker("Site", selection: Binding(get: { model.site }, set: { s in Task { await model.switchSite(s) } })) {
            ForEach(ModelSite.visible(in: model.overview)) { s in Text(s.title).tag(s) }
        }
        .padding(.top, 6)
        .uiProbe("siteSwitcher")
    }

    private var searchField: some View {
        HStack(spacing: 8) {
            LineIcon(name: .search, size: 17, stroke: 2, color: Theme.muted)
            TextField(Self.searchPrompt(model.site), text: $model.searchText)
                .font(.ppBody)
                .submitLabel(.search)
                .focused($searchFocused)
                .autocorrectionDisabled()
                .textInputAutocapitalization(.never)
                .onSubmit { Task { await model.submitSearch() } }
                .accessibilityIdentifier("siteSearch")
            if !model.searchText.isEmpty {
                Button {
                    model.searchText = ""
                    Task { await model.submitSearch() }
                } label: { LineIcon(name: .x, size: 14, stroke: 2, color: Theme.muted) }
                .accessibilityLabel("Clear search")
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 11)
        .background(Capsule().fill(Theme.surface).overlay(Capsule().stroke(Theme.border, lineWidth: 1)))
        .uiProbe("siteSearch")
    }

    /// ONE ROW, scrolling sideways, like Handy and the sites themselves. It used to be a wrapped grid of four rows under a "My Interests"
    /// heading, which pushed the results off the screen. The chosen chip is scrolled into view, so one picked far to the right is not
    /// hidden.
    private var interests: some View {
        ScrollViewReader { proxy in
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(model.chips) { c in
                        SiteChipButton(title: c.title, selected: model.selectedChip == c.id && model.submittedSearch.isEmpty) {
                            Task { await model.select(chip: c.id) }
                        }
                        .id(c.id)
                        .accessibilityIdentifier("siteChip-\(c.id)")
                        .uiProbe("siteChip-\(c.id)")
                    }
                }
                .padding(.horizontal, Theme.pad)
            }
            .padding(.horizontal, -Theme.pad)
            .onAppear { scrollToSelected(proxy, animated: false) }
            .onChange(of: model.selectedChip) { _, _ in scrollToSelected(proxy, animated: true) }
            .onChange(of: model.chips.count) { _, _ in scrollToSelected(proxy, animated: false) }
        }
        .uiProbe("siteChipRow")
    }

    private func scrollToSelected(_ proxy: ScrollViewProxy, animated: Bool) {
        guard let id = model.selectedChip, model.submittedSearch.isEmpty else { return }
        if animated { withAnimation(.easeOut(duration: 0.2)) { proxy.scrollTo(id, anchor: .center) } } else { proxy.scrollTo(id, anchor: .center) }
    }

    /// The two quick chips that are PrinterPilot's edge over Handy, "Mine" when the session works, then Sort and Filters.
    private var controls: some View {
        HStack(spacing: 8) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    if model.showsOnMyPrinters {
                        SiteChipButton(title: "On my printers", icon: .printer,
                                       selected: model.filters.onMyPrinters(model.schema, mine: model.myPrinters)) {
                            Task { await model.toggleOnMyPrinters() }
                        }
                        .uiProbe("siteQuickPrinters")
                    }
                    if model.showsReadyFile {
                        SiteChipButton(title: "Ready-made file", icon: .printer, selected: model.filters.hasReadyFile(model.schema)) {
                            Task { await model.toggleReadyFile() }
                        }
                        .uiProbe("siteQuickReadyFile")
                    }
                    if model.showsMyFilament {
                        SiteChipButton(title: "My filament", icon: .layers, selected: model.filters.usesMyFilament(model.schema)) {
                            Task { await model.toggleMyFilament() }
                        }
                        .uiProbe("siteQuickFilament")
                    }
                    if model.showsMine {
                        Menu {
                            ForEach(SiteMineKind.allCases) { k in
                                Button(k.title) { Task { await model.show(mine: k) } }
                            }
                            if model.mine != nil { Button("Back to everything") { Task { await model.show(mine: nil) } } }
                        } label: {
                            SiteChipLabel(title: model.mine.map { "Mine: \($0.title)" } ?? "Mine", icon: .eye, selected: model.mine != nil)
                        }
                        .uiProbe("siteMine")
                    }
                }
            }
            // ICONS, NOT WORDS: with words the two buttons squeezed the quick chips to "My fil" on Printables.
            Button { sorting = true } label: {
                Image(systemName: "arrow.up.arrow.down").font(.system(size: 14, weight: .semibold))
                    .foregroundStyle(model.sort == nil ? Theme.text : Theme.mark)
                    .frame(width: 36, height: 36)
                    .background(Circle().fill(Theme.surface).overlay(Circle().stroke(Theme.border, lineWidth: 1)))
            }
            .buttonStyle(.plain)
            .disabled(model.sorts.isEmpty)
            .accessibilityLabel("Sort: \(model.sorts.first { $0.id == model.sort }?.title ?? "site default")")
            .accessibilityIdentifier("siteSort")
            .uiProbe("siteSort")
            Button { filtering = true } label: {
                Image(systemName: "line.3.horizontal.decrease").font(.system(size: 14, weight: .semibold))
                    .foregroundStyle(model.filterCount > 0 ? Theme.mark : Theme.text)
                    .frame(width: 36, height: 36)
                    .background(Circle().fill(Theme.surface).overlay(Circle().stroke(Theme.border, lineWidth: 1)))
                    .overlay(alignment: .topTrailing) {
                        if model.filterCount > 0 {
                            Text("\(model.filterCount)").font(.ppMicro).foregroundStyle(Theme.onMark)
                                .frame(minWidth: 16, minHeight: 16)
                                .background(Circle().fill(Theme.chip))
                                .offset(x: 4, y: -4)
                                .uiProbe("siteFilterBadge")
                        }
                    }
            }
            .buttonStyle(.plain)
            .disabled(model.schema.isEmpty)
            .accessibilityLabel(model.filterCount > 0 ? "Filters, \(model.filterCount) on" : "Filters")
            .accessibilityIdentifier("siteFilters")
            .uiProbe("siteFilters")
        }
    }

    // MARK: The grid

    @ViewBuilder private var content: some View {
        switch model.phase {
        case .loading where model.items.isEmpty:
            SiteSkeletonGrid().uiProbe("siteSkeleton")
        case .failed(let p), .offline(let p):
            if let kind = model.mine, p.needsSignIn {
                SiteMineSignIn(site: model.site, kind: kind) { Task { await session.askToSignIn(model.site); await model.show(mine: kind) } }
            } else {
                SiteProblemCard(problem: p, site: model.site, retry: { Task { await model.reload() } })
            }
            if !model.savedCopies.isEmpty {
                SectionLabel(model.phase == .offline(p) ? "Saved on this phone" : "Recently viewed")
                SiteCardGrid(cards: model.savedCopies, savedCopy: true)
            }
        default:
            // Above everything else in this branch, so an EMPTY folder still has a way back.
            if let open = model.openCollection {
                Button { Task { await model.closeCollection() } } label: {
                    Label("Collections: \(open.title)", systemImage: "chevron.left").font(.ppCaptionSemi)
                }
                .buttonStyle(.plain).foregroundStyle(Theme.markStrong)
                .frame(maxWidth: .infinity, alignment: .leading)
                .accessibilityIdentifier("siteCollectionBack").uiProbe("siteCollectionBack")
            }
            if model.minesAreFolders, !model.collections.isEmpty {
                SiteCollectionGrid(collections: model.collections) { c in Task { await model.open(collection: c) } }
            } else if model.items.isEmpty {
                if let kind = model.mine {
                    SiteMineEmpty(site: model.site, kind: kind, signedIn: model.knownSignedIn || model.mineAnswered, webURL: model.webURL) {
                        Task { await session.askToSignIn(model.site); await model.show(mine: kind) }
                    }
                } else {
                    SiteEmpty(site: model.site, searched: model.submittedSearch, webURL: model.webURL)
                }
            } else {
                SiteCardGrid(cards: model.items, savedCopy: false) { i in Task { await model.cardAppeared(at: i) } }
                if model.loadingMore {
                    HStack { Spacer(); ProgressView().tint(Theme.mark); Spacer() }.padding(.vertical, 8)
                } else if let more = model.moreProblem {
                    VStack(spacing: 8) {
                        Text(more).font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
                        Button("Try again") { Task { await model.retryMore() } }.font(.ppCaptionSemi)
                    }
                    .frame(maxWidth: .infinity)
                }
            }
        }
    }
}

// MARK: - Shared pieces

/// The grid of cards, two columns, used by the home, a designer's page and the saved copies.
///
/// A LONG PRESS on a card offers Add to list, Add to queue and Add to Library (`SiteCardActions`), the same three the model page
/// has, through the same page model. Nothing slices and nothing prints.
struct SiteCardGrid: View {
    let cards: [SiteCard]
    var savedCopy = false
    var appeared: ((Int) -> Void)? = nil
    @Environment(\.siteNav) private var nav
    @Environment(\.siteOpen) private var open
    @StateObject private var actions = SiteCardActions()

    private let columns = [GridItem(.flexible(), spacing: 10, alignment: .top), GridItem(.flexible(), spacing: 10, alignment: .top)]

    var body: some View {
        LazyVGrid(columns: columns, spacing: 10) {
            ForEach(Array(cards.enumerated()), id: \.element.id) { i, card in
                SiteLink(SiteRoute.model(card)) {
                    SiteCardView(card: card, savedCopy: savedCopy)
                }
                .buttonStyle(.plain)
                .contextMenu { if nav != nil { menu(card) } }
                .accessibilityIdentifier("siteCard-\(card.id)")
                .uiProbe("siteCard-\(card.id)")
                .onAppear { appeared?(i) }
            }
        }
        .overlay(alignment: .top) {
            if let busy = actions.busySentence {
                HStack(spacing: 8) { ProgressView().tint(Theme.mark); Text(busy).font(.ppCaption).foregroundStyle(Theme.text) }
                    .padding(.horizontal, 12).padding(.vertical, 8)
                    .background(Capsule().fill(.bar))
                    .uiProbe("siteCardBusy")
            }
        }
        .modifier(SiteListQueueSheets(list: subjectBinding(\.listSubject), queue: subjectBinding(\.queueSubject),
                                      hubProvider: nav?.hubProvider ?? { nil }))
        .alert("For personal prints only. Continue?", isPresented: Binding(
            get: { actions.current?.confirmingPersonalUse ?? false }, set: { actions.current?.confirmingPersonalUse = $0 })) {
            Button("Continue") { Task { await actions.current?.confirmPersonalUse() } }
            Button("Cancel", role: .cancel) {}
        } message: {
            let p = actions.current?.page
            Text(p?.licence?.note ?? "\(p?.designer?.name ?? "The designer") does not allow commercial use of this model.")
        }
        .alert(actions.current?.actionProblem?.sentence ?? "", isPresented: Binding(
            get: { actions.current?.actionProblem != nil }, set: { if !$0 { actions.current?.actionProblem = nil } })) {
            if let m = actions.current, let p = m.actionProblem {
                Button("Open on \(m.site.title)") { open?(.web(m.site, p.webURL)) }
            }
            Button("OK", role: .cancel) {}
        }
        .alert("In your Library", isPresented: Binding(
            get: { actions.destination == .library && actions.current?.addedToLibrary != nil },
            set: { if !$0 { actions.current?.addedToLibrary = nil } })) {
            Button("Open in Make") {
                Task {
                    guard let m = actions.current else { return }
                    await m.openAddedInMake()
                    if let h = m.handoff { nav?.onSendToMake(h) }
                }
            }
            Button("OK", role: .cancel) {}
        } message: { Text(actions.current?.addedToLibrary?.name ?? "") }
    }

    @ViewBuilder private func menu(_ card: SiteCard) -> some View {
        Button { run(card, .list) } label: { Label("Add to list", systemImage: "text.badge.plus") }
            .accessibilityIdentifier("siteCardAddToList-\(card.id)")
        Button { run(card, .queue) } label: { Label("Add to queue", systemImage: "list.number") }
            .accessibilityIdentifier("siteCardAddToQueue-\(card.id)")
        Button { run(card, .library) } label: { Label("Add to Library", systemImage: "tray.and.arrow.down") }
            .accessibilityIdentifier("siteCardAddToLibrary-\(card.id)")
    }

    private func run(_ card: SiteCard, _ d: SiteModelPageModel.Destination) {
        guard let nav else { return }
        Task { await actions.run(card, d, session: nav.session, overview: nav.overview()) }
    }

    private func subjectBinding(_ key: ReferenceWritableKeyPath<SiteModelPageModel, ListSubject?>) -> Binding<ListSubject?> {
        Binding(get: { actions.current?[keyPath: key] }, set: { actions.current?[keyPath: key] = $0 })
    }
}

struct SiteCardView: View {
    let card: SiteCard
    var savedCopy = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // `opens: false`: THE WHOLE CARD IS THE TAP. The card sits inside a `SiteLink` button, and a picture that opens full
            // screen puts its own tap gesture over two thirds of the card, so tapping a model's photo did not open the model
            // (`testPrintThisFromANativeSitePopsBackAndOpensTheAdaptSheet`). The model page's own gallery opens.
            Color.clear
                .aspectRatio(1, contentMode: .fit)
                .overlay(SiteImageView(url: card.image, opens: false))
                .clipped()
                .overlay(alignment: .topLeading) { badges }
                .overlay(alignment: .bottomLeading) {
                    if card.fits?.isEmpty == false {
                        SiteBadge(text: "Fits your printers", systemImage: "checkmark").padding(6).uiProbe("siteCardFits-\(card.id)")
                    }
                }
            VStack(alignment: .leading, spacing: 8) {
                Text(card.title)
                    .font(.ppBodyMedium)
                    .foregroundStyle(Theme.text)
                    .lineLimit(2, reservesSpace: true)
                    .multilineTextAlignment(.leading)
                HStack(spacing: 6) {
                    SiteAvatar(url: card.designer?.avatar, name: card.designer?.name ?? "", size: 18, opens: false)
                    Text(card.designer?.name ?? "").font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1)
                    Spacer(minLength: 4)
                    if let likes = card.likes {
                        Image(systemName: "hand.thumbsup").font(.system(size: 11, weight: .semibold)).foregroundStyle(Theme.muted)
                        Text(SiteCount.short(likes)).font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1).fixedSize()
                    }
                }
            }
            .padding(10)
        }
        .background(Theme.surface)
        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Theme.border, lineWidth: 1))
        .contentShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(card.title), by \(card.designer?.name ?? "unknown"), \(card.likes ?? 0) likes")
    }

    @ViewBuilder private var badges: some View {
        HStack(spacing: 4) {
            if savedCopy { SiteBadge(text: "Saved copy", systemImage: "arrow.down.circle") }
            if card.badges?.contains("featured") == true { SiteBadge(text: "Featured", systemImage: "star.fill") }
            if card.multicolour == true { SiteBadge(text: nil, systemImage: "paintpalette.fill") }
            if card.paid == true { SiteBadge(text: "Paid", systemImage: nil) }
        }
        .padding(6)
    }
}

struct SiteBadge: View {
    let text: String?
    let systemImage: String?
    var body: some View {
        HStack(spacing: 3) {
            if let systemImage { Image(systemName: systemImage).font(.system(size: 9, weight: .bold)) }
            if let text { Text(text).font(.ppMicro) }
        }
        .foregroundStyle(.white)
        .padding(.horizontal, 6).padding(.vertical, 4)
        .background(Capsule().fill(Color.black.opacity(0.55)))
    }
}

struct SiteAvatar: View {
    let url: String?
    let name: String
    var size: CGFloat = 18
    /// False inside anything tappable (a card, the designer link): the picture's own tap would steal the row's.
    var opens = true
    var body: some View {
        Group {
            if let url, !url.isEmpty {
                SiteImageView(url: url, maxPixel: size * 3, opens: opens)
            } else {
                Theme.tintMark.overlay(Text(String(name.prefix(1)).uppercased()).font(.pp(.semibold, size * 0.5)).foregroundStyle(Theme.markStrong))
            }
        }
        .frame(width: size, height: size)
        .clipShape(Circle())
    }
}

struct SiteChipLabel: View {
    let title: String
    var icon: IconName? = nil
    let selected: Bool
    var body: some View {
        HStack(spacing: 5) {
            if let icon { LineIcon(name: icon, size: 13, stroke: 2, color: selected ? Theme.mark : Theme.muted) }
            Text(title).font(.ppCaptionSemi).foregroundStyle(selected ? Theme.mark : Theme.text)
        }
        .padding(.horizontal, 12).padding(.vertical, 8)
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(selected ? Theme.tintMark : Theme.surface)
                .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).stroke(selected ? Theme.mark : Theme.border, lineWidth: 1))
        )
    }
}

struct SiteChipButton: View {
    let title: String
    var icon: IconName? = nil
    let selected: Bool
    let action: () -> Void
    var body: some View {
        Button(action: action) { SiteChipLabel(title: title, icon: icon, selected: selected) }
            .buttonStyle(.plain)
            .accessibilityAddTraits(selected ? .isSelected : [])
    }
}

struct SiteNote: View {
    let text: String
    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: "info.circle").foregroundStyle(Theme.markStrong)
            Text(text).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Theme.tintMark))
    }
}

/// A refusal: one sentence, and the same page on the website. Never a dead end.
struct SiteProblemCard: View {
    let problem: SiteProblem
    let site: ModelSite
    var retry: (() -> Void)? = nil
    var body: some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 12) {
                Text(problem.sentence).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                    .uiProbe("siteProblem")
                HStack(spacing: 10) {
                    SiteLink(SiteRoute.web(site, problem.webURL)) {
                        Text("Open on \(site.title)").font(.ppCaptionSemi)
                    }
                    .buttonStyle(AppButtonStyle(fill: Theme.chip, ink: Theme.onMark, fullWidth: false, compact: true))
                    .uiProbe("siteProblemOpenWeb")
                    if let retry { Button("Try again", action: retry).ppSmall() }
                }
            }
        }
    }
}

struct SiteEmpty: View {
    let site: ModelSite
    let searched: String
    let webURL: URL
    var body: some View {
        SiteProblemCard(problem: SiteProblem(sentence: searched.isEmpty
                                                ? "Nothing here with these filters. Try fewer filters, or look on \(site.title)."
                                                : "Nothing on \(site.title) matched \u{201C}\(searched)\u{201D} with these filters.",
                                             webURL: webURL), site: site)
    }
}

/// "Mine: Collections" and the rest, when the site wants the customer signed in. Never "nothing here": a signed-out session is
/// not an empty collection. The button opens the SITE'S OWN sign-in page; PrinterPilot never sees a password.
struct SiteMineSignIn: View {
    let site: ModelSite
    let kind: SiteMineKind
    let signIn: () -> Void
    static func sentence(site: ModelSite, kind: SiteMineKind) -> String { "Sign in to \(site.title) to see your \(kind.title.lowercased())." }
    var body: some View {
        VStack(spacing: 12) {
            Text(Self.sentence(site: site, kind: kind)).font(.ppBody).foregroundStyle(Theme.text).multilineTextAlignment(.center)
            Button("Sign in to \(site.title)", action: signIn).buttonStyle(AppButtonStyle(fill: Theme.chip, ink: Theme.onMark, fullWidth: false))
                .accessibilityIdentifier("siteMineSignIn")
        }
        .frame(maxWidth: .infinity)
        .padding(16)
        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.surface))
        .uiProbe("siteMineSignIn")
    }
}

/// A "Mine" list that came back with nothing. Said as what it can honestly be: empty (the hub has seen him signed in) or
/// possibly just signed out (it has not), with the sign-in button in that case.
struct SiteMineEmpty: View {
    let site: ModelSite
    let kind: SiteMineKind
    let signedIn: Bool
    let webURL: URL
    let signIn: () -> Void
    var body: some View {
        if signedIn {
            SiteProblemCard(problem: SiteProblem(sentence: "Nothing in your \(kind.title.lowercased()) on \(site.title) yet.", webURL: webURL), site: site)
        } else {
            SiteMineSignIn(site: site, kind: kind, signIn: signIn)
        }
    }
}

/// MakerWorld "Mine: Collections": his folders, each with its cover, name and how many models it holds. Tapping one lists its models.
struct SiteCollectionGrid: View {
    let collections: [SiteCollection]
    let open: (SiteCollection) -> Void
    private let columns = [GridItem(.flexible(), spacing: 10, alignment: .top), GridItem(.flexible(), spacing: 10, alignment: .top)]

    var body: some View {
        LazyVGrid(columns: columns, spacing: 10) {
            ForEach(collections) { c in
                Button { open(c) } label: { SiteCollectionCard(collection: c) }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("siteCollection-\(c.id)")
                    .uiProbe("siteCollection-\(c.id)")
            }
        }
    }
}

struct SiteCollectionCard: View {
    let collection: SiteCollection
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Color.clear
                .aspectRatio(1, contentMode: .fit)
                .overlay(SiteImageView(url: collection.image, opens: false))
                .clipped()
                .overlay(alignment: .topLeading) {
                    if collection.private == true { SiteBadge(text: "Private", systemImage: "lock.fill").padding(6) }
                }
            VStack(alignment: .leading, spacing: 4) {
                Text(collection.title).font(.ppBodyMedium).foregroundStyle(Theme.text)
                    .lineLimit(2, reservesSpace: true).multilineTextAlignment(.leading)
                if let line = collection.countLine { Text(line).font(.ppCaption).foregroundStyle(Theme.muted) }
            }
            .padding(10)
        }
        .background(Theme.surface)
        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Theme.border, lineWidth: 1))
        .contentShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(collection.title), \(collection.countLine ?? "")")
    }
}

struct SiteSkeletonGrid: View {
    var body: some View {
        LazyVGrid(columns: [GridItem(.flexible(), spacing: 10), GridItem(.flexible(), spacing: 10)], spacing: 10) {
            ForEach(0..<6, id: \.self) { _ in
                VStack(alignment: .leading, spacing: 0) {
                    Shimmer().aspectRatio(1, contentMode: .fit)
                    VStack(alignment: .leading, spacing: 6) {
                        Shimmer().frame(height: 12).clipShape(Capsule())
                        Shimmer().frame(width: 90, height: 12).clipShape(Capsule())
                        Shimmer().frame(width: 60, height: 10).clipShape(Capsule())
                    }
                    .padding(10)
                }
                .background(Theme.surface)
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            }
        }
        .accessibilityLabel("Loading")
    }
}

struct SiteSortSheet: View {
    let sorts: [SiteSort]
    let selected: String?
    let choose: (String) -> Void
    var body: some View {
        VStack(spacing: 0) {
            Text("Sort by").font(.ppHeadline).frame(maxWidth: .infinity, alignment: .leading).padding(Theme.pad)
            Divider()
            ForEach(sorts) { s in
                Button { choose(s.id) } label: {
                    Text(s.title)
                        .font(s.id == selected ? .ppHeadline : .ppBody)
                        .foregroundStyle(s.id == selected ? Theme.mark : Theme.text)
                        .frame(maxWidth: .infinity, minHeight: 55)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(s.id == selected ? .isSelected : [])
                .uiProbe("siteSortOption-\(s.id)")
                Divider().padding(.horizontal, Theme.pad)
            }
            Spacer(minLength: 0)
        }
    }
}

// MARK: - Navigation and the sign-in sheet, shared by every site screen

/// What every site screen needs to push the next one. Carried in the environment from the home down.
///
/// STATE-DRIVEN, NOT VALUE-BASED, ON PURPOSE. These screens are themselves pushed by Make's `navigationDestination(item:)`,
/// and `NavigationLink(value:)` taps from inside them did nothing on the simulator (measured: the card tapped, the stack
/// never moved). Each screen therefore owns its own `navigationDestination(item:)` (`SiteRouteHost`), the same shape Make
/// uses to push the home, and a `SiteLink` sets it.
struct SiteNavContext {
    let session: SiteSession
    let overview: () -> SitesOverview?
    let hubProvider: () -> HubAPI?
    let onSendToMake: (SiteBrowserModel.Handoff) -> Void
    /// True under `SiteHomeView`, whose `onSendToMake` (Make's) closes the WHOLE site stack itself and then opens the model page.
    /// A browser in that stack must not also close itself after the hand-over: its own close landed after Make had opened the
    /// model page and closed THAT instead, so a download from the in-app browser ended on Make's home with the model page gone
    /// (UX sweep, 15-). "Print this" on a site's model page never closed itself, and always landed.
    var handoffClosesTheSiteScreens: Bool = false

    /// Whether a browser pushed in this context closes itself once it has handed a model over.
    var browserClosesItselfAfterHandoff: Bool { !handoffClosesTheSiteScreens }

    /// The context `SiteHomeView` gives its screens: its creator (Make) closes the whole site stack on a hand-over.
    static func underSiteHome(session: SiteSession, overview: @escaping () -> SitesOverview?, hubProvider: @escaping () -> HubAPI?,
                              onSendToMake: @escaping (SiteBrowserModel.Handoff) -> Void) -> SiteNavContext {
        SiteNavContext(session: session, overview: overview, hubProvider: hubProvider, onSendToMake: onSendToMake,
                       handoffClosesTheSiteScreens: true)
    }
}

private struct SiteNavKey: EnvironmentKey { static let defaultValue: SiteNavContext? = nil }
private struct SiteOpenKey: EnvironmentKey { static let defaultValue: ((SiteRoute) -> Void)? = nil }

extension EnvironmentValues {
    var siteNav: SiteNavContext? {
        get { self[SiteNavKey.self] }
        set { self[SiteNavKey.self] = newValue }
    }
    var siteOpen: ((SiteRoute) -> Void)? {
        get { self[SiteOpenKey.self] }
        set { self[SiteOpenKey.self] = newValue }
    }
}

/// Gives a site screen its own way to push the next screen.
struct SiteRouteHost: ViewModifier {
    @Environment(\.siteNav) private var nav
    @State private var route: SiteRoute?

    func body(content: Content) -> some View {
        content
            .environment(\.siteOpen, { route = $0 })
            .navigationDestination(item: $route) { r in
                if let nav { SiteRouteHost.destination(r, nav).environment(\.siteNav, nav) }
            }
    }

    @ViewBuilder static func destination(_ route: SiteRoute, _ nav: SiteNavContext) -> some View {
        switch route {
        case .model(let card):
            if let site = ModelSite(rawValue: card.site) {
                SiteModelView(site: site, card: card, session: nav.session, overview: nav.overview(), hubProvider: nav.hubProvider,
                              onSendToMake: nav.onSendToMake)
            }
        case .designer(let site, let person):
            SiteDesignerView(site: site, designer: person, session: nav.session)
        case .comments(let site, let id, let preview):
            SiteCommentsView(site: site, modelId: id, preview: preview, session: nav.session)
        case .web(let site, let url):
            SiteBrowserView(site: site, open: url, hubProvider: nav.hubProvider, clearsTabBar: true,
                            closesItselfAfterHandoff: nav.browserClosesItselfAfterHandoff, onSendToMake: nav.onSendToMake)
        }
    }
}

/// A tap that opens another site screen.
struct SiteLink<Label: View>: View {
    let route: SiteRoute
    @ViewBuilder let label: () -> Label
    @Environment(\.siteOpen) private var open

    init(_ route: SiteRoute, @ViewBuilder label: @escaping () -> Label) { self.route = route; self.label = label }

    var body: some View { Button { open?(route) } label: { label() } }
}

extension View {
    func siteSignInSheet(session: SiteSession, hubProvider: @escaping () -> HubAPI?,
                         onSendToMake: @escaping (SiteBrowserModel.Handoff) -> Void) -> some View {
        sheet(item: Binding(get: { session.signIn }, set: { if $0 == nil { session.signInClosed() } }),
              onDismiss: { session.signInClosed() }) { req in
            SiteSignInSheet(site: req.site, hubProvider: hubProvider, onDone: { session.signInClosed() }, onSendToMake: onSendToMake)
        }
    }
}

/// The site's OWN sign-in page, for a request the site refused. The customer signs in on the real page; this app never sees
/// the password. A bot check shows as the page it is, for them to answer. Closing the sheet tries the request once more.
struct SiteSignInSheet: View {
    let site: ModelSite
    let hubProvider: () -> HubAPI?
    let onDone: () -> Void
    let onSendToMake: (SiteBrowserModel.Handoff) -> Void

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                Text("Sign in to \(site.title) to download. PrinterPilot never sees your password.")
                    .font(.ppCaption).foregroundStyle(Theme.text)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, Theme.pad).padding(.vertical, 10)
                    .background(Theme.tintMark)
                    .uiProbe("siteSignInHeader")
                SiteBrowserView(site: site, open: site.signInURL, hubProvider: hubProvider, onSendToMake: { h in
                    onDone()
                    onSendToMake(h)
                })
            }
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done", action: onDone).accessibilityIdentifier("siteSignInDone")
                }
            }
        }
    }
}

/// WHEN THE SCROLLING CHROME APPEARS. Pure, so the thresholds are tested rather than looked at.
enum SiteScrollChrome {
    /// "Back to top" after about one screen of results has gone past.
    static func showsBackToTop(offset: CGFloat, viewHeight: CGFloat) -> Bool { offset > max(viewHeight, 400) * 0.9 }
    /// The header gets its blurred material as soon as anything can be under it.
    static func headerNeedsMaterial(offset: CGFloat) -> Bool { offset > 12 }
}
