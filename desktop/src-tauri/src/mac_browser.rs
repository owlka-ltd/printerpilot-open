//! BROWSING THE HUB'S MAC, in words: the phone's `MacFileBrowser` (places, folders, the "Where should it live?" question),
//! as one reusable piece. The Queue's "Add a file" uses it today; the Prepare flow will too, so NOTHING here is queue-shaped.
//! What to do with the chosen file is the CALLER'S step (`MacBrowser.tsx` takes it as a prop).
//!
//! THE RULES THIS FILE KEEPS
//!
//! * **It browses the HUB's computer and never this one.** Every path is one the hub sent (a place's, an entry's), every
//!   read is a hub route (`hub/browse.rs`), and there is no `std::fs` in this file (a test reads the source to prove it).
//!   The app may be running on a Windows PC; the files are on the hub's Mac. So it is "your Mac" in every sentence, and the
//!   computer running the app is "this computer", never "this Mac".
//! * **Looking is reading.** Places and folders are GETs. Choosing a file asks the hub what that means (`/v1/folder/open`:
//!   it moves and copies nothing) and only the customer's answer to "Where should it live?" moves or copies anything.
//! * **The hub decides what may be seen** (its places, its refusals, its hidden files). A refusal is quoted: the hub's
//!   `reason` and `fix`, as `HubError` joins them.
//! * **Rust decides, React renders.** The section titles, the order, the dimmed rows, the breadcrumb, the sort, the search,
//!   the question and the words under every button are made here.

use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::hub::{self, Hub, HubError};
use crate::{with_hub, AppState};

/// The id the hub gives the customer's PrinterPilot folder in its list of places.
pub const FOLDER_PLACE_ID: &str = "printerpilot";

pub const PLACES_UNAVAILABLE_TITLE: &str = "Your Mac's files aren't available";
pub const OLD_HUB_PLACES: &str = "This hub can't show the files on your Mac yet. Update the hub on your Mac to browse them.";
pub const OLD_HUB_ANSWER: &str = "Your hub can't do that yet. Update the PrinterPilot hub on your Mac.";
pub const FOLDER_NOTE: &str = "Everything you open, download or make is kept here until you delete it.";
pub const SEARCH_PROMPT: &str = "Search this folder";
pub const TRUNCATED_NOTE: &str = "This folder is very large, so only the first part is shown. Use the search box or open a subfolder.";
pub const QUESTION_INTRO: &str = "This file is not in your PrinterPilot folder. What should happen to it?";
pub const QUESTION_FOOTER: &str = "Your answer is remembered for this file. You can change it later from the Make tab.";
pub const QUESTION_NOT_NOW: &str = "Not now";
pub const QUESTION_TITLE: &str = "Where should it live?";

/// The kinds the hub calls a model: what a browser offers by default.
pub const MODEL_KINDS: [&str; 3] = ["3mf", "stl", "gcode"];

// ------------------------------------------------------------------------------------- the wire

#[derive(Debug, Default, Deserialize)]
struct WirePlaces {
    #[serde(default)]
    places: Vec<WirePlace>,
}

#[derive(Debug, Deserialize)]
struct WirePlace {
    id: String,
    #[serde(default)]
    name: String,
    /// `folder` or `cloud`.
    #[serde(default)]
    kind: String,
    path: String,
}

#[derive(Debug, Deserialize)]
struct WireListing {
    path: String,
    #[serde(default)]
    name: String,
    /// Absent at the top of a place: there is nowhere further up the customer may go.
    #[serde(default)]
    parent: Option<String>,
    #[serde(default)]
    entries: Vec<WireEntry>,
    #[serde(default)]
    truncated: bool,
}

#[derive(Debug, Deserialize)]
struct WireEntry {
    name: String,
    path: String,
    #[serde(default)]
    is_dir: bool,
    #[serde(default)]
    size: Option<u64>,
    #[serde(default)]
    modified: Option<String>,
    #[serde(default)]
    kind: Option<String>,
}

// ------------------------------------------------------------------------------------- places

/// A starting point. The screen hands the list back when it opens a folder, so the breadcrumb can name the place.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Place {
    pub id: String,
    pub name: String,
    pub path: String,
    pub cloud: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PlacesSection {
    pub title: String,
    /// A sentence under the section: what the PrinterPilot folder is, or which cloud drives were not found.
    pub note: Option<String>,
    pub places: Vec<Place>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PlacesView {
    pub sections: Vec<PlacesSection>,
    /// Every place, flat: what `folder_view` is given back.
    pub places: Vec<Place>,
    pub search_prompt: String,
}

fn place_of(p: WirePlace) -> Place {
    let cloud = p.kind == "cloud";
    Place { id: p.id, name: p.name, path: p.path, cloud }
}

/// The four cloud drives the hub looks for, by the id prefix it gives each place (`gdrive`, `gdrive-2`, ...).
const CLOUD_SERVICES: [(&str, &str); 4] =
    [("gdrive", "Google Drive"), ("dropbox", "Dropbox"), ("onedrive", "OneDrive"), ("icloud", "iCloud Drive")];

fn joined(names: &[&str]) -> String {
    match names {
        [] => String::new(),
        [one] => (*one).to_string(),
        [a, b] => format!("{a} or {b}"),
        [rest @ .., last] => format!("{} or {last}", rest.join(", ")),
    }
}

/// What the cloud section says about drives the hub did NOT find. A section that simply vanishes looks the same as a
/// working but empty one, so absence is said in words. `None` only when every drive was found.
pub fn missing_cloud_note(places: &[Place]) -> Option<String> {
    let service_of = |p: &Place| {
        CLOUD_SERVICES.iter().find(|(id, _)| p.id == *id || p.id.starts_with(&format!("{id}-"))).map(|(id, _)| id.to_string()).unwrap_or_else(|| p.id.clone())
    };
    let present: Vec<String> = places.iter().filter(|p| p.cloud).map(service_of).collect();
    let missing: Vec<&str> = CLOUD_SERVICES.iter().filter(|(id, _)| !present.iter().any(|p| p == id)).map(|(_, n)| *n).collect();
    if missing.is_empty() {
        return None;
    }
    let list = if missing.len() == CLOUD_SERVICES.len() { "No cloud drive folder".to_string() } else { format!("No folder for {}", joined(&missing)) };
    Some(format!("{list} was found on your Mac. A drive shows up here only when its app is installed on the Mac and syncing."))
}

/// The places screen. The PrinterPilot folder is the top option, above Desktop, Downloads and the cloud
/// drives; it is drawn first whatever order the hub sent them in.
pub fn places_view(wire: &Value) -> Result<PlacesView, String> {
    let w: WirePlaces = serde_json::from_value(wire.clone()).map_err(|_| "The hub's list of places on your Mac could not be read. Try again in a moment.".to_string())?;
    let places: Vec<Place> = w.places.into_iter().map(place_of).collect();
    let pinned: Vec<Place> = places.iter().filter(|p| p.id == FOLDER_PLACE_ID).cloned().collect();
    let mac: Vec<Place> = places.iter().filter(|p| !p.cloud && p.id != FOLDER_PLACE_ID).cloned().collect();
    let cloud: Vec<Place> = places.iter().filter(|p| p.cloud).cloned().collect();
    let mut sections = Vec::new();
    if !pinned.is_empty() {
        sections.push(PlacesSection { title: "Your PrinterPilot folder".into(), note: Some(FOLDER_NOTE.into()), places: pinned });
    }
    sections.push(PlacesSection { title: "On your Mac".into(), note: None, places: mac });
    sections.push(PlacesSection { title: "Cloud drives on your Mac".into(), note: missing_cloud_note(&places), places: cloud });
    Ok(PlacesView { sections, places, search_prompt: SEARCH_PROMPT.into() })
}

// ------------------------------------------------------------------------------------- a folder

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Crumb {
    pub name: String,
    pub path: String,
}

/// One row of a folder. `modified` is the hub's own timestamp, carried so the screen can ask for the date order without a
/// second trip to the hub.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Row {
    pub name: String,
    pub path: String,
    pub is_dir: bool,
    /// `3mf`, `stl` or `gcode` for a model.
    pub kind: Option<String>,
    /// Tapping does something: a folder always, a file only when the caller accepts it.
    pub tappable: bool,
    /// Drawn at reduced strength. Only ever a file the caller refuses, never one it accepts.
    pub dimmed: bool,
    /// The row carries the model's own picture in place of a generic symbol.
    pub wants_picture: bool,
    pub detail: Option<String>,
    pub modified: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SortChoice {
    pub id: String,
    pub label: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FolderView {
    pub path: String,
    pub name: String,
    pub crumbs: Vec<Crumb>,
    /// Where Back goes: the folder above, or `None` at the top of a place (Back then returns to the list of places).
    pub up: Option<String>,
    pub rows: Vec<Row>,
    /// "Nothing in this folder." when there are no rows.
    pub empty: Option<String>,
    pub truncated: Option<String>,
    pub sorts: Vec<SortChoice>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Arranged {
    pub rows: Vec<Row>,
    pub empty: Option<String>,
}

pub fn sorts() -> Vec<SortChoice> {
    vec![SortChoice { id: "name".into(), label: "Name".into() }, SortChoice { id: "date".into(), label: "Date modified".into() }]
}

/// Place, then each folder down to `current`. Empty when `current` is not inside the place.
pub fn breadcrumb(place_name: &str, place_path: &str, current: &str) -> Vec<Crumb> {
    let root = if place_path.len() > 1 { place_path.trim_end_matches('/') } else { place_path };
    let inside = current == root || current.starts_with(&format!("{root}/"));
    if !inside {
        return Vec::new();
    }
    let mut out = vec![Crumb { name: place_name.to_string(), path: root.to_string() }];
    let mut walked = root.to_string();
    for part in current[root.len()..].split('/').filter(|p| !p.is_empty()) {
        walked.push('/');
        walked.push_str(part);
        out.push(Crumb { name: part.to_string(), path: walked.clone() });
    }
    out
}

/// The place a folder belongs to: the most specific one that contains it.
pub fn place_containing<'a>(path: &str, places: &'a [Place]) -> Option<&'a Place> {
    places.iter().filter(|p| path == p.path || path.starts_with(&format!("{}/", p.path))).max_by_key(|p| p.path.len())
}

fn row_of(e: WireEntry, accepts: &[String], now: DateTime<Utc>) -> Row {
    let is_model = e.kind.is_some();
    let accepted = e.kind.as_deref().map_or(false, |k| accepts.iter().any(|a| a == k));
    let usable = e.is_dir || accepted;
    let when = e.modified.as_deref().and_then(|m| DateTime::parse_from_rfc3339(m).ok()).map(|d| crate::jobs::relative(d.with_timezone(&Utc), now));
    let detail = [e.size.map(size_words), when].into_iter().flatten().collect::<Vec<_>>().join(" · ");
    Row {
        name: e.name,
        path: e.path,
        is_dir: e.is_dir,
        wants_picture: !e.is_dir && is_model,
        kind: e.kind,
        tappable: usable,
        dimmed: !usable,
        detail: (!detail.is_empty()).then_some(detail),
        modified: e.modified,
    }
}

/// The phone's `ByteCountFormatter` (file style): `queue::size_text` from a kilobyte up, and bytes in words below it, so a small
/// text file does not read "0 KB".
pub fn size_words(bytes: u64) -> String {
    match bytes {
        0 => "Zero KB".to_string(),
        1 => "1 byte".to_string(),
        b if b < 1000 => format!("{b} bytes"),
        b => crate::queue::size_text(b),
    }
}

fn default_accepts(accepts: &[String]) -> Vec<String> {
    if accepts.is_empty() { MODEL_KINDS.iter().map(|k| k.to_string()).collect() } else { accepts.to_vec() }
}

/// Folders first, always, as Finder does; then by the chosen order. `date` puts the newest first. The query keeps rows whose
/// name contains it, ignoring case.
pub fn arrange(rows: Vec<Row>, sort: &str, query: &str) -> Arranged {
    let q = query.trim().to_lowercase();
    let mut kept: Vec<Row> = if q.is_empty() { rows } else { rows.into_iter().filter(|r| r.name.to_lowercase().contains(&q)).collect() };
    let when = |r: &Row| r.modified.as_deref().and_then(|m| DateTime::parse_from_rfc3339(m).ok()).map(|d| d.with_timezone(&Utc));
    kept.sort_by(|a, b| {
        b.is_dir.cmp(&a.is_dir).then_with(|| {
            let by_name = crate::sort::standard_compare(&a.name, &b.name);
            if sort == "date" {
                // `None` is the oldest there is, so a row with no date goes last.
                when(b).cmp(&when(a)).then(by_name)
            } else {
                by_name
            }
        })
    });
    let empty = kept.is_empty().then(|| if q.is_empty() { "Nothing in this folder.".to_string() } else { format!("Nothing here matches \"{}\".", query.trim()) });
    Arranged { rows: kept, empty }
}

/// One folder, as the hub listed it. `places` is the list `places_view` gave, handed back so the breadcrumb can name the place
/// a link landed in. `accepts` is the kinds the caller can use (empty = any model); other files stay in the list, dimmed.
pub fn folder_view(wire: &Value, places: &[Place], accepts: &[String], now: DateTime<Utc>) -> Result<FolderView, String> {
    let w: WireListing = serde_json::from_value(wire.clone()).map_err(|_| "The hub's list of that folder could not be read. Try again in a moment.".to_string())?;
    let accepts = default_accepts(accepts);
    let place = place_containing(&w.path, places);
    let crumbs = place.map(|p| breadcrumb(&p.name, &p.path, &w.path)).unwrap_or_default();
    // Back goes up only while the folder above is still inside the same place; from the top of a place it returns to the
    // list of places (the hub sends no `parent` there, but a link can leave one pointing out of the place).
    let up = match (&w.parent, place) {
        (Some(parent), Some(p)) if parent.starts_with(&p.path) => Some(parent.clone()),
        _ => None,
    };
    let truncated = w.truncated.then(|| TRUNCATED_NOTE.to_string());
    let name = if w.name.is_empty() { "Files".to_string() } else { w.name };
    let arranged = arrange(w.entries.into_iter().map(|e| row_of(e, &accepts, now)).collect(), "name", "");
    Ok(FolderView { path: w.path, name, crumbs, up, rows: arranged.rows, empty: arranged.empty, truncated, sorts: sorts() })
}

// ------------------------------------------------------------------------------------- choosing a file

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Choice {
    /// `move`, `copy` or `leave`: what `answer` sends back.
    pub choice: String,
    pub title: String,
    /// What it DOES, written by the hub, so the consequence is on screen before the choice.
    pub consequence: String,
}

/// "Where should it live?" Nothing has been moved or copied while this is on screen.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Question {
    pub path: String,
    pub name: String,
    pub title: String,
    pub intro: String,
    /// Why the customer is being asked again, when they answered for this file before.
    pub note: Option<String>,
    pub options: Vec<Choice>,
    pub footer: String,
    pub not_now: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum Resolution {
    /// Go ahead with this file. `path` is where the hub says to work on it.
    #[serde(rename = "use")]
    Use { path: String, name: String },
    #[serde(rename = "ask")]
    Ask { question: Question },
    #[serde(rename = "failed")]
    Failed { message: String },
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum AnswerOutcome {
    #[serde(rename = "done")]
    Done { path: String, name: String, notes: Vec<String> },
    #[serde(rename = "failed")]
    Failed { message: String },
}

pub const CHOICES: [&str; 3] = ["move", "copy", "leave"];

/// What the hub said choosing this file means. `entry_name` is the name the row had, used only if the hub sends none.
pub fn resolution(answer: &Value, path: &str, entry_name: &str) -> Resolution {
    let text = |k: &str| answer.get(k).and_then(Value::as_str).filter(|s| !s.is_empty());
    if text("decision") == Some("ask") {
        let options = answer
            .get("options")
            .and_then(Value::as_array)
            .map(|a| {
                a.iter()
                    .filter_map(|o| {
                        let choice = o.get("choice")?.as_str()?;
                        // A choice this app does not know is not offered: pressing it would be refused anyway.
                        CHOICES.contains(&choice).then(|| Choice {
                            choice: choice.to_string(),
                            title: o.get("title").and_then(Value::as_str).unwrap_or(choice).to_string(),
                            consequence: o.get("consequence").and_then(Value::as_str).unwrap_or("").to_string(),
                        })
                    })
                    .collect()
            })
            .unwrap_or_default();
        return Resolution::Ask {
            question: Question {
                path: text("path").unwrap_or(path).to_string(),
                name: text("name").unwrap_or(entry_name).to_string(),
                title: QUESTION_TITLE.into(),
                intro: QUESTION_INTRO.into(),
                note: text("note").map(str::to_string),
                options,
                footer: QUESTION_FOOTER.into(),
                not_now: QUESTION_NOT_NOW.into(),
            },
        };
    }
    Resolution::Use { path: text("path").unwrap_or(path).to_string(), name: text("name").unwrap_or(entry_name).to_string() }
}

pub fn answer_outcome(chosen: &Value, path: &str, entry_name: &str) -> AnswerOutcome {
    let text = |k: &str| chosen.get(k).and_then(Value::as_str).filter(|s| !s.is_empty());
    let notes = chosen.get("notes").and_then(Value::as_array).map(|a| a.iter().filter_map(|n| n.as_str().map(str::to_string)).collect()).unwrap_or_default();
    AnswerOutcome::Done { path: text("path").unwrap_or(path).to_string(), name: text("name").unwrap_or(entry_name).to_string(), notes }
}

// ------------------------------------------------------------------------------------- the commands' bodies

/// A hub error becomes the screen's sentence, except the two that mean this computer is no longer talking to the hub: those
/// stay errors, so the app's own "not signed in / not answering" handling sees them.
fn said(e: HubError) -> Result<String, HubError> {
    match e {
        e @ (HubError::NotPaired | HubError::HubSilent(_)) => Err(e),
        e => Ok(e.to_string()),
    }
}

pub async fn places_in(state: &AppState) -> Result<PlacesView, String> {
    with_hub(state, |h: Hub| async move {
        match h.files_places().await {
            Ok(v) => places_view(&v).map_err(HubError::Other),
            Err(e) if hub::is_route_missing(&e) => Err(HubError::Other(OLD_HUB_PLACES.to_string())),
            Err(e) => Err(e),
        }
    })
    .await
}

pub async fn folder_in(state: &AppState, path: &str, places: &[Place], accepts: &[String]) -> Result<FolderView, String> {
    let (path, places, accepts) = (path.to_string(), places.to_vec(), accepts.to_vec());
    with_hub(state, move |h: Hub| {
        let (path, places, accepts) = (path.clone(), places.clone(), accepts.clone());
        async move {
            let v = h.files_list(&path).await?;
            folder_view(&v, &places, &accepts, Utc::now()).map_err(HubError::Other)
        }
    })
    .await
}

pub async fn resolve_in(state: &AppState, path: &str, name: &str) -> Result<Resolution, String> {
    let (path, name) = (path.to_string(), name.to_string());
    with_hub(state, move |h: Hub| {
        let (path, name) = (path.clone(), name.clone());
        async move {
            match h.folder_open(&path).await {
                Ok(v) => Ok(resolution(&v, &path, &name)),
                // A hub from before the PrinterPilot folder has no such route: it behaves as it did, the file is used where it is.
                Err(e) if hub::is_route_missing(&e) => Ok(Resolution::Use { path: path.clone(), name: name.clone() }),
                Err(e) => said(e).map(|message| Resolution::Failed { message }),
            }
        }
    })
    .await
}

pub async fn answer_in(state: &AppState, path: &str, name: &str, choice: &str) -> Result<AnswerOutcome, String> {
    let (path, name, choice) = (path.to_string(), name.to_string(), choice.to_string());
    with_hub(state, move |h: Hub| {
        let (path, name, choice) = (path.clone(), name.clone(), choice.clone());
        async move {
            if !CHOICES.contains(&choice.as_str()) {
                return Ok(AnswerOutcome::Failed { message: "Choose move, copy or leave.".to_string() });
            }
            match h.folder_choose(&path, &choice).await {
                Ok(v) => Ok(answer_outcome(&v, &path, &name)),
                Err(e) if hub::is_route_missing(&e) => Ok(AnswerOutcome::Failed { message: OLD_HUB_ANSWER.to_string() }),
                Err(e) => said(e).map(|message| AnswerOutcome::Failed { message }),
            }
        }
    })
    .await
}

#[cfg(test)]
mod tests;
