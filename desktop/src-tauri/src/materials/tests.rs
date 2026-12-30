use super::*;
use serde_json::json;

fn mat(slot: Value, colour: Value, kind: Value, pct: Value, active: bool) -> Value {
    json!({"slot": slot, "tool": 0, "colour_hex": colour, "type": kind, "name": null, "remaining_pct": pct, "active": active})
}

#[test]
fn nothing_loaded_draws_no_strip() {
    assert!(strip(&[]).is_empty());
}

// MUTATION: sort by colour or slot -> red.
#[test]
fn the_hubs_order_is_kept_not_sorted() {
    let s = strip(&[
        mat(json!(3), json!("#111111"), json!("PLA"), json!(50), false),
        mat(json!(1), json!("#222222"), json!("PETG"), json!(50), false),
        mat(json!(2), json!("#333333"), json!("ABS"), json!(50), false),
    ]);
    let order: Vec<&str> = s.iter().map(|x| x.colour.as_str()).collect();
    assert_eq!(order, ["#111111", "#222222", "#333333"]);
}

// MUTATION: return the colour unchanged / drop the upper-casing -> red.
#[test]
fn a_colour_is_passed_on_as_six_hex_digits() {
    let s = strip(&[mat(json!(0), json!("e8e8ec"), json!("PETG"), json!(null), false), mat(json!(1), json!(" #4fd8e2 "), json!("PLA"), json!(null), false)]);
    assert_eq!(s[0].colour, "#E8E8EC");
    assert_eq!(s[1].colour, "#4FD8E2");
}

// MUTATION: fall back to black or white, or to the unreadable grey, for a missing colour -> red.
#[test]
fn a_slot_with_no_colour_is_the_unknown_grey_and_is_still_there() {
    let s = strip(&[mat(json!(0), json!(null), json!("PLA"), json!(null), false), mat(json!(1), json!("#FF0000"), json!("PLA"), json!(null), false)]);
    assert_eq!(s.len(), 2);
    assert_eq!(s[0].colour, "#8A8A93");
    let none = strip(&[json!({"slot": 4})]);
    assert_eq!(none[0].colour, "#8A8A93");
}

#[test]
fn a_colour_that_is_not_hex_is_plain_grey_never_a_guess() {
    for bad in ["red", "#12345", "#GG0000", "", "#1234567"] {
        let s = strip(&[mat(json!(0), json!(bad), json!("PLA"), json!(null), false)]);
        assert_eq!(s[0].colour, "#808080", "{bad}");
    }
}

// MUTATION: show the type text for several materials -> red.
#[test]
fn one_material_says_its_type_and_what_is_left_several_do_not() {
    let one = strip(&[mat(json!(0), json!("#FFFFFF"), json!("PLA"), json!(62.9), true)]);
    assert_eq!(one[0].text.as_deref(), Some("PLA 62%"), "truncated like the phone's Int()");
    assert_eq!(one[0].low, None);
    let no_pct = strip(&[mat(json!(0), json!("#FFFFFF"), json!("PETG"), json!(null), false)]);
    assert_eq!(no_pct[0].text.as_deref(), Some("PETG"));
    let two = strip(&[mat(json!(0), json!("#FFFFFF"), json!("PLA"), json!(62), false), mat(json!(1), json!("#000000"), json!("PLA"), json!(80), false)]);
    assert!(two.iter().all(|x| x.text.is_none() && x.low.is_none()));
}

// MUTATION: change the 10 threshold, or `<` to `<=` -> red.
#[test]
fn with_several_materials_only_a_nearly_empty_one_is_called_out() {
    let s = strip(&[
        mat(json!(0), json!("#FFFFFF"), json!("PLA"), json!(9.9), false),
        mat(json!(1), json!("#000000"), json!("PLA"), json!(10), false),
        mat(json!(2), json!("#000000"), json!("PLA"), json!(0), false),
        mat(json!(3), json!("#000000"), json!("PLA"), json!(null), false),
    ]);
    assert_eq!(s[0].low.as_deref(), Some("9%"));
    assert_eq!(s[1].low, None);
    assert_eq!(s[2].low.as_deref(), Some("0%"), "a real zero is said, not hidden");
    assert_eq!(s[3].low, None, "no reading is not a low reading");
}

#[test]
fn a_lone_material_with_no_type_still_calls_out_a_low_reading() {
    let s = strip(&[mat(json!(0), json!("#FFFFFF"), json!(null), json!(4), false)]);
    assert_eq!(s[0].text, None);
    assert_eq!(s[0].low.as_deref(), Some("4%"));
}

// MUTATION: drop `active` from the spoken words, or mark every slot -> red.
#[test]
fn the_slot_in_use_is_marked_and_spoken() {
    let s = strip(&[mat(json!(0), json!("#FFFFFF"), json!("PLA"), json!(50), false), mat(json!(1), json!("#000000"), json!("PETG"), json!(50), true)]);
    assert!(!s[0].active && s[1].active);
    assert_eq!(s[0].spoken, "PLA slot 0");
    assert_eq!(s[1].spoken, "PETG slot 1, in use");
}

#[test]
fn spoken_prefers_the_name_then_the_type_then_the_word_filament() {
    let named = json!({"slot": "2", "name": "Overture Matte", "type": "PLA", "active": false});
    let typed = json!({"slot": 3, "type": "PLA"});
    let bare = json!({"slot": 4.0});
    let s = strip(&[named, typed, bare]);
    assert_eq!(s[0].spoken, "Overture Matte slot 2");
    assert_eq!(s[1].spoken, "PLA slot 3");
    assert_eq!(s[2].spoken, "Filament slot 4.0");
}

#[test]
fn an_entry_that_is_not_an_object_is_skipped_and_does_not_count_as_a_second_material() {
    let s = strip(&[json!("junk"), mat(json!(0), json!("#FFFFFF"), json!("PLA"), json!(30), false), json!(null)]);
    assert_eq!(s.len(), 1);
    assert_eq!(s[0].text.as_deref(), Some("PLA 30%"));
}

#[test]
fn the_printer_page_carries_the_strip_from_the_printer_the_desktop_already_read() {
    let p: crate::model::Printer = serde_json::from_value(json!({
        "id": "u1", "name": "U1", "online": true,
        "materials": [mat(json!(0), json!("#4FD8E2"), json!("PLA"), json!(40), true), mat(json!(1), json!(null), json!(null), json!(null), false)]
    })).unwrap();
    let v = crate::printer_detail::build(&p, &Err("x".into()), chrono::Utc::now(), &chrono::Utc);
    assert_eq!(v.materials.len(), 2);
    assert_eq!(v.materials[0].colour, "#4FD8E2");
    assert_eq!(v.materials[1].colour, "#8A8A93");
    let none: crate::model::Printer = serde_json::from_value(json!({"id": "a1", "name": "A1"})).unwrap();
    assert!(crate::printer_detail::build(&none, &Err("x".into()), chrono::Utc::now(), &chrono::Utc).materials.is_empty());
}

// ROBUSTNESS. MUTANT: ignore `remaining_known` and a guessed percentage is drawn as a number again.
#[test]
fn a_percentage_the_hub_says_was_not_read_is_hidden() {
    let mut guess = mat(json!(1), json!("#222222"), json!("PLA"), json!(62), false);
    guess["remaining_known"] = json!(false);
    assert_eq!(strip(&[guess.clone()])[0].text.as_deref(), Some("PLA"), "no '62%' on a lone reel");
    let mut low = mat(json!(2), json!("#333333"), json!("PLA"), json!(4), false);
    low["remaining_known"] = json!(false);
    assert_eq!(strip(&[guess, low])[1].low, None, "a guessed 4% is not called out as low");
    // Read from a tag, or a hub that does not say: the number stays, as before.
    let mut read = mat(json!(1), json!("#222222"), json!("PLA"), json!(62), false);
    read["remaining_known"] = json!(true);
    assert_eq!(strip(&[read])[0].text.as_deref(), Some("PLA 62%"));
    assert_eq!(strip(&[mat(json!(1), json!("#222222"), json!("PLA"), json!(62), false)])[0].text.as_deref(), Some("PLA 62%"));
}

// MUTANT: ignore `colour_confirmed` and a typed-in colour looks as sure as a read one.
#[test]
fn a_colour_typed_in_is_marked_and_a_virtual_slot_is_not_confirmed() {
    let mut typed = mat(json!(1), json!("#CC2222"), json!("PLA"), json!(null), false);
    typed["colour_confirmed"] = json!(false);
    typed["unverified"] = json!(true);
    let s = &strip(&[typed])[0];
    assert!(s.unconfirmed && s.unverified);
    assert!(s.spoken.ends_with("colour typed in, not read"), "{}", s.spoken);
    let plain = &strip(&[mat(json!(1), json!("#CC2222"), json!("PLA"), json!(null), false)])[0];
    assert!(!plain.unconfirmed && !plain.unverified && !plain.spoken.contains("typed in"));
    let mut confirmed = mat(json!(1), json!("#CC2222"), json!("PLA"), json!(null), false);
    confirmed["colour_confirmed"] = json!(true);
    assert!(!strip(&[confirmed])[0].unconfirmed);
}

// ===================================================================== WAVE 3 (a): the colour tap, decided by the hub's flags
fn settable(slot: i64, colour: &str) -> Value {
    json!({"slot": slot, "colour_hex": colour, "type": "PLA", "colour_confirmed": false, "colour_settable": true, "label": format!("AMS 1, slot {}", slot + 1)})
}
const NOON: &chrono::Utc = &chrono::Utc;
fn ctx<'a>(running: bool, used: &'a [i64]) -> StripContext<'a> {
    StripContext { printer_name: "A1", running, used_slots: used, locks_every_reel_while_running: false }
}

// MUTANT: ignore `colour_settable` (always true) -> an old hub's dot becomes a button; or always false -> no button ever.
#[test]
fn only_a_slot_the_hub_calls_settable_is_tappable_and_an_old_hub_gets_nothing() {
    let mut rfid = settable(1, "#112233");
    rfid["colour_settable"] = json!(false);
    rfid["colour_not_settable_why"] = json!("Colour read from the reel's tag");
    let s = strip_for(&[settable(0, "#00AE42"), rfid, mat(json!(2), json!("#FFFFFF"), json!("PLA"), json!(5), false)], &ctx(false, &[]), NOON);
    assert!(s[0].settable && s[0].not_settable_why.is_none());
    assert!(!s[1].settable);
    assert_eq!(s[1].not_settable_why.as_deref(), Some("Colour read from the reel's tag"));
    assert!(!s[2].settable && s[2].not_settable_why.is_none(), "a hub without the flag: no button, no sentence");
    assert_eq!(s[0].place, "AMS 1, slot 1");
    assert_eq!(s[2].place, "Slot 2");
}

// MUTANT: drop the `feeds_print` rule -> a reel under a running print is tappable.
#[test]
fn a_reel_the_running_print_uses_says_after_the_print_and_another_asks_first() {
    let mats = [settable(0, "#00AE42"), settable(1, "#C12E1F"), settable(2, "#0A2989")];
    let used = [0i64];
    let s = strip_for(&mats, &ctx(true, &used), NOON);
    assert!(!s[0].settable);
    assert_eq!(s[0].not_settable_why.as_deref(), Some(AFTER_THE_PRINT));
    assert!(s[1].settable);
    assert_eq!(s[1].mid_print_confirm.as_deref(), Some("Change the colour of AMS 1, slot 2 while the A1 is printing? It does not touch the print."));
    let idle = strip_for(&mats, &ctx(false, &used), NOON);
    assert!(idle[0].settable && idle.iter().all(|x| x.mid_print_confirm.is_none()), "idle: no question, no lock");
}

// MUTANT: drop `locks_every_reel_while_running` -> a U1 head can be edited under a running print.
#[test]
fn a_u1_head_cannot_be_changed_while_printing_even_if_the_print_does_not_use_it() {
    let c = StripContext { printer_name: "U1", running: true, used_slots: &[0], locks_every_reel_while_running: true };
    let s = strip_for(&[settable(3, "#FFFFFF")], &c, NOON);
    assert!(!s[0].settable);
    assert_eq!(s[0].not_settable_why.as_deref(), Some(AFTER_THE_PRINT));
    let idle = StripContext { running: false, ..c };
    assert!(strip_for(&[settable(3, "#FFFFFF")], &idle, NOON)[0].settable);
    assert!(is_u1(Some("Snapmaker"), Some("U1"), "x") && is_u1(None, None, "Snapmaker U1") && !is_u1(Some("Bambu Lab"), Some("A1"), "A1"));
}

#[test]
fn same_as_lists_the_other_reels_colours_once_each_and_at_most_eight() {
    let mats: Vec<Value> = (0..12).map(|i| settable(i, &format!("#{:02X}0000", i + 1))).collect();
    let s = strip_for(&mats, &ctx(false, &[]), NOON);
    assert_eq!(s[0].same_as.len(), 8);
    assert!(!s[0].same_as.contains(&"#010000".to_string()), "its own colour is not offered");
    let dup = strip_for(&[settable(0, "#00AE42"), settable(1, "#C12E1F"), settable(2, "#C12E1F")], &ctx(false, &[]), NOON);
    assert_eq!(dup[0].same_as, vec!["#C12E1F".to_string()]);
}

#[test]
fn a_colour_is_named_when_it_is_close_to_one_and_a_custom_colour_when_not() {
    assert_eq!(colour_name("#00AE42"), "Green");
    assert_eq!(colour_name("#00B040"), "Green");
    assert_eq!(colour_name("#FF00FF"), "a custom colour");
    assert_eq!(colour_name("nonsense"), "a custom colour");
    assert_eq!(palette().len(), 24);
    assert_eq!(checked_colour("1e90ff").unwrap(), "#1E90FF");
    assert!(checked_colour("#12345").is_err() && checked_colour("#GG0000").is_err());
}

// MUTANT: ignore `during_this_print`, or word a `fine` verdict as a warning.
#[test]
fn a_run_out_is_worded_only_when_the_hub_says_the_reel_runs_out_during_this_print() {
    let tz = chrono::FixedOffset::east_opt(0).unwrap();
    let mut m = mat(json!(1), json!("#222222"), json!("PLA"), json!(10), false);
    m["runs_out"] = json!({"during_this_print": true, "at": "2025-11-17T03:40:00Z", "verdict": "will_run_out"});
    assert_eq!(strip_for(&[m.clone()], &StripContext::default(), &tz)[0].runs_out.as_deref(), Some("Runs out during this print (around 03:40)"));
    m["runs_out"]["verdict"] = json!("tight");
    assert_eq!(strip_for(&[m.clone()], &StripContext::default(), &tz)[0].runs_out.as_deref(), Some("May run out during this print (around 03:40)"));
    m["runs_out"]["verdict"] = json!("fine");
    assert_eq!(strip_for(&[m.clone()], &StripContext::default(), &tz)[0].runs_out, None);
    m["runs_out"] = json!({"during_this_print": false, "verdict": "will_run_out"});
    assert_eq!(strip_for(&[m.clone()], &StripContext::default(), &tz)[0].runs_out, None);
    m["runs_out"] = json!(null);
    assert_eq!(strip_for(&[m], &StripContext::default(), &tz)[0].runs_out, None);
}
