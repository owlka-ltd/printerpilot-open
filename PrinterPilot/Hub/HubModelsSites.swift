import Foundation

// MAKERWORLD AND PRINTABLES AS NATIVE SCREENS: the wire shapes of `docs/HUB-API-CONTRACT.md`, "Model sites, native".
//
// The hub fetches, caches and is polite to the two sites; the phone renders. Every field the contract marks as optional or
// nullable is optional here, and most that it does not mark are optional too, because the hub that answers these was being
// written at the same time as this file and a missing number must cost a blank label, never a screen that will not decode.

/// An id that the hub may send as a string or a number. MakerWorld's design and profile ids are numbers on the site, and
/// Printables' are strings; the contract does not say which the hub forwards, so either decodes and the app always holds text.
@propertyWrapper
struct LenientString: Codable, Hashable, Sendable {
    var wrappedValue: String
    init(wrappedValue: String) { self.wrappedValue = wrappedValue }
    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if let s = try? c.decode(String.self) { wrappedValue = s }
        else if let i = try? c.decode(Int64.self) { wrappedValue = String(i) }
        else if let d = try? c.decode(Double.self) { wrappedValue = String(d) }
        else { throw DecodingError.dataCorruptedError(in: c, debugDescription: "id is neither text nor a number") }
    }
    func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        try c.encode(wrappedValue)
    }
}

/// One element of a list, or nothing when that element is not in a shape this app knows. A list of profiles, files or comments
/// decodes element by element through this, so ONE odd element costs that element, never the whole page (938881: one profile's
/// `photo` arrived as an object and every iPhone build showed "wasn't in a shape this app knows" for the model).
struct LossyElement<T: Decodable>: Decodable {
    let value: T?
    init(from decoder: Decoder) throws { value = try? T(from: decoder) }
}

extension KeyedDecodingContainer {
    /// The list under `key` with every element that does not decode left out; nil when the key is absent or not a list.
    func lossyList<T: Decodable>(_ type: T.Type, forKey key: Key) -> [T]? {
        guard let items = try? decodeIfPresent([LossyElement<T>].self, forKey: key) else { return nil }
        return items.compactMap(\.value)
    }
}

// MARK: - /v1/sites

struct SitesOverview: Codable, Hashable {
    var sites: [SiteInfo]
    var myPrinters: [SitePrinter]
    var myFilaments: [SiteFilament]

    init(sites: [SiteInfo], myPrinters: [SitePrinter], myFilaments: [SiteFilament]) {
        self.sites = sites; self.myPrinters = myPrinters; self.myFilaments = myFilaments
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        sites = try c.decodeIfPresent([SiteInfo].self, forKey: .sites) ?? []
        myPrinters = try c.decodeIfPresent([SitePrinter].self, forKey: .myPrinters) ?? []
        myFilaments = try c.decodeIfPresent([SiteFilament].self, forKey: .myFilaments) ?? []
    }
}

struct SiteInfo: Codable, Hashable {
    var site: String
    var title: String
    var native: Bool?
    /// True when this hub holds no key for a site that needs one, so it cannot search it. Absent on older hubs.
    var needsKey: Bool? = nil
    /// Why this site is not native right now, in words. Shown, with the web view as the way through.
    var whyNot: String?
    /// Null when the hub cannot know (the session lives in the phone's web view).
    var signedIn: Bool?
    var webUrl: String?
}

struct SitePrinter: Codable, Hashable, Identifiable {
    var id: String
    var name: String
    var nozzleMm: Double?
    /// The site's own id for this printer, or nil when the site does not list it.
    var makerworld: String?
    var printables: String?
}

struct SiteFilament: Codable, Hashable {
    var material: String?
    var colour: String?
    var printerId: String?
}

// MARK: - /v1/sites/{site}/browse

struct SiteHome: Codable, Hashable {
    var chips: [SiteChip]
    var sorts: [SiteSort]
    var filters: [SiteFilter]

    init(chips: [SiteChip], sorts: [SiteSort], filters: [SiteFilter]) {
        self.chips = chips; self.sorts = sorts; self.filters = filters
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        chips = try c.decodeIfPresent([SiteChip].self, forKey: .chips) ?? []
        sorts = try c.decodeIfPresent([SiteSort].self, forKey: .sorts) ?? []
        filters = try c.decodeIfPresent([SiteFilter].self, forKey: .filters) ?? []
    }
}

struct SiteChip: Codable, Hashable, Identifiable {
    var id: String
    var title: String
    /// "feed" or "category".
    var kind: String?
}

struct SiteSort: Codable, Hashable, Identifiable {
    var id: String
    var title: String
}

/// One filter the site can REALLY apply. A filter the site cannot do is absent from the schema and so absent from the sheet.
struct SiteFilter: Codable, Hashable, Identifiable {
    /// `toggle` is an on/off filter sent as `<id>=1` (Printables' "Has a ready-made print file", `ready_file`).
    enum Kind: String, Codable { case chips, single, range, printers, filament, toggle, unknown
        init(from decoder: Decoder) throws {
            self = Kind(rawValue: (try? decoder.singleValueContainer().decode(String.self)) ?? "") ?? .unknown
        }
    }
    var id: String
    var title: String
    var kind: Kind
    var options: [SiteFilterOption]?
    var min: Double?
    var max: Double?
    var unit: String?
}

struct SiteFilterOption: Codable, Hashable, Identifiable {
    var id: String
    var title: String
}

// MARK: - Cards and pages

struct SitePerson: Codable, Hashable {
    @LenientString var id: String
    var name: String
    var avatar: String?
    var url: String?
    var followers: Int?
    var modelsCount: Int?

    init(id: String, name: String, avatar: String? = nil, url: String? = nil, followers: Int? = nil, modelsCount: Int? = nil) {
        self.id = id; self.name = name; self.avatar = avatar; self.url = url
        self.followers = followers; self.modelsCount = modelsCount
    }

    /// A comment's author arrives with no `id` (measured against the live hub: `{"name","avatar"}`), and a missing id or
    /// name must cost a blank, not the whole page: the first live model page failed to decode on exactly this.
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        _id = (try? c.decode(LenientString.self, forKey: .id)) ?? LenientString(wrappedValue: "")
        name = ((try? c.decodeIfPresent(String.self, forKey: .name)) ?? nil) ?? ""
        avatar = try? c.decodeIfPresent(String.self, forKey: .avatar)
        url = try? c.decodeIfPresent(String.self, forKey: .url)
        followers = try? c.decodeIfPresent(Int.self, forKey: .followers)
        modelsCount = try? c.decodeIfPresent(Int.self, forKey: .modelsCount)
    }
}

struct SiteCard: Codable, Hashable, Identifiable {
    var site: String
    @LenientString var id: String
    var title: String
    var url: String?
    var image: String?
    var designer: SitePerson?
    var likes: Int?
    var downloads: Int?
    var prints: Int?
    var rating: Double?
    var multicolour: Bool?
    var paid: Bool?
    var badges: [String]?
    /// HIS printer ids this model fits, when the hub knows (contract change). Nil or empty: no badge.
    var fits: [String]?

    init(site: String, id: String, title: String, url: String? = nil, image: String? = nil, designer: SitePerson? = nil,
         likes: Int? = nil, downloads: Int? = nil, prints: Int? = nil, rating: Double? = nil, multicolour: Bool? = nil,
         paid: Bool? = false, badges: [String]? = nil, fits: [String]? = nil) {
        self.site = site; self.id = id; self.title = title; self.url = url; self.image = image; self.designer = designer
        self.likes = likes; self.downloads = downloads; self.prints = prints; self.rating = rating
        self.multicolour = multicolour; self.paid = paid; self.badges = badges; self.fits = fits
    }
}

struct SiteCardPage: Codable, Hashable {
    var items: [SiteCard]
    var cursor: String?
    var total: Int?
    var stale: Bool?
    /// The hub's own sentences about what it did with a filter (e.g. MakerWorld has no SV08 Max profiles).
    var notes: [String]?
    /// MakerWorld "Collections": the person's folders (name, count, cover). Their models come from opening one.
    var collections: [SiteCollection]?

    init(items: [SiteCard], cursor: String? = nil, total: Int? = nil, stale: Bool? = false, notes: [String]? = nil,
         collections: [SiteCollection]? = nil) {
        self.items = items; self.cursor = cursor; self.total = total; self.stale = stale; self.notes = notes
        self.collections = collections
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        items = try c.decodeIfPresent([SiteCard].self, forKey: .items) ?? []
        cursor = try c.decodeIfPresent(LenientString.self, forKey: .cursor)?.wrappedValue
        total = try c.decodeIfPresent(Int.self, forKey: .total)
        stale = try c.decodeIfPresent(Bool.self, forKey: .stale)
        notes = try c.decodeIfPresent([String].self, forKey: .notes)
        collections = try? c.decodeIfPresent([SiteCollection].self, forKey: .collections)
    }
}

/// One of the person's MakerWorld collection folders.
struct SiteCollection: Codable, Hashable, Identifiable {
    var id: String
    var title: String
    var count: Int?
    var image: String?
    var `private`: Bool?

    /// "7 models", "1 model", or nothing when the site gave no count.
    var countLine: String? {
        guard let count else { return nil }
        return count == 1 ? "1 model" : "\(count) models"
    }
}

struct SiteImage: Codable, Hashable {
    var url: String
    var thumb: String?
}

/// SAFE TEXT, made by the hub from the site's HTML: a paragraph, a heading, a bullet or a picture. Never HTML.
struct SiteBlock: Codable, Hashable {
    var type: String
    var text: String?
    var url: String?
}

struct SiteLicence: Codable, Hashable {
    var code: String?
    var name: String?
    /// False means the designer does not allow commercial use. Shown prominently and again on Print this.
    var commercialOk: Bool?
    var remixOk: Bool?
    var note: String?
}

struct SiteStats: Codable, Hashable {
    var likes: Int?
    var downloads: Int?
    var prints: Int?
    var makes: Int?
    var rating: Double?
    var ratings: Int?
    var comments: Int?
}

struct SiteColour: Codable, Hashable {
    var material: String?
    var colour: String?
}

struct SiteMatch: Codable, Hashable {
    /// The id of HIS printer this profile fits, or nil.
    var printerId: String?
    /// True: it uses filament he has loaded. Nil: the hub could not tell.
    var filament: Bool?
    /// HIS printer ids the profile's model fits on (measured by the hub), beyond the one it was made for.
    var fits: [String]?

    init(printerId: String?, filament: Bool?, fits: [String]? = nil) { self.printerId = printerId; self.filament = filament; self.fits = fits }
}

/// `GET /v1/sites/{site}/models/{id}/fits`: whether the model fits each of HIS printers, measured by the hub (on Printables it
/// downloads the file to measure it, so this can take a few seconds and is asked for after the page has drawn).
struct SiteFits: Codable, Hashable {
    var printers: [SiteFit]
    var headline: String?
    init(printers: [SiteFit], headline: String?) { self.printers = printers; self.headline = headline }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        printers = try c.decodeIfPresent([SiteFit].self, forKey: .printers) ?? []
        headline = try c.decodeIfPresent(String.self, forKey: .headline)
    }
}

/// `POST /v1/sites/{site}/models/{id}/measure`: the hub path of ONE readable model file of a site model that is not in the Library
/// (the hub fetched it politely and cached it). The path goes to `POST /v1/adapt/fits` and nowhere else: nothing was added.
struct SiteMeasured: Codable, Hashable {
    var path: String
    var name: String
    var fileId: String?
    init(path: String, name: String, fileId: String? = nil) { self.path = path; self.name = name; self.fileId = fileId }
}

/// A smaller file of the same site model that fits: its name and how many fit. The verdict itself stays "too big".
struct SiteSmallerFile: Codable, Hashable {
    var name: String
    var copies: Int?
}

struct SiteFit: Codable, Hashable, Identifiable {
    enum Verdict: String, Codable { case fits, tooBig = "too_big", unknown
        init(from decoder: Decoder) throws {
            self = Verdict(rawValue: (try? decoder.singleValueContainer().decode(String.self)) ?? "") ?? .unknown
        }
    }
    var printerId: String
    var name: String
    var verdict: Verdict
    var copies: Int?
    /// The hub's sentence for the verdict ("It is 420 mm long and the U1's bed is 270 mm.").
    var basis: String?
    /// Set when the file measured is too big but a SMALLER file of the same model fits this printer (a sized variant).
    var smaller: SiteSmallerFile?
    var id: String { printerId }
}

/// A MakerWorld print profile.
struct SiteProfile: Codable, Hashable, Identifiable {
    @LenientString var id: String
    var title: String?
    var printer: String?
    var nozzleMm: Double?
    var seconds: Double?
    var grams: Double?
    var plates: Int?
    var colours: [SiteColour]?
    var needsAms: Bool?
    var matches: SiteMatch?
    /// The address of a real print's photo. A hub sent MakerWorld's as `{url, by}`: both shapes read.
    var photo: String?
    /// Who took `photo`, when it is not the designer.
    var photoBy: String?

    private struct PhotoObject: Decodable { var url: String?; var by: String? }

    /// Only the id is needed: every other field is a label, and a label the app cannot read is left blank rather than failing
    /// the profile (and, before `lossyList`, the page).
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        _id = try c.decode(LenientString.self, forKey: .id)
        title = try? c.decodeIfPresent(String.self, forKey: .title)
        printer = try? c.decodeIfPresent(String.self, forKey: .printer)
        nozzleMm = try? c.decodeIfPresent(Double.self, forKey: .nozzleMm)
        seconds = try? c.decodeIfPresent(Double.self, forKey: .seconds)
        grams = try? c.decodeIfPresent(Double.self, forKey: .grams)
        plates = try? c.decodeIfPresent(Int.self, forKey: .plates)
        colours = c.lossyList(SiteColour.self, forKey: .colours)
        needsAms = try? c.decodeIfPresent(Bool.self, forKey: .needsAms)
        matches = try? c.decodeIfPresent(SiteMatch.self, forKey: .matches)
        if let s = try? c.decodeIfPresent(String.self, forKey: .photo) {
            photo = s
        } else if let o = try? c.decodeIfPresent(PhotoObject.self, forKey: .photo) {
            photo = o.url; photoBy = o.by
        }
        if let by = try? c.decodeIfPresent(String.self, forKey: .photoBy) { photoBy = by }
    }

    init(id: String, title: String?, printer: String?, nozzleMm: Double?, seconds: Double?, grams: Double?, plates: Int?,
         colours: [SiteColour]?, needsAms: Bool?, matches: SiteMatch?, photo: String? = nil) {
        self.id = id; self.title = title; self.printer = printer; self.nozzleMm = nozzleMm; self.seconds = seconds
        self.grams = grams; self.plates = plates; self.colours = colours; self.needsAms = needsAms
        self.matches = matches; self.photo = photo
    }
}

/// A Printables file.
struct SiteFile: Codable, Hashable, Identifiable {
    @LenientString var id: String
    var name: String
    /// "stl", "3mf", "gcode", "step" or "other".
    var kind: String?
    var size: Int?
    var printer: String?
    var seconds: Double?
    var grams: Double?
    /// "site" when the file can only be downloaded from the customer's own signed-in session on the site's page (MyMiniFactory).
    var download: String?
    var needsSiteDownload: Bool { download == "site" }

    init(id: String, name: String, kind: String?, size: Int?, printer: String? = nil, seconds: Double? = nil, grams: Double? = nil,
         download: String? = nil) {
        self.id = id; self.name = name; self.kind = kind; self.size = size; self.printer = printer
        self.seconds = seconds; self.grams = grams; self.download = download
    }
}

struct SiteComment: Codable, Hashable, Identifiable {
    @LenientString var id: String
    var author: SitePerson?
    var text: String?
    var rating: Double?
    var isMake: Bool?
    var images: [String]?
    var created: String?

    init(id: String, author: SitePerson?, text: String?, rating: Double? = nil, isMake: Bool? = false,
         images: [String]? = nil, created: String? = nil) {
        self.id = id; self.author = author; self.text = text; self.rating = rating
        self.isMake = isMake; self.images = images; self.created = created
    }
}

struct SiteCommentPage: Codable, Hashable {
    var items: [SiteComment]
    var cursor: String?
    init(items: [SiteComment], cursor: String? = nil) { self.items = items; self.cursor = cursor }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        items = try c.decodeIfPresent([SiteComment].self, forKey: .items) ?? []
        cursor = try c.decodeIfPresent(LenientString.self, forKey: .cursor)?.wrappedValue
    }
}

struct SiteDesignerPage: Codable, Hashable {
    var designer: SitePerson
    var items: [SiteCard]
    var cursor: String?
    init(designer: SitePerson, items: [SiteCard], cursor: String? = nil) {
        self.designer = designer; self.items = items; self.cursor = cursor
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        designer = try c.decode(SitePerson.self, forKey: .designer)
        items = try c.decodeIfPresent([SiteCard].self, forKey: .items) ?? []
        cursor = try c.decodeIfPresent(LenientString.self, forKey: .cursor)?.wrappedValue
    }
}

struct SiteSource: Codable, Hashable {
    var site: String?
    var url: String?
    var id: String?
    init(site: String?, url: String?, id: String?) { self.site = site; self.url = url; self.id = id }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        site = try c.decodeIfPresent(String.self, forKey: .site)
        url = try c.decodeIfPresent(String.self, forKey: .url)
        id = try c.decodeIfPresent(LenientString.self, forKey: .id)?.wrappedValue
    }
}

struct SiteModelPage: Codable, Hashable {
    var site: String
    @LenientString var id: String
    var title: String
    var url: String?
    var images: [SiteImage]?
    var designer: SitePerson?
    var description: [SiteBlock]?
    var licence: SiteLicence?
    var stats: SiteStats?
    var profiles: [SiteProfile]?
    var files: [SiteFile]?
    var commentsPreview: [SiteComment]?
    var tags: [String]?
    var paid: Bool?
    /// True when this is a saved copy (the hub or the site could not be asked).
    var stale: Bool?
    var source: SiteSource?

    init(site: String, id: String, title: String, url: String? = nil, images: [SiteImage]? = nil, designer: SitePerson? = nil,
         description: [SiteBlock]? = nil, licence: SiteLicence? = nil, stats: SiteStats? = nil, profiles: [SiteProfile]? = nil,
         files: [SiteFile]? = nil, commentsPreview: [SiteComment]? = nil, tags: [String]? = nil, paid: Bool? = false,
         stale: Bool? = false, source: SiteSource? = nil) {
        self.site = site; self.id = id; self.title = title; self.url = url; self.images = images; self.designer = designer
        self.description = description; self.licence = licence; self.stats = stats; self.profiles = profiles
        self.files = files; self.commentsPreview = commentsPreview; self.tags = tags; self.paid = paid
        self.stale = stale; self.source = source
    }

    /// THE PAGE NEVER FAILS ON A PART OF ITSELF. Only the site, id and title are required; every list drops the elements it cannot read
    /// and every section the app cannot read is left out, so a hub that adds or reshapes one field costs that field. Before this, one
    /// profile's `photo` failed the whole page and with it Add to Library (938881).
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        site = try c.decode(String.self, forKey: .site)
        _id = try c.decode(LenientString.self, forKey: .id)
        title = try c.decode(String.self, forKey: .title)
        url = try? c.decodeIfPresent(String.self, forKey: .url)
        images = c.lossyList(SiteImage.self, forKey: .images)
        designer = try? c.decodeIfPresent(SitePerson.self, forKey: .designer)
        description = c.lossyList(SiteBlock.self, forKey: .description)
        licence = try? c.decodeIfPresent(SiteLicence.self, forKey: .licence)
        stats = try? c.decodeIfPresent(SiteStats.self, forKey: .stats)
        profiles = c.lossyList(SiteProfile.self, forKey: .profiles)
        files = c.lossyList(SiteFile.self, forKey: .files)
        commentsPreview = c.lossyList(SiteComment.self, forKey: .commentsPreview)
        tags = c.lossyList(String.self, forKey: .tags)
        paid = try? c.decodeIfPresent(Bool.self, forKey: .paid)
        stale = try? c.decodeIfPresent(Bool.self, forKey: .stale)
        source = try? c.decodeIfPresent(SiteSource.self, forKey: .source)
    }

    /// A page with only what a card already knows, so the model page opens INSTANTLY while the rest loads.
    init(seed card: SiteCard) {
        self.init(site: card.site, id: card.id, title: card.title, url: card.url,
                  images: card.image.map { [SiteImage(url: $0, thumb: $0)] }, designer: card.designer,
                  stats: SiteStats(likes: card.likes, downloads: card.downloads, prints: card.prints, rating: card.rating),
                  paid: card.paid)
    }

    /// The card for this page, for the offline "recently viewed" list.
    var card: SiteCard {
        SiteCard(site: site, id: id, title: title, url: url, image: images?.first?.thumb ?? images?.first?.url, designer: designer,
                 likes: stats?.likes, downloads: stats?.downloads, prints: stats?.prints, rating: stats?.rating, paid: paid)
    }
}

// MARK: - Asking for things

/// `GET /v1/sites/{site}/models` as data: the search words, the chip, the sort, the cursor and the filters, turned into
/// query parameters in ONE place so both transports and the mock ask the same way.
struct SiteQuery: Hashable {
    var q: String = ""
    var chip: String?
    var sort: String?
    var cursor: String?
    /// Filter parameters, already in the hub's names (`printers`, `nozzle`, `time_min`, ...). See `SiteFilterState.params`.
    var filters: [String: String] = [:]

    /// Sorted by name so a request is the same bytes every time (and a cache key is stable).
    var items: [(String, String)] {
        var out: [(String, String)] = []
        let words = q.trimmingCharacters(in: .whitespacesAndNewlines)
        if !words.isEmpty { out.append(("q", words)) }
        if let chip, !chip.isEmpty { out.append(("chip", chip)) }
        if let sort, !sort.isEmpty { out.append(("sort", sort)) }
        if let cursor, !cursor.isEmpty { out.append(("cursor", cursor)) }
        for (k, v) in filters where !v.isEmpty { out.append((k, v)) }
        return out.sorted { $0.0 < $1.0 }
    }

    static func == (a: SiteQuery, b: SiteQuery) -> Bool {
        a.items.map { "\($0.0)=\($0.1)" } == b.items.map { "\($0.0)=\($0.1)" }
    }
    func hash(into h: inout Hasher) { for (k, v) in items { h.combine(k); h.combine(v) } }
}

enum SiteMineKind: String, CaseIterable, Identifiable {
    case likes, collections, downloads
    var id: String { rawValue }
    var title: String {
        switch self {
        case .likes: return "Likes"
        case .collections: return "Collections"
        case .downloads: return "Downloads"
        }
    }
}

/// What `POST /v1/sites/{site}/normalise` is asked to make of a raw answer.
enum SiteNormaliseKind: String { case cards, collections, model, comments, download }

/// `POST /v1/sites/{site}/models/{id}/add`.
struct SiteAddRequest: Hashable {
    var fileId: String?
    var profileId: String?
    /// MakerWorld only: the signed file address the phone fetched in its own session.
    var downloadUrl: String?

    var json: [String: Any] {
        var b: [String: Any] = [:]
        if let fileId { b["file_id"] = fileId }
        if let profileId { b["profile_id"] = profileId }
        if let downloadUrl { b["download_url"] = downloadUrl }
        return b
    }
}

// MARK: - The two answers that are not data

/// The hub's `409 fetch_via_client`: make this ONE request in the phone's own signed-in web session for the site, then post
/// the raw answer to `/normalise` as `kind`.
struct SiteClientFetch: Codable, Hashable, Error {
    var site: String
    var origin: String
    var method: String?
    var path: String
    /// The request body, as JSON text, when there is one.
    var body: String?
    /// Filled from the envelope, not from `fetch_via_client` itself.
    var kind: String?
    /// The envelope's `context`, as raw JSON (numbers and arrays kept): it must go back to `/normalise` UNCHANGED, because
    /// the hub reads its paging `offset` and its `notes` from it. Not part of the instruction's own JSON.
    var context: Data?

    init(site: String, origin: String, method: String? = "GET", path: String, body: String? = nil, kind: String? = nil,
         context: Data? = nil) {
        self.site = site; self.origin = origin; self.method = method; self.path = path; self.body = body; self.kind = kind
        self.context = context
    }

    private enum CodingKeys: String, CodingKey { case site, origin, method, path, body, kind }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        site = try c.decode(String.self, forKey: .site)
        origin = try c.decode(String.self, forKey: .origin)
        method = try c.decodeIfPresent(String.self, forKey: .method)
        path = try c.decode(String.self, forKey: .path)
        kind = try c.decodeIfPresent(String.self, forKey: .kind)
        // A body may arrive as text or as JSON; either way it travels to the page as text.
        if let s = try? c.decodeIfPresent(String.self, forKey: .body) { body = s }
        else if let any = try? c.decodeIfPresent(JSONAny.self, forKey: .body),
                let data = try? JSONSerialization.data(withJSONObject: any.value, options: [.fragmentsAllowed]) {
            body = String(data: data, encoding: .utf8)
        } else { body = nil }
    }
}

/// Any JSON value, only to re-serialise a `fetch_via_client.body` that came as an object.
private struct JSONAny: Decodable {
    let value: Any
    init(from decoder: Decoder) throws {
        if var a = try? decoder.unkeyedContainer() {
            var out: [Any] = []
            while !a.isAtEnd { out.append(try a.decode(JSONAny.self).value) }
            value = out
        } else if let o = try? decoder.container(keyedBy: AnyKey.self) {
            var out: [String: Any] = [:]
            for k in o.allKeys { out[k.stringValue] = try o.decode(JSONAny.self, forKey: k).value }
            value = out
        } else {
            let s = try decoder.singleValueContainer()
            if s.decodeNil() { value = NSNull() }
            else if let b = try? s.decode(Bool.self) { value = b }
            else if let d = try? s.decode(Double.self) { value = d }
            else { value = try s.decode(String.self) }
        }
    }
    struct AnyKey: CodingKey {
        var stringValue: String; var intValue: Int? { nil }
        init?(stringValue: String) { self.stringValue = stringValue }
        init?(intValue: Int) { return nil }
    }
}

/// A site the hub is backing off from (the courtesy rules), or one it cannot reach: the hub's sentence, what to do, and the
/// page to open in the web view instead. Never a dead end.
struct SiteBackedOff: Error, Hashable {
    var error: String
    var fix: String
    var fallbackUrl: String?
    var sentence: String { [error, fix].filter { !$0.isEmpty }.joined(separator: " ") }
}

/// The status mapping for every `/v1/sites` route, shared by the direct and the relay client so a refusal reads the same.
enum SitesWire {
    static func result(status: Int, data: Data) throws -> Data {
        switch status {
        case 200..<300: return data
        case 401: throw HubError.unauthorized
        case 409:
            struct Envelope: Decodable { var fetchViaClient: SiteClientFetch?; var kind: String? }
            if let e = try? HubCoding.makeDecoder().decode(Envelope.self, from: data), var f = e.fetchViaClient {
                if f.kind == nil { f.kind = e.kind }
                // The envelope's context, kept as the hub wrote it (an `offset` is a number, `notes` an array).
                if let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any], let ctx = obj["context"] as? [String: Any] {
                    f.context = try? JSONSerialization.data(withJSONObject: ctx)
                }
                throw f
            }
            throw HubError.server(status: 409, message: HTTPHubClient.errorText(data))
        case 503:
            struct Words: Decodable { var error: String?; var reason: String?; var fix: String?; var fallbackUrl: String? }
            let w = try? HubCoding.makeDecoder().decode(Words.self, from: data)
            // A 503 with no words is the hub's kill switch, which the rest of the app already explains.
            guard let w, w.error != nil || w.reason != nil || w.fallbackUrl != nil else { throw HubError.killSwitch }
            throw SiteBackedOff(error: w.error ?? w.reason ?? "", fix: w.fix ?? "", fallbackUrl: w.fallbackUrl)
        default:
            struct Words: Decodable { var reason: String?; var error: String?; var fix: String?; var fallbackUrl: String? }
            let w = try? HubCoding.makeDecoder().decode(Words.self, from: data)
            if status == 404, w?.reason == nil, w?.error == nil { throw HubError.notFound }
            if let w, w.fallbackUrl != nil || w.reason != nil || w.error != nil {
                throw SiteBackedOff(error: w.reason ?? w.error ?? "The hub could not get that (error \(status)).",
                                    fix: w.fix ?? "", fallbackUrl: w.fallbackUrl)
            }
            throw HubError.server(status: status, message: HTTPHubClient.errorText(data))
        }
    }

    /// The body of `POST /normalise`. `payload` is the site's raw answer; it must be JSON (a non-JSON answer is a sign-in or a
    /// bot check, which the caller shows to the customer instead of posting).
    static func normaliseBody(kind: SiteNormaliseKind, payload: Data, context: Data) throws -> Data {
        let raw = try JSONSerialization.jsonObject(with: payload, options: [.fragmentsAllowed])
        let ctx = (try? JSONSerialization.jsonObject(with: context)) as? [String: Any] ?? [:]
        return try JSONSerialization.data(withJSONObject: ["kind": kind.rawValue, "payload": raw, "context": ctx])
    }

    /// The caller's context with the 409's own context on top: the hub's values win, because it is the hub that knows which
    /// page this was (`offset`) and what it wants said about it (`notes`).
    static func mergedContext(hub: Data?, caller: [String: String]) -> Data {
        var out: [String: Any] = caller
        if let hub, let obj = (try? JSONSerialization.jsonObject(with: hub)) as? [String: Any] {
            for (k, v) in obj { out[k] = v }
        }
        return (try? JSONSerialization.data(withJSONObject: out)) ?? Data("{}".utf8)
    }

    static func path(_ site: String, _ rest: String = "") -> String {
        "/v1/sites/\(seg(site))\(rest)"
    }

    /// An id as one path segment. Site ids are numbers or slugs; anything else (a slash, a query mark) is dropped rather than
    /// escaped, because the direct client's `URLComponents.path` escapes again and a pre-escaped id would arrive as `%25..`.
    static func seg(_ id: String) -> String {
        String(id.unicodeScalars.filter { CharacterSet.alphanumerics.contains($0) || "-_.".unicodeScalars.contains($0) }
            .map(Character.init))
    }

    static func addedItem(_ data: Data) throws -> LibraryItem {
        struct Body: Decodable { var item: LibraryItem }
        if let b = try? HubCoding.makeDecoder().decode(Body.self, from: data) { return b.item }
        return try HubCoding.decode(LibraryItem.self, from: data)
    }
}
