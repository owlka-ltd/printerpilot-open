import Combine
import Foundation
import SwiftUI

/// One model on MakerWorld or Printables, natively: what is on the page, and the two things the customer can do with it.
///
/// "PRINT THIS" IS ONE TAP. It takes the best match (a profile or file for HIS printer and filament, else the default), asks
/// one question only when the licence forbids commercial use, adds the file to the Library through the hub
/// (`POST /v1/sites/{site}/models/{id}/add`, the same `LibraryStore.add` the share sheet uses), asks the hub what it was
/// prepared for, and hands it to Make EXACTLY as the in-app browser's "Send to Make" does (`SiteBrowserModel.Handoff`), so Make
/// opens on the model's render. IT NEVER SLICES: Make's adapt flow prepares without slicing (`AdaptFlowModel.adapt`,
/// `slice: false`), and slicing stays the customer's own tap.
///
/// "ADD TO LIST" AND "ADD TO QUEUE" take the SAME road as Add to Library: the best match (or his pick) is added through `POST
/// /v1/sites/{site}/models/{id}/add`, and the Library item that comes back is handed to the shared sheets (`AddToListSheet`,
/// `QueuePickerSheet`) as `.library(id:title:)`, exactly what a Library row in Make hands them. A queued Library model is a
/// "Needs preparing" row, so nothing here slices or prepares. Both ask the licence question first, as Print this does, because
/// both say "I mean to print this".
@MainActor
final class SiteModelPageModel: ObservableObject {
    enum Busy: Equatable { case adding(String), preparing(String) }
    /// Where the model goes once it is in the Library.
    enum Destination: Equatable { case make, library, list, queue }

    let site: ModelSite
    let id: String
    @Published private(set) var page: SiteModelPage
    @Published private(set) var loaded = false
    @Published private(set) var problem: SiteProblem?
    @Published private(set) var busy: Busy?
    /// The one-line question before printing a model whose licence forbids commercial use.
    @Published var confirmingPersonalUse = false
    /// The customer picked a different profile or file with "Change".
    @Published var chosen: SitePrintChoice?
    /// "Add to Library" finished: the toast with an Open action.
    @Published var addedToLibrary: LibraryItem?
    /// "Add to list" got it into the Library: the shared list sheet takes it from here.
    @Published var listSubject: ListSubject?
    /// "Add to queue" got it into the Library: the shared queue sheet takes it from here.
    @Published var queueSubject: ListSubject?
    /// "Print this" finished: Make takes it from here.
    @Published private(set) var handoff: SiteBrowserModel.Handoff?
    /// Why Print this or Add to Library could not finish, with the web page as the way through.
    @Published var actionProblem: SiteProblem?
    @Published private(set) var printers: [SitePrinter] = []
    /// Whether it fits each of his printers, measured by the hub after the page has drawn. Nil until it answers.
    @Published private(set) var fits: SiteFits?
    /// Why the hub cannot say whether it fits yet, in its words (MyMiniFactory, before the file is downloaded).
    @Published private(set) var fitsNote: String?
    /// The hub is measuring (on Printables it downloads the file first, so this can take a few seconds).
    @Published private(set) var measuringFits = false
    /// The hub path of one readable file of this model, for the "how many fit" summary (`loadMeasured`). Nil until the hub has
    /// measured it, and for ever when it could not: the summary is then simply absent.
    @Published private(set) var measured: SiteMeasured?
    private var measuredFor: String?
    /// The measurement for the current pick has FINISHED, with a summary or without one. Until then a count-less MakerWorld
    /// "Fits" pill must not be drawn, or it flashes up and is taken away (`SiteFitWords.fitsRow`).
    @Published private(set) var measureSettled = false
    @Published private(set) var filaments: [SiteFilament] = []

    let session: SiteSession
    private let cache: SitePageCache
    /// What the confirm was for, so "Continue" finishes the same action.
    private var pending: Destination = .make

    init(site: ModelSite, card: SiteCard, session: SiteSession, overview: SitesOverview? = nil, cache: SitePageCache = .shared) {
        self.site = site
        self.id = card.id
        self.session = session
        self.cache = cache
        self.page = SiteModelPage(seed: card)
        self.printers = overview?.myPrinters ?? []
        self.filaments = overview?.myFilaments ?? []
    }

    var isSavedCopy: Bool { page.stale == true }
    var best: SitePrintChoice? { SitePick.best(for: page, printers: printers) }
    /// What Print this will take: the customer's own pick, else the best match.
    var choice: SitePrintChoice? { chosen ?? best }
    var choices: [SitePrintChoice] {
        (page.profiles ?? []).map { .profile($0) } + (page.files ?? []).map { .file($0) }
    }
    var notForCommercialUse: Bool { SitePick.needsPersonalUseConfirm(page.licence) }
    var attribution: String { "by \(page.designer?.name ?? "the designer") on \(site.title)" }
    var webURL: URL { page.url.flatMap(URL.init(string:)) ?? site.homeURL }

    func load() async {
        if printers.isEmpty, let o = try? await session.hub?.sitesOverview() {
            printers = o.myPrinters; filaments = o.myFilaments
        }
        let site = self.site, id = self.id
        do {
            let full = try await session.run(site, as: SiteModelPage.self, context: ["id": id]) {
                try await $0.siteModel(site: site.rawValue, id: id)
            }
            page = full
            loaded = true
            problem = nil
            cache.save(full)
            SiteImagePipeline.shared.prefetch((full.images ?? []).map(\.url), maxPixel: 1200)
            async let fitsDone: Void = loadFits()
            async let measuredDone: Void = loadMeasured()
            _ = await (fitsDone, measuredDone)
        } catch {
            let p = SiteProblem.from(error, site: site)
            // OFFLINE: the last copy this phone saved, badged as such. Otherwise the card's own data stays on screen.
            if let saved = cache.page(site: site.rawValue, id: id) { page = saved; loaded = true }
            problem = p
        }
    }

    /// Asked AFTER the page is on screen, never before: a slow measurement must not hold up the page. A hub without the route,
    /// or one that cannot measure, leaves the row off rather than guessing.
    func loadFits() async {
        guard fits == nil, !measuringFits, let hub = session.hub else { return }
        measuringFits = true
        defer { measuringFits = false }
        do {
            let f = try await hub.siteFits(site: site.rawValue, id: id)
            if !f.printers.isEmpty { fits = f }
        } catch {
            // MyMiniFactory cannot be measured before he downloads it (422): show the hub's sentence, not an error.
            if site.downloadsOnTheSite, let b = error as? SiteBackedOff, !b.sentence.isEmpty { fitsNote = b.sentence }
        }
    }

    /// WHAT THE SUMMARY MEASURES: the customer's pick, else the best match, as the id the hub's `measure` takes.
    var measureRequest: SiteAddRequest {
        var r = SiteAddRequest()
        switch choice {
        case .profile(let p): r.profileId = p.id
        case .file(let f): r.fileId = f.id
        case nil: break
        }
        return r
    }

    /// What is being measured: changes when the customer picks another profile or file with "Change".
    var measureKey: String { "\(measureRequest.profileId ?? "")|\(measureRequest.fileId ?? "")" }

    /// "HOW MANY FIT" FOR A MODEL THAT IS NOT IN THE LIBRARY. Asked after the page is on screen, like `loadFits`. Resolves the
    /// hub path of one readable file (`siteMeasure`); the existing `FitsSummaryView` then asks `/v1/adapt/fits` of that path.
    /// MakerWorld: the hub answers `409 fetch_via_client` when it holds nothing, the phone fetches the signed link in its OWN
    /// session and asks once more with `download_url`. IT NEVER OPENS A SIGN-IN SHEET: a site that wants a person, any refusal
    /// (422 "nothing measurable"), an old hub and every other error leave `measured` nil and the summary absent.
    func loadMeasured() async {
        let request = measureRequest
        let key = measureKey
        guard measuredFor != key, let hub = session.hub else { return }
        measuredFor = key
        measureSettled = false
        measured = await SiteMeasure.resolve(site: site, id: id, request: request, hub: hub, session: session)
        if measureKey == key { measureSettled = true }
    }

    // MARK: Print this / Add to Library

    /// The file to be added can only come from his own session on the site's page (MyMiniFactory: a key cannot download).
    var needsSiteDownload: Bool {
        if case .file(let f)? = choice { return f.needsSiteDownload }
        return false
    }

    /// What the primary button says: honest about where the file comes from.
    var primaryLabel: String { needsSiteDownload ? "Download on \(site.title)" : "Print this" }

    /// Why the file is not added from here, and the page where he gets it.
    var siteDownloadProblem: SiteProblem {
        SiteProblem(sentence: "\(site.title) gives its files only to a signed-in account, so download it on its page: sign in there, "
                    + "tap Download, and PrinterPilot keeps the file in your Library.", webURL: webURL)
    }

    /// Why there is nothing to add: the page's own problem when it did not load, else what is missing, in plain words.
    var nothingToAddProblem: SiteProblem {
        if let problem { return problem }
        if !loaded {
            return SiteProblem(sentence: "This model's page hasn't finished loading, so PrinterPilot doesn't know which file to add yet. "
                               + "Try again in a moment, or open it on \(site.title).", webURL: webURL)
        }
        return SiteProblem(sentence: "\(site.title) lists no file PrinterPilot can add for this model. Open it on \(site.title) to download it there.",
                           webURL: webURL)
    }

    func printThis() async { await start(.make) }
    func addToLibrary() async { await start(.library) }
    func addToList() async { await start(.list) }
    func addToQueue() async { await start(.queue) }

    /// The confirm's "Continue".
    func confirmPersonalUse() async {
        confirmingPersonalUse = false
        await perform(pending)
    }

    func start(_ destination: Destination) async {
        guard busy == nil else { return }
        pending = destination
        // A file only his own session can fetch: say so and point at the page, never a dead end and never a failed add.
        if needsSiteDownload { actionProblem = siteDownloadProblem; return }
        // NOTHING CHOSEN, NOTHING SENT. With no profile or file the hub can only refuse, and it refused five taps of Add to
        // Library with "That print profile is not on this model's page" because the page had not decoded. Say why here.
        if choice == nil { actionProblem = nothingToAddProblem; return }
        // THE LICENCE QUESTION, before anything is downloaded. Print this, Add to list and Add to queue ask (each means "I will
        // print this"); plain Add to Library makes nothing and does not.
        if destination != .library && notForCommercialUse { confirmingPersonalUse = true; return }
        await perform(destination)
    }

    private func perform(_ destination: Destination) async {
        guard busy == nil else { return }
        guard let hub = session.hub else {
            actionProblem = SiteProblem(sentence: "Connect your hub in Settings first. Your Library lives on your Mac.", webURL: webURL)
            return
        }
        actionProblem = nil
        busy = .adding(page.title)
        defer { busy = nil }
        do {
            var request = SiteAddRequest()
            switch choice {
            case .profile(let p):
                request.profileId = p.id
                // MakerWorld gives the file only to a signed-in account: the phone asks in its own session.
                if site == .makerworld { request.downloadUrl = try await session.makerWorldDownloadURL(profileId: p.id) }
            case .file(let f):
                request.fileId = f.id
            case nil:
                break
            }
            let item = try await hub.siteAdd(site: site.rawValue, id: id, request: request)
            switch destination {
            case .library: addedToLibrary = item; return
            case .list: listSubject = .library(id: item.id, title: item.name); return
            case .queue: queueSubject = .library(id: item.id, title: item.name); return
            case .make: break
            }
            busy = .preparing(item.name)
            var inspection: AdaptInspection?
            if let path = item.path { inspection = try? await hub.inspectAdapt(path: path) }
            handoff = SiteBrowserModel.Handoff(item: item, inspection: inspection, file: nil)
        } catch {
            actionProblem = SiteProblem.from(error, site: site)
        }
    }

    /// The toast's "Open": the model just added, opened in Make like Print this would have.
    func openAddedInMake() async {
        guard let item = addedToLibrary else { return }
        var inspection: AdaptInspection?
        if let path = item.path { inspection = try? await session.hub?.inspectAdapt(path: path) }
        handoff = SiteBrowserModel.Handoff(item: item, inspection: inspection, file: nil)
    }

    var busySentence: String? {
        switch busy {
        case .adding(let n): return "Adding \(n) to your Library..."
        case .preparing(let n): return "Added \(n). Opening it in Make..."
        case nil: return nil
        }
    }
}

/// A long press on a site CARD: Add to list, Add to queue, Add to Library. The card has no profiles or files, so it builds the
/// SAME page model the model page uses, reads the page, and runs the same action through it: same best match, same licence
/// question, same `/add`, same hand-over to the shared sheets. There is no second add path.
@MainActor
final class SiteCardActions: ObservableObject {
    @Published private(set) var current: SiteModelPageModel?
    @Published private(set) var destination: SiteModelPageModel.Destination?
    /// Reading the model's page before the add (the card alone does not say which file to take).
    @Published private(set) var reading: String?
    private var forward: AnyCancellable?

    func run(_ card: SiteCard, _ destination: SiteModelPageModel.Destination, session: SiteSession, overview: SitesOverview?,
             cache: SitePageCache = .shared) async {
        guard reading == nil, current?.busy == nil, let site = ModelSite(rawValue: card.site) else { return }
        let m = SiteModelPageModel(site: site, card: card, session: session, overview: overview, cache: cache)
        forward = m.objectWillChange.sink { [weak self] _ in self?.objectWillChange.send() }
        current = m
        self.destination = destination
        reading = card.title
        await m.load()
        reading = nil
        // Nothing to add from: the same sentence the page would show, with the site's own page as the way through.
        if !m.loaded, let p = m.problem { m.actionProblem = p; return }
        await m.start(destination)
    }

    var busySentence: String? { reading.map { "Opening \($0)..." } ?? current?.busySentence }

    func clear() { forward = nil; current = nil; destination = nil; reading = nil }
}

/// A designer's page: their header and their models.
@MainActor
final class SiteDesignerModel: ObservableObject {
    let site: ModelSite
    let designerId: String
    @Published private(set) var designer: SitePerson
    @Published private(set) var items: [SiteCard] = []
    @Published private(set) var cursor: String?
    @Published private(set) var problem: SiteProblem?
    @Published private(set) var loading = false
    let session: SiteSession

    init(site: ModelSite, designer: SitePerson, session: SiteSession) {
        self.site = site; self.designerId = designer.id; self.designer = designer; self.session = session
    }

    func load(more: Bool = false) async {
        guard !loading, !more || cursor != nil else { return }
        loading = true
        defer { loading = false }
        let site = self.site, id = designerId, c = more ? cursor : nil
        do {
            let p = try await session.run(site, as: SiteDesignerPage.self) { try await $0.siteDesigner(site: site.rawValue, id: id, cursor: c) }
            designer = p.designer
            items = SiteHomeModel.dedupe((more ? items : []) + p.items)
            cursor = p.cursor
            problem = nil
        } catch {
            problem = SiteProblem.from(error, site: site)
        }
    }
}

/// All comments for one model.
@MainActor
final class SiteCommentsModel: ObservableObject {
    let site: ModelSite
    let modelId: String
    @Published private(set) var items: [SiteComment]
    @Published private(set) var cursor: String?
    @Published private(set) var problem: SiteProblem?
    @Published private(set) var loading = false
    let session: SiteSession

    init(site: ModelSite, modelId: String, preview: [SiteComment], session: SiteSession) {
        self.site = site; self.modelId = modelId; self.items = preview; self.session = session
    }

    func load(more: Bool = false) async {
        guard !loading, !more || cursor != nil else { return }
        loading = true
        defer { loading = false }
        let site = self.site, id = modelId, c = more ? cursor : nil
        do {
            let p = try await session.run(site, as: SiteCommentPage.self, context: ["id": id]) {
                try await $0.siteComments(site: site.rawValue, id: id, cursor: c)
            }
            var seen = Set<String>()
            items = ((more ? items : []) + p.items).filter { seen.insert($0.id).inserted }
            cursor = p.cursor
            problem = nil
        } catch {
            problem = SiteProblem.from(error, site: site)
        }
    }
}


/// Finds the hub path to count copies of a model that is NOT in the Library (`POST /v1/sites/{site}/models/{id}/measure`).
///
/// THE CONTRACT WITH THE CUSTOMER: this is a nicety on the model page, so it is QUIET. It never shows a sign-in page (MakerWorld
/// wants the phone's signed-in session for its file; with none, the summary is simply absent), never shows an error, and never
/// adds anything to the Library. The caller shows `FitsSummaryView` only when this returns a path.
enum SiteMeasure {
    @MainActor
    static func resolve(site: ModelSite, id: String, request: SiteAddRequest, hub: HubAPI, session: SiteSession) async -> SiteMeasured? {
        do {
            return try await hub.siteMeasure(site: site.rawValue, id: id, request: request)
        } catch let instruction as SiteClientFetch {
            // MakerWorld only: the hub holds no copy and the file needs the phone's session. ONE retry, with the signed link.
            guard site == .makerworld else { return nil }
            let profile = profileId(of: instruction) ?? request.profileId
            guard let profile else { return nil }
            do {
                var retry = request
                retry.profileId = profile
                retry.downloadUrl = try await session.makerWorldDownloadURL(profileId: profile, quietly: true)
                return try await hub.siteMeasure(site: site.rawValue, id: id, request: retry)
            } catch {
                return nil
            }
        } catch {
            return nil
        }
    }

    /// The 409's `context.profile_id`: the profile the hub wants the link for.
    static func profileId(of instruction: SiteClientFetch) -> String? {
        guard let ctx = instruction.context,
              let obj = (try? JSONSerialization.jsonObject(with: ctx)) as? [String: Any] else { return nil }
        if let s = obj["profile_id"] as? String, !s.isEmpty { return s }
        if let n = obj["profile_id"] as? NSNumber { return n.stringValue }
        return nil
    }
}
