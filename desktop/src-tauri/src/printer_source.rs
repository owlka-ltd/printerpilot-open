//! WHAT THIS PRINTER'S OWN SETTINGS SAY IT DID: its macros with their full text, its config files, and the maker's open-source
//! firmware. A port of the phone's `PrinterSourceScreen`, `MacroDetailView` and `ConfigFileScreen` (`PrinterSourceView.swift`),
//! against the hub's own routes (`server.py`, `printer_source.py`, `vendor_source.py`):
//!
//! * `GET  /v1/printers/{id}/config/macros[?include_secrets=1]` -> `{macros: [{name, description, gcode, variables, renamed_from}], count, hidden, note}`
//! * `GET  /v1/printers/{id}/config`                            -> `{files: [{path, size, readable, why_not}], count}`
//! * `GET  /v1/printers/{id}/config/file?path=[&include_secrets=1]` -> `{path, text, hidden, note}`
//! * `GET  /v1/printers/{id}/source`                            -> `{repos: [{id, name, url, license, what}], downloaded: [{repo, revision, path}], note}`
//! * `GET  /v1/printers/{id}/source/file?repo=&path=`           -> `{repo, repository, revision, path, text, license, url}` (a file ALREADY downloaded; never downloads)
//! * `POST /v1/printers/{id}/source/fetch` <- `{repo, path}`    -> the same file, `downloaded_now` saying whether this call fetched it
//!
//! READ-ONLY, ABSOLUTELY. Every request but the one fetch is a GET, and the fetch downloads ONE named file from the maker's
//! public repository onto the hub. NOTHING is ever sent to a printer; there is no printer command route in this file.
//!
//! SECRETS ARE HIDDEN BY DEFAULT, by the hub, which hides a value only when its option is NAMED like a credential and says
//! which by name (`hidden`, `note`). This file passes that note on verbatim. `include_secrets=1` is sent ONLY when the person
//! switched "Show passwords and keys too" on, and is never sent otherwise (not as `=0`: the hub reads any other word as off, so
//! absence is the one spelling). SHOWING a value on this screen and LETTING THE ASSISTANT SEE it are two decisions: `secrets()`
//! makes the second impossible while the first is off, and switching the first off withdraws the second.
//!
//! A 404 is "this printer does not have it", an answer with its own meaning, never an error box. Anything else the hub refuses
//! is quoted in its own words (`reason` then `fix`).
//!
//! THREAT MODEL: accidents (a secret shown because a flag was spelled wrong, the assistant allowed by a switch that looks like
//! the display one, a path typed with spaces). It is not evasion-proof and does not try to be.

use serde::Serialize;
use serde_json::{json, Value};

use crate::hub::encode_query_value;
use crate::panels;

// ------------------------------------------------------------------------------------------------ the paths

/// `config/macros`, with `include_secrets=1` only when asked for.
pub fn macros_path(include_secrets: bool) -> String {
    if include_secrets { "config/macros?include_secrets=1".to_string() } else { "config/macros".to_string() }
}

pub const FILES_PATH: &str = "config";
pub const SOURCE_PATH: &str = "source";

pub fn file_path(path: &str, include_secrets: bool) -> String {
    let mut p = format!("config/file?path={}", encode_query_value(path));
    if include_secrets {
        p.push_str("&include_secrets=1");
    }
    p
}

pub fn source_file_path(repo: &str, path: &str) -> String {
    format!("source/file?repo={}&path={}", encode_query_value(repo), encode_query_value(path))
}

/// The body of `POST source/fetch`: the repository and ONE path, trimmed, as the phone sends it (`repo`, `path`; no revision, so
/// the hub pins the current one itself). An empty path is refused here and nothing is sent.
pub fn fetch_body(repo: &str, path: &str) -> Result<Value, String> {
    let (repo, path) = (repo.trim(), path.trim());
    if path.is_empty() {
        return Err("Type the name of the file to download first. Nothing was sent.".to_string());
    }
    if repo.is_empty() {
        return Err("The app did not know which repository to ask, so nothing was sent.".to_string());
    }
    Ok(json!({ "repo": repo, "path": path }))
}

// ------------------------------------------------------------------------------------------------ the two switches

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Secrets {
    /// DISPLAY ONLY: show the hidden values on this screen.
    pub show: bool,
    pub show_label: String,
    pub show_note: String,
    /// The separate choice. Only offered while `show` is on, and never on while it is off.
    pub share_offered: bool,
    pub share: bool,
    pub share_label: String,
    pub share_note: String,
}

/// Both switches from what the person has set. `share` is forced off whenever `show` is off, so hiding again withdraws the
/// assistant's permission too, and the model of the screen cannot hold "assistant may see" with "values hidden".
pub fn secrets(show: bool, share: bool) -> Secrets {
    let share = share && show;
    Secrets {
        show,
        show_label: "Show passwords and keys too".to_string(),
        show_note: "This only shows them on this screen. The assistant does not see them.".to_string(),
        share_offered: show,
        share,
        share_label: "Let the assistant see them too".to_string(),
        // The phone's two sentences (`PrinterSourceView.swift:156`), verbatim.
        share_note: if share {
            "The assistant will be sent these values with your next question, and it runs in the cloud.".to_string()
        } else {
            "Off: your questions are answered with the values still hidden.".to_string()
        },
    }
}

/// THE ONE PLACE the flag that goes to the hub is decided: true only while BOTH switches are on. The phone's
/// `shareSecretsWithAssistant` is already `on && includeSecrets` (`setShareSecretsWithAssistant`), and hiding clears it.
/// The desktop sends this flag and never a value: the hub reads the values itself and puts them in the prompt.
pub fn include_secrets(show: bool, share: bool) -> bool {
    show && share
}

pub const ASK_TITLE: &str = "Ask why it did something";
pub const ASK_SUGGESTIONS: [&str; 2] = ["Why did it home Z when I resumed?", "What does my pause macro do?"];

/// The "Ask why it did something" card (`AskWhyCard` on the phone): its title and example questions.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AskCard {
    pub title: String,
    pub suggestions: Vec<String>,
}

pub fn ask_card() -> AskCard {
    AskCard { title: ASK_TITLE.to_string(), suggestions: ASK_SUGGESTIONS.iter().map(|s| s.to_string()).collect() }
}

/// The downloaded firmware files the hub lists, as `{repo, path}`: the files the assistant may read
/// (`PrinterSourceModel.downloadedRefs`). Duplicates dropped, order kept.
pub fn downloaded_refs(source_wire: &Value) -> Vec<Value> {
    let mut seen: Vec<(String, String)> = Vec::new();
    for d in source_wire.get("downloaded").and_then(Value::as_array).map(|a| a.as_slice()).unwrap_or_default() {
        if let (Some(repo), Some(path)) = (nonempty(d, "repo"), nonempty(d, "path")) {
            if !seen.contains(&(repo.clone(), path.clone())) {
                seen.push((repo, path));
            }
        }
    }
    seen.into_iter().map(|(repo, path)| json!({ "repo": repo, "path": path })).collect()
}

/// `POST /v1/ask/why` for a printer: `AskWhySubject.printer(...).json` (`HubModelsAsk.swift:166`). `include_secrets` is a
/// bool and the body holds no value from the printer's configuration.
pub fn ask_body(question: &str, printer_id: &str, include_secrets: bool, source: Vec<Value>) -> Value {
    json!({
        "question": question.trim(),
        "subject": { "kind": "printer", "printer": printer_id, "include_secrets": include_secrets, "source": source }
    })
}

// ------------------------------------------------------------------------------------------------ the views

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MacroRow {
    pub name: String,
    /// The macro's description, else "Replaces Klipper's X" for a renamed one, else nothing.
    pub subtitle: Option<String>,
    pub description: Option<String>,
    /// Said above the text of a renamed macro.
    pub renamed_note: Option<String>,
    pub gcode: String,
    pub variables_heading: String,
    /// `name: value`, sorted by name.
    pub variables: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MacrosCard {
    pub heading: String,
    pub rows: Vec<MacroRow>,
    /// The hub's own sentence about what it hid, by option name. Never dropped.
    pub note: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FilesCard {
    pub heading: String,
    pub paths: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RepoRow {
    pub id: String,
    pub name: String,
    /// "what (licence)".
    pub line: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DownloadedRow {
    pub repo: String,
    pub path: String,
    /// "Downloaded: path at abc1234".
    pub line: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct VendorCard {
    pub heading: String,
    pub intro: String,
    pub repos: Vec<RepoRow>,
    /// The repository a download goes to: the first one, as on the phone.
    pub repo_id: String,
    pub placeholder: String,
    pub button: String,
    pub downloaded: Vec<DownloadedRow>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct NoneCard {
    pub title: String,
    pub message: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SourceScreen {
    pub title: String,
    /// Why there is nothing to show, else None. When it is set, `macros` is None and the rest is not drawn.
    pub none: Option<NoneCard>,
    pub macros: Option<MacrosCard>,
    pub files: Option<FilesCard>,
    pub vendor: Option<VendorCard>,
    pub secrets: Secrets,
    /// The question card, drawn only above a macros list (as on the phone). None when there is nothing to ask about.
    pub ask: Option<AskCard>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ConfigFileView {
    pub path: String,
    pub note: Option<String>,
    pub text: Option<String>,
    /// "Couldn't read it" and the reason, when there is no text.
    pub problem: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SourceFileView {
    pub path: String,
    /// "owner/name at abc1234", so what the file is can be cited.
    pub cite: String,
    pub licence: String,
    pub url: String,
    pub text: String,
    /// "Downloaded just now." or "Downloaded earlier."
    pub fetched_line: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FetchedView {
    pub file: SourceFileView,
    /// The list again, so the new file shows under "Downloaded". None if that second read failed (the file is still in hand).
    pub vendor: Option<VendorCard>,
}

// ------------------------------------------------------------------------------------------------ the builders

fn str_of(v: &Value, k: &str) -> Option<String> {
    v.get(k).and_then(Value::as_str).map(str::to_string)
}

fn nonempty(v: &Value, k: &str) -> Option<String> {
    str_of(v, k).map(|s| s.trim().to_string()).filter(|s| !s.is_empty())
}

fn short(rev: &str) -> String {
    rev.chars().take(7).collect()
}

/// A variable's value as the hub sent it (it sends strings; a number or bool is shown as written rather than dropped).
fn plain(v: &Value) -> String {
    match v {
        Value::String(s) => s.clone(),
        Value::Null => String::new(),
        other => other.to_string(),
    }
}

pub fn macros_card(printer_name: &str, wire: &Value) -> MacrosCard {
    let rows: Vec<MacroRow> = wire
        .get("macros")
        .and_then(Value::as_array)
        .map(|a| a.as_slice())
        .unwrap_or_default()
        .iter()
        .filter_map(|m| {
            let name = nonempty(m, "name")?;
            let description = nonempty(m, "description");
            let renamed = nonempty(m, "renamed_from");
            let mut variables: Vec<(String, String)> = m
                .get("variables")
                .and_then(Value::as_object)
                .map(|o| o.iter().map(|(k, v)| (k.clone(), plain(v))).collect())
                .unwrap_or_default();
            variables.sort_by(|a, b| a.0.cmp(&b.0));
            Some(MacroRow {
                subtitle: description.clone().or_else(|| renamed.as_ref().map(|r| format!("Replaces Klipper's {r}"))),
                description,
                renamed_note: renamed.map(|r| {
                    format!("This macro runs instead of Klipper's {r}. It only does what {r} does if its text below calls {r}.")
                }),
                gcode: str_of(m, "gcode").unwrap_or_default(),
                variables_heading: "Its variables".to_string(),
                variables: variables.into_iter().map(|(k, v)| format!("{k}: {v}")).collect(),
                name,
            })
        })
        .collect();
    let count = wire.get("count").and_then(Value::as_u64).map(|n| n as usize).unwrap_or(rows.len());
    MacrosCard { heading: format!("Macros on {printer_name} ({count})"), rows, note: nonempty(wire, "note") }
}

/// Only the files that can be read are listed (the others are JSON, logs and binaries the hub will not read).
pub fn files_card(wire: &Value) -> Option<FilesCard> {
    let paths: Vec<String> = wire
        .get("files")
        .and_then(Value::as_array)
        .map(|a| a.as_slice())
        .unwrap_or_default()
        .iter()
        .filter(|f| f.get("readable").and_then(Value::as_bool).unwrap_or(false))
        .filter_map(|f| nonempty(f, "path"))
        .collect();
    (!paths.is_empty()).then(|| FilesCard { heading: "Config files".to_string(), paths })
}

/// The maker's firmware card. None when no repository bears on this printer (a Bambu has none).
pub fn vendor_card(wire: &Value) -> Option<VendorCard> {
    let repos: Vec<RepoRow> = wire
        .get("repos")
        .and_then(Value::as_array)
        .map(|a| a.as_slice())
        .unwrap_or_default()
        .iter()
        .filter_map(|r| {
            let id = nonempty(r, "id")?;
            let name = nonempty(r, "name")?;
            let what = str_of(r, "what").unwrap_or_default();
            let lic = str_of(r, "license").unwrap_or_default();
            Some(RepoRow { id, name, line: format!("{what} ({lic})") })
        })
        .collect();
    let first = repos.first()?;
    let downloaded = wire
        .get("downloaded")
        .and_then(Value::as_array)
        .map(|a| a.as_slice())
        .unwrap_or_default()
        .iter()
        .filter_map(|d| {
            let (repo, path) = (nonempty(d, "repo")?, nonempty(d, "path")?);
            let rev = str_of(d, "revision").unwrap_or_default();
            Some(DownloadedRow { line: format!("Downloaded: {path} at {}", short(&rev)), repo, path })
        })
        .collect();
    Some(VendorCard {
        heading: "The maker's firmware".to_string(),
        intro: "This is open source. Nothing is downloaded unless you ask for a file. If an answer needs one, the assistant will say which.".to_string(),
        repo_id: first.id.clone(),
        placeholder: "File to download, e.g. klippy/extras/purifier.py".to_string(),
        button: if repos.len() > 1 { format!("Download this file from {}", first.name) } else { "Download this file".to_string() },
        repos,
        downloaded,
    })
}

/// What the macros read came back with, as a status and a body (`panels::read_answer`'s shapes). 404 is "this printer does not
/// have it"; any other refusal is the hub's own sentence; success carries the card.
pub fn screen(
    printer_name: &str,
    macros: Result<(u16, Value), String>,
    files: Option<(u16, Value)>,
    vendor: Option<(u16, Value)>,
    show_secrets: bool,
    share_with_assistant: bool,
) -> SourceScreen {
    let none = |message: String| SourceScreen {
        title: "Macros and settings".to_string(),
        none: Some(NoneCard { title: "This printer can't show that".to_string(), message }),
        macros: None,
        files: None,
        vendor: None,
        secrets: secrets(show_secrets, share_with_assistant),
        ask: None,
    };
    let (status, body) = match macros {
        Ok(x) => x,
        Err(e) => return none(e),
    };
    let r = panels::read_answer(status, &body);
    if !r.found {
        return none(format!("{printer_name} has no macros the hub can read."));
    }
    if !r.ok {
        return none(r.message.unwrap_or_else(|| format!("The hub answered {status}.")));
    }
    let ok = |x: Option<(u16, Value)>| x.filter(|(s, _)| (200..300).contains(s)).map(|(_, b)| b);
    SourceScreen {
        title: "Macros and settings".to_string(),
        none: None,
        macros: Some(macros_card(printer_name, &r.body)),
        files: ok(files).and_then(|b| files_card(&b)),
        vendor: ok(vendor).and_then(|b| vendor_card(&b)),
        secrets: secrets(show_secrets, share_with_assistant),
        ask: Some(ask_card()),
    }
}

pub fn config_file_view(path: &str, status: u16, body: &Value) -> ConfigFileView {
    let r = panels::read_answer(status, body);
    let problem = if !r.found {
        Some("This printer does not have that file.".to_string())
    } else if !r.ok {
        Some(r.message.unwrap_or_else(|| format!("The hub answered {status}.")))
    } else {
        None
    };
    if problem.is_some() {
        return ConfigFileView { path: path.to_string(), note: None, text: None, problem };
    }
    ConfigFileView { path: path.to_string(), note: nonempty(&r.body, "note"), text: Some(str_of(&r.body, "text").unwrap_or_default()), problem: None }
}

/// A downloaded file from the fetch or the cached read. Err is the sentence to show.
pub fn source_file_view(status: u16, body: &Value) -> Result<SourceFileView, String> {
    let r = panels::read_answer(status, body);
    if !r.found {
        return Err("That file has not been downloaded.".to_string());
    }
    if !r.ok {
        return Err(r.message.unwrap_or_else(|| format!("The hub answered {status}.")));
    }
    let b = &r.body;
    let rev = str_of(b, "revision").unwrap_or_default();
    Ok(SourceFileView {
        path: str_of(b, "path").unwrap_or_default(),
        cite: format!("{} at {}", str_of(b, "repository").or_else(|| str_of(b, "repo")).unwrap_or_default(), short(&rev)),
        licence: str_of(b, "license").unwrap_or_default(),
        url: str_of(b, "url").unwrap_or_default(),
        text: str_of(b, "text").unwrap_or_default(),
        fetched_line: if b.get("downloaded_now").and_then(Value::as_bool).unwrap_or(false) {
            "Downloaded just now.".to_string()
        } else {
            "Downloaded earlier.".to_string()
        },
    })
}

#[cfg(test)]
mod tests;
