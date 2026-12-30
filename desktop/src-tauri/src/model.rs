//! The shapes the hub actually sends, decoded TOLERANTLY.
//!
//! Every struct here was checked against the live hub rather than against `docs/HUB-API-CONTRACT.md`
//! alone, because the contract leaves some scalar types open and the wire turned out to use both. The
//! notes marked LIVE record what came back.
//!
//! Tolerance is the rule, copied from the phone's `LenientEnum`: an unknown state must not make
//! the whole floor disappear. Every enum has a fallback, every optional really is optional, and
//! `#[serde(default)]` is on anything the hub may omit.

use serde::{Deserialize, Serialize};

// ----------------------------------------------------------------------------------- printers

/// What the printer is doing. The words are `PrinterState.label` from the phone, unchanged, so the
/// two screens never describe the same machine differently.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Default)]
#[serde(rename_all = "lowercase")]
pub enum State {
    Idle,
    Printing,
    Paused,
    Complete,
    Cancelled,
    Error,
    Offline,
    #[serde(other)]
    #[default]
    Unknown,
}

impl State {
    pub fn label(self) -> &'static str {
        match self {
            // ONE WORD FOR EVERY IDLE PRINTER (the A1 said "Done" while the SV08 and U1 said "Ready"). How
            // the last print ended is the card's second line, never the state word.
            State::Idle | State::Complete | State::Cancelled => "Ready",
            State::Printing => "Printing",
            State::Paused => "Paused",
            State::Error => "Error",
            State::Offline => "Offline",
            State::Unknown => "Unknown",
        }
    }

    /// The hub's own word for the state, as it sent it (`printing`, `paused`, ...). `unknown` for anything else.
    pub fn wire(self) -> &'static str {
        match self {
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

    pub fn is_active_job(self) -> bool {
        matches!(self, State::Printing | State::Paused)
    }

    /// The hub's own `print_queue.FREE_STATES`: `("idle", "complete", "cancelled")`.
    ///
    /// A printer that has finished or had its print cancelled is FREE — the print is over. This
    /// is read from the hub's list rather than reasoned about, because the hub is the thing that
    /// decides whether a start is accepted, and a screen that disagrees with it either offers a
    /// button that fails or hides one that would have worked.
    pub fn is_free(self) -> bool {
        matches!(self, State::Idle | State::Complete | State::Cancelled)
    }
}

/// LIVE: `eta_confidence` came back as the STRING "high" on one printer, "medium" on another and
/// the NUMBER 0.95 on the third, in a single response. The phone keeps a lenient scalar for this
/// reason; so does this.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(untagged)]
pub enum Confidence {
    Word(String),
    Number(f64),
}

impl Confidence {
    /// One word for the screen. A number is banded the way the phone bands it, so "0.95" and
    /// "high" read identically to the customer -- they are the same claim.
    pub fn word(&self) -> &'static str {
        match self {
            Confidence::Word(w) => match w.to_ascii_lowercase().as_str() {
                "high" => "high",
                "medium" => "medium",
                "low" => "low",
                _ => "unknown",
            },
            Confidence::Number(n) => {
                if *n >= 0.8 {
                    "high"
                } else if *n >= 0.5 {
                    "medium"
                } else {
                    "low"
                }
            }
        }
    }

    /// Whether to warn that the estimate is soft. Only "low" earns a warning: a pill on every row
    /// is a pill nobody reads.
    pub fn is_soft(&self) -> bool {
        self.word() == "low"
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Job {
    #[serde(default)]
    pub file: Option<String>,
    #[serde(default)]
    pub started_at: Option<String>,
    #[serde(default)]
    pub progress: Option<f64>,
    #[serde(default)]
    pub layer: Option<u32>,
    #[serde(default)]
    pub total_layers: Option<u32>,
    #[serde(default)]
    pub eta_at: Option<String>,
    /// Seconds of printing so far, when the printer reports it (Klipper does; Bambu does not). Names what a Stop loses.
    #[serde(default)]
    pub elapsed_s: Option<f64>,
    #[serde(default)]
    pub eta_confidence: Option<Confidence>,
    #[serde(default)]
    pub eta_note: Option<String>,
    #[serde(default)]
    pub thumbnail_url: Option<String>,
    // ROBUSTNESS CONTRACT. Every field below is absent from a hub that predates it,
    // and the app then does exactly what it did before. Each is read leniently: one odd value never fails the printer.
    /// Short words for the print's current stage ("Heating the bed"), said instead of "printing 0%".
    #[serde(default, deserialize_with = "lenient_text")]
    pub stage: Option<String>,
    /// `measured`, `header` or `unknown`. `unknown`: the finish time cannot be trusted yet, so none is drawn.
    #[serde(default, deserialize_with = "lenient_text")]
    pub finish_confidence: Option<String>,
    /// Set only while paused: since when, why, and whether the heaters are still on.
    #[serde(default, deserialize_with = "lenient_obj")]
    pub paused: Option<JobPause>,
    /// The next planned pause (a colour change), from the hub's live-pace forecast.
    #[serde(default, deserialize_with = "lenient_obj")]
    pub next_pause: Option<NextPause>,
    /// The tools (heads, AMS slots) the file uses, when the hub says. Only the whole numbers are kept.
    #[serde(default, deserialize_with = "lenient_ints")]
    pub tools_used: Vec<i64>,
    /// THE ONE ANSWER to "can an object be skipped on this print". `None` from an older hub: the old rule then applies.
    #[serde(default, deserialize_with = "lenient_obj")]
    pub skip: Option<SkipRule>,
}

/// `job.paused`.
#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq)]
pub struct JobPause {
    #[serde(default, deserialize_with = "lenient_text")]
    pub since: Option<String>,
    /// `colour_change`, `runout`, `user`, `error`, `door` or `unknown`.
    #[serde(default, deserialize_with = "lenient_text")]
    pub kind: Option<String>,
    #[serde(default, deserialize_with = "lenient_text")]
    pub text: Option<String>,
    #[serde(default)]
    pub nozzle_hot: Option<bool>,
    #[serde(default)]
    pub bed_hot: Option<bool>,
}

/// `job.next_pause` (the hub's `pause_forecast.payload`).
#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq)]
pub struct NextPause {
    #[serde(default, deserialize_with = "lenient_text")]
    pub label: Option<String>,
    #[serde(default, deserialize_with = "lenient_text")]
    pub at: Option<String>,
    /// The hub's own sentence. Preferred over anything built here.
    #[serde(default, deserialize_with = "lenient_text")]
    pub text: Option<String>,
}

/// `job.skip`.
#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq)]
pub struct SkipRule {
    #[serde(default)]
    pub available: bool,
    #[serde(default, deserialize_with = "lenient_text")]
    pub reason: Option<String>,
}

/// `plate`: whether the last print's part is still on the bed. `state`: `occupied`, `clear` or `unknown`.
#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq)]
pub struct Plate {
    #[serde(default, deserialize_with = "lenient_text")]
    pub state: Option<String>,
    #[serde(default, deserialize_with = "lenient_text")]
    pub since: Option<String>,
    #[serde(default, deserialize_with = "lenient_text")]
    pub file: Option<String>,
}

/// A string, or "absent" for anything else (a number, an object): never an error.
fn lenient_text<'de, D: serde::Deserializer<'de>>(d: D) -> Result<Option<String>, D::Error> {
    Ok(match Option::<serde_json::Value>::deserialize(d)? {
        Some(serde_json::Value::String(s)) if !s.trim().is_empty() => Some(s),
        _ => None,
    })
}

/// A list of whole numbers; anything else in it (or not a list at all) is dropped, never an error.
fn lenient_ints<'de, D: serde::Deserializer<'de>>(d: D) -> Result<Vec<i64>, D::Error> {
    Ok(match Option::<serde_json::Value>::deserialize(d)? {
        Some(serde_json::Value::Array(a)) => a.iter().filter_map(|v| v.as_i64()).collect(),
        _ => Vec::new(),
    })
}

/// An object of type `T`, or "absent" when it is not one: a malformed `paused` never fails the whole printer.
fn lenient_obj<'de, D: serde::Deserializer<'de>, T: serde::de::DeserializeOwned>(d: D) -> Result<Option<T>, D::Error> {
    Ok(Option::<serde_json::Value>::deserialize(d)?.and_then(|v| serde_json::from_value(v).ok()))
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Reading {
    #[serde(default)]
    pub current: Option<f64>,
    #[serde(default)]
    pub target: Option<f64>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Nozzle {
    #[serde(default)]
    pub id: Option<serde_json::Value>, // LIVE: the contract allows a string or a number.
    #[serde(default)]
    pub current: Option<f64>,
    #[serde(default)]
    pub target: Option<f64>,
    /// The nozzle doing the printing (exactly one row). Absent from an older hub.
    #[serde(default)]
    pub active: Option<bool>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Temps {
    #[serde(default)]
    pub nozzles: Vec<Nozzle>,
    #[serde(default)]
    pub bed: Option<Reading>,
    #[serde(default)]
    pub chamber: Option<Reading>,
}

impl Temps {
    /// The one to show where there is room for one: the hub's `active` row, else the first.
    pub fn active_nozzle(&self) -> Option<&Nozzle> {
        self.nozzles.iter().find(|n| n.active == Some(true)).or_else(|| self.nozzles.first())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Alert {
    #[serde(default)]
    pub id: Option<String>,
    #[serde(default)]
    pub at: Option<String>,
    #[serde(default)]
    pub level: Option<String>,
    #[serde(default)]
    pub text: Option<String>,
    // The five below are what the Alerts screen needs (`alerts.rs`). All optional: a hub that predates
    // any of them still decodes, and none changes how `alerts` is read elsewhere.
    /// The hub's own event name, if it ever stamps one. Wins over the words (`alerts::category_for`).
    #[serde(default)]
    pub kind: Option<String>,
    /// `false` on a RESOLVED alert. Read through `Alert::is_live`, never directly.
    #[serde(default)]
    pub live: Option<bool>,
    #[serde(default)]
    pub resolved_at: Option<String>,
    /// Why it ended: `no_longer_reported`, `print_failed`, `job_ended`, `cleared_by_hand`, ...
    #[serde(default)]
    pub resolution: Option<String>,
    /// `true` on a history row he moved there with Clear.
    #[serde(default)]
    pub dismissed: Option<bool>,
    /// Wave 3 (c): the hub froze a picture for this notice (`GET /v1/notices/{id}/picture`). Absent from an older hub.
    #[serde(default, alias = "pictureUrl")]
    pub picture_url: Option<String>,
}

impl Alert {
    /// IS THIS A PROBLEM THE PRINTER HAS RIGHT NOW? The phone's `PrinterAlert.isLive`: a missing flag
    /// means live, but a `resolved_at` beats a stray `live: true` (an earlier hub build marked resolved
    /// rows live while they merely lingered).
    pub fn is_live(&self) -> bool {
        self.live.unwrap_or(true) && self.resolved_at.is_none()
    }
}

/// One fan the printer reports. Only `controllable` ones can be set from the app.
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Fan {
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub label: Option<String>,
    #[serde(default)]
    pub pct: Option<f64>,
    #[serde(default)]
    pub controllable: bool,
}

/// A camera the printer reports. `snapshot_url` is deliberately not kept: the id is enough to ask
/// the hub for a still, and a path the hub sent is not one this app should hand back to it.
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Camera {
    pub id: String,
    #[serde(default)]
    pub name: Option<String>,
    /// The hub's own words for how fast this camera really is (the Snapmaker U1: "About one picture
    /// every few seconds, not smooth video."). Shown verbatim, never paraphrased.
    #[serde(default)]
    pub note: Option<String>,
    /// An ADDITIONAL camera (the hub's "Additional cameras": a Reolink on the SV08 Max), listed after the printer's own.
    /// Absent from an older hub. Never recorded, so it has no timeline.
    #[serde(default)]
    pub extra: bool,
    /// "top" when the print is in the top of this camera's picture (the A1's), so a box that crops it keeps the top.
    #[serde(default)]
    pub keep: Option<String>,
}

impl Camera {
    pub fn keeps_top(&self) -> bool {
        self.keep.as_deref() == Some("top")
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Printer {
    pub id: String,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub brand: Option<String>,
    #[serde(default)]
    pub model: Option<String>,
    #[serde(default)]
    pub colour: Option<String>,
    #[serde(default)]
    pub online: bool,
    #[serde(default)]
    pub state: State,
    #[serde(default)]
    pub tier: Option<String>,
    #[serde(default)]
    pub job: Option<Job>,
    /// Whether the last print's part is still on the plate (robustness contract). `None` from an older hub.
    #[serde(default, deserialize_with = "lenient_obj")]
    pub plate: Option<Plate>,
    #[serde(default)]
    pub temps: Option<Temps>,
    #[serde(default)]
    pub alerts: Vec<Alert>,
    /// When the hub last heard from this printer (ISO), or None when never heard. The app counts the age itself from
    /// this (docs/HUB-API-CONTRACT.md "Freshness"), so "Updated 3 s ago" keeps ticking without the hub.
    #[serde(default)]
    pub heard_at: Option<String>,
    /// Alerts that have aged out of `alerts`, newest first (`alert_history` on the wire). The bell's "Earlier".
    #[serde(default)]
    pub alert_history: Vec<Alert>,
    #[serde(default)]
    pub cameras: Vec<Camera>,
    /// LIVE: the SV08 Max reports 18 capabilities, the A1 reports 12 and "start" is NOT among
    /// them. So whether a print can be started is read from HERE and never assumed.
    #[serde(default)]
    pub capabilities: Vec<String>,
    /// `moonraker`, `bambu`, ... Decides which speed control is drawn (a slider or four named levels).
    #[serde(default)]
    pub family: Option<String>,
    /// 1.0 = 100 %. Klipper's `gcode_move.speed_factor`; Bambu's `spd_mag / 100`.
    #[serde(default)]
    pub speed_factor: Option<f64>,
    /// Bambu only: "Silent", "Standard", "Sport" or "Ludicrous".
    #[serde(default)]
    pub speed_level: Option<String>,
    /// 1.0 = 100 %. Klipper only. ABSENT from hubs that predate it, which is why it is optional: no
    /// value means no flow control is drawn, never a flow control claiming 100 %.
    #[serde(default)]
    pub flow_factor: Option<f64>,
    /// The light's state when the hub reports it; absent means the app claims nothing.
    #[serde(default)]
    pub light_on: Option<bool>,
    /// The live Z offset in mm, when the printer reports one.
    #[serde(default)]
    pub z_offset: Option<f64>,
    #[serde(default)]
    pub fans: Vec<Fan>,
    /// What is loaded, slot by slot, in the hub's own order (`materials` on the wire). Kept as raw values so one
    /// malformed entry cannot fail the whole printer; `materials.rs` reads them and skips what it cannot.
    #[serde(default)]
    pub materials: Vec<serde_json::Value>,
    /// One entry per AMS on a Bambu (`ams_units` on the wire, wave 3): humidity, temperature, drying. Absent from a hub that predates
    /// it. Raw, like `materials`, so one unreadable unit costs that unit; `ams.rs` reads them.
    #[serde(default)]
    pub ams_units: Vec<serde_json::Value>,
    /// How the newest print ended (`last_print` on the wire), sent only while the printer is idle. Raw, so a shape this app
    /// cannot read costs the second line, never the printer; `status::last_print_text_at` reads it.
    #[serde(default)]
    pub last_print: Option<serde_json::Value>,
    /// One row per PrintTool on a multi-tool Bambu (the H3C: nine; HUB-API-EXTENSIONS §8). Absent on every other
    /// printer. Raw, like `materials`, so one unreadable row costs that row, never the printer; `print_tools.rs` reads it.
    #[serde(default)]
    pub tools: Vec<serde_json::Value>,
    /// Notes for the printer's page (`notes` on the wire): plain words, never alerts. One may carry `retry: true`, which
    /// offers "Try the controls again". Raw, so one unreadable note costs that note, never the printer; `controls::notes_of` reads them.
    #[serde(default)]
    pub notes: Vec<serde_json::Value>,
}

impl Printer {
    /// Can this printer take a print RIGHT NOW?
    ///
    /// Two conditions, both read from the hub rather than guessed: it has to declare the `start`
    /// capability, and it has to be in one of the hub's own FREE states.
    ///
    /// **`complete` AND `cancelled` COUNT AS FREE, and leaving them out was a real bug.**
    /// `print_queue.FREE_STATES` is `("idle", "complete", "cancelled")` — a printer that has just
    /// finished a print is free, because the print is over. The first version required `Idle`
    /// alone, so the desktop refused to start anything on a printer that had just finished,
    /// while the hub would have accepted it happily. Caught by running the app against the live
    /// hub: the Snapmaker U1 finished mid-session, moved to `complete`, and the screen said
    /// "Snapmaker U1 is done." instead of offering a print — after every single print, for ever.
    ///
    /// LIVE the night this was written: the SV08 Max was printing, the A1 was printing and does
    /// not declare `start`, and the U1 finished. No print was started from here — both Klipper
    /// machines were mid-print and the A1 is another agent's.
    pub fn can_start_now(&self) -> bool {
        self.online
            && self.state.is_free()
            && self.capabilities.iter().any(|c| c == "start")
    }

    /// Why the Print button is not offered, in words the customer can act on. `None` when it is.
    pub fn why_not_startable(&self) -> Option<String> {
        if !self.online {
            return Some(format!("{} is offline.", self.display_name()));
        }
        if !self.capabilities.iter().any(|c| c == "start") {
            return Some(format!(
                "{} cannot be sent a file from here yet.",
                self.display_name()
            ));
        }
        if self.state.is_free() {
            return None;
        }
        match self.state {
            State::Printing => Some(format!("{} is printing already.", self.display_name())),
            State::Paused => Some(format!("{} has a paused print on it.", self.display_name())),
            State::Error => Some(format!("{} has stopped with an error.", self.display_name())),
            s => Some(format!("{} is {}.", self.display_name(), s.label().to_lowercase())),
        }
    }

    pub fn display_name(&self) -> String {
        if !self.name.is_empty() {
            return self.name.clone();
        }
        match (&self.brand, &self.model) {
            (Some(b), Some(m)) => format!("{b} {m}"),
            _ => self.id.clone(),
        }
    }
}

// ------------------------------------------------------------------------------------- folder

/// One file in the customer's PrinterPilot folder.
///
/// LIVE: the wire is snake_case (`size_text`, `has_thumbnail`, `last_printed`), which is NOT what
/// the Swift field names suggest -- those are remapped by a decoding strategy. Named as the wire
/// names them here so there is nothing to get wrong.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PilotFile {
    pub path: String,
    pub name: String,
    #[serde(default)]
    pub kind: Option<String>,
    #[serde(default)]
    pub kind_word: Option<String>,
    #[serde(default)]
    pub size: u64,
    /// THE HUB'S OWN WORDING for the size ("127 MB"). Used verbatim and never recomputed, so the
    /// phone and the desktop can never disagree about how big a file is.
    #[serde(default)]
    pub size_text: String,
    #[serde(default)]
    pub modified: Option<String>,
    #[serde(default)]
    pub last_opened: Option<String>,
    #[serde(default)]
    pub last_printed: Option<String>,
    #[serde(default)]
    pub has_thumbnail: bool,
}

impl PilotFile {
    /// Only G-code can be queued: `print_queue.FILE_SUFFIXES` is `(".gcode", ".gco", ".gc")`.
    /// A 3MF or an STL has to be sliced first, which is a different screen and is not built here.
    pub fn is_ready_to_print(&self) -> bool {
        let lower = self.name.to_lowercase();
        [".gcode", ".gco", ".gc"].iter().any(|s| lower.ends_with(s))
    }
}

/// What the hub's slicer takes (`slicer/runner.py` `MODEL_EXTS`). The hub is the authority and refuses anything else
/// in its own words; this only decides whether the Files sheet offers a Slice button.
const SLICEABLE: [&str; 6] = [".stl", ".3mf", ".obj", ".amf", ".step", ".stp"];

impl PilotFile {
    /// A model file OrcaSlicer on the hub's Mac can slice into G-code.
    pub fn can_slice(&self) -> bool {
        let lower = self.name.to_lowercase();
        SLICEABLE.iter().any(|s| lower.ends_with(s))
    }
}

/// WHICH PRINTER DOES THIS FILENAME LOOK LIKE IT WAS SLICED FOR?
///
/// A HINT, never an answer. The hub's `compatible()` needs to be told what a file was prepared
/// for, and this app genuinely does not know — so the customer is asked, and this pre-selects
/// the likely answer so the usual case is one tap instead of a quiz.
///
/// It works because slicers put the printer in the filename and his really do:
/// `100x Sovol SV08 MAX_Thimblet_1x_PLA_0.2_9h52m.gcode`,
/// `16x_Wyverns_60pct_SV08Max.gcode`, `20_plate_Sovol SV08 MAX_macaroon_FIXED...gcode`.
///
/// Returns every printer the name plausibly points at. More than one means the hint is useless
/// and the question is asked plainly; none means the same. Only a SINGLE match is offered as a
/// default, and even then the customer confirms it — a guess that is silently accepted is how
/// the check got switched off in the first place.
pub fn printers_the_name_suggests(file_name: &str, printers: &[Printer]) -> Vec<String> {
    let hay = squash(file_name);
    let mut hits = Vec::new();
    for p in printers {
        // The MODEL is the discriminating token ("sv08max", "u1", "a1"). A brand alone is not
        // enough: "Sovol" would match every Sovol he owns, which is the ambiguous case this
        // function is supposed to report rather than resolve.
        let model = squash(p.model.as_deref().unwrap_or_default());
        // A one-character model would match almost any filename, so it is not usable as a hint.
        if model.len() < 2 || !hay.contains(&model) {
            continue;
        }
        hits.push(p.id.clone());
    }
    hits
}

/// Lower-case, and drop everything that is not a letter or a digit, so "SV08 Max", "SV08Max" and
/// "sv08-max" are one token.
fn squash(s: &str) -> String {
    s.chars()
        .filter(|c| c.is_alphanumeric())
        .flat_map(|c| c.to_lowercase())
        .collect()
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Folder {
    #[serde(default)]
    pub path: String,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub items: Vec<PilotFile>,
    /// Sub-folders inside, which are NOT listed. Counted so a customer who put models one level
    /// down is TOLD they are there rather than shown fewer files than they have.
    #[serde(default)]
    pub folders: u32,
    #[serde(default)]
    pub truncated: bool,
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A REAL RESPONSE, trimmed, captured from the live hub 20:0x. Decoding this is the test: the fixture
    /// is evidence, not an invention.
    const LIVE_PRINTERS: &str = r#"[
      {"id":"sv08-max","name":"SV08 Max","brand":"Sovol","model":"SV08 Max","state":"printing",
       "online":true,"tier":"full",
       "job":{"file":"16x_Wyverns_60pct_SV08Max.gcode","progress":0.77,"layer":46,
              "total_layers":109,"eta_at":"2025-09-29T04:01:44Z","eta_confidence":"high",
              "thumbnail_url":null},
       "temps":{"nozzles":[{"id":"0","current":220.1,"target":220.0}],
                "bed":{"current":60.0,"target":60.0},"chamber":{"current":38.0,"target":null}},
       "capabilities":["status","camera","files","pause","resume","stop","speed","fans","temps",
                       "light","start","calibrate","gcode_console","jog","extrude","bed_mesh",
                       "macros","skip_objects"]},
      {"id":"snapmaker-u1","name":"Snapmaker U1","brand":"Snapmaker","model":"U1","state":"printing",
       "online":true,"tier":"full",
       "job":{"file":"Blocky_Paddle_FUSED_v2.gcode","progress":0.59,"layer":12,"total_layers":20,
              "eta_at":"2025-09-28T20:21:24Z","eta_confidence":"medium","thumbnail_url":null},
       "capabilities":["status","camera","files","pause","resume","stop","speed","fans","temps",
                       "light","start","gcode_console","jog","extrude","bed_mesh","macros",
                       "skip_objects"]},
      {"id":"bambu-a1","name":"Bambu A1","brand":"Bambu Lab","model":"A1","state":"paused",
       "online":true,"tier":"control",
       "job":{"file":"12x50mm 0.2mm layer, 5 walls, 15% infill","progress":0.0,"layer":0,
              "total_layers":250,"eta_at":"2025-09-28T20:03:04Z","eta_confidence":0.95,
              "thumbnail_url":null},
       "capabilities":["status","camera","files","pause","resume","stop","speed","fans","temps",
                       "light","gcode_console"]}
    ]"#;

    #[test]
    fn the_live_printers_response_decodes() {
        let ps: Vec<Printer> = serde_json::from_str(LIVE_PRINTERS).unwrap();
        assert_eq!(ps.len(), 3);
        assert_eq!(ps[0].display_name(), "SV08 Max");
        assert_eq!(ps[0].state, State::Printing);
        assert_eq!(ps[0].job.as_ref().unwrap().layer, Some(46));
        assert_eq!(ps[0].job.as_ref().unwrap().total_layers, Some(109));
        assert_eq!(ps[2].state, State::Paused);
    }

    /// The same field arrived as a string and as a number IN ONE RESPONSE. A strict decoder would
    /// have dropped the whole printer list over it.
    #[test]
    fn eta_confidence_decodes_as_both_a_word_and_a_number() {
        let ps: Vec<Printer> = serde_json::from_str(LIVE_PRINTERS).unwrap();
        let c0 = ps[0].job.as_ref().unwrap().eta_confidence.clone().unwrap();
        let c2 = ps[2].job.as_ref().unwrap().eta_confidence.clone().unwrap();
        assert_eq!(c0, Confidence::Word("high".into()));
        assert_eq!(c2, Confidence::Number(0.95));
        // And both reduce to one word for the screen.
        assert_eq!(c0.word(), "high");
        assert_eq!(c2.word(), "high");
        assert!(!c0.is_soft() && !c2.is_soft());
        assert!(Confidence::Number(0.2).is_soft());
        assert_eq!(Confidence::Number(0.6).word(), "medium");
        assert!(Confidence::Word("LOW".into()).is_soft(), "case must not matter");
    }

    /// An unknown state must leave the rest of the floor standing.
    #[test]
    fn an_unknown_state_falls_back_instead_of_failing_the_whole_list() {
        let ps: Vec<Printer> =
            serde_json::from_str(r#"[{"id":"x","state":"levitating"},{"id":"y","state":"idle"}]"#)
                .unwrap();
        assert_eq!(ps.len(), 2);
        assert_eq!(ps[0].state, State::Unknown);
        assert_eq!(ps[0].state.label(), "Unknown");
        assert_eq!(ps[1].state, State::Idle);
    }

    /// A printer with nothing but an id must still decode: that is a hub mid-discovery.
    #[test]
    fn a_nearly_empty_printer_decodes() {
        let p: Printer = serde_json::from_str(r#"{"id":"new-one"}"#).unwrap();
        assert_eq!(p.display_name(), "new-one");
        assert!(!p.online);
        assert_eq!(p.state, State::Unknown);
        assert!(p.job.is_none());
        assert!(!p.can_start_now());
    }

    #[test]
    fn the_state_words_are_the_phones_words() {
        assert_eq!(State::Complete.label(), "Ready", "one word for every idle printer, not 'Done'");
        assert_eq!(State::Cancelled.label(), "Ready");
        assert_eq!(State::Idle.label(), "Ready");
        assert_eq!(State::Printing.label(), "Printing");
        assert_eq!(State::Paused.label(), "Paused");
        assert_eq!(State::Error.label(), "Error");
        assert_eq!(State::Offline.label(), "Offline");
        assert!(State::Printing.is_active_job() && State::Paused.is_active_job());
        assert!(!State::Idle.is_active_job() && !State::Complete.is_active_job());
    }

    /// THE WHOLE POINT OF `can_start_now`. On the live machine all three printers were unstartable
    /// for three DIFFERENT reasons, and each has to be said differently.
    #[test]
    fn none_of_the_live_printers_could_take_a_print_and_each_says_why() {
        let ps: Vec<Printer> = serde_json::from_str(LIVE_PRINTERS).unwrap();
        for p in &ps {
            assert!(!p.can_start_now(), "{} should not be startable", p.display_name());
        }
        assert_eq!(ps[0].why_not_startable().unwrap(), "SV08 Max is printing already.");
        assert_eq!(ps[1].why_not_startable().unwrap(), "Snapmaker U1 is printing already.");
        // The A1 is paused AND has no `start` capability. The capability is the more useful
        // answer, because resuming would not make a file sendable.
        assert_eq!(
            ps[2].why_not_startable().unwrap(),
            "Bambu A1 cannot be sent a file from here yet."
        );
    }

    /// THE BUG RUNNING THE APP FOUND. The hub's FREE_STATES includes `complete` and `cancelled`,
    /// so a printer that has just finished is free. Requiring `idle` alone meant the desktop
    /// refused to start the next print after every print — which is exactly what happened to the
    /// Snapmaker U1 live, mid-session.
    #[test]
    fn a_printer_that_has_just_finished_can_take_the_next_print() {
        for s in ["complete", "cancelled", "idle"] {
            let p: Printer = serde_json::from_str(&format!(
                r#"{{"id":"snapmaker-u1","name":"Snapmaker U1","state":"{s}","online":true,
                     "capabilities":["status","start"]}}"#
            ))
            .unwrap();
            assert!(p.can_start_now(), "a printer in state {s} is free per print_queue.FREE_STATES");
            assert!(p.why_not_startable().is_none(), "{s}");
        }
    }

    /// And the states that are genuinely NOT free stay refused, each with its own sentence.
    #[test]
    fn a_busy_or_broken_printer_is_refused_with_its_own_reason() {
        let mk = |s: &str| -> Printer {
            serde_json::from_str(&format!(
                r#"{{"id":"x","name":"SV08 Max","state":"{s}","online":true,
                     "capabilities":["start"]}}"#
            ))
            .unwrap()
        };
        for (s, want) in [
            ("printing", "SV08 Max is printing already."),
            ("paused", "SV08 Max has a paused print on it."),
            ("error", "SV08 Max has stopped with an error."),
        ] {
            let p = mk(s);
            assert!(!p.can_start_now(), "{s}");
            assert_eq!(p.why_not_startable().unwrap(), want);
        }
    }

    /// `is_free` must be the hub's list and not a superset of it. `printing` and `paused` are the
    /// two that would be catastrophic to call free.
    #[test]
    fn is_free_is_exactly_the_hubs_three_states() {
        for s in [State::Idle, State::Complete, State::Cancelled] {
            assert!(s.is_free(), "{s:?}");
        }
        for s in [State::Printing, State::Paused, State::Error, State::Offline, State::Unknown] {
            assert!(!s.is_free(), "{s:?} must never be treated as free");
        }
    }

    #[test]
    fn an_idle_printer_that_declares_start_can_take_a_print() {
        let p: Printer = serde_json::from_str(
            r#"{"id":"sv08-max","name":"SV08 Max","state":"idle","online":true,
                "capabilities":["status","start"]}"#,
        )
        .unwrap();
        assert!(p.can_start_now());
        assert!(p.why_not_startable().is_none());
    }

    /// Idle but without the capability is NOT startable. A button offered here would be refused
    /// by the hub, which reads to the customer as the app being broken.
    #[test]
    fn idle_without_the_start_capability_is_not_startable() {
        let p: Printer = serde_json::from_str(
            r#"{"id":"bambu-a1","name":"Bambu A1","state":"idle","online":true,
                "capabilities":["status","pause","resume"]}"#,
        )
        .unwrap();
        assert!(!p.can_start_now());
        assert_eq!(p.why_not_startable().unwrap(), "Bambu A1 cannot be sent a file from here yet.");
    }

    #[test]
    fn an_offline_printer_says_offline_before_anything_else() {
        let p: Printer = serde_json::from_str(
            r#"{"id":"x","name":"Shed printer","state":"idle","online":false,
                "capabilities":["start"]}"#,
        )
        .unwrap();
        assert!(!p.can_start_now());
        assert_eq!(p.why_not_startable().unwrap(), "Shed printer is offline.");
    }

    // --------------------------------------------------------------------------- folder

    /// A REAL row from the live `/v1/folder/files`, snake_case and all.
    const LIVE_FILE: &str = r#"{
      "path":"/Users/alex/Documents/PrinterPilot/16x_Wyverns_60pct_SV08Max.gcode",
      "name":"16x_Wyverns_60pct_SV08Max.gcode","kind":"gcode","kind_word":"G-code file",
      "size":436798947,"size_text":"417 MB","modified":"2025-09-22T07:11:04Z",
      "last_opened":null,"last_printed":"2025-09-28T19:32:33Z","has_thumbnail":true}"#;

    #[test]
    fn the_live_folder_row_decodes_including_its_snake_case_keys() {
        let f: PilotFile = serde_json::from_str(LIVE_FILE).unwrap();
        assert_eq!(f.name, "16x_Wyverns_60pct_SV08Max.gcode");
        assert_eq!(f.size, 436_798_947);
        assert_eq!(f.size_text, "417 MB", "the hub's own wording, carried through");
        assert_eq!(f.kind_word.as_deref(), Some("G-code file"));
        assert_eq!(f.last_printed.as_deref(), Some("2025-09-28T19:32:33Z"));
        assert!(f.last_opened.is_none());
        assert!(f.has_thumbnail);
    }

    /// Only G-code is queueable. The live folder holds 38 G-code, 27 3MF and 3 STL, so this is
    /// the difference between offering Print on 38 files and offering it on 68 and failing on 30.
    #[test]
    fn only_gcode_is_ready_to_print() {
        let mk = |n: &str| PilotFile {
            path: n.into(),
            name: n.into(),
            kind: None,
            kind_word: None,
            size: 1,
            size_text: "1 B".into(),
            modified: None,
            last_opened: None,
            last_printed: None,
            has_thumbnail: false,
        };
        for yes in ["a.gcode", "a.GCODE", "a.gco", "a.gc", "16x_Wyverns_60pct_SV08Max.gcode"] {
            assert!(mk(yes).is_ready_to_print(), "{yes}");
        }
        for no in ["a.3mf", "a.stl", "a.STL", "a.gcode.zip", "gcode", "a.step"] {
            assert!(!mk(no).is_ready_to_print(), "{no}");
        }
    }

    // ------------------------------------------------- which printer was this file made for

    /// THE HINT, ON HIS REAL FILENAMES. These are four actual names from the live folder, and
    /// the hint has to get them right or the one-tap case does not exist.
    #[test]
    fn the_hint_reads_his_real_filenames() {
        let ps: Vec<Printer> = serde_json::from_str(LIVE_PRINTERS).unwrap();
        for (name, want) in [
            ("100x Sovol SV08 MAX_Thimblet_1x_PLA_0.2_9h52m.gcode", vec!["sv08-max"]),
            ("16x_Wyverns_60pct_SV08Max.gcode", vec!["sv08-max"]),
            ("20_plate_Sovol SV08 MAX_macaroon_FIXED_PLA_0.2_6h41m.gcode", vec!["sv08-max"]),
            // Spelling, spacing and case must not matter: "SV08 Max" and "SV08Max" are one token.
            ("thing-sv08-max.gcode", vec!["sv08-max"]),
        ] {
            assert_eq!(printers_the_name_suggests(name, &ps), want, "{name}");
        }
    }

    /// A name that says NOTHING yields no hint, so the sheet asks plainly rather than
    /// pre-selecting a machine the file may not be for. Silently guessing is the bug this
    /// replaced.
    #[test]
    fn a_name_that_names_no_printer_yields_no_hint() {
        let ps: Vec<Printer> = serde_json::from_str(LIVE_PRINTERS).unwrap();
        for name in ["benchy.gcode", "Blocky_Paddle_FUSED_v2.gcode", "final_v3.gcode", ""] {
            assert!(
                printers_the_name_suggests(name, &ps).is_empty(),
                "{name} should not have produced a hint"
            );
        }
    }

    /// A one- or two-character model is not a usable hint: "A1" and "U1" appear inside ordinary
    /// words and numbers all the time. A model under two characters is refused outright, and
    /// this test records what the short-model printers actually do.
    #[test]
    fn a_very_short_model_does_not_match_half_the_folder() {
        let ps: Vec<Printer> = serde_json::from_str(LIVE_PRINTERS).unwrap();
        // "Blocky_Paddle_FUSED_v2" contains no "a1" or "u1", so nothing fires.
        assert!(printers_the_name_suggests("Blocky_Paddle_FUSED_v2.gcode", &ps).is_empty());
        // But a name that really does carry the model is matched, which is the point.
        assert_eq!(printers_the_name_suggests("bracket_A1_0.2mm.gcode", &ps), vec!["bambu-a1"]);
    }

    /// AMBIGUITY IS REPORTED, NOT RESOLVED. Two printers of the same model means the hint cannot
    /// pick, and the caller must ask. Returning one of them would be a guess wearing a fact's
    /// clothes.
    #[test]
    fn two_printers_of_one_model_produce_two_suggestions_so_the_caller_must_ask() {
        let ps: Vec<Printer> = serde_json::from_str(
            r#"[{"id":"shed","name":"Shed SV08","brand":"Sovol","model":"SV08 Max"},
                {"id":"office","name":"Office SV08","brand":"Sovol","model":"SV08 Max"}]"#,
        )
        .unwrap();
        let got = printers_the_name_suggests("16x_Wyverns_60pct_SV08Max.gcode", &ps);
        assert_eq!(got.len(), 2, "both must be offered: {got:?}");
    }

    /// A printer with no model cannot be hinted at, and must not crash or match everything.
    #[test]
    fn a_printer_with_no_model_is_never_suggested() {
        let ps: Vec<Printer> = serde_json::from_str(r#"[{"id":"mystery","name":"Mystery"}]"#).unwrap();
        assert!(printers_the_name_suggests("anything.gcode", &ps).is_empty());
        assert!(printers_the_name_suggests("", &ps).is_empty());
    }

    #[test]
    fn an_empty_folder_response_decodes_to_an_empty_folder() {
        let f: Folder = serde_json::from_str(r#"{"path":"/x","name":"PrinterPilot","items":[]}"#).unwrap();
        assert!(f.items.is_empty());
        assert_eq!(f.folders, 0);
        assert!(!f.truncated);
    }
}
