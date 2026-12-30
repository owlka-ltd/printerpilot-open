//! THE "NEEDS YOU" ROWS on the Printers screen: what happened, in plain words, then one or more buttons that do the
//! thing. A port of the phone's `PrinterGroups.needsYou` and `OfflineWatch` (`PrintersLogic.swift`), so the two
//! screens offer the same buttons for the same problem. The webview draws them; every decision is here.
//!
//! What each action does is the phone's, unchanged:
//! * Resume: the ordinary state-bound `resume` command.
//! * Restart and reheat the bed: `FIRMWARE_RESTART` through the console action, which the hub ALWAYS answers with its
//!   card; the hub, not the app, sets the bed back once Klipper is ready. Offered only for the hub's
//!   `printer_shutdown` alert on a printer that takes a typed line.
//! * Plan a resume: an explanation, no buttons that touch a printer.
//! * Open camera, Clear (live alerts only, never the resolved history), Try again, Dismiss.
//!
//! THREAT MODEL: accidents. A button offered for a problem it cannot fix, or a resolved note shouting "needs you".

use std::collections::HashSet;

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use crate::model::{Alert, Printer, State};

/// The hub's kind for "the printer stopped itself mid-print" (`shutdown_incident.py` `ALERT_KIND`).
pub const PRINTER_SHUTDOWN_KIND: &str = "printer_shutdown";
/// A driver alert stamped up to this long before the job's start still belongs to it (the phone's `alertLeadIn`).
const ALERT_LEAD_IN_S: i64 = 60;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Kind {
    Error,
    Paused,
    WentOffline,
    Alert,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Action {
    Resume,
    OpenCamera,
    ClearAlerts,
    Retry,
    Dismiss,
    RestartAndReheat,
    PlanResume,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Item {
    pub printer_id: String,
    pub printer_name: String,
    pub kind: Kind,
    /// What happened, in plain words.
    pub message: String,
    /// Where it stopped ("Layer 71 of 210 · 34%"), when there is a job.
    pub progress_note: Option<String>,
    /// The state on screen, sent back with Resume and Restart as `expect_state`.
    pub expect_state: String,
    pub actions: Vec<Action>,
}

/// The phone's `PlanResumeSheet`, word for word.
pub const PLAN_RESUME_INTRO: &str = "PrinterPilot does not resume a print by itself. A wrong number would drive the print head into the part, so each resume is planned with you first.";
pub const PLAN_RESUME_STEPS: [&str; 3] = [
    "Keep the bed hot. If it has gone cold, the parts will have let go and there is nothing to resume.",
    "Do not use the printer's own reprint page, and do not home the printer. Both can drive the head into the print.",
    "Open a chat with Claude and say you want to plan a resume for this printer. It follows the proven recovery runbook: it reads the exact stopping point from the printer's saved log, builds a recovery file, and shows you the plan before anything runs.",
];
pub const PLAN_RESUME_FOOTNOTE: &str = "The bed reheat from \u{201C}Restart and reheat the bed\u{201D} is what keeps this possible.";

/// The line "Restart and reheat the bed" sends. The hub always answers it with its card, and after the restart the hub
/// (not the app) sets the bed back to the print's temperature.
pub const RESTART_LINE: &str = "FIRMWARE_RESTART";

/// The command body for the two row actions that write to a printer. Anything else is not a printer command and is
/// refused before a request is made.
pub fn command_body(action: Action, expect_state: &str, confirm_token: Option<&str>) -> Result<Value, String> {
    match action {
        Action::Resume => Ok(crate::controls::request_body("resume", &json!({}), expect_state, confirm_token)),
        Action::RestartAndReheat => {
            Ok(crate::controls::request_body("gcode", &json!({ "line": RESTART_LINE }), expect_state, confirm_token))
        }
        _ => Err("That button does not send anything to a printer. Nothing was sent.".to_string()),
    }
}

fn offline(p: &Printer) -> bool {
    !p.online || p.state == State::Offline
}

fn can(p: &Printer, cap: &str) -> bool {
    p.capabilities.iter().any(|c| c == cap)
}

fn at(s: &Option<String>) -> Option<chrono::DateTime<chrono::Utc>> {
    s.as_deref().and_then(|t| chrono::DateTime::parse_from_rfc3339(t).ok()).map(|d| d.with_timezone(&chrono::Utc))
}

/// The alerts that are about the print this printer is doing NOW. Only while it is printing and the hub dated the job:
/// an old alert from an earlier print must not claim the printer needs him mid-print. Everything is still in the bell.
/// A stopped printer keeps every alert, because they are about the print that just stopped. An undated alert is kept.
pub fn about_the_current_print(p: &Printer) -> Vec<&Alert> {
    let started = if p.state == State::Printing { p.job.as_ref().and_then(|j| at(&j.started_at)) } else { None };
    match started {
        None => p.alerts.iter().collect(),
        Some(s) => {
            let from = s - chrono::Duration::seconds(ALERT_LEAD_IN_S);
            p.alerts.iter().filter(|a| at(&a.at).map(|t| t >= from).unwrap_or(true)).collect()
        }
    }
}

/// A live alert that is not a plain notice. A level this app does not know counts: ignoring an alert is the wrong way
/// to be wrong. A missing level does not.
pub fn is_serious(a: &Alert) -> bool {
    a.is_live() && a.level.as_deref().map(|l| l != "info").unwrap_or(false)
}

/// The live alert that says Klipper shut the printer down and it needs a restart: the hub's `printer_shutdown` kind
/// (mid-print) or a `klippy-*` driver alert (a fault while idle, which the hub also refuses to start a print through).
/// Offered a restart on ANY state, because the message tells him to restart and a message with no button is a dead end
/// (review, C3/C4/C37). Only for a printer that takes a typed line, the same condition as the Error row.
fn shutdown_alert<'a>(p: &'a Printer, live: &[&'a Alert]) -> Option<&'a Alert> {
    if !can(p, "gcode_console") {
        return None;
    }
    live.iter().copied().find(|a| a.is_live() && (a.kind.as_deref() == Some(PRINTER_SHUTDOWN_KIND) || a.id.as_deref().map_or(false, |i| i.starts_with("klippy-"))))
}

fn progress_note(p: &Printer) -> Option<String> {
    p.job.as_ref()?;
    let pct = crate::status::percent(p).map(|v| format!("{v}%"));
    match (crate::status::layer_text_of(p), pct) {
        (Some(l), Some(pc)) => Some(format!("{l} · {pc}")),
        (Some(l), None) => Some(l),
        (None, pc) => pc,
    }
}

/// Every row, errors first, then paused, then went-offline, then plain alerts; screen order within each.
pub fn items(printers: &[Printer], dropped_offline: &HashSet<String>) -> Vec<Item> {
    let mut out: Vec<Item> = Vec::new();
    for p in printers {
        let item = |kind, message: String, actions| Item {
            printer_id: p.id.clone(),
            printer_name: p.display_name(),
            kind,
            message,
            progress_note: if kind == Kind::WentOffline { None } else { progress_note(p) },
            expect_state: crate::controls::state_word(p.state).to_string(),
            actions,
        };
        if offline(p) {
            if dropped_offline.contains(&p.id) {
                out.push(item(Kind::WentOffline, "Lost contact. It was online a moment ago.".into(), vec![Action::Retry, Action::Dismiss]));
            }
            continue;
        }
        let mut serious: Vec<&Alert> = about_the_current_print(p).into_iter().filter(|a| is_serious(a)).collect();
        serious.sort_by(|a, b| at(&b.at).cmp(&at(&a.at)));
        let latest = serious.first().and_then(|a| a.text.clone()).filter(|t| !t.trim().is_empty());
        let has_camera = !p.cameras.is_empty();
        let has_live = p.alerts.iter().any(|a| a.is_live());
        match p.state {
            State::Error => {
                let mut actions = Vec::new();
                let shutdown = serious.iter().find(|a| a.kind.as_deref() == Some(PRINTER_SHUTDOWN_KIND));
                if shutdown.is_some() && can(p, "gcode_console") {
                    actions.push(Action::RestartAndReheat);
                    actions.push(Action::PlanResume);
                } else if shutdown_alert(p, &about_the_current_print(p)).is_some() {
                    actions.push(Action::RestartAndReheat);
                }
                if has_camera {
                    actions.push(Action::OpenCamera);
                }
                if has_live {
                    actions.push(Action::ClearAlerts);
                }
                let msg = shutdown.and_then(|a| a.text.clone()).or(latest).unwrap_or_else(|| "Stopped with an error.".into());
                out.push(item(Kind::Error, msg, actions));
            }
            State::Paused => {
                let mut actions = Vec::new();
                if can(p, "resume") {
                    actions.push(Action::Resume);
                }
                if shutdown_alert(p, &about_the_current_print(p)).is_some() {
                    actions.push(Action::RestartAndReheat);
                }
                if has_camera {
                    actions.push(Action::OpenCamera);
                }
                out.push(item(Kind::Paused, latest.unwrap_or_else(|| "Paused, waiting for you.".into()), actions));
            }
            _ => {
                let stopped = shutdown_alert(p, &about_the_current_print(p));
                let Some(text) = latest.or_else(|| stopped.and_then(|a| a.text.clone()).filter(|t| !t.trim().is_empty())) else { continue };
                let mut actions = Vec::new();
                if stopped.is_some() {
                    actions.push(Action::RestartAndReheat);
                }
                if has_camera {
                    actions.push(Action::OpenCamera);
                }
                actions.push(Action::ClearAlerts);
                out.push(item(Kind::Alert, text, actions));
            }
        }
    }
    let rank = |k: Kind| match k {
        Kind::Error => 0,
        Kind::Paused => 1,
        Kind::WentOffline => 2,
        Kind::Alert => 3,
    };
    out.sort_by_key(|i| rank(i.kind)); // stable: screen order within a kind
    out
}

/// Which printers went from online to offline since the app last saw them, until they come back or he dismisses the
/// row. The phone's `OfflineWatch.update`, kept in the app's memory between polls.
#[derive(Debug, Default)]
pub struct OfflineWatch {
    seen_offline: std::collections::HashMap<String, bool>,
    pub dropped: HashSet<String>,
}

impl OfflineWatch {
    pub fn update(&mut self, printers: &[Printer]) {
        self.dropped.retain(|id| printers.iter().find(|p| &p.id == id).map(offline).unwrap_or(false));
        for p in printers {
            if offline(p) && self.seen_offline.get(&p.id) == Some(&false) {
                self.dropped.insert(p.id.clone());
            }
        }
        self.seen_offline = printers.iter().map(|p| (p.id.clone(), offline(p))).collect();
    }

    pub fn dismiss(&mut self, id: &str) {
        self.dropped.remove(id);
    }
}

#[cfg(test)]
mod tests;
