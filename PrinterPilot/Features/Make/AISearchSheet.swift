import SwiftUI

/// AI search.
///
/// THE LABEL IS EARNED OR IT IS NOT SHOWN. The words "AI picked these" appear only on the `.shortlist` phase, which the
/// model reaches only when the Mac's AI returned picks. Every other outcome is `.keyword` (the Mac's own index searched by keyword) or `.plain`: the two-tab results from both
/// sites with a sentence on top saying why the AI did not choose. See `AISearch.swift`.
///
/// TWO STAGES. The first list is a varied spread with how each differs; "More like this" on one result asks for a tight set near it, and
/// the first list stays on screen while that is prepared. Opening a result goes to its own page on its own site, which is where a site's
/// bot check, if any, is shown to the customer as the page it is.
struct AISearchSheet: View {
    @Environment(\.dismiss) private var dismiss
    @StateObject private var model: AISearchModel
    let hubProvider: () -> HubAPI?
    let onSendToMake: (SiteBrowserModel.Handoff) -> Void
    @State private var draft = ""
    @State private var opening: OpenLink?
    /// "See everything": the plain results for the customer's own words, chosen by them.
    @State private var everything: PlainResults?

    struct OpenLink: Identifiable {
        let site: ModelSite
        let url: URL
        var id: String { url.absoluteString }
    }

    /// Words on the row and under it, kept here so a test can pin them.
    static let title = "AI search"
    static let subtitle = "Describe what you want and let AI curate a shortlist for you to review"

    init(hubProvider: @escaping () -> HubAPI?, onSendToMake: @escaping (SiteBrowserModel.Handoff) -> Void) {
        self.hubProvider = hubProvider
        self.onSendToMake = onSendToMake
        _model = StateObject(wrappedValue: AISearchModel(hubProvider: hubProvider))
    }

    var body: some View {
        Group {
            if let plain = everything {
                SearchBothSheet(terms: plain.terms, notice: nil, onSendToMake: onSendToMake)
            } else if case .plain(let plain) = model.phase {
                SearchBothSheet(terms: plain.terms, notice: Self.plainNotice(plain.reason), onSendToMake: onSendToMake)
            } else {
                NavigationStack {
                    content
                        .padding(Theme.pad)
                        .ppScreen()
                        .navigationTitle(Self.title)
                        .navigationBarTitleDisplayMode(.inline)
                        .toolbar {
                            ToolbarItem(placement: .cancellationAction) {
                                Button("Close") { dismiss() }.accessibilityIdentifier("aiSearchClose")
                            }
                        }
                }
            }
        }
        .onDisappear { model.cancel() }
        .task { await model.loadPast() }
        .onChange(of: model.phase) { _, new in if new == .idle { Task { await model.loadPast() } } }
        .sheet(item: $opening) { link in
            // The site page has no navigation container of its own now, so this sheet gives it one and a way out.
            NavigationStack {
                SiteBrowserView(site: link.site, open: link.url, hubProvider: hubProvider,
                                onSendToMake: { onSendToMake($0); dismiss() })
                    .toolbar {
                        ToolbarItem(placement: .cancellationAction) {
                            Button("Close") { opening = nil }.accessibilityIdentifier("aiSearchSiteClose")
                        }
                    }
            }
        }
    }

    /// What sits above the plain results when the AI did not choose. Says it did not, and why.
    static func plainNotice(_ reason: String) -> String {
        "AI search could not choose a shortlist. \(reason) These are the plain results from both sites."
    }

    /// "MakerWorld", "MakerWorld and Printables": the raw site names from the hub, in words.
    static func siteList(_ raw: [String]) -> String {
        let names = raw.map { ModelSite(rawValue: $0)?.title ?? $0 }
        return names.count <= 1 ? (names.first ?? "") : names.dropLast().joined(separator: ", ") + " and " + names.last!
    }

    /// What sits above the index results when the AI did not choose. Says it did not and why, that nobody picked these, which
    /// words were searched, and which sites the index actually holds, so it never implies a site was searched that was not.
    static func keywordNotice(_ k: KeywordResults) -> String {
        let words = k.terms.joined(separator: ", ")
        let held = siteList(k.searched)
        let missing = siteList(ModelSite.aiSearched.map(\.rawValue).filter { !k.searched.contains($0) })
        var s = "AI search could not choose a shortlist. \(k.reason)"
        if k.items.isEmpty {
            s += k.terms.isEmpty
                ? " There were no search words in that to look up in the index on your Mac."
                : " I looked in the index on your Mac for \(words) and found nothing."
        } else {
            s += " These are plain keyword matches for \(words) from the index on your Mac, not an AI shortlist."
        }
        if k.searched.isEmpty { return s }
        s += missing.isEmpty ? " The index covers \(held)." : " The index only covers \(held) so far, so \(missing) was not searched."
        return s
    }

    private func keywordView(_ k: KeywordResults) -> some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 10) {
                Text(Self.keywordNotice(k))
                    .font(.ppCaption).foregroundStyle(Theme.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("aiSearchKeywordNotice")
                ForEach(k.items) { item in
                    resultRow(item, moreLikeThis: false)
                }
                Button(k.items.isEmpty ? "Search both sites directly" : "Also search both sites directly") {
                    everything = PlainResults(terms: k.terms.isEmpty ? draft : k.terms.joined(separator: " "), reason: "")
                }
                .ppSecondary()
                .accessibilityIdentifier("aiSearchKeywordSites")
                Button("Search again") { model.reset() }
                    .ppSecondary()
                    .accessibilityIdentifier("aiSearchAgain")
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("aiSearchKeywordResults")
    }

    @ViewBuilder private var content: some View {
        switch model.phase {
        case .idle, .plain: input
        case .keyword(let k): keywordView(k)
        case .working(let stage): working(stage)
        case .spread(let spread): spreadView(spread)
        case .close(let spread, let close): closeView(spread, close)
        case .live(let live): liveView(live)
        }
    }

    private var input: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(Self.subtitle + ".")
                .font(.ppBody).foregroundStyle(Theme.muted)
            TextField("For example: a bendy dragon for my desk", text: $draft, axis: .vertical)
                .lineLimit(2...5)
                .font(.ppBody)
                .padding(.horizontal, 14).padding(.vertical, 12)
                .background(RoundedRectangle(cornerRadius: 18).fill(Theme.chartSurface))
                .accessibilityIdentifier("aiSearchField")
            Button("Find") { model.start(draft) }
                .ppPrimary()
                .disabled(AISearchModel.cleaned(draft) == nil)
                .accessibilityIdentifier("aiSearchGo")
            if let problem = model.pastProblem {
                Text(problem).font(.ppCaption).foregroundStyle(Theme.muted).accessibilityIdentifier("aiSearchPastProblem")
            }
            recent
            Spacer(minLength: 0)
        }
    }

    /// "Recent searches": every past search the Mac kept, so closing the sheet by mistake never loses a result.
    @ViewBuilder private var recent: some View {
        if !model.past.isEmpty {
            Text("Recent searches").font(.ppBodyMedium).padding(.top, 6)
            List {
                ForEach(model.past) { p in
                    Button { model.openPast(p.id) } label: {
                        HStack(spacing: 10) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(p.description).font(.ppBody).foregroundStyle(Theme.text).lineLimit(2)
                                Text(Self.pastSubtitle(p)).font(.ppCaption).foregroundStyle(Theme.muted)
                            }
                            Spacer(minLength: 0)
                            if model.openingPast == p.id { ProgressView() }
                        }
                    }
                    .listRowBackground(Color.clear)
                    .swipeActions { Button("Delete", role: .destructive) { model.deletePast(p.id) } }
                }
            }
            .listStyle(.plain).scrollContentBackground(.hidden)
            .accessibilityIdentifier("aiSearchRecent")
        }
    }

    /// "3 finds · 2 hours ago", and "so far" when the run was cut short.
    static func pastSubtitle(_ p: AISearchPast, now: Date = Date()) -> String {
        let f = RelativeDateTimeFormatter()
        f.unitsStyle = .full
        let when = f.localizedString(for: p.startedAt, relativeTo: now)
        let n = "\(p.findCount) \(p.findCount == 1 ? "find" : "finds")\(p.finished ? "" : " so far")"
        return "\(n) · \(when)"
    }

    private func working(_ stage: String) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 10) {
                ProgressView()
                Text(stage).font(.ppBody).foregroundStyle(Theme.muted)
            }
            .accessibilityElement(children: .combine)
            .accessibilityIdentifier("aiSearchStage")
            Button("Cancel") { model.reset() }
                .ppSecondary()
                .accessibilityIdentifier("aiSearchCancel")
            Spacer(minLength: 0)
        }
    }

    private func spreadView(_ spread: AISearchSpread) -> some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 10) {
                Text("AI picked these")
                    .font(.ppBodyMedium)
                    .accessibilityIdentifier("aiSearchPickedLabel")
                if !spread.overview.isEmpty {
                    Text(spread.overview).font(.ppBody).foregroundStyle(Theme.text)
                        .accessibilityIdentifier("aiSearchOverview")
                }
                if !spread.question.isEmpty {
                    Text(spread.question).font(.ppBodyMedium).foregroundStyle(Theme.markStrong)
                        .accessibilityIdentifier("aiSearchQuestion")
                    Button("Describe it again") { draft = spread.description; model.reset() }
                        .ppSecondary()
                        .accessibilityIdentifier("aiSearchRefine")
                }
                Text("They differ on purpose, so you can see which direction you like. Tap one to open it, or ask for more like it.")
                    .font(.ppCaption).foregroundStyle(Theme.muted)
                if let t = model.closingTitle {
                    HStack(spacing: 10) {
                        ProgressView()
                        Text("Finding ones close to “\(t)”…").font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    .accessibilityElement(children: .combine)
                    .accessibilityIdentifier("aiSearchClosing")
                }
                if let problem = model.closeProblem {
                    Text(problem).font(.ppCaption).foregroundStyle(Theme.muted)
                        .accessibilityIdentifier("aiSearchCloseProblem")
                }
                ForEach(spread.items) { item in
                    resultRow(item, moreLikeThis: true)
                }
                footer
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("aiSearchShortlist")
    }


    /// The streamed search. Finds appear as the hub judges them under a headline that says whether more may still come; the
    /// hub's final pick, when it arrives, goes above them. Every word of the state is `AISearchLive`'s, so a test pins it.
    private func liveView(_ live: AISearchLive) -> some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 10) {
                if case .failed = live.stage {
                    Text(live.headline).font(.ppBody).foregroundStyle(Theme.text)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("aiSearchFailure")
                } else {
                    HStack(spacing: 10) {
                        if live.showsSpinner { ProgressView() }
                        Text(live.headline).font(.ppBodyMedium).foregroundStyle(Theme.text)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .accessibilityElement(children: .combine)
                    .accessibilityIdentifier(live.showsSpinner ? "aiSearchStillLooking" : "aiSearchFinished")
                }
                if let note = live.allAtOnceSentence {
                    Text(note).font(.ppCaption).foregroundStyle(Theme.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("aiSearchAllAtOnce")
                }
                ForEach(live.siteSentences, id: \.self) { sentence in
                    Text(sentence).font(.ppCaption).foregroundStyle(Theme.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("aiSearchSiteProblem")
                }
                if let w = live.unjudgedSentence {
                    Text(w).font(.ppCaption).foregroundStyle(Theme.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("aiSearchUnjudged")
                }
                if live.showsSpinner {
                    Button(live.stopLabel) { model.stop() }
                        .ppSecondary()
                        .accessibilityIdentifier("aiSearchCancel")
                }
                if let s = live.summary {
                    if !s.overview.isEmpty {
                        Text(s.overview).font(.ppBody).foregroundStyle(Theme.text)
                            .accessibilityIdentifier("aiSearchOverview")
                    }
                    ForEach(Array(s.picks.enumerated()), id: \.element.id) { n, item in
                        resultRow(item, moreLikeThis: !live.isRunning, rank: n + 1)
                    }
                }
                if !live.otherFinds.isEmpty {
                    Text(live.findsTitle).font(.ppBodyMedium).foregroundStyle(Theme.muted)
                        .accessibilityIdentifier("aiSearchFindsTitle")
                    ForEach(live.otherFinds) { item in
                        resultRow(item, moreLikeThis: !live.isRunning)
                    }
                }
                if let t = model.closingTitle {
                    HStack(spacing: 10) {
                        ProgressView()
                        Text("Finding ones close to “\(t)”…").font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    .accessibilityElement(children: .combine)
                    .accessibilityIdentifier("aiSearchClosing")
                }
                if let problem = model.closeProblem {
                    Text(problem).font(.ppCaption).foregroundStyle(Theme.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("aiSearchCloseProblem")
                }
                if let c = live.similar {
                    Text("Close to “\(c.chosen.title)”").font(.ppBodyMedium)
                        .accessibilityIdentifier("aiSearchCloseLabel")
                    if !c.overview.isEmpty { Text(c.overview).font(.ppBody).foregroundStyle(Theme.text) }
                    ForEach(c.items) { item in resultRow(item, moreLikeThis: false) }
                }
                if !live.showsSpinner { footer }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("aiSearchLive")
    }

    private func closeView(_ spread: AISearchSpread, _ close: AISearchClose) -> some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 10) {
                Text("AI picked these, close to “\(close.chosen.title)”")
                    .font(.ppBodyMedium)
                    .accessibilityIdentifier("aiSearchCloseLabel")
                if !close.overview.isEmpty {
                    Text(close.overview).font(.ppBody).foregroundStyle(Theme.text)
                        .accessibilityIdentifier("aiSearchCloseOverview")
                }
                ForEach(close.items) { item in
                    resultRow(item, moreLikeThis: false)
                }
                Button("Back to the first list") { model.backToSpread() }
                    .ppSecondary()
                    .accessibilityIdentifier("aiSearchBack")
                footer
            }
        }
    }

    private func resultRow(_ item: AISearchItem, moreLikeThis: Bool, rank: Int? = nil) -> some View {
        Card(padding: 12) {
            VStack(alignment: .leading, spacing: 6) {
                Button {
                    if let u = item.link { opening = OpenLink(site: item.modelSite, url: u) }
                } label: {
                  VStack(alignment: .leading, spacing: 8) {
                    // IMAGE-LED (from Bambu Handy): the picture is the top of the card and the words sit under it, because the
                    // customer decides by looking at the thing. See `AISearchResultImage`.
                    AISearchResultImage(urlString: item.thumbUrl, siteTitle: item.modelSite.title)
                    VStack(alignment: .leading, spacing: 4) {
                        Text((rank.map { "#\($0) · " } ?? "") + "\(item.modelSite.title.uppercased())" + (item.designer.map { $0.isEmpty ? "" : " · \($0)" } ?? ""))
                            .font(.ppCaption).foregroundStyle(Theme.muted)
                        Text(item.title).font(.ppBodyMedium).foregroundStyle(Theme.text)
                            .multilineTextAlignment(.leading)
                        if let d = item.direction, !d.isEmpty {
                            Text(d).font(.ppCaption).foregroundStyle(Theme.markStrong).multilineTextAlignment(.leading)
                        }
                        if let r = item.reason, !r.isEmpty {
                            Text(r).font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.leading)
                        }
                        if let f = item.figures { Text(f).font(.ppCaption).foregroundStyle(Theme.muted) }
                        if let t = item.timeNote, !t.isEmpty {
                            Text(t).font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.leading)
                                .accessibilityIdentifier("aiSearchTime-\(item.id)")
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                  }
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("aiSearchPick-\(item.id)")
                if moreLikeThis {
                    Button("More like this") { model.findSimilar(to: item) }
                        .ppSecondary()
                        .disabled(model.closingTitle != nil)
                        .accessibilityIdentifier("aiSearchSimilar-\(item.id)")
                }
            }
        }
    }

    private var footer: some View {
        VStack(alignment: .leading, spacing: 10) {
            Button("See everything on both sites") {
                everything = PlainResults(terms: SearchKeywords.terms(spreadDescription), reason: "")
            }
            .ppSecondary()
            .accessibilityIdentifier("aiSearchSeeAll")
            Button("Search again") { model.reset() }
                .ppSecondary()
                .accessibilityIdentifier("aiSearchAgain")
        }
    }

    private var spreadDescription: String {
        switch model.phase {
        case .spread(let s), .close(let s, _): return s.description
        case .live(let l): return l.description
        default: return draft
        }
    }
}


/// THE TOP OF A SEARCH RESULT: the site's own picture, full width, 160 pt tall (from Bambu Handy: a result is a card whose top is a
/// big picture and the numbers stay small underneath).
///
/// 160 pt, not 4:3 at full width: on a phone 4:3 would be about 255 pt tall and one result would fill the screen. The picture
/// is cropped to fill, as Handy's is.
///
/// WHILE IT LOADS the box keeps its 160 pt so the card does not jump when the picture arrives. IF THERE IS NO PICTURE (no
/// address, or the site's image would not load) the box COLLAPSES to a 44 pt strip that says so, so a result without a
/// picture is a slim, deliberate card, never a 160 pt hole and never a card that pushes its own words off the screen. The
/// picture is fetched without the hub's token (`RemoteThumbnail`).
struct AISearchResultImage: View {
    let urlString: String?
    let siteTitle: String
    /// Tests only: answers instead of the network.
    var fetch: ((URL) async -> Data?)? = nil

    enum Phase { case loading, shown, none }
    @State private var phase: Phase

    static let height: CGFloat = 160
    static let slimHeight: CGFloat = 44

    init(urlString: String?, siteTitle: String, fetch: ((URL) async -> Data?)? = nil) {
        self.urlString = urlString; self.siteTitle = siteTitle; self.fetch = fetch
        _phase = State(initialValue: (urlString ?? "").isEmpty ? .none : .loading)
    }

    var body: some View {
        RemoteThumbnail(urlString: urlString, onResult: { phase = $0 ? .shown : .none }, fetch: fetch)
            .frame(maxWidth: .infinity)
            .frame(height: phase == .none ? Self.slimHeight : Self.height)
            .overlay {
                if phase == .none {
                    ZStack {
                        Theme.chartSurface
                        HStack(spacing: 8) {
                            LineIcon(name: .workbench, size: 20, stroke: 1.5, color: Theme.muted.opacity(0.8))
                            Text("No picture from \(siteTitle)").font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                    }
                    .accessibilityIdentifier("aiSearchNoPicture")
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            .accessibilityHidden(true)
    }
}
