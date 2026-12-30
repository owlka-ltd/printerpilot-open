//! WHICH ORCASLICER, AND THE 2.5 PREVIEW: the slice screen's version warning, the OrcaSlicer 2.5 preview's settings list, and
//! "Compare with 2.5". The Mac twin of the phone's version banner, preview list and compare card (hub contract, "Slicer":
//! `orca_version_check`, "The OrcaSlicer preview, behind a flag").
//!
//! THE RULES THIS FILE KEEPS:
//!
//! * **The version check is the hub's sentence.** `matches: false` turns Slice off and shows the hub's `message` and `fix`
//!   word for word, before the customer presses anything: the hub would refuse the slice anyway (`409`), and a button that can
//!   only fail is worse than one that says why it is off. `matches: null` (the version could not be read) is a quiet note and
//!   refuses nothing, as the hub refuses nothing. `matches: true`, or a hub too old to say, shows nothing at all.
//! * **The preview is shown only when the hub says it is on** (`orca_preview.on`). A hub without the flag, or with it off,
//!   gets no row, no screen and no button: nothing here asks a hub for a preview it does not offer.
//! * **The preview list is labelled a preview, every time.** The hub's own message says PrinterPilot does not use it for
//!   normal slicing; it is the first line of the screen.
//! * **Comparing slices twice and touches no printer.** It starts from the "Compare with 2.5" click only, with the same body a
//!   slice would send; the summary is the hub's own figures and sentences.
//!
//! THREAT MODEL: accidents (a Slice button left on against a refusing hub, a preview list read as the real one, a compare
//! fired on load). Not a hub that lies.

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::jobs::duration;

// ------------------------------------------------------------------------------------- the wire

#[derive(Debug, Clone, Default, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
pub(crate) struct WireCheck {
    #[serde(default)]
    installed: Option<String>,
    #[serde(default)]
    settings_for: Option<String>,
    /// true, false, or null (could not tell). Absent is read as null.
    #[serde(default)]
    matches: Option<bool>,
    #[serde(default)]
    message: String,
    #[serde(default)]
    fix: String,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WirePreview {
    #[serde(default)]
    on: bool,
    #[serde(default)]
    settings_for: Option<String>,
    #[serde(default)]
    profiles_note: Option<String>,
    #[serde(default)]
    message: Option<String>,
    #[serde(default)]
    orca_version_check: Option<WireCheck>,
    #[serde(default)]
    differences: WireDifferences,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireDifferences {
    #[serde(default)]
    new: Vec<String>,
    #[serde(default)]
    removed: Vec<String>,
    #[serde(default)]
    changed_type: std::collections::BTreeMap<String, Vec<String>>,
}

#[derive(Debug, Default, Deserialize)]
struct WireChoice {
    #[serde(default)]
    version: Option<String>,
}

#[derive(Debug, Default, Deserialize)]
struct WireVersion {
    #[serde(default)]
    orca_version_check: Option<WireCheck>,
    #[serde(default)]
    orca_preview: Option<WirePreview>,
    /// Whether this hub can slice a mixed colour (hub). Absent from an older hub: see `mixing_of`.
    #[serde(default)]
    can_mix: Option<bool>,
    #[serde(default)]
    can_mix_reason: Option<String>,
    #[serde(default)]
    can_mix_fix: Option<String>,
    /// Which slicer mixes for the printer asked about (`?printer=<id>`, hub): "orcaslicer" or "bambu_studio" (the H3C).
    /// Absent from an older hub, which only ever answered for OrcaSlicer.
    #[serde(default)]
    mix_engine: Option<String>,
    #[serde(default)]
    orca_choice: Option<WireChoice>,
    /// Whether this hub can slice the file on a second OrcaSlicer and compare (hub). Absent from an older hub: then no
    /// Compare row is shown at all.
    #[serde(default)]
    can_compare: Option<bool>,
    #[serde(default)]
    can_compare_reason: Option<String>,
    #[serde(default)]
    can_compare_fix: Option<String>,
    /// "2.4.2": the OTHER OrcaSlicer. Null for a printer only Bambu Studio slices.
    #[serde(default)]
    compare_with: Option<String>,
    /// Said BEFORE the click when the other OrcaSlicer must borrow this printer's presets (hub).
    #[serde(default)]
    compare_note: Option<String>,
    /// "OrcaSlicer 2.4.2".
    #[serde(default)]
    compare_name: Option<String>,
    /// The hub's version of the OrcaSlicer it slices with now, for the hint.
    #[serde(default)]
    orca_version: Option<String>,
}

// ------------------------------------------------------------------------------------- the version, and whether the preview is on

pub const MISMATCH_TITLE: &str = "OrcaSlicer is not the version PrinterPilot's settings are for";
pub const UNKNOWN_TITLE: &str = "PrinterPilot could not check which OrcaSlicer is installed";
pub const PREVIEW_ROW_TITLE: &str = "OrcaSlicer 2.5 preview";
pub const PREVIEW_ROW_HINT: &str = "See the 2.5 settings list, or slice this file with both versions and compare. Normal slicing is not affected.";

/// The note above the Slice button about which OrcaSlicer is installed. `blocks` turns Slice off.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct VersionNote {
    pub blocks: bool,
    pub title: String,
    pub message: String,
    pub fix: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PreviewRow {
    pub title: String,
    pub hint: String,
    /// "OrcaSlicer 2.5.0-beta".
    pub version: Option<String>,
    /// The preview app is not the version of the preview list (or could not be read): the hub's sentence. Comparing is refused
    /// while it does not match.
    pub problem: Option<VersionNote>,
}

/// Whether "Mix a colour" is offered. It follows the hub's `can_mix`, NOT the 2.5 preview: the preview was retired
/// when 2.5.1 became the normal slicer, and gating on it hid mixing although the hub still slices a mix.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Mixing {
    pub available: bool,
    /// While not available: the hub's plain-English reason, shown on the row instead of hiding it.
    pub reason: Option<String>,
    pub fix: Option<String>,
    /// The hub's `mix_engine` for the printer asked about: "bambu_studio" on a printer Bambu Studio slices (the H3C), whose
    /// mixing does not depend on which OrcaSlicer is installed. None from a hub that did not say.
    pub engine: Option<String>,
}

/// The hub's word for a printer Bambu Studio mixes for (the H3C).
pub const BAMBU_STUDIO: &str = "bambu_studio";

/// The "Compare settings" row: slice this file on the two installed OrcaSlicers and list what came out different. Shown (on or
/// off, with the hub's reason) whenever the hub says `can_compare`; absent from an older hub.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CompareOffer {
    /// "Compare with OrcaSlicer 2.4.2".
    pub title: String,
    pub hint: String,
    pub enabled: bool,
    pub reason: Option<String>,
    pub fix: Option<String>,
    /// The hub's `compare_note`: shown under the row before the click.
    pub note: Option<String>,
}

pub const COMPARE_UNAVAILABLE: &str = "This hub cannot compare OrcaSlicer versions at the moment. Normal slicing is not affected.";

fn compare_offer_of(w: &WireVersion) -> Option<CompareOffer> {
    let can = w.can_compare?;
    let name = w.compare_name.as_deref().and_then(some_text).or_else(|| w.compare_with.as_deref().and_then(some_text).map(|v| format!("OrcaSlicer {v}")));
    let title = match &name {
        Some(n) => format!("Compare with {n}"),
        None => "Compare settings".to_string(),
    };
    let current = w.orca_choice.as_ref().and_then(|c| c.version.as_deref()).and_then(some_text).or_else(|| w.orca_version.as_deref().and_then(some_text));
    let first = match current {
        Some(v) => format!("Slices this file on OrcaSlicer {v} and on "),
        None => "Slices this file on the OrcaSlicer PrinterPilot uses and on ".to_string(),
    };
    let hint = format!("{first}{}, then lists the settings and figures that came out different. Nothing is sent to a printer.", name.as_deref().unwrap_or("the other installed OrcaSlicer"));
    Some(CompareOffer {
        title,
        hint,
        enabled: can,
        reason: (!can).then(|| w.can_compare_reason.as_deref().and_then(some_text).unwrap_or_else(|| COMPARE_UNAVAILABLE.to_string())),
        fix: if can { None } else { w.can_compare_fix.as_deref().and_then(some_text) },
        note: w.compare_note.as_deref().and_then(some_text),
    })
}

pub const MIX_UNAVAILABLE: &str = "This hub cannot mix colours at the moment. Normal slicing is not affected.";

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct OrcaStatus {
    /// None when the installed OrcaSlicer matches, or the hub is too old to say: nothing is shown.
    pub version: Option<VersionNote>,
    /// None unless the hub says the 2.5 preview is switched on.
    pub preview: Option<PreviewRow>,
    /// None only when the hub does not say (too old, or no answer): then nothing about mixing is shown.
    pub mixing: Option<Mixing>,
    /// None when the hub does not send `can_compare` (an older hub): no Compare row.
    pub compare: Option<CompareOffer>,
}

impl OrcaStatus {
    pub fn nothing() -> OrcaStatus {
        OrcaStatus { version: None, preview: None, mixing: None, compare: None }
    }
}

/// `can_mix` as the hub says it; from a hub older than the key, a hub that slices with OrcaSlicer 2.5 (`orca_choice`) or has
/// the old preview on can mix; anything else says nothing.
fn mixing_of(w: &WireVersion) -> Option<Mixing> {
    let can = w.can_mix.or_else(|| {
        let on_25 = w.orca_choice.as_ref().and_then(|c| c.version.as_deref()).map_or(false, |v| v.starts_with("2.5"));
        let preview_on = w.orca_preview.as_ref().map_or(false, |p| p.on);
        (on_25 || preview_on).then_some(true)
    })?;
    let engine = w.mix_engine.as_deref().and_then(some_text);
    Some(if can {
        Mixing { available: true, reason: None, fix: None, engine }
    } else {
        Mixing {
            available: false,
            reason: Some(w.can_mix_reason.as_deref().and_then(some_text).unwrap_or_else(|| MIX_UNAVAILABLE.to_string())),
            fix: w.can_mix_fix.as_deref().and_then(some_text),
            engine,
        }
    })
}

fn some_text(s: &str) -> Option<String> {
    let t = s.trim();
    (!t.is_empty()).then(|| t.to_string())
}

/// The note for one `orca_version_check`, or None when there is nothing to say.
pub(crate) fn note_of(c: &WireCheck) -> Option<VersionNote> {
    match c.matches {
        Some(true) => None,
        Some(false) => Some(VersionNote {
            blocks: true,
            title: MISMATCH_TITLE.to_string(),
            // The hub's sentence names both versions; only when it sent none is one put together from its two fields.
            message: some_text(&c.message).unwrap_or_else(|| {
                format!(
                    "This computer has OrcaSlicer {} installed, but PrinterPilot's settings list is for OrcaSlicer {}, so nothing will slice until they match.",
                    c.installed.as_deref().unwrap_or("of another version"),
                    c.settings_for.as_deref().unwrap_or("another version")
                )
            }),
            fix: some_text(&c.fix),
        }),
        None => Some(VersionNote {
            blocks: false,
            title: UNKNOWN_TITLE.to_string(),
            message: some_text(&c.message).unwrap_or_else(|| "Slicing is not held up for this.".to_string()),
            fix: some_text(&c.fix),
        }),
    }
}

/// `GET /v1/slicer/version` (with `?printer=<id>` when a printer is chosen: then `can_mix` is THAT printer's), as the slice
/// screen shows it.
pub fn status(v: &Value) -> OrcaStatus {
    let Ok(w) = serde_json::from_value::<WireVersion>(v.clone()) else {
        return OrcaStatus::nothing();
    };
    let mixing = mixing_of(&w);
    OrcaStatus {
        mixing,
        compare: compare_offer_of(&w),
        version: w.orca_version_check.as_ref().and_then(note_of),
        preview: w.orca_preview.filter(|p| p.on).map(|p| PreviewRow {
            title: PREVIEW_ROW_TITLE.to_string(),
            hint: PREVIEW_ROW_HINT.to_string(),
            problem: p.orca_version_check.as_ref().and_then(note_of),
            version: p.settings_for.map(|s| format!("OrcaSlicer {s}")),
        }),
    }
}

// ------------------------------------------------------------------------------------- the 2.5 settings list

/// How many rows the list draws at once. Searching narrows it; nothing is hidden that a search cannot find.
pub const MAX_ROWS: usize = 300;
pub const PREVIEW_TITLE: &str = "OrcaSlicer 2.5 settings (preview)";

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Filter {
    All,
    New,
    Changed,
    Removed,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SettingRow {
    pub key: String,
    pub label: String,
    /// "new", "changed", "removed" or "same": the highlight.
    pub kind: &'static str,
    /// "New in 2.5", "Now a list of values (was one value)", "Not in 2.5": None for a setting that is the same.
    pub badge: Option<String>,
    pub category: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PreviewList {
    pub title: String,
    /// The hub's own "This is the settings list for the preview..." sentence.
    pub message: String,
    pub note: Option<String>,
    /// "1,000 settings: 143 new, 45 changed, 1 removed".
    pub counts: String,
    pub version: Option<VersionNote>,
    pub rows: Vec<SettingRow>,
    /// "Showing 300 of 1,000. Search to find the rest." when the list was cut.
    pub shown: Option<String>,
    pub empty: Option<String>,
}

fn thousands(n: usize) -> String {
    let s = n.to_string();
    let mut out = String::new();
    for (i, c) in s.chars().enumerate() {
        if i > 0 && (s.len() - i) % 3 == 0 {
            out.push(',');
        }
        out.push(c);
    }
    out
}

/// Orca's type names in words, short enough for a badge: `coFloat` is one value, `coFloats` (and `coFloatsOrPercents`) a list
/// of them, one per filament or extruder.
fn type_words(t: &str) -> &'static str {
    let base = t.trim_start_matches("co");
    let head = base.split("Or").next().unwrap_or(base);
    let many = head.ends_with('s') && !head.ends_with("ss");
    match (many, base) {
        (true, _) => "a list",
        (false, "Bool") => "on or off",
        (false, "Enum") => "a choice",
        (false, "String") => "text",
        _ => "one value",
    }
}

/// The preview's settings list, searched (`query` matches a setting's name or key) and filtered.
pub fn preview_list(schema: &Value, query: &str, filter: Filter) -> Result<PreviewList, String> {
    let preview: WirePreview = schema
        .get("preview")
        .cloned()
        .map(serde_json::from_value)
        .transpose()
        .map_err(|_| "The hub's preview settings list could not be read. Try again in a moment.".to_string())?
        .unwrap_or_default();
    let keys = schema.get("keys").and_then(Value::as_object).ok_or("The hub's preview settings list has no settings in it.")?;
    let d = &preview.differences;
    let q = query.trim().to_lowercase();
    let matches = |key: &str, label: &str| q.is_empty() || key.to_lowercase().contains(&q) || label.to_lowercase().contains(&q);
    let mut rows: Vec<SettingRow> = Vec::new();
    if filter != Filter::Removed {
        let mut all: Vec<(&String, &Value)> = keys.iter().collect();
        all.sort_by(|a, b| a.0.cmp(b.0));
        for (key, spec) in all {
            let label = spec.get("label").and_then(Value::as_str).filter(|l| !l.is_empty()).unwrap_or(key).to_string();
            let (kind, badge) = if d.new.contains(key) {
                ("new", Some("New in 2.5".to_string()))
            } else if let Some(pair) = d.changed_type.get(key) {
                let words = match (pair.first(), pair.get(1)) {
                    (Some(a), Some(b)) => format!("Changed: now {} (was {})", type_words(b), type_words(a)),
                    _ => "Changed in 2.5".to_string(),
                };
                ("changed", Some(words))
            } else {
                ("same", None)
            };
            let keep = match filter {
                Filter::All => true,
                Filter::New => kind == "new",
                Filter::Changed => kind == "changed",
                Filter::Removed => false,
            };
            if keep && matches(key, &label) {
                rows.push(SettingRow {
                    key: key.clone(),
                    label,
                    kind,
                    badge,
                    category: spec.get("category").and_then(Value::as_str).map(str::to_string),
                });
            }
        }
    }
    if matches!(filter, Filter::All | Filter::Removed) {
        for key in d.removed.iter().filter(|k| matches(k, k)) {
            rows.push(SettingRow { key: key.clone(), label: key.clone(), kind: "removed", badge: Some("Not in 2.5".to_string()), category: None });
        }
    }
    // What changed first, so the reason for looking is at the top.
    let rank = |k: &str| match k {
        "new" => 0,
        "changed" => 1,
        "removed" => 2,
        _ => 3,
    };
    rows.sort_by_key(|r| rank(r.kind));
    let total = rows.len();
    let shown = (total > MAX_ROWS).then(|| format!("Showing {} of {}. Search to find the rest.", thousands(MAX_ROWS), thousands(total)));
    rows.truncate(MAX_ROWS);
    Ok(PreviewList {
        title: PREVIEW_TITLE.to_string(),
        message: preview
            .message
            .clone()
            .filter(|m| !m.trim().is_empty())
            .unwrap_or_else(|| "This is the OrcaSlicer 2.5 preview's settings list. PrinterPilot does not use it for normal slicing.".to_string()),
        note: preview.profiles_note.clone().filter(|n| !n.trim().is_empty()),
        counts: format!(
            "{} settings: {} new, {} changed, {} removed",
            thousands(keys.len()),
            d.new.len(),
            d.changed_type.len(),
            d.removed.len()
        ),
        version: schema.get("orca_version_check").and_then(|c| serde_json::from_value::<WireCheck>(c.clone()).ok()).as_ref().and_then(note_of),
        empty: (total == 0).then(|| if q.is_empty() { "Nothing in this part of the list.".to_string() } else { format!("No setting matches \u{201C}{}\u{201D}.", query.trim()) }),
        rows,
        shown,
    })
}

// ------------------------------------------------------------------------------------- compare with 2.5

pub const COMPARE_RUNNING: &str = "Slicing with both versions";
/// Used only when the summary names no versions; a finished card is titled from the two versions it compared.
pub const COMPARE_DONE: &str = "Two OrcaSlicer versions, side by side";
pub const COMPARE_FAILED: &str = "The comparison did not finish";
pub const COMPARE_NOTE: &str = "Your Mac slices the file twice, once with each version. Nothing is sent to a printer, and normal slicing is not changed.";

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CompareRow {
    pub id: String,
    pub label: String,
    pub normal: String,
    pub preview: String,
    /// "+4m (3%)": None when the two are the same.
    pub change: Option<String>,
    pub same: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SettingChange {
    pub label: String,
    pub normal: String,
    pub preview: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CompareView {
    /// "running", "done" or "failed".
    pub state: String,
    pub title: String,
    pub message: Option<String>,
    /// "OrcaSlicer 2.4.2" / "OrcaSlicer 2.5.0-beta", the column heads.
    pub normal_title: String,
    pub preview_title: String,
    pub rows: Vec<CompareRow>,
    /// The hub's plain-English summary, verbatim.
    pub sentences: Vec<String>,
    pub settings: Vec<SettingChange>,
    /// "12 settings differ; 143 exist only in 2.5."
    pub settings_count: Option<String>,
    pub note: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CompareStarted {
    pub compare_id: String,
    pub view: CompareView,
}

/// One figure in words, by what it measures.
fn figure(id: &str, v: &Value) -> String {
    match v {
        Value::Null => "Unknown".to_string(),
        Value::Number(n) => {
            let x = n.as_f64().unwrap_or(0.0);
            match id {
                "print_time_s" => duration(x),
                "filament_g" => format!("{x:.1} g"),
                id if id.ends_with("_c") => format!("{} \u{00B0}C", (x * 10.0).round() / 10.0),
                _ => {
                    if x.fract() == 0.0 {
                        format!("{}", x as i64)
                    } else {
                        format!("{x:.2}")
                    }
                }
            }
        }
        Value::Array(a) => a.iter().map(|x| figure("", x)).collect::<Vec<_>>().join(", "),
        Value::String(s) => s.clone(),
        Value::Bool(b) => if *b { "Yes" } else { "No" }.to_string(),
        Value::Object(_) => v.to_string(),
    }
}

fn change_text(id: &str, f: &Value) -> Option<String> {
    let c = f.get("change")?;
    let pct = f.get("change_pct").and_then(Value::as_f64);
    let n = c.as_f64()?;
    let sign = if n > 0.0 { "+" } else if n < 0.0 { "\u{2212}" } else { "" };
    let mag = figure(id, &Value::from(n.abs()));
    Some(match pct {
        Some(p) => format!("{sign}{mag} ({}{:.0}%)", if p > 0.0 { "+" } else if p < 0.0 { "\u{2212}" } else { "" }, p.abs()),
        None => format!("{sign}{mag}"),
    })
}

const FIGURES: [(&str, &str); 8] = [
    ("print_time_s", "Print time"),
    ("filament_g", "Filament"),
    ("tool_changes", "Tool changes"),
    ("tools_used", "Heads used"),
    ("layers", "Layers"),
    ("bed_first_layer_c", "Bed, first layer"),
    ("bed_other_layers_c", "Bed, other layers"),
    ("nozzle_first_c", "Nozzle, first layer"),
];

/// A column head from `normal_orca` / `preview_orca`: a version string, or the figure shape `{normal, preview, ...}` whose `side`
/// is read.
fn version_title(f: Option<&Value>, side: &str, fallback: &str) -> String {
    let v = f.and_then(|x| x.as_str().or_else(|| x.get(side).and_then(Value::as_str)));
    match v {
        Some(v) if !v.trim().is_empty() => format!("OrcaSlicer {}", v.trim().trim_start_matches('v')),
        _ => fallback.to_string(),
    }
}

/// `GET /v1/slicer/compare/{id}` (or the `202` that started it), as the compare card shows it.
pub fn compare_view(v: &Value) -> CompareView {
    let state = v.get("state").and_then(Value::as_str).unwrap_or("running").to_string();
    let message = v.get("message").and_then(Value::as_str).map(str::to_string).filter(|m| !m.trim().is_empty());
    let note = v.get("profiles_note").and_then(Value::as_str).map(str::to_string).filter(|m| !m.trim().is_empty());
    let summary = v.get("summary").filter(|s| s.is_object());
    let normal_title = version_title(summary.and_then(|s| s.get("normal_orca")), "normal", "OrcaSlicer now");
    let preview_title = version_title(summary.and_then(|s| s.get("preview_orca")), "preview", "OrcaSlicer 2.5 preview");
    let mut rows = Vec::new();
    let mut sentences = Vec::new();
    let mut settings = Vec::new();
    let mut settings_count = None;
    if let Some(s) = summary {
        for (id, label) in FIGURES {
            let Some(f) = s.get(id).filter(|f| f.is_object()) else { continue };
            let same = f.get("same").and_then(Value::as_bool).unwrap_or(false);
            rows.push(CompareRow {
                id: id.to_string(),
                label: label.to_string(),
                normal: figure(id, f.get("normal").unwrap_or(&Value::Null)),
                preview: figure(id, f.get("preview").unwrap_or(&Value::Null)),
                change: if same { None } else { change_text(id, f) },
                same,
            });
        }
        if let Some(per) = s.get("grams_per_filament").and_then(Value::as_array) {
            for (i, f) in per.iter().enumerate() {
                let same = f.get("same").and_then(Value::as_bool).unwrap_or(false);
                rows.push(CompareRow {
                    id: format!("filament_{}", i + 1),
                    label: format!("Filament {}", i + 1),
                    normal: figure("filament_g", f.get("normal").unwrap_or(&Value::Null)),
                    preview: figure("filament_g", f.get("preview").unwrap_or(&Value::Null)),
                    change: if same { None } else { change_text("filament_g", f) },
                    same,
                });
            }
        }
        sentences = s.get("sentences").and_then(Value::as_array).map(|a| a.iter().filter_map(|x| x.as_str().map(str::to_string)).collect()).unwrap_or_default();
        if let Some(st) = s.get("settings") {
            settings = st
                .get("changed")
                .and_then(Value::as_array)
                .map(|a| {
                    a.iter()
                        .map(|c| SettingChange {
                            label: c.get("label").and_then(Value::as_str).or(c.get("key").and_then(Value::as_str)).unwrap_or("").to_string(),
                            normal: figure("", c.get("normal").unwrap_or(&Value::Null)),
                            preview: figure("", c.get("preview").unwrap_or(&Value::Null)),
                        })
                        .collect()
                })
                .unwrap_or_default();
            let len = |k: &str| st.get(k).and_then(Value::as_array).map_or(0, Vec::len);
            settings_count = Some(format!(
                "{} setting{} differ{}; {} exist only in the second version; {} only in the first.",
                settings.len(),
                if settings.len() == 1 { "" } else { "s" },
                if settings.len() == 1 { "s" } else { "" },
                len("only_in_preview"),
                len("only_in_normal")
            ));
        }
    }
    let done_title = match (summary.and_then(|s| s.get("normal_orca")), summary.and_then(|s| s.get("preview_orca"))) {
        (Some(_), Some(_)) if normal_title.starts_with("OrcaSlicer ") && preview_title.starts_with("OrcaSlicer ") && !preview_title.contains("preview") => {
            format!("{} and {}, side by side", normal_title, preview_title.trim_start_matches("OrcaSlicer "))
        }
        _ => COMPARE_DONE.to_string(),
    };
    CompareView {
        title: match state.as_str() {
            "done" => done_title,
            "failed" => COMPARE_FAILED.to_string(),
            _ => COMPARE_RUNNING.to_string(),
        },
        state,
        message,
        normal_title,
        preview_title,
        rows,
        sentences,
        settings,
        settings_count,
        note,
    }
}

#[cfg(test)]
mod tests;
