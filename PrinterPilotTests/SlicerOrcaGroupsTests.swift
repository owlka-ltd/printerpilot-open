import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// B2 on the phone: each settings section shows Orca's groups as sub-headers in Orca's order (`group_title`, `ui_order`, hub
/// #246), and the sections come Print, Filament, Printer in Orca's page order, not alphabetically. The values below are the
/// live hub's own for these keys (read from `GET /v1/slicer/schema`), cut to a few per page.
final class SlicerOrcaGroupsTests: XCTestCase {
    static func def(_ key: String, _ category: String?, _ group: String?, _ order: Int?, scope: String = "process") -> SettingDef {
        var json: [String: Any] = ["type": "coInt", "label": SettingDef.humanise(key), "scope": scope]
        if let category { json["category"] = category }
        if let group { json["group_title"] = group }
        if let order { json["ui_order"] = order }
        return SettingDef(key: key, json: json)!
    }

    static let schema = SlicerSchema(orcaTag: "t", keys: Dictionary(uniqueKeysWithValues: [
        def("layer_height", "Print: Quality", "Layer height", 1),
        def("seam_position", "Print: Quality", "Seam", 30),
        def("initial_layer_print_height", "Print: Quality", "Layer height", 2),
        def("wall_loops", "Print: Strength", "Walls", 104),
        def("top_shell_layers", "Print: Strength", "Top and bottom shells", 110),
        def("sparse_infill_density", "Print: Strength", "Infill", 120),
        def("detect_thin_wall", "Print: Strength", "Walls", 106),
        def("wall_direction", "Print: Strength", nil, nil),
        def("outer_wall_speed", "Print: Speed", "Speed after the first layer", 160),
        def("default_acceleration", "Print: Speed", "Acceleration", 180),
        def("nozzle_temperature", "Filament: Filament", "Nozzle temperature", 350, scope: "filament"),
        def("fan_max_speed", "Filament: Cooling", "Part cooling fan", 390, scope: "filament"),
        def("printable_area", "Printer: The machine", "Printable area", 455, scope: "machine"),
        def("machine_max_speed_x", "Printer: Motion limits", "Speed limits", 505, scope: "machine"),
        def("retraction_length", "Printer: Extruder", "Retraction", 550, scope: "machine"),
        def("old_thing", nil, nil, nil),
    ].map { ($0.key, $0) }), renameMap: [:])

    /// REVERT: drop `group_title` / `ui_order` from `SettingDef.init(key:json:)` and both are nil.
    func testTheHubsPlaceForASettingDecodes() throws {
        let d = try XCTUnwrap(SettingDef(key: "wall_loops", json: ["type": "coInt", "group_title": "Walls", "ui_order": 104]))
        XCTAssertEqual(d.groupTitle, "Walls")
        XCTAssertEqual(d.uiOrder, 104)
        let old = try XCTUnwrap(SettingDef(key: "x", json: ["type": "coInt"]))
        XCTAssertNil(old.groupTitle); XCTAssertNil(old.uiOrder)
    }

    /// Orca's page order: Quality, Strength, Speed (not alphabetical, where Speed comes before Strength), then the Filament
    /// pages, then the Printer pages in Orca's order (The machine, Motion limits, Extruder), and the catch-all last.
    /// REVERT: sort sections by title again and Speed jumps ahead of Strength, and Filament ahead of Print.
    func testSectionsComePrintThenFilamentThenPrinterInOrcasPageOrder() {
        let cat = SettingsCatalog(schema: Self.schema, preset: nil)
        let titles = cat.sections(SettingsQuery(), SlicerOverrides()).map(\.title)
        XCTAssertEqual(titles, ["Print: Quality", "Print: Strength", "Print: Speed", "More print settings",
                                "Filament: Filament", "Filament: Cooling",
                                "Printer: The machine", "Printer: Motion limits", "Printer: Extruder"])
    }

    /// Inside a section, Orca's groups in Orca's order, each in Orca's order, and a setting Orca shows in no group last.
    /// REVERT: use the old key-word grouping and a 5-setting section is one group with no headers.
    func testASectionShowsOrcasGroupsInOrcasOrder() throws {
        let cat = SettingsCatalog(schema: Self.schema, preset: nil)
        let strength = try XCTUnwrap(cat.sections(SettingsQuery(), SlicerOverrides()).first { $0.title == "Print: Strength" })
        XCTAssertEqual(strength.rows.map(\.key), ["wall_loops", "detect_thin_wall", "top_shell_layers", "sparse_infill_density", "wall_direction"],
                       "rows in Orca's order, unordered ones last")
        let groups = SettingsCatalog.orcaGroups(of: strength.rows)
        XCTAssertEqual(groups.map(\.title), ["Walls", "Top and bottom shells", "Infill", "More"])
        XCTAssertEqual(groups[0].rows.map(\.key), ["wall_loops", "detect_thin_wall"])
        XCTAssertEqual(groups.flatMap(\.rows).count, strength.rows.count, "nothing lost or repeated")
        let quality = try XCTUnwrap(cat.sections(SettingsQuery(), SlicerOverrides()).first { $0.title == "Print: Quality" })
        XCTAssertEqual(SettingsCatalog.orcaGroups(of: quality.rows).map(\.title), ["Layer height", "Seam"])
    }

    /// An older hub sends no groups: the key-word grouping it always had, unchanged.
    func testWithNoGroupsTheOldGroupingStays() {
        let big = SlicerSettingsTests.bigSchema()
        let cat = SettingsCatalog(schema: big, preset: nil)
        for s in cat.sections(SettingsQuery(), SlicerOverrides()) {
            XCTAssertEqual(SettingsCatalog.orcaGroups(of: s.rows).map(\.title), SettingsCatalog.groups(of: s.rows).map(\.title), s.title)
        }
    }

    /// A search keeps its best-match order inside a section.
    func testASearchKeepsItsBestMatchOrder() throws {
        let cat = SettingsCatalog(schema: Self.schema, preset: nil)
        let s = try XCTUnwrap(cat.sections(SettingsQuery(text: "wall"), SlicerOverrides()).first { $0.title == "Print: Strength" })
        XCTAssertEqual(s.rows.first?.key, "wall_direction", "title starts with the word: the best match, ahead of Orca's order")
    }
}

/// THE SUB-HEADERS, IN PIXELS. A section of three Orca groups is drawn as three cards in the grouped list (one per group),
/// where the old grouping drew one.
@MainActor
final class SlicerOrcaGroupsPixelTests: XCTestCase {
    private func render<V: View>(_ name: String, _ content: V, size: CGSize) -> UIImage {
        let host = UIHostingController(rootView: content)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.backgroundColor = .white
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.6))
        let image = UIGraphicsImageRenderer(size: size).image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
        }
        window.isHidden = true
        return image
    }

    /// How many separate white cards a vertical line at `x` crosses (runs of white at least 30 px tall).
    private func whiteRuns(_ image: UIImage, x: Int) -> Int {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        var runs = 0, len = 0
        for y in 0..<h {
            let i = (y * w + x) * 4
            let white = data[i] >= 253 && data[i + 1] >= 253 && data[i + 2] >= 253
            if white { len += 1 } else { if len >= 30 { runs += 1 }; len = 0 }
        }
        if len >= 30 { runs += 1 }
        return runs
    }

    /// REVERT: `SettingsSectionView` back to `SettingsCatalog.groups(of:)` and the section is one card.
    func testTheSectionIsDrawnAsOneCardPerOrcaGroup() throws {
        let cat = SettingsCatalog(schema: SlicerOrcaGroupsTests.schema, preset: nil)
        let section = try XCTUnwrap(cat.sections(SettingsQuery(), SlicerOverrides()).first { $0.title == "Print: Quality" })
        let model = SliceFlowModel(path: "/x.stl", name: "x.stl", hubProvider: { nil }, printersProvider: { [] })
        let img = render("settings-orca-groups", NavigationStack { SettingsSectionView(model: model, catalog: cat, section: section) },
                         size: CGSize(width: 390, height: 844))
        // Just inside the cards' left edge, where no text is drawn.
        XCTAssertEqual(whiteRuns(img, x: Int(img.scale) * 24), 2, "Layer height and Seam, each its own card under its own header")
    }
}
