import XCTest

/// RESPONSIVENESS: no screen may block the main thread for more than 100 ms while it opens or closes.
///
/// THE BAR IS THE USER'S, 100 ms (it was 250 ms): every tap is answered in under 100 ms. A screen's first frame (its chrome and a
/// placeholder) must reach the glass inside that, and anything heavy loads after it without holding the main thread for longer than
/// that at any one time.
///
/// WHY THIS EXISTS. The camera sheet's close button froze for eight to ten seconds on the user's phone. He had asked for responsiveness
/// before A freeze on open or close is the one he feels most, because it is the moment he has just touched the screen and is waiting for
/// it to answer.
///
/// HOW IT MEASURES, and why it is the APP that is measured. The app is launched with `PP_STALL_LOG`, which starts
/// `MainThreadWatchdog` INSIDE the app process: a background thread there pings the app's main queue every 10 ms and writes
/// every wait over 50 ms, with its wall-clock start, to that file. This test records when each step began and ended, on the
/// same Mac's clock, and charges every stall that began inside a step to that step. The file's first line names the bundle
/// that wrote it, and `testTheWatchdogMeasuresTheAppAndFailsOnAnInjected400msStall` checks it is the app, not this runner.
///
/// WHAT THE TEST ITSELF MUST NOT DO INSIDE A STEP. Every XCUITest query takes an accessibility snapshot of the app, and that
/// snapshot runs ON THE APP'S MAIN THREAD: on a screen with 858 settings it is itself a stall, caused by the test. So a step
/// is: find the control (outside the step), then tap it by coordinate and wait `settle` seconds without a single query
/// (inside the step), then check the screen arrived (outside the step again).
///
/// THE DATA IS THE USER-SIZED. `--mockhub-owner-sized` makes the demo hub answer with replies the size of his real ones, read off his hub:
/// a 178 x 178 bed mesh with 60 x 60 probed points, 50 recorded prints on the SV08, a 450-layer tower, 858 slicer settings, and a
/// conversation with pictures in it.
///
/// `PP_INJECT_MAIN_STALL` given to THIS runner (as `TEST_RUNNER_PP_INJECT_MAIN_STALL=printerDetail:400`) is passed on to the
/// app, which sleeps its main thread that long when that screen appears. The tour must then fail and name the screen.
final class ResponsivenessTourUITests: XCTestCase {
    static let limitMs = 100.0
    private let app = XCUIApplication()
    private var logPath = ""
    private var steps: [Step] = []

    struct Step { let name: String; let start: Double; let end: Double }
    struct Stall { let start: Double; let ms: Double; var hot: [String] = [] }
    struct Verdict {
        let name: String
        let worstMs: Double
        var failed: Bool { worstMs > ResponsivenessTourUITests.limitMs }
    }

    override func setUpWithError() throws {
        continueAfterFailure = true
        XCUIDevice.shared.orientation = .portrait
    }

    override func tearDownWithError() throws { app.terminate() }

    private func launch(inject: String? = nil, extra: [String] = []) {
        logPath = NSTemporaryDirectory() + "pp-stalls-\(UUID().uuidString).jsonl"
        app.launchArguments = ["--uitesting", "--mockhub", "--mockhub-owner-sized", "--reset-ui-state",
                               "-viewer.lastPrinterId", "sv08-max"] + extra
        app.launchEnvironment["PP_STALL_LOG"] = logPath
        let injected = inject ?? ProcessInfo.processInfo.environment["PP_INJECT_MAIN_STALL"]
        if let injected, !injected.isEmpty { app.launchEnvironment["PP_INJECT_MAIN_STALL"] = injected }
        app.launch()
        XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 30), "the app launched")
        // Launch itself is not under test here: let it finish before the first step.
        Thread.sleep(forTimeInterval: 4)
    }

    // MARK: Steps

    private func el(_ id: String) -> XCUIElement { app.descendants(matching: .any).matching(identifier: id).firstMatch }

    /// Scrolls until `e` is hittable and clear of the floating tab bar. OUTSIDE any step. `scroll` is the view to swipe
    /// (the bed sheet's controls: swiping the middle of that screen turns the 3D bed instead of scrolling).
    @discardableResult
    private func reveal(_ e: XCUIElement, in scroll: XCUIElement? = nil, swipes: Int = 10) -> Bool {
        _ = e.waitForExistence(timeout: 10)
        let h = app.frame.height
        let floor = app.tabBars.firstMatch.isHittable ? h * 0.8 : h * 0.95
        func clear() -> Bool { e.exists && e.isHittable && e.frame.midY < floor && e.frame.midY > h * 0.04 }
        var n = 0
        while !clear() && n < swipes {
            let target = scroll?.exists == true ? scroll! : app
            if e.exists && e.frame.midY < h * 0.04 { target.swipeDown(velocity: .slow) } else { target.swipeUp(velocity: .slow) }
            n += 1; Thread.sleep(forTimeInterval: 0.4)
        }
        return e.exists && e.isHittable
    }

    /// One measured step: tap `target` at its centre (resolved BEFORE the step starts), then wait `settle` seconds touching
    /// nothing. `at` is the point inside the element to tap, as a fraction of its frame.
    private func step(_ name: String, tap target: XCUIElement, at: CGVector = CGVector(dx: 0.5, dy: 0.5), settle: TimeInterval = 3,
                      in scroll: XCUIElement? = nil, file: StaticString = #filePath, line: UInt = #line) {
        guard reveal(target, in: scroll) else {
            dumpScreen("missing-\(name)")
            XCTFail("\(name): could not find what to tap (\(target))", file: file, line: line)
            return
        }
        // Let a scroll finish decelerating first: a tap on a list still moving only stops it, and opens nothing.
        Thread.sleep(forTimeInterval: 1)
        let f = target.frame
        let point = app.coordinate(withNormalizedOffset: .zero)
            .withOffset(CGVector(dx: f.minX + f.width * at.dx, dy: f.minY + f.height * at.dy))
        let start = Date().timeIntervalSince1970
        point.tap()
        Thread.sleep(forTimeInterval: settle)
        steps.append(Step(name: name, start: start, end: Date().timeIntervalSince1970))
    }

    /// A measured step that is not a tap (a back swipe, a segment change by coordinate).
    private func step(_ name: String, settle: TimeInterval = 3, _ action: () -> Void) {
        let start = Date().timeIntervalSince1970
        action()
        Thread.sleep(forTimeInterval: settle)
        steps.append(Step(name: name, start: start, end: Date().timeIntervalSince1970))
    }

    private func expect(_ id: String, _ why: String, timeout: TimeInterval = 20, file: StaticString = #filePath, line: UInt = #line) {
        if !el(id).waitForExistence(timeout: timeout) {
            dumpScreen("missing-\(id)")
            XCTFail("\(why): \(id) never appeared", file: file, line: line)
        }
    }

    /// What was on screen when something was missing, for whoever has to fix the tour (`PP_SHOTS_DIR`, else tmp).
    private func dumpScreen(_ tag: String) {
        let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"] ?? NSTemporaryDirectory()
        let safe = tag.filter { $0.isLetter || $0.isNumber || $0 == "-" }
        try? app.debugDescription.write(toFile: "\(dir)/tour-\(safe).txt", atomically: true, encoding: .utf8)
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir)/tour-\(safe).png"))
    }

    /// The navigation bar's back button, or the sheet's close/done.
    private var back: XCUIElement { app.navigationBars.buttons.element(boundBy: 0) }

    private func segmentButton(_ picker: String, _ title: String) -> XCUIElement { app.segmentedControls[picker].buttons[title] }

    // MARK: Reading the log

    static func read(_ path: String) -> (header: [String: Any]?, stalls: [Stall]) {
        guard let text = try? String(contentsOfFile: path, encoding: .utf8) else { return (nil, []) }
        var header: [String: Any]?
        var stalls: [Stall] = []
        for line in text.split(separator: "\n") {
            guard let obj = (try? JSONSerialization.jsonObject(with: Data(line.utf8))) as? [String: Any] else { continue }
            switch obj["kind"] as? String {
            case "start": header = obj
            case "stall":
                if let s = obj["start"] as? Double, let ms = obj["ms"] as? Double {
                    stalls.append(Stall(start: s, ms: ms, hot: obj["hot"] as? [String] ?? []))
                }
            default: break
            }
        }
        return (header, stalls)
    }

    /// Charges every stall that BEGAN inside a step to that step. Pure, so the proof below can hold it.
    static func verdicts(steps: [Step], stalls: [Stall]) -> [Verdict] {
        steps.map { s in
            let mine = stalls.filter { $0.start >= s.start - 0.02 && $0.start <= s.end }
            return Verdict(name: s.name, worstMs: mine.map(\.ms).max() ?? 0)
        }
    }

    /// Waits for the log to be flushed, writes the table, and FAILS once per step over the limit, naming it.
    @discardableResult
    private func judge(file: StaticString = #filePath, line: UInt = #line) -> [Verdict] {
        Thread.sleep(forTimeInterval: 1)
        let (header, stalls) = Self.read(logPath)
        XCTAssertNotNil(header, "the app wrote its stall log at \(logPath)", file: file, line: line)
        let v = Self.verdicts(steps: steps, stalls: stalls)
        let table = v.map { String(format: "%7.0f ms  %@%@", $0.worstMs, $0.name, $0.failed ? String(format: "   <-- OVER %.0f ms", Self.limitMs) : "") }
            .joined(separator: "\n")
        // Every stall, with the app functions the main thread was sampled in while it was stuck (mangled; `swift demangle`).
        let all = stalls.map { st -> String in
            let owner = steps.first { st.start >= $0.start - 0.02 && st.start <= $0.end }?.name ?? "(between steps)"
            return String(format: "%.3f %5.0f ms  %@\n", st.start, st.ms, owner) + st.hot.prefix(12).map { "      \($0)" }.joined(separator: "\n")
        }.joined(separator: "\n")
        print("RESPONSIVENESS TOUR (worst main-thread stall per step)\n\(table)")
        let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"] ?? NSTemporaryDirectory()
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        let stepsText = steps.map { String(format: "%.3f %.3f %@", $0.start, $0.end, $0.name) }.joined(separator: "\n")
        try? "\(table)\n\nSTEPS\n\(stepsText)\n\nSTALLS\n\(all)\n"
            .write(toFile: dir + "/responsiveness-\(name.filter { $0.isLetter || $0.isNumber }).txt", atomically: true, encoding: .utf8)
        for x in v where x.failed {
            XCTFail(String(format: "MAIN THREAD BLOCKED %.0f ms on \"%@\" (limit %.0f ms)", x.worstMs, x.name, Self.limitMs),
                    file: file, line: line)
        }
        return v
    }

    // MARK: The proof

    /// THE WATCHDOG IS REAL. (1) It measured the APP: the log was written by the app's bundle, not this runner's. (2) The
    /// runner sleeping 400 ms is NOT a stall: it is not the app's main thread. (3) A 400 ms sleep injected on the app's main
    /// thread when the printer page appears IS caught, at about 400 ms, and charged to the step that opened that page.
    func testTheWatchdogMeasuresTheAppAndFailsOnAnInjected400msStall() {
        launch(inject: "printerDetail:400")
        let (header, _) = Self.read(logPath)
        XCTAssertEqual(header?["bundle"] as? String, "com.owlkaltd.printerpilot", "the log is the APP's")
        XCTAssertNotEqual(header?["bundle"] as? String, Bundle.main.bundleIdentifier, "and not this test runner's")

        step("the test runner sleeps 400 ms", settle: 0.5) { Thread.sleep(forTimeInterval: 0.4) }
        app.tabBars.buttons["Printers"].tap()
        step("printer page (SV08) — open", tap: el("printerCard-sv08-max"), at: CGVector(dx: 0.5, dy: 0.08))
        XCTAssertTrue(app.navigationBars["SV08 Max"].waitForExistence(timeout: 5), "the printer page opened")

        Thread.sleep(forTimeInterval: 1)
        let v = Self.verdicts(steps: steps, stalls: Self.read(logPath).stalls)
        XCTAssertEqual(v.count, 2)
        XCTAssertFalse(v[0].failed, "the runner's own sleep is not the app's stall (\(v[0].worstMs) ms)")
        XCTAssertGreaterThanOrEqual(v[1].worstMs, 380, "the injected 400 ms stall was measured")
        XCTAssertLessThan(v[1].worstMs, 1000, "and measured as about 400 ms, not something else")
        XCTAssertTrue(v[1].failed && v[1].name.contains("printer page"), "and charged to the step that opened that page")
        // (4) And it NAMES where the main thread was: the probe that did the sleeping is among the sampled app functions.
        let caught = Self.read(logPath).stalls.filter { $0.start >= steps[1].start - 0.02 && $0.start <= steps[1].end }
            .max { $0.ms < $1.ms }
        XCTAssertTrue(caught?.hot.contains { $0.contains("StallProbe") } ?? false,
                      "the stall's sampled stack names the function that blocked: \(caught?.hot ?? [])")
    }

    // MARK: The tour

    func testEveryHeavyScreenOpensAndClosesWithoutBlockingTheMainThread() {
        launch()
        let tabs = app.tabBars.firstMatch

        // PRINTER PAGE (SV08) and its BED: 3D, flat map, compare with an earlier print.
        tabs.buttons["Printers"].tap()
        step("printer page (SV08) — open", tap: el("printerCard-sv08-max"), at: CGVector(dx: 0.5, dy: 0.08))
        step("bed mesh — open (3D)", tap: app.buttons["openBedMesh3D"], settle: 4)
        expect("bedMeshScene", "the 3D bed opened")
        step("bed mesh — flat map", tap: segmentButton("bedMeshViewPicker", "Flat map"))
        step("bed mesh — back to 3D", tap: segmentButton("bedMeshViewPicker", "3D"))
        step("bed mesh — compare list", tap: el("bedMeshCompareMenu"), settle: 4, in: el("bedMeshControlsScroll"))
        let choice = app.buttons.matching(NSPredicate(format: "label CONTAINS '·'")).firstMatch
        if choice.waitForExistence(timeout: 20) {
            step("bed mesh — compare with an earlier print", tap: choice, settle: 4)
        } else {
            XCTFail("the compare list offered no earlier print")
        }
        // The bed is a sheet with no button: it is closed the way he closes it, by pulling it down.
        let top = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.1))
        let bottom = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.95))
        step("bed mesh — close") { top.press(forDuration: 0.05, thenDragTo: bottom) }
        step("printer page (SV08) — close", tap: back)

        // JOB DETAIL with a long ledger.
        tabs.buttons["Jobs"].tap()
        Thread.sleep(forTimeInterval: 2)
        step("job detail — open", tap: app.buttons["print-sv08-0931"], at: CGVector(dx: 0.5, dy: 0.2))
        expect("jobDetail", "the job opened")
        step("job detail — close", tap: back)

        // CHAT: a 60-turn conversation with 12 pictures in it, opened and left.
        tabs.buttons["Chat"].tap()
        Thread.sleep(forTimeInterval: 2)
        let long = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'chatTab-seed-ownersized'")).firstMatch
        if long.waitForExistence(timeout: 15) {
            step("chat with pictures — open", tap: long, settle: 5)
            expect("chatPicture", "the conversation's pictures arrived")
            step("chat with pictures — leave", tap: el("chatTab-new"))
            // A new tab opens with the box focused; put the keyboard away so the tab bar is reachable.
            el("chatTranscript").coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.6)).tap()   // 0.6: the transcript now runs up UNDER the pinned tab strip (a safeAreaBar), so 0.3 lands on the strip // the reference app's way out of the keyboard
        } else {
            XCTFail("the long conversation is not offered")
        }

        // 3D MODEL VIEWER.
        let model = app.modelRow("folderSeeModel-Robin_SUPPORTS_v3.3mf")
        step("3D model viewer (400,000 triangles) — open", tap: model, settle: 5)
        expect("modelViewer", "the viewer opened")
        step("3D model viewer (400,000 triangles) — close", tap: el("viewerDone"))

        // MAKE: the slice sheet, every setting, objects, paint, then a slice and its layers.
        let benchy = app.modelRow("libraryItem-model-benchy")
        step("model page — open", tap: benchy)
        step("slice sheet — open", tap: el("adaptSliceItYourself"), settle: 4)
        expect("sliceModelCard", "the slice sheet opened")
        if el("slicePrinter-u1").waitForExistence(timeout: 10) { step("slice sheet — choose printer", tap: el("slicePrinter-u1")) }
        step("slicer settings (858) — open", tap: el("sliceSettingsRow"), settle: 4)
        expect("slicerSettings", "every setting opened")
        step("slicer settings (858) — close", tap: back)
        step("objects — open", tap: el("sliceObjectsRow"), settle: 4)
        if el("slicePaintRow").waitForExistence(timeout: 10) {
            step("paint — open", tap: el("slicePaintRow"), settle: 4)
            step("paint — close", tap: back)
        }
        step("objects — close", tap: back)
        step("slice — start", tap: app.buttons["sliceButton"])
        expect("sliceDone", "the slice finished", timeout: 60)
        step("layer preview (450 layers) — open", tap: el("sliceLayersButton"), settle: 6)
        expect("layerViewer", "the layers opened")
        step("layer preview (450 layers) — close", tap: el("layersDone"))

        judge()
    }
}
