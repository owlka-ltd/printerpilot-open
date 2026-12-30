//! ORCASLICER'S CALIBRATION PRINTS, in words and bodies (slice 15a).
//!
//! A port of the phone's `CalibrationModel`, `CalibrationScreen`, `CalibrationTestView`, `CalibrationRules` and
//! `SlicerWire.calibrations` / `.calibrationRun` (`CalibrationView.swift`, `HubModelsCalibration.swift`). The customer
//! picks one of Orca's own tests (temperature tower, flow squares, pressure advance, max volumetric speed, VFA), sets
//! its range, and the hub slices Orca's calibration model with the value changing up the print. Every sentence, every
//! rule about what may be sent and every request body is decided HERE; `Calibration.tsx` draws.
//!
//! THE RULES THIS FILE KEEPS:
//!
//! * **NOTHING HERE PRINTS.** "Slice this test" makes a G-code file on the hub's Mac. Getting it onto the printer is the
//!   customer's own click, "Add to the queue", the queue every slice goes to; the queue's Start is a further click of
//!   his own. This module reaches exactly four hub routes: the list, the slice start, the job poll, and the queue add.
//! * **Listing writes nothing.** Opening the screen, choosing a filament and looking at a test are reads. The one write
//!   that slices is `start_in`, called from the Slice button's click and nowhere else (never on load, on a timer, on a
//!   retry or on a change of choice).
//! * **A refusal is the hub's own words**, reason and fix and its per-setting lines, quoted. The screen's own check
//!   (`problem`) only spares a round trip; the hub checks again and its words win.
//! * **An old hub says so.** A hub from before these routes answers a bare 404, and that gets the too-old sentence. A 404
//!   the hub explains itself ("No such printer.") is quoted instead.
//!
//! THREAT MODEL, stated so nobody reviews it against one it never claimed: this guards against ACCIDENTS (a slice that
//! starts without a click, a double click that sends two, a test started for a filament nobody chose, a print started
//! by a stray button). It is not a defence against a hub that lies.

use std::collections::BTreeMap;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};

use crate::hub::{self, HubError};
use crate::jobs::duration;
use crate::model::Printer;
use crate::slicing::{self, Picks, RawOutput};
use crate::{with_hub, AppState};

/// What he typed for one test's parameters, by key. A key not here is the hub's default.
pub type Values = BTreeMap<String, String>;

/// The phone's timeouts: 60 s for the list (it works the defaults out for the printer), 120 s for the start.
pub const LIST_WAIT: Duration = Duration::from_secs(60);
pub const START_WAIT: Duration = Duration::from_secs(120);

// ------------------------------------------------------------------------------------- words

pub const ENTRY_TITLE: &str = "Calibrate";
pub const ENTRY_TEXT: &str = "OrcaSlicer's calibration prints: temperature, flow, pressure advance, speed limits.";
pub const CONNECT_FIRST: &str = "Connect to your hub first. The Mac makes the calibration prints.";
pub const TOO_OLD: &str = "Your Mac's hub is too old to make calibration prints. Update the PrinterPilot hub on your Mac.";
pub const ASKING: &str = "Asking your Mac which tests it can make\u{2026}";
pub const CANT_TITLE: &str = "Can't make calibration prints";
pub const RETRY: &str = "Try again";
pub const NOT_OFFERED_TITLE: &str = "Not offered";
pub const FOOTER: &str =
    "Each test is OrcaSlicer's own calibration model, sliced on your Mac. Nothing prints until you add it to the queue and start it there.";
pub const FILAMENT_LABEL: &str = "Filament";
pub const FILAMENT_CHOOSE: &str = "Choose\u{2026}";
pub const WHAT_IT_TELLS_YOU: &str = "What it tells you";
pub const HOW_TO_READ: &str = "How to read it";
pub const SETTINGS_TITLE: &str = "Settings for this test";
pub const SLICE_BUTTON: &str = "Slice this test";
pub const SLICING_BUTTON: &str = "Slicing\u{2026}";
pub const SLICING_DEFAULT: &str = "Slicing on your Mac\u{2026}";
pub const READY_TITLE: &str = "Ready to print";
pub const BANDS_TITLE: &str = "What each height is printed with";
pub const SQUARES_TITLE: &str = "Each square's flow";
pub const SEE_LAYERS: &str = "See the layers";
pub const QUEUE_NOTE: &str = "Adding it does not start it. Start it from the queue when the printer is ready.";
pub const BACK: &str = "All tests";
pub const CLOSE: &str = "Close";
pub const NO_JOB_ID: &str = "The hub accepted the slice but did not say which job it is.";
pub const NOT_OFFERED_FOR_PRINTER: &str = "Not offered for this printer.";

pub fn screen_title(printer_name: &str) -> String {
    format!("Calibrate {printer_name}")
}

pub fn queue_button(printer_name: &str) -> String {
    format!("Add to the queue for {printer_name}")
}

pub fn queued_text(printer_name: &str) -> String {
    format!("In the queue for {printer_name}. Start it from the queue when the printer is ready.")
}

pub fn lost_touch(why: &str) -> String {
    format!("Lost touch with the hub ({why}). Your Mac may still be slicing; try again.")
}

/// Every fixed word of the screen, so the webview writes none.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Words {
    pub entry_title: String,
    pub entry_text: String,
    pub asking: String,
    pub cant_title: String,
    pub retry: String,
    pub not_offered_title: String,
    pub footer: String,
    pub filament_label: String,
    pub filament_choose: String,
    pub what_it_tells_you: String,
    pub how_to_read: String,
    pub settings_title: String,
    pub slice_button: String,
    pub slicing_button: String,
    pub see_layers: String,
    pub queue_note: String,
    pub back: String,
    pub close: String,
}

pub fn words() -> Words {
    let s = |t: &str| t.to_string();
    Words {
        entry_title: s(ENTRY_TITLE),
        entry_text: s(ENTRY_TEXT),
        asking: s(ASKING),
        cant_title: s(CANT_TITLE),
        retry: s(RETRY),
        not_offered_title: s(NOT_OFFERED_TITLE),
        footer: s(FOOTER),
        filament_label: s(FILAMENT_LABEL),
        filament_choose: s(FILAMENT_CHOOSE),
        what_it_tells_you: s(WHAT_IT_TELLS_YOU),
        how_to_read: s(HOW_TO_READ),
        settings_title: s(SETTINGS_TITLE),
        slice_button: s(SLICE_BUTTON),
        slicing_button: s(SLICING_BUTTON),
        see_layers: s(SEE_LAYERS),
        queue_note: s(QUEUE_NOTE),
        back: s(BACK),
        close: s(CLOSE),
    }
}

// ------------------------------------------------------------------------------------- the list

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Kind {
    Number,
    Integer,
    Choice,
    Bool,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Choice {
    pub value: String,
    pub label: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ParamView {
    pub key: String,
    pub label: String,
    pub unit: String,
    pub kind: Kind,
    /// The default as text ("230", "0.002", "archimedeanchords", "0"/"1" for a switch).
    pub default_value: String,
    pub min: Option<f64>,
    pub max: Option<f64>,
    pub step: Option<f64>,
    pub multiple_of: Option<f64>,
    pub choices: Vec<Choice>,
    pub help: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct TestView {
    pub id: String,
    pub name: String,
    pub group: String,
    pub what_it_tells_you: String,
    pub how_to_read: String,
    pub available: bool,
    pub why_not: Option<String>,
    pub params: Vec<ParamView>,
    /// The second line of the test's row: what it tells you, or (faded) why it is not offered for this printer.
    pub row_text: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct NotOffered {
    pub id: String,
    pub name: String,
    pub why_not: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ListView {
    pub tests: Vec<TestView>,
    pub not_offered: Vec<NotOffered>,
}

/// A filament the hub lists for the printer. `unverified` is Orca's "could not confirm this fits".
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct FilamentChoice {
    pub name: String,
    pub unverified: Option<String>,
}

/// What the screen shows once it has asked: the printer's filaments, the one chosen, and the tests, or why not.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ScreenView {
    pub title: String,
    pub filaments: Vec<FilamentChoice>,
    pub filament: Option<String>,
    pub list: Option<ListView>,
    /// The sentence on the "Can't make calibration prints" card. The filament row stays when there is one.
    pub failure: Option<String>,
}

/// A value as text, the way the phone reads the hub's JSON: a string as it is, a switch as "1"/"0", a number without a
/// trailing ".0".
fn text_of(v: Option<&Value>) -> String {
    match v {
        Some(Value::String(s)) => s.clone(),
        Some(Value::Bool(b)) => if *b { "1" } else { "0" }.to_string(),
        Some(Value::Number(n)) => {
            if let Some(i) = n.as_i64() {
                i.to_string()
            } else {
                let f = n.as_f64().unwrap_or(0.0);
                if f.fract() == 0.0 && f.abs() < 1e15 { format!("{f:.0}") } else { format!("{f}") }
            }
        }
        _ => String::new(),
    }
}

fn str_of(v: &Value, key: &str) -> Option<String> {
    v.get(key).and_then(Value::as_str).map(str::to_string)
}

/// "wall_loops" -> "Wall loops": the label a parameter gets when the hub sent none (`SettingDef.humanise`).
fn humanise(key: &str) -> String {
    let s = key.replace('_', " ");
    let mut c = s.chars();
    match c.next() {
        Some(f) => f.to_uppercase().collect::<String>() + c.as_str(),
        None => s,
    }
}

fn param_of(p: &Value) -> Option<ParamView> {
    let key = str_of(p, "key")?;
    let choices = p
        .get("choices")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(|c| {
                    let v = c.get("value")?;
                    let value = text_of(Some(v));
                    Some(Choice { label: str_of(c, "label").unwrap_or_else(|| value.clone()), value })
                })
                .collect()
        })
        .unwrap_or_default();
    let kind = match p.get("kind").and_then(Value::as_str) {
        Some("integer") => Kind::Integer,
        Some("choice") => Kind::Choice,
        Some("bool") => Kind::Bool,
        _ => Kind::Number,
    };
    let num = |k: &str| p.get(k).and_then(Value::as_f64);
    Some(ParamView {
        label: str_of(p, "label").unwrap_or_else(|| humanise(&key)),
        unit: str_of(p, "unit").unwrap_or_default(),
        kind,
        default_value: text_of(p.get("default")),
        min: num("min"),
        max: num("max"),
        step: num("step"),
        multiple_of: num("multiple_of"),
        choices,
        help: str_of(p, "help"),
        key,
    })
}

/// Shape the hub's `GET /v1/slicer/calibrations`.
pub fn list_view(v: &Value) -> Result<ListView, String> {
    let o = v.as_object().ok_or_else(|| "The hub's calibration list could not be read: it was not a JSON object.".to_string())?;
    let tests = o
        .get("tests")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(|t| {
                    let id = str_of(t, "id")?;
                    let params = t.get("params").and_then(Value::as_array).map(|p| p.iter().filter_map(param_of).collect()).unwrap_or_default();
                    let available = t.get("available").and_then(Value::as_bool).unwrap_or(true);
                    let why_not = str_of(t, "why_not");
                    let tells = str_of(t, "what_it_tells_you").unwrap_or_default();
                    let row_text = if available { tells.clone() } else { why_not.clone().unwrap_or_else(|| NOT_OFFERED_FOR_PRINTER.to_string()) };
                    Some(TestView {
                        name: str_of(t, "name").unwrap_or_else(|| id.clone()),
                        group: str_of(t, "group").unwrap_or_default(),
                        what_it_tells_you: tells,
                        how_to_read: str_of(t, "how_to_read").unwrap_or_default(),
                        available,
                        why_not,
                        params,
                        row_text,
                        id,
                    })
                })
                .collect()
        })
        .unwrap_or_default();
    let not_offered = o
        .get("not_offered")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(|n| {
                    let id = str_of(n, "id")?;
                    Some(NotOffered { name: str_of(n, "name").unwrap_or_else(|| id.clone()), why_not: str_of(n, "why_not").unwrap_or_default(), id })
                })
                .collect()
        })
        .unwrap_or_default();
    Ok(ListView { tests, not_offered })
}

// ------------------------------------------------------------------------------------- the rules

/// `%g` as the phone prints a limit: a whole number without a decimal point, otherwise six significant digits.
pub fn fmt(v: f64) -> String {
    if v.fract() == 0.0 && v.abs() < 1e15 {
        return format!("{v:.0}");
    }
    let exp = v.abs().log10().floor() as i32;
    let decimals = (5 - exp).max(0) as usize;
    let s = format!("{v:.decimals$}");
    if s.contains('.') { s.trim_end_matches('0').trim_end_matches('.').to_string() } else { s }
}

fn with_unit(p: &ParamView) -> String {
    if p.unit.is_empty() { String::new() } else { format!(" {}", p.unit) }
}

fn parse_number(text: &str) -> Option<f64> {
    text.replace(',', ".").trim().parse::<f64>().ok().filter(|v| v.is_finite())
}

/// Why a typed value cannot be used, or None: not a number, outside the hub's range, not on its step.
/// `CalibrationRules.problem`.
pub fn problem(p: &ParamView, text: &str) -> Option<String> {
    match p.kind {
        Kind::Bool | Kind::Choice => None,
        Kind::Integer | Kind::Number => {
            let Some(v) = parse_number(text) else { return Some(format!("{}: type a number.", p.label)) };
            if p.kind == Kind::Integer && v.round() != v {
                return Some(format!("{}: a whole number.", p.label));
            }
            if let Some(lo) = p.min.filter(|lo| v < *lo) {
                return Some(format!("{}: at least {}{}.", p.label, fmt(lo), with_unit(p)));
            }
            if let Some(hi) = p.max.filter(|hi| v > *hi) {
                return Some(format!("{}: at most {}{}.", p.label, fmt(hi), with_unit(p)));
            }
            if let Some(m) = p.multiple_of.filter(|m| *m > 0.0) {
                if ((v / m).round() * m - v).abs() > 1e-9 {
                    return Some(format!("{}: a multiple of {}.", p.label, fmt(m)));
                }
            }
            None
        }
    }
}

/// What he typed, or the hub's default.
fn value_of<'a>(p: &'a ParamView, values: &'a BTreeMap<String, String>) -> &'a str {
    values.get(&p.key).map(String::as_str).unwrap_or(&p.default_value)
}

/// Every parameter he typed that the hub would refuse, in words. Empty when the test can be sliced.
pub fn problems(test: &TestView, values: &BTreeMap<String, String>) -> Vec<String> {
    test.params.iter().filter_map(|p| problem(p, value_of(p, values))).collect()
}

/// Why "Slice this test" is off, or None. `CalibrationModel.cannotSlice`.
pub fn cannot_slice(test: &TestView, values: &BTreeMap<String, String>, filament: Option<&str>, printer_name: &str, slicing: bool) -> Option<String> {
    if !test.available {
        return Some(test.why_not.clone().unwrap_or_else(|| format!("This test is not offered for {printer_name}.")));
    }
    if filament.map_or(true, str::is_empty) {
        return Some("Choose a filament first.".to_string());
    }
    if slicing {
        return Some("Slicing a test already.".to_string());
    }
    problems(test, values).into_iter().next()
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CheckView {
    pub problems: Vec<String>,
    pub cannot_slice: Option<String>,
}

pub fn check(test: &TestView, values: &BTreeMap<String, String>, filament: Option<&str>, printer_name: &str, slicing: bool) -> CheckView {
    CheckView { problems: problems(test, values), cannot_slice: cannot_slice(test, values, filament, printer_name, slicing) }
}

/// A whole number goes as a whole number, so the body reads the way the phone's does.
fn json_number(v: f64) -> Value {
    if v.fract() == 0.0 && v.abs() < 1e15 { json!(v as i64) } else { json!(v) }
}

/// THE BODY OF `POST /v1/slicer/calibrations/{test}`: numbers as numbers, a switch as a bool, a choice as its value.
/// `machine`, `process` and `vendor` are NOT sent (the phone sends none): the hub works them out for the printer.
pub fn body(printer: &str, filament: &str, params: &[ParamView], values: &BTreeMap<String, String>) -> Value {
    let mut p = Map::new();
    for d in params {
        let v = value_of(d, values);
        match d.kind {
            Kind::Integer => {
                if let Some(n) = parse_number(v).filter(|n| n.round() == *n) {
                    p.insert(d.key.clone(), json!(n as i64));
                }
            }
            Kind::Number => {
                if let Some(n) = parse_number(v) {
                    p.insert(d.key.clone(), json_number(n));
                }
            }
            Kind::Bool => {
                p.insert(d.key.clone(), json!(v == "1" || v.eq_ignore_ascii_case("true")));
            }
            Kind::Choice => {
                p.insert(d.key.clone(), json!(v));
            }
        }
    }
    json!({"printer": printer, "filament": filament, "params": Value::Object(p)})
}

// ------------------------------------------------------------------------------------- the job

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Verified {
    pub message: String,
    /// False when the hub's own check found the steps are NOT in the G-code.
    pub ok: Option<bool>,
}

/// What the hub says the print will contain (`request.calibration` on the job).
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RunView {
    /// "0 to 10 mm: 230 \u{00B0}C", one per height band.
    pub bands: Vec<String>,
    /// "+5: flow ratio 1.050", one per square, lowest ratio first.
    pub squares: Vec<String>,
    pub verified: Option<Verified>,
    pub notes: Vec<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Ready {
    pub title: String,
    /// "1h 2m \u{00B7} 36 g of filament", only the parts the hub reported.
    pub summary: Option<String>,
    pub run: Option<RunView>,
    pub warnings: Vec<String>,
    /// False when Orca did not say where it saved the G-code: there is then nothing to queue.
    pub can_queue: bool,
    pub no_gcode: Option<String>,
    /// "Add to the queue for Acme A1".
    pub queue_label: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum CalJob {
    #[serde(rename_all = "camelCase")]
    Running {
        /// The hub's own message, else "Slicing on your Mac\u{2026}".
        text: String,
        elapsed: String,
        /// 0..1, only when Orca reported a percentage.
        progress: Option<f64>,
    },
    #[serde(rename_all = "camelCase")]
    Ready(Ready),
    /// Same shape as the slice screen's failed card: the hub's typed error, Orca's own words, Orca's own output.
    #[serde(rename_all = "camelCase")]
    Failed { title: String, message: String, said: Option<String>, raw: Option<RawOutput> },
    #[serde(rename_all = "camelCase")]
    Lost { title: String, text: String },
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Started {
    pub job_id: String,
    pub view: CalJob,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Queued {
    pub text: String,
}

fn band_line(b: &Value) -> Option<String> {
    let from = b.get("from_mm")?.as_f64()?;
    let to = b.get("to_mm")?.as_f64()?;
    let unit = str_of(b, "unit").unwrap_or_default();
    // The setting's own value when the band sets one (`SettingValue.plainText`: a list is joined), else the value + unit.
    let from_setting = b.get("setting").and_then(|s| s.get("value")).and_then(|v| match v {
        Value::Array(a) => Some(a.iter().map(|x| text_of(Some(x))).collect::<Vec<_>>().join(", ")),
        Value::String(_) | Value::Number(_) | Value::Bool(_) => Some(text_of(Some(v))),
        _ => None,
    });
    let value = from_setting
        .or_else(|| b.get("value").and_then(Value::as_f64).map(|v| format!("{}{}", fmt(v), if unit.is_empty() { String::new() } else { format!(" {unit}") })))
        .unwrap_or_else(|| "?".to_string());
    Some(format!("{} to {} mm: {}", fmt(from), fmt(to), value))
}

fn run_view(c: &Value) -> Option<RunView> {
    c.get("test").and_then(Value::as_str)?;
    let bands = c.get("bands").and_then(Value::as_array).map(|a| a.iter().filter_map(band_line).collect()).unwrap_or_default();
    let mut squares: Vec<(String, f64)> = c
        .get("per_object")
        .and_then(Value::as_object)
        .map(|o| {
            o.iter()
                .filter_map(|(k, v)| {
                    let r = v.get("print_flow_ratio")?;
                    let ratio = r.as_f64().or_else(|| r.as_str().and_then(|s| s.parse().ok()))?;
                    Some((k.clone(), ratio))
                })
                .collect()
        })
        .unwrap_or_default();
    squares.sort_by(|a, b| a.1.partial_cmp(&b.1).unwrap_or(std::cmp::Ordering::Equal));
    let verified = c.get("verified").and_then(|v| {
        let message = str_of(v, "message")?;
        Some(Verified { message, ok: v.get("ok").and_then(Value::as_bool) })
    });
    let notes = match c.get("notes") {
        Some(Value::Array(a)) => a.iter().filter_map(|n| n.as_str().map(str::to_string)).collect(),
        Some(Value::String(s)) => vec![s.clone()],
        _ => Vec::new(),
    };
    Some(RunView { bands, squares: squares.into_iter().map(|(n, r)| format!("{n}: flow ratio {r:.3}")).collect(), verified, notes })
}

fn elapsed(s: f64) -> String {
    let t = s.round().max(0.0) as i64;
    if t >= 60 { format!("{}m {}s", t / 60, t % 60) } else { format!("{t}s") }
}

/// Shape the hub's `GET /v1/slicer/jobs/{id}` for a calibration job. A failed job is quoted by the slice screen's own
/// reader (`slicing::job_view`: the hub's typed message, else its progress message), because that is the hub's words.
pub fn job_view(job: &Value, printer_name: &str) -> Result<CalJob, String> {
    let state = job.get("state").and_then(Value::as_str).unwrap_or("");
    let progress = job.get("progress");
    let message = progress.and_then(|p| str_of(p, "message")).unwrap_or_default();
    if state == "queued" || state == "running" {
        return Ok(CalJob::Running {
            text: if message.is_empty() { SLICING_DEFAULT.to_string() } else { message },
            elapsed: elapsed(progress.and_then(|p| p.get("elapsed_s")).and_then(Value::as_f64).unwrap_or(0.0)),
            progress: progress.and_then(|p| p.get("percent")).and_then(Value::as_f64).map(|p| p.clamp(0.0, 100.0) / 100.0),
        });
    }
    let result = job.get("result").filter(|r| r.is_object());
    let succeeded = (state == "done" || state == "done_with_violations") && result.and_then(|r| r.get("ok")).and_then(Value::as_bool) == Some(true);
    if !succeeded {
        return match slicing::job_view(job, printer_name)? {
            slicing::JobView::Failed { title, message, said, raw } => Ok(CalJob::Failed { title, message, said, raw }),
            // `job_view` only returns anything else for a job that did succeed, which this is not.
            _ => Ok(CalJob::Failed { title: "This didn't slice".to_string(), message: "The slice did not finish.".to_string(), said: None, raw: None }),
        };
    }
    let r = result.expect("succeeded implies a result");
    let time = r.get("predicted_time_s").and_then(Value::as_f64).map(duration);
    let grams = r.get("filament_g").and_then(Value::as_f64).map(|g| format!("{g:.0} g of filament"));
    let summary = [time, grams].into_iter().flatten().collect::<Vec<_>>().join(" \u{00B7} ");
    let has_gcode = r.get("gcode_path").and_then(Value::as_str).map_or(false, |p| !p.is_empty());
    let warnings = job.get("warnings").and_then(Value::as_array).map(|a| a.iter().filter_map(|w| w.as_str().map(str::to_string)).collect()).unwrap_or_default();
    Ok(CalJob::Ready(Ready {
        title: READY_TITLE.to_string(),
        summary: (!summary.is_empty()).then_some(summary),
        run: job.get("request").and_then(|q| q.get("calibration")).and_then(run_view),
        warnings,
        can_queue: has_gcode,
        no_gcode: (!has_gcode).then(|| slicing::NO_GCODE.to_string()),
        queue_label: queue_button(if printer_name.is_empty() { "your printer" } else { printer_name }),
    }))
}

// ------------------------------------------------------------------------------------- talking to the hub

/// Say "too old" for a hub that has no such route; quote every other refusal.
fn old_hub_aware(e: HubError) -> HubError {
    if hub::is_route_missing(&e) { HubError::Other(TOO_OLD.to_string()) } else { e }
}

/// Is there a hub to talk to at all? Mints nothing the call itself would not.
fn connected(state: &AppState) -> bool {
    state.relay_link().is_some() || state.token().is_ok()
}

fn printer_stub(id: &str, name: &str) -> Printer {
    Printer { id: id.to_string(), name: name.to_string(), ..Default::default() }
}

/// The printer's filaments and the one to start on, from the hub's presets for it. Empty when Orca ships no profile for
/// the printer (the phone's `hasNoProfiles`) or when the hub would not say: the screen then asks for the tests with no
/// filament and says "Choose a filament first." beside the button.
fn filaments_of(presets: &Value, printer_id: &str, printer_name: &str) -> (Vec<FilamentChoice>, Option<String>) {
    let stub = printer_stub(printer_id, printer_name);
    let Ok(view) = slicing::setup(&[], &stub, presets, &Picks::default()) else { return (Vec::new(), None) };
    if view.no_profiles.is_some() {
        return (Vec::new(), None);
    }
    match view.presets.into_iter().find(|l| l.id == "filament") {
        Some(l) => (l.options.into_iter().map(|o| FilamentChoice { name: o.name, unverified: o.unverified }).collect(), l.chosen),
        None => (Vec::new(), None),
    }
}

async fn read_list(state: &AppState, printer_id: &str, filament: Option<&str>) -> Result<ListView, String> {
    let (id, f) = (printer_id.to_string(), filament.map(str::to_string));
    let v = with_hub(state, move |h| {
        let (id, f) = (id.clone(), f.clone());
        async move { h.patient(LIST_WAIT).slicer_calibrations(&id, f.as_deref()).await.map_err(old_hub_aware) }
    })
    .await?;
    list_view(&v)
}

fn failed_screen(printer_name: &str, filaments: Vec<FilamentChoice>, filament: Option<String>, why: String) -> ScreenView {
    ScreenView { title: screen_title(printer_name), filaments, filament, list: None, failure: Some(why) }
}

/// OPEN THE SCREEN. READS ONLY: the printer's filaments (the tests' defaults follow the filament), then the tests.
pub async fn open_in(state: &AppState, printer_id: &str, printer_name: &str) -> ScreenView {
    open_when(state, connected(state), printer_id, printer_name).await
}

/// `open_in` with the connection question answered by the caller, so "no hub to talk to" is testable without a machine
/// that has none.
pub async fn open_when(state: &AppState, connected: bool, printer_id: &str, printer_name: &str) -> ScreenView {
    if !connected {
        return failed_screen(printer_name, Vec::new(), None, CONNECT_FIRST.to_string());
    }
    let id = printer_id.to_string();
    let presets = with_hub(state, move |h| {
        let id = id.clone();
        async move { h.slicer_presets(&id).await }
    })
    .await;
    let (filaments, filament) = presets.map(|p| filaments_of(&p, printer_id, printer_name)).unwrap_or_default();
    tests_when(state, true, printer_id, printer_name, filaments, filament).await
}

/// ASK FOR THE TESTS AGAIN (a new filament, or "Try again"). READS ONLY.
pub async fn tests_in(state: &AppState, printer_id: &str, printer_name: &str, filaments: Vec<FilamentChoice>, filament: Option<String>) -> ScreenView {
    tests_when(state, connected(state), printer_id, printer_name, filaments, filament).await
}

pub async fn tests_when(
    state: &AppState,
    connected: bool,
    printer_id: &str,
    printer_name: &str,
    filaments: Vec<FilamentChoice>,
    filament: Option<String>,
) -> ScreenView {
    if !connected {
        return failed_screen(printer_name, filaments, filament, CONNECT_FIRST.to_string());
    }
    match read_list(state, printer_id, filament.as_deref()).await {
        Ok(list) => ScreenView { title: screen_title(printer_name), filaments, filament, list: Some(list), failure: None },
        Err(why) => failed_screen(printer_name, filaments, filament, why),
    }
}

/// SLICE A TEST. Called from exactly one place, the Slice button's click. It makes a file on the hub's Mac and touches no
/// printer; the hub runs one slice at a time and it is CPU-heavy, so nothing calls this on a timer, on load or on a retry.
pub async fn start_in(
    state: &AppState,
    printer_id: &str,
    printer_name: &str,
    test: &TestView,
    filament: Option<&str>,
    values: &BTreeMap<String, String>,
) -> Result<Started, String> {
    // The screen disables the button for each of these; this is the same check where it cannot be skipped.
    if let Some(why) = cannot_slice(test, values, filament, printer_name, false) {
        return Err(why);
    }
    let filament = filament.unwrap_or_default();
    let payload = body(printer_id, filament, &test.params, values);
    let id = test.id.clone();
    let job = with_hub(state, move |h| {
        let (id, payload) = (id.clone(), payload.clone());
        async move { h.patient(START_WAIT).slicer_calibration_start(&id, payload).await.map_err(old_hub_aware) }
    })
    .await?;
    let job_id = slicing::job_id_of(&job).ok_or_else(|| NO_JOB_ID.to_string())?;
    Ok(Started { job_id, view: job_view(&job, printer_name)? })
}

/// Where the slice is. A READ. A hub that has forgotten the job, or has stopped answering for `slicing::MAX_MISSES` polls
/// in a row, gives the "lost" view; a single bad poll is an error the screen ignores.
pub async fn job_in(state: &AppState, job_id: &str, printer_name: &str) -> Result<CalJob, String> {
    let id = job_id.to_string();
    let got = with_hub(state, move |h| {
        let id = id.clone();
        async move {
            match h.slicer_job(&id).await {
                Ok(v) => Ok(Some(v)),
                Err(HubError::Refused { status: 404, .. }) => Ok(None),
                Err(e) => Err(e),
            }
        }
    })
    .await;
    let forget = || {
        state.slice_misses.lock().unwrap().remove(job_id);
    };
    match got {
        Ok(Some(v)) => {
            forget();
            job_view(&v, printer_name)
        }
        Ok(None) => {
            forget();
            Ok(CalJob::Lost { title: slicing::LOST_TITLE.to_string(), text: slicing::FORGOTTEN.to_string() })
        }
        Err(why) => {
            let n = {
                let mut m = state.slice_misses.lock().unwrap();
                let n = m.entry(job_id.to_string()).or_insert(0);
                *n += 1;
                *n
            };
            if n >= slicing::MAX_MISSES {
                forget();
                Ok(CalJob::Lost { title: slicing::LOST_TITLE.to_string(), text: lost_touch(&why) })
            } else {
                Err(why)
            }
        }
    }
}

/// THE CUSTOMER'S OWN CLICK: the finished test goes into the queue for this printer, as every slice does. It does not
/// start printing; the queue's Start does that, when he clicks it. The path is read off the hub's own record of the job,
/// never taken from the screen, so this cannot queue any other file.
pub async fn add_to_queue_in(state: &AppState, job_id: &str, printer_id: &str, printer_name: &str, test_name: &str) -> Result<Queued, String> {
    let a = [job_id, printer_id, test_name].map(str::to_string);
    with_hub(state, move |h| {
        let [job_id, printer_id, name] = a.clone();
        async move {
            let job = h.slicer_job(&job_id).await?;
            let path = slicing::gcode_of(&job).ok_or_else(|| HubError::Other(slicing::NO_GCODE.to_string()))?;
            let name = if name.trim().is_empty() { "Calibration".to_string() } else { name };
            match h.queue_add_named(&path, &printer_id, &name).await {
                Err(e) if hub::is_route_missing(&e) => Err(HubError::Other(slicing::NO_QUEUE.to_string())),
                Err(e) => Err(e),
                Ok(_) => Ok(()),
            }
        }
    })
    .await?;
    Ok(Queued { text: queued_text(printer_name) })
}

#[cfg(test)]
mod tests;
