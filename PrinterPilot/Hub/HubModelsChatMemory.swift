import Foundation

/// `GET /v1/chat/memory`: the notes the in-app assistant keeps between conversations. Nothing here throws on a missing
/// optional field; a row with no id or no text is skipped rather than hiding the rest.
struct ChatMemoryNote: Decodable, Equatable, Identifiable, Sendable {
    var id: Int
    var text: String
    var topic: String?
    /// When the note was saved (the hub sends epoch seconds).
    var saved: Date?
    var fromConversation: String?

    private enum Keys: String, CodingKey { case id, text, topic, saved, fromConversation }

    init(id: Int, text: String, topic: String? = nil, saved: Date? = nil, fromConversation: String? = nil) {
        self.id = id; self.text = text; self.topic = topic; self.saved = saved; self.fromConversation = fromConversation
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self)
        id = try c.decode(Int.self, forKey: .id)
        text = try c.decode(String.self, forKey: .text)
        topic = try? c.decodeIfPresent(String.self, forKey: .topic)
        if let s = try? c.decodeIfPresent(Double.self, forKey: .saved) { saved = Date(timeIntervalSince1970: s) } else { saved = nil }
        fromConversation = try? c.decodeIfPresent(String.self, forKey: .fromConversation)
    }
}

struct ChatMemoryList: Decodable, Equatable, Sendable {
    var notes: [ChatMemoryNote]
    var count: Int
    /// The hub's own sentence about what is kept and where, shown as given.
    var promise: String?

    private enum Keys: String, CodingKey { case notes, count, promise }

    init(notes: [ChatMemoryNote], count: Int? = nil, promise: String? = nil) {
        self.notes = notes; self.count = count ?? notes.count; self.promise = promise
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self)
        notes = try c.decode(LossyList<ChatMemoryNote>.self, forKey: .notes).items
        count = (try? c.decode(Int.self, forKey: .count)) ?? notes.count
        promise = try? c.decodeIfPresent(String.self, forKey: .promise)
    }
}

/// `DELETE /v1/chat/memory` answer.
struct ChatMemoryForgotAll: Decodable, Sendable { var deleted: Int }
