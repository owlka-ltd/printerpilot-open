#if os(iOS)
// iOS only: `xcodebuild test -scheme ClaudeTabUI-Package -destination 'platform=iOS Simulator,...' -only-testing:ClaudeTabUITests/PushOpensItsTabStoreTests`.
import ClaudeTabCore
import Foundation
import XCTest
@testable import ClaudeTabUI

/// These drive the REAL store against a scripted server, in the orders a tap and the Chat screen's own landing can meet:
/// the screen landing first (another app: Chat is opened, then the tap is read), the tap first (PrinterPilot's cold
/// launch), the tap after landing (the app was running), a caller whose task is cancelled, and a tab that has gone.
@MainActor
final class PushOpensItsTabStoreTests: XCTestCase {
    final class Server: ChatTransport, @unchecked Sendable {
        let lock = NSLock()
        var calls: [String] = []
        /// Threads the list holds. `t-recent` is the most recent, so a plain landing opens it.
        var listed = ["t-recent": 200.0, "t-push": 100.0]
        /// How long each list read takes, in order of the reads (then 0): lets a test choose which read comes back first.
        var listDelays: [UInt64] = []
        var listOffline = false
        struct Err: Error { let status: Int? }

        func send(_ method: String, _ path: String, json: Data?, timeout: TimeInterval) async throws -> Data {
            let (delay, listed, offline): (UInt64, [String: Double], Bool) = lock.withLock {
                calls.append("\(method) \(path)")
                let d = path == "/v1/chat/threads" && !listDelays.isEmpty ? listDelays.removeFirst() : 0
                return (d, self.listed, listOffline)
            }
            // A real read (URLSession) ends with an error when its task is cancelled: so does this one.
            if delay > 0 { try await Task.sleep(nanoseconds: delay) }
            try Task.checkCancellation()
            if path == "/v1/chat/threads" {
                if offline { throw Err(status: nil) }
                let rows = listed.map { #"{"thread_id":"\#($0.key)","title":"\#($0.key)","updated":\#($0.value)}"# }
                return Data(#"{"threads":[\#(rows.joined(separator: ","))]}"#.utf8)
            }
            if path.hasPrefix("/v1/chat/threads/") {
                let id = String(path.dropFirst("/v1/chat/threads/".count).prefix { $0 != "?" })
                guard listed[id] != nil || offline else { throw Err(status: 404) }
                return Data(#"{"thread_id":"\#(id)","status":"idle","transcript":[{"role":"claude","text":"reply in \#(id)"}]}"#.utf8)
            }
            return Data("{}".utf8)
        }
        func status(of error: Error) -> Int? { (error as? Err)?.status }
        func message(for error: Error) -> String { "The Mac didn't answer." }
        func reads(_ id: String) -> Int { lock.withLock { calls.filter { $0.hasPrefix("GET /v1/chat/threads/\(id)") }.count } }
    }

    private func store(_ server: Server) -> ClaudeTabStore {
        ClaudeTabStore(transport: server, draftsKey: "pushtab.\(UUID().uuidString)")
    }
    private func waitUntil(_ what: String, _ ok: () -> Bool) async {
        for _ in 0..<1500 where !ok() { try? await Task.sleep(nanoseconds: 2_000_000) }
        XCTAssertTrue(ok(), what)
    }

    /// THE SCREEN LANDS FIRST, THEN THE TAP IS READ (another app's Chat screen: its landing starts as it appears, the tap a
    /// moment later). The landing's list read comes back first.
    /// MUTATION: delete `guard requestedThread == nil` in `ensureOneTab` AND `if requestedThread != nil { return }` in
    /// `land` -> the most recent tab is opened and read first, red. (Each alone is covered by the other here; the two tests
    /// below pin each one on its own.)
    func testATapWhileTheScreenIsLandingOpensItsTabAndNeverTheMostRecent() async {
        let server = Server()
        server.listDelays = [150_000_000, 400_000_000]        // landing's read back first, then the tap's
        let s = store(server)
        let landing = Task { await s.land() }
        await waitUntil("the landing asked for the list") { server.lock.withLock { server.calls.count } >= 1 }
        await s.open(threadId: "t-push")
        await landing.value
        XCTAssertEqual(s.state.openThreadId, "t-push", "the tapped conversation is the one open")
        XCTAssertEqual(server.reads("t-recent"), 0, "the most recent tab must not be opened over the tapped one")
        XCTAssertFalse(s.landing)
        XCTAssertNil(s.notice)
    }

    /// THE TAP FIRST, THEN THE SCREEN (PrinterPilot's cold launch: the tap selects Chat, which then appears and lands).
    /// MUTATION: delete `if requestedThread != nil { return }` in `land` -> the landing finishes while the tap is still
    /// opening, and the screen says "Could not open a tab" in between, red.
    func testATapBeforeTheScreenLandsOpensItsTab() async {
        let server = Server()
        server.listDelays = [400_000_000, 100_000_000]        // the tap's read is slow; the landing's is quick
        let s = store(server)
        let tap = Task { await s.open(threadId: "t-push") }
        await waitUntil("the tap asked for the list") { server.lock.withLock { server.calls.count } >= 1 }
        await s.land()
        XCTAssertNil(s.state.openThreadId, "the tap's list read is still out")
        XCTAssertTrue(s.landing, "still opening: the screen says so rather than 'Could not open a tab'")
        await tap.value
        XCTAssertEqual(s.state.openThreadId, "t-push")
        XCTAssertEqual(server.reads("t-recent"), 0, "the most recent tab must not be opened over the tapped one")
        XCTAssertFalse(s.landing)
    }

    /// The app coming to the front (`foreground`, on the scene going active, which a tap also does) while the tap opens its
    /// tab must not open the most recent one.
    /// MUTATION: delete `guard requestedThread == nil` in `ensureOneTab` -> the most recent tab is opened and read, red.
    func testComingToTheFrontWhileATapOpensDoesNotOpenTheMostRecent() async {
        let server = Server()
        server.listDelays = [400_000_000, 100_000_000]
        let s = store(server)
        let tap = Task { await s.open(threadId: "t-push") }
        await waitUntil("the tap asked for the list") { server.lock.withLock { server.calls.count } >= 1 }
        await s.foreground()
        await tap.value
        XCTAssertEqual(s.state.openThreadId, "t-push")
        XCTAssertEqual(server.reads("t-recent"), 0, "the most recent tab must not be opened over the tapped one")
    }

    /// THE APP WAS RUNNING on another tab: the tap moves to the one it is about.
    func testATapWhileRunningOnAnotherTabMovesToIt() async {
        let server = Server()
        let s = store(server)
        await s.land()
        XCTAssertEqual(s.state.openThreadId, "t-recent")
        await s.open(threadId: "t-push")
        XCTAssertEqual(s.state.openThreadId, "t-push")
        XCTAssertTrue(s.state.turns.contains { $0.text == "reply in t-push" }, "its conversation is read, not left blank")
    }

    /// PrinterPilot calls `open` from a `.task(id:)` that clears its own id, so SwiftUI cancels that task at once. The tab must
    /// still open AND be read.
    /// MUTATION: call `openRequested` directly in `open(threadId:)` (no task of its own) -> the reads are cancelled, the
    /// conversation stays empty, red.
    func testACancelledCallerStillOpensAndReadsTheTab() async {
        let server = Server()
        server.listDelays = [200_000_000]
        let s = store(server)
        let caller = Task { await s.open(threadId: "t-push") }
        await waitUntil("the tap asked for the list") { server.lock.withLock { server.calls.count } >= 1 }
        caller.cancel()
        await waitUntil("the tapped tab opens and is read") { s.state.turns.contains { $0.text == "reply in t-push" } }
        XCTAssertEqual(s.state.openThreadId, "t-push")
        XCTAssertNil(s.error)
    }

    /// A TAB THAT HAS GONE (closed on another phone or on the computer): never an empty conversation and a 404, but the most
    /// recent tab, with a plain sentence saying why.
    /// MUTATION: delete the `listOk, !state.threads.contains` branch in `openRequested` -> the gone tab is opened and read
    /// (404), no notice, red.
    func testAGoneTabLandsOnTheLatestWithANote() async {
        let server = Server()
        let s = store(server)
        await s.open(threadId: "t-gone")
        XCTAssertEqual(s.state.openThreadId, "t-recent", "the latest conversation, never a dead end")
        XCTAssertEqual(s.notice, ClaudeTabStore.goneNotice)
        XCTAssertEqual(server.reads("t-gone"), 0)
        XCTAssertFalse(s.landing)
        await s.select("t-push")
        XCTAssertNil(s.notice, "the note goes once another tab is opened")
    }

    /// Already on a tab when a gone tab's push is tapped: stay on it, with the note.
    func testAGoneTabWhileRunningStaysOnTheOpenTab() async {
        let server = Server()
        let s = store(server)
        await s.land()
        await s.select("t-push")
        await s.open(threadId: "t-gone")
        XCTAssertEqual(s.state.openThreadId, "t-push")
        XCTAssertEqual(s.notice, ClaudeTabStore.goneNotice)
    }

    /// Offline, the list cannot say a tab has gone: the tapped tab is opened anyway (its own read says what is wrong).
    func testOfflineTheTappedTabIsStillOpened() async {
        let server = Server()
        server.listOffline = true
        let s = store(server)
        await s.open(threadId: "t-push")
        XCTAssertEqual(s.state.openThreadId, "t-push")
        XCTAssertNil(s.notice, "offline is not 'closed'")
    }
}
#endif
