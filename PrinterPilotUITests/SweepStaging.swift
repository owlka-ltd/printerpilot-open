import XCTest
import UIKit

/// What the sweep can do to the made-up workshop from OUTSIDE the app, beyond reset/state/commands (SweepSupport.swift):
/// stage a camera verdict, make the hub fall silent and come back, and read or change the hub directly (as another phone
/// or the Mac would). Every one is undone by the next `Workshop.reset()`.
extension Workshop {
    /// Reseed WITH one of the workshop's opt-in scenes (tools/workshop/scenarios.py): "recording:<pid>" (50 minutes
    /// already recorded, a second camera), "plate-empty:<pid>" (the same, and the camera shows a bare plate, so the hub's
    /// own plate watch raises the check after about 40 s), "orca-file:library", "calm".
    static func reset(scenario: String) {
        let q = scenario.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? scenario
        let (code, body) = call("POST", "/__reset?scenario=\(q)")
        XCTAssertEqual(code, 200, "reseeding the workshop with \(scenario): " + String(decoding: body, as: UTF8.self))
    }

    /// Klipper on a Klipper fake shuts down by itself mid-print (an MCU fault), via the workshop's own control.
    static func shutDown(_ printer: String) {
        XCTAssertEqual(call("POST", "/__shutdown/\(printer)", timeout: 10).0, 200, "shutting \(printer) down")
    }

    /// A Klipper fake stops answering ("offline"; `on: false` brings it back).
    static func stage(_ printer: String, _ what: String, on: Bool = true) {
        let (code, body) = call(on ? "POST" : "DELETE", "/__stage/\(printer)/\(what)", timeout: 10)
        XCTAssertEqual(code, 200, "staging \(what) on \(printer): " + String(decoding: body, as: UTF8.self))
    }

    /// The hub stops answering (frozen, sockets open: a Mac that went to sleep), or answers again.
    static func freezeHub() { XCTAssertEqual(call("POST", "/__hub/freeze", timeout: 10).0, 200, "freezing the hub") }
    static func thawHub() { XCTAssertEqual(call("POST", "/__hub/thaw", timeout: 10).0, 200, "thawing the hub") }

    /// A request straight to the workshop's hub with its token: (status, JSON body).
    @discardableResult
    static func hub(_ method: String, _ path: String, json: [String: Any]? = nil, timeout: TimeInterval = 30) -> (Int, Any?) {
        guard let url = URL(string: "http://\(hubAddress)\(path)") else { return (0, nil) }
        var req = URLRequest(url: url)
        req.httpMethod = method
        req.timeoutInterval = timeout
        req.setValue("Bearer \(hubToken)", forHTTPHeaderField: "Authorization")
        if let json {
            req.httpBody = try? JSONSerialization.data(withJSONObject: json)
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let sem = DispatchSemaphore(value: 0)
        var out: (Int, Any?) = (0, nil)
        URLSession.shared.dataTask(with: req) { d, r, _ in
            out = ((r as? HTTPURLResponse)?.statusCode ?? 0, d.flatMap { try? JSONSerialization.jsonObject(with: $0) })
            sem.signal()
        }.resume()
        sem.wait()
        return out
    }

    /// A command through the hub, as another phone would send it (`expect_state` is required: the hub refuses a command
    /// sent against a state the sender did not see). Returns the HTTP status.
    @discardableResult
    static func command(_ printer: String, _ action: String, expect: String, args: [String: Any] = [:]) -> Int {
        let (code, body) = hub("POST", "/v1/printers/\(printer)/commands", json: ["action": action, "args": args, "expect_state": expect])
        XCTAssertTrue((200..<300).contains(code), "the hub took \(action) for \(printer): \(code) \(String(describing: body))")
        return code
    }

    /// The hub's view of one printer (`GET /v1/printers/<id>`).
    static func hubPrinter(_ id: String) -> [String: Any] { (hub("GET", "/v1/printers/\(id)").1 as? [String: Any]) ?? [:] }

    /// The text of every command a printer received since `mark` (G-code lines, paths, bodies), upper-cased, one string.
    static func sent(since mark: Int, printer: String) -> String {
        commands(since: mark, printer: printer).map { "\($0)" }.joined(separator: "\n").uppercased()
    }
}

extension SweepCase {
    /// Open one printer's page from the Printers tab (its card, or its needs-you card).
    func openPage(_ id: String, env: [String: String] = [:], relaunch: Bool = true) {
        if relaunch { launch(env: env) }
        tab("Printers")
        // From another printer's page: back to the list first (tapping the selected tab is not guaranteed to pop it).
        let card = app.descendants(matching: .any).matching(NSPredicate(format: "identifier == %@", "printerCard-\(id)")).firstMatch
        // A sheet still sliding away hides the page under it from the tree for a moment: wait for the page or the list.
        if !card.exists { _ = el("printerPageBack").waitForExistence(timeout: 4) }
        for _ in 0..<3 where el("printerPageBack").exists { back(); Thread.sleep(forTimeInterval: 0.8) }
        see(card, "\(id) is on the Printers tab", 60)
        scrollTo(card)
        // Clear of the floating tab bar at the foot and the top bar above (a row under either takes no tap). A measured drag,
        // held at its end so the list does not coast, moves the name to the middle of the screen. A swipe flings by about a
        // screen, which on a tall printing card swung the name from under the tab bar to under the top bar and back, and the tap
        // then landed on the top bar: the app saw no tap at all ("sv08-garage's page opened").
        let screen = app.windows.firstMatch.frame
        for _ in 0..<8 {
            let f = card.frame
            if f.minY >= screen.minY + 150 && f.maxY <= screen.maxY - 190 { break }
            let dy = max(-300, min(300, screen.midY - f.midY))
            let from = app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: screen.midX, dy: screen.midY))
            from.press(forDuration: 0.05, thenDragTo: from.withOffset(CGVector(dx: 0, dy: dy)), withVelocity: .slow,
                       thenHoldForDuration: 0.3)
            Thread.sleep(forTimeInterval: 0.5)
        }
        settle(card)
        // On the printer's name (the left of the row), where a person taps to open it.
        card.coordinate(withNormalizedOffset: CGVector(dx: 0.15, dy: 0.5)).tap()
        if !el("printerPageBack").waitForExistence(timeout: 20) {
            let nav = ((try? String(contentsOfFile: stallLog, encoding: .utf8)) ?? "").split(separator: "\n").filter { $0.contains("printersNav") }
            NSLog("PPSWEEP openPage %@ did not open; app trace: %@", id, nav.suffix(8).joined(separator: " / "))
        }
        see(el("printerPageBack"), "\(id)'s page opened", 5)
    }

    /// The first hittable element with this identifier, or (so the next step fails with a message, never a crash) the
    /// first one at all.
    func hit(_ id: String, _ t: TimeInterval = 15) -> XCUIElement { hittable(id, t) ?? el(id) }

    /// Jump the open page to a section (now, control, filament, more).
    func jump(_ s: String) {
        guard let j = hittable("jump-\(s)", 10) else { XCTFail("the page's \(s) jump button"); return }
        j.tap()
        Thread.sleep(forTimeInterval: 1.0)
    }

    /// Wait for `e` to exist, scrolling down the page (the page is one long scroll).
    @discardableResult
    func find(_ e: XCUIElement, _ why: String, swipes: Int = 10) -> XCUIElement {
        _ = e.waitForExistence(timeout: 6)     // a card that loads after the page appears (reels, files)
        for _ in 0..<swipes {
            if e.exists && e.frame.width > 1 && e.frame.height > 1 && e.isHittable { settle(e); return e }
            app.swipeUp(velocity: .slow)
            Thread.sleep(forTimeInterval: 0.4)
        }
        if !e.exists { shot("MISSING"); dump("MISSING"); XCTFail(why) }
        return e
    }

    /// How many distinct colours (5 bits a channel) an element's picture holds: a photograph has hundreds, line art and text
    /// a few dozen.
    func distinctColours(_ e: XCUIElement) -> Int {
        guard let cg = e.screenshot().image.cgImage else { return 0 }
        let w = cg.width, h = cg.height
        var buf = [UInt8](repeating: 0, count: w * h * 4)
        guard let ctx = CGContext(data: &buf, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                                  space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return 0 }
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        var seen = Set<Int>()
        var i = 0
        while i < buf.count { seen.insert(Int(buf[i] >> 3) << 10 | Int(buf[i + 1] >> 3) << 5 | Int(buf[i + 2] >> 3)); i += 8 }
        return seen.count
    }
    /// The simulator's one-time keyboard tip ("Speed up your typing by sliding your finger…"), if it is up.
    func dismissKeyboardTip() {
        let tip = app.buttons["Continue"]
        if tip.exists, app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH 'Speed up your typing'")).firstMatch.exists { tip.tap() }
    }

    /// What the app's test notification seam logged (RootView.testNotificationAction): scheduled, firing, handled.
    var seamEvents: String {
        ((try? String(contentsOfFile: stallLog, encoding: .utf8)) ?? "").split(separator: "\n")
            .filter { $0.contains("notificationSeam") || $0.contains("\"kind\":\"trace\"") }.joined(separator: " / ")
    }

    /// Tap a control that arrives with an animation (a confirm sliding up, a sheet) or sits further down a list: wait for
    /// it, scroll it into view if it is not reachable, let it come to rest, tap (a tap on a still-moving scroll view only stops it). One
    /// definition for every sweep class (the Printers and Jobs halves each had their own).
    func tapSettled(_ e: XCUIElement, _ why: String, _ t: TimeInterval = 15) {
        see(e, why, t)
        if !e.isHittable { scrollTo(e) }   // a confirm at the foot of the screen is hittable and must not be swiped at
        settle(e)
        e.tap()
    }

    /// Wait until `e` stops moving (a jump or a swipe is still scrolling the page): a tap on a scrolling list only stops
    /// the scroll, as iOS does for a finger, and would be read as the control ignoring the tap.
    func settle(_ e: XCUIElement, timeout: TimeInterval = 3) {
        var last = e.frame
        let deadline = Date().addingTimeInterval(timeout)
        repeat {
            Thread.sleep(forTimeInterval: 0.3)
            let now = e.frame
            if now == last { return }
            last = now
        } while Date() < deadline
    }

    /// Every label on screen, joined: for "does the screen say X anywhere".
    var screenWords: String {
        app.treeLabels(limit: 800).joined(separator: " | ")
    }

    /// Close whatever sheet is on top: its Close/Done button, else a swipe down.
    func closeSheet() {
        let close = app.buttons.matching(NSPredicate(format: "label IN {'Close', 'Done', 'Close settings'} OR identifier == 'Close'")).allElementsBoundByIndex
            .last { $0.frame.width > 1 && app.windows.firstMatch.frame.contains($0.frame) }
        if let close { close.tap() } else { app.swipeDown(velocity: .fast) }
        Thread.sleep(forTimeInterval: 1.0)
    }
}
