#if os(iOS)
// iOS only: `xcodebuild test -scheme ClaudeTabUI-Package -destination 'platform=iOS Simulator,...' -only-testing:ClaudeTabUITests/ConfirmUntilSavedStoreTests`.
import ClaudeTabCore
import Foundation
import XCTest
@testable import ClaudeTabUI

/// a 202 was taken for "saved", the server then failed to save, and the message was gone from the phone. These drive the
/// REAL store against a scripted server: a 202 keeps the message, the saved transcript confirms it, a restart does not
/// re-send it, and an offline check looks again until a load decides.
@MainActor
final class ConfirmUntilSavedStoreTests: XCTestCase {
    final class Server: ChatTransport, @unchecked Sendable {
        let lock = NSLock()
        var calls: [String] = []
        /// Customer client ids the saved transcript holds.
        var saved: [String] = []
        /// The next this-many thread reads fail as if offline.
        var offlineReads = 0
        var threadStatus = "running"
        struct Err: Error { let status: Int? }
        func send(_ method: String, _ path: String, json: Data?, timeout: TimeInterval) async throws -> Data {
            let (offline, saved, status): (Bool, [String], String) = lock.withLock {
                calls.append("\(method) \(path)")
                let off = method == "GET" && path.contains("/v1/chat/threads/t1") && offlineReads > 0
                if off { offlineReads -= 1 }
                return (off, self.saved, threadStatus)
            }
            if offline { throw Err(status: nil) }
            if path.hasSuffix("/turns") { return Data(#"{"job_id":"j1","thread_id":"t1","state":"running"}"#.utf8) }
            if path.contains("/v1/chat/jobs/") { return Data(#"{"job_id":"j1","thread_id":"t1","state":"\#(status == "running" ? "running" : "done")"}"#.utf8) }
            if path.contains("/v1/chat/threads/t1") {
                let turns = saved.map { #"{"role":"customer","text":"x","payload":{"client_id":"\#($0)"}}"# }.joined(separator: ",")
                let job = status == "running" ? #","job_id":"j1""# : ""
                return Data(#"{"thread_id":"t1","status":"\#(status)"\#(job),"transcript":[\#(turns)]}"#.utf8)
            }
            return Data("{}".utf8)
        }
        func status(of error: Error) -> Int? { (error as? Err)?.status }
        func message(for error: Error) -> String { "The Mac didn't answer." }
        var posts: Int { lock.withLock { calls.filter { $0.hasPrefix("POST") && $0.hasSuffix("/turns") }.count } }
        var threadReads: Int { lock.withLock { calls.filter { $0.hasPrefix("GET /v1/chat/threads/t1") }.count } }
    }

    /// Every wait is 20 ms, except the first automatic-retry wait (5 s) and the 121 s confirm wait, which never end: a test
    /// that wants a check to run schedules it with a short delay (the restart path, 10 s -> 20 ms).
    /// `fastRetry`: the 5 s automatic-retry wait is also 20 ms, so a store that wrongly re-sends shows a POST.
    private func store(_ server: Server, key: String, fastRetry: Bool = false) -> ClaudeTabStore {
        ClaudeTabStore(transport: server, draftsKey: key, sleep: { d in
            if (d == 5 && !fastRetry) || d > 100 { try await Task.sleep(nanoseconds: 120_000_000_000) } else { try await Task.sleep(nanoseconds: 20_000_000) }
        })
    }
    private func file(_ key: String) -> URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("\(key).unsent.json")
    }
    private func waitUntil(_ what: String, _ ok: () -> Bool) async {
        for _ in 0..<2500 where !ok() { try? await Task.sleep(nanoseconds: 2_000_000) }
        XCTAssertTrue(ok(), what)
    }

    func testA202KeepsTheMessageUntilTheTranscriptHoldsIt() async {
        let server = Server(), s = store(server, key: "confirm.\(UUID().uuidString)")
        s.state.open("t1")
        await s.send("follow-up")
        XCTAssertEqual(server.posts, 1)
        XCTAssertEqual(s.state.pending.count, 1)
        XCTAssertTrue(s.state.pending[0].isAwaitingConfirmation)
        XCTAssertNil(s.state.pending[0].failed)
        let cid = s.state.pending[0].clientId
        server.lock.withLock { server.saved = [cid] }
        await s.reload()
        XCTAssertTrue(s.state.pending.isEmpty)
        XCTAssertEqual(s.state.turns.filter(\.isCustomer).count, 1)     // drawn once
    }

    func testAcceptedAtSurvivesTheUnsentFileAndARestartDoesNotResend() async {
        let key = "confirm.\(UUID().uuidString)"
        let server = Server(), s = store(server, key: key)
        s.state.open("t1")
        await s.send("follow-up")
        let sent = s.state.pending[0]
        await waitUntil("saved to disk") { PendingStore.read(from: file(key)).first?.acceptedAt != nil }
        let onDisk = PendingStore.read(from: file(key))
        XCTAssertEqual(onDisk.first?.acceptedAt, sent.acceptedAt)
        XCTAssertEqual(onDisk.first?.jobId, "j1")

        // the app is closed and opened again
        let server2 = Server(), s2 = store(server2, key: key, fastRetry: true)
        XCTAssertEqual(s2.state.allPending.count, 1)
        XCTAssertTrue(s2.state.allPending[0].isAwaitingConfirmation)     // not "The app closed before this was sent."
        try? await Task.sleep(nanoseconds: 300_000_000)
        XCTAssertEqual(server2.posts, 0, "an accepted message is never re-sent on its own after a restart")
        // its thread loads and the transcript has it: confirmed, not re-sent
        server2.lock.withLock { server2.saved = [sent.clientId] }
        s2.state.open("t1")
        await s2.reload()
        XCTAssertTrue(s2.state.allPending.isEmpty)
        XCTAssertEqual(server2.posts, 0)
    }

    func testARestartThenALoadThatLacksTheMessageFailsItWithoutResending() async {
        let key = "confirm.\(UUID().uuidString)"
        PendingStore.write([PendingSend(clientId: "c9", threadId: "t1", text: "follow-up", acceptedAt: Date().timeIntervalSince1970 - 300, jobId: "j1")],
                           to: file(key), maxInlineBytes: 1_000_000)
        let server = Server()
        server.threadStatus = "idle"
        let s = store(server, key: key)
        s.state.open("t1")
        await s.reload()
        XCTAssertEqual(s.state.pending.first?.failed, ChatState.didNotArrive)
        XCTAssertEqual(server.posts, 0)           // the first automatic retry wait never ends in this test
    }

    func testTheConfirmCheckLooksAgainAfterAFailedReload() async {
        let key = "confirm.\(UUID().uuidString)"
        PendingStore.write([PendingSend(clientId: "c9", threadId: "t1", text: "follow-up", acceptedAt: Date().timeIntervalSince1970 - 300, jobId: "j1")],
                           to: file(key), maxInlineBytes: 1_000_000)
        let server = Server()
        server.threadStatus = "idle"
        server.offlineReads = 2                    // the first loads fail: offline
        let s = store(server, key: key)
        s.state.open("t1")                         // the check was scheduled by the store's init, and runs after this
        await waitUntil("the check retried until a load decided") { s.state.pending.first?.failed == ChatState.didNotArrive }
        XCTAssertGreaterThanOrEqual(server.threadReads, 3, "two failed reads, then one that worked")
        XCTAssertEqual(server.posts, 0)
    }
}
#endif
