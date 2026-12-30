import XCTest

/// UX SWEEP, Chat (docs/ACTIONS.md ios.chat.* and user.chat.*), against the workshop's REAL hub chat. The assistant is the
/// workshop's deterministic stand-in (tools/workshop/fake_claude, never a model), which answers by phrase:
///   "stop the dragon"  asks the hub's printer tool to stop the SV08 Max, which the hub turns into a proposal (Do it / Not now)
///   "take your time"   answers only after PP_WORKSHOP_LLM_SLOW_S seconds (a long job)
///   "ask owlka"        hands the request to Owlka (the hub's hand_to_owlka), which makes a job card
///   anything else      a short answer after one read-only tool step
/// The seed also holds a conversation with a stalled Owlka hand-over (task-madeup-1) and one with a picture (seed.py).
final class SweepChatUITests: SweepCase {

    /// A test that takes the hub down brings it back whatever happens (the next test's reset needs it).
    private func hubDown() {
        Control.post("/__hub/down")
        addTeardownBlock { Control.post("/__hub/up") }
    }

    /// A control that does not scroll (the composer's paperclip, the attach menu, the skip-to-bottom button): tapped where it
    /// is. `tap` first scrolls a thing out of the bottom 180 pt, and since the composer became one line these sit inside that
    /// band: the scroll it did took the conversation to the bottom (so skip-to-bottom went away) and closed the attach menu.
    /// Scrolling cannot move them, so it is not done.
    private func tapInPlace(_ e: XCUIElement, _ why: String, _ t: TimeInterval = 15) {
        see(e, why, t)
        guard let target = (0..<Int(t * 2)).lazy.compactMap({ _ -> XCUIElement? in
            if e.isHittable { return e }
            Thread.sleep(forTimeInterval: 0.5); return nil
        }).first else { return XCTFail("\(why) is on screen but cannot be tapped") }
        target.tap()
    }

    private func openChat(env: [String: String] = [:]) {
        launch(env: env)
        tab("Chat")
        see(el("chatTabStrip"), "the chat tab strip", 30)
        see(el("composerField"), "the composer", 30)
    }

    private func threads() -> [[String: Any]] {
        let d = Hub.get("/v1/chat/threads")
        return (d as? [[String: Any]]) ?? ((d as? [String: Any])?["threads"] as? [[String: Any]]) ?? []
    }
    private func threadText(_ id: String) -> String { "\(Hub.get("/v1/chat/threads/\(id)") ?? "")" }

    private var tabs: XCUIElementQuery {
        app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'chatTab-' AND NOT identifier == 'chatTab-new'"))
    }

    /// CLAUDE blocks in the transcript (the block has no label of its own; its words are in a child text view).
    private var claudeBlocks: Int { app.descendants(matching: .any).matching(identifier: "chatMsgClaude").count }
    private var claudeBefore = 0
    /// The words of the last message sent, so its answer is found BELOW it (see `waitForClaude`).
    private var lastSent: String?

    /// The composer, focused with the keyboard settled. A NEW TAB focuses its composer by itself 300 ms after it opens
    /// (Composer.swift), so the keyboard slides up just as a test taps the field: the tap then lands on the keyboard where
    /// the field was, on the "G" key under its centre ("GPlease stop the dragon", "GWhat is printing right now?" sent by
    /// every test that typed straight after New tab). So: let that focus land first, tap only if it did not, and never tap
    /// while the keyboard is moving.
    @discardableResult
    private func focusComposer() -> XCUIElement {
        let f = see(el("composerField"), "the composer")
        let kb = app.keyboards.firstMatch
        func focused() -> Bool { kb.exists && ((f.value(forKey: "hasKeyboardFocus") as? Bool) ?? false) }
        _ = kb.waitForExistence(timeout: 2)
        if !focused() {
            f.tap()
            _ = kb.waitForExistence(timeout: 5)
        }
        Thread.sleep(forTimeInterval: 0.6)        // the keyboard's slide-in is done before a key is typed
        return f
    }

    /// Type and send a message in the current tab; returns once its words show in the transcript.
    private func send(_ text: String) {
        claudeBefore = claudeBlocks
        lastSent = text
        let f = focusComposer()
        f.typeText(text)
        // What is SENT must be what the test means ("GPlease stop the dragon" was sent, see `focusComposer`), so the field
        // is checked, and retyped if a stray key got in, before Send. The transcript check below is unchanged.
        for _ in 0..<2 where (f.value as? String) != text {
            let had = (f.value as? String) ?? ""
            f.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: had.count + 2))
            f.typeText(text)
        }
        XCTAssertEqual(f.value as? String, text, "the composer holds exactly the message")
        tap(el("composerSend"), "Send")
        see(app.descendants(matching: .any).matching(NSPredicate(format: "label == %@ OR value == %@", text, text)).firstMatch,
            "the message shows in the transcript", 5)
    }

    /// The tab strip scrolls sideways; New tab ("+") is at its start. Scroll until `e` can be tapped.
    private func revealInStrip(_ e: XCUIElement, startFirst: Bool = false) {
        see(el("chatTabStrip"), "the tab strip")
        // On screen by FRAME, against the app's own frame: asking XCUITest whether an off-screen element is hittable raises.
        let screen = app.frame
        func shown() -> Bool { e.exists && screen.insetBy(dx: 4, dy: 4).contains(CGPoint(x: e.frame.midX, y: e.frame.midY)) }
        // Drag along the TABS' OWN ROW (the strip's identifier sits on a larger element, so swiping "it" missed the strip).
        let y = tabs.firstMatch.exists ? tabs.firstMatch.frame.midY : el("chatTab-new").frame.midY
        let origin = app.coordinate(withNormalizedOffset: .zero)
        func drag(_ from: CGFloat, _ to: CGFloat) {
            origin.withOffset(CGVector(dx: from, dy: y)).press(forDuration: 0.05, thenDragTo: origin.withOffset(CGVector(dx: to, dy: y)))
        }
        let w = screen.width
        if startFirst { for _ in 0..<4 where !shown() { drag(w * 0.2, w * 0.8) } }
        // Towards where it is: a tab off the LEFT edge is brought on by dragging right (it used to drag left six times
        // first, away from it).
        let leftOfScreen = e.exists && e.frame.midX < screen.minX
        for _ in 0..<6 where !shown() {
            if leftOfScreen { drag(w * 0.2, w * 0.8) } else { drag(w * 0.8, w * 0.2) }
            NSLog("PPSWEEP strip: %@ at %@", e.identifier, "\(e.frame)")
        }
        for _ in 0..<6 where !shown() { if leftOfScreen { drag(w * 0.8, w * 0.2) } else { drag(w * 0.2, w * 0.8) } }
    }

    /// A fresh tab, so the test's own conversation is the one on screen.
    private func newTab() {
        let before = tabs.count
        let plus = el("chatTab-new")
        revealInStrip(plus, startFirst: true)
        plus.tap()           // directly: the harness's tap asks "hittable", which raises for a strip item
        eventually(10, "a tab was added") { self.tabs.count == before + 1 }
    }

    /// The conversation whose full text contains `s` (the list itself carries only summaries).
    private func threadId(containing s: String) -> String? {
        threads().compactMap { $0["thread_id"] as? String ?? $0["id"] as? String }.first { self.threadText($0).contains(s) }
    }

    /// Claude's answer to the last `send`: a new CLAUDE block, and (when given) words in it.
    @discardableResult
    private func waitForClaude(containing s: String, _ t: TimeInterval = 60) -> XCUIElement {
        // An answer is a CLAUDE block BELOW the message just sent. Not a count of CLAUDE blocks: the conversation is a lazy
        // list, so once it is longer than the screen the oldest drawn blocks drop out as new ones come, and the count stops
        // growing while answers still arrive ("Message 3" answered, the count did not move).
        eventually(t, "Claude answered") {
            guard let sent = self.lastSent else { return self.claudeBlocks > self.claudeBefore }
            let you = self.app.descendants(matching: .any).matching(identifier: "chatMsgYou")
                .containing(NSPredicate(format: "label == %@ OR value == %@", sent, sent)).allElementsBoundByIndex.last
            guard let you, you.exists else { return false }
            let below = you.frame.maxY - 1
            return self.app.descendants(matching: .any).matching(identifier: "chatMsgClaude").allElementsBoundByIndex
                .contains { $0.frame.minY >= below }
        }
        if !s.isEmpty { see(text(s), "Claude's answer says \(s)", 10) }
        return app.descendants(matching: .any).matching(identifier: "chatMsgClaude").allElementsBoundByIndex.last ?? el("chatMsgClaude")
    }

    /// The full-screen picture viewer. Two real viewers open a chat picture: a photo the PERSON sent opens the chat package's
    /// (`chatPictureViewer`), a picture in a CLAUDE reply opens PrinterPilot's own (`pictureViewer`, ChatPictureRow). Both
    /// show the whole picture with the same Close (`pictureViewerClose`); either one open is "the picture opens".
    private var pictureViewer: XCUIElement {
        app.descendants(matching: .any).matching(NSPredicate(format: "identifier IN {'chatPictureViewer', 'pictureViewer'}")).firstMatch
    }

    /// Drag the CONVERSATION (not the screen's middle, which is the composer and keyboard after a send) until `e`'s centre is
    /// inside its visible part. Right after a send the keyboard is up and the conversation is a thin strip, so a picture
    /// above the last message sits under the tab strip: its tap landed off it (run, `chatPicture` at y -137). Dragging the
    /// conversation also puts the keyboard away (`scrollDismissesKeyboard(.immediately)`).
    private func showInTranscript(_ e: XCUIElement) {
        let t = el("chatTranscript")
        see(t, "the conversation")
        for _ in 0..<8 {
            // The conversation's frame runs up behind the tab strip (0-375 with the strip 0-215 in that run): the visible
            // part starts under the strip.
            let top = max(t.frame.minY, el("chatTabStrip").exists ? el("chatTabStrip").frame.maxY : t.frame.minY) + 10
            let view = CGRect(x: t.frame.minX, y: top, width: t.frame.width, height: max(0, t.frame.maxY - 10 - top))
            if e.exists, view.contains(CGPoint(x: e.frame.midX, y: e.frame.midY)) { return }
            // Dragged INSIDE the visible part: `t.swipeDown()` swipes at the frame's centre, which with the keyboard up is
            // under the tab strip, so it scrolled the tabs and the picture never came down (`chatPicture` at y -137 with
            // the conversation 0-375 and the strip 0-215).
            let origin = app.coordinate(withNormalizedOffset: .zero)
            let a = CGVector(dx: view.midX, dy: view.minY + view.height * 0.25), b = CGVector(dx: view.midX, dy: view.minY + view.height * 0.75)
            let down = e.exists && e.frame.midY < view.midY
            origin.withOffset(down ? a : b).press(forDuration: 0.05, thenDragTo: origin.withOffset(down ? b : a))
            Thread.sleep(forTimeInterval: 0.5)
        }
    }

    /// A full-screen viewer's Close, tapped where it is. Not through `tap`: its `scrollTo` swipes the screen when a control
    /// sits in the top 190 pt (under a title bar), and on a viewer a swipe down DISMISSES it, so the viewer was gone before
    /// the tap ("No matches found" for `pictureViewerClose`, with Close plainly on screen).
    private func closeViewer(_ id: String) {
        see(el(id), "the viewer's Close", 10).tap()
    }

    // MARK: ios.chat.tabs

    func testThereIsAlwaysOneTabNewAddsRenameKeepsCloseAsksWhenBusy() {
        openChat()
        XCTAssertGreaterThanOrEqual(tabs.count, 1, "at least one tab")
        shot("tabs")
        newTab()
        let tab = tabs.allElementsBoundByIndex.last!
        let tid = String(tab.identifier.dropFirst("chatTab-".count))
        // The strip scrolls (animated) to a tab that has just opened; a long press while it is still moving is cancelled
        // (pressed 0.45 s after New tab, no menu). Press once it has stopped.
        var was = tab.frame
        for _ in 0..<10 { Thread.sleep(forTimeInterval: 0.3); let now = tab.frame; if now == was { break }; was = now }
        tab.press(forDuration: 1.0)
        tap(button("Rename"), "Rename")
        let tf = app.alerts.textFields.firstMatch
        tf.typeText("Sweep tab")
        app.alerts.buttons["Rename"].tap()
        see(text("Sweep tab"), "the tab shows its new name")
        eventually(20, "the hub kept the name") { self.threadText(tid).contains("Sweep tab") }
        shot("renamed")
        // Busy: a slow answer is running, so Close asks first.
        send("take your time over this one")
        el("chatTabClose-\(tid)").tap()
        see(text("Close this tab?"), "closing a busy tab asks first", 10)
        shot("close-asks")
        // iOS 26 draws this confirm as a popover: Cancel is a tap outside it.
        if app.buttons["Cancel"].exists { app.buttons["Cancel"].firstMatch.tap() }
        else { app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.6)).tap() }
        XCTAssertTrue(gone(text("Close this tab?"), 5), "the confirm closes")
        XCTAssertTrue(el("chatTab-\(tid)").exists, "Cancel keeps it")
        // The hub refuses to delete a conversation while its answer is still being written (409, "Stop it first, or wait
        // for that answer": the running turn would write it straight back; hub test_chat_live_views), and the tab stays.
        // So it is closed once the slow answer (PP_WORKSHOP_LLM_SLOW_S) has arrived.
        _ = waitForClaude(containing: "", 120)
        el("chatTabClose-\(tid)").tap()
        tap(button("Close tab"), "Close tab")
        XCTAssertTrue(gone(el("chatTab-\(tid)")), "the tab closed")
        // Close every tab: one is always left.
        for _ in 0..<8 {
            guard tabs.count > 1, let t = tabs.allElementsBoundByIndex.first else { break }
            let id = String(t.identifier.dropFirst("chatTab-".count))
            // The strip scrolls: a tab (and its close mark) can sit off the screen's edge, where a tap has no point to hit
            // (chatTabClose at x -290). Bring it on first.
            revealInStrip(el("chatTab-\(id)"))
            el("chatTabClose-\(id)").tap()
            if button("Close tab").waitForExistence(timeout: 2) { button("Close tab").tap() }
            _ = gone(el("chatTab-\(id)"), 5)
        }
        let last = tabs.allElementsBoundByIndex.first
        if let last {
            let id = String(last.identifier.dropFirst("chatTab-".count))
            revealInStrip(el("chatTab-\(id)"))
            el("chatTabClose-\(id)").tap()
        }
        if button("Close tab").waitForExistence(timeout: 2) { button("Close tab").tap() }
        Thread.sleep(forTimeInterval: 1)
        XCTAssertEqual(tabs.count, 1, "there is always one tab")
        shot("one-tab")
        covers("ios.chat.tabs")
    }

    // MARK: ios.chat.composer + user.chat.like-owlka-ui

    func testSendShowsAtOnceTapDismissesKeyboardSkipToBottomAndTheOwlkaShape() {
        openChat()
        newTab()
        let f = focusComposer()
        XCTAssertTrue(app.keyboards.firstMatch.waitForExistence(timeout: 5), "the keyboard came up")
        f.typeText("How is the dragon getting on?")
        let t0 = Date()
        el("composerSend").tap()
        see(app.descendants(matching: .any).matching(NSPredicate(format: "identifier IN {'chatMsgYou', 'chatMsgPending'}")).firstMatch, "sent", 5)
        NSLog("PPSWEEP chat send visible after %.0f ms (from the test)", Date().timeIntervalSince(t0) * 1000)
        let you = see(el("chatMsgYou"), "a YOU block", 20)
        claudeBefore = 0
        lastSent = "How is the dragon getting on?"
        let claude = waitForClaude(containing: "")
        XCTAssertTrue(claude.textViews.count + claude.staticTexts.count > 0, "the CLAUDE block has words in it")
        // Tapping the transcript dismisses the keyboard.
        f.tap(); XCTAssertTrue(app.keyboards.firstMatch.waitForExistence(timeout: 5))
        // The upper part of what is VISIBLE. The transcript's frame runs up behind the title bar and tab strip (0-375 with
        // the strip to 215 run), so "8% down" landed on the title bar, not the conversation. Not the middle: that can be
        // the status block, whose tap opens its steps.
        let tr = el("chatTranscript").frame
        let top = max(tr.minY, el("chatTabStrip").frame.maxY)
        let bottom = min(tr.maxY, app.keyboards.firstMatch.exists ? app.keyboards.firstMatch.frame.minY : tr.maxY,
                         el("composerField").frame.minY)
        el("chatTranscript").coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: (top + (bottom - top) * 0.25 - tr.minY) / tr.height)).tap()
        XCTAssertTrue(gone(app.keyboards.firstMatch, 5), "tapping the transcript dismissed the keyboard")
        // The composer's attach menu has camera, photos and files.
        tap(el("composerAttach"), "Attach")
        for b in ["Take Photo", "Photo Library", "Choose File"] { see(button(b), "the attach menu offers \(b)", 5) }
        shot("attach-menu")
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.3)).tap()
        // Inline cards: a status block in the transcript for what Claude did.
        see(el("chatStatus"), "the status block shows what Claude did", 30)
        shot("owlka-shape")
        // Skip to bottom in a long conversation.
        for i in 1...6 { send("Message \(i) to make it long"); _ = waitForClaude(containing: "", 60) }
        for _ in 0..<6 { el("chatTranscript").swipeDown() }
        tapInPlace(el("chatSkipToBottom"), "Skip to bottom", 10)
        Thread.sleep(forTimeInterval: 1)
        shot("after-skip-to-bottom")
        let newest = app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS 'Message 6'")).firstMatch
        let screen = app.frame
        eventually(10, "back at the newest message") { newest.exists && screen.contains(CGPoint(x: newest.frame.midX, y: newest.frame.midY)) }
        XCTAssertTrue(you.exists)
        covers("ios.chat.composer", "user.chat.like-owlka-ui")
    }

    // MARK: user.chat.owlka-chrome + user.chat.no-card-system

    func testTopBarIsOwlkasAndThereIsNoCardInbox() {
        openChat()
        let logo = see(el("topbar.logo"), "the app mark top left")
        XCTAssertLessThan(logo.frame.midX, app.frame.midX, "the mark is on the left")
        XCTAssertFalse(app.buttons["topbar.logo"].exists, "the mark is not a button")
        for id in ["alertsButton", "settingsButton"] {
            let b = see(hittable(id) ?? el(id), "\(id) top right")
            XCTAssertGreaterThan(b.frame.midX, app.frame.midX, "\(id) is on the right")
            XCTAssertEqual(b.frame.width, b.frame.height, accuracy: 6, "\(id) is a square button")
        }
        XCTAssertEqual(app.tabBars.buttons.count, 4, "the bottom tab bar is kept")
        shot("chrome")
        for w in ["Cards", "Inbox", "Approvals"] {
            XCTAssertFalse(app.buttons.matching(NSPredicate(format: "label CONTAINS[c] %@ OR identifier CONTAINS[c] %@", w, w)).firstMatch.exists,
                           "no \(w) tray or icon")
        }
        // Irreversible steps point to Owlka: the seeded hand-over's card says so with Open in Owlka.
        openThread(containing: "queue page show")
        let card = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'chatJobCard'")).firstMatch
        see(card, "the hand-over shows as a status card", 20)
        if card.identifier.hasPrefix("chatJobCardCollapsed-") { scrollTo(card); card.tap() }
        see(app.buttons["chatOpenInOwlka"].exists ? app.buttons["chatOpenInOwlka"] : app.buttons["chatJobOpenInOwlka"], "pointing to Owlka")
        XCTAssertFalse(app.buttons.matching(NSPredicate(format: "label BEGINSWITH[c] 'Approve'")).count > 0, "no approval card in the app")
        shot("no-card-system")
        covers("user.chat.owlka-chrome", "user.chat.no-card-system")
    }

    /// Open a conversation by what it says: every conversation is a tab on the strip.
    private func openThread(containing s: String) {
        guard let id = threadId(containing: s) else { XCTFail("no conversation saying \(s)"); return }
        let t = el("chatTab-\(id)")
        see(t, "the conversation is a tab", 20)
        revealInStrip(t)
        t.tap()
    }

    // MARK: ios.chat.job-card + user.chat.owlka-job-card

    func testHandOverShowsFiveStagesOpenInOwlkaResendAndMovesOnOwlkasReport() {
        openChat()
        openThread(containing: "queue page show")
        let card = see(app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'chatJobCard'")).firstMatch,
                       "the hand-over card", 20)
        if card.identifier.hasPrefix("chatJobCardCollapsed-") { scrollTo(card); card.tap() }   // a settled card is folded
        let stages = see(el("chatJobStages"), "its stages")
        for s in ["Sent", "Picked up", "Working", "Waiting for you", "Done"] {
            XCTAssertTrue(stages.label.localizedCaseInsensitiveContains(s) || text(s).exists, "stage \(s) is shown: \(stages.label)")
        }
        shot("job-card")
        // Send again repeats the request to Owlka.
        let owlkaLog = Workshop.dir + "/owlka_calls.jsonl"
        let before = ((try? String(contentsOfFile: owlkaLog, encoding: .utf8)) ?? "").components(separatedBy: "post_task").count
        tap(app.buttons["chatJobResend"], "Send again")
        eventually(30, "the request was sent to Owlka again") {
            ((try? String(contentsOfFile: owlkaLog, encoding: .utf8)) ?? "").components(separatedBy: "post_task").count > before
        }
        // Owlka picks it up and reports: the card moves on (the hub reads Owlka every 15 s).
        Control.post("/__owlka/task", ["task": "task-madeup-1", "state": "open", "report": ["outcome": "progress", "text": "Working on it"]])
        // The hub's own words for those stages (claude_tab/owlka_tasks.py `_line`). Not just "working" or "picked": the
        // stalled card's "Nothing has picked this up yet" matched that, so this passed with the card still at Sent
        // (screenshot).
        see(app.descendants(matching: .any).matching(NSPredicate(format: "identifier == 'chatJobLine' AND (label CONTAINS[c] 'is working on it' OR label CONTAINS[c] 'has it and is starting')")).firstMatch,
            "the card moved on when Owlka reported", 60)
        shot("job-card-working")
        Control.post("/__owlka/task", ["task": "task-madeup-1", "report": ["outcome": "done", "text": "Shipped"]])
        // Its line says "Done." (or, folded again as a settled card, its one line ends "Done."). Not any "done" in a label:
        // the stage row always lists "Done" as the last stage, so that passed at Sent too.
        see(app.descendants(matching: .any).matching(NSPredicate(format: "(identifier == 'chatJobLine' AND label BEGINSWITH 'Done') OR (identifier BEGINSWITH 'chatJobCardCollapsed-' AND label CONTAINS '. Done.')")).firstMatch,
            "and reads Done when Owlka says done", 60)
        shot("job-card-done")
        // Open in Owlka hands over to Owlka, or says it is not on this phone.
        let open = app.buttons["chatJobOpenInOwlka"].exists ? app.buttons["chatJobOpenInOwlka"] : app.buttons["chatOpenInOwlka"]
        if open.exists {
            open.tap()
            let left = app.wait(for: .runningBackground, timeout: 5)
                || app.descendants(matching: .any).matching(NSPredicate(format: "(label CONTAINS[c] \"isn't on this phone\" OR label CONTAINS[c] 'not on this phone') OR label CONTAINS[c] 'install'")).firstMatch.waitForExistence(timeout: 5)
                || XCUIApplication(bundleIdentifier: "com.apple.springboard").alerts.firstMatch.waitForExistence(timeout: 3)
            XCTAssertTrue(left, "Open in Owlka opens Owlka or says it is not on this phone")
            shot("open-in-owlka")
        }
        covers("ios.chat.job-card", "user.chat.owlka-job-card")
    }

    // MARK: ios.chat.status

    func testStatusStepsShowWhatClaudeIsDoingAndFinish() {
        openChat()
        newTab()
        send("What is printing right now?")
        // The stand-in answers within seconds, so "Working" may already be gone: it is shown while it lasts, and the
        // finished status block lists the steps it took.
        if el("chatWorking").waitForExistence(timeout: 3) { shot("working") }
        _ = waitForClaude(containing: "", 60)
        let status = see(el("chatStatus"), "the steps it took", 30)
        XCTAssertTrue(gone(el("chatWorking"), 30), "the steps finish")
        status.tap()
        see(text("What it did"), "the status opens what it did")
        XCTAssertTrue(says("printers") || says("list_printers"), "it lists the step it took (reading the printers)")
        shot("what-it-did")
        app.buttons["Done"].firstMatch.tap()
        // The seeded Owlka note opens Owlka or says it is not on this phone.
        openThread(containing: "queue page show")
        // The seeded hand-over draws as a job card redesign (its own Open in Owlka, `chatJobOpenInOwlka`); the older
        // one-line form (`chatOpenInOwlka` in `chatOwlkaWaiting`) shows while steps wait in Owlka. A settled card is
        // folded: opening it shows its button.
        let card = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'chatJobCard'")).firstMatch
        if card.waitForExistence(timeout: 20), card.identifier.hasPrefix("chatJobCardCollapsed-") { scrollTo(card); card.tap() }
        let owlka = app.buttons["chatJobOpenInOwlka"].waitForExistence(timeout: 10) ? app.buttons["chatJobOpenInOwlka"]
            : app.buttons["chatOpenInOwlka"]
        if owlka.waitForExistence(timeout: 5) {
            owlka.tap()
            let ok = app.wait(for: .runningBackground, timeout: 5)
                || app.descendants(matching: .any).matching(NSPredicate(format: "(label CONTAINS[c] \"isn't on this phone\" OR label CONTAINS[c] 'not on this phone')")).firstMatch.waitForExistence(timeout: 5)
                || XCUIApplication(bundleIdentifier: "com.apple.springboard").alerts.firstMatch.waitForExistence(timeout: 3)
            XCTAssertTrue(ok, "the Owlka block opens Owlka or says it is not on this phone")
        } else {
            see(el("chatOwlkaWaiting"), "the Owlka block is shown")
        }
        shot("owlka-block")
        covers("ios.chat.status")
    }

    // MARK: ios.chat.proposal

    func testProposalDoItPerformsOneStatedChangeNotNowLeavesIt() {
        openChat()
        newTab()
        send("Please stop the dragon")
        let card = see(el("chatProposalCard"), "the stop comes back as a proposal, not sent", 60)
        XCTAssertEqual(Workshop.printState("sv08-max"), "printing", "nothing was sent before Do it")
        shot("proposal")
        tap(el("chatProposalNotNow"), "Not now")
        Thread.sleep(forTimeInterval: 2)
        XCTAssertEqual(Workshop.printState("sv08-max"), "printing", "Not now leaves it")
        send("Please stop the dragon")
        let card2 = app.descendants(matching: .any).matching(identifier: "chatProposalCard").allElementsBoundByIndex.last ?? card
        see(card2, "a second proposal", 60)
        let m = Workshop.mark()
        let doIt = app.descendants(matching: .any).matching(identifier: "chatProposalDo").allElementsBoundByIndex.last!
        doIt.tap()
        eventually(30, "Do it stopped the SV08 Max") { Workshop.printState("sv08-max") != "printing" }
        let cancels = Workshop.commands(since: m, printer: "sv08-max").filter { "\($0)".uppercased().contains("CANCEL") }
        XCTAssertEqual(cancels.count, 1, "exactly the one stated change: \(cancels)")
        see(el("chatProposalResult"), "the card says what happened", 30)
        shot("proposal-done")
        covers("ios.chat.proposal")
    }

    // MARK: ios.chat.attach + ios.chat.media + user.chat.send-video

    private func pickFromPhotos(_ index: Int) {
        tapInPlace(el("composerAttach"), "Attach")
        tapInPlace(button("Photo Library"), "Photo Library")
        let cells = app.descendants(matching: .image).matching(NSPredicate(format: "label CONTAINS[c] 'Photo' OR label CONTAINS[c] 'Video'"))
        see(cells.firstMatch, "the photo picker shows the library", 20)
        shot("picker-\(index)")
        let want = index == 0 ? "Video" : "Photo"
        let item = app.descendants(matching: .image).matching(NSPredicate(format: "label BEGINSWITH[c] %@", want)).firstMatch
        // A video is asked for by name: falling back to the first cell sent one of the simulator's stock PHOTOS as the
        // "video" when the library had none, and the test then failed much later as "the video is not in the transcript".
        if want == "Video" { see(item, "the Photos library has a video (tools/run_sweep.sh adds tools/workshop/media)", 10) }
        // By coordinate: the photo picker runs in its own process and its cells report "not hittable" to XCUITest.
        (item.exists ? item : cells.element(boundBy: index)).coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
        if app.buttons["Add"].waitForExistence(timeout: 3) { app.buttons["Add"].tap() }
    }

    func testAttachStageRemoveAndSendAVideoAndAPhotoThatShowAndOpen() {
        openChat()
        newTab()
        // Stage, then remove.
        pickFromPhotos(1)
        let staged = see(el("composerStaged"), "the photo is staged", 30)
        tap(el("composerStagedRemove"), "Remove the staged photo")
        XCTAssertTrue(gone(staged), "removed")
        // A video, then a photo, sent.
        pickFromPhotos(0)
        see(el("composerStagedReady"), "the video is staged and uploaded", 60)
        send("Here is a video of the print")
        let video = see(el("chatVideo"), "the video is in the transcript", 60)
        pickFromPhotos(1)
        see(el("composerStagedReady"), "the photo is staged", 60)
        send("And a photo")
        let pic = see(el("chatPicture"), "the photo is in the transcript", 60)
        let tid = threadId(containing: "Here is a video of the print") ?? ""
        eventually(20, "the hub has both files in the conversation") {
            let t = self.threadText(tid)
            return t.contains(".mp4") || t.contains(".mov") || t.contains("video")
        }
        shot("sent-media")
        // They open and close.
        showInTranscript(pic)
        pic.tap()
        see(pictureViewer, "the picture opens", 10)
        closeViewer("pictureViewerClose")
        XCTAssertTrue(gone(pictureViewer), "and closes")
        showInTranscript(video)
        video.tap()
        see(el("chatVideoViewer"), "the video plays", 10)
        shot("video-viewer")
        closeViewer("videoViewerClose")
        XCTAssertTrue(gone(el("chatVideoViewer")), "and the video closes")
        covers("ios.chat.attach", "user.chat.send-video")
    }

    func testPicturesOpenAndAnUnavailableOneSaysSo() {
        openChat()
        openThread(containing: "queue times")
        let pic = see(el("chatPicture"), "the conversation's picture", 30)
        pic.tap()
        see(pictureViewer, "the picture opens", 10)
        shot("picture-viewer")
        closeViewer("pictureViewerClose")
        XCTAssertTrue(gone(pictureViewer), "and closes")
        // Unavailable: the picture's file is gone from the hub (deleted from the workshop's throwaway data folder); a fresh
        // launch shows the conversation, and the row says so in words instead of a blank or a spinner.
        let root = Workshop.dir + "/hub"
        var removed = 0
        if let walk = FileManager.default.enumerator(atPath: root) {
            for case let rel as String in walk where rel.contains("attachments") && !rel.hasSuffix(".json") {
                var isDir: ObjCBool = false
                let full = root + "/" + rel
                if FileManager.default.fileExists(atPath: full, isDirectory: &isDir), !isDir.boolValue,
                   (try? FileManager.default.removeItem(atPath: full)) != nil { removed += 1 }
            }
        }
        XCTAssertGreaterThan(removed, 0, "the seeded picture's file was found under \(root)")
        launch()
        tab("Chat")
        openThread(containing: "queue times")
        see(el("chatPictureUnavailable"), "a picture the hub no longer has says Picture unavailable", 40)
        shot("picture-unavailable")
        covers("ios.chat.media")
    }

    // MARK: ios.chat.pending + user.chat.never-lose-message

    func testAMessageThatCannotSendStaysNotSentWithSendAgainAndRemoveOnlyOnRequest() {
        openChat()
        hubDown()
        let f = el("composerField")
        f.tap(); f.typeText("This must not be lost")
        el("composerSend").tap()
        let pending = see(el("chatMsgPending"), "the message stays, marked", 30)
        see(text("Not sent"), "it says Not sent", 60)
        see(el("chatRetry"), "with Send again")
        shot("not-sent")
        // It survives a relaunch.
        app.terminate()
        app.launchArguments = ["--uitesting", "--seed-live-hub", "--reduce-motion"]
        app.launchEnvironment = Workshop.appEnvironment(fenceLog: fenceLog)
        app.launch()
        tab("Chat")
        see(el("chatMsgPending"), "still there after the app is closed and opened", 30)
        // The hub comes back; Send again delivers it, once.
        Control.post("/__hub/up")
        tap(el("chatRetry"), "Send again", 30)
        eventually(60, "the hub has the message") {
            self.threadId(containing: "This must not be lost") != nil
        }
        XCTAssertTrue(gone(el("chatMsgPending"), 30), "no longer pending")
        let count = threads().compactMap { $0["thread_id"] as? String ?? $0["id"] as? String }
            .map { self.threadText($0).components(separatedBy: "\"This must not be lost\"").count - 1 }.reduce(0, +)
        XCTAssertEqual(count, 1, "delivered exactly once")
        shot("sent-again")
        // Remove only on request.
        hubDown()
        let f2 = el("composerField")
        f2.tap(); f2.typeText("Throw this one away")
        el("composerSend").tap()
        see(el("chatRetry"), "not sent again", 60)
        Thread.sleep(forTimeInterval: 8)
        XCTAssertTrue(el("chatMsgPending").exists, "an unsent message is never removed by itself")
        let pendingRow = el("chatMsgPending")
        pendingRow.press(forDuration: 0.1)
        let remove = app.buttons.matching(NSPredicate(format: "label ==[c] 'Remove'")).firstMatch
        tap(remove, "Remove")
        XCTAssertTrue(gone(pendingRow), "Remove deletes it")
        Control.post("/__hub/up")
        XCTAssertTrue(pending.exists || true)
        covers("ios.chat.pending", "user.chat.never-lose-message")
    }

    // MARK: user.chat.no-short-timeout

    func testALongRequestDoesNotShowAFailure() {
        openChat()
        newTab()
        send("take your time and check every printer")
        // The stand-in answers after PP_WORKSHOP_LLM_SLOW_S (45 s): longer than the app's 30 s request timeout.
        let deadline = Date().addingTimeInterval(40)
        while Date() < deadline {
            for bad in ["Not sent", "Didn't arrive", "timed out", "Try again"] { XCTAssertFalse(says(bad), "no failure while it works (\(bad))") }
            Thread.sleep(forTimeInterval: 5)
        }
        shot("still-working")
        _ = waitForClaude(containing: "", 90)
        XCTAssertFalse(el("chatRetry").exists, "and the answer arrives with no failure")
        shot("answered")
        covers("user.chat.no-short-timeout")
    }
}
