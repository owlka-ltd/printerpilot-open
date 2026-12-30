//! "A wire field that arrives and is silently thrown away" cannot hide here.
//!
//! serde DROPS an unknown key without a word, so a hub field the Mac never decodes looks exactly like a
//! field that does not exist. This test decodes a REAL hub answer with the Mac's own `decode_attempts`
//! and requires every key the hub sent to either LAND on a populated field of `LedgerAttempt` or sit on
//! `IGNORED` below with a reason. It is the Rust twin of the phone's `LedgerWireContractTests.swift`
//! and reads the SAME fixture, `PrinterPilotTests/Fixtures/ledger-attempts-wire.json`, which the hub's
//! own `Ledger` generates (`hub/tests/ledger_wire_fixture.py`) and which a hub test fails on if stale.
//! There is deliberately no second fixture: two copies drift, and the one nobody reads wins.
//!
//! HOW "LANDED" IS MEASURED. The decoded structs derive `Serialize` under `cfg(test)`, so the test
//! serialises what the decoder produced and looks at the struct's own fields. A field that is declared but
//! never assigned reads as null and fails; no hand-kept list of field names is involved. Where a Rust
//! field has a different name from its wire key, `RENAMED` says so.
//!
//! WHY A TEST AND NOT `#[serde(deny_unknown_fields)]`. `deny_unknown_fields` turns every NEW hub key into a
//! decode failure in the shipped app, and `decode_attempts` drops an attempt that fails to decode, so a hub
//! that gained a column would blank the user's job history on every Mac that had not been updated. A failure
//! in CI is the right place for "the hub sent something we do not read". A capture-the-rest map
//! (`#[serde(flatten)] extra`) would keep the value but still not show it, and would sit in memory doing
//! nothing; it answers "was it dropped" with "no" while the screen still never shows it.
//!
//! WHAT IT CANNOT SEE: a field that is decoded and populated and then never READ by any screen (a consumer
//! question; `jobs/tests.rs` covers what the detail view shows), and keys the hub sends on other routes
//! (the print list, printer detail), which have their own fixtures.

use super::*;
use std::collections::BTreeSet;

const FIXTURE: &str = include_str!("../../../../PrinterPilotTests/Fixtures/ledger-attempts-wire.json");

/// Keys the hub sends and the Mac deliberately does not decode. Each is a recorded decision.
const IGNORED: &[(&str, &str)] = &[
    // ---- per-pause figures the summary rows already carry in total ----
    ("pause_log[].ended_at", "when each pause ended; the summary row uses the hub's total `paused_s`, and the timeline marks the resume from the recording"),
    ("pause_log[].duration_s", "how long each pause lasted; the summary row uses the hub's total `paused_s`"),
    ("pause_log[].unwatched_s", "the blind-spot share of each pause; the hub rolls it up into `paused_unwatched_s` and `paused_has_blind_spot`"),
    // ---- the print's own timeline: the Mac takes pauses and gaps from the recording's flags instead ----
    ("events", "pause, hub-restart and unreachable spells inside the print (the whole list, with at/kind/layer/duration/note). Pauses now come through `pause_log`; the rest of the timeline is built from the recording's flags. Decoding them is the way to show a pause with its length"),
    ("restarts", "count of hub restarts during the print; shown nowhere on the Mac"),
    ("unreachable_spells", "count of spells the hub could not see the printer; shown nowhere on the Mac"),
    ("unreachable_s", "seconds the hub could not see the printer; shown nowhere on the Mac"),
    ("wall_s", "wall-clock seconds; the Mac computes duration from started_at/ended_at"),
    ("printing_s", "the printer's own printing seconds; the Mac computes duration from started_at/ended_at"),
    ("printing_s_source", "says whether printing_s is the printer's or derived; goes with printing_s"),
    // ---- how the hub came to know what it knows ----
    ("observed_from", "whether the hub watched the print begin; shown nowhere on the Mac"),
    ("printer_job_id", "the printer's own job id, used by the hub to fold pieces together"),
    ("printer_file", "the file name comes from the recording, which the Jobs screen already has"),
    ("printer_started_at", "the printer's own start time; the Mac uses `started_at`"),
    ("fragments", "ids of earlier pieces of the same print, already folded in by the hub"),
    // ---- identity of the model and file: only meaningful once the CAD/project path opens attempts ----
    ("project_revision", "no screen shows which project revision printed; the hub's CAD path does not open attempts yet"),
    ("model_ref", "no screen links a print to its model; the hub never fills it"),
    ("cad_engine", "no screen shows the CAD engine; the hub does not fill it"),
    ("gcode_sha256", "a content hash for matching files; no screen shows a hash"),
    ("bed_mesh_sha256", "key into the mesh blob; the hub resolves it itself when the Mac asks `/bed-mesh` by attempt id, and `bed_mesh_status` says whether there is one"),
    // ---- corrections ----
    ("supersedes", "the previous version of a corrected row; the Mac shows current rows only"),
    ("superseded_by", "set only on a row that was corrected; the hub's default `attempts` query leaves such rows out, so the Mac never receives one in production. The fixture asks for them (include_superseded) to exercise the key"),
    // ---- nested ----
    ("blessed_tuple.profiles_version", "slicer-profile version; only `orca_version` is shown"),
    ("blessed_tuple.schema_version", "internal schema version; shown nowhere"),
    ("blessed_tuple.intent_map_version", "internal intent-map version; shown nowhere"),
    ("commands[].approval_card_id", "which approval card allowed the command; the Mac shows what was sent, not the card"),
    ("commands[].state_before", "the printer's state when the command was sent; shown nowhere on the Mac"),
    ("eta_predictions[].method", "which estimator made the prediction; the Mac compares predicted finishes and does not name the method"),
];

/// Wire path -> the field name on the Rust struct, where it is not the same string.
const RENAMED: &[(&str, &str)] = &[
    ("blessed_tuple.orca_version", "orca_version"),
    // the Mac keeps only the speed percentage out of a command's `args`
    ("commands[].args", "pct"),
];

fn raw_rows() -> Vec<Value> {
    serde_json::from_str::<Vec<Value>>(FIXTURE).expect("fixture is a JSON array")
}

fn populated(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
        _ => true,
    }
}

fn rust_name<'a>(path: &'a str, key: &'a str) -> &'a str {
    RENAMED.iter().find(|(p, _)| *p == path).map(|(_, r)| *r).unwrap_or(key)
}

/// (landed, seen): every wire path carrying a real value in some row, and the subset whose decoded field is populated.
fn audit() -> (BTreeSet<String>, BTreeSet<String>) {
    let raw = raw_rows();
    let decoded = decode_attempts(&raw);
    assert_eq!(decoded.len(), raw.len(), "decode_attempts silently dropped a whole attempt from the hub's own fixture");
    let (mut landed, mut seen) = (BTreeSet::new(), BTreeSet::new());
    for (r, d) in raw.iter().zip(decoded.iter()) {
        let ser = serde_json::to_value(d).unwrap();
        assert_eq!(r["attempt_id"], ser["attempt_id"], "rows came back in a different order");
        visit(r, &ser, &ser, "", &mut landed, &mut seen);
    }
    (landed, seen)
}

fn visit(raw: &Value, here: &Value, top: &Value, prefix: &str, landed: &mut BTreeSet<String>, seen: &mut BTreeSet<String>) {
    for (k, rv) in raw.as_object().unwrap() {
        if !populated(rv) {
            continue;
        }
        let path = format!("{prefix}{k}");
        if k == "blessed_tuple" {
            // an object flattened onto the top-level struct
            for nk in rv.as_object().unwrap().iter().filter(|(_, v)| populated(v)).map(|(k, _)| k) {
                let np = format!("blessed_tuple.{nk}");
                seen.insert(np.clone());
                if populated(&top[rust_name(&np, nk)]) {
                    landed.insert(np);
                }
            }
            continue;
        }
        if let Some(list) = rv.as_array().filter(|l| l.first().map_or(false, Value::is_object)) {
            let mine = here[rust_name(&path, k)].as_array().cloned().unwrap_or_default();
            seen.insert(path.clone());
            if !mine.is_empty() {
                landed.insert(path.clone());
            }
            // the same names inside the list, e.g. `commands[].at`
            for (re, se) in list.iter().zip(mine.iter()) {
                visit(re, se, top, &format!("{path}[]."), landed, seen);
            }
            continue;
        }
        seen.insert(path.clone());
        if populated(&here[rust_name(&path, k)]) {
            landed.insert(path);
        }
    }
}

/// REVERT: remove a field from `decode_attempts` (or stop assigning it) and this names it.
#[test]
fn every_key_the_hub_sends_either_lands_or_is_deliberately_ignored() {
    let (landed, seen) = audit();
    let ignored: BTreeSet<&str> = IGNORED.iter().map(|(k, _)| *k).collect();
    let dropped: Vec<&String> = seen.iter().filter(|k| !landed.contains(*k) && !ignored.contains(k.as_str())).collect();
    assert!(
        dropped.is_empty(),
        "the hub sends {dropped:?} and the Mac decodes nothing from it. Decode it, or add it to IGNORED with a reason"
    );
}

/// The ignore list must not rot: an entry that now lands, or that the hub no longer sends, is a stale decision.
#[test]
fn the_ignore_list_has_no_stale_entries() {
    let (landed, seen) = audit();
    let now_decoded: Vec<&str> = IGNORED.iter().map(|(k, _)| *k).filter(|k| landed.contains(*k)).collect();
    assert!(now_decoded.is_empty(), "{now_decoded:?} are on IGNORED but the Mac now decodes them: remove them");
    let gone: Vec<&str> = IGNORED.iter().map(|(k, _)| *k).filter(|k| !seen.contains(*k)).collect();
    assert!(gone.is_empty(), "{gone:?} are on IGNORED but the hub no longer sends them: remove them");
    for (k, why) in IGNORED {
        assert!(why.trim().len() > 20, "{k} is ignored without a real reason");
    }
}

/// Guards the guard: if the fixture goes sparse, the checks above mean nothing.
#[test]
fn the_fixture_is_not_vacuous() {
    let (landed, seen) = audit();
    assert!(seen.len() > 60, "the hub's fixture has gone sparse: only {} populated paths", seen.len());
    for must in ["family", "firmware_version", "materials[].spool_id", "blessed_tuple.orca_version", "commands[].at", "intervention_log[].kind"] {
        assert!(landed.contains(must), "{must} must land: the contract is meaningless without it");
    }
}

/// `RENAMED` names real wire paths only: a typo there would map nothing and the key it was meant to rescue would read as dropped.
#[test]
fn every_renamed_path_is_a_real_wire_path() {
    let (_, seen) = audit();
    for (p, _) in RENAMED {
        assert!(seen.contains(*p), "RENAMED names {p}, which the hub does not send");
    }
}
