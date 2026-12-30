import Foundation

/// PAINTING ON THE MODEL (PLAN C3, C3b): "support here", "never support here", "seam here", "never a seam here", "this part
/// in filament 2" and "fuzzy skin here", as OrcaSlicer's paint tools do. The phone sends strokes in PLATE MILLIMETRES (the frame `POST /v1/preview/model` draws in and `ModelPick`
/// converts a touch to) as `paint` on `POST /v1/slicer/slice`; the hub writes them onto the triangles of a temporary copy of
/// the model in Orca's own form and slices that copy (`hub/printerpilot_hub/slicer/paint.py`, docs/HUB-API-CONTRACT.md
/// "Painting on the model"). The customer's file is never changed. No strokes: no `paint` key, the slice is as before.
enum PaintKind: String, CaseIterable, Identifiable, Equatable {
    /// COLOUR (C3b): which filament prints a part of the model (Orca's `paint_color`). FUZZY SKIN: a rough outer wall there
    /// only (Orca's `paint_fuzzy_skin`). Both drop out of the picker on a hub that does not advertise them.
    case supports, seam, colour, fuzzySkin = "fuzzy_skin"
    var id: String { rawValue }
    var title: String {
        switch self {
        case .supports: return "Supports"
        case .seam: return "Seam"
        case .colour: return "Colour"
        case .fuzzySkin: return "Fuzzy skin"
        }
    }

    /// The word in "3 colour strokes".
    var word: String {
        switch self {
        case .supports: return "support"
        case .seam: return "seam"
        case .colour: return "colour"
        case .fuzzySkin: return "fuzzy skin"
        }
    }

    /// The brush's modes for this kind, as the hub takes them (paint.py `KIND_MODES`): colour and fuzzy skin have no
    /// "never here" (measured on Orca 2.4.2: a "never fuzzy" painting does nothing).
    var modes: [PaintMode] { self == .colour || self == .fuzzySkin ? [.enforce, .erase] : [.enforce, .block, .erase] }
}

enum PaintMode: String, CaseIterable, Identifiable, Equatable {
    case enforce, block, erase
    var id: String { rawValue }

    /// The button's words, per kind.
    func title(_ kind: PaintKind) -> String {
        switch (kind, self) {
        case (.supports, .enforce): return "Support here"
        case (.supports, .block): return "No support"
        case (.seam, .enforce): return "Seam here"
        case (.seam, .block): return "No seam"
        case (.colour, .enforce): return "Paint"
        case (.fuzzySkin, .enforce): return "Fuzzy here"
        case (_, .block): return "Never here"
        case (_, .erase): return "Erase"
        }
    }

    /// The hub's state number for this mode (Orca's: 1 enforce, 2 block, 0 nothing). A colour stroke's state is its filament
    /// (`PaintStroke.state`).
    var state: UInt8 {
        switch self {
        case .enforce: return 1
        case .block: return 2
        case .erase: return 0
        }
    }
}

/// One drag of the brush: every point it touched, one brush size. Later strokes paint over earlier ones.
struct PaintStroke: Equatable, Identifiable {
    var id = UUID()
    var kind: PaintKind
    var mode: PaintMode
    var radiusMm: Double
    /// Plate millimetres.
    var points: [SIMD3<Double>]
    /// Colour only: which of the slice's filaments paints here, 1 = the first (Orca's numbering).
    var filament: Int? = nil

    static func == (a: PaintStroke, b: PaintStroke) -> Bool {
        a.kind == b.kind && a.mode == b.mode && a.radiusMm == b.radiusMm && a.points == b.points && a.filament == b.filament
    }

    /// The state the hub writes on the triangles: a colour stroke's filament number, else the mode's.
    var state: UInt8 { kind == .colour && mode == .enforce ? UInt8(clamping: filament ?? 0) : mode.state }

    var wire: [String: Any] {
        var o: [String: Any] = ["kind": kind.rawValue, "mode": mode.rawValue, "radius_mm": (radiusMm * 1000).rounded() / 1000,
                                "points": points.map { [($0.x * 1000).rounded() / 1000, ($0.y * 1000).rounded() / 1000,
                                                        ($0.z * 1000).rounded() / 1000] }]
        if kind == .colour, mode == .enforce, let filament { o["filament"] = filament }
        return o
    }
}

/// One filament the colour brush can paint with, as the hub numbers and names it (paint.py `describe_filaments`): the
/// colour in WORDS for the legend, and the hex for the dot beside it.
struct PaintFilament: Equatable, Identifiable {
    var number: Int
    var colourHex: String?
    var name: String
    var preset: String?
    var id: Int { number }
    /// "Filament 2: white".
    var words: String { "Filament \(number): \(name)" }
}

/// The colour picker's filaments for this slice, from `POST /v1/slicer/objects` sent with the slice's presets.
struct PaintFilaments: Equatable {
    var limit: Int
    var filaments: [PaintFilament]
    /// Colour painting needs at least two filaments to choose between.
    var canPaintColour: Bool { filaments.count > 1 }

    /// nil when the reply carries no picker (an older hub, or the presets could not be resolved).
    static func parse(_ any: Any?) -> PaintFilaments? {
        guard let o = any as? [String: Any], let list = o["filaments"] as? [[String: Any]] else { return nil }
        let fs = list.compactMap { f -> PaintFilament? in
            guard let n = (f["number"] as? NSNumber)?.intValue, n >= 1 else { return nil }
            return PaintFilament(number: n, colourHex: f["colour"] as? String, name: (f["name"] as? String) ?? "an unknown colour",
                                 preset: f["preset"] as? String)
        }
        return PaintFilaments(limit: (o["filament_limit"] as? NSNumber)?.intValue ?? fs.count, filaments: fs)
    }
}

/// The slice's own presets, sent with `POST /v1/slicer/objects` so the reply can say which filaments the colour brush has.
struct SliceObjectsPresets: Equatable {
    var printerId: String?
    var vendor: String?
    var machine: String
    var process: String
    var filaments: [String]
}

/// What this hub can paint, from the objects reply. nil: an older hub, so the app offers no painting.
struct PaintCapabilities: Equatable {
    var kinds: [PaintKind]
    var modes: [PaintMode]
    var radiusMm: ClosedRange<Double>
    var maxPoints: Int

    static func parse(_ any: Any?) -> PaintCapabilities? {
        guard let o = any as? [String: Any], (o["frame"] as? String) == "plate_mm" else { return nil }
        let kinds = ((o["kinds"] as? [String]) ?? []).compactMap(PaintKind.init(rawValue:))
        let modes = ((o["modes"] as? [String]) ?? []).compactMap(PaintMode.init(rawValue:))
        let r = (o["radius_mm"] as? [NSNumber])?.map(\.doubleValue) ?? []
        guard !kinds.isEmpty, !modes.isEmpty, r.count == 2, r[0] > 0, r[1] >= r[0] else { return nil }
        return PaintCapabilities(kinds: kinds, modes: modes, radiusMm: r[0]...r[1],
                                 maxPoints: (o["max_points"] as? NSNumber)?.intValue ?? 20_000)
    }
}
