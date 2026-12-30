import XCTest
import SceneKit
import simd
@testable import PrinterPilot

/// A4 + A5 on the phone: the live layer view of a running print (Mainsail's G-code viewer), Orca's in-layer move scrubber
/// and the retraction markers. Each test names the change that makes it fail (REVERT).
final class LayerLiveTests: XCTestCase {
    /// The two-layer summary the Orca-modes tests use, plus what a hub adds: the file's size and where each layer
    /// starts.
    static let summaryJSON = LayerPreviewOrcaModesTests.newSummaryJSON.replacingOccurrences(
        of: #""features":["scalars"],"#, with: #""features":["scalars"],"file_bytes":1000,"layer_offsets":[100,500],"#)

    /// Layer 1 as the hub sends it with `scalars`: each run's sixth field is its byte offset from the layer's start, and
    /// `retracts` carries one retraction at (5, 5) mm.
    static let windowJSON = ##"""
    {"version":1,"from":1,"next":null,"layers":[{"n":1,"runs":[[0,0,0.45,2,0,10],[1,0,0.45,2,1,200],[1,0,0.45,2,1,350]],
     "points":"AAAAAOgDAAAAAOgD6APoAwAAAADoAwAA","styles":[[20.0,0,215.0,1.8],[200.0,100,215.0,18.0]],
     "retracts":"9AH0AQ=="}]}
    """##

    func summary() throws -> ToolpathSummary { try HubCoding.decode(ToolpathSummary.self, from: Data(Self.summaryJSON.utf8)) }
    func window() throws -> ToolpathWindow { try HubCoding.decode(ToolpathWindow.self, from: Data(Self.windowJSON.utf8)) }
    func layer1() throws -> DecodedLayer { try XCTUnwrap(LayerDecoder.decode(try window().layers[0], summary: try summary())) }

    static func printer(state: PrinterState = .printing, file: String = "x.gcode", position: Int? = 375, size: Int? = 1000,
                        layer: Int? = 1) -> Printer {
        var p = Printer(id: "p1", name: "P1", family: .moonraker, brand: "Sovol", model: "SV08", shape: .corexy_enclosed,
                        tier: .full, online: true, state: state,
                        job: state.isActiveJob ? Printer.Job(file: file, progress: 0.3, layer: layer, totalLayers: 2) : nil,
                        capabilities: ["files"])
        p.filePosition = position; p.fileSize = size
        return p
    }

    // MARK: the wire

    /// REVERT: stop reading the sixth field of a run, or `file_bytes` / `layer_offsets`, and these are nil.
    func testTheHubsNewFieldsDecode() throws {
        let s = try summary()
        XCTAssertEqual(s.fileBytes, 1000)
        XCTAssertEqual(s.layerOffsets ?? [], [100, 500])
        let runs = try window().layers[0].runs
        XCTAssertEqual(runs.map(\.offset), [10, 200, 350])
        XCTAssertEqual(runs.map(\.style), [0, 1, 1], "the fifth field is still the style")
        let d = try layer1()
        XCTAssertEqual(d.runs.map(\.offset), [10, 200, 350])
        XCTAssertEqual(d.retracts.count, 1)
        XCTAssertEqual(d.retracts[0].x, 5, accuracy: 0.01)
        XCTAssertEqual(d.retracts[0].y, 5, accuracy: 0.01)
    }

    /// An older run (four or five fields) still decodes, with no offset.
    func testARunWithoutTheSixthFieldStillDecodes() throws {
        let w = try HubCoding.decode(ToolpathWindow.self, from: Data(LayerPreviewOrcaModesTests.newWindowJSON.utf8))
        XCTAssertEqual(w.layers[0].runs.map(\.offset), [nil, nil, nil])
        XCTAssertNil(w.layers[0].retracts)
    }

    /// REVERT: drop `filePosition`/`fileSize` from `Printer.init(from:)` and the live view never knows where the printer is.
    func testThePrinterReportsWhereItHasReadTo() throws {
        let json = Fixtures.printerJSON.replacingOccurrences(of: #""capabilities""#, with: #""file_position":19588584,"file_size":168335045,"capabilities""#)
        XCTAssertNotEqual(json, Fixtures.printerJSON, "the fixture must carry the keys for this test to mean anything")
        let p = try HubCoding.decode(Printer.self, from: Data(json.utf8))
        XCTAssertEqual(p.filePosition, 19_588_584)
        XCTAssertEqual(p.fileSize, 168_335_045)
    }

    // MARK: which layer, and where in it

    /// REVERT: `<=` to `<` in the binary search and a position exactly on a layer's first byte lands in the layer below.
    func testTheLayerForAByteIsTheLastOneStartingAtOrBeforeIt() {
        let o = [100, 500, 900]
        XCTAssertEqual(LiveLayers.layer(forByte: 50, offsets: o), 0, "before the first layer")
        XCTAssertEqual(LiveLayers.layer(forByte: 100, offsets: o), 1)
        XCTAssertEqual(LiveLayers.layer(forByte: 499, offsets: o), 1)
        XCTAssertEqual(LiveLayers.layer(forByte: 500, offsets: o), 2)
        XCTAssertEqual(LiveLayers.layer(forByte: 5_000, offsets: o), 3)
    }

    /// REVERT: drop the byte-for-byte size check and a different file on the printer gets a nozzle in the wrong place.
    func testOnlyTheSameFileByteForByteGivesAnExactPosition() throws {
        let s = try summary()
        let exact = try XCTUnwrap(LiveLayers.position(filePosition: 375, fileSize: 1000, printerLayer: 2, summary: s))
        XCTAssertEqual(exact.layer, 1, "from the bytes, not the printer's count")
        XCTAssertEqual(exact.offsetInLayer, 275)
        XCTAssertEqual(exact.layerBytes, 400)
        let other = try XCTUnwrap(LiveLayers.position(filePosition: 375, fileSize: 999, printerLayer: 2, summary: s))
        XCTAssertEqual(other.layer, 2, "the printer's own layer number")
        XCTAssertFalse(other.exact)
        let past = try XCTUnwrap(LiveLayers.position(filePosition: nil, fileSize: nil, printerLayer: 900, summary: s))
        XCTAssertEqual(past.layer, 2, "clamped to the file's layers")
        XCTAssertNil(LiveLayers.position(filePosition: nil, fileSize: nil, printerLayer: nil, summary: s))
        let start = try XCTUnwrap(LiveLayers.position(filePosition: 40, fileSize: 1000, printerLayer: nil, summary: s))
        XCTAssertTrue(start.beforeFirstLayer)
        XCTAssertEqual(start.layer, 1)
    }

    /// The last layer runs to the end of the file.
    func testTheLastLayersSizeRunsToTheEndOfTheFile() throws {
        let p = try XCTUnwrap(LiveLayers.position(filePosition: 600, fileSize: 1000, printerLayer: nil, summary: try summary()))
        XCTAssertEqual(p.layer, 2); XCTAssertEqual(p.offsetInLayer, 100); XCTAssertEqual(p.layerBytes, 500)
    }

    /// 275 bytes in: the second run started at 200 and the third starts at 350, so it is half way through the second run,
    /// which is the layer's second move: 1.5 moves. REVERT: take the FIRST run starting before the offset and this is 0.x.
    func testTheByteOffsetPicksTheRunPrintingNowAndHowFarAlongIt() throws {
        let d = try layer1()
        XCTAssertEqual(try XCTUnwrap(LiveLayers.progress(in: d, offsetInLayer: 275, layerBytes: 400)), 1.5, accuracy: 1e-9)
        XCTAssertEqual(try XCTUnwrap(LiveLayers.progress(in: d, offsetInLayer: 5, layerBytes: 400)), 0, "before the first run")
        XCTAssertEqual(try XCTUnwrap(LiveLayers.progress(in: d, offsetInLayer: 375, layerBytes: 400)), 2.5, accuracy: 1e-9, "the last run ends at the layer's end")
        let old = DecodedLayer(number: 1, z: 0.2, height: 0.2, runs: d.runs.map { var r = $0; r.offset = nil; return r }, thinned: false)
        XCTAssertNil(LiveLayers.progress(in: old, offsetInLayer: 275, layerBytes: 400), "no offsets, no claim")
    }

    // MARK: Orca's in-layer scrubber

    /// REVERT: count points instead of segments and the scrubber runs past the layer's end.
    func testTheScrubberWalksTheMovesAndCutsTheLayerWhereTheNozzleIs() throws {
        let d = try layer1()
        XCTAssertEqual(LayerMoves.count(d), 3)
        let p = try XCTUnwrap(LayerMoves.point(d, at: 1.5))
        XCTAssertEqual(p.x, 5, accuracy: 0.01); XCTAssertEqual(p.y, 10, accuracy: 0.01)
        let cut = LayerMoves.truncated(d, at: 1.5)
        XCTAssertEqual(cut.runs.count, 2)
        XCTAssertEqual(cut.runs[1].points.count, 2)
        XCTAssertEqual(cut.runs[1].points[1].x, 5, accuracy: 0.01, "the current run ends at the nozzle")
        XCTAssertEqual(LayerMoves.truncated(d, at: 0).runs.count, 0, "nothing printed yet")
        XCTAssertEqual(LayerMoves.truncated(d, at: 3).runs.count, 3, "the whole layer")
        XCTAssertEqual(LayerMoves.sentence(d, at: 1.5, summary: try summary()), "Move 2 of 3 \u{00B7} Sparse infill \u{00B7} 200 mm/s")
    }

    /// The print's own screen follows only the print running now.
    func testJobsFollowOnlyThePrintRunningNow() {
        let p = Self.printer(file: "x.gcode")
        var run = PrintRun(printId: "r", file: "x.gcode", startedAt: Date(), endedAt: nil, durationS: 0, state: "in_progress",
                           frames: 0, hasVideo: false, flags: [], segments: [])
        XCTAssertEqual(JobDetailLive.follows(run: run, printer: p), LayerRequest.Live(printerId: "p1", file: "x.gcode"))
        run.endedAt = Date(); run.state = "complete"
        XCTAssertNil(JobDetailLive.follows(run: run, printer: p), "a finished print is not followed")
        run.endedAt = nil; run.state = "in_progress"; run.file = "other.gcode"
        XCTAssertNil(JobDetailLive.follows(run: run, printer: p), "another file")
    }

    // MARK: the model

    @MainActor
    func ready() async throws -> LayerPreviewModel {
        let hub = LayersStubHub(summary: .success(try summary()), windows: [1: .success(try window())])
        let vm = await LayerPreviewOrcaModesTests.ready(hub)
        XCTAssertEqual(vm.load, .ready)
        vm.startLive(printerId: "p1", file: "x.gcode", hub: nil)
        return vm
    }

    /// The real loop: `startLive` asks the hub for the printer and applies what it says, without a test calling `applyLive`.
    /// REVERT: drop the `applyLive` call from the loop and the view never learns where the printer is.
    @MainActor
    func testTheLiveLoopAsksThePrinterAndFollowsIt() async throws {
        let hub = LivePrinterHub(summary: try summary(), window: try window(), printer: Self.printer())
        let vm = await LayerPreviewOrcaModesTests.ready(hub)
        vm.livePollInterval = 20_000_000
        vm.startLive(printerId: "p1", file: "x.gcode", hub: hub)
        for _ in 0..<200 where vm.livePosition == nil { try await Task.sleep(nanoseconds: 10_000_000) }
        XCTAssertEqual(vm.livePosition?.layer, 1)
        XCTAssertGreaterThan(hub.printerAsks, 0)
        vm.stop()
    }

    /// Swiping the sheet down must stop the polling (review of #275): the model outlives the sheet in its cache, so only
    /// an explicit pause stops the GET every few seconds. REVERT: make `pauseLive` do nothing and the asks keep coming.
    @MainActor
    func testClosingTheSheetStopsAskingThePrinterAndReopeningResumes() async throws {
        let hub = LivePrinterHub(summary: try summary(), window: try window(), printer: Self.printer())
        let vm = await LayerPreviewOrcaModesTests.ready(hub)
        vm.livePollInterval = 20_000_000
        vm.startLive(printerId: "p1", file: "x.gcode", hub: hub)
        for _ in 0..<200 where hub.printerAsks == 0 { try await Task.sleep(nanoseconds: 10_000_000) }
        vm.pauseLive()
        XCTAssertFalse(vm.isFollowingLive)
        try await Task.sleep(nanoseconds: 60_000_000)
        let asked = hub.printerAsks
        try await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertEqual(hub.printerAsks, asked, "no more asks once the sheet is gone")
        vm.startLive(printerId: "p1", file: "x.gcode", hub: hub)
        XCTAssertTrue(vm.isFollowingLive, "opening it again follows the print again")
        vm.stop()
    }

    /// REVERT: leave the layer where it opened (the top) or skip the ghost, and the view is not at the layer printing now.
    @MainActor
    func testLiveOpensAtThePrintingLayerWithTheNozzleWhereThePrinterIs() async throws {
        let vm = try await ready()
        _ = vm.makeScene()
        XCTAssertEqual(vm.layer, 2, "an ordinary preview opens on the top layer")
        vm.applyLive(Self.printer())
        XCTAssertEqual(vm.layer, 1)
        XCTAssertEqual(try XCTUnwrap(vm.move), 1.5, accuracy: 1e-9)
        XCTAssertTrue(vm.drawsToolhead)
        XCTAssertGreaterThan(vm.overlayGroups, 0, "the printed part of the layer is drawn solid")
        XCTAssertEqual(vm.appliedClipY, Float(LayerPreviewModel.noCut), "the rest of the print is shown, faintly")
        XCTAssertEqual(vm.appliedGhostY, Float(LayerReadout.noLowerCut), "layer 1 is printing, so all of it but the overlay is faint")
        XCTAssertNil(vm.liveNote)
        XCTAssertEqual(LiveLayers.sentence(try XCTUnwrap(vm.livePosition), of: vm.layerCount, progress: vm.liveProgress, moves: vm.moveCount),
                       "Printing layer 1 of 2, about 50% through it.")
        vm.showUnprinted = false
        XCTAssertLessThan(vm.appliedClipY, 1, "cut at the printing layer")
    }

    /// REVERT: drop the size check in `applyLive`'s path and a different file draws a nozzle that is not there.
    @MainActor
    func testADifferentFileOnThePrinterShowsItsLayerAndSaysWhyThereIsNoNozzle() async throws {
        let vm = try await ready()
        _ = vm.makeScene()
        vm.applyLive(Self.printer(size: 999, layer: 2))
        XCTAssertEqual(vm.layer, 2)
        XCTAssertNil(vm.move)
        XCTAssertFalse(vm.drawsToolhead)
        XCTAssertEqual(vm.liveNote, LiveLayers.notSameFile)
        XCTAssertEqual(vm.appliedGhostY, Float(0.4 + 0.001), accuracy: 1e-5, "printed layers up to the printer's own count are solid")
    }

    @MainActor
    func testAPrinterThatIsNotPrintingThisFileIsSaid() async throws {
        let vm = try await ready()
        vm.applyLive(Self.printer(file: "something-else.gcode"))
        XCTAssertNil(vm.livePosition)
        XCTAssertEqual(vm.liveNote, LiveLayers.notPrinting)
        XCTAssertEqual(vm.appliedGhostY, Float(LayerPreviewModel.noCut))
        vm.applyLive(Self.printer(state: .idle))
        XCTAssertEqual(vm.liveNote, LiveLayers.notPrinting)
    }

    /// REVERT: drop `userMoved()` from the rail and the next look at the printer snaps the layer back while he scrubs.
    @MainActor
    func testMovingASliderStopsFollowingUntilAskedAgain() async throws {
        let vm = try await ready()
        vm.applyLive(Self.printer())
        vm.userMoved(); vm.layer = 2
        vm.applyLive(Self.printer())
        XCTAssertEqual(vm.layer, 2, "he is looking at layer 2")
        XCTAssertFalse(vm.following)
        vm.following = true
        XCTAssertEqual(vm.layer, 1, "Follow the print goes back to the printing layer")
    }

    /// The scrubber on an ordinary preview: the chosen layer is cut away and drawn again up to the move.
    @MainActor
    func testScrubbingALayerCutsItAndDrawsTheNozzle() async throws {
        let hub = LayersStubHub(summary: .success(try summary()), windows: [1: .success(try window())])
        let vm = await LayerPreviewOrcaModesTests.ready(hub)
        _ = vm.makeScene()
        vm.layer = 1
        for _ in 0..<200 where vm.layerDetail == nil { try await Task.sleep(nanoseconds: 10_000_000) }
        XCTAssertEqual(vm.moveCount, 3)
        XCTAssertFalse(vm.drawsToolhead, "the whole layer, no nozzle")
        vm.move = 1
        XCTAssertTrue(vm.drawsToolhead)
        XCTAssertEqual(vm.appliedClipY, Float(LayerReadout.noLowerCut), "layer 1's own mesh is cut away; the overlay draws it")
        XCTAssertEqual(vm.moveSentence, "Move 1 of 3 \u{00B7} Outer wall \u{00B7} 20 mm/s")
        vm.layer = 2
        XCTAssertNil(vm.move, "a new layer starts whole")
    }

    /// REVERT: make the retraction group follow the travel toggle and "Show retractions" does nothing.
    @MainActor
    func testRetractionMarkersAreOfferedAndShownOnlyWhenAsked() async throws {
        let vm = try await ready()
        _ = vm.makeScene()
        XCTAssertTrue(vm.hasRetracts)
        XCTAssertFalse(vm.sceneDescription.contains("retractions marked"))
        vm.showRetracts = true
        XCTAssertTrue(vm.sceneDescription.contains("retractions marked"))
        let m = LayerMeshBuilder.build(layers: [try layer1()], summary: try summary(), centre: .zero, sides: false).meshes
        XCTAssertNotNil(m[LayerGroup.retract])
    }

    /// The entry points: a file on the printer opens the hub's copy, following the print only when it is the one printing.
    func testAPrinterFileOpensTheKeptCopyAndFollowsOnlyWhenItIsPrinting() throws {
        let kept = try HubCoding.decode(PrintFiles.self, from: Data(#"{"gcode":{"state":"kept","name":"x.gcode","path":"/lib/x.gcode"},"source":null}"#.utf8))
        let f = HubFile(path: "x.gcode", name: "x.gcode", size: 1000, modified: Date(), kept: kept)
        let printing = try XCTUnwrap(LayerRequest.printerFile(f, printer: Self.printer()))
        XCTAssertEqual(printing.path, "/lib/x.gcode")
        XCTAssertEqual(printing.live, LayerRequest.Live(printerId: "p1", file: "x.gcode"))
        XCTAssertNil(try XCTUnwrap(LayerRequest.printerFile(f, printer: Self.printer(state: .idle))).live)
        XCTAssertNil(LayerRequest.printerFile(HubFile(path: "x.gcode", name: "x.gcode", size: 1, modified: Date()), printer: Self.printer()),
                     "no copy on the Mac, no button")
        XCTAssertEqual(LayerRequest.live(printer: Self.printer(), files: kept)?.live?.printerId, "p1")
        XCTAssertNil(LayerRequest.live(printer: Self.printer(state: .idle), files: kept))
    }
}

/// THE GHOST, IN PIXELS. Two layers side by side seen from above: layer 1 (bed y 40) printed, layer 2 (bed y 60) not yet.
/// Following a print, layer 1 must come out in its line-type orange and layer 2 pale grey.
@MainActor
final class LayerLivePixelTests: XCTestCase {
    private func window() -> ToolpathWindow {
        func pts(_ ps: [(Double, Double)]) -> String {
            var bytes = Data()
            for p in ps { for v in [UInt16(p.0 / 0.01), UInt16(p.1 / 0.01)] { var le = v.littleEndian; withUnsafeBytes(of: &le) { bytes.append(contentsOf: $0) } } }
            return bytes.base64EncodedString()
        }
        let l1 = ToolpathWindow.Layer(n: 1, runs: [.init(type: 0, tool: 0, width: 8, count: 2, style: 0, offset: 0)],
                                      points: pts([(30, 40), (70, 40)]), simplified: nil, styles: [[60, 100, 215, 5]])
        let l2 = ToolpathWindow.Layer(n: 2, runs: [.init(type: 0, tool: 0, width: 8, count: 2, style: 0, offset: 0)],
                                      points: pts([(30, 60), (70, 60)]), simplified: nil, styles: [[60, 100, 215, 5]])
        return ToolpathWindow(from: 1, layers: [l1, l2], next: nil)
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

    /// REVERT: drop the `ghostY` line from `LayerPreviewModel.clipModifier` and layer 2 comes out as orange as layer 1.
    func testTheUnprintedLayerIsDrawnFaintAndThePrintedOneInItsColour() async throws {
        let json = LayerLiveTests.summaryJSON.replacingOccurrences(of: #""bed":[0,0,100,100],"bounds":[10,10,20,20]"#,
                                                                   with: #""bed":null,"bounds":[30,40,70,60]"#)
        let s = try HubCoding.decode(ToolpathSummary.self, from: Data(json.utf8))
        XCTAssertNil(s.bed)
        let hub = LayersStubHub(summary: .success(s), windows: [1: .success(window())])
        let vm = await LayerPreviewOrcaModesTests.ready(hub)
        let built = vm.makeScene()
        vm.startLive(printerId: "p1", file: "x.gcode", hub: nil)
        // A different file size: the printer's own layer count (1), no nozzle, so only the ghost is in the picture.
        vm.applyLive(LayerLiveTests.printer(size: 999, layer: 1))
        XCTAssertEqual(vm.layer, 1)
        XCTAssertEqual(vm.appliedClipY, Float(LayerPreviewModel.noCut))

        let cam = SCNNode(); cam.camera = SCNCamera()
        cam.camera?.usesOrthographicProjection = true
        cam.camera?.orthographicScale = 25
        cam.camera?.zNear = 1; cam.camera?.zFar = 500
        cam.position = SCNVector3(0, 50, 0)
        cam.eulerAngles = SCNVector3(-Float.pi / 2, 0, 0)
        built.scene.rootNode.addChildNode(cam)
        let size = CGSize(width: 300, height: 300)
        let view = SCNView(frame: CGRect(origin: .zero, size: size))
        view.scene = built.scene; view.pointOfView = cam; view.backgroundColor = .white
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
            try? image.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/layers-live-ghost-pixels.png"))
        }
        let cg = try XCTUnwrap(image.cgImage)
        let sx = Double(cg.width) / 300, sy = Double(cg.height) / 300
        let printed = pixel(cg, Int(150 * sx), Int(210 * sy)), ghost = pixel(cg, Int(150 * sx), Int(90 * sy))
        XCTAssertGreaterThan(printed.r, printed.b + 80, "the printed outer wall is orange: \(printed)")
        XCTAssertGreaterThan(ghost.b, 150, "the layer still to print is pale: \(ghost)")
        XCTAssertLessThan(ghost.r - ghost.b, 50, "and grey, not orange: \(ghost)")
        XCTAssertLessThan(ghost.r + ghost.g + ghost.b, 760, "but drawn, not the white background: \(ghost)")
    }
}


/// A hub with one print's layers and one printer, for the live loop.
final class LivePrinterHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    let s: ToolpathSummary, w: ToolpathWindow, p: Printer
    var printerAsks = 0
    init(summary: ToolpathSummary, window: ToolpathWindow, printer: Printer) { s = summary; w = window; p = printer }
    func toolpathSummary(job: String?, path: String?) async throws -> ToolpathSummary { s }
    func toolpathLayers(job: String?, path: String?, from: Int, count: Int, travel: Bool) async throws -> ToolpathWindow {
        guard from == 1 else { throw HubError.notFound }
        return w
    }
    func printers() async throws -> [Printer] { [p] }
    func printer(id: String) async throws -> Printer { printerAsks += 1; return p }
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
