//! THE QUEUE'S "ADD A FILE", in words: the phone's `QueueAddSheet`, `AddToQueueSheet` and G-code "Which printer?" flow
//! (`Features/Queue/AddToQueueSheet.swift`). The file BROWSER is `mac_browser.rs`; this is what the queue does with what the
//! customer chose and with the "Ready to print" list.
//!
//! THREE WAYS IN, as on the phone
//!
//! 1. **Ready to print** (`GET /v1/queue/candidates`): prepared files the hub still holds. Pick one, say which queue (or, on a
//!    hub with no named queues, which printer), and it is added.
//! 2. **A G-code file** from the hub's Mac: already sliced, so the question is which printer it was made for. The file says so
//!    in its own header, and when it names exactly one of the customer's printers nobody is asked. Otherwise they pick one, and
//!    the hub's whole pre-flight (`GET /v1/files/gcode/check`) runs against it BEFORE anything is queued.
//! 3. **A 3MF or STL** is prepared first. That is the Make tab's Prepare flow, which the screen hands the file to.
//!
//! NOTHING HERE STARTS A PRINT AND NOTHING SENDS A FILE TO A PRINTER. The writes are `POST /v1/queue` (a job in the hub's own
//! list). The check is read-only: it asks the printer about itself and sends it nothing. "Add it anyway" puts a job in the
//! queue after the customer has READ the hub's findings; the hub checks again at Start.
//!
//! THE ADD IS NEVER INSIDE THE CHECK. `check` only reports; adding is its own call, made on the customer's press (or straight
//! after a clean check). So "Add without checking" pressed while a check is still running cannot be followed by a second add.

use serde::Serialize;
use serde_json::{json, Value};

use crate::hub::{self, Hub, HubError};
use crate::model::Printer;
use crate::named_cmds::Added;
use crate::{with_hub, AppState};

pub const READY_HEADING: &str = "Ready to print";
pub const READY_EMPTY: &str = "Files you have already prepared for a printer will be listed here, ready to add.";
pub const CHOOSE_TITLE: &str = "Choose a file";
pub const CHOOSE_DETAIL: &str = "From your Mac, or its Google Drive, Dropbox, OneDrive or iCloud Drive.";
pub const ADD_TO_QUEUE: &str = "Add to the queue";
pub const ADDING: &str = "Adding...";
pub const ADD_FOOTER: &str = "Adding it does not start anything. When a printer is free, the app asks first.";
pub const WHICH_QUEUE: &str = "Which queue?";
pub const WHERE_CAN_IT_PRINT: &str = "Where can it print?";
pub const ANY_PRINTER_LABEL: &str = "Any printer that can print it";
pub const ANY_DETAIL: &str = "Whichever one is free first.";
pub const ONLY_THIS_DETAIL: &str = "Only this printer.";
pub const GCODE_TITLE: &str = "Which printer?";
pub const GCODE_FALLBACK: &str = "This file is already sliced. Which printer was it made for?";
pub const GCODE_ASK: &str = "Which printer was this made for?";
pub const NO_PRINTERS: &str = "Add a printer first.";
pub const MADE_FOR_THIS: &str = "The file was made for this printer.";
pub const SKIP_LABEL: &str = "Add without checking";
pub const ADD_ANYWAY: &str = "Add it anyway";
pub const CHOOSE_ANOTHER: &str = "Choose another printer";
pub const CHOOSE_A_PRINTER: &str = "Choose a printer";
pub const COULD_NOT_ADD: &str = "The hub could not add that file.";
/// How long the hub may spend checking one file. A 400 MB file takes a while; "Add without checking" is on screen meanwhile.
pub const CHECK_WAIT_SECS: u64 = 120;
/// The mode names the screen sends back with its choice.
pub const MODE_QUEUE: &str = "queue";
pub const MODE_PRINTER: &str = "printer";
pub const ANY_ID: &str = "any";

// ------------------------------------------------------------------------------------- Ready to print

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CandidateRow {
    pub adapt_job: String,
    pub name: String,
    pub printer_id: String,
    pub printer_name: String,
    pub size_bytes: u64,
    /// "Prepared for SV08 Max, 2.7 MB".
    pub detail: String,
    /// The hub's picture route for this file (`Picture` asks for it).
    pub picture: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CandidatesView {
    pub heading: String,
    pub rows: Vec<CandidateRow>,
    /// Said when there are none, never an empty gap.
    pub empty: Option<String>,
    pub choose_title: String,
    pub choose_detail: String,
}

/// The ready list. A row the hub sent without an id is skipped (nothing could be added from it); the rest are kept.
pub fn candidates_view(wire: &Value) -> Result<CandidatesView, String> {
    let list = wire.as_array().ok_or_else(|| "The hub's list of prepared files could not be read.".to_string())?;
    let rows: Vec<CandidateRow> = list
        .iter()
        .filter_map(|c| {
            let text = |k: &str| c.get(k).and_then(Value::as_str).unwrap_or("");
            let job = text("adapt_job");
            if job.is_empty() {
                return None;
            }
            let bytes = c.get("size_bytes").and_then(Value::as_u64).unwrap_or(0);
            let printer_name = if text("printer_name").is_empty() { text("printer_id") } else { text("printer_name") };
            Some(CandidateRow {
                adapt_job: job.to_string(),
                name: if text("name").is_empty() { job.to_string() } else { text("name").to_string() },
                printer_id: text("printer_id").to_string(),
                printer_name: printer_name.to_string(),
                size_bytes: bytes,
                detail: format!("Prepared for {printer_name}, {}", crate::queue::size_text(bytes)),
                picture: hub::browse::candidate_picture_address(job),
            })
        })
        .collect();
    let empty = rows.is_empty().then(|| READY_EMPTY.to_string());
    Ok(CandidatesView { heading: READY_HEADING.into(), rows, empty, choose_title: CHOOSE_TITLE.into(), choose_detail: CHOOSE_DETAIL.into() })
}

// ------------------------------------------------------------------------------------- adding a prepared file

/// What the add sheet needs to know about a printer.
#[derive(Debug, Clone, PartialEq)]
pub struct Fleet {
    pub id: String,
    pub name: String,
    pub brand: String,
    pub model: String,
}

pub fn fleet_of(printers: &[Printer]) -> Vec<Fleet> {
    printers
        .iter()
        .map(|p| Fleet { id: p.id.clone(), name: p.name.clone(), brand: p.brand.clone().unwrap_or_default(), model: p.model.clone().unwrap_or_default() })
        .collect()
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AddOption {
    pub id: String,
    pub label: String,
    pub detail: Option<String>,
}

/// "Which queue?" (a hub with named queues) or "Where can it print?" (an older one), with the choices and the default.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AddOptions {
    /// `queue` or `printer`: sent back with the choice.
    pub mode: String,
    pub heading: String,
    pub options: Vec<AddOption>,
    /// The option chosen until the customer picks another.
    pub selected: Option<String>,
    /// Said instead of an empty list.
    pub none: Option<String>,
    pub confirm: String,
    pub working: String,
    pub footer: String,
}

struct SnapQueue {
    id: String,
    name: String,
    feeds_all: bool,
    printers: Vec<String>,
}

fn snapshot_queues(snapshot: &Value) -> Vec<SnapQueue> {
    snapshot
        .get("queues")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(|q| {
                    let id = q.get("id")?.as_str()?.to_string();
                    let printers = q.get("printers");
                    let feeds_all = q.get("all_printers").and_then(Value::as_bool).unwrap_or(false) || printers.and_then(Value::as_str) == Some("all");
                    Some(SnapQueue {
                        name: q.get("name").and_then(Value::as_str).unwrap_or("").to_string(),
                        printers: printers.and_then(Value::as_array).map(|p| p.iter().filter_map(|x| x.as_str().map(str::to_string)).collect()).unwrap_or_default(),
                        feeds_all,
                        id,
                    })
                })
                .collect()
        })
        .unwrap_or_default()
}

/// The phone's `AddToQueueSheet` choices for one prepared file. A queue none of whose printers could print it is not offered,
/// because the hub would refuse it. `snapshot` is `GET /v1/queue`.
pub fn add_options(made_for_id: &str, made_for_name: &str, snapshot: &Value, fleet: &[Fleet]) -> AddOptions {
    let made = fleet.iter().find(|p| p.id == made_for_id);
    // The paired printers of the same make and model as the one the file was prepared for.
    let same_model: Vec<&Fleet> = made.map(|m| fleet.iter().filter(|p| p.brand == m.brand && p.model == m.model).collect()).unwrap_or_default();
    let queues = snapshot_queues(snapshot);
    let confirm = ADD_TO_QUEUE.to_string();
    let (working, footer) = (ADDING.to_string(), ADD_FOOTER.to_string());
    if queues.is_empty() {
        let kind = made.map(|m| [m.brand.as_str(), m.model.as_str()].iter().filter(|s| !s.is_empty()).copied().collect::<Vec<_>>().join(" ")).unwrap_or_default();
        let any = if kind.is_empty() { ANY_PRINTER_LABEL.to_string() } else { format!("Any {kind}") };
        let mut options = vec![AddOption { id: ANY_ID.into(), label: any, detail: Some(ANY_DETAIL.into()) }];
        options.extend(same_model.iter().map(|p| AddOption { id: p.id.clone(), label: p.name.clone(), detail: Some(ONLY_THIS_DETAIL.into()) }));
        return AddOptions { mode: MODE_PRINTER.into(), heading: WHERE_CAN_IT_PRINT.into(), options, selected: Some(ANY_ID.into()), none: None, confirm, working, footer };
    }
    let mut ids: Vec<&str> = same_model.iter().map(|p| p.id.as_str()).collect();
    ids.push(made_for_id);
    let names: Vec<(String, String)> = fleet.iter().map(|p| (p.id.clone(), p.name.clone())).collect();
    let feeds = crate::queue::choices(snapshot, &names).unwrap_or_default();
    let options: Vec<AddOption> = queues
        .iter()
        .filter(|q| q.feeds_all || q.printers.iter().any(|p| ids.contains(&p.as_str())))
        .map(|q| AddOption {
            id: q.id.clone(),
            label: q.name.clone(),
            detail: feeds.iter().find(|c| c.id == q.id).map(|c| c.feeds_text.clone()).filter(|t| !t.is_empty()),
        })
        .collect();
    let none = options.is_empty().then(|| format!("None of your queues feeds a printer this file was prepared for. Add a queue for {made_for_name} in Manage queues."));
    let selected = options.first().map(|o| o.id.clone());
    AddOptions { mode: MODE_QUEUE.into(), heading: WHICH_QUEUE.into(), options, selected, none, confirm, working, footer }
}

/// The body of `POST /v1/queue` for a prepared file. On a hub with named queues the queue is named; otherwise `printer`
/// names the only printer it may use, and `any` leaves the key out so the hub picks whichever of that make and model is free.
/// MUTANT: send `printer` for `any`, or drop `queue`: the file lands where the customer did not choose.
pub fn candidate_body(adapt_job: &str, mode: &str, choice: &str) -> Result<Value, String> {
    if adapt_job.trim().is_empty() {
        return Err("Pick a prepared file first.".to_string());
    }
    match mode {
        MODE_QUEUE if !choice.trim().is_empty() => Ok(json!({ "adapt_job": adapt_job, "queue": choice })),
        MODE_QUEUE => Err("Pick a queue first.".to_string()),
        MODE_PRINTER if choice == ANY_ID || choice.is_empty() => Ok(json!({ "adapt_job": adapt_job })),
        MODE_PRINTER => Ok(json!({ "adapt_job": adapt_job, "printer": choice })),
        _ => Err("Pick where it can print first.".to_string()),
    }
}

// ------------------------------------------------------------------------------------- a G-code file

/// One printer's line on the "Which printer?" screen.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct GcodeRow {
    pub printer_id: String,
    pub printer_name: String,
    /// "The file was made for this printer." on the one it names.
    pub made_for_this: Option<String>,
    /// What is wrong with this printer for this file, when the file names a different one.
    pub warning: Option<String>,
    pub checking: Checking,
}

/// What the screen says while the hub checks the file against this printer.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Checking {
    pub text: String,
    pub hint: String,
    pub skip: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct GcodeChoose {
    pub path: String,
    pub name: String,
    pub title: String,
    pub headline: String,
    pub rows: Vec<GcodeRow>,
    pub empty: Option<String>,
    pub failed_action: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum GcodeStep {
    #[serde(rename = "choose")]
    Choose { choose: GcodeChoose },
    #[serde(rename = "added")]
    Added { text: String },
}

/// One printer as the hub's `GET /v1/files/gcode` rated it.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Fit {
    pub printer_id: String,
    pub printer_name: String,
    /// `match`, `mismatch` or `unknown`. UNKNOWN IS NOT A PROBLEM: the file does not say.
    pub fit: String,
    pub sentence: String,
    pub consequence: String,
    pub fix: String,
}

impl Fit {
    pub fn is_match(&self) -> bool {
        self.fit == "match"
    }
    pub fn is_mismatch(&self) -> bool {
        self.fit == "mismatch"
    }
}

pub fn fits_of(info: &Value) -> Vec<Fit> {
    info.get("printers")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(|p| {
                    let text = |k: &str| p.get(k).and_then(Value::as_str).unwrap_or("").to_string();
                    let id = text("printer_id");
                    (!id.is_empty()).then(|| Fit {
                        printer_name: if text("printer_name").is_empty() { id.clone() } else { text("printer_name") },
                        printer_id: id,
                        fit: if text("fit").is_empty() { "unknown".into() } else { text("fit") },
                        sentence: text("sentence"),
                        consequence: text("consequence"),
                        fix: text("fix"),
                    })
                })
                .collect()
        })
        .unwrap_or_default()
}

fn unknown(id: &str, name: &str) -> Fit {
    Fit { printer_id: id.into(), printer_name: name.into(), fit: "unknown".into(), ..Fit::default() }
}

/// Every one of the customer's printers, in the hub's order (best fit first); printers the hub did not mention are added as
/// unknown so the list is never shorter than their fleet.
fn rows_for(info: Option<&Value>, fleet: &[(String, String)]) -> Vec<Fit> {
    let Some(info) = info else { return fleet.iter().map(|(i, n)| unknown(i, n)).collect() };
    let fits = fits_of(info);
    let mut out: Vec<Fit> = fits.iter().filter(|f| fleet.iter().any(|(i, _)| *i == f.printer_id)).cloned().collect();
    out.extend(fleet.iter().filter(|(i, _)| !fits.iter().any(|f| f.printer_id == *i)).map(|(i, n)| unknown(i, n)));
    out
}

pub fn checking_words(printer_name: &str) -> Checking {
    Checking {
        text: format!("Checking this file against {printer_name}."),
        hint: "A big file can take a minute. You can add it now and the hub checks again when you press Start.".into(),
        skip: SKIP_LABEL.into(),
    }
}

/// What opening a G-code file comes to: add it straight away (the file names exactly one of the customer's printers), or ask.
#[derive(Debug, Clone, PartialEq)]
pub enum Opened {
    Auto { printer_id: String, printer_name: String },
    Choose(GcodeChoose),
}

/// `info` is `None` when the hub could not say (a hub too old for the route, or one that could not read the file): the old
/// question, asked of every printer with no flag.
pub fn opened(path: &str, name: &str, info: Option<&Value>, fleet: &[(String, String)]) -> Opened {
    if let Some(info) = info {
        let matches: Vec<Fit> = fits_of(info).into_iter().filter(Fit::is_match).collect();
        if let [only] = matches.as_slice() {
            if fleet.iter().any(|(i, _)| *i == only.printer_id) {
                return Opened::Auto { printer_id: only.printer_id.clone(), printer_name: only.printer_name.clone() };
            }
        }
    }
    let headline = match info {
        Some(i) => i.get("sliced_for_sentence").and_then(Value::as_str).filter(|s| !s.is_empty()).unwrap_or(GCODE_ASK).to_string(),
        None => GCODE_FALLBACK.to_string(),
    };
    let rows: Vec<GcodeRow> = rows_for(info, fleet)
        .into_iter()
        .map(|f| GcodeRow {
            made_for_this: f.is_match().then(|| MADE_FOR_THIS.to_string()),
            warning: (f.is_mismatch() && !f.sentence.is_empty()).then(|| f.sentence.clone()),
            checking: checking_words(&f.printer_name),
            printer_id: f.printer_id,
            printer_name: f.printer_name,
        })
        .collect();
    let empty = rows.is_empty().then(|| NO_PRINTERS.to_string());
    Opened::Choose(GcodeChoose { path: path.into(), name: name.into(), title: GCODE_TITLE.into(), headline, rows, empty, failed_action: CHOOSE_A_PRINTER.into() })
}

/// The hub says it would refuse this file on this printer, or there is something worth a look. Each finding is the hub's own
/// sentence and its fix.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Finding {
    pub sentence: String,
    pub fix: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Review {
    pub printer_id: String,
    pub printer_name: String,
    pub headline: String,
    pub findings: Vec<Finding>,
    /// True when the hub says it will refuse this file on this printer at Start unless overruled.
    pub would_be_stopped: bool,
    pub note: String,
    pub add_anyway: String,
    pub choose_another: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum CheckOutcome {
    /// Nothing to show: the customer goes straight on to adding it.
    #[serde(rename = "clean")]
    Clean,
    #[serde(rename = "review")]
    Review { review: Review },
}

fn findings_of(report: &Value, key: &str) -> Vec<Finding> {
    report
        .get(key)
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(|f| {
                    let sentence = f.get("sentence")?.as_str()?.to_string();
                    let fix = f.get("fix").and_then(Value::as_str).filter(|s| !s.is_empty()).map(str::to_string);
                    Some(Finding { sentence, fix })
                })
                .collect()
        })
        .unwrap_or_default()
}

fn review(printer_id: &str, printer_name: &str, headline: String, findings: Vec<Finding>, would_be_stopped: bool) -> CheckOutcome {
    CheckOutcome::Review {
        review: Review {
            printer_id: printer_id.into(),
            printer_name: printer_name.into(),
            headline,
            findings,
            would_be_stopped,
            note: format!("Adding it only puts it in your queue. Nothing is sent to {printer_name} until you press Start."),
            add_anyway: ADD_ANYWAY.into(),
            choose_another: CHOOSE_ANOTHER.into(),
        },
    }
}

/// What the check came to. A report with a stop or a warning is shown; a clean one is not. When the full check could not run (an
/// older hub, a printer that would not answer) the instant answer from opening the file is still true, and a wrong printer is
/// the thing worth saying: `fit` is that answer for this printer.
pub fn check_outcome(report: Option<&Value>, fit: Option<&Fit>, printer_id: &str, printer_name: &str) -> CheckOutcome {
    match report {
        Some(r) => {
            let blocked = r.get("blocked").and_then(Value::as_bool).unwrap_or(false);
            let mut findings = findings_of(r, "stop");
            findings.extend(findings_of(r, "look"));
            if blocked || !findings.is_empty() {
                let headline = r.get("headline").and_then(Value::as_str).unwrap_or("").to_string();
                return review(printer_id, printer_name, headline, findings, blocked);
            }
            CheckOutcome::Clean
        }
        None => match fit {
            Some(f) if f.is_mismatch() => {
                review(printer_id, printer_name, f.sentence.clone(), vec![Finding { sentence: f.consequence.clone(), fix: (!f.fix.is_empty()).then(|| f.fix.clone()) }], false)
            }
            _ => CheckOutcome::Clean,
        },
    }
}

pub fn added_gcode_text(name: &str, printer_name: &str) -> String {
    format!("Added {name} to the queue for {printer_name}.")
}

pub fn added_by_the_file_text(printer_name: &str) -> String {
    format!("This file says it was made for {printer_name}, so it went into the queue for {printer_name}.")
}

// ------------------------------------------------------------------------------------- the commands' bodies

async fn fleet_pairs(h: &Hub) -> Result<Vec<(String, String)>, HubError> {
    Ok(h.printers().await?.into_iter().map(|p| (p.id, p.name)).collect())
}

pub async fn candidates_in(state: &AppState) -> Result<CandidatesView, String> {
    with_hub(state, |h: Hub| async move {
        let v = h.queue_candidates().await?;
        candidates_view(&v).map_err(HubError::Other)
    })
    .await
}

pub async fn options_in(state: &AppState, printer_id: &str, printer_name: &str) -> Result<AddOptions, String> {
    let (id, name) = (printer_id.to_string(), printer_name.to_string());
    with_hub(state, move |h: Hub| {
        let (id, name) = (id.clone(), name.clone());
        async move {
            let printers = h.printers().await?;
            // A hub with no named queues answers without a `queues` key; that is the printer question, not an error.
            let snapshot = h.queue().await?;
            let name = printers.iter().find(|p| p.id == id).map(|p| p.name.clone()).unwrap_or(name);
            Ok(add_options(&id, &name, &snapshot, &fleet_of(&printers)))
        }
    })
    .await
}

pub async fn add_candidate_in(state: &AppState, adapt_job: &str, mode: &str, choice: &str) -> Result<Added, String> {
    let body = candidate_body(adapt_job, mode, choice)?;
    with_hub(state, move |h: Hub| {
        let body = body.clone();
        async move {
            let entry = h.queue_post(body).await?;
            let name = entry.get("name").and_then(Value::as_str).filter(|n| !n.is_empty()).unwrap_or("It").to_string();
            let queue_name = match (entry.get("queue_id").and_then(Value::as_str), h.queue().await) {
                (Some(q), Ok(snap)) => snapshot_queues(&snap).into_iter().find(|x| x.id == q).map(|x| x.name),
                _ => None,
            };
            Ok(Added { text: match queue_name { Some(q) => format!("Added {name} to {q}."), None => format!("Added {name} to your queue.") } })
        }
    })
    .await
}

pub async fn gcode_open_in(state: &AppState, path: &str, name: &str) -> Result<GcodeStep, String> {
    let (path, name) = (path.to_string(), name.to_string());
    with_hub(state, move |h: Hub| {
        let (path, name) = (path.clone(), name.clone());
        async move {
            let fleet = fleet_pairs(&h).await?;
            let info = match h.gcode_info(&path).await {
                Ok(v) => Some(v),
                Err(e @ (HubError::NotPaired | HubError::HubSilent(_))) => return Err(e),
                // A hub too old to know this route, or one that could not read the file: the old question, no flag.
                Err(_) => None,
            };
            match opened(&path, &name, info.as_ref(), &fleet) {
                Opened::Choose(choose) => Ok(GcodeStep::Choose { choose }),
                Opened::Auto { printer_id, printer_name } => {
                    h.queue_post(hub::queue_add_named_body(&path, &printer_id, &name)).await?;
                    Ok(GcodeStep::Added { text: added_by_the_file_text(&printer_name) })
                }
            }
        }
    })
    .await
}

/// READ-ONLY. Asks the hub to check the file against this printer; adds nothing.
pub async fn gcode_check_in(state: &AppState, path: &str, printer_id: &str) -> Result<CheckOutcome, String> {
    let (path, id) = (path.to_string(), printer_id.to_string());
    with_hub(state, move |h: Hub| {
        let (path, id) = (path.clone(), id.clone());
        async move {
            // A big file is read whole by the hub, so this call may wait far longer than the ordinary fifteen seconds.
            let h = h.patient(std::time::Duration::from_secs(CHECK_WAIT_SECS));
            let name = fleet_pairs(&h).await?.into_iter().find(|(i, _)| *i == id).map(|(_, n)| n).unwrap_or_else(|| id.clone());
            let report = match h.gcode_check(&path, &id).await {
                Ok(v) => Some(v),
                Err(e @ (HubError::NotPaired | HubError::HubSilent(_))) => return Err(e),
                Err(_) => None,
            };
            if report.is_some() {
                return Ok(check_outcome(report.as_ref(), None, &id, &name));
            }
            // The full check could not run: the instant answer from opening the file is still true.
            let fit = match h.gcode_info(&path).await {
                Ok(v) => fits_of(&v).into_iter().find(|f| f.printer_id == id),
                Err(_) => None,
            };
            Ok(check_outcome(None, fit.as_ref(), &id, &name))
        }
    })
    .await
}

pub async fn gcode_add_in(state: &AppState, path: &str, name: &str, printer_id: &str) -> Result<Added, String> {
    let (path, name, id) = (path.to_string(), name.to_string(), printer_id.to_string());
    with_hub(state, move |h: Hub| {
        let (path, name, id) = (path.clone(), name.clone(), id.clone());
        async move {
            h.queue_post(hub::queue_add_named_body(&path, &id, &name)).await?;
            let printer = fleet_pairs(&h).await.ok().and_then(|f| f.into_iter().find(|(i, _)| *i == id)).map(|(_, n)| n).unwrap_or(id);
            Ok(Added { text: added_gcode_text(&name, &printer) })
        }
    })
    .await
}

#[cfg(test)]
mod tests;
