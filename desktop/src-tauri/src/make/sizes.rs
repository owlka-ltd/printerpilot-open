//! SIZE VS HOW MANY FIT. The Mac mirror of the phone's sheet.
//!
//! Both hub routes are READ-ONLY: `POST /v1/adapt/size-table` counts how many fit at each size (the same packer as
//! `/v1/adapt/fits`), and `POST /v1/adapt/size-estimate` starts, then reports on, a background slice of ONE piece on the hub
//! for time and weight. Nothing is sent to a printer and nothing is kept from the slices.
//!
//! This file writes the two bodies and decodes the two answers, in the hub's own words. The joining of counts with
//! estimates, the sweet spots and the way a time or weight is said live in `desktop/src/sizeTableLogic.ts`, where they are
//! pinned by tests beside the screen that draws them.

use serde::Serialize;
use serde_json::{json, Value};

fn text(v: &Value, k: &str) -> Option<String> {
    v.get(k).and_then(Value::as_str).map(str::trim).filter(|t| !t.is_empty()).map(str::to_string)
}
fn num(v: &Value, k: &str) -> Option<f64> {
    v.get(k).and_then(Value::as_f64)
}

/// `POST /v1/adapt/size-table`: which model, which printer, which sizes (factors of the file's own), and the size now.
pub fn table_body(path: &str, printer: &str, scales: &[f64], scale: f64) -> Value {
    json!({ "path": path, "printer": printer, "scales": scales, "scale": scale })
}

/// `POST /v1/adapt/size-estimate`. Asking again with the same body is how the answer is waited for.
pub fn estimate_body(path: &str, printer: &str, scale: f64, scales: &[f64]) -> Value {
    json!({ "path": path, "printer": printer, "scale": scale, "scales": scales })
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CountRow {
    pub scale: f64,
    pub fits: u32,
    /// The model's largest dimension at this size, mm.
    pub largest_mm: Option<f64>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TableView {
    pub rows: Vec<CountRow>,
    /// The hub's one-line headline for the sizes it was asked about. Empty when it gave none.
    pub insight: Option<String>,
    /// The hub's own sentence when it could not count (unreadable file, several plates, unknown plate size).
    pub problem: Option<String>,
    /// An older hub with no such route: the screen shows nothing at all.
    pub hidden: bool,
}

/// What `/v1/adapt/size-table` said. 2xx: the rows. A 404 with no `reason`: an older hub, nothing shown. Any other refusal
/// is the hub's sentence about THIS file or printer.
pub fn read_table(status: u16, v: &Value) -> TableView {
    if (200..300).contains(&status) {
        let rows = v
            .get("rows")
            .and_then(Value::as_array)
            .map(|a| {
                a.iter()
                    .filter_map(|r| Some(CountRow { scale: num(r, "scale")?, fits: num(r, "fits")?.max(0.0) as u32, largest_mm: num(r, "largest_mm") }))
                    .collect()
            })
            .unwrap_or_default();
        // No rows and a reason: the hub does not know this printer's plate. Said as written, never as an empty table.
        let reason = text(v, "reason");
        return TableView { rows, insight: text(v, "insight"), problem: reason, hidden: false };
    }
    let reason = text(v, "reason");
    if status == 404 && reason.is_none() {
        return TableView { rows: vec![], insight: None, problem: None, hidden: true };
    }
    let words = [reason.unwrap_or_else(|| crate::hub::unsaid(status).to_string()), text(v, "fix").unwrap_or_default()]
        .into_iter()
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ");
    TableView { rows: vec![], insight: None, problem: Some(words), hidden: false }
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct EstimateRow {
    pub scale: f64,
    /// Per piece. None when there is nothing to base a number on: a blank, never a guess.
    pub grams: Option<f64>,
    pub seconds: Option<f64>,
    /// "history", "calibrated", "slicer" or "rough" (see the hub's `sizes.estimate_rows`).
    pub basis: Option<String>,
    pub calibrated: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct EstimateView {
    /// "running" (ask again), "done", or "failed" (then `message` says why; any rows come from past prints alone).
    pub state: String,
    pub message: Option<String>,
    pub rows: Vec<EstimateRow>,
    /// One honest sentence on how far off these have been.
    pub accuracy: Option<String>,
}

/// What `/v1/adapt/size-estimate` said. Any refusal, and an older hub, read as "failed" with words: the counts stand alone.
pub fn read_estimate(status: u16, v: &Value) -> EstimateView {
    if !(200..300).contains(&status) {
        let why = if status == 404 && text(v, "reason").is_none() {
            "This hub cannot estimate time and weight yet.".to_string()
        } else {
            text(v, "reason").unwrap_or_else(|| crate::hub::unsaid(status).to_string())
        };
        return EstimateView { state: "failed".into(), message: Some(why), rows: vec![], accuracy: None };
    }
    // The hub sends the rows as an object keyed by the size; the size is also inside each row, which is what is used.
    let mut rows: Vec<EstimateRow> = v
        .get("rows")
        .and_then(Value::as_object)
        .map(|o| {
            o.values()
                .filter_map(|r| {
                    Some(EstimateRow {
                        scale: num(r, "scale")?,
                        grams: num(r, "grams"),
                        seconds: num(r, "seconds"),
                        basis: text(r, "basis"),
                        calibrated: r.get("calibrated").and_then(Value::as_bool).unwrap_or(false),
                    })
                })
                .collect()
        })
        .unwrap_or_default();
    rows.sort_by(|a, b| a.scale.partial_cmp(&b.scale).unwrap_or(std::cmp::Ordering::Equal));
    EstimateView {
        state: text(v, "state").unwrap_or_else(|| "failed".into()),
        message: text(v, "message"),
        rows,
        accuracy: text(v, "accuracy"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// MUTANT: drop `scale` or `scales`, or send the size under another name.
    #[test]
    fn the_bodies_say_which_file_printer_and_sizes() {
        assert_eq!(
            table_body("/m/Egg.3mf", "u1", &[0.9, 1.0], 1.0),
            json!({"path": "/m/Egg.3mf", "printer": "u1", "scales": [0.9, 1.0], "scale": 1.0})
        );
        assert_eq!(estimate_body("/m/Egg.3mf", "u1", 1.0, &[1.0])["scales"], json!([1.0]));
    }

    fn table() -> Value {
        json!({"ok": true, "printer_id": "max", "name": "SV08 Max", "gap_mm": 18.0, "scale": 1.0,
               "insight": "Shrinking to 90% fits 8 instead of 5.",
               "rows": [{"scale": 0.9, "fits": 8, "largest_mm": 140.4, "height_mm": 29.5, "footprint_mm": [140.4, 135.9]},
                        {"scale": 1.0, "fits": 5, "largest_mm": 156.0}]})
    }

    /// MUTANT: reorder the rows, read the count from the wrong field, or rewrite the hub's headline.
    #[test]
    fn the_table_is_the_hubs_rows_and_headline_as_sent() {
        let v = read_table(200, &table());
        assert_eq!(v.rows.iter().map(|r| (r.scale, r.fits)).collect::<Vec<_>>(), vec![(0.9, 8), (1.0, 5)]);
        assert_eq!(v.rows[1].largest_mm, Some(156.0));
        assert_eq!(v.insight.as_deref(), Some("Shrinking to 90% fits 8 instead of 5."));
        assert!(v.problem.is_none() && !v.hidden);
    }

    /// MUTANT: show an empty table for a printer whose plate the hub does not know (it said so, in words).
    #[test]
    fn an_unknown_plate_is_the_hubs_sentence_not_an_empty_table() {
        let v = read_table(200, &json!({"ok": true, "rows": [], "reason": "I do not know how big the Mystery's bed is, so I cannot say how many fit."}));
        assert!(v.rows.is_empty() && v.problem.as_deref().unwrap().contains("Mystery"));
    }

    /// MUTANT: turn a reasonless 404 into a message (an older hub must show nothing), or drop the hub's own words.
    #[test]
    fn an_older_hub_shows_nothing_and_any_other_refusal_speaks() {
        assert!(read_table(404, &json!({})).hidden);
        let v = read_table(422, &json!({"reason": "This file has 2 build plates.", "fix": "Keep one."}));
        assert!(!v.hidden && v.problem.as_deref() == Some("This file has 2 build plates. Keep one."));
        assert!(read_table(500, &Value::Null).problem.unwrap().contains("could not do that just now"));
    }

    fn estimate() -> Value {
        json!({"ok": true, "state": "done", "message": "", "accuracy": "About 25%.",
               "rows": {"1.0": {"scale": 1.0, "grams": 82.5, "seconds": 17767, "basis": "slicer", "calibrated": false, "from": "x"},
                        "0.9": {"scale": 0.9, "grams": 64.1, "seconds": 14300, "basis": "calibrated", "calibrated": true, "from": "y"},
                        "1.1": {"scale": 1.1, "grams": null, "seconds": null, "basis": null, "calibrated": false, "from": ""}}})
    }

    /// MUTANT: sort by the text key ("1.0" before "0.9" is wrong only by luck), or turn a null into 0 g.
    #[test]
    fn the_estimate_rows_are_sorted_by_size_and_a_blank_stays_blank() {
        let v = read_estimate(200, &estimate());
        assert_eq!(v.state, "done");
        assert_eq!(v.rows.iter().map(|r| r.scale).collect::<Vec<_>>(), vec![0.9, 1.0, 1.1]);
        assert!(v.rows[0].calibrated && v.rows[0].basis.as_deref() == Some("calibrated"));
        assert_eq!((v.rows[2].grams, v.rows[2].seconds, v.rows[2].basis.clone()), (None, None, None));
        assert_eq!(v.accuracy.as_deref(), Some("About 25%."));
    }

    /// MUTANT: let a refused or older-hub answer look like "running" (the screen would wait for ever).
    #[test]
    fn a_refused_estimate_is_failed_with_words_never_running() {
        let v = read_estimate(404, &json!({}));
        assert_eq!(v.state, "failed");
        assert!(v.message.unwrap().contains("cannot estimate"));
        assert_eq!(read_estimate(422, &json!({"reason": "No such printer."})).message.as_deref(), Some("No such printer."));
        assert_eq!(read_estimate(200, &json!({"rows": {}})).state, "failed", "no state is not a state of progress");
        assert_eq!(read_estimate(200, &json!({"state": "running", "rows": {}})).state, "running");
    }
}
