//! A hub key that arrives and is silently thrown away cannot hide here (the twin of
//! `jobs/wire_contract.rs`). serde DROPS an unknown key without a word, so a queue field the Mac never
//! reads looks exactly like one that does not exist. This decodes the hub's OWN answers (made by its
//! `QueueService` in `make-queue-fixture.py`), serialises what the decoder kept, and requires every
//! populated key the hub sent to either survive or sit on `IGNORED` with a reason.

use super::*;
use std::collections::BTreeSet;

const WIRE: &str = include_str!("../../tests/fixtures/queue_wire.json");

/// Keys the hub sends and this screen deliberately does not read. Each is a recorded decision.
const IGNORED: &[(&str, &str)] = &[
    ("entries[].adapt_job", "the phone uses it to open the model behind a queued file; the Mac has no model viewer on this screen"),
    ("entries[].added_at", "the phone's queue row shows no date, so neither does this one"),
    ("entries[].problem.at", "the phone does not say when the last Start failed"),
    ("entries[].transfer.entry_id", "it is the id of the entry the transfer is already attached to"),
    ("entries[].transfer.printer_id", "the sentence names the printer by printer_name"),
    ("entries[].transfer.file_name", "the row already shows the job's own name"),
    ("entries[].transfer.free_bytes", "no phone sentence quotes free space; the hub puts it into reason and fix itself"),
    ("entries[].transfer.preflight.blocked", "read from the 412 a Start is refused with (queue::start_refusal), not from the queue listing, where a stop is shown through the entry's problem"),
    ("entries[].transfer.preflight.headline", "the hub copies the headline into the transfer's reason, which is what is shown"),
    ("entries[].transfer.preflight.stop", "the full stop list rides on the 412 a Start is refused with (queue::start_refusal); the listing carries the first stop's words as the problem"),
    ("entries[].transfer.preflight.look[].check", "the phone shows a finding's sentence only"),
    ("entries[].transfer.preflight.look[].fix", "the phone shows a finding's sentence only"),
    ("entries[].transfer.preflight.look[].severity", "the bucket (look or skipped) already says which it is"),
    ("entries[].transfer.preflight.skipped[].check", "the phone shows a finding's sentence only"),
    ("entries[].transfer.preflight.skipped[].fix", "the phone shows a finding's sentence only"),
    ("entries[].transfer.preflight.skipped[].severity", "the bucket (look or skipped) already says which it is"),
    ("ready[].printer_name", "the hub's message already names the printer"),
    ("ready[].entry_name", "the hub's message already names the job"),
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
    for which in ["listing", "reordered"] {
        let raw = &w[which];
        let snap: WireSnapshot = serde_json::from_value(raw.clone()).expect("the hub's own answer decodes");
        assert_eq!(snap.entries.len(), raw["entries"].as_array().unwrap().len(), "an entry was dropped whole");
        let mine = serde_json::to_value(&snap).unwrap();
        visit(raw, &mine, "", &mut landed, &mut seen);
    }
    (landed, seen)
}

#[test]
fn every_key_the_hub_sends_either_lands_or_is_deliberately_ignored() {
    let (landed, seen) = audit();
    let ignored: BTreeSet<&str> = IGNORED.iter().map(|(k, _)| *k).collect();
    let dropped: Vec<&String> = seen.iter().filter(|k| !landed.contains(*k) && !ignored.contains(k.as_str())).collect();
    assert!(dropped.is_empty(), "the hub sends {dropped:?} and the Queue tab reads nothing from it. Read it, or add it to IGNORED with a reason");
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
    assert!(seen.len() > 25, "the hub's fixture has gone sparse: {} populated paths", seen.len());
    for must in ["entries[].name", "entries[].size_bytes", "entries[].transfer.state", "entries[].problem.reason", "ready[].message", "entries[].transfer.preflight.look[].sentence"] {
        assert!(landed.contains(must), "{must} must land: the contract means nothing without it");
    }
}


// ------------------------------------------------------------------------------------- the named-queues view
// The same audit for `queue_named_wire.json` (the `view` key): a key the hub sends for named queues that the Mac decodes
// and then throws away cannot hide. The listed ones are read by other commands or deliberately not shown.

const NAMED_WIRE: &str = include_str!("../../tests/fixtures/queue_named_wire.json");

const NAMED_IGNORED: &[(&str, &str)] = &[
    ("entries[].added_at", "the queue row shows no date, as on the phone"),
    ("entries[].thumbnail_url", "the picture comes from /v1/queue/{id}/picture, which the hub resolves, never from this address"),
    ("entries[].on_printer", "a file on a printer is described by its target line and its name; the id of the printer is not shown"),
    ("entries[].printer_path", "the path on the printer is the hub's detail; the row shows the file's name"),
    ("entries[].plan.printer_id", "the plan is worded with printer_name"),
    ("entries[].plan.starts_at", "only the finish is shown per job; the start is implied by the one before"),
    ("entries[].plan.colours.printer_id", "the plan is worded with printer_name"),
    ("entries[].plan.colours.warning", "the same sentence is in plan.warnings, which is what is shown, so it is not said twice"),
    ("entries[].plan.colours.rows[].slot", "the swatch pair shows the reel by its colour and name; the slot number is not shown"),
    ("entries[].plan.colours.rows[].match.delta_e", "the hub's band decides whether it fits; the distance is not shown"),
    ("entries[].plan.colours.rows[].match.phrase", "the warning sentence already says it in words"),
    ("entries[].plan.filament", "folded into plan.warnings by the hub, which is what is shown"),
    ("forecast.as_of", "the basis sentence is shown, not the moment it was worked out"),
    ("forecast.queues[].unknown", "the note says in words how many jobs have no time"),
    ("forecast.printers[].entry_ids", "the Printers card shows only what is next"),
    ("forecast.printers[].done_by", "the Printers card shows only what is next"),
    ("forecast.printers[].note", "the Printers card shows only what is next"),
    ("entries[].plan.colours.rows[].loaded.type", "the loaded reel is shown by its colour and name; its material is compared by the hub and spoken in the warning"),
    ("ready[].queue_id", "the card names the queue (queue_name); the id is not shown"),
    ("ready[].printer_name", "the hub's message already names the printer"),
    ("ready[].entry_name", "the hub's message already names the job"),
];

fn audit_named() -> (BTreeSet<String>, BTreeSet<String>) {
    let w: Value = serde_json::from_str(NAMED_WIRE).unwrap();
    let raw = &w["view"];
    let snap: WireSnapshot = serde_json::from_value(raw.clone()).expect("the named view decodes");
    let mine = serde_json::to_value(&snap).unwrap();
    let (mut landed, mut seen) = (BTreeSet::new(), BTreeSet::new());
    visit(raw, &mine, "", &mut landed, &mut seen);
    (landed, seen)
}

#[test]
fn every_key_the_named_view_sends_either_lands_or_is_deliberately_ignored() {
    let (landed, seen) = audit_named();
    let ignored: BTreeSet<&str> = NAMED_IGNORED.iter().map(|(k, _)| *k).collect();
    let dropped: Vec<&String> = seen.iter().filter(|k| !landed.contains(*k) && !ignored.contains(k.as_str())).collect();
    assert!(dropped.is_empty(), "the hub sends {dropped:?} and the Queue tab reads nothing from it. Read it, or add it to NAMED_IGNORED with a reason");
}

#[test]
fn the_named_ignore_list_has_no_stale_entries_and_the_fixture_is_not_vacuous() {
    let (landed, seen) = audit_named();
    let now_read: Vec<&str> = NAMED_IGNORED.iter().map(|(k, _)| *k).filter(|k| landed.contains(*k)).collect();
    assert!(now_read.is_empty(), "{now_read:?} are on NAMED_IGNORED but are now read: remove them");
    let gone: Vec<&str> = NAMED_IGNORED.iter().map(|(k, _)| *k).filter(|k| !seen.contains(*k)).collect();
    assert!(gone.is_empty(), "{gone:?} are on NAMED_IGNORED but the fixture no longer sends them: remove them");
    for (k, why) in NAMED_IGNORED {
        assert!(why.trim().len() > 20, "{k} is ignored without a real reason");
    }
    for must in ["queues", "queues[].name", "queues[].entry_ids", "entries[].queue_id", "entries[].kind", "entries[].startable", "entries[].plan.time_s", "entries[].plan.grams", "forecast.queues[].done_by", "forecast.printers[].next_entry_id", "forecast.basis", "entries[].plan.needs", "ready[].queue_name"] {
        assert!(landed.contains(must), "{must} must land: the named view means nothing without it");
    }
}
