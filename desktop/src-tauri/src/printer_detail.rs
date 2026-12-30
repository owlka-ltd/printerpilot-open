//! One printer, in full: temperatures, progress, every alert, the two charts the phone draws, and the
//! camera. This VIEW is read-only; the live controls beside it are `controls.rs`. Every sentence and every
//! point is decided here; the webview draws.
//!
//! RULES THIS FILE KEEPS, the same ones `jobs.rs` keeps:
//!
//! * **Nothing is drawn that the hub did not record.** A temperature the printer did not report is
//!   not shown as 0, an offline printer shows no readings (the hub fills a blank 0/0 for one), a
//!   chart with fewer than two points is not drawn as a line, and a missing camera is not an empty
//!   box.
//! * **A failure is quoted, not diagnosed.** The charts can fail on their own (they come from a
//!   different route, and on the live hub from a daemon that may be down); when they do the screen
//!   keeps the rest and prints the hub's own sentence where the charts would be.
//! * **This file sends nothing.** It builds a view, and the commands that call it only GET. The controls
//!   on the same screen live in `controls.rs` and go through the hub's state-bound command route, which
//!   makes every safety decision (that decision was taken).

use chrono::{DateTime, TimeZone, Utc};
use serde::Serialize;
use serde_json::Value;

use crate::jobs::{day_time, Tone};
use crate::model::{Printer, Reading, State};
use crate::status::{self, Group};

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Fact {
    pub label: String,
    pub value: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TempRow {
    pub label: String,
    pub text: String,
    /// Heater is set to 0 while a print is on the printer: worth a second look (a paused print with
    /// the heaters off is the case that went unnoticed for hours).
    pub heater_off: bool,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AlertRow {
    pub level_word: String,
    pub tone: Tone,
    pub text: String,
    pub at_text: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Point {
    pub x: f64,
    pub y: f64,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Tick {
    pub at: f64,
    pub label: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ChartLine {
    pub dashed: bool,
    pub points: Vec<Point>,
}

/// A chart in unit space: x and y both 0..1, y UP. The webview scales to pixels and nothing else.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Chart {
    pub title: String,
    pub x_label: String,
    pub lines: Vec<ChartLine>,
    pub marker: Option<Point>,
    pub reference: Option<Tick>,
    pub x_ticks: Vec<Tick>,
    pub y_ticks: Vec<Tick>,
    pub caption: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CameraView {
    pub id: String,
    pub name: String,
    pub note: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PrinterDetailView {
    pub id: String,
    pub name: String,
    pub colour: Option<String>,
    pub state_label: String,
    pub line: String,
    pub percent: Option<u8>,
    pub job_title: Option<String>,
    pub facts: Vec<Fact>,
    pub temps: Vec<TempRow>,
    /// Said when there are no readings, so the gap has a reason on screen.
    pub temps_note: Option<String>,
    pub alerts: Vec<AlertRow>,
    pub charts: Vec<Chart>,
    /// Why there are no charts, when there are none: the hub's own words if it refused.
    pub charts_note: Option<String>,
    pub camera: Option<CameraView>,
    /// The tier chip and the sheet it opens (`abilities.rs`). None when the hub named no tier.
    pub abilities: Option<crate::abilities::Abilities>,
    /// The swatch strip at the top of the filament card (`materials.rs`). Empty: no strip.
    pub materials: Vec<crate::materials::Swatch>,
    /// The 24 named colours of the colour popover (`materials.rs`). Empty when no reel on this printer can be set, so nothing is drawn.
    pub colour_palette: Vec<crate::materials::PaletteColour>,
    /// The AMS humidity lines above the reels (`ams.rs`). Empty from a hub that does not send `ams_units`, and for an AMS lite.
    pub ams: crate::ams::AmsView,
    /// The PrintTools card on a multi-tool Bambu (`print_tools.rs`). Empty: no card.
    pub print_tools: Vec<crate::print_tools::PrintToolRow>,
}

// ------------------------------------------------------------------------------------- words

fn whole(c: f64) -> String {
    format!("{}°", c.round() as i64)
}

fn reading(label: &str, r: &Reading) -> Option<TempRow> {
    let cur = r.current.filter(|v| v.is_finite())?;
    let (text, off) = match r.target.filter(|v| v.is_finite()) {
        Some(t) if t <= 0.0 => (format!("{}, heater off", whole(cur)), true),
        Some(t) => (format!("{}, target {}", whole(cur), whole(t)), false),
        None => (whole(cur), false),
    };
    Some(TempRow { label: label.to_string(), text, heater_off: off })
}

/// Rows for every reading the printer gave. An OFFLINE printer gets none: the hub fills a blank
/// printer with 0/0, and 0° would read as a measurement.
pub fn temps_of(p: &Printer) -> (Vec<TempRow>, Option<String>) {
    if !p.online || p.state == State::Offline {
        return (Vec::new(), Some("The printer is offline, so there are no live readings.".to_string()));
    }
    let Some(t) = &p.temps else {
        return (Vec::new(), Some("The printer has not reported any temperatures.".to_string()));
    };
    let mut rows = Vec::new();
    let many = t.nozzles.len() > 1;
    for (i, n) in t.nozzles.iter().enumerate() {
        let id = match &n.id {
            Some(Value::String(s)) => s.clone(),
            Some(v) if !v.is_null() => v.to_string(),
            _ => i.to_string(),
        };
        let label = if many { format!("Nozzle {id}") } else { "Nozzle".to_string() };
        if let Some(r) = reading(&label, &Reading { current: n.current, target: n.target }) {
            rows.push(r);
        }
    }
    if let Some(r) = t.bed.as_ref().and_then(|b| reading("Bed", b)) {
        rows.push(r);
    }
    if let Some(r) = t.chamber.as_ref().and_then(|c| reading("Chamber", c)) {
        rows.push(r);
    }
    if rows.is_empty() {
        (rows, Some("The printer has not reported any temperatures.".to_string()))
    } else {
        (rows, None)
    }
}

fn parse(iso: &str) -> Option<DateTime<Utc>> {
    DateTime::parse_from_rfc3339(iso).ok().map(|d| d.with_timezone(&Utc))
}

/// Every alert, newest first, in the hub's own words. The level is translated to a word for the
/// customer and an unknown level is shown AS SENT and treated as serious, the same rule the
/// grouping uses (`level != info`).
pub fn alerts_of<Tz: TimeZone>(p: &Printer, tz: &Tz) -> Vec<AlertRow>
where
    Tz::Offset: std::fmt::Display,
{
    let mut rows: Vec<(Option<DateTime<Utc>>, AlertRow)> = p
        .alerts
        .iter()
        .filter_map(|a| {
            let text = a.text.as_deref().map(str::trim).filter(|t| !t.is_empty())?.to_string();
            let level = a.level.as_deref().unwrap_or("");
            let (word, tone) = match level {
                "info" => ("Notice".to_string(), Tone::Info),
                "warn" => ("Warning".to_string(), Tone::Warning),
                "error" => ("Error".to_string(), Tone::Bad),
                "" => ("Alert".to_string(), Tone::Warning),
                other => (other.to_string(), Tone::Warning),
            };
            let when = a.at.as_deref().and_then(parse);
            Some((when, AlertRow { level_word: word, tone, text, at_text: when.map(|d| day_time(d, tz)) }))
        })
        .collect();
    rows.sort_by(|a, b| b.0.cmp(&a.0));
    rows.into_iter().map(|(_, r)| r).collect()
}

pub fn facts_of<Tz: TimeZone>(p: &Printer, now: DateTime<Utc>, tz: &Tz) -> Vec<Fact>
where
    Tz::Offset: std::fmt::Display,
{
    let mut out = Vec::new();
    let fact = |l: &str, v: String| Fact { label: l.to_string(), value: v };
    if let Some(j) = &p.job {
        if let Some(s) = j.started_at.as_deref().and_then(parse) {
            out.push(fact("Started", day_time(s, tz)));
        }
        if let (Some(l), Some(t)) = (j.layer, j.total_layers) {
            if t > 0 {
                out.push(fact("Layer", format!("{l} of {t}")));
            }
        }
        if let Some(eta) = j.eta_at.as_deref() {
            if let Some(d) = parse(eta) {
                let soft = j.eta_confidence.as_ref().map(|c| c.is_soft()).unwrap_or(false);
                out.push(fact("Time left", status::until(eta, now)));
                out.push(fact(
                    "Expected finish",
                    format!("{}{}", crate::finish_words::finish_or_date(d, now, tz), if soft { " (rough estimate)" } else { "" }),
                ));
            }
        }
    }
    let maker = [p.brand.as_deref(), p.model.as_deref()].into_iter().flatten().filter(|s| !s.is_empty()).collect::<Vec<_>>().join(" ");
    if !maker.is_empty() && maker != p.display_name() {
        out.insert(0, fact("Machine", maker));
    }
    out
}

// ------------------------------------------------------------------------------------- charts

fn num(v: &Value, k: &str) -> Option<f64> {
    v.get(k).and_then(Value::as_f64).filter(|x| x.is_finite())
}

/// Round tick values: about four, on 1, 2 or 5 times a power of ten, inside [lo, hi].
fn nice_ticks(lo: f64, hi: f64) -> Vec<f64> {
    let span = hi - lo;
    if span <= 0.0 {
        return vec![lo];
    }
    let raw = span / 4.0;
    let mag = 10f64.powf(raw.log10().floor());
    let step = [1.0, 2.0, 5.0, 10.0].iter().map(|m| m * mag).find(|s| *s >= raw).unwrap_or(10.0 * mag);
    let mut out = Vec::new();
    let mut v = (lo / step).ceil() * step;
    while v <= hi + step * 1e-9 {
        out.push(v);
        v += step;
    }
    out
}

fn unit(v: f64, lo: f64, hi: f64) -> f64 {
    if hi > lo { ((v - lo) / (hi - lo)).clamp(0.0, 1.0) } else { 0.5 }
}

fn trim_num(v: f64) -> String {
    if (v - v.round()).abs() < 1e-9 { format!("{}", v.round() as i64) } else { format!("{v:.1}") }
}

/// The speed profile: the speed each layer could be printed at, past layers solid, layers to come
/// dashed, this layer marked. Capped at 500 % exactly as the phone caps it. `None` for fewer than
/// two layers: one point is not a profile.
pub fn speed_chart(series: &Value) -> Option<Chart> {
    let rows: Vec<(f64, f64, String)> = series
        .as_array()?
        .iter()
        .filter_map(|e| {
            Some((num(e, "layer")?, num(e, "optimal_pct")?.min(500.0), e.get("status").and_then(Value::as_str)?.to_string()))
        })
        .collect();
    if rows.len() < 2 { // speed: one layer is not a profile
        return None;
    }
    let (x_lo, x_hi) = (rows.iter().map(|r| r.0).fold(f64::INFINITY, f64::min), rows.iter().map(|r| r.0).fold(f64::NEG_INFINITY, f64::max));
    // 100 % is always in range so the reference line can be drawn.
    let y_lo = rows.iter().map(|r| r.1).fold(100.0, f64::min).min(100.0);
    let y_hi = rows.iter().map(|r| r.1).fold(100.0, f64::max).max(100.0);
    let pad = ((y_hi - y_lo) * 0.08).max(5.0);
    let (y_lo, y_hi) = ((y_lo - pad).max(0.0), y_hi + pad);
    let pt = |r: &(f64, f64, String)| Point { x: unit(r.0, x_lo, x_hi), y: unit(r.1, y_lo, y_hi) };
    let line = |want: &str, dashed: bool| ChartLine {
        dashed,
        points: rows.iter().filter(|r| r.2 == want).map(pt).collect(),
    };
    let lines: Vec<ChartLine> = [line("past", false), line("future", true)].into_iter().filter(|l| l.points.len() >= 2).collect();
    Some(Chart {
        title: "Speed profile".to_string(),
        x_label: "Layer".to_string(),
        lines,
        marker: rows.iter().find(|r| r.2 == "current").map(pt),
        reference: Some(Tick { at: unit(100.0, y_lo, y_hi), label: "100%".to_string() }),
        x_ticks: nice_ticks(x_lo, x_hi).into_iter().map(|v| Tick { at: unit(v, x_lo, x_hi), label: trim_num(v) }).collect(),
        y_ticks: nice_ticks(y_lo, y_hi).into_iter().map(|v| Tick { at: unit(v, y_lo, y_hi), label: format!("{}%", trim_num(v)) }).collect(),
        caption: Some("The speed the hub worked out each layer could take. Solid is done, dashed is still to come.".to_string()),
    })
}

/// How the predicted finish moved as the print went on. Time labels are in the zone given. The
/// caption is the hub's own `finish_str` for the newest point. `None` below two points.
pub fn eta_chart<Tz: TimeZone>(series: &Value, tz: &Tz) -> Option<Chart>
where
    Tz::Offset: std::fmt::Display,
{
    let rows: Vec<(f64, f64)> = series.as_array()?.iter().filter_map(|e| Some((num(e, "elapsed_h")?, num(e, "finish_ts")?))).collect();
    if rows.len() < 2 { // eta: one sample is not a trend
        return None;
    }
    let (x_lo, x_hi) = (rows.iter().map(|r| r.0).fold(f64::INFINITY, f64::min), rows.iter().map(|r| r.0).fold(f64::NEG_INFINITY, f64::max));
    let (lo, hi) = (rows.iter().map(|r| r.1).fold(f64::INFINITY, f64::min), rows.iter().map(|r| r.1).fold(f64::NEG_INFINITY, f64::max));
    let pad = ((hi - lo) * 0.1).max(1800.0);
    let (y_lo, y_hi) = (lo - pad, hi + pad);
    let at = |ts: f64| Utc.timestamp_opt(ts as i64, 0).single();
    let y_ticks = nice_ticks(y_lo, y_hi)
        .into_iter()
        .filter_map(|v| at(v).map(|d| Tick { at: unit(v, y_lo, y_hi), label: d.with_timezone(tz).format("%a %H:%M").to_string() }))
        .collect();
    let last = series.as_array()?.last()?;
    Some(Chart {
        title: "Finish estimate".to_string(),
        x_label: "Hours into the print".to_string(),
        lines: vec![ChartLine { dashed: false, points: rows.iter().map(|r| Point { x: unit(r.0, x_lo, x_hi), y: unit(r.1, y_lo, y_hi) }).collect() }],
        marker: rows.last().map(|r| Point { x: unit(r.0, x_lo, x_hi), y: unit(r.1, y_lo, y_hi) }),
        reference: None,
        x_ticks: nice_ticks(x_lo, x_hi).into_iter().map(|v| Tick { at: unit(v, x_lo, x_hi), label: trim_num((v * 10.0).round() / 10.0) }).collect(),
        y_ticks,
        caption: last.get("finish_str").and_then(Value::as_str).map(|s| format!("Latest estimate: {s}")),
    })
}

/// The charts the hub has data for, and the sentence that says why there are fewer than two.
pub fn charts_of<Tz: TimeZone>(analytics: &Result<Value, String>, tz: &Tz) -> (Vec<Chart>, Option<String>)
where
    Tz::Offset: std::fmt::Display,
{
    match analytics {
        Err(e) => (Vec::new(), Some(e.clone())),
        Ok(v) => {
            let mut charts = Vec::new();
            if let Some(c) = v.get("speed_graph").and_then(speed_chart) {
                charts.push(c);
            }
            if let Some(c) = v.get("eta_history").and_then(|s| eta_chart(s, tz)) {
                charts.push(c);
            }
            let note = if charts.is_empty() {
                Some("The hub has no chart data for this printer right now. Charts appear while a print is running.".to_string())
            } else {
                None
            };
            (charts, note)
        }
    }
}

// ------------------------------------------------------------------------------------- the view

/// The whole screen. `analytics` is the hub's answer or the hub's own error sentence.
pub fn build<Tz: TimeZone>(p: &Printer, analytics: &Result<Value, String>, now: DateTime<Utc>, tz: &Tz) -> PrinterDetailView
where
    Tz::Offset: std::fmt::Display,
{
    let card = status::card_at(p, now, Group::Ready);
    let (temps, temps_note) = temps_of(p);
    let (charts, charts_note) = if p.online && p.state != State::Offline { charts_of(analytics, tz) } else { (Vec::new(), None) };
    let camera = if p.online {
        p.cameras.first().map(|c| CameraView {
            id: c.id.clone(),
            name: c.name.clone().filter(|n| !n.is_empty()).unwrap_or_else(|| "Camera".to_string()),
            note: c.note.clone().filter(|n| !n.trim().is_empty()),
        })
    } else {
        None
    };
    let running = matches!(p.state, State::Printing | State::Paused);
    let used: Vec<i64> = p.job.as_ref().map(|j| j.tools_used.clone()).unwrap_or_default();
    let materials = crate::materials::strip_for(&p.materials, &crate::materials::StripContext { printer_name: &p.name, running, used_slots: &used, locks_every_reel_while_running: crate::materials::is_u1(p.brand.as_deref(), p.model.as_deref(), &p.name) }, tz);
    let colour_palette = if materials.iter().any(|m| m.settable) { crate::materials::palette() } else { Vec::new() };
    PrinterDetailView {
        id: p.id.clone(),
        name: card.name,
        colour: card.colour,
        state_label: card.state_label,
        line: card.line,
        percent: card.percent,
        job_title: card.job_title,
        facts: facts_of(p, now, tz),
        temps,
        temps_note,
        alerts: alerts_of(p, tz),
        charts,
        charts_note,
        camera,
        abilities: crate::abilities::of(p),
        materials,
        colour_palette,
        ams: crate::ams::view(&p.ams_units, &p.materials),
        print_tools: crate::print_tools::rows_of(p),
    }
}

#[cfg(test)]
mod tests;
