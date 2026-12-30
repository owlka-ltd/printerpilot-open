import Foundation

/// The demo hub's assistant notes, so the screen shows something under --mockhub.
extension MockHub {
    private func seedMemoryIfNeeded() {
        guard !memorySeeded else { return }
        memorySeeded = true
        memoryNotes = [
            ChatMemoryNote(id: 1, text: "Prefers PETG on the SV08 Max for outdoor parts.", topic: "materials",
                           saved: now.addingTimeInterval(-86_400 * 3)),
            ChatMemoryNote(id: 2, text: "Never wants a brim unless a model is likely to peel.", topic: "preferences",
                           saved: now.addingTimeInterval(-86_400)),
            ChatMemoryNote(id: 3, text: "The U1 lives in the garage.", topic: nil, saved: now.addingTimeInterval(-7_200)),
        ]
    }

    func chatMemory() async throws -> ChatMemoryList {
        seedMemoryIfNeeded()
        return ChatMemoryList(notes: memoryNotes, promise: "These notes stay on your Mac. Delete any you do not want kept.")
    }

    func chatForgetMemory(id: Int) async throws {
        seedMemoryIfNeeded()
        guard memoryNotes.contains(where: { $0.id == id }) else {
            throw HubError.server(status: 404, message: "That note is already gone.")
        }
        memoryNotes.removeAll { $0.id == id }
    }

    func chatForgetAllMemory() async throws -> Int {
        seedMemoryIfNeeded()
        let n = memoryNotes.count
        memoryNotes = []
        return n
    }
}
