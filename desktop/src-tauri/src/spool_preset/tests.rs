use super::*;
use serde_json::json;

/// No Spoolman, or Spoolman with no spools: nothing is drawn. MUTANT: return an empty list instead of None.
#[test]
fn no_spoolman_or_no_spools_draws_nothing() {
    assert!(list(&json!({"available": false, "spools": []})).is_none());
    assert!(list(&json!({"available": true, "spools": []})).is_none());
    assert!(list(&json!({})).is_none());
    // The hub's word wins even if it listed something: not available means no card.
    assert!(list(&json!({"available": false, "spools": [{"id": 1, "material": "PLA", "make_preset": {"eligible": true}}]})).is_none());
}

/// A spool that already has a preset is offered an update and names it; a hub with a damaged presets file (no `make_preset`)
/// offers nothing and says so.
#[test]
fn an_existing_preset_is_named_and_a_missing_offer_offers_nothing() {
    let l = list(&json!({"available": true, "spools": [
        {"id": 3, "brand": "eSUN", "material": "PETG", "name": null, "colour_hex": "#00ff00", "remaining_g": 100.0,
         "make_preset": {"eligible": true, "preset_id": "p9", "preset_name": "eSUN PETG green (spool #3)"}},
        {"id": 4, "material": "PLA", "archived": true}]})).unwrap();
    assert_eq!(l.spools[0].button.as_deref(), Some(BUTTON_UPDATE));
    assert_eq!(l.spools[0].preset_name.as_deref(), Some("In My presets as \u{201C}eSUN PETG green (spool #3)\u{201D}"));
    assert_eq!(l.spools[0].title, "eSUN PETG");
    assert_eq!(l.spools[0].colour.as_deref(), Some("#00FF00"));
    assert!(l.spools[1].button.is_none() && l.spools[1].why_not.is_some());
    assert!(l.spools[1].subtitle.contains("archived"));
}

/// A refresh says "updated"; the notes are passed on whole. MUTANT: drop the notes or always say "made".
#[test]
fn a_refresh_says_updated_and_keeps_every_note() {
    let m = made(&json!({"preset": {"name": "X"}, "created": false, "notes": ["one", "two"], "set": [], "parent": {"name": "Generic PLA", "matched": "generic"}}), "");
    assert_eq!(m.title, "Preset updated");
    assert_eq!(m.notes, vec!["one".to_string(), "two".to_string()]);
    assert_eq!(m.based_on.as_deref(), Some("Based on OrcaSlicer's \u{201C}Generic PLA\u{201D} (a generic profile of the same material)"));
    assert!(m.where_text.contains("this printer"));
}
