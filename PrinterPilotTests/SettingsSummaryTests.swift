import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// The settings summary (Nozzle, Layer height, Walls, Infill, Supports, Brim) on the slice screens, every value of it a way
/// into the real editor. Logic tests drive the real `SliceFlowModel` against `MockHub`; the hosted-view tests put the real
/// views in a real window, read pixels, and walk the accessibility tree the way a person's tap would reach it.
@MainActor
final class SettingsSummaryTests: XCTestCase {
    private let size = CGSize(width: 390, height: 844)

    private func ready() async throws -> SliceFlowModel {
        let hub = MockHub(ticking: false, slicerMode: .normal)
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: "/Users/alex/Desktop/benchy.3mf", name: "benchy.3mf", hubProvider: { hub },
                               printersProvider: { printers }, preferredPrinter: "u1", onQueued: {},
                               pollInterval: 0, maxMisses: 3, pause: { _ in })
        await m.start()
        return m
    }

    private func items(_ m: SliceFlowModel, sliced: [String: SettingValue]? = nil) throws -> [String: SettingsSummaryItem] {
        let cat = try XCTUnwrap(m.catalog)
        return Dictionary(uniqueKeysWithValues: SettingsSummary.items(catalog: cat, overrides: m.overrides, sliced: sliced).map { ($0.key, $0) })
    }

    // MARK: the values are the real ones

    /// MUTANT: point a field at the wrong key in `SettingsSummary.fields` (say `wall_loops` -> `top_shell_layers`), or make `text`
    /// return the raw element, and a value below stops matching what the preset holds.
    func testTheSummaryShowsTheRealValuesTheRealPresetHolds() async throws {
        let m = try await ready()
        let it = try items(m)
        XCTAssertEqual(it["nozzle_diameter"]?.value, "0.4 mm")
        XCTAssertEqual(it["layer_height"]?.value, "0.20 mm")
        XCTAssertEqual(it["wall_loops"]?.value, "3")
        XCTAssertEqual(it["sparse_infill_density"]?.value, "15%")
        XCTAssertEqual(it["enable_support"]?.value, "Off")
        XCTAssertEqual(it["brim_type"]?.value, "No brim")
        XCTAssertTrue(it.values.allSatisfy { !$0.changed && $0.was == nil }, "nothing has been touched")
        // The order is the order on screen.
        let order = SettingsSummary.items(catalog: try XCTUnwrap(m.catalog), overrides: m.overrides).map(\.key)
        XCTAssertEqual(order, ["nozzle_diameter", "layer_height", "wall_loops", "sparse_infill_density", "enable_support", "brim_type"])
    }

    /// The summary follows the PRESET, not a constant: choosing the fine profile changes the layer height shown.
    /// MUTANT: hard-code the layer height string in `items`.
    func testChoosingAFinerProfileChangesTheLayerHeightShown() async throws {
        let m = try await ready()
        await m.choose(process: "0.12 Fine @Snapmaker U1 (0.4 nozzle)")
        XCTAssertEqual(try items(m)["layer_height"]?.value, "0.12 mm")
    }

    /// A multi-extruder printer lists its nozzle once per extruder. MUTANT: drop the `seen` de-duplication in `text`.
    func testFourIdenticalNozzlesReadAsOneAndMixedOnesReadAsBoth() async throws {
        let m = try await ready()
        let def = try XCTUnwrap(m.catalog?.defs.first { $0.key == "nozzle_diameter" })
        XCTAssertEqual(SettingsSummary.text(def, .many(["0.4", "0.4", "0.4", "0.4"])), "0.4 mm")
        XCTAssertEqual(SettingsSummary.text(def, .many(["0.4", "0.6"])), "0.4 mm / 0.6 mm")
    }

    /// A setting the catalog does not define is left out, never shown with an invented value.
    /// MUTANT: make `items` build a row for every field whether or not the catalog has it.
    func testASettingTheCatalogDoesNotDefineIsLeftOut() async throws {
        let m = try await ready()
        let schema = try XCTUnwrap(m.schema)
        var keys = schema.keys
        keys["brim_type"] = nil
        var values = try XCTUnwrap(m.preset).values
        values["brim_type"] = nil
        let p = try XCTUnwrap(m.preset)
        let cat = SettingsCatalog(schema: SlicerSchema(orcaTag: "t", keys: keys, renameMap: [:]),
                                  preset: SlicerPresetValues(vendor: p.vendor, machine: p.machine, process: p.process, filament: p.filament,
                                                             values: values, source: p.source))
        let got = SettingsSummary.items(catalog: cat, overrides: SlicerOverrides()).map(\.key)
        XCTAssertFalse(got.contains("brim_type"))
        XCTAssertEqual(got.count, 5)
    }

    // MARK: a changed value is distinguishable

    /// MUTANT: set `changed` to `false` in `items`, or stop reading `overrides`.
    func testAChangedValueIsMarkedAndRemembersWhatThePresetSaid() async throws {
        let m = try await ready()
        m.setOverride("layer_height", to: .one("0.08"))
        m.setOverride("sparse_infill_density", to: .one("40%"))
        let it = try items(m)
        XCTAssertEqual(it["layer_height"]?.value, "0.08 mm")
        XCTAssertTrue(it["layer_height"]?.changed == true)
        XCTAssertEqual(it["layer_height"]?.was, "0.20 mm")
        XCTAssertEqual(it["sparse_infill_density"]?.value, "40%")
        XCTAssertEqual(it["sparse_infill_density"]?.was, "15%")
        XCTAssertFalse(it["wall_loops"]?.changed == true, "an untouched setting is not marked")
        XCTAssertNil(it["wall_loops"]?.was)
    }

    /// Setting a value back to the preset's own value is not a change (the rule the settings screen already has).
    func testPuttingTheValueBackIsNoLongerChanged() async throws {
        let m = try await ready()
        m.setOverride("layer_height", to: .one("0.08"))
        m.setOverride("layer_height", to: .one("0.2"))
        XCTAssertFalse(try items(m)["layer_height"]?.changed == true)
    }

    // MARK: after a slice

    /// On the result the chips say what THAT SLICE used. An edit made afterwards is shown as pending and the chip still
    /// shows the sliced value, so the screen never claims the file on it has a setting it does not.
    /// MUTANT: pass `nil` for `sliced` (use the live overrides), or drop `nowValue`.
    func testAfterASliceTheChipsShowWhatTheSliceUsedAndAFreshEditIsPending() async throws {
        let m = try await ready()
        m.setOverride("wall_loops", to: .one("5"))
        await m.slice()
        await m.waitUntilSettled()
        let used = try XCTUnwrap(m.job?.overrides)
        XCTAssertEqual(used["wall_loops"], .one("5"))
        m.setOverride("layer_height", to: .one("0.06"))           // edited AFTER the slice
        let it = try items(m, sliced: used)
        XCTAssertEqual(it["wall_loops"]?.value, "5")
        XCTAssertTrue(it["wall_loops"]?.changed == true)
        XCTAssertNil(it["wall_loops"]?.nowValue, "it still matches")
        XCTAssertEqual(it["layer_height"]?.value, "0.20 mm", "the file on screen was sliced at 0.20")
        XCTAssertEqual(it["layer_height"]?.nowValue, "0.06 mm")
        XCTAssertFalse(it["layer_height"]?.changed == true)
    }

    // MARK: hosted, real pixels

    private func window<V: View>(_ content: V) -> (UIWindow, UIHostingController<V>) {
        let host = UIHostingController(rootView: content)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let w = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        w.frame = CGRect(origin: .zero, size: size)
        w.backgroundColor = .white
        w.rootViewController = host
        w.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        return (w, host)
    }

    private func snapshot(_ w: UIWindow, _ name: String) -> UIImage {
        let image = UIGraphicsImageRenderer(size: size).image { _ in w.drawHierarchy(in: w.bounds, afterScreenUpdates: true) }
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
        }
        return image
    }

    private func settle(_ seconds: TimeInterval = 0.8) async { try? await Task.sleep(nanoseconds: UInt64(seconds * 1e9)) }

    /// The title of the screen on top of the navigation stack, read from the real UINavigationBar the stack draws.
    private func topTitle(_ root: UIView) -> String? {
        func bar(_ v: UIView) -> UINavigationBar? {
            if let b = v as? UINavigationBar { return b }
            for c in v.subviews { if let b = bar(c) { return b } }
            return nil
        }
        return bar(root)?.topItem?.title
    }

    private func count(_ image: UIImage, near rgb: (Int, Int, Int), tolerance: Int = 4) -> Int {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        var n = 0
        for i in stride(from: 0, to: data.count, by: 4)
        where abs(Int(data[i]) - rgb.0) <= tolerance && abs(Int(data[i + 1]) - rgb.1) <= tolerance && abs(Int(data[i + 2]) - rgb.2) <= tolerance { n += 1 }
        return n
    }

    private func chips(changed: Set<String>) -> [SettingsSummaryItem] {
        [("nozzle_diameter", "Nozzle", "0.4 mm"), ("layer_height", "Layer height", "0.20 mm"), ("wall_loops", "Walls", "3"),
         ("sparse_infill_density", "Infill", "15%")].map { k, l, v in
            SettingsSummaryItem(key: k, label: l, value: v, changed: changed.contains(k), was: changed.contains(k) ? "old" : nil, nowValue: nil)
        }
    }

    /// A changed chip is drawn with the tinted fill (#D6EBFF = 214,235,255). An unchanged one is not.
    /// MUTANT: make the chip fill `Theme.surface` whatever `changed` says.
    func testAChangedChipIsDrawnDifferentlyFromAnUntouchedOne() async {
        let none = window(SettingsSummaryView(title: "This print", items: chips(changed: []), onEdit: { _ in }).padding(16).ppScreen())
        await settle()
        let plain = snapshot(none.0, "summary-nothing-changed")
        none.0.isHidden = true
        let some = window(SettingsSummaryView(title: "This print", items: chips(changed: ["layer_height"]), onEdit: { _ in }).padding(16).ppScreen())
        await settle()
        let marked = snapshot(some.0, "summary-layer-height-changed")
        some.0.isHidden = true
        let tint = (214, 235, 255)
        let before = count(plain, near: tint), after = count(marked, near: tint)
        XCTAssertEqual(before, 0, "with nothing changed no pixel carries the changed tint")
        XCTAssertGreaterThan(after, 1500 * 4, "one chip (about 170 x 60 points at 2x or 3x) carries the tint")
    }

    /// The chip opens ITS setting and not just any setting: the Infill chip lands on the infill editor.
    /// The editor's navigation title is the setting's own title.
    /// MUTANT: have `openFocus` open `catalog.defs.first`.
    func testEachChipOpensItsOwnSetting() async throws {
        let m = try await ready()
        for (key, title) in [("wall_loops", "Wall loops"), ("sparse_infill_density", "Sparse infill density"),
                             ("nozzle_diameter", "Nozzle diameter"), ("layer_height", "Layer height")] {
            let (w, host) = window(NavigationStack { SlicerSettingsView(model: m, focusKey: key) })
            await settle(1.5)
            XCTAssertEqual(topTitle(host.view), title, "\(key): the editor for THIS setting is on top")
            _ = snapshot(w, "editor-\(key)")
            w.isHidden = true
        }
    }

    /// Without a focus key the settings screen is the list, as before.
    /// MUTANT: make `openFocus` open `catalog.defs.first` whatever the key.
    func testWithoutAFocusKeyTheSettingsScreenIsStillTheList() async throws {
        let m = try await ready()
        let (w, host) = window(NavigationStack { SlicerSettingsView(model: m) })
        await settle(1.2)
        XCTAssertEqual(topTitle(host.view), "All settings")
        _ = snapshot(w, "settings-list-no-focus")
        w.isHidden = true
    }

    /// A key the catalog lacks leaves the list on screen (no blank editor, no crash).
    func testAFocusKeyTheCatalogLacksLeavesTheList() async throws {
        let m = try await ready()
        let (w, host) = window(NavigationStack { SlicerSettingsView(model: m, focusKey: "no_such_setting") })
        await settle(1.2)
        XCTAssertEqual(topTitle(host.view), "All settings")
        w.isHidden = true
    }

    /// An edit made through the opened editor reaches the chips: change the layer height, and the summary marks it.
    func testAnEditMadeInTheEditorShowsUpOnTheChipAsChanged() async throws {
        let m = try await ready()
        m.setOverride("layer_height", to: .one("0.16"))          // what the editor's Done does
        let item = try XCTUnwrap(items(m)["layer_height"])
        XCTAssertTrue(item.changed)
        let (w, host) = window(NavigationStack {
            ScrollView { SettingsSummaryLinks(model: m, title: "This print").padding(16) }.ppScreen()
        })
        await settle()
        let img = snapshot(w, "summary-live-changed")
        XCTAssertGreaterThan(count(img, near: (214, 235, 255)), 1500 * 4)
        _ = host
        w.isHidden = true
    }
}
