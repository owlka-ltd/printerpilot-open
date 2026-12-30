import Foundation

// His own named collections of models to print one day (docs/HUB-API-CONTRACT.md, "Lists"). A list never prints:
// "Queue this" is a `POST /v1/queue` with the item's library id or link. An item is a reference, so deleting an item
// or a list deletes no model and no file. Keys are snake_case. Every field the hub could leave out is optional or
// defaulted, so an older or newer hub does not break the screen.

struct ListItem: Codable, Hashable, Identifiable {
    enum Kind: String, Codable, Hashable {
        case library, link
        init(from decoder: Decoder) throws {
            let raw = (try? decoder.singleValueContainer().decode(String.self)) ?? "link"
            self = Kind(rawValue: raw) ?? .link
        }
    }
    var id: String
    var kind: Kind
    var addedAt: Date?
    /// A path on the hub (`/v1/lists/{id}/items/{item}/picture`). nil = nothing to ask for.
    var pictureUrl: String?
    var title: String
    var detail: String
    /// True when the model it pointed at is no longer in the Library. The row stays, and says so.
    var missing: Bool
    var libraryId: String?
    var path: String?
    var sourceUrl: String?
    var url: String?
    var site: String?

    init(id: String, kind: Kind, title: String, detail: String = "", pictureUrl: String? = nil, missing: Bool = false,
         addedAt: Date? = nil, libraryId: String? = nil, path: String? = nil, sourceUrl: String? = nil,
         url: String? = nil, site: String? = nil) {
        self.id = id; self.kind = kind; self.title = title; self.detail = detail; self.pictureUrl = pictureUrl
        self.missing = missing; self.addedAt = addedAt; self.libraryId = libraryId; self.path = path
        self.sourceUrl = sourceUrl; self.url = url; self.site = site
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        kind = try c.decodeIfPresent(Kind.self, forKey: .kind) ?? .link
        addedAt = try? c.decodeIfPresent(Date.self, forKey: .addedAt)
        pictureUrl = try c.decodeIfPresent(String.self, forKey: .pictureUrl)
        title = try c.decodeIfPresent(String.self, forKey: .title) ?? ""
        detail = try c.decodeIfPresent(String.self, forKey: .detail) ?? ""
        missing = try c.decodeIfPresent(Bool.self, forKey: .missing) ?? false
        libraryId = try c.decodeIfPresent(String.self, forKey: .libraryId)
        path = try c.decodeIfPresent(String.self, forKey: .path)
        sourceUrl = try c.decodeIfPresent(String.self, forKey: .sourceUrl)
        url = try c.decodeIfPresent(String.self, forKey: .url)
        site = try c.decodeIfPresent(String.self, forKey: .site)
    }
}

struct PrintList: Codable, Hashable, Identifiable {
    var id: String
    var name: String
    /// The default list ("To print") can be renamed and never deleted.
    var isDefault: Bool
    var items: [ListItem]

    private enum CodingKeys: String, CodingKey { case id, name, `default`, items }
    init(id: String, name: String, isDefault: Bool = false, items: [ListItem] = []) {
        self.id = id; self.name = name; self.isDefault = isDefault; self.items = items
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decodeIfPresent(String.self, forKey: .name) ?? ""
        isDefault = try c.decodeIfPresent(Bool.self, forKey: .default) ?? false
        items = try c.decodeIfPresent([ListItem].self, forKey: .items) ?? []
    }
    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(id, forKey: .id); try c.encode(name, forKey: .name)
        try c.encode(isDefault, forKey: .default); try c.encode(items, forKey: .items)
    }
}

/// `{lists: [...]}` plus, after a create, the new list's id (`created`) and, after an add, the item's id (`item`) and
/// whether it was new (`created: false` = it was already on that list).
struct ListsSnapshot: Decodable, Equatable {
    var lists: [PrintList]
    var createdListId: String?
    var item: String?
    var alreadyThere: Bool

    init(lists: [PrintList] = [], createdListId: String? = nil, item: String? = nil, alreadyThere: Bool = false) {
        self.lists = lists; self.createdListId = createdListId; self.item = item; self.alreadyThere = alreadyThere
    }
    private enum CodingKeys: String, CodingKey { case lists, created, item }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        lists = try c.decodeIfPresent([PrintList].self, forKey: .lists) ?? []
        item = try c.decodeIfPresent(String.self, forKey: .item)
        // `created` is a list id after a list create, and a bool after an item add.
        if let s = try? c.decodeIfPresent(String.self, forKey: .created) { createdListId = s; alreadyThere = false }
        else if let b = try? c.decodeIfPresent(Bool.self, forKey: .created) { alreadyThere = (b == false) }
        else { alreadyThere = false }
    }
}

/// `POST /v1/lists/{id}/items`: a Library model by id, or a site page by address.
struct ListAddRequest: Encodable, Equatable {
    var libraryId: String? = nil
    var url: String? = nil
    var title: String? = nil
    var thumbnailUrl: String? = nil
}
struct ListNameRequest: Encodable, Equatable { var name: String }
struct ListOrderRequest: Encodable, Equatable { var order: [String] }
struct ListMoveRequest: Encodable, Equatable { var list: String }

/// A refusal from the lists routes, in the hub's own words.
struct ListFailure: Error, Equatable {
    var status: Int
    var reason: String
    var fix: String
    var message: String { [reason, fix].filter { !$0.isEmpty }.joined(separator: " ") }
}

/// What to put on a list: one model from the Library, or one page on a site. This is the single value every "Add to list" and
/// "Add to queue" entry point builds, so the Make tab, the site pages and the native MakerWorld / Printables screens all call
/// the same code with the same shape.
struct ListSubject: Hashable, Identifiable {
    var libraryId: String?
    var url: String?
    var title: String
    var thumbnailUrl: String?
    var id: String { libraryId.map { "lib:\($0)" } ?? "url:\(url ?? title)" }

    static func library(id: String, title: String) -> ListSubject { ListSubject(libraryId: id, url: nil, title: title, thumbnailUrl: nil) }
    static func link(url: String, title: String, thumbnailUrl: String? = nil) -> ListSubject {
        ListSubject(libraryId: nil, url: url, title: title, thumbnailUrl: thumbnailUrl)
    }
    var listRequest: ListAddRequest {
        libraryId != nil ? ListAddRequest(libraryId: libraryId) : ListAddRequest(url: url, title: title, thumbnailUrl: thumbnailUrl)
    }
    func queueRequest(queue: String?, replaces: String? = nil) -> AddToQueueRequest {
        libraryId != nil
            ? AddToQueueRequest(queue: queue, libraryId: libraryId, replaces: replaces)
            : AddToQueueRequest(name: title, queue: queue, url: url, title: title, thumbnailUrl: thumbnailUrl, replaces: replaces)
    }
}
