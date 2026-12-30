import XCTest

/// A reply-ready push tapped while the app is NOT running: the app starts, and the tap is handed over before any screen
/// exists (`PP_TEST_COLD_CHAT_TAP`, in the app delegate, the earliest iOS can deliver it). The app must open Chat on the tab
/// the push was about, not on the tab it would restore, nor on the most recent conversation. Simulators cannot tap a real
/// lock-screen notification from a test; everything after iOS's hand-over is the real code.
final class ChatPushTapUITests: XCTestCase {
    private let app = XCUIApplication()
    private let out = "/tmp/pp_pushtab"

    override func setUpWithError() throws { continueAfterFailure = false }
    override func tearDownWithError() throws { app.terminate() }

    private func el(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id] }
    private func selectedChatTab() -> String? {
        let t = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'chatTab-' AND identifier != 'chatTab-new' AND isSelected == true")).firstMatch
        return t.waitForExistence(timeout: 20) ? t.identifier : nil
    }
    private func shot(_ name: String) {
        let png = XCUIScreen.main.screenshot().pngRepresentation
        try? FileManager.default.createDirectory(atPath: out, withIntermediateDirectories: true)
        try? png.write(to: URL(fileURLWithPath: "\(out)/\(name).png"))
        let a = XCTAttachment(data: png, uniformTypeIdentifier: "public.png"); a.name = name; a.lifetime = .keepAlways; add(a)
    }
    private func launch(tap thread: String?, reset: Bool) {
        app.launchArguments = ["--uitesting", "--mockhub"] + (reset ? ["--reset-ui-state"] : [])
        app.launchEnvironment = thread.map { ["PP_TEST_COLD_CHAT_TAP": $0] } ?? [:]
        app.launch()
    }

    /// Two conversations, the OLDER one tapped. Then a push for a conversation that has been closed: Chat, the latest tab,
    /// and a plain sentence, never a dead end.
    /// MUTATION: delete `guard let app else { pending = info; return }` in `NotificationTap.handle` -> the app opens on
    /// Printers (the tap is dropped), red.
    func testAColdLaunchFromAReplyPushOpensThatConversation() {
        launch(tap: nil, reset: true)
        let chat = app.tabBars.buttons["Chat"]
        XCTAssertTrue(chat.waitForExistence(timeout: 20)); chat.tap()
        guard let first = selectedChatTab() else { return XCTFail("Chat opens on a tab") }
        el("chatTab-new").tap()
        let deadline = Date().addingTimeInterval(20)
        var second = first
        while second == first && Date() < deadline { second = selectedChatTab() ?? first; if second == first { usleep(300_000) } }
        XCTAssertNotEqual(second, first, "a second, newer tab")
        app.terminate()

        let firstId = String(first.dropFirst("chatTab-".count))
        launch(tap: firstId, reset: false)
        XCTAssertTrue(chat.waitForExistence(timeout: 20))
        XCTAssertTrue(chat.isSelected, "the app opens on Chat, not the tab it would restore")
        XCTAssertEqual(selectedChatTab(), first, "on the conversation the push was about, not the most recent")
        sleep(3)
        XCTAssertEqual(selectedChatTab(), first, "and it stays there once the list has settled")
        shot("pp_push_cold_open_tab")
        app.terminate()

        launch(tap: "closed-long-ago", reset: false)
        XCTAssertTrue(chat.waitForExistence(timeout: 20))
        XCTAssertTrue(chat.isSelected, "Chat, even for a conversation that has gone")
        XCTAssertNotNil(selectedChatTab(), "a real tab is open, never an empty one")
        let note = app.staticTexts["The conversation that notification was about has been closed, so you are on your latest one."]
        XCTAssertTrue(note.waitForExistence(timeout: 20), "it says why, in plain words")
        shot("pp_push_cold_gone_tab")
    }
}
