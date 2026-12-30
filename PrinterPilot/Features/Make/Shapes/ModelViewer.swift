import SwiftUI
import SceneKit
import UIKit

/// THE 3D VIEW OF A DESIGN: the live preview on the settings screen and the pictures on the shape picker.
///
/// What a CAD viewer does that a plain scene view does not, and this does:
///  * smooth shading across a curved surface and a crisp line along every real edge (`STLMesh`);
///  * a turntable camera, so the model stays upright however it is dragged, with Front, Top, Right and Isometric views
///    one tap away and an animated way home;
///  * a grid that is in millimetres, a soft shadow, and an optional bounding box with its three measurements;
///  * a wireframe toggle, to see how the surface is built.
///
/// The hub's STL is read with our own reader instead of Model I/O, which the Library preview still uses: Model I/O shades an
/// STL flat. Nothing here touches the network, so every part of it is testable on its own.

enum ModelStyle {
    static let surface = UIColor(red: 0.47, green: 0.62, blue: 0.80, alpha: 1)
    static let edge = UIColor(red: 0.10, green: 0.17, blue: 0.27, alpha: 1)
    static let bounds = UIColor(red: 1.0, green: 0.42, blue: 0.63, alpha: 1)
}

/// The scene-space position of a hub (CAD) point: hub X is X, hub Z (up) is Y, and hub Y (away from you) is -Z, so the
/// "front" of a part, the side facing you in the hub's words, faces a camera on the +Z side.
@inline(__always) func sceneSpace(_ p: SIMD3<Float>) -> SCNVector3 { SCNVector3(p.x, p.z, -p.y) }

enum ViewPreset: String, CaseIterable, Identifiable {
    case isometric, front, top, right
    var id: String { rawValue }
    var title: String {
        switch self { case .isometric: return "Isometric"; case .front: return "Front"; case .top: return "Top"; case .right: return "Right" }
    }
    /// Direction from the model to the camera, in scene space.
    var direction: SIMD3<Float> {
        switch self {
        case .isometric: return simd_normalize(SIMD3(0.75, 0.62, 1.0))
        case .front: return simd_normalize(SIMD3(0, 0.10, 1))
        case .top: return simd_normalize(SIMD3(0, 1, 0.012))
        case .right: return simd_normalize(SIMD3(1, 0.10, 0))
        }
    }
}

/// Builds the nodes of a model and its surroundings. Static and free of any view, so a test can build a scene and look at it.
enum ModelSceneBuilder {
    /// The model as one node resting on y = 0 and centred on x and z, plus its sharp edges, plus its size in hub order.
    struct Built {
        let root: SCNNode
        let surface: SCNNode
        let edges: SCNNode?
        let size: SIMD3<Float>          // width (X), depth (Y), height (Z) in millimetres
    }

    /// How a mesh is moved to sit centred on the grid: its middle across and back, its lowest point. Subtract it from a hub
    /// point to get the point on screen (`sceneSpace(p - shift)`).
    static func shift(of mesh: STLMesh) -> SIMD3<Float> { SIMD3(mesh.center.x, mesh.center.y, mesh.minimum.z) }

    /// `shift` nil centres the mesh on itself; a given one places it in ANOTHER mesh's frame (the edited step over the design).
    static func build(_ mesh: STLMesh, withEdges: Bool, shift given: SIMD3<Float>? = nil) -> Built {
        var verts: [SCNVector3] = [], norms: [SCNVector3] = []
        verts.reserveCapacity(mesh.positions.count); norms.reserveCapacity(mesh.positions.count)
        let shift = given ?? Self.shift(of: mesh)                        // centre on x and y, rest on z = 0
        for (p, n) in zip(mesh.positions, mesh.normals) {
            verts.append(sceneSpace(p - shift))
            norms.append(sceneSpace(n))                                  // a direction: the same axis change, no shift
        }
        let indices = (0..<Int32(verts.count)).map { $0 }
        let geometry = SCNGeometry(sources: [SCNGeometrySource(vertices: verts), SCNGeometrySource(normals: norms)],
                                   elements: [SCNGeometryElement(indices: indices, primitiveType: .triangles)])
        let material = SCNMaterial()
        material.lightingModel = .physicallyBased
        material.diffuse.contents = ModelStyle.surface
        material.metalness.contents = 0.08
        material.roughness.contents = 0.52
        material.isDoubleSided = false
        geometry.materials = [material]
        let surface = SCNNode(geometry: geometry)
        surface.name = "surface"
        surface.castsShadow = true

        let root = SCNNode()
        root.name = "model"
        root.addChildNode(surface)

        var edgeNode: SCNNode?
        if withEdges, !mesh.featureEdges.isEmpty {
            var ev: [SCNVector3] = []
            for (a, b) in mesh.featureEdges { ev.append(sceneSpace(a - shift)); ev.append(sceneSpace(b - shift)) }
            let ei = (0..<Int32(ev.count)).map { $0 }
            let g = SCNGeometry(sources: [SCNGeometrySource(vertices: ev)],
                                elements: [SCNGeometryElement(indices: ei, primitiveType: .line)])
            let m = SCNMaterial()
            m.lightingModel = .constant
            m.diffuse.contents = ModelStyle.edge
            m.writesToDepthBuffer = false
            g.materials = [m]
            let n = SCNNode(geometry: g)
            n.name = "edges"
            n.renderingOrder = 5
            // Lines drawn exactly on the surface fight it for the depth buffer; a hair larger than the surface wins.
            let grow: Float = 1.004
            n.scale = SCNVector3(grow, grow, grow)
            n.position = SCNVector3(0, (mesh.size.z * 0.5 + mesh.minimum.z - shift.z) * (1 - grow), 0)
            root.addChildNode(n)
            edgeNode = n
        }
        return Built(root: root, surface: surface, edges: edgeNode, size: mesh.size)
    }

    /// A wire box round the model, in the colour of the app's accent.
    static func boundsNode(size: SIMD3<Float>) -> SCNNode {
        let w = size.x / 2, d = size.y / 2, h = size.z
        let corners: [SCNVector3] = [
            SCNVector3(-w, 0, -d), SCNVector3(w, 0, -d), SCNVector3(w, 0, d), SCNVector3(-w, 0, d),
            SCNVector3(-w, h, -d), SCNVector3(w, h, -d), SCNVector3(w, h, d), SCNVector3(-w, h, d)]
        let pairs: [(Int, Int)] = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)]
        var v: [SCNVector3] = []
        for (a, b) in pairs { v.append(corners[a]); v.append(corners[b]) }
        let g = SCNGeometry(sources: [SCNGeometrySource(vertices: v)],
                            elements: [SCNGeometryElement(indices: (0..<Int32(v.count)).map { $0 }, primitiveType: .line)])
        let m = SCNMaterial()
        m.lightingModel = .constant
        m.diffuse.contents = ModelStyle.bounds
        g.materials = [m]
        let n = SCNNode(geometry: g)
        n.name = "bounds"
        n.renderingOrder = 6
        return n
    }

    /// A grid in millimetres: a thin line every 10, a firmer one every 50, fading out round the edge.
    static func gridImage() -> UIImage {
        let cells = 5, px = 640
        let r = UIGraphicsImageRenderer(size: CGSize(width: px, height: px))
        return r.image { ctx in
            let g = ctx.cgContext
            let step = CGFloat(px) / CGFloat(cells)
            g.setStrokeColor(UIColor(white: 0.45, alpha: 0.38).cgColor)
            g.setLineWidth(2)
            for i in 0...cells {
                let p = CGFloat(i) * step
                g.move(to: CGPoint(x: p, y: 0)); g.addLine(to: CGPoint(x: p, y: CGFloat(px)))
                g.move(to: CGPoint(x: 0, y: p)); g.addLine(to: CGPoint(x: CGFloat(px), y: p))
            }
            g.strokePath()
            // the firm line sits on the tile edge, i.e. every 50 mm
            g.setStrokeColor(UIColor(white: 0.40, alpha: 0.70).cgColor)
            g.setLineWidth(3)
            g.stroke(CGRect(x: 0, y: 0, width: px, height: px))
        }
    }

    static func floorNode(extent: Float) -> SCNNode {
        let plane = SCNPlane(width: CGFloat(extent), height: CGFloat(extent))
        plane.cornerRadius = CGFloat(extent / 2)
        let m = SCNMaterial()
        m.lightingModel = .constant
        m.diffuse.contents = gridImage()
        m.diffuse.wrapS = .repeat; m.diffuse.wrapT = .repeat
        m.diffuse.contentsTransform = SCNMatrix4MakeScale(extent / 50, extent / 50, 1)
        m.isDoubleSided = true
        m.writesToDepthBuffer = false
        plane.materials = [m]
        let n = SCNNode(geometry: plane)
        n.name = "grid"
        n.eulerAngles.x = -.pi / 2
        n.position = SCNVector3(0, -0.02, 0)
        n.renderingOrder = -2

        // Under the grid, a plane that shows nothing but the shadow.
        let shadow = SCNPlane(width: CGFloat(extent), height: CGFloat(extent))
        let sm = SCNMaterial()
        sm.lightingModel = .shadowOnly
        shadow.materials = [sm]
        let s = SCNNode(geometry: shadow)
        s.name = "shadow"
        s.eulerAngles.x = -.pi / 2
        n.addChildNode(s)
        s.position = SCNVector3(0, 0, 0.02)              // in the grid's own (turned) frame, 0.02 mm above it
        return n
    }

    static func lights(around radius: Float) -> [SCNNode] {
        let ambient = SCNNode(); ambient.light = SCNLight(); ambient.light?.type = .ambient
        ambient.light?.intensity = 380
        ambient.light?.color = UIColor(white: 0.97, alpha: 1)

        let key = SCNNode(); let k = SCNLight(); k.type = .directional; k.intensity = 1300
        k.castsShadow = true; k.shadowRadius = 6; k.shadowSampleCount = 8
        k.shadowColor = UIColor(white: 0, alpha: 0.28); k.shadowMapSize = CGSize(width: 1024, height: 1024)
        k.automaticallyAdjustsShadowProjection = true
        key.light = k
        key.eulerAngles = SCNVector3(-0.95, 0.65, 0)                       // from the front-right and above

        let fill = SCNNode(); let f = SCNLight(); f.type = .directional; f.intensity = 380
        f.color = UIColor(red: 0.86, green: 0.92, blue: 1, alpha: 1)
        fill.light = f
        fill.eulerAngles = SCNVector3(-0.35, -2.2, 0)                      // from the back-left, cooler and softer
        return [ambient, key, fill]
    }

    static func environment() -> UIImage {
        let r = UIGraphicsImageRenderer(size: CGSize(width: 64, height: 128))
        return r.image { ctx in
            let colors = [UIColor(white: 1.0, alpha: 1).cgColor, UIColor(red: 0.80, green: 0.86, blue: 0.93, alpha: 1).cgColor,
                          UIColor(white: 0.45, alpha: 1).cgColor] as CFArray
            let grad = CGGradient(colorsSpace: CGColorSpaceCreateDeviceRGB(), colors: colors, locations: [0, 0.55, 1])!
            ctx.cgContext.drawLinearGradient(grad, start: .zero, end: CGPoint(x: 0, y: 128), options: [])
        }
    }
}

// MARK: - The controller behind the view

/// Owns the scene and the camera, and is what a screen talks to: "show this mesh", "go back to the start", "show the front".
@MainActor
final class ModelViewerController: ObservableObject {
    let scene = SCNScene()
    let cameraNode = SCNNode()
    private let content = SCNNode()
    private var model: ModelSceneBuilder.Built?
    private var boundsNode: SCNNode?
    private var floor: SCNNode?
    private var lightNodes: [SCNNode] = []
    weak var view: SCNView?

    /// Width, depth, height of what is on screen, in millimetres.
    @Published private(set) var size: SIMD3<Float>?
    @Published var showBounds = false { didSet { boundsNode?.isHidden = !showBounds } }
    @Published var wireframe = false { didSet { applyWireframe() } }
    @Published private(set) var preset: ViewPreset = .isometric
    /// How many times a mesh has been shown. A test reads it; nothing else cares.
    private(set) var meshesShown = 0

    // MARK: Handles and the highlighted step (CadHandles.swift)

    /// The hub point drawn at the centre of the grid: what was subtracted from the mesh on screen. nil before the first mesh.
    private(set) var hubShift: SIMD3<Float>?
    private var handleNode: SCNNode?
    private var highlightNode: SCNNode?
    /// The placement the handles are drawn at, nil when there are none.
    @Published private(set) var handles: CadPlacement?
    /// Told when a finger moves a handle (`ModelViewerView`'s coordinator measures it).
    var onHandle: ((CadHandleEvent) -> Void)?
    /// Where each handle is on screen, in the view's points, refreshed as the camera moves: the accessibility elements and
    /// the UI tests use it to find a handle a finger can press.
    @Published private(set) var handleScreenPoints: [CadHandleKind: CGPoint] = [:]

    private var framedRadius: Float = 0

    init() {
        scene.background.contents = UIColor.clear
        scene.lightingEnvironment.contents = ModelSceneBuilder.environment()
        scene.lightingEnvironment.intensity = 0.7
        scene.rootNode.addChildNode(content)
        let cam = SCNCamera()
        cam.fieldOfView = 32
        cam.zNear = 0.5
        cam.zFar = 5000
        cam.wantsHDR = false
        cameraNode.camera = cam
        cameraNode.name = "camera"
        scene.rootNode.addChildNode(cameraNode)
        for l in ModelSceneBuilder.lights(around: 100) { scene.rootNode.addChildNode(l); lightNodes.append(l) }
        resetCamera(animated: false)
    }

    /// Replace what is on screen. The camera stays where the customer put it unless the model is a very different size
    /// (a hundred times bigger, say), in which case the view is reframed so it is not lost.
    @discardableResult
    func show(_ stl: Data) -> Bool {
        guard let mesh = STLMesh(binary: stl) else { return false }
        meshesShown += 1
        model?.root.removeFromParentNode()
        boundsNode?.removeFromParentNode()
        let built = ModelSceneBuilder.build(mesh, withEdges: !wireframe)
        content.addChildNode(built.root)
        model = built
        size = built.size
        let b = ModelSceneBuilder.boundsNode(size: built.size)
        b.isHidden = !showBounds
        content.addChildNode(b)
        boundsNode = b
        let radius = 0.5 * simd_length(built.size)
        updateFloor(for: radius)
        applyWireframe()
        let first = framedRadius == 0
        if first || radius > framedRadius * 3 || radius < framedRadius / 3 { frame(radius: radius, animated: !first) }
        hubShift = ModelSceneBuilder.shift(of: mesh)
        if let h = handles { placeHandles(h) }
        return true
    }

    func clear() {
        model?.root.removeFromParentNode(); boundsNode?.removeFromParentNode(); model = nil; boundsNode = nil; size = nil
        hubShift = nil
        handleNode?.removeFromParentNode(); handleNode = nil
        highlightNode?.removeFromParentNode(); highlightNode = nil
        handleScreenPoints = [:]
    }

    /// The scene point of a hub point, in the frame of the mesh on screen.
    func scenePoint(hub p: SIMD3<Double>) -> SCNVector3? {
        guard let s = hubShift else { return nil }
        return sceneSpace(SIMD3<Float>(Float(p.x), Float(p.y), Float(p.z)) - s)
    }

    /// The hub point of a scene point: the inverse of `scenePoint`.
    func hubPoint(scene v: SCNVector3) -> SIMD3<Double>? {
        guard let s = hubShift else { return nil }
        let h = SIMD3<Float>(v.x, -v.z, v.y) + s
        return SIMD3(Double(h.x), Double(h.y), Double(h.z))
    }

    /// Show handles at a step's placement, or take them away (nil). Redrawn in place on every call, so a value typed into a
    /// field moves the handle too.
    func setHandles(_ p: CadPlacement?) {
        if handles != p { handles = p }
        guard let p else {
            handleNode?.removeFromParentNode(); handleNode = nil; handleScreenPoints = [:]
            return
        }
        placeHandles(p)
    }

    /// The handles' size follows the model's, so they are rebuilt when the model is very different in size or gains a ring.
    private var handleBuiltFor: (size: Float, turns: Bool)?

    private func placeHandles(_ p: CadPlacement) {
        guard let at = scenePoint(hub: p.at) else { return }
        let s = CadHandleNodes.size(forRadius: max(framedRadius, 5))
        let turns = p.rotateZ != nil
        if handleNode == nil || handleBuiltFor?.size != s || handleBuiltFor?.turns != turns {
            handleNode?.removeFromParentNode()
            let n = CadHandleNodes.build(size: s, turns: turns)
            content.addChildNode(n)
            handleNode = n
            handleBuiltFor = (s, turns)
        }
        handleNode?.position = at
        // A turn about the hub's upright (Z) is a turn about the scene's upright (Y): the axis change is a proper rotation.
        handleNode?.eulerAngles = SCNVector3(0, Float((p.rotateZ ?? 0) * .pi / 180), 0)
        refreshHandleScreenPoints()
    }

    /// The edited step's own shape, drawn over the whole design in the design's frame (nil takes it away).
    func setHighlight(_ stl: Data?) {
        highlightNode?.removeFromParentNode(); highlightNode = nil
        guard let stl, let mesh = STLMesh(binary: stl), let shift = hubShift else { return }
        let built = ModelSceneBuilder.build(mesh, withEdges: false, shift: shift)
        guard let g = built.surface.geometry else { return }
        let n = SCNNode(geometry: CadHandleNodes.highlight(g))
        n.name = "highlight"
        n.renderingOrder = 250
        content.addChildNode(n)
        highlightNode = n
    }

    var hasHighlight: Bool { highlightNode != nil }
    var handleNodeForTests: SCNNode? { handleNode }

    /// Where the handles are on screen now. Only published when a point moved by more than a point, so a camera at rest
    /// redraws nothing.
    func refreshHandleScreenPoints() {
        guard let v = view, let root = handleNode, v.bounds.width > 0 else {
            if !handleScreenPoints.isEmpty { handleScreenPoints = [:] }
            return
        }
        var out: [CadHandleKind: CGPoint] = [:]
        let s = handleBuiltFor?.size ?? 10
        // Offsets from the handles' centre, unturned: the disc's middle, high on the arrow, and the front of the ring (the
        // side facing the usual camera), which is the part of the ring a finger reaches for.
        let offsets: [CadHandleKind: SCNVector3] = [.slide: SCNVector3(0, 0, 0), .lift: SCNVector3(0, s * 0.85, 0),
                                                    .turn: SCNVector3(0, 0, s * 0.7)]
        let c = root.convertPosition(SCNVector3(0, 0, 0), to: nil)
        for (k, o) in offsets where k != .turn || handleBuiltFor?.turns == true {
            let p = v.projectPoint(SCNVector3(c.x + o.x, c.y + o.y, c.z + o.z))
            out[k] = CGPoint(x: CGFloat(p.x), y: CGFloat(p.y))
        }
        let moved = out.count != handleScreenPoints.count || out.contains { k, p in
            guard let q = handleScreenPoints[k] else { return true }
            return abs(p.x - q.x) > 1 || abs(p.y - q.y) > 1
        }
        if moved { handleScreenPoints = out }
    }

    /// Which handle is under a point of the view, if any.
    func handle(at point: CGPoint) -> CadHandleKind? {
        guard let v = view, let root = handleNode else { return nil }
        let hits = v.hitTest(point, options: [.rootNode: root, .searchMode: SCNHitTestSearchMode.all.rawValue,
                                             .ignoreHiddenNodes: true, .boundingBoxOnly: false])
        // Order of preference when two overlap: the arrow and the ring are thinner, so they win over the disc.
        let kinds = Set(hits.compactMap { CadHandleNodes.kind(of: $0.node) })
        for k in [CadHandleKind.lift, .turn, .slide] where kinds.contains(k) { return k }
        return nil
    }

    // MARK: Camera

    var target: SCNVector3 { SCNVector3(0, (size?.z ?? 0) / 2, 0) }

    private func distance(for radius: Float) -> Float {
        let fov = Float(cameraNode.camera?.fieldOfView ?? 32) * .pi / 180
        return max(radius, 5) / tan(fov / 2) * 1.12
    }

    func frame(radius: Float, animated: Bool) {
        framedRadius = max(radius, 5)
        resetCamera(animated: animated)
    }

    func resetCamera(animated: Bool = true) { moveCamera(to: .isometric, animated: animated) }

    func setPreset(_ p: ViewPreset, animated: Bool = true) { moveCamera(to: p, animated: animated) }

    private func moveCamera(to p: ViewPreset, animated: Bool) {
        preset = p
        let t = target
        let d = distance(for: framedRadius == 0 ? 40 : framedRadius)
        let dir = p.direction
        let pos = SCNVector3(t.x + dir.x * d, t.y + dir.y * d, t.z + dir.z * d)
        let go = {
            self.cameraNode.position = pos
            self.cameraNode.look(at: t, up: SCNVector3(0, 1, 0), localFront: SCNVector3(0, 0, -1))
            self.cameraNode.camera?.zFar = Double(d * 12 + 500)
        }
        if animated {
            SCNTransaction.begin(); SCNTransaction.animationDuration = 0.45
            SCNTransaction.animationTimingFunction = CAMediaTimingFunction(name: .easeInEaseOut)
            go(); SCNTransaction.commit()
        } else { go() }
        if let c = view?.defaultCameraController { c.target = t }
    }

    private func updateFloor(for radius: Float) {
        floor?.removeFromParentNode()
        // 50 mm tiles, so the extent is a whole number of them; wide enough that the model never overhangs the grid.
        let extent = max(150, (radius * 2 * 2.4 / 50).rounded(.up) * 50)
        let f = ModelSceneBuilder.floorNode(extent: extent)
        content.addChildNode(f)
        floor = f
    }

    private func applyWireframe() {
        guard let m = model else { return }
        let mat = m.surface.geometry?.firstMaterial
        mat?.fillMode = wireframe ? .lines : .fill
        mat?.diffuse.contents = wireframe ? ModelStyle.edge.withAlphaComponent(0.9) : ModelStyle.surface
        m.edges?.isHidden = wireframe
    }

    /// A picture of what is on screen, for tests and for sharing.
    func snapshot(size: CGSize) -> UIImage? {
        guard let device = MTLCreateSystemDefaultDevice() else { return nil }
        let r = SCNRenderer(device: device, options: nil)
        r.scene = scene
        r.pointOfView = cameraNode
        return r.snapshot(atTime: 0, with: size, antialiasingMode: .multisampling4X)
    }
}

// MARK: - SwiftUI

struct ModelViewerView: UIViewRepresentable {
    @ObservedObject var controller: ModelViewerController

    func makeUIView(context: Context) -> SCNView {
        let v = SCNView()
        v.scene = controller.scene
        v.pointOfView = controller.cameraNode
        v.backgroundColor = .clear
        v.antialiasingMode = .multisampling4X
        v.allowsCameraControl = true
        v.autoenablesDefaultLighting = false
        v.isJitteringEnabled = true
        v.preferredFramesPerSecond = 60
        let c = v.defaultCameraController
        c.interactionMode = .orbitTurntable
        c.inertiaEnabled = true
        c.maximumVerticalAngle = 89
        c.minimumVerticalAngle = -5
        c.target = controller.target
        controller.view = v
        // HANDLES FIRST, CAMERA OTHERWISE. A finger that comes down ON a handle drags the handle; anywhere else it turns the
        // model as before. The handle drag only accepts a touch that lands on a handle (`shouldReceive`), and the camera's
        // own drags are made to wait for it (`shouldBeRequiredToFailBy`), so there is no delay off the handles and no
        // tug-of-war on them.
        let k = context.coordinator
        k.controller = controller
        let drag = UIPanGestureRecognizer(target: k, action: #selector(Coordinator.drag(_:)))
        drag.maximumNumberOfTouches = 1
        drag.delegate = k
        v.addGestureRecognizer(drag)
        k.dragGesture = drag
        v.delegate = k
        return v
    }

    func updateUIView(_ v: SCNView, context: Context) {
        v.defaultCameraController.target = controller.target
        context.coordinator.controller = controller
    }

    func makeCoordinator() -> Coordinator { Coordinator() }

    final class Coordinator: NSObject, UIGestureRecognizerDelegate, SCNSceneRendererDelegate {
        weak var controller: ModelViewerController?
        weak var dragGesture: UIPanGestureRecognizer?
        private var kind: CadHandleKind?
        private var startHub: SIMD2<Double>?
        private var startAngle: Double = 0
        private var centreHub: SIMD2<Double> = .zero
        private var perMm = CGVector(dx: 0, dy: -1)
        private var lastTurn: Double = 0
        private var turned: Double = 0
        private var refreshQueued = false

        // MARK: Which touches are ours

        func gestureRecognizer(_ g: UIGestureRecognizer, shouldReceive touch: UITouch) -> Bool {
            guard g === dragGesture else { return true }
            return MainActor.assumeIsolated {
                guard let c = controller, c.handles != nil, let v = c.view else { return false }
                return c.handle(at: touch.location(in: v)) != nil
            }
        }

        func gestureRecognizer(_ g: UIGestureRecognizer, shouldBeRequiredToFailBy other: UIGestureRecognizer) -> Bool {
            g === dragGesture && other is UIPanGestureRecognizer && other !== dragGesture
        }

        func gestureRecognizer(_ g: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool { false }

        // MARK: The drag

        @objc func drag(_ g: UIPanGestureRecognizer) {
            MainActor.assumeIsolated { handleDrag(g) }
        }

        @MainActor private func handleDrag(_ g: UIPanGestureRecognizer) {
            guard let c = controller, let v = c.view, let place = c.handles else { return }
            let p = g.location(in: v)
            switch g.state {
            case .began:
                let start = CGPoint(x: p.x - g.translation(in: v).x, y: p.y - g.translation(in: v).y)
                guard let k = c.handle(at: start) ?? c.handle(at: p) else { kind = nil; return }
                kind = k
                centreHub = SIMD2(place.at.x, place.at.y)
                startHub = Self.onPlate(v, c, at: start, height: place.at.z)
                if let s = startHub { startAngle = CadHandleMath.angle(of: s, around: centreHub); lastTurn = startAngle }
                turned = 0
                perMm = Self.screenPerMm(v, c, at: place.at)
                c.onHandle?(.began(k))
            case .changed:
                guard let k = kind else { return }
                switch k {
                case .slide:
                    guard let s = startHub, let now = Self.onPlate(v, c, at: p, height: place.at.z) else { return }
                    c.onHandle?(.slid(now - s))
                case .lift:
                    c.onHandle?(.lifted(CadHandleMath.lift(translation: g.translation(in: v), perMm: perMm)))
                case .turn:
                    guard let now = Self.onPlate(v, c, at: p, height: place.at.z) else { return }
                    let a = CadHandleMath.angle(of: now, around: centreHub)
                    turned += CadHandleMath.delta(from: lastTurn, to: a)
                    lastTurn = a
                    c.onHandle?(.turned(turned))
                }
            default:
                if kind != nil { c.onHandle?(.ended) }
                kind = nil; startHub = nil
            }
        }

        /// Where a point of the view lands on the level plane at `height` (hub millimetres up), as plate x and y. nil when
        /// the camera looks along that plane, where a drag has no sensible meaning.
        @MainActor static func onPlate(_ v: SCNView, _ c: ModelViewerController, at p: CGPoint, height: Double) -> SIMD2<Double>? {
            guard let level = c.scenePoint(hub: SIMD3(0, 0, height))?.y else { return nil }
            let a = v.unprojectPoint(SCNVector3(Float(p.x), Float(p.y), 0))
            let b = v.unprojectPoint(SCNVector3(Float(p.x), Float(p.y), 1))
            let dy = b.y - a.y
            guard abs(dy) > 1e-5 else { return nil }
            let t = (level - a.y) / dy
            guard t > 0 else { return nil }
            let hit = SCNVector3(a.x + (b.x - a.x) * t, level, a.z + (b.z - a.z) * t)
            guard let h = c.hubPoint(scene: hit) else { return nil }
            return SIMD2(h.x, h.y)
        }

        /// How far one millimetre up moves on screen at a hub point, in points.
        @MainActor static func screenPerMm(_ v: SCNView, _ c: ModelViewerController, at hub: SIMD3<Double>) -> CGVector {
            guard let a = c.scenePoint(hub: hub), let b = c.scenePoint(hub: hub + SIMD3(0, 0, 1)) else { return CGVector(dx: 0, dy: -1) }
            let pa = v.projectPoint(a), pb = v.projectPoint(b)
            return CGVector(dx: CGFloat(pb.x - pa.x), dy: CGFloat(pb.y - pa.y))
        }

        // MARK: Keeping the handles' screen points current as the camera moves

        func renderer(_ r: SCNSceneRenderer, didRenderScene scene: SCNScene, atTime time: TimeInterval) {
            guard !refreshQueued else { return }
            refreshQueued = true
            DispatchQueue.main.async { [weak self] in
                self?.refreshQueued = false
                MainActor.assumeIsolated { self?.controller?.refreshHandleScreenPoints() }
            }
        }
    }
}

// MARK: - Thumbnails

/// A small picture of a shape, drawn from the same mesh and the same look as the full view.
@MainActor
enum ShapeThumbnailRenderer {
    static let pixels: CGFloat = 300

    static func image(stl: Data) -> UIImage? {
        guard let mesh = STLMesh(binary: stl), let device = MTLCreateSystemDefaultDevice() else { return nil }
        let scene = SCNScene()
        scene.background.contents = UIColor.clear
        scene.lightingEnvironment.contents = ModelSceneBuilder.environment()
        scene.lightingEnvironment.intensity = 0.9
        let built = ModelSceneBuilder.build(mesh, withEdges: true)
        scene.rootNode.addChildNode(built.root)
        for l in ModelSceneBuilder.lights(around: 100) { scene.rootNode.addChildNode(l) }
        let radius = max(0.5 * simd_length(built.size), 1)
        let cam = SCNNode(); cam.camera = SCNCamera()
        cam.camera?.fieldOfView = 30; cam.camera?.zNear = 0.1; cam.camera?.zFar = 100000
        let d = radius / tan(15 * .pi / 180) * 1.08
        let dir = ViewPreset.isometric.direction
        let t = SCNVector3(0, built.size.z / 2, 0)
        cam.position = SCNVector3(t.x + dir.x * d, t.y + dir.y * d, t.z + dir.z * d)
        cam.look(at: t, up: SCNVector3(0, 1, 0), localFront: SCNVector3(0, 0, -1))
        scene.rootNode.addChildNode(cam)
        let r = SCNRenderer(device: device, options: nil)
        r.scene = scene
        r.pointOfView = cam
        return r.snapshot(atTime: 0, with: CGSize(width: pixels, height: pixels), antialiasingMode: .multisampling4X)
    }
}
