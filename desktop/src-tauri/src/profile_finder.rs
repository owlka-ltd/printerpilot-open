//! FIND A FILAMENT PROFILE: search every filament profile the installed OrcaSlicer ships (every vendor, not only the printer's
//! own) and import one as a preset in My presets. The Mac twin of the phone's finder (hub contract, "Filament profile finder").
//!
//! THE RULES THIS FILE KEEPS:
//!
//! * **Searching is a read**, of Orca's bundled profile folder on the hub's computer: nothing is fetched online, nothing is
//!   written. It runs when the customer asks (the search button or Enter), never per keystroke.
//! * **A hub without the finder offers no finder**: a missing route (a bare `404`) hides the entry; a `404` with a sentence
//!   (an unknown printer) is that sentence.
//! * **Import is one write, to the hub's own presets file**, from the row's own button. Where the hub says a profile cannot be
//!   imported for this printer (`importable: false`), there is no button and its notes say why.
//! * **What the import did is shown as the hub said it**: what was copied, what was adapted and why (the bed is never under
//!   50 °C), what was kept from the printer's own profile and why, and every note.
//!
//! THREAT MODEL: accidents (a button that cannot work, a search fired on every key, an adaptation not shown). Not a hub that lies.

use serde::Serialize;
use serde_json::Value;

pub const TITLE: &str = "Find a filament profile";
pub const HINT: &str = "Search every filament profile OrcaSlicer ships, from every brand, and add one to My presets.";
pub const LIMIT: u32 = 20;

fn text(v: &Value, k: &str) -> Option<String> {
    v.get(k).and_then(Value::as_str).map(str::trim).filter(|s| !s.is_empty()).map(str::to_string)
}

fn num(v: Option<&Value>) -> Option<f64> {
    v.and_then(Value::as_f64)
}

fn deg(x: f64) -> String {
    format!("{} \u{00B0}C", (x * 10.0).round() / 10.0)
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct HitRow {
    pub name: String,
    /// "Polymaker · PLA · from Polymaker".
    pub subtitle: String,
    pub profile: String,
    pub vendor: Option<String>,
    /// "Nozzle 190–230 °C; 220 °C, first layer 225 °C".
    pub nozzle: Option<String>,
    /// "Bed: Textured PEI Plate 60 °C (first layer 65 °C)" for each plate the profile heats.
    pub bed: Vec<String>,
    /// "Density 1.24 g/cm³, 1.75 mm".
    pub material_facts: Option<String>,
    /// Whether it fits the printer as it is, in words; None without a printer.
    pub fit: Option<String>,
    pub fits: Option<bool>,
    /// False: no Import button (the notes say why).
    pub can_import: bool,
    pub notes: Vec<String>,
    /// "Also shipped by BBL and OrcaFilamentLibrary · 6 variants".
    pub also: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FinderView {
    pub title: String,
    /// "14 found among 1,240 filaments from 63 vendors".
    pub found: String,
    pub note: Option<String>,
    pub results: Vec<HitRow>,
    pub empty: Option<String>,
}

fn hit(h: &Value) -> Option<HitRow> {
    let profile = text(h, "profile")?;
    let name = text(h, "name").unwrap_or_else(|| profile.clone());
    let subtitle = [text(h, "brand"), text(h, "material"), text(h, "vendor_name").or(text(h, "vendor")).map(|v| format!("from {v}"))]
        .into_iter()
        .flatten()
        .collect::<Vec<_>>()
        .join(" \u{00B7} ");
    let nz = h.get("nozzle_c").filter(|n| n.is_object());
    let nozzle = nz.and_then(|n| {
        let range = n.get("range").and_then(Value::as_array).and_then(|r| Some((r.first()?.as_f64()?, r.get(1)?.as_f64()?)));
        let other = num(n.get("other_layers"));
        let first = num(n.get("first_layer"));
        let mut parts = Vec::new();
        if let Some(o) = other {
            parts.push(match first.filter(|f| (f - o).abs() > 0.01) {
                Some(f) => format!("{} (first layer {})", deg(o), deg(f)),
                None => deg(o),
            });
        }
        if let Some((lo, hi)) = range {
            parts.push(format!("range {}\u{2013}{}", (lo * 10.0).round() / 10.0, deg(hi)));
        }
        (!parts.is_empty()).then(|| format!("Nozzle {}", parts.join(", ")))
    });
    let bed = h
        .get("bed_c")
        .and_then(Value::as_object)
        .map(|m| {
            m.iter()
                .filter_map(|(plate, t)| {
                    let other = num(t.get("other_layers"))?;
                    let first = num(t.get("first_layer"));
                    Some(match first.filter(|f| (f - other).abs() > 0.01) {
                        Some(f) => format!("Bed, {plate}: {} (first layer {})", deg(other), deg(f)),
                        None => format!("Bed, {plate}: {}", deg(other)),
                    })
                })
                .collect()
        })
        .unwrap_or_default();
    let material_facts = {
        let d = num(h.get("density_g_cm3")).map(|d| format!("density {d} g/cm\u{00B3}"));
        let di = num(h.get("diameter_mm")).map(|d| format!("{d} mm"));
        let parts: Vec<String> = [d, di].into_iter().flatten().collect();
        (!parts.is_empty()).then(|| {
            let s = parts.join(", ");
            let mut c = s.chars();
            c.next().map(|f| f.to_uppercase().collect::<String>() + c.as_str()).unwrap_or(s)
        })
    };
    let fits = h.get("compatible").and_then(Value::as_bool);
    let also_in: Vec<String> = h.get("also_in").and_then(Value::as_array).map(|a| a.iter().filter_map(|x| x.as_str().map(str::to_string)).collect()).unwrap_or_default();
    let variants = h.get("variants").and_then(Value::as_i64).filter(|n| *n > 1);
    let also = [
        (!also_in.is_empty()).then(|| format!("Also shipped by {}", also_in.join(", "))),
        variants.map(|n| format!("{n} variants")),
    ]
    .into_iter()
    .flatten()
    .collect::<Vec<_>>();
    Some(HitRow {
        name,
        subtitle,
        vendor: text(h, "vendor"),
        nozzle,
        bed,
        material_facts,
        fit: fits.map(|f| {
            if f {
                "Fits this printer as it is.".to_string()
            } else {
                "Made for other printers: importing adapts it to this one.".to_string()
            }
        }),
        fits,
        can_import: h.get("importable").and_then(Value::as_bool) != Some(false),
        notes: h.get("notes").and_then(Value::as_array).map(|a| a.iter().filter_map(|x| x.as_str().map(str::to_string)).collect()).unwrap_or_default(),
        also: (!also.is_empty()).then(|| also.join(" \u{00B7} ")),
        profile,
    })
}

/// `GET /v1/slicer/filament-profiles/search`, as the finder shows it.
pub fn search_view(v: &Value) -> FinderView {
    let results: Vec<HitRow> = v.get("results").and_then(Value::as_array).map(|a| a.iter().filter_map(hit).collect()).unwrap_or_default();
    let total = v.get("total").and_then(Value::as_i64).unwrap_or(results.len() as i64);
    let s = v.get("searched");
    let among = match (s.and_then(|s| s.get("filaments")).and_then(Value::as_i64), s.and_then(|s| s.get("vendors")).and_then(Value::as_i64)) {
        (Some(f), Some(vd)) => format!(" among {f} filaments from {vd} vendors"),
        (Some(f), None) => format!(" among {f} filaments"),
        _ => String::new(),
    };
    let shown = if (results.len() as i64) < total { format!(", the best {} shown", results.len()) } else { String::new() };
    FinderView {
        title: TITLE.to_string(),
        found: format!("{total} found{among}{shown}"),
        note: text(v, "note"),
        empty: results.is_empty().then(|| {
            format!("Nothing matches \u{201C}{}\u{201D}. Try fewer words, or the brand alone.", v.get("query").and_then(Value::as_str).unwrap_or(""))
        }),
        results,
    }
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Imported {
    pub title: String,
    pub name: String,
    pub based_on: Option<String>,
    pub copied: Vec<String>,
    pub adapted: Vec<String>,
    pub kept: Vec<String>,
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

fn lines(v: Option<&Value>, with_why: bool) -> Vec<String> {
    v.and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .map(|c| {
                    let label = text(c, "label").or(text(c, "key")).unwrap_or_default();
                    let mut l = format!("{label}: {}", value_words(c.get("value").unwrap_or(&Value::Null)));
                    if with_why {
                        if let Some(w) = text(c, "why") {
                            l.push_str(&format!(" ({w})"));
                        }
                    }
                    l
                })
                .collect()
        })
        .unwrap_or_default()
}

/// `POST /v1/slicer/my-presets/from-profile`'s answer.
pub fn imported(v: &Value, printer_name: &str) -> Imported {
    let preset = v.get("preset").cloned().unwrap_or(Value::Null);
    let created = v.get("created").and_then(Value::as_bool).unwrap_or(true);
    let based_on = v.get("parent").and_then(|p| {
        let n = text(p, "name")?;
        Some(match p.get("matched").and_then(Value::as_str) {
            Some("as_is") => "It fits this printer as it is, so it was imported unchanged apart from any bed under 50 \u{00B0}C.".to_string(),
            Some("brand_and_material") => format!("Built on OrcaSlicer\u{2019}s \u{201C}{n}\u{201D} for this printer (same brand and material)."),
            Some("generic") => format!("Built on OrcaSlicer\u{2019}s \u{201C}{n}\u{201D} for this printer (a generic profile of the same material)."),
            _ => format!("Built on OrcaSlicer\u{2019}s \u{201C}{n}\u{201D} for this printer (the same material)."),
        })
    });
    let who = if printer_name.is_empty() { "this printer" } else { printer_name };
    Imported {
        title: if created { "Added to My presets" } else { "Preset updated" }.to_string(),
        name: text(&preset, "name").unwrap_or_else(|| "the new preset".to_string()),
        based_on,
        copied: lines(v.get("copied"), false),
        adapted: lines(v.get("adapted"), true),
        kept: lines(v.get("kept"), true),
        notes: v.get("notes").and_then(Value::as_array).map(|a| a.iter().filter_map(|n| n.as_str().map(str::to_string)).collect()).unwrap_or_default(),
        where_text: format!("It is in My presets for {who}: choose it under My saved presets."),
    }
}

#[cfg(test)]
mod tests;
