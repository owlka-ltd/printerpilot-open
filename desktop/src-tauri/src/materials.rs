//! The swatch strip at the top of the filament card: one coloured dot per loaded material. A port of the phone's
//! `MaterialsStrip` (`PrinterThumb.swift`) and the card's placement in `PrinterDetailView.filamentCard`.
//!
//! WHERE THE DATA COMES FROM: the `materials` array on the printer the desktop already reads for the printer's
//! page (`GET /v1/printers/{id}`), the same field the phone decodes into `Printer.Material`. No new hub call.
//! Each entry is `{slot, tool, colour_hex, type, name, remaining_pct, active}`; `slot` may be a string or a number.
//!
//! WHAT THE PHONE DOES, kept exactly:
//! * Order is the hub's order. Nothing is sorted.
//! * No materials at all: no strip (the card may still show for the reels).
//! * A slot with no colour is drawn mid-grey `#8A8A93`; a colour that is not six hex digits is plain 50% grey,
//!   as `UIColor(hex:)` does. A colour is never invented.
//! * The slot in use gets a ring.
//! * ONE material only: its type is written beside the dot, with the percentage left when the printer gave one
//!   ("PLA 62%"). Several materials: no type text (the dots are the answer), but a slot under 10% says so in red.
//! * Each dot is spoken as "<name or type or Filament> slot <slot>[, in use]".
//!
//! WAVE 3 (a) AND (d), on the same dots:
//! * `settable` / `not_settable_why`: whether a dot can be tapped to set the reel's colour. THE HUB DECIDES
//!   (`materials[].colour_settable`, `colour_not_settable_why`); this file only adds the two rules the hub cannot see
//!   from one material (the print is using this slot; the printer is printing). A hub that sends neither flag is an old
//!   hub: the dot is not tappable and says nothing, as before.
//! * `runs_out`: the this-print run-out sentence from `materials[].runs_out`, drawn beside the dot's row.
//!
//! Read-only. Nothing here reaches a printer: the colour set itself is a `ControlRequest::SlotColour` through `controls.rs`.

use chrono::{DateTime, TimeZone, Utc};
use serde::Serialize;
use serde_json::Value;

/// The grey a slot with no reported colour gets.
pub const UNKNOWN_COLOUR: &str = "#8A8A93";
/// What `UIColor(white: 0.5)` is, for a colour string that is not six hex digits.
const UNREADABLE_COLOUR: &str = "#808080";
/// Under this, a slot's percentage is called out when there are several materials.
const LOW_PCT: f64 = 10.0;

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Swatch {
    /// A `#RRGGBB` string, always valid.
    pub colour: String,
    /// The slot being printed from: the screen rings it.
    pub active: bool,
    /// The type (and percentage) written beside the dot. Only for a lone material.
    pub text: Option<String>,
    /// "7%": shown in the warning colour. Only when there are several materials and this one is nearly out.
    pub low: Option<String>,
    /// What a screen reader says for the dot.
    pub spoken: String,
    /// The hub said the colour was typed in, not read from the reel (`colour_confirmed == false`): the dot is drawn hatched and
    /// the card says "colour typed in, not read". False from a hub that does not say.
    pub unconfirmed: bool,
    /// The hub marked this slot `unverified` (an H3C 2.85 mm reel read from a virtual slot, never confirmed on a real report).
    pub unverified: bool,
    /// The slot as the hub names it (a number said as text). Sent back, as a number, when the colour is set.
    pub slot: String,
    /// "AMS 1, slot 3" when the hub names the place, else "Slot 3". The heading of the colour popover.
    pub place: String,
    /// The dot can be tapped to set this reel's colour. Only ever true when the hub said so AND this printer is not using
    /// the slot for the running print.
    pub settable: bool,
    /// The plain sentence for a dot that cannot be tapped ("Colour read from the reel's tag"), when there is one.
    pub not_settable_why: Option<String>,
    /// "Green": the nearest named colour, or "a custom colour".
    pub colour_name: String,
    /// While the printer is printing or paused and this slot is not the print's: the question asked first.
    pub mid_print_confirm: Option<String>,
    /// Up to eight colours already loaded on this printer (other reels), for "Same as another reel".
    pub same_as: Vec<String>,
    /// "Runs out during this print (around 03:40)": amber, beside the dot. Only from a hub that sends `runs_out`.
    pub runs_out: Option<String>,
    /// Wave 3 (a), hub-saved colour: "Saved in PrinterPilot. The printer does not store colours.", shown under the picker. Only
    /// from a hub row with `colour_saved_in == "hub"`; absent for a colour the printer stores.
    pub colour_note: Option<String>,
    /// True when picking a colour here is saved on the HUB's reel record (`PUT /v1/printers/{id}/filament/{slot}`) and nothing is
    /// sent to the printer. False for every swatch that comes from the printer's own report.
    pub saves_in_hub: bool,
}

/// What the strip needs to know about the printer, which one material cannot say.
#[derive(Debug, Clone, Copy, Default)]
pub struct StripContext<'a> {
    pub printer_name: &'a str,
    /// Printing or paused.
    pub running: bool,
    /// The slots the running job uses (`job.tools_used`).
    pub used_slots: &'a [i64],
    /// A printer whose colour edit also resets that head's flow calibration (the Snapmaker U1, Decision 1 = yes): while it is printing
    /// or paused NO reel can be changed, used by the job or not.
    pub locks_every_reel_while_running: bool,
}

/// The Snapmaker U1 (brand or model says so).
pub fn is_u1(brand: Option<&str>, model: Option<&str>, name: &str) -> bool {
    let b = brand.unwrap_or("").to_ascii_lowercase();
    let m = format!("{} {}", model.unwrap_or(""), name).to_ascii_lowercase();
    b.contains("snapmaker") || m.contains("snapmaker") || m.split_whitespace().any(|w| w == "u1")
}

/// The sentence on a reel the running print is feeding.
pub const AFTER_THE_PRINT: &str = "Change this colour after the print";

/// The strip. Empty means there is nothing to draw.
pub fn strip(materials: &[Value]) -> Vec<Swatch> {
    strip_for(materials, &StripContext::default(), &chrono::Local)
}

/// The strip for a printer in a known state. `tz` words the run-out clock time.
pub fn strip_for<Tz: TimeZone>(materials: &[Value], ctx: &StripContext, tz: &Tz) -> Vec<Swatch>
where
    Tz::Offset: std::fmt::Display,
{
    let items: Vec<&Value> = materials.iter().filter(|m| m.is_object()).collect();
    let single = items.len() == 1;
    let mut out: Vec<Swatch> = items.iter().map(|m| swatch(m, single, ctx, tz)).collect();
    let colours: Vec<(String, String)> = out.iter().map(|s| (s.slot.clone(), s.colour.clone())).collect();
    for s in out.iter_mut().filter(|s| s.settable) {
        let mut seen: Vec<&str> = Vec::new();
        for (slot, colour) in &colours {
            if *slot != s.slot && colour != UNKNOWN_COLOUR && colour != UNREADABLE_COLOUR && !seen.contains(&colour.as_str()) && seen.len() < 8 {
                seen.push(colour);
            }
        }
        s.same_as = seen.into_iter().map(str::to_string).collect();
    }
    out
}

/// A time from the hub (RFC 3339 text, or epoch seconds or milliseconds) as "03:40" on the customer's clock.
pub fn clock_text<Tz: TimeZone>(v: &Value, tz: &Tz) -> Option<String>
where
    Tz::Offset: std::fmt::Display,
{
    let at: DateTime<Utc> = match v {
        Value::String(s) => DateTime::parse_from_rfc3339(s.trim()).ok()?.with_timezone(&Utc),
        Value::Number(n) => {
            let f = n.as_f64().filter(|f| f.is_finite() && *f > 0.0)?;
            let secs = if f > 1e11 { f / 1000.0 } else { f };
            DateTime::<Utc>::from_timestamp(secs.trunc() as i64, 0)?
        }
        _ => return None,
    };
    Some(at.with_timezone(tz).format("%H:%M").to_string())
}

/// THE 24 COLOURS A REEL CAN BE SET TO, named as the hub's `colour_names.py` and Bambu Studio's basic palette name them.
pub const PALETTE: [(&str, &str); 24] = [
    ("Black", "#000000"),
    ("White", "#FFFFFF"),
    ("Grey", "#8E9089"),
    ("Silver", "#A6A9AA"),
    ("Red", "#C12E1F"),
    ("Orange", "#FF6A13"),
    ("Yellow", "#F4EE2A"),
    ("Gold", "#E4BD68"),
    ("Beige", "#F7E6DE"),
    ("Brown", "#9D432C"),
    ("Pink", "#F55A74"),
    ("Magenta", "#EC008C"),
    ("Purple", "#5E43B7"),
    ("Lavender", "#AE96D4"),
    ("Blue", "#0A2989"),
    ("Sky blue", "#56B7E6"),
    ("Cyan", "#00B1B7"),
    ("Teal", "#008080"),
    ("Green", "#00AE42"),
    ("Light green", "#C2E189"),
    ("Forest green", "#0B6623"),
    ("Olive", "#7C8B4E"),
    ("Maroon", "#6B1F2A"),
    ("Coral", "#FF7F6B"),
];

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PaletteColour {
    pub name: String,
    pub hex: String,
}

pub fn palette() -> Vec<PaletteColour> {
    PALETTE.iter().map(|(n, h)| PaletteColour { name: n.to_string(), hex: h.to_string() }).collect()
}

fn rgb(hex: &str) -> Option<(i32, i32, i32)> {
    let h = hex.trim().trim_start_matches('#');
    if h.len() != 6 || !h.chars().all(|c| c.is_ascii_hexdigit()) {
        return None;
    }
    let v = |i: usize| i32::from_str_radix(&h[i..i + 2], 16).ok();
    Some((v(0)?, v(2)?, v(4)?))
}

/// The palette name nearest to a colour, when one is close; otherwise "a custom colour". Never a guess for an unknown colour.
pub fn colour_name(hex: &str) -> String {
    let Some((r, g, b)) = rgb(hex) else { return "a custom colour".to_string() };
    let best = PALETTE
        .iter()
        .filter_map(|(n, h)| rgb(h).map(|(pr, pg, pb)| (*n, (r - pr).pow(2) + (g - pg).pow(2) + (b - pb).pow(2))))
        .min_by_key(|(_, d)| *d);
    match best {
        // 70 apart in RGB distance: the same family of colour, not merely the closest of 24.
        Some((n, d)) if d <= 70 * 70 => n.to_string(),
        _ => "a custom colour".to_string(),
    }
}

/// A colour for the command: six hex digits, upper case, with the `#`. An error in words for anything else.
pub fn checked_colour(hex: &str) -> Result<String, String> {
    match rgb(hex) {
        Some(_) => Ok(format!("#{}", hex.trim().trim_start_matches('#').to_ascii_uppercase())),
        None => Err("A colour is six hex digits, for example #1E90FF.".to_string()),
    }
}

fn swatch<Tz: TimeZone>(m: &Value, single: bool, ctx: &StripContext, tz: &Tz) -> Swatch
where
    Tz::Offset: std::fmt::Display,
{
    let kind = text_of(m.get("type"));
    let name = text_of(m.get("name"));
    // The percentage is shown only when the hub says it was READ (RFID tag or sensor). `remaining_known == false` hides it:
    // a guess drawn as a number is the bug. Absent (an older hub) keeps the number, as before.
    let remaining_known = m.get("remaining_known").and_then(Value::as_bool).unwrap_or(true);
    let pct = m.get("remaining_pct").and_then(Value::as_f64).filter(|v| v.is_finite() && remaining_known);
    let unconfirmed = m.get("colour_confirmed").and_then(Value::as_bool) == Some(false);
    let unverified = m.get("unverified").and_then(Value::as_bool) == Some(true);
    let active = m.get("active").and_then(Value::as_bool).unwrap_or(false);
    let slot = slot_of(m.get("slot"));
    let slot_for_speech = slot.clone();

    let mut text = None;
    let mut low = None;
    match (single, kind.as_ref()) {
        (true, Some(t)) => text = Some(format!("{}{}", t, pct.map(|p| format!(" {}%", p as i64)).unwrap_or_default())),
        _ => {
            if let Some(p) = pct.filter(|p| *p < LOW_PCT) {
                low = Some(format!("{}%", p as i64));
            }
        }
    }
    let who = name.or(kind).unwrap_or_else(|| "Filament".to_string());

    // WAVE 3 (a). The hub's flag first; an absent flag (an old hub) is "not tappable", with no sentence.
    let hub_settable = m.get("colour_settable").and_then(Value::as_bool).unwrap_or(false);
    let hub_why = text_of(m.get("colour_not_settable_why")).map(|w| w.trim().to_string()).filter(|w| !w.is_empty());
    let slot_number = slot.trim().parse::<i64>().ok();
    let feeds_print = ctx.running && (ctx.locks_every_reel_while_running || active || slot_number.map_or(false, |n| ctx.used_slots.contains(&n)));
    let settable = hub_settable && !feeds_print && slot_number.is_some();
    let not_settable_why = if settable { None } else if feeds_print { Some(AFTER_THE_PRINT.to_string()) } else { hub_why };
    let place = text_of(m.get("label")).map(|l| l.trim().to_string()).filter(|l| !l.is_empty()).unwrap_or_else(|| format!("Slot {slot}"));
    let colour = colour_of(m.get("colour_hex"));
    let printer = if ctx.printer_name.trim().is_empty() { "printer" } else { ctx.printer_name.trim() };
    let mid_print_confirm =
        (settable && ctx.running).then(|| format!("Change the colour of {place} while the {printer} is printing? It does not touch the print."));
    let runs_out = runs_out_text(m.get("runs_out"), tz);
    Swatch {
        colour_name: colour_name(&colour),
        colour,
        slot,
        place,
        settable,
        not_settable_why,
        mid_print_confirm,
        same_as: Vec::new(),
        runs_out,
        active,
        text,
        low,
        spoken: format!(
            "{who} slot {}{}{}",
            slot_for_speech,
            if active { ", in use" } else { "" },
            if unconfirmed { ", colour typed in, not read" } else { "" }
        ),
        unconfirmed,
        unverified,
        colour_note: None,
        saves_in_hub: false,
    }
}

/// "Runs out during this print (around 03:40)", from `runs_out: {during_this_print, at, verdict}`. Nothing when the hub says
/// the reel will last, does not know, or sent nothing.
fn runs_out_text<Tz: TimeZone>(v: Option<&Value>, tz: &Tz) -> Option<String>
where
    Tz::Offset: std::fmt::Display,
{
    let r = v?.as_object()?;
    if r.get("during_this_print").and_then(Value::as_bool) != Some(true) {
        return None;
    }
    let lead = match r.get("verdict").and_then(Value::as_str) {
        Some("will_run_out") | None => "Runs out during this print",
        Some("tight") => "May run out during this print",
        Some(_) => return None,
    };
    Some(match r.get("at").and_then(|a| clock_text(a, tz)) {
        Some(c) => format!("{lead} (around {c})"),
        None => lead.to_string(),
    })
}

/// A present string, kept as sent (the phone keeps an empty one too); anything else is absent.
fn text_of(v: Option<&Value>) -> Option<String> {
    v.and_then(Value::as_str).map(str::to_string)
}

/// The phone's `FlexString`: a string, or a number said as text.
fn slot_of(v: Option<&Value>) -> String {
    match v {
        Some(Value::String(s)) => s.clone(),
        Some(Value::Number(n)) if n.is_i64() || n.is_u64() => n.to_string(),
        Some(Value::Number(n)) => n.as_f64().map(|f| format!("{f:?}")).unwrap_or_default(),
        _ => String::new(),
    }
}

pub(crate) fn colour_of(v: Option<&Value>) -> String {
    let Some(raw) = v.and_then(Value::as_str) else { return UNKNOWN_COLOUR.to_string() };
    let t = raw.trim();
    let hex = t.strip_prefix('#').unwrap_or(t);
    if hex.len() == 6 && hex.chars().all(|c| c.is_ascii_hexdigit()) {
        format!("#{}", hex.to_ascii_uppercase())
    } else {
        UNREADABLE_COLOUR.to_string()
    }
}

#[cfg(test)]
mod tests;
