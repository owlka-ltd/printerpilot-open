import Foundation

/// `POST /v1/print-files/find-original`: where the model behind a print might be. Candidates for the CUSTOMER to choose
/// between; the hub never links one by itself.
///
/// Decoding is forgiving for the same reason `PrintFiles` is: a field of an unexpected shape costs one row, not the answer.
struct FindOriginalResult: Decodable, Equatable {
    var query: String
    var local: [LocalCandidate]
    var online: [OnlineCandidate]
    var onlineNote: String?
    var shapeNote: String?
    /// The printed size (a, b, z) in mm when the hub measured it from the G-code; nil when it could not.
    var printedSizeMm: [Double]?
    /// The places that were looked in, as labels ("Your Library", "Downloads"...), so "nothing found" can say where.
    var searched: [String]

    struct LocalCandidate: Decodable, Equatable, Identifiable {
        var path: String
        var name: String
        var `where`: String
        var size: Int?
        var modified: String?
        var libraryId: String?
        var score: Double?
        /// A fraction: 0.6 means this model printed at 60% is the size of the print. nil: no size match.
        var scale: Double?
        var why: String
        var id: String { path }

        init(path: String, name: String, where place: String = "", size: Int? = nil, modified: String? = nil,
             libraryId: String? = nil, score: Double? = nil, scale: Double? = nil, why: String = "") {
            self.path = path; self.name = name; self.where = place; self.size = size; self.modified = modified
            self.libraryId = libraryId; self.score = score; self.scale = scale; self.why = why
        }

        enum CodingKeys: String, CodingKey { case path, name, `where`, size, modified, libraryId, score, scale, why }
        init(from d: Decoder) throws {
            let c = try d.container(keyedBy: CodingKeys.self)
            path = try c.decode(String.self, forKey: .path)
            name = (try? c.decodeIfPresent(String.self, forKey: .name)) ?? (path as NSString).lastPathComponent
            `where` = (try? c.decodeIfPresent(String.self, forKey: .where)) ?? ""
            size = try? c.decodeIfPresent(Int.self, forKey: .size)
            modified = try? c.decodeIfPresent(String.self, forKey: .modified)
            libraryId = try? c.decodeIfPresent(String.self, forKey: .libraryId)
            score = try? c.decodeIfPresent(Double.self, forKey: .score)
            scale = try? c.decodeIfPresent(Double.self, forKey: .scale)
            why = (try? c.decodeIfPresent(String.self, forKey: .why)) ?? ""
        }
    }

    struct OnlineCandidate: Decodable, Equatable, Identifiable {
        /// `makerworld` or `printables` (a newer hub may say another).
        var site: String
        var title: String
        var url: String
        var thumbUrl: String?
        /// The site's cover, served by the hub (`/v1/print-files/online-picture/{id}`), so it loads like every other picture.
        var pictureUrl: String?
        var designer: String?
        var id: String { url }

        init(site: String, title: String, url: String, thumbUrl: String? = nil, designer: String? = nil) {
            self.site = site; self.title = title; self.url = url; self.thumbUrl = thumbUrl; self.designer = designer
        }

        enum CodingKeys: String, CodingKey { case site, title, url, thumbUrl, pictureUrl, designer }
        init(from d: Decoder) throws {
            let c = try d.container(keyedBy: CodingKeys.self)
            site = (try? c.decodeIfPresent(String.self, forKey: .site)) ?? ""
            title = (try? c.decodeIfPresent(String.self, forKey: .title)) ?? ""
            url = try c.decode(String.self, forKey: .url)
            thumbUrl = try? c.decodeIfPresent(String.self, forKey: .thumbUrl)
            pictureUrl = (try? c.decodeIfPresent(String.self, forKey: .pictureUrl)).flatMap { $0.hasPrefix("/v1/") ? $0 : nil }
            designer = try? c.decodeIfPresent(String.self, forKey: .designer)
        }
    }

    init(query: String = "", local: [LocalCandidate] = [], online: [OnlineCandidate] = [], onlineNote: String? = nil,
         shapeNote: String? = nil, printedSizeMm: [Double]? = nil, searched: [String] = []) {
        self.query = query; self.local = local; self.online = online; self.onlineNote = onlineNote
        self.shapeNote = shapeNote; self.printedSizeMm = printedSizeMm; self.searched = searched
    }

    enum CodingKeys: String, CodingKey { case query, local, online, onlineNote, shapeNote, printedSizeMm, searched }
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        query = (try? c.decodeIfPresent(String.self, forKey: .query)) ?? ""
        local = Self.lossy(c, .local)
        online = Self.lossy(c, .online)
        onlineNote = try? c.decodeIfPresent(String.self, forKey: .onlineNote)
        shapeNote = try? c.decodeIfPresent(String.self, forKey: .shapeNote)
        printedSizeMm = try? c.decodeIfPresent([Double].self, forKey: .printedSizeMm)
        searched = (try? c.decodeIfPresent([String].self, forKey: .searched)) ?? []
    }

    /// An array whose bad elements are skipped instead of failing the whole answer.
    private static func lossy<T: Decodable>(_ c: KeyedDecodingContainer<CodingKeys>, _ key: CodingKeys) -> [T] {
        guard var arr = try? c.nestedUnkeyedContainer(forKey: key) else { return [] }
        var out: [T] = []
        while !arr.isAtEnd {
            if let v = try? arr.decode(T.self) { out.append(v) } else { _ = try? arr.decode(Skip.self) }
        }
        return out
    }
    private struct Skip: Decodable {}
}
