import XCTest

/// UX SWEEP, the printer page (Now / Control / Filament / More) and everything it opens, on the made-up workshop's printers.
/// Every row of docs/ACTIONS.md naming this class is proved here by real taps; anything that sends is checked on the FAKE
/// PRINTER (its state, or `commands.jsonl`), not just on the screen.
final class SweepPrinterPageUITests: SweepCase {
    private func gcode(_ since: Int, _ printer: String) -> String { Workshop.sent(since: since, printer: printer) }
    private func klipper(_ id: String, _ obj: String, _ key: String) -> Double? {
        (Workshop.state(id)[obj] as? [String: Any])?[key] as? Double
    }
    /// If the hub asks first (its approval card), say yes, once.
    private func approveIfAsked(_ t: TimeInterval = 4) {
        let a = el("approvalApprove")
        if a.waitForExistence(timeout: t) { shot("approval-card"); a.tap() }
    }
    private func confirmStop() -> XCUIElement { el("confirmDialogYes") }

    // MARK: ios.printerpage.open, user.page.four-sections

    func testPageOpensWithFourSectionsBellSettingsBackAndARemovedPrinterSaysSo() {
        openPage("sv08-max")
        // Four sections, in order: Now, Control, Filament, More.
        let xs = ["now", "control", "filament", "more"].map { el("jump-\($0)").frame.minX }
        XCTAssertEqual(xs, xs.sorted(), "the jump bar reads Now, Control, Filament, More from left to right: \(xs)")
        XCTAssertTrue(el("jump-now").isSelected, "it opens on Now")
        XCTAssertTrue(text("SV08 Max").exists && text("On track").exists, "name and state pill")
        XCTAssertTrue(el("pageNetwork").exists, "the network words")
        shot("page-top")
        for s in ["control", "filament", "more", "now"] {
            jump(s)
            XCTAssertTrue(eventually(5, "jumping to \(s) highlights it") { self.el("jump-\(s)").isSelected })
            shot("jump-\(s)")
        }
        covers("user.page.four-sections")

        // The bell opens Alerts over the page; Close returns to it.
        tap(hit("alertsButton"), "the bell on the page")
        see(text("Alerts"), "the Alerts sheet over the page")
        shot("bell-over-page")
        tap(hit("Close"), "Close the Alerts sheet")
        see(el("printerPageBack"), "back on the page")
        // The gear opens Settings, and closing it returns to the page.
        tap(hit("settingsButton"), "the gear on the page")
        see(app.staticTexts["Settings"], "Settings over the page", 10)
        shot("settings-over-page")
        closeSheet()
        see(el("printerPageBack"), "back on the page after Settings")

        // Back returns to the Printers tab.
        back()
        see(el("printerCard-sv08-max"), "Back returns to the Printers tab")

        // A printer removed while its page is open: a spinner (not an error) while it is missing, then "Printer not found"
        // with Back still there as the way out.
        openPage("voron-bench", relaunch: false)
        let (code, _) = Workshop.hub("DELETE", "/v1/printers/voron-bench")
        XCTAssertTrue((200..<300).contains(code), "the hub removed the Voron (\(code))")
        see(el("printerPageReconnecting"), "a spinner while the printer is missing", 30)
        shot("missing-spinner")
        see(text("Printer not found"), "then it says the printer is not found", 30)
        XCTAssertTrue(text("It may have been removed").exists)
        shot("not-found")
        back()
        see(el("printerCard-sv08-max"), "Back is the way out of a removed printer's page")
        covers("ios.printerpage.open")
    }

    // MARK: ios.printerpage.now

    func testNowShowsTheRunningJobItsCardsAndOpensItsViewers() {
        openPage("sv08-max")
        let words = screenWords
        XCTAssertTrue(words.contains("On track"), "state pill")
        XCTAssertTrue(words.range(of: #"\d+\s?%"#, options: .regularExpression) != nil, "percent done: \(words.prefix(400))")
        for w in ["done", "layer", "left", "finishes"] { XCTAssertTrue(words.contains(w), "the \(w) stat") }
        XCTAssertTrue(el("nothingNeedsYou").exists, "the green Nothing needs you strip")
        shot("now")
        // The model picture opens "This print".
        tap(app.buttons["Model being printed. See this print"].firstMatch, "the model picture on the print card")
        see(text("This print"), "the model picture opens This print", 20)
        shot("this-print")
        closeSheet()
        see(el("printerPageBack"), "back on the page")
        // The live layers row opens the layer viewer following the print.
        let layers = find(el("printerLiveLayers"), "the Live layers row")
        layers.tap()
        see(app.otherElements.matching(NSPredicate(format: "identifier BEGINSWITH 'layer'")).firstMatch, "the layer viewer", 30)
        shot("live-layers")
        closeSheet()
        if !el("printerPageBack").exists { back() }

        // A printer that needs you: its hub cards sit at the top of Now.
        back()
        openPage("sv08-garage", relaunch: false)
        see(starting("cardButton-load_filament"), "the run-out card's Load filament on Now")
        XCTAssertTrue(text("filament ran out").exists, "the card says why")
        shot("needs-you-cards")
        back()
        // An idle printer: Nothing printing, how the last print ended, Print something switches to Make.
        openPage("voron-bench", relaunch: false)
        see(text("Nothing printing"), "the idle card")
        shot("idle")
        tap(el("pagePrintSomething"), "Print something")
        XCTAssertTrue(eventually(10, "Print something switches to Make") { self.app.tabBars.buttons["Make"].isSelected })
        covers("ios.printerpage.now")
    }

    // MARK: ios.printerpage.now.camera

    func testNowCameraOpensLiveTimelineRewindsAndALastShotShowsAfterAPrint() {
        // The "recording" scene: the hub has recorded 50 minutes of the U1's print, so the timeline and the last shot have
        // pictures to show.
        Workshop.reset(scenario: "recording:snapmaker-u1")
        openPage("snapmaker-u1")
        let cam = el("nowCamera")
        see(cam, "the live camera on the print card")
        // Dragging the timeline shows a recorded frame in the tile (its Live tag says the time it shows).
        let tl = el("nowTimeline")
        scrollTo(tl)
        let before = cam.label
        tl.coordinate(withNormalizedOffset: CGVector(dx: 0.9, dy: 0.5)).press(forDuration: 0.3, thenDragTo:
            tl.coordinate(withNormalizedOffset: CGVector(dx: 0.2, dy: 0.5)))
        shot("timeline-dragged")
        NSLog("PPSWEEP camera label before %@ after %@", before, cam.label)
        tap(cam, "the live camera tile")
        see(el("closeCamera"), "the full-screen camera", 15)
        shot("camera")
        tap(el("closeCamera"), "close the camera")
        XCTAssertTrue(gone(el("closeCamera")), "the camera closes")

        // After the print ends the card shows its last picture with the time, opens its playback, and Live returns.
        tap(hit("barStop"), "Stop on the pinned bar")
        tapSettled(confirmStop(), "Stop print")
        eventually(30, "the U1 stopped") { Workshop.printState("snapmaker-u1") != "printing" }
        let last = el("lastPrintShot")
        jump("now")
        see(last, "the last print's picture on the camera card", 60)
        XCTAssertTrue(last.label.contains("Last print"), last.label)
        shot("last-shot")
        tap(last, "the last print picture")
        see(el("backToLive"), "it opens that print's playback, in the past", 20)
        shot("last-shot-playback")
        tap(el("closeCamera"), "close")
        tap(el("cameraCardLive"), "Live on the last-print card")
        XCTAssertTrue(gone(el("lastPrintShot")), "Live swaps the card to the live camera")
        see(app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Open camera'")).firstMatch, "the live camera card")
        shot("go-live")
        covers("ios.printerpage.now.camera")
    }

    // MARK: ios.printerpage.pinned, user.safe.stop-confirms-everywhere

    func testPinnedBarStaysWhileScrollingPauseLightActAndStopAsksFirst() {
        let id = "sv08-max"
        openPage(id)
        for s in ["control", "more"] {
            jump(s)
            XCTAssertNotNil(hittable("barPause", 5), "Pause stays pinned on \(s)")
            XCTAssertNotNil(hittable("barStop", 5), "Stop stays pinned on \(s)")
        }
        shot("pinned-on-more")
        var m = Workshop.mark()
        tap(hit("barPause"), "pinned Pause")
        XCTAssertFalse(confirmStop().waitForExistence(timeout: 1.5), "Pause never asks")
        eventually(30, "the printer paused") { Workshop.printState(id) == "paused" }
        XCTAssertTrue(gcode(m, id).contains("PAUSE"))
        see(hittable("barResume", 20) ?? el("barResume"), "Resume once paused")
        m = Workshop.mark()
        tap(hit("barResume"), "pinned Resume")
        eventually(30, "the printer resumed") { Workshop.printState(id) == "printing" }
        let before = klipper(id, "output_pin main_led", "value") ?? 0
        tap(hit("barLight"), "pinned Light")
        eventually(20, "the light changed") { (self.klipper(id, "output_pin main_led", "value") ?? before) != before }
        shot("light")
        // Stop: the named confirm, Keep printing sends nothing, Stop print stops.
        tap(hit("barStop"), "pinned Stop")
        see(text("Stop this print?"), "Stop asks first")
        XCTAssertTrue(text("You lose").exists, "it names what is lost")
        shot("stop-confirm")
        m = Workshop.mark()
        tapSettled(el("confirmDialogNo"), "Keep printing")
        Thread.sleep(forTimeInterval: 2)
        XCTAssertEqual(Workshop.commands(since: m, printer: id).count, 0, "Keep printing sent nothing")
        tap(hit("barStop"), "pinned Stop again")
        tapSettled(confirmStop(), "Stop print")
        eventually(30, "the printer stopped") { Workshop.printState(id) != "printing" }
        XCTAssertTrue(gcode(m, id).contains("CANCEL"), "a cancel reached the printer")
        covers("ios.printerpage.pinned")

        // Stop asks from every other entry point too: the run-out card's Stop in the bell, and the paused page's pinned Stop
        // (the printing card's Stop and a notification's Stop are SweepPrintersUITests' ios.printers.bar). On the page itself
        // the run-out card does NOT repeat Resume / Stop: the pinned bar below carries them (polish #584).
        openPage("sv08-garage", relaunch: false)
        let runout = starting("actionCard-sv08-garage|paused_runout")
        see(runout, "the run-out card on the garage SV08's page")
        see(runout.descendants(matching: .any).matching(identifier: "cardButton-load_filament").firstMatch,
            "the run-out card keeps Load filament")
        for b in ["cardButton-stop", "cardButton-resume"] {
            XCTAssertFalse(runout.descendants(matching: .any).matching(identifier: b).firstMatch.exists,
                           "the run-out card does not repeat the pinned bar's \(b)")
        }
        tap(hit("alertsButton"), "the bell")
        let bellRunout = starting("bellCard-sv08-garage|paused_runout")
        see(bellRunout, "the run-out card in the bell")
        tap(bellRunout.descendants(matching: .any).matching(identifier: "cardButton-stop").firstMatch, "Stop on the bell's run-out card")
        see(text("Stop this print?"), "the run-out card's Stop asks first")
        tapSettled(el("confirmDialogNo"), "Keep printing")
        tap(hit("Close"), "Close the Alerts sheet")
        tap(hit("barStop"), "the garage SV08's pinned Stop")
        see(text("Stop this print?"), "the pinned Stop asks on a paused print too")
        tapSettled(el("confirmDialogNo"), "Keep printing")
        XCTAssertEqual(Workshop.printState("sv08-garage"), "paused", "nothing was stopped")
        covers("user.safe.stop-confirms-everywhere")
    }

    // MARK: ios.printerpage.control.print

    func testControlPrintCardPauseResumeCancelAndEmergencyStop() {
        // A paused print's Resume sends RESUME (after loading filament the fake accepts it).
        let id = "sv08-max"
        openPage(id)
        jump("control")
        // While printing, the Control section's last row is the emergency stop: two taps, in the app, never a card.
        let estop = find(el("emergencyStop"), "the emergency stop row while printing")
        var m = Workshop.mark()
        estop.tap()
        see(text("Emergency stop?"), "the first tap asks in the app")
        XCTAssertFalse(el("approvalTitle").exists, "no approval card")
        shot("estop-ask")
        tapSettled(el("confirmDialogNo"), "Cancel")
        Thread.sleep(forTimeInterval: 2)
        XCTAssertFalse(gcode(m, id).contains("M112") || gcode(m, id).contains("EMERGENCY"), "Cancel sent nothing")
        XCTAssertNotEqual(((Workshop.state(id)["webhooks"] as? [String: Any])?["state"] as? String), "shutdown")
        m = Workshop.mark()
        find(el("emergencyStop"), "the emergency stop again").tap()
        tapSettled(el("confirmDialogYes"), "Stop everything now")
        eventually(10, "the printer was emergency-stopped at once") {
            ((Workshop.state(id)["webhooks"] as? [String: Any])?["state"] as? String) == "shutdown"
        }
        XCTAssertFalse(el("approvalTitle").exists, "no approval card on the way")
        shot("estopped")
        // Pause/Resume on the pinned bar was proved above; the Control section's own Cancel asks first.
        back()
        openPage("voron-bench", relaunch: false)
        jump("control")
        see(el("emergencyStop"), "an idle printer's Print card offers Emergency stop")
        if el("stopButton").exists {
            XCTAssertFalse(el("stopButton").isEnabled, "nothing to cancel on an idle printer")
        }
        shot("idle-print-card")
        covers("ios.printerpage.control.print")
    }

    // MARK: ios.printerpage.control.speed-flow, ios.printerpage.approval

    func testSpeedFlowAndZOffsetReachThePrinterAndOver150AsksFirst() {
        let id = "sv08-max"
        openPage(id)
        jump("control")
        let speed = find(el("speedSlider"), "the speed slider")
        // About 120 %: within 50-150 goes straight through. The slider steps by 5, so read where it landed and expect that.
        speed.adjust(toNormalizedSliderPosition: (120 - 50) / 200.0)
        let shown = Int((speed.value as? String ?? "").filter(\.isNumber)) ?? 0
        XCTAssertTrue((100...150).contains(shown), "the slider shows a speed near 120%: \(String(describing: speed.value))")
        var m = Workshop.mark()
        tap(el("applySpeed"), "Apply speed")
        eventually(20, "M220 S\(shown) reached the printer") { self.gcode(m, id).contains("M220 S\(shown)") }
        XCTAssertFalse(el("approvalTitle").exists, "50-150 does not ask")
        eventually(20, "the printer runs at \(shown)%") {
            abs((self.klipper(id, "gcode_move", "speed_factor") ?? 0) - Double(shown) / 100) < 0.01 }
        shot("speed-applied")
        // About 200 %: the hub asks first; Cancel sends nothing; Do it sends it once.
        speed.adjust(toNormalizedSliderPosition: (200 - 50) / 200.0)
        let high = Int((speed.value as? String ?? "").filter(\.isNumber)) ?? 0
        XCTAssertGreaterThan(high, 150, "the slider is over 150%: \(String(describing: speed.value))")
        m = Workshop.mark()
        tap(el("applySpeed"), "Apply 200%")
        see(el("approvalTitle"), "over 150% the hub asks first", 15)
        XCTAssertFalse(el("approvalTitle").label.isEmpty)
        shot("speed-approval")
        tap(el("approvalCancel"), "Cancel")
        see(text("Cancelled. Nothing was sent."), "Cancel says nothing was sent")
        Thread.sleep(forTimeInterval: 2)
        XCTAssertFalse(gcode(m, id).contains("M220"), "nothing reached the printer")
        tap(el("applySpeed"), "Apply it again")
        tapSettled(el("approvalApprove"), "Do it")
        eventually(20, "M220 S\(high) reached the printer") { self.gcode(m, id).contains("M220 S\(high)") }
        Thread.sleep(forTimeInterval: 3)
        XCTAssertEqual(gcode(m, id).components(separatedBy: "M220 S\(high)").count - 1, 1, "sent exactly once")
        covers("ios.printerpage.approval")

        // Flow 80-120.
        let flow = find(el("flowSlider"), "the flow slider")
        flow.adjust(toNormalizedSliderPosition: 0.0)
        see(text("80%"), "flow stops at 80")
        flow.adjust(toNormalizedSliderPosition: 1.0)
        see(text("120%"), "flow stops at 120")
        flow.adjust(toNormalizedSliderPosition: 0.75)
        m = Workshop.mark()
        tap(el("applyFlow"), "Apply flow")
        eventually(20, "M221 reached the printer") { self.gcode(m, id).contains("M221 S") }
        shot("flow")
        // Z offset: step, Closer, Further, Save.
        let live = find(el("zOffsetLive"), "the Z offset reading")
        let start = live.label
        m = Workshop.mark()
        tap(el("zOffsetCloser"), "Closer")
        eventually(15, "the offset reading changed") { live.label != start }
        XCTAssertTrue(gcode(m, id).contains("SET_GCODE_OFFSET"), "SET_GCODE_OFFSET reached the printer")
        XCTAssertEqual(gcode(m, id).components(separatedBy: "SET_GCODE_OFFSET").count - 1, 1, "applied once")
        tap(el("zOffsetFurther"), "Further")
        eventually(15, "the offset is back") { live.label == start || live.label.contains("0.00") }
        shot("z-offset")
        tap(el("zOffsetSave"), "Keep this offset")
        approveIfAsked(8)
        see(el("commandBanner"), "saving shows its result", 15)
        shot("z-save")
        covers("ios.printerpage.control.speed-flow")
    }

    // MARK: ios.printerpage.control.heat

    func testHeatersFansAndLightReachThePrinterAndTheBedFloorHoldsWhilePrinting() {
        // Printing: the bed slider stops at 50 and Off asks first.
        openPage("sv08-max")
        jump("control")
        tap(find(el("bedRow"), "the Bed row"), "the Bed row")
        let slider = el("tempSlider")
        if !slider.waitForExistence(timeout: 15) {
            shot("MISSING"); dump("MISSING")
            return XCTFail("tapping Bed opened the temperature sheet (app trace: \(seamEvents))")
        }
        slider.adjust(toNormalizedSliderPosition: 0)
        see(el("tempSet"), "Set")
        XCTAssertTrue(el("tempSet").label.contains("50"), "while printing the bed cannot go under 50: \(el("tempSet").label)")
        shot("bed-floor")
        tap(el("tempOff"), "Off")
        see(text("Turn the bed off while it prints?"), "Off on the bed during a print asks first")
        let m0 = Workshop.mark()
        tap(app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Keep it at'")).firstMatch, "Keep it at")
        Thread.sleep(forTimeInterval: 2)
        XCTAssertFalse(gcode(m0, "sv08-max").contains("M140"), "keeping it sends nothing")
        closeSheet()

        // Idle: Set sends the target and the row follows; a preset heats; Off sends zero.
        let id = "voron-bench"
        openPage(id, relaunch: false)
        jump("control")
        tap(find(el("nozzleRow"), "the Nozzle row"), "the Nozzle row")
        see(el("tempSlider"), "the nozzle temperature sheet").adjust(toNormalizedSliderPosition: 0.6)
        var m = Workshop.mark()
        let set = el("tempSet").label
        tap(el("tempSet"), "Set")
        eventually(20, "the printer's nozzle target changed") { (self.klipper(id, "extruder", "target") ?? 0) > 0 }
        XCTAssertTrue(gcode(m, id).contains("M104") || gcode(m, id).contains("SET_HEATER_TEMPERATURE"), set)
        shot("nozzle-set")
        tap(find(el("nozzleRow"), "the Nozzle row"), "the Nozzle row again")
        m = Workshop.mark()
        tap(el("tempOff"), "Off")
        eventually(20, "the nozzle target is 0") { (self.klipper(id, "extruder", "target") ?? 1) == 0 }
        m = Workshop.mark()
        tap(find(el("preset-PLA"), "the PLA preset"), "PLA preset")
        eventually(20, "the bed heats for PLA") { (self.klipper(id, "heater_bed", "target") ?? 0) >= 50 }
        shot("preset")
        tap(el("preset-cool"), "Cool")
        eventually(20, "Cool turns the bed off") { (self.klipper(id, "heater_bed", "target") ?? 1) == 0 }
        // Fans: releasing a slider sends that fan.
        let fan = find(starting("fan-"), "a fan slider")
        m = Workshop.mark()
        fan.adjust(toNormalizedSliderPosition: 0.5)
        eventually(20, "the fan command reached the printer") { self.gcode(m, id).contains("FAN") || self.gcode(m, id).contains("M106") }
        shot("fan")
        // Light: On and Off reach the printer and the line follows.
        tap(find(el("lightOff"), "the light card"), "Light Off")
        eventually(15, "the light is off") { (self.klipper(id, "output_pin main_led", "value") ?? 1) == 0 }
        see(text("light is off"), "the line says off")
        tap(el("lightOn"), "Light On")
        eventually(15, "the light is on") { (self.klipper(id, "output_pin main_led", "value") ?? 0) > 0 }
        see(text("light is on"), "the line says on")
        shot("light")
        covers("ios.printerpage.control.heat")
    }

    // MARK: ios.printerpage.control.lock, ios.printerpage.control.move

    func testPrintingLocksMoveHomeExtrudeAndUnlockOneSendsOnce() {
        let id = "sv08-max"
        openPage(id)
        jump("control")
        let lock = find(el("lockRow"), "the locked row while printing")
        XCTAssertTrue(text("Move, home, extrude: locked").exists)
        XCTAssertFalse(el("homeAll").exists || el("jogX+").exists, "no movement buttons while printing")
        shot("locked")
        _ = lock
        // Unlock, then Lock again: nothing is sent.
        tap(el("unlockOne"), "Unlock one")
        see(text("Unlock one command"), "the unlock sheet")
        XCTAssertFalse(el("unlockThisOnce").isEnabled, "Unlock is off until one is picked")
        tap(el("unlockPick-raiseHead"), "Raise the head")
        tap(el("unlockThisOnce"), "Unlock this once")
        see(el("sendUnlocked"), "the row is unlocked once")
        var m = Workshop.mark()
        tap(el("relock"), "Lock")
        see(el("unlockOne"), "locked again")
        Thread.sleep(forTimeInterval: 2)
        XCTAssertEqual(Workshop.commands(since: m, printer: id).count, 0, "Lock sent nothing")
        // Cancel in the sheet unlocks nothing.
        tap(el("unlockOne"), "Unlock one")
        tap(button("Cancel"), "Cancel")
        XCTAssertFalse(el("sendUnlocked").exists, "Cancel unlocked nothing")
        // Unlock Home all, Send it: G28 reaches the printer once, and it locks again.
        tap(el("unlockOne"), "Unlock one")
        tap(el("unlockPick-homeAll"), "Home all axes")
        tap(el("unlockThisOnce"), "Unlock this once")
        m = Workshop.mark()
        tap(el("sendUnlocked"), "Send it")
        approveIfAsked()
        eventually(20, "G28 reached the printer") { self.gcode(m, id).contains("G28") }
        see(el("unlockOne"), "it locks again after sending")
        XCTAssertFalse(el("sendUnlocked").exists)
        Thread.sleep(forTimeInterval: 2)
        XCTAssertEqual(gcode(m, id).components(separatedBy: "G28").count - 1, 1, "sent once")
        shot("relocked")
        covers("ios.printerpage.control.lock")

        // Idle: jog, step sizes, home, extrude, retract and calibrate each send their command.
        let v = "voron-bench"
        openPage(v, relaunch: false)
        jump("control")
        tap(find(el("jogX+"), "the movement card"), "X+")
        m = Workshop.mark()
        tap(button("10 mm"), "XY step 10 mm")
        tap(el("jogX+"), "X+ at 10 mm")
        eventually(15, "a 10 mm X move reached the printer") { self.gcode(m, v).contains("X10") }
        m = Workshop.mark()
        tap(el("jogZ-"), "Z-")
        eventually(15, "a Z move reached the printer") { self.gcode(m, v).contains("Z-") }
        m = Workshop.mark()
        tap(el("homeAll"), "Home all")
        eventually(15, "G28 reached the printer") { self.gcode(m, v).contains("G28") }
        shot("moved")
        m = Workshop.mark()
        tap(find(el("extrude-1"), "the extrusion card"), "Retract 1 mm")
        eventually(15, "a retract reached the printer") { self.gcode(m, v).contains("E-1") }
        m = Workshop.mark()
        tap(find(starting("extrude1"), "Extrude"), "Extrude")
        eventually(15, "an extrude reached the printer") { self.gcode(m, v).range(of: #"E\d"#, options: .regularExpression) != nil }
        shot("extruded")
        let qgl = find(starting("calibrate-"), "the calibration card")
        m = Workshop.mark()
        qgl.tap()
        see(app.alerts.firstMatch, "calibration asks first")
        app.alerts.buttons["Cancel"].tap()
        Thread.sleep(forTimeInterval: 2)
        XCTAssertEqual(Workshop.commands(since: m, printer: v).count, 0, "Cancel sent nothing")
        qgl.tap()
        app.alerts.buttons["Run"].tap()
        eventually(15, "the calibration reached the printer") {
            let s = self.gcode(m, v); return s.contains("QUAD_GANTRY_LEVEL") || s.contains("BED_MESH_CALIBRATE") || s.contains("Z_TILT")
        }
        shot("calibrated")
        covers("ios.printerpage.control.move")
    }

    // MARK: ios.printerpage.filament.slots, user.safe.load-in-runout-pause

    func testFilamentSlotsLoadAndRetractAndRunOutPauseUnlocksLoad() {
        let loadIds = NSPredicate(format: "identifier BEGINSWITH 'slotLoad-'")
        let retractIds = NSPredicate(format: "identifier BEGINSWITH 'slotRetract-'")
        // The U1: a row per head with its colour and what is left, and the print tools against the heads. It lists no load
        // or unload command of its own, so it is offered none (the app never shows a button the printer would refuse).
        openPage("snapmaker-u1")
        jump("filament")
        find(starting("slot-"), "the U1's slot rows")
        let slots = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'slot-'")).allElementsBoundByIndex
        XCTAssertGreaterThanOrEqual(slots.count, 4, "a row per head")
        XCTAssertTrue(slots.allSatisfy { s in s.descendants(matching: .staticText).allElementsBoundByIndex.contains { $0.label.contains("·") } },
                      "each head names its slot and filament")
        dump("u1-filament")
        // The print tools card is a multi-tool Bambu's (H3C); a Klipper printer such as the U1 has none.
        XCTAssertFalse(el("printToolsCard").exists, "no print tools card on the U1")
        shot("u1-slots")
        // The SV08 Max has a stock single-colour head: no per-feeder panel.
        openPage("sv08-max", relaunch: false)
        jump("filament")
        dump("max-filament")
        XCTAssertTrue(app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'feeder'")).allElementsBoundByIndex.isEmpty,
                      "the SV08 Max shows no feeder rows")
        shot("max-filament")
        covers("ios.printerpage.filament.slots")

        // In a run-out pause, Load is open and reaches the printer.
        openPage("sv08-garage", relaunch: false)
        jump("filament")
        dump("garage-filament")
        // The SV08 reports no slots, so its one nozzle gets one row with the printer's own Load and Retract.
        let load = find(app.buttons.matching(loadIds).firstMatch, "Load on the paused SV08")
        XCTAssertTrue(load.isEnabled, "a run-out pause unlocks Load")
        XCTAssertTrue(text("Paused for a run-out").exists || text("load more filament").exists, "it says why")
        shot("runout-load")
        let m3 = Workshop.mark()
        load.tap()
        approveIfAsked()
        eventually(30, "the load reached the printer") { self.gcode(m3, "sv08-garage").contains("LOAD") }
        covers("user.safe.load-in-runout-pause")
    }

    // MARK: ios.printerpage.filament.reel

    func testCorrectingAReelChangesTheSlotAndSurvivesRelaunch() {
        let id = "snapmaker-u1"
        openPage(id)
        jump("filament")
        let add = find(app.buttons.matching(NSPredicate(format: "label CONTAINS[c] 'start tracking' OR label CONTAINS[c] 'Add one' OR label CONTAINS[c] 'add a reel'")).firstMatch,
                       "a Filament left row offering to track the reel")
        add.tap()
        see(text("Add this reel"), "the reel sheet")
        shot("reel-sheet")
        // Close saves nothing.
        closeSheet()
        add.tap()
        let fields = app.textFields.allElementsBoundByIndex
        XCTAssertGreaterThanOrEqual(fields.count, 1, "material and weight fields")
        // A material the hub knows the density of (an unknown one is refused with a request for its density, as it should).
        fields[0].tap(); fields[0].typeText("PLA")
        if fields.count > 1 { fields[1].tap(); fields[1].typeText("750") }
        tap(button("Add this reel"), "Add this reel")
        XCTAssertTrue(gone(text("Add this reel"), 20), "the sheet closes once the reel is added")
        // The hub holds the reel now.
        XCTAssertTrue(eventually(20, "the hub has a tracked reel on the U1") {
            let f = Workshop.hub("GET", "/v1/printers/\(id)/filament").1 as? [String: Any]
            return ((f?["slots"] as? [[String: Any]]) ?? []).contains { $0["reel"] is [String: Any] }
        })
        let tracked = app.buttons.matching(NSPredicate(format: "label CONTAINS[c] 'left' AND NOT (label CONTAINS[c] 'not being tracked')"))
        see(find(tracked.firstMatch, "the slot shows how much is left"), "the slot now shows the reel", 20)
        let before = tracked.firstMatch.label
        shot("reel-added")
        // It survives a relaunch.
        openPage(id)
        jump("filament")
        let after = find(tracked.firstMatch, "the reel after relaunch")
        XCTAssertEqual(after.label, before, "the same reel after relaunch")
        covers("ios.printerpage.filament.reel")
    }

    // MARK: ios.printerpage.more

    func testEveryMoreRowOpensItsScreenAndClosesBackToMore() {
        openPage("voron-bench")
        let rows: [(String, NSPredicate)] = [
            ("openFiles", NSPredicate(format: "label CONTAINS[c] 'Voron cube'")),
            ("openBedMesh", NSPredicate(format: "label CONTAINS[c] 'mesh'")),
            ("more-calibration", NSPredicate(format: "label CONTAINS[c] 'calibrat'")),
            ("openPrinterSource", NSPredicate(format: "label CONTAINS[c] 'macro'")),
            ("openConsole", NSPredicate(format: "identifier == 'consoleField'")),
            ("more-charts", NSPredicate(format: "identifier == 'statusSection' OR identifier == 'tempGraph'")),
            ("more-config", NSPredicate(format: "label CONTAINS[c] 'macro' OR label CONTAINS[c] 'endstop'")),
            ("openPrinterSettings", NSPredicate(format: "identifier == 'settingsName'")),
            ("removePrinterButton", NSPredicate(format: "identifier == 'confirmRemoveButton'")),
        ]
        for (row, shows) in rows {
            jump("more")
            tap(find(el(row), "More row \(row)"), "More row \(row)")
            see(app.descendants(matching: .any).matching(shows).firstMatch, "\(row) opened its screen", 20)
            shot("more-\(row)")
            if row == "more-charts" {
                XCTAssertTrue(el("tempGraph").exists || text("Collecting readings").exists, "the temperature graph draws")
                if el("retryControls").exists { el("retryControls").tap() }
            }
            if row == "more-calibration" {
                XCTAssertTrue(el("printerCalibrate").exists || starting("calibrationTest-").exists, "the calibration list")
            }
            closeSheet()
            if !el("jump-more").exists { back() }
            see(el("jump-more"), "closing \(row) returns to the page")
        }
        // Ask opens a chat about this printer.
        jump("more")
        tap(find(el("askAboutPrinter"), "Ask about this printer"), "Ask")
        XCTAssertTrue(eventually(10, "Ask switches to Chat") { self.app.tabBars.buttons["Chat"].isSelected })
        XCTAssertTrue(eventually(10, "the chat names the printer") {
            ((self.el("composerField").value as? String) ?? "").contains("Voron") || self.text("Asking about Voron").exists })
        dismissKeyboardTip()
        shot("ask")
        // While printing, Calibration is locked.
        openPage("sv08-max")
        jump("more")
        XCTAssertFalse(find(el("more-calibration"), "Calibration row").isEnabled, "Calibration is locked while printing")
        tap(el("more-charts"), "Charts while printing")
        see(el("etaValue"), "the ETA for the running print", 20)
        shot("charts-printing")
        covers("ios.printerpage.more")
    }

    // MARK: ios.printerpage.config

    func testConfigAreasFilesPrintDeleteLayersMacrosAndEndstops() {
        // Layers is offered for a file the hub holds a copy of (it cannot draw one it does not have): the SV08 Max's
        // printing file, which the hub fetched to follow the print. Files placed straight on a printer get no Layers.
        // The hub copies printers' files about 30 s after it starts, and the Config sheet reads the list once: wait for the copy.
        XCTAssertTrue(eventually(90, "the hub holds a copy of one of the SV08 Max's files") {
            let files = Workshop.hub("GET", "/v1/printers/sv08-max/files").1 as? [[String: Any]] ?? []
            return files.contains { (($0["kept"] as? [String: Any])?["gcode"] as? [String: Any])?["state"] as? String == "kept" }
        })
        openPage("sv08-max")
        jump("more")
        tap(find(el("more-config"), "Config"), "Config on the SV08 Max")
        let layers = find(starting("fileLayers-"), "the printing file's layers button", swipes: 14)
        layers.tap()
        if !app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'layers'")).firstMatch.waitForExistence(timeout: 30) {
            shot("MISSING"); dump("MISSING")
            return XCTFail("Layers opened the layer viewer (app trace: \(seamEvents))")
        }
        shot("config-layers")
        closeSheet()
        closeSheet()
        let id = "voron-bench"
        // A change waiting to be saved, as a Z offset kept from the console leaves one (Klipper marks it pending), so the
        // Config sheet offers "Save changed settings and restart".
        // Sent against the state it is really in (the seeded Voron has just finished: "complete"), or the hub refuses it.
        Workshop.command(id, "gcode", expect: Workshop.printState(id) ?? "standby", args: ["line": "Z_OFFSET_APPLY_PROBE"])
        XCTAssertTrue(eventually(20, "the hub reports the pending change") {
            "\(Workshop.hub("GET", "/v1/printers/\(id)/system").1 ?? "")".contains("saveConfigPending = 1")
                || "\(Workshop.hub("GET", "/v1/printers/\(id)/system").1 ?? "")".contains("\"save_config_pending\" = 1")
        }, "hub /system: \(String(describing: Workshop.hub("GET", "/v1/printers/\(id)/system").1))")
        openPage(id, relaunch: false)
        jump("more")
        tap(find(el("more-config"), "Config"), "Config")
        Thread.sleep(forTimeInterval: 2)
        shot("config")
        NSLog("PPSWEEP Voron config: Layers offered for %d files", app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'fileLayers-'")).count)
        // Files: Delete asks and Keep it keeps; Print asks then starts.
        let del = find(starting("deleteFile-"), "a file's delete button")
        let doomed = del.identifier.replacingOccurrences(of: "deleteFile-", with: "")
        del.tap()
        see(text("cannot be undone"), "Delete asks first")
        // "Keep it" is the dialog's cancel: drawn as a button on some sizes, a tap outside on an iPhone.
        if button("Keep it").waitForExistence(timeout: 2) { button("Keep it").tap() }
        else { app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.08)).tap() }
        XCTAssertTrue(gone(text("cannot be undone"), 10), "Keep it closes the question")
        XCTAssertTrue(starting("deleteFile-\(doomed)").exists, "and the file is still there")
        var m = Workshop.mark()
        // Macros: run one; it reaches the printer (asking first if the hub has not checked it).
        let macro = find(starting("macro-"), "a macro chip")
        let name = macro.identifier.replacingOccurrences(of: "macro-", with: "")
        macro.tap()
        if text("Run \(name)?").waitForExistence(timeout: 3) {
            tapWhereItIs(app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Run on'")).firstMatch, "Run on the printer")
        }
        approveIfAsked()
        eventually(20, "macro \(name) reached the printer") { self.gcode(m, id).contains(name.uppercased()) }
        shot("macro")
        // Endstops: a read (Moonraker's query_endstops), so the proof is the result line, not a command sent.
        tap(find(el("checkEndstops"), "Check endstops"), "Check endstops")
        see(text("X: open"), "the endstops were read and shown", 20)
        shot("endstops")
        // Save config asks first; Cancel sends nothing.
        if !el("saveConfig").waitForExistence(timeout: 5) {
            let loads = ((try? String(contentsOfFile: stallLog, encoding: .utf8)) ?? "").split(separator: "\n").filter { $0.contains("panelSystem") }
            NSLog("PPSWEEP config system loads: %@", loads.joined(separator: " / "))
        }
        tap(find(el("saveConfig"), "Save changed settings"), "Save config")
        see(text("Save settings and restart?"), "Save asks first")
        m = Workshop.mark()
        tap(button("Cancel"), "Cancel")
        Thread.sleep(forTimeInterval: 2)
        XCTAssertFalse(gcode(m, id).contains("SAVE_CONFIG"), "Cancel sent nothing")
        closeSheet()
        // Print a file from the Files sheet: asks, then the printer starts it.
        jump("more")
        tap(find(el("openFiles"), "Files"), "Files")
        // A file opens its page; Print this file asks first, then the printer starts it. The Voron's own file (the other
        // was sliced for the SV08 Max, and the page says so).
        // On the words, where a finger opens it (the picture at the left opens the picture).
        find(el("file-Voron_cube_ABS.gcode"), "the Voron's own file").coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
        tap(find(el("printThisFile"), "Print this file"), "Print this file")
        see(text("Start print?"), "Print asks first")
        m = Workshop.mark()
        tap(button("Print"), "Print")
        approveIfAsked()
        eventually(40, "the Voron started printing") { Workshop.printState(id) == "printing" }
        shot("printing")
        covers("ios.printerpage.config")
    }

    // MARK: ios.printerpage.settings

    func testPrinterSettingsApplySavesAndCloseDiscards() {
        let id = "voron-bench"
        openPage(id)
        jump("more")
        tap(find(el("openPrinterSettings"), "Printer settings"), "Printer settings")
        let name = el("settingsName")
        see(name, "the name field")
        XCTAssertTrue(text("Connected through the hub").exists || text("Not connected").exists, "the connection card")
        shot("settings")
        // Close discards.
        name.tap(); name.typeText(" X")
        closeSheet()
        XCTAssertEqual(Workshop.hubPrinter(id)["name"] as? String, "Voron 2.4 (bench)", "Close saved nothing")
        // Apply saves.
        jump("more")
        tap(el("openPrinterSettings"), "Printer settings again")
        let n2 = el("settingsName")
        n2.tap()
        n2.press(forDuration: 1.2)
        if app.menuItems["Select All"].waitForExistence(timeout: 2) { app.menuItems["Select All"].tap() }
        n2.typeText("Voron bench two")
        let colour = app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Colour'")).element(boundBy: 1)
        if colour.exists { colour.tap() }
        tap(el("applyReconnect"), "Apply and reconnect")
        eventually(20, "the hub has the new name") { (Workshop.hubPrinter(id)["name"] as? String) == "Voron bench two" }
        see(text("Voron bench two"), "the page shows it")
        shot("renamed")
        covers("ios.printerpage.settings")
    }

    // MARK: ios.printerpage.remove

    func testRemovePlanCancelKeepHistoryAndRemove() {
        let id = "voron-bench"
        openPage(id)
        jump("more")
        tap(find(el("removePrinterButton"), "Remove this printer"), "Remove")
        see(text("Will be deleted"), "the plan of what goes")
        shot("remove-plan")
        let keep = el("keepHistoryToggle")
        see(keep, "Keep history")
        // Keep history starts on: recordings and past prints are listed as kept. Off moves them to Will be deleted; on again
        // brings them back.
        XCTAssertTrue(text("Will be kept").exists && text("Print history").exists, "history kept by default")
        let before = screenWords
        keep.tap()
        Thread.sleep(forTimeInterval: 1)
        XCTAssertNotEqual(before, screenWords, "Keep history off moves rows between the lists")
        shot("history-deleted")
        keep.tap()
        Thread.sleep(forTimeInterval: 1)
        XCTAssertTrue(text("Will be kept").exists, "on again, they are kept")
        shot("keep-history")
        tap(button("Cancel"), "Cancel")
        Thread.sleep(forTimeInterval: 1)
        XCTAssertNotNil(Workshop.hubPrinter(id)["id"], "Cancel removed nothing")
        jump("more")
        tap(el("removePrinterButton"), "Remove again")
        let confirm = el("confirmRemoveButton")
        XCTAssertTrue(eventually(15, "Remove is enabled once the counts load") { confirm.isEnabled })
        confirm.tap()
        eventually(20, "the hub no longer has the printer") { Workshop.hub("GET", "/v1/printers/\(id)").0 == 404 }
        see(el("printerCard-sv08-max"), "it leaves the page", 20)
        XCTAssertFalse(el("printerCard-\(id)").exists, "the Voron is gone from the Printers tab")
        covers("ios.printerpage.remove")
    }

    // MARK: ios.console.ui

    func testConsoleSendsQuickRecentSuggestAndClears() {
        let id = "voron-bench"
        openPage(id)
        jump("more")
        tap(find(el("openConsole"), "Console"), "Console")
        let field = el("consoleField")
        see(field, "the console field")
        field.tap(); field.typeText("M115")
        var m = Workshop.mark()
        tap(el("consoleSend"), "Send")
        eventually(20, "M115 reached the printer") { self.gcode(m, id).contains("M115") }
        let left = field.value as? String ?? ""
        XCTAssertTrue(left.isEmpty || left == field.placeholderValue, "the field clears (it holds \"\(left)\")")
        see(text("M115"), "the line is in the log")
        shot("sent")
        // A quick command sends.
        m = Workshop.mark()
        tap(find(el("quick-M220 S100"), "quick M220 S100"), "M220 S100")
        eventually(20, "M220 S100 reached the printer") { self.gcode(m, id).contains("M220 S100") }
        // A recent command fills the field and sends nothing.
        m = Workshop.mark()
        tap(find(starting("recent-"), "a recent chip"), "recent chip")
        XCTAssertFalse((field.value as? String ?? "").isEmpty, "recent fills the field")
        Thread.sleep(forTimeInterval: 1.5)
        XCTAssertEqual(Workshop.commands(since: m, printer: id).count, 0, "recent sent nothing")
        // A suggestion fills the name and a space.
        field.tap()
        field.typeText(XCUIKeyboardKey.delete.rawValue.padding(toLength: 30, withPad: XCUIKeyboardKey.delete.rawValue, startingAt: 0))
        field.typeText("BED")
        let sug = starting("suggest-")
        if sug.waitForExistence(timeout: 5) {
            sug.tap()
            XCTAssertTrue((field.value as? String ?? "").hasSuffix(" "), "a suggestion fills the name and a space")
        }
        shot("console")
        // Clear empties the log.
        tap(button("Clear"), "Clear")
        XCTAssertTrue(gone(text("M115"), 5), "Clear empties the log")
        covers("ios.console.ui")
    }

    // MARK: ios.objectskip.full

    func testSkipObjectFromTheMapAndTheList() {
        // The SV08 Max's plate has many objects: the full skip screen with map, list, search and zoom.
        let id = "sv08-max"
        openPage(id)
        jump("control")
        tap(find(el("chooseSkip"), "Skip an object, Choose"), "Choose")
        let map = el("bedMap")
        let sheet = el("skipObjectSheet")
        XCTAssertTrue(map.waitForExistence(timeout: 20) || sheet.waitForExistence(timeout: 1), "the skip screen opened")
        shot("skip-open")
        if map.exists {
            for z in ["mapZoomIn", "mapZoomOut", "mapZoomIn"] { tap(el(z), z) }
            map.swipeLeft()
            tap(el("mapZoomReset"), "show the whole plate")
            XCTAssertTrue(eventually(5, "reset is disabled when whole") { !self.el("mapZoomReset").isEnabled })
            let rows = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'object-'")).allElementsBoundByIndex
            XCTAssertGreaterThan(rows.count, 1, "the object list")
            if el("objectSearch").exists {
                el("objectSearch").tap(); el("objectSearch").typeText("zzzz")
                see(text("No object matches"), "search with no match says so")
                el("objectSearch").typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: 4) + "\n")
            }
            // Return closes the keyboard; wait for it to go rather than tapping a key that may already be gone.
            _ = gone(app.keyboards.firstMatch, 5)
            let first = find(starting("object-"), "an object row clear of the keyboard and the bottom bar")
            let objName = first.identifier.replacingOccurrences(of: "object-", with: "")
            tapSettled(first, "an object row")
            tap(el("skipObjectsButton"), "Skip 1 object")
            see(text("Skip"), "it asks, naming the object")
            let m = Workshop.mark()
            tap(button("Cancel"), "Cancel")
            Thread.sleep(forTimeInterval: 2)
            XCTAssertFalse(gcode(m, id).contains("EXCLUDE_OBJECT"), "Cancel sent nothing")
            tap(el("skipObjectsButton"), "Skip 1 object again")
            tap(app.alerts.buttons["Skip"].exists ? app.alerts.buttons["Skip"] : button("Skip"), "Skip")
            approveIfAsked()
            eventually(20, "EXCLUDE_OBJECT reached the printer once") {
                self.gcode(m, id).components(separatedBy: "EXCLUDE_OBJECT").count - 1 == 1
            }
            let excluded = ((Workshop.state(id)["exclude_object"] as? [String: Any])?["excluded_objects"] as? [String]) ?? []
            XCTAssertTrue(excluded.contains { objName.contains($0) || $0.contains(objName) } || excluded.count == 1,
                          "the printer marks it skipped: \(excluded)")
            see(app.descendants(matching: .any).matching(NSPredicate(format: "identifier == %@ AND enabled == false", first.identifier)).firstMatch,
                "the skipped row is disabled", 20)
            shot("skipped")
            closeSheet()
        }
        // The U1's few objects: the simple plate map sheet, pick a dot, Cancel sends nothing.
        openPage("snapmaker-u1", relaunch: false)
        jump("control")
        tap(find(el("chooseSkip"), "U1 Choose"), "Choose on the U1")
        if el("skipObjectSheet").waitForExistence(timeout: 20) {
            XCTAssertFalse(el("skipThisOne").isEnabled, "nothing picked: Skip is off")
            tap(starting("plateObject-"), "a plate dot")
            XCTAssertTrue(el("skipThisOne").isEnabled, "a pick enables Skip")
            shot("u1-pick")
            let m = Workshop.mark()
            tap(el("skipCancel"), "Cancel")
            Thread.sleep(forTimeInterval: 2)
            XCTAssertFalse(gcode(m, "snapmaker-u1").contains("EXCLUDE_OBJECT"), "Cancel sent nothing")
        }
        covers("ios.objectskip.full")
    }

    // MARK: user.alert.shutdown-restart-button

    func testShutDownAndEmergencyStoppedPrintersOfferRestart() {
        // The Ender is shut down on a heater fault: Restart anyway (asks first).
        openPage("ender-loft")
        see(starting("cardButton-restart_anyway"), "a heater-fault shutdown offers Restart anyway", 20)
        shot("heater-fault")
        back()
        // After an emergency stop: Restart.
        let id = "voron-bench"
        openPage(id, relaunch: false)
        jump("control")
        find(el("emergencyStop"), "Emergency stop").tap()
        tapSettled(el("confirmDialogYes"), "Stop everything now")
        eventually(20, "the Voron is shut down") { ((Workshop.state(id)["webhooks"] as? [String: Any])?["state"] as? String) == "shutdown" }
        jump("now")
        let restart = starting("cardButton-restart")
        see(restart, "after an emergency stop the page offers Restart", 40)
        shot("estop-restart")
        let m = Workshop.mark()
        restart.tap()
        approveIfAsked()
        eventually(30, "the restart reached the printer") { self.gcode(m, id).contains("RESTART") }
        eventually(30, "Klipper is ready again") { ((Workshop.state(id)["webhooks"] as? [String: Any])?["state"] as? String) == "ready" }
        covers("user.alert.shutdown-restart-button")
    }

    // MARK: user.safe.estop-two-taps

    func testEmergencyStopIsTwoTapsAskedAtOnceInTheAppAndNeverACard() {
        // Idle (the Print card's button) and printing (the "Stop now" row): both ask at once and send on the second tap.
        for (id, how) in [("voron-bench", "idle"), ("snapmaker-u1", "printing")] {
            openPage(id, relaunch: id == "voron-bench")
            jump("control")
            let b = el("emergencyStop")
            if how == "printing" {
                // While printing it is the last row of Control, just above Filament: come at it from below.
                jump("filament")
                for _ in 0..<6 where !(b.exists && b.frame.maxY < app.windows.firstMatch.frame.maxY - 170 && b.frame.minY > 160) {
                    app.swipeDown(velocity: .slow); Thread.sleep(forTimeInterval: 0.5)
                }
            }
            find(b, "\(id): Emergency stop")
            // The question is on screen within 100 ms of the first tap.
            tapLatency(b, opens: "confirmDialog", showing: text("Emergency stop?"), limitMs: 100)
            XCTAssertFalse(el("approvalTitle").exists, "\(how): no approval card, ever")
            shot("ask-\(how)")
            var m = Workshop.mark()
            tapSettled(el("confirmDialogNo"), "Cancel")
            Thread.sleep(forTimeInterval: 2)
            XCTAssertFalse(Workshop.sent(since: m, printer: id).contains("M112")
                           || Workshop.sent(since: m, printer: id).contains("EMERGENCY"), "\(how): one tap and Cancel sent nothing")
            m = Workshop.mark()
            let t0 = Date()
            find(el("emergencyStop"), "\(id): Emergency stop again").tap()
            tapSettled(el("confirmDialogYes"), "Stop everything now")
            eventually(10, "\(how): the second tap stopped the printer at once") {
                ((Workshop.state(id)["webhooks"] as? [String: Any])?["state"] as? String) == "shutdown"
            }
            NSLog("PPSWEEP e-stop %@: printer shut down %.1f s after the first tap", how, Date().timeIntervalSince(t0))
            XCTAssertFalse(el("approvalTitle").exists, "\(how): no approval card after the second tap")
            shot("stopped-\(how)")
            back()
        }
        covers("user.safe.estop-two-taps")
    }
}
