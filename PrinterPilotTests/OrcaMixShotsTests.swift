import SwiftUI
import XCTest
@testable import PrinterPilot

/// Pictures of the new screens on the demo hub, for the pull request. Skipped unless `PP_SHOTS_DIR` is set (as
/// `SlicePlateSectionPixelTests`); asserts nothing beyond the screen having drawn.
@MainActor
final class OrcaMixShotsTests: XCTestCase {
    private var dir: String!

    override func setUpWithError() throws {
        guard let d = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !d.isEmpty else { throw XCTSkip("PP_SHOTS_DIR not set") }
        dir = d
        try FileManager.default.createDirectory(atPath: d, withIntermediateDirectories: true)
    }

    private func shot<V: View>(_ name: String, _ content: V, height: CGFloat = 1400, wait: TimeInterval = 2.5) async {
        let size = CGSize(width: 390, height: height)
        let host = UIHostingController(rootView: content)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
        host.view.layoutIfNeeded()
        let image = UIGraphicsImageRenderer(size: size).image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
        try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir!)/\(name).png"))
        window.isHidden = true
    }

    private func app() async -> AppModel {
        let a = AppModel(settings: HubSettings(), arguments: ["--mockhub"], pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                         identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
        await a.store.refresh()
        return a
    }

    private func model(_ hub: MockHub) async throws -> SliceFlowModel {
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: "/Users/alex/Desktop/owl_sign.3mf", name: "owl_sign.3mf", hubProvider: { hub },
                               printersProvider: { printers }, preferredPrinter: "u1", pollInterval: 0, maxMisses: 3, pause: { _ in })
        await m.start(); await m.waitForVersion()
        return m
    }

    func testShots() async throws {
        let a = await app()
        // Mismatch: the warning and Slice off.
        let bad = MockHub(ticking: false); await bad.setOrca(matches: false)
        let mBad = try await model(bad)
        await shot("mock-01-version-mismatch", NavigationStack { ScrollView { SliceSetupView(model: mBad).padding(16) }.ppScreen() }
                .environmentObject(a).environmentObject(a.store).environmentObject(a.queue), height: 2400)
        // Mix sheet.
        let hub = MockHub(ticking: false)
        let m = try await model(hub)
        await shot("mock-02-mix-a-colour", MixColourSheet(model: m), height: 1700, wait: 2.5)
        // The chosen mix on the setup screen.
        let est = try await hub.mixEstimate(MixEstimateQuery(mix: [MixRequest(components: [1, 2], ratio: [60, 40])], heightMm: 20, printer: "u1"))
        m.setMix(MixRequest(components: [1, 2], ratio: [60, 40]), estimate: est, predicted: MockOrcaMix.predict(["#E04848", "#1A1A1F"], [60, 40]))
        await shot("mock-03-setup-with-mix", NavigationStack { ScrollView { SliceSetupView(model: m).padding(16) }.ppScreen() }
                .environmentObject(a).environmentObject(a.store).environmentObject(a.queue), height: 2600)
        // What mixing did, on the result.
        if let r = OrcaMixWire.jobMix(MockOrcaMix.jobMix({ var r = SliceRequest(modelPath: "/m.3mf", printerId: "u1", vendor: nil, machine: "", process: "", filament: "", overrides: [:]); r.mix = [MixRequest(components: [1, 2], ratio: [60, 40])]; r.mixCompare = true; return r }(), colours: ["#E04848", "#1A1A1F"])) {
            await shot("mock-04-result-what-mixing-did", ScrollView { SliceMixResultCard(report: r).padding(16) }.ppScreen(), height: 500)
        }
        // Compare summary.
        let c = try OrcaMixWire.compare(from: MockOrcaMix.compareData(id: "c1", polls: 5))
        if let s = c.summary { await shot("mock-05-compare-summary", ScrollView { CompareSummaryView(summary: s).padding(16) }.ppScreen(), height: 1300) }
        // Spoolman on the SV08's printer page.
        await shot("mock-06-spoolman-make-preset", NavigationStack { PrinterDetailView(printerId: "sv08-max") }
                .environmentObject(a).environmentObject(a.store).environmentObject(a.queue), height: 1500, wait: 3)
        // The filament profile finder on My presets, after a search and an import.
        let finderHub = MockHub(ticking: false)
        let mf = try await model(finderHub)
        await shot("mock-09-my-presets-profile-finder", NavigationStack { MyPresetsView(model: mf) }, height: 1700)
        // Logo from a picture: made, with its colours.
        let printers = try await hub.printers()
        let flow = LogoFlowModel(hub: { hub }, printers: printers)
        let png = UIGraphicsImageRenderer(size: CGSize(width: 64, height: 64)).pngData { ctx in
            UIColor.black.setFill(); ctx.fill(CGRect(x: 0, y: 0, width: 64, height: 64))
            UIColor.red.setFill(); ctx.fill(CGRect(x: 16, y: 16, width: 32, height: 32))
        }
        flow.choose(data: png, name: "owl-logo.png")
        await shot("mock-07-logo-choose", LogoFromPictureSheet(hub: { hub }, printers: printers, flow: flow), height: 1300)
        await flow.make()
        await shot("mock-08-logo-made-colours", LogoFromPictureSheet(hub: { hub }, printers: printers, flow: flow), height: 1500)
    }
}
