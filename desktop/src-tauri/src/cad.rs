//! THE DESIGN WORKBENCH: your designs, one opened, its list of steps with a 3D view, adding, editing, duplicating, deleting and
//! moving steps with a live preview, saving a new version, going back to an older one, saving a file, the print time, and handing
//! the design to the Slice screen. The Mac twin of the phone's `DesignView`, `CadWorkbenchView`, `CadStepEditorView`,
//! `CadWorkbenchModel` and `CadPartDraft` (and `NewDesignSheet`, whose shape picker is `shapes.rs` already).
//!
//! THE APP KNOWS NO OPERATION BY NAME. What a step can be, every field of it, each field's words, unit, range, default and
//! choices, comes from `GET /v1/cad/vocabulary` (`Vocabulary`). An operation the hub adds tomorrow appears in the add-step list
//! and is editable here with no change to this app. The one thing the app makes up is a new step's id, which the hub treats as an
//! opaque name of the shape `^[a-z][a-z0-9_]{0,31}$`.
//!
//! RUST DECIDES, THE WEBVIEW DRAWS. The draft (the part document the customer is editing) lives in `Session`, here, not in the
//! window. The window sends "this row moved to 25" or "move this step up"; Rust keeps the number inside the hub's range, writes
//! every sentence, and builds every request body. The window never holds a document it could send.
//!
//! WHAT IT SENDS (`ROUTES`). Reads, except three WRITES that each need a click of their own:
//!
//! * `POST /v1/cad/designs`: a NEW design from the steps. Sent by Save on a design that has never been saved, and by nothing else.
//! * `POST /v1/cad/designs/{id}/revisions` with `{type: "replace"}`: ONE new version, the whole step list as it now stands. Sent by
//!   Save, once per press, and only when something changed.
//! * `POST /v1/cad/designs/{id}/revert`: ONE new version with an older one's steps. Nothing is deleted; it can be undone too.
//!
//! `POST /v1/cad/preview` with a part is a READ: the hub builds a light mesh of the steps as they stand and keeps nothing. So
//! editing never writes: **nothing is saved until Save.** `.../print-time` asks the slicer on the hub's Mac to measure; it writes no
//! design. Handing the design to the Slice screen puts an STL into the hub's Library (the phone does the same), which is why that
//! is a click of its own too.
//!
//! IT ADDRESSES NO PRINTER, starts nothing, and queues nothing. Slicing happens on the Slice screen, on its own button.
//!
//! THREAT MODEL: this guards against ACCIDENTS (a double click that saves twice, a number outside the hub's range, an unchanged
//! design saved as a new version, a revert to the wrong version). It is not a defence against a hub that lies.

use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};
use std::collections::HashMap;

use crate::shapes::{self, capitalised, num_json, number_text, with_unit};

pub mod flow;
pub mod sketch_edit;
pub mod variables;

#[cfg(test)]
mod tests;
#[cfg(test)]
mod sketch_tests;

/// Every hub route this feature uses, with what it does there. `{id}` and `{rev}` stand for one path segment each.
/// `the_route_table_is_three_writes_and_each_is_named` pins it, and the end-to-end tests check every request the fake hub saw
/// against it.
pub const ROUTES: [(&str, &str, &str); 13] = [
    ("GET", "/v1/cad/designs", "read: the list of designs"),
    ("GET", "/v1/cad/designs/{id}", "read: one design and every version of it"),
    ("GET", "/v1/cad/designs/{id}/revisions/{rev}", "read: one version, with the steps it was built from"),
    ("GET", "/v1/cad/designs/{id}/revisions/{rev}/export", "read: the model of one version, as a file"),
    ("GET", "/v1/cad/vocabulary", "read: what a step can be"),
    ("GET", "/v1/cad/jobs/{id}", "read: the print-time job"),
    ("POST", "/v1/cad/preview", "read: a light mesh of the steps as they stand; the hub keeps nothing"),
    ("POST", "/v1/cad/sketch/solve", "read: the hub moves a sketch's points until its rules hold; nothing is written"),
    ("POST", "/v1/cad/designs/{id}/revisions/{rev}/print-time", "the slicer on the hub's Mac measures one version; no design is written"),
    ("POST", "/v1/cad/designs/{id}/assets", "keeps a picture with the design for a picture step; saves no version"),
    ("POST", "/v1/cad/designs", "WRITE: a new design. Sent by Save on an unsaved design only"),
    ("POST", "/v1/cad/designs/{id}/revisions", "WRITE: one new version (replace). Sent by Save only, once per press"),
    ("POST", "/v1/cad/designs/{id}/revert", "WRITE: one new version with an older one's steps. Sent by Go back to this version only"),
];

/// The routes that are not the workbench's own and may still appear in its traffic: the shape library, read so a shape's name
/// and settings can be shown, and the Library import that "Slice it" does to give the Slice screen a file.
pub const ALSO_USED: [(&str, &str); 3] = [("GET", "/v1/cad/shapes"), ("GET", "/v1/cad/shapes/thumbnails"), ("POST", "/v1/library/models")];

// ------------------------------------------------------------------------------------- words

pub const CANT_OPEN_TITLE: &str = "Can't open the design steps";
pub const CANT_LIST_TITLE: &str = "Can't reach your designs";
pub const OUT_OF_DATE_TITLE: &str = "Your Mac needs updating";
pub const OUT_OF_DATE: &str = "This version of PrinterPilot can open your designs, and the one running on your Mac cannot yet. Update PrinterPilot on your Mac, then come back.";
pub const NO_DESIGNS_TITLE: &str = "No designs yet";
pub const NO_DESIGNS: &str = "Start from a shape, or design by steps, and your Mac will build it and tell you whether it will print.";
pub const DAMAGED: &str = "This design's files could not be read.";
pub const NEEDS_A_NAME: &str = "Give it a name.";
pub const NEEDS_A_STEP: &str = "Add a first step.";
pub const NOTHING_CHANGED: &str = "Nothing has changed since the last save.";
pub const SAVING: &str = "Saving\u{2026}";
/// Said when a change is made while a save, a go-back or a hand-off is on its way. The answer replaces the steps with the hub's own,
/// so a change made now would be thrown away; it is refused instead, and nothing the customer typed is lost silently.
pub const BUSY_EDIT: &str = "Your design is being saved. Wait a moment, then make that change again.";
pub const ALREADY_SAVING: &str = "Already saving this design. Wait for it to finish.";
pub const NOT_OPEN: &str = "No design is open. Go back and open one.";
pub const NO_SUCH_STEP: &str = "That step is not in this design any more.";
pub const NO_SUCH_KIND: &str = "Your Mac does not offer that kind of step.";
pub const PICK_A_SHAPE: &str = "A ready-made shape needs a shape chosen first.";
pub const NO_SHAPE_LIBRARY: &str = "Your Mac's shape library could not be read, so this shape's settings cannot be shown here. The step is kept as it is.";
pub const NOT_SAVED_NOTE: &str = "The picture follows your changes. Nothing is saved until you press Save.";
pub const SAVED_NEW: &str = "Saved. This is a new design on your Mac.";
pub const SAVED_VERSION: &str = "Saved as a new version of this design.";
pub const WENT_BACK: &str = "Went back. The older steps are now the newest version; nothing was deleted.";
pub const USES_SAVED: &str = "These use the saved version. Save first to include your changes.";
pub const SLICER_BUSY: &str = "The slicer is still working. Try again in a moment.";
pub const SLICER_FAILED: &str = "The slicer could not measure it.";
pub const NO_PRINT_TIME: &str = "The hub did not give a print time.";
pub const MEASURING: &str = "The slicer on your Mac is measuring it\u{2026}";
pub const MODEL_UNREADABLE: &str = "The model came back in a form this computer could not read.";
pub const REVERT_LOSES_EDITS: &str = "You have changed the steps since the last save. Going back replaces your changes.";
pub const NO_PICTURE_YET: &str = "A picture is kept with the design on your Mac. Save the design once, then come back to choose it.";
pub const UNSUPPORTED_FIELD: &str = "needs a newer PrinterPilot to edit. It is kept as it is.";
pub const SAVE_TIMED_OUT: &str = "The hub did not answer in time, and it may still be working on this. Look at the versions before saving again: if it finished, the new version appears there.";

/// How many answers the print-time job is asked for before the screen gives up (the phone's `maxPolls`).
pub const TIME_POLLS: u32 = 120;
/// How long between those asks.
pub const TIME_POLL_MS: u64 = 1000;
/// How many previews are remembered, so going back to steps already seen asks nothing.
pub const MEMORY_LIMIT: usize = 12;
/// The phone's starting size for a number the hub requires and gives no default for.
const STARTING_GUESS: f64 = 20.0;

// ------------------------------------------------------------------------------------- the vocabulary

#[derive(Debug, Clone, PartialEq)]
pub enum FieldKind {
    Num,
    Int,
    Bool,
    Choice,
    Text,
    Vec2,
    Vec3,
    Profile,
    Params,
    Asset,
    /// A constrained sketch (`sketch_edit.rs`): lines, arcs and circles held by rules the hub solves.
    Sketch,
    /// A kind a newer hub has and this app does not. The step still lists it, and says so, rather than hiding the field.
    Other(String),
}

impl FieldKind {
    fn from_word(w: &str) -> FieldKind {
        match w {
            "num" => FieldKind::Num,
            "int" => FieldKind::Int,
            "bool" => FieldKind::Bool,
            "choice" => FieldKind::Choice,
            "text" => FieldKind::Text,
            "vec2" => FieldKind::Vec2,
            "vec3" => FieldKind::Vec3,
            "profile" => FieldKind::Profile,
            "params" => FieldKind::Params,
            "asset" => FieldKind::Asset,
            "sketch" => FieldKind::Sketch,
            other => FieldKind::Other(other.to_string()),
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct Field {
    pub name: String,
    /// Plain English as the hub wrote it, lower case: "wall thickness".
    pub label: String,
    pub kind: FieldKind,
    pub required: bool,
    /// "mm", "degrees" or empty.
    pub unit: String,
    pub min: Option<f64>,
    pub max: Option<f64>,
    pub choices: Vec<String>,
    pub default: Option<Value>,
    /// For an outline field: the kinds of outline the hub takes.
    pub profiles: Vec<ProfileSpec>,
    /// For a sketch field: what the hub publishes for its editor (rules, operands, limits, which plane).
    pub sketch: Option<sketch_edit::Spec>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct ProfileSpec {
    pub kind: String,
    pub what: String,
    pub min_points: Option<usize>,
    pub max_points: Option<usize>,
    pub extent: Option<f64>,
    pub fields: Vec<Field>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct OpSpec {
    pub id: String,
    /// "a box", "rounded edges": the hub's own words for what this step is.
    pub what: String,
    pub fields: Vec<Field>,
    /// The hub's `first_only`: this step can only be a design's first step.
    pub first_only: bool,
    /// The hub's `only_step`: this step is the WHOLE design (a logo); nothing may go beside it.
    pub only_step: bool,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Vocabulary {
    pub schema: i64,
    pub max_steps: usize,
    /// "X is left to right, Y is front to back, Z is up".
    pub axes: Option<String>,
    /// In the order the hub lists them.
    pub ops: Vec<OpSpec>,
    /// Variables and formulas, when the hub offers them.
    pub variables: Option<variables::VarSpec>,
}

impl Field {
    pub fn is_number(&self) -> bool {
        matches!(self.kind, FieldKind::Num | FieldKind::Int)
    }

    /// How many numbers a vector holds.
    pub fn arity(&self) -> usize {
        match self.kind {
            FieldKind::Vec3 => 3,
            FieldKind::Vec2 => 2,
            _ => 1,
        }
    }

    /// A number moved inside the hub's range (whole for a count). This only keeps a slider or a typed number from leaving the
    /// range the hub published; whether a COMBINATION is allowed is the hub's to say when the part is built.
    pub fn clamp(&self, x: f64) -> f64 {
        if !x.is_finite() {
            return self.default_number().or(self.min).unwrap_or(0.0);
        }
        let mut v = x;
        if let Some(lo) = self.min {
            v = v.max(lo);
        }
        if let Some(hi) = self.max {
            v = v.min(hi);
        }
        if self.kind == FieldKind::Int {
            v = v.round();
        }
        (v * 1000.0).round() / 1000.0
    }

    pub fn default_number(&self) -> Option<f64> {
        self.default.as_ref().and_then(Value::as_f64)
    }

    /// A slider's grain. Not a limit: a typed number is only moved into the range, and the hub still judges the value.
    pub fn slider_step(&self) -> f64 {
        if self.kind == FieldKind::Int || self.unit == "degrees" {
            1.0
        } else {
            0.1
        }
    }
}

impl Vocabulary {
    pub fn op(&self, id: &str) -> Option<&OpSpec> {
        self.ops.iter().find(|o| o.id == id)
    }

    /// The ONE operation that wraps the ready-made shape catalogue, found by its fields rather than by name: it is the one with a
    /// `params` field. (Nothing in this app names an operation; the hub's vocabulary does.)
    pub fn shape_op(&self) -> Option<&OpSpec> {
        self.ops.iter().find(|o| o.fields.iter().any(|f| f.kind == FieldKind::Params))
    }
}

impl OpSpec {
    pub fn field(&self, name: &str) -> Option<&Field> {
        self.fields.iter().find(|f| f.name == name)
    }
}

/// A JSON object read with its keys in the order they were written, which `serde_json::Map` does not keep: the hub lists the
/// operations in the order a customer meets them, and that order is the add-step list.
struct Ordered(Vec<(String, Value)>);

impl<'de> Deserialize<'de> for Ordered {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        struct V;
        impl<'de> serde::de::Visitor<'de> for V {
            type Value = Ordered;
            fn expecting(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
                f.write_str("an object")
            }
            fn visit_map<A: serde::de::MapAccess<'de>>(self, mut m: A) -> Result<Ordered, A::Error> {
                let mut out = Vec::new();
                while let Some((k, v)) = m.next_entry::<String, Value>()? {
                    out.push((k, v));
                }
                Ok(Ordered(out))
            }
        }
        d.deserialize_map(V)
    }
}

#[derive(Deserialize)]
struct WireVocabulary {
    schema: Option<i64>,
    max_steps: Option<i64>,
    conventions: Option<Map<String, Value>>,
    variables: Option<Value>,
    steps: Ordered,
}

fn str_of(v: &Value, key: &str) -> String {
    v.get(key).and_then(Value::as_str).unwrap_or("").to_string()
}

fn parse_field(v: &Value) -> Option<Field> {
    let name = v.get("name")?.as_str()?.to_string();
    let kind = FieldKind::from_word(v.get("kind")?.as_str()?);
    let profiles = v
        .get("profiles")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(|p| {
                    let pts = p.get("points");
                    Some(ProfileSpec {
                        kind: p.get("kind")?.as_str()?.to_string(),
                        what: p.get("what").and_then(Value::as_str).unwrap_or("").to_string(),
                        min_points: pts.and_then(|x| x.get("min")).and_then(Value::as_u64).map(|n| n as usize),
                        max_points: pts.and_then(|x| x.get("max")).and_then(Value::as_u64).map(|n| n as usize),
                        extent: pts.and_then(|x| x.get("extent")).and_then(Value::as_f64),
                        fields: p.get("fields").and_then(Value::as_array).map(|f| f.iter().filter_map(parse_field).collect()).unwrap_or_default(),
                    })
                })
                .collect()
        })
        .unwrap_or_default();
    Some(Field {
        label: v.get("what").and_then(Value::as_str).unwrap_or(&name).to_string(),
        name,
        kind,
        required: v.get("required").and_then(Value::as_bool).unwrap_or(false),
        unit: str_of(v, "unit"),
        min: v.get("min").and_then(Value::as_f64),
        max: v.get("max").and_then(Value::as_f64),
        choices: v.get("choices").and_then(Value::as_array).map(|a| a.iter().filter_map(|c| c.as_str().map(str::to_string)).collect()).unwrap_or_default(),
        default: v.get("default").cloned(),
        profiles,
        sketch: v.get("sketch").and_then(sketch_edit::Spec::parse),
    })
}

/// `GET /v1/cad/vocabulary`, from the bytes the hub sent (the order of the operations is read from the text).
pub fn parse_vocabulary(bytes: &[u8]) -> Result<Vocabulary, String> {
    let bad = |why: &str| format!("{CANT_OPEN_TITLE}: the hub's list of steps could not be read ({why}).");
    let w: WireVocabulary = serde_json::from_slice(bytes).map_err(|_| bad("it was not a list of steps"))?;
    let ops: Vec<OpSpec> = w
        .steps
        .0
        .iter()
        .filter_map(|(id, o)| {
            Some(OpSpec {
                id: id.clone(),
                what: o.get("what").and_then(Value::as_str).unwrap_or(id).to_string(),
                fields: o.get("fields")?.as_array()?.iter().filter_map(parse_field).collect(),
                first_only: o.get("first_only").and_then(Value::as_bool).unwrap_or(false),
                only_step: o.get("only_step").and_then(Value::as_bool).unwrap_or(false),
            })
        })
        .collect();
    if ops.is_empty() {
        return Err(bad("it listed no kinds of step"));
    }
    Ok(Vocabulary {
        schema: w.schema.unwrap_or(1),
        max_steps: w.max_steps.filter(|n| *n > 0).unwrap_or(60) as usize,
        axes: w.conventions.as_ref().and_then(|c| c.get("axes")).and_then(Value::as_str).map(str::to_string),
        ops,
        variables: variables::VarSpec::parse(w.variables.as_ref()),
    })
}

// ------------------------------------------------------------------------------------- the part document

/// Two JSON values are the same design if they are the same numbers and words, whatever the numbers' spelling (`40` and `40.0`) and
/// whatever order an object's keys were written in. The hub writes `40.0`; this app writes `40`; neither is a change.
pub fn same(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Number(x), Value::Number(y)) => x.as_f64() == y.as_f64(),
        (Value::Array(x), Value::Array(y)) => x.len() == y.len() && x.iter().zip(y).all(|(p, q)| same(p, q)),
        (Value::Object(x), Value::Object(y)) => x.len() == y.len() && x.iter().all(|(k, v)| y.get(k).map(|w| same(v, w)).unwrap_or(false)),
        _ => a == b,
    }
}

pub fn empty_doc(schema: i64) -> Value {
    json!({ "schema": schema, "name": "", "ops": [] })
}

pub fn ops_of(doc: &Value) -> &[Value] {
    doc.get("ops").and_then(Value::as_array).map(Vec::as_slice).unwrap_or(&[])
}

pub fn ops_mut(doc: &mut Value) -> &mut Vec<Value> {
    if !doc.get("ops").map(Value::is_array).unwrap_or(false) {
        doc["ops"] = Value::Array(vec![]);
    }
    doc["ops"].as_array_mut().expect("just made an array")
}

pub fn step_id(step: &Value) -> &str {
    step.get("id").and_then(Value::as_str).unwrap_or("")
}

pub fn name_of(doc: &Value) -> String {
    doc.get("name").and_then(Value::as_str).unwrap_or("").to_string()
}

fn position(doc: &Value, id: &str) -> Option<usize> {
    ops_of(doc).iter().position(|s| step_id(s) == id)
}

fn step<'a>(doc: &'a Value, id: &str) -> Option<&'a Value> {
    ops_of(doc).iter().find(|s| step_id(s) == id)
}

/// An id for a new step: the operation's own name, then `_2`, `_3`, ... in the shape the hub accepts (the phone's `freshID`).
pub fn fresh_id(doc: &Value, base: &str) -> String {
    let mut stem: String = base.to_lowercase().chars().map(|c| if (c.is_ascii_alphanumeric() || c == '_') && c.is_ascii() { c } else { '_' }).take(24).collect();
    if stem.is_empty() || !stem.chars().next().map(|c| c.is_ascii_alphabetic()).unwrap_or(false) {
        stem = format!("step{stem}");
    }
    let taken: Vec<&str> = ops_of(doc).iter().map(step_id).collect();
    if !taken.contains(&stem.as_str()) {
        return stem;
    }
    let mut n = 2;
    while taken.contains(&format!("{stem}_{n}").as_str()) {
        n += 1;
    }
    format!("{stem}_{n}")
}

/// What a field starts as. A default the hub gave wins. Otherwise a required field gets something in range; an optional field with
/// no default is left out (the phone's `starter`).
pub fn starter(f: &Field) -> Option<Value> {
    if let Some(d) = &f.default {
        return Some(d.clone());
    }
    if !f.required {
        return None;
    }
    let number = |x: f64| num_json(f.clamp(x));
    match f.kind {
        FieldKind::Num | FieldKind::Int => Some(number(STARTING_GUESS)),
        FieldKind::Vec2 => Some(json!([number(0.0), number(0.0)])),
        FieldKind::Vec3 => Some(json!([number(STARTING_GUESS), number(STARTING_GUESS), number(STARTING_GUESS)])),
        FieldKind::Choice => f.choices.first().map(|c| Value::String(c.clone())),
        FieldKind::Text => Some(Value::String(String::new())),
        FieldKind::Bool => Some(Value::Bool(false)),
        FieldKind::Profile => Some(Profile::starter().value()),
        // A sketch takes the hub's default (a fully defined rectangle), above; with none there is nothing to start from.
        FieldKind::Sketch | FieldKind::Asset | FieldKind::Params | FieldKind::Other(_) => None,
    }
}

/// A step with every field the hub has a default for, and a starting value for each field it REQUIRES and gives no default for.
/// `shape` is for the one operation that wraps the shape catalogue: which shape, and its settings (the phone's `newStep`).
pub fn new_step(doc: &Value, op: &OpSpec, shape: Option<(&str, &Map<String, Value>)>) -> Value {
    let mut s = Map::new();
    for f in &op.fields {
        if f.kind == FieldKind::Params {
            if let Some((_, params)) = shape {
                s.insert(f.name.clone(), Value::Object(params.clone()));
            }
            continue;
        }
        if f.name == "kind" {
            if let Some((kind, _)) = shape {
                s.insert(f.name.clone(), Value::String(kind.to_string()));
                continue;
            }
        }
        if let Some(v) = starter(f) {
            s.insert(f.name.clone(), v);
        }
    }
    s.insert("id".into(), Value::String(fresh_id(doc, &op.id)));
    s.insert("op".into(), Value::String(op.id.clone()));
    Value::Object(s)
}

// ------------------------------------------------------------------------------------- an outline

/// One of the outlines a `prism` step takes, as the hub's document holds it (the phone's `CadProfile`).
#[derive(Debug, Clone, PartialEq)]
pub struct Profile {
    pub kind: String,
    pub points: Vec<[f64; 2]>,
    pub numbers: std::collections::BTreeMap<String, f64>,
}

const POLYGON: &str = "polygon";

impl Profile {
    /// The first outline a new prism has: a square to look at and reshape.
    pub fn starter() -> Profile {
        Profile { kind: POLYGON.into(), points: vec![[-15.0, -15.0], [15.0, -15.0], [15.0, 15.0], [-15.0, 15.0]], numbers: Default::default() }
    }

    pub fn read(v: Option<&Value>) -> Option<Profile> {
        let o = v?.as_object()?;
        let kind = o.get("kind")?.as_str()?.to_string();
        let numbers = o.iter().filter(|(k, _)| *k != "kind" && *k != "points").filter_map(|(k, v)| v.as_f64().map(|n| (k.clone(), n))).collect();
        let points = o.get("points").and_then(Value::as_array).map(|a| a.iter().filter_map(|p| Some([p.get(0)?.as_f64()?, p.get(1)?.as_f64()?])).collect()).unwrap_or_default();
        Some(Profile { kind, points, numbers })
    }

    pub fn value(&self) -> Value {
        let mut o = Map::new();
        o.insert("kind".into(), Value::String(self.kind.clone()));
        if self.kind == POLYGON {
            o.insert("points".into(), Value::Array(self.points.iter().map(|p| json!([num_json(p[0]), num_json(p[1])])).collect()));
        } else {
            for (k, n) in &self.numbers {
                o.insert(k.clone(), num_json(*n));
            }
        }
        Value::Object(o)
    }

    /// Switching kind keeps what carries over, and starts the new kind from an outline of about the same size so the part does not
    /// jump to something unrelated. `fields` are the new kind's numbers as the hub published them: a number with a default starts
    /// there, and every number is moved into its range.
    pub fn switched(&self, to: &str, fields: &[Field]) -> Profile {
        if to == self.kind {
            return self.clone();
        }
        if to == POLYGON {
            return if self.points.is_empty() { Profile::starter() } else { Profile { kind: POLYGON.into(), points: self.points.clone(), numbers: Default::default() } };
        }
        let xs: Vec<f64> = self.points.iter().map(|p| p[0]).collect();
        let ys: Vec<f64> = self.points.iter().map(|p| p[1]).collect();
        let span = |v: &[f64]| v.iter().cloned().fold(f64::MIN, f64::max) - v.iter().cloned().fold(f64::MAX, f64::min);
        let (w, d) = if self.points.is_empty() { (0.0, 0.0) } else { (span(&xs), span(&ys)) };
        let across = [w, d, self.numbers.get("diameter").copied().unwrap_or(0.0), self.numbers.get("width").copied().unwrap_or(0.0), 10.0].into_iter().fold(f64::MIN, f64::max);
        let carried = |name: &str| -> Option<f64> {
            match name {
                "sides" => Some(self.numbers.get("sides").copied().unwrap_or(6.0)),
                "diameter" => Some(across),
                "width" => Some(self.numbers.get("width").copied().unwrap_or(if w > 0.0 { w } else { across })),
                "depth" => Some(self.numbers.get("depth").copied().unwrap_or(if d > 0.0 { d } else { across })),
                "radius" => Some(self.numbers.get("radius").copied().unwrap_or(0.0)),
                _ => None,
            }
        };
        let mut out = std::collections::BTreeMap::new();
        for f in fields {
            let n = carried(&f.name).or(f.default_number()).or(f.min).unwrap_or(0.0);
            out.insert(f.name.clone(), f.clamp(n));
        }
        Profile { kind: to.to_string(), points: vec![], numbers: out }
    }
}

// ------------------------------------------------------------------------------------- what a step says about itself

/// What the step IS. A ready-made shape is named by the catalogue the hub published ("Spur gear"); anything else by the hub's own
/// phrase for the operation ("a box" -> "A box").
pub fn title_of(step: &Value, op: Option<&OpSpec>, catalogue: Option<&shapes::Catalogue>) -> String {
    let op_id = str_of(step, "op");
    if op_id.is_empty() {
        return "A step".to_string();
    }
    if let (Some(kind), Some(cat)) = (step.get("kind").and_then(Value::as_str), catalogue) {
        if op.map(|o| o.field("kind").is_some() && o.fields.iter().any(|f| f.kind == FieldKind::Params)).unwrap_or(false) {
            if let Some(s) = cat.shape(kind) {
                return s.name.clone();
            }
        }
    }
    match op {
        Some(o) => capitalised(&o.what),
        None => op_id,
    }
}

fn is_cut(step: &Value) -> bool {
    step.get("mode").and_then(Value::as_str) == Some("cut")
}

/// "size 40 × 30 × 20 mm · corner rounding 2 mm": the numbers worth seeing in a list row. A field still at the hub's default is left
/// out, unless the hub requires it, so the row shows what the customer actually chose.
pub fn facts_of(step: &Value, op: Option<&OpSpec>) -> String {
    let Some(op) = op else { return String::new() };
    let mut parts = Vec::new();
    for f in op.fields.iter().filter(|f| !["mode", "kind", "params"].contains(&f.name.as_str())) {
        let Some(v) = step.get(&f.name) else { continue };
        if !f.required && f.default.as_ref().map(|d| same(d, v)).unwrap_or(false) {
            continue;
        }
        if let Some(t) = format_value(v, f) {
            parts.push(format!("{} {t}", f.label));
        }
    }
    parts.join(" \u{00B7} ")
}

fn unit_suffix(f: &Field) -> String {
    match f.unit.as_str() {
        "degrees" => "\u{00B0}".to_string(),
        "" => String::new(),
        u => format!(" {u}"),
    }
}

fn format_value(v: &Value, f: &Field) -> Option<String> {
    let unit = unit_suffix(f);
    match f.kind {
        FieldKind::Num | FieldKind::Int => v.as_f64().map(|n| format!("{}{unit}", number_text(n))),
        FieldKind::Vec2 | FieldKind::Vec3 => {
            let a = v.as_array()?;
            Some(format!("{}{unit}", a.iter().filter_map(Value::as_f64).map(number_text).collect::<Vec<_>>().join(" \u{00D7} ")))
        }
        FieldKind::Bool => Some(if v.as_bool() == Some(true) { "on" } else { "off" }.to_string()),
        FieldKind::Choice => v.as_str().map(str::to_string),
        FieldKind::Text => v.as_str().map(|s| format!("\u{201C}{s}\u{201D}")),
        FieldKind::Asset => v.as_str().filter(|s| !s.is_empty()).map(|_| "chosen".to_string()),
        FieldKind::Profile => profile_text(v),
        FieldKind::Sketch => v.is_object().then(|| sketch_edit::summary(v)),
        FieldKind::Params | FieldKind::Other(_) => None,
    }
}

/// "5 points, 30 × 30 mm", "6 sides, 20 mm across", "40 × 30 mm".
fn profile_text(v: &Value) -> Option<String> {
    let p = Profile::read(Some(v))?;
    let n = |k: &str| number_text(p.numbers.get(k).copied().unwrap_or(0.0));
    Some(match p.kind.as_str() {
        POLYGON => match polygon_size(&p.points) {
            Some((w, h)) => format!("{} points, {} \u{00D7} {} mm", p.points.len(), number_text(w.round()), number_text(h.round())),
            None => format!("{} points", p.points.len()),
        },
        "regular_polygon" => format!("{} sides, {} mm across", n("sides"), n("diameter")),
        "rounded_rect" => format!("{} \u{00D7} {} mm", n("width"), n("depth")),
        other => other.to_string(),
    })
}

fn polygon_size(points: &[[f64; 2]]) -> Option<(f64, f64)> {
    if points.is_empty() {
        return None;
    }
    let span = |i: usize| points.iter().map(|p| p[i]).fold(f64::MIN, f64::max) - points.iter().map(|p| p[i]).fold(f64::MAX, f64::min);
    Some((span(0), span(1)))
}

// ------------------------------------------------------------------------------------- the views

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct StepRow {
    pub id: String,
    pub number: usize,
    pub title: String,
    pub facts: String,
    pub cuts: bool,
    pub can_up: bool,
    pub can_down: bool,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct OpChoice {
    pub id: String,
    pub title: String,
    /// The names of its fields, as the second line.
    pub fields: String,
    /// This is the kind that starts from a ready-made shape: the window asks which shape first.
    pub needs_shape: bool,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct Heading {
    pub kind: &'static str,
    pub label: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct TextRow {
    pub kind: &'static str,
    pub name: String,
    pub label: String,
    pub value: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct KindChoice {
    pub kind: String,
    pub what: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ProfileRow {
    pub kind: &'static str,
    pub name: String,
    pub label: String,
    pub profile_kind: String,
    pub kinds: Vec<KindChoice>,
    /// "5 points, 30 × 30 mm", for a drawn outline.
    pub summary: Option<String>,
    pub points: Vec<[f64; 2]>,
    /// The numbers of a many-sided shape or a rounded rectangle, one row each.
    pub numbers: Vec<shapes::Row>,
    pub drawable: bool,
    pub edit_label: &'static str,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct AssetRow {
    pub kind: &'static str,
    pub name: String,
    pub label: String,
    pub chosen: bool,
    /// Set when a picture cannot be chosen yet: it is kept with a design, and there is none.
    pub needs_design: Option<&'static str>,
}

/// A sketch field in a step's form: what is drawn, a miniature, and the button that opens the editor. Carries the value and the
/// hub's description of the field, so the window shows exactly what the hub sent.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SketchRow {
    pub kind: &'static str,
    pub name: String,
    pub label: String,
    /// "4 lines · 7 rules".
    pub summary: String,
    pub drawing: Vec<Vec<[f64; 2]>>,
    /// The hub's words for which way is which on this sketch.
    pub axes: String,
    pub side: bool,
    /// The hub's sentence for what this sketch must be ("exactly one closed outline", "one open line ...").
    pub shape_note: Option<String>,
    pub edit_label: &'static str,
    pub value: Value,
    pub spec: sketch_edit::Spec,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct OtherRow {
    pub kind: &'static str,
    pub label: String,
    pub note: String,
}

/// One row of a step's form. The number, toggle and choice rows are the shape editor's own, so the window draws them with the
/// same components.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(untagged)]
pub enum CadRow {
    Shape(shapes::Row),
    Heading(Heading),
    Text(TextRow),
    Profile(ProfileRow),
    Asset(AssetRow),
    Sketch(SketchRow),
    Other(OtherRow),
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ShapeCard {
    pub label: String,
    pub name: String,
    pub blurb: String,
    pub can_change: bool,
    /// Said when the shape library is not available: the step is kept as it is.
    pub note: Option<&'static str>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct StepEditor {
    pub id: String,
    pub title: String,
    pub what: String,
    pub cuts: bool,
    /// The rows of the step, `mode` (add or cut) first.
    pub rows: Vec<CadRow>,
    pub shape: Option<ShapeCard>,
    /// The chosen ready-made shape's own settings, grouped as the shape editor groups them.
    pub shape_groups: Vec<shapes::Group>,
    pub shape_id: Option<String>,
    pub axes: Option<String>,
    pub note: Option<shapes::Note>,
    /// The numbers that can follow a variable, and the formula each follows now. Empty when the hub has no variables.
    pub links: Vec<variables::LinkChip>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SaveBar {
    pub can_save: bool,
    pub reason: Option<String>,
    /// The reason is drawn only once there is something to blame it on: an empty name box on a fresh screen is not an accusation.
    pub show_reason: bool,
    pub button: &'static str,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct VersionRow {
    pub id: String,
    pub title: String,
    pub shown: bool,
    pub size_text: Option<String>,
    pub intent: Option<String>,
    pub problem: Option<String>,
    pub can_revert: bool,
    /// Said BEFORE going back, when that would throw away steps changed since the last save.
    pub revert_warning: Option<&'static str>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Version {
    pub id: String,
    pub seq: Option<u64>,
    pub intent: Option<String>,
    pub size_mm: Option<Vec<f64>>,
    pub ok: bool,
    pub problem: Option<String>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct CheckRow {
    pub check: String,
    /// "pass", "fail" or "unknown": "I could not tell" is a different thing from a failure and is not drawn as one.
    pub state: &'static str,
    pub sentence: String,
}

/// The hub's account of the saved version: its size, its own sentence about whether it will print, and its checks.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SavedCard {
    pub name: String,
    pub size_text: Option<String>,
    pub volume_text: Option<String>,
    pub summary: Option<String>,
    pub checks: Vec<CheckRow>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Actions {
    /// The formats the hub can export this version in, as the labels on the menu: "STL", "3MF".
    pub formats: Vec<FormatChoice>,
    /// Said when there are unsaved changes: these three act on the saved version.
    pub uses_saved_note: Option<&'static str>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct FormatChoice {
    pub format: String,
    pub label: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct WorkbenchView {
    pub title: String,
    pub design_id: Option<String>,
    pub head: Option<String>,
    pub is_new: bool,
    pub name: String,
    pub steps: Vec<StepRow>,
    pub step_count_text: Option<String>,
    pub empty_text: Option<&'static str>,
    pub can_add: bool,
    /// Why nothing can be added, when the design's one step is the whole design (a logo).
    pub add_note: Option<String>,
    pub ops: Vec<OpChoice>,
    pub ops_title: String,
    pub selected: Option<String>,
    pub editor: Option<StepEditor>,
    pub save: SaveBar,
    pub dirty: bool,
    /// A save, a go-back or a hand-off is on its way: the steps cannot be changed until it answers.
    pub busy: bool,
    /// Bumps whenever the steps change, so the window knows to ask for a fresh picture.
    pub generation: u64,
    pub can_preview: bool,
    pub not_saved_note: &'static str,
    /// Said after a save or a go-back; cleared by the next change.
    pub note: Option<String>,
    /// The hub's own sentence for why the last save or go-back was refused. Nothing was saved.
    pub problem: Option<String>,
    pub saved: Option<SavedCard>,
    pub actions: Option<Actions>,
    pub versions: Vec<VersionRow>,
    pub versions_problem: Option<String>,
    /// The variables card; None when the hub does not offer variables.
    pub variables: Option<variables::VariablesCard>,
}

// ------------------------------------------------------------------------------------- the session

/// What the feature remembers between calls: the draft, what it was when last saved, and what the hub said about the saved
/// version. The window holds none of it.
#[derive(Default)]
pub struct Session {
    pub vocabulary: Option<Vocabulary>,
    pub design: Option<String>,
    pub head: Option<String>,
    /// The steps as of the last save (or as opened). `None` for a design never saved.
    pub base: Option<Value>,
    pub draft: Value,
    pub versions: Vec<Version>,
    pub versions_problem: Option<String>,
    pub saved: Option<SavedCard>,
    pub formats: Vec<String>,
    pub note: Option<String>,
    pub problem: Option<String>,
    pub param_note: Option<shapes::Note>,
    /// A save, a go-back or a hand-off is in flight. A second press while it is gives the sentence and sends nothing.
    pub busy: bool,
    pub generation: u64,
    pub time_polls: u32,
    pub(crate) previews: HashMap<String, shapes::Ready>,
    pub(crate) preview_order: Vec<String>,
    /// A version already handed to the Slice screen: its place in the hub's Library, so a second click uploads nothing.
    pub(crate) sliced: HashMap<String, SlicePath>,
    /// What the hub worked each variable out to for the saved version (`Revision.variables`).
    pub evaluated: Vec<Value>,
    /// The sketch being edited, when the editor is open.
    pub sketch: Option<sketch_edit::Editor>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SlicePath {
    pub path: String,
    pub name: String,
}

impl Session {
    pub fn is_open(&self) -> bool {
        self.vocabulary.is_some() && self.draft.is_object()
    }

    /// A different design (or a blank one) is now open: everything about the last one is dropped.
    pub fn reset(&mut self, vocabulary: Vocabulary) {
        let schema = vocabulary.schema;
        *self = Session { vocabulary: Some(vocabulary), draft: empty_doc(schema), ..Session::default() };
    }

    pub fn changed(&mut self) {
        self.generation += 1;
        self.note = None;
        self.problem = None;
        self.param_note = None;
    }

    pub fn is_existing(&self) -> bool {
        self.design.is_some() && self.base.is_some()
    }

    /// Has anything changed since the last save? For a design never saved: is there anything in it to lose?
    pub fn dirty(&self) -> bool {
        match &self.base {
            Some(b) => !same(&trimmed(b), &trimmed(&self.draft)),
            None => !ops_of(&self.draft).is_empty() || !name_of(&self.draft).trim().is_empty(),
        }
    }

    pub fn at_step_limit(&self) -> bool {
        self.vocabulary.as_ref().map(|v| ops_of(&self.draft).len() >= v.max_steps).unwrap_or(false)
    }

    /// Why Save is off, in words, or None when it is on. Only things the app can know without asking the hub.
    pub fn cannot_save_because(&self) -> Option<String> {
        if name_of(&self.draft).trim().is_empty() {
            return Some(NEEDS_A_NAME.to_string());
        }
        if ops_of(&self.draft).is_empty() {
            return Some(NEEDS_A_STEP.to_string());
        }
        if self.busy {
            return Some(SAVING.to_string());
        }
        if let Some(b) = &self.base {
            if self.design.is_some() && same(&trimmed(b), &trimmed(&self.draft)) {
                return Some(NOTHING_CHANGED.to_string());
            }
        }
        None
    }

    /// Remember a preview, forgetting the oldest beyond the limit.
    pub fn remember(&mut self, key: &str, r: shapes::Ready) {
        self.previews.insert(key.to_string(), r);
        self.preview_order.retain(|k| k != key);
        self.preview_order.push(key.to_string());
        if self.preview_order.len() > MEMORY_LIMIT {
            let oldest = self.preview_order.remove(0);
            self.previews.remove(&oldest);
        }
    }
}

fn with_name(doc: &Value, name: &str) -> Value {
    let mut d = doc.clone();
    d["name"] = Value::String(name.to_string());
    d
}

/// The draft as it would be sent: the name without stray spaces.
fn trimmed(doc: &Value) -> Value {
    with_name(doc, name_of(doc).trim())
}

/// The part document the hub is sent to build or save.
pub fn document(session: &Session) -> Value {
    trimmed(&session.draft)
}

/// The part document the live picture is asked for: a blank name is not a reason for the picture to say no.
pub fn preview_document(session: &Session) -> Value {
    let mut d = trimmed(&session.draft);
    if name_of(&d).is_empty() {
        d["name"] = Value::String("Preview".to_string());
    }
    d
}

/// The body of `POST /v1/cad/preview` for the steps as they stand, and the key a remembered picture is filed under.
pub fn preview_body(session: &Session) -> Value {
    let mut b = json!({ "part": preview_document(session) });
    if let Some(id) = &session.design {
        b["design"] = Value::String(id.clone());
    }
    b
}

/// The body of `POST /v1/cad/designs`: a design that has never been saved.
pub fn create_body(session: &Session) -> Value {
    json!({ "part": document(session), "intent": "Built step by step." })
}

/// The body of `POST /v1/cad/designs/{id}/revisions`: the whole step list as it now stands, as ONE new version of the design.
pub fn revise_body(session: &Session) -> Option<Value> {
    let parent = session.head.clone()?;
    let doc = document(session);
    let mut change = json!({ "type": "replace", "ops": ops_of(&doc), "name": name_of(&doc) });
    // An editor that knows about variables sends them and the links whole with the steps. A design that had them and now has
    // none sends empty ones, so removing the last variable is saved too (a key left out would keep what the design had).
    let had = session.base.as_ref().map(|b| b.get("variables").is_some() || b.get("links").is_some()).unwrap_or(false);
    if doc.get("variables").is_some() || doc.get("links").is_some() || had {
        change["variables"] = Value::Array(variables::list(&doc));
        change["links"] = Value::Object(variables::links(&doc));
    }
    Some(json!({ "parent": parent, "change": change }))
}

/// The body of `POST /v1/cad/designs/{id}/revert`.
pub fn revert_body(to: &str) -> Value {
    json!({ "to": to })
}

fn save_bar(s: &Session) -> SaveBar {
    let reason = s.cannot_save_because();
    let named = !name_of(&s.draft).trim().is_empty();
    let started = !ops_of(&s.draft).is_empty();
    SaveBar {
        can_save: reason.is_none(),
        show_reason: reason.is_some() && (named || started) && !s.busy,
        reason,
        button: if s.busy {
            SAVING
        } else if s.is_existing() {
            "Save"
        } else {
            "Save design"
        },
    }
}

fn version_rows(s: &Session) -> Vec<VersionRow> {
    if s.versions.len() < 2 && s.versions_problem.is_none() {
        return vec![];
    }
    let dirty = s.dirty();
    s.versions
        .iter()
        .map(|v| {
            let shown = s.head.as_deref() == Some(v.id.as_str());
            VersionRow {
                id: v.id.clone(),
                title: format!("Version {}", v.seq.map(|n| n.to_string()).unwrap_or_else(|| v.id.clone())),
                shown,
                size_text: v.size_mm.as_deref().and_then(|d| (d.len() == 3).then(|| format!("{} mm", d.iter().map(|x| number_text((x * 10.0).round() / 10.0)).collect::<Vec<_>>().join(" \u{00D7} ")))),
                intent: v.intent.clone().filter(|i| !i.is_empty()),
                problem: v.problem.clone().filter(|p| !p.is_empty()),
                can_revert: v.ok && !shown && !s.busy,
                revert_warning: (dirty && v.ok && !shown).then_some(REVERT_LOSES_EDITS),
            }
        })
        .collect()
}

/// Everything the window draws, from the session. `catalogue` is the hub's shape library, when it has been read.
pub fn view(s: &Session, catalogue: Option<&shapes::Catalogue>, selected: Option<&str>) -> WorkbenchView {
    let voc = s.vocabulary.as_ref();
    let draft = &s.draft;
    let ops = ops_of(draft);
    let selected = selected.filter(|id| position(draft, id).is_some()).map(str::to_string);
    let steps: Vec<StepRow> = ops
        .iter()
        .enumerate()
        .map(|(i, st)| {
            let op = voc.and_then(|v| v.op(&str_of(st, "op")));
            StepRow {
                id: step_id(st).to_string(),
                number: i + 1,
                title: title_of(st, op, catalogue),
                facts: facts_of(st, op),
                cuts: is_cut(st),
                can_up: i > 0,
                can_down: i + 1 < ops.len(),
            }
        })
        .collect();
    let shape_op = voc.and_then(Vocabulary::shape_op).map(|o| o.id.clone());
    let op_list: Vec<OpChoice> = voc
        .map(|v| {
            v.ops
                .iter()
                .filter(|o| add_refusal(v, draft, o).is_none())
                .map(|o| OpChoice {
                    id: o.id.clone(),
                    title: capitalised(&o.what),
                    fields: o.fields.iter().filter(|f| f.kind != FieldKind::Params).map(|f| f.label.clone()).collect::<Vec<_>>().join(", "),
                    needs_shape: Some(&o.id) == shape_op.as_ref(),
                })
                .collect()
        })
        .unwrap_or_default();
    let name = name_of(draft);
    let editor = selected.as_deref().and_then(|id| step_editor(s, catalogue, id));
    let existing = s.is_existing();
    let head_name = name.trim();
    WorkbenchView {
        title: if existing && !head_name.is_empty() { head_name.to_string() } else { "Design by steps".to_string() },
        design_id: s.design.clone(),
        head: s.head.clone(),
        is_new: !existing,
        name,
        step_count_text: voc.map(|v| format!("{} of {}", ops.len(), v.max_steps)),
        empty_text: ops.is_empty().then_some("A design is a list of steps, built in order. Add the first one."),
        can_add: voc.is_some() && !s.at_step_limit() && !op_list.is_empty(),
        add_note: voc.and_then(|v| {
            ops.iter().filter_map(|st| v.op(&str_of(st, "op"))).find(|o| o.only_step).map(|o| format!("{} is the whole design, so no other step can go with it.", capitalised(&o.what)))
        }),
        ops_title: format!("{} kinds of step", op_list.len()),
        ops: op_list,
        steps,
        selected,
        editor,
        save: save_bar(s),
        dirty: s.dirty(),
        busy: s.busy,
        generation: s.generation,
        can_preview: !ops.is_empty(),
        not_saved_note: NOT_SAVED_NOTE,
        note: s.note.clone(),
        problem: s.problem.clone(),
        saved: s.saved.clone(),
        actions: (existing && s.head.is_some()).then(|| Actions {
            formats: (if s.formats.is_empty() { vec!["stl".to_string()] } else { s.formats.clone() }).into_iter().map(|f| FormatChoice { label: f.to_uppercase(), format: f }).collect(),
            uses_saved_note: s.dirty().then_some(USES_SAVED),
        }),
        versions: version_rows(s),
        versions_problem: s.versions_problem.clone(),
        variables: voc.and_then(|v| v.variables.as_ref()).map(|spec| variables::card(spec, draft, &s.evaluated)),
    }
}

// ------------------------------------------------------------------------------------- a step's form

fn number_row(name: String, label: &str, unit: &str, f: &Field, value: f64, default: Option<f64>) -> shapes::Row {
    let (min, max) = (f.min.unwrap_or(-100_000.0), f.max.unwrap_or(100_000.0));
    let shown_label = capitalised(label);
    shapes::Row::Number {
        name,
        label: shown_label,
        help: String::new(),
        value,
        value_text: with_unit(value, unit),
        min,
        max,
        min_text: with_unit(min, unit),
        max_text: with_unit(max, unit),
        step: f.slider_step(),
        edit_text: number_text(value),
        is_default: default.map(|d| d == value).unwrap_or(true),
        reset_label: format!("Reset {label} to {}", with_unit(default.unwrap_or(value), unit)),
    }
}

fn choice_row(name: String, label: &str, f: &Field, value: String) -> shapes::Row {
    shapes::Row::Choice {
        name,
        label: capitalised(label),
        help: String::new(),
        value,
        choices: f.choices.iter().map(|c| shapes::Choice { value: c.clone(), label: capitalised(c) }).collect(),
        segmented: f.choices.len() <= 3,
    }
}

fn field_rows(f: &Field, step: &Value, has_design: bool) -> Vec<CadRow> {
    let value = step.get(&f.name);
    match &f.kind {
        FieldKind::Num | FieldKind::Int => {
            let v = value.and_then(Value::as_f64).or(f.default_number()).or(f.min).unwrap_or(0.0);
            vec![CadRow::Shape(number_row(f.name.clone(), &f.label, &f.unit, f, v, f.default_number()))]
        }
        FieldKind::Vec2 | FieldKind::Vec3 => {
            let axes = ["X", "Y", "Z"];
            let have = value.and_then(Value::as_array);
            let dflt = f.default.as_ref().and_then(Value::as_array);
            let mut rows = vec![CadRow::Heading(Heading { kind: "heading", label: capitalised(&f.label) })];
            for i in 0..f.arity() {
                let v = have.and_then(|a| a.get(i)).and_then(Value::as_f64).or(dflt.and_then(|a| a.get(i)).and_then(Value::as_f64)).or(f.min).unwrap_or(0.0);
                let d = dflt.and_then(|a| a.get(i)).and_then(Value::as_f64);
                rows.push(CadRow::Shape(number_row(format!("{}#{i}", f.name), &format!("{}, {}", f.label, axes[i]), &f.unit, f, v, d)));
            }
            rows
        }
        FieldKind::Bool => vec![CadRow::Shape(shapes::Row::Toggle {
            name: f.name.clone(),
            label: capitalised(&f.label),
            help: String::new(),
            on: value.and_then(Value::as_bool).unwrap_or(false),
        })],
        FieldKind::Choice => {
            let v = value.and_then(Value::as_str).or(f.default.as_ref().and_then(Value::as_str)).or(f.choices.first().map(String::as_str)).unwrap_or("").to_string();
            vec![CadRow::Shape(choice_row(f.name.clone(), &f.label, f, v))]
        }
        FieldKind::Text => vec![CadRow::Text(TextRow { kind: "text", name: f.name.clone(), label: capitalised(&f.label), value: value.and_then(Value::as_str).unwrap_or("").to_string() })],
        FieldKind::Profile => vec![CadRow::Profile(profile_row(f, value))],
        FieldKind::Sketch => match (&f.sketch, value.filter(|v| v.is_object()).or(f.default.as_ref())) {
            (Some(spec), Some(v)) => vec![CadRow::Sketch(SketchRow {
                kind: "sketch",
                name: f.name.clone(),
                label: capitalised(&f.label),
                summary: sketch_edit::summary(v),
                drawing: sketch_edit::drawing(v),
                axes: spec.axes.clone(),
                side: spec.is_side(),
                shape_note: spec.shape_note.clone(),
                edit_label: "Edit the sketch",
                value: v.clone(),
                spec: spec.clone(),
            })],
            _ => vec![CadRow::Other(OtherRow { kind: "other", label: capitalised(&f.label), note: format!("This kind of setting (sketch) {UNSUPPORTED_FIELD}") })],
        },
        FieldKind::Asset => vec![CadRow::Asset(AssetRow {
            kind: "asset",
            name: f.name.clone(),
            label: capitalised(&f.label),
            chosen: value.and_then(Value::as_str).map(|s| !s.is_empty()).unwrap_or(false),
            needs_design: (!has_design).then_some(NO_PICTURE_YET),
        })],
        FieldKind::Params => vec![],
        FieldKind::Other(raw) => vec![CadRow::Other(OtherRow { kind: "other", label: capitalised(&f.label), note: format!("This kind of setting ({raw}) {UNSUPPORTED_FIELD}") })],
    }
}

fn profile_spec<'a>(f: &'a Field, kind: &str) -> Option<&'a ProfileSpec> {
    f.profiles.iter().find(|p| p.kind == kind)
}

fn profile_row(f: &Field, value: Option<&Value>) -> ProfileRow {
    let p = Profile::read(value).unwrap_or_else(Profile::starter);
    let spec = profile_spec(f, &p.kind);
    let numbers = spec
        .map(|s| {
            s.fields
                .iter()
                .filter(|g| g.is_number())
                .map(|g| {
                    let v = p.numbers.get(&g.name).copied().or(g.default_number()).or(g.min).unwrap_or(0.0);
                    number_row(format!("{}@{}", f.name, g.name), &g.label, &g.unit, g, v, g.default_number())
                })
                .collect()
        })
        .unwrap_or_default();
    ProfileRow {
        kind: "profile",
        name: f.name.clone(),
        label: capitalised(&f.label),
        kinds: f.profiles.iter().map(|k| KindChoice { kind: k.kind.clone(), what: capitalised(&k.what) }).collect(),
        summary: (p.kind == POLYGON).then(|| profile_text(&p.value())).flatten(),
        points: if p.kind == POLYGON { p.points.clone() } else { vec![] },
        drawable: p.kind == POLYGON,
        numbers,
        profile_kind: p.kind,
        edit_label: "Draw the outline",
    }
}

fn step_editor(s: &Session, catalogue: Option<&shapes::Catalogue>, id: &str) -> Option<StepEditor> {
    let st = step(&s.draft, id)?;
    let voc = s.vocabulary.as_ref()?;
    let op = voc.op(&str_of(st, "op"));
    let title = title_of(st, op, catalogue);
    let Some(op) = op else {
        // The hub no longer lists this operation. Say so rather than showing an empty screen.
        return Some(StepEditor {
            id: id.to_string(),
            title,
            what: "Your Mac does not offer this kind of step any more, so it cannot be edited here. It can still be removed.".to_string(),
            cuts: is_cut(st),
            rows: vec![],
            shape: None,
            shape_groups: vec![],
            shape_id: None,
            axes: None,
            note: None,
            links: vec![],
        });
    };
    let has_design = s.design.is_some();
    let mut rows = Vec::new();
    if let Some(mode) = op.field("mode").filter(|m| m.kind == FieldKind::Choice) {
        rows.extend(field_rows(mode, st, has_design));
    }
    for f in op.fields.iter().filter(|f| !["mode", "kind", "params"].contains(&f.name.as_str())) {
        rows.extend(field_rows(f, st, has_design));
    }
    let is_shape_step = op.fields.iter().any(|f| f.kind == FieldKind::Params);
    let kind = st.get("kind").and_then(Value::as_str).unwrap_or("").to_string();
    let (mut shape, mut groups, mut shape_id) = (None, vec![], None);
    if is_shape_step {
        let spec = catalogue.and_then(|c| c.shape(&kind));
        shape = Some(ShapeCard {
            label: capitalised(&op.field("kind").map(|f| f.label.clone()).unwrap_or_else(|| "shape".to_string())),
            name: spec.map(|x| x.name.clone()).unwrap_or_else(|| kind.clone()),
            blurb: spec.map(|x| x.blurb.clone()).unwrap_or_default(),
            can_change: catalogue.is_some(),
            note: catalogue.is_none().then_some(NO_SHAPE_LIBRARY),
        });
        if let Some(sp) = spec {
            let values = st.get("params").and_then(Value::as_object).cloned().unwrap_or_default();
            groups = shapes::editor_view(sp, &values, None).groups;
            shape_id = Some(sp.id.clone());
        }
    }
    let has_numbers = op.fields.iter().any(|f| matches!(f.kind, FieldKind::Vec2 | FieldKind::Vec3));
    Some(StepEditor {
        id: id.to_string(),
        title,
        what: capitalised(&op.what),
        cuts: is_cut(st),
        rows,
        shape,
        shape_id,
        axes: if has_numbers { voc.axes.clone() } else { None },
        note: s.param_note.clone(),
        links: if voc.variables.is_some() { link_chips(&s.draft, op, id, &groups) } else { vec![] },
        shape_groups: groups,
    })
}

/// Every number in a step's form that can follow a variable (the contract's link keys), with the formula it follows now.
fn link_chips(doc: &Value, op: &OpSpec, id: &str, groups: &[shapes::Group]) -> Vec<variables::LinkChip> {
    let links = variables::links(doc);
    let chip = |row: String, scope: &'static str, key: String| variables::LinkChip { row, scope, formula: links.get(&key).and_then(Value::as_str).map(str::to_string), key };
    let mut out = vec![];
    for f in op.fields.iter().filter(|f| !["mode", "kind", "params"].contains(&f.name.as_str())) {
        match f.kind {
            FieldKind::Num | FieldKind::Int => out.push(chip(f.name.clone(), "field", format!("{id}.{}", f.name))),
            FieldKind::Vec2 | FieldKind::Vec3 => {
                for i in 0..f.arity() {
                    out.push(chip(format!("{}#{i}", f.name), "field", format!("{id}.{}.{i}", f.name)));
                }
            }
            _ => {}
        }
    }
    for g in groups {
        for r in &g.rows {
            if let shapes::Row::Number { name, .. } = r {
                out.push(chip(name.clone(), "shape", format!("{id}.params.{name}")));
            }
        }
    }
    out
}

// ------------------------------------------------------------------------------------- editing

/// One change. The window names the step and what was done to it; Rust decides what that means.
///
/// `rename_all_fields` as well as `rename_all`: on an enum, `rename_all` renames only the VARIANTS, so until then the
/// window's `opId` and `shapeId` never matched `op_id` / `shape_id` and every Add a step and Change shape was refused
/// ("invalid args `edit`"). Pinned by `cad_edit_reads_the_windows_camel_case_fields`.
#[derive(Debug, Clone, Deserialize)]
#[serde(tag = "op", rename_all = "camelCase", rename_all_fields = "camelCase")]
pub enum Edit {
    /// The design's name.
    Name { text: String },
    /// A new step of this kind. A ready-made shape needs `shape_id`.
    AddStep { op_id: String, shape_id: Option<String> },
    Duplicate { step: String },
    Delete { step: String },
    MoveUp { step: String },
    MoveDown { step: String },
    /// A row of the step's form: a number, a switch, a choice, a drawing's points. The row's name says which field.
    Param { step: String, edit: shapes::Edit },
    /// A setting of the step's ready-made shape.
    ShapeParam { step: String, edit: shapes::Edit },
    /// The words typed into a lettering step.
    Text { step: String, field: String, text: String },
    /// A different kind of outline.
    ProfileKind { step: String, field: String, kind: String },
    /// A step becomes a different ready-made shape; its settings start again from that shape's defaults.
    ChangeShape { step: String, shape_id: String },
    /// A picture the hub has taken for a lettering-with-a-picture step.
    Asset { step: String, field: String, asset: String },
    /// A variable's number or formula, typed.
    Variable { name: String, text: String },
    AddVariable { name: String, text: String },
    RemoveVariable { name: String },
    /// A number (named by its link key) follows a formula, or (`None`) stops following one.
    Link { key: String, formula: Option<String> },
    /// The sketch editor's Done: its sketch, and which measurements follow which variables, go into the step.
    SketchDone { step: String, field: String },
}

/// Where a form row's name points: a whole field, one number of a vector (`size#1`), or one number inside an outline
/// (`profile@diameter`).
#[derive(Debug, Clone, PartialEq)]
pub enum Target {
    Whole(String),
    Component(String, usize),
    Key(String, String),
}

pub fn target_of(name: &str) -> Target {
    if let Some((f, i)) = name.split_once('#') {
        if let Ok(i) = i.parse() {
            return Target::Component(f.to_string(), i);
        }
    }
    if let Some((f, k)) = name.split_once('@') {
        return Target::Key(f.to_string(), k.to_string());
    }
    Target::Whole(name.to_string())
}

/// What an edit left behind that the window needs: which step to show next.
#[derive(Debug, Clone, PartialEq)]
pub struct Done {
    pub selected: Option<Option<String>>,
}

fn keep() -> Result<Done, String> {
    Ok(Done { selected: None })
}

fn select(id: Option<String>) -> Result<Done, String> {
    Ok(Done { selected: Some(id) })
}

fn step_mut<'a>(doc: &'a mut Value, id: &str) -> Result<&'a mut Value, String> {
    ops_mut(doc).iter_mut().find(|s| step_id(s) == id).ok_or_else(|| NO_SUCH_STEP.to_string())
}

fn set_number(st: &mut Value, f: &Field, target: &Target, x: f64) {
    let v = num_json(f.clamp(x));
    match target {
        Target::Whole(_) => st[&f.name] = v,
        Target::Component(_, i) => {
            let mut parts: Vec<Value> = st.get(&f.name).and_then(Value::as_array).cloned().or_else(|| f.default.as_ref().and_then(Value::as_array).cloned()).unwrap_or_default();
            while parts.len() < f.arity() {
                parts.push(num_json(f.min.unwrap_or(0.0)));
            }
            if *i < parts.len() {
                parts[*i] = v;
            }
            st[&f.name] = Value::Array(parts);
        }
        Target::Key(..) => {}
    }
}

/// A number typed: moved into the hub's range with a sentence when it had to be, or told it is not a number.
fn typed(f: &Field, text: &str) -> Result<(f64, Option<String>), String> {
    let cleaned = text.replace(',', ".");
    let n = cleaned.trim().parse::<f64>().ok().filter(|n| n.is_finite()).ok_or_else(|| "That is not a number.".to_string())?;
    let moved = f.clamp(n);
    let note = (moved != n && (f.min.map(|lo| n < lo).unwrap_or(false) || f.max.map(|hi| n > hi).unwrap_or(false))).then(|| {
        format!(
            "Limited to {}: the range is {} to {}.",
            with_unit(moved, &f.unit),
            number_text(f.min.unwrap_or(moved)),
            with_unit(f.max.unwrap_or(moved), &f.unit)
        )
    });
    Ok((moved, note))
}

/// The number field an edit's row name points at, and which part of it. A profile's numbers are looked up in the outline's own
/// description.
fn number_target<'a>(op: &'a OpSpec, st: &Value, target: &Target) -> Option<&'a Field> {
    match target {
        Target::Whole(n) | Target::Component(n, _) => op.field(n),
        Target::Key(f, k) => {
            let field = op.field(f)?;
            let kind = Profile::read(st.get(f)).map(|p| p.kind)?;
            profile_spec(field, &kind)?.fields.iter().find(|g| &g.name == k)
        }
    }
}

/// Does this row's name point at something that holds numbers? A whole number field, one part of a vector, or a number in an outline.
fn takes_number(f: &Field, t: &Target) -> bool {
    match t {
        Target::Component(..) => matches!(f.kind, FieldKind::Vec2 | FieldKind::Vec3),
        _ => f.is_number(),
    }
}

fn write_profile_number(st: &mut Value, field: &str, key: &str, g: &Field, x: f64) {
    if let Some(mut p) = Profile::read(st.get(field)) {
        p.numbers.insert(key.to_string(), g.clamp(x));
        st[field] = p.value();
    }
}

fn apply_param(s: &mut Session, step_id_: &str, edit: &shapes::Edit) -> Result<(), String> {
    let voc = s.vocabulary.clone().ok_or_else(|| NOT_OPEN.to_string())?;
    let st_op = step(&s.draft, step_id_).map(|st| str_of(st, "op")).ok_or_else(|| NO_SUCH_STEP.to_string())?;
    let op = voc.op(&st_op).ok_or_else(|| NO_SUCH_KIND.to_string())?;
    let mut note = None;
    {
        let st = step_mut(&mut s.draft, step_id_)?;
        use shapes::Edit as E;
        match edit {
            E::None | E::ResetAll => {}
            E::Number { name, value } => {
                let t = target_of(name);
                if let Some(f) = number_target(op, st, &t).filter(|f| takes_number(f, &t)).cloned() {
                    match &t {
                        Target::Key(fld, k) => write_profile_number(st, fld, k, &f, *value),
                        _ => set_number(st, &f, &t, *value),
                    }
                }
            }
            E::Typed { name, text } => {
                let t = target_of(name);
                if let Some(f) = number_target(op, st, &t).filter(|f| takes_number(f, &t)).cloned() {
                    match typed(&f, text) {
                        Err(why) => note = Some(shapes::Note { name: name.clone(), text: why }),
                        Ok((n, said)) => {
                            match &t {
                                Target::Key(fld, k) => write_profile_number(st, fld, k, &f, n),
                                _ => set_number(st, &f, &t, n),
                            }
                            note = said.map(|text| shapes::Note { name: name.clone(), text });
                        }
                    }
                }
            }
            E::Flag { name, on } => {
                if op.field(name).map(|f| f.kind == FieldKind::Bool).unwrap_or(false) {
                    st[name] = Value::Bool(*on);
                }
            }
            E::Choice { name, value } => {
                if op.field(name).map(|f| f.kind == FieldKind::Choice && f.choices.iter().any(|c| c == value)).unwrap_or(false) {
                    st[name] = Value::String(value.clone());
                }
            }
            E::Points { name, points } => {
                if op.field(name).map(|f| f.kind == FieldKind::Profile).unwrap_or(false) {
                    if let Some(mut p) = Profile::read(st.get(name)).filter(|p| p.kind == POLYGON) {
                        p.points = points.clone();
                        st[name] = p.value();
                    }
                }
            }
            E::Reset { name } => {
                let t = target_of(name);
                match &t {
                    Target::Whole(n) => {
                        if let Some(f) = op.field(n) {
                            match &f.default {
                                Some(d) => st[n] = d.clone(),
                                None => {
                                    if let Some(o) = st.as_object_mut() {
                                        if !f.required {
                                            o.remove(n);
                                        }
                                    }
                                }
                            }
                        }
                    }
                    Target::Component(n, i) => {
                        if let Some(f) = op.field(n) {
                            if let Some(d) = f.default.as_ref().and_then(Value::as_array).and_then(|a| a.get(*i)).and_then(Value::as_f64) {
                                set_number(st, f, &t, d);
                            }
                        }
                    }
                    Target::Key(fld, k) => {
                        if let Some(g) = number_target(op, st, &t).cloned() {
                            if let Some(d) = g.default_number() {
                                write_profile_number(st, fld, k, &g, d);
                            }
                        }
                    }
                }
            }
        }
    }
    s.param_note = note;
    Ok(())
}

fn apply_shape_param(s: &mut Session, catalogue: Option<&shapes::Catalogue>, step_id_: &str, edit: &shapes::Edit) -> Result<(), String> {
    let st = step_mut(&mut s.draft, step_id_)?;
    let kind = st.get("kind").and_then(Value::as_str).unwrap_or("").to_string();
    let Some(shape) = catalogue.and_then(|c| c.shape(&kind)) else { return Err(NO_SHAPE_LIBRARY.to_string()) };
    let values = st.get("params").and_then(Value::as_object).cloned().unwrap_or_default();
    let (v, note) = shapes::apply(shape, &values, edit);
    st["params"] = Value::Object(v);
    s.param_note = note;
    Ok(())
}

/// Why a step of kind `op` cannot be added to `draft` now, from the hub's own flags (`first_only`, `only_step`), or None.
/// A design whose step is the WHOLE design (a logo) takes nothing beside it; a whole-design step needs an empty design; a
/// first-only step needs an empty design. The hub refuses all three in words too; this keeps them off the add list.
pub fn add_refusal(voc: &Vocabulary, draft: &Value, op: &OpSpec) -> Option<String> {
    let ops = ops_of(draft);
    if let Some(whole) = ops.iter().filter_map(|st| voc.op(&str_of(st, "op"))).find(|o| o.only_step) {
        return Some(format!("{} is the whole design, so no other step can go with it.", capitalised(&whole.what)));
    }
    if ops.is_empty() {
        return None;
    }
    if op.only_step {
        return Some(format!("{} has to be the only step of a design. Start a new design for it.", capitalised(&op.what)));
    }
    if op.first_only {
        return Some(format!("{} can only be the first step of a design.", capitalised(&op.what)));
    }
    None
}

pub const NO_VARIABLES: &str = "Your Mac does not offer variables yet. Update PrinterPilot on your Mac.";

/// The form row a number edit touched (a slider, a typed number, a reset), if it was one.
fn edited_row(e: &shapes::Edit) -> Option<String> {
    match e {
        shapes::Edit::Number { name, .. } | shapes::Edit::Typed { name, .. } | shapes::Edit::Reset { name } => Some(name.clone()),
        _ => None,
    }
}

/// A number that followed a formula was changed by hand: it stops following it, and the form says so (the hub would drop the
/// link anyway; saying it here means nothing changes silently).
fn unlink(s: &mut Session, key: &str, row: &str) {
    let mut ls = variables::links(&s.draft);
    if let Some(f) = ls.remove(key) {
        let vars = variables::list(&s.draft);
        variables::store(&mut s.draft, vars, ls);
        s.param_note = Some(shapes::Note { name: row.to_string(), text: format!("This number no longer follows \u{2018}{}\u{2019}.", f.as_str().unwrap_or("")) });
    }
}

/// Apply one change to the draft. The draft changes here and nowhere else; nothing is sent to the hub.
pub fn apply(s: &mut Session, catalogue: Option<&shapes::Catalogue>, edit: &Edit) -> Result<Done, String> {
    let voc = s.vocabulary.clone().ok_or_else(|| NOT_OPEN.to_string())?;
    if s.busy {
        return Err(BUSY_EDIT.to_string());
    }
    s.changed();
    match edit {
        Edit::Name { text } => {
            s.draft["name"] = Value::String(text.clone());
            keep()
        }
        Edit::AddStep { op_id, shape_id } => {
            if s.at_step_limit() {
                return Err(format!("A design can have at most {} steps.", voc.max_steps));
            }
            let op = voc.op(op_id).ok_or_else(|| NO_SUCH_KIND.to_string())?;
            if let Some(why) = add_refusal(&voc, &s.draft, op) {
                return Err(why);
            }
            let shape = if op.fields.iter().any(|f| f.kind == FieldKind::Params) {
                let id = shape_id.as_deref().ok_or_else(|| PICK_A_SHAPE.to_string())?;
                let sp = catalogue.and_then(|c| c.shape(id)).ok_or_else(|| shapes::NO_SUCH_SHAPE.to_string())?;
                Some(sp)
            } else {
                None
            };
            let params = shape.map(shapes::defaults);
            let new = new_step(&s.draft, op, shape.zip(params.as_ref()).map(|(sp, p)| (sp.id.as_str(), p)));
            let id = step_id(&new).to_string();
            ops_mut(&mut s.draft).push(new);
            // THE FIRST SHAPE PROPOSES THE NAME, because Save is off without one. It only ever fills a blank.
            if let Some(sp) = shape {
                if name_of(&s.draft).trim().is_empty() {
                    s.draft["name"] = Value::String(sp.name.clone());
                }
            }
            select(Some(id))
        }
        Edit::Duplicate { step: id } => {
            if s.at_step_limit() {
                return Err(format!("A design can have at most {} steps.", voc.max_steps));
            }
            let i = position(&s.draft, id).ok_or_else(|| NO_SUCH_STEP.to_string())?;
            if let Some(op) = voc.op(&str_of(&ops_of(&s.draft)[i], "op")) {
                if let Some(why) = add_refusal(&voc, &s.draft, op) {
                    return Err(why);
                }
            }
            let mut copy = ops_of(&s.draft)[i].clone();
            let op = str_of(&copy, "op");
            let new_id = fresh_id(&s.draft, &op);
            copy["id"] = Value::String(new_id.clone());
            ops_mut(&mut s.draft).insert(i + 1, copy);
            select(None)
        }
        Edit::Delete { step: id } => {
            let i = position(&s.draft, id).ok_or_else(|| NO_SUCH_STEP.to_string())?;
            ops_mut(&mut s.draft).remove(i);
            select(None)
        }
        Edit::MoveUp { step: id } => {
            let i = position(&s.draft, id).ok_or_else(|| NO_SUCH_STEP.to_string())?;
            if i > 0 {
                ops_mut(&mut s.draft).swap(i, i - 1);
            }
            keep()
        }
        Edit::MoveDown { step: id } => {
            let i = position(&s.draft, id).ok_or_else(|| NO_SUCH_STEP.to_string())?;
            if i + 1 < ops_of(&s.draft).len() {
                ops_mut(&mut s.draft).swap(i, i + 1);
            }
            keep()
        }
        Edit::Param { step: id, edit } => {
            let before = step(&s.draft, id).cloned();
            apply_param(s, id, edit)?;
            if let (Some(row), true) = (edited_row(edit), step(&s.draft, id).cloned() != before) {
                match target_of(&row) {
                    Target::Whole(n) => unlink(s, &format!("{id}.{n}"), &row),
                    Target::Component(n, i) => unlink(s, &format!("{id}.{n}.{i}"), &row),
                    Target::Key(..) => {}
                }
            }
            keep()
        }
        Edit::ShapeParam { step: id, edit } => {
            let before = step(&s.draft, id).cloned();
            apply_shape_param(s, catalogue, id, edit)?;
            if let (Some(row), true) = (edited_row(edit), step(&s.draft, id).cloned() != before) {
                unlink(s, &format!("{id}.params.{row}"), &row);
            }
            keep()
        }
        Edit::Variable { name, text } => {
            let spec = voc.variables.clone().ok_or_else(|| NO_VARIABLES.to_string())?;
            let mut vars = variables::list(&s.draft);
            let i = vars.iter().position(|v| v.get("name").and_then(Value::as_str) == Some(name)).ok_or_else(|| format!("There is no variable called \u{2018}{name}\u{2019} any more."))?;
            let new = variables::entry(&spec, name, text)?;
            let same_formula = new.get("formula").is_some() && new.get("formula") == vars[i].get("formula");
            if !same_formula {
                vars[i] = new.clone();
                let ls = variables::links(&s.draft);
                variables::store(&mut s.draft, vars, ls);
                if let Some(n) = new.get("value").and_then(Value::as_f64) {
                    variables::follow(&mut s.draft, name, n);
                }
            }
            keep()
        }
        Edit::AddVariable { name, text } => {
            let spec = voc.variables.clone().ok_or_else(|| NO_VARIABLES.to_string())?;
            let mut vars = variables::list(&s.draft);
            if vars.len() >= spec.max_variables {
                return Err(format!("A design can have at most {} variables.", spec.max_variables));
            }
            let name = name.trim().to_string();
            let taken: Vec<String> = vars.iter().filter_map(|v| v.get("name").and_then(Value::as_str).map(str::to_string)).collect();
            if let Some(why) = variables::name_problem(&spec, &name, &taken) {
                return Err(why);
            }
            vars.push(variables::entry(&spec, &name, text)?);
            let ls = variables::links(&s.draft);
            variables::store(&mut s.draft, vars, ls);
            keep()
        }
        Edit::RemoveVariable { name } => {
            let mut vars = variables::list(&s.draft);
            let ls = variables::links(&s.draft);
            let users = ls.values().filter(|f| f.as_str().map(|f| variables::mentions(f, name)).unwrap_or(false)).count()
                + vars.iter().filter(|v| v.get("formula").and_then(Value::as_str).map(|f| variables::mentions(f, name)).unwrap_or(false)).count();
            if users > 0 {
                return Err(format!("\u{2018}{name}\u{2019} is used by {users} {}. Unlink {} first.", if users == 1 { "number or formula" } else { "numbers or formulas" }, if users == 1 { "it" } else { "them" }));
            }
            vars.retain(|v| v.get("name").and_then(Value::as_str) != Some(name));
            variables::store(&mut s.draft, vars, ls);
            keep()
        }
        Edit::Link { key, formula } => {
            let spec = voc.variables.clone().ok_or_else(|| NO_VARIABLES.to_string())?;
            let vars = variables::list(&s.draft);
            let mut ls = variables::links(&s.draft);
            match formula.as_deref().map(str::trim).filter(|f| !f.is_empty()) {
                None => {
                    ls.remove(key);
                }
                Some(f) => {
                    if f.chars().count() > spec.max_chars {
                        return Err(format!("A formula can be at most {} characters.", spec.max_chars));
                    }
                    if !ls.contains_key(key) && ls.len() >= spec.max_links {
                        return Err(format!("A design can link at most {} numbers.", spec.max_links));
                    }
                    ls.insert(key.clone(), Value::String(f.to_string()));
                    if let Some(n) = vars.iter().find(|v| v.get("name").and_then(Value::as_str) == Some(f)).and_then(|v| variables::known_value(v, &s.evaluated)) {
                        variables::write_key(&mut s.draft, key, n);
                    }
                }
            }
            variables::store(&mut s.draft, vars, ls);
            keep()
        }
        Edit::SketchDone { step: id, field } => {
            let ed = s.sketch.take().filter(|e| &e.step == id && &e.field == field).ok_or_else(|| "That sketch is not open any more.".to_string())?;
            let is_sketch = voc.op(&step(&s.draft, id).map(|st| str_of(st, "op")).ok_or_else(|| NO_SUCH_STEP.to_string())?).and_then(|o| o.field(field)).map(|f| f.kind == FieldKind::Sketch).unwrap_or(false);
            if !is_sketch {
                return Err(NO_SUCH_STEP.to_string());
            }
            step_mut(&mut s.draft, id)?[field.as_str()] = ed.sketch.wire();
            let prefix = format!("{id}.{field}.");
            let vars = variables::list(&s.draft);
            let mut ls = variables::links(&s.draft);
            ls.retain(|k, _| !k.starts_with(&prefix));
            for (k, f) in ed.link_keys() {
                ls.insert(k, Value::String(f));
            }
            variables::store(&mut s.draft, vars, ls);
            keep()
        }
        Edit::Text { step: id, field, text } => {
            let op_id = step(&s.draft, id).map(|st| str_of(st, "op")).ok_or_else(|| NO_SUCH_STEP.to_string())?;
            if voc.op(&op_id).and_then(|o| o.field(field)).map(|f| f.kind == FieldKind::Text).unwrap_or(false) {
                step_mut(&mut s.draft, id)?[field] = Value::String(text.clone());
            }
            keep()
        }
        Edit::ProfileKind { step: id, field, kind } => {
            let op_id = step(&s.draft, id).map(|st| str_of(st, "op")).ok_or_else(|| NO_SUCH_STEP.to_string())?;
            let f = voc.op(&op_id).and_then(|o| o.field(field)).filter(|f| f.kind == FieldKind::Profile).cloned();
            if let Some(f) = f.filter(|f| profile_spec(f, kind).is_some()) {
                let st = step_mut(&mut s.draft, id)?;
                let cur = Profile::read(st.get(&f.name)).unwrap_or_else(Profile::starter);
                let fields = profile_spec(&f, kind).map(|p| p.fields.clone()).unwrap_or_default();
                st[&f.name] = cur.switched(kind, &fields).value();
            }
            keep()
        }
        Edit::ChangeShape { step: id, shape_id } => {
            let sp = catalogue.and_then(|c| c.shape(shape_id)).ok_or_else(|| shapes::NO_SUCH_SHAPE.to_string())?;
            let st = step_mut(&mut s.draft, id)?;
            st["kind"] = Value::String(sp.id.clone());
            st["params"] = Value::Object(shapes::defaults(sp));
            keep()
        }
        Edit::Asset { step: id, field, asset } => {
            let op_id = step(&s.draft, id).map(|st| str_of(st, "op")).ok_or_else(|| NO_SUCH_STEP.to_string())?;
            if voc.op(&op_id).and_then(|o| o.field(field)).map(|f| f.kind == FieldKind::Asset).unwrap_or(false) {
                step_mut(&mut s.draft, id)?[field] = Value::String(asset.clone());
            }
            keep()
        }
    }
}

/// Open the constrained sketch editor on one step's sketch field: its working copy, which of its measurements follow which
/// formulas, and the variables a measurement can follow. Changes nothing in the draft.
pub fn open_sketch(cad: &mut Session, step_id_: &str, field: &str) -> Result<sketch_edit::EditorView, String> {
    if cad.busy {
        return Err(BUSY_EDIT.to_string());
    }
    let voc = cad.vocabulary.clone().ok_or_else(|| NOT_OPEN.to_string())?;
    let st = step(&cad.draft, step_id_).cloned().ok_or_else(|| NO_SUCH_STEP.to_string())?;
    let f = voc.op(&str_of(&st, "op")).and_then(|o| o.field(field)).filter(|f| f.kind == FieldKind::Sketch).cloned().ok_or_else(|| "That step has no sketch.".to_string())?;
    let spec = f.sketch.clone().ok_or_else(|| format!("This kind of setting (sketch) {UNSUPPORTED_FIELD}"))?;
    let value = st.get(field).filter(|v| v.is_object()).cloned().or(f.default.clone()).unwrap_or_else(|| json!({}));
    let prefix = format!("{step_id_}.{field}.");
    let links = variables::links(&cad.draft).into_iter().filter_map(|(k, v)| Some((k.strip_prefix(&prefix)?.to_string(), v.as_str()?.to_string()))).collect();
    let vars = variables::list(&cad.draft);
    let known = vars.iter().filter_map(|v| Some((v.get("name")?.as_str()?.to_string(), variables::known_value(v, &cad.evaluated)?))).collect();
    let names = vars.iter().filter_map(|v| v.get("name").and_then(Value::as_str).map(str::to_string)).collect();
    let ed = sketch_edit::Editor::new(step_id_, field, &capitalised(&f.label), spec, &value, links, known, names);
    let view = ed.view();
    cad.sketch = Some(ed);
    Ok(view)
}

/// The sketch pad's rules for an outline's corner points: the hub's own limits, from its description of the outline.
pub fn sketch_param(s: &Session, step_id_: &str, field: &str) -> Option<shapes::Param> {
    let voc = s.vocabulary.as_ref()?;
    let st = step(&s.draft, step_id_)?;
    let f = voc.op(&str_of(st, "op"))?.field(field).filter(|f| f.kind == FieldKind::Profile)?;
    let poly = profile_spec(f, POLYGON);
    let pts = Profile::read(st.get(field)).map(|p| p.points).unwrap_or_default();
    Some(shapes::Param {
        name: field.to_string(),
        kind: shapes::Kind::Points,
        label: f.label.clone(),
        unit: "mm".into(),
        min: 0.0,
        max: 0.0,
        step: 1.0,
        default: json!(pts),
        choices: vec![],
        help: String::new(),
        when: None,
        group: String::new(),
        min_points: poly.and_then(|p| p.min_points).unwrap_or(3),
        max_points: poly.and_then(|p| p.max_points).unwrap_or(1000),
        extent: poly.and_then(|p| p.extent).unwrap_or(2000.0),
        drawing: "closed".into(),
    })
}

// ------------------------------------------------------------------------------------- what the hub answered

fn dimensions_of(raw: &Value, key: &str) -> Option<Vec<f64>> {
    raw.get(key).and_then(Value::as_array).map(|a| a.iter().filter_map(Value::as_f64).collect())
}

/// The hub's account of one version (`GET .../revisions/{rev}`, or the answer to a save or a revert), as the card under the steps.
pub fn saved_card(raw: &Value) -> SavedCard {
    let dims = dimensions_of(raw, "dimensions_mm").filter(|d| d.len() == 3);
    SavedCard {
        name: raw.get("name").and_then(Value::as_str).filter(|s| !s.trim().is_empty()).unwrap_or("Design").to_string(),
        size_text: dims.map(|d| {
            let part = |v: f64| if v == v.round() { format!("{}", v as i64) } else { format!("{v:.1}") };
            format!("{} mm", d.iter().map(|v| part(*v)).collect::<Vec<_>>().join(" \u{00D7} "))
        }),
        volume_text: raw.get("volume_cm3").and_then(Value::as_f64).filter(|v| v.is_finite()).map(|v| format!("{v:.1} cm\u{00B3} of plastic")),
        // The hub's own sentence, not ours: it is the only one that knows what it could and could not check.
        summary: raw.get("summary").and_then(Value::as_str).filter(|s| !s.is_empty()).map(str::to_string),
        checks: raw
            .get("checks")
            .and_then(Value::as_array)
            .map(|a| {
                a.iter()
                    .filter_map(|c| {
                        Some(CheckRow {
                            check: c.get("check")?.as_str()?.to_string(),
                            state: match c.get("status").and_then(Value::as_str) {
                                Some("pass") => "pass",
                                Some("fail") => "fail",
                                _ => "unknown",
                            },
                            sentence: c.get("sentence")?.as_str()?.to_string(),
                        })
                    })
                    .collect()
            })
            .unwrap_or_default(),
    }
}

/// The formats a version can be exported in: the keys of its `files`, in order.
pub fn formats_of(raw: &Value) -> Vec<String> {
    let mut f: Vec<String> = raw.get("files").and_then(Value::as_object).map(|o| o.keys().cloned().collect()).unwrap_or_default();
    f.sort();
    f
}

/// `GET /v1/cad/designs/{id}`: every version of a design, oldest first.
pub fn versions_of(raw: &Value) -> Vec<Version> {
    raw.get("revisions")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(|r| {
                    Some(Version {
                        id: r.get("id")?.as_str()?.to_string(),
                        seq: r.get("seq").and_then(Value::as_u64),
                        intent: r.get("intent").and_then(Value::as_str).map(str::to_string),
                        size_mm: dimensions_of(r, "size_mm"),
                        ok: r.get("ok").and_then(Value::as_bool).unwrap_or(true),
                        problem: r.get("problem").and_then(Value::as_str).map(str::to_string),
                    })
                })
                .collect()
        })
        .unwrap_or_default()
}

// ------------------------------------------------------------------------------------- the designs list

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct DesignRow {
    pub id: String,
    /// The newest version, which the picture of the design is drawn from.
    pub head: Option<String>,
    pub name: String,
    pub versions_text: String,
    /// Set when the design's files could not be read: the row says so and cannot be opened.
    pub problem: Option<&'static str>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(tag = "state", rename_all = "camelCase")]
pub enum DesignsView {
    #[serde(rename = "ready", rename_all = "camelCase")]
    Ready { rows: Vec<DesignRow>, empty: Option<Empty> },
    #[serde(rename = "outOfDate", rename_all = "camelCase")]
    OutOfDate { title: &'static str, message: &'static str },
    #[serde(rename = "failed", rename_all = "camelCase")]
    Failed { title: &'static str, message: String },
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct Empty {
    pub title: &'static str,
    pub message: &'static str,
}

/// `GET /v1/cad/designs`: each design on its own, so one the app cannot read is shown as damaged and the rest are listed.
pub fn designs_view(raw: &Value) -> DesignsView {
    let Some(list) = raw.as_array() else {
        return DesignsView::Failed { title: CANT_LIST_TITLE, message: "The hub's list of designs could not be read.".to_string() };
    };
    let rows: Vec<DesignRow> = list
        .iter()
        .filter_map(|d| {
            let id = d.get("id")?.as_str()?.to_string();
            let n = d.get("revisions").and_then(Value::as_u64).unwrap_or(1);
            let damaged = d.get("damaged").and_then(Value::as_bool).unwrap_or(false);
            Some(DesignRow {
                name: d.get("name").and_then(Value::as_str).filter(|n| !n.trim().is_empty()).unwrap_or(&id).to_string(),
                versions_text: if n == 1 { "1 version".to_string() } else { format!("{n} versions") },
                problem: damaged.then_some(DAMAGED),
                head: d.get("head").and_then(Value::as_str).filter(|h| !h.is_empty()).map(str::to_string),
                id,
            })
        })
        .collect();
    let empty = rows.is_empty().then_some(Empty { title: NO_DESIGNS_TITLE, message: NO_DESIGNS });
    DesignsView::Ready { rows, empty }
}

// ------------------------------------------------------------------------------------- the print time

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(tag = "state", rename_all = "camelCase")]
pub enum TimeView {
    #[serde(rename = "working", rename_all = "camelCase")]
    Working { job: String, text: &'static str, wait_ms: u64 },
    #[serde(rename = "done", rename_all = "camelCase")]
    Done { sentence: String },
    #[serde(rename = "failed", rename_all = "camelCase")]
    Failed { message: String },
}

/// What the print-time job (`POST .../print-time` answers it, then `GET /v1/cad/jobs/{id}` follows it) means on screen. The
/// sentence shown is the hub's: it says what was measured, or why it could not be ("no slicer", "no printer chosen").
pub fn time_view(job: &Value, polls: u32) -> TimeView {
    let id = job.get("job_id").and_then(Value::as_str).unwrap_or("").to_string();
    let state = job.get("state").and_then(Value::as_str).unwrap_or("");
    if state != "done" && state != "failed" {
        if polls >= TIME_POLLS {
            return TimeView::Failed { message: SLICER_BUSY.to_string() };
        }
        return TimeView::Working { job: id, text: MEASURING, wait_ms: TIME_POLL_MS };
    }
    let sentence = job.get("items").and_then(Value::as_array).and_then(|a| a.first()).and_then(|i| i.get("print_time")).and_then(|t| t.get("sentence")).and_then(Value::as_str);
    match (sentence, state) {
        (Some(s), _) => TimeView::Done { sentence: s.to_string() },
        (None, "failed") => TimeView::Failed { message: job.get("message").and_then(Value::as_str).filter(|m| !m.is_empty()).unwrap_or(SLICER_FAILED).to_string() },
        _ => TimeView::Failed { message: NO_PRINT_TIME.to_string() },
    }
}

// ------------------------------------------------------------------------------------- the words every screen shows

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Words {
    pub designs_title: &'static str,
    pub back_to_make: &'static str,
    pub back_to_designs: &'static str,
    pub loading: &'static str,
    pub try_again: &'static str,
    pub new_design: &'static str,
    pub name_label: &'static str,
    pub name_placeholder: &'static str,
    pub steps_heading: &'static str,
    pub add_step: &'static str,
    pub which_shape: &'static str,
    pub edit: &'static str,
    pub duplicate: &'static str,
    pub delete: &'static str,
    pub move_up: &'static str,
    pub move_down: &'static str,
    pub done: &'static str,
    pub change_shape: &'static str,
    pub cut_badge: &'static str,
    pub versions_heading: &'static str,
    pub go_back_to: &'static str,
    pub go_back_sure: &'static str,
    pub keep_working: &'static str,
    pub shown: &'static str,
    pub print_time: &'static str,
    pub slice_it: &'static str,
    pub save_a_file: &'static str,
    pub checks_heading: &'static str,
    pub last_saved: &'static str,
    pub close: &'static str,
    pub throw_away_title: &'static str,
    pub throw_away_text: &'static str,
    pub throw_away: &'static str,
    pub choose_picture: &'static str,
    pub change_picture: &'static str,
    pub picture_chosen: &'static str,
    pub no_webgl: &'static str,
    pub building_preview: &'static str,
    pub reset_view: &'static str,
    /// The 3D view's buttons, the same words as the shape settings screen (`shapes::Words`).
    pub views: &'static str,
    pub show_size_box: &'static str,
    pub show_wireframe: &'static str,
    pub open_steps: &'static str,
}

pub fn words() -> Words {
    Words {
        designs_title: "Designs",
        back_to_make: "\u{2039} Make",
        back_to_designs: "\u{2039} Designs",
        loading: "Opening your design\u{2026}",
        try_again: "Try again",
        new_design: "Design by steps",
        name_label: "Name",
        name_placeholder: "Name your design",
        steps_heading: "Steps",
        add_step: "Add a step",
        which_shape: "Which shape?",
        edit: "Edit",
        duplicate: "Duplicate",
        delete: "Delete step",
        move_up: "Move up",
        move_down: "Move down",
        done: "Done",
        change_shape: "Change",
        cut_badge: "CUT",
        versions_heading: "Versions",
        go_back_to: "Go back to this version",
        go_back_sure: "Go back and replace my changes",
        keep_working: "Keep working",
        shown: "shown",
        print_time: "Print time",
        slice_it: "Slice it",
        save_a_file: "Save a file",
        checks_heading: "Checks",
        last_saved: "Last saved",
        close: "Close",
        throw_away_title: "Throw these steps away?",
        throw_away_text: "Some of your steps have not been saved, and closing now loses them.",
        throw_away: "Throw them away",
        choose_picture: "Choose a picture",
        change_picture: "Choose a different picture",
        picture_chosen: "A picture is chosen.",
        no_webgl: crate::viewer::NO_WEBGL,
        building_preview: "Building a preview\u{2026}",
        reset_view: "Reset the view",
        views: "Views",
        show_size_box: "Show the size box",
        show_wireframe: "Show the wireframe",
        open_steps: "Open the steps",
    }
}


#[cfg(test)]
mod edit_wire_tests {
    use super::Edit;

    /// The window sends camelCase field names (`api.ts` `CadEdit`). MUTATION: drop `rename_all_fields` -> red.
    #[test]
    fn cad_edit_reads_the_windows_camel_case_fields() {
        let add: Edit = serde_json::from_value(serde_json::json!({"op": "addStep", "opId": "cylinder", "shapeId": null})).unwrap();
        assert!(matches!(add, Edit::AddStep { ref op_id, shape_id: None } if op_id == "cylinder"));
        let change: Edit = serde_json::from_value(serde_json::json!({"op": "changeShape", "step": "a", "shapeId": "cone"})).unwrap();
        assert!(matches!(change, Edit::ChangeShape { ref shape_id, .. } if shape_id == "cone"));
        let moved: Edit = serde_json::from_value(serde_json::json!({"op": "moveUp", "step": "a"})).unwrap();
        assert!(matches!(moved, Edit::MoveUp { .. }));
    }
}
