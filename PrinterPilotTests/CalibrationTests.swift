import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// B4 on the phone: OrcaSlicer's calibration prints. The list (with its reasons for what is not offered), the parameters
/// checked as the hub checks them, the slice, the result's bands, and the queue as his own tap. Nothing here prints.
@MainActor
final class CalibrationTests: XCTestCase {
    private func make() async throws -> (CalibrationModel, MockHub) {
        let hub = MockHub(ticking: false)
        let m = CalibrationModel(printerId: "u1", printerName: "Snapmaker U1", hubProvider: { hub }, pollInterval: 0, pause: { _ in })
        await m.start()
        return (m, hub)
    }

    // MARK: the wire

    /// The live hub's own reply for the Snapmaker U1, cut to one test and one not offered.
    /// REVERT: read `default` only as a string and the tower's 230 °C default is lost.
    func testTheHubsListDecodes() throws {
        let json = #"{"calib_models":"/x","tests":[{"id":"temperature_tower","name":"Temperature tower","group":"temperature","what_it_tells_you":"Which nozzle temperature.","how_to_read":"Pick the block.","available":true,"params":[{"key":"start","label":"Hottest (bottom block)","unit":"°C","kind":"integer","default":230,"min":160,"max":500,"step":5,"multiple_of":5},{"key":"brim","label":"Brim","unit":"","kind":"bool","default":false},{"key":"top_surface_pattern","label":"Top surface pattern","unit":"","kind":"choice","default":"archimedeanchords","choices":[{"value":"archimedeanchords","label":"Archimedean chords"}]}]}],"not_offered":[{"id":"retraction_tower","name":"Retraction tower","why_not":"Not a height-range setting."}]}"#
        let l = try SlicerWire.calibrations(from: Data(json.utf8))
        let t = try XCTUnwrap(l.tests.first)
        XCTAssertEqual(t.params.map(\.defaultValue), ["230", "0", "archimedeanchords"])
        XCTAssertEqual(t.params[0].kind, .integer)
        XCTAssertEqual(t.params[0].multipleOf, 5)
        XCTAssertEqual(t.params[2].choices.first?.label, "Archimedean chords")
        XCTAssertEqual(l.notOffered.first?.whyNot, "Not a height-range setting.")
    }

    /// REVERT: send every parameter as text and the hub's number check refuses the tower.
    func testTheBodySendsNumbersAsNumbers() throws {
        let params = [CalibrationParam(key: "start", label: "S", unit: "°C", kind: .integer, defaultValue: "230", choices: []),
                      CalibrationParam(key: "step", label: "Step", unit: "", kind: .number, defaultValue: "0.002", choices: []),
                      CalibrationParam(key: "brim", label: "Brim", unit: "", kind: .bool, defaultValue: "0", choices: []),
                      CalibrationParam(key: "top_surface_pattern", label: "P", unit: "", kind: .choice, defaultValue: "monotonic", choices: [])]
        let o = try XCTUnwrap(JSONSerialization.jsonObject(with: CalibrationRules.body(
            printer: "u1", filament: "Generic PLA", machine: nil, process: nil, vendor: nil, params: params, values: ["start": "220"])) as? [String: Any])
        let p = try XCTUnwrap(o["params"] as? [String: Any])
        XCTAssertEqual(p["start"] as? Int, 220)
        XCTAssertEqual(p["step"] as? Double, 0.002)
        XCTAssertEqual(p["brim"] as? Bool, false, "no brim unless he turns it on")
        XCTAssertEqual(p["top_surface_pattern"] as? String, "monotonic")
        XCTAssertEqual(o["filament"] as? String, "Generic PLA")
        XCTAssertNil(o["machine"], "the hub picks the printer's own profile when none is named")
    }

    /// REVERT: drop the multiple-of check and 233 °C is sent for the hub to refuse.
    func testParametersAreCheckedAsTheHubChecksThem() {
        let p = CalibrationParam(key: "start", label: "Hottest (bottom block)", unit: "°C", kind: .integer, defaultValue: "230",
                                 min: 160, max: 500, step: 5, multipleOf: 5, choices: [])
        XCTAssertNil(CalibrationRules.problem(p, "230"))
        XCTAssertNotNil(CalibrationRules.problem(p, "233"))
        XCTAssertNotNil(CalibrationRules.problem(p, "150"))
        XCTAssertNotNil(CalibrationRules.problem(p, "warm"))
        XCTAssertNotNil(CalibrationRules.problem(p, "232.5"))
        XCTAssertEqual(CalibrationRules.bandLine(.init(fromMm: 0, toMm: 10, value: 230, unit: "°C", text: nil)), "0 to 10 mm: 230 °C")
    }

    // MARK: the journey

    /// A test not offered on this printer cannot be sliced, and says why.
    func testATestNotOfferedSaysWhyAndCannotBeSliced() async throws {
        let (m, hub) = try await make()
        XCTAssertEqual(m.load, .ready)
        XCTAssertEqual(m.filament, "Generic PLA @System")
        let pa = try XCTUnwrap(m.list?.tests.first { $0.id == "pressure_advance_tower" })
        XCTAssertEqual(m.cannotSlice(pa), "A Bambu printer sets pressure advance itself, so this test is not offered for it.")
        await m.slice(pa)
        let calls = await hub.calibrationCalls
        XCTAssertTrue(calls.isEmpty)
        XCTAssertEqual(m.list?.notOffered.first?.id, "retraction_tower")
    }

    /// Slice, poll, show the bands; the queue only on his tap. REVERT: add to the queue when the slice finishes and the
    /// queue call below happens before the tap.
    func testSliceThenTheBandsThenTheQueueOnlyOnHisTap() async throws {
        let (m, hub) = try await make()
        let tower = try XCTUnwrap(m.list?.tests.first { $0.id == "temperature_tower" })
        m.set(tower, tower.params[0], "220")
        XCTAssertNil(m.cannotSlice(tower))
        await m.slice(tower)
        let calls = await hub.calibrationCalls
        XCTAssertEqual(calls.first?.test, "temperature_tower")
        XCTAssertEqual((calls.first?.body["params"] as? [String: Any])?["start"] as? Int, 220)
        for _ in 0..<200 where m.job?.isFinished != true { try await Task.sleep(nanoseconds: 5_000_000) }
        XCTAssertEqual(m.job?.succeeded, true)
        XCTAssertEqual(m.run?.bands.map(CalibrationRules.bandLine), ["0 to 10 mm: 230 °C", "10 to 20 mm: 225 °C"])
        let before = await hub.queueEntries.count
        XCTAssertEqual(m.queueAdd, .idle, "nothing queued by itself")
        await m.addToQueue()
        XCTAssertEqual(m.queueAdd, .added)
        let after = await hub.queueEntries.count
        XCTAssertEqual(after, before + 1)
    }

    /// A refusal in the hub's words, and a typed problem before anything is sent.
    func testRefusalsAreSaid() async throws {
        let (m, hub) = try await make()
        let tower = try XCTUnwrap(m.list?.tests.first { $0.id == "temperature_tower" })
        m.set(tower, tower.params[0], "233")
        XCTAssertNotNil(m.cannotSlice(tower))
        m.set(tower, tower.params[0], "999")
        XCTAssertNil(CalibrationRules.problem(CalibrationParam(key: "start", label: "S", unit: "", kind: .integer, defaultValue: "1", choices: []), "999"))
        await m.slice(tower)                          // over the hub's max (500): refused here, nothing sent
        let none = await hub.calibrationCalls
        XCTAssertTrue(none.isEmpty)
    }
}

/// THE TEST LIST, IN PIXELS: a test not offered for this printer is drawn faded, an offered one in full ink.
@MainActor
final class CalibrationPixelTests: XCTestCase {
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

    /// The darkest pixel (r + g + b) in the picture: the deepest ink drawn.
    private func darkest(_ image: UIImage) -> Int {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        var best = 765
        for i in stride(from: 0, to: data.count, by: 4) { best = min(best, Int(data[i]) + Int(data[i + 1]) + Int(data[i + 2])) }
        return best
    }

    /// REVERT: draw a test that is not offered like one that is (no fade, the same title colour) and both inks are as dark.
    func testATestNotOfferedIsDrawnFaded() {
        let on = CalibrationTest(id: "t", name: "Temperature tower", group: "", whatItTellsYou: "Which temperature.", howToRead: "",
                                 available: true, whyNot: nil, params: [])
        var off = on; off.available = false; off.whyNot = "A Bambu printer sets pressure advance itself."
        let size = CGSize(width: 390, height: 110)
        let a = render("calibration-row-offered", CalibrationTestRow(test: on).padding(16).frame(width: 390, height: 110).background(Color.white), size: size)
        let b = render("calibration-row-not-offered", CalibrationTestRow(test: off).padding(16).frame(width: 390, height: 110).background(Color.white), size: size)
        XCTAssertLessThan(darkest(a), 200, "an offered test's title is in full ink: \(darkest(a))")
        XCTAssertGreaterThan(darkest(b), darkest(a) + 120, "a test not offered is faded: \(darkest(b)) vs \(darkest(a))")
    }
}
