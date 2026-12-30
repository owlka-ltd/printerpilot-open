//! A hub key that arrives and is silently thrown away cannot hide here (the twin of `slicing/wire_contract.rs`).
//! serde DROPS an unknown key without a word, so a field of the model report the Mac never reads looks exactly like one
//! that does not exist. This decodes the hub's OWN answers (made by its routes in `make-modelwork-fixture.py`),
//! serialises what the decoder kept, and requires every populated key the hub sent to either survive or sit on `IGNORED`
//! with a reason.

use super::*;
use std::collections::BTreeSet;

const WIRE: &str = include_str!("../../tests/fixtures/modelwork_wire.json");

/// Keys the hub sends and this screen deliberately does not read. Each is a recorded decision.
const IGNORED: &[(&str, &str)] = &[
    // ---- the Library
    ("items[].location", "the hub's own `detail` already says in words whether the file is in the PrinterPilot folder, and that is what is shown"),
    ("items[].updated_at", "the list keeps the hub's own order; no sentence on this screen depends on when a model was added"),
    // ---- the report, in an inspection and in an edit alike
    ("report.unit", "the hub has already converted every size to millimetres; the screen shows those"),
    ("report.source_in_inches", "the hub puts its sentence about inches in `notes`, which are shown word for word"),
    ("report.surface_area_plate_mm2", "no decision on this screen turns on the surface area, and the volume is shown instead"),
    ("report.parts[].surface_area_plate_mm2", "no decision on this screen turns on a part's surface area"),
    ("report.parts[].source_in_inches", "the hub puts its sentence about inches in `notes`, which are shown word for word"),
    // ---- the answer to an inspection or an edit
    ("frame", "this screen always asks for the plate frame, so the note says so (from the report's own frame) without reading this one"),
    ("summary", "the hub's summary opens with the TEMPORARY file name it worked on (base.3mf, out.3mf), which is not a name the customer gave anything; the report it summarises is shown instead"),
    // ---- the new model, in an edit's answer
    ("model.location", "the hub's own `detail` already says in words whether the file is in the PrinterPilot folder"),
    ("model.updated_at", "no sentence on this screen depends on when a model was added"),
    ("model.source_site", "only the hub's own copies carry it; nothing on this screen says where a model came from"),
    // ---- the steps
    ("steps[].region_triangles", "mesh bookkeeping; the sentence says what changed in millimetres and cubic centimetres"),
    ("steps[].dragged_triangles", "mesh bookkeeping; the verb's own warning says it when it matters"),
    ("steps[].removed_triangles", "mesh bookkeeping; the sentence says what was removed in cubic centimetres"),
    ("steps[].added_triangles", "mesh bookkeeping; the sentence says what was removed in cubic centimetres"),
    ("steps[].centre_plate_mm", "the customer typed the centre, so the sentence does not read it back"),
    ("steps[].moved[].index", "the part is named; its number adds nothing to the sentence"),
    ("steps[].moved[].shift_object_mm", "the shift on the plate is the one said; the object-frame shift is the same move before the plate's own scale"),
];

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

/// What the decoder kept of a report, with each part decoded by `WirePart` as `part_row` does.
fn kept_report(raw: &Value) -> Value {
    let r: WireReport = serde_json::from_value(raw.clone()).expect("the hub's own report decodes");
    let mut mine = serde_json::to_value(&r).unwrap();
    mine["parts"] = Value::Array(
        raw["parts"]
            .as_array()
            .unwrap()
            .iter()
            .map(|p| serde_json::to_value(serde_json::from_value::<WirePart>(p.clone()).expect("the hub's own part decodes")).unwrap())
            .collect(),
    );
    mine
}

fn audit() -> (BTreeSet<String>, BTreeSet<String>) {
    let w: Value = serde_json::from_str(WIRE).unwrap();
    let (mut landed, mut seen) = (BTreeSet::new(), BTreeSet::new());
    // the Library
    let lib = &w["library"]["body"];
    let kept: WireLibrary = serde_json::from_value(lib.clone()).unwrap();
    let items: Vec<Value> = kept.items.iter().map(|i| serde_json::to_value(serde_json::from_value::<WireItem>(i.clone()).unwrap()).unwrap()).collect();
    visit(lib, &json!({"items": items}), "", &mut landed, &mut seen);
    // every inspection
    for (_, a) in w["inspect"].as_object().unwrap() {
        let b = &a["body"];
        visit(b, &json!({"report": kept_report(&b["report"])}), "", &mut landed, &mut seen);
    }
    // every saved edit
    for (_, a) in w["edit"].as_object().unwrap() {
        let b = &a["body"];
        let e: WireEdit = serde_json::from_value(b.clone()).unwrap();
        let steps: Vec<Value> = e.steps.iter().map(|s| serde_json::to_value(serde_json::from_value::<WireStep>(s.clone()).unwrap()).unwrap()).collect();
        let model = serde_json::to_value(serde_json::from_value::<WireItem>(e.model.clone().unwrap()).unwrap()).unwrap();
        let mine = json!({"model": model, "steps": steps, "report": kept_report(&b["report"]), "notes": e.notes});
        visit(b, &mine, "", &mut landed, &mut seen);
    }
    (landed, seen)
}

#[test]
fn every_key_the_hub_sends_either_lands_or_is_deliberately_ignored() {
    let (landed, seen) = audit();
    let ignored: BTreeSet<&str> = IGNORED.iter().map(|(k, _)| *k).collect();
    let dropped: Vec<&String> = seen.iter().filter(|k| !landed.contains(*k) && !ignored.contains(k.as_str())).collect();
    assert!(dropped.is_empty(), "the hub sends {dropped:?} and the Models screen reads nothing from it. Read it, or add it to IGNORED with a reason");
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
    assert!(seen.len() > 40, "the hub's fixture has gone sparse: {} populated paths", seen.len());
    for must in [
        "items[].id",
        "items[].name",
        "items[].kind",
        "items[].detail",
        "items[].path",
        "report.file",
        "report.format",
        "report.part_count",
        "report.printing_part_count",
        "report.triangles",
        "report.all_watertight",
        "report.volume_plate_mm3",
        "report.filament_colours",
        "report.colours_used",
        "report.parts[].name",
        "report.parts[].index",
        "report.parts[].bbox_plate_mm",
        "report.parts[].triangles",
        "report.parts[].watertight",
        "report.parts[].open_edges",
        "report.parts[].volume_plate_mm3",
        "report.parts[].colours_used",
        "report.parts[].area_is_approximate",
        "report.slicer_cli_would_refuse",
        "report.warnings",
        "report.notes",
        "steps[].zone_plate_mm",
        "steps[].moved",
        "steps[].volume_removed_plate_mm3",
        "model",
    ] {
        assert!(landed.contains(must), "{must} must land: the contract means nothing without it");
    }
}
