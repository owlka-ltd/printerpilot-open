//! "ASK FOR A CHANGE" and "WHAT YOUR CHANGES DID" on the slice screen, in words and bodies.
//!
//! A port of the phone's `SliceFlowModel` ask/apply/undo (`SliceAskSheet`, `SliceAskedCard`, `SliceHeldCard` in
//! `SliceSheet.swift`), `SlicerWire.askAnswer` / `.plan` (`HubModelsSlicer.swift`) and the plan card in
//! `SliceResultViews.swift`. The customer types what he wants; the hub's assistant proposes setting changes; the hub
//! checks every one against Orca's settings list; and what it applied lands in the same "only what I changed" list as
//! changes made by hand, with an undo. Every sentence, every request body and every rule about what is kept is decided
//! HERE; `SliceAsk.tsx` and `SlicePlan.tsx` draw.
//!
//! THE RULES THIS FILE KEEPS:
//!
//! * **The ask is its own click and says that it slices.** The hub's `POST /v1/ask/slice` STARTS ONE SLICE with the
//!   changes it applied (that is how the phone behaves, and what the hub does: there is no "propose only" mode). So the
//!   ask is never made on load, on a timer or as a side effect of choosing: it is made from the Ask button's click and
//!   the sheet's own words say it "slices again so you can see what it did". Nothing else on this screen asks.
//! * **The assistant is the hub's.** It uses the subscription the hub is signed in to. This app holds no key, sends no
//!   key and never calls a model; when the hub has no AI it says so in its own words and those are shown.
//! * **Nothing is applied silently, and nothing sensitive is applied without a yes.** What the hub applied is listed with
//!   a sentence each. A change the hub HELD (a script of commands the printer runs) is shown as NOT applied, with the exact
//!   lines, and one click applies exactly that value: the hub's own `confirm` pair goes back unchanged and the hub
//!   refuses a value that was not the one confirmed. "Leave it out" keeps it on screen as left out.
//! * **Undo puts back what was there**, setting by setting, from a snapshot taken the first time the assistant touched
//!   each one (a second ask must not make the undo go back to the first ask's result), and the presets too.
//! * **The plan card is the hub's numbers.** Time and filament deltas come straight from the plan; a value Orca did not
//!   give is not drawn. When the hub has no plan (404: the job changed no settings, or the plan could not be built) the
//!   screen says so in the hub's words and carries on.
//! * No brim is added by anything here; a setting is only ever sent because the hub's assistant proposed it and the hub
//!   applied it, or the customer typed it.
//!
//! THREAT MODEL: ACCIDENTS (an ask that slices without a click, a change applied with no way back, a held script applied
//! unseen, a plan that claims a figure Orca did not give). Not a hub that lies, and not a customer who wants to defeat
//! the checks: the hub validates every proposal and every confirmation and its refusal is quoted.

use std::collections::BTreeMap;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use crate::hub::{self, HubError};
use crate::jobs::duration;
use crate::slice_plate::{self, PlateInput};
use crate::slicer_settings::{self, Catalog, Edits, Req, Val};
use crate::slicing::{self, Changed, Picks};
use crate::{with_hub, AppState};

/// The phone waits 1,200 s for an ask (`AskTimeouts.askSlice`): a model call, then two slices behind any other job.
pub const WAIT: Duration = Duration::from_secs(1200);

pub const ASK_TITLE: &str = "Ask for a change";
pub const ASK_ROW_TEXT: &str = "Say what you want, like \u{201C}make it stronger\u{201D}. It changes the settings for you and shows you what it did.";
pub const ASK_SHEET_TEXT: &str = "Your Mac proposes changes to any setting on the All settings screen, or a different profile or filament for your printer, then slices again so you can see what it did. You can undo all of it.";
pub const ASK_PLACEHOLDER: &str = "Make it stronger";
pub const ASK_EXAMPLES: [&str; 4] = ["Make it stronger", "Use less filament", "Print it faster", "Make the surface smoother"];
pub const ASK_WORKING: &str = "Asking your Mac\u{2026}";
pub const ASK_BUTTON: &str = "Ask";
pub const SAY_SOMETHING: &str = "Say what you want changed.";
pub const NO_ASK: &str = "This hub can't take an ask yet. Update the PrinterPilot hub on your Mac.";
pub const CANT_SLICE: &str = "This hub can't slice yet. Update the PrinterPilot hub on your Mac.";
pub const HEADER: &str = "WHAT THE ASSISTANT DID";
pub const NOTHING_YET: &str = "Nothing has been changed yet.";
pub const UNDO_LABEL: &str = "Undo what the assistant changed";
pub const HELD_HEADER: &str = "NOT APPLIED. NEEDS YOUR YES";
pub const APPLY_LABEL: &str = "Apply this change and slice again";
pub const LEAVE_LABEL: &str = "Leave it out";
pub const NO_LONGER_HELD: &str = "That change is not waiting for a yes any more.";
pub const PUT_BACK: &str = "Put back.";
pub const PUT_BACK_AFTER_SLICE: &str =
    "Put back. The slice on screen still has the assistant's changes; slice again to see it as it was.";

pub const PLAN_TITLE: &str = "What your changes did";
pub const PLAN_NO_DELTA: &str = "No change to print time or filament.";
/// The hub's sentence for a job that changed nothing (`server.slicer_plan`). It is the expected answer for such a job, not
/// a failure, so it is said plainly rather than as "couldn't show".
pub const HUB_NO_CHANGES: &str = "This job changed no settings, so there is nothing to compare.";
pub const PLAN_NO_CHANGES: &str = "This slice changed no settings, so there is nothing to compare.";
pub const PLAN_NO_ROUTE: &str = "This hub can't show what changes did yet. Update the PrinterPilot hub on your Mac.";

/// The words of the Ask row and its box, so the screen writes none.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AskWords {
    pub title: String,
    pub row_text: String,
    pub sheet_text: String,
    pub placeholder: String,
    pub examples: Vec<String>,
    pub working: String,
    pub button: String,
}

pub fn words() -> AskWords {
    AskWords {
        title: ASK_TITLE.to_string(),
        row_text: ASK_ROW_TEXT.to_string(),
        sheet_text: ASK_SHEET_TEXT.to_string(),
        placeholder: ASK_PLACEHOLDER.to_string(),
        examples: ASK_EXAMPLES.iter().map(|e| e.to_string()).collect(),
        working: ASK_WORKING.to_string(),
        button: ASK_BUTTON.to_string(),
    }
}

// ------------------------------------------------------------------------------------- what the screen holds

#[derive(Debug, Clone, PartialEq, Default, Deserialize, Serialize)]
#[serde(rename_all = "camelCase", default)]
pub struct ScriptDiff {
    pub added: Vec<String>,
    pub removed: Vec<String>,
}

/// A change the hub applied. Listed in the order the hub returned it, which is the order of what matters; never re-sorted.
#[derive(Debug, Clone, Default, Deserialize, Serialize)]
#[serde(rename_all = "camelCase", default)]
pub struct AskedChange {
    pub key: String,
    pub label: String,
    /// "Infill density: 15% to 40%. A denser inside makes it stronger", written by the hub.
    pub sentence: String,
    /// A different printer profile, print profile or filament rather than a setting.
    pub is_preset: bool,
    pub diff: Option<ScriptDiff>,
}

/// A change the assistant wanted that the hub did NOT apply, because it needs the customer's yes.
#[derive(Debug, Clone, Default, Deserialize, Serialize)]
#[serde(rename_all = "camelCase", default)]
pub struct HeldChange {
    pub key: String,
    pub label: String,
    pub sentence: String,
    pub why: String,
    pub gate_reason: String,
    pub diff: Option<ScriptDiff>,
    /// The value to apply, as text. Sent back as the proposal.
    pub value: String,
    /// The value the hub asks to have confirmed, as text. Sent back as `confirmed`, exactly as given.
    pub confirm_value: String,
    // The words, so the screen writes none.
    pub header: String,
    pub why_line: Option<String>,
    pub apply_label: String,
    pub leave_label: String,
}

#[derive(Debug, Clone, Default, Deserialize, Serialize)]
#[serde(rename_all = "camelCase", default)]
pub struct Refused {
    pub key: String,
    pub reason: String,
}

/// What each setting the assistant touched was BEFORE it did: the customer's own change, or None for "nothing".
pub type Snapshot = BTreeMap<String, Option<Vec<String>>>;

/// What the assistant did, kept on screen until the customer undoes it or starts over. The screen holds it and hands it
/// back with every call; Rust owns its meaning.
#[derive(Debug, Clone, Default, Deserialize, Serialize)]
#[serde(rename_all = "camelCase", default)]
pub struct AskState {
    pub request: String,
    pub message: String,
    pub applied: Vec<AskedChange>,
    pub held: Vec<HeldChange>,
    /// "Machine start G-code: ..." the customer chose not to apply.
    pub left_out: Vec<String>,
    pub refused: Vec<Refused>,
    pub snapshot: Snapshot,
    pub presets_before: Option<Picks>,
    pub edits_before_presets: Option<Edits>,
    // The words, so the screen writes none.
    pub header: String,
    pub request_line: String,
    /// Said when nothing was applied.
    pub empty_text: Option<String>,
    pub refused_lines: Vec<String>,
    pub left_out_lines: Vec<String>,
    pub undo_label: Option<String>,
}

fn speak(st: &mut AskState) {
    st.header = HEADER.to_string();
    st.request_line = format!("You asked: \u{201C}{}\u{201D}", st.request);
    st.empty_text = st.applied.is_empty().then(|| if st.held.is_empty() { st.message.clone() } else { NOTHING_YET.to_string() });
    st.refused_lines = st
        .refused
        .iter()
        .map(|r| format!("Not changed: {}{}", if r.key.is_empty() { String::new() } else { format!("{}. ", r.key) }, r.reason))
        .collect();
    st.left_out_lines = st.left_out.iter().map(|l| format!("You left this out: {l}")).collect();
    st.undo_label = (!st.applied.is_empty()).then(|| UNDO_LABEL.to_string());
}

// ------------------------------------------------------------------------------------- the hub's answer

fn text_of(v: &Value) -> String {
    Val::from_json(v).map(|v| v.items.join(", ")).unwrap_or_default()
}

fn diff_of(d: &Value) -> Option<ScriptDiff> {
    let o = d.as_object()?;
    let lines = |k: &str| o.get(k).and_then(Value::as_array).map(|a| a.iter().filter_map(|l| l.as_str().map(str::to_string)).collect()).unwrap_or_default();
    Some(ScriptDiff { added: lines("added"), removed: lines("removed") })
}

/// What `POST /v1/ask/slice` said, read the way the phone reads it (`SlicerWire.askAnswer`).
struct Answer {
    message: String,
    /// (the change as shown, the value it set as the hub gave it)
    changes: Vec<(AskedChange, Value)>,
    held: Vec<HeldChange>,
    refused: Vec<Refused>,
    /// "machine" | "process" | "filament" -> the preset the assistant switched to.
    presets: BTreeMap<String, String>,
}

fn read_answer(v: &Value) -> Answer {
    let ai = &v["ai"];
    let changes = v["changes"]
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(|c| {
                    let key = c["key"].as_str()?;
                    if c["to"].is_null() {
                        return None;
                    }
                    Some((
                        AskedChange {
                            key: key.to_string(),
                            label: c["label"].as_str().unwrap_or(key).to_string(),
                            sentence: c["sentence"].as_str().unwrap_or_default().to_string(),
                            is_preset: c["kind"].as_str() == Some("preset"),
                            diff: diff_of(&c["diff"]),
                        },
                        c["to"].clone(),
                    ))
                })
                .collect()
        })
        .unwrap_or_default();
    let held = ai["needs_confirmation"]
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(|h| {
                    let key = h["key"].as_str()?;
                    h["gate"].as_object()?;
                    h["confirm"]["key"].as_str()?;
                    if h["confirm"].get("value").is_none() {
                        return None;
                    }
                    let why = h["why"].as_str().unwrap_or_default().to_string();
                    let edit_value = if h["edit"]["value"].is_null() { &h["confirm"]["value"] } else { &h["edit"]["value"] };
                    Some(HeldChange {
                        key: key.to_string(),
                        label: h["label"].as_str().unwrap_or(key).to_string(),
                        sentence: h["sentence"].as_str().unwrap_or_default().to_string(),
                        gate_reason: h["gate"]["reason"].as_str().unwrap_or_default().to_string(),
                        diff: diff_of(&h["diff"]),
                        value: text_of(edit_value),
                        confirm_value: text_of(&h["confirm"]["value"]),
                        header: HELD_HEADER.to_string(),
                        why_line: (!why.is_empty()).then(|| format!("Why it wanted this: {why}")),
                        why,
                        apply_label: APPLY_LABEL.to_string(),
                        leave_label: LEAVE_LABEL.to_string(),
                    })
                })
                .collect()
        })
        .unwrap_or_default();
    let refused = ai["refused_edits"]
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(|r| {
                    let reason = r["reason"].as_str()?;
                    let key = r["label"].as_str().or_else(|| r["key"].as_str()).unwrap_or_default();
                    Some(Refused { key: key.to_string(), reason: reason.to_string() })
                })
                .collect()
        })
        .unwrap_or_default();
    let presets = ai["presets"]
        .as_object()
        .map(|o| o.iter().filter_map(|(k, v)| v.as_str().map(|n| (k.clone(), n.to_string()))).collect())
        .unwrap_or_default();
    Answer { message: v["message"].as_str().unwrap_or_default().to_string(), changes, held, refused, presets }
}

// ------------------------------------------------------------------------------------- the rules

/// What the screen gets back from an ask or an applied change.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AskDone {
    pub asked: AskState,
    /// The customer's changes, with the assistant's put into them.
    pub edits: Edits,
    /// Set when the assistant switched a profile or filament: choose these on the setup screen.
    pub picks: Option<Picks>,
    /// Set when a slice began: the screen goes to it.
    pub started: Option<slicing::Started>,
}

fn keep(st: &mut AskState, edits: &mut Edits, cat: Option<&Catalog>, key: &str, items: Vec<String>) {
    st.snapshot.entry(key.to_string()).or_insert_with(|| edits.get(key).cloned());
    match slicer_settings::adopt_value(cat, key, items) {
        Some(n) => {
            edits.insert(key.to_string(), n);
        }
        None => {
            edits.remove(key);
        }
    }
}

/// Fold the hub's answer into what the screen holds. Pure.
pub fn absorb(prev: Option<&AskState>, edits: &Edits, now: &Picks, cat: Option<&Catalog>, said: &str, answer: &Value) -> (AskState, Edits, Option<Picks>) {
    let a = read_answer(answer);
    let mut st = prev.cloned().unwrap_or_default();
    let mut edits = edits.clone();
    // A preset switch drops every one of the customer's own changes the new preset no longer needs, so undo has to give
    // them back: keep what he had before the first switch.
    if !a.presets.is_empty() && st.presets_before.is_none() {
        st.presets_before = Some(Picks { changed: None, ..now.clone() });
        st.edits_before_presets = Some(edits.clone());
    }
    let picks = (!a.presets.is_empty()).then(|| Picks {
        machine: a.presets.get("machine").cloned().or_else(|| now.machine.clone()),
        process: a.presets.get("process").cloned().or_else(|| now.process.clone()),
        filament: a.presets.get("filament").cloned().or_else(|| now.filament.clone()),
        // Never "a new machine moves the profile": the hub sliced with exactly this trio.
        changed: Some(Changed::Process),
    });
    for (c, to) in &a.changes {
        if c.is_preset {
            continue;
        }
        let items = Val::from_json(to).map(|v| v.items).unwrap_or_default();
        keep(&mut st, &mut edits, cat, &c.key, items);
    }
    let new_keys: Vec<&str> = a.changes.iter().map(|(c, _)| c.key.as_str()).collect();
    let kept: Vec<AskedChange> = st.applied.iter().filter(|old| !new_keys.contains(&old.key.as_str())).cloned().collect();
    let held_keys: Vec<String> = a.held.iter().map(|h| h.key.clone()).collect();
    let older_held: Vec<HeldChange> =
        st.held.iter().filter(|old| !held_keys.contains(&old.key) && !new_keys.contains(&old.key.as_str())).cloned().collect();
    st.applied = kept.into_iter().chain(a.changes.iter().map(|(c, _)| c.clone())).collect();
    st.held = a.held.into_iter().chain(older_held).collect();
    st.refused = a.refused;
    st.request = said.to_string();
    st.message = a.message;
    speak(&mut st);
    (st, edits, picks)
}

/// The one tap that applied a held change, after the hub took it: the change joins what the assistant applied, and the
/// value joins the customer's changes. Pure.
pub fn applied_held(prev: &AskState, edits: &Edits, cat: Option<&Catalog>, key: &str) -> Option<(AskState, Edits)> {
    let h = prev.held.iter().find(|h| h.key == key)?.clone();
    let mut st = prev.clone();
    let mut edits = edits.clone();
    keep(&mut st, &mut edits, cat, &h.key, vec![h.value.clone()]);
    st.held.retain(|x| x.key != key);
    st.applied.retain(|x| x.key != key);
    st.applied.push(AskedChange { key: h.key, label: h.label, sentence: h.sentence, is_preset: false, diff: h.diff });
    speak(&mut st);
    Some((st, edits))
}

/// Declining a held change. It stays on screen as "left out", so it never just disappears.
pub fn leave_out(prev: &AskState, key: &str) -> AskState {
    let mut st = prev.clone();
    if let Some(h) = st.held.iter().find(|h| h.key == key).cloned() {
        st.held.retain(|x| x.key != key);
        // The hub's sentence usually opens with the setting's name already ("Machine start G-code: 2 line(s) added"); the
        // phone's line then says it twice. Said once here.
        st.left_out.push(if h.sentence.starts_with(&h.label) { h.sentence } else { format!("{}: {}", h.label, h.sentence) });
    }
    speak(&mut st);
    st
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Undone {
    pub edits: Edits,
    pub picks: Option<Picks>,
    /// Said after an undo, because the slice on screen (if there is one) no longer matches the settings.
    pub note: String,
}

/// Put every setting the assistant touched back to what it was, and the presets too. Nothing else changes. Pure.
pub fn undo(prev: &AskState, edits: &Edits, sliced: bool) -> Undone {
    let mut out = edits.clone();
    for (k, prior) in &prev.snapshot {
        match prior {
            Some(v) => {
                out.insert(k.clone(), v.clone());
            }
            None => {
                out.remove(k);
            }
        }
    }
    if let Some(saved) = &prev.edits_before_presets {
        for (k, v) in saved {
            out.insert(k.clone(), v.clone());
        }
    }
    let picks = prev.presets_before.clone().map(|p| Picks { changed: Some(Changed::Process), ..p });
    Undone { edits: out, picks, note: if sliced { PUT_BACK_AFTER_SLICE } else { PUT_BACK }.to_string() }
}

// ------------------------------------------------------------------------------------- the bodies

/// THE BODY OF `POST /v1/ask/slice`: the same slice body the Slice button sends (with the customer's own changes as
/// `overrides`, and the `plate` object when one was changed) plus `request`, what he said. Nothing else.
pub fn ask_body(slice_body: Value, text: &str) -> Value {
    let mut b = slice_body;
    b["request"] = json!(text.trim());
    b
}

/// THE BODY OF THE ONE TAP THAT APPLIES A HELD CHANGE: a slice carrying the change as a `proposal` and the hub's own
/// `confirm` pair back as `confirmed`. The hub refuses a proposal whose exact value was not confirmed, so this cannot
/// cover a different value.
pub fn apply_body(slice_body: Value, h: &HeldChange) -> Value {
    let mut b = slice_body;
    b["proposals"] = json!([{"key": h.key, "value": h.value, "why": h.why}]);
    b["confirmed"] = json!([{"key": h.key, "value": h.confirm_value}]);
    b
}

// ------------------------------------------------------------------------------------- the plan card

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PlanChange {
    pub key: String,
    pub label: String,
    pub from: String,
    pub to: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum PlanView {
    #[serde(rename_all = "camelCase")]
    Card {
        title: String,
        /// "Print time +10m · Filament -2.1 g", or that nothing changed in either.
        deltas: String,
        /// Orca-reported risks in the finished file, each in the hub's own sentence.
        risks: Vec<String>,
        /// "2 settings changed".
        changes_label: String,
        changes: Vec<PlanChange>,
    },
    /// No card, and why, in words. Not an error: the slice itself is fine.
    #[serde(rename_all = "camelCase")]
    Note { text: String },
}

/// "+10m", "-1h 5m": what the changes did, signed. None when it did not move.
pub fn signed_time(d: Option<f64>) -> Option<String> {
    let d = d.filter(|d| *d != 0.0)?;
    Some(format!("{}{}", if d > 0.0 { "+" } else { "-" }, duration(d.abs())))
}

/// "+2.1 g", "-0.4 g". None below a twentieth of a gram: that is rounding, not a change.
pub fn signed_grams(d: Option<f64>) -> Option<String> {
    let d = d.filter(|d| d.abs() >= 0.05)?;
    Some(format!("{d:+.1} g"))
}

/// The card, from `GET /v1/slicer/jobs/{id}/plan`'s body. `cat` gives the settings' names and value words when the
/// editor has built a catalog.
pub fn plan_card(answer: &Value, cat: Option<&Catalog>) -> Result<PlanView, String> {
    let p = &answer["plan"];
    if !p.is_object() {
        return Err("The plan had no card in it.".to_string());
    }
    let delta = |k: &str| p["deltas"][k]["delta"].as_f64();
    let parts: Vec<String> = [signed_time(delta("time_s")).map(|t| format!("Print time {t}")), signed_grams(delta("grams")).map(|g| format!("Filament {g}"))]
        .into_iter()
        .flatten()
        .collect();
    let risks = p["risks"]["candidate"]["flags"]
        .as_array()
        .map(|a| a.iter().filter_map(|f| f["message"].as_str().map(str::to_string)).collect())
        .unwrap_or_default();
    let changes: Vec<PlanChange> = p["changes"]
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(|c| {
                    let key = c["key"].as_str()?;
                    Some(PlanChange {
                        key: key.to_string(),
                        label: c["label"].as_str().map(str::to_string).or_else(|| slicer_settings::title_of(cat, key)).unwrap_or_else(|| key.to_string()),
                        from: slicer_settings::show_value(cat, key, &c["old"]),
                        to: slicer_settings::show_value(cat, key, &c["new"]),
                    })
                })
                .collect()
        })
        .unwrap_or_default();
    Ok(PlanView::Card {
        title: PLAN_TITLE.to_string(),
        deltas: if parts.is_empty() { PLAN_NO_DELTA.to_string() } else { parts.join(" \u{00B7} ") },
        risks,
        changes_label: format!("{} setting{} changed", changes.len(), if changes.len() == 1 { "" } else { "s" }),
        changes,
    })
}

/// The note for a plan the hub did not give. The hub's own sentence for "nothing changed" is said plainly; any other reason
/// follows the phone's "Couldn't show what your changes did: ...".
pub fn plan_note(why: &str) -> PlanView {
    let text = if why.trim() == HUB_NO_CHANGES {
        PLAN_NO_CHANGES.to_string()
    } else {
        format!("Couldn't show what your changes did: {why}")
    };
    PlanView::Note { text }
}

// ------------------------------------------------------------------------------------- the hub, called

fn started_of(state: &AppState, job: &Value, sent_plate: i64) -> Result<slicing::Started, String> {
    let job_id = slicing::job_id_of(job).ok_or_else(|| "The hub accepted the slice but did not say which job it is.".to_string())?;
    let view = slicer_settings::note_unapplied(state, job, slicing::job_view(job, "")?);
    Ok(slicing::Started { job_id, view, sent_plate })
}

fn now_picks(req: &Req) -> Picks {
    Picks { machine: Some(req.machine.clone()), process: Some(req.process.clone()), filament: Some(req.filament.clone()), changed: None }
}

/// ASK. Called from exactly one place, the Ask button's click. The hub's assistant proposes, the hub applies what passes its
/// checks and STARTS ONE SLICE with it; nothing is sent to a printer.
pub async fn ask_in(
    state: &AppState,
    model_path: &str,
    req: &Req,
    edits: &Edits,
    plate: Option<&PlateInput>,
    text: &str,
    prev: Option<&AskState>,
) -> Result<AskDone, String> {
    let said = text.trim().to_string();
    if said.is_empty() {
        return Err(SAY_SOMETHING.to_string());
    }
    let (cat, vendor) = slicer_settings::load(state, req, false).await?;
    let overrides = slicer_settings::checked_overrides(&cat, edits)?;
    let (plate_obj, sent_plate) = slice_plate::for_request(model_path, plate);
    let objects = crate::slice_objects::for_request(state, model_path, sent_plate)?;
    let paint = crate::slice_paint::for_request(state, model_path, sent_plate)?;
    // The colour mix chosen on this screen goes with the ask and the apply too: both START a slice, and a slice started
    // from here without it would quietly print one colour (round-1 gap). Same rule as the Slice button: this file and printer only.
    let mix = crate::slice_mix::for_request(state, model_path, &req.printer_id)?;
    let body = ask_body(
        crate::slice_mix::attach(
        crate::slice_paint::attach(
        crate::slice_objects::attach(
            slice_plate::attach(
                slicer_settings::slice_body(model_path, &req.printer_id, vendor.as_deref(), &req.machine, &req.process, &req.filament, &overrides),
                plate_obj,
            ),
            objects,
        ),
        paint,
        ),
        mix,
        ),
        &said,
    );
    let answer = with_hub(state, move |h| {
        let body = body.clone();
        async move {
            match h.patient(WAIT).ask_slice(body).await {
                Err(e) if hub::is_route_missing(&e) => Err(HubError::Other(NO_ASK.to_string())),
                other => other,
            }
        }
    })
    .await?;
    let (asked, edits, picks) = absorb(prev, edits, &now_picks(req), Some(&cat), &said, &answer);
    let started = match (answer["started"].as_bool().unwrap_or(false), answer.get("job")) {
        (true, Some(job)) if job.is_object() => Some(started_of(state, job, sent_plate)?),
        _ => None,
    };
    Ok(AskDone { asked, edits, picks, started })
}

/// APPLY A HELD CHANGE. Called from exactly one place, the Apply button's click. It is a slice (the hub has no other way to
/// take a confirmed proposal) carrying that one change and the customer's yes.
pub async fn apply_in(
    state: &AppState,
    model_path: &str,
    req: &Req,
    edits: &Edits,
    plate: Option<&PlateInput>,
    prev: &AskState,
    key: &str,
) -> Result<AskDone, String> {
    let held = prev.held.iter().find(|h| h.key == key).cloned().ok_or_else(|| NO_LONGER_HELD.to_string())?;
    let (cat, vendor) = slicer_settings::load(state, req, false).await?;
    let overrides = slicer_settings::checked_overrides(&cat, edits)?;
    let (plate_obj, sent_plate) = slice_plate::for_request(model_path, plate);
    let objects = crate::slice_objects::for_request(state, model_path, sent_plate)?;
    let paint = crate::slice_paint::for_request(state, model_path, sent_plate)?;
    // The colour mix chosen on this screen goes with the ask and the apply too: both START a slice, and a slice started
    // from here without it would quietly print one colour (round-1 gap). Same rule as the Slice button: this file and printer only.
    let mix = crate::slice_mix::for_request(state, model_path, &req.printer_id)?;
    let body = apply_body(
        crate::slice_mix::attach(
        crate::slice_paint::attach(
        crate::slice_objects::attach(
            slice_plate::attach(
                slicer_settings::slice_body(model_path, &req.printer_id, vendor.as_deref(), &req.machine, &req.process, &req.filament, &overrides),
                plate_obj,
            ),
            objects,
        ),
        paint,
        ),
        mix,
        ),
        &held,
    );
    let job = with_hub(state, move |h| {
        let body = body.clone();
        async move {
            match h.slicer_slice(body).await {
                Err(e) if hub::is_route_missing(&e) => Err(HubError::Other(CANT_SLICE.to_string())),
                other => other,
            }
        }
    })
    .await?;
    let started = started_of(state, &job, sent_plate)?;
    let (asked, edits) = applied_held(prev, edits, Some(&cat), key).ok_or_else(|| NO_LONGER_HELD.to_string())?;
    Ok(AskDone { asked, edits, picks: None, started: Some(started) })
}

/// What a finished slice's changes did. A READ. A plan the hub does not have (404, 409) or cannot build is a NOTE in the
/// hub's words, never an error that takes the finished slice off the screen.
pub async fn plan_in(state: &AppState, job_id: &str) -> Result<PlanView, String> {
    let id = job_id.to_string();
    let got = with_hub(state, move |h| {
        let id = id.clone();
        async move {
            match h.slicer_plan(&id).await {
                Ok(v) => Ok(Ok(v)),
                Err(e @ (HubError::NotPaired | HubError::HubSilent(_))) => Err(e),
                Err(e) if hub::is_route_missing(&e) => Ok(Err(PLAN_NO_ROUTE.to_string())),
                Err(HubError::Refused { reason, .. }) => Ok(Err(reason)),
                Err(e) => Ok(Err(e.to_string())),
            }
        }
    })
    .await?;
    let cat = slicer_settings::kept_catalog(state);
    Ok(match got {
        Ok(v) => match plan_card(&v, cat.as_deref()) {
            Ok(card) => card,
            Err(why) => plan_note(&why),
        },
        Err(why) if why == PLAN_NO_ROUTE => PlanView::Note { text: why },
        Err(why) => plan_note(&why),
    })
}

#[cfg(test)]
mod tests;
