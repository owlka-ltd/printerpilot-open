//! A FILE ON A PRINTER, IN DETAIL: the phone's `FileDetailSheet` and the "Recent prints" list under its file list
//! (`PrinterPilot/Features/Files/FilesView.swift`), for the desktop. Every word and every "is this button offered" is decided
//! here; `StartScreen.tsx` draws.
//!
//! | Route | Used for |
//! | --- | --- |
//! | `GET /v1/printers/{id}` | the printer's name, what it declares it can do, and its state |
//! | `GET /v1/printers/{id}/files` | the size and date of this one file (the same list the file list reads) |
//! | `GET /v1/printers/{id}/files/metadata?path=` | the slicer's facts: time, filament, layer height, object height, slicer |
//! | `GET /v1/printers/{id}/prints` | every recorded print on this printer, of which the ones of THIS file are shown |
//! | `GET /v1/printers/{id}/jobs` | "Recent prints": the printer's own last twenty, each with Re-print |
//!
//! EVERY ONE OF THESE IS A READ. The sheet's actions are not made here: Print and Re-print open the start screen with NO question of
//! their own (its "Start printing" press is the one confirmation and sends the one start, `start.rs`), Add to a queue is the shared `AddTo`, Delete is the printer panels' state-bound `delete_file`
//! (`panels.rs`), and See the model is the shared model resolver. This file sends nothing, and a test pins that.
//!
//! THREAT MODEL: ordinary mistakes (a stale list, a file with no record, a hub that cannot answer one of the reads). Not a hub
//! that lies.

use chrono::{DateTime, Utc};
use serde::Serialize;
use serde_json::Value;

use crate::jobs::{self, HistoryRow, PrintRun};
use crate::start::PrinterFileRow;

pub const LOADING_FAILED: &str = "This file's print history couldn't be loaded";
pub const NOTHING_RECORDED: &str = "This hub has no recorded print of this file.";
pub const PRINT_BUTTON: &str = "Print this file";
pub const QUEUE_BUTTON: &str = "Add to a queue";
pub const SEE_THE_MODEL: &str = "See the model";
pub const KEEP_IT: &str = "Keep it";
/// The recent-prints list shows the newest twenty, as the phone does.
pub const RECENT_CAP: usize = 20;

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Fact {
    pub label: String,
    pub value: String,
}

/// A question asked in words before something happens: `title`, `body` and the two buttons.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Confirm {
    pub title: String,
    pub body: String,
    pub yes: String,
    pub no: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FileDetailView {
    pub printer_id: String,
    pub printer_name: String,
    pub path: String,
    pub name: String,
    /// The facts, in the phone's order. Metadata the slicer did not write is simply absent (never "0 g").
    pub facts: Vec<Fact>,
    /// "Print this file" and "Add to a queue" are offered. Same rule as the file list's Print: the printer declares `start`
    /// and is not in the middle of a print.
    pub can_start: bool,
    /// "Add to a queue" is offered: the printer declares `start`, busy or not (the queue waits). Mid-print the detail
    /// used to offer only Delete (real-maker check).
    pub can_queue: bool,
    /// While printing, why Print is not offered ("This printer is busy with a print. …"); None otherwise.
    pub busy_note: Option<String>,
    /// The printer declares `delete_files`. Whether THIS file is the one printing is the screen's to check against the panels'
    /// live state (`isPrintingFile`), as the list does.
    pub can_delete: bool,
    pub print_button: &'static str,
    pub queue_button: &'static str,
    pub see_model_button: &'static str,
    /// "Delete from Snapmaker U1".
    pub delete_button: String,
    pub delete_confirm: Confirm,
}

fn num(v: &Value, k: &str) -> f64 {
    v.get(k).and_then(Value::as_f64).unwrap_or(0.0)
}

fn nonempty(v: &Value, k: &str) -> Option<String> {
    v.get(k).and_then(Value::as_str).map(str::trim).filter(|s| !s.is_empty()).map(str::to_string)
}

/// The table under the picture, in the phone's order: Size, Modified, then whatever the slicer wrote (each only when it
/// wrote something above zero). `row` is this file's line in the printer's own list, if it has one.
pub fn facts(row: Option<&PrinterFileRow>, meta: Option<&Value>) -> Vec<Fact> {
    let mut out = Vec::new();
    let mut add = |label: &str, value: String| out.push(Fact { label: label.to_string(), value });
    if let Some(r) = row {
        if !r.detail.is_empty() {
            add("Size", r.detail.clone());
        }
        if !r.modified_text.is_empty() {
            add("Modified", r.modified_text.clone());
        }
    }
    if let Some(m) = meta {
        if num(m, "estimated_time_s") > 0.0 {
            add("Est. time", jobs::duration(num(m, "estimated_time_s")));
        }
        if num(m, "filament_weight_g") > 0.0 {
            add("Filament", format!("{:.1} g ({:.1} m)", num(m, "filament_weight_g"), num(m, "filament_total_mm") / 1000.0));
        }
        if num(m, "layer_height") > 0.0 {
            add("Layer height", format!("{:.2} mm", num(m, "layer_height")));
        }
        if num(m, "object_height") > 0.0 {
            add("Object height", format!("{:.1} mm", num(m, "object_height")));
        }
        if let Some(s) = nonempty(m, "slicer") {
            add("Slicer", s);
        }
    }
    out
}

/// The phone's delete dialog, word for word.
pub fn delete_confirm(file: &str, printer: &str) -> Confirm {
    Confirm {
        title: format!("Delete {file}?"),
        body: "This removes it from the printer's own storage and cannot be undone from here. Any copy on your Mac is not touched.".to_string(),
        yes: format!("Delete from {printer}"),
        no: KEEP_IT.to_string(),
    }
}

/// `declares_start` is the printer's `start` capability and `state` the hub's state word.
pub fn detail_view(
    printer_id: &str,
    printer_name: &str,
    path: &str,
    declares_start: bool,
    declares_delete: bool,
    state: &str,
    row: Option<&PrinterFileRow>,
    meta: Option<&Value>,
) -> FileDetailView {
    let name = row.map(|r| r.name.clone()).unwrap_or_else(|| path.rsplit('/').next().filter(|s| !s.is_empty()).unwrap_or(path).to_string());
    FileDetailView {
        printer_id: printer_id.to_string(),
        printer_name: printer_name.to_string(),
        path: path.to_string(),
        facts: facts(row, meta),
        can_start: declares_start && !matches!(state, "printing" | "paused"),
        can_queue: declares_start,
        busy_note: (declares_start && matches!(state, "printing" | "paused")).then(|| crate::start::BUSY_NOTE.to_string()),
        can_delete: declares_delete,
        print_button: PRINT_BUTTON,
        queue_button: QUEUE_BUTTON,
        see_model_button: SEE_THE_MODEL,
        delete_button: format!("Delete from {printer_name}"),
        delete_confirm: delete_confirm(&name, printer_name),
        name,
    }
}

// ------------------------------------------------------------------------------------- this file's print history

/// The last part of a path: Moonraker records a job as `folder/Name.gcode`, and the hub's own Files-list join strips the
/// folder too (`FileHistory.leaf`).
fn leaf(name: &str) -> &str {
    name.rsplit('/').next().filter(|s| !s.is_empty()).unwrap_or(name)
}

/// `FileHistory.runs(for:in:)`: every recorded print whose file name reads the same as this one, newest first. A name that
/// reduces to nothing matches nothing. Empty is a statement about what the hub recorded.
pub fn runs_of(file_name: &str, all: Vec<PrintRun>) -> Vec<PrintRun> {
    let k = jobs::match_key(leaf(file_name));
    if k.is_empty() {
        return Vec::new();
    }
    let mut kept: Vec<PrintRun> = all.into_iter().filter(|r| jobs::match_key(leaf(&r.file)) == k).collect();
    kept.sort_by(|a, b| b.started_at.cmp(&a.started_at));
    kept
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FileRun {
    #[serde(flatten)]
    pub row: HistoryRow,
    /// "3 pauses, 1 error" for the collapsed header (`FileHistory.tally`), or nothing when the recorder flagged neither.
    pub tally: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FileHistory {
    /// "Print history" / "Print history (3 prints)".
    pub heading: String,
    pub runs: Vec<FileRun>,
    /// The sentence for no recorded print.
    pub nothing: Option<&'static str>,
}

pub fn heading(n: usize) -> String {
    if n > 1 {
        format!("Print history ({n} prints)")
    } else {
        "Print history".to_string()
    }
}

pub fn history(file_name: &str, all: Vec<PrintRun>, printer_name: &str, now: DateTime<Utc>) -> FileHistory {
    let runs = runs_of(file_name, all);
    let tallies: Vec<Option<String>> = runs.iter().map(jobs::flags::tally).collect();
    let rows = jobs::history_rows(runs, |_| Some(printer_name.to_string()), &[], now);
    let runs: Vec<FileRun> = rows.into_iter().zip(tallies).map(|(row, tally)| FileRun { row, tally }).collect();
    FileHistory { heading: heading(runs.len()), nothing: runs.is_empty().then_some(NOTHING_RECORDED), runs }
}

/// What the screen says when the hub could not be asked. "No history" and "could not load the history" are different
/// sentences: one is a fact about the hub's record and the other is not.
pub fn history_failed(why: &str) -> String {
    format!("{LOADING_FAILED}. {why}")
}

// ------------------------------------------------------------------------------------- recent prints

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RecentRow {
    pub job_id: String,
    /// The path the printer recorded: what Re-print starts.
    pub file: String,
    pub title: String,
    pub detail: Option<String>,
    /// "Completed", "Cancelled", "Error".
    pub status: String,
    /// "good" | "bad" | "muted", the phone's `statusColor`.
    pub tone: &'static str,
    pub duration: String,
    pub ended: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RecentJobs {
    pub heading: &'static str,
    pub rows: Vec<RecentRow>,
    /// Re-print is offered (same rule as Print on the file list).
    pub can_reprint: bool,
    pub reprint_button: &'static str,
}

pub fn status_tone(status: &str) -> &'static str {
    match status.to_lowercase().as_str() {
        "completed" | "complete" | "success" => "good",
        "error" | "failed" => "bad",
        _ => "muted",
    }
}

/// Swift's `capitalized`: the first letter up, the rest down.
fn capitalised(s: &str) -> String {
    let mut c = s.chars();
    match c.next() {
        Some(f) => f.to_uppercase().collect::<String>() + &c.as_str().to_lowercase(),
        None => String::new(),
    }
}

/// `GET /v1/printers/{id}/jobs`, newest ended first, the newest twenty. A row that cannot be read (no id, no file) is dropped
/// by itself: one bad row must not hide the others.
pub fn recent_jobs(values: &Value, declares_start: bool, state: &str) -> RecentJobs {
    let mut items: Vec<(Option<DateTime<Utc>>, &Value)> = values
        .as_array()
        .map(|a| a.iter().map(|v| (v.get("ended_at").and_then(Value::as_str).and_then(jobs::parse_ts), v)).collect())
        .unwrap_or_default();
    // Newest first; a job with no end time goes last.
    items.sort_by(|a, b| b.0.cmp(&a.0));
    let rows = items
        .into_iter()
        .filter_map(|(ended, v)| {
            let job_id = v.get("job_id").and_then(|j| j.as_str().map(str::to_string).or_else(|| j.as_i64().map(|n| n.to_string())))?;
            let file = v.get("file").and_then(Value::as_str).filter(|f| !f.is_empty())?.to_string();
            let status = v.get("status").and_then(Value::as_str).unwrap_or_default();
            let (title, detail) = jobs::print_name::of(&file, None, None);
            Some(RecentRow {
                job_id,
                title,
                detail,
                status: capitalised(status),
                tone: status_tone(status),
                duration: jobs::duration(v.get("duration_s").and_then(Value::as_f64).unwrap_or(0.0)),
                ended: ended.map(|d| jobs::day_time(d, &chrono::Local)),
                file,
            })
        })
        .take(RECENT_CAP)
        .collect();
    RecentJobs {
        heading: "Recent prints",
        rows,
        can_reprint: declares_start && !matches!(state, "printing" | "paused"),
        reprint_button: "Re-print",
    }
}

#[cfg(test)]
mod tests;
