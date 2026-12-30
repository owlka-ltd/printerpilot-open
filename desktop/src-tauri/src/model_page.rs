//! THE ONE MODEL PAGE (redesign, mockups mac-07, mac-08, mac-09, mac-10, mac-16): Model, Settings, Preview and one button. This file
//! holds the words, the request bodies and the slicing run's steps; `src/ModelPage.tsx` draws, and `src/modelPageLogic.ts` holds the
//! page's own state machine (which step, which button, what was confirmed).
//!
//! WHAT IT TALKS TO, all routes the hub already has:
//!
//! | Route | Used for |
//! | --- | --- |
//! | `GET/PUT/DELETE /v1/model-page?key=` | the page's state, kept on the hub per model so the Mac picks up where the phone left off |
//! | `GET /v1/printers/{id}` | what the printer REPORTS as loaded (its `materials`), and its camera, state and name. A read |
//! | `POST /v1/adapt/inspect` | the file's colours and, per printer, the hub's suggested match to the loaded colours. A read |
//! | `POST /v1/adapt/apply` | `slice: false`: prepare the file for the printer, with the confirmed colours and the changed settings |
//! | `POST /v1/adapt/copies` | copies or fill the plate, on the prepared file, before it is sliced |
//! | `POST /v1/adapt/jobs/{id}/slice` | slice it. Reached only from `run_poll` after a run the customer started with Slice |
//! | `GET /v1/files/gcode/settings?path=` | the sliced file's bed temperature, for the 50 degree check. A read |
//! | `POST /v1/queue` `{adapt_job, printer}` | add the sliced file to that printer's queue. Starts nothing |
//!
//! THE USER'S RULES THIS FILE KEEPS, each a test in `model_page/tests.rs`:
//!
//! * **Nothing slices unasked**. A run begins only in `begin_run`, which the Slice button reaches, and every apply says `"slice":
//!   false`; the one slice request is made by the run after the file is prepared.
//! * **Once only.** A second press while a run for the same file is going returns THAT run (`begin_run`), never a second
//!   one: the hub runs one slice at a time and a double click must not queue two.
//! * **The colours follow what the printer reports** (the white-newts lesson). The heads drawn are the printer's own `materials`,
//!   read just now, and `fingerprint` changes when any of them does, so the page clears a confirmation made against an older report.
//! * **No unnecessary brim**: nothing here adds a setting. A changed setting is sent only because he changed it.
//! * **The 50 degree floor** is the hub's: a queue or start under 50 is refused there. This file only SAYS the bed it read.
//!
//! THREAT MODEL: accidents (a slice nobody pressed, two slices from one double click, a colour match made against a stale
//! report). Not a hub that lies.

use std::collections::{BTreeMap, HashMap};
use std::sync::{Mutex, OnceLock};

use serde::Serialize;
use serde_json::{json, Map, Value};

use crate::make::{self, AdaptResult, Job};
use crate::model::Printer;

// ------------------------------------------------------------------------------------------- kept on the hub

/// The hub keeps at most this much state per page (`model_pages.MAX_BYTES`).
pub const MAX_STATE_BYTES: usize = 64 * 1024;
pub const STEPS: [&str; 3] = ["model", "settings", "preview"];

/// `/v1/model-page?key=<key>`, the key percent-encoded.
pub fn kept_path(key: &str) -> String {
    format!("/v1/model-page?key={}", crate::hub::encode_query_value(key))
}

/// `PUT /v1/model-page` `{key, state}`. Refused here, before anything is sent, when the hub would refuse it.
pub fn put_body(key: &str, state: &Value) -> Result<Value, String> {
    if key.trim().is_empty() {
        return Err("This model has no name to keep its page under.".into());
    }
    let Some(o) = state.as_object() else { return Err("The page could not be kept.".into()) };
    if let Some(step) = o.get("step") {
        if !step.as_str().map_or(false, |s| STEPS.contains(&s)) {
            return Err("The page could not be kept.".into());
        }
    }
    if serde_json::to_vec(state).map(|b| b.len()).unwrap_or(usize::MAX) > MAX_STATE_BYTES {
        return Err("The page is too big to keep. Close it and open the model again.".into());
    }
    Ok(json!({ "key": key, "state": state }))
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Kept {
    pub state: Value,
    /// When the hub last heard of it ("2025-02-02T21:40:00Z"), so the page can say where it picks up from.
    pub updated_at: Option<String>,
}

/// The hub's `GET` answer. `None`: nothing kept (a 404), or an answer with no state in it.
pub fn read_kept(doc: &Value) -> Option<Kept> {
    let state = doc.get("state").filter(|s| s.is_object())?.clone();
    Some(Kept { state, updated_at: doc.get("updated_at").and_then(Value::as_str).map(str::to_string) })
}

// ------------------------------------------------------------------------------------------- what is loaded

/// One head (or tray) as the printer reports it now.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Head {
    /// The tool number the hub's colour map uses (0-based, `adapt` targets' `slot`).
    pub tool: i64,
    /// "Head 2", "Tray 3", or "Loaded" for a printer with one.
    pub label: String,
    /// `#RRGGBB`, or None when the printer did not say: drawn hollow, never as white.
    pub colour: Option<String>,
    /// "Red", from the colour itself; None when there is none.
    pub colour_name: Option<String>,
    pub material: Option<String>,
    /// "Head 2 · Red PLA".
    pub text: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Loaded {
    pub printer_id: String,
    pub printer_name: String,
    /// "U1": the name without the brand, as the mockups say it.
    pub short_name: String,
    pub heads: Vec<Head>,
    /// "The U1 reports head 1 White, 2 Red, 3 Green, 4 Black." None when it reports nothing.
    pub sentence: Option<String>,
    /// Changes whenever any head's colour or material does: a confirmation made against another one is cleared.
    pub fingerprint: String,
    /// "Ready", "Printing", "Offline".
    pub state_word: String,
    pub can_start_now: bool,
    /// Why Print now is not offered, in words (the printer is busy or offline). None when it is.
    pub why_not_now: Option<String>,
    /// The printer's own camera, for the plate check. None when it has none.
    pub camera_id: Option<String>,
    /// The plate-check picture is cropped: keep the top of it (the hub's `keep`).
    pub camera_keep_top: bool,
    pub online: bool,
}

fn cap(s: &str) -> String {
    let mut c = s.chars();
    match c.next() {
        Some(f) => f.to_uppercase().collect::<String>() + c.as_str(),
        None => String::new(),
    }
}

pub fn colour_name(hex: Option<&str>) -> Option<String> {
    hex.and_then(|h| crate::jobs::words::colour(h)).map(|w| cap(&w))
}

fn clean_hex(v: Option<&Value>) -> Option<String> {
    let t = v?.as_str()?.trim();
    let h = t.strip_prefix('#').unwrap_or(t);
    let h = if h.len() == 8 { &h[..6] } else { h };
    (h.len() == 6 && h.chars().all(|c| c.is_ascii_hexdigit())).then(|| format!("#{}", h.to_ascii_uppercase()))
}

/// "Snapmaker U1" -> "U1", "Sovol SV08 Max" -> "SV08 Max", "Bambu H3C" -> "H3C". A one-word name is itself.
pub fn short_name(name: &str, brand: Option<&str>) -> String {
    let name = name.trim();
    let mut words = name.split_whitespace();
    let first = words.next().unwrap_or("");
    let rest: Vec<&str> = words.collect();
    let brandish = brand.map_or(false, |b| b.eq_ignore_ascii_case(first))
        || ["snapmaker", "sovol", "bambu", "prusa", "creality", "voron", "elegoo", "anycubic", "qidi"].contains(&first.to_ascii_lowercase().as_str());
    if brandish && !rest.is_empty() {
        rest.join(" ")
    } else {
        name.to_string()
    }
}

/// WHICH SLOT a reported filament is: the hub's `slot` (what its colour suggestion and the slice's colour map are keyed by),
/// else `tool`, else its place in the list. NOT `tool` first: every tray of a Bambu AMS on a one-nozzle printer reports
/// `tool: 0`, so keying by tool made all four trays one head, the hub's suggestion for tray 2 matched nothing, and picking
/// tray 3 sent tray 1 (found by the Mac UX sweep).
fn slot_of(m: &Value, n: usize) -> i64 {
    m.get("slot").and_then(Value::as_i64).or_else(|| m.get("tool").and_then(Value::as_i64)).unwrap_or(n as i64)
}

/// The colour a slot reports, or None when it does not really say: an untagged slot reporting opaque white is what a blank
/// spool looks like, not a white spool (the hub's own rule, `adapt/engine.py` `_colour_mapping`; the user's rule: a blank-RFID
/// slot shows, never white PLA).
///
/// EXCEPT a head that keeps its own record of its reel, the Snapmaker U1 (the hub marks those slots with `official`): its white
/// is the white set on the printer's own screen, and the printer's head report is the truth (printer-safety, FILE COLOURS MUST
/// MATCH). Real-maker check: Make called the U1's white head 2 "colour not known" while the U1's own page showed white. Same
/// rule as the hub's `materials.colour_reported`.
fn reported_colour(m: &Value) -> Option<String> {
    let c = clean_hex(m.get("colour_hex"))?;
    let tagged = m.get("spool_id").map_or(false, |v| !v.is_null() && v.as_str() != Some(""));
    let own_record = m.get("official").map_or(false, |v| !v.is_null());
    (tagged || own_record || c != "#FFFFFF").then_some(c)
}

/// What the printer reports is loaded, from `GET /v1/printers/{id}`.
pub fn loaded(p: &Printer) -> Loaded {
    let name = p.display_name();
    let short = short_name(&name, p.brand.as_deref());
    let items: Vec<&Value> = p.materials.iter().filter(|m| m.is_object()).collect();
    let bambu = p.family.as_deref() == Some("bambu");
    let word = if items.len() <= 1 { "Loaded" } else if bambu { "Tray" } else { "Head" };
    let heads: Vec<Head> = items
        .iter()
        .enumerate()
        .map(|(n, m)| {
            let tool = slot_of(m, n);
            let colour = reported_colour(m);
            let colour_name = colour_name(colour.as_deref());
            let material = m.get("type").and_then(Value::as_str).map(str::trim).filter(|t| !t.is_empty()).map(str::to_string);
            let label = if word == "Loaded" { word.to_string() } else { format!("{word} {}", n + 1) };
            let what = match (&colour_name, &material) {
                (Some(c), Some(t)) => format!("{c} {t}"),
                (Some(c), None) => c.clone(),
                (None, Some(t)) => format!("{t}, colour not known"),
                (None, None) => "nothing reported".to_string(),
            };
            Head { tool, text: format!("{label} · {what}"), label, colour, colour_name, material }
        })
        .collect();
    let sentence = (!heads.is_empty()).then(|| {
        if heads.len() == 1 {
            let h = &heads[0];
            format!("The {short} reports {} loaded.", h.colour_name.clone().map(|c| format!("{} {}", c.to_lowercase(), h.material.clone().unwrap_or_default()).trim().to_string()).unwrap_or_else(|| "a filament of unknown colour".into()))
        } else {
            let parts: Vec<String> = heads
                .iter()
                .enumerate()
                .map(|(n, h)| {
                    let c = h.colour_name.clone().unwrap_or_else(|| "not known".into());
                    if n == 0 { format!("{} 1 {c}", word.to_lowercase()) } else { format!("{} {c}", n + 1) }
                })
                .collect();
            format!("The {short} reports {}.", parts.join(", "))
        }
    });
    let fingerprint = items
        .iter()
        .enumerate()
        .map(|(n, m)| {
            format!(
                "{}:{}:{}",
                slot_of(m, n),
                clean_hex(m.get("colour_hex")).unwrap_or_default(),
                m.get("type").and_then(Value::as_str).unwrap_or("").trim().to_ascii_uppercase()
            )
        })
        .collect::<Vec<_>>()
        .join("|");
    Loaded {
        printer_id: p.id.clone(),
        printer_name: name,
        short_name: short,
        heads,
        sentence,
        fingerprint,
        state_word: if p.online { p.state.label().to_string() } else { "Offline".to_string() },
        can_start_now: p.can_start_now(),
        why_not_now: p.why_not_startable(),
        camera_id: p.cameras.iter().find(|c| !c.id.is_empty()).map(|c| c.id.clone()),
        camera_keep_top: p.cameras.iter().find(|c| !c.id.is_empty()).is_some_and(|c| c.keeps_top()),
        online: p.online,
    }
}

// ------------------------------------------------------------------------------------------- the file's colours, per printer

/// One colour the FILE uses (1-based, as the file counts them).
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FileColour {
    pub number: i64,
    pub colour: Option<String>,
    /// "Red"; "Colour 2" when the file gives no colour.
    pub name: String,
}

/// What one printer can do with the file, from `POST /v1/adapt/inspect`.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PrinterFit {
    pub printer_id: String,
    pub name: String,
    /// The hub can prepare it for this printer as it is.
    pub fits: bool,
    /// The hub's own sentence when it cannot (or the offer when it can).
    pub note: Option<String>,
    /// The hub's suggested head for each file colour ("1" -> 0). Empty: the file is one colour, or nothing is loaded.
    pub suggested: BTreeMap<String, i64>,
    /// The hub's sentence about how it matched ("I matched each colour to the closest one you have loaded.").
    pub basis_sentence: Option<String>,
    /// The hub offers "in one colour" (the printer holds fewer colours than the file).
    pub one_colour_offered: bool,
    /// The machine and print presets the hub will use for this printer, when it says (would_change.profile).
    pub machine: Option<String>,
    pub process: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Inspected {
    pub colours: Vec<FileColour>,
    /// The one colour the model prints in, by number, when the hub says it uses only one of those the project lists.
    pub only_colour: Option<i64>,
    /// The material that colour (or the only one listed) is made for, as the file names it ("PETG").
    pub material: Option<String>,
    pub printers: Vec<PrinterFit>,
    /// "All 3 printers", "SV08 Max only", "None of your printers".
    pub fits_text: String,
    /// The size the hub measured ("38 × 112 mm, 112 mm tall"), when it did.
    pub size_text: Option<String>,
    /// The designer's or the file's title, when the file names one.
    pub designer: Option<String>,
}

fn mm(v: f64) -> String {
    if (v - v.round()).abs() < 0.05 { format!("{}", v.round() as i64) } else { format!("{v:.1}") }
}

pub fn inspected(raw: &Value) -> Inspected {
    let origin = raw.get("origin").cloned().unwrap_or(Value::Null);
    let file_hex: Vec<Option<String>> = origin
        .get("filament_colours")
        .and_then(Value::as_array)
        .map(|a| a.iter().map(|c| clean_hex(Some(c))).collect())
        .unwrap_or_default();
    let insp = make::read_inspection(raw);
    // The file's colours: the origin's list, else the first printer's sources (an STL has none: one colour).
    let mut colours: Vec<FileColour> = file_hex
        .iter()
        .enumerate()
        .map(|(n, c)| FileColour { number: n as i64 + 1, name: colour_name(c.as_deref()).unwrap_or_else(|| format!("Colour {}", n + 1)), colour: c.clone() })
        .collect();
    if colours.is_empty() {
        if let Some(src) = insp.printers.iter().find_map(|p| {
            let s = p.colour_mapping.as_ref().map(|m| m.sources.clone()).unwrap_or_else(|| p.measurement.sources.clone());
            (!s.is_empty()).then_some(s)
        }) {
            colours = src
                .iter()
                .map(|s| FileColour { number: s.slot, name: colour_name(s.colour.as_deref()).unwrap_or_else(|| format!("Colour {}", s.slot)), colour: s.colour.clone() })
                .collect();
        }
    }
    let raw_printers = raw.get("printers").and_then(Value::as_array).cloned().unwrap_or_default();
    let printers: Vec<PrinterFit> = insp
        .printers
        .iter()
        .map(|p| {
            let rp = raw_printers.iter().find(|r| r.get("id").and_then(Value::as_str) == Some(p.id.as_str())).cloned().unwrap_or(Value::Null);
            let profile = rp.get("would_change").and_then(|w| w.get("profile")).cloned().unwrap_or(Value::Null);
            let fits = matches!(p.status.as_deref(), Some("ready_to_adapt") | Some("ready") | Some("native") | Some("fits")) || p.already_native;
            let suggested = p.colour_mapping.as_ref().map(|m| m.suggested.clone()).unwrap_or_else(|| p.measurement.suggested.clone());
            PrinterFit {
                printer_id: p.id.clone(),
                name: p.name.clone(),
                fits,
                note: if fits { None } else { p.reason.clone() },
                suggested: suggested.into_iter().collect(),
                basis_sentence: p.colour_mapping.as_ref().and_then(|m| m.basis_sentence.clone()),
                one_colour_offered: p.options.iter().any(|o| o == make::ONE_COLOUR),
                machine: profile.get("machine").and_then(Value::as_str).map(str::to_string),
                process: profile.get("process").and_then(Value::as_str).map(str::to_string),
            }
        })
        .collect();
    let n = printers.len();
    let fitting: Vec<&PrinterFit> = printers.iter().filter(|p| p.fits).collect();
    let fits_text = match (fitting.len(), n) {
        (_, 0) => "No printers yet".to_string(),
        (0, _) => "None of your printers as it is".to_string(),
        (k, n) if k == n && n == 1 => format!("Your {}", fitting[0].name),
        (k, n) if k == n && n == 2 => "Both printers".to_string(),
        (k, n) if k == n => format!("All {n} printers"),
        (1, _) => format!("{} only", fitting[0].name),
        (_, _) => fitting.iter().map(|p| p.name.clone()).collect::<Vec<_>>().join(" and "),
    };
    let model = raw.get("model").cloned().unwrap_or(Value::Null);
    let size_text = match (model.get("widest_mm").and_then(Value::as_f64), model.get("tallest_mm").and_then(Value::as_f64)) {
        (Some(w), Some(t)) => Some(format!("{} mm wide, {} mm tall", mm(w), mm(t))),
        (None, Some(t)) => Some(format!("{} mm tall", mm(t))),
        _ => None,
    };
    let only_colour = raw.get("colours_used").and_then(Value::as_array).filter(|u| u.len() == 1).and_then(|u| u[0].as_i64());
    let types: Vec<&str> = origin.get("filament_types").and_then(Value::as_array).map(|a| a.iter().filter_map(Value::as_str).collect()).unwrap_or_default();
    let at = only_colour.filter(|n| *n >= 1 && *n as usize <= types.len()).map(|n| n as usize - 1).or((types.len() == 1).then_some(0));
    let material = at.map(|i| types[i].trim().to_string()).filter(|t| !t.is_empty());
    Inspected {
        colours,
        only_colour,
        material,
        printers,
        fits_text,
        size_text,
        designer: origin.get("designer").and_then(Value::as_str).filter(|d| !d.trim().is_empty()).map(str::to_string),
    }
}

// ------------------------------------------------------------------------------------------- slicing it: one run

/// File colour (1-based, as text) -> head (0-based).
pub type ColourMap = BTreeMap<String, i64>;
/// The settings he changed, key -> values.
pub type Edits = BTreeMap<String, Vec<String>>;

/// What the Slice button sends, besides the file.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Ask {
    pub path: String,
    pub name: String,
    pub printer_id: String,
    pub printer_name: String,
    /// File colour (1-based, as text) -> head (0-based). None: one colour, nothing to map.
    pub colour_map: Option<BTreeMap<String, i64>>,
    /// He changed the hub's suggestion by hand (a statement about what is in his heads).
    pub told: bool,
    /// The settings he changed, key -> values (one per extruder for the settings that hold several).
    pub edits: BTreeMap<String, Vec<String>>,
    pub copies: u32,
    pub fill: bool,
    pub one_colour: bool,
    /// The print profile he chose (the preset search), by name. None: the hub chooses, as before.
    pub process: Option<String>,
    /// The filament profile he chose, for every colour. None: each head's own.
    pub filament: Option<String>,
}

/// The reason sent with each setting he changed himself on this page.
pub const CHANGED_BY_HIM: &str = "You changed this setting yourself on the model page.";

/// `POST /v1/adapt/apply`: ALWAYS `slice: false`. Changed settings ride as `asked` (the hub replays them with no AI call and
/// checks each one like any other change); none is added that he did not change.
pub fn apply_body(a: &Ask) -> Value {
    let mut o = Map::new();
    o.insert("path".into(), json!(a.path));
    o.insert("printer".into(), json!(a.printer_id));
    if a.one_colour {
        o.insert("option".into(), json!(make::ONE_COLOUR));
    } else if let Some(m) = a.colour_map.as_ref().filter(|m| !m.is_empty()) {
        o.insert("colour_map".into(), json!(m));
        if a.told {
            o.insert("colour_map_told".into(), json!(true));
        }
    }
    let asked: Vec<Value> = a
        .edits
        .iter()
        .filter(|(_, v)| !v.is_empty())
        // `why`: the hub applies a change only with a reason in words, and refused every one of these without it, so a
        // setting he changed on this page never reached the slice (Mac UX sweep). His reason is that he set it.
        .map(|(k, v)| json!({ "key": k, "value": if v.len() == 1 { json!(v[0]) } else { json!(v.join(",")) }, "why": CHANGED_BY_HIM }))
        .collect();
    if !asked.is_empty() {
        o.insert("asked".into(), Value::Array(asked));
    }
    // `process` / `filament`: the presets he chose (hub `adapt_apply`). Sent only when chosen.
    if let Some(p) = a.process.as_deref().map(str::trim).filter(|p| !p.is_empty()) {
        o.insert("process".into(), json!(p));
    }
    if let Some(f) = a.filament.as_deref().map(str::trim).filter(|f| !f.is_empty()) {
        o.insert("filament".into(), json!(f));
    }
    o.insert("slice".into(), json!(false));
    Value::Object(o)
}

#[derive(Debug, Clone, PartialEq)]
pub enum Stage {
    /// Waiting for the prepare job.
    Preparing { job: String },
    /// Prepared; copies to lay out next (then the slice).
    Prepared { job: String },
    /// The slice is running.
    Slicing { job: String },
    Done { sliced_job: String, result: AdaptResult },
    Failed { sentence: String },
}

#[derive(Debug, Clone, PartialEq)]
pub struct Run {
    pub ask: Ask,
    pub stage: Stage,
    pub misses: u32,
    pub elapsed: f64,
    pub message: Option<String>,
    /// The bed the sliced file heats to, once read (lowest across filaments and layers).
    pub bed_c: Option<i64>,
    pub plate: Option<String>,
    pub copies_note: Option<String>,
    /// The SLICER job the hub is running for this run (named on the adapt job's steps as `slicer_job`), so Cancel can stop
    /// the real slicer (`POST /v1/slicer/jobs/{id}/cancel`). None until the slice has started, or on an older hub.
    pub slicer_job: Option<String>,
}

pub const MAX_MISSES: u32 = 5;
pub const LOST: &str = "The hub stopped answering about this slice. Nothing was sent to the printer. Slice again when it is back.";
pub const GONE: &str = "The hub no longer has this slice. Nothing was sent to the printer. Slice again.";
pub const NOTHING_SENT: &str = "Slicing failed. Nothing was sent to the printer.";

impl Run {
    pub fn new(ask: Ask, job: String) -> Run {
        Run { ask, stage: Stage::Preparing { job }, misses: 0, elapsed: 0.0, message: None, bed_c: None, plate: None, copies_note: None, slicer_job: None }
    }
    pub fn finished(&self) -> bool {
        matches!(self.stage, Stage::Done { .. } | Stage::Failed { .. })
    }
    pub fn wants_copies(&self) -> bool {
        self.ask.fill || self.ask.copies > 1
    }
}

/// What the run should do next, after a poll answer. The async driver carries it out.
#[derive(Debug, Clone, PartialEq)]
pub enum Next {
    Wait,
    Copies { job: String },
    Slice { job: String },
    ReadBed { gcode: String },
    Nothing,
}

/// A poll of whichever job the run is waiting on came back.
pub fn polled(run: &mut Run, job: &Job) -> Next {
    run.misses = 0;
    if let Some(id) = job.steps.as_ref().and_then(|st| st.iter().rev().find(|(k, _)| k == "slicer_job")).and_then(|(_, d)| d.clone()) {
        run.slicer_job = Some(id);
    }
    if let Some(e) = job.elapsed {
        run.elapsed = e;
    }
    run.message = job.message.clone();
    match run.stage.clone() {
        Stage::Preparing { job: id } if id == job.job_id => {
            if !job.is_finished() {
                return Next::Wait;
            }
            match &job.result {
                Some(r) if job.state == "done" && r.is_prepared() => {
                    run.stage = Stage::Prepared { job: id.clone() };
                    if run.wants_copies() { Next::Copies { job: id } } else { Next::Slice { job: id } }
                }
                Some(r) if job.state == "done" && r.is_ready() => {
                    // An older hub that sliced while preparing: it is done.
                    run.stage = Stage::Done { sliced_job: id, result: r.clone() };
                    read_bed_next(r)
                }
                Some(r) => {
                    run.stage = Stage::Failed { sentence: r.sentence() };
                    Next::Nothing
                }
                None => {
                    run.stage = Stage::Failed { sentence: job.message.clone().unwrap_or_else(|| NOTHING_SENT.into()) };
                    Next::Nothing
                }
            }
        }
        Stage::Slicing { job: id } if id == job.job_id => {
            if !job.is_finished() {
                return Next::Wait;
            }
            match &job.result {
                Some(r) if job.state == "done" && r.is_ready() => {
                    run.stage = Stage::Done { sliced_job: id, result: r.clone() };
                    read_bed_next(r)
                }
                other => {
                    run.stage = Stage::Failed {
                        sentence: other.as_ref().map(|r| r.sentence()).or_else(|| job.message.clone()).unwrap_or_else(|| NOTHING_SENT.into()),
                    };
                    Next::Nothing
                }
            }
        }
        _ => Next::Nothing,
    }
}

fn read_bed_next(r: &AdaptResult) -> Next {
    // A hub that says the bed on the result (`numbers.bed_c`) needs no second read.
    if r.raw.get("numbers").and_then(|n| n.get("bed_c")).map_or(false, |b| b.is_number()) {
        return Next::Nothing;
    }
    match r.raw.get("gcode_path").and_then(Value::as_str).filter(|p| !p.is_empty()) {
        Some(p) => Next::ReadBed { gcode: p.to_string() },
        None => Next::Nothing,
    }
}

/// The copies answer: the plate holds N now, or the hub's sentence (the slice goes ahead with what the plate holds).
pub fn copies_answered(run: &mut Run, status: u16, v: &Value) -> Next {
    let Stage::Prepared { job } = run.stage.clone() else { return Next::Nothing };
    if (200..300).contains(&status) {
        let placed = v.get("placed").and_then(Value::as_i64).unwrap_or(1);
        run.copies_note = (placed > 1).then(|| format!("{placed} on the plate."));
    } else {
        let reason = v.get("reason").and_then(Value::as_str).unwrap_or("").trim().to_string();
        let fix = v.get("fix").and_then(Value::as_str).unwrap_or("").trim().to_string();
        if status == 404 && reason.is_empty() {
            run.copies_note = Some("This hub cannot lay out copies, so it was sliced once.".into());
        } else {
            run.stage = Stage::Failed { sentence: [reason, fix].into_iter().filter(|s| !s.is_empty()).collect::<Vec<_>>().join(" ") };
            return Next::Nothing;
        }
    }
    Next::Slice { job }
}

/// The slice was accepted: from now on the run waits for THAT job.
pub fn slice_started(run: &mut Run, answer: &Value) {
    match answer.get("job_id").and_then(Value::as_str) {
        Some(id) => run.stage = Stage::Slicing { job: id.to_string() },
        None => run.stage = Stage::Failed { sentence: NOTHING_SENT.into() },
    }
}

pub fn poll_failed(run: &mut Run, gone: bool) {
    if gone {
        run.stage = Stage::Failed { sentence: GONE.into() };
        return;
    }
    run.misses += 1;
    if run.misses >= MAX_MISSES {
        run.stage = Stage::Failed { sentence: LOST.into() };
    }
}

/// Orca's bed keys per plate type. The value is a list (one per filament) or one number.
const PLATE_KEYS: [(&str, &str, &str); 6] = [
    ("Cool Plate", "cool_plate_temp", "cool_plate_temp_initial_layer"),
    ("Engineering Plate", "eng_plate_temp", "eng_plate_temp_initial_layer"),
    ("High Temp Plate", "hot_plate_temp", "hot_plate_temp_initial_layer"),
    ("Textured PEI Plate", "textured_plate_temp", "textured_plate_temp_initial_layer"),
    ("Smooth PEI Plate", "hot_plate_temp", "hot_plate_temp_initial_layer"),
    ("Textured Cool Plate", "textured_cool_plate_temp", "textured_cool_plate_temp_initial_layer"),
];

fn numbers(v: Option<&Value>) -> Vec<i64> {
    match v {
        Some(Value::Number(n)) => n.as_f64().map(|f| vec![f.round() as i64]).unwrap_or_default(),
        Some(Value::String(s)) => s.split(|c| c == ',' || c == ';').filter_map(|p| p.trim().trim_matches(|c| c == '[' || c == ']' || c == '\'' || c == '"').parse::<f64>().ok()).map(|f| f.round() as i64).collect(),
        Some(Value::Array(a)) => a.iter().flat_map(|x| numbers(Some(x))).collect(),
        _ => vec![],
    }
}

/// The bed the sliced file heats to, from its own settings block: the plate it was sliced for, then the plain bed keys.
/// The LOWEST value across filaments and first/other layers (a file that drops to 45 on layer 2 says 45). None: not said.
pub fn bed_from_settings(settings: &Value) -> (Option<i64>, Option<String>) {
    let s = settings.get("settings").unwrap_or(settings);
    let plate = s.get("curr_bed_type").and_then(Value::as_str).map(str::trim).filter(|p| !p.is_empty()).map(str::to_string);
    let mut vals: Vec<i64> = vec![];
    if let Some(p) = &plate {
        if let Some((_, a, b)) = PLATE_KEYS.iter().find(|(name, _, _)| name.eq_ignore_ascii_case(p)) {
            vals.extend(numbers(s.get(*a)));
            vals.extend(numbers(s.get(*b)));
        }
    }
    if vals.is_empty() {
        vals.extend(numbers(s.get("bed_temperature")));
        vals.extend(numbers(s.get("first_layer_bed_temperature")));
        vals.extend(numbers(s.get("bed_temperature_initial_layer_single")));
    }
    let plate_word = plate.map(|p| p.trim_end_matches(" Plate").to_string());
    (vals.into_iter().filter(|v| *v > 0).min().or(None), plate_word)
}

// ------------------------------------------------------------------------------------------- what the page draws

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Check {
    /// "good", "warning" or "bad".
    pub tone: &'static str,
    pub text: String,
    pub sub: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Figure {
    pub value: String,
    pub label: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Preview {
    pub sliced_job: String,
    pub printer_id: String,
    pub printer_name: String,
    pub figures: Vec<Figure>,
    pub checks: Vec<Check>,
    pub bed_c: Option<i64>,
    pub plate: Option<String>,
    pub time_text: Option<String>,
    /// The plate the slicer drew.
    pub picture: String,
    /// The layers, for the viewer.
    pub layers: Option<crate::viewer::Source>,
}

/// The setting a failed slice names, so "Open that setting" can open it.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Named {
    pub key: String,
    /// What the search box is given to find it.
    pub search: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RunView {
    pub run: u64,
    /// "preparing", "slicing", "done", "failed", "cancelled".
    pub stage: &'static str,
    /// "Preparing it for the U1…", "Slicing for the U1…".
    pub line: Option<String>,
    pub elapsed: String,
    pub failure: Option<String>,
    pub failed_setting: Option<Named>,
    pub preview: Option<Preview>,
}

fn elapsed(sec: f64) -> String {
    let s = sec.max(0.0) as u64;
    if s < 60 { format!("{s} s") } else { format!("{} min {:02} s", s / 60, s % 60) }
}

/// A failed slice that names one of the settings he changed: that is the setting to open. Matched on the key or its words
/// (`wall_loops` or "wall loops"), so a sentence that names it either way finds it; failing that, on the thing the setting
/// is OF, its words without the last one, when that is at least two words (`prime_tower_width` -> "prime tower": Orca says
/// "Prime tower is partially outside the printable area" for a tower he made too wide, and the page offered no way to the
/// setting, found by the Mac UX sweep). Only his own changed settings are candidates, and an exact name always wins. None:
/// the sentence names none of his.
pub fn named_setting(sentence: &str, edits: &BTreeMap<String, Vec<String>>) -> Option<Named> {
    let low = sentence.to_lowercase();
    let exact = edits.keys().find_map(|k| {
        let words = k.replace('_', " ");
        (low.contains(&k.to_lowercase()) || low.contains(&words.to_lowercase())).then(|| Named { key: k.clone(), search: words })
    });
    exact.or_else(|| {
        edits.keys().find_map(|k| {
            let parts: Vec<&str> = k.split('_').filter(|w| !w.is_empty()).collect();
            if parts.len() < 3 {
                return None;
            }
            let thing = parts[..parts.len() - 1].join(" ").to_lowercase();
            low.contains(&thing).then(|| Named { key: k.clone(), search: k.replace('_', " ") })
        })
    })
}

/// Grams per colour, labelled by the colour that prints from each filament slot ("96 g", "red"). Only when the hub gave
/// Orca's own per-filament grams for more than one filament; a filament that prints nothing is left out.
pub fn grams_by_colour(r: &AdaptResult) -> Vec<Figure> {
    let n = r.raw.get("numbers").cloned().unwrap_or(Value::Null);
    let Some(grams) = n.get("grams_per_filament").and_then(Value::as_array) else { return vec![] };
    let grams: Vec<f64> = grams.iter().filter_map(Value::as_f64).collect();
    if grams.iter().filter(|g| **g > 0.0).count() < 2 {
        return vec![];
    }
    let assigned = r.raw.get("materials").and_then(|m| m.get("assignments")).and_then(Value::as_array).cloned().unwrap_or_default();
    grams
        .iter()
        .enumerate()
        .filter(|(_, g)| **g > 0.0)
        .map(|(slot, g)| {
            let who = assigned
                .iter()
                .find(|a| a.get("target_slot").and_then(Value::as_i64) == Some(slot as i64))
                .and_then(|a| clean_hex(a.get("source_colour")).or_else(|| clean_hex(a.get("target_colour"))))
                .and_then(|h| colour_name(Some(&h)))
                .map(|c| c.to_lowercase())
                .unwrap_or_else(|| format!("colour {}", slot + 1));
            Figure { value: format!("{} g", g.round() as i64), label: who }
        })
        .collect()
}

/// EVERY CHANGE HE MADE THAT IS NOT IN THIS SLICE, said in words: the hub replays his changed settings and refuses one it
/// cannot apply (`ai.asked.refused_edits`, with its reason) or holds one that needs his yes first (`needs_confirmation`,
/// a safety gate). Before this the preview said nothing and the slice quietly used the profile's value: a 400 degree
/// nozzle he typed came out at 220 with no word (Mac UX sweep).
pub fn not_applied(r: &AdaptResult) -> Vec<Check> {
    let asked = r.raw.get("ai").and_then(|a| a.get("asked")).cloned().unwrap_or(Value::Null);
    let label = |e: &Value| {
        e.get("label").and_then(Value::as_str).filter(|l| !l.is_empty()).map(str::to_string)
            .or_else(|| e.get("key").and_then(Value::as_str).map(|k| k.replace('_', " ")))
            .unwrap_or_else(|| "A setting".into())
    };
    let list = |k: &str| asked.get(k).and_then(Value::as_array).cloned().unwrap_or_default();
    let mut out = vec![];
    for e in list("refused_edits") {
        let why = e.get("reason").and_then(Value::as_str).unwrap_or("").trim().to_string();
        out.push(Check {
            tone: "bad",
            text: format!("{} was not changed in this slice.", label(&e)),
            sub: Some(if why.is_empty() { "Open it in Settings to see why, then slice again.".into() } else { why }),
        });
    }
    for e in list("needs_confirmation") {
        let why = e.get("gate").and_then(|g| g.get("reason")).and_then(Value::as_str).unwrap_or("").trim().to_string();
        out.push(Check {
            tone: "bad",
            text: format!("{} was not changed in this slice: it needs your yes first.", label(&e)),
            sub: (!why.is_empty()).then_some(why),
        });
    }
    out
}

pub fn preview(run: &Run, sliced_job: &str, r: &AdaptResult) -> Preview {
    let n = r.raw.get("numbers").cloned().unwrap_or(Value::Null);
    let short = short_name(&run.ask.printer_name, None);
    let mut figures = vec![];
    let time_text = n.get("time_text").and_then(Value::as_str).map(str::to_string);
    if let Some(t) = &time_text {
        figures.push(Figure { value: t.replace(" min", " m"), label: "print time".into() });
    }
    let per_colour = grams_by_colour(r);
    if per_colour.is_empty() {
        if let Some(g) = n.get("filament_g").and_then(Value::as_f64) {
            figures.push(Figure { value: format!("{} g", mm(g)), label: "filament".into() });
        }
    } else {
        figures.extend(per_colour);
    }
    let bed = n.get("bed_c").and_then(Value::as_f64).map(|b| b.round() as i64).or(run.bed_c);
    let run = &Run { bed_c: bed, ..run.clone() };
    if let Some(b) = run.bed_c {
        figures.push(Figure { value: format!("{b}°"), label: "bed".into() });
    }
    let mut checks = vec![];
    match run.bed_c {
        Some(b) if b >= 50 => checks.push(Check { tone: "good", text: format!("Bed is {b}°, above the 50° minimum"), sub: None }),
        Some(b) => checks.push(Check {
            tone: "bad",
            text: format!("Bed is only {b}°. It will not start under 50°."),
            sub: Some("Change Plate and bed in Settings, then slice again.".into()),
        }),
        None => {}
    }
    let assigned = r.raw.get("materials").and_then(|m| m.get("assignments")).and_then(Value::as_array).cloned().unwrap_or_default();
    if !assigned.is_empty() {
        let all = assigned.iter().all(|a| a.get("target_slot").map_or(false, |t| !t.is_null()));
        let k = assigned.len();
        let who = match k {
            1 => "The colour is".to_string(),
            2 => "Both colours are".to_string(),
            k => format!("All {k} colours are"),
        };
        // "Loaded" only when each colour lands on a head holding THAT colour. A colour on a head of a clearly different
        // colour ("poor") or on a head that does not say what it holds ("order") is not loaded, whatever the map says
        // (real-maker check: "Both colours are loaded" while red went to the U1's white head).
        let grade = |a: &Value| a.get("match").and_then(Value::as_str).unwrap_or("").to_string();
        let wrong = assigned.iter().filter(|a| grade(a) == "poor").count();
        let ams = r.raw.get("materials").and_then(|m| m.get("capacity")).and_then(|c| c.get("kind")).and_then(Value::as_str) == Some("ams");
        let (one, many) = if ams { ("a tray", "trays") } else { ("a head", "heads") };
        let unsure = assigned.iter().filter(|a| grade(a) == "order").count();
        checks.push(if !all {
            Check { tone: "warning", text: format!("Not every colour has a head on the {short}"), sub: Some("Check the colours in Settings.".into()) }
        } else if wrong > 0 {
            Check {
                tone: "warning",
                text: if wrong == 1 { format!("One colour prints from {one} on the {short} holding a different colour") } else { format!("{wrong} colours print from {many} on the {short} holding a different colour") },
                sub: Some("The lines below say which. Change them in Settings if that is not what you want.".into()),
            }
        } else if unsure > 0 {
            Check {
                tone: "warning",
                text: format!("The {short} does not say what colour every one of its {many} holds"),
                sub: Some("Check the printer before you print.".into()),
            }
        } else {
            Check { tone: "good", text: format!("{who} loaded on the {short}"), sub: None }
        });
    }
    for w in &r.warnings {
        checks.push(Check { tone: "warning", text: w.clone(), sub: None });
    }
    checks.extend(not_applied(r));
    Preview {
        sliced_job: sliced_job.to_string(),
        printer_id: run.ask.printer_id.clone(),
        printer_name: run.ask.printer_name.clone(),
        figures,
        checks,
        bed_c: run.bed_c,
        plate: run.plate.clone(),
        time_text,
        picture: make::sliced_picture_address(sliced_job),
        layers: make::sliced_gcode(r, &run.ask.name),
    }
}

pub fn view(id: u64, run: &Run) -> RunView {
    let short = short_name(&run.ask.printer_name, None);
    let (stage, line, failure, failed_setting, preview_v) = match &run.stage {
        Stage::Preparing { .. } | Stage::Prepared { .. } => ("preparing", Some(format!("Preparing it for the {short}…")), None, None, None),
        Stage::Slicing { .. } => ("slicing", Some(format!("Slicing for the {short}…")), None, None, None),
        Stage::Done { sliced_job, result } => ("done", None, None, None, Some(preview(run, sliced_job, result))),
        Stage::Failed { sentence } => ("failed", None, Some(sentence.clone()), named_setting(sentence, &run.ask.edits), None),
    };
    RunView { run: id, stage, line, elapsed: elapsed(run.elapsed), failure, failed_setting, preview: preview_v }
}

pub fn cancelled_view(id: u64) -> RunView {
    RunView { run: id, stage: "cancelled", line: Some(CANCELLED.into()), elapsed: String::new(), failure: None, failed_setting: None, preview: None }
}

pub const CANCELLED: &str = "Slicing stopped. Nothing was sent to the printer.";
pub const CANCEL_TOO_LATE: &str = "It had already finished slicing, so there was nothing to stop. Nothing was sent to the printer.";

/// What Cancel sends: the slicer job to stop, when the run has reached the slice. Preparing (no slicer yet) is simply dropped.
pub fn cancel_target(run: &Run) -> Option<String> {
    match run.stage {
        Stage::Slicing { .. } | Stage::Prepared { .. } | Stage::Preparing { .. } => run.slicer_job.clone(),
        _ => None,
    }
}

/// The hub's answer to the cancel: 2xx stopped it; 409 it had already finished; anything else, the run is dropped anyway and
/// the slice is not used.
pub fn cancelled_words(status: Option<u16>) -> &'static str {
    match status {
        Some(409) => CANCEL_TOO_LATE,
        _ => CANCELLED,
    }
}

// ------------------------------------------------------------------------------------------- the runs held by this app

fn runs() -> &'static Mutex<HashMap<u64, Run>> {
    static R: OnceLock<Mutex<HashMap<u64, Run>>> = OnceLock::new();
    R.get_or_init(|| Mutex::new(HashMap::new()))
}

/// The run already going for EXACTLY this ask (the file, printer, colours, changed settings, copies and profiles), if there
/// is one: a second press of the same Slice gets it back, never a second slice. A run for the same file asked differently
/// (he changed the printer or a setting) is not it: its answer would be a slice of something he has since changed.
pub fn running_for(ask: &Ask) -> Option<u64> {
    runs().lock().unwrap().iter().find(|(_, r)| r.ask == *ask && !r.finished()).map(|(id, _)| *id)
}

pub fn hold(run: Run) -> u64 {
    static NEXT: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(1);
    let id = NEXT.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
    runs().lock().unwrap().insert(id, run);
    id
}

pub fn with_run<T>(id: u64, f: impl FnOnce(&mut Run) -> T) -> Option<T> {
    runs().lock().unwrap().get_mut(&id).map(f)
}

pub fn forget(id: u64) -> bool {
    runs().lock().unwrap().remove(&id).is_some()
}

/// The job a poll should ask about.
pub fn poll_target(run: &Run) -> Option<String> {
    match &run.stage {
        Stage::Preparing { job } | Stage::Slicing { job } => Some(job.clone()),
        _ => None,
    }
}

// ------------------------------------------------------------------------------------------- queue

/// `POST /v1/queue` for the sliced file, on THIS printer's queue. Starts nothing.
pub fn queue_body(sliced_job: &str, printer_id: &str) -> Value {
    json!({ "adapt_job": sliced_job, "printer": printer_id })
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Queued {
    pub entry_id: String,
    pub note: String,
}

pub fn queued(answer: &Value, printer_name: &str) -> Result<Queued, String> {
    let id = answer.get("id").and_then(Value::as_str).filter(|s| !s.is_empty()).ok_or_else(|| "The hub did not say which job it added.".to_string())?;
    Ok(Queued { entry_id: id.to_string(), note: format!("Added to the {}'s queue.", short_name(printer_name, None)) })
}

/// A model on the queue's "Prepare again": the Library file to open the page on, by the entry's library id, else by its
/// name (a sliced file's name is the model's, with the printer added: "Corkscrew tree-u1.gcode" -> "Corkscrew tree").
pub fn source_for(entry: &Value, library: &[(String, String, Option<String>)]) -> Option<(String, String)> {
    if let Some(id) = entry.get("library_id").and_then(Value::as_str) {
        if let Some((_, name, Some(path))) = library.iter().find(|(i, _, _)| i == id) {
            return Some((path.clone(), name.clone()));
        }
    }
    let raw = entry.get("name").and_then(Value::as_str).unwrap_or("");
    let stem = |s: &str| {
        let s = s.rsplit('/').next().unwrap_or(s);
        let s = s.rsplit_once('.').map_or(s, |(a, b)| if b.len() <= 5 { a } else { s });
        s.trim().to_lowercase()
    };
    let want = stem(raw);
    let want = want.rsplit_once('-').map_or(want.clone(), |(a, b)| if b.len() <= 6 && !b.contains(' ') { a.trim().to_string() } else { want.clone() });
    if want.is_empty() {
        return None;
    }
    let hits: Vec<&(String, String, Option<String>)> = library.iter().filter(|(_, n, p)| p.is_some() && stem(n) == want).collect();
    match hits.as_slice() {
        [one] => Some((one.2.clone().unwrap(), one.1.clone())),
        _ => None,
    }
}

#[cfg(test)]
mod tests;
