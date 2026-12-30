// The model page's words, bodies and slicing run. Every hub answer is the hub's own (`prepare_wire.json`).
use super::*;
use crate::model::{Camera, State};

const PREP_WIRE: &str = include_str!("../../tests/fixtures/prepare_wire.json");

fn pw() -> Value {
    serde_json::from_str(PREP_WIRE).unwrap()
}

fn u1(materials: Value) -> Printer {
    Printer {
        id: "u1".into(),
        name: "Snapmaker U1".into(),
        brand: Some("Snapmaker".into()),
        online: true,
        state: State::Idle,
        capabilities: vec!["start".into()],
        materials: materials.as_array().cloned().unwrap_or_default(),
        cameras: vec![Camera { id: "u1-cam".into(), ..Default::default() }],
        ..Default::default()
    }
}

fn four_heads() -> Value {
    json!([
        {"slot": 0, "tool": 0, "colour_hex": "#F4F4F1", "type": "PLA"},
        {"slot": 1, "tool": 1, "colour_hex": "#D63A3A", "type": "PLA"},
        {"slot": 2, "tool": 2, "colour_hex": "#2E9E4E", "type": "PLA"},
        {"slot": 3, "tool": 3, "colour_hex": "#111111", "type": "PLA"}
    ])
}

fn ask() -> Ask {
    Ask { path: "/lib/Slinky slipper v2.3mf".into(), name: "Slinky slipper v2".into(), printer_id: "u1".into(), printer_name: "Snapmaker U1".into(), copies: 1, ..Default::default() }
}

// ------------------------------------------------------------------------------------------- kept on the hub

#[test]
fn the_page_is_kept_under_its_key_and_an_impossible_state_is_refused_before_sending() {
    assert_eq!(kept_path("/lib/a b.3mf"), "/v1/model-page?key=%2Flib%2Fa%20b.3mf");
    let ok = put_body("/lib/a.3mf", &json!({"step": "settings", "printer_id": "u1"})).unwrap();
    assert_eq!(ok, json!({"key": "/lib/a.3mf", "state": {"step": "settings", "printer_id": "u1"}}));
    assert!(put_body("", &json!({})).is_err(), "no key, nothing sent");
    assert!(put_body("k", &json!([1])).is_err(), "the hub keeps an object only");
    assert!(put_body("k", &json!({"step": "print"})).is_err(), "the hub knows model, settings and preview only");
    let big = "x".repeat(MAX_STATE_BYTES + 1);
    assert!(put_body("k", &json!({"note": big})).is_err(), "over 64 KB the hub refuses, so this does first");
}

#[test]
fn a_kept_page_reads_its_state_and_time_and_nothing_kept_is_none() {
    let k = read_kept(&json!({"key": "k", "state": {"step": "preview"}, "updated_at": "2025-02-02T21:40:00Z"})).unwrap();
    assert_eq!(k.state, json!({"step": "preview"}));
    assert_eq!(k.updated_at.as_deref(), Some("2025-02-02T21:40:00Z"));
    assert!(read_kept(&json!({"reason": "Nothing kept for this model."})).is_none());
}

// ------------------------------------------------------------------------------------------- what is loaded

#[test]
fn the_heads_are_the_printers_own_report_in_its_order_with_their_colours_named() {
    let l = loaded(&u1(four_heads()));
    assert_eq!(l.short_name, "U1");
    let texts: Vec<&str> = l.heads.iter().map(|h| h.text.as_str()).collect();
    assert_eq!(texts, vec!["Head 1 · White PLA", "Head 2 · Red PLA", "Head 3 · Green PLA", "Head 4 · Black PLA"]);
    assert_eq!(l.sentence.as_deref(), Some("The U1 reports head 1 White, 2 Red, 3 Green, 4 Black."));
    assert_eq!(l.heads[1].tool, 1);
    assert_eq!(l.camera_id.as_deref(), Some("u1-cam"));
    assert!(l.can_start_now);
}

#[test]
fn every_ams_tray_is_its_own_head_though_all_report_tool_zero() {
    // The workshop A1's real shape: one nozzle, four AMS trays, each `tool: 0`. Keyed by tool, all four were one head and
    // the hub's suggestion for tray 2 matched nothing (Mac UX sweep).
    let ams = json!([
        {"slot": 0, "tool": 0, "colour_hex": "#2E7D32", "type": "PLA"},
        {"slot": 1, "tool": 0, "colour_hex": "#FDD835", "type": "PLA"},
        {"slot": 2, "tool": 0, "colour_hex": "#C62828", "type": "PLA"},
        {"slot": 3, "tool": 0, "colour_hex": "#111111", "type": "PLA"}
    ]);
    let l = loaded(&u1(ams));
    let tools: Vec<i64> = l.heads.iter().map(|h| h.tool).collect();
    assert_eq!(tools, vec![0, 1, 2, 3]);
    assert!(l.fingerprint.starts_with("0:#2E7D32:PLA|1:#FDD835:PLA|2:"), "{}", l.fingerprint);
}

#[test]
fn an_untagged_white_slot_is_not_known_and_a_tagged_white_spool_is_white() {
    // The hub's rule (adapt/engine.py `_colour_mapping`): opaque white with no tag is what a blank spool looks like.
    let l = loaded(&u1(json!([
        {"slot": 0, "tool": 0, "colour_hex": "#FFFFFF", "type": "PLA", "spool_id": null},
        {"slot": 1, "tool": 1, "colour_hex": "#FFFFFFFF", "type": "PLA", "spool_id": "00B95002"}
    ])));
    assert_eq!(l.heads[0].colour, None);
    assert_eq!(l.heads[0].text, "Head 1 · PLA, colour not known");
    assert_eq!(l.heads[1].text, "Head 2 · White PLA");
    assert_eq!(l.sentence.as_deref(), Some("The U1 reports head 1 not known, 2 White."));
}

// THE U1's OWN WHITE IS WHITE (real-maker check; printer-safety "FILE COLOURS MUST MATCH"): a U1 head keeps its own
// record of the reel (the hub marks it `official`), and Make called its white head 2 "colour not known" while the U1's
// page showed white. MUTATION: drop `own_record` from reported_colour -> red.
#[test]
fn a_u1_heads_own_white_is_white_not_unknown() {
    let l = loaded(&u1(json!([
        {"slot": 0, "tool": 0, "colour_hex": "#7CB342", "type": "PLA", "official": false},
        {"slot": 1, "tool": 1, "colour_hex": "#FFFFFF", "type": "PLA", "official": false, "spool_id": null}
    ])));
    assert_eq!(l.heads[1].colour.as_deref(), Some("#FFFFFF"));
    assert_eq!(l.heads[1].text, "Head 2 · White PLA");
    assert!(l.sentence.unwrap().contains("2 White"));
}

// "Both colours are loaded" only when each colour sits on a head of that colour. MUTATION: check only target_slot -> red.
#[test]
fn loaded_is_said_only_when_every_colour_matches_its_head() {
    let w = pw();
    let checks_for = |grades: [&str; 2]| {
        let mut sliced = w["job_sliced"].clone();
        sliced["result"]["materials"] = json!({"capacity": {"kind": "tools", "slots": 4}, "assignments": [
            {"source_slot": 1, "source_colour": "#2E7D32", "target_slot": 0, "match": grades[0]},
            {"source_slot": 2, "source_colour": "#C62828", "target_slot": 1, "match": grades[1]}]});
        let mut run = Run::new(ask(), "x".into());
        let r = make::read_job(&sliced).unwrap().result.unwrap();
        run.stage = Stage::Done { sliced_job: "j".into(), result: r.clone() };
        preview(&run, "j", &r).checks.into_iter().map(|c| (c.tone.to_string(), c.text)).collect::<Vec<_>>()
    };
    let good = checks_for(["exact", "close"]);
    assert!(good.iter().any(|(t, x)| t == "good" && x.starts_with("Both colours are loaded")), "{good:?}");
    let wrong = checks_for(["exact", "poor"]);
    assert!(!wrong.iter().any(|(_, x)| x.contains("are loaded")), "{wrong:?}");
    assert!(wrong.iter().any(|(t, x)| t == "warning" && x.starts_with("One colour prints from a head")), "{wrong:?}");
    let unsure = checks_for(["exact", "order"]);
    assert!(unsure.iter().any(|(t, x)| t == "warning" && x.contains("does not say what colour")), "{unsure:?}");
}

#[test]
fn a_head_with_no_colour_is_never_called_white() {
    let l = loaded(&u1(json!([{"tool": 0, "type": "PLA"}, {"tool": 1, "colour_hex": "#FFFFFF", "type": "PLA"}])));
    assert_eq!(l.heads[0].colour, None);
    assert_eq!(l.heads[0].text, "Head 1 · PLA, colour not known");
    assert!(l.sentence.unwrap().contains("head 1 not known"));
}

#[test]
fn reloading_a_head_changes_the_fingerprint_so_an_old_confirmation_is_cleared() {
    let before = loaded(&u1(four_heads())).fingerprint;
    let mut swapped = four_heads();
    swapped[0]["colour_hex"] = json!("#D63A3A");
    swapped[1]["colour_hex"] = json!("#F4F4F1");
    assert_ne!(loaded(&u1(swapped)).fingerprint, before, "white and red swapped between heads: the white-newts case");
    let mut material = four_heads();
    material[2]["type"] = json!("PETG");
    assert_ne!(loaded(&u1(material)).fingerprint, before);
    assert_eq!(loaded(&u1(four_heads())).fingerprint, before, "the same report is the same fingerprint");
}

#[test]
fn a_busy_or_offline_printer_says_why_print_now_is_not_offered() {
    let mut p = u1(four_heads());
    p.state = State::Printing;
    let l = loaded(&p);
    assert!(!l.can_start_now);
    assert_eq!(l.why_not_now.as_deref(), Some("Snapmaker U1 is printing already."));
    p.online = false;
    assert_eq!(loaded(&p).state_word, "Offline");
}

#[test]
fn short_names_drop_the_brand_only() {
    assert_eq!(short_name("Sovol SV08 Max", None), "SV08 Max");
    assert_eq!(short_name("Bambu H3C", None), "H3C");
    assert_eq!(short_name("Kitchen printer", None), "Kitchen printer");
    assert_eq!(short_name("U1", None), "U1");
}

// ------------------------------------------------------------------------------------------- the file's colours

#[test]
fn the_files_colours_and_each_printers_suggested_heads_come_from_the_inspection() {
    let i = inspected(&pw()["inspect_four"]["body"]);
    let names: Vec<&str> = i.colours.iter().map(|c| c.name.as_str()).collect();
    assert_eq!(names, vec!["Red", "Green", "Blue", "Yellow"]);
    let u = i.printers.iter().find(|p| p.printer_id == "u1").unwrap();
    assert!(u.fits);
    assert_eq!(u.suggested.get("2"), Some(&1));
    assert_eq!(u.basis_sentence.as_deref(), Some("I matched each colour to the closest one you have loaded."));
    assert_eq!(u.machine.as_deref(), Some("Snapmaker U1 (0.4 nozzle)"));
    let max = i.printers.iter().find(|p| p.printer_id == "max").unwrap();
    assert!(!max.fits);
    assert!(max.one_colour_offered);
    assert_eq!(max.note.as_deref(), Some("This uses 4 colours and your printer has one. I can print it in one colour instead."));
    // MUTANT: `only_colour: None`. Four listed; only the hub's own count says one is used, and no count is not one.
    assert_eq!(i.only_colour, None);
    let mut raw = pw()["inspect_four"]["body"].clone();
    raw["colours_used"] = serde_json::json!([3]);
    assert_eq!(inspected(&raw).only_colour, Some(3));
    raw["origin"]["filament_types"] = serde_json::json!(["PLA", "PLA", "PETG", "PLA"]);
    assert_eq!(inspected(&raw).material.as_deref(), Some("PETG")); // MUTANT: the first listed
    raw["colours_used"] = serde_json::json!([1, 3]);
    assert_eq!(inspected(&raw).material, None);
    assert_eq!(inspected(&raw).only_colour, None);
    assert!(i.fits_text.ends_with("only") || i.fits_text.contains("U1"), "{}", i.fits_text);
}

// ------------------------------------------------------------------------------------------- the run

#[test]
fn every_apply_says_slice_false_and_carries_the_confirmed_colours_and_his_changes_only() {
    let mut a = ask();
    a.colour_map = Some(BTreeMap::from([("1".to_string(), 1), ("2".to_string(), 0)]));
    a.told = true;
    a.edits = BTreeMap::from([("wall_loops".to_string(), vec!["3".to_string()]), ("nozzle_temperature".to_string(), vec!["215".into(), "220".into()])]);
    let b = apply_body(&a);
    assert_eq!(b["slice"], json!(false), "preparing never slices");
    assert_eq!(b["colour_map"], json!({"1": 1, "2": 0}));
    assert_eq!(b["colour_map_told"], json!(true));
    // Each with his reason: the hub refuses a change that carries none (ask/slice.py "No reason was given"), and every edit
    // made on this page was silently left out of the slice until then.
    assert_eq!(
        b["asked"],
        json!([{"key": "nozzle_temperature", "value": "215,220", "why": CHANGED_BY_HIM}, {"key": "wall_loops", "value": "3", "why": CHANGED_BY_HIM}])
    );
    assert!(!b.to_string().contains("brim"), "nothing he did not change is sent");
    let plain = apply_body(&ask());
    assert!(plain.get("asked").is_none() && plain.get("colour_map").is_none() && plain.get("colour_map_told").is_none());
    let mut accepted = a.clone();
    accepted.told = false;
    assert!(apply_body(&accepted).get("colour_map_told").is_none(), "accepting the hub's match is not telling it what is loaded");
}

#[test]
fn prepared_then_sliced_then_done_with_the_slice_asked_for_exactly_once() {
    let w = pw();
    let mut run = Run::new(ask(), "7b9e4f39ccc1".into());
    let queued = make::read_job(&w["apply_accepted"]).unwrap();
    assert_eq!(polled(&mut run, &queued), Next::Wait);
    let prepared = make::read_job(&w["job_prepared"]).unwrap();
    assert_eq!(polled(&mut run, &prepared), Next::Slice { job: "7b9e4f39ccc1".into() });
    // A second poll answer for the same prepared job must not ask for a second slice.
    assert_eq!(polled(&mut run, &prepared), Next::Nothing);
    slice_started(&mut run, &w["slice_accepted"]);
    assert_eq!(poll_target(&run).as_deref(), Some("030ecf47fa58"));
    let sliced = make::read_job(&w["job_sliced"]).unwrap();
    assert!(matches!(polled(&mut run, &sliced), Next::ReadBed { .. }));
    assert!(run.finished());
    run.bed_c = Some(60);
    let v = view(7, &run);
    assert_eq!(v.stage, "done");
    let p = v.preview.unwrap();
    assert_eq!(p.figures[0].value, "1 h 2 m");
    assert_eq!(p.checks[0].text, "Bed is 60°, above the 50° minimum");
    assert_eq!(p.checks[1].text, "All 4 colours are loaded on the U1");
    assert_eq!(p.picture, "/v1/queue/candidates/030ecf47fa58/picture");
}

#[test]
fn copies_are_laid_out_on_the_prepared_file_before_the_slice() {
    let w = pw();
    let mut a = ask();
    a.copies = 2;
    let mut run = Run::new(a, "7b9e4f39ccc1".into());
    let prepared = make::read_job(&w["job_prepared"]).unwrap();
    assert_eq!(polled(&mut run, &prepared), Next::Copies { job: "7b9e4f39ccc1".into() });
    let c = &w["copies_two"];
    assert_eq!(copies_answered(&mut run, 200, &c["body"]), Next::Slice { job: "7b9e4f39ccc1".into() });
    assert_eq!(run.copies_note.as_deref(), Some("2 on the plate."));
    let mut refused = Run::new({ let mut a = ask(); a.copies = 400; a }, "7b9e4f39ccc1".into());
    polled(&mut refused, &prepared);
    assert_eq!(copies_answered(&mut refused, 422, &json!({"reason": "Only 81 fit.", "fix": "Ask for 81 or fewer."})), Next::Nothing);
    assert_eq!(view(1, &refused).failure.as_deref(), Some("Only 81 fit. Ask for 81 or fewer."));
}

#[test]
fn a_refused_prepare_is_the_hubs_own_sentence_and_nothing_is_sliced() {
    let w = pw();
    let mut run = Run::new(ask(), "118337e5ef0b".into());
    let refused = make::read_job(&w["job_refused"]).unwrap();
    assert_eq!(polled(&mut run, &refused), Next::Nothing);
    let v = view(1, &run);
    assert_eq!(v.stage, "failed");
    assert_eq!(v.failure.as_deref(), Some("This is 340 mm tall and your U1 tops out at 335 mm."));
}

#[test]
fn a_failed_slice_names_the_setting_he_changed_so_it_can_be_opened() {
    let mut a = ask();
    a.edits = BTreeMap::from([("wall_loops".to_string(), vec!["3".to_string()]), ("spiral_mode".to_string(), vec!["1".to_string()])]);
    let mut run = Run::new(a, "j".into());
    run.stage = Stage::Failed { sentence: "Orca would not accept wall loops 3 together with spiral vase.".into() };
    let v = view(1, &run);
    assert_eq!(v.failed_setting, Some(Named { key: "wall_loops".into(), search: "wall loops".into() }));
    run.stage = Stage::Failed { sentence: "The slicer crashed.".into() };
    assert_eq!(view(1, &run).failed_setting, None, "a sentence that names none of his changes names nothing");
}

#[test]
fn five_silent_polls_stop_the_wait_in_words_and_a_vanished_job_says_so() {
    let mut run = Run::new(ask(), "j".into());
    for _ in 0..4 {
        poll_failed(&mut run, false);
    }
    assert!(!run.finished());
    poll_failed(&mut run, false);
    assert_eq!(view(1, &run).failure.as_deref(), Some(LOST));
    let mut gone = Run::new(ask(), "j".into());
    poll_failed(&mut gone, true);
    assert_eq!(view(1, &gone).failure.as_deref(), Some(GONE));
}

#[test]
fn a_second_press_of_the_same_slice_gets_the_run_already_going_and_a_changed_ask_does_not() {
    let path = "/lib/once-only-test.3mf";
    let mut a = ask();
    a.path = path.into();
    assert_eq!(running_for(&a), None);
    let id = hold(Run::new(a.clone(), "j1".into()));
    assert_eq!(running_for(&a), Some(id), "a press while it runs finds this run, not a new one");
    // Review. MUTATION: match on the path alone -> red.
    let mut other_printer = a.clone();
    other_printer.printer_id = "max".into();
    assert_eq!(running_for(&other_printer), None, "another printer is another slice");
    let mut changed = a.clone();
    changed.edits = BTreeMap::from([("wall_loops".to_string(), vec!["4".to_string()])]);
    assert_eq!(running_for(&changed), None, "a changed setting is another slice");
    with_run(id, |r| r.stage = Stage::Failed { sentence: "x".into() });
    assert_eq!(running_for(&a), None, "a finished run does not block slicing again");
    assert!(forget(id));
}

#[test]
fn the_bed_is_the_lowest_the_sliced_file_heats_to_on_the_plate_it_was_sliced_for() {
    let s = json!({"settings": {"curr_bed_type": "Textured PEI Plate", "textured_plate_temp": "60,60", "textured_plate_temp_initial_layer": "65,65", "hot_plate_temp": "35"}});
    assert_eq!(bed_from_settings(&s), (Some(60), Some("Textured PEI".into())));
    let cold = json!({"settings": {"curr_bed_type": "Cool Plate", "cool_plate_temp": "35", "cool_plate_temp_initial_layer": "35"}});
    assert_eq!(bed_from_settings(&cold).0, Some(35));
    let plain = json!({"settings": {"bed_temperature": "60", "first_layer_bed_temperature": "45"}});
    assert_eq!(bed_from_settings(&plain).0, Some(45), "a file that drops to 45 says 45");
    assert_eq!(bed_from_settings(&json!({"settings": {}})).0, None, "not said is not guessed");
}

#[test]
fn a_cold_bed_is_said_plainly_with_where_to_change_it() {
    let w = pw();
    let mut run = Run::new(ask(), "x".into());
    let r = make::read_job(&w["job_sliced"]).unwrap().result.unwrap();
    run.bed_c = Some(35);
    let p = preview(&run, "030ecf47fa58", &r);
    assert_eq!(p.checks[0].tone, "bad");
    assert_eq!(p.checks[0].text, "Bed is only 35°. It will not start under 50°.");
}

#[test]
fn adding_to_the_queue_names_this_printer_and_starts_nothing() {
    assert_eq!(queue_body("030ecf47fa58", "u1"), json!({"adapt_job": "030ecf47fa58", "printer": "u1"}));
    let q = queued(&pw()["queue_add_sliced"]["body"], "Snapmaker U1").unwrap();
    assert_eq!(q.entry_id, "01M5CD642XWG63Z3VZDJS7ENHQ");
    assert_eq!(q.note, "Added to the U1's queue.");
}

#[test]
fn prepare_again_finds_the_library_model_by_id_then_by_name_and_never_guesses_between_two() {
    let lib = vec![
        ("m1".to_string(), "Corkscrew tree.3mf".to_string(), Some("/lib/Corkscrew tree.3mf".to_string())),
        ("m2".to_string(), "Poop tray.stl".to_string(), Some("/lib/Poop tray.stl".to_string())),
        ("m3".to_string(), "Poop tray.3mf".to_string(), Some("/lib/Poop tray.3mf".to_string())),
    ];
    assert_eq!(source_for(&json!({"library_id": "m2", "name": "x"}), &lib), Some(("/lib/Poop tray.stl".into(), "Poop tray.stl".into())));
    assert_eq!(source_for(&json!({"name": "Corkscrew tree-u1.gcode"}), &lib), Some(("/lib/Corkscrew tree.3mf".into(), "Corkscrew tree.3mf".into())));
    assert_eq!(source_for(&json!({"name": "Poop tray-h3c.gcode"}), &lib), None, "two models with that name: not guessed");
    assert_eq!(source_for(&json!({"name": "Nothing like it.gcode"}), &lib), None);
}

// The model page's preset search: the profiles he chose ride on the prepare as `process` / `filament`, and only when he
// chose them. MUTATION: drop either from apply_body -> red.
#[test]
fn the_profiles_he_chose_go_with_the_prepare_and_nothing_is_sent_when_he_chose_none() {
    let mut a = ask();
    a.process = Some("0.16 mm Optimal @Snapmaker U1".into());
    a.filament = Some("Snapmaker PETG".into());
    let b = apply_body(&a);
    assert_eq!(b["process"], json!("0.16 mm Optimal @Snapmaker U1"));
    assert_eq!(b["filament"], json!("Snapmaker PETG"));
    assert_eq!(b["slice"], json!(false), "choosing a profile never slices");
    let none = apply_body(&ask());
    assert!(none.get("process").is_none() && none.get("filament").is_none());
}

// Grams per colour (hub `numbers.grams_per_filament`, Orca's own), labelled by the colour on each slot; the bed from
// `numbers.bed_c` with no second read. MUTATION: drop grams_by_colour from preview -> red.
#[test]
fn preview_shows_grams_per_colour_and_the_bed_the_hub_measured() {
    let w = pw();
    let mut sliced = w["job_sliced"].clone();
    sliced["result"]["numbers"]["grams_per_filament"] = json!([96.1, 0.0, 22.4, 0.0]);
    sliced["result"]["numbers"]["bed_c"] = json!(60.0);
    let mut run = Run::new(ask(), "x".into());
    let r = make::read_job(&sliced).unwrap().result.unwrap();
    assert_eq!(read_bed_next(&r), Next::Nothing, "the hub said the bed: no second read");
    run.stage = Stage::Done { sliced_job: "030ecf47fa58".into(), result: r.clone() };
    let p = preview(&run, "030ecf47fa58", &r);
    let figs: Vec<(String, String)> = p.figures.iter().map(|f| (f.value.clone(), f.label.clone())).collect();
    assert_eq!(figs, vec![("1 h 2 m".into(), "print time".into()), ("96 g".into(), "red".into()), ("22 g".into(), "blue".into()), ("60°".into(), "bed".into())]);
    assert_eq!(p.checks[0].text, "Bed is 60°, above the 50° minimum");
    // One filament: the total, as before.
    let one = make::read_job(&w["job_sliced"]).unwrap().result.unwrap();
    assert!(grams_by_colour(&one).is_empty());
}

// CANCEL STOPS THE REAL SLICER (as the phone's does): the adapt job names its slicer job on its steps, the run keeps it,
// and Cancel targets it. MUTATION: stop reading `slicer_job` from the steps -> nothing to cancel -> red.
#[test]
fn the_run_keeps_the_slicer_job_the_hub_names_so_cancel_can_stop_it() {
    let mut run = Run::new(ask(), "s1".into());
    run.stage = Stage::Slicing { job: "s1".into() };
    assert_eq!(cancel_target(&run), None, "nothing named yet: the run is simply dropped");
    let job = make::read_job(&json!({"job_id": "s1", "state": "running", "progress": {"stage": "slice"},
        "steps": [{"step": "start", "detail": "x"}, {"step": "slicer_job", "detail": "orca-77"}]})).unwrap();
    assert_eq!(polled(&mut run, &job), Next::Wait);
    assert_eq!(cancel_target(&run).as_deref(), Some("orca-77"));
    assert_eq!(cancelled_words(Some(200)), CANCELLED);
    assert_eq!(cancelled_words(Some(409)), CANCEL_TOO_LATE);
    assert_eq!(cancelled_words(None), CANCELLED);
}

// ------------------------------------------------------------------------------------------- a failed slice names a setting

#[test]
fn a_failure_names_his_changed_setting_by_key_words_or_the_thing_it_is_of() {
    let edits = |keys: &[&str]| keys.iter().map(|k| (k.to_string(), vec!["1".to_string()])).collect::<BTreeMap<_, _>>();
    let n = named_setting("Wall loops must be at least 1.", &edits(&["wall_loops", "layer_height"])).unwrap();
    assert_eq!((n.key.as_str(), n.search.as_str()), ("wall_loops", "wall loops"));
    // Orca's own sentence for a prime tower he made too wide (seen on the workshop's A1).
    let orca = "OrcaSlicer refused a setting value as invalid. Orca said: got error when validate: Prime tower is partially outside the printable area, and it cannot be printed.";
    let n = named_setting(orca, &edits(&["prime_tower_width", "wall_loops"])).unwrap();
    assert_eq!((n.key.as_str(), n.search.as_str()), ("prime_tower_width", "prime tower width"));
    // An exact name wins over the thing a setting is of; a sentence naming none of his settings names nothing.
    let n = named_setting("prime tower width is too big for the prime tower", &edits(&["prime_tower_brim_width", "prime_tower_width"])).unwrap();
    assert_eq!(n.key, "prime_tower_width");
    assert!(named_setting(orca, &edits(&["wall_loops", "layer_height"])).is_none(), "two-word keys are never cut to one word");
}

// ------------------------------------------------------------------------------------------- changes that did not make it

#[test]
fn a_change_the_hub_refused_or_held_is_said_on_the_preview_never_dropped_quietly() {
    // The hub's own shape (ask/slice.py `SliceAnswer.info`): one refused edit with its reason, one held behind a gate.
    let r = make::read_result(&json!({
        "ok": true, "status": "ready", "printer_id": "a1", "printer_name": "Bambu A1",
        "ai": {"asked": {
            "changes": [], "edits": [],
            "refused_edits": [{"key": "nozzle_temperature", "label": "Nozzle temperature", "proposed": "400",
                               "reason": "Nozzle temperature 400 is outside what this printer can do (190 to 300)."}],
            "needs_confirmation": [{"key": "machine_start_gcode", "label": "Start G-code",
                                    "gate": {"kind": "printer_commands", "reason": "This sends commands to the printer, so it is checked with you first."}}]
        }}
    }));
    let c = not_applied(&r);
    assert_eq!(c.len(), 2);
    assert_eq!((c[0].tone, c[0].text.as_str()), ("bad", "Nozzle temperature was not changed in this slice."));
    assert_eq!(c[0].sub.as_deref(), Some("Nozzle temperature 400 is outside what this printer can do (190 to 300)."));
    assert_eq!(c[1].text, "Start G-code was not changed in this slice: it needs your yes first.");
    assert!(not_applied(&make::read_result(&json!({"ok": true, "status": "ready"}))).is_empty(), "nothing asked, nothing said");
}
