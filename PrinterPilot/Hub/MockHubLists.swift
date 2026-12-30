import Foundation

/// The mock hub's lists: the same rules as the real one (hub/printerpilot_hub/lists.py), small enough to read. A list holds
/// references, so removing an item or a list touches no model. The default list ("To print") can be renamed, never deleted.
extension MockHub {
    static func fixtureLists(rich: Bool = false) -> [PrintList] {
        guard rich else { return [PrintList(id: "list-to-print", name: "To print", isDefault: true)] }
        func pic(_ l: String, _ i: String) -> String { "/v1/lists/\(l)/items/\(i)/picture" }
        return [
            PrintList(id: "list-to-print", name: "To print", isDefault: true, items: [
                ListItem(id: "li-lighthouse", kind: .library, title: "Tall lighthouse", detail: "3MF, in your Library",
                         pictureUrl: pic("list-to-print", "li-lighthouse"), libraryId: "model-lighthouse"),
                ListItem(id: "li-dragon", kind: .link, title: "Articulated dragon", detail: "MakerWorld",
                         pictureUrl: pic("list-to-print", "li-dragon"), url: "https://makerworld.com/en/models/12345", site: "makerworld"),
                ListItem(id: "li-gridfinity", kind: .library, title: "Gridfinity bin 4x2", detail: "3MF, in your Library",
                         pictureUrl: pic("list-to-print", "li-gridfinity"), libraryId: "model-gridfinity"),
            ]),
            PrintList(id: "list-christmas", name: "Christmas", items: [
                ListItem(id: "li-benchy", kind: .library, title: "3DBenchy", detail: "3MF, in your Library",
                         pictureUrl: pic("list-christmas", "li-benchy"), libraryId: "model-benchy"),
                ListItem(id: "li-ornament", kind: .link, title: "Snowflake ornament", detail: "Printables",
                         pictureUrl: pic("list-christmas", "li-ornament"), url: "https://www.printables.com/model/777", site: "printables"),
                ListItem(id: "li-tree", kind: .link, title: "Low-poly Christmas tree", detail: "MakerWorld",
                         pictureUrl: pic("list-christmas", "li-tree"), url: "https://makerworld.com/en/models/222", site: "makerworld"),
            ]),
        ]
    }

    private func listGuard() throws { if !listsAvailable { throw HubError.notFound } }
    private func listFailure(_ status: Int, _ reason: String, _ fix: String = "") -> ListFailure {
        ListFailure(status: status, reason: reason, fix: fix)
    }
    private func listIndex(_ id: String) throws -> Int {
        guard let i = mockLists.firstIndex(where: { $0.id == id }) else {
            throw listFailure(404, "No such list.", "Pull down to refresh your lists.")
        }
        return i
    }

    func lists() async throws -> ListsSnapshot { try await hangIfAsked(); try listGuard(); return ListsSnapshot(lists: mockLists) }

    func createList(name: String) async throws -> ListsSnapshot {
        try listGuard()
        let n = name.trimmingCharacters(in: .whitespaces)
        guard !n.isEmpty else { throw listFailure(422, "A list needs a name.", "Give it a short name, like Gifts.") }
        let l = PrintList(id: "list-\(UUID().uuidString.prefix(6))", name: n)
        mockLists.append(l)
        return ListsSnapshot(lists: mockLists, createdListId: l.id)
    }

    func renameList(id: String, name: String) async throws -> ListsSnapshot {
        try listGuard()
        let i = try listIndex(id)
        let n = name.trimmingCharacters(in: .whitespaces)
        guard !n.isEmpty else { throw listFailure(422, "A list needs a name.", "Give it a short name, like Gifts.") }
        mockLists[i].name = n
        return ListsSnapshot(lists: mockLists)
    }

    func deleteList(id: String) async throws -> ListsSnapshot {
        try listGuard()
        let i = try listIndex(id)
        if mockLists[i].isDefault {
            throw listFailure(409, "\(mockLists[i].name) is your main list, so it cannot be deleted.", "You can rename it, or delete another list.")
        }
        mockLists.remove(at: i)
        return ListsSnapshot(lists: mockLists)
    }

    func orderLists(_ order: [String]) async throws -> ListsSnapshot {
        try listGuard()
        guard order.count == mockLists.count, Set(order) == Set(mockLists.map(\.id)) else {
            throw listFailure(409, "Your lists changed while you were reordering them.", "Pull down to refresh, then drag again. Nothing was changed.")
        }
        mockLists = order.compactMap { id in mockLists.first { $0.id == id } }
        return ListsSnapshot(lists: mockLists)
    }

    func addToList(id: String, _ request: ListAddRequest) async throws -> ListsSnapshot {
        try listGuard()
        let i = try listIndex(id)
        var item: ListItem
        if let lib = request.libraryId {
            guard let m = try await library().first(where: { $0.id == lib }) else {
                throw listFailure(404, "That model is not in your Library any more.", "Pick another.")
            }
            if let dup = mockLists[i].items.first(where: { $0.libraryId == lib }) {
                return ListsSnapshot(lists: mockLists, item: dup.id, alreadyThere: true)
            }
            item = ListItem(id: "li-\(UUID().uuidString.prefix(6))", kind: .library, title: m.name, detail: "In your Library", libraryId: lib)
        } else if let url = request.url {
            if let dup = mockLists[i].items.first(where: { $0.url == url }) {
                return ListsSnapshot(lists: mockLists, item: dup.id, alreadyThere: true)
            }
            let site = url.contains("printables") ? "printables" : "makerworld"
            item = ListItem(id: "li-\(UUID().uuidString.prefix(6))", kind: .link, title: request.title ?? url,
                            detail: site == "printables" ? "Printables" : "MakerWorld", url: url, site: site)
        } else {
            throw listFailure(422, "Say which model to add.", "Send a Library model or a page address.")
        }
        item.pictureUrl = "/v1/lists/\(id)/items/\(item.id)/picture"
        mockLists[i].items.append(item)
        return ListsSnapshot(lists: mockLists, item: item.id)
    }

    func removeFromList(id: String, item: String) async throws -> ListsSnapshot {
        try listGuard()
        let i = try listIndex(id)
        mockLists[i].items.removeAll { $0.id == item }
        return ListsSnapshot(lists: mockLists)
    }

    func moveListItem(id: String, item: String, to list: String) async throws -> ListsSnapshot {
        try listGuard()
        let i = try listIndex(id), j = try listIndex(list)
        guard let k = mockLists[i].items.firstIndex(where: { $0.id == item }) else {
            throw listFailure(404, "That item is not on the list any more.", "Pull down to refresh your lists.")
        }
        var moved = mockLists[i].items.remove(at: k)
        moved.pictureUrl = "/v1/lists/\(list)/items/\(moved.id)/picture"
        mockLists[j].items.append(moved)
        return ListsSnapshot(lists: mockLists)
    }

    func orderListItems(id: String, _ order: [String]) async throws -> ListsSnapshot {
        try listGuard()
        let i = try listIndex(id)
        guard order.count == mockLists[i].items.count, Set(order) == Set(mockLists[i].items.map(\.id)) else {
            throw listFailure(409, "That list changed while you were reordering it.", "Pull down to refresh, then drag again. Nothing was changed.")
        }
        let by = Dictionary(uniqueKeysWithValues: mockLists[i].items.map { ($0.id, $0) })
        mockLists[i].items = order.compactMap { by[$0] }
        return ListsSnapshot(lists: mockLists)
    }
}
