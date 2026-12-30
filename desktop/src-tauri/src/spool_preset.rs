//! A SLICER PRESET FROM A SPOOLMAN SPOOL: the printer's Spoolman spools on its filament card, each with "Make a preset", which
//! asks the hub to make (or refresh) one filament preset in My presets from what Spoolman knows about that spool. The Mac twin
//! of the phone's spool list (hub contract, "A filament preset from a Spoolman spool").
//!
//! THE RULES THIS FILE KEEPS:
//!
//! * **No Spoolman, no list.** The list is drawn only when the hub says the printer has Spoolman (`available: true`) and has
//!   spools. Most customers never will, and an empty "Spoolman" heading would be noise. A hub too old to have the route
//!   (`404` with no sentence) is the same as no Spoolman.
//! * **The button is the hub's offer.** "Make a preset" is shown only when the hub says the spool can have one
//!   (`make_preset.eligible`); otherwise its `why_not` is shown instead. A spool that already has a preset says "Update".
//! * **One write, on one click, to the hub's own presets file.** Nothing is sent to Spoolman or to the printer.
//! * **What came back is shown as the hub said it**: the preset's name, which settings came from the spool, and every note
//!   (including the bed raised to 50 °C).
//!
//! THREAT MODEL: accidents (a button that cannot work, a preset made twice, a note dropped). Not a hub that lies.

use serde::Serialize;
use serde_json::Value;

pub const HEADING: &str = "Spoolman";
pub const BUTTON_MAKE: &str = "Make a preset";
pub const BUTTON_UPDATE: &str = "Update its preset";

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SpoolRow {
    pub id: i64,
    pub title: String,
    pub subtitle: String,
    pub colour: Option<String>,
    /// The button's words, or None when no preset can be made from this spool (then `why_not` says why).
    pub button: Option<String>,
    pub why_not: Option<String>,
    /// "In My presets as ..." when one was made before.
    pub preset_name: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SpoolList {
    pub heading: String,
    pub note: Option<String>,
    pub spools: Vec<SpoolRow>,
}

fn text(v: &Value, k: &str) -> Option<String> {
    v.get(k).and_then(Value::as_str).map(str::trim).filter(|s| !s.is_empty()).map(str::to_string)
}

fn hex(v: &Value, k: &str) -> Option<String> {
    let s = text(v, k)?;
    let s = s.trim_start_matches('#');
    (s.len() == 6 && s.chars().all(|c| c.is_ascii_hexdigit())).then(|| format!("#{}", s.to_uppercase()))
}

/// `GET /v1/printers/{id}/filament/spoolman`. None when there is nothing to show (no Spoolman, or no spools).
pub fn list(v: &Value) -> Option<SpoolList> {
    if !v.get("available").and_then(Value::as_bool).unwrap_or(false) {
        return None;
    }
    let spools: Vec<SpoolRow> = v
        .get("spools")
        .and_then(Value::as_array)?
        .iter()
        .filter_map(|s| {
            let id = s.get("id").and_then(Value::as_i64)?;
            let brand = text(s, "brand");
            let material = text(s, "material");
            let name = text(s, "name");
            let title = [brand.clone(), name.clone().or(material.clone())].into_iter().flatten().collect::<Vec<_>>().join(" ");
            let left = s.get("remaining_g").and_then(Value::as_f64).map(|g| format!("{g:.0} g left"));
            let subtitle = [material, left, Some(format!("spool #{id}")), s.get("archived").and_then(Value::as_bool).filter(|a| *a).map(|_| "archived".to_string())]
                .into_iter()
                .flatten()
                .collect::<Vec<_>>()
                .join(" \u{00B7} ");
            let offer = s.get("make_preset").filter(|m| m.is_object());
            let eligible = offer.and_then(|m| m.get("eligible")).and_then(Value::as_bool).unwrap_or(false);
            let preset_name = offer.and_then(|m| text(m, "preset_name"));
            let has = offer.and_then(|m| m.get("preset_id")).map_or(false, |p| !p.is_null());
            Some(SpoolRow {
                id,
                title: if title.is_empty() { format!("Spool #{id}") } else { title },
                subtitle,
                colour: hex(s, "colour_hex"),
                button: eligible.then(|| if has { BUTTON_UPDATE } else { BUTTON_MAKE }.to_string()),
                why_not: if eligible {
                    None
                } else {
                    // A hub whose presets file is damaged sends no `make_preset` at all: then nothing can be offered, and it says so.
                    Some(offer.and_then(|m| text(m, "why_not")).unwrap_or_else(|| "The hub cannot make a preset from this spool right now.".to_string()))
                },
                preset_name: preset_name.map(|n| format!("In My presets as \u{201C}{n}\u{201D}")),
            })
        })
        .collect();
    (!spools.is_empty()).then(|| SpoolList { heading: HEADING.to_string(), note: text(v, "note"), spools })
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Made {
    pub title: String,
    pub name: String,
    /// "Based on Orca's Generic PLA (the same material)".
    pub based_on: Option<String>,
    /// "Nozzle temperature: 215 (from Spoolman)".
    pub set: Vec<String>,
    pub notes: Vec<String>,
    pub where_text: String,
}

fn value_words(v: &Value) -> String {
    match v {
        Value::String(s) => s.clone(),
        Value::Array(a) => a.iter().map(value_words).collect::<Vec<_>>().join(", "),
        Value::Null => "nothing".to_string(),
        other => other.to_string(),
    }
}

/// `POST /v1/slicer/my-presets/from-spool`'s answer.
pub fn made(v: &Value, printer_name: &str) -> Made {
    let preset = v.get("preset").cloned().unwrap_or(Value::Null);
    let created = v.get("created").and_then(Value::as_bool).unwrap_or(true);
    let name = text(&preset, "name").unwrap_or_else(|| "the new preset".to_string());
    let based_on = v.get("parent").and_then(|p| {
        let n = text(p, "name")?;
        let how = match p.get("matched").and_then(Value::as_str) {
            Some("brand_and_material") => " (same brand and material)",
            Some("generic") => " (a generic profile of the same material)",
            Some("material_only") => " (the same material)",
            _ => "",
        };
        Some(format!("Based on OrcaSlicer's \u{201C}{n}\u{201D}{how}"))
    });
    let set = v
        .get("set")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .map(|s| {
                    let label = text(s, "label").or(text(s, "key")).unwrap_or_default();
                    let from = text(s, "from").map(|f| format!(" (from {f})")).unwrap_or_default();
                    format!("{label}: {}{from}", value_words(s.get("value").unwrap_or(&Value::Null)))
                })
                .collect()
        })
        .unwrap_or_default();
    let notes = v.get("notes").and_then(Value::as_array).map(|a| a.iter().filter_map(|n| n.as_str().map(str::to_string)).collect()).unwrap_or_default();
    let who = if printer_name.is_empty() { "this printer".to_string() } else { printer_name.to_string() };
    Made {
        title: if created { "Preset made" } else { "Preset updated" }.to_string(),
        where_text: format!("It is in My presets for {who}: choose it on the Slice screen under My saved presets."),
        name,
        based_on,
        set,
        notes,
    }
}

#[cfg(test)]
mod tests;
