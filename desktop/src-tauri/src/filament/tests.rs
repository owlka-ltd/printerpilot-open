//! The filament card against the phone's rules, for the wire the hub really sends (`filament.py` `printer_view` /
//! `reel_view`). Where a test pins a rule one edit would break, the edit is named in a `MUTANT:` line.

use super::*;
use serde_json::json;

fn reel(id: &str, name: &str, state: &str, remaining: Option<(f64, f64, f64)>, last: Option<f64>) -> Value {
    json!({
        "id": id, "name": name, "state": state, "material": "PLA", "confidence": "counted",
        "confidence_text": format!("{name}: counted from finished prints, give or take a margin."),
        "remaining": remaining.map(|(g, m, mg)| json!({"grams": g, "metres": m, "margin_g": mg, "margin_m": 1.0})),
        "last_estimate_g": last, "start_weight_g": 1000.0, "spool_weight_g": 210.0,
    })
}

fn slot(n: i64, loaded: Option<Value>, reel: Option<Value>, can_adopt: bool) -> Value {
    json!({"slot": n, "loaded": loaded, "reel": reel, "can_adopt": can_adopt, "slot_unreported": false})
}

fn digits(s: &str) -> bool {
    s.chars().any(|c| c.is_ascii_digit())
}

/// MUTANT: `Left::of` treats `remaining == None` as `Known { grams: 0.0, .. }`, or `headline` prints the last estimate.
#[test]
fn a_reel_with_no_known_level_says_not_known_with_no_digit_and_never_zero() {
    let w = json!({"slots": [slot(0, None, Some(reel("r1", "Overture PLA", "active", None, Some(412.4))), false)]});
    let v = view(&w);
    let r = v.rows[0].reel.as_ref().unwrap();
    assert_eq!(r.headline, "Not known");
    assert!(!digits(&r.headline), "an unknown level must not draw a number");
    assert!(r.uncertain);
    assert_eq!(r.tone, Tone::Warning);
    assert_eq!(
        r.aside.as_deref(),
        Some("Last worked out at about 412 g; that is not the answer, only what the count had got to.")
    );
}

/// MUTANT: check `state == "empty"` after the `remaining` match, so an empty reel with a stale figure reads as known.
#[test]
fn an_empty_reel_is_a_true_zero_and_wins_over_a_stale_figure() {
    let w = json!({"slots": [slot(0, None, Some(reel("r1", "Overture PLA", "empty", Some((55.0, 18.0, 5.0)), None)), false)]});
    let r = view(&w).rows[0].reel.clone().unwrap();
    assert_eq!((r.headline.as_str(), r.tone, r.uncertain), ("Empty", Tone::Danger, false));
}

/// Weights and drift: the figure, its metres and its margin, rounded the phone's way (metres to one place under 10).
#[test]
fn a_known_reel_shows_grams_metres_and_the_margin_and_the_hubs_sentence_verbatim() {
    let w = json!({"slots": [
        slot(0, Some(json!({"type": "PLA", "name": "Overture"})), Some(reel("r1", "Overture PLA", "active", Some((642.5, 215.04, 12.0)), None)), false),
        slot(1, Some(json!({"type": "PETG"})), Some(reel("r2", "Prusa PETG", "active", Some((88.4, 9.96, 20.0)), None)), false),
    ]});
    let v = view(&w);
    let a = v.rows[0].reel.as_ref().unwrap();
    assert_eq!(a.headline, "about 643 g left (215 m), give or take 12 g");
    assert_eq!(a.tone, Tone::Normal);
    assert_eq!(a.confidence_text, "Overture PLA: counted from finished prints, give or take a margin.");
    assert!(a.aside.is_none());
    assert_eq!(v.rows[1].reel.as_ref().unwrap().headline, "about 88 g left (10.0 m), give or take 20 g");
}

/// MUTANT: label every row, or none; or drop the `names_slots` term.
#[test]
fn slot_labels_appear_only_when_the_printer_names_slots_or_there_are_several_reels() {
    // Names slots (`loaded` present): labelled even with one row.
    let named = view(&json!({"slots": [slot(2, Some(json!({"type": "PLA"})), Some(reel("r", "A", "active", Some((1.0, 1.0, 1.0)), None)), false)]}));
    assert_eq!(named.rows[0].slot_label.as_deref(), Some("Slot 2"));
    // A single extruder that names none: no label, "Slot 0" would be a number we made up.
    let single = view(&json!({"slots": [slot(0, None, Some(reel("r", "A", "active", Some((1.0, 1.0, 1.0)), None)), false)]}));
    assert_eq!(single.rows[0].slot_label, None);
    // Two reels and no names: labelled so they can be told apart.
    let two = view(&json!({"slots": [
        slot(1, None, Some(reel("b", "B", "active", Some((1.0, 1.0, 1.0)), None)), false),
        slot(0, None, Some(reel("a", "A", "active", Some((1.0, 1.0, 1.0)), None)), false)]}));
    assert_eq!(two.rows.iter().map(|r| r.slot_label.clone().unwrap()).collect::<Vec<_>>(), ["Slot 0", "Slot 1"], "in slot order");
}

/// MUTANT: `rows.is_empty()` branch returns an empty list.
#[test]
fn nothing_held_and_nothing_named_still_offers_one_unlabelled_add_one() {
    for w in [json!({"slots": []}), json!({"slots": [slot(0, None, None, false)]}), json!({})] {
        let v = view(&w);
        assert_eq!(v.rows.len(), 1);
        let r = &v.rows[0];
        assert_eq!(r.slot_label, None);
        assert_eq!(r.offer.as_ref().unwrap().title, "No reel set up");
        assert_eq!(r.offer.as_ref().unwrap().action, "Add one");
        assert_eq!(r.sheet.slot, 0, "the single extruder's own tool index");
        assert_eq!(r.sheet.heading, "The reel that is loaded");
        assert_eq!(r.spoken, "This printer has no reel set up. Add one to track what is left.");
    }
}

/// The A1 case: the printer names a filament, so the row says that instead of contradicting the swatches above it.
/// MUTANT: ignore `loaded` and always say "No reel set up"; or use `??` semantics so a blank name wins.
#[test]
fn a_loaded_but_untracked_slot_names_the_filament_and_offers_to_track_it_and_a_blank_name_is_no_name() {
    let w = json!({"slots": [
        slot(0, Some(json!({"type": "PLA", "name": "Bambu PLA Basic"})), None, true),
        slot(1, Some(json!({"type": "PETG", "name": "   "})), None, true),
        slot(2, Some(json!({"type": "", "name": ""})), None, true)]});
    let v = view(&w);
    let o0 = v.rows[0].offer.as_ref().unwrap();
    assert_eq!((o0.title.as_str(), o0.note.as_deref(), o0.action.as_str()), ("Bambu PLA Basic", Some("not tracked"), "Track it"));
    assert_eq!(v.rows[0].spoken, "Slot 0 has Bambu PLA Basic loaded. How much is left is not being tracked yet. Tap to start tracking it.");
    assert_eq!(v.rows[1].offer.as_ref().unwrap().title, "PETG", "a blank name falls through to the type");
    let o2 = v.rows[2].offer.as_ref().unwrap();
    assert_eq!((o2.title.as_str(), o2.action.as_str()), ("No reel set up", "Add one"));
    assert_eq!(v.rows[2].sheet.heading, "A new reel in slot 2");
}

/// An empty slot the printer does not name and we hold nothing for gets no row (when others exist).
#[test]
fn a_slot_that_is_neither_tracked_nor_adoptable_gets_no_row() {
    let w = json!({"slots": [
        slot(0, Some(json!({"type": "PLA"})), Some(reel("r", "A", "active", Some((1.0, 1.0, 1.0)), None)), false),
        slot(1, None, None, false)]});
    assert_eq!(view(&w).rows.len(), 1);
}

#[test]
fn the_correct_sheet_for_a_reel_says_what_the_phones_does() {
    let w = json!({"slots": [slot(0, None, Some(reel("r1", "Overture PLA", "active", Some((300.0, 100.0, 9.0)), None)), false)]});
    let s = view(&w).rows[0].sheet.clone();
    assert_eq!(s.title, "Correct this reel");
    assert_eq!(s.reel_id.as_deref(), Some("r1"));
    assert_eq!(s.reel_name.as_deref(), Some("Overture PLA"));
    assert_eq!((s.button.as_str(), s.busy_button.as_str()), ("Save this weight", "Saving…"));
    assert_eq!(s.grams_label, "Filament left");
    assert!(s.grams_note.unwrap().contains("recorded as 210 g"));
    // No spool weight on record: the other sentence.
    let mut r = reel("r2", "X", "active", None, None);
    r["spool_weight_g"] = Value::Null;
    let s = view(&json!({"slots": [slot(0, None, Some(r), false)]})).rows[0].sheet.clone();
    assert_eq!(s.grams_note.as_deref(), Some("That is the filament alone, with the spool's own weight taken off."));
}

#[test]
fn a_new_reel_sheet_asks_for_a_material_and_an_optional_weight() {
    let s = view(&json!({})).rows[0].sheet.clone();
    assert_eq!((s.title.as_str(), s.button.as_str()), ("New reel", "Add this reel"));
    assert_eq!(s.material_label.as_deref(), Some("Material, for example PLA"));
    assert_eq!(s.grams_label, "Starting weight (optional)");
    assert!(s.reel_id.is_none());
}

/// MUTANT: send `gross_weight_g`, or send the weight under another key, or as a string.
#[test]
fn the_weigh_in_body_is_the_filament_alone_as_a_number() {
    assert_eq!(weigh_body(" 640 ").unwrap(), json!({"remaining_g": 640.0}));
    assert_eq!(weigh_body("642.5").unwrap(), json!({"remaining_g": 642.5}));
    for bad in ["", "   ", "six forty", "6 40", "NaN", "inf"] {
        assert!(weigh_body(bad).is_err(), "{bad:?} must not be sent");
    }
    assert_eq!(weigh_body("abc").unwrap_err(), "Type the weight as a number of grams, for example 640.");
}

/// MUTANT: send `start_weight_g: null` for a blank, drop `slot`, or drop the trim.
#[test]
fn the_new_reel_body_has_material_printer_and_slot_and_a_weight_only_when_given() {
    assert_eq!(
        new_reel_body("moonraker:00A11D", 0, "  PETG ", "").unwrap(),
        json!({"material": "PETG", "printer_id": "moonraker:00A11D", "slot": 0})
    );
    let b = new_reel_body("u1", 3, "PLA", " 500 ").unwrap();
    assert_eq!(b, json!({"material": "PLA", "printer_id": "u1", "slot": 3, "start_weight_g": 500.0}));
    assert!(new_reel_body("u1", 0, "   ", "").is_err(), "material is the one required field");
    assert!(new_reel_body("u1", 0, "PLA", "heavy").is_err());
}

/// A wire the view cannot read at all still yields the quiet offer, never a panic or a zero.
#[test]
fn an_unreadable_answer_degrades_to_the_offer() {
    let v = view(&json!("not an object"));
    assert_eq!(v.rows.len(), 1);
    assert!(v.rows[0].reel.is_none());
}

#[test]
fn words_never_say_this_mac() {
    let w = json!({"slots": []});
    let text = serde_json::to_string(&view(&w)).unwrap();
    assert!(!text.contains("this Mac"));
}

/// The H3C's rows read "Slot 516 PLA". A hub that names the slot is believed.
/// MUTANT: drop `place` from `row` (the label, the spoken line or the new-reel heading).
#[test]
fn the_printers_own_slot_name_replaces_the_hubs_slot_number() {
    let mut s = slot(516, Some(json!({"type": "PLA", "name": "PLA"})), None, true);
    s["label"] = json!("AMS 1, slot 5");
    let v = view(&json!({"slots": [s]}));
    assert_eq!(v.rows[0].slot_label.as_deref(), Some("AMS 1, slot 5"));
    assert!(v.rows[0].spoken.starts_with("AMS 1, slot 5 has PLA loaded"), "{}", v.rows[0].spoken);
    assert_eq!(v.rows[0].sheet.heading, "A new reel in AMS 1, slot 5");
    let mut r = slot(517, Some(json!({"type": "ABS"})), Some(reel("r", "ABS", "active", Some((1.0, 1.0, 1.0)), None)), false);
    r["label"] = json!("AMS 1, slot 6");
    let v = view(&json!({"slots": [r]}));
    assert_eq!(v.rows[0].slot_label.as_deref(), Some("AMS 1, slot 6"));
    assert!(v.rows[0].spoken.starts_with("ABS, AMS 1, slot 6."), "{}", v.rows[0].spoken);
}

// ===================================================================== WAVE 3 (d): the forecast words
mod forecast {
    use super::*;
    fn wire(forecast: serde_json::Value) -> serde_json::Value {
        json!({"slots": [{"slot": 1, "reel": {"id": "r1", "name": "Red PLA", "state": "active", "confidence_text": "counted", "remaining": {"grams": 120.0, "metres": 40.0, "margin_g": 10.0}}, "forecast": forecast}]})
    }
    fn lines(f: serde_json::Value) -> Vec<ForecastLine> {
        view_in(&wire(f), &chrono::Utc).rows.remove(0).forecast
    }

    // MUTANT: word `fine` / `unknown` as a warning, or drop the percentage.
    #[test]
    fn a_run_out_during_this_print_is_worded_and_a_fine_reel_says_nothing() {
        let l = lines(json!({"this_print": {"verdict": "will_run_out", "at_progress": 0.74, "at": "2025-11-17T03:40:00Z", "basis": "from the slicer's plan"}, "usual": null}));
        assert_eq!(l[0].text, "Runs out at about 74% of this print (around 03:40)");
        assert_eq!(l[0].tone, ForecastTone::Warning);
        assert_eq!(l[0].basis.as_deref(), Some("from the slicer's plan"));
        assert_eq!(lines(json!({"this_print": {"verdict": "tight", "at_progress": 0.5}}))[0].text, "May run out at about 50% of this print");
        for v in ["fine", "unknown", "something new"] {
            assert!(lines(json!({"this_print": {"verdict": v, "at_progress": 0.9}})).is_empty(), "{v}");
        }
    }

    // MUTANT: drop the three-print floor, or let "0 days" through.
    #[test]
    fn a_usual_rate_needs_three_prints_and_is_never_zero_days() {
        let l = lines(json!({"usual": {"days": 14.0, "per_day_g": 20.0, "prints": 3, "basis": "last 30 days"}}));
        assert_eq!(l[0].text, "About 2 weeks at your usual rate (3 prints)");
        assert_eq!(l[0].tone, ForecastTone::Quiet);
        assert!(lines(json!({"usual": {"days": 14.0, "prints": 2}})).is_empty());
        assert!(lines(json!({"usual": {"days": 0.0, "prints": 5}})).is_empty());
        assert!(lines(json!({"usual": {"prints": 5}})).is_empty());
        assert_eq!(lines(json!({"usual": {"days": 3.0, "prints": 4}}))[0].text, "About 3 days at your usual rate (4 prints)");
        assert_eq!(lines(json!({"usual": {"days": 1.0, "prints": 4}}))[0].text, "About a day at your usual rate (4 prints)");
        assert_eq!(lines(json!({"usual": {"days": 90.0, "prints": 4}}))[0].text, "About 3 months at your usual rate (4 prints)");
    }

    #[test]
    fn an_old_hub_has_no_forecast_and_the_row_is_unchanged() {
        assert!(lines(json!(null)).is_empty());
        let v = view_in(&json!({"slots": [{"slot": 1, "can_adopt": true}]}), &chrono::Utc);
        assert!(v.rows[0].forecast.is_empty());
    }
}

/// WAVE 3 (a): a printer that stores no colour (SV08 Max). The dot is drawn only where the hub says the colour is saved in
/// PrinterPilot, and carries the hub's own sentence.
mod hub_colour {
    use super::*;

    const NOTE: &str = "Saved in PrinterPilot. The printer does not store colours.";

    fn hub_slot(settable: bool, saved_in: Value, reel_colour: Option<&str>) -> Value {
        let mut r = reel("r1", "Overture PLA", "active", Some((300.0, 100.0, 9.0)), None);
        r["colour_hex"] = json!(reel_colour);
        let mut s = slot(0, None, Some(r), false);
        s["colour_settable"] = json!(settable);
        s["colour_saved_in"] = saved_in;
        s["colour_note"] = if settable { json!(NOTE) } else { json!(null) };
        s
    }

    // MUTANT: draw a hub dot for every reel, or ignore `colour_saved_in`/`colour_settable` -> red.
    #[test]
    fn a_dot_appears_only_where_the_hub_says_the_colour_is_saved_in_printerpilot() {
        let v = view(&json!({"slots": [hub_slot(true, json!("hub"), Some("#1e90ff"))]}));
        assert_eq!(v.hub_colours.len(), 1);
        let d = &v.hub_colours[0];
        assert_eq!((d.colour.as_str(), d.slot.as_str(), d.settable, d.saves_in_hub), ("#1E90FF", "0", true, true));
        assert_eq!(d.colour_note.as_deref(), Some(NOTE));
        assert_eq!(d.mid_print_confirm, None, "nothing goes to the printer, so there is no mid-print question");
        assert_eq!(d.place, "the loaded reel");
        assert_eq!(v.hub_palette.len(), 24);
        for off in [hub_slot(false, json!(null), Some("#1e90ff")), hub_slot(true, json!(null), Some("#1e90ff")), hub_slot(false, json!("hub"), Some("#1e90ff"))] {
            let v = view(&json!({"slots": [off]}));
            assert!(v.hub_colours.is_empty() && v.hub_palette.is_empty());
        }
    }

    #[test]
    fn an_old_hub_with_no_flags_draws_no_hub_dot_and_a_reel_with_no_colour_is_the_unknown_grey() {
        let old = view(&json!({"slots": [slot(0, None, Some(reel("r1", "Overture PLA", "active", None, None)), false)]}));
        assert!(old.hub_colours.is_empty());
        let v = view(&json!({"slots": [hub_slot(true, json!("hub"), None)]}));
        assert_eq!(v.hub_colours[0].colour, crate::materials::UNKNOWN_COLOUR);
    }
}

// ------------------------------------------------------------------------------------------------ reels set on the printer

fn ask_slot(n: i64, ask: bool, choices: Value) -> Value {
    json!({"slot": n, "loaded": {"type": "PLA", "name": "Overture"}, "reel": null, "can_adopt": false,
           "fullness_ask": ask, "fullness_choices": choices})
}

fn four() -> Value {
    json!([{"fraction": 1.0, "label": "Full"}, {"fraction": 0.75, "label": "¾"}, {"fraction": 0.5, "label": "½"}, {"fraction": 0.25, "label": "¼"}])
}

/// MUTANT: `WireSlot.fullness_ask` loses its `serde(default)` or the field is read under another name, or `fullness_of`
/// ignores the hub's own labels and invents its own.
#[test]
fn a_slot_the_hub_asks_about_gets_the_question_with_the_hubs_own_four_choices() {
    let w = json!({"slots": [ask_slot(2, true, four())]});
    let v = view(&w);
    assert_eq!(v.rows.len(), 1, "a slot with no reel and can_adopt false is still shown when the hub asks");
    let f = v.rows[0].fullness.clone().expect("the line");
    assert_eq!(f.question, "How full is this reel?");
    assert_eq!(f.slot, 2);
    let got: Vec<(f64, &str)> = f.choices.iter().map(|c| (c.fraction, c.label.as_str())).collect();
    assert_eq!(got, vec![(1.0, "Full"), (0.75, "¾"), (0.5, "½"), (0.25, "¼")]);
}

/// MUTANT: `fullness_of` stops checking `fullness_ask`, so any slot with choices asks.
#[test]
fn no_line_when_the_hub_does_not_ask_or_is_an_older_hub_without_the_field() {
    let not_asked = json!({"slots": [ask_slot(0, false, Value::Null)]});
    assert!(view(&not_asked).rows.iter().all(|r| r.fullness.is_none()));
    // Choices present but ask false: still nothing.
    let stale = json!({"slots": [ask_slot(0, false, four())]});
    assert!(view(&stale).rows.iter().all(|r| r.fullness.is_none()));
    // An older hub: neither field.
    let old = json!({"slots": [slot(0, Some(json!({"type": "PLA"})), None, true)]});
    assert!(view(&old).rows[0].fullness.is_none());
    // Asked, but no usable choices: not a line with nothing to tap.
    let bare = json!({"slots": [ask_slot(0, true, json!([{"fraction": 7.0, "label": "Lots"}, {"fraction": 0.5, "label": " "}]))]});
    assert!(view(&bare).rows.iter().all(|r| r.fullness.is_none()));
}

/// The #599 trap: the request the screen sends, in its own camelCase words, decodes with every field. MUTANT: drop the
/// `rename_all` on `FullnessAnswer`, or write it as `snake_case`: "missing field `printer_id`".
#[test]
fn the_fullness_tap_decodes_from_the_apps_own_json() {
    let from_app = json!({"printerId": "u1", "slot": 516, "fraction": 0.75});
    let a: FullnessAnswer = serde_json::from_value(from_app).expect("decodes from the app's words");
    assert_eq!(a, FullnessAnswer { printer_id: "u1".into(), slot: 516, fraction: 0.75 });
    // The snake_case spelling is NOT what the app sends and must not be what is accepted.
    assert!(serde_json::from_value::<FullnessAnswer>(json!({"printer_id": "u1", "slot": 1, "fraction": 1.0})).is_err());
}

/// MUTANT: `fullness_body` passes any number through.
#[test]
fn only_a_fraction_of_a_reel_is_sent() {
    assert_eq!(fullness_body(0.25).unwrap(), json!({"fraction": 0.25}));
    for bad in [0.0, -0.5, 1.5, f64::NAN, f64::INFINITY] {
        assert!(fullness_body(bad).is_err(), "{bad} must not leave this computer");
    }
}

/// `cargo test dump_the_fullness_screens -- --ignored` writes what the Filament card is handed for a U1 with one reel set on the
/// printer's own screen, made by the REAL `filament::view`, for `scripts/render/render-fullness.sh`. Looking, not testing.
#[test]
#[ignore]
fn dump_the_fullness_screens() {
    let out = std::env::var("PP_RENDER_OUT").expect("set PP_RENDER_OUT");
    let counted = reel("r1", "Snapmaker PLA Orange", "active", Some((750.0, 251.7, 50.0)), None);
    let asking = json!({"slots": [
        slot(0, Some(json!({"type": "PLA", "name": "Snapmaker PLA Red"})), Some(reel("r0", "Snapmaker PLA Red", "active", Some((500.0, 167.8, 15.0)), None)), false),
        {"slot": 3, "loaded": {"type": "PLA", "name": "Snapmaker PLA Orange"}, "reel": null, "can_adopt": true, "fullness_ask": true, "fullness_choices": four()},
    ]});
    let after = json!({"slots": [
        slot(0, Some(json!({"type": "PLA", "name": "Snapmaker PLA Red"})), Some(reel("r0", "Snapmaker PLA Red", "active", Some((500.0, 167.8, 15.0)), None)), false),
        slot(3, Some(json!({"type": "PLA", "name": "Snapmaker PLA Orange"})), Some(counted), false),
    ]});
    let dump = json!({ "asking": view(&asking), "after": view(&after) });
    std::fs::write(&out, serde_json::to_string_pretty(&dump).unwrap()).unwrap();
    assert!(std::fs::metadata(&out).unwrap().len() > 100);
}
