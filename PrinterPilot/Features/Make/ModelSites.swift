import Foundation

/// MAKERWORLD AND PRINTABLES: WHAT THE APP KNOWS ABOUT EACH SITE, AS PLAIN DATA.
///
/// THE ROUTE, AND WHY (researched, URLs in the hand-off report):
///
/// * Neither MakerWorld nor Printables publishes a developer API or an app-registration programme. The app shows both natively
///   through the hub, using each site's OWN web interface, which is unpublished and may change or stop working.
///   PRINTABLES is asked by the hub directly, under an honest User-Agent (`PrinterPilot/1.0`), never a browser's.
///   MAKERWORLD answers a plain HTTP client with a Cloudflare challenge, so it is reached only through a browser the PERSON owns
///   and has cleared: the hub's own Chrome window, or this app's web view.
/// * One request per thing the person does. Nothing is crawled, no site is walked model to model, and neither is asked before
///   the person opens it.
/// * Sign-in is on the real site, in a web view on the person's own phone. The app never sees a password. A file only a
///   signed-in person may download is asked for in that session.
/// * What the site browser adds is that a DOWNLOAD is captured and sent to the hub's Library (`POST /v1/library/models`, the
///   same door the share sheet uses) instead of ending up in iOS's Files.
///
/// THE PRINCIPLE: WE NEVER PRETEND TO BE A PERSON. A bot check is shown to the person whose session it is and they answer it; it
/// is never solved, evaded or retried by us. No API key or token for these two sites is ever asked for. A site can be switched
/// off on the hub (`model_sites_off`), and then it is not shown here.
///
/// THREAT MODEL: this guards against ordinary mistakes (a download of the wrong kind of file, a sign-in
/// state shown that is not true, a request storm from a bug). It is not built to resist a hostile web page.
enum ModelSite: String, CaseIterable, Identifiable, Equatable {
    case makerworld, printables, thingiverse, myminifactory

    var id: String { rawValue }

    /// The four sites, in the order the app shows them.
    static let standard: [ModelSite] = [.makerworld, .printables, .thingiverse, .myminifactory]

    /// The sites asked about when the Make tab opens, before anyone picks one: only those with a published API. MakerWorld and
    /// Printables are asked only by something the person does.
    static let prefetched: [ModelSite] = [.thingiverse, .myminifactory]

    /// The sites to show given the hub's overview: the ones it lists (a site switched off on the hub is not listed). A nil or
    /// empty overview (not loaded yet, an old hub, the demo hub) shows all four.
    static func visible(in overview: SitesOverview?) -> [ModelSite] {
        let listed = Set((overview?.sites ?? []).map(\.site))
        return listed.isEmpty ? standard : standard.filter { listed.contains($0.rawValue) }
    }

    /// The site "Browse online models" opens on: the one he last switched to, MakerWorld the first time (or if the
    /// stored word is not a site we know).
    static let lastUsedKey = "onlineModels.lastSite"
    static func lastUsed(_ defaults: UserDefaults = .standard) -> ModelSite {
        defaults.string(forKey: lastUsedKey).flatMap(ModelSite.init(rawValue:)) ?? .makerworld
    }
    static func remember(_ site: ModelSite, _ defaults: UserDefaults = .standard) {
        defaults.set(site.rawValue, forKey: lastUsedKey)
    }

    var title: String {
        switch self {
        case .makerworld: return "MakerWorld"
        case .printables: return "Printables"
        case .thingiverse: return "Thingiverse"
        case .myminifactory: return "MyMiniFactory"
        }
    }

    /// Where the browser opens. NO User-Agent suffix is added. Measured in the iOS 26.3 simulator, same
    /// page, same store type: with `PrinterPilot/1.0` appended, Printables sat on Cloudflare's "Just a
    /// moment..." page for 45 s and never loaded (twice); with the system's own User-Agent it loaded in
    /// under 30 s and set `cf_clearance`. The system User-Agent is a real browser's, which is what "send a
    /// real User-Agent" asks for.
    var homeURL: URL {
        switch self {
        case .makerworld: return URL(string: "https://makerworld.com/")!
        case .printables: return URL(string: "https://www.printables.com/")!
        case .thingiverse: return URL(string: "https://www.thingiverse.com/")!
        case .myminifactory: return URL(string: "https://www.myminifactory.com/")!
        }
    }

    /// The site's OWN search, with the customer's words in it.
    ///
    /// This is the site's own search page, loaded in the browser the customer is already in -- not a search of ours, and
    /// nothing is fetched that a tap did not cause.
    ///
    /// Both shapes MEASURED in a real browser (a plain HTTP client gets 403 from both, so they cannot be checked any
    /// other way). Each returns real results while SIGNED OUT, needs no parameter beyond the term, and serves the same
    /// URL to a phone as to a desktop:
    ///   * `https://www.printables.com/search/models?q=dragon` -> "Search models | Printables.com"
    ///   * `https://makerworld.com/en/search/models?keyword=dragon` -> "Search:dragon - MakerWorld"
    func searchURL(_ term: String) -> URL? {
        let q = term.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !q.isEmpty else { return nil }
        var c = URLComponents()
        c.scheme = "https"
        switch self {
        case .printables:
            c.host = "www.printables.com"
            c.path = "/search/models"
            c.queryItems = [URLQueryItem(name: "q", value: q)]
        case .makerworld:
            c.host = "makerworld.com"
            c.path = "/en/search/models"
            c.queryItems = [URLQueryItem(name: "keyword", value: q)]
        case .thingiverse:
            c.host = "www.thingiverse.com"
            c.path = "/search"
            c.queryItems = [URLQueryItem(name: "q", value: q), URLQueryItem(name: "type", value: "things")]
        case .myminifactory:
            c.host = "www.myminifactory.com"
            c.path = "/search/"
            c.queryItems = [URLQueryItem(name: "query", value: q)]
        }
        return c.url
    }

    /// The sites the hub's local search INDEX holds (the keyword fallback when the AI cannot choose). The LIVE AI search covers
    /// all four sites; the index is a file the hub can be given for these two (this hub does not fill one), so the fallback's
    /// notice never claims Thingiverse or MyMiniFactory "was not searched" for lacking from an index that never held them.
    static let aiSearched: [ModelSite] = [.makerworld, .printables]

    /// Whether the site has the customer's own lists (likes, collections, "Mine") reachable through this app. Thingiverse has
    /// none: the hub answers `mine/*` with a 404 "on Thingiverse", so the entry point is hidden rather than shown broken.
    var hasAccountLists: Bool {
        switch self {
        case .makerworld, .printables: return true
        case .thingiverse, .myminifactory: return false
        }
    }

    /// Whether a KEY cannot download from the site, so the file comes from the customer's own signed-in session on its page.
    /// MyMiniFactory's API says its download links are "Available ONLY with Oauth connected User. Not with API key", so the
    /// hub answers `add` with a 403 `sign_in` and the app opens the model's page, where he taps Download and the web view's
    /// download capture keeps the file in his Library (the same door every site's own Download button uses).
    var downloadsOnTheSite: Bool { self == .myminifactory }

    /// The host the site's own pages live on, and any subdomain of it.
    var domain: String {
        switch self {
        case .makerworld: return "makerworld.com"
        case .printables: return "printables.com"
        case .thingiverse: return "thingiverse.com"
        case .myminifactory: return "myminifactory.com"
        }
    }

    /// Who owns a page address, or nil when it belongs to neither site (a sign-in provider, a CDN).
    static func owning(_ url: URL?) -> ModelSite? {
        guard let host = url?.host?.lowercased() else { return nil }
        return allCases.first { host == $0.domain || host.hasSuffix("." + $0.domain) }
    }

    /// Every domain this site's SIGN-IN may live on. MakerWorld is part of Bambu Lab's account system and Printables
    /// signs in through a Prusa account, so their session can sit on the account provider's domain rather than the
    /// site's own. Used to decide which session cookies are kept alive (`SiteCookieKeeper`). The account domains are
    /// NOT observed, because no real sign-in has been made on a test machine; they are the widening that keeps the
    /// login if the session is there.
    var sessionDomains: [String] {
        switch self {
        case .makerworld: return ["makerworld.com", "bambulab.com"]
        case .printables: return ["printables.com", "prusa3d.com"]
        case .thingiverse: return ["thingiverse.com"]
        case .myminifactory: return ["myminifactory.com"]
        }
    }

    /// Whether a domain (or a `WKWebsiteDataRecord.displayName`) belongs to this site's sign-in. Whole-label match:
    /// `notbambulab.com` and `bambulab.com.evil.io` are not it.
    func ownsRecord(named name: String) -> Bool {
        let n = name.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: "."))
        return sessionDomains.contains { n == $0 || n.hasSuffix("." + $0) }
    }

}

// MARK: - What a download is

/// What to do with something the web view was asked to load.
///
/// THE MODEL: a download is an IMPORT. The file goes straight into PrinterPilot's Library (and from there the CAD and
/// slicer pipeline), with no choice to make. Saving a copy to Files, iCloud Drive or Google Drive is a smaller,
/// secondary control offered afterwards.
enum SiteDownload: Equatable {
    /// A model file the Library takes (3MF, STL, G-code), with the name to keep.
    case model(filename: String)
    /// A zip bundle ("ALL MODEL FILES (12 MB)"). Unpacked on the phone so the customer can take what is inside.
    case archive(filename: String)
    /// Something that downloads but is not a model file or a zip (a rar, an image, an unknown type), which the
    /// Library cannot take. Carries the name for the message.
    case unsupported(filename: String)
    /// An ordinary page, image or script: let the browser show it.
    case page

    /// What the Library keeps. STEP/STP and OBJ were added (a `.shapr.step` was refused as "not a single model file";
    /// the CAD kernel is Open CASCADE and reads STEP natively). Mirrors the hub's `library.LIBRARY_ACCEPTED`.
    static let modelSuffixes: Set<String> = ["3mf", "stl", "step", "stp", "obj", "gcode", "gco", "gc"]
    /// A zip is unpacked here. Other archive kinds cannot be opened on the phone and are refused in words.
    static let zipSuffixes: Set<String> = ["zip"]
    static let archiveSuffixes: Set<String> = ["rar", "7z"]

    /// The Library's own rule, applied before upload so a refusal is a sentence on the phone and not a 422
    /// after a long transfer. Mirrors `hub/printerpilot_hub/library.py` `check_suffix` / `INSPECTABLE`.
    static func isModelFile(_ name: String) -> Bool {
        modelSuffixes.contains((name as NSString).pathExtension.lowercased())
    }

    /// Decide from what the server said about a response.
    /// - `isAttachment`: the response carried `Content-Disposition: attachment`.
    /// - `canShow`: the web view can render the MIME type itself (false for 3MF, STL, zip...).
    static func classify(url: URL?, suggestedFilename: String?, isAttachment: Bool, canShow: Bool) -> SiteDownload {
        let name = cleanFilename(suggestedFilename ?? url?.lastPathComponent ?? "")
        let ext = (name as NSString).pathExtension.lowercased()
        if modelSuffixes.contains(ext) { return .model(filename: name) }
        if zipSuffixes.contains(ext) { return .archive(filename: name) }
        if archiveSuffixes.contains(ext) { return .unsupported(filename: name) }
        // A download we cannot name by suffix (an opaque token URL) is still a download if the server said
        // so, but it is not something the Library takes: say so rather than guess a file type.
        if isAttachment || !canShow { return .unsupported(filename: name.isEmpty ? "download" : name) }
        return .page
    }

    /// One plain file name: no folders, no quotes or line breaks (it goes into a multipart header).
    static func cleanFilename(_ raw: String) -> String {
        let base = raw.replacingOccurrences(of: "\\", with: "/").split(separator: "/").last.map(String.init) ?? ""
        // By unicode scalar, not Character: Swift reads "\r\n" as ONE Character that equals neither "\r" nor
        // "\n", so a Character filter lets a CRLF straight through into the multipart header.
        var scalars = String.UnicodeScalarView()
        scalars.append(contentsOf: base.unicodeScalars.filter { $0 != "\"" && !CharacterSet.controlCharacters.contains($0)
                                                                && !CharacterSet.newlines.contains($0) })
        return String(scalars).trimmingCharacters(in: .whitespacesAndNewlines)
    }

    /// The sentence for something the Library cannot take. Says exactly what to tap instead.
    static func refusal(forUnsupported name: String, site: ModelSite) -> String {
        "\(name) is not a model file PrinterPilot can open. Your Library takes 3MF, STL, STEP, OBJ and G-code files, "
            + "and zip files that hold them. On \(site.title), open the model's Files list and tap one of those."
    }
}

// MARK: - Download bookkeeping

/// Which downloads are in flight, where each is being written, and which ones WE cancelled.
///
/// This is the logic that used to sit inside the web view's delegate, where nothing could test it. It holds
/// no WebKit types: a download is identified by any hashable key.
///
/// The cancel set exists because cancelling a download (answering `nil` for its destination) ALSO reports a
/// failure. Without it the refusal sentence we just showed is overwritten by "check your connection", which
/// sends the customer to fix their wifi for a problem that is the file's kind.
final class SiteDownloadTracker<Key: Hashable> {
    struct Entry: Equatable {
        var file: URL?
        var name: String
        var page: URL?
        var title: String?
    }

    /// What to do with a download whose destination the web view is asking for.
    enum Destination: Equatable {
        case save(URL)
        /// Do not save it. `message` is shown to the customer.
        case refuse(message: String)
    }

    let site: ModelSite
    private let tempRoot: URL
    private(set) var entries: [Key: Entry] = [:]
    private var cancelledByUs = Set<Key>()

    init(site: ModelSite, tempRoot: URL = FileManager.default.temporaryDirectory) {
        self.site = site
        self.tempRoot = tempRoot
    }

    func begin(_ key: Key, page: URL?, title: String?) {
        entries[key] = Entry(file: nil, name: "", page: page, title: title)
    }

    func decide(_ key: Key, suggestedFilename: String, url: URL?) -> Destination {
        let name = SiteDownload.cleanFilename(suggestedFilename)
        switch SiteDownload.classify(url: url, suggestedFilename: name, isAttachment: true, canShow: false) {
        case .model(let filename):
            return save(key, filename)
        case .archive(let filename):
            // A zip is kept so it can be unpacked; the model decides what is inside it.
            return save(key, filename)
        case .unsupported(let filename):
            return refuse(key, SiteDownload.refusal(forUnsupported: filename.isEmpty ? "That download" : filename, site: site))
        case .page:
            // Unreachable in practice (a download is classified as an attachment), but if it ever happens it
            // is still a download we will not keep, and the customer is told rather than left guessing.
            return refuse(key, SiteDownload.refusal(forUnsupported: name.isEmpty ? "That download" : name, site: site))
        }
    }

    private func save(_ key: Key, _ filename: String) -> Destination {
        let dir = tempRoot.appendingPathComponent("pp-site-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let dest = dir.appendingPathComponent(filename)
        var e = entries[key] ?? Entry(file: nil, name: "", page: nil, title: nil)
        e.file = dest; e.name = filename
        entries[key] = e
        return .save(dest)
    }

    private func refuse(_ key: Key, _ message: String) -> Destination {
        entries[key] = nil
        cancelledByUs.insert(key)
        return .refuse(message: message)
    }

    /// The download finished: hand back what was saved, once.
    func finished(_ key: Key) -> Entry? {
        cancelledByUs.remove(key)
        return entries.removeValue(forKey: key)
    }

    /// The web view reported a failure. Returns the sentence to show, or nil when there is nothing to say:
    /// we cancelled it ourselves (the reason is already on screen), or it was cancelled by the sheet closing.
    func failed(_ key: Key, error: Error) -> String? {
        let ours = cancelledByUs.remove(key) != nil
        let entry = entries.removeValue(forKey: key)
        if let dir = entry?.file?.deletingLastPathComponent(), dir.lastPathComponent.hasPrefix("pp-site-") {
            try? FileManager.default.removeItem(at: dir)
        }
        let cancelled = (error as NSError).domain == NSURLErrorDomain && (error as NSError).code == NSURLErrorCancelled
        if ours || (cancelled && entry == nil) { return nil }
        return "The download didn't finish. Check your connection and try it again."
    }

    /// The sheet is closing. Forgets everything in flight and removes every temp folder it made. Returns the
    /// keys that were still running, so the caller can cancel them.
    @discardableResult
    func cancelAll() -> [Key] {
        let keys = Array(entries.keys)
        for (key, e) in entries {
            cancelledByUs.insert(key)
            if let dir = e.file?.deletingLastPathComponent(), dir.lastPathComponent.hasPrefix("pp-site-") {
                try? FileManager.default.removeItem(at: dir)
            }
        }
        entries.removeAll()
        return keys
    }
}
