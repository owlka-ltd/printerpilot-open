import Foundation

/// ORCASLICER'S CALIBRATION PRINTS (PLAN B4): the temperature tower, the flow-rate squares, the pressure-advance tower, the
/// maximum volumetric speed and the VFA test, made from Orca's OWN bundled models by the hub and sliced by the ordinary
/// slicer job (`hub/printerpilot_hub/slicer/calibration.py`, docs/HUB-API-CONTRACT.md "Calibration prints").
/// `GET /v1/slicer/calibrations?printer=` lists them with our own "what it tells you" and "how to read it" words and
/// parameters worked out for the printer; `POST /v1/slicer/calibrations/{test}` starts the slice. NOTHING HERE PRINTS: the
/// result is a G-code file on the hub, and printing it is the customer's own tap through the ordinary queue.
struct CalibrationList: Equatable {
    var tests: [CalibrationTest]
    var notOffered: [CalibrationNotOffered]
}

struct CalibrationNotOffered: Equatable, Identifiable {
    var id: String
    var name: String
    var whyNot: String
}

struct CalibrationTest: Equatable, Identifiable {
    var id: String
    var name: String
    var group: String
    var whatItTellsYou: String
    var howToRead: String
    var available: Bool
    var whyNot: String?
    var params: [CalibrationParam]
}

struct CalibrationParam: Equatable, Identifiable {
    enum Kind: String { case number, integer, choice, bool }
    struct Choice: Equatable, Hashable { var value: String; var label: String }
    var key: String
    var label: String
    var unit: String
    var kind: Kind
    /// The default as text ("230", "0.002", "archimedeanchords", "0"/"1" for a switch).
    var defaultValue: String
    var min: Double?
    var max: Double?
    var step: Double?
    var multipleOf: Double?
    var choices: [Choice]
    var help: String?
    var id: String { key }
}

/// What the hub says about a calibration job it made (`request.calibration` on the job): the bands the phone labels the
/// preview and the reading instructions with, and the hub's own check that the steps are really in the G-code.
struct CalibrationRun: Equatable {
    struct Band: Equatable { var fromMm: Double; var toMm: Double; var value: Double?; var unit: String; var text: String? }
    var test: String
    var name: String
    var howToRead: String
    var heightMm: Double?
    var bands: [Band]
    /// Per flow square: its name and its flow ratio.
    var squares: [(name: String, ratio: Double)]
    var notes: [String]
    var verified: Bool?
    var verifiedMessage: String?

    static func == (a: CalibrationRun, b: CalibrationRun) -> Bool {
        a.test == b.test && a.bands == b.bands && a.squares.map(\.name) == b.squares.map(\.name) && a.notes == b.notes
            && a.verified == b.verified
    }
}

extension SlicerWire {
    static func calibrations(from data: Data) throws -> CalibrationList {
        guard let o = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw HubError.decoding("the hub's calibration list was not a JSON object")
        }
        func text(_ v: Any?) -> String {
            if let s = v as? String { return s }
            if let n = v as? NSNumber {
                if CFGetTypeID(n) == CFBooleanGetTypeID() { return n.boolValue ? "1" : "0" }
                return n.stringValue
            }
            return ""
        }
        let tests: [CalibrationTest] = ((o["tests"] as? [[String: Any]]) ?? []).compactMap { t in
            guard let id = t["id"] as? String else { return nil }
            let params = ((t["params"] as? [[String: Any]]) ?? []).compactMap { p -> CalibrationParam? in
                guard let key = p["key"] as? String else { return nil }
                let choices = ((p["choices"] as? [[String: Any]]) ?? []).compactMap { c -> CalibrationParam.Choice? in
                    guard let v = c["value"] else { return nil }
                    return .init(value: text(v), label: (c["label"] as? String) ?? text(v))
                }
                return CalibrationParam(key: key, label: (p["label"] as? String) ?? SettingDef.humanise(key), unit: (p["unit"] as? String) ?? "",
                                        kind: CalibrationParam.Kind(rawValue: (p["kind"] as? String) ?? "") ?? .number,
                                        defaultValue: text(p["default"]), min: (p["min"] as? NSNumber)?.doubleValue,
                                        max: (p["max"] as? NSNumber)?.doubleValue, step: (p["step"] as? NSNumber)?.doubleValue,
                                        multipleOf: (p["multiple_of"] as? NSNumber)?.doubleValue, choices: choices,
                                        help: p["help"] as? String)
            }
            return CalibrationTest(id: id, name: (t["name"] as? String) ?? id, group: (t["group"] as? String) ?? "",
                                   whatItTellsYou: (t["what_it_tells_you"] as? String) ?? "", howToRead: (t["how_to_read"] as? String) ?? "",
                                   available: (t["available"] as? Bool) ?? true, whyNot: t["why_not"] as? String, params: params)
        }
        let not = ((o["not_offered"] as? [[String: Any]]) ?? []).compactMap { n -> CalibrationNotOffered? in
            guard let id = n["id"] as? String else { return nil }
            return .init(id: id, name: (n["name"] as? String) ?? id, whyNot: (n["why_not"] as? String) ?? "")
        }
        return CalibrationList(tests: tests, notOffered: not)
    }

    static func calibrationRun(_ any: Any?) -> CalibrationRun? {
        guard let c = any as? [String: Any], let test = c["test"] as? String else { return nil }
        let bands = ((c["bands"] as? [[String: Any]]) ?? []).compactMap { b -> CalibrationRun.Band? in
            guard let a = (b["from_mm"] as? NSNumber)?.doubleValue, let z = (b["to_mm"] as? NSNumber)?.doubleValue else { return nil }
            let setting = b["setting"] as? [String: Any]
            let text = (setting?["value"]).flatMap { SettingValue(json: $0)?.plainText }
            return .init(fromMm: a, toMm: z, value: (b["value"] as? NSNumber)?.doubleValue, unit: (b["unit"] as? String) ?? "", text: text)
        }
        let squares = ((c["per_object"] as? [String: Any]) ?? [:]).compactMap { k, v -> (String, Double)? in
            guard let r = ((v as? [String: Any])?["print_flow_ratio"] as? NSNumber)?.doubleValue
                    ?? ((v as? [String: Any])?["print_flow_ratio"] as? String).flatMap(Double.init) else { return nil }
            return (k, r)
        }.sorted { $0.1 < $1.1 }
        let verified = c["verified"] as? [String: Any]
        let notes: [String]
        if let list = c["notes"] as? [String] { notes = list } else if let one = c["notes"] as? String { notes = [one] } else { notes = [] }
        return CalibrationRun(test: test, name: (c["name"] as? String) ?? test, howToRead: (c["how_to_read"] as? String) ?? "",
                              heightMm: (c["height_mm"] as? NSNumber)?.doubleValue, bands: bands,
                              squares: squares.map { (name: $0.0, ratio: $0.1) }, notes: notes,
                              verified: verified?["ok"] as? Bool, verifiedMessage: verified?["message"] as? String)
    }
}

/// The calibration rules the screen applies before asking (the hub checks again, and its words win).
enum CalibrationRules {
    /// The body of `POST /v1/slicer/calibrations/{test}`: numbers as numbers, a switch as a bool, a choice as its value.
    static func body(printer: String, filament: String, machine: String?, process: String?, vendor: String?,
                     params: [CalibrationParam], values: [String: String]) throws -> Data {
        var p: [String: Any] = [:]
        for d in params {
            let v = values[d.key] ?? d.defaultValue
            switch d.kind {
            case .integer: if let n = Int(v) { p[d.key] = n }
            case .number: if let n = Double(v.replacingOccurrences(of: ",", with: ".")) { p[d.key] = n }
            case .bool: p[d.key] = (v == "1" || v.lowercased() == "true")
            case .choice: p[d.key] = v
            }
        }
        var o: [String: Any] = ["printer": printer, "filament": filament, "params": p]
        if let machine { o["machine"] = machine }
        if let process { o["process"] = process }
        if let vendor { o["vendor"] = vendor }
        return try JSONSerialization.data(withJSONObject: o)
    }

    /// Why a typed value cannot be used, or nil: not a number, outside the hub's range, not on its step.
    static func problem(_ d: CalibrationParam, _ text: String) -> String? {
        switch d.kind {
        case .bool, .choice: return nil
        case .integer, .number:
            let t = text.replacingOccurrences(of: ",", with: ".").trimmingCharacters(in: .whitespaces)
            guard let v = Double(t), v.isFinite else { return "\(d.label): type a number." }
            if d.kind == .integer, v.rounded() != v { return "\(d.label): a whole number." }
            if let lo = d.min, v < lo { return "\(d.label): at least \(fmt(lo))\(d.unit.isEmpty ? "" : " \(d.unit)")." }
            if let hi = d.max, v > hi { return "\(d.label): at most \(fmt(hi))\(d.unit.isEmpty ? "" : " \(d.unit)")." }
            if let m = d.multipleOf, m > 0, abs((v / m).rounded() * m - v) > 1e-9 { return "\(d.label): a multiple of \(fmt(m))." }
            return nil
        }
    }

    static func fmt(_ v: Double) -> String {
        v.rounded() == v ? String(format: "%.0f", v) : String(format: "%g", v)
    }

    /// "0 to 10 mm: 230 °C" for one band.
    static func bandLine(_ b: CalibrationRun.Band) -> String {
        let value = b.text ?? b.value.map { fmt($0) + (b.unit.isEmpty ? "" : " " + b.unit) } ?? "?"
        return "\(fmt(b.fromMm)) to \(fmt(b.toMm)) mm: \(value)"
    }
}
