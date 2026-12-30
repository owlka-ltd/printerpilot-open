//! What a person sees after "Ask for a change", asserted on the hub's OWN answers (made by its routes and its
//! `propose_slice_changes` in `make-slice-ask-fixture.py`, with a scripted model), and the bodies this sends back.

use super::*;

const WIRE: &str = include_str!("../../tests/fixtures/slice_ask_wire.json");

fn wire() -> Value {
    serde_json::from_str(WIRE).unwrap()
}

fn answer(name: &str) -> Value {
    wire()[name]["body"].clone()
}

fn ed(pairs: &[(&str, &[&str])]) -> Edits {
    pairs.iter().map(|(k, v)| (k.to_string(), v.iter().map(|s| s.to_string()).collect())).collect()
}

fn now() -> Picks {
    Picks {
        machine: Some("Acme A1 (0.4 nozzle)".into()),
        process: Some("0.20mm Standard @Acme A1 (0.4 nozzle)".into()),
        filament: Some("Acme PLA".into()),
        changed: None,
    }
}

fn asked(edits: &Edits) -> (AskState, Edits, Option<Picks>) {
    absorb(None, edits, &now(), None, "make this stronger", &answer("ask_answer"))
}

// ------------------------------------------------------------------------------------- what was applied and held

/// MUTANT: skip `keep` for a change (the setting is listed as applied but never reaches the customer's changes), or list the
/// held change as applied.
#[test]
fn what_the_hub_applied_is_listed_and_lands_in_the_customers_changes_and_a_held_change_does_not() {
    let (st, edits, picks) = asked(&Edits::new());
    assert!(picks.is_none(), "no profile was switched");
    let sentences: Vec<&str> = st.applied.iter().map(|c| c.sentence.as_str()).collect();
    assert_eq!(
        sentences,
        ["Wall count: 2 to 4. thin arms need more outlines", "Infill density: 15% to 40%. a denser inside makes it stronger"],
        "the hub's order, the hub's words"
    );
    assert_eq!(edits, ed(&[("wall_loops", &["4"]), ("sparse_infill_density", &["40%"])]));
    assert!(!edits.contains_key("machine_start_gcode"), "the held script is NOT applied");
    assert_eq!(st.header, "WHAT THE ASSISTANT DID");
    assert_eq!(st.request_line, "You asked: \u{201C}make this stronger\u{201D}");
    assert_eq!(st.empty_text, None, "something was applied");
    assert_eq!(st.undo_label.as_deref(), Some("Undo what the assistant changed"));
    assert_eq!(st.message, "Tried 2 changes; the plan below shows what each did. 1 more needs your yes first.");

    let [h] = &st.held[..] else { panic!("one held change: {:?}", st.held) };
    assert_eq!(h.key, "machine_start_gcode");
    assert_eq!(h.header, "NOT APPLIED. NEEDS YOUR YES");
    assert!(h.gate_reason.starts_with("This is a safety check, not a limit"), "{}", h.gate_reason);
    assert_eq!(h.diff, Some(ScriptDiff { added: vec!["G28".into(), "M300 S440 P200".into()], removed: vec![] }), "the exact lines");
    assert_eq!(h.value, "G28\nM300 S440 P200\n");
    assert_eq!(h.confirm_value, "G28\nM300 S440 P200\n");
    assert_eq!(h.why_line.as_deref(), Some("Why it wanted this: beep once when the print begins"));
    assert_eq!((h.apply_label.as_str(), h.leave_label.as_str()), ("Apply this change and slice again", "Leave it out"));
}

/// MUTANT: store the new value as the "before" on a second ask, so undo goes back to the first ask's result.
#[test]
fn a_second_ask_does_not_move_where_undo_goes_back_to() {
    // The customer had wall_loops at 5 himself; the assistant sets 4; then asks again and it sets 4 again from 4.
    let (st, edits, _) = asked(&ed(&[("wall_loops", &["5"])]));
    assert_eq!(st.snapshot.get("wall_loops"), Some(&Some(vec!["5".to_string()])), "his own value is what undo returns to");
    assert_eq!(st.snapshot.get("sparse_infill_density"), Some(&None), "nothing was there before");
    let (again, edits2, _) = absorb(Some(&st), &edits, &now(), None, "stronger still", &answer("ask_answer"));
    assert_eq!(again.snapshot.get("wall_loops"), Some(&Some(vec!["5".to_string()])), "the first value seen is kept");
    assert_eq!(again.applied.len(), 2, "a repeated key replaces its line instead of doubling it");
    assert_eq!(again.request_line, "You asked: \u{201C}stronger still\u{201D}");
    let u = undo(&again, &edits2, false);
    assert_eq!(u.edits, ed(&[("wall_loops", &["5"])]), "back to his own 5, and the infill change gone");
    assert!(u.picks.is_none());
    assert_eq!(u.note, "Put back.");
    assert_eq!(undo(&again, &edits2, true).note, "Put back. The slice on screen still has the assistant's changes; slice again to see it as it was.");
}

#[test]
fn undo_leaves_everything_else_alone() {
    let (st, edits, _) = asked(&ed(&[("brim_type", &["outer_only"])]));
    let u = undo(&st, &edits, false);
    assert_eq!(u.edits, ed(&[("brim_type", &["outer_only"])]), "a change he made himself is not the assistant's to take back");
}

// ------------------------------------------------------------------------------------- a held change

#[test]
fn leaving_a_held_change_out_keeps_it_on_screen_as_left_out() {
    let (st, ..) = asked(&Edits::new());
    let left = leave_out(&st, "machine_start_gcode");
    assert!(left.held.is_empty());
    assert_eq!(left.left_out_lines, ["You left this out: Machine start G-code: 2 line(s) added, 0 removed. beep once when the print begins"]);
    assert_eq!(left.applied.len(), 2, "nothing else moved");
    assert_eq!(leave_out(&st, "no_such_key").held.len(), 1, "a key that is not held changes nothing");
    let mut odd = st.clone();
    odd.held[0].sentence = "2 lines added.".into();
    assert_eq!(leave_out(&odd, "machine_start_gcode").left_out_lines, ["You left this out: Machine start G-code: 2 lines added."]);
}

/// MUTANT: send the proposal without the hub's `confirm` pair, or send a different value than the one confirmed.
#[test]
fn the_one_tap_that_applies_a_held_change_sends_the_hubs_own_pair_back() {
    let (st, ..) = asked(&Edits::new());
    let base = wire()["apply_held_body"].clone();
    let mut plain = base.clone();
    for k in ["proposals", "confirmed"] {
        plain.as_object_mut().unwrap().remove(k);
    }
    let sent = apply_body(plain, &st.held[0]);
    assert_eq!(sent, base, "the very body the hub's route accepted in the fixture");
    assert_eq!(sent["confirmed"][0]["value"], st.held[0].confirm_value.as_str());
    assert_eq!(sent["proposals"][0]["why"], "beep once when the print begins");
}

#[test]
fn applying_a_held_change_moves_it_into_what_was_applied_and_the_customers_changes() {
    let (st, edits, _) = asked(&Edits::new());
    let (now_st, now_edits) = applied_held(&st, &edits, None, "machine_start_gcode").expect("it was held");
    assert!(now_st.held.is_empty());
    assert_eq!(now_st.applied.len(), 3);
    assert_eq!(now_st.applied.last().unwrap().key, "machine_start_gcode");
    assert_eq!(now_edits.get("machine_start_gcode"), Some(&vec!["G28\nM300 S440 P200\n".to_string()]));
    assert_eq!(now_st.snapshot.get("machine_start_gcode"), Some(&None), "and undo can take it back out");
    assert_eq!(undo(&now_st, &now_edits, false).edits, Edits::new());
    assert!(applied_held(&st, &edits, None, "wall_loops").is_none(), "only a held change can be applied this way");
}

// ------------------------------------------------------------------------------------- profiles and refusals

/// MUTANT: forget the profile the customer had, so undo cannot put it back; or move the print profile with a machine.
#[test]
fn a_switched_filament_is_chosen_on_the_setup_screen_and_undo_chooses_the_old_one_again() {
    let a = answer("ask_preset_switch");
    let (st, edits, picks) = absorb(None, &ed(&[("wall_loops", &["5"])]), &now(), None, "use plain PLA", &a);
    let p = picks.expect("a profile was switched");
    assert_eq!(p.filament.as_deref(), Some("Generic PLA"));
    assert_eq!(p.machine.as_deref(), Some("Acme A1 (0.4 nozzle)"), "the others stay as they were");
    assert_eq!(p.process.as_deref(), Some("0.20mm Standard @Acme A1 (0.4 nozzle)"));
    assert_eq!(p.changed, Some(Changed::Process), "never the rule that moves the print profile with a machine");
    assert_eq!(st.applied.len(), 1);
    assert!(st.applied[0].is_preset);
    assert_eq!(st.applied[0].sentence, "Filament: Acme PLA to Generic PLA. this is the plain PLA your printer is tuned for");
    assert_eq!(edits, ed(&[("wall_loops", &["5"])]), "a profile is not a setting: no change is stored for it");
    let u = undo(&st, &edits, false);
    assert_eq!(u.picks.expect("the old profiles come back").filament.as_deref(), Some("Acme PLA"));
    assert_eq!(u.edits, ed(&[("wall_loops", &["5"])]));
}

/// MUTANT: show the hub's refusal as applied, or drop it.
#[test]
fn when_every_edit_is_refused_nothing_is_applied_and_each_refusal_is_said() {
    let a = answer("ask_all_refused");
    let (st, edits, picks) = absorb(None, &ed(&[("wall_loops", &["3"])]), &now(), None, "much faster", &a);
    assert!(st.applied.is_empty() && st.held.is_empty() && picks.is_none());
    assert_eq!(edits, ed(&[("wall_loops", &["3"])]), "his own change is untouched");
    assert_eq!(st.empty_text.as_deref(), Some("I could not find a change to make for that. Nothing was changed."));
    assert_eq!(
        st.refused_lines,
        ["Not changed: Infill density. outside the allowed range 0.0 to 100.0", "Not changed: not_a_setting. not a setting that may be changed"]
    );
    assert_eq!(st.undo_label, None, "nothing to undo");
}

#[test]
fn with_only_a_held_change_the_card_says_nothing_has_been_changed_yet() {
    let mut a = answer("ask_answer");
    a["changes"] = json!([]);
    a["ai"]["changes"] = json!([]);
    let (st, ..) = absorb(None, &Edits::new(), &now(), None, "beep", &a);
    assert_eq!(st.empty_text.as_deref(), Some("Nothing has been changed yet."));
    assert_eq!(st.held.len(), 1);
}

// ------------------------------------------------------------------------------------- the ask's body

/// MUTANT: leave `request` out, or put the text anywhere else.
#[test]
fn the_ask_is_the_plain_slice_body_plus_what_he_said() {
    let w = wire();
    let base = &w["base_body"];
    let plain = slicer_settings::slice_body(
        w["model_path"].as_str().unwrap(),
        "acme-a1",
        Some("Acme"),
        base["machine"].as_str().unwrap(),
        base["process"].as_str().unwrap(),
        base["filament"].as_str().unwrap(),
        &serde_json::Map::new(),
    );
    assert_eq!(plain, w["base_body"], "the same plain slice body the Slice button sends");
    let plate = slice_plate::PlateInput { options: slice_plate::PlateOptions { orient: true, ..Default::default() }, known_count: None };
    let (p, _) = slice_plate::for_request(w["model_path"].as_str().unwrap(), Some(&plate));
    let sent = ask_body(slice_plate::attach(plain, p), "  make this stronger \n");
    assert_eq!(sent, w["ask_body"], "the very body the hub's route took in the fixture");
    // The hub's assistant is the hub's: nothing about a key, a provider or a model name goes with the ask.
    let mut keys: Vec<&str> = sent.as_object().unwrap().keys().map(String::as_str).collect();
    keys.sort();
    assert_eq!(keys, ["filament", "machine", "model_path", "plate", "printer", "process", "request", "vendor"]);
}

// ------------------------------------------------------------------------------------- the plan card

fn plan_json() -> Value {
    json!({"job_id": "j", "plan": {
        "changes": [
            {"key": "wall_loops", "label": "Wall count", "old": "2", "new": "4", "why": "w", "unexplained": false},
            {"key": "brim_type", "label": "Brim type", "old": null, "new": "outer_only", "why": null, "unexplained": true},
        ],
        "deltas": {"time_s": {"before": 7200, "after": 7800, "delta": 600}, "grams": {"before": 36.4, "after": 34.26, "delta": -2.14},
                   "layers": {"before": 130, "after": 130, "delta": 0}, "cost": {"known": false}},
        "risks": {"baseline": null, "candidate": {"flag_count": 1, "flags": [{"kind": "thin_wall", "message": "A thin wall at layer 40 may not print.", "layer": 40}]}},
        "not_applied": []}})
}

/// MUTANT: show a figure the plan did not give, or unsign it.
#[test]
fn the_plan_card_is_the_hubs_numbers_signed() {
    let PlanView::Card { title, deltas, risks, changes_label, changes } = plan_card(&plan_json(), None).unwrap() else { panic!("a card") };
    assert_eq!(title, "What your changes did");
    assert_eq!(deltas, "Print time +10m \u{00B7} Filament -2.1 g");
    assert_eq!(risks, ["A thin wall at layer 40 may not print."]);
    assert_eq!(changes_label, "2 settings changed");
    assert_eq!((changes[0].label.as_str(), changes[0].from.as_str(), changes[0].to.as_str()), ("Wall count", "2", "4"));
    assert_eq!((changes[1].from.as_str(), changes[1].to.as_str()), ("not set", "outer_only"), "a value the plan did not give reads 'not set'");
}

#[test]
fn a_plan_that_moved_nothing_says_so_and_one_change_is_singular() {
    let PlanView::Card { deltas, changes_label, .. } = plan_card(&answer("ask_plan"), None).unwrap() else { panic!("a card") };
    assert_eq!(deltas, "No change to print time or filament.");
    assert_eq!(changes_label, "2 settings changed");
    let mut one = answer("ask_plan");
    one["plan"]["changes"] = json!([one["plan"]["changes"][0].clone()]);
    let PlanView::Card { changes_label, changes, .. } = plan_card(&one, None).unwrap() else { panic!("a card") };
    assert_eq!(changes_label, "1 setting changed");
    assert_eq!((changes[0].from.as_str(), changes[0].to.as_str()), ("2", "4"));
}

#[test]
fn signed_amounts() {
    assert_eq!(signed_time(Some(600.0)).as_deref(), Some("+10m"));
    assert_eq!(signed_time(Some(-3900.0)).as_deref(), Some("-1h 5m"));
    assert_eq!(signed_time(Some(0.0)), None);
    assert_eq!(signed_time(None), None);
    assert_eq!(signed_grams(Some(-2.14)).as_deref(), Some("-2.1 g"));
    assert_eq!(signed_grams(Some(3.0)).as_deref(), Some("+3.0 g"));
    assert_eq!(signed_grams(Some(0.04)), None, "rounding, not a change");
    assert_eq!(signed_grams(None), None);
}

#[test]
fn a_connection_detail_is_never_drawn_on_the_card() {
    let mut p = plan_json();
    p["plan"]["changes"] = json!([{"key": "printhost_apikey", "label": "API key", "old": "abc", "new": "def"}]);
    let PlanView::Card { changes, .. } = plan_card(&p, None).unwrap() else { panic!("a card") };
    assert_eq!(changes[0].from, slicer_settings::WITHHELD);
    assert_eq!(changes[0].to, slicer_settings::WITHHELD);
    assert!(!format!("{changes:?}").contains("abc") && !format!("{changes:?}").contains("def"));
}

/// THE 404: the hub's own sentence for a job that changed nothing, said plainly; any other reason is quoted.
#[test]
fn the_hubs_404_for_a_job_that_changed_nothing_is_a_calm_note() {
    let reason = wire()["plan_none"]["body"]["reason"].as_str().unwrap().to_string();
    assert_eq!(reason, HUB_NO_CHANGES, "the constant is the hub's sentence, word for word");
    let PlanView::Note { text } = plan_note(&reason) else { panic!("a note") };
    assert_eq!(text, "This slice changed no settings, so there is nothing to compare.");
    let PlanView::Note { text } = plan_note("The slice is still running.") else { panic!("a note") };
    assert_eq!(text, "Couldn't show what your changes did: The slice is still running.");
    assert!(plan_card(&json!({"job_id": "j"}), None).is_err(), "no card in the answer is not a card");
}
