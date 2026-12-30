import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// B3 on the phone: his own slicer presets, saved from the slice screen and used again. Against `MockHub`, which keeps them
/// as the hub does (unique names per printer ignoring case, most recently changed first). Each test names the change that
/// makes it fail (REVERT).
@MainActor
final class MyPresetsTests: XCTestCase {
    private func make() async throws -> (SliceFlowModel, MockHub) {
        let hub = MockHub(ticking: false)
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: "/Users/alex/Desktop/benchy.3mf", name: "benchy.3mf", hubProvider: { hub },
                               printersProvider: { printers }, preferredPrinter: "u1", pollInterval: 0, maxMisses: 3, pause: { _ in })
        await m.start()
        await m.loadMyPresets()
        return (m, hub)
    }

    // MARK: the wire

    /// REVERT: decode `overrides` through a snake-case key strategy and `wall_loops` becomes `wallLoops`.
    func testTheHubsPresetDecodesWithOrcasOwnKeysAndEitherFilamentShape() throws {
        let one = ##"{"preset":{"id":"a1","name":"Alex PETG strong","printer":"u1","machine":"M","process":"P","filament":"Generic PETG","overrides":{"wall_loops":"4","sparse_infill_density":"40%","filament_colour":["#FF0000","#00FF00"]},"created_at":"2026-10-23T10:00:00Z","updated_at":"2026-10-23T10:00:00Z"}}"##
        let p = try SlicerWire.myPresetReply(from: Data(one.utf8))
        XCTAssertEqual(p.overrides["wall_loops"], .one("4"))
        XCTAssertEqual(p.overrides["filament_colour"], .many(["#FF0000", "#00FF00"]))
        XCTAssertEqual(p.filament, ["Generic PETG"])
        let list = #"{"presets":[{"id":"b","name":"Two","printer":"u1","filament":["A","B"],"overrides":{}},{"name":"no id"}]}"#
        let ps = try SlicerWire.myPresets(from: Data(list.utf8))
        XCTAssertEqual(ps.map(\.id), ["b"], "a row without an id is left out, not the whole list")
        XCTAssertEqual(ps[0].filament, ["A", "B"])
    }

    /// REVERT: send `filament` always as a list and a one-filament preset no longer names its filament the hub's way.
    func testTheDraftGoesOutAsTheHubTakesIt() throws {
        let d = MyPresetDraft(name: "PETG strong", printer: "u1", vendor: "Snapmaker", machine: "M", process: "P", filament: ["F"],
                              overrides: ["wall_loops": .one("4"), "x": .many(["1", "2"])])
        let o = try XCTUnwrap(JSONSerialization.jsonObject(with: try d.body()) as? [String: Any])
        XCTAssertEqual(o["filament"] as? String, "F")
        XCTAssertEqual((o["overrides"] as? [String: Any])?["wall_loops"] as? String, "4")
        XCTAssertEqual((o["overrides"] as? [String: Any])?["x"] as? [String], ["1", "2"])
        let rename = try XCTUnwrap(JSONSerialization.jsonObject(with: try MyPresetDraft(name: "New").body()) as? [String: Any])
        XCTAssertEqual(Set(rename.keys), ["name"], "a rename changes the name and nothing else")
    }

    /// REVERT: compare names case-sensitively and the hub's 409 arrives instead of the words beside the field.
    func testNamesAreCheckedTheWayTheHubChecksThem() {
        let existing = [MyPreset(id: "1", name: "PETG strong", printer: "u1", filament: [], overrides: [:])]
        XCTAssertEqual(MyPresetRules.clean("  PETG   fast \n"), "PETG fast")
        XCTAssertNotNil(MyPresetRules.problem(name: "petg STRONG", printer: "u1", existing: existing))
        XCTAssertNil(MyPresetRules.problem(name: "petg strong", printer: "sv08-max", existing: existing), "per printer")
        XCTAssertNil(MyPresetRules.problem(name: "PETG strong", printer: "u1", existing: existing, except: "1"), "renaming to itself")
        XCTAssertNotNil(MyPresetRules.problem(name: "   ", printer: "u1", existing: []))
        XCTAssertNotNil(MyPresetRules.problem(name: String(repeating: "a", count: 61), printer: "u1", existing: []))
    }

    // MARK: the journey

    /// Save, then use on a fresh screen: the changes come back exactly, on the same print profile.
    /// REVERT: save `[:]` instead of the overrides, or skip setting them on apply, and the second screen has no changes.
    func testSaveThenUseBringsTheChangesBack() async throws {
        let (m, hub) = try await make()
        XCTAssertNotNil(m.cannotSavePresetReason, "nothing to save before a change")
        await m.choose(process: "0.12 Fine @Snapmaker U1 (0.4 nozzle)")
        m.setOverride("wall_loops", to: .one("5"))
        m.setOverride("sparse_infill_density", to: .one("40%"))
        XCTAssertNil(m.cannotSavePresetReason)
        let saved = await m.saveMyPreset(name: "  Strong   one ")
        XCTAssertTrue(saved)
        XCTAssertEqual(m.myPresets.first?.name, "Strong one")
        XCTAssertEqual(m.myPresetInUse?.name, "Strong one", "the screen shows exactly the preset just saved")
        let stored = await hub.myPresetStore
        XCTAssertEqual(stored.first?.overrides["wall_loops"], .one("5"))
        XCTAssertEqual(stored.first?.process, "0.12 Fine @Snapmaker U1 (0.4 nozzle)")

        let (fresh, _) = try await { () async throws -> (SliceFlowModel, MockHub) in
            let printers = try await hub.printers()
            let f = SliceFlowModel(path: "/Users/alex/Desktop/cube.stl", name: "cube.stl", hubProvider: { hub }, printersProvider: { printers },
                                   preferredPrinter: "u1", pollInterval: 0, maxMisses: 3, pause: { _ in })
            await f.start(); await f.loadMyPresets()
            return (f, hub)
        }()
        XCTAssertEqual(fresh.process, "0.20 Standard @Snapmaker U1 (0.4 nozzle)")
        XCTAssertTrue(fresh.overrides.isEmpty)
        await fresh.applyMyPreset(try XCTUnwrap(fresh.myPresets.first))
        XCTAssertEqual(fresh.process, "0.12 Fine @Snapmaker U1 (0.4 nozzle)", "the preset's own print profile")
        XCTAssertEqual(fresh.overrides.value(for: "wall_loops"), .one("5"))
        XCTAssertEqual(fresh.overrides.value(for: "sparse_infill_density"), .one("40%"))
        XCTAssertEqual(fresh.myPresetInUse?.name, "Strong one")
        XCTAssertTrue(fresh.myPresetNote?.contains("2 changes") == true, fresh.myPresetNote ?? "")
    }

    /// A taken name is refused before anything is sent, in words.
    func testATakenNameIsSaidAndNothingIsSent() async throws {
        let (m, hub) = try await make()
        m.setOverride("wall_loops", to: .one("5"))
        _ = await m.saveMyPreset(name: "Mine")
        let ok = await m.saveMyPreset(name: "MINE")
        XCTAssertFalse(ok)
        XCTAssertTrue(m.myPresetNote?.contains("already have") == true)
        let count = await hub.myPresetStore.count
        XCTAssertEqual(count, 1)
    }

    /// A preset whose print profile this printer does not list keeps the current one and SAYS so.
    /// REVERT: choose the missing profile anyway and the screen points at a profile the hub cannot slice with.
    func testAPresetForAProfileThePrinterLacksKeepsTheCurrentOneAndSaysSo() async throws {
        let (m, hub) = try await make()
        await hub.seedMyPresets([MyPreset(id: "x", name: "Old", printer: "u1", process: "0.28 Draft @Nowhere", filament: [],
                                          overrides: ["wall_loops": .one("6")])])
        await m.loadMyPresets()
        await m.applyMyPreset(try XCTUnwrap(m.myPresets.first))
        XCTAssertEqual(m.process, "0.20 Standard @Snapmaker U1 (0.4 nozzle)")
        XCTAssertEqual(m.overrides.value(for: "wall_loops"), .one("6"))
        XCTAssertTrue(m.myPresetNote?.contains("0.28 Draft @Nowhere") == true, m.myPresetNote ?? "")
    }

    /// Rename, replace and delete reach the hub; delete leaves the screen's settings alone.
    func testRenameReplaceAndDelete() async throws {
        let (m, hub) = try await make()
        m.setOverride("wall_loops", to: .one("5"))
        _ = await m.saveMyPreset(name: "A")
        let p = try XCTUnwrap(m.myPresets.first)
        await m.renameMyPreset(p, to: "B")
        XCTAssertEqual(m.myPresets.first?.name, "B")
        m.setOverride("sparse_infill_density", to: .one("50%"))
        await m.updateMyPresetFromScreen(try XCTUnwrap(m.myPresets.first))
        let stored = await hub.myPresetStore
        XCTAssertEqual(stored.first?.overrides.count, 2)
        XCTAssertEqual(stored.first?.name, "B", "replacing keeps the name")
        await m.deleteMyPreset(try XCTUnwrap(m.myPresets.first))
        XCTAssertTrue(m.myPresets.isEmpty)
        let left = await hub.myPresetStore
        XCTAssertTrue(left.isEmpty)
        XCTAssertEqual(m.overrides.count, 2, "deleting a preset does not touch the settings on screen")
    }

    /// An older hub has no route: said in words, never an empty list that looks like "you have none".
    func testAnOlderHubSaysItCannotKeepPresets() async throws {
        let printers = try await MockHub(ticking: false).printers()
        let m = SliceFlowModel(path: "/x.stl", name: "x.stl", hubProvider: { PresetlessHub() }, printersProvider: { printers },
                               preferredPrinter: "u1", pollInterval: 0, maxMisses: 3, pause: { _ in })
        await m.start()
        await m.loadMyPresets()
        XCTAssertNotNil(m.myPresetsUnavailable)
        XCTAssertTrue(m.myPresetsUnavailable?.contains("too old") == true)
    }
}

/// A hub that slices but predates the presets route (the test defaults answer 404 for it).
private final class PresetlessHub: HubAPI, @unchecked Sendable {
    let mock = MockHub(ticking: false)
    var isMock: Bool { true }
    func slicerSchema() async throws -> SlicerSchema { try await mock.slicerSchema() }
    func slicerPresets(printerId: String) async throws -> SlicerPresets { try await mock.slicerPresets(printerId: printerId) }
    func slicerPresetValues(printerId: String, machine: String, process: String, filament: String) async throws -> SlicerPresetValues {
        try await mock.slicerPresetValues(printerId: printerId, machine: machine, process: process, filament: filament)
    }
    func printers() async throws -> [Printer] { try await mock.printers() }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { Catalogue(brands: []) }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
    func imageData(urlString: String) async throws -> Data { Data() }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func health() async throws -> HubHealth { throw HubError.notFound }
}

/// THE ROW IN USE, IN PIXELS: the preset the screen shows now is drawn on the tinted card, the others on the plain one.
@MainActor
final class MyPresetsPixelTests: XCTestCase {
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
        RunLoop.current.run(until: Date().addingTimeInterval(0.4))
        let image = UIGraphicsImageRenderer(size: size).image { _ in window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
        }
        window.isHidden = true
        return image
    }

    private func pixel(_ image: UIImage, _ x: Int, _ y: Int) -> (r: Int, g: Int, b: Int) {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        let i = (y * w + x) * 4
        return (Int(data[i]), Int(data[i + 1]), Int(data[i + 2]))
    }

    private func column(_ image: UIImage, x: Int) -> [(r: Int, g: Int, b: Int)] {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        return (0..<h).map { y in let i = (y * w + x) * 4; return (Int(data[i]), Int(data[i + 1]), Int(data[i + 2])) }
    }

    /// Theme.tintMark in light mode is #D6EBFF (214, 235, 255); a plain card is white. REVERT: drop the `fill:` on the row
    /// and the row in use looks like every other.
    func testThePresetInUseIsDrawnOnTheTintedCard() {
        let p = MyPreset(id: "1", name: "PETG strong", printer: "u1", process: "0.20 Standard", filament: ["Generic PETG"],
                         overrides: ["wall_loops": .one("4")])
        let size = CGSize(width: 390, height: 200)
        let view = VStack(spacing: 20) {
            MyPresetRowCard(preset: p, inUse: true, apply: {}, rename: {}, replace: {}, delete: {})
            MyPresetRowCard(preset: p, inUse: false, apply: {}, rename: {}, replace: {}, delete: {})
        }.padding(16).frame(width: 390, height: 200, alignment: .top).background(Color(white: 0.5))
        let img = render("my-presets-rows", view, size: size)
        let s = Int(img.scale)
        // Down a line just inside the cards' left edge, where no text is drawn: the tinted card, then the white one.
        let col = column(img, x: 24 * s)
        let tinted = col.filter { abs($0.r - 214) <= 6 && abs($0.g - 235) <= 6 && abs($0.b - 255) <= 6 }.count
        let white = col.filter { $0.r > 250 && $0.g > 250 && $0.b > 250 }.count
        XCTAssertGreaterThan(tinted, 30 * s, "the row in use is tinted (\(tinted) px)")
        XCTAssertGreaterThan(white, 30 * s, "another row is a plain card (\(white) px)")
    }
}
