//! AMS HUMIDITY on the printer's page (wave 3 b): one line per AMS above the reels, "AMS 1 · 38% humidity · 27°C", amber with the
//! word "damp" when it is over what its reels like, and "Drying: 2 h 10 m left" while it dries.
//!
//! WHERE THE DATA COMES FROM: `ams_units[]` on the printer the desktop already reads (`GET /v1/printers/{id}`), which only a
//! hub that has the wave 3 humidity work sends. An older hub sends none and this draws nothing. The hub parses the printer's
//! report and filters spikes; this file words what it sent and applies the one rule the hub cannot apply to a line of text: how
//! damp is too damp for the reels IN THAT AMS.
//!
//! WHAT IT WILL NOT DO (the spec's principle 3): the AMS lite has no humidity sensor, so it gets no line and no "not available"
//! text; the card says once that it has no sensor. There is no "Start drying" button: that is a second printer command, and it
//! is not in this wave. The sentence the hub puts on its card tells him to dry it on the printer.
//!
//! THE THRESHOLDS ARE ASSUMED, NOT MEASURED (the hub's `ams_dry.py` says the same): PLA, PETG, ABS, ASA and PC 40%; TPU, PA, PVA,
//! PET-CF and anything "-CF" or "-GF" 25%. They follow Bambu's guidance (dry it when the AMS indicator reaches its middle
//! levels). The hub holds the six-hour wait and the push; this only colours the line while it is true now.
//!
//! Read-only.

use serde::Serialize;
use serde_json::Value;

/// Humidity, in percent, over which PLA, PETG, ABS, ASA, PC and anything not named below are called damp.
pub const DAMP_STANDARD: i64 = 40;
/// Humidity over which TPU, PA, PVA, PET-CF and any "-CF" or "-GF" are called damp.
pub const DAMP_SENSITIVE: i64 = 25;

pub const NO_SENSOR: &str = "The AMS lite has no humidity sensor.";
pub const NOT_CHECKED: &str = "(not yet checked against your printer)";

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AmsLine {
    /// "AMS 1".
    pub unit: String,
    /// "AMS 1 · 38% humidity · 27°C", or "AMS 1 · 38% / 41% (two zones)".
    pub text: String,
    /// Over the limit for the reels in it: drawn amber, with the word "damp".
    pub damp: bool,
    /// "Drying: 2 h 10 m left" while it dries.
    pub drying: Option<String>,
    /// "(not yet checked against your printer)" until the hub says the reading was checked against the printer's screen.
    pub note: Option<String>,
    /// What a screen reader says.
    pub spoken: String,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AmsView {
    pub lines: Vec<AmsLine>,
    /// Said once, only when an AMS lite is on the printer.
    pub footnote: Option<String>,
}

/// The most sensitive material decides: a reel of TPU in the AMS makes 30% damp.
pub fn limit_for(material_type: &str) -> i64 {
    let t = material_type.trim().to_ascii_uppercase();
    let sensitive = t.contains("-CF")
        || t.contains("-GF")
        || t.starts_with("TPU")
        || t.starts_with("PA")
        || t.starts_with("PVA")
        || t.starts_with("PET-CF")
        || t.starts_with("PPA");
    if sensitive {
        DAMP_SENSITIVE
    } else {
        DAMP_STANDARD
    }
}

fn whole(v: &Value) -> Option<i64> {
    v.as_f64().filter(|f| f.is_finite() && *f > 0.0 && *f <= 100.0).map(|f| f.round() as i64)
}

fn said(v: Option<&Value>) -> String {
    match v {
        Some(Value::String(s)) => s.trim().to_string(),
        Some(Value::Number(n)) if n.is_i64() || n.is_u64() => n.to_string(),
        Some(Value::Number(n)) => n.as_f64().map(|f| format!("{}", f as i64)).unwrap_or_default(),
        _ => String::new(),
    }
}

/// The loosest limit among the reels in `slots` (or in the whole unit when `slots` is empty or none matches).
fn limit_of(materials: &[Value], unit: &str, slots: &[String]) -> i64 {
    let in_unit: Vec<&Value> = materials.iter().filter(|m| said(m.get("ams_unit")) == unit).collect();
    let pick = |only: &[String]| -> Vec<&Value> {
        in_unit.iter().copied().filter(|m| only.is_empty() || only.contains(&said(m.get("slot")))).collect()
    };
    let mut chosen = pick(slots);
    if chosen.is_empty() {
        chosen = in_unit;
    }
    chosen.iter().filter_map(|m| m.get("type").and_then(Value::as_str)).map(limit_for).min().unwrap_or(DAMP_STANDARD)
}

fn drying_text(d: &Value) -> Option<String> {
    let d = d.as_object()?;
    if d.get("active").and_then(Value::as_bool) != Some(true) {
        return None;
    }
    let min = d.get("remaining_min").and_then(Value::as_f64).filter(|m| m.is_finite() && *m >= 0.0)?.round() as i64;
    Some(match (min / 60, min % 60) {
        (0, m) => format!("Drying: {m} m left"),
        (h, 0) => format!("Drying: {h} h left"),
        (h, m) => format!("Drying: {h} h {m} m left"),
    })
}

/// The lines for the printer. `materials` is the printer's raw `materials[]`, for what is loaded in each AMS.
pub fn view(units: &[Value], materials: &[Value]) -> AmsView {
    let mut out = AmsView::default();
    for u in units.iter().filter(|u| u.is_object()) {
        let unit = said(u.get("unit"));
        let label = u.get("label").and_then(Value::as_str).map(str::trim).filter(|l| !l.is_empty()).map(str::to_string).unwrap_or_else(|| format!("AMS {unit}"));
        let sensor = u.get("sensor").and_then(Value::as_bool).unwrap_or(true);
        if !sensor {
            if u.get("kind").and_then(Value::as_str) == Some("ams_lite") {
                out.footnote = Some(NO_SENSOR.to_string());
            }
            continue;
        }
        let zones: Vec<&Value> = u.get("zones").and_then(Value::as_array).map(|z| z.iter().filter(|z| z.is_object()).collect()).unwrap_or_default();
        let zone_readings: Vec<(Option<i64>, Vec<String>)> = zones
            .iter()
            .map(|z| {
                let slots = z.get("slots").and_then(Value::as_array).map(|a| a.iter().map(|s| said(Some(s))).collect()).unwrap_or_default();
                (z.get("humidity_pct").and_then(whole), slots)
            })
            .collect();
        let overall = u.get("humidity_pct").and_then(whole);
        let drying = u.get("drying").and_then(drying_text);

        let damp;
        let text;
        if zone_readings.len() >= 2 && zone_readings.iter().all(|(h, _)| h.is_some()) {
            let shown: Vec<String> = zone_readings.iter().map(|(h, _)| format!("{}%", h.unwrap_or(0))).collect();
            let word = if zone_readings.len() == 2 { "two zones".to_string() } else { format!("{} zones", zone_readings.len()) };
            text = format!("{label} · {} ({word})", shown.join(" / "));
            damp = zone_readings.iter().any(|(h, slots)| h.map_or(false, |h| h > limit_of(materials, &unit, slots)));
        } else if let Some(h) = overall {
            let temp = u.get("temp_c").and_then(Value::as_f64).filter(|t| t.is_finite() && *t > 0.0).map(|t| format!(" · {}°C", t.round() as i64)).unwrap_or_default();
            text = format!("{label} · {h}% humidity{temp}");
            damp = h > limit_of(materials, &unit, &[]);
        } else if drying.is_some() {
            text = label.clone();
            damp = false;
        } else {
            continue; // a sensor that gave nothing usable: no line rather than a made-up figure
        }
        let note = (u.get("unverified").and_then(Value::as_bool) == Some(true)).then(|| NOT_CHECKED.to_string());
        let spoken = format!(
            "{text}{}{}{}",
            if damp { ", damp" } else { "" },
            drying.as_ref().map(|d| format!(". {d}")).unwrap_or_default(),
            note.as_ref().map(|n| format!(" {n}")).unwrap_or_default()
        );
        out.lines.push(AmsLine { unit: label, text, damp, drying, note, spoken });
    }
    out
}

#[cfg(test)]
mod tests;
