import XCTest

/// Drive the app by a written script, for the "real maker" check: an agent that did not build the app uses it the way a
/// maker would, against the made-up workshop, and looks at what it sees. tools/drive.sh writes the script and runs this.
///
/// $PP_DRIVE_DIR/script.json (default /tmp/pp-drive): a list of steps, each one of
///   {"launch": true, "tab": "Printers"?}   (re)open the app on the workshop's hub, optionally on a tab (by its label)
///   {"tab": "Library"}       tap a tab by its label
///   {"tap": "words"}         tap the first hittable thing on screen whose label contains the words (buttons first)
///   {"tapId": "identifier"}  tap by accessibility identifier (the first hittable one)
///   {"type": "text"}         type into whatever has the keyboard ("\n" is Return)
///   {"swipe": "up"|"down"|"left"|"right", "on": "words"?}   swipe the screen, or the thing with those words
///   {"back": true}           go back one screen
///   {"wait": seconds}
///   {"reset": true}          throw the workshop's state away and seed it fresh (the app should be relaunched after)
///   {"state": "printer id"}  write what that fake printer holds now to the log (print_stats.state for Klipper)
/// Human-like steps (the real-data bug hunt, tools/realdata_sandbox.sh):
///   {"launch": true, "keep": true}   relaunch WITHOUT --reset-ui-state (what the app remembered stays)
///   {"launch": true, "textSize": "AccessibilityL"}   relaunch at that Dynamic Type size (UICTContentSizeCategory<size>)
///   {"tapXY": [0.5, 0.3]}    tap a point of the window (0-1 each way): "tap off the keyboard", an empty area
///   {"longpress": "words"}   press and hold the thing with those words
///   {"background": seconds}  send the app to the Home Screen, wait, and bring it back
///   {"burst": n, "every": s} n screenshots s seconds apart, no tap (jumps and jank while something streams or loads)
///   {"control": "POST /__hub/down"}  call the workshop's control port (stop or start the hub: the error states)
///   {"scroll": "up"|"down", "times": n}   n slow drags of the window (a person scrolling, not a flick)
///   {"shot": "name"}         just a screenshot
/// After every step: $PP_DRIVE_DIR/out/<NN>-<step>.png and .txt (what is on screen, as words, with identifiers). A step that
/// cannot be done is written to out/log.txt and the script carries on: it reports, it does not judge.
@MainActor
final class DriveUITests: XCTestCase {
    let dir = ProcessInfo.processInfo.environment["PP_DRIVE_DIR"] ?? "/tmp/pp-drive"
    var app: XCUIApplication!
    var n = 0

    func log(_ s: String) {
        let url = URL(fileURLWithPath: dir + "/out/log.txt")
        let line = s + "\n"
        if let h = try? FileHandle(forWritingTo: url) { h.seekToEndOfFile(); h.write(Data(line.utf8)); try? h.close() }
        else { try? line.write(to: url, atomically: true, encoding: .utf8) }
    }

    func record(_ what: String) {
        n += 1
        Thread.sleep(forTimeInterval: 1)
        let safe = String(what.prefix(40)).replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: " ", with: "_")
        let base = String(format: "%@/out/%02d-%@", dir, n, safe)
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: base + ".png"))
        // ONE snapshot of the whole screen (querying element by element costs a round trip each).
        var lines: [String] = []
        let screen = app.windows.firstMatch.frame
        func walk(_ e: XCUIElementSnapshot) {
            if (!e.label.isEmpty || !e.identifier.isEmpty), e.frame.intersects(screen), e.frame.width > 1, e.frame.height > 1 {
                let kind: String
                switch e.elementType {
                case .button: kind = "button"
                case .staticText: kind = "text"
                case .textField, .secureTextField, .textView: kind = "field"
                case .switch, .toggle: kind = "switch"
                case .slider: kind = "slider"
                case .cell: kind = "row"
                default: kind = "other"
                }
                if !e.label.isEmpty || kind != "other" {
                    lines.append("[\(kind)] \(e.label)" + (e.identifier.isEmpty ? "" : "  #\(e.identifier)"))
                }
            }
            for c in e.children { walk(c) }
        }
        if let snap = try? app.snapshot() { walk(snap) }
        try? lines.joined(separator: "\n").write(toFile: base + ".txt", atomically: true, encoding: .utf8)
    }

    func find(_ words: String) -> XCUIElement? {
        for q in [app.buttons, app.cells, app.staticTexts, app.descendants(matching: .any)] {
            let all = q.matching(NSPredicate(format: "label CONTAINS[c] %@", words)).allElementsBoundByIndex
            if let e = all.first(where: { $0.exists && $0.isHittable }) { return e }
        }
        return nil
    }

    func launch(tab: String?, keep: Bool = false, textSize: String? = nil) {
        app.terminate()
        app.launchArguments = ["--uitesting", "--seed-live-hub"] + (keep ? [] : ["--reset-ui-state"])
            + (textSize.map { ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategory\($0)"] } ?? [])
        app.launchEnvironment = Workshop.appEnvironment(fenceLog: dir + "/out/blocked_network.jsonl")
        let t0 = Date()
        app.launch()
        _ = app.tabBars.firstMatch.waitForExistence(timeout: 60)
        log("launch: \(String(format: "%.1f", Date().timeIntervalSince(t0)))s to the tabs (hub \(Workshop.hubAddress))")
        if let tab { tapTab(tab) }
        Thread.sleep(forTimeInterval: 3)
    }

    func tapTab(_ label: String) {
        let b = app.tabBars.buttons[label]
        if b.waitForExistence(timeout: 10) { b.tap(); log("tab \(label)") } else { log("NOT FOUND: tab \(label)") }
    }

    func testDrive() throws {
        let path = dir + "/script.json"
        try XCTSkipUnless(FileManager.default.fileExists(atPath: path), "no drive script")
        continueAfterFailure = true
        let steps = (try JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: path)))) as? [[String: Any]] ?? []
        try? FileManager.default.createDirectory(atPath: dir + "/out", withIntermediateDirectories: true)
        app = XCUIApplication()
        XCUIDevice.shared.orientation = .portrait
        for s in steps { step(s) }
        let tried = Workshop.blocked(dir + "/out/blocked_network.jsonl")
        log(tried.isEmpty ? "network: nothing left this Mac" : "NETWORK: the app tried to leave this Mac (refused): \(tried)")
    }

    /// One step of a drive script (see the list at the top of this file).
    func step(_ s: [String: Any]) {
        if s["reset"] != nil { Workshop.reset(); log("reset"); return }
        if let p = s["state"] as? String {
            log("state \(p): \(Workshop.printState(p) ?? "?") \(String(describing: Workshop.state(p)).prefix(400))"); return
        }
        if s["launch"] != nil {
            launch(tab: s["tab"] as? String, keep: s["keep"] != nil, textSize: s["textSize"] as? String)
            record("launch"); return
        }
        if let xy = s["tapXY"] as? [Double], xy.count == 2 {
            app.windows.firstMatch.coordinate(withNormalizedOffset: CGVector(dx: xy[0], dy: xy[1])).tap()
            log("tapXY \(xy)"); record("tapXY"); return
        }
        if let w = s["longpress"] as? String {
            if let e = find(w) { e.press(forDuration: 1.2); log("longpress '\(w)'") } else { log("NOT FOUND: longpress '\(w)'") }
            record("longpress-\(w)"); return
        }
        if let b = (s["background"] as? Double) ?? (s["background"] as? Int).map(Double.init) {
            XCUIDevice.shared.press(.home); Thread.sleep(forTimeInterval: b); app.activate()
            log("background \(b)s and back"); record("back-from-background"); return
        }
        if let k = s["burst"] as? Int {
            let every = (s["every"] as? Double) ?? 0.4
            for i in 0..<k {
                n += 1
                let base = String(format: "%@/out/%02d-burst%02d", dir, n, i)
                try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: base + ".png"))
                Thread.sleep(forTimeInterval: every)
            }
            log("burst \(k) x \(every)s"); return
        }
        if let c = s["control"] as? String {
            let parts = c.split(separator: " ", maxSplits: 1).map(String.init)
            let (code, body) = Workshop.call(parts.first ?? "POST", parts.count > 1 ? parts[1] : "/")
            log("control \(c): \(code) \(String(decoding: body.prefix(200), as: UTF8.self))"); record("control"); return
        }
        if let d = s["scroll"] as? String {
            let w = app.windows.firstMatch
            let (a, b) = d == "up" ? (0.35, 0.75) : (0.75, 0.35)     // "down" = see further down the page
            for _ in 0..<((s["times"] as? Int) ?? 1) {
                w.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: a))
                    .press(forDuration: 0.05, thenDragTo: w.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: b)),
                           withVelocity: .slow, thenHoldForDuration: 0.2)
            }
            log("scroll \(d)"); record("scroll-\(d)"); return
        }
        if let nm = s["shot"] as? String { record("shot-\(nm)"); return }
        if let t = s["tab"] as? String { tapTab(t); record("tab-\(t)"); return }
        if let w = s["tap"] as? String {
            let t0 = Date()
            var e = find(w)
            while e == nil && Date().timeIntervalSince(t0) < 8 { Thread.sleep(forTimeInterval: 1); e = find(w) }
            if let e { e.tap(); log("tap '\(w)'") } else { log("NOT FOUND: tap '\(w)'") }
            record("tap-\(w)"); return
        }
        if let i = s["tapId"] as? String {
            let q = app.descendants(matching: .any).matching(identifier: i)
            _ = q.firstMatch.waitForExistence(timeout: 8)
            if let e = q.allElementsBoundByIndex.first(where: { $0.exists && $0.isHittable }) ?? (q.firstMatch.exists ? q.firstMatch : nil) {
                // {"tapId": "...", "dx": 0.35, "dy": 0.25}: tap that point of the element (a row's title side, clear of its picture).
                if let dx = s["dx"] as? Double, let dy = s["dy"] as? Double {
                    e.coordinate(withNormalizedOffset: CGVector(dx: dx, dy: dy)).tap(); log("tapId \(i) at \(dx),\(dy)")
                } else { e.tap(); log("tapId \(i)") }
            } else { log("NOT FOUND: tapId \(i)") }
            record("tapId-\(i)"); return
        }
        if let t = s["type"] as? String { app.typeText(t); log("type '\(t)'"); record("type"); return }
        if let d = s["swipe"] as? String {
            let target: XCUIElement = (s["on"] as? String).flatMap { find($0) } ?? app.windows.firstMatch
            switch d { case "up": target.swipeUp(); case "down": target.swipeDown(); case "left": target.swipeLeft(); default: target.swipeRight() }
            log("swipe \(d)" + ((s["on"] as? String).map { " on '\($0)'" } ?? "")); record("swipe-\(d)"); return
        }
        if s["back"] != nil {
            let pb = app.descendants(matching: .any)["printerPageBack"]
            if pb.exists && pb.isHittable { pb.tap() }
            else if app.navigationBars.buttons.firstMatch.exists { app.navigationBars.buttons.firstMatch.tap() }
            else { app.swipeRight() }
            log("back"); record("back"); return
        }
        if let w = (s["wait"] as? Double) ?? (s["wait"] as? Int).map(Double.init) {
            Thread.sleep(forTimeInterval: w); record("wait"); return
        }
        log("UNKNOWN STEP \(s)")
    }

    /// INTERACTIVE driving (tools/drive.sh --interactive): the app stays up and steps arrive one batch at a time, so an agent
    /// can look at each screen before choosing the next tap. A batch is $PP_DRIVE_DIR/cmd.json (a list of steps, as a
    /// script); it is renamed to cmd.taken, run, and $PP_DRIVE_DIR/cmd.done is written with the log lines it produced.
    /// {"quit": true} ends the session; so does PP_DRIVE_IDLE_S (default 1200) seconds without a batch.
    func testInteractive() throws {
        let cmd = dir + "/cmd.json"
        try XCTSkipUnless(FileManager.default.fileExists(atPath: dir + "/interactive"), "not an interactive drive")
        continueAfterFailure = true
        try? FileManager.default.createDirectory(atPath: dir + "/out", withIntermediateDirectories: true)
        app = XCUIApplication()
        XCUIDevice.shared.orientation = .portrait
        let idle = Double(ProcessInfo.processInfo.environment["PP_DRIVE_IDLE_S"] ?? "") ?? 1200
        var last = Date()
        while Date().timeIntervalSince(last) < idle {
            guard FileManager.default.fileExists(atPath: cmd) else { Thread.sleep(forTimeInterval: 0.5); continue }
            try? FileManager.default.removeItem(atPath: dir + "/cmd.taken")
            try? FileManager.default.moveItem(atPath: cmd, toPath: dir + "/cmd.taken")
            let steps = ((try? JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: dir + "/cmd.taken"))))
                         as? [[String: Any]]) ?? []
            let before = (try? String(contentsOfFile: dir + "/out/log.txt", encoding: .utf8)) ?? ""
            var quit = false
            for s in steps { if s["quit"] != nil { quit = true; break }; step(s) }
            let after = (try? String(contentsOfFile: dir + "/out/log.txt", encoding: .utf8)) ?? ""
            try? String(after.dropFirst(before.count)).write(toFile: dir + "/cmd.done", atomically: true, encoding: .utf8)
            last = Date()
            if quit { break }
        }
    }
}
