import XCTest

/// THE UX SWEEP: every action on every screen, tested on every change by real taps in the simulator, with a screenshot of every
/// screen, against the made-up workshop (tools/madeup_workshop.py: the REAL hub on a throwaway folder with seven fake printers on
/// 127.0.0.1), never a real printer. docs/ACTIONS.md lists the actions; a test calls `covers("<id>")` after the assertions that
/// prove one, and tools/check_actions.py fails the run for any action nobody proved.
///
/// Runs only when `$PP_SWEEP_OUT/.run` exists, which tools/run_sweep.sh writes:
///     tools/run_sweep.sh <simulator id> [SweepPrintersUITests ...]
/// Every test starts from a freshly seeded workshop (POST /__reset), so the order the tests run in does not matter.
enum Workshop {
    /// tools/run_sweep.sh's output folder (`TEST_RUNNER_PP_SWEEP_OUT`), so CI's run and a run by hand never share one.
    static let out = ProcessInfo.processInfo.environment["PP_SWEEP_OUT"] ?? "/tmp/pp-sweep"
    /// The workshop's own folder (hub_address, hub_token, commands.jsonl). tools/drive.sh keeps a separate one.
    static let dir = ProcessInfo.processInfo.environment["PP_WORKSHOP_DIR"] ?? out + "/workshop"
    static var requested: Bool { FileManager.default.fileExists(atPath: out + "/.run") }

    private static func read(_ file: String) -> String {
        ((try? String(contentsOfFile: "\(dir)/\(file)", encoding: .utf8)) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    }
    /// The hub, "127.0.0.1:<port>". Re-read every time: a reset restarts the hub and writes these again.
    static var hubAddress: String { read("hub_address") }
    static var hubToken: String { read("hub_token") }
    /// The workshop's stand-in relay (tools/workshop/fake_relay.py), for the app's pairing-code and account lookups. With
    /// no fake relay it is a dead loopback port (9, discard): a lookup then fails here and NEVER reaches the real relay.
    static var relayURL: String {
        let a = read("relay_address")
        return a.isEmpty ? "http://127.0.0.1:9" : "http://\(a)"
    }
    /// The launch environment every sweep or drive launch carries: the workshop's hub, its relay, and the app's network
    /// fence (UITestNetworkFence: any request off loopback is refused and written to `fenceLog`).
    static func appEnvironment(fenceLog: String) -> [String: String] {
        ["PP_SEED_HUB_ADDRESS": hubAddress, "PP_SEED_HUB_TOKEN": hubToken, "PP_TEST_RELAY_URL": relayURL,
         "PP_TEST_NETWORK_FENCE": fenceLog]
    }
    /// What the app tried to reach off loopback (one JSON line each), from a fence log.
    static func blocked(_ fenceLog: String) -> [String] {
        ((try? String(contentsOfFile: fenceLog, encoding: .utf8)) ?? "").split(separator: "\n").map(String.init)
    }
    /// The control port sits at a fixed distance from the hub's (hub 18095+offset, control 18141+offset).
    static var controlPort: Int? {
        guard let p = hubAddress.split(separator: ":").last.flatMap({ Int($0) }) else { return nil }
        return p - 18095 + 18141
    }

    @discardableResult
    static func call(_ method: String, _ path: String, timeout: TimeInterval = 120) -> (Int, Data) {
        guard let port = controlPort, let url = URL(string: "http://127.0.0.1:\(port)\(path)") else { return (0, Data()) }
        var req = URLRequest(url: url)
        req.httpMethod = method
        req.timeoutInterval = timeout
        let sem = DispatchSemaphore(value: 0)
        var out = (0, Data())
        URLSession.shared.dataTask(with: req) { d, r, _ in
            out = ((r as? HTTPURLResponse)?.statusCode ?? 0, d ?? Data()); sem.signal()
        }.resume()
        sem.wait()
        return out
    }

    /// Throw the workshop's hub data away and seed it again; the fakes go back to their starting states. Synchronous: the
    /// hub is answering again when this returns.
    static func reset() {
        let (code, body) = call("POST", "/__reset")
        XCTAssertEqual(code, 200, "the made-up workshop's control port did not reset it (tools/run_sweep.sh starts it; \(dir)): "
                       + String(decoding: body, as: UTF8.self))
    }

    /// What a fake printer itself holds now (Moonraker objects for a Klipper fake, the MQTT report for the Bambu one).
    static func state(_ printer: String) -> [String: Any] {
        let (_, d) = call("GET", "/__state/\(printer)", timeout: 10)
        return (try? JSONSerialization.jsonObject(with: d) as? [String: Any]) ?? [:]
    }

    /// A Klipper fake's `print_stats.state`: printing, paused, complete, standby, error.
    static func printState(_ printer: String) -> String? {
        (state(printer)["print_stats"] as? [String: Any])?["state"] as? String
    }

    /// Every command the fakes received, oldest first: `{ts, printer, kind, path, line|body, effect}`.
    static func commands() -> [[String: Any]] {
        commandsIn((try? String(contentsOfFile: dir + "/commands.jsonl", encoding: .utf8)) ?? "")
    }
    /// A Bambu "pushall" is the hub ASKING the printer for its status: a read, sent whenever a printer has been quiet for a
    /// few seconds, so it can land between a mark and a "nothing was sent" check. It is left out here, and nothing else is.
    static func commandsIn(_ log: String) -> [[String: Any]] {
        log.split(separator: "\n").compactMap { (try? JSONSerialization.jsonObject(with: Data($0.utf8))) as? [String: Any] }
            .filter { ($0["effect"] as? String) != "pushall" }
    }
    /// A mark to pass to `commands(since:)`.
    static func mark() -> Int { commands().count }
    static func commands(since mark: Int, printer: String? = nil) -> [[String: Any]] {
        commands().dropFirst(mark).filter { printer == nil || ($0["printer"] as? String) == printer }
    }

    /// Record that an action in docs/ACTIONS.md was PROVED (call it after the assertions that prove it).
    static func covered(_ ids: [String], by test: String) {
        let d = out + "/covered"
        try? FileManager.default.createDirectory(atPath: d, withIntermediateDirectories: true)
        for id in ids { FileManager.default.createFile(atPath: "\(d)/\(id)", contents: Data(test.utf8)) }
    }
}

class SweepCase: XCTestCase {
    var app: XCUIApplication!
    /// This test's method name ("testPauseThenResume"): the prefix of its screenshots.
    var testName: String { name.split(separator: " ").last.map { String($0.dropLast()) } ?? "t" }
    /// The app's stall log for this test (`PP_STALL_LOG`): stalls, screen appearances, first frames and touches, all
    /// written from INSIDE the app on this Mac's clock. `tapLatency` reads it.
    var stallLog: String { "\(Workshop.out)/stalls/\(testName).jsonl" }
    /// Everything the app tried to reach OFF this Mac during this test (UITestNetworkFence). Must stay empty.
    var fenceLog: String { "\(Workshop.out)/network/\(testName).jsonl" }

    override func setUpWithError() throws {
        try XCTSkipUnless(Workshop.requested, "UX sweep not requested (tools/run_sweep.sh)")
        continueAfterFailure = false
        XCUIDevice.shared.orientation = .portrait
        app = XCUIApplication()
        try? FileManager.default.removeItem(atPath: fenceLog)
        Workshop.reset()
    }

    override func tearDownWithError() throws {
        app?.terminate()
        // One question is expected and refused: signed out, the connect screen finds any real PrinterPilot Mac on this Wi-Fi and
        // asks who it is. That question carries a random number and nothing else (`HubIdentityCheck`), and the fence stops it.
        let tried = Workshop.blocked(fenceLog).filter { !$0.replacingOccurrences(of: "\\/", with: "/").contains("/v1/lan/identity?nonce=") }
        XCTAssertTrue(tried.isEmpty, "the app tried to leave this Mac (refused by the fence): \(tried.prefix(5))")
    }

    /// Open the app on the workshop's hub, fresh (no state kept from another test).
    ///
    /// `--reduce-motion` is on by default: a scrolling name (MarqueeText, TimelineView(.animation)) redraws every frame
    /// while it is on screen, so the app never goes idle and every XCUITest query waited 60 s for "animations complete"
    /// (two tests sat 35 and 12 minutes). A test that proves the ticker itself passes `tickers: true`.
    func launch(_ extra: [String] = [], env: [String: String] = [:], tickers: Bool = false) {
        app.terminate()
        try? FileManager.default.createDirectory(atPath: Workshop.out + "/stalls", withIntermediateDirectories: true)
        try? FileManager.default.createDirectory(atPath: Workshop.out + "/network", withIntermediateDirectories: true)
        try? FileManager.default.removeItem(atPath: stallLog)
        let still = tickers || extra.contains("--reduce-motion") ? [] : ["--reduce-motion"]
        app.launchArguments = ["--uitesting", "--seed-live-hub", "--reset-ui-state"] + still + extra
        app.launchEnvironment = Workshop.appEnvironment(fenceLog: fenceLog)
            .merging(["PP_STALL_LOG": stallLog]) { _, b in b }.merging(env) { _, b in b }
        // The first launch on a simulator that has only just booted can be killed by iOS for taking too long to load, or arrive
        // without its arguments and environment (the app then runs on its built-in sample data). The app writes `stallLog` as
        // soon as it has them, so: tabs and that file, or launch again, three times at most.
        for attempt in 1...3 {
            app.launch()
            let up = app.tabBars.firstMatch.waitForExistence(timeout: 60)
            for _ in 0..<20 where up && !FileManager.default.fileExists(atPath: stallLog) { Thread.sleep(forTimeInterval: 0.25) }
            if up && FileManager.default.fileExists(atPath: stallLog) { return }
            print("PPSWEEP launch: attempt \(attempt): tabs \(up), launch environment \(FileManager.default.fileExists(atPath: stallLog))")
            if attempt < 3 { app.terminate() }
        }
        shot("MISSING"); dump("MISSING")
        XCTFail("the app launched to its tabs, with its launch environment")
    }

    // MARK: Finding things

    func el(_ id: String) -> XCUIElement { app.descendants(matching: .any).matching(identifier: id).firstMatch }
    func starting(_ p: String) -> XCUIElement {
        app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH %@", p)).firstMatch
    }
    func text(_ s: String) -> XCUIElement {
        app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS[c] %@", s)).firstMatch
    }
    /// `s` inside the element `within` (a card, a row).
    func text(_ s: String, in within: XCUIElement) -> XCUIElement {
        within.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS[c] %@", s)).firstMatch
    }
    func button(_ label: String) -> XCUIElement {
        app.buttons.matching(NSPredicate(format: "label ==[c] %@", label)).firstMatch
    }
    /// The first HITTABLE match: some identifiers (the print bar's barPause) are on more than one screen of the stack.
    func hittable(_ id: String, _ t: TimeInterval = 15) -> XCUIElement? {
        let deadline = Date().addingTimeInterval(t)
        repeat {
            if let e = app.descendants(matching: .any).matching(identifier: id).allElementsBoundByIndex.first(where: { $0.exists && $0.isHittable }) {
                return e
            }
            Thread.sleep(forTimeInterval: 0.5)
        } while Date() < deadline
        return nil
    }

    // MARK: Evidence

    /// A screenshot of this step: kept in the test result AND written to $PP_SWEEP_OUT/shots/<test>-<step>.png (the CI
    /// artifact and the screenshot pack, tools/screens_pdf.py).
    func shot(_ step: String) {
        let s = XCUIScreen.main.screenshot()
        let a = XCTAttachment(screenshot: s); a.name = step; a.lifetime = .keepAlways; add(a)
        let dir = Workshop.out + "/shots"
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        try? s.pngRepresentation.write(to: URL(fileURLWithPath: "\(dir)/\(testName)-\(step).png"))
    }

    /// Record that an action in docs/ACTIONS.md was PROVED: call it after the assertions that prove it.
    func covers(_ ids: String...) { Workshop.covered(ids, by: name) }
    func covers(_ ids: [String]) { Workshop.covered(ids, by: name) }

    /// The accessibility tree, for working out what is on a screen: $PP_SWEEP_OUT/trees/<test>-<step>.txt.
    func dump(_ step: String) {
        let dir = Workshop.out + "/trees"
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        try? app.debugDescription.write(toFile: "\(dir)/\(testName)-\(step).txt", atomically: true, encoding: .utf8)
    }

    // MARK: Doing things

    @discardableResult
    func see(_ e: XCUIElement, _ why: String, _ t: TimeInterval = 15) -> XCUIElement {
        if !e.waitForExistence(timeout: t) {
            shot("MISSING"); dump("MISSING")
            XCTFail(why)
        }
        return e
    }
    func gone(_ e: XCUIElement, _ t: TimeInterval = 10) -> Bool {
        let p = expectation(for: NSPredicate(format: "exists == false"), evaluatedWith: e)
        return XCTWaiter.wait(for: [p], timeout: t) == .completed
    }
    /// Scroll until `e` sits inside the screen, clear of the tab bar and anything pinned at the foot.
    ///
    /// A control that does NOT MOVE when swiped is pinned (the tab bar, the header's bell and gear, a sheet's Close, a bar
    /// pinned at the foot) or its list is at the end: no swipe can bring it further in, so after two swipes that left it
    /// where it was this stops. It used to swipe all `tries` times first: every tap on a tab, the bell or Close cost 12
    /// slow swipes (25-30 s), about 1,100 swipes in one iPhone shard, and the three shards ran into their 150-minute
    /// cut-off every night without finishing.
    func scrollTo(_ e: XCUIElement, tries: Int = 12) {
        let screen = app.windows.firstMatch.frame
        var lastY: CGFloat? = nil
        var stuck = 0
        for _ in 0..<tries {
            // Judged by the centre (where a tap lands): a card taller than the screen can never be wholly on it, and
            // demanding that made this swipe back and forth with the list still coasting when the tap came.
            // Clear of the floating title bar too (about 150 pt tall): XCUITest calls a control under it hittable.
            // A small control is clear of it once its TOP is below 150: judged by its centre alone, a 3D view button 23 pt clear
            // of the bar was swiped at, and that swipe opened the row under it instead.
            // No size yet means it is still being laid out: asking XCUITest whether THAT can be tapped fails the test.
            let f: CGRect? = e.exists && !e.frame.isEmpty ? e.frame : nil
            let y = f?.midY
            let underBar = f.map { $0.midY < screen.minY + 190 && $0.minY < screen.minY + 150 } ?? false
            if let y, e.isHittable, !underBar, y < screen.maxY - 180 { return }
            if let y, let lastY, abs(y - lastY) < 1 {
                stuck += 1
                if stuck >= 2, e.isHittable { return }
            } else {
                stuck = 0
            }
            lastY = y
            if underBar { app.swipeDown(velocity: .slow) } else { app.swipeUp(velocity: .slow) }
            Thread.sleep(forTimeInterval: 0.4)
        }
    }
    /// Scroll until `e` EXISTS: the Printers list is lazy, so a card out of view is not in the tree at all until scrolled
    /// back to. Looks down first, then up. Returns whether it was found.
    @discardableResult
    /// SLOW swipes: a normal swipe flings past more than a screen, and a lazy list only builds what is on screen, so a card
    /// could be skipped between two looks.
    ///
    /// At most `within` seconds of swiping (default 180): a swipe normally takes 2-3 s, but on a screen that never goes
    /// idle each one waits 60 s for "animations complete", and the 120 swipes then took 76 minutes looking for a button
    /// that was not coming (testFolderRowButtonsContextMenuAndSwipeTrash).
    func reveal(_ e: XCUIElement, swipes: Int = 40, within: TimeInterval = 180) -> Bool {
        if e.waitForExistence(timeout: 3) { return true }
        let deadline = Date().addingTimeInterval(within)
        for _ in 0..<swipes where Date() < deadline { app.swipeUp(velocity: .slow); if e.waitForExistence(timeout: 0.7) { return true } }
        for _ in 0..<(swipes * 2) where Date() < deadline { app.swipeDown(velocity: .slow); if e.waitForExistence(timeout: 0.7) { return true } }
        return false
    }
    /// Scrolls to `e`, then taps it. NOT for a button in a question, a menu or a full-screen picture: the scrolling swipe closes
    /// those before the tap lands. Use `tapWhereItIs`.
    func tap(_ e: XCUIElement, _ why: String, _ t: TimeInterval = 15) {
        reveal(e)
        see(e, why, t)
        scrollTo(e)
        e.tap()
    }
    /// Taps `e` without moving the page.
    func tapWhereItIs(_ e: XCUIElement, _ why: String, _ t: TimeInterval = 15) { see(e, why, t).tap() }
    func back() {
        let own = el("printerPageBack")
        if own.exists, own.isHittable { own.tap(); return }
        if own.exists {      // on screen but XCUITest says not hittable: a real touch at its place decides
            NSLog("PPSWEEP back: printerPageBack exists and is not hittable")
            own.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
            return
        }
        let nb = app.navigationBars.buttons.firstMatch
        if nb.exists { nb.tap() } else { app.swipeRight() }
    }
    /// The tab bar is pinned: its buttons are never scrolled to (`scrollTo` swiped the screen 12 times for each one).
    func tab(_ label: String) {
        let b = app.tabBars.buttons[label]
        see(b, "the \(label) tab")
        b.tap()
    }

    /// Wait until `ok` holds (polling, off the app: for the fakes and the hub, not for the screen).
    @discardableResult
    func eventually(_ t: TimeInterval = 20, _ why: String, _ ok: () -> Bool) -> Bool {
        let deadline = Date().addingTimeInterval(t)
        while Date() < deadline { if ok() { return true }; Thread.sleep(forTimeInterval: 0.5) }
        XCTFail(why)
        return false
    }

    // MARK: Tap latency

    struct Latency {
        /// Measured INSIDE the app: the finger lifting (UIKit runs a button's action on touch up) to the first display
        /// refresh after the destination screen appeared. nil if the app never logged both.
        let inAppMs: Double?
        /// Touch up to the screen's `onAppear` (SwiftUI built it), inside the app. Always <= inAppMs.
        let appearMs: Double?
        /// From this test's tap to `waitForExistence` seeing the destination element. Includes XCUITest's own event synthesis,
        /// its wait for the app to go idle and accessibility snapshot polling (measured: about 2 s), so it is reported for
        /// context and never held to 100 ms.
        let fromTestMs: Double
    }

    /// Tap `e`, which should open the screen `screen` (the name its `.stallProbe(...)` gives it), and measure how long the
    /// app took to answer. The in-app number is what is held to `limitMs` (nil: measure only); see `Latency`.
    ///
    /// NOTHING QUERIES THE APP INSIDE THE MEASURED WINDOW. Every XCUITest query takes an accessibility snapshot ON THE APP'S
    /// MAIN THREAD (see ResponsivenessTourUITests), so a query between the tap and the frame would be a stall the test caused
    /// and charged to the app. So: find the control and its position first, wait `settle` with no queries, tap by screen
    /// coordinate, then read only the app's log file until the frame is in it, and only then look at the screen.
    @discardableResult
    func tapLatency(_ e: XCUIElement, opens screen: String, showing expect: XCUIElement, limitMs: Double? = 100,
                    settle: TimeInterval = 1.5, file: StaticString = #filePath, line: UInt = #line) -> Latency {
        reveal(e)
        see(e, "the thing to tap is on screen")
        scrollTo(e)
        Thread.sleep(forTimeInterval: 1)              // let any scroll stop coasting before reading where it is
        let f = e.frame
        let point = app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: f.midX, dy: f.midY))
        Thread.sleep(forTimeInterval: settle)
        let t0 = Date().timeIntervalSince1970
        point.tap()
        var up: Double?, appear: Double?, frame: Double?
        let deadline = Date().addingTimeInterval(8)
        while Date() < deadline && frame == nil {
            (up, appear, frame) = Self.latencyEvents(stallLog, screen: screen, after: t0)
            if frame == nil { Thread.sleep(forTimeInterval: 0.05) }
        }
        let found = expect.waitForExistence(timeout: 20)
        let fromTest = (Date().timeIntervalSince1970 - t0) * 1000
        if !found { shot("MISSING-\(screen)"); dump("MISSING-\(screen)") }
        XCTAssertTrue(found, "tapping opened \(screen) (tapped at \(Int(f.midX)),\(Int(f.midY)) of \(e.identifier))", file: file, line: line)
        let r = Latency(inAppMs: up.flatMap { u in frame.map { ($0 - u) * 1000 } },
                        appearMs: up.flatMap { u in appear.map { ($0 - u) * 1000 } }, fromTestMs: fromTest)
        let line1 = String(format: "tap latency %@: in app %@ ms (appear %@ ms), from the test %.0f ms", screen,
                           r.inAppMs.map { String(format: "%.0f", $0) } ?? "?", r.appearMs.map { String(format: "%.0f", $0) } ?? "?", r.fromTestMs)
        NSLog("PPSWEEP %@", line1)
        let rec = ["test": testName, "screen": screen, "in_app_ms": r.inAppMs as Any, "appear_ms": r.appearMs as Any,
                   "from_test_ms": r.fromTestMs] as [String: Any]
        if let d = try? JSONSerialization.data(withJSONObject: rec), let h = FileHandle(forWritingAtPath: Workshop.out + "/latency.jsonl")
            ?? { FileManager.default.createFile(atPath: Workshop.out + "/latency.jsonl", contents: nil)
                 return FileHandle(forWritingAtPath: Workshop.out + "/latency.jsonl") }() {
            h.seekToEndOfFile(); h.write(d + Data([0x0A])); try? h.close()
        }
        let a = XCTAttachment(string: line1); a.name = "latency-\(screen)"; a.lifetime = .keepAlways; add(a)
        if let limitMs {
            if let ms = r.inAppMs {
                XCTAssertLessThanOrEqual(ms, limitMs, "\(screen) answered the tap in \(Int(ms)) ms (limit \(Int(limitMs)))",
                                         file: file, line: line)
            } else {
                XCTFail("could not measure the tap into \(screen): the app logged no touch-up and first frame after it "
                        + "(\(stallLog)); is the screen marked with .stallProbe(\"\(screen)\")?", file: file, line: line)
            }
        }
        return r
    }

    /// From the app's stall log: the first touch "up" at or after `after`, then that screen's first "appear" and "frame"
    /// after the touch. Pure, apart from reading the file.
    static func latencyEvents(_ path: String, screen: String, after: Double) -> (up: Double?, appear: Double?, frame: Double?) {
        guard let text = try? String(contentsOfFile: path, encoding: .utf8) else { return (nil, nil, nil) }
        var up: Double?, appear: Double?, frame: Double?
        for l in text.split(separator: "\n") {
            guard let o = (try? JSONSerialization.jsonObject(with: Data(l.utf8))) as? [String: Any], let t = o["t"] as? Double else { continue }
            if up == nil {
                if o["kind"] as? String == "touch", o["phase"] as? String == "up", t >= after { up = t }
                continue
            }
            guard o["kind"] as? String == "screen", o["screen"] as? String == screen, t >= up! else { continue }
            if o["event"] as? String == "appear", appear == nil { appear = t }
            if o["event"] as? String == "frame", frame == nil { frame = t }
        }
        return (up, appear, frame)
    }
}

extension XCUIElement {
    /// The labels of everything under this element (not the element itself), in tree order, read from ONE snapshot.
    ///
    /// `descendants(matching: .any).allElementsBoundByIndex.map(\.label)` resolves every element with its own query, about
    /// 0.15 s each on the Mac mini: a printer page's 280 elements took over 40 s, and when the screen changed part-way (a
    /// live printer card) the list shrank under it and the test failed on "No matches found for Element at index 284". A
    /// snapshot is one round trip and is self-consistent. If it cannot be taken, the old way is used.
    func treeLabels(types: Set<XCUIElement.ElementType>? = nil, limit: Int = 800) -> [String] {
        guard let root = try? snapshot() else {
            let found = types.map { ts in ts.flatMap { descendants(matching: $0).allElementsBoundByIndex } }
                ?? descendants(matching: .any).allElementsBoundByIndex
            return found.prefix(limit).compactMap { $0.exists ? $0.label : nil }
        }
        var out: [String] = []
        var stack = Array(root.children.reversed())
        while let s = stack.popLast(), out.count < limit {
            if types == nil || types!.contains(s.elementType) { out.append(s.label) }
            stack.append(contentsOf: s.children.reversed())
        }
        return out
    }
}
