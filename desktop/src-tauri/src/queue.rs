//! THE QUEUE, in words: what the Queue tab says about the list of what to print NEXT.
//!
//! A port of what the phone's Jobs tab does with `GET /v1/queue`: `QueueText` (the sentences),
//! `QueueTransfer` (how far a send has got) and the Ready / Up next blocks of `JobsView`. Every
//! sentence and every number is decided here; the webview draws.
//!
//! THE RULES THIS FILE KEEPS, the same ones `jobs.rs` and `printer_detail.rs` keep:
//!
//! * **Nothing is drawn that the hub did not record.** No placeholder rows, no guessed status. An
//!   entry with no transfer says nothing about sending; one with no problem shows none.
//! * **A failure is quoted, not diagnosed.** A problem on an entry, a refused send and a refused
//!   remove or reorder are the hub's own `reason` and `fix`, joined, never re-worded.
//! * **A failing part does not take the screen.** The printers list is only used for names; when it
//!   cannot be read the queue still draws, and says so in the hub's words.
//!
//! WHAT THIS SCREEN CAN START, and what that means. The Ready card carries the phone's "Start" and "Send
//! anyway" buttons. "Starting a print is the user's alone" governs AGENTS acting on their own; a button the
//! owner presses is the owner deciding, as the Files "Print this file" sheet has always been. So the buttons
//! are here, and nothing starts without a press: this file only decides which one is offered and what the
//! hub's refusal says (`start_refusal`). "Send anyway" is offered after, and only after, the hub's
//! pre-flight STOP has been shown, exactly as on the phone. Reordering and removing a queued job change the
//! hub's list and nothing on a printer (the hub's `remove` deletes only its own copy of the file), and both
//! use routes the phone already uses.
//!
//! THREAT MODEL, stated so nobody reviews it against one it never claimed: this guards against
//! ACCIDENTS (a button that starts a print by mistake, a sentence the app made up). It is not a
//! defence against a hub that lies.

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::jobs::Tone;

// ------------------------------------------------------------------------------------- the wire
// What `GET /v1/queue` sends. Only the keys this screen reads are declared; the wire-contract test
// below fails when the hub sends a populated key that is neither read here nor listed with a reason.

#[derive(Debug, Default, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireSnapshot {
    #[serde(default)]
    entries: Vec<WireEntry>,
    #[serde(default)]
    ready: Vec<WireReady>,
    /// Absent on a hub from before named queues: that is "update the hub", never "no queues".
    #[serde(default)]
    queues: Option<Vec<WireQueue>>,
    #[serde(default)]
    forecast: Option<WireForecast>,
}

#[derive(Debug, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireQueue {
    id: String,
    #[serde(default)]
    name: String,
    /// `"all"` or a list of printer ids.
    #[serde(default)]
    printers: Value,
    #[serde(default)]
    all_printers: bool,
    #[serde(default)]
    entry_ids: Vec<String>,
    #[serde(default)]
    implicit: bool,
}

#[derive(Debug, Default, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireForecast {
    #[serde(default)]
    queues: Vec<WireQueueForecast>,
    #[serde(default)]
    printers: Vec<WirePrinterForecast>,
    #[serde(default)]
    basis: String,
}

#[derive(Debug, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireQueueForecast {
    queue_id: String,
    #[serde(default)]
    done_by: Option<String>,
    /// When the jobs that DO have a time finish, while others do not. Optional: an older hub omits it.
    #[serde(default)]
    timed_done_by: Option<String>,
    #[serde(default)]
    note: Option<String>,
}

#[derive(Debug, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WirePrinterForecast {
    printer_id: String,
    #[serde(default)]
    next_entry_id: Option<String>,
}

#[derive(Debug, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WirePlan {
    #[serde(default)]
    printer_name: Option<String>,
    #[serde(default)]
    time_s: Option<f64>,
    #[serde(default)]
    time_basis: Option<String>,
    #[serde(default)]
    grams: Option<f64>,
    #[serde(default)]
    done_at: Option<String>,
    #[serde(default)]
    colours: Option<WireColours>,
    #[serde(default)]
    needs: Option<String>,
    #[serde(default)]
    warnings: Vec<String>,
}

#[derive(Debug, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireColours {
    #[serde(default)]
    rows: Vec<WireColourRow>,
    #[serde(default)]
    note: Option<String>,
}

#[derive(Debug, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireColourRow {
    #[serde(default)]
    need: WireSwatch,
    #[serde(default)]
    loaded: Option<WireLoaded>,
    #[serde(default, rename = "match")]
    matched: Option<WireMatch>,
}

#[derive(Debug, Default, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireSwatch {
    #[serde(default)]
    hex: Option<String>,
    #[serde(default, rename = "type")]
    kind: Option<String>,
}

#[derive(Debug, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireLoaded {
    #[serde(default)]
    hex: Option<String>,
    #[serde(default)]
    name: Option<String>,
}

#[derive(Debug, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireMatch {
    #[serde(default)]
    band: Option<String>,
}

#[derive(Debug, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireEntry {
    id: String,
    #[serde(default)]
    name: String,
    #[serde(default)]
    size_bytes: u64,
    #[serde(default)]
    target_printer: Option<String>,
    #[serde(default)]
    prepared_for: Option<WirePreparedFor>,
    #[serde(default)]
    problem: Option<WireProblem>,
    #[serde(default)]
    transfer: Option<WireTransfer>,
    #[serde(default)]
    kind: Option<String>,
    #[serde(default)]
    queue_id: Option<String>,
    /// Absent = startable (an older hub only ever held files).
    #[serde(default)]
    startable: Option<bool>,
    #[serde(default)]
    library_id: Option<String>,
    #[serde(default)]
    url: Option<String>,
    #[serde(default)]
    site: Option<String>,
    #[serde(default)]
    plan: Option<WirePlan>,
    /// Why a job that could start has no Start offered ("Can't start yet: SV08 Max is printing."). Absent on a hub that
    /// does not send it: then nothing is shown, never a guess.
    #[serde(default)]
    blocked_reason: Option<String>,
    /// THIS JOB CANNOT START AS IT IS, and its queue waits behind it (decision 3b). Absent on an older hub.
    #[serde(default)]
    stuck: Option<WireStuck>,
}

#[derive(Debug, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireStuck {
    #[serde(default)]
    reason: String,
    #[serde(default)]
    fix: String,
    /// `prepare_again` or `remove`.
    #[serde(default)]
    fix_action: String,
}

#[derive(Debug, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WirePreparedFor {
    #[serde(default)]
    printer_id: Option<String>,
    #[serde(default)]
    name: String,
    #[serde(default)]
    brand: String,
    #[serde(default)]
    model: String,
}

#[derive(Debug, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireProblem {
    #[serde(default)]
    reason: String,
    #[serde(default)]
    fix: String,
}

#[derive(Debug, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireTransfer {
    #[serde(default)]
    printer_name: String,
    #[serde(default)]
    state: String,
    #[serde(default)]
    sent_bytes: u64,
    #[serde(default)]
    total_bytes: u64,
    #[serde(default)]
    reason: String,
    #[serde(default)]
    fix: String,
    #[serde(default)]
    preflight: Option<WirePreflight>,
}

#[derive(Debug, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WirePreflight {
    #[serde(default)]
    look: Vec<WireFinding>,
    #[serde(default)]
    skipped: Vec<WireFinding>,
}

#[derive(Debug, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireFinding {
    #[serde(default)]
    sentence: String,
}

#[derive(Debug, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
struct WireReady {
    entry_id: String,
    #[serde(default)]
    message: String,
    /// The printer the phone's Start button sends to. Read for that and nothing else.
    #[serde(default)]
    printer_id: String,
    #[serde(default)]
    queue_name: Option<String>,
}

// ------------------------------------------------------------------------------------- the view

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TransferLine {
    pub text: String,
    /// 0..1, present only while the file is going across. The webview scales it to a bar.
    pub progress: Option<f64>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Note {
    pub text: String,
    pub tone: Tone,
}

/// "SV08 Max is free. Start Owl Nightlight?" The hub writes the sentence; the card has Start under it.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ReadyRow {
    pub entry_id: String,
    /// Where Start sends it: the printer the hub said is free.
    pub printer_id: String,
    /// The phone's `busy`: a send is in flight, so Start is shown but cannot be pressed.
    pub busy: bool,
    pub message: String,
    pub transfer: Option<TransferLine>,
    pub notes: Vec<Note>,
    /// Why the last Start did not happen, in the hub's words; absent when nothing is recorded.
    pub problem: Option<String>,
    /// The phone's standing caption, shown only when there is nothing else to say.
    pub caption: Option<String>,
    /// Which of his queues offered it ("From Fast printers"), when the hub says.
    pub queue_name: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct EntryRow {
    pub id: String,
    pub position: usize,
    pub name: String,
    pub target: String,
    pub size_text: String,
    pub transfer: Option<TransferLine>,
    pub problem: Option<String>,
    pub can_move_up: bool,
    pub can_move_down: bool,
    /// False while the hub is sending this job: the hub refuses to remove it then, so no button is offered.
    pub can_remove: bool,
    /// The queue it is in. `None` on a hub from before named queues.
    pub queue_id: Option<String>,
    /// "file", "printer_file", "model" or "link".
    pub kind: String,
    /// False for a model or link: it cannot start until it is prepared. Start is never offered for it.
    pub startable: bool,
    /// What has to happen before it can print, in the hub's words; set exactly when `startable` is false.
    pub needs: Option<String>,
    /// A Library model that can be sent to Prepare.
    pub library_id: Option<String>,
    pub url: Option<String>,
    pub site: Option<String>,
    pub plan: Option<PlanView>,
    /// The hub's own reason this job has no Start offered, when it sent one.
    pub blocked_reason: Option<String>,
    /// The printer this job's queue prints on, when it is exactly one (the hub's `target_printer`). Jobs groups by it.
    pub target_printer_id: Option<String>,
    /// The printer the file was prepared for (the hub's `prepared_for.printer_id`). A refused job in a queue that prints on
    /// several printers has no `target_printer_id`, and its "Try again" starts it on this one; without it the row was left
    /// with Remove as the only way out (found by the Mac UX sweep).
    pub prepared_for_printer_id: Option<String>,
    /// This job cannot start as it is, and nothing behind it in its queue will (decision 3b). Its row carries the fix
    /// and Remove; there is no "skip to the next job".
    pub stuck: Option<StuckView>,
}

/// A stuck job's row: why, and the ONE fix button. Remove is always on the row as well, so a fix that IS removing it
/// has no second button (`fix_button` is None then).
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct StuckView {
    pub reason: String,
    pub fix: Option<String>,
    pub fix_button: Option<FixButton>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct FixButton {
    /// "prepare_again": open the model page on that model for that printer.
    pub action: String,
    pub label: String,
}

/// The stuck row's words and button, from the hub's `stuck`. An action this app does not know is no button (its fix
/// sentence still shows), never a guess.
fn stuck_view(s: &WireStuck) -> Option<StuckView> {
    let reason = s.reason.trim().to_string();
    if reason.is_empty() {
        return None;
    }
    let cold = {
        let r = reason.to_lowercase();
        r.contains("bed") && (r.contains("50") || r.contains("°"))
    };
    let fix_button = match s.fix_action.as_str() {
        "prepare_again" => Some(FixButton {
            action: "prepare_again".into(),
            label: if cold { "Prepare again at 50° or more".into() } else { "Prepare again".into() },
        }),
        // A Start the printer refused (hub): "Try again" is the queue's own Start for that job, nothing new.
        "retry" => Some(FixButton { action: "retry".into(), label: "Try again".into() }),
        _ => None,
    };
    Some(StuckView { reason, fix: Some(s.fix.trim().to_string()).filter(|f| !f.is_empty()), fix_button })
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PlanView {
    pub printer_name: Option<String>,
    /// "3h 20m on SV08 Max". Absent when the hub does not know a time; never guessed.
    pub time_text: Option<String>,
    pub time_basis: Option<String>,
    pub grams_text: Option<String>,
    pub done_text: Option<String>,
    pub colours: Vec<ColourPair>,
    pub colour_note: Option<String>,
    pub warnings: Vec<String>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ColourPair {
    /// `#RRGGBB` or nothing: anything else the hub sent is dropped, never put in a style.
    pub need_hex: Option<String>,
    pub need_type: Option<String>,
    pub loaded_hex: Option<String>,
    pub loaded_name: Option<String>,
    /// False only when the hub's own match says the loaded reel is a poor fit.
    pub fits: bool,
}

/// One of his queues, with the rows in it.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct QueueSection {
    pub id: String,
    pub name: String,
    /// "Feeds SV08 Max and Snapmaker U1", "Feeds all printers", "Not linked to a printer yet".
    pub feeds_text: String,
    pub all_printers: bool,
    pub printer_ids: Vec<String>,
    /// "Everything done by Tue 21 Oct, 14:20", or the hub's own reason there is no time. Absent for an empty queue.
    pub done_text: Option<String>,
    pub implicit: bool,
    pub entry_ids: Vec<String>,
}

/// A queue he can pick, for "Add to queue" and "Move to".
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct QueueChoice {
    pub id: String,
    pub name: String,
    pub feeds_text: String,
    /// The queue feeds every printer.
    pub feeds_all: bool,
    /// The printer ids it feeds, when not all. A file already ON a printer can only go in a queue that feeds that printer.
    pub feeds: Vec<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct EmptyView {
    pub title: String,
    pub message: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct QueueView {
    pub ready: Vec<ReadyRow>,
    /// Every job, flat, in the hub's order. Each queue's `entry_ids` picks its own out, numbered from 1 within it.
    pub entries: Vec<EntryRow>,
    /// His queues in his order. On a hub from before named queues: one section holding every job.
    pub queues: Vec<QueueSection>,
    /// Said once at the top: the assumption behind every "done by". Absent when the hub sent no forecast.
    pub forecast_basis: Option<String>,
    /// Set when the hub has no named queues: "update the hub". Managing queues is not offered then.
    pub old_hub: Option<String>,
    /// Set when there are no entries: what the queue is FOR, not only that it is empty.
    pub empty: Option<EmptyView>,
    /// Set when the printers list could not be read. Names fall back; the hub's sentence is quoted.
    pub printers_note: Option<String>,
}

// ------------------------------------------------------------------------------------- words

pub const EMPTY_TITLE: &str = "Nothing lined up yet";
/// The phone's `QueueText.emptyMessage`, word for word. It used to have the sentence about the Add button taken out, because
/// this screen had none and a message pointing at one would have been a dead end; it has one now ("Add a file").
pub const EMPTY_MESSAGE: &str = "The queue is your list of what to print next. Add a file you have prepared, and when a printer is free, the app asks if you want to start it. It never starts a print on its own, because only you can see whether the bed is clear.";
pub const BED_CAPTION: &str = "Check the bed is clear first.";

/// Modelled on the phone's `ByteCountFormatter` (file style, KB/MB/GB): decimal units, one decimal place under 10.
pub fn size_text(bytes: u64) -> String {
    let b = bytes as f64;
    let (v, unit) = if b >= 1e9 {
        (b / 1e9, "GB")
    } else if b >= 1e6 {
        (b / 1e6, "MB")
    } else {
        (b / 1e3, "KB")
    };
    if v < 10.0 {
        let one = format!("{v:.1}");
        format!("{} {unit}", one.strip_suffix(".0").unwrap_or(&one))
    } else {
        format!("{} {unit}", v.round() as u64)
    }
}

fn percent(progress: f64) -> String {
    format!("{}%", (progress.clamp(0.0, 1.0) * 100.0).round() as u32)
}

fn join(reason: &str, fix: &str) -> String {
    [reason, fix].iter().filter(|s| !s.is_empty()).copied().collect::<Vec<_>>().join(" ")
}

/// Where this job will print: the phone's `QueueText.target`.
fn target_text(e: &WireEntry, printers: &[(String, String)]) -> String {
    if let Some(id) = &e.target_printer {
        let name = printers
            .iter()
            .find(|(pid, _)| pid == id)
            .map(|(_, n)| n.as_str())
            .filter(|n| !n.is_empty())
            .or_else(|| e.prepared_for.as_ref().map(|p| p.name.as_str()).filter(|n| !n.is_empty()))
            .unwrap_or("the printer you picked");
        return format!("Prints on {name}");
    }
    if let Some(pf) = &e.prepared_for {
        let kind = [pf.brand.as_str(), pf.model.as_str()].iter().filter(|s| !s.is_empty()).copied().collect::<Vec<_>>().join(" ");
        if !kind.is_empty() {
            return format!("Prints on any {kind}");
        }
    }
    "Prints on any printer that can take it".to_string()
}

#[derive(PartialEq, Clone, Copy)]
enum SendState {
    Checking,
    Uploading,
    Starting,
    Started,
    Refused,
    Failed,
    Unknown,
}

fn state_of(t: &WireTransfer) -> SendState {
    match t.state.as_str() {
        "checking" => SendState::Checking,
        "uploading" => SendState::Uploading,
        "starting" => SendState::Starting,
        "started" => SendState::Started,
        "refused" => SendState::Refused,
        "failed" => SendState::Failed,
        // A state this app does not know is treated as finished, so the screen can never wait for ever.
        _ => SendState::Unknown,
    }
}

fn is_active(t: &WireTransfer) -> bool {
    matches!(state_of(t), SendState::Checking | SendState::Uploading | SendState::Starting)
}

fn progress_of(t: &WireTransfer) -> f64 {
    if t.total_bytes > 0 {
        (t.sent_bytes as f64 / t.total_bytes as f64).clamp(0.0, 1.0)
    } else {
        0.0
    }
}

/// One line for a transfer in flight or finished; empty when there is nothing to say.
fn transfer_text(t: &WireTransfer) -> String {
    match state_of(t) {
        SendState::Checking => format!("Checking there is room on {}.", t.printer_name),
        SendState::Uploading => format!("Sending to {}, {}.", t.printer_name, percent(progress_of(t))),
        SendState::Starting => format!("Starting the print on {}.", t.printer_name),
        SendState::Started => format!("Started on {}.", t.printer_name),
        SendState::Refused | SendState::Failed => join(&t.reason, &t.fix),
        SendState::Unknown => String::new(),
    }
}

fn transfer_line(t: &WireTransfer) -> Option<TransferLine> {
    let text = transfer_text(t);
    if text.is_empty() {
        return None;
    }
    Some(TransferLine { text, progress: (state_of(t) == SendState::Uploading).then(|| progress_of(t)) })
}

/// What to show for an entry that did not start: a failed or refused send's words, else what the hub kept.
fn problem_text(e: &WireEntry) -> Option<String> {
    if let Some(t) = &e.transfer {
        if matches!(state_of(t), SendState::Refused | SendState::Failed) {
            let s = transfer_text(t);
            if !s.is_empty() {
                return Some(s);
            }
        }
    }
    let p = e.problem.as_ref()?;
    let s = join(&p.reason, &p.fix);
    (!s.is_empty()).then_some(s)
}

/// The warnings, then what could not be checked, as the phone's `Preflight.notesAfterSending`.
fn notes_after_sending(t: &WireTransfer) -> Vec<Note> {
    let Some(p) = &t.preflight else { return Vec::new() };
    p.look
        .iter()
        .map(|f| Note { text: f.sentence.clone(), tone: Tone::Warning })
        .chain(p.skipped.iter().map(|f| Note { text: f.sentence.clone(), tone: Tone::Neutral }))
        .filter(|n| !n.text.is_empty())
        .collect()
}

// ------------------------------------------------------------------------------------- building

/// `#RRGGBB` from what the hub sent (`#ff0000` or `ff0000`), or nothing. Nothing the hub sent is put in a style unchecked.
fn clean_hex(raw: &Option<String>) -> Option<String> {
    let h = raw.as_deref()?.trim().trim_start_matches('#');
    (h.len() == 6 && h.chars().all(|c| c.is_ascii_hexdigit())).then(|| format!("#{}", h.to_ascii_uppercase()))
}

fn grams_text(g: f64) -> String {
    if g >= 10.0 {
        format!("{} g", g.round() as u64)
    } else {
        let one = format!("{g:.1}");
        format!("{} g", one.strip_suffix(".0").unwrap_or(&one))
    }
}

fn plan_view<Tz: chrono::TimeZone>(p: &WirePlan, now: chrono::DateTime<chrono::Utc>, tz: &Tz) -> PlanView
where
    Tz::Offset: std::fmt::Display,
{
    let who = p.printer_name.as_deref().filter(|n| !n.is_empty());
    let time_text = p.time_s.filter(|t| *t > 0.0).map(|t| {
        let d = crate::jobs::duration(t);
        match who {
            Some(n) => format!("{d} on {n}"),
            None => d,
        }
    });
    let colours = p
        .colours
        .as_ref()
        .map(|c| {
            c.rows
                .iter()
                .map(|r| ColourPair {
                    need_hex: clean_hex(&r.need.hex),
                    need_type: r.need.kind.clone().filter(|t| !t.is_empty()),
                    loaded_hex: r.loaded.as_ref().and_then(|l| clean_hex(&l.hex)),
                    loaded_name: r.loaded.as_ref().and_then(|l| l.name.clone()).filter(|n| !n.is_empty()),
                    fits: r.matched.as_ref().and_then(|m| m.band.as_deref()) != Some("look"),
                })
                .collect()
        })
        .unwrap_or_default();
    PlanView {
        printer_name: who.map(str::to_string),
        time_text,
        time_basis: p.time_basis.clone().filter(|b| !b.is_empty()),
        grams_text: p.grams.filter(|g| *g > 0.0).map(grams_text),
        done_text: p.done_at.as_deref().and_then(crate::jobs::parse_ts).map(|d| format!("Done by {}", crate::finish_words::finish_or_date(d, now, tz))),
        colours,
        colour_note: p.colours.as_ref().and_then(|c| c.note.clone()).filter(|n| !n.is_empty()),
        warnings: p.warnings.iter().filter(|w| !w.is_empty()).cloned().collect(),
    }
}

/// "A", "A and B", "A, B and C".
fn name_list(names: &[String]) -> String {
    match names {
        [] => String::new(),
        [one] => one.clone(),
        [init @ .., last] => format!("{} and {}", init.join(", "), last),
    }
}

/// The caption under a queue's name, or "" when it would only say the name again. A queue called "SV08 Max" that feeds
/// the SV08 Max read "SV08 Max" over "Feeds SV08 Max"; "All printers" over "Feeds all printers" likewise. Compared
/// trimmed and case-insensitively, with or without the leading "Feeds ". "Feeds SV08 Max and Snapmaker U1" says
/// something the name does not, so it stays.
fn caption_unless_repeat(name: &str, caption: String) -> String {
    let n = name.trim().to_lowercase();
    let c = caption.trim().to_lowercase();
    let rest = c.strip_prefix("feeds ").unwrap_or(&c).trim();
    if !n.is_empty() && (c == n || rest == n) { String::new() } else { caption }
}

fn feeds_text(q: &WireQueue, names: &[(String, String)]) -> String {
    caption_unless_repeat(&q.name, feeds_text_full(q, names))
}

fn feeds_text_full(q: &WireQueue, names: &[(String, String)]) -> String {
    if q.all_printers || q.printers.as_str() == Some("all") {
        return "Feeds all printers".to_string();
    }
    let ids: Vec<&str> = q.printers.as_array().map(|a| a.iter().filter_map(Value::as_str).collect()).unwrap_or_default();
    if ids.is_empty() {
        return "Not linked to a printer yet".to_string();
    }
    let n: Vec<String> = ids
        .iter()
        .map(|id| names.iter().find(|(p, _)| p == id).map(|(_, n)| n.clone()).filter(|n| !n.is_empty()).unwrap_or_else(|| "a printer that is not here any more".to_string()))
        .collect();
    format!("Feeds {}", name_list(&n))
}

/// Shape the hub's `GET /v1/queue` answer, with times in this computer's zone. `printers` is `(id, name)` pairs, or the
/// hub's own sentence when the printers list could not be read.
pub fn build(snapshot: &Value, printers: Result<Vec<(String, String)>, String>) -> Result<QueueView, String> {
    build_in(snapshot, printers, &chrono::Local)
}

pub fn build_in<Tz: chrono::TimeZone>(snapshot: &Value, printers: Result<Vec<(String, String)>, String>, tz: &Tz) -> Result<QueueView, String>
where
    Tz::Offset: std::fmt::Display,
{
    build_at(snapshot, printers, chrono::Utc::now(), tz)
}

/// `build_in` with the present moment stated: the finish words depend on which day it is.
pub fn build_at<Tz: chrono::TimeZone>(snapshot: &Value, printers: Result<Vec<(String, String)>, String>, now: chrono::DateTime<chrono::Utc>, tz: &Tz) -> Result<QueueView, String>
where
    Tz::Offset: std::fmt::Display,
{
    let snap: WireSnapshot = serde_json::from_value(snapshot.clone())
        .map_err(|_| "The hub's answer about the queue could not be read. Try again in a moment.".to_string())?;
    let (names, printers_note) = match printers {
        Ok(p) => (p, None),
        Err(why) => (
            Vec::new(),
            Some(format!("Printer names could not be read, so some lines below name the printer less exactly. The hub said: {why}")),
        ),
    };

    // ---- his queues, each with the ids it holds in print order. A hub with no `queues` key gets ONE section holding
    // every job, and is told to update: it is never drawn as an empty set of queues.
    let old_hub = snap.queues.is_none().then(|| crate::hub::named::UPDATE_THE_HUB.to_string());
    let mut groups: Vec<(String, String, String, bool, Vec<String>, bool, Option<usize>)> = Vec::new();
    match &snap.queues {
        Some(qs) => {
            for (i, q) in qs.iter().enumerate() {
                let mut ids: Vec<String> = q.entry_ids.iter().filter(|id| snap.entries.iter().any(|e| &e.id == *id)).cloned().collect();
                if q.entry_ids.is_empty() {
                    ids = snap.entries.iter().filter(|e| e.queue_id.as_deref() == Some(q.id.as_str())).map(|e| e.id.clone()).collect();
                }
                groups.push((q.id.clone(), q.name.clone(), feeds_text(q, &names), q.all_printers || q.printers.as_str() == Some("all"), ids, q.implicit, Some(i)));
            }
            // A job in no queue the hub listed is still shown, in a section of its own.
            let placed: Vec<&String> = groups.iter().flat_map(|g| g.4.iter()).collect();
            let loose: Vec<String> = snap.entries.iter().filter(|e| !placed.contains(&&e.id)).map(|e| e.id.clone()).collect();
            if !loose.is_empty() {
                groups.push((String::new(), "Other jobs".to_string(), String::new(), false, loose, false, None));
            }
        }
        None => {
            if !snap.entries.is_empty() {
                groups.push((String::new(), "Up next".to_string(), String::new(), false, snap.entries.iter().map(|e| e.id.clone()).collect(), false, None));
            }
        }
    }

    let mut entries: Vec<EntryRow> = Vec::new();
    for e in &snap.entries {
        let group = groups.iter().find(|g| g.4.contains(&e.id));
        let (idx, len) = group.map_or((0, 1), |g| (g.4.iter().position(|x| x == &e.id).unwrap_or(0), g.4.len()));
        let active = e.transfer.as_ref().map_or(false, is_active);
        let startable = e.startable.unwrap_or(true);
        let plan = e.plan.as_ref();
        entries.push(EntryRow {
            id: e.id.clone(),
            position: idx + 1,
            name: e.name.clone(),
            target: target_text(e, &names),
            size_text: size_text(e.size_bytes),
            transfer: if active { e.transfer.as_ref().and_then(transfer_line) } else { None },
            problem: if active { None } else { problem_text(e) },
            can_move_up: idx > 0,
            can_move_down: idx + 1 < len,
            can_remove: !active,
            queue_id: e.queue_id.clone().or_else(|| group.map(|g| g.0.clone()).filter(|id| !id.is_empty())),
            kind: e.kind.clone().filter(|k| !k.is_empty()).unwrap_or_else(|| "file".to_string()),
            startable,
            needs: (!startable).then(|| plan.and_then(|p| p.needs.clone()).filter(|n| !n.is_empty()).unwrap_or_else(|| "Not prepared yet.".to_string())),
            library_id: e.library_id.clone().filter(|s| !s.is_empty()),
            url: e.url.clone().filter(|s| !s.is_empty()),
            site: e.site.clone().filter(|s| !s.is_empty()),
            plan: plan.map(|p| plan_view(p, now, tz)),
            blocked_reason: e.blocked_reason.clone().map(|r| r.trim().to_string()).filter(|r| !r.is_empty()),
            target_printer_id: e.target_printer.clone().filter(|t| !t.is_empty()),
            prepared_for_printer_id: e.prepared_for.as_ref().and_then(|p| p.printer_id.clone()).filter(|t| !t.is_empty()),
            stuck: e.stuck.as_ref().and_then(stuck_view),
        });
    }

    let forecast = snap.forecast.as_ref();
    let queues: Vec<QueueSection> = groups
        .into_iter()
        .map(|(id, name, feeds, all, ids, implicit, src)| {
            let wire = src.and_then(|i| snap.queues.as_ref().map(|q| &q[i]));
            let printer_ids = wire.and_then(|q| q.printers.as_array()).map(|a| a.iter().filter_map(Value::as_str).map(str::to_string).collect()).unwrap_or_default();
            let fq = forecast.and_then(|f| f.queues.iter().find(|q| q.queue_id == id));
            let done_text = if ids.is_empty() {
                None
            } else {
                match fq {
                    Some(f) => match f.done_by.as_deref().and_then(crate::jobs::parse_ts) {
                        Some(d) => Some(format!("Everything done by {}", crate::finish_words::finish_or_date(d, now, tz))),
                        // No finish for everything, but the timed jobs have one: say that, then the hub's own note.
                        None => match f.timed_done_by.as_deref().and_then(crate::jobs::parse_ts) {
                            Some(d) => Some(join(&format!("Done by {}.", crate::finish_words::finish_or_date(d, now, tz)), f.note.as_deref().unwrap_or(""))),
                            None => f.note.clone().filter(|n| !n.is_empty()),
                        },
                    },
                    None => None,
                }
            };
            QueueSection { id, name, feeds_text: feeds, all_printers: all, printer_ids, done_text, implicit, entry_ids: ids }
        })
        .collect();

    let ready = snap
        .ready
        .iter()
        .map(|r| {
            let e = snap.entries.iter().find(|e| e.id == r.entry_id);
            let t = e.and_then(|e| e.transfer.as_ref());
            // The phone's order: a live or just-started send first, else why the last Start failed,
            // else the standing caption. Only a send's own state decides which.
            let showing_send = t.map_or(false, |t| is_active(t) || state_of(t) == SendState::Started);
            let problem = if showing_send { None } else { e.and_then(problem_text) };
            ReadyRow {
                entry_id: r.entry_id.clone(),
                printer_id: r.printer_id.clone(),
                busy: t.map_or(false, is_active),
                message: r.message.clone(),
                transfer: if showing_send { t.and_then(transfer_line) } else { None },
                notes: if showing_send { t.map(notes_after_sending).unwrap_or_default() } else { Vec::new() },
                caption: (!showing_send && problem.is_none()).then(|| BED_CAPTION.to_string()),
                problem,
                queue_name: r.queue_name.clone().filter(|n| !n.is_empty()),
            }
        })
        .collect();
    Ok(QueueView {
        ready,
        empty: entries.is_empty().then(|| EmptyView { title: EMPTY_TITLE.into(), message: EMPTY_MESSAGE.into() }),
        entries,
        queues,
        forecast_basis: forecast.map(|f| f.basis.clone()).filter(|b| !b.is_empty()),
        old_hub,
        printers_note,
    })
}

/// The queues he can add to or move to, from the hub's own view. An old hub has none, and says so.
pub fn choices(snapshot: &Value, printers: &[(String, String)]) -> Result<Vec<QueueChoice>, String> {
    let snap: WireSnapshot = serde_json::from_value(snapshot.clone())
        .map_err(|_| "The hub's answer about the queue could not be read. Try again in a moment.".to_string())?;
    let Some(qs) = snap.queues else { return Err(crate::hub::named::UPDATE_THE_HUB.to_string()) };
    Ok(qs
        .iter()
        .map(|q| {
            let all = q.all_printers || q.printers.as_str() == Some("all");
            let feeds = if all { Vec::new() } else { q.printers.as_array().map(|a| a.iter().filter_map(Value::as_str).map(str::to_string).collect()).unwrap_or_default() };
            QueueChoice { id: q.id.clone(), name: q.name.clone(), feeds_text: feeds_text(q, printers), feeds_all: all, feeds }
        })
        .collect())
}

/// "Next up" per printer: `(printer id, job name)` for each printer the forecast gives a next job. Empty for a hub
/// that sends no forecast.
pub fn next_up(snapshot: &Value) -> Vec<(String, String)> {
    let Ok(snap) = serde_json::from_value::<WireSnapshot>(snapshot.clone()) else { return Vec::new() };
    let Some(f) = snap.forecast else { return Vec::new() };
    f.printers
        .iter()
        .filter_map(|p| {
            let id = p.next_entry_id.as_deref()?;
            let e = snap.entries.iter().find(|e| e.id == id)?;
            (!e.name.is_empty()).then(|| (p.printer_id.clone(), e.name.clone()))
        })
        .collect()
}

// ------------------------------------------------------------------------------------- starting

/// One reason the hub's pre-flight check would not send the file: what is wrong, then what to do.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StopRow {
    pub sentence: String,
    pub fix: Option<String>,
}

/// What the Ready card says after a Start or a Send anyway that did not go ahead. All of it is the hub's
/// words, as the phone shows them.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StartProblem {
    /// The refusal in the hub's own words (reason, then fix). Shown in the danger colour.
    pub text: String,
    /// The pre-flight stops, when the hub sent a report. Empty for every other refusal.
    pub stops: Vec<StopRow>,
    /// Whether "Send anyway" replaces "Start". True for a pre-flight stop (HTTP 412 carrying a report the
    /// hub marked blocked) and for nothing else: a full printer or an unreachable one is not something
    /// agreeing can fix, and a button that cannot work is worse than none. BOTH halves are required, as
    /// on the phone's `QueueFailure.canSendAnyway`.
    pub can_send_anyway: bool,
    /// The hub refused a plain start because this printer needs a tray mapping (the H3C, 422
    /// `needs_tray_confirmation`): the screen opens the tray picker instead of showing a dead end.
    pub needs_tray_confirmation: bool,
    /// The hub refused a mapped start because a chosen tray holds another colour (422 `colour_mismatch`): the tray
    /// picker offers "use it anyway".
    pub colour_mismatch: bool,
}

impl StartProblem {
    /// The tray flags the hub sent beside its words (`hub::StartRefusal`).
    pub fn with_tray_flags(mut self, needs_tray_confirmation: bool, colour_mismatch: bool) -> StartProblem {
        self.needs_tray_confirmation = needs_tray_confirmation;
        self.colour_mismatch = colour_mismatch;
        self
    }
}

/// Turn a refused start into what the card shows. `reason`/`fix` are the hub's; `preflight` is the
/// report that rode along on the refusal, if any.
pub fn start_refusal(status: u16, reason: &str, fix: &str, preflight: Option<&Value>) -> StartProblem {
    let blocked = preflight.and_then(|p| p["blocked"].as_bool()).unwrap_or(false);
    let stops = if blocked {
        preflight
            .and_then(|p| p["stop"].as_array())
            .map(|a| {
                a.iter()
                    .map(|f| StopRow {
                        sentence: f["sentence"].as_str().unwrap_or_default().to_string(),
                        fix: f["fix"].as_str().filter(|s| !s.is_empty()).map(str::to_string),
                    })
                    .filter(|s| !s.sentence.is_empty())
                    .collect()
            })
            .unwrap_or_default()
    } else {
        Vec::new()
    };
    StartProblem {
        text: join(reason, fix),
        stops,
        can_send_anyway: status == PREFLIGHT_STOP_STATUS && blocked,
        needs_tray_confirmation: false,
        colour_mismatch: false,
    }
}

/// The one status that means "pre-flight found something that will stop this print" (the hub's
/// `QueueService.start` raises it as 412), as the phone's `QueueFailure.preflightStopStatus`.
pub const PREFLIGHT_STOP_STATUS: u16 = 412;

/// The ids of the queue, in print order, as the hub sent them.
pub fn order_of(snapshot: &Value) -> Vec<String> {
    snapshot["entries"]
        .as_array()
        .map(|a| a.iter().filter_map(|e| e["id"].as_str().map(str::to_string)).collect())
        .unwrap_or_default()
}

/// The queue an entry is in, and that queue's ids in print order. A hub with no named queues: `None` and the whole list.
pub fn queue_and_order(snapshot: &Value, entry_id: &str) -> (Option<String>, Vec<String>) {
    let q = snapshot["entries"].as_array().and_then(|a| a.iter().find(|e| e["id"] == entry_id)).and_then(|e| e["queue_id"].as_str()).map(str::to_string);
    let Some(qid) = q else { return (None, order_of(snapshot)) };
    let listed = snapshot["queues"].as_array().and_then(|a| a.iter().find(|x| x["id"] == qid.as_str())).and_then(|x| x["entry_ids"].as_array());
    let order: Vec<String> = match listed {
        Some(ids) if !ids.is_empty() => ids.iter().filter_map(|i| i.as_str().map(str::to_string)).collect(),
        _ => snapshot["entries"].as_array().map(|a| a.iter().filter(|e| e["queue_id"] == qid.as_str()).filter_map(|e| e["id"].as_str().map(str::to_string)).collect()).unwrap_or_default(),
    };
    (Some(qid), order)
}

/// `id` placed where `target` is, in `order` (drag and drop). `None` when either is missing or they are the same row.
pub fn moved_to(order: &[String], id: &str, target: &str) -> Option<Vec<String>> {
    if id == target {
        return None;
    }
    let from = order.iter().position(|x| x == id)?;
    let to = order.iter().position(|x| x == target)?;
    let mut out = order.to_vec();
    let item = out.remove(from);
    out.insert(to, item);
    Some(out)
}

/// `id` moved one place up or down in `order`. `None` when it is not in the list or is already at
/// that end: there is nothing to send, and the screen just redraws what the hub holds.
pub fn moved(order: &[String], id: &str, up: bool) -> Option<Vec<String>> {
    let i = order.iter().position(|x| x == id)?;
    let j = if up { i.checked_sub(1)? } else { i + 1 };
    if j >= order.len() {
        return None;
    }
    let mut out = order.to_vec();
    out.swap(i, j);
    Some(out)
}

#[cfg(test)]
mod tests;
#[cfg(test)]
mod wire_contract;
