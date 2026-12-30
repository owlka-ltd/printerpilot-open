//! `queue_add.rs` against the hub's REAL answers (`tests/fixtures/mac_browser_wire.json`). Each MUTANT line names a break that
//! turns the test beside it red.

use super::*;
use serde_json::json;

fn wire() -> Value {
    serde_json::from_str(include_str!("../../tests/fixtures/mac_browser_wire.json")).unwrap()
}

fn body(key: &str) -> Value {
    wire()[key]["body"].clone()
}

fn fleet() -> Vec<Fleet> {
    let f = |id: &str, name: &str, brand: &str, model: &str| Fleet { id: id.into(), name: name.into(), brand: brand.into(), model: model.into() };
    vec![f("sv08-max", "SV08 Max", "Sovol", "SV08 Max"), f("u1", "Snapmaker U1", "Snapmaker", "U1")]
}

fn pairs(f: &[Fleet]) -> Vec<(String, String)> {
    f.iter().map(|p| (p.id.clone(), p.name.clone())).collect()
}

// ------------------------------------------------------------------------------------- Ready to print

#[test]
fn the_hubs_real_ready_list_becomes_rows_with_a_picture_address_and_a_detail_line() {
    let v = candidates_view(&body("candidates")).unwrap();
    assert_eq!(v.heading, "Ready to print");
    assert_eq!(v.empty, None);
    assert_eq!(v.rows.len(), 1);
    let r = &v.rows[0];
    assert_eq!((r.adapt_job.as_str(), r.name.as_str(), r.printer_id.as_str()), ("j1", "owl nightlight", "sv08-max"));
    assert_eq!(r.detail, "Prepared for SV08 Max, 2.7 MB");
    assert_eq!(r.picture, "/v1/queue/candidates/j1/picture", "the route the desktop's picture command is allowed to ask for");
    assert!(crate::hub::picture_address_ok(&r.picture));
}

/// MUTANT: show nothing when the list is empty (no sentence), or keep a row with no id (it could not be added).
#[test]
fn nothing_ready_says_so_and_a_row_without_an_id_is_dropped() {
    let v = candidates_view(&body("candidates_after")).unwrap();
    assert!(v.rows.is_empty());
    assert_eq!(v.empty.as_deref(), Some("Files you have already prepared for a printer will be listed here, ready to add."));
    let v = candidates_view(&json!([{"name": "no id"}, {"adapt_job": "j2", "name": "ok", "printer_id": "u1", "printer_name": "U1", "size_bytes": 5_000_000}])).unwrap();
    assert_eq!(v.rows.len(), 1);
    assert_eq!(v.rows[0].adapt_job, "j2");
    assert!(candidates_view(&json!({"not": "a list"})).is_err());
}

#[test]
fn the_chooser_row_names_the_hubs_computer_and_never_this_one() {
    let v = candidates_view(&json!([])).unwrap();
    assert_eq!(v.choose_title, "Choose a file");
    assert!(v.choose_detail.starts_with("From your Mac"));
    assert!(!v.choose_detail.contains("phone"), "the desktop has no phone route: {}", v.choose_detail);
}

// ------------------------------------------------------------------------------------- adding a prepared file

/// The queues a SV08 file can go in are the ones that feed a SV08 (or all printers); the Snapmaker's own queue is not offered,
/// because the hub would refuse it. MUTANT: offer every queue.
#[test]
fn only_queues_that_can_print_the_file_are_offered_and_the_first_is_chosen() {
    let o = add_options("sv08-max", "SV08 Max", &body("queue_with_queues"), &fleet());
    assert_eq!(o.mode, "queue");
    assert_eq!(o.heading, "Which queue?");
    assert_eq!(o.options.iter().map(|x| x.label.as_str()).collect::<Vec<_>>(), ["sv08-max", "All printers"]);
    assert_eq!(o.selected.as_deref(), Some(o.options[0].id.as_str()));
    assert_eq!(o.none, None);
    assert_eq!(o.options[0].detail.as_deref(), Some("Feeds SV08 Max"), "the printers it feeds, in words");
    assert_eq!(o.options[1].detail, None, "\"All printers\" feeding all printers repeats its own name, so the Queue screen's rule says it once");
    assert_eq!(o.confirm, "Add to the queue");
    assert_eq!(o.footer, "Adding it does not start anything. When a printer is free, the app asks first.");
}

#[test]
fn a_file_for_a_printer_no_queue_feeds_says_what_to_do_instead_of_an_empty_list() {
    let snap = json!({"queues": [{"id": "q-u1", "name": "U1 only", "printers": ["u1"], "all_printers": false, "entry_ids": []}]});
    let o = add_options("sv08-max", "SV08 Max", &snap, &fleet());
    assert!(o.options.is_empty());
    assert_eq!(o.selected, None);
    assert_eq!(o.none.as_deref(), Some("None of your queues feeds a printer this file was prepared for. Add a queue for SV08 Max in Manage queues."));
}

/// A queue feeding another printer of the SAME make and model can take the file. MUTANT: only match the exact printer id.
#[test]
fn a_queue_for_a_twin_printer_can_take_the_file() {
    let mut f = fleet();
    f.push(Fleet { id: "sv08-b".into(), name: "SV08 Max (garage)".into(), brand: "Sovol".into(), model: "SV08 Max".into() });
    let snap = json!({"queues": [{"id": "q-b", "name": "Garage", "printers": ["sv08-b"], "all_printers": false}, {"id": "q-u1", "name": "U1", "printers": ["u1"], "all_printers": false}]});
    let o = add_options("sv08-max", "SV08 Max", &snap, &f);
    assert_eq!(o.options.iter().map(|x| x.id.as_str()).collect::<Vec<_>>(), ["q-b"]);
}

/// A hub with no named queues asks the older question: any printer of that make and model, or one of them.
#[test]
fn an_older_hub_asks_which_printer_it_may_use() {
    let mut f = fleet();
    f.push(Fleet { id: "sv08-b".into(), name: "SV08 Max (garage)".into(), brand: "Sovol".into(), model: "SV08 Max".into() });
    let o = add_options("sv08-max", "SV08 Max", &json!({"entries": [], "ready": []}), &f);
    assert_eq!((o.mode.as_str(), o.heading.as_str()), ("printer", "Where can it print?"));
    let labels: Vec<&str> = o.options.iter().map(|x| x.label.as_str()).collect();
    assert_eq!(labels, ["Any Sovol SV08 Max", "SV08 Max", "SV08 Max (garage)"], "the Snapmaker is another make and model");
    assert_eq!(o.options[0].detail.as_deref(), Some("Whichever one is free first."));
    assert_eq!(o.options[1].detail.as_deref(), Some("Only this printer."));
    assert_eq!(o.selected.as_deref(), Some("any"));
    // An empty queues list is the same older question, not "no queues feed it".
    assert_eq!(add_options("sv08-max", "SV08 Max", &json!({"queues": []}), &f).mode, "printer");
    // A printer the app does not know falls back to the plain wording.
    assert_eq!(add_options("ghost", "Ghost", &json!({}), &f).options[0].label, "Any printer that can print it");
}

/// MUTANT: send `printer` for "any" (the file can then only go to one machine), or omit `queue` (it goes to All printers).
#[test]
fn the_add_names_the_queue_or_the_printer_the_customer_chose_and_nothing_else() {
    assert_eq!(candidate_body("j1", "queue", "q-sv08").unwrap(), json!({"adapt_job": "j1", "queue": "q-sv08"}));
    assert_eq!(candidate_body("j1", "printer", "any").unwrap(), json!({"adapt_job": "j1"}));
    assert_eq!(candidate_body("j1", "printer", "sv08-b").unwrap(), json!({"adapt_job": "j1", "printer": "sv08-b"}));
    assert!(candidate_body("j1", "queue", "").is_err(), "no queue chosen sends nothing");
    assert!(candidate_body("j1", "elsewhere", "x").is_err());
    assert!(candidate_body("  ", "queue", "q").is_err());
    // The body of a start is not something this module can build.
    for b in [candidate_body("j1", "queue", "q").unwrap(), candidate_body("j1", "printer", "u1").unwrap()] {
        assert!(b.get("send_anyway").is_none() && b.get("start").is_none());
    }
}

// ------------------------------------------------------------------------------------- G-code: opening

/// The file names exactly one of the customer's printers: nobody is asked. MUTANT: always ask.
#[test]
fn a_file_that_names_one_of_your_printers_is_added_without_asking() {
    let f = fleet();
    let o = opened("/h/sv08.gcode", "sv08.gcode", Some(&body("gcode_names_one")), &pairs(&f));
    assert_eq!(o, Opened::Auto { printer_id: "sv08-max".into(), printer_name: "SV08 Max".into() });
    assert_eq!(added_by_the_file_text("SV08 Max"), "This file says it was made for SV08 Max, so it went into the queue for SV08 Max.");
}

/// Two printers of the one model both match: that is a real question. MUTANT: take the first match.
#[test]
fn two_printers_of_the_one_model_are_asked_not_guessed() {
    let mut f = pairs(&fleet());
    f.insert(1, ("sv08-b".into(), "SV08 Max (garage)".into()));
    let Opened::Choose(c) = opened("/h/sv08.gcode", "sv08.gcode", Some(&body("gcode_names_two")), &f) else { panic!("two matches must ask") };
    let ids: Vec<&str> = c.rows.iter().map(|r| r.printer_id.as_str()).collect();
    assert_eq!(ids, ["sv08-max", "sv08-b", "u1"], "the hub's order, best fit first");
    assert_eq!(c.rows.iter().filter(|r| r.made_for_this.is_some()).count(), 2);
    assert_eq!(c.rows[0].made_for_this.as_deref(), Some("The file was made for this printer."));
    let u1 = &c.rows[2];
    assert!(u1.warning.as_deref().unwrap().contains("Snapmaker") || u1.warning.as_deref().unwrap().contains("prepared for"), "{:?}", u1.warning);
    assert_eq!(c.headline, "This was prepared for a Sovol SV08 MAX.");
}

/// "The file does not say" is not a problem and not a reassurance: no flag on any row. MUTANT: treat unknown as a mismatch.
#[test]
fn a_file_that_does_not_say_asks_with_no_flag_on_any_printer() {
    let Opened::Choose(c) = opened("/h/plain.gcode", "plain.gcode", Some(&body("gcode_names_none")), &pairs(&fleet())) else { panic!() };
    assert_eq!(c.title, "Which printer?");
    assert_eq!(c.headline, "This file does not say which printer it was sliced for.");
    assert!(c.rows.iter().all(|r| r.warning.is_none() && r.made_for_this.is_none()));
    assert_eq!(c.rows.len(), 2);
    assert_eq!(c.rows[0].checking.text, "Checking this file against SV08 Max.");
    assert_eq!(c.rows[0].checking.skip, "Add without checking");
}

/// A hub too old for the route, or one that could not read the file: the old question for EVERY printer, never fewer.
/// MUTANT: show an empty list when the info failed.
#[test]
fn when_the_hub_cannot_describe_the_file_every_printer_is_still_offered() {
    let Opened::Choose(c) = opened("/h/a.gcode", "a.gcode", None, &pairs(&fleet())) else { panic!() };
    assert_eq!(c.headline, "This file is already sliced. Which printer was it made for?");
    assert_eq!(c.rows.len(), 2);
    assert!(c.rows.iter().all(|r| r.warning.is_none()));
    let Opened::Choose(none) = opened("/h/a.gcode", "a.gcode", None, &[]) else { panic!() };
    assert_eq!(none.empty.as_deref(), Some("Add a printer first."));
}

#[test]
fn a_printer_the_hub_did_not_mention_is_added_as_unknown_and_a_match_outside_the_fleet_is_not_auto() {
    let info = json!({"sliced_for_sentence": "", "printers": [{"printer_id": "u1", "printer_name": "Snapmaker U1", "fit": "match", "sentence": "ok"}]});
    // Only the SV08 is paired now: the U1 the file names is not one of the customer's printers, so nobody is auto-added.
    let Opened::Choose(c) = opened("/h/a.gcode", "a.gcode", Some(&info), &[("sv08-max".into(), "SV08 Max".into())]) else { panic!() };
    assert_eq!(c.rows.len(), 1);
    assert_eq!(c.rows[0].printer_id, "sv08-max");
    assert_eq!(c.headline, "Which printer was this made for?", "an empty sentence from the hub falls back to the plain question");
}

// ------------------------------------------------------------------------------------- G-code: the check

/// A clean report adds straight away; a warning is shown first, with the hub's own sentence and fix. MUTANT: treat any report
/// as clean, or drop `look`.
#[test]
fn the_hubs_real_check_shows_a_warning_and_lets_a_clean_file_through() {
    let m = check_outcome(Some(&body("check_mismatch")), None, "u1", "Snapmaker U1");
    let CheckOutcome::Review { review } = m else { panic!("a worth-a-look must be shown") };
    assert_eq!(review.headline, "This should print. 1 thing is worth a look first. 7 checks could not run.");
    assert_eq!(review.findings.len(), 1);
    assert!(review.findings[0].sentence.starts_with("This file says it was prepared for Sovol SV08 MAX"));
    assert!(review.findings[0].fix.as_deref().unwrap().starts_with("If that is deliberate"));
    assert!(!review.would_be_stopped, "a look is not a stop");
    assert_eq!(review.note, "Adding it only puts it in your queue. Nothing is sent to Snapmaker U1 until you press Start.");
    assert_eq!((review.add_anyway.as_str(), review.choose_another.as_str()), ("Add it anyway", "Choose another printer"));
    assert_eq!(check_outcome(Some(&body("check_match")), None, "sv08-max", "SV08 Max"), CheckOutcome::Clean, "skipped checks alone are not a reason to stop the customer");
}

/// MUTANT: read `would_be_stopped` from `look` instead of `blocked`.
#[test]
fn a_stop_is_marked_as_one_the_hub_will_refuse_at_start() {
    let report = json!({"blocked": true, "headline": "This will not print on this printer.",
        "stop": [{"check": "travel", "severity": "stop", "sentence": "It is too big for the bed.", "fix": "Slice it for this printer."}],
        "look": [{"check": "x", "severity": "look", "sentence": "Colours differ.", "fix": ""}], "skipped": []});
    let CheckOutcome::Review { review } = check_outcome(Some(&report), None, "u1", "U1") else { panic!() };
    assert!(review.would_be_stopped);
    assert_eq!(review.findings.iter().map(|f| f.sentence.as_str()).collect::<Vec<_>>(), ["It is too big for the bed.", "Colours differ."], "stops first, then looks");
    assert_eq!(review.findings[1].fix, None, "an empty fix is no fix, not an empty line");
    // A blocked report with no findings listed is still shown: the hub said stop.
    let odd = json!({"blocked": true, "headline": "Stop.", "stop": [], "look": [], "skipped": []});
    assert!(matches!(check_outcome(Some(&odd), None, "u1", "U1"), CheckOutcome::Review { .. }));
}

/// The check could not run: the instant answer from opening the file is still true. MUTANT: call it clean.
#[test]
fn when_the_check_cannot_run_a_wrong_printer_is_still_said() {
    let info = body("gcode_names_one");
    let fit = fits_of(&info).into_iter().find(|f| f.printer_id == "u1").unwrap();
    assert!(fit.is_mismatch());
    let CheckOutcome::Review { review } = check_outcome(None, Some(&fit), "u1", "Snapmaker U1") else { panic!("a mismatch must be said") };
    assert_eq!(review.headline, fit.sentence);
    assert_eq!(review.findings[0].sentence, fit.consequence);
    assert!(!review.would_be_stopped);
    let ok = fits_of(&info).into_iter().find(|f| f.printer_id == "sv08-max").unwrap();
    assert_eq!(check_outcome(None, Some(&ok), "sv08-max", "SV08 Max"), CheckOutcome::Clean);
    assert_eq!(check_outcome(None, None, "u1", "U1"), CheckOutcome::Clean);
}

// ------------------------------------------------------------------------------------- the add, and what it can send

/// The G-code add is the phone's body: the path, who it was prepared for and the name, and NEVER a `printer` (which would turn
/// off the hub's make-and-model check). MUTANT: add `printer`.
#[test]
fn a_gcode_add_is_the_phones_body_with_no_printer_key() {
    let b = crate::hub::queue_add_named_body("/h/sv08.gcode", "sv08-max", "sv08.gcode");
    assert_eq!(b, json!({"path": "/h/sv08.gcode", "prepared_for": "sv08-max", "name": "sv08.gcode"}));
    assert!(b.get("printer").is_none());
    assert_eq!(added_gcode_text("sv08.gcode", "SV08 Max"), "Added sv08.gcode to the queue for SV08 Max.");
}

#[test]
fn the_hubs_real_add_answers_have_what_the_text_reads() {
    let w = wire();
    assert_eq!(w["queue_add_gcode"]["status"], 201);
    assert_eq!(w["queue_add_gcode"]["body"]["name"], "sv08.gcode");
    assert_eq!(w["queue_add_candidate"]["body"]["name"], "Owl Nightlight");
    assert!(w["queue_add_candidate"]["body"]["queue_id"].is_string(), "the queue name is looked up by this id");
    // Nothing in a real add answer starts anything.
    assert!(w["queue_add_gcode"]["body"]["transfer"].is_null());
    assert_eq!(w["driver_sent"], json!({"sv08-max": [], "u1": []}), "the hub sent no printer anything while the fixture was made");
}

#[test]
fn the_words_never_call_this_computer_this_mac_and_this_file_has_no_disk_access() {
    let src = include_str!("../queue_add.rs").split("#[cfg(test)]").next().unwrap().lines().filter(|l| !l.trim_start().starts_with("//")).collect::<Vec<_>>().join("\n");
    assert!(!src.contains("this Mac"));
    for banned in ["std::fs", "read_dir", "File::open"] {
        assert!(!src.contains(banned), "queue_add.rs must not touch this computer's disk: found {banned}");
    }
}
