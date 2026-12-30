import XCTest

/// Helpers shared by the Jobs, Queue, Chat, Settings and Pairing sweep classes (kept out of SweepSupport.swift so the
/// harness file stays the harness author's).
///
/// The HUB ITSELF is the second witness: where a tap is meant to change something on the hub (a setting, a queue, a chat
/// message), the test reads the hub's own API with the workshop's token, never the app's idea of it.
enum Hub {
    /// One request to the workshop's real hub. Returns (status, decoded JSON or nil, raw body).
    @discardableResult
    static func call(_ method: String, _ path: String, json: Any? = nil, timeout: TimeInterval = 30) -> (Int, Any?, Data) {
        guard let url = URL(string: "http://\(Workshop.hubAddress)\(path)") else { return (0, nil, Data()) }
        var req = URLRequest(url: url)
        req.httpMethod = method
        req.timeoutInterval = timeout
        req.setValue("Bearer \(Workshop.hubToken)", forHTTPHeaderField: "Authorization")
        if let json {
            req.httpBody = try? JSONSerialization.data(withJSONObject: json)
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let sem = DispatchSemaphore(value: 0)
        var out: (Int, Any?, Data) = (0, nil, Data())
        URLSession.shared.dataTask(with: req) { d, r, _ in
            let data = d ?? Data()
            out = ((r as? HTTPURLResponse)?.statusCode ?? 0, try? JSONSerialization.jsonObject(with: data), data)
            sem.signal()
        }.resume()
        sem.wait()
        return out
    }
    static func get(_ path: String) -> Any? { call("GET", path).1 }
    static func dict(_ path: String) -> [String: Any] { (get(path) as? [String: Any]) ?? [:] }

    /// The hub's queue entries, in order: `[{id, name, target_printer, ...}]`.
    static func queue() -> [[String: Any]] {
        let d = get("/v1/queue")
        if let a = d as? [[String: Any]] { return a }
        if let o = d as? [String: Any] {
            for k in ["entries", "queue", "jobs", "items"] { if let a = o[k] as? [[String: Any]] { return a } }
        }
        return []
    }

    /// A printer's recorded prints (`GET /v1/printers/<id>/prints`), newest first, whichever shape the hub answers in.
    static func prints(_ pid: String) -> [[String: Any]] {
        let d = get("/v1/printers/\(pid)/prints")
        return (d as? [[String: Any]]) ?? ((d as? [String: Any])?["prints"] as? [[String: Any]]) ?? []
    }

    /// A file in the hub's PrinterPilot folder (the Library) whose name contains `s`: its full path, for `POST /v1/queue`.
    static func libraryFile(_ s: String) -> String {
        let dir = Workshop.dir + "/hub/folder"
        let name = ((try? FileManager.default.contentsOfDirectory(atPath: dir)) ?? []).sorted()
            .first { $0.localizedCaseInsensitiveContains(s) } ?? "?"
        return dir + "/" + name
    }

    /// Ids the workshop seed wrote down for the sweep (tools/workshop/seed_jobs.py): `$PP_WORKSHOP_DIR/seeded_jobs.json`.
    static func seeded(_ key: String) -> String? {
        guard let d = try? Data(contentsOf: URL(fileURLWithPath: Workshop.dir + "/seeded_jobs.json")),
              let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else { return nil }
        return o[key].map { "\($0)" }
    }
}

/// The workshop's control port with a JSON body (`POST /__owlka/task`, `/__hub/down`, `/__hub/up`, ...).
enum Control {
    @discardableResult
    static func post(_ path: String, _ json: [String: Any] = [:], timeout: TimeInterval = 120) -> (Int, Any?) {
        guard let port = Workshop.controlPort, let url = URL(string: "http://127.0.0.1:\(port)\(path)") else { return (0, nil) }
        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.timeoutInterval = timeout
        req.httpBody = try? JSONSerialization.data(withJSONObject: json)
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let sem = DispatchSemaphore(value: 0)
        var out: (Int, Any?) = (0, nil)
        URLSession.shared.dataTask(with: req) { d, r, _ in
            out = ((r as? HTTPURLResponse)?.statusCode ?? 0, d.flatMap { try? JSONSerialization.jsonObject(with: $0) }); sem.signal()
        }.resume()
        sem.wait()
        return out
    }
}

extension SweepCase {
    /// A hub address nothing answers on (the discard port): the app is "connected" to a hub that is not there.
    static let deadHub = "127.0.0.1:9"

    /// Launch with the app pointed at a hub that does not answer (everything else as `launch`).
    func launchWithHubDown(_ extra: [String] = []) {
        app.terminate()
        app.launchArguments = ["--uitesting", "--seed-live-hub", "--reset-ui-state", "--reduce-motion"] + extra
        app.launchEnvironment = Workshop.appEnvironment(fenceLog: fenceLog)
            .merging(["PP_SEED_HUB_ADDRESS": Self.deadHub, "PP_STALL_LOG": stallLog]) { _, b in b }
        app.launch()
        see(app.tabBars.firstMatch, "the app launched to its tabs", 60)
    }

    /// iOS's own permission alerts (notifications, photos, camera) are drawn by SpringBoard, not the app: answer them.
    func allowSystemAlert(_ t: TimeInterval = 4) {
        let sb = XCUIApplication(bundleIdentifier: "com.apple.springboard")
        for label in ["Allow", "Allow Full Access", "OK", "Allow Access to All Photos"] {
            let b = sb.buttons[label]
            if b.waitForExistence(timeout: label == "Allow" ? t : 0.5) { b.tap(); return }
        }
    }

    /// Every label on screen, joined: for "this screen never says X" checks.
    /// Whether any element on screen says `s` (label or value, any case). ONE targeted query: reading the whole tree's
    /// description timed out on the Chat screen.
    func says(_ s: String) -> Bool {
        app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS[c] %@ OR value CONTAINS[c] %@", s, s)).count > 0
    }
    /// Every row's words, for a regex over the screen (`says` is the cheap check for one phrase).
    func visibleWords() -> String {
        (app.treeLabels(types: [.staticText]) + app.treeLabels(types: [.button])).prefix(400).joined(separator: " | ")
    }

    func allText(_ e: XCUIElement) -> String { e.exists ? e.debugDescription : "" }

    /// Open Settings from the top bar of whatever tab is showing.
    func openSettings() {
        tap(hittable("settingsButton") ?? el("settingsButton"), "the settings button in the top bar")
        see(el("deleteAccountButton"), "Settings opened", 20)
    }

    /// Open a printer's page from the Printers tab. The middle of a printing card is its camera tile, so: the card's
    /// Controls row when it has one (lands on Control), else the card's name corner.
    func openPrinterPage(_ id: String) {
        let card = el("printerCard-\(id)")
        see(card, "\(id) is on the Printers tab", 60)
        let controls = el("homeControls-\(id)")
        if controls.exists { scrollTo(controls); controls.tap() }
        else { scrollTo(card); card.coordinate(withNormalizedOffset: CGVector(dx: 0.25, dy: 0.06)).tap() }
        see(el("printerPageBack"), "\(id)'s page opened", 20)
    }

    /// Tap a row on its words, clear of its picture tile (which opens the picture full screen) and its own buttons.
    func tapRow(_ e: XCUIElement, _ why: String, dx: CGFloat = 0.55, dy: CGFloat = 0.3) {
        for _ in 0..<10 where !e.exists { app.swipeUp(velocity: .slow) }
        see(e, why)
        scrollTo(e)
        Thread.sleep(forTimeInterval: 1.0)          // let the list stop coasting: a tap on a moving list only stops it
        e.coordinate(withNormalizedOffset: CGVector(dx: dx, dy: dy)).tap()
    }

    /// Type into a field, replacing what is there (cleared with delete keys: an edit menu can vanish before it is tapped).
    func replaceText(_ field: XCUIElement, _ text: String) {
        field.tap()
        let old = (field.value as? String) ?? ""
        let n = (old == field.placeholderValue ? 0 : old.count) + 4
        field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: n))
        field.typeText(text)
    }

    /// Pull a scroll view down from near the top, to refresh it.
    func pullToRefresh(_ from: XCUIElement? = nil) {
        let start = (from ?? app.windows.firstMatch).coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.25))
        start.press(forDuration: 0.05, thenDragTo: start.withOffset(CGVector(dx: 0, dy: 420)))
    }
}
