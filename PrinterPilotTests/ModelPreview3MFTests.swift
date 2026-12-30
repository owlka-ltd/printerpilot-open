import XCTest
import ModelIO
import SceneKit
@testable import PrinterPilot

/// Colour in the 3MF preview. See ModelPreview3MF.swift for why the hub reads the file.
final class ModelPreview3MFTests: XCTestCase {
    /// REAL hub output: `build_preview()` run on `hub/tests/fixtures/makerworld_h2c_reduced.3mf`, a MakerWorld
    /// download from Bambu Studio 02.05.00.66 (a cube painted white / black, filament 1 and 2). Pasted here
    /// byte for byte so this test pins the wire contract the hub actually emits, not one a person imagined.
    private let hubReply = """
    {"version":1,"unit":"mm","coloured":true,"colours":["#000000","#FFFFFF"],"triangle_count":12,"bounds":{"min":[165.0,160.0,0.0],"max":[185.0,180.0,20.0]},"parts":[{"colour":"#FFFFFF","vertex_count":8,"triangle_count":6,"vertices":"AAAlQwAAIEMAAAAAAAA5QwAANEMAAAAAAAA5QwAAIEMAAAAAAAAlQwAAIEMAAKBBAAA5QwAAIEMAAKBBAAA5QwAANEMAAKBBAAAlQwAANEMAAAAAAAAlQwAANEMAAKBB","indices":"AAAAAAEAAAACAAAAAwAAAAQAAAAFAAAAAAAAAAIAAAAEAAAAAgAAAAEAAAAFAAAAAQAAAAYAAAAHAAAABgAAAAAAAAADAAAA"},{"colour":"#000000","vertex_count":8,"triangle_count":6,"vertices":"AAAlQwAAIEMAAAAAAAAlQwAANEMAAAAAAAA5QwAANEMAAAAAAAAlQwAAIEMAAKBBAAA5QwAANEMAAKBBAAAlQwAANEMAAKBBAAA5QwAAIEMAAKBBAAA5QwAAIEMAAAAA","indices":"AAAAAAEAAAACAAAAAwAAAAQAAAAFAAAAAAAAAAYAAAADAAAABwAAAAQAAAAGAAAAAgAAAAUAAAAEAAAAAQAAAAMAAAAFAAAA"}]}
    """

    private func decode(_ json: String) throws -> ModelPreview3MF {
        try HubCoding.decode(ModelPreview3MF.self, from: Data(json.utf8))
    }

    private func triangleCount(_ scene: SCNScene) -> Int {
        var n = 0
        scene.rootNode.enumerateHierarchy { node, _ in
            for e in node.geometry?.elements ?? [] { n += e.primitiveCount }
        }
        return n
    }

    // MARK: what the framework does

    /// THE MEASUREMENT. Model I/O does not read 3MF, so there is no colour to rescue from it: the whole model is
    /// absent. If this ever turns red, a newer OS reads 3MF and the hub route can be reconsidered.
    func testModelIOStillCannotReadThreeMF() throws {
        XCTAssertFalse(MDLAsset.canImportFileExtension("3mf"))
        XCTAssertTrue(MDLAsset.canImportFileExtension("stl"), "the formats the preview does rely on still load")
        XCTAssertTrue(MDLAsset.canImportFileExtension("obj"))
        XCTAssertFalse(ModelPreviewScene.canShow(URL(fileURLWithPath: "/tmp/x.3mf")))
    }

    // MARK: colour out of the hub's real reply

    func testRealHubReplyDecodesAndDrawsInItsTwoColours() throws {
        let model = try decode(hubReply)
        XCTAssertTrue(model.coloured)
        XCTAssertEqual(model.parts.count, 2)
        let scene = ColouredModelScene.scene(model)
        XCTAssertEqual(ColouredModelScene.renderedColours(scene), ["#FFFFFF", "#000000"])
        XCTAssertEqual(triangleCount(scene), 12)
    }

    func testEachColourCarriesItsOwnTriangles() throws {
        let model = try decode(hubReply)
        let byColour = Dictionary(uniqueKeysWithValues: model.parts.map { ($0.colour ?? "none", $0.triangleCount) })
        XCTAssertEqual(byColour, ["#FFFFFF": 6, "#000000": 6])
    }

    func testTheModelIsStoodUprightAndCentred() throws {
        let scene = ColouredModelScene.scene(try decode(hubReply))
        let (lo, hi) = scene.rootNode.boundingBox
        // 20 mm cube. Centred on the origin, so a model never hangs off the frame.
        XCTAssertEqual(Double(hi.x - lo.x), 20, accuracy: 0.01)
        XCTAssertEqual(Double(hi.y - lo.y), 20, accuracy: 0.01)
        XCTAssertEqual(Double(hi.z - lo.z), 20, accuracy: 0.01)
        XCTAssertEqual(Double(hi.x + lo.x), 0, accuracy: 0.01)
        XCTAssertEqual(Double(hi.y + lo.y), 0, accuracy: 0.01)
    }

    // MARK: plain files stay plain

    func testAColourlessModelIsDrawnInTheOrdinaryMaterial() throws {
        var json = hubReply
        json = json.replacingOccurrences(of: "\"coloured\":true", with: "\"coloured\":false")
        json = json.replacingOccurrences(of: "\"#FFFFFF\",\"vertex_count\"", with: "null,\"vertex_count\"")
        json = json.replacingOccurrences(of: "\"colour\":\"#000000\",\"vertex_count\"", with: "\"colour\":null,\"vertex_count\"")
        let model = try decode(json)
        XCTAssertFalse(model.coloured)
        XCTAssertTrue(model.parts.allSatisfy { $0.colour == nil })
        let plain = ColouredModelScene.renderedColours(ColouredModelScene.scene(model))
        XCTAssertEqual(plain, ["#D9D9D9"], "0.85 grey, the same plain material an STL gets")
    }

    func testHexParsing() {
        XCTAssertNotNil(ColouredModelScene.colour(hex: "#FF8000"))
        for bad in [nil, "", "FF8000", "#FF80", "#GG0000", "#FF8000FF"] as [String?] {
            XCTAssertNil(ColouredModelScene.colour(hex: bad), "\(String(describing: bad)) must not be guessed at")
        }
    }

    // MARK: a damaged reply is dropped, never drawn as garbage

    func testAnIndexPastTheEndOfItsVerticesDropsThePart() throws {
        let model = try decode(hubReply)
        let good = model.parts[0]
        // vertex_count says 1 while the indices still point at vertex 7: reading it would run off the buffer.
        let bad = ModelPreview3MF.Part(colour: good.colour, vertexCount: 1, triangleCount: good.triangleCount,
                                       vertices: Data(count: 12), indices: good.indices)
        XCTAssertNil(ColouredModelScene.geometry(for: bad))
        XCTAssertNotNil(ColouredModelScene.geometry(for: good))
        let scene = ColouredModelScene.scene(ModelPreview3MF(coloured: true, colours: [], triangleCount: 6, parts: [bad]))
        XCTAssertTrue(scene.rootNode.childNodes.isEmpty, "a model with no usable part is an empty scene")
    }

    func testCountsThatDisagreeWithTheBytesDropThePart() throws {
        let good = try decode(hubReply).parts[0]
        let bad = ModelPreview3MF.Part(colour: good.colour, vertexCount: good.vertexCount, triangleCount: good.triangleCount + 1,
                                       vertices: good.vertices, indices: good.indices)
        XCTAssertNil(ColouredModelScene.geometry(for: bad))
        let notBase64 = ModelPreview3MF.Part(colour: nil, vertexCount: 8, triangleCount: 6, vertices: "***", indices: "***")
        XCTAssertNil(ColouredModelScene.geometry(for: notBase64))
    }

    // MARK: the loader says why, in words

    @MainActor
    func testLoaderWithNoHubSaysSo() async {
        let loader = ThreeMFPreviewLoader()
        await loader.load(URL(fileURLWithPath: "/tmp/x.3mf"), hub: nil)
        guard case .unavailable(let why) = loader.state else { return XCTFail("expected unavailable, got \(loader.state)") }
        XCTAssertTrue(why.contains("hub"))
    }
}
