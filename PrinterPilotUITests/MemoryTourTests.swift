import XCTest

/// Walks the screens most likely to hold memory and writes a timestamped marker at each stop, so an external
/// sampler (`scripts/memory_tour.sh`) can put a footprint beside every screen. Opt-in: skipped unless
/// `PP_MEMORY_MARKS` names a file to append the markers to (pass it as `TEST_RUNNER_PP_MEMORY_MARKS`).
///
/// WHY THIS EXISTS. The hub's crash store showed 14 `memory_pressure` exits a day from one phone and nothing else.
/// The phone is not a monitor: this walks the same screens in a simulator and lets a number be read off each.
final class MemoryTourTests: XCTestCase {
    private var marks: String!
    private let app = XCUIApplication()

    override func setUpWithError() throws {
        continueAfterFailure = true
        guard let m = ProcessInfo.processInfo.environment["PP_MEMORY_MARKS"], !m.isEmpty else {
            throw XCTSkip("PP_MEMORY_MARKS not set; the memory tour is opt-in")
        }
        marks = m
        let extra = (ProcessInfo.processInfo.environment["PP_MEMORY_ARGS"] ?? "").split(separator: " ").map(String.init)
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"] + extra
        app.launch()
    }

    private func mark(_ label: String, settle: TimeInterval = 3) {
        Thread.sleep(forTimeInterval: settle)
        let line = "\(Int(Date().timeIntervalSince1970)),\(label)\n"
        if let h = FileHandle(forWritingAtPath: marks) {
            h.seekToEndOfFile(); h.write(line.data(using: .utf8)!); try? h.close()
        } else {
            try? line.write(toFile: marks, atomically: true, encoding: .utf8)
        }
        // Optional pause at one stop, so a person can run `heap`, `vmmap` or `footprint` against the live process
        // at exactly that moment (PP_MEMORY_HOLD_AT=<label>, PP_MEMORY_HOLD_SECS=<n>).
        let env = ProcessInfo.processInfo.environment
        if env["PP_MEMORY_HOLD_AT"] == label, let secs = TimeInterval(env["PP_MEMORY_HOLD_SECS"] ?? "") {
            Thread.sleep(forTimeInterval: secs)
        }
    }

    private func tap(_ e: XCUIElement, wait: TimeInterval = 8) {
        if e.waitForExistence(timeout: wait) { e.tap() }
    }

    func testTour() {
        let tabs = app.tabBars.firstMatch
        XCTAssertTrue(tabs.waitForExistence(timeout: 20))
        mark("launch", settle: 4)
        for round in 1...2 {
            tabs.buttons["Printers"].tap()
            mark("r\(round)-printers")
            tap(app.buttons["printerCard-sv08-max"])
            for i in 1...6 { app.swipeUp(); if i % 3 == 0 { mark("r\(round)-detail-scroll\(i)", settle: 1) } }
            mark("r\(round)-detail-bottom")
            app.navigationBars.buttons.firstMatch.tap()

            mark("r\(round)-printers-cards")
            tap(app.buttons["cardCamera-sv08-max"])
            let scrubber = app.otherElements["scrubber"]
            if scrubber.waitForExistence(timeout: 10) {
                mark("r\(round)-camera-live")
                for k in 0..<30 {
                    let a = scrubber.coordinate(withNormalizedOffset: CGVector(dx: 0.05 + 0.03 * Double(k % 30), dy: 0.5))
                    let b = scrubber.coordinate(withNormalizedOffset: CGVector(dx: 0.9, dy: 0.5))
                    a.press(forDuration: 0.05, thenDragTo: b)
                }
                mark("r\(round)-playback-after-30-drags", settle: 2)
            }
            mark("r\(round)-camera-open-before-home", settle: 1)
            // What iOS weighs when it decides what to kill is the size at the moment the app is SUSPENDED, so
            // the tour goes to the Home Screen with the camera still open (the worst case) and reads the number.
            XCUIDevice.shared.press(.home)
            mark("r\(round)-backgrounded", settle: 6)
            app.activate()
            _ = app.tabBars.firstMatch.waitForExistence(timeout: 10)
            mark("r\(round)-foregrounded-again", settle: 3)
            tap(app.buttons["closeCamera"], wait: 3)

            tabs.buttons["Make"].tap()
            mark("r\(round)-make")
            for _ in 0..<4 { app.swipeUp() }
            mark("r\(round)-make-scrolled", settle: 1)

            tabs.buttons["Jobs"].tap()
            mark("r\(round)-jobs")
            for _ in 0..<4 { app.swipeUp() }
            mark("r\(round)-jobs-scrolled", settle: 1)

            tap(app.buttons["alertsButton"], wait: 3)
            mark("r\(round)-alerts", settle: 2)
            tap(app.buttons.matching(identifier: "Close").firstMatch, wait: 3)
        }
        mark("end", settle: 2)
    }
}
