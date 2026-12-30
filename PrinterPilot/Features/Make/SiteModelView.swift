import ClaudeTabUI
import SwiftUI

/// One model, natively. Opens INSTANTLY on what the card already knew (picture, title, designer) while the rest loads.
///
/// THE LICENCE IS NEAR THE TOP AND CANNOT BE MISSED: a model whose designer forbids commercial use gets an amber banner, and the
/// same words come back as a question on Print this. "by <designer> on <site>" is always on screen.
struct SiteModelView: View {
    @StateObject private var model: SiteModelPageModel
    private let hubProvider: () -> HubAPI?
    private let onSendToMake: (SiteBrowserModel.Handoff) -> Void
    @State private var zoomAt: Int?
    @State private var descriptionOpen = false
    @State private var galleryIndex = 0

    init(site: ModelSite, card: SiteCard, session: SiteSession, overview: SitesOverview?, hubProvider: @escaping () -> HubAPI?,
         onSendToMake: @escaping (SiteBrowserModel.Handoff) -> Void) {
        _model = StateObject(wrappedValue: SiteModelPageModel(site: site, card: card, session: session, overview: overview))
        self.hubProvider = hubProvider
        self.onSendToMake = onSendToMake
    }

    /// For tests: a model already built.
    init(model: SiteModelPageModel, hubProvider: @escaping () -> HubAPI?, onSendToMake: @escaping (SiteBrowserModel.Handoff) -> Void) {
        _model = StateObject(wrappedValue: model)
        self.hubProvider = hubProvider
        self.onSendToMake = onSendToMake
    }

    private var page: SiteModelPage { model.page }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                gallery
                VStack(alignment: .leading, spacing: 14) {
                    Text(page.title).font(.ppTitle).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        .uiProbe("siteModelTitle")
                    // THE FIT BADGES SIT UNDER THE TITLE, ABOVE THE FOLD, on every phone: the sticky Print this bar must
                    // never cover the answer to "will it fit my printer" (pinned on an iPhone SE-size window by
                    // `testTheFitBadgesAreAboveTheStickyBarOnASmallPhone`).
                    fitsRow
                    fitsCount
                    designerRow
                    licence
                    stats
                    fitReasons
                    if model.isSavedCopy { SiteNote(text: "Saved copy: this is what the page said when you last opened it.").uiProbe("siteSavedCopy") }
                    if let p = model.problem, !model.isSavedCopy || p.offline == false {
                        SiteProblemCard(problem: p, site: model.site, retry: { Task { await model.load() } })
                    } else if !model.loaded {
                        HStack(spacing: 8) { ProgressView().tint(Theme.mark); Text("Loading the rest...").font(.ppCaption).foregroundStyle(Theme.muted) }
                    }
                    if let profiles = page.profiles, !profiles.isEmpty { profilesSection(profiles) }
                    if let files = page.files, !files.isEmpty { filesSection(files) }
                    if let blocks = page.description, !blocks.isEmpty { descriptionSection(blocks) }
                    if let comments = page.commentsPreview, !comments.isEmpty { commentsSection(comments) }
                    if let tags = page.tags, !tags.isEmpty {
                        FlowLayout(spacing: 6) { ForEach(tags, id: \.self) { Pill(text: "#\($0)", style: .outline) } }
                    }
                }
                .padding(Theme.pad)
            }
            .padding(.bottom, 12)
        }
        .ppScreen()
        .navigationTitle(model.site.title)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItemGroup(placement: .topBarTrailing) {
                ShareLink(item: model.webURL) { Image(systemName: "square.and.arrow.up") }
                    .accessibilityLabel("Share")
                SiteLink(SiteRoute.web(model.site, model.webURL)) { Image(systemName: "safari") }
                    .accessibilityLabel("Open in browser")
            }
        }
        .safeAreaInset(edge: .bottom) { bottomBar }
        .modifier(SiteListQueueSheets(list: $model.listSubject, queue: $model.queueSubject, hubProvider: hubProvider))
        .modifier(SiteRouteHost())
        .task { if !model.loaded { await model.load() } }
        .onChange(of: model.handoff?.id) { _, _ in if let h = model.handoff { onSendToMake(h) } }
        .alert("For personal prints only. Continue?", isPresented: $model.confirmingPersonalUse) {
            Button("Continue") { Task { await model.confirmPersonalUse() } }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text(page.licence?.note ?? "\(page.designer?.name ?? "The designer") does not allow commercial use of this model.")
        }
        .fullScreenCover(item: Binding(get: { zoomAt.map { ZoomTarget(index: $0) } }, set: { zoomAt = $0?.index })) { t in
            SiteZoomGallery(images: page.images ?? [], start: t.index) { zoomAt = nil }
        }
    }

    private struct ZoomTarget: Identifiable { var index: Int; var id: Int { index } }

    // MARK: Gallery

    private var gallery: some View {
        let images = page.images ?? []
        // Up to 340 pt, but never more than 38% of the screen, so a small phone still shows the title and fit badges above the sticky bar. A
        // fixed-size frame FIRST, the pictures as its overlay. `containerRelativeFrame(.vertical)` alone proposes no width, so a wide photo
        // widened the whole page past the screen (seen on the live hub: the title cut off left).
        return Color.clear
            .frame(maxWidth: .infinity)
            .containerRelativeFrame(.vertical) { h, _ in min(340, h * 0.38) }
            .overlay { galleryPictures(images) }
            .clipped()
            .uiProbe("siteGallery")
    }

    @ViewBuilder private func galleryPictures(_ images: [SiteImage]) -> some View {
        ZStack(alignment: .bottom) {
            if images.isEmpty {
                Theme.chartSurface
            } else {
                TabView(selection: $galleryIndex) {
                    ForEach(Array(images.enumerated()), id: \.offset) { i, img in
                        SiteImageView(url: img.url, maxPixel: 1200)
                            .contentShape(Rectangle())
                            .onTapGesture { zoomAt = i }
                            .tag(i)
                            .accessibilityLabel("Picture \(i + 1) of \(images.count). Tap to zoom.")
                    }
                }
                .tabViewStyle(.page(indexDisplayMode: images.count > 1 ? .always : .never))
            }
        }
    }

    private var designerRow: some View {
        HStack(spacing: 10) {
            if let d = page.designer {
                SiteLink(SiteRoute.designer(model.site, d)) {
                    HStack(spacing: 10) {
                        SiteAvatar(url: d.avatar, name: d.name, size: 32, opens: false)
                        VStack(alignment: .leading, spacing: 1) {
                            Text(d.name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                            Text("See their models").font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                        LineIcon(name: .chevron, size: 12, stroke: 2, color: Theme.muted)
                    }
                }
                .buttonStyle(.plain)
                .uiProbe("siteDesigner")
            }
            Spacer(minLength: 0)
        }
    }

    /// The licence, prominently. Amber when commercial use is not allowed; a quiet chip otherwise.
    @ViewBuilder private var licence: some View {
        VStack(alignment: .leading, spacing: 6) {
            if model.notForCommercialUse {
                HStack(alignment: .top, spacing: 10) {
                    LineIcon(name: .alert, size: 18, stroke: 2, color: Theme.text)
                    VStack(alignment: .leading, spacing: 3) {
                        Text("Not for commercial use").font(.ppHeadline).foregroundStyle(Theme.text)
                        Text([page.licence?.name, page.licence?.note].compactMap { $0 }.joined(separator: ". "))
                            .font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 0)
                }
                .padding(12)
                .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Theme.warning.opacity(0.28)))
                .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(Theme.warning, lineWidth: 1))
                .uiProbe("siteNCBanner")
            } else if let l = page.licence {
                HStack(spacing: 6) {
                    Image(systemName: "checkmark.seal").font(.system(size: 12, weight: .semibold)).foregroundStyle(Theme.success)
                    Text("Licence: \(l.code ?? l.name ?? "see the site")").font(.ppCaptionSemi).foregroundStyle(Theme.text)
                    if let note = l.note { Text(note).font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1) }
                }
                .padding(.horizontal, 10).padding(.vertical, 6)
                .background(Capsule().fill(Theme.tintMint))
                .uiProbe("siteLicenceChip")
            }
            Text(model.attribution).font(.ppCaption).foregroundStyle(Theme.muted).uiProbe("siteAttribution")
        }
    }

    /// "Fits your SV08 Max / U1 / A1": green with how many fit on the plate, red with the hub's reason, grey when unknown.
    @ViewBuilder private var fitsRow: some View {
        if let f = model.fits {
            switch SiteFitWords.fitsRow(site: model.site, fits: f, counted: model.measured != nil, settled: model.measureSettled) {
            case .pills:
                // One line per badge and wrapping, never scrolling sideways: a badge pushed off the right edge is as hidden as
                // one under the bar.
                FlowLayout(spacing: 6) {
                    ForEach(f.printers) { p in SiteFitBadge(fit: p, compact: true).uiProbe("siteFit-\(p.printerId)-\(p.verdict.rawValue)") }
                }
                .uiProbe("siteFits")
            case .note(let words):
                Text(words).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    .uiProbe("siteFitsUncounted")
            case .waiting:
                EmptyView()
            }
        } else if let note = model.fitsNote {
            Text(note).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                .uiProbe("siteFitsNote")
        } else if model.measuringFits {
            HStack(spacing: 6) {
                ProgressView().controlSize(.small).tint(Theme.mark)
                Text("Checking it fits your printers...").font(.ppCaption).foregroundStyle(Theme.muted)
            }
            .uiProbe("siteFitsMeasuring")
        }
    }

    /// "Fits 25 on the SV08 Max ..." under the pills: the same summary a Library file has, for a model that is NOT in the Library.
    /// The hub measured one of its files (`SiteModelPageModel.loadMeasured`); absent when it could not. `allowsPrepare: false`: no
    /// "Prepare N" here, because preparing is Print this's job and the licence question is asked there.
    @ViewBuilder private var fitsCount: some View {
        Group {
            if let m = model.measured {
                FitsSummaryView(path: m.path, name: m.name, allowsPrepare: false)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .uiProbe("siteFitsCount")
            }
        }
        // A different profile or file chosen with "Change" is measured afresh (the hub answers from its cache).
        .task(id: model.measureKey) { if model.loaded { await model.loadMeasured() } }
    }

    /// Why it does not fit, in the hub's own words, below the header (the badges up top are one line each).
    @ViewBuilder private var fitReasons: some View {
        let lines = SiteFitWords.reasons(model.fits?.printers ?? [])
        if !lines.isEmpty {
            VStack(alignment: .leading, spacing: 3) {
                ForEach(lines, id: \.self) { line in
                    Text(line).font(.ppCaption).foregroundStyle(Theme.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .accessibilityIdentifier("siteFitReasons")
        }
    }

    private var stats: some View {
        let s = page.stats
        return HStack(spacing: 16) {
            stat("hand.thumbsup", s?.likes, "likes")
            stat("arrow.down.circle", s?.downloads, "downloads")
            stat("printer", s?.prints ?? s?.makes, s?.prints != nil ? "prints" : "makes")
            if let r = s?.rating, r > 0 {
                HStack(spacing: 3) {
                    Image(systemName: "star.fill").font(.system(size: 11)).foregroundStyle(Theme.warning)
                    Text(String(format: "%.1f", r)).font(.ppCaptionSemi).foregroundStyle(Theme.text)
                }
            }
            Spacer(minLength: 0)
        }
    }

    @ViewBuilder private func stat(_ icon: String, _ n: Int?, _ label: String) -> some View {
        if let n {
            HStack(spacing: 3) {
                Image(systemName: icon).font(.system(size: 11, weight: .semibold)).foregroundStyle(Theme.muted)
                Text(SiteCount.short(n)).font(.ppCaptionSemi).foregroundStyle(Theme.text)
            }
            .accessibilityElement(children: .combine)
            .accessibilityLabel("\(n) \(label)")
        }
    }

    // MARK: Profiles and files

    private func profilesSection(_ profiles: [SiteProfile]) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            SectionLabel("Print profiles (\(profiles.count))")
            ForEach(profiles) { p in
                Button { model.chosen = .profile(p) } label: { profileRow(p) }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("siteProfile-\(p.id)")
                    .uiProbe("siteProfile-\(p.id)")
            }
        }
        .uiProbe("siteProfiles")
    }

    private func profileRow(_ p: SiteProfile) -> some View {
        let selected = model.choice?.id == p.id
        return Card(padding: 10, fill: selected ? Theme.tintMark : Theme.surface) {
            HStack(alignment: .top, spacing: 10) {
                SiteImageView(url: p.photo, maxPixel: 200, opens: false)  // inside the row's Button: the tap chooses the row
                    .frame(width: 64, height: 64)
                    .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                VStack(alignment: .leading, spacing: 5) {
                    Text(p.title ?? "Print profile").font(.ppBodyMedium).foregroundStyle(Theme.text).lineLimit(2)
                    Text(profileFacts(p)).font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(2)
                    FlowLayout(spacing: 6) {
                        ForEach(Array((p.colours ?? []).enumerated()), id: \.offset) { _, c in
                            Circle().fill(Color(hex: c.colour ?? Theme.unknownFilamentHex)).frame(width: 14, height: 14)
                                .overlay(Circle().stroke(Theme.border, lineWidth: 1))
                                .accessibilityLabel(c.material ?? "filament")
                        }
                        if p.needsAms == true { Pill(text: "Needs AMS", style: .outline) }
                        if let badge = SitePick.badge(for: p, printers: model.printers, filaments: model.filaments) {
                            Pill(text: badge, color: Theme.success, style: .tint)
                        }
                    }
                }
                Spacer(minLength: 0)
                if selected { Image(systemName: "checkmark.circle.fill").foregroundStyle(Theme.markStrong) }
            }
        }
    }

    private func profileFacts(_ p: SiteProfile) -> String {
        var bits: [String] = []
        if let pr = p.printer { bits.append(pr) }
        if let n = p.nozzleMm { bits.append(String(format: "%.1f mm", n)) }
        if let s = p.seconds { bits.append(Format.duration(s)) }
        if let g = p.grams { bits.append("\(Int(g.rounded())) g") }
        if let pl = p.plates { bits.append(pl == 1 ? "1 plate" : "\(pl) plates") }
        return bits.joined(separator: " \u{00B7} ")
    }

    private func filesSection(_ files: [SiteFile]) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            SectionLabel("Files (\(files.count))")
            ForEach(files) { f in
                Button { model.chosen = .file(f) } label: { fileRow(f) }
                    .buttonStyle(.plain)
                    .uiProbe("siteFile-\(f.id)")
            }
        }
        .uiProbe("siteFiles")
    }

    private func fileRow(_ f: SiteFile) -> some View {
        let selected = model.choice?.id == f.id
        return Card(padding: 10, fill: selected ? Theme.tintMark : Theme.surface) {
            HStack(spacing: 10) {
                // Printables has no picture per file, so each row carries the model's own picture, labelled with the kind.
                SiteImageView(url: page.images?.first?.thumb ?? page.images?.first?.url, maxPixel: 150, opens: false)  // inside the row's Button: the tap chooses the row
                    .frame(width: 44, height: 44)
                    .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                    .overlay(alignment: .bottom) {
                        Text((f.kind ?? "file").uppercased()).font(.ppMicro).foregroundStyle(.white)
                            .padding(.horizontal, 4).background(Capsule().fill(Color.black.opacity(0.6))).padding(2)
                    }
                VStack(alignment: .leading, spacing: 3) {
                    Text(f.name).font(.ppBodyMedium).foregroundStyle(Theme.text).lineLimit(2)
                    Text(fileFacts(f)).font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1)
                }
                Spacer(minLength: 0)
                if selected { Image(systemName: "checkmark.circle.fill").foregroundStyle(Theme.markStrong) }
            }
        }
    }

    private func fileFacts(_ f: SiteFile) -> String {
        var bits: [String] = []
        if let s = f.size { bits.append(ByteCountFormatter.string(fromByteCount: Int64(s), countStyle: .file)) }
        if let p = f.printer { bits.append("for \(p)") }
        if let s = f.seconds { bits.append(Format.duration(s)) }
        if let g = f.grams { bits.append("\(Int(g.rounded())) g") }
        return bits.joined(separator: " \u{00B7} ")
    }

    // MARK: Description and comments

    private func descriptionSection(_ blocks: [SiteBlock]) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            SectionLabel("About this model")
            VStack(alignment: .leading, spacing: 8) {
                ForEach(Array(blocks.enumerated()), id: \.offset) { _, b in block(b) }
            }
            .frame(maxHeight: descriptionOpen ? nil : 190, alignment: .top)
            .clipped()
            .mask(
                LinearGradient(stops: descriptionOpen ? [.init(color: .black, location: 0), .init(color: .black, location: 1)]
                                                      : [.init(color: .black, location: 0.7), .init(color: .clear, location: 1)],
                               startPoint: .top, endPoint: .bottom))
            if blocks.count > 3 {
                Button(descriptionOpen ? "Show less" : "Show more") { withAnimation { descriptionOpen.toggle() } }
                    .font(.ppCaptionSemi).foregroundStyle(Theme.markStrong)
            }
        }
    }

    @ViewBuilder private func block(_ b: SiteBlock) -> some View {
        switch b.type {
        case "h": Text(b.text ?? "").font(.ppHeadline).foregroundStyle(Theme.text)
        case "li":
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text("\u{2022}").font(.ppBody)
                Text(b.text ?? "").font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
            }
        case "img":
            if let u = b.url { SiteImageView(url: u, maxPixel: 1000).frame(height: 200).clipShape(RoundedRectangle(cornerRadius: 12)) }
        default: Text(b.text ?? "").font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
        }
    }

    private func commentsSection(_ comments: [SiteComment]) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            SectionLabel("Comments" + (page.stats?.comments.map { " (\(SiteCount.short($0)))" } ?? ""))
            ForEach(comments.prefix(3)) { SiteCommentRow(comment: $0) }
            SiteLink(SiteRoute.comments(model.site, page.id, comments)) {
                Text("All comments").font(.ppCaptionSemi).foregroundStyle(Theme.markStrong)
            }
        }
    }

    // MARK: The bottom bar

    private var bottomBar: some View {
        VStack(spacing: 8) {
            if let busy = model.busySentence {
                HStack(spacing: 8) { ProgressView().tint(Theme.mark); Text(busy).font(.ppCaption).foregroundStyle(Theme.text) }
                    .uiProbe("siteBusy")
            } else if let p = model.actionProblem {
                HStack(spacing: 8) {
                    Text(p.sentence).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                    SiteLink(SiteRoute.web(model.site, p.webURL)) { Text("Open on \(model.site.title)").font(.ppCaptionSemi) }
                }
                .uiProbe("siteActionProblem")
            } else if let added = model.addedToLibrary {
                HStack(spacing: 8) {
                    Image(systemName: "checkmark.circle.fill").foregroundStyle(Theme.success)
                    Text("In your Library").font(.ppCaptionSemi).foregroundStyle(Theme.text)
                    Text(added.name).font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1)
                    Spacer()
                    Button("Open") { Task { await model.openAddedInMake() } }
                        .font(.ppCaptionSemi)
                }
                .uiProbe("siteAddedToast")
            } else if let c = model.choice {
                HStack(spacing: 6) {
                    Text("Prints: \(c.title)").font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1)
                    Spacer(minLength: 4)
                    if model.choices.count > 1 {
                        Menu {
                            ForEach(model.choices, id: \.id) { ch in
                                Button { model.chosen = ch } label: {
                                    if ch.id == c.id { Label(ch.title, systemImage: "checkmark") } else { Text(ch.title) }
                                }
                            }
                        } label: { Text("Change").font(.ppCaptionSemi).foregroundStyle(Theme.markStrong) }
                        .accessibilityIdentifier("siteChange")
                        .uiProbe("siteChange")
                    }
                }
            }
            HStack(spacing: 10) {
                // THE SECONDARY ADDS, one small "..." beside Add to Library so the sticky bar stays two buttons. Each adds the
                // model to the Library first (the same road as Add to Library), then opens the shared list or queue sheet.
                Menu {
                    Button { Task { await model.addToList() } } label: { Label("Add to list", systemImage: "text.badge.plus") }
                        .accessibilityIdentifier("siteModelAddToList")
                    Button { Task { await model.addToQueue() } } label: { Label("Add to queue", systemImage: "list.number") }
                        .accessibilityIdentifier("siteModelAddToQueue")
                } label: {
                    Image(systemName: "ellipsis").font(.system(size: 17, weight: .semibold)).foregroundStyle(Theme.markStrong)
                        .frame(width: 44, height: 44)
                        .background(Circle().fill(Theme.tintMark))
                }
                .disabled(model.busy != nil)
                .accessibilityLabel("More: add to a list or a queue")
                .accessibilityIdentifier("siteModelMore")
                .uiProbe("siteModelMore")
                Button { Task { await model.addToLibrary() } } label: { Text("Add to Library") }
                    .ppSecondary()
                    .disabled(model.busy != nil)
                    .accessibilityIdentifier("siteAddToLibrary")
                if model.needsSiteDownload {
                    // One tap to the model's page in the site web view: he signs in and taps the site's own Download there.
                    SiteLink(SiteRoute.web(model.site, model.webURL)) { Text(model.primaryLabel) }
                        .ppPrimary()
                        .accessibilityIdentifier("sitePrintThis")
                        .uiProbe("sitePrintThis")
                } else {
                    Button { Task { await model.printThis() } } label: { Text(model.primaryLabel) }
                        .ppPrimary()
                        .disabled(model.busy != nil)
                        .accessibilityIdentifier("sitePrintThis")
                        .uiProbe("sitePrintThis")
                }
            }
        }
        .padding(.horizontal, Theme.pad).padding(.top, 10).padding(.bottom, 6)
        .background(.bar)
        .uiProbe("siteBottomBar")
    }
}

/// What a "too big" badge says. When a smaller file of the same model fits, the badge says so instead of a flat refusal.
enum SiteFitWords {
    static func tooBig(_ fit: SiteFit) -> String {
        fit.smaller != nil ? "A smaller file fits the \(fit.name)" : "Too big for the \(fit.name)"
    }
}

extension SiteFitWords {
    enum FitsRow: Equatable { case pills, note(String), waiting }

    /// MakerWorld hands out its files only to a signed-in account, so the hub can say "this fits" from the profile's bed but cannot count
    /// copies (`fit.makerworld_rows`), and the phone counts only when its own MakerWorld session is signed in (`SiteMeasure.resolve`).
    /// Printables showed counts, MakerWorld showed "Fits the SV08 Max" with none, and the bare pills read as if a count had been given. So
    /// when MakerWorld's measurement has finished with no count, the row is ONE line saying why; while it is still running the pills wait
    /// rather than flash. WHY IT DOES NOT FIT, EACH REASON ONCE (maker test: "cannot tell without the file" was said seven times, once per
    /// printer). Printers that share a reason share one line, in the hub's order; the hub's "no size for" sentence is said plainly.
    static func reasons(_ fits: [SiteFit]) -> [String] {
        var order: [String] = []
        var names: [String: [String]] = [:]
        for f in fits where f.verdict != .fits {
            guard let b = f.basis?.trimmingCharacters(in: .whitespaces), !b.isEmpty else { continue }
            if names[b] == nil { order.append(b) }
            names[b, default: []].append(f.name)
        }
        return order.map { b in
            let who = names[b] ?? []
            if b == noSizeBasis {
                return "Can't tell yet if it fits \(list(who, or: true)): its print profiles are for printers PrinterPilot has no "
                    + "size for, and the model itself hasn't been measured yet."
            }
            return who.count == 1 ? "\(who[0]): \(b)" : "\(list(who, or: false)): \(b)"
        }
    }

    static let noSizeBasis = "Its profiles are for printers PrinterPilot has no size for, so it cannot tell without the file."

    static func list(_ names: [String], or: Bool) -> String {
        guard names.count > 1 else { return names.first ?? "" }
        return names.dropLast().joined(separator: ", ") + (or ? " or " : " and ") + names.last!
    }

    static func fitsRow(site: ModelSite, fits: SiteFits, counted: Bool, settled: Bool) -> FitsRow {
        guard site == .makerworld else { return .pills }
        let countless = fits.printers.contains { $0.verdict == .fits && $0.copies == nil }
        guard countless, !counted else { return .pills }
        return settled ? .note("Can't count how many fit: MakerWorld only gives its files to a signed-in account.") : .waiting
    }
}

struct SiteFitBadge: View {
    let fit: SiteFit
    /// One line: the reason is said below the header instead (`fitReasons`).
    var compact = false
    var body: some View {
        let colour: Color = fit.verdict == .fits ? Theme.success : fit.verdict == .tooBig ? (fit.smaller != nil ? Theme.warning : Theme.danger) : Theme.muted
        let words: String = {
            switch fit.verdict {
            case .fits: return fit.copies.map { $0 > 1 ? "\($0) on the \(fit.name)" : "Fits the \(fit.name)" } ?? "Fits the \(fit.name)"
            case .tooBig: return SiteFitWords.tooBig(fit)
            case .unknown: return "\(fit.name): not measured"
            }
        }()
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 4) {
                Image(systemName: fit.verdict == .fits ? "checkmark.circle.fill" : fit.verdict == .tooBig ? (fit.smaller != nil ? "exclamationmark.circle.fill" : "xmark.circle.fill") : "questionmark.circle")
                    .font(.system(size: 11, weight: .semibold))
                Text(words).font(.ppCaptionSemi)
            }
            .foregroundStyle(colour)
            if !compact, fit.verdict != .fits, let b = fit.basis {
                Text(b).font(.ppMicro).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.horizontal, 9).padding(.vertical, 6)
        .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(colour.opacity(0.12)))
        .accessibilityElement(children: .combine)
        .accessibilityHint(fit.basis ?? "")
    }
}

struct SiteCommentRow: View {
    let comment: SiteComment
    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            SiteAvatar(url: comment.author?.avatar, name: comment.author?.name ?? "", size: 28)
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text(comment.author?.name ?? "Someone").font(.ppCaptionSemi).foregroundStyle(Theme.text)
                    if comment.isMake == true { Pill(text: "Printed it", color: Theme.success, style: .tint) }
                    if let r = comment.rating, r > 0 {
                        Text(String(repeating: "\u{2605}", count: Int(r.rounded()))).font(.ppMicro).foregroundStyle(Theme.warning)
                    }
                }
                if let t = comment.text { Text(t).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true) }
                if let imgs = comment.images, !imgs.isEmpty {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack { ForEach(imgs, id: \.self) { SiteImageView(url: $0, maxPixel: 300).frame(width: 80, height: 80).clipShape(RoundedRectangle(cornerRadius: 8)) } }
                    }
                }
            }
        }
        .padding(.vertical, 4)
    }
}

/// Full-screen pictures, swipe between them, pinch to zoom.
struct SiteZoomGallery: View {
    let images: [SiteImage]
    let start: Int
    let close: () -> Void

    /// The pixel size a zoomed site photo is decoded at: the photo's own size for anything a site serves, so a 5x zoom is sharp.
    static let fullPixels: CGFloat = 4096

    var body: some View {
        // The shared zoomable viewer (AppDesign): the card-size copy at once, the full-size photo swapped in while on show.
        PhotoViewerScreen(photos: images.enumerated().map { i, img in
                              ZoomablePhoto(id: "\(i)|\(img.url)",
                                            preview: SiteImagePipeline.shared.cached(img.url, maxPixel: 1200),
                                            loadFull: { await SiteImagePipeline.shared.image(img.url, maxPixel: Self.fullPixels) })
                          },
                          start: start, closeInk: Theme.markStrong,
                          ids: PhotoViewerIDs(screen: "siteZoomGallery", close: "pictureViewerClose", image: "siteZoomPhoto"),
                          onClose: close)
            // Every full-screen picture turns with the phone; this gallery was the one that did not.
            .allowsLandscape()
    }
}

// MARK: - Designer and comments

struct SiteDesignerView: View {
    @StateObject private var model: SiteDesignerModel

    init(site: ModelSite, designer: SitePerson, session: SiteSession) {
        _model = StateObject(wrappedValue: SiteDesignerModel(site: site, designer: designer, session: session))
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                HStack(spacing: 14) {
                    SiteAvatar(url: model.designer.avatar, name: model.designer.name, size: 64)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(model.designer.name).font(.ppTitle).foregroundStyle(Theme.text)
                        Text([model.designer.followers.map { "\(SiteCount.short($0)) followers" },
                              model.designer.modelsCount.map { "\($0) models" }].compactMap { $0 }.joined(separator: " \u{00B7} "))
                            .font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                }
                .padding(.top, 8)
                if let p = model.problem { SiteProblemCard(problem: p, site: model.site, retry: { Task { await model.load() } }) }
                if model.items.isEmpty && model.loading { SiteSkeletonGrid() }
                SiteCardGrid(cards: model.items) { i in
                    if i >= model.items.count - SiteHomeModel.prefetchDistance { Task { await model.load(more: true) } }
                }
            }
            .padding(.horizontal, Theme.pad).padding(.bottom, 24)
        }
        .ppScreen()
        .modifier(SiteRouteHost())
        .navigationTitle(model.designer.name)
        .navigationBarTitleDisplayMode(.inline)
        .task { if model.items.isEmpty { await model.load() } }
    }
}

struct SiteCommentsView: View {
    @StateObject private var model: SiteCommentsModel

    init(site: ModelSite, modelId: String, preview: [SiteComment], session: SiteSession) {
        _model = StateObject(wrappedValue: SiteCommentsModel(site: site, modelId: modelId, preview: preview, session: session))
    }

    var body: some View {
        List {
            if let p = model.problem { SiteProblemCard(problem: p, site: model.site).listRowSeparator(.hidden) }
            ForEach(Array(model.items.enumerated()), id: \.element.id) { i, c in
                SiteCommentRow(comment: c)
                    .onAppear { if i == model.items.count - 1 { Task { await model.load(more: true) } } }
            }
        }
        .listStyle(.plain)
        .navigationTitle("Comments")
        .navigationBarTitleDisplayMode(.inline)
        .task { await model.load() }
    }
}
