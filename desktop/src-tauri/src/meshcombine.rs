//! CUT INTO, OR ADD ONTO, a model in the Library: the words, the typed form and the request for the hub's
//! `POST /v1/cad/mesh` (`hub/printerpilot_hub/cad/meshwork.py` `combine`). The Mac twin of the iPhone's
//! `PrinterPilot/Features/Make/MeshCombine.swift`, word for word where it can be. The result is a NEW Library model (one STL
//! mesh); the original is never touched.
//!
//! THE RULES THIS FILE KEEPS (the ones `modelwork.rs` keeps):
//!
//! * **The webview sends TEXT; this file parses it.** What was typed is read here, once, when "Make it" is clicked. A bad
//!   number is a sentence and NOTHING is sent. The webview never turns "5" into 5.
//! * **Ranges are not judged here** (a hole bigger than the model, a size over 1,000 mm): the hub judges them, in its words.
//! * **A refusal is quoted, not diagnosed**: the hub's `reason` then `fix`, verbatim (`hub::HubError`'s Display).
//! * **Only the measurements the hub sent are drawn.** Nothing is invented for one it did not give.
//! * **The flattening is said BEFORE the customer commits** (`FLATTEN_WARNING` and the hub's own `HUB_MESH_WORDS`), and the
//!   hub's `mesh_note` is shown again after.
//! * **It touches no printer.** The only route it knows is `POST /v1/cad/mesh` (the Library list is read by `modelwork`).
//!
//! COST. One click runs one sandbox job on the hub's Mac, behind any other model job, up to two minutes. So nothing here runs
//! on load, on a timer, on a retry or on a change of choice; the app waits `modelwork::MODEL_JOB_WAIT`. When it stops
//! waiting the hub is NOT told to stop, so the sentence says the model may still appear in the Library: a retry made now
//! could make a second one.

use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};

use crate::modelwork::{format_of, plural, size_text, thousands, volume_text, ModelChoice, WireItem};

// ------------------------------------------------------------------------------------- words

/// The hub's `MESH_WORDS` (meshwork.py), word for word. The hub sends it back as `mesh_note`; it is shown BEFORE the click
/// because the customer has to know it before committing. A test compares this with the hub's source.
pub const HUB_MESH_WORDS: &str = "This is a mesh now, not a PrinterPilot design. You can print it, and cut or join it again, but you cannot change its sizes afterwards the way you can with a design made here.";
/// What this app adds about what the flattening loses: `combine` writes ONE STL mesh, and an STL carries no parts or colours.
pub const FLATTEN_WARNING: &str = "The new model is one single mesh, saved as an STL. Separate parts and colours in the original are not kept in it. Your original stays exactly as it is.";
pub const POSITION_HELP: &str = "Where the shape goes is measured from the middle of the model, in millimetres. Leave a box empty to keep it at the middle. A cut right through the model is centred for you along the way it goes through.";
pub const SLOW_NOTE: &str = "This saves a new model in your Library and leaves the original as it is. It can take up to two minutes on a big model. Nothing is sent to a printer.";
pub const TOO_OLD: &str = "This hub is too old to cut into or add onto models. Update PrinterPilot on your Mac.";
/// Said when the app stopped waiting. The hub is not told to stop, so a retry now could make a second model.
pub const NO_ANSWER: &str = "The hub did not answer in time, and it may still be working on this. Look in your Library before trying again: if it finishes, the new model appears there.";

/// The words the form shows, handed to the webview in one go so it writes none of them.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct MeshWords {
    pub flatten_warning: String,
    pub hub_mesh_words: String,
    pub position_help: String,
    pub slow_note: String,
    pub shapes: Vec<ShapeChoice>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct ShapeChoice {
    pub value: String,
    pub label: String,
}

pub fn words() -> MeshWords {
    let s = |v: &str, l: &str| ShapeChoice { value: v.into(), label: l.into() };
    MeshWords {
        flatten_warning: FLATTEN_WARNING.into(),
        hub_mesh_words: HUB_MESH_WORDS.into(),
        position_help: POSITION_HELP.into(),
        slow_note: SLOW_NOTE.into(),
        shapes: vec![s("cylinder", "Cylinder"), s("box", "Box"), s("sphere", "Ball")],
    }
}

/// A hub too old to have the route answers a missing-route 404 (`hub::UNSAID_PREFIX`); a route that answered 404 with a
/// sentence ("No such model.") is the hub's own words and passes through. A stopped wait says the hub may still finish.
pub fn failed(e: String) -> String {
    if e == crate::hub::NO_ANSWER_IN_TIME {
        NO_ANSWER.to_string()
    } else if e.starts_with(crate::hub::HUB_ROUTE_MISSING) {
        TOO_OLD.to_string()
    } else {
        e
    }
}

// ------------------------------------------------------------------------------------- what the form holds, as TEXT

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
#[serde(rename_all = "camelCase", default)]
pub struct MeshDraft {
    /// "cut" or "add".
    pub op: String,
    /// "shape" or "model".
    pub tool_kind: String,
    /// "cylinder", "box" or "sphere".
    pub shape: String,
    pub diameter: String,
    pub width: String,
    pub depth: String,
    pub height: String,
    /// Right through the model: no height needed.
    pub through: bool,
    /// "x", "y" or "z": the way the shape points.
    pub axis: String,
    /// The Library model to cut with / add.
    pub tool_model_id: String,
    pub at_x: String,
    pub at_y: String,
    pub at_z: String,
    pub rest_on_top: bool,
    pub base_scale: String,
    pub tool_scale: String,
}

impl Default for MeshDraft {
    fn default() -> Self {
        MeshDraft {
            op: "cut".into(),
            tool_kind: "shape".into(),
            shape: "cylinder".into(),
            diameter: String::new(),
            width: String::new(),
            depth: String::new(),
            height: String::new(),
            through: false,
            axis: "z".into(),
            tool_model_id: String::new(),
            at_x: String::new(),
            at_y: String::new(),
            at_z: String::new(),
            rest_on_top: false,
            base_scale: String::new(),
            tool_scale: String::new(),
        }
    }
}

// ------------------------------------------------------------------------------------- the request

/// A number typed into the form, or the sentence for why it is not one. `what` is the instruction, without a full stop.
fn number(text: &str, what: &str) -> Result<f64, String> {
    let t = text.trim();
    if t.is_empty() {
        return Err(format!("{what}."));
    }
    match t.parse::<f64>() {
        Ok(v) if v.is_finite() => Ok(v),
        _ => Err(format!("“{t}” is not a number. {what}.")),
    }
}

fn optional(text: &str, what: &str) -> Result<Option<f64>, String> {
    if text.trim().is_empty() {
        Ok(None)
    } else {
        number(text, what).map(Some)
    }
}

/// The body for `POST /v1/cad/mesh`, or the first thing wrong with what was typed. Built from the typed text and nothing
/// computed here.
pub fn request_body(base_id: &str, d: &MeshDraft, name: &str) -> Result<Value, String> {
    if d.op != "cut" && d.op != "add" {
        return Err("Choose whether to cut into the model or add onto it.".into());
    }
    let verb = if d.op == "cut" { "cut with" } else { "add" };
    // Whether the tool "stands on top" may be dropped below; and `tool_is_model` gates `tool_scale`.
    let (tool, through, tool_is_model): (Value, bool, bool) = match d.tool_kind.as_str() {
        "model" => {
            let id = d.tool_model_id.trim();
            if id.is_empty() {
                return Err(format!("Choose the model to {verb}."));
            }
            (json!({ "model": id }), false, true)
        }
        "shape" => {
            let axis = d.axis.trim().to_lowercase();
            if !["x", "y", "z"].contains(&axis.as_str()) {
                return Err("Choose the way the shape points, x, y or z.".into());
            }
            let mut t = Map::new();
            match d.shape.as_str() {
                "cylinder" => {
                    let dia = number(&d.diameter, "Say how wide the cylinder is, in millimetres")?;
                    t.insert("shape".into(), json!("cylinder"));
                    t.insert("diameter_mm".into(), json!(dia));
                    if !d.through {
                        let h = number(&d.height, "Say how long the cylinder is, in millimetres, or choose right through")?;
                        t.insert("height_mm".into(), json!(h));
                    }
                }
                "box" => {
                    let w = number(&d.width, "Say how wide the box is, in millimetres")?;
                    let dp = number(&d.depth, "Say how deep the box is, in millimetres")?;
                    t.insert("shape".into(), json!("box"));
                    t.insert("width_mm".into(), json!(w));
                    t.insert("depth_mm".into(), json!(dp));
                    if !d.through {
                        let h = number(&d.height, "Say how tall the box is, in millimetres, or choose right through")?;
                        t.insert("height_mm".into(), json!(h));
                    }
                }
                "sphere" => {
                    // A ball has no direction and no "through": a stale axis or through from a cylinder must not leak into it.
                    let dia = number(&d.diameter, "Say how wide the ball is, in millimetres")?;
                    t.insert("shape".into(), json!("sphere"));
                    t.insert("diameter_mm".into(), json!(dia));
                    return finish(base_id, d, name, Value::Object(t), false, false);
                }
                other => return Err(format!("“{other}” is not a shape. Choose a cylinder, a box or a ball.")),
            }
            let through = d.through;
            if through {
                t.insert("through".into(), json!(true));
            }
            t.insert("axis".into(), json!(axis));
            (Value::Object(t), through, false)
        }
        _ => return Err("Choose whether to use a shape or another model.".into()),
    };
    finish(base_id, d, name, tool, through, tool_is_model)
}

fn finish(base_id: &str, d: &MeshDraft, name: &str, tool: Value, through: bool, tool_is_model: bool) -> Result<Value, String> {
    let mut at = Map::new();
    if let Some(x) = optional(&d.at_x, "Say how far to move it along x, in millimetres, or leave it empty")? {
        at.insert("x".into(), json!(x));
    }
    if let Some(y) = optional(&d.at_y, "Say how far to move it along y, in millimetres, or leave it empty")? {
        at.insert("y".into(), json!(y));
    }
    if let Some(z) = optional(&d.at_z, "Say how far to move it along z, in millimetres, or leave it empty")? {
        at.insert("z".into(), json!(z));
    }
    let base_scale = optional(&d.base_scale, "Say what to multiply the model's size by, or leave it empty")?;
    let tool_scale = if tool_is_model {
        optional(&d.tool_scale, "Say what to multiply the other model's size by, or leave it empty")?
    } else {
        None
    };
    // A cut right through the model is centred for you, so "stand it on top" means nothing there and is dropped.
    let rest_on_top = d.rest_on_top && !through;
    let mut b = json!({ "op": d.op, "base": { "model": base_id }, "tool": tool });
    if !at.is_empty() {
        b["at"] = Value::Object(at);
    }
    if rest_on_top {
        b["rest_on"] = json!("top");
    }
    if let Some(s) = base_scale {
        b["base_scale"] = json!(s);
    }
    if let Some(s) = tool_scale {
        b["tool_scale"] = json!(s);
    }
    let n = name.trim();
    if !n.is_empty() {
        b["name"] = json!(n);
    }
    Ok(b)
}

// ------------------------------------------------------------------------------------- the answer

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct MeshDone {
    pub title: String,
    /// "Saved as “X” in your Library. Your original, “Y”, is untouched."
    pub text: String,
    /// The hub's own sentence about what it did, verbatim.
    pub hub_summary: Option<String>,
    pub notes: Vec<String>,
    /// The hub's `mesh_note`, as it sent it.
    pub mesh_note: Option<String>,
    /// One line per measurement the hub gave. Nothing is invented for one it did not.
    pub measured: Vec<String>,
    pub saved: ModelChoice,
}

/// The measurements the hub sent, each only if it sent it. A key of the wrong type is skipped, not guessed.
pub fn measured_lines(m: Option<&Value>) -> Vec<String> {
    let Some(m) = m.filter(|m| m.is_object()) else { return Vec::new() };
    let mut out = Vec::new();
    if let Some(size) = m.get("size_mm").and_then(Value::as_array) {
        let nums: Vec<f64> = size.iter().filter_map(Value::as_f64).collect();
        if nums.len() == size.len() {
            if let Some(t) = size_text(&nums) {
                out.push(format!("Size: {t}"));
            }
        }
    }
    if let Some(v) = m.get("volume_mm3").and_then(Value::as_f64).filter(|v| v.is_finite()) {
        out.push(format!("Volume: {}", volume_text(v)));
    }
    if let Some(c) = m.get("volume_change_mm3").and_then(Value::as_f64).filter(|v| v.is_finite()) {
        out.push(format!("Volume changed by {}", volume_text(c)));
    }
    if let Some(p) = m.get("pieces").and_then(Value::as_u64) {
        out.push(if p == 1 { "1 piece".to_string() } else { format!("{} separate pieces", thousands(p)) });
    }
    if let Some(t) = m.get("triangles").and_then(Value::as_u64) {
        out.push(plural(t, "face", "faces"));
    }
    out
}

fn text_of(raw: &Value, key: &str) -> Option<String> {
    raw.get(key).and_then(Value::as_str).map(str::to_string).filter(|s| !s.trim().is_empty())
}

/// The hub's answer, drawn. An answer that names no new model is an error that says the hub may still have saved one.
pub fn done(raw: &Value, original_name: &str) -> Result<MeshDone, String> {
    let cannot = |why: &str| format!("The hub's answer could not be read ({why}). If it finished, the new model is in your Library.");
    if !raw.is_object() {
        return Err(cannot("it was not an object"));
    }
    let item: WireItem = raw
        .get("model")
        .filter(|m| m.is_object())
        .and_then(|m| serde_json::from_value(m.clone()).ok())
        .ok_or_else(|| cannot("it did not name the new model"))?;
    if item.id.is_empty() {
        return Err(cannot("the new model has no id"));
    }
    if item.name.trim().is_empty() {
        return Err(cannot("the new model has no name"));
    }
    // `combine` writes `lib_name + ".stl"`, so a path with no readable extension is still an STL.
    let format = item.path.as_deref().and_then(format_of).unwrap_or("STL").to_string();
    let notes = raw
        .get("notes")
        .and_then(Value::as_array)
        .map(|a| a.iter().filter_map(Value::as_str).filter(|s| !s.trim().is_empty()).map(str::to_string).collect())
        .unwrap_or_default();
    let name = item.name.clone();
    Ok(MeshDone {
        title: "Saved as a new model".to_string(),
        text: format!("Saved as “{name}” in your Library. Your original, “{original_name}”, is untouched."),
        hub_summary: text_of(raw, "summary"),
        notes,
        mesh_note: text_of(raw, "mesh_note"),
        measured: measured_lines(raw.get("measured")),
        saved: ModelChoice {
            id: item.id,
            name,
            format,
            detail: item.detail.unwrap_or_default(),
            problem: None,
            path: item.path.unwrap_or_default(),
        },
    })
}

#[cfg(test)]
mod tests;
