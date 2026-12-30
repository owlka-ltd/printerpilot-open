//! SLICING, in words: what the slice screen says about choosing a printer and its profiles, a slice
//! that is running, a slice that finished, and one that did not.
//!
//! A port of what the phone's slice flow does (`SliceFlowModel`, `SliceSheet`, `SliceResultViews`,
//! `HubModelsSlicer`) for the part of it the Mac has. Every sentence, every number and every choice
//! of default is decided here; `Slice.tsx` draws.
//!
//! THE RULES THIS FILE KEEPS, the ones `queue.rs`, `jobs.rs` and `printer_detail.rs` keep:
//!
//! * **Nothing is drawn that the hub did not record.** A figure Orca did not report reads
//!   "Unknown"; a cost it did not report has no tile; a job with no G-code path says so instead of
//!   offering "Add to queue". No bar creeps on a timer: a bar exists only for a percentage Orca gave.
//! * **A failure is quoted, not diagnosed.** A refused slice is the hub's `reason` and `fix`; a
//!   failed one is the hub's typed error message, Orca's own words, and Orca's own output.
//! * **A failing part does not take the screen.** The printers list and the presets are separate
//!   answers; a poll that fails keeps the last good view on screen until it has failed six times.
//!
//! WHAT THIS SCREEN DOES NOT DO, deliberately, and each is a decision rather than a gap:
//!
//! * It never starts, pauses or cancels a print. The only thing it does after a slice is put the
//!   G-code in the hub's queue (`POST /v1/queue`), which starts nothing and deletes nothing.
//! * It sends setting changes ONLY when the customer made some in "All settings" (`slicer_settings.rs`), and then only
//!   as `overrides` on the one slice he clicked, or when he asked the assistant for some ("Ask for a change",
//!   `slice_ask.rs`, which says on its own button that it slices). `Hub::slice_body` still carries a model, a printer
//!   and three preset names and nothing else; with no changes the request is byte for byte that. The plate controls
//!   (`slice_plate.rs`) add a `plate` object only when one was changed.
//! * It does not call `GET /v1/slicer/preset` on its own. That route asks Orca itself for its defaults (a check run,
//!   about a second on a real Mac), so it is read only when "All settings" is opened (`slicer_settings::load`).
//!
//! THREAT MODEL, stated so nobody reviews it against one it never claimed: this guards against
//! ACCIDENTS (a slice that starts without a click, a sentence the app made up, a print started by a
//! stray button). It is not a defence against a hub that lies.

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::jobs::duration;
use crate::model::Printer;

// ------------------------------------------------------------------------------------- the wire
// What `GET /v1/slicer/presets` and `GET /v1/slicer/jobs/{id}` send. Only the keys this screen reads
// are declared; `wire_contract.rs` fails when the hub sends a populated key that is neither read here
// nor listed there with a reason.

#[derive(Debug, Default, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
pub(crate) struct WirePresets {
    #[serde(default)]
    matched_models: Vec<WireModel>,
    #[serde(default)]
    machine: Vec<WireEntry>,
    #[serde(default)]
    process: Vec<WireEntry>,
    #[serde(default)]
    filament: Vec<WireEntry>,
}

/// Only whether the list is empty is read (empty means Orca ships no profile for this printer), so no field is.
#[derive(Debug, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireModel {}

#[derive(Debug, Clone, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireEntry {
    name: String,
    #[serde(default)]
    vendor: String,
    #[serde(default)]
    printer_variant: String,
    /// "yes", or "unverified" (gated by an expression the hub cannot evaluate: listed, never hidden).
    #[serde(default)]
    compatible: Option<String>,
}

impl WireEntry {
    fn is_compatible(&self) -> bool {
        // The phone's decoder: absent or "yes" is a fit; any other word is read as unverified.
        self.compatible.as_deref().map_or(true, |c| c == "yes")
    }
}

#[derive(Debug, Default, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
pub(crate) struct WireJob {
    #[serde(default)]
    job_id: String,
    #[serde(default)]
    state: String,
    #[serde(default)]
    phase: String,
    #[serde(default)]
    progress: WireProgress,
    #[serde(default)]
    request: WireRequest,
    #[serde(default)]
    result: Option<WireResult>,
    #[serde(default)]
    warnings: Vec<String>,
    /// The hub built a plan card for this job (it had setting changes and both slices finished).
    #[serde(default)]
    has_plan: bool,
    /// A colour-mixing slice: what was mixed and, read from the finished file, what mixing did (`slice_mix::report`).
    #[serde(default)]
    mix: Option<Value>,
}

#[derive(Debug, Default, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireProgress {
    #[serde(default)]
    percent: Option<f64>,
    #[serde(default)]
    message: String,
    #[serde(default)]
    elapsed_s: f64,
}

#[derive(Debug, Default, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireRequest {
    /// Only whether it is empty is read: the title says "with your changes" when there are some.
    #[serde(default)]
    overrides: serde_json::Map<String, Value>,
}

#[derive(Debug, Default, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireResult {
    #[serde(default)]
    ok: bool,
    #[serde(default)]
    error: Option<WireError>,
    #[serde(default)]
    gcode_path: Option<String>,
    #[serde(default)]
    predicted_time_s: Option<f64>,
    #[serde(default)]
    filament_g: Option<f64>,
    #[serde(default)]
    filament_mm: Option<f64>,
    #[serde(default)]
    filament_cost: Option<f64>,
    #[serde(default)]
    layer_count: Option<i64>,
    #[serde(default)]
    object_height_mm: Option<f64>,
    #[serde(default)]
    warnings: Vec<String>,
    #[serde(default)]
    plate_count: Option<i64>,
}

#[derive(Debug, Default, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireError {
    #[serde(default)]
    message: String,
    #[serde(default)]
    exit_code: Option<i64>,
    #[serde(default)]
    recognised: Option<String>,
    #[serde(default)]
    stdout: String,
    #[serde(default)]
    stderr: String,
    #[serde(default)]
    log: String,
}

// ------------------------------------------------------------------------------------- the views

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PrinterChoice {
    pub id: String,
    pub name: String,
    /// "Sovol SV08 Max": brand and model, as the phone's printer row shows them.
    pub kind: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PresetOption {
    pub name: String,
    /// "Made for a different nozzle than (0.4 nozzle)": a profile that is listed but probably wrong.
    pub caution: Option<String>,
    /// "Orca could not confirm this fits your printer".
    pub unverified: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PresetList {
    pub id: String,
    pub title: String,
    pub chosen: Option<String>,
    /// "3 available".
    pub count_text: String,
    pub options: Vec<PresetOption>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Blocked {
    pub title: String,
    pub message: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SetupView {
    pub subtitle: String,
    pub printers: Vec<PrinterChoice>,
    pub printer_id: Option<String>,
    /// Why this screen cannot be used at all, in words. Not a dead control: the screen says so instead.
    pub blocked: Option<Blocked>,
    /// Orca ships no profile for the chosen printer.
    pub no_profiles: Option<String>,
    /// The hub could not list this printer's presets: its own sentence. The printers above stay chosen.
    pub presets_problem: Option<String>,
    pub presets: Vec<PresetList>,
    /// Why Slice is off, or None when it can go. A control that cannot work says so beside itself.
    pub cannot_slice: Option<String>,
    /// THE CHOSEN PRINTER SLICES PER TRAY (the Bambu H3C): the screen shows a "Trays" section and the slice carries
    /// `trays`. See `tray_mapped`.
    pub tray_mapped: bool,
}

/// Does this printer's slice need a tray for every colour? DETECTED FROM THE PRESETS ANSWER: the hub lists Bambu Studio's
/// presets with `engine: "bambu_studio"` for exactly the printers it slices that way (today only the H3C), and that engine
/// is what takes `trays`. Fallback for a presets answer that carries no engine word: a Bambu reporting more than one
/// PrintTool (`tools[]` on the printer, HUB-API-EXTENSIONS §8).
pub fn tray_mapped(printer: &Printer, presets: &Value) -> bool {
    match presets.get("engine").and_then(Value::as_str) {
        Some(e) => e == "bambu_studio",
        None => printer.family.as_deref() == Some("bambu") && printer.tools.len() > 1,
    }
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Tile {
    pub id: String,
    pub label: String,
    pub value: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RawBlock {
    pub title: String,
    pub text: String,
    /// "Showing the last 6000 characters." when the hub's output was trimmed further for the screen.
    pub clipped: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RawOutput {
    pub exit_code: Option<String>,
    pub blocks: Vec<RawBlock>,
}

/// Where a slice is. `kind` tells the screen which of the four it draws.
#[derive(Debug, Clone, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum JobView {
    #[serde(rename_all = "camelCase")]
    Running {
        title: String,
        /// "1m 5s".
        elapsed: String,
        /// 0..1, only when Orca reported a percentage. The webview scales it to a bar.
        progress: Option<f64>,
        message: Option<String>,
        baseline_note: Option<String>,
        closing_note: String,
    },
    #[serde(rename_all = "camelCase")]
    Done {
        title: String,
        tiles: Vec<Tile>,
        warnings: Vec<String>,
        /// False when Orca did not say where it saved the G-code: there is then nothing to queue.
        can_queue: bool,
        no_gcode: Option<String>,
        /// The screen should ask for "what your changes did": the hub has a plan, or the slice carried changes and so
        /// owes one (and says why not, in its own words, when it has none).
        plan_expected: bool,
        /// How many plates Orca wrote. Only an all-plates slice's count is believed (`slice_plate::learn`).
        plate_count: Option<i64>,
        /// A mixed slice: the predicted colours and what the finished file says mixing added. None for any other slice.
        mix: Option<crate::slice_mix::MixReport>,
    },
    #[serde(rename_all = "camelCase")]
    Failed {
        title: String,
        message: String,
        /// "Orca said": text Orca itself printed that the hub matched. Verbatim.
        said: Option<String>,
        raw: Option<RawOutput>,
    },
    #[serde(rename_all = "camelCase")]
    Lost { title: String, text: String },
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Started {
    pub job_id: String,
    pub view: JobView,
    /// The plate this slice was asked for (0 = all of them), handed back with the finished slice to `slice_plate::learn`.
    pub sent_plate: i64,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Queued {
    pub title: String,
    pub text: String,
}

// ------------------------------------------------------------------------------------- words

pub const SUBTITLE: &str = "Sliced on your Mac with OrcaSlicer";
pub const NO_PRINTER_TITLE: &str = "No printer yet";
pub const NO_PRINTER_MESSAGE: &str = "OrcaSlicer slices for one specific printer. Add a printer first, then come back.";
pub const NO_SLICER_TITLE: &str = "Your Mac can't slice yet";
pub const NO_SLICER_MESSAGE: &str = "This hub does not have the slicer. Update the PrinterPilot hub on your Mac, then try again.";
pub const CHOOSE_PRINTER: &str = "Choose a printer first.";
pub const CHOOSE_PRESETS: &str = "Choose a machine, a print profile and a filament.";
pub const CLOSING_NOTE: &str = "Your Mac is doing the work. Closing this screen does not stop it, but you would need to slice again to see the result.";
pub const LOST_TITLE: &str = "Lost track of the slice";
pub const FORGOTTEN: &str = "Your hub no longer has this slice. It may have restarted. Slice again to be sure.";
pub const NO_GCODE: &str = "Orca did not report where it saved the G-code, so it cannot be added to the queue.";
pub const QUEUED_TITLE: &str = "Added to your queue";
pub const QUEUED_TEXT: &str = "Open the Queue tab to start it when the printer is free. Nothing prints until you say so.";
pub const NO_QUEUE: &str = "This hub does not have a queue yet, so the file could not be added.";
/// The last N characters of each of Orca's streams that the screen shows (the hub keeps the tail already).
pub const MAX_RAW_SHOWN: usize = 6_000;
/// How many answers in a row may fail before the screen stops waiting (the phone's `maxMisses`).
pub const MAX_MISSES: u32 = 6;

pub fn no_profiles_text(printer_name: &str) -> String {
    let who = if printer_name.is_empty() { "this printer" } else { printer_name };
    format!("OrcaSlicer has no profiles for {who}, so it cannot be sliced from here. Choose another printer.")
}

pub fn lost_touch(why: &str) -> String {
    format!("Lost touch with the hub ({why}). Your Mac may still be slicing; come back and slice again to check.")
}

pub fn lost(text: String) -> JobView {
    JobView::Lost { title: LOST_TITLE.to_string(), text }
}

/// "model.stl" -> "model": what the queue entry is called (`NSString.deletingPathExtension`).
pub fn display_name(model_name: &str) -> String {
    match model_name.rfind('.') {
        Some(i) if i > 0 => model_name[..i].to_string(),
        _ => model_name.to_string(),
    }
}

// ------------------------------------------------------------------------------------- choosing

/// "(0.4 nozzle)" from "Snapmaker U1 (0.4 nozzle)"; None when the machine's name carries no such tag. Orca names
/// a print profile for the machine it was made for, "... @Snapmaker U1 (0.4 nozzle)", so the tag says which fit.
/// `SliceFlowModel.machineTag`.
fn machine_tag(machine: &str) -> Option<&str> {
    let open = machine.rfind('(')?;
    let close = machine.rfind(')')?;
    (open < close).then(|| &machine[open..=close])
}

/// A preset whose name carries the machine's tag was made for it. With no tag to go on, everything fits.
fn fits(preset: &str, machine: Option<&str>) -> bool {
    match machine.and_then(machine_tag) {
        Some(tag) => preset.contains(tag),
        None => true,
    }
}

fn default_machine(list: &[WireEntry]) -> Option<String> {
    list.iter().find(|e| e.printer_variant == "0.4").or_else(|| list.first()).map(|e| e.name.clone())
}

fn default_process(list: &[WireEntry], machine: Option<&str>) -> Option<String> {
    let made: Vec<&WireEntry> = list.iter().filter(|e| fits(&e.name, machine)).collect();
    let pool: Vec<&WireEntry> = if made.is_empty() { list.iter().collect() } else { made };
    let ok: Vec<&&WireEntry> = pool.iter().filter(|e| e.is_compatible()).collect();
    ok.iter()
        .find(|e| e.name.contains("0.20") && e.name.contains("Standard"))
        .or_else(|| ok.iter().find(|e| e.name.contains("0.20")))
        .or_else(|| ok.first())
        .map(|e| e.name.clone())
        .or_else(|| pool.first().map(|e| e.name.clone()))
}

/// The nozzle a name says it is for: 0.2 from "Generic PLA @U1 0.2 nozzle" or "Snapmaker U1 (0.4 nozzle)". None when it
/// names none.
fn named_nozzle(name: &str) -> Option<f64> {
    let lower = name.to_ascii_lowercase();
    let at = lower.find(" nozzle")?;
    let before = lower[..at].trim_end_matches(|c: char| c == ')' || c == ' ');
    let start = before.rfind(|c: char| !(c.is_ascii_digit() || c == '.')).map_or(0, |i| i + 1);
    before[start..].parse().ok()
}

/// A filament preset NAMED for a nozzle other than the machine's ("Generic PLA @U1 0.2 nozzle" on a 0.4 nozzle) is a last
/// resort: Make showed it beside "Nozzle 0.4 mm" (real-maker check). Same rule as the hub's `adapt.plan.choose_filament`.
fn other_nozzle(name: &str, machine: Option<&str>) -> bool {
    match (named_nozzle(name), machine.and_then(named_nozzle)) {
        (Some(f), Some(m)) => (f - m).abs() > 1e-6,
        _ => false,
    }
}

fn default_filament(list: &[WireEntry], machine: Option<&str>) -> Option<String> {
    let fitting: Vec<&WireEntry> = list.iter().filter(|e| e.is_compatible() && !other_nozzle(&e.name, machine)).collect();
    let ok: Vec<&WireEntry> = if fitting.is_empty() { list.iter().filter(|e| e.is_compatible()).collect() } else { fitting };
    ok.iter()
        .find(|e| e.name.starts_with("Generic PLA"))
        .or_else(|| ok.iter().find(|e| e.name.contains("PLA")))
        .or_else(|| ok.first())
        .map(|e| e.name.clone())
        .or_else(|| list.first().map(|e| e.name.clone()))
}

/// What the customer last picked. Anything not in the hub's current list is ignored and replaced by a default.
#[derive(Debug, Clone, Default, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Picks {
    pub machine: Option<String>,
    pub process: Option<String>,
    pub filament: Option<String>,
    /// Which of the three the customer just changed. Only a changed MACHINE moves the print profile with it
    /// (Orca refuses a 0.4 mm profile on a 0.6 mm nozzle); a profile the customer picked on purpose stays.
    pub changed: Option<Changed>,
}

#[derive(Debug, Clone, Copy, PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Changed {
    Machine,
    Process,
    Filament,
}

struct Resolved {
    machine: Option<String>,
    process: Option<String>,
    filament: Option<String>,
}

fn has(list: &[WireEntry], name: &Option<String>) -> Option<String> {
    name.as_ref().filter(|n| list.iter().any(|e| &e.name == *n)).cloned()
}

fn resolve(p: &WirePresets, picks: &Picks) -> Resolved {
    let machine = has(&p.machine, &picks.machine).or_else(|| default_machine(&p.machine));
    let mut process = has(&p.process, &picks.process);
    if picks.changed == Some(Changed::Machine) {
        if let Some(cur) = &process {
            if !fits(cur, machine.as_deref()) {
                if let Some(better) = default_process(&p.process, machine.as_deref()) {
                    process = Some(better);
                }
            }
        }
    }
    let process = process.or_else(|| default_process(&p.process, machine.as_deref()));
    let filament = has(&p.filament, &picks.filament).or_else(|| default_filament(&p.filament, machine.as_deref()));
    Resolved { machine, process, filament }
}

fn option_of(e: &WireEntry, caution: Option<String>) -> PresetOption {
    PresetOption {
        name: e.name.clone(),
        caution,
        unverified: (!e.is_compatible()).then(|| "Orca could not confirm this fits your printer".to_string()),
    }
}

fn kind_of(p: &Printer) -> String {
    [p.brand.as_deref().unwrap_or(""), p.model.as_deref().unwrap_or("")]
        .iter()
        .filter(|s| !s.is_empty())
        .copied()
        .collect::<Vec<_>>()
        .join(" ")
}

pub fn printer_choices(printers: &[Printer]) -> Vec<PrinterChoice> {
    printers.iter().map(|p| PrinterChoice { id: p.id.clone(), name: p.name.clone(), kind: kind_of(p) }).collect()
}

fn blocked(title: &str, message: &str) -> Blocked {
    Blocked { title: title.to_string(), message: message.to_string() }
}

/// The screen when it cannot be used at all.
pub fn setup_blocked(printers: &[Printer], b: Blocked) -> SetupView {
    SetupView {
        subtitle: SUBTITLE.to_string(),
        printers: printer_choices(printers),
        printer_id: None,
        blocked: Some(b),
        no_profiles: None,
        presets_problem: None,
        presets: Vec::new(),
        cannot_slice: None,
        tray_mapped: false,
    }
}

pub fn no_printer() -> SetupView {
    setup_blocked(&[], blocked(NO_PRINTER_TITLE, NO_PRINTER_MESSAGE))
}

pub fn no_slicer(printers: &[Printer]) -> SetupView {
    setup_blocked(printers, blocked(NO_SLICER_TITLE, NO_SLICER_MESSAGE))
}

/// The printers stay and the presets are replaced by the hub's own sentence: a failing part does not take the screen.
pub fn setup_presets_failed(printers: &[Printer], printer: &Printer, why: String) -> SetupView {
    SetupView {
        subtitle: SUBTITLE.to_string(),
        printers: printer_choices(printers),
        printer_id: Some(printer.id.clone()),
        blocked: None,
        no_profiles: None,
        presets_problem: Some(why.clone()),
        presets: Vec::new(),
        cannot_slice: Some(why),
        tray_mapped: false,
    }
}

/// The setup screen for `printer`, from the hub's answer about its presets.
pub fn setup(printers: &[Printer], printer: &Printer, presets: &Value, picks: &Picks) -> Result<SetupView, String> {
    let p: WirePresets = serde_json::from_value(presets.clone())
        .map_err(|_| "The hub's answer about this printer's presets could not be read. Try again in a moment.".to_string())?;
    let base = SetupView {
        subtitle: SUBTITLE.to_string(),
        printers: printer_choices(printers),
        printer_id: Some(printer.id.clone()),
        blocked: None,
        no_profiles: None,
        presets_problem: None,
        presets: Vec::new(),
        cannot_slice: None,
        tray_mapped: tray_mapped(printer, presets),
    };
    // Orca ships no profile for this printer: the hub answers matched_models: [] and three empty lists.
    if p.matched_models.is_empty() {
        let text = no_profiles_text(&printer.name);
        return Ok(SetupView { no_profiles: Some(text.clone()), cannot_slice: Some(text), ..base });
    }
    let r = resolve(&p, picks);
    // Profiles made for the chosen nozzle first; the others stay listed, marked, because Orca ships them for the
    // same printer and the customer may know better.
    let machine = r.machine.as_deref();
    let mut process: Vec<PresetOption> = p
        .process
        .iter()
        .filter(|e| fits(&e.name, machine))
        .map(|e| option_of(e, None))
        .collect();
    let tag = machine.and_then(machine_tag).unwrap_or("this one");
    process.extend(
        p.process
            .iter()
            .filter(|e| !fits(&e.name, machine))
            .map(|e| option_of(e, Some(format!("Made for a different nozzle than {tag}")))),
    );
    let list = |id: &str, title: &str, chosen: &Option<String>, options: Vec<PresetOption>| PresetList {
        id: id.to_string(),
        title: title.to_string(),
        chosen: chosen.clone(),
        count_text: format!("{} available", options.len()),
        options,
    };
    let lists = vec![
        list("machine", "Printer and nozzle", &r.machine, p.machine.iter().map(|e| option_of(e, None)).collect()),
        list("process", "Print profile", &r.process, process),
        list("filament", "Filament", &r.filament, p.filament.iter().map(|e| option_of(e, None)).collect()),
    ];
    let cannot = (r.machine.is_none() || r.process.is_none() || r.filament.is_none()).then(|| CHOOSE_PRESETS.to_string());
    Ok(SetupView { presets: lists, cannot_slice: cannot, ..base })
}

/// The three preset names a slice may use, or the reason it may not. Checked against the hub's CURRENT
/// lists, so a screen that has gone stale cannot send a name the hub no longer has. Also returns the
/// vendor of the chosen machine, which the phone sends and the hub uses to find the profiles.
pub fn slice_choice(presets: &Value, machine: &str, process: &str, filament: &str) -> Result<Option<String>, String> {
    let p: WirePresets = serde_json::from_value(presets.clone())
        .map_err(|_| "The hub's answer about this printer's presets could not be read. Try again in a moment.".to_string())?;
    if p.matched_models.is_empty() {
        return Err(no_profiles_text(""));
    }
    let known = |list: &[WireEntry], n: &str| list.iter().any(|e| e.name == n);
    if !known(&p.machine, machine) || !known(&p.process, process) || !known(&p.filament, filament) {
        return Err(CHOOSE_PRESETS.to_string());
    }
    Ok(p.machine.iter().find(|e| e.name == machine).map(|e| e.vendor.clone()).filter(|v| !v.is_empty()))
}

// ------------------------------------------------------------------------------------- jobs

fn elapsed(s: f64) -> String {
    let t = s.round().max(0.0) as i64;
    if t >= 60 {
        format!("{}m {}s", t / 60, t % 60)
    } else {
        format!("{t}s")
    }
}

fn one_decimal(v: f64) -> String {
    let s = format!("{v:.1}");
    s.strip_suffix(".0").unwrap_or(&s).to_string()
}

fn tiles(r: &WireResult) -> Vec<Tile> {
    let grams = r.filament_g.map_or("Unknown".to_string(), |g| format!("{g:.1} g"));
    let metres = r.filament_mm.map(|mm| format!("{:.1} m", mm / 1000.0));
    let filament = [Some(grams), metres].into_iter().flatten().collect::<Vec<_>>().join(" · ");
    let mut out = vec![
        Tile { id: "time".into(), label: "Print time".into(), value: r.predicted_time_s.map_or("Unknown".into(), duration) },
        Tile { id: "filament".into(), label: "Filament".into(), value: filament },
        Tile { id: "layers".into(), label: "Layers".into(), value: r.layer_count.map_or("Unknown".into(), |n| n.to_string()) },
        Tile {
            id: "height".into(),
            label: "Height".into(),
            value: r.object_height_mm.map_or("Unknown".into(), |h| format!("{} mm", one_decimal(h))),
        },
    ];
    if let Some(c) = r.filament_cost.filter(|c| *c > 0.0) {
        out.push(Tile { id: "cost".into(), label: "Material cost".into(), value: format!("{c:.2}") });
    }
    out
}

/// Everything the hub flagged, each in a sentence, once. `SliceResultView.warningLines`.
fn warning_lines(j: &WireJob, r: &WireResult) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    if j.state == "done_with_violations" {
        out.push(if j.progress.message.is_empty() { "A locked setting was changed.".to_string() } else { j.progress.message.clone() });
    }
    // A multi-plate project: Orca slices every plate and the hub reports the first plate's G-code. Said, not hidden,
    // because the queue gets that one file and the customer may have expected all of them.
    if let Some(n) = r.plate_count.filter(|n| *n > 1) {
        out.push(format!("This file has {n} plates. Orca sliced all of them, and the first plate is what goes to the queue."));
    }
    for w in j.warnings.iter().chain(r.warnings.iter()) {
        if !out.contains(w) {
            out.push(w.clone());
        }
    }
    out
}

fn clip(text: &str) -> Option<RawBlock> {
    let t = text.trim();
    if t.is_empty() {
        return None;
    }
    let n = t.chars().count();
    if n > MAX_RAW_SHOWN {
        let tail: String = t.chars().skip(n - MAX_RAW_SHOWN).collect();
        return Some(RawBlock { title: String::new(), text: tail, clipped: Some(format!("Showing the last {MAX_RAW_SHOWN} characters.")) });
    }
    Some(RawBlock { title: String::new(), text: t.to_string(), clipped: None })
}

fn failed(j: &WireJob) -> JobView {
    let e = j.result.as_ref().and_then(|r| r.error.as_ref());
    // The hub's typed error, or, if it somehow sent none, its own message: never a made-up reason.
    let message = match e {
        Some(e) => e.message.clone(),
        None if !j.progress.message.is_empty() => j.progress.message.clone(),
        None => "The slice did not finish.".to_string(),
    };
    let said = e.and_then(|e| e.recognised.clone()).filter(|s| !s.is_empty());
    let raw = e.and_then(|e| {
        let blocks: Vec<RawBlock> = [("Standard output", &e.stdout), ("Errors", &e.stderr), ("Log", &e.log)]
            .into_iter()
            .filter_map(|(title, text)| clip(text).map(|b| RawBlock { title: title.to_string(), ..b }))
            .collect();
        let exit_code = e.exit_code.map(|c| c.to_string());
        (!blocks.is_empty() || exit_code.is_some()).then_some(RawOutput { exit_code, blocks })
    });
    JobView::Failed { title: "This didn't slice".to_string(), message, said, raw }
}

/// Shape the hub's `GET /v1/slicer/jobs/{id}`. `printer_name` is who the slice was made for.
pub fn job_view(job: &Value, printer_name: &str) -> Result<JobView, String> {
    let j: WireJob = serde_json::from_value(job.clone())
        .map_err(|_| "The hub's answer about this slice could not be read. Try again in a moment.".to_string())?;
    if j.state == "queued" || j.state == "running" {
        let title = if j.phase == "baseline" {
            "Slicing it as the preset is"
        } else if j.request.overrides.is_empty() {
            "Slicing"
        } else {
            "Slicing with your changes"
        };
        return Ok(JobView::Running {
            title: title.to_string(),
            elapsed: elapsed(j.progress.elapsed_s),
            // A real percentage when Orca reported one. Otherwise no bar at all: a bar that creeps along on a
            // timer is a number nobody measured.
            progress: j.progress.percent.map(|p| p.clamp(0.0, 100.0) / 100.0),
            message: (!j.progress.message.is_empty()).then(|| j.progress.message.clone()),
            baseline_note: (j.phase == "baseline").then(|| {
                "Because you changed settings, your Mac slices twice: once as the preset is, then with your changes, so it can show what they did.".to_string()
            }),
            closing_note: CLOSING_NOTE.to_string(),
        });
    }
    let succeeded = (j.state == "done" || j.state == "done_with_violations") && j.result.as_ref().map_or(false, |r| r.ok);
    if !succeeded {
        return Ok(failed(&j));
    }
    let r = j.result.as_ref().expect("succeeded implies a result");
    let title = if j.state == "done_with_violations" {
        "Sliced, with a warning".to_string()
    } else {
        let who = if printer_name.is_empty() { "your printer" } else { printer_name };
        format!("Sliced for {who}")
    };
    let has_gcode = r.gcode_path.as_deref().map_or(false, |p| !p.is_empty());
    Ok(JobView::Done {
        title,
        tiles: tiles(r),
        warnings: warning_lines(&j, r),
        can_queue: has_gcode,
        no_gcode: (!has_gcode).then(|| NO_GCODE.to_string()),
        plan_expected: j.has_plan || !j.request.overrides.is_empty(),
        plate_count: r.plate_count,
        mix: crate::slice_mix::report(j.mix.as_ref()),
    })
}

/// The G-code path of a finished slice, and the id the hub gave the job: the only things that may be queued.
pub fn gcode_of(job: &Value) -> Option<String> {
    let j: WireJob = serde_json::from_value(job.clone()).ok()?;
    let ok = (j.state == "done" || j.state == "done_with_violations") && j.result.as_ref().map_or(false, |r| r.ok);
    ok.then(|| j.result.and_then(|r| r.gcode_path)).flatten().filter(|p| !p.is_empty())
}

pub fn job_id_of(job: &Value) -> Option<String> {
    serde_json::from_value::<WireJob>(job.clone()).ok().map(|j| j.job_id).filter(|s| !s.is_empty())
}

#[cfg(test)]
mod tests;
#[cfg(test)]
mod wire_contract;
