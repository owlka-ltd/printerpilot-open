#if os(iOS)
// iOS only: `xcodebuild test -scheme ClaudeTabUI-Package -destination 'platform=iOS Simulator,...' -only-testing:ClaudeTabUITests`.
import ClaudeTabCore
import Foundation
import UIKit
import XCTest
@testable import ClaudeTabUI

/// The store now tries again by itself; these drive the REAL store against a server that is away for a while and then back. No real
/// waiting: every retry wait is replaced.
@MainActor
final class StagedUploadAutoRetryTests: XCTestCase {
    /// Away (no answer at all) for the first `awayCalls` requests, then a working server. `refuse` answers attachment starts
    /// with that status instead.
    final class Flaky: ChatTransport, @unchecked Sendable {
        let lock = NSLock()
        var awayCalls: Int
        var refuse: Int?
        /// How many attachment starts are refused before the server takes them (nil = refused for ever).
        var refuseTimes: Int?
        var calls: [String] = []
        init(awayCalls: Int, refuse: Int? = nil, refuseTimes: Int? = nil) {
            self.awayCalls = awayCalls; self.refuse = refuse; self.refuseTimes = refuseTimes
        }
        struct Err: Error { let status: Int? }
        func send(_ method: String, _ path: String, json: Data?, timeout: TimeInterval) async throws -> Data {
            let away: Bool = lock.withLock { calls.append("\(method) \(path)"); if awayCalls > 0 { awayCalls -= 1; return true }; return false }
            if away { throw Err(status: nil) }
            let refused: Int? = lock.withLock {
                guard let r = refuse, path.hasSuffix("/attachments") else { return nil }
                if let n = refuseTimes { if n <= 0 { return nil }; refuseTimes = n - 1 }
                return r
            }
            if let r = refused { throw Err(status: r) }
            if path.hasSuffix("/attachments") { return Data(#"{"attachment_id":"a1","chunk_bytes":1000000,"max_bytes":50000000}"#.utf8) }
            if path.hasSuffix("/complete") { return Data(#"{"attachment_id":"a1","name":"photo.jpg","kind":"image","size_bytes":3}"#.utf8) }
            if path.hasSuffix("/turns") { return Data(#"{"job_id":"j1","state":"queued"}"#.utf8) }
            return Data("{}".utf8)
        }
        func status(of error: Error) -> Int? { (error as? Err)?.status }
        func message(for error: Error) -> String { "The Mac didn't answer." }
        var turnPosts: Int { lock.withLock { calls.filter { $0.hasPrefix("POST") && $0.hasSuffix("/turns") }.count } }
        var attachmentStarts: Int { lock.withLock { calls.filter { $0.hasSuffix("/attachments") }.count } }
    }

    private func store(_ t: Flaky) -> ClaudeTabStore {
        let s = ClaudeTabStore(transport: t, draftsKey: "autoRetry.\(UUID().uuidString)", sleep: { _ in try? await Task.sleep(nanoseconds: 20_000_000) })   // 20 ms: long enough to see "Retrying", no real backoff
        s.state.open("t1")
        return s
    }

    private func phase(_ s: ClaudeTabStore) -> StagedFile.Phase? { s.staged["t1"]?.first?.phase }

    /// ANY FILE FROM FILES: what the composer's "Choose File" (a document picker for ANY type) hands the store. A PDF bigger
    /// than the old 8 MB limit is kept in the app's outbox under its own name, mapped (never read whole), uploaded in pieces
    /// and ready to send. MUTATION: restore the 8 MB phone limit -> "too big", red.
    func testAFileFromFilesOfAnyKindAndSizeIsKeptMappedAndUploaded() async throws {
        let t = Flaky(awayCalls: 0)
        let s = store(t)
        let src = FileManager.default.temporaryDirectory.appendingPathComponent("Printer manual \(UUID().uuidString).pdf")
        let bytes = Data(repeating: 0x25, count: 9 * 1024 * 1024)
        try bytes.write(to: src)
        await s.stagePickedFile(src)
        let f = try XCTUnwrap(s.staged["t1"]?.first, "nothing was staged")
        XCTAssertEqual(f.name, src.lastPathComponent)
        let kept = try XCTUnwrap(f.localPath)
        XCTAssertTrue(kept.hasPrefix(ChatOutbox.folder().path), "kept in the app's own outbox")
        XCTAssertEqual(f.data.count, bytes.count)
        await waitUntil("the file uploaded") { if case .ready? = phase(s) { return true }; return false }
        let chunks = t.lock.withLock { t.calls.filter { $0.hasSuffix("/chunks") }.count }
        XCTAssertEqual(chunks, 10, "9 MB in 1 MB pieces (the fake server's piece size)")
        try? FileManager.default.removeItem(at: URL(fileURLWithPath: kept).deletingLastPathComponent())
    }

    private func waitUntil(_ what: String, _ ok: () -> Bool) async {
        for _ in 0..<5000 where !ok() { try? await Task.sleep(nanoseconds: 2_000_000) }
        XCTAssertTrue(ok(), what)
    }

    /// The server is away for longer than the per-request retry lasts (6 tries), several rounds over, then back: the photo
    /// ends READY by itself, and is never shown as "Didn't send" on the way.
    func testAPhotoUploadedWhileTheServerRestartsLandsByItself() async {
        let t = Flaky(awayCalls: 6 * 3 + 2)
        let s = store(t)
        s.stage(StagedFile(name: "photo.jpg", data: Data([1, 2, 3]), thumb: nil, isImage: true))
        var sawFailed = false
        var sawWaiting = false
        await waitUntil("the photo is ready once the server is back") {
            if case .failed? = phase(s) { sawFailed = true }
            if case .waiting? = phase(s) { sawWaiting = true }
            return s.staged["t1"]?.first?.isReady == true
        }
        XCTAssertTrue(sawWaiting, "while away, the chip says it is retrying")
        XCTAssertFalse(sawFailed, "a server that was only away is never 'Didn't send'")
    }

    /// A photo refused by the server (422, a limit lifted minutes later) stayed "Didn't send". A refusal says so, and is asked
    /// again by itself: once the server takes it, it is READY with no tap.
    /// MUTATION: stop the staged loop on a refusal (return true) -> never ready.
    func testARefusedPhotoSaysDidntSendAndLandsWhenTheServerTakesIt() async {
        let t = Flaky(awayCalls: 0, refuse: 422, refuseTimes: 3)
        let s = store(t)
        s.stage(StagedFile(name: "photo.jpg", data: Data([1, 2, 3]), thumb: nil, isImage: true))
        var sawFailed = false
        await waitUntil("the photo is ready once the server takes it") {
            if case .failed? = phase(s) { sawFailed = true }
            return s.staged["t1"]?.first?.isReady == true
        }
        XCTAssertTrue(sawFailed, "while refused, the chip says Didn't send")
        XCTAssertEqual(t.attachmentStarts, 4, "asked again after each refusal")
    }

    /// He sent his words while the photo said "Didn't send"; the words went and the photo was left behind, never delivered. Now the
    /// words go at once, and the refused photo goes as a message of its own, by itself, once the server takes it; nothing is left in
    /// the composer. MUTATION: drop `refused` from send -> two posts never come.
    func testSendingWithARefusedPhotoSendsTheWordsNowAndThePhotoByItself() async {
        let t = Flaky(awayCalls: 0, refuse: 422, refuseTimes: 2)
        let s = store(t)
        s.stage(StagedFile(name: "photo.jpg", data: Data([1, 2, 3]), thumb: nil, isImage: true))
        await waitUntil("refused") { if case .failed? = phase(s) { return true }; return false }
        await s.send("About this picture")
        XCTAssertGreaterThanOrEqual(t.turnPosts, 1, "the words are not held up by the refused photo")
        XCTAssertTrue(s.staged["t1"]?.isEmpty ?? true, "the refused photo is not left in the composer")
        // both messages were accepted (202) and now wait, drawn as sent, for the transcript to hold them
        await waitUntil("the photo is delivered by itself") { t.turnPosts == 2 && s.state.allPending.allSatisfy(\.isAwaitingConfirmation) }
    }

    /// An unsent message (here a refused photo's own message) that was waiting when the app closed goes again by itself
    /// when the app opens, not only after a tap on Retry. MUTATION: drop scheduleAutoRetry from loadPending -> never posted.
    func testAnUnsentMessageGoesByItselfAfterTheAppReopens() async {
        let key = "autoRetry.\(UUID().uuidString)"
        let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let p = PendingSend(threadId: "t1", text: "Here's a photo.",
                            attachments: [PendingAttachment(localId: "l1", name: "photo.jpg", data: Data([1, 2, 3]))])
        PendingStore.write([p], to: dir.appendingPathComponent("\(key).unsent.json"), maxInlineBytes: 1_000_000)
        let t = Flaky(awayCalls: 0)
        let s = ClaudeTabStore(transport: t, draftsKey: key, sleep: { _ in try? await Task.sleep(nanoseconds: 20_000_000) })
        // delivered = the server answered 202 once; the message then waits, drawn as sent, for the transcript to hold it
        await waitUntil("delivered by itself after reopening") { t.turnPosts == 1 && s.state.allPending.first?.isAwaitingConfirmation == true }
    }

    /// A file the PHONE refuses (too big) stays "Didn't send" in the composer and is never offered to the server.
    func testAFileThePhoneRefusesIsNotSent() async {
        let t = Flaky(awayCalls: 0)
        let s = store(t)
        s.maxAttachmentBytes = 2
        s.stage(StagedFile(name: "photo.jpg", data: Data([1, 2, 3]), thumb: nil, isImage: true))
        await s.send("Words")
        XCTAssertEqual(t.attachmentStarts, 0)
        if case .failed? = phase(s) {} else { XCTFail("stays Didn't send") }
    }

    /// A retrying photo does not hold Send up, and a message sent while the server is away goes by itself when it is back:
    /// it is not left at "Not sent" for the owner to tap, and it is posted once.
    func testAMessageSentWhileTheServerIsAwayGoesByItself() async {
        let t = Flaky(awayCalls: 6 * 2 + 1)
        let s = store(t)
        s.stage(StagedFile(name: "photo.jpg", data: Data([1, 2, 3]), thumb: nil, isImage: true))
        await waitUntil("retrying") { if case .waiting? = phase(s) { return true }; return false }
        await s.send("Here's the letter")
        XCTAssertNil(s.error, "Send is not held up by a retrying photo")
        await waitUntil("the message is delivered by itself") { s.state.allPending.first?.isAwaitingConfirmation == true }
        XCTAssertEqual(t.turnPosts, 1, "posted once")
    }
}
#endif
