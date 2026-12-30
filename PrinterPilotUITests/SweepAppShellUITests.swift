import XCTest

/// UX SWEEP, the app's shell: tabs, the top bar, links and notification taps, coming back to the app, Ask about, the model
/// render rule, the arrival sheet, and the whole-app checks (title once, no uninvited surfaces, iPhone half of capability
/// parity). Rows of docs/ACTIONS.md naming this class.
final class SweepAppShellUITests: SweepCase {
    static let tabs = ["Printers", "Make", "Jobs", "Chat"]

    private func start(tickers: Bool = false) {
        launch(tickers: tickers)
        tab("Printers")
        see(el("printerCard-sv08-max"), "Printers", 60)
    }

    // MARK: ios.root.tabs

    func testEachTabShowsItsScreenAndTheLastTabComesBackAfterIOSReclaimsTheApp() {
        start()
        for t in Self.tabs {
            tab(t)
            XCTAssertTrue(app.tabBars.buttons[t].isSelected, "\(t) is selected")
            for other in Self.tabs where other != t { XCTAssertTrue(app.tabBars.buttons[other].exists, "\(other) is still in the bar") }
            shot("tab-\(t)")
        }
        XCTAssertTrue(el("printerCard-sv08-max").exists == false, "Chat is not the Printers screen")
        // iOS reclaims a backgrounded app (not a force-quit): the tab used last comes back.
        tab("Jobs")
        XCUIDevice.shared.press(.home)
        Thread.sleep(forTimeInterval: 3)
        app.terminate()
        app.launchArguments = ["--uitesting", "--seed-live-hub"]
        app.launchEnvironment = ["PP_SEED_HUB_ADDRESS": Workshop.hubAddress, "PP_SEED_HUB_TOKEN": Workshop.hubToken]
        app.launch()
        see(app.tabBars.firstMatch, "relaunched", 60)
        XCTAssertTrue(eventually(10, "Jobs came back") { self.app.tabBars.buttons["Jobs"].isSelected })
        shot("restored")
        covers("ios.root.tabs")
    }

    // MARK: ios.root.topbar

    func testTheLogoIsNotAButtonTheBellOpensAlertsAndTheGearOpensSettings() {
        start()
        for t in Self.tabs {
            tab(t)
            let logo = el("topbar.logo")
            see(logo, "the PrinterPilot mark on \(t)")
            XCTAssertNotEqual(logo.elementType, .button, "the mark is not a button")
            XCTAssertNotNil(hittable("alertsButton", 5), "the bell on \(t)")
            XCTAssertNotNil(hittable("settingsButton", 5), "the gear on \(t)")
        }
        tab("Printers")
        let bell = hit("alertsButton")
        let before = "\(bell.label) \(String(describing: bell.value))"
        NSLog("PPSWEEP bell before: %@", before)
        XCTAssertTrue(before.range(of: #"\d"#, options: .regularExpression) != nil, "the bell shows an unread count: \(before)")
        bell.tap()
        see(text("Alerts"), "the bell opens Alerts")
        shot("alerts")
        tap(hit("Close"), "Close")
        let after = "\(hit("alertsButton").label) \(String(describing: hit("alertsButton").value))"
        XCTAssertNotEqual(before, after, "the badge drops once the alerts have been seen")
        tap(hit("settingsButton"), "the gear")
        see(app.staticTexts["Settings"], "the gear opens Settings", 15)
        shot("settings")
        closeSheet()
        covers("ios.root.topbar")
    }

    // MARK: ios.root.openprinter

    func testAPrinterLinkOpensThatPrinterOnThePrintersTab() {
        // From a notification tap (the app comes back to the foreground: PP_TEST_NOTIFICATION_ON_RETURN), while on Jobs.
        launch(env: ["PP_TEST_NOTIFICATION_ACTION": "DEFAULT:snapmaker-u1", "PP_TEST_NOTIFICATION_ON_RETURN": "1"])
        tab("Jobs")
        XCUIDevice.shared.press(.home)
        Thread.sleep(forTimeInterval: 2)
        app.activate()
        if !el("printerPageBack").waitForExistence(timeout: 30) {
            shot("MISSING"); dump("MISSING")
            return XCTFail("the notification opened the U1's page (seam: \(seamEvents))")
        }
        XCTAssertTrue(app.tabBars.buttons["Printers"].isSelected, "on the Printers tab")
        XCTAssertTrue(text("Snapmaker U1").exists)
        shot("from-notification")
        back()
        // From a Live Activity / link: printerpilot://printer?id=
        tab("Chat")
        app.open(URL(string: "printerpilot://printer?id=voron-bench")!)
        see(el("printerPageBack"), "the printer link opened the Voron's page", 20)
        XCTAssertTrue(text("Voron 2.4 (bench)").exists)
        shot("from-link")
        covers("ios.root.openprinter")
    }

    // MARK: ios.root.link, ios.arrival.sheet, ios.arrival.add

    func testASupportedLinkLandsOnItsSheetAndAnUnsupportedOneIsIgnored() {
        start()
        app.open(URL(string: "printerpilot://nothing-here")!)
        see(app.alerts["Link ignored"], "an unsupported link says Link ignored", 15)
        shot("ignored")
        app.alerts["Link ignored"].buttons["OK"].tap()
        XCTAssertTrue(gone(app.alerts["Link ignored"]), "OK dismisses it")
        app.open(URL(string: "printerpilot://import?url=https%3A%2F%2Fwww.printables.com%2Fmodel%2F123456-dragon")!)
        see(el("arrivalSheet"), "a model link opens the arrival sheet", 20)
        shot("arrival-link")
        tap(el("arrivalNotNowButton"), "Not now")
        XCTAssertTrue(gone(el("arrivalSheet")), "Not now closes it")
        tab("Make")
        see(el("makeWaiting"), "and leaves it waiting in Make, not dropped", 15)
        covers("ios.root.link")
    }

    func testAFileArrivingNamesItselfAddPutsItInTheLibraryAndDoneCloses() {
        launch(["--seed-inbox-3mf"])
        let sheet = el("arrivalSheet")
        see(sheet, "the arrival sheet", 60)
        see(el("arrivalName"), "it names the file")
        XCTAssertTrue(el("arrivalKnown").exists, "what is and is not known")
        XCTAssertTrue(el("arrivalAddButton").exists && el("arrivalNotNowButton").exists, "Add and Not now")
        shot("arrival")
        covers("ios.arrival.sheet")
        tap(el("arrivalAddButton"), "Add to Library")
        see(el("arrivalAddedLine"), "it says it was added", 60)
        XCTAssertEqual(el("arrivalAddedLine").label, "Added to your Library.")
        shot("added")
        // The hub's library has it.
        let lib = Workshop.hub("GET", "/v1/library").1
        XCTAssertTrue("\(lib ?? "")".contains("Owl nightlight"), "the hub's Library holds the file")
        // Optimise for this printer: the offer opens Prepare on it, or Leave it alone finishes.
        if el("adaptSentence").waitForExistence(timeout: 30) {
            shot("adapt-offer")
            covers("ios.arrival.adapt-offer")
            tap(el("adaptLeaveButton"), "Leave it alone")
        } else if el("arrivalDoneButton").exists {
            tap(el("arrivalDoneButton"), "Done")
        }
        XCTAssertTrue(gone(sheet, 10), "the sheet closes")
        covers("ios.arrival.add")
    }

    // MARK: ios.root.foreground

    func testComingBackToTheAppShowsTheNewStateWithoutAPull() {
        start()
        let card = el("homePrinting-sv08-max")
        scrollTo(card)
        XCUIDevice.shared.press(.home)
        Thread.sleep(forTimeInterval: 2)
        let code = Workshop.command("sv08-max", "pause", expect: "printing")
        eventually(30, "paused behind the app's back") { Workshop.printState("sv08-max") == "paused" }
        app.activate()
        // The paused SV08 Max moves from its printing card to a paused needs-you card with Resume, with no pull.
        see(app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'actionCard-sv08-max|paused'")).firstMatch,
            "the SV08 Max shows as paused within a moment", 15)
        XCTAssertFalse(card.exists && card.descendants(matching: .any).matching(identifier: "barPause").firstMatch.exists,
                       "it no longer offers Pause as if printing")
        shot("foreground")
        covers("ios.root.foreground")
    }

    // MARK: ios.root.askabout

    func testAskAboutOpensChatOnAThreadNamingTheThing() {
        start()
        tap(el("printerCard-voron-bench"), "the Voron")
        jump("more")
        tap(find(el("askAboutPrinter"), "Ask about this printer"), "Ask")
        XCTAssertTrue(eventually(10, "Chat opened") { self.app.tabBars.buttons["Chat"].isSelected })
        let composer = el("composerField")
        see(composer, "the chat composer")
        XCTAssertTrue(eventually(10, "the new conversation already names the printer") {
            ((composer.value as? String) ?? "").contains("Voron 2.4 (bench)") || self.text("Voron 2.4 (bench)").exists })
        dismissKeyboardTip()
        shot("ask")
        covers("ios.root.askabout")
    }

    // MARK: ios.root.printrender

    func testEveryModelPictureIsTheRenderAndThisPrintClosesBackToTheSameTab() {
        start()
        Thread.sleep(forTimeInterval: 8)
        var seen = 0
        for t in ["Printers", "Jobs", "Make"] {
            tab(t)
            Thread.sleep(forTimeInterval: 6)
            for p in app.descendants(matching: .any).matching(identifier: "filePicture").allElementsBoundByIndex.prefix(10) where p.exists {
                // A tile reads "Picture of the model" (or loading / no picture), or carries its button's words ("Model being
                // printed…"). Never a camera: camera tiles are `cardCamera-` and say "Live".
                let l = p.label.lowercased()
                XCTAssertFalse(l.contains("camera") || l.hasPrefix("live"), "\(t): a camera frame as a model picture: \(p.label)")
                XCTAssertTrue(l.contains("model") || l.contains("picture") || l.contains("print"), "\(t): not a model picture: \(p.label)")
                seen += 1
            }
        }
        XCTAssertGreaterThan(seen, 3, "pictures were checked")
        // The render on a printing card opens "This print" over Printers and closes back to Printers.
        tab("Printers")
        let render = el("cardRender-sv08-max")
        scrollTo(render)
        tap(render, "the render")
        see(el("printRenderPicture"), "This print", 20)
        tap(el("printRenderDone"), "Done")
        XCTAssertTrue(app.tabBars.buttons["Printers"].isSelected, "closed back to the same tab")
        covers("ios.root.printrender")
    }

    // MARK: user.jobs.title-once-ticker

    func testEachScreenTitleAppearsOnceAndTheSubtitleFinishesItsPhrase() {
        // The ticker itself is under test, so it runs as a person sees it (the harness stills it by default).
        start(tickers: true)
        for t in Self.tabs {
            tab(t)
            Thread.sleep(forTimeInterval: 2)
            let titles = app.staticTexts.matching(NSPredicate(format: "label == %@", t)).allElementsBoundByIndex.filter { $0.frame.height > 1 && self.app.windows.firstMatch.frame.contains($0.frame) }
            XCTAssertLessThanOrEqual(titles.count, 1, "\(t): the title appears once (\(titles.count))")
            shot("title-\(t)")
        }
        tab("Printers")
        let sub = app.staticTexts.matching(NSPredicate(format: "label MATCHES %@", #".*\d+ (printing|printers?|need|idle).*"#)).firstMatch
        see(sub, "the Printers subtitle")
        XCTAssertFalse(sub.label.hasSuffix("…") || sub.label.hasSuffix("..."), "the subtitle finishes its phrase: \(sub.label)")
        covers("user.jobs.title-once-ticker")
    }

    // MARK: user.ui.no-uninvited-surfaces

    /// Every control id the inventory (docs/actions/ios-controls.md) names: exact ids, and `prefix-<x>` patterns as prefixes.
    static func inventory(file: String = #filePath) -> (exact: Set<String>, prefixes: [String]) {
        let doc = URL(fileURLWithPath: file).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("docs/actions/ios-controls.md")
        let text = (try? String(contentsOf: doc, encoding: .utf8)) ?? ""
        let re = try! NSRegularExpression(pattern: "`([^`]+)`")
        var exact = Set<String>(), prefixes: [String] = []
        // Line by line: one stray backtick must not shift every pair after it for the rest of the file.
        for line in text.split(separator: "\n").map(String.init) {
            for m in re.matches(in: line, range: NSRange(line.startIndex..., in: line)) {
                guard let r = Range(m.range(at: 1), in: line) else { continue }
                let tok = String(line[r])
                if let lt = tok.firstIndex(of: "<") { prefixes.append(String(tok[..<lt])) } else { exact.insert(tok) }
            }
        }
        return (exact, prefixes.filter { !$0.isEmpty })
    }

    func testEveryVisibleControlOnTheFourTabsIsInTheInventory() {
        let inv = Self.inventory()
        XCTAssertGreaterThan(inv.exact.count, 100, "the inventory was read")
        start()
        var unlisted: [String: Set<String>] = [:]
        for t in Self.tabs {
            tab(t)
            Thread.sleep(forTimeInterval: 4)
            for pass in 0..<3 {
                for kind in [XCUIElement.ElementType.button, .switch, .slider, .textField] {
                    let screen = app.windows.firstMatch.frame
                    // A SNAPSHOT of each: a live list can lose a row between counting and looking, which failed the whole test.
                    for live in app.descendants(matching: kind).allElementsBoundByIndex {
                        guard let e = try? live.snapshot(), e.frame.width > 1, e.frame.height > 1, screen.intersects(e.frame) else { continue }
                        let id = e.identifier
                        guard !id.isEmpty, !inv.exact.contains(id), !inv.prefixes.contains(where: { id.hasPrefix($0) }) else { continue }
                        unlisted[t, default: []].insert(id)
                    }
                }
                if pass < 2 { app.swipeUp(velocity: .slow) }
            }
            shot("inventory-\(t)")
        }
        XCTAssertTrue(unlisted.isEmpty, "controls on screen that docs/actions/ios-controls.md does not list (uninvited): \(unlisted)")
        covers("user.ui.no-uninvited-surfaces")
    }
}
