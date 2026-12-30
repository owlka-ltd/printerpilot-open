use super::*;
use crate::jobs::{decode_attempts, Outcome};
use serde_json::json;

fn attempt(extra: Value) -> LedgerAttempt {
    let mut base = json!({"attempt_id": "A1", "printer_id": "sv08", "started_at": "2026-10-14T12:00:00Z"});
    for (k, v) in extra.as_object().unwrap() {
        base[k] = v.clone();
    }
    decode_attempts(&[base]).pop().expect("decodes")
}

// ---------------------------------------------------------------- the steppers

#[test]
fn it_starts_from_one_part_one_usable_and_from_what_the_hub_holds() {
    assert_eq!(UsableEntry::new(None, None), UsableEntry { attempted: 1, usable: 1 });
    assert_eq!(UsableEntry::new(Some(3), Some(4)), UsableEntry { attempted: 4, usable: 3 });
    // Only a usable count recorded: the total is at least that.
    assert_eq!(UsableEntry::new(Some(2), None), UsableEntry { attempted: 2, usable: 2 });
    // Zero usable out of the total is an answer, not a blank.
    assert_eq!(UsableEntry::new(Some(0), Some(5)), UsableEntry { attempted: 5, usable: 0 });
    // A record that contradicts itself is pulled back inside the rules the hub enforces.
    assert_eq!(UsableEntry::new(Some(9), Some(4)), UsableEntry { attempted: 4, usable: 4 });
    assert_eq!(UsableEntry::new(Some(-2), Some(0)), UsableEntry { attempted: 1, usable: 0 });
}

#[test]
fn the_limits_are_one_to_999_printed_and_never_more_usable_than_printed() {
    let e = UsableEntry { attempted: 4, usable: 4 };
    assert_eq!(e.set_attempted(0).attempted, 1);
    assert_eq!(e.set_attempted(5000).attempted, 999);
    // Lowering the total drags the usable count down with it.
    assert_eq!(e.set_attempted(2), UsableEntry { attempted: 2, usable: 2 });
    assert_eq!(e.set_usable(9).usable, 4);
    assert_eq!(e.set_usable(-1).usable, 0);
    assert_eq!(e.set_usable(3).sentence(), "3 of 4 usable");
}

#[test]
fn the_view_carries_the_phones_words_and_each_steppers_range() {
    let v = usable_view_of(UsableEntry { attempted: 4, usable: 3 });
    assert_eq!(v.question, "How many parts came out usable?");
    assert_eq!(v.attempted_label, "Printed: 4");
    assert_eq!(v.usable_label, "Usable: 3");
    assert_eq!(v.save_label, "Save 3 of 4 usable");
    assert_eq!((v.attempted_min, v.attempted_max), (1, 999));
    assert_eq!((v.usable_min, v.usable_max), (0, 4));
}

#[test]
fn adjusting_goes_through_the_same_rules() {
    let v = adjust(4, 4, "attempted", 2).unwrap();
    assert_eq!((v.attempted, v.usable), (2, 2));
    let v = adjust(4, 4, "usable", 7).unwrap();
    assert_eq!(v.usable, 4);
    assert!(adjust(4, 4, "colour", 1).is_err());
}

#[test]
fn it_is_offered_only_once_the_print_has_ended_and_the_hub_has_a_record() {
    assert!(is_offered(Some("A1"), Outcome::Finished));
    assert!(is_offered(Some("A1"), Outcome::Stopped));
    assert!(is_offered(Some("A1"), Outcome::Failed));
    assert!(!is_offered(Some("A1"), Outcome::Recording));
    assert!(!is_offered(Some("A1"), Outcome::NotRecorded));
    assert!(!is_offered(None, Outcome::Finished));
    assert!(!is_offered(Some(""), Outcome::Finished));
}

#[test]
fn the_card_is_prefilled_from_the_last_attempt_and_absent_without_one() {
    let first = attempt(json!({"attempt_id": "A1", "usable_objects": 1, "attempted_objects": 9}));
    let last = attempt(json!({"attempt_id": "A2", "usable_objects": 3, "attempted_objects": 4}));
    let v = usable_view(&[&first, &last], Outcome::Finished).expect("offered");
    assert_eq!((v.usable, v.attempted), (3, 4), "the attempt that saw the print end holds the answer");
    assert!(usable_view(&[], Outcome::Finished).is_none(), "no ledger record, nothing to attach to");
    assert!(usable_view(&[&last], Outcome::Recording).is_none());
}

#[test]
fn the_body_is_exactly_usable_and_attempted_and_refuses_what_the_hub_would() {
    assert_eq!(usable_body(3, 4).unwrap(), json!({"usable": 3, "attempted": 4}));
    assert_eq!(usable_body(0, 1).unwrap(), json!({"usable": 0, "attempted": 1}));
    assert!(usable_body(5, 4).unwrap_err().contains("more than"));
    assert!(usable_body(-1, 4).is_err());
    assert!(usable_body(0, 0).unwrap_err().contains("from 1 to 999"));
    assert!(usable_body(1, 1000).is_err());
}

#[test]
fn the_routes_encode_the_attempt_id() {
    assert_eq!(usable_path("01ABC"), "/v1/ledger/attempts/01ABC/usable");
    assert_eq!(settings_path("01ABC"), "/v1/ledger/attempts/01ABC/settings");
    assert_eq!(bed_path("01ABC"), "/v1/ledger/attempts/01ABC/bed-mesh");
    assert_eq!(usable_path("a/b"), "/v1/ledger/attempts/a%2Fb/usable");
}

// ---------------------------------------------------------------- the settings

#[test]
fn the_hub_hint_for_settings_is_the_status_else_the_sha() {
    assert!(has_recorded_settings(&attempt(json!({"settings_status": "captured"}))));
    assert!(!has_recorded_settings(&attempt(json!({"settings_status": "no_block", "settings_sha256": "abc"}))));
    assert!(has_recorded_settings(&attempt(json!({"settings_sha256": "abc"}))));
    assert!(!has_recorded_settings(&attempt(json!({}))));
    assert!(!has_recorded_settings(&attempt(json!({"settings_sha256": ""}))));
}

#[test]
fn values_read_the_way_a_person_says_them() {
    assert_eq!(value_text(&json!("gyroid")), "gyroid");
    assert_eq!(value_text(&json!(1)), "1");
    assert_eq!(value_text(&json!(0.2)), "0.2");
    assert_eq!(value_text(&json!(15.0)), "15");
    assert_eq!(value_text(&json!(true)), "yes");
    assert_eq!(value_text(&json!([220, 215])), "220, 215");
    assert_eq!(value_text(&json!(null)), "");
}

#[test]
fn key_settings_lead_in_the_phones_order_with_units_and_plain_words() {
    let v = settings_view(&json!({"attempt_id": "A1", "count": 7, "settings": {
        "sparse_infill_speed": "200", "enable_support": "0", "layer_height": "0.2", "brim_type": "no_brim",
        "nozzle_temperature": [220], "hot_plate_temp": 60, "wall_loops": 2, "something_else": "x"
    }}));
    assert!(v.recorded);
    let got: Vec<(&str, &str)> = v.key_lines.iter().map(|l| (l.label.as_str(), l.value.as_str())).collect();
    assert_eq!(
        got,
        vec![
            ("Layer height", "0.2 mm"),
            ("Walls", "2"),
            ("Supports", "Off"),
            ("Brim", "None"),
            ("Nozzle temperature", "220 °C"),
            ("Bed temperature", "60 °C"),
            ("Infill speed", "200 mm/s"),
        ],
        "a key the hub did not record is left out, never filled in"
    );
    assert_eq!(v.all_heading, "All 8 settings");
    assert_eq!(v.note, "These are the settings this file was sliced with. To change them, open the model in Make.");
    // Every setting is listed under its own Orca name, sorted by it.
    let keys: Vec<&str> = v.entries.iter().map(|e| e.key.as_str()).collect();
    let mut sorted = keys.clone();
    sorted.sort();
    assert_eq!(keys, sorted);
    assert!(keys.contains(&"something_else"));
}

#[test]
fn support_on_reads_on_and_the_search_haystack_holds_name_and_value() {
    let v = settings_view(&json!({"settings": {"enable_support": 1, "Sparse_Infill_Pattern": "Gyroid"}}));
    assert_eq!(v.key_lines[0].value, "On");
    let g = v.entries.iter().find(|e| e.key == "Sparse_Infill_Pattern").unwrap();
    assert!(g.haystack.contains("gyroid") && g.haystack.contains("sparse_infill_pattern"));
}

#[test]
fn no_settings_is_said_never_invented() {
    for answer in [json!({"settings": {}}), json!({}), json!({"settings": "nope"}), json!(null)] {
        let v = settings_view(&answer);
        assert!(!v.recorded, "{answer}");
        assert_eq!(v.none_words.as_deref(), Some("The hub recorded no slicer settings for this print."));
        assert!(v.key_lines.is_empty() && v.entries.is_empty());
    }
    assert_eq!(settings_none().none_words, settings_view(&json!({})).none_words);
}

// ---------------------------------------------------------------- the bed

fn good_record() -> Value {
    json!({"attempt_id": "A1", "status": "captured",
           "mesh": {"mesh": [[0.0, 0.1, 0.0], [0.1, 0.2, 0.1], [0.0, 0.1, 0.0]], "min": [0, 0], "max": [300, 300], "profile": "default"}})
}

#[test]
fn the_five_states_and_an_unknown_word() {
    assert_eq!(bed_state(Some("captured")), BedState::Captured);
    assert_eq!(bed_state(Some("unsupported")), BedState::Unsupported);
    assert_eq!(bed_state(Some("unreachable")), BedState::Unreachable);
    assert_eq!(bed_state(Some("not_recorded")), BedState::NotRecorded);
    assert_eq!(bed_state(None), BedState::NotRecorded);
    assert_eq!(bed_state(Some("a word from a newer hub")), BedState::Failed, "never read as flat or as captured");
}

#[test]
fn a_print_with_no_bed_record_has_no_bed_section() {
    assert!(bed_hint(None).is_none());
    assert!(bed_hint(Some(&attempt(json!({"bed_mesh_status": "not_recorded"})))).is_none());
    assert!(bed_hint(Some(&attempt(json!({})))).is_none());
    let h = bed_hint(Some(&attempt(json!({"bed_mesh_status": "captured"})))).unwrap();
    assert_eq!((h.state, h.words, h.title.as_str()), (BedState::Captured, None, "The bed it printed on"));
    let h = bed_hint(Some(&attempt(json!({"bed_mesh_status": "unsupported"})))).unwrap();
    assert!(h.words.unwrap().contains("not the same as a flat bed"));
}

#[test]
fn a_captured_bed_carries_its_grid_profile_and_the_when_note() {
    let v = bed_view(BedState::Captured, Some(Ok(good_record())));
    assert_eq!(v.state, "captured");
    assert_eq!(v.mesh.as_ref().unwrap().len(), 3);
    assert_eq!(v.profile.as_deref(), Some("default"));
    assert_eq!(v.when_note.as_deref(), Some("This is the bed as it was when the print began."));
    assert!(v.words.is_none());
}

#[test]
fn a_bed_the_printer_could_not_give_is_words_never_a_flat_picture() {
    for (state, needle) in [
        (BedState::Unsupported, "can't measure its bed"),
        (BedState::Unreachable, "couldn't reach the printer"),
        (BedState::Failed, "the reading failed"),
    ] {
        let v = bed_view(state, None);
        assert!(v.mesh.is_none(), "{state:?}");
        assert!(v.words.as_deref().unwrap().contains(needle), "{state:?}");
    }
}

#[test]
fn a_reading_that_cannot_be_loaded_or_disagrees_with_the_list_says_so() {
    let could_not = "The bed reading for this print couldn't be loaded just now.";
    let v = bed_view(BedState::Captured, Some(Err("timed out".into())));
    assert_eq!((v.state.as_str(), v.words.as_deref()), ("couldNotLoad", Some(could_not)));
    // The list said captured and the record says not_recorded.
    let v = bed_view(BedState::Captured, Some(Ok(json!({"status": "not_recorded", "mesh": null}))));
    assert_eq!(v.words.as_deref(), Some(could_not));
    assert!(v.mesh.is_none());
}

#[test]
fn captured_without_a_usable_grid_degrades_to_failed_not_to_flat() {
    for mesh in [
        json!(null),
        json!({"mesh": [[0.0, 0.1]]}),
        json!({"mesh": [[0.0, 0.1], [0.2]]}),
        json!({"mesh": [[0.0], [0.1]]}),
        json!({"mesh": [["a", "b"], ["c", "d"]]}),
    ] {
        let v = bed_view(BedState::Captured, Some(Ok(json!({"status": "captured", "mesh": mesh}))));
        assert!(v.mesh.is_none(), "{mesh}");
        assert!(v.words.as_deref().unwrap().contains("the reading failed"), "{mesh}");
    }
}
