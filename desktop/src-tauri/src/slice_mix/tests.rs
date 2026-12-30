use super::*;
use serde_json::json;

fn held() -> Held {
    let mut h = Held::default();
    h.sync("/m.3mf", "u1");
    h.set_loaded(Some(loaded_of(&json!({"slots": [
        {"slot": 1, "loaded": {"type": "PLA", "name": "Generic PLA", "colour_hex": "#000000"}},
        {"slot": 0, "loaded": {"type": "PLA", "name": "Generic PLA", "colour_hex": "#ffffff"}},
        {"slot": 2, "loaded": {"type": "PLA", "colour_hex": "#FF0000"}},
        {"slot": 3, "loaded": null}]}))));
    h
}

/// Slots are numbered from 1 in SLOT order (head 1 first), whatever order the hub listed them; an empty slot keeps its number.
#[test]
fn filaments_are_numbered_in_slot_order_and_an_empty_slot_keeps_its_place() {
    let h = held();
    let v = h.view();
    assert_eq!(v.filaments.iter().map(|f| (f.number, f.colour.clone())).collect::<Vec<_>>(), vec![
        (1, Some("#FFFFFF".to_string())),
        (2, Some("#000000".to_string())),
        (3, Some("#FF0000".to_string())),
        (4, None),
    ]);
    assert!(v.filaments[3].disabled.is_some());
}

/// THE BAND: every share 10..=90 and the total 100, whichever slider moved. MUTANT: drop a clamp or the total fix.
#[test]
fn shares_stay_in_the_band_and_add_to_a_hundred() {
    let mut s = vec![50.0, 50.0];
    set_share(&mut s, 0, 97.0);
    assert_eq!(s, vec![90.0, 10.0]);
    set_share(&mut s, 0, 3.0);
    assert_eq!(s, vec![10.0, 90.0]);
    let mut t = vec![34.0, 33.0, 33.0];
    set_share(&mut t, 0, 95.0);
    assert_eq!(t, vec![80.0, 10.0, 10.0]);
    set_share(&mut t, 1, 50.0);
    assert!(t.iter().all(|x| (10.0..=90.0).contains(x)), "{t:?}");
    assert_eq!(t.iter().sum::<f64>(), 100.0);
    assert_eq!(fit_shares(&[3.0, 2.0]), vec![60.0, 40.0]);
    assert_eq!(fit_shares(&[99.0, 1.0]), vec![90.0, 10.0]);
}

/// The wire: one mix, the shares as sent, a gradient as two first-share ends with fine layers on, objects as `{object}`.
/// MUTANT: send the gradient without fine layers, or `apply_to` as bare ids.
#[test]
fn the_request_is_the_hubs_mix_shape() {
    let mut h = held();
    assert_eq!(h.request().unwrap(), None, "no mix, no key");
    h.change(&Change::On);
    let r = h.request().unwrap().unwrap();
    let (m, n) = (r.mix, r.filaments);
    assert_eq!(n, 4);
    assert_eq!(r.trays, None, "no trays on a printer that does not slice per tray");
    assert_eq!(m, json!([{"components": [1, 2], "ratio": [50.0, 50.0], "gradient": null, "fine_layers": false, "apply_to": "model"}]));
    assert_eq!(h.change(&Change::Gradient { on: true }).as_deref(), Some(GRADIENT_FINE));
    h.change(&Change::GradientEnd { end: "to".into(), value: 5.0 });
    h.change(&Change::Object { id: json!(7), on: true });
    let m = h.request().unwrap().unwrap().mix;
    assert_eq!(m[0]["gradient"], json!({"from": [90.0, 10.0], "to": [10.0, 90.0]}));
    assert_eq!(m[0]["fine_layers"], json!(true));
    assert_eq!(m[0]["apply_to"], json!([{"object": 7}]));
    // Fine layers cannot be switched off under a gradient.
    assert_eq!(h.change(&Change::FineLayers { on: false }).as_deref(), Some(GRADIENT_FINE));
    h.change(&Change::Object { id: json!(7), on: false });
    assert_eq!(h.request().unwrap_err(), CHOOSE_OBJECTS);
    h.change(&Change::WholeModel);
    assert!(h.request().is_ok());
}

/// Three at most, one material, a gradient of two: refused in words, the mix unchanged. A third filament ends a gradient.
#[test]
fn three_at_most_and_a_third_filament_ends_a_gradient() {
    let mut h = held();
    h.change(&Change::On);
    h.change(&Change::Gradient { on: true });
    let note = h.change(&Change::Filament { number: 3 }).unwrap();
    assert!(note.contains(GRADIENT_TWO));
    assert!(h.view().gradient.is_none());
    assert_eq!(h.view().shares.iter().map(|s| s.value).collect::<Vec<_>>(), vec![34.0, 33.0, 33.0]);
    assert_eq!(h.change(&Change::Filament { number: 4 }).as_deref(), Some("That filament is not loaded, so it cannot be mixed."));
    assert_eq!(h.change(&Change::Gradient { on: true }).as_deref(), Some(GRADIENT_TWO));
    h.change(&Change::Filament { number: 1 });
    h.change(&Change::Filament { number: 2 });
    assert_eq!(h.request().unwrap_err(), CHOOSE_TWO);
}

/// A mix for one file is never carried to another, or to another printer. MUTANT: drop the check in `sync`.
#[test]
fn another_file_or_printer_clears_the_mix() {
    let mut h = held();
    h.change(&Change::On);
    assert!(!h.sync("/m.3mf", "u1"));
    assert!(h.is_on());
    assert!(h.sync("/m.3mf", "sv08"));
    assert!(!h.is_on());
}

/// With fewer than two coloured filaments the card says why instead of offering a switch. MUTANT: allow On anyway.
#[test]
fn fewer_than_two_loaded_filaments_cannot_be_mixed() {
    let mut h = Held::default();
    h.sync("/m", "p");
    h.set_loaded(Some(loaded_of(&json!({"slots": [{"slot": 0, "loaded": {"type": "PLA", "colour_hex": "#123456"}}]}))));
    assert_eq!(h.view().unavailable.as_deref(), Some(NOT_ENOUGH));
    assert_eq!(h.change(&Change::On).as_deref(), Some(NOT_ENOUGH));
    let mut none = Held::default();
    none.set_loaded(None);
    assert_eq!(none.view().unavailable.as_deref(), Some(NO_FILAMENT_ROUTE));
}

/// No mix, the body is untouched; a mix makes the filament a list of one per slot and adds `mix_compare`.
#[test]
fn attach_changes_nothing_without_a_mix() {
    let body = json!({"model_path": "/m", "filament": "PLA"});
    assert_eq!(attach(body.clone(), None), body);
    let b = attach(body, Some(MixRequest { mix: json!([{}]), filaments: 3, trays: None }));
    assert_eq!(b["filament"], json!(["PLA", "PLA", "PLA"]));
    assert_eq!(b["mix_compare"], json!(true));
}

/// AFTER THE SLICE: the predicted colour and what the finished file says, from the hub's own fields.
/// MUTANT: drop `actual.sentences`, or the extra tool changes line.
#[test]
fn the_report_shows_the_prediction_and_what_mixing_really_added() {
    let r = report(Some(&json!({
        "slots": [{"slot": 5, "components": [1, 2], "ratio": [65, 35], "printed_ratio": [67, 33], "predicted_colour": "#bcbcbc"}],
        "notes": ["Whole layers print 65:35 as 2:1."],
        "actual": {"sentences": ["Orca changed tools 12 times."], "extra_tool_changes": 12, "extra_time_s": 360, "estimate_error": {"tool_changes": 6}}
    })))
    .unwrap();
    assert_eq!(r.swatches, vec![MixSwatch { colour: "#BCBCBC".into(), label: "Filaments 1 + 2 at 67:33".into() }]);
    assert_eq!(r.lines, vec![
        "Orca changed tools 12 times.".to_string(),
        "Against the same slice without mixing: 12 more tool changes and 6m more time.".to_string(),
        "The estimate before slicing was 6 tool changes too high.".to_string(),
        "Whole layers print 65:35 as 2:1.".to_string(),
    ]);
    assert!(report(None).is_none());
    assert!(report(Some(&json!({}))).is_none());
}

/// The live check reads the chosen estimate (whole or fine layers) and the hub's printed-ratio note.
#[test]
fn the_check_reads_the_chosen_estimate_and_the_printed_note() {
    let est = json!({"per_mix": [{"chosen": "fine_layers", "whole_layers": {"sentence": "W"}, "fine_layers": {"sentence": "F"}}], "notes": ["n"], "slicing_note": "s"});
    let c = check_view(Some(&json!({"preview": {"predicted": "#aabbcc", "note_printed": "P"}})), Some(&est), false, None);
    assert_eq!(c.predicted.as_deref(), Some("#AABBCC"));
    assert_eq!(c.predicted_note.as_deref(), Some("P"));
    assert_eq!(c.estimate.as_deref(), Some("F"));
    assert_eq!(c.estimate_notes, vec!["n".to_string(), "s".to_string()]);
}

/// THE SWATCH FOLLOWS THE SLIDER, in the hub's arithmetic: linear-light averaging (black + white 50:50 is #BCBCBC), worked out
/// on every change with no hub call, and none at all (never a made-up grey) when a colour is unknown.
/// MUTANT: average in sRGB (gives #808080), or skip the recomputation on a share change.
#[test]
fn the_predicted_swatch_is_linear_light_and_moves_with_the_ratio() {
    assert_eq!(mix_colour(&["#000000".into(), "#FFFFFF".into()], &[50.0, 50.0]).as_deref(), Some("#BCBCBC"));
    let mut h = held();
    h.change(&Change::On);
    let v = h.view();
    assert_eq!(v.predicted_local.as_deref(), Some("#BCBCBC"), "slots 1 and 2 are white and black");
    assert!(v.predicted_missing.is_none());
    assert_eq!(v.shares[0].label, "Head 1 \u{00B7} Generic PLA");
    assert_eq!(v.filaments[1].colour_text, "#000000");
    h.change(&Change::Share { index: 0, value: 80.0 });
    let lighter = h.view().predicted_local.unwrap();
    assert!(lighter.as_str() > "#BCBCBC", "{lighter} is lighter with more white");
    h.change(&Change::Gradient { on: true });
    let g = h.view().predicted_gradient.unwrap();
    assert_ne!(g.bottom, g.top);
}

// ------------------------------------------------------------------------------------- the Bambu Lab H3C

/// The H3C's `/trays` answer: CMYKW on the AMS 3H rack (slots 1-5), an empty-coloured tray, and a tray with no PrintTool.
fn h3c_trays() -> serde_json::Value {
    json!({"printer": "h3c", "trays": [
        {"slot": 5, "type": "PLA", "name": "PLA Basic", "colour_hex": "#FFFFFF", "tool": 1, "mapping_id": 4, "label": "AMS 1, slot 5"},
        {"slot": 1, "type": "PLA", "name": "PLA Basic", "colour_hex": "#00AEEF", "tool": 0, "mapping_id": 0, "label": "AMS 1, slot 1"},
        {"slot": 2, "type": "PLA", "name": "PLA Basic", "colour_hex": "#EC008C", "tool": 0, "mapping_id": 1, "label": "AMS 1, slot 2"},
        {"slot": 3, "type": "PLA", "name": "PLA Basic", "colour_hex": "#FFF200", "tool": 1, "mapping_id": 2, "label": "AMS 1, slot 3"},
        {"slot": 4, "type": "PLA", "name": "PLA Basic", "colour_hex": "#000000", "tool": 1, "mapping_id": 3, "label": "AMS 1, slot 4"},
        {"slot": 6, "type": "PLA", "colour_hex": null, "tool": 1, "mapping_id": 5},
        {"slot": 7, "type": "PLA", "colour_hex": "#123456", "mapping_id": 6}
    ]})
}

fn h3c(model: &str) -> Held {
    let mut h = Held::default();
    h.sync(model, "h3c");
    h.set_by_tray(true);
    h.set_loaded(Some(loaded_of_trays(&h3c_trays())));
    h
}

/// THE FILAMENTS ARE THE TRAYS: every tray with a colour and a known PrintTool, in SLOT order, numbered from 1, named by the
/// hub's label. MUTANT: keep the hub's order, keep the colourless tray or the one with no tool -> the numbering moves.
#[test]
fn on_the_h3c_the_filaments_are_the_coloured_trays_in_slot_order() {
    let l = loaded_of_trays(&h3c_trays());
    assert_eq!(l.iter().map(|x| (x.number, x.tray.unwrap())).collect::<Vec<_>>(), vec![(1, 1), (2, 2), (3, 3), (4, 4), (5, 5)]);
    assert_eq!(l[0].colour.as_deref(), Some("#00AEEF"));
    let v = h3c("/bust.3mf").view();
    assert_eq!(v.badge, BADGE_BAMBU);
    assert_eq!(v.filaments[0].label, "AMS 1, slot 1 \u{00B7} PLA Basic");
    assert!(v.fine_note.contains("Bambu Studio") && !v.fine_note.contains("OrcaSlicer"), "{}", v.fine_note);
}

/// THE MIXED SLICE SENDS EVERY TRAY, and the components number into that list; `filament` is left to the hub.
/// MUTANT: send the window's one tray, number components by tray slot, or grow `filament` -> red.
#[test]
fn an_h3c_mix_sends_every_tray_and_numbers_into_them() {
    let mut h = h3c("/bust.3mf");
    h.change(&Change::On);
    h.change(&Change::Use { components: vec![2, 5], ratio: vec![30.0, 70.0] });
    let r = h.request().unwrap().unwrap();
    assert_eq!(r.trays, Some(vec![1, 2, 3, 4, 5]));
    assert_eq!(r.filaments, 5);
    assert_eq!(r.mix[0]["components"], json!([2, 5]));
    let body = json!({"model_path": "/bust.3mf", "printer": "h3c", "filament": "Bambu PLA Basic @BBL H2C", "trays": [3]});
    let b = attach(body, Some(r));
    assert_eq!(b["trays"], json!([1, 2, 3, 4, 5]), "every loaded tray replaces the one the Trays section chose");
    assert_eq!(b["filament"], json!("Bambu PLA Basic @BBL H2C"), "the hub picks each tray's profile; no list is grown");
    assert_eq!(b["mix_compare"], json!(true));
    let s = h.view().summary.unwrap();
    assert!(s.starts_with("Mixing AMS 1, slot 2 30%, AMS 1, slot 5 70%, on the whole model."), "{s}");
    assert!(s.ends_with(ALL_TRAYS_GO), "{s}");
}

/// A LOOSE MODEL ON THE H3C takes one whole-model mix (the hub's 422 otherwise): chosen objects are refused in words; a 3MF
/// project may still pick objects. MUTANT: drop `whole_model_only` -> an STL reaches the hub with `apply_to` objects.
#[test]
fn a_loose_model_on_the_h3c_is_mixed_whole() {
    let mut h = h3c("/bust.STL");
    h.change(&Change::On);
    assert!(h.view().whole_model_only);
    assert_eq!(h.change(&Change::ChosenObjects).as_deref(), Some(WHOLE_MODEL_ONLY));
    assert_eq!(h.change(&Change::Object { id: json!(1), on: true }).as_deref(), Some(WHOLE_MODEL_ONLY));
    assert!(h.view().whole_model);
    assert_eq!(h.request().unwrap().unwrap().mix[0]["apply_to"], json!("model"));
    let mut p = h3c("/bust.3mf");
    p.change(&Change::On);
    assert!(!p.view().whole_model_only);
    assert!(p.change(&Change::Object { id: json!(1), on: true }).is_none());
    assert_eq!(p.request().unwrap().unwrap().mix[0]["apply_to"], json!([{"object": 1}]));
}

/// Fewer than two coloured trays: said in words, nothing to switch on.
#[test]
fn an_h3c_with_one_coloured_tray_cannot_mix() {
    let mut h = Held::default();
    h.sync("/m.3mf", "h3c");
    h.set_by_tray(true);
    h.set_loaded(Some(loaded_of_trays(&json!({"trays": [{"slot": 1, "colour_hex": "#FFFFFF", "tool": 0}]}))));
    assert_eq!(h.view().unavailable.as_deref(), Some(NO_TRAYS_TO_MIX));
}

/// SUGGEST CARRIES THE PRINTER, and Bambu's measured recipes are shown with the hub's basis; recipes name trays.
/// MUTANT: drop `printer` from the match body, or drop `basis` -> red.
#[test]
fn suggestions_on_the_h3c_ask_for_the_printer_and_show_bambus_basis() {
    let h = h3c("/bust.3mf");
    let b = h.match_body("#8E7CC3");
    assert_eq!(b["printer"], json!("h3c"));
    assert_eq!(b["filaments"].as_array().unwrap().len(), 5);
    let v = json!({"source": "bambu_recipes", "basis": "These are Bambu's own measured colour recipes for CMYKW PLA.",
        "note": "Bambu measured these with fine layers on.",
        "suggestions": [{"components": [1, 2], "ratio": [40, 60], "predicted": "#7f5fa0", "source": "bambu_recipes",
            "recipe": {"mode": "CMYKW", "material": "PLA", "colours": ["#00AEEF", "#EC008C"], "measured": "#7F5FA0"},
            "reel_difference": [0.0, 0.0], "sentence": "Bambu measured this mix as #7F5FA0."}]});
    let m = match_view("#8E7CC3", &v, &h);
    assert!(m.measured);
    assert_eq!(m.basis.as_deref(), Some("These are Bambu's own measured colour recipes for CMYKW PLA."));
    assert_eq!(m.note.as_deref(), Some("Bambu measured these with fine layers on."));
    assert_eq!(m.suggestions[0].recipe, "AMS 1, slot 1 40% + AMS 1, slot 2 60%");
    assert_eq!(m.suggestions[0].predicted.as_deref(), Some("#7F5FA0"));
    // Another printer: no printer key when none is held, and no basis from a hub that sends no source.
    let plain = match_view("#8E7CC3", &json!({"suggestions": []}), &held());
    assert!(plain.basis.is_none() && !plain.measured);
}
