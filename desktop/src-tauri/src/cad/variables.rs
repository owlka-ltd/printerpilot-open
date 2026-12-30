//! VARIABLES AND FORMULAS: named numbers that other numbers follow, so one change drives the whole part. The Mac twin of the
//! phone's variables card. Two top-level keys of the part document (never a step field), as the hub publishes them:
//! `variables: [{name, value} | {name, formula}]` and `links: {"<step>.<field>[.<i>|.<rule>]" | "<step>.params.<name>": formula}`.
//!
//! THE HUB WORKS THE FORMULAS OUT. This app never evaluates one: what a formula comes to is read from the `variables` list the
//! hub returns with every saved version (`Revision.variables`), never from the `X-Variables` header of a preview, which the relay
//! drops. A plain number needs no working out, and a number that follows a variable by its bare name takes that number at once,
//! so the form and the sketch show it before the next save. Anything else says it is worked out when the design is saved.
//!
//! Every change here is an EDIT of the draft; Save sends the variables and links whole with the steps (`replace`), as the
//! contract says an editor that knows about them does.

use serde::Serialize;
use serde_json::{json, Map, Value};

use crate::shapes::{num_json, number_text};

pub const TITLE: &str = "Variables";
pub const INTRO: &str = "Named numbers that other numbers follow. Change one and every size linked to it changes with it.";
pub const NOT_WORKED_OUT: &str = "Worked out when you save";
pub const ADD: &str = "Add a variable";

#[derive(Debug, Clone, PartialEq)]
pub struct VarSpec {
    pub functions: Vec<String>,
    pub constants: Vec<String>,
    pub max_chars: usize,
    pub max_variables: usize,
    pub max_links: usize,
}

impl VarSpec {
    /// The vocabulary's `variables` object. None (and no card) from a hub that does not offer variables.
    pub fn parse(v: Option<&Value>) -> Option<VarSpec> {
        let v = v?.as_object()?;
        let words = |k: &str| v.get(k).and_then(Value::as_array).map(|a| a.iter().filter_map(|s| s.as_str().map(str::to_string)).collect()).unwrap_or_default();
        let lim = |k: &str, d: usize| v.get("limits").and_then(|l| l.get(k)).and_then(Value::as_u64).map(|n| n as usize).unwrap_or(d);
        Some(VarSpec { functions: words("functions"), constants: words("constants"), max_chars: lim("characters", 120), max_variables: lim("variables", 40), max_links: lim("links", 200) })
    }
}

pub fn list(doc: &Value) -> Vec<Value> {
    doc.get("variables").and_then(Value::as_array).cloned().unwrap_or_default()
}

pub fn links(doc: &Value) -> Map<String, Value> {
    doc.get("links").and_then(Value::as_object).cloned().unwrap_or_default()
}

/// Write the lists back, leaving both keys out when both are empty (a design without variables is written as before).
pub fn store(doc: &mut Value, vars: Vec<Value>, links: Map<String, Value>) {
    let Some(o) = doc.as_object_mut() else { return };
    if vars.is_empty() && links.is_empty() {
        o.remove("variables");
        o.remove("links");
        return;
    }
    o.insert("variables".into(), Value::Array(vars));
    o.insert("links".into(), Value::Object(links));
}

fn name_of(v: &Value) -> &str {
    v.get("name").and_then(Value::as_str).unwrap_or("")
}

fn formula_of(v: &Value) -> Option<&str> {
    v.get("formula").and_then(Value::as_str)
}

/// Does `formula` mention `name` as a word (not as part of a longer name)?
pub fn mentions(formula: &str, name: &str) -> bool {
    let b = formula.as_bytes();
    let word = |c: u8| c.is_ascii_alphanumeric() || c == b'_';
    let mut i = 0;
    while let Some(off) = formula[i..].find(name) {
        let s = i + off;
        let e = s + name.len();
        if (s == 0 || !word(b[s - 1])) && (e >= b.len() || !word(b[e])) {
            return true;
        }
        i = s + 1;
    }
    false
}

/// Why `name` cannot be a variable's name, or None. The hub's own rules: like a step id, not `pi`, not a function's name.
pub fn name_problem(spec: &VarSpec, name: &str, taken: &[String]) -> Option<String> {
    let ok = !name.is_empty() && name.len() <= 32 && name.chars().next().map(|c| c.is_ascii_lowercase()).unwrap_or(false) && name.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_');
    if !ok {
        return Some("A name starts with a small letter and uses only small letters, digits and _ (like wall or pen_width).".to_string());
    }
    if spec.functions.iter().chain(spec.constants.iter()).any(|f| f == name) || name == "pi" {
        return Some(format!("\u{2018}{name}\u{2019} is already the name of something in a formula. Choose another name."));
    }
    if taken.iter().any(|t| t == name) {
        return Some(format!("There is already a variable called \u{2018}{name}\u{2019}."));
    }
    None
}

/// What was typed: a plain number, or a formula.
pub fn entry(spec: &VarSpec, name: &str, text: &str) -> Result<Value, String> {
    let t = text.trim();
    if t.is_empty() {
        return Err("Type a number or a formula.".to_string());
    }
    if let Ok(n) = t.replace(',', ".").parse::<f64>() {
        if !n.is_finite() {
            return Err("That is not a number.".to_string());
        }
        return Ok(json!({ "name": name, "value": num_json(n) }));
    }
    if t.chars().count() > spec.max_chars {
        return Err(format!("A formula can be at most {} characters.", spec.max_chars));
    }
    if mentions(t, name) {
        return Err(format!("\u{2018}{name}\u{2019} cannot follow itself."));
    }
    Ok(json!({ "name": name, "formula": t }))
}

/// What a variable comes to as far as this app can tell: a plain number is itself; a formula is what the hub worked out for
/// the saved version, while the formula is still the one it worked out.
pub fn known_value(var: &Value, evaluated: &[Value]) -> Option<f64> {
    match formula_of(var) {
        None => var.get("value").and_then(Value::as_f64),
        Some(f) => evaluated.iter().find(|e| name_of(e) == name_of(var) && formula_of(e) == Some(f)).and_then(|e| e.get("value")).and_then(Value::as_f64),
    }
}

/// Write a number into the place a link key names: `<step>.<field>`, `<step>.<field>.<i>`, `<step>.params.<name>`, or
/// `<step>.<sketch field>.<rule id>` (a measurement). Range is NOT checked here: the hub refuses an out-of-range linked number
/// naming the variable, which says more than a silent clamp would.
pub fn write_key(doc: &mut Value, key: &str, n: f64) -> bool {
    let mut parts = key.splitn(3, '.');
    let (Some(step), Some(field)) = (parts.next(), parts.next()) else { return false };
    let rest = parts.next();
    let Some(st) = doc.get_mut("ops").and_then(Value::as_array_mut).and_then(|a| a.iter_mut().find(|s| s.get("id").and_then(Value::as_str) == Some(step))) else { return false };
    match rest {
        None => {
            if st.get(field).map(Value::is_number).unwrap_or(false) {
                st[field] = num_json(n);
                return true;
            }
            false
        }
        Some(r) if field == "params" => match st.get_mut("params").and_then(Value::as_object_mut) {
            Some(p) if p.contains_key(r) => {
                p.insert(r.to_string(), num_json(n));
                true
            }
            _ => false,
        },
        Some(r) => {
            let Some(f) = st.get_mut(field) else { return false };
            if let (Some(arr), Ok(i)) = (f.as_array_mut(), r.parse::<usize>()) {
                if i < arr.len() {
                    arr[i] = num_json(n);
                    return true;
                }
                return false;
            }
            if let Some(rule) = f.get_mut("constraints").and_then(Value::as_array_mut).and_then(|a| a.iter_mut().find(|c| c.get("id").and_then(Value::as_str) == Some(r))) {
                if rule.get("value").is_some() {
                    rule["value"] = num_json(n);
                    return true;
                }
            }
            false
        }
    }
}

/// After a variable changes, every number that follows it by its bare name takes the new number at once.
pub fn follow(doc: &mut Value, name: &str, n: f64) {
    let keys: Vec<String> = links(doc).iter().filter(|(_, f)| f.as_str().map(str::trim) == Some(name)).map(|(k, _)| k.clone()).collect();
    for k in keys {
        write_key(doc, &k, n);
    }
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct VariableRow {
    pub name: String,
    /// What is in the box: the number, or the formula.
    pub text: String,
    pub is_formula: bool,
    /// What it comes to: "26", or "Worked out when you save".
    pub value_text: String,
    /// The hub's sentence about it, from the last version it built.
    pub problem: Option<String>,
    /// "Used by 2 numbers".
    pub uses_text: Option<String>,
    pub uses: usize,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct VariablesCard {
    pub title: &'static str,
    pub intro: &'static str,
    pub rows: Vec<VariableRow>,
    pub can_add: bool,
    pub add_label: &'static str,
    pub add_note: Option<String>,
    pub names: Vec<String>,
    /// "+ − × ÷ ^, min max abs round floor ceil sqrt sin cos tan, pi"
    pub help: String,
}

pub fn card(spec: &VarSpec, doc: &Value, evaluated: &[Value]) -> VariablesCard {
    let vars = list(doc);
    let ls = links(doc);
    let rows: Vec<VariableRow> = vars
        .iter()
        .map(|v| {
            let name = name_of(v).to_string();
            let uses = ls.values().filter(|f| f.as_str().map(|f| mentions(f, &name)).unwrap_or(false)).count() + vars.iter().filter(|o| formula_of(o).map(|f| mentions(f, &name)).unwrap_or(false)).count();
            let formula = formula_of(v).map(str::to_string);
            let known = known_value(v, evaluated);
            let same_as_saved = evaluated.iter().find(|e| name_of(e) == name).filter(|e| formula_of(e) == formula.as_deref());
            VariableRow {
                text: formula.clone().unwrap_or_else(|| v.get("value").and_then(Value::as_f64).map(number_text).unwrap_or_default()),
                is_formula: formula.is_some(),
                value_text: known.map(|n| format!("= {}", number_text((n * 1000.0).round() / 1000.0))).unwrap_or_else(|| NOT_WORKED_OUT.to_string()),
                problem: same_as_saved.and_then(|e| e.get("problem")).and_then(Value::as_str).map(str::to_string),
                uses_text: (uses > 0).then(|| if uses == 1 { "Used in 1 place".to_string() } else { format!("Used in {uses} places") }),
                uses,
                name,
            }
        })
        .collect();
    let full = vars.len() >= spec.max_variables;
    VariablesCard {
        title: TITLE,
        intro: INTRO,
        names: rows.iter().map(|r| r.name.clone()).collect(),
        rows,
        can_add: !full,
        add_label: ADD,
        add_note: full.then(|| format!("A design can have at most {} variables.", spec.max_variables)),
        help: format!("Numbers, other variables, + - * / ^ ( ), and {}{}", spec.functions.join(" "), if spec.constants.is_empty() { String::new() } else { format!(", {}", spec.constants.join(" ")) }),
    }
}

/// A chip beside a number that can follow a variable.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct LinkChip {
    /// The form row it belongs to (`size#0`, `height`), or the shape setting's name.
    pub row: String,
    /// "field" for the step's own rows, "shape" for a ready-made shape's settings.
    pub scope: &'static str,
    /// The design's name for the number: `tray1.size.0`.
    pub key: String,
    pub formula: Option<String>,
}
