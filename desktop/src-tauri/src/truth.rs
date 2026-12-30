//! SHOW THE TRUTH OF A PRINT'S STATE (robustness, workstream E; the iPhone's `HomeLogic.swift` `PauseWords`,
//! `NextPauseWords`, `DoneState`, `PrintFigures`, `PrintCardStage`, `PrintSubtitle`, ported). Pure: every rule here is a
//! unit test, and the screen only draws what these return. Every input is optional: a hub that predates the robustness
//! contract sends none of them and each function then says nothing, so the screen does what it did before.
//!
//! Reads only. Nothing here reaches a printer.

use crate::model::{JobPause, NextPause, Printer, State};
use chrono::{DateTime, Utc};

fn parse(iso: &str) -> Option<DateTime<Utc>> {
    DateTime::parse_from_rfc3339(iso).ok().map(|d| d.with_timezone(&Utc))
}

/// "3 min", "2 h", "1 d": coarse, like the hub's `age_words`.
pub fn age_words(secs: i64) -> String {
    let s = secs.max(0);
    if s < 60 {
        format!("{s} s")
    } else if s < 3600 {
        format!("{} min", s / 60)
    } else if s < 86_400 {
        format!("{} h", s / 3600)
    } else {
        format!("{} d", s / 86_400)
    }
}

/// "nozzle cold, bed off" / "nozzle hot, bed hot" / None when the hub said nothing about either heater.
pub fn heaters(p: &JobPause) -> Option<String> {
    let mut parts = Vec::new();
    if let Some(n) = p.nozzle_hot {
        parts.push(if n { "nozzle hot" } else { "nozzle cold" });
    }
    if let Some(b) = p.bed_hot {
        parts.push(if b { "bed hot" } else { "bed off" });
    }
    (!parts.is_empty()).then(|| parts.join(", "))
}

/// Both heaters are OFF, as the hub says. An unknown heater is never "cold".
pub fn all_cold(p: &JobPause) -> bool {
    p.nozzle_hot == Some(false) && p.bed_hot == Some(false)
}

/// "Paused 3 h · nozzle cold, bed off". The time is dropped when `since` is unknown or under a minute.
pub fn pause_line(p: &JobPause, now: DateTime<Utc>) -> String {
    let mut head = "Paused".to_string();
    if let Some(age) = p.since.as_deref().and_then(parse).map(|t| (now - t).num_seconds()).filter(|a| *a >= 60) {
        head = format!("{head} {}", age_words(age));
    }
    match heaters(p) {
        Some(h) => format!("{head} · {h}"),
        None => head,
    }
}

/// WHY it paused, in the hub's words, else from the kind. None when the hub said nothing.
pub fn pause_reason(p: &JobPause) -> Option<String> {
    if let Some(t) = p.text.as_deref().filter(|t| !t.trim().is_empty()) {
        return Some(t.to_string());
    }
    Some(
        match p.kind.as_deref()? {
            "colour_change" => "Paused for a colour change",
            "runout" => "Paused: out of filament",
            "user" => "Paused by you",
            "error" => "Paused: the printer reported a problem",
            "door" => "Paused: door open",
            _ => return None,
        }
        .to_string(),
    )
}

/// The next planned pause, kept only while it is still ahead (or has no time) and says something: the hub's own `text`, or a
/// time the screen words as "Colour change at about 22:30". None when its time has gone by (the pause is happening, or the
/// forecast is stale) or it has neither words nor a time.
pub fn live_next_pause(n: &NextPause, now: DateTime<Utc>) -> Option<NextPause> {
    let at = n.at.as_deref().and_then(parse);
    if at.map_or(false, |t| t < now - chrono::Duration::seconds(120)) {
        return None;
    }
    let has_text = n.text.as_deref().map_or(false, |t| !t.trim().is_empty());
    (has_text || at.is_some()).then(|| n.clone())
}

/// The print's STAGE in words, shown only where the layer count says nothing: the very start of a print, or a pause.
pub fn stage_words(p: &Printer) -> Option<String> {
    let j = p.job.as_ref()?;
    let s = j.stage.as_deref()?.trim();
    if s.is_empty() {
        return None;
    }
    match p.state {
        State::Paused => Some(s.to_string()),
        State::Printing if j.progress.unwrap_or(0.0) < 0.01 && j.layer.unwrap_or(0) <= 1 => Some(s.to_string()),
        _ => None,
    }
}

/// The hub says the finish time cannot be trusted yet.
pub fn finish_unknown(p: &Printer) -> bool {
    p.job.as_ref().and_then(|j| j.finish_confidence.as_deref()) == Some("unknown")
}

/// DONE, TAKE IT OFF: online, nothing running, and the hub says the part is still on the plate.
pub fn is_done(p: &Printer) -> bool {
    p.online && !matches!(p.state, State::Printing | State::Paused) && p.plate.as_ref().and_then(|pl| pl.state.as_deref()) == Some("occupied")
}

/// "Done: Newt body · finished 2 h ago". `name` is the print's name by the one rule.
pub fn done_line(p: &Printer, name: Option<&str>, now: DateTime<Utc>) -> String {
    let what = name
        .map(str::to_string)
        .or_else(|| p.plate.as_ref().and_then(|pl| pl.file.clone()))
        .unwrap_or_else(|| "the print".to_string());
    let mut s = format!("Done: {what}");
    if let Some(age) = p.plate.as_ref().and_then(|pl| pl.since.as_deref()).and_then(parse).map(|t| (now - t).num_seconds()).filter(|a| *a >= 60) {
        s = format!("{s} · finished {} ago", age_words(age));
    }
    s
}

pub const DONE_INSTRUCTION: &str = "Take the part off, then tap Plate cleared.";

/// The words under a print's name for its material: "3 colours", or the one reel's type ("PLA"). Never "pla PLA".
/// None when nothing is known. `materials` are the raw wire values.
pub fn material_line(p: &Printer) -> Option<String> {
    let tools = p.job.as_ref().map(|j| j.tools_used.clone()).unwrap_or_default();
    let mats: Vec<&serde_json::Value> = p.materials.iter().filter(|m| m.is_object()).collect();
    let tool_of = |m: &serde_json::Value| m.get("tool").and_then(|t| t.as_i64());
    let used: Vec<&serde_json::Value> = if tools.is_empty() { Vec::new() } else { mats.iter().copied().filter(|m| tool_of(m).map_or(false, |t| tools.contains(&t))).collect() };
    let mut colours: Vec<String> = used.iter().filter_map(|m| m.get("colour_hex").and_then(|c| c.as_str()).map(|c| c.to_lowercase())).collect();
    colours.sort();
    colours.dedup();
    let count = if colours.is_empty() && used.is_empty() { tools.len() } else { colours.len() };
    if count >= 2 {
        return Some(format!("{count} colours"));
    }
    let reel = used
        .first()
        .copied()
        .or_else(|| mats.iter().copied().find(|m| m.get("active").and_then(|a| a.as_bool()).unwrap_or(false)))
        .or_else(|| mats.first().copied())?;
    let ty = reel.get("type").and_then(|t| t.as_str()).map(str::trim).filter(|t| !t.is_empty());
    let name = reel.get("name").and_then(|t| t.as_str()).map(str::trim).filter(|t| !t.is_empty());
    match (name, ty) {
        // "pla" + "PLA" said the same thing twice: say it once.
        (Some(n), Some(t)) if n.eq_ignore_ascii_case(t) => Some(t.to_string()),
        (Some(n), Some(t)) if n.to_lowercase().contains(&t.to_lowercase()) => Some(n.to_string()),
        (Some(n), Some(t)) => Some(format!("{n} {t}")),
        (None, Some(t)) => Some(t.to_string()),
        (Some(n), None) => Some(n.to_string()),
        (None, None) => None,
    }
}

#[cfg(test)]
mod tests;
