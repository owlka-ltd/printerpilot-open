//! SEVERAL AI-WRITTEN DESIGNS TO CHOOSE FROM, on the Mac: the twin of the phone's `CadDesignOptionsView.swift`
//! (`CadDesignOptionsModel`), through the same four hub routes.
//!
//! | Step | Route |
//! | --- | --- |
//! | ask for designs | `POST /v1/ask/design/options` |
//! | each option's picture | `GET /v1/ask/design/options/{id}/{n}/model` (the STL that was built and checked) |
//! | choose one | `POST /v1/ask/design/options/{id}/choose` |
//! | none of them / leaving | `POST /v1/ask/design/options/{id}/discard` |
//!
//! THE RULES THIS FILE KEEPS (all read off the phone's screen and model, not off a description of them):
//!
//! * **Rust decides, the window draws.** Every sentence, the size line of each card, the body of every request and which
//!   option numbers can be chosen are here. `DesignOptions.tsx` draws and calls `api.ts`.
//! * **Nothing is a design until one is chosen.** A set that has ARRIVED and is held here is thrown away (one discard
//!   request) when the customer asks again, says "none of these", or leaves. Leaving WHILE the ask is still running
//!   discards nothing at that moment, because nothing is held yet. When that ask finishes, its set is still stored here
//!   (`state.options.offered`), and a new ask is refused with ALREADY_ASKING until it has, so the next ask or "none of
//!   these" is what throws that late set away.
//! * **Exactly one ask and exactly one choose at a time.** `Session` holds the flags, so a double click, or two windows,
//!   cannot send two requests. The phone disables its buttons for the same reason; the guard here is the one that holds.
//! * **The hub's sentence is shown as it wrote it.** A refusal reaches the screen as `HubError::Refused` text: reason, fix
//!   and the rejected lines. The only sentence written here for an error is the phone's own, for a hub too old to have the
//!   route.
//! * **THE DESKTOP NEVER ASKS FOR AN AI KEY.** The AI is the customer's own subscription on the hub's Mac. When none is set
//!   up, the screen shows the hub's own note (`assistant::CapabilitiesView::ai_note`), exactly as "Describe it" does.
//! * **Waits match what the phone SENDS.** The ask waits `ASK_WAIT` (3000 s, `AskTimeouts.designOptions`: 144 to 294 s were measured).
//!   Everything else waits the 900 s floor every phone request is clamped to (no timeout under 15 minutes). The phone's own literal
//!   for a picture is 90 s; the floor is used here instead, so a slow Mac is not reported as a missing picture.
//!
//! WHERE A CHOSEN DESIGN OPENS. The hub stores every design this route makes as `{ops: [], generated: {script}}`: a
//! program the AI wrote, with no steps to edit one at a time. The Mac opens it in the workbench (which shows its model,
//! checks, slice and save) and says why the step list is empty (`NO_STEPS_NOTE`) rather than leaving what looks like a lost
//! design. A design with steps opens with no note.
//!
//! Differences from the phone, kept deliberately small: the phone opens a step-less design on its own result screen, the
//! Mac on the workbench (the Mac has one place a design opens); the phone draws a picture with its own thumbnail renderer,
//! the Mac with the app's 3D stage (`shapeThumbs.ts`), from a mesh Rust has read and framed.

use serde::Serialize;
use serde_json::{json, Value};
use std::time::Duration;

/// `AskTimeouts.designOptions` on the phone: three to five designs, each built and checked, with a replacement round.
pub const ASK_WAIT: Duration = Duration::from_secs(3000);
/// Choosing, a picture and the discard: the 900 s floor the phone clamps every request to.
pub const QUICK_WAIT: Duration = crate::assistant::FLOOR_WAIT;

// ------------------------------------------------------------------------------------- words (copied from the phone)

pub const TITLE: &str = "A few designs to choose from";
pub const INTRO: &str = "Describe the part. Your Mac writes several different designs, builds each one and checks it will print. Pick the one closest to what you want.";
pub const PLACEHOLDER: &str = "A desk tidy for pens and sticky notes";
pub const EXAMPLES: [&str; 3] = ["A stand for my phone", "A hook for a broom handle", "A box for SD cards"];
pub const ASK_LABEL: &str = "Show me designs";
pub const ASKING_LABEL: &str = "Designing\u{2026}";
/// `AskViews`, on the Describe-it screen: the second button, under "Make it".
pub const DOOR_LABEL: &str = "Show me a few to choose from";
/// Measured 144 to 294 seconds for a real brief, so "a minute" would be untrue (the phone says the same).
pub const WORKING: &str = "Your Mac is writing several designs, building each one and checking it will print. This takes a few minutes; you can leave this screen open.";
pub const REFUSED_TITLE: &str = "No designs this time";
/// When none got through and the hub did not say why.
pub const REFUSED_NO_REASON: &str = "None of the designs got through the checks, and the hub did not say why. Nothing was made.";
/// `CadDesignOptionsModel.ask`, on a 404.
pub const UNAVAILABLE: &str = "Your Mac needs a PrinterPilot update to offer several designs. You can still describe one, or start from a shape.";
pub const DIFFERENT_LABEL: &str = "What should be different? (optional)";
pub const DIFFERENT_PLACEHOLDER: &str = "Taller, with a slot for a phone";
pub const NONE_LABEL: &str = "None of these";
pub const CHOOSE_LABEL: &str = "Start from this one";
pub const CHOOSING_LABEL: &str = "Starting\u{2026}";
pub const PICTURE_FAILED: &str = "The picture could not be drawn.";
/// `CadDesignOptionsModel.noStepsNote`.
pub const NO_STEPS_NOTE: &str = "The AI wrote this design as a program, so it has no steps to change one at a time. It is saved in your designs: slice it, save a file, or ask for a change in your own words.";
// Desktop-only sentences: a second click while one is on its way, and a set that is no longer on offer.
pub const ALREADY_ASKING: &str = "Your Mac is already writing designs for you. Wait for them to arrive.";
pub const ALREADY_STARTING: &str = "Already starting a design from one of these. Wait for it to open.";
pub const SET_GONE: &str = "Those designs are no longer on offer. Ask again to see a new set.";
pub const NO_SUCH_OPTION: &str = "That design is not one of the ones on offer.";
pub const NEEDS_WORDS: &str = "Say what you want made.";
pub const STARTED_NO_DESIGN: &str = "The hub started a design but did not say which one. Look in your designs before trying again.";

/// Every sentence of the screen, so the window holds none.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Words {
    pub title: &'static str,
    pub intro: &'static str,
    pub placeholder: &'static str,
    pub examples: Vec<&'static str>,
    pub ask_label: &'static str,
    pub asking_label: &'static str,
    pub door_label: &'static str,
    pub working: &'static str,
    pub refused_title: &'static str,
    pub different_label: &'static str,
    pub different_placeholder: &'static str,
    pub none_label: &'static str,
    pub choose_label: &'static str,
    pub choosing_label: &'static str,
    pub picture_failed: &'static str,
    pub no_steps_note: &'static str,
}

pub fn words() -> Words {
    Words {
        title: TITLE,
        intro: INTRO,
        placeholder: PLACEHOLDER,
        examples: EXAMPLES.to_vec(),
        ask_label: ASK_LABEL,
        asking_label: ASKING_LABEL,
        door_label: DOOR_LABEL,
        working: WORKING,
        refused_title: REFUSED_TITLE,
        different_label: DIFFERENT_LABEL,
        different_placeholder: DIFFERENT_PLACEHOLDER,
        none_label: NONE_LABEL,
        choose_label: CHOOSE_LABEL,
        choosing_label: CHOOSING_LABEL,
        picture_failed: PICTURE_FAILED,
        no_steps_note: NO_STEPS_NOTE,
    }
}

// ------------------------------------------------------------------------------------- request bodies

/// `POST /v1/ask/design/options`: `{"request"}` and, only when something was said, `"answers"` (what to do differently).
/// `printer`: the one chosen to check the options against (with several printers the hub keeps nothing it could not check
/// against a bed). No `count`: the hub picks it.
pub fn ask_body(request: &str, answers: &str, printer: Option<&str>) -> Value {
    let mut b = json!({ "request": request.trim() });
    if let Some(p) = printer.map(str::trim).filter(|p| !p.is_empty()) {
        b["printer"] = json!(p);
    }
    let a = answers.trim();
    if !a.is_empty() {
        b["answers"] = json!(a);
    }
    b
}

/// `POST /v1/ask/design/options/{id}/choose`: `{"option": n}` and nothing else.
pub fn choose_body(n: u32) -> Value {
    json!({ "option": n })
}

// ------------------------------------------------------------------------------------- views

/// One offered design: its title, the hub's measurement of the part that was checked, and its words.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct OptionCard {
    pub n: u32,
    pub title: String,
    /// "60 \u{d7} 40 \u{d7} 6 mm", off the built part, when the hub gave three sizes (`CadDesignOption.sizeText`).
    pub size: Option<String>,
    pub approach: Option<String>,
    pub summary: Option<String>,
}

/// What came back from asking. `offered` false means none got through, and `message` says why in the hub's words (or the
/// phone's own sentence when the hub gave none).
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct OptionsView {
    pub offered: bool,
    pub message: String,
    pub option_set: Option<String>,
    pub options: Vec<OptionCard>,
    pub notes: Vec<String>,
    /// The AI's own questions about the brief, and the hub's two closing sentences.
    pub questions: Vec<String>,
    pub question: Option<String>,
    pub otherwise: Option<String>,
}

fn text(v: &Value, key: &str) -> Option<String> {
    v.get(key).and_then(Value::as_str).filter(|s| !s.is_empty()).map(str::to_string)
}

fn strings(v: Option<&Value>) -> Vec<String> {
    v.and_then(Value::as_array).map(|a| a.iter().filter_map(|s| s.as_str().map(str::to_string)).collect()).unwrap_or_default()
}

/// `CadDesignOption.sizeText`: three sizes to one decimal, `g`-formatted, joined with a times sign.
pub fn size_text(dims: Option<&Value>) -> Option<String> {
    let a = dims?.as_array().filter(|a| a.len() == 3)?;
    let parts: Option<Vec<String>> = a.iter().map(|v| v.as_f64().map(|x| crate::assistant::g((x * 10.0).round() / 10.0))).collect();
    Some(format!("{} mm", parts?.join(" \u{d7} ")))
}

fn card(o: &Value) -> Option<OptionCard> {
    let n = o.get("n").and_then(Value::as_u64)? as u32;
    Some(OptionCard {
        n,
        title: o.get("title").and_then(Value::as_str)?.to_string(),
        size: size_text(o.get("dimensions_mm")),
        approach: text(o, "approach"),
        summary: text(o, "summary"),
    })
}

/// `CadDesignOptionsModel.ask`: offered only with a set id AND at least one option the app can read.
pub fn options_view(raw: &Value) -> OptionsView {
    let message = raw.get("message").and_then(Value::as_str).unwrap_or("").to_string();
    let set = text(raw, "option_set");
    let options: Vec<OptionCard> = raw.get("options").and_then(Value::as_array).map(|a| a.iter().filter_map(card).collect()).unwrap_or_default();
    let ai = raw.get("ai");
    match set {
        Some(set) if !options.is_empty() => OptionsView {
            offered: true,
            message,
            option_set: Some(set),
            options,
            notes: strings(raw.get("notes")),
            questions: strings(ai.and_then(|a| a.get("questions"))),
            question: ai.and_then(|a| text(a, "question")),
            otherwise: ai.and_then(|a| text(a, "otherwise")),
        },
        _ => OptionsView {
            offered: false,
            message: if message.is_empty() { REFUSED_NO_REASON.to_string() } else { message },
            option_set: None,
            options: Vec::new(),
            notes: Vec::new(),
            questions: Vec::new(),
            question: None,
            otherwise: None,
        },
    }
}

/// The design the choice made, and where it opens.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ChosenView {
    pub design: String,
    pub name: String,
    /// The hub's sentence ("Started from option 2: Upright tower.").
    pub message: String,
    /// True when the design is made of steps (`opensInStepList` on the phone). False: it is a program the AI wrote.
    pub has_steps: bool,
    /// Said on top of the workbench when there are no steps, so the empty list does not look like a lost design.
    pub note: Option<String>,
}

pub fn chosen_view(raw: &Value) -> Result<ChosenView, String> {
    // `CadRevision` needs the design, the revision and the name; without them the phone's decode fails.
    let design = text(raw, "design").ok_or_else(|| STARTED_NO_DESIGN.to_string())?;
    raw.get("revision").and_then(Value::as_str).ok_or_else(|| STARTED_NO_DESIGN.to_string())?;
    let name = text(raw, "name").ok_or_else(|| STARTED_NO_DESIGN.to_string())?;
    let has_steps = raw.get("part").and_then(|p| p.get("ops")).and_then(Value::as_array).map(|o| !o.is_empty()).unwrap_or(false);
    Ok(ChosenView {
        design,
        message: text(raw, "message").unwrap_or_else(|| format!("Started from: {name}.")),
        name,
        has_steps,
        note: (!has_steps).then(|| NO_STEPS_NOTE.to_string()),
    })
}

// ------------------------------------------------------------------------------------- what is held

/// The set on offer and the two things that must never happen twice. The window holds none of it: what it may choose,
/// draw or throw away is what this says.
#[derive(Debug, Default)]
pub struct Session {
    pub offered: Option<(String, Vec<u32>)>,
    pub asking: bool,
    pub choosing: bool,
}

impl Session {
    /// Is this set on offer now, and is this number one of its options?
    pub fn holds(&self, set: &str, n: Option<u32>) -> bool {
        self.offered.as_ref().is_some_and(|(s, ns)| s == set && n.map_or(true, |n| ns.contains(&n)))
    }
}

#[cfg(test)]
mod tests;
