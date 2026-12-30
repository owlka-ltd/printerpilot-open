//! What a person would SEE on the slice screen, asserted on the hub's own wire (made by the hub's own
//! `SlicerService`, `ProfileStore`, `runner.slice` and routes in `make-slicing-fixture.py`).

use super::*;
use serde_json::json;

const WIRE: &str = include_str!("../../tests/fixtures/slicing_wire.json");

fn wire() -> Value {
    serde_json::from_str(WIRE).unwrap()
}

fn printers() -> Vec<Printer> {
    serde_json::from_value(wire()["printers"].clone()).unwrap()
}

fn printer(id: &str) -> Printer {
    printers().into_iter().find(|p| p.id == id).unwrap()
}

fn setup_for(id: &str, picks: Picks) -> SetupView {
    setup(&printers(), &printer(id), &wire()["presets"][id], &picks).expect("the hub's own answer")
}

fn chosen(v: &SetupView, list: &str) -> Option<String> {
    v.presets.iter().find(|l| l.id == list).and_then(|l| l.chosen.clone())
}

fn names(v: &SetupView, list: &str) -> Vec<String> {
    v.presets.iter().find(|l| l.id == list).unwrap().options.iter().map(|o| o.name.clone()).collect()
}

fn job(name: &str) -> Value {
    wire()["jobs"][name].clone()
}

fn view(name: &str) -> JobView {
    job_view(&job(name), "Acme A1").expect("the hub's own job")
}

// ------------------------------------------------------------------------------------- choosing

#[test]
fn the_first_look_picks_the_04_nozzle_the_matching_standard_profile_and_generic_pla() {
    let v = setup_for("acme-a1", Picks::default());
    assert_eq!(v.printer_id.as_deref(), Some("acme-a1"));
    assert_eq!(chosen(&v, "machine").as_deref(), Some("Acme A1 (0.4 nozzle)"));
    assert_eq!(chosen(&v, "process").as_deref(), Some("0.20mm Standard @Acme A1 (0.4 nozzle)"));
    assert_eq!(chosen(&v, "filament").as_deref(), Some("Generic PLA"));
    assert!(v.cannot_slice.is_none(), "with all three chosen, Slice is on: {:?}", v.cannot_slice);
    assert!(v.no_profiles.is_none() && v.blocked.is_none() && v.presets_problem.is_none());
}

#[test]
fn profiles_made_for_the_chosen_nozzle_come_first_and_the_rest_say_they_are_for_another() {
    let v = setup_for("acme-a1", Picks::default());
    let process = v.presets.iter().find(|l| l.id == "process").unwrap();
    assert_eq!(process.count_text, "4 available");
    let rows: Vec<(&str, Option<&str>)> = process.options.iter().map(|o| (o.name.as_str(), o.caution.as_deref())).collect();
    assert_eq!(rows[0], ("0.20mm Standard @Acme A1 (0.4 nozzle)", None), "the one made for this nozzle is first");
    for (name, caution) in &rows[1..] {
        assert_eq!(*caution, Some("Made for a different nozzle than (0.4 nozzle)"), "{name}");
    }
    assert!(names(&v, "process").contains(&"0.30mm Standard @Acme A1 (0.6 nozzle)".to_string()), "listed, never hidden");
}

#[test]
fn a_profile_the_hub_could_not_confirm_is_listed_and_says_so() {
    let v = setup_for("acme-a1", Picks::default());
    let process = v.presets.iter().find(|l| l.id == "process").unwrap();
    let cond = process.options.iter().find(|o| o.name == "0.20 Cond").expect("listed, not hidden");
    assert_eq!(cond.unverified.as_deref(), Some("Orca could not confirm this fits your printer"));
    let plain = process.options.iter().find(|o| o.name == "0.20mm Standard @Acme A1 (0.4 nozzle)").unwrap();
    assert!(plain.unverified.is_none());
}

#[test]
fn changing_the_nozzle_moves_the_print_profile_with_it_but_a_profile_picked_on_purpose_stays() {
    let moved = setup_for(
        "acme-a1",
        Picks {
            machine: Some("Acme A1 (0.6 nozzle)".into()),
            process: Some("0.20mm Standard @Acme A1 (0.4 nozzle)".into()),
            filament: None,
            changed: Some(Changed::Machine),
        },
    );
    assert_eq!(chosen(&moved, "machine").as_deref(), Some("Acme A1 (0.6 nozzle)"));
    assert_eq!(
        chosen(&moved, "process").as_deref(),
        Some("0.30mm Standard @Acme A1 (0.6 nozzle)"),
        "Orca refuses a 0.4 mm profile on a 0.6 mm nozzle, so the profile follows the nozzle"
    );
    assert_eq!(names(&moved, "process")[0], "0.30mm Standard @Acme A1 (0.6 nozzle)", "and the list re-orders to match");
    // The customer then picks the 0.4 profile on purpose: it stays, with its caution showing.
    let on_purpose = setup_for(
        "acme-a1",
        Picks {
            machine: Some("Acme A1 (0.6 nozzle)".into()),
            process: Some("0.20mm Standard @Acme A1 (0.4 nozzle)".into()),
            filament: None,
            changed: Some(Changed::Process),
        },
    );
    assert_eq!(chosen(&on_purpose, "process").as_deref(), Some("0.20mm Standard @Acme A1 (0.4 nozzle)"));
    let o = on_purpose.presets.iter().find(|l| l.id == "process").unwrap().options.iter().find(|o| o.name == "0.20mm Standard @Acme A1 (0.4 nozzle)").unwrap();
    assert_eq!(o.caution.as_deref(), Some("Made for a different nozzle than (0.6 nozzle)"));
}

#[test]
fn a_name_the_hub_no_longer_lists_is_replaced_by_a_default_and_never_sent_on() {
    let v = setup_for(
        "acme-a1",
        Picks { machine: Some("Gone".into()), process: Some("Gone too".into()), filament: Some("Nor this".into()), changed: None },
    );
    assert_eq!(chosen(&v, "machine").as_deref(), Some("Acme A1 (0.4 nozzle)"));
    assert_eq!(chosen(&v, "process").as_deref(), Some("0.20mm Standard @Acme A1 (0.4 nozzle)"));
    assert_eq!(chosen(&v, "filament").as_deref(), Some("Generic PLA"));
}

#[test]
fn a_machine_name_with_no_nozzle_tag_makes_every_profile_fit_and_warns_about_none() {
    let v = setup_for("sv08-max", Picks::default());
    let process = v.presets.iter().find(|l| l.id == "process").unwrap();
    assert!(process.options.iter().all(|o| o.caution.is_none()), "{:?}", process.options);
    assert_eq!(chosen(&v, "machine").as_deref(), Some("Sovol SV08 MAX 0.4 nozzle"));
    assert_eq!(chosen(&v, "filament").as_deref(), Some("Generic PLA"));
}

#[test]
fn a_printer_orca_has_no_profile_for_says_so_by_name_and_cannot_be_sliced() {
    let v = setup_for("mystery", Picks::default());
    let said = "OrcaSlicer has no profiles for Garage Printer, so it cannot be sliced from here. Choose another printer.";
    assert_eq!(v.no_profiles.as_deref(), Some(said));
    assert_eq!(v.cannot_slice.as_deref(), Some(said));
    assert!(v.presets.is_empty(), "no empty dropdowns to choose nothing from");
}

#[test]
fn every_printer_is_offered_with_its_name_and_kind() {
    let v = setup_for("acme-a1", Picks::default());
    let got: Vec<(&str, &str, &str)> = v.printers.iter().map(|p| (p.id.as_str(), p.name.as_str(), p.kind.as_str())).collect();
    assert_eq!(
        got,
        vec![("acme-a1", "Acme A1", "Acme A1"), ("sv08-max", "SV08 Max", "Sovol SV08 MAX"), ("mystery", "Garage Printer", "Nobody Nothing 9000")]
    );
}

#[test]
fn a_slice_is_only_allowed_for_names_the_hub_lists_now_and_carries_the_machines_vendor() {
    let presets = &wire()["presets"]["acme-a1"];
    let ok = slice_choice(presets, "Acme A1 (0.4 nozzle)", "0.20mm Standard @Acme A1 (0.4 nozzle)", "Acme PLA");
    assert_eq!(ok, Ok(Some("Acme".to_string())));
    for (m, p, f) in [
        ("Acme A1 (0.9 nozzle)", "0.20mm Standard @Acme A1 (0.4 nozzle)", "Acme PLA"),
        ("Acme A1 (0.4 nozzle)", "Not A Profile", "Acme PLA"),
        ("Acme A1 (0.4 nozzle)", "0.20mm Standard @Acme A1 (0.4 nozzle)", "Not A Filament"),
    ] {
        assert_eq!(slice_choice(presets, m, p, f), Err(CHOOSE_PRESETS.to_string()), "{m} / {p} / {f}");
    }
    let none = slice_choice(&wire()["presets"]["mystery"], "x", "y", "z").unwrap_err();
    assert!(none.starts_with("OrcaSlicer has no profiles for"), "{none}");
}

// ------------------------------------------------------------------------------------- a slice running

#[test]
fn a_slice_with_no_percentage_from_orca_shows_no_bar_at_all() {
    match view("running") {
        JobView::Running { title, progress, message, baseline_note, closing_note, .. } => {
            assert_eq!(title, "Slicing");
            assert_eq!(progress, None, "a bar that creeps on a timer is a number nobody measured");
            assert_eq!(message, None);
            assert_eq!(baseline_note, None, "one slice as the presets are: there is no second pass to explain");
            assert!(closing_note.starts_with("Your Mac is doing the work."), "{closing_note}");
        }
        other => panic!("{other:?}"),
    }
}

#[test]
fn a_percentage_orca_did_report_becomes_a_bar_and_its_message_is_shown() {
    match view("running_with_percent") {
        JobView::Running { progress, message, .. } => {
            assert_eq!(progress, Some(0.42));
            assert_eq!(message.as_deref(), Some("progress 42%"));
        }
        other => panic!("{other:?}"),
    }
}

#[test]
fn elapsed_time_reads_in_seconds_then_minutes_and_seconds() {
    let mut j = job("running");
    for (secs, want) in [(0.2, "0s"), (59.4, "59s"), (65.0, "1m 5s"), (600.0, "10m 0s")] {
        j["progress"]["elapsed_s"] = json!(secs);
        match job_view(&j, "").unwrap() {
            JobView::Running { elapsed, .. } => assert_eq!(elapsed, want),
            other => panic!("{other:?}"),
        }
    }
}

// ------------------------------------------------------------------------------------- a slice done

#[test]
fn a_finished_slice_shows_the_numbers_orca_measured_and_nothing_it_did_not() {
    match view("done") {
        JobView::Done { title, tiles, warnings, can_queue, no_gcode, .. } => {
            assert_eq!(title, "Sliced for Acme A1");
            let got: Vec<(&str, &str)> = tiles.iter().map(|t| (t.label.as_str(), t.value.as_str())).collect();
            assert_eq!(
                got,
                vec![
                    ("Print time", "2h 14m"),
                    ("Filament", "36.4 g · 1.0 m"),
                    ("Layers", "130"),
                    ("Height", "26 mm"),
                    ("Material cost", "0.10"),
                ]
            );
            assert!(warnings.is_empty(), "{warnings:?}");
            assert!(can_queue && no_gcode.is_none());
        }
        other => panic!("{other:?}"),
    }
}

#[test]
fn a_figure_orca_did_not_report_reads_unknown_and_a_missing_cost_has_no_tile() {
    let mut j = job("done");
    for k in ["predicted_time_s", "filament_g", "filament_mm", "layer_count", "object_height_mm"] {
        j["result"][k] = Value::Null;
    }
    j["result"]["filament_cost"] = json!(0.0);
    match job_view(&j, "Acme A1").unwrap() {
        JobView::Done { tiles, .. } => {
            let got: Vec<(&str, &str)> = tiles.iter().map(|t| (t.id.as_str(), t.value.as_str())).collect();
            assert_eq!(got, vec![("time", "Unknown"), ("filament", "Unknown"), ("layers", "Unknown"), ("height", "Unknown")]);
        }
        other => panic!("{other:?}"),
    }
}

#[test]
fn a_two_plate_file_says_only_the_first_plate_goes_to_the_queue_and_quotes_the_hubs_own_warning() {
    match view("done_two_plates") {
        JobView::Done { warnings, .. } => {
            assert_eq!(warnings[0], "This file has 2 plates. Orca sliced all of them, and the first plate is what goes to the queue.");
            assert!(warnings.contains(&"2 plates were produced; reporting plate_1.gcode.".to_string()), "{warnings:?}");
            assert_eq!(warnings.len(), 2, "the hub's warning appears on the job and the result but is shown once: {warnings:?}");
        }
        other => panic!("{other:?}"),
    }
}

#[test]
fn a_slice_with_no_gcode_path_says_so_instead_of_offering_the_queue() {
    let mut j = job("done");
    j["result"]["gcode_path"] = Value::Null;
    match job_view(&j, "Acme A1").unwrap() {
        JobView::Done { can_queue, no_gcode, .. } => {
            assert!(!can_queue);
            assert_eq!(no_gcode.as_deref(), Some("Orca did not report where it saved the G-code, so it cannot be added to the queue."));
        }
        other => panic!("{other:?}"),
    }
    assert_eq!(gcode_of(&j), None, "and nothing can be queued from it");
}

#[test]
fn a_done_with_violations_slice_is_titled_as_a_warning_and_quotes_the_hubs_message() {
    // The hub produces this state only for a changed locked setting, which this screen never sends, so the one word
    // that differs is set by hand on the hub's own finished job. What is pinned is how the screen reads that state.
    let mut j = job("done");
    j["state"] = json!("done_with_violations");
    j["progress"]["message"] = json!("Sliced, but a locked setting was changed; see the plan card.");
    match job_view(&j, "Acme A1").unwrap() {
        JobView::Done { title, warnings, .. } => {
            assert_eq!(title, "Sliced, with a warning");
            assert_eq!(warnings[0], "Sliced, but a locked setting was changed; see the plan card.");
        }
        other => panic!("{other:?}"),
    }
}

#[test]
fn with_no_printer_name_the_title_does_not_invent_one() {
    match job_view(&job("done"), "").unwrap() {
        JobView::Done { title, .. } => assert_eq!(title, "Sliced for your printer"),
        other => panic!("{other:?}"),
    }
}

// ------------------------------------------------------------------------------------- a slice failed

#[test]
fn a_failed_slice_quotes_the_hubs_message_and_what_orca_said_and_everything_it_printed() {
    match view("failed_invalid_setting") {
        JobView::Failed { title, message, said, raw } => {
            assert_eq!(title, "This didn't slice");
            assert_eq!(message, "OrcaSlicer refused a setting value as invalid, so nothing was sliced. Orca's own message, which names the setting, is attached.");
            assert_eq!(said.as_deref(), Some("Param values in 3mf/config error:  layer_height: invalid value -1.000000"));
            let raw = raw.expect("Orca printed things");
            assert_eq!(raw.exit_code.as_deref(), Some("238"));
            let blocks: Vec<(&str, &str)> = raw.blocks.iter().map(|b| (b.title.as_str(), b.text.as_str())).collect();
            assert_eq!(
                blocks,
                vec![
                    ("Standard output", "run found error, exit"),
                    ("Errors", "Param values in 3mf/config error: \nlayer_height: invalid value -1.000000"),
                    ("Log", "fake orca log line 1\nfake orca log line 2"),
                ]
            );
        }
        other => panic!("{other:?}"),
    }
}

#[test]
fn a_failure_with_nothing_orca_said_shows_no_orca_said_and_only_the_streams_that_have_text() {
    match view("failed_silent") {
        JobView::Failed { message, said, raw, .. } => {
            assert!(message.starts_with("OrcaSlicer failed (exit code 232) and printed no explanation."), "{message}");
            assert_eq!(said, None);
            let raw = raw.unwrap();
            assert_eq!(raw.exit_code.as_deref(), Some("232"));
            assert_eq!(raw.blocks.iter().map(|b| b.title.as_str()).collect::<Vec<_>>(), vec!["Log"], "empty streams are not drawn");
        }
        other => panic!("{other:?}"),
    }
}

#[test]
fn an_enormous_stream_is_trimmed_to_its_tail_and_says_so() {
    let mut j = job("failed_noisy");
    let long: String = (0..9_000).map(|i| char::from(b'a' + (i % 26) as u8)).collect();
    j["result"]["error"]["stderr"] = json!(long);
    match job_view(&j, "").unwrap() {
        JobView::Failed { raw, .. } => {
            let b = raw.unwrap().blocks.into_iter().find(|b| b.title == "Errors").unwrap();
            assert_eq!(b.text.chars().count(), 6_000);
            assert!(long.ends_with(&b.text), "the useful end is kept");
            assert_eq!(b.clipped.as_deref(), Some("Showing the last 6000 characters."));
        }
        other => panic!("{other:?}"),
    }
}

#[test]
fn a_failure_with_no_typed_error_uses_the_hubs_own_message_and_never_a_made_up_reason() {
    let mut j = job("failed_noisy");
    j["result"]["error"] = Value::Null;
    j["progress"]["message"] = json!("Unexpected error: disk full");
    match job_view(&j, "").unwrap() {
        JobView::Failed { message, raw, .. } => {
            assert_eq!(message, "Unexpected error: disk full");
            assert!(raw.is_none());
        }
        other => panic!("{other:?}"),
    }
    j["progress"]["message"] = json!("");
    match job_view(&j, "").unwrap() {
        JobView::Failed { message, .. } => assert_eq!(message, "The slice did not finish."),
        other => panic!("{other:?}"),
    }
}

#[test]
fn a_state_the_app_does_not_know_ends_the_wait_and_a_slice_that_is_not_ok_is_not_a_success() {
    let mut j = job("done");
    j["state"] = json!("some_future_state");
    assert!(matches!(job_view(&j, "").unwrap(), JobView::Failed { .. }), "an unknown state must not poll for ever");
    let mut j = job("done");
    j["result"]["ok"] = json!(false);
    assert!(matches!(job_view(&j, "").unwrap(), JobView::Failed { .. }), "done with result.ok false is not a success");
    assert_eq!(gcode_of(&j), None);
}

// ------------------------------------------------------------------------------------- the rest

#[test]
fn the_queue_calls_the_job_by_its_model_name_without_the_extension() {
    assert_eq!(display_name("Dragon Egg.stl"), "Dragon Egg");
    assert_eq!(display_name("Robin+Coloured+17cm.3mf"), "Robin+Coloured+17cm");
    assert_eq!(display_name("archive.v2.3mf"), "archive.v2");
    assert_eq!(display_name("noextension"), "noextension");
    assert_eq!(display_name(".hidden"), ".hidden");
}

#[test]
fn the_hubs_path_for_a_finished_slice_is_what_gets_queued_and_nothing_else() {
    let w = wire();
    assert_eq!(gcode_of(&w["jobs"]["done"]).as_deref(), w["jobs"]["done"]["result"]["gcode_path"].as_str());
    assert_eq!(gcode_of(&w["jobs"]["running"]), None, "an unfinished slice has nothing to queue");
    assert_eq!(gcode_of(&w["jobs"]["failed_silent"]), None, "nor does a failed one");
    // A path the hub reported is still not queueable unless the slice finished and was ok: a slice that is still
    // running, or that Orca failed after writing a file, must not be listed in the queue.
    let mut running = w["jobs"]["done"].clone();
    running["state"] = json!("running");
    assert_eq!(gcode_of(&running), None, "a slice still running has no finished file");
    let mut not_ok = w["jobs"]["done"].clone();
    not_ok["result"]["ok"] = json!(false);
    assert_eq!(gcode_of(&not_ok), None, "a result Orca says is not ok is not a file to print");
}

#[test]
fn the_lost_sentences_are_the_phones() {
    assert_eq!(lost_touch("boom"), "Lost touch with the hub (boom). Your Mac may still be slicing; come back and slice again to check.");
    assert_eq!(FORGOTTEN, "Your hub no longer has this slice. It may have restarted. Slice again to be sure.");
    match lost(FORGOTTEN.to_string()) {
        JobView::Lost { title, text } => {
            assert_eq!(title, "Lost track of the slice");
            assert_eq!(text, FORGOTTEN);
        }
        other => panic!("{other:?}"),
    }
}

// A FILAMENT NAMED FOR ANOTHER NOZZLE IS A LAST RESORT (real-maker check: Make showed "Generic PLA @U1 0.2 nozzle"
// beside "Nozzle 0.4 mm", the first "Generic PLA" in Orca's list). MUTATION: drop `other_nozzle` -> red.
#[test]
fn the_default_filament_fits_the_machines_nozzle() {
    let e = |n: &str| WireEntry { name: n.into(), vendor: "Snapmaker".into(), printer_variant: String::new(), compatible: Some("yes".into()) };
    let list = [e("Generic PLA @U1 0.2 nozzle"), e("Generic PLA @U1 0.6 nozzle"), e("Generic PLA @U1"), e("Snapmaker PLA @U1")];
    assert_eq!(default_filament(&list, Some("Snapmaker U1 (0.4 nozzle)")).as_deref(), Some("Generic PLA @U1"));
    assert_eq!(default_filament(&list, Some("Snapmaker U1 (0.2 nozzle)")).as_deref(), Some("Generic PLA @U1 0.2 nozzle"));
    let only = [e("Generic PLA @U1 0.2 nozzle")];
    assert_eq!(default_filament(&only, Some("Snapmaker U1 (0.4 nozzle)")).as_deref(), Some("Generic PLA @U1 0.2 nozzle"), "nothing fits: still one");
    assert_eq!(named_nozzle("Snapmaker U1 (0.4 nozzle)"), Some(0.4));
    assert_eq!(named_nozzle("Generic PLA"), None);
}
