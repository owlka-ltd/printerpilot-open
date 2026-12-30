import ClaudeTabUI
import SwiftUI
import SceneKit
import Metal

/// THE BED, AS A SURFACE YOU CAN TURN OVER.
///
/// An SV08 Max reports a 169 x 175 interpolated mesh ranging -0.077 to +0.366 mm (measured), so there is a
/// genuinely detailed surface to draw. A flat grid of coloured squares would throw almost all of that away: the
/// thing a bed mesh tells you is the SHAPE of the error -- a bowl, a ridge, one low corner -- and shape is what
/// a heatmap is worst at.
///
/// So it is real geometry: every mesh point becomes a vertex, height is the deviation, and the colour
/// is the same deviation on a diverging scale with zero at the middle. Turn it over and a 0.4 mm bow
/// across half a metre of aluminium is obvious; on a heatmap it is two slightly different oranges.
struct BedMesh: Decodable, Equatable {
    /// Row-major, as Moonraker sends it: `mesh_matrix[y][x]`, millimetres of deviation from flat.
    let heights: [[Double]]
    /// Bed coordinates of the first and last probe point, in millimetres.
    let minXY: [Double]
    let maxXY: [Double]
    let profileName: String?
    /// The points the probe actually MEASURED (`probed_matrix`), row-major like `heights`, spanning the same `minXY`...`maxXY`.
    /// `heights` is Klipper's smoothed surface interpolated between these. Empty when the hub or printer did not send it.
    let probed: [[Double]]

    enum CodingKeys: String, CodingKey {
        case heights = "mesh", minXY = "min", maxXY = "max", profileName = "profile", probed
    }

    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        heights = try c.decode([[Double]].self, forKey: .heights)
        minXY = (try? c.decode([Double].self, forKey: .minXY)) ?? [0, 0]
        maxXY = (try? c.decode([Double].self, forKey: .maxXY)) ?? [0, 0]
        profileName = try? c.decode(String.self, forKey: .profileName)
        probed = (try? c.decode([[Double]].self, forKey: .probed)) ?? []
        contentKey = BedMeshPreviewLogic.computeKey(heights: heights, minXY: minXY, maxXY: maxXY)
    }

    init(heights: [[Double]], minXY: [Double], maxXY: [Double], profileName: String? = nil, probed: [[Double]] = []) {
        self.heights = heights; self.minXY = minXY; self.maxXY = maxXY; self.profileName = profileName; self.probed = probed
        contentKey = BedMeshPreviewLogic.computeKey(heights: heights, minXY: minXY, maxXY: maxXY)
    }

    /// `BedMeshPreviewLogic.cacheKey`, worked out ONCE when the mesh is made (a decode runs off the main thread) and never again. It
    /// used to be recomputed from all ~31,000 heights inside `body` on every redraw of the bed sheet and the printer page: 231 ms of
    /// the printer page's opening and most of the bed sheet's on the user's 178 x 178 mesh.
    let contentKey: String

    var rows: Int { heights.count }
    var cols: Int { heights.first?.count ?? 0 }
    /// Every row the same length, checked rather than assumed. The index buffer walks the grid as if
    /// it were rectangular, so one short row would have SceneKit read past the end of the vertex
    /// buffer -- a memory fault, not a wrong colour. Klipper always sends a rectangular matrix, so this
    /// is a guard against a malformed reply rather than an expected case.
    var isUsable: Bool { rows >= 2 && cols >= 2 && heights.allSatisfy { $0.count == cols } }

    var lowest: Double { heights.flatMap { $0 }.min() ?? 0 }
    var highest: Double { heights.flatMap { $0 }.max() ?? 0 }
    /// Lowest to highest. The one number that says how flat the bed is.
    var range: Double { highest - lowest }

    /// The sentence under the picture: plain millimetres. The bed screen's guidance sentence ("flat enough for most
    /// prints") is `BedMeshVerdict`, deliberately separate: its bands are stated against a 0.2 mm first layer and say
    /// "most prints", never "pass" or "fail", because what counts as flat depends on the nozzle, the first layer and the
    /// part, which the app does not know. This sentence stays the bare number.
    var summary: String {
        String(format: "%.3f mm between the lowest and highest point, across %d × %d measurements.",
               range, cols, rows)
    }
}

/// Turning deviation into colour and height, kept out of the view so it is testable.
enum BedMeshScene {
    /// DIVERGING, CENTRED ON ZERO. Blue below the plane, red above, pale in the middle. A sequential
    /// scale (dark-to-bright) hides the thing that matters, which is which side of flat a point is on:
    /// -0.2 and +0.2 are equally wrong and must not look like "a bit" and "a lot".
    ///
    /// Scaled by the larger of the two extremes so the midpoint stays at true zero, rather than at the
    /// middle of the data -- a bed that is entirely 0.1 to 0.4 mm high is ALL high, and a scale that
    /// recentres would colour its lowest part blue and say the opposite.
    static func colour(for value: Double, lowest: Double, highest: Double) -> UIColor {
        let c = rgb(for: value, lowest: lowest, highest: highest)
        return UIColor(red: CGFloat(c.r), green: CGFloat(c.g), blue: CGFloat(c.b), alpha: 1)
    }

    /// The same colour as three 0...1 components, for drawing thousands of points without making a UIColor for each (the flat map).
    static func rgb(for value: Double, lowest: Double, highest: Double) -> (r: Double, g: Double, b: Double) {
        let extreme = max(abs(lowest), abs(highest), 0.0001)
        let t = value.isFinite ? max(-1, min(1, value / extreme)) : 0          // -1 … +1, zero at zero
        if t >= 0 {
            // pale → red
            return (1.0, 1.0 - 0.75 * t, 1.0 - 0.85 * t)
        }
        // pale → blue
        let u = -t
        return (1.0 - 0.85 * u, 1.0 - 0.55 * u, 1.0)
    }

    /// How much to exaggerate height so the shape is visible.
    ///
    /// A bed is half a metre across and wrong by fractions of a millimetre. Drawn to scale it is a flat
    /// plate, every time, which is useless. It is exaggerated to a fixed fraction of the bed's width so
    /// the picture reads -- and the number under it is the truth, which is why the number is never
    /// omitted. Mainsail and Fluidd both do exactly this, for the same reason.
    static func heightExaggeration(range: Double, bedWidth: Double) -> Double {
        guard range > 0, bedWidth > 0 else { return 1 }
        // The tallest feature should stand about a sixth of the bed's width proud.
        return (bedWidth / 6.0) / range
    }

    /// The size of the DRAWN surface in scene units (millimetres of bed, exaggerated height): what the camera has to frame.
    struct Dimensions: Equatable { let width: Double; let depth: Double; let height: Double; let exaggeration: Double }

    static func dimensions(for mesh: BedMesh) -> Dimensions {
        let width = max(mesh.maxXY.first ?? 0, 1) - (mesh.minXY.first ?? 0)
        let depth = max(mesh.maxXY.last ?? 0, 1) - (mesh.minXY.last ?? 0)
        let exaggeration = heightExaggeration(range: mesh.range, bedWidth: width)
        return Dimensions(width: width, depth: depth, height: mesh.range * exaggeration, exaggeration: exaggeration)
    }

    /// The surface with its camera, lights and the opening view, ready for the model viewer's gesture view
    /// (`ViewerSceneView`): one finger turns it, a pinch zooms, two fingers move it, a double tap resets.
    static func built(for mesh: BedMesh, points: [BedPoint] = []) -> ViewerScene.Built {
        let scene = self.scene(for: mesh, points: points)
        var radius: Float = 60
        var home = ViewerCamera.framing(radius: radius)
        if mesh.isUsable {
            let d = dimensions(for: mesh)
            radius = max(Float((d.width * d.width + d.depth * d.depth + d.height * d.height).squareRoot()) / 2, 1)
            home = BedMeshFraming.camera(width: Float(d.width), depth: Float(d.depth), height: Float(d.height))
        }
        // Softer than the model's lights: the surface is pale where it is flat, and the model's intensities washed it to plain white
        // so the slopes could not be seen. Key and fill ride the camera, so every angle is lit alike.
        let ambient = SCNNode(); ambient.light = SCNLight(); ambient.light?.type = .ambient
        ambient.light?.intensity = 380
        scene.rootNode.addChildNode(ambient)
        let cam = ViewerScene.makeCamera(radius: radius)
        func directional(_ intensity: CGFloat, pitch: Float, yaw: Float) -> SCNNode {
            let n = SCNNode(); n.light = SCNLight(); n.light?.type = .directional
            n.light?.intensity = intensity; n.eulerAngles = SCNVector3(pitch, yaw, 0)
            return n
        }
        cam.addChildNode(directional(520, pitch: -0.9, yaw: -0.7))
        cam.addChildNode(directional(160, pitch: -0.3, yaw: 0.9))
        scene.rootNode.addChildNode(cam)
        return ViewerScene.Built(scene: scene, cameraNode: cam, plateNode: nil, partNodes: [], radius: radius, extent: nil, home: home)
    }

    /// The node holding the surface and its measured points. The height-scale control stretches THIS node's Y, so the
    /// surface and the dots on it stay together and nothing is rebuilt while the slider moves.
    static let contentNodeName = "bedContent"
    static let pointsNodeName = "bedProbedPoints"

    static func scene(for mesh: BedMesh, points: [BedPoint] = []) -> SCNScene {
        let scene = SCNScene()
        guard mesh.isUsable else { return scene }

        let dims = dimensions(for: mesh)
        let width = dims.width, depth = dims.depth
        let exaggeration = dims.exaggeration

        // `lowest`/`highest` flatten the whole grid on every access (about 29,000 values on a real SV08 mesh), so they are
        // read ONCE here and never inside the per-vertex loop: read per vertex they were about 2.5 billion copies and the
        // 3D sheet never opened (measured in the simulator against the live hub).
        let lowest = mesh.lowest, highest = mesh.highest
        let middle = (lowest + highest) / 2

        var vertices: [SCNVector3] = []
        var colours: [SCNVector3] = []
        vertices.reserveCapacity(mesh.rows * mesh.cols)

        for (y, row) in mesh.heights.enumerated() {
            for (x, h) in row.enumerated() {
                let fx = Float(Double(x) / Double(mesh.cols - 1) * width - width / 2)
                let fz = Float(Double(y) / Double(mesh.rows - 1) * depth - depth / 2)
                let fy = Float((h - middle) * exaggeration)
                vertices.append(SCNVector3(fx, fy, fz))
                var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
                colour(for: h, lowest: lowest, highest: highest).getRed(&r, green: &g, blue: &b, alpha: &a)
                colours.append(SCNVector3(Float(r), Float(g), Float(b)))
            }
        }

        // Two triangles per grid square.
        var indices: [Int32] = []
        indices.reserveCapacity((mesh.rows - 1) * (mesh.cols - 1) * 6)
        for y in 0..<(mesh.rows - 1) {
            for x in 0..<(mesh.cols - 1) {
                let a = Int32(y * mesh.cols + x)
                let b = Int32(y * mesh.cols + x + 1)
                let c = Int32((y + 1) * mesh.cols + x)
                let d = Int32((y + 1) * mesh.cols + x + 1)
                indices.append(contentsOf: [a, c, b, b, c, d])
            }
        }

        // Normals from the neighbouring points, so the light shades the slopes and the shape reads.
        var normals: [SCNVector3] = []
        normals.reserveCapacity(vertices.count)
        for y in 0..<mesh.rows {
            for x in 0..<mesh.cols {
                let l = vertices[y * mesh.cols + max(x - 1, 0)], r = vertices[y * mesh.cols + min(x + 1, mesh.cols - 1)]
                let u = vertices[max(y - 1, 0) * mesh.cols + x], d = vertices[min(y + 1, mesh.rows - 1) * mesh.cols + x]
                let dx = (r.x - l.x, r.y - l.y), dz = (d.z - u.z, d.y - u.y)
                // tangents (dx.0, dx.1, 0) and (0, dz.1, dz.0); their cross product points up.
                let nx = -dx.1 * dz.0, ny = dx.0 * dz.0, nz = -dz.1 * dx.0
                let len = max((nx * nx + ny * ny + nz * nz).squareRoot(), 1e-6)
                normals.append(SCNVector3(nx / len, ny / len, nz / len))
            }
        }

        let geometry = SCNGeometry(
            sources: [SCNGeometrySource(vertices: vertices),
                      SCNGeometrySource(normals: normals),
                      SCNGeometrySource(colors: colours)],
            elements: [SCNGeometryElement(indices: indices, primitiveType: .triangles)])
        let material = SCNMaterial()
        material.isDoubleSided = true
        material.lightingModel = .lambert
        geometry.materials = [material]

        let content = SCNNode()
        content.name = contentNodeName
        content.addChildNode(SCNNode(geometry: geometry))
        if let dots = pointsNode(points, mesh: mesh, middle: middle, exaggeration: exaggeration, width: width, depth: depth) {
            content.addChildNode(dots)
        }
        scene.rootNode.addChildNode(content)
        return scene
    }

    /// THE MEASURED POINTS, as dots sitting on the surface: where the probe actually touched, so the smoothed surface between
    /// them reads as the estimate it is. One point-primitive geometry for all of them (1,147 on the SV08 Max's adaptive mesh)
    /// rather than a sphere node each; drawn a fixed few pixels across whatever the zoom, dark grey with a white rim so a dot
    /// shows on pale (flat), red (high) and blue (low) alike. Lifted a hair above the surface so it is not buried in it.
    static func pointsNode(_ points: [BedPoint], mesh: BedMesh, middle: Double, exaggeration: Double, width: Double, depth: Double) -> SCNNode? {
        guard !points.isEmpty else { return nil }
        let w = mesh.maxX - mesh.minX, d = mesh.maxY - mesh.minY
        guard w > 0, d > 0 else { return nil }
        let lift = Float(max(width, depth) * 0.004)
        let verts = points.map { p in
            SCNVector3(Float((p.x - mesh.minX) / w * width - width / 2),
                       Float((p.z - middle) * exaggeration) + lift,
                       Float((p.y - mesh.minY) / d * depth - depth / 2))
        }
        func layer(_ radius: CGFloat, _ colour: UIColor) -> SCNNode {
            let element = SCNGeometryElement(indices: Array(0..<Int32(verts.count)), primitiveType: .point)
            element.pointSize = radius * 2
            element.minimumPointScreenSpaceRadius = radius
            element.maximumPointScreenSpaceRadius = radius
            let g = SCNGeometry(sources: [SCNGeometrySource(vertices: verts)], elements: [element])
            let m = SCNMaterial()
            m.lightingModel = .constant
            m.diffuse.contents = colour
            g.materials = [m]
            return SCNNode(geometry: g)
        }
        let node = SCNNode()
        node.name = pointsNodeName
        let rim = layer(3.2, .white), dot = layer(2.2, UIColor(white: 0.18, alpha: 1))
        dot.renderingOrder = 1
        node.addChildNode(rim); node.addChildNode(dot)
        return node
    }
}

private extension SCNGeometrySource {
    /// Per-vertex colour. SceneKit has no `colors:` initialiser, so it is built from the raw buffer.
    convenience init(colors: [SCNVector3]) {
        let data = colors.withUnsafeBufferPointer { Data(buffer: $0) }
        self.init(data: data, semantic: .color, vectorCount: colors.count,
                  usesFloatComponents: true, componentsPerVector: 3,
                  bytesPerComponent: MemoryLayout<Float>.size, dataOffset: 0,
                  dataStride: MemoryLayout<SCNVector3>.stride)
    }
}

/// WHERE THE CAMERA STANDS so the surface fills the view (the 3D view was "a small thin sliver in the middle of a big empty sheet"). The old view
/// left SceneKit's default camera where it was; this fits the surface's bounding box exactly.
enum BedMeshFraming {
    /// Three-quarters from the front-left, a little above: the corner nearest the camera is the front-left one.
    static let yaw: Float = -0.6
    static let pitch: Float = 0.8
    /// How much of the shorter side the surface may take. The rest is margin.
    static let fill: Float = 0.92

    /// The eight corners of the surface's box, centred on the origin, as seen from `camera`: `x`/`y` in units of the half-view on
    /// the SHORTER side (so +-1 is the edge of the view, which is what the field of view spans), and the depth in front.
    static func projectedCorners(of camera: ViewerCamera, width: Float, depth: Float, height: Float) -> [SIMD3<Float>] {
        let f = simd_normalize(camera.target - camera.position)
        let right = simd_normalize(simd_cross(f, SIMD3<Float>(0, 1, 0)))
        let up = simd_cross(right, f)
        let t = tan(ViewerCamera.fieldOfView * .pi / 360)
        var out: [SIMD3<Float>] = []
        for sx: Float in [-0.5, 0.5] { for sy: Float in [-0.5, 0.5] { for sz: Float in [-0.5, 0.5] {
            let p = SIMD3<Float>(sx * width, sy * height, sz * depth) - camera.target
            let z = simd_dot(p, f) + camera.distance
            out.append(SIMD3<Float>(simd_dot(p, right) / (z * t), simd_dot(p, up) / (z * t), z))
        } } }
        return out
    }

    /// The opening view: the distance at which the farthest-out corner reaches `fill` of the half-view.
    static func camera(width: Float, depth: Float, height: Float) -> ViewerCamera {
        var cam = ViewerCamera(target: .zero, distance: 1, yaw: yaw, pitch: pitch)
        let f = simd_normalize(cam.target - cam.position)
        let right = simd_normalize(simd_cross(f, SIMD3<Float>(0, 1, 0)))
        let up = simd_cross(right, f)
        let t = tan(ViewerCamera.fieldOfView * .pi / 360) * fill
        var d: Float = 1
        for sx: Float in [-0.5, 0.5] { for sy: Float in [-0.5, 0.5] { for sz: Float in [-0.5, 0.5] {
            let p = SIMD3<Float>(sx * width, sy * height, sz * depth)
            // lateral <= t * (distance + along), solved for distance, for each axis the view is measured on
            d = max(d, abs(simd_dot(p, right)) / t - simd_dot(p, f), abs(simd_dot(p, up)) / t - simd_dot(p, f))
        } } }
        cam.distance = d
        return cam
    }
}

/// The surface in the model viewer's own gesture view: one finger turns it, a pinch zooms, two fingers move it, a double tap puts
/// it back where it opened. (`ViewerSceneView` is shared, not copied, so the gestures cannot drift from the model's.)
struct BedMeshSceneView: View {
    let mesh: BedMesh
    var points: [BedPoint] = []
    /// Multiplies the automatic height exaggeration (1 = the opening view). Applied to the content node's scale, no rebuild.
    var heightScale: Double = 1
    /// What identifies the scene: when it changes the scene is rebuilt. nil keys on the heights, as before.
    var key: String? = nil

    private var sceneKey: String { key ?? "\(mesh.contentKey)|\(points.count)" }

    /// The scene is built OFF the main thread (`OffMainSceneView`). It used to be built inside `makeUIView`, on the main
    /// thread, as the sheet opened: about 250 ms of the bed sheet's opening on the user's 178 x 178 mesh.
    var body: some View {
        let scale = Float(heightScale)
        let (m, p) = (mesh, points)
        OffMainSceneView(key: sceneKey, build: { BedMeshScene.built(for: m, points: p) }, update: { b in
            b.scene.rootNode.childNode(withName: BedMeshScene.contentNodeName, recursively: false)?.scale = SCNVector3(1, scale, 1)
        })
    }
}

// MARK: - The still picture on the printer page

/// What the printer page's bed card needs from a mesh, worked out ONCE when the mesh arrives and never inside `body`:
/// every one of these flattens the whole ~29,000-value grid (the fault behind #195 and #201).
struct BedMeshPreviewSpec: Equatable {
    let key: String
    let legend: BedMeshLegendSpec
    let summary: String
}

/// The colour key under the picture: lowest, flat and highest, in millimetres, with the colours that go with them.
struct BedMeshLegendSpec: Equatable {
    let lowest: Double
    let highest: Double
    /// "-0.077 mm low", "flat", "+0.366 mm high". Signed, because a bed that is entirely above flat has a "low" that is still above zero.
    let lowText: String
    let flatText: String
    let highText: String
    /// Where zero sits along the bar, 0 at the low end and 1 at the high end; nil when flat is off the end of the scale
    /// (a bed that is all high or all low), where a marker at the edge would claim the bed touches flat.
    let flatPosition: Double?
}

enum BedMeshPreviewLogic {
    /// Pixels the surface is drawn at, before the empty margin is trimmed off (the surface fills well under half of this, and what is left is still sharp at 3x).
    static let pixelSize = CGSize(width: 2000, height: 920)

    static func spec(for mesh: BedMesh) -> BedMeshPreviewSpec {
        let lowest = mesh.lowest, highest = mesh.highest
        return BedMeshPreviewSpec(key: cacheKey(mesh), legend: legend(lowest: lowest, highest: highest),
                                  summary: String(format: "%.3f mm between the lowest and highest point, across %d × %d measurements.",
                                                  highest - lowest, mesh.cols, mesh.rows))
    }

    /// `spec(for:)` worked out on a background thread; nil for an unusable mesh.
    static func specOffMain(for mesh: BedMesh) async -> BedMeshPreviewSpec? {
        guard mesh.isUsable else { return nil }
        return await Task.detached(priority: .userInitiated) { spec(for: mesh) }.value
    }

    static func legend(lowest: Double, highest: Double) -> BedMeshLegendSpec {
        let span = highest - lowest
        let flat: Double? = span > 0 && lowest <= 0 && highest >= 0 ? (0 - lowest) / span : nil
        return BedMeshLegendSpec(lowest: lowest, highest: highest,
                                 lowText: String(format: "%+.3f mm low", lowest),
                                 flatText: "pale is flat",
                                 highText: String(format: "%+.3f mm high", highest),
                                 flatPosition: flat)
    }

    /// A key that changes when, and only when, the picture would: the heights, the grid shape and the bed's extent. FNV-1a over the raw
    /// bits of every value, not `hashValue`, which Swift seeds differently on every launch. The profile NAME is left out: renaming a
    /// mesh does not change how it looks, and it must not cost a re-render.
    static func cacheKey(_ mesh: BedMesh) -> String { mesh.contentKey }

    /// FNV-1a over whole 64-bit words, then a final mix so every bit of the input reaches the top of the key. Word-wise
    /// rather than byte-wise: one multiply per value instead of eight, which is the difference between a few milliseconds
    /// and a few tens on a 178 x 178 mesh in a debug build.
    static func computeKey(heights: [[Double]], minXY: [Double], maxXY: [Double]) -> String {
        var h: UInt64 = 0xcbf29ce484222325
        @inline(__always) func mix(_ v: UInt64) { h = (h ^ v) &* 0x100000001b3 }
        mix(UInt64(heights.count)); mix(UInt64(heights.first?.count ?? 0))
        for v in minXY { mix(v.bitPattern) }
        mix(0xffff)
        for v in maxXY { mix(v.bitPattern) }
        for row in heights {
            mix(UInt64(row.count))
            row.withUnsafeBufferPointer { b in for v in b { mix(v.bitPattern) } }
        }
        h ^= h >> 33; h = h &* 0xff51afd7ed558ccd; h ^= h >> 33; h = h &* 0xc4ceb9fe1a85ec53; h ^= h >> 33
        return String(h, radix: 16)
    }
}

/// Pictures already drawn, by mesh content. A picture is drawn once per distinct mesh per app run, however often the page is opened.
final class BedMeshPreviewCache: @unchecked Sendable {
    static let shared = BedMeshPreviewCache()
    private let images: NSCache<NSString, UIImage> = {
        let c = NSCache<NSString, UIImage>(); c.countLimit = 8; return c
    }()
    func image(for key: String) -> UIImage? { images.object(forKey: key as NSString) }
    func store(_ image: UIImage, for key: String) { images.setObject(image, forKey: key as NSString) }
}

/// Draws the 3D surface once into a still image, off the main thread. The camera, lights and colours are the sheet's own
/// (`BedMeshScene.built`), so the picture on the page and the sheet it opens agree.
enum BedMeshSnapshot {
    /// nil when the mesh is unusable or the device has no GPU to draw with.
    static func render(_ mesh: BedMesh, size: CGSize = BedMeshPreviewLogic.pixelSize) -> UIImage? {
        guard mesh.isUsable, let device = MTLCreateSystemDefaultDevice() else { return nil }
        let built = BedMeshScene.built(for: mesh)
        let cam = built.home ?? ViewerCamera.framing(radius: built.radius)
        let p = cam.position
        built.cameraNode.position = SCNVector3(p.x, p.y, p.z)
        built.cameraNode.look(at: SCNVector3(cam.target.x, cam.target.y, cam.target.z), up: SCNVector3(0, 1, 0), localFront: SCNVector3(0, 0, -1))
        built.scene.background.contents = UIColor.clear
        let renderer = SCNRenderer(device: device, options: nil)
        renderer.scene = built.scene
        renderer.pointOfView = built.cameraNode
        renderer.autoenablesDefaultLighting = false
        let full = renderer.snapshot(atTime: 0, with: size, antialiasingMode: .multisampling4X)
        return trimmed(full, margin: 0.04)
    }

    /// The picture cut down to the surface plus a small margin: the camera frames the surface's whole bounding box, which leaves most of the frame
    /// empty, and an empty frame is what made the first on-screen version look small. Returns the input if nothing is drawn.
    static func trimmed(_ image: UIImage, margin: CGFloat) -> UIImage {
        guard let cg = image.cgImage, cg.width > 0, cg.height > 0 else { return image }
        let w = cg.width, h = cg.height
        var data = [UInt8](repeating: 0, count: w * h * 4)
        guard let ctx = CGContext(data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                                  space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return image }
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        var minX = w, maxX = -1, minY = h, maxY = -1
        for y in 0..<h { for x in 0..<w where data[(y * w + x) * 4 + 3] > 8 {
            if x < minX { minX = x }; if x > maxX { maxX = x }; if y < minY { minY = y }; if y > maxY { maxY = y }
        } }
        guard maxX >= minX, maxY >= minY else { return image }
        let pad = Int(CGFloat(max(maxX - minX, maxY - minY)) * margin)
        let rect = CGRect(x: max(minX - pad, 0), y: max(minY - pad, 0),
                          width: min(maxX + pad, w - 1) - max(minX - pad, 0) + 1, height: min(maxY + pad, h - 1) - max(minY - pad, 0) + 1)
        guard let out = cg.cropping(to: rect) else { return image }
        return UIImage(cgImage: out, scale: image.scale, orientation: .up)
    }
}

/// THE PRINTER PAGE'S PICTURE OF THE BED: the sheet's 3D surface as a still image. No gestures, so the page still scrolls under a
/// finger; the card around it opens the interactive sheet. Drawn once per mesh (`BedMeshPreviewCache`), off the main thread, with a
/// placeholder of the same size until it is ready so nothing jumps.
struct BedMeshPreview: View {
    let mesh: BedMesh
    let spec: BedMeshPreviewSpec
    @State private var image: UIImage?
    @State private var failed = false

    init(mesh: BedMesh, spec: BedMeshPreviewSpec) {
        self.mesh = mesh; self.spec = spec
        _image = State(initialValue: BedMeshPreviewCache.shared.image(for: spec.key))
    }

    var body: some View {
        ZStack {
            if let image {
                Image(uiImage: image).resizable().scaledToFit().accessibilityIdentifier("bedMeshPreviewImage")
            } else if failed {
                Text("Tap to see the bed in 3D.").font(.ppCaption).foregroundStyle(Theme.muted)
            } else {
                ProgressView().tint(Theme.mark).accessibilityIdentifier("bedMeshPreviewPlaceholder")
            }
        }
        .frame(maxWidth: .infinity)
        .frame(height: 180)
        .task(id: spec.key) {
            if let hit = BedMeshPreviewCache.shared.image(for: spec.key) { image = hit; return }
            let m = mesh, key = spec.key
            let drawn = await Task.detached(priority: .utility) { BedMeshSnapshot.render(m) }.value
            guard !Task.isCancelled else { return }
            if let drawn { BedMeshPreviewCache.shared.store(drawn, for: key); image = drawn; failed = false } else { failed = true }
        }
    }
}

/// A colour bar from the lowest point to the highest, with "low", "flat" and "high" in millimetres underneath.
struct BedMeshLegend: View {
    let legend: BedMeshLegendSpec

    var body: some View {
        VStack(spacing: 4) {
            GeometryReader { g in
                ZStack(alignment: .leading) {
                    LinearGradient(colors: (0...12).map { i in
                        let v = legend.lowest + (legend.highest - legend.lowest) * Double(i) / 12
                        return Color(BedMeshScene.colour(for: v, lowest: legend.lowest, highest: legend.highest))
                    }, startPoint: .leading, endPoint: .trailing)
                    .clipShape(RoundedRectangle(cornerRadius: 3))
                    if let f = legend.flatPosition {
                        Rectangle().fill(Theme.darkGrey).frame(width: 1.5)
                            .offset(x: g.size.width * CGFloat(f) - 0.75)
                    }
                }
            }
            .frame(height: 10)
            HStack {
                Text(legend.lowText)
                Spacer()
                Text(legend.flatText); Spacer()
                Text(legend.highText)
            }
            .font(.ppCaption).foregroundStyle(Theme.muted)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Colour key: \(legend.lowText), \(legend.flatText), \(legend.highText).")
        .accessibilityIdentifier("bedMeshLegend")
    }
}

/// The last bed mesh each printer gave during this app run. The printer page's bed card had the mesh on screen, and its "3D
/// view" still opened a blank sheet with a spinner for ~9 s while it asked the printer again. The sheet now opens on this
/// and refreshes behind it.
@MainActor
enum BedMeshMemo {
    static var last: [String: BedMesh] = [:]
}

/// 3D surface or flat map.
enum BedMeshViewKind: String, CaseIterable, Identifiable {
    case surface, map
    var id: String { rawValue }
    var title: String { self == .surface ? "3D" : "Flat map" }
}

/// An earlier mesh the bed can be compared with: the one the hub recorded when a print on this printer began.
struct BedMeshEarlier: Equatable, Identifiable {
    let attemptId: String
    let startedAt: Date
    let file: String?
    var id: String { attemptId }

    /// "21 Oct 23:22 · Saxon_Helmet_120pct" (the file name without its extension, cut to fit a menu).
    var title: String {
        let f = DateFormatter(); f.dateFormat = "d MMM HH:mm"
        let date = f.string(from: startedAt)
        guard let file, !file.isEmpty else { return date }
        var name = (file as NSString).deletingPathExtension
        if name.count > 28 { name = String(name.prefix(27)) + "…" }
        return "\(date) · \(name)"
    }

    /// Recorded prints that have a mesh, newest first, at most `limit`.
    static func from(_ attempts: [LedgerAttempt], limit: Int = 12) -> [BedMeshEarlier] {
        from(attempts.map { LedgerMeshEntry(attemptId: $0.attemptId, startedAt: $0.startedAt, bedMeshStatus: $0.bedMeshStatus,
                                            printerFile: $0.printerFile) }, limit: limit)
    }

    static func from(_ attempts: [LedgerMeshEntry], limit: Int = 12) -> [BedMeshEarlier] {
        attempts.filter { $0.bedMeshStatus == "captured" }
            .sorted { $0.startedAt > $1.startedAt }
            .prefix(limit)
            .map { BedMeshEarlier(attemptId: $0.attemptId, startedAt: $0.startedAt, file: $0.printerFile) }
    }
}


/// The bed mesh screen: Mainsail's bed mesh, on the phone. The surface in 3D or as a flat map, the measured points on it,
/// the five numbers and a sentence, tilt taken away on request, and the bed now compared with the bed when an earlier print
/// began. It only ever READS: nothing on this screen sends anything to the printer.
struct BedMeshScreen: View {
    let printerId: String
    let printerName: String
    @EnvironmentObject private var app: AppModel
    @State private var mesh: BedMesh?
    @State private var problem: String?
    @State private var loaded = false

    @State private var kind: BedMeshViewKind = .surface
    @State private var source: BedMeshSource = .smoothed
    @State private var showPoints = true
    @State private var removeTilt = false
    @State private var heightScale = 1.0
    @State private var picked: BedPoint?
    @State private var earlierList: [BedMeshEarlier]?
    @State private var comparing: BedMeshEarlier?
    @State private var earlierMesh: BedMesh?
    @State private var compareProblem: String?
    @State private var lookingUp = false
    @State private var choosing = false
    @State private var shown: (key: String, display: BedMeshDisplay)?
    /// The previous display, kept on screen while the next is worked out, so changing an option never blanks the picture.
    @State private var lastShown: BedMeshDisplay?

    @Environment(\.verticalSizeClass) private var vertical

    init(printerId: String, printerName: String) {
        self.printerId = printerId
        self.printerName = printerName
        let known = Self.opening(for: printerId)
        _mesh = State(initialValue: known)
        _loaded = State(initialValue: known != nil)
    }

    /// What the sheet shows the moment it opens: the mesh this app already has for the printer, if any.
    static func opening(for printerId: String) -> BedMesh? { BedMeshMemo.last[printerId] }

    /// What the display depends on. When it changes, `shown` is worked out again OFF the main thread: tilt removal, the
    /// statistics and, when comparing, resampling an earlier mesh onto today's grid are each a pass over ~31,000 heights,
    /// and they used to run inside `body` (hundreds of milliseconds on opening and on Compare).
    private var displayKey: String? {
        guard let mesh, mesh.isUsable else { return nil }
        return "\(mesh.contentKey)|\(source.rawValue)|\(removeTilt)|\(earlierMesh?.contentKey ?? "-")|\(comparing?.attemptId ?? "-")"
    }

    private func display(for mesh: BedMesh) -> BedMeshDisplay? {
        guard let shown, shown.key == displayKey else { return lastShown }
        return shown.display
    }

    private func workOutDisplay() async {
        guard let key = displayKey, let mesh else { return }
        let (src, tilt, earlier) = (source, removeTilt, earlierMesh)
        let name = comparing.map { "the start of the print on \($0.title)" }
        let made = await Task.detached(priority: .userInitiated) {
            BedMeshDisplay.make(current: mesh, source: src, removeTilt: tilt, earlier: earlier, earlierName: name)
        }.value
        guard !Task.isCancelled, key == displayKey else { return }
        shown = made.map { (key, $0) }
        lastShown = made
    }

    var body: some View {
        Group {
            if !loaded {
                ProgressView().tint(Theme.mark).frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if let mesh, mesh.isUsable, let shown = display(for: mesh) {
                if vertical == .compact {
                    // Sideways: the picture takes the left, the controls and numbers sit beside it.
                    HStack(alignment: .top, spacing: 12) {
                        visual(mesh, shown)
                        ScrollView { VStack(spacing: 12) { controls(mesh, shown); BedMeshStatsCard(display: shown); notes(mesh) } }
                            .frame(maxWidth: 340)
                    }
                    .padding(Theme.pad)
                } else {
                    // Upright: the picture on top at a fixed share of the height, everything else scrolls under it. The picture is
                    // NOT inside the scroll view: one finger turns the 3D surface, and a scroll view would take that finger.
                    GeometryReader { g in
                        VStack(spacing: 10) {
                            visual(mesh, shown).frame(height: max(g.size.height * 0.5, 240))
                            ScrollView {
                                VStack(spacing: 12) { controls(mesh, shown); BedMeshStatsCard(display: shown); notes(mesh) }
                            }
                            .accessibilityIdentifier("bedMeshControlsScroll")
                        }
                    }
                    .padding(Theme.pad)
                }
            } else if let mesh, mesh.isUsable {
                // The display is being worked out off the main thread; it takes a moment the first time only.
                ProgressView().tint(Theme.mark).frame(maxWidth: .infinity, maxHeight: .infinity)
                    .accessibilityIdentifier("bedMeshPreparing")
            } else {
                ScrollView {
                    MessageCard(icon: .layers, title: "No bed mesh",
                                message: problem ?? "\(printerName) hasn't measured its bed, so there is nothing to show yet.")
                        .accessibilityIdentifier("bedMeshNone")
                        .padding(Theme.pad)
                }
            }
        }
        .ppScreen()
        .navigationTitle("Bed")
        .navigationBarTitleDisplayMode(.inline)
        .task {
            defer { loaded = true }
            guard let h = app.hub else { problem = "Connect your Mac first."; return }
            do {
                let m = try await h.bedMesh(printerId: printerId)
                mesh = m; problem = nil
                BedMeshMemo.last[printerId] = m
            }
            catch {
                // A refresh that fails keeps the mesh already on screen; with nothing on screen, say why.
                if mesh == nil { problem = (error as? HubError)?.message ?? error.localizedDescription }
            }
        }
        .task(id: displayKey) { await workOutDisplay() }
        .onChange(of: source) { picked = nil }
        .onChange(of: removeTilt) { picked = nil }
    }

    // MARK: The picture

    @ViewBuilder private func visual(_ mesh: BedMesh, _ shown: BedMeshDisplay) -> some View {
        VStack(spacing: 8) {
            AppSegmentedPicker("View", selection: $kind) {
                ForEach(BedMeshViewKind.allCases) { Text($0.title).tag($0) }
            }
            .accessibilityIdentifier("bedMeshViewPicker")
            Card(padding: kind == .surface ? 0 : 10) {
                switch kind {
                case .surface:
                    BedMeshSceneView(mesh: shown.mesh, points: showPoints ? shown.points : [], heightScale: heightScale,
                                     key: "\(BedMeshPreviewLogic.cacheKey(shown.mesh))|\(showPoints ? shown.points.count : 0)")
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .frame(minHeight: 200)
                        .accessibilityElement()
                        .accessibilityLabel("A 3D view of the bed's flatness. Drag to turn it, pinch to zoom, two fingers to move it, double tap to reset.")
                        .accessibilityIdentifier("bedMeshScene")
                case .map:
                    VStack(spacing: 6) {
                        BedMeshMap(display: shown, showPoints: showPoints,
                                   measuredSurface: source == .probed && mesh.probedMesh != nil, picked: $picked)
                        Text(picked.map { BedMeshMapGeometry.readout($0, measured: source == .probed && mesh.probedMesh != nil,
                                                                    difference: shown.isDifference) }
                             ?? "Tap the map for the height at any point.")
                            .font(.ppCaptionSemi.monospacedDigit()).foregroundStyle(Theme.text)
                            .accessibilityIdentifier("bedMeshPickReadout")
                    }
                }
            }
            .frame(maxHeight: .infinity)
            BedMeshScaleBar(stats: shown.stats, difference: shown.isDifference)
        }
    }

    // MARK: The controls

    private func controls(_ mesh: BedMesh, _ shown: BedMeshDisplay) -> some View {
        Card {
            VStack(alignment: .leading, spacing: 10) {
                if mesh.probedMesh != nil {
                    AppSegmentedPicker("Surface", selection: $source) {
                        ForEach(BedMeshSource.allCases) { Text($0.title).tag($0) }
                    }
                    .accessibilityIdentifier("bedMeshSourcePicker")
                    Text(source == .smoothed
                         ? "Smoothed: the printer's surface between the \(mesh.probedPoints.count) points it measured (\(mesh.cols) × \(mesh.rows))."
                         : "Probed only: just the \(mesh.probedPoints.count) points the probe touched (\(mesh.probedMesh?.cols ?? 0) × \(mesh.probedMesh?.rows ?? 0)).")
                        .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    Toggle("Show the measured points", isOn: $showPoints)
                        .font(.ppBody).disabled(shown.isDifference)
                        .accessibilityIdentifier("bedMeshShowPoints")
                    if shown.isDifference {
                        Text("Measured points are not drawn while comparing: the picture is the change between two surfaces.")
                            .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }
                }
                Toggle("Remove tilt", isOn: $removeTilt).font(.ppBody)
                    .accessibilityIdentifier("bedMeshRemoveTilt")
                Text("Takes away the bed's overall lean (the best-fit flat plane) to show its own shape: bowls, ridges, a low corner.")
                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                if kind == .surface {
                    VStack(alignment: .leading, spacing: 2) {
                        HStack {
                            Text("Height scale").font(.ppBody)
                            Spacer()
                            Text(heightWords(shown.mesh)).font(.ppCaption.monospacedDigit()).foregroundStyle(Theme.muted)
                        }
                        Slider(value: $heightScale, in: 0.25...4).tint(Theme.mark)
                            .accessibilityIdentifier("bedMeshHeightScale")
                    }
                }
                compare(mesh)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    /// "Heights drawn 240× real": the exaggeration the picture is using, so the slider's effect has a number.
    private func heightWords(_ m: BedMesh) -> String {
        let x = BedMeshScene.dimensions(for: m).exaggeration * heightScale
        return x >= 10 ? String(format: "heights drawn %.0f× real", x) : String(format: "heights drawn %.1f× real", x)
    }

    /// "Compare with an earlier print's bed". The list of prints is asked for only when this is tapped, never on opening the
    /// screen: the hub's print list carries every print's full record (measured: 50 MB for the SV08 Max's 34 prints, almost all
    /// of it finish-time predictions), so even read with the four-key `ledgerMeshIndex` it is not free.
    @ViewBuilder private func compare(_ mesh: BedMesh) -> some View {
        HStack {
            Button {
                Task { await chooseEarlier() }
            } label: {
                HStack(spacing: 6) {
                    if lookingUp { ProgressView().controlSize(.small) }
                    Label(lookingUp ? "Looking up earlier prints…"
                                    : (comparing.map { "Comparing with \($0.title)" } ?? "Compare with an earlier print's bed"),
                          systemImage: "square.split.2x1")
                        .font(.ppCaptionSemi).lineLimit(2).multilineTextAlignment(.leading)
                }
            }
            .disabled(lookingUp || app.hub == nil)
            .accessibilityIdentifier("bedMeshCompareMenu")
            Spacer()
            if comparing != nil {
                Button("Stop") { comparing = nil; earlierMesh = nil; compareProblem = nil; picked = nil }
                    .font(.ppCaptionSemi).accessibilityIdentifier("bedMeshStopCompare")
            }
        }
        .confirmationDialog("Compare with the bed when this print began", isPresented: $choosing, titleVisibility: .visible) {
            ForEach(earlierList ?? []) { e in
                Button(e.title) { Task { await startComparing(e) } }
            }
            Button("Cancel", role: .cancel) {}
        }
        if let compareProblem {
            Text(compareProblem).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("bedMeshCompareProblem")
        }
    }

    private func chooseEarlier() async {
        guard let h = app.hub else { return }
        compareProblem = nil
        if earlierList == nil {
            lookingUp = true
            defer { lookingUp = false }
            do { earlierList = BedMeshEarlier.from(try await h.ledgerMeshIndex(printerId: printerId)) }
            catch { compareProblem = "The hub couldn't list this printer's earlier prints just now."; return }
        }
        if earlierList?.isEmpty ?? true {
            compareProblem = "No earlier meshes are recorded for this printer to compare with."
        } else {
            choosing = true
        }
    }

    private func startComparing(_ e: BedMeshEarlier) async {
        guard let h = app.hub else { return }
        compareProblem = nil; picked = nil
        do {
            let rec = try await h.ledgerBedMesh(attemptId: e.attemptId)
            guard rec.state == .captured, let m = rec.mesh, let current = mesh else {
                compareProblem = "The bed for that print couldn't be loaded."; return
            }
            // The check is the whole comparison (resampling one mesh onto the other), so it runs off the main thread too.
            let (src, tilt) = (source, removeTilt)
            let comparable = await Task.detached(priority: .userInitiated) {
                BedMeshDisplay.make(current: current, source: src, removeTilt: tilt, earlier: m) != nil
            }.value
            guard comparable else {
                compareProblem = "That print's mesh covers a different part of the bed from today's, so there is nothing to compare."
                return
            }
            if BedMeshPreviewLogic.cacheKey(m) == BedMeshPreviewLogic.cacheKey(current) {
                compareProblem = "That is the same measurement the printer holds now, so every point shows no change."
            }
            comparing = e; earlierMesh = m
        } catch {
            compareProblem = "The bed for that print couldn't be loaded."
        }
    }

    private func notes(_ mesh: BedMesh) -> some View {
        Card {
            VStack(alignment: .leading, spacing: 6) {
                Text(mesh.summary).font(.ppBody).foregroundStyle(Theme.text)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("bedMeshSummary")
                // Height is exaggerated to make the shape readable, exactly as Mainsail and
                // Fluidd do. Said out loud, because a picture that silently lies about
                // scale is worse than no picture.
                Text("The 3D height is exaggerated so the shape is visible. The millimetres are real.")
                    .font(.ppCaption).foregroundStyle(Theme.muted)
                if let p = mesh.profileName {
                    Text("Profile: \(p)").font(.ppCaption).foregroundStyle(Theme.muted)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}
