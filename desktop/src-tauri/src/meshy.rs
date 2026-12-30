//! "Use your Meshy account" on the desktop: a port of the phone's `MeshyViews.swift`, `MeshyModel.swift` and
//! `HubModelsMeshy.swift` against the hub's own routes (`hub/printerpilot_hub/meshy.py`, `server.py`).
//!
//! * **Make**: describe it, watch the job (the HUB drives it, so closing the screen does not stop it), see the result.
//!
//! THE DESKTOP NEVER ASKS FOR A KEY. There is no key box, no save and no disconnect here, and nothing in this app calls the key
//! route. The Meshy door is offered only when the hub says it already holds a key (`available` on the jobs list); otherwise the door
//! is absent: no card, no prompt, no "add a key".
//!
//! EVERY SENTENCE ABOUT MESHY IS EITHER THE HUB'S OR MESHY'S OWN, in quotes, unchanged (`meshy_said`). Nothing here
//! paraphrases a refusal into something confident.
//!
//! WHAT RUST DECIDES: whether the door exists, the words, the request bodies, which view a job is in, how long to keep asking (`PATIENCE`,
//! `MAX_ASKS`), what counts as "lost touch". React draws what it is given and holds the text being typed.
//!
//! THREAT MODEL: accidents (a key pasted wrong, a double tap that pays twice, a screen that lies about a job it can no
//! longer see). It is not evasion-proof and does not try to be.

use serde::Serialize;
use serde_json::{json, Value};

/// Meshy's own limit on a description.
pub const MAX_CHARS: usize = 800;
/// How often the screen asks about a running job (the phone's 3 s).
pub const POLL_MS: u64 = 3000;
/// How many asks in a row may fail before the screen says it has lost touch. The job itself is unaffected.
pub const PATIENCE: u32 = 8;
/// A hard ceiling on asking for ONE job. The hub gives a job up after 30 minutes, so 900 asks at 3 s is 45: anything
/// still "running" past that is a hub that has stopped updating, and asking for ever would hide that.
pub const MAX_ASKS: u32 = 900;

pub const TROUBLE: &str = "Having trouble reaching your Mac. The model is still being made.";

// ------------------------------------------------------------------------------------------------ the hub's answers

/// A refusal from a Meshy route. `reason` and `fix` are the hub's words and `meshy_said` is Meshy's, each shown as it is.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Failure {
    pub status: u16,
    pub reason: String,
    pub fix: String,
    pub meshy_said: String,
}

impl Failure {
    /// The hub's sentence and what to do, one line.
    pub fn message(&self) -> String {
        [self.reason.as_str(), self.fix.as_str()].iter().filter(|s| !s.is_empty()).cloned().collect::<Vec<_>>().join(" ")
    }
}

/// What a Meshy route's status means.
#[derive(Debug, Clone, PartialEq)]
pub enum Reply {
    Ok(Value),
    /// A 404 with no words of the hub's own, or aiohttp's "404: Not Found": a hub WITHOUT these routes. A 404 with the
    /// hub's reason is a real answer ("No such Meshy job").
    TooOld,
    Refused(Failure),
}

pub fn read_reply(status: u16, body: &Value) -> Reply {
    if (200..300).contains(&status) {
        return Reply::Ok(body.clone());
    }
    let text = |k: &str| body.get(k).and_then(|v| v.as_str()).unwrap_or("").to_string();
    let reason = text("reason");
    if status == 404 && (reason.is_empty() || reason.starts_with("404")) {
        return Reply::TooOld;
    }
    Reply::Refused(Failure {
        status,
        reason: if reason.is_empty() { crate::hub::unsaid(status).to_string() } else { reason },
        fix: text("fix"),
        meshy_said: text("meshy_said"),
    })
}

/// The hub's sentence, and Meshy's own words after it when Meshy said any, quoted and unchanged.
pub fn problem_words(f: &Failure) -> String {
    if f.meshy_said.is_empty() {
        f.message()
    } else {
        format!("{} Meshy said: \u{201C}{}\u{201D}", f.message(), f.meshy_said)
    }
}

/// Said when the hub has no Meshy routes at all (it is older than this app).
pub const TOO_OLD: &str = "The hub on your Mac is an older version without Meshy. Update the hub, then try again.";

/// Whether the hub can make a model now: `GET /v1/meshy/jobs` -> `{jobs, available}`. Anything but a clear `true` (no field,
/// an older hub, a wrong type) is NOT available.
pub fn is_available(jobs: &Value) -> bool {
    jobs.get("available").and_then(|a| a.as_bool()) == Some(true)
}

/// The hub's `fix` for a missing key tells the customer to add one. This app never asks for a key, so such a sentence is
/// dropped (the reason stays, in the hub's words).
fn without_key_prompt(fix: &str) -> String {
    if fix.to_lowercase().contains("api key") {
        String::new()
    } else {
        fix.to_string()
    }
}

// ------------------------------------------------------------------------------------------------ the make form

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PrinterChoice {
    pub id: String,
    pub name: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FormView {
    pub title: &'static str,
    pub intro: &'static str,
    pub placeholder: &'static str,
    pub examples: [&'static str; 2],
    pub max_chars: usize,
    pub submit_label: &'static str,
    pub starting_text: &'static str,
    pub check_against_label: &'static str,
    /// Only when there is more than one printer to choose between.
    pub show_printer_picker: bool,
    pub printers: Vec<PrinterChoice>,
    pub default_printer: Option<String>,
}

pub fn form_view(printers: &[(String, String)]) -> FormView {
    FormView {
        title: "Describe what you want to make.",
        intro: "Meshy builds the 3D shape on your own Meshy account, which uses some of your Meshy credits. Your Mac then checks whether it will print and tells you what it found.",
        placeholder: "A small dragon sitting on a stack of coins",
        examples: ["A chunky robot toy", "A garden gnome with a lantern"],
        max_chars: MAX_CHARS,
        submit_label: "Make it",
        starting_text: "Sending your description to Meshy.",
        check_against_label: "Check it against",
        show_printer_picker: printers.len() > 1,
        printers: printers.iter().map(|(id, name)| PrinterChoice { id: id.clone(), name: name.clone() }).collect(),
        default_printer: printers.first().map(|(id, _)| id.clone()),
    }
}

/// `POST /v1/meshy/generate`'s body. `Err` is a sentence and nothing is sent. Length is counted in characters, as the
/// phone counts them.
pub fn start_body(prompt: &str, printer_id: Option<&str>) -> Result<Value, String> {
    let p = prompt.trim();
    if p.is_empty() {
        return Err("Describe what you want to make.".into());
    }
    let n = p.chars().count();
    if n > MAX_CHARS {
        return Err(format!("That description is too long ({n} characters; Meshy's limit is {MAX_CHARS}). Shorten it."));
    }
    let mut body = json!({ "prompt": p });
    if let Some(id) = printer_id.filter(|s| !s.is_empty()) {
        body["printer"] = json!(id);
    }
    Ok(body)
}

// ------------------------------------------------------------------------------------------------ a job

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Line {
    pub check: String,
    pub label: &'static str,
    /// `good` | `warning` | `bad` | `neutral` (the screen's `tone-*` classes).
    pub tone: &'static str,
    pub sentence: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Verdict {
    pub headline: &'static str,
    pub tone: &'static str,
    pub summary: String,
    pub measured: Option<String>,
    pub bed_note: Option<String>,
    pub checks: Vec<Line>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DoneView {
    pub title: &'static str,
    pub body: String,
    pub library_id: Option<String>,
    /// The Library file, so the screen can draw its picture and open it in the 3D viewer.
    pub picture_path: Option<String>,
    pub model_name: String,
    pub open_label: &'static str,
    pub verdict: Option<Verdict>,
    pub credits: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FailedView {
    pub title: &'static str,
    pub reason: String,
    pub fix: String,
    /// Meshy's own words, already wrapped in quotes with its label; empty when Meshy said nothing.
    pub meshy_said: String,
    pub again_label: &'static str,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct JobView {
    pub id: String,
    /// `running` | `done` | `failed`.
    pub phase: &'static str,
    pub prompt: String,
    pub title: String,
    pub message: String,
    /// Meshy's own percentage, only while it is building the shape.
    pub progress: Option<u8>,
    pub elapsed_s: u64,
    pub keep_going_note: &'static str,
    pub done: Option<DoneView>,
    pub failed: Option<FailedView>,
}

const KEEP_GOING: &str = "You can close this. It keeps going on your Mac and the model will be in your Library when it is done. Open Use your Meshy account again to see how it is getting on.";

pub fn tone_of(status: &str) -> &'static str {
    match status {
        "pass" => "good",
        "warn" => "warning",
        "fail" => "bad",
        _ => "neutral",
    }
}

/// How one check line is said. The four answers are the CAD engine's; `unknown` must never read as a pass.
pub fn check_label(status: &str) -> &'static str {
    match status {
        "pass" => "Fine",
        "warn" => "Look at this",
        "fail" => "Will not print",
        _ => "Not measured",
    }
}

fn mm(v: f64) -> String {
    if v == v.round() {
        format!("{}", v as i64)
    } else {
        format!("{v:.1}")
    }
}

/// NEVER "READY TO PRINT". The hub cannot measure wall thickness on a downloaded model, so even a clean result is "nothing
/// found that would stop it", and the summary underneath says what was not measured. No checks at all means the file could
/// not be read; a failed check blocks. (The phone's `MeshyPrintability.verdict`.)
pub fn verdict(p: &Value) -> Verdict {
    let checks: Vec<&Value> = p.get("checks").and_then(|c| c.as_array()).map(|a| a.iter().collect()).unwrap_or_default();
    let status = |c: &Value| c.get("status").and_then(|s| s.as_str()).unwrap_or("unknown").to_string();
    let (headline, tone) = if checks.is_empty() {
        ("I could not check this one", "neutral")
    } else if checks.iter().any(|c| status(c) == "fail") {
        ("Needs work before it will print", "bad")
    } else {
        ("Nothing found that would stop it printing", "good")
    };
    let measured = p.get("measured").filter(|m| m.is_object()).and_then(|m| {
        let size: Vec<String> = m.get("size_mm")?.as_array()?.iter().filter_map(|v| v.as_f64()).map(mm).collect();
        let tri = m.get("triangles")?.as_i64()?;
        Some(format!("{} mm, {tri} triangles", size.join(" x ")))
    });
    Verdict {
        headline,
        tone,
        summary: p.get("summary").and_then(|s| s.as_str()).unwrap_or("").to_string(),
        measured,
        bed_note: p.get("bed_note").and_then(|s| s.as_str()).filter(|s| !s.is_empty()).map(str::to_string),
        checks: checks
            .iter()
            .map(|c| {
                let st = status(c);
                Line {
                    check: c.get("check").and_then(|s| s.as_str()).unwrap_or("").to_string(),
                    label: check_label(&st),
                    tone: tone_of(&st),
                    sentence: c.get("sentence").and_then(|s| s.as_str()).unwrap_or("").to_string(),
                }
            })
            .collect(),
    }
}

fn str_of(j: &Value, k: &str) -> String {
    j.get(k).and_then(|v| v.as_str()).unwrap_or("").to_string()
}

fn failed_view(f: &Failure) -> FailedView {
    FailedView {
        title: "It was not made",
        reason: f.reason.clone(),
        fix: without_key_prompt(&f.fix),
        meshy_said: if f.meshy_said.is_empty() { String::new() } else { format!("Meshy said: \u{201C}{}\u{201D}", f.meshy_said) },
        again_label: "Change the description",
    }
}

/// A job that could not be started (or was refused), as the failed view, keeping what was typed.
pub fn refused_job(prompt: &str, f: &Failure) -> JobView {
    JobView {
        id: String::new(),
        phase: "failed",
        prompt: prompt.to_string(),
        title: "It was not made".into(),
        message: f.reason.clone(),
        progress: None,
        elapsed_s: 0,
        keep_going_note: "",
        done: None,
        failed: Some(failed_view(f)),
    }
}

/// `library` is the Library items the hub listed (`id`, `name`, `path`), used only to find the finished model's file.
pub fn job_view(job: &Value, library: &[(String, String, Option<String>)]) -> JobView {
    let id = str_of(job, "id");
    let prompt = str_of(job, "prompt");
    let state = str_of(job, "state");
    let stage = str_of(job, "stage");
    let message = str_of(job, "message");
    let elapsed_s = job.get("elapsed_s").and_then(|v| v.as_u64()).unwrap_or(0);
    let quoted = format!("\u{201C}{prompt}\u{201D}");
    match state.as_str() {
        "done" => {
            let lib_id = job.get("library_id").and_then(|v| v.as_str()).filter(|s| !s.is_empty()).map(str::to_string);
            let found = lib_id.as_ref().and_then(|i| library.iter().find(|(lid, _, _)| lid == i));
            let credits = job.get("credits").and_then(|v| v.as_i64()).map(|c| format!("Meshy used {c} credits from your own account."));
            JobView {
                id,
                phase: "done",
                prompt: prompt.clone(),
                title: "It is in your Library".into(),
                message,
                progress: None,
                elapsed_s,
                keep_going_note: "",
                done: Some(DoneView {
                    title: "It is in your Library",
                    body: format!("{quoted} is saved with your other models. Open it there to adapt it for one of your printers."),
                    library_id: lib_id,
                    picture_path: found.and_then(|(_, _, p)| p.clone()),
                    model_name: found.map(|(_, n, _)| n.clone()).filter(|n| !n.is_empty()).unwrap_or_else(|| prompt.clone()),
                    open_label: "Show it in your Library",
                    verdict: job.get("printability").filter(|p| p.is_object()).map(verdict),
                    credits,
                }),
                failed: None,
            }
        }
        "failed" => {
            let e = job.get("error").filter(|e| e.is_object());
            let f = Failure {
                status: 0,
                reason: e.map(|e| str_of(e, "reason")).filter(|s| !s.is_empty()).unwrap_or_else(|| message.clone()),
                fix: e.map(|e| str_of(e, "fix")).unwrap_or_default(),
                meshy_said: e.map(|e| str_of(e, "meshy_said")).unwrap_or_default(),
            };
            let mut v = refused_job(&prompt, &f);
            v.id = id;
            v.elapsed_s = elapsed_s;
            v
        }
        _ => JobView {
            id,
            phase: "running",
            prompt,
            title: format!("Making {quoted}"),
            message,
            progress: if stage == "generating" {
                job.get("progress").and_then(|p| p.as_i64()).map(|p| p.clamp(0, 100) as u8)
            } else {
                None
            },
            elapsed_s,
            keep_going_note: KEEP_GOING,
            done: None,
            failed: None,
        },
    }
}

/// `GET /v1/meshy/jobs`: the one still running, newest first, if any. What a customer who left and came back finds.
pub fn running_job(jobs: &Value) -> Option<&Value> {
    jobs.get("jobs")?.as_array()?.iter().find(|j| j.get("state").and_then(|s| s.as_str()) == Some("running"))
}

// ------------------------------------------------------------------------------------------------ asking again

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Lost {
    pub title: &'static str,
    pub message: String,
}

/// One ask about a running job. The screen sends back `misses` and `asks` unchanged, so every decision about how long to
/// keep asking is made here.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PollView {
    /// The job as the hub just described it; `None` when this ask got no answer (the screen keeps what it has).
    pub job: Option<JobView>,
    pub trouble: Option<&'static str>,
    pub misses: u32,
    pub asks: u32,
    /// Set when the screen should stop asking and say so. The job is fine.
    pub lost: Option<Lost>,
    /// Whether to ask again, and after how long.
    pub again_in_ms: Option<u64>,
}

/// What one ask came to. `Hub` is the hub's answer as a job; `Missing` is a real "no such job"; `NoAnswer` is anything
/// that stopped the ask (unreachable, an older hub, a refusal that is not about this job).
pub enum Asked {
    Hub(Value),
    Missing(Failure),
    NoAnswer,
}

pub fn after_ask(prompt: &str, misses: u32, asks: u32, asked: Asked, library: &[(String, String, Option<String>)]) -> PollView {
    let asks = asks + 1;
    match asked {
        Asked::Hub(job) => {
            let v = job_view(&job, library);
            let again = v.phase == "running";
            if again && asks >= MAX_ASKS {
                return PollView {
                    job: Some(v),
                    trouble: None,
                    misses: 0,
                    asks,
                    lost: Some(Lost {
                        title: "Still being made",
                        message: format!("\u{201C}{prompt}\u{201D} has been going for a long while. Open Use your Meshy account again to see how it got on."),
                    }),
                    again_in_ms: None,
                };
            }
            PollView { job: Some(v), trouble: None, misses: 0, asks, lost: None, again_in_ms: again.then_some(POLL_MS) }
        }
        Asked::Missing(f) => {
            let mut v = refused_job(prompt, &f);
            v.title = "It was not made".into();
            PollView { job: Some(v), trouble: None, misses: 0, asks, lost: None, again_in_ms: None }
        }
        Asked::NoAnswer => {
            let misses = misses + 1;
            if misses >= PATIENCE {
                PollView {
                    job: None,
                    trouble: None,
                    misses,
                    asks,
                    lost: Some(Lost {
                        title: "Lost touch with your Mac",
                        message: format!("\u{201C}{prompt}\u{201D} is still being made on your Mac, as far as this computer knows. Open Use your Meshy account again when you are back in range, and it will show how it got on."),
                    }),
                    again_in_ms: None,
                }
            } else {
                PollView { job: None, trouble: Some(TROUBLE), misses, asks, lost: None, again_in_ms: Some(POLL_MS) }
            }
        }
    }
}

#[cfg(test)]
mod tests;
