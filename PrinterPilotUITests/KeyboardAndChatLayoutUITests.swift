import XCTest

/// From his phone, then a screen recording (message text under the tab chips; a giant empty composer; the view jumping).
///
/// Against the made-up workshop (tools/run_sweep.sh), whose chat assistant is the deterministic stand-in: "ask owlka" hands the
/// request to Owlka and makes a job card. Every check reads the screen as XCUITest sees it.
final class KeyboardAndChatLayoutUITests: SweepCase {
    private var keyboard: XCUIElement { app.keyboards.firstMatch }

    private func keyboardGone(_ why: String) {
        XCTAssertTrue(keyboard.waitForNonExistence(timeout: 5), why)
    }

    // MARK: Make: a tap off the search box puts the keyboard away

    /// The user's first screenshot: Make's search focused, a tap on the empty space did nothing.
    /// MUTATION: delete `.dismissesKeyboardOnTapOutside()` in RootView -> the keyboard stays, red.
    func testOnMakeATapOffTheSearchPutsTheKeyboardAwayAndACardStillOpens() {
        launch()
        tab("Make")
        let search = see(el("makeSearch"), "Make's search box", 60)
        search.tap()
        XCTAssertTrue(keyboard.waitForExistence(timeout: 5), "no software keyboard (is the simulator's hardware keyboard on?)")
        shot("1-keyboard-up")
        // A tap on plain space: just under the filter chips, above "YOUR MODELS", nothing there to press.
        let chip = see(el("makeFilter-all"), "the All chip")
        app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: app.frame.midX, dy: chip.frame.maxY + 12)).tap()
        keyboardGone("a tap on Make's empty space left the keyboard up")
        shot("2-tap-off-empty-space")

        // With the keyboard up again, a tap on a model's card puts it away AND opens the card (the tap is not swallowed).
        search.tap()
        XCTAssertTrue(keyboard.waitForExistence(timeout: 5))
        let tile = see(el("makeModel-Corkscrew_tree.3mf"), "the tree's tile")
        if tile.isHittable { tile.tap() } else { XCTFail("the tile is under the keyboard"); return }
        see(el("modelPageTitle"), "the tap on the card opened its page, keyboard or not", 30)
        keyboardGone("the keyboard stayed up over the model page")
        shot("3-card-opened")
    }

    // MARK: Chat

    /// Chat, with its conversation open (not "Opening your conversation...").
    /// On the FIRST launch against a freshly started workshop the app sometimes never asks the hub for its conversations
    /// and sits at "Opening your conversation..." (seen in 3 of 4 runs, only ever on a run's first test; the hub log shows
    /// no chat request at all from that launch). That is the launch racing the workshop, not what these tests measure, so
    /// one relaunch is allowed before it counts as a failure.
    private func openChat() {
        for attempt in 0..<2 {
            launch()
            tab("Chat")
            see(el("chatTabStrip"), "the chat tab strip", 30)
            see(el("composerField"), "the composer", 30)
            if el("chatTranscript").waitForExistence(timeout: 45) { return }
            shot("not-open-\(attempt)")
        }
        XCTFail("no conversation opened after two launches")
    }

    private func focusComposer() -> XCUIElement {
        let f = see(el("composerField"), "the composer")
        _ = keyboard.waitForExistence(timeout: 2)
        if !(keyboard.exists && ((f.value(forKey: "hasKeyboardFocus") as? Bool) ?? false)) {
            f.tap()
            _ = keyboard.waitForExistence(timeout: 5)
        }
        Thread.sleep(forTimeInterval: 0.6)
        return f
    }

    private func send(_ text: String) {
        let f = focusComposer()
        f.typeText(text)
        for _ in 0..<2 where (f.value as? String) != text {
            let had = (f.value as? String) ?? ""
            f.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: had.count + 2))
            f.typeText(text)
        }
        tap(el("composerSend"), "Send")
        see(app.descendants(matching: .any).matching(NSPredicate(format: "label == %@ OR value == %@", text, text)).firstMatch,
            "the message shows in the transcript", 10)
    }

    /// The composer is ONE line until there is more to say, and grows with the words (recording: "a giant empty box" with the
    /// paperclip and Send floating beside its middle). XCUITest reports the field's TEXT frame, not its box, so the box is read from
    /// what surrounds it: the conversation ends just above the composer row, and with a one-line box Send sits right under that edge;
    /// with the old 148 pt box Send sat about 60 pt down, centred on the box.
    /// MUTATION: put back the fixed `minHeight: 148, maxHeight: 148` frame on the field -> Send is 60 pt down, red.
    func testTheComposerIsOneLineAndGrowsWithTheWords() {
        openChat()
        let send = see(el("composerSend"), "Send")
        let paneEnd = el("chatTranscript").frame.maxY
        XCTAssertLessThan(send.frame.minY - paneEnd, 30,
                          "Send is \(send.frame.minY - paneEnd) pt below the conversation: the empty box is not one line")
        shot("1-one-line")
        let field = focusComposer()
        let before = el("chatTranscript").frame.maxY
        field.typeText("one\ntwo\nthree\nfour")
        XCTAssertLessThan(el("chatTranscript").frame.maxY, before - 40, "four lines did not make the box grow")
        shot("2-grown")
    }

    /// A tap on a message (its text is a selectable text view, which takes the touch for itself) puts the keyboard away;
    /// a tap on Send does not.
    /// MUTATION: delete `.dismissesKeyboardOnTapOutside()` in RootView -> the tap on the message text leaves it up, red.
    func testATapOnAMessagePutsTheKeyboardAway() {
        openChat()
        send("what is printing right now?")
        let you = app.descendants(matching: .any).matching(identifier: "chatMsgYou").allElementsBoundByIndex.last
        _ = focusComposer()
        XCTAssertTrue(keyboard.exists)
        guard let you, you.exists else { return XCTFail("no message on screen") }
        you.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.7)).tap()
        keyboardGone("a tap on a message left the keyboard up")
        shot("tap-on-message")
    }

    /// The user's 15:51 screenshot: the hand-off card stayed at the bottom and his newer messages went above it. Now the card stays
    /// where it was handed over and later messages come BELOW it. And nothing of the conversation is drawn under the tab chips (his
    /// recording).
    /// MUTATION: draw the job cards after every row again (Transcript.swift) -> his later message is above the card, red.
    func testAHandOffCardStaysInPlaceAndLaterMessagesComeBelowIt() {
        openChat()
        send("please ask owlka to fix the downloads")
        // A hand-off that settles (done, failed, not picked up) folds to one line, `chatJobCardCollapsed-<id>`: either is
        // the card at its place.
        let card = see(starting("chatJobCard"), "the hand-off card", 60)
        send("are the files in the library now?")
        Thread.sleep(forTimeInterval: 4)        // the stand-in's answer
        let you = app.descendants(matching: .any).matching(identifier: "chatMsgYou").allElementsBoundByIndex
        guard let later = you.last(where: { $0.label.contains("library now") || ($0.value as? String ?? "").contains("library now") })
                ?? you.last else { return XCTFail("his later message is not on screen") }
        // Put the keyboard away (a tap off it) so the whole conversation is in view, then measure.
        el("chatTabStrip").coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 1.0)).withOffset(CGVector(dx: 0, dy: 40)).tap()
        _ = keyboard.waitForNonExistence(timeout: 5)
        Thread.sleep(forTimeInterval: 1)
        shot("card-then-later-message")
        dump("card-then-later-message")
        XCTAssertGreaterThan(later.frame.minY, card.frame.minY,
                             "his later message (y \(later.frame.minY)) is drawn ABOVE the hand-off card (y \(card.frame.minY))")
        // Nothing of the conversation under the tab row.
        let strip = el("chatTabStrip").frame
        let transcript = el("chatTranscript").frame
        XCTAssertGreaterThanOrEqual(transcript.minY, strip.maxY - 1,
                                    "the conversation (top \(transcript.minY)) runs up under the tab row (bottom \(strip.maxY))")
    }
}
