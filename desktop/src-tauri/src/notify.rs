//! NOTIFICATIONS ON THIS COMPUTER: a printer says something, and the desktop says so even when its window is not in
//! front. A port of the phone's `AlertNotifier` (`PrinterPilot/Hub/AlertNotifier.swift`) and its switches
//! (`NotificationPrefs.swift`), which do the same for an app that is running.
//!
//! THE SWITCHES ARE THIS COMPUTER'S, NOT THE PHONE'S. The hub keeps one set of push preferences, and the phone sends
//! its whole copy every time it connects. If the desktop wrote them too, the phone would quietly undo the desktop's
//! choice the next time it connected. So, as the phone itself puts it ("which alerts reach your phone"), these say which
//! alerts reach this computer. They are kept here and change nothing on the hub or the phone.
//!
//! THE RULES ARE THE PHONE'S: only rows this computer has not announced, only switched-on kinds, only from the last
//! 15 minutes (a first launch against a day of alerts must not fire a day of banners), at most five per sweep with errors
//! first. A muted or overflowing row counts as announced (un-muting tomorrow must not announce yesterday). A banner the
//! operating system refused does NOT count, so the next sweep tries again.
//!
//! THREAT MODEL: accidents. A burst of banners, a repeat, an alert lost because delivery failed.

use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};

use crate::alerts::{Category, FeedItem, ReadState};

/// An alert older than this is history, not news.
pub const MAX_AGE_S: i64 = 15 * 60;
/// Most banners in one sweep. The overflow keeps its row, its unread mark and its place in the count.
pub const MAX_PER_SWEEP: usize = 5;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Event {
    PrintStarted,
    PrintComplete,
    PrintPaused,
    PrintError,
    PrintCancelled,
    CustomWatches,
    AiFailure,
    EtaMethodChange,
    Connection,
    /// Wave 3: the first layer is down (the hub's `first_layer_done` switch).
    FirstLayerDone,
    /// Wave 3: an AMS is getting damp or has finished drying (the hub's `ams_humidity` switch).
    AmsHumidity,
}

impl Event {
    pub const ALL: [Event; 11] = [
        Event::PrintStarted,
        Event::PrintComplete,
        Event::PrintPaused,
        Event::PrintError,
        Event::PrintCancelled,
        Event::CustomWatches,
        Event::AiFailure,
        Event::EtaMethodChange,
        Event::Connection,
        Event::FirstLayerDone,
        Event::AmsHumidity,
    ];

    /// The phone's words.
    pub fn title(self) -> &'static str {
        match self {
            Event::PrintStarted => "Print started",
            Event::PrintComplete => "Print complete",
            Event::PrintPaused => "Paused or resumed",
            Event::PrintError => "Error",
            Event::PrintCancelled => "Cancelled",
            Event::CustomWatches => "Custom watches",
            Event::AiFailure => "AI failure check",
            Event::EtaMethodChange => "ETA method changes",
            Event::Connection => "Printer connection lost or back",
            Event::FirstLayerDone => "First layer finished (with a photo)",
            Event::AmsHumidity => "AMS getting damp",
        }
    }

    pub fn detail(self) -> &'static str {
        match self {
            Event::PrintStarted => "When a print begins.",
            Event::PrintComplete => "When a print finishes.",
            Event::PrintPaused => "When a print pauses or resumes.",
            Event::PrintError => "When a printer reports an error.",
            Event::PrintCancelled => "When a print is cancelled.",
            Event::CustomWatches => "Alerts you set up for a value or a layer.",
            Event::AiFailure => "When the camera check thinks a print is failing.",
            Event::EtaMethodChange => "When the finish-time estimate gets better or worse.",
            Event::Connection => "When the hub loses a printer, or finds it again.",
            Event::FirstLayerDone => "When the first layer is down, with a photo so you can check it before you leave the print.",
            Event::AmsHumidity => "When an AMS has stayed damp for hours, or has finished drying.",
        }
    }

    /// Every kind is on at first except "print started", as on the phone.
    pub fn default_on(self) -> bool {
        self != Event::PrintStarted
    }
}

/// Which switch governs a row of the bell (the phone's `AlertCategory.mutePreference`).
pub fn switch_for(c: Category) -> Event {
    match c {
        Category::PrintFinished => Event::PrintComplete,
        Category::PrintFailed | Category::ErrorCode | Category::FilamentRunout | Category::NeedsAttention => Event::PrintError,
        // A reel that will run out is the run-out pause coming, so it follows the pause switch (spec, wave 3 d).
        Category::PrintPaused | Category::ReelRunsOut => Event::PrintPaused,
        Category::FirstLayerDone => Event::FirstLayerDone,
        Category::AmsDamp => Event::AmsHumidity,
        Category::PrintCancelled => Event::PrintCancelled,
        Category::PrinterOffline => Event::Connection,
        Category::AiFailure => Event::AiFailure,
    }
}

// ------------------------------------------------------------------------------------------- the switches

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct Prefs {
    /// Only what he changed; a kind with no entry has its default.
    #[serde(default)]
    events: HashMap<Event, bool>,
}

impl Prefs {
    pub fn is_on(&self, e: Event) -> bool {
        self.events.get(&e).copied().unwrap_or_else(|| e.default_on())
    }
    pub fn set(&mut self, e: Event, on: bool) {
        self.events.insert(e, on);
    }
}

const PREFS_FILE: &str = "notify_prefs.json";

/// Where the switches live: the app's own folder on this computer. Read fresh on every use, written beside and renamed.
#[derive(Default)]
pub struct PrefsStore {
    dir: Option<PathBuf>,
    lock: Mutex<()>,
}

impl PrefsStore {
    pub fn at(dir: Option<PathBuf>) -> PrefsStore {
        PrefsStore { dir, lock: Mutex::new(()) }
    }

    fn path(&self) -> Option<PathBuf> {
        self.dir.as_ref().map(|d| d.join(PREFS_FILE))
    }

    /// A missing or unreadable file is the defaults, which fails towards telling him.
    pub fn load(&self) -> Prefs {
        let _g = self.lock.lock().unwrap_or_else(|e| e.into_inner());
        self.path().and_then(|p| std::fs::read_to_string(p).ok()).and_then(|s| serde_json::from_str(&s).ok()).unwrap_or_default()
    }

    pub fn set(&self, e: Event, on: bool) -> Result<Prefs, String> {
        let _g = self.lock.lock().unwrap_or_else(|e| e.into_inner());
        let mut p: Prefs =
            self.path().and_then(|p| std::fs::read_to_string(p).ok()).and_then(|s| serde_json::from_str(&s).ok()).unwrap_or_default();
        p.set(e, on);
        let Some(path) = self.path() else { return Ok(p) };
        if let Some(d) = path.parent() {
            std::fs::create_dir_all(d).map_err(|e| format!("The setting could not be saved on this computer: {e}"))?;
        }
        let tmp: &Path = &path.with_extension("json.tmp");
        let text = serde_json::to_string(&p).map_err(|e| e.to_string())?;
        std::fs::write(tmp, text).and_then(|_| std::fs::rename(tmp, &path)).map_err(|e| format!("The setting could not be saved on this computer: {e}"))?;
        Ok(p)
    }
}

/// The Settings section, in words.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PrefsView {
    pub intro: &'static str,
    pub detail: &'static str,
    pub rows: Vec<PrefRow>,
    /// Why the camera-check frequency is not here.
    pub elsewhere: &'static str,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PrefRow {
    pub event: Event,
    pub title: &'static str,
    pub detail: &'static str,
    pub on: bool,
}

pub const INTRO: &str = "These switches say which alerts reach this computer.";
pub const DETAIL: &str = "Everything your printers say is kept in Alerts either way, so turning one off hides the notification, never the record. Your phone has its own switches.";
pub const ELSEWHERE: &str = "Whether the camera checks a print is set per printer under Camera check, below. That one is shared with your phone, because your Mac runs the check for every device at once.";

pub fn view(p: &Prefs) -> PrefsView {
    PrefsView {
        intro: INTRO,
        detail: DETAIL,
        rows: Event::ALL.iter().map(|&e| PrefRow { event: e, title: e.title(), detail: e.detail(), on: p.is_on(e) }).collect(),
        elsewhere: ELSEWHERE,
    }
}

// ------------------------------------------------------------------------------------------- the sweep

/// One banner, already in words.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Notice {
    /// The row's id: the same alert never arrives twice even if the ledger is lost.
    pub id: String,
    pub printer_id: String,
    /// "Print failed" (the phone's title).
    pub title: String,
    /// The printer, then what it said, the print's name if not already in it, and what to do.
    pub body: String,
    /// True for an error or warning: the operating system's sound plays.
    pub loud: bool,
    /// The hub's frozen picture for this notice. The banner stays text (see `banner_picture_supported`); clicking it opens the row.
    pub picture_url: Option<String>,
}

/// Does this build's notification plugin attach a picture to a macOS banner? Checked in the plugin source (tauri-plugin-notification
/// `src/desktop.rs` `show`: it hands the OS a title, body, icon name, sound and actions, and never `attachments`, which only the mobile
/// side reads), so the answer is NO and the banner stays text. Clicking it opens the row, which has the picture.
pub const BANNER_PICTURE_SUPPORTED: bool = false;

fn severity(level: &str) -> u8 {
    match level {
        "error" => 2,
        "warn" | "warning" => 1,
        _ => 0,
    }
}

fn age_ok(item: &FeedItem, now: DateTime<Utc>) -> bool {
    match item.at {
        // A negative age is a clock difference between the hub and this computer, not an alert from the future.
        Some(at) => (now - at).num_seconds() <= MAX_AGE_S,
        // A CONDITION (offline, a driver fault) has no honest time: it is happening now.
        None => item.derived,
    }
}

/// Which rows are worth a banner now: new to this computer, switched on, recent, not a recovery note. Errors first, then
/// warnings, then the rest, newest first within each; at most `MAX_PER_SWEEP`.
pub fn due(items: &[FeedItem], now: DateTime<Utc>, read: &ReadState, prefs: &Prefs) -> Vec<FeedItem> {
    let mut fresh: Vec<FeedItem> = items
        .iter()
        .filter(|i| !i.recovered && !read.was_announced(&i.id) && prefs.is_on(switch_for(i.category)) && age_ok(i, now))
        .cloned()
        .collect();
    fresh.sort_by(|a, b| severity(b.level).cmp(&severity(a.level)).then(b.at.cmp(&a.at)));
    fresh.truncate(MAX_PER_SWEEP);
    fresh
}

pub fn notice(item: &FeedItem) -> Notice {
    let mut body = format!("{}: {}", item.printer_name, item.text);
    if let Some(job) = item.job_name.as_deref().filter(|j| !j.is_empty() && !item.text.contains(j)) {
        body.push_str(&format!("\n{job}"));
    }
    body.push_str(&format!("\n{}", item.category.advice()));
    Notice { id: item.id.clone(), printer_id: item.printer_id.clone(), title: item.category.title().to_string(), body, loud: severity(item.level) > 0, picture_url: item.picture_url.clone() }
}

/// Raise what is due through `deliver`, and say which rows are now spent: the ones delivered, plus every candidate that
/// was muted or overflowed. A row whose banner was refused is not spent, so the next sweep tries it again.
pub fn sweep(items: &[FeedItem], now: DateTime<Utc>, read: &ReadState, prefs: &Prefs, mut deliver: impl FnMut(&Notice) -> bool) -> Vec<String> {
    let candidates: Vec<&FeedItem> = items.iter().filter(|i| !i.recovered && !read.was_announced(&i.id) && age_ok(i, now)).collect();
    if candidates.is_empty() {
        return Vec::new();
    }
    let due = due(items, now, read, prefs);
    let mut spent = Vec::new();
    let mut refused = Vec::new();
    for item in &due {
        if deliver(&notice(item)) {
            spent.push(item.id.clone());
        } else {
            refused.push(item.id.clone());
        }
    }
    for c in candidates {
        if !due.iter().any(|d| d.id == c.id) && !refused.contains(&c.id) && !spent.contains(&c.id) {
            spent.push(c.id.clone());
        }
    }
    spent
}

#[cfg(test)]
mod tests;
