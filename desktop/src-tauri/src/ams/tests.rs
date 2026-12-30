use super::*;
use serde_json::json;

fn unit(n: i64, humidity: Value) -> Value {
    json!({"unit": n, "label": format!("AMS {n}"), "kind": "ams", "sensor": true, "humidity_pct": humidity, "temp_c": 27.2, "zones": null, "drying": null})
}
fn reel(unit: i64, slot: i64, kind: &str) -> Value {
    json!({"slot": slot, "ams_unit": unit, "type": kind})
}

#[test]
fn a_line_says_the_humidity_and_the_temperature() {
    let v = view(&[unit(1, json!(38))], &[reel(1, 0, "PLA")]);
    assert_eq!(v.lines.len(), 1);
    assert_eq!(v.lines[0].text, "AMS 1 · 38% humidity · 27°C");
    assert!(!v.lines[0].damp);
    assert_eq!(v.footnote, None);
}

// MUTANT: one limit for every material -> PETG at 30% is called damp, or TPU at 30% is not.
#[test]
fn damp_depends_on_the_most_sensitive_reel_in_that_ams() {
    assert!(!view(&[unit(1, json!(30))], &[reel(1, 0, "PETG")]).lines[0].damp);
    assert!(view(&[unit(1, json!(41))], &[reel(1, 0, "PETG")]).lines[0].damp);
    assert!(view(&[unit(1, json!(30))], &[reel(1, 0, "PETG"), reel(1, 1, "TPU")]).lines[0].damp);
    assert!(view(&[unit(1, json!(30))], &[reel(1, 0, "PA6-CF")]).lines[0].damp);
    assert!(!view(&[unit(1, json!(30))], &[reel(2, 0, "TPU")]).lines[0].damp, "a reel in another AMS does not count");
    assert_eq!(limit_for("PLA"), 40);
    assert_eq!(limit_for("PET-CF"), 25);
    assert_eq!(limit_for("ASA-GF"), 25);
    assert_eq!(limit_for("PVA"), 25);
}

// MUTANT: draw "not available" for an AMS lite, or invent a line from its placeholder numbers.
#[test]
fn an_ams_lite_gets_no_line_and_one_footnote() {
    let lite = json!({"unit": 1, "label": "AMS 1", "kind": "ams_lite", "sensor": false, "humidity_pct": null, "temp_c": null, "zones": null, "drying": null});
    let v = view(&[lite], &[]);
    assert!(v.lines.is_empty());
    assert_eq!(v.footnote.as_deref(), Some(NO_SENSOR));
}

#[test]
fn two_zones_are_said_as_two_numbers_and_each_zone_has_its_own_limit() {
    let u = json!({"unit": 1, "label": "AMS 1", "kind": "ams_3h", "sensor": true, "humidity_pct": 41, "unverified": true,
        "zones": [{"zone": 0, "slots": [0, 1], "humidity_pct": 38, "temp_c": 27.0}, {"zone": 1, "slots": [2, 3], "humidity_pct": 41, "temp_c": 27.0}], "drying": null});
    let v = view(&[u.clone()], &[reel(1, 0, "PLA"), reel(1, 2, "PETG")]);
    assert_eq!(v.lines[0].text, "AMS 1 · 38% / 41% (two zones)");
    assert!(v.lines[0].damp, "41 is over 40 in the second zone");
    assert_eq!(v.lines[0].note.as_deref(), Some(NOT_CHECKED));
    let calm = view(&[u], &[reel(1, 0, "PLA"), reel(1, 2, "PETG")]);
    assert!(calm.lines[0].spoken.contains("damp"));
}

#[test]
fn drying_is_said_with_the_time_left_and_nothing_is_made_up_without_a_reading() {
    let mut u = unit(1, json!(30));
    u["drying"] = json!({"active": true, "remaining_min": 130, "temp_c": 55, "material": "PETG"});
    assert_eq!(view(&[u.clone()], &[]).lines[0].drying.as_deref(), Some("Drying: 2 h 10 m left"));
    u["drying"]["active"] = json!(false);
    assert_eq!(view(&[u], &[]).lines[0].drying, None);
    assert!(view(&[unit(1, json!(null))], &[]).lines.is_empty(), "no reading, no line");
    assert!(view(&[unit(1, json!(0))], &[]).lines.is_empty(), "0% is a placeholder, not a reading");
    assert!(view(&[], &[]).lines.is_empty() && view(&[json!("junk")], &[]).lines.is_empty());
}

#[test]
fn the_printer_page_carries_the_lines_and_an_old_hub_carries_none() {
    let p: crate::model::Printer = serde_json::from_value(json!({"id": "h3c", "name": "H3C", "online": true,
        "ams_units": [unit(1, json!(46))], "materials": [reel(1, 0, "PETG")]})).unwrap();
    let v = crate::printer_detail::build(&p, &Err("x".into()), chrono::Utc::now(), &chrono::Utc);
    assert!(v.ams.lines[0].damp);
    let old: crate::model::Printer = serde_json::from_value(json!({"id": "a", "name": "A"})).unwrap();
    assert!(crate::printer_detail::build(&old, &Err("x".into()), chrono::Utc::now(), &chrono::Utc).ams.lines.is_empty());
}
