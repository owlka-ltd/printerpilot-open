import Foundation

/// The demo Mac's OrcaSlicer version check, 2.5 preview, colour mixing, Spoolman spools and logo colours, written as the JSON the
/// REAL hub returns (measured against the live hub: `GET /v1/slicer/version`, `GET /v1/slicer/schema?orca=preview`, `POST
/// /v1/slicer/mix/suggest`, `POST /v1/slicer/mix/estimate`) and parsed by the same `OrcaMixWire` a real answer goes through, so every
/// screen is demoable and testable offline on the real shapes.
enum MockOrcaMix {
    static let assumption = "The colour shown is a prediction: the colours are averaged in proportion to the ratio, in linear light (how the eye adds thin layers of light). Real filament is slightly see-through and the layers are seen from the side, so the printed colour can differ a little."
    static let profilesNote = "A preview slice uses the normal OrcaSlicer 2.4.2 printer, print and filament presets. OrcaSlicer 2.5 keeps its own presets in a compiled form PrinterPilot cannot read yet, so its new default values (for example the Snapmaker U1's longer retraction) are not part of a preview slice."

    static let mixRefusalReason = "Colour mixing needs OrcaSlicer 2.5, and this hub is set back to OrcaSlicer 2.4.2. Normal slicing is not affected."
    static let mixRefusalFix = "To mix colours again, delete the file orca_use_2_4_2 in the hub's settings folder."

    static func versionCheck(_ matches: Bool?, installed: String = "2.4.2", list: String = "2.4.2") -> [String: Any] {
        switch matches {
        case true?:
            return ["installed": installed, "settings_for": list, "matches": true,
                    "message": "OrcaSlicer \(installed) matches PrinterPilot's settings list.", "fix": ""]
        case false?:
            return ["installed": "2.5.0", "settings_for": list, "matches": false,
                    "message": "This Mac has OrcaSlicer 2.5.0 installed, but PrinterPilot's settings list is for OrcaSlicer \(list). Slicing with a mismatched list could produce a print nobody has checked, so PrinterPilot won't slice until they match.",
                    "fix": "Install OrcaSlicer \(list) on this Mac (from OrcaSlicer's releases page), or update PrinterPilot to a version made for OrcaSlicer 2.5.0."]
        case nil:
            return ["installed": NSNull(), "settings_for": list, "matches": NSNull(),
                    "message": "PrinterPilot could not tell which OrcaSlicer is installed on this Mac, so it could not check it matches the settings list.",
                    "fix": ""]
        }
    }

    static let bambuMissingReason = "Colour mixing on this printer needs Bambu Studio. Bambu Studio is not installed at /Applications/BambuStudio.app."
    static let bambuMissingFix = "Install Bambu Studio 02.09 or newer on the computer PrinterPilot runs on, then try again."
    static let bambuBasis = "These are Bambu Lab's own measured colour recipes (CMYKW PLA Palette), read from Bambu Studio on the computer PrinterPilot runs on. Each loaded reel was paired with the recipe colour it is nearest to."
    static let bambuNote = "Bambu measured these with fine layers on; with whole layers the colour can come out a little different."

    /// `GET /v1/slicer/version?printer=<id>` for a printer Bambu Studio slices (the H3C): its own `can_mix`, whatever OrcaSlicer can do.
    static let compareBambuReason = "Compare slices a file on two versions of OrcaSlicer, and this printer is sliced only by Bambu Studio, so there is no second slicer to compare with."
    static let compareMissingReason = "Compare slices this on OrcaSlicer 2.5.1 and on OrcaSlicer 2.4.2, and OrcaSlicer 2.4.2 is not installed on the computer that runs the hub."
    static let compareNoteU1 = "OrcaSlicer 2.4.2 has no presets for this printer, so it slices with the OrcaSlicer 2.5.1 presets. The comparison shows what the slicer itself changes."
    static let compareMissingFix = "Install OrcaSlicer 2.4.2 at /Applications/OrcaSlicer-2.4.2.app to compare."

    static func versionData(matches: Bool?, previewOn: Bool, canMix: Bool = true, canCompare: Bool? = true, bambuPrinter: String?, bambuInstalled: Bool) -> Data {
        var o = (try? JSONSerialization.jsonObject(with: versionData(matches: matches, previewOn: previewOn, canMix: canMix, canCompare: canCompare)) as? [String: Any]) ?? [:]
        if bambuPrinter != nil, canCompare != nil {
            o["can_compare"] = false; o["can_compare_reason"] = compareBambuReason; o["can_compare_fix"] = NSNull()
            o["compare_with"] = NSNull(); o["compare_name"] = NSNull(); o["compare_engine"] = "bambu_studio"
        }
        o["mix_engine"] = "orcaslicer"
        if let p = bambuPrinter {
            o["mix_engine"] = "bambu_studio"
            o["mix_printer"] = p
            o["can_mix"] = bambuInstalled
            o["can_mix_reason"] = bambuInstalled ? NSNull() : bambuMissingReason
            o["can_mix_fix"] = bambuInstalled ? NSNull() : bambuMissingFix
        }
        return try! JSONSerialization.data(withJSONObject: o)
    }

    static func versionData(matches: Bool?, previewOn: Bool, canMix: Bool = true, canCompare: Bool? = true) -> Data {
        var preview: [String: Any] = ["on": previewOn, "app": "/Applications/OrcaSlicer-2.5.0-beta.app", "settings_for": "2.5.0-beta",
                                      "used_for_normal_slicing": false, "profiles_note": profilesNote]
        if previewOn { preview["orca_version_check"] = versionCheck(true, installed: "2.5.0-beta", list: "2.5.0-beta") }
        var o: [String: Any] = ["current": ["orca_version": "2.4.2"], "orca_version_check": versionCheck(matches), "orca_preview": preview,
                                "orca_choice": ["version": canMix ? "2.5.1" : "2.4.2", "set_back": !canMix],
                                "can_mix": canMix]
        o["can_mix_reason"] = canMix ? NSNull() : mixRefusalReason
        o["can_mix_fix"] = canMix ? NSNull() : mixRefusalFix
        if let can = canCompare {
            o["can_compare"] = can
            o["can_compare_reason"] = can ? NSNull() : compareMissingReason
            o["can_compare_fix"] = can ? NSNull() : compareMissingFix
            o["compare_with"] = "2.4.2"; o["compare_name"] = "OrcaSlicer 2.4.2"; o["compare_engine"] = "orcaslicer"
            o["compare_note"] = compareNoteU1  // the demo hub is asked about the U1
        }
        return try! JSONSerialization.data(withJSONObject: o)
    }

    /// The preview's list: the demo's own settings, plus three that are new in 2.5 (the mixing ones among them), one whose type
    /// changed and one that went. The real list has 1,000 keys, 143 of them new.
    static func previewSchemaData() -> Data {
        var doc = (try? JSONSerialization.jsonObject(with: MockSlicer.schemaData()) as? [String: Any]) ?? [:]
        var keys = (doc["keys"] as? [String: Any]) ?? [:]
        keys["enable_mixed_color_sublayer"] = ["key": "enable_mixed_color_sublayer", "type": "coBool", "label": "Mixed colour sub-layers",
                                               "level": "advanced", "scope": "process", "editable": true, "confident": true, "settable": true]
        keys["filament_is_mixed"] = ["key": "filament_is_mixed", "type": "coBools", "label": "Filament is mixed", "level": "advanced",
                                     "scope": "filament", "editable": true, "confident": true, "settable": true]
        keys["adaptive_infill_mode"] = ["key": "adaptive_infill_mode", "type": "coEnum", "label": "Adaptive infill mode", "level": "advanced",
                                        "category": "Strength", "enum_values": ["off", "density"], "enum_labels": ["Off", "Density"],
                                        "scope": "process", "editable": true, "confident": true, "settable": true]
        if var travel = keys["travel_speed"] as? [String: Any] { travel["type"] = "coFloats"; keys["travel_speed"] = travel }
        keys["gcode_comments"] = nil
        doc["keys"] = keys
        doc["orca_tag"] = "v2.5.0-beta"
        doc["preview"] = ["on": true, "settings_for": "2.5.0-beta", "used_for_normal_slicing": false, "profiles_note": profilesNote,
                          "message": "This is the settings list for the OrcaSlicer 2.5.0-beta preview. PrinterPilot does not use it for normal slicing; it is here to compare.",
                          "differences": ["new": ["adaptive_infill_mode", "enable_mixed_color_sublayer", "filament_is_mixed"],
                                          "removed": ["gcode_comments"],
                                          "changed_type": ["travel_speed": ["coFloat", "coFloats"]]]]
        doc["orca_version_check"] = versionCheck(true, installed: "2.5.0-beta", list: "2.5.0-beta")
        return try! JSONSerialization.data(withJSONObject: doc)
    }

    static func compareData(id: String, polls: Int) -> Data {
        var o: [String: Any] = ["compare_id": id, "normal_job": "\(id)-normal", "preview_job": "\(id)-preview",
                                "used_for_normal_slicing": false, "profiles_note": "Each version sliced with its own presets, as it would if PrinterPilot used it."]
        if polls < 2 {
            o["state"] = "running"; o["message"] = "Slicing on both OrcaSlicers…"
        } else {
            o["state"] = "done"; o["message"] = "Both slices finished."
            func row(_ a: Double, _ b: Double) -> [String: Any] {
                var r: [String: Any] = ["normal": a, "preview": b, "same": a == b]
                if a != b { r["change"] = b - a; r["change_pct"] = ((b - a) / a * 1000).rounded() / 10 }
                return r
            }
            o["summary"] = [
                "normal_orca": "2.5.1", "preview_orca": "2.4.2", "with": "other", "compare_with": "2.4.2",
                "print_time_s": row(2875, 2760), "filament_g": row(12.31, 12.08), "grams_per_filament": [row(12.31, 12.08)],
                "tool_changes": row(0, 0), "tools_used": row(1, 1), "layers": row(100, 100),
                "bed_first_layer_c": row(65, 65), "bed_other_layers_c": row(65, 65), "nozzle_first_c": row(220, 220),
                "settings": ["changed": [["key": "retraction_length", "label": "Retraction length", "normal": "0.8", "preview": "1.2"],
                                         ["key": "travel_speed", "label": "Travel speed", "normal": "500", "preview": "450"]],
                             "only_in_preview": ["enable_mixed_color_sublayer", "filament_is_mixed"], "only_in_normal": [String](),
                             "counts": ["changed": 2, "only_in_preview": 2, "only_in_normal": 0]],
                "sentences": ["Print time: 47m 55s on OrcaSlicer 2.5.1, 46m 0s on 2.4.2 (4% shorter).",
                              "Filament 1: 12.31 g on 2.5.1, 12.08 g on 2.4.2.",
                              "Tool changes: 0 on both.", "Layers: 100 on both.",
                              "Bed, first layer: 65°C on both.", "Bed, other layers: 65°C on both.", "Nozzle, first layer: 220°C on both.",
                              "2 settings the two files share came out different: Retraction length, Travel speed.",
                              "0 more hold the same value written another way (once per extruder, or as a word); 2 appear only in the 2.4.2 file and 0 only in the 2.5.1 file."]]
        }
        return try! JSONSerialization.data(withJSONObject: o)
    }

    // MARK: Colour arithmetic, as the hub does it (linear light)

    static func rgb(_ hex: String) -> (Double, Double, Double) { MixColour.rgb(hex) }
    static func predict(_ hexes: [String], _ ratio: [Double]) -> String { MixColour.predict(hexes, ratio) }

    /// A rough distance, only to order the demo's suggestions; the real hub uses CIEDE2000.
    static func distance(_ a: String, _ b: String) -> Double {
        let x = rgb(a), y = rgb(b)
        return ((x.0 - y.0) * (x.0 - y.0) + (x.1 - y.1) * (x.1 - y.1) + (x.2 - y.2) * (x.2 - y.2)).squareRoot() * 100
    }

    static func closeness(_ d: Double) -> [String: Any] {
        let (band, phrase): (String, String) = d < 2 ? ("same", "the same colour") : d < 10 ? ("same_shade", "the same colour to the eye")
            : d < 25 ? ("near", "close, a slightly different shade") : ("far", "a different colour")
        return ["delta_e": (d * 10).rounded() / 10, "band": band, "phrase": phrase]
    }

    /// `bambu`: the query named a printer Bambu Studio slices (the H3C), so the answer is "Bambu's measured recipes" (the demo
    /// keeps its own arithmetic for the colours; the real hub reads them from Bambu Studio's recipe table).
    static func suggestData(_ q: MixSuggestQuery, bambu: Bool = false) -> Data {
        var o: [String: Any] = ["fine_layers": q.fineLayers, "assumption": assumption]
        if bambu, q.target != nil {
            o["source"] = "bambu_recipes"; o["basis"] = bambuBasis
            if !q.fineLayers { o["note"] = bambuNote }
        }
        let by = Dictionary(q.filaments.map { ($0.slot, $0.colour) }, uniquingKeysWith: { a, _ in a })
        if let target = q.target {
            var found: [[String: Any]] = []
            let slots = q.filaments.map(\.slot)
            for i in slots.indices { for j in slots.indices where j > i {
                for share in stride(from: 10.0, through: 90.0, by: 10.0) {
                    let ratio = [share, 100 - share]
                    let p = predict([by[slots[i]]!, by[slots[j]]!], ratio)
                    let d = distance(p, target)
                    found.append(["components": [slots[i], slots[j]], "ratio": ratio, "predicted": p, "delta_e": d,
                                  "closeness": closeness(d),
                                  "sentence": "filament \(slots[i]) and filament \(slots[j]) at \(Int(share)):\(Int(100 - share)) would print about \(p): \(closeness(d)["phrase"]!)."])
                }
            } }
            found.sort { ($0["delta_e"] as! Double) < ($1["delta_e"] as! Double) }
            o["target"] = target
            o["suggestions"] = Array(found.prefix(5))
        }
        if let p = q.preview {
            let hexes = p.components.compactMap { by[$0] }
            let predicted = predict(hexes, p.ratio)
            var pv: [String: Any] = ["components": p.components, "ratio": p.ratio, "printed_ratio": p.ratio, "predicted": predicted]
            if let t = q.target { pv["closeness"] = closeness(distance(predicted, t)) }
            o["preview"] = pv
        }
        return try! JSONSerialization.data(withJSONObject: o)
    }

    /// Orca's rule, simplified: whole layers alternate, so N layers make about N-1 changes; fine layers about twice that.
    static func estimateData(_ q: MixEstimateQuery, printer: String?) -> Data {
        let height = q.heightMm ?? 20
        let layers = Int((height / 0.2).rounded())
        let measured = printer == "u1" || printer == nil
        func cost(_ changes: Int, _ secs: Double) -> [String: Any] {
            let t = measured ? Int(Double(changes) * secs) : nil
            let minutes = t.map { Double($0) / 60 } ?? 0
            let time = !measured ? "the time per change has not been measured on this printer"
                : minutes >= 60 ? "roughly \(String(format: "%.1f", minutes / 60)) more hours" : "roughly \(Int(minutes.rounded())) more minutes"
            return ["tool_changes": changes, "extra_time_s": t as Any? ?? NSNull(), "sentence": "About \(changes) extra tool changes, \(time)."]
        }
        let per = q.mix.map { m -> [String: Any] in
            let whole = m.gradient == nil ? cost(layers - 1, 28) : nil
            return ["layers": layers, "height_mm": height, "layer_height_mm": 0.2,
                    "chosen": m.printsFineLayers ? "fine_layers" : "whole_layers",
                    "whole_layers": whole as Any? ?? NSNull(), "fine_layers": cost(layers * 2 - 1, 35)]
        }
        let o: [String: Any] = ["per_mix": per, "notes": [String](), "seconds_per_change": ["whole": 28.0, "fine": 35.0],
                                "basis": "Counted for the mixed part on its own, over its full height, with OrcaSlicer's own rule for which filament prints each layer. Where other colours already change tool in the same layers some of these changes come free, so the real number can be lower.",
                                "slicing_available": true]
        return try! JSONSerialization.data(withJSONObject: o)
    }

    /// `mix` on a finished mixing job, in the hub's shape.
    static func jobMix(_ r: SliceRequest, colours: [String]) -> [String: Any] {
        let slots = r.mix.enumerated().map { i, m -> [String: Any] in
            let hexes = m.components.map { colours.indices.contains($0 - 1) ? colours[$0 - 1] : "#808080" }
            return ["slot": colours.count + i + 1, "components": m.components, "ratio": m.ratio, "asked_ratio": m.ratio,
                    "printed_ratio": m.ratio, "fine_layers": m.printsFineLayers, "apply_to": "model",
                    "colours": hexes, "predicted_colour": predict(hexes, m.ratio)]
        }
        var actual: [String: Any] = ["tool_changes": 12, "time_s": 3412, "layers": 100, "tools_used": 2,
                                     "sentences": ["The mix printed 12 tool changes in 100 layers.",
                                                   "Mixing added 12 tool changes and about 6 minutes against the same print without it."]]
        if r.mixCompare { actual["extra_tool_changes"] = 12; actual["extra_time_s"] = 336; actual["unmixed"] = ["tool_changes": 0, "time_s": 3076] }
        return ["slots": slots, "notes": [String](), "assumption": assumption,
                "estimate": ["tool_changes": 18, "extra_time_s": 504, "sentence": "About 18 extra tool changes, roughly 8 more minutes."],
                "actual": actual]
    }

    static func spoolmanData(printerId: String, available: Bool, presets: [MyPreset]) -> Data {
        guard available else {
            return try! JSONSerialization.data(withJSONObject: ["printer_id": printerId, "available": false, "spools": [Any](),
                                                                "note": "This printer does not have Spoolman set up. Reels are added in PrinterPilot instead."])
        }
        func made(_ id: Int) -> MyPreset? { presets.first { $0.note == "spool-\(id)" } }
        func spool(_ id: Int, _ brand: String, _ material: String?, _ name: String, _ hex: String, _ g: Double, archived: Bool = false) -> [String: Any] {
            let eligible = !archived && material != nil
            var mp: [String: Any] = ["eligible": eligible, "preset_id": made(id)?.id ?? NSNull(), "preset_name": made(id)?.name ?? NSNull()]
            if !eligible { mp["why_not"] = archived ? "This spool is archived in Spoolman." : "Spoolman does not say what material this spool is." }
            return ["id": id, "material": material ?? NSNull(), "name": name, "brand": brand, "colour_hex": hex, "remaining_g": g,
                    "remaining_mm": g * 330, "nominal_weight_g": 1000, "spool_weight_g": 180, "density_g_cm3": 1.24, "diameter_mm": 1.75,
                    "archived": archived, "extruder_temp_c": 215, "bed_temp_c": 60, "price": 21.99, "imported": false, "make_preset": mp]
        }
        let o: [String: Any] = ["printer_id": printerId, "available": true,
                                "spools": [spool(7, "Polymaker", "PLA", "Polymaker PLA Galaxy Black", "#1C1C24", 640),
                                           spool(12, "eSUN", "PETG", "eSUN PETG Solid Orange", "#F28A1E", 910),
                                           spool(15, "Generic", nil, "Mystery reel", "#9AA0A6", 200)],
                                "note": "Read from Spoolman through the printer. PrinterPilot never changes Spoolman."]
        return try! JSONSerialization.data(withJSONObject: o)
    }

    static func profileHits(printer: String?) -> [[String: Any]] {
        func hit(_ name: String, _ brand: String, _ material: String, _ vendor: String, _ vendorName: String, _ profile: String,
                 _ n1: Int, _ n2: Int, bed: [String: [String: Int]], _ density: Double, compatible: Bool, notes: [String]) -> [String: Any] {
            ["name": name, "brand": brand, "material": material, "vendor": vendor, "vendor_name": vendorName, "profile": profile,
             "nozzle_c": ["first_layer": n1, "other_layers": n2, "range": [n2 - 20, n2 + 20]],
             "bed_c": bed.mapValues { ["first_layer": $0["first"]!, "other_layers": $0["other"]!] },
             "density_g_cm3": density, "diameter_mm": 1.75,
             "compatible": printer == nil ? NSNull() : compatible, "importable": printer == nil ? NSNull() : true,
             "made_for": [String](), "variants": 3, "also_in": [String](), "notes": notes, "score": 1.0]
        }
        return [
            hit("Polymaker PLA Pro", "Polymaker", "PLA", "OrcaFilamentLibrary", "Orca Filament Library", "Polymaker PLA Pro @System",
                215, 210, bed: ["Textured PEI Plate": ["first": 60, "other": 60]], 1.23, compatible: true, notes: []),
            hit("Bambu PLA Basic", "Bambu Lab", "PLA", "BBL", "Bambu Lab", "Bambu PLA Basic @BBL A1",
                220, 220, bed: ["Cool Plate": ["first": 35, "other": 35], "Textured PEI Plate": ["first": 65, "other": 65]], 1.26, compatible: false,
                notes: ["Made for Bambu Lab printers (Bambu Lab A1). PrinterPilot will adapt it to your printer.",
                        "Its Cool Plate is 35°C; PrinterPilot never prints with the bed under 50°C, so it will be 50°C."]),
            hit("eSUN PETG", "eSUN", "PETG", "OrcaFilamentLibrary", "Orca Filament Library", "eSUN PETG @System",
                240, 235, bed: ["Textured PEI Plate": ["first": 70, "other": 70]], 1.27, compatible: true, notes: []),
        ]
    }

    static func logoColoursData(design: String, revision: String, printer: String?) -> Data {
        let colours: [[String: Any]] = [
            ["colour": 1, "hex": "#1A1A1F", "extruder": 1, "head": 1, "area_mm2": 1820.5, "role": "backing", "far": false,
             "reel": ["hex": "#1A1A1F", "type": "PLA", "name": "Black PLA"], "how": "nearest loaded",
             "words": "Colour 1 (the backing) goes on head 1, which has Black PLA loaded: the same colour."],
            ["colour": 2, "hex": "#E04848", "extruder": 2, "head": 2, "area_mm2": 640.2, "role": "colour", "far": false,
             "reel": ["hex": "#E04848", "type": "PLA", "name": "Red PLA"], "how": "nearest loaded",
             "words": "Colour 2 goes on head 2, which has Red PLA loaded: the same colour."],
            ["colour": 3, "hex": "#F7C948", "extruder": 3, "head": 3, "area_mm2": 210.0, "role": "colour", "far": true,
             "reel": ["hex": "#F5F5F5", "type": "PLA", "name": "White PLA"], "how": "nearest loaded",
             "words": "Colour 3 goes on head 3, which has White PLA loaded, which is a different colour (nothing loaded is close)."],
        ]
        var o: [String: Any] = ["design": design, "revision": revision, "colours": colours, "parts": [Any](),
                                "notes": ["A 0.4 mm nozzle cannot print anything narrower than about 0.8 mm, so 2 tiny patches were dropped."],
                                "min_feature_mm": 0.8, "change_with": ["logo.heads": "2,1,4"]]
        if printer != nil { o["now"] = colours; o["differs"] = false }
        return try! JSONSerialization.data(withJSONObject: o)
    }
}

extension MockHub {
    /// Test seams.
    func setOrca(matches: Bool?) { orcaMatches = matches }
    func setOrcaPreview(on: Bool) { orcaPreviewOn = on }
    func setCanMix(_ on: Bool) { mockCanMix = on }
    func setCanCompare(_ on: Bool?) { mockCanCompare = on }
    func setOrcaVersionUnavailable() { orcaVersionUnavailable = true }

    func slicerVersion() async throws -> SlicerVersionInfo {
        try slicerGuard()
        versionAskedFor.append(nil)
        if orcaVersionUnavailable { throw HubError.notFound }
        return try OrcaMixWire.version(from: MockOrcaMix.versionData(matches: orcaMatches, previewOn: orcaPreviewOn, canMix: mockCanMix, canCompare: mockCanCompare))
    }

    /// As the hub answers `?printer=<id>`: a printer Bambu Studio slices (the H3C) gets Bambu Studio's `can_mix`.
    func slicerVersion(printerId: String?) async throws -> SlicerVersionInfo {
        guard let p = printerId else { return try await slicerVersion() }
        try slicerGuard()
        versionAskedFor.append(p)
        if orcaVersionUnavailable { throw HubError.notFound }
        guard db.contains(where: { $0.id == p }) else { throw SlicerFailure(status: 404, reason: "No such printer.", fix: "") }
        let bambu = slicerEngineOverride[p] == SlicerPresets.bambuStudio ? p : nil
        return try OrcaMixWire.version(from: MockOrcaMix.versionData(matches: orcaMatches, previewOn: orcaPreviewOn, canMix: mockCanMix, canCompare: mockCanCompare,
                                                                     bambuPrinter: bambu, bambuInstalled: mockBambuStudioInstalled))
    }
    func setBambuStudioInstalled(_ on: Bool) { mockBambuStudioInstalled = on }

    func slicerPreviewSchema() async throws -> PreviewSchema {
        try slicerGuard()
        guard orcaPreviewOn else {
            throw SlicerFailure(status: 409, reason: "The OrcaSlicer preview is switched off on this hub, so nothing was sliced with it. Normal slicing is not affected.", fix: "")
        }
        return try OrcaMixWire.previewSchema(from: MockOrcaMix.previewSchemaData())
    }

    func startCompare(_ request: SliceRequest) async throws -> CompareStatus {
        try slicerGuard()
        compareCalls.append(request)
        guard mockCanCompare == true else {
            throw SlicerFailure(status: 409, reason: MockOrcaMix.compareMissingReason + " Nothing was sliced.", fix: "Slice it normally.")
        }
        if !request.mix.isEmpty {
            throw SlicerFailure(status: 422, reason: "A comparison cannot carry a mixed colour.", fix: "Remove the mix to compare.")
        }
        let id = "mockcompare-\(compares.count + 1)"
        compares[id] = (request, 0)
        return try OrcaMixWire.compare(from: MockOrcaMix.compareData(id: id, polls: 0))
    }

    func compareStatus(id: String) async throws -> CompareStatus {
        try slicerGuard()
        guard var c = compares[id] else { throw SlicerFailure(status: 404, reason: "No such comparison.", fix: "") }
        c.polls += 1
        compares[id] = c
        return try OrcaMixWire.compare(from: MockOrcaMix.compareData(id: id, polls: c.polls))
    }

    func mixSuggest(_ query: MixSuggestQuery) async throws -> MixSuggestAnswer {
        try slicerGuard()
        mixSuggestCalls.append(query)
        let bambu = query.printer.map { slicerEngineOverride[$0] == SlicerPresets.bambuStudio } ?? false
        return try OrcaMixWire.suggest(from: MockOrcaMix.suggestData(query, bambu: bambu && mockBambuStudioInstalled))
    }

    func mixEstimate(_ query: MixEstimateQuery) async throws -> MixEstimate {
        try slicerGuard()
        mixEstimateCalls.append(query)
        return try OrcaMixWire.estimate(from: MockOrcaMix.estimateData(query, printer: query.printer))
    }

    func spoolmanSpools(printerId: String) async throws -> SpoolmanList {
        guard filamentAvailable else { throw HubError.notFound }
        return try OrcaMixWire.spoolman(from: MockOrcaMix.spoolmanData(printerId: printerId, available: spoolmanPrinters.contains(printerId),
                                                                       presets: myPresetStore))
    }

    /// As the hub: idempotent by spool (the same spool again refreshes the ONE preset), the bed never under 50 C.
    func presetFromSpool(printerId: String, spoolId: Int) async throws -> SpoolPresetResult {
        spoolPresetCalls.append((printerId, spoolId))
        guard spoolmanPrinters.contains(printerId) else {
            throw SlicerFailure(status: 409, reason: "This printer does not have Spoolman set up.", fix: "")
        }
        let catalogue: [Int: (String, String, String, String)] = [7: ("Polymaker", "PLA", "Galaxy Black", "#1C1C24"),
                                                                  12: ("eSUN", "PETG", "Solid Orange", "#F28A1E")]
        guard let s = catalogue[spoolId] else {
            throw SlicerFailure(status: spoolId == 15 ? 422 : 404,
                                reason: spoolId == 15 ? "Spoolman does not say what material this spool is." : "Spoolman has no spool with that number.",
                                fix: spoolId == 15 ? "Set the filament's material in Spoolman, then try again." : "")
        }
        let name = "\(s.0) \(s.1) \(s.2) (spool #\(spoolId))"
        let now = ISO8601DateFormatter().string(from: Date())
        let overrides: [String: SettingValue] = ["filament_colour": .one(s.3), "nozzle_temperature": .one("215"),
                                                 "hot_plate_temp": .one("60"), "filament_cost": .one("21.99")]
        let created: Bool
        let preset: MyPreset
        if let i = myPresetStore.firstIndex(where: { $0.note == "spool-\(spoolId)" && $0.printer == printerId }) {
            myPresetStore[i].overrides = overrides
            myPresetStore[i].updatedAt = now
            preset = myPresetStore[i]; created = false
        } else {
            preset = MyPreset(id: "mp-spool-\(spoolId)", name: name, printer: printerId, vendor: "Sovol", machine: nil, process: nil,
                              filament: ["Generic \(s.1) @System"], overrides: overrides, note: "spool-\(spoolId)", createdAt: now, updatedAt: now)
            myPresetStore.append(preset); created = true
        }
        let o: [String: Any] = [
            "preset": ["id": preset.id, "name": preset.name, "printer": printerId, "vendor": "Sovol", "filament": preset.filament[0],
                       "overrides": overrides.mapValues(\.wire), "created_at": now, "updated_at": now,
                       "source": ["kind": "spoolman", "id": spoolId]],
            "created": created,
            "parent": ["name": "Generic \(s.1) @System", "vendor": "OrcaFilamentLibrary", "matched": "generic"],
            "set": [["key": "filament_colour", "label": "Filament colour", "value": s.3, "from": "Spoolman colour"],
                    ["key": "nozzle_temperature", "label": "Nozzle temperature", "value": "215", "from": "Spoolman extruder temperature"],
                    ["key": "hot_plate_temp", "label": "Bed temperature (smooth PEI plate)", "value": "60", "from": "Spoolman bed temperature"],
                    ["key": "filament_cost", "label": "Filament cost", "value": "21.99", "from": "Spoolman price over net weight"]],
            "inherited": [["key": "filament_density", "label": "Density", "value": "1.24"]],
            "notes": ["Spoolman's own brand has no \(s.1) profile for this printer, so this is built on Generic \(s.1) and named for the spool.",
                      "The Cool Plate temperature of 35°C was raised to 50°C: PrinterPilot never prints with the bed under 50°C."],
            "spool": ["id": spoolId, "brand": s.0, "material": s.1, "name": s.2, "colour_hex": s.3]]
        return try OrcaMixWire.spoolPreset(from: JSONSerialization.data(withJSONObject: o))
    }

    func setProfileFinder(available: Bool) { profileFinderAvailable = available }

    /// Three of the ~1,240 filaments Orca ships, in the real route's shape; every word of the query must match.
    func filamentProfileSearch(query: String, printerId: String?, limit: Int) async throws -> FilamentProfileSearch {
        guard profileFinderAvailable else { throw HubError.notFound }
        profileSearchCalls.append(query)
        let words = query.lowercased().split(whereSeparator: \.isWhitespace)
        guard !words.isEmpty else { throw SlicerFailure(status: 422, reason: "Type what you are looking for.", fix: "") }
        let all = MockOrcaMix.profileHits(printer: printerId)
        let hits = all.filter { h in
            let hay = [h["name"], h["brand"], h["material"], h["vendor_name"]].compactMap { $0 as? String }.joined(separator: " ").lowercased()
            return words.allSatisfy { hay.contains($0) }
        }
        let o: [String: Any] = ["query": query, "total": hits.count, "results": Array(hits.prefix(limit)),
                                "searched": ["filaments": 1240, "vendors": 63, "source": "OrcaSlicer 2.4.2's own profiles on your Mac"]]
        return try OrcaMixWire.profileSearch(from: JSONSerialization.data(withJSONObject: o))
    }

    func presetFromProfile(printerId: String, profile: String, vendor: String?) async throws -> ProfilePresetResult {
        guard profileFinderAvailable else { throw HubError.notFound }
        guard let hit = MockOrcaMix.profileHits(printer: printerId).first(where: { $0["profile"] as? String == profile }) else {
            throw SlicerFailure(status: 404, reason: "There is no filament profile called \(profile).", fix: "")
        }
        let asIs = hit["compatible"] as? Bool == true
        let name = (hit["brand"] as? String).map { b in (hit["name"] as! String).hasPrefix(b) ? hit["name"] as! String : "\(b) \(hit["name"] as! String)" } ?? hit["name"] as! String
        let overrides: [String: SettingValue] = asIs ? [:] : ["nozzle_temperature": .one("215"), "cool_plate_temp": .one("50")]
        let now = ISO8601DateFormatter().string(from: Date())
        let created: Bool
        let preset: MyPreset
        if let i = myPresetStore.firstIndex(where: { $0.note == "profile-\(profile)" && $0.printer == printerId }) {
            myPresetStore[i].overrides = overrides; preset = myPresetStore[i]; created = false
        } else {
            preset = MyPreset(id: "mp-profile-\(myPresetStore.count + 1)", name: name, printer: printerId, vendor: "Snapmaker", machine: nil,
                              process: nil, filament: [asIs ? profile : "Generic PLA @System"], overrides: overrides,
                              note: "profile-\(profile)", createdAt: now, updatedAt: now)
            myPresetStore.append(preset); created = true
        }
        let o: [String: Any] = [
            "preset": ["id": preset.id, "name": preset.name, "printer": printerId, "filament": preset.filament[0],
                       "overrides": overrides.mapValues(\.wire), "created_at": now, "updated_at": now],
            "created": created, "source": ["profile": profile, "vendor": vendor ?? ""],
            "parent": ["name": preset.filament[0], "vendor": "OrcaFilamentLibrary", "matched": asIs ? "as_is" : "generic"],
            "copied": asIs ? [] : [["key": "nozzle_temperature", "label": "Nozzle temperature", "value": "215"]],
            "adapted": asIs ? [] : [["key": "cool_plate_temp", "label": "Cool plate temperature", "value": "50", "why": "it was 35°C; PrinterPilot never prints with the bed under 50°C"]],
            "kept": asIs ? [] : [["key": "pressure_advance", "label": "Pressure advance", "value": "0.04", "why": "tuned to your printer's extruder"]],
            "notes": asIs ? ["It works with this printer as it is, so nothing was changed."]
                          : ["Made for Bambu Lab printers. PrinterPilot adapted it to your printer: the temperatures and cooling are copied onto your printer's own PLA profile."]]
        return try OrcaMixWire.profilePreset(from: JSONSerialization.data(withJSONObject: o))
    }

    func logoColours(design: String, revision: String, printerId: String?) async throws -> LogoColours {
        logoColourCalls.append((design, revision, printerId))
        guard cadCreated.contains(where: { $0.id == design }) else { throw HubError.notFound }
        return try OrcaMixWire.logoColours(from: MockOrcaMix.logoColoursData(design: design, revision: revision, printer: printerId))
    }
}
