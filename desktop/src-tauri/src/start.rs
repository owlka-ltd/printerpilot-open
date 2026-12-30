//! STARTING A FILE THAT IS ON A PRINTER, from the desktop. A port of the iPhone's start path: `StartFlow`,
//! `ColourMapModel` and `ColourMapSheet` (PrinterPilot/Features/Print/), and the `start` half of `PrinterCommandModel`.
//!
//! In Chat the Mac must not say "start it from the phone". The phone's chat turns a start proposal into its OWN start flow, bound to
//! the printer state the assistant saw, and nothing starts until the customer confirms there. This is that flow for the desktop,
//! reachable from Chat and from a printer's file list.
//!
//! | Route | Used for |
//! | --- | --- |
//! | `GET /v1/printers/{id}` | the printer's name, and (from the file list) the state the screen shows |
//! | `GET /v1/printers/{id}/files` | the printer's own files (the list the start screen is opened from) |
//! | `GET /v1/printers/{id}/files/tools?path=` | the pre-start read: does this file need the colour screen |
//! | `GET /v1/printers/{id}/files/thumbnail?path=` | the file's picture (drawn by the shared `<Picture>` tile via `printer_file_picture`) |
//! | `POST /v1/printers/{id}/commands` | THE ONE WRITE: `{action:"start", args:{file, mapping?, tools?}, expect_state}` |
//!
//! THE RULES (each one has a test):
//!
//! * **Nothing is sent before the press.** Opening the screen makes reads only. The one write happens when the customer
//!   presses "Start printing", and again only if the hub asks for its card and the customer presses "Confirm" on it.
//! * **The body is the phone's.** `start_args` is `StartFlow.args`: `file` always; `mapping` only when the colour screen
//!   was shown, and then one physical head per ROW of `files/tools`, in the hub's row order; `tools` naming those rows
//!   back, so the hub refuses if the file was replaced under the same name between the read and the press.
//! * **`expect_state` is the state the screen showed**, held here in Rust, never taken from the webview at the press. A
//!   printer that has moved on is refused by the hub (409) and nothing is sent.
//! * **A refusal is quoted.** The hub's `reason` then `fix`, as it wrote them.
//! * **One press, one send.** A screen that has started its print, or whose printer changed under it, sends nothing more.
//!
//! THREAT MODEL: accidents (a start nobody pressed for, a colour sent to the wrong head, a stale screen starting a printer
//! that has since begun something else). Not a webview or a hub that lies.

use serde::Serialize;
use serde_json::{json, Value};

use crate::controls;

pub const START_BUTTON: &str = "Start printing";
pub const CONFIRM_BUTTON: &str = "Confirm and start";
pub const NOTHING_YET: &str = "Nothing is sent to the printer until you press Start printing.";
pub const PICK_EVERY_HEAD: &str = "Pick a head for every colour to start.";
pub const SHARES_A_HEAD: &str =
    "This file uses more colours than the printer has heads, so two colours will print from the same head.";
pub const CANNOT_COMPARE: &str = "Can't compare these colours.";
pub const EMPTY_HEAD: &str = "This head is empty. Load a reel, or pick another head.";
pub const STARTED: &str = "Print started.";
pub const ALREADY_DONE: &str = "This start screen has already been used. Nothing more was sent.";
pub const GONE: &str = "This start screen is no longer open. Nothing was sent.";
pub const DECLINED: &str = "Cancelled. Nothing was sent.";

// ------------------------------------------------------------------------------------- the pre-start read

/// How near a head's colour is to what the file asks for. `phrase` is the hub's, shown as it is.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct ColourMatch {
    pub band: String,
    pub phrase: String,
}

impl ColourMatch {
    /// `ColourMatch.tone`: no band ever reads as "wrong".
    pub fn tone(&self) -> &'static str {
        match self.band.as_str() {
            "identical" | "same" | "same_shade" | "near" => "good",
            "look" => "caution",
            _ => "neutral",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Default)]
pub struct Head {
    pub head: i64,
    pub colour_hex: Option<String>,
    pub kind: Option<String>,
    pub name: Option<String>,
    pub empty: Option<bool>,
}

#[derive(Debug, Clone, PartialEq, Default)]
pub struct HeadOption {
    pub head: i64,
    pub matched: Option<ColourMatch>,
    pub empty: Option<bool>,
    pub material_differs: Option<bool>,
    pub note: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Default)]
pub struct Tool {
    pub tool: i64,
    pub needs_colour_hex: Option<String>,
    pub needs_type: Option<String>,
    pub suggested_head: Option<i64>,
    pub suggestion_match: Option<ColourMatch>,
    pub suggestion_exact: Option<bool>,
    pub suggestion_note: Option<String>,
    pub heads: Vec<HeadOption>,
}

/// `GET /v1/printers/{id}/files/tools`, decoded the way the phone's `FileTools` decodes it: every optional is optional,
/// and a list with ONE unreadable entry is read as no list at all (Swift's `try? decodeIfPresent([Tool].self)`), so the
/// rows are either the hub's exact rows or none. Never a subset: `mapping` is positional, and a dropped row would move
/// every answer after it onto the wrong colour.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct FileTools {
    pub file: String,
    pub needs_mapping: bool,
    pub heads: Vec<Head>,
    pub tools: Vec<Tool>,
}

fn opt_str(v: &Value, k: &str) -> Option<String> {
    v.get(k).and_then(Value::as_str).map(str::to_string)
}
fn opt_bool(v: &Value, k: &str) -> Option<bool> {
    v.get(k).and_then(Value::as_bool)
}
fn opt_int(v: &Value, k: &str) -> Option<i64> {
    v.get(k).and_then(Value::as_i64)
}
fn colour_match(v: Option<&Value>) -> Option<ColourMatch> {
    let v = v.filter(|v| v.is_object())?;
    Some(ColourMatch { band: opt_str(v, "band").unwrap_or_default(), phrase: opt_str(v, "phrase").unwrap_or_default() })
}
/// Every entry or nothing (see `FileTools`).
fn all_or_none<T>(v: &Value, k: &str, one: impl Fn(&Value) -> Option<T>) -> Vec<T> {
    let Some(a) = v.get(k).and_then(Value::as_array) else { return Vec::new() };
    let out: Vec<T> = a.iter().filter_map(&one).collect();
    if out.len() == a.len() { out } else { Vec::new() }
}

pub fn file_tools(v: &Value) -> FileTools {
    FileTools {
        file: opt_str(v, "file").unwrap_or_default(),
        // A missing flag reads as "no mapping needed": the print starts as it always did.
        needs_mapping: opt_bool(v, "needs_mapping").unwrap_or(false),
        heads: all_or_none(v, "heads", |h| {
            Some(Head {
                head: opt_int(h, "head")?,
                colour_hex: opt_str(h, "colour_hex"),
                kind: opt_str(h, "type"),
                name: opt_str(h, "name"),
                empty: opt_bool(h, "empty"),
            })
        }),
        tools: all_or_none(v, "tools", |t| {
            Some(Tool {
                tool: opt_int(t, "tool")?,
                needs_colour_hex: opt_str(t, "needs_colour_hex"),
                needs_type: opt_str(t, "needs_type"),
                suggested_head: opt_int(t, "suggested_head"),
                suggestion_match: colour_match(t.get("suggestion_match")),
                suggestion_exact: opt_bool(t, "suggestion_exact"),
                suggestion_note: opt_str(t, "suggestion_note"),
                heads: all_or_none(t, "heads", |o| {
                    Some(HeadOption {
                        head: opt_int(o, "head")?,
                        matched: colour_match(o.get("match")),
                        empty: opt_bool(o, "empty"),
                        material_differs: opt_bool(o, "material_differs"),
                        note: opt_str(o, "note"),
                    })
                }),
            })
        }),
    }
}

/// `StartFlow.plan(for:)`: the colour screen is shown only when the hub says a mapping is needed AND lists colours to
/// ask about. A file that says it needs one but lists none starts as before, and the hub answers.
pub fn needs_colour_screen(t: &FileTools) -> bool {
    t.needs_mapping && !t.tools.is_empty()
}

// ------------------------------------------------------------------------------------- the body

/// `StartFlow.args`. `mapping` is None on the single-colour path and then the key is ABSENT, not empty; `tools` is sent
/// only beside a mapping.
pub fn start_args(path: &str, mapping: Option<&[i64]>, tools: Option<&[i64]>) -> Value {
    let mut a = json!({ "file": path });
    if let Some(m) = mapping {
        a["mapping"] = json!(m);
        if let Some(t) = tools {
            a["tools"] = json!(t);
        }
    }
    a
}

/// `ColourMapModel.mapping`: one head per ROW, in the hub's row order, or an error while any row has none. POSITION IS
/// THE MEANING, AND THE POSITION IS THE ROW, not the tool number (the measured paddle file uses tools 1, 4 and 8).
pub fn mapping_of(row_tools: &[i64], chosen: &[Option<i64>]) -> Result<Vec<i64>, String> {
    if row_tools.is_empty() || chosen.len() != row_tools.len() {
        return Err(PICK_EVERY_HEAD.to_string());
    }
    chosen.iter().map(|h| h.ok_or_else(|| PICK_EVERY_HEAD.to_string())).collect()
}

// ------------------------------------------------------------------------------------- the screen

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MatchView {
    pub phrase: String,
    /// "good" | "neutral" | "caution"
    pub tone: &'static str,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct HeadChoice {
    pub head: i64,
    /// "Head 1": the wire is 0-based, every human-facing number on the printer is 1-based.
    pub label: String,
    /// None for an empty head: drawn as an outline so it cannot pass for a loaded reel.
    pub swatch: Option<String>,
    pub empty: bool,
    /// "Empty", or what the printer calls the reel.
    pub detail: Option<String>,
    pub matched: MatchView,
    /// The hub's warning for an empty head or a different material.
    pub note: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ColourRow {
    pub tool: i64,
    /// "Colour 1 needs": counted by POSITION, as the hub's approval card counts them.
    pub label: String,
    pub needs_hex: Option<String>,
    pub needs_type: Option<String>,
    /// The hub's suggestion, pre-selected. None leaves a gap the customer must fill.
    pub suggested_head: Option<i64>,
    /// Why the hub suggested this head when it is not a colour match. Shown while the suggestion is chosen.
    pub suggestion_note: Option<String>,
    pub choices: Vec<HeadChoice>,
}

pub fn head_label(head: i64) -> String {
    format!("Head {}", head + 1)
}

fn match_view(m: Option<&ColourMatch>) -> MatchView {
    match m.filter(|m| !m.phrase.is_empty()) {
        Some(m) => MatchView { phrase: m.phrase.clone(), tone: m.tone() },
        None => MatchView { phrase: CANNOT_COMPARE.to_string(), tone: "neutral" },
    }
}

/// The rows of the colour screen, in the hub's order, each with every head worth listing (the hub's per-tool options,
/// every head the printer reported, and the suggestion), sorted by head. A port of `ColourMapModel`'s helpers.
pub fn rows(t: &FileTools) -> Vec<ColourRow> {
    t.tools
        .iter()
        .enumerate()
        .map(|(i, tool)| {
            let mut nums: Vec<i64> = tool.heads.iter().map(|o| o.head).chain(t.heads.iter().map(|h| h.head)).collect();
            if let Some(s) = tool.suggested_head {
                nums.push(s);
            }
            nums.sort_unstable();
            nums.dedup();
            let choices = nums
                .into_iter()
                .map(|head| {
                    let option = tool.heads.iter().find(|o| o.head == head);
                    let info = t.heads.iter().find(|h| h.head == head);
                    let empty = option.and_then(|o| o.empty).or_else(|| info.and_then(|h| h.empty)).unwrap_or(false);
                    let matched = match option {
                        Some(o) => o.matched.as_ref(),
                        None if Some(head) == tool.suggested_head => tool.suggestion_match.as_ref(),
                        None => None,
                    };
                    let note = if empty {
                        Some(option.and_then(|o| o.note.clone()).unwrap_or_else(|| EMPTY_HEAD.to_string()))
                    } else if option.and_then(|o| o.material_differs) == Some(true) {
                        option.and_then(|o| o.note.clone())
                    } else {
                        None
                    };
                    HeadChoice {
                        head,
                        label: head_label(head),
                        swatch: if empty { None } else { info.and_then(|h| h.colour_hex.clone()) },
                        empty,
                        detail: if empty {
                            Some("Empty".to_string())
                        } else {
                            info.and_then(|h| h.name.clone().or_else(|| h.kind.clone()))
                        },
                        matched: match_view(matched),
                        note,
                    }
                })
                .collect();
            ColourRow {
                tool: tool.tool,
                label: format!("Colour {} needs", i + 1),
                needs_hex: tool.needs_colour_hex.clone(),
                needs_type: tool.needs_type.clone(),
                suggested_head: tool.suggested_head,
                suggestion_note: tool.suggestion_note.clone().filter(|n| !n.is_empty()),
                choices,
            }
        })
        .collect()
}

/// `ColourMapModel.sharesAHead`.
pub fn shares_a_head(t: &FileTools) -> bool {
    t.tools.iter().any(|r| r.suggestion_exact == Some(false))
}

/// The name to show: the hub's, else the last part of the path.
pub fn display_name(t: &FileTools, path: &str) -> String {
    if !t.file.trim().is_empty() {
        return t.file.clone();
    }
    path.rsplit('/').next().filter(|s| !s.is_empty()).unwrap_or(path).to_string()
}

/// "The printer is idle." / "The assistant saw this printer idle." The state the request will carry, said plainly.
pub fn state_line(state: &str, from_chat: bool) -> String {
    let w = state.trim().to_ascii_lowercase();
    // The printer's own state words (Klipper's "complete", "cancelled", "standby") are not English about a printer:
    // "The printer is complete." Said as he would say them; anything not listed is passed through as before.
    let word = match w.as_str() {
        "" => "in an unknown state".to_string(),
        "complete" | "completed" | "finish" | "finished" => "ready (its last print finished)".to_string(),
        "cancelled" | "canceled" => "ready (its last print was stopped)".to_string(),
        "standby" => "ready".to_string(),
        "error" => "showing an error".to_string(),
        _ => w,
    };
    if from_chat {
        format!("The assistant saw this printer {word}. If it is not {word} when you press Start printing, the hub refuses and nothing is sent.")
    } else {
        format!("The printer is {word}. If that changes before you press Start printing, the hub refuses and nothing is sent.")
    }
}

// ------------------------------------------------------------------------------------- the session

/// Where a start screen was opened from. The webview names WHICH proposal or WHICH file; the state the request is bound
/// to is never the webview's to say.
#[derive(Debug, Clone, PartialEq, serde::Deserialize)]
#[serde(tag = "from", rename_all = "camelCase")]
pub enum StartFrom {
    /// A file on the printer's own file list. The state is read from the hub when the screen opens.
    #[serde(rename_all = "camelCase")]
    File { printer_id: String, path: String },
    /// A chat proposal, by id. Printer, file and state are the proposal's.
    #[serde(rename_all = "camelCase")]
    Proposal { proposal_id: String },
}

#[derive(Debug, Clone, PartialEq)]
pub enum Phase {
    /// Waiting for the press.
    Open,
    /// The hub asked for its card. The IDENTICAL request goes again with `token` when the customer confirms.
    Card { args: Value, token: String },
    /// Started, or the printer changed under the screen. Nothing more is sent from it.
    Done,
}

/// One open start screen, held in Rust.
#[derive(Debug, Clone, PartialEq)]
pub struct Session {
    pub printer_id: String,
    pub path: String,
    /// The state the screen showed, sent as `expect_state`.
    pub expect_state: String,
    /// The tool numbers of the rows the colour screen showed, in order. Empty on the single-colour path.
    pub row_tools: Vec<i64>,
    pub colour_screen: bool,
    pub proposal_id: Option<String>,
    pub phase: Phase,
}

impl Session {
    /// The args for the press: the phone's body for these inputs. `chosen` is one head per row, in row order.
    pub fn args(&self, chosen: &[Option<i64>]) -> Result<Value, String> {
        if !self.colour_screen {
            return Ok(start_args(&self.path, None, None));
        }
        let mapping = mapping_of(&self.row_tools, chosen)?;
        Ok(start_args(&self.path, Some(&mapping), Some(&self.row_tools)))
    }
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StartView {
    pub session: u64,
    pub printer_id: String,
    pub printer_name: String,
    pub file_path: String,
    pub file_name: String,
    /// The hub's own state word: what `expect_state` will be.
    pub state_word: String,
    pub state_line: String,
    pub from_chat: bool,
    /// True when the colour screen is shown and a head must be picked for every row.
    pub colour_screen: bool,
    pub rows: Vec<ColourRow>,
    pub shares_a_head: Option<String>,
    pub pick_every_head: String,
    pub button: String,
    pub nothing_yet: String,
}

// ------------------------------------------------------------------------------------- the answer

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StartOutcome {
    /// "started" | "stateChanged" | "needsConfirm" | "refused" | "killSwitch" | "declined" | "notSent"
    pub kind: &'static str,
    pub words: String,
    /// The hub's card, when it asked for one. The button is `CONFIRM_BUTTON`.
    pub card: Option<controls::Card>,
    pub confirm_button: Option<String>,
    /// True when this screen can send nothing more.
    pub finished: bool,
}

impl StartOutcome {
    pub fn not_sent(words: impl Into<String>, finished: bool) -> StartOutcome {
        StartOutcome { kind: "notSent", words: words.into(), card: None, confirm_button: None, finished }
    }
}

fn hub_words(body: &Value) -> Option<String> {
    let t = |k: &str| body.get(k).and_then(Value::as_str).map(str::trim).filter(|s| !s.is_empty()).map(str::to_string);
    match (t("reason"), t("fix")) {
        (Some(r), Some(f)) => Some(format!("{r} {f}")),
        (Some(r), None) => Some(r),
        (None, Some(f)) => Some(f),
        (None, None) => None,
    }
}

/// What the hub's answer to a start means. The hub's own words are quoted wherever it sent them, the 409 included.
pub fn outcome(status: u16, body: &Value) -> (StartOutcome, Phase) {
    match controls::interpret(status, body) {
        controls::Outcome::Sent { .. } => (
            StartOutcome { kind: "started", words: STARTED.to_string(), card: None, confirm_button: None, finished: true },
            Phase::Done,
        ),
        controls::Outcome::StateChanged { message } => (
            StartOutcome {
                kind: "stateChanged",
                words: hub_words(body).unwrap_or(message),
                card: None,
                confirm_button: None,
                finished: true,
            },
            Phase::Done,
        ),
        controls::Outcome::NeedsConfirm { token, card, .. } => (
            StartOutcome {
                kind: "needsConfirm",
                words: String::new(),
                card: Some(card),
                confirm_button: Some(CONFIRM_BUTTON.to_string()),
                finished: false,
            },
            // The caller fills in the args it sent.
            Phase::Card { args: Value::Null, token },
        ),
        controls::Outcome::Refused { message } => (
            StartOutcome { kind: "refused", words: message, card: None, confirm_button: None, finished: false },
            Phase::Open,
        ),
        controls::Outcome::KillSwitch { message } => (
            StartOutcome { kind: "killSwitch", words: message, card: None, confirm_button: None, finished: false },
            Phase::Open,
        ),
    }
}

// ------------------------------------------------------------------------------------- the printer's files

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PrinterFileRow {
    pub path: String,
    pub name: String,
    pub detail: String,
    /// "20 Oct 2026, 14:03" in local time, or empty when the hub gave no date.
    pub modified_text: String,
    /// For the screen's own sort (Newest first, Oldest first, Name, Largest first, the phone's four): bytes, and seconds
    /// since the epoch (0 when the hub gave no date).
    pub size_bytes: i64,
    pub modified_at: f64,
    /// The G-code the hub keeps of this file (`kept` on the hub's list): "Layers" opens it. None when it keeps none.
    pub layers: Option<crate::viewer::live::KeptGcode>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PrinterFiles {
    /// The printer declares `start` (the phone's `printer.can("start")`). Without it no Start is offered.
    pub can_start: bool,
    /// A file can be ADDED TO A QUEUE: the printer declares `start`, busy or not (the queue waits for it). While it prints,
    /// Print is not offered but this is, so "print this again" is never a dead end (real-maker check).
    pub can_queue: bool,
    /// The printer declares `delete_files`. Set by the caller that holds the printer (`lib.rs`); the hub asks again anyway.
    pub can_delete: bool,
    pub note: Option<String>,
    pub rows: Vec<PrinterFileRow>,
}

fn size_text(size: i64) -> String {
    if size < 1024 {
        format!("{size} B")
    } else if size < 1024 * 1024 {
        format!("{:.1} KB", size as f64 / 1024.0)
    } else {
        format!("{:.1} MB", size as f64 / (1024.0 * 1024.0))
    }
}

fn modified_key(v: &Value) -> f64 {
    match v.get("modified") {
        Some(Value::Number(n)) => n.as_f64().unwrap_or(0.0),
        Some(Value::String(s)) => chrono::DateTime::parse_from_rfc3339(s).map(|d| d.timestamp() as f64).unwrap_or(0.0),
        _ => 0.0,
    }
}

/// The file's date as a person reads it, local time; empty when the hub sent none.
fn modified_text(v: &Value) -> String {
    use chrono::TimeZone;
    let k = modified_key(v);
    if k <= 0.0 {
        return String::new();
    }
    chrono::Local.timestamp_opt(k as i64, 0).single().map(|d| d.format("%-d %b %Y, %H:%M").to_string()).unwrap_or_default()
}

pub const BUSY_NOTE: &str = "This printer is busy with a print. Its files can be started once it has finished.";
/// The list's note while busy: the files can still be queued for when it finishes.
pub const BUSY_NOTE_QUEUE: &str =
    "This printer is busy with a print. Its files can be started once it has finished, or added to its queue now.";

/// The printer's files, newest first (the phone's default sort). A row with no path is dropped. `state` is the hub's
/// state word: while the printer is printing or paused no Start is offered (the hub would ask, and the printer refuse).
pub fn printer_files(list: &Value, declares_start: bool, state: &str) -> PrinterFiles {
    let busy = matches!(state, "printing" | "paused");
    let can_start = declares_start && !busy;
    let mut items: Vec<&Value> = list.as_array().map(|a| a.iter().collect()).unwrap_or_default();
    items.sort_by(|a, b| modified_key(b).partial_cmp(&modified_key(a)).unwrap_or(std::cmp::Ordering::Equal));
    let rows: Vec<PrinterFileRow> = items
        .into_iter()
        .filter_map(|f| {
            let path = opt_str(f, "path").filter(|p| !p.is_empty())?;
            let name = opt_str(f, "name").filter(|n| !n.is_empty()).unwrap_or_else(|| path.clone());
            Some(PrinterFileRow {
                detail: f.get("size").and_then(Value::as_i64).map(size_text).unwrap_or_default(),
                modified_text: modified_text(f),
                size_bytes: f.get("size").and_then(Value::as_i64).unwrap_or(0),
                modified_at: modified_key(f),
                layers: f.get("kept").and_then(crate::viewer::live::kept_gcode),
                path,
                name,
            })
        })
        .collect();
    let note = if rows.is_empty() {
        Some("There are no files on this printer.".to_string())
    } else if busy && declares_start {
        Some(BUSY_NOTE_QUEUE.to_string())
    } else if !can_start {
        Some("This printer does not let the hub start a print, so its files are listed without a Start button.".to_string())
    } else {
        None
    };
    PrinterFiles { can_start, can_queue: declares_start, can_delete: false, note, rows }
}

#[cfg(test)]
mod tests;
