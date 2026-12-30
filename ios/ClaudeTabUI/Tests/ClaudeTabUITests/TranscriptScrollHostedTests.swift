#if os(iOS)
// iOS only (a hosted SwiftUI view on a simulator): `xcodebuild test -scheme ClaudeTabUI-Package
// -destination 'platform=iOS Simulator,...' -only-testing:ClaudeTabUITests`. Empty under `swift test` on a Mac.
import ClaudeTabCore
import SwiftUI
import UIKit
import XCTest
@testable import ClaudeTabUI

/// The conversation must not jump when a reply arrives. The REAL `TranscriptView`, hosted in a window, fed the way the store's 1.5 s poll
/// feeds it while a reply runs: the live partial grows, tool steps land as turns (not drawn, but they change `turns.count`), and the
/// finished reply replaces the partial. The scroll view's own offset is read back, so this is what The user's thumb sees, not what
/// the code meant.
///
/// Before the fix, every `turns.count` change ran an ANIMATED `scrollTo(bottom)` plus three more at 150 / 600 / 1500 ms, all
/// ignoring "scrolled up": a reader 400 pt up was dragged to the bottom on every poll that brought a tool step.
@MainActor
final class TranscriptScrollHostedTests: XCTestCase {
    private struct NoNetwork: ChatTransport {
        func send(_ method: String, _ path: String, json: Data?, timeout: TimeInterval) async throws -> Data {
            throw ChatHTTPError(status: nil, message: "offline in tests")
        }
        func status(of error: Error) -> Int? { nil }
        func message(for error: Error) -> String { "offline" }
    }

    private var window: UIWindow?
    override func tearDown() async throws {
        window?.isHidden = true
        window = nil
    }

    private static let para = "A reply long enough to wrap over several lines in the conversation, the way a real answer about a print does, "
        + "with more words after that so each block is a good height on a phone."

    private func makeStore(turns n: Int = 30) -> ClaudeTabStore {
        let store = ClaudeTabStore(transport: NoNetwork(), draftsKey: "scrollTest.\(UUID().uuidString)")
        store.state.open("t")
        var turns: [ChatTurn] = []
        for i in 0..<n {
            turns.append(ChatTurn(role: i % 2 == 0 ? "customer" : "assistant", text: "\(i). " + Self.para, at: 1_000 + Double(i)))
        }
        store.state.apply(thread: ChatThreadDetail(threadId: "t", status: "running", transcript: turns))
        store.state.job = ChatJob(jobId: "j", threadId: "t", state: "running", liveText: "Starting to write.")
        return store
    }

    private func host(_ store: ClaudeTabStore) -> UIScrollView {
        let host = UIHostingController(rootView: TranscriptView(store: store, customRow: nil, onTap: {}))
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let w = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        w.frame = CGRect(x: 0, y: 0, width: 390, height: 640)
        w.rootViewController = host
        w.makeKeyAndVisible()
        window = w
        spin(2.5)        // longer than any settle pass, so the opening scrolls are over
        return Self.scrollViews(in: host.view).max { $0.contentSize.height < $1.contentSize.height }!
    }

    private static func scrollViews(in v: UIView) -> [UIScrollView] {
        (v as? UIScrollView).map { [$0] } ?? [] + v.subviews.flatMap { scrollViews(in: $0) }
    }

    private func spin(_ s: Double) { RunLoop.current.run(until: Date().addingTimeInterval(s)) }

    private func distance(_ sv: UIScrollView) -> CGFloat {
        sv.contentSize.height + sv.adjustedContentInset.bottom - sv.bounds.height - sv.contentOffset.y
    }

    /// Runs `step`, then samples the scroll view every 10 ms for `seconds`; returns the largest distance from the bottom seen
    /// and the offsets seen.
    private func watch(_ sv: UIScrollView, for seconds: Double, _ step: () -> Void) -> (maxDistance: CGFloat, offsets: [CGFloat]) {
        step()
        var maxD: CGFloat = 0
        var offs: [CGFloat] = []
        let end = Date().addingTimeInterval(seconds)
        while Date() < end {
            RunLoop.current.run(until: Date().addingTimeInterval(0.01))
            maxD = max(maxD, distance(sv))
            offs.append(sv.contentOffset.y)
        }
        return (maxD, offs)
    }

    /// One poll of a running reply: two tool steps land (turns.count changes) and the partial grows by a paragraph.
    private func poll(_ store: ClaudeTabStore, _ n: Int) {
        let k = store.state.turns.count
        store.state.apply(thread: ChatThreadDetail(threadId: "t", status: "running", from: k, transcript: [
            ChatTurn(role: "tool", text: "read it", at: 2_000 + Double(n), tool: "read_text_file"),
            ChatTurn(role: "tool", text: "read it", at: 2_001 + Double(n), tool: "list_files"),
        ]))
        let live = (store.state.job?.liveText ?? "") + "\n\n" + Self.para
        store.state.job = ChatJob(jobId: "j", threadId: "t", state: "running", liveText: live)
    }

    /// The reply ends: the partial goes, the finished block arrives, the turn is idle.
    private func finish(_ store: ClaudeTabStore) {
        let k = store.state.turns.count
        let text = store.state.job?.liveText ?? ""
        store.state.job = ChatJob(jobId: "j", threadId: "t", state: "done")
        store.state.apply(thread: ChatThreadDetail(threadId: "t", status: "idle", from: k, transcript: [
            ChatTurn(role: "assistant", text: text, at: 3_000),
        ]))
    }

    // MARK: (a) scrolled up: NOTHING moves the reader

    /// MUTATION: restore `.onChange(of: s.turns.count) { withAnimation { proxy.scrollTo("bottom") } }` or the 150/600/1500 ms
    /// `.task` re-scroll: the reader is dragged to the bottom and this goes red.
    func testAReaderWhoScrolledUpIsNotMovedWhileTheReplyStreamsAndEnds() {
        let store = makeStore()
        let sv = host(store)
        XCTAssertLessThan(distance(sv), 2, "opens at the newest line")
        sv.setContentOffset(CGPoint(x: 0, y: sv.contentOffset.y - 400), animated: false)
        spin(0.3)
        let reading = sv.contentOffset.y
        for n in 0..<3 {
            let w = watch(sv, for: 1.8) { poll(store, n) }
            for o in w.offsets { XCTAssertEqual(o, reading, accuracy: 1, "poll \(n) moved a reader who had scrolled up") }
        }
        let w = watch(sv, for: 1.8) { finish(store) }
        for o in w.offsets { XCTAssertEqual(o, reading, accuracy: 1, "the reply ending moved a reader who had scrolled up") }
    }

    /// Scrolled up only a little (under the 96 pt the skip-to-bottom button needs): still reading, still left alone.
    /// MUTATION: restore `.onChange(of: s.job?.liveText) { if !scrolledUp { proxy.scrollTo("bottom") } }`: a reader 60 pt up
    /// is not "scrolled up" by the button's rule, so every poll pulled him back down.
    func testAReaderAFewLinesUpIsNotPulledBackDown() {
        let store = makeStore()
        let sv = host(store)
        sv.setContentOffset(CGPoint(x: 0, y: sv.contentOffset.y - 60), animated: false)
        spin(0.3)
        let reading = sv.contentOffset.y

        for n in 0..<2 {
            let w = watch(sv, for: 1.8) { poll(store, n) }
            for o in w.offsets { XCTAssertEqual(o, reading, accuracy: 1, "poll \(n) pulled a reader 60 pt up back to the bottom") }
        }
    }

    // MARK: (b) at the bottom: follows, without a jump

    /// At the newest line the view follows every poll and the end of the reply, and never strays far enough from the bottom
    /// to flash the skip-to-bottom button (96 pt): the "false scrolled up" a growing reply could cause.
    func testAtTheBottomTheViewFollowsTheReplyWithoutStraying() {
        let store = makeStore()
        let sv = host(store)
        XCTAssertLessThan(distance(sv), 2)
        for n in 0..<3 {
            let w = watch(sv, for: 1.8) { poll(store, n) }
            XCTAssertLessThan(w.maxDistance, SkipToBottom.showsAbove, "poll \(n): strayed \(w.maxDistance) pt from the bottom")
            XCTAssertLessThan(distance(sv), 2, "poll \(n): did not end at the newest line")
        }
        let w = watch(sv, for: 1.8) { finish(store) }
        XCTAssertLessThan(w.maxDistance, SkipToBottom.showsAbove)
        XCTAssertLessThan(distance(sv), 2, "the finished reply is not at the bottom")
    }

    /// At the bottom, a poll moves the view ONCE, by the new content, never back and forth (the old code's animated
    /// scroll plus three re-scrolls fought each other and the size-change anchor).
    func testAtTheBottomAPollNeverMovesTheViewBackwards() {
        let store = makeStore()
        let sv = host(store)
        for n in 0..<3 {
            let w = watch(sv, for: 1.8) { poll(store, n) }
            for (a, b) in zip(w.offsets, w.offsets.dropFirst()) {
                XCTAssertGreaterThanOrEqual(b, a - 0.5, "poll \(n): the view moved back up (\(a) -> \(b)), a visible jump")
            }
        }
    }

    // MARK: the customer's own actions still go to the bottom

    /// Sending is the customer's own act: wherever he was, his message is shown.
    func testSendingFromHigherUpGoesToTheBottom() {
        let store = makeStore()
        let sv = host(store)
        sv.setContentOffset(CGPoint(x: 0, y: sv.contentOffset.y - 500), animated: false)
        spin(0.3)
        store.state.queue(PendingSend(threadId: "t", text: "And another thing."))
        spin(1.5)
        XCTAssertLessThan(distance(sv), 2, "a message he just sent is out of sight")
    }
}
#endif
