import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// C2 on the phone: one object's own settings and height ranges, sent the way `POST /v1/slicer/slice` takes them. Each test
/// names the change that makes it fail (REVERT).
@MainActor
final class SliceObjectsTests: XCTestCase {
    private func make(path: String = "/Users/alex/Desktop/two-cubes.3mf") async throws -> (SliceFlowModel, MockHub) {
        let hub = MockHub(ticking: false)
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: path, name: (path as NSString).lastPathComponent, hubProvider: { hub },
                               printersProvider: { printers }, preferredPrinter: "u1", pollInterval: 0, maxMisses: 3, pause: { _ in })
        await m.start()
        await m.loadObjects()
        return (m, hub)
    }

    // MARK: the wire

    /// The live hub's own reply for a real multi-part 3MF (Busy Gecko), cut to one object.
    /// REVERT: key-convert the overrides and `extruder` survives but `sparse_infill_density` becomes camel case.
    func testTheHubsObjectListDecodes() throws {
        let json = #"{"model":"Busy Gecko.3mf","kind":"3mf","project":true,"objects":[{"id":10,"index":1,"name":"组合体","parts":[{"id":8,"name":"braco suavizado.stl","type":"normal_part","overrides":{"extruder":"1"}}],"overrides":{"extruder":"1","sparse_infill_density":"30%"},"ranges":[{"from_mm":8,"to_mm":14.5,"overrides":{"layer_height":"0.2"}}],"instances":1,"plates":[1],"size_mm":null}]}"#
        let l = try SlicerWire.sliceObjects(from: Data(json.utf8))
        XCTAssertTrue(l.project)
        let o = try XCTUnwrap(l.objects.first)
        XCTAssertEqual(o.id, 10)
        XCTAssertEqual(o.name, "组合体")
        XCTAssertEqual(o.overrides["sparse_infill_density"], .one("30%"))
        XCTAssertEqual(o.parts.first?.overrides["extruder"], .one("1"), "a part's settings stay on the part")
        XCTAssertEqual(o.ranges.first?.toMm, 14.5)
        XCTAssertNil(o.sizeMm)
        XCTAssertNil(l.objectKeys, "this hub sends no lists, so the app's copy of Orca's split is used")
    }

    /// REVERT: send a removed setting as a missing key instead of `null` and the file's own setting is never removed.
    func testARequestSaysNullToRemoveAndSendsRangesWhole() throws {
        let removed: SettingValue? = nil
        let r = SliceObjectRequest(id: 5, overrides: ["wall_loops": .one("6"), "brim_type": removed],
                                   ranges: [HeightRange(fromMm: 20, toMm: 30, overrides: ["sparse_infill_density": .one("100%")])])
        let o = r.wire
        XCTAssertEqual(o["id"] as? Int, 5)
        let ov = try XCTUnwrap(o["overrides"] as? [String: Any])
        XCTAssertEqual(ov["wall_loops"] as? String, "6")
        XCTAssertTrue(ov["brim_type"] is NSNull)
        let ranges = try XCTUnwrap(o["ranges"] as? [[String: Any]])
        XCTAssertEqual(ranges.first?["from_mm"] as? Double, 20)
        XCTAssertEqual((ranges.first?["overrides"] as? [String: Any])?["sparse_infill_density"] as? String, "100%")
        XCTAssertNil(SliceObjectRequest(id: 1, overrides: ["a": .one("1")]).wire["ranges"], "untouched ranges are not sent")
    }

    /// The bundled split is the hub's, key for key. REVERT: edit either list and this fails.
    func testTheAppsListOfObjectSettingsIsTheHubsOwn() throws {
        let repo = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        let url = repo.appendingPathComponent("hub/printerpilot_hub/slicer/data/orca-object-keys-\(ObjectSettingKeys.orcaTag).json")
        let d = try XCTUnwrap(try JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: Any])
        XCTAssertEqual(Set((d["object"] as? [String]) ?? []), ObjectSettingKeys.object)
        XCTAssertEqual(Set((d["region"] as? [String]) ?? []), ObjectSettingKeys.region)
        XCTAssertTrue(ObjectSettingKeys.forObject(nil).contains("wall_loops"))
        XCTAssertFalse(ObjectSettingKeys.forObject(nil).contains("skirt_loops"), "a whole-plate setting is not offered")
        XCTAssertTrue(ObjectSettingKeys.forRange(nil).contains("layer_height"))
    }

    /// The hub's own lists win when it sends them (`object_keys` / `range_keys`); the app's copy is only the fallback.
    /// REVERT: decode neither field (or ignore them in `forObject`/`forRange`) and the app's copy answers instead.
    func testTheHubsListsWinWhenSent() throws {
        let json = #"{"model":"a.3mf","kind":"3mf","project":true,"objects":[],"object_keys":["wall_loops","zz_hub_only"],"range_keys":["layer_height"]}"#
        let l = try SlicerWire.sliceObjects(from: Data(json.utf8))
        XCTAssertEqual(l.objectKeys, ["wall_loops", "zz_hub_only"])
        XCTAssertEqual(l.rangeKeys, ["layer_height"])
        XCTAssertEqual(ObjectSettingKeys.forObject(l), ["wall_loops", "zz_hub_only"])
        XCTAssertEqual(ObjectSettingKeys.forRange(l), ["layer_height"])
        XCTAssertNotEqual(ObjectSettingKeys.forObject(nil), ObjectSettingKeys.forObject(l), "without them the app's copy is used")
        XCTAssertFalse(ObjectSettingKeys.forObject(nil).contains("zz_hub_only"))
    }

    /// Object ids belong to one plate of one file. REVERT: drop `objectsContextChanged()` and the edit survives the change.
    func testChangingThePlateDropsEditsAndReloadsTheList() async throws {
        let (m, hub) = try await make()
        m.setObjectSetting(2, "sparse_infill_density", to: .one("100%"))
        XCTAssertEqual(m.objectChangeCount, 1)
        m.plateOptions.plate = 2
        XCTAssertEqual(m.objectChangeCount, 0, "an edit made on plate 1 must not attach to plate 2's objects")
        XCTAssertTrue(m.sendableObjects.isEmpty)
        for _ in 0..<50 where m.objectsLoad != .ready { await Task.yield() }
        XCTAssertEqual(m.objectsLoad, .ready)
        XCTAssertNotNil(m.objectList, "reloaded for the new plate")
        m.plateOptions.copies = 3
        XCTAssertNotNil(m.objectList, "a change that is not the plate leaves the list alone")
        _ = hub
    }

    /// REVERT: drop the `modelPath` didSet and a plate of M copies keeps the edits made on the old file.
    func testChangingTheModelDropsEditsAndTheList() async throws {
        let hub = MockHub(ticking: false)
        CopiesPlates.record(plate: "/lib/d#copies=9", original: "/lib/d.3mf", count: 9, printerId: "u1")
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: "/lib/d#copies=9", name: "d", hubProvider: { hub }, printersProvider: { printers },
                               preferredPrinter: "u1", pollInterval: 0, maxMisses: 3, pause: { _ in })
        m.setObjectSetting(1, "wall_loops", to: .one("6"))
        XCTAssertEqual(m.objectChangeCount, 1)
        await m.useCopies(4)
        XCTAssertNotEqual(m.modelPath, "/lib/d#copies=9")
        XCTAssertEqual(m.objectChangeCount, 0)
        XCTAssertNil(m.objectList)
    }

    /// REVERT: drop the overlap check and the hub's 422 arrives instead of the words beside the field.
    func testRangesAreCheckedTheWayTheHubChecksThem() {
        let r = [HeightRange(fromMm: 10, toMm: 20, overrides: [:])]
        XCTAssertNotNil(ObjectSettingRules.rangeProblem(from: 15, to: 25, existing: r, height: nil), "overlap")
        XCTAssertNil(ObjectSettingRules.rangeProblem(from: 20, to: 25, existing: r, height: nil), "touching is not overlapping")
        XCTAssertNotNil(ObjectSettingRules.rangeProblem(from: 5, to: 5, existing: [], height: nil))
        XCTAssertNotNil(ObjectSettingRules.rangeProblem(from: 30, to: 40, existing: [], height: 20), "above the object")
        XCTAssertNotNil(ObjectSettingRules.rangeProblem(from: .nan, to: 4, existing: [], height: nil))
        XCTAssertEqual(ObjectSettingRules.summary(own: 2, ranges: 1), "2 own settings \u{00B7} 1 height range")
    }

    // MARK: the journey

    /// His changes to one object reach the slice request, and an object he did not touch is not sent.
    /// REVERT: drop `request.objects = sendableObjects` from `slice()` and the hub never hears of them.
    func testOneObjectsOwnSettingsAndARangeReachTheSlice() async throws {
        let (m, hub) = try await make()
        XCTAssertEqual(m.objectList?.objects.map(\.name), ["Cube A", "Cube B"])
        XCTAssertTrue(m.sendableObjects.isEmpty, "nothing changed, nothing sent")
        m.setObjectSetting(2, "sparse_infill_density", to: .one("100%"))
        XCTAssertNil(m.addRange(5, from: 2, to: 6))
        m.setRangeSetting(5, try XCTUnwrap(m.objectRanges(5).first).id, "wall_loops", to: .one("8"))
        await m.slice()
        let calls = await hub.sliceCalls
        let sent = try XCTUnwrap(calls.last)
        XCTAssertEqual(sent.objects.map(\.id), [2, 5])
        XCTAssertEqual(sent.objects[0].overrides["sparse_infill_density"], .some(.one("100%")))
        XCTAssertNil(sent.objects[0].ranges, "Cube A's ranges untouched")
        XCTAssertEqual(sent.objects[1].ranges?.map(\.fromMm), [2, 8], "Cube B's ranges sent whole: the new one and the file's")
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: sent.body()) as? [String: Any])
        XCTAssertEqual((body["objects"] as? [[String: Any]])?.count, 2)
    }

    /// What the file carries shows, a removal is sent as null, and undoing brings it back to nothing sent.
    func testTheFilesOwnSettingsShowAndCanBeRemovedAndUndone() async throws {
        let (m, _) = try await make()
        XCTAssertEqual(m.objectOverrides(5)["wall_loops"], .one("4"), "Cube B carries its own wall count")
        XCTAssertEqual(m.objectRanges(5).count, 1)
        m.clearObjectSetting(5, "wall_loops")
        XCTAssertNil(m.objectOverrides(5)["wall_loops"])
        XCTAssertEqual(m.sendableObjects.first?.overrides["wall_loops"], .some(nil))
        m.setObjectSetting(5, "wall_loops", to: .one("4"))
        XCTAssertTrue(m.sendableObjects.isEmpty, "set back to what the file had: no change")
        m.removeRange(5, try XCTUnwrap(m.objectRanges(5).first).id)
        XCTAssertEqual(m.sendableObjects.first?.ranges, [], "removing the file's range sends an empty list")
        m.resetObject(5)
        XCTAssertTrue(m.sendableObjects.isEmpty)
    }

    /// The hub's per-object refusal (`refused`, with where) is shown in its words. REVERT: parse only `rejected` and the
    /// screen says "refused" without saying which setting.
    func testTheHubsRefusalNamesTheSettingAndWhere() {
        let json = #"{"reason":"Some object settings were refused.","fix":"Remove them and try again.","refused":[{"key":"skirt_loops","where":"Cube B","reason":"Skirt loops is a whole-plate setting, so one object cannot have its own."}]}"#
        do {
            _ = try SlicerWire.result(status: 422, data: Data(json.utf8))
            XCTFail("a 422 throws")
        } catch let f as SlicerFailure {
            XCTAssertEqual(f.rejected.first?.key, "skirt_loops")
            XCTAssertTrue(f.message.contains("Skirt loops is a whole-plate setting"), f.message)
            XCTAssertTrue(f.message.contains("(Cube B)"), f.message)
        } catch { XCTFail("\(error)") }
    }

    /// An older hub without the route says so in words.
    func testAnOlderHubSaysSo() async throws {
        let hub = MockHub(ticking: false)
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: "/x.stl", name: "x.stl", hubProvider: { NoObjectsHub(mock: hub) }, printersProvider: { printers },
                               preferredPrinter: "u1", pollInterval: 0, maxMisses: 3, pause: { _ in })
        await m.loadObjects()
        guard case .failed(let why) = m.objectsLoad else { return XCTFail("\(m.objectsLoad)") }
        XCTAssertTrue(why.contains("too old"))
    }
}

private final class NoObjectsHub: HubAPI, @unchecked Sendable {
    let mock: MockHub
    init(mock: MockHub) { self.mock = mock }
    var isMock: Bool { true }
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

/// THE OBJECT HE CHANGED, IN PIXELS: its row on the Objects screen is drawn on the tinted card, the others plain.
@MainActor
final class SliceObjectsPixelTests: XCTestCase {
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

    private func column(_ image: UIImage, x: Int) -> [(r: Int, g: Int, b: Int)] {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        return (0..<h).map { y in let i = (y * w + x) * 4; return (Int(data[i]), Int(data[i + 1]), Int(data[i + 2])) }
    }

    /// Theme.tintMark (214, 235, 255) for the changed object, white for the untouched one. REVERT: drop the `fill:` on the
    /// row and both cards are white.
    func testTheChangedObjectIsTinted() async throws {
        let hub = MockHub(ticking: false)
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: "/x/two.3mf", name: "two.3mf", hubProvider: { hub }, printersProvider: { printers },
                               preferredPrinter: "u1", pollInterval: 0, maxMisses: 3, pause: { _ in })
        await m.start()
        await m.loadObjects()
        m.setObjectSetting(5, "sparse_infill_density", to: .one("100%"))
        let img = render("slice-objects", NavigationStack { SliceObjectsView(model: m) }, size: CGSize(width: 390, height: 600))
        let px = column(img, x: Int(img.scale) * 30)
        let tinted = px.filter { abs($0.r - 214) <= 4 && abs($0.g - 235) <= 4 && abs($0.b - 255) <= 4 }.count
        let white = px.filter { $0.r >= 253 && $0.g >= 253 && $0.b >= 253 }.count
        XCTAssertGreaterThan(tinted, 40 * Int(img.scale), "Cube B's card is tinted (\(tinted) px)")
        XCTAssertGreaterThan(white, 40 * Int(img.scale), "Cube A's card is plain (\(white) px)")
    }
}
