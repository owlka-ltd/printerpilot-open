//! Tests for the printer detail view (which only reads; the controls beside it are tested in `controls/tests.rs`).
//!
//! THE FIXTURE IS THE HUB'S OWN OUTPUT: `tests/fixtures/printer_detail_wire.json` comes from
//! `desktop/scripts/make-printer-detail-fixture.py`, which builds the printer with the hub's
//! `models.blank_printer` (checked by `validate_printer`), the speed profile with
//! `map_speed_profile` and the ETA history with a real `EtaHistory`. Alert texts and temperatures
//! are typed in that script; their SHAPE is the hub's.

use super::*;
use crate::model::Printer;
use chrono::Utc;
use serde_json::json;

const WIRE: &str = include_str!("../../tests/fixtures/printer_detail_wire.json");

fn wire() -> Value {
    serde_json::from_str(WIRE).unwrap()
}
fn printer(i: usize) -> Printer {
    serde_json::from_value(wire()["printers"][i].clone()).unwrap()
}
fn now() -> DateTime<Utc> {
    parse(wire()["now"].as_str().unwrap()).unwrap()
}
fn analytics() -> Value {
    wire()["analytics"]["sv08"].clone()
}
fn view() -> PrinterDetailView {
    build(&printer(0), &Ok(analytics()), now(), &Utc)
}

#[test]
fn the_hubs_printer_decodes_with_its_alerts_and_camera() {
    let p = printer(0);
    assert_eq!(p.alerts.len(), 2, "both alerts, not just the serious one");
    assert_eq!(p.cameras.len(), 1);
    assert_eq!(p.cameras[0].id, "sv08-cam");
    assert_eq!(p.cameras[0].note.as_deref(), Some("About one picture every few seconds, not smooth video."));
}

/// REVERT: drop `chamber`, or print the target for a heater with none, and these rows change.
#[test]
fn readings_are_the_ones_the_printer_gave_and_a_missing_target_is_not_a_zero() {
    let rows: Vec<(String, String)> = view().temps.iter().map(|t| (t.label.clone(), t.text.clone())).collect();
    assert_eq!(
        rows,
        vec![
            ("Nozzle".to_string(), "220°, target 220°".to_string()),
            ("Bed".to_string(), "60°, target 60°".to_string()),
            ("Chamber".to_string(), "38°".to_string()),
        ]
    );
    assert!(view().temps_note.is_none());
}

/// The hub fills an offline printer with 0/0. Showing "0°" would read as a measurement.
#[test]
fn an_offline_printer_shows_no_readings_and_says_why() {
    let mut u1 = printer(1);
    u1.cameras = printer(0).cameras;
    assert!(u1.temps.is_some(), "the fixture's offline printer does carry the hub's blank 0/0");
    let v = build(&u1, &Ok(Value::Null), now(), &Utc);
    assert!(v.temps.is_empty());
    assert_eq!(v.temps_note.as_deref(), Some("The printer is offline, so there are no live readings."));
    assert!(v.camera.is_none(), "an offline printer's camera is not offered");
    assert!(v.charts.is_empty() && v.charts_note.is_none(), "nothing to explain: the printer is offline");
}

/// A paused print with the heaters off is the case that sat unnoticed for 3.3 hours.
#[test]
fn a_heater_set_to_zero_is_flagged() {
    let mut p = printer(0);
    p.state = State::Paused;
    p.temps.as_mut().unwrap().nozzles[0].target = Some(0.0);
    let rows = temps_of(&p).0;
    assert_eq!(rows[0].text, "220°, heater off");
    assert!(rows[0].heater_off);
    assert!(!rows[1].heater_off);
}

#[test]
fn several_nozzles_are_told_apart_and_one_is_just_nozzle() {
    let mut p = printer(0);
    p.temps.as_mut().unwrap().nozzles.push(crate::model::Nozzle { id: Some(json!("1")), current: Some(31.0), target: None, active: None });
    let labels: Vec<String> = temps_of(&p).0.into_iter().map(|t| t.label).collect();
    assert_eq!(&labels[..2], ["Nozzle 0", "Nozzle 1"]);
}

/// Every alert, newest first, in the hub's words, including the info one the Printers list ignores.
#[test]
fn every_alert_is_listed_newest_first_with_its_level_in_words() {
    let a = view().alerts;
    assert_eq!(a.len(), 2);
    assert_eq!((a[0].level_word.as_str(), a[0].text.as_str()), ("Warning", "Nozzle temperature is unstable."));
    assert_eq!((a[1].level_word.as_str(), a[1].text.as_str()), ("Notice", "Filament changed on head 0."));
    assert_eq!(a[0].tone, Tone::Warning);
    assert_eq!(a[0].at_text.as_deref(), Some("Wed 23 Jul, 11:20"));
}

#[test]
fn an_alert_level_this_app_has_never_heard_of_is_shown_as_sent() {
    let mut p = printer(0);
    p.alerts = serde_json::from_value(json!([{"level": "critical", "text": "boom", "at": null}, {"level": "info", "text": "   "}])).unwrap();
    let a = alerts_of(&p, &Utc);
    assert_eq!(a.len(), 1, "an alert with no words is not a row");
    assert_eq!(a[0].level_word, "critical");
    assert_eq!(a[0].tone, Tone::Warning);
    assert!(a[0].at_text.is_none(), "no time was sent, so none is shown");
}

#[test]
fn the_facts_are_the_jobs_own_and_the_estimate_says_when_it_is_rough() {
    let f = view().facts;
    let get = |l: &str| f.iter().find(|x| x.label == l).map(|x| x.value.clone());
    assert_eq!(get("Layer").as_deref(), Some("46 of 109"));
    assert_eq!(get("Time left").as_deref(), Some("4h 30m"));
    assert_eq!(get("Machine").as_deref(), Some("Sovol SV08 Max"));
    // MUTATION: go back to the dated form for a finish today -> fails.
    assert_eq!(get("Expected finish").as_deref(), Some("16:30"), "medium confidence is not hedged");
    let mut p = printer(0);
    p.job.as_mut().unwrap().eta_confidence = Some(crate::model::Confidence::Number(0.2));
    let soft = facts_of(&p, now(), &Utc);
    assert!(soft.iter().any(|x| x.label == "Expected finish" && x.value.ends_with("(rough estimate)")), "{soft:?}");
}

// ------------------------------------------------------------------------------------- charts

fn in_unit(c: &Chart) {
    for l in &c.lines {
        for p in &l.points {
            assert!((0.0..=1.0).contains(&p.x) && (0.0..=1.0).contains(&p.y), "{} point {p:?} is off the chart", c.title);
        }
    }
    for t in c.x_ticks.iter().chain(c.y_ticks.iter()) {
        assert!((0.0..=1.0).contains(&t.at), "{} tick {t:?}", c.title);
    }
}

/// REVERT: classify `future` as `past` (or drop the dashed line) and the shape below changes.
#[test]
fn the_speed_profile_has_a_solid_past_a_dashed_future_and_this_layer_marked() {
    let c = speed_chart(&analytics()["speed_graph"]).expect("109 layers");
    in_unit(&c);
    assert_eq!(c.lines.len(), 2);
    assert!(!c.lines[0].dashed && c.lines[1].dashed);
    assert_eq!(c.lines[0].points.len(), 45, "layers 1 to 45 are past");
    assert_eq!(c.lines[1].points.len(), 63, "layers 47 to 109 are still to come");
    let m = c.marker.expect("layer 46 is the current one");
    assert!((m.x - (45.0 / 108.0)).abs() < 1e-9, "layer 46 of 1..109, got {}", m.x);
    assert_eq!(c.reference.as_ref().unwrap().label, "100%");
    assert!(c.x_ticks.iter().all(|t| t.label.parse::<f64>().is_ok()));
}

#[test]
fn the_finish_estimate_chart_carries_the_hubs_own_latest_sentence() {
    let c = eta_chart(&analytics()["eta_history"], &Utc).expect("five samples");
    in_unit(&c);
    assert_eq!(c.lines.len(), 1);
    assert_eq!(c.lines[0].points.len(), 5);
    assert!(c.lines[0].points.windows(2).all(|w| w[1].x > w[0].x), "time only moves forward");
    assert!(c.caption.as_deref().unwrap().starts_with("Latest estimate: "), "{:?}", c.caption);
    assert!(c.y_ticks.iter().all(|t| t.label.len() == 9), "{:?}", c.y_ticks);
}

/// One point is not a trend. Drawing a dot and calling it a chart is drawing what was not recorded.
#[test]
fn fewer_than_two_points_draws_nothing_and_the_screen_says_so() {
    let one = json!([{"elapsed_h": 1.0, "finish_ts": 1721742800, "progress": 10.0, "remaining_h": 3.0, "finish_str": "x"}]);
    assert!(eta_chart(&one, &Utc).is_none());
    assert!(speed_chart(&json!([{"layer": 1, "optimal_pct": 100, "status": "current"}])).is_none());
    let (charts, note) = charts_of(&Ok(json!({"speed_graph": [], "eta_history": one})), &Utc);
    assert!(charts.is_empty());
    assert!(note.unwrap().contains("no chart data"));
}

/// The speed is capped at 500 % exactly as the phone caps it, and the 100 % line is always in range.
#[test]
fn the_speed_is_capped_at_five_hundred_and_the_reference_line_is_always_in_range() {
    let s = json!([{"layer": 1, "optimal_pct": 9000, "status": "past"}, {"layer": 2, "optimal_pct": 9000, "status": "past"}, {"layer": 3, "optimal_pct": 9000, "status": "future"}]);
    let c = speed_chart(&s).unwrap();
    in_unit(&c);
    let r = c.reference.unwrap();
    assert!((0.0..=1.0).contains(&r.at) && r.at > 0.0, "{r:?}");
    assert!(c.y_ticks.iter().all(|t| t.label.ends_with('%')));
    let top = c.y_ticks.iter().filter_map(|t| t.label.trim_end_matches('%').parse::<f64>().ok()).fold(0.0, f64::max);
    assert!((300.0..=600.0).contains(&top), "the axis must stop near the 500% cap, not follow a 9000% value: top tick {top}");
}

/// The charts come from a different route. When it fails the rest stays and the hub's sentence is
/// printed where the charts would be, unchanged.
#[test]
fn a_failed_chart_route_keeps_the_screen_and_quotes_the_hub() {
    let v = build(&printer(0), &Err("The hub could not read its ETA history. Check the hub's disk and try again.".to_string()), now(), &Utc);
    assert!(v.charts.is_empty());
    assert_eq!(v.charts_note.as_deref(), Some("The hub could not read its ETA history. Check the hub's disk and try again."));
    assert_eq!(v.temps.len(), 3, "the readings survive");
    assert_eq!(v.alerts.len(), 2, "the alerts survive");
    assert!(v.camera.is_some());
}

#[test]
fn the_camera_note_is_the_hubs_sentence_unchanged() {
    let c = view().camera.expect("camera");
    assert_eq!((c.id.as_str(), c.name.as_str()), ("sv08-cam", "Chamber"));
    assert_eq!(c.note.as_deref(), Some("About one picture every few seconds, not smooth video."));
}

#[test]
fn the_view_serialises_in_the_shape_the_screen_reads() {
    let j = serde_json::to_value(view()).unwrap();
    for k in ["id", "name", "colour", "stateLabel", "line", "percent", "jobTitle", "facts", "temps", "tempsNote", "alerts", "charts", "chartsNote", "camera"] {
        assert!(j.get(k).is_some(), "the view has no `{k}`");
    }
    assert!(j["charts"][0]["lines"][0].get("dashed").is_some());
    assert!(j["alerts"][0].get("levelWord").is_some() && j["alerts"][0].get("atText").is_some());
}

/// The tier chip rides on the detail view, built from the hub's printer; a printer with no tier gets none.
#[test]
fn the_detail_carries_the_tier_chip_and_the_sheet() {
    let p: Printer = serde_json::from_value(json!({"id": "a1", "name": "A1", "online": true, "state": "idle", "tier": "control",
                                                    "capabilities": ["status", "camera", "pause"]})).unwrap();
    let a = build(&p, &Ok(analytics()), now(), &Utc).abilities.unwrap();
    assert_eq!((a.chip.word.as_str(), a.paired_for.as_str()), ("Control", "Paired for control"));
    assert_eq!(a.can.as_deref(), Some("See its camera and pause a print."));
    let none: Printer = serde_json::from_value(json!({"id": "a1", "name": "A1", "online": true, "state": "idle"})).unwrap();
    assert!(build(&none, &Ok(analytics()), now(), &Utc).abilities.is_none());
}
