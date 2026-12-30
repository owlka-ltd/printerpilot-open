import XCTest

/// UX SWEEP, the bell (Alerts sheet), the needs-you cards' alert buttons and the one-screen failure alert, on the made-up
/// workshop: the Ender's heater fault, the garage SV08's run-out, the offline Prusa, and a plate-empty check staged on the
/// SV08 Max (the hub's own camera check, its verdict staged; see SweepStaging.swift).
final class SweepAlertsUITests: SweepCase {
    /// Words an engineer would write and a maker should never read.
    static let engineerWords = try! NSRegularExpression(pattern:
        #"keyNotFound|typeMismatch|valueNotFound|KeyError|Traceback|HTTP \d{3}|status code \d{3}|printer_hold|NSURLError|"#
        + #"Optional\(|\bnil\b|FIRMWARE_RESTART|CANCEL_PRINT|SDCARD_PRINT_FILE|SET_GCODE_OFFSET|EXCLUDE_OBJECT|klippy|webhooks"#)

    private func openBell() {
        tapWhereItIs(hit("alertsButton"), "the bell")
        see(app.navigationBars["Alerts"].exists ? app.navigationBars["Alerts"] : text("Alerts"), "the Alerts sheet")
        Thread.sleep(forTimeInterval: 2)
    }
    private func closeBell() { tap(hit("Close"), "Close the Alerts sheet") }
    private func card(_ printer: String, _ kind: String) -> XCUIElement { starting("bellCard-\(printer)|\(kind)") }
    private func plainWords(_ screen: String) {
        let words = screenWords
        let hits = Self.engineerWords.matches(in: words, range: NSRange(words.startIndex..., in: words))
            .compactMap { Range($0.range, in: words).map { String(words[$0]) } }
        XCTAssertTrue(hits.isEmpty, "\(screen) shows engineer words \(hits)")
    }

    // MARK: ios.alerts.sheet, user.alert.notifications-tab, user.alert.plain-words

    func testAlertsSheetListsEachAlertPlainlyClearsEverythingAndSaysWhenEmpty() {
        launch()
        tab("Printers")
        see(el("printerCard-sv08-max"), "Printers", 60)
        plainWords("Printers")
        openBell()
        shot("alerts")
        dump("alerts")
        // Each open alert says which printer, what, when and what to do.
        let ender = card("ender-loft", "heater_fault")
        see(ender, "the Ender's heater fault is in the bell")
        XCTAssertTrue(text("Heater fault on Ender 3 V3 (loft)", in: ender).exists, "category and printer")
        XCTAssertTrue(ender.label.range(of: #"ago|\d{1,2}:\d{2}|just now"#, options: .regularExpression) != nil
                      || text("ago", in: ender).exists, "when")
        XCTAssertTrue(ender.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'cardButton-'")).count > 0,
                      "what to do: its buttons")
        let garage = card("sv08-garage", "paused_runout")
        see(garage, "the garage SV08's run-out is in the bell")
        XCTAssertTrue(text("Corkscrew", in: garage).exists || text("filament ran out", in: garage).exists, "the print it is about")
        plainWords("Alerts")
        // Unread is not the same as cleared: opening the bell marks them read; they are still listed.
        closeBell()
        NSLog("PPSWEEP bell after reading: %@ / %@", el("alertsButton").label, String(describing: el("alertsButton").value))
        openBell()
        see(ender, "still listed after being read: reading is not clearing")
        covers("user.alert.notifications-tab", "user.alert.plain-words")

        // Clear empties every alert at once, with no confirm.
        let clear = hit("clearAlerts")
        XCTAssertTrue(clear.isEnabled, "Clear is on with alerts listed")
        clear.tap()
        XCTAssertFalse(app.alerts.firstMatch.waitForExistence(timeout: 1.5), "Clear does not ask")
        Thread.sleep(forTimeInterval: 3)
        shot("cleared")
        closeBell()
        // With nothing wrong anywhere (the troubled printers removed on the hub), the bell says "No alerts" and why.
        for p in ["ender-loft", "sv08-garage", "prusa-shed"] { Workshop.hub("DELETE", "/v1/printers/\(p)") }
        launch()
        tab("Printers"); see(el("printerCard-sv08-max"), "Printers", 60)
        openBell()
        tap(hittable("clearAlerts", 5) ?? el("clearAlerts"), "Clear")
        see(text("No alerts"), "the empty bell says No alerts", 20)
        XCTAssertTrue(text("appear here").exists, "and why it is empty")
        XCTAssertFalse(el("clearAlerts").isEnabled, "Clear is off when there is nothing to clear")
        shot("empty")
        closeBell()
        XCTAssertTrue(gone(text("No alerts")), "Close dismisses the sheet")
        covers("ios.alerts.sheet")
    }

    // MARK: ios.alerts.row, user.alert.no-dead-end, user.alert.row-closable

    func testRowsOpenTheirPrinterCardButtonsActAndEveryNamedActionHasItsButton() {
        launch()
        tab("Printers")
        see(el("printerCard-sv08-max"), "Printers", 60)
        openBell()
        // An offline printer's row: Try again asks the hub again; the row opens that printer's page.
        let prusaRow = starting("alert-prusa-shed")
        if prusaRow.waitForExistence(timeout: 10) {
            let again = starting("alertTryAgain-prusa-shed")
            see(again, "the offline row's Try again")
            again.tap()
            shot("offline-row")
        }
        // Every alert that names an action carries the button for it (no dead end).
        let cards = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'bellCard-'")).allElementsBoundByIndex
        XCTAssertGreaterThanOrEqual(cards.count, 2, "the bell lists the open cards")
        let actions: [(String, String)] = [("restart", "cardButton-restart"), ("load", "cardButton-load_filament"),
                                           ("resume", "cardButton-resume"), ("camera", "cardButton-open_camera")]
        for c in cards {
            let words = c.treeLabels().joined(separator: " ").lowercased()
            for (word, id) in actions where words.contains(word) && !words.contains("restart anyway") {
                if word == "restart", words.contains("not restarted") { continue }   // the heater fault: Restart anyway instead
                XCTAssertTrue(c.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH %@", id)).count > 0
                              || words.contains("restart anyway"), "\(c.identifier) says \(word) and has its button")
            }
        }
        covers("user.alert.no-dead-end")
        // A card's button does what the Printers card's does. In a run-out pause on a one-nozzle printer that takes typed
        // commands, Load filament LOADS (RunoutLoad, #522, docs/ACTIONS.md mac.maker.runout-load): it sends LOAD_FILAMENT, says
        // "Loaded", and keeps Resume beside it. The bell stays open; it does not leave for the printer's page.
        let garage = card("sv08-garage", "paused_runout")
        let mark = Workshop.mark()
        tap(garage.descendants(matching: .any).matching(identifier: "cardButton-load_filament").firstMatch, "Load filament in the bell")
        XCTAssertTrue(eventually(30, "LOAD_FILAMENT reached the garage SV08") {
            Workshop.sent(since: mark, printer: "sv08-garage").contains("LOAD_FILAMENT") }, "Load filament in the bell sends the load")
        see(text("Loaded. When it comes out of the nozzle clean, press Resume.", in: garage), "the card says it loaded and what to do next", 30)
        XCTAssertTrue(garage.descendants(matching: .any).matching(identifier: "cardButton-resume").firstMatch.exists, "Resume is still beside it")
        shot("load-from-bell")
        // A row opens its printer's page, closing the bell (the bell is still open from the step above).
        let row = starting("alert-")
        if row.waitForExistence(timeout: 5) {
            let pid = row.identifier.replacingOccurrences(of: "alert-", with: "").components(separatedBy: "|").first ?? ""
            row.tap()
            see(el("printerPageBack"), "a row opens its printer (\(pid))", 20)
            back()
            openBell()
        }
        // Mark as dealt with (the Ender's card) hides it on this phone, in one tap.
        let ender = card("ender-loft", "heater_fault")
        tap(ender.descendants(matching: .any).matching(identifier: "cardButton-dealt_with").firstMatch, "Mark as dealt with")
        XCTAssertTrue(gone(ender, 10), "dealt with hides the card")
        closeBell(); openBell()
        XCTAssertFalse(ender.exists, "and it stays gone")
        shot("dealt-with")
        covers("ios.alerts.row", "user.alert.row-closable")
    }

    // MARK: ios.alerts.fine, ios.alerts.failure.itsfine, user.safe.empty-plate-pause-stop

    func testItsFineTurnsTheCheckOffUndoBringsItBackAndLookAgainOpensThePrinter() {
        Workshop.reset(scenario: "plate-empty:sv08-max")
        launch()
        tab("Printers")
        let plate = starting("actionCard-sv08-max|plate_empty")
        see(plate, "the plate-empty check card on Printers", 150)
        // Pause and Stop sit beside Open camera.
        for b in ["cardButton-pause", "cardButton-stop", "cardButton-open_camera", "cardButton-its_fine"] {
            XCTAssertTrue(plate.descendants(matching: .any).matching(identifier: b).firstMatch.exists, "the check card has \(b)")
        }
        shot("plate-card")
        covers("user.safe.empty-plate-pause-stop")
        // It's fine: the card goes, the bell lists it with Undo.
        tap(plate.descendants(matching: .any).matching(identifier: "cardButton-its_fine").firstMatch, "It's fine")
        XCTAssertTrue(gone(plate, 15), "the card goes")
        openBell()
        see(el("bellUndo"), "the bell lists it as It's fine with Undo")
        XCTAssertTrue(text("That check is off for this print only").exists)
        shot("bell-fine")
        // Undo brings it back.
        tap(el("bellUndo"), "Undo")
        see(card("sv08-max", "plate_empty"), "Undo brings the alert back", 30)
        closeBell()
        see(plate, "back on Printers too", 30)
        // It's fine from the one-screen alert: it closes the page and lists it in the bell.
        tap(plate.descendants(matching: .any).matching(identifier: "openFailureAlert").firstMatch, "the check card's words")
        see(el("failureAlert"), "the failure page")
        tap(el("alertItsFine"), "It's fine on the failure page")
        XCTAssertTrue(gone(el("failureAlert")), "it closes the page")
        openBell()
        see(el("bellUndo"), "listed in the bell with Undo")
        covers("ios.alerts.failure.itsfine")
        // Look again opens that printer.
        tap(el("bellLookAgain"), "Look again")
        see(el("printerPageBack"), "Look again opens the SV08 Max's page", 20)
        XCTAssertTrue(text("SV08 Max").exists)
        covers("ios.alerts.fine")
    }

    // MARK: ios.alerts.failure.page, ios.alerts.failure.pause-stop

    func testFailurePageShowsTheFramePauseStopSkipAndLiveCamera() {
        let id = "sv08-max"
        Workshop.reset(scenario: "plate-empty:\(id)")
        launch()
        tab("Printers")
        let plate = starting("actionCard-\(id)|plate_empty")
        see(plate, "the plate-empty card", 150)
        func openPage() {
            tap(plate.descendants(matching: .any).matching(identifier: "openFailureAlert").firstMatch, "the check card's words")
            see(el("failureAlert"), "the failure page", 15)
        }
        openPage()
        XCTAssertTrue(el("alertHeadline").exists && text("Check needed").exists, "what was seen")
        XCTAssertTrue(screenWords.range(of: #"since|seen|ago|\d{1,2}:\d{2}"#, options: .regularExpression) != nil, "and when")
        see(el("alertFrame"), "the camera frame")
        shot("failure-page")
        tap(el("alertClose"), "Close")
        XCTAssertTrue(gone(el("failureAlert")), "Close returns")
        see(plate, "back where it was")
        // Live camera opens the camera; the frame opens it too.
        openPage()
        tap(el("alertLive"), "Live camera")
        see(el("closeCamera"), "the live camera", 15)
        tap(el("closeCamera"), "close the camera")
        tap(el("alertFrame"), "the frame")
        see(el("closeCamera"), "the frame opens the camera at the problem", 15)
        tap(el("closeCamera"), "close the camera")
        // Stop asks first, naming what is lost; Keep printing sends nothing.
        tap(el("alertStop"), "Stop print")
        see(text("Stop this print?"), "Stop asks first")
        XCTAssertTrue(text("You lose").exists)
        var m = Workshop.mark()
        tapSettled(el("confirmDialogNo"), "Keep printing")
        XCTAssertTrue(gone(el("confirmDialog"), 10), "Keep printing closes the confirm")
        Thread.sleep(forTimeInterval: 1)
        XCTAssertEqual(Workshop.commands(since: m, printer: id).count, 0, "nothing sent")
        // Pause pauses at once, no question.
        m = Workshop.mark()
        tapSettled(el("alertPause"), "Pause")
        XCTAssertFalse(el("confirmDialogYes").waitForExistence(timeout: 1.5), "Pause never asks")
        eventually(30, "the printer paused") { Workshop.printState(id) == "paused" }
        XCTAssertTrue(Workshop.sent(since: m, printer: id).contains("PAUSE"))
        shot("paused")
        // Skip that object is offered only when the hub's check card carries it; the plate-empty check has nothing to skip.
        XCTAssertFalse(el("alertSkip").exists, "no Skip on a plate-empty check: the part is no longer there")
        covers("ios.alerts.failure.page", "ios.alerts.failure.pause-stop")
    }

    // MARK: user.alert.push-opens-print

    func testTappingAPushOpensThatPrinterEvenWithASheetOpen() {
        // A real push's payload through the same handler a tap reaches, delivered as a tap does: the app comes back to the
        // foreground (PP_TEST_NOTIFICATION_ON_RETURN). The Alerts sheet is open when it arrives.
        launch(env: ["PP_TEST_NOTIFICATION_ACTION": "DEFAULT:voron-bench",
                     "PP_TEST_NOTIFICATION_INFO": #"{"event":"print_finished","job_id":"cube"}"#,
                     "PP_TEST_NOTIFICATION_ON_RETURN": "1"])
        tab("Printers")
        see(el("printerCard-sv08-max"), "Printers", 60)
        openBell()
        XCTAssertFalse(el("printerPageBack").exists, "nothing has opened yet: the sheet is open first")
        shot("sheet-open")
        XCUIDevice.shared.press(.home)
        Thread.sleep(forTimeInterval: 2)
        app.activate()
        if !el("printerPageBack").waitForExistence(timeout: 30) {
            shot("MISSING"); dump("MISSING")
            return XCTFail("the push opened the Voron's page over the open sheet (seam: \(seamEvents))")
        }
        XCTAssertTrue(text("Voron 2.4 (bench)").exists)
        XCTAssertFalse(el("clearAlerts").exists, "the Alerts sheet was closed first")
        shot("opened")
        // A check-needed push opens its one-screen alert.
        Workshop.reset(scenario: "plate-empty:sv08-max")
        launch(env: ["PP_TEST_NOTIFICATION_ACTION": "DEFAULT:sv08-max",
                     "PP_TEST_NOTIFICATION_INFO": #"{"alert_id":"sv08-max|plate-empty","aps":{"category":"PP_PLATE_EMPTY"}}"#,
                     "PP_TEST_NOTIFICATION_ON_RETURN": "1"])
        tab("Printers")
        see(starting("actionCard-sv08-max|plate_empty"), "the plate check is raised", 150)
        XCUIDevice.shared.press(.home)
        Thread.sleep(forTimeInterval: 2)
        app.activate()
        see(el("failureAlert"), "a check-needed push opens its alert", 30)
        shot("push-alert")
        covers("user.alert.push-opens-print")
    }

    // MARK: user.alert.needs-ok-reason

    func testAnAsksFirstCardSaysWhyAndStaysPastAMinute() {
        openPage("sv08-max")
        jump("control")
        let speed = find(el("speedSlider"), "speed")
        speed.adjust(toNormalizedSliderPosition: 0.9)
        tap(el("applySpeed"), "Apply a speed over 150%")
        see(el("approvalTitle"), "the hub asks first", 15)
        let why = screenWords
        XCTAssertTrue(why.lowercased().contains("because") || why.lowercased().contains("risk") || why.contains("150"),
                      "the card states why: \(why.prefix(500))")
        shot("asks-first")
        Thread.sleep(forTimeInterval: 65)
        XCTAssertTrue(el("approvalTitle").exists, "it is still there after a minute")
        shot("still-there")
        tap(el("approvalCancel"), "Cancel")
        covers("user.alert.needs-ok-reason")
    }

    // MARK: user.alert.auto-recovery-told

    func testAnAutoRecoveredShutdownIsToldOnEveryScreenAndStaysUntilDismissed() {
        let id = "snapmaker-u1"
        launch()
        tab("Printers")
        see(el("printerCard-sv08-max"), "Printers", 60)
        // Klipper on the U1 shuts down mid-print on an MCU fault; the hub restarts it once and holds its bed.
        Workshop.shutDown(id)
        let card = starting("actionCard-\(id)|auto_restarted")
        see(card, "the Printers tab tells him the U1 was restarted", 180)
        scrollTo(card)
        let words = card.treeLabels().joined(separator: " ")
        XCTAssertTrue(words.lowercased().contains("restarted"), "it says what happened: \(words)")
        XCTAssertTrue(words.range(of: #"\d+\s?°"#, options: .regularExpression) != nil, "it says the bed temperature held: \(words)")
        XCTAssertTrue(card.descendants(matching: .any).matching(identifier: "cardButton-plan_resume").firstMatch.exists,
                      "it says what to do next (Plan a resume)")
        shot("told-printers")
        // It does not vanish on its own.
        Thread.sleep(forTimeInterval: 75)
        XCTAssertTrue(card.exists, "the card is still there after more than a minute")
        // On the printer page and in the bell too.
        openPage(id, relaunch: false)
        see(starting("actionCard-\(id)|auto_restarted"), "the printer page tells him too")
        shot("told-page")
        back()
        tapWhereItIs(hit("alertsButton"), "the bell")
        see(starting("bellCard-\(id)|auto_restarted"), "the bell tells him too")
        shot("told-bell")
        tap(hit("Close"), "Close the bell")
        // Dismiss: gone from Printers, listed in the bell with Undo; Undo brings it back.
        scrollTo(card)
        tap(card.descendants(matching: .any).matching(identifier: "cardButton-dismiss").firstMatch, "Dismiss")
        XCTAssertTrue(gone(card, 15), "Dismiss hides the card")
        tapWhereItIs(hit("alertsButton"), "the bell")
        see(el("bellUndo"), "the bell lists it as dismissed, with Undo")
        XCTAssertTrue(text("You dismissed this").exists)
        tap(el("bellUndo"), "Undo")
        see(starting("bellCard-\(id)|auto_restarted"), "Undo brings it back", 30)
        shot("undone")
        covers("user.alert.auto-recovery-told")
    }

    // MARK: wave 3, picture notifications

    /// The picture a push carried is on its bell card or row as a 56 pt thumbnail: a tap opens it full size, and Close brings the
    /// bell back as it was. NEEDS THE HUB'S HALF (wave 3 H2): pausing the SV08 Max sends a "Print paused" push, the hub freezes
    /// the camera's picture for it and puts `picture_url` on the paused card. The garage SV08 is paused from the start, before
    /// any push, so its card has no picture. Against a hub without it there is no thumbnail and this fails, saying so.
    func testANoticePictureOpensFullSizeAndCloses() {
        launch()
        tab("Printers")
        see(el("printerCard-sv08-max"), "Printers", 60)
        Workshop.command("sv08-max", "pause", expect: "printing")
        eventually(30, "the SV08 Max paused") { Workshop.printState("sv08-max") == "paused" }
        openBell()
        let thumb = starting("noticePicture-")
        XCTAssertTrue(thumb.waitForExistence(timeout: 30),
                      "no open card or row carries a picture: the hub must send picture_url on the card from a push with one")
        guard thumb.exists else { return }
        XCTAssertEqual(thumb.frame.width, 56, accuracy: 1, "a 56 pt thumbnail")
        let rowId = String(thumb.identifier.dropFirst("noticePicture-".count))
        shot("notice-picture")
        tap(thumb, "the picture")
        see(el("pictureViewerClose"), "the picture opens full size", 10)
        shot("notice-picture-open")
        // Tapped where it is: the viewer's own Close sits at the top of a full-screen cover, where `tap()`'s scroll-clear-of-
        // the-title-bar swipes down, and a swipe down dismisses the viewer before the tap lands.
        hit("pictureViewerClose").tap()
        XCTAssertTrue(gone(el("pictureViewerClose")), "the full-size picture closes")
        see(starting("noticePicture-\(rowId)"), "the bell is back, the row and its picture still there")
    }
}
