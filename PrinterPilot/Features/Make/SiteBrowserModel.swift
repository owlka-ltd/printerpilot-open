import Foundation
import os
import SwiftUI

/// What the in-app browser is doing about a download, and the one place a captured file goes to the hub.
///
/// A downloaded file is handed to `HubAPI.importModel`, the SAME door the share sheet uses, so there is one
/// way a model enters the Library and the hub's own checks (file kind, de-duplication on `client_id`,
/// attribution) apply to it. This type does not talk to a site; the web view does that, and the customer
/// drives it.
@MainActor
final class SiteBrowserModel: ObservableObject {
    enum Phase: Equatable {
        case browsing
        case downloading(String)
        case adding(String)
        /// In the Library, and the hub is being asked what it was prepared for. The question is asked HERE, before
        /// the browser closes, so Make never opens on an empty sheet.
        case preparing(String)
        case added(name: String)
        /// A zip with several models in it: the customer taps the one to add.
        case choosing(archive: String)
        case failed(String)
    }

    /// A model that reached the Library, with what the hub says it was prepared for, ready for Make to open.
    ///
    /// THIS IS THE WHOLE POINT OF "Send to Make". Before this, the browser stayed open behind a banner reading "Added X
    /// to Make" and the model sat in the Library four taps from anything -- the gap the requirements ledger carries as
    /// D8/E9.
    struct Handoff: Identifiable, Equatable {
        let id = UUID()
        var item: LibraryItem
        /// What `POST /v1/adapt/inspect` said, when it answered. Nil means the hub has no adapt engine, so there
        /// is nothing to open and nothing to ask: the model is simply in the Library.
        var inspection: AdaptInspection?
        /// The downloaded file, handed over with the model so "Save a copy" survives the browser closing. The
        /// RECEIVER owns it from here; this model will not delete it.
        var file: URL?
    }

    let site: ModelSite
    var hubProvider: () -> HubAPI?

    @Published private(set) var phase: Phase = .browsing
    /// What the Bambu-phone-app suppression last reported for the page on screen. Never a claim that a page is clean.
    @Published private(set) var promo: PromoHealth = .notChecked
    private var lastPromoSignature = ""
    private let promoStore: PromoHealthStore
    /// Models this browser added, so the sheet can say how many.
    @Published private(set) var added: [LibraryItem] = []
    /// Set once a model has reached the Library and the hub has been asked what to do with it. The browser view
    /// watches this, hands it to Make and closes itself.
    @Published private(set) var handoff: Handoff?

    /// The last file downloaded, kept so "Save a copy" (Files, iCloud Drive, Google Drive, AirDrop) has something to
    /// save. It is the secondary path; the Library import happens first and without asking. Removed when the next
    /// download starts and when the sheet closes (`cleanUp`).
    @Published private(set) var heldCopy: URL?
    /// The models in a zip the customer is choosing from.
    @Published private(set) var choices: [ZipArchive.Entry] = []
    private var archive: ZipArchive?
    private var archiveFile: URL?
    private var archivePage: (url: URL?, title: String?) = (nil, nil)

    /// The page the browser opens on: the site's home, or its own results for `search` when the customer started from
    /// a search (the Make tab's "Search both"). A blank search is just home.
    let startURL: URL

    /// The site's home, which the browser's Home button loads. Under UI tests it is the workshop's made-up home page.
    var homeURL: URL { SiteWebTestBase.page(for: site.homeURL, site: site) }

    /// `open` is one model's own page (a result AI search shortlisted); it wins over `search`.
    init(site: ModelSite, search: String? = nil, open: URL? = nil, hubProvider: @escaping () -> HubAPI?,
         promoStore: PromoHealthStore = .shared) {
        self.site = site
        let wanted = open ?? search.flatMap { site.searchURL($0) } ?? site.homeURL
        self.startURL = SiteWebTestBase.page(for: wanted, site: site)
        self.hubProvider = hubProvider
        self.promoStore = promoStore
    }

    /// A report from the page's script, or `nil` when a loaded page's script did not answer. LOUD ON FAILURE: a
    /// missed sighting or a silent script is logged, counted in `PromoHealthStore` and
    /// put on the browser as a sentence. Only MakerWorld has the promo, so only it is judged.
    func promoReport(_ report: PromoReport?) {
        guard site == .makerworld else { return }
        let health = PromoHealth.from(report: report)
        promo = health
        guard health.needsAttention else { return }
        // The page reports every time it changes; count a given sighting once.
        // Keyed on WHAT was missed, not on how much the rule handled: `handled` climbs as the page draws, and keying on
        // it would count one steady sighting again and again.
        let signature: String = {
            switch health {
            case .reported(_, let missed, let sample): return "missed=\(missed)|\(sample ?? "")"
            default: return "\(health)"
            }
        }()
        guard signature != lastPromoSignature else { return }
        lastPromoSignature = signature
        promoStore.record(health)
        Self.log.error("Bambu phone app suppression: \(signature, privacy: .public)")
    }

    private static let log = Logger(subsystem: "com.owlkaltd.printerpilot", category: "promo-suppression")

    /// A new page is loading: the last page's report says nothing about it.
    func pageStarted() { promo = .notChecked; stopWatchingTap() }

    func downloadStarted(_ name: String) {
        stopWatchingTap()
        releaseHeldCopy()
        forgetArchive()
        phase = .downloading(name)
    }

    // MARK: A tap that did nothing

    /// How long a download control gets to start something before the customer is told it did not.
    ///
    /// GENEROUS ON PURPOSE. MakerWorld builds the STL set on the fly for a model that ships only a 3MF, so a slow
    /// answer is normal and a short watch would cry wolf on a download that was about to work.
    static let tapWatchSeconds: Double = 12
    private var tapWatch: Task<Void, Never>?

    /// A download control was tapped and the tap reached the page. Only the app can tell whether anything came of
    /// it: the page cannot see the WebKit download that we are waiting for.
    func sendTapped(_ label: String) {
        stopWatchingTap()
        guard case .browsing = phase else { return }
        tapWatch = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(Self.tapWatchSeconds * 1_000_000_000))
            guard !Task.isCancelled, let self else { return }
            // Anything other than browsing means something DID happen; the screen is already saying what.
            guard case .browsing = self.phase else { return }
            self.phase = .failed(Self.nothingHappened(label: label, site: self.site))
        }
    }

    private func stopWatchingTap() { tapWatch?.cancel(); tapWatch = nil }

    /// Said, never silent. Names the two ordinary reasons rather than blaming the app or the connection.
    nonisolated static func nothingHappened(label: String, site: ModelSite) -> String {
        let what = label.isEmpty ? "That button" : "\u{201C}\(label)\u{201D}"
        return "\(what) didn't send anything. \(site.title) only gives the file to a signed-in account, and it "
            + "sometimes has to build the STL set first. Sign in on the page, or try the 3MF instead."
    }

    /// The sheet is closing: nothing the browser downloaded stays on the phone.
    func cleanUp() { releaseHeldCopy(); forgetArchive() }

    private func releaseHeldCopy() {
        if let f = heldCopy { Self.remove(f) }
        heldCopy = nil
    }

    private func forgetArchive() {
        if let f = archiveFile { Self.remove(f) }
        archive = nil; archiveFile = nil; choices = []
    }

    /// Removes a file, and its folder when the folder is one of ours.
    private static func remove(_ file: URL) {
        try? FileManager.default.removeItem(at: file)
        let dir = file.deletingLastPathComponent()
        if dir.lastPathComponent.hasPrefix("pp-site-") { try? FileManager.default.removeItem(at: dir) }
    }

    func downloadFailed(_ reason: String) { stopWatchingTap(); phase = .failed(reason) }

    /// The web view finished saving `file`. THE DEFAULT PATH: a model file goes straight to the hub's Library with
    /// no choice to make; a zip is opened and its model is added (or the customer picks one of several). The
    /// file is kept as `heldCopy` so a copy can be saved elsewhere, even when the hub import fails.
    func captured(file: URL, filename: String, pageURL: URL?, pageTitle: String?) async {
        if SiteDownload.zipSuffixes.contains((filename as NSString).pathExtension.lowercased()) {
            await openArchive(file: file, filename: filename, pageURL: pageURL, pageTitle: pageTitle)
            return
        }
        guard SiteDownload.isModelFile(filename) else {
            Self.remove(file)
            phase = .failed(SiteDownload.refusal(forUnsupported: filename, site: site))
            return
        }
        releaseHeldCopy()
        heldCopy = file
        await sendToHub(file: file, filename: filename, pageURL: pageURL, pageTitle: pageTitle)
    }

    private func sendToHub(file: URL, filename: String, pageURL: URL?, pageTitle: String?) async {
        guard let hub = hubProvider() else {
            phase = .failed("Connect your hub in Settings first. Your Library lives on your Mac, so the file has nowhere to go yet.")
            return
        }
        phase = .adding(filename)
        let title = Self.cleanTitle(pageTitle, site: site)
        let origin = ModelOrigin(clientId: UUID().uuidString, kind: "file", filename: filename,
                                 sourceUrl: pageURL?.absoluteString, sourceSite: site.title,
                                 title: title, author: nil, license: nil, thumbnailUrl: nil)
        do {
            let item = try await hub.importModel(fileURL: file, origin: origin)
            added.insert(item, at: 0)
            // THE HANDOVER. Ask the hub what this was prepared for while the browser is still up, then give the
            // model, the answer and the file to Make and get out of the way. Only when there is somewhere to go:
            // a bookmark has no file, and a hub with no adapt engine answers nothing, and in both of those cases
            // closing the browser would take the customer off the page they are still shopping on.
            phase = .preparing(item.name)
            var inspection: AdaptInspection?
            if let path = item.path { inspection = try? await hub.inspectAdapt(path: path) }
            phase = .added(name: item.name)
            // A zip the customer is still picking from stays open: handing over now would close the browser on
            // the models they have not chosen yet.
            guard choices.isEmpty, inspection != nil else { return }
            let carried = heldCopy
            heldCopy = nil                          // handed over, so `cleanUp` must not delete it
            handoff = Handoff(item: item, inspection: inspection, file: carried)
        } catch {
            phase = .failed(Self.words(for: error))
        }
    }

    // MARK: zip bundles

    /// "ALL MODEL FILES (12 MB)": open it. One model inside is added at once; several are offered as a list; none
    /// is said in words.
    private func openArchive(file: URL, filename: String, pageURL: URL?, pageTitle: String?) async {
        forgetArchive()
        let zip: ZipArchive
        do { zip = try ZipArchive(url: file) } catch {
            Self.remove(file)
            phase = .failed("\(filename): " + ((error as? ZipArchive.ZipError)?.words ?? "that zip could not be opened."))
            return
        }
        let models = zip.models
        guard !models.isEmpty else {
            Self.remove(file)
            phase = .failed("\(filename) has no model files PrinterPilot can open. It takes 3MF, STL, STEP, OBJ and G-code. "
                            + "On \(site.title), open the model's Files list and tap one of those.")
            return
        }
        archive = zip; archiveFile = file; archivePage = (pageURL, pageTitle)
        if models.count == 1, let only = models.first {
            await addFromArchive(only)
        } else {
            choices = models
            phase = .choosing(archive: filename)
        }
    }

    /// The customer tapped one model in the zip. Stays open so they can add another.
    func addFromArchive(_ entry: ZipArchive.Entry) async {
        guard let zip = archive else { return }
        // A second tap while the first is inflating would import twice: the phase says busy BEFORE the work starts.
        if isBusy { return }
        let name = entry.fileName
        phase = .adding(name)
        do {
            // Inflating and writing happen OFF the main actor: a large legitimate entry must not freeze the UI.
            let out = try await Task.detached(priority: .userInitiated) { () throws -> URL in
                let bytes = try zip.extract(entry)
                let dir = FileManager.default.temporaryDirectory.appendingPathComponent("pp-site-\(UUID().uuidString)")
                try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
                let out = dir.appendingPathComponent(name)
                try bytes.write(to: out)
                return out
            }.value
            // Done was tapped while it inflated: nobody will collect this.
            guard archive != nil else { Self.remove(out); phase = .browsing; return }
            releaseHeldCopy()
            heldCopy = out
            await sendToHub(file: out, filename: name, pageURL: archivePage.url, pageTitle: archivePage.title)
        } catch {
            phase = .failed("\(name): " + ((error as? ZipArchive.ZipError)?.words ?? "it could not be unpacked."))
        }
    }

    func dismissStatus() {
        if case .browsing = phase { return }
        forgetArchive()
        phase = .browsing
    }

    /// A page title is "Model name - Free 3D print model | Printables.com". Keep the part that names the model.
    nonisolated static func cleanTitle(_ raw: String?, site: ModelSite) -> String? {
        guard var t = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !t.isEmpty else { return nil }
        // Cut at the EARLIEST separator, whichever kind it is.
        let cuts = [" | ", " - ", " \u{2013} ", " \u{2014} "].compactMap { t.range(of: $0)?.lowerBound }
        if let first = cuts.min() { t = String(t[..<first]) }
        t = t.trimmingCharacters(in: .whitespacesAndNewlines)
        return t.isEmpty || t.lowercased() == site.title.lowercased() ? nil : String(t.prefix(200))
    }

    nonisolated static func words(for error: Error) -> String { SiteImportWords.words(for: error) }

    /// Work is in flight: no second import may start, and the sheet's buttons are off.
    var isBusy: Bool {
        switch phase { case .downloading, .adding, .preparing: return true; default: return false }
    }

    var statusSentence: String? {
        switch phase {
        case .browsing: return nil
        case .downloading(let n): return "Downloading \(n)..."
        case .adding(let n): return "Adding \(n) to your Library..."
        case .preparing(let n): return "Added \(n). Checking what it was prepared for..."
        // NOT "Added to Make": it is in the Library, which is not the same place, and saying otherwise sent the user
        // looking for it on a screen it had not reached (requirements ledger D8). Only shown when the model could NOT be
        // handed over -- the ordinary path closes this browser and opens Make instead.
        case .added(let n): return "\(n) is in your Library. Tap Save a copy to also keep it in Files, iCloud Drive or Google Drive."
        case .choosing(let a): return "\(a) holds several models. Tap the one to add."
        case .failed(let why): return why
        }
    }
}


/// UI TESTS ONLY (`--uitesting --seed-live-hub`): the in-app browser never loads a real site. When the workshop names its made-up
/// site pages (env `PP_TEST_SITE_WEB_BASE`, e.g. `http://127.0.0.1:18140`) a site's home, search and sign-in addresses become
/// `<base>/web/<site>/`, `.../search?q=` and `.../login`; with no base they are a blank page; a loopback address (the made-up
/// model pages AI search opens) is left alone. Outside `--uitesting` every address is returned unchanged: no effect for a customer.
enum SiteWebTestBase {
    static func page(for url: URL, site: ModelSite, arguments: [String] = ProcessInfo.processInfo.arguments,
                     environment: [String: String] = ProcessInfo.processInfo.environment) -> URL {
        guard arguments.contains("--uitesting"), arguments.contains("--seed-live-hub") else { return url }
        if ["127.0.0.1", "localhost"].contains(url.host ?? "") { return url }
        guard let raw = environment["PP_TEST_SITE_WEB_BASE"], var c = URLComponents(string: raw) else { return URL(string: "about:blank")! }
        let path = url.path.lowercased()
        let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
        if path.contains("login") || path.contains("sign-in") {
            c.path = "/web/\(site.rawValue)/login"
        } else if let q = items.first(where: { ["q", "keyword", "query"].contains($0.name) })?.value, !q.isEmpty {
            c.path = "/web/\(site.rawValue)/search"
            c.queryItems = [URLQueryItem(name: "q", value: q)]
        } else {
            c.path = "/web/\(site.rawValue)/"
        }
        return c.url ?? URL(string: "about:blank")!
    }
}
