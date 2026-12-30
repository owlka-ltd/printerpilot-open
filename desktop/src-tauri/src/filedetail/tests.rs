//! What the file sheet and "Recent prints" say, asserted on the hub's wire shapes (`map_metadata`, `map_history`,
//! `GET /v1/printers/{id}/prints`).

use super::*;
use serde_json::json;

fn row() -> PrinterFileRow {
    PrinterFileRow { path: "paddle.gcode".into(), name: "paddle.gcode".into(), detail: "4.2 MB".into(), modified_text: "27 May 2025, 14:03".into(), size_bytes: 4_404_019, modified_at: 0.0, layers: None }
}

fn run(print_id: &str, file: &str, started: &str, flags: Value) -> Value {
    json!({"print_id": print_id, "file": file, "started_at": started, "ended_at": "2025-05-27T12:00:00Z", "duration_s": 3600,
           "state": "complete", "frames": 10, "flags": flags, "segments": []})
}

// MUTATION: show a zero as a fact ("0 g") / reorder the table / print the layer height with one decimal -> fails.
#[test]
fn the_facts_are_the_phones_in_the_phones_order_and_a_zero_is_not_a_fact() {
    let meta = json!({"estimated_time_s": 4500, "filament_total_mm": 12500.0, "filament_weight_g": 37.46, "layer_height": 0.2,
                      "object_height": 41.25, "slicer": "OrcaSlicer", "thumbnail_url": null});
    let f = facts(Some(&row()), Some(&meta));
    let got: Vec<(&str, &str)> = f.iter().map(|x| (x.label.as_str(), x.value.as_str())).collect();
    assert_eq!(
        got,
        [
            ("Size", "4.2 MB"),
            ("Modified", "27 May 2025, 14:03"),
            ("Est. time", "1h 15m"),
            ("Filament", "37.5 g (12.5 m)"),
            ("Layer height", "0.20 mm"),
            ("Object height", "41.2 mm"),
            ("Slicer", "OrcaSlicer"),
        ]
    );
    let zeros = json!({"estimated_time_s": 0, "filament_weight_g": 0, "layer_height": null, "object_height": 0.0, "slicer": "  "});
    let f = facts(Some(&row()), Some(&zeros));
    assert_eq!(f.iter().map(|x| x.label.as_str()).collect::<Vec<_>>(), ["Size", "Modified"], "unwritten metadata is absent, never '0 g'");
    assert!(facts(None, None).is_empty(), "no row and no metadata: no table, not a table of blanks");
}

// MUTATION: offer Print while printing / take the delete flag from start.
#[test]
fn print_and_queue_are_offered_only_where_the_file_list_offers_print_and_delete_follows_its_own_capability() {
    let v = |start, del, state| detail_view("u1", "Snapmaker U1", "paddle.gcode", start, del, state, Some(&row()), None);
    assert!(v(true, true, "idle").can_start);
    assert!(!v(true, true, "printing").can_start, "no Start on a printer that is printing");
    assert!(!v(true, true, "paused").can_start);
    assert!(!v(false, true, "idle").can_start, "a printer that does not declare start gets no Print");
    // Mid-print the detail offered only Delete (real-maker check): it still queues, and says why no Print.
    // MUTATION: can_queue = can_start -> red.
    assert!(v(true, true, "printing").can_queue && v(true, true, "paused").can_queue);
    assert!(v(true, true, "printing").busy_note.as_deref().unwrap_or("").contains("busy with a print"));
    assert!(v(true, true, "idle").busy_note.is_none());
    assert!(!v(false, true, "printing").can_queue, "a printer that cannot start never queues");
    assert!(v(true, true, "printing").can_delete, "delete is the printer's own capability; the screen checks it is not the printing file");
    assert!(!v(true, false, "idle").can_delete);
}

// MUTATION: change any of the phone's words.
#[test]
fn the_questions_use_the_phones_words() {
    let v = detail_view("u1", "Snapmaker U1", "folder/paddle.gcode", true, true, "idle", None, None);
    assert_eq!(v.name, "paddle.gcode", "a file with no row in the list is still named, from its path");
    assert_eq!(v.print_button, "Print this file");
    assert_eq!(v.queue_button, "Add to a queue");
    assert_eq!(v.see_model_button, "See the model");
    assert_eq!(v.delete_button, "Delete from Snapmaker U1");
    assert_eq!(v.delete_confirm.title, "Delete paddle.gcode?");
    assert_eq!(
        v.delete_confirm.body,
        "This removes it from the printer's own storage and cannot be undone from here. Any copy on your Mac is not touched."
    );
    assert_eq!((v.delete_confirm.yes.as_str(), v.delete_confirm.no.as_str()), ("Delete from Snapmaker U1", "Keep it"));
}

// MUTATION: compare whole paths instead of the leaf / compare with the extension / drop the sort.
#[test]
fn history_is_this_files_prints_matched_by_name_newest_first() {
    let values = vec![
        run("1", "paddle.gcode", "2025-05-25T10:00:00Z", json!([])),
        run("2", "folder/Paddle.gcode", "2025-05-27T10:00:00Z", json!([{"at": "2025-05-27T10:30:00Z", "kind": "pause", "text": "paused"}])),
        run("3", "shield.gcode", "2025-05-26T10:00:00Z", json!([])),
        run("4", "paddle.gcode", "2025-05-26T10:00:00Z", json!([{"at": "2025-05-26T10:30:00Z", "kind": "error", "text": "Heater fault"}])),
    ];
    let all = jobs::decode_runs(&values, "u1");
    let h = history("paddle.gcode", all.clone(), "Snapmaker U1", jobs::parse_ts("2025-05-28T10:00:00Z").unwrap());
    assert_eq!(h.runs.iter().map(|r| r.row.print_id.as_str()).collect::<Vec<_>>(), ["2", "4", "1"]);
    assert_eq!(h.heading, "Print history (3 prints)");
    assert_eq!(h.nothing, None);
    assert_eq!(h.runs[0].tally.as_deref(), Some("1 pause"));
    assert_eq!(h.runs[1].tally.as_deref(), Some("1 error"));
    assert_eq!(h.runs[2].tally, None);
    assert_eq!(h.runs[0].row.printer_name.as_deref(), Some("Snapmaker U1"));
    // Asked by the PATH of the file, the leaf is what is compared.
    assert_eq!(history("gcodes/paddle.gcode", all, "Snapmaker U1", chrono::Utc::now()).runs.len(), 3);
}

// MUTATION: say nothing / reuse the failure sentence for the empty case.
#[test]
fn no_record_and_could_not_load_are_different_sentences() {
    let h = history("never-printed.gcode", Vec::new(), "Snapmaker U1", chrono::Utc::now());
    assert_eq!((h.heading.as_str(), h.nothing), ("Print history", Some("This hub has no recorded print of this file.")));
    assert!(h.runs.is_empty());
    assert_eq!(heading(1), "Print history");
    assert_eq!(history_failed("The hub is not running."), "This file's print history couldn't be loaded. The hub is not running.");
    assert_ne!(history_failed("x"), NOTHING_RECORDED);
    // A name that reduces to nothing matches nothing, rather than every print whose name also reduces to nothing.
    let blank = jobs::decode_runs(&[run("9", "---.gcode", "2025-05-27T10:00:00Z", json!([]))], "u1");
    assert!(runs_of("---.gcode", blank).is_empty());
}

// MUTATION: skip the sort / lift the cap / drop the lossy decode.
#[test]
fn recent_prints_are_the_newest_twenty_and_one_bad_row_does_not_hide_the_rest() {
    let mut rows: Vec<Value> = (0..25)
        .map(|i| json!({"job_id": format!("j{i}"), "file": format!("part{i}.gcode"), "status": "completed",
                        "started_at": "2025-05-08T00:00:00Z", "ended_at": format!("2025-10-{:02}T01:00:00Z", i + 1), "duration_s": 3600}))
        .collect();
    rows.push(json!({"file": "no-id.gcode", "status": "completed"}));
    rows.push(json!({"job_id": 77, "status": "completed"}));
    let r = recent_jobs(&Value::Array(rows), true, "idle");
    assert_eq!(r.rows.len(), 20);
    assert_eq!(r.rows[0].job_id, "j24", "newest ended first");
    assert_eq!(r.rows[19].job_id, "j5");
    assert!(r.can_reprint);
    assert_eq!(r.heading, "Recent prints");
    assert!(recent_jobs(&json!({"not": "a list"}), true, "idle").rows.is_empty());
}

// MUTATION: map cancelled to bad / change the capitalisation / re-print while printing.
#[test]
fn a_recent_print_says_how_it_ended_in_the_phones_colours_and_asks_before_printing_again() {
    let r = recent_jobs(
        &json!([
            {"job_id": "1", "file": "a.gcode", "status": "completed", "ended_at": "2025-05-27T10:00:00Z", "duration_s": 3660},
            {"job_id": "2", "file": "b.gcode", "status": "cancelled", "ended_at": "2025-05-26T10:00:00Z", "duration_s": 30},
            {"job_id": "3", "file": "folder/c.gcode", "status": "error", "ended_at": "2025-05-25T10:00:00Z", "duration_s": 600},
            {"job_id": "4", "file": "d.gcode", "status": "weird", "duration_s": 5}
        ]),
        true,
        "printing",
    );
    let got: Vec<(&str, &str, &str)> = r.rows.iter().map(|x| (x.status.as_str(), x.tone, x.duration.as_str())).collect();
    assert_eq!(got, [("Completed", "good", "1h 1m"), ("Cancelled", "muted", "<1m"), ("Error", "bad", "10m"), ("Weird", "muted", "<1m")]);
    assert!(r.rows[3].ended.is_none() && r.rows[0].ended.is_some());
    assert!(!r.can_reprint, "no Re-print on a printer that is printing");
    assert_eq!(r.rows[2].file, "folder/c.gcode", "Re-print starts the path the printer recorded");
    assert!(!recent_jobs(&json!([]), false, "idle").can_reprint, "a printer that does not declare start gets no Re-print");
}
