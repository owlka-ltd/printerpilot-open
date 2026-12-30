import XCTest
@testable import PrinterPilot

/// Stage C1: the plate controls Orca already has, sent as `plate: {...}` only when the customer changed something.
@MainActor
final class SlicePlateTests: XCTestCase {
    private func request(_ plate: SlicePlateOptions = SlicePlateOptions()) -> SliceRequest {
        var r = SliceRequest(modelPath: "/Users/alex/a.3mf", printerId: "u1", vendor: "Snapmaker", machine: "M", process: "P",
                             filament: "F", overrides: ["wall_loops": .one("3")])
        r.plate = plate
        return r
    }

    private func json(_ r: SliceRequest) throws -> [String: Any] {
        try XCTUnwrap(JSONSerialization.jsonObject(with: r.body()) as? [String: Any])
    }

    private func plate(_ o: SlicePlateOptions) throws -> [String: Any] {
        try XCTUnwrap(try json(request(o))["plate"] as? [String: Any], "a changed option sends a plate object")
    }

    /// AN UNTOUCHED SCREEN SENDS TODAY'S REQUEST EXACTLY: no `plate` key at all, every other key as before.
    /// MUTANT: make `wire` return `[:]` instead of nil when nothing changed, or always send `arrange`.
    func testUnchangedSendsNoPlateKeyAndTheSameRequestAsBefore() throws {
        let o = try json(request())
        XCTAssertNil(o["plate"], "no plate key for an untouched plate")
        XCTAssertEqual(Set(o.keys), ["model_path", "printer", "machine", "process", "filament", "vendor", "overrides"])
        XCTAssertTrue(SlicePlateOptions().isDefault)
        XCTAssertNil(SlicePlateOptions().wire)
        // Changed and put back: still nothing.
        var back = SlicePlateOptions(); back.rotateZ = 90; back.rotateZ = 0; back.arrange = false; back.arrange = true
        XCTAssertNil(try json(request(back))["plate"])
    }

    /// Each control maps to the hub's own key, in the hub's units, and ONLY that key is sent.
    /// MUTANT: send scale as a percentage (150 instead of 1.5), map rotate X to `rotate`, or send copies as a number.
    func testEachChangeSendsOnlyItsOwnKeyInTheHubsUnits() throws {
        var o = SlicePlateOptions(); o.plate = 2
        XCTAssertEqual(try plate(o) as NSDictionary, ["plate": 2])
        o = SlicePlateOptions(); o.arrange = false
        XCTAssertEqual(try plate(o) as NSDictionary, ["arrange": false])
        o = SlicePlateOptions(); o.orient = true
        XCTAssertEqual(try plate(o) as NSDictionary, ["orient": true])
        o = SlicePlateOptions(); o.rotateZ = 90
        XCTAssertEqual(try plate(o) as NSDictionary, ["rotate": 90])
        o = SlicePlateOptions(); o.rotateX = -45; o.rotateY = 30
        XCTAssertEqual(try plate(o) as NSDictionary, ["rotate_x": -45, "rotate_y": 30])
        o = SlicePlateOptions(); o.scalePercent = 150
        XCTAssertEqual(try plate(o) as NSDictionary, ["scale": 1.5])
        o = SlicePlateOptions(); o.copies = 4
        XCTAssertEqual(try plate(o) as NSDictionary, ["clone_objects": "4"], "the hub's clone_objects takes a list as text")
        // Every key the app can send is one the hub accepts (runner.plate_args `known`); an unknown key fails the slice there.
        var all = SlicePlateOptions(plate: 1, arrange: false, orient: true, rotateZ: 15, rotateX: 15, rotateY: 15, scalePercent: 50, copies: 2)
        all.copies = 2
        let hubKnown: Set<String> = ["plate", "arrange", "orient", "rotate", "rotate_x", "rotate_y", "scale", "repetitions",
                                     "clone_objects", "skip_objects", "ensure_on_bed"]
        XCTAssertTrue(Set(try plate(all).keys).isSubset(of: hubKnown))
    }

    // MARK: The words

    /// MUTANT: offer a plate picker for an STL, or keep offering one once a slice showed a single plate.
    func testPlateChoices() {
        XCTAssertNil(SlicePlateText.plateChoices(isProject: false, knownCount: nil), "an STL has one plate")
        XCTAssertNil(SlicePlateText.plateChoices(isProject: true, knownCount: 1), "a project shown to have one plate: nothing to pick")
        XCTAssertEqual(SlicePlateText.plateChoices(isProject: true, knownCount: 3), [0, 1, 2, 3])
        XCTAssertEqual(SlicePlateText.plateChoices(isProject: true, knownCount: nil)?.first, 0)
        XCTAssertEqual(SlicePlateText.plateLabel(0), "All plates")
        XCTAssertEqual(SlicePlateText.plateLabel(2), "Plate 2 only")
    }

    func testSummarySaysWhatWillHappen() {
        XCTAssertEqual(SlicePlateText.summary(SlicePlateOptions(), isProject: true), "As in the file")
        var o = SlicePlateOptions(); o.rotateZ = 90; o.scalePercent = 150; o.copies = 3
        XCTAssertEqual(SlicePlateText.summary(o, isProject: false), "Turned 90°, 150% size, 3 copies")
        XCTAssertEqual(SlicePlateText.summary(o, isProject: true), "Turned 90°, 150% size", "copies are not offered for a project")
        // MUTANT: drop `!arrangeLocked(o)` in `summary`, so his remembered Arrange-off is announced while a turn overrides it.
        var s = SlicePlateOptions(); s.arrange = false; s.orient = true
        XCTAssertEqual(SlicePlateText.summary(s, isProject: false), "Kept where the file puts it, auto-oriented")
        s.rotateX = 15
        XCTAssertEqual(SlicePlateText.summary(s, isProject: false), "Auto-oriented, tipped 15° on X and 0° on Y")
    }

    // MARK: Through the flow

    private func flow(path: String) async throws -> (SliceFlowModel, MockHub) {
        let hub = MockHub(ticking: false)
        let printers = try await hub.printers()
        let m = SliceFlowModel(path: path, name: (path as NSString).lastPathComponent, hubProvider: { hub },
                               printersProvider: { printers }, preferredPrinter: "u1", pollInterval: 0, maxMisses: 3, pause: { _ in })
        await m.start()
        return (m, hub)
    }

    /// The Slice button carries the plate; untouched it carries none; a project never sends copies, an STL never a plate number.
    /// And Prepare never slices unasked: changing a control sends nothing.
    /// MUTANT: drop `request.plate = sendablePlate` in `slice()`, or let `sendablePlate` pass copies through for a 3MF.
    func testTheSliceButtonSendsThePlateOnlyWhenChanged() async throws {
        let (m, hub) = try await flow(path: "/Users/alex/Desktop/benchy.3mf")
        await m.slice(); await m.waitUntilSettled()
        let first = await hub.sliceCalls.last
        XCTAssertNil(try XCTUnwrap(JSONSerialization.jsonObject(with: try XCTUnwrap(first).body()) as? [String: Any])["plate"])

        let before = await hub.sliceCalls.count
        m.plateOptions.rotateZ = 90; m.plateOptions.copies = 5; m.plateOptions.plate = 2
        let after = await hub.sliceCalls.count
        XCTAssertEqual(after, before, "changing a plate control never slices")
        await m.slice(); await m.waitUntilSettled()
        let lastCall = await hub.sliceCalls.last
        let sent = try XCTUnwrap(lastCall).plate
        XCTAssertEqual(sent.rotateZ, 90)
        XCTAssertEqual(sent.copies, 1, "copies are not sent for a project")
        XCTAssertEqual(sent.plate, 0, "the mock's slice said the file has ONE plate, so plate 2 is not sent")

        let (s, shub) = try await flow(path: "/Users/alex/Desktop/hook.stl")
        s.plateOptions.copies = 3; s.plateOptions.plate = 2
        await s.slice(); await s.waitUntilSettled()
        let stlCall = await shub.sliceCalls.last
        let stl = try XCTUnwrap(stlCall).plate
        XCTAssertEqual(stl.copies, 3)
        XCTAssertEqual(stl.plate, 0, "an STL has no plate numbers")
    }

    /// An all-plates slice says how many plates the file has, and the picker follows it.
    /// MUTANT: drop the `didSet` on `job`.
    func testAnAllPlatesSliceTeachesThePlateCount() async throws {
        let (m, _) = try await flow(path: "/Users/alex/Desktop/benchy.3mf")
        XCTAssertNil(m.knownPlateCount)
        await m.slice(); await m.waitUntilSettled()
        XCTAssertEqual(m.knownPlateCount, 1)
        XCTAssertNil(SlicePlateText.plateChoices(isProject: m.isProject, knownCount: m.knownPlateCount))
    }

    /// A tip or a turn locks Arrange: shown off and disabled with one line; his own choice comes back at 0; the wire is unchanged.
    /// MUTANT: lock on rotateZ only, show `o.arrange` while locked, or write the shown value back into the options.
    func testArrangeIsOffAndLockedWhileTippedOrTurnedAndHisChoiceComesBack() throws {
        XCTAssertEqual(SlicePlateText.arrangeOffWhileTurned, "Off while the model is tipped or turned, so it keeps the angle you set.")
        var o = SlicePlateOptions()
        XCTAssertFalse(SlicePlateText.arrangeLocked(o))
        XCTAssertTrue(SlicePlateText.arrangeShown(o))
        for set in [{ (x: inout SlicePlateOptions) in x.rotateZ = 15 }, { $0.rotateX = -15 }, { $0.rotateY = 90 }] {
            o = SlicePlateOptions(); set(&o)
            XCTAssertTrue(SlicePlateText.arrangeLocked(o))
            XCTAssertFalse(SlicePlateText.arrangeShown(o), "shown off while locked")
            XCTAssertTrue(o.arrange, "his own choice is still held")
            o.rotateX = 0; o.rotateY = 0; o.rotateZ = 0
            XCTAssertFalse(SlicePlateText.arrangeLocked(o))
            XCTAssertTrue(SlicePlateText.arrangeShown(o), "back at 0 it is enabled and on again")
        }
        o = SlicePlateOptions(); o.arrange = false; o.rotateZ = 90
        XCTAssertFalse(SlicePlateText.arrangeShown(o))
        o.rotateZ = 0
        XCTAssertFalse(SlicePlateText.arrangeShown(o), "he had it off: off is what comes back")
        o.arrange = true; o.rotateZ = 90
        XCTAssertEqual(try plate(o) as NSDictionary, ["rotate": 90], "the wire is only what he chose")
    }
}
