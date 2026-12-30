//! PRINTER CONTROLS: what the printer screen offers, in every state, and the one route it sends them
//! through. Every decision is made here; the webview draws buttons and sliders and nothing else.
//!
//! RULES THIS FILE KEEPS
//!
//! * **The desktop never decides policy.** Every safety rule lives in the hub (`executor.py`): the
//!   state check, the per-printer allowlist, the confirmation card. This file builds the request the hub
//!   expects, reads the answer the hub gave, and shows it. It has no allowlist of its own.
//! * **The one write goes to `/v1/printers/{id}/commands`** and to nothing else. The detail screen's READS
//!   (`printer_detail`, the camera, the object list) stay GETs.
//! * **`expect_state` is always the state the screen is showing.** If the printer has moved on, the hub
//!   answers 409, nothing is sent, and the screen reloads.
//! * **Offered only when it can work, and in the states the phone offers it** (`PrinterControlCards.swift`).
//!   Nothing at all on an offline or watch-tier printer. Heaters, fans, the light and the emergency stop in
//!   every other state, idle included, as on the phone. Pause, resume, cancel, speed, flow, Z offset and
//!   skipping objects only while a print is running or paused. Each one also needs its capability. Flow is
//!   drawn only when the printer reports `flow_factor`; a light only claims a state when the hub says one.
//! * **Moving, extruding and calibrating only when the printer is not working on a print** (idle, done, cancelled or
//!   stopped with an error), as on the phone. While a print is running or paused the screen says so instead of
//!   offering them. Calibrating is asked about in the app first ("make sure the bed is clear"); the hub's card, if it
//!   raises one, is still shown.
//! * **The emergency stop is confirmed IN THE APP, at once, and never held for a card**. The screen asks "Emergency
//!   stop?" itself the moment the button is pressed; on Yes the request carries `confirmed_in_app: "emergency_stop"`
//!   (`confirmed_in_app_mark`) and the hub sends `M112` straight away. Without that mark (console, chat) `M112` still
//!   cards. Two taps, always.
//! * **Two actions are confirmed IN THE APP before they are sent**: stop ("Cancel this print? It cannot be
//!   undone.") and skipping objects. Because the customer has already said yes to that exact action, a hub
//!   card for the same request is answered automatically with its token. Nothing else is ever auto-confirmed:
//!   a card for a heater switched off, or a speed outside the usual range, is the hub's decision and is shown.
//! * **After any send the screen re-reads the printer**, so it shows the printer's values and never the
//!   number the customer typed.

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use crate::model::{Printer, State};

// ------------------------------------------------------------------------------------- limits

/// Klipper speed slider, percent. The hub accepts any positive value and asks about the unusual ones.
pub const SPEED_MIN: u32 = 50;
pub const SPEED_MAX: u32 = 250;
pub const SPEED_STEP: u32 = 5;
pub const FLOW_MIN: u32 = 80;
pub const FLOW_MAX: u32 = 120;
pub const NOZZLE_MAX: f64 = 300.0;
pub const NOZZLE_MAX_SV08: f64 = 310.0;
/// The Bambu H3C's nozzles go to 350 C. The hub's printer document carries no temperature limit, so this MIRRORS
/// `hub/printerpilot_hub/printer_limits.json` (`bambu-lab/h3c` `nozzle_temp_max_c` 350, from Bambu's spec and Bambu
/// Studio's `N10.json` `nozzle_temp_range [0, 350]`). Change both together.
pub const NOZZLE_MAX_H3C: f64 = 350.0;
pub const BED_MAX: f64 = 110.0;
/// The H3C's bed goes to 120 C: `hub/printerpilot_hub/printer_limits.json` `bambu-lab/h3c` `bed_temp_max_c` 120 (Bambu's
/// spec, Bambu Studio `N10.json` `bed_temp_range [0, 120]`). The hub's Bambu driver allows the same. Change both together.
pub const BED_MAX_H3C: f64 = 120.0;
/// The most the hub's `temp` action takes at all (`executor.validate`).
const HUB_TEMP_CEILING: f64 = 350.0;
/// The hub's own limit on one Z adjustment, mm (`safety_profiles.json`).
pub const Z_LIMIT_MM: f64 = 1.0;
pub const Z_STEPS_MM: [f64; 2] = [0.01, 0.05];

/// A Bambu has four named speeds and nothing between them. The percentages are the ones the hub sends
/// to the printer for each (`bambu.py`).
pub const BAMBU_LEVELS: [(&str, u32); 4] = [("Silent", 50), ("Standard", 100), ("Sport", 124), ("Ludicrous", 166)];

// ------------------------------------------------------------------------------------- the view

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SpeedLevel {
    pub label: String,
    pub pct: u32,
    pub current: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum SpeedKind {
    /// Klipper: a slider.
    Slider,
    /// Bambu: four named buttons.
    Levels,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SpeedView {
    pub kind: SpeedKind,
    /// The printer's own value, rounded to a whole percent. None when it did not say.
    pub current_pct: Option<u32>,
    pub min: u32,
    pub max: u32,
    pub step: u32,
    /// Empty for a slider.
    pub levels: Vec<SpeedLevel>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FlowView {
    pub current_pct: u32,
    pub min: u32,
    pub max: u32,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct HeaterView {
    /// "Nozzle", "Head 1".."Head 4", "Bed".
    pub label: String,
    /// "nozzle" or "bed".
    pub heater: String,
    /// The nozzle id the hub wants, set whenever there is more than one nozzle.
    pub tool: Option<String>,
    pub current: Option<f64>,
    pub target: Option<f64>,
    pub max: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FanView {
    pub name: String,
    pub label: String,
    pub pct: Option<u32>,
    pub controllable: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LightView {
    /// None = the hub did not say, so the screen claims nothing and offers both buttons.
    pub on: Option<bool>,
    /// A Bambu's chamber light can flash (the hub maps it to Bambu's ledctrl `flashing` mode), as on the phone.
    pub can_flash: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ZView {
    /// "Offset -0.04 mm", or a plain statement that the printer did not say.
    pub line: String,
    pub steps: Vec<f64>,
}

/// The phone's Movement card: jog steps, home buttons, Home all.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MotionView {
    /// mm per press on X and Y. The first is not the default; `xy_default` is.
    pub xy_steps: Vec<f64>,
    pub xy_default: f64,
    pub z_steps: Vec<f64>,
    pub z_default: f64,
}

/// The phone's Extrusion card: two fixed retracts, a push of a chosen length, at a chosen speed.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ExtrudeView {
    pub retracts: Vec<f64>,
    pub length_min: f64,
    pub length_max: f64,
    pub length_default: f64,
    /// mm/s.
    pub speeds: Vec<f64>,
    pub speed_default: f64,
}

/// One calibration the printer can run, with the in-app question asked before it is sent.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CalibrationTile {
    /// The hub's word (`qgl`, `bed_mesh`).
    pub kind: String,
    pub title: String,
    pub question: String,
    pub detail: String,
}

/// The phone's idle banner, word for word.
pub const IDLE_ONLY: &str = "Only available when the printer is idle.";
pub const CALIBRATE_DETAIL: &str = "The printer will home and move across the bed. Make sure the bed is clear.";
pub const XY_STEPS: [f64; 3] = [1.0, 10.0, 50.0];
pub const Z_STEPS: [f64; 3] = [0.1, 1.0, 10.0];
pub const EXTRUDE_SPEEDS: [f64; 4] = [1.0, 3.0, 5.0, 10.0];
pub const EXTRUDE_MAX: f64 = 50.0;

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ControlsView {
    pub printer_id: String,
    /// The state the screen is showing, as the hub's own word. Sent back as `expect_state`.
    pub expect_state: String,
    /// False when nothing below is drawn at all.
    pub offered: bool,
    /// Why nothing is offered, when that is worth saying.
    pub note: Option<String>,
    pub can_pause: bool,
    pub can_resume: bool,
    pub can_stop: bool,
    /// The emergency stop (M112): any state the panel is offered in (reachable, not watch-tier), on a printer that takes `stop`, never on a Bambu (which
    /// has no M112). The phone offers it in the same states.
    pub can_emergency_stop: bool,
    pub speed: Option<SpeedView>,
    pub flow: Option<FlowView>,
    pub heaters: Vec<HeaterView>,
    pub fans: Vec<FanView>,
    pub light: Option<LightView>,
    pub z_offset: Option<ZView>,
    pub can_skip_objects: bool,
    /// Moving the head: offered when the printer is not working on a print.
    pub motion: Option<MotionView>,
    pub extrude: Option<ExtrudeView>,
    pub calibrations: Vec<CalibrationTile>,
    /// Said in place of moving, extruding and calibrating while a print is running or paused, on a printer that has them.
    pub idle_only_note: Option<String>,
    /// The hub's notes for this printer, in its order. A note with `offers_retry` carries "Try the controls again".
    pub notes: Vec<NoteView>,
}

/// One hub note on the printer's page (the phone's `PrinterNote`).
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct NoteView {
    pub id: String,
    pub text: String,
    /// The hub set `retry: true`: "Try the controls again" can clear this note.
    pub offers_retry: bool,
}

/// Read the hub's `notes`. A note with no words is skipped, one with no id takes its place in the list, and `retry` is
/// true only when the hub said exactly `true`.
pub fn notes_of(p: &Printer) -> Vec<NoteView> {
    p.notes
        .iter()
        .enumerate()
        .filter_map(|(i, n)| {
            let text = n.get("text")?.as_str()?.trim();
            if text.is_empty() {
                return None;
            }
            let id = n.get("id").and_then(|v| v.as_str()).map(str::to_string).unwrap_or_else(|| format!("note-{i}"));
            Some(NoteView { id, text: text.to_string(), offers_retry: n.get("retry").and_then(|v| v.as_bool()) == Some(true) })
        })
        .collect()
}

/// `POST /v1/printers/{id}/controls/retry`: ask the hub to forget that the printer refused one of its commands. Sends nothing to the printer.
pub fn retry_path(printer_id: &str) -> String {
    format!("/v1/printers/{}/controls/retry", crate::hub::path_key(printer_id))
}

/// What the screen is told after "Try the controls again" (the phone's `ControlsRetry.run`).
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RetryOutcome {
    /// The hub forgot the refusal, so the note goes.
    pub forgotten: bool,
    /// What the printer can do now, as the hub answered. Empty when the hub said nothing.
    pub capabilities: Vec<String>,
    /// Words for the person when it did not work, else None.
    pub message: Option<String>,
}

pub const RETRY_OLD_HUB: &str = "This hub cannot do that yet. The controls come back by themselves within 12 hours.";

/// The hub's answer `{forgotten, capabilities}`. Anything unreadable is "not forgotten", never "forgotten".
pub fn retry_outcome(body: &serde_json::Value) -> RetryOutcome {
    RetryOutcome {
        forgotten: body.get("forgotten").and_then(|v| v.as_bool()).unwrap_or(false),
        capabilities: body
            .get("capabilities")
            .and_then(|v| v.as_array())
            .map(|a| a.iter().filter_map(|c| c.as_str().map(str::to_string)).collect())
            .unwrap_or_default(),
        message: None,
    }
}

pub fn state_word(s: State) -> &'static str {
    match s {
        State::Idle => "idle",
        State::Printing => "printing",
        State::Paused => "paused",
        State::Complete => "complete",
        State::Cancelled => "cancelled",
        State::Error => "error",
        State::Offline => "offline",
        State::Unknown => "unknown",
    }
}

fn has(p: &Printer, cap: &str) -> bool {
    p.capabilities.iter().any(|c| c == cap)
}

fn is_bambu(p: &Printer) -> bool {
    p.family.as_deref().map(|f| f.eq_ignore_ascii_case("bambu")).unwrap_or(false)
}

fn is_sv08(p: &Printer) -> bool {
    p.model.as_deref().map(|m| m.to_ascii_lowercase().contains("sv08")).unwrap_or(false)
}

fn is_h3c(p: &Printer) -> bool {
    p.model.as_deref().map(|m| m.to_ascii_lowercase().contains("h3c")).unwrap_or(false)
}

/// The most a nozzle editor offers on this printer: 350 on an H3C, 310 on an SV08, 300 otherwise. Every nozzle row's
/// `max` is this, and the window's editor refuses anything above `max`.
pub fn nozzle_max_for(p: &Printer) -> f64 {
    if is_h3c(p) {
        NOZZLE_MAX_H3C
    } else if is_sv08(p) {
        NOZZLE_MAX_SV08
    } else {
        NOZZLE_MAX
    }
}

/// The most a bed editor offers on this printer: 120 on an H3C, 110 otherwise.
pub fn bed_max_for(p: &Printer) -> f64 {
    if is_h3c(p) {
        BED_MAX_H3C
    } else {
        BED_MAX
    }
}

/// Controls exist on a printer that is reachable and is not a watch-tier machine (which can be looked at and
/// nothing more). Which controls, in which state, is `build`'s decision.
pub fn is_offered(p: &Printer) -> bool {
    p.online && p.state != State::Offline && p.tier.as_deref() != Some("watch")
}

/// The phone's `PrinterRules.isIdle`: the states in which the head may be moved, filament pushed, or the bed probed.
pub fn is_idle(s: State) -> bool {
    matches!(s, State::Idle | State::Complete | State::Cancelled | State::Error)
}

/// The SV08 levels its gantry (QGL) as well as measuring its bed; every other printer measures its bed. The phone's list.
pub fn calibrations_of(p: &Printer) -> Vec<CalibrationTile> {
    let tile = |kind: &str, title: &str| CalibrationTile {
        kind: kind.to_string(),
        title: title.to_string(),
        question: format!("Run {title}?"),
        detail: CALIBRATE_DETAIL.to_string(),
    };
    if is_sv08(p) { vec![tile("qgl", "QGL"), tile("bed_mesh", "Bed mesh")] } else { vec![tile("bed_mesh", "Bed mesh")] }
}

/// "Head 1".."Head 4" by position when there are several, "Nozzle" when there is one.
pub fn nozzle_label(index: usize, count: usize) -> String {
    if count > 1 { format!("Head {}", index + 1) } else { "Nozzle".to_string() }
}

fn nozzle_id(n: &crate::model::Nozzle, index: usize) -> String {
    match &n.id {
        Some(Value::String(s)) if !s.is_empty() => s.clone(),
        Some(v) if !v.is_null() && !matches!(v, Value::String(_)) => v.to_string(),
        _ => index.to_string(),
    }
}

fn whole_pct(factor: f64) -> u32 {
    (factor * 100.0).round().max(0.0) as u32
}

pub fn speed_of(p: &Printer) -> Option<SpeedView> {
    if !has(p, "speed") {
        return None;
    }
    let current = p.speed_factor.filter(|f| f.is_finite() && *f > 0.0).map(whole_pct);
    if is_bambu(p) {
        let live = p.speed_level.as_deref().map(|s| s.trim().to_ascii_lowercase());
        let levels = BAMBU_LEVELS
            .iter()
            .map(|(label, pct)| SpeedLevel {
                label: label.to_string(),
                pct: *pct,
                current: live.as_deref() == Some(&label.to_ascii_lowercase()),
            })
            .collect();
        Some(SpeedView { kind: SpeedKind::Levels, current_pct: current, min: 50, max: 166, step: 1, levels })
    } else {
        Some(SpeedView {
            kind: SpeedKind::Slider,
            current_pct: current,
            min: SPEED_MIN,
            max: SPEED_MAX,
            step: SPEED_STEP,
            levels: Vec::new(),
        })
    }
}

pub fn flow_of(p: &Printer) -> Option<FlowView> {
    // The hub's flow command runs under the `speed` capability. A Bambu has no flow command at all.
    if is_bambu(p) || !has(p, "speed") {
        return None;
    }
    let f = p.flow_factor.filter(|f| f.is_finite() && *f > 0.0)?;
    Some(FlowView { current_pct: whole_pct(f), min: FLOW_MIN, max: FLOW_MAX })
}

pub fn heaters_of(p: &Printer) -> Vec<HeaterView> {
    if !has(p, "temps") {
        return Vec::new();
    }
    let Some(t) = &p.temps else { return Vec::new() };
    let many = t.nozzles.len() > 1;
    let nozzle_cap = nozzle_max_for(p);
    let mut out: Vec<HeaterView> = t
        .nozzles
        .iter()
        .enumerate()
        .map(|(i, n)| HeaterView {
            label: nozzle_label(i, t.nozzles.len()),
            heater: "nozzle".to_string(),
            tool: if many { Some(nozzle_id(n, i)) } else { None },
            current: n.current.filter(|v| v.is_finite()),
            target: n.target.filter(|v| v.is_finite()),
            max: nozzle_cap,
        })
        .collect();
    if let Some(b) = &t.bed {
        out.push(HeaterView {
            label: "Bed".to_string(),
            heater: "bed".to_string(),
            tool: None,
            current: b.current.filter(|v| v.is_finite()),
            target: b.target.filter(|v| v.is_finite()),
            max: bed_max_for(p),
        });
    }
    out
}

pub fn fans_of(p: &Printer) -> Vec<FanView> {
    if !has(p, "fans") {
        return Vec::new();
    }
    p.fans
        .iter()
        .filter(|f| !f.name.is_empty())
        .map(|f| FanView {
            name: f.name.clone(),
            label: f.label.clone().filter(|l| !l.is_empty()).unwrap_or_else(|| f.name.clone()),
            pct: f.pct.filter(|v| v.is_finite()).map(|v| v.round().clamp(0.0, 100.0) as u32),
            controllable: f.controllable,
        })
        .collect()
}

/// "Offset -0.04 mm", or a plain statement that the printer did not say. Never "-0.00".
pub fn z_line(z: Option<f64>) -> String {
    match z.filter(|v| v.is_finite()) {
        Some(v) => format!("Offset {:+.2} mm", if v.abs() < 0.005 { 0.0 } else { v }),
        None => "The printer did not say what its offset is right now.".to_string(),
    }
}

/// Everything the printer screen may offer, decided from the printer the hub just described.
pub fn build(p: &Printer) -> ControlsView {
    let word = state_word(p.state).to_string();
    let none = |note: Option<String>| ControlsView {
        printer_id: p.id.clone(),
        expect_state: word.clone(),
        offered: false,
        note,
        can_pause: false,
        can_resume: false,
        can_stop: false,
        can_emergency_stop: false,
        speed: None,
        flow: None,
        heaters: Vec::new(),
        fans: Vec::new(),
        light: None,
        z_offset: None,
        can_skip_objects: false,
        motion: None,
        extrude: None,
        calibrations: Vec::new(),
        idle_only_note: None,
        notes: Vec::new(),
    };
    if !is_offered(p) {
        return ControlsView { notes: notes_of(p), ..none(None) };
    }
    // The print's own controls: only while there is a print to pause, cancel, speed up or skip parts of.
    let job = p.state.is_active_job();
    // Moving, extruding and calibrating: only when the printer is not working on one (the phone's `PrinterRules.isIdle`).
    let idle = is_idle(p.state);
    ControlsView {
        offered: true,
        can_pause: p.state == State::Printing && has(p, "pause"),
        can_resume: p.state == State::Paused && has(p, "resume"),
        can_stop: job && has(p, "stop"),
        can_emergency_stop: has(p, "stop") && !is_bambu(p),
        speed: if job { speed_of(p) } else { None },
        flow: if job { flow_of(p) } else { None },
        heaters: heaters_of(p),
        fans: fans_of(p),
        light: if has(p, "light") { Some(LightView { on: p.light_on, can_flash: is_bambu(p) }) } else { None },
        z_offset: if job && has(p, "z_offset") {
            Some(ZView { line: z_line(p.z_offset), steps: Z_STEPS_MM.to_vec() })
        } else {
            None
        },
        can_skip_objects: job && has(p, "skip_objects"),
        motion: if idle && has(p, "jog") {
            Some(MotionView { xy_steps: XY_STEPS.to_vec(), xy_default: 10.0, z_steps: Z_STEPS.to_vec(), z_default: 1.0 })
        } else {
            None
        },
        extrude: if idle && has(p, "extrude") {
            Some(ExtrudeView {
                retracts: vec![-1.0, -5.0],
                length_min: 1.0,
                length_max: EXTRUDE_MAX,
                length_default: 10.0,
                speeds: EXTRUDE_SPEEDS.to_vec(),
                speed_default: 5.0,
            })
        } else {
            None
        },
        calibrations: if idle && has(p, "calibrate") { calibrations_of(p) } else { Vec::new() },
        idle_only_note: (!idle && ["jog", "extrude", "calibrate"].iter().any(|c| has(p, c))).then(|| IDLE_ONLY.to_string()),
        notes: notes_of(p),
        ..none(None)
    }
}

// ----------------------------------------------------------------------------------- the request

/// What the customer asked for, in the app's own closed vocabulary. The webview can name nothing else, so it
/// cannot ask for an action this app does not draw a control for.
#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum ControlRequest {
    Pause,
    Resume,
    Stop,
    Speed { pct: f64 },
    Flow { pct: f64 },
    /// `tool` is the nozzle id, present whenever the printer has more than one.
    Nozzle { tool: Option<String>, target: f64 },
    Bed { target: f64 },
    Fan { name: String, pct: f64 },
    /// `flash` = a Bambu's flashing chamber light. Absent means a plain on or off.
    Light {
        on: bool,
        #[serde(default)]
        flash: bool,
    },
    /// M112. The hub always answers it with its own card.
    EmergencyStop,
    /// A Z nudge in mm; negative moves the nozzle closer to the bed.
    ZOffset { mm: f64 },
    SkipObjects { names: Vec<String> },
    /// Move one axis by `distance` mm (negative is the other way).
    Jog { axis: String, distance: f64 },
    /// `axes` is the hub's word: XY, Z or ALL.
    Home { axes: String },
    /// Push (positive) or pull back (negative) `length` mm at `speed` mm/s.
    Extrude { length: f64, speed: f64 },
    /// `calibration` is one of the printer's calibrations (`calibrations_of`), the hub's `kind`. Not called `kind` here
    /// because `kind` is the tag that says which request this is.
    Calibrate { calibration: String },
    /// Wave 3 (a): set one reel's colour. `slot` is the hub's slot number, `colour_hex` six hex digits. The hub decides everything else
    /// (idle passes, printing or paused is a card, a tray the job uses is refused, an RFID reel is refused).
    ///
    /// `colourHex` on the wire: `rename_all` on an enum renames the VARIANTS only, never their fields, so without this the app's `{
    /// kind: 'slotColour', slot, colourHex }` (api.ts `ControlRequest`) failed to decode ("missing field `colour_hex`") and every
    /// colour change on the Mac showed "The hub sent an answer this app could not read" (found by the Mac sweep).
    SlotColour {
        slot: i64,
        #[serde(rename = "colourHex")]
        colour_hex: String,
    },
}

/// THE BED NEVER GOES UNDER 50 DEGREES WHILE A PRINT IS RUNNING OR PAUSED. The hub refuses it too; this app's own door
/// refuses it first, so a screen with a bug cannot send it. 1 to 49 is refused; Off (0) is allowed (it is the customer's call, asked
/// behind a confirm), and anything is allowed while the printer is not printing or paused.
pub const BED_FLOOR_C: f64 = 50.0;

pub fn bed_floor_refusal(request: &ControlRequest, expect_state: &str) -> Option<String> {
    let ControlRequest::Bed { target } = request else { return None };
    let running = matches!(expect_state, "printing" | "paused");
    (running && *target > 0.0 && *target < BED_FLOOR_C).then(|| {
        format!(
            "The bed was not changed. While a print is running or paused it stays at {BED_FLOOR_C:.0}° or more, so the print does not come loose. Choose {BED_FLOOR_C:.0}° or more, or Off."
        )
    })
}

/// `SET_GCODE_OFFSET Z_ADJUST=<mm> MOVE=1`, exactly as the phone sends it: two decimals, a full stop for the
/// separator whatever the computer's language, a minus sign for closer and none for further, never "-0.00".
pub fn z_line_to_send(mm: f64) -> Result<String, String> {
    if !mm.is_finite() || mm.abs() > Z_LIMIT_MM {
        return Err(format!("A Z nudge is at most {Z_LIMIT_MM:.0} mm at a time."));
    }
    let v = if mm.abs() < 0.005 { 0.0 } else { mm };
    Ok(format!("SET_GCODE_OFFSET Z_ADJUST={v:.2} MOVE=1"))
}

fn pct_arg(pct: f64, what: &str) -> Result<Value, String> {
    if !pct.is_finite() || pct <= 0.0 {
        return Err(format!("{what} needs a percentage above zero."));
    }
    Ok(json!(pct.round() as i64))
}

impl ControlRequest {
    /// The hub's action word and its args.
    pub fn wire(&self) -> Result<(&'static str, Value), String> {
        Ok(match self {
            ControlRequest::Pause => ("pause", json!({})),
            ControlRequest::Resume => ("resume", json!({})),
            ControlRequest::Stop => ("stop", json!({})),
            ControlRequest::Speed { pct } => ("speed", json!({ "pct": pct_arg(*pct, "Speed")? })),
            ControlRequest::Flow { pct } => ("flow", json!({ "pct": pct_arg(*pct, "Flow")? })),
            ControlRequest::Nozzle { tool, target } => {
                let t = checked_target(*target)?;
                match tool.as_deref().filter(|s| !s.is_empty()) {
                    Some(id) => ("temp", json!({ "heater": "nozzle", "tool": id, "target": t })),
                    None => ("temp", json!({ "heater": "nozzle", "target": t })),
                }
            }
            ControlRequest::Bed { target } => ("temp", json!({ "heater": "bed", "target": checked_target(*target)? })),
            ControlRequest::Fan { name, pct } => {
                if name.is_empty() {
                    return Err("Say which fan.".to_string());
                }
                if !pct.is_finite() || !(0.0..=100.0).contains(pct) {
                    return Err("A fan speed is between 0 and 100 percent.".to_string());
                }
                ("fan", json!({ "name": name, "pct": pct.round() as i64 }))
            }
            ControlRequest::Light { on: _, flash: true } => ("light", json!({ "on": true, "mode": "flashing" })),
            ControlRequest::Light { on, flash: false } => ("light", json!({ "on": on })),
            ControlRequest::EmergencyStop => ("gcode", json!({ "line": "M112" })),
            ControlRequest::ZOffset { mm } => ("gcode", json!({ "line": z_line_to_send(*mm)? })),
            ControlRequest::Jog { axis, distance } => {
                let a = axis.to_ascii_uppercase();
                if !["X", "Y", "Z"].contains(&a.as_str()) {
                    return Err("Pick X, Y or Z.".to_string());
                }
                if !distance.is_finite() || *distance == 0.0 || distance.abs() > 50.0 {
                    return Err("A move is between 0 and 50 mm at a time.".to_string());
                }
                ("jog", json!({ "axis": a, "distance": distance }))
            }
            ControlRequest::Home { axes } => {
                let a = axes.to_ascii_uppercase();
                if !["XY", "Z", "ALL"].contains(&a.as_str()) {
                    return Err("Home XY, Z or everything.".to_string());
                }
                ("home", json!({ "axes": a }))
            }
            ControlRequest::Extrude { length, speed } => {
                if !length.is_finite() || length.abs() < 1.0 || length.abs() > EXTRUDE_MAX {
                    return Err(format!("Push or pull between 1 and {EXTRUDE_MAX:.0} mm at a time."));
                }
                if !EXTRUDE_SPEEDS.contains(speed) {
                    return Err("Pick one of the speeds offered.".to_string());
                }
                ("extrude", json!({ "length": length, "speed": speed }))
            }
            ControlRequest::Calibrate { calibration } => {
                if !["qgl", "bed_mesh"].contains(&calibration.as_str()) {
                    return Err("That is not a calibration this app offers.".to_string());
                }
                ("calibrate", json!({ "kind": calibration }))
            }
            ControlRequest::SlotColour { slot, colour_hex } => {
                if *slot < 0 {
                    return Err("Pick a reel to change.".to_string());
                }
                ("slot_colour", json!({ "slot": slot, "colour_hex": crate::materials::checked_colour(colour_hex)? }))
            }
            ControlRequest::SkipObjects { names } => {
                if names.is_empty() || names.iter().any(|n| n.is_empty()) {
                    return Err("Pick the objects to skip.".to_string());
                }
                ("exclude_object", json!({ "names": names }))
            }
        })
    }

    /// The hub's marker for the emergency stop the customer has JUST confirmed in the app (`executor.APP_ESTOP_MARK`):
    /// only for that request, and only when the app says it asked. Anything else carries no marker.
    pub fn confirmed_in_app_mark(&self, customer_confirmed: bool) -> Option<&'static str> {
        (customer_confirmed && matches!(self, ControlRequest::EmergencyStop)).then_some(APP_ESTOP_MARK)
    }

    /// True for the two requests the app has ALREADY asked the customer about in its own words (cancel, and
    /// skipping named objects). Their hub card is answered automatically; every other request's card is shown.
    pub fn confirmed_in_app(&self) -> bool {
        matches!(self, ControlRequest::Stop | ControlRequest::SkipObjects { .. } | ControlRequest::SlotColour { .. })
    }
}

fn checked_target(t: f64) -> Result<i64, String> {
    if !t.is_finite() || !(0.0..=HUB_TEMP_CEILING).contains(&t) {
        return Err(format!("A temperature is between 0 and {HUB_TEMP_CEILING:.0} degrees."));
    }
    Ok(t.round() as i64)
}

/// The body of `POST /v1/printers/{id}/commands`. `expect_state` is ALWAYS present (the hub refuses a
/// request without one); `confirm_token` is present only on the resend after a card.
pub fn request_body(action: &str, args: &Value, expect_state: &str, confirm_token: Option<&str>) -> Value {
    let mut b = json!({ "action": action, "args": args, "expect_state": expect_state });
    if let Some(t) = confirm_token.filter(|t| !t.is_empty()) {
        b["confirm_token"] = json!(t);
    }
    b
}

// ------------------------------------------------------------------------------------ the answer

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Card {
    pub title: String,
    pub what_happens: String,
    pub why_risky: String,
}

/// What the hub's answer means for the screen. Everything except `Sent` leaves the printer as it was.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum Outcome {
    /// 200. `response` is the printer's own reply text, when it sent one.
    #[serde(rename_all = "camelCase")]
    Sent { response: Option<String> },
    /// 409. The printer was no longer in the state the screen showed. Nothing was sent.
    StateChanged { message: String },
    /// 428. The hub wants the customer's yes. Resend the IDENTICAL request with this token within a minute.
    #[serde(rename_all = "camelCase")]
    NeedsConfirm { token: String, card: Card, expires_in_s: u64 },
    /// 422, 502, 404, or anything else the hub refused, in the hub's own words.
    Refused { message: String },
    /// 503. The hub's kill switch is on.
    KillSwitch { message: String },
}

/// What the hub reads as "the app asked, and the customer said yes" for the emergency stop (hub `executor.py`).
pub const APP_ESTOP_MARK: &str = "emergency_stop";

pub const STATE_CHANGED_MESSAGE: &str = "The printer changed while you were looking. Nothing was sent.";

fn text(v: &Value, k: &str) -> Option<String> {
    v.get(k).and_then(Value::as_str).map(str::trim).filter(|s| !s.is_empty()).map(str::to_string)
}

/// "<reason> <fix>", the hub's two sentences kept together; or a plain line naming the status when it sent neither.
fn said(status: u16, body: &Value) -> String {
    match (text(body, "reason"), text(body, "fix")) {
        (Some(r), Some(f)) => format!("{r} {f}"),
        (Some(r), None) => r,
        (None, Some(f)) => f,
        (None, None) => format!("{} Nothing was sent.", crate::hub::unsaid(status)),
    }
}

pub fn interpret(status: u16, body: &Value) -> Outcome {
    match status {
        200..=299 => Outcome::Sent { response: text(body, "response") },
        409 => Outcome::StateChanged { message: STATE_CHANGED_MESSAGE.to_string() },
        428 => match text(body, "confirm_token") {
            Some(token) => {
                let card = body.get("card").cloned().unwrap_or(Value::Null);
                Outcome::NeedsConfirm {
                    token,
                    card: Card {
                        title: text(&card, "title").unwrap_or_else(|| "Confirm".to_string()),
                        what_happens: text(&card, "what_happens").unwrap_or_default(),
                        why_risky: text(&card, "why_risky").unwrap_or_default(),
                    },
                    expires_in_s: body.get("expires_in_s").and_then(Value::as_u64).unwrap_or(60),
                }
            }
            None => Outcome::Refused {
                message: "The hub wanted a confirmation but did not say how to give it. Nothing was sent.".to_string(),
            },
        },
        503 => Outcome::KillSwitch { message: said(status, body) },
        _ => Outcome::Refused { message: said(status, body) },
    }
}

/// The token to resend with, if this answer to THIS request should be answered without asking again: the hub
/// asked for a card, and the customer already confirmed this exact action in the app. Never for any other
/// request, never when the customer's own confirmation was not given first, and never twice: a request that
/// already carried a token and was asked again is shown, not looped.
pub fn auto_resend_token<'a>(
    req: &ControlRequest,
    customer_confirmed: bool,
    already_sent_token: bool,
    outcome: &'a Outcome,
) -> Option<&'a str> {
    match outcome {
        Outcome::NeedsConfirm { token, .. } if customer_confirmed && !already_sent_token && req.confirmed_in_app() => {
            Some(token.as_str())
        }
        _ => None,
    }
}

// ----------------------------------------------------------------------------------- the objects

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PlateObject {
    pub name: String,
    /// What to call it: the hub's `label` ("Dragon 3"), else the name made short ("Object 4").
    pub label: String,
    /// The number drawn on the plate and in the list, from 1: the hub's `number` when every object has a distinct one,
    /// else plate order, front row first and left to right inside a row.
    pub number: u32,
    /// "x,y x,y ..." in the 0..1 plate space, y already flipped so the front of the bed is the bottom.
    pub points: String,
    pub cx: f64,
    pub cy: f64,
    pub skipped: bool,
    pub current: bool,
    #[serde(skip)]
    hub_number: Option<i64>,
    #[serde(skip)]
    height: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ObjectsView {
    /// Width over depth of the plate, so the picture has the right shape.
    pub aspect: f64,
    pub objects: Vec<PlateObject>,
    /// Said when there is nothing to pick.
    pub note: Option<String>,
}

fn pair(v: &Value) -> Option<(f64, f64)> {
    let a = v.as_array()?;
    Some((a.first()?.as_f64()?, a.get(1)?.as_f64()?))
}

/// "arm_ID_3_copy_0" reads "Object 4"; other names keep their last three words (the iPhone's rule, `PrintObject.shortName`).
pub fn short_name(name: &str) -> String {
    let lower = name.to_lowercase();
    if let Some(at) = lower.find("id_") {
        let digits: String = lower[at + 3..].chars().take_while(char::is_ascii_digit).collect();
        if let Ok(n) = digits.parse::<u32>() {
            return format!("Object {}", n + 1);
        }
    }
    let parts: Vec<&str> = name.split('_').collect();
    if parts.len() > 2 { parts[parts.len() - 3..].join(" ") } else { name.to_string() }
}

/// Numbers the plate. The hub's numbers are used only when EVERY object has one and no two share it (a half-numbered plate
/// would put two objects behind one badge); otherwise front row first, left to right inside a row. In plate space the
/// front of the bed is the BOTTOM of the picture (large cy), and objects whose centres differ by less than half an
/// object's height are one row.
fn number_objects(objects: &mut [PlateObject]) {
    let hub: Vec<Option<i64>> = objects.iter().map(|o| o.hub_number).collect();
    let mut distinct = hub.clone();
    distinct.sort();
    distinct.dedup();
    if !objects.is_empty() && hub.iter().all(|n| n.is_some_and(|n| n > 0)) && distinct.len() == objects.len() {
        for (o, n) in objects.iter_mut().zip(hub) {
            o.number = n.unwrap_or(0) as u32;
        }
        return;
    }
    let mut heights: Vec<f64> = objects.iter().map(|o| o.height).filter(|h| *h > 0.0).collect();
    heights.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let tolerance = if heights.is_empty() { 0.02 } else { (heights[heights.len() / 2] / 2.0).max(0.002) };
    let mut by_front: Vec<usize> = (0..objects.len()).collect();
    by_front.sort_by(|a, b| objects[*b].cy.partial_cmp(&objects[*a].cy).unwrap_or(std::cmp::Ordering::Equal));
    let mut rows: Vec<Vec<usize>> = Vec::new();
    let mut row_start = 0.0;
    for i in by_front {
        match rows.last_mut() {
            Some(row) if row_start - objects[i].cy <= tolerance => row.push(i),
            _ => {
                row_start = objects[i].cy;
                rows.push(vec![i]);
            }
        }
    }
    let mut next = 1;
    for mut row in rows {
        row.sort_by(|a, b| objects[*a].cx.partial_cmp(&objects[*b].cx).unwrap_or(std::cmp::Ordering::Equal));
        for i in row {
            objects[i].number = next;
            next += 1;
        }
    }
}

/// The plate, from `GET /v1/printers/{id}/objects`. An object with no outline is drawn as nothing rather
/// than as a guess: it can still be picked from the list under the picture.
pub fn objects_view(wire: &Value) -> ObjectsView {
    let excluded: Vec<String> = wire
        .get("excluded")
        .and_then(Value::as_array)
        .map(|a| a.iter().filter_map(|x| x.as_str().map(str::to_string)).collect())
        .unwrap_or_default();
    let current = text(wire, "current_object");
    let raw: Vec<(String, Vec<(f64, f64)>, Option<(f64, f64)>, Option<String>, Option<i64>)> = wire
        .get("objects")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(|o| {
                    let name = text(o, "name")?;
                    let poly = o.get("polygon").and_then(Value::as_array).map(|p| p.iter().filter_map(pair).collect()).unwrap_or_default();
                    Some((name, poly, o.get("center").and_then(pair), text(o, "label"), o.get("number").and_then(Value::as_i64)))
                })
                .collect()
        })
        .unwrap_or_default();
    // The plate's size, else the span of what is on it.
    let bed = wire.get("bed").and_then(|b| Some((b.get("width")?.as_f64()?, b.get("height")?.as_f64()?))).filter(|(w, h)| *w > 0.0 && *h > 0.0);
    let (w, h) = bed.unwrap_or_else(|| {
        let xs = raw.iter().flat_map(|o| o.1.iter().map(|p| p.0)).fold(0.0_f64, f64::max);
        let ys = raw.iter().flat_map(|o| o.1.iter().map(|p| p.1)).fold(0.0_f64, f64::max);
        (xs.max(1.0), ys.max(1.0))
    });
    let u = |x: f64, y: f64| ((x / w).clamp(0.0, 1.0), (1.0 - y / h).clamp(0.0, 1.0));
    let mut objects: Vec<PlateObject> = raw
        .into_iter()
        .map(|(name, poly, center, label, hub_number)| {
            let pts: Vec<(f64, f64)> = poly.iter().map(|(x, y)| u(*x, *y)).collect();
            let (cx, cy) = center
                .map(|(x, y)| u(x, y))
                .or_else(|| {
                    if pts.is_empty() {
                        None
                    } else {
                        let n = pts.len() as f64;
                        Some((pts.iter().map(|p| p.0).sum::<f64>() / n, pts.iter().map(|p| p.1).sum::<f64>() / n))
                    }
                })
                .unwrap_or((0.5, 0.5));
            PlateObject {
                label: label.unwrap_or_else(|| short_name(&name)),
                number: 0,
                hub_number,
                height: pts.iter().map(|p| p.1).fold(f64::MIN, f64::max) - pts.iter().map(|p| p.1).fold(f64::MAX, f64::min),
                points: pts.iter().map(|(x, y)| format!("{x:.4},{y:.4}")).collect::<Vec<_>>().join(" "),
                skipped: excluded.contains(&name),
                current: current.as_deref() == Some(name.as_str()),
                name,
                cx,
                cy,
            }
        })
        .collect();
    number_objects(&mut objects);
    let note = if objects.is_empty() {
        Some("This print has no separate objects to skip. The file was not sliced with object labels.".to_string())
    } else {
        None
    };
    ObjectsView { aspect: w / h, objects, note }
}

#[cfg(test)]
mod tests;
