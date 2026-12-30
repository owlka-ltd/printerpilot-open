//! THREE THINGS THE PHONE'S "PRINT DETAILS" SCREEN HAS THAT THE JOB DETAIL LACKED, in words: how many parts came out
//! usable, the slicer settings the print was sliced with, and the bed it printed on.
//!
//! A port of the phone's `UsablePartsEntry`, `SlicedWithLogic` / `PrintSettingsRecord`, `BedWords` / `BedMeshRecord` and the
//! bed card in `JobDetailView`. The webview draws what is here and decides nothing: which steppers are offered, their limits,
//! what they start at, every sentence, which key settings lead, what a missing record says.
//!
//! THE RULE FROM `jobs.rs` HOLDS: a fact the hub did not record is not drawn. A bed the printer cannot measure is said in words,
//! never drawn flat ("not measuring is not the same as flat"); settings the hub does not hold are said to be absent, never
//! guessed.
//!
//! THE ONE WRITE: `usable_body`. It records the customer's answer in the hub's LEDGER (`POST /v1/ledger/attempts/{id}/usable`).
//! It addresses no printer and starts nothing, so it is not a printer command and needs no `expect_state`.
//!
//! THREAT MODEL: accidents (a count the hub would refuse, a flat bed drawn for a bed nobody measured). Not a hostile hub.

use serde::Serialize;
use serde_json::{json, Value};

use crate::jobs::{LedgerAttempt, Outcome};

// ------------------------------------------------------------------------------------------ usable parts

/// The largest number of parts the steppers offer (the phone's `in: 1...999`).
pub const MAX_PARTS: i64 = 999;

/// The two numbers the customer gives for a finished print, and the rules on them (the phone's `UsablePartsEntry`). The hub
/// refuses a total under 1 or a usable count above it (422); this keeps the controls from offering what it would refuse.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct UsableEntry {
    pub attempted: i64,
    pub usable: i64,
}

impl UsableEntry {
    /// Starts from what the hub already holds, else from one part and one usable: the ordinary single-part print.
    pub fn new(recorded_usable: Option<i64>, recorded_attempted: Option<i64>) -> UsableEntry {
        let total = recorded_attempted.unwrap_or_else(|| recorded_usable.unwrap_or(1).max(1)).max(1);
        UsableEntry { attempted: total, usable: recorded_usable.unwrap_or(total).clamp(0, total) }
    }

    pub fn set_attempted(mut self, n: i64) -> UsableEntry {
        self.attempted = n.clamp(1, MAX_PARTS);
        self.usable = self.usable.min(self.attempted);
        self
    }

    pub fn set_usable(mut self, n: i64) -> UsableEntry {
        self.usable = n.clamp(0, self.attempted);
        self
    }

    /// What goes on the card, as a sentence the customer would say.
    pub fn sentence(&self) -> String {
        format!("{} of {} usable", self.usable, self.attempted)
    }
}

/// The question is only worth asking once the print has ended and the hub holds a record of it to attach the answer to.
pub fn is_offered(attempt_id: Option<&str>, outcome: Outcome) -> bool {
    if attempt_id.map_or(true, str::is_empty) {
        return false;
    }
    matches!(outcome, Outcome::Finished | Outcome::Stopped | Outcome::Failed)
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct UsableView {
    pub question: String,
    pub attempted: i64,
    pub usable: i64,
    pub attempted_label: String,
    pub usable_label: String,
    pub attempted_min: i64,
    pub attempted_max: i64,
    pub usable_min: i64,
    /// A stepper's top is the other stepper's number: never more usable than printed.
    pub usable_max: i64,
    pub save_label: String,
}

pub const QUESTION: &str = "How many parts came out usable?";
pub const SAVE_FAILED: &str = "That did not save. Try again.";

pub fn usable_view_of(e: UsableEntry) -> UsableView {
    UsableView {
        question: QUESTION.to_string(),
        attempted: e.attempted,
        usable: e.usable,
        attempted_label: format!("Printed: {}", e.attempted),
        usable_label: format!("Usable: {}", e.usable),
        attempted_min: 1,
        attempted_max: MAX_PARTS,
        usable_min: 0,
        usable_max: e.attempted,
        save_label: format!("Save {}", e.sentence()),
    }
}

/// The card, when it is offered. `mine` is this print's ledger attempts, oldest first: the LAST one saw the print end, so it
/// is the one the answer is attached to and the one whose recorded numbers pre-fill the steppers (the phone's `askAttemptId`).
pub fn usable_view(mine: &[&LedgerAttempt], outcome: Outcome) -> Option<UsableView> {
    let last = mine.last()?;
    if !is_offered(Some(&last.attempt_id), outcome) {
        return None;
    }
    Some(usable_view_of(UsableEntry::new(last.usable_objects, last.attempted_objects)))
}

/// One step of a stepper, decided here so the limits live in one place. `field` is `attempted` or `usable`.
pub fn adjust(attempted: i64, usable: i64, field: &str, to: i64) -> Result<UsableView, String> {
    let start = UsableEntry { attempted: attempted.clamp(1, MAX_PARTS), usable: 0 }.set_usable(usable);
    let next = match field {
        "attempted" => start.set_attempted(to),
        "usable" => start.set_usable(to),
        _ => return Err("That is not one of the two counts.".to_string()),
    };
    Ok(usable_view_of(next))
}

/// `POST /v1/ledger/attempts/{id}/usable` `{usable, attempted}`. Refuses here what the hub would refuse (422), in words.
pub fn usable_body(usable: i64, attempted: i64) -> Result<Value, String> {
    if !(1..=MAX_PARTS).contains(&attempted) {
        return Err(format!("Printed must be a whole number from 1 to {MAX_PARTS}."));
    }
    if usable < 0 || usable > attempted {
        return Err("Usable can't be more than the number printed.".to_string());
    }
    Ok(json!({ "usable": usable, "attempted": attempted }))
}

/// The hub's route for that answer. The id is a lookup key into what the hub just said, percent-encoded.
pub fn usable_path(attempt_id: &str) -> String {
    format!("/v1/ledger/attempts/{}/usable", crate::hub::encode_query_value(attempt_id))
}
pub fn settings_path(attempt_id: &str) -> String {
    format!("/v1/ledger/attempts/{}/settings", crate::hub::encode_query_value(attempt_id))
}
pub fn bed_path(attempt_id: &str) -> String {
    format!("/v1/ledger/attempts/{}/bed-mesh", crate::hub::encode_query_value(attempt_id))
}

// ------------------------------------------------------------------------------------------ the settings

/// The settings words (the phone's `SlicedWithLogic`).
pub const SETTINGS_TITLE: &str = "Sliced with";
pub const SETTINGS_READ_ONLY_NOTE: &str =
    "These are the settings this file was sliced with. To change them, open the model in Make.";
pub const SETTINGS_NONE: &str = "The hub recorded no slicer settings for this print.";

const KEY_LABELS: [(&str, &str); 13] = [
    ("layer_height", "Layer height"),
    ("initial_layer_print_height", "First layer height"),
    ("wall_loops", "Walls"),
    ("sparse_infill_density", "Infill"),
    ("sparse_infill_pattern", "Infill pattern"),
    ("top_shell_layers", "Top layers"),
    ("bottom_shell_layers", "Bottom layers"),
    ("enable_support", "Supports"),
    ("brim_type", "Brim"),
    ("nozzle_temperature", "Nozzle temperature"),
    ("hot_plate_temp", "Bed temperature"),
    ("outer_wall_speed", "Outer wall speed"),
    ("sparse_infill_speed", "Infill speed"),
];

/// The hub says it holds the settings for this print. A HINT to ask for them, not the settings (the phone's `hasRecordedSettings`).
pub fn has_recorded_settings(a: &LedgerAttempt) -> bool {
    match a.settings_status.as_deref() {
        Some(st) => st == "captured",
        None => a.settings_sha256.as_deref().is_some_and(|s| !s.is_empty()),
    }
}

/// A setting's value as a person reads it (the phone's `PrintSettingsRecord.text`): 1/0 flags stay numbers, a real boolean says
/// yes/no, a list joins with commas.
pub fn value_text(v: &Value) -> String {
    match v {
        Value::String(s) => s.clone(),
        Value::Bool(b) => (if *b { "yes" } else { "no" }).to_string(),
        Value::Number(n) => match (n.as_i64(), n.as_u64()) {
            (Some(i), _) => i.to_string(),
            (_, Some(u)) => u.to_string(),
            _ => n.as_f64().map_or_else(|| n.to_string(), |f| format!("{f}")),
        },
        Value::Array(a) => a.iter().map(value_text).collect::<Vec<_>>().join(", "),
        Value::Null => String::new(),
        Value::Object(_) => v.to_string(),
    }
}

/// "0" and "1" for the on/off settings read as words; everything else is the hub's own value, with its unit.
pub fn display(key: &str, value: &str) -> String {
    if key == "enable_support" {
        return match value {
            "1" | "yes" => "On".to_string(),
            "0" | "no" => "Off".to_string(),
            _ => value.to_string(),
        };
    }
    if key == "brim_type" && value == "no_brim" {
        return "None".to_string();
    }
    if key.ends_with("temperature") || key.ends_with("_temp") {
        return if value.is_empty() { value.to_string() } else { format!("{value} °C") };
    }
    if key.ends_with("_speed") {
        return if value.is_empty() { value.to_string() } else { format!("{value} mm/s") };
    }
    if key == "layer_height" || key == "initial_layer_print_height" {
        return format!("{value} mm");
    }
    value.to_string()
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct KeyLine {
    pub key: String,
    pub label: String,
    pub value: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct SettingEntry {
    pub key: String,
    pub value: String,
    /// What the search box matches against: the name and the value, lower case. The rule (either, case-insensitive) is decided
    /// here; the screen only asks whether the typed text, trimmed and lower-cased, is inside it.
    pub haystack: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SettingsView {
    /// False when the hub recorded none: then only `none_words` is said.
    pub recorded: bool,
    pub title: String,
    pub note: String,
    pub none_words: Option<String>,
    pub key_heading: String,
    pub key_lines: Vec<KeyLine>,
    pub all_heading: String,
    pub search_prompt: String,
    pub entries: Vec<SettingEntry>,
}

fn base_settings_view() -> SettingsView {
    SettingsView {
        recorded: false,
        title: SETTINGS_TITLE.to_string(),
        note: SETTINGS_READ_ONLY_NOTE.to_string(),
        none_words: None,
        key_heading: "Key settings".to_string(),
        key_lines: Vec::new(),
        all_heading: String::new(),
        search_prompt: "Search settings".to_string(),
        entries: Vec::new(),
    }
}

/// The section when the hub holds none (a 404, an empty block, or an attempt whose hint says there are none).
pub fn settings_none() -> SettingsView {
    SettingsView { none_words: Some(SETTINGS_NONE.to_string()), ..base_settings_view() }
}

/// `GET /v1/ledger/attempts/{id}/settings` -> `{attempt_id, settings: {orca_key: value}, count}`. Empty or malformed is "none":
/// nothing is invented. Keys are Orca's own snake_case names and are never rewritten.
pub fn settings_view(answer: &Value) -> SettingsView {
    let Some(map) = answer.get("settings").and_then(Value::as_object).filter(|m| !m.is_empty()) else {
        return settings_none();
    };
    let mut entries: Vec<(String, String)> = map.iter().map(|(k, v)| (k.clone(), value_text(v))).collect();
    entries.sort_by(|a, b| a.0.cmp(&b.0));
    let key_lines = KEY_LABELS
        .iter()
        .filter_map(|(key, label)| {
            entries.iter().find(|(k, _)| k == key).map(|(_, v)| KeyLine {
                key: (*key).to_string(),
                label: (*label).to_string(),
                value: display(key, v),
            })
        })
        .collect();
    SettingsView {
        recorded: true,
        key_lines,
        all_heading: format!("All {} settings", entries.len()),
        entries: entries
            .into_iter()
            .map(|(key, value)| SettingEntry { haystack: format!("{key}\n{value}").to_lowercase(), key, value })
            .collect(),
        ..base_settings_view()
    }
}

// ------------------------------------------------------------------------------------------ the bed

/// What each state of the bed record says. None implies the bed was flat: not measuring is not the same as flat.
pub mod bed_words {
    pub const UNSUPPORTED: &str =
        "This printer can't measure its bed, so there is no reading for this print. That is not the same as a flat bed.";
    pub const UNREACHABLE: &str = "The hub couldn't reach the printer when this print began, so the bed wasn't read.";
    pub const FAILED: &str = "The hub tried to read the bed when this print began and the reading failed.";
    pub const COULD_NOT_LOAD: &str = "The bed reading for this print couldn't be loaded just now.";
    pub const TITLE: &str = "The bed it printed on";
    pub const WHEN: &str = "This is the bed as it was when the print began.";
}

/// The five things the hub can say about a print's bed (the phone's `BedMeshRecord.State`).
#[derive(Debug, Clone, Copy, Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub enum BedState {
    Captured,
    Unsupported,
    Unreachable,
    Failed,
    NotRecorded,
}

/// A word we do not know reads as `Failed` (the hub did say something and we cannot read it): never flat, never captured.
pub fn bed_state(status: Option<&str>) -> BedState {
    match status.unwrap_or("not_recorded") {
        "captured" => BedState::Captured,
        "unsupported" => BedState::Unsupported,
        "unreachable" => BedState::Unreachable,
        "not_recorded" => BedState::NotRecorded,
        _ => BedState::Failed,
    }
}

fn words_for(state: BedState) -> Option<&'static str> {
    match state {
        BedState::Captured => None,
        BedState::Unsupported => Some(bed_words::UNSUPPORTED),
        BedState::Unreachable => Some(bed_words::UNREACHABLE),
        BedState::Failed => Some(bed_words::FAILED),
        // The list said captured and the record disagrees: say the reading could not be loaded, never an empty card.
        BedState::NotRecorded => Some(bed_words::COULD_NOT_LOAD),
    }
}

/// On the detail: whether there is a bed section at all, and (when the hub already says why there is no reading) its words.
/// `captured` still has to be fetched. A print with no bed record (`not_recorded`) has no section.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct BedHint {
    pub title: String,
    pub state: BedState,
    pub words: Option<String>,
}

pub fn bed_hint(merged: Option<&LedgerAttempt>) -> Option<BedHint> {
    let state = bed_state(merged?.bed_mesh_status.as_deref());
    if state == BedState::NotRecorded {
        return None;
    }
    Some(BedHint { title: bed_words::TITLE.to_string(), state, words: words_for(state).map(str::to_string) })
}

/// The id the bed is asked for: the merged attempt's, which is the FIRST one (the one that saw the print begin).
pub fn bed_attempt<'a>(mine: &[&'a LedgerAttempt]) -> Option<&'a LedgerAttempt> {
    mine.first().copied()
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct BedView {
    pub title: String,
    /// `captured` (a mesh), one of the three honest "no reading" states, or `couldNotLoad`.
    pub state: String,
    /// Said in place of a picture. Never set for a drawn bed.
    pub words: Option<String>,
    pub mesh: Option<Vec<Vec<f64>>>,
    /// The whole recorded mesh as the hub kept it (`mesh`, `min`, `max`, `probed`, `profile`): what the bed screen draws its
    /// flat map, measured points and numbers from. `mesh` above stays for the still picture.
    pub mesh_data: Option<Value>,
    pub profile: Option<String>,
    pub when_note: Option<String>,
}

fn bed_words_view(state: &str, words: &str) -> BedView {
    BedView {
        title: bed_words::TITLE.to_string(),
        state: state.to_string(),
        words: Some(words.to_string()),
        mesh: None,
        mesh_data: None,
        profile: None,
        when_note: None,
    }
}

/// A rectangle of at least 2 x 2 numbers: one short row is a malformed reply, never drawn (the phone's `BedMesh.isUsable`).
fn usable_mesh(v: Option<&Value>) -> Option<Vec<Vec<f64>>> {
    let rows: Vec<Vec<f64>> = v?
        .as_array()?
        .iter()
        .map(|r| r.as_array().and_then(|r| r.iter().map(Value::as_f64).collect::<Option<Vec<f64>>>()))
        .collect::<Option<_>>()?;
    let cols = rows.first()?.len();
    (rows.len() >= 2 && cols >= 2 && rows.iter().all(|r| r.len() == cols)).then_some(rows)
}

/// The bed for a print. `fetched` is `None` when no fetch was made (the hint already says why there is no reading) and the
/// hub's answer or the reason it could not be had otherwise.
pub fn bed_view(hint: BedState, fetched: Option<Result<Value, String>>) -> BedView {
    if hint != BedState::Captured {
        return bed_words_view(if hint == BedState::NotRecorded { "couldNotLoad" } else { state_word(hint) }, words_for(hint).unwrap_or(bed_words::COULD_NOT_LOAD));
    }
    let Some(Ok(record)) = fetched else {
        return bed_words_view("couldNotLoad", bed_words::COULD_NOT_LOAD);
    };
    let state = bed_state(record.get("status").and_then(Value::as_str));
    if state != BedState::Captured {
        return bed_view(state, None);
    }
    let Some(mesh) = usable_mesh(record.get("mesh").and_then(|m| m.get("mesh"))) else {
        // `captured` with no usable grid degrades to `failed`, never to flat.
        return bed_view(BedState::Failed, None);
    };
    BedView {
        title: bed_words::TITLE.to_string(),
        state: "captured".to_string(),
        words: None,
        mesh: Some(mesh),
        mesh_data: record.get("mesh").cloned(),
        profile: record.get("mesh").and_then(|m| m.get("profile")).and_then(Value::as_str).map(str::to_string),
        when_note: Some(bed_words::WHEN.to_string()),
    }
}

fn state_word(s: BedState) -> &'static str {
    match s {
        BedState::Captured => "captured",
        BedState::Unsupported => "unsupported",
        BedState::Unreachable => "unreachable",
        BedState::Failed => "failed",
        BedState::NotRecorded => "notRecorded",
    }
}

#[cfg(test)]
mod tests;
