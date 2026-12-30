import Foundation

/// One call to the hub, described without sending it. The direct client and the relay client both send these, so the two
/// cannot disagree about a path or a body, and a test can read exactly what would go over the wire.
struct HubCall: Equatable {
    var method: String
    var path: String
    var query: [String: String] = [:]
    var body: Data? = nil

    /// The JSON body as a dictionary, for tests.
    var json: [String: Any]? { body.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } }
}

private func enc<T: Encodable>(_ v: T) -> Data { (try? HubCoding.makeEncoder().encode(v)) ?? Data() }

/// The named-queue routes (docs/HUB-API-CONTRACT.md, "Named queues").
enum QueueRoutes {
    static func add(_ r: AddToQueueRequest) -> HubCall { HubCall(method: "POST", path: "/v1/queue", body: enc(r)) }
    static func editEntry(id: String, _ edit: QueueEntryEdit) -> HubCall {
        HubCall(method: "PATCH", path: "/v1/queue/\(id)", body: enc(edit))
    }
    /// `queue` scopes the reorder to one queue, so another queue's jobs keep their places.
    static func reorder(_ order: [String], queueId: String) -> HubCall {
        HubCall(method: "PUT", path: "/v1/queue/order", body: enc(QueueOrderRequest(order: order, queue: queueId)))
    }
    static func createQueue(name: String, printers: QueueLinks) -> HubCall {
        HubCall(method: "POST", path: "/v1/queues", body: enc(QueueCreateRequest(name: name, printers: printers)))
    }
    static func editQueue(id: String, name: String?, printers: QueueLinks?) -> HubCall {
        HubCall(method: "PATCH", path: "/v1/queues/\(id)", body: enc(QueueEditRequest(name: name, printers: printers)))
    }
    static func deleteQueue(id: String, moveTo: String?) -> HubCall {
        HubCall(method: "DELETE", path: "/v1/queues/\(id)", query: moveTo.map { ["move_to": $0] } ?? [:])
    }
    static func orderQueues(_ order: [String]) -> HubCall {
        HubCall(method: "PUT", path: "/v1/queues/order", body: enc(ListOrderRequest(order: order)))
    }
}

/// The lists routes (docs/HUB-API-CONTRACT.md, "Lists").
enum ListRoutes {
    static func all() -> HubCall { HubCall(method: "GET", path: "/v1/lists") }
    static func create(name: String) -> HubCall { HubCall(method: "POST", path: "/v1/lists", body: enc(ListNameRequest(name: name))) }
    static func rename(id: String, name: String) -> HubCall {
        HubCall(method: "PATCH", path: "/v1/lists/\(id)", body: enc(ListNameRequest(name: name)))
    }
    static func delete(id: String) -> HubCall { HubCall(method: "DELETE", path: "/v1/lists/\(id)") }
    static func order(_ order: [String]) -> HubCall {
        HubCall(method: "PUT", path: "/v1/lists/order", body: enc(ListOrderRequest(order: order)))
    }
    static func add(id: String, _ r: ListAddRequest) -> HubCall {
        HubCall(method: "POST", path: "/v1/lists/\(id)/items", body: enc(r))
    }
    static func remove(id: String, item: String) -> HubCall { HubCall(method: "DELETE", path: "/v1/lists/\(id)/items/\(item)") }
    static func move(id: String, item: String, to list: String) -> HubCall {
        HubCall(method: "PATCH", path: "/v1/lists/\(id)/items/\(item)", body: enc(ListMoveRequest(list: list)))
    }
    static func orderItems(id: String, _ order: [String]) -> HubCall {
        HubCall(method: "PUT", path: "/v1/lists/\(id)/items/order", body: enc(ListOrderRequest(order: order)))
    }
}
