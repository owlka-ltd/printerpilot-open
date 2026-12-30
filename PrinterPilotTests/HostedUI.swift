import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// Hosting a real SwiftUI view in a real window and asking it what is on screen.
///
/// WHY NOT `accessibilityIdentifier`: SwiftUI only builds its accessibility tree for a listening client, so a hosted query
/// returns NOTHING in a unit test (measured) and every "this is absent" assertion would pass vacuously. Controls that must be
/// findable call `.uiProbe(id)` (`Features/Shared/UIProbe.swift`); a probed control counts here only when it was really laid
/// out with a NON-EMPTY frame inside the window, which is also the part an accessibility query never promised.
@MainActor
enum HostedUI {
    struct Found: Equatable { let identifier: String; let frame: CGRect }

    /// Hosts `content` in a window of `size`, lets it settle, and returns every probed control (`.uiProbe(...)`) that was laid out
    /// with a non-empty frame inside the window.
    static func identifiers<V: View>(in content: V, size: CGSize = CGSize(width: 390, height: 844),
                                     wait: TimeInterval = 1.2) async -> [Found] {
        var out: [Found] = []
        let probed = content.environment(\.uiProbe, { id, rect in out.append(Found(identifier: id, frame: rect)) })
        let host = UIHostingController(rootView: probed)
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
        let bounds = window.bounds.insetBy(dx: -1, dy: -1)
        window.isHidden = true
        return out.filter { !$0.frame.isEmpty && bounds.contains($0.frame) }
    }

    static func ids(_ found: [Found]) -> Set<String> { Set(found.map(\.identifier)) }
}
