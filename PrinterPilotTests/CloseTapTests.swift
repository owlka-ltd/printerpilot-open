import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// THE CAMERA'S X: it swelled under his finger six or seven times over three seconds and the screen stayed open, with the app
/// drawing every frame. The likely cause is interactive glass on a plain Button's label competing with the Button for the
/// touch; it never reproduced in the iOS 26.3 simulator (his phone runs 26.6), so this is a likely cause, not a proven one.
/// These tests keep the fix in place and the record that will prove it.
final class NoInteractiveGlassOnButtonsTests: XCTestCase {
    /// Every Swift file of the app target. The test bundle sits next to the source tree in every way it is built here.
    private func appSources() throws -> [URL] {
        let here = URL(fileURLWithPath: #filePath)
        let root = here.deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("PrinterPilot")
        let files = FileManager.default.enumerator(at: root, includingPropertiesForKeys: nil)?
            .compactMap { $0 as? URL }.filter { $0.pathExtension == "swift" } ?? []
        XCTAssertGreaterThan(files.count, 100, "found the app's sources (otherwise this checks nothing)")
        return files
    }

    /// MUTATION: put `.glassEffect(.regular.interactive(), in: .circle)` back on `RoundIconButton`'s label.
    /// Interactive glass handles touches itself. On a Button's label it competes with the Button; on a drag handle it
    /// competes with the drag. The app uses the system glass BUTTON STYLE (`GlassIconButton`) instead, everywhere.
    func testNoInteractiveGlassAnywhereInTheApp() throws {
        var offenders: [String] = []
        for url in try appSources() {
            let text = try String(contentsOf: url, encoding: .utf8)
            for (n, line) in text.components(separatedBy: "\n").enumerated() {
                let code = line.components(separatedBy: "//").first ?? ""
                if code.contains(".interactive()") && (code.contains("glassEffect") || code.contains("Glass")) {
                    offenders.append("\(url.lastPathComponent):\(n + 1)")
                }
            }
        }
        XCTAssertEqual(offenders, [], "interactive glass is back; use GlassIconButton (system .glass button style)")
    }
}

@MainActor
final class GlassIconButtonSizeTests: XCTestCase {
    /// The drawn BUTTON's size, read inside the frame that is put round it: the frame alone is always the right size.
    private func size<V: View>(_ v: V, _ label: String) async -> CGSize {
        await HostedUI.identifiers(in: v).last { $0.identifier == "glassButton-\(label)" }?.frame.size ?? .zero
    }

    /// Every round icon button is at least 44 pt wide (the minimum touch target) and as wide as it says.
    /// MUTANT: the label sized as the diameter less a guess at the style's padding (34 and 36 pt on iOS 27), or not filling it.
    func testTheRoundButtonsAreAtLeastAFingerWide() async {
        let close = await size(RoundIconButton(icon: .x, label: "Close") {}, "Close")
        XCTAssertEqual(close.height, 46, accuracy: 3, "camera close is round: \(close)")
        XCTAssertGreaterThanOrEqual(close.width, 44, "camera close: \(close)")
        XCTAssertEqual(close.width, 46, accuracy: 3, "camera close keeps its size: \(close)")
        let step = await size(GlassIconButton(icon: .chevron, label: "Next", iconSize: 16, stroke: 2, diameter: 44) {}, "Next")
        XCTAssertGreaterThanOrEqual(step.height, 44, "step buttons: \(step)")
        XCTAssertGreaterThanOrEqual(step.width, 44, "step buttons: \(step)")
    }
}

/// The record that names the next one: a second tap more than a second after the first, with the screen still open.
final class CloseTapWatchTests: XCTestCase {
    func testOneTapThatClosesIsNotAnIgnoredTap() {
        var w = CloseTapWatch()
        XCTAssertNil(w.tapped(at: 1_000))
        w.gone()
        XCTAssertNil(w.tapped(at: 5_000), "a new showing starts clean")
    }

    func testAQuickDoubleTapIsImpatienceNotAnIgnoredTap() {
        var w = CloseTapWatch()
        XCTAssertNil(w.tapped(at: 1_000))
        XCTAssertNil(w.tapped(at: 1_400))
    }

    func testASecondTapAfterASecondWithTheScreenStillOpenIsReportedOnce() {
        var w = CloseTapWatch()
        XCTAssertNil(w.tapped(at: 1_000))
        XCTAssertEqual(w.tapped(at: 2_300), 1_300)
        XCTAssertNil(w.tapped(at: 3_000), "once per showing, not once per tap")
        w.gone()
        XCTAssertNil(w.tapped(at: 10_000))
        XCTAssertEqual(w.tapped(at: 11_500), 1_500, "and again on the next showing")
    }
}

@MainActor
final class IgnoredTapReportTests: XCTestCase {
    /// The report carries what it says and nothing else: a control name, a duration, steps that are names and times.
    func testTheReportIsContentFreeAndTheHubCanReadIt() throws {
        UIBreadcrumbs.reset()
        var t = 0
        UIBreadcrumbs.now = { t }
        defer { UIBreadcrumbs.now = { Int(ProcessInfo.processInfo.systemUptime * 1000) }; UIBreadcrumbs.reset() }
        t = 100; UIBreadcrumbs.note("camera.open")
        t = 900; UIBreadcrumbs.note("camera.close.tap")
        t = 2_200; UIBreadcrumbs.note("camera.close.tap")
        let r = CrashReport.ignoredTap(control: "camera.close", ignoredForMs: 1_300, trail: UIBreadcrumbs.trail,
                                       info: ["CFBundleShortVersionString": "1.0", "CFBundleVersion": "42"])
        XCTAssertEqual(r.kind, .ignoredTap)
        XCTAssertFalse(r.id.isEmpty)
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: r.encoded()) as? [String: Any])
        XCTAssertEqual(json["kind"] as? String, "ignored_tap")
        XCTAssertEqual(json["ignored_control"] as? String, "camera.close")
        XCTAssertEqual(json["ignored_for_ms"] as? Int, 1_300)
        XCTAssertEqual(json["build"] as? String, "42")
        let crumbs = try XCTUnwrap(json["breadcrumbs"] as? [[String: Any]])
        XCTAssertEqual(crumbs.map { $0["event"] as? String }, ["camera.open", "camera.close.tap", "camera.close.tap"])
        XCTAssertEqual(crumbs.map { $0["ms"] as? Int }, [100, 900, 2_200])
        XCTAssertTrue(crumbs.allSatisfy { Set($0.keys) == ["event", "ms"] }, "nothing but a name and a time")
    }

    func testTheTrailKeepsOnlyTheLastFewSteps() {
        UIBreadcrumbs.reset()
        defer { UIBreadcrumbs.reset() }
        for i in 0..<(UIBreadcrumbs.cap + 15) { UIBreadcrumbs.note("step.\(i)") }
        XCTAssertEqual(UIBreadcrumbs.trail.count, UIBreadcrumbs.cap)
        XCTAssertEqual(UIBreadcrumbs.trail.last?.event, "step.\(UIBreadcrumbs.cap + 14)")
    }
}
