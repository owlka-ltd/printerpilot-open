import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// The mockup's three printers (phone-01): the H3C paused for a run-out, the SV08 Max printing, the U1 ready. Built from the
/// demo hub's own fixtures so pictures and cameras resolve, then changed to the mockup's state.
enum RedesignFixtures {
    static func printers(now: Date = Date()) -> [Printer] {
        let base = MockHub.fixturePrinters(now: now)
        var sv08 = base.first { $0.id == "sv08-max" }!
        sv08.name = "Sovol SV08 Max"
        sv08.job?.progress = 0.62
        sv08.job?.layer = 187
        sv08.job?.totalLayers = 302
        sv08.job?.remainingS = 6480
        sv08.job?.elapsedS = 12_480
        sv08.job?.etaAt = now.addingTimeInterval(6480)
        sv08.temps = .init(nozzles: [.init(id: FlexString("0"), current: 220, target: 220)],
                           bed: .init(current: 60, target: 60), chamber: nil)
        sv08.materials = [.init(slot: FlexString("0"), tool: 0, colourHex: "#2E9E55", type: "PLA", name: "Green", remainingPct: nil, active: true)]
        sv08.heardAt = now

        var h3c = base.first { $0.id == "u1" }!
        h3c.id = "h3c"; h3c.name = "Bambu H3C"; h3c.brand = "Bambu Lab"; h3c.model = "H3C"
        h3c.state = .paused
        h3c.alerts = []
        h3c.pauseReason = PauseReason(kind: "runout", text: "Purple PLA is empty at 41%.", at: now.addingTimeInterval(-660))
        h3c.heardAt = now

        var u1 = base.first { $0.id == "u1" }!
        u1.state = .idle; u1.job = nil; u1.alerts = []; u1.heardAt = now
        return [h3c, sv08, u1]
    }

    /// An app wired to a quiet demo hub holding `printers`, refreshed once (printers and the overview).
    @MainActor static func app(_ printers: [Printer], overview: Bool = true) async -> (AppModel, MockHub) {
        let hub = MockHub(ticking: false)
        await hub.replacePrinters(printers)
        await hub.setOverviewAvailable(overview)
        let app = AppModel(hub: hub)
        await app.store.refresh()
        return (app, hub)
    }

    static let shotsDir = "/tmp/pp-rd-ios-home/shots"

    /// Hosts `content` in a real window at the phone's size, lets it settle, writes a PNG for the mockup comparison.
    @MainActor @discardableResult
    static func shot<V: View>(_ name: String, _ content: V, size: CGSize = CGSize(width: 393, height: 852),
                              wait: TimeInterval = 1.0) async -> UIImage {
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
        try? FileManager.default.createDirectory(atPath: shotsDir, withIntermediateDirectories: true)
        try? image.pngData()?.write(to: URL(fileURLWithPath: "\(shotsDir)/\(name).png"))
        window.isHidden = true
        return image
    }

    @MainActor static func env<V: View>(_ v: V, _ app: AppModel) -> some View {
        v.environmentObject(app).environmentObject(app.store).environmentObject(app.prefs).environmentObject(app.arrivals)
            .environmentObject(app.queue).environmentObject(app.lists).environmentObject(app.alertsRead)
            .environmentObject(AppearancePrefs())
    }
}
