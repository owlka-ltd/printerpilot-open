import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// And: a card that read "Needs attention. Recording is working again just now. Earlier: No pictures..."
///
/// Part 1 is the rules (pure functions). Part 2 hosts the real `AlertsView` in a real window and reads
/// pixels, because an accessibility query certified a button this week that his phone never drew.
@MainActor
final class AlertLifecycleTests: XCTestCase {
    private let now = Date(timeIntervalSince1970: 1_767_000_000)

    private func alert(_ id: String, level: AlertLevel = .error, text: String = "Something is wrong.",
                       ago: TimeInterval = 60, resolution: String? = nil, dismissed: Bool? = nil) -> PrinterAlert {
        let resolved = resolution != nil
        return PrinterAlert(id: FlexString(id), at: now.addingTimeInterval(-ago), level: resolved ? .info : level, text: text,
                            live: resolved ? false : nil,
                            resolvedAt: resolved ? now.addingTimeInterval(-ago / 2) : nil,
                            resolution: resolution, dismissed: dismissed)
    }

    private func printer(alerts: [PrinterAlert] = [], history: [PrinterAlert] = [], state: PrinterState = .printing) -> Printer {
        var p = Printer(id: "u1", name: "Snapmaker U1", family: .moonraker, brand: "S", model: "U1",
                        shape: .corexy_enclosed, tier: .control, online: true, state: state,
                        job: .init(file: "Macaroon_fidget-U1.gcode", startedAt: nil, progress: 0.5), alerts: alerts)
        p.alertHistory = history
        return p
    }

    private let recovery = "Recording is working again just now. Earlier: No pictures have been saved from Snapmaker U1 for about 41 min."

    // MARK: 1. The rules

    /// MUTANT: `isRecovery` returns false.
    func testARecoveryIsNotPresentedAsNeedingAttention() {
        let p = printer(alerts: [alert("recording-stopped", text: recovery, resolution: "recording_back")])
        XCTAssertTrue(AlertFeed.items(printers: [p], now: now).isEmpty, "it asks nothing of him, so it is not a card")
        XCTAssertEqual(AlertReadState(defaults: UserDefaults(suiteName: "pp.t.\(UUID())")!)
            .unreadCount(AlertFeed.items(printers: [p], now: now)), 0, "no badge, no unread dot, no banner")
        XCTAssertTrue(PrinterGroups.needsYou(printers: [p]).isEmpty, "and nothing under Needs you")
        let quiet = AlertFeed.history(printers: [p])
        XCTAssertEqual(quiet.count, 1, "but it is not lost: it is in the quiet record")
        XCTAssertTrue(quiet[0].recovered)
    }

    /// MUTANT: `recoveryResolutions` also contains "print_failed".
    func testAnAlertThatGenuinelyNeedsActionStillAppears() {
        let live = alert("hms-1", text: "Nozzle clogged.")
        let died = alert("print-error-1", text: "This stopped your print 4 min ago.", resolution: "print_failed")
        let unknown = alert("weird", text: "Odd.", resolution: "something_new")
        let p = printer(alerts: [live, died, unknown])
        XCTAssertEqual(Set(AlertFeed.items(printers: [p], now: now).map(\.text)),
                       ["Nozzle clogged.", "This stopped your print 4 min ago.", "Odd."],
                       "a live fault, a dead print and a resolution we do not know all still reach him")
        XCTAssertTrue(AlertFeed.history(printers: [p]).isEmpty)
    }

    /// MUTANT: drop the `standing` filter in `history`.
    func testARecoveryIsNotDrawnBesideTheSameAlertStandingAgain() {
        let p = printer(alerts: [alert("recording-stopped"), alert("recording-stopped", text: recovery, resolution: "recording_back")])
        XCTAssertEqual(AlertFeed.items(printers: [p], now: now).count, 1)
        XCTAssertTrue(AlertFeed.history(printers: [p]).isEmpty)
    }

    func testEveryRecoveryEndingTheHubCanProduceIsQuietAndNothingElseIs() {
        for r in ["recording_back", "plate_back", "no_longer_reported", "recovered", "job_ended", "print_ended", "evicted"] {
            XCTAssertTrue(AlertFeed.isRecovery(alert("a", resolution: r)), r)
        }
        for r in ["print_failed", "cleared_by_hand", "unheard-of"] {
            XCTAssertFalse(AlertFeed.isRecovery(alert("a", resolution: r)), r)
        }
        XCTAssertFalse(AlertFeed.isRecovery(alert("a")), "a live alert is never a recovery")
    }

    /// MUTANT: `printersToClear` back to `!$0.alerts.isEmpty`.
    func testClearIsSentForAPrinterThatHoldsOnlyEarlierRows() {
        let onlyOld = printer(history: [alert("old", ago: 6 * 86_400, resolution: "no_longer_reported")])
        var nothing = printer(); nothing.id = "empty"
        var dismissedOnly = printer(history: [alert("gone", resolution: "no_longer_reported", dismissed: true)]); dismissedOnly.id = "d"
        XCTAssertEqual(AlertFeed.printersToClear([onlyOld, nothing, dismissedOnly]).map(\.id), ["u1"])
    }

    /// The mock mirrors the hub: after a full Clear nothing is left to draw, "Earlier" included.
    func testAFullClearLeavesNothingInEarlier() async throws {
        let hub = MockHub(ticking: false)
        let p = printer(alerts: [alert("a")], history: [alert("old1", ago: 5 * 86_400, resolution: "no_longer_reported"),
                                                         alert("old2", ago: 6 * 86_400, resolution: "no_longer_reported")])
        await hub.replacePrinters([p])
        try await hub.clearAlerts(printerId: "u1", scope: .all)
        let after = try await hub.printers()
        XCTAssertTrue(AlertFeed.items(printers: after, now: now).isEmpty)
        XCTAssertTrue(AlertFeed.history(printers: after).isEmpty, "the oldest rows are gone too")
    }

    // MARK: 2. What is actually drawn

    private let size = CGSize(width: 390, height: 844)

    private func render<V: View>(_ name: String, _ content: V) -> UIImage {
        let host = UIHostingController(rootView: content)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.backgroundColor = .white
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.8))
        let image = UIGraphicsImageRenderer(size: size).image { _ in
            window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
        }
        window.isHidden = true
        return image
    }

    private func pixels(_ image: UIImage) -> (w: Int, h: Int, data: [UInt8]) {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        return (w, h, data)
    }

    /// Count near-black pixels (an ENABLED nav-bar button's label; a disabled one is drawn pale grey) in a region given in points.
    private func bluePixels(_ image: UIImage, x: ClosedRange<Int>, y: ClosedRange<Int>) -> Int {
        let (w, _, d) = pixels(image)
        let s = Int(image.scale)
        var n = 0
        for py in (y.lowerBound * s)...(y.upperBound * s) {
            for px in (x.lowerBound * s)...(x.upperBound * s) {
                let i = (py * w + px) * 4
                let r = Int(d[i]), g = Int(d[i + 1]), b = Int(d[i + 2])
                if r < 90 && g < 90 && b < 90 { n += 1 }
            }
        }
        return n
    }

    private func host(_ printers: [Printer]) async -> some View {
        let hub = MockHub(ticking: false)
        await hub.replacePrinters(printers)
        let app = AppModel(hub: hub)
        await app.store.refresh()
        return AlertsView().environmentObject(app).environmentObject(app.store).environmentObject(app.alertsRead)
    }

    /// THE BUG IN HIS SCREENSHOT: six old rows listed under EARLIER and Clear drawn grey.
    /// MUTANT: `.disabled(rows.isEmpty || clearing)` (the old condition).
    func testClearIsDrawnEnabledWhenOnlyEarlierRowsAreListed() async {
        let old = (0..<6).map { alert("old\($0)", text: "AMS lite slot 3 filament may be tangled.", ago: Double(5 + $0 % 2) * 86_400,
                                       resolution: "no_longer_reported") }
        let img = render("alerts-earlier-only", await host([printer(alerts: [], history: old)]))
        // Since the design pass Clear is a squared chip in the shared sheet bar, left of the Close chip (which is always dark),
        // so only the Clear chip's own square is measured: its dark glyph, or the faded one when disabled.
        let enabled = bluePixels(img, x: 298...330, y: 50...110)
        let empty = render("alerts-empty", await host([printer()]))
        let disabled = bluePixels(empty, x: 298...330, y: 50...110)
        XCTAssertGreaterThan(enabled, 40, "Clear must be drawn dark (enabled) when there are rows to clear")
        XCTAssertEqual(disabled, 0, "and grey when there is nothing at all, so the check can tell the two apart")
    }

    /// Count pixels in the warning-triangle family (red, orange, amber) inside the list area.
    private func warningPixels(_ image: UIImage) -> Int {
        let (w, _, d) = pixels(image)
        let s = Int(image.scale)
        var n = 0
        for py in (110 * s)..<(700 * s) {
            for px in 0..<(390 * s) {
                let i = (py * w + px) * 4
                let r = Int(d[i]), g = Int(d[i + 1]), b = Int(d[i + 2])
                if r > 190 && r - b > 90 && g < 200 { n += 1 }       // red / orange / amber, not green/blue/grey
            }
        }
        return n
    }

    /// His card: a recovery must not wear a warning colour. A real fault beside it must.
    /// MUTANT: `isRecovery` returns false (the recovery is then a live-looking card).
    func testARecoveryIsDrawnQuietAndARealFaultIsDrawnLoud() async {
        let rec = render("alerts-recovery-only", await host([printer(alerts: [alert("recording-stopped", text: recovery, resolution: "recording_back")])]))
        let fault = render("alerts-real-fault", await host([printer(alerts: [alert("hms-1", text: "The nozzle is clogged.")])]))
        XCTAssertEqual(warningPixels(rec), 0, "a recovered problem draws no warning colour")
        XCTAssertGreaterThan(warningPixels(fault), 60, "a live fault still draws one")
    }
}
