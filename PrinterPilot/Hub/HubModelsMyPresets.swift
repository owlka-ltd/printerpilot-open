import Foundation

/// MY SLICER PRESETS (PLAN B3): his own named sets of setting changes for one printer ("Alex PETG strong"), kept by the hub in
/// `my_slicer_presets.json` as a layer on top of an Orca system preset. Orca's vendor files are never edited.
/// Routes: `GET/POST /v1/slicer/my-presets`, `PUT/DELETE /v1/slicer/my-presets/{id}` (docs/HUB-API-CONTRACT.md "My slicer
/// presets"). Parsed by hand, as the rest of the slicer wire is: `overrides` is keyed by Orca's own setting names, which a
/// snake-case key strategy would rewrite.
struct MyPreset: Identifiable, Equatable {
    var id: String
    var name: String
    var printer: String
    var vendor: String?
    var machine: String?
    var process: String?
    /// One filament, or one per colour slot. Empty when the preset names none.
    var filament: [String]
    var overrides: [String: SettingValue]
    var note: String?
    var createdAt: String?
    var updatedAt: String?
}

/// What a new preset is saved as, or what an edit changes (`nil` leaves a field as it is on an edit).
struct MyPresetDraft: Equatable {
    var name: String?
    var printer: String?
    var vendor: String?
    var machine: String?
    var process: String?
    var filament: [String]?
    var overrides: [String: SettingValue]?
    var note: String?

    func body() throws -> Data {
        var o: [String: Any] = [:]
        if let name { o["name"] = name }
        if let printer { o["printer"] = printer }
        if let vendor { o["vendor"] = vendor }
        if let machine { o["machine"] = machine }
        if let process { o["process"] = process }
        if let filament { o["filament"] = filament.count == 1 ? filament[0] as Any : filament as Any }
        if let overrides { o["overrides"] = overrides.mapValues(\.wire) }
        if let note { o["note"] = note }
        return try JSONSerialization.data(withJSONObject: o)
    }
}

extension SlicerWire {
    static func myPreset(json p: [String: Any]) -> MyPreset? {
        guard let id = p["id"] as? String, let name = p["name"] as? String else { return nil }
        var overrides: [String: SettingValue] = [:]
        for (k, v) in (p["overrides"] as? [String: Any]) ?? [:] { if let sv = SettingValue(json: v) { overrides[k] = sv } }
        let filament: [String]
        if let one = p["filament"] as? String { filament = [one] } else { filament = (p["filament"] as? [String]) ?? [] }
        return MyPreset(id: id, name: name, printer: (p["printer"] as? String) ?? "", vendor: p["vendor"] as? String,
                        machine: p["machine"] as? String, process: p["process"] as? String, filament: filament,
                        overrides: overrides, note: p["note"] as? String,
                        createdAt: p["created_at"] as? String, updatedAt: p["updated_at"] as? String)
    }

    /// `{presets: [...]}`. A row that does not have an id and a name is left out rather than failing the list.
    static func myPresets(from data: Data) throws -> [MyPreset] {
        let o = try (JSONSerialization.jsonObject(with: data) as? [String: Any]).orThrow()
        return ((o["presets"] as? [[String: Any]]) ?? []).compactMap(myPreset(json:))
    }

    /// `{preset: {...}}`, or the preset itself.
    static func myPresetReply(from data: Data) throws -> MyPreset {
        let o = try (JSONSerialization.jsonObject(with: data) as? [String: Any]).orThrow()
        guard let p = myPreset(json: (o["preset"] as? [String: Any]) ?? o) else {
            throw HubError.decoding("the hub's preset reply had no id or name")
        }
        return p
    }
}

private extension Optional {
    func orThrow() throws -> Wrapped {
        guard let v = self else { throw HubError.decoding("the hub's reply was not a JSON object") }
        return v
    }
}

/// The rules the screen applies before asking the hub, so a refusal the hub would make is said beside the field instead.
enum MyPresetRules {
    static let maxName = 60

    /// Whitespace collapsed, as the hub stores it.
    static func clean(_ name: String) -> String {
        name.split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
    }

    /// Why this name cannot be used, or nil. Unique per printer ignoring case (the hub's 409), 1 to 60 characters.
    static func problem(name: String, printer: String, existing: [MyPreset], except id: String? = nil) -> String? {
        let n = clean(name)
        if n.isEmpty { return "Give the preset a name." }
        if n.count > maxName { return "Keep the name to \(maxName) characters or fewer." }
        if existing.contains(where: { $0.printer == printer && $0.id != id && $0.name.lowercased() == n.lowercased() }) {
            return "You already have a preset called \u{201C}\(n)\u{201D} for this printer."
        }
        return nil
    }

    /// "3 changes · 0.20mm Standard @Snapmaker U1" for a row.
    static func summary(_ p: MyPreset) -> String {
        let n = p.overrides.count
        var parts = [n == 1 ? "1 change" : "\(n) changes"]
        if let process = p.process, !process.isEmpty { parts.append(process) }
        if let f = p.filament.first, !f.isEmpty { parts.append(p.filament.count > 1 ? "\(p.filament.count) filaments" : f) }
        return parts.joined(separator: " \u{00B7} ")
    }

    /// Whether the screen is showing exactly this preset: the same presets (where the preset names them) and the same changes.
    static func isInUse(_ p: MyPreset, machine: String?, process: String?, filament: String?, overrides: [String: SettingValue]) -> Bool {
        if let m = p.machine, m != machine { return false }
        if let pr = p.process, pr != process { return false }
        if p.filament.count == 1, p.filament[0] != filament { return false }
        guard p.overrides.count == overrides.count else { return false }
        return p.overrides.allSatisfy { k, v in overrides[k].map { SettingCompare.same($0, v) } ?? false }
    }
}
