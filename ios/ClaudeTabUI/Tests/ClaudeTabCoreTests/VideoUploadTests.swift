import Foundation
import Testing
@testable import ClaudeTabCore

/// 23:4x: a video in the PrinterPilot chat showed "Didn't send" and the send arrow greyed; photos went. The hub log for
/// 23:37-23:43 holds three photo uploads (one piece each) and NO video request at all: the phone refused it before a byte left,
/// because `stage` held every file to `maxAttachmentBytes` (8 MB), and a phone video is over 8 MB within seconds. These pin the
/// fix: a video is not held to the photo limit, and an upload survives a hiccup.
@Suite("Chat tab: videos are sendable")
struct VideoUploadTests {
    /// MUTATION: route a video through `ChatAttachmentPlan.problem(size:max:)` (the old code) -> red.
    @Test func aVideoIsNotHeldToThePhotoLimit() {
        let fiftyMB = 50 * 1024 * 1024
        #expect(ChatVideo.problem(name: "IMG_0042.mov", size: fiftyMB, maxNonVideo: 8 * 1024 * 1024) == nil)
        #expect(ChatVideo.problem(name: "video.MP4", size: fiftyMB, maxNonVideo: 8 * 1024 * 1024) == nil)
        #expect(ChatVideo.problem(name: "clip.mov", size: 0, maxNonVideo: 8 * 1024 * 1024) != nil)
        // a photo or file still is
        #expect(ChatVideo.problem(name: "photo.jpg", size: fiftyMB, maxNonVideo: 8 * 1024 * 1024) != nil)
        #expect(ChatVideo.problem(name: "notes.txt", size: 1000, maxNonVideo: 8 * 1024 * 1024) == nil)
    }

    @Test func videoNamesAreRecognised() {
        for n in ["a.mov", "a.MOV", "a.mp4", "a.m4v", "a.3gp", "a.mkv", "a.webm"] { #expect(ChatVideo.looksLikeVideo(n), "\(n)") }
        for n in ["a.jpg", "a.gcode", "a", "mov"] { #expect(!ChatVideo.looksLikeVideo(n), "\(n)") }
    }

    /// A screen recording sent in another app's chat drew as a file chip (doc icon + name). The server's transcript said
    /// `"kind": "video"`; the turn view only drew `isImage`. MUTATION: `isVideo` returning false -> red.
    @Test func aSentVideoIsKnownAsAVideo() throws {
        let json = #"{"attachment_id": "exampleAtt01", "name": "ScreenRecording_01-02-2026 10-00-00_1.mp4", "kind": "video", "size_bytes": 4000000}"#
        let f = try ChatCodec.decode(ChatAttachedFile.self, Data(json.utf8))
        #expect(f.isVideo && !f.isImage)
        // a server that calls it a plain file still gets a video tile by its name; a photo and a text file do not
        #expect(ChatAttachedFile(attachmentId: "a", name: "clip.MOV", kind: "file").isVideo)
        #expect(!ChatAttachedFile(attachmentId: "b", name: "x.jpg", kind: "image").isVideo)
        #expect(!ChatAttachedFile(attachmentId: "c", name: "notes.txt", kind: "text").isVideo)
    }

    @Test func aVideoIsCachedUnderAVideoExtensionAndOnlySmallOnesFetchThemselves() {
        #expect(ChatVideo.cacheExtension(for: "ScreenRecording 1.MP4") == "mp4")
        #expect(ChatVideo.cacheExtension(for: "abc.bin") == "mov")
        #expect(ChatVideo.cacheExtension(for: "noext") == "mov")
        #expect(ChatVideo.fetchesPosterByItself(sizeBytes: 4_094_682))
        #expect(!ChatVideo.fetchesPosterByItself(sizeBytes: 150 * 1024 * 1024))
    }

    /// Review of 93ec8f63: a screen of video tiles must not download every video at once.
    @MainActor @Test func theGateLetsOnlyItsLimitThroughAndHandsPlacesOver() async {
        let gate = FetchGate(limit: 2)
        await gate.enter(); await gate.enter()
        #expect(gate.running == 2)
        var third = false
        let t = Task { @MainActor in await gate.enter(); third = true }
        for _ in 0..<50 where gate.queued == 0 { await Task.yield() }
        #expect(gate.queued == 1 && !third, "a third waits its turn")
        gate.leave()
        await t.value
        #expect(third && gate.running == 2 && gate.queued == 0, "the leaver's place went straight to the waiter")
        gate.leave(); gate.leave()
        #expect(gate.running == 0)
    }

    @Test func aFailedPictureIsNotRetriedAtOnce() {
        let t = Date(timeIntervalSince1970: 1_000_000)
        #expect(!ChatVideo.mayRetryPoster(failedAt: t, now: t.addingTimeInterval(10)))
        #expect(ChatVideo.mayRetryPoster(failedAt: t, now: t.addingTimeInterval(ChatVideo.posterRetryAfter)))
    }

    @Test func aDroppedRequestIsTriedAgainARefusalIsNot() {
        #expect(ChatUploadRetry.delay(afterFailedAttempt: 1, status: nil) == 1)        // not reached: try again
        #expect(ChatUploadRetry.delay(afterFailedAttempt: 1, status: 502) == 1)        // relay / server trouble
        #expect(ChatUploadRetry.delay(afterFailedAttempt: 1, status: 408) == 1)
        #expect(ChatUploadRetry.delay(afterFailedAttempt: 1, status: 429) == 1)
        #expect(ChatUploadRetry.delay(afterFailedAttempt: 1, status: 413) == nil)      // the hub said too big: say so
        #expect(ChatUploadRetry.delay(afterFailedAttempt: 1, status: 415) == nil)
        #expect(ChatUploadRetry.delay(afterFailedAttempt: ChatUploadRetry.delays.count + 1, status: nil) == nil)
        #expect(ChatUploadRetry.delays.reduce(0, +) >= 25, "about 30 s of no progress before a piece is given up")
    }

    /// The whole upload against a hub that drops the 2nd piece twice: every piece arrives, in order, once more each
    /// time it was dropped, and the attachment completes. MUTATION: the old single retry -> thrown, red.
    @Test func anUploadRidesOutDroppedPieces() async throws {
        let t = FlakyHub(dropPiece: 1, times: 2)
        let api = ChatAPI(t)
        let data = Data(repeating: 9, count: 1000)
        let ref = try await api.attach(thread: "t1", name: "video.mp4", data: data)
        #expect(ref.attachmentId == "a1" && ref.kind == "video")
        #expect(t.pieces == [0, 1, 1, 1, 2, 3])
    }

    @Test func aRefusalIsNotRetried() async {
        let t = FlakyHub(dropPiece: 0, times: 1, status: 413)
        let api = ChatAPI(t)
        await #expect(throws: ChatHTTPError.self) { try await api.attach(thread: "t1", name: "video.mp4", data: Data(repeating: 9, count: 600)) }
        #expect(t.pieces == [0])
    }
}

/// Review of #445: the unsent list wrote a 150 MB video's bytes on every save (0.41 s on the main thread, memory 156 -> 706
/// MB). An uploaded attachment over the cap is saved as its reference only; the words always survive.
@Suite("Chat tab: the unsent list stays small on disk")
struct PendingStoreTests {
    let cap = 8 * 1024 * 1024
    func ref(_ id: String) -> ChatAttachmentRef { ChatAttachmentRef(attachmentId: id, name: "clip.mp4", kind: "video", sizeBytes: 20 * 1024 * 1024) }

    /// MUTATION: write the bytes regardless (the old savePending) -> the file is ~27 MB, red.
    @Test func anUploadedVideoOverTheCapSavesUnder1MBAndKeepsTheWordsAndReference() throws {
        let big = Data(repeating: 7, count: 20 * 1024 * 1024)
        let p = PendingSend(clientId: "c1", threadId: "t1", text: "look at this print",
                            attachments: [PendingAttachment(localId: "L1", name: "clip.mp4", data: big, uploaded: ref("a1"))])
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("pending-\(UUID().uuidString).json")
        defer { try? FileManager.default.removeItem(at: url) }
        PendingStore.write([p], to: url, maxInlineBytes: cap)
        let bytes = (try FileManager.default.attributesOfItem(atPath: url.path)[.size] as? Int) ?? .max
        #expect(bytes < 1024 * 1024)
        let back = PendingStore.read(from: url)
        #expect(back.count == 1 && back[0].text == "look at this print" && back[0].threadId == "t1")
        #expect(back[0].attachments[0].uploaded?.attachmentId == "a1")
        #expect(back[0].attachments[0].data.isEmpty)
    }

    /// Nothing the server does not have yet is dropped, and small uploaded photos keep their bytes (a Retry can re-upload).
    @Test func bytesTheServerDoesNotHaveAreKept() {
        let big = Data(repeating: 1, count: cap + 1), small = Data(repeating: 2, count: 1000)
        let p = PendingSend(clientId: "c", text: "x", attachments: [
            PendingAttachment(localId: "A", name: "clip.mp4", data: big),
            PendingAttachment(localId: "B", name: "a.jpg", data: small, uploaded: ref("b")),
        ])
        let s = PendingStore.slimmed([p], maxInlineBytes: cap)[0]
        #expect(s.attachments[0].data == big && s.attachments[1].data == small)
    }

    @Test func anEmptyListRemovesTheFile() throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("pending-\(UUID().uuidString).json")
        try Data("[]".utf8).write(to: url)
        PendingStore.write([], to: url, maxInlineBytes: cap)
        #expect(!FileManager.default.fileExists(atPath: url.path))
    }
}

/// A hub with 300-byte pieces that fails piece `dropPiece` `times` times (no status = not reached).
final class FlakyHub: ChatTransport, @unchecked Sendable {
    private let lock = NSLock()
    private var _pieces: [Int] = []
    private var dropsLeft: Int
    let dropPiece: Int
    let failStatus: Int?
    var pieces: [Int] { lock.withLock { _pieces } }
    init(dropPiece: Int, times: Int, status: Int? = nil) { self.dropPiece = dropPiece; dropsLeft = times; failStatus = status }
    func send(_ method: String, _ path: String, json: Data?, timeout: TimeInterval) async throws -> Data {
        if path.hasSuffix("/attachments") { return Data(#"{"attachment_id":"a1","chunk_bytes":300,"max_bytes":209715200}"#.utf8) }
        if path.hasSuffix("/complete") { return Data(#"{"attachment_id":"a1","name":"video.mp4","kind":"video","size_bytes":1000}"#.utf8) }
        let body = (try? JSONSerialization.jsonObject(with: json ?? Data())) as? [String: Any]
        let i = body?["index"] as? Int ?? -1
        let fail: Bool = lock.withLock {
            _pieces.append(i)
            if i == dropPiece, dropsLeft > 0 { dropsLeft -= 1; return true }
            return false
        }
        if fail { throw ChatHTTPError(status: failStatus, message: "dropped") }
        return Data(#"{"received_bytes":0}"#.utf8)
    }
    func status(of error: Error) -> Int? { (error as? ChatHTTPError)?.status }
    func message(for error: Error) -> String { "" }
}
