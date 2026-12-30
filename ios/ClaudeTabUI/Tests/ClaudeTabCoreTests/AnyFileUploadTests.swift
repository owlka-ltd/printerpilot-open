import Foundation
import Testing
@testable import ClaudeTabCore

/// ANY FILE FROM THE PHONE, ANY SIZE THE MAC CAN HOLD. A file from Files is copied into the app's own outbox and memory-mapped;
/// the unsent list on disk keeps its PATH, never gigabytes of JSON; a Retry after the app closed maps it back.
@Suite("Chat tab: any file, any size")
struct AnyFileUploadTests {
    private func scratch() throws -> URL {
        let d = FileManager.default.temporaryDirectory.appendingPathComponent("AnyFile-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
        return d
    }

    /// MUTATION: put the 8 MB limit back -> a 2 GB file is refused on the phone before a byte is sent, red.
    @Test func aTwoGigabyteFileIsNotRefusedOnThePhone() {
        #expect(ChatAttachmentPlan.problem(size: 2 * 1024 * 1024 * 1024) == nil)
        #expect(ChatVideo.problem(name: "manual.pdf", size: 2 * 1024 * 1024 * 1024, maxNonVideo: ChatAttachmentPlan.defaultMaxBytes) == nil)
        #expect(ChatAttachmentPlan.problem(size: 5 * 1024 * 1024 * 1024)?.contains("4 GB") == true)
    }

    /// A picked file is kept under its own name in its own folder, and mapped back byte for byte.
    @Test func aKeptFileKeepsItsNameAndBytes() throws {
        let root = try scratch(), src = try scratch().appendingPathComponent("Bracket v2.stl")
        let bytes = Data("solid bracket\nfacet normal 0 0 1\n".utf8)
        try bytes.write(to: src)
        let kept = try ChatOutbox.keep(src, in: root)
        #expect(kept.lastPathComponent == "Bracket v2.stl")
        #expect(kept.deletingLastPathComponent().deletingLastPathComponent().standardizedFileURL == root.standardizedFileURL)
        #expect(try ChatOutbox.map(kept) == bytes)
    }

    /// MUTATION A: slim only uploaded files (the old rule) -> a big unsent file is written into the JSON, red.
    /// MUTATION B: drop `rehydrate` -> the reopened message has no bytes, red.
    @Test func theUnsentListKeepsABigFileByItsPathAndMapsItBack() throws {
        let root = try scratch(), src = try scratch().appendingPathComponent("scan.pdf")
        let bytes = Data(repeating: 7, count: PendingStore.inlineBytes + 10)
        try bytes.write(to: src)
        let kept = try ChatOutbox.keep(src, in: root)
        let big = PendingAttachment(name: "scan.pdf", data: try ChatOutbox.map(kept), localPath: kept.path)
        let small = PendingAttachment(name: "note.txt", data: Data("hi".utf8))
        let p = PendingSend(threadId: "t1", text: "look", attachments: [big, small])
        let json = try PendingStore.encode([p], maxInlineBytes: PendingStore.inlineBytes)
        #expect(json.count < 100_000, "the big file's bytes went into the unsent list")
        let back = try JSONDecoder().decode([PendingSend].self, from: json)
        #expect(back[0].attachments[0].data.isEmpty && back[0].attachments[0].localPath == kept.path)
        #expect(back[0].attachments[1].data == Data("hi".utf8), "a small file still keeps its bytes")
        let again = ChatOutbox.rehydrate(back[0])
        #expect(again.attachments[0].data == bytes)
    }

    @Test func oldCopiesAreSweptAndNewOnesKept() throws {
        let root = try scratch(), src = try scratch().appendingPathComponent("a.zip")
        try Data("x".utf8).write(to: src)
        let kept = try ChatOutbox.keep(src, in: root)
        ChatOutbox.sweep(in: root, now: Date())
        #expect(FileManager.default.fileExists(atPath: kept.path))
        ChatOutbox.sweep(in: root, now: Date().addingTimeInterval(ChatOutbox.keepFor + 60))
        #expect(!FileManager.default.fileExists(atPath: kept.path))
    }

    /// An unsent list written by the previous app (no `localPath` key) still reads.
    @Test func anOlderUnsentListStillReads() throws {
        let old = #"[{"clientId":"c","threadId":"t","text":"hi","attachments":[{"localId":"l","name":"p.jpg","data":"aGk="}]}]"#
        let back = try JSONDecoder().decode([PendingSend].self, from: Data(old.utf8))
        #expect(back.first?.attachments.first?.localPath == nil)
    }
}
