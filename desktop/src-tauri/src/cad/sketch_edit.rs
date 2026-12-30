//! THE CONSTRAINED SKETCH EDITOR: lines, arcs and circles on a flat plane, held in shape by rules and measurements that the hub
//! solves (`POST /v1/cad/sketch/solve`). The Mac twin of the phone's sketch editor for the `extrude` and `revolve` steps.
//!
//! WHAT THE APP KNOWS COMES FROM THE HUB. The rules, the operands each one takes, whether it carries a measurement and its range,
//! the kinds of thing that can be drawn, the limits and which plane it is drawn on are all read from the vocabulary's `sketch`
//! object (`Spec`). The rules palette is that list filtered by what is selected: a rule appears when the selection fits one of
//! the shapes the hub says it takes. A rule the hub adds tomorrow appears here with its own words and no change to this app.
//!
//! RUST DECIDES, THE WEBVIEW DRAWS. The working copy of the sketch, the selection, the tool, the undo history and the last solve
//! live in `Editor`, here. The window reports pointer positions in millimetres and draws `EditorView`. Hit-testing, snapping,
//! what a click with each tool does, which rules fit the selection, the starting value of a new measurement, where each
//! dimension label sits and every sentence are decided below.
//!
//! WHAT IT SENDS: only the solve, which is a READ (the hub moves points and writes nothing). It is asked for after a drag ends or
//! the drawing changes, never while the pointer is moving: dragging moves the point here, locally. An answer that comes back after
//! the drawing changed again is thrown away (`apply_solve` checks the generation), so a slow answer never undoes a newer edit.
//! Nothing is saved: "Done" hands the sketch to the step, and the design's own Save is the only write.
//!
//! THREAT MODEL: accidents (a stale solve overwriting a newer drag, a rule pointed at the wrong kind of thing, a measurement
//! typed outside the hub's range, a deleted line leaving rules that name it). Not a hub that lies.

use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, BTreeSet};

use crate::shapes::{num_json, number_text};

pub type Pt = [f64; 2];

/// Placing with grid snapping on puts points on whole millimetres.
pub const GRID_MM: f64 = 1.0;
/// How many undo steps the editor keeps.
pub const UNDO_LIMIT: usize = 80;
/// The angle (degrees) within which a new line is taken to be meant level or upright, and gets that rule.
pub const LEVEL_WITHIN_DEG: f64 = 3.0;

pub const PALETTE_HINT: &str = "Select points, lines, arcs or circles to see the rules that fit them.";
pub const NOTHING_FITS: &str = "No rule fits this selection. Select one or two things.";
pub const STALE: &str = "Checking the sketch\u{2026}";
pub const NOT_YET: &str = "Not checked yet.";
pub const PINNED: &str = "That point is pinned where it is. Remove its pin rule to move it.";
pub const NOT_A_MEASUREMENT: &str = "That rule has no number to change.";
pub const WORKED_OUT_LATER: &str = "Your Mac works that formula out when it builds the picture, and solves the sketch with it then.";
pub const FIXED_TYPE: &str = "fixed";

// ------------------------------------------------------------------------------------------------- what the hub publishes

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RuleSpec {
    #[serde(rename = "type")]
    pub kind: String,
    /// The hub's own sentence: "keeps two lines parallel".
    pub what: String,
    /// The shapes of operand it takes, each a list of (field, kind) with kind "point", "line", "curve" or "line|curve".
    pub takes: Vec<Vec<(String, String)>>,
    /// It carries a measurement.
    pub value: bool,
    pub min: Option<f64>,
    pub max: Option<f64>,
    pub unit: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct EntitySpec {
    #[serde(rename = "type")]
    pub kind: String,
    pub what: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Limits {
    pub points: usize,
    pub entities: usize,
    pub constraints: usize,
    pub extent: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Spec {
    /// "flat" (seen from above), "side" (seen from the front) or "across" (a sweep's profile, seen along its path).
    pub drawn_on: String,
    /// What the step needs drawn (the hub's `draws`): "outlines" (any number; one inside another is a hole), "outline"
    /// (exactly one closed outline) or "path" (one open line). A hub from before `draws` means "outlines".
    pub draws: String,
    /// The hub's sentence for that: its `holes`, `one` or `path` text.
    pub shape_note: Option<String>,
    pub axes: String,
    pub entities: Vec<EntitySpec>,
    pub rules: Vec<RuleSpec>,
    pub operand_kinds: BTreeMap<String, String>,
    pub limits: Limits,
}

impl Spec {
    /// The vocabulary field's `sketch` object. None when it is not one this app can build an editor from.
    pub fn parse(v: &Value) -> Option<Spec> {
        let rules: Vec<RuleSpec> = v
            .get("constraints")?
            .as_array()?
            .iter()
            .filter_map(|r| {
                let kind = r.get("type")?.as_str()?.to_string();
                let takes = r
                    .get("takes")
                    .and_then(Value::as_array)
                    .map(|a| {
                        a.iter()
                            .filter_map(|f| f.as_object().map(|o| o.iter().filter_map(|(k, v)| v.as_str().map(|s| (k.clone(), s.to_string()))).collect::<Vec<_>>()))
                            .filter(|f: &Vec<(String, String)>| !f.is_empty())
                            .collect()
                    })
                    .unwrap_or_default();
                Some(RuleSpec {
                    what: r.get("what").and_then(Value::as_str).unwrap_or(&kind).to_string(),
                    value: r.get("value").and_then(Value::as_bool).unwrap_or(false),
                    min: r.get("min").and_then(Value::as_f64),
                    max: r.get("max").and_then(Value::as_f64),
                    unit: r.get("unit").and_then(Value::as_str).unwrap_or("").to_string(),
                    takes,
                    kind,
                })
            })
            .collect();
        if rules.is_empty() {
            return None;
        }
        let limits = v.get("limits");
        let lim = |k: &str, d: usize| limits.and_then(|l| l.get(k)).and_then(Value::as_u64).map(|n| n as usize).unwrap_or(d);
        Some(Spec {
            drawn_on: v.get("drawn_on").and_then(Value::as_str).unwrap_or("flat").to_string(),
            axes: v.get("axes").and_then(Value::as_str).unwrap_or("").to_string(),
            entities: v
                .get("entities")
                .and_then(Value::as_array)
                .map(|a| a.iter().filter_map(|e| Some(EntitySpec { kind: e.get("type")?.as_str()?.to_string(), what: e.get("what").and_then(Value::as_str).unwrap_or("").to_string() })).collect())
                .unwrap_or_default(),
            rules,
            operand_kinds: v.get("operand_kinds").and_then(Value::as_object).map(|o| o.iter().filter_map(|(k, v)| v.as_str().map(|s| (k.clone(), s.to_string()))).collect()).unwrap_or_default(),
            limits: Limits {
                points: lim("points", 64),
                entities: lim("entities", 64),
                constraints: lim("constraints", 200),
                extent: limits.and_then(|l| l.get("extent")).and_then(Value::as_f64).unwrap_or(600.0),
            },
            shape_note: ["path", "one", "holes"].iter().find_map(|k| v.get(*k).and_then(Value::as_str)).map(str::to_string),
            draws: v.get("draws").and_then(Value::as_str).unwrap_or("outlines").to_string(),
        })
    }

    /// A half cross-section that is SPUN round its middle line (a revolve): never left of that line. A sweep's path is also
    /// drawn from the side but is not spun, so it may go left (the hub checks the same pair: `side` and `outlines`).
    pub fn is_side(&self) -> bool {
        self.drawn_on == "side" && self.draws == "outlines"
    }

    /// The step wants one open line (a sweep's path), not closed outlines.
    pub fn is_path(&self) -> bool {
        self.draws == "path"
    }

    pub fn rule(&self, kind: &str) -> Option<&RuleSpec> {
        self.rules.iter().find(|r| r.kind == kind)
    }

    pub fn offers(&self, entity: &str) -> bool {
        self.entities.is_empty() || self.entities.iter().any(|e| e.kind == entity)
    }
}

// ------------------------------------------------------------------------------------------------- the sketch itself

#[derive(Debug, Clone, PartialEq)]
pub struct Entity {
    pub id: String,
    /// "line", "arc" or "circle".
    pub kind: String,
    /// The points it names: a, b for a line; centre, a, b for an arc; centre for a circle.
    pub refs: BTreeMap<String, String>,
    pub r: Option<f64>,
    pub extra: Map<String, Value>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Rule {
    pub id: String,
    pub kind: String,
    pub a: Option<String>,
    pub b: Option<String>,
    pub on: Option<String>,
    pub value: Option<f64>,
    pub extra: Map<String, Value>,
}

impl Rule {
    pub fn names(&self) -> impl Iterator<Item = &String> {
        self.a.iter().chain(self.b.iter()).chain(self.on.iter())
    }
}

#[derive(Debug, Clone, PartialEq, Default)]
pub struct Sketch {
    pub points: Vec<(String, Pt)>,
    pub entities: Vec<Entity>,
    pub rules: Vec<Rule>,
    /// `plane` and anything else a newer hub writes, kept verbatim.
    pub extra: Map<String, Value>,
}

fn pt_of(v: &Value) -> Option<Pt> {
    Some([v.get(0)?.as_f64()?, v.get(1)?.as_f64()?])
}

impl Sketch {
    pub fn read(v: &Value) -> Sketch {
        let mut extra = v.as_object().cloned().unwrap_or_default();
        for k in ["points", "entities", "constraints"] {
            extra.remove(k);
        }
        let points = v.get("points").and_then(Value::as_object).map(|o| o.iter().filter_map(|(k, p)| Some((k.clone(), pt_of(p)?))).collect()).unwrap_or_default();
        let entities = v
            .get("entities")
            .and_then(Value::as_array)
            .map(|a| {
                a.iter()
                    .filter_map(|e| {
                        let o = e.as_object()?;
                        let id = o.get("id")?.as_str()?.to_string();
                        let kind = o.get("type")?.as_str()?.to_string();
                        let mut refs = BTreeMap::new();
                        let mut extra = Map::new();
                        let mut r = None;
                        for (k, v) in o {
                            match k.as_str() {
                                "id" | "type" => {}
                                "a" | "b" | "centre" => {
                                    if let Some(s) = v.as_str() {
                                        refs.insert(k.clone(), s.to_string());
                                    }
                                }
                                "r" => r = v.as_f64(),
                                _ => {
                                    extra.insert(k.clone(), v.clone());
                                }
                            }
                        }
                        Some(Entity { id, kind, refs, r, extra })
                    })
                    .collect()
            })
            .unwrap_or_default();
        let rules = v
            .get("constraints")
            .and_then(Value::as_array)
            .map(|a| {
                a.iter()
                    .filter_map(|c| {
                        let o = c.as_object()?;
                        let s = |k: &str| o.get(k).and_then(Value::as_str).map(str::to_string);
                        let mut extra = o.clone();
                        for k in ["id", "type", "a", "b", "on", "value"] {
                            extra.remove(k);
                        }
                        Some(Rule { id: s("id")?, kind: s("type")?, a: s("a"), b: s("b"), on: s("on"), value: o.get("value").and_then(Value::as_f64), extra })
                    })
                    .collect()
            })
            .unwrap_or_default();
        Sketch { points, entities, rules, extra }
    }

    /// The hub's shape: `{plane?, points: {id: [x, y]}, entities, constraints}`.
    pub fn wire(&self) -> Value {
        let mut o = self.extra.clone();
        let mut pts = Map::new();
        for (id, p) in &self.points {
            pts.insert(id.clone(), json!([num_json(round6(p[0])), num_json(round6(p[1]))]));
        }
        o.insert("points".into(), Value::Object(pts));
        o.insert(
            "entities".into(),
            Value::Array(
                self.entities
                    .iter()
                    .map(|e| {
                        let mut m = e.extra.clone();
                        m.insert("id".into(), json!(e.id));
                        m.insert("type".into(), json!(e.kind));
                        for (k, v) in &e.refs {
                            m.insert(k.clone(), json!(v));
                        }
                        if let Some(r) = e.r {
                            m.insert("r".into(), num_json(round6(r)));
                        }
                        Value::Object(m)
                    })
                    .collect(),
            ),
        );
        o.insert(
            "constraints".into(),
            Value::Array(
                self.rules
                    .iter()
                    .map(|r| {
                        let mut m = r.extra.clone();
                        m.insert("id".into(), json!(r.id));
                        m.insert("type".into(), json!(r.kind));
                        for (k, v) in [("a", &r.a), ("b", &r.b), ("on", &r.on)] {
                            if let Some(v) = v {
                                m.insert(k.into(), json!(v));
                            }
                        }
                        if let Some(v) = r.value {
                            m.insert("value".into(), num_json(round6(v)));
                        }
                        Value::Object(m)
                    })
                    .collect(),
            ),
        );
        Value::Object(o)
    }

    pub fn pt(&self, id: &str) -> Option<Pt> {
        self.points.iter().find(|(k, _)| k == id).map(|(_, p)| *p)
    }

    fn set_pt(&mut self, id: &str, p: Pt) {
        if let Some(e) = self.points.iter_mut().find(|(k, _)| k == id) {
            e.1 = p;
        }
    }

    pub fn entity(&self, id: &str) -> Option<&Entity> {
        self.entities.iter().find(|e| e.id == id)
    }

    pub fn rule(&self, id: &str) -> Option<&Rule> {
        self.rules.iter().find(|r| r.id == id)
    }

    /// "point", "line" or "curve" (an arc or a circle): the operand kinds the hub's rule table speaks of.
    pub fn kind_of(&self, id: &str) -> Option<&'static str> {
        if self.pt(id).is_some() {
            return Some("point");
        }
        self.entity(id).map(|e| if e.kind == "line" { "line" } else { "curve" })
    }

    fn used(&self) -> BTreeSet<String> {
        let mut s: BTreeSet<String> = self.points.iter().map(|p| p.0.clone()).collect();
        s.extend(self.entities.iter().map(|e| e.id.clone()));
        s.extend(self.rules.iter().map(|r| r.id.clone()));
        s
    }

    /// The smallest `<prefix><n>` that names nothing in the sketch (points, lines and rules share one set of names).
    pub fn fresh(&self, prefix: &str) -> String {
        let used = self.used();
        (1..).map(|n| format!("{prefix}{n}")).find(|c| !used.contains(c)).expect("an unused name")
    }

    pub fn ref_pt(&self, e: &Entity, k: &str) -> Option<Pt> {
        self.pt(e.refs.get(k)?)
    }

    /// The radius of an arc (from its start) or a circle.
    pub fn radius(&self, e: &Entity) -> Option<f64> {
        match e.kind.as_str() {
            "circle" => e.r,
            "arc" => Some(dist(self.ref_pt(e, "centre")?, self.ref_pt(e, "a")?)),
            _ => None,
        }
    }

    /// The entity as a run of straight pieces in millimetres, for drawing.
    pub fn path(&self, e: &Entity) -> Vec<Pt> {
        match e.kind.as_str() {
            "line" => [self.ref_pt(e, "a"), self.ref_pt(e, "b")].into_iter().flatten().collect(),
            "circle" => match (self.ref_pt(e, "centre"), e.r) {
                (Some(c), Some(r)) => (0..=64).map(|k| polar(c, r, std::f64::consts::TAU * k as f64 / 64.0)).collect(),
                _ => vec![],
            },
            "arc" => match (self.ref_pt(e, "centre"), self.ref_pt(e, "a"), self.ref_pt(e, "b")) {
                (Some(c), Some(a), Some(b)) => {
                    let r = dist(c, a);
                    let (start, sweep) = arc_span(c, a, b);
                    let n = ((sweep / std::f64::consts::TAU * 64.0).ceil() as usize).max(2);
                    (0..=n).map(|k| polar(c, r, start + sweep * k as f64 / n as f64)).collect()
                }
                _ => vec![],
            },
            _ => vec![],
        }
    }

    /// Where a rule or a label about an entity sits: a line's middle, an arc's middle, a circle's top.
    pub fn anchor_of(&self, id: &str) -> Option<Pt> {
        if let Some(p) = self.pt(id) {
            return Some(p);
        }
        let e = self.entity(id)?;
        match e.kind.as_str() {
            "line" => Some(mid(self.ref_pt(e, "a")?, self.ref_pt(e, "b")?)),
            "circle" => Some(polar(self.ref_pt(e, "centre")?, e.r?, std::f64::consts::FRAC_PI_2)),
            "arc" => {
                let (c, a, b) = (self.ref_pt(e, "centre")?, self.ref_pt(e, "a")?, self.ref_pt(e, "b")?);
                let (start, sweep) = arc_span(c, a, b);
                Some(polar(c, dist(c, a), start + sweep / 2.0))
            }
            _ => None,
        }
    }

    /// A line's two ends, from a line id, or from two point ids.
    fn ends(&self, a: Option<&String>, b: Option<&String>, on: Option<&String>) -> Option<(Pt, Pt)> {
        if let Some(on) = on {
            let e = self.entity(on)?;
            if e.kind == "line" {
                return Some((self.ref_pt(e, "a")?, self.ref_pt(e, "b")?));
            }
            return None;
        }
        Some((self.pt(a?)?, self.pt(b?)?))
    }

    /// What a measurement reads on the drawing as it is now: where a new measurement starts, so adding it moves nothing.
    pub fn measure(&self, kind: &str, a: Option<&String>, b: Option<&String>, on: Option<&String>) -> Option<f64> {
        match kind {
            "distance" => self.ends(a, b, on).map(|(p, q)| dist(p, q)),
            "distance_x" => self.ends(a, b, on).map(|(p, q)| q[0] - p[0]),
            "distance_y" => self.ends(a, b, on).map(|(p, q)| q[1] - p[1]),
            "radius" => self.radius(self.entity(on?)?),
            "diameter" => self.radius(self.entity(on?)?).map(|r| 2.0 * r),
            "angle" => {
                let (la, lb) = (self.entity(a?)?, self.entity(b?)?);
                let (p1, p2) = (self.ref_pt(la, "a")?, self.ref_pt(la, "b")?);
                let (q1, q2) = (self.ref_pt(lb, "a")?, self.ref_pt(lb, "b")?);
                let (u, v) = (sub(p2, p1), sub(q2, q1));
                let d = (u[0] * v[0] + u[1] * v[1]) / (norm(u) * norm(v)).max(1e-12);
                Some(d.clamp(-1.0, 1.0).acos().to_degrees())
            }
            _ => None,
        }
    }
}

fn round6(x: f64) -> f64 {
    (x * 1e6).round() / 1e6
}
fn dist(a: Pt, b: Pt) -> f64 {
    (a[0] - b[0]).hypot(a[1] - b[1])
}
fn mid(a: Pt, b: Pt) -> Pt {
    [(a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0]
}
fn sub(a: Pt, b: Pt) -> Pt {
    [a[0] - b[0], a[1] - b[1]]
}
fn norm(a: Pt) -> f64 {
    a[0].hypot(a[1])
}
fn polar(c: Pt, r: f64, t: f64) -> Pt {
    [c[0] + r * t.cos(), c[1] + r * t.sin()]
}
/// An arc runs ANTICLOCKWISE from a to b: its start angle and how far round it goes (0 < sweep <= a full turn).
fn arc_span(c: Pt, a: Pt, b: Pt) -> (f64, f64) {
    let start = (a[1] - c[1]).atan2(a[0] - c[0]);
    let end = (b[1] - c[1]).atan2(b[0] - c[0]);
    let mut sweep = (end - start).rem_euclid(std::f64::consts::TAU);
    if sweep <= 1e-9 {
        sweep = std::f64::consts::TAU;
    }
    (start, sweep)
}
fn seg_distance(p: Pt, a: Pt, b: Pt) -> f64 {
    crate::shapes::sketch::distance_to_segment(p, a, b)
}

// ------------------------------------------------------------------------------------------------- words the app keeps

/// A short name for the palette button. A rule the hub adds that is not here is named from its own type.
pub fn rule_title(kind: &str) -> String {
    match kind {
        "coincident" => "Same point",
        "fixed" => "Pin",
        "horizontal" => "Level",
        "vertical" => "Upright",
        "parallel" => "Parallel",
        "perpendicular" => "Square",
        "equal" => "Equal",
        "tangent" => "Tangent",
        "point_on" => "On",
        "symmetric" => "Mirror",
        "midpoint" => "Middle",
        "distance" => "Distance",
        "distance_x" => "Across",
        "distance_y" => "Back",
        "radius" => "Radius",
        "diameter" => "Diameter",
        "angle" => "Angle",
        other => return crate::shapes::capitalised(&other.replace('_', " ")),
    }
    .to_string()
}

pub fn rule_symbol(kind: &str) -> &'static str {
    match kind {
        "coincident" => "\u{25C9}",
        "fixed" => "\u{1F4CC}",
        "horizontal" => "H",
        "vertical" => "V",
        "parallel" => "\u{2225}",
        "perpendicular" => "\u{22A5}",
        "equal" => "=",
        "tangent" => "T",
        "point_on" => "\u{2022}",
        "symmetric" => "\u{2194}",
        "midpoint" => "M",
        "distance" | "distance_x" | "distance_y" => "\u{21A6}",
        "radius" => "R",
        "diameter" => "\u{2300}",
        "angle" => "\u{2220}",
        _ => "\u{2731}",
    }
}

fn value_text(kind: &str, unit: &str, v: f64) -> String {
    let n = number_text((v * 100.0).round() / 100.0);
    match kind {
        "radius" => format!("R {n} mm"),
        "diameter" => format!("\u{2300} {n} mm"),
        _ if unit == "degrees" || kind == "angle" => format!("{n}\u{00B0}"),
        _ => format!("{n} mm"),
    }
}

// ------------------------------------------------------------------------------------------------- the editor

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Tool {
    Select,
    Line,
    Arc,
    Circle,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, PartialOrd, Ord)]
#[serde(rename_all = "camelCase")]
pub struct Sel {
    /// "point", "line", "arc", "circle" or "rule".
    pub kind: String,
    pub id: String,
}

#[derive(Debug, Clone, PartialEq)]
enum Drag {
    Point(String),
    Radius(String),
    Line(String, Pt),
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Solved {
    /// exact, under, over, failed; or "refused" when the hub would not take the sketch at all.
    pub state: String,
    pub dof: Option<i64>,
    pub free: Vec<String>,
    pub conflicts: Vec<String>,
    pub words: String,
    pub generation: u64,
}

#[derive(Debug, Clone)]
struct Snapshot {
    sketch: Sketch,
    links: BTreeMap<String, String>,
}

#[derive(Debug, Clone)]
pub struct Editor {
    pub step: String,
    pub field: String,
    pub title: String,
    pub spec: Spec,
    pub sketch: Sketch,
    original: Sketch,
    /// Rule id -> formula: which measurements follow a variable (`<step>.<field>.<rule>` in the design's links).
    pub links: BTreeMap<String, String>,
    original_links: BTreeMap<String, String>,
    /// The design's variables that are plain numbers or already worked out, so a measurement linked to one by name can take
    /// its number at once.
    pub known: BTreeMap<String, f64>,
    pub variable_names: Vec<String>,
    undo: Vec<Snapshot>,
    redo: Vec<Snapshot>,
    pub selection: Vec<Sel>,
    pub tool: Tool,
    /// The points the current tool has placed so far: a line's run, an arc's centre and start, a circle's centre.
    chain: Vec<String>,
    /// The first point of the chain was made by this tool (and goes again if the tool is abandoned there).
    chain_made_first: bool,
    drag: Option<Drag>,
    drag_pushed: bool,
    pub snap: bool,
    pub solved: Option<Solved>,
    /// Bumps on every change to the drawing; a solve answer for an older generation is thrown away.
    pub generation: u64,
    pub note: Option<String>,
    probe: Option<Probe>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(tag = "op", rename_all = "camelCase")]
pub enum Action {
    View,
    Tool { tool: Tool },
    /// Where the pointer is with a drawing tool: what it would snap to, and the shape it would draw. Changes nothing.
    Probe { x: f64, y: f64, radius: f64 },
    /// A click with a drawing tool.
    Place { x: f64, y: f64, radius: f64 },
    /// Escape: stop the current line run (or arc, or circle) where it is.
    Finish,
    /// A click with the select tool. `add` (shift) adds to the selection, or takes away what is already in it.
    Select { x: f64, y: f64, radius: f64, add: bool },
    /// A click on a rule's mark or a measurement's label.
    SelectRule { id: String, add: bool },
    ClearSelection,
    /// The pointer went down with the select tool: start moving what is under it (a point, a line, a circle's edge).
    DragBegin { x: f64, y: f64, radius: f64 },
    DragTo { x: f64, y: f64 },
    DragEnd,
    /// A rule from the palette, applied to the selection.
    AddRule { rule: String },
    Delete,
    /// A measurement typed on its label: a number, or a formula over the design's variables.
    SetValue { rule: String, text: String },
    /// Follow a formula (a variable's name, usually), or stop following one (`None`).
    Link { rule: String, formula: Option<String> },
    Undo,
    Redo,
    StartAgain,
    Snap { on: bool },
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Probe {
    pub at: Pt,
    /// The point it snapped onto.
    pub point: Option<String>,
    /// "horizontal" or "vertical": lined up with the last point.
    pub hv: Option<&'static str>,
    /// The line, arc or circle it would draw, to show under the pointer.
    pub ghost: Vec<Pt>,
}

struct Snapped {
    at: Pt,
    point: Option<String>,
    hv: Option<&'static str>,
}

impl Editor {
    pub fn new(step: &str, field: &str, title: &str, spec: Spec, value: &Value, links: BTreeMap<String, String>, known: BTreeMap<String, f64>, variable_names: Vec<String>) -> Editor {
        let sketch = Sketch::read(value);
        Editor {
            step: step.to_string(),
            field: field.to_string(),
            title: title.to_string(),
            spec,
            original: sketch.clone(),
            sketch,
            original_links: links.clone(),
            links,
            known,
            variable_names,
            undo: vec![],
            redo: vec![],
            selection: vec![],
            tool: Tool::Select,
            chain: vec![],
            chain_made_first: false,
            drag: None,
            drag_pushed: false,
            snap: true,
            solved: None,
            generation: 0,
            note: None,
            probe: None,
        }
    }

    fn push_undo(&mut self) {
        self.undo.push(Snapshot { sketch: self.sketch.clone(), links: self.links.clone() });
        if self.undo.len() > UNDO_LIMIT {
            self.undo.remove(0);
        }
        self.redo.clear();
    }

    fn changed(&mut self) {
        self.generation += 1;
    }

    pub fn is_changed(&self) -> bool {
        self.sketch != self.original || self.links != self.original_links
    }

    // ------------------------------------------------------------------------------------- finding things under the pointer

    pub fn hit(&self, x: f64, y: f64, radius: f64) -> Option<Sel> {
        let p = [x, y];
        let near_pt = self.sketch.points.iter().map(|(id, q)| (id, dist(*q, p))).filter(|(_, d)| *d <= radius).min_by(|a, b| a.1.total_cmp(&b.1));
        if let Some((id, _)) = near_pt {
            return Some(Sel { kind: "point".into(), id: id.clone() });
        }
        let mut best: Option<(&Entity, f64)> = None;
        for e in &self.sketch.entities {
            let d = match e.kind.as_str() {
                "line" => match (self.sketch.ref_pt(e, "a"), self.sketch.ref_pt(e, "b")) {
                    (Some(a), Some(b)) => seg_distance(p, a, b),
                    _ => continue,
                },
                "circle" => match (self.sketch.ref_pt(e, "centre"), e.r) {
                    (Some(c), Some(r)) => (dist(c, p) - r).abs(),
                    _ => continue,
                },
                "arc" => {
                    let path = self.sketch.path(e);
                    path.windows(2).map(|w| seg_distance(p, w[0], w[1])).fold(f64::INFINITY, f64::min)
                }
                _ => continue,
            };
            if d <= radius && best.map(|b| d < b.1).unwrap_or(true) {
                best = Some((e, d));
            }
        }
        best.map(|(e, _)| Sel { kind: e.kind.clone(), id: e.id.clone() })
    }

    /// Where a click with a drawing tool lands: onto a point already there, else lined up level or upright with the last point
    /// of a line run, else on the grid. Never left of the middle line on a side sketch, never past the hub's limit.
    fn locate(&self, x: f64, y: f64, radius: f64) -> Snapped {
        let p = [x, y];
        if let Some((id, q)) = self.sketch.points.iter().filter(|(_, q)| dist(*q, p) <= radius).min_by(|a, b| dist(a.1, p).total_cmp(&dist(b.1, p))) {
            return Snapped { at: *q, point: Some(id.clone()), hv: None };
        }
        let (mut at, mut hv) = (p, None);
        if self.snap {
            at = [(at[0] / GRID_MM).round() * GRID_MM, (at[1] / GRID_MM).round() * GRID_MM];
        }
        if self.tool == Tool::Line {
            if let Some(last) = self.chain.last().and_then(|id| self.sketch.pt(id)) {
                if (at[1] - last[1]).abs() <= radius && (at[0] - last[0]).abs() > radius {
                    at[1] = last[1];
                    hv = Some("horizontal");
                } else if (at[0] - last[0]).abs() <= radius && (at[1] - last[1]).abs() > radius {
                    at[0] = last[0];
                    hv = Some("vertical");
                }
            }
        }
        Snapped { at: self.tidy(at), point: None, hv }
    }

    fn tidy(&self, p: Pt) -> Pt {
        let e = self.spec.limits.extent;
        let mut x = p[0].clamp(-e, e);
        if self.spec.is_side() {
            x = x.max(0.0);
        }
        [round6(x), round6(p[1].clamp(-e, e))]
    }

    fn new_point(&mut self, at: Pt) -> Result<String, String> {
        if self.sketch.points.len() >= self.spec.limits.points {
            return Err(format!("A sketch can have at most {} points.", self.spec.limits.points));
        }
        let id = self.sketch.fresh("p");
        self.sketch.points.push((id.clone(), at));
        Ok(id)
    }

    fn new_entity(&mut self, kind: &str, refs: &[(&str, &str)], r: Option<f64>) -> Result<String, String> {
        if self.sketch.entities.len() >= self.spec.limits.entities {
            return Err(format!("A sketch can have at most {} lines, arcs and circles.", self.spec.limits.entities));
        }
        let prefix = match kind {
            "line" => "l",
            "arc" => "a",
            _ => "c",
        };
        let id = self.sketch.fresh(prefix);
        self.sketch.entities.push(Entity { id: id.clone(), kind: kind.into(), refs: refs.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect(), r, extra: Map::new() });
        Ok(id)
    }

    fn new_rule(&mut self, kind: &str, a: Option<String>, b: Option<String>, on: Option<String>, value: Option<f64>) -> Result<String, String> {
        if self.sketch.rules.len() >= self.spec.limits.constraints {
            return Err(format!("A sketch can have at most {} rules and measurements.", self.spec.limits.constraints));
        }
        let id = self.sketch.fresh(if value.is_some() { "d" } else { "k" });
        self.sketch.rules.push(Rule { id: id.clone(), kind: kind.into(), a, b, on, value, extra: Map::new() });
        Ok(id)
    }

    fn point_at(&mut self, s: &Snapped) -> Result<(String, bool), String> {
        match &s.point {
            Some(id) => Ok((id.clone(), false)),
            None => Ok((self.new_point(s.at)?, true)),
        }
    }

    /// What the tool would draw if clicked here, for the ghost under the pointer.
    fn ghost(&self, s: &Snapped) -> Vec<Pt> {
        let pts: Vec<Pt> = self.chain.iter().filter_map(|id| self.sketch.pt(id)).collect();
        match (self.tool, pts.as_slice()) {
            (Tool::Line, [.., last]) => vec![*last, s.at],
            (Tool::Circle, [c]) => (0..=64).map(|k| polar(*c, dist(*c, s.at), std::f64::consts::TAU * k as f64 / 64.0)).collect(),
            (Tool::Arc, [c]) => vec![*c, s.at],
            (Tool::Arc, [c, a]) => {
                let r = dist(*c, *a);
                let b = polar(*c, r, (s.at[1] - c[1]).atan2(s.at[0] - c[0]));
                let (start, sweep) = arc_span(*c, *a, b);
                (0..=48).map(|k| polar(*c, r, start + sweep * k as f64 / 48.0)).collect()
            }
            _ => vec![],
        }
    }

    /// Drop a lone point a drawing tool made and then abandoned.
    fn abandon_chain(&mut self) {
        if self.chain.len() == 1 && self.chain_made_first {
            let id = self.chain[0].clone();
            let used = self.sketch.entities.iter().any(|e| e.refs.values().any(|v| *v == id)) || self.sketch.rules.iter().any(|r| r.names().any(|n| *n == id));
            if !used {
                self.sketch.points.retain(|(k, _)| *k != id);
            }
        }
        if self.tool == Tool::Arc && self.chain.len() == 2 {
            // an arc's centre and start, never finished
            for id in self.chain.clone() {
                let used = self.sketch.entities.iter().any(|e| e.refs.values().any(|v| *v == id));
                if !used {
                    self.sketch.points.retain(|(k, _)| *k != id);
                }
            }
        }
        self.chain.clear();
        self.chain_made_first = false;
    }

    fn place(&mut self, x: f64, y: f64, radius: f64) -> Result<(), String> {
        let s = self.locate(x, y, radius);
        match self.tool {
            Tool::Select => Ok(()),
            Tool::Line => {
                if self.chain.is_empty() {
                    self.push_undo();
                    let (id, made) = self.point_at(&s)?;
                    self.chain = vec![id];
                    self.chain_made_first = made;
                    self.changed();
                    return Ok(());
                }
                let last = self.chain.last().cloned().expect("a run has a last point");
                if s.point.as_deref() == Some(last.as_str()) {
                    return Ok(());
                }
                self.push_undo();
                let (id, _) = self.point_at(&s)?;
                let line = self.new_entity("line", &[("a", &last), ("b", &id)], None)?;
                let auto = match s.hv {
                    Some(hv) => Some(hv),
                    None => {
                        let (a, b) = (self.sketch.pt(&last).unwrap_or_default(), self.sketch.pt(&id).unwrap_or_default());
                        let ang = (b[1] - a[1]).atan2(b[0] - a[0]).to_degrees().rem_euclid(180.0);
                        if ang.min(180.0 - ang) <= LEVEL_WITHIN_DEG {
                            Some("horizontal")
                        } else if (ang - 90.0).abs() <= LEVEL_WITHIN_DEG {
                            Some("vertical")
                        } else {
                            None
                        }
                    }
                };
                if let Some(kind) = auto.filter(|k| self.spec.rule(k).is_some()) {
                    self.new_rule(kind, None, None, Some(line), None)?;
                }
                if id == self.chain[0] {
                    self.chain.clear();
                    self.chain_made_first = false;
                } else {
                    self.chain.push(id);
                }
                self.changed();
                Ok(())
            }
            Tool::Circle => {
                if self.chain.is_empty() {
                    self.push_undo();
                    let (id, made) = self.point_at(&s)?;
                    self.chain = vec![id];
                    self.chain_made_first = made;
                    self.changed();
                    return Ok(());
                }
                let c = self.chain[0].clone();
                let r = dist(self.sketch.pt(&c).unwrap_or_default(), s.at);
                if r < 0.05 {
                    return Ok(());
                }
                self.push_undo();
                self.new_entity("circle", &[("centre", &c)], Some(round6(r)))?;
                self.chain.clear();
                self.chain_made_first = false;
                self.changed();
                Ok(())
            }
            Tool::Arc => match self.chain.len() {
                0 => {
                    self.push_undo();
                    let (id, made) = self.point_at(&s)?;
                    self.chain = vec![id];
                    self.chain_made_first = made;
                    self.changed();
                    Ok(())
                }
                1 => {
                    let c = self.sketch.pt(&self.chain[0]).unwrap_or_default();
                    if dist(c, s.at) < 0.05 {
                        return Ok(());
                    }
                    let (id, _) = self.point_at(&s)?;
                    self.chain.push(id);
                    self.changed();
                    Ok(())
                }
                _ => {
                    let (cid, aid) = (self.chain[0].clone(), self.chain[1].clone());
                    let (c, a) = (self.sketch.pt(&cid).unwrap_or_default(), self.sketch.pt(&aid).unwrap_or_default());
                    let r = dist(c, a);
                    let at = if s.point.is_some() { s.at } else { self.tidy(polar(c, r, (s.at[1] - c[1]).atan2(s.at[0] - c[0]))) };
                    if dist(at, a) < 0.05 {
                        return Ok(());
                    }
                    let (bid, _) = self.point_at(&Snapped { at, point: s.point.clone(), hv: None })?;
                    self.new_entity("arc", &[("centre", &cid), ("a", &aid), ("b", &bid)], None)?;
                    self.chain.clear();
                    self.chain_made_first = false;
                    self.changed();
                    Ok(())
                }
            },
        }
    }

    fn select(&mut self, hit: Option<Sel>, add: bool) {
        match (hit, add) {
            (None, false) => self.selection.clear(),
            (None, true) => {}
            (Some(h), false) => self.selection = vec![h],
            (Some(h), true) => {
                if let Some(i) = self.selection.iter().position(|s| *s == h) {
                    self.selection.remove(i);
                } else {
                    self.selection.push(h);
                }
            }
        }
    }

    fn is_pinned(&self, id: &str) -> bool {
        self.sketch.rules.iter().any(|r| r.kind == FIXED_TYPE && r.a.as_deref() == Some(id))
    }

    // ------------------------------------------------------------------------------------- the palette

    /// The operands of `form` filled from the selection, matching each one's kind; None when the selection does not fit.
    fn assign(&self, form: &[(String, String)], picked: &[&Sel]) -> Option<BTreeMap<String, String>> {
        if form.len() != picked.len() {
            return None;
        }
        let kinds: Vec<&str> = picked.iter().map(|s| self.sketch.kind_of(&s.id).unwrap_or("")).collect();
        let fits = |want: &str, got: &str| want.split('|').any(|w| w == got);
        // try each order of the selection; the order it was picked in first, so "a" is the first thing clicked
        let n = picked.len();
        let orders: Vec<Vec<usize>> = match n {
            1 => vec![vec![0]],
            2 => vec![vec![0, 1], vec![1, 0]],
            3 => vec![vec![0, 1, 2], vec![0, 2, 1], vec![1, 0, 2], vec![1, 2, 0], vec![2, 0, 1], vec![2, 1, 0]],
            _ => vec![],
        };
        for order in orders {
            if form.iter().zip(&order).all(|((_, want), i)| fits(want, kinds[*i])) {
                return Some(form.iter().zip(&order).map(|((k, _), i)| (k.clone(), picked[*i].id.clone())).collect());
            }
        }
        None
    }

    /// Every rule the hub publishes that fits what is selected now, with the operands it would take.
    pub fn fitting(&self) -> Vec<(&RuleSpec, BTreeMap<String, String>)> {
        let picked: Vec<&Sel> = self.selection.iter().filter(|s| s.kind != "rule").collect();
        if picked.is_empty() {
            return vec![];
        }
        let mut out = vec![];
        for r in &self.spec.rules {
            if let Some(ops) = r.takes.iter().find_map(|f| self.assign(f, &picked)) {
                out.push((r, ops));
            }
        }
        out
    }

    fn add_rule(&mut self, kind: &str) -> Result<(), String> {
        let (spec, ops) = self.fitting().into_iter().find(|(r, _)| r.kind == kind).map(|(r, o)| (r.clone(), o)).ok_or_else(|| NOTHING_FITS.to_string())?;
        let (a, b, on) = (ops.get("a").cloned(), ops.get("b").cloned(), ops.get("on").cloned());
        let value = if spec.value {
            let v = self.sketch.measure(kind, a.as_ref(), b.as_ref(), on.as_ref()).unwrap_or(10.0);
            let mut v = round6((v * 100.0).round() / 100.0);
            if let Some(lo) = spec.min {
                v = v.max(lo);
            }
            if let Some(hi) = spec.max {
                v = v.min(hi);
            }
            Some(v)
        } else {
            None
        };
        self.push_undo();
        self.new_rule(kind, a, b, on, value)?;
        self.selection.clear();
        self.changed();
        Ok(())
    }

    // ------------------------------------------------------------------------------------- deleting

    /// Delete the selection. A point takes the lines through it with it; a line takes the points only it used; and every rule
    /// that names something deleted goes too, so nothing is left pointing at a name that is gone.
    fn delete(&mut self) {
        if self.selection.is_empty() {
            return;
        }
        self.push_undo();
        let mut gone: BTreeSet<String> = BTreeSet::new();
        let mut gone_rules: BTreeSet<String> = BTreeSet::new();
        for s in &self.selection {
            if s.kind == "rule" {
                gone_rules.insert(s.id.clone());
            } else {
                gone.insert(s.id.clone());
            }
        }
        // points take their entities
        let gone_points: BTreeSet<String> = gone.iter().filter(|id| self.sketch.pt(id).is_some()).cloned().collect();
        for e in &self.sketch.entities {
            if e.refs.values().any(|v| gone_points.contains(v)) {
                gone.insert(e.id.clone());
            }
        }
        let dead_entities: Vec<Entity> = self.sketch.entities.iter().filter(|e| gone.contains(&e.id)).cloned().collect();
        self.sketch.entities.retain(|e| !gone.contains(&e.id));
        // points only the deleted entities used
        for e in &dead_entities {
            for p in e.refs.values() {
                if !self.sketch.entities.iter().any(|o| o.refs.values().any(|v| v == p)) {
                    gone.insert(p.clone());
                }
            }
        }
        self.sketch.points.retain(|(id, _)| !gone.contains(id));
        for r in &self.sketch.rules {
            if r.names().any(|n| gone.contains(n)) {
                gone_rules.insert(r.id.clone());
            }
        }
        self.sketch.rules.retain(|r| !gone_rules.contains(&r.id));
        self.links.retain(|k, _| !gone_rules.contains(k));
        self.selection.clear();
        self.abandon_chain();
        self.changed();
    }

    // ------------------------------------------------------------------------------------- measurements typed

    fn set_value(&mut self, id: &str, text: &str) -> Result<(), String> {
        let rule = self.sketch.rule(id).cloned().ok_or_else(|| "That rule is not in the sketch any more.".to_string())?;
        if rule.value.is_none() {
            return Err(NOT_A_MEASUREMENT.to_string());
        }
        let spec = self.spec.rule(&rule.kind).cloned();
        let t = text.trim();
        if t.is_empty() {
            return Err("Type a number, or a variable's name.".to_string());
        }
        if let Ok(n) = t.replace(',', ".").parse::<f64>() {
            if !n.is_finite() {
                return Err("That is not a number.".to_string());
            }
            let lo = spec.as_ref().and_then(|s| s.min);
            let hi = spec.as_ref().and_then(|s| s.max);
            let mut v = n;
            if let Some(lo) = lo {
                v = v.max(lo);
            }
            if let Some(hi) = hi {
                v = v.min(hi);
            }
            if rule.kind == "radius" || rule.kind == "diameter" {
                v = v.max(0.01);
            }
            self.push_undo();
            if let Some(r) = self.sketch.rules.iter_mut().find(|r| r.id == id) {
                r.value = Some(round6(v));
            }
            self.note = None;
            if v != n {
                self.note = Some(format!("Limited to {}: the range is {} to {}.", number_text(v), number_text(lo.unwrap_or(v)), number_text(hi.unwrap_or(v))));
            }
            if let Some(f) = self.links.remove(id) {
                self.note = Some(format!("{id} no longer follows \u{2018}{f}\u{2019}."));
            }
            self.changed();
            return Ok(());
        }
        self.link(id, Some(t.to_string()))
    }

    fn link(&mut self, id: &str, formula: Option<String>) -> Result<(), String> {
        let rule = self.sketch.rule(id).cloned().ok_or_else(|| "That rule is not in the sketch any more.".to_string())?;
        if rule.value.is_none() {
            return Err(NOT_A_MEASUREMENT.to_string());
        }
        self.push_undo();
        match formula.map(|f| f.trim().to_string()).filter(|f| !f.is_empty()) {
            None => {
                self.links.remove(id);
            }
            Some(f) => {
                if let Some(v) = self.known.get(&f) {
                    if let Some(r) = self.sketch.rules.iter_mut().find(|r| r.id == id) {
                        r.value = Some(*v);
                    }
                    self.note = None;
                } else {
                    self.note = Some(WORKED_OUT_LATER.to_string());
                }
                self.links.insert(id.to_string(), f);
            }
        }
        self.changed();
        Ok(())
    }

    // ------------------------------------------------------------------------------------- one action

    pub fn act(&mut self, a: &Action) -> Result<(), String> {
        // A refused drag keeps its sentence while the pointer is still down.
        let idle_drag = matches!(a, Action::DragTo { .. } | Action::DragEnd) && self.drag.is_none();
        if !matches!(a, Action::Probe { .. } | Action::View) && !idle_drag {
            self.note = None;
            self.probe = None;
        }
        match a {
            Action::View => {}
            Action::Tool { tool } => {
                self.abandon_chain();
                self.tool = *tool;
                if *tool != Tool::Select {
                    self.selection.clear();
                }
            }
            Action::Probe { x, y, radius } => {
                let s = self.locate(*x, *y, *radius);
                self.probe = Some(Probe { ghost: self.ghost(&s), at: s.at, point: s.point, hv: s.hv });
            }
            Action::Place { x, y, radius } => self.place(*x, *y, *radius)?,
            Action::Finish => {
                if self.chain.is_empty() {
                    self.selection.clear();
                } else {
                    self.abandon_chain();
                    self.changed();
                }
            }
            Action::Select { x, y, radius, add } => {
                let h = self.hit(*x, *y, *radius);
                self.select(h, *add);
            }
            Action::SelectRule { id, add } => {
                if self.sketch.rule(id).is_some() {
                    self.select(Some(Sel { kind: "rule".into(), id: id.clone() }), *add);
                }
            }
            Action::ClearSelection => self.selection.clear(),
            Action::DragBegin { x, y, radius } => {
                self.drag = None;
                self.drag_pushed = false;
                match self.hit(*x, *y, *radius) {
                    Some(h) if h.kind == "point" => {
                        if self.is_pinned(&h.id) {
                            self.note = Some(PINNED.to_string());
                        } else {
                            self.drag = Some(Drag::Point(h.id));
                        }
                    }
                    Some(h) if h.kind == "circle" => self.drag = Some(Drag::Radius(h.id)),
                    Some(h) if h.kind == "line" => {
                        let e = self.sketch.entity(&h.id).cloned();
                        let pinned = e.map(|e| e.refs.values().any(|p| self.is_pinned(p))).unwrap_or(true);
                        if pinned {
                            self.note = Some(PINNED.to_string());
                        } else {
                            self.drag = Some(Drag::Line(h.id, [*x, *y]));
                        }
                    }
                    _ => {}
                }
            }
            Action::DragTo { x, y } => {
                let Some(d) = self.drag.clone() else { return Ok(()) };
                if !self.drag_pushed {
                    self.push_undo();
                    self.drag_pushed = true;
                }
                let mut at = [*x, *y];
                if self.snap {
                    at = [(at[0] / GRID_MM).round() * GRID_MM, (at[1] / GRID_MM).round() * GRID_MM];
                }
                match d {
                    Drag::Point(id) => {
                        let p = self.tidy(at);
                        self.sketch.set_pt(&id, p);
                    }
                    Drag::Radius(id) => {
                        let c = self.sketch.entity(&id).and_then(|e| self.sketch.ref_pt(e, "centre"));
                        if let (Some(c), Some(e)) = (c, self.sketch.entities.iter_mut().find(|e| e.id == id)) {
                            e.r = Some(round6(dist(c, at).max(0.05)));
                        }
                    }
                    Drag::Line(id, from) => {
                        let delta = sub([*x, *y], from);
                        let ends: Vec<String> = self.sketch.entity(&id).map(|e| e.refs.values().cloned().collect()).unwrap_or_default();
                        for p in ends {
                            if let Some(q) = self.sketch.pt(&p) {
                                let moved = self.tidy([q[0] + delta[0], q[1] + delta[1]]);
                                self.sketch.set_pt(&p, moved);
                            }
                        }
                        self.drag = Some(Drag::Line(id, [*x, *y]));
                    }
                }
                self.changed();
            }
            Action::DragEnd => {
                self.drag = None;
                self.drag_pushed = false;
            }
            Action::AddRule { rule } => self.add_rule(rule)?,
            Action::Delete => self.delete(),
            Action::SetValue { rule, text } => self.set_value(rule, text)?,
            Action::Link { rule, formula } => self.link(rule, formula.clone())?,
            Action::Undo => {
                if let Some(s) = self.undo.pop() {
                    self.redo.push(Snapshot { sketch: self.sketch.clone(), links: self.links.clone() });
                    self.sketch = s.sketch;
                    self.links = s.links;
                    self.chain.clear();
                    self.selection.clear();
                    self.changed();
                }
            }
            Action::Redo => {
                if let Some(s) = self.redo.pop() {
                    self.undo.push(Snapshot { sketch: self.sketch.clone(), links: self.links.clone() });
                    self.sketch = s.sketch;
                    self.links = s.links;
                    self.chain.clear();
                    self.selection.clear();
                    self.changed();
                }
            }
            Action::StartAgain => {
                if self.is_changed() {
                    self.push_undo();
                    self.sketch = self.original.clone();
                    self.links = self.original_links.clone();
                    self.chain.clear();
                    self.selection.clear();
                    self.changed();
                }
            }
            Action::Snap { on } => self.snap = *on,
        }
        Ok(())
    }

    // ------------------------------------------------------------------------------------- solving

    /// The body of `POST /v1/cad/sketch/solve`, and the generation it was asked for.
    pub fn solve_body(&self) -> (Value, u64) {
        (json!({ "sketch": self.sketch.wire() }), self.generation)
    }

    /// The hub's answer. Points and radii are written back only when it solved (exact or under) and the drawing has not changed
    /// since it was asked; an answer for an older drawing is dropped (returns false) so the window asks again.
    pub fn apply_solve(&mut self, generation: u64, v: &Value) -> bool {
        if generation != self.generation {
            return false;
        }
        let list = |k: &str| v.get(k).and_then(Value::as_array).map(|a| a.iter().filter_map(|s| s.as_str().map(str::to_string)).collect()).unwrap_or_default();
        let state = v.get("state").and_then(Value::as_str).unwrap_or("failed").to_string();
        if state == "exact" || state == "under" {
            if let Some(o) = v.get("points").and_then(Value::as_object) {
                for (id, p) in o {
                    if let Some(p) = pt_of(p) {
                        self.sketch.set_pt(id, p);
                    }
                }
            }
            if let Some(o) = v.get("radii").and_then(Value::as_object) {
                for (id, r) in o {
                    if let (Some(e), Some(r)) = (self.sketch.entities.iter_mut().find(|e| e.id == *id), r.as_f64()) {
                        e.r = Some(r);
                    }
                }
            }
        }
        self.solved = Some(Solved {
            dof: v.get("dof").and_then(Value::as_i64),
            free: list("free"),
            conflicts: list("conflicts"),
            words: v.get("words").and_then(Value::as_str).unwrap_or("").to_string(),
            state,
            generation,
        });
        true
    }

    /// The hub would not take the sketch at all (a 422 in its own words).
    pub fn solve_refused(&mut self, generation: u64, reason: &str) {
        if generation == self.generation {
            self.solved = Some(Solved { state: "refused".into(), dof: None, free: vec![], conflicts: vec![], words: reason.to_string(), generation });
        }
    }

    /// The links this sketch's measurements follow, as the design's link keys.
    pub fn link_keys(&self) -> BTreeMap<String, String> {
        self.links.iter().map(|(rule, f)| (format!("{}.{}.{}", self.step, self.field, rule), f.clone())).collect()
    }

    // ------------------------------------------------------------------------------------- the view

    pub fn view(&self) -> EditorView {
        let solved = self.solved.as_ref();
        let fresh = solved.filter(|s| s.generation == self.generation);
        let free: BTreeSet<&String> = solved.map(|s| s.free.iter().collect()).unwrap_or_default();
        let conflicts: BTreeSet<&String> = solved.map(|s| s.conflicts.iter().collect()).unwrap_or_default();
        let selected = |kind: &str, id: &str| self.selection.iter().any(|s| s.id == id && (s.kind == kind || (kind == "entity" && s.kind != "rule" && s.kind != "point")));
        // how many line/arc ends meet at each point, for an open or branching outline
        let mut degree: BTreeMap<&String, usize> = BTreeMap::new();
        for e in &self.sketch.entities {
            if e.kind == "line" || e.kind == "arc" {
                for k in ["a", "b"] {
                    if let Some(p) = e.refs.get(k) {
                        *degree.entry(p).or_default() += 1;
                    }
                }
            }
        }
        let ends: Vec<String> = degree.iter().filter(|(_, n)| **n == 1).map(|(p, _)| (*p).clone()).collect();
        let branch: Vec<String> = degree.iter().filter(|(_, n)| **n > 2).map(|(p, _)| (*p).clone()).collect();
        let (open_note, open) = self.shape_problem(&ends, &branch);
        let fixed: BTreeSet<&String> = self.sketch.rules.iter().filter(|r| r.kind == FIXED_TYPE).filter_map(|r| r.a.as_ref()).collect();
        let points = self
            .sketch
            .points
            .iter()
            .map(|(id, p)| PointView {
                id: id.clone(),
                at: *p,
                selected: selected("point", id),
                free: free.contains(id),
                fixed: fixed.contains(id),
                open_end: open.contains(id) || branch.contains(id),
                in_chain: self.chain.contains(id),
            })
            .collect();
        let entities = self
            .sketch
            .entities
            .iter()
            .map(|e| EntityView {
                id: e.id.clone(),
                kind: e.kind.clone(),
                path: self.sketch.path(e),
                selected: selected("entity", &e.id),
                free: free.contains(&e.id) || (e.kind != "circle" && e.refs.values().any(|p| free.contains(p))),
            })
            .collect();
        let (centre, span) = {
            let ps: Vec<Pt> = self.sketch.points.iter().map(|p| p.1).collect();
            if ps.is_empty() {
                ([0.0, 0.0], 20.0)
            } else {
                let f = |i: usize, lo: bool| ps.iter().map(|p| p[i]).fold(if lo { f64::INFINITY } else { f64::NEG_INFINITY }, |a, b| if lo { a.min(b) } else { a.max(b) });
                ([(f(0, true) + f(0, false)) / 2.0, (f(1, true) + f(1, false)) / 2.0], (f(0, false) - f(0, true)).max(f(1, false) - f(1, true)).max(20.0))
            }
        };
        let mut dimensions: Vec<DimView> = vec![];
        let mut glyphs: Vec<GlyphView> = vec![];
        let mut stacks: BTreeMap<String, usize> = BTreeMap::new();
        for r in &self.sketch.rules {
            let conflict = conflicts.contains(&r.id);
            let sel = selected("rule", &r.id);
            let unit = self.spec.rule(&r.kind).map(|s| s.unit.clone()).unwrap_or_else(|| "mm".into());
            if let Some(v) = r.value {
                if let Some((from, to)) = self.dimension_span(r) {
                    let d = sub(to, from);
                    let n = norm(d);
                    let mut normal = if n > 1e-9 { [-d[1] / n, d[0] / n] } else { [0.0, 1.0] };
                    // Labels go OUTSIDE the drawing, as on a technical drawing: away from the middle of what is drawn.
                    let m = mid(from, to);
                    if (m[0] - centre[0]) * normal[0] + (m[1] - centre[1]) * normal[1] < 0.0 {
                        normal = [-normal[0], -normal[1]];
                    }
                    // A label that would sit on another one along the same side moves one row further out.
                    let level = dimensions
                        .iter()
                        .filter(|o: &&DimView| {
                            let same_side = (o.normal[0] * normal[0] + o.normal[1] * normal[1]) > 0.95;
                            let along = [normal[1], -normal[0]];
                            let gap = ((o.at[0] - m[0]) * along[0] + (o.at[1] - m[1]) * along[1]).abs();
                            let across = ((o.at[0] - m[0]) * normal[0] + (o.at[1] - m[1]) * normal[1]).abs();
                            same_side && gap < 0.15 * span && across < 0.08 * span
                        })
                        .count();
                    dimensions.push(DimView {
                        level,
                        rule: r.id.clone(),
                        kind: r.kind.clone(),
                        from,
                        to,
                        at: mid(from, to),
                        normal,
                        text: value_text(&r.kind, &unit, v),
                        edit_text: number_text(round6(v)),
                        linked: self.links.get(&r.id).cloned(),
                        selected: sel,
                        conflict,
                        title: self.describe(r),
                    });
                    continue;
                }
            }
            let anchor = match (&r.on, &r.a, &r.b) {
                (Some(on), Some(a), _) => self.sketch.anchor_of(a).or(self.sketch.anchor_of(on)),
                (Some(on), None, _) => self.sketch.anchor_of(on),
                (None, Some(a), Some(b)) => match (self.sketch.anchor_of(a), self.sketch.anchor_of(b)) {
                    (Some(p), Some(q)) if self.sketch.kind_of(a) == Some("point") && self.sketch.kind_of(b) == Some("point") && r.kind != "coincident" => Some(mid(p, q)),
                    (Some(p), _) => Some(p),
                    _ => None,
                },
                (None, Some(a), None) => self.sketch.anchor_of(a),
                _ => None,
            };
            let Some(at) = anchor else { continue };
            let key = format!("{:.2},{:.2}", at[0], at[1]);
            let stack = *stacks.get(&key).unwrap_or(&0);
            stacks.insert(key, stack + 1);
            glyphs.push(GlyphView { rule: r.id.clone(), kind: r.kind.clone(), symbol: rule_symbol(&r.kind), title: self.describe(r), at, stack, selected: sel, conflict });
            // a rule between two lines or curves is marked on both
            if let (Some(b), true) = (&r.b, r.on.is_none()) {
                if self.sketch.kind_of(b) != Some("point") {
                    if let Some(at2) = self.sketch.anchor_of(b) {
                        let key = format!("{:.2},{:.2}", at2[0], at2[1]);
                        let stack = *stacks.get(&key).unwrap_or(&0);
                        stacks.insert(key, stack + 1);
                        glyphs.push(GlyphView { rule: r.id.clone(), kind: r.kind.clone(), symbol: rule_symbol(&r.kind), title: self.describe(r), at: at2, stack, selected: sel, conflict });
                    }
                }
            }
        }
        let fitting = self.fitting();
        let any_picked = self.selection.iter().any(|s| s.kind != "rule");
        let palette: Vec<PaletteItem> = fitting
            .iter()
            .map(|(r, ops)| PaletteItem {
                rule: r.kind.clone(),
                title: rule_title(&r.kind),
                symbol: rule_symbol(&r.kind),
                what: crate::shapes::capitalised(&r.what),
                measures: r.value,
                reading: if r.value { self.sketch.measure(&r.kind, ops.get("a"), ops.get("b"), ops.get("on")).map(|v| value_text(&r.kind, &r.unit, v)) } else { None },
            })
            .collect();
        let palette_hint = if !any_picked { Some(PALETTE_HINT) } else if palette.is_empty() { Some(NOTHING_FITS) } else { None };
        let badge = match fresh.or(solved) {
            _ if self.sketch.entities.is_empty() => Badge { state: "empty", label: "Nothing drawn yet".into(), words: "Choose Line, Arc or Circle and click on the grid.".into() },
            None => Badge { state: "unknown", label: NOT_YET.into(), words: String::new() },
            Some(s) if s.generation != self.generation => Badge { state: "checking", label: STALE.into(), words: s.words.clone() },
            Some(s) => Badge {
                state: match s.state.as_str() {
                    "exact" => "exact",
                    "under" => "under",
                    "over" => "over",
                    "refused" => "refused",
                    _ => "failed",
                },
                label: match s.state.as_str() {
                    "exact" => "Fully defined".to_string(),
                    "under" => match s.dof {
                        Some(1) => "1 more to fix it".to_string(),
                        Some(n) => format!("{n} more to fix it"),
                        None => "Not fully defined".to_string(),
                    },
                    "over" => "Rules disagree".to_string(),
                    "refused" => "Can't be solved".to_string(),
                    _ => "Could not solve".to_string(),
                },
                words: s.words.clone(),
            },
        };
        let selection_text = (!self.selection.is_empty()).then(|| {
            let names: Vec<String> = self.selection.iter().map(|s| s.id.clone()).collect();
            format!("Selected: {}", names.join(", "))
        });
        let all: Vec<Pt> = self.sketch.points.iter().map(|p| p.1).chain(self.sketch.entities.iter().flat_map(|e| self.sketch.path(e))).collect();
        let bounds = if all.is_empty() {
            [-20.0, -20.0, 20.0, 20.0]
        } else {
            let f = |i: usize, lo: bool| all.iter().map(|p| p[i]).fold(if lo { f64::INFINITY } else { f64::NEG_INFINITY }, |a, b| if lo { a.min(b) } else { a.max(b) });
            [f(0, true), f(1, true), f(0, false), f(1, false)]
        };
        let l = &self.spec.limits;
        let lines = self.sketch.entities.len();
        EditorView {
            title: self.title.clone(),
            side: self.spec.is_side(),
            axes: self.spec.axes.clone(),
            tool: self.tool,
            tools: [(Tool::Select, "Select", "V"), (Tool::Line, "Line", "L"), (Tool::Arc, "Arc", "A"), (Tool::Circle, "Circle", "C")]
                .into_iter()
                .filter(|(t, _, _)| match t {
                    Tool::Select => true,
                    Tool::Line => self.spec.offers("line"),
                    Tool::Arc => self.spec.offers("arc"),
                    // a path is lines and arcs only
                    Tool::Circle => self.spec.offers("circle") && !self.spec.is_path(),
                })
                .map(|(t, label, key)| ToolView { tool: t, label, key })
                .collect(),
            tool_hint: match (self.tool, self.chain.len()) {
                (Tool::Select, _) => "Click to select, shift-click to add. Drag a point, a line or a circle's edge to move it.",
                (Tool::Line, 0) => "Click where the line starts.",
                (Tool::Line, _) if self.spec.is_path() => "Click the next point of the path. Press Escape where the path ends.",
                (Tool::Line, _) => "Click the next corner. Click the first point to close the outline, or press Escape to stop.",
                (Tool::Arc, 0) => "Click the arc's centre.",
                (Tool::Arc, 1) => "Click where the arc starts. It runs anticlockwise from there.",
                (Tool::Arc, _) => "Click where the arc ends.",
                (Tool::Circle, 0) => "Click the circle's centre.",
                (Tool::Circle, _) => "Click to set its size.",
            },
            points,
            entities,
            dimensions,
            glyphs,
            palette,
            palette_hint,
            selection_text,
            badge,
            note: self.note.clone(),
            open_note,
            draws: self.spec.draws.clone(),
            shape_note: self.spec.shape_note.clone(),
            can_undo: !self.undo.is_empty(),
            can_redo: !self.redo.is_empty(),
            can_delete: !self.selection.is_empty(),
            can_start_again: self.is_changed(),
            snap: self.snap,
            probe: self.probe.clone(),
            chain: self.chain.iter().filter_map(|id| self.sketch.pt(id)).collect(),
            dragging: self.drag.is_some(),
            generation: self.generation,
            bounds,
            counts_text: format!("{} of {} points \u{00B7} {} of {} lines, arcs and circles \u{00B7} {} of {} rules", self.sketch.points.len(), l.points, lines, l.entities, self.sketch.rules.len(), l.constraints),
            variables: self.variable_names.clone(),
        }
    }

    /// Whether what is drawn is what the step needs (the hub's `draws`), in the hub's own words where it has them, and the
    /// points to mark: an open end of an outline, or a branch. A path's two free ends are its start and finish, not a problem.
    fn shape_problem(&self, ends: &[String], branch: &[String]) -> (Option<String>, Vec<String>) {
        let mut marked: Vec<String> = branch.to_vec();
        let lines: Vec<&Entity> = self.sketch.entities.iter().filter(|e| e.kind == "line" || e.kind == "arc").collect();
        let circles: Vec<&Entity> = self.sketch.entities.iter().filter(|e| e.kind == "circle").collect();
        if !self.chain.is_empty() || self.sketch.entities.is_empty() {
            return (None, marked);
        }
        if self.spec.is_path() {
            let why = if let Some(c) = circles.first() {
                Some(format!("A path cannot have a whole circle in it ({}): it is lines and arcs joined end to end, with two free ends.", c.id))
            } else if let Some(p) = branch.first() {
                Some(format!("Point {p} joins more than two lines and arcs; a path is one line with no branches."))
            } else if ends.is_empty() {
                Some("The path is closed: it goes all the way round, so it has no start and no end.".to_string())
            } else if self.pieces(&lines) > 1 {
                Some("The path is in more than one piece. Join its lines and arcs end to end.".to_string())
            } else {
                None
            };
            return (why, marked);
        }
        marked.extend(ends.iter().cloned());
        if !ends.is_empty() {
            return (Some(format!("The outline is open at {}. Join the ends so it can be made into a solid.", ends.join(", "))), marked);
        }
        if !branch.is_empty() {
            return (Some(format!("More than two lines meet at {}. An outline can pass through a point only once.", branch.join(", "))), marked);
        }
        let outlines = self.pieces(&lines) + circles.len();
        if self.spec.draws == "outline" && outlines != 1 {
            return (
                Some(format!("This sketch has {outlines} outlines, and it must be exactly one closed outline: no holes and no separate pieces.")),
                marked,
            );
        }
        (None, marked)
    }

    /// How many separate pieces the lines and arcs make (joined where they share an end point).
    fn pieces(&self, lines: &[&Entity]) -> usize {
        let mut parent: BTreeMap<String, String> = BTreeMap::new();
        fn find(parent: &mut BTreeMap<String, String>, x: &str) -> String {
            let p = parent.entry(x.to_string()).or_insert_with(|| x.to_string()).clone();
            if p == x {
                return p;
            }
            let r = find(parent, &p);
            parent.insert(x.to_string(), r.clone());
            r
        }
        for e in lines {
            if let (Some(a), Some(b)) = (e.refs.get("a"), e.refs.get("b")) {
                let (ra, rb) = (find(&mut parent, a), find(&mut parent, b));
                if ra != rb {
                    parent.insert(ra, rb);
                }
            }
        }
        let keys: Vec<String> = parent.keys().cloned().collect();
        keys.iter().map(|k| find(&mut parent, k)).collect::<BTreeSet<_>>().len()
    }

    /// The two places a measurement's dimension line runs between.
    fn dimension_span(&self, r: &Rule) -> Option<(Pt, Pt)> {
        let s = &self.sketch;
        match r.kind.as_str() {
            "distance" => s.ends(r.a.as_ref(), r.b.as_ref(), r.on.as_ref()),
            "distance_x" => s.ends(r.a.as_ref(), r.b.as_ref(), r.on.as_ref()).map(|(p, q)| (p, [q[0], p[1]])),
            "distance_y" => s.ends(r.a.as_ref(), r.b.as_ref(), r.on.as_ref()).map(|(p, q)| (p, [p[0], q[1]])),
            "radius" => {
                let e = s.entity(r.on.as_ref()?)?;
                let c = s.ref_pt(e, "centre")?;
                Some((c, s.anchor_of(&e.id).filter(|_| e.kind == "arc").unwrap_or_else(|| polar(c, s.radius(e).unwrap_or(0.0), std::f64::consts::FRAC_PI_4))))
            }
            "diameter" => {
                let e = s.entity(r.on.as_ref()?)?;
                let c = s.ref_pt(e, "centre")?;
                let rad = s.radius(e)?;
                let t = std::f64::consts::FRAC_PI_4;
                Some((polar(c, rad, t + std::f64::consts::PI), polar(c, rad, t)))
            }
            "angle" => {
                let (p, q) = (s.anchor_of(r.a.as_ref()?)?, s.anchor_of(r.b.as_ref()?)?);
                let m = mid(p, q);
                Some((m, m))
            }
            _ => None,
        }
    }

    /// One rule, as a person would say it (the hub's `describe`): "d3, which makes l1 40 mm long".
    pub fn describe(&self, r: &Rule) -> String {
        let pair = match (&r.a, &r.b, &r.on) {
            (Some(a), Some(b), _) => format!("{a} and {b}"),
            (_, _, Some(on)) => on.clone(),
            (Some(a), None, None) => a.clone(),
            _ => String::new(),
        };
        let v = r.value.map(|v| number_text((v * 100.0).round() / 100.0)).unwrap_or_default();
        let on = r.on.clone().unwrap_or_default();
        let (a, b) = (r.a.clone().unwrap_or_default(), r.b.clone().unwrap_or_default());
        let words = match r.kind.as_str() {
            "coincident" => format!("puts {pair} in the same place"),
            "fixed" => format!("pins {a} where it is"),
            "horizontal" => format!("keeps {pair} level"),
            "vertical" => format!("keeps {pair} upright"),
            "parallel" => format!("keeps {pair} parallel"),
            "perpendicular" => format!("keeps {pair} at right angles"),
            "equal" => format!("makes {pair} the same size"),
            "tangent" => format!("makes {pair} meet smoothly"),
            "point_on" => format!("keeps {a} on {on}"),
            "symmetric" => format!("mirrors {a} and {b} across {on}"),
            "midpoint" => format!("keeps {a} in the middle of {on}"),
            "distance" if r.on.is_some() => format!("makes {on} {v} mm long"),            "distance" => format!("holds {pair} {v} mm apart"),
            "distance_x" => format!("holds {pair} {v} mm apart left to right"),
            "distance_y" => format!("holds {pair} {v} mm apart front to back"),
            "radius" => format!("makes the radius of {on} {v} mm"),
            "diameter" => format!("makes {on} {v} mm across"),
            "angle" => format!("holds {pair} at {v} degrees"),
            other => self.spec.rule(other).map(|s| s.what.clone()).unwrap_or_else(|| other.replace('_', " ")),
        };
        let follows = self.links.get(&r.id).map(|f| format!(" (follows \u{2018}{f}\u{2019})")).unwrap_or_default();
        format!("{}, which {words}{follows}", r.id)
    }
}

// ------------------------------------------------------------------------------------------------- what the window draws

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PointView {
    pub id: String,
    pub at: Pt,
    pub selected: bool,
    /// The hub says it can still move.
    pub free: bool,
    pub fixed: bool,
    /// An outline stops (or branches) here.
    pub open_end: bool,
    pub in_chain: bool,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct EntityView {
    pub id: String,
    pub kind: String,
    pub path: Vec<Pt>,
    pub selected: bool,
    pub free: bool,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct DimView {
    pub rule: String,
    /// How many rows out from the drawing the label sits, so labels along one side do not cover each other.
    pub level: usize,
    pub kind: String,
    pub from: Pt,
    pub to: Pt,
    pub at: Pt,
    /// Which way to push the label off the drawing (a unit vector in millimetres).
    pub normal: Pt,
    /// "40 mm", "R 6 mm", "30°".
    pub text: String,
    /// What goes in the box when it is opened to type.
    pub edit_text: String,
    /// The formula it follows, shown as a chip.
    pub linked: Option<String>,
    pub selected: bool,
    pub conflict: bool,
    pub title: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct GlyphView {
    pub rule: String,
    pub kind: String,
    pub symbol: &'static str,
    pub title: String,
    pub at: Pt,
    /// Several rules at one place are stacked: this is its place in the stack.
    pub stack: usize,
    pub selected: bool,
    pub conflict: bool,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PaletteItem {
    pub rule: String,
    pub title: String,
    pub symbol: &'static str,
    /// The hub's own words for it.
    pub what: String,
    pub measures: bool,
    /// What it would measure now, for a measurement.
    pub reading: Option<String>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Badge {
    /// empty, unknown, checking, exact, under, over, failed, refused.
    pub state: &'static str,
    pub label: String,
    /// The hub's own sentence.
    pub words: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ToolView {
    pub tool: Tool,
    pub label: &'static str,
    pub key: &'static str,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct EditorView {
    pub title: String,
    pub side: bool,
    pub axes: String,
    pub tool: Tool,
    pub tools: Vec<ToolView>,
    pub tool_hint: &'static str,
    pub points: Vec<PointView>,
    pub entities: Vec<EntityView>,
    pub dimensions: Vec<DimView>,
    pub glyphs: Vec<GlyphView>,
    pub palette: Vec<PaletteItem>,
    pub palette_hint: Option<&'static str>,
    pub selection_text: Option<String>,
    pub badge: Badge,
    pub note: Option<String>,
    pub open_note: Option<String>,
    /// "outlines", "outline" or "path": what the step needs drawn.
    pub draws: String,
    /// The hub's sentence for what the step needs ("exactly one closed outline: no holes and no separate pieces").
    pub shape_note: Option<String>,
    pub can_undo: bool,
    pub can_redo: bool,
    pub can_delete: bool,
    pub can_start_again: bool,
    pub snap: bool,
    pub probe: Option<Probe>,
    /// The points the drawing tool has placed so far, in order.
    pub chain: Vec<Pt>,
    pub dragging: bool,
    pub generation: u64,
    /// [left, front, right, back] of everything drawn, in millimetres, for "fit".
    pub bounds: [f64; 4],
    pub counts_text: String,
    /// The design's variables, for the link picker on a measurement.
    pub variables: Vec<String>,
}

// ------------------------------------------------------------------------------------------------- a sketch in the step list

/// "4 lines, 1 circle · 7 rules": a sketch as a list row says it.
pub fn summary(v: &Value) -> String {
    let s = Sketch::read(v);
    let count = |k: &str| s.entities.iter().filter(|e| e.kind == k).count();
    let mut parts = vec![];
    for (k, one, many) in [("line", "line", "lines"), ("arc", "arc", "arcs"), ("circle", "circle", "circles")] {
        let n = count(k);
        if n > 0 {
            parts.push(format!("{n} {}", if n == 1 { one } else { many }));
        }
    }
    let shapes = if parts.is_empty() { "Nothing drawn".to_string() } else { parts.join(", ") };
    let r = s.rules.len();
    format!("{shapes} \u{00B7} {r} rule{}", if r == 1 { "" } else { "s" })
}

/// Every entity of a sketch as a run of straight pieces, for the miniature in the step's form.
pub fn drawing(v: &Value) -> Vec<Vec<Pt>> {
    let s = Sketch::read(v);
    s.entities.iter().map(|e| s.path(e)).filter(|p| p.len() >= 2).collect()
}
