import XCTest

/// Chat in the real app against the built-in MockHub (its first printer is the SV08 Max).
final class ChatUITests: XCTestCase {
    let app = XCUIApplication()
    override func setUpWithError() throws { continueAfterFailure = false }
    override func tearDownWithError() throws { app.terminate() }
    private func launch() {
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
        XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 15))
    }
    private func element(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }

    /// MUTATION: delete `case chat` from `AppTab` -> three tabs, red. Add a fifth -> red.
    /// MUTATION: re-add `.composerOverlay` to RootView -> a "composerBubble" exists on a tab, red.
    func testFourTabsAndNoSpeechBubbleOnAnyOfThem() {
        launch()
        let tabs = app.tabBars.firstMatch.buttons.allElementsBoundByIndex
        XCTAssertEqual(tabs.map(\.label), ["Printers", "Make", "Jobs", "Chat"])
        for t in tabs {
            t.tap()
            XCTAssertFalse(app.buttons["composerBubble"].exists, "a speech bubble floats over \(t.label)")
        }
    }

    /// MUTATION: remove the `.toolbar` button from PrinterDetailView -> the printer page has no way into Chat, red.
    /// MUTATION: remove `selection = .chat` in RootView's `.onReceive(.askAbout)` -> the tab does not move, red.
    func testAskAboutThisPrinterOpensChatWithTheSubjectAttached() {
        launch()
        XCTAssertTrue(app.buttons["printerCard-sv08-max"].waitForExistence(timeout: 15))
        app.buttons["printerCard-sv08-max"].tap()
        XCTAssertTrue(element("askAboutPrinter").waitForExistence(timeout: 5))
        element("askAboutPrinter").tap()
        XCTAssertTrue(element("composerField").waitForExistence(timeout: 5), "Chat is showing")
        // A NEW tab, the subject already in the box.
        let field = element("composerField")
        let filled = NSPredicate(format: "value CONTAINS 'about SV08 Max'")
        expectation(for: filled, evaluatedWith: field)
        waitForExpectations(timeout: 5)
    }

    /// Opens Chat and taps into the field so the keyboard is up. Fails (rather than skipping) if no keyboard appears, because a
    /// pass without a keyboard would prove nothing about getting out of one.
    private func typeIntoChat() {
        launch()
        app.tabBars.firstMatch.buttons["Chat"].tap()
        let field = element("composerField")
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        field.tap()
        XCTAssertTrue(app.keyboards.firstMatch.waitForExistence(timeout: 5),
                      "no software keyboard came up (is the simulator's hardware keyboard connected?)")
        XCTAssertFalse(app.tabBars.firstMatch.buttons["Jobs"].isHittable, "with the keyboard up the tab bar is covered: this is the trap")
    }

    /// The way back is the reference app's: a tap on the conversation. There is NO floating "Done" pill.
    /// MUTATION: put the Done pill back in ClaudeTabUI Composer -> "composerKeyboardDone" exists, red.
    func testThereIsNoDonePillAndATapPutsTheKeyboardAwayAndTheTabsAreReachable() {
        typeIntoChat()
        XCTAssertFalse(element("composerKeyboardDone").waitForExistence(timeout: 2), "no Done pill: Owlka has none")
        element("chatTranscript").coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.6)).tap()   // 0.6: the transcript now runs up UNDER the pinned tab strip (a safeAreaBar), so 0.3 lands on the strip
        let gone = NSPredicate(format: "exists == false")
        expectation(for: gone, evaluatedWith: app.keyboards.firstMatch)
        waitForExpectations(timeout: 5)
        XCTAssertTrue(app.tabBars.firstMatch.buttons["Jobs"].isHittable)
        app.tabBars.firstMatch.buttons["Jobs"].tap()
        XCTAssertTrue(app.tabBars.firstMatch.buttons["Jobs"].isSelected)
    }

    /// Dragging the conversation down also puts the keyboard away, even though there is almost nothing in it to scroll.
    /// MUTATION: delete `.scrollDismissesKeyboard(.interactively)` from ChatTranscriptView -> the keyboard stays, red.
    func testDraggingTheConversationDownPutsTheKeyboardAway() {
        typeIntoChat()
        let t = element("chatTranscript")
        let from = t.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.45))   // below the pinned tab strip (a safeAreaBar)
        let to = t.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.95))
        from.press(forDuration: 0.1, thenDragTo: to)
        let gone = NSPredicate(format: "exists == false")
        expectation(for: gone, evaluatedWith: app.keyboards.firstMatch)
        waitForExpectations(timeout: 5)
    }

    /// Tapping the conversation puts the keyboard away.
    /// MUTATION: delete the `simultaneousGesture(TapGesture()...)` in ChatTranscriptView -> the keyboard stays, red.
    func testTappingTheConversationPutsTheKeyboardAway() {
        typeIntoChat()
        element("chatTranscript").coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.6)).tap()   // 0.6: the transcript now runs up UNDER the pinned tab strip (a safeAreaBar), so 0.3 lands on the strip
        let gone = NSPredicate(format: "exists == false")
        expectation(for: gone, evaluatedWith: app.keyboards.firstMatch)
        waitForExpectations(timeout: 5)
        XCTAssertTrue(app.tabBars.firstMatch.buttons["Jobs"].isHittable)
    }

    /// A fresh Chat shows a conversation chip.
    /// MUTATION: delete the `if selected == nil { chip(...) }` in ConversationTabs -> no "chatTab-new", red.
    func testChatOpensWithAConversationOpen() {
        launch()
        app.tabBars.firstMatch.buttons["Chat"].tap()
        XCTAssertTrue(element("chatTab-new").waitForExistence(timeout: 5))
    }
}

/// THE CONVERSATION ON SCREEN, in the reference app's shared chat (ClaudeTabUI). Restored: these were pixel tests over the
/// old `ChatView` and were deleted with it in #413, so nothing pinned them. Against the demo hub's scripted chat, which
/// answers after `MockChatBackend.answerDelay` (1.5 s under UI tests), so "while it works" is a real window.
final class ChatOnScreenUITests: XCTestCase {
    let app = XCUIApplication()
    override func setUpWithError() throws { continueAfterFailure = false }
    override func tearDownWithError() throws { app.terminate() }
    private func element(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }

    private func openChat() {
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
        XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 15))
        app.tabBars.firstMatch.buttons["Chat"].tap()
        XCTAssertTrue(element("composerField").waitForExistence(timeout: 10))
    }

    private func send(_ words: String) {
        let field = element("composerField")
        field.tap()
        field.typeText(words)
        element("composerSend").tap()
    }

    /// His words and the reply are on screen, and still there after leaving the tab and coming back.
    /// MUTATION: delete the `ForEach(rows)` in `TranscriptView` -> no YOU block, red.
    func testTheConversationIsVisibleAndStaysVisible() {
        openChat()
        send("Why is the first layer rough on my printer?")
        XCTAssertTrue(element("chatMsgYou").waitForExistence(timeout: 10), "his message is drawn")
        XCTAssertTrue(element("chatMsgClaude").waitForExistence(timeout: 15), "the reply is drawn")
        // The keyboard covers the tab bar while it is up: put it away first, as he would.
        element("chatTranscript").coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.6)).tap()   // 0.6: the transcript now runs up UNDER the pinned tab strip (a safeAreaBar), so 0.3 lands on the strip // the reference app's way out of the keyboard
        XCTAssertTrue(app.keyboards.firstMatch.waitForNonExistence(timeout: 5))
        app.tabBars.firstMatch.buttons["Printers"].tap()
        XCTAssertTrue(app.descendants(matching: .any).matching(identifier: "topbar").staticTexts["Printers"].firstMatch.waitForExistence(timeout: 10),
                      "the Printers tab is showing")
        app.tabBars.firstMatch.buttons["Chat"].tap()
        XCTAssertTrue(element("chatMsgYou").waitForExistence(timeout: 10), "his message is still there after coming back")
        XCTAssertTrue(element("chatMsgClaude").exists, "and so is the reply")
        let mine = app.staticTexts.containing(NSPredicate(format: "label CONTAINS %@", "first layer rough")).firstMatch
        XCTAssertTrue(mine.exists, "his own words, not just an empty block")
    }

    /// A new tab is empty: so the check above is reading the transcript, not the chrome.
    /// MUTATION: make `ClaudeTabStore.newTab` keep the old thread open -> his message stays on screen, red.
    func testANewTabIsEmptyOnScreen() {
        openChat()
        send("Why is the first layer rough on my printer?")
        XCTAssertTrue(element("chatMsgClaude").waitForExistence(timeout: 15))
        element("chatTab-new").tap()
        // The reference app draws a new tab as an empty page (no "Ask ... anything" line), so empty is read as
        // "none of the other tab's messages", with the composer ready.
        XCTAssertTrue(element("chatMsgYou").waitForNonExistence(timeout: 10), "a new tab shows none of the other tab's conversation")
        XCTAssertFalse(element("chatMsgClaude").exists, "nor its replies")
        XCTAssertTrue(element("composerField").exists)
    }

    /// The user's screenshot: his message drawn AND the same words still in the field while it worked (the duplicate-send hazard).
    /// MUTATION: stop the composer clearing its text when Send is tapped -> the words are in the field, red.
    func testASentMessageIsNotStillInTheFieldWhileTheAssistantIsWorking() {
        openChat()
        let words = "Load up the 16x wyverns onto the max printer"
        send(words)
        XCTAssertTrue(element("chatMsgYou").waitForExistence(timeout: 10))
        XCTAssertTrue(element("chatWorking").exists, "precondition: the assistant is still working")
        let value = element("composerField").value as? String ?? ""
        XCTAssertFalse(value.contains("wyverns"), "the sent words are still in the field while it works: \(value)")
        XCTAssertTrue(element("chatMsgClaude").waitForExistence(timeout: 15))
        XCTAssertFalse((element("composerField").value as? String ?? "").contains("wyverns"))
    }

    /// Including after he closes the last one.
    /// MUTATION: drop the `ensureOneTab()` after `closeTab` removes the last tab -> no conversation open, no field, red.
    func testClosingTheLastTabLeavesOneOpen() {
        openChat()
        send("hello")
        XCTAssertTrue(element("chatMsgClaude").waitForExistence(timeout: 15))
        let tabs = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@ AND identifier != %@", "chatTab-", "chatTab-new"))
        XCTAssertEqual(tabs.count, 1, "precondition: one tab")
        // the visible x on the tab chip (no long-press needed); it opens the same confirmation
        let x = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@", "chatTabClose-")).firstMatch
        XCTAssertTrue(x.waitForExistence(timeout: 5), "every tab has a visible close x")
        x.tap()
        let confirm = app.sheets.buttons["Close tab"].exists ? app.sheets.buttons["Close tab"] : app.buttons["Close tab"].firstMatch
        XCTAssertTrue(confirm.waitForExistence(timeout: 5))
        confirm.tap()
        XCTAssertTrue(element("chatMsgClaude").waitForNonExistence(timeout: 10), "a fresh, empty tab is open")
        XCTAssertTrue(element("composerField").exists)
        XCTAssertEqual(tabs.count, 1, "exactly one tab is open")
    }
}

/// WHAT A CUSTOMER LOSES WHEN iOS ENDS THE APP WHILE IT IS SUSPENDED.
///
/// The user's phone reports 7 to 14 `memory_pressure` exits a day; the app cannot stop iOS doing that, so each one has to cost
/// him nothing. This reproduces it: go to the Home Screen (iOS saves the scene then), END the process, and launch again. The
/// relaunch deliberately does NOT pass `--reset-ui-state`, which would clear what is being tested. (Moved here from
/// `ComposerUITests` when the bubble went: a deleted test never fails, so these were carried over.)
final class ReclaimUITests: XCTestCase {
    let app = XCUIApplication()
    override func setUpWithError() throws { continueAfterFailure = false }
    override func tearDownWithError() throws { app.terminate() }

    private func element(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }

    private func launch(reset: Bool) {
        app.launchArguments = ["--uitesting", "--mockhub"] + (reset ? ["--reset-ui-state"] : [])
        app.launch()
        XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 20))
    }

    private func reclaim() {
        XCUIDevice.shared.press(.home)
        Thread.sleep(forTimeInterval: 2)
        app.terminate()
        launch(reset: false)
    }

    /// MUTATION: delete `drafts?.save(text)` in `ComposerModel.text`'s didSet. The field comes back empty.
    /// MUTATION: pass `drafts: nil` to the chat model in `RootView.init`. The field comes back empty.
    func testAHalfWrittenMessageIsStillThereAfterTheAppIsEnded() {
        launch(reset: true)
        app.tabBars.firstMatch.buttons["Chat"].tap()
        let field = element("composerField")
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        field.tap()
        field.typeText("Why is my print stringing?")
        reclaim()
        XCTAssertTrue(app.tabBars.firstMatch.buttons["Chat"].isSelected, "he was in Chat, and comes back to Chat")
        XCTAssertEqual(element("composerField").value as? String, "Why is my print stringing?",
                       "what he typed must survive the app being ended in the background")
    }

    /// MUTATION: make `@SceneStorage("pp.selectedTab")` an `@State` again. He comes back to Printers, not Jobs.
    func testTheTabHeWasOnIsTheTabHeComesBackTo() {
        launch(reset: true)
        app.tabBars.firstMatch.buttons["Jobs"].tap()
        XCTAssertTrue(app.tabBars.firstMatch.buttons["Jobs"].isSelected)
        reclaim()
        XCTAssertTrue(app.tabBars.firstMatch.buttons["Jobs"].isSelected, "came back to the wrong tab")
    }

    /// MUTATION: remove `restoreOpenPrinter()` from the Printers `.task`. He comes back to the list.
    func testThePrinterHeWasWatchingIsStillOnScreen() {
        launch(reset: true)
        let card = app.buttons["printerCard-sv08-max"]
        XCTAssertTrue(card.waitForExistence(timeout: 15))
        card.tap()
        XCTAssertTrue(element("askAboutPrinter").waitForExistence(timeout: 5))
        reclaim()
        XCTAssertFalse(app.buttons["printerCard-sv08-max"].waitForExistence(timeout: 6),
                       "the printer list is showing: the open printer was not restored")
        XCTAssertTrue(element("askAboutPrinter").exists, "the printer's own page is showing")
        // And nothing alarming greets him on the way back.
        XCTAssertFalse(app.staticTexts["Can't reach the hub"].exists)
    }
}

/// THE ASSISTANT'S PROPOSAL, driven with real taps (an in-process test cannot synthesise one, and a tap swallowed by the row it sits
/// in has shipped before). The demo hub holds one seeded conversation when launched with `--mock-chat-proposal`.
final class ChatProposalUITests: XCTestCase {
    let app = XCUIApplication()
    override func setUpWithError() throws { continueAfterFailure = false }
    override func tearDownWithError() throws { app.terminate() }
    private func element(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }
    private func openSeeded() {
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state", "--mock-chat-proposal"]
        app.launch()
        XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 15))
        app.tabBars.firstMatch.buttons["Chat"].tap()
        let tab = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@", "chatTab-seed-proposal")).firstMatch
        XCTAssertTrue(tab.waitForExistence(timeout: 10))
        tab.tap()
        XCTAssertTrue(element("chatProposalCard").waitForExistence(timeout: 10), "the proposal is on screen")
    }

    /// MUTATION: replace the transcript's `.simultaneousGesture(TapGesture())` with `.onTapGesture` -> the row swallows the tap,
    /// no result line appears, red. MUTATION: delete the card from `ChatView`'s row switch -> no card, red.
    func testTappingDoItSendsItAndTheCardSaysSo() {
        openSeeded()
        XCTAssertTrue(element("chatProposalCannotUndo").exists, "the card says it cannot be undone")
        let doIt = element("chatProposalDo")
        XCTAssertTrue(doIt.isHittable)
        doIt.tap()
        let result = element("chatProposalResult")
        XCTAssertTrue(result.waitForExistence(timeout: 10), "tapping Do it produced a visible answer")
        XCTAssertEqual(result.label, "Temperature set.")
        XCTAssertFalse(element("chatProposalDo").exists, "the buttons are gone: one tap, one send")
    }

    /// A PROPOSAL FROM BEFORE HIS NEXT MESSAGE IS HISTORY: still shown, no longer answerable (restored from the old
    /// `ChatProposalTests`, deleted with the old chat in #413). In the shared transcript a CLAUDE block's footer is `isLatest`
    /// only on the newest row, and `ChatView.footer` passes that as the card's `actionable`.
    /// MUTATION: pass `actionable: true` to `ChatProposalRow` in `ChatView.footer` -> Do it is still there, red.
    func testAProposalFromBeforeHisNextMessageHasNoButtons() {
        openSeeded()
        XCTAssertTrue(element("chatProposalDo").exists, "control: the latest proposal can be answered")
        let field = element("composerField")
        field.tap()
        field.typeText("never mind")
        element("composerSend").tap()
        XCTAssertTrue(element("chatProposalDo").waitForNonExistence(timeout: 10), "an older proposal has no buttons")
        XCTAssertTrue(element("chatProposalCard").exists, "but it is still shown")
    }

    /// MUTATION: make `decline` do nothing visible -> the card still shows buttons, red.
    func testTappingNotNowSaysNothingWasSent() {
        openSeeded()
        element("chatProposalNotNow").tap()
        let result = element("chatProposalResult")
        XCTAssertTrue(result.waitForExistence(timeout: 5))
        XCTAssertEqual(result.label, "Cancelled. Nothing was sent.")
        XCTAssertFalse(element("chatProposalDo").exists)
    }
}

/// DEVD IN THE CONVERSATION (APP-CONTRACT-1C), on the demo hub with `--mock-chat-devd`: a progress note carrying a screenshot,
/// then the release question with Release / Not yet buttons. Also writes the screenshots to `PP_SHOTS_DIR` when set.
final class ChatDevdUITests: XCTestCase {
    let app = XCUIApplication()
    override func setUpWithError() throws { continueAfterFailure = false }
    override func tearDownWithError() throws { app.terminate() }
    private func element(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }

    private func shot(_ name: String) {
        let s = XCUIScreen.main.screenshot()
        let a = XCTAttachment(screenshot: s)
        a.name = name
        a.lifetime = .keepAlways
        add(a)
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? s.pngRepresentation.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
        }
    }

    /// MUTATION: delete the `.choices` row in `ChatTranscriptView` -> no buttons, red. MUTATION: delete the `.picture` row -> red.
    func testTheReleaseQuestionHasButtonsAndThePictureShows() {
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state", "--mock-chat-devd"]
        app.launch()
        XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 15))
        app.tabBars.firstMatch.buttons["Chat"].tap()
        let tab = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@", "chatTab-seed-devd")).firstMatch
        XCTAssertTrue(tab.waitForExistence(timeout: 10))
        tab.tap()
        let release = app.buttons["chatChoice-0"]
        XCTAssertTrue(release.waitForExistence(timeout: 10), "the Release button is on screen")
        XCTAssertEqual(release.label, "Release")
        XCTAssertEqual(app.buttons["chatChoice-1"].label, "Not yet")
        XCTAssertTrue(release.isHittable)
        let picture = element("chatPicture")
        XCTAssertTrue(picture.waitForExistence(timeout: 10), "devd's screenshot is shown inline")
        shot("devd-release-question-buttons")
        picture.tap()
        XCTAssertTrue(element("pictureViewerClose").waitForExistence(timeout: 5), "tapping the picture opens it full screen")
        shot("devd-picture-full-screen")
        element("pictureViewerClose").tap()
        XCTAssertTrue(release.waitForExistence(timeout: 5))
    }
}

