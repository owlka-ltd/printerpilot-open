import XCTest
import Vision
import SwiftUI
import UIKit
import Combine
import SceneKit
import simd
@testable import PrinterPilot

/// The layer preview: its wire shapes, its decoding, its honesty, and the scene it builds.
///
/// `Fixtures/toolpaths-summary.json` and `toolpaths-window.json` are the hub's own replies for a synthetic file written
/// the way OrcaSlicer 2.3.1 writes one for a Sovol SV08 Max (four layers; `hub/tests/fixtures/orca_sv08max_first4layers.gcode`).
/// They are not hand-written, so the decoder is tested against what the hub actually sends.
///
/// Each test names the change that makes it fail (REVERT). The commit message lists the ones that were run.
final class LayerPreviewTests: XCTestCase {
    private func fixture(_ name: String) throws -> Data {
        let url = try XCTUnwrap(Bundle(for: LayerPreviewTests.self).url(forResource: name, withExtension: "json"),
                                "the fixture is not in the test bundle: add Fixtures/\(name).json to PrinterPilotTests")
        return try Data(contentsOf: url)
    }
    private func summary() throws -> ToolpathSummary { try HubCoding.decode(ToolpathSummary.self, from: try fixture("toolpaths-summary")) }
    private func window() throws -> ToolpathWindow { try HubCoding.decode(ToolpathWindow.self, from: try fixture("toolpaths-window")) }

    // MARK: the wire

    /// REVERT: change `ToolpathSummary.layerCount`'s key or drop snake-case decoding and this fails to decode at all.
    func testTheHubsOwnSummaryDecodes() throws {
        let s = try summary()
        XCTAssertEqual(s.layerCount, 4)
        XCTAssertEqual(s.layers.count, 4)
        XCTAssertEqual(s.z(ofLayer: 0), 0.25)
        XCTAssertEqual(s.height(ofLayer: 1), 0.2)
        XCTAssertEqual(s.bed ?? [], [0, 0, 500, 500])
        XCTAssertTrue(s.types.contains { $0.name == "Outer wall" }, "the slicer's own spelling")
        XCTAssertEqual(s.filamentColours.first, "#26A69A")
        XCTAssertEqual(s.tools.first?.index, 0)
        XCTAssertTrue(s.complete)
    }

    /// REVERT: decode `Run` as a keyed object instead of the hub's `[type, tool, width, count]` array and the window fails.
    func testTheHubsOwnWindowDecodesIncludingTheRunArrays() throws {
        let w = try window()
        XCTAssertEqual(w.layers.map(\.n), [1, 2, 3, 4])
        XCTAssertNil(w.next, "the last window says there is no more")
        let first = try XCTUnwrap(w.layers.first?.runs.first)
        XCTAssertEqual(first.tool, 0)
        XCTAssertEqual(try XCTUnwrap(first.width), 0.5, accuracy: 1e-9, "the skirt's own width")
        XCTAssertGreaterThan(first.count, 2)
    }

    func testAReplyWithNullZHeightAndTypeStillDecodes() throws {
        let json = #"{"layer_count":1,"layers":[[null,null]],"unit":0.01,"origin":[0,0],"bed":null,"bounds":null,"types":[{"name":null,"length_mm":5.0,"share":1.0,"moves":1}],"tools":[{"index":null,"colour":null,"length_mm":5.0}],"filament_colours":[],"complete":true}"#
        let s = try HubCoding.decode(ToolpathSummary.self, from: Data(json.utf8))
        XCTAssertNil(s.z(ofLayer: 0)); XCTAssertNil(s.height(ofLayer: 0)); XCTAssertNil(s.types[0].name); XCTAssertNil(s.bed)
    }

    // MARK: decoding the points

    /// REVERT: read the points as big-endian, or forget the origin, and every coordinate is wrong by a lot.
    func testRealPointsLandInsideTheBedTheFileDeclares() throws {
        let s = try summary(), w = try window()
        for l in w.layers {
            let d = try XCTUnwrap(LayerDecoder.decode(l, summary: s), "layer \(l.n) must decode")
            XCTAssertFalse(d.runs.isEmpty)
            for r in d.runs { for p in r.points {
                XCTAssertTrue(p.x >= 0 && p.x <= 500 && p.y >= 0 && p.y <= 500, "\(p) is off the 500 mm bed")
            } }
        }
        let layer1 = try XCTUnwrap(LayerDecoder.decode(w.layers[0], summary: s))
        XCTAssertEqual(layer1.z, 0.25); XCTAssertEqual(layer1.height, 0.25)
        // The SV08 skirt starts at (231.669, 231.459), to within the hub's 0.01 mm step.
        let skirt = try XCTUnwrap(layer1.runs.first { if case .feature(let i) = $0.kind { return s.types[i].name == "Skirt" } else { return false } })
        XCTAssertEqual(skirt.points[0].x, 231.669, accuracy: 0.02)
        XCTAssertEqual(skirt.points[0].y, 231.459, accuracy: 0.02)
    }

    /// REVERT: drop the byte-count check and a short blob decodes into garbage (or reads past the buffer).
    func testALayerThatDoesNotAddUpIsLeftOutNotDrawnAsGarbage() throws {
        let s = try summary(), good = try window().layers[0]
        XCTAssertNotNil(LayerDecoder.decode(good, summary: s))
        let short = ToolpathWindow.Layer(n: 1, runs: good.runs, points: String(good.points.dropLast(8)), simplified: nil)
        XCTAssertNil(LayerDecoder.decode(short, summary: s), "fewer bytes than the runs claim")
        let notBase64 = ToolpathWindow.Layer(n: 1, runs: good.runs, points: "###", simplified: nil)
        XCTAssertNil(LayerDecoder.decode(notBase64, summary: s))
        let badType = ToolpathWindow.Layer(n: 1, runs: [.init(type: 99, tool: 0, width: 0.4, count: 2)], points: Data(count: 8).base64EncodedString(), simplified: nil)
        XCTAssertNil(LayerDecoder.decode(badType, summary: s), "a type index the legend does not have")
        let past = ToolpathWindow.Layer(n: 9, runs: [.init(type: 0, tool: 0, width: 0.4, count: 2)], points: Data(count: 8).base64EncodedString(), simplified: nil)
        XCTAssertNil(LayerDecoder.decode(past, summary: s), "layer 9 of a 4-layer print")
    }

    func testTravelAndWipeAreTheirOwnKindsAndNoToolIsNil() throws {
        let s = try summary()
        let l = ToolpathWindow.Layer(n: 2, runs: [.init(type: -1, tool: -1, width: nil, count: 2), .init(type: -2, tool: 0, width: nil, count: 2)],
                                     points: Data(count: 16).base64EncodedString(), simplified: true)
        let d = try XCTUnwrap(LayerDecoder.decode(l, summary: s))
        XCTAssertEqual(d.runs.map(\.kind), [.travel, .wipe])
        XCTAssertNil(d.runs[0].tool, "the G-code named no tool: it is not assumed to be tool 0")
        XCTAssertTrue(d.thinned)
    }

    // MARK: feature names and colours — nothing invented

    /// REVERT: make `style(for: nil)` return a known category's colour (guessing an unknown move into "Outer wall").
    func testAMoveWithNoTypeIsUnknownAndNeverGuessedIntoACategory() {
        let u = LayerFeatureStyle.style(for: nil)
        XCTAssertEqual(u.title, "Unknown")
        XCTAssertFalse(u.known)
        XCTAssertEqual(u.hex, LayerFeatureStyle.unknownHex)
        for name in LayerFeatureStyle.order { XCTAssertNotEqual(LayerFeatureStyle.style(for: name).hex, LayerFeatureStyle.unknownHex, name) }
    }

    func testANameWeHaveNoColourForKeepsItsOwnNameAndANeutralColour() {
        let s = LayerFeatureStyle.style(for: "Mystery fill")
        XCTAssertEqual(s.title, "Mystery fill")
        XCTAssertFalse(s.known)
        XCTAssertEqual(s.hex, LayerFeatureStyle.unrecognisedHex)
        XCTAssertNotEqual(LayerFeatureStyle.unrecognisedHex, LayerFeatureStyle.unknownHex, "unknown and unrecognised are different things")
    }

    func testKnownNamesMatchWhateverTheCaseAndKeepTheSlicersSpelling() {
        XCTAssertEqual(LayerFeatureStyle.style(for: "Internal Bridge").title, "Internal Bridge")      // Orca 2.4.2 writes a capital B
        XCTAssertTrue(LayerFeatureStyle.style(for: "Internal Bridge").known)
        XCTAssertTrue(LayerFeatureStyle.style(for: "Outer wall").solid)
        XCTAssertFalse(LayerFeatureStyle.style(for: "Sparse infill").solid)
    }

    func testEveryKnownFeatureHasItsOwnColour() {
        let hexes = LayerFeatureStyle.order.map { LayerFeatureStyle.style(for: $0).hex }
        XCTAssertEqual(Set(hexes).count, hexes.count, "two features share a colour, so the legend cannot tell them apart")
    }

    func testTheLegendIsInOrcasOrderThenTheRestThenUnknown() {
        let rows = ["Top surface", "Zebra", nil, "Outer wall", "Sparse infill"].enumerated().map { i, n in
            ToolpathSummary.TypeRow(name: n, lengthMm: Double(100 - i), share: 0.2, moves: 1)
        }
        XCTAssertEqual(LayerFeatureStyle.legendOrder(rows).map { rows[$0].name }, ["Outer wall", "Sparse infill", "Top surface", "Zebra", nil])
    }

    func testLengthAndShareWords() {
        XCTAssertEqual(LayerFeatureStyle.lengthText(952), "952 mm")
        XCTAssertEqual(LayerFeatureStyle.lengthText(5470), "5.47 m")
        XCTAssertEqual(LayerFeatureStyle.shareText(0.191), "19.1%")
        XCTAssertEqual(LayerFeatureStyle.shareText(0.0004), "<0.1%")
        XCTAssertEqual(LayerFeatureStyle.shareText(0), "0%")
        XCTAssertEqual(LayerFeatureStyle.gramsText(36.89), "37 g")
        XCTAssertEqual(LayerFeatureStyle.gramsText(190.98), "191 g")
        XCTAssertEqual(LayerFeatureStyle.gramsText(9.4), "9.4 g")
    }

    // MARK: the readout and the rail

    func testTheReadoutIsOrcasLayerOverZAndAMissingZIsADashNeverZero() {
        XCTAssertEqual(LayerReadout.lines(layer: 286, z: 55.28).0, "286")
        XCTAssertEqual(LayerReadout.lines(layer: 286, z: 55.28).1, "55.28")
        XCTAssertEqual(LayerReadout.lines(layer: 1, z: nil).1, "\u{2014}")
        XCTAssertTrue(LayerReadout.sentence(layer: 3, of: 9, z: nil, height: nil).contains("height not in the file"))
        XCTAssertEqual(LayerReadout.sentence(layer: 3, of: 9, z: 0.65, height: 0.2), "Layer 3 of 9 \u{00B7} Z 0.65 mm \u{00B7} 0.20 mm thick")
    }

    /// REVERT: accept 0 or count+1 in `jump` and the keypad scrubs to a layer that does not exist.
    func testATypedJumpMustBeALayerThePrintHas() {
        XCTAssertEqual(LayerReadout.jump("286", count: 400), 286)
        XCTAssertEqual(LayerReadout.jump(" 1 ", count: 400), 1)
        for bad in ["0", "401", "-3", "abc", "", "2.5"] { XCTAssertNil(LayerReadout.jump(bad, count: 400), bad) }
    }

    func testTheRailMapsEveryFractionToALayerAndBack() {
        XCTAssertEqual(LayerReadout.layer(forFraction: 0, count: 235), 1)
        XCTAssertEqual(LayerReadout.layer(forFraction: 1, count: 235), 235)
        XCTAssertEqual(LayerReadout.layer(forFraction: -4, count: 235), 1)
        XCTAssertEqual(LayerReadout.layer(forFraction: 9, count: 235), 235)
        for n in [1, 2, 117, 234, 235] {
            XCTAssertEqual(LayerReadout.layer(forFraction: LayerReadout.fraction(forLayer: n, count: 235), count: 235), n)
        }
        XCTAssertEqual(LayerReadout.layer(forFraction: 0.5, count: 1), 1, "a one-layer print has one position")
    }

    /// REVERT: return 0 when the layer has no Z and the cut slices the whole print away.
    func testTheCutUsesTheChosenLayersZOrTheHighestKnownBelowIt() throws {
        var s = try summary()
        XCTAssertEqual(LayerReadout.clipZ(layer: 3, summary: s), 0.65)
        s = ToolpathSummary(source: nil, layerCount: 3, layers: [[0.2, 0.2], [nil, nil], [nil, nil]], unit: 0.01, origin: [0, 0], bed: nil, bounds: nil,
                            types: [], tools: [], filamentColours: [], complete: true, simplifiedFrom: nil, moves: nil)
        XCTAssertEqual(LayerReadout.clipZ(layer: 3, summary: s), 0.2)
        let none = ToolpathSummary(source: nil, layerCount: 1, layers: [[nil, nil]], unit: 0.01, origin: [0, 0], bed: nil, bounds: nil,
                                   types: [], tools: [], filamentColours: [], complete: true, simplifiedFrom: nil, moves: nil)
        XCTAssertNil(LayerReadout.clipZ(layer: 1, summary: none), "no Z known anywhere: no cut, not a cut at 0")
    }

    // MARK: honest words

    /// The model viewer's own words, as the brief asks.
    func testSimplifiedUsesTheModelViewersWords() throws {
        let base = try summary()
        let thinned = ToolpathSummary(source: nil, layerCount: 4, layers: base.layers, unit: 0.01, origin: [0, 0], bed: nil, bounds: nil, types: [], tools: [],
                                      filamentColours: [], complete: true, simplifiedFrom: 2_000_000, moves: 400_000)
        let s = try XCTUnwrap(LayerPreviewNote.simplified(thinned, anyLayerThinned: false))
        XCTAssertTrue(s.hasPrefix("Simplified preview: showing 400,000 of 2,000,000 moves."), s)
        XCTAssertTrue(s.hasSuffix("Full detail is kept for printing."), s)
        let model = ModelPreview3MF(coloured: false, colours: [], triangleCount: 10, parts: [], decimatedFrom: 100)
        let m = try XCTUnwrap(PreviewNote.simplified(model))
        XCTAssertEqual(String(s.prefix(28)), String(m.prefix(28)), "same opening words as the model viewer")
        XCTAssertEqual(String(s.suffix(29)), String(m.suffix(29)), "same closing words as the model viewer")
        XCTAssertNil(LayerPreviewNote.simplified(base, anyLayerThinned: false), "nothing simplified: nothing said")
        XCTAssertNotNil(LayerPreviewNote.simplified(base, anyLayerThinned: true))
    }

    // MARK: the geometry

    /// REVERT: swap the axes (z = +y) and the print is drawn mirrored front to back against the plate.
    func testABedPointLandsWhereTheViewerPutsItWithTheBackOfTheBedAwayFromTheCamera() {
        var mesh = RibbonMesh()
        mesh.add(points: [SIMD2(100, 100), SIMD2(110, 100)], z: 5, width: 0.4, thickness: nil, sides: false, hex: "#FF7D38", centre: SIMD2(250, 250))
        XCTAssertEqual(mesh.vertices.count, 4)
        XCTAssertEqual(mesh.indices.count, 6)
        let xs = mesh.vertices.map(\.x), zs = mesh.vertices.map(\.z), ys = mesh.vertices.map(\.y)
        XCTAssertEqual(xs.min()!, 100 - 250 - 0.18, accuracy: 0.01)         // half a width of end cap each side
        XCTAssertEqual(xs.max()!, 110 - 250 + 0.18, accuracy: 0.01)
        XCTAssertEqual(zs.min()!, -(100 - 250) - 0.2, accuracy: 0.01)       // y = 100 is FRONT of centre, so +z (toward the camera)
        XCTAssertEqual(zs.max()!, -(100 - 250) + 0.2, accuracy: 0.01)
        XCTAssertTrue(ys.allSatisfy { $0 == 5 }, "flat at the layer's Z")
    }

    func testSidesAddTheLowerEdgeAndOnlyWhenAskedForAndThicknessIsKnown() {
        func count(thickness: Float?, sides: Bool) -> (Int, Int) {
            var m = RibbonMesh()
            m.add(points: [SIMD2(0, 0), SIMD2(10, 0)], z: 1, width: 0.4, thickness: thickness, sides: sides, hex: "#FF7D38", centre: .zero)
            return (m.vertices.count, m.indices.count)
        }
        XCTAssertEqual(count(thickness: 0.2, sides: true).0, 8)
        XCTAssertEqual(count(thickness: 0.2, sides: true).1, 18)
        XCTAssertEqual(count(thickness: 0.2, sides: false).0, 4)
        XCTAssertEqual(count(thickness: nil, sides: true).0, 4, "no layer height in the file: no invented thickness")
    }

    func testEveryIndexPointsAtARealVertex() throws {
        let s = try summary(), w = try window()
        let decoded = w.layers.compactMap { LayerDecoder.decode($0, summary: s) }
        let (meshes, _) = LayerMeshBuilder.build(layers: decoded, summary: s, centre: SIMD2(250, 250), sides: true)
        XCTAssertFalse(meshes.isEmpty)
        for (_, m) in meshes {
            XCTAssertTrue(m.indices.allSatisfy { Int($0) < m.vertices.count })
            XCTAssertEqual(m.vertexData().count, m.vertices.count * 28)
        }
    }

    /// REVERT: draw layers with no Z at 0 (`L.z ?? 0`) and this count is 0 while the print sprouts a pancake on the plate.
    func testALayerWithNoZIsNotDrawnAndIsCounted() throws {
        let s = ToolpathSummary(source: nil, layerCount: 2, layers: [[nil, nil], [0.4, 0.2]], unit: 0.01, origin: [0, 0], bed: nil, bounds: nil,
                                types: [.init(name: "Outer wall", lengthMm: 1, share: 1, moves: 1)], tools: [], filamentColours: [], complete: true,
                                simplifiedFrom: nil, moves: nil)
        let run = LayerRun(kind: .feature(0), tool: nil, width: 0.4, points: [SIMD2(0, 0), SIMD2(5, 0)])
        let layers = [DecodedLayer(number: 1, z: nil, height: nil, runs: [run], thinned: false),
                      DecodedLayer(number: 2, z: 0.4, height: 0.2, runs: [run], thinned: false)]
        let built = LayerMeshBuilder.build(layers: layers, summary: s, centre: .zero, sides: true)
        XCTAssertEqual(built.skippedNoZ, 1)
        XCTAssertEqual(built.meshes[0]?.segmentCount, 1)
        XCTAssertEqual(LayerPreviewNote.noHeights(1), "1 layer has no height in this file, so it isn't drawn.")
    }

    func testTravelAndWipeAreNotDrawnByDefault() throws {
        let s = try summary()
        let moves = [LayerRun(kind: .travel, tool: 0, width: nil, points: [SIMD2(0, 0), SIMD2(5, 0)]),
                     LayerRun(kind: .wipe, tool: 0, width: nil, points: [SIMD2(0, 0), SIMD2(5, 0)])]
        let layer = DecodedLayer(number: 1, z: 0.25, height: 0.25, runs: moves, thinned: false)
        let built = LayerMeshBuilder.build(layers: [layer], summary: s, centre: .zero, sides: true)
        XCTAssertTrue(built.meshes.isEmpty, "a layer of only moves draws nothing, and is still a layer")
    }

    /// REVERT: key the mesh by the wrong index (all in one) and the legend's colours stop matching the picture.
    func testEachFeatureGetsItsOwnMeshInItsOwnColour() throws {
        let s = try summary(), w = try window()
        let decoded = w.layers.compactMap { LayerDecoder.decode($0, summary: s) }
        let (meshes, _) = LayerMeshBuilder.build(layers: decoded, summary: s, centre: SIMD2(250, 250), sides: true)
        for (idx, m) in meshes {
            let want = RibbonMesh.rgba(LayerFeatureStyle.style(for: s.types[idx].name).hex)
            let top = try XCTUnwrap(m.vertices.first)
            XCTAssertEqual([top.r, top.g, top.b].map { Int(($0 * 255).rounded()) }, [Int(want.0), Int(want.1), Int(want.2)], s.types[idx].name ?? "unknown")
        }
        XCTAssertGreaterThan(meshes.count, 3)
    }

    // MARK: G-code the customer already has

    /// A path is offered a preview only when it is G-code, the suffixes the hub's route accepts. REVERT: return a request for
    /// any path and a Library model grows a Layers button the hub then refuses.
    /// A print is matched to a Library file by name alone, so a file re-sliced AFTER the print has other layers. REVERT: return
    /// true unconditionally from `canStandForThePrint` and the newer-file assertion fails.
    func testAFinishedPrintOnlyOffersLayersFromAFileNoNewerThanThePrint() {
        let began = Date(timeIntervalSince1970: 1_790_000_000)
        XCTAssertTrue(LayerSource.canStandForThePrint(libraryUpdatedAt: began.addingTimeInterval(-86_400), printStartedAt: began), "older file")
        XCTAssertTrue(LayerSource.canStandForThePrint(libraryUpdatedAt: began, printStartedAt: began), "changed the moment it began, not after")
        XCTAssertFalse(LayerSource.canStandForThePrint(libraryUpdatedAt: began.addingTimeInterval(1), printStartedAt: began), "re-sliced after")
        XCTAssertFalse(LayerSource.canStandForThePrint(libraryUpdatedAt: nil, printStartedAt: began), "no date: cannot be shown to be older")
    }

    func testOnlyAGcodePathIsOfferedItsLayers() {
        XCTAssertEqual(LayerRequest(path: "library/models/x/phone_stand.gcode", name: "phone_stand.gcode")?.path, "library/models/x/phone_stand.gcode")
        XCTAssertNotNil(LayerRequest(path: "a/b.GCODE", name: "b"), "case does not matter")
        XCTAssertNotNil(LayerRequest(path: "a/b.gco", name: "b"))
        XCTAssertNotNil(LayerRequest(path: "a/b.gc", name: "b"))
        XCTAssertNil(LayerRequest(path: "a/b.3mf", name: "b"), "a model has no layers")
        XCTAssertNil(LayerRequest(path: "a/b.stl", name: "b"))
        XCTAssertNotNil(LayerRequest(path: "a/b.gcode.3mf", name: "b"), "a Bambu print file is G-code inside a 3MF: the hub reads its plate (#567)")
        XCTAssertNil(LayerRequest(path: nil, name: "bookmark"), "a bookmark has no file at all")
    }

    /// The preview asks the hub for the PATH, not a job: this is what makes it work in a fresh session.
    @MainActor
    func testAPathPreviewAsksTheHubForThePathAndNoJob() async throws {
        let hub = LayersStubHub(summary: .success(try summary()), windows: [1: .success(try window())])
        let vm = LayerPreviewModel()
        vm.start(job: nil, path: "library/models/x/phone_stand.gcode", hub: hub)
        for _ in 0..<400 where vm.isLoading || vm.load == .loading { try await Task.sleep(nanoseconds: 25_000_000) }
        XCTAssertEqual(vm.load, .ready)
        XCTAssertEqual(hub.asked.map(\.path), ["library/models/x/phone_stand.gcode", "library/models/x/phone_stand.gcode"], "summary, then a window")
        XCTAssertTrue(hub.asked.allSatisfy { $0.job == nil })
        XCTAssertEqual(vm.loadedThrough, 4)
    }

    // MARK: travel moves

    /// REVERT: drop `hasTravel` from `ToolpathSummary` and `offersTravel` is false for the hub's own reply.
    func testTheHubSaysWhetherAFileHasTravelMovesAndNoAnswerMeansNoToggle() throws {
        XCTAssertEqual(try summary().hasTravel, true, "from the hub's own reply for a real Orca slice")
        let json = ##"{"layer_count":1,"layers":[[0.2,0.2]],"unit":0.01,"origin":[0,0],"bed":null,"bounds":null,"types":[],"tools":[],"filament_colours":[],"complete":true}"##
        XCTAssertNil(try HubCoding.decode(ToolpathSummary.self, from: Data(json.utf8)).hasTravel)
    }

    @MainActor
    func testTravelIsNotRequestedUntilItIsTurnedOnThenOnlyOnceAndTurningItOffAndOnCostsNothing() async throws {
        let hub = LayersStubHub(summary: .success(try summary()), windows: [1: .success(try window())])
        let vm = await readyModel(hub)
        XCTAssertTrue(vm.offersTravel)
        XCTAssertFalse(vm.showTravel)
        XCTAssertEqual(hub.travelAsked, [false], "the first read leaves travel out, as Orca does")
        vm.setShowTravel(true)
        for _ in 0..<400 where vm.isLoading || vm.loadedThrough < 4 { try await Task.sleep(nanoseconds: 25_000_000) }
        XCTAssertTrue(vm.showTravel)
        XCTAssertEqual(hub.travelAsked, [false, true], "turning it on reads the layers again WITH travel")
        vm.setShowTravel(false)
        vm.setShowTravel(true)
        try await Task.sleep(nanoseconds: 150_000_000)
        XCTAssertEqual(hub.travelAsked, [false, true], "it is already loaded: off and on again only hides and shows")
    }

    @MainActor
    func testAFileWithNoTravelMovesIsNeverOfferedTheToggleAndTheSwitchDoesNothing() async throws {
        var s = try summary(); s.hasTravel = false
        let hub = LayersStubHub(summary: .success(s), windows: [1: .success(try window())])
        let vm = await readyModel(hub)
        XCTAssertFalse(vm.offersTravel)
        vm.setShowTravel(true)
        XCTAssertFalse(vm.showTravel)
        XCTAssertEqual(hub.travelAsked, [false])
    }

    /// REVERT: let the builder draw travel without being asked (drop `guard travel`) and the first assertion fails; draw it
    /// nowhere and the second fails.
    func testTravelAndWipeGoToTheirOwnMeshesOnlyWhenAskedFor() throws {
        let s = try summary()
        let moves = [LayerRun(kind: .travel, tool: nil, width: nil, points: [SIMD2(0, 0), SIMD2(5, 0)]),
                     LayerRun(kind: .wipe, tool: nil, width: nil, points: [SIMD2(0, 0), SIMD2(5, 0)])]
        let layer = DecodedLayer(number: 1, z: 0.25, height: 0.25, runs: moves, thinned: false)
        XCTAssertTrue(LayerMeshBuilder.build(layers: [layer], summary: s, centre: .zero, sides: true, travel: false).meshes.isEmpty)
        let on = LayerMeshBuilder.build(layers: [layer], summary: s, centre: .zero, sides: true, travel: true).meshes
        XCTAssertEqual(Set(on.keys), [LayerGroup.travel, LayerGroup.wipe])
        let top = try XCTUnwrap(on[LayerGroup.travel]?.vertices.first)
        let want = RibbonMesh.rgba(LayerGroup.travelHex)
        XCTAssertEqual([top.r, top.g, top.b].map { Int(($0 * 255).rounded()) }, [Int(want.0), Int(want.1), Int(want.2)])
        XCTAssertEqual(on[LayerGroup.travel]?.vertices.count, 4, "a flat line: no side faces")
    }

    // MARK: colour schemes

    /// REVERT: offer `.filament` unconditionally and the second assertion fails: a scheme with nothing to colour by.
    func testFilamentIsOfferedOnlyWhenTheFileNamesAColourForATool() throws {
        XCTAssertEqual(LayerColourScheme.available(try summary()), [.lineType, .filament])
        var json = ##"{"layer_count":1,"layers":[[0.2,0.2]],"unit":0.01,"origin":[0,0],"bed":null,"bounds":null,"types":[],"tools":[{"index":0,"colour":null,"length_mm":5.0},{"index":1,"colour":"red","length_mm":5.0}],"filament_colours":[],"complete":true}"##
        XCTAssertEqual(LayerColourScheme.available(try HubCoding.decode(ToolpathSummary.self, from: Data(json.utf8))), [.lineType],
                       "no colour, or a colour that is not #RRGGBB, is nothing to colour by")
        json = json.replacingOccurrences(of: ##""filament_colours":[]"##, with: ##""filament_colours":["#112233"]"##)
        XCTAssertEqual(LayerColourScheme.available(try HubCoding.decode(ToolpathSummary.self, from: Data(json.utf8))), [.lineType, .filament],
                       "the file's own filament list counts too")
    }

    /// The hub's own summary fields for Sample_globe_trinket_U1_12h46m.gcode (U1, four colours), as it sends them. The file
    /// says `; filament used [g] = 36.89, 125.51, 9.40, 19.19` and `; total filament used [g] = 190.98`.
    static let globeTools = ##"[{"index":0,"colour":"#39FF14","length_mm":11619.2,"grams":36.89,"grams_estimated":false},{"index":1,"colour":"#8BD5EE","length_mm":39529.8,"grams":125.51,"grams_estimated":false},{"index":2,"colour":"#E72F1D","length_mm":2960.2,"grams":9.4,"grams_estimated":false},{"index":3,"colour":"#F4C032","length_mm":6043.7,"grams":19.19,"grams_estimated":false}]"##

    static func globeSummary(_ base: Data) throws -> Data {
        var d = try XCTUnwrap(JSONSerialization.jsonObject(with: base) as? [String: Any])
        d["tools"] = try JSONSerialization.jsonObject(with: Data(globeTools.utf8))
        d["filament_colours"] = ["#39FF14", "#8BD5EE", "#E72F1D", "#F4C032"]
        d["grams_total"] = 190.98
        d["grams_estimated"] = false
        return try JSONSerialization.data(withJSONObject: d)
    }

    /// REVERT: drop `grams` from `Tool` or `filamentTotalText` and this fails. (These four share one density, so length and weight give
    /// the same shares: the next test pins weight.)
    func testTheGlobeLegendIsInGramsFromTheSlicersOwnFigures() throws {
        let s = try HubCoding.decode(ToolpathSummary.self, from: try Self.globeSummary(try fixture("toolpaths-summary")))
        let rows = LayerGroup.filamentRows(s)
        XCTAssertEqual(rows.map(\.grams), [36.89, 125.51, 9.40, 19.19])
        XCTAssertEqual(rows.compactMap { $0.grams.map(LayerFeatureStyle.gramsText) }, ["37 g", "126 g", "9.4 g", "19 g"])
        XCTAssertEqual(rows.map { LayerFeatureStyle.shareText($0.share) }, ["19.3%", "65.7%", "4.9%", "10.0%"], "share by weight")
        XCTAssertEqual(LayerGroup.filamentTotalText(s), "191 g of filament in all")
        var est = s; est.gramsEstimated = true
        XCTAssertEqual(LayerGroup.filamentTotalText(est), "About 191 g of filament in all", "a worked-out weight says so")
    }

    /// Shares are by WEIGHT when the hub sends grams: equal lengths of a light and a heavy filament are not half each.
    /// REVERT: share by `lengthMm` and this reads 0.5 / 0.5.
    func testSharesAreByWeightNotLength() throws {
        let json = ##"{"layer_count":1,"layers":[[0.2,0.2]],"unit":0.01,"origin":[0,0],"bed":null,"bounds":null,"types":[],"tools":[{"index":0,"colour":"#26A69A","length_mm":1000.0,"grams":10.0},{"index":1,"colour":"#E64A19","length_mm":1000.0,"grams":30.0}],"filament_colours":[],"complete":true,"grams_total":40.0}"##
        let s = try HubCoding.decode(ToolpathSummary.self, from: Data(json.utf8))
        XCTAssertEqual(LayerGroup.filamentRows(s).map(\.share), [0.25, 0.75])
    }

    /// An older hub sends no grams: no total, and shares still add up.
    func testAnOldHubWithNoGramsHasNoTotal() throws {
        let json = ##"{"layer_count":1,"layers":[[0.2,0.2]],"unit":0.01,"origin":[0,0],"bed":null,"bounds":null,"types":[],"tools":[{"index":0,"colour":"#26A69A","length_mm":300.0},{"index":1,"colour":"#E64A19","length_mm":100.0}],"filament_colours":[],"complete":true}"##
        let s = try HubCoding.decode(ToolpathSummary.self, from: Data(json.utf8))
        XCTAssertNil(LayerGroup.filamentTotalText(s))
        XCTAssertEqual(LayerGroup.filamentRows(s).map(\.grams), [nil, nil])
        XCTAssertEqual(LayerGroup.filamentRows(s).map(\.share), [0.75, 0.25])
    }

    func testTheFilamentLegendHasOneRowPerToolWithItsColourLengthAndShare() throws {
        let json = ##"{"layer_count":1,"layers":[[0.2,0.2]],"unit":0.01,"origin":[0,0],"bed":null,"bounds":null,"types":[],"tools":[{"index":1,"colour":"#E64A19","length_mm":300.0},{"index":0,"colour":"#26A69A","length_mm":100.0},{"index":null,"colour":null,"length_mm":100.0}],"filament_colours":[],"complete":true}"##
        let rows = LayerGroup.filamentRows(try HubCoding.decode(ToolpathSummary.self, from: Data(json.utf8)))
        XCTAssertEqual(rows.map(\.title), ["Filament 1", "Filament 2", "No tool named"], "by tool number, the unnamed one last")
        XCTAssertEqual(rows.map(\.hex), ["#26A69A", "#E64A19", LayerFeatureStyle.unrecognisedHex], "a tool with no colour is neutral, never guessed")
        XCTAssertEqual(rows.map(\.share), [0.2, 0.6, 0.2])
        XCTAssertEqual(rows.map(\.key), [100, 101, LayerGroup.noTool], "tool groups sit apart from the line-type indices")
    }

    /// REVERT: ignore `scheme` in the builder and both assertions fail: the walls stay line-type orange.
    func testTheFilamentSchemeColoursByToolAndKeysTheMeshesByTool() throws {
        let json = ##"{"layer_count":1,"layers":[[0.2,0.2]],"unit":0.01,"origin":[0,0],"bed":null,"bounds":null,"types":[{"name":"Outer wall","length_mm":10.0,"share":1.0,"moves":2}],"tools":[{"index":0,"colour":"#26A69A","length_mm":5.0},{"index":1,"colour":"#E64A19","length_mm":5.0}],"filament_colours":[],"complete":true}"##
        let s = try HubCoding.decode(ToolpathSummary.self, from: Data(json.utf8))
        let layer = DecodedLayer(number: 1, z: 0.2, height: 0.2, runs: [
            LayerRun(kind: .feature(0), tool: 0, width: 0.45, points: [SIMD2(0, 0), SIMD2(5, 0)]),
            LayerRun(kind: .feature(0), tool: 1, width: 0.45, points: [SIMD2(0, 1), SIMD2(5, 1)]),
            LayerRun(kind: .feature(0), tool: nil, width: 0.45, points: [SIMD2(0, 2), SIMD2(5, 2)])], thinned: false)
        func rgb(_ m: RibbonMesh?) -> [Int] { let v = m!.vertices[0]; return [v.r, v.g, v.b].map { Int(($0 * 255).rounded()) } }
        func want(_ hex: String) -> [Int] { let c = RibbonMesh.rgba(hex); return [Int(c.0), Int(c.1), Int(c.2)] }
        let byType = LayerMeshBuilder.build(layers: [layer], summary: s, centre: .zero, sides: true, scheme: .lineType).meshes
        XCTAssertEqual(Set(byType.keys), [0], "line type: one mesh for the one feature")
        XCTAssertEqual(rgb(byType[0]), want(LayerFeatureStyle.style(for: "Outer wall").hex))
        let byTool = LayerMeshBuilder.build(layers: [layer], summary: s, centre: .zero, sides: true, scheme: .filament).meshes
        XCTAssertEqual(Set(byTool.keys), [100, 101, LayerGroup.noTool])
        XCTAssertEqual(rgb(byTool[100]), want("#26A69A"))
        XCTAssertEqual(rgb(byTool[101]), want("#E64A19"))
        XCTAssertEqual(rgb(byTool[LayerGroup.noTool]), want(LayerFeatureStyle.unrecognisedHex))
    }

    /// Right after the rebuild nothing is drawn, and that must not read as "coloured by filament". REVERT: drop the `isEmpty` guard.
    @MainActor
    func testNothingDrawnYetIsNotReportedAsColouredByFilament() async throws {
        let hub = LayersStubHub(summary: .success(try summary()), windows: [1: .success(try window())], hold: 1)
        let vm = LayerPreviewModel()
        vm.start(job: "j", path: nil, hub: hub)
        for _ in 0..<200 where vm.load == .loading { try await Task.sleep(nanoseconds: 25_000_000) }
        vm.choose(.filament)
        XCTAssertEqual(vm.scheme, .filament)
        XCTAssertEqual(vm.drawnScheme, .lineType, "the first window is held back, so nothing is drawn")
        XCTAssertEqual(vm.sceneDescription, "Coloured by Line type")
        vm.stop()
    }

    /// REVERT: rebuild from the hub on every scheme change (`rebuild(travel:)` in `choose`) and the hub is asked for the
    /// layers a second time.
    @MainActor
    func testChoosingAnotherSchemeRecoloursTheWholePrintFromTheLayersOnThePhoneAndClearsTheIsolation() async throws {
        let hub = LayersStubHub(summary: .success(try summary()), windows: [1: .success(try window())])
        let vm = await readyModel(hub)
        XCTAssertEqual(vm.scheme, .lineType)
        vm.layer = 2
        vm.only = 3
        vm.choose(.filament)
        XCTAssertEqual(vm.scheme, .filament)
        XCTAssertNil(vm.only, "the groups changed meaning, so the isolation is dropped")
        for _ in 0..<400 where vm.drawnScheme != .filament { try await Task.sleep(nanoseconds: 25_000_000) }
        XCTAssertEqual(hub.travelAsked.count, 1, "the layers on the phone were re-coloured: the hub was not asked again")
        XCTAssertEqual(vm.localRebuilds, 1)
        XCTAssertEqual(vm.layer, 2, "and the chosen layer stays put")
        // The OUTCOME, not the request: what is in the scene is grouped by tool, and says so.
        let built = vm.makeScene()
        let names = Set(built.scene.rootNode.childNodes(passingTest: { n, _ in n.name?.hasPrefix("feature-") == true }).compactMap(\.name))
        XCTAssertFalse(names.isEmpty)
        XCTAssertTrue(names.allSatisfy { Int($0.dropFirst("feature-".count)).map { $0 >= LayerGroup.toolBase } == true }, "\(names)")
        XCTAssertEqual(vm.sceneDescription, "Coloured by Filament")
        XCTAssertEqual(vm.drawnScheme, .filament)
        // Only the schemes on offer can be chosen.
        var s = try summary(); s = ToolpathSummary(source: s.source, layerCount: s.layerCount, layers: s.layers, unit: s.unit, origin: s.origin,
                                                    bed: s.bed, bounds: s.bounds, types: s.types, tools: [], filamentColours: [],
                                                    complete: true, simplifiedFrom: nil, moves: nil)
        let plain = await readyModel(LayersStubHub(summary: .success(s), windows: [1: .success(try window())]))
        plain.choose(.filament)
        XCTAssertEqual(plain.scheme, .lineType)
    }

    // MARK: framing

    func testFramingCentresOnTheDeclaredBedAndDrawsThatPlate() throws {
        let f = LayerFraming.make(try summary())
        XCTAssertEqual(f.centre, SIMD2<Float>(250, 250))
        XCTAssertEqual(f.plate, PlateSpec(width: 500, depth: 500, source: .slice))
        XCTAssertEqual(f.plate?.sentence, "Bed 500 \u{00D7} 500 mm, as the slice declares it.")
        XCTAssertLessThan(f.modelRadius, 100, "the camera frames the PRINT, not the 500 mm plate it stands on")
        XCTAssertGreaterThan(f.sceneRadius, 300, "but may still pull back to see the whole plate")
        XCTAssertEqual(f.modelCentre.y, 0.85 / 2, accuracy: 0.001, "half the print's height")
    }

    func testAFileThatSaysNothingAboutItsBedDrawsNoPlate() {
        let s = ToolpathSummary(source: nil, layerCount: 1, layers: [[0.2, 0.2]], unit: 0.01, origin: [0, 0], bed: nil, bounds: [10, 10, 30, 20],
                                types: [], tools: [], filamentColours: [], complete: true, simplifiedFrom: nil, moves: nil)
        let f = LayerFraming.make(s)
        XCTAssertNil(f.plate)
        XCTAssertEqual(f.centre, SIMD2<Float>(20, 15), "centred on the print instead")
    }

    // MARK: the scene

    @MainActor
    private func readyModel(_ hub: HubAPI) async -> LayerPreviewModel {
        let vm = LayerPreviewModel()
        vm.start(job: "j", path: nil, hub: hub)
        for _ in 0..<400 where vm.isLoading || vm.load == .loading { try? await Task.sleep(nanoseconds: 25_000_000) }
        return vm
    }

    /// A PICTURE of a real file's top layer, for a human to look at. Skipped unless `PP_DEMO_TOOLPATHS_DIR` names a replay folder
    /// (`summary.json` and `window-<n>.json`, the hub's own replies); writes `<PP_SHOTS_DIR>/<PP_SHOT_NAME>-{fit,zoom,top}.png`.
    @MainActor
    func testPictureOfARealFilesTopLayer() async throws {
        let env = ProcessInfo.processInfo.environment
        guard let dir = env["PP_DEMO_TOOLPATHS_DIR"].flatMap({ $0.isEmpty ? nil : $0 }) else {
            throw XCTSkip("set PP_DEMO_TOOLPATHS_DIR to a replay folder to take the picture")
        }
        let vm = await readyModel(MockHub(ticking: false))
        XCTAssertEqual(vm.load, .ready, dir)
        let built = vm.makeScene()
        let home = try XCTUnwrap(built.home)
        let out = env["PP_SHOTS_DIR"] ?? "/tmp/ppviz/layers"
        let name = env["PP_SHOT_NAME"] ?? "real"
        try? FileManager.default.createDirectory(atPath: out, withIntermediateDirectories: true)
        built.scene.background.contents = UIColor(red: 0.96, green: 0.97, blue: 0.96, alpha: 1)
        let r = SCNRenderer(device: MTLCreateSystemDefaultDevice(), options: nil)
        r.scene = built.scene
        r.pointOfView = built.cameraNode
        func shoot(_ cam: ViewerCamera, _ suffix: String) throws {
            let p = cam.position
            built.cameraNode.position = SCNVector3(p.x, p.y, p.z)
            built.cameraNode.look(at: SCNVector3(cam.target.x, cam.target.y, cam.target.z), up: SCNVector3(0, 1, 0), localFront: SCNVector3(0, 0, -1))
            // iPhone portrait at 3x: the picture a customer sees is about 1170 x 1400 device pixels.
            let img = r.snapshot(atTime: 0, with: CGSize(width: 1170, height: 1400), antialiasingMode: .multisampling4X)
            try img.pngData()?.write(to: URL(fileURLWithPath: "\(out)/\(name)-\(suffix).png"))
        }
        try shoot(home, "fit")
        var zoom = home; zoom.distance = home.distance * 0.3
        try shoot(zoom, "zoom")
        var top = zoom; top.pitch = ViewerCamera.maxPitch; top.yaw = 0
        try shoot(top, "top")
        // Close on one spot of the plate (bed millimetres), looking straight down: `PP_ZOOM_BED_XY=209,20`, `PP_ZOOM_DIST=30`.
        if let xy = env["PP_ZOOM_BED_XY"]?.split(separator: ",").compactMap({ Float($0) }), xy.count == 2,
           let framing = vm.framing {
            var close = home
            close.target = SIMD3(xy[0] - framing.centre.x, home.target.y * 2, -(xy[1] - framing.centre.y))
            close.distance = Float(env["PP_ZOOM_DIST"] ?? "") ?? 30
            close.pitch = ViewerCamera.maxPitch; close.yaw = 0
            try shoot(close, "close")
        }
    }

    /// One wire layer cut into two parts by its runs, as the hub sends a layer too big for one reply.
    private func twoParts(_ l: ToolpathWindow.Layer) throws -> (ToolpathWindow.Layer, ToolpathWindow.Layer) {
        let data = try XCTUnwrap(Data(base64Encoded: l.points))
        let h = l.runs.count / 2
        let cut = l.runs.prefix(h).reduce(0) { $0 + $1.count } * 4
        let a = ToolpathWindow.Layer(n: l.n, runs: Array(l.runs.prefix(h)), points: data.prefix(cut).base64EncodedString(), simplified: nil,
                                     styles: l.styles, retracts: l.retracts, part: 0, parts: 2)
        let b = ToolpathWindow.Layer(n: l.n, runs: Array(l.runs.dropFirst(h)), points: data.dropFirst(cut).base64EncodedString(), simplified: nil,
                                     styles: l.styles, retracts: nil, part: 1, parts: 2)
        return (a, b)
    }

    /// A DENSE layer arrives whole, in parts (AB_name_tiles_U1's lettering was thinned to chords because the hub could not fit the layer
    /// in one reply). The parts are asked for in order, counted as loaded only when the last is in, and put back together as one layer.
    /// REVERT: drop `nextPart = w.nextPart ?? 0` in `windows` and part 1 is never asked for; return `self` from
    /// `DecodedLayer.merged` and the layer has half its runs; drop the `- 1` on `reached` and the layer counts as loaded early.
    @MainActor
    func testALayerSentInPartsIsAskedForInOrderCountedWhenWholeAndPutBackTogether() async throws {
        let s = try summary(), w = try window()
        let top = try XCTUnwrap(w.layers.last)
        let (p0, p1) = try twoParts(top)
        let hub = LayersStubHub(summary: .success(s), windows: [1: .success(ToolpathWindow(from: 1, layers: Array(w.layers.dropLast()), next: top.n))], hold: nil)
        hub.partWindows = ["\(top.n)-0": .success(ToolpathWindow(from: top.n, layers: [p0], next: top.n, nextPart: 1)),
                           "\(top.n)-1": .success(ToolpathWindow(from: top.n, layers: [p1], next: nil))]
        hub.holdPart = 1
        let vm = LayerPreviewModel()
        vm.start(job: "j", path: nil, hub: hub)
        for _ in 0..<200 where !hub.partsAsked.contains("\(top.n)-1") { try await Task.sleep(nanoseconds: 25_000_000) }
        XCTAssertEqual(hub.partsAsked, ["1-0", "\(top.n)-0", "\(top.n)-1"], "the same layer, part by part, in order")
        XCTAssertEqual(vm.loadedThrough, top.n - 1, "a layer with parts still to come is not loaded yet")
        vm.stop()

        hub.holdPart = nil
        let vm2 = await readyModel(hub)
        XCTAssertEqual(vm2.loadedThrough, top.n)
        XCTAssertFalse(vm2.isLoading)
        XCTAssertEqual(vm2.layer, top.n)
        let whole = try XCTUnwrap(vm2.layerDetail)
        XCTAssertEqual(whole.number, top.n)
        XCTAssertEqual(whole.runs.count, top.runs.count, "both parts' runs, as one layer")
        XCTAssertEqual(whole.runs.reduce(0) { $0 + $1.points.count }, top.runs.reduce(0) { $0 + $1.count })
        XCTAssertFalse(whole.thinned)
    }

    /// The whole path: summary, then windows by `next`, then geometry in the scene, cut at the chosen layer.
    @MainActor
    func testTheDemoPrintLoadsInWindowsAndTheCutFollowsTheLayer() async throws {
        let hub = MockHub(ticking: false)
        let vm = await readyModel(hub)
        XCTAssertEqual(vm.load, .ready)
        XCTAssertEqual(vm.loadedThrough, DemoToolpaths.layerCount, "three windows of 40 were walked by `next`")
        XCTAssertEqual(vm.layer, DemoToolpaths.layerCount, "opens on the top layer")
        let built = vm.makeScene()
        XCTAssertNotNil(built.plateNode)
        XCTAssertNotNil(built.home)
        let nodes = built.scene.rootNode.childNodes(passingTest: { n, _ in n.geometry != nil && n.parent?.name?.hasPrefix("feature-") == true })
        XCTAssertGreaterThanOrEqual(nodes.count, 3 * 3, "one node per feature per window")
        vm.layer = 10
        XCTAssertEqual(vm.appliedClipY, 2.001, accuracy: 0.0005, "layer 10 of 0.2 mm is cut at Z 2.0")
        vm.layer = 1
        XCTAssertEqual(vm.appliedClipY, 0.201, accuracy: 0.0005)
        XCTAssertTrue(nodes.allSatisfy { $0.geometry?.firstMaterial?.shaderModifiers?[.surface]?.contains("discard_fragment") == true },
                      "every drawn feature carries the cut")
    }

    @MainActor
    func testIsolatingAFeatureHidesTheOthersAndTappingAgainShowsAll() async throws {
        let vm = await readyModel(MockHub(ticking: false))
        let built = vm.makeScene()
        vm.only = 2
        let containers = built.scene.rootNode.childNodes(passingTest: { n, _ in n.name?.hasPrefix("feature-") == true })
        XCTAssertFalse(containers.isEmpty)
        for c in containers { XCTAssertEqual(c.isHidden, c.name != "feature-2", c.name ?? "") }
        vm.only = nil
        XCTAssertTrue(containers.allSatisfy { !$0.isHidden })
    }

    /// REVERT: remove the guard in `start` and the layer snaps back to the top (651) and every window is fetched again.
    @MainActor
    func testStartingAgainForTheSamePrintKeepsTheChosenLayerAndWhatLoaded() async throws {
        let hub = MockHub(ticking: false)
        let vm = await readyModel(hub)
        vm.layer = 37
        let loaded = vm.loadedThrough
        vm.start(job: "j", path: nil, hub: hub)          // SwiftUI re-running `.task` after an alert closes
        try await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertEqual(vm.layer, 37)
        XCTAssertEqual(vm.loadedThrough, loaded)
        vm.start(job: "other", path: nil, hub: hub)      // a DIFFERENT print does start over
        for _ in 0..<100 where vm.layer == 37 { try await Task.sleep(nanoseconds: 20_000_000) }
        XCTAssertEqual(vm.layer, DemoToolpaths.layerCount)
    }

    /// REVERT: build a fresh model per view (`LayerPreviewModel()` in the view) and a rebuilt view loses its layer.
    @MainActor
    func testARebuiltViewFindsTheSameModelForTheSamePrint() {
        let a = LayerPreviewModel.shared(job: "same", path: nil)
        XCTAssertTrue(a === LayerPreviewModel.shared(job: "same", path: nil))
        XCTAssertFalse(a === LayerPreviewModel.shared(job: "other", path: nil))
        LayerPreviewModel.forget(job: "same", path: nil)
        XCTAssertFalse(a === LayerPreviewModel.shared(job: "same", path: nil), "closing the preview drops it")
        LayerPreviewModel.forget(job: "same", path: nil); LayerPreviewModel.forget(job: "other", path: nil)
    }

    @MainActor
    func testAHubThatPredatesTheRouteSaysSoInWordsNotAnEmptyScreen() async {
        let vm = await readyModel(LayersStubHub(summary: .failure(HubError.notFound)))
        XCTAssertEqual(vm.load, .unavailable(LayerPreviewNote.oldHub))
    }

    /// REVERT: let a failed window throw away what already arrived, and `loadedThrough` falls to 0.
    @MainActor
    func testAWindowThatFailsKeepsWhatArrivedAndSaysWhereItStopped() async throws {
        let s = try summary(), w = try window()
        let first = ToolpathWindow(from: 1, layers: Array(w.layers.prefix(2)), next: 3)
        let hub = LayersStubHub(summary: .success(s), windows: [1: .success(first), 3: .failure(HubError.transport("The connection dropped."))])
        let vm = await readyModel(hub)
        XCTAssertEqual(vm.loadedThrough, 2)
        let why = try XCTUnwrap(vm.stopped)
        XCTAssertTrue(why.hasPrefix("Layers after 2 couldn't be loaded."), why)
        XCTAssertEqual(vm.layerNote, nil, "a stopped load is not 'still loading'")
        XCTAssertEqual(vm.load, .ready)
    }

    @MainActor
    func testAnUnreadableLayerIsCountedAndSaid() async throws {
        let s = try summary(), w = try window()
        let bad = ToolpathWindow.Layer(n: 2, runs: w.layers[1].runs, points: "###", simplified: nil)
        let hub = LayersStubHub(summary: .success(s), windows: [1: .success(ToolpathWindow(from: 1, layers: [w.layers[0], bad, w.layers[2]], next: nil))])
        let vm = await readyModel(hub)
        XCTAssertEqual(vm.loadedThrough, 3)
        XCTAssertTrue(vm.caveats.contains(LayerPreviewNote.unreadable(1)), vm.caveats.joined(separator: "|"))
    }

    @MainActor
    func testALayerAboveWhatHasArrivedIsSaidToBeLoading() async throws {
        let s = try summary(), w = try window()
        let hub = LayersStubHub(summary: .success(s), windows: [1: .success(ToolpathWindow(from: 1, layers: [w.layers[0]], next: 2))], hold: 2)
        let vm = LayerPreviewModel()
        vm.start(job: "j", path: nil, hub: hub)
        for _ in 0..<200 where vm.loadedThrough < 1 { try await Task.sleep(nanoseconds: 25_000_000) }
        XCTAssertEqual(vm.layer, 4)
        XCTAssertEqual(vm.layerNote, LayerPreviewNote.notLoadedYet(loaded: 1))
        vm.stop()
    }

    func testTheDemoHubSpeaksTheRealWireFormat() async throws {
        let hub = MockHub(ticking: false)
        let s = try await hub.toolpathSummary(job: "j", path: nil)
        let w = try await hub.toolpathLayers(job: "j", path: nil, from: 1, count: 60, travel: false)
        XCTAssertEqual(w.layers.count, DemoToolpaths.perWindow)
        XCTAssertEqual(w.next, DemoToolpaths.perWindow + 1)
        let d = try XCTUnwrap(LayerDecoder.decode(w.layers[0], summary: s))
        XCTAssertEqual(d.z, 0.2)
        XCTAssertTrue(d.runs.contains { if case .feature(let i) = $0.kind { return s.types[i].name == "Bottom surface" } else { return false } },
                      "the first layers of the demo vase are a solid floor")
    }
}

/// A hub that answers the layer routes in a scripted way. Everything else comes from the test defaults.
final class LayersStubHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    let summaryResult: Result<ToolpathSummary, Error>
    let windows: [Int: Result<ToolpathWindow, Error>]
    /// A window start the stub never answers (it waits), to look at the state while a window is outstanding.
    let hold: Int?
    /// How many times the summary answers 202 (the hub still reading the file) before it answers, and with what progress.
    var parsingReplies: [ToolpathParsing] = []
    init(summary: Result<ToolpathSummary, Error>, windows: [Int: Result<ToolpathWindow, Error>] = [:], hold: Int? = nil) {
        self.summaryResult = summary; self.windows = windows; self.hold = hold
    }
    func toolpathSummary(job: String?, path: String?) async throws -> ToolpathSummary {
        asked.append((job, path))
        if !parsingReplies.isEmpty { throw parsingReplies.removeFirst() }
        return try summaryResult.get()
    }
    /// Every `travel` flag a window was asked with, in order.
    var travelAsked: [Bool] = []
    /// The job and path every layer call named, summary and windows alike.
    var asked: [(job: String?, path: String?)] = []
    func toolpathLayers(job: String?, path: String?, from: Int, count: Int, travel: Bool) async throws -> ToolpathWindow {
        travelAsked.append(travel); asked.append((job, path))
        if from == hold { try await Task.sleep(nanoseconds: 60_000_000_000) }
        guard let r = windows[from] else { throw HubError.notFound }
        return try r.get()
    }
    /// A layer the hub sends in parts: the reply for (layer, part), else the ordinary window for the layer. Every ask is kept.
    var partWindows: [String: Result<ToolpathWindow, Error>] = [:]
    var partsAsked: [String] = []
    /// A part (of any layer) the stub never answers, to look at the state while it is outstanding.
    var holdPart: Int?
    func toolpathLayerPart(job: String?, path: String?, from: Int, part: Int, count: Int, travel: Bool) async throws -> ToolpathWindow {
        partsAsked.append("\(from)-\(part)")
        if part > 0, part == holdPart { try await Task.sleep(nanoseconds: 60_000_000_000) }
        if let r = partWindows["\(from)-\(part)"] { return try r.get() }
        return try await toolpathLayers(job: job, path: path, from: from, count: count, travel: travel)
    }
    func printers() async throws -> [Printer] { [] }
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


/// SLICE A3: Orca's colour schemes, the two-handled rail, the lit ribbons, the big-file progress and keeping the layers on
/// the phone. Each test names the change that makes it fail (REVERT).
final class LayerPreviewOrcaModesTests: XCTestCase {
    private func fixture(_ name: String) throws -> Data {
        let url = try XCTUnwrap(Bundle(for: LayerPreviewOrcaModesTests.self).url(forResource: name, withExtension: "json"))
        return try Data(contentsOf: url)
    }
    private func oldSummary() throws -> ToolpathSummary { try HubCoding.decode(ToolpathSummary.self, from: try fixture("toolpaths-summary")) }
    private func oldWindow() throws -> ToolpathWindow { try HubCoding.decode(ToolpathWindow.self, from: try fixture("toolpaths-window")) }

    /// The shape `toolpaths.summary` writes since #227 (hub/printerpilot_hub/slicer/toolpaths.py), cut to two layers.
    static let newSummaryJSON = ##"""
    {"version":1,"source":{"kind":"path","name":"x.gcode"},"layer_count":2,"complete":true,
     "layers":[[0.2,0.2,12.5,3],[0.4,0.2,null,0]],"unit":0.01,"origin":[0,0],"bed":[0,0,100,100],"bounds":[10,10,20,20],
     "types":[{"name":"Outer wall","length_mm":10.0,"share":0.5,"moves":2},{"name":"Sparse infill","length_mm":10.0,"share":0.5,"moves":2}],
     "tools":[{"index":0,"colour":"#26A69A","length_mm":20.0}],"filament_colours":["#26A69A"],"has_travel":true,"moves":4,
     "features":["scalars"],
     "ranges":{"speed":[20.0,200.0],"fan":[0.0,100.0],"temp":[210.0,220.0],"flow":[1.5,15.0],"width":[0.42,0.45],"height":[0.2,0.2],"layer_time":[12.5,12.5]},
     "estimated_time_s":3725.0,"time_source":"orca_scaled"}
    """##

    static let newWindowJSON = ##"""
    {"version":1,"from":1,"next":null,"layers":[{"n":1,"runs":[[0,0,0.45,2,0],[1,0,0.45,2,1],[-1,-1,null,2,2]],
     "points":"AAAAAOgDAAAAAOgD6APoAwAAAADoAwAA","styles":[[20.0,0,215.0,1.8],[200.0,100,215.0,18.0],[300.0,null,null,null]]}]}
    """##

    private func newSummary() throws -> ToolpathSummary { try HubCoding.decode(ToolpathSummary.self, from: Data(Self.newSummaryJSON.utf8)) }
    private func newWindow() throws -> ToolpathWindow { try HubCoding.decode(ToolpathWindow.self, from: Data(Self.newWindowJSON.utf8)) }

    // MARK: the wire, old and new

    /// REVERT: drop `ranges` / `features` / `estimatedTimeS` / `timeSource` from `ToolpathSummary` and these are nil.
    func testANewSummaryDecodesItsRangesTimesAndFeatures() throws {
        let s = try newSummary()
        XCTAssertTrue(s.hasScalars)
        XCTAssertEqual(s.ranges?.speed, [20, 200])
        XCTAssertEqual(s.ranges?.layerTime, [12.5, 12.5], "layer_time, a snake-case key inside ranges")
        XCTAssertEqual(s.ranges?.temp, [210, 220])
        XCTAssertEqual(s.estimatedTimeS, 3725)
        XCTAssertEqual(s.timeSource, "orca_scaled")
        XCTAssertEqual(s.z(ofLayer: 0), 0.2, "Z and height stay in place in the longer row")
        XCTAssertEqual(s.height(ofLayer: 0), 0.2)
        XCTAssertEqual(s.time(ofLayer: 0), 12.5)
        XCTAssertNil(s.time(ofLayer: 1), "a layer with no time says so")
        XCTAssertEqual(s.retractions(ofLayer: 0), 3)
    }

    /// A build-40-era hub (the real fixture) still decodes, and says it has none of it.
    func testAnOldSummaryStillDecodesAndHasNoScalars() throws {
        let s = try oldSummary()
        XCTAssertFalse(s.hasScalars)
        XCTAssertNil(s.ranges)
        XCTAssertNil(s.time(ofLayer: 0), "a two-field row has no time")
        XCTAssertNil(s.estimatedTimeS)
    }

    /// REVERT: stop reading the fifth field of a run (or the layer's `styles`) and every style is nil.
    func testANewWindowCarriesEachRunsStyleAndAnOldOneDoesNot() throws {
        let s = try newSummary(), w = try newWindow()
        XCTAssertEqual(w.layers[0].runs.map(\.style), [0, 1, 2])
        let d = try XCTUnwrap(LayerDecoder.decode(w.layers[0], summary: s))
        XCTAssertEqual(d.runs[0].style, RunStyle(speed: 20, fan: 0, temp: 215, flow: 1.8))
        XCTAssertEqual(d.runs[1].style?.speed, 200)
        XCTAssertEqual(d.runs[2].style, RunStyle(speed: 300), "travel has no fan, temperature or flow")
        let old = try oldWindow()
        XCTAssertTrue(old.layers.allSatisfy { $0.styles == nil && $0.runs.allSatisfy { $0.style == nil } })
        let od = try XCTUnwrap(LayerDecoder.decode(old.layers[0], summary: try oldSummary()))
        XCTAssertTrue(od.runs.allSatisfy { $0.style == nil })
    }

    /// The request asks for both, and a hub that predates them ignores them. REVERT: drop either field from the request.
    func testTheWindowRequestAsksForScalarsAndNotToWait() throws {
        let body = try HubCoding.makeEncoder().encode(ToolpathRequest(job: "j", path: nil, from: 1, count: 60, travel: nil, scalars: true, wait: false))
        let o = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(o["scalars"] as? Bool, true)
        XCTAssertEqual(o["wait"] as? Bool, false)
        XCTAssertNil(o["travel"], "nil fields are left out, as before")
    }

    /// The wire for a layer in parts, and the real HTTP client asking for them. REVERT: drop `parts: true` from
    /// `HTTPHubClient.toolpathLayerPart` and the hub thins the layer again (it never sends parts to a client that did not ask).
    func testPartsAreDecodedAndTheRealClientAsksForThemByNumber() async throws {
        let json = #"{"version":1,"from":10,"layers":[{"n":10,"runs":[[3,0,0.42,2]],"points":"AAAAAA==","part":0,"parts":3}],"next":10,"next_part":1}"#
        let w = try HubCoding.decode(ToolpathWindow.self, from: Data(json.utf8))
        XCTAssertEqual(w.next, 10); XCTAssertEqual(w.nextPart, 1)
        XCTAssertEqual(w.layers[0].part, 0); XCTAssertEqual(w.layers[0].parts, 3)
        let old = try HubCoding.decode(ToolpathWindow.self, from: Data(#"{"from":1,"layers":[],"next":2}"#.utf8))
        XCTAssertNil(old.nextPart, "a hub before parts never says it")

        StubURLProtocol.reset()
        StubURLProtocol.handler = { _, _ in .init(200, json) }
        let client = HTTPHubClient(baseURL: URL(string: "http://hub.test:8095")!, token: "t", session: StubURLProtocol.session())
        _ = try await client.toolpathLayerPart(job: nil, path: "/a.gcode", from: 10, part: 2, count: 60, travel: false)
        _ = try await client.toolpathLayerPart(job: nil, path: "/a.gcode", from: 11, part: 0, count: 60, travel: false)
        let first = StubURLProtocol.json(try XCTUnwrap(StubURLProtocol.seen[0].body))
        XCTAssertEqual(first["parts"] as? Bool, true)
        XCTAssertEqual(first["part"] as? Int, 2)
        XCTAssertEqual(first["from"] as? Int, 10)
        let second = StubURLProtocol.json(try XCTUnwrap(StubURLProtocol.seen[1].body))
        XCTAssertEqual(second["parts"] as? Bool, true)
        XCTAssertNil(second["part"], "part 0 is the default and is left out")
    }

    // MARK: schemes

    /// REVERT: offer every scheme unconditionally and the old hub gets seven made-up ones.
    func testSchemesAreOfferedOnlyWhenTheSummaryCarriesTheirRange() throws {
        XCTAssertEqual(LayerColourScheme.available(try oldSummary()), [.lineType, .filament], "an old hub: exactly as before")
        XCTAssertEqual(LayerColourScheme.available(try newSummary()),
                       [.lineType, .filament, .speed, .fan, .temperature, .flow, .layerHeight, .lineWidth, .layerTime])
        var s = try newSummary()
        s.ranges?.fan = nil
        s.ranges?.layerTime = nil
        XCTAssertFalse(LayerColourScheme.available(s).contains(.fan), "no range, no scheme")
        XCTAssertFalse(LayerColourScheme.available(s).contains(.layerTime))
        s.features = nil
        XCTAssertEqual(LayerColourScheme.available(s), [.lineType, .filament, .layerHeight, .lineWidth],
                       "without `scalars` no run carries a speed, fan, temperature or flow")
        s.ranges?.width = [0.5, 0.4]
        XCTAssertFalse(LayerColourScheme.available(s).contains(.lineWidth), "a range upside down is not a range")
    }

    /// REVERT: an off-by-one in `band` (e.g. `Int(t * 11)`) moves the middle, or the top value falls off the end (12).
    func testBandsSplitTheRangeIntoTwelveAndTheEndsLandInTheEndBands() {
        let r = 20.0...200.0
        XCTAssertEqual(LayerGradient.band(20, in: r), 0)
        XCTAssertEqual(LayerGradient.band(200, in: r), 11, "the top value is in the top band, not a thirteenth")
        XCTAssertEqual(LayerGradient.band(110, in: r), 6, "the middle")
        XCTAssertEqual(LayerGradient.band(34.9, in: r), 0)
        XCTAssertEqual(LayerGradient.band(35.1, in: r), 1, "each band is 15 mm/s wide")
        XCTAssertEqual(LayerGradient.band(-5, in: r), 0, "below the range clamps")
        XCTAssertEqual(LayerGradient.band(900, in: r), 11, "above it clamps")
        XCTAssertEqual(LayerGradient.band(0.2, in: 0.2...0.2), 0, "every run the same: one band")
        XCTAssertEqual(LayerGradient.hex(band: 0), LayerGradient.stops.first, "the lowest is dark blue")
        XCTAssertEqual(LayerGradient.hex(band: 11), LayerGradient.stops.last, "the highest is red")
        XCTAssertEqual(Set((0..<12).map { LayerGradient.hex(band: $0) }).count, 12, "twelve different colours")
        XCTAssertEqual(LayerGradient.label(band: 0, in: r, scheme: .speed), "20 to 35 mm/s")
        XCTAssertEqual(LayerGradient.label(band: 11, in: 0...100, scheme: .fan), "92 to 100%")
        XCTAssertEqual(LayerGradient.label(band: 0, in: 0.2...0.2, scheme: .layerHeight), "0.20 mm")
    }

    /// REVERT: key the speed scheme by feature and the slow and fast runs share one group and one colour.
    func testUnderSpeedASlowAndAFastRunGoToDifferentBandsInDifferentColours() throws {
        let s = try newSummary()
        let d = try XCTUnwrap(LayerDecoder.decode(try newWindow().layers[0], summary: s))
        let built = LayerMeshBuilder.build(layers: [d], summary: s, centre: .zero, sides: true, scheme: .speed, travel: false).meshes
        XCTAssertEqual(Set(built.keys), [LayerGradient.key(band: 0), LayerGradient.key(band: 11)])
        func rgb(_ k: Int) -> [Int] { let v = built[k]!.vertices[0]; return [v.r, v.g, v.b].map { Int(($0 * 255).rounded()) } }
        func want(_ hex: String) -> [Int] { let c = RibbonMesh.rgba(hex); return [Int(c.0), Int(c.1), Int(c.2)] }
        XCTAssertEqual(rgb(LayerGradient.key(band: 0)), want(LayerGradient.stops.first!))
        XCTAssertEqual(rgb(LayerGradient.key(band: 11)), want(LayerGradient.stops.last!))
        // A run with no speed is its own group in the neutral colour, never a guessed band.
        let bare = DecodedLayer(number: 1, z: 0.2, height: 0.2, runs: [LayerRun(kind: .feature(0), tool: 0, width: 0.45,
                                                                            points: [SIMD2(0, 0), SIMD2(5, 0)])], thinned: false)
        XCTAssertEqual(Set(LayerMeshBuilder.build(layers: [bare], summary: s, centre: .zero, sides: true, scheme: .speed).meshes.keys),
                       [LayerGradient.noValue])
        // Layer time colours a whole layer from the summary.
        let byTime = LayerMeshBuilder.build(layers: [d], summary: s, centre: .zero, sides: true, scheme: .layerTime).meshes
        XCTAssertEqual(Set(byTime.keys), [LayerGradient.key(band: 0)], "both runs of layer 1 share its 12.5 s")
    }

    // MARK: lighting

    /// REVERT: give every vertex the up normal (or none) and a wall cannot be lit as a wall.
    func testRibbonNormalsFaceUpOnTopAndOutwardOnTheSides() {
        var flat = RibbonMesh()
        flat.add(points: [SIMD2(0, 0), SIMD2(10, 0)], z: 1, width: 0.4, thickness: nil, sides: false, hex: "#FF7D38", centre: .zero)
        XCTAssertTrue(flat.vertices.allSatisfy { $0.normal == SIMD3(0, 1, 0) }, "a flat top faces straight up")
        var wall = RibbonMesh()
        wall.add(points: [SIMD2(0, 0), SIMD2(10, 0)], z: 1, width: 0.4, thickness: 0.2, sides: true, hex: "#FF7D38", centre: .zero)
        XCTAssertEqual(wall.vertices.count, 8, "the lighting adds no vertices")
        for v in wall.vertices {
            XCTAssertEqual(simd_length(v.normal), 1, accuracy: 1e-4)
            // A ribbon along +x: its +n edge is bed +y, which is scene -z. Each normal leans the way its corner sits.
            XCTAssertEqual(v.nz < 0, v.z < 0, "corner at z \(v.z) leans \(v.nz)")
        }
        XCTAssertTrue(wall.vertices.prefix(4).allSatisfy { $0.ny > 0.5 }, "the top corners face mostly up")
        XCTAssertTrue(wall.vertices.suffix(4).allSatisfy { abs($0.ny) < 0.5 }, "the bottom corners face mostly out")
        XCTAssertEqual(RibbonMesh.stride, 28, "position, normal and a four-byte colour: the same 28 bytes as the unlit vertex")
    }

    @MainActor
    func testTheMaterialsAreLitAndCarryBothCuts() async throws {
        let vm = await LayerPreviewOrcaModesTests.ready(MockHub(ticking: false))
        let built = vm.makeScene()
        let nodes = built.scene.rootNode.childNodes(passingTest: { n, _ in n.geometry != nil && n.parent?.name?.hasPrefix("feature-") == true })
        XCTAssertFalse(nodes.isEmpty)
        for n in nodes {
            XCTAssertEqual(n.geometry?.firstMaterial?.lightingModel, .lambert)
            XCTAssertEqual(n.geometry?.sources(for: .normal).count, 1, "normals reach the GPU")
            XCTAssertTrue(n.geometry?.firstMaterial?.shaderModifiers?[.surface]?.contains("clipLow") == true)
        }
    }

    // MARK: the two-handled rail

    @MainActor
    static func ready(_ hub: HubAPI) async -> LayerPreviewModel {
        let vm = LayerPreviewModel()
        vm.pollInterval = 10_000_000
        vm.start(job: "j", path: nil, hub: hub)
        for _ in 0..<400 where vm.isLoading || vm.load == .loading { try? await Task.sleep(nanoseconds: 25_000_000) }
        return vm
    }

    /// REVERT: leave `clipLow` at "no cut" whatever the bottom handle says, and the band cannot be shown.
    @MainActor
    func testTheBottomHandleCutsBelowItsLayerAndCannotPassTheTopOne() async throws {
        let vm = await Self.ready(MockHub(ticking: false))
        XCTAssertEqual(vm.lowLayer, 1)
        XCTAssertEqual(vm.appliedClipLow, Float(LayerReadout.noLowerCut), "layer 1: nothing cut from below")
        vm.layer = 20
        vm.lowLayer = 10
        XCTAssertEqual(vm.appliedClipLow, 1.801, accuracy: 0.0005, "just above layer 9's top (Z 1.8), so layer 10 is kept")
        XCTAssertEqual(vm.appliedClipY, 4.001, accuracy: 0.0005, "the top handle's cut is unchanged")
        vm.lowLayer = 50
        XCTAssertEqual(vm.lowLayer, 20, "the bottom handle stops at the top one")
        vm.layer = 5
        XCTAssertEqual(vm.lowLayer, 5, "moving the top handle below it pushes it down")
        vm.singleLayer = true
        vm.layer = 30
        XCTAssertEqual(vm.lowLayer, 30, "this layer only: the bottom handle follows")
        XCTAssertEqual(vm.appliedClipLow, 5.801, accuracy: 0.0005)
        XCTAssertEqual(vm.appliedClipY, 6.001, accuracy: 0.0005)
        vm.singleLayer = false
        vm.lowLayer = 1
        XCTAssertEqual(vm.appliedClipLow, Float(LayerReadout.noLowerCut))
    }

    /// REVERT: let any touch take the nearer handle and a tap low on the rail (which always moved the layer) moves the
    /// bottom handle instead.
    func testOnlyATouchOnTheBottomHandleTakesIt() {
        // A 400-point rail: the top handle at y 34 (the top layer), the bottom one at y 366 (layer 1).
        XCTAssertEqual(LayerRail.handle(touchY: 360, topY: 34, lowY: 366, single: false), .bottom, "on it")
        XCTAssertEqual(LayerRail.handle(touchY: 312, topY: 34, lowY: 366, single: false), .top, "low on the rail, but not on it")
        XCTAssertEqual(LayerRail.handle(touchY: 360, topY: 34, lowY: 366, single: true), .top, "locked: only the top moves")
        XCTAssertEqual(LayerRail.handle(touchY: 210, topY: 200, lowY: 200, single: false), .bottom, "together: below them takes the bottom")
        XCTAssertEqual(LayerRail.handle(touchY: 190, topY: 200, lowY: 200, single: false), .top)
    }

    // MARK: the time readout

    func testTheTimeReadoutSaysTheLayerAndThePrintAndTheCaveat() throws {
        XCTAssertEqual(LayerReadout.duration(250), "about 4 min 10 s")
        XCTAssertEqual(LayerReadout.duration(11_520), "about 3 h 12 min")
        XCTAssertEqual(LayerReadout.duration(45), "about 45 s")
        XCTAssertEqual(LayerReadout.duration(120), "about 2 min")
        let three = try HubCoding.decode(ToolpathSummary.self, from: Data(Self.newSummaryJSON.replacingOccurrences(
            of: #""layer_count":2"#, with: #""layer_count":3"#).replacingOccurrences(
            of: #"[0.4,0.2,null,0]]"#, with: #"[0.4,0.2,20.0,0],[0.6,0.2,30.0,0]]"#).utf8))
        XCTAssertTrue(LayerReadout.timeSentence(low: 2, layer: 3, summary: three)!.hasPrefix("Layers 2 to 3 take about 50 s."),
                      "a raised bottom handle: the band's total")
        XCTAssertTrue(LayerReadout.timeSentence(low: 1, layer: 3, summary: three)!.hasPrefix("This layer takes about 30 s."))
        var s = try newSummary()
        XCTAssertEqual(LayerReadout.timeSentence(low: 1, layer: 1, summary: s),
                       "This layer takes about 13 s. The whole print takes about 1 h 2 min.")
        s.timeSource = "feedrate"
        XCTAssertEqual(LayerReadout.timeSentence(low: 1, layer: 2, summary: s)?.hasPrefix("The whole print"), true,
                       "bottom handle at 1: the top layer's own time, and layer 2 has none, so only the whole print")
        XCTAssertTrue(LayerReadout.timeSentence(low: 2, layer: 2, summary: s)!.hasPrefix("The whole print"))
        XCTAssertTrue(LayerReadout.timeSentence(low: 1, layer: 1, summary: s)!.contains("usually takes longer"), "the scale caveat")
        XCTAssertNil(LayerReadout.timeSentence(low: 1, layer: 1, summary: try oldSummary()), "no times: nothing said")
    }

    // MARK: the big file (202)

    func testA202IsReadAsProgressAndNothingElseIs() {
        let p = ToolpathParsing.from(status: 202, data: Data(#"{"parsing":true,"progress":0.43,"reason":"Reading a big file.","fix":""}"#.utf8))
        XCTAssertEqual(p?.progress, 0.43)
        XCTAssertEqual(p?.reason, "Reading a big file.")
        XCTAssertNotNil(ToolpathParsing.from(status: 202, data: Data()), "a 202 with no body is still 'not ready yet'")
        XCTAssertNil(ToolpathParsing.from(status: 200, data: Data("{}".utf8)))
        XCTAssertEqual(LayerPreviewNote.reading(0.43), "Reading the file: 43%")
        XCTAssertEqual(LayerPreviewNote.reading(nil), "Reading the file")
    }

    /// REVERT: return the first error from `ToolpathPoll.run` (no loop) and the 202 surfaces as a failure.
    @MainActor
    func testThePollAsksAgainUntilTheHubIsReadyAndReportsProgress() async throws {
        var replies: [Result<Int, Error>] = [.failure(ToolpathParsing(parsing: true, progress: 0.1)),
                                             .failure(ToolpathParsing(parsing: true, progress: 0.6)),
                                             .success(7)]
        var seen: [Double?] = [], slept = 0
        let v = try await ToolpathPoll.run(interval: 1, sleep: { _ in slept += 1 }, onProgress: { seen.append($0.progress) }) {
            try replies.removeFirst().get()
        }
        XCTAssertEqual(v, 7)
        XCTAssertEqual(seen, [0.1, 0.6])
        XCTAssertEqual(slept, 2)
    }

    @MainActor
    func testThePollGivesUpOnlyWhenProgressStopsMovingAndARealErrorPassesStraightThrough() async {
        var polls = 0
        do {
            _ = try await ToolpathPoll.run(interval: 1, stallLimit: 3, sleep: { _ in }, onProgress: { _ in }) { () -> Int in
                polls += 1; throw ToolpathParsing(parsing: true, progress: 0.5)
            }
            XCTFail("a hub stuck at 50% must end")
        } catch let e as ToolpathPoll.Stalled {
            XCTAssertEqual(e.progress, 0.5)
            XCTAssertEqual(polls, 4, "the first answer, then three that did not move")
        } catch { XCTFail("\(error)") }
        do {
            _ = try await ToolpathPoll.run(interval: 1, sleep: { _ in }, onProgress: { _ in }) { () -> Int in throw HubError.notFound }
            XCTFail("a real error ends it")
        } catch HubError.notFound {
        } catch { XCTFail("\(error)") }
    }

    /// The whole path with a fake hub: two 202s, then the summary. REVERT: drop the poll from `run(hub:)` and it is unavailable.
    @MainActor
    func testThePreviewShowsReadingProgressThenOpens() async throws {
        let hub = LayersStubHub(summary: .success(try oldSummary()), windows: [1: .success(try oldWindow())])
        hub.parsingReplies = [ToolpathParsing(parsing: true, progress: 0.2), ToolpathParsing(parsing: true, progress: 0.43)]
        let vm = LayerPreviewModel()
        vm.pollInterval = 150_000_000
        vm.start(job: "j", path: nil, hub: hub)
        var saw: [Double] = []
        for _ in 0..<200 where vm.load == .loading {
            if let p = vm.parsing?.progress, saw.last != p { saw.append(p) }
            try await Task.sleep(nanoseconds: 10_000_000)
        }
        XCTAssertEqual(vm.load, .ready)
        XCTAssertEqual(saw, [0.2, 0.43], "each answer's progress was on show")
        XCTAssertNil(vm.parsing, "and is gone once the file is read")
        XCTAssertEqual(hub.asked.count, 4, "three asks for the summary, one window")
    }

    // MARK: keeping the layers on the phone

    /// REVERT: never drop the layers (ignore `cachePointBudget`) and the huge print is never read again: it is held whole.
    @MainActor
    func testAPrintPastTheBudgetIsReadFromTheHubAgainInsteadOfHeld() async throws {
        let hub = LayersStubHub(summary: .success(try oldSummary()), windows: [1: .success(try oldWindow())])
        let vm = LayerPreviewModel()
        vm.cachePointBudget = 10
        vm.start(job: "j", path: nil, hub: hub)
        for _ in 0..<400 where vm.isLoading || vm.load == .loading { try await Task.sleep(nanoseconds: 25_000_000) }
        XCTAssertTrue(vm.cacheDropped)
        vm.choose(.filament)
        for _ in 0..<400 where hub.travelAsked.count < 2 { try await Task.sleep(nanoseconds: 25_000_000) }
        XCTAssertEqual(hub.travelAsked.count, 2, "too big to keep, so read again")
        XCTAssertEqual(vm.localRebuilds, 0)
    }

    @MainActor
    func testTheDemoOffersEveryNumberSchemeAndSpeedDrawsBands() async throws {
        let vm = await Self.ready(MockHub(ticking: false))
        XCTAssertEqual(vm.availableSchemes.count, 9)
        _ = vm.makeScene()
        // The legend's steps are read from the scene, so SwiftUI must be told when it changes. REVERT: drop the
        // `sceneRevision` bumps and the screen keeps saying "Line type" after a local rebuild (seen in the UI test).
        var revisions: [Int] = []
        let watch = vm.$sceneRevision.sink { revisions.append($0) }
        vm.choose(.speed)
        for _ in 0..<400 where vm.drawnScheme != .speed { try await Task.sleep(nanoseconds: 25_000_000) }
        try await Task.sleep(nanoseconds: 100_000_000)
        watch.cancel()
        XCTAssertGreaterThan(revisions.count, 2, "cleared, then each rebuilt group announced: \(revisions)")
        XCTAssertEqual(vm.drawnScheme, .speed)
        XCTAssertEqual(vm.sceneDescription, "Coloured by Speed")
        XCTAssertGreaterThan(vm.drawnBands.count, 2, "walls, infill and the first layer are different speeds")
        XCTAssertEqual(vm.drawnBands, vm.drawnBands.sorted(by: >), "highest first, as Orca lists them")
        vm.only = LayerGradient.key(band: vm.drawnBands[0])
        XCTAssertFalse(vm.drawsTravel)
        XCTAssertNotNil(vm.timeSentence)
    }
}

/// THE PICTURE ITSELF: a real `SCNView` in a real window, rendered, and its pixels read. Two runs side by side, one at
/// 20 mm/s and one at 200 mm/s, under the speed scheme: the slow one must come out blue and the fast one red. Weaker than a
/// phone (the simulator renders with Metal on the Mac's GPU) and the same thing a photograph shows.
@MainActor
final class LayerPreviewPixelTests: XCTestCase {
    /// Two wide ribbons on one layer: x 30..70 at bed y 40 (slow) and at bed y 60 (fast), seen from straight above.
    private func window() -> ToolpathWindow {
        var bytes = Data()
        for p in [(30.0, 40.0), (70.0, 40.0), (30.0, 60.0), (70.0, 60.0)] {
            for v in [UInt16(p.0 / 0.01), UInt16(p.1 / 0.01)] { var le = v.littleEndian; withUnsafeBytes(of: &le) { bytes.append(contentsOf: $0) } }
        }
        let layer = ToolpathWindow.Layer(n: 1, runs: [.init(type: 1, tool: 0, width: 8, count: 2, style: 0),
                                                      .init(type: 1, tool: 0, width: 8, count: 2, style: 1)],
                                         points: bytes.base64EncodedString(), simplified: nil,
                                         styles: [[20, 0, 215, 1.8], [200, 100, 215, 18]])
        return ToolpathWindow(from: 1, layers: [layer], next: nil)
    }

    private func pixel(_ cg: CGImage, _ x: Int, _ y: Int) -> (r: Int, g: Int, b: Int) {
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        let i = (y * w + x) * 4
        return (Int(data[i]), Int(data[i + 1]), Int(data[i + 2]))
    }

    /// REVERT: colour the speed scheme by feature (both runs are the same "Sparse infill") and the two pixels are the same.
    func testUnderSpeedASlowRunIsDrawnBlueAndAFastRunRed() async throws {
        // No plate under the ribbons, so nothing else is in the picture, and the print's middle (bed 50, 50) is the origin.
        let json = LayerPreviewOrcaModesTests.newSummaryJSON.replacingOccurrences(of: #""bed":[0,0,100,100],"bounds":[10,10,20,20]"#,
                                                                                 with: #""bed":null,"bounds":[30,40,70,60]"#)
        let s = try HubCoding.decode(ToolpathSummary.self, from: Data(json.utf8))
        XCTAssertNil(s.bed)
        let hub = LayersStubHub(summary: .success(s), windows: [1: .success(window())])
        let vm = await LayerPreviewOrcaModesTests.ready(hub)
        vm.layer = 1
        let built = vm.makeScene()
        vm.choose(.speed)
        for _ in 0..<400 where vm.drawnScheme != .speed { try await Task.sleep(nanoseconds: 25_000_000) }
        XCTAssertEqual(vm.drawnBands, [11, 0])
        // Straight down onto the plate, orthographic, framing the 40 x 40 mm patch.
        let cam = SCNNode(); cam.camera = SCNCamera()
        cam.camera?.usesOrthographicProjection = true
        cam.camera?.orthographicScale = 25
        cam.camera?.zNear = 1
        cam.camera?.zFar = 500
        cam.position = SCNVector3(0, 50, 0)             // the print's middle is the scene origin (bed 50, 50)
        cam.eulerAngles = SCNVector3(-Float.pi / 2, 0, 0)
        built.scene.rootNode.addChildNode(cam)
        // The lights the preview put on ITS camera light this scene too (they are in it); this camera carries none of its own.

        let size = CGSize(width: 300, height: 300)
        let view = SCNView(frame: CGRect(origin: .zero, size: size))
        view.scene = built.scene
        view.pointOfView = cam
        view.backgroundColor = .white
        view.autoenablesDefaultLighting = false
        let host = UIViewController(); host.view = view
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = CGRect(origin: .zero, size: size)
        window.rootViewController = host
        window.makeKeyAndVisible()
        RunLoop.current.run(until: Date().addingTimeInterval(0.5))
        let image = view.snapshot()
        window.isHidden = true
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/layers-speed-pixels.png"))
        }
        let cg = try XCTUnwrap(image.cgImage)
        // Bed y 40 is scene z +10 (toward the bottom of a top-down picture), bed y 60 is z -10 (the top).
        let sx = Double(cg.width) / 300, sy = Double(cg.height) / 300
        let slow = pixel(cg, Int(150 * sx), Int(210 * sy)), fast = pixel(cg, Int(150 * sx), Int(90 * sy))
        let paper = pixel(cg, Int(10 * sx), Int(10 * sy))
        XCTAssertGreaterThan(paper.r + paper.g + paper.b, 700, "the corner is the white background: \(paper)")
        XCTAssertGreaterThan(slow.b, slow.r + 30, "the 20 mm/s run is blue: \(slow)")
        XCTAssertGreaterThan(fast.r, fast.b + 30, "the 200 mm/s run is red: \(fast)")
        // And the colour is the legend's, not a pale tint of it: the scale's dark blue (11, 44, 122) stays dark.
        XCTAssertLessThan(slow.r + slow.g, 110, "the slow run is DARK blue, as the legend says: \(slow)")
    }
}

/// The filament legend as the user SEES it, for the U1 globe trinket: hosted in a real window at phone width, the grams read off the
/// screen. Set PP_SHOTS_DIR (TEST_RUNNER_PP_SHOTS_DIR to xcodebuild) to keep the picture.
@MainActor
final class FilamentLegendRenderTests: XCTestCase {
    private let size = CGSize(width: 390, height: 1500)

    private func fixture(_ name: String) throws -> Data {
        let url = try XCTUnwrap(Bundle(for: FilamentLegendRenderTests.self).url(forResource: name, withExtension: "json"))
        return try Data(contentsOf: url)
    }

    /// The words on the rendered picture, read by Vision, as a customer's eye would: what is DRAWN, not what a tree claims.
    private func words(_ image: UIImage) throws -> [String] {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: try XCTUnwrap(image.cgImage)).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    }

    /// REVERT: show `lengthText(row.lengthMm)` in the filament rows again and "37 g" is gone from the screen.
    func testTheGlobeLegendShowsGramsAndTheTotalOnScreen() async throws {
        let s = try HubCoding.decode(ToolpathSummary.self, from: try LayerPreviewTests.globeSummary(try fixture("toolpaths-summary")))
        let window = try HubCoding.decode(ToolpathWindow.self, from: try fixture("toolpaths-window"))
        let hub = LayersStubHub(summary: .success(s), windows: [1: .success(window)])
        let job = "globe-\(UUID().uuidString)"
        let vm = LayerPreviewModel.shared(job: job, path: nil)
        vm.start(job: job, path: nil, hub: hub)
        for _ in 0..<400 where vm.isLoading || vm.load == .loading { try await Task.sleep(nanoseconds: 25_000_000) }
        XCTAssertEqual(vm.load, .ready)
        vm.choose(.filament)
        XCTAssertEqual(vm.scheme, .filament)

        let app = AppModel(hub: hub)
        var probed: [String: CGRect] = [:]
        let host = UIHostingController(rootView: LayerPreviewSheet(job: job, path: nil, name: "Sample_globe_trinket_U1_12h46m.gcode")
            .environmentObject(app)
            .environment(\.uiProbe, { id, rect in probed[id] = rect }))
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let win = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        win.frame = CGRect(origin: .zero, size: size)
        win.rootViewController = host
        win.makeKeyAndVisible()
        defer { win.isHidden = true; LayerPreviewModel.forget(job: job, path: nil) }
        for _ in 0..<20 {
            try await Task.sleep(nanoseconds: 100_000_000)
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        }
        host.view.setNeedsLayout(); host.view.layoutIfNeeded()
        let image = UIGraphicsImageRenderer(size: size).image { _ in win.drawHierarchy(in: win.bounds, afterScreenUpdates: true) }
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/filament-legend-globe.png"))
        }
        let total = try XCTUnwrap(probed["layerLegendTotal"], "the total line was never laid out")
        XCTAssertTrue(win.bounds.contains(total), "the total is on screen, not scrolled away: \(total)")
        let text = try words(image).joined(separator: " | ")
        for want in ["37 g", "126 g", "9.4 g", "19 g", "191 g of filament in all"] {
            // Spaces aside: the text reader sometimes reads "37 g" as "37g". The exact words are pinned by
            // `testTheGlobeLegendIsInGramsFromTheSlicersOwnFigures`.
            XCTAssertTrue(text.replacingOccurrences(of: " ", with: "").contains(want.replacingOccurrences(of: " ", with: "")),
                          "\(want) is not on the screen: \(text)")
        }
        XCTAssertFalse(text.contains("336") || text.contains("1235"), "the old nozzle-path metres are gone: \(text)")
    }
}
