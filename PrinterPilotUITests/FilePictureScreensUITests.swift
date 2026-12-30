import XCTest
import UIKit

/// WHAT THE CUSTOMER SEES: the real app, in the simulator, on the Printers and Jobs screens, as PIXELS from a screenshot. (every
/// print and file is accompanied by an image of that file.) The mock hub answers a picture request the way the real hub mixes its
/// answers: the slicer's picture for most (never a camera frame), a sentence for one in seven. These tests only navigate; every
/// assertion is about colours in the screenshot, not about an accessibility element, because an accessibility query certified a
/// button this week that the phone never drew.
final class FilePictureScreensUITests: XCTestCase {
    private let app = XCUIApplication()

    /// The five colours `MockImages.modelPicture` paints its figure in.
    private static let palette: [(Int, Int, Int)] = [(0xE8, 0x74, 0x3B), (0x3B, 0x82, 0xE8), (0x34, 0xA8, 0x53), (0xB1, 0x4F, 0xE0), (0xE8, 0xB9, 0x3B)]

    override func setUpWithError() throws {
        continueAfterFailure = false
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state"]
        app.launch()
        XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 20))
    }
    override func tearDownWithError() throws { app.terminate() }

    private func shot(_ name: String) -> UIImage {
        Thread.sleep(forTimeInterval: 2.5)        // pictures arrive after the rows do
        let image = XCUIScreen.main.screenshot().image
        let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"] ?? "/tmp/pp-every-file-shots"
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
        return image
    }

    /// How many pixels in the left `fraction` of the screen are one of the figure colours (the model pictures).
    private func pictureInk(_ image: UIImage, leftFraction: Double = 0.34, rowsFrom: Double = 0, rowsTo: Double = 1,
                            columnsFrom: Double = 0) -> Int {
        guard let cg = image.cgImage else { return 0 }
        let w = cg.width, h = cg.height
        var d = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &d, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        var n = 0
        // Clamped: a card read mid-layout can report a frame past the bottom of the screen, and reading past the
        // buffer crashed the whole runner ("Index out of range") instead of failing this one assertion.
        let fromRow = max(0, min(h, Int(Double(h) * rowsFrom))), toRow = max(0, min(h, Int(Double(h) * rowsTo)))
        for y in stride(from: fromRow, to: toRow, by: 2) {
            for x in stride(from: max(0, Int(Double(w) * columnsFrom)), to: min(w, Int(Double(w) * leftFraction)), by: 2) {
                let i = (y * w + x) * 4
                let p = (Int(d[i]), Int(d[i + 1]), Int(d[i + 2]))
                if Self.palette.contains(where: { abs($0.0 - p.0) < 14 && abs($0.1 - p.1) < 14 && abs($0.2 - p.2) < 14 }) { n += 1 }
            }
        }
        return n
    }

    /// PRINTERS: a printing card shows what it is making, not (only) a photo of the machine.
    /// Since #104 the card's photo hero is the PRINTER and the model is drawn UNDER it (`cardRender-<id>`); this test read
    /// the top 90 pt under `printerCard-<id>`, which is now only the name row and the top of the printer photo, so it saw
    /// 0 px of model. It now reads inside the render's own frame.
    /// MUTANT: drop `render` from the card in `PrinterRows.swift` (the element is gone), or make that FilePicture's
    /// request ask for nothing (the frame is there and holds no model).
    func testThePrintersScreenShowsWhatEachPrinterIsMaking() {
        XCTAssertTrue(app.buttons["printerCard-sv08-max"].waitForExistence(timeout: 20))
        let render = app.descendants(matching: .any)["cardRender-sv08-max"].firstMatch
        // The card can sit below the fold ("Needs you" and the paused U1's own card come first); scroll as a person would.
        let tabTop = app.tabBars.firstMatch.frame.minY
        for _ in 0..<8 where !render.exists || render.frame.maxY > tabTop { app.swipeUp(velocity: .slow) }
        XCTAssertTrue(render.exists, "the SV08 Max card draws the model being printed")
        XCTAssertLessThanOrEqual(render.frame.maxY, tabTop, "the model picture is on screen")
        // Only the SV08 Max card is printing normally (the other two printing cards are in "Needs you"). The frame is used to
        // FIND the picture; the verdict is its pixels.
        let f = render.frame, screen = app.frame
        let image = shot("printers")
        let ink = pictureInk(image, leftFraction: Double(f.maxX / screen.width),
                             rowsFrom: Double(f.minY / screen.height), rowsTo: Double(f.maxY / screen.height),
                             columnsFrom: Double(f.minX / screen.width))
        XCTAssertGreaterThan(ink, 150, "the SV08 Max card shows the model it is printing (saw \(ink) px)")
    }

    /// JOBS: the running print, the queue and the finished prints each have a picture beside them.
    /// MUTANT: remove the `FilePicture(` from `JobsView.finishedRow` AND `runningRow`.
    func testTheJobsScreenShowsAPictureBesideEveryPrint() {
        app.tabBars.buttons["Jobs"].tap()
        Thread.sleep(forTimeInterval: 3)         // the screen's own loading; the shots below read what it drew
        let top = pictureInk(shot("jobs-top"))
        XCTAssertGreaterThan(top, 150, "the running print and the queue show pictures (saw \(top) px)")
        app.swipeUp(); app.swipeUp()
        let lower = pictureInk(shot("jobs-finished"))
        XCTAssertGreaterThan(lower, 150, "the finished prints show pictures (saw \(lower) px)")
    }

    /// A FILE ROW STILL OPENS WHEN ITS PICTURE IS WHAT THE FINGER LANDS ON. `FilePicture` sits inside the Button of
    /// nearly every file row; a tap gesture left on a tile that already shows its picture swallowed the tap, so
    /// `SliceFlowUITests/testOpenAFileOffersToSliceIt` went red on main after #66. This taps the PICTURE itself, which is
    /// the first place a thumb goes, and asks for the next screen.
    /// MUTANT: in `FilePicture.canExplainOnTap` return true.
    func testTappingAFilesPictureOpensTheFile() {
        openMakeSource(app, "prepare").tap()
        let place = app.descendants(matching: .any)["place-desktop"].firstMatch
        XCTAssertTrue(place.waitForExistence(timeout: 10))
        place.tap()
        let row = app.descendants(matching: .any)["file-benchy.3mf"].firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 10))
        let picture = row.descendants(matching: .any)["filePicture"].firstMatch
        XCTAssertTrue(picture.waitForExistence(timeout: 10), "the row shows its picture")
        picture.tap()
        XCTAssertTrue(app.descendants(matching: .any)["folderChoice-leave"].firstMatch.waitForExistence(timeout: 15),
                      "tapping the picture in a file row opens the file, which asks where it should live")
    }

    /// A ROW THUMBNAIL WITH NO PICTURE STILL OPENS THE FILE, and its reason is reachable by a long press. Opening always
    /// wins on a row thumbnail; the same thumbnail must not open the file when it has a picture and refuse when it does
    /// not. Some finished prints have no picture in the mock hub. MUTANTS: (1) make the modifier a `.onTapGesture {
    /// showWhy = true }` -> the tap never opens; (2) remove the long press / popover -> the reason is unreachable.
    func testAPicturelessRowThumbnailOpensTheFileAndItsReasonIsOnLongPress() {
        app.tabBars.buttons["Jobs"].tap()
        Thread.sleep(forTimeInterval: 3)         // pictures arrive after the rows do
        // The running Snapmaker U1 print has no picture in the mock hub ("no photos, no file"). Its row opens the print
        // from a tap anywhere on it, thumbnail included.
        let row = app.descendants(matching: .any)["queueRow-u1"].firstMatch
        for _ in 0..<6 where !row.exists { app.swipeUp() }
        XCTAssertTrue(row.waitForExistence(timeout: 10))
        let picture = row.descendants(matching: .any)["filePicture"].firstMatch
        XCTAssertTrue(picture.waitForExistence(timeout: 10))
        let deadline = Date().addingTimeInterval(15)
        while !picture.label.hasPrefix("No picture") && Date() < deadline { Thread.sleep(forTimeInterval: 0.5) }
        XCTAssertTrue(picture.label.hasPrefix("No picture"), "precondition: this thumbnail has no picture (\(picture.label))")

        // The reason is reachable, and does not open the file.
        picture.press(forDuration: 1.0)
        let why = app.descendants(matching: .any)["filePictureWhyText"].firstMatch
        XCTAssertTrue(why.waitForExistence(timeout: 5), "a long press on a picture-less thumbnail says why")
        XCTAssertFalse(app.descendants(matching: .any)["jobDetail"].firstMatch.exists, "reading why does not open the file")
        // Dismiss the popover by tapping away from it.
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.05, dy: 0.5)).tap()
        XCTAssertTrue(app.descendants(matching: .any)["filePictureWhyText"].firstMatch.waitForNonExistence(timeout: 5))

        // A plain tap on the very same thumbnail opens the file.
        XCTAssertTrue(picture.waitForExistence(timeout: 5))
        picture.tap()
        XCTAssertTrue(app.descendants(matching: .any)["jobDetail"].firstMatch.waitForExistence(timeout: 10),
                      "tapping a picture-less row thumbnail opens the file, like one with a picture")
    }

    /// THE COMBINATION THAT BROKE #69: a picture-less thumbnail inside a REAL Button row. A quick tap opens the file; a
    /// long press explains and does not. `file-benchy.3mf` is a genuine Button; pictures are forced off for the run.
    /// MUTANTS: add `.onTapGesture { showWhy = true }` beside the long press (tap no longer opens); remove the long press.
    func testAPicturelessThumbnailInsideARealButtonRowOpensOnTapAndExplainsOnLongPress() {
        app.terminate()
        app.launchArguments = ["--uitesting", "--mockhub", "--reset-ui-state", "--mockhub-no-pictures"]
        app.launch()
        XCTAssertTrue(app.tabBars.firstMatch.waitForExistence(timeout: 20))
        openMakeSource(app, "prepare").tap()
        let place = app.descendants(matching: .any)["place-desktop"].firstMatch
        XCTAssertTrue(place.waitForExistence(timeout: 10))
        place.tap()
        let row = app.buttons["file-benchy.3mf"]
        XCTAssertTrue(row.waitForExistence(timeout: 10), "the file row is a real Button")
        let picture = row.descendants(matching: .any)["filePicture"].firstMatch
        XCTAssertTrue(picture.waitForExistence(timeout: 10))
        let deadline = Date().addingTimeInterval(15)
        while !picture.label.hasPrefix("No picture") && Date() < deadline { Thread.sleep(forTimeInterval: 0.5) }
        XCTAssertTrue(picture.label.hasPrefix("No picture"), "precondition: no picture (\(picture.label))")
        let opened = app.descendants(matching: .any)["folderChoice-leave"].firstMatch

        // Tapping the "i" says why too, and does not open the file.
        let info = row.descendants(matching: .any)["filePictureWhy"].firstMatch
        XCTAssertTrue(info.waitForExistence(timeout: 5), "a small picture-less tile shows its i")
        info.tap()
        XCTAssertTrue(app.descendants(matching: .any)["filePictureWhyText"].firstMatch.waitForExistence(timeout: 5),
                      "tapping the i says why")
        XCTAssertFalse(opened.exists, "the i does not open the file")
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.05, dy: 0.5)).tap()
        XCTAssertTrue(app.descendants(matching: .any)["filePictureWhyText"].firstMatch.waitForNonExistence(timeout: 5))

        picture.press(forDuration: 1.0)
        XCTAssertTrue(app.descendants(matching: .any)["filePictureWhyText"].firstMatch.waitForExistence(timeout: 5),
                      "a long press on the thumbnail says why")
        XCTAssertFalse(opened.exists, "reading why does not open the file")
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.05, dy: 0.5)).tap()
        XCTAssertTrue(app.descendants(matching: .any)["filePictureWhyText"].firstMatch.waitForNonExistence(timeout: 5))

        XCTAssertTrue(picture.waitForExistence(timeout: 5))
        picture.tap()
        XCTAssertTrue(opened.waitForExistence(timeout: 15), "a quick tap on the picture-less thumbnail opens the file")
    }
}
