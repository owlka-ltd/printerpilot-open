//! FIX LOOSE PIECES, in words: whether a model is built from separate pieces that only touch at their edges (and so
//! prints as loose islands that can split along those lines), and, for a 3MF, fusing them into solid shapes.
//!
//! The screen behind the hub's `POST /v1/fuse/inspect` and `POST /v1/fuse/apply` (`hub/printerpilot_hub/fuse/`). Fusing
//! writes a NEW 3MF under the hub's own data directory; the original is never edited. Every decision and sentence of the
//! app's own is here; `Models.tsx` draws.
//!
//! THE RULES THIS FILE KEEPS (the ones `modelwork.rs` keeps):
//!
//! * **The hub's words pass through.** The headline, the per-object details, the offer, and every line of what was done
//!   are the hub's sentences, untouched and in its order. The app adds only its title, the state of the check, and the
//!   STL sentence.
//! * **Never a success that was not checked.** The hub reports `verified`. The app calls a fuse "checked" only when the
//!   hub says it sliced both files AND the counts it gives show fewer loose patches afterwards. Anything less is titled
//!   as what it is: not checked, or checked and not better.
//! * **A refusal is quoted, not diagnosed**: `reason` then `fix`. The hub also answers 200 `{ok: false, reason}` for a file
//!   it cannot read; that is a refusal too and is treated as one.
//! * **An STL is looked at, never fused.** The hub refuses an STL for `apply`; the app does not offer a button that can
//!   only fail, and sends no request for it (tested).
//!
//! WHAT THIS DOES NOT DO: it never touches a printer (only the two `/v1/fuse/*` routes are used), and it does not send the
//! optional `slice` body, because choosing a printer's presets is a decision the Models screen does not make. So the hub's
//! answer says, in its own words, that it did not slice to check, and this screen says "not checked" and means it.
//!
//! COST. Both run on the hub's Mac and read a whole model (and apply runs a CAD kernel), so inspect begins at a click on
//! "Check for loose pieces" and apply at a click on "Fuse them"; never on load, on a timer, on a retry, or on a change of
//! choice. The app waits `modelwork::MODEL_JOB_WAIT`, as for the other model jobs.

use serde::Serialize;
use serde_json::{json, Value};

use crate::modelwork::format_of;

// ------------------------------------------------------------------------------------- words

pub const STL_CANNOT_FUSE: &str =
    "An STL can be checked for loose pieces but not fused here, because an STL has no separate pieces or colours to keep. Open the model in the program that made it and join the pieces there.";
pub const NO_FILE: &str = "The hub did not give a file for this model, so it cannot be checked for loose pieces.";
pub const APPLY_NO_ANSWER: &str =
    "The hub did not answer in time, and it may still be fusing the pieces. Wait a little before trying again: a finished fuse writes a new file and leaves your original as it is.";
pub const INSPECT_NO_ANSWER: &str = "The hub did not answer in time. It may be busy reading a large file. Nothing was changed; you can try again.";
pub const UNCHECKED_TITLE: &str = "Fused, but not checked";
pub const CHECKED_TITLE: &str = "Fused, and checked";
// The same four titles, word for word, as the iPhone (`PrinterPilot/Features/Viewer/FuseModel.swift` `title`), so the two
// apps never tell the user different things about the same hub answer.
pub const NOT_BETTER_TITLE: &str = "Fused, but the check showed no improvement";
pub const NOTHING_TO_COMPARE_TITLE: &str = "Fused; the check had nothing to compare";
pub const NOTHING_TITLE: &str = "Nothing was changed";
pub const ORIGINAL_UNTOUCHED: &str = "Your original file was not changed.";

/// `reason` then `fix`, the hub's own sentences, the way `hub::HubError`'s Display writes them.
fn said(reason: &str, fix: Option<&str>) -> String {
    match fix.map(str::trim).filter(|f| !f.is_empty()) {
        Some(f) => format!("{reason} {f}"),
        None => reason.to_string(),
    }
}

fn unreadable(why: &str) -> String {
    format!("The hub's answer about loose pieces could not be read ({why}).")
}

// ------------------------------------------------------------------------------------- the requests

/// The one model file both routes address, or the sentence for why there is none.
fn file_of(path: &str) -> Result<&str, String> {
    if path.trim().is_empty() {
        Err(NO_FILE.to_string())
    } else {
        Ok(path)
    }
}

/// `POST /v1/fuse/inspect`: exactly `{"path": ...}`. 3MF and STL are both fine.
pub fn inspect_body(path: &str) -> Result<Value, String> {
    Ok(json!({ "path": file_of(path)? }))
}

/// `POST /v1/fuse/apply`: exactly `{"path": ...}` (no `slice`, see the file header). A 3MF only: an STL is refused HERE,
/// before a request exists, with the app's sentence.
pub fn apply_body(path: &str) -> Result<Value, String> {
    let p = file_of(path)?;
    if format_of(p) == Some("STL") {
        return Err(STL_CANNOT_FUSE.to_string());
    }
    Ok(json!({ "path": p }))
}

pub fn inspect_failed(e: String) -> String {
    if e == crate::hub::NO_ANSWER_IN_TIME {
        INSPECT_NO_ANSWER.to_string()
    } else {
        e
    }
}

pub fn apply_failed(e: String) -> String {
    if e == crate::hub::NO_ANSWER_IN_TIME {
        APPLY_NO_ANSWER.to_string()
    } else {
        e
    }
}

// ------------------------------------------------------------------------------------- the inspection

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct FuseInspectView {
    /// The hub's headline, verbatim.
    pub headline: String,
    /// The hub's per-object sentences, verbatim and in order.
    pub details: Vec<String>,
    /// The hub's offer ("I can fuse the pieces of each colour..."), when it needs fusing.
    pub offer: Option<String>,
    pub needed: bool,
    /// False when the hub could not measure every part: then `needed: false` means "could not tell", and the headline says so.
    pub measured_all: bool,
    /// True only for a 3MF the hub says needs it. The "Fuse them" button exists iff this is true.
    pub can_apply: bool,
    /// Why there is no "Fuse them" button for a model that does need it (an STL); None otherwise.
    pub apply_note: Option<String>,
}

fn strings(v: Option<&Value>) -> Vec<String> {
    v.and_then(Value::as_array)
        .map(|a| a.iter().filter_map(Value::as_str).map(str::trim).filter(|s| !s.is_empty()).map(str::to_string).collect())
        .unwrap_or_default()
}

fn str_of(raw: &Value, key: &str) -> String {
    raw.get(key).and_then(Value::as_str).map(str::trim).unwrap_or("").to_string()
}

/// A 200 `{ok: false, reason}` is a refusal; so is anything that says `ok: false`.
fn refused(raw: &Value) -> Option<String> {
    if raw.get("ok").and_then(Value::as_bool) != Some(false) {
        return None;
    }
    let reason = str_of(raw, "reason");
    if reason.is_empty() {
        return Some(unreadable("it said it could not, but not why"));
    }
    let fix = str_of(raw, "fix");
    Some(said(&reason, Some(&fix)))
}

pub fn inspect_view(raw: &Value, path: &str) -> Result<FuseInspectView, String> {
    if !raw.is_object() {
        return Err(unreadable("it was not an object"));
    }
    if let Some(r) = refused(raw) {
        return Err(r);
    }
    let headline = str_of(raw, "headline");
    if headline.is_empty() {
        return Err(unreadable("it gave no headline"));
    }
    let Some(needed) = raw.get("needed").and_then(Value::as_bool) else {
        return Err(unreadable("it did not say whether this model needs it"));
    };
    let stl = format_of(path) == Some("STL");
    let offer = Some(str_of(raw, "offer")).filter(|s| !s.is_empty());
    Ok(FuseInspectView {
        headline,
        details: strings(raw.get("details")),
        // An offer the app cannot act on (an STL) is not shown as an offer: it would promise a button that is not there.
        offer: if needed && !stl { offer } else { None },
        needed,
        // Absent means unknown, and unknown is not "measured everything".
        measured_all: raw.get("measured_all").and_then(Value::as_bool).unwrap_or(false),
        can_apply: needed && !stl,
        apply_note: (needed && stl).then(|| STL_CANNOT_FUSE.to_string()),
    })
}

// ------------------------------------------------------------------------------------- what was done

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct FuseApplyView {
    pub title: String,
    /// "good" only for a fuse the hub checked and found better; "warn" for fused-but-unconfirmed; "plain" for no change.
    pub tone: String,
    pub changed: bool,
    /// True only when the hub checked AND the loose-patch counts fell.
    pub verified: bool,
    /// The hub's lines, verbatim and in order (what it did, and how it checked or why it did not).
    pub lines: Vec<String>,
    /// Where the new 3MF is, on the computer running the hub; None when nothing was written.
    pub file: Option<String>,
    pub original_note: String,
}

pub fn apply_view(raw: &Value) -> Result<FuseApplyView, String> {
    if !raw.is_object() {
        return Err(unreadable("it was not an object"));
    }
    if let Some(r) = refused(raw) {
        return Err(r);
    }
    let Some(changed) = raw.get("changed").and_then(Value::as_bool) else {
        return Err(unreadable("it did not say whether anything changed"));
    };
    let lines = strings(raw.get("lines"));
    let file = Some(str_of(raw, "file")).filter(|s| !s.is_empty());
    let checked = raw.get("verified").and_then(Value::as_bool) == Some(true);
    let counts = raw
        .get("measured")
        .and_then(|m| Some((m.get("before")?.as_u64()?, m.get("after")?.as_u64()?)));
    let better = checked && matches!(counts, Some((b, a)) if a < b);
    let (title, tone) = if !changed {
        (NOTHING_TITLE, "plain")
    } else if better {
        (CHECKED_TITLE, "good")
    } else if checked && counts.is_some() {
        (NOT_BETTER_TITLE, "warn")
    } else if checked {
        (NOTHING_TO_COMPARE_TITLE, "warn")
    } else {
        (UNCHECKED_TITLE, "warn")
    };
    Ok(FuseApplyView {
        title: title.to_string(),
        tone: tone.to_string(),
        changed,
        verified: better,
        lines,
        // A "changed" answer with no file would be a fuse we cannot point to: say it, do not invent a place.
        file: if changed { file } else { None },
        original_note: ORIGINAL_UNTOUCHED.to_string(),
    })
}

#[cfg(test)]
mod tests;
