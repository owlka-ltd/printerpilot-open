import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// THE PLATE SECTION, AS DRAWN. Hosts the real `SlicePlateSection` in a real window and reads pixels, in the style of
/// `ScreenBackgroundTests`: switching Auto-orient on must put an "on" switch (and the "put it back" link) on screen, which
/// is colour that is absent when it is off. Pins that the section's controls are bound to the model and drawn.
@MainActor
final class SlicePlateSectionPixelTests: XCTestCase {
    private let size = CGSize(width: 390, height: 900)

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
        RunLoop.current.run(until: Date().addingTimeInterval(0.4))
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

    /// Pixels whose colour is strongly saturated (a switch that is on, a tinted link), as opposed to text and greys.
    private func saturated(_ image: UIImage) -> Int {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        var n = 0
        for i in stride(from: 0, to: data.count, by: 4) {
            let r = Int(data[i]), g = Int(data[i + 1]), b = Int(data[i + 2])
            if max(r, g, b) - min(r, g, b) > 90 { n += 1 }
        }
        return n
    }

    private func model() async throws -> SliceFlowModel {
        let hub = MockHub(ticking: false)
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: "/Users/alex/Desktop/hook.stl", name: "hook.stl", hubProvider: { hub },
                               printersProvider: { printers }, preferredPrinter: "u1", pollInterval: 0, maxMisses: 3, pause: { _ in })
        await m.start()
        return m
    }

    /// MUTANT: bind the Auto-orient toggle to `.constant(false)`, or drop the controls from the open section.
    func testTurningAutoOrientOnDrawsAnOnSwitch() async throws {
        let m = try await model()
        func shot(_ name: String) -> UIImage {
            render(name, ScrollView { SlicePlateSection(model: m, startOpen: true).padding(16) }.background(Color.white))
        }
        let off = saturated(shot("slice-plate-default"))
        m.plateOptions.orient = true
        let on = saturated(shot("slice-plate-orient-on"))
        // Arrange is on in both, so each already has one "on" switch; turning orient on adds a second plus the reset link.
        XCTAssertGreaterThan(off, 200, "the default section shows Arrange switched on: \(off)")
        XCTAssertGreaterThan(on, off + 300, "Auto-orient's switch turned on adds a switch's worth of colour: off \(off), on \(on)")
    }
}
