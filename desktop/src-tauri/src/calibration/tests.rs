//! Calibration prints in words and bodies, asserted on the hub's OWN answers (`calibration_wire.json`, made by its routes in
//! `scripts/make-calibration-fixture.py`) and on the phone's rules (`CalibrationRules`, `CalibrationModel`).
//! MUTATION lines say what to break to turn each red.

use super::*;

const WIRE: &str = include_str!("../../tests/fixtures/calibration_wire.json");

fn wire() -> Value {
    serde_json::from_str(WIRE).unwrap()
}

fn list_of(key: &str) -> ListView {
    list_view(&wire()[key]["body"]).expect("the hub's own list decodes")
}

fn test_named(l: &ListView, id: &str) -> TestView {
    l.tests.iter().find(|t| t.id == id).cloned().unwrap_or_else(|| panic!("no test {id}"))
}

fn vals(pairs: &[(&str, &str)]) -> BTreeMap<String, String> {
    pairs.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect()
}

fn job(name: &str) -> Value {
    wire()["jobs"][name].clone()
}

fn ready(v: CalJob) -> Ready {
    match v {
        CalJob::Ready(r) => r,
        other => panic!("expected a ready test, got {other:?}"),
    }
}

// ---------------------------------------------------------------------------------------- the phone's words

/// Every fixed sentence is the phone's, character for character. MUTANT: reword any constant.
#[test]
fn the_sentences_are_the_phones() {
    assert_eq!(CONNECT_FIRST, "Connect to your hub first. The Mac makes the calibration prints.");
    assert_eq!(TOO_OLD, "Your Mac's hub is too old to make calibration prints. Update the PrinterPilot hub on your Mac.");
    assert_eq!(ENTRY_TEXT, "OrcaSlicer's calibration prints: temperature, flow, pressure advance, speed limits.");
    assert_eq!(ASKING, "Asking your Mac which tests it can make\u{2026}");
    assert_eq!(CANT_TITLE, "Can't make calibration prints");
    assert_eq!(RETRY, "Try again");
    assert_eq!(
        FOOTER,
        "Each test is OrcaSlicer's own calibration model, sliced on your Mac. Nothing prints until you add it to the queue and start it there."
    );
    assert_eq!(screen_title("SV08 Max"), "Calibrate SV08 Max");
    assert_eq!(queue_button("U1"), "Add to the queue for U1");
    assert_eq!(QUEUE_NOTE, "Adding it does not start it. Start it from the queue when the printer is ready.");
    assert_eq!(queued_text("U1"), "In the queue for U1. Start it from the queue when the printer is ready.");
    assert_eq!(lost_touch("timed out"), "Lost touch with the hub (timed out). Your Mac may still be slicing; try again.");
    assert_eq!(READY_TITLE, "Ready to print");
    assert_eq!(BANDS_TITLE, "What each height is printed with");
    assert_eq!(SQUARES_TITLE, "Each square's flow");
}

/// The hub is "your Mac" and the computer running the app is "this computer", never "this Mac".
#[test]
fn no_sentence_calls_the_computer_running_the_app_this_mac() {
    let w = serde_json::to_string(&words()).unwrap();
    for text in [w.as_str(), CONNECT_FIRST, TOO_OLD, FOOTER, ENTRY_TEXT] {
        assert!(!text.contains("this Mac"), "{text}");
    }
}

// ---------------------------------------------------------------------------------------- the list

#[test]
fn the_hubs_list_becomes_eight_tests_with_their_defaults_and_five_not_offered() {
    let l = list_of("list_with_filament");
    assert_eq!(l.tests.len(), 8);
    assert_eq!(l.not_offered.len(), 5);
    assert_eq!(l.not_offered[0].id, "pressure_advance_line");
    assert!(l.not_offered.iter().all(|n| !n.why_not.is_empty() && !n.name.is_empty()));
    let t = test_named(&l, "temperature_tower");
    assert!(t.available && t.why_not.is_none());
    let got: Vec<(&str, Kind, &str)> = t.params.iter().map(|p| (p.key.as_str(), p.kind, p.default_value.as_str())).collect();
    // The brim default is a JSON false, read as the switch text "0" (the phone's `text()`), not as "false" or "".
    assert_eq!(got, vec![("start", Kind::Integer, "230"), ("end", Kind::Integer, "190"), ("brim", Kind::Bool, "0")]);
    assert_eq!(t.params[0].multiple_of, Some(5.0));
    assert_eq!((t.params[0].min, t.params[0].max), (Some(160.0), Some(500.0)));
    assert_eq!(t.row_text, t.what_it_tells_you, "an offered test's row says what it tells you");
    assert!(t.params[2].help.as_deref().unwrap().starts_with("Off unless you turn it on."));
}

/// A printer Orca has no profile for: every test is faded and says why, in the hub's words.
/// MUTANT: show `what_it_tells_you` for an unavailable test, or drop `why_not`.
#[test]
fn a_printer_with_no_profiles_shows_every_test_faded_with_the_hubs_reason() {
    let l = list_of("list_unprofiled_printer");
    assert_eq!(l.tests.len(), 8);
    for t in &l.tests {
        assert!(!t.available);
        assert_eq!(t.why_not.as_deref(), Some("I do not have slicing profiles for this printer yet. So I cannot make a calibration print for it."));
        assert_eq!(t.row_text, t.why_not.clone().unwrap());
    }
}

#[test]
fn a_test_with_no_reason_and_not_available_says_the_phones_fallback() {
    let l = list_view(&json!({"tests": [{"id": "x", "name": "X", "available": false}], "not_offered": []})).unwrap();
    assert_eq!(l.tests[0].row_text, "Not offered for this printer.");
    assert_eq!(cannot_slice(&l.tests[0], &BTreeMap::new(), Some("PLA"), "U1", false).unwrap(), "This test is not offered for U1.");
}

#[test]
fn a_list_that_is_not_an_object_is_an_error_and_a_test_without_an_id_is_dropped() {
    assert!(list_view(&json!([1, 2])).is_err());
    let l = list_view(&json!({"tests": [{"name": "no id"}, {"id": "ok"}]})).unwrap();
    assert_eq!(l.tests.len(), 1);
    assert_eq!(l.tests[0].name, "ok", "a missing name falls back to the id");
}

#[test]
fn a_parameter_with_no_label_gets_its_key_in_words() {
    let l = list_view(&json!({"tests": [{"id": "x", "params": [{"key": "wall_speed", "kind": "choice",
        "default": "a", "choices": [{"value": "a"}, {"value": 2, "label": "Two"}]}]}]})).unwrap();
    let p = &l.tests[0].params[0];
    assert_eq!(p.label, "Wall speed");
    assert_eq!(p.choices, vec![Choice { value: "a".into(), label: "a".into() }, Choice { value: "2".into(), label: "Two".into() }]);
}

// ---------------------------------------------------------------------------------------- the rules

#[test]
fn numbers_are_printed_the_way_the_phone_prints_a_limit() {
    for (v, want) in [(5.0, "5"), (160.0, "160"), (0.001, "0.001"), (0.5, "0.5"), (2.0, "2"), (1.25, "1.25"), (0.0, "0")] {
        assert_eq!(fmt(v), want, "{v}");
    }
}

/// `CalibrationRules.problem`, case by case, on the hub's own temperature-tower parameters.
/// MUTANT: drop any one branch of `problem`, or reword it.
#[test]
fn a_typed_value_the_hub_would_refuse_is_told_so_in_words() {
    let t = test_named(&list_of("list_with_filament"), "temperature_tower");
    let (start, brim) = (&t.params[0], &t.params[2]);
    assert_eq!(problem(start, "230"), None);
    assert_eq!(problem(start, " 235 "), None, "spaces are ignored");
    assert_eq!(problem(start, "191").unwrap(), "Hottest (bottom block): a multiple of 5.");
    assert_eq!(problem(start, "abc").unwrap(), "Hottest (bottom block): type a number.");
    assert_eq!(problem(start, "").unwrap(), "Hottest (bottom block): type a number.");
    assert_eq!(problem(start, "nan").unwrap(), "Hottest (bottom block): type a number.");
    assert_eq!(problem(start, "inf").unwrap(), "Hottest (bottom block): type a number.");
    assert_eq!(problem(start, "230.5").unwrap(), "Hottest (bottom block): a whole number.");
    assert_eq!(problem(start, "155").unwrap(), "Hottest (bottom block): at least 160 \u{00B0}C.");
    assert_eq!(problem(start, "505").unwrap(), "Hottest (bottom block): at most 500 \u{00B0}C.");
    assert_eq!(problem(brim, "whatever"), None, "a switch has nothing to get wrong");
}

#[test]
fn a_decimal_comma_is_read_as_a_decimal_point() {
    let pa = test_named(&list_of("list_with_filament"), "pressure_advance_tower");
    let start = &pa.params[0];
    assert_eq!(problem(start, "0,05"), None);
    assert_eq!(problem(start, "2,5").unwrap(), format!("{}: at most 2.", start.label), "no unit, so none is printed");
}

/// The order of the reasons Slice is off, as the phone has it. MUTANT: swap two, or drop the filament check.
#[test]
fn slice_is_off_for_the_phones_reasons_in_the_phones_order() {
    let l = list_of("list_with_filament");
    let t = test_named(&l, "temperature_tower");
    let none = BTreeMap::new();
    assert_eq!(cannot_slice(&t, &none, Some("Acme PLA"), "A1", false), None);
    assert_eq!(cannot_slice(&t, &none, None, "A1", false).unwrap(), "Choose a filament first.");
    assert_eq!(cannot_slice(&t, &none, Some(""), "A1", false).unwrap(), "Choose a filament first.");
    assert_eq!(cannot_slice(&t, &none, Some("Acme PLA"), "A1", true).unwrap(), "Slicing a test already.");
    assert_eq!(cannot_slice(&t, &vals(&[("end", "197")]), Some("Acme PLA"), "A1", false).unwrap(), "Coolest (top block): a multiple of 5.");
    // First problem wins, and an unavailable test beats everything.
    assert_eq!(cannot_slice(&t, &vals(&[("start", "191"), ("end", "197")]), Some("x"), "A1", false).unwrap(), "Hottest (bottom block): a multiple of 5.");
    let off = test_named(&list_of("list_unprofiled_printer"), "temperature_tower");
    assert!(cannot_slice(&off, &none, None, "Garage Printer", true).unwrap().starts_with("I do not have slicing profiles"));
    let c = check(&t, &vals(&[("end", "197")]), Some("x"), "A1", false);
    assert_eq!(c.problems.len(), 1);
    assert_eq!(c.cannot_slice, Some(c.problems[0].clone()));
}

// ---------------------------------------------------------------------------------------- the body

/// The body is the printer, the filament and the params, and NOTHING ELSE: no machine, process or vendor.
/// MUTANT: add `machine`/`process`/`vendor`, or send a switch as a string, or an integer as a float.
#[test]
fn the_body_carries_the_printer_the_filament_and_typed_params_with_their_types() {
    let l = list_of("list_with_filament");
    let t = test_named(&l, "temperature_tower");
    assert_eq!(
        body("acme-a1", "Acme PLA", &t.params, &BTreeMap::new()),
        json!({"printer": "acme-a1", "filament": "Acme PLA", "params": {"start": 230, "end": 190, "brim": false}})
    );
    assert_eq!(
        body("acme-a1", "Acme PLA", &t.params, &vals(&[("end", "200"), ("brim", "1"), ("start", " 240 ")])),
        json!({"printer": "acme-a1", "filament": "Acme PLA", "params": {"start": 240, "end": 200, "brim": true}})
    );
    // "true" turns a switch on as well; "230.0" in a whole-number box is still 230, not silently dropped.
    let b = body("p", "f", &t.params, &vals(&[("brim", "TRUE"), ("start", "230.0")]));
    assert_eq!(b["params"]["brim"], json!(true));
    assert_eq!(b["params"]["start"], json!(230));
    assert_eq!(b.as_object().unwrap().len(), 3);
}

#[test]
fn a_decimal_value_goes_as_a_number_and_a_choice_as_its_value() {
    let l = list_of("list_with_filament");
    let pa = test_named(&l, "pressure_advance_tower");
    let b = body("p", "f", &pa.params, &vals(&[("start", "0,02"), ("end", "0.1")]));
    assert_eq!(b["params"]["start"], json!(0.02));
    assert_eq!(b["params"]["end"], json!(0.1));
    let flow = test_named(&l, "flow_pass1");
    let b = body("p", "f", &flow.params, &BTreeMap::new());
    assert_eq!(b["params"], json!({"top_surface_pattern": "archimedeanchords"}));
}

// ---------------------------------------------------------------------------------------- the job

#[test]
fn a_running_test_shows_the_hubs_message_and_no_bar_without_a_percentage() {
    match job_view(&job("running"), "Acme A1").unwrap() {
        CalJob::Running { text, progress, elapsed } => {
            assert_eq!(text, "making the calibration model");
            assert_eq!(progress, None, "a bar exists only for a percentage Orca gave");
            assert!(elapsed.ends_with('s'));
        }
        other => panic!("{other:?}"),
    }
    let mut j = job("running");
    j["progress"]["message"] = json!("");
    j["progress"]["percent"] = json!(42.0);
    match job_view(&j, "A1").unwrap() {
        CalJob::Running { text, progress, .. } => {
            assert_eq!(text, "Slicing on your Mac\u{2026}");
            assert_eq!(progress, Some(0.42));
        }
        other => panic!("{other:?}"),
    }
}

/// What the hub says the print will contain, quoted from `request.calibration`: the bands, the verification, the
/// hub's warnings, and the time and filament. MUTANT: read `value` instead of the band text, or drop the verified line.
#[test]
fn a_finished_temperature_tower_lists_its_bands_and_the_hubs_own_check() {
    let r = ready(job_view(&job("done_temperature"), "Acme A1").unwrap());
    assert_eq!(r.title, "Ready to print");
    assert_eq!(r.summary.as_deref(), Some("1h 2m \u{00B7} 36 g of filament"));
    let run = r.run.expect("the hub described the calibration");
    assert_eq!(
        run.bands,
        vec![
            "0 to 10 mm: 230 \u{00B0}C",
            "10 to 20 mm: 225 \u{00B0}C",
            "20 to 30 mm: 220 \u{00B0}C",
            "30 to 40 mm: 215 \u{00B0}C",
            "40 to 50 mm: 210 \u{00B0}C",
            "50 to 60 mm: 205 \u{00B0}C",
            "60 to 70 mm: 200 \u{00B0}C",
        ]
    );
    assert!(run.squares.is_empty());
    let v = run.verified.expect("the hub checked the file");
    assert_eq!((v.message.as_str(), v.ok), ("All 7 steps are in the finished file.", Some(true)));
    assert!(r.can_queue && r.no_gcode.is_none());
    assert_eq!(r.queue_label, "Add to the queue for Acme A1");
    assert_eq!(r.warnings.len(), 1, "the hub's own warning is kept");
    assert!(r.warnings[0].starts_with("I could not read which nozzle"));
}

#[test]
fn flow_squares_are_listed_lowest_ratio_first_with_the_hubs_notes() {
    let run = ready(job_view(&job("done_flow"), "A1").unwrap()).run.unwrap();
    assert!(run.bands.is_empty());
    assert_eq!(run.squares, vec!["flowrate_m5: flow ratio 0.950", "flowrate_0: flow ratio 1.000", "flowrate_5: flow ratio 1.050"]);
    assert_eq!(run.notes, vec!["Your filament's flow ratio is 1. Each square is printed at that ratio changed by the percentage on it."]);
}

#[test]
fn a_test_that_steps_a_setting_shows_the_settings_value_as_the_phone_does() {
    let run = ready(job_view(&job("done_speed"), "A1").unwrap()).run.unwrap();
    assert!(!run.bands.is_empty());
    for line in &run.bands {
        assert!(line.contains(" to ") && line.contains(" mm: "), "{line}");
    }
}

#[test]
fn a_band_with_no_value_says_a_question_mark_and_a_list_value_is_joined() {
    let c = json!({"test": "t", "bands": [{"from_mm": 0.0, "to_mm": 5.0}, {"from_mm": 5.0, "to_mm": 10.5, "setting": {"key": "k", "value": ["1", 2]}}]});
    assert_eq!(run_view(&c).unwrap().bands, vec!["0 to 5 mm: ?", "5 to 10.5 mm: 1, 2"]);
    assert!(run_view(&json!({"bands": []})).is_none(), "no test name, no description");
}

/// A hub check that FAILED is shown as the danger line; nothing hides it.
#[test]
fn a_failed_verification_is_carried_with_ok_false() {
    let mut j = job("done_temperature");
    j["request"]["calibration"]["verified"] = json!({"ok": false, "message": "The finished file is missing 2 of the 7 steps."});
    let v = ready(job_view(&j, "A1").unwrap()).run.unwrap().verified.unwrap();
    assert_eq!(v.ok, Some(false));
    assert_eq!(v.message, "The finished file is missing 2 of the 7 steps.");
}

#[test]
fn a_failed_job_is_the_hubs_typed_message_and_never_offers_the_queue() {
    match job_view(&job("failed_no_model"), "Acme A1").unwrap() {
        CalJob::Failed { title, message, .. } => {
            assert_eq!(title, "This didn't slice");
            assert_eq!(message, "OrcaSlicer saved the calibration model as 0 parts, not one, so the hub cannot cut it. Nothing was sliced.");
        }
        other => panic!("{other:?}"),
    }
    // A job that failed with only a progress message (verification): that message, not a made-up one.
    let j = json!({"state": "failed", "progress": {"message": "The finished file is missing 2 of the 7 steps."}});
    match job_view(&j, "A1").unwrap() {
        CalJob::Failed { message, .. } => assert_eq!(message, "The finished file is missing 2 of the 7 steps."),
        other => panic!("{other:?}"),
    }
}

/// No G-code path means nothing to queue, and the screen says why instead of offering a button that cannot work.
/// MUTANT: set `can_queue` true regardless.
#[test]
fn a_finished_test_with_no_gcode_path_cannot_be_queued() {
    let mut j = job("done_temperature");
    j["result"]["gcode_path"] = Value::Null;
    let r = ready(job_view(&j, "A1").unwrap());
    assert!(!r.can_queue);
    assert_eq!(r.no_gcode.as_deref(), Some(slicing::NO_GCODE));
}

#[test]
fn only_the_parts_the_hub_reported_are_in_the_summary() {
    let mut j = job("done_temperature");
    j["result"]["filament_g"] = Value::Null;
    assert_eq!(ready(job_view(&j, "A1").unwrap()).summary.as_deref(), Some("1h 2m"));
    j["result"]["predicted_time_s"] = Value::Null;
    assert_eq!(ready(job_view(&j, "A1").unwrap()).summary, None);
}

#[test]
fn the_screen_check_round_trips_through_the_json_the_webview_sends() {
    let t = test_named(&list_of("list_with_filament"), "temperature_tower");
    let there = serde_json::to_value(&t).unwrap();
    assert!(there.get("whatItTellsYou").is_some() && there["params"][0].get("multipleOf").is_some());
    let back: TestView = serde_json::from_value(there).unwrap();
    assert_eq!(back, t);
}
