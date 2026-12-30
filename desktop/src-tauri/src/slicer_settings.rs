//! ALL SETTINGS and SAVED PRESETS for the slice screen, in words: every Orca setting the hub knows, where Orca's own
//! dialog puts it, what it is now, what the customer changed, and the bodies that slice or save those changes.
//!
//! A port of what the phone does (`SlicerSettingsView`, `SettingsSummary`, `SlicerSettings.swift`'s `SettingText`,
//! `SettingValidator`, `SettingsCatalog`, `SlicerOverrides`) for the part the Mac has. Pages, groups, names, units, the
//! words for a choice, which values are changed and every request body are decided HERE; `SlicerSettings.tsx` draws.
//!
//! THE APP CARRIES NO LIST OF SETTINGS. Every rule below reads a definition the hub took from Orca
//! (`GET /v1/slicer/schema`): the type picks the control, `min`/`max` bound it, `unit` is the unit, `enum_values` and
//! `enum_labels` are the choices and their names, `page`/`group`/`ui_order` are where Orca's dialog puts it. If a rule
//! here ever names a particular setting, that is the bug. (The one list in this file is `HIGHLIGHT_FIELDS`, the six
//! settings the phone's summary shows; a key the hub does not define is left out, never shown with a made-up value.)
//!
//! WHAT THIS FILE SENDS, and when:
//!
//! * Opening and browsing "All settings": three READS (`/v1/slicer/schema`, `/v1/slicer/presets`, `/v1/slicer/preset`),
//!   kept in memory. Searching, filtering and editing send NOTHING: the edits live in the webview and are checked here.
//! * A slice with changes: `POST /v1/slicer/slice` with the same body the plain slice sends plus `overrides`. Called
//!   from the Slice button's click and nowhere else.
//! * Saving: `POST /v1/slicer/my-presets` (or `PUT` to update the one just chosen). The hub's own list of presets
//!   changes; no slice starts and no printer is touched. Called from the Save button's click and nowhere else.
//!
//! Prepare never slices unasked and no brim is ever added here: a setting is only ever sent because the customer
//! changed it, and `brim_type` is just another setting to him.
//!
//! THREAT MODEL: ACCIDENTS (a slice that starts without a click, a change that silently did not apply, a stale screen
//! sending a setting the presets no longer hold, a typo in a number). Not a hub that lies, and not someone who wants
//! to defeat the checks: the hub validates every key and value again and its refusal is quoted.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::sync::Arc;

use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};

use crate::hub::{self, HubError};
use crate::{slicing, with_hub, AppState};

// ------------------------------------------------------------------------------------- the wire
// What `GET /v1/slicer/schema`, `GET /v1/slicer/preset` and `GET /v1/slicer/my-presets` send. Only the keys read here are
// declared; `wire_contract.rs` fails when the hub sends a populated key that is neither read nor listed there with a reason.

#[derive(Debug, Default, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
pub(crate) struct WireSchema {
    #[serde(default)]
    orca_tag: String,
    #[serde(default)]
    keys: BTreeMap<String, WireDef>,
}

#[derive(Debug, Default, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
pub(crate) struct WireDef {
    #[serde(default, rename = "type")]
    type_: String,
    #[serde(default)]
    label: Option<String>,
    #[serde(default)]
    category: Option<String>,
    #[serde(default)]
    level: Option<String>,
    #[serde(default)]
    min: Option<f64>,
    #[serde(default)]
    max: Option<f64>,
    #[serde(default)]
    max_literal: Option<f64>,
    #[serde(default)]
    enum_values: Vec<String>,
    #[serde(default)]
    enum_labels: Vec<String>,
    #[serde(default)]
    sidetext: Option<String>,
    #[serde(default)]
    unit: Option<String>,
    #[serde(default)]
    page: Option<String>,
    #[serde(default)]
    group: Option<String>,
    #[serde(default)]
    ui_order: Option<i64>,
    #[serde(default)]
    group_title: Option<String>,
    #[serde(default)]
    readonly: bool,
    #[serde(default)]
    multiline: bool,
    #[serde(default)]
    nullable: bool,
    #[serde(default)]
    scope: Option<String>,
    /// An older hub sends no `settable`, and for it every setting stays settable.
    #[serde(default = "yes")]
    settable: bool,
    #[serde(default)]
    unsettable_class: Option<String>,
    #[serde(default)]
    reasons: Vec<String>,
}

fn yes() -> bool {
    true
}

#[derive(Debug, Default, Deserialize)]
#[cfg_attr(test, derive(Serialize))]
pub(crate) struct WirePreset {
    #[serde(default)]
    values: BTreeMap<String, Value>,
    #[serde(default)]
    source: BTreeMap<String, String>,
    /// Absent from a hub that predates it, and from an answer where Orca could not be asked (`defaults_error`).
    #[serde(default)]
    defaults: Option<BTreeMap<String, Value>>,
    #[serde(default)]
    defaults_error: Option<String>,
    #[serde(default)]
    unrecognised: Vec<String>,
}

// ------------------------------------------------------------------------------------- values

/// A setting's value the way Orca stores it: one string, or a list of strings for a setting with one value per extruder.
/// Orca's files carry every number as a string ("0.2", "15%"), so nothing here is numeric until a rule needs it to be.
#[derive(Debug, Clone, PartialEq)]
pub struct Val {
    pub items: Vec<String>,
    pub list: bool,
}

fn scalar(v: &Value) -> Option<String> {
    match v {
        Value::String(s) => Some(s.clone()),
        Value::Bool(b) => Some(if *b { "1" } else { "0" }.to_string()),
        Value::Number(n) => Some(n.to_string()),
        _ => None,
    }
}

impl Val {
    pub(crate) fn from_json(v: &Value) -> Option<Val> {
        if let Some(s) = scalar(v) {
            return Some(Val { items: vec![s], list: false });
        }
        let a = v.as_array()?;
        let parts: Vec<String> = a.iter().filter_map(scalar).collect();
        if parts.len() == a.len() {
            return Some(Val { items: parts, list: true });
        }
        // Nested lists (a few point-group settings): keep the text rather than dropping the setting.
        Some(Val { items: vec![v.to_string()], list: false })
    }

    /// What goes on the wire: a string, or a list of strings.
    fn wire(&self) -> Value {
        if self.list {
            json!(self.items)
        } else {
            json!(self.items.first().cloned().unwrap_or_default())
        }
    }
}

fn same_element(a: &str, b: &str) -> bool {
    fn num(s: &str) -> Option<f64> {
        let t = s.trim();
        t.strip_suffix('%').unwrap_or(t).trim().parse::<f64>().ok()
    }
    match (num(a), num(b)) {
        (Some(x), Some(y)) => x == y,
        _ => a == b,
    }
}

/// "0.2" equals "0.20"; "15%" equals "15". Anything else compares as text. The rule the hub's runner uses to decide
/// whether an override took effect, so "changed" here and "applied" there cannot disagree.
fn same(a: &[String], b: &[String]) -> bool {
    a.len() == b.len() && a.iter().zip(b).all(|(x, y)| same_element(x, y))
}

// ------------------------------------------------------------------------------------- definitions

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
enum Level {
    Simple,
    Advanced,
    Expert,
    Develop,
    Unspecified,
}

impl Level {
    fn of(s: Option<&str>) -> Level {
        match s.map(str::to_lowercase).as_deref() {
            Some("simple") => Level::Simple,
            Some("advanced") => Level::Advanced,
            Some("expert") => Level::Expert,
            Some("develop") => Level::Develop,
            _ => Level::Unspecified,
        }
    }
    fn word(self) -> Option<&'static str> {
        match self {
            Level::Simple => Some("Simple"),
            Level::Advanced => Some("Advanced"),
            Level::Expert => Some("Expert"),
            _ => None,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Kind {
    Bool,
    Choice,
    Int,
    Float,
    Percent,
    FloatOrPercent,
    Text,
    Point,
}

#[derive(Debug, Clone)]
struct Def {
    key: String,
    type_: String,
    kind: Kind,
    title: String,
    category: Option<String>,
    level: Level,
    min: Option<f64>,
    max: Option<f64>,
    max_literal: Option<f64>,
    /// (value Orca reads, name we show)
    choices: Vec<(String, String)>,
    units: Option<String>,
    page: Option<String>,
    group: Option<String>,
    group_title: Option<String>,
    order: i64,
    editable: bool,
    multiline: bool,
    nullable: bool,
    scope: Option<String>,
    settable: bool,
    unsettable_class: Option<String>,
    reasons: Vec<String>,
}

/// "sparse_infill_density" -> "Sparse infill density". Used only when the hub gave the setting no label.
pub(crate) fn humanise(key: &str) -> String {
    let words: Vec<&str> = key.split('_').filter(|w| !w.is_empty()).collect();
    match words.split_first() {
        None => key.to_string(),
        Some((first, rest)) => {
            let mut c = first.chars();
            let head: String = c.next().map(|f| f.to_uppercase().collect::<String>() + c.as_str()).unwrap_or_default();
            std::iter::once(head).chain(rest.iter().map(|s| s.to_string())).collect::<Vec<_>>().join(" ")
        }
    }
}

fn kind_of(type_: &str, has_choices: bool) -> Kind {
    let base = type_.strip_prefix("co").unwrap_or(type_);
    match base {
        "Bool" | "Bools" => Kind::Bool,
        "Int" | "Ints" => Kind::Int,
        "Float" | "Floats" => Kind::Float,
        "Percent" | "Percents" => Kind::Percent,
        "FloatOrPercent" | "FloatsOrPercents" => Kind::FloatOrPercent,
        "Enum" | "Enums" => {
            if has_choices {
                Kind::Choice
            } else {
                Kind::Text
            }
        }
        "Point" | "Points" | "PointsGroups" | "Point3" => Kind::Point,
        _ => Kind::Text,
    }
}

fn non_empty(s: &Option<String>) -> Option<String> {
    s.as_ref().map(|s| s.trim().to_string()).filter(|s| !s.is_empty())
}

impl Def {
    fn from_wire(key: &str, w: &WireDef) -> Def {
        let choices: Vec<(String, String)> = w
            .enum_values
            .iter()
            .enumerate()
            .map(|(i, v)| (v.clone(), w.enum_labels.get(i).filter(|l| !l.is_empty()).cloned().unwrap_or_else(|| v.clone())))
            .collect();
        Def {
            key: key.to_string(),
            type_: w.type_.clone(),
            kind: kind_of(&w.type_, !choices.is_empty()),
            title: non_empty(&w.label).unwrap_or_else(|| humanise(key)),
            category: non_empty(&w.category),
            level: Level::of(w.level.as_deref()),
            min: w.min,
            max: w.max,
            max_literal: w.max_literal,
            choices,
            units: non_empty(&w.sidetext).or_else(|| non_empty(&w.unit)),
            page: non_empty(&w.page),
            group: non_empty(&w.group),
            group_title: non_empty(&w.group_title),
            order: w.ui_order.unwrap_or(i64::MAX),
            editable: !w.readonly,
            multiline: w.multiline,
            nullable: w.nullable,
            scope: non_empty(&w.scope),
            settable: w.settable,
            unsettable_class: non_empty(&w.unsettable_class),
            reasons: w.reasons.clone(),
        }
    }

    /// A setting a preset holds but the schema does not define is still the customer's setting. It is listed, with its
    /// value and its key, and not editable: with no definition there is no type, unit or range to enforce, and
    /// "preserved verbatim but read-only" is the rule for anything only partly understood.
    fn undeclared(key: &str) -> Def {
        Def {
            key: key.to_string(),
            type_: "coString".to_string(),
            kind: Kind::Text,
            title: humanise(key),
            category: None,
            level: Level::Unspecified,
            min: None,
            max: None,
            max_literal: None,
            choices: Vec::new(),
            units: None,
            page: None,
            group: None,
            group_title: None,
            order: i64::MAX,
            editable: false,
            multiline: false,
            nullable: false,
            scope: None,
            settable: true,
            unsettable_class: None,
            reasons: vec!["Orca's definition of this setting is not in the hub's settings list".to_string()],
        }
    }

    /// One value per extruder (or a list of points).
    fn is_list(&self) -> bool {
        self.type_.ends_with('s') && self.type_ != "coPointsGroups"
    }

    fn choice_name(&self, value: &str) -> String {
        self.choices.iter().find(|(v, _)| v == value).map(|(_, n)| n.clone()).unwrap_or_else(|| value.to_string())
    }

    /// THIS SETTING'S VALUE IS NEVER PUT ON SCREEN, because it is how to reach a printer: an address, a user, a password,
    /// an API key. The rule is on the NAME and covers the whole block, as the phone's `SettingDef.hidesValue` does.
    fn hides_value(&self) -> bool {
        self.key.contains("printhost") || self.key == "print_host" || self.key == "printer_agent"
    }
}

// ------------------------------------------------------------------------------------- words

pub const WITHHELD: &str = "Not shown (it's a printer connection detail)";

fn number(d: f64) -> String {
    if d == d.round() && d.abs() < 1e15 {
        format!("{}", d as i64)
    } else {
        format!("{d}")
    }
}

fn parse_number(s: &str) -> Option<f64> {
    let t = s.trim();
    if t.is_empty() {
        return None;
    }
    t.parse::<f64>().ok().filter(|d| d.is_finite())
}

/// "mm or %" -> "mm". For a number that was typed without a percent sign.
fn literal_unit(units: &Option<String>) -> Option<String> {
    let u = units.as_ref()?;
    let first = u.split(" or ").next().map(str::trim).unwrap_or("");
    (!first.is_empty() && first != "%").then(|| first.to_string())
}

/// One element of a value, for a person: "0.2 mm", "15%", "On", "Gyroid", "Klipper".
fn display_element(def: &Def, e: &str) -> String {
    if def.hides_value() {
        return WITHHELD.to_string();
    }
    let t = e.trim();
    if def.nullable && t == "nil" {
        return "Printer's own".to_string();
    }
    match def.kind {
        Kind::Bool => if t == "1" || t.eq_ignore_ascii_case("true") { "On" } else { "Off" }.to_string(),
        Kind::Choice => def.choice_name(t),
        Kind::Percent => {
            if t.is_empty() {
                "—".to_string()
            } else if t.ends_with('%') {
                t.to_string()
            } else {
                format!("{t}%")
            }
        }
        Kind::FloatOrPercent => {
            if t.is_empty() {
                "—".to_string()
            } else if t.ends_with('%') {
                t.to_string()
            } else {
                [Some(t.to_string()), literal_unit(&def.units)].into_iter().flatten().collect::<Vec<_>>().join(" ")
            }
        }
        Kind::Int | Kind::Float => {
            if t.is_empty() {
                "—".to_string()
            } else {
                [Some(t.to_string()), def.units.clone()].into_iter().flatten().collect::<Vec<_>>().join(" ")
            }
        }
        Kind::Text | Kind::Point => {
            if t.is_empty() {
                "—".to_string()
            } else if def.kind == Kind::Point {
                match Point::parse(t) {
                    Some(p) => format!("{}, {}", p.x, p.y),
                    None => t.to_string(),
                }
            } else {
                // A start-G-code is paragraphs of text: the row shows its first line.
                t.lines().map(str::trim).find(|l| !l.is_empty()).unwrap_or(t).to_string()
            }
        }
    }
}

fn display(def: &Def, items: &[String]) -> String {
    if def.hides_value() {
        return WITHHELD.to_string();
    }
    items.iter().map(|e| display_element(def, e)).collect::<Vec<_>>().join(" · ")
}

#[derive(Debug, Clone)]
struct Point {
    x: String,
    y: String,
    sep: char,
}

impl Point {
    /// Reads "270.5x271" or "3,3". None for anything that is not two numbers, so a value we cannot understand is never
    /// silently reshaped into one we can.
    fn parse(raw: &str) -> Option<Point> {
        let t = raw.trim();
        for sep in ['x', ','] {
            if t.contains(sep) {
                let parts: Vec<&str> = t.split(sep).collect();
                if parts.len() != 2 {
                    continue;
                }
                let (a, b) = (parts[0].trim(), parts[1].trim());
                if parse_number(a).is_some() && parse_number(b).is_some() {
                    return Some(Point { x: a.to_string(), y: b.to_string(), sep });
                }
            }
        }
        None
    }
}

/// The separator a point setting writes: a `coPoint` is comma separated and a `coPoints` is x separated (measured).
fn point_separator(def: &Def, items: &[String]) -> char {
    items.iter().find_map(|e| Point::parse(e)).map(|p| p.sep).unwrap_or(if def.type_ == "coPoint" || def.type_ == "coPoint3" { ',' } else { 'x' })
}

fn range_problem(def: &Def, d: f64, unit: Option<&str>, upper: Option<f64>) -> Option<String> {
    let u = unit.map(|u| if u == "%" { "%".to_string() } else { format!(" {u}") }).unwrap_or_default();
    if let Some(lo) = def.min.filter(|lo| d < *lo) {
        return Some(format!("{} must be at least {}{u}.", def.title, number(lo)));
    }
    if let Some(hi) = upper.filter(|hi| d > *hi) {
        return Some(format!("{} can be at most {}{u}.", def.title, number(hi)));
    }
    None
}

fn point_problem(def: &Def, raw: &str) -> Option<String> {
    let t = raw.trim();
    if t.is_empty() || (def.nullable && t == "nil") {
        return None;
    }
    let Some(p) = Point::parse(t) else {
        return Some(format!("Enter a point as two numbers, like 120{}0.", point_separator(def, &[t.to_string()])));
    };
    for (axis, v) in [("X", &p.x), ("Y", &p.y)] {
        let Some(d) = parse_number(v) else { return Some(format!("{axis} must be a number.")) };
        if let Some(lo) = def.min.filter(|lo| d < *lo) {
            return Some(format!("{axis} must be at least {}.", number(lo)));
        }
        if let Some(hi) = def.max.filter(|hi| d > *hi) {
            return Some(format!("{axis} can be at most {}.", number(hi)));
        }
    }
    None
}

/// nil = acceptable. Otherwise a sentence for the person, naming the limit and its unit.
fn problem(def: &Def, raw: &str) -> Option<String> {
    let t = raw.trim();
    if def.nullable && t == "nil" {
        return None; // how Orca stores "use the printer's own"
    }
    match def.kind {
        Kind::Bool => (!["0", "1"].contains(&t)).then(|| "Choose on or off.".to_string()),
        Kind::Choice => (!def.choices.iter().any(|(v, _)| v == t)).then(|| "Choose one of the options Orca offers.".to_string()),
        Kind::Int => match parse_number(t) {
            Some(d) if d == d.round() => range_problem(def, d, def.units.as_deref(), def.max),
            _ => Some("Enter a whole number.".to_string()),
        },
        Kind::Float => match parse_number(t) {
            Some(d) => range_problem(def, d, def.units.as_deref(), def.max),
            None => Some("Enter a number.".to_string()),
        },
        Kind::Percent => {
            let n = t.strip_suffix('%').unwrap_or(t);
            match parse_number(n) {
                Some(d) => range_problem(def, d, Some("%"), def.max),
                None => Some("Enter a percentage, such as 15%.".to_string()),
            }
        }
        Kind::FloatOrPercent => {
            let msg = "Enter a number, or a percentage such as 150%.".to_string();
            if let Some(n) = t.strip_suffix('%') {
                return match parse_number(n) {
                    Some(d) => range_problem(def, d, Some("%"), def.max),
                    None => Some(msg),
                };
            }
            match parse_number(t) {
                Some(d) => range_problem(def, d, literal_unit(&def.units).as_deref(), def.max_literal.or(def.max)),
                None => Some(msg),
            }
        }
        // One group of points per extruder in a single element; kept verbatim and passed to Orca, which says so itself
        // if it refuses.
        Kind::Point if def.type_ == "coPointsGroups" => None,
        Kind::Point => point_problem(def, t),
        Kind::Text => None,
    }
}

/// "Between 0 and 100 %", "At least 0.05 mm", or None when Orca states no limit.
fn range_note(def: &Def) -> Option<String> {
    if !matches!(def.kind, Kind::Int | Kind::Float | Kind::Percent | Kind::FloatOrPercent) {
        return None;
    }
    let unit = match def.kind {
        Kind::Percent => "%".to_string(),
        Kind::FloatOrPercent => literal_unit(&def.units).unwrap_or_default(),
        _ => def.units.clone().unwrap_or_default(),
    };
    let u = if unit.is_empty() {
        String::new()
    } else if unit == "%" {
        "%".to_string()
    } else {
        format!(" {unit}")
    };
    let hi = if def.kind == Kind::FloatOrPercent { def.max_literal.or(def.max) } else { def.max };
    match (def.min, hi) {
        (Some(lo), Some(hi)) => Some(format!("Between {} and {}{u}", number(lo), number(hi))),
        (Some(lo), None) => Some(format!("At least {}{u}", number(lo))),
        (None, Some(hi)) => Some(format!("At most {}{u}", number(hi))),
        _ => None,
    }
}

/// What to store for text the person typed: trimmed, and a percent setting always carries its "%" the way Orca's own
/// files write it ("15%"). A switch is stored as Orca writes it, "1" or "0".
fn normalised(def: &Def, raw: &str) -> String {
    let t = raw.trim();
    match def.kind {
        Kind::Percent if !t.is_empty() && !t.ends_with('%') => format!("{t}%"),
        Kind::Bool if t.eq_ignore_ascii_case("true") => "1".to_string(),
        Kind::Bool if t.eq_ignore_ascii_case("false") => "0".to_string(),
        _ => t.to_string(),
    }
}

/// ONE PLAIN SENTENCE PER REASON, and never a greyed-out row with nothing said. Chosen by the `unsettable_class` the hub derived
/// from the function in OrcaSlicer's own source that declared the setting.
fn cannot_change(kind: &str) -> &'static str {
    match kind {
        "result" => "This is something OrcaSlicer works out, not something you set. It measures it while slicing and writes it into the G-code, so there is no value here to change.",
        "commandline" => "This is an instruction to OrcaSlicer rather than a print setting, the kind of thing you would type after the program's name. PrinterPilot sets these itself when it slices for you.",
        "transform" => "This moves, rotates or scales one object on the plate. You change it by moving the object itself, not from the settings list, and it is not saved with your print settings.",
        "state" => "This is OrcaSlicer's own running notes while it slices, such as which extruder it is on and where the nozzle is. It changes constantly during a print and means nothing to set in advance.",
        "placeholder" => "This is a placeholder you can use INSIDE your custom G-code, where it is replaced by the real value as the print runs. Edit your start or end G-code to use it; there is nothing to set here.",
        "resin" => "This belongs to a resin printer, which cures liquid with light. Your printer melts plastic filament, so OrcaSlicer never reads this one for it.",
        "bookkeeping" => "This is how OrcaSlicer keeps track of your presets: which one this is, what it was based on, which printers it suits. OrcaSlicer refuses to let it be changed from outside its own window, so changing it here would do nothing at all.",
        "connection" => "This is how a slicer reaches a printer over the network: its address and sign-in. PrinterPilot uses the connection you set up when you added the printer, and keeps the sign-in in your Mac's Keychain, so it is not shown here and not changed here.",
        _ => "OrcaSlicer does not treat this as a print setting, so a slice has no way to change it.",
    }
}

const NO_PRESET_HOLDS_IT: &str = "This is a real print setting, but OrcaSlicer does not keep it in any of the three files your presets are made of, and it ignores it or recalculates it when PrinterPilot tries. Changing it would look like it worked and would not, so it is shown as it is instead.";

/// What the customer can do with one setting right now, and if they cannot, why. A control that cannot work is never
/// shown as one.
#[derive(Debug, Clone, PartialEq)]
enum Avail {
    Editable,
    /// Orca marks it read-only, or this Orca does not define it at all.
    ViewOnly(Vec<String>),
    /// An old hub that cannot say what Orca uses for a setting the presets do not mention.
    NotInPreset,
    NotASliceSetting(String),
    NoPresetHoldsIt,
    /// The hub tried to ask Orca what it uses for the settings the presets are silent about and could not. Its words.
    DefaultsUnavailable(String),
    /// The hub could not say what the presets hold, so nothing is claimed.
    HubCannotSay,
}

fn avail_words(a: &Avail) -> Option<String> {
    match a {
        Avail::Editable => None,
        Avail::ViewOnly(reasons) => {
            let why = if reasons.is_empty() { String::new() } else { format!(" The hub's note: {}.", reasons.join("; ")) };
            Some(if reasons.len() == 1 && reasons[0].starts_with("This version of OrcaSlicer") {
                reasons[0].clone()
            } else {
                format!("Shown so you can see it, not editable: the hub couldn't fully read how Orca defines this setting.{why}")
            })
        }
        Avail::NotInPreset => Some("The presets you chose don't set this one, so Orca uses its own default, and this hub is too old to change a setting a preset doesn't set. Update the hub on your Mac to change it.".to_string()),
        Avail::NotASliceSetting(kind) => Some(cannot_change(kind).to_string()),
        Avail::NoPresetHoldsIt => Some(NO_PRESET_HOLDS_IT.to_string()),
        Avail::DefaultsUnavailable(why) => Some(format!("Your presets don't set this one, so Orca uses its own default, and the hub could not ask Orca what that is. {why}")),
        Avail::HubCannotSay => Some("Your hub can't say what your presets hold for this setting right now, so it can't be changed from here.".to_string()),
    }
}

// ------------------------------------------------------------------------------------- the catalog

/// Everything the editor knows, built once per (printer, machine, process, filament) and kept: the schema's definitions,
/// what the chosen presets hold, and what Orca uses for the rest.
pub struct Catalog {
    defs: Vec<Def>,
    orca_tag: String,
    values: HashMap<String, Val>,
    defaults: Option<HashMap<String, Val>>,
    defaults_error: Option<String>,
    unrecognised: HashSet<String>,
    source: HashMap<String, String>,
    /// Why the presets' values could not be read at all (the hub refused), in its words.
    values_problem: Option<String>,
    /// False when the values are unknown: nothing is editable.
    reports_values: bool,
    /// How many settings the presets hold that the hub's list has no definition for.
    undeclared: usize,
    /// Lower-cased text to search, built once: it is searched on every keystroke.
    haystack: Vec<(String, String, String)>,
}

fn val_map(m: &BTreeMap<String, Value>) -> HashMap<String, Val> {
    m.iter().filter_map(|(k, v)| Val::from_json(v).map(|v| (k.clone(), v))).collect()
}

impl Catalog {
    pub(crate) fn new(schema: &WireSchema, preset: Result<&WirePreset, String>) -> Catalog {
        let mut defs: Vec<Def> = schema.keys.iter().map(|(k, d)| Def::from_wire(k, d)).collect();
        let (values, defaults, defaults_error, unrecognised, source, values_problem, reports_values) = match preset {
            Ok(p) => (
                val_map(&p.values),
                p.defaults.as_ref().map(val_map),
                p.defaults_error.clone().filter(|s| !s.is_empty()),
                p.unrecognised.iter().cloned().collect(),
                p.source.iter().map(|(k, v)| (k.clone(), v.clone())).collect(),
                None,
                true,
            ),
            Err(why) => (HashMap::new(), None, None, HashSet::new(), HashMap::new(), Some(why), false),
        };
        let mut undeclared = 0;
        let mut extra: Vec<&String> = values.keys().filter(|k| !schema.keys.contains_key(*k)).collect();
        extra.sort();
        for k in extra {
            defs.push(Def::undeclared(k));
            undeclared += 1;
        }
        defs.sort_by(|a, b| (a.order, a.title.to_lowercase(), &a.key).cmp(&(b.order, b.title.to_lowercase(), &b.key)));
        let haystack = defs
            .iter()
            .map(|d| {
                let rest = [d.category.clone(), d.units.clone(), d.group_title.clone()]
                    .into_iter()
                    .flatten()
                    .chain(d.choices.iter().flat_map(|(v, n)| [n.clone(), v.clone()]))
                    .collect::<Vec<_>>()
                    .join(" ")
                    .to_lowercase();
                (d.title.to_lowercase(), d.key.to_lowercase().replace('_', " "), rest)
            })
            .collect();
        Catalog { defs, orca_tag: schema.orca_tag.clone(), values, defaults, defaults_error, unrecognised, source, values_problem, reports_values, undeclared, haystack }
    }

    fn def(&self, key: &str) -> Option<&Def> {
        self.defs.iter().find(|d| d.key == key)
    }

    /// What the setting is before the customer touches it: the preset's value, else what Orca itself uses.
    fn base(&self, key: &str) -> Option<&Val> {
        self.values.get(key).or_else(|| self.defaults.as_ref().and_then(|d| d.get(key)))
    }

    /// WHAT CAN BE DONE WITH ONE SETTING, and it must agree with what the hub's runner will accept: a screen that offers
    /// an edit the runner then refuses is worse than one that never offered it. The runner writes an override into the
    /// preset file that holds the setting; with none, it uses the setting's `scope`; with no scope it refuses the slice.
    fn avail(&self, def: &Def) -> Avail {
        if self.unrecognised.contains(&def.key) {
            return Avail::ViewOnly(vec!["This version of OrcaSlicer does not define this setting (it comes from the printer maker's own profile), so Orca ignores it and changing it would do nothing.".to_string()]);
        }
        if !def.editable {
            return Avail::ViewOnly(def.reasons.clone());
        }
        if !def.settable {
            return Avail::NotASliceSetting(def.unsettable_class.clone().unwrap_or_default());
        }
        if !self.reports_values {
            return Avail::HubCannotSay;
        }
        if self.values.contains_key(&def.key) || def.scope.is_some() {
            return Avail::Editable;
        }
        if self.defaults.is_some() {
            return Avail::NoPresetHoldsIt;
        }
        if let Some(why) = &self.defaults_error {
            return Avail::DefaultsUnavailable(why.clone());
        }
        Avail::NotInPreset
    }
}

// ------------------------------------------------------------------------------------- edits

/// The customer's changes: setting key -> its value as a list of strings (one for most, one per extruder for some).
/// It only ever holds a setting whose value DIFFERS from the preset.
pub type Edits = BTreeMap<String, Vec<String>>;

/// A starting value for a setting no preset mentions, so there is something to type into. It is not a default, and
/// nothing is sent until the customer changes it.
fn starting_draft(def: &Def) -> Vec<String> {
    match def.kind {
        Kind::Bool => vec!["0".to_string()],
        Kind::Choice => vec![def.choices.first().map(|(v, _)| v.clone()).unwrap_or_default()],
        Kind::Point if def.type_ != "coPointsGroups" => {
            let s = point_separator(def, &[]);
            vec![format!("0{s}0")]
        }
        _ => vec![String::new()],
    }
}

/// What to say when a setting can be changed but has no current value. The sentence matches the control, because a
/// switch and a picker cannot be empty.
fn no_value_note(def: &Def) -> String {
    let lead = "Your presets don't mention this one and OrcaSlicer reports no value for it, ";
    match def.kind {
        Kind::Bool => format!("{lead}so nothing is being set. It is shown off as a starting point, not because OrcaSlicer has it off. Turn it on to set it; leaving it alone sends nothing."),
        Kind::Choice => format!("{lead}so nothing is being set. The first choice is shown as a starting point, not because OrcaSlicer is using it. Pick one to set it."),
        Kind::Point => format!("{lead}so it starts at zero. What you enter is what gets used."),
        _ => format!("{lead}so it starts empty. What you enter is what gets used."),
    }
}

/// Check `items` as a new value for `key`. -> the normalised value to keep, or the sentence for why not. `Ok(None)` means
/// "same as the preset", so the change is removed rather than stored.
fn check_value(cat: &Catalog, key: &str, items: &[String]) -> Result<Option<Vec<String>>, String> {
    let norm = check_plain(cat, key, items)?;
    if cat.base(key).map_or(false, |b| same(&norm, &b.items)) {
        return Ok(None);
    }
    Ok(Some(norm))
}

/// The same checks without the last step: the normalised value, even when it equals the preset's. One object's own setting
/// (`slice_objects.rs`) is a value in its own right: setting it to what the print says still means "this object has it".
pub(crate) fn check_plain(cat: &Catalog, key: &str, items: &[String]) -> Result<Vec<String>, String> {
    let def = cat.def(key).ok_or_else(|| "The hub does not list that setting.".to_string())?;
    let a = cat.avail(def);
    if let Some(why) = avail_words(&a) {
        return Err(why);
    }
    if items.is_empty() {
        return Err("There is no value to set.".to_string());
    }
    let norm: Vec<String> = items.iter().map(|e| normalised(def, e)).collect();
    for e in &norm {
        if let Some(p) = problem(def, e) {
            return Err(p);
        }
    }
    Ok(norm)
}

/// Whether the setting holds one value per extruder (so it is sent as a list).
pub(crate) fn is_list_key(cat: &Catalog, key: &str, items: &[String]) -> bool {
    cat.def(key).map_or(false, Def::is_list) || items.len() > 1
}

/// Set one setting. -> the new edits, or the sentence for why the value was not taken (the edits then stay as they were).
pub fn set_edit(cat: &Catalog, edits: &Edits, key: &str, items: &[String]) -> Result<Edits, String> {
    let mut out = edits.clone();
    match check_value(cat, key, items)? {
        Some(v) => {
            out.insert(key.to_string(), v);
        }
        None => {
            out.remove(key);
        }
    }
    Ok(out)
}

/// A value the hub's assistant set, as it should be KEPT in the customer's changes: `Some(items)` to store, `None` when it
/// equals what the preset already says (so it is no change at all). A value this screen's own checks would not take is
/// kept as the hub gave it: the hub already checked it against Orca's settings list, and the click that slices checks again.
pub fn adopt_value(cat: Option<&Catalog>, key: &str, items: Vec<String>) -> Option<Vec<String>> {
    match cat.map(|c| check_value(c, key, &items)) {
        Some(Ok(Some(norm))) => Some(norm),
        Some(Ok(None)) => None,
        _ => Some(items),
    }
}

/// A value as a person reads it ("40%", "On", "Gyroid"), for the plan card: the kept catalog's words when it knows the
/// setting, the plain text otherwise. A printer's address or credential is NEVER shown, here or anywhere. A value the hub
/// sent as nothing reads "not set".
pub fn show_value(cat: Option<&Catalog>, key: &str, v: &Value) -> String {
    let def = cat.and_then(|c| c.def(key));
    if def.map_or_else(|| Def::undeclared(key).hides_value(), Def::hides_value) {
        return WITHHELD.to_string();
    }
    let Some(val) = Val::from_json(v) else { return "not set".to_string() };
    match def {
        Some(d) => display(d, &val.items),
        None => val.items.join(", "),
    }
}

/// A setting's name as the screen calls it, when the kept catalog knows it.
pub fn title_of(cat: Option<&Catalog>, key: &str) -> Option<String> {
    cat.and_then(|c| c.def(key)).map(|d| d.title.clone())
}

/// The catalog the editor last built, if it has built one. Nothing is fetched.
pub fn kept_catalog(state: &AppState) -> Option<Arc<Catalog>> {
    state.settings_cache.lock().unwrap().loaded.as_ref().map(|l| l.1.clone())
}

/// Drop changes to settings the chosen presets no longer hold, ones that are now invalid, and ones that now equal the
/// preset. -> (the cleaned edits, the names of the settings dropped as unusable).
fn clean_edits(cat: &Catalog, edits: &Edits) -> (Edits, Vec<String>) {
    let mut out = Edits::new();
    let mut dropped = Vec::new();
    for (k, v) in edits {
        match check_value(cat, k, v) {
            Ok(Some(n)) => {
                out.insert(k.clone(), n);
            }
            Ok(None) => {}
            Err(_) => dropped.push(cat.def(k).map(|d| d.title.clone()).unwrap_or_else(|| k.clone())),
        }
    }
    dropped.sort();
    (out, dropped)
}

/// The `overrides` object a slice or a saved preset carries: ONLY what the customer changed, a string for most settings and
/// a list of strings for the ones that hold one value per extruder.
pub fn overrides_of(cat: &Catalog, edits: &Edits) -> Map<String, Value> {
    edits
        .iter()
        .map(|(k, items)| {
            let list = cat.def(k).map_or(false, Def::is_list) || items.len() > 1;
            (k.clone(), Val { items: items.clone(), list }.wire())
        })
        .collect()
}

/// Checked the way a click needs it: every change must still be one the presets accept, or the click is refused in words
/// BEFORE anything is sent. (A view quietly drops such changes; a slice must not slice without ones the customer asked for.)
pub fn checked_overrides(cat: &Catalog, edits: &Edits) -> Result<Map<String, Value>, String> {
    let (clean, dropped) = clean_edits(cat, edits);
    if !dropped.is_empty() {
        return Err(format!(
            "{} no longer fit the presets you chose. Open All settings to look at them again.",
            list_words(&dropped)
        ));
    }
    Ok(overrides_of(cat, &clean))
}

fn list_words(items: &[String]) -> String {
    match items.len() {
        0 => String::new(),
        1 => items[0].clone(),
        n => format!("{} and {}", items[..n - 1].join(", "), items[n - 1]),
    }
}

// ------------------------------------------------------------------------------------- the view

/// What the customer is looking for. Nothing here is sent to the hub.
#[derive(Debug, Clone, Default, Deserialize)]
#[serde(rename_all = "camelCase", default)]
pub struct Query {
    pub text: String,
    /// "all" | "simple" | "advanced" | "expert"
    pub level: String,
    pub changed_only: bool,
    pub editable_only: bool,
    /// The page (section id) whose groups are drawn when nothing is being searched.
    pub open: Option<String>,
    /// Only these settings, and only the ones that can be changed: one object's (or one height range's) list
    /// (`slice_objects.rs`). Set in Rust, never by the screen. The edits then are NOT cleaned against the presets: a value
    /// one object has is its own, whatever the print says.
    #[serde(skip)]
    pub only: Option<std::collections::BTreeSet<String>>,
}

impl Query {
    fn level_allows(&self, l: Level) -> bool {
        match self.level.as_str() {
            "simple" => l == Level::Simple,
            "advanced" => l <= Level::Advanced,
            "expert" => l <= Level::Expert,
            _ => true,
        }
    }
    fn level_filtered(&self) -> bool {
        matches!(self.level.as_str(), "simple" | "advanced" | "expert")
    }
    fn filtering(&self) -> bool {
        !self.text.trim().is_empty() || self.level_filtered() || self.changed_only || self.editable_only || self.only.is_some()
    }
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Banner {
    /// "bad" | "warn" | "muted"
    pub tone: String,
    pub text: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Choice {
    pub value: String,
    pub name: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Control {
    /// "switch" | "choice" | "number" | "text"
    pub kind: String,
    /// Raw current values (a switch is "1" or "0"): one per extruder for the settings that hold several.
    pub values: Vec<String>,
    pub choices: Vec<Choice>,
    pub unit: Option<String>,
    pub range_note: Option<String>,
    pub nullable_note: Option<String>,
    pub no_value_note: Option<String>,
    pub multi_note: Option<String>,
    pub hint: Option<String>,
    pub multiline: bool,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RowView {
    pub key: String,
    pub title: String,
    pub value_text: String,
    pub changed: bool,
    /// "was 0.2 mm", beside a changed value.
    pub was: Option<String>,
    pub level: Option<String>,
    /// Why it cannot be changed, in a sentence. None when it can.
    pub view_only: Option<String>,
    /// What the preset says, for the open row: "Preset value: 0.2 mm".
    pub preset_text: Option<String>,
    pub warning: Option<String>,
    pub control: Option<Control>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct GroupView {
    pub id: String,
    pub title: String,
    pub rows: Vec<RowView>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SectionView {
    pub id: String,
    pub title: String,
    pub count: usize,
    pub changed: usize,
    /// Its groups are drawn (it is the open page, or the customer is searching).
    pub open: bool,
    pub groups: Vec<GroupView>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Highlight {
    pub key: String,
    pub label: String,
    pub value: String,
    pub changed: bool,
    pub was: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SettingsView {
    pub title: String,
    pub summary: String,
    pub banners: Vec<Banner>,
    pub changed_count: usize,
    pub changed_text: String,
    pub filtering: bool,
    /// "12 of 31 settings", while searching.
    pub match_text: Option<String>,
    pub highlights: Vec<Highlight>,
    pub sections: Vec<SectionView>,
    pub empty: Option<String>,
    pub truncated: Option<String>,
    /// The customer's changes after the view checked them against these presets. The screen replaces its own with this.
    pub edits: Edits,
    /// "Layer height no longer fits these presets, so that change was dropped."
    pub dropped: Option<String>,
}

/// The six settings that decide what a print is like, the phone's summary. Each key is read from the real catalog; one the
/// hub does not define is left out.
const HIGHLIGHT_FIELDS: [(&str, &str); 6] = [
    ("nozzle_diameter", "Nozzle"),
    ("layer_height", "Layer height"),
    ("wall_loops", "Walls"),
    ("sparse_infill_density", "Infill"),
    ("enable_support", "Supports"),
    ("brim_type", "Brim"),
];

/// WHAT THE HUB SETS AT SLICE TIME when he has not chosen: no brim. The screen shows THAT, not the preset's own value,
/// which the slice never uses: it said "Brim: Automatic" while the slice check said the brim was off (real-maker check).
const SLICE_TIME_DEFAULTS: [(&str, &str); 1] = [("brim_type", "no_brim")];

fn slice_time_default(key: &str) -> Option<Vec<String>> {
    SLICE_TIME_DEFAULTS.iter().find(|(k, _)| *k == key).map(|(_, v)| vec![v.to_string()])
}

/// A multi-extruder printer lists the nozzle once per extruder; "0.4 mm" four times is noise, "0.4 mm" once is the fact.
fn highlight_text(def: &Def, items: &[String]) -> String {
    if def.hides_value() {
        return WITHHELD.to_string();
    }
    let mut seen: Vec<String> = Vec::new();
    for e in items {
        let s = display_element(def, e);
        if !seen.contains(&s) {
            seen.push(s);
        }
    }
    seen.join(" / ")
}

/// Lower is better. Every token must match somewhere: the name a person reads, then the key, then the description and
/// the choices. None = no match.
fn score(h: &(String, String, String), tokens: &[String]) -> Option<u32> {
    let (title, key, rest) = (&h.0, &h.1, &h.2);
    let mut total = 0;
    for t in tokens {
        if title.starts_with(t.as_str()) {
            total += 0;
        } else if title.contains(t.as_str()) {
            total += 1;
        } else if key.contains(t.as_str()) {
            total += 2;
        } else if rest.contains(t.as_str()) {
            total += 4;
        } else {
            return None;
        }
    }
    Some(total)
}

const OTHER: [(&str, &str); 4] = [
    ("process", "More print settings"),
    ("filament", "Filament settings"),
    ("machine", "Printer settings"),
    ("other", "Other settings"),
];

/// Where a setting lives in the list: Orca's own page when it has one, otherwise the kind of preset that holds it.
/// -> (section id, title, sort key). Pages sort by where Orca's dialog puts them; the fallbacks come after, "Other" last.
fn section_of(cat: &Catalog, d: &Def) -> (String, String, (u8, i64)) {
    if let Some(p) = &d.page {
        let title = d.category.clone().unwrap_or_else(|| humanise(p.rsplit('.').next().unwrap_or(p).replace('-', "_").as_str()));
        return (p.clone(), title, (0, d.order));
    }
    let scope = cat.source.get(&d.key).cloned().or_else(|| d.scope.clone()).unwrap_or_default();
    let (rank, (id, title)) = OTHER.iter().enumerate().find(|(_, (id, _))| *id == scope).map(|(i, o)| (i, *o)).unwrap_or((3, OTHER[3]));
    (format!("other.{id}"), title.to_string(), (1, rank as i64))
}

impl Catalog {
    fn groups_of(&self, rows: Vec<&Def>, edits: &Edits, paged: bool) -> Vec<GroupView> {
        let make = |id: &str, title: &str, rows: Vec<&Def>| GroupView {
            id: id.to_string(),
            title: title.to_string(),
            rows: rows.into_iter().map(|d| self.row(d, edits)).collect(),
        };
        if paged {
            let mut by: Vec<(String, String, i64, Vec<&Def>)> = Vec::new();
            for d in rows {
                let (id, title) = match &d.group {
                    Some(g) => (g.clone(), d.group_title.clone().unwrap_or_else(|| humanise(&g.replace('-', "_")))),
                    None => (String::new(), "More settings".to_string()),
                };
                match by.iter_mut().find(|g| g.0 == id) {
                    Some(g) => {
                        g.2 = g.2.min(d.order);
                        g.3.push(d);
                    }
                    None => by.push((id, title, d.order, vec![d])),
                }
            }
            // Orca's order; settings the dialog gives no group go last. A page with only one group needs no heading.
            by.sort_by_key(|g| (g.0.is_empty(), g.2));
            let one = by.len() == 1;
            return by.into_iter().map(|(id, t, _, r)| make(&id, if one { "" } else { &t }, r)).collect();
        }
        // No place in Orca's dialog: a long list is split by the first word of the key so 200 filament settings are a
        // handful of groups rather than one scroll. A group of fewer than three joins "Miscellaneous". Mechanical.
        const THRESHOLD: usize = 40;
        if rows.len() <= THRESHOLD {
            return vec![make("", "", rows)];
        }
        let mut by_word: BTreeMap<String, Vec<&Def>> = BTreeMap::new();
        for d in rows {
            by_word.entry(d.key.split('_').next().unwrap_or(&d.key).to_string()).or_default().push(d);
        }
        let mut out = Vec::new();
        let mut misc: Vec<&Def> = Vec::new();
        for (w, list) in by_word {
            if list.len() >= 3 {
                out.push(make(&w, &humanise(&w), list));
            } else {
                misc.extend(list);
            }
        }
        if !misc.is_empty() {
            misc.sort_by_key(|d| d.title.to_lowercase());
            out.push(make("miscellaneous", "Miscellaneous", misc));
        }
        out
    }

    fn row(&self, d: &Def, edits: &Edits) -> RowView {
        let a = self.avail(d);
        let base = self.base(&d.key);
        let edited = edits.get(&d.key);
        let hub_sets = if edited.is_none() { slice_time_default(&d.key) } else { None };
        let items: Option<&[String]> = edited.map(|v| v.as_slice()).or(hub_sets.as_deref()).or_else(|| base.map(|b| b.items.as_slice()));
        let changed = edited.is_some();
        let value_text = items.map(|i| display(d, i)).unwrap_or_else(|| "No value to show".to_string());
        let editable = a == Avail::Editable;
        let control = editable.then(|| self.control(d, items, base.is_none() && hub_sets.is_none()));
        RowView {
            key: d.key.clone(),
            title: d.title.clone(),
            value_text,
            changed,
            was: changed.then(|| slice_time_default(&d.key).map(|v| display(d, &v)).or_else(|| base.map(|b| display(d, &b.items)))).flatten(),
            level: d.level.word().map(str::to_string),
            view_only: avail_words(&a),
            preset_text: if let (true, Some(_)) = (editable, &hub_sets) {
                Some(format!(
                    "PrinterPilot slices with this unless you choose otherwise. The preset's own value: {}",
                    base.map(|b| display(d, &b.items)).unwrap_or_else(|| "none".to_string())
                ))
            } else { (editable && base.is_some()).then(|| {
                let from_preset = self.values.contains_key(&d.key);
                format!(
                    "{}: {}",
                    if from_preset { "Preset value" } else { "Orca's own value, which your presets leave alone" },
                    display(d, &base.unwrap().items)
                )
            }) },
            warning: (changed && matches!(d.key.as_str(), "machine_start_gcode" | "machine_end_gcode")).then(|| {
                "You changed your printer's own start/end G-code. It runs at the start and end of every print.".to_string()
            }),
            control,
        }
    }

    fn control(&self, d: &Def, items: Option<&[String]>, no_base: bool) -> Control {
        let mut values: Vec<String> = items.map(|i| i.to_vec()).unwrap_or_default();
        if values.is_empty() {
            values = starting_draft(d);
        }
        let kind = match d.kind {
            Kind::Bool => {
                for v in values.iter_mut() {
                    *v = normalised(d, v);
                }
                "switch"
            }
            Kind::Choice => "choice",
            Kind::Int | Kind::Float | Kind::Percent | Kind::FloatOrPercent => "number",
            Kind::Text | Kind::Point => "text",
        };
        let mut choices: Vec<Choice> = d.choices.iter().map(|(v, n)| Choice { value: v.clone(), name: n.clone() }).collect();
        // A preset can hold a choice Orca no longer lists; keep it so the menu never shows a blank.
        if d.kind == Kind::Choice {
            for v in &values {
                if !v.is_empty() && !choices.iter().any(|c| &c.value == v) {
                    choices.insert(0, Choice { value: v.clone(), name: v.clone() });
                }
            }
        }
        Control {
            kind: kind.to_string(),
            multi_note: (values.len() > 1).then(|| format!("This setting holds {} values. Edit each.", values.len())),
            values,
            choices,
            unit: match d.kind {
                Kind::Percent => Some("%".to_string()),
                Kind::FloatOrPercent => d.units.clone(),
                Kind::Int | Kind::Float => d.units.clone(),
                _ => None,
            },
            range_note: range_note(d),
            nullable_note: d.nullable.then(|| "Type nil to use your printer's own setting instead.".to_string()),
            no_value_note: no_base.then(|| no_value_note(d)),
            hint: match d.kind {
                Kind::Point if d.type_ == "coPointsGroups" => Some("This one holds a group of points for each extruder. PrinterPilot keeps it exactly as OrcaSlicer wrote it and passes it on unchanged; OrcaSlicer checks it when you slice and says so if it won't take it.".to_string()),
                Kind::Point => Some(format!("A point is two numbers, like 120{}0.", point_separator(d, items.unwrap_or(&[])))),
                _ => None,
            },
            multiline: d.multiline,
        }
    }

    fn summary_line(&self) -> String {
        let total = self.defs.len();
        let mut c = [0usize; 4]; // editable, view only, not a slice setting, other
        for d in &self.defs {
            match self.avail(d) {
                Avail::Editable => c[0] += 1,
                Avail::ViewOnly(_) => c[1] += 1,
                Avail::NotASliceSetting(_) => c[2] += 1,
                _ => c[3] += 1,
            }
        }
        let tag = if self.orca_tag.is_empty() { String::new() } else { format!(" {}", self.orca_tag) };
        let mut parts = vec![format!("{total} settings from OrcaSlicer{tag}.")];
        if !self.reports_values {
            parts.push("Search, or open a page.".to_string());
            return parts.join(" ");
        }
        parts.push(format!("{} can be changed.", c[0]));
        if c[2] > 0 {
            parts.push(format!("{} are things OrcaSlicer works out itself or uses elsewhere, so a print setting cannot change them. Open one and it says which.", c[2]));
        }
        if c[1] > 0 {
            parts.push(format!("{} are shown view-only.", c[1]));
        }
        if c[3] > 0 {
            parts.push(format!("{} have nowhere for a change to be saved. Open one and it says why.", c[3]));
        }
        if self.undeclared > 0 {
            parts.push(if self.undeclared == 1 {
                "1 setting in your presets isn't in the hub's settings list, so it is shown view-only.".to_string()
            } else {
                format!("{} settings in your presets aren't in the hub's settings list, so they are shown view-only.", self.undeclared)
            });
        }
        parts.join(" ")
    }

    fn banners(&self) -> Vec<Banner> {
        let mut out = Vec::new();
        if let Some(why) = &self.values_problem {
            out.push(Banner { tone: "bad".into(), text: format!("Couldn't read what your presets hold, so settings are view-only for now. {why}") });
        } else if let Some(why) = &self.defaults_error {
            out.push(Banner { tone: "warn".into(), text: format!("Your hub could not ask Orca what it uses for the settings your presets leave alone, so only the ones your presets set can be changed. {why}") });
        } else if self.defaults.is_none() && self.reports_values {
            out.push(Banner { tone: "warn".into(), text: "Your hub can't yet say what Orca uses for the settings your presets leave alone, so only the ones your presets set can be changed. Update the hub on your Mac to change the rest.".into() });
        }
        out
    }

    /// The whole editor, for these edits and this search.
    pub fn view(&self, edits: &Edits, q: &Query) -> SettingsView {
        let (edits, dropped) = if q.only.is_some() { (edits.clone(), Vec::new()) } else { clean_edits(self, edits) };
        let dropped_note = (!dropped.is_empty()).then(|| {
            format!("{} no longer fit the presets you chose, so {} dropped.", list_words(&dropped), if dropped.len() == 1 { "that change was" } else { "those changes were" })
        });
        let filtering = q.filtering();
        let tokens: Vec<String> = q.text.to_lowercase().replace('_', " ").split_whitespace().map(str::to_string).collect();
        let total = q.only.as_ref().map_or(self.defs.len(), |o| o.len());

        // Every section, in Orca's order, with how many settings and how many changes are in it. A page's position is
        // where Orca's dialog first puts any of its settings.
        let mut acc: HashMap<String, (String, usize, usize, (u8, i64))> = HashMap::new();
        for d in &self.defs {
            let (id, title, sort) = section_of(self, d);
            let e = acc.entry(id).or_insert((title, 0, 0, sort));
            e.1 += 1;
            if edits.contains_key(&d.key) {
                e.2 += 1;
            }
            e.3 = e.3.min(sort);
        }
        let mut sections_meta: Vec<(String, String, usize, usize, (u8, i64))> =
            acc.into_iter().map(|(id, (t, n, c, sort))| (id, t, n, c, sort)).collect();
        sections_meta.sort_by(|a, b| (a.4, &a.0).cmp(&(b.4, &b.0)));

        let mut truncated = None;
        let mut match_text = None;
        let mut empty = None;
        let sections: Vec<SectionView> = if filtering {
            let mut scored: Vec<(&Def, u32, usize)> = Vec::new();
            for (i, d) in self.defs.iter().enumerate() {
                if q.only.as_ref().map_or(false, |o| !o.contains(&d.key) || self.avail(d) != Avail::Editable) {
                    continue;
                }
                if !q.level_allows(d.level) || (q.changed_only && !edits.contains_key(&d.key)) || (q.editable_only && self.avail(d) != Avail::Editable) {
                    continue;
                }
                if tokens.is_empty() {
                    scored.push((d, 0, i));
                } else if let Some(s) = score(&self.haystack[i], &tokens) {
                    scored.push((d, s, i));
                }
            }
            if !tokens.is_empty() {
                scored.sort_by(|a, b| (a.1, a.0.title.to_lowercase()).cmp(&(b.1, b.0.title.to_lowercase())));
            }
            match_text = Some(format!("{} of {total} settings", scored.len()));
            if scored.is_empty() {
                empty = Some(if q.changed_only && q.text.trim().is_empty() && !q.level_filtered() && !q.editable_only {
                    "You haven't changed anything. Every setting is as the preset has it.".to_string()
                } else {
                    "No setting matches that.".to_string()
                });
            }
            const SHOWN: usize = 200;
            if scored.len() > SHOWN {
                truncated = Some(format!("Showing the first {SHOWN} of {}. Add more of the name to narrow it down.", scored.len()));
                scored.truncate(SHOWN);
            }
            let mut by: HashMap<String, Vec<&Def>> = HashMap::new();
            for (d, _, _) in &scored {
                by.entry(section_of(self, d).0).or_default().push(d);
            }
            sections_meta
                .iter()
                .filter_map(|(id, title, ..)| {
                    let rows = by.remove(id)?;
                    let n = rows.len();
                    let c = rows.iter().filter(|d| edits.contains_key(&d.key)).count();
                    let paged = !id.starts_with("other.");
                    Some(SectionView { id: id.clone(), title: title.clone(), count: n, changed: c, open: true, groups: self.groups_of(rows, &edits, paged) })
                })
                .collect()
        } else {
            sections_meta
                .iter()
                .map(|(id, title, n, c, _)| {
                    let open = q.open.as_deref() == Some(id.as_str());
                    let groups = if open {
                        let rows: Vec<&Def> = self.defs.iter().filter(|d| &section_of(self, d).0 == id).collect();
                        self.groups_of(rows, &edits, !id.starts_with("other."))
                    } else {
                        Vec::new()
                    };
                    SectionView { id: id.clone(), title: title.clone(), count: *n, changed: *c, open, groups }
                })
                .collect()
        };

        let highlights = HIGHLIGHT_FIELDS
            .iter()
            .filter_map(|(key, label)| {
                let def = self.def(key)?;
                let base = self.base(key);
                let hub_sets = if edits.contains_key(*key) { None } else { slice_time_default(key) };
                let now = edits.get(*key).map(|v| v.as_slice()).or(hub_sets.as_deref()).or_else(|| base.map(|b| b.items.as_slice()))?;
                let changed = edits.contains_key(*key);
                Some(Highlight {
                    key: key.to_string(),
                    label: label.to_string(),
                    value: highlight_text(def, now),
                    changed,
                    was: changed.then(|| slice_time_default(key).map(|v| highlight_text(def, &v)).or_else(|| base.map(|b| highlight_text(def, &b.items)))).flatten(),
                })
            })
            .collect();

        SettingsView {
            title: "All settings".to_string(),
            summary: self.summary_line(),
            banners: self.banners(),
            changed_count: edits.len(),
            changed_text: if edits.is_empty() { "Nothing changed from the preset.".to_string() } else { format!("{} changed from the preset.", edits.len()) },
            filtering,
            match_text,
            highlights,
            sections,
            empty,
            truncated,
            edits,
            dropped: dropped_note,
        }
    }
}

// ------------------------------------------------------------------------------------- bodies

/// THE BODY OF `POST /v1/slicer/slice` WITH THE CUSTOMER'S CHANGES: the plain slice body (`hub::slice_body`) plus
/// `overrides`, and nothing else. No `proposals`, no `locks`, no `request`: those are the phone's assistant. With no
/// changes there is no `overrides` key at all, so a slice with nothing changed is byte for byte the plain one.
pub fn slice_body(
    model_path: &str,
    printer_id: &str,
    vendor: Option<&str>,
    machine: &str,
    process: &str,
    filament: &str,
    overrides: &Map<String, Value>,
) -> Value {
    let mut b = hub::slice_body(model_path, printer_id, vendor, machine, process, filament);
    if !overrides.is_empty() {
        b["overrides"] = Value::Object(overrides.clone());
    }
    b
}

/// A name the hub will take: whitespace collapsed, 1 to 60 characters. The hub checks again; this is so a blank name is
/// refused in words before anything is sent.
pub const MAX_NAME: usize = 60;

pub fn clean_name(raw: &str) -> Result<String, String> {
    let name = raw.split_whitespace().collect::<Vec<_>>().join(" ");
    if name.is_empty() {
        return Err("Give the preset a name, like Alex PETG strong.".to_string());
    }
    if name.chars().count() > MAX_NAME {
        return Err(format!("That name is longer than {MAX_NAME} characters. Use a shorter name."));
    }
    Ok(name)
}

/// THE BODY OF `POST /v1/slicer/my-presets`: a name, the printer it is for, the three Orca presets it was made on, and
/// the changes. The hub checks every key against its schema.
pub fn my_preset_body(
    name: &str,
    printer_id: &str,
    vendor: Option<&str>,
    machine: &str,
    process: &str,
    filament: &str,
    overrides: &Map<String, Value>,
) -> Value {
    let mut b = json!({
        "name": name,
        "printer": printer_id,
        "machine": machine,
        "process": process,
        "filament": filament,
        "overrides": Value::Object(overrides.clone()),
    });
    if let Some(v) = vendor {
        b["vendor"] = json!(v);
    }
    b
}

/// THE BODY OF `PUT /v1/slicer/my-presets/{id}`: the changes and the presets they were made on. The name is left alone.
/// `overrides` REPLACES the whole set on the hub, which is what "update this preset" means.
pub fn my_preset_update_body(vendor: Option<&str>, machine: &str, process: &str, filament: &str, overrides: &Map<String, Value>) -> Value {
    let mut b = json!({
        "machine": machine,
        "process": process,
        "filament": filament,
        "overrides": Value::Object(overrides.clone()),
    });
    if let Some(v) = vendor {
        b["vendor"] = json!(v);
    }
    b
}

// ------------------------------------------------------------------------------------- saved presets

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SavedRow {
    pub id: String,
    pub name: String,
    pub note: Option<String>,
    /// "3 settings changed".
    pub summary: String,
    /// The question Delete asks first, in the phone's words. Nothing is deleted until the customer says yes to it.
    pub delete_confirm: crate::filedetail::Confirm,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SavedView {
    pub presets: Vec<SavedRow>,
    /// The hub's own sentence when it could not list them. The screen goes on without them.
    pub problem: Option<String>,
    pub none_text: String,
    /// The words on Rename, the phone's rename alert.
    pub words: SavedWords,
}

/// The words of the rename box, as the phone's alert has them.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SavedWords {
    pub rename_button: String,
    pub delete_button: String,
    pub rename_title: String,
    pub name_label: String,
    pub rename_yes: String,
    pub rename_no: String,
}

pub fn saved_words() -> SavedWords {
    SavedWords {
        rename_button: "Rename".to_string(),
        delete_button: "Delete".to_string(),
        rename_title: "Rename preset".to_string(),
        name_label: "Name".to_string(),
        rename_yes: "Rename".to_string(),
        rename_no: "Cancel".to_string(),
    }
}

/// The phone's delete question, word for word (`MyPresetsView.swift`).
pub fn saved_delete_confirm(name: &str) -> crate::filedetail::Confirm {
    crate::filedetail::Confirm {
        title: format!("Delete \u{201C}{name}\u{201D}?"),
        body: "It is removed from your Mac. The settings on screen stay as they are.".to_string(),
        yes: "Delete preset".to_string(),
        no: crate::filedetail::KEEP_IT.to_string(),
    }
}

fn saved_summary(n: usize) -> String {
    if n == 1 { "1 setting changed".to_string() } else { format!("{n} settings changed") }
}

pub fn saved_view(answer: &Value) -> SavedView {
    let presets = answer["presets"]
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(|p| {
                    Some(SavedRow {
                        id: p["id"].as_str()?.to_string(),
                        name: p["name"].as_str()?.to_string(),
                        note: p["note"].as_str().filter(|s| !s.is_empty()).map(str::to_string),
                        summary: saved_summary(p["overrides"].as_object().map_or(0, |o| o.len())),
                        delete_confirm: saved_delete_confirm(p["name"].as_str()?),
                    })
                })
                .collect()
        })
        .unwrap_or_default();
    SavedView {
        presets,
        problem: None,
        none_text: "You haven't saved any presets for this printer yet. Change some settings in All settings, then save them.".to_string(),
        words: saved_words(),
    }
}

pub fn saved_problem(why: String) -> SavedView {
    SavedView { presets: Vec::new(), problem: Some(why), none_text: String::new(), words: saved_words() }
}

pub const NO_SAVED_PRESETS: &str = "This hub can't keep saved presets yet. Update the PrinterPilot hub on your Mac.";
pub const NO_SETTINGS_LIST: &str = "This hub can't list slicer settings yet. Update the PrinterPilot hub on your Mac.";

/// What choosing a saved preset does: the three Orca presets it was made on and its changes, to be put in the screen.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct UseSaved {
    pub id: String,
    pub name: String,
    pub picks: slicing::Picks,
    pub edits: Edits,
    /// Anything that could not be put back, in words ("The print profile it was made on is no longer there.").
    pub notes: Vec<String>,
}

fn listed(presets: &Value, list: &str, name: &str) -> bool {
    presets[list].as_array().map_or(false, |a| a.iter().any(|e| e["name"].as_str() == Some(name)))
}

/// Choose saved preset `id` from the hub's list. `lists` is the hub's answer about this printer's presets, so a name the
/// hub no longer has is said, not sent.
pub fn use_saved(answer: &Value, id: &str, lists: &Value) -> Result<UseSaved, String> {
    let p = answer["presets"]
        .as_array()
        .and_then(|a| a.iter().find(|p| p["id"].as_str() == Some(id)))
        .ok_or_else(|| "That preset is not there any more. Choose another.".to_string())?;
    let name = p["name"].as_str().unwrap_or("").to_string();
    let mut notes = Vec::new();
    let mut pick = |field: &str, list: &str, what: &str| -> Option<String> {
        let v = &p[field];
        let n = v.as_str().map(str::to_string).or_else(|| v.as_array().and_then(|a| a.first()).and_then(|x| x.as_str()).map(str::to_string))?;
        if listed(lists, list, &n) {
            Some(n)
        } else {
            notes.push(format!("The {what} it was made on ({n}) is no longer there, so yours was left as it is."));
            None
        }
    };
    let machine = pick("machine", "machine", "printer profile");
    let process = pick("process", "process", "print profile");
    let filament = pick("filament", "filament", "filament");
    let mut edits = Edits::new();
    if let Some(o) = p["overrides"].as_object() {
        for (k, v) in o {
            if let Some(val) = Val::from_json(v) {
                edits.insert(k.clone(), val.items);
            }
        }
    }
    // `changed: Process` (not Machine) because the saved print profile was the customer's own choice for that machine and
    // must not be swapped for a default by the "a new machine moves the profile" rule.
    Ok(UseSaved {
        id: id.to_string(),
        name,
        picks: slicing::Picks { machine, process, filament, changed: Some(slicing::Changed::Process) },
        edits,
        notes,
    })
}

// ------------------------------------------------------------------------------------- the hub, kept

/// What was asked about: the combination the catalog was built for.
#[derive(Debug, Clone, Default, PartialEq, Deserialize)]
#[serde(rename_all = "camelCase", default)]
pub struct Req {
    pub printer_id: String,
    pub machine: String,
    pub process: String,
    pub filament: String,
}

/// The schema (the same for every printer) and the catalog for the last combination, so searching and editing send
/// nothing. A refresh clears both.
#[derive(Default)]
pub struct Cache {
    schema: Option<Arc<WireSchema>>,
    loaded: Option<(Req, Arc<Catalog>, Option<String>)>,
}

struct Fetched {
    schema: Option<Value>,
    preset: Result<Value, String>,
    vendor: Option<String>,
}

fn schema_problem(e: HubError) -> HubError {
    if hub::is_route_missing(&e) {
        HubError::Other(NO_SETTINGS_LIST.to_string())
    } else {
        e
    }
}

/// The catalog for `req`, from memory when it is the one already built, else from three reads. -> (catalog, the chosen
/// machine's vendor). A hub that will not say what the presets hold still gives a catalog (everything view-only, with the
/// hub's sentence); one that will not give the settings list is an error.
pub async fn load(state: &AppState, req: &Req, refresh: bool) -> Result<(Arc<Catalog>, Option<String>), String> {
    if refresh {
        *state.settings_cache.lock().unwrap() = Cache::default();
    }
    {
        let c = state.settings_cache.lock().unwrap();
        if let Some((r, cat, v)) = &c.loaded {
            if r == req {
                return Ok((cat.clone(), v.clone()));
            }
        }
    }
    let have_schema = state.settings_cache.lock().unwrap().schema.clone();
    let r = req.clone();
    let want_schema = have_schema.is_none();
    let fetched = with_hub(state, move |h| {
        let r = r.clone();
        async move {
            let schema = if want_schema { Some(h.slicer_schema().await.map_err(schema_problem)?) } else { None };
            // The presets' own list names the chosen machine's vendor, which the hub uses to find the profiles; and it
            // checks the three names are still ones the hub has, so a stale screen sends nothing it cannot back.
            let lists = h.slicer_presets(&r.printer_id).await?;
            let vendor = slicing::slice_choice(&lists, &r.machine, &r.process, &r.filament).map_err(HubError::Other)?;
            let preset = match h.slicer_preset(&r.printer_id, vendor.as_deref(), &r.machine, &r.process, &r.filament).await {
                Ok(v) => Ok(v),
                Err(e @ (HubError::NotPaired | HubError::HubSilent(_))) => return Err(e),
                Err(e) if hub::is_route_missing(&e) => Err("This hub can't say what your presets hold yet. Update the PrinterPilot hub on your Mac.".to_string()),
                Err(e) => Err(e.to_string()),
            };
            Ok(Fetched { schema, preset, vendor })
        }
    })
    .await?;
    let schema: Arc<WireSchema> = match (have_schema, fetched.schema) {
        (Some(s), _) => s,
        (None, Some(v)) => Arc::new(serde_json::from_value(v).map_err(|_| "The hub's list of settings could not be read. Try again in a moment.".to_string())?),
        (None, None) => unreachable!("a schema was wanted and asked for"),
    };
    let preset = match &fetched.preset {
        Ok(v) => Ok(serde_json::from_value::<WirePreset>(v.clone()).map_err(|_| "The hub's answer about what your presets hold could not be read. Try again in a moment.".to_string())),
        Err(why) => Err(why.clone()),
    };
    let cat = match preset {
        Ok(Ok(p)) => Catalog::new(&schema, Ok(&p)),
        Ok(Err(why)) | Err(why) => Catalog::new(&schema, Err(why)),
    };
    let cat = Arc::new(cat);
    let mut c = state.settings_cache.lock().unwrap();
    c.schema = Some(schema);
    // A catalog built without the presets' values is NOT kept: the next look asks again, so "Try again" is real.
    c.loaded = cat.reports_values.then(|| (req.clone(), cat.clone(), fetched.vendor.clone()));
    Ok((cat, fetched.vendor))
}


// ------------------------------------------------------------------------------------- a change Orca did not use

/// "Orca did not use your change to Wall count: you asked for 4 and it used 2." One per change the hub reports as not
/// applied (`result.override_effects`), so a slice that quietly ignored something the customer asked for says so. The
/// names and values come from the kept catalog when there is one; a setting it does not know reads as its own words.
fn unapplied_sentences(cat: Option<&Catalog>, job: &Value) -> Vec<String> {
    let Some(effects) = job["result"]["override_effects"].as_object() else { return Vec::new() };
    let mut keys: Vec<&String> = effects.keys().collect();
    keys.sort();
    let mut out = Vec::new();
    for k in keys {
        let e = &effects[k];
        if e["applied"].as_bool().unwrap_or(true) {
            continue;
        }
        let def = cat.and_then(|c| c.def(k));
        let hidden = def.map_or_else(|| Def::undeclared(k).hides_value(), Def::hides_value);
        let title = def.map(|d| d.title.clone()).unwrap_or_else(|| humanise(k));
        if hidden {
            out.push(format!("Orca did not use your change to {title}. Its value isn't shown here because it is a printer connection detail."));
            continue;
        }
        let show = |v: &Value| -> Option<String> {
            let val = Val::from_json(v)?;
            Some(match def {
                Some(d) => display(d, &val.items),
                None => val.items.join(", "),
            })
        };
        let asked = show(&e["requested"]).unwrap_or_else(|| "a new value".to_string());
        let used = show(&e["resolved"]).unwrap_or_else(|| "its own value".to_string());
        out.push(format!("Orca did not use your change to {title}: you asked for {asked} and it used {used}."));
    }
    out
}

/// Add those sentences to a finished slice's warnings (once each).
pub fn note_unapplied(state: &AppState, job: &Value, mut view: slicing::JobView) -> slicing::JobView {
    if let slicing::JobView::Done { warnings, .. } = &mut view {
        let cat = state.settings_cache.lock().unwrap().loaded.as_ref().map(|l| l.1.clone());
        for s in unapplied_sentences(cat.as_deref(), job) {
            if !warnings.contains(&s) {
                warnings.push(s);
            }
        }
    }
    view
}

// ------------------------------------------------------------------------------------- commands' bodies

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SetResult {
    pub edits: Edits,
    /// Why the value was not taken, in a sentence. The edits are then as they were.
    pub problem: Option<String>,
}

pub async fn settings_view_in(state: &AppState, req: &Req, q: &Query, edits: &Edits, refresh: bool) -> Result<SettingsView, String> {
    let (cat, _) = load(state, req, refresh).await?;
    Ok(cat.view(edits, q))
}

pub async fn settings_set_in(state: &AppState, req: &Req, key: &str, values: &[String], edits: &Edits) -> Result<SetResult, String> {
    let (cat, _) = load(state, req, false).await?;
    Ok(match set_edit(&cat, edits, key, values) {
        Ok(e) => SetResult { edits: e, problem: None },
        Err(p) => SetResult { edits: edits.clone(), problem: Some(p) },
    })
}

/// Put a setting back to what the preset says (or every setting, with no key). Pure: nothing is sent.
pub fn settings_reset(edits: &Edits, key: Option<&str>) -> Edits {
    match key {
        Some(k) => {
            let mut e = edits.clone();
            e.remove(k);
            e
        }
        None => Edits::new(),
    }
}

/// START A SLICE WITH THE CUSTOMER'S CHANGES. Called from exactly one place, the Slice button's click, and only when there
/// are changes (a slice with none is the plain `slicing_start`). Every change is checked against the presets again here.
pub async fn slicing_start_changed_in(
    state: &AppState,
    model_path: &str,
    req: &Req,
    edits: &Edits,
) -> Result<slicing::Started, String> {
    slicing_start_changed_with_in(state, model_path, req, edits, None).await
}

/// The same, with the Plate section: a `plate` object goes in the body only when the customer changed something there.
pub async fn slicing_start_changed_with_in(
    state: &AppState,
    model_path: &str,
    req: &Req,
    edits: &Edits,
    plate: Option<&crate::slice_plate::PlateInput>,
) -> Result<slicing::Started, String> {
    slicing_start_changed_trays_in(state, model_path, req, edits, plate, None).await
}

/// `slicing_start_changed_with_in`, plus the tray chosen for each colour on a printer that slices per tray
/// (`hub::attach_trays`).
pub async fn slicing_start_changed_trays_in(
    state: &AppState,
    model_path: &str,
    req: &Req,
    edits: &Edits,
    plate: Option<&crate::slice_plate::PlateInput>,
    trays: Option<&[i64]>,
) -> Result<slicing::Started, String> {
    let (plate_obj, sent_plate) = crate::slice_plate::for_request(model_path, plate);
    let objects = crate::slice_objects::for_request(state, model_path, sent_plate)?;
    let paint = crate::slice_paint::for_request(state, model_path, sent_plate)?;
    let mix = crate::slice_mix::for_request(state, model_path, &req.printer_id)?;
    let (cat, vendor) = load(state, req, false).await?;
    if !cat.reports_values {
        return Err(cat.values_problem.clone().unwrap_or_else(|| "The hub could not say what your presets hold.".to_string()));
    }
    let overrides = checked_overrides(&cat, edits)?;
    let body = crate::slice_plate::attach(
        slice_body(model_path, &req.printer_id, vendor.as_deref(), &req.machine, &req.process, &req.filament, &overrides),
        plate_obj,
    );
    // The trays chosen for each colour first; a mix on a printer that slices per tray then sends EVERY loaded tray.
    let body = hub::attach_trays(crate::slice_paint::attach(crate::slice_objects::attach(body, objects), paint), trays);
    let body = crate::slice_mix::attach(body, mix);
    let job = with_hub(state, move |h| {
        let body = body.clone();
        async move {
            let job = match h.slicer_slice(body).await {
                Err(e) if hub::is_route_missing(&e) => {
                    return Err(HubError::Other("This hub can't slice yet. Update the PrinterPilot hub on your Mac.".to_string()))
                }
                other => other?,
            };
            Ok(job)
        }
    })
    .await?;
    let job_id = slicing::job_id_of(&job).ok_or_else(|| "The hub accepted the slice but did not say which job it is.".to_string())?;
    let view = note_unapplied(state, &job, slicing::job_view(&job, "")?);
    Ok(slicing::Started { job_id, view, sent_plate })
}

pub async fn my_presets_in(state: &AppState, printer_id: &str) -> Result<SavedView, String> {
    let id = printer_id.to_string();
    let got = with_hub(state, move |h| {
        let id = id.clone();
        async move {
            match h.my_slicer_presets(&id).await {
                Ok(v) => Ok(Ok(v)),
                Err(HubError::NotPaired) => Err(HubError::NotPaired),
                Err(e) if hub::is_route_missing(&e) => Ok(Err(NO_SAVED_PRESETS.to_string())),
                Err(e) => Ok(Err(e.to_string())),
            }
        }
    })
    .await?;
    Ok(match got {
        Ok(v) => saved_view(&v),
        Err(why) => saved_problem(why),
    })
}

pub async fn my_preset_use_in(state: &AppState, printer_id: &str, preset_id: &str) -> Result<UseSaved, String> {
    let (pid, id) = (printer_id.to_string(), preset_id.to_string());
    let (answer, lists) = with_hub(state, move |h| {
        let pid = pid.clone();
        async move {
            let answer = h.my_slicer_presets(&pid).await.map_err(|e| {
                if hub::is_route_missing(&e) { HubError::Other(NO_SAVED_PRESETS.to_string()) } else { e }
            })?;
            let lists = h.slicer_presets(&pid).await?;
            Ok((answer, lists))
        }
    })
    .await?;
    use_saved(&answer, &id, &lists)
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Saved {
    pub id: String,
    pub name: String,
    pub text: String,
}

/// SAVE the changes as a named preset for this printer (or, with `replace_id`, update the saved preset just chosen). The
/// hub's own list of presets changes and nothing else: no slice starts and no printer is touched. Called from the Save
/// button's click and nowhere else.
pub async fn my_preset_save_in(
    state: &AppState,
    req: &Req,
    edits: &Edits,
    name: &str,
    replace_id: Option<&str>,
) -> Result<Saved, String> {
    let name = clean_name(name)?;
    if edits.is_empty() {
        return Err("Change at least one setting first. A preset with no changes would save nothing.".to_string());
    }
    let (cat, vendor) = load(state, req, false).await?;
    if !cat.reports_values {
        return Err(cat.values_problem.clone().unwrap_or_else(|| "The hub could not say what your presets hold.".to_string()));
    }
    let overrides = checked_overrides(&cat, edits)?;
    let (create, update) = (
        my_preset_body(&name, &req.printer_id, vendor.as_deref(), &req.machine, &req.process, &req.filament, &overrides),
        my_preset_update_body(vendor.as_deref(), &req.machine, &req.process, &req.filament, &overrides),
    );
    let replace = replace_id.map(str::to_string);
    let saved = with_hub(state, move |h| {
        let (create, update, replace) = (create.clone(), update.clone(), replace.clone());
        async move {
            match replace {
                Some(id) => h.my_slicer_preset_update(&id, update).await,
                None => h.my_slicer_preset_create(create).await,
            }
            .map_err(|e| if hub::is_route_missing(&e) { HubError::Other(NO_SAVED_PRESETS.to_string()) } else { e })
        }
    })
    .await?;
    let id = saved["id"].as_str().unwrap_or_default().to_string();
    let shown = saved["name"].as_str().map(str::to_string).unwrap_or(name);
    Ok(Saved { text: format!("Saved \"{shown}\". Next time, choose it from your saved presets for this printer."), id, name: shown })
}

// ------------------------------------------------------------------------------- rename and delete a saved preset

/// A name the phone would take for a rename: whitespace collapsed as the hub stores it, 1 to 60 characters. The phone's
/// own words (`MyPresetRules.problem`). A name the printer already has is the hub's 409, in the hub's words.
pub fn rename_name(raw: &str) -> Result<String, String> {
    let name = raw.split_whitespace().collect::<Vec<_>>().join(" ");
    if name.is_empty() {
        return Err("Give the preset a name.".to_string());
    }
    if name.chars().count() > MAX_NAME {
        return Err(format!("Keep the name to {MAX_NAME} characters or fewer."));
    }
    Ok(name)
}

/// THE BODY OF `PUT /v1/slicer/my-presets/{id}` FOR A RENAME: the name and nothing else, so what the preset holds is untouched.
pub fn rename_body(name: &str) -> Value {
    json!({ "name": name })
}

/// What a rename or a delete answers with: one sentence for the customer, and the hub's list as it is now.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SavedChanged {
    pub note: String,
    pub saved: SavedView,
}

/// The hub's list after a change, read again so the screen shows the hub's list and not a guess at it. A list that cannot
/// be read now is said, and the change that was made still stands.
async fn list_after(state: &AppState, printer_id: &str) -> SavedView {
    my_presets_in(state, printer_id).await.unwrap_or_else(saved_problem)
}

/// RENAME a saved preset: ONE `PUT /v1/slicer/my-presets/{id}` carrying only the new name, then the list read again.
/// Changes the hub's own list of presets and nothing else. Called from the Rename box's button and nowhere else.
pub async fn my_preset_rename_in(state: &AppState, printer_id: &str, preset_id: &str, name: &str) -> Result<SavedChanged, String> {
    let name = rename_name(name)?;
    let (id, body) = (preset_id.to_string(), rename_body(&name));
    let new = with_hub(state, move |h| {
        let (id, body) = (id.clone(), body.clone());
        async move {
            h.my_slicer_preset_update(&id, body)
                .await
                .map_err(|e| if hub::is_route_missing(&e) { HubError::Other(NO_SAVED_PRESETS.to_string()) } else { e })
        }
    })
    .await?;
    let shown = new["name"].as_str().map(str::to_string).unwrap_or(name);
    Ok(SavedChanged { note: format!("Renamed to \u{201C}{shown}\u{201D}."), saved: list_after(state, printer_id).await })
}

/// DELETE a saved preset: ONE `DELETE /v1/slicer/my-presets/{id}`, then the list read again. Orca's own presets are never
/// touched. `confirmed` is the customer's yes to `saved_delete_confirm`; without it nothing is sent. Called from the
/// confirmation's "Delete preset" button and nowhere else.
pub async fn my_preset_delete_in(state: &AppState, printer_id: &str, preset_id: &str, name: &str, confirmed: bool) -> Result<SavedChanged, String> {
    if !confirmed {
        return Err("Nothing was deleted. Answer the question first.".to_string());
    }
    let id = preset_id.to_string();
    with_hub(state, move |h| {
        let id = id.clone();
        async move {
            h.my_slicer_preset_delete(&id)
                .await
                .map_err(|e| if hub::is_route_missing(&e) { HubError::Other(NO_SAVED_PRESETS.to_string()) } else { e })
        }
    })
    .await?;
    Ok(SavedChanged {
        note: format!("Deleted \u{201C}{name}\u{201D}. The settings on screen are not changed."),
        saved: list_after(state, printer_id).await,
    })
}

#[cfg(test)]
mod tests;
#[cfg(test)]
mod wire_contract;
