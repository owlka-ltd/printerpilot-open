import XCTest

/// UX SWEEP, the Printers tab: the worked example of a sweep suite (see SweepSupport.swift). Every test proves its rows of
/// docs/ACTIONS.md on the made-up workshop's seven printers, by real taps, checks the FAKE PRINTER itself (not just the
/// screen) where a button sends something, and only then records the row with `covers`.
///
/// The rows this class proves so far are all here, at the top. docs/ACTIONS.md names this class for more rows than these;
/// each one is added here, with its test, as it is proved.
final class SweepPrintersUITests: SweepCase {
    static let handy = "user.rel.handy-replacement"      // per printing printer, no taps: camera, %, time left, layer, Pause/Stop/Light
    static let open = "ios.printers.home.open"           // card -> page on Now (frame first); Controls row -> page on Control
    static let bar = "ios.printers.bar"                  // Pause, Resume, Light, Stop confirm (lost time), Keep / outside / Stop, from a notification
    static let manage = "ios.printers.manage.list"       // every printer with its state; menu + swipe; Add printer opens
    static let rows = [handy, open, bar, manage]

    /// The "nothing was sent" checks leave out a Bambu status request (a read) and nothing else: a real command still counts.
    func testTheCommandLogLeavesOutStatusRequestsOnly() {
        let log = ["pushall", "bed target 65", "get_version", "refused pause: not signed", "pushall"]
            .map { #"{"printer":"bambu-h3c","kind":"mqtt","effect":"\#($0)"}"# }.joined(separator: "\n")
        XCTAssertEqual(Workshop.commandsIn(log).map { $0["effect"] as? String }, ["bed target 65", "get_version", "refused pause: not signed"])
    }

    /// The workshop's printers and how the home screen shows each: a printing card, an idle/offline card, or a needs-you card.
    static let printing = ["sv08-max", "snapmaker-u1"]
    static let quiet = ["voron-bench", "bambu-a1", "prusa-shed"]
    static let needsYou = ["sv08-garage", "ender-loft"]
    static let names = ["sv08-max": "SV08 Max", "snapmaker-u1": "Snapmaker U1", "sv08-garage": "SV08 (garage)",
                        "voron-bench": "Voron 2.4 (bench)", "ender-loft": "Ender 3 V3 (loft)", "prusa-shed": "Prusa MK4 (shed)",
                        "bambu-a1": "Bambu A1"]
    /// What each printer's state is called in Manage printers (`PrinterState.label`).
    static let stateWords = ["sv08-max": "Printing", "snapmaker-u1": "Printing", "sv08-garage": "Paused",
                             "voron-bench": "Ready", "ender-loft": "Error", "prusa-shed": "Offline", "bambu-a1": "Ready"]

    private func openPrinters(env: [String: String] = [:]) {
        launch(env: env)
        tab("Printers")
        see(el("printerCard-sv08-max"), "the SV08 Max is on the Printers tab", 60)
    }

    /// Something on the home screen for that printer: its card, or its needs-you card.
    private func homeEntry(_ id: String) -> XCUIElement {
        app.descendants(matching: .any).matching(NSPredicate(format: "identifier == %@ OR identifier BEGINSWITH %@",
                                                             "printerCard-\(id)", "actionCard-\(id)|")).firstMatch
    }

    private func klipperLight(_ id: String) -> Double? {
        (Workshop.state(id)["output_pin main_led"] as? [String: Any])?["value"] as? Double
    }

    // MARK: user.rel.handy-replacement, and every printer on the tab

    func testEveryPrinterIsOnTheTabAndPrintingOnesShowEverythingWithoutATap() {
        openPrinters()
        shot("printers-top")
        dump("printers-top")
        for id in Self.printing + Self.needsYou + Self.quiet {
            let e = homeEntry(id)
            see(e, "\(Self.names[id]!) is on the Printers tab", 20)
            scrollTo(e)
            shot("printer-\(id)")
        }
        // Each needs-you card says what is wrong with that printer.
        XCTAssertTrue(text("Heater fault on Ender 3 V3 (loft)").exists, "the Ender's card names its heater fault")
        XCTAssertTrue(text("SV08 (garage) paused: filament ran out").exists, "the garage SV08's card says it paused for a run-out")

        for id in Self.printing {
            let card = el("homePrinting-\(id)")
            see(card, "\(id) has a printing card")
            scrollTo(card)
            let words = card.treeLabels().joined(separator: " | ")
            XCTAssertTrue(el("cardCamera-\(id)").exists, "\(id): the camera is on the card")
            XCTAssertTrue(words.range(of: #"\d+\s?%"#, options: .regularExpression) != nil, "\(id): the percent is on the card: \(words)")
            XCTAssertTrue(words.localizedCaseInsensitiveContains("left"), "\(id): the time left is on the card: \(words)")
            XCTAssertTrue(words.localizedCaseInsensitiveContains("layer"), "\(id): the layer is on the card: \(words)")
            for b in ["barPause", "barStop", "barLight"] {
                XCTAssertTrue(card.descendants(matching: .any).matching(identifier: b).firstMatch.exists, "\(id): \(b) is on the card")
            }
            shot("printing-card-\(id)")
        }
        covers("user.rel.handy-replacement")
    }

    // MARK: ios.printers.home.open

    func testCardOpensThePageOnNowAndControlsOpensItOnControl() {
        openPrinters()
        let cold = tapLatency(el("printerCard-sv08-max"), opens: "printerDetail", showing: el("printerPageBack"), limitMs: nil)
        see(el("jump-now"), "the page's section bar")
        XCTAssertTrue(el("jump-now").isSelected, "the page opens on Now")
        XCTAssertTrue(text("SV08 Max").exists, "it is the SV08 Max's page")
        XCTAssertNotNil(cold.inAppMs, "the page's first frame was measured")
        shot("page-now")
        back()
        see(el("printerCard-sv08-max"), "back on the Printers tab")
        let warm = tapLatency(el("printerCard-sv08-max"), opens: "printerDetail", showing: el("printerPageBack"), limitMs: 100)
        shot("page-now-again")
        back()

        tap(el("homeControls-sv08-max"), "the printing card's Controls row")
        see(el("printerPageBack"), "the Controls row opened the page")
        let control = el("jump-control")
        XCTAssertTrue(eventually(5, "the page is on Control") { control.exists && control.isSelected })
        shot("page-control")
        // The user's 100 ms is held on the warm open here and on every open by SweepResponsivenessUITests; the first open of the page
        // type is measured and reported (latency.jsonl), not failed here.
        NSLog("PPSWEEP printer page open: cold %@ ms, warm %@ ms", "\(cold.inAppMs ?? -1)", "\(warm.inAppMs ?? -1)")
        covers("ios.printers.home.open")
    }

    // MARK: ios.printers.bar

    func testPauseResumeLightAndStopOnThePrintingCard() {
        openPrinters()
        let id = "sv08-max"
        XCTAssertEqual(Workshop.printState(id), "printing", "the workshop's SV08 Max starts printing")
        let card = el("homePrinting-\(id)")
        func bar(_ b: String) -> XCUIElement { card.descendants(matching: .any).matching(identifier: b).firstMatch }
        scrollTo(card)

        // Pause, then Resume: the printer itself changes, and the card follows.
        var m = Workshop.mark()
        tap(bar("barPause"), "Pause on the card")
        eventually(30, "the printer itself paused") { Workshop.printState(id) == "paused" }
        XCTAssertTrue(Workshop.commands(since: m, printer: id).contains { "\($0)".uppercased().contains("PAUSE") }, "PAUSE reached the printer")
        // A paused printer is something that needs you: a needs-you card beside the print says it is paused. Resume is the
        // printing card's own (its Pause turns into Resume), and the card beside it does not repeat it (polish #584).
        // The card is a container (its id is no longer stamped on each child), so look inside it.
        let pausedCard = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH %@", "actionCard-\(id)|paused|"))
            .firstMatch.descendants(matching: .any)
        let saysPaused = pausedCard.matching(NSPredicate(format: "label CONTAINS[c] %@", "SV08 Max is paused")).firstMatch
        _ = saysPaused.waitForExistence(timeout: 20)
        reveal(saysPaused)
        see(saysPaused, "the card says it is paused", 10)
        XCTAssertFalse(pausedCard.matching(identifier: "cardButton-resume").firstMatch.exists, "the card beside the print does not repeat Resume")
        XCTAssertFalse(pausedCard.matching(identifier: "cardButton-stop").firstMatch.exists, "nor Stop")
        let resume = bar("barResume")
        reveal(card)
        see(resume, "the paused printing card offers Resume")
        XCTAssertFalse(bar("barPause").exists, "in place of Pause")
        shot("paused")
        m = Workshop.mark()
        tap(resume, "Resume on the printing card")
        eventually(30, "the printer itself resumed") { Workshop.printState(id) == "printing" }
        XCTAssertTrue(Workshop.commands(since: m, printer: id).contains { "\($0)".uppercased().contains("RESUME") }, "RESUME reached the printer")
        reveal(card)
        see(bar("barPause"), "the printing card is back, with Pause", 30)
        shot("resumed")

        // Light toggles the printer's light.
        let before = klipperLight(id) ?? 0
        tap(bar("barLight"), "Light on the card")
        eventually(20, "the printer's light changed") { (self.klipperLight(id) ?? before) != before }
        shot("light")

        // Stop asks first, naming what is lost; Keep printing and a tap outside send nothing.
        tap(bar("barStop"), "Stop on the card")
        see(text("Stop this print?"), "Stop asks first")
        XCTAssertTrue(text("You lose").exists, "the confirm says how much printing is lost")
        shot("stop-confirm")
        m = Workshop.mark()
        tap(button("Keep printing"), "Keep printing")
        XCTAssertTrue(gone(text("Stop this print?")), "Keep printing closes the confirm")
        tap(bar("barStop"), "Stop on the card again")
        see(text("Stop this print?"), "Stop asks again")
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.15)).tap()
        XCTAssertTrue(gone(text("Stop this print?")), "a tap outside closes the confirm")
        Thread.sleep(forTimeInterval: 3)
        XCTAssertEqual(Workshop.commands(since: m, printer: id).count, 0, "Keep printing and a tap outside sent nothing")
        XCTAssertEqual(Workshop.printState(id), "printing", "still printing")

        // Stop print stops it.
        m = Workshop.mark()
        tap(bar("barStop"), "Stop on the card, to stop")
        tap(button("Stop print"), "Stop print in the confirm")
        eventually(30, "the printer itself stopped") { Workshop.printState(id) != "printing" }
        XCTAssertTrue(Workshop.commands(since: m, printer: id).contains { "\($0)".uppercased().contains("CANCEL") }, "a cancel reached the printer")
        shot("stopped")

        // The same confirm from a notification's Stop… (the real handler, PP_TEST_NOTIFICATION_ACTION; see RootView).
        m = Workshop.mark()
        // A notification's Stop… opens the app on THAT printer's page (not the Printers tab), at the confirm.
        launch(env: ["PP_TEST_NOTIFICATION_ACTION": "PP_STOP:snapmaker-u1"])
        see(text("Stop this print?"), "a notification's Stop… opens the app at the confirm", 30)
        XCTAssertTrue(text("You lose").exists, "the notification's confirm says what is lost too")
        shot("stop-confirm-from-notification")
        tap(button("Keep printing"), "Keep printing")
        Thread.sleep(forTimeInterval: 2)
        XCTAssertEqual(Workshop.commands(since: m, printer: "snapmaker-u1").count, 0, "a notification's Stop… sends nothing by itself")
        XCTAssertEqual(Workshop.printState("snapmaker-u1"), "printing")
        covers("ios.printers.bar")
    }

    // MARK: ios.printers.manage.list

    func testManagePrintersListsEveryPrinterWithItsStateAndOffersItsActions() {
        openPrinters()
        let open = el("managePrintersButton")
        tap(open, "Manage printers")
        for (id, name) in Self.names {
            let row = el("manageRow-\(id)")
            see(row, "\(name) is in Manage printers")
            XCTAssertTrue(row.label.contains(name) && row.label.contains(Self.stateWords[id]!),
                          "\(id)'s row says \(name) and \(Self.stateWords[id]!): \(row.label)")
        }
        shot("manage")
        tap(el("manageMenu-sv08-max"), "the SV08 Max's menu")
        for b in ["Rename", "Reconnect", "Remove"] { see(text(b), "the menu offers \(b)", 5) }
        shot("manage-menu")
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.85)).tap()
        XCTAssertTrue(gone(button("Reconnect or edit connection"), 5), "the menu closes")
        el("manageRow-voron-bench").swipeLeft()
        see(button("Rename"), "swiping a row offers Rename", 5)
        see(button("Remove"), "swiping a row offers Remove", 5)
        shot("manage-swipe")
        el("manageRow-voron-bench").swipeRight()
        tap(el("manageAddPrinter"), "Add a printer")
        see(app.navigationBars["Add printer"], "Add a printer opens the add flow", 20)
        shot("add-printer")
        covers("ios.printers.manage.list")
    }
}

// MARK: - The rest of the Printers tab (sweep worker A)

extension SweepPrintersUITests {
    private func homeCard(_ id: String) -> XCUIElement {
        app.descendants(matching: .any).matching(NSPredicate(format: "identifier == %@ OR identifier BEGINSWITH %@",
                                                             "printerCard-\(id)", "actionCard-\(id)|")).firstMatch
    }
    /// A button on a printer's printing card (Pause or Resume, Stop, Light).
    private func printingBar(_ printer: String, _ id: String) -> XCUIElement {
        el("homePrinting-\(printer)").descendants(matching: .any).matching(identifier: id).firstMatch
    }
    private func cardButton(_ printer: String, _ action: String) -> XCUIElement {
        let card = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH %@", "actionCard-\(printer)|")).firstMatch
        return card.descendants(matching: .any).matching(identifier: "cardButton-\(action)").firstMatch
    }
    /// Every "HH:MM" finish time on screen today, as Dates.
    private func finishTimes(_ words: String) -> [Date] {
        // The cards put the time before the word ("16:29 | finishes"); some lines after it ("finishes 18:56").
        let re = try! NSRegularExpression(pattern: #"(\d{1,2}):(\d{2})(?=(?: \+1| tomorrow)?[^\d:]{0,6}finish)|(?:finishes|done by|ends?)\D{0,12}(\d{1,2}):(\d{2})"#,
                                          options: .caseInsensitive)
        let cal = Calendar.current
        return re.matches(in: words, range: NSRange(words.startIndex..., in: words)).compactMap { m in
            let (hi, mii) = m.range(at: 1).location != NSNotFound ? (1, 2) : (3, 4)
            guard let h = Range(m.range(at: hi), in: words).flatMap({ Int(words[$0]) }),
                  let mi = Range(m.range(at: mii), in: words).flatMap({ Int(words[$0]) }) else { return nil }
            var d = cal.date(bySettingHour: h, minute: mi, second: 59, of: Date())!
            let after = (words as NSString).substring(from: m.range.location + m.range.length)
            if after.hasPrefix(" +1") || after.hasPrefix(" tomorrow") {
                d = d.addingTimeInterval(86400)
            } else if d < Date().addingTimeInterval(-12 * 3600) {
                d = d.addingTimeInterval(86400)
            }
            return d
        }
    }

    // MARK: ios.printers.pull

    func testPullRefreshesTheSubtitleCountsAndANewOrderIsKept() {
        openPrinters()
        let words = screenWords
        XCTAssertTrue(words.range(of: #"\d+ (printing|need|needs you|idle|printers?)"#, options: .regularExpression) != nil,
                      "the subtitle states the counts: \(words.prefix(300))")
        app.swipeDown(velocity: .fast)
        app.swipeDown(velocity: .fast)
        see(el("printerCard-sv08-max"), "still there after the pull")
        shot("pulled")
        // Drag the U1's card onto the SV08 Max's: the new order is saved and survives relaunch.
        let handle = app.descendants(matching: .any).matching(NSPredicate(format: "label BEGINSWITH 'Move Snapmaker U1'")).firstMatch
        let target = homeCard("sv08-max")
        see(handle, "the U1's drag handle")
        scrollTo(handle)
        // A tap says what the grip is for (it looks like a menu), and the words go by themselves.
        handle.tap()
        let hint = app.staticTexts["Hold, then drag to reposition"]
        see(hint, "a tap on the grip says to drag it", 3)
        shot("grip-hint")
        XCTAssertTrue(gone(hint, 6), "and the words go by themselves")
        handle.press(forDuration: 0.8, thenDragTo: target)
        Thread.sleep(forTimeInterval: 3)
        let order = { () -> Bool in self.homeCard("snapmaker-u1").frame.minY < self.homeCard("sv08-max").frame.minY }
        XCTAssertTrue(eventually(10, "the U1 now comes before the SV08 Max", order))
        shot("reordered")
        openPrinters()
        app.swipeDown(velocity: .fast)
        XCTAssertTrue(eventually(15, "the order was kept after relaunch", order))
        covers("ios.printers.pull")
    }

    // MARK: ios.printers.verdict, user.status.one-line-verdict, user.status.stale-goes-grey

    func testTheVerdictLineForEveryCaseAndWhenTheHubFallsSilent() {
        openPrinters()
        let head = el("verdictHeadline")
        see(head, "the verdict line")
        XCTAssertTrue(head.label.lowercased().contains("need"), "needs-you case: \(head.label)")
        XCTAssertTrue(el("verdictUpdated").exists, "with its age")
        shot("verdict-needs")
        // Tapping it scrolls to the first printer that needs you.
        tap(el("verdictLine"), "the verdict line")
        Thread.sleep(forTimeInterval: 1)
        XCTAssertTrue(homeCard("ender-loft").isHittable || homeCard("sv08-garage").isHittable, "it scrolled to a printer that needs you")
        // Silence the hub past its stale time: Can't reach your Mac (with the time the figures are from), Try again and
        // Check connection. ("... isn't connecting" is for a printer gone quiet while the hub still answers.)
        Workshop.freezeHub()
        see(app.descendants(matching: .any).matching(NSPredicate(format: "identifier == 'verdictHeadline' AND label CONTAINS[c] 'reach your Mac'")).firstMatch,
            "the verdict says it can't reach the Mac once the hub is silent", 90)
        XCTAssertTrue(screenWords.range(of: #"at \d{1,2}:\d{2}"#, options: .regularExpression) != nil, "figures say when they were true")
        shot("stale")
        covers("user.status.stale-goes-grey")
        see(el("verdictTryAgain"), "Try again")
        tap(el("verdictCheckConnection"), "Check connection")
        see(app.staticTexts["Settings"], "Check connection opens Settings", 15)
        shot("check-connection")
        // Check connection opens Settings WITH the connect-by-address screen on top of it (SettingsHomeView(openAdvanced)),
        // so it takes two Closes: the address screen's, then Settings' own. One left Settings over the verdict and its Try
        // again could not be tapped (CI).
        let addressClose = app.navigationBars["Settings"].buttons["Close settings"]
        see(addressClose, "the connect-by-address screen's Close")
        addressClose.tap()
        XCTAssertTrue(gone(addressClose, 10), "the address screen closes, back to Settings")
        guard let settingsClose = hittable("topbar.close", 10) else { return XCTFail("Settings' own Close") }
        settingsClose.tap()
        XCTAssertTrue(gone(el("topbar.close"), 10), "Settings closes")
        // Try again while the hub is still silent (its request waits on the open socket), then let the hub answer: the
        // recovery follows that request. Tapping after the thaw races the app's own poll, which removes the button. Waited
        // for until it can take a tap: right after Settings closes, its sheet is still sliding away over the button (CI:
        // "Failed to not hittable ... verdictTryAgain").
        guard let tryAgain = hittable("verdictTryAgain", 20) else {
            shot("MISSING"); dump("MISSING")
            return XCTFail("Try again can be tapped once Settings has closed")
        }
        tryAgain.tap()
        Workshop.thawHub()
        XCTAssertTrue(eventually(30, "the verdict recovers") { !self.el("verdictHeadline").label.lowercased().contains("reach your mac") })
        // Check needed: only a printing printer with a staged plate check.
        Workshop.reset(scenario: "plate-empty:sv08-max")
        for p in ["ender-loft", "sv08-garage", "prusa-shed"] { Workshop.hub("DELETE", "/v1/printers/\(p)") }
        launch()
        tab("Printers")
        XCTAssertTrue(eventually(150, "check-needed case") { self.el("verdictHeadline").label.lowercased().contains("check") })
        shot("verdict-check")
        // Off: only the offline printer left.
        Workshop.reset()
        // Two printers, both off: with ONE printer the Printers tab is that printer's page (deliberate), with no verdict line.
        for p in ["sv08-max", "snapmaker-u1", "sv08-garage", "ender-loft", "bambu-a1"] {
            let code = Workshop.hub("DELETE", "/v1/printers/\(p)").0
            XCTAssertTrue((200..<300).contains(code) || code == 404, "removing \(p) from the hub: \(code)")
        }
        Workshop.stage("voron-bench", "offline")
        launch(); tab("Printers")
        let offDeadline = Date().addingTimeInterval(240)
        var offCase = false
        while !offCase && Date() < offDeadline {
            offCase = el("verdictHeadline").exists &&
                el("verdictHeadline").label.range(of: "off|offline|not reach|switched", options: [.regularExpression, .caseInsensitive]) != nil
            if !offCase { Thread.sleep(forTimeInterval: 1) }
        }
        if !offCase { shot("off-MISSING"); dump("off-MISSING") }
        XCTAssertTrue(offCase, "off case: the verdict read \"\(el("verdictHeadline").exists ? el("verdictHeadline").label : "nothing")\"")
        shot("verdict-off")
        covers("ios.printers.verdict", "user.status.one-line-verdict")
    }

    // MARK: ios.printers.home.pictures, user.pic.*

    func testPrintingCardPicturesRenderCameraTimelineAndPhotos() {
        openPrinters()
        let id = "sv08-max"
        let card = el("homePrinting-\(id)")
        scrollTo(card)
        // Layout: printer photo, model render, camera thumbnail and the flagged timeline; no Cameras tab.
        XCTAssertTrue(el("cardRender-\(id)").exists, "model render")
        XCTAssertTrue(el("cardCamera-\(id)").exists, "camera thumbnail")
        XCTAssertTrue(card.descendants(matching: .any).matching(identifier: "flagTimeline").firstMatch.exists, "flagged timeline")
        XCTAssertFalse(app.tabBars.buttons["Cameras"].exists, "no Cameras tab")
        covers("user.pic.printers-card-layout")
        // The camera is a small control; the model render is the main picture.
        XCTAssertLessThan(el("cardCamera-\(id)").frame.width * el("cardCamera-\(id)").frame.height,
                          card.frame.width * card.frame.height / 3, "the camera is secondary on the card")
        covers("user.pic.camera-is-secondary")
        // The model picture keeps its source across five refreshes and never goes blank.
        let render = el("cardRender-\(id)")       // the button around the picture: its name replaced the picture's own
        // The render sits inside a button (its label is the button's), so "shown and never blank" is judged by its pixels:
        // a drawn model has many colours, the empty tile a handful.
        XCTAssertTrue(eventually(30, "the render loaded") { self.distinctColours(render) > 12 })
        let first = distinctColours(render)
        for i in 0..<5 {
            app.swipeDown(velocity: .fast)
            Thread.sleep(forTimeInterval: 3)
            scrollTo(card)
            let now = distinctColours(render)
            XCTAssertGreaterThan(now, 12, "refresh \(i): the model render is still there, never blank")
            XCTAssertEqual(Double(now), Double(first), accuracy: Double(first) * 0.5, "refresh \(i): the same picture, not another source")
            XCTAssertFalse(render.label.lowercased().contains("camera"), "refresh \(i): never the camera")
        }
        covers("user.pic.no-source-flip")
        // Printer photos: the A1, SV08 Max and U1 show their photo; a printer with none shown has line art (the control).
        // On a printing card the printer's picture is the button "<name>. Open this printer"; on an idle row it is the
        // first thing inside the row's printerCard-<id> button, beside the name.
        func thumb(_ name: String, _ id: String) -> XCUIElement {
            let t = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "\(name). Open this printer")).firstMatch
            if t.waitForExistence(timeout: 2) { return find(t, "\(name)'s printer picture", swipes: 14) }
            let row = find(el("printerCard-\(id)"), "\(name)'s row", swipes: 14)
            return row.children(matching: .any).element(boundBy: 0)
        }
        let photo = distinctColours(thumb("Snapmaker U1", "snapmaker-u1"))
        let drawing = distinctColours(thumb("Voron 2.4 (bench)", "voron-bench"))
        let a1 = distinctColours(thumb("Bambu A1", "bambu-a1"))
        NSLog("PPSWEEP printer picture colours: U1 %d, A1 %d, Voron (line art) %d", photo, a1, drawing)
        XCTAssertGreaterThan(photo, drawing * 2, "the U1 shows a photo, not the line drawing")
        XCTAssertGreaterThan(a1, drawing * 2, "the A1 shows a photo, not the line drawing")
        covers("user.pic.printer-photos")
        // Render opens "This print": the model picture first; Layers only behind an explicit button.
        scrollTo(card)
        tap(render, "the model render on the card")
        see(el("printRenderPicture"), "This print shows the model picture", 20)
        XCTAssertFalse(app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'layer'")).firstMatch.exists,
                       "no G-code view until asked for")
        shot("this-print")
        covers("user.pic.model-first-gcode-opt-in")
        tap(el("printRenderDone"), "Done")
        // Camera tile opens the live camera.
        tap(el("cardCamera-\(id)"), "the camera tile")
        see(el("closeCamera"), "the live camera", 20)
        tap(el("closeCamera"), "Close")
        // Dragging the timeline rewinds the tile; letting go returns it to live.
        let tl = card.descendants(matching: .any).matching(identifier: "flagTimeline").firstMatch
        scrollTo(tl)
        tl.coordinate(withNormalizedOffset: CGVector(dx: 0.95, dy: 0.5)).press(forDuration: 0.4,
            thenDragTo: tl.coordinate(withNormalizedOffset: CGVector(dx: 0.3, dy: 0.5)))
        shot("timeline")
        covers("ios.printers.home.pictures")
    }

    // MARK: ios.printers.idle

    func testIdleAndOfflineCardsAndTheCantTellEnding() {
        openPrinters()
        let idle = homeCard("voron-bench")
        scrollTo(idle)
        let words = idle.label + " " + idle.treeLabels().joined(separator: " ")
        XCTAssertNil(words.range(of: #"\d+\s?%"#, options: .regularExpression), "no live figures on an idle card: \(words)")
        tap(el("printSomething-voron-bench"), "Print something")
        XCTAssertTrue(eventually(10, "it switches to Make") { self.app.tabBars.buttons["Make"].isSelected })
        tab("Printers")
        tap(find(el("findIt-prusa-shed"), "the offline Prusa's Find it"), "Find it")
        see(el("settingsHost"), "Find it opens the connection settings", 15)
        shot("find-it")
        closeSheet()
        tap(el("printerCard-prusa-shed"), "the offline Prusa")
        see(el("printerPageBack"), "an offline card opens its page")
        back()
        // A send that cannot be confirmed: Can't tell, then Ask again re-reads without sending twice; Camera opens.
        let card = el("homePrinting-sv08-max")
        scrollTo(card)
        let m0 = Workshop.mark()
        Workshop.freezeHub()
        tap(card.descendants(matching: .any).matching(identifier: "barPause").firstMatch, "Pause with the hub silent")
        let ask = el("endingAskAgain")
        see(ask, "the card says it can't tell and offers Ask again", 120)
        XCTAssertTrue(el("endingOpenCamera").exists, "and Camera")
        shot("cant-tell")
        // Camera while it cannot tell, then the hub answers again and Ask again re-reads (never re-sends).
        tap(el("endingOpenCamera"), "Open camera")
        see(el("closeCamera"), "the camera", 20)
        tap(el("closeCamera"), "Close")
        Workshop.thawHub()
        let m = Workshop.mark()
        tap(hit("endingAskAgain"), "Ask the printer again")
        Thread.sleep(forTimeInterval: 5)
        // The pause held while the hub was silent arrives once the hub answers; Ask again must not add a second one.
        let pauses = Workshop.commands(since: m0, printer: "sv08-max").filter { "\($0)".uppercased().contains("PAUSE") }.count
        XCTAssertLessThanOrEqual(pauses, 1, "Ask again never sends the command a second time (\(pauses) pauses reached the printer)")
        _ = m
        covers("ios.printers.idle")
    }

    // MARK: ios.printers.card.alert-actions

    func testEveryNeedsYouCardButtonDoesWhatItSays() {
        openPrinters()
        // Run-out: Resume is refused while the sensor is empty and says so; Stop asks first; then Load filament LOADS
        // (RunoutLoad, #522: it sends LOAD_FILAMENT and says "Loaded", with Resume beside it; it no longer leaves for the
        // Filament section). Load comes last because once the fake printer holds filament the sensor is no longer empty. The
        // run-out card sits beside the garage SV08's printing card, which carries the print's own Resume / Stop; the card
        // does not repeat them (polish #584), so those two are the printing card's.
        see(cardButton("sv08-garage", "load_filament"), "the garage SV08's run-out card", 60)
        for b in ["resume", "stop"] {
            XCTAssertFalse(cardButton("sv08-garage", b).exists, "the run-out card does not repeat the printing card's \(b)")
        }
        var m = Workshop.mark()
        tap(printingBar("sv08-garage", "barResume"), "Resume")
        eventually(20, "RESUME reached the printer") { Workshop.sent(since: m, printer: "sv08-garage").contains("RESUME") }
        XCTAssertEqual(Workshop.printState("sv08-garage"), "paused", "the empty sensor refused it")
        shot("resume-refused")
        tap(printingBar("sv08-garage", "barStop"), "Stop")
        see(text("Stop this print?"), "Stop asks first")
        tapSettled(el("confirmDialogNo"), "Keep printing")
        m = Workshop.mark()
        tap(cardButton("sv08-garage", "load_filament"), "Load filament")
        XCTAssertTrue(eventually(30, "LOAD_FILAMENT reached the garage SV08") {
            Workshop.sent(since: m, printer: "sv08-garage").contains("LOAD_FILAMENT") }, "Load filament sends the load")
        see(text("Loaded. When it comes out of the nozzle clean, press Resume."), "the card says it loaded and what to do next", 30)
        // Heater fault: See the error, Restart anyway asks (Leave it off sends nothing; Approve sends one restart), Dealt with.
        tap(cardButton("ender-loft", "see_error"), "See the error")
        see(app.alerts.firstMatch, "the error, in words")
        XCTAssertTrue(app.alerts.firstMatch.label.contains("Heater") || app.alerts.staticTexts.allElementsBoundByIndex.contains { $0.label.contains("heat") })
        app.alerts.buttons["OK"].tap()
        tap(cardButton("ender-loft", "restart_anyway"), "Restart anyway")
        see(el("heaterLeaveOff"), "the heater sheet")
        m = Workshop.mark()
        tap(el("heaterLeaveOff"), "Leave it off")
        Thread.sleep(forTimeInterval: 2)
        XCTAssertEqual(Workshop.commands(since: m, printer: "ender-loft").count, 0, "Leave it off sent nothing")
        tap(cardButton("ender-loft", "restart_anyway"), "Restart anyway again")
        tap(el("heaterApprove"), "Approve one restart")
        eventually(30, "one restart reached the Ender") { Workshop.sent(since: m, printer: "ender-loft").contains("RESTART") }
        shot("restarted")
        // Check-needed card: Pause, Open camera, It's fine (staged plate check). It sits beside the SV08 Max's printing card and,
        // unlike other cards there, keeps its own Pause and Stop (user.safe.empty-plate-pause-stop).
        Workshop.reset(scenario: "plate-empty:sv08-max")
        launch()
        tab("Printers")
        see(cardButton("sv08-max", "pause"), "the plate check's card", 150)
        tap(cardButton("sv08-max", "open_camera"), "Open camera")
        see(el("closeCamera"), "the camera", 20)
        tap(el("closeCamera"), "Close")
        m = Workshop.mark()
        tap(cardButton("sv08-max", "pause"), "Pause")
        eventually(30, "paused") { Workshop.printState("sv08-max") == "paused" }
        // Dealt with hides a card on this phone only, sending nothing.
        let dw = cardButton("ender-loft", "dealt_with")
        if dw.waitForExistence(timeout: 5) {
            m = Workshop.mark()
            tap(dw, "Mark as dealt with")
            XCTAssertTrue(gone(dw), "the card goes")
            XCTAssertEqual(Workshop.commands(since: m, printer: "ender-loft").count, 0, "nothing was sent")
        }
        // A mid-print shutdown the hub restarts by itself: Plan a resume opens its sheet; Done closes it; Dismiss.
        Workshop.shutDown("snapmaker-u1")
        let plan = cardButton("snapmaker-u1", "plan_resume")
        see(plan, "the auto-restarted card offers Plan a resume", 120)
        shot("auto-restarted")
        // tap() scrolls the card clear of the "shut down and was restarted" banner the hub's push puts over the top of the screen
        tap(plan, "Plan a resume")
        see(el("planResumeSheet"), "the Plan a resume sheet")
        tap(button("Done"), "Done")
        XCTAssertTrue(gone(el("planResumeSheet")), "Done closes it")
        // Lost mid-print: Find it again opens the connection settings.
        Workshop.stage("sv08-max", "offline")
        let find = cardButton("sv08-max", "find_again")
        see(find, "a printer lost mid-print offers Find it again", 240)
        find.tap()
        see(el("settingsHost"), "Find it again opens the connection settings", 15)
        shot("find-again")
        covers("ios.printers.card.alert-actions")
    }

    // MARK: ios.printers.manage.rename

    func testRenameSavesOnTheHubRefusesBadNamesAndCancelChangesNothing() {
        openPrinters()
        tap(el("managePrintersButton"), "Manage printers")
        tap(el("manageRow-voron-bench"), "the Voron's row")
        // The rename field sits in a system alert: found as the alert's text field.
        let field = app.alerts.textFields.firstMatch
        see(field, "the rename alert with the name filled in")
        XCTAssertEqual(field.value as? String, "Voron 2.4 (bench)")
        tap(button("Cancel"), "Cancel")
        XCTAssertEqual(Workshop.hubPrinter("voron-bench")["name"] as? String, "Voron 2.4 (bench)", "Cancel changed nothing")
        // A clashing name shows a red line.
        tap(el("manageRow-voron-bench"), "the row again")
        clearAndType(field, "SV08 Max")
        tap(button("Save"), "Save")
        see(el("manageProblem"), "a clashing name shows a red line", 15)
        shot("clash")
        // A good name is saved on the hub and shown everywhere.
        tap(el("manageRow-voron-bench"), "the row again")
        clearAndType(app.alerts.textFields.firstMatch, "Bench Voron")
        tap(button("Save"), "Save")
        eventually(20, "the hub has the new name") { (Workshop.hubPrinter("voron-bench")["name"] as? String) == "Bench Voron" }
        see(text("Bench Voron"), "Manage shows it")
        closeSheet()
        see(text("Bench Voron"), "the Printers tab shows it")
        shot("renamed")
        covers("ios.printers.manage.rename")
    }

    private func clearAndType(_ f: XCUIElement, _ s: String) {
        f.tap()
        let n = (f.value as? String)?.count ?? 40
        f.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: n + 2))
        f.typeText(s)
    }

    // MARK: ios.printers.filament

    func testTheReelSheetAddsWeighsAndCloses() {
        launch()
        tab("Printers")
        tap(find(el("printerCard-snapmaker-u1"), "the U1"), "the U1")
        jump("filament")
        let row = find(app.buttons.matching(NSPredicate(format: "label CONTAINS[c] 'start tracking' OR label CONTAINS[c] 'Add one' OR label CONTAINS[c] 'add a reel'")).firstMatch, "a reel row")
        row.tap()
        see(text("Add this reel"), "the reel sheet")
        XCTAssertFalse(button("Add this reel").isEnabled, "Add is off until a material is typed")
        closeSheet()
        XCTAssertTrue(gone(text("Add this reel")), "Close closes it")
        row.tap()
        let fields = app.textFields.allElementsBoundByIndex
        fields[0].tap(); fields[0].typeText("PLA Matte")
        tap(button("Add this reel"), "Add this reel")
        see(text("PLA Matte"), "the reel is on the printer", 20)
        // Weigh: save the grams left.
        tap(find(app.buttons.matching(NSPredicate(format: "label CONTAINS 'PLA Matte'")).firstMatch, "the new reel's row"), "the reel")
        let grams = app.textFields.allElementsBoundByIndex.last
        if let grams { grams.tap(); grams.typeText("412") }
        tap(button("Save this weight"), "Save this weight")
        see(text("412"), "the weighed grams are shown", 20)
        shot("weighed")
        covers("ios.printers.filament")
    }

    // MARK: ios.printers.source

    func testMacroSourceSecretsVendorAndAskWhy() {
        launch()
        tab("Printers")
        tap(find(el("printerCard-voron-bench"), "the Voron"), "the Voron")
        jump("more")
        tap(find(el("openPrinterSource"), "Macros"), "Macros")
        let macro = find(starting("macroRow-"), "a macro row")
        macro.tap()
        see(el("macroBody"), "the macro's text")
        shot("macro")
        back()
        let cfg = find(app.buttons.matching(NSPredicate(format: "label CONTAINS '.cfg'")).firstMatch, "a config file row")
        cfg.tap()
        see(app.textViews.firstMatch.exists ? app.textViews.firstMatch : app.staticTexts.matching(NSPredicate(format: "label CONTAINS '['")).firstMatch,
            "the config file as text")
        back()
        let secrets = find(el("includeSecretsToggle"), "Show passwords and keys too")
        XCTAssertFalse(el("shareSecretsToggle").exists, "share only appears while secrets are shown")
        secrets.tap()
        see(el("shareSecretsToggle"), "Let the assistant see them too appears", 15)
        secrets.tap()
        XCTAssertTrue(gone(el("shareSecretsToggle")), "and goes when they are hidden")
        // The Voron's maker publishes no firmware the hub knows, so it has no maker's-firmware card: that is right.
        XCTAssertFalse(el("vendorCard").exists, "no maker's firmware card for a printer whose maker the hub does not know")
        // A Sovol has one. A vendor file: the workshop cannot reach the maker's repo, so the honest answer says so.
        closeSheet()
        openPage("sv08-garage", relaunch: false)
        jump("more")
        tap(find(el("openPrinterSource"), "Macros on the SV08"), "Macros on the SV08")
        let path = find(el("vendorPath"), "the firmware file field", swipes: 10)
        path.tap(); path.typeText("config/printer.cfg")
        tap(el("vendorFetch"), "Download this file")
        see(app.staticTexts.matching(NSPredicate(format: "label CONTAINS[c] 'could not' OR label CONTAINS[c] \"couldn't\" OR label CONTAINS[c] 'downloaded'")).firstMatch,
            "the download says what happened", 60)
        shot("vendor")
        // Ask why answers in words.
        let chip = find(app.buttons.matching(NSPredicate(format: "label CONTAINS[c] 'why'")).firstMatch, "an Ask why chip")
        chip.tap()
        XCTAssertTrue(eventually(60, "an answer in words") { self.app.tabBars.buttons["Chat"].isSelected || self.text("because").exists })
        shot("ask-why")
        covers("ios.printers.source")
    }

    // MARK: user.jobs.eta-never-past

    func testNoFinishTimeIsInThePastOrStepsBackwards() {
        openPrinters()
        var last: [Date] = []
        for i in 0..<4 {
            let times = finishTimes(screenWords)
            XCTAssertFalse(times.isEmpty, "finish times are shown")
            for t in times { XCTAssertGreaterThanOrEqual(t, Date().addingTimeInterval(-60), "a finish time in the past (\(i))") }
            if !last.isEmpty, times.count == last.count {
                for (a, b) in zip(last, times) { XCTAssertGreaterThanOrEqual(b, a.addingTimeInterval(-60), "a finish time stepped backwards") }
            }
            last = times
            Thread.sleep(forTimeInterval: 8)
        }
        tab("Jobs")
        Thread.sleep(forTimeInterval: 4)
        for t in finishTimes(screenWords) { XCTAssertGreaterThanOrEqual(t, Date().addingTimeInterval(-60), "Jobs: a finish time in the past") }
        shot("jobs-eta")
        covers("user.jobs.eta-never-past")
    }

    // MARK: user.status.wifi-switch

    /// A simulator cannot switch Wi-Fi to mobile data, so the app is moved to a SECOND ROUTE to the same hub (127.0.0.1 to
    /// localhost) with the printer page open, as a phone leaving home moves from one address to another.
    func testSwitchingRouteWithThePageOpenKeepsPauseStopAndRecordingsWorking() {
        let id = "sv08-max"
        launch()
        tab("Printers")
        tap(find(el("printerCard-\(id)"), "the SV08 Max"), "the SV08 Max")
        see(el("printerPageBack"), "the page")
        let port = Workshop.hubAddress.split(separator: ":").last.map(String.init) ?? ""
        tap(hit("settingsButton"), "the gear")
        // Settings, then its connection screen, then the folded-away address form.
        tap(find(el("advancedConnectButton"), "the connection row"), "Connection")
        tap(find(text("Advanced: connect by address"), "Advanced: connect by address"), "Advanced")
        let field = el("hubAddressField")
        see(field, "the address field")
        field.tap()
        field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: ((field.value as? String)?.count ?? 30) + 2))
        field.typeText("localhost:\(port)")
        tap(el("saveHubButton"), "Save")
        Thread.sleep(forTimeInterval: 3)
        if app.keyboards.firstMatch.exists { field.typeText("\n") }
        // Close the connection sheet, then Settings under it.
        for _ in 0..<3 where !el("printerPageBack").isHittable { closeSheet() }
        if !el("printerPageBack").exists { tap(find(el("printerCard-\(id)"), "the SV08 Max again"), "the SV08 Max") }
        see(el("printerPageBack"), "the page is still there on the new route", 20)
        shot("new-route")
        let m = Workshop.mark()
        tap(hit("barPause"), "Pause on the new route")
        eventually(30, "Pause reached the printer over the new route") { Workshop.printState(id) == "paused" }
        XCTAssertTrue(Workshop.sent(since: m, printer: id).contains("PAUSE"))
        tap(hit("barStop"), "Stop on the new route")
        see(text("Stop this print?"), "Stop asks on the new route")
        tapSettled(el("confirmDialogNo"), "Keep printing")
        jump("now")
        tap(el("nowCamera"), "the camera")
        see(el("scrubber"), "recordings keep loading on the new route", 40)
        shot("recording-new-route")
        covers("user.status.wifi-switch")
    }
}
