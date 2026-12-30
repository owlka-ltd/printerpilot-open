import XCTest

/// The Printers tab at large Dynamic Type sizes, in the real app against the MockHub.
///
/// What it pins: no card, label or button runs past the screen's left or right edge; the buttons
/// inside one "Needs you" card never overlap each other; and a state chip ("Printing") is wide
/// enough that its word sits on one line instead of breaking to "Printi / ng".
///
/// Set `PP_SHOTS_DIR` (as `TEST_RUNNER_PP_SHOTS_DIR`) and each test also writes a PNG at the top
/// and at the bottom of the scroll, so the layout can be looked at rather than reasoned about.
final class PrintersBigTextUITests: XCTestCase {
    private let app = XCUIApplication()

    private func launch(category: String?, reduceMotion: Bool = false) {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        if reduceMotion { app.launchArguments.append("--reduce-motion") }
        if let category {
            app.launchArguments += ["-UIPreferredContentSizeCategoryName", category]
        }
        app.launch()
        XCTAssertTrue(app.buttons["printerCard-sv08-max"].waitForExistence(timeout: 20), "Printers tab never showed the fleet")
    }
    override func tearDownWithError() throws { app.terminate() }

    private func shot(_ name: String) {
        guard let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty else { return }
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        Thread.sleep(forTimeInterval: 0.8)
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
    }

    private func scrollToTop() { for _ in 0..<8 { app.swipeDown(velocity: .fast) } }

    /// One snapshot of the whole screen per step (a single round trip), flattened. Querying every element
    /// separately made each test take eight minutes.
    private func snapshotAll() -> [XCUIElementSnapshot] {
        guard let root = try? app.snapshot() else { XCTFail("no snapshot"); return [] }
        var out: [XCUIElementSnapshot] = []
        // A SHORT scroll view is a horizontal strip (the fan chips on a printer's page), whose contents are MEANT to run
        // past the edge and be scrolled to. It is kept as an element; what is inside it is not measured.
        func visit(_ n: XCUIElementSnapshot) {
            out.append(n)
            if n.elementType == .scrollView && n.frame.height < 100 { return }
            n.children.forEach(visit)
        }
        visit(root)
        return out
    }

    private func assertAll(_ tag: String, category: String?, printersCards: Bool = true) {
        let all = snapshotAll()
        let screenW = app.frame.width
        let barsTop = app.tabBars.firstMatch.frame.minY

        // 1. Nothing past the left or right edge (bars and the floating bubble excluded).
        let skip: Set<String> = []
        for e in all where [.staticText, .button, .other].contains(e.elementType) && !skip.contains(e.identifier) {
            let f = e.frame
            guard f.width > 0, f.height > 0, f.width < screenW * 1.9, f.minY < barsTop, f.maxY > 0 else { continue }
            XCTAssertGreaterThanOrEqual(f.minX, -0.5, "\(tag): \(e.elementType) '\(e.identifier)' '\(e.label)' runs past the left edge: \(f)")
            XCTAssertLessThanOrEqual(f.maxX, screenW + 0.5, "\(tag): \(e.elementType) '\(e.identifier)' '\(e.label)' runs past the right edge: \(f)")
        }

        // 2. A state chip is wide enough that its word is on one line.
        for c in all where c.label.hasPrefix("State:") && c.frame.height > 0 {
            XCTAssertGreaterThan(c.frame.width, c.frame.height * 1.7, "\(tag): chip '\(c.label)' is not wide enough for its word on one line (\(c.frame))")
        }

        // 3. Buttons inside a "Needs you" card do not overlap.
        let buttons = all.filter { $0.elementType == .button && $0.identifier.hasPrefix("needsYou") && !$0.identifier.hasPrefix("needsYouOpen") && $0.frame.height > 0 }
        for i in 0..<buttons.count {
            for j in (i + 1)..<max(buttons.count, i + 1) {
                let inter = buttons[i].frame.intersection(buttons[j].frame)
                XCTAssertTrue(inter.isNull || inter.width < 1 || inter.height < 1, "\(tag): \(buttons[i].identifier) overlaps \(buttons[j].identifier)")
            }
        }

        // 3b. A button is a capsule, wider than it is tall. Squeezed side by side at a large size, "Open camera" wraps
        // mid-word to "Open / camer / a" and its capsule becomes a near-circle (height close to width).
        for b in buttons {
            XCTAssertLessThan(b.frame.height, b.frame.width * 0.75, "\(tag): button '\(b.identifier)' is squashed into a blob (\(b.frame))")
        }

        // 4. "SV08 Max" is not cut to "SV08...". It is drawn in Montserrat Bold, which is wider than the system
        // font, so the system font's width for the same words at the same size is a floor. A frame on one line and
        // narrower than that floor was truncated; a name that wraps to two lines is fine.
        // Printers cards only: elsewhere (a camera's caption) the same name is a ticker by design and may be narrower.
        guard printersCards else { return }
        let name = "SV08 Max"
        let cat = UIContentSizeCategory(rawValue: category ?? "UICTContentSizeCategoryL")
        let font = UIFont.preferredFont(forTextStyle: .title3, compatibleWith: UITraitCollection(preferredContentSizeCategory: cat))
        let floor = (name as NSString).size(withAttributes: [.font: font]).width * 0.9
        for t in all where t.elementType == .staticText && t.label == name && t.frame.height > 0 && t.frame.minY < barsTop && t.frame.maxY > 0 {
            if t.frame.height < font.lineHeight * 1.5 {
                XCTAssertGreaterThanOrEqual(t.frame.width, floor, "\(tag): the name '\(name)' is cut short (\(t.frame))")
            }
        }
    }

    private func walk(_ tag: String, category: String? = nil) {
        scrollToTop()
        shot("\(tag)-top")
        for step in 0..<14 {
            if step < 6 { shot("\(tag)-step\(step)") }
            assertAll("\(tag) step \(step)", category: category)
            app.swipeUp(velocity: .slow)
        }
        shot("\(tag)-bottom")
    }

    /// A guard, not a pin on the fix: the default size was already clean before the fix and must stay clean. It
    /// passes on unfixed code by design and no mutation of the large-size paths turns it red. What it would
    /// catch: a change that makes the DEFAULT layout clip or truncate. The default LOOK is pinned only by the
    /// before/after screenshot comparison, not by this test.
    func testDefaultSizeIsClean() {
        launch(category: nil)
        walk("default")
    }

    /// MUTATIONS (each must turn this red): (1) in `OnTrackCard.header` make the large-size branch the bare
    /// `HStack` with `titleBlock(lineLimit: 1)`: the name is cut to "SV08..." (check 4 in `assertAll`);
    /// (2) with (1) applied, also remove `.lineLimit(1).fixedSize(horizontal: true, vertical: false)` from `StatusChip`'s text:
    /// the chip squeezes and "Printing" breaks mid-word (check 2 in `assertAll`);
    /// (3) in `NeedsYouView` replace `BigTextStack` with a bare `HStack`: "Open camera" breaks to
    /// "Open / camer / a" in a near-circle capsule (check 3b, 'squashed into a blob').
    func testAccessibilityXLHasNothingClippedOrOverlapping() {
        launch(category: "UICTContentSizeCategoryAccessibilityXL")
        walk("axl", category: "UICTContentSizeCategoryAccessibilityXL")
    }

    /// MUTATION: in `NeedsYouView.swift` replace `BigTextStack` with the bare `HStack` of buttons: the two
    /// buttons squash side by side into near-circles (check 3b) and the content can run past the edge (check 1).
    func testAccessibilityXXXLHasNothingClippedOrOverlapping() {
        launch(category: "UICTContentSizeCategoryAccessibilityXXXL")
        walk("axxxl", category: "UICTContentSizeCategoryAccessibilityXXXL")
    }

    /// REDUCE MOTION AND LARGE TEXT TOGETHER: both are supported settings and nothing had ever drawn the pair. With the
    /// ticker still, the layout holds still too, so this measures a layout rather than a point in an animation.
    func testAccessibilityXLWithReduceMotionHasNothingClippedOrOverlapping() {
        launch(category: "UICTContentSizeCategoryAccessibilityXL", reduceMotion: true)
        walk("axl-still", category: "UICTContentSizeCategoryAccessibilityXL")
    }

    func testAccessibilityXXXLWithReduceMotionHasNothingClippedOrOverlapping() {
        launch(category: "UICTContentSizeCategoryAccessibilityXXXL", reduceMotion: true)
        walk("axxxl-still", category: "UICTContentSizeCategoryAccessibilityXXXL")
    }

    /// THE SAME CHECK ON THE OTHER SCREENS THAT SHOW A LONG NAME. `MarqueeText` is shared (the camera screen, Jobs, Make, the
    /// printer's page), and the Printers cards reporting a frame past the screen edge came from the component, not from
    /// the card, so every screen using it is measured, in both motion modes, at the largest text size.
    private func walkOtherScreens(reduceMotion: Bool) {
        let cat = "UICTContentSizeCategoryAccessibilityXL"
        launch(category: cat, reduceMotion: reduceMotion)
        let tag = reduceMotion ? "other-still" : "other-motion"
        // The camera screen, which used to be the Cameras segment, now opens from the camera on a printing card.
        let cam = app.buttons["cardCamera-sv08-max"]
        XCTAssertTrue(cam.waitForExistence(timeout: 10))
        var n = 0
        while !cam.isHittable && n < 6 { app.swipeUp(velocity: .slow); n += 1 }
        cam.tap()
        XCTAssertTrue(app.buttons["closeCamera"].waitForExistence(timeout: 10))
        Thread.sleep(forTimeInterval: 1.5)
        for step in 0..<4 { assertAll("\(tag) camera step \(step)", category: cat, printersCards: false); app.swipeUp(velocity: .slow) }
        app.buttons["closeCamera"].tap()
        for tab in ["Jobs", "Make"] {
            app.tabBars.buttons[tab].tap()
            Thread.sleep(forTimeInterval: 1.5)
            for step in 0..<5 { assertAll("\(tag) \(tab) step \(step)", category: cat, printersCards: false); app.swipeUp(velocity: .slow) }
        }
        app.tabBars.buttons["Printers"].tap()
        app.buttons["printerCard-sv08-max"].tap()
        XCTAssertTrue(app.navigationBars["SV08 Max"].waitForExistence(timeout: 10))
        for step in 0..<6 { assertAll("\(tag) printer page step \(step)", category: cat, printersCards: false); app.swipeUp(velocity: .slow) }
    }

    func testOtherScreensAtAccessibilityXLHaveNothingPastTheEdges() { walkOtherScreens(reduceMotion: false) }
    func testOtherScreensAtAccessibilityXLWithReduceMotionHaveNothingPastTheEdges() { walkOtherScreens(reduceMotion: true) }

    /// A print with objects skipped mid-print says so beside the finish time, on the card and on the printer's page.
    func testSkippedObjectsAreShownBesideTheFinishTime() {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state", "--mockhub-skipped"]
        app.launch()
        let card = app.buttons["printerCard-sv08-max"]
        XCTAssertTrue(card.waitForExistence(timeout: 20))
        let note = app.staticTexts["etaNote-sv08-max"]
        XCTAssertTrue(note.exists, "the card must carry the skipped-objects note")
        XCTAssertEqual(note.label, "7 of 75 objects skipped, finish time adjusted")
        shot("skipped-card")
        card.tap()
        let detailNote = app.staticTexts["7 of 75 objects skipped, finish time adjusted"]
        XCTAssertTrue(detailNote.waitForExistence(timeout: 10), "the printer page must carry the note by the ETA")
        shot("skipped-detail")
        XCTAssertTrue(app.staticTexts["7 of 75 objects"].exists, "the job detail shows the counts")
        // The hub sent WHICH objects. REVERT: remove the `skippedNames` text from `PrinterStatusSection` and this is not found.
        // (found by its words: the section's own identifier is stamped over its children's)
        let names = app.staticTexts["Object 4, Object 9, Object 12, Object 21, Object 42, Object 53 and Object 75"]
        XCTAssertTrue(names.waitForExistence(timeout: 5), "and which ones")
    }

    /// Without the flag nothing about skipped objects appears.
    func testNoSkippedObjectsNoNote() {
        launch(category: nil)
        XCTAssertFalse(app.staticTexts["etaNote-sv08-max"].exists)
    }
}
