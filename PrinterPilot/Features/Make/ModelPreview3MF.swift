import SwiftUI
import SceneKit
import UIKit

/// SEEING A 3MF, IN ITS COLOURS.
///
/// WHAT THE SYSTEM GIVES US, MEASURED (macOS 26.6.2 and the iOS 26.3 simulator): Model I/O does not read 3MF
/// at all. `MDLAsset.canImportFileExtension("3mf")` is false, and `MDLAsset(url:)` on a real multi-colour 3MF
/// logs "Could not load asset with unknown extension" and returns `count == 0`. So it is not that colour is
/// dropped: the whole model is. Until this file, every 3MF in the preview card fell to "This file can't be
/// shown as a 3D view". `ModelPreview3MFTests.testModelIOStillCannotReadThreeMF` asserts the framework answer,
/// so if a future OS adds 3MF the test says so and this route can be reconsidered.
///
/// So the hub parses the 3MF (`POST /v1/preview/3mf`, hub/printerpilot_hub/preview3mf.py) and answers with
/// geometry in one part per colour. This file turns that answer into a SceneKit scene. A model that is one
/// colour, or none, comes back with `coloured == false` and a single part whose `colour` is nil; it is drawn
/// with the same plain material an STL gets.
/// Decoded with `HubCoding.makeDecoder()` (snake case in, camel case here), so no explicit coding keys.
struct ModelPreview3MF: Decodable, Equatable {
    struct Part: Decodable, Equatable {
        /// "#RRGGBB", or nil for "no colour information": draw it plain.
        let colour: String?
        let vertexCount: Int
        let triangleCount: Int
        /// little-endian float32 x, y, z triples, in millimetres, Z up. (On the JSON wire this is base64; it is held decoded,
        /// so a million-triangle model is not also a 24 MB string.)
        let vertices: Data
        /// little-endian uint32 triples, indexing this part's own vertices.
        let indices: Data

        init(colour: String?, vertexCount: Int, triangleCount: Int, vertices: Data, indices: Data) {
            self.colour = colour; self.vertexCount = vertexCount; self.triangleCount = triangleCount
            self.vertices = vertices; self.indices = indices
        }

        /// From the JSON wire's base64. Undecodable text becomes empty data, which `ColouredModelScene.geometry` refuses
        /// (the counts will not match), so a bad part is dropped rather than drawn as garbage.
        init(colour: String?, vertexCount: Int, triangleCount: Int, vertices: String, indices: String) {
            self.init(colour: colour, vertexCount: vertexCount, triangleCount: triangleCount,
                      vertices: Data(base64Encoded: vertices) ?? Data(), indices: Data(base64Encoded: indices) ?? Data())
        }

        private enum Keys: String, CodingKey { case colour, vertexCount, triangleCount, vertices, indices }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: Keys.self)
            self.init(colour: try c.decodeIfPresent(String.self, forKey: .colour),
                      vertexCount: try c.decode(Int.self, forKey: .vertexCount),
                      triangleCount: try c.decode(Int.self, forKey: .triangleCount),
                      vertices: try c.decode(String.self, forKey: .vertices),
                      indices: try c.decode(String.self, forKey: .indices))
        }
    }

    /// The model's extent in millimetres as the hub measured it. Optional: an older hub does not send it, and the
    /// viewer then measures the vertices itself (`ModelExtent.of`).
    struct Bounds: Decodable, Equatable {
        let min: [Double]
        let max: [Double]
    }

    let coloured: Bool
    let colours: [String]
    let triangleCount: Int
    let parts: [Part]
    var bounds: Bounds? = nil
    /// Set when the hub simplified a very detailed model for the phone: how many triangles the file really has.
    var decimatedFrom: Int? = nil
    /// A SLICER PLATE of a multi-plate 3MF (a MakerWorld project of 10 plates): its number, its name if the designer gave one, how many
    /// objects are on it and its own size. A 10-plate nutcracker was measured and drawn as ONE model, "1413 x 1035 x 157 mm". A plate is
    /// what a slicer prints, so its size is the one that means anything.
    struct Plate: Decodable, Equatable, Identifiable, Hashable {
        let plate: Int
        let name: String?
        let objects: Int
        let sizeMm: [Double]
        var id: Int { plate }
    }
    /// The file's plates, when it has TWO OR MORE (hub `preview3mf.plate_list`); nil for a one-plate model and an older hub.
    var plates: [Plate]? = nil
    /// Which plate this reply draws, nil for the whole file.
    var plate: Int? = nil
}

/// Building a scene from the hub's answer, kept out of the view so it can be tested.
enum ColouredModelScene {
    /// The colour of a plain model. Close to what Model I/O's default material gives an STL under the default
    /// light, so a colourless 3MF does not look different from a colourless STL.
    static let plain = UIColor(white: 0.85, alpha: 1)

    /// "#RRGGBB" -> colour, or nil for anything else.
    static func colour(hex: String?) -> UIColor? {
        guard let hex, hex.hasPrefix("#"), hex.count == 7, let v = UInt32(hex.dropFirst(), radix: 16) else { return nil }
        return UIColor(red: CGFloat((v >> 16) & 0xFF) / 255, green: CGFloat((v >> 8) & 0xFF) / 255,
                       blue: CGFloat(v & 0xFF) / 255, alpha: 1)
    }

    /// One geometry for a part, or nil when its arrays do not match the counts it claims. A bad part is
    /// dropped, never drawn as garbage and never a crash: this is a preview. Smooth-shaded (`MeshShading`).
    static func geometry(for part: ModelPreview3MF.Part) -> SCNGeometry? {
        guard let mesh = MeshShading.shade(positions: part.vertices, indices: part.indices,
                                           vertexCount: part.vertexCount, triangleCount: part.triangleCount) else { return nil }
        return geometry(shaded: mesh, colour: part.colour)
    }

    /// A geometry from a mesh already shaded (off the main thread). Wrapping the data is cheap; nothing is copied.
    static func geometry(shaded mesh: ShadedMesh, colour: String?) -> SCNGeometry {
        let source = SCNGeometrySource(data: mesh.positions, semantic: .vertex, vectorCount: mesh.vertexCount,
                                       usesFloatComponents: true, componentsPerVector: 3,
                                       bytesPerComponent: 4, dataOffset: 0, dataStride: 12)
        let normals = SCNGeometrySource(data: mesh.normals, semantic: .normal, vectorCount: mesh.vertexCount,
                                        usesFloatComponents: true, componentsPerVector: 3,
                                        bytesPerComponent: 4, dataOffset: 0, dataStride: 12)
        let element = SCNGeometryElement(data: mesh.indices, primitiveType: .triangles, primitiveCount: mesh.triangleCount, bytesPerIndex: 4)
        let g = SCNGeometry(sources: [source, normals], elements: [element])
        g.materials = [material(colour: colour)]
        return g
    }

    /// Satin plastic: the file's colour, a gentle highlight, and both sides drawn (a mirrored part flips its winding).
    static func material(colour hex: String?) -> SCNMaterial {
        let m = SCNMaterial()
        m.diffuse.contents = colour(hex: hex) ?? plain
        m.lightingModel = .blinn
        m.specular.contents = UIColor(white: 0.35, alpha: 1)
        m.shininess = 0.25
        m.isDoubleSided = true
        return m
    }

    /// The scene: every part under one node stood upright (the file is Z up, SceneKit is Y up) and centred.
    /// Never nil: a model with no usable part is an empty scene, like `ModelPreviewScene.load`.
    static func scene(_ model: ModelPreview3MF) -> SCNScene {
        let scene = SCNScene()
        let holder = SCNNode()
        holder.eulerAngles.x = -.pi / 2
        for part in model.parts {
            if let g = geometry(for: part) { holder.addChildNode(SCNNode(geometry: g)) }
        }
        guard !holder.childNodes.isEmpty else { return scene }
        scene.rootNode.addChildNode(holder)
        ModelPreviewScene.centre(scene)
        return scene
    }

    /// The diffuse colours actually on the scene's geometry, as "#RRGGBB". What the tests read, and a cheap way
    /// to see what the customer will see.
    static func renderedColours(_ scene: SCNScene) -> Set<String> {
        var out = Set<String>()
        scene.rootNode.enumerateHierarchy { node, _ in
            for m in node.geometry?.materials ?? [] {
                guard let c = m.diffuse.contents as? UIColor else { continue }
                var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
                c.getRed(&r, green: &g, blue: &b, alpha: &a)
                out.insert(String(format: "#%02X%02X%02X", Int((r * 255).rounded()), Int((g * 255).rounded()), Int((b * 255).rounded())))
            }
        }
        return out
    }
}

/// A scene drawn and turnable by dragging, like `ModelPreview` but for a scene we built ourselves.
struct SceneModelView: UIViewRepresentable {
    let scene: SCNScene
    var background: UIColor = UIColor(Theme.surface)

    func makeUIView(context: Context) -> SCNView {
        let v = SCNView()
        v.backgroundColor = background
        v.antialiasingMode = .multisampling2X
        v.allowsCameraControl = true
        v.autoenablesDefaultLighting = true
        v.scene = scene
        return v
    }

    func updateUIView(_ v: SCNView, context: Context) {
        v.backgroundColor = background
    }
}

/// What the card shows for a 3MF while the hub reads it.
@MainActor
final class ThreeMFPreviewLoader: ObservableObject {
    enum State: Equatable {
        case idle
        case loading
        case ready(SCNScene)
        case unavailable(String)

        static func == (a: State, b: State) -> Bool {
            switch (a, b) {
            case (.idle, .idle), (.loading, .loading): return true
            case let (.unavailable(x), .unavailable(y)): return x == y
            case let (.ready(x), .ready(y)): return x === y
            default: return false
            }
        }
    }

    @Published private(set) var state: State = .idle

    /// Ask the hub, and say in words why not when it cannot. A hub that does not know the route, a relay
    /// connection (which carries JSON only) or a file the hub cannot read all end in `.unavailable`, so the
    /// rest of the sheet is never held up by the picture.
    func load(_ url: URL, hub: HubAPI?) async {
        guard let hub else { state = .unavailable("Connect to your hub to see this 3MF."); return }
        state = .loading
        do {
            let model = try await hub.preview3MF(fileURL: url)
            let scene = ColouredModelScene.scene(model)
            state = scene.rootNode.childNodes.isEmpty ? .unavailable("There was nothing in this 3MF to draw.") : .ready(scene)
        } catch HubError.unprocessable(let f) {
            state = .unavailable(f.reason)
        } catch is CancellationError {
            // the sheet moved on to another file; the newer load owns the state
        } catch {
            state = .unavailable("Your hub could not show this 3MF right now.")
        }
    }
}
