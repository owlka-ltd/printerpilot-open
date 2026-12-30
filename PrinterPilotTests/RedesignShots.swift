import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// The redesign's hosted-view screenshots: a real view in a real window at the mockups' 393 x 852, written to
/// /tmp/pp-rd-ios-make/shots/<name>.png so each can be looked at beside its mockup (the design mockups, not part of this repository).
/// The same harness as `ScreenBackgroundTests`; `PP_SHOTS_DIR` overrides the folder.
@MainActor
enum RedesignShots {
    static let size = CGSize(width: 393, height: 852)
    static var dir: String { ProcessInfo.processInfo.environment["PP_SHOTS_DIR"] ?? "/tmp/pp-rd-ios-make/shots" }

    @discardableResult
    static func render<V: View>(_ name: String, _ content: V, size: CGSize = size, wait: TimeInterval = 1.5) async -> UIImage {
        let host = UIHostingController(rootView: content)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.backgroundColor = .white
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
        host.view.layoutIfNeeded()
        let image = UIGraphicsImageRenderer(size: size).image { _ in
            window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
        window.isHidden = true
        return image
    }
}
