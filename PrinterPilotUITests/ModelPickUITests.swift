import XCTest

/// Plan E4 + E5 by tapping. `ModelPickMockTests` walks the verbs that SAVE against the demo Mac (`PP_SHOTS_DIR` for pictures).
/// `ModelPickLiveTourTests` is opt-in against a REAL hub (`PP_LIVE_SHOTS_DIR`, `PP_LIVE_HUB_ADDRESS`, `PP_LIVE_HUB_TOKEN_FILE`) and
/// only READS: it draws a Library model, taps it, and measures between two taps. It never turns, splits, lays flat, cuts or adds,
/// so nothing is written to the customer's Library, and no printer is addressed.
private func el(_ app: XCUIApplication, _ id: String) -> XCUIElement {
    app.descendants(matching: .any).matching(identifier: id).firstMatch
}

private func openModelTools(_ app: XCUIApplication) {
    _ = openMakeSource(app, "prepare")
    let line = app.buttons["makeLookInside"]
    XCTAssertTrue(line.waitForExistence(timeout: 15), "the Change a model line is behind the open door")
    line.tap()
}

private func reveal(_ app: XCUIApplication, _ e: XCUIElement, _ n: Int = 8) {
    var i = 0
    while !(e.exists && e.isHittable) && i < n { app.swipeUp(); Thread.sleep(forTimeInterval: 0.5); i += 1 }
}

private func tapCanvas(_ app: XCUIApplication, dx: CGFloat = 0.5, dy: CGFloat = 0.5) {
    let c = el(app, "modelWorkCanvas")
    c.coordinate(withNormalizedOffset: CGVector(dx: dx, dy: dy)).tap()
    Thread.sleep(forTimeInterval: 0.8)        // a single tap waits out the double-tap
}

private func chooseMode(_ app: XCUIApplication, _ title: String) {
    let picker = app.segmentedControls["modelWorkTapMode"]
    XCTAssertTrue(picker.waitForExistence(timeout: 10))
    picker.buttons[title].tap()
}

final class ModelPickMockTests: XCTestCase {
    private let app = XCUIApplication()
    private var dir: String?

    override func setUpWithError() throws {
        continueAfterFailure = false
        dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"].flatMap { $0.isEmpty ? nil : $0 }
        if let dir { try FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true) }
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state", "--mockhub-step-model"]
        app.launch()
        openModelTools(app)
    }

    override func tearDownWithError() throws { app.terminate() }

    private func shot(_ name: String, settle: TimeInterval = 1.5) {
        guard let dir else { return }
        Thread.sleep(forTimeInterval: settle)
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
    }

    /// Draw the model, tap it, measure two points, then turn it: the turned model is saved as a new Library model and shown.
    func testTapMeasureAndTurnAModel() {
        let row = app.buttons["modelWorkModel-model-gridfinity"]
        XCTAssertTrue(row.waitForExistence(timeout: 15))
        row.tap()
        let canvas = el(app, "modelWorkCanvas")
        reveal(app, canvas, 4)
        XCTAssertTrue(canvas.waitForExistence(timeout: 20), "the model is drawn in 3D on the model tools screen")
        shot("e4-mock-1-model-in-3d")
        tapCanvas(app)
        XCTAssertTrue(el(app, "modelWorkTapNote").waitForExistence(timeout: 5), "a tap on the model says where it landed")
        XCTAssertTrue(el(app, "modelWorkTapNote").label.contains("on the plate"), el(app, "modelWorkTapNote").label)
        shot("e4-mock-2-tapped")

        chooseMode(app, "Measure")
        tapCanvas(app, dx: 0.42, dy: 0.5)
        tapCanvas(app, dx: 0.6, dy: 0.45)
        let m = el(app, "modelWorkMeasurement")
        XCTAssertTrue(m.waitForExistence(timeout: 10), "two taps measure")
        XCTAssertTrue(m.label.contains("mm"), m.label)
        shot("e5-mock-3-measured")

        let turn = app.buttons["modelWorkRotate"]
        reveal(app, turn)
        turn.tap()
        let done = el(app, "modelWorkDone")
        XCTAssertTrue(done.waitForExistence(timeout: 20), "the turned model is saved and said so")
        shot("e5-mock-4-turned-saved-as-new")
    }

    /// A STEP file in the Library: Make printable turns it into a new model, which is then shown.
    func testAStepFileIsMadePrintable() {
        XCTAssertTrue(app.buttons["modelWorkModel-model-gridfinity"].waitForExistence(timeout: 15), "the model tools opened")
        let make = app.buttons["modelWorkMakePrintable-model-bracket-step"]
        var n = 0
        while !(make.exists && make.isHittable) && n < 10 {
            app.buttons["modelWorkModel-model-gridfinity"].exists ? app.scrollViews.firstMatch.swipeUp() : app.swipeUp()
            Thread.sleep(forTimeInterval: 0.6); n += 1
        }
        XCTAssertTrue(make.waitForExistence(timeout: 15), "the STEP file is listed with Make printable")
        shot("e5-mock-5-step-listed")
        make.tap()
        XCTAssertTrue(el(app, "meshDone").waitForExistence(timeout: 20), "the printable model is saved and said so")
        XCTAssertTrue(el(app, "modelWorkCanvas").waitForExistence(timeout: 20), "and drawn")
        shot("e5-mock-6-step-made-printable")
    }
}

/// Lettering where the model is tapped, against the demo Mac: tap, type, Put it on, and the new model is shown.
final class ModelLetteringMockTests: XCTestCase {
    private let app = XCUIApplication()
    private var dir: String?

    override func setUpWithError() throws {
        continueAfterFailure = false
        dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"].flatMap { $0.isEmpty ? nil : $0 }
        if let dir { try FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true) }
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
        openModelTools(app)
    }

    override func tearDownWithError() throws { app.terminate() }

    private func shot(_ name: String, settle: TimeInterval = 1.5) {
        guard let dir else { return }
        Thread.sleep(forTimeInterval: settle)
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
    }

    func testTapTypeAndPutLetteringOn() {
        let row = app.buttons["modelWorkModel-model-gridfinity"]
        XCTAssertTrue(row.waitForExistence(timeout: 15))
        row.tap()
        let canvas = el(app, "modelWorkCanvas")
        reveal(app, canvas, 4)
        XCTAssertTrue(canvas.waitForExistence(timeout: 20))
        chooseMode(app, "Letters")
        tapCanvas(app)
        XCTAssertTrue(el(app, "modelWorkTapNote").waitForExistence(timeout: 5))
        let text = app.textFields["modelWorkEmbossText"]
        reveal(app, text)
        text.tap(); text.typeText("OWL")
        shot("emboss-mock-1-form")
        let put = app.buttons["modelWorkEmbossApply"]
        reveal(app, put)
        XCTAssertTrue(put.isEnabled)
        put.tap()
        let done = app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH 'Raised “OWL”'")).firstMatch
        XCTAssertTrue(done.waitForExistence(timeout: 15), "the hub's account of the lettering is shown")
        shot("emboss-mock-2-saved")
    }
}

final class ModelPickLiveTourTests: XCTestCase {
    private var dir: String!
    private let app = XCUIApplication()

    override func setUpWithError() throws {
        continueAfterFailure = true
        let env = ProcessInfo.processInfo.environment
        guard let d = env["PP_LIVE_SHOTS_DIR"], !d.isEmpty, let address = env["PP_LIVE_HUB_ADDRESS"],
              let tokenFile = env["PP_LIVE_HUB_TOKEN_FILE"],
              let token = try? String(contentsOfFile: tokenFile, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
              !token.isEmpty else {
            throw XCTSkip("PP_LIVE_SHOTS_DIR / PP_LIVE_HUB_ADDRESS / PP_LIVE_HUB_TOKEN_FILE not set; the live tour is opt-in")
        }
        dir = d
        try FileManager.default.createDirectory(atPath: d, withIntermediateDirectories: true)
        app.launchArguments = ["--uitesting", "--seed-live-hub", "--reset-ui-state"]
        app.launchEnvironment = ["PP_SEED_HUB_ADDRESS": address, "PP_SEED_HUB_TOKEN": token]
        app.launch()
    }

    private func shot(_ name: String, settle: TimeInterval = 2) {
        Thread.sleep(forTimeInterval: settle)
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: "\(dir!)/\(name).png"))
    }

    /// READ-ONLY: a real Library model drawn, tapped, and measured between two taps. Nothing is saved.
    func testARealModelIsDrawnTappedAndMeasured() {
        openModelTools(app)
        let rows = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'modelWorkModel-'"))
        XCTAssertTrue(rows.firstMatch.waitForExistence(timeout: 30), "the Library is listed")
        let small = app.buttons["modelWorkModel-m-de080fc0054c"]          // Tool Rack Wall Hook, 10 KB: quick to draw
        (small.exists ? small : rows.firstMatch).tap()
        let canvas = el(app, "modelWorkCanvas")
        reveal(app, canvas, 4)
        XCTAssertTrue(canvas.waitForExistence(timeout: 60), "the hub's preview is drawn")
        shot("e4-live-1-model-in-3d", settle: 4)
        tapCanvas(app)
        if el(app, "modelWorkTapNote").waitForExistence(timeout: 5) { shot("e4-live-2-tapped") }
        chooseMode(app, "Measure")
        tapCanvas(app, dx: 0.45, dy: 0.5)
        tapCanvas(app, dx: 0.55, dy: 0.5)
        XCTAssertTrue(el(app, "modelWorkMeasurement").waitForExistence(timeout: 60) || el(app, "modelWorkMeasureError").exists,
                      "the hub answered the measurement")
        shot("e5-live-3-measured")
        // Lettering: the form is filled in where the model was tapped, and NOT sent (sending would save into the Library).
        chooseMode(app, "Letters")
        tapCanvas(app)
        let text = app.textFields["modelWorkEmbossText"]
        reveal(app, text)
        if text.waitForExistence(timeout: 5) { text.tap(); text.typeText("ALEX") }
        shot("emboss-live-1-form-not-sent")
        app.swipeUp()
        shot("e5-live-4-verbs-not-pressed")
    }
}
