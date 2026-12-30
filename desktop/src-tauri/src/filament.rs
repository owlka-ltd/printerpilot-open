//! Filament on the printer's page: how much is left on each reel, and the two ways to correct it. A port of the
//! phone's `PrinterFilament` / `FilamentReel` / `FilamentLeft` (`HubModelsExtra.swift`), `FilamentLeftRows` and
//! `FilamentCorrectSheet` (`PrinterThumb.swift`) and the card's placement in `PrinterDetailView.swift`, against the
//! hub's own routes (`server.py`, `filament.py`):
//!
//! * `GET  /v1/printers/{id}/filament`        -> `{printer_id, slots: [{slot, loaded, reel, can_adopt, ...}], ...}`
//! * `POST /v1/filament/reels/{id}/weigh`     <- `{remaining_g}`
//! * `POST /v1/filament/reels`                <- `{material, start_weight_g?, printer_id, slot}`
//!
//! THE ONE RULE, kept from the phone: the hub never sends a figure it does not have. `remaining` is null for a
//! reel whose level is not known, and this file turns that into the words "Not known" with NO DIGIT in the
//! headline. It never collapses an unknown to 0. The hub's `confidence_text` is passed on VERBATIM.
//!
//! WHAT THE HUB DECIDES: the figures, the margin, where each figure came from, every validation (ranges,
//! "more than the reel started with"). This file words them and refuses only what is not a number.
//!
//! A hub without the route answers 404; the card is then simply absent (`Hub::printer_filament` -> `None`), as on
//! the phone, because an edit that cannot work is worse than no edit.
//!
//! THREAT MODEL: accidents (a missing figure drawn as 0, a slot label invented for a printer that names none, a
//! typed "6 40" sent as something else). It is not evasion-proof and does not try to be.
//!
//! WAVE 3 (d), THE RUN-OUT FORECAST: a slot of the hub's answer may carry `forecast: {this_print, usual}`. Each is worded here and
//! shown under the reel's figure, or not at all: a verdict of `fine` or `unknown`, a rate from fewer than 3 prints, or a rate
//! of nothing says NOTHING (never "0 days"). The hub works the numbers out; this decides only the words, and draws a guess as a guess.
//!
//! The two writes only touch the hub's filament ledger. No printer command route is reachable from here.

use chrono::TimeZone;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

// ------------------------------------------------------------------------------------------------ the wire

#[derive(Debug, Default, Deserialize)]
struct Wire {
    #[serde(default)]
    slots: Vec<WireSlot>,
}

#[derive(Debug, Default, Deserialize)]
struct WireSlot {
    #[serde(default)]
    slot: i64,
    #[serde(default)]
    reel: Option<WireReel>,
    #[serde(default)]
    can_adopt: bool,
    #[serde(default)]
    loaded: Option<WireLoaded>,
    /// The printer's own name for the slot ("AMS 1, slot 5"), from a hub that sends one.
    #[serde(default)]
    label: Option<String>,
    /// Wave 3 (d). Absent from a hub that predates it.
    #[serde(default)]
    forecast: Option<Value>,
    /// Wave 3 (a), a printer that stores no colour: the hub's own verdict on whether tapping the colour may save one on ITS reel
    /// record, and the sentence to show. Absent from a hub that predates it: no button.
    #[serde(default)]
    colour_settable: Option<bool>,
    #[serde(default)]
    colour_saved_in: Option<String>,
    #[serde(default)]
    colour_note: Option<String>,
    /// Reels set on the printer itself: true when the hub wants to know how full this one is. Absent from an older hub.
    #[serde(default)]
    fullness_ask: bool,
    #[serde(default)]
    fullness_choices: Option<Vec<WireFullnessChoice>>,
}

#[derive(Debug, Default, Deserialize)]
struct WireFullnessChoice {
    #[serde(default)]
    fraction: f64,
    #[serde(default)]
    label: String,
}

#[derive(Debug, Default, Deserialize)]
struct WireLoaded {
    #[serde(default, rename = "type")]
    kind: Option<String>,
    #[serde(default)]
    name: Option<String>,
}

#[derive(Debug, Default, Deserialize)]
struct WireReel {
    #[serde(default)]
    id: String,
    #[serde(default)]
    name: String,
    #[serde(default)]
    state: String,
    #[serde(default)]
    confidence_text: String,
    #[serde(default)]
    remaining: Option<WireRemaining>,
    #[serde(default)]
    last_estimate_g: Option<f64>,
    #[serde(default)]
    spool_weight_g: Option<f64>,
    /// The colour saved on the reel record (`#RRGGBB`), when there is one.
    #[serde(default)]
    colour_hex: Option<String>,
}

#[derive(Debug, Default, Deserialize)]
struct WireRemaining {
    #[serde(default)]
    grams: f64,
    #[serde(default)]
    metres: f64,
    #[serde(default)]
    margin_g: f64,
}

// ------------------------------------------------------------------------------------------------ the words

/// What is left on a reel, in the three states there are. No fourth, no default.
#[derive(Debug, Clone, PartialEq)]
enum Left {
    Known { grams: f64, metres: f64, margin_g: f64 },
    Empty,
    NotKnown { last_estimate_g: Option<f64> },
}

impl Left {
    /// An empty reel is a TRUE zero and is checked first so it can never fall through to "not known".
    fn of(r: &WireReel) -> Left {
        if r.state == "empty" {
            return Left::Empty;
        }
        match (&r.remaining, r.state.as_str()) {
            (Some(x), "active") => Left::Known { grams: x.grams, metres: x.metres, margin_g: x.margin_g },
            _ => Left::NotKnown { last_estimate_g: r.last_estimate_g },
        }
    }

    fn headline(&self) -> String {
        match self {
            Left::Known { grams, metres, margin_g } => {
                format!("about {} left ({} m), give or take {}", g(*grams), m(*metres), g(*margin_g))
            }
            Left::Empty => "Empty".into(),
            Left::NotKnown { .. } => "Not known".into(),
        }
    }

    /// The last count, said as exactly that: not the answer.
    fn aside(&self) -> Option<String> {
        match self {
            Left::NotKnown { last_estimate_g: Some(last) } => Some(format!(
                "Last worked out at about {}; that is not the answer, only what the count had got to.",
                g(*last)
            )),
            _ => None,
        }
    }
}

fn g(v: f64) -> String {
    format!("{} g", v.round() as i64)
}

fn m(v: f64) -> String {
    if v >= 10.0 {
        format!("{}", v.round() as i64)
    } else {
        format!("{v:.1}")
    }
}

/// How the card tells the screen to draw a reel's figure.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Tone {
    Normal,
    Danger,
    Warning,
}

// ------------------------------------------------------------------------------------------------ the view

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FilamentView {
    /// One row per slot worth showing; never empty (a printer that names nothing and holds nothing gets one
    /// unlabelled "Add one", because one extruder means one reel).
    pub rows: Vec<Row>,
    /// Wave 3 (a): one tappable dot per reel whose colour is saved in PrinterPilot (`colour_saved_in == "hub"`), for a printer that
    /// reports no colours of its own (the SV08 Max). Empty for every other printer.
    pub hub_colours: Vec<crate::materials::Swatch>,
    /// The 24 named colours for those dots; empty when there are none.
    pub hub_palette: Vec<crate::materials::PaletteColour>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Row {
    /// "Slot 2", only when the printer names its slots or there is more than one reel to tell apart.
    pub slot_label: Option<String>,
    /// A reel is tracked here.
    pub reel: Option<ReelRow>,
    /// No reel yet: the quiet offer.
    pub offer: Option<Offer>,
    /// What a screen reader says for the whole row.
    pub spoken: String,
    /// The correct sheet this row opens.
    pub sheet: Sheet,
    /// "Runs out at about 74% of this print (around 03:40)" and "About 2 weeks at your usual rate (3 prints)": empty when the hub
    /// has no honest forecast.
    pub forecast: Vec<ForecastLine>,
    /// "How full is this reel?" with its choices, only when the hub asks. Absent for a hub that predates it.
    pub fullness: Option<Fullness>,
}

/// The one quiet line for a reel set on the printer: the question and the buttons, the hub's own labels.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Fullness {
    pub question: String,
    /// The slot the answer goes to.
    pub slot: i64,
    pub choices: Vec<FullnessChoice>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FullnessChoice {
    pub fraction: f64,
    pub label: String,
}

pub const FULLNESS_QUESTION: &str = "How full is this reel?";

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum ForecastTone {
    /// Amber: it will (or may) run out during this print.
    Warning,
    /// Grey: a guess at the usual rate.
    Quiet,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ForecastLine {
    pub text: String,
    pub tone: ForecastTone,
    /// The hub's plain sentence about where the figure came from, when it sent one.
    pub basis: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ReelRow {
    pub name: String,
    pub headline: String,
    /// "Not known": marked as well as worded, so it cannot be skimmed as a reading.
    pub uncertain: bool,
    pub tone: Tone,
    pub aside: Option<String>,
    /// The hub's sentence, verbatim.
    pub confidence_text: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Offer {
    /// "No reel set up", or the filament the printer says is loaded.
    pub title: String,
    /// "not tracked", beside a named filament.
    pub note: Option<String>,
    /// "Add one" or "Track it".
    pub action: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Sheet {
    /// "Correct this reel" or "New reel".
    pub title: String,
    /// The slot the write goes to. Not shown.
    pub slot: i64,
    /// Set for a weigh-in; absent for a new reel.
    pub reel_id: Option<String>,
    // weigh-in
    pub reel_name: Option<String>,
    pub headline: Option<String>,
    pub confidence_text: Option<String>,
    // both
    pub heading: String,
    pub intro: String,
    pub grams_label: String,
    pub grams_note: Option<String>,
    pub material_label: Option<String>,
    pub button: String,
    pub busy_button: String,
}

/// The card for one printer, from the hub's `GET /v1/printers/{id}/filament` answer.
pub fn view(wire: &Value) -> FilamentView {
    view_in(wire, &chrono::Local)
}

/// `view`, with the customer's clock named, so a run-out time is worded the same in a test as on the screen.
pub fn view_in<Tz: TimeZone>(wire: &Value, tz: &Tz) -> FilamentView
where
    Tz::Offset: std::fmt::Display,
{
    let w: Wire = serde_json::from_value(wire.clone()).unwrap_or_default();
    let names_slots = w.slots.iter().any(|s| s.loaded.is_some());
    let mut slots: Vec<&WireSlot> = w.slots.iter().filter(|s| s.reel.is_some() || s.can_adopt || fullness_of(s).is_some()).collect();
    slots.sort_by_key(|s| s.slot);
    let labels = names_slots || slots.len() > 1;
    let hub_colours = hub_colour_swatches(&slots);
    let hub_palette = if hub_colours.is_empty() { Vec::new() } else { crate::materials::palette() };

    if slots.is_empty() {
        // Zero is the single extruder's own tool index. It is never shown.
        let empty = WireSlot::default();
        return FilamentView { rows: vec![row(&empty, false, tz)], hub_colours, hub_palette };
    }
    FilamentView { rows: slots.into_iter().map(|s| row(s, labels, tz)).collect(), hub_colours, hub_palette }
}

/// The dots whose colour the HUB keeps (wave 3 (a)). Drawn only where the hub says `colour_saved_in == "hub"` AND
/// `colour_settable`, on a slot that has a reel: the app never offers a save the hub did not. Nothing is sent to the printer, so
/// there is no mid-print question and no lock while a print runs.
fn hub_colour_swatches(slots: &[&WireSlot]) -> Vec<crate::materials::Swatch> {
    let only = slots.len() == 1;
    slots
        .iter()
        .filter(|s| s.colour_saved_in.as_deref() == Some("hub") && s.colour_settable == Some(true))
        .filter_map(|s| {
            let r = s.reel.as_ref()?;
            let colour = crate::materials::colour_of(r.colour_hex.as_ref().map(|c| Value::String(c.clone())).as_ref());
            let place = s
                .label
                .as_deref()
                .map(str::trim)
                .filter(|l| !l.is_empty())
                .map(str::to_string)
                .unwrap_or_else(|| if only { "the loaded reel".to_string() } else { format!("Slot {}", s.slot) });
            let colour_name = crate::materials::colour_name(&colour);
            Some(crate::materials::Swatch {
                spoken: format!("{place}, {colour_name}"),
                colour,
                active: false,
                text: None,
                low: None,
                unconfirmed: false,
                unverified: false,
                slot: s.slot.to_string(),
                place,
                settable: true,
                not_settable_why: None,
                colour_name,
                mid_print_confirm: None,
                same_as: Vec::new(),
                runs_out: None,
                colour_note: s.colour_note.as_deref().map(str::trim).filter(|n| !n.is_empty()).map(str::to_string),
                saves_in_hub: true,
            })
        })
        .collect()
}

fn row<Tz: TimeZone>(s: &WireSlot, labels: bool, tz: &Tz) -> Row
where
    Tz::Offset: std::fmt::Display,
{
    let forecast = forecast_lines(s.forecast.as_ref(), tz);
    let fullness = fullness_of(s);
    // The hub's name for the slot when it sends one: a Bambu H3C's slot NUMBER is 516, which is not for people.
    let place = s.label.as_deref().map(str::trim).filter(|l| !l.is_empty()).map(str::to_string);
    let slot_label = labels.then(|| place.clone().unwrap_or_else(|| format!("Slot {}", s.slot)));
    match &s.reel {
        Some(r) => {
            let left = Left::of(r);
            let headline = left.headline();
            let tone = match left {
                Left::Known { .. } => Tone::Normal,
                Left::Empty => Tone::Danger,
                Left::NotKnown { .. } => Tone::Warning,
            };
            Row {
                slot_label,
                reel: Some(ReelRow {
                    name: r.name.clone(),
                    uncertain: matches!(left, Left::NotKnown { .. }),
                    tone,
                    aside: left.aside(),
                    confidence_text: r.confidence_text.clone(),
                    headline: headline.clone(),
                }),
                offer: None,
                spoken: format!(
                    "{}{}. {}. {}",
                    r.name,
                    match (labels, &place) {
                        (false, _) => String::new(),
                        (true, Some(p)) => format!(", {p}"),
                        (true, None) => format!(", slot {}", s.slot),
                    },
                    headline,
                    r.confidence_text
                ),
                sheet: weigh_sheet(s.slot, r, &headline),
                forecast,
                fullness,
            }
        }
        None => {
            // A blank name from a printer (a Bambu sends "" for an unbranded spool) is the same fact as no name.
            let loaded_name = s.loaded.as_ref().and_then(|l| {
                [l.name.as_deref(), l.kind.as_deref()].into_iter().flatten().map(str::trim).find(|t| !t.is_empty()).map(str::to_string)
            });
            let who = slot_label.as_ref().map(|l| format!("{l} has")).unwrap_or_else(|| "This printer has".into());
            let spoken = match &loaded_name {
                None => format!("{who} no reel set up. Add one to track what is left."),
                Some(n) => format!("{who} {n} loaded. How much is left is not being tracked yet. Tap to start tracking it."),
            };
            Row {
                offer: Some(Offer {
                    title: loaded_name.clone().unwrap_or_else(|| "No reel set up".into()),
                    note: loaded_name.is_some().then(|| "not tracked".to_string()),
                    action: if loaded_name.is_none() { "Add one" } else { "Track it" }.into(),
                }),
                reel: None,
                spoken,
                sheet: new_sheet(s.slot, labels, place.as_deref()),
                forecast,
                fullness,
                slot_label,
            }
        }
    }
}

/// The line is drawn only when the hub says `fullness_ask` AND sent usable choices; a fraction outside (0, 1] or a blank label
/// is dropped, and a line with no choices left is not drawn (a button that cannot be answered is worse than no line).
fn fullness_of(s: &WireSlot) -> Option<Fullness> {
    if !s.fullness_ask {
        return None;
    }
    let choices: Vec<FullnessChoice> = s
        .fullness_choices
        .as_ref()?
        .iter()
        .filter(|c| c.fraction.is_finite() && c.fraction > 0.0 && c.fraction <= 1.0 && !c.label.trim().is_empty())
        .map(|c| FullnessChoice { fraction: c.fraction, label: c.label.trim().to_string() })
        .collect();
    (!choices.is_empty()).then(|| Fullness { question: FULLNESS_QUESTION.into(), slot: s.slot, choices })
}

/// The forecast of one slot, in words. Anything the hub did not send, or sent without enough behind it, is left out.
fn forecast_lines<Tz: TimeZone>(f: Option<&Value>, tz: &Tz) -> Vec<ForecastLine>
where
    Tz::Offset: std::fmt::Display,
{
    let mut out = Vec::new();
    let Some(f) = f.and_then(Value::as_object) else { return out };
    if let Some(t) = f.get("this_print").and_then(Value::as_object) {
        let lead = match t.get("verdict").and_then(Value::as_str) {
            Some("will_run_out") => Some("Runs out"),
            Some("tight") => Some("May run out"),
            _ => None, // fine, unknown, or a verdict this app has not met: nothing is claimed
        };
        if let Some(lead) = lead {
            let pct = t.get("at_progress").and_then(Value::as_f64).filter(|p| p.is_finite() && (0.0..=1.0).contains(p)).map(|p| (p * 100.0).round() as i64);
            let clock = t.get("at").and_then(|a| crate::materials::clock_text(a, tz));
            let text = match (pct, clock) {
                (Some(p), Some(c)) => format!("{lead} at about {p}% of this print (around {c})"),
                (Some(p), None) => format!("{lead} at about {p}% of this print"),
                (None, Some(c)) => format!("{lead} during this print (around {c})"),
                (None, None) => format!("{lead} during this print"),
            };
            out.push(ForecastLine { text, tone: ForecastTone::Warning, basis: basis_of(t.get("basis")) });
        }
    }
    if let Some(u) = f.get("usual").and_then(Value::as_object) {
        let prints = u.get("prints").and_then(Value::as_i64).unwrap_or(0);
        let days = u.get("days").and_then(Value::as_f64).filter(|d| d.is_finite() && *d > 0.0);
        // Never a rate from fewer than three prints, and never "0 days".
        if let (true, Some(days)) = (prints >= MIN_PRINTS_FOR_A_RATE, days) {
            out.push(ForecastLine {
                text: format!("About {} at your usual rate ({prints} prints)", span_of(days)),
                tone: ForecastTone::Quiet,
                basis: basis_of(u.get("basis")),
            });
        }
    }
    out
}

/// A usual rate is shown only from this many prints (the hub also waits for 7 days of history).
pub const MIN_PRINTS_FOR_A_RATE: i64 = 3;

fn basis_of(v: Option<&Value>) -> Option<String> {
    v.and_then(Value::as_str).map(str::trim).filter(|s| !s.is_empty()).map(str::to_string)
}

/// Days, said as a guess: days under ten, then weeks, then months.
fn span_of(days: f64) -> String {
    let n = |v: f64, one: &str, many: &str| {
        let r = v.round().max(1.0) as i64;
        if r == 1 { one.to_string() } else { format!("{r} {many}") }
    };
    if days < 10.0 {
        n(days, "a day", "days")
    } else if days < 60.0 {
        n(days / 7.0, "a week", "weeks")
    } else {
        n(days / 30.0, "a month", "months")
    }
}

fn weigh_sheet(slot: i64, r: &WireReel, headline: &str) -> Sheet {
    let spool = match r.spool_weight_g {
        Some(sp) => format!(
            "That is the filament alone. The empty spool on this reel is recorded as {} g, so take it off the reading if you weighed the whole thing.",
            sp as i64
        ),
        None => "That is the filament alone, with the spool's own weight taken off.".into(),
    };
    Sheet {
        title: "Correct this reel".into(),
        slot,
        reel_id: Some(r.id.clone()),
        reel_name: Some(r.name.clone()),
        headline: Some(headline.to_string()),
        confidence_text: Some(r.confidence_text.clone()),
        heading: "Put it on the kitchen scales".into(),
        intro: "A weight you measured beats anything PrinterPilot works out, and it resets the drift.".into(),
        grams_label: "Filament left".into(),
        grams_note: Some(spool),
        material_label: None,
        button: "Save this weight".into(),
        busy_button: "Saving…".into(),
    }
}

fn new_sheet(slot: i64, labels: bool, place: Option<&str>) -> Sheet {
    Sheet {
        title: "New reel".into(),
        slot,
        reel_id: None,
        reel_name: None,
        headline: None,
        confidence_text: None,
        heading: match (labels, place) {
            (false, _) => "The reel that is loaded".into(),
            (true, Some(p)) => format!("A new reel in {p}"),
            (true, None) => format!("A new reel in slot {slot}"),
        },
        intro: "Say what it is. PrinterPilot assumes a 1 kg reel unless you give a weight, and it says so beside the figure rather than pretending the label told it.".into(),
        grams_label: "Starting weight (optional)".into(),
        grams_note: None,
        material_label: Some("Material, for example PLA".into()),
        button: "Add this reel".into(),
        busy_button: "Saving…".into(),
    }
}

// ------------------------------------------------------------------------------------------------ the writes

const NOT_A_NUMBER: &str = "Type the weight as a number of grams, for example 640.";

/// A typed weight. `None` for blank; an error in words for text that is not a plain number. The hub checks the
/// range and says so itself.
pub fn parse_grams(text: &str) -> Result<Option<f64>, String> {
    let t = text.trim();
    if t.is_empty() {
        return Ok(None);
    }
    match t.parse::<f64>() {
        Ok(v) if v.is_finite() => Ok(Some(v)),
        _ => Err(NOT_A_NUMBER.into()),
    }
}

/// Body of `POST /v1/filament/reels/{id}/weigh`: the filament alone, as the phone sends it.
pub fn weigh_body(grams_text: &str) -> Result<Value, String> {
    match parse_grams(grams_text)? {
        Some(v) => Ok(json!({ "remaining_g": v })),
        None => Err(NOT_A_NUMBER.into()),
    }
}

/// Body of `POST /v1/filament/reels`: material (required), an optional starting weight, and the printer and slot
/// it goes in. Fields left out are left out, not sent as null: the hub defaults them and says so in words.
pub fn new_reel_body(printer_id: &str, slot: i64, material: &str, grams_text: &str) -> Result<Value, String> {
    let material = material.trim();
    if material.is_empty() {
        return Err("Say what the material is, for example PLA.".into());
    }
    let mut b = json!({ "material": material, "printer_id": printer_id, "slot": slot });
    if let Some(v) = parse_grams(grams_text)? {
        b["start_weight_g"] = json!(v);
    }
    Ok(b)
}

/// What the screen sends when a fullness button is tapped: `{ printerId, slot, fraction }`, the app's own words (api.ts
/// `FullnessAnswer`). Every field is camelCase on the wire; `rename_all` on a STRUCT renames its fields (it is on an enum that it
/// renames only the variants, which is what broke the Mac colour tap, #599), and a test decodes the real JSON.
#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct FullnessAnswer {
    pub printer_id: String,
    pub slot: i64,
    pub fraction: f64,
}

/// Body of `PUT /v1/printers/{id}/filament/{slot}/fullness`. Refuses here only what is not a fraction of a reel; the hub
/// decides the rest (nothing loaded, slot already has a reel) in its own words.
pub fn fullness_body(fraction: f64) -> Result<Value, String> {
    if fraction.is_finite() && fraction > 0.0 && fraction <= 1.0 {
        Ok(json!({ "fraction": fraction }))
    } else {
        Err("Pick one of the choices: full, three quarters, half or a quarter.".into())
    }
}

#[cfg(test)]
mod tests;
