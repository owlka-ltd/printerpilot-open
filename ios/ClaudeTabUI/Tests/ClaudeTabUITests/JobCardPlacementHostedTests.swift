#if os(iOS)
// iOS only (a hosted SwiftUI view on a simulator). Empty under `swift test` on a Mac.
import ClaudeTabCore
import SwiftUI
import UIKit
import XCTest
@testable import ClaudeTabUI

/// Messages after a hand-off card are drawn below it. The REAL
/// `TranscriptView`, hosted in a window: a hand-off card followed by later messages. Where things are DRAWN is read back from
/// the screen (the messages' own text views), so this is what his eye sees.
@MainActor
final class JobCardPlacementHostedTests: XCTestCase {
    private struct NoNetwork: ChatTransport {
        func send(_ method: String, _ path: String, json: Data?, timeout: TimeInterval) async throws -> Data {
            throw ChatHTTPError(status: nil, message: "offline in tests")
        }
        func status(of error: Error) -> Int? { nil }
        func message(for error: Error) -> String { "offline" }
    }

    private var window: UIWindow?
    override func tearDown() async throws { window?.isHidden = true; window = nil }

    private func spin(_ s: Double) { RunLoop.current.run(until: Date().addingTimeInterval(s)) }

    private static func all(_ v: UIView) -> [UIView] { [v] + v.subviews.flatMap(all) }

    /// The conversation the user had: he asked, it was handed to Owlka, then two more messages. Nothing is scrolled: the window is
    /// tall enough to show it all.
    /// MUTATION: draw the cards after every row again (the old `ForEach(jobs)` after `ForEach(s.pending)`) -> the card is
    /// below his newest message, red.
    func testTheHandOffCardStaysAtItsPlaceAndLaterMessagesComeBelowIt() {
        let store = ClaudeTabStore(transport: NoNetwork(), draftsKey: "jobPlace.\(UUID().uuidString)")
        store.state.open("t")
        let job = ChatOwlkaJob(id: "task-a", title: "Download the nutcracker through the app", stage: .pickedUp,
                               stageAt: [.sent: 1_000_111, .pickedUp: 1_000_200], line: "An Owlka tab has it and is starting.",
                               taskId: "task-a")
        store.state.apply(thread: ChatThreadDetail(threadId: "t", status: "idle", transcript: [
            ChatTurn(role: "customer", text: "FIRSTASK download it via the app", at: 1_000_100),
            ChatTurn(role: "assistant", text: "HANDING Passing this to Owlka.", at: 1_000_110,
                     payload: ChatTurnPayload(kind: "owlka_task", taskId: "task-a")),
            ChatTurn(role: "customer", text: "LATERASK are the right files in the library now?", at: 1_000_500),
            ChatTurn(role: "assistant", text: "LATERREPLY both are there.", at: 1_000_520),
        ], activity: ChatActivity(owlkaJobs: [job])))
        let host = UIHostingController(rootView: TranscriptView(store: store, customRow: nil, onTap: {}))
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let w = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        w.frame = CGRect(x: 0, y: 0, width: 402, height: 1800)
        w.rootViewController = host
        w.makeKeyAndVisible()
        window = w
        spin(2.5)

        // The card is SwiftUI drawing (no view of its own to find), so it is found by the room it takes: the messages are
        // real text views, and the card is the only thing tall enough to open a gap of more than 150 pt between two of them.
        func frame(_ marker: String) -> CGRect? {
            Self.all(host.view).compactMap { $0 as? UITextView }.first { $0.text.hasPrefix(marker) }
                .map { $0.convert($0.bounds, to: nil) }
        }
        guard let handing = frame("HANDING"), let later = frame("LATERASK"), let reply = frame("LATERREPLY") else {
            return XCTFail("the messages are not on screen")
        }
        XCTAssertGreaterThan(later.minY - handing.maxY, 150,
                             "nothing between the handing turn and his next message: the card is not at its place")
        XCTAssertLessThan(reply.minY - later.maxY, 80, "something sits between his later message and the reply")
        XCTAssertLessThan(later.minY, reply.minY)
        let img = UIGraphicsImageRenderer(bounds: w.bounds).image { ctx in w.layer.render(in: ctx.cgContext) }
        // For a person to LOOK at (the simulator writes to the Mac's /tmp): kept only when that folder exists.
        if FileManager.default.fileExists(atPath: "/tmp/ppkbd") {
            try? img.pngData()?.write(to: URL(fileURLWithPath: "/tmp/ppkbd/job-card-in-place.png"))
        }
    }
}
#endif
