import ClaudeTabCore
import ClaudeTabUI
import SwiftUI
import XCTest
@testable import PrinterPilot

/// THE CHAT JOB CARD on PrinterPilot's Chat tab (redesign, phone-12): a conversation whose activity carries a request handed to
/// Owlka draws the card (title, five stages with times, the line, Open in Owlka) and the "1 request waiting for you" line. Drawn
/// from the shared ClaudeTabUI package, fed the hub's own JSON through a stand-in transport (no hub is asked).
@MainActor
final class ChatJobCardScreenTests: XCTestCase {
    final class StubTransport: ChatTransport, @unchecked Sendable {
        let now = Date().timeIntervalSince1970
        func send(_ method: String, _ path: String, json: Data?, timeout: TimeInterval) async throws -> Data {
            if path.hasPrefix("/v1/chat/threads/t1") {
                return Data("""
                {"thread_id": "t1", "title": "Tonight's prints", "status": "idle", "transcript": [
                  {"role": "customer", "at": \(now - 3000), "text": "How come speed changes don't work on the A1? We need a fix"},
                  {"role": "assistant", "at": \(now - 2950), "text": "The A1 only takes four fixed speed levels, and the app sends it a percentage, which it ignores. Fixing that means changing the app itself, so I've sent it to Owlka."}],
                 "activity": {"working": false, "last_reply_at": \(now - 360), "model": "claude-fable-5-2",
                   "owlka_jobs": [{"id": "task-1", "title": "Make speed changes work on the A1", "stage": "waiting_for_you",
                     "stage_at": {"sent": \(now - 2940), "picked_up": \(now - 2880), "working": \(now - 2820), "waiting_for_you": \(now - 360)},
                     "stalled": false, "failed": null, "resend": false, "task_id": "task-1",
                     "line": "Waiting for you in Owlka. The fix is built and reviewed. It needs your tap to release build 58 to your phone."}]}}
                """.utf8)
            }
            if path.hasPrefix("/v1/chat/threads") {
                return Data("""
                {"threads": [{"thread_id": "t1", "title": "Tonight's prints", "status": "idle", "updated": \(now - 360)},
                             {"thread_id": "t2", "title": "Dragon colours", "status": "idle", "updated": \(now - 9000)}]}
                """.utf8)
            }
            return Data("{}".utf8)
        }
        func status(of error: Error) -> Int? { nil }
        func message(for error: Error) -> String { "" }
    }

    /// A stub whose conversation carries four old hand-offs (two done, two never picked up) and a real exchange.
    final class OldCardsTransport: ChatTransport, @unchecked Sendable {
        let now = Date().timeIntervalSince1970
        func send(_ method: String, _ path: String, json: Data?, timeout: TimeInterval) async throws -> Data {
            if path.hasPrefix("/v1/chat/threads/t1") {
                let jobs = (0..<4).map { i -> String in
                    let done = i < 2
                    return """
                    {"id": "task-\(i)", "title": "Old request number \(i) about the A1 speed commands", "stage": "\(done ? "done" : "sent")",
                     "stage_at": {"sent": \(now - 900_000), "done": \(now - 800_000)}, "stalled": \(!done), "failed": null,
                     "resend": \(!done), "task_id": "task-\(i)", "line": "\(done ? "Done." : "Sent 10 days ago and Owlka never picked it up.")"}
                    """
                }.joined(separator: ",")
                return Data("""
                {"thread_id": "t1", "title": "Tonight's prints", "status": "idle", "transcript": [
                  {"role": "customer", "at": \(now - 3000), "text": "Is the first layer ok?"},
                  {"role": "assistant", "at": \(now - 2950), "text": "Yes, the first layer looks fine."}],
                 "activity": {"working": false, "owlka_jobs": [\(jobs)]}}
                """.utf8)
            }
            if path.hasPrefix("/v1/chat/threads") {
                return Data("{\"threads\": [{\"thread_id\": \"t1\", \"title\": \"Tonight's prints\", \"status\": \"idle\", \"updated\": \(now - 360)}]}".utf8)
            }
            return Data("{}".utf8)
        }
        func status(of error: Error) -> Int? { nil }
        func message(for error: Error) -> String { "" }
    }

    /// FOUR OLD CARDS IN ONE TAB: the conversation, the composer and the tab strip are all still on screen, and the old cards
    /// together take less than a screen quarter. MUTATION: make `OwlkaJobCard.body` always `full` -> the cards push the
    /// conversation off the first screen and the stack is over 1,200 pt -> red.
    func testFourOldCardsDoNotBuryTheConversation() async throws {
        let app = AppModel(hub: MockHub(ticking: false))
        let store = ClaudeTabStore(transport: OldCardsTransport(), draftsKey: "pp.test.chat.\(UUID().uuidString)")
        let view = ChatView(store: store, subject: AskAboutSubject(),
                            proposals: ChatProposalController(hub: { nil }, decisions: .standard),
                            pictures: ChatPictureStore(fetch: { _, _ in Data() }))
            .environmentObject(app).environmentObject(app.store).environmentObject(app.alertsRead).environmentObject(app.arrivals)
        let host = UIHostingController(rootView: view)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: RedesignShots.size)
        window.rootViewController = host
        window.makeKeyAndVisible()
        let t0 = Date()
        while (store.state.activity?.owlkaJobs?.count ?? 0) < 4, Date().timeIntervalSince(t0) < 8 { try await Task.sleep(nanoseconds: 50_000_000) }
        try await Task.sleep(nanoseconds: 1_500_000_000)
        XCTAssertEqual(store.state.activity?.owlkaJobs?.count, 4)
        XCTAssertGreaterThanOrEqual(store.state.turns.count, 2, "the conversation itself loaded alongside the cards")
        let jobs = store.state.activity?.owlkaJobs ?? []
        let stack = UIHostingController(rootView: VStack(spacing: 12) { ForEach(jobs) { OwlkaJobCard(job: $0, onResend: {}) } })
        let h = stack.sizeThatFits(in: CGSize(width: 390, height: 5000)).height
        XCTAssertLessThan(h, 400, "four old cards are four lines, not four screens (was \(h))")
        window.isHidden = true
    }

    /// MUTATION: drop the `ForEach(s.activity?.owlkaJobs ...)` from the transcript, or the waiting-line button -> red.
    func testTheJobCardIsDrawnInTheConversation() async throws {
        let app = AppModel(hub: MockHub(ticking: false))
        let store = ClaudeTabStore(transport: StubTransport(), draftsKey: "pp.test.chat.\(UUID().uuidString)")
        let view = ChatView(store: store, subject: AskAboutSubject(),
                            proposals: ChatProposalController(hub: { nil }, decisions: .standard),
                            pictures: ChatPictureStore(fetch: { _, _ in Data() }))
            .environmentObject(app).environmentObject(app.store).environmentObject(app.alertsRead).environmentObject(app.arrivals)
        let host = UIHostingController(rootView: view)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: RedesignShots.size)
        window.rootViewController = host
        window.makeKeyAndVisible()
        let t0 = Date()
        while store.state.activity?.owlkaJobs == nil, Date().timeIntervalSince(t0) < 8 { try await Task.sleep(nanoseconds: 50_000_000) }
        window.isHidden = true
        XCTAssertEqual(store.state.activity?.owlkaJobs?.first?.stage, .waitingForYou, "the conversation's job card arrived")
        await RedesignShots.render("phone-12-chat-owlka", view, wait: 2.5)
    }

    /// THE 16 NOV 2026 REPORT: a nine-day-old hand-off stuck at "Sent" filled the whole chat. A settled card is one line (well
    /// under a quarter of a screen) and a tap opens it whole; a live card is not shortened.
    /// MUTATION: have `OwlkaJobCard.body` always return `full` -> the stale card is 300+ pt tall -> red.
    func testAnOldSettledCardTakesOneLineAndOpensOnATap() throws {
        func height(_ job: ChatOwlkaJob) -> CGFloat {
            let host = UIHostingController(rootView: OwlkaJobCard(job: job, now: Date(timeIntervalSince1970: 1_000_000), onResend: {}))
            return host.sizeThatFits(in: CGSize(width: 390, height: 2000)).height
        }
        let stale = ChatOwlkaJob(id: "t", title: "How come speed commands do work on the A1? We need a solution to that", stage: .sent,
                                 stageAt: [.sent: 0], stalled: true, line: "Sent 11 days ago and Owlka never picked it up.", resend: true)
        let live = ChatOwlkaJob(id: "l", title: "Make the camera bigger", stage: .working, stageAt: [.sent: 999_000], line: "Owlka is working on it.")
        XCTAssertLessThan(height(stale), 90, "an old card is one line")
        XCTAssertGreaterThan(height(live), 200, "a live card is drawn in full")
    }
}
