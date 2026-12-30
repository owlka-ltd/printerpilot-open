import Foundation

/// What a step says about itself in the list, in the hub's words and the customer's numbers. No screen, so it is testable.
enum CadStepText {
    /// What the step IS. A ready-made shape is named by the catalogue the hub published ("Spur gear"); anything else by the
    /// hub's own phrase for the operation ("a box" -> "A box").
    static func title(_ step: CadStep, op: CadOpSpec?, catalogue: ShapeCatalogue?) -> String {
        if let kind = step.values["kind"]?.string, step.op == "shape", let spec = catalogue?.spec(kind) { return spec.name }
        guard let op else { return step.op }
        if op.startsFromModel { return startTitle(step, op: op) }
        return op.what.capitalizedFirst
    }

    /// The step a design started from a model with: "Start from Owl sign", by the name the hub recorded for the model (its one
    /// text field), or the hub's own words for the step when there is none.
    static func startTitle(_ step: CadStep, op: CadOpSpec) -> String {
        let name = op.fields.first { $0.kind == .text }.flatMap { step.values[$0.name]?.string }?
            .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return name.isEmpty ? "Start from \(op.what)" : "Start from \(name)"
    }

    /// The fields of a start-from-a-model step that CAN be changed here: its place, turn and size. The model itself and its
    /// name are what it is, shown in the title.
    static let startWords = "This is the model the design starts from. Move it, turn it or change its size here; holes, shapes, lettering, copies and mirrors are added as steps after it. Rounding, bevelling and hollowing do not work on a model like this."

    static func editableFields(of op: CadOpSpec) -> [CadFieldSpec] {
        op.startsFromModel ? op.fields.filter { $0.kind != .model && $0.kind != .text } : op.fields
    }

    /// The numbers worth seeing in a list row: "size 40 × 30 × 20 mm · corner rounding 2 mm". A field still at the hub's
    /// default is left out, unless the hub requires it, so the row shows what the customer actually chose.
    static func facts(_ step: CadStep, op: CadOpSpec?) -> String {
        guard let op else { return "" }
        var parts: [String] = []
        for f in editableFields(of: op) where !["mode", "kind", "params"].contains(f.name) {
            guard let v = step.values[f.name] else { continue }
            if !f.required, let d = f.defaultValue, d == v { continue }
            guard let text = format(v, f) else { continue }
            parts.append("\(f.label) \(text)")
        }
        return parts.joined(separator: " · ")
    }

    static func format(_ v: CadValue, _ f: CadFieldSpec) -> String? {
        let unit: String = f.unit == "degrees" ? "°" : (f.unit.isEmpty ? "" : " \(f.unit)")
        switch f.kind {
        case .num, .int: return v.number.map { ShapeFormat.number($0) + unit }
        case .vec2, .vec3:
            guard let a = v.array else { return nil }
            return a.compactMap(\.number).map { ShapeFormat.number($0) }.joined(separator: " × ") + unit
        case .bool: return v.bool == true ? "on" : "off"
        case .choice: return v.string
        case .text: return v.string.map { "“\($0)”" }
        case .asset: return (v.string?.isEmpty == false) ? "chosen" : nil
        case .profile: return profile(v)
        case .sketch: return CadSketch(v).flatMap(sketch)
        case .params, .model, .other: return nil
        }
    }

    /// "4 lines, 40 × 20 mm".
    static func sketch(_ k: CadSketch) -> String? {
        guard let b = k.bounds else { return k.summary }
        let w = ShapeFormat.number(((b.max.x - b.min.x) * 10).rounded() / 10), h = ShapeFormat.number(((b.max.y - b.min.y) * 10).rounded() / 10)
        return "\(k.summary), \(w) × \(h) mm"
    }

    /// "outline of 5 points, 30 × 30 mm", "many-sided, 6 sides"...
    static func profile(_ v: CadValue) -> String? {
        guard let p = CadProfile(v) else { return nil }
        switch p.kind {
        case .polygon:
            let doc = SketchDocument(points: p.points, mode: .closed, minPoints: 0, maxPoints: 9999)
            guard let s = doc.size else { return "\(p.points.count) points" }
            return "\(p.points.count) points, \(ShapeFormat.number(s.width.rounded())) × \(ShapeFormat.number(s.height.rounded())) mm"
        case .regularPolygon:
            return "\(ShapeFormat.number(p.numbers["sides"] ?? 0)) sides, \(ShapeFormat.number(p.numbers["diameter"] ?? 0)) mm across"
        case .roundedRect:
            return "\(ShapeFormat.number(p.numbers["width"] ?? 0)) × \(ShapeFormat.number(p.numbers["depth"] ?? 0)) mm"
        }
    }
}
