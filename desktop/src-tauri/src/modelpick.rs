//! CLICK ON THE MODEL (measure), and MAKE A STEP FILE PRINTABLE: the words, the frame and the requests for the hub's
//! `POST /v1/cad/model/measure` and `POST /v1/cad/model/from-step`. The Mac twin of the iPhone's `ModelPick` (in
//! `ModelWorkCanvas.swift`) and of `ModelWorkModel.measure()` / `makePrintable()`, word for word where it can be ("click"
//! for the phone's "tap").
//!
//! THE FRAME, which is the part that can silently be wrong. The hub's model routes speak PLATE MILLIMETRES: x to the right,
//! y toward the back, z up, as the model sits on the build plate. The 3D view draws the model's vertices in that same frame,
//! but stands them up for the scene (Y up): a holder is turned -90 degrees about X, so file (x, y, z) lands at scene
//! (x, z, -y); it is then moved by the placement's `holder` (footprint centred, lowest point on y = 0) and, for a part that fits
//! only turned, quarter-turned about Y (`viewer::Placement`). The webview raycasts and hands over SCENE points; `scene_to_plate`
//! undoes exactly that, in that order, and nothing else is derived, so the picture and the question cannot drift. The phone does
//! the same with its holder node (`ModelPick.plateHit`: it converts a world hit into holder space and nothing else).
//!
//! THE RULES THIS FILE KEEPS (the ones `modelwork.rs` and `meshcombine.rs` keep):
//!
//! * **Rust decides, the webview draws.** The webview never converts a point, rounds a number or writes a sentence.
//! * **A refusal is quoted, not diagnosed**: the hub's `reason` then `fix`, verbatim (`hub::HubError`'s Display).
//! * **Measuring reads and writes nothing.** Making a STEP printable saves ONE new STL beside it; the STEP file is never
//!   written. Neither addresses a printer.
//!
//! COST. Snapping, and the STEP conversion, run in a sandbox on the hub's Mac behind any other model job (the phone gives both
//! 300 s). So neither runs on load, on a timer or on a retry: a measure is the click on the second point (or on the snap
//! switch), the conversion is the click on "Make printable". The app waits `modelwork::MODEL_JOB_WAIT` (300 s) for each.

use serde::Serialize;
use serde_json::{json, Value};

// ------------------------------------------------------------------------------------- words

/// What a click on the model does in measure mode, said above the picture.
pub const MEASURE_HELP: &str = "Click two points on the model to measure between them.";
pub const MEASURE_BUTTON: &str = "Measure";
pub const MEASURE_FIRST: &str = "Now click the second point.";
pub const MEASURE_START: &str = "Click the first point on the model.";
pub const SNAP_LABEL: &str = "Snap to the nearest corner";
pub const SNAPPED_NOTE: &str = "Both points moved to the nearest corner.";
/// Said instead of the picture when this computer cannot start 3D drawing. A blank box is never the answer.
pub const NO_3D: &str = "This computer could not start 3D drawing, so the model cannot be shown to click on.";
pub const READING_MODEL: &str = "Your Mac is reading the model…";
pub const MEASURING: &str = "Measuring…";
pub const MEASURE_TOO_OLD: &str = "This hub is too old to measure a model. Update PrinterPilot on your Mac.";
pub const STEP_TOO_OLD: &str = "This hub is too old to open a STEP file. Update PrinterPilot on your Mac.";
/// The phone's `ModelWork.stepWords`, word for word.
pub const STEP_WORDS: &str = "A STEP file is a CAD drawing, not a printable model. Make printable turns it into an STL saved beside it in your Library; the STEP file is not changed.";
pub const STEP_SECTION: &str = "STEP files";
pub const STEP_BUTTON: &str = "Make printable";
pub const STEP_WORKING: &str = "Your Mac is turning it into a model you can print. A big drawing can take a minute or two.";
/// Said when the app stopped waiting for the conversion. The hub is not told to stop: it may finish and save the STL, and a retry
/// made now would make a second one.
pub const STEP_NO_ANSWER: &str = "The hub did not answer in time, and it may still be working on this. Look in your Library before trying again: if it finishes, the new model appears there.";

/// The words the measure panel shows, handed over in one go so the webview writes none of them. Makes no hub call.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PickWords {
    pub measure_help: String,
    pub measure_first: String,
    pub measure_start: String,
    pub snap_label: String,
    pub measuring: String,
    pub no_3d: String,
    pub reading_model: String,
    pub measure_button: String,
    pub step_section: String,
    pub step_words: String,
    pub step_button: String,
    pub step_working: String,
}

pub fn words() -> PickWords {
    PickWords {
        measure_help: MEASURE_HELP.into(),
        measure_first: MEASURE_FIRST.into(),
        measure_start: MEASURE_START.into(),
        snap_label: SNAP_LABEL.into(),
        measuring: MEASURING.into(),
        no_3d: NO_3D.into(),
        reading_model: READING_MODEL.into(),
        measure_button: MEASURE_BUTTON.into(),
        step_section: STEP_SECTION.into(),
        step_words: STEP_WORDS.into(),
        step_button: STEP_BUTTON.into(),
        step_working: STEP_WORKING.into(),
    }
}

// ------------------------------------------------------------------------------------- the frame

/// A scene point (what the raycast found, Y up) as the plate point the hub's routes speak (Z up), given the placement the 3D
/// view was drawn with. The inverse of: file (x, y, z) -> (x, z, -y) -> + holder -> turned about Y by `turn`.
pub fn scene_to_plate(scene: [f64; 3], holder: [f64; 3], turn: f64) -> [f64; 3] {
    // Undo the quarter turn about Y (three.js: x' = x cos + z sin, z' = -x sin + z cos), then the holder's move.
    let (s, c) = turn.sin_cos();
    let x = scene[0] * c - scene[2] * s;
    let z = scene[0] * s + scene[2] * c;
    let (x, y, z) = (x - holder[0], scene[1] - holder[1], z - holder[2]);
    // Undo the -90 degree turn about X: scene (x, y, z) was file (x, -z, y).
    [x, -z, y]
}

/// Three numbers, or the sentence for why the screen's hand-over was not a point. A bug in the webview, said, not guessed at.
pub fn point(v: &[f64], what: &str) -> Result<[f64; 3], String> {
    match v {
        [x, y, z] if x.is_finite() && y.is_finite() && z.is_finite() => Ok([*x, *y, *z]),
        _ => Err(format!("The {what} point was not three numbers, so nothing was measured.")),
    }
}

/// The phone's `ModelPick.rounded`: three places, which is far finer than a print and keeps the body short.
pub fn rounded(v: [f64; 3]) -> [f64; 3] {
    v.map(|n| (n * 1000.0).round() / 1000.0)
}

/// A scene DIRECTION (the picked face's outward normal) in the plate frame: the same turns as `scene_to_plate`, no move, then
/// made unit length. A zero vector is "straight down", the face on the bed.
pub fn scene_dir_to_plate(scene: [f64; 3], turn: f64) -> [f64; 3] {
    let p = scene_to_plate(scene, [0.0, 0.0, 0.0], turn);
    let len = (p[0] * p[0] + p[1] * p[1] + p[2] * p[2]).sqrt();
    if len > 0.0 && len.is_finite() { [p[0] / len, p[1] / len, p[2] / len] } else { [0.0, 0.0, -1.0] }
}

/// Lay flat (the phone's `ModelPick.layFlatStep`): the picked point to three places, its normal to four, plate frame.
pub fn lay_flat_step(scene_point: [f64; 3], scene_normal: [f64; 3], holder: [f64; 3], turn: f64) -> Value {
    let n = scene_dir_to_plate(scene_normal, turn).map(|v| (v * 10_000.0).round() / 10_000.0);
    json!({ "op": "lay_flat", "point": rounded(scene_to_plate(scene_point, holder, turn)), "normal": n })
}

pub const LAY_FLAT_HELP: &str = "Click the face that should sit on the bed.";
pub const LAY_FLAT_READY: &str = "Lay this face flat turns the model so that face sits on the bed. It is saved as a new model; your original is not changed.";

// ------------------------------------------------------------------------------------- the requests

/// The body of `POST /v1/cad/model/measure`: the phone's `ModelMeasureRequest.body`, key for key. Always the plate frame.
pub fn measure_body(model_id: &str, a: [f64; 3], b: [f64; 3], snap: bool) -> Value {
    json!({ "base": { "model": model_id }, "a": a, "b": b, "snap": snap, "frame": "plate" })
}

/// The body of `POST /v1/cad/model/from-step`: the phone's `ModelWorkWire.fromStepBody`. No name is sent unless one was
/// typed; the hub then names the STL after the STEP file.
pub fn from_step_body(model_id: &str, name: &str) -> Value {
    let mut b = json!({ "base": { "model": model_id } });
    let n = name.trim();
    if !n.is_empty() {
        b["name"] = json!(n);
    }
    b
}

// ------------------------------------------------------------------------------------- the answers

fn text(v: f64) -> String {
    format!("{v:.1}")
}

fn signed(v: f64) -> String {
    format!("{}{}", if v >= 0.0 { "+" } else { "\u{2212}" }, text(v.abs()))
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct MeasureView {
    /// "12.3 mm".
    pub distance: String,
    /// "x +1.0 · y −2.0 · z +3.0 mm".
    pub axes: String,
    /// "Both points moved to the nearest corner." only when the hub did move them.
    pub snapped_note: Option<String>,
}

/// The hub's measurement, drawn. The distance is required; a missing axis reads as 0 (as the phone decodes it).
pub fn measure_view(raw: &Value) -> Result<MeasureView, String> {
    let num = |k: &str| raw.get(k).and_then(Value::as_f64).filter(|v| v.is_finite());
    let Some(d) = num("distance_mm") else {
        return Err("The hub's answer could not be read (it gave no distance).".to_string());
    };
    let axis = |k: &str| num(k).unwrap_or(0.0);
    Ok(MeasureView {
        distance: format!("{} mm", text(d)),
        axes: format!("x {} · y {} · z {} mm", signed(axis("dx_mm")), signed(axis("dy_mm")), signed(axis("dz_mm"))),
        // `snapped` is an object, or null when the points were used as given.
        snapped_note: raw.get("snapped").filter(|s| !s.is_null()).map(|_| SNAPPED_NOTE.to_string()),
    })
}

/// A hub too old to have the route answers a missing-route 404; a stopped wait is the hub's own "did not answer in time"
/// (a measure saves nothing, so there is no model to look for and the hub's sentence is enough).
pub fn measure_failed(e: String) -> String {
    if e.starts_with(crate::hub::HUB_ROUTE_MISSING) {
        MEASURE_TOO_OLD.to_string()
    } else {
        e
    }
}

/// The same for the STEP conversion, which DOES save a model, so a stopped wait says the hub may still finish.
pub fn step_failed(e: String) -> String {
    if e == crate::hub::NO_ANSWER_IN_TIME {
        STEP_NO_ANSWER.to_string()
    } else if e.starts_with(crate::hub::HUB_ROUTE_MISSING) {
        STEP_TOO_OLD.to_string()
    } else {
        e
    }
}

#[cfg(test)]
mod tests;
