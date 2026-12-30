import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// BUILD 38 SHIPPED NOTHING BECAUSE OF THIS. The shutdown card has four actions and they were laid out in one row, so on a phone
/// each capsule was about 60 pt wide and "Restart and reheat the bed" broke one fragment per line. The unit tests only checked WHICH
/// actions the card offers, never how they are drawn.
///
/// This hosts the real "Needs you" strip in a real window, reads the drawn size of every action button (`NeedsYouButtonSizes`), and fails if a button is narrower than the widest single word of its own label (that word would have to break
/// mid-word) or, at the default text size, taller than one line of a capsule. Run at the default text size AND the largest
/// accessibility size, over every shape of card the app produces.
///
/// MUTANT: in `NeedsYouRow`, change `item.actions.count >= 3` to `item.actions.count >= 99` (the old one-row layout).
@MainActor
final class NeedsYouButtonLayoutTests: XCTestCase {
    private let screen = CGSize(width: 390, height: 2400)

    private func printer(_ id: String, state: PrinterState, alerts: [PrinterAlert] = [], caps: [String]) -> Printer {
        Printer(id: id, name: id.uppercased(), family: .moonraker, brand: "B", model: "M", shape: .corexy_enclosed,
                tier: .control, online: true, state: state, job: nil,
                cameras: [.init(id: "\(id)-cam", name: id, liveUrl: "mock://live/\(id)", snapshotUrl: "mock://snapshot/\(id)")],
                alerts: alerts, capabilities: caps)
    }
    private func alert(_ text: String, kind: String? = nil) -> PrinterAlert {
        var a = PrinterAlert(id: FlexString(text), at: Date().addingTimeInterval(-60), level: .error, text: text)
        a.kind = kind
        return a
    }

    /// Every shape of card the app can draw, by the number and names of its buttons.
    private func scenarios() -> [(name: String, printer: Printer, expectedButtons: Int, offline: Bool)] {
        [("shutdown, four actions",
          printer("sv", state: .error, alerts: [alert("SV08 Max shut down mid-print, the bed is cooling.", kind: PrinterAlert.printerShutdownKind),
                                                alert("Heater failed")], caps: ["resume", "gcode_console"]), 4, false),
         ("ordinary error", printer("k1", state: .error, alerts: [alert("Filament ran out, 34% in.")], caps: ["resume"]), 2, false),
         ("paused", printer("u1", state: .paused, caps: ["resume"]), 2, false)]
    }

    /// Action name (as the app reports it) to the label the customer reads.
    private let labels: [String: String] = ["restartAndReheat": "Restart and reheat the bed", "planResume": "Plan a resume",
                                            "openCamera": "Open camera", "clearAlerts": "Dismiss", "resume": "Resume",
                                            "retry": "Try again", "dismiss": "Dismiss"]

    private func layout(_ printers: [Printer], size: DynamicTypeSize) async -> [String: CGSize] {
        let hub = MockHub(ticking: false)
        await hub.replacePrinters(printers)
        let app = AppModel(hub: hub)
        await app.store.refresh()
        let items = PrinterGroups.needsYou(printers: app.store.printers)
        var sizes: [String: CGSize] = [:]
        let content = NavigationStack {
            ScrollView { NeedsYouStrip(items: items, hub: hub, store: app.store).padding(16) }
        }
        .environmentObject(app).environmentObject(app.store)
        .environment(\.dynamicTypeSize, size)
        .onPreferenceChange(NeedsYouButtonSizes.self) { sizes = $0 }
        let host = UIHostingController(rootView: content)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: screen)
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.8))
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            let img = UIGraphicsImageRenderer(size: screen).image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
            try? img.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/needsyou-\(size)-\(printers[0].id).png"))
        }
        window.isHidden = true
        return sizes
    }

    private func widestWord(_ label: String, category: UIContentSizeCategory) -> CGFloat {
        let pts = UIFontMetrics(forTextStyle: .headline).scaledValue(for: 16, compatibleWith: UITraitCollection(preferredContentSizeCategory: category))
        let font = UIFont.systemFont(ofSize: pts, weight: .semibold)
        return label.split(separator: " ").map { ($0 as NSString).size(withAttributes: [.font: font]).width }.max() ?? 0
    }

    private func check(size: DynamicTypeSize, category: UIContentSizeCategory, singleLine: Bool,
                       file: StaticString = #filePath, line: UInt = #line) async {
        for s in scenarios() {
            let found = await layout([s.printer], size: size)
            XCTAssertEqual(found.count, s.expectedButtons, "\(s.name): expected \(s.expectedButtons) buttons, measured \(found.keys.sorted())", file: file, line: line)
            for (action, drawn) in found {
                let label = labels[action] ?? action
                let need = widestWord(label, category: category) + 16
                XCTAssertGreaterThanOrEqual(drawn.width, need,
                    "\(s.name) at \(size): \"\(label)\" is \(Int(drawn.width)) pt wide but its longest word needs \(Int(need)), so it breaks mid-word",
                    file: file, line: line)
                if singleLine {
                    XCTAssertLessThanOrEqual(drawn.height, 72, "\(s.name): \"\(label)\" is \(Int(drawn.height)) pt tall, so it wrapped", file: file, line: line)
                }
            }
        }
    }

    func testNoButtonBreaksMidWordAtTheDefaultTextSize() async {
        await check(size: .large, category: .large, singleLine: true)
    }

    func testNoButtonBreaksMidWordAtTheLargestAccessibilitySize() async {
        await check(size: .accessibility5, category: .accessibilityExtraExtraExtraLarge, singleLine: false)
    }
}
