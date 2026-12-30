import Foundation
import simd

// EVERY COPY ON THE PLATE
//
// A print of 16 wyverns is sliced from ONE dragon model placed 16 times. The model the hub links to the print holds one dragon,
// so the viewer used to draw one. The hub knows where each copy sits (the G-code's `EXCLUDE_OBJECT_DEFINE` lines) and at what
// scale the model was sliced, and answers `GET /v1/print-files/plate` with that layout; this file is the phone's half: the
// shape of the answer, and the arithmetic that turns "plate millimetres, y toward the back" into the viewer's scene.
//
// THREAT MODEL: ordinary use. A hub that answers nothing, an older hub, or a print that is a single object all leave the viewer
// drawing the model as it always did.

/// The print whose plate layout to ask the hub for.
struct PlateRef: Equatable, Hashable {
    let printerId: String
    let file: String
    var startedAt: Date? = nil
}

struct PlateLayout: Decodable, Equatable {
    struct Instance: Decodable, Equatable {
        var name: String
        /// Centre of the object's footprint, plate millimetres. Origin is the bed's front-left corner and y grows toward the BACK.
        var x: Double
        var y: Double
        var rotationDeg: Double
        var scale: Double
        /// Cancelled mid-print: drawn greyed out so the plate matches what is really on the bed.
        var skipped: Bool

        init(name: String, x: Double, y: Double, rotationDeg: Double = 0, scale: Double = 1, skipped: Bool = false) {
            self.name = name; self.x = x; self.y = y; self.rotationDeg = rotationDeg; self.scale = scale; self.skipped = skipped
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: Keys.self)
            name = (try? c.decode(String.self, forKey: .name)) ?? ""
            x = try c.decode(Double.self, forKey: .x)
            y = try c.decode(Double.self, forKey: .y)
            rotationDeg = (try? c.decodeIfPresent(Double.self, forKey: .rotationDeg)) ?? 0
            scale = (try? c.decodeIfPresent(Double.self, forKey: .scale)) ?? 1
            skipped = (try? c.decodeIfPresent(Bool.self, forKey: .skipped)) ?? false
        }
        private enum Keys: String, CodingKey { case name, x, y, rotationDeg, scale, skipped }
    }

    var available: Bool
    /// Said when `available` is false.
    var why: String?
    var instances: [Instance]

    init(available: Bool, why: String? = nil, instances: [Instance] = []) {
        self.available = available; self.why = why; self.instances = instances
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self)
        available = (try? c.decodeIfPresent(Bool.self, forKey: .available)) ?? false
        why = try? c.decodeIfPresent(String.self, forKey: .why)
        // One unusable instance is dropped, never the whole plate: a bad row must not turn sixteen wyverns into none.
        var out: [Instance] = []
        if var list = try? c.nestedUnkeyedContainer(forKey: .instances) {
            while !list.isAtEnd {
                if let i = try? list.decode(Instance.self) { out.append(i) } else { _ = try? list.decode(Skip.self) }
            }
        }
        instances = out
    }
    private enum Keys: String, CodingKey { case available, why, instances }
    private struct Skip: Decodable {}

    /// True only when there is something to draw copies of: a layout the hub marked available with at least two copies.
    var drawsCopies: Bool { available && instances.count >= 2 }

    var skippedCount: Int { instances.filter(\.skipped).count }
}

/// Plate millimetres to the viewer's scene. The scene is SceneKit's: Y up, the plate in X/Z centred on the origin, the printer's
/// FRONT toward +Z (see `ViewerScene`). Klipper's y grows toward the back, so it runs the other way along z.
enum PlateScenePlacement {
    /// Where an instance's footprint centre lands. `plate` is the bed's width and depth when known; without one the copies are
    /// centred on their own middle, so they still sit together on the screen.
    static func position(of i: PlateLayout.Instance, bed: (width: Double, depth: Double)?,
                         centre: (x: Double, y: Double)) -> SIMD3<Float> {
        let cx = bed.map { $0.width / 2 } ?? centre.x
        let cy = bed.map { $0.depth / 2 } ?? centre.y
        return SIMD3(Float(i.x - cx), 0, Float(cy - i.y))
    }

    /// The middle of the copies' footprints, the scene's origin when there is no plate.
    static func middle(of instances: [PlateLayout.Instance]) -> (x: Double, y: Double) {
        guard let f = instances.first else { return (0, 0) }
        var lo = (x: f.x, y: f.y), hi = lo
        for i in instances { lo = (min(lo.x, i.x), min(lo.y, i.y)); hi = (max(hi.x, i.x), max(hi.y, i.y)) }
        return ((lo.x + hi.x) / 2, (lo.y + hi.y) / 2)
    }

    /// A radius holding every copy, for framing the camera: the farthest copy's centre from the origin, plus the largest a copy
    /// can be (its own bounding diagonal, scaled).
    static func radius(of instances: [PlateLayout.Instance], bed: (width: Double, depth: Double)?, copyDiagonal: Double) -> Float {
        let mid = middle(of: instances)
        var r: Double = 0
        for i in instances {
            let p = position(of: i, bed: bed, centre: mid)
            r = max(r, Double((p.x * p.x + p.z * p.z).squareRoot()) + copyDiagonal * i.scale / 2)
        }
        return Float(r)
    }
}
