import XCTest
import UIKit

/// UX SWEEP, the camera, playback and pictures, on the made-up workshop (its fake printers serve camera pictures; the real
/// hub records them). Rows of docs/ACTIONS.md naming this class.
final class SweepCameraUITests: SweepCase {

    private func openCamera(_ printer: String) {
        openPage(printer)
        let cam = el("nowCamera").exists ? el("nowCamera")
            : app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Open camera'")).firstMatch
        tap(cam, "the camera on \(printer)'s page")
        see(el("closeCamera"), "the full-screen camera", 20)
    }

    /// The picture inside an element, as pixels.
    private func pixels(_ e: XCUIElement) -> (w: Int, h: Int, rgba: [UInt8])? {
        guard let cg = e.screenshot().image.cgImage else { return nil }
        let w = cg.width, h = cg.height
        var buf = [UInt8](repeating: 0, count: w * h * 4)
        guard let ctx = CGContext(data: &buf, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                                  space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        return (w, h, buf)
    }

    /// Fractions of the saturated pixels falling in each of six hue bands (red, orange/yellow, green, cyan, blue, magenta).
    static func hueBands(_ px: (w: Int, h: Int, rgba: [UInt8])) -> (bands: [Double], saturated: Double) {
        var bands = [Double](repeating: 0, count: 6)
        var sat = 0, total = 0
        var i = 0
        while i < px.rgba.count {
            let r = Double(px.rgba[i]) / 255, g = Double(px.rgba[i + 1]) / 255, b = Double(px.rgba[i + 2]) / 255
            i += 4 * 3                                     // every third pixel is plenty
            total += 1
            let mx = max(r, g, b), mn = min(r, g, b)
            guard mx > 0.25, mx - mn > 0.35 * mx else { continue }
            sat += 1
            var h: Double
            if mx == r { h = (g - b) / (mx - mn) } else if mx == g { h = 2 + (b - r) / (mx - mn) } else { h = 4 + (r - g) / (mx - mn) }
            h = (h * 60).truncatingRemainder(dividingBy: 360); if h < 0 { h += 360 }
            let band = h < 20 || h >= 330 ? 0 : h < 70 ? 1 : h < 160 ? 2 : h < 200 ? 3 : h < 260 ? 4 : 5
            bands[band] += 1
        }
        return (bands.map { sat > 0 ? $0 / Double(sat) : 0 }, total > 0 ? Double(sat) / Double(total) : 0)
    }

    /// A height-ramp G-code picture: blue, cyan, green, yellow and red ALL present in strength (a model in one or two
    /// filament colours has two bands at most).
    static func isRainbow(_ bands: [Double], saturated: Double) -> Bool {
        saturated > 0.15 && [0, 1, 2, 3, 4].allSatisfy { bands[$0] > 0.05 }
    }

    // MARK: ios.camera.open, user.status.camera-stays-open

    func testCameraOpensFullScreenNamesThePrinterStaysOpenWhenPausedAndCloses() {
        openCamera("snapmaker-u1")
        XCTAssertTrue(text("Snapmaker U1").exists, "the camera names the printer")
        shot("camera")
        // Pausing the print (from another phone, through the hub) does not close it.
        let code = Workshop.command("snapmaker-u1", "pause", expect: "printing")
        XCTAssertTrue((200..<300).contains(code), "the hub paused the U1 (\(code))")
        eventually(30, "the U1 paused") { Workshop.printState("snapmaker-u1") == "paused" }
        Thread.sleep(forTimeInterval: 6)
        XCTAssertTrue(el("closeCamera").exists, "the camera stays open when the print pauses")
        XCTAssertTrue(text("Paused").exists, "and shows the printer paused")
        shot("camera-paused")
        covers("user.status.camera-stays-open")
        tap(el("closeCamera"), "Close")
        XCTAssertTrue(gone(el("closeCamera"), 2), "Close dismisses")
        see(el("printerPageBack"), "back on the page")
        covers("ios.camera.open")
    }

    // MARK: ios.camera.live

    func testLivePictureRefreshesRotatesAndTheSwitcherChangesCamera() {
        openCamera("sv08-max")
        let pic = app.images.firstMatch.exists ? app.images.firstMatch : app.otherElements["liveBadge"]
        Thread.sleep(forTimeInterval: 2)
        let a = pixels(app.windows.firstMatch)
        Thread.sleep(forTimeInterval: 6)
        let b = pixels(app.windows.firstMatch)
        XCTAssertNotEqual(a?.rgba, b?.rgba, "the live picture changes as new frames arrive")
        _ = pic
        shot("live")
        // Two cameras on the SV08 Max: the switcher swaps camera.
        let sw = el("cameraSwitcher")
        see(sw, "the camera switcher (two cameras)")
        let before = screenWords
        sw.buttons.allElementsBoundByIndex.last?.tap()
        if sw.buttons.count == 0 { sw.tap(); app.buttons.matching(NSPredicate(format: "label CONTAINS 'side camera'")).firstMatch.tap() }
        XCTAssertTrue(eventually(10, "the switcher shows the other camera") { self.screenWords != before })
        see(text("side camera"), "the side camera is shown")
        shot("switched")
        // Turned sideways, the camera fills the landscape screen; back upright it is still open.
        XCUIDevice.shared.orientation = .landscapeLeft
        Thread.sleep(forTimeInterval: 2)
        XCTAssertGreaterThan(app.windows.firstMatch.frame.width, app.windows.firstMatch.frame.height, "the screen turned")
        XCTAssertTrue(el("closeCamera").exists, "the camera is still open sideways")
        shot("landscape")
        XCUIDevice.shared.orientation = .portrait
        Thread.sleep(forTimeInterval: 1.5)
        XCTAssertTrue(el("closeCamera").exists)
        covers("ios.camera.live")
    }

    // MARK: ios.playback.scrub

    func testScrubStepJumpToLayerFirstProblemAndBackToLive() {
        Workshop.reset(scenario: "plate-empty:snapmaker-u1")       // a flagged problem in the recording
        launch()
        tab("Printers")
        see(el("printerCard-snapmaker-u1"), "the U1", 60)
        openCamera("snapmaker-u1")
        let scrub = el("scrubber")
        see(scrub, "the recording scrubber", 30)
        XCTAssertTrue(app.staticTexts["Now"].exists, "it starts live")
        shot("live")
        scrub.coordinate(withNormalizedOffset: CGVector(dx: 0.98, dy: 0.5)).press(forDuration: 0.3,
            thenDragTo: scrub.coordinate(withNormalizedOffset: CGVector(dx: 0.2, dy: 0.5)))
        see(el("backToLive"), "dragging back leaves live and offers Back to live")
        XCTAssertFalse(app.staticTexts["Now"].exists, "the info row shows the frame's time, not Now")
        shot("scrubbed")
        let t0 = screenWords
        tap(button("Next frame"), "Next frame")
        tap(button("Previous frame"), "Previous frame")
        tap(button("Previous frame"), "Previous frame")
        XCTAssertNotEqual(t0, screenWords, "stepping moves to another frame")
        // Jump to layer.
        let jl = el("jumpToLayer")
        if jl.isEnabled {
            jl.tap()
            see(app.alerts["Jump to layer"], "it asks for a layer")
            XCTAssertTrue(app.alerts.staticTexts.matching(NSPredicate(format: "label CONTAINS 'covers layers'")).firstMatch.exists)
            app.alerts.textFields.firstMatch.typeText("1")
            app.alerts.buttons["Go"].tap()
            see(text("Layer"), "it lands on a frame with a layer")
            shot("jumped-layer")
        }
        // First problem and the flag rows.
        let fp = el("jumpFirstProblem")
        XCTAssertTrue(eventually(150, "the plate check's flag is in the recording") { fp.isEnabled })
        fp.tap()
        see(el("backToLive"), "First problem jumps into the recording")
        shot("first-problem")
        tap(el("backToLive"), "Back to live")
        XCTAssertTrue(gone(el("backToLive")), "Back to live returns to live")
        see(app.staticTexts["Now"], "live again")
        covers("ios.playback.scrub")
    }

    // MARK: ios.playback.states

    func testNoRecordingFailedRecordingAndThePastRecordingsPicker() {
        // The first recording list of this run fails (PP_INJECT_RECORDING_FAILURES, as a hub that did not answer): the
        // camera says so in words, and Try again loads it; then an idle printer with nothing recorded says so.
        openPage("voron-bench", env: ["PP_INJECT_RECORDING_FAILURES": "voron-bench:1"])
        tap(app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Open camera'")).firstMatch, "the Voron's camera")
        see(el("closeCamera"), "the camera", 20)
        see(text("Can't load the recording"), "a failed load says so in words", 30)
        shot("failed")
        tap(button("Try again"), "Try again")
        see(el("notRecording"), "Try again loads it: Not recording yet", 30)
        XCTAssertTrue(text("starts saving pictures when a print starts").exists)
        shot("not-recording")
        tap(el("closeCamera"), "Close")
        // After a print ends, the picker lists it with its outcome and switches to it (the "recording" scene: the hub has
        // already recorded 50 minutes of the U1's print).
        Workshop.reset(scenario: "recording:snapmaker-u1")
        openPage("snapmaker-u1")
        tap(hit("barStop"), "Stop")
        tapSettled(el("confirmDialogYes"), "Stop print")
        eventually(30, "the U1 stopped") { Workshop.printState("snapmaker-u1") != "printing" }
        Thread.sleep(forTimeInterval: 5)
        jump("now")
        let cam = el("lastPrintShot").waitForExistence(timeout: 30) ? el("lastPrintShot")
            : app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Open camera'")).firstMatch
        tap(cam, "the camera card")
        let picker = el("recordingPicker")
        see(picker, "the recordings picker", 20)
        let pickerLabel = picker.label
        picker.tap()
        // The menu's items carry the same words as the picker's own label; the item is the one that is not the picker.
        let items = app.buttons.matching(NSPredicate(format: "label CONTAINS[c] 'Newt' AND identifier != 'recordingPicker'"))
        see(items.firstMatch, "the past recording is listed (\(pickerLabel))")
        XCTAssertTrue(items.allElementsBoundByIndex.contains { $0.label.contains("Cancelled") }, "listed with its outcome")
        shot("picker")
        tapSettled(items.allElementsBoundByIndex.last { $0.isHittable } ?? items.firstMatch, "the cancelled newt")
        see(text("Cancelled"), "a recorded frame of the ended print says Cancelled", 20)
        shot("ended-frame")
        covers("ios.playback.states")
    }

    // MARK: ios.picture.tile, ios.picture.viewer

    func testPictureTileOpensTheViewerWhichZoomsPansAndCloses() {
        openPage("voron-bench")
        jump("more")
        tap(find(el("openFiles"), "Files"), "Files")
        let tile = starting("filePicture")
        see(tile, "a file's picture tile", 20)
        XCTAssertTrue(eventually(30, "the tile has its picture") { tile.label == "Picture of the model" })
        shot("tile")
        tile.tap()
        let img = el("pictureViewerImage")
        if !img.waitForExistence(timeout: 10) {
            // A file with a 3D model opens the model viewer instead; that is the tile's other door.
            shot("model-viewer")
            closeSheet()
            return XCTFail("the tile opened something other than the picture viewer")
        }
        shot("viewer")
        let f0 = img.frame
        img.pinch(withScale: 3, velocity: 2)
        Thread.sleep(forTimeInterval: 1)
        shot("pinched")
        img.swipeLeft()
        // Zoomed by the pinch, so the first double tap fits, the next goes in to 2.5 times, and the third fits again.
        img.doubleTap()
        Thread.sleep(forTimeInterval: 1)
        XCTAssertEqual(img.frame.width, f0.width, accuracy: 2, "double tap on a zoomed picture goes back to fit")
        img.doubleTap()
        Thread.sleep(forTimeInterval: 1)
        XCTAssertEqual(img.frame.width, f0.width * 2.5, accuracy: 5, "double tap on a fitted picture zooms in 2.5 times")
        img.doubleTap()
        Thread.sleep(forTimeInterval: 1)
        XCTAssertEqual(img.frame.width, f0.width, accuracy: 2, "double tap toggles back to fit")
        // A short pull springs back; a long one closes.
        img.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).press(forDuration: 0.1,
            thenDragTo: img.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.56)))
        Thread.sleep(forTimeInterval: 1)
        XCTAssertTrue(img.exists, "a short pull springs back")
        tapWhereItIs(el("pictureViewerClose"), "Close")
        XCTAssertTrue(gone(img), "Close dismisses")
        tile.tap()
        see(img, "open again")
        img.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.4)).press(forDuration: 0.1,
            thenDragTo: img.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 1.6)))
        XCTAssertTrue(gone(img), "a long pull down closes")
        covers("ios.picture.viewer")

        // A tile with no picture explains why.
        let why = el("filePictureWhy")
        if why.waitForExistence(timeout: 5) {
            why.tap()
            see(el("filePictureWhyText"), "Why says the reason")
        }
        covers("ios.picture.tile")
    }

    // MARK: user.pic.no-rainbow

    func testNoPictureOutsideLayersIsARainbowHeightRamp() {
        // The detector itself must fire on a ramp and stay quiet on the workshop's two-colour model art.
        var ramp = [UInt8](); for x in 0..<300 { let h = Double(x) / 300 * 240; let c = UIColor(hue: (240 - h) / 360, saturation: 1, brightness: 1, alpha: 1)
            var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0; c.getRed(&r, green: &g, blue: &b, alpha: &a)
            ramp += [UInt8(r * 255), UInt8(g * 255), UInt8(b * 255), 255] }
        let rb = Self.hueBands((w: 300, h: 1, rgba: ramp))
        XCTAssertTrue(Self.isRainbow(rb.bands, saturated: rb.saturated), "the detector sees a blue-to-red ramp: \(rb)")
        var checked = 0
        func checkAll(_ screen: String) {
            for t in app.descendants(matching: .any).matching(identifier: "filePicture").allElementsBoundByIndex.prefix(12)
            where t.frame.width > 30 && app.windows.firstMatch.frame.contains(t.frame) {
                guard let px = pixels(t) else { continue }
                let r = Self.hueBands(px)
                XCTAssertFalse(Self.isRainbow(r.bands, saturated: r.saturated), "\(screen): a rainbow picture: \(r)")
                checked += 1
            }
        }
        launch()
        tab("Printers"); see(el("printerCard-sv08-max"), "Printers", 60); Thread.sleep(forTimeInterval: 6)
        checkAll("Printers")
        tab("Jobs"); Thread.sleep(forTimeInterval: 6); checkAll("Jobs")
        tab("Make"); Thread.sleep(forTimeInterval: 6); checkAll("Make")
        openPage("sv08-max", relaunch: false); Thread.sleep(forTimeInterval: 4); checkAll("printer page")
        jump("more"); tap(find(el("openFiles"), "Files"), "Files"); Thread.sleep(forTimeInterval: 6); checkAll("Files")
        shot("files-pictures")
        XCTAssertGreaterThan(checked, 3, "pictures were checked")
        covers("user.pic.no-rainbow")
    }

    // MARK: user.pic.failed-retries

    func testAFailedPictureRetriesByItselfWithoutReopening() {
        // Each Voron cube tile's first four picture requests fail (PP_INJECT_PICTURE_FAILURES, that file only, counted per
        // tile); the tile must come good on its own, on the same open screen. The cube is red, so "has its picture" is "has
        // red in it". The tile asks at once and then 2, 4, 8 and 15 s apart (FilePicture.retryAfterFailure): asks at 0, 2, 6
        // and 14 s fail, the one at about 29 s succeeds, well inside the 90 s below. Per tile: as a count for the whole run,
        // the printer page's own Files panel (the same file, the same address) used up all three failures before this Files
        // screen opened, and its tile showed the picture at once.
        openPage("voron-bench", env: ["PP_INJECT_PICTURE_FAILURES": "thumbnail?path=Voron_cube:4"])
        jump("more")
        tap(find(el("openFiles"), "Files"), "Files")
        let name = text("Voron cube ABS")
        see(name, "the Voron cube in Files", 20)
        func tile() -> XCUIElement? {
            app.descendants(matching: .any).matching(identifier: "filePicture").allElementsBoundByIndex
                .min { abs($0.frame.midY - name.frame.midY) < abs($1.frame.midY - name.frame.midY) }
        }
        func red() -> Double { tile().flatMap { pixels($0) }.map { Self.hueBands($0).bands[0] * Self.hueBands($0).saturated } ?? 0 }
        Thread.sleep(forTimeInterval: 2)
        let early = red()
        shot("failed")
        XCTAssertLessThan(early, 0.01, "while its requests fail the tile has no picture (red \(early))")
        XCTAssertTrue(eventually(90, "the picture appears without reopening the screen") { red() > 0.02 })
        shot("recovered")
        covers("user.pic.failed-retries")
    }

    // MARK: user.pic.neutral-grey-no-orca-orange

    /// The workshop's "orca-file" scene: a Library G-code with no picture of its own, in Orca's stock #F2754E, with a
    /// skirt, brim, support and purge line (tools/workshop/scenarios.py), which the hub has to draw itself.
    func testAnOrangeOrUncolouredFileRendersNeutralGreyWithoutSkirtTowerOrPurge() {
        Workshop.reset(scenario: "orca-file:library")
        launch()
        // A G-code is in the PrinterPilot folder, behind Make's "From a file", one row per file with its picture.
        tab("Make")
        tap(el("makeFromAFile"), "From a file")
        let row = find(starting("folderFile-Orca_default_block"), "the Orca file in the PrinterPilot folder", swipes: 14)
        func tile() -> XCUIElement? {
            app.descendants(matching: .any).matching(identifier: "filePicture").allElementsBoundByIndex
                .filter { $0.frame.width > 20 }
                .min { abs($0.frame.midY - row.frame.midY) < abs($1.frame.midY - row.frame.midY) }
        }
        XCTAssertTrue(eventually(120, "the hub's drawing arrives") { tile().map { self.distinctColours($0) > 12 } ?? false })
        guard let target = tile() else { return XCTFail("no picture tile on the Orca file's row") }
        shot("orca-file")
        guard let px = pixels(target) else { return XCTFail("no pixels") }
        var orange = 0, grey = 0, total = 0, minX = Int.max, maxX = 0, minY = Int.max, maxY = 0
        var i = 0
        let bg = (Int(px.rgba[0]), Int(px.rgba[1]), Int(px.rgba[2]))
        let pictureRows = px.h
        while i < px.w * pictureRows * 4 {
            let r = Int(px.rgba[i]), g = Int(px.rgba[i + 1]), b = Int(px.rgba[i + 2])
            let p = i / 4, x = p % px.w, y = p / px.w
            i += 4 * 2
            total += 1
            if r > 180, g > 70, g < 170, b < 120, r - b > 100 { orange += 1 }
            let isBg = abs(r - bg.0) + abs(g - bg.1) + abs(b - bg.2) < 30
            if !isBg, abs(r - g) < 22, abs(g - b) < 22, r < 230, r > 40 {
                grey += 1; minX = min(minX, x); maxX = max(maxX, x); minY = min(minY, y); maxY = max(maxY, y)
            }
        }
        XCTAssertLessThan(Double(orange) / Double(max(total, 1)), 0.005, "no Orca orange in the picture (\(orange) of \(total))")
        XCTAssertGreaterThan(Double(grey) / Double(max(total, 1)), 0.02, "the model is drawn in neutral grey (\(grey) of \(total))")
        // With the skirt, tower and purge line drawn, the cube would be a speck in a plate-wide picture; without them it fills it.
        if grey > 0 {
            let span = Double(max(maxX - minX, maxY - minY)) / Double(max(px.w, px.h))
            XCTAssertGreaterThan(span, 0.25, "the picture is framed on the part alone, not the skirt, tower and purge line (span \(span))")
        }
        shot("orange-file-big")
        covers("user.pic.neutral-grey-no-orca-orange")
    }
}
