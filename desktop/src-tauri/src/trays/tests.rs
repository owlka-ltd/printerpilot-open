// The tray picker's data and the bodies it produces. Fixtures are the hub's own shapes: `drivers/bambu.py` `tools_view`
// and `drivers/bambu_mapping.py` `loaded_trays`. MUTATION notes sit above the test they cover.

use super::*;
use serde_json::json;

/// `GET /v1/printers/h3c/trays`, as `loaded_trays` writes it: AMS 3H unit 0 (slots 0..8, `unit * 16 + tray`).
fn trays_wire() -> Value {
    json!({"trays": [
        {"slot": 0, "ams_id": 0, "slot_id": 0, "ams_kind": "AMS 3H", "mapping_id": 28, "tool": 0, "type": "PLA",
         "name": "PLA Basic", "colour_hex": "#FFFFFF", "filament_id": "GFA00", "remaining_pct": 80},
        {"slot": 2, "ams_id": 0, "slot_id": 2, "ams_kind": "AMS 3H", "mapping_id": 30, "tool": 2, "type": "PLA",
         "name": "PLA Basic", "colour_hex": "#FF0000", "filament_id": "GFA00", "remaining_pct": 12},
        {"slot": 3, "ams_id": 0, "slot_id": 3, "ams_kind": "AMS 3H", "mapping_id": 31, "tool": 3, "type": "PETG",
         "name": null, "colour_hex": "#FF0000", "filament_id": null, "remaining_pct": null},
        {"slot": 16, "ams_id": 1, "slot_id": 0, "ams_kind": null, "mapping_id": null, "tool": null, "type": "PLA",
         "name": "PLA Matte", "colour_hex": "#0000FF", "filament_id": null, "remaining_pct": 101}
    ]})
}

/// `GET /v1/queue/{id}/tools?printer=h3c` for a two-colour job sliced by PrinterPilot (`tools_view`).
fn tools_wire() -> Value {
    json!({
        "file": "owl.gcode", "needs_mapping": true, "head_count": 4, "mapping_kind": "bambu_trays", "tool_count": 2,
        "heads": [
            {"head": 0, "colour_hex": "#FFFFFF", "type": "PLA", "name": "PLA Basic", "empty": false, "tool": 0, "ams_kind": "AMS 3H", "addressable": true},
            {"head": 2, "colour_hex": "#FF0000", "type": "PLA", "name": "PLA Basic", "empty": false, "tool": 2, "ams_kind": "AMS 3H", "addressable": true},
            {"head": 3, "colour_hex": "#FF0000", "type": "PETG", "name": "PETG", "empty": false, "tool": 3, "ams_kind": "AMS 3H", "addressable": true},
            {"head": 16, "colour_hex": "#0000FF", "type": "PLA", "name": "PLA Matte", "empty": false, "tool": null, "ams_kind": null, "addressable": false}
        ],
        "tools": [
            {"tool": 0, "filament": 1, "needs_colour_hex": "#FFFFFF", "needs_type": "PLA", "sliced_for_tool": 0,
             "suggested_head": 0, "suggestion_basis": "chosen_when_sliced", "heads": [
                {"head": 0, "colour_band": "identical", "type_ok": true, "tool_ok": true},
                {"head": 2, "colour_band": "look", "type_ok": true, "tool_ok": false},
                {"head": 3, "colour_band": "look", "type_ok": false, "tool_ok": false},
                {"head": 16, "colour_band": null, "type_ok": true, "tool_ok": true}]},
            {"tool": 2, "filament": 3, "needs_colour_hex": "#EE1111", "needs_type": "PLA", "sliced_for_tool": 2,
             "suggested_head": null, "suggestion_basis": null, "heads": [
                {"head": 0, "colour_band": "look", "type_ok": true, "tool_ok": false},
                {"head": 2, "colour_band": "near", "type_ok": true, "tool_ok": true},
                {"head": 3, "colour_band": "near", "type_ok": false, "tool_ok": false},
                {"head": 16, "colour_band": "look", "type_ok": true, "tool_ok": true}]}
        ]
    })
}

#[test]
fn trays_decode_with_labels_and_a_bad_percentage_is_dropped() {
    let t = trays_of(&trays_wire());
    assert_eq!(t.len(), 4);
    assert_eq!(t[0].slot, 0);
    assert_eq!(t[0].mapping_id, Some(28));
    assert_eq!(t[0].kind.as_deref(), Some("PLA"));
    assert_eq!(t[3].mapping_id, None);
    assert_eq!(t[3].remaining_pct, None, "101% is not a reading");
    assert_eq!(tray_label(2, Some(&t[1])), "AMS 1, slot 3");
    assert_eq!(tray_label(16, Some(&t[3])), "AMS 2, slot 1");
    assert_eq!(tray_label(5, None), "Tray 5");
    let c = choices_of(&t);
    assert_eq!(c[2].material.as_deref(), Some("PETG"), "no reel name: the material");
    assert!(!c[3].addressable);
}

#[test]
fn trays_view_says_why_there_is_nothing_to_pick() {
    assert!(trays_view(Err("hub unreachable".into())).problem.unwrap().starts_with(TRAYS_UNREAD));
    assert_eq!(trays_view(Ok(&json!({"trays": []}))).problem.as_deref(), Some(NO_TRAYS));
    let v = trays_view(Ok(&trays_wire()));
    assert_eq!(v.problem, None);
    assert_eq!(v.trays.len(), 4);
}

// MUTATION: read `filament` as `tool + 1`, or drop `mapping_kind` from `is_tray_mapped` -> red.
#[test]
fn queue_tools_decode_the_hubs_shape_row_for_row() {
    let q = queue_tools(&tools_wire());
    assert!(is_tray_mapped(&q));
    assert_eq!(q.heads.len(), 4);
    assert_eq!(q.heads[3].addressable, Some(false));
    assert_eq!(q.tools.len(), 2);
    assert_eq!(q.tools[1].filament, 3, "the hub's filament number, not the tool's");
    assert_eq!(q.tools[1].tool, 2);
    assert_eq!(q.tools[1].suggested_head, None);
    assert_eq!(q.tools[0].heads[3].colour_band, None, "null band = cannot compare");
    assert_eq!(q.tools[0].heads[2].type_ok, Some(false));
}

#[test]
fn a_moonraker_answer_or_a_files_tools_answer_is_not_tray_mapped() {
    assert!(plan(&queue_tools(&json!({"file": "x", "needs_mapping": false, "heads": [], "tools": []})), None).is_none());
    // The U1's head map: needs a mapping, but not THIS kind. It starts as before.
    let u1 = json!({"needs_mapping": true, "heads": [{"head": 0}], "tools": [{"tool": 0, "heads": []}]});
    assert!(plan(&queue_tools(&u1), None).is_none());
}

// MUTATION: drop a whole row when one entry is unreadable (all_or_none -> filter_map) -> red.
#[test]
fn one_unreadable_row_means_no_rows_never_a_shifted_subset() {
    let mut w = tools_wire();
    w["tools"][0].as_object_mut().unwrap().remove("filament");
    assert!(queue_tools(&w).tools.is_empty());
}

#[test]
fn the_plan_labels_trays_from_trays_and_falls_back_to_tray_n() {
    let q = queue_tools(&tools_wire());
    let listed = trays_of(&trays_wire());
    let p = plan(&q, Some(&listed)).unwrap();
    assert!(!p.labels_missing);
    assert_eq!(p.trays.iter().map(|t| t.label.as_str()).collect::<Vec<_>>(), ["AMS 1, slot 1", "AMS 1, slot 3", "AMS 1, slot 4", "AMS 2, slot 1"]);
    assert_eq!(p.trays[1].remaining_pct, Some(12));
    assert!(!p.trays[3].addressable);
    assert_eq!(p.rows[0].label, "Colour 1");
    assert_eq!(p.rows[1].label, "Colour 2", "by position, not by filament number");
    assert_eq!(p.rows[1].filament, 3);
    assert_eq!(p.rows[0].suggested_slot, Some(0));
    assert_eq!(p.rows[0].options.len(), 4);

    let bare = plan(&q, None).unwrap();
    assert!(bare.labels_missing);
    assert_eq!(bare.trays[1].label, "Tray 2");
    assert_eq!(bare.trays[1].remaining_pct, None);
}

#[test]
fn a_file_printerpilot_did_not_slice_carries_the_note_and_no_rows() {
    let w = json!({"file": "x.gcode", "needs_mapping": true, "mapping_kind": "bambu_trays", "tool_count": null,
                   "note": "PrinterPilot did not slice this file for this printer, so it cannot say which tray each colour should come from.",
                   "heads": [{"head": 0, "colour_hex": "#FFFFFF", "type": "PLA", "name": "PLA", "empty": false, "tool": 0, "ams_kind": "AMS 3H", "addressable": true}],
                   "tools": []});
    let p = plan(&queue_tools(&w), None).unwrap();
    assert!(p.rows.is_empty());
    assert!(p.note.unwrap().starts_with("PrinterPilot did not slice"));
}

// ------------------------------------------------------------------ the bodies

// MUTATION: add any of the mapped keys to `queue_start_body` -> red.
#[test]
fn the_plain_start_body_is_unchanged_and_carries_no_tray_keys() {
    let b = crate::hub::queue_start_body("sv08", false);
    assert_eq!(b, json!({"printer": "sv08", "send_anyway": false}));
}

#[test]
fn the_mapped_start_body_adds_the_three_keys_and_nothing_else() {
    let mut chosen = std::collections::BTreeMap::new();
    chosen.insert("1".to_string(), 0);
    chosen.insert("3".to_string(), 2);
    let t = TrayStart { trays: chosen, allow_colour_mismatch: true };
    let b = crate::hub::queue_start_body_mapped("h3c", false, &t);
    assert_eq!(
        b,
        json!({"printer": "h3c", "send_anyway": false, "mapping_confirmed": true, "trays": {"1": 0, "3": 2}, "allow_colour_mismatch": true})
    );
}

#[test]
fn the_window_sends_the_tray_start_in_camel_case() {
    let t: TrayStart = serde_json::from_value(json!({"trays": {"1": 28}, "allowColourMismatch": false})).unwrap();
    assert_eq!(t.trays.get("1"), Some(&28));
    let t: TrayStart = serde_json::from_value(json!({"trays": {"2": 4}})).unwrap();
    assert!(!t.allow_colour_mismatch, "absent means no");
}

// MUTATION: always attach `trays` (even None/empty) -> red.
#[test]
fn a_slice_carries_trays_only_when_chosen() {
    let base = json!({"model_path": "/m.3mf", "printer": "h3c"});
    assert_eq!(crate::hub::attach_trays(base.clone(), None), base);
    assert_eq!(crate::hub::attach_trays(base.clone(), Some(&[])), base);
    assert_eq!(crate::hub::attach_trays(base.clone(), Some(&[2, 0]))["trays"], json!([2, 0]));
}

// MUTATION: always false, or ignore the presets' engine word -> red.
#[test]
fn a_printer_slices_per_tray_when_the_presets_say_bambu_studio_else_by_its_tools() {
    let h3c: crate::model::Printer = serde_json::from_value(json!({"id": "h3c", "family": "bambu", "tools": [{"index": 0}, {"index": 1}]})).unwrap();
    let a1: crate::model::Printer = serde_json::from_value(json!({"id": "a1", "family": "bambu"})).unwrap();
    assert!(crate::slicing::tray_mapped(&a1, &json!({"engine": "bambu_studio"})));
    assert!(!crate::slicing::tray_mapped(&h3c, &json!({"engine": "orca"})), "the engine word wins when present");
    assert!(crate::slicing::tray_mapped(&h3c, &json!({"machine": []})), "no engine word: a multi-tool Bambu");
    assert!(!crate::slicing::tray_mapped(&a1, &json!({"machine": []})));
}

/// MEASURED on the real H3C: its AMS 3H rack is `ams_id` 32, trays 4 and 5 (hub slots 516, 517), and the hub now names
/// them. MUTANT: drop the `label` branch of `tray_label` (gives "AMS 33, slot 5"), or stop reading `label`.
#[test]
fn the_hubs_own_tray_label_wins_over_working_it_out() {
    let t = trays_of(&json!({"trays": [
        {"slot": 516, "ams_id": 32, "slot_id": 4, "label": "AMS 1, slot 5", "type": "PLA"},
        {"slot": 517, "ams_id": 32, "slot_id": 5, "label": "  ", "type": "ABS"}
    ]}));
    assert_eq!(tray_label(516, Some(&t[0])), "AMS 1, slot 5");
    assert_eq!(tray_label(517, Some(&t[1])), "AMS 33, slot 6", "a blank label is no label: the old rule applies");
}
