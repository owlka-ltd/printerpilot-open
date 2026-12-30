import Foundation

/// ONE OBJECT'S OWN SETTINGS AND HEIGHT RANGES (PLAN C2): OrcaSlicer's per-object settings and its "from 20 mm to 30 mm use
/// these" modifiers, from the phone. `POST /v1/slicer/objects` lists a model's objects (read-only); `POST /v1/slicer/slice`
/// takes `objects: [{id, overrides, ranges}]` and the hub writes them into a temporary copy of the project in Orca's own form
/// (`hub/printerpilot_hub/slicer/object_settings.py`, docs/HUB-API-CONTRACT.md). The customer's file is never changed.
/// Parsed by hand, as the rest of the slicer wire: setting names are Orca's own and must not be key-converted.
struct SliceObjects: Equatable {
    var model: String
    var kind: String
    /// True when the file is already an Orca project (its object ids are Orca's own).
    var project: Bool
    var objects: [SliceObject]
    /// Which settings one object, and one height range, may carry, when the hub says (a later hub may send them). nil:
    /// the app's copy of Orca's own split is used (`ObjectSettingKeys`).
    var objectKeys: Set<String>?
    var rangeKeys: Set<String>?
    /// What this hub can paint on the model (PLAN C3); nil from a hub that cannot, so no painting is offered.
    var paint: PaintCapabilities? = nil
    /// The colour brush's filaments (C3b), when the request named the slice's presets.
    var paintFilaments: PaintFilaments? = nil
}

struct SliceObject: Identifiable, Equatable {
    struct Part: Equatable { var id: Int; var name: String; var type: String; var overrides: [String: SettingValue] }
    var id: Int
    var index: Int
    var name: String
    var parts: [Part]
    /// The settings the object already carries in the file.
    var overrides: [String: SettingValue]
    /// Its height ranges as the file has them.
    var ranges: [HeightRange]
    var instances: Int?
    var plates: [Int]
    /// `[x, y, z]` mm for an STL; nil for a 3MF.
    var sizeMm: [Double]?
}

/// "From 20 mm to 30 mm use these settings".
struct HeightRange: Equatable, Identifiable {
    var id = UUID()
    var fromMm: Double
    var toMm: Double
    var overrides: [String: SettingValue]

    static func == (a: HeightRange, b: HeightRange) -> Bool {
        a.fromMm == b.fromMm && a.toMm == b.toMm && a.overrides == b.overrides
    }

    var wire: [String: Any] { ["from_mm": fromMm, "to_mm": toMm, "overrides": overrides.mapValues(\.wire)] }

    /// "20 to 30 mm".
    var title: String { "\(ObjectSettingRules.mm(fromMm)) to \(ObjectSettingRules.mm(toMm)) mm" }
}

/// What a slice asks of one object: its own changes (`nil` removes one the file carries) and, when sent, the WHOLE set of
/// height ranges it should have.
struct SliceObjectRequest: Equatable {
    var id: Int
    var overrides: [String: SettingValue?] = [:]
    /// nil leaves the file's ranges as they are; `[]` removes them all.
    var ranges: [HeightRange]?

    var wire: [String: Any] {
        var o: [String: Any] = ["id": id]
        if !overrides.isEmpty { o["overrides"] = overrides.mapValues { $0.map(\.wire) ?? NSNull() } }
        if let ranges { o["ranges"] = ranges.map(\.wire) }
        return o
    }
}

extension SlicerWire {
    static func sliceObjects(from data: Data) throws -> SliceObjects {
        guard let o = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw HubError.decoding("the hub's object list was not a JSON object")
        }
        func values(_ any: Any?) -> [String: SettingValue] {
            var out: [String: SettingValue] = [:]
            for (k, v) in (any as? [String: Any]) ?? [:] { if let sv = SettingValue(json: v) { out[k] = sv } }
            return out
        }
        func int(_ any: Any?) -> Int? { (any as? NSNumber)?.intValue ?? (any as? String).flatMap { Int($0) } }
        let objects: [SliceObject] = ((o["objects"] as? [[String: Any]]) ?? []).compactMap { j in
            guard let id = int(j["id"]) else { return nil }
            let parts = ((j["parts"] as? [[String: Any]]) ?? []).compactMap { p -> SliceObject.Part? in
                guard let pid = int(p["id"]) else { return nil }
                return .init(id: pid, name: (p["name"] as? String) ?? "", type: (p["type"] as? String) ?? "", overrides: values(p["overrides"]))
            }
            let ranges = ((j["ranges"] as? [[String: Any]]) ?? []).compactMap { r -> HeightRange? in
                guard let a = (r["from_mm"] as? NSNumber)?.doubleValue, let b = (r["to_mm"] as? NSNumber)?.doubleValue else { return nil }
                return HeightRange(fromMm: a, toMm: b, overrides: values(r["overrides"]))
            }
            return SliceObject(id: id, index: int(j["index"]) ?? id, name: (j["name"] as? String) ?? "Object \(id)", parts: parts,
                               overrides: values(j["overrides"]), ranges: ranges, instances: int(j["instances"]),
                               plates: ((j["plates"] as? [Any]) ?? []).compactMap(int),
                               sizeMm: (j["size_mm"] as? [NSNumber])?.map(\.doubleValue))
        }
        return SliceObjects(model: (o["model"] as? String) ?? "", kind: (o["kind"] as? String) ?? "",
                            project: (o["project"] as? Bool) ?? false, objects: objects,
                            objectKeys: (o["object_keys"] as? [String]).map(Set.init),
                            rangeKeys: (o["range_keys"] as? [String]).map(Set.init),
                            paint: PaintCapabilities.parse(o["paint"]), paintFilaments: PaintFilaments.parse(o["paint"]))
    }
}

/// The rules the screen applies before asking, so a refusal the hub would make is said beside the control instead.
enum ObjectSettingRules {
    /// "20", "20.5".
    static func mm(_ v: Double) -> String {
        v.rounded() == v ? String(format: "%.0f", v) : String(format: "%.2f", v).replacingOccurrences(of: #"0+$"#, with: "", options: .regularExpression)
    }

    /// Why a height range cannot be added (the hub's own refusals, said first), or nil.
    static func rangeProblem(from: Double, to: Double, existing: [HeightRange], height: Double?, except: UUID? = nil) -> String? {
        if !from.isFinite || !to.isFinite || from < 0 { return "Give the range a start and an end in millimetres, from 0 up." }
        if to <= from { return "The end of the range has to be above its start." }
        if let h = height, from >= h { return "The range starts above the top of the object (\(mm(h)) mm)." }
        if existing.contains(where: { $0.id != except && from < $0.toMm && $0.fromMm < to }) {
            return "It overlaps another range on this object. Ranges cannot overlap."
        }
        return nil
    }

    /// One object row's words: "2 own settings · 1 height range" or "Uses the print's settings".
    static func summary(own: Int, ranges: Int) -> String {
        var parts: [String] = []
        if own > 0 { parts.append(own == 1 ? "1 own setting" : "\(own) own settings") }
        if ranges > 0 { parts.append(ranges == 1 ? "1 height range" : "\(ranges) height ranges") }
        return parts.isEmpty ? "Uses the print's settings" : parts.joined(separator: " \u{00B7} ")
    }
}

/// WHICH SETTINGS ONE OBJECT MAY CARRY, AND WHICH ONE HEIGHT RANGE MAY: OrcaSlicer's own split (`PrintObjectConfig` and
/// `PrintRegionConfig` in its `PrintConfig.hpp`), the SAME key-name list the hub checks against
/// (`hub/printerpilot_hub/slicer/data/orca-object-keys-v2.4.2.json`; a unit test fails if the two drift). Key names only:
/// facts, no Orca wording. A height range may carry the region settings plus `layer_height`. The hub still checks every
/// request and refuses what it will not take in its own words, which the screen shows. A hub that sends its own lists in
/// the objects reply is believed instead.
enum ObjectSettingKeys {
    static let orcaTag = "v2.4.2"
    static let object: Set<String> = [
        "adaptive_layer_height", "bridge_acceleration", "bridge_no_support", "brim_ears_detection_length",
        "brim_ears_max_angle", "brim_flow_ratio", "brim_object_gap", "brim_type", "brim_use_efc_outline", "brim_width",
        "calib_flowrate_topinfill_special_order", "default_acceleration", "default_jerk", "default_junction_deviation",
        "detect_narrow_internal_solid_infill", "dont_filter_internal_bridges", "elefant_foot_compensation",
        "elefant_foot_compensation_layers", "elefant_foot_layers_density", "enable_extra_bridge_layer", "enable_support",
        "enforce_support_layers", "flush_into_infill", "flush_into_objects", "flush_into_support", "gap_fill_target",
        "independent_support_layer_height", "infill_jerk", "initial_layer_acceleration", "initial_layer_jerk",
        "initial_layer_min_bead_width", "inner_wall_acceleration", "inner_wall_jerk", "interface_shells",
        "interlocking_beam", "interlocking_beam_layer_count", "interlocking_beam_width", "interlocking_boundary_avoidance",
        "interlocking_depth", "interlocking_orientation", "internal_bridge_density", "internal_solid_infill_acceleration",
        "layer_height", "line_width", "make_overhang_printable_angle", "make_overhang_printable_hole_size",
        "max_bridge_length", "min_bead_width", "min_feature_size", "min_length_factor",
        "mmu_segmented_region_interlocking_depth", "mmu_segmented_region_max_width", "outer_wall_acceleration",
        "outer_wall_jerk", "precise_z_height", "raft_contact_distance", "raft_expansion", "raft_first_layer_density",
        "raft_first_layer_expansion", "raft_layers", "seam_position", "set_other_flow_ratios", "skirt_start_angle",
        "slice_closing_radius", "slicing_mode", "sparse_infill_acceleration", "staggered_inner_seams", "support_angle",
        "support_base_pattern", "support_base_pattern_spacing", "support_bottom_interface_spacing",
        "support_bottom_z_distance", "support_critical_regions_only", "support_expansion", "support_filament",
        "support_flow_ratio", "support_interface_bottom_layers", "support_interface_filament",
        "support_interface_flow_ratio", "support_interface_loop_pattern", "support_interface_not_for_body",
        "support_interface_pattern", "support_interface_spacing", "support_interface_speed",
        "support_interface_top_layers", "support_ironing", "support_ironing_flow", "support_ironing_pattern",
        "support_ironing_spacing", "support_line_width", "support_object_first_layer_gap", "support_object_xy_distance",
        "support_on_build_plate_only", "support_remove_small_overhang", "support_speed", "support_style",
        "support_threshold_angle", "support_threshold_overlap", "support_top_z_distance", "support_type", "thick_bridges",
        "thick_internal_bridges", "top_surface_acceleration", "top_surface_jerk", "travel_acceleration", "travel_jerk",
        "tree_support_angle_slow", "tree_support_auto_brim", "tree_support_branch_angle",
        "tree_support_branch_angle_organic", "tree_support_branch_diameter", "tree_support_branch_diameter_angle",
        "tree_support_branch_diameter_organic", "tree_support_branch_distance", "tree_support_branch_distance_organic",
        "tree_support_brim_width", "tree_support_tip_diameter", "tree_support_top_rate", "tree_support_wall_count",
        "wall_distribution_count", "wall_generator", "wall_maximum_deviation", "wall_maximum_resolution",
        "wall_transition_angle", "wall_transition_filter_deviation", "wall_transition_length", "xy_contour_compensation",
        "xy_hole_compensation"
    ]
    static let region: Set<String> = [
        "align_infill_direction_to_model", "alternate_extra_wall", "bottom_shell_layers", "bottom_shell_thickness",
        "bottom_solid_infill_flow_ratio", "bottom_surface_density", "bottom_surface_filament_id", "bottom_surface_pattern",
        "bridge_angle", "bridge_density", "bridge_flow", "bridge_line_width", "bridge_speed", "counterbore_hole_bridging",
        "detect_overhang_wall", "detect_thin_wall", "emit_machine_limits_to_gcode", "enable_overhang_speed",
        "ensure_vertical_shell_thickness", "extra_perimeters_on_overhangs", "extra_solid_infills", "filament_ironing_flow",
        "filament_ironing_inset", "filament_ironing_spacing", "filament_ironing_speed", "fill_multiline",
        "filter_out_gap_fill", "first_layer_flow_ratio", "fuzzy_skin", "fuzzy_skin_first_layer",
        "fuzzy_skin_layers_between_ripple_offset", "fuzzy_skin_mode", "fuzzy_skin_noise_type", "fuzzy_skin_octaves",
        "fuzzy_skin_persistence", "fuzzy_skin_point_distance", "fuzzy_skin_ripple_offset", "fuzzy_skin_ripples_per_layer",
        "fuzzy_skin_scale", "fuzzy_skin_thickness", "gap_fill_flow_ratio", "gap_infill_speed", "gyroid_optimized",
        "hole_to_polyhole", "hole_to_polyhole_threshold", "hole_to_polyhole_twisted", "infill_anchor", "infill_anchor_max",
        "infill_combination", "infill_combination_max_layer_height", "infill_direction", "infill_lock_depth",
        "infill_overhang_angle", "infill_shift_step", "infill_wall_overlap", "inner_wall_filament_id",
        "inner_wall_flow_ratio", "inner_wall_line_width", "inner_wall_speed", "input_shaping_damp_x",
        "input_shaping_damp_y", "input_shaping_emit", "input_shaping_freq_x", "input_shaping_freq_y", "input_shaping_type",
        "internal_bridge_angle", "internal_bridge_flow", "internal_bridge_speed", "internal_solid_filament_id",
        "internal_solid_infill_flow_ratio", "internal_solid_infill_line_width", "internal_solid_infill_pattern",
        "internal_solid_infill_speed", "ironing_angle", "ironing_angle_fixed", "ironing_direction", "ironing_flow",
        "ironing_inset", "ironing_pattern", "ironing_spacing", "ironing_speed", "ironing_type", "is_infill_first",
        "lateral_lattice_angle_1", "lateral_lattice_angle_2", "lightning_overhang_angle", "lightning_prune_angle",
        "lightning_straightening_angle", "machine_max_acceleration_e", "machine_max_acceleration_extruding",
        "machine_max_acceleration_retracting", "machine_max_acceleration_travel", "machine_max_acceleration_x",
        "machine_max_acceleration_y", "machine_max_acceleration_z", "machine_max_jerk_e", "machine_max_jerk_x",
        "machine_max_jerk_y", "machine_max_jerk_z", "machine_max_junction_deviation", "machine_max_speed_e",
        "machine_max_speed_x", "machine_max_speed_y", "machine_max_speed_z", "machine_min_extruding_rate",
        "machine_min_travel_rate", "make_overhang_printable", "max_resonance_avoidance_speed",
        "min_resonance_avoidance_speed", "min_width_top_surface", "minimum_sparse_infill_area",
        "only_one_wall_first_layer", "only_one_wall_top", "outer_wall_filament_id", "outer_wall_flow_ratio",
        "outer_wall_line_width", "outer_wall_speed", "overhang_1_4_speed", "overhang_2_4_speed", "overhang_3_4_speed",
        "overhang_4_4_speed", "overhang_flow_ratio", "overhang_reverse", "overhang_reverse_internal_only",
        "overhang_reverse_threshold", "precise_outer_wall", "print_extruder_id", "print_extruder_variant",
        "print_flow_ratio", "relative_bridge_angle", "resonance_avoidance", "role_based_wipe_speed",
        "scarf_angle_threshold", "scarf_joint_flow_ratio", "scarf_joint_speed", "scarf_overhang_threshold", "seam_gap",
        "seam_slope_conditional", "seam_slope_entire_loop", "seam_slope_inner_walls", "seam_slope_min_length",
        "seam_slope_start_height", "seam_slope_steps", "seam_slope_type", "skeleton_infill_density",
        "skeleton_infill_line_width", "skin_infill_density", "skin_infill_depth", "skin_infill_line_width",
        "slowdown_for_curled_perimeters", "small_area_infill_flow_compensation", "small_perimeter_speed",
        "small_perimeter_threshold", "solid_infill_direction", "solid_infill_rotate_template", "sparse_infill_density",
        "sparse_infill_filament_id", "sparse_infill_flow_ratio", "sparse_infill_line_width", "sparse_infill_pattern",
        "sparse_infill_rotate_template", "sparse_infill_speed", "symmetric_infill_y_axis",
        "top_bottom_infill_wall_overlap", "top_shell_layers", "top_shell_thickness", "top_solid_infill_flow_ratio",
        "top_surface_density", "top_surface_filament_id", "top_surface_line_width", "top_surface_pattern",
        "top_surface_speed", "wall_direction", "wall_infill_order", "wall_loops", "wall_sequence",
        "wipe_before_external_loop", "wipe_on_loops", "wipe_speed", "zaa_dont_alternate_fill_direction", "zaa_enabled",
        "zaa_min_z", "zaa_minimize_perimeter_height"
    ]

    static func forObject(_ hub: SliceObjects?) -> Set<String> { hub?.objectKeys ?? object.union(region) }
    static func forRange(_ hub: SliceObjects?) -> Set<String> { hub?.rangeKeys ?? region.union(["layer_height"]) }
}

/// The body of `POST /v1/slicer/objects`.
func sliceObjectsBody(_ modelPath: String, _ plate: Int?, _ presets: SliceObjectsPresets? = nil) throws -> Data {
    var o: [String: Any] = ["model_path": modelPath]
    if let plate, plate > 0 { o["plate"] = plate }
    if let p = presets {
        // The slice's presets: the reply then also lists the filaments the colour brush can paint with (C3b).
        o["machine"] = p.machine; o["process"] = p.process; o["filament"] = p.filaments
        if let id = p.printerId { o["printer"] = id }
        if let v = p.vendor { o["vendor"] = v }
    }
    return try JSONSerialization.data(withJSONObject: o)
}
