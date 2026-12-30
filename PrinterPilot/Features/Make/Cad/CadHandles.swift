import Foundation
import SceneKit
import UIKit
import simd

/// MOVE A STEP BY HAND, ON THE MODEL (plan "CAD drag handles"). A step whose hub description has a POSITION (`at`, three
/// numbers in plate millimetres) gets handles in the live 3D view: a blue disc to slide it across the plate, a green arrow to
/// lift it, and, when the step can also be TURNED (`rotate_z`, degrees), an orange ring round the disc. A step with no position
/// (rounded edges, a mirror, a hollow) shows nothing, because there is nothing for a hand to move.
///
/// WHAT IS NAMED HERE AND WHY. The app holds no table of operations: whether a step has handles is read from the step's own
/// fields as the hub published them (`CadOpSpec.field("at")`, `field("rotate_z")`), the same way the editor draws a slider for
/// any number. `at` and `rotate_z` are the hub's field names, the two keys the hub's builder places a shape with
/// (`cad/builder.py` `_place`), so naming them is naming a contract, not an operation.
///
/// Everything in this file but the scene nodes is plain arithmetic, tested on its own (`CadHandlesTests`).

/// Where a step sits and which way it faces, in the hub's frame: X to the right, Y away from you, Z up, millimetres.
struct CadPlacement: Equatable {
    var at: SIMD3<Double>
    /// nil when the step cannot be turned (a cylinder): then there is no ring.
    var rotateZ: Double?

    /// nil when the step has no position, so it gets no handles.
    static func of(_ step: CadStep, op: CadOpSpec?) -> CadPlacement? {
        guard let op, let atField = op.field("at"), atField.kind == .vec3 else { return nil }
        let raw = step.values["at"]?.array ?? atField.defaultValue?.array ?? []
        let n = (0..<3).map { raw[safe: $0]?.number ?? 0 }
        var rot: Double?
        if let r = op.field("rotate_z"), r.kind == .num || r.kind == .int {
            rot = step.values["rotate_z"]?.number ?? r.defaultNumber ?? 0
        }
        return CadPlacement(at: SIMD3(n[0], n[1], n[2]), rotateZ: rot)
    }
}

enum CadHandleKind: String, CaseIterable {
    /// The blue disc: across the plate (x and y).
    case slide
    /// The green arrow: up and down (z).
    case lift
    /// The orange ring: turned about the upright axis.
    case turn

    /// What VoiceOver says, and the help line under the model.
    var words: String {
        switch self {
        case .slide: return "Slide it across the plate"
        case .lift: return "Lift it up or down"
        case .turn: return "Turn it"
        }
    }
}

/// What a finger did to a handle, measured from where the drag STARTED, in the hub's units. The screen turns it into values
/// with `CadHandleMath`, from the placement the drag started at, so rounding never accumulates over a long drag.
enum CadHandleEvent: Equatable {
    case began(CadHandleKind)
    /// Millimetres across (x) and back (y) since the drag began.
    case slid(SIMD2<Double>)
    /// Millimetres up since the drag began.
    case lifted(Double)
    /// Degrees turned since the drag began, anticlockwise seen from above (the hub's sense of `rotate_z`).
    case turned(Double)
    case ended
}

enum CadHandleMath {
    /// A hand cannot place a part to a hundredth of a millimetre, and a value like 12.37 reads as noise in the field below.
    static let gridMm = 0.5
    static let gridDegrees = 5.0

    static func snapMm(_ x: Double) -> Double { ((x / gridMm).rounded() * gridMm * 1000).rounded() / 1000 }
    static func snapDegrees(_ x: Double) -> Double { (x / gridDegrees).rounded() * gridDegrees }

    /// -> the placement after the drag so far. `atField` / `rotField` keep each number inside the range the hub published.
    static func apply(_ e: CadHandleEvent, to start: CadPlacement, atField: CadFieldSpec?, rotField: CadFieldSpec?) -> CadPlacement {
        var p = start
        func keep(_ v: Double) -> Double { atField?.clamp(v) ?? v }
        switch e {
        case .slid(let d):
            p.at.x = keep(snapMm(start.at.x + d.x))
            p.at.y = keep(snapMm(start.at.y + d.y))
        case .lifted(let dz):
            p.at.z = keep(snapMm(start.at.z + dz))
        case .turned(let deg):
            guard let r = start.rotateZ else { return p }
            var v = snapDegrees(r + deg)
            // Keep the number a person would write: -175 rather than 185, inside the hub's own range.
            while v > 180 { v -= 360 }
            while v <= -180 { v += 360 }
            p.rotateZ = rotField?.clamp(v) ?? v
        case .began, .ended:
            break
        }
        return p
    }

    /// The angle of `p` round `c` on the plate, in degrees, anticlockwise from +X seen from above.
    static func angle(of p: SIMD2<Double>, around c: SIMD2<Double>) -> Double {
        atan2(p.y - c.y, p.x - c.x) * 180 / .pi
    }

    /// The shortest way from one angle to another, so crossing the back of the ring does not spin the part a whole turn.
    static func delta(from a: Double, to b: Double) -> Double {
        var d = b - a
        while d > 180 { d -= 360 }
        while d <= -180 { d += 360 }
        return d
    }

    /// A drag on the arrow, in millimetres: the finger's movement along the arrow's direction ON SCREEN. `perMm` is how far,
    /// in points, one millimetre up moves on screen (it changes as the model is turned and zoomed).
    static func lift(translation t: CGPoint, perMm: CGVector) -> Double {
        let len2 = Double(perMm.dx * perMm.dx + perMm.dy * perMm.dy)
        guard len2 > 1e-9 else { return 0 }
        return Double(t.x * perMm.dx + t.y * perMm.dy) / len2
    }
}

/// The handles as scene nodes. Drawn ON TOP of the model (they ignore the depth buffer), because a handle inside the part it
/// moves is the normal case: a box's position is the middle of its base.
enum CadHandleNodes {
    static let slideColour = UIColor(red: 0.29, green: 0.56, blue: 0.95, alpha: 1)    // blue
    static let liftColour = UIColor(red: 0.20, green: 0.72, blue: 0.40, alpha: 1)     // green
    static let turnColour = UIColor(red: 0.98, green: 0.58, blue: 0.16, alpha: 1)     // orange
    /// The edited step's own shape, laid over the whole design (`CadStepEditorView`): orange, half see-through.
    static let highlightColour = UIColor(red: 0.98, green: 0.58, blue: 0.16, alpha: 1)

    /// How big the handles are for a model of this radius: big enough to grab, never bigger than the part.
    static func size(forRadius r: Float) -> Float { min(max(r * 0.45, 4), 80) }

    private static func material(_ c: UIColor) -> SCNMaterial {
        let m = SCNMaterial()
        m.lightingModel = .constant
        m.diffuse.contents = c
        m.readsFromDepthBuffer = false
        m.writesToDepthBuffer = false
        m.isDoubleSided = true
        return m
    }

    /// Hit area only: a fatter shape that draws nothing, so a thin ring is still easy to catch with a finger.
    private static func proxy(_ g: SCNGeometry, name: String) -> SCNNode {
        let m = SCNMaterial()
        m.colorBufferWriteMask = []
        m.writesToDepthBuffer = false
        m.readsFromDepthBuffer = false
        g.materials = [m]
        let n = SCNNode(geometry: g)
        n.name = name
        return n
    }

    /// The group of handles for one placement, centred on the origin. Its children are named `handle-<kind>`; the caller
    /// positions and turns the group.
    static func build(size s: Float, turns: Bool) -> SCNNode {
        let root = SCNNode()
        root.name = "handles"
        func tag(_ n: SCNNode, _ k: CadHandleKind) { n.name = "handle-\(k.rawValue)"; n.renderingOrder = 300 }

        let disc = SCNCylinder(radius: CGFloat(s * 0.32), height: CGFloat(s * 0.05))
        disc.materials = [material(slideColour)]
        let discNode = SCNNode(geometry: disc)
        tag(discNode, .slide)
        discNode.addChildNode(proxy(SCNCylinder(radius: CGFloat(s * 0.42), height: CGFloat(s * 0.2)), name: "handle-slide"))
        root.addChildNode(discNode)

        let lift = SCNNode()
        tag(lift, .lift)
        let shaft = SCNCylinder(radius: CGFloat(s * 0.045), height: CGFloat(s * 0.78))
        shaft.materials = [material(liftColour)]
        let shaftNode = SCNNode(geometry: shaft)
        shaftNode.name = "handle-lift"
        shaftNode.renderingOrder = 300
        shaftNode.position = SCNVector3(0, s * 0.5, 0)            // from a little above the disc to the tip
        let tip = SCNCone(topRadius: 0, bottomRadius: CGFloat(s * 0.13), height: CGFloat(s * 0.25))
        tip.materials = [material(liftColour)]
        let tipNode = SCNNode(geometry: tip)
        tipNode.name = "handle-lift"
        tipNode.renderingOrder = 301
        tipNode.position = SCNVector3(0, s * 0.98, 0)
        lift.addChildNode(shaftNode)
        lift.addChildNode(tipNode)
        // The arrow's hit area starts clear of the disc: from the usual camera a touch on the disc's middle would otherwise
        // land on the arrow's foot, and the arrow wins a tie (`ModelViewerController.handle(at:)`).
        let liftProxy = proxy(SCNCylinder(radius: CGFloat(s * 0.12), height: CGFloat(s * 0.9)), name: "handle-lift")
        liftProxy.position = SCNVector3(0, s * 0.7, 0)
        lift.addChildNode(liftProxy)
        root.addChildNode(lift)

        if turns {
            let ring = SCNTorus(ringRadius: CGFloat(s * 0.7), pipeRadius: CGFloat(s * 0.035))
            ring.materials = [material(turnColour)]
            let ringNode = SCNNode(geometry: ring)
            tag(ringNode, .turn)
            ringNode.addChildNode(proxy(SCNTorus(ringRadius: CGFloat(s * 0.7), pipeRadius: CGFloat(s * 0.13)), name: "handle-turn"))
            // A knob on the ring where the part's own "right" points, so which way it faces can be seen.
            let knob = SCNSphere(radius: CGFloat(s * 0.08))
            knob.materials = [material(turnColour)]
            let knobNode = SCNNode(geometry: knob)
            knobNode.name = "handle-turn"
            knobNode.renderingOrder = 302
            knobNode.position = SCNVector3(s * 0.7, 0, 0)
            ringNode.addChildNode(knobNode)
            root.addChildNode(ringNode)
        }
        return root
    }

    /// Which handle a scene node belongs to, from its name or an ancestor's.
    static func kind(of node: SCNNode?) -> CadHandleKind? {
        var n = node
        while let cur = n {
            if let name = cur.name, name.hasPrefix("handle-"), let k = CadHandleKind(rawValue: String(name.dropFirst(7))) { return k }
            n = cur.parent
        }
        return nil
    }

    /// A see-through copy of a mesh in the highlight colour, for the edited step.
    static func highlight(_ geometry: SCNGeometry) -> SCNGeometry {
        let g = geometry.copy() as? SCNGeometry ?? geometry
        let m = SCNMaterial()
        m.lightingModel = .constant
        m.diffuse.contents = highlightColour.withAlphaComponent(0.55)
        m.transparency = 1
        m.blendMode = .alpha
        m.readsFromDepthBuffer = false
        m.writesToDepthBuffer = false
        m.isDoubleSided = true
        g.materials = [m]
        return g
    }
}

enum CadHandleText {
    /// "At x 12.5, y 0, z 4 mm, turned 45°": where the step is, in the same numbers its fields show.
    static func position(_ p: CadPlacement) -> String {
        let at = "At x \(ShapeFormat.number(p.at.x)), y \(ShapeFormat.number(p.at.y)), z \(ShapeFormat.number(p.at.z)) mm"
        guard let r = p.rotateZ else { return at + "." }
        return at + ", turned \(ShapeFormat.number(r))°."
    }
}
