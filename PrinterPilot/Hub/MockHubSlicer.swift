import Foundation

/// Fixtures for the slicer, written as the JSON the REAL hub returns (`hub/printerpilot_hub/slicer/`: `Schema.to_dict`,
/// `ProfileStore.presets_for`, `Job.to_dict`, `build_plan_card`, and `GET /v1/slicer/preset`) and parsed by the same
/// `SlicerWire` a real hub's answers go through, so the screens exercise the real wire shapes and not a Swift shortcut.
///
/// The schema is a small slice of Orca's real one: every type, every level, a category or none, units, a range, a
/// choice list, a per-extruder list, a multi-line text, and two settings the hub is not sure of. The real schema has
/// about 840 settings; `SlicerSettingsTests` builds a synthetic one of that size to prove the screen logic scales.
enum MockSlicer {
    /// The hub's answer to a slice whose layer height is under the printer's minimum (`limits.py`, layer_height rule).
    static let limitRefusal = #"{"reason":"The layer height is 0 mm and your Snapmaker U1 is set up for no less than 0.08 mm.","fix":"Use 0.08 mm, the thinnest it allows.","limit_issues":[{"rule":"layer_height","key":"layer_height","label":"layer height","value":0,"severity":"stop","sentence":"The layer height is 0 mm and your Snapmaker U1 is set up for no less than 0.08 mm.","fix":"Use 0.08 mm, the thinnest it allows.","set_to":{"layer_height":"0.08"},"elsewhere":[]},{"rule":"bed_temp","key":"hot_plate_temp","label":"bed","value":55,"severity":"look","sentence":"A look, not a stop.","fix":"","set_to":{},"elsewhere":[]}],"options":["use_nearest_legal"]}"#

    enum Mode: Equatable {
        case normal
        /// A hub with no slicer routes at all: every call 404s.
        case unavailable
        /// The schema has not been generated on this hub: 404 WITH the hub's own words.
        case noSchema
        /// A hub that predates `/v1/slicer/preset`: it cannot say what the presets hold.
        case noPresetValues
        /// A hub that serves the preset's values but cannot yet ask Orca what it uses for the rest (no `defaults`).
        case noDefaults
        /// The hub asked Orca for its defaults and Orca failed: `defaults_error`, in the hub's words.
        case defaultsFail
        /// Orca ships no profile for the printer.
        case noProfiles
        /// The slice runs and Orca fails with a typed error.
        case sliceFails
        /// The slice stays "running", for screenshots and tests of the progress state.
        case hold
        /// The hub refuses the request with a 422 and a line per refused change.
        case refuseSlice
        /// The hub's printer-limits check stops the slice before Orca runs (a 422 with `limit_issues`, `limits.py`): the
        /// layer height is under what the printer takes.
        case refuseAtLimit
        /// The hub restarted after accepting the job: it keeps jobs in memory, so it no longer knows this one (404).
        case forgetsJob
        /// The connection drops after the job starts: every poll fails to reach the hub.
        case dropsConnection
    }

    // MARK: schema

    private static func def(_ type: String, _ label: String?, _ tip: String? = nil, cat: String? = nil, level: String? = "advanced",
                            unit: String? = nil, min: Double? = nil, max: Double? = nil, maxLiteral: Double? = nil,
                            values: [String]? = nil, labels: [String]? = nil, multiline: Bool = false,
                            editable: Bool = true, reasons: [String] = [], readonly: Bool = false,
                            settable: Bool = true, unsettable: String? = nil, scope: String? = nil,
                            confident: Bool? = nil) -> [String: Any] {
        let sure = confident ?? editable
        var d: [String: Any] = ["type": type, "editable": editable, "confidence": sure ? "high" : "medium",
                                "confident": sure, "origin": "source", "settable": settable]
        if let unsettable { d["unsettable_class"] = unsettable }
        if let scope { d["scope"] = scope }
        if let label { d["label"] = label }
        if let tip { d["tooltip"] = tip }
        if let cat { d["category"] = cat }
        if let level { d["level"] = level }
        if let unit { d["sidetext"] = unit }
        if let min { d["min"] = min }
        if let max { d["max"] = max }
        if let maxLiteral { d["max_literal"] = maxLiteral }
        if let values { d["enum_values"] = values }
        if let labels { d["enum_labels"] = labels }
        if multiline { d["multiline"] = true }
        if readonly { d["readonly"] = true }
        if !reasons.isEmpty { d["reasons"] = reasons }
        return d
    }

    static let schemaKeys: [String: [String: Any]] = [
        // Quality
        "layer_height": def("coFloat", "Layer height", "Slicing height for each layer. Smaller layer height means more accurate and more printing time.",
                            cat: "Quality", level: "simple", unit: "mm", min: 0),
        "initial_layer_print_height": def("coFloat", "First layer height", "Height of the first layer.", cat: "Quality", level: "advanced", unit: "mm", min: 0),
        "seam_position": def("coEnum", "Seam position", "The start position to print each part of an outer wall.", cat: "Quality", level: "advanced",
                             values: ["nearest", "aligned", "back", "random"], labels: ["Nearest", "Aligned", "Back", "Random"]),
        "bridge_line_width": def("coFloatOrPercent", "Bridge", "Line width of the bridge. If expressed as a %, it is computed over the nozzle diameter.",
                                 cat: "Quality", level: "advanced", unit: "mm or %", min: 0, max: 100, maxLiteral: 10),
        // Strength
        "wall_loops": def("coInt", "Wall loops", "Number of walls of every layer.", cat: "Strength", level: "simple", min: 0, max: 1000),
        "sparse_infill_density": def("coPercent", "Sparse infill density", "Density of internal sparse infill. 100% turns all sparse infill into solid infill.",
                                     cat: "Strength", level: "simple", unit: "%", min: 0, max: 100),
        "sparse_infill_pattern": def("coEnum", "Sparse infill pattern", "Line pattern for internal sparse infill.", cat: "Strength", level: "simple",
                                     values: ["grid", "gyroid", "cubic", "lightning"], labels: ["Grid", "Gyroid", "Cubic", "Lightning"]),
        "top_shell_layers": def("coInt", "Top shell layers", "Number of top solid layers.", cat: "Strength", level: "simple", unit: "layers", min: 0),
        "bottom_shell_layers": def("coInt", "Bottom shell layers", "Number of bottom solid layers.", cat: "Strength", level: "simple", unit: "layers", min: 0),
        // Speed
        "outer_wall_speed": def("coFloat", "Outer wall", "Speed of the outermost, visible wall.", cat: "Speed", level: "advanced", unit: "mm/s", min: 1),
        "inner_wall_speed": def("coFloat", "Inner wall", "Speed of the inner walls.", cat: "Speed", level: "advanced", unit: "mm/s", min: 1),
        "sparse_infill_speed": def("coFloat", "Sparse infill", "Speed of internal sparse infill.", cat: "Speed", level: "advanced", unit: "mm/s", min: 1),
        "travel_speed": def("coFloat", "Travel", "Speed of travel, which is faster and without extrusion.", cat: "Speed", level: "advanced", unit: "mm/s", min: 1),
        "brim_type": def("coEnum", "Brim type", "The geometry of the brim around the base of the print.", cat: "Support", level: "simple",
                         values: ["no_brim", "auto_brim", "outer_only", "inner_only", "outer_and_inner"],
                         labels: ["No brim", "Auto", "Outer brim only", "Inner brim only", "Outer and inner brim"]),
        // Support
        "enable_support": def("coBool", "Enable support", "Enable support generation.", cat: "Support", level: "simple"),
        "support_type": def("coEnum", "Type", "Normal support is generated under overhangs. Tree support uses less material.", cat: "Support", level: "advanced",
                            values: ["normal(auto)", "tree(auto)", "normal(manual)"], labels: ["Normal (auto)", "Tree (auto)", "Normal (manual)"]),
        "support_threshold_angle": def("coInt", "Threshold angle", "Support will be generated for overhangs whose slope angle is below the threshold.",
                                       cat: "Support", level: "advanced", unit: "°", min: 0, max: 90),
        // No category: the hub could not place them, the app places them by which preset holds them.
        "support_base_pattern_spacing": def("coFloat", "Base pattern spacing", "Spacing between support lines.", level: "advanced", unit: "mm", min: 0),
        "wipe_distance": def("coFloats", "Wipe distance", "The distance of the nozzle wipe while retracting.", level: "advanced", unit: "mm", min: 0),
        // Filament: one value per extruder
        "nozzle_temperature": def("coInts", "Other layers", "Nozzle temperature for layers after the initial one.", level: "simple", unit: "℃", min: 0),
        "nozzle_temperature_initial_layer": def("coInts", "Initial layer", "Nozzle temperature for the first layer.", level: "simple", unit: "℃", min: 0),
        "filament_type": def("coStrings", "Type", "The material type of the filament.", level: "simple"),
        "filament_density": def("coFloats", "Density", "Filament density, for statistics only.", level: "advanced", unit: "g/cm³", min: 0),
        "filament_flow_ratio": def("coFloats", "Flow ratio", "The material may expand or shrink after being melted.", level: "advanced", min: 0.5, max: 1.5),
        "fan_min_speed": def("coPercents", "Min fan speed", "Part cooling fan speed will never go below this.", level: "advanced", unit: "%", min: 0, max: 100),
        "filament_retraction_length": def("coFloats", "Retraction length", "Retraction length for this filament.", level: "expert", unit: "mm", min: 0),
        // Printer
        "gcode_flavor": def("coEnum", "G-code flavor", "What kind of G-code the printer is compatible with.", level: "advanced",
                            values: ["marlin", "klipper", "reprapfirmware"], labels: ["Marlin", "Klipper", "RepRapFirmware"]),
        "nozzle_diameter": def("coFloats", "Nozzle diameter", "Diameter of the nozzle.", level: "simple", unit: "mm", min: 0),
        "machine_max_speed_x": def("coFloats", "Maximum speed X", "Maximum speed of the X axis.", cat: "Machine limits", level: "simple", unit: "mm/s", min: 0),
        "machine_max_acceleration_x": def("coFloats", "Maximum acceleration X", "Maximum acceleration of the X axis.", cat: "Machine limits", level: "simple", unit: "mm/s²", min: 0),
        "printable_area": def("coPoints", "Printable area", "Shape of the printable area.", level: "advanced"),
        "machine_start_gcode": def("coString", "Machine start G-code", "G-code run at the start of every print.", level: "advanced", multiline: true),
        "retraction_length": def("coFloats", "Length", "Retraction length of the printer.", level: "advanced", unit: "mm", min: 0),
        // A developer setting
        "gcode_comments": def("coBool", "Verbose G-code", "Add a comment to every line of G-code.", level: "develop"),
        // Upstream refuses this one on the command line (`nocli`), so a slice cannot carry it however it is sent.
        // The same fact keeps every print-host credential out of the list.
        "bbl_use_printhost": def("coBool", nil, nil, level: nil, settable: false, unsettable: "bookkeeping", scope: "machine"),
        // A point list, which the app edits as X and Y per point. It is also the mock's DOUBTED setting: the hub
        // gave it no UI level, which is the commonest doubt in the real schema (179 of 858) and one that never
        // stopped the customer editing anything.
        "bed_exclude_area": def("coPoints", "Bed exclude area", "Unprintable area of the bed.", level: nil,
                                reasons: ["no UI level"], scope: "machine", confident: false),
        // Orca's own read-only flag: the one kind of low-confidence setting the app keeps view-only.
        "printer_technology": def("coEnum", "Printer technology", "FFF or SLA.", level: "advanced", values: ["FFF", "SLA"],
                                  labels: ["FFF", "SLA"], editable: false, reasons: ["upstream marks it read-only"], readonly: true),
        // NOT PRINT SETTINGS AT ALL, and each says which sort it is: `arrange` moves objects on the plate,
        // `datadir` is a command-line option. Upstream declares both in the same file as the print settings.
        "arrange": def("coBool", "Arrange", "Arrange the objects on the plate.", level: "advanced",
                       settable: false, unsettable: "transform"),
        "datadir": def("coString", nil, nil, level: nil, settable: false, unsettable: "commandline"),
    ]

    /// WHICH PRESET FILE HOLDS EACH SETTING, from the mock's own two statements of it rather than a third list
    /// typed out beside them: the preset `source` map and `silentSettings`. A real schema carries a scope for 639
    /// of its 858 keys, and the screen needs it -- it is how the runner knows where to write a change to a
    /// setting no preset mentions, so without it the mock would show those as unchangeable when they are not.
    static let mockScopes: [String: String] = {
        var out = presetValues(machine: "Snapmaker U1 (0.4 nozzle)",
                               process: "0.20 Standard @Snapmaker U1 (0.4 nozzle)",
                               filament: "Snapmaker PLA Lite @U1").source
        for s in silentSettings { out[s.key] = s.scope }
        return out
    }()

    static func schemaData() -> Data {
        let all = MockOwnerSized.on ? MockOwnerSized.schemaKeys(adding: schemaKeys) : schemaKeys
        let keys = all.reduce(into: [String: Any]()) { acc, pair in
            var d = pair.value.merging(["key": pair.key]) { a, _ in a }
            if d["scope"] == nil, let scope = mockScopes[pair.key] { d["scope"] = scope }
            acc[pair.key] = d
        }
        let doc: [String: Any] = ["schema_format": 1, "orca_tag": "v2.4.2", "best_effort": true,
                                  "rename_map": ["enable_wipe_tower": "enable_prime_tower"],
                                  "keys": keys]
        return try! JSONSerialization.data(withJSONObject: doc)
    }

    // MARK: presets

    /// Which printers Orca has profiles for. Everything else gets `matched_models: []`.
    static func models(for printerId: String) -> (vendor: String, model: String, machines: [(String, String)])? {
        switch printerId {
        case "u1": return ("Snapmaker", "Snapmaker U1", [("Snapmaker U1 (0.4 nozzle)", "0.4"), ("Snapmaker U1 (0.6 nozzle)", "0.6")])
        case "sv08-max": return ("Sovol", "Sovol SV08 MAX", [("Sovol SV08 MAX 0.4 nozzle", "0.4")])
        default: return nil
        }
    }

    static func presetsData(printerId: String, mode: Mode) -> Data {
        var o: [String: Any] = ["printer": printerId, "matched_models": [Any](), "machine": [Any](), "process": [Any](), "filament": [Any]()]
        if mode != .noProfiles, let m = models(for: printerId) {
            // Named the way Orca names them (measured on the real Snapmaker U1 profiles): a print profile carries the
            // machine variant it was made for, "(0.4 nozzle)", and the shared filaments end "@System".
            let isU1 = m.model.contains("U1")
            let tag = isU1 ? "@Snapmaker U1" : "@SV08"
            let nozzle: (String) -> String = { isU1 ? " (\($0) nozzle)" : "" }
            o["matched_models"] = [["vendor": m.vendor, "model": m.model]]
            o["machine"] = m.machines.map { (name, variant) -> [String: Any] in
                ["name": name, "vendor": m.vendor, "printer_variant": variant, "nozzle_diameter": [variant]]
            }
            var process: [[String: Any]] = [
                ["name": "0.20 Standard \(tag)\(nozzle("0.4"))", "vendor": m.vendor, "compatible": "yes"],
                ["name": "0.12 Fine \(tag)\(nozzle("0.4"))", "vendor": m.vendor, "compatible": "yes"],
                ["name": "0.28 Extra Draft \(tag)\(nozzle("0.4"))", "vendor": m.vendor, "compatible": "unverified"],
            ]
            if isU1 { process.append(["name": "0.20 Standard \(tag)\(nozzle("0.6"))", "vendor": m.vendor, "compatible": "yes"]) }
            o["process"] = process
            o["filament"] = [
                ["name": "Snapmaker PLA Lite @U1", "vendor": m.vendor, "compatible": "yes"],
                ["name": "Generic PLA @System", "vendor": "OrcaFilamentLibrary", "compatible": "yes"],
                ["name": "Generic PETG @System", "vendor": "OrcaFilamentLibrary", "compatible": "yes"],
                ["name": "eSUN PLA+ @System", "vendor": "OrcaFilamentLibrary", "compatible": "unverified"],
            ]
        }
        return try! JSONSerialization.data(withJSONObject: o)
    }

    /// What the chosen presets hold. The layer height follows the process name ("0.12mm Fine" holds 0.12), so a test can
    /// see that choosing another preset changes what the screen shows.
    static func presetValues(machine: String, process: String, filament: String) -> (values: [String: Any], source: [String: String]) {
        let layer = String(process.prefix { $0.isNumber || $0 == "." })
        let processVals: [String: Any] = [
            "layer_height": layer,
            "wall_loops": "3", "sparse_infill_density": "15%", "sparse_infill_pattern": "gyroid",
            "outer_wall_speed": "200", "inner_wall_speed": "300", "sparse_infill_speed": "270",
            "enable_support": "0", "support_type": "tree(auto)", "brim_type": "no_brim",
            "support_base_pattern_spacing": "2.5", "gcode_comments": "0",
            // Held by the preset but absent from the schema, as 30 of a real U1 preset's keys are.
            "wall_infill_order": "inner wall/outer wall/infill",
        ]
        let filamentVals: [String: Any] = [
            "nozzle_temperature": ["220", "220"], "nozzle_temperature_initial_layer": ["225", "225"],
            "filament_type": [filament.contains("PETG") ? "PETG" : "PLA", filament.contains("PETG") ? "PETG" : "PLA"],
            "filament_flow_ratio": ["0.98", "0.98"],
            "filament_retraction_length": ["0.8", "0.8"], "bbl_use_printhost": "0",
            "filament_retraction_speed": ["30", "30"],
        ]
        let machineVals: [String: Any] = [
            "gcode_flavor": "klipper", "nozzle_diameter": machine.contains("0.6") ? ["0.6"] : ["0.4"],
            "machine_max_speed_x": ["500", "200"], "machine_max_acceleration_x": ["20000", "20000"],
            "printable_area": ["0x0", "270x0", "270x270", "0x270"],
            "machine_start_gcode": "M140 S[bed_temperature_initial_layer_single]\nM104 S[nozzle_temperature_initial_layer]\nG28\nG1 Z0.3 F600",
            "retraction_length": ["0.8"], "bed_exclude_area": ["0x0"], "printer_technology": "FFF",
        ]
        var values: [String: Any] = [:]
        var source: [String: String] = [:]
        for (kind, dict) in [("process", processVals), ("filament", filamentVals), ("machine", machineVals)] {
            for (k, v) in dict { values[k] = v; source[k] = kind }
        }
        return (values, source)
    }

    /// What Orca uses for settings the presets are silent about, with the preset file each lives in. On a real U1 preset
    /// that is 365 of the 592 settings a slice can change; here a representative handful, one of each kind.
    static let silentSettings: [(key: String, value: Any, scope: String)] = [
        ("initial_layer_print_height", "0.2", "process"), ("seam_position", "aligned", "process"),
        ("bridge_line_width", "100%", "process"), ("top_shell_layers", "5", "process"), ("bottom_shell_layers", "4", "process"),
        ("travel_speed", "500", "process"), ("support_threshold_angle", "30", "process"), ("wipe_distance", ["1", "1"], "process"),
        ("filament_density", ["1.24", "1.24"], "filament"), ("fan_min_speed", ["100", "100"], "filament"),
    ]

    /// The value in force before any change: what the preset holds, else what Orca uses.
    static func effectiveValues(machine: String, process: String, filament: String) -> [String: Any] {
        var v = presetValues(machine: machine, process: process, filament: filament).values
        for s in silentSettings { v[s.key] = s.value }
        return v
    }

    static func presetValuesData(machine: String, process: String, filament: String, vendor: String, mode: Mode = .normal) -> Data {
        let p = presetValues(machine: machine, process: process, filament: filament)
        func preset(_ name: String, _ kind: String) -> [String: Any] { ["name": name, "kind": kind, "vendor": vendor, "chain": [name], "key_count": 0] }
        var o: [String: Any] = [
            "machine": preset(machine, "machine"), "process": preset(process, "process"),
            "filament": [preset(filament, "filament")], "values": p.values, "source": p.source]
        switch mode {
        case .noDefaults: break                                  // a hub from before the hub could ask Orca
        case .defaultsFail:
            o["defaults_error"] = "OrcaSlicer failed with exit code 232 and printed no explanation."
        default:
            o["defaults"] = Dictionary(uniqueKeysWithValues: silentSettings.map { ($0.key, $0.value) })
            var src = p.source
            for s in silentSettings { src[s.key] = s.scope }
            o["source"] = src
            o["unrecognised"] = ["wall_infill_order"]            // held by the preset, not defined by this Orca
        }
        return try! JSONSerialization.data(withJSONObject: o)
    }

    // MARK: jobs

    static let baseSeconds = 11_520          // 3 h 12 min
    static let baseGrams = 28.4

    private static func resultJSON(_ r: SliceRequest, changes: Int, job: String) -> [String: Any] {
        // A demo plate of N copies (`...#copies=N`, as the demo hub names them) costs N times one copy, so a full plate of nine is long.
        let copies = max(1, r.modelPath.components(separatedBy: "#copies=").last.flatMap(Int.init) ?? 1)
        let t = (baseSeconds + 600 * changes) * copies
        let g = (baseGrams + 1.5 * Double(changes)) * Double(copies)
        var effects: [String: Any] = [:]
        for (k, v) in r.overrides { effects[k] = ["requested": v.wire, "resolved": v.wire, "applied": true, "preset": "process"] }
        return ["ok": true, "error": NSNull(), "gcode_path": "/Users/alex/.local/share/printerpilot/slicer/jobs/\(job)-candidate/plate_1.gcode",
                "predicted_time_s": t, "filament_g": g, "filament_mm": g * 335, "filament_cost": (g * 0.02 * 100).rounded() / 100,
                "layer_count": 250, "object_height_mm": 50.0, "warnings": [String](), "plate_count": 1,
                "override_effects": effects, "exit_code": 0, "duration_s": 41.2, "resolved_setting_count": 640]
    }

    private static func failureJSON() -> [String: Any] {
        ["ok": false, "gcode_path": NSNull(), "warnings": [String](), "plate_count": 1, "override_effects": [String: Any](),
         "error": ["kind": "conflict",
                   "message": "Orca found a slicing-result conflict on the plate (objects collide or overlap on the same G-code path). Orca's own message is attached.",
                   "exit_code": 252, "recognised": "gcode path conflicts found", "stdout": "",
                   "stderr": "[error] gcode path conflicts found between object 1 and object 2\n", "log": "[2025-08-23 10:00:01] slicing plate 1\n[error] gcode path conflicts found\n"]]
    }

    /// The canned answer to an ask: one ordinary change applied, and the job started.
    static func askData() -> Data {
        let o: [String: Any] = [
            "started": true, "message": "Tried 1 change; the plan below shows what each did.",
            "changes": [["key": "wall_loops", "label": "Wall loops", "from": 2, "to": "4", "unit": "",
                         "why": "thin parts need more outlines", "sentence": "Wall loops: 2 to 4. thin parts need more outlines"]],
            "ai": ["refused": NSNull(), "refused_edits": [Any](), "needs_confirmation": [Any](), "presets": [String: Any](),
                   "undo": ["restores": ["wall_loops": 2], "how": "Nothing is saved."]]]
        return try! JSONSerialization.data(withJSONObject: o)
    }

    static func jobData(id: String, request r: SliceRequest, polls: Int, mode: Mode) -> Data {
        let changed = r.overrides.count
        let hasPlan = changed > 0
        var state = "running", stage = "slicing", percent: Any = NSNull(), phase = hasPlan ? "baseline" : "candidate", message = ""
        var extra: [String: Any] = [:]
        switch (mode, polls) {
        case (.hold, _): break
        case (_, 0): state = "queued"; stage = "queued"; message = "waiting for the slicer"
        case (_, 1): stage = "preparing"; percent = 5.0; message = "writing the settings files"
        case (_, 2): percent = 40.0; message = "slicing"
        case (_, 3): percent = 70.0; message = "slicing"; phase = "candidate"
        default:
            phase = "candidate"
            if mode == .sliceFails {
                state = "failed"; stage = "failed"; message = "Orca found a slicing-result conflict on the plate."
                extra["result"] = failureJSON()
            } else {
                state = "done"; stage = "done"; percent = 100.0; message = "finished"
                extra["result"] = resultJSON(r, changes: changed, job: id)
                if !r.mix.isEmpty { extra["mix"] = MockOrcaMix.jobMix(r, colours: ["#E04848", "#1A1A1F", "#F5F5F5", "#4285F4"]) }
                if hasPlan { extra["baseline"] = resultJSON(SliceRequest(modelPath: r.modelPath, printerId: r.printerId, vendor: r.vendor,
                                                                          machine: r.machine, process: r.process, filament: r.filament,
                                                                          overrides: [:]), changes: 0, job: id) }
            }
        }
        var o: [String: Any] = [
            "job_id": id, "state": state, "phase": phase,
            "progress": ["stage": stage, "percent": percent, "message": message, "elapsed_s": Double(polls) * 1.0],
            "request": ["model": (r.modelPath as NSString).lastPathComponent, "machine": r.machine, "process": r.process,
                        "filament": [r.filament], "overrides": r.overrides.mapValues(\.wire), "locks": [String]()],
            "has_plan": hasPlan && state == "done"]
        for (k, v) in extra { o[k] = v }
        return try! JSONSerialization.data(withJSONObject: o)
    }

    static func planData(id: String, request r: SliceRequest) -> Data {
        let base = effectiveValues(machine: r.machine, process: r.process, filament: r.filament)
        let changes: [[String: Any]] = r.overrides.keys.sorted().map { k in
            ["key": k, "label": (schemaKeys[k]?["label"] as? String) ?? k, "old": base[k] ?? NSNull(), "new": r.overrides[k]!.wire,
             "why": NSNull(), "unexplained": true]
        }
        let n = changes.count
        func delta(_ b: Double, _ per: Double) -> [String: Any] { ["before": b, "after": b + per * Double(n), "delta": per * Double(n), "percent": 1.0] }
        let flags: [[String: Any]] = n >= 2 ? [["kind": "long_bridge", "object": "Object 1", "layer": 120, "layer_end": 120, "z_mm": 24.0,
                                                "measurement": [String: Any](),
                                                "message": "Object 1 has an unsupported bridge about 34 mm long at layer 120, which may sag."]] : []
        let card: [String: Any] = [
            "ok": true, "changes": changes, "not_applied": [Any](), "lock_violations": [Any](), "locked": [String](),
            "deltas": ["time_s": delta(Double(baseSeconds), 600), "grams": delta(baseGrams, 1.5), "cost": ["known": false],
                       "layers": ["before": 250, "after": 250, "delta": 0, "percent": 0.0]],
            "risks": ["baseline": ["flags": [Any](), "flag_count": 0], "candidate": ["flags": flags, "flag_count": flags.count]],
            "summary": "\(n) setting(s) changed; time 3h 12m to \(3 + (12 + 10 * n) / 60)h \((12 + 10 * n) % 60)m."]
        return try! JSONSerialization.data(withJSONObject: ["job_id": id, "plan": card])
    }
}

extension MockHub {
    /// For tests: make the queue go away between a slice finishing and the customer adding it.
    func setQueueAvailable(_ on: Bool) { queueAvailable = on }

    func slicerGuard() throws {
        if slicerMode == .unavailable { throw HubError.notFound }
    }

    func slicerSchema() async throws -> SlicerSchema {
        try await hangIfAsked()
        try slicerGuard()
        if slicerMode == .noSchema {
            throw SlicerFailure(status: 404, reason: "No Orca settings schema has been generated on this hub yet.",
                                fix: "Run: python -m printerpilot_hub.slicer.schema --source PrintConfig.cpp --out <data dir>/slicer/ --tag <orca tag>")
        }
        return try SlicerWire.schema(from: MockSlicer.schemaData())
    }

    func slicerPresets(printerId: String) async throws -> SlicerPresets {
        try await hangIfAsked()
        try slicerGuard()
        guard db.contains(where: { $0.id == printerId }) else { throw SlicerFailure(status: 404, reason: "No such printer.", fix: "") }
        var p = try SlicerWire.presets(from: MockSlicer.presetsData(printerId: printerId, mode: slicerMode))
        if let e = slicerEngineOverride[printerId] { p.engine = e }
        return p
    }

    /// TEST SEAM: answer the presets for `printerId` as the hub does for a Bambu Studio printer (the H3C).
    func setSlicerEngineForTest(_ engine: String?, printerId: String) { slicerEngineOverride[printerId] = engine }

    func slicerPresetValues(printerId: String, machine: String, process: String, filament: String) async throws -> SlicerPresetValues {
        try slicerGuard()
        if slicerMode == .noPresetValues { throw HubError.notFound }
        let vendor = MockSlicer.models(for: printerId)?.vendor ?? ""
        return try SlicerWire.presetValues(from: MockSlicer.presetValuesData(machine: machine, process: process, filament: filament, vendor: vendor, mode: slicerMode))
    }

    /// Test seam: the next answers `askSlice` gives, in order.
    func scriptAsk(_ answers: [Data]) { askSliceAnswers = answers }

    func askSlice(_ request: SliceRequest) async throws -> AskSliceAnswer {
        try slicerGuard()
        askCalls.append(request)
        let data = askSliceAnswers.isEmpty ? MockSlicer.askData() : askSliceAnswers.removeFirst()
        var a = try SlicerWire.askAnswer(from: data)
        if a.started {
            // The job is the hub's slice WITH the assistant's changes, exactly as the real route submits it.
            var r = request
            r.askText = nil
            for c in a.changes where !c.isPreset { r.overrides[c.key] = c.to }
            let id = "mockslice-\(sliceJobs.count + 1)"
            sliceJobs[id] = (r, 0)
            a.job = try SlicerWire.job(from: MockSlicer.jobData(id: id, request: r, polls: 0, mode: slicerMode))
        }
        return a
    }

    func startSlice(_ request: SliceRequest) async throws -> SlicerJob {
        try slicerGuard()
        sliceCalls.append(request)
        // THE DOOR, as the real hub has it: an assistant proposal reaches the slice only with a yes to that exact value.
        var request = request
        for p in request.proposals {
            guard request.confirmed.contains(AskConfirm(key: p.key, value: p.value)) else {
                throw SlicerFailure(status: 422, reason: "Some changes need your yes first, so nothing was sliced.",
                                    fix: "Send the same request again with confirmed listing each as {key, value} once you have said yes to that value.")
            }
            request.overrides[p.key] = .one(p.value)
        }
        request.proposals = []; request.confirmed = []
        // The hub's rule: a different OrcaSlicer from the one the settings list is for refuses every slice.
        if orcaMatches == false {
            let v = MockOrcaMix.versionCheck(false)
            throw SlicerFailure(status: 409, reason: v["message"] as? String ?? "", fix: v["fix"] as? String ?? "")
        }
        if !request.mix.isEmpty, slicerEngineOverride[request.printerId] == SlicerPresets.bambuStudio {
            // A Bambu Studio printer (the H3C) mixes with Bambu Studio, whatever OrcaSlicer can do (hub).
            if !mockBambuStudioInstalled {
                throw SlicerFailure(status: 409, reason: MockOrcaMix.bambuMissingReason + " Nothing was sliced.", fix: MockOrcaMix.bambuMissingFix)
            }
        } else if !request.mix.isEmpty, !mockCanMix {
            throw SlicerFailure(status: 409, reason: MockOrcaMix.mixRefusalReason + " Nothing was sliced.", fix: MockOrcaMix.mixRefusalFix)
        }
        if slicerMode == .refuseSlice {
            throw SlicerFailure(status: 422, reason: "Some requested changes were refused.", fix: "Fix or remove them and try again.",
                                rejected: [.init(key: "wall_loops", reason: "Wall loops is locked, so it cannot be changed.")])
        }
        if slicerMode == .refuseAtLimit {
            // The real hub's 422, as `slicer_slice` writes it (RequestError with limit_issues and options), decoded the real way.
            _ = try SlicerWire.result(status: 422, data: Data(MockSlicer.limitRefusal.utf8))
        }
        let id = "mockslice-\(sliceJobs.count + 1)"
        sliceJobs[id] = (request, 0)
        return try SlicerWire.job(from: MockSlicer.jobData(id: id, request: request, polls: 0, mode: slicerMode))
    }

    /// The mock's cancel: the job is forgotten as the hub's is marked cancelled; `sliceCancels` records the ids.
    func cancelSlice(jobId: String) async throws {
        try slicerGuard()
        guard sliceJobs[jobId] != nil else { throw SlicerFailure(status: 404, reason: "No such slicing job.", fix: "") }
        sliceCancels.append(jobId)
    }

    func sliceJob(id: String) async throws -> SlicerJob {
        try slicerGuard()
        if slicerMode == .forgetsJob { throw SlicerFailure(status: 404, reason: "No such slicing job.", fix: "") }
        if slicerMode == .dropsConnection { throw HubError.transport("The network connection was lost.") }
        guard var j = sliceJobs[id] else { throw SlicerFailure(status: 404, reason: "No such slicing job.", fix: "") }
        j.polls += 1
        sliceJobs[id] = j
        return try SlicerWire.job(from: MockSlicer.jobData(id: id, request: j.request, polls: j.polls, mode: slicerMode))
    }

    // MARK: My presets, as the hub keeps them: unique names per printer ignoring case, most recently changed first.

    func myPresets(printerId: String) async throws -> [MyPreset] {
        try slicerGuard()
        return myPresetStore.filter { $0.printer == printerId }.reversed()
    }

    func createMyPreset(_ draft: MyPresetDraft) async throws -> MyPreset {
        try slicerGuard()
        let name = MyPresetRules.clean(draft.name ?? ""), printer = draft.printer ?? ""
        if let why = MyPresetRules.problem(name: name, printer: printer, existing: myPresetStore) {
            throw SlicerFailure(status: name.isEmpty ? 422 : 409, reason: why, fix: "Choose another name.")
        }
        let now = ISO8601DateFormatter().string(from: Date())
        let p = MyPreset(id: "mp-\(myPresetStore.count + 1)-\(UUID().uuidString.prefix(6))", name: name, printer: printer,
                         vendor: draft.vendor, machine: draft.machine, process: draft.process, filament: draft.filament ?? [],
                         overrides: draft.overrides ?? [:], note: draft.note, createdAt: now, updatedAt: now)
        myPresetStore.append(p)
        return p
    }

    func updateMyPreset(id: String, _ draft: MyPresetDraft) async throws -> MyPreset {
        try slicerGuard()
        guard let i = myPresetStore.firstIndex(where: { $0.id == id }) else {
            throw SlicerFailure(status: 404, reason: "There is no saved preset with that id.", fix: "")
        }
        var p = myPresetStore[i]
        if let n = draft.name {
            if let why = MyPresetRules.problem(name: n, printer: p.printer, existing: myPresetStore, except: id) {
                throw SlicerFailure(status: 409, reason: why, fix: "Choose another name.")
            }
            p.name = MyPresetRules.clean(n)
        }
        if let m = draft.machine { p.machine = m }
        if let pr = draft.process { p.process = pr }
        if let f = draft.filament { p.filament = f }
        if let o = draft.overrides { p.overrides = o }
        if let n = draft.note { p.note = n }
        p.updatedAt = ISO8601DateFormatter().string(from: Date())
        myPresetStore.remove(at: i); myPresetStore.append(p)
        return p
    }

    func deleteMyPreset(id: String) async throws {
        try slicerGuard()
        guard myPresetStore.contains(where: { $0.id == id }) else {
            throw SlicerFailure(status: 404, reason: "There is no saved preset with that id.", fix: "")
        }
        myPresetStore.removeAll { $0.id == id }
    }

    /// Test seam: start with these presets.
    func seedMyPresets(_ p: [MyPreset]) { myPresetStore = p }

    /// Two cubes in a project, one object in an STL, as the real route lists them. The second cube already carries its own
    /// wall count and a height range, so a screen can show what a file brings with it.
    func sliceObjects(modelPath: String, plate: Int?, presets: SliceObjectsPresets?) async throws -> SliceObjects {
        try slicerGuard()
        let stl = modelPath.lowercased().hasSuffix(".stl")
        var json: [String: Any] = stl
            ? ["model": (modelPath as NSString).lastPathComponent, "kind": "stl", "project": false,
               "objects": [["id": 1, "index": 1, "name": (modelPath as NSString).lastPathComponent, "parts": [], "overrides": [:],
                            "ranges": [], "instances": 1, "plates": [1], "size_mm": [20, 20, 20]]]]
            : ["model": (modelPath as NSString).lastPathComponent, "kind": "3mf", "project": true,
               "objects": [["id": 2, "index": 1, "name": "Cube A", "parts": [], "overrides": [:], "ranges": [], "instances": 1, "plates": [1]],
                           ["id": 5, "index": 2, "name": "Cube B", "parts": [["id": 6, "name": "cube.stl", "type": "normal_part", "overrides": [:]]],
                            "overrides": ["wall_loops": "4"],
                            "ranges": [["from_mm": 8, "to_mm": 14, "overrides": ["sparse_infill_density": "100%", "layer_height": "0.2"]]],
                            "instances": 1, "plates": [1]]]]
        // What the real hub advertises (hub/printerpilot_hub/server.py slicer_objects, PLAN C3).
        var paint: [String: Any] = ["kinds": ["supports", "seam", "colour", "fuzzy_skin"], "modes": ["enforce", "block", "erase"],
                                    "kind_modes": ["supports": ["enforce", "block", "erase"], "seam": ["enforce", "block", "erase"],
                                                   "colour": ["enforce", "erase"], "fuzzy_skin": ["enforce", "erase"]],
                                    "radius_mm": [0.2, 100], "max_points": 20000, "frame": "plate_mm"]
        // With the slice's presets, the colour picker (C3b): the U1's four heads, two loaded (black, white) as the live U1
        // reports them, the other two the preset's own colour, as the real route names them.
        if let presets {
            let four = presets.filaments + Array(repeating: presets.filaments.last ?? "Snapmaker PLA @U1", count: max(0, 4 - presets.filaments.count))
            paint["filament_limit"] = 4
            paint["filaments"] = zip([("#000000", "black"), ("#FFFFFF", "white"), ("#F2754E", "coral"), ("#F2754E", "coral")], four)
                .enumerated().map { i, pair in ["number": i + 1, "colour": pair.0.0, "name": pair.0.1, "preset": pair.1] as [String: Any] }
        }
        json["paint"] = paint
        return try SlicerWire.sliceObjects(from: JSONSerialization.data(withJSONObject: json))
    }
    /// Orca's calibration list as the real route answers it for a Klipper printer, cut to two tests and one not offered.
    func calibrations(printerId: String, filament: String?) async throws -> CalibrationList {
        try slicerGuard()
        guard db.contains(where: { $0.id == printerId }) else { throw SlicerFailure(status: 404, reason: "No such printer.", fix: "") }
        return try SlicerWire.calibrations(from: JSONSerialization.data(withJSONObject: MockSlicer.calibrationsJSON))
    }

    func startCalibration(test: String, body: Data) async throws -> SlicerJob {
        try slicerGuard()
        let o = (try JSONSerialization.jsonObject(with: body) as? [String: Any]) ?? [:]
        calibrationCalls.append((test, o))
        if (o["params"] as? [String: Any])?["start"] as? Int == 999 {
            throw SlicerFailure(status: 422, reason: "999 °C is hotter than this printer's nozzle can go (300 °C).", fix: "Choose a lower start.")
        }
        let id = "mockcalib-\(sliceJobs.count + 1)"
        let req = SliceRequest(modelPath: "/calib/\(test).3mf", printerId: (o["printer"] as? String) ?? "", vendor: nil,
                               machine: "Snapmaker U1 (0.4 nozzle)", process: "0.20 Standard @Snapmaker U1 (0.4 nozzle)",
                               filament: (o["filament"] as? String) ?? "", overrides: [:])
        sliceJobs[id] = (req, 0)
        var job = try SlicerWire.job(from: MockSlicer.jobData(id: id, request: req, polls: 0, mode: slicerMode))
        job.calibration = SlicerWire.calibrationRun(MockSlicer.calibrationRunJSON(test))
        return job
    }

    func slicePlan(jobId: String) async throws -> SlicePlan {
        try slicerGuard()
        guard let j = sliceJobs[jobId] else { throw SlicerFailure(status: 404, reason: "No such slicing job.", fix: "") }
        guard !j.request.overrides.isEmpty else {
            throw SlicerFailure(status: 404, reason: "This job changed no settings, so there is nothing to compare.", fix: "")
        }
        return try SlicerWire.plan(from: MockSlicer.planData(id: jobId, request: j.request))
    }
}

// MARK: Calibration prints, in the real route's shape (`GET /v1/slicer/calibrations` on a Snapmaker U1, cut down)

extension MockSlicer {
    static let calibrationsJSON: [String: Any] = [
        "calib_models": "/Applications/OrcaSlicer.app/Contents/Resources/calib",
        "tests": [
            ["id": "temperature_tower", "name": "Temperature tower", "group": "temperature",
             "what_it_tells_you": "Which nozzle temperature this filament prints best at: each 10 mm block is printed 5 °C cooler than the one below it.",
             "how_to_read": "Each block is labelled with its temperature. Pick the block with the cleanest overhangs, the least stringing and the best bridge; that is the temperature to put in the filament profile.",
             "available": true,
             "params": [["key": "start", "label": "Hottest (bottom block)", "unit": "°C", "kind": "integer", "default": 230, "min": 160, "max": 500, "step": 5, "multiple_of": 5],
                        ["key": "end", "label": "Coolest (top block)", "unit": "°C", "kind": "integer", "default": 190, "min": 155, "max": 495, "step": 5, "multiple_of": 5],
                        ["key": "brim", "label": "Brim", "unit": "", "kind": "bool", "default": false,
                         "help": "Off unless you turn it on. Orca puts a 5 mm brim on this tower; turn it on if tall narrow prints come loose on your bed."]]],
            ["id": "flow_pass1", "name": "Flow rate, first pass", "group": "flow",
             "what_it_tells_you": "How much to raise or lower the filament's flow ratio: nine squares, each printed with a different flow.",
             "how_to_read": "Feel the top of each square. Pick the smoothest one, with no gaps and no ridges; its number is the change to make to the flow ratio.",
             "available": true,
             "params": [["key": "top_surface_pattern", "label": "Top surface pattern", "unit": "", "kind": "choice", "default": "archimedeanchords",
                         "choices": [["value": "archimedeanchords", "label": "Archimedean chords"], ["value": "monotonic", "label": "Monotonic"]]]]],
            ["id": "pressure_advance_tower", "name": "Pressure advance tower", "group": "pressure_advance",
             "what_it_tells_you": "The pressure advance value for this filament.", "how_to_read": "Find the height where the corners are sharpest.",
             "available": false, "why_not": "A Bambu printer sets pressure advance itself, so this test is not offered for it.", "params": []],
        ],
        "not_offered": [["id": "retraction_tower", "name": "Retraction tower",
                         "why_not": "Retraction length is not a setting a height range can carry."]],
    ]

    static func calibrationRunJSON(_ test: String) -> [String: Any] {
        ["test": test, "name": "Temperature tower", "how_to_read": "Pick the block with the cleanest overhangs.", "height_mm": 50,
         "bands": [["from_mm": 0, "to_mm": 10, "value": 230, "unit": "°C", "gcode": "M104 S230"],
                   ["from_mm": 10, "to_mm": 20, "value": 225, "unit": "°C", "gcode": "M104 S225"]],
         "notes": ["The top layer is held at the ending value."], "verified": ["ok": true, "message": "Every band's command is in the G-code."]]
    }
}
