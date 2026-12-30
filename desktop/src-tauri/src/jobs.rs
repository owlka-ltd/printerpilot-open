//! PRINT HISTORY, in words: what the Jobs tab says about every print the hub has recorded, and what
//! the screen behind a row says about one.
//!
//! A port of the phone's `JobsLogic` / `PrintFlags` / `JobDetailLogic` / `PictureSampling`. Nothing
//! here asks the hub for judgement; it reads two stores the hub already keeps -- the RECORDER (the
//! file, the pictures, the flags) and the LEDGER (the printer, nozzle, filaments, how it ended) --
//! and joins them. The webview gets finished sentences and draws them.
//!
//! THE ONE RULE THAT MATTERS MORE THAN THE REST, copied from the phone: **a fact the hub did not
//! record is not drawn.** Not blank, not "unknown", not a default. A print made before a field
//! existed simply has fewer rows. Every wording below is a statement about the RECORD, never about
//! the print: "the hub recorded no reason" is a fact we hold; "nothing went wrong" is not.
//!
//! THREAT MODEL, stated so nobody reviews it against one it never claimed: this guards against
//! ACCIDENTS (a guessed nozzle, a diagnosis the app made up, a count that misleads). It is not a
//! defence against a hub that lies.
//!
//! READ-ONLY. Nothing in this module, and no command that uses it, sends anything to a printer.

use chrono::{DateTime, TimeZone, Utc};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::model::PilotFile;

// ------------------------------------------------------------------------------------- times

/// The hub writes `2025-05-30T09:12:03Z`. Anything RFC 3339 is accepted; a time with no zone is
/// read as UTC, because the hub's own `iso()` is UTC.
pub fn parse_ts(s: &str) -> Option<DateTime<Utc>> {
    if let Ok(d) = DateTime::parse_from_rfc3339(s) {
        return Some(d.with_timezone(&Utc));
    }
    chrono::NaiveDateTime::parse_from_str(s, "%Y-%m-%dT%H:%M:%S%.f")
        .ok()
        .map(|n| Utc.from_utc_datetime(&n))
}

/// `Format.duration`: "2h 5m", "14m", "<1m".
pub fn duration(seconds: f64) -> String {
    let s = seconds.round().max(0.0) as i64;
    let (h, m) = (s / 3600, (s % 3600) / 60);
    if h > 0 {
        format!("{h}h {m}m")
    } else if m > 0 {
        format!("{m}m")
    } else {
        "<1m".to_string()
    }
}

/// `Format.temp`: "35°".
pub fn temp(c: f64) -> String {
    format!("{}°", c.round() as i64)
}

/// `JobDetailBuilder.dayTime`: "Fri 30 May, 09:12", in the zone given (the screen passes local time).
pub fn day_time<Tz: TimeZone>(d: DateTime<Utc>, tz: &Tz) -> String
where
    Tz::Offset: std::fmt::Display,
{
    d.with_timezone(tz).format("%a %-d %b, %H:%M").to_string()
}

fn clock<Tz: TimeZone>(d: DateTime<Utc>, tz: &Tz) -> String
where
    Tz::Offset: std::fmt::Display,
{
    d.with_timezone(tz).format("%H:%M").to_string()
}

/// "5 min. ago", "2 hr. ago", "3 days ago": the phone's short relative style. Approximate on
/// purpose past a week (a week is seven days, a month thirty); a row only needs the order of
/// magnitude, and the exact time is on the screen behind it.
pub fn relative(then: DateTime<Utc>, now: DateTime<Utc>) -> String {
    let secs = (now - then).num_seconds();
    if secs < 0 {
        return "in the future".to_string();
    }
    let mins = secs / 60;
    let hours = mins / 60;
    let days = hours / 24;
    match () {
        _ if secs < 60 => "now".to_string(),
        _ if mins < 60 => format!("{mins} min. ago"),
        _ if hours < 24 => format!("{hours} hr. ago"),
        _ if days == 1 => "1 day ago".to_string(),
        _ if days < 7 => format!("{days} days ago"),
        _ if days < 30 => format!("{} wk. ago", days / 7),
        _ if days < 365 => format!("{} mo. ago", days / 30),
        _ => format!("{} yr. ago", days / 365),
    }
}

// ----------------------------------------------------------------------------------- the words

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Tone {
    Neutral,
    Good,
    Warning,
    Bad,
    Info,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FlagKind {
    Pause,
    Error,
    Ai,
    State,
    Other,
}

impl FlagKind {
    /// A word the app does not know is `Other`, never an error: a newer hub must not blank History.
    fn from_word(w: &str) -> FlagKind {
        match w {
            "pause" => FlagKind::Pause,
            "error" => FlagKind::Error,
            "ai" => FlagKind::Ai,
            "state" => FlagKind::State,
            _ => FlagKind::Other,
        }
    }
}

#[derive(Debug, Clone)]
pub struct Flag {
    pub at: DateTime<Utc>,
    pub layer: Option<i64>,
    pub kind: FlagKind,
    pub text: String,
}

#[derive(Debug, Clone)]
pub struct Segment {
    pub job_id: String,
    pub frames: i64,
}

/// One print as a person means it (the hub records in SEGMENTS; a hub restart closes one and
/// opens another seconds later, so one long print can be several).
#[derive(Debug, Clone)]
pub struct PrintRun {
    pub print_id: String,
    pub file: String,
    pub started_at: DateTime<Utc>,
    pub ended_at: Option<DateTime<Utc>>,
    pub duration_s: f64,
    /// `in_progress`, `complete`, `cancelled`, `error`, or `not_recorded`.
    pub state: String,
    pub frames: i64,
    pub flags: Vec<Flag>,
    pub segments: Vec<Segment>,
    /// Set by the caller after fetching: the hub's rows do not name their printer.
    pub printer_id: Option<String>,
    /// The hub LEDGER's pause figures for this print, the same ones the job detail uses, so the History row and the
    /// detail cannot disagree. `None` from a hub that does not send them, and when the ledger has no certain match.
    pub pauses: Option<i64>,
    pub paused_s: Option<f64>,
    pub paused_unwatched_s: Option<f64>,
    pub paused_has_blind_spot: Option<bool>,
    /// The hub's own name for the print (`display_name`) and the settings words under it (`display_detail`). Absent
    /// from a hub that predates the rule; `print_name::of` then applies the same rule to the file name.
    pub display_name: Option<String>,
    pub display_detail: Option<String>,
}

#[derive(Deserialize)]
struct RawFlag {
    #[serde(default)]
    at: Option<String>,
    #[serde(default)]
    layer: Option<i64>,
    #[serde(default)]
    kind: String,
    #[serde(default)]
    text: String,
}

#[derive(Deserialize)]
struct RawSegment {
    #[serde(default)]
    job_id: String,
    #[serde(default)]
    frames: i64,
}

#[derive(Deserialize)]
struct RawRun {
    print_id: String,
    #[serde(default)]
    file: String,
    started_at: String,
    #[serde(default)]
    ended_at: Option<String>,
    #[serde(default)]
    duration_s: f64,
    #[serde(default)]
    state: String,
    #[serde(default)]
    frames: i64,
    #[serde(default)]
    flags: Vec<RawFlag>,
    #[serde(default)]
    segments: Vec<RawSegment>,
    #[serde(default)]
    pauses: Option<i64>,
    #[serde(default)]
    paused_s: Option<f64>,
    #[serde(default)]
    paused_unwatched_s: Option<f64>,
    #[serde(default)]
    paused_has_blind_spot: Option<bool>,
    #[serde(default)]
    display_name: Option<String>,
    #[serde(default)]
    display_detail: Option<String>,
}

/// Decode what the hub sent, ONE ROW AT A TIME, keeping every row that can be read.
///
/// The phone's `LossyList`: a single print the app cannot decode must not make every other print
/// vanish. A row with no usable start time is the one thing that cannot be placed in a timeline, so
/// that row alone is skipped.
pub fn decode_runs(values: &[Value], printer_id: &str) -> Vec<PrintRun> {
    values
        .iter()
        .filter_map(|v| serde_json::from_value::<RawRun>(v.clone()).ok())
        .filter_map(|r| {
            let started_at = parse_ts(&r.started_at)?;
            let flags = r
                .flags
                .iter()
                .map(|f| Flag {
                    // A flag whose time cannot be read is still a flag worth showing; it takes the
                    // print's start rather than being dropped.
                    at: f.at.as_deref().and_then(parse_ts).unwrap_or(started_at),
                    layer: f.layer,
                    kind: FlagKind::from_word(&f.kind),
                    text: f.text.clone(),
                })
                .collect();
            Some(PrintRun {
                print_id: r.print_id,
                file: r.file,
                started_at,
                ended_at: r.ended_at.as_deref().and_then(parse_ts),
                duration_s: r.duration_s,
                state: r.state,
                frames: r.frames,
                flags,
                segments: r.segments.into_iter().map(|s| Segment { job_id: s.job_id, frames: s.frames }).collect(),
                printer_id: Some(printer_id.to_string()),
                pauses: r.pauses,
                paused_s: r.paused_s,
                paused_unwatched_s: r.paused_unwatched_s,
                paused_has_blind_spot: r.paused_has_blind_spot,
                display_name: r.display_name,
                display_detail: r.display_detail,
            })
        })
        .collect()
}

// ---------------------------------------------------------------------------- how it ended

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Outcome {
    Recording,
    Finished,
    Stopped,
    Failed,
    NotRecorded,
}

impl Outcome {
    /// `RecordingOutcome.init(printState:)`. A word we do not know is `NotRecorded`, never shown raw.
    pub fn of(state: &str) -> Outcome {
        match state {
            "in_progress" => Outcome::Recording,
            "complete" => Outcome::Finished,
            "cancelled" => Outcome::Stopped,
            "error" => Outcome::Failed,
            _ => Outcome::NotRecorded,
        }
    }

    /// `label(in: .print)`.
    pub fn label(self) -> &'static str {
        match self {
            Outcome::Recording => "Printing now",
            Outcome::Finished => "Finished",
            Outcome::Stopped => "Cancelled",
            Outcome::Failed => "Failed",
            Outcome::NotRecorded => "Result not recorded",
        }
    }

    pub fn tone(self) -> Tone {
        match self {
            Outcome::Finished => Tone::Good,
            Outcome::Failed => Tone::Bad,
            Outcome::Recording => Tone::Info,
            Outcome::Stopped | Outcome::NotRecorded => Tone::Warning,
        }
    }
}

impl PrintRun {
    pub fn outcome(&self) -> Outcome {
        Outcome::of(&self.state)
    }
}

// ----------------------------------------------------------------------------- flags in words

pub mod flags {
    use super::*;

    /// `print ended: …`, filed on the way out of every print. The outcome pill already says this,
    /// in better words, so it is never news.
    pub fn is_the_outcome_restated(f: &Flag) -> bool {
        f.text.to_lowercase().starts_with("print ended")
    }

    /// `printing -> paused` parsed into its two states, or `None` for anything not exactly that
    /// shape. TWO SINGLE WORDS either side of ONE arrow, and the single-word part is load-bearing:
    /// a driver is free to put an arrow in an alert of its own ("Nozzle temp: 210 -> 0"), and a
    /// plain `contains(" -> ")` would read that as a state change and announce "the printer didn't
    /// explain" while holding the printer's explanation.
    pub fn transition(f: &Flag) -> Option<(&str, &str)> {
        let parts: Vec<&str> = f.text.split(" -> ").collect();
        if parts.len() == 2 && parts.iter().all(|p| !p.is_empty() && !p.contains(' ')) {
            Some((parts[0], parts[1]))
        } else {
            None
        }
    }

    pub fn is_bare_transition(f: &Flag) -> bool {
        transition(f).is_some()
    }

    const HUB_RESTART_TEXT: &str = "recording resumed after a hub restart";

    pub fn is_hub_restart(f: &Flag) -> bool {
        f.text.eq_ignore_ascii_case(HUB_RESTART_TEXT)
    }

    /// Every flag worth putting in front of someone. Only the outcome restated is dropped; a word we
    /// do not know survives, so a new hub flag becomes visible rather than silently swallowed.
    pub fn news(flags: &[Flag]) -> Vec<&Flag> {
        flags.iter().filter(|f| !is_the_outcome_restated(f)).collect()
    }

    /// "once", "twice", "3 times".
    pub fn times(n: usize) -> String {
        match n {
            0 => "no times".to_string(),
            1 => "once".to_string(),
            2 => "twice".to_string(),
            n => format!("{n} times"),
        }
    }

    /// The printer's sentence with a capital at the front and nothing else touched.
    pub fn sentence_case(s: &str) -> String {
        let t = s.trim();
        let mut cs = t.chars();
        match cs.next() {
            Some(first) if first.is_lowercase() => first.to_uppercase().collect::<String>() + cs.as_str(),
            _ => t.to_string(),
        }
    }

    #[derive(Debug, Clone, PartialEq, Serialize)]
    pub struct Summary {
        pub sentence: String,
        pub tone: Tone,
    }

    /// THE ONE LINE a row shows, or `None` when this print has nothing to report -- and `None` is
    /// the common case, which is the point: a clean print says nothing instead of "1 flag" in red.
    pub fn row_summary(run: &PrintRun) -> Option<Summary> {
        let flags = news(&run.flags);
        let spoken_errors: Vec<&&Flag> =
            flags.iter().filter(|f| f.kind == FlagKind::Error && !is_bare_transition(f)).collect();
        if spoken_errors.len() == 1 {
            return Some(Summary { sentence: sentence_case(&spoken_errors[0].text), tone: Tone::Bad });
        }
        if spoken_errors.len() > 1 {
            return Some(Summary {
                sentence: format!("{} errors the printer reported", spoken_errors.len()),
                tone: Tone::Bad,
            });
        }

        let pause_flags: Vec<&&Flag> = flags.iter().filter(|f| f.kind == FlagKind::Pause).collect();
        // THE HUB'S COUNT, the same one the detail screen shows (`words::pause_count`). It used to be the recording's
        // flags alone, which are cut at every hub restart, so this row could say "twice" above a detail saying "3 times".
        let pauses = words::pause_count(run.pauses, pause_flags.len());
        // A PAUSE THAT CAME WITH ITS OWN SENTENCE SAYS IT, instead of being counted.
        if pauses == 1 {
            if let Some(spoken) = pause_flags.first() {
                if !is_bare_transition(spoken) && !spoken.text.is_empty() {
                    return Some(Summary { sentence: sentence_case(&spoken.text), tone: Tone::Warning });
                }
            }
        }
        // An error state with no explanation anywhere in the record. Unreachable from our own hub,
        // kept for an older or third-party one; the honest line is "the printer didn't explain".
        if flags.iter().any(|f| f.kind == FlagKind::Error && is_bare_transition(f)) {
            return Some(Summary {
                sentence: if pauses > 0 {
                    format!("Paused {}, then stopped with an error the printer didn't explain", times(pauses))
                } else {
                    "Stopped with an error the printer didn't explain".to_string()
                },
                tone: Tone::Bad,
            });
        }
        if pauses > 0 {
            return Some(Summary { sentence: format!("Paused {}", times(pauses)), tone: Tone::Warning });
        }
        // Anything else that came with its own words: an AI note, or a flag from a newer hub.
        if let Some(spoken) =
            flags.iter().find(|f| !is_bare_transition(f) && !is_hub_restart(f) && !f.text.is_empty())
        {
            return Some(Summary {
                sentence: sentence_case(&spoken.text),
                tone: if spoken.kind == FlagKind::Ai { Tone::Info } else { Tone::Neutral },
            });
        }
        if flags.iter().any(|f| is_hub_restart(f)) {
            return Some(Summary { sentence: "The hub restarted while this was printing".to_string(), tone: Tone::Neutral });
        }
        None
    }

    /// ONE RECORDED FLAG, SAID OUT LOUD. `None` for a flag that only restates the outcome.
    ///
    /// The printer's own words are never rewritten. A state change is DESCRIBED and not explained:
    /// `printing -> error` becomes "The printer went into an error state" and claims nothing about why,
    /// because a dead print was blamed on a cooling alarm when the cause was filament runout.
    pub fn sentence(f: &Flag) -> Option<String> {
        if is_the_outcome_restated(f) {
            return None;
        }
        if is_hub_restart(f) {
            return Some("The hub restarted, and carried on recording this print".to_string());
        }
        let Some((from, to)) = transition(f) else {
            return Some(sentence_case(&f.text));
        };
        match to {
            // The end of the print, which the outcome pill states and this must not state twice.
            "complete" | "cancelled" => None,
            "paused" => Some("The print paused".to_string()),
            "error" => Some("The printer went into an error state".to_string()),
            "offline" if matches!(from, "printing" | "paused" | "running") => Some("Lost contact with the printer".to_string()),
            "offline" => Some("The printer went offline".to_string()),
            "idle" => Some(
                if from == "paused" { "The printer went idle while paused" } else { "The printer went idle" }.to_string(),
            ),
            // Only a genuine start says "started". `offline -> printing` is the hub finding the printer again, not
            // a second start: one A1 print listed "The printer started printing" five times.
            "printing" | "running" => Some(
                match from {
                    "paused" => "Resumed",
                    "offline" => "Back in contact; still printing",
                    _ => "Started printing",
                }
                .to_string(),
            ),
            _ => Some(format!("The printer went from {from} to {to}")),
        }
    }


    /// What the timeline does with one flag.
    #[derive(Debug, Clone, PartialEq)]
    pub enum Told {
        /// Not a contact/start flag: the ordinary path says it.
        Default,
        /// Already said by an earlier line (the other half of a lost-contact pair).
        Skip,
        /// The sentence, and the layer to put after it.
        Say(String, Option<i64>),
    }

    /// "a few seconds", "4 min", "1h 5m".
    pub fn gap_words(seconds: i64) -> String {
        let s = seconds.max(0);
        if s < 60 {
            "a few seconds".to_string()
        } else if s < 3600 {
            format!("{} min", s / 60)
        } else {
            format!("{}h {}m", s / 3600, (s % 3600) / 60)
        }
    }

    fn is_rejoin(f: &Flag) -> bool {
        matches!(transition(f), Some(("offline", "printing" | "paused" | "running")))
    }

    /// THE TIMELINE'S CONTACT WORDS (one A1 print read "started printing" five times).
    ///
    /// `printing -> offline` followed by `offline -> printing|paused` is ONE line, "Lost contact for N; the print
    /// carried on (layer L)". A rejoin with nothing before it is "Back in contact; still printing". A trailing
    /// `printing -> offline` is "Lost contact with the printer". Only the FIRST start says "Started printing"; a later
    /// bare start is the hub finding the print again.
    /// `Say` carries the layer to print: for a collapsed pair it is the rejoin's.
    pub fn narrate(flags: &[Flag]) -> Vec<Told> {
        let mut out = vec![Told::Default; flags.len()];
        let mut started = false;
        for i in 0..flags.len() {
            if out[i] == Told::Skip {
                continue;
            }
            let f = &flags[i];
            let Some((from, to)) = transition(f) else { continue };
            if f.kind == FlagKind::Pause || is_the_outcome_restated(f) {
                continue;
            }
            if to == "offline" && matches!(from, "printing" | "paused" | "running") {
                let rejoin = (i + 1..flags.len()).find(|&j| is_rejoin(&flags[j]));
                if let Some(j) = rejoin {
                    let secs = (flags[j].at - f.at).num_seconds();
                    out[i] = Told::Say(format!("Lost contact for {}; the print carried on", gap_words(secs)), flags[j].layer);
                    out[j] = Told::Skip;
                } else {
                    out[i] = Told::Say("Lost contact with the printer".to_string(), f.layer);
                }
            } else if matches!(to, "printing" | "running") && from != "paused" && from != "offline" {
                out[i] = Told::Say(if started { "Back in contact; still printing" } else { "Started printing" }.to_string(), f.layer);
                started = true;
            } else if matches!(to, "printing" | "running") {
                started = true;
            }
        }
        out
    }

    /// "3 pauses, 1 error" -- the same counting the detail screen uses (an error counts once: a
    /// state change `printing -> error` is not a second error).
    pub fn tally(run: &PrintRun) -> Option<String> {
        let pauses = run.flags.iter().filter(|f| f.kind == FlagKind::Pause).count();
        let errors = run.flags.iter().filter(|f| f.kind == FlagKind::Error && !f.text.contains(" -> ")).count();
        let mut parts = Vec::new();
        if pauses > 0 {
            parts.push(if pauses == 1 { "1 pause".to_string() } else { format!("{pauses} pauses") });
        }
        if errors > 0 {
            parts.push(if errors == 1 { "1 error".to_string() } else { format!("{errors} errors") });
        }
        if parts.is_empty() {
            None
        } else {
            Some(parts.join(", "))
        }
    }
}

// ----------------------------------------------------------------------------- the ledger

#[derive(Debug, Clone, Default)]
#[cfg_attr(test, derive(serde::Serialize))]
pub struct Material {
    pub slot: Option<String>,
    #[cfg_attr(test, serde(rename = "type"))]
    pub kind: Option<String>,
    pub brand: Option<String>,
    pub colour: Option<String>,
    pub spool_id: Option<String>,
}

#[derive(Debug, Clone)]
#[cfg_attr(test, derive(serde::Serialize))]
pub struct Command {
    pub at: DateTime<Utc>,
    pub action: String,
    pub pct: Option<f64>,
    pub result: Option<String>,
}

#[derive(Debug, Clone)]
#[cfg_attr(test, derive(serde::Serialize))]
pub struct EtaPrediction {
    pub at: DateTime<Utc>,
    pub predicted_finish: DateTime<Utc>,
}

#[derive(Debug, Clone)]
#[cfg_attr(test, derive(serde::Serialize))]
pub struct Intervention {
    pub at: DateTime<Utc>,
    pub kind: Option<String>,
}

#[derive(Debug, Clone)]
#[cfg_attr(test, derive(serde::Serialize))]
pub struct PauseRecord {
    pub at: DateTime<Utc>,
    pub layer: Option<i64>,
    pub why: Option<String>,
    pub said: Option<String>,
}

/// What the hub's print ledger holds about ONE attempt. Every field is optional on purpose: `None`
/// means "the hub never recorded this", never zero and never "unknown".
#[derive(Debug, Clone)]
#[cfg_attr(test, derive(serde::Serialize))]
pub struct LedgerAttempt {
    pub attempt_id: String,
    pub printer_id: String,
    pub started_at: DateTime<Utc>,
    pub ended_at: Option<DateTime<Utc>>,
    pub outcome: Option<String>,
    pub source: Option<String>,
    /// WHICH DRIVER ran this print -- `moonraker`, `bambu`. It is the only thing that says where the
    /// nozzle size came from. NOTE: the phone's `LedgerAttempt` declares this field and never
    /// decodes it (it is missing from `CodingKeys` and from `init(from:)`), so on the phone the
    /// "(per printer config)" caveat can never appear. Decoded here.
    pub family: Option<String>,
    pub brand: Option<String>,
    pub model: Option<String>,
    pub variant: Option<String>,
    pub firmware_version: Option<String>,
    pub nozzle_diameter: Option<f64>,
    pub nozzle_type: Option<String>,
    pub nozzle_status: Option<String>,
    pub chamber_temp_at_start: Option<f64>,
    pub ambient_if_known: Option<f64>,
    pub usable_objects: Option<i64>,
    pub attempted_objects: Option<i64>,
    pub failure_class: Option<String>,
    pub failure_detail: Option<String>,
    pub failed_at_layer: Option<i64>,
    pub failed_at_height_mm: Option<f64>,
    /// How far into the print it failed, in seconds, as the PRINTER's own print clock read when it reported the
    /// error. `None` for older records and for a printer that keeps no print clock (the Bambu A1). Never derived here.
    pub failed_at_elapsed_s: Option<f64>,
    /// The printer's own word for how the print ended (`complete`, `cancelled`, `error`), when one was reported.
    pub end_state: Option<String>,
    /// How that end became known: `printer` (seen live), `reconciled` (asked afterwards) or `not_observed`.
    pub outcome_source: Option<String>,
    pub recording_id: Option<String>,
    pub orca_version: Option<String>,
    /// `captured`, `not_recorded`, ... : whether the hub holds this print's bed mesh (`GET /v1/ledger/attempts/{id}/bed-mesh`).
    pub bed_mesh_status: Option<String>,
    /// The hub's HINT that it holds the slicer settings this print was sliced with. A hint to ask for them, not the settings.
    pub settings_status: Option<String>,
    pub settings_sha256: Option<String>,
    pub interventions: Option<i64>,
    pub intervention_log: Option<Vec<Intervention>>,
    /// How many times the hub saw the print paused, and for how many seconds in all. `None` = an older hub never
    /// sent them; `Some(0)` = it watched and there were none. It records when and how long, never why or who.
    pub pauses: Option<i64>,
    pub paused_s: Option<f64>,
    /// Each pause, with WHY where the hub recorded a reason. `None` = an older hub never sent it. `why` is `printer`
    /// (its own words in `said`), `hub` (this hub sent the pause) or `None` = NOBODY RECORDED A REASON, never guessed.
    pub pause_log: Option<Vec<PauseRecord>>,
    /// Seconds of the paused time the hub could not see the printer for, and whether that is enough to matter. The hub
    /// decides "enough"; the clients only word it.
    pub paused_unwatched_s: Option<f64>,
    pub paused_has_blind_spot: Option<bool>,
    pub materials: Vec<Material>,
    pub commands: Vec<Command>,
    pub eta_predictions: Vec<EtaPrediction>,
}

#[derive(Deserialize)]
struct RawPause {
    at: String,
    #[serde(default)]
    layer: Option<i64>,
    #[serde(default)]
    why: Option<String>,
    #[serde(default)]
    said: Option<String>,
}

#[derive(Deserialize)]
struct RawMaterial {
    #[serde(default)]
    slot: Option<String>,
    #[serde(default, rename = "type")]
    kind: Option<String>,
    #[serde(default)]
    brand: Option<String>,
    #[serde(default)]
    colour: Option<String>,
    #[serde(default)]
    spool_id: Option<String>,
}

#[derive(Deserialize)]
struct RawCommand {
    at: String,
    #[serde(default)]
    action: String,
    #[serde(default)]
    args: Option<Value>,
    #[serde(default)]
    result: Option<String>,
}

#[derive(Deserialize)]
struct RawEta {
    at: String,
    predicted_finish: String,
}

#[derive(Deserialize)]
struct RawIntervention {
    at: String,
    #[serde(default)]
    kind: Option<String>,
}

#[derive(Deserialize)]
struct RawAttempt {
    attempt_id: String,
    printer_id: String,
    started_at: String,
    #[serde(default)]
    ended_at: Option<String>,
    #[serde(default)]
    outcome: Option<String>,
    #[serde(default)]
    source: Option<String>,
    #[serde(default)]
    family: Option<String>,
    #[serde(default)]
    brand: Option<String>,
    #[serde(default)]
    model: Option<String>,
    #[serde(default)]
    variant: Option<String>,
    #[serde(default)]
    firmware_version: Option<String>,
    #[serde(default)]
    nozzle_diameter: Option<f64>,
    #[serde(default)]
    nozzle_type: Option<String>,
    #[serde(default)]
    nozzle_status: Option<String>,
    #[serde(default)]
    chamber_temp_at_start: Option<f64>,
    #[serde(default)]
    ambient_if_known: Option<f64>,
    #[serde(default)]
    usable_objects: Option<i64>,
    #[serde(default)]
    attempted_objects: Option<i64>,
    #[serde(default)]
    failure_class: Option<String>,
    #[serde(default)]
    failure_detail: Option<String>,
    #[serde(default)]
    failed_at_layer: Option<i64>,
    #[serde(default)]
    failed_at_height_mm: Option<f64>,
    #[serde(default)]
    failed_at_elapsed_s: Option<f64>,
    #[serde(default)]
    end_state: Option<String>,
    #[serde(default)]
    outcome_source: Option<String>,
    #[serde(default)]
    recording_id: Option<String>,
    #[serde(default)]
    blessed_tuple: Option<Value>,
    #[serde(default)]
    bed_mesh_status: Option<String>,
    #[serde(default)]
    settings_status: Option<String>,
    #[serde(default)]
    settings_sha256: Option<String>,
    #[serde(default)]
    interventions: Option<i64>,
    #[serde(default)]
    intervention_log: Option<Vec<RawIntervention>>,
    #[serde(default)]
    pauses: Option<i64>,
    #[serde(default)]
    paused_s: Option<f64>,
    #[serde(default)]
    pause_log: Option<Vec<RawPause>>,
    #[serde(default)]
    paused_unwatched_s: Option<f64>,
    #[serde(default)]
    paused_has_blind_spot: Option<bool>,
    #[serde(default)]
    materials: Vec<RawMaterial>,
    #[serde(default)]
    commands: Vec<RawCommand>,
    #[serde(default)]
    eta_predictions: Vec<RawEta>,
}

/// Decode ledger attempts ONE AT A TIME, keeping every one that can be read.
pub fn decode_attempts(values: &[Value]) -> Vec<LedgerAttempt> {
    values
        .iter()
        .filter_map(|v| serde_json::from_value::<RawAttempt>(v.clone()).ok())
        .filter_map(|a| {
            let started_at = parse_ts(&a.started_at)?;
            Some(LedgerAttempt {
                attempt_id: a.attempt_id,
                printer_id: a.printer_id,
                started_at,
                ended_at: a.ended_at.as_deref().and_then(parse_ts),
                outcome: a.outcome,
                source: a.source,
                family: a.family,
                brand: a.brand,
                model: a.model,
                variant: a.variant,
                firmware_version: a.firmware_version,
                nozzle_diameter: a.nozzle_diameter,
                nozzle_type: a.nozzle_type,
                nozzle_status: a.nozzle_status,
                chamber_temp_at_start: a.chamber_temp_at_start,
                ambient_if_known: a.ambient_if_known,
                usable_objects: a.usable_objects,
                attempted_objects: a.attempted_objects,
                failure_class: a.failure_class,
                failure_detail: a.failure_detail,
                failed_at_layer: a.failed_at_layer,
                failed_at_height_mm: a.failed_at_height_mm,
                failed_at_elapsed_s: a.failed_at_elapsed_s,
                end_state: a.end_state,
                outcome_source: a.outcome_source,
                recording_id: a.recording_id,
                bed_mesh_status: a.bed_mesh_status,
                settings_status: a.settings_status,
                settings_sha256: a.settings_sha256,
                orca_version: a
                    .blessed_tuple
                    .as_ref()
                    .and_then(|t| t.get("orca_version"))
                    .and_then(|v| v.as_str())
                    .map(str::to_string),
                interventions: a.interventions,
                intervention_log: a.intervention_log.map(|l| {
                    l.into_iter()
                        .filter_map(|i| Some(Intervention { at: parse_ts(&i.at)?, kind: i.kind }))
                        .collect()
                }),
                pauses: a.pauses,
                paused_s: a.paused_s,
                pause_log: a.pause_log.map(|l| {
                    l.into_iter()
                        .filter_map(|p| Some(PauseRecord { at: parse_ts(&p.at)?, layer: p.layer, why: p.why, said: p.said }))
                        .collect()
                }),
                paused_unwatched_s: a.paused_unwatched_s,
                paused_has_blind_spot: a.paused_has_blind_spot,
                materials: a
                    .materials
                    .into_iter()
                    .map(|m| Material { slot: m.slot, kind: m.kind, brand: m.brand, colour: m.colour, spool_id: m.spool_id })
                    .collect(),
                commands: a
                    .commands
                    .into_iter()
                    .filter_map(|c| {
                        Some(Command {
                            at: parse_ts(&c.at)?,
                            action: c.action,
                            pct: c.args.as_ref().and_then(|a| a.get("pct")).and_then(|p| p.as_f64()),
                            result: c.result,
                        })
                    })
                    .collect(),
                eta_predictions: a
                    .eta_predictions
                    .into_iter()
                    .filter_map(|e| Some(EtaPrediction { at: parse_ts(&e.at)?, predicted_finish: parse_ts(&e.predicted_finish)? }))
                    .collect(),
            })
        })
        .collect()
}

// -------------------------------------------------------------- joining the two stores

/// An attempt opens in the same recorder tick as its recording, so the two differ by well under
/// this. Kept small so a short orphan attempt cannot reach back into the previous print.
pub const START_SLACK_S: i64 = 10;

/// Every attempt that belongs to this print, oldest first. More than one when the hub restarted
/// mid-print. An attempt that names its recording belongs to the print that recording is part of,
/// and to no other. One that does not (still open, or closed by a restart) is placed by its start
/// time: not before the print began, and strictly before it ended, so the NEXT print's attempt,
/// which starts the moment this one ends, is never claimed.
pub fn attempts_for<'a>(run: &PrintRun, all: &'a [LedgerAttempt], now: DateTime<Utc>) -> Vec<&'a LedgerAttempt> {
    let Some(printer) = run.printer_id.as_deref() else { return Vec::new() };
    let mut ids: Vec<&str> = run.segments.iter().map(|s| s.job_id.as_str()).collect();
    ids.push(run.print_id.as_str());
    let end = run.ended_at.unwrap_or(now);
    let mut out: Vec<&LedgerAttempt> = all
        .iter()
        .filter(|a| {
            if a.printer_id != printer {
                return false;
            }
            if let Some(rec) = a.recording_id.as_deref().filter(|r| !r.is_empty()) {
                return ids.contains(&rec);
            }
            a.started_at >= run.started_at - chrono::Duration::seconds(START_SLACK_S) && a.started_at < end
        })
        .collect();
    out.sort_by_key(|a| a.started_at);
    out
}

/// One attempt that stands for the whole print. Identity (printer, nozzle, filaments, bed) comes
/// from the first attempt that has it, because that is the one that saw the print begin; the
/// ending comes from the last, because that is the one that saw it end; the things that happened
/// are all of them, in time order.
pub fn merged(attempts: &[&LedgerAttempt]) -> Option<LedgerAttempt> {
    let first = *attempts.first()?;
    let last = *attempts.last()?;
    fn first_value<T>(xs: &[&LedgerAttempt], f: impl Fn(&LedgerAttempt) -> Option<T>) -> Option<T> {
        xs.iter().find_map(|a| f(a))
    }
    let mut m = first.clone();
    m.brand = first_value(attempts, |a| a.brand.clone());
    m.model = first_value(attempts, |a| a.model.clone());
    m.variant = first_value(attempts, |a| a.variant.clone());
    m.firmware_version = first_value(attempts, |a| a.firmware_version.clone());
    m.nozzle_diameter = first_value(attempts, |a| a.nozzle_diameter);
    m.nozzle_type = first_value(attempts, |a| a.nozzle_type.clone());
    m.nozzle_status = first_value(attempts, |a| a.nozzle_status.clone());
    m.family = first_value(attempts, |a| a.family.clone());
    m.chamber_temp_at_start = first_value(attempts, |a| a.chamber_temp_at_start);
    m.ambient_if_known = first_value(attempts, |a| a.ambient_if_known);
    m.source = first_value(attempts, |a| a.source.clone());
    m.orca_version = first_value(attempts, |a| a.orca_version.clone());
    m.materials = attempts.iter().find(|a| !a.materials.is_empty()).map(|a| a.materials.clone()).unwrap_or_default();
    m.ended_at = last.ended_at;
    m.outcome = last.outcome.clone();
    m.usable_objects = last.usable_objects;
    m.attempted_objects = last.attempted_objects;
    m.failure_class = last.failure_class.clone();
    m.failure_detail = last.failure_detail.clone();
    m.failed_at_layer = last.failed_at_layer;
    m.failed_at_height_mm = last.failed_at_height_mm;
    m.failed_at_elapsed_s = last.failed_at_elapsed_s;
    m.end_state = last.end_state.clone();
    m.outcome_source = last.outcome_source.clone();
    let mut commands: Vec<Command> = attempts.iter().flat_map(|a| a.commands.clone()).collect();
    commands.sort_by_key(|c| c.at);
    m.commands = commands;
    let mut etas: Vec<EtaPrediction> = attempts.iter().flat_map(|a| a.eta_predictions.clone()).collect();
    etas.sort_by_key(|e| e.at);
    m.eta_predictions = etas;
    if attempts.iter().any(|a| a.intervention_log.is_some()) {
        let mut log: Vec<Intervention> =
            attempts.iter().flat_map(|a| a.intervention_log.clone().unwrap_or_default()).collect();
        log.sort_by_key(|i| i.at);
        m.intervention_log = Some(log);
    }
    let counts: Vec<i64> = attempts.iter().filter_map(|a| a.interventions).collect();
    m.interventions = if counts.is_empty() { None } else { Some(counts.iter().sum()) };
    // Pauses add up across the pieces of one print; `None` only when no piece said anything.
    let pause_counts: Vec<i64> = attempts.iter().filter_map(|a| a.pauses).collect();
    m.pauses = if pause_counts.is_empty() { None } else { Some(pause_counts.iter().sum()) };
    let paused: Vec<f64> = attempts.iter().filter_map(|a| a.paused_s).collect();
    m.paused_s = if paused.is_empty() { None } else { Some(paused.iter().sum()) };
    // The per-pause log and the blind-spot figures add up the same way; `None` when no piece sent them (an older hub).
    if attempts.iter().any(|a| a.pause_log.is_some()) {
        let mut log: Vec<PauseRecord> = attempts.iter().flat_map(|a| a.pause_log.clone().unwrap_or_default()).collect();
        log.sort_by_key(|p| p.at);
        m.pause_log = Some(log);
    }
    let unwatched: Vec<f64> = attempts.iter().filter_map(|a| a.paused_unwatched_s).collect();
    m.paused_unwatched_s = if unwatched.is_empty() { None } else { Some(unwatched.iter().sum()) };
    let blind: Vec<bool> = attempts.iter().filter_map(|a| a.paused_has_blind_spot).collect();
    m.paused_has_blind_spot = if blind.is_empty() { None } else { Some(blind.contains(&true)) };
    Some(m)
}

// ----------------------------------------------------------------------------------- words

pub mod words {
    /// How many pauses to report, from the ONE source both screens use. The hub's count (the ledger) wins when it saw
    /// any; the recording's `printing -> paused` flags are only the fallback for a print the hub has no count for. The
    /// History row and the detail both call it, so they cannot say two different numbers.
    pub fn pause_count(hub: Option<i64>, flags: usize) -> usize {
        match hub {
            Some(n) if n > 0 => n as usize,
            _ => flags,
        }
    }

    /// "3 times, 12 minutes in total". `None` when nothing was paused. The hub's own count wins when it has one,
    /// because the length belongs to ITS count; without it the recording's flags still give a count.
    ///
    /// When the hub could not see the printer for a meaningful part of the paused time, the total is worded as what the
    /// hub could tell and the unseen time is named: a duration is never asserted past what was watched.
    pub fn paused_sentence(
        count: Option<i64>,
        seconds: Option<f64>,
        flag_count: usize,
        unwatched_seconds: Option<f64>,
        blind_spot: bool,
    ) -> Option<String> {
        let ledger = count.filter(|n| *n > 0);
        let n = ledger.or(if flag_count > 0 { Some(flag_count as i64) } else { None })?;
        let times = if n == 1 { "1 time".to_string() } else { format!("{n} times") };
        match (ledger, seconds) {
            (Some(_), Some(s)) if s > 0.0 => match unwatched_seconds {
                Some(u) if blind_spot && u > 0.0 => Some(format!(
                    "{times}, {} in total as far as the hub could tell (it could not see the printer for {} of that)",
                    paused_length(s),
                    paused_length(u)
                )),
                _ => Some(format!("{times}, {} in total", paused_length(s))),
            },
            _ => Some(times),
        }
    }

    /// WHY the print paused, in one line, from the hub's per-pause record. `None` when there is no record to read. A
    /// pause nobody recorded a reason for is SAID to be unexplained, never guessed at: most records are this case.
    pub fn pause_why(log: Option<&[super::PauseRecord]>) -> Option<String> {
        let log = log.filter(|l| !l.is_empty())?;
        let printer = log.iter().filter(|p| p.why.as_deref() == Some("printer") && !p.said.as_deref().unwrap_or("").is_empty()).count();
        let hub = log.iter().filter(|p| p.why.as_deref() == Some("hub")).count();
        let unknown = log.len() - printer - hub;
        if unknown == log.len() {
            return Some(if log.len() == 1 {
                "The printer did not say why".to_string()
            } else {
                format!("The printer did not say why for any of the {}", log.len())
            });
        }
        let mut parts: Vec<String> = Vec::new();
        if printer > 0 {
            parts.push(format!("the printer explained {printer}"));
        }
        if hub > 0 {
            parts.push(format!("{hub} paused from PrinterPilot"));
        }
        if unknown > 0 {
            parts.push(format!("the printer did not say why for {unknown}"));
        }
        let joined = parts.join("; ");
        let mut cs = joined.chars();
        Some(cs.next().map(|f| f.to_uppercase().collect::<String>() + cs.as_str()).unwrap_or_default())
    }

    /// One pause as a line of the timeline. The printer's words are quoted exactly as it sent them.
    pub fn pause_event(p: &super::PauseRecord) -> String {
        let at = p.layer.map(|l| format!(" (layer {l})")).unwrap_or_default();
        match p.why.as_deref() {
            Some("printer") if !p.said.as_deref().unwrap_or("").is_empty() => {
                format!("Paused{at}. The printer said: \u{201C}{}\u{201D}", p.said.as_deref().unwrap_or(""))
            }
            Some("hub") => format!("Paused from PrinterPilot{at}"),
            _ => format!("Paused{at}. The printer did not say why"),
        }
    }

    pub fn paused_length(seconds: f64) -> String {
        if seconds < 60.0 {
            return "under a minute".to_string();
        }
        let m = (seconds / 60.0).round() as i64;
        let plural = |n: i64, w: &str| if n == 1 { format!("1 {w}") } else { format!("{n} {w}s") };
        if m < 60 {
            return plural(m, "minute");
        }
        let (h, r) = (m / 60, m % 60);
        if r == 0 { plural(h, "hour") } else { format!("{} {}", plural(h, "hour"), plural(r, "minute")) }
    }

    pub fn humanised(token: &str) -> String {
        let s = token.replace('_', " ");
        let s = s.trim();
        let mut cs = s.chars();
        match cs.next() {
            Some(f) => f.to_uppercase().collect::<String>() + cs.as_str(),
            None => String::new(),
        }
    }

    /// Only the ledger outcomes that say MORE than the History row already does. Where they
    /// disagree the row (what the printer reported) wins, so this is `None` for the rest.
    pub fn more_specific_outcome(ledger: Option<&str>) -> Option<&'static str> {
        match ledger {
            Some("cancelled_by_user") => Some("Stopped by you"),
            Some("cancelled_by_printer") => Some("Stopped by the printer"),
            Some("partial") => Some("Partly usable"),
            _ => None,
        }
    }

    /// "about 2 hours in", from the printer's own recorded print clock. `None` when none was recorded or it is not
    /// a positive number: absence says nothing, and zero is never shown.
    pub fn how_far_in(seconds: Option<f64>) -> Option<String> {
        let s = seconds.filter(|s| s.is_finite() && *s > 0.0)?;
        if s < 60.0 {
            return Some("under a minute in".to_string());
        }
        let minutes = (s / 60.0).round() as i64;
        if minutes < 60 {
            return Some(format!("about {minutes} minute{} in", if minutes == 1 { "" } else { "s" }));
        }
        let hours = (s / 3600.0).round() as i64;
        Some(format!("about {hours} hour{} in", if hours == 1 { "" } else { "s" }))
    }

    /// The printer's own verdict, learned AFTER the hub missed the end. Only `reconciled` qualifies: a verdict seen
    /// live is already on the recording, and an unknown provenance is not claimed. Never flattened to "success".
    pub fn confirmed_later(end_state: Option<&str>, source: Option<&str>) -> Option<(&'static str, super::Tone)> {
        if source != Some("reconciled") {
            return None;
        }
        match end_state {
            Some("complete") => Some(("Finished (confirmed later)", super::Tone::Good)),
            Some("cancelled") => Some(("Stopped (confirmed later)", super::Tone::Warning)),
            Some("error") => Some(("Failed (confirmed later)", super::Tone::Bad)),
            _ => None,
        }
    }

    pub fn source(s: &str) -> String {
        match s {
            "project" => "A Library project".to_string(),
            "imported_gcode" => "A G-code file you imported".to_string(),
            "printer_sdcard" => "Already on the printer".to_string(),
            _ if s.starts_with("reprint:") => "A reprint of an earlier attempt".to_string(),
            _ => humanised(s),
        }
    }

    /// WHY there is no nozzle value, in the words of the ledger's own `nozzle_status`. Only the four
    /// states that are an answer are spelled out; `captured` has a value to show and
    /// `not_recorded` means nothing was ever asked.
    pub fn nozzle_status(status: Option<&str>) -> Option<&'static str> {
        match status {
            Some("ambiguous") => Some("The printer gave no single nozzle to name"),
            Some("unsupported") => Some("This printer can't say what nozzle is fitted"),
            Some("unreachable") => Some("The hub couldn't reach the printer to ask when this print began"),
            Some("failed") => Some("The hub asked when this print began and the reading failed"),
            _ => None,
        }
    }

    /// SAYS WHERE THE NUMBER CAME FROM, because on Klipper it is not a measurement: Moonraker
    /// reports `extruder.nozzle_diameter` from the printer's CONFIG FILE, so after a nozzle swap
    /// without editing it the row would confidently show the wrong thing. A Bambu reports the
    /// fitted nozzle itself. Only Klipper's value is qualified; any other family, including one we
    /// do not recognise, is left bare rather than carrying a caveat we cannot stand behind.
    pub fn nozzle(diameter: Option<f64>, kind: Option<&str>, family: Option<&str>) -> Option<String> {
        let d = diameter.map(|d| format!("{d} mm"));
        let t = kind.filter(|t| !t.is_empty()).map(|t| t.replace('_', " "));
        let parts: Vec<String> = [d, t].into_iter().flatten().collect();
        if parts.is_empty() {
            return None;
        }
        let value = parts.join(" ");
        Some(if family == Some("moonraker") { format!("{value} (per printer config)") } else { value })
    }

    /// The hub's ACTIONS vocabulary, closed in `executor.py`.
    pub fn command(action: &str, pct: Option<f64>) -> String {
        let changed = |label: &str| match pct {
            Some(n) => format!("{label} changed to {}%", n.round() as i64),
            None => format!("{label} changed"),
        };
        match action {
            "pause" => "Pause sent".to_string(),
            "resume" => "Resume sent".to_string(),
            "stop" => "Stop sent".to_string(),
            "speed" => changed("Speed"),
            "flow" => changed("Flow"),
            "fan" => "Fan changed".to_string(),
            "light" => "Light changed".to_string(),
            "temp" => "Temperature changed".to_string(),
            "start" => "Start sent".to_string(),
            "calibrate" => "Calibration started".to_string(),
            "gcode" => "G-code sent".to_string(),
            "jog" => "Print head moved".to_string(),
            "home" => "Axes homed".to_string(),
            "extrude" => "Filament moved".to_string(),
            "exclude_object" => "An object was skipped".to_string(),
            other => humanised(other),
        }
    }

    /// The executor's decision, in the words a person would use. `None` for "sent": that is the
    /// unremarkable case and the line already says what was sent.
    pub fn command_outcome(result: Option<&str>) -> Option<String> {
        let r = result.filter(|r| !r.is_empty())?;
        let token = r.split(' ').next().unwrap_or(r);
        match token {
            "sent" => None,
            "confirm_required" => Some("waited for your approval".to_string()),
            "blocked_state_mismatch" => Some("not sent, the printer was in a different state".to_string()),
            "blocked_kill_switch" => Some("not sent, the kill switch was on".to_string()),
            "blocked_offline" | "failed_offline" => Some("not sent, the printer was offline".to_string()),
            "failed_driver" | "failed_state_read" => Some("not sent, the printer did not accept it".to_string()),
            other => Some(format!("not sent ({})", humanised(other).to_lowercase())),
        }
    }

    /// WHAT TO SAY WHEN THERE IS NOTHING TO SAY. Each wording is a statement about the RECORD,
    /// never about the print.
    pub fn nothing_recorded(o: super::Outcome) -> Option<&'static str> {
        use super::Outcome::*;
        match o {
            Recording => None,
            Finished => Some("Nothing was flagged while the hub was watching."),
            Failed => Some("This print failed, and the hub recorded no reason for it. There is nothing more to show here."),
            Stopped => Some("This print was stopped, and the hub recorded nothing else about it."),
            NotRecorded => Some("The hub didn't see this print end, so there is no record of how it finished."),
        }
    }

    /// A swatch's colour, as a person would say it. Computed from the value alone: it describes the
    /// swatch, it makes no claim about the filament. `None` for anything that is not `#RRGGBB`.
    pub fn colour(hex: &str) -> Option<String> {
        let h = hex.trim_start_matches('#');
        if h.len() != 6 {
            return None;
        }
        let v = u32::from_str_radix(h, 16).ok()?;
        let (r, g, b) = (((v >> 16) & 255) as f64 / 255.0, ((v >> 8) & 255) as f64 / 255.0, (v & 255) as f64 / 255.0);
        let mx = r.max(g).max(b);
        let mn = r.min(g).min(b);
        let d = mx - mn;
        if mx < 0.15 {
            return Some("black".into());
        }
        if d < 0.1 {
            return Some(if mx > 0.88 { "white" } else if mx > 0.6 { "light grey" } else { "grey" }.into());
        }
        let mut hue = if mx == r {
            ((g - b) / d) % 6.0
        } else if mx == g {
            (b - r) / d + 2.0
        } else {
            (r - g) / d + 4.0
        };
        hue *= 60.0;
        if hue < 0.0 {
            hue += 360.0;
        }
        let light = if mx < 0.45 { "dark " } else { "" };
        let word = if !(15.0..345.0).contains(&hue) {
            return Some(format!("{light}{}", if mn > 0.5 { "pink" } else { "red" }));
        } else if hue < 40.0 {
            return Some(if mx < 0.65 { "brown".to_string() } else { "orange".to_string() });
        } else if hue < 70.0 {
            "yellow"
        } else if hue < 165.0 {
            "green"
        } else if hue < 200.0 {
            "teal"
        } else if hue < 255.0 {
            "blue"
        } else if hue < 290.0 {
            "purple"
        } else {
            "pink"
        };
        Some(format!("{light}{word}"))
    }
}

// ----------------------------------------------------------------- the estimate, and how it did

pub struct EstimateStory {
    pub first_total: f64,
    pub last_total: Option<f64>,
    pub delta: Option<f64>,
}

/// A print within this many seconds of its first estimate is "about what was estimated".
const ON_TIME_S: f64 = 120.0;

impl EstimateStory {
    /// From the ledger's predictions: each is an absolute finish time, so a total is that minus when
    /// the print began. A prediction that does not land after the start is a bad record and is
    /// ignored rather than shown as a negative.
    pub fn make(started: DateTime<Utc>, predictions: &[EtaPrediction], actual: Option<f64>, finished: bool) -> Option<EstimateStory> {
        let mut usable: Vec<&EtaPrediction> = predictions.iter().filter(|p| p.predicted_finish > started).collect();
        usable.sort_by_key(|p| p.at);
        let (first, last) = (usable.first()?, usable.last()?);
        let first_total = (first.predicted_finish - started).num_milliseconds() as f64 / 1000.0;
        let last_total = (last.predicted_finish - started).num_milliseconds() as f64 / 1000.0;
        Some(EstimateStory {
            first_total,
            last_total: if (last_total - first_total).abs() >= 60.0 { Some(last_total) } else { None },
            delta: if finished { actual.map(|a| a - first_total) } else { None },
        })
    }

    pub fn verdict(&self) -> Option<String> {
        let d = self.delta?;
        if d.abs() <= ON_TIME_S {
            return Some("About what was estimated".to_string());
        }
        Some(if d > 0.0 {
            format!("{} longer than first estimated", duration(d))
        } else {
            format!("{} shorter than first estimated", duration(-d))
        })
    }
}

// ------------------------------------------------------------------------------ the detail

/// One line on the detail screen.
#[derive(Debug, Clone, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum Row {
    Fact {
        label: String,
        value: String,
    },
    #[serde(rename_all = "camelCase")]
    Filament {
        slot: Option<String>,
        material: Option<String>,
        brand: Option<String>,
        /// A colour on screen. The hex string itself is never printed.
        colour_hex: Option<String>,
        colour_word: Option<String>,
        spool: Option<String>,
    },
    #[serde(rename_all = "camelCase")]
    Event {
        at_text: String,
        text: String,
        tone: Tone,
        #[serde(skip)]
        at: DateTime<Utc>,
    },
    /// A muted sentence that is itself a recorded fact.
    Note { text: String },
}

#[derive(Debug, Clone, Serialize)]
pub struct Section {
    pub id: String,
    pub title: String,
    pub rows: Vec<Row>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct JobDetail {
    pub title: String,
    /// The slicer settings the file was named after, shown quietly under the title.
    pub detail: Option<String>,
    pub headline: String,
    pub headline_tone: Tone,
    pub sections: Vec<Section>,
    /// Whether the ledger had a record of this print at all. Older prints have none, and the screen still works.
    pub has_ledger_record: bool,
}


// ------------------------------------------------------------------------ what a print is CALLED

/// THE NAME OF A PRINT, everywhere it is shown. A Bambu printer reports a MakerWorld job by the name of the slicer PROFILE, so the
/// title was the settings and the model had no name. The title is the model's name; the settings, when the file was named after
/// them, go underneath.
///
/// This is the phone's `PrintName` (`JobsLogic.swift`) and the hub's `print_name.py`, rule for rule. The hub decides
/// when it can (it can read the 3MF's own title); this is the same rule for a hub too old to send `display_name`. It
/// never invents a name: a settings-only file is called "Unnamed model".
pub mod print_name {
    pub const UNNAMED: &str = "Unnamed model";

    /// The file's basename without its extension.
    pub fn stem(file: &str) -> String {
        let base = file.rsplit('/').next().unwrap_or(file);
        let lower = base.to_lowercase();
        let mut s = base.to_string();
        for ext in [".gcode.3mf", ".gcode", ".gco", ".gc", ".3mf", ".stl"] {
            if lower.ends_with(ext) {
                s.truncate(base.len() - ext.len());
                break;
            }
        }
        s.trim().to_string()
    }

    /// A real file name CLEANED for display: underscores become spaces, runs of spaces collapse. Same as the phone's
    /// `PrintName.clean` and the hub's `print_name.clean`.
    pub fn clean(stem: &str) -> String {
        stem.replace('_', " ").split_whitespace().collect::<Vec<_>>().join(" ")
    }

    fn word(c: Option<&char>) -> bool {
        c.map_or(false, |c| c.is_alphanumeric() || *c == '_')
    }

    /// `\d+` at `i`: the index after the digits, or `None`.
    fn digits(c: &[char], i: usize) -> Option<usize> {
        let mut j = i;
        while j < c.len() && c[j].is_ascii_digit() {
            j += 1;
        }
        (j > i).then_some(j)
    }

    /// `\d+(\.\d+)?`
    fn number(c: &[char], i: usize) -> Option<usize> {
        let j = digits(c, i)?;
        if c.get(j) == Some(&'.') {
            if let Some(k) = digits(c, j + 1) {
                return Some(k);
            }
        }
        Some(j)
    }

    fn spaces(c: &[char], mut i: usize, at_least_one: bool) -> Option<usize> {
        let start = i;
        while i < c.len() && c[i].is_whitespace() {
            i += 1;
        }
        (i > start || !at_least_one).then_some(i)
    }

    fn literal(c: &[char], i: usize, lit: &str) -> Option<usize> {
        let l: Vec<char> = lit.chars().collect();
        (c.len() >= i + l.len() && c[i..i + l.len()] == l[..]).then_some(i + l.len())
    }

    /// `\d+(\.\d+)?\s*mm\s+layer\b` anchored at `i`.
    fn layer_at(c: &[char], i: usize) -> bool {
        (|| {
            let j = number(c, i)?;
            let j = spaces(c, j, false)?;
            let j = literal(c, j, "mm")?;
            let j = spaces(c, j, true)?;
            let j = literal(c, j, "layer")?;
            (!word(c.get(j))).then_some(())
        })()
        .is_some()
    }

    /// `\b\d+\s+walls?\b` at `i`: the index after it.
    fn walls_at(c: &[char], i: usize) -> Option<usize> {
        if i > 0 && word(c.get(i - 1)) {
            return None;
        }
        let j = digits(c, i)?;
        let j = spaces(c, j, true)?;
        let mut j = literal(c, j, "wall")?;
        if c.get(j) == Some(&'s') {
            j += 1;
        }
        (!word(c.get(j))).then_some(j)
    }

    /// `\b\d+(\.\d+)?%\s*infill\b` at `i`.
    fn infill_at(c: &[char], i: usize) -> bool {
        if i > 0 && word(c.get(i - 1)) {
            return false;
        }
        (|| {
            let j = number(c, i)?;
            let j = literal(c, j, "%")?;
            let j = spaces(c, j, false)?;
            let j = literal(c, j, "infill")?;
            (!word(c.get(j))).then_some(())
        })()
        .is_some()
    }

    /// True for a name that is only slicer settings: "0.2mm layer, 2 walls, 15% infill", "1_0.15mm layer, ...".
    /// Same two patterns as the phone and the hub: `^(\d+_)?\d+(\.\d+)?\s*mm\s+layer\b` or
    /// `\b\d+\s+walls?\b.*\b\d+(\.\d+)?%\s*infill\b`, on the lower-cased stem.
    pub fn looks_like_settings(stem: &str) -> bool {
        let c: Vec<char> = stem.to_lowercase().chars().collect();
        if layer_at(&c, 0) {
            return true;
        }
        if let Some(j) = digits(&c, 0) {
            if c.get(j) == Some(&'_') && layer_at(&c, j + 1) {
                return true;
            }
        }
        (0..c.len()).any(|i| match walls_at(&c, i) {
            Some(end) => (end..c.len()).any(|k| infill_at(&c, k)),
            None => false,
        })
    }

    /// (title, detail). `title` is never empty and never the settings.
    pub fn of(file: &str, display_name: Option<&str>, display_detail: Option<&str>) -> (String, Option<String>) {
        if let Some(n) = display_name.map(str::trim).filter(|n| !n.is_empty()) {
            let d = display_detail.map(str::trim).filter(|d| !d.is_empty()).map(str::to_string);
            return (n.to_string(), d);
        }
        let s = stem(file);
        if looks_like_settings(&s) {
            let digits_end = s.char_indices().find(|(_, ch)| !ch.is_ascii_digit()).map_or(s.len(), |(i, _)| i);
            let detail = if digits_end > 0 && s[digits_end..].starts_with('_') { s[digits_end + 1..].to_string() } else { s };
            return (UNNAMED.to_string(), Some(detail));
        }
        let cleaned = clean(&s);
        if cleaned.is_empty() {
            (UNNAMED.to_string(), None)
        } else {
            (cleaned, None)
        }
    }
}

pub fn title_of(file: &str) -> String {
    for ext in [".gcode.3mf", ".gcode", ".3mf"] {
        if file.to_lowercase().ends_with(ext) {
            return file[..file.len() - ext.len()].to_string();
        }
    }
    file.to_string()
}

fn non_empty(s: &Option<String>) -> Option<String> {
    s.as_ref().filter(|s| !s.is_empty()).cloned()
}

fn fact(label: &str, value: impl Into<String>) -> Row {
    Row::Fact { label: label.to_string(), value: value.into() }
}

pub fn build_detail<Tz: TimeZone>(
    run: &PrintRun,
    attempts: &[&LedgerAttempt],
    printer_name: Option<&str>,
    now: DateTime<Utc>,
    tz: &Tz,
) -> JobDetail
where
    Tz::Offset: std::fmt::Display,
{
    let a = merged(attempts);
    let mut sections: Vec<Section> = Vec::new();
    let mut add = |id: &str, title: &str, rows: Vec<Row>| {
        if !rows.is_empty() {
            sections.push(Section { id: id.to_string(), title: title.to_string(), rows });
        }
    };

    // What it was
    let mut what: Vec<Row> = Vec::new();
    if !run.file.is_empty() {
        what.push(fact("File", run.file.clone()));
    }
    if let Some(s) = a.as_ref().and_then(|a| a.source.as_ref()).filter(|s| !s.is_empty()) {
        what.push(fact("Came from", words::source(s)));
    }
    if let Some(v) = a.as_ref().and_then(|a| a.orca_version.as_ref()).filter(|s| !s.is_empty()) {
        what.push(fact("Sliced with", format!("Orca {v}")));
    }
    add("what", "What it was", what);

    // Which printer
    let mut machine: Vec<Row> = Vec::new();
    if let Some(n) = printer_name.filter(|n| !n.is_empty()) {
        machine.push(fact("Printer", n));
    }
    if let Some(a) = &a {
        let mut seen: Vec<String> = Vec::new();
        let joined: Vec<String> = [&a.brand, &a.model, &a.variant]
            .into_iter()
            .flatten()
            .filter(|s| !s.is_empty())
            .filter(|s| {
                let k = s.to_lowercase();
                if seen.contains(&k) {
                    false
                } else {
                    seen.push(k);
                    true
                }
            })
            .cloned()
            .collect();
        let joined = joined.join(" ");
        if !joined.is_empty() && joined.to_lowercase() != printer_name.unwrap_or("").to_lowercase() {
            machine.push(fact("Machine", joined));
        }
        if let Some(n) = words::nozzle(a.nozzle_diameter, a.nozzle_type.as_deref(), a.family.as_deref()) {
            machine.push(fact("Nozzle", n));
        } else if let Some(why) = words::nozzle_status(a.nozzle_status.as_deref()) {
            // The hub recorded WHY it has no nozzle for this print. A printer with four different
            // nozzles shows no row at all otherwise, which reads as "nobody asked".
            machine.push(fact("Nozzle", why));
        }
        if let Some(f) = non_empty(&a.firmware_version) {
            machine.push(fact("Firmware", f));
        }
        if let Some(c) = a.chamber_temp_at_start {
            machine.push(fact("Chamber at the start", temp(c)));
        }
        if let Some(t) = a.ambient_if_known {
            machine.push(fact("Room at the start", temp(t)));
        }
    }
    add("printer", "Which printer", machine);

    // How it went
    let kind = run.outcome();
    // LIMITATION: this is the detail screen only. The Jobs LIST pill reads just the recording's state, so a print
    // shown here as "confirmed later" still reads "Result not recorded" in the list.
    // WHEN THE RECORDING DID NOT SEE THE END BUT THE PRINTER LATER SAID HOW IT ENDED, SAY THAT. The headline comes
    // from the recording; for a print whose end the hub missed it reads "Result not recorded" even though the
    // ledger holds the printer's own verdict. Worded as learned late, never as seen live, never from `outcome`.
    let late = if kind == Outcome::NotRecorded {
        words::confirmed_later(
            a.as_ref().and_then(|a| a.end_state.as_deref()),
            a.as_ref().and_then(|a| a.outcome_source.as_deref()),
        )
    } else {
        None
    };
    let headline = words::more_specific_outcome(a.as_ref().and_then(|a| a.outcome.as_deref()))
        .or(late.map(|l| l.0))
        .unwrap_or_else(|| kind.label())
        .to_string();
    let partial = a.as_ref().and_then(|a| a.outcome.as_deref()) == Some("partial");
    let tone = match kind {
        Outcome::NotRecorded if late.is_some() => late.map(|l| l.1).unwrap_or(Tone::Warning),
        Outcome::Finished => {
            if partial {
                Tone::Warning
            } else {
                Tone::Good
            }
        }
        Outcome::Failed => Tone::Bad,
        Outcome::Recording => Tone::Info,
        _ => Tone::Warning,
    };
    let mut went: Vec<Row> = Vec::new();
    if let Some(usable) = a.as_ref().and_then(|a| a.usable_objects) {
        match a.as_ref().and_then(|a| a.attempted_objects) {
            Some(tried) => went.push(fact("Parts", format!("{usable} of {tried} usable"))),
            None => went.push(fact("Parts", format!("{usable} usable"))),
        }
    }
    let (layer, height) = (a.as_ref().and_then(|a| a.failed_at_layer), a.as_ref().and_then(|a| a.failed_at_height_mm));
    let how_far = words::how_far_in(a.as_ref().and_then(|a| a.failed_at_elapsed_s));
    if layer.is_some() || height.is_some() || how_far.is_some() {
        let mut w: Vec<String> = Vec::new();
        if let Some(l) = layer {
            w.push(format!("layer {l}"));
        }
        if let Some(h) = height {
            w.push(format!("{h:.1} mm high"));
        }
        if let Some(t) = how_far {
            w.push(t);
        }
        went.push(fact("Stopped at", w.join(", ")));
    }
    if let Some(c) = a.as_ref().and_then(|a| non_empty(&a.failure_class)) {
        went.push(fact("Kind of failure", words::humanised(&c)));
    }
    if let Some(d) = a.as_ref().and_then(|a| non_empty(&a.failure_detail)) {
        went.push(fact("What the hub noted", d));
    }
    went.push(fact("Started", day_time(run.started_at, tz)));
    if let Some(end) = run.ended_at {
        went.push(fact("Ended", day_time(end, tz)));
    }
    let took = run.ended_at.map(|_| run.duration_s);
    if let Some(t) = took {
        went.push(fact(if kind == Outcome::Finished { "Took" } else { "Ran for" }, duration(t)));
    } else if kind == Outcome::Recording {
        went.push(fact("Running for", duration((now - run.started_at).num_milliseconds() as f64 / 1000.0)));
    }
    if let Some(a) = &a {
        if let Some(story) = EstimateStory::make(run.started_at, &a.eta_predictions, took, kind == Outcome::Finished) {
            went.push(fact("First estimate", duration(story.first_total)));
            if let Some(last) = story.last_total {
                went.push(fact("Last estimate", duration(last)));
            }
            if let Some(v) = story.verdict() {
                went.push(fact("Against the estimate", v));
            }
        }
    }
    add("went", "How it went", went);

    // Made of
    let filaments: Vec<Row> = a
        .as_ref()
        .map(|a| a.materials.as_slice())
        .unwrap_or(&[])
        .iter()
        .filter_map(|m| {
            let blank = [&m.kind, &m.brand, &m.colour, &m.spool_id].iter().all(|x| x.as_deref().unwrap_or("").is_empty());
            if blank {
                return None;
            }
            let colour_hex = non_empty(&m.colour);
            Some(Row::Filament {
                slot: m.slot.clone(),
                material: non_empty(&m.kind),
                brand: non_empty(&m.brand),
                colour_word: colour_hex.as_deref().and_then(words::colour),
                colour_hex,
                spool: non_empty(&m.spool_id),
            })
        })
        .collect();
    add("filaments", "What it was made of", filaments);

    // What happened during it
    add("issues", "What happened during it", issues(run, a.as_ref(), tz));

    JobDetail {
        title: print_name::of(&run.file, run.display_name.as_deref(), run.display_detail.as_deref()).0,
        detail: print_name::of(&run.file, run.display_name.as_deref(), run.display_detail.as_deref()).1,
        headline,
        headline_tone: tone,
        sections,
        has_ledger_record: a.is_some(),
    }
}

/// The story of the print in the hub's own words: what the recorder flagged (a pause, an alert the
/// printer raised), what was sent to the printer, and who had to step in. Nothing here is a
/// diagnosis; where the hub gave a sentence it is shown as it was, and where it gave only a state
/// change the change is worded, not explained.
pub fn issues<Tz: TimeZone>(run: &PrintRun, a: Option<&LedgerAttempt>, tz: &Tz) -> Vec<Row>
where
    Tz::Offset: std::fmt::Display,
{
    let mut summary: Vec<Row> = Vec::new();
    let mut events: Vec<Row> = Vec::new();
    let event = |at: DateTime<Utc>, text: String, tone: Tone| Row::Event { at_text: day_time(at, tz), text, tone, at };

    let flag_pauses = run.flags.iter().filter(|f| f.kind == FlagKind::Pause).count();
    // The hub's count comes from the attempt when the ledger answered, else from the history list's own copy of it
    // (`run.pauses`), so a failed ledger fetch does not make this screen say a different number from its row.
    if let Some(said) = words::paused_sentence(
        a.and_then(|x| x.pauses).or(run.pauses),
        a.and_then(|x| x.paused_s).or(run.paused_s),
        flag_pauses,
        a.and_then(|x| x.paused_unwatched_s).or(run.paused_unwatched_s),
        a.and_then(|x| x.paused_has_blind_spot).or(run.paused_has_blind_spot).unwrap_or(false),
    ) {
        summary.push(fact("Paused", said));
    }
    let pause_log: &[PauseRecord] = a.and_then(|x| x.pause_log.as_deref()).unwrap_or(&[]);
    if let Some(why) = words::pause_why(a.and_then(|x| x.pause_log.as_deref())) {
        summary.push(fact("Why it paused", why));
    }
    for p in pause_log {
        events.push(event(p.at, words::pause_event(p), Tone::Warning));
    }
    // Only alerts are counted, so one failure is not reported twice (a state change `printing ->
    // error` is not a second error).
    let errors = run.flags.iter().filter(|f| f.kind == FlagKind::Error && !f.text.contains(" -> ")).count();
    if errors > 0 {
        summary.push(fact("Errors raised", if errors == 1 { "1".to_string() } else { errors.to_string() }));
    }

    if let Some(a) = a {
        if let Some(log) = &a.intervention_log {
            let approvals = log.iter().filter(|i| i.kind.as_deref() == Some("approval")).count();
            if approvals > 0 {
                summary.push(fact(
                    "Needed your approval",
                    if approvals == 1 { "1 time".to_string() } else { format!("{approvals} times") },
                ));
            }
            for i in log {
                if let Some(k) = i.kind.as_deref().filter(|k| *k != "approval") {
                    events.push(event(i.at, format!("You stepped in ({})", words::humanised(k).to_lowercase()), Tone::Neutral));
                }
            }
        } else if let Some(n) = a.interventions.filter(|n| *n > 0) {
            summary.push(fact("Needed you", if n == 1 { "1 time".to_string() } else { format!("{n} times") }));
        }
        for c in &a.commands {
            let mut text = words::command(&c.action, c.pct);
            let mut tone = Tone::Neutral;
            if let Some(why) = words::command_outcome(c.result.as_deref()) {
                text += ", ";
                text += &why;
                tone = Tone::Warning;
            }
            events.push(event(c.at, text, tone));
        }
    }

    // ONE VOCABULARY, in `flags`, shared with the row that advertised the flag.
    let mut ordered: Vec<Flag> = run.flags.clone();
    ordered.sort_by_key(|f| f.at);
    let told = flags::narrate(&ordered);
    for (f, told) in ordered.iter().zip(told) {
        let at = f.layer.map(|l| format!(" (layer {l})")).unwrap_or_default();
        match told {
            flags::Told::Skip => continue,
            flags::Told::Say(text, layer) => {
                let at = layer.map(|l| format!(" (layer {l})")).unwrap_or_default();
                events.push(event(f.at, text + &at, Tone::Neutral));
                continue;
            }
            flags::Told::Default => {}
        }
        if f.kind == FlagKind::Pause {
            // The hub's own per-pause record replaces the recording's flags when it has one: the same pauses, with the
            // reason where one is known, and drawing both would list each pause twice.
            if !pause_log.is_empty() {
                continue;
            }
            // ITS OWN WORDS WHEN IT HAS THEM, so the row never says more than the screen behind it.
            let said = if flags::is_bare_transition(f) || f.text.is_empty() {
                "Paused".to_string()
            } else {
                flags::sentence_case(&f.text)
            };
            events.push(event(f.at, said + &at, Tone::Warning));
        } else if let Some(text) = flags::sentence(f) {
            let tone = match f.kind {
                FlagKind::Error => Tone::Bad,
                FlagKind::Ai => Tone::Info,
                _ => Tone::Neutral,
            };
            events.push(event(f.at, text + &at, tone));
        }
    }

    events.sort_by_key(|r| match r {
        Row::Event { at, .. } => *at,
        _ => DateTime::<Utc>::MIN_UTC,
    });
    let mut rows = summary;
    rows.extend(events);
    // SAY SOMETHING once the print has ENDED and there is a record to say it from. The gate is a
    // record from EITHER store (one flag the recorder filed, or one ledger attempt): with neither,
    // nothing is said, because "nothing was flagged" cannot be made from a record we do not have.
    let have_some_record = !run.flags.is_empty() || a.is_some();
    if rows.is_empty() && run.ended_at.is_some() && have_some_record {
        if let Some(note) = words::nothing_recorded(run.outcome()) {
            return vec![Row::Note { text: note.to_string() }];
        }
    }
    rows
}

// ------------------------------------------------------------------------------ the list

/// `LibraryMatch.key`: the file's name with its extension and every non-alphanumeric removed.
pub fn match_key(file_name: &str) -> String {
    let mut s = file_name.to_lowercase();
    for ext in [".gcode.3mf", ".gcode", ".gco", ".gc", ".3mf", ".stl"] {
        if s.ends_with(ext) {
            s.truncate(s.len() - ext.len());
            break;
        }
    }
    s.chars().filter(|c| c.is_alphanumeric()).collect()
}

fn kind_of_file(file: &str) -> Option<String> {
    let s = file.to_lowercase();
    if s.ends_with(".3mf") {
        return Some(if s.ends_with(".gcode.3mf") { "gcode" } else { "3mf" }.to_string());
    }
    if s.ends_with(".stl") {
        return Some("stl".to_string());
    }
    if [".gcode", ".gco", ".gc"].iter().any(|e| s.ends_with(e)) {
        return Some("gcode".to_string());
    }
    None
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Thumb {
    /// The file to ask `GET /v1/files/thumbnail` about. `None` draws the kind icon alone.
    pub path: Option<String>,
    pub kind: Option<String>,
    pub may_have_picture: bool,
}

/// THE PICTURE FOR A PRINT, and never a guess. In order: the file that actually printed, if the
/// hub's PrinterPilot folder still holds it (exact name); then the one folder file this print came
/// from by the name rule, and only when there is exactly one. Two files of the same name and
/// nothing is shown: guessing which of two models a print came from is how the wrong picture ends
/// up labelled as the right one.
///
/// NOT PORTED: the phone's last step, a Library model of that name. The desktop has no Library.
pub fn thumbnail_for(run: &PrintRun, folder: &[PilotFile]) -> Thumb {
    let fallback = kind_of_file(&run.file);
    if let Some(exact) = folder.iter().find(|f| f.name == run.file) {
        return Thumb { path: Some(exact.path.clone()), kind: exact.kind.clone().or(fallback), may_have_picture: exact.has_thumbnail };
    }
    let k = match_key(&run.file);
    if !k.is_empty() {
        let hits: Vec<&PilotFile> = folder.iter().filter(|f| match_key(&f.name) == k).collect();
        if hits.len() == 1 {
            return Thumb { path: Some(hits[0].path.clone()), kind: hits[0].kind.clone().or(fallback), may_have_picture: hits[0].has_thumbnail };
        }
        if hits.len() > 1 {
            return Thumb { path: None, kind: fallback, may_have_picture: false };
        }
    }
    Thumb { path: None, kind: fallback, may_have_picture: false }
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct HistoryRow {
    /// `printer|print`: a print id is only unique within one printer's list.
    pub key: String,
    pub printer_id: String,
    pub print_id: String,
    pub title: String,
    /// Slicer settings, when the file was named after them: a muted line under the title.
    pub detail: Option<String>,
    pub printer_name: Option<String>,
    pub when: String,
    pub duration: String,
    pub outcome: String,
    pub outcome_tone: Tone,
    pub summary: Option<flags::Summary>,
    pub thumb: Thumb,
}

/// What the live printer is doing, as far as the Jobs list needs to know.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Live {
    /// Printing: a recording that is still going on this printer is genuinely running.
    Running,
    /// Paused: still the printer's live print, said as paused (real-maker check: a paused print read "Printing
    /// now").
    Paused,
    /// The hub has lost the printer.
    OutOfContact,
    /// Reachable and not printing (idle, done, error ...).
    NotPrinting,
}

/// The short true sentence for an `in_progress` print that is NOT the one its printer is running now.
pub fn unclosed_sentence(live: Live) -> &'static str {
    match live {
        Live::OutOfContact => "The hub is out of contact with this printer, so it could not tell how this print ended",
        _ => "The hub has not closed this print yet; the printer is not printing it now",
    }
}

/// Newest first, every print exactly once, in ONE place. A print that is still going stays in the list as
/// "Printing now"; it is never also given a finished outcome.
pub fn history_rows(
    runs: Vec<PrintRun>,
    printer_name: impl Fn(&str) -> Option<String>,
    folder: &[PilotFile],
    now: DateTime<Utc>,
) -> Vec<HistoryRow> {
    history_rows_live(runs, printer_name, folder, now, |_| None)
}

/// As `history_rows`, with what each printer is doing now. Only the NEWEST `in_progress` print of a printer that is
/// printing or paused is "live"; any other `in_progress` print (an older one the hub never closed, or one on a
/// printer that is idle or lost) stays under "Printing now" -- never among the finished -- with a sentence saying why
/// it is not moving. With no live answer for a printer nothing is claimed.
pub fn history_rows_live(
    mut runs: Vec<PrintRun>,
    printer_name: impl Fn(&str) -> Option<String>,
    folder: &[PilotFile],
    now: DateTime<Utc>,
    live_of: impl Fn(&str) -> Option<Live>,
) -> Vec<HistoryRow> {
    runs.sort_by(|a, b| b.started_at.cmp(&a.started_at));
    let mut seen_running: std::collections::HashSet<String> = std::collections::HashSet::new();
    // The newest `in_progress` print of each PAUSED printer is its live print, and reads "Paused now".
    let mut paused_live: std::collections::HashSet<(String, String)> = std::collections::HashSet::new();
    {
        let mut firsts: std::collections::HashSet<String> = std::collections::HashSet::new();
        for r in runs.iter().filter(|r| r.outcome() == Outcome::Recording) {
            let pid = r.printer_id.clone().unwrap_or_default();
            if firsts.insert(pid.clone()) && live_of(&pid) == Some(Live::Paused) {
                paused_live.insert((pid, r.print_id.clone()));
            }
        }
    }
    let live_paused = |pid: &str, id: &str| paused_live.contains(&(pid.to_string(), id.to_string()));
    runs.iter()
        .map(|r| {
            let pid = r.printer_id.clone().unwrap_or_default();
            let o = r.outcome();
            let (title, detail) = print_name::of(&r.file, r.display_name.as_deref(), r.display_detail.as_deref());
            let mut summary = if o == Outcome::Recording { None } else { flags::row_summary(r) };
            if o == Outcome::Recording {
                // Newest first, so the first `in_progress` seen for a printer is the candidate for "live".
                let first = seen_running.insert(pid.clone());
                if let Some(l) = live_of(&pid) {
                    if !(first && matches!(l, Live::Running | Live::Paused)) {
                        summary = Some(flags::Summary { sentence: unclosed_sentence(l).to_string(), tone: Tone::Warning });
                    }
                }
            }
            let paused_now = o == Outcome::Recording && live_paused(&pid, &r.print_id);
            HistoryRow {
                key: format!("{pid}|{}", r.print_id),
                title,
                detail,
                printer_name: printer_name(&pid),
                printer_id: pid,
                print_id: r.print_id.clone(),
                when: relative(r.started_at, now),
                duration: duration(if r.ended_at.is_some() { r.duration_s } else { (now - r.started_at).num_seconds() as f64 }),
                outcome: if paused_now { "Paused now".to_string() } else { o.label().to_string() },
                outcome_tone: o.tone(),
                summary,
                thumb: thumbnail_for(r, folder),
            }
        })
        .collect()
}

// ---------------------------------------------------------------------------- the pictures

/// The most stops on the rewind slider. A scrubber shows a few hundred at most; more is bytes for nothing.
pub const PICTURE_CAP: usize = 400;

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Picture {
    pub job_id: String,
    /// The hub's own time string, handed back unchanged to fetch the frame.
    pub at: String,
    pub layer: Option<i64>,
    pub time_text: String,
    #[serde(skip)]
    pub when: DateTime<Utc>,
}

/// At most `limit` entries, oldest first, evenly spaced by position, the first and the last always
/// kept (the last IS the finished plate). Fewer than `limit` come back unchanged.
pub fn thin(mut entries: Vec<Picture>, limit: usize) -> Vec<Picture> {
    entries.sort_by_key(|e| e.when);
    let n = entries.len();
    if limit < 2 || n <= limit {
        return entries;
    }
    (0..limit)
        .map(|i| entries[((i as f64) * ((n - 1) as f64) / ((limit - 1) as f64)).round() as usize].clone())
        .collect()
}

/// Read one recording's index. Entries with no readable time are skipped: they cannot be placed.
pub fn decode_pictures<Tz: TimeZone>(job_id: &str, values: &[Value], tz: &Tz) -> Vec<Picture>
where
    Tz::Offset: std::fmt::Display,
{
    values
        .iter()
        .filter_map(|v| {
            let at = v.get("at")?.as_str()?.to_string();
            let when = parse_ts(&at)?;
            Some(Picture {
                job_id: job_id.to_string(),
                time_text: clock(when, tz),
                layer: v.get("layer").and_then(|l| l.as_i64()),
                at,
                when,
            })
        })
        .collect()
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Problem {
    pub text: String,
    /// Only when asking again could change the answer (a failed request), never for "the hub holds none".
    pub can_retry: bool,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PicturesView {
    pub entries: Vec<Picture>,
    /// Slider positions where the recorder flagged something other than a plain state change.
    pub marks: Vec<usize>,
    /// Set when some of the print's pictures could not be loaded.
    pub note: Option<String>,
    pub problem: Option<Problem>,
}

/// What the picture card shows, decided from what came back. NEVER A SILENT NOTHING.
///
/// `results`: one per segment that was asked for, in order.
pub fn combine_pictures(run: &PrintRun, results: Vec<Result<Vec<Picture>, String>>) -> PicturesView {
    let mut entries: Vec<Picture> = Vec::new();
    let mut first_failure: Option<String> = None;
    let mut failed = 0;
    for r in results {
        match r {
            Ok(e) => entries.extend(e),
            Err(e) => {
                failed += 1;
                first_failure.get_or_insert(e);
            }
        }
    }
    if !entries.is_empty() {
        let note = first_failure.filter(|_| failed > 0).map(|why| {
            format!("Some of this print's pictures couldn't be loaded ({why}), so the rewind skips that part.")
        });
        let entries = thin(entries, PICTURE_CAP);
        let marks = flag_marks(run, &entries);
        return PicturesView { entries, marks, note, problem: None };
    }
    if let Some(why) = first_failure {
        return PicturesView {
            entries: Vec::new(),
            marks: Vec::new(),
            note: None,
            problem: Some(Problem { text: format!("This print's pictures couldn't be loaded. {why}"), can_retry: true }),
        };
    }
    // Asked and answered empty, or never asked because the hub counts no frames: two different truths.
    let text = if run.frames == 0 {
        "The hub kept no pictures of this print."
    } else {
        "The hub no longer has the pictures of this print. It clears the oldest to make room for new ones."
    };
    PicturesView { entries: Vec::new(), marks: Vec::new(), note: None, problem: Some(Problem { text: text.to_string(), can_retry: false }) }
}

/// The picture nearest in time to each flag that is not a plain state change.
fn flag_marks(run: &PrintRun, entries: &[Picture]) -> Vec<usize> {
    let mut marks: Vec<usize> = run.flags
        .iter()
        .filter(|f| f.kind != FlagKind::State)
        .filter_map(|f| {
            entries
                .iter()
                .enumerate()
                .min_by_key(|(_, e)| (e.when - f.at).num_milliseconds().abs())
                .map(|(i, _)| i)
        })
        .collect();
    // One tick per place, not one per flag: a pause and the error that follows it a minute later
    // are the same spot on a slider a few hundred stops wide.
    marks.sort_unstable();
    marks.dedup();
    marks
}

/// Which segments to ask the hub about: the ones it counts any frames for. A segment with none is
/// not asked about (a certain empty answer is a wasted request).
pub fn segments_to_ask(run: &PrintRun) -> Vec<String> {
    let with_frames: Vec<String> = run.segments.iter().filter(|s| s.frames > 0).map(|s| s.job_id.clone()).collect();
    if !with_frames.is_empty() {
        return with_frames;
    }
    // A hub with no segment list: the print id is itself a recording.
    if run.segments.is_empty() && run.frames > 0 {
        return vec![run.print_id.clone()];
    }
    Vec::new()
}

#[cfg(test)]
mod tests;

#[cfg(test)]
mod wire_contract;
