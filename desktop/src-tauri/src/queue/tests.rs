//! What a person would SEE on the Queue tab, asserted on the hub's own wire (made by the hub's own
//! `QueueStore` / `QueueService` / `ready_prompts` / `preflight.Report` in `make-queue-fixture.py`).

use super::*;
use serde_json::json;

const WIRE: &str = include_str!("../../tests/fixtures/queue_wire.json");

fn wire() -> Value {
    serde_json::from_str(WIRE).unwrap()
}

fn printers() -> Vec<(String, String)> {
    vec![("sv08".into(), "SV08 Max".into()), ("u1".into(), "Snapmaker U1".into())]
}

fn listing() -> QueueView {
    build(&wire()["listing"], Ok(printers())).expect("the hub's own listing")
}

#[test]
fn an_empty_queue_says_what_it_is_for_and_a_full_one_says_nothing_of_the_kind() {
    let v = build(&json!({"entries": [], "ready": []}), Ok(printers())).unwrap();
    let e = v.empty.expect("an empty queue explains itself");
    assert_eq!(e.title, "Nothing lined up yet");
    assert!(e.message.contains("only you can see whether the bed is clear"), "{}", e.message);
    // The screen HAS an "Add a file" button now (QueueAdd.tsx), so the phone's sentence pointing at adding a file is true here.
    assert!(e.message.contains("Add a file you have prepared"), "{}", e.message);
    assert!(!e.message.contains("on your phone"), "files are added on this screen too: {}", e.message);
    assert!(v.entries.is_empty() && v.ready.is_empty());
    assert!(listing().empty.is_none(), "a queue with jobs in it shows no empty-state message");
}

#[test]
fn jobs_are_numbered_in_the_hubs_order_and_say_where_they_print_and_how_big_they_are() {
    let v = listing();
    let got: Vec<(usize, &str, &str, &str)> =
        v.entries.iter().map(|e| (e.position, e.name.as_str(), e.target.as_str(), e.size_text.as_str())).collect();
    assert_eq!(
        got,
        vec![
            (1, "Owl Nightlight", "Prints on any Sovol SV08 Max", "3.4 MB"),
            (2, "Dragon Wing", "Prints on SV08 Max", "4.1 MB"),
            (3, "Phone Stand", "Prints on Snapmaker U1", "90 KB"),
            (4, "Calibration Cube", "Prints on any printer that can take it", "1.2 KB"),
            (5, "Cable Clip", "Prints on any Snapmaker U1", "640 KB"),
        ]
    );
}

#[test]
fn the_order_follows_whatever_the_hub_sent_and_is_not_sorted_by_the_app() {
    let w = wire();
    let v = build(&w["reordered"], Ok(printers())).unwrap();
    let names: Vec<&str> = v.entries.iter().map(|e| e.name.as_str()).collect();
    assert_eq!(names, ["Dragon Wing", "Owl Nightlight", "Phone Stand", "Calibration Cube", "Cable Clip"]);
    assert_eq!(v.entries[0].position, 1);
}

#[test]
fn unreadable_printer_names_leave_the_queue_standing_and_quote_the_hub() {
    let v = build(&wire()["listing"], Err("The hub is busy.".to_string())).expect("the queue still draws");
    assert_eq!(v.entries.len(), 5);
    let note = v.printers_note.expect("the gap has a sentence");
    assert!(note.contains("The hub said: The hub is busy."), "{note}");
    // A job that names its printer falls back to the name the file was prepared for: recorded by the hub.
    assert_eq!(v.entries[1].target, "Prints on SV08 Max");
    assert_eq!(v.entries[2].target, "Prints on Snapmaker U1");
    assert!(listing().printers_note.is_none(), "nothing is said when the names were read");
}

#[test]
fn a_target_with_no_name_anywhere_does_not_invent_one() {
    let snap = json!({"entries": [{"id": "a", "name": "X", "size_bytes": 5, "target_printer": "gone", "prepared_for": null}], "ready": []});
    let v = build(&snap, Ok(printers())).unwrap();
    assert_eq!(v.entries[0].target, "Prints on the printer you picked");
}

#[test]
fn a_job_that_did_not_start_shows_the_hubs_reason_and_fix_joined_and_nothing_else() {
    let v = listing();
    assert_eq!(
        v.entries[1].problem.as_deref(),
        Some("Dragon_Wing_SV08Max.gcode is 412 MB, but SV08 Max has only 380 MB free. Delete something from the printer's storage, then try again.")
    );
    // A refused send speaks in the transfer's words, which the hub copied from the pre-flight headline.
    assert_eq!(
        v.entries[4].problem.as_deref(),
        Some("A move in the start-up G-code lands outside the printer's travel limits. Re-slice the model for this printer.")
    );
    assert!(v.entries[0].problem.is_none() && v.entries[3].problem.is_none(), "no problem recorded, none drawn");
}

#[test]
fn a_job_being_sent_shows_how_far_and_cannot_be_removed() {
    let v = listing();
    let stand = &v.entries[2];
    let t = stand.transfer.as_ref().expect("a send in flight");
    assert_eq!(t.text, "Sending to Snapmaker U1, 50%.");
    assert_eq!(t.progress, Some(0.5));
    assert!(!stand.can_remove, "the hub refuses to remove a job while it is being sent");
    assert!(stand.problem.is_none());
    for other in v.entries.iter().filter(|e| e.id != stand.id) {
        assert!(other.can_remove, "{} is not being sent", other.name);
        assert!(other.transfer.is_none(), "{} has no live send, so none is drawn", other.name);
    }
}

#[test]
fn the_ready_card_quotes_the_hub_and_says_what_a_send_that_went_ahead_found() {
    let v = listing();
    assert_eq!(v.ready.len(), 1);
    let r = &v.ready[0];
    assert_eq!(r.message, "SV08 Max is free. Start Owl Nightlight?");
    assert_eq!(r.transfer.as_ref().unwrap().text, "Started on SV08 Max.");
    assert!(r.transfer.as_ref().unwrap().progress.is_none(), "a finished send has no bar");
    let notes: Vec<(&str, Tone)> = r.notes.iter().map(|n| (n.text.as_str(), n.tone)).collect();
    assert_eq!(
        notes,
        vec![
            ("The file was made for a 0.6 mm nozzle; a 0.4 mm one is fitted.", Tone::Warning),
            ("Nobody looked at the bed.", Tone::Neutral),
        ]
    );
    assert!(r.problem.is_none() && r.caption.is_none(), "the send is the news; no caption beside it");
}

#[test]
fn a_ready_card_with_nothing_recorded_carries_the_bed_caption_and_one_with_a_problem_carries_the_problem() {
    let mut w = wire()["listing"].clone();
    w["entries"][0]["transfer"] = Value::Null;
    let v = build(&w, Ok(printers())).unwrap();
    let r = &v.ready[0];
    assert_eq!(r.caption.as_deref(), Some("Check the bed is clear first."));
    assert!(r.transfer.is_none() && r.notes.is_empty() && r.problem.is_none());

    w["entries"][0]["problem"] = json!({"reason": "The hub's copy of Owl Nightlight is missing.", "fix": "Remove it from the queue and add it again.", "at": "x"});
    let r = build(&w, Ok(printers())).unwrap().ready.remove(0);
    assert_eq!(r.problem.as_deref(), Some("The hub's copy of Owl Nightlight is missing. Remove it from the queue and add it again."));
    assert!(r.caption.is_none(), "the problem replaces the caption");
}

#[test]
fn only_the_ends_lose_an_arrow() {
    let v = listing();
    let arrows: Vec<(bool, bool)> = v.entries.iter().map(|e| (e.can_move_up, e.can_move_down)).collect();
    assert_eq!(arrows, [(false, true), (true, true), (true, true), (true, true), (true, false)]);
    let one = build(&json!({"entries": [{"id": "a", "name": "Only"}], "ready": []}), Ok(vec![])).unwrap();
    assert_eq!((one.entries[0].can_move_up, one.entries[0].can_move_down), (false, false));
}

#[test]
fn a_send_state_the_app_does_not_know_is_finished_and_never_waits_for_ever() {
    let snap = json!({"entries": [{"id": "a", "name": "X", "transfer": {"state": "teleporting", "printer_name": "P"}}], "ready": []});
    let e = &build(&snap, Ok(vec![])).unwrap().entries[0];
    assert!(e.transfer.is_none(), "no sentence is invented for a state the hub did not define");
    assert!(e.can_remove);
}

#[test]
fn a_moved_job_swaps_one_place_and_an_edge_or_a_stranger_sends_nothing() {
    let o: Vec<String> = ["a", "b", "c"].iter().map(|s| s.to_string()).collect();
    assert_eq!(moved(&o, "b", true).unwrap(), ["b", "a", "c"]);
    assert_eq!(moved(&o, "b", false).unwrap(), ["a", "c", "b"]);
    assert!(moved(&o, "a", true).is_none(), "already first");
    assert!(moved(&o, "c", false).is_none(), "already last");
    assert!(moved(&o, "zzz", true).is_none(), "not in the queue");
    assert_eq!(order_of(&wire()["listing"]).len(), 5);
    assert_eq!(order_of(&wire()["reordered"])[0], wire()["ids"]["dragon"]);
}

#[test]
fn sizes_read_like_the_phones() {
    for (bytes, want) in [(1_200, "1.2 KB"), (90_000, "90 KB"), (999_000, "999 KB"), (3_400_000, "3.4 MB"), (412_000_000, "412 MB"), (2_500_000_000, "2.5 GB"), (3_000_000, "3 MB")] {
        assert_eq!(size_text(bytes), want, "{bytes}");
    }
}

#[test]
fn an_answer_that_is_not_a_queue_is_an_error_with_a_sentence_and_not_an_empty_queue() {
    let e = build(&json!({"entries": "nope"}), Ok(vec![])).expect_err("a damaged answer");
    assert!(e.starts_with("The hub's answer about the queue could not be read"), "{e}");
}

/// The hub copies a refusal onto the entry as `problem`, so the two usually agree. When they do not,
/// the SEND's words are the fresher ones and the phone shows them (`QueueText.problem`).
#[test]
fn a_failed_send_speaks_before_an_older_problem_on_the_entry() {
    let snap = json!({"entries": [{
        "id": "a", "name": "X",
        "problem": {"reason": "Old trouble.", "fix": "Old fix."},
        "transfer": {"state": "failed", "printer_name": "P", "reason": "New trouble.", "fix": "New fix."}
    }], "ready": []});
    let e = &build(&snap, Ok(vec![])).unwrap().entries[0];
    assert_eq!(e.problem.as_deref(), Some("New trouble. New fix."));
    // And a send that is merely finished, not failed, does not hide what the hub kept.
    let snap = json!({"entries": [{
        "id": "a", "name": "X",
        "problem": {"reason": "Kept trouble.", "fix": ""},
        "transfer": {"state": "started", "printer_name": "P", "reason": "Something else.", "fix": ""}
    }], "ready": []});
    assert_eq!(build(&snap, Ok(vec![])).unwrap().entries[0].problem.as_deref(), Some("Kept trouble."));
}

// ------------------------------------------------------------------------------- the Start button

#[test]
fn the_ready_card_knows_which_printer_the_hub_said_was_free_and_whether_a_send_is_in_flight() {
    let r = &listing().ready[0];
    assert_eq!(r.printer_id, "sv08", "Start sends to the printer the hub named, not to a guess");
    assert!(!r.busy, "a send that already started is finished as far as the button goes");

    // The same ready prompt, but the hub is mid-upload: the button must be shown and unpressable.
    let mut w = wire()["listing"].clone();
    w["entries"][0]["transfer"]["state"] = json!("uploading");
    let r = build(&w, Ok(printers())).unwrap().ready.remove(0);
    assert!(r.busy, "a send in flight disables Start, as on the phone");
}

fn refused_preflight() -> Value {
    wire()["start_refused_preflight"].clone()
}

#[test]
fn a_pre_flight_stop_shows_each_stop_with_its_fix_and_offers_send_anyway() {
    let w = refused_preflight();
    let b = &w["body"];
    let p = start_refusal(w["status"].as_u64().unwrap() as u16, b["reason"].as_str().unwrap(), b["fix"].as_str().unwrap(), Some(&b["preflight"]));
    assert!(p.can_send_anyway);
    assert_eq!(
        p.stops,
        vec![StopRow {
            sentence: "A move in the start-up G-code lands outside the printer's travel limits.".into(),
            fix: Some("Re-slice the model for this printer.".into())
        }]
    );
    assert_eq!(p.text, "A move in the start-up G-code lands outside the printer's travel limits. Re-slice the model for this printer.");
}

#[test]
fn send_anyway_is_offered_for_a_pre_flight_stop_and_for_nothing_else() {
    let w = refused_preflight();
    let report = &w["body"]["preflight"];
    // The status half: a full printer (507) that happened to carry a blocked report must not offer the button.
    let full = start_refusal(507, "No room.", "Delete something.", Some(report));
    assert!(!full.can_send_anyway, "the hub refuses the override on a full printer, so the button would do nothing");
    // The report half: a 412 whose report is not blocked has nothing to overrule.
    let mut open = report.clone();
    open["blocked"] = json!(false);
    let not_blocked = start_refusal(412, "x", "y", Some(&open));
    assert!(!not_blocked.can_send_anyway);
    assert!(not_blocked.stops.is_empty(), "a report that did not block has no stops to show");
    // No report at all.
    let bare = start_refusal(409, "SV08 Max is printing right now.", "Wait.", None);
    assert!(!bare.can_send_anyway && bare.stops.is_empty());
    assert_eq!(bare.text, "SV08 Max is printing right now. Wait.");
}

#[test]
fn a_refusal_that_is_not_a_stop_shows_the_hubs_words_and_no_stop_list() {
    let w = wire()["start_refused_no_room"].clone();
    let b = &w["body"];
    let p = start_refusal(507, b["reason"].as_str().unwrap(), b["fix"].as_str().unwrap(), b.get("preflight"));
    assert_eq!(p.text, "Dragon_Wing_SV08Max.gcode is 412 MB, but SV08 Max has only 380 MB free. Delete something from the printer's storage, then try again.");
    assert!(p.stops.is_empty() && !p.can_send_anyway);
}

// ====================================================================================== named queues
// The fixture is `tests/fixtures/queue_named_wire.json`, written by hand from docs/HUB-API-CONTRACT.md "Named queues"
// (the hub branch `feat/queues-lists-hub` was not merged when this was written, so it could not be generated from the
// hub's own code the way `queue_wire.json` is). Re-generate it from the hub once that merges.

const NAMED: &str = include_str!("../../tests/fixtures/queue_named_wire.json");

fn named() -> Value {
    serde_json::from_str::<Value>(NAMED).unwrap()["view"].clone()
}

fn named_view() -> QueueView {
    build_in(&named(), Ok(printers()), &chrono::Utc).expect("the named view")
}

fn section<'a>(v: &'a QueueView, id: &str) -> &'a QueueSection {
    v.queues.iter().find(|q| q.id == id).unwrap_or_else(|| panic!("no section {id}"))
}

fn row<'a>(v: &'a QueueView, id: &str) -> &'a EntryRow {
    v.entries.iter().find(|e| e.id == id).unwrap_or_else(|| panic!("no row {id}"))
}

// MUTATION: reorder `groups.push` so queues are sorted by name -> fails. Drop the `feeds_text` arms -> fails.
#[test]
fn one_section_per_queue_in_his_order_and_each_says_which_printers_it_feeds() {
    let v = named_view();
    let got: Vec<(&str, &str, &str)> = v.queues.iter().map(|q| (q.id.as_str(), q.name.as_str(), q.feeds_text.as_str())).collect();
    assert_eq!(
        got,
        vec![
            ("q-sv08", "SV08 Max", ""),
            ("q-u1", "Snapmaker U1", ""),
            ("q-all", "All printers", ""),
            ("q-gifts", "Gifts", "Feeds SV08 Max and Snapmaker U1"),
        ]
    );
    assert!(v.old_hub.is_none(), "a hub with queues is not told to update");
    assert_eq!(section(&v, "q-sv08").entry_ids, ["01E1", "01E2"]);
}

// MUTATION: number by the flat index (`i + 1`) instead of the index inside the queue -> fails.
#[test]
fn rows_are_numbered_inside_their_own_queue_and_arrows_stop_at_that_queues_ends() {
    let v = named_view();
    assert_eq!((row(&v, "01E1").position, row(&v, "01E1").can_move_up, row(&v, "01E1").can_move_down), (1, false, true));
    assert_eq!((row(&v, "01E2").position, row(&v, "01E2").can_move_up, row(&v, "01E2").can_move_down), (2, true, false));
    assert_eq!((row(&v, "01E3").position, row(&v, "01E3").can_move_down), (1, true), "first of ITS queue, not third overall");
    assert_eq!((row(&v, "01E5").position, row(&v, "01E5").can_move_up, row(&v, "01E5").can_move_down), (1, false, false));
}

// MUTATION: format done_by in UTC always / drop the note arm / show done text for an empty queue -> fails.
#[test]
fn a_queue_says_when_everything_is_done_or_the_hubs_reason_it_cannot() {
    let v = named_view();
    assert_eq!(section(&v, "q-sv08").done_text.as_deref(), Some("Everything done by Wed 30 Jul, 14:20"));
    assert!(section(&v, "q-u1").done_text.as_deref().unwrap().starts_with("Calibration Cube does not say how long"), "the hub's own note, not a made-up time");
    // hub an earlier change: nothing says "Everything" when only some jobs are timed; it says "Done by" and the hub's note.
    assert_eq!(section(&v, "q-all").done_text.as_deref(), Some("Done by Thu 31 Jul, 09:00. Not counting 2 jobs not prepared or not timed yet."));
    assert_eq!(section(&v, "q-gifts").done_text, None, "an empty queue has nothing to be done by");
    // an older hub with no timed_done_by: just the hub's note
    let mut old = named();
    old["forecast"]["queues"][2].as_object_mut().unwrap().remove("timed_done_by");
    old["forecast"]["queues"][2]["note"] = json!("2 jobs not prepared or not timed yet, so the finish is not known.");
    let v2 = build_in(&old, Ok(printers()), &chrono::Utc).unwrap();
    assert_eq!(section(&v2, "q-all").done_text.as_deref(), Some("2 jobs not prepared or not timed yet, so the finish is not known."));
}

// MUTATION: build the finish words without the present moment, or with the dated form -> fails.
#[test]
fn a_queue_done_today_or_days_away_is_worded_from_the_present_day() {
    let at = |s: &str| s.parse::<chrono::DateTime<chrono::Utc>>().unwrap();
    let done = |now: &str| {
        let v = build_at(&named(), Ok(printers()), at(now), &chrono::Utc).unwrap();
        section(&v, "q-sv08").done_text.clone().unwrap()
    };
    assert_eq!(done("2025-07-30T09:00:00Z"), "Everything done by 14:20");
    assert_eq!(done("2025-07-29T09:00:00Z"), "Everything done by 14:20 +1");
    assert_eq!(done("2025-07-27T09:00:00Z"), "Everything done by Wednesday 30th at 14:20");
}

#[test]
fn the_forecast_assumption_is_said_once_for_the_whole_view_not_per_queue() {
    let v = named_view();
    assert_eq!(v.forecast_basis.as_deref(), Some("If each job is started as soon as the one before it finishes. Nothing in a queue starts on its own."));
    assert!(v.queues.iter().all(|q| q.done_text.as_deref().map_or(true, |t| !t.contains("as soon as"))));
}

// MUTATION: drop the `time_s > 0` filter or the printer suffix; show grams unrounded -> fails.
#[test]
fn a_row_shows_time_and_weight_for_the_printer_that_would_take_it_and_never_invents_either() {
    let v = named_view();
    let p = row(&v, "01E1").plan.as_ref().expect("plan");
    assert_eq!(p.printer_name.as_deref(), Some("SV08 Max"));
    assert_eq!(p.time_text.as_deref(), Some("3h 21m on SV08 Max"));
    assert_eq!(p.grams_text.as_deref(), Some("164 g"));
    assert_eq!(p.time_basis.as_deref(), Some("The slicer's estimate."));
    assert_eq!(p.done_text.as_deref(), Some("Done by Wed 30 Jul, 11:21"));
    let none = row(&v, "01E2").plan.as_ref().unwrap();
    assert_eq!((none.time_text.as_deref(), none.grams_text.as_deref()), (None, None), "no time on the wire, none on screen");
}

// MUTATION: make `fits` always true / skip clean_hex -> fails.
#[test]
fn colours_needed_are_paired_with_what_is_loaded_and_a_poor_match_is_marked() {
    let v = named_view();
    let p = row(&v, "01E1").plan.as_ref().unwrap();
    assert_eq!(p.colours.len(), 2);
    assert_eq!(
        p.colours[0],
        ColourPair { need_hex: Some("#FF0000".into()), need_type: Some("PLA".into()), loaded_hex: Some("#EE1111".into()), loaded_name: Some("Red PLA".into()), fits: true }
    );
    assert!(!p.colours[1].fits, "the hub's own band said look");
    assert_eq!(p.warnings, ["Colour 2 wants green; Blue PLA is loaded.", "Red PLA has about 12 g to spare."], "the hub's warnings, once, in its words");
}

#[test]
fn a_colour_that_is_not_a_hex_triplet_is_dropped_rather_than_put_in_a_style() {
    let mut w = named();
    w["entries"][0]["plan"]["colours"]["rows"][0]["need"]["hex"] = json!("red; background:url(x)");
    w["entries"][0]["plan"]["colours"]["rows"][0]["loaded"]["hex"] = json!("0a0b0c");
    let v = build_in(&w, Ok(printers()), &chrono::Utc).unwrap();
    let c = &row(&v, "01E1").plan.as_ref().unwrap().colours[0];
    assert_eq!(c.need_hex, None);
    assert_eq!(c.loaded_hex.as_deref(), Some("#0A0B0C"), "a bare hex is accepted and normalised");
}

// MUTATION: make `startable` default to true for kind model, or drop `needs` -> fails.
#[test]
fn a_model_or_link_needs_preparing_and_says_what_the_hub_says_it_needs() {
    let v = named_view();
    let m = row(&v, "01E3");
    assert_eq!((m.kind.as_str(), m.startable, m.library_id.as_deref()), ("model", false, Some("lib-vase")));
    assert!(m.needs.as_deref().unwrap().starts_with("Not prepared yet. Prepare it for SV08 Max"), "{:?}", m.needs);
    let l = row(&v, "01E4");
    assert_eq!((l.kind.as_str(), l.startable, l.site.as_deref()), ("link", false, Some("MakerWorld")));
    assert!(l.needs.as_deref().unwrap().starts_with("A link only."));
    assert_eq!(l.url.as_deref(), Some("https://makerworld.com/en/models/55"));
    let f = row(&v, "01E1");
    assert!(f.startable && f.needs.is_none(), "a prepared file has nothing to prepare");
}

// MUTATION: set old_hub to None / return no section for an old hub -> fails.
#[test]
fn an_old_hub_is_told_to_update_and_its_jobs_still_draw_in_one_section_never_as_an_empty_list() {
    let v = listing();
    assert_eq!(v.old_hub.as_deref(), Some(crate::hub::named::UPDATE_THE_HUB));
    assert_eq!(v.queues.len(), 1);
    assert_eq!(v.queues[0].entry_ids.len(), 5, "all five jobs are in the one section");
    assert_eq!(v.entries.len(), 5);
    assert!(v.empty.is_none());
    assert!(v.forecast_basis.is_none() && v.queues[0].done_text.is_none(), "nothing is forecast on a hub that sends no forecast");
    assert!(v.entries.iter().all(|e| e.startable && e.queue_id.is_none() && e.plan.is_none()));
    let empty_old = build_in(&json!({"entries": [], "ready": []}), Ok(printers()), &chrono::Utc).unwrap();
    assert!(empty_old.old_hub.is_some(), "an old hub with nothing queued is still told to update");
}

#[test]
fn a_named_hub_with_no_jobs_still_lists_its_queues_and_says_nothing_is_queued() {
    let mut w = named();
    w["entries"] = json!([]);
    for q in w["queues"].as_array_mut().unwrap() {
        q["entry_ids"] = json!([]);
    }
    let v = build_in(&w, Ok(printers()), &chrono::Utc).unwrap();
    assert_eq!(v.queues.len(), 4);
    assert!(v.empty.is_some());
}

#[test]
fn a_job_in_no_listed_queue_is_shown_in_a_section_of_its_own_and_not_dropped() {
    let mut w = named();
    w["queues"][0]["entry_ids"] = json!(["01E1"]);
    let v = build_in(&w, Ok(printers()), &chrono::Utc).unwrap();
    let other = section(&v, "");
    assert_eq!((other.name.as_str(), other.entry_ids.as_slice()), ("Other jobs", ["01E2".to_string()].as_slice()));
}

// MUTATION: make queue_and_order return the whole list -> the scoped assertion fails.
#[test]
fn reordering_is_scoped_to_the_jobs_own_queue() {
    let (q, order) = queue_and_order(&named(), "01E2");
    assert_eq!((q.as_deref(), order.as_slice()), (Some("q-sv08"), ["01E1".to_string(), "01E2".to_string()].as_slice()));
    let (q, order) = queue_and_order(&wire()["listing"], "01QUEUE00000000000000000002");
    assert_eq!(q, None, "an old hub has no queue to scope to");
    assert_eq!(order.len(), 5);
    assert_eq!(moved(&["a".into(), "b".into(), "c".into()], "c", true), Some(vec!["a".into(), "c".into(), "b".into()]));
}

// MUTATION: insert before instead of at the target's index -> the downward drag fails.
#[test]
fn dropping_a_job_on_another_takes_its_place_and_dropping_it_on_itself_does_nothing() {
    let o: Vec<String> = ["a", "b", "c", "d"].iter().map(|s| s.to_string()).collect();
    assert_eq!(moved_to(&o, "a", "c"), Some(["b", "c", "a", "d"].iter().map(|s| s.to_string()).collect()));
    assert_eq!(moved_to(&o, "d", "b"), Some(["a", "d", "b", "c"].iter().map(|s| s.to_string()).collect()));
    assert_eq!(moved_to(&o, "a", "a"), None);
    assert_eq!(moved_to(&o, "a", "zzz"), None, "a stale target sends nothing");
}

// MUTATION: make `caption_unless_repeat` return the caption unchanged -> fails (the name shows twice again).
#[test]
fn a_caption_that_only_repeats_the_queue_name_is_empty_and_a_real_one_stays() {
    assert_eq!(caption_unless_repeat("SV08 Max", "Feeds SV08 Max".into()), "");
    assert_eq!(caption_unless_repeat("  all PRINTERS ", "Feeds all printers".into()), "");
    assert_eq!(caption_unless_repeat("SV08 Max", "SV08 Max".into()), "");
    assert_eq!(caption_unless_repeat("Gifts", "Feeds SV08 Max and Snapmaker U1".into()), "Feeds SV08 Max and Snapmaker U1");
    assert_eq!(caption_unless_repeat("Gifts", "Not linked to a printer yet".into()), "Not linked to a printer yet");
    let c = choices(&named(), &printers()).unwrap();
    assert_eq!(c[0].feeds_text, "", "the queue choices use the same caption");
}

#[test]
fn the_queues_he_can_add_to_come_from_the_hub_and_an_old_hub_has_none() {
    let c = choices(&named(), &printers()).unwrap();
    assert_eq!(c.iter().map(|q| q.name.as_str()).collect::<Vec<_>>(), ["SV08 Max", "Snapmaker U1", "All printers", "Gifts"]);
    assert_eq!(c[3].feeds_text, "Feeds SV08 Max and Snapmaker U1");
    assert_eq!(choices(&wire()["listing"], &printers()).unwrap_err(), crate::hub::named::UPDATE_THE_HUB);
}

// A file ON a printer can only print there, so the menu filters by what each queue feeds (AddTo.tsx).
#[test]
fn each_queue_choice_says_which_printers_it_feeds() {
    let c = choices(&named(), &printers()).unwrap();
    let all = c.iter().find(|q| q.name == "All printers").unwrap();
    assert!(all.feeds_all && all.feeds.is_empty());
    let gifts = c.iter().find(|q| q.name == "Gifts").unwrap();
    assert!(!gifts.feeds_all);
    assert_eq!(gifts.feeds.len(), 2, "Gifts feeds the SV08 Max and the U1");
}

// MUTATION: read entry_ids instead of next_entry_id; return a row for a printer with no next -> fails.
#[test]
fn next_up_is_the_forecasts_next_job_for_each_printer_and_an_old_hub_has_none() {
    let n = next_up(&named());
    assert_eq!(n, vec![("sv08".to_string(), "Owl Nightlight".to_string()), ("u1".to_string(), "Calibration Cube".to_string())]);
    assert!(next_up(&wire()["listing"]).is_empty());
    let mut w = named();
    w["forecast"]["printers"][0]["next_entry_id"] = Value::Null;
    assert_eq!(next_up(&w).len(), 1, "a printer with nothing next gets no line");
}

#[test]
fn the_ready_card_says_which_queue_offered_the_job() {
    let v = named_view();
    assert_eq!(v.ready.len(), 1);
    assert_eq!(v.ready[0].queue_name.as_deref(), Some("Snapmaker U1"));
    assert_eq!(v.ready[0].entry_id, "01E5");
}

/// `cargo test dump_the_named_screens -- --ignored` writes what the Queue tab and the Lists screen would be handed, made
/// by the REAL `queue::build_in` and `lists::shape` from the named-queue fixture, for `scripts/render/render-named.sh`.
/// Looking, not testing: it asserts only that it wrote something.
#[test]
#[ignore]
fn dump_the_named_screens() {
    let out = std::env::var("PP_RENDER_OUT").expect("set PP_RENDER_OUT");
    let fx: Value = serde_json::from_str(NAMED).unwrap();
    let queue = build_in(&fx["view"], Ok(printers()), &chrono::Utc).unwrap();
    let old = build(&wire()["listing"], Ok(printers())).unwrap();
    let lists = crate::lists::shape(&fx["lists"]).unwrap();
    let dump = json!({ "queue": queue, "old": old, "lists": lists, "next_up": next_up(&fx["view"]).iter().map(|(p, n)| json!({"printerId": p, "name": n})).collect::<Vec<_>>() });
    std::fs::write(&out, serde_json::to_string_pretty(&dump).unwrap()).unwrap();
    assert!(std::fs::metadata(&out).unwrap().len() > 100);
}

// C9 (review): a job that could start but has no Start offered says why, in the hub's own words, when the hub sends one.
// MUTATION: stop copying `blocked_reason` into the row -> this fails. An older hub that sends none shows none.
#[test]
fn a_job_with_no_start_shows_the_hubs_reason_and_an_older_hub_shows_nothing() {
    let v = build(
        &json!({"entries": [
            {"id": "a", "name": "Boat", "blocked_reason": "  Can't start yet: SV08 Max is printing.  "},
            {"id": "b", "name": "Cube"},
            {"id": "c", "name": "Cup", "blocked_reason": "   "}], "ready": []}),
        Ok(printers()),
    )
    .unwrap();
    assert_eq!(row(&v, "a").blocked_reason.as_deref(), Some("Can't start yet: SV08 Max is printing."));
    assert_eq!(row(&v, "b").blocked_reason, None);
    assert_eq!(row(&v, "c").blocked_reason, None, "an empty reason is not shown");
}

// A STUCK job (decision 3b): its row carries the hub's reason, the ONE fix button and nothing that skips past it. MUTATION: stop
// reading `stuck` -> the first assertion fails; label every prepare_again the same -> the label one.
#[test]
fn a_stuck_job_carries_its_reason_and_fix_button_and_never_a_skip() {
    let v = build(
        &json!({"entries": [
            {"id": "a", "name": "Poop tray", "target_printer": "h3c",
             "stuck": {"reason": "Can't start: this file's bed is only 35°.", "fix": "Prepare it again at 50° or more.", "fix_action": "prepare_again"}},
            {"id": "b", "name": "Cup", "target_printer": "h3c",
             "stuck": {"reason": "The printer refused it.", "fix": "Check it.", "fix_action": "remove"}},
            {"id": "e", "name": "Vase", "target_printer": "h3c",
             "stuck": {"reason": "The printer refused it: its door was open.", "fix": "Close the door.", "fix_action": "retry"}},
            {"id": "c", "name": "Boat", "target_printer": "h3c",
             "stuck": {"reason": "Can't start: no printer in this queue can print this file.", "fix": "Prepare it again for one of them.", "fix_action": "prepare_again"}},
            {"id": "d", "name": "Fine", "target_printer": null, "prepared_for": {"printer_id": "voron", "name": "Voron 2.4", "brand": "Voron", "model": "Voron 2.4"}}], "ready": []}),
        Ok(printers()),
    )
    .unwrap();
    let row = |id: &str| v.entries.iter().find(|e| e.id == id).unwrap().clone();
    let a = row("a").stuck.expect("stuck is read");
    assert_eq!(a.reason, "Can't start: this file's bed is only 35°.");
    assert_eq!(a.fix_button, Some(FixButton { action: "prepare_again".into(), label: "Prepare again at 50° or more".into() }));
    let b = row("b").stuck.unwrap();
    assert_eq!(b.fix_button, None, "a fix that is removing it is the row's own Remove, not a second button");
    assert_eq!(b.fix.as_deref(), Some("Check it."));
    assert_eq!(row("c").stuck.unwrap().fix_button.unwrap().label, "Prepare again");
    assert!(row("d").stuck.is_none());
    // Review: a refused Start is retried through the queue's own Start. MUTATION: drop "retry" -> red.
    assert_eq!(row("e").stuck.unwrap().fix_button, Some(FixButton { action: "retry".into(), label: "Try again".into() }));
    assert_eq!(row("a").target_printer_id.as_deref(), Some("h3c"));
    assert_eq!(row("d").target_printer_id, None);
    // Mac UX sweep: a job in a several-printer queue keeps the printer it was prepared for, so a refused one's Try again
    // has a printer to start it on. MUTATION: stop reading prepared_for.printer_id -> red.
    assert_eq!(row("d").prepared_for_printer_id.as_deref(), Some("voron"));
    assert_eq!(row("a").prepared_for_printer_id, None);
    let words = serde_json::to_string(&v).unwrap().to_lowercase();
    assert!(!words.contains("skip"), "no skip-to-the-next-job anywhere on the queue");
}
