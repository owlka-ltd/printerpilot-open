//! Alerts: every printer's alerts in one list, the unread count beside the navigation, and Clear. A port of the
//! phone's `AlertFeed.swift`, `AlertReadState.swift` and the Clear half of `AlertsView.swift`, against the same
//! hub routes. The rules are decided here; the webview draws.
//!
//! WHAT THE HUB DECIDES AND THIS FILE DOES NOT. Three of the phone's recent rules live in the hub
//! (`alert_state.py`), and a client that re-derived them would drift from it:
//!
//! * **One alert per print, despite start-time wobble.** The hub keys a stored alert to its print.
//! * **A finished print resolves its alerts, and its words stop claiming it is live.** The hub stamps
//!   `live: false`, `resolved_at` and `resolution` and rewrites the sentence; this file reads those fields
//!   (`Alert::is_live`, `is_recovery`) and prints the sentence as sent.
//! * **Clear really deletes**, `Earlier` included (`DELETE .../alerts?scope=all`).
//!
//! WHAT THIS FILE DOES, as the phone does: recoveries are quiet (drawn under "Earlier", never counted, never
//! unread); one row per (printer, alert id); the offline row appears only when the hub sent none; Clear is sent
//! to every printer that has anything on screen, "Earlier" rows included; read state outlives a restart.
//!
//! THREAT MODEL, stated so it is not reviewed against one it never claimed: this guards against ACCIDENTS (a
//! recovery drawn as a warning, a Clear that leaves old rows, an unread count that never goes down). It is not
//! evasion-proof and does not try to be.
//!
//! This file sends nothing. Its one write is `Hub::clear_alerts`, which only ever deletes the hub's stored alert
//! rows: no printer command route is reachable from here (pinned by `alerts/end_to_end.rs`).

use std::collections::HashSet;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use chrono::{DateTime, TimeZone, Utc};
use serde::{Deserialize, Serialize};

use crate::jobs::{day_time, relative, Tone};
use crate::model::{Alert, Printer, State};
use crate::status;

// ------------------------------------------------------------------------------------------- categories

/// WHAT KIND OF THING HAPPENED. The hub carries no category on the wire, so it is derived from the words;
/// `kind` is accepted and WINS when the hub starts sending it (the phone's `AlertCategory`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Category {
    PrintFinished,
    PrintFailed,
    PrintPaused,
    PrintCancelled,
    FilamentRunout,
    PrinterOffline,
    ErrorCode,
    AiFailure,
    NeedsAttention,
    /// Wave 3: the first layer is down (with a photo from the camera).
    FirstLayerDone,
    /// Wave 3: an AMS is getting damp, or has finished drying.
    AmsDamp,
    /// Wave 3: a reel will run out during this print.
    ReelRunsOut,
}

impl Category {
    pub const ALL: [Category; 12] = [
        Category::PrintFinished,
        Category::PrintFailed,
        Category::PrintPaused,
        Category::PrintCancelled,
        Category::FilamentRunout,
        Category::PrinterOffline,
        Category::ErrorCode,
        Category::AiFailure,
        Category::NeedsAttention,
        Category::FirstLayerDone,
        Category::AmsDamp,
        Category::ReelRunsOut,
    ];

    /// The headline. Short, because the alert's own text follows it. The phone's words.
    pub fn title(self) -> &'static str {
        match self {
            Category::PrintFinished => "Print finished",
            Category::PrintFailed => "Print failed",
            Category::PrintPaused => "Print paused",
            Category::PrintCancelled => "Print cancelled",
            Category::FilamentRunout => "Filament ran out",
            Category::PrinterOffline => "Printer offline",
            Category::ErrorCode => "Printer error",
            Category::AiFailure => "Camera check",
            Category::NeedsAttention => "Needs attention",
            Category::FirstLayerDone => "First layer down",
            Category::AmsDamp => "AMS getting damp",
            Category::ReelRunsOut => "A reel will run out",
        }
    }

    /// WHAT TO DO ABOUT IT. The phone's words, character for character.
    pub fn advice(self) -> &'static str {
        match self {
            Category::PrintFinished => "Take the plate off when you are ready. The bed is still hot.",
            Category::PrintFailed => "Open the printer to see what happened before you start anything else.",
            Category::PrintPaused => "Resume it from the printer's page once you have dealt with the reason.",
            Category::PrintCancelled => "Clear the plate before the next print.",
            Category::FilamentRunout => "Load a new spool, then resume from the printer's page.",
            // C16: "it will reappear on its own" is untrue when the printer's address has moved. Say what to do instead.
            Category::PrinterOffline => "Check the printer is on and on your Wi-Fi. If it does not come back, open its page to look for it again.",
            Category::ErrorCode => "Read the error on the printer's page. Clear it there before printing again.",
            Category::AiFailure => "Look at the camera. If the print is fine, carry on.",
            Category::NeedsAttention => "Open the printer's page to see the whole picture.",
            Category::FirstLayerDone => "Have a look before you leave it.",
            Category::AmsDamp => "Dry it on the printer: AMS > Drying. Or swap in a fresh desiccant pack.",
            Category::ReelRunsOut => "Load a fresh reel before then, or the printer will pause for it.",
        }
    }
}

fn contains_any(haystack: &str, needles: &[&str]) -> bool {
    needles.iter().any(|n| haystack.contains(n))
}

/// The hub's event names, should it ever stamp one on an alert.
fn map_hub_kind(raw: &str) -> Option<Category> {
    Some(match raw.to_lowercase().as_str() {
        "print_complete" | "print_completed" | "print_finished" => Category::PrintFinished,
        "print_error" | "print_failed" => Category::PrintFailed,
        "print_paused" | "print_resumed" => Category::PrintPaused,
        "print_cancelled" | "print_canceled" => Category::PrintCancelled,
        "filament_runout" | "filament_out" => Category::FilamentRunout,
        "connection" | "connection_lost" | "connection_restored" => Category::PrinterOffline,
        "hms" | "error_code" => Category::ErrorCode,
        "ai_failure" | "ai_failure_detected" | "failure_detected" => Category::AiFailure,
        "first_layer_done" => Category::FirstLayerDone,
        "ams_damp" | "ams_drying_done" => Category::AmsDamp,
        "reel_runs_out" => Category::ReelRunsOut,
        _ => return None,
    })
}

/// The alert's level as the phone reads it: `info`, `warn` or `error`, and anything else is `info`
/// (`AlertLevel.fallback`).
pub fn level_of(a: &Alert) -> &'static str {
    match a.level.as_deref() {
        Some("error") => "error",
        Some("warn") => "warn",
        _ => "info",
    }
}

/// The hub's `kind` wins when it is there. Otherwise the words, MOST SPECIFIC FIRST: "Paused on layer 188: the
/// white spool is nearly empty" is a pause and "Filament ran out, 34% in" is a runout, and only this order tells
/// them apart. The phone's `AlertFeed.category(for:)`.
pub fn category_for(a: &Alert) -> Category {
    if let Some(known) = a.kind.as_deref().and_then(map_hub_kind) {
        return known;
    }
    let id = a.id.as_deref().unwrap_or("");
    // The transient id prefix is the hub's own vocabulary and beats the prose.
    if id.starts_with("offline") {
        return Category::PrinterOffline;
    }
    if id.starts_with("driver-error") {
        return Category::ErrorCode;
    }
    let t = a.text.as_deref().unwrap_or("").to_lowercase();
    if contains_any(&t, &["ran out", "run out", "runout", "out of filament", "filament out", "no filament"]) {
        return Category::FilamentRunout;
    }
    if contains_any(&t, &["offline", "not answering", "unreachable", "lost connection", "disconnected", "cannot reach"]) {
        return Category::PrinterOffline;
    }
    if contains_any(&t, &["cancelled", "canceled"]) {
        return Category::PrintCancelled;
    }
    if contains_any(&t, &["paused", "pausing", "on hold"]) {
        return Category::PrintPaused;
    }
    if contains_any(&t, &["camera check", "looks like it is failing", "spaghetti", "came loose", "detach"]) {
        return Category::AiFailure;
    }
    if contains_any(&t, &["hms", "error code", "fault code"]) {
        return Category::ErrorCode;
    }
    if contains_any(&t, &["failed", "failure", "aborted"]) {
        return Category::PrintFailed;
    }
    if contains_any(&t, &["finished", "complete", "completed", "done printing"]) {
        return Category::PrintFinished;
    }
    if level_of(a) == "error" {
        return Category::ErrorCode;
    }
    Category::NeedsAttention
}

// ------------------------------------------------------------------------------------------- the feed

/// One row in the notification centre.
#[derive(Debug, Clone, PartialEq)]
pub struct FeedItem {
    pub id: String,
    pub printer_id: String,
    pub printer_name: String,
    /// The file that was printing when this happened, when the hub still reports it.
    pub job_name: Option<String>,
    pub category: Category,
    pub level: &'static str,
    pub text: String,
    pub at: Option<DateTime<Utc>>,
    /// A CONDITION rather than an event (`offline`, `driver-error`, or the stand-in for them). It has no honest
    /// time (the hub stamps "now" on every poll), so none is drawn, and Clear does not forget it: the hub never
    /// stored it.
    pub derived: bool,
    /// Says a problem has STOPPED. A record, not a request: drawn quietly under "Earlier", never counted.
    pub recovered: bool,
    /// The picture the hub froze for this notice (`/v1/notices/{id}/picture`), when it sent one.
    pub picture_url: Option<String>,
}

/// The hub's own transient alerts (`state.py` `TRANSIENT_ALERT_PREFIXES`).
pub const TRANSIENT_PREFIXES: [&str; 2] = ["offline", "driver-error"];

pub fn is_transient(alert_id: &str) -> bool {
    TRANSIENT_PREFIXES.iter().any(|p| alert_id.starts_with(p))
}

fn offline_id(printer_id: &str) -> String {
    format!("{printer_id}|offline")
}

/// A RESOLVED NOTE THAT ASKS NOTHING OF THE CUSTOMER: the fault mended itself, or the print it belonged to is over.
/// `print_failed` IS NOT ONE OF THEM ("this stopped your print" is news he may not have had), `cleared_by_hand` is already
/// hidden, and an UNKNOWN or missing resolution is not a recovery either: the safe way to be wrong is to show him
/// something.
pub const RECOVERY_RESOLUTIONS: [&str; 7] =
    ["recording_back", "plate_back", "no_longer_reported", "recovered", "job_ended", "print_ended", "evicted"];

pub fn is_recovery(a: &Alert) -> bool {
    if a.is_live() {
        return false;
    }
    match a.resolution.as_deref() {
        Some(r) => RECOVERY_RESOLUTIONS.contains(&r),
        None => false,
    }
}

fn parse(iso: &Option<String>) -> Option<DateTime<Utc>> {
    iso.as_deref().and_then(|s| DateTime::parse_from_rfc3339(s).ok()).map(|d| d.with_timezone(&Utc))
}

fn alert_id(a: &Alert) -> String {
    a.id.clone().unwrap_or_default()
}

fn is_off(p: &Printer) -> bool {
    !p.online || p.state == State::Offline
}

/// Newest first; the same time falls back to the id, ascending (the phone's tie-break).
fn sort_items(v: &mut [FeedItem]) {
    v.sort_by(|a, b| b.at.cmp(&a.at).then_with(|| a.id.cmp(&b.id)));
}

/// Every row that needs the customer, newest first. Recoveries are NOT in here: they are in `history`.
pub fn items(printers: &[Printer], now: DateTime<Utc>) -> Vec<FeedItem> {
    let mut out = Vec::new();
    for p in printers {
        for a in p.alerts.iter().filter(|a| !is_recovery(a)) {
            out.push(FeedItem {
                id: format!("{}|{}", p.id, alert_id(a)),
                printer_id: p.id.clone(),
                printer_name: p.display_name(),
                job_name: status::job_title(p),
                category: category_for(a),
                level: level_of(a),
                text: a.text.clone().unwrap_or_default(),
                at: parse(&a.at),
                derived: is_transient(&alert_id(a)),
                recovered: false,
                picture_url: a.picture_url.clone().filter(|u| !u.trim().is_empty()),
            });
        }
        if let Some(off) = offline_item(p, now) {
            out.push(off);
        }
    }
    sort_items(&mut out);
    out
}

/// The offline row, ONLY when the hub did not already send one. Emitting it unconditionally is what produced the
/// phone's duplicate-id bug (two rows with one id and a badge reading 2 for one unreachable printer).
fn offline_item(p: &Printer, now: DateTime<Utc>) -> Option<FeedItem> {
    if !is_off(p) || p.alerts.iter().any(|a| is_transient(&alert_id(a))) {
        return None;
    }
    let name = p.display_name();
    Some(FeedItem {
        id: offline_id(&p.id),
        printer_id: p.id.clone(),
        printer_name: name.clone(),
        job_name: status::job_title(p),
        category: Category::PrinterOffline,
        level: "warn",
        text: format!("{name} is not answering."),
        at: Some(now),
        derived: true,
        recovered: false,
        picture_url: None,
    })
}

/// NOTES THAT HAVE AGED OUT OF THE LIVE LIST, plus recoveries still sitting in it, for "Earlier".
///
/// **HISTORY IS NEVER ATTENTION.** It is a separate list on purpose and is never fed to the unread count.
/// Rows he dismissed himself (`dismissed`, or `cleared_by_hand` from a hub that predates the flag) are left out,
/// because showing them would make Clear look like it did nothing. A row whose id is also in `alerts` is left
/// out so a note is never drawn twice. The time shown is when it ENDED, newest first.
pub fn history(printers: &[Printer]) -> Vec<FeedItem> {
    let mut out = Vec::new();
    for p in printers {
        let current: HashSet<String> = p.alerts.iter().map(alert_id).collect();
        // A recovery still in the live list is skipped when the same alert is standing again.
        let standing: HashSet<String> = p.alerts.iter().filter(|a| a.is_live()).map(alert_id).collect();
        for a in p.alerts.iter().filter(|a| is_recovery(a) && !standing.contains(&alert_id(a)) && a.dismissed != Some(true)) {
            let ended = parse(&a.resolved_at).or_else(|| parse(&a.at));
            out.push(FeedItem {
                id: format!("{}|recovered|{}|{}", p.id, alert_id(a), ended.map(|d| d.timestamp()).unwrap_or(0)),
                printer_id: p.id.clone(),
                printer_name: p.display_name(),
                job_name: None,
                category: category_for(a),
                level: "info",
                text: a.text.clone().unwrap_or_default(),
                at: ended,
                derived: false,
                recovered: true,
                picture_url: None,
            });
        }
        for a in p.alert_history.iter().filter(|a| {
            !current.contains(&alert_id(a)) && a.dismissed != Some(true) && a.resolution.as_deref() != Some("cleared_by_hand")
        }) {
            let ended = parse(&a.resolved_at).or_else(|| parse(&a.at));
            out.push(FeedItem {
                id: format!("{}|history|{}|{}", p.id, alert_id(a), ended.map(|d| d.timestamp()).unwrap_or(0)),
                printer_id: p.id.clone(),
                printer_name: p.display_name(),
                job_name: None,
                category: category_for(a),
                level: level_of(a),
                text: a.text.clone().unwrap_or_default(),
                at: ended,
                derived: false,
                recovered: is_recovery(a),
                picture_url: None,
            });
        }
    }
    sort_items(&mut out);
    out
}

/// WHICH PRINTERS A CLEAR MUST TELL THE HUB ABOUT: every printer with anything on the screen, live rows OR
/// "Earlier" rows. It used to be live rows only, so a printer holding nothing but old notes was never asked to
/// forget them and they could not be removed.
pub fn printers_to_clear(printers: &[Printer]) -> Vec<&Printer> {
    printers
        .iter()
        .filter(|p| !p.alerts.is_empty() || p.alert_history.iter().any(|a| a.dismissed != Some(true)))
        .collect()
}

/// Remembered ids for CONDITIONS that are no longer true, so the ledger can drop them. Keyed by shape rather than
/// by listing ids, because on recovery the alerts are gone and there is nothing left to list.
///
/// "Recovered" means the condition is no longer being REPORTED, not "the printer looks healthy" (a printer in
/// `error` with a live `driver-error` is online and would read as healthy and be cleared on every poll).
pub fn recovered_transient_ids(printers: &[Printer], remembered: &[String]) -> Vec<String> {
    let mut live = HashSet::new();
    for p in printers {
        for a in p.alerts.iter().filter(|a| is_transient(&alert_id(a))) {
            live.insert(format!("{}|{}", p.id, alert_id(a)));
        }
        if is_off(p) {
            live.insert(offline_id(&p.id));
        }
    }
    remembered.iter().filter(|id| is_transient_row_id(id) && !live.contains(*id)).cloned().collect()
}

fn is_transient_row_id(id: &str) -> bool {
    match id.find('|') {
        Some(i) => is_transient(&id[i + 1..]),
        None => false,
    }
}

// ------------------------------------------------------------------------------------------- read state

/// Both for the phone (400) and here: an unbounded list in a file is a file that only ever grows on a machine that
/// prints every day.
pub const MAX_REMEMBERED: usize = 400;

/// WHICH ALERTS THE CUSTOMER HAS SEEN. Reading clears the unread count; Clear deletes on the hub. They are
/// separate acts, as on the phone. Insertion-ordered, so "keep the newest" means something.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct ReadState {
    #[serde(default)]
    read: Vec<String>,
    /// Which rows have already had their notification on this computer (`notify.rs`), so none is announced twice.
    /// The phone's `AlertReadState.announcedIds`. Separate from `read`: being told about a row is not having read it.
    #[serde(default)]
    announced: Vec<String>,
}

impl ReadState {
    pub fn is_unread(&self, id: &str) -> bool {
        !self.read.iter().any(|r| r == id)
    }

    pub fn unread_count(&self, items: &[FeedItem]) -> usize {
        items.iter().filter(|i| self.is_unread(&i.id)).count()
    }

    /// Every id this ledger holds, read or announced (the phone's `readIds.union(announcedIds)`), so a condition that has
    /// gone away is forgotten from both and its next occurrence is unread AND rings again.
    pub fn remembered(&self) -> Vec<String> {
        let mut all = self.read.clone();
        all.extend(self.announced.iter().filter(|a| !self.read.contains(a)).cloned());
        all
    }

    /// Marks exactly the ids handed over, so an alert that arrives a second later is still unread. Returns whether
    /// anything changed (the caller writes only then).
    pub fn mark_read(&mut self, ids: &[String]) -> bool {
        let fresh: Vec<&String> = ids.iter().filter(|i| self.is_unread(i)).collect();
        if fresh.is_empty() {
            return false;
        }
        for id in ids {
            if self.is_unread(id) {
                self.read.push(id.clone());
            }
        }
        if self.read.len() > MAX_REMEMBERED {
            let drop = self.read.len() - MAX_REMEMBERED;
            self.read.drain(0..drop);
        }
        true
    }

    pub fn was_announced(&self, id: &str) -> bool {
        self.announced.iter().any(|a| a == id)
    }

    /// Records these rows as announced, newest kept. Returns whether anything changed.
    pub fn mark_announced(&mut self, ids: &[String]) -> bool {
        let mut changed = false;
        for id in ids {
            if !self.was_announced(id) {
                self.announced.push(id.clone());
                changed = true;
            }
        }
        if self.announced.len() > MAX_REMEMBERED {
            let drop = self.announced.len() - MAX_REMEMBERED;
            self.announced.drain(0..drop);
        }
        changed
    }

    /// Clear's other half: the hub's alerts are gone, so remembering their ids is dead weight. WRITES NOTHING WHEN
    /// THERE IS NOTHING TO DROP (the returned flag), which is load-bearing: this is called on every refresh.
    pub fn forget(&mut self, ids: &[String]) -> bool {
        let before = (self.read.len(), self.announced.len());
        self.read.retain(|r| !ids.contains(r));
        self.announced.retain(|a| !ids.contains(a));
        (self.read.len(), self.announced.len()) != before
    }
}

/// Where the read state lives, and the lock that makes read-modify-write of it one step. The file is read fresh
/// on every use, so "survives a restart" is true by construction and nothing can be stale.
#[derive(Default)]
pub struct Store {
    dir: Option<PathBuf>,
    lock: Mutex<()>,
}

const READ_FILE: &str = "alert_read.json";

impl Store {
    pub fn at(dir: Option<PathBuf>) -> Store {
        Store { dir, lock: Mutex::new(()) }
    }

    /// For tests: where this store keeps its file, so a second `AppState` on the same folder is a restart.
    pub fn dir(&self) -> Option<PathBuf> {
        self.dir.clone()
    }

    fn path(&self) -> Option<PathBuf> {
        self.dir.as_ref().map(|d| d.join(READ_FILE))
    }

    /// A missing or unreadable file is an empty ledger: everything reads as unread, which fails towards showing.
    fn load(&self) -> ReadState {
        self.path()
            .and_then(|p| std::fs::read_to_string(p).ok())
            .and_then(|s| serde_json::from_str(&s).ok())
            .unwrap_or_default()
    }

    /// Best effort by design: failing to remember what was read must never stop the list from drawing. Written
    /// beside and renamed over, so a crash mid-write cannot leave half a file.
    fn save(&self, s: &ReadState) {
        let Some(p) = self.path() else { return };
        if let Some(d) = p.parent() {
            let _ = std::fs::create_dir_all(d);
        }
        let tmp: &Path = &p.with_extension("json.tmp");
        if let Ok(text) = serde_json::to_string(s) {
            if std::fs::write(tmp, text).is_ok() {
                let _ = std::fs::rename(tmp, &p);
            }
        }
    }

    /// Run `f` on the ledger under the lock, saving only when it says it changed something.
    pub fn with<T>(&self, f: impl FnOnce(&mut ReadState) -> (bool, T)) -> T {
        let _g = self.lock.lock().unwrap_or_else(|e| e.into_inner());
        let mut s = self.load();
        let (changed, out) = f(&mut s);
        if changed {
            self.save(&s);
        }
        out
    }
}

// ------------------------------------------------------------------------------------------- the screen

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RowView {
    pub id: String,
    /// What kind of alert this is, so the row can offer the button its advice asks for (a Clear on a printer error).
    pub category: Category,
    pub printer_id: String,
    pub printer_name: String,
    /// The print's real name, as the printer reports it (the Jobs rule: never a made-up label).
    pub job_name: Option<String>,
    /// Set when the row's print is still on the printer, so the screen can show its picture (model render first)
    /// through the same route as every other print: `Picture of={{ printerJob }}`.
    pub job_picture_of: Option<String>,
    pub title: String,
    /// None on a recovery: there is nothing left to do.
    pub advice: Option<String>,
    pub text: String,
    pub tone: Tone,
    pub unread: bool,
    pub recovered: bool,
    pub at_text: Option<String>,
    pub when_text: Option<String>,
    /// Whether the hub can Dismiss this row and bring it back with Undo. Not for a printer not answering (worked out here,
    /// or the hub's own transient "offline" / "driver-error" condition, which the hub never suppresses: it is a blip the
    /// freshness line already states). Offering Dismiss there hid the row on this Mac only, and Undo then said, falsely,
    /// "The printer no longer reports this" about a printer that was still off (Mac sweep). Nor for the hub's
    /// "notifications are not reaching your phone" condition, which is standing until a push gets through (the hub's own
    /// card for it offers no Dismiss either); Undo on it said the same false sentence.
    pub can_dismiss: bool,
    /// The notice's own picture (a camera frame or the model, frozen at the moment), drawn as a thumbnail that opens full size.
    pub picture_url: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AlertsScreen {
    pub rows: Vec<RowView>,
    pub earlier: Vec<RowView>,
    pub unread: usize,
    /// The phone enables Clear when ANYTHING is listed, "Earlier" included.
    pub can_clear: bool,
    /// Only when nothing is listed at all.
    pub empty_title: Option<String>,
    pub empty_message: Option<String>,
}

pub const EMPTY_TITLE: &str = "No alerts";
pub const EMPTY_MESSAGE: &str =
    "State changes, errors and failure checks from your printers appear here, even if the app was closed.";

fn tone_of(i: &FeedItem) -> Tone {
    if i.recovered {
        return Tone::Neutral;
    }
    match i.level {
        "error" => Tone::Bad,
        // The phone draws info amber as well; a quiet one is only ever a recovery.
        _ => Tone::Warning,
    }
}

fn row_view<Tz: TimeZone>(i: &FeedItem, unread: bool, printers: &[Printer], now: DateTime<Utc>, tz: &Tz) -> RowView
where
    Tz::Offset: std::fmt::Display,
{
    // A picture only for a row whose print is still the printer's current one.
    let job_picture_of = if i.job_name.is_some() && printers.iter().any(|p| p.id == i.printer_id && p.job.is_some()) {
        Some(i.printer_id.clone())
    } else {
        None
    };
    RowView {
        id: i.id.clone(),
        category: i.category,
        printer_id: i.printer_id.clone(),
        printer_name: i.printer_name.clone(),
        job_name: i.job_name.clone(),
        job_picture_of,
        title: if i.recovered { "Resolved".to_string() } else { i.category.title().to_string() },
        advice: if i.recovered { None } else { Some(i.category.advice().to_string()) },
        text: i.text.clone(),
        tone: tone_of(i),
        unread,
        recovered: i.recovered,
        // A DERIVED ROW HAS NO HONEST TIME: "when I noticed" would read "now" however long the printer had been down.
        at_text: if i.derived { None } else { i.at.map(|d| day_time(d, tz)) },
        when_text: if i.derived { None } else { i.at.map(|d| relative(d, now)) },
        picture_url: if i.recovered { None } else { i.picture_url.clone() },
        can_dismiss: !i.derived && !i.recovered && !is_transient_row_id(&i.id) && !i.id.ends_with("|push-trouble"),
    }
}

/// The whole screen, decided. `read` only shapes the unread flags and count; it is not changed here.
pub fn screen<Tz: TimeZone>(printers: &[Printer], read: &ReadState, now: DateTime<Utc>, tz: &Tz) -> AlertsScreen
where
    Tz::Offset: std::fmt::Display,
{
    let feed = items(printers, now);
    let old = history(printers);
    let rows: Vec<RowView> = feed.iter().map(|i| row_view(i, read.is_unread(&i.id), printers, now, tz)).collect();
    // "Earlier" is never unread.
    let earlier: Vec<RowView> = old.iter().map(|i| row_view(i, false, printers, now, tz)).collect();
    let nothing = rows.is_empty() && earlier.is_empty();
    AlertsScreen {
        unread: read.unread_count(&feed),
        can_clear: !nothing,
        empty_title: nothing.then(|| EMPTY_TITLE.to_string()),
        empty_message: nothing.then(|| EMPTY_MESSAGE.to_string()),
        rows,
        earlier,
    }
}

// ------------------------------------------------------------------------------------------- Clear

/// `AlertClearScope`: which Clear button this was. The hub refuses a value it does not know, so an unknown one is
/// refused HERE, before anything is sent: guessing wrong in the wide direction deletes a record.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ClearScope {
    Live,
    Resolved,
    All,
}

impl ClearScope {
    pub fn word(self) -> &'static str {
        match self {
            ClearScope::Live => "live",
            ClearScope::Resolved => "resolved",
            ClearScope::All => "all",
        }
    }

    /// Absent means `all`, the bell's Clear.
    pub fn parse(raw: Option<&str>) -> Result<ClearScope, String> {
        match raw.map(str::trim) {
            None | Some("") | Some("all") => Ok(ClearScope::All),
            Some("live") => Ok(ClearScope::Live),
            Some("resolved") => Ok(ClearScope::Resolved),
            Some(other) => Err(format!("Alerts cannot be cleared by '{other}'. Use live, resolved or all.")),
        }
    }
}

/// The route Clear uses for one printer. Exactly the phone's: `DELETE /v1/printers/{id}/alerts?scope=...`, no body.
pub fn clear_path(printer_id: &str, scope: ClearScope) -> String {
    format!("/v1/printers/{}/alerts?scope={}", crate::hub::encode_query_value(printer_id), scope.word())
}

/// One alert only (one card's Dismiss or "It's fine"): `DELETE /v1/printers/{id}/alerts?scope=live&id=<alert id>`
/// (docs/HUB-API-CONTRACT.md). Deletes that stored alert row and nothing else; not a printer command.
pub fn clear_one_path(printer_id: &str, alert_id: &str) -> String {
    format!(
        "/v1/printers/{}/alerts?scope=live&id={}",
        crate::hub::encode_query_value(printer_id),
        crate::hub::encode_query_value(alert_id)
    )
}

/// Undo of one card's Dismiss or "It's fine": `POST /v1/printers/{id}/alerts/{alert}/restore`. The hub shows the alert
/// again only while the printer still reports it. Not a printer command.
pub fn restore_path(printer_id: &str, alert_id: &str) -> String {
    format!("/v1/printers/{}/alerts/{}/restore", crate::hub::path_key(printer_id), crate::hub::path_key(alert_id))
}

/// The hub's answer to a restore: `{"restored": bool}`. Anything else reads as not restored, never as restored.
pub fn restored(body: &serde_json::Value) -> bool {
    body.get("restored").and_then(|v| v.as_bool()).unwrap_or(false)
}

/// What a Clear leaves to forget: the ids of the rows that were listed, are not conditions the hub never stored,
/// and are GONE from the refreshed feed. A hub that refused leaves the alerts in place, and forgetting their ids
/// first would bring them back as UNREAD.
pub fn ids_to_forget(before: &[FeedItem], after: &[FeedItem]) -> Vec<String> {
    let survivors: HashSet<&str> = after.iter().map(|i| i.id.as_str()).collect();
    before.iter().filter(|i| !i.derived && !survivors.contains(i.id.as_str())).map(|i| i.id.clone()).collect()
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ClearOutcome {
    /// One sentence for the screen.
    pub sentence: String,
    /// Printers the hub would not clear, by name.
    pub failed: Vec<String>,
}

pub fn clear_sentence(asked: usize, failed: &[String], first_reason: Option<&str>) -> String {
    if asked == 0 {
        return "There was nothing to clear.".to_string();
    }
    if failed.is_empty() {
        return "Cleared.".to_string();
    }
    let which = failed.join(", ");
    match first_reason {
        Some(r) if !r.is_empty() => format!("Could not clear the alerts on {which}. {r}"),
        _ => format!("Could not clear the alerts on {which}."),
    }
}

#[cfg(test)]
mod tests;
