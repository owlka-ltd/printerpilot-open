import XCTest

/// UX SWEEP, Settings (docs/ACTIONS.md ios.settings.* and user.auth.*): real taps on the workshop's hub. Where a control
/// changes something on the hub, the hub's own API is read back (`Hub`), not just the screen.
final class SweepSettingsUITests: SweepCase {

    private func openApp() {
        launch()
        tab("Printers")
        see(el("printerCard-sv08-max"), "the workshop's printers loaded", 60)
    }

    // MARK: ios.settings.account

    func testAccountSignedInSignOutConfirmsAndDeleteNeedsTheWord() {
        openApp()
        openSettings()
        see(el("accountSignedIn"), "connected to the workshop's hub, the account card reads signed in")
        XCTAssertFalse(el("accountSignedOut").exists)
        shot("account-signed-in")

        // Sign out asks first; Stay signed in changes nothing.
        tap(el("signOutButton"), "Sign out")
        see(text("Sign out?"), "Sign out asks first")
        shot("sign-out-confirm")
        // iOS 26 draws this confirm as a popover whose cancel ("Stay signed in") is a tap outside it.
        if button("Stay signed in").exists { button("Stay signed in").tap() }
        else { app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.12)).tap() }
        XCTAssertTrue(gone(text("Sign out?"), 5), "the confirm closes")
        XCTAssertTrue(el("accountSignedIn").waitForExistence(timeout: 5), "still signed in after Stay signed in")

        // Delete: the red button is dead until DELETE is typed; Keep my account leaves it.
        tap(el("deleteAccountButton"), "Delete my account")
        let confirm = see(el("confirmDeleteButton"), "the delete sheet opened")
        XCTAssertFalse(confirm.isEnabled, "Delete is disabled until the word is typed")
        shot("delete-sheet")
        let field = el("deleteConfirmField")
        field.tap(); field.typeText("DELET")
        XCTAssertFalse(confirm.isEnabled, "a partial word does not arm it")
        tap(el("cancelDeleteButton"), "Keep my account")
        XCTAssertTrue(gone(confirm), "Keep my account closes the sheet")
        see(el("accountSignedIn"), "still signed in after Keep my account")

        // Delete for real: typed word, confirm, the hub answers, the app says what happened and is signed out.
        tap(el("deleteAccountButton"), "Delete my account again")
        let f2 = see(el("deleteConfirmField"), "the delete field")
        f2.tap(); f2.typeText("DELETE")
        XCTAssertTrue(el("confirmDeleteButton").isEnabled, "typing DELETE arms the button")
        shot("delete-armed")
        tap(el("confirmDeleteButton"), "Delete my account (armed)")
        see(app.alerts["Done"], "the delete finishes and says what was deleted", 30)
        shot("delete-done")
        app.alerts["Done"].buttons["OK"].tap()
        see(el("accountSignedOut"), "after deleting, the account card reads not signed in", 15)
        shot("signed-out")
        covers("ios.settings.account")
    }

    func testSignOutForgetsTheHub() {
        openApp()
        openSettings()
        tap(el("signOutButton"), "Sign out")
        tap(app.sheets.buttons["Sign out"].firstMatch, "Sign out in the confirm")
        see(el("accountSignedOut"), "signed out", 15)
        see(el("signInButton"), "signed out offers Sign in")
        shot("signed-out-card")
        tap(el("signInButton"), "Sign in")
        // The address fields are folded away under Advanced on the connect screen.
        tap(el("advancedToggle"), "Sign in opens the connect screen (its Advanced row)")
        see(el("hubAddressField"), "Advanced offers the address field", 10)
        shot("sign-in-opens-connect")
    }

    // MARK: ios.settings.connection

    func testConnectionTestSaveAndDisconnect() {
        openApp()
        openSettings()
        tap(el("advancedConnectButton"), "Advanced")
        see(el("advancedToggle"), "the connection screen opened")
        if !el("hubAddressField").exists { tap(el("advancedToggle"), "expand Advanced") }
        let addr = see(el("hubAddressField"), "the address field")
        XCTAssertEqual(addr.value as? String, Workshop.hubAddress, "the field holds the hub's address")
        shot("connection")

        // Test against a dead address: says so in words.
        replaceText(addr, Self.deadHub)
        tap(button("Test connection"), "Test connection")
        let failed = app.staticTexts.matching(NSPredicate(format: "label CONTAINS[c] 'reach' OR label CONTAINS[c] 'connect' OR label CONTAINS[c] 'could not'")).firstMatch
        XCTAssertTrue(failed.waitForExistence(timeout: 30), "a dead address is reported as not reachable")
        XCTAssertFalse(text("Connected. Hub version").exists, "a dead address never reads Connected")
        shot("test-unreachable")

        // Test against the real hub: reachable, with its version.
        replaceText(el("hubAddressField"), Workshop.hubAddress)
        tap(button("Test connection"), "Test connection again")
        see(text("Connected. Hub version"), "the workshop's hub is reported reachable", 30)
        shot("test-ok")

        // Save keeps it: the sheet closes and the app is still on the hub.
        tap(el("saveHubButton"), "Save")
        XCTAssertTrue(gone(el("saveHubButton"), 10), "Save closes the connection screen")
        see(el("accountSignedIn"), "still connected after Save")

        // Disconnect returns the app to not connected.
        tap(el("advancedConnectButton"), "Advanced again")
        let disconnect = see(button("Disconnect from hub"), "Disconnect is offered while connected")
        scrollTo(disconnect)
        disconnect.tap()
        Thread.sleep(forTimeInterval: 1)
        if app.buttons["Close settings"].exists { app.buttons["Close settings"].firstMatch.tap() }
        if app.buttons["Close settings"].exists { app.buttons["Close settings"].firstMatch.tap() }
        tab("Printers")
        let notConnected = app.descendants(matching: .any).matching(NSPredicate(format:
            "identifier IN {'pairSetUpButton', 'signInWithAppleButton', 'pairLookAgain', 'pairShowAdvanced'}")).firstMatch
        see(notConnected, "after Disconnect the Printers tab offers the ways to connect", 20)
        XCTAssertFalse(el("printerCard-sv08-max").exists, "no printer cards once disconnected")
        shot("disconnected")
        covers("ios.settings.connection")
    }

    // MARK: ios.settings.ai + user.auth.no-api-key-prompt

    func testAIHelpersStateSaveTestDefaultRemoveAndNoKeyAsked() {
        openApp()
        openSettings()
        tap(el("openAIHelpers"), "AI helpers")
        let row = see(el("aiHelper-workshop"), "the workshop's AI helper is listed", 30)
        shot("ai-helpers")
        XCTAssertFalse(says("API key"), "no AI helper asks for an API key")
        XCTAssertEqual(app.secureTextFields.count, 0, "no secret field on AI helpers")

        // Claude: switch it on with a model (no key), test it, make it the one in use, remove it.
        let claudeRow = see(el("aiHelper-claude"), "Claude is offered", 10)
        tap(claudeRow, "the Claude row")
        let model = see(el("aiModelField"), "Claude asks only which model")
        XCTAssertEqual(app.secureTextFields.count, 0, "Claude asks for no key")
        replaceText(model, "claude-sonnet-made-up")
        tap(el("aiSave"), "Switch Claude on")
        eventually(20, "the hub saved Claude with that model") {
            ((Hub.dict("/v1/llm/providers")["providers"] as? [[String: Any]]) ?? [])
                .contains { $0["id"] as? String == "claude" && $0["model"] as? String == "claude-sonnet-made-up" }
        }
        see(el("aiStatus"), "the helper shows its state")
        shot("claude-on")
        tap(el("aiTest"), "Test it")
        see(el("aiNotice"), "Test reports the result", 30)
        shot("claude-tested")
        if el("aiMakeDefault").waitForExistence(timeout: 5) {
            tap(el("aiMakeDefault"), "Use Claude for PrinterPilot")
            eventually(20, "the hub's default is now Claude") { Hub.dict("/v1/llm/providers")["default"] as? String == "claude" }
        } else {
            XCTAssertEqual(Hub.dict("/v1/llm/providers")["default"] as? String, "claude", "switching Claude on made it the default")
        }
        shot("claude-default")
        tap(el("aiRemove"), "Remove Claude")
        see(text("Remove it"), "Remove asks first")
        tap(button("Remove it"), "Remove it")
        eventually(20, "the hub no longer has Claude") {
            !(((Hub.dict("/v1/llm/providers")["providers"] as? [[String: Any]]) ?? []).contains { $0["id"] as? String == "claude" })
        }
        shot("claude-removed")
        back()
        see(row, "back on the AI helpers list")

        // A failed read offers Try again.
        launchWithHubDown()
        openSettings()
        tap(el("openAIHelpers"), "AI helpers with the hub down")
        see(el("aiFailed"), "with the hub down the screen says it could not reach it", 40)
        XCTAssertTrue(button("Try again").exists, "and offers Try again")
        shot("ai-failed")
        button("Try again").tap()
        see(el("aiFailed"), "Try again asks again (still down)", 40)
        covers("ios.settings.ai", "user.auth.no-api-key-prompt")
    }

    // MARK: ios.settings.claude

    func testClaudeSignInWalksCancelAndUse() {
        openApp()
        openSettings()
        tap(el("openAIHelpers"), "AI helpers")
        let card = see(el("claudeSignInCard"), "the Claude sign-in card", 30)
        scrollTo(card)
        shot("claude-card")
        let signIn = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'claudeSignIn-'")).firstMatch
        tap(signIn, "Sign in")
        see(el("claudeOpenPage"), "the sign-in starts and offers the page", 30)
        shot("claude-started")
        tap(el("claudeCancel"), "Cancel")
        XCTAssertTrue(gone(el("claudeCodeField"), 10), "Cancel leaves the sign-in")
        tap(signIn, "Sign in again")
        let code = see(el("claudeCodeField"), "the code field", 30)
        code.tap(); code.typeText("MADEUP-CODE-1234#state")
        tap(el("claudeFinish"), "Finish")
        see(el("claudeResult"), "the sign-in finishes and says so", 70)
        shot("claude-finished")
        let use = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'claudeUse-'")).firstMatch
        see(use, "the new sign-in can be picked for the app", 15)
        let chosen = String(use.identifier.dropFirst("claudeUse-".count))
        XCTAssertNotEqual(Hub.dict("/v1/llm/claude/accounts")["in_use"] as? String, chosen, "not in use before Use")
        use.tap()
        eventually(20, "the hub now uses that Claude sign-in") {
            Hub.dict("/v1/llm/claude/accounts")["in_use"] as? String == chosen
        }
        shot("claude-used")
        covers("ios.settings.claude")
    }

    // MARK: ios.settings.memory

    func testMemoryListsDeleteOneAndForgetAllAsks() {
        let facts = (Hub.get("/v1/chat/memory") as? [String: Any])?["notes"] as? [[String: Any]]
            ?? (Hub.get("/v1/chat/memory") as? [[String: Any]]) ?? []
        XCTAssertGreaterThanOrEqual(facts.count, 2, "the workshop remembers some facts")
        openApp()
        openSettings()
        tap(el("openAssistantMemory"), "What the assistant remembers")
        let rows = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'assistantMemoryRow-'"))
        see(rows.firstMatch, "the remembered facts are listed", 20)
        XCTAssertEqual(rows.count, facts.count, "every fact the hub keeps is listed, one row each")
        shot("memory")
        let firstId = String(rows.firstMatch.identifier.dropFirst("assistantMemoryRow-".count))
        tap(el("assistantMemoryDelete-\(firstId)"), "delete one fact")
        // One tap deletes: every other row also has a "Delete", so there is nothing more to press. Compare whole ids, as a
        // search of the reply's text for "3" also finds the 3 in a timestamp.
        eventually(15, "the hub forgot that fact") {
            let m = Hub.get("/v1/chat/memory")
            guard let notes = (m as? [String: Any])?["notes"] as? [[String: Any]] ?? (m as? [[String: Any]]) else { return false }
            return !notes.contains { "\($0["id"] ?? "")" == firstId }
        }
        XCTAssertTrue(gone(el("assistantMemoryRow-\(firstId)")), "the row went")
        shot("memory-one-deleted")
        pullToRefresh()
        see(rows.firstMatch, "pull to refresh lists the rest")
        tap(el("assistantMemoryForgetAll"), "Forget all")
        see(text("Forget everything?"), "Forget all asks first")
        shot("forget-all-confirm")
        let cancel = app.buttons.matching(NSPredicate(format: "label ==[c] 'Cancel' OR label ==[c] 'Keep them'")).firstMatch
        if cancel.exists { cancel.tap(); XCTAssertTrue(rows.firstMatch.exists, "cancelling keeps them") ; tap(el("assistantMemoryForgetAll"), "Forget all again") }
        // The question's own button, not the page's of the same name: on an iPhone the question is drawn over the page.
        let yes = app.buttons.matching(NSPredicate(format: "label BEGINSWITH[c] 'Forget' AND identifier != 'assistantMemoryForgetAll'")).firstMatch
        tapWhereItIs(yes, "Forget everything, in the question")
        eventually(15, "the hub forgot everything") {
            let m = Hub.get("/v1/chat/memory")
            return ((m as? [String: Any])?["notes"] as? [Any])?.isEmpty ?? ((m as? [Any])?.isEmpty ?? false)
        }
        see(el("assistantMemoryEmpty"), "the screen says nothing is remembered")
        shot("memory-empty")
        covers("ios.settings.memory")
    }

    // MARK: ios.settings.notifications

    func testNotificationTogglesSaveOnTheHubAndAFailedSyncOffersRetry() {
        openApp()
        openSettings()
        tap(el("openNotifications"), "Notifications")
        let toggles = app.switches.matching(NSPredicate(format: "identifier BEGINSWITH 'notify-'"))
        see(toggles.firstMatch, "the alert switches are listed")
        shot("notifications")
        let t = toggles.firstMatch
        let key = String(t.identifier.dropFirst("notify-".count))
        let was = (t.value as? String) == "1"
        t.switches.firstMatch.exists ? t.switches.firstMatch.tap() : t.tap()
        allowSystemAlert()
        eventually(5, "the switch shows its new state") { ((t.value as? String) == "1") != was }
        eventually(20, "the hub has the new choice for \(key)") { "\(Hub.get("/v1/notification-prefs") ?? "")".contains(key) }
        shot("notification-toggled")

        // The camera check, per printer, is saved on the hub too.
        let ai = app.switches.matching(NSPredicate(format: "identifier BEGINSWITH 'aiCheck-'")).firstMatch
        scrollTo(ai)
        see(ai, "the camera check switches")
        let pid = String(ai.identifier.dropFirst("aiCheck-".count))
        let before = "\(Hub.get("/v1/notification-prefs") ?? "")"
        ai.switches.firstMatch.exists ? ai.switches.firstMatch.tap() : ai.tap()
        eventually(20, "the hub saved the camera check for \(pid)") { "\(Hub.get("/v1/notification-prefs") ?? "")" != before }
        XCTAssertTrue(text("the hub watches the camera").exists, "the camera check explains itself")
        shot("ai-check")

        // With the hub down, a change that cannot reach it says so and offers to send again.
        launchWithHubDown()
        openSettings()
        tap(el("openNotifications"), "Notifications, hub down")
        let t2 = see(app.switches.matching(NSPredicate(format: "identifier BEGINSWITH 'notify-'")).firstMatch, "switches")
        t2.switches.firstMatch.exists ? t2.switches.firstMatch.tap() : t2.tap()
        allowSystemAlert()
        see(el("notifySyncRetry"), "a change the hub never heard about offers Send again", 40)
        shot("sync-failed")
        el("notifySyncRetry").tap()
        see(el("notifySyncRetry"), "retrying while still down keeps the offer", 40)
        back()
        covers("ios.settings.notifications")
    }

    // MARK: ios.settings.appearance

    func testAppearanceAndTextSizeChangeAtOnceAndAreKept() {
        openApp()
        openSettings()
        tap(el("appearanceMenu"), "Light or dark")
        tap(app.buttons.matching(NSPredicate(format: "identifier == %@ OR label ==[c] %@", "appearance-dark", "Dark")).firstMatch, "Dark")
        see(text("Dark"), "the menu now reads Dark")
        shot("dark")
        tap(el("textSizeMenu"), "Text size")
        tap(app.buttons.matching(NSPredicate(format: "identifier == %@ OR label ==[c] %@", "textSize-larger", "Larger")).firstMatch, "Larger")
        see(text("Larger"), "the menu now reads Larger")
        shot("larger")
        // Kept: relaunch WITHOUT resetting the app's state.
        app.terminate()
        app.launchArguments = ["--uitesting", "--seed-live-hub", "--reduce-motion"]
        app.launchEnvironment = Workshop.appEnvironment(fenceLog: fenceLog)
        app.launch()
        see(app.tabBars.firstMatch, "relaunched", 60)
        openSettings()
        XCTAssertTrue(el("appearanceMenu").label.contains("Dark") || text("Dark").exists, "Dark is kept after relaunch")
        XCTAssertTrue(el("textSizeMenu").label.contains("Larger") || text("Larger").exists, "Larger is kept after relaunch")
        shot("kept-after-relaunch")
        tap(el("appearanceMenu"), "Light or dark"); tap(app.buttons.matching(NSPredicate(format: "identifier == %@ OR label ==[c] %@", "appearance-system", "Match my phone")).firstMatch, "Match my phone")
        tap(el("textSizeMenu"), "Text size"); tap(app.buttons.matching(NSPredicate(format: "identifier == %@ OR label ==[c] %@", "textSize-standard", "Same as my phone")).firstMatch, "Same as my phone")
        covers("ios.settings.appearance")
    }

    // MARK: ios.settings.about

    func testAboutShowsTheVersionAndTheLinksOpen() {
        openApp()
        openSettings()
        let v = el("settingsVersion")
        scrollTo(v)
        XCTAssertTrue(v.label.range(of: #"\d+\.\d+"#, options: .regularExpression) != nil, "the version is shown: \(v.label)")
        shot("about")
        let safari = XCUIApplication(bundleIdentifier: "com.apple.mobilesafari")
        for id in ["privacyLink", "termsLink"] where el(id).exists {      // shown only when the build sets them
            tap(el(id), id)
            XCTAssertTrue(safari.wait(for: .runningForeground, timeout: 15), "\(id) opens the page in Safari")
            shot("opened-\(id)")
            safari.terminate()
            app.activate()
            see(el(id), "back in Settings", 15)
        }
        covers("ios.settings.about")
        let contact = el("contactLink")
        guard contact.exists else { return }
        XCTAssertTrue(allText(contact).contains("@"), "Contact us shows the address: \(allText(contact))")
        tap(contact, "Contact us")
        // A mail app takes it (the app goes to the background), or, with none on this phone (the simulator has no Mail),
        // the app says so and offers the address: never a dead tap.
        let noMail = app.alerts["No mail app on this phone"]
        let handled = app.wait(for: .runningBackground, timeout: 6) || noMail.waitForExistence(timeout: 6)
        XCTAssertTrue(handled, "Contact us opens mail or says there is no mail app")
        shot("contact")
        if noMail.exists {
            noMail.buttons["Copy the address"].tap()
            XCTAssertTrue(gone(noMail), "the note closes")
        } else { app.activate() }
    }

    // MARK: ios.settings.mac

    func testForgetMacConfirmsAndThePairCodeShowsConfirmOrReject() {
        // A hand-made token cannot hand the Mac back (the hub refuses, and the app says so in words): shown first.
        openApp()
        openSettings()
        tap(el("advancedConnectButton"), "Advanced")
        tap(el("forgetMacButton"), "Forget this Mac (hand-made token)")
        tap(el("forgetMacConfirm"), "Forget")
        see(el("forgetMacMessage"), "the hub's refusal is shown in words", 30)
        shot("forget-refused")

        // The phone signed in as the hub's OWNER (an account-made token): Forget asks, then forgets.
        let ownerToken = (try? String(contentsOfFile: Workshop.dir + "/hub_token_account", encoding: .utf8))?
            .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        XCTAssertFalse(ownerToken.isEmpty, "the workshop wrote an owner token")
        launch(env: ["PP_SEED_HUB_TOKEN": ownerToken, "PP_TEST_RELAY_URL": Workshop.relayURL])
        openSettings()
        tap(el("advancedConnectButton"), "Advanced")
        // Show a code for another phone: the hub's 12 characters.
        tap(el("showPairCode"), "Show a code")
        let shown = see(el("pairCodeShown"), "the hub gives a code", 30)
        let code = shown.label.filter { $0.isLetter || $0.isNumber }
        XCTAssertEqual(code.count, 12, "a 12-character code: \(shown.label)")
        shot("code-shown")
        let forget = see(el("forgetMacButton"), "Forget this Mac is offered")
        scrollTo(forget)
        shot("connection-mac")
        forget.tap()
        see(el("forgetMacConfirm"), "Forget asks first")
        shot("forget-confirm")
        // iOS 26 draws this confirm as a popover: its Cancel is a tap outside it.
        let cancel = app.buttons.matching(NSPredicate(format: "label ==[c] 'Cancel'")).firstMatch
        if cancel.exists { cancel.tap() } else { app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.12)).tap() }
        XCTAssertTrue(gone(el("forgetMacConfirm"), 5), "Cancel closes the confirm")
        XCTAssertTrue(el("forgetMacButton").waitForExistence(timeout: 5), "Cancel keeps the Mac")
        forget.tap()
        tap(el("forgetMacConfirm"), "Forget")
        let signedOut = app.descendants(matching: .any).matching(NSPredicate(format:
            "identifier IN {'signInWithAppleButton', 'pairSetUpButton', 'accountSignedOut', 'hubAddressField'}")).firstMatch
        see(signedOut, "Forget hands the Mac back and the phone is no longer connected", 30)
        eventually(10, "the hub was released: the owner token no longer opens it") {
            Hub.call("GET", "/v1/printers").0 == 200 && {
                var r = URLRequest(url: URL(string: "http://\(Workshop.hubAddress)/v1/printers")!)
                r.setValue("Bearer \(ownerToken)", forHTTPHeaderField: "Authorization")
                let s = DispatchSemaphore(value: 0); var c = 0
                URLSession.shared.dataTask(with: r) { _, resp, _ in c = (resp as? HTTPURLResponse)?.statusCode ?? 0; s.signal() }.resume()
                s.wait(); return c == 401 || c == 403
            }()
        }
        shot("forgotten")

        // Not connected now: the connection screen takes a typed code, which asks to compare before connecting.
        if !el("pairCodeField").exists { tap(el("advancedConnectButton"), "Advanced") }
        let field = see(el("pairCodeField"), "the typed-code box", 20)
        field.tap(); field.typeText(code)
        tap(el("pairCodeConnect"), "Connect")
        see(el("pairFingerprintConfirm"), "the code is found and the phone asks to compare", 40)
        shot("compare")
        tap(el("pairFingerprintReject"), "They are different")
        XCTAssertTrue(gone(el("pairFingerprintConfirm")), "Reject connects nothing")
        XCTAssertFalse(el("accountSignedIn").exists)
        let field2 = see(el("pairCodeField"), "the box again", 20)
        replaceText(field2, code)
        tap(el("pairCodeConnect"), "Connect again")
        tap(el("pairFingerprintConfirm"), "They match, connect", 40)
        if app.buttons["Close settings"].waitForExistence(timeout: 5) { app.buttons["Close settings"].firstMatch.tap() }
        tab("Printers")
        see(el("printerCard-sv08-max"), "connected by the code, the printers are back", 60)
        shot("paired-by-code")
        covers("ios.settings.mac")
    }

    // MARK: user.auth.no-tailscale-no-refresh-button

    func testNoScreenMentionsTailscaleOrShowsARefreshButtonAndPullRefreshes() {
        openApp()
        func check(_ where_: String) {
            XCTAssertFalse(says("Tailscale"), "\(where_) mentions Tailscale")
            let refresh = app.buttons.matching(NSPredicate(format: "label CONTAINS[c] 'refresh' OR identifier CONTAINS[c] 'refresh'"))
            XCTAssertEqual(refresh.count, 0, "\(where_) shows a refresh button")
            shot("check-\(where_)")
        }
        for t in ["Printers", "Make", "Jobs", "Chat"] { tab(t); Thread.sleep(forTimeInterval: 2); check(t) }
        tab("Printers")
        openSettings(); check("Settings")
        tap(el("advancedConnectButton"), "Advanced"); check("Connection")
        app.buttons["Close settings"].firstMatch.tap()
        if app.buttons["Close settings"].waitForExistence(timeout: 2) { app.buttons["Close settings"].firstMatch.tap() }

        // Pull to refresh works: rename a printer on the hub behind the app's back, pull, and the card shows it.
        tab("Printers")
        see(el("printerCard-voron-bench"), "the Voron's card")
        let (code, _, _) = Hub.call("PATCH", "/v1/printers/voron-bench", json: ["name": "Voron renamed by pull"])
        XCTAssertTrue((200..<300).contains(code), "renamed on the hub (\(code))")
        pullToRefresh()
        see(text("Voron renamed by pull"), "pulling refreshed the Printers tab", 10)
        shot("pulled")
        covers("user.auth.no-tailscale-no-refresh-button")
    }
}
