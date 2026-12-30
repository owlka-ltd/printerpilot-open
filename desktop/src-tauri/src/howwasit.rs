//! "HOW WAS THE PRINT?" on the desktop: the question the hub asks after every print, its answers, and the diagnosis.
//!
//! A port of the phone's `HowWasItModel` / `HowWasItLogic` / `HowWasItWire` / `PrintProblem` and the words of
//! `HowWasItViews.swift`, against the same hub routes:
//!
//! | Route | Used for |
//! | --- | --- |
//! | `GET  /v1/prints/asks?order=newest&limit=200` | the prompt and the backlog |
//! | `POST /v1/prints/{key}/answer` `{rating, note?}` | Good, a problem, or dismissing |
//! | `POST /v1/prints/{key}/photos` (multipart) | an optional photo, AFTER the answer is stored |
//! | `POST /v1/prints/{key}/diagnose` | "Work out what went wrong" |
//!
//! THE RULES, each pinned by a test here or in `lib.rs`:
//!
//! * **A question leaves the list only when the HUB says it took the answer.** A failed send leaves it where it is, with
//!   the reason ("That answer was not saved. ..."), so a tap that did nothing is never mistaken for a stored answer.
//! * **The answer is stored BEFORE any photo is sent.** A photo is optional and cannot go over the relay, so its failure
//!   must never lose the answer.
//! * **Dismissing is an answer to the hub** (`rating: "dismissed"`) and the print's record is never touched.
//! * **A diagnosis is words.** It ends "Nothing has been changed on your printer." and nothing here can change one.
//! * **An old hub (404) says so in words**, not as an empty list.
//! * The webview decides nothing: every sentence, the order, the prompt window and the arithmetic of "N more waiting"
//!   are here, and `HowWasIt.tsx` draws.
//!
//! THREAT MODEL: this guards against ACCIDENTS (an answer that looks stored and was not, a lost photo, a diagnosis read
//! as an instruction). It is not a defence against a hub that lies.
//!
//! READ-ONLY WITH RESPECT TO PRINTERS. No function here, and no command that uses it, sends anything to a printer.

use chrono::{DateTime, Utc};
use serde::Serialize;
use serde_json::{json, Value};

use crate::jobs::{day_time, duration, parse_ts, print_name};

/// The phone asks for 200: enough for a long backlog, capped so the list stays a page.
pub const PAGE_SIZE: u32 = 200;
/// A question is a PROMPT, rather than a backlog item, for two days after the print ended.
pub const PROMPT_WINDOW_SECS: i64 = 48 * 3600;
/// The hub accepts 6 photos a print and 20 MB each; the phone's picker takes 3.
pub const MAX_PHOTOS: usize = 3;
pub const MAX_PHOTO_BYTES: usize = 20 * 1024 * 1024;

// ------------------------------------------------------------------------------------- words (copied from the phone)

/// `HowWasItModel.refresh`, on a 404.
pub const OLD_HUB: &str = "This hub is too old to ask how prints went. Update PrinterPilot on your Mac.";
/// `HowWasItModel.store`, in front of the hub's reason.
pub const NOT_SAVED: &str = "That answer was not saved.";
/// `DiagnosisView`, under every diagnosis.
pub const NOTHING_CHANGED: &str = "This is a suggestion. Nothing has been changed on your printer.";
/// `HowWasItListView`, when every question is answered.
pub const NOTHING_WAITING_TITLE: &str = "Nothing waiting";
pub const NOTHING_WAITING: &str = "Every print has been answered or dismissed.";

/// `HowWasItLogic.waitingText`.
pub fn waiting_text(n: usize) -> String {
    if n == 1 {
        "1 print is waiting to hear how it went".to_string()
    } else {
        format!("{n} prints are waiting to hear how they went")
    }
}

/// The static words of the three screens, so the webview carries no sentence of its own.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Words {
    pub default_title: &'static str,
    pub good: &'static str,
    pub problem: &'static str,
    pub help: &'static str,
    pub no_thanks: &'static str,
    pub dismiss_without_answering: &'static str,
    /// The neutral third button beside Good / Problem: records the hub's `dismissed` answer (neither good nor bad).
    pub skip: &'static str,
    /// The quiet list action that dismisses everything older than a week in one go.
    pub skip_older: &'static str,
    pub help_in_list: &'static str,
    pub problem_title: &'static str,
    pub problem_note_placeholder: &'static str,
    pub add_photo: &'static str,
    pub send: &'static str,
    pub sending: &'static str,
    pub cancel: &'static str,
    pub done: &'static str,
    pub saved: &'static str,
    pub diagnose_intro: &'static str,
    pub diagnose_button: &'static str,
    pub diagnose_running: &'static str,
    pub try_again: &'static str,
    pub list_title: &'static str,
    pub close: &'static str,
    pub photos_need_direct: &'static str,
}

pub const WORDS: Words = Words {
    default_title: "How was the print?",
    good: "Good",
    problem: "Problem",
    help: "Yes, help me fix it",
    no_thanks: "No thanks",
    dismiss_without_answering: "Dismiss without answering",
    skip: "Skip",
    skip_older: "Skip the ones older than a week",
    help_in_list: "Help me fix it",
    problem_title: "What went wrong?",
    problem_note_placeholder: "Anything else? (optional)",
    add_photo: "Add a photo (optional)",
    send: "Send",
    sending: "Sending...",
    cancel: "Cancel",
    done: "Done",
    saved: "Saved.",
    diagnose_intro: "Want me to work out what happened and what to change next time? I will look at the print's settings, your printer's configuration and any photos you sent.",
    diagnose_button: "Work out what went wrong",
    diagnose_running: "Working it out. This can take a minute.",
    try_again: "Try again",
    list_title: "How was it?",
    close: "Close",
    photos_need_direct: crate::hub::PHOTO_NEEDS_DIRECT,
};

/// `ProblemSheet`'s "N photos could not be read" line, for photos the webview chose and could not turn into a JPEG.
pub fn unreadable_photos(n: usize) -> Option<String> {
    match n {
        0 => None,
        1 => Some("1 photo could not be read and will not be sent.".to_string()),
        n => Some(format!("{n} photos could not be read and will not be sent.")),
    }
}

/// "N photo(s) added" / the add button's label, once some are chosen.
pub fn photos_added(n: usize) -> String {
    if n == 0 { WORDS.add_photo.to_string() } else { format!("{n} photo(s) added") }
}

// ------------------------------------------------------------------------------------- the failures he can name

/// The failures the user named, in the phone's order. The hub's `rating` only knows great / ok / poor / failed / dismissed, so a
/// kind travels as plain words at the front of the note, which the diagnosis reads as the customer's own description.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Problem {
    DidntStick,
    Spaghetti,
    LayerShift,
    Stringing,
    Warping,
    UnderExtrusion,
    Other,
}

impl Problem {
    pub const ALL: [Problem; 7] = [
        Problem::DidntStick,
        Problem::Spaghetti,
        Problem::LayerShift,
        Problem::Stringing,
        Problem::Warping,
        Problem::UnderExtrusion,
        Problem::Other,
    ];

    /// The id the webview sends back: the phone's `PrintProblem.rawValue`.
    pub fn id(self) -> &'static str {
        match self {
            Problem::DidntStick => "didntStick",
            Problem::Spaghetti => "spaghetti",
            Problem::LayerShift => "layerShift",
            Problem::Stringing => "stringing",
            Problem::Warping => "warping",
            Problem::UnderExtrusion => "underExtrusion",
            Problem::Other => "other",
        }
    }

    pub fn from_id(id: &str) -> Option<Problem> {
        Problem::ALL.into_iter().find(|p| p.id() == id)
    }

    pub fn label(self) -> &'static str {
        match self {
            Problem::DidntStick => "Didn't stick",
            Problem::Spaghetti => "Spaghetti",
            Problem::LayerShift => "Layer shift",
            Problem::Stringing => "Stringing",
            Problem::Warping => "Warping",
            Problem::UnderExtrusion => "Under-extrusion",
            Problem::Other => "Something else",
        }
    }

    /// The plain sentence the hub's diagnosis is given.
    pub fn words(self) -> &'static str {
        match self {
            Problem::DidntStick => "the print did not stick to the bed",
            Problem::Spaghetti => "the print turned into spaghetti",
            Problem::LayerShift => "the layers shifted sideways",
            Problem::Stringing => "there is stringing",
            Problem::Warping => "the print warped or curled up",
            Problem::UnderExtrusion => "the print is under-extruded, with gaps or thin walls",
            Problem::Other => "something else went wrong",
        }
    }

    /// `failed` when the print was wrecked, `poor` when it is usable but not good. The hub treats both as a request for help.
    pub fn rating(self) -> &'static str {
        match self {
            Problem::DidntStick | Problem::Spaghetti | Problem::LayerShift => "failed",
            Problem::Stringing | Problem::Warping | Problem::UnderExtrusion | Problem::Other => "poor",
        }
    }
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct ProblemOption {
    pub id: &'static str,
    pub label: &'static str,
}

pub fn problem_options() -> Vec<ProblemOption> {
    Problem::ALL.iter().map(|p| ProblemOption { id: p.id(), label: p.label() }).collect()
}

/// What the customer pressed. `Good` and `Dismiss` carry no text; a `Problem` carries what he typed.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Choice {
    Good,
    Dismiss,
    Problem(Problem),
}

impl Choice {
    /// `good`, `dismiss`, or a problem's id. Anything else is refused BEFORE a request is made.
    pub fn parse(s: &str) -> Option<Choice> {
        match s {
            "good" => Some(Choice::Good),
            "dismiss" => Some(Choice::Dismiss),
            other => Problem::from_id(other).map(Choice::Problem),
        }
    }
}

/// `HowWasItWire.good` / `.dismissed`: the two words the hub accepts for them.
pub const RATING_GOOD: &str = "great";
/// `POST /v1/prints/asks/dismiss-older` body: everything asked more than `days` ago is dismissed in one go.
pub fn dismiss_older_body(days: u32) -> Value {
    json!({ "older_than_days": days })
}

/// The week the list action means.
pub const DISMISS_OLDER_DAYS: u32 = 7;

pub const RATING_DISMISSED: &str = "dismissed";

/// `HowWasItWire.note`: the kind in plain words, then whatever he typed.
pub fn note(problem: Problem, text: &str) -> String {
    let typed = text.trim();
    let head = format!("Problem: {}.", problem.words());
    if typed.is_empty() { head } else { format!("{head} {typed}") }
}

/// THE BODY OF `POST /v1/prints/{key}/answer`. `note` is left out when empty, as the phone leaves it out.
pub fn answer_body(choice: Choice, text: &str) -> Value {
    let (rating, note) = match choice {
        Choice::Good => (RATING_GOOD, None),
        Choice::Dismiss => (RATING_DISMISSED, None),
        Choice::Problem(p) => (p.rating(), Some(note(p, text))),
    };
    match note {
        Some(n) if !n.is_empty() => json!({ "rating": rating, "note": n }),
        _ => json!({ "rating": rating }),
    }
}

// ------------------------------------------------------------------------------------- the list

/// One question the hub is waiting on, ready to draw.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct AskRow {
    /// The hub's print key, handed back unchanged.
    pub key: String,
    /// "SV08 Max · benchy.gcode": whichever of the two the hub knows. Empty when it knows neither.
    pub subject: String,
    /// `subject`, or "A print" in the list.
    pub list_subject: String,
    pub title: String,
    pub body: Option<String>,
    pub when_text: Option<String>,
    /// "stopped" or "finished".
    pub shape_word: &'static str,
    /// The printer already said this one stopped, so asking "how was it" would be the app ignoring its own records.
    pub stopped: bool,
    /// WHICH PRINT THIS IS. The real name by the same rule as the Jobs list, never the slicer settings.
    pub name: String,
    /// The slicer settings the file was named after, shown quietly under the name.
    pub name_detail: Option<String>,
    pub printer_name: Option<String>,
    /// "Finished yesterday 14:20 · took 8h 16m" (or "Stopped ..."), when the hub says when it ended.
    pub ended_line: Option<String>,
    /// The hub's model render for this print: `/v1/prints/{print_id}/picture`. `None` when the hub sent no print id.
    pub picture_address: Option<String>,
    /// The hub's end-of-print photo, when the ask carries one AND it is an address the picture route can fetch.
    pub end_photo_address: Option<String>,
    #[serde(skip)]
    pub asked_at: Option<DateTime<Utc>>,
}

/// "yesterday 14:20", "today 09:05", or "Fri 11 Jul, 09:12" for anything older, in the zone given.
pub fn ended_when<Tz: chrono::TimeZone>(ended: DateTime<Utc>, now: DateTime<Utc>, tz: &Tz) -> String
where
    Tz::Offset: std::fmt::Display,
{
    let (e, n) = (ended.with_timezone(tz), now.with_timezone(tz));
    let clock = e.format("%H:%M").to_string();
    match (n.date_naive() - e.date_naive()).num_days() {
        0 => format!("today {clock}"),
        1 => format!("yesterday {clock}"),
        _ => day_time(ended, tz),
    }
}

/// "Finished yesterday 14:20 · took 8h 16m". `None` without an end time; the duration is left out when unknown.
pub fn ended_line<Tz: chrono::TimeZone>(stopped: bool, ended: Option<DateTime<Utc>>, duration_s: Option<f64>, now: DateTime<Utc>, tz: &Tz) -> Option<String>
where
    Tz::Offset: std::fmt::Display,
{
    let ended = ended?;
    let head = format!("{} {}", if stopped { "Stopped" } else { "Finished" }, ended_when(ended, now, tz));
    Some(match duration_s.filter(|d| *d > 0.0) {
        Some(d) => format!("{head} · took {}", duration(d)),
        None => head,
    })
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct EmptyWords {
    pub title: &'static str,
    pub message: &'static str,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct HowWasItView {
    /// Set instead of a list when it cannot be shown: an old hub, or nothing to ask with and nothing already on screen.
    pub unavailable: Option<String>,
    /// A refresh failed but what was already on screen is kept: the reason, above the list.
    pub notice: Option<String>,
    pub asks: Vec<AskRow>,
    /// How many the hub is waiting on, which can exceed `asks.len()` (the page is capped).
    pub total: usize,
    pub photo_promise: Option<String>,
    /// "N prints are waiting to hear how they went", `None` when none are.
    pub waiting_text: Option<String>,
    /// "Showing the newest 200 of 240.", when the page is capped.
    pub showing_note: Option<String>,
    /// The newest question, when it is recent enough to be the print he just watched finish.
    pub prompt_key: Option<String>,
    /// "N more waiting" under the prompt, when there is more than the one.
    pub more_waiting: Option<String>,
    pub empty: Option<EmptyWords>,
    pub problems: Vec<ProblemOption>,
    pub words: Words,
}

fn text(v: &Value, key: &str) -> Option<String> {
    v.get(key).and_then(|x| x.as_str()).map(str::trim).filter(|s| !s.is_empty()).map(str::to_string)
}

/// A row the desktop cannot read is skipped, not fatal: one odd row must not hide the other 71 (the phone's `LossyList`).
fn ask_row(v: &Value, now: DateTime<Utc>) -> Option<AskRow> {
    let key = v.get("print_key")?.as_str().filter(|k| !k.is_empty())?.to_string();
    let file = text(v, "file");
    let (name, name_detail) = match (text(v, "display_name"), &file) {
        (None, None) => (String::new(), None),
        (dn, f) => print_name::of(f.as_deref().unwrap_or(""), dn.as_deref(), text(v, "display_detail").as_deref()),
    };
    let printer_name = text(v, "printer_name");
    let subject = [printer_name.clone(), Some(name.clone()).filter(|n| !n.is_empty())].into_iter().flatten().collect::<Vec<_>>().join(" · ");
    let print_id = text(v, "print_id").filter(|id| id.chars().all(|c| c.is_ascii_alphanumeric() || "-_.:".contains(c)));
    let picture_address = print_id.as_ref().map(|id| format!("/v1/prints/{id}/picture"));
    let end_photo_address = text(v, "end_photo_url").filter(|a| crate::hub::picture_address_ok(a));
    let ended = text(v, "ended_at").and_then(|s| parse_ts(&s));
    let ended_line = ended_line(
        v.get("shape").and_then(|s| s.as_str()) == Some("stopped"),
        ended,
        v.get("duration_s").and_then(|d| d.as_f64()),
        now,
        &chrono::Local,
    );
    let stopped = v.get("shape").and_then(|s| s.as_str()) == Some("stopped");
    let asked_at = text(v, "asked_at").and_then(|s| parse_ts(&s));
    Some(AskRow {
        key,
        list_subject: if subject.is_empty() { "A print".to_string() } else { subject.clone() },
        subject,
        title: text(v, "title").unwrap_or_else(|| WORDS.default_title.to_string()),
        body: text(v, "body"),
        when_text: asked_at.map(|d| day_time(d, &chrono::Local)),
        shape_word: if stopped { "stopped" } else { "finished" },
        stopped,
        name,
        name_detail,
        printer_name,
        ended_line,
        picture_address,
        end_photo_address,
        asked_at,
    })
}

impl HowWasItView {
    fn base() -> HowWasItView {
        HowWasItView {
            unavailable: None,
            notice: None,
            asks: vec![],
            total: 0,
            photo_promise: None,
            waiting_text: None,
            showing_note: None,
            prompt_key: None,
            more_waiting: None,
            empty: None,
            problems: problem_options(),
            words: WORDS,
        }
    }

    /// `GET /v1/prints/asks` -> the screen. `total` is the hub's count whatever the page holds.
    pub fn from_hub(raw: &Value, now: DateTime<Utc>) -> HowWasItView {
        let mut v = HowWasItView::base();
        v.asks = raw.get("asks").and_then(|a| a.as_array()).map(|a| a.iter().filter_map(|r| ask_row(r, now)).collect()).unwrap_or_default();
        v.total = raw.get("total").and_then(|t| t.as_u64()).map(|t| t as usize).unwrap_or(v.asks.len());
        v.photo_promise = text(raw, "photo_promise");
        v.derive(now);
        v
    }

    /// The screen when it cannot be shown at all.
    pub fn unavailable(why: impl Into<String>) -> HowWasItView {
        HowWasItView { unavailable: Some(why.into()), ..HowWasItView::base() }
    }

    /// `HowWasItModel.refresh` on a hub that is old: the phone's sentence, never an empty list.
    pub fn old_hub() -> HowWasItView {
        HowWasItView::unavailable(OLD_HUB)
    }

    /// The same list with a reason above it: a failed refresh is not an empty list.
    pub fn with_notice(mut self, why: impl Into<String>) -> HowWasItView {
        self.notice = Some(why.into());
        self
    }

    /// The list once the hub has taken the answer for `key`: that question is gone and the count is one less. This is
    /// the ONLY way a question leaves the list, and the caller reaches it only after the hub said yes.
    pub fn without(&self, key: &str, now: DateTime<Utc>) -> HowWasItView {
        let mut v = self.clone();
        v.asks.retain(|a| a.key != key);
        v.total = v.total.saturating_sub(1);
        v.notice = None;
        v.derive(now);
        v
    }

    fn derive(&mut self, now: DateTime<Utc>) {
        self.waiting_text = (self.total > 0).then(|| waiting_text(self.total));
        self.showing_note = (self.total > self.asks.len() && !self.asks.is_empty())
            .then(|| format!("Showing the newest {} of {}.", self.asks.len(), self.total));
        self.prompt_key = prompt_key(&self.asks, now);
        self.more_waiting = (self.prompt_key.is_some() && self.total > 1).then(|| format!("{} more waiting", self.total - 1));
        self.empty = (self.asks.is_empty() && self.unavailable.is_none())
            .then_some(EmptyWords { title: NOTHING_WAITING_TITLE, message: NOTHING_WAITING });
    }
}

/// `HowWasItLogic.promptAsk`: the newest question, if it is recent enough to be the print he just watched finish. An
/// old backlog is not a prompt; it is a list.
pub fn prompt_key(asks: &[AskRow], now: DateTime<Utc>) -> Option<String> {
    let cutoff = now - chrono::Duration::seconds(PROMPT_WINDOW_SECS);
    asks.iter()
        .filter(|a| a.asked_at.map(|t| t > cutoff).unwrap_or(false))
        .max_by_key(|a| a.asked_at)
        .map(|a| a.key.clone())
}

// ------------------------------------------------------------------------------------- the answer

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct AnswerOutcome {
    /// True only when the hub said it took the answer.
    pub stored: bool,
    /// Why not, in the phone's words, when `stored` is false. The question stays on screen with this under it.
    pub failure: Option<String>,
    /// What to tell him about the photos, when some did not go. The answer is saved either way.
    pub photo_note: Option<String>,
    /// The list as it now is. `None` only when there was no list to change (the screen then asks for one).
    pub view: Option<HowWasItView>,
}

/// `HowWasItModel.store`'s message for a refusal.
pub fn not_saved(reason: &str) -> String {
    format!("{NOT_SAVED} {reason}")
}

/// What to tell him about photos after the answer is saved. `None` when everything went.
pub fn photo_note(sent: usize, total: usize, first_error: Option<&str>) -> Option<String> {
    let why = first_error?;
    let word = if sent == 0 { "No photo was sent".to_string() } else { format!("{sent} of {total} photos were sent") };
    Some(format!("Your answer is saved. {word}: {why}"))
}

/// Check one photo before it is sent. The webview hands over a 2048 px JPEG; the hub reads JPEG and refuses over 20 MB.
pub fn check_photo(bytes: &[u8]) -> Result<(), &'static str> {
    if bytes.len() < 4 || bytes[..3] != [0xFF, 0xD8, 0xFF] {
        return Err("That photo is not a JPEG the hub can read.");
    }
    if bytes.len() > MAX_PHOTO_BYTES {
        return Err("That photo is larger than the hub accepts (20 MB).");
    }
    Ok(())
}

// ------------------------------------------------------------------------------------- the diagnosis

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct CauseView {
    /// "Most likely" / "Possible" / "Not sure": the hub's own words, `Possible` when it gave none.
    pub how_sure: String,
    pub cause: String,
    pub what_to_change: Option<String>,
    /// "label: quote", only for evidence that has a quote.
    pub based_on: Vec<String>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct DiagnosisView {
    pub causes: Vec<CauseView>,
    /// Shown only when there are no causes.
    pub cannot_tell: Option<String>,
    pub next_step: Option<String>,
    /// "I looked at: a, b."
    pub looked_at: Option<String>,
    /// "I could not see X: Y"
    pub could_not_see: Vec<String>,
    /// Always present, always the same: a diagnosis is words.
    pub footer: &'static str,
}

/// `POST /v1/prints/{key}/diagnose` -> words. Only the causes the hub tied to something it recorded arrive (the rest are
/// `not_shown` on the wire and are deliberately not read here).
pub fn diagnosis_view(raw: &Value) -> DiagnosisView {
    let causes: Vec<CauseView> = raw
        .get("causes")
        .and_then(|c| c.as_array())
        .map(|a| {
            a.iter()
                .filter_map(|c| {
                    let cause = text(c, "cause")?;
                    let based_on = c
                        .get("evidence")
                        .and_then(|e| e.as_array())
                        .map(|es| {
                            es.iter()
                                .filter_map(|e| {
                                    let q = text(e, "quote")?;
                                    Some(match text(e, "label") {
                                        Some(l) => format!("{l}: {q}"),
                                        None => q,
                                    })
                                })
                                .collect()
                        })
                        .unwrap_or_default();
                    Some(CauseView {
                        how_sure: text(c, "how_sure").unwrap_or_else(|| "Possible".to_string()),
                        cause,
                        what_to_change: text(c, "what_to_change"),
                        based_on,
                    })
                })
                .collect()
        })
        .unwrap_or_default();
    let ev = raw.get("evidence");
    let looked: Vec<String> = ev
        .and_then(|e| e.get("looked_at"))
        .and_then(|l| l.as_array())
        .map(|l| l.iter().filter_map(|s| s.as_str()).filter(|s| !s.is_empty()).map(str::to_string).collect())
        .unwrap_or_default();
    let could_not_see = ev
        .and_then(|e| e.get("could_not_see"))
        .and_then(|l| l.as_array())
        .map(|l| {
            l.iter()
                .filter_map(|m| Some(format!("I could not see {}: {}", text(m, "what")?, text(m, "why")?)))
                .collect()
        })
        .unwrap_or_default();
    DiagnosisView {
        cannot_tell: if causes.is_empty() { text(raw, "cannot_tell") } else { None },
        causes,
        next_step: text(raw, "next_step"),
        looked_at: (!looked.is_empty()).then(|| format!("I looked at: {}.", looked.join(", "))),
        could_not_see,
        footer: NOTHING_CHANGED,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::TimeZone;

    fn now() -> DateTime<Utc> {
        Utc.timestamp_opt(1_790_000_000, 0).unwrap()
    }

    fn row(key: &str, ago_secs: i64) -> Value {
        let at = (now() - chrono::Duration::seconds(ago_secs)).to_rfc3339_opts(chrono::SecondsFormat::Secs, true);
        json!({"print_key": key, "asked_at": at, "shape": "finished"})
    }

    /// The real shape of the hub's list row, taken from `HowWasItTests.testTheHubsListRowDecodesAndOneBadRowDoesNotHideTheRest`.
    const PHONE_PAGE: &str = r#"
        {"asks":[{"print_key":"moonraker:00A11D","key_source":"printer","printer_id":"snapmaker-u1","printer_outcome":"success",
                  "shape":"finished","asked_at":"2025-07-13T23:49:25Z","answered_at":null,"rating":null,"note":null,
                  "attempts":["01A"],"photo_count":0,"wants_help":false,"printer_name":"Snapmaker U1","file":"a.gcode",
                  "title":"How did it come out?","body":"One tap.","options":[{"id":"great","label":"Great"}]},
                 {"nonsense":true},
                 {"print_key":"hub:X","printer_id":"bambu-a1","shape":"stopped","asked_at":"2025-07-13T18:57:22Z","photo_count":0}],
         "total":72,"photo_promise":"Your photos stay on this Mac."}"#;

    #[test]
    fn the_hubs_list_row_decodes_and_one_bad_row_does_not_hide_the_rest() {
        let raw: Value = serde_json::from_str(PHONE_PAGE).unwrap();
        let v = HowWasItView::from_hub(&raw, Utc.with_ymd_and_hms(2025, 7, 14, 9, 0, 0).unwrap());
        assert_eq!(v.asks.iter().map(|a| a.key.as_str()).collect::<Vec<_>>(), ["moonraker:00A11D", "hub:X"]);
        assert_eq!(v.total, 72, "the hub's count, not the page's");
        assert_eq!(v.asks[0].subject, "Snapmaker U1 · a", "the name rule: no extension");
        assert_eq!(v.asks[0].title, "How did it come out?");
        assert_eq!(v.asks[0].body.as_deref(), Some("One tap."));
        assert!(v.asks[1].stopped && v.asks[1].shape_word == "stopped");
        assert_eq!(v.asks[1].title, "How was the print?", "no title from the hub: the phone's default");
        assert_eq!(v.asks[1].list_subject, "A print", "knowing neither printer nor file");
        assert_eq!(v.photo_promise.as_deref(), Some("Your photos stay on this Mac."));
        assert_eq!(v.waiting_text.as_deref(), Some("72 prints are waiting to hear how they went"));
        assert_eq!(v.showing_note.as_deref(), Some("Showing the newest 2 of 72."));
    }

    /// MUTATION: `prompt_key` ignores the window (drop the `> cutoff` filter), or takes the oldest.
    #[test]
    fn the_prompt_is_the_newest_recent_question_and_an_old_backlog_is_not_a_prompt() {
        let page = json!({"asks": [row("old", 5 * 86_400), row("a", 7_200), row("b", 600)], "total": 3});
        let v = HowWasItView::from_hub(&page, now());
        assert_eq!(v.prompt_key.as_deref(), Some("b"));
        assert_eq!(v.more_waiting.as_deref(), Some("2 more waiting"));
        let old_only = HowWasItView::from_hub(&json!({"asks": [row("old", 5 * 86_400)], "total": 1}), now());
        assert_eq!(old_only.prompt_key, None, "a five-day-old question is backlog, not a banner on the Jobs tab");
        assert_eq!(old_only.more_waiting, None);
        assert_eq!(old_only.asks.len(), 1, "it is still in the list");
        let just_inside = HowWasItView::from_hub(&json!({"asks": [row("k", PROMPT_WINDOW_SECS - 1)], "total": 1}), now());
        assert_eq!(just_inside.prompt_key.as_deref(), Some("k"));
        let just_outside = HowWasItView::from_hub(&json!({"asks": [row("k", PROMPT_WINDOW_SECS + 1)], "total": 1}), now());
        assert_eq!(just_outside.prompt_key, None);
    }

    #[test]
    fn a_missing_total_falls_back_to_what_the_page_holds_and_waiting_words_match_the_phone() {
        let v = HowWasItView::from_hub(&json!({"asks": [row("a", 10)]}), now());
        assert_eq!(v.total, 1);
        assert_eq!(v.waiting_text.as_deref(), Some("1 print is waiting to hear how it went"));
        assert_eq!(v.more_waiting, None, "one waiting: no 'more'");
        let none = HowWasItView::from_hub(&json!({"asks": [], "total": 0}), now());
        assert_eq!(none.waiting_text, None);
        assert_eq!(none.empty, Some(EmptyWords { title: "Nothing waiting", message: "Every print has been answered or dismissed." }));
    }

    /// MUTATION: `without` stops removing the row (or the count).
    #[test]
    fn the_hubs_yes_removes_exactly_that_question_and_counts_one_less() {
        let page = json!({"asks": [row("a", 100), row("b", 50)], "total": 5});
        let v = HowWasItView::from_hub(&page, now());
        let after = v.without("b", now());
        assert_eq!(after.asks.iter().map(|a| a.key.as_str()).collect::<Vec<_>>(), ["a"]);
        assert_eq!(after.total, 4, "the hub's total, one less, not the page length");
        assert_eq!(after.prompt_key.as_deref(), Some("a"), "the next newest becomes the prompt");
        assert_eq!(after.more_waiting.as_deref(), Some("3 more waiting"));
        assert_eq!(v.asks.len(), 2, "the original is untouched until the caller adopts the new one");
        let last = HowWasItView::from_hub(&json!({"asks": [row("a", 100)], "total": 1}), now()).without("a", now());
        assert_eq!((last.total, last.asks.len()), (0, 0));
        assert!(last.empty.is_some());
    }

    #[test]
    fn an_old_hub_says_so_in_words_and_a_failed_refresh_keeps_the_list() {
        let v = HowWasItView::old_hub();
        assert_eq!(v.unavailable.as_deref(), Some("This hub is too old to ask how prints went. Update PrinterPilot on your Mac."));
        assert!(v.asks.is_empty() && v.empty.is_none(), "an old hub is not 'Nothing waiting'");
        let kept = HowWasItView::from_hub(&json!({"asks": [row("a", 10)], "total": 1}), now()).with_notice("The hub did not answer in time.");
        assert_eq!(kept.asks.len(), 1);
        assert_eq!(kept.notice.as_deref(), Some("The hub did not answer in time."));
    }

    // ---------------------------------------------------------------- what is sent

    /// MUTATION: `note` returns only `typed`.
    #[test]
    fn the_kind_of_problem_travels_as_plain_words_in_front_of_what_he_typed() {
        assert_eq!(note(Problem::DidntStick, "  corner lifted at the end "), "Problem: the print did not stick to the bed. corner lifted at the end");
        assert_eq!(note(Problem::Spaghetti, ""), "Problem: the print turned into spaghetti.", "no dangling space or empty clause");
    }

    #[test]
    fn every_failure_he_named_is_offered_in_order_and_maps_to_a_rating_the_hub_accepts() {
        assert_eq!(
            problem_options().iter().map(|p| p.label).collect::<Vec<_>>(),
            ["Didn't stick", "Spaghetti", "Layer shift", "Stringing", "Warping", "Under-extrusion", "Something else"]
        );
        let accepted = ["great", "ok", "poor", "failed", "dismissed"];
        for p in Problem::ALL {
            assert!(accepted.contains(&p.rating()), "{p:?} -> {}", p.rating());
            assert_eq!(Problem::from_id(p.id()), Some(p), "the id round-trips");
        }
        assert!(accepted.contains(&RATING_GOOD) && accepted.contains(&RATING_DISMISSED));
        assert_eq!(Problem::Spaghetti.rating(), "failed");
        assert_eq!(Problem::Stringing.rating(), "poor");
    }

    /// MUTATION: dismiss sends "ok" (or any other word) instead of "dismissed".
    #[test]
    fn good_dismiss_and_a_problem_each_send_the_phones_exact_body() {
        assert_eq!(answer_body(Choice::Good, "ignored text"), json!({"rating": "great"}));
        assert_eq!(answer_body(Choice::Dismiss, "ignored text"), json!({"rating": "dismissed"}), "dismissing is an answer, with no note");
        assert_eq!(
            answer_body(Choice::Problem(Problem::DidntStick), "corner"),
            json!({"rating": "failed", "note": "Problem: the print did not stick to the bed. corner"})
        );
        assert_eq!(
            answer_body(Choice::Problem(Problem::Stringing), ""),
            json!({"rating": "poor", "note": "Problem: there is stringing."})
        );
    }

    #[test]
    fn a_choice_the_screen_does_not_know_is_refused_before_anything_is_sent() {
        assert_eq!(Choice::parse("good"), Some(Choice::Good));
        assert_eq!(Choice::parse("dismiss"), Some(Choice::Dismiss));
        assert_eq!(Choice::parse("warping"), Some(Choice::Problem(Problem::Warping)));
        for bad in ["", "great", "dismissed", "OK", "cancel_print"] {
            assert_eq!(Choice::parse(bad), None, "{bad:?}");
        }
    }

    #[test]
    fn photo_words_say_what_was_sent_and_that_the_answer_is_saved() {
        assert_eq!(photo_note(0, 2, None), None);
        assert_eq!(photo_note(0, 2, Some("It is down.")).as_deref(), Some("Your answer is saved. No photo was sent: It is down."));
        assert_eq!(photo_note(1, 3, Some("Too big.")).as_deref(), Some("Your answer is saved. 1 of 3 photos were sent: Too big."));
        assert_eq!(unreadable_photos(0), None);
        assert_eq!(unreadable_photos(1).as_deref(), Some("1 photo could not be read and will not be sent."));
        assert_eq!(unreadable_photos(2).as_deref(), Some("2 photos could not be read and will not be sent."));
        assert_eq!(not_saved("The hub is down."), "That answer was not saved. The hub is down.");
    }

    #[test]
    fn only_a_jpeg_under_the_hubs_limit_is_sent() {
        assert!(check_photo(&[0xFF, 0xD8, 0xFF, 0xE0, 1, 2]).is_ok());
        assert!(check_photo(b"\x89PNG....").is_err(), "a PNG is not what the hub reads");
        assert!(check_photo(&[]).is_err());
        let mut big = vec![0xFF, 0xD8, 0xFF];
        big.resize(MAX_PHOTO_BYTES + 1, 0);
        assert!(check_photo(&big).is_err());
        big.truncate(MAX_PHOTO_BYTES);
        assert!(check_photo(&big).is_ok());
    }

    // ---------------------------------------------------------------- the diagnosis

    /// The real shape, from `testTheDiagnosisDecodesWithoutTheCausesTheHubDroppedAndWithoutInventingAnyField`.
    #[test]
    fn the_diagnosis_is_words_with_the_causes_the_hub_could_back_and_the_footer_every_time() {
        let raw: Value = serde_json::from_str(
            r#"{"answered":true,"causes":[{"cause":"Bed too cool.","confidence":"likely","how_sure":"Most likely",
               "evidence":[{"ref":"E2","label":"first layer bed temperature (C)","quote":"55"},{"ref":"E3","label":"no quote here"}],
               "what_to_change":"Raise it to 60."}],
             "cannot_tell":"","next_step":"Print again.","not_shown":[{"cause":"x","why":"no quote"}],
             "evidence":{"looked_at":["the slicer settings used"],"could_not_see":[{"what":"the photos you sent","why":"none sent"}],"facts":[]}}"#,
        )
        .unwrap();
        let d = diagnosis_view(&raw);
        assert_eq!(d.causes.len(), 1);
        assert_eq!(d.causes[0].how_sure, "Most likely");
        assert_eq!(d.causes[0].what_to_change.as_deref(), Some("Raise it to 60."));
        assert_eq!(d.causes[0].based_on, ["first layer bed temperature (C): 55"], "evidence with no quote is not quoted");
        assert_eq!(d.next_step.as_deref(), Some("Print again."));
        assert_eq!(d.looked_at.as_deref(), Some("I looked at: the slicer settings used."));
        assert_eq!(d.could_not_see, ["I could not see the photos you sent: none sent"]);
        assert_eq!(d.cannot_tell, None, "cannot_tell shows only when there are no causes");
        assert_eq!(d.footer, "This is a suggestion. Nothing has been changed on your printer.");
    }

    /// MUTATION: `footer` set only when there are causes.
    #[test]
    fn a_diagnosis_with_no_cause_says_it_cannot_tell_and_still_says_nothing_was_changed() {
        let d = diagnosis_view(&json!({"answered": true, "causes": [], "cannot_tell": "Not enough was recorded.", "next_step": "Send a photo."}));
        assert!(d.causes.is_empty());
        assert_eq!(d.cannot_tell.as_deref(), Some("Not enough was recorded."));
        assert_eq!(d.footer, NOTHING_CHANGED);
        let nothing = diagnosis_view(&json!({}));
        assert_eq!(nothing.footer, NOTHING_CHANGED);
        let unsure = diagnosis_view(&json!({"causes": [{"cause": "Maybe a draft."}]}));
        assert_eq!(unsure.causes[0].how_sure, "Possible", "no confidence word: the phone's default");
    }

    #[test]
    fn nothing_in_the_words_tells_him_a_printer_setting_was_applied() {
        let all = [WORDS.diagnose_intro, WORDS.diagnose_running, NOTHING_CHANGED];
        for s in all {
            let l = s.to_lowercase();
            assert!(!l.contains("applied") && !l.contains("i changed") && !l.contains("i have set"), "{s}");
        }
    }

    #[test]
    fn skip_is_the_neutral_dismissed_answer_and_the_week_action_sends_seven_days() {
        assert_eq!(WORDS.skip, "Skip");
        assert_eq!(WORDS.skip_older, "Skip the ones older than a week");
        // Skip is the existing `dismiss` choice, and that sends the hub's `dismissed` with no note.
        assert_eq!(Choice::parse("dismiss"), Some(Choice::Dismiss));
        assert_eq!(answer_body(Choice::Dismiss, "typed text"), json!({"rating": "dismissed"}));
        assert_eq!(dismiss_older_body(DISMISS_OLDER_DAYS), json!({"older_than_days": 7}));
    }

    #[test]
    fn an_ask_says_which_print_it_is_about() {
        let tz = chrono::FixedOffset::east_opt(0).unwrap();
        let now = Utc.with_ymd_and_hms(2025, 7, 15, 9, 0, 0).unwrap();
        let ended = Utc.with_ymd_and_hms(2025, 7, 14, 14, 20, 0).unwrap();
        assert_eq!(ended_line(false, Some(ended), Some(29_760.0), now, &tz).as_deref(), Some("Finished yesterday 14:20 · took 8h 16m"));
        assert_eq!(ended_line(true, Some(ended), None, now, &tz).as_deref(), Some("Stopped yesterday 14:20"));
        assert_eq!(ended_line(false, None, Some(60.0), now, &tz), None);
        let v = HowWasItView::from_hub(
            &json!({"asks":[
              {"print_key":"k1","printer_name":"Bambu A1","file":"0.15mm layer, 1 walls, 19% infill.gcode.3mf","print_id":"p-9","shape":"finished","asked_at":"2025-07-15T08:00:00Z",
               "display_name":"Garden Gnome","display_detail":"0.15mm layer","end_photo_url":"/v1/prints/p-9/picture"},
              {"print_key":"k2","file":"0.2mm layer, 2 walls, 15% infill.3mf","print_id":"../x","end_photo_url":"https://evil.example/x.jpg"}],"total":2}),
            now,
        );
        let a = &v.asks[0];
        assert_eq!((a.name.as_str(), a.name_detail.as_deref()), ("Garden Gnome", Some("0.15mm layer")));
        assert_eq!(a.subject, "Bambu A1 · Garden Gnome");
        assert_eq!(a.picture_address.as_deref(), Some("/v1/prints/p-9/picture"));
        assert_eq!(a.end_photo_address.as_deref(), Some("/v1/prints/p-9/picture"));
        let b = &v.asks[1];
        assert_eq!(b.name, "Unnamed model", "slicer settings are never the question's name");
        assert_eq!(b.picture_address, None, "an id that is not a plain id gets no address");
        assert_eq!(b.end_photo_address, None, "only an address the picture route can fetch is kept");
    }
}
