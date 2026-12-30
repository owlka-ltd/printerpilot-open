//! START FROM A BASIC SHAPE: the picker, the settings screen with its live 3D preview and Reset, the sketch pad's rules, and
//! saving the result as a design. The Mac twin of the phone's `ShapePickerView`, `ShapeEditorView`, `SketchPadView`,
//! `ShapesFirstSheet`, and the shape half of `HubModelsShapes.swift`, word for word where it can be.
//!
//! THE APP KNOWS NO SHAPE BY NAME. Every control on the picker and the settings screen is drawn from what the hub says
//! (`GET /v1/cad/shapes`): the shape's name, its settings, each setting's unit, range, step and default, which settings only
//! matter when another is switched on, and which are drawn by hand. A shape added on the Mac appears here with no change to this
//! app.
//!
//! RUST DECIDES, THE WEBVIEW DRAWS. The webview holds the settings as an opaque map and sends it back with every change; this
//! file reads it, moves each number inside its range and onto its step, hides the settings that do not apply, writes every
//! sentence, and builds every request body. The webview never turns "25" into 25, never clamps, never judges a drawing.
//!
//! WHAT IT SENDS, all of it (`ROUTES`). Two are reads and ONE is a write:
//!
//! * `GET /v1/cad/shapes`: the library. Pure data on the hub.
//! * `GET /v1/cad/shapes/thumbnails`: a light mesh of each shape at its defaults. Cached on the hub.
//! * `POST /v1/cad/preview`: a light mesh of ONE shape with these settings. **A READ**: the hub builds a picture and keeps
//!   nothing (`test_previews_are_not_designs`). It is what the 3D view follows while a number is dragged.
//! * `POST /v1/cad/designs`: makes the design. **The only write**, sent by the "Build it" button and by nothing else: not on
//!   opening a shape, not on a change, not on a retry.
//!
//! It addresses no printer, starts nothing, slices nothing and queues nothing.
//!
//! A built design is saved in the Library as a design, exactly as the phone saves it, and opens in the step workbench (`cad.rs`).
//! "Add another shape" hands the shape as set up to that workbench as a first step (`cad_seed`); it saves nothing.

use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};
use std::collections::{HashMap, HashSet};
use std::path::Path;

use base64::engine::general_purpose::STANDARD as B64;
use base64::Engine;

use crate::viewer::{self, CameraView, DrawPart, Placement};

pub mod sketch;
pub mod stl;

/// Every hub route this feature uses, with what it does on the hub. `the_route_table_is_one_write_and_it_is_a_design`
/// pins it, and the end-to-end tests check every request the fake hub saw against it.
pub const ROUTES: [(&str, &str, &str); 4] = [
    ("GET", "/v1/cad/shapes", "read: the shape library, as data"),
    ("GET", "/v1/cad/shapes/thumbnails", "read: a light mesh of each shape at its defaults"),
    ("POST", "/v1/cad/preview", "read: a light mesh of one shape with these settings; the hub keeps nothing"),
    ("POST", "/v1/cad/designs", "WRITE: makes the design. Sent by the Build it button only"),
];

// ------------------------------------------------------------------------------------- words

pub const OUT_OF_DATE_TITLE: &str = "Your Mac needs updating";
pub const OUT_OF_DATE: &str = "This version of PrinterPilot has a shape library, and the one running on your Mac does not yet. Update PrinterPilot on your Mac, then come back.";
/// The hub this computer is paired to changed while the library was on its way.
pub const CONNECTION_CHANGED: &str = "This computer was connected to a different Mac while the shapes were loading. Try again.";
pub const CANT_LOAD_TITLE: &str = "Can't load the shapes";
pub const LOADING: &str = "Loading the shape library\u{2026}";
pub const NO_SHAPE_HINT: &str = "Try a simpler word, like \u{201C}gear\u{201D}, \u{201C}box\u{201D}, \u{201C}hook\u{201D} or \u{201C}vase\u{201D}, or browse a category.";
pub const NOT_LOADED: &str = "The shape library is not open. Go back and choose \u{201C}Start from a basic shape\u{201D} again.";
pub const NO_SUCH_SHAPE: &str = "I do not have a shape by that name. Pick one from the shape list.";
pub const NEEDS_A_NAME: &str = "Give it a name.";
pub const PREVIEW_UNREADABLE: &str = "The preview was not a model this computer could read.";
pub const PICTURE_UNDRAWABLE: &str = "The picture could not be drawn.";
pub const ENGINE_REFUSED: &str = "The design engine could not do that.";
pub const NOT_SAVED_NOTE: &str = "A preview is only a picture. Nothing is saved until you press Build it.";
pub const SAVED_WHERE: &str = "It is saved in your Library as a design, the same one PrinterPilot for iPhone shows. Open it in the workbench to change its steps, save a new version, go back to an older one, save a file or slice it.";

/// How many shapes' pictures are asked for in one answer: small, because a computer away from home reaches the Mac through a
/// relay that drops an answer over a megabyte (the phone asks for 24).
pub const PICTURES_PER_ASK: usize = 24;
/// How many answers that moved nothing forward the pictures loop tolerates (the phone's `maxAttempts`).
pub const MAX_STALLS: usize = 150;
/// The Mac is still drawing: ask again shortly.
pub const STALL_WAIT_MS: u64 = 1500;
/// How long a live preview may take (the phone allows 60 s).
pub const PREVIEW_WAIT: std::time::Duration = std::time::Duration::from_secs(60);
/// How many previews are remembered, so dragging back to a size already seen asks nothing.
pub const MEMORY_LIMIT: usize = 24;
/// The shapes this customer started from lately.
pub const RECENT_LIMIT: usize = 6;

// ------------------------------------------------------------------------------------- the catalogue

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Num,
    Int,
    Bool,
    Choice,
    Points,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Choice {
    pub value: String,
    pub label: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Param {
    pub name: String,
    pub kind: Kind,
    /// Plain English, already lower case: "wall thickness".
    pub label: String,
    /// "mm", "degrees", "%" or empty for a count or a switch.
    pub unit: String,
    pub min: f64,
    pub max: f64,
    pub step: f64,
    pub default: Value,
    pub choices: Vec<Choice>,
    pub help: String,
    /// This setting only matters when `param` is set to `equals`.
    pub when: Option<(String, Value)>,
    pub group: String,
    // Drawn points only
    pub min_points: usize,
    pub max_points: usize,
    pub extent: f64,
    /// "closed", "smooth", "open" or "profile".
    pub drawing: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Shape {
    pub id: String,
    pub name: String,
    pub category: String,
    pub blurb: String,
    pub keywords: String,
    pub params: Vec<Param>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Category {
    pub id: String,
    pub name: String,
    pub blurb: String,
    pub count: usize,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Catalogue {
    /// Changes whenever anything in the catalogue does. It keys the webview's cache of pictures.
    pub version: String,
    pub categories: Vec<Category>,
    pub shapes: Vec<Shape>,
    /// Shapes the hub sent that this app could not read, left out and counted.
    pub unreadable: usize,
}

/// A number as the hub's JSON has it: whole numbers read whole, so `40` is `40` and not `40.0` (the phone's `ShapeValue.json`).
pub fn num_json(n: f64) -> Value {
    if n.is_finite() && n == n.round() && n.abs() < 1e9 {
        Value::from(n as i64)
    } else {
        serde_json::Number::from_f64(n).map(Value::Number).unwrap_or(Value::Null)
    }
}

/// "40", "2.5", "0.15": no trailing zeros, and a number that is whole reads whole (the phone's `ShapeFormat.number`).
pub fn number_text(v: f64) -> String {
    if v == v.round() {
        return format!("{}", v as i64);
    }
    let mut s = format!("{v:.3}");
    while s.ends_with('0') {
        s.pop();
    }
    s
}

pub fn with_unit(v: f64, unit: &str) -> String {
    match unit {
        "" => number_text(v),
        "%" => format!("{}%", number_text(v)),
        "degrees" => format!("{}\u{00B0}", number_text(v)),
        u => format!("{} {u}", number_text(v)),
    }
}

fn str_of(v: &Value, key: &str) -> String {
    v.get(key).and_then(Value::as_str).unwrap_or("").to_string()
}

fn parse_points(v: &Value) -> Option<Vec<[f64; 2]>> {
    v.as_array()?
        .iter()
        .map(|p| {
            let a = p.as_array()?;
            (a.len() == 2).then_some(())?;
            Some([a[0].as_f64().filter(|x| x.is_finite())?, a[1].as_f64().filter(|x| x.is_finite())?])
        })
        .collect()
}

fn points_json(p: &[[f64; 2]]) -> Value {
    Value::Array(p.iter().map(|q| Value::Array(vec![num_json(q[0]), num_json(q[1])])).collect())
}

fn parse_param(v: &Value) -> Option<Param> {
    let name = v.get("name")?.as_str()?.to_string();
    let label = v.get("label")?.as_str()?.to_string();
    let kind = match v.get("kind")?.as_str()? {
        "num" => Kind::Num,
        "int" => Kind::Int,
        "bool" => Kind::Bool,
        "choice" => Kind::Choice,
        "points" => Kind::Points,
        _ => return None,
    };
    let raw_default = v.get("default")?;
    let (mut min, mut max) = (0.0, 0.0);
    let default = match kind {
        Kind::Num | Kind::Int => {
            min = v.get("min")?.as_f64()?;
            max = v.get("max")?.as_f64()?;
            num_json(raw_default.as_f64().filter(|x| x.is_finite())?)
        }
        Kind::Bool => Value::Bool(raw_default.as_bool()?),
        Kind::Choice => Value::String(raw_default.as_str()?.to_string()),
        Kind::Points => points_json(&parse_points(raw_default)?),
    };
    let choices = v
        .get("choices")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(|c| Some(Choice { value: c.get("value")?.as_str()?.to_string(), label: c.get("label")?.as_str()?.to_string() }))
                .collect()
        })
        .unwrap_or_default();
    let when = v.get("when").and_then(|w| {
        let equals = w.get("equals").filter(|e| e.is_boolean() || e.is_string())?;
        Some((w.get("param")?.as_str()?.to_string(), equals.clone()))
    });
    Some(Param {
        name,
        kind,
        label,
        unit: str_of(v, "unit"),
        min,
        max,
        step: v.get("step").and_then(Value::as_f64).filter(|s| s.is_finite()).unwrap_or(1.0),
        default,
        choices,
        help: str_of(v, "help"),
        when,
        group: str_of(v, "group"),
        min_points: v.get("min_points").and_then(Value::as_u64).unwrap_or(0) as usize,
        max_points: v.get("max_points").and_then(Value::as_u64).unwrap_or(0) as usize,
        extent: v.get("extent").and_then(Value::as_f64).filter(|e| e.is_finite()).unwrap_or(300.0),
        drawing: str_of(v, "drawing"),
    })
}

/// `GET /v1/cad/shapes`. A shape with a setting this app cannot read is left out and counted; one bad shape does not take the
/// library with it.
pub fn parse_catalogue(raw: &Value) -> Result<Catalogue, String> {
    let bad = |why: &str| format!("The hub's shape library could not be read: {why}.");
    let version = raw.get("version").and_then(Value::as_str).filter(|v| !v.is_empty()).ok_or_else(|| bad("it has no version"))?.to_string();
    let shapes_raw = raw.get("shapes").and_then(Value::as_array).ok_or_else(|| bad("it has no shapes"))?;
    let cats_raw = raw.get("categories").and_then(Value::as_array).ok_or_else(|| bad("it has no categories"))?;
    let categories = cats_raw
        .iter()
        .filter_map(|c| {
            Some(Category {
                id: c.get("id")?.as_str()?.to_string(),
                name: c.get("name")?.as_str()?.to_string(),
                blurb: str_of(c, "blurb"),
                count: c.get("count").and_then(Value::as_u64).unwrap_or(0) as usize,
            })
        })
        .collect();
    let mut shapes = Vec::new();
    let mut unreadable = 0;
    for s in shapes_raw {
        let parsed = (|| {
            let params: Option<Vec<Param>> = s.get("params")?.as_array()?.iter().map(parse_param).collect();
            Some(Shape {
                id: s.get("id")?.as_str()?.to_string(),
                name: s.get("name")?.as_str()?.to_string(),
                category: str_of(s, "category"),
                blurb: str_of(s, "blurb"),
                keywords: str_of(s, "keywords"),
                params: params?,
            })
        })();
        match parsed {
            Some(sh) if !sh.id.is_empty() => shapes.push(sh),
            _ => unreadable += 1,
        }
    }
    Ok(Catalogue { version, categories, shapes, unreadable })
}

impl Shape {
    pub fn param(&self, name: &str) -> Option<&Param> {
        self.params.iter().find(|p| p.name == name)
    }

    /// Does this shape start from a drawing? Then the picker says so and the settings screen opens the sketch pad.
    pub fn is_sketch(&self) -> bool {
        self.params.iter().any(|p| p.kind == Kind::Points)
    }
}

impl Catalogue {
    pub fn shape(&self, id: &str) -> Option<&Shape> {
        self.shapes.iter().find(|s| s.id == id)
    }

    /// Every word typed must appear (as the start of a word) in the shape's name, its category, its keywords or its blurb. Name
    /// matches rank first, so "gear" puts "Spur gear" above something that merely mentions a gear. An empty query is everything,
    /// in the hub's order. The phone's `ShapeCatalogue.search`.
    pub fn search(&self, query: &str) -> Vec<&Shape> {
        fn words(s: &str) -> Vec<String> {
            s.to_lowercase().split(|c: char| !c.is_alphanumeric()).filter(|w| !w.is_empty()).map(str::to_string).collect()
        }
        let terms = words(query);
        if terms.is_empty() {
            return self.shapes.iter().collect();
        }
        let cats: HashMap<&str, String> = self.categories.iter().map(|c| (c.id.as_str(), c.name.to_lowercase())).collect();
        let mut scored: Vec<(&Shape, usize, usize)> = Vec::new();
        for (i, s) in self.shapes.iter().enumerate() {
            let (name, keys, blurb) = (words(&s.name), words(&s.keywords), words(&s.blurb));
            let cat = words(cats.get(s.category.as_str()).map(String::as_str).unwrap_or(""));
            let (mut total, mut ok) = (0usize, true);
            for t in &terms {
                if name.iter().any(|w| w.starts_with(t.as_str())) {
                    total += if name.first() == Some(t) { 6 } else { 4 };
                } else if keys.iter().any(|w| w.starts_with(t.as_str())) {
                    total += 3;
                } else if cat.iter().any(|w| w.starts_with(t.as_str())) {
                    total += 2;
                } else if blurb.iter().any(|w| w.starts_with(t.as_str())) {
                    total += 1;
                } else {
                    ok = false;
                    break;
                }
            }
            if ok {
                scored.push((s, total, i));
            }
        }
        scored.sort_by(|a, b| b.1.cmp(&a.1).then(a.2.cmp(&b.2)));
        scored.into_iter().map(|x| x.0).collect()
    }
}

// ------------------------------------------------------------------------------------- the customer's settings

/// What the customer has chosen for one shape: setting name to value (a number, a switch, a choice or a list of points).
pub type Values = Map<String, Value>;

/// Inside the range, and on the step grid measured from the minimum so 0.25 steps stay 0.25 steps. Whole numbers for a count.
/// A step that would leave a gap before the maximum still lets the maximum itself through. The phone's `ShapeDraft.snap`.
pub fn snap(x: f64, p: &Param) -> f64 {
    if !x.is_finite() {
        return p.default.as_f64().unwrap_or(p.min);
    }
    let mut v = x.max(p.min).min(p.max);
    if p.kind == Kind::Int {
        return v.round();
    }
    if p.step > 0.0 && v < p.max {
        v = p.min + ((v - p.min) / p.step).round() * p.step;
    }
    v = v.max(p.min).min(p.max);
    (v * 1000.0).round() / 1000.0
}

pub fn defaults(shape: &Shape) -> Values {
    shape.params.iter().map(|p| (p.name.clone(), p.default.clone())).collect()
}

/// A setting's value, read the way the phone reads one it was handed: a value the shape does not have, or of the wrong kind,
/// keeps the setting's default; a number outside its range is moved inside it. NOTHING from the webview is trusted as it came.
pub fn normalise(shape: &Shape, given: &Values) -> Values {
    let mut out = defaults(shape);
    for p in &shape.params {
        let Some(v) = given.get(&p.name) else { continue };
        match p.kind {
            Kind::Num | Kind::Int => {
                if let Some(n) = v.as_f64() {
                    out.insert(p.name.clone(), num_json(snap(n, p)));
                }
            }
            Kind::Bool => {
                if v.is_boolean() {
                    out.insert(p.name.clone(), v.clone());
                }
            }
            Kind::Choice => {
                if let Some(s) = v.as_str().filter(|s| p.choices.iter().any(|c| c.value == *s)) {
                    out.insert(p.name.clone(), Value::String(s.to_string()));
                }
            }
            Kind::Points => {
                if let Some(pts) = parse_points(v) {
                    out.insert(p.name.clone(), points_json(&pts));
                }
            }
        }
    }
    out
}

fn value_of<'a>(values: &'a Values, p: &'a Param) -> &'a Value {
    values.get(&p.name).unwrap_or(&p.default)
}

fn number_of(values: &Values, p: &Param) -> f64 {
    value_of(values, p).as_f64().or_else(|| p.default.as_f64()).unwrap_or(0.0)
}

fn points_of(values: &Values, p: &Param) -> Vec<[f64; 2]> {
    parse_points(value_of(values, p)).unwrap_or_default()
}

/// Is this setting relevant right now? A setting that only matters when another is switched on is hidden otherwise.
pub fn is_visible(shape: &Shape, values: &Values, p: &Param) -> bool {
    let Some((other, equals)) = &p.when else { return true };
    let Some(o) = shape.param(other) else { return true };
    value_of(values, o) == equals
}

fn is_default(values: &Values, p: &Param) -> bool {
    value_of(values, p) == &p.default
}

pub fn all_default(shape: &Shape, values: &Values) -> bool {
    shape.params.iter().all(|p| is_default(values, p))
}

/// "wall thickness" -> "Wall thickness". The hub writes labels in lower case so they read inside a sentence.
pub fn capitalised(s: &str) -> String {
    let mut c = s.chars();
    match c.next() {
        Some(f) => f.to_uppercase().collect::<String>() + c.as_str(),
        None => String::new(),
    }
}

/// One change to the settings.
#[derive(Debug, Clone, Deserialize)]
#[serde(tag = "op", rename_all = "camelCase")]
pub enum Edit {
    /// Nothing changed: the screen is asking what it should look like.
    None,
    /// A slider moved.
    Number { name: String, value: f64 },
    /// A number TYPED. Rust reads the text.
    Typed { name: String, text: String },
    Flag { name: String, on: bool },
    Choice { name: String, value: String },
    Points { name: String, points: Vec<[f64; 2]> },
    Reset { name: String },
    ResetAll,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct Note {
    pub name: String,
    pub text: String,
}

/// Apply one change. Returns the new settings and, for a typed number that had to be moved or could not be read, the sentence.
pub fn apply(shape: &Shape, values: &Values, edit: &Edit) -> (Values, Option<Note>) {
    let mut v = normalise(shape, values);
    let mut note = None;
    match edit {
        Edit::None => {}
        Edit::Number { name, value } => {
            if let Some(p) = shape.param(name).filter(|p| matches!(p.kind, Kind::Num | Kind::Int)) {
                v.insert(p.name.clone(), num_json(snap(*value, p)));
            }
        }
        Edit::Typed { name, text } => {
            if let Some(p) = shape.param(name).filter(|p| matches!(p.kind, Kind::Num | Kind::Int)) {
                let cleaned = text.replace(',', ".");
                match cleaned.trim().parse::<f64>().ok().filter(|n| n.is_finite()) {
                    None => note = Some(Note { name: p.name.clone(), text: "That is not a number.".to_string() }),
                    Some(typed) => {
                        let snapped = snap(typed, p);
                        v.insert(p.name.clone(), num_json(snapped));
                        if typed < p.min || typed > p.max {
                            note = Some(Note {
                                name: p.name.clone(),
                                text: format!(
                                    "Limited to {}: the range is {} to {}.",
                                    with_unit(snapped, &p.unit),
                                    number_text(p.min),
                                    with_unit(p.max, &p.unit)
                                ),
                            });
                        }
                    }
                }
            }
        }
        Edit::Flag { name, on } => {
            if let Some(p) = shape.param(name).filter(|p| p.kind == Kind::Bool) {
                v.insert(p.name.clone(), Value::Bool(*on));
            }
        }
        Edit::Choice { name, value } => {
            if let Some(p) = shape.param(name).filter(|p| p.kind == Kind::Choice && p.choices.iter().any(|c| c.value == *value)) {
                v.insert(p.name.clone(), Value::String(value.clone()));
            }
        }
        Edit::Points { name, points } => {
            if let Some(p) = shape.param(name).filter(|p| p.kind == Kind::Points) {
                v.insert(p.name.clone(), points_json(points));
            }
        }
        Edit::Reset { name } => {
            if let Some(p) = shape.param(name) {
                v.insert(p.name.clone(), p.default.clone());
            }
        }
        Edit::ResetAll => v = defaults(shape),
    }
    (v, note)
}

// ------------------------------------------------------------------------------------- the settings screen

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(tag = "kind")]
pub enum Row {
    #[serde(rename = "number", rename_all = "camelCase")]
    Number {
        name: String,
        label: String,
        help: String,
        value: f64,
        value_text: String,
        min: f64,
        max: f64,
        min_text: String,
        max_text: String,
        /// The slider's step: a count moves by one; nothing moves by less than a thousandth.
        step: f64,
        /// What to put in the box when it is opened to type.
        edit_text: String,
        is_default: bool,
        reset_label: String,
    },
    #[serde(rename = "toggle", rename_all = "camelCase")]
    Toggle { name: String, label: String, help: String, on: bool },
    #[serde(rename = "choice", rename_all = "camelCase")]
    Choice { name: String, label: String, help: String, value: String, choices: Vec<Choice>, segmented: bool },
    #[serde(rename = "drawing", rename_all = "camelCase")]
    Drawing {
        name: String,
        label: String,
        help: String,
        /// "5 points · 40 × 30 mm", once there is something to measure.
        summary: Option<String>,
        points: Vec<[f64; 2]>,
        curve: Option<Vec<[f64; 2]>>,
        closed: bool,
        edit_label: &'static str,
        /// The width of the line to be printed, for an open drawing that has one.
        line_width: Option<f64>,
    },
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct Group {
    pub title: String,
    pub rows: Vec<Row>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct EditorView {
    pub shape_id: String,
    pub title: String,
    pub blurb: String,
    /// What the name box starts as: the shape's own name.
    pub default_name: String,
    /// The settings as they stand, to be sent back with the next change.
    pub values: Values,
    pub groups: Vec<Group>,
    pub all_default: bool,
    pub sketch_problem: Option<String>,
    pub note: Option<Note>,
    pub not_saved_note: &'static str,
}

fn row_for(shape: &Shape, values: &Values, p: &Param) -> Row {
    let help = p.help.clone();
    let label = capitalised(&p.label);
    match p.kind {
        Kind::Num | Kind::Int => {
            let v = number_of(values, p);
            Row::Number {
                name: p.name.clone(),
                label,
                help,
                value: v,
                value_text: with_unit(v, &p.unit),
                min: p.min,
                max: p.max,
                min_text: with_unit(p.min, &p.unit),
                max_text: with_unit(p.max, &p.unit),
                step: if p.kind == Kind::Int { 1.0 } else { p.step.max(0.001) },
                edit_text: number_text(v),
                is_default: is_default(values, p),
                reset_label: format!("Reset {} to {}", p.label, with_unit(p.default.as_f64().unwrap_or(0.0), &p.unit)),
            }
        }
        Kind::Bool => Row::Toggle { name: p.name.clone(), label, help, on: value_of(values, p).as_bool().unwrap_or(false) },
        Kind::Choice => Row::Choice {
            name: p.name.clone(),
            label,
            help,
            value: value_of(values, p).as_str().unwrap_or("").to_string(),
            choices: p.choices.clone(),
            segmented: p.choices.len() <= 3,
        },
        Kind::Points => {
            let pts = points_of(values, p);
            let sk = sketch::Sketch::new(p, pts.clone());
            Row::Drawing {
                name: p.name.clone(),
                label,
                help,
                summary: sk.size().map(|(w, h)| format!("{} points \u{00B7} {} \u{00D7} {} mm", pts.len(), number_text(w.round()), number_text(h.round()))),
                curve: (sk.mode == sketch::Mode::Smooth && pts.len() >= 3).then(|| sk.smooth_curve(14)),
                closed: sk.is_closed(),
                points: pts,
                edit_label: "Edit the drawing",
                line_width: shape.param("line_width").map(|w| number_of(values, w)),
            }
        }
    }
}

/// Why a drawing cannot be built, if one cannot: the first shape setting that is a drawing the hub would refuse.
pub fn sketch_problem(shape: &Shape, values: &Values) -> Option<String> {
    shape.params.iter().filter(|p| p.kind == Kind::Points).find_map(|p| sketch::Sketch::new(p, points_of(values, p)).problem().map(|x| x.message))
}

/// The settings screen for one shape, from the settings as they stand.
pub fn editor_view(shape: &Shape, values: &Values, note: Option<Note>) -> EditorView {
    let values = normalise(shape, values);
    let mut order: Vec<String> = Vec::new();
    let mut by: HashMap<String, Vec<Row>> = HashMap::new();
    // The settings in the order the hub gave them, grouped under the hub's own headings ("Size", "Holes", ...). A group keeps the
    // place of its first setting, so the screen reads the way the hub's author laid it out. A group with nothing relevant is not drawn.
    for p in &shape.params {
        if !by.contains_key(&p.group) {
            order.push(p.group.clone());
            by.insert(p.group.clone(), Vec::new());
        }
        if is_visible(shape, &values, p) {
            by.get_mut(&p.group).expect("inserted above").push(row_for(shape, &values, p));
        }
    }
    let groups = order.into_iter().filter_map(|g| by.remove(&g).filter(|r| !r.is_empty()).map(|rows| Group { title: g, rows })).collect();
    EditorView {
        shape_id: shape.id.clone(),
        title: shape.name.clone(),
        blurb: shape.blurb.clone(),
        default_name: shape.name.clone(),
        all_default: all_default(shape, &values),
        sketch_problem: sketch_problem(shape, &values),
        values,
        groups,
        note,
        not_saved_note: NOT_SAVED_NOTE,
    }
}

/// The Build it button: whether it is lit, why not, and what it says.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct BuildBar {
    pub can_build: bool,
    pub reason: Option<String>,
    /// The reason is drawn only once there is a name to blame it on, or a drawing that is wrong: an empty name box on a fresh
    /// screen is not an accusation.
    pub show_reason: bool,
    pub button: &'static str,
}

/// `refusal` is the hub's own sentence for the settings now on screen, when its preview said no.
pub fn build_bar(shape: &Shape, values: &Values, name: &str, refusal: Option<&str>, building: bool) -> BuildBar {
    let values = normalise(shape, values);
    let trimmed = name.trim();
    let sketch = sketch_problem(shape, &values);
    let reason = if trimmed.is_empty() {
        Some(NEEDS_A_NAME.to_string())
    } else if let Some(s) = sketch.clone() {
        Some(s)
    } else {
        refusal.map(str::to_string)
    };
    BuildBar {
        can_build: !building && reason.is_none(),
        show_reason: reason.is_some() && (!trimmed.is_empty() || sketch.is_some()),
        reason,
        button: if building { "Building\u{2026}" } else { "Build it" },
    }
}

// ------------------------------------------------------------------------------------- the copy kept on this computer

/// The shape library is KEPT on this computer, so the picker opens at once the second time and still opens with no hub (the
/// phone's `ShapeLibrary.catalogue.json`). One file in the app's own folder: the hub's catalogue exactly as it sent it, written
/// beside and renamed so a crash cannot leave half a file. It is REPLACED whenever the hub's differs (`version` changes with
/// anything in it), and a copy that cannot be read is no copy, never an error: the library is fetched instead.
pub const COPY_FORMAT: u64 = 1;

fn copy_file(dir: &Path) -> std::path::PathBuf {
    dir.join("shape_library.json")
}

/// `hub` names the hub the library came from (`AppState::hub_scope`). A copy kept for another hub is no copy: this computer can
/// be re-paired to a different Mac, and its shapes are not this one's.
pub fn read_copy(dir: Option<&Path>, hub: &str) -> Option<Catalogue> {
    let bytes = std::fs::read(copy_file(dir?)).ok()?;
    let v: Value = serde_json::from_slice(&bytes).ok()?;
    if v.get("format").and_then(Value::as_u64) != Some(COPY_FORMAT) {
        return None;
    }
    if v.get("hub").and_then(Value::as_str) != Some(hub) {
        return None;
    }
    let c = parse_catalogue(v.get("catalogue")?).ok()?;
    (!c.shapes.is_empty()).then_some(c)
}

pub fn write_copy(dir: Option<&Path>, raw: &Value, hub: &str) {
    let Some(dir) = dir else { return };
    if std::fs::create_dir_all(dir).is_err() {
        return;
    }
    let path = copy_file(dir);
    let tmp = path.with_extension("json.tmp");
    if let Ok(b) = serde_json::to_vec(&json!({"format": COPY_FORMAT, "hub": hub, "catalogue": raw})) {
        if std::fs::write(&tmp, b).is_ok() && std::fs::rename(&tmp, &path).is_err() {
            let _ = std::fs::remove_file(&tmp);
        }
    }
}

/// Throw the kept copy away (pairing with another hub, or forgetting this one). Nothing there is nothing to do.
pub fn forget_copy(dir: Option<&Path>) {
    if let Some(dir) = dir {
        let _ = std::fs::remove_file(copy_file(dir));
    }
}

/// What the background refresh found. `load` is set only when the hub's library differs from the one on screen.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct RefreshView {
    pub changed: bool,
    pub load: Option<LoadView>,
}

// ------------------------------------------------------------------------------------- the picker

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Chip {
    /// None is "All".
    pub id: Option<String>,
    pub name: String,
    pub count: usize,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(tag = "state", rename_all = "camelCase")]
pub enum LoadView {
    #[serde(rename = "ready", rename_all = "camelCase")]
    Ready {
        version: String,
        search_placeholder: String,
        chips: Vec<Chip>,
        total: usize,
        unreadable: Option<String>,
        /// This came from the copy kept on this computer, so the hub has not been asked yet: the window opens at once and then asks
        /// `shapes_refresh` in the background (the phone's `ShapeLibrary.load`).
        from_copy: bool,
    },
    #[serde(rename = "outOfDate", rename_all = "camelCase")]
    OutOfDate { title: &'static str, message: &'static str },
    #[serde(rename = "failed", rename_all = "camelCase")]
    Failed { title: &'static str, message: String },
}

pub fn load_view(c: &Catalogue) -> LoadView {
    load_view_from(c, false)
}

pub fn load_view_from(c: &Catalogue, from_copy: bool) -> LoadView {
    let mut chips = vec![Chip { id: None, name: "All".to_string(), count: c.shapes.len() }];
    chips.extend(c.categories.iter().map(|k| Chip { id: Some(k.id.clone()), name: k.name.clone(), count: k.count }));
    LoadView::Ready {
        version: c.version.clone(),
        search_placeholder: format!("Search {} shapes", c.shapes.len()),
        chips,
        total: c.shapes.len(),
        from_copy,
        unreadable: (c.unreadable > 0).then(|| {
            if c.unreadable == 1 { "1 shape from your Mac couldn't be read and is left out.".to_string() } else { format!("{} shapes from your Mac couldn't be read and are left out.", c.unreadable) }
        }),
    }
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Tile {
    pub id: String,
    pub name: String,
    pub blurb: String,
    /// Starts from a drawing: the tile carries a pencil.
    pub sketch: bool,
    /// Shown under the name while searching, so a match says where it lives.
    pub category: Option<String>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Section {
    pub id: String,
    /// Empty for a list of matches.
    pub title: String,
    pub subtitle: Option<String>,
    pub tiles: Vec<Tile>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct NoMatch {
    pub title: String,
    pub hint: &'static str,
    pub clear_label: &'static str,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Browse {
    pub searching: bool,
    /// "3 shapes", while searching.
    pub count_text: Option<String>,
    pub sections: Vec<Section>,
    pub no_match: Option<NoMatch>,
}

fn tile(s: &Shape, category: Option<&str>) -> Tile {
    Tile { id: s.id.clone(), name: s.name.clone(), blurb: s.blurb.clone(), sketch: s.is_sketch(), category: category.map(str::to_string) }
}

/// What the picker shows for what is typed and which category is chosen. Browsing groups the shapes under their categories, in the
/// hub's order, with the shapes used lately on top; searching is one list, best match first. The phone's `ShapePickerQuery`.
pub fn browse(c: &Catalogue, query: &str, category: Option<&str>, recent: &[String]) -> Browse {
    let searching = !query.trim().is_empty();
    if searching {
        let cat_name = |id: &str| c.categories.iter().find(|k| k.id == id).map(|k| k.name.clone());
        let hits: Vec<Tile> =
            c.search(query).into_iter().filter(|s| category.is_none() || Some(s.category.as_str()) == category).map(|s| tile(s, cat_name(&s.category).as_deref())).collect();
        if hits.is_empty() {
            return Browse {
                searching,
                count_text: None,
                sections: vec![],
                no_match: Some(NoMatch { title: format!("No shape matches \u{201C}{query}\u{201D}."), hint: NO_SHAPE_HINT, clear_label: "Clear search" }),
            };
        }
        let n = hits.len();
        return Browse {
            searching,
            count_text: Some(if n == 1 { "1 shape".to_string() } else { format!("{n} shapes") }),
            sections: vec![Section { id: "matches".to_string(), title: String::new(), subtitle: None, tiles: hits }],
            no_match: None,
        };
    }
    let mut sections = Vec::new();
    if category.is_none() {
        let tiles: Vec<Tile> = recent.iter().filter_map(|id| c.shape(id)).map(|s| tile(s, None)).collect();
        if !tiles.is_empty() {
            sections.push(Section { id: "recent".to_string(), title: "Recently used".to_string(), subtitle: None, tiles });
        }
    }
    for k in c.categories.iter().filter(|k| category.is_none() || Some(k.id.as_str()) == category) {
        let tiles: Vec<Tile> = c.shapes.iter().filter(|s| s.category == k.id).map(|s| tile(s, None)).collect();
        if !tiles.is_empty() {
            sections.push(Section { id: k.id.clone(), title: k.name.clone(), subtitle: Some(k.blurb.clone()).filter(|b| !b.is_empty()), tiles });
        }
    }
    Browse { searching, count_text: None, sections, no_match: None }
}

// ------------------------------------------------------------------------------------- pictures

/// Where the model sits and where the camera starts, for the viewer's own `setCamera` and `setModel`.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Frame {
    pub placement: Placement,
    pub camera: CameraView,
}

/// A model on no plate: a soft floor under it and a camera that frames it. The shape views have no plate, as on the phone.
pub fn frame_of(mesh: &stl::Mesh) -> Frame {
    let extent = mesh.extent();
    let (cam, frame, scene) = viewer::model_framing(Some(&extent), None);
    Frame { placement: viewer::placement(Some(&extent), viewer::Fit::Unknown), camera: viewer::camera_view(cam, frame, scene) }
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PictureItem {
    pub id: String,
    pub part: DrawPart,
    pub frame: Frame,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PictureFailure {
    pub id: String,
    pub reason: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(tag = "then", rename_all = "camelCase")]
pub enum Next {
    /// Nothing more to wait for.
    Stop,
    /// Ask for the next page after this many milliseconds.
    #[serde(rename_all = "camelCase")]
    Again { wait_ms: u64 },
    /// The hub's library changed while pictures were being fetched: load it again.
    Reload,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PicturesView {
    pub pictures: Vec<PictureItem>,
    pub failed: Vec<PictureFailure>,
    /// "Drawing pictures of the shapes. 12 to go.", while there are any.
    pub pending_text: Option<String>,
    pub next: Next,
}

/// Everything the feature remembers between calls. The webview holds the settings and the pictures it has drawn; this holds the
/// hub's library, which pictures the webview already has, and the last few previews.
#[derive(Default)]
pub struct Session {
    pub catalogue: Option<Catalogue>,
    delivered: HashSet<String>,
    failures: HashMap<String, String>,
    stalls: usize,
    memory: HashMap<String, Ready>,
    order: Vec<String>,
}

impl Session {
    /// The hub's library has arrived. A NEW version throws away everything learned from the old one: a shape that was redrawn
    /// must get a new picture, and a preview of the old shape is not a preview of the new one. `have` is the webview's own list of
    /// pictures it holds for `have_version`; they count only if that is this version.
    pub fn adopt(&mut self, fresh: Catalogue, have_version: Option<&str>, have: &[String]) {
        let changed = self.catalogue.as_ref().map(|c| c.version.as_str()) != Some(fresh.version.as_str());
        if changed {
            self.failures.clear();
            self.memory.clear();
            self.order.clear();
        }
        self.delivered = if have_version == Some(fresh.version.as_str()) {
            have.iter().filter(|id| fresh.shape(id).is_some()).cloned().collect()
        } else {
            HashSet::new()
        };
        self.stalls = 0;
        self.catalogue = Some(fresh);
    }

    /// The shapes with no picture and no reason for having none, in the hub's order.
    pub fn missing(&self) -> Vec<String> {
        match &self.catalogue {
            None => vec![],
            Some(c) => c.shapes.iter().map(|s| s.id.clone()).filter(|id| !self.delivered.contains(id) && !self.failures.contains_key(id)).collect(),
        }
    }

    pub fn next_ids(&self) -> Vec<String> {
        self.missing().into_iter().take(PICTURES_PER_ASK).collect()
    }

    /// One answer from `GET /v1/cad/shapes/thumbnails`, taken in. The phone's `drawMissingPictures`, one turn of its loop: a
    /// shape the hub could not draw is named with the hub's reason and never silently left out; an answer that moved nothing
    /// forward is waited on only while the hub says it is still drawing.
    pub fn absorb(&mut self, page: &Value) -> PicturesView {
        let version = page.get("version").and_then(Value::as_str).unwrap_or("");
        let ours = self.catalogue.as_ref().map(|c| c.version.clone()).unwrap_or_default();
        if version != ours {
            return PicturesView { pictures: vec![], failed: vec![], pending_text: None, next: Next::Reload };
        }
        let before = self.missing().len();
        let mut failed = Vec::new();
        for f in page.get("failed").and_then(Value::as_array).into_iter().flatten() {
            if let (Some(id), Some(reason)) = (f.get("id").and_then(Value::as_str), f.get("reason").and_then(Value::as_str)) {
                self.failures.insert(id.to_string(), reason.to_string());
                failed.push(PictureFailure { id: id.to_string(), reason: reason.to_string() });
            }
        }
        let mut pictures = Vec::new();
        for t in page.get("thumbs").and_then(Value::as_array).into_iter().flatten() {
            let Some(id) = t.get("id").and_then(Value::as_str) else { continue };
            let mesh = t.get("stl").and_then(Value::as_str).and_then(|s| B64.decode(s.as_bytes()).ok()).and_then(|b| stl::parse(&b));
            match mesh {
                Some(m) => {
                    self.delivered.insert(id.to_string());
                    pictures.push(PictureItem { id: id.to_string(), part: m.draw_part(), frame: frame_of(&m) });
                }
                None => {
                    self.failures.insert(id.to_string(), PICTURE_UNDRAWABLE.to_string());
                    failed.push(PictureFailure { id: id.to_string(), reason: PICTURE_UNDRAWABLE.to_string() });
                }
            }
        }
        let after = self.missing().len();
        let pending = page.get("pending").and_then(Value::as_u64).unwrap_or(0);
        let more = page.get("more").and_then(Value::as_array).map(|a| !a.is_empty()).unwrap_or(false);
        let next = if after == 0 {
            Next::Stop
        } else if after >= before {
            // An answer that moved nothing forward. Nothing left to wait for means it never will.
            if pending == 0 && !more {
                Next::Stop
            } else {
                self.stalls += 1;
                if self.stalls >= MAX_STALLS {
                    Next::Stop
                } else if more {
                    Next::Again { wait_ms: 0 }
                } else {
                    Next::Again { wait_ms: STALL_WAIT_MS }
                }
            }
        } else {
            Next::Again { wait_ms: 0 }
        };
        PicturesView { pictures, failed, pending_text: pending_text(after), next }
    }
}

pub fn pending_text(n: usize) -> Option<String> {
    (n > 0).then(|| format!("Drawing pictures of the shapes. {n} to go."))
}

// ------------------------------------------------------------------------------------- the live preview

/// What a good preview looks like on screen.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Ready {
    pub part: DrawPart,
    pub frame: Frame,
    /// "40 × 30 × 20 mm".
    pub size_text: String,
    /// W, D and H as the chips under the model read them: to a tenth of a millimetre.
    pub dims: Vec<Dim>,
    /// "10.0 cm³".
    pub volume_text: String,
    /// The camera for each of the phone's four views (`ViewPreset`), all at the distance the model was framed from.
    pub views: Vec<ViewOption>,
    /// The size box: a wire box round the model, as 24 end points (12 edges), in the scene's own space.
    pub size_box: SizeBox,
    /// The colour the model is drawn in while the wireframe is on (the phone's `ModelStyle.edge`).
    pub wire_hex: &'static str,
}

/// The phone's `ViewPreset`: Isometric, Front, Top, Right. `dir` is from the model to the camera, in scene space (Y up, the
/// printer's front toward +Z), exactly the phone's numbers.
pub const VIEW_PRESETS: [(&str, &str, [f32; 3]); 4] = [
    ("isometric", "Isometric", [0.75, 0.62, 1.0]),
    ("front", "Front", [0.0, 0.10, 1.0]),
    ("top", "Top", [0.0, 1.0, 0.012]),
    ("right", "Right", [1.0, 0.10, 0.0]),
];

/// The phone's `ModelStyle.edge` and `.bounds`, as hex.
pub const WIRE_HEX: &str = "#1A2B45";
pub const SIZE_BOX_HEX: &str = "#FF6BA1";

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ViewOption {
    pub id: &'static str,
    pub title: &'static str,
    pub camera: CameraView,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SizeBox {
    pub points: Vec<[f32; 3]>,
    pub hex: &'static str,
}

/// One preset's camera: the same target and distance as `home`, looking from the preset's direction. The up-and-down limits are
/// widened to include it, so the Top view is not pulled back down to the orbit's usual ceiling.
pub fn preset_camera(home: &CameraView, dir: [f32; 3]) -> CameraView {
    let len = (dir[0] * dir[0] + dir[1] * dir[1] + dir[2] * dir[2]).sqrt().max(1e-6);
    let d = [dir[0] / len, dir[1] / len, dir[2] / len];
    let off = [home.position[0] - home.target[0], home.position[1] - home.target[1], home.position[2] - home.target[2]];
    let dist = (off[0] * off[0] + off[1] * off[1] + off[2] * off[2]).sqrt();
    let polar = d[1].clamp(-1.0, 1.0).acos();
    CameraView {
        position: [home.target[0] + d[0] * dist, home.target[1] + d[1] * dist, home.target[2] + d[2] * dist],
        min_polar: home.min_polar.min(polar),
        max_polar: home.max_polar.max(polar),
        ..home.clone()
    }
}

pub fn views_for(home: &CameraView) -> Vec<ViewOption> {
    VIEW_PRESETS.iter().map(|(id, title, dir)| ViewOption { id, title, camera: preset_camera(home, *dir) }).collect()
}

/// The phone's `boundsNode`: the model's footprint centred on the middle and its height standing on the plate.
pub fn size_box(size: [f64; 3]) -> SizeBox {
    let (w, d, h) = ((size[0] / 2.0) as f32, (size[1] / 2.0) as f32, size[2] as f32);
    let c = [[-w, 0.0, -d], [w, 0.0, -d], [w, 0.0, d], [-w, 0.0, d], [-w, h, -d], [w, h, -d], [w, h, d], [-w, h, d]];
    let pairs = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)];
    SizeBox { points: pairs.iter().flat_map(|(a, b)| [c[*a], c[*b]]).collect(), hex: SIZE_BOX_HEX }
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct Dim {
    pub axis: &'static str,
    pub text: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(tag = "state", rename_all = "camelCase")]
pub enum PreviewView {
    /// A model. `reframe` says the camera should be set again: the first view of a screen, or a size very different from the last.
    #[serde(rename = "ready", rename_all = "camelCase")]
    Ready { key: String, model: Ready, reframe: bool, remembered: bool },
    /// The hub understood and said no, in words. Fixable by changing a setting. The last good model STAYS on screen under it.
    #[serde(rename = "refused", rename_all = "camelCase")]
    Refused { message: String },
    /// Something other than a refusal: no connection, no engine. The last good model stays.
    #[serde(rename = "failed", rename_all = "camelCase")]
    Failed { message: String },
}

pub fn ready_from(mesh: &stl::Mesh) -> Ready {
    let s = mesh.size();
    let tenth = |v: f64| number_text((v * 10.0).round() / 10.0);
    Ready {
        part: mesh.draw_part(),
        frame: frame_of(mesh),
        size_text: format!("{} mm", s.iter().map(|v| number_text(*v)).collect::<Vec<_>>().join(" \u{00D7} ")),
        dims: vec![Dim { axis: "W", text: tenth(s[0]) }, Dim { axis: "D", text: tenth(s[1]) }, Dim { axis: "H", text: tenth(s[2]) }],
        volume_text: format!("{:.1} cm\u{00B3}", mesh.volume_cm3()),
        views: views_for(&frame_of(mesh).camera),
        size_box: size_box(s),
        wire_hex: WIRE_HEX,
    }
}

/// The body of `POST /v1/cad/preview`, and the key a remembered preview is filed under (the same settings, whatever order they
/// were set in, are the same key).
pub fn preview_body(shape: &Shape, values: &Values) -> Value {
    json!({ "kind": shape.id, "params": Value::Object(normalise(shape, values)) })
}

pub fn preview_key(body: &Value) -> String {
    serde_json::to_string(body).unwrap_or_default()
}

/// The camera is set again when this is the first view, or the model is much bigger or smaller than the one it was framed for.
pub fn needs_reframe(previous_radius: Option<f32>, radius: f32) -> bool {
    match previous_radius {
        None => true,
        Some(p) if p > 0.0 => !(0.8..=1.25).contains(&(radius / p)),
        Some(_) => true,
    }
}

impl Session {
    pub fn remembered(&self, key: &str) -> Option<&Ready> {
        self.memory.get(key)
    }

    pub fn remember(&mut self, key: &str, r: Ready) {
        self.memory.insert(key.to_string(), r);
        self.order.retain(|k| k != key);
        self.order.push(key.to_string());
        if self.order.len() > MEMORY_LIMIT {
            let oldest = self.order.remove(0);
            self.memory.remove(&oldest);
        }
    }
}

/// What the hub's answer to a preview means on screen. A 422 is the hub saying that setting does not work with the others, in
/// words; any other refusal, and a transport failure, is something else. The phone's `ShapePreviewDriver`.
pub fn preview_from(result: Result<Vec<u8>, crate::hub::HubError>) -> Result<stl::Mesh, PreviewView> {
    use crate::hub::HubError;
    match result {
        Ok(bytes) => stl::parse(&bytes).ok_or(PreviewView::Failed { message: PREVIEW_UNREADABLE.to_string() }),
        Err(HubError::Refused { status: 422, reason, .. }) => Err(PreviewView::Refused { message: reason }),
        Err(e @ HubError::Refused { .. }) => {
            let said = e.to_string();
            Err(PreviewView::Failed { message: if said.starts_with(crate::hub::UNSAID_PREFIX) { ENGINE_REFUSED.to_string() } else { said } })
        }
        Err(e) => Err(PreviewView::Failed { message: e.to_string() }),
    }
}

// ------------------------------------------------------------------------------------- building

/// The part document that starts a design from this shape (the phone's `ShapeDraft.part`).
pub fn part_document(shape: &Shape, values: &Values, name: &str) -> Value {
    json!({
        "schema": 1,
        "name": name,
        "description": format!("Made in PrinterPilot from the {} shape.", shape.name.to_lowercase()),
        "ops": [{ "id": "body", "op": "shape", "kind": shape.id, "params": Value::Object(normalise(shape, values)) }],
    })
}

/// The body of `POST /v1/cad/designs`, or the first thing wrong. Built from the settings and the name, and nothing computed
/// elsewhere. A refusal here sends NOTHING.
pub fn build_body(shape: &Shape, values: &Values, name: &str) -> Result<Value, String> {
    let n = name.trim();
    if n.is_empty() {
        return Err(NEEDS_A_NAME.to_string());
    }
    if let Some(why) = sketch_problem(shape, &normalise(shape, values)) {
        return Err(why);
    }
    Ok(json!({ "part": part_document(shape, values, n), "intent": format!("Started from the {} shape.", shape.name.to_lowercase()) }))
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct CheckRow {
    pub check: String,
    /// "pass", "fail" or "unknown": "I could not tell" is a different thing from a failure and is not drawn as one.
    pub state: &'static str,
    pub sentence: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Built {
    pub title: &'static str,
    pub design: String,
    pub revision: String,
    pub name: String,
    pub size_text: Option<String>,
    pub volume_text: Option<String>,
    /// The hub's own sentence about whether this is ready to print. Not ours: it knows what it could and could not check.
    pub summary: Option<String>,
    pub checks_title: Option<&'static str>,
    pub checks: Vec<CheckRow>,
    pub saved_where: &'static str,
}

/// "40 × 40 × 20 mm": whole millimetres unless the number needs more, so a tray that is 40 mm wide does not read "40.0".
fn dimensions_text(d: &[f64]) -> Option<String> {
    (d.len() == 3).then(|| {
        let part = |v: f64| if v == v.round() { format!("{}", v as i64) } else { format!("{v:.1}") };
        format!("{} mm", d.iter().map(|v| part(*v)).collect::<Vec<_>>().join(" \u{00D7} "))
    })
}

/// The hub's answer to `POST /v1/cad/designs`, drawn. An answer that names no design is an error that says the hub may still have
/// made one.
pub fn built_from(raw: &Value) -> Result<Built, String> {
    let cannot = |why: &str| format!("The hub's answer could not be read ({why}). If it finished, the design is in your Library.");
    if !raw.is_object() {
        return Err(cannot("it was not an object"));
    }
    let design = raw.get("design").and_then(Value::as_str).filter(|s| !s.is_empty()).ok_or_else(|| cannot("it did not name the design"))?;
    let revision = raw.get("revision").and_then(Value::as_str).filter(|s| !s.is_empty()).ok_or_else(|| cannot("it did not name the version"))?;
    let name = raw.get("name").and_then(Value::as_str).filter(|s| !s.trim().is_empty()).unwrap_or(design);
    let dims: Option<Vec<f64>> = raw.get("dimensions_mm").and_then(Value::as_array).map(|a| a.iter().filter_map(Value::as_f64).collect());
    let checks: Vec<CheckRow> = raw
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
        .unwrap_or_default();
    Ok(Built {
        title: "Built",
        design: design.to_string(),
        revision: revision.to_string(),
        name: name.to_string(),
        size_text: dims.as_deref().and_then(dimensions_text),
        volume_text: raw.get("volume_cm3").and_then(Value::as_f64).filter(|v| v.is_finite()).map(|v| format!("{v:.1} cm\u{00B3} of plastic")),
        summary: raw.get("summary").and_then(Value::as_str).filter(|s| !s.is_empty()).map(str::to_string),
        checks_title: (!checks.is_empty()).then_some("Checks"),
        checks,
        saved_where: SAVED_WHERE,
    })
}


// ------------------------------------------------------------------------------------- the words every screen shows

/// The sentences and labels the screens draw that do not depend on a shape, handed over once so the window writes none of them.
/// No hub call.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Words {
    pub title: &'static str,
    pub back: &'static str,
    pub loading: &'static str,
    pub try_again: &'static str,
    pub reset: &'static str,
    /// Hands this shape, as set up, to the step workbench as the first step of a new design.
    pub add_another_shape: &'static str,
    pub clear_search: &'static str,
    pub name_label: &'static str,
    pub name_placeholder: &'static str,
    pub no_webgl: &'static str,
    pub building_preview: &'static str,
    pub reset_view: &'static str,
    /// The 3D view's three buttons (the phone's labels): the view menu, the size box, the wireframe.
    pub views: &'static str,
    pub show_size_box: &'static str,
    pub show_wireframe: &'static str,
    pub sketch: SketchWords,
    pub built: BuiltWords,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SketchWords {
    pub draw: &'static str,
    pub numbers: &'static str,
    pub cancel: &'static str,
    pub done: &'static str,
    pub undo: &'static str,
    pub redo: &'static str,
    pub delete_point: &'static str,
    pub snap_on: &'static str,
    pub snap_off: &'static str,
    pub start_again: &'static str,
    pub clear_all: &'static str,
    pub fit: &'static str,
    pub add_a_point: &'static str,
    pub across: &'static str,
    pub back: &'static str,
    pub canvas_label: &'static str,
    pub empty_hint: &'static str,
    /// How close, in screen pixels, a pointer must be to a point to take hold of it, and to a line to add into it.
    pub grab_px: f64,
    pub line_px: f64,
    /// The grid snap when it is on, in millimetres.
    pub snap_mm: f64,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct BuiltWords {
    pub done: &'static str,
    pub look_in_models: &'static str,
    pub make_another: &'static str,
    pub open_steps: &'static str,
}

pub fn words() -> Words {
    Words {
        title: "Start from a shape",
        back: "\u{2039} Make",
        loading: LOADING,
        try_again: "Try again",
        reset: "Reset",
        add_another_shape: "Add another shape",
        clear_search: "Clear search",
        name_label: "Name",
        name_placeholder: "What is it?",
        no_webgl: viewer::NO_WEBGL,
        building_preview: "Building a preview\u{2026}",
        reset_view: "Reset the view",
        views: "Views",
        show_size_box: "Show the size box",
        show_wireframe: "Show the wireframe",
        sketch: SketchWords {
            draw: "Draw",
            numbers: "Numbers",
            cancel: "Cancel",
            done: "Done",
            undo: "Undo",
            redo: "Redo",
            delete_point: "Delete point",
            snap_on: "Snap on",
            snap_off: "Snap off",
            start_again: "Start again",
            clear_all: "Clear all",
            fit: "Fit",
            add_a_point: "Add a point",
            across: "across (mm)",
            back: "back (mm)",
            canvas_label: "Drawing area. Use the Numbers view to edit points without drawing.",
            empty_hint: sketch::EMPTY_HINT,
            grab_px: 22.0,
            line_px: 14.0,
            snap_mm: 5.0,
        },
        built: BuiltWords { done: "Done", look_in_models: "Look in Models", make_another: "Make another", open_steps: "Open the steps" },
    }
}

// ------------------------------------------------------------------------------------- the shapes used lately

fn recent_file(dir: &Path) -> std::path::PathBuf {
    dir.join("recent_shapes.json")
}

/// The shapes this customer started from lately, newest first. A file that cannot be read is no history, never an error.
pub fn recent_ids(dir: Option<&Path>) -> Vec<String> {
    let Some(dir) = dir else { return vec![] };
    std::fs::read(recent_file(dir))
        .ok()
        .and_then(|b| serde_json::from_slice::<Vec<String>>(&b).ok())
        .map(|v| v.into_iter().take(RECENT_LIMIT).collect())
        .unwrap_or_default()
}

pub fn add_recent(dir: Option<&Path>, id: &str) {
    let Some(dir) = dir else { return };
    let mut list: Vec<String> = recent_ids(Some(dir)).into_iter().filter(|x| x != id).collect();
    list.insert(0, id.to_string());
    list.truncate(RECENT_LIMIT);
    if std::fs::create_dir_all(dir).is_ok() {
        if let Ok(b) = serde_json::to_vec(&list) {
            let _ = std::fs::write(recent_file(dir), b);
        }
    }
}

#[cfg(test)]
mod tests;
