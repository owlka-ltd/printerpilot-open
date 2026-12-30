import Foundation

/// THE OPEN MODEL PAGE, KEPT ON THE HUB (redesign): which model, which step, every setting
/// changed, the colour choices and the copies, per model, so closing the app (or the Mac picking it up) loses nothing.
///
/// `GET|PUT|DELETE /v1/model-page?key=` (docs/HUB-API-CONTRACT.md). The hub stores `state` as the app sent it and
/// never reads it to make a decision; a 404 means nothing is kept and the page starts at step 1. The keys are snake_case on
/// the wire (`HubCoding`), the shape the contract names: `step`, `printer_id`, `confirmed: {printer_id, colours}`, `copies`,
/// `settings`, `slice_job`.
///
/// THE WHITE-LIZARDS RULE travels with it: `confirmed` names the printer and the loaded colours it was given against
/// (`loaded`), and the page clears it the moment either differs from what the printer reports now (`ModelPageLogic`), so a
/// confirmation kept here can never reach a slice for colours that are no longer loaded.
struct ModelPageState: Codable, Equatable {
    enum Step: String, Codable, CaseIterable { case model, settings, preview }

    /// One colour of the model and the loaded filament it was matched to.
    struct ColourChoice: Codable, Equatable {
        /// The model's own colour, "#RRGGBB", or nil when the part has none.
        var colour: String?
        /// The printer's own slot / head / tray number (`Printer.Material.slot`).
        var slot: String
        /// The FILE's own number for this colour (1-based, as `/v1/adapt/inspect` counts it), when the hub asked the colour
        /// question for this printer. It is what `/v1/adapt/apply`'s `colour_map` is keyed by: the same answer the Mac sends.
        var source: Int? = nil
    }

    /// "These are right": this printer, these colours, against what the printer reported loaded at that moment.
    struct Confirmed: Codable, Equatable {
        var printerId: String
        var colours: [ColourChoice]
        /// What the printer reported loaded when he confirmed (`ModelPageLogic.loadedSignature`).
        var loaded: String
        var at: Date
    }

    var step: Step = .model
    var printerId: String?
    /// The colour matches as he left them (confirmed or not), so a reopened page shows his choices, not a fresh guess.
    var colours: [ColourChoice]?
    var confirmed: Confirmed?
    /// The plate of copies on the hub, when he made one ("Fill plate", "Copies"), and how many are on it.
    var platePath: String?
    var copies: Int?
    /// The presets and the settings he changed, in the hub's names.
    var machine: String?
    var process: String?
    var filament: String?
    var settings: [String: SettingValueWire]?
    /// THE SAME PRESETS UNDER THE MAC'S NAMES (`preset` = the print profile, `filament_preset` = the filament), so a page begun
    /// on the Mac and carried on here, or the other way, agrees on what was chosen. Written with `process`/`filament`, read
    /// when those are absent.
    var preset: String?
    var filamentPreset: String?
    /// The slice running or finished for this page. A finished slice stays usable until a setting changes or 7 days pass.
    var sliceJob: String?
    var slicedAt: Date?
    /// The settings the kept slice was made with (`ModelPageLogic.sliceFingerprint`); a change makes the button "Slice again".
    var slicedWith: String?
    /// THE SLICER PLATE of a multi-plate 3MF he is working on (1, 2, ...), nil for a file of one plate. Kept so a reopened page is on
    /// the plate he left, and sent to the slice as its `plate` (a 10-plate nutcracker was one model).
    var slicerPlate: Int?

    init(step: Step = .model) { self.step = step }

    init(from decoder: Decoder) throws {
        // LENIENT, FIELD BY FIELD: the Mac writes this too, and one field it shapes differently must cost that field only, never
        // the page (a page that cannot be read starts at step 1, which is the safe direction but loses his choices).
        let c = try decoder.container(keyedBy: CodingKeys.self)
        step = (try? c.decodeIfPresent(Step.self, forKey: .step)) ?? .model
        printerId = try? c.decodeIfPresent(String.self, forKey: .printerId)
        colours = try? c.decodeIfPresent([ColourChoice].self, forKey: .colours)
        confirmed = try? c.decodeIfPresent(Confirmed.self, forKey: .confirmed)
        platePath = try? c.decodeIfPresent(String.self, forKey: .platePath)
        copies = try? c.decodeIfPresent(Int.self, forKey: .copies)
        machine = try? c.decodeIfPresent(String.self, forKey: .machine)
        process = try? c.decodeIfPresent(String.self, forKey: .process)
        filament = try? c.decodeIfPresent(String.self, forKey: .filament)
        settings = try? c.decodeIfPresent([String: SettingValueWire].self, forKey: .settings)
        preset = try? c.decodeIfPresent(String.self, forKey: .preset)
        filamentPreset = try? c.decodeIfPresent(String.self, forKey: .filamentPreset)
        if process == nil { process = preset }
        if filament == nil { filament = filamentPreset }
        sliceJob = try? c.decodeIfPresent(String.self, forKey: .sliceJob)
        slicedAt = try? c.decodeIfPresent(Date.self, forKey: .slicedAt)
        slicedWith = try? c.decodeIfPresent(String.self, forKey: .slicedWith)
        slicerPlate = try? c.decodeIfPresent(Int.self, forKey: .slicerPlate)
    }
}

/// A slicer setting's value as JSON: a string, or a list of strings (Orca's per-extruder settings).
struct SettingValueWire: Codable, Equatable {
    var value: SettingValue

    init(_ v: SettingValue) { value = v }

    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if let s = try? c.decode(String.self) { value = .one(s); return }
        if let a = try? c.decode([String].self) { value = .many(a); return }
        if let d = try? c.decode(Double.self) { value = .one(d == d.rounded() ? String(Int(d)) : String(d)); return }
        if let b = try? c.decode(Bool.self) { value = .one(b ? "1" : "0"); return }
        throw DecodingError.dataCorruptedError(in: c, debugDescription: "not a setting value")
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        switch value {
        case .one(let s): try c.encode(s)
        case .many(let a): try c.encode(a)
        }
    }
}

/// `GET /v1/model-page`'s answer: the state, and when it was last written (by this phone or the Mac).
struct ModelPageDoc: Decodable, Equatable {
    var key: String
    var state: ModelPageState
    var updatedAt: Date?

    init(key: String, state: ModelPageState, updatedAt: Date? = nil) { self.key = key; self.state = state; self.updatedAt = updatedAt }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        key = (try? c.decodeIfPresent(String.self, forKey: .key)) ?? ""
        state = (try? c.decodeIfPresent(ModelPageState.self, forKey: .state)) ?? ModelPageState()
        updatedAt = try? c.decodeIfPresent(Date.self, forKey: .updatedAt)
    }
    private enum CodingKeys: String, CodingKey { case key, state, updatedAt }
}

/// The PUT body.
struct ModelPagePut: Encodable {
    var key: String
    var state: ModelPageState
}

enum ModelPageWire {
    /// 404 is "nothing kept" (an answer, not a failure); everything else is the files routes' plain words.
    static func doc(status: Int, data: Data) throws -> ModelPageDoc? {
        if status == 404 { return nil }
        return try HubCoding.decode(ModelPageDoc.self, from: try FilesWire.result(status: status, data: data))
    }

}
