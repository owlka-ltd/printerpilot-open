//! THE HUB ANSWERS ONCE FOR BOTH APPS: `GET /v1/overview` (docs/HUB-API-CONTRACT.md). The verdict line, each
//! printer's group and freshness, and every action card with its buttons are worked out by the hub; this file reads the
//! answer, drops what this app cannot act on, and hands it to the webview. It decides nothing the hub decides.
//!
//! What it DOES add, and why each is here rather than in the webview:
//! * `skew_ms`: device clock at receipt minus the hub's `at`. The screen counts each printer's age itself from
//!   `heard_at` (so a printer goes "not connecting" by itself if the hub falls silent), and the skew
//!   keeps a Mac whose clock disagrees with the hub's from calling fresh news stale or stale news fresh.
//! * An unknown button action is DROPPED (the contract: "An unknown action: hide the button"). A button that does
//!   nothing is a dead end, which is exactly what the redesign exists to remove.
//! * A `stop` or `restart_anyway` button ALWAYS carries a confirm. The hub sends one; if an older hub does not, one is
//!   written here, so Stop can never go out on a single tap (printer-safety, "Stop ALWAYS shows a confirm").
//!
//! This file sends nothing to a printer. Its one request is a GET.
//!
//! THREAT MODEL: accidents (a hub newer than this app, a missing confirm). Not a defence against a hostile hub.

use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};

/// Every button action this app knows how to carry out, each through an EXISTING path (the contract's table).
pub const KNOWN_ACTIONS: [&str; 18] = [
    "pause",
    "resume",
    "stop",
    "load_filament",
    "open_camera",
    "skip_object",
    "its_fine",
    "dismiss",
    "clear",
    "dealt_with",
    "restart",
    "restart_and_reheat",
    "restart_anyway",
    "plan_resume",
    "see_error",
    "find_again",
    "check_notifications",
    "kill_switch_help",
];

/// The buttons that are never sent on a single tap.
const ALWAYS_CONFIRM: [&str; 2] = ["stop", "restart_anyway"];

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Thresholds {
    #[serde(alias = "amber_s", default = "amber_default")]
    pub amber_s: f64,
    #[serde(alias = "stale_s", default = "stale_default")]
    pub stale_s: f64,
    #[serde(alias = "lost_s", default = "lost_default")]
    pub lost_s: f64,
}
fn amber_default() -> f64 {
    20.0
}
fn stale_default() -> f64 {
    20.0
}
fn lost_default() -> f64 {
    120.0
}
impl Default for Thresholds {
    fn default() -> Self {
        Thresholds { amber_s: amber_default(), stale_s: stale_default(), lost_s: lost_default() }
    }
}

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Verdict {
    /// `fine`, `needs`, `unknown` or `empty`.
    #[serde(default)]
    pub tone: String,
    #[serde(default)]
    pub headline: String,
    #[serde(default)]
    pub detail: Option<String>,
    #[serde(alias = "first_printer", default)]
    pub first_printer: Option<String>,
}

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Button {
    pub action: String,
    #[serde(default)]
    pub label: String,
    /// `primary`, `normal` or `danger`.
    #[serde(default)]
    pub style: String,
    /// Ask this first. Always present on `stop` and `restart_anyway` once read (see `read`).
    #[serde(default)]
    pub confirm: Option<String>,
    #[serde(default)]
    pub args: serde_json::Value,
}

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Card {
    pub id: String,
    #[serde(alias = "printer_id", default)]
    pub printer_id: Option<String>,
    #[serde(alias = "printer_name", default)]
    pub printer_name: Option<String>,
    #[serde(default)]
    pub kind: String,
    /// `fault`, `lost`, `paused`, `check`, `idle` or `info`.
    #[serde(default)]
    pub severity: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub body: Option<String>,
    /// ISO text. Read from text OR an epoch number (the hub sent a paused card's `at` as a number once, and
    /// that one field failed the whole overview). See `lenient_time`.
    #[serde(default, deserialize_with = "lenient_time")]
    pub at: Option<String>,
    #[serde(alias = "alert_id", default)]
    pub alert_id: Option<String>,
    #[serde(default)]
    pub short: String,
    /// The hub's words for the printer's status pill, when it has them ("Restarted for you · bed held at 65°C").
    #[serde(default)]
    pub pill: Option<String>,
    #[serde(default)]
    pub buttons: Vec<Button>,
    /// `beside` (drawn as a strip under the printing card) or `replace`. Absent from an older hub: the card then replaces, as it
    /// always did. While a printer is printing or paused the screen draws EVERY card about it as a strip regardless: a problem
    /// sits beside the print, never in place of it.
    #[serde(default, deserialize_with = "lenient_string")]
    pub placement: Option<String>,
    /// No button on this card can act from here (the printer's own screen or Bambu Handy is the way out): draw the body
    /// prominently, with no dead buttons.
    #[serde(alias = "printer_only", default)]
    pub printer_only: bool,
    /// Wave 3 (c): the picture the hub froze for the notice this card came from. Absent from an older hub.
    #[serde(alias = "picture_url", default, deserialize_with = "lenient_string")]
    pub picture_url: Option<String>,
}

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct OverviewPrinter {
    pub id: String,
    #[serde(default)]
    pub name: String,
    /// `needs_you`, `check_needed`, `on_track`, `ready` or `off`.
    #[serde(default)]
    pub group: String,
    #[serde(alias = "heard_at", default, deserialize_with = "lenient_time")]
    pub heard_at: Option<String>,
    #[serde(default)]
    pub stale: bool,
    #[serde(default)]
    pub rank: i64,
    #[serde(default)]
    pub short: String,
    #[serde(default, deserialize_with = "lenient_cards")]
    pub cards: Vec<Card>,
}

#[derive(Debug, Clone, Deserialize)]
struct Wire {
    #[serde(default, deserialize_with = "lenient_time")]
    at: Option<String>,
    #[serde(default)]
    thresholds: Thresholds,
    verdict: Verdict,
    #[serde(default)]
    printers: Vec<OverviewPrinter>,
    #[serde(default, deserialize_with = "lenient_cards")]
    cards: Vec<Card>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Overview {
    /// The hub's clock when it answered (ISO).
    pub at: Option<String>,
    /// Device clock at receipt minus the hub's `at`, in milliseconds. Age of a printer = now - skew - heard_at.
    pub skew_ms: i64,
    pub thresholds: Thresholds,
    pub verdict: Verdict,
    pub printers: Vec<OverviewPrinter>,
    /// Every card, worst first; a hub-wide card (the kill switch) has no printer.
    pub cards: Vec<Card>,
}

/// A time from the hub as ISO text, whatever form it came in: text passes through; an epoch number (seconds, or
/// milliseconds when it is too large to be seconds) becomes RFC 3339 UTC; anything else is "no time". A time is never a
/// reason to fail the read: one odd field must not blank every printer on the screen.
fn lenient_time<'de, D: serde::Deserializer<'de>>(d: D) -> Result<Option<String>, D::Error> {
    let v = Option::<serde_json::Value>::deserialize(d)?;
    Ok(match v {
        Some(serde_json::Value::String(s)) if !s.trim().is_empty() => Some(s),
        Some(serde_json::Value::Number(n)) => n.as_f64().filter(|f| f.is_finite() && *f > 0.0).and_then(|f| {
            let secs = if f > 1e11 { f / 1000.0 } else { f };
            DateTime::<Utc>::from_timestamp(secs.trunc() as i64, ((secs.fract()) * 1e9) as u32)
                .map(|t| t.to_rfc3339_opts(chrono::SecondsFormat::Millis, true))
        }),
        _ => None,
    })
}

fn lenient_string<'de, D: serde::Deserializer<'de>>(d: D) -> Result<Option<String>, D::Error> {
    Ok(match Option::<serde_json::Value>::deserialize(d)? {
        Some(serde_json::Value::String(s)) if !s.trim().is_empty() => Some(s),
        _ => None,
    })
}

/// Cards, dropping any single card that cannot be read rather than failing the whole answer (the iPhone's
/// `OverviewCard.lenientList` does the same).
fn lenient_cards<'de, D: serde::Deserializer<'de>>(d: D) -> Result<Vec<Card>, D::Error> {
    let rows = Option::<Vec<serde_json::Value>>::deserialize(d)?.unwrap_or_default();
    Ok(rows.into_iter().filter_map(|r| serde_json::from_value(r).ok()).collect())
}

fn parse_at(at: Option<&str>) -> Option<DateTime<Utc>> {
    at.and_then(|s| DateTime::parse_from_rfc3339(s).ok()).map(|d| d.with_timezone(&Utc))
}

/// The confirm written for a `stop` an older hub sent without one. Names what is lost, as the contract asks.
pub fn fallback_confirm(action: &str, printer_name: Option<&str>) -> String {
    let name = printer_name.filter(|n| !n.trim().is_empty()).unwrap_or("this printer");
    if action == "restart_anyway" {
        format!("Restart {name} after a heater fault? Only do this if you have checked the heater. The nozzle is left cold.")
    } else {
        format!("Stop the print on {name}? It cannot be resumed.")
    }
}

fn tidy(mut c: Card) -> Card {
    let name = c.printer_name.clone();
    c.buttons.retain(|b| KNOWN_ACTIONS.contains(&b.action.as_str()));
    for b in c.buttons.iter_mut() {
        if ALWAYS_CONFIRM.contains(&b.action.as_str()) && b.confirm.as_deref().map_or(true, |s| s.trim().is_empty()) {
            b.confirm = Some(fallback_confirm(&b.action, name.as_deref()));
        }
    }
    c
}

/// Read the hub's answer. `now` is the device clock at receipt.
pub fn read(body: &serde_json::Value, now: DateTime<Utc>) -> Result<Overview, String> {
    let w: Wire = serde_json::from_value(body.clone())
        .map_err(|_| "The hub's answer could not be read. Try again in a moment.".to_string())?;
    let skew_ms = parse_at(w.at.as_deref()).map(|at| (now - at).num_milliseconds()).unwrap_or(0);
    let printers = w
        .printers
        .into_iter()
        .map(|mut p| {
            p.cards = p.cards.into_iter().map(tidy).collect();
            p
        })
        .collect();
    Ok(Overview {
        at: w.at,
        skew_ms,
        thresholds: w.thresholds,
        verdict: w.verdict,
        printers,
        cards: w.cards.into_iter().map(tidy).collect(),
    })
}

#[cfg(test)]
mod tests;
