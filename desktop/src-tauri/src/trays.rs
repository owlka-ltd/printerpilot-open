//! WHICH TRAY PRINTS WHICH COLOUR, on a printer whose start needs a tray mapping (the Bambu Lab H3C). The Mac mirror of the iPhone's
//! tray-mode colour picker and of the Slice screen's "Trays" section.
//!
//! | Route | Used for |
//! | --- | --- |
//! | `GET /v1/queue/{entry}/tools?printer=<id>` | before a queue start: the colours the job was sliced with, the trays loaded now, and per tray `colour_band`, `type_ok`, `tool_ok` (hub `drivers/bambu.py` `tools_view`) |
//! | `GET /v1/printers/{id}/trays` | labels only ("AMS 1, slot 3", remaining %), and the Slice screen's tray choices (hub `bambu_mapping.loaded_trays`) |
//! | `POST /v1/queue/{entry}/start` | the mapped start: `mapping_confirmed`, `trays {"<filament>": slot}`, `allow_colour_mismatch` (`hub::queue_start_body_mapped`) |
//!
//! Rust decodes and labels; which tray may be chosen, the colour-mismatch question and the `trays` map are worked out in
//! the window (`desktop/src/trayPick.ts`), because they change with every click and the hub checks all of it again anyway.
//!
//! THREAT MODEL: accidents (a colour sent to the wrong tray, a row dropped so every answer after it moves). The hub
//! re-checks every pairing before anything reaches the printer.

use serde::Serialize;
use serde_json::Value;

/// The hub's word for this kind of mapping. Anything else is the ordinary start.
pub const BAMBU_TRAYS: &str = "bambu_trays";

fn opt_str(v: &Value, k: &str) -> Option<String> {
    v.get(k).and_then(Value::as_str).map(str::trim).filter(|s| !s.is_empty()).map(str::to_string)
}
fn opt_bool(v: &Value, k: &str) -> Option<bool> {
    v.get(k).and_then(Value::as_bool)
}
fn opt_int(v: &Value, k: &str) -> Option<i64> {
    v.get(k).and_then(Value::as_i64)
}

/// Every entry or nothing, as `start.rs` decodes `files/tools`: a dropped row would move every answer after it.
fn all_or_none<T>(v: &Value, k: &str, one: impl Fn(&Value) -> Option<T>) -> Vec<T> {
    let Some(a) = v.get(k).and_then(Value::as_array) else { return Vec::new() };
    let out: Vec<T> = a.iter().filter_map(&one).collect();
    if out.len() == a.len() { out } else { Vec::new() }
}

// ------------------------------------------------------------------------------------- GET /v1/printers/{id}/trays

/// One loaded tray (`bambu_mapping.loaded_trays`).
#[derive(Debug, Clone, PartialEq, Default, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Tray {
    /// The hub's number for the tray: what `trays` names, in a start and in a slice.
    pub slot: i64,
    pub ams_id: Option<i64>,
    pub slot_id: Option<i64>,
    pub ams_kind: Option<String>,
    /// Bambu's `ams_mapping` number; None = the printer did not say what kind of AMS this is, so it cannot be addressed.
    pub mapping_id: Option<i64>,
    /// 0-based PrintTool this tray feeds, when known.
    pub tool: Option<i64>,
    #[serde(rename = "type")]
    pub kind: Option<String>,
    pub name: Option<String>,
    pub colour_hex: Option<String>,
    pub filament_id: Option<String>,
    pub remaining_pct: Option<i64>,
    /// The hub's own name for the tray ("AMS 1, slot 5"), when it sends one. Preferred over working it out here: the
    /// H3C reports its AMS 3H rack as `ams_id` 32, which `ams_id + 1` would show as "AMS 33".
    pub label: Option<String>,
}

/// The trays the hub listed. A row with no slot cannot be named in a start, so it is skipped (labels only: a missing
/// one falls back to "Tray N").
pub fn trays_of(v: &Value) -> Vec<Tray> {
    let rows = v.get("trays").and_then(Value::as_array).cloned().unwrap_or_default();
    rows.iter()
        .filter_map(|t| {
            Some(Tray {
                slot: opt_int(t, "slot")?,
                ams_id: opt_int(t, "ams_id"),
                slot_id: opt_int(t, "slot_id"),
                ams_kind: opt_str(t, "ams_kind"),
                mapping_id: opt_int(t, "mapping_id"),
                tool: opt_int(t, "tool"),
                kind: opt_str(t, "type"),
                name: opt_str(t, "name"),
                colour_hex: opt_str(t, "colour_hex"),
                filament_id: opt_str(t, "filament_id"),
                remaining_pct: opt_int(t, "remaining_pct").filter(|p| (0..=100).contains(p)),
                label: opt_str(t, "label").filter(|l| !l.trim().is_empty()),
            })
        })
        .collect()
}

/// The hub's `label` when it sends one; else "AMS 1, slot 3" (the printer's own numbering is 0-based on the wire and
/// 1-based on its screen); "Tray 5" when the hub did not say which unit and slot.
pub fn tray_label(slot: i64, tray: Option<&Tray>) -> String {
    if let Some(l) = tray.and_then(|t| t.label.clone()) {
        return l;
    }
    match tray.and_then(|t| Some((t.ams_id?, t.slot_id?))) {
        Some((a, s)) => format!("AMS {}, slot {}", a + 1, s + 1),
        None => format!("Tray {slot}"),
    }
}

/// One tray as a choice the Slice screen (and the queue picker) draws.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TrayChoice {
    pub slot: i64,
    /// "AMS 1, slot 3" or "Tray 3".
    pub label: String,
    pub colour_hex: Option<String>,
    /// The reel's name, else its material.
    pub material: Option<String>,
    #[serde(rename = "type")]
    pub kind: Option<String>,
    /// 0-based; the window writes "PrintTool N" (tool + 1).
    pub tool: Option<i64>,
    pub remaining_pct: Option<i64>,
    /// False when the printer did not say what kind of AMS the tray is in: the hub cannot address it.
    pub addressable: bool,
}

pub fn choices_of(trays: &[Tray]) -> Vec<TrayChoice> {
    trays
        .iter()
        .map(|t| TrayChoice {
            slot: t.slot,
            label: tray_label(t.slot, Some(t)),
            colour_hex: t.colour_hex.clone(),
            material: t.name.clone().or_else(|| t.kind.clone()),
            kind: t.kind.clone(),
            tool: t.tool,
            remaining_pct: t.remaining_pct,
            addressable: t.mapping_id.is_some(),
        })
        .collect()
}

/// The Slice screen's answer: the trays, or one line saying why there are none to pick from.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TraysView {
    pub trays: Vec<TrayChoice>,
    pub problem: Option<String>,
}

pub const TRAYS_UNREAD: &str = "The hub could not read which trays are loaded on this printer, so it cannot slice for them yet.";
pub const NO_TRAYS: &str = "The printer reports no loaded trays. Load a reel in the AMS, then try again.";

pub fn trays_view(v: Result<&Value, String>) -> TraysView {
    match v {
        Err(e) => TraysView { trays: Vec::new(), problem: Some(format!("{TRAYS_UNREAD} ({e})")) },
        Ok(v) => {
            let trays = choices_of(&trays_of(v));
            let problem = trays.is_empty().then(|| NO_TRAYS.to_string());
            TraysView { trays, problem }
        }
    }
}

// ------------------------------------------------------------------------------------- GET /v1/queue/{id}/tools

/// One loaded tray as `queue/{id}/tools` lists it (`heads[]`, `head` = tray slot).
#[derive(Debug, Clone, PartialEq, Default)]
pub struct TrayHead {
    pub head: i64,
    pub colour_hex: Option<String>,
    pub kind: Option<String>,
    pub name: Option<String>,
    pub tool: Option<i64>,
    pub ams_kind: Option<String>,
    pub addressable: Option<bool>,
}

/// How one tray compares with what a colour row needs.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct TrayOption {
    pub head: i64,
    /// identical | same | same_shade | near | same_family | look | None (cannot compare).
    pub colour_band: Option<String>,
    pub type_ok: Option<bool>,
    pub tool_ok: Option<bool>,
}

#[derive(Debug, Clone, PartialEq, Default)]
pub struct TrayRow {
    pub tool: i64,
    /// 1-based: what `trays` is keyed by.
    pub filament: i64,
    pub needs_colour_hex: Option<String>,
    pub needs_type: Option<String>,
    pub sliced_for_tool: Option<i64>,
    pub suggested_head: Option<i64>,
    pub heads: Vec<TrayOption>,
}

#[derive(Debug, Clone, PartialEq, Default)]
pub struct QueueTools {
    pub file: String,
    pub needs_mapping: bool,
    pub mapping_kind: Option<String>,
    pub note: Option<String>,
    pub heads: Vec<TrayHead>,
    pub tools: Vec<TrayRow>,
}

pub fn queue_tools(v: &Value) -> QueueTools {
    QueueTools {
        file: opt_str(v, "file").unwrap_or_default(),
        needs_mapping: opt_bool(v, "needs_mapping").unwrap_or(false),
        mapping_kind: opt_str(v, "mapping_kind"),
        note: opt_str(v, "note"),
        heads: all_or_none(v, "heads", |h| {
            Some(TrayHead {
                head: opt_int(h, "head")?,
                colour_hex: opt_str(h, "colour_hex"),
                kind: opt_str(h, "type"),
                name: opt_str(h, "name"),
                tool: opt_int(h, "tool"),
                ams_kind: opt_str(h, "ams_kind"),
                addressable: opt_bool(h, "addressable"),
            })
        }),
        tools: all_or_none(v, "tools", |t| {
            Some(TrayRow {
                tool: opt_int(t, "tool")?,
                // Without its filament number a row cannot be named in `trays`, so it is unreadable, not guessed.
                filament: opt_int(t, "filament")?,
                needs_colour_hex: opt_str(t, "needs_colour_hex"),
                needs_type: opt_str(t, "needs_type"),
                sliced_for_tool: opt_int(t, "sliced_for_tool"),
                suggested_head: opt_int(t, "suggested_head"),
                heads: all_or_none(t, "heads", |o| {
                    Some(TrayOption {
                        head: opt_int(o, "head")?,
                        colour_band: opt_str(o, "colour_band"),
                        type_ok: opt_bool(o, "type_ok"),
                        tool_ok: opt_bool(o, "tool_ok"),
                    })
                }),
            })
        }),
    }
}

/// Does this answer put the start through the tray picker? Only the hub's own word does.
pub fn is_tray_mapped(t: &QueueTools) -> bool {
    t.needs_mapping && t.mapping_kind.as_deref() == Some(BAMBU_TRAYS)
}

// ------------------------------------------------------------------------------------- the picker's data

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PlanTray {
    pub slot: i64,
    pub label: String,
    pub colour_hex: Option<String>,
    pub material: Option<String>,
    #[serde(rename = "type")]
    pub kind: Option<String>,
    pub tool: Option<i64>,
    pub remaining_pct: Option<i64>,
    pub addressable: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PlanOption {
    pub slot: i64,
    pub colour_band: Option<String>,
    pub type_ok: Option<bool>,
    pub tool_ok: Option<bool>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PlanRow {
    pub filament: i64,
    pub tool: i64,
    /// "Colour 1": by POSITION in the hub's row order.
    pub label: String,
    pub needs_hex: Option<String>,
    pub needs_type: Option<String>,
    pub sliced_for_tool: Option<i64>,
    pub suggested_slot: Option<i64>,
    pub options: Vec<PlanOption>,
}

/// Everything the tray picker draws. `rows` empty with a `note`: the hub cannot say which tray each colour comes from.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TrayPlan {
    pub file: String,
    pub note: Option<String>,
    pub trays: Vec<PlanTray>,
    pub rows: Vec<PlanRow>,
    /// True when `/trays` could not be read: labels fall back to "Tray N".
    pub labels_missing: bool,
}

/// The picker's data, or None when this start does not go through it. `trays` is the `/trays` answer, used ONLY for
/// labels and remaining %; which trays exist and how they compare is always the tools answer's.
pub fn plan(tools: &QueueTools, trays: Option<&[Tray]>) -> Option<TrayPlan> {
    if !is_tray_mapped(tools) {
        return None;
    }
    let info = |slot: i64| trays.and_then(|ts| ts.iter().find(|t| t.slot == slot));
    let plan_trays = tools
        .heads
        .iter()
        .map(|h| {
            let t = info(h.head);
            PlanTray {
                slot: h.head,
                label: tray_label(h.head, t),
                colour_hex: h.colour_hex.clone(),
                material: h.name.clone().or_else(|| h.kind.clone()),
                kind: h.kind.clone(),
                tool: h.tool,
                remaining_pct: t.and_then(|t| t.remaining_pct),
                // Absent reads as addressable: the hub refuses at the start in its own words if it is not.
                addressable: h.addressable.unwrap_or(true),
            }
        })
        .collect();
    let rows = tools
        .tools
        .iter()
        .enumerate()
        .map(|(i, r)| PlanRow {
            filament: r.filament,
            tool: r.tool,
            label: format!("Colour {}", i + 1),
            needs_hex: r.needs_colour_hex.clone(),
            needs_type: r.needs_type.clone(),
            sliced_for_tool: r.sliced_for_tool,
            suggested_slot: r.suggested_head,
            options: r
                .heads
                .iter()
                .map(|o| PlanOption { slot: o.head, colour_band: o.colour_band.clone(), type_ok: o.type_ok, tool_ok: o.tool_ok })
                .collect(),
        })
        .collect();
    Some(TrayPlan {
        file: tools.file.clone(),
        note: tools.note.clone(),
        trays: plan_trays,
        rows,
        labels_missing: trays.is_none(),
    })
}

/// What the customer chose, as the start carries it. `trays` maps filament number (as a string key) to tray slot.
#[derive(Debug, Clone, PartialEq, Default, serde::Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct TrayStart {
    pub trays: std::collections::BTreeMap<String, i64>,
    #[serde(default)]
    pub allow_colour_mismatch: bool,
}

#[cfg(test)]
mod tests;
