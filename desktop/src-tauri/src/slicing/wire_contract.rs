//! A hub key that arrives and is silently thrown away cannot hide here (the twin of `queue/wire_contract.rs`).
//! serde DROPS an unknown key without a word, so a slicer field the Mac never reads looks exactly like one that does
//! not exist. This decodes the hub's OWN answers (made by its routes in `make-slicing-fixture.py`), serialises what
//! the decoder kept, and requires every populated key the hub sent to either survive or sit on `IGNORED` with a reason.

use super::*;
use std::collections::BTreeSet;

const WIRE: &str = include_str!("../../tests/fixtures/slicing_wire.json");

/// Keys the hub sends and this screen deliberately does not read. Each is a recorded decision.
const IGNORED: &[(&str, &str)] = &[
    // ---- presets
    ("matched_models[].model", "only whether the list is empty is read: empty is how the hub says Orca ships no profile for this printer"),
    ("matched_models[].vendor", "only whether the list is empty is read: empty is how the hub says Orca ships no profile for this printer"),
    ("machine[].nozzle_diameter", "the nozzle is named by the machine's own name and its printer_variant; this field is null for some profiles"),
    ("printer", "the printer id is already known: it is what this screen asked about"),
    // ---- jobs
    ("progress.stage", "the phone shows the hub's message and percentage, never the stage word"),
    ("request.filament", "the screen already knows what it asked for"),
    ("request.machine", "the screen already knows what it asked for"),
    ("request.model", "the screen already knows what it asked for"),
    ("request.process", "the screen already knows what it asked for"),
    ("result.duration_s", "the phone shows elapsed time from the job's progress, not Orca's own timer"),
    ("result.exit_code", "the phone shows the exit code from the typed error, which carries it"),
    ("result.resolved_setting_count", "the phone does not show it"),
    ("result.error.kind", "the phone reads the kind only to name a setting from the settings list, which this screen does not fetch"),
];

fn populated(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
        _ => true,
    }
}

fn visit(raw: &Value, mine: &Value, prefix: &str, landed: &mut BTreeSet<String>, seen: &mut BTreeSet<String>) {
    for (k, rv) in raw.as_object().unwrap() {
        if !populated(rv) {
            continue;
        }
        let path = format!("{prefix}{k}");
        seen.insert(path.clone());
        let mv = &mine[k];
        if let Some(list) = rv.as_array().filter(|l| l.first().map_or(false, Value::is_object)) {
            let kept = mv.as_array().cloned().unwrap_or_default();
            if !kept.is_empty() {
                landed.insert(path.clone());
            }
            for (r, m) in list.iter().zip(kept.iter()) {
                visit(r, m, &format!("{path}[]."), landed, seen);
            }
        } else if rv.is_object() {
            if mv.is_object() {
                landed.insert(path.clone());
                visit(rv, mv, &format!("{path}."), landed, seen);
            }
        } else if populated(mv) {
            landed.insert(path);
        }
    }
}

fn audit() -> (BTreeSet<String>, BTreeSet<String>) {
    let w: Value = serde_json::from_str(WIRE).unwrap();
    let (mut landed, mut seen) = (BTreeSet::new(), BTreeSet::new());
    for (_, raw) in w["presets"].as_object().unwrap() {
        let p: WirePresets = serde_json::from_value(raw.clone()).expect("the hub's own presets decode");
        let mine = serde_json::to_value(&p).unwrap();
        visit(raw, &mine, "", &mut landed, &mut seen);
    }
    for (name, raw) in w["jobs"].as_object().unwrap() {
        let j: WireJob = serde_json::from_value(raw.clone()).unwrap_or_else(|e| panic!("{name} decodes: {e}"));
        let mine = serde_json::to_value(&j).unwrap();
        visit(raw, &mine, "", &mut landed, &mut seen);
    }
    (landed, seen)
}

#[test]
fn every_key_the_hub_sends_either_lands_or_is_deliberately_ignored() {
    let (landed, seen) = audit();
    let ignored: BTreeSet<&str> = IGNORED.iter().map(|(k, _)| *k).collect();
    let dropped: Vec<&String> = seen.iter().filter(|k| !landed.contains(*k) && !ignored.contains(k.as_str())).collect();
    assert!(dropped.is_empty(), "the hub sends {dropped:?} and the slice screen reads nothing from it. Read it, or add it to IGNORED with a reason");
}

#[test]
fn the_ignore_list_has_no_stale_entries() {
    let (landed, seen) = audit();
    let now_read: Vec<&str> = IGNORED.iter().map(|(k, _)| *k).filter(|k| landed.contains(*k)).collect();
    assert!(now_read.is_empty(), "{now_read:?} are on IGNORED but are now read: remove them");
    let gone: Vec<&str> = IGNORED.iter().map(|(k, _)| *k).filter(|k| !seen.contains(*k)).collect();
    assert!(gone.is_empty(), "{gone:?} are on IGNORED but the hub no longer sends them: remove them");
    for (k, why) in IGNORED {
        assert!(why.trim().len() > 20, "{k} is ignored without a real reason");
    }
}

#[test]
fn the_fixture_is_not_vacuous() {
    let (landed, seen) = audit();
    assert!(seen.len() > 30, "the hub's fixture has gone sparse: {} populated paths", seen.len());
    for must in [
        "machine[].name",
        "process[].compatible",
        "filament[].name",
        "state",
        "progress.percent",
        "result.predicted_time_s",
        "result.gcode_path",
        "result.error.message",
        "result.error.recognised",
        "result.error.stderr",
        "result.plate_count",
        "warnings",
    ] {
        assert!(landed.contains(must), "{must} must land: the contract means nothing without it");
    }
}
