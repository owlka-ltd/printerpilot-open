import Foundation
import SwiftUI

/// His own named lists of models to print one day ("To print", "Christmas"). A list never prints and never queues by itself:
/// "Queue this" is a separate, deliberate `POST /v1/queue` made by `QueueModel`. An item is a reference, so removing an item or
/// deleting a list deletes no model and no file.
///
/// THIS IS THE ONE PLACE THE APP ADDS TO A LIST. The Make tab, the site pages, printer files and the native MakerWorld /
/// Printables screens all call `add(_:to:)` with a `ListSubject`, so there is one request shape and one set of words.
@MainActor
final class ListsModel: ObservableObject {
    enum Phase: Equatable {
        case idle
        case loading
        case ready
        /// The hub answered, but not with lists (an older hub), or could not be reached. Said in words, never shown as "no
        /// lists": an empty set is a fact about the customer, this is a fact about the hub.
        case unavailable(String)
    }

    /// What happened to an add, in words the sheet can show.
    enum AddResult: Equatable {
        case added(listName: String)
        case alreadyThere(listName: String)
        case failed(String)

        var message: String {
            switch self {
            case .added(let n): return "Added to \(n)."
            case .alreadyThere(let n): return "Already on \(n)."
            case .failed(let why): return why
            }
        }
        var succeeded: Bool { if case .failed = self { return false } else { return true } }
    }

    static let hubTooOld = "This hub is too old for lists. Update the PrinterPilot hub on your Mac. Your lists are not empty: the hub could not be asked."

    @Published private(set) var lists: [PrintList] = []
    @Published private(set) var phase: Phase = .idle
    /// The last thing that went wrong with an action, in the hub's words.
    @Published var notice: String?

    private(set) var hub: HubAPI?

    func configure(hub: HubAPI?) {
        self.hub = hub
        lists = []; notice = nil
        phase = hub == nil ? .idle : .loading
    }

    // MARK: Reading

    func refresh() async {
        guard let hub else { phase = .idle; return }
        if lists.isEmpty && phase != .ready { phase = .loading }
        do {
            lists = try await hub.lists().lists
            phase = .ready
        } catch HubError.notFound {
            phase = .unavailable(Self.hubTooOld)
        } catch let f as ListFailure {
            phase = .unavailable(f.message)
        } catch {
            if phase != .ready { phase = .unavailable(HubStore.describe(error)) }
        }
    }

    var defaultList: PrintList? { lists.first(where: \.isDefault) ?? lists.first }
    func list(_ id: String) -> PrintList? { lists.first { $0.id == id } }

    // MARK: Adding (the reusable entry point)

    /// Put one model or page on a list. `listId` nil = the default list ("To print"). Never queues and never prints.
    @discardableResult
    func add(_ subject: ListSubject, to listId: String? = nil) async -> AddResult {
        guard let hub else { return .failed("Connect a hub in Settings first. Your lists live on your Mac.") }
        if lists.isEmpty { await refresh() }
        guard let target = listId.flatMap({ id in list(id) }) ?? defaultList else {
            if case .unavailable(let why) = phase { return .failed(why) }
            return .failed("There is no list to add to yet.")
        }
        do {
            let snap = try await hub.addToList(id: target.id, subject.listRequest)
            lists = snap.lists
            phase = .ready
            notice = nil
            return snap.alreadyThere ? .alreadyThere(listName: target.name) : .added(listName: target.name)
        } catch {
            let why = Self.words(error)
            notice = why
            return .failed(why)
        }
    }

    /// A new list, and the subject straight onto it. Returns the result of the add.
    @discardableResult
    func addToNewList(_ subject: ListSubject, named name: String) async -> AddResult {
        guard let id = await create(name: name) else { return .failed(notice ?? "The hub could not make that list.") }
        return await add(subject, to: id)
    }

    // MARK: Changing

    /// Returns the new list's id.
    @discardableResult
    func create(name: String) async -> String? {
        guard let hub else { return nil }
        do {
            let snap = try await hub.createList(name: name)
            lists = snap.lists; phase = .ready; notice = nil
            return snap.createdListId
        } catch { notice = Self.words(error); return nil }
    }

    func rename(_ id: String, to name: String) async { await apply { try await $0.renameList(id: id, name: name) } }
    /// The default list is refused by the hub, in its own words, which are shown.
    func delete(_ id: String) async { await apply { try await $0.deleteList(id: id) } }
    func remove(item: String, from listId: String) async { await apply { try await $0.removeFromList(id: listId, item: item) } }
    func move(item: String, from listId: String, to other: String) async {
        await apply { try await $0.moveListItem(id: listId, item: item, to: other) }
    }

    func moveLists(from: IndexSet, to: Int) async {
        var ids = lists.map(\.id)
        let before = ids
        ids.move(fromOffsets: from, toOffset: to)
        guard ids != before else { return }
        let saved = lists
        lists = ids.compactMap { id in lists.first { $0.id == id } }
        if await !apply({ try await $0.orderLists(ids) }) { lists = saved }
    }

    func moveItems(in listId: String, from: IndexSet, to: Int) async {
        guard let l = list(listId) else { return }
        var ids = l.items.map(\.id)
        let before = ids
        ids.move(fromOffsets: from, toOffset: to)
        guard ids != before else { return }
        let saved = lists
        if let i = lists.firstIndex(where: { $0.id == listId }) {
            let by = Dictionary(uniqueKeysWithValues: lists[i].items.map { ($0.id, $0) })
            lists[i].items = ids.compactMap { by[$0] }
        }
        if await !apply({ try await $0.orderListItems(id: listId, ids) }) { lists = saved }
    }

    @discardableResult
    private func apply(_ call: (HubAPI) async throws -> ListsSnapshot) async -> Bool {
        guard let hub else { return false }
        do {
            lists = try await call(hub).lists
            phase = .ready
            notice = nil
            return true
        } catch {
            notice = Self.words(error)
            return false
        }
    }

    static func words(_ error: Error) -> String {
        if let f = error as? ListFailure { return f.message }
        if case HubError.notFound = error { return hubTooOld }
        return HubStore.describe(error)
    }
}

extension ListItem {
    /// What "Queue this" sends: the model by id, or the page by address.
    var subject: ListSubject {
        if kind == .library, let id = libraryId { return .library(id: id, title: title) }
        return .link(url: url ?? sourceUrl ?? "", title: title)
    }
    /// A lead picture request, from the hub's address (nil = nothing to ask).
    var picture: PictureRequest {
        PictureRequest(url: pictureUrl.map { PictureRequest.withSize($0, large: false) }, kind: kind == .library ? "3mf" : nil,
                       whyNone: missing ? "This model is no longer in your Library." : "This item has no picture yet.")
    }
}
