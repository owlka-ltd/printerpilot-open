import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// THE PROGRESS BAR ON A PRINTING CARD SPANS THE WHOLE PRINT.
///
/// A U1 on "Layer 3/1040" drew a FULL bar with the "now" dot at the far right and labels L0 L1 L2 L3, because the card reused
/// the camera recording's timeline, whose span is the frames recorded so far. These pin the whole-print arithmetic and, on a
/// real hosted view, that the right of the bar is an empty track for a print that has only just started.
@MainActor
final class CardBarTests: XCTestCase {
    // MARK: pure rules

    func testNowIsLayerOverTotalNotTheRightEnd() {
        let f = CardBar.nowFraction(layer: 3, totalLayers: 1040, progress: 0.9, elapsedS: nil, remainingS: nil)
        XCTAssertEqual(f ?? -1, 3.0 / 1040.0, accuracy: 1e-9, "3 of 1040 layers is 0.3% of the bar, whatever progress says")
        XCTAssertEqual(CardBar.nowFraction(layer: 45, totalLayers: 220, progress: nil, elapsedS: nil, remainingS: nil) ?? -1, 45.0 / 220.0, accuracy: 1e-9)
    }

    func testFallsBackToProgressThenToElapsedOverTotalTime() {
        XCTAssertEqual(CardBar.nowFraction(layer: nil, totalLayers: nil, progress: 0.25, elapsedS: 10, remainingS: 10) ?? -1, 0.25, accuracy: 1e-9)
        XCTAssertEqual(CardBar.nowFraction(layer: nil, totalLayers: 0, progress: nil, elapsedS: 600, remainingS: 1800) ?? -1, 0.25, accuracy: 1e-9)
        XCTAssertNil(CardBar.nowFraction(layer: nil, totalLayers: nil, progress: nil, elapsedS: nil, remainingS: nil))
    }

    func testAxisSpansTheWholePrint() {
        let a = CardBar.axis(totalLayers: 1040)
        XCTAssertEqual(a.map { $0.layer }, [0, 260, 520, 780, 1040])
        XCTAssertEqual(a.map { $0.fraction }, [0, 0.25, 0.5, 0.75, 1])
        XCTAssertTrue(CardBar.axis(totalLayers: nil).isEmpty)
    }

    func testAFingerCanOnlyLandOnTheRecordedPart() {
        // Print is 20% done. Touching 10% of the bar is halfway through the recording; touching 90% is its last frame.
        XCTAssertEqual(CardBar.recordingFraction(forBar: 0.10, now: 0.2), 0.5, accuracy: 1e-9)
        XCTAssertEqual(CardBar.recordingFraction(forBar: 0.90, now: 0.2), 1.0, accuracy: 1e-9)
        XCTAssertEqual(CardBar.recordingFraction(forBar: 0.5, now: 0), 0)
        XCTAssertEqual(CardBar.barPosition(forRecording: 1, now: 0.2), 0.2, accuracy: 1e-9)
    }

    func testCardUsesJobFieldsAndShowsTheEta() {
        var job = Printer.Job(file: "helmet.gcode", progress: 0.003, layer: 3, totalLayers: 1040)
        job.etaAt = Date(timeIntervalSince1970: 1_767_000_000)
        let w = CardTimeline.wholePrint(job)
        XCTAssertEqual(w?.now ?? -1, 3.0 / 1040.0, accuracy: 1e-9)
        XCTAssertEqual(w?.totalLayers, 1040)
        XCTAssertTrue(w?.endCaption?.hasPrefix("ETA ") ?? false)
    }

    // MARK: hosted

    private let size = CGSize(width: 390, height: 120)

    private func model() -> PlaybackModel {
        let t0 = Date(timeIntervalSince1970: 1_767_000_000)
        let entries = (0...3).map { IndexEntry(at: t0.addingTimeInterval(Double($0) * 60), layer: $0, state: .printing, thumbUrl: "t\($0)", frameUrl: "f\($0)") }
        return PlaybackModel(entries: entries, flags: [])
    }

    private func render(_ whole: ScrubberView.WholePrint?) -> UIImage {
        let view = ScrubberView(model: model(), selectedIndex: 3, isLive: true, wholePrint: whole, onScrub: { _ in }, onEnd: {})
            .padding(.horizontal, 16).frame(width: size.width, height: size.height, alignment: .top).background(Color.white)
        let host = UIHostingController(rootView: view)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.4))
        let image = UIGraphicsImageRenderer(size: size).image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
        window.isHidden = true
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/cardbar-\(whole == nil ? "old" : "whole").png"))
        }
        return image
    }

    private func pixel(_ image: UIImage, _ x: Int, _ y: Int) -> (r: Int, g: Int, b: Int) {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        let i = (y * w + x) * 4
        return (Int(data[i]), Int(data[i + 1]), Int(data[i + 2]))
    }

    private func isEmptyTrack(_ p: (r: Int, g: Int, b: Int)) -> Bool {
        // Theme.chartSurface, light: #F5F1ED = (245, 241, 237)
        abs(p.r - 245) < 6 && abs(p.g - 241) < 6 && abs(p.b - 237) < 6
    }

    /// The centre of the 10 pt track, in points from the top of the hosted view, FOUND in the picture rather than hard-coded.
    /// It was a constant (51), read off one simulator's screenshot; the hosting window's top inset differs between simulator
    /// devices, so the track sat at 43 pt on the iPhone 17e and every probe hit white. The first row at x = 200 that is not
    /// white is the track (the dot's shadow reaches neither end's x = 200, and the labels are below the bar).
    private func trackY(_ image: UIImage) -> Int {
        let s = Int(image.scale)
        for y in 0..<(Int(size.height) * s) {
            let p = pixel(image, 200 * s, y)
            if p.r < 248 || p.g < 248 || p.b < 248 { return y / s + 5 }
        }
        XCTFail("no track found in the rendered picture")
        return 0
    }

    private func isDot(_ p: (r: Int, g: Int, b: Int)) -> Bool { p.r > 170 && p.g < 120 && p.b < 120 }

    func testAtLayer3Of1040TheDotIsAtTheLeftAndTheRestIsAnEmptyTrack() {
        let img = render(ScrubberView.WholePrint(now: 3.0 / 1040.0, totalLayers: 1040, endCaption: nil))
        let s = Int(img.scale), y = trackY(img) * s
        XCTAssertTrue(isDot(pixel(img, 30 * s, y)), "the now-dot sits at the left for 3/1040; got \(pixel(img, 30 * s, y))")
        XCTAssertFalse(isDot(pixel(img, 358 * s, y)), "and is not at the right end")
        XCTAssertTrue(isEmptyTrack(pixel(img, 300 * s, y)), "the right of the bar must be unfilled; got \(pixel(img, 300 * s, y))")
        XCTAssertTrue(isEmptyTrack(pixel(img, 200 * s, y)), "so must the middle")
    }

    func testTheOldCameraTimelineIsFullWithTheDotAtTheRight() {
        // Control, the reported bug shape: with no whole-print span "now" is the recording's right end.
        let img = render(nil)
        let s = Int(img.scale), y = trackY(img) * s
        XCTAssertTrue(isDot(pixel(img, 358 * s, y)), "dot at the right end; got \(pixel(img, 358 * s, y))")
        XCTAssertFalse(isEmptyTrack(pixel(img, 300 * s, y)), "bar filled to the right")
        XCTAssertFalse(pixel(img, 300 * s, y) == (255, 255, 255))
    }

    /// Review of #439: the end label "L1040 · ETA 14:05" was CENTRED on the bar's end, so half of it ran past the bar into
    /// the card's padding and was cut by the card's edge. It must end inside the bar, and still be there.
    func testTheEtaLabelEndsInsideTheBarAndIsNotCut() {
        let img = render(ScrubberView.WholePrint(now: 0.3, totalLayers: 1040, endCaption: "ETA 14:05"))
        let s = Int(img.scale)
        let cg = img.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        let ink: (Int, Int) -> Bool = { x, y in
            let i = (y * w + x) * 4
            return data[i] < 200 || data[i + 1] < 200 || data[i + 2] < 200
        }
        var inMargin = 0, nearEnd = 0
        // Below the track (the labels' row) only: the track's own dot may sit anywhere along it.
        for y in stride(from: 58 * s, to: min(Int(size.height) * s, h), by: 1) {
            for x in stride(from: (Int(size.width) - 16) * s, to: min(Int(size.width) * s, w), by: 1) where ink(x, y) { inMargin += 1 }
            for x in stride(from: (Int(size.width) - 80) * s, to: (Int(size.width) - 16) * s, by: 1) where ink(x, y) { nearEnd += 1 }
        }
        XCTAssertEqual(inMargin, 0, "the end label runs past the bar into the card's padding")
        XCTAssertGreaterThan(nearEnd, 20, "the end label is not drawn at the bar's end")
    }
}
