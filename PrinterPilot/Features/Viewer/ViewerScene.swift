import SceneKit
import UIKit

/// Building the scene the viewer shows: the model standing on a build plate drawn at true scale.
///
/// Axes. The file is Z up (millimetres, as slicers use). SceneKit is Y up, so the model is stood upright, its footprint
/// is centred on the plate, and its lowest point rests ON the plate's top surface (y = 0). The plate lies in X/Z with
/// the printer's FRONT toward +Z, where the default camera looks from.
///
/// What is measured and what is drawn for orientation only. MEASURED: the plate's width and depth, the model's size and
/// colours. NOT MEASURED, drawn as a convention: the plate's thickness, its surface texture, and the small tab on the
/// front edge that says which way is front.
enum ViewerScene {
    struct Built {
        let scene: SCNScene
        let cameraNode: SCNNode
        let plateNode: SCNNode?
        /// One entry per part of the model, nil where the part's geometry was unusable and was left out.
        let partNodes: [SCNNode?]
        /// Radius of a sphere holding the plate (when there is one) and the model, for framing the camera.
        let radius: Float
        let extent: ModelExtent?
        /// Where double-tap returns to, when it is not the default framing of `radius` (the layer preview frames the
        /// PRINT, which is far smaller than the plate it stands on).
        var home: ViewerCamera? = nil
    }

    static let plateThickness: CGFloat = 4

    /// `meshes`: the parts already smooth-shaded off the main thread (`MeshShading`), one per part and nil where the part was
    /// unusable. Without them the parts are shaded here, which is fine for a small model and a stall for a big one.
    static func build(model: ModelPreview3MF, plate: PlateSpec?, fit: ModelFit, colours: [String?],
                      meshes: [ShadedMesh?]? = nil, layout: PlateLayout? = nil) -> Built {
        let scene = SCNScene()
        let extent = ModelExtent.of(model)

        // The model, upright, centred on the plate, resting on its top surface.
        let holder = SCNNode()
        holder.eulerAngles.x = -.pi / 2
        var partNodes: [SCNNode?] = []
        for (i, part) in model.parts.enumerated() {
            let geometry: SCNGeometry?
            if let meshes { geometry = (i < meshes.count ? meshes[i] : nil).map { ColouredModelScene.geometry(shaded: $0, colour: part.colour) } }
            else { geometry = ColouredModelScene.geometry(for: part) }
            if let g = geometry {
                let n = SCNNode(geometry: g)
                holder.addChildNode(n)
                partNodes.append(n)
            } else {
                partNodes.append(nil)
            }
        }
        if let e = extent {
            // rotated (x, y, z) -> (x, z, -y); the footprint centre (cx, cy) and lowest point minZ land on the origin.
            holder.position = SCNVector3(Float(-e.centreX), Float(-e.minZ), Float(e.centreY))
        }
        if let layout, layout.drawsCopies {
            // EVERY COPY, IN ITS PLACE: one node per copy, each a clone of the same model (a clone shares the geometry and the
            // materials, so sixteen wyverns cost the memory of one and a recolour reaches all of them).
            let bed = plate.map { (width: $0.width, depth: $0.depth) }
            let mid = PlateScenePlacement.middle(of: layout.instances)
            var usedOriginal = false
            for inst in layout.instances {
                let body: SCNNode
                if inst.skipped { body = holder.clone(); greyOut(body) }
                else if !usedOriginal { body = holder; usedOriginal = true }
                else { body = holder.clone() }
                let wrap = SCNNode()
                wrap.name = inst.skipped ? "copy-skipped" : "copy"
                let p = PlateScenePlacement.position(of: inst, bed: bed, centre: mid)
                wrap.position = SCNVector3(p.x, p.y, p.z)
                wrap.eulerAngles.y = Float(inst.rotationDeg * .pi / 180)
                let k = Float(inst.scale > 0 ? inst.scale : 1)
                wrap.scale = SCNVector3(k, k, k)
                wrap.addChildNode(body)
                scene.rootNode.addChildNode(wrap)
            }
        } else {
            // A part that fits only turned is DRAWN turned, so the picture agrees with the fit verdict.
            let turn = SCNNode()
            if fit == .fitsTurned { turn.eulerAngles.y = .pi / 2 }
            turn.addChildNode(holder)
            scene.rootNode.addChildNode(turn)
        }
        apply(colours: colours, to: partNodes)

        var plateNode: SCNNode?
        if let p = plate {
            let node = makePlate(p, tooBig: { if case .tooBig = fit { return true } else { return false } }())
            scene.rootNode.addChildNode(node)
            plateNode = node
        }

        addModelLights(to: scene)

        var radius: Float = 60
        if let e = extent {
            radius = max(radius, Float((e.width * e.width + e.depth * e.depth + e.height * e.height).squareRoot()) / 2)
            if let layout, layout.drawsCopies {
                let diagonal = (e.width * e.width + e.depth * e.depth + e.height * e.height).squareRoot()
                radius = max(radius, PlateScenePlacement.radius(of: layout.instances, bed: plate.map { (width: $0.width, depth: $0.depth) },
                                                          copyDiagonal: diagonal))
            }
        }
        if let p = plate {
            radius = max(radius, Float((p.width * p.width + p.depth * p.depth).squareRoot()) / 2)
        }

        let cam = makeCamera(radius: radius)
        addKeyAndFill(to: cam)
        scene.rootNode.addChildNode(cam)
        return Built(scene: scene, cameraNode: cam, plateNode: plateNode, partNodes: partNodes, radius: radius, extent: extent)
    }

    /// A copy that was cancelled mid-print: its own geometry (a copy shares the vertex data, so this is cheap) with a flat grey
    /// material, so it reads as "not printed" without hiding that it was planned.
    static func greyOut(_ node: SCNNode) {
        node.enumerateHierarchy { n, _ in
            guard let g = n.geometry?.copy() as? SCNGeometry else { return }
            let m = SCNMaterial()
            m.diffuse.contents = skippedGrey
            m.lightingModel = .blinn
            g.materials = [m]
            n.geometry = g
        }
    }

    static let skippedGrey = UIColor(white: 0.42, alpha: 1)

    /// A soft fill from every side and one key light from above-front, so no face goes black.
    static func addLights(to scene: SCNScene) {
        let ambient = SCNNode(); ambient.light = SCNLight(); ambient.light?.type = .ambient
        ambient.light?.intensity = 650; ambient.light?.color = UIColor(white: 1, alpha: 1)
        let key = SCNNode(); key.light = SCNLight(); key.light?.type = .directional; key.light?.intensity = 900
        key.eulerAngles = SCNVector3(-0.9, 0.5, 0)
        scene.rootNode.addChildNode(ambient); scene.rootNode.addChildNode(key)
    }

    /// THE MODEL'S LIGHTING (lighting is crucial). A soft ambient so no face goes black, and a key and a fill that are CHILDREN OF THE
    /// CAMERA, so the model is lit the same way from wherever the customer turns it (a light fixed in the world leaves the far side of a
    /// dragon in the dark). Key from above-left, a cooler fill from the right, a weak rim from behind to lift the silhouette off the
    /// plate. Intensities are SceneKit lumens; 1000 is "full".
    static func addModelLights(to scene: SCNScene) {
        let ambient = SCNNode(); ambient.light = SCNLight(); ambient.light?.type = .ambient
        ambient.light?.intensity = 420; ambient.light?.color = UIColor(white: 1, alpha: 1)
        scene.rootNode.addChildNode(ambient)
    }

    static func addKeyAndFill(to cam: SCNNode) {
        func directional(_ intensity: CGFloat, _ colour: UIColor, pitch: Float, yaw: Float) -> SCNNode {
            let n = SCNNode(); n.light = SCNLight(); n.light?.type = .directional
            n.light?.intensity = intensity; n.light?.color = colour
            n.eulerAngles = SCNVector3(pitch, yaw, 0)
            return n
        }
        cam.addChildNode(directional(950, UIColor(white: 1, alpha: 1), pitch: -0.75, yaw: -0.55))                      // key
        cam.addChildNode(directional(380, UIColor(red: 0.85, green: 0.9, blue: 1, alpha: 1), pitch: -0.2, yaw: 0.8))   // fill
        cam.addChildNode(directional(260, UIColor(white: 1, alpha: 1), pitch: -0.5, yaw: 2.6))                          // rim
    }

    static func makeCamera(radius: Float) -> SCNNode {
        let cam = SCNNode()
        cam.camera = SCNCamera()
        cam.camera?.fieldOfView = CGFloat(ViewerCamera.fieldOfView)
        cam.camera?.zNear = 1
        cam.camera?.zFar = Double(radius) * 40
        return cam
    }

    /// Recolour parts in place. nil leaves the part plain.
    static func apply(colours: [String?], to nodes: [SCNNode?]) {
        for (i, node) in nodes.enumerated() {
            guard let node, let m = node.geometry?.firstMaterial else { continue }
            let hex = i < colours.count ? colours[i] : nil
            m.diffuse.contents = ColouredModelScene.colour(hex: hex) ?? ColouredModelScene.plain
        }
    }

    // MARK: Plate

    static func makePlate(_ p: PlateSpec, tooBig: Bool) -> SCNNode {
        let root = SCNNode()
        root.name = "plate"
        let w = CGFloat(p.width), d = CGFloat(p.depth)

        let top = SCNMaterial()
        top.diffuse.contents = PlateTexture.image(width: p.width, depth: p.depth)
        top.lightingModel = .blinn
        top.specular.contents = UIColor(white: 0.25, alpha: 1)
        top.shininess = 0.2
        let side = SCNMaterial()
        side.diffuse.contents = UIColor(white: 0.10, alpha: 1)
        // SCNBox material order: front, right, back, left, top, bottom.
        let box = SCNBox(width: w, height: plateThickness, length: d, chamferRadius: 1.2)
        box.materials = [side, side, side, side, top, side]
        let slab = SCNNode(geometry: box)
        slab.position.y = -Float(plateThickness) / 2
        root.addChildNode(slab)

        // The front tab: orientation only, same material as the plate's edge.
        let tab = SCNBox(width: min(w * 0.18, 60), height: plateThickness * 0.6, length: 9, chamferRadius: 1)
        tab.materials = [side]
        let tabNode = SCNNode(geometry: tab)
        tabNode.position = SCNVector3(0, -Float(plateThickness) * 0.7, Float(d / 2) + 4)
        root.addChildNode(tabNode)

        // A model that does not fit gets a red rim you cannot miss.
        if tooBig {
            let red = SCNMaterial()
            red.diffuse.contents = UIColor(red: 0.9, green: 0.15, blue: 0.15, alpha: 1)
            red.emission.contents = UIColor(red: 0.9, green: 0.15, blue: 0.15, alpha: 1)
            // Drawn over the model: a part wider than the bed covers the very edge that says so, and the rim must not
            // be the thing it hides.
            red.readsFromDepthBuffer = false
            red.writesToDepthBuffer = false
            let t: CGFloat = 2.5
            for (size, pos) in [
                (SCNVector3(Float(w), 1.2, Float(t)), SCNVector3(0, 0.6, Float(d / 2))),
                (SCNVector3(Float(w), 1.2, Float(t)), SCNVector3(0, 0.6, -Float(d / 2))),
                (SCNVector3(Float(t), 1.2, Float(d)), SCNVector3(Float(w / 2), 0.6, 0)),
                (SCNVector3(Float(t), 1.2, Float(d)), SCNVector3(-Float(w / 2), 0.6, 0)),
            ] {
                let g = SCNBox(width: CGFloat(size.x), height: CGFloat(size.y), length: CGFloat(size.z), chamferRadius: 0)
                g.materials = [red]
                let n = SCNNode(geometry: g); n.position = pos
                n.renderingOrder = 100
                root.addChildNode(n)
            }
        }
        return root
    }
}

/// The plate's surface: a dark textured sheet with a 10 mm grid (a stronger line every 50 mm). Generated, deterministic,
/// one pixel to a millimetre at most, so a 500 mm bed is a 1024 px image, not a 500 MB one.
enum PlateTexture {
    static func image(width: Double, depth: Double) -> UIImage {
        let scale = min(2.0, 1024 / max(width, depth))
        let size = CGSize(width: width * scale, height: depth * scale)
        let fmt = UIGraphicsImageRendererFormat(); fmt.scale = 1; fmt.opaque = true
        return UIGraphicsImageRenderer(size: size, format: fmt).image { ctx in
            let g = ctx.cgContext
            g.setFillColor(UIColor(red: 0.17, green: 0.18, blue: 0.20, alpha: 1).cgColor)
            g.fill(CGRect(origin: .zero, size: size))
            // Speckle, from a fixed seed so the plate looks the same every time.
            var rng = SplitMix(seed: 0x9E3779B97F4A7C15)
            for _ in 0..<Int(size.width * size.height / 28) {
                let x = Double(rng.next() % UInt64(max(size.width, 1))), y = Double(rng.next() % UInt64(max(size.height, 1)))
                let a = 0.04 + Double(rng.next() % 100) / 100 * 0.10
                g.setFillColor(UIColor(white: rng.next() % 2 == 0 ? 1 : 0, alpha: a).cgColor)
                g.fill(CGRect(x: x, y: y, width: 1.3, height: 1.3))
            }
            func lines(every mm: Double, alpha: CGFloat, lw: CGFloat) {
                g.setStrokeColor(UIColor(white: 1, alpha: alpha).cgColor); g.setLineWidth(lw)
                var x = mm
                while x < width { g.move(to: CGPoint(x: x * scale, y: 0)); g.addLine(to: CGPoint(x: x * scale, y: size.height)); x += mm }
                var y = mm
                while y < depth { g.move(to: CGPoint(x: 0, y: y * scale)); g.addLine(to: CGPoint(x: size.width, y: y * scale)); y += mm }
                g.strokePath()
            }
            lines(every: 10, alpha: 0.07, lw: 1)
            lines(every: 50, alpha: 0.18, lw: 1.5)
            g.setStrokeColor(UIColor(white: 1, alpha: 0.35).cgColor); g.setLineWidth(3)
            g.stroke(CGRect(origin: .zero, size: size).insetBy(dx: 1.5, dy: 1.5))
        }
    }

    private struct SplitMix {
        var s: UInt64
        init(seed: UInt64) { s = seed }
        mutating func next() -> UInt64 {
            s &+= 0x9E3779B97F4A7C15
            var z = s
            z = (z ^ (z >> 30)) &* 0xBF58476D1CE4E5B9
            z = (z ^ (z >> 27)) &* 0x94D049BB133111EB
            return z ^ (z >> 31)
        }
    }
}
