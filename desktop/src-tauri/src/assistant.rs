//! THE ASSISTANT, on the Mac: the same four asks the phone has, through the same hub routes.
//!
//! WHAT THE PHONE HAS (read off `PrinterPilot/Features/Make/AskViews.swift`, `AISearch*.swift`, `Hub/HubClient.swift`, not
//! off a description of them):
//!
//! | Ask | Route | Where the phone shows it |
//! | --- | --- | --- |
//! | capabilities | `GET /v1/ask` | the refusal card of "Describe it" |
//! | why | `POST /v1/ask/why` | a card under "What happened" on a print's detail |
//! | design | `POST /v1/ask/design` and `POST /v1/ask/design/{id}/discard` | the Make tab's "Describe it" |
//! | AI search | `POST /v1/ask/ai-search`, `POST /v1/ask/ai-search/similar` | the Make tab's "AI search" |
//!
//! The phone's Chat tab (iPhone #52-#57, #72, #76) is the fifth way in: a full Claude conversation on the hub
//! (`/v1/chat/*`). The Mac has it too, in `chat.rs` (this comment used to say there was no chat on the phone, which stopped
//! being true when that tab merged). This file keeps the four one-shot asks above; a conversation is not one of them.
//!
//! THE RULES THIS FILE KEEPS, the ones `modelwork.rs` and `slicing.rs` keep:
//!
//! * **Waits match what the phone SENDS** (its limits are clamped to a 900 s floor), see `FLOOR_WAIT`.
//! * **Execution is the hub's.** This file builds a request body and reads an answer. No model call, no search, no CAD.
//! * **The hub's sentence is shown as it wrote it.** A refusal, a "nothing recorded", an AI that could not choose: the
//!   words pass through. Where the phone writes its own sentence (an old hub with no such route) the same sentence is
//!   used here, copied.
//! * **A label is earned.** "AI picked these" is shown only for an answer whose `curated` is true. A keyword match from
//!   the hub's index is shown as that, with the reason the AI did not choose. There is no path that shows an uncurated
//!   list as chosen (the phone's rule, `AISearch.swift`).
//! * **The webview computes nothing.** Every sentence, figure and label below is decided here; `Ask.tsx` draws.
//!
//! WHAT THE MAC DOES NOT DO THAT THE PHONE DOES, deliberately and listed so it is not mistaken for forgetting:
//!
//! * "Ask for something different" on a SLICE (`POST /v1/ask/slice`). On the phone it lives inside the adapt flow's
//!   plan card (a sliced file, a plan, per-change undo, a before/after of time and filament). The Mac's slice screen has
//!   no plan card, so there is nothing for the answer to be shown on.
//! * Ask on a design's revisions and the printer-source / setting / slice "why" subjects: each needs a screen the Mac
//!   does not have (the CAD design view, the settings editor, the printer source view). Only the `print` subject has a
//!   Mac screen, so only it is reachable.
//! * The made design is not DRAWN. The phone's result screen renders the model; the Mac has no CAD view, so it shows the
//!   hub's own account (name, size, checks, what the AI chose) and the undo, and says where the design is.
//! * AI search's last-resort `.plain` (both sites' own pages in a browser sheet). The Mac has no site browser; it shows
//!   the hub's reason instead.

use serde::Serialize;
use serde_json::{json, Value};
use std::time::Duration;

/// The phone passes EVERY request's limit through `AskTimeouts.clamped` (`HubClient.swift`), which is `max(requested, 900)`,
/// so the literals it writes (120 for why, 30 for the undo) are never what reaches the wire: it really waits 900 s for both.
/// These match what it SENDS.
pub const FLOOR_WAIT: Duration = Duration::from_secs(900);
/// `POST /v1/ask/why`: one model call, which can queue behind another model job on the hub. The phone's literal is 120,
/// clamped to 900.
pub const WHY_WAIT: Duration = FLOOR_WAIT;
/// Every ask that is not a generation: `AskTimeouts.quick` on the phone, one model call (300 s) plus headroom.
pub const SEARCH_WAIT: Duration = Duration::from_secs(900);
/// `POST /v1/ask/design`: `AskTimeouts.design` on the phone. The hub may spend up to ~35 minutes writing, building and
/// checking; giving up earlier would tell the customer it failed while the hub went on to STORE the design.
pub const DESIGN_WAIT: Duration = Duration::from_secs(2400);
/// The undo is a file delete on the hub, but it can queue too, and giving up early reports a failure for something the
/// hub then does anyway. The phone's literal is 30, clamped to 900.
pub const DISCARD_WAIT: Duration = FLOOR_WAIT;

// ------------------------------------------------------------------------------------- words (copied from the phone)

/// `AskWhyModel.ask`, on a 404.
pub const WHY_UNAVAILABLE: &str = "This hub can't answer questions like that yet.";
/// `AskDesignModel.submit`, on a 404: `AdaptFlowModel.askUnavailableReason` + " You can still start from a shape."
pub const DESIGN_UNAVAILABLE: &str =
    "Asking for something different isn't available on this hub yet. You can still start from a shape.";
/// `AskDesignModel.submit`, when the hub refused without a sentence.
pub const DESIGN_NO_REASON: &str = "I could not make that, and the hub did not say why. Nothing was made.";
/// `AskWhyCard`, under every answer.
pub const NOTHING_CHANGED: &str = "Nothing was changed.";
/// `AISearchModel.run`, when the AI chose nothing and the hub gave no reason.
pub const SEARCH_NO_CHOICE: &str = "The AI did not choose anything.";
/// `AISearchModel.runSimilar`.
pub const SIMILAR_NO_CHOICE: &str = "The AI did not find anything close to that one.";
/// What the Mac says where the phone would open the sites' own pages (see the header).
pub const NO_SITE_BROWSER: &str = "The desktop app has no browser of its own, so nothing more is shown here. Search the sites from PrinterPilot on your phone.";

/// `JobDetailWords.askAfterSection`: the card sits right under the story of what happened.
pub fn ask_after_section(section_ids: &[&str]) -> Option<&'static str> {
    if section_ids.contains(&"issues") {
        Some("issues")
    } else if section_ids.contains(&"went") {
        Some("went")
    } else {
        None
    }
}

/// `JobDetailWords.askTitle`.
pub fn ask_title(failed: bool) -> &'static str {
    if failed {
        "Ask why this print failed"
    } else {
        "Ask about this print"
    }
}

/// `JobDetailWords.askSuggestions`.
pub fn ask_suggestions(failed: bool) -> Vec<&'static str> {
    if failed {
        vec!["Why did this print fail?", "What stopped it?"]
    } else {
        vec!["How did this print go?", "Did anything need my attention?"]
    }
}

/// What a print's detail needs to offer "Ask why". Absent when the hub has no ledger record of the print (the ask would
/// only answer "I have nothing recorded", so the phone does not offer it) or the detail has no section to sit under.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AskEntry {
    pub attempt_id: String,
    pub after_section: String,
    pub title: String,
    pub suggestions: Vec<String>,
}

pub fn ask_entry(section_ids: &[&str], attempt_id: Option<&str>, failed: bool) -> Option<AskEntry> {
    let attempt = attempt_id.filter(|a| !a.is_empty())?;
    let after = ask_after_section(section_ids)?;
    Some(AskEntry {
        attempt_id: attempt.to_string(),
        after_section: after.to_string(),
        title: ask_title(failed).to_string(),
        suggestions: ask_suggestions(failed).into_iter().map(str::to_string).collect(),
    })
}

// ------------------------------------------------------------------------------------- request bodies

/// `POST /v1/ask/why` for a print: `{"question", "subject": {"kind": "print", "id": <attempt>}}`. The question is sent
/// trimmed and otherwise as typed. Only the `print` subject exists on the Mac (see the header).
pub fn why_body(question: &str, attempt_id: &str) -> Value {
    json!({ "question": question.trim(), "subject": { "kind": "print", "id": attempt_id } })
}

/// `POST /v1/ask/design`: `{"request": <the customer's words>}` and nothing else. No `printer`: with one printer the hub
/// uses it, with several it says to choose, and the Mac has no chooser here (the phone sends none either). `printer`: the
/// one chosen on the screen to check the part against (its bed). With several printers the hub will not keep a part it
/// could not check against a bed, so the screen sends one (Mac UX sweep: every Describe it on a several-printer hub ended
/// "I designed that, but I will not keep a part I could not finish checking").
pub fn design_body(request: &str, printer: Option<&str>) -> Value {
    let mut b = json!({ "request": request.trim() });
    if let Some(p) = printer.map(str::trim).filter(|p| !p.is_empty()) {
        b["printer"] = json!(p);
    }
    b
}

/// `POST /v1/ask/ai-search`.
pub fn search_body(description: &str) -> Value {
    json!({ "description": description.trim() })
}

/// `POST /v1/ask/ai-search/similar`: the description the first answer was for, and the id of the one chosen.
pub fn similar_body(description: &str, id: &str) -> Value {
    json!({ "description": description, "id": id })
}

/// The customer's words, trimmed; empty is nothing to ask (`AISearchModel.cleaned`, `AskDesignModel.submit`).
pub fn cleaned(raw: &str) -> Option<String> {
    let t = raw.trim();
    (!t.is_empty()).then(|| t.to_string())
}

// ------------------------------------------------------------------------------------- number words

/// Swift's `%g`: six significant digits, no trailing zeros. 90 -> "90", 12.5 -> "12.5", 0.4 -> "0.4".
pub fn g(x: f64) -> String {
    if x == 0.0 || !x.is_finite() {
        return if x == 0.0 { "0".into() } else { x.to_string() };
    }
    let exp = x.abs().log10().floor() as i32;
    let decimals = (5 - exp).clamp(0, 15) as usize;
    let s = format!("{:.*}", decimals, x);
    if s.contains('.') {
        s.trim_end_matches('0').trim_end_matches('.').to_string()
    } else {
        s
    }
}

/// `AskChange.show`.
fn show(v: &Value) -> String {
    match v {
        Value::String(s) => s.clone(),
        Value::Number(n) => n.as_f64().map(g).unwrap_or_else(|| n.to_string()),
        Value::Bool(b) => if *b { "on" } else { "off" }.to_string(),
        Value::Array(a) => a.iter().map(show).collect::<Vec<_>>().join(", "),
        Value::Null => "none".to_string(),
        Value::Object(_) => String::new(),
    }
}

/// `AskFact.shownValue`: only a simple value is shown inline.
fn shown_value(v: &Value) -> Option<String> {
    match v {
        Value::String(s) => Some(s.clone()),
        Value::Number(n) => n.as_f64().map(g),
        Value::Bool(b) => Some(if *b { "yes" } else { "no" }.to_string()),
        _ => None,
    }
}

fn text<'a>(v: &'a Value, key: &str) -> Option<&'a str> {
    v.get(key).and_then(Value::as_str).filter(|s| !s.is_empty())
}

/// `AskChange.sentence`: "Wall count: 2 to 4 (more outlines make thin parts stronger)". A value the hub did not give
/// reads "not set".
pub fn change_sentence(c: &Value) -> String {
    let key = c.get("key").and_then(Value::as_str).unwrap_or("");
    let name = text(c, "label").unwrap_or(key);
    let unit = text(c, "unit").map(|u| format!(" {u}")).unwrap_or_default();
    let was = c.get("from").map(show).unwrap_or_else(|| "not set".into());
    let to = c.get("to").map(show).unwrap_or_else(|| "not set".into());
    let mut chars = name.chars();
    let name = match chars.next() {
        Some(f) => f.to_uppercase().collect::<String>() + chars.as_str(),
        None => String::new(),
    };
    let mut s = format!("{name}: {was} to {to}{unit}");
    if let Some(w) = text(c, "why") {
        s.push_str(&format!(" ({w})"));
    }
    s
}

// ------------------------------------------------------------------------------------- views

/// `GET /v1/ask`.
#[derive(Debug, Clone, PartialEq, Serialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct CapabilitiesView {
    pub ai_ready: bool,
    /// Only when the AI is not ready; the phone shows it under the box then and not otherwise.
    pub ai_note: Option<String>,
    pub design_can: Option<String>,
    pub design_cannot: Vec<String>,
}

pub fn capabilities_view(raw: &Value) -> CapabilitiesView {
    let ready = raw.get("ai_ready").and_then(Value::as_bool).unwrap_or(false);
    let design = raw.get("design");
    CapabilitiesView {
        ai_ready: ready,
        ai_note: (!ready).then(|| text(raw, "ai_note").map(str::to_string)).flatten(),
        design_can: design.and_then(|d| text(d, "can")).map(str::to_string),
        design_cannot: design
            .and_then(|d| d.get("cannot"))
            .and_then(Value::as_array)
            .map(|a| a.iter().filter_map(|s| s.as_str().map(str::to_string)).collect())
            .unwrap_or_default(),
    }
}

/// `POST /v1/ask/why`. `answered` false means the hub had nothing recorded (it did not ask the AI) or the AI gave no
/// answer; `answer` is then the hub's own sentence. `facts` is what the answer rests on, shown so it can be checked.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct WhyView {
    pub answered: bool,
    pub answer: String,
    pub facts: Vec<String>,
    pub footer: String,
}

pub fn why_view(raw: &Value) -> WhyView {
    let facts = raw
        .get("facts")
        .and_then(|f| f.get("facts"))
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(|f| {
                    let label = f.get("label").and_then(Value::as_str)?;
                    Some(match f.get("value").and_then(shown_value) {
                        Some(v) => format!("{label}: {v}"),
                        None => label.to_string(),
                    })
                })
                .collect()
        })
        .unwrap_or_default();
    WhyView {
        answered: raw.get("answered").and_then(Value::as_bool).unwrap_or(false),
        answer: raw.get("answer").and_then(Value::as_str).unwrap_or("").to_string(),
        facts,
        footer: NOTHING_CHANGED.to_string(),
    }
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct CheckLine {
    pub sentence: String,
    /// "pass", "fail" or "unknown". "I could not tell" is not a failure and is not shown as one (`CadCheck.unknown`).
    pub status: String,
}

/// A design the hub made and stored.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MadeDesign {
    pub design: String,
    pub name: String,
    pub summary: Option<String>,
    pub ready: bool,
    /// "40 x 30 x 12 mm", when the hub gave three sizes.
    pub size: Option<String>,
    pub checks: Vec<CheckLine>,
    pub intent: Option<String>,
    pub shape_name: Option<String>,
    pub changes: Vec<String>,
    pub rationale: Option<String>,
    /// The way back, offered only for a version the AI made (`DesignAskModel.undoLabel`).
    pub undo_label: Option<String>,
}

/// `POST /v1/ask/design`: a built, checked design, or the plain reason none was made.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DesignView {
    /// True only when the hub said so AND sent a design the app can read (`AskedDesign.init`).
    pub made: bool,
    /// The hub's sentence. For a refusal with none, the phone's own (`DESIGN_NO_REASON`).
    pub message: String,
    pub design: Option<MadeDesign>,
}

pub fn design_view(raw: &Value) -> DesignView {
    let created = raw.get("created").and_then(Value::as_bool).unwrap_or(false);
    let message = raw.get("message").and_then(Value::as_str).unwrap_or("").to_string();
    let made = created.then(|| made_design(raw)).flatten();
    match made {
        Some(d) => DesignView { made: true, message, design: Some(d) },
        None => DesignView {
            made: false,
            message: if message.is_empty() { DESIGN_NO_REASON.to_string() } else { message },
            design: None,
        },
    }
}

fn made_design(raw: &Value) -> Option<MadeDesign> {
    // `CadRevision` needs these three; without them the phone's `try? CadRevision(from:)` is nil.
    let design = raw.get("design").and_then(Value::as_str)?.to_string();
    raw.get("revision").and_then(Value::as_str)?;
    let name = raw.get("name").and_then(Value::as_str)?.to_string();
    let ai = raw.get("ai");
    let by_ai = raw.get("source").and_then(Value::as_str) == Some("ai");
    let previous = raw.get("previous").and_then(Value::as_str).filter(|s| !s.is_empty());
    let dims = raw.get("dimensions_mm").and_then(Value::as_array).filter(|a| a.len() == 3);
    Some(MadeDesign {
        design,
        name,
        summary: text(raw, "summary").map(str::to_string),
        ready: raw.get("ready").and_then(Value::as_bool).unwrap_or(false),
        size: dims.map(|a| format!("{} mm", a.iter().map(|v| v.as_f64().map(g).unwrap_or_default()).collect::<Vec<_>>().join(" x "))),
        checks: raw
            .get("checks")
            .and_then(Value::as_array)
            .map(|a| {
                a.iter()
                    .filter_map(|c| {
                        let sentence = c.get("sentence").and_then(Value::as_str)?.to_string();
                        let status = match c.get("status").and_then(Value::as_str) {
                            Some("pass") => "pass",
                            Some("fail") => "fail",
                            _ => "unknown",
                        };
                        Some(CheckLine { sentence, status: status.to_string() })
                    })
                    .collect()
            })
            .unwrap_or_default(),
        intent: text(raw, "intent").map(str::to_string),
        shape_name: ai.and_then(|a| text(a, "shape_name")).map(str::to_string),
        changes: ai
            .and_then(|a| a.get("changes"))
            .and_then(Value::as_array)
            .map(|a| a.iter().map(change_sentence).collect())
            .unwrap_or_default(),
        rationale: ai.and_then(|a| text(a, "rationale")).map(str::to_string),
        undo_label: by_ai.then(|| if previous.is_none() { "Discard this design" } else { "Undo this change" }.to_string()),
    })
}

/// One result of AI search. Title, link and figures are the hub index's; only `reason` and `direction` are the AI's.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SearchItem {
    pub id: String,
    pub site: String,
    pub title: String,
    pub url: String,
    pub summary: Option<String>,
    pub designer: Option<String>,
    /// "1.6K likes · 16.2K downloads", or none when the index has neither (`AISearchItem.figures`).
    pub figures: Option<String>,
    /// Why it fits (stage 1) or why it is close (stage 2).
    pub reason: Option<String>,
    /// Stage 1 only: how it differs from the others.
    pub direction: Option<String>,
    /// The hub's own sentence about print time. Always shown when present: most listings have no time, and that is said.
    pub time_note: Option<String>,
}

fn short(n: i64) -> String {
    if n >= 1000 {
        format!("{:.1}K", n as f64 / 1000.0)
    } else {
        n.to_string()
    }
}

/// `AISearchItem.figures`.
pub fn figures(likes: Option<i64>, downloads: Option<i64>) -> Option<String> {
    let parts: Vec<String> = [likes.map(|n| format!("{} likes", short(n))), downloads.map(|n| format!("{} downloads", short(n)))]
        .into_iter()
        .flatten()
        .collect();
    (!parts.is_empty()).then(|| parts.join(" \u{b7} "))
}

fn search_item(v: &Value) -> Option<SearchItem> {
    Some(SearchItem {
        id: v.get("id").and_then(Value::as_str)?.to_string(),
        site: text(v, "site").unwrap_or("").to_string(),
        title: v.get("title").and_then(Value::as_str)?.to_string(),
        url: text(v, "url").unwrap_or("").to_string(),
        summary: text(v, "summary").map(str::to_string),
        designer: text(v, "designer").map(str::to_string),
        figures: figures(v.get("likes").and_then(Value::as_i64), v.get("downloads").and_then(Value::as_i64)),
        reason: text(v, "reason").map(str::to_string),
        direction: text(v, "direction").map(str::to_string),
        time_note: text(v, "time_note").map(str::to_string),
    })
}

fn items(raw: &Value) -> Vec<SearchItem> {
    raw.get("picks").and_then(Value::as_array).map(|a| a.iter().filter_map(search_item).collect()).unwrap_or_default()
}

/// What AI search came back with, and ONLY what it was.
///
/// * `spread`: the AI chose these (`curated` true with picks). The only outcome labelled "AI picked these".
/// * `keyword`: the AI did not choose; the hub searched its own index by keyword. Never labelled as chosen.
/// * `nothing`: the AI chose nothing and there is no keyword list. The phone opens both sites in a browser here; the Mac
///   cannot, and says so (`NO_SITE_BROWSER`).
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum SearchView {
    #[serde(rename_all = "camelCase")]
    Spread { description: String, overview: String, question: String, items: Vec<SearchItem>, index_note: Option<String> },
    #[serde(rename_all = "camelCase")]
    Keyword { notice: String, items: Vec<SearchItem> },
    #[serde(rename_all = "camelCase")]
    Nothing { reason: String, note: String },
}

/// `AISearchSheet.siteList`.
fn site_list(raw: &[String]) -> String {
    let name = |s: &str| match s {
        "makerworld" => "MakerWorld".to_string(),
        "printables" => "Printables".to_string(),
        "thingiverse" => "Thingiverse".to_string(),
        "myminifactory" => "MyMiniFactory".to_string(),
        other => other.to_string(),
    };
    let names: Vec<String> = raw.iter().map(|s| name(s)).collect();
    match names.len() {
        0 => String::new(),
        1 => names[0].clone(),
        n => format!("{} and {}", names[..n - 1].join(", "), names[n - 1]),
    }
}

/// `AISearchSheet.keywordNotice`: says the AI did not choose and why, that nobody picked these, which words were searched,
/// and which sites the index really holds, so it never implies a site was searched that was not.
pub fn keyword_notice(reason: &str, terms: &[String], found: usize, searched: &[String]) -> String {
    let words = terms.join(", ");
    let mut s = format!("AI search could not choose a shortlist. {reason}");
    if found == 0 {
        s += &if terms.is_empty() {
            " There were no search words in that to look up in the index on your Mac.".to_string()
        } else {
            format!(" I looked in the index on your Mac for {words} and found nothing.")
        };
    } else {
        s += &format!(" These are plain keyword matches for {words} from the index on your Mac, not an AI shortlist.");
    }
    if searched.is_empty() {
        return s;
    }
    let held = site_list(searched);
    let missing: Vec<String> = ["makerworld", "printables"].iter().filter(|k| !searched.iter().any(|s| s == *k)).map(|k| k.to_string()).collect();
    if missing.is_empty() {
        s += &format!(" The index covers {held}.");
    } else {
        s += &format!(" The index only covers {held} so far, so {} was not searched.", site_list(&missing));
    }
    s
}

fn strings(raw: &Value, key: &str) -> Vec<String> {
    raw.get(key).and_then(Value::as_array).map(|a| a.iter().filter_map(|s| s.as_str().map(str::to_string)).collect()).unwrap_or_default()
}

/// Stage 1, as `AISearchModel.run` decides it.
pub fn search_view(raw: &Value, description: &str) -> SearchView {
    let curated = raw.get("curated").and_then(Value::as_bool).unwrap_or(false);
    let keyword = raw.get("keyword").and_then(Value::as_bool).unwrap_or(false);
    let reason = text(raw, "reason").unwrap_or(SEARCH_NO_CHOICE).to_string();
    let picks = items(raw);
    if !curated && keyword {
        let terms = strings(raw, "terms");
        return SearchView::Keyword { notice: keyword_notice(&reason, &terms, picks.len(), &strings(raw, "searched")), items: picks };
    }
    if !curated || picks.is_empty() {
        return SearchView::Nothing { reason, note: NO_SITE_BROWSER.to_string() };
    }
    SearchView::Spread {
        description: description.to_string(),
        overview: text(raw, "overview").unwrap_or("").to_string(),
        question: text(raw, "question").unwrap_or("").to_string(),
        items: picks,
        index_note: raw
            .get("index")
            .and_then(|i| i.get("items"))
            .and_then(Value::as_i64)
            .map(|n| format!("Chosen from {n} models in the index on your Mac.")),
    }
}

/// Stage 2: a tight set close to the one chosen, or the reason there is none (shown under the first list, which stays).
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum SimilarView {
    #[serde(rename_all = "camelCase")]
    Close { overview: String, items: Vec<SearchItem> },
    #[serde(rename_all = "camelCase")]
    Problem { reason: String },
}

pub fn similar_view(raw: &Value) -> SimilarView {
    let curated = raw.get("curated").and_then(Value::as_bool).unwrap_or(false);
    let picks = items(raw);
    if !curated || picks.is_empty() {
        return SimilarView::Problem { reason: text(raw, "reason").unwrap_or(SIMILAR_NO_CHOICE).to_string() };
    }
    SimilarView::Close { overview: text(raw, "overview").unwrap_or("").to_string(), items: picks }
}

/// Only an ordinary web link may be handed to the operating system. The address comes from the hub's search index, and
/// `open` on anything else (a `file:` path, an app's own scheme) would do something that is not "show me this model".
pub fn openable_link(url: &str) -> Option<&str> {
    let u = url.trim();
    let rest = u.strip_prefix("https://").or_else(|| u.strip_prefix("http://"))?;
    let host_ok = rest.chars().next().is_some_and(|c| c.is_ascii_alphanumeric());
    let clean = !u.chars().any(|c| c.is_whitespace() || c.is_control());
    (host_ok && clean).then_some(u)
}

#[cfg(test)]
mod tests;
