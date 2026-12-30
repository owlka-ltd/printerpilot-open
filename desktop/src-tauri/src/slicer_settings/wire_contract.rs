//! A hub key that arrives and is silently thrown away cannot hide here (the twin of `slicing/wire_contract.rs`). serde DROPS
//! an unknown key without a word, so a field the Mac never reads looks exactly like one that does not exist. This decodes
//! the hub's OWN answers (made by its routes in `make-slicer-settings-fixture.py`), serialises what the decoder kept, and
//! requires every populated key the hub sent to either survive or sit on an ignore list with a reason.

use super::*;
use std::collections::BTreeSet;

const WIRE: &str = include_str!("../../tests/fixtures/slicer_settings_wire.json");

/// Setting-definition keys the hub sends and the editor deliberately does not read. Each is a recorded decision.
const IGNORED_DEF: &[(&str, &str)] = &[
    ("key", "the setting's key is the name it is filed under in `keys`, which is what is read"),
    ("origin", "says how the hub's generator found the setting; nothing on screen depends on it"),
    ("owner", "the upstream function that declared it; `settable` and `unsettable_class` already carry what it means"),
    ("scope_source", "says whether the scope came from Orca's option lists or a measurement; the scope itself is what is read"),
    ("confidence", "how far the hub trusts its own reading; it gates the phone's assistant, not the customer's hands (`editable`/`readonly` do)"),
    ("confident", "gates only the phone's assistant; a customer may change a setting the hub is less sure of"),
    ("editable", "an older hub's confidence; the customer's by-hand rule is `readonly`, as on the phone"),
    ("nocli", "upstream refuses this on the command line; `settable` already says so"),
    ("notes", "parser caveats for the hub's maintainers, not for the customer"),
];

/// Keys of `GET /v1/slicer/preset` not read here.
const IGNORED_PRESET: &[(&str, &str)] = &[
    ("machine", "a description of the machine preset; the screen already knows the names it asked for"),
    ("process", "a description of the print preset; the screen already knows the names it asked for"),
    ("filament", "a description of the filament preset; the screen already knows the names it asked for"),
];

/// Keys of a SAVED preset, read from the JSON directly (`saved_view`, `use_saved`), so this is a list, not a decoder.
const SAVED_READ: &[&str] = &["id", "name", "note", "machine", "process", "filament", "overrides"];
const SAVED_IGNORED: &[(&str, &str)] = &[
    ("printer", "the list is asked for one printer, so every row is that printer's"),
    ("vendor", "found again from the hub's current presets list when a slice or save needs it, so a stale vendor cannot be sent"),
    ("created_at", "the list is shown in the hub's order (most recently updated first), not by date"),
    ("updated_at", "the list is shown in the hub's order (most recently updated first), not by date"),
];

/// What a slice's job reports about each change; read from the JSON directly (`unapplied_sentences`).
const EFFECT_READ: &[&str] = &["requested", "resolved", "applied"];
const EFFECT_IGNORED: &[(&str, &str)] = &[("preset", "which preset file the change was written into; the customer is told whether it took effect, not where it went")];

fn populated(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
        Value::Bool(b) => *b,
        _ => true,
    }
}

/// Top-level keys of `raw` that are populated, and whether the decoder (`mine`) kept each.
fn keys_of(raw: &Value, mine: &Value, landed: &mut BTreeSet<String>, seen: &mut BTreeSet<String>, prefix: &str) {
    for (k, rv) in raw.as_object().unwrap() {
        if !populated(rv) {
            continue;
        }
        let path = format!("{prefix}{k}");
        seen.insert(path.clone());
        if populated(&mine[k]) {
            landed.insert(path);
        }
    }
}

fn audit_defs() -> (BTreeSet<String>, BTreeSet<String>) {
    let w: Value = serde_json::from_str(WIRE).unwrap();
    let schema: WireSchema = serde_json::from_value(w["schema"].clone()).expect("the hub's own schema decodes");
    let mine = serde_json::to_value(&schema).unwrap();
    let (mut landed, mut seen) = (BTreeSet::new(), BTreeSet::new());
    for (key, raw) in w["schema"]["keys"].as_object().unwrap() {
        keys_of(raw, &mine["keys"][key], &mut landed, &mut seen, "");
    }
    // The schema's own top-level fields: only the tag is read.
    for k in ["orca_tag"] {
        assert!(w["schema"].get(k).is_some(), "{k} is missing from the hub's schema answer");
    }
    (landed, seen)
}

#[test]
fn every_definition_key_the_hub_sends_either_lands_or_is_deliberately_ignored() {
    let (landed, seen) = audit_defs();
    let ignored: BTreeSet<&str> = IGNORED_DEF.iter().map(|(k, _)| *k).collect();
    let dropped: Vec<&String> = seen.iter().filter(|k| !landed.contains(*k) && !ignored.contains(k.as_str())).collect();
    assert!(dropped.is_empty(), "the hub sends {dropped:?} for a setting and the editor reads nothing from it. Read it, or add it to IGNORED_DEF with a reason");
}

#[test]
fn the_definition_ignore_list_has_no_stale_entries() {
    let (landed, seen) = audit_defs();
    let now_read: Vec<&str> = IGNORED_DEF.iter().map(|(k, _)| *k).filter(|k| landed.contains(*k)).collect();
    assert!(now_read.is_empty(), "{now_read:?} are on IGNORED_DEF but are now read: remove them");
    let gone: Vec<&str> = IGNORED_DEF.iter().map(|(k, _)| *k).filter(|k| !seen.contains(*k)).collect();
    assert!(gone.is_empty(), "{gone:?} are on IGNORED_DEF but the hub no longer sends them: remove them");
    for (k, why) in IGNORED_DEF.iter().chain(IGNORED_PRESET).chain(SAVED_IGNORED).chain(EFFECT_IGNORED) {
        assert!(why.trim().len() > 20, "{k} is ignored without a real reason");
    }
}

#[test]
fn the_definition_fixture_is_not_vacuous_and_the_fields_the_editor_depends_on_land() {
    let (landed, seen) = audit_defs();
    assert!(seen.len() >= 20, "the hub's fixture has gone sparse: {} populated fields", seen.len());
    for must in [
        "type", "label", "category", "level", "min", "max", "enum_values", "enum_labels", "sidetext", "unit", "page", "group",
        "ui_order", "group_title", "multiline", "nullable", "scope", "settable", "unsettable_class", "reasons",
    ] {
        assert!(landed.contains(must), "{must} must land: the editor means nothing without it");
    }
}

#[test]
fn every_preset_key_the_hub_sends_either_lands_or_is_deliberately_ignored() {
    let w: Value = serde_json::from_str(WIRE).unwrap();
    let p: WirePreset = serde_json::from_value(w["preset"].clone()).expect("the hub's own preset decodes");
    let mine = serde_json::to_value(&p).unwrap();
    let (mut landed, mut seen) = (BTreeSet::new(), BTreeSet::new());
    keys_of(&w["preset"], &mine, &mut landed, &mut seen, "");
    let ignored: BTreeSet<&str> = IGNORED_PRESET.iter().map(|(k, _)| *k).collect();
    let dropped: Vec<&String> = seen.iter().filter(|k| !landed.contains(*k) && !ignored.contains(k.as_str())).collect();
    assert!(dropped.is_empty(), "the hub sends {dropped:?} and the editor reads nothing from it");
    let stale: Vec<&str> = IGNORED_PRESET.iter().map(|(k, _)| *k).filter(|k| landed.contains(*k) || !seen.contains(*k)).collect();
    assert!(stale.is_empty(), "{stale:?} on IGNORED_PRESET are now read, or no longer sent");
    for must in ["values", "defaults", "source"] {
        assert!(landed.contains(must), "{must} must land");
    }
    // A hub that could not ask Orca says why: that key must also land, or the banner has no words.
    let mut failed = w["preset"].clone();
    failed.as_object_mut().unwrap().remove("defaults");
    failed["defaults_error"] = json!("because");
    let p: WirePreset = serde_json::from_value(failed).unwrap();
    assert_eq!(p.defaults_error.as_deref(), Some("because"));
}

fn audit_list(name: &str, items: &[&Value], read: &[&str], ignored: &[(&str, &str)]) {
    let ignored: BTreeSet<&str> = ignored.iter().map(|(k, _)| *k).collect();
    let mut seen = BTreeSet::new();
    for v in items {
        for (k, x) in v.as_object().unwrap() {
            if populated(x) {
                seen.insert(k.clone());
            }
        }
    }
    let dropped: Vec<&String> = seen.iter().filter(|k| !read.contains(&k.as_str()) && !ignored.contains(k.as_str())).collect();
    assert!(dropped.is_empty(), "the hub sends {dropped:?} for {name} and nothing reads it. Read it, or ignore it with a reason");
    let stale: Vec<&&str> = ignored.iter().filter(|k| !seen.contains(**k) || read.contains(*k)).collect();
    assert!(stale.is_empty(), "{stale:?} are ignored for {name} but are read or no longer sent");
    for must in read.iter().filter(|k| **k != "note") {
        assert!(seen.contains(*must), "{must} is read for {name} but the hub's fixture never sends it");
    }
}

#[test]
fn a_saved_preset_and_a_change_report_have_no_unread_keys() {
    let w: Value = serde_json::from_str(WIRE).unwrap();
    let list: Vec<&Value> = w["my_list"]["body"]["presets"].as_array().unwrap().iter().collect();
    let created = &w["my_created"]["body"];
    let mut items = list;
    items.push(created);
    audit_list("a saved preset", &items, SAVED_READ, SAVED_IGNORED);
    let effects: Vec<&Value> = w["slice_job"]["result"]["override_effects"].as_object().unwrap().values().collect();
    audit_list("a change report", &effects, EFFECT_READ, EFFECT_IGNORED);
}
