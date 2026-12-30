//! PRINTERPILOT OUTSIDE ITS WINDOW: the desktop's answer to the phone's Live Activity / Dynamic Island, app-icon badge,
//! share extension and `printerpilot://` links (`PrintLiveActivity.swift`, `ImportURLPolicy.swift`, `RootView.onOpenURL`,
//! `AppModel.handlePairLink`, `ArrivalsModel.handle(url:)`).
//!
//! EVERY DECISION IS HERE AND PURE; the shell (`desktop_shell.rs`) only carries them out. Nothing in this file shows a
//! tray, sets a badge, registers a scheme or touches a window, so none of it can happen from a test.
//!
//! * **Tray / menu bar** (`tray_menu`): each printer that is printing or paused, in the Printers card's own words
//!   (`status::card`: name, percent, `eta_text`), then "Open PrinterPilot". Clicking a printer opens the window on it.
//! * **Unread badge** (`badge_for`): the bell's count. The Mac dock shows the number. WINDOWS HAS NO NUMERIC BADGE in
//!   Tauri 2 (`Window::set_badge_count` is "Unsupported" there), so it gets the taskbar overlay: a dot that says "there
//!   is something unread" and never how many. That is `WINDOWS_SHOWS_COUNT = false`, pinned by a test, so nobody reads a
//!   dot as a count or quietly promises one.
//! * **Drop a model on the window** (`decide_drop`): STL, 3MF or STEP, one at a time, then `make::import_in` (the same
//!   door "add a file from this computer" uses, which refuses over the relay with `IMPORT_NEEDS_DIRECT`). Any other kind
//!   is refused with a sentence. Nothing is uploaded by this file.
//! * **`printerpilot://`** (`route_link`): the phone's shapes, matched exactly (`pair`, `printer?id=`, `open?id=`,
//!   `import?url=`), with the phone's validation. Pairing by link is refused here; a link that brings a model in from a
//!   web page opens on the phone, because Make has no route for a URL (it has a Library id route and a file route).
//!
//! THREAT MODEL, stated so nobody reviews it against one it never claimed: a custom URL scheme can be called by any web
//! page, so the parser is as strict as the phone's and a link only ever changes which screen is showing. This guards
//! against ACCIDENTS (a link that starts something, a drop that uploads the wrong file, a count that lies). It is not
//! evasion-proof and does not try to be.

use std::path::{Path, PathBuf};
use std::sync::Mutex;

use serde::Serialize;

use crate::model::Printer;
use crate::status;

// ------------------------------------------------------------------------------------------------ the poll

/// How often the Rust timer refreshes the tray and badge.
///
/// A RUST TIMER, NOT THE SCREEN'S 10-SECOND `alerts_tick`, because that tick lives in the webview: a hidden or minimised
/// window is exactly when the tray matters, and webviews throttle timers there, so a tray driven by it would go stale
/// at the moment it is wanted. The cost is one extra hub read per interval; it is skipped entirely until the app is
/// connected (`AppState::is_connected`), so a machine that has not paired polls nothing.
pub const POLL_SECS: u64 = 10;
/// Never poll faster than this (the brief's floor).
pub const MIN_POLL_SECS: u64 = 5;

// ------------------------------------------------------------------------------------------------ the tray

pub const OPEN_LABEL: &str = "Open PrinterPilot";
pub const NOTHING_PRINTING: &str = "No printer is printing";
pub const HUB_UNREACHABLE: &str = "Can't reach your hub";
pub const NOT_CONNECTED: &str = "Not connected to your hub yet";
/// The id of the "Open PrinterPilot" item.
pub const OPEN_ID: &str = "open";
const PRINTER_PREFIX: &str = "printer:";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TrayRow {
    /// `printer:<id>`.
    pub id: String,
    /// "SV08 Max · 42% · 1h 12m left", or "Paused · " in front for a paused print.
    pub text: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TrayMenu {
    pub rows: Vec<TrayRow>,
    /// Said (greyed) when there are no rows: nothing printing, or the hub did not answer.
    pub note: Option<String>,
    pub tooltip: String,
}

/// Before this computer is connected there is nothing to list, and "no printer is printing" would be a claim.
pub fn not_connected_menu() -> TrayMenu {
    TrayMenu { rows: vec![], note: Some(NOT_CONNECTED.to_string()), tooltip: format!("PrinterPilot: {}", NOT_CONNECTED.to_lowercase()) }
}

/// The menu for the printers the hub reported, or for "the hub did not answer" (`None`).
pub fn tray_menu(printers: Option<&[Printer]>, now: chrono::DateTime<chrono::Utc>) -> TrayMenu {
    let Some(printers) = printers else {
        return TrayMenu { rows: vec![], note: Some(HUB_UNREACHABLE.to_string()), tooltip: format!("PrinterPilot: {HUB_UNREACHABLE}") };
    };
    let rows: Vec<TrayRow> = printers
        .iter()
        .map(|p| status::card_at(p, now, status::Group::Ready))
        .filter(|c| c.running)
        .map(|c| {
            let mut parts = vec![c.name.clone()];
            if c.state_label == "Paused" {
                parts.push("Paused".to_string());
            }
            if let Some(pc) = c.percent {
                parts.push(format!("{pc}%"));
            }
            if let Some(e) = &c.eta_text {
                parts.push(e.clone());
            }
            TrayRow { id: format!("{PRINTER_PREFIX}{}", c.id), text: parts.join(" · ") }
        })
        .collect();
    let tooltip = match rows.len() {
        0 => format!("PrinterPilot: {}", NOTHING_PRINTING.to_lowercase()),
        1 => "PrinterPilot: 1 print running".to_string(),
        n => format!("PrinterPilot: {n} prints running"),
    };
    let note = rows.is_empty().then(|| NOTHING_PRINTING.to_string());
    TrayMenu { rows, note, tooltip }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum TrayClick {
    OpenWindow,
    Printer(String),
    /// Quit for real: the one way (with the app menu's Quit) to stop the app, and with it the notifications.
    Quit,
}

pub const QUIT_ID: &str = "quit";
pub const QUIT_LABEL: &str = "Quit PrinterPilot";

/// What a clicked menu item id means. An id this file did not make is `None` and does nothing.
pub fn tray_click(id: &str) -> Option<TrayClick> {
    if id == OPEN_ID {
        return Some(TrayClick::OpenWindow);
    }
    if id == QUIT_ID {
        return Some(TrayClick::Quit);
    }
    id.strip_prefix(PRINTER_PREFIX).filter(|p| !p.is_empty()).map(|p| TrayClick::Printer(p.to_string()))
}

// ------------------------------------------------------------------------------------------------ closing the window

/// CLOSING THE WINDOW DOES NOT QUIT (review gap 11). The window hides and the app stays in the menu bar (the system tray
/// on Windows), so a printer's alerts keep arriving as notifications. Quit, from the tray menu or the app menu, quits.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum OnClose {
    HideToTray,
    Close,
}

pub fn on_close(quitting: bool) -> OnClose {
    if quitting {
        OnClose::Close
    } else {
        OnClose::HideToTray
    }
}

/// Where the app keeps running, in this platform's words.
pub fn tray_place(windows: bool) -> &'static str {
    if windows {
        "the system tray"
    } else {
        "the menu bar"
    }
}

/// Said once, the first time the window is closed in a run, so closing never looks like quitting.
pub fn still_running(windows: bool) -> (String, String) {
    (
        "PrinterPilot is still running".to_string(),
        format!("It is in {} and will tell you when a printer needs you. Choose Quit PrinterPilot there to stop it.", tray_place(windows)),
    )
}

/// With the window hidden nobody is looking at the screen that used to raise the notifications, so the app does it itself.
pub fn sweep_in_background(window_visible: bool) -> bool {
    !window_visible
}

// ------------------------------------------------------------------------------------------------ clicking a notification

/// The operating system's number for a printer's notification: the same alert always gets the same number, and it is
/// never 0 (a number the plugin reads as "none").
pub fn banner_id(alert_id: &str) -> i32 {
    // FNV-1a, folded to a positive i32: stable across runs and platforms (the standard hasher is not).
    let mut h: u32 = 0x811c9dc5;
    for b in alert_id.bytes() {
        h ^= b as u32;
        h = h.wrapping_mul(0x01000193);
    }
    ((h & 0x7fff_ffff) as i32).max(1)
}

/// Which printer each notification on screen is about, so a click opens that printer. Kept for the newest few hundred.
///
/// TWO ROADS IN, because the operating systems differ. Windows (and a Mac whose banners are presented) reports a click on
/// the notification itself (`clicked`). A Mac does not always: with a Focus on, or once a banner has gone to Notification
/// Centre, the notification library has stopped listening and the click only ACTIVATES the app (found running the real app
/// against a fake hub: the record was delivered, the click reached nothing). So a Mac also asks `activated` when the app
/// comes to the front with its window hidden: the newest printer notification not yet opened, if it is recent.
#[derive(Default)]
pub struct Banners(Mutex<Vec<Banner>>);

#[derive(Debug, Clone)]
struct Banner {
    id: i32,
    printer: String,
    at: std::time::Instant,
    opened: bool,
}

pub const BANNERS_KEPT: usize = 200;
/// A notification older than this is not what bringing the app forward is about.
pub const BANNER_FRESH: std::time::Duration = std::time::Duration::from_secs(30 * 60);

impl Banners {
    pub fn remember(&self, banner: i32, printer_id: &str) {
        self.remember_at(banner, printer_id, std::time::Instant::now())
    }

    pub fn remember_at(&self, banner: i32, printer_id: &str, at: std::time::Instant) {
        let mut v = self.0.lock().unwrap_or_else(|e| e.into_inner());
        v.retain(|b| b.id != banner);
        v.push(Banner { id: banner, printer: printer_id.to_string(), at, opened: false });
        if v.len() > BANNERS_KEPT {
            let extra = v.len() - BANNERS_KEPT;
            v.drain(..extra);
        }
    }

    /// A click on a notification (`tap`): open the printer it is about. A click this app did not post, or an action that
    /// is not a click, does nothing but bring the window forward (`None`).
    pub fn clicked(&self, action_id: &str, banner: Option<i32>) -> Option<Action> {
        if action_id != "tap" {
            return None;
        }
        let banner = banner?;
        let mut v = self.0.lock().unwrap_or_else(|e| e.into_inner());
        v.iter_mut().find(|b| b.id == banner).map(|b| {
            b.opened = true;
            Action::OpenPrinter { id: b.printer.clone() }
        })
    }

    /// The app came to the front while its window was hidden (a click on one of its notifications does this on a Mac):
    /// open the printer of the newest notification not yet opened, if it is fresh, and only once. None: just show the window.
    pub fn activated(&self, now: std::time::Instant) -> Option<Action> {
        let mut v = self.0.lock().unwrap_or_else(|e| e.into_inner());
        let newest = v.iter_mut().rev().find(|b| !b.opened)?;
        if now.saturating_duration_since(newest.at) > BANNER_FRESH {
            return None;
        }
        // Every older one is spent too: bringing the app forward is about the newest, and must not walk back through the rest.
        let printer = newest.printer.clone();
        for b in v.iter_mut() {
            b.opened = true;
        }
        Some(Action::OpenPrinter { id: printer })
    }
}

/// Did the app just come to the front with its window hidden? Only the change counts, and only while hidden.
pub fn came_forward_hidden(was_active: bool, is_active: bool, window_visible: bool) -> bool {
    !was_active && is_active && !window_visible
}

// ------------------------------------------------------------------------------------------------ the badge

/// Tauri 2 has no numeric badge on Windows. Pinned by a test: change it only by building one.
pub const WINDOWS_SHOWS_COUNT: bool = false;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Badge {
    /// The dock badge on the Mac: the number, or `None` to remove it.
    pub count: Option<i64>,
    /// The Windows taskbar overlay: a dot when anything is unread, never a number.
    pub overlay_dot: bool,
}

pub fn badge_for(unread: usize) -> Badge {
    Badge { count: (unread > 0).then_some(unread as i64), overlay_dot: unread > 0 }
}

pub const DOT_SIZE: u32 = 16;

/// A 16x16 RGBA red dot with a transparent corner, for the Windows overlay. No image codec is needed.
pub fn overlay_dot_rgba() -> Vec<u8> {
    let c = (DOT_SIZE as f32 - 1.0) / 2.0;
    let r = DOT_SIZE as f32 / 2.0 - 0.5;
    let mut out = Vec::with_capacity((DOT_SIZE * DOT_SIZE * 4) as usize);
    for y in 0..DOT_SIZE {
        for x in 0..DOT_SIZE {
            let (dx, dy) = (x as f32 - c, y as f32 - c);
            if dx * dx + dy * dy <= r * r {
                out.extend_from_slice(&[0xD9, 0x2B, 0x2B, 0xFF]);
            } else {
                out.extend_from_slice(&[0, 0, 0, 0]);
            }
        }
    }
    out
}

// ------------------------------------------------------------------------------------------------ a drop

/// A model larger than this is refused rather than read whole into memory by an accidental drop.
pub const MAX_DROP_BYTES: u64 = 256 * 1024 * 1024;
pub const DROP_ONE_AT_A_TIME: &str = "Drop one model at a time.";
pub const DROP_NOTHING: &str = "There was no file in that drop.";

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum DropDecision {
    Import { path: PathBuf, file_name: String },
    Refuse(String),
}

/// The kinds a drop takes: the models Make's "add a file from this computer" takes, minus a zip (which may hold
/// anything) and minus G-code (already sliced, so it belongs in Files).
pub const DROP_KINDS: [&str; 4] = ["stl", "3mf", "step", "stp"];

pub fn decide_drop(paths: &[PathBuf]) -> DropDecision {
    match paths {
        [] => DropDecision::Refuse(DROP_NOTHING.to_string()),
        [one] => {
            let file_name = one.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default();
            let ext = crate::make::extension(&file_name);
            if DROP_KINDS.contains(&ext.as_str()) {
                DropDecision::Import { path: one.clone(), file_name }
            } else if ext == "gcode" {
                // The same sentence the Make arrival gives for it.
                DropDecision::Refuse(crate::make::arrival_words(&file_name).refused.unwrap_or_default())
            } else {
                let shown = if file_name.is_empty() { "That".to_string() } else { file_name };
                DropDecision::Refuse(format!("{shown} is not a model file. Drop a 3MF, STL or STEP file."))
            }
        }
        _ => DropDecision::Refuse(DROP_ONE_AT_A_TIME.to_string()),
    }
}

/// Refuses a file too big to read whole. `len` is what the file system said.
pub fn size_refusal(file_name: &str, len: u64) -> Option<String> {
    (len > MAX_DROP_BYTES).then(|| format!("{file_name} is too big to add by dropping it here. Put it in your PrinterPilot folder on the hub's Mac instead."))
}

/// A path the caller will read: a file, not a folder named like one.
pub fn is_droppable_file(p: &Path) -> bool {
    p.is_file()
}

// ------------------------------------------------------------------------------------------------ links

pub const MAX_LINK: usize = 2048;
pub const IGNORED: &str = "That link isn't one PrinterPilot can open, so it was ignored.";
/// The desktop pairs with the phone's code and never by link. (The phone shows it under Settings.)
pub const PAIR_BY_LINK: &str = "This computer doesn't pair by a link. On your phone, open PrinterPilot, go to Settings and choose \"Show a code for another phone\", then type the code here.";

/// What the window should do. Serialised to the webview as `{ "kind": ..., ... }`.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum Action {
    /// The Printers tab on that printer.
    #[serde(rename_all = "camelCase")]
    OpenPrinter { id: String },
    /// A Library model, the way Make's own "open in Library" does.
    #[serde(rename_all = "camelCase")]
    OpenLibrary { id: String },
    /// A dropped model was added; Make opens on it.
    #[serde(rename_all = "camelCase")]
    Dropped { arrived: crate::make::Arrived },
    /// A sentence to show and nothing else. `bad` is true when something was refused.
    #[serde(rename_all = "camelCase")]
    Notice { text: String, bad: bool },
    /// A web page with a model on it (`printerpilot://import?url=`, or a link pasted into the window): the window asks
    /// "Add to Library?" with the phone's words (`link_review`), and only his Add saves it (review gap 16).
    #[serde(rename_all = "camelCase")]
    ImportLink { url: String },
    /// Files dropped on the window while Chat is open: staged for the message being written (never added to the Library).
    #[serde(rename_all = "camelCase")]
    ChatFiles { staged: crate::chat::StagedFiles },
}

impl Action {
    pub fn refused(text: impl Into<String>) -> Action {
        Action::Notice { text: text.into(), bad: true }
    }
    pub fn said(text: impl Into<String>) -> Action {
        Action::Notice { text: text.into(), bad: false }
    }
}

/// A printer id is minted by the hub from whatever the printer calls itself, so it is held only to "not a path and not a
/// control character" (the phone's `validatedPrinterID`): a serial with a `+` or `:` in it must still open.
pub fn valid_printer_id(raw: &str) -> bool {
    raw.chars().count() <= 128 && !raw.contains("..") && !raw.contains('/') && !raw.contains('\\') && !raw.chars().any(|c| c.is_control())
}

/// Library ids are opaque but never a path: ASCII letters, digits, `.`, `_`, `-`, starting with a letter or digit
/// (the phone's `validatedLibraryID`).
pub fn valid_library_id(raw: &str) -> bool {
    raw.chars().count() <= 128
        && !raw.contains("..")
        && raw.chars().next().map(|c| c.is_ascii_alphanumeric()).unwrap_or(false)
        && raw.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-'))
}

/// Public-looking host: has a dot, is not `localhost`/`.local`/`.localhost`, is not an IPv4 or IPv6 literal (the phone's
/// `isPublicLookingHost`), so a web page cannot aim the app at the home network.
pub fn public_looking_host(host: &str) -> bool {
    let host = host.to_lowercase();
    if !host.contains('.') || host == "localhost" || host.ends_with(".local") || host.ends_with(".localhost") {
        return false;
    }
    if host.contains(':') || host.starts_with('[') {
        return false;
    }
    let labels: Vec<&str> = host.split('.').collect();
    if labels.iter().any(|l| l.is_empty()) {
        return false;
    }
    !labels.iter().all(|l| l.chars().all(|c| c.is_ascii_digit()))
}

/// The phone's `validatedImportURL`: https, no credentials, a public-looking host, not too long.
pub fn valid_import_url(raw: &str) -> bool {
    if raw.chars().count() > MAX_LINK {
        return false;
    }
    let Ok(u) = url::Url::parse(raw) else { return false };
    u.scheme() == "https" && u.username().is_empty() && u.password().is_none() && u.host_str().map(public_looking_host).unwrap_or(false)
}

/// The one value of query item `name`: `Err` when it is given twice or not at all or empty (the phone's duplicate and
/// missing-value rejections), which the desktop says in one sentence, like the phone.
fn single(pairs: &[(String, String)], name: &str) -> Result<String, ()> {
    let v: Vec<&String> = pairs.iter().filter(|(k, _)| k == name).map(|(_, v)| v).collect();
    match v.as_slice() {
        [one] if !one.is_empty() => Ok((*one).clone()),
        _ => Err(()),
    }
}

/// Everything that arrives as a `printerpilot://` link goes through here, and the answer only ever changes which screen
/// is showing or says a sentence. Nothing is fetched and nothing is started.
pub fn route_link(raw: &str) -> Action {
    if raw.chars().count() > MAX_LINK {
        return Action::refused(IGNORED);
    }
    let Ok(u) = url::Url::parse(raw) else { return Action::refused(IGNORED) };
    if !u.scheme().eq_ignore_ascii_case("printerpilot") {
        return Action::refused(IGNORED);
    }
    // `printerpilot://import?...`: the action is the host. Nothing else is a route.
    let action = u.host_str().unwrap_or("").to_lowercase();
    if !(u.path().is_empty() || u.path() == "/") {
        return Action::refused(IGNORED);
    }
    let pairs: Vec<(String, String)> = u.query_pairs().map(|(k, v)| (k.to_string(), v.to_string())).collect();
    match action.as_str() {
        // The phone claims a pairing link before any other, usable or not. Here it is refused whatever it carries.
        "pair" => Action::refused(PAIR_BY_LINK),
        "printer" => match single(&pairs, "id") {
            Ok(id) if valid_printer_id(&id) => Action::OpenPrinter { id },
            _ => Action::refused(IGNORED),
        },
        "open" => match single(&pairs, "id") {
            Ok(id) if valid_library_id(&id) => Action::OpenLibrary { id },
            _ => Action::refused(IGNORED),
        },
        "import" => match single(&pairs, "url") {
            Ok(link) if valid_import_url(&link) => Action::ImportLink { url: link },
            _ => Action::refused(IGNORED),
        },
        _ => Action::refused(IGNORED),
    }
}

// ------------------------------------------------------------------------------------------------ a link brought in

/// The site a model page is on, by name (the phone's `sourceSite`): the three it knows, else the host.
pub fn site_of(url: &str) -> String {
    let host = url::Url::parse(url).ok().and_then(|u| u.host_str().map(|h| h.trim_start_matches("www.").to_lowercase())).unwrap_or_default();
    let named = |d: &str| host == d || host.ends_with(&format!(".{d}"));
    if named("makerworld.com") {
        "MakerWorld".into()
    } else if named("printables.com") {
        "Printables".into()
    } else if named("thingiverse.com") {
        "Thingiverse".into()
    } else if named("myminifactory.com") {
        "MyMiniFactory".into()
    } else {
        host
    }
}

/// What the "Add this link?" sheet says: the phone's `ArrivalCopy` for a link with no picture, word for word.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LinkReview {
    pub url: String,
    pub site: String,
    pub known: Vec<String>,
    pub unknown: Vec<String>,
    pub add_button: String,
    pub not_now_button: String,
}

/// `Err` (a sentence) for anything the phone would not take: not https, credentials, a home-network host, too long.
pub fn link_review(raw: &str) -> Result<LinkReview, String> {
    let url = raw.trim();
    if !valid_import_url(url) {
        return Err(NOT_A_MODEL_LINK.to_string());
    }
    let site = site_of(url);
    Ok(LinkReview {
        url: url.to_string(),
        known: vec![
            format!("A link to a page on {site}. No model file has been downloaded."),
            "Adding it saves a bookmark: the address, title, author, licence. Not a copy of the page.".to_string(),
        ],
        unknown: vec![
            "Which file you will download from it, and which printer that file was prepared for.".to_string(),
            "The licence, so check the page before you sell prints of it.".to_string(),
        ],
        site,
        add_button: "Add to Library".to_string(),
        not_now_button: "Not now".to_string(),
    })
}

pub const NOT_A_MODEL_LINK: &str = "That isn't a web address PrinterPilot can save. Copy the model page's address (it starts with https://) and paste it again.";

/// The `metadata` part of `POST /v1/library/models` for a link: the phone's `ModelOrigin` for a bookmark.
pub fn bookmark_metadata(client_id: &str, review: &LinkReview) -> serde_json::Value {
    serde_json::json!({ "client_id": client_id, "kind": "bookmark", "source_url": review.url, "source_site": review.site })
}

// ------------------------------------------------------------------------------------------------ the hand-off

/// What happened outside the window and the window has not yet been told. Held here, not sent as an event alone, because
/// a link that LAUNCHES the app arrives before the webview has anything listening: an event would be lost. The window
/// asks (`outside_take`) when it is ready and again whenever it is woken.
#[derive(Default)]
pub struct Pending(Mutex<Vec<Action>>);

/// More than this and the oldest is dropped: a flood of links is not a queue worth keeping.
pub const PENDING_CAP: usize = 20;

impl Pending {
    pub fn push(&self, a: Action) {
        let mut v = self.0.lock().unwrap_or_else(|e| e.into_inner());
        // A cold start from a link can announce it twice (the launch URL and the open-URL event): once is enough.
        if v.last() == Some(&a) {
            return;
        }
        v.push(a);
        if v.len() > PENDING_CAP {
            v.remove(0);
        }
    }
    pub fn take(&self) -> Vec<Action> {
        std::mem::take(&mut *self.0.lock().unwrap_or_else(|e| e.into_inner()))
    }
}

#[cfg(test)]
mod tests;
