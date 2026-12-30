//! THE PRINTER CONSOLE: the phone's `ConsoleView` (`PrinterPilot/Features/Console/ConsoleView.swift`) on the desktop.
//! Type a G-code line or a macro, or press a quick button; the line goes to the hub; the printer's reply is shown
//! under it, newest last. Every word and every decision is here; `src/Console.tsx` draws.
//!
//! RULES THIS FILE KEEPS, each one the phone's
//!
//! * **The hub decides, the app never does.** There is no allowlist here and no list of dangerous words. A line
//!   goes to the hub as the `gcode` action and the hub's safety profile (`executor.py`, `safety_profiles.json`)
//!   decides whether it passes, needs a card, or is refused. The quick buttons that are coloured as asking first
//!   (M112, FIRMWARE_RESTART) are coloured, exactly as on the phone, and are NOT asked about in the app: the hub
//!   cards them in every state.
//! * **One write, to `POST /v1/printers/{id}/commands`**, with `{"action": "gcode", "args": {"line": ...},
//!   "expect_state": <the state the screen shows>}` -- the body the phone's `PrinterCommandModel` encodes. Nothing
//!   is sent until the customer presses send (or a quick button); opening, polling and typing are reads or nothing.
//! * **A card is the hub's, in the hub's words, and needs a second press.** "Do it" resends the IDENTICAL request
//!   (same line, same `expect_state`) plus the hub's `confirm_token`. A console line is never auto-confirmed: unlike
//!   cancel and skip-objects on the controls card, nothing here was asked about in the app first.
//! * **The printer's reply is shown**: the hub's `response` text, or "ok" when the printer said nothing, as the phone.
//!   A refusal is the hub's own sentence. A cancelled card leaves "Cancelled. Nothing was sent." in the history.
//! * **History is per console session, like the phone's**: it lives in the open screen and goes when it closes.
//! * **Offered only where the driver declares `gcode_console`**, and not while the printer is offline -- the same
//!   two conditions the phone's `PrinterToolRow.offered` and `ConsoleView.choices` use.
//!
//! WHAT THE PHONE DOES NOT DO, so neither does this: it does not filter print-start lines. A raw `SDCARD_PRINT_FILE`
//! typed into the console goes to the hub's commands route like any other line; the hub's start-line-to-proposal
//! conversion is on the CHAT path only (`chat/printer_tools.py`), and the commands route answers a start line with a card
//! mid-print, or sends it when the printer is free (with the U1's tool-map check). The app shows that answer.

use serde::Serialize;
use serde_json::{json, Value};

use crate::controls::{self, Card, Outcome};
use crate::model::{Printer, State};

/// The phone's `ConsoleModel.quickCommands`, in its order: (label, line, asks first). "Asks first" only colours
/// the button; whether it really asks is the hub's decision.
pub const QUICK_COMMANDS: [(&str, &str, bool); 7] = [
    ("G28", "G28", false),
    ("M220 S100", "M220 S100", false),
    ("M112", "M112", true),
    ("STATUS", "STATUS", false),
    ("GET_POSITION", "GET_POSITION", false),
    ("QUERY_ENDSTOPS", "QUERY_ENDSTOPS", false),
    ("FIRMWARE_RESTART", "FIRMWARE_RESTART", true),
];

pub const CAPABILITY: &str = "gcode_console";
pub const SAFETY_NOTE: &str =
    "Commands go through the hub's safety checks. Anything off the printer's safe list during a print asks you first.";
pub const EMPTY_NOTE: &str = "Type a command, or press a quick button.";
pub const PLACEHOLDER: &str = "G-code or macro";
/// The phone's `PrinterToolRow.console` subtitle, under "Console" on the printer screen.
pub const ROW_SUBTITLE: &str = "G-code through the hub's safety checks";
/// The phone's `PrinterCommandModel.decline()`.
pub const DECLINED: &str = "Cancelled. Nothing was sent.";
/// The phone's `PrinterCommandModel.stateChangedError`.
pub const STATE_CHANGED: &str = "The printer changed state. Nothing was sent.";
/// What the phone writes under a line the printer accepted without a word.
pub const OK_REPLY: &str = "ok";

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct QuickCommand {
    pub label: String,
    pub line: String,
    pub asks_first: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ConsoleChoice {
    pub id: String,
    pub label: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ConsoleView {
    pub printer_id: String,
    pub title: String,
    /// False: no console is drawn for this printer, and `note` says why.
    pub offered: bool,
    pub note: Option<String>,
    /// The hub's word for the state on screen. Sent back as `expect_state` with every line.
    pub expect_state: String,
    pub state_label: String,
    pub safety_note: String,
    pub empty_note: String,
    pub placeholder: String,
    pub row_subtitle: String,
    pub quick: Vec<QuickCommand>,
    /// Every other printer with a console, for switching without leaving (the phone's segmented picker). Empty when
    /// there is only this one.
    pub choices: Vec<ConsoleChoice>,
}

/// One line of the history: what was sent, and what came back.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Entry {
    pub at_text: String,
    pub command: String,
    pub response: String,
    pub is_error: bool,
}

/// A card the hub raised for a line: shown in its words; "Do it" sends `line` again with `token` and the SAME
/// `expect_state`, because the hub bound the token to exactly that.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PendingCard {
    pub line: String,
    pub expect_state: String,
    pub token: String,
    pub card: Card,
    pub expires_in_s: u64,
    /// The phone's card footer.
    pub scope_note: String,
}

pub const SCOPE_NOTE: &str = "This approval is only good for this printer, in its current state, for about a minute.";

/// The hub's answer to one send, as the screen needs it: a card to show, a history line to add, or both empty.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ConsoleAnswer {
    pub card: Option<PendingCard>,
    pub entry: Option<Entry>,
    /// True when the screen should re-read the printer (anything but a card): the phone's `onChanged`.
    pub reload: bool,
}

fn has(p: &Printer, cap: &str) -> bool {
    p.capabilities.iter().any(|c| c == cap)
}

fn is_offline(p: &Printer) -> bool {
    !p.online || p.state == State::Offline
}

/// The phone's two conditions: the driver declares the console, and the printer can be reached.
pub fn is_offered(p: &Printer) -> bool {
    has(p, CAPABILITY) && !is_offline(p)
}

fn display_name(p: &Printer) -> String {
    if p.name.trim().is_empty() { p.id.clone() } else { p.name.clone() }
}

pub fn build(p: &Printer, all: &[Printer]) -> ConsoleView {
    let offered = is_offered(p);
    let note = if offered {
        None
    } else if !has(p, CAPABILITY) {
        Some(format!("{} does not take typed commands from PrinterPilot.", display_name(p)))
    } else {
        Some(format!("{} cannot be reached right now, so nothing can be sent to it.", display_name(p)))
    };
    let choices: Vec<ConsoleChoice> = all
        .iter()
        .filter(|x| is_offered(x))
        .map(|x| ConsoleChoice { id: x.id.clone(), label: display_name(x) })
        .collect();
    ConsoleView {
        printer_id: p.id.clone(),
        title: format!("Console: {}", display_name(p)),
        offered,
        note,
        expect_state: controls::state_word(if is_offline(p) { State::Offline } else { p.state }).to_string(),
        state_label: if is_offline(p) { State::Offline.label() } else { p.state.label() }.to_string(),
        safety_note: SAFETY_NOTE.to_string(),
        empty_note: EMPTY_NOTE.to_string(),
        placeholder: PLACEHOLDER.to_string(),
        row_subtitle: ROW_SUBTITLE.to_string(),
        quick: if offered {
            QUICK_COMMANDS
                .iter()
                .map(|(label, line, asks)| QuickCommand { label: label.to_string(), line: line.to_string(), asks_first: *asks })
                .collect()
        } else {
            Vec::new()
        },
        choices: if offered && choices.len() > 1 { choices } else { Vec::new() },
    }
}

/// The phone's `ConsoleModel.send` guard: the line trimmed of surrounding whitespace, or nothing to send.
pub fn line_to_send(text: &str) -> Option<String> {
    let t = text.trim();
    if t.is_empty() { None } else { Some(t.to_string()) }
}

/// The body of `POST /v1/printers/{id}/commands` for one console line.
pub fn request_body(line: &str, expect_state: &str, confirm_token: Option<&str>) -> Value {
    controls::request_body("gcode", &json!({ "line": line }), expect_state, confirm_token)
}

/// What one hub answer does to the screen. `at_text` is the time the line is stamped with.
pub fn answer(line: &str, expect_state: &str, outcome: Outcome, at_text: &str) -> ConsoleAnswer {
    let entry = |response: String, is_error: bool| Entry {
        at_text: at_text.to_string(),
        command: line.to_string(),
        response,
        is_error,
    };
    match outcome {
        Outcome::Sent { response } => ConsoleAnswer {
            card: None,
            entry: Some(entry(response.unwrap_or_else(|| OK_REPLY.to_string()), false)),
            reload: true,
        },
        Outcome::StateChanged { .. } => {
            ConsoleAnswer { card: None, entry: Some(entry(STATE_CHANGED.to_string(), true)), reload: true }
        }
        Outcome::NeedsConfirm { token, card, expires_in_s } => ConsoleAnswer {
            card: Some(PendingCard {
                line: line.to_string(),
                expect_state: expect_state.to_string(),
                token,
                card,
                expires_in_s,
                scope_note: SCOPE_NOTE.to_string(),
            }),
            entry: None,
            reload: false,
        },
        Outcome::Refused { message } | Outcome::KillSwitch { message } => {
            ConsoleAnswer { card: None, entry: Some(entry(message, true)), reload: false }
        }
    }
}

/// A failure to reach the hub at all, as a history line (the phone records `error.localizedDescription`).
pub fn failed(line: &str, message: &str, at_text: &str) -> ConsoleAnswer {
    ConsoleAnswer {
        card: None,
        entry: Some(Entry { at_text: at_text.to_string(), command: line.to_string(), response: message.to_string(), is_error: true }),
        reload: false,
    }
}

/// "Cancel" on a card: nothing is sent, and the history says so.
pub fn declined(line: &str, at_text: &str) -> Entry {
    Entry { at_text: at_text.to_string(), command: line.to_string(), response: DECLINED.to_string(), is_error: true }
}

/// The time a history line is stamped with, as the phone shows it (hours, minutes, seconds, local time).
pub fn now_text() -> String {
    chrono::Local::now().format("%H:%M:%S").to_string()
}

// ------------------------------------------------------------------------------------ through the hub

/// The console for one printer. A READ: one `GET /v1/printers` (the picker needs the others too).
pub async fn view_in(state: &crate::AppState, printer_id: &str) -> Result<ConsoleView, String> {
    let printers = crate::with_hub(state, |h| async move { h.printers().await }).await?;
    let p = printers
        .iter()
        .find(|p| p.id == printer_id)
        .ok_or_else(|| "That printer is not on your hub any more.".to_string())?;
    Ok(build(p, &printers))
}

/// THE ONE WRITE: one line to `POST /v1/printers/{id}/commands`. `expect_state` is the state the screen showed;
/// `confirm_token` is present only when the customer pressed "Do it" on the hub's card for this same line and state.
/// `Ok(None)` = nothing to send (an empty line), and nothing was sent.
pub async fn send_in(
    state: &crate::AppState,
    printer_id: &str,
    expect_state: &str,
    line: &str,
    confirm_token: Option<&str>,
    at_text: &str,
) -> Result<Option<ConsoleAnswer>, String> {
    let Some(line) = line_to_send(line) else { return Ok(None) };
    if expect_state.is_empty() {
        return Err("The app did not know what state the printer was in, so nothing was sent.".to_string());
    }
    let body = request_body(&line, expect_state, confirm_token);
    let pid = printer_id.to_string();
    let sent = crate::with_hub(state, move |h| {
        let (pid, body) = (pid.clone(), body.clone());
        async move { h.command(&pid, &body).await }
    })
    .await;
    Ok(Some(match sent {
        Ok((status, reply)) => answer(&line, expect_state, controls::interpret(status, &reply), at_text),
        Err(message) => failed(&line, &message, at_text),
    }))
}

#[cfg(test)]
mod tests;
