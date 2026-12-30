import SceneKit
import SwiftUI
import UIKit
import XCTest
@testable import PrinterPilot

/// Plan E4 + E5: a tap on the 3D model becomes a PLATE point (the frame `/v1/cad/model/*` speaks), what each kind of tap fills in,
/// the whole-model verbs on the wire, measuring, and STEP files made printable. Against the demo Mac where a hub is needed.
@MainActor
final class ModelPickTests: XCTestCase {

    // MARK: A cube that is NOT at the origin

    /// A 20 mm cube at x 100..120, y 50..70, z 5..25 on the plate: off-centre and lifted, so a conversion that forgets the viewer's
    /// centring (or its Z-up to Y-up turn) gives a visibly wrong answer.
    static func cube() -> ModelPreview3MF {
        let v: [SIMD3<Float>] = [[100, 50, 5], [120, 50, 5], [120, 70, 5], [100, 70, 5], [100, 50, 25], [120, 50, 25], [120, 70, 25], [100, 70, 25]]
        let tris: [UInt32] = [0, 2, 1, 0, 3, 2, 4, 5, 6, 4, 6, 7, 0, 1, 5, 0, 5, 4, 1, 2, 6, 1, 6, 5, 2, 3, 7, 2, 7, 6, 3, 0, 4, 3, 4, 7]
        var vd = Data(); for p in v { for c in [p.x, p.y, p.z] { var f = c; vd.append(Data(bytes: &f, count: 4)) } }
        var id = Data(); for i in tris { var x = i; id.append(Data(bytes: &x, count: 4)) }
        return ModelPreview3MF(coloured: false, colours: [], triangleCount: 12,
                               parts: [.init(colour: nil, vertexCount: 8, triangleCount: 12, vertices: vd, indices: id)],
                               bounds: .init(min: [100, 50, 5], max: [120, 70, 25]))
    }

    private func built() -> ViewerScene.Built {
        ViewerScene.build(model: Self.cube(), plate: nil, fit: .fits, colours: [nil])
    }

    /// A TAP, the way the screen handles it: the world point is projected into a real SCNView (in a window, framed by the viewer's
    /// own camera), and that screen point goes through the same `pick` the tap recogniser calls.
    private func tap(_ b: ViewerScene.Built, world: SCNVector3) throws -> ModelPick.Hit {
        let cam = ViewerCamera.framing(radius: b.radius)
        b.cameraNode.position = SCNVector3(cam.position.x, cam.position.y, cam.position.z)
        b.cameraNode.look(at: SCNVector3(cam.target.x, cam.target.y, cam.target.z), up: SCNVector3(0, 1, 0), localFront: SCNVector3(0, 0, -1))
        let v = SCNView(frame: CGRect(x: 0, y: 0, width: 300, height: 300))
        v.scene = b.scene; v.pointOfView = b.cameraNode
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow()
        window.frame = v.frame; window.addSubview(v); window.makeKeyAndVisible()
        defer { window.isHidden = true }
        RunLoop.current.run(until: Date().addingTimeInterval(0.3))
        let s = v.projectPoint(world)
        return try XCTUnwrap(ViewerSceneView.Coordinator.pick(in: v, at: CGPoint(x: CGFloat(s.x), y: CGFloat(s.y)), built: b),
                             "the tap landed on the cube")
    }

    private func near(_ a: SIMD3<Double>, _ b: SIMD3<Double>, _ tol: Double = 0.01, file: StaticString = #filePath, line: UInt = #line) {
        XCTAssertLessThan(simd_length(a - b), tol, "\(a) is not \(b)", file: file, line: line)
    }

    // MARK: The frame

    /// MUTATION: return the WORLD point from `plateHit` (skip the holder conversion) and this fails: the world top centre is
    /// (0, 20, 0), the plate top centre is (110, 60, 25).
    func testATapFromAboveLandsOnThePlatePointOfTheTopFace() throws {
        let b = built()
        let hit = try tap(b, world: SCNVector3(0, 20, 0))          // the top centre, in the scene
        near(hit.point, SIMD3(110, 60, 25))
        near(hit.normal, SIMD3(0, 0, 1))
    }

    /// The FRONT face (the scene's +Z side, toward the camera): on the plate that is the LOW y side.
    func testATapFromTheFrontIsTheLowYFaceFacingFront() throws {
        let b = built()
        let hit = try tap(b, world: SCNVector3(4, 10, 10))         // on the front face, in the scene
        near(hit.point, SIMD3(114, 50, 15))
        near(hit.normal, SIMD3(0, -1, 0))
        XCTAssertEqual(ModelPick.facing(hit.normal), "front")
    }

    // MARK: What a tap fills in

    func testAHoleGoesInAlongTheAxisTheTappedFaceLooksAlong() {
        let top = ModelPick.hole(at: .init(point: [110, 60, 25], normal: [0, 0, 1]))
        XCTAssertEqual(top, .init(axis: "z", across: "110.0", up: "60.0", direction: "+"))
        let front = ModelPick.hole(at: .init(point: [114, 50, 15], normal: [0, -1, 0]))
        XCTAssertEqual(front, .init(axis: "y", across: "114.0", up: "15.0", direction: "-"),
                       "x then z, ascending, as the hub's at = [u, v]; from the low side")
        let tilted = ModelPick.hole(at: .init(point: [1, 2, 3], normal: simd_normalize(SIMD3(0.8, 0.2, -0.5))))
        XCTAssertEqual(tilted.axis, "x")
    }

    func testACutIsPlacedFromTheMiddleOfTheModel() {
        let at = ModelPick.fromMiddle(.init(point: [110, 60, 25], normal: [0, 0, 1]), bounds: .init(min: [100, 50, 5], max: [120, 70, 25]))
        XCTAssertEqual(at, ["0.0", "0.0", "10.0"])
    }

    func testTheWholeModelVerbsAreWrittenTheWayTheHubReadsThem() {
        XCTAssertEqual(ModelStep.rotate(axis: "x", degrees: 90).json as NSDictionary, ["op": "rotate", "axis": "x", "degrees": 90.0])
        XCTAssertEqual(ModelStep.mirror(axis: "y").json as NSDictionary, ["op": "mirror", "axis": "y"])
        XCTAssertEqual(ModelStep.split.json as NSDictionary, ["op": "split"])
        let lay = ModelPick.layFlatStep(.init(point: [110.12345, 60, 25], normal: [0, 0.00001, 0.99999])).json
        XCTAssertEqual(lay["op"] as? String, "lay_flat")
        XCTAssertEqual(lay["point"] as? [Double], [110.123, 60, 25])
        XCTAssertEqual(lay["normal"] as? [Double], [0, 0, 1])
        XCTAssertEqual(ModelMeasureRequest(modelId: "m", a: [0, 0, 0], b: [1, 2, 3], snap: true).body["snap"] as? Bool, true)
        XCTAssertEqual(ModelWorkWire.fromStepBody(modelId: "m", name: " ")["name"] as? String, nil)
    }

    func testAMeasurementReadsBothShapesOfSnapped() throws {
        let plain = try HubCoding.decode(ModelMeasurement.self, from: Data(#"{"distance_mm":5,"dx_mm":3,"dy_mm":4,"dz_mm":0,"a":[0,0,0],"b":[3,4,0],"snapped":null,"frame":"plate"}"#.utf8))
        XCTAssertFalse(plain.snapped)
        XCTAssertEqual(plain.distanceMm, 5)
        let snapped = try HubCoding.decode(ModelMeasurement.self, from: Data(#"{"distance_mm":5,"dx_mm":-3,"dy_mm":4,"dz_mm":0,"snapped":{"a":{},"b":{}}}"#.utf8))
        XCTAssertTrue(snapped.snapped)
        XCTAssertEqual(ModelPick.measureWords(snapped).axes, "x −3.0 · y +4.0 · z +0.0 mm")
    }

    func testTheHubsAccountOfEachVerbIsInWords() {
        let r = ModelReport(file: "f", frame: "plate", format: "stl", parts: [])
        var rot = ModelStepReport(op: "rotate", axis: "x"); rot.degrees = 90
        XCTAssertEqual(ModelWork.stepLine(.init(value: rot), position: 0, report: r).text, "Turned the whole model 90° about x, then set it back down on the bed.")
        var lay = ModelStepReport(op: "lay_flat"); lay.faceHeightPlateMm = 4.2
        XCTAssertTrue(ModelWork.stepLine(.init(value: lay), position: 0, report: r).text.contains("4.2 mm above the bed"))
        var split = ModelStepReport(op: "split"); split.pieces = 3
        XCTAssertTrue(ModelWork.stepLine(.init(value: split), position: 0, report: r).text.hasPrefix("Split it into 3 pieces"))
        XCTAssertTrue(ModelWork.stepLine(.init(value: ModelStepReport(op: "mirror", axis: "x")), position: 0, report: r).text.contains("left becomes right"))
    }

    // MARK: The screen's model against the demo Mac

    private func screen(_ hub: MockHub, _ id: String = "model-gridfinity") async throws -> ModelWorkModel {
        let m = ModelWorkModel(hub: { hub })
        await m.loadLibrary()
        m.choose(try XCTUnwrap(m.library.models.first { $0.id == id }))
        return m
    }

    /// MUTATION: drop the hole branch of `tapped` and the form stays blank.
    func testATapInHoleModeFillsTheHolesPlaceAndSendsNothing() async throws {
        let hub = MockHub()
        let m = try await screen(hub)
        m.tapMode = .hole
        m.tapped(.init(point: [110, 60, 25], normal: [0, 0, 1]))
        XCTAssertEqual(m.tapNote, ModelPick.lookInsideFirst, "no parts read yet")
        await m.lookInside()
        m.tapped(.init(point: [110, 60, 25], normal: [0, 0, 1]))
        let d = try XCTUnwrap(m.drafts.last)
        XCTAssertEqual([d.op, d.axis, d.across, d.up, d.direction], ["hole", "z", "110.0", "60.0", "+"])
        let edits = await hub.modelEditRequests
        XCTAssertTrue(edits.isEmpty, "a tap fills in; it never makes the change")
    }

    func testATapInCutModeFillsThePlaceFromTheMiddle() async throws {
        let m = try await screen(MockHub())
        m.drawnBounds = .init(min: [0, 0, 0], max: [80, 60, 50])
        m.tapMode = .place
        m.tapped(.init(point: [40, 30, 50], normal: [0, 0, 1]))
        XCTAssertEqual([m.meshDraft.atX, m.meshDraft.atY, m.meshDraft.atZ], ["0.0", "0.0", "25.0"])
        XCTAssertTrue(m.meshOpen)
    }

    func testTwoTapsMeasureAndSnappingAsksAgain() async throws {
        let hub = MockHub()
        let m = try await screen(hub)
        m.tapMode = .measure
        m.tapped(.init(point: [0, 0, 0], normal: [0, 0, 1]))
        XCTAssertEqual(m.tapNote, ModelPick.measureFirst)
        m.tapped(.init(point: [3, 4, 0], normal: [0, 0, 1]))
        for _ in 0..<50 where m.measurement == nil { try await Task.sleep(nanoseconds: 20_000_000) }
        XCTAssertEqual(m.measurement?.distanceMm, 5)
        m.measureSnap = true
        await m.measure()
        let reqs = await hub.modelMeasureRequests
        XCTAssertEqual(reqs.map(\.snap), [false, true])
        XCTAssertEqual(reqs.first?.b, [3, 4, 0])
        XCTAssertEqual(reqs.first?.modelId, "model-gridfinity")
    }

    /// Turning an STL saves a NEW model, which becomes the one on screen; the original is untouched.
    func testTurningAnSTLSavesANewModelAndShowsIt() async throws {
        let hub = MockHub()
        let m = try await screen(hub, "model-benchy")
        await m.transform([.rotate(axis: "x", degrees: 90)])
        XCTAssertNil(m.transformError)
        let saved = try XCTUnwrap(m.chosen)
        XCTAssertNotEqual(saved.id, "model-benchy")
        XCTAssertEqual(saved.format, "STL")
        XCTAssertEqual(m.done?.lines.first?.text, "Turned the whole model 90° about x, then set it back down on the bed.")
        let edits = await hub.modelEditRequests
        XCTAssertEqual(edits.first?.steps, [.rotate(axis: "x", degrees: 90)])
        XCTAssertEqual(edits.first?.modelId, "model-benchy")
    }

    func testLayFlatSendsTheTappedPointAndNormal() async throws {
        let hub = MockHub()
        let m = try await screen(hub)
        m.tapMode = .layFlat
        m.tapped(.init(point: [10, 20, 30], normal: [0, -1, 0]))
        XCTAssertEqual(m.tapNote, ModelPick.layFlatReady)
        await m.layFlat()
        let edits = await hub.modelEditRequests
        XCTAssertEqual(edits.first?.steps, [.layFlat(point: [10, 20, 30], normal: [0, -1, 0])])
        XCTAssertEqual(m.done?.lines.first?.text, "Laid the face you tapped flat on the bed.")
    }

    func testAStepFileIsListedAndMadePrintableIntoANewModelThatIsShown() async throws {
        let hub = MockHub()
        await hub.receiveGenerated(MockHub.stepFixture)
        let m = ModelWorkModel(hub: { hub })
        await m.loadLibrary()
        let step = try XCTUnwrap(m.library.stepFiles.first)
        XCTAssertEqual(step.id, "model-bracket-step")
        XCTAssertFalse(m.library.models.contains { $0.id == step.id }, "a STEP file is not offered for looking inside")
        await m.makePrintable(step)
        XCTAssertNil(m.stepError)
        XCTAssertEqual(m.chosen?.format, "STL")
        XCTAssertNotNil(m.meshDone)
        XCTAssertTrue(m.library.models.contains { $0.id == m.chosen?.id }, "the new model is in the Library list")
        let calls = await hub.modelFromStepRequests
        XCTAssertEqual(calls, ["model-bracket-step"])
    }

    /// A STEP FILE'S ROW SHOWS ITS PICTURE, like every other file row (`FilePictureTests`' guard). In a real window, with no model
    /// chosen, the STEP row's tile is the only file picture on the Library screen, and once the hub answers it is a picture that
    /// opens on tap. MUTATION: delete the `FilePicture` in `ModelWorkView.stepRows` -> no picture is laid out.
    func testAStepFileRowShowsItsPicture() async throws {
        let hub = MockHub()
        await hub.receiveGenerated(MockHub.stepFixture)
        let app = AppModel(settings: HubSettings(defaults: UserDefaults(suiteName: "pp-step-pic-\(UUID().uuidString)")!, secrets: MemorySecretStore()),
                           arguments: ["--mockhub"], pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                           identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
        let found = await HostedUI.identifiers(in: ModelWorkView(hub: { hub }).environmentObject(app),
                                               size: CGSize(width: 390, height: 3200), wait: 2.5)
        XCTAssertEqual(Set(found.filter { $0.identifier == "picture-opens" }.map { "\($0.frame.integral)" }).count, 1,
                       "the STEP row draws its picture, and it opens on tap: \(HostedUI.ids(found).sorted())")
    }

    // MARK: What is drawn (a real SceneKit render)

    private func magentaPixels(_ image: UIImage) -> Int {
        let cg = image.cgImage!
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        var n = 0
        for i in stride(from: 0, to: data.count, by: 4) where data[i] > 200 && data[i + 1] < 60 && data[i + 2] > 200 { n += 1 }
        return n
    }

    private func render(_ b: ViewerScene.Built, _ name: String) throws -> UIImage {
        let cam = ViewerCamera.framing(radius: b.radius)
        b.cameraNode.position = SCNVector3(cam.position.x, cam.position.y, cam.position.z)
        b.cameraNode.look(at: SCNVector3(cam.target.x, cam.target.y, cam.target.z), up: SCNVector3(0, 1, 0), localFront: SCNVector3(0, 0, -1))
        let device = try XCTUnwrap(MTLCreateSystemDefaultDevice())
        let r = SCNRenderer(device: device, options: nil)
        r.scene = b.scene; r.pointOfView = b.cameraNode
        let img = r.snapshot(atTime: 0, with: CGSize(width: 300, height: 300), antialiasingMode: .none)
        if let dir = ProcessInfo.processInfo.environment["PP_SHOTS_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? img.pngData()?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
        }
        return img
    }

    /// The mark is drawn where the tap landed, on the model, and moves with it. MUTATION: make `mark` a no-op (or place the ball
    /// in world space at the plate numbers, which puts it ~110 mm off to the side, out of the picture) and this fails.
    func testTheTappedPointIsMarkedOnTheModel() throws {
        let b = built()
        let before = magentaPixels(try render(b, "pick-none"))
        ModelPick.mark(b, points: [SIMD3(110, 60, 25)], colour: UIColor(red: 1, green: 0, blue: 1, alpha: 1))
        let after = magentaPixels(try render(b, "pick-top-centre"))
        XCTAssertEqual(before, 0)
        XCTAssertGreaterThan(after, 20, "a visible ball at the top centre of the cube")
        ModelPick.mark(b, points: [], colour: .magenta)
        XCTAssertEqual(magentaPixels(try render(b, "pick-cleared")), 0, "marks are replaced, not piled up")
    }

    // MARK: Lettering where the model was tapped (hub)

    /// MUTATION: drop the emboss branch of `tapped` -> no note; send the step without reading the typed text -> a refusal is sent.
    func testLetteringIsSentWhereTheModelWasTappedAndSavesANewModel() async throws {
        let hub = MockHub()
        let m = try await screen(hub)
        m.tapMode = .emboss
        let hit = ModelPick.Hit(point: [10.12345, 20, 30], normal: [0, 0, 1])
        m.tapped(hit)
        XCTAssertEqual(m.tapNote, ModelPick.embossWords(hit))
        XCTAssertTrue(m.tapNote?.contains("facing up") == true)
        m.emboss.text = "   "
        await m.putLettering()
        XCTAssertEqual(m.embossError, "Type what the lettering should say.")
        m.emboss = ModelPick.EmbossDraft(text: "OWL", size: "8", depth: "zero", engraved: false)
        await m.putLettering()
        XCTAssertEqual(m.embossError, "“zero” is not a number. Say how far it stands out or cuts in in millimetres.")
        let none = await hub.modelEditRequests
        XCTAssertTrue(none.isEmpty, "nothing is sent for what was typed wrong")
        m.emboss = ModelPick.EmbossDraft(text: "OWL", size: "8", depth: "0,8", engraved: false)
        await m.putLettering()
        XCTAssertNil(m.transformError)
        let edits = await hub.modelEditRequests
        XCTAssertEqual(edits.first?.steps, [.emboss(point: [10.123, 20, 30], normal: [0, 0, 1], text: "OWL", sizeMm: 8, depthMm: 0.8,
                                                    engraved: false)])
        let line = try XCTUnwrap(m.done?.lines.first?.text)
        XCTAssertTrue(line.hasPrefix("Raised “OWL” on Body where you tapped, 8.0 mm tall. It added "), line)
        XCTAssertNotEqual(m.chosen?.id, "model-gridfinity", "the new model is the one on screen; the original is untouched")
    }

    func testTheLetteringStepIsWrittenTheWayTheHubReadsIt() {
        let j = ModelStep.emboss(point: [1, 2, 3], normal: [0, -1, 0], text: "HI", sizeMm: 6, depthMm: 1, engraved: true).json
        XCTAssertEqual(j["op"] as? String, "emboss")
        XCTAssertEqual(j["mode"] as? String, "engraved")
        XCTAssertEqual(j["size_mm"] as? Double, 6)
        XCTAssertEqual(j["depth_mm"] as? Double, 1)
        XCTAssertEqual(j["point"] as? [Double], [1, 2, 3])
        XCTAssertEqual(j["text"] as? String, "HI")
    }

    func testTheHubsRefusalIsShownAsItCame() async throws {
        let hub = MockHub()
        let m = try await screen(hub)
        m.tapMode = .emboss
        m.tapped(.init(point: [0, 0, 40], normal: [0, 0, 1]))
        m.emboss = ModelPick.EmbossDraft(text: "TOO BIG", size: "60", depth: "1", engraved: false)
        await m.putLettering()
        XCTAssertTrue(m.transformError?.contains("would hang off an edge") == true, m.transformError ?? "")
        XCTAssertNil(m.done)
    }

    /// The Letters mode draws its form (what it says, and Put it on). MUTATION: drop `letteringCard` from the canvas.
    func testTheLettersModeDrawsItsForm() async throws {
        let hub = MockHub()
        let m = try await screen(hub)
        m.tapMode = .emboss
        let ids = HostedUI.ids(await HostedUI.identifiers(in: ScrollView { ModelWorkCanvas(model: m, hub: { hub }).padding(16) },
                                                          size: CGSize(width: 390, height: 1100), wait: 1.2))
        XCTAssertTrue(ids.contains("modelWorkEmbossText") && ids.contains("modelWorkEmbossApply"), "\(ids.sorted())")
        m.tapMode = .hole
        let hole = HostedUI.ids(await HostedUI.identifiers(in: ScrollView { ModelWorkCanvas(model: m, hub: { hub }).padding(16) },
                                                           size: CGSize(width: 390, height: 1100), wait: 1.2))
        XCTAssertFalse(hole.contains("modelWorkEmbossText"), "\(hole.sorted())")
    }
}
