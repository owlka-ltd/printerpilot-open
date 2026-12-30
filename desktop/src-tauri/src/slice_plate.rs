//! THE PLATE SECTION of the slice screen, in words and rules: which plate of a project, arrange, auto-orient, turn, tip,
//! size and copies.
//!
//! A port of the phone's `SlicePlateSection.swift` (`SlicePlateText`), `SliceFlowModel.sendablePlate` and
//! `SlicePlateOptions` (`HubModelsSlicer.swift`), stage C1 of the CAD/Orca parity plan. Every sentence, every range,
//! WHEN THE PLATE PICKER IS SHOWN and what is sent are decided here; `SlicePlate.tsx` draws.
//!
//! THE RULES THIS FILE KEEPS:
//!
//! * **Nothing here slices.** The section only changes what the Slice button will ask for. `view`, `set`, `reset` and
//!   `learn` are pure: they send nothing to the hub.
//! * **An untouched section sends NO `plate` key.** Only a field the customer CHANGED is sent. That matters twice: an
//!   untouched screen slices byte for byte as before, and the hub has its own rule for a field that is absent (it packs
//!   the plate unless a tip or a turn is asked for, in which case it slices with Arrange OFF so the tip or turn holds),
//!   which an always-sent `arrange: true` would overrule.
//! * **Copies only for a single-object file, a plate number only for a 3MF.** This app only offers Copies for a single
//!   model (the hub copies per build item, so it could copy objects in a project, but a project's copies are set on the
//!   model viewer's Copies, which packs them to fit the bed), and an STL has one plate.
//! * **The plate count is believed only from an all-plates slice**, because that is the only slice that reports how
//!   many the file has.
//! * No brim is added or removed here. Brim is one more setting, and it is the customer's.
//!
//! THREAT MODEL: ACCIDENTS (a plate number past the file's last plate, copies on a project, a stale count). Not a hub
//! that lies: the hub validates the plate options again and its refusal is quoted.

use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};

/// How many plates are offered while the file's real count is not known.
pub const PLATES_OFFERED_UNKNOWN: i64 = 12;
pub const ROTATE_MIN: i64 = -180;
pub const ROTATE_MAX: i64 = 180;
pub const ROTATE_STEP: i64 = 15;
pub const SCALE_MIN: i64 = 10;
pub const SCALE_MAX: i64 = 1000;
pub const SCALE_STEP: i64 = 5;
pub const COPIES_MIN: i64 = 1;
pub const COPIES_MAX: i64 = 100;

pub const SECTION_TITLE: &str = "Plate";
pub const AS_IN_THE_FILE: &str = "As in the file";
pub const RESET_LABEL: &str = "Put the plate back as in the file";
pub const PROJECT_COPIES_NOTE: &str =
    "For copies of a project, use Copies on the model's 3D view: it packs them to fit this bed.";
/// Said under Arrange while a tip or a turn is set: the hub slices unarranged then, whatever the toggle holds. The phone says
/// the same words (`SlicePlateText.arrangeOffWhileTurned`).
pub const ARRANGE_OFF_NOTE: &str = "Off while the model is tipped or turned, so it keeps the angle you set.";
pub const UNKNOWN_COUNT_NOTE: &str =
    "All plates slices every plate and sends the first to the queue. A plate number past the file's last plate will fail, and say so.";

/// What the customer has chosen. The defaults are the HUB'S defaults, so `==  default` means "send nothing".
#[derive(Debug, Clone, PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "camelCase", default)]
pub struct PlateOptions {
    /// 0 = every plate in the file (Orca's `--slice 0`; the hub reports the first). N = only plate N, counted from 1.
    pub plate: i64,
    /// Orca packs the objects onto the plate (`--arrange 1`, the hub's default). Off keeps them where the file puts them.
    pub arrange: bool,
    /// Orca turns each object to the side it prints best on (`--orient 1`). Off by default, as in the hub.
    pub orient: bool,
    /// Degrees. Z turns the part on the plate; X and Y tip it over. The hub applies all three itself (a tip or a turn slices with Arrange off).
    pub rotate_z: i64,
    pub rotate_x: i64,
    pub rotate_y: i64,
    /// Size as a percentage; Orca takes a factor (the hub sends it as a factor, e.g. 1.5, and applies it itself).
    pub scale_percent: i64,
    /// How many of the object to slice (the hub applies it itself, as copies of the object). For a single-object file such as an STL.
    pub copies: i64,
}

impl Default for PlateOptions {
    fn default() -> Self {
        PlateOptions { plate: 0, arrange: true, orient: false, rotate_z: 0, rotate_x: 0, rotate_y: 0, scale_percent: 100, copies: 1 }
    }
}

impl PlateOptions {
    pub fn is_default(&self) -> bool {
        *self == PlateOptions::default()
    }
}

/// What the screen holds and hands back with every call: the options, and how many plates the file has once an
/// all-plates slice has said so.
#[derive(Debug, Clone, Default, PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "camelCase", default)]
pub struct PlateInput {
    pub options: PlateOptions,
    pub known_count: Option<i64>,
}

/// A 3MF project can hold several plates and several objects; an STL/OBJ/STEP is one object.
pub fn is_project(model_path: &str) -> bool {
    model_path.to_lowercase().ends_with(".3mf")
}

/// Plate picker entries: 0 (every plate) then each plate by number. None means "do not show a picker": an STL has one
/// plate, and a 3MF that a slice has shown to have exactly one plate has nothing to choose.
pub fn plate_choices(is_project: bool, known_count: Option<i64>) -> Option<Vec<i64>> {
    if !is_project {
        return None;
    }
    match known_count {
        Some(n) if n > 1 => Some((0..=n).collect()),
        Some(_) => None,
        None => Some((0..=PLATES_OFFERED_UNKNOWN).collect()),
    }
}

pub fn plate_label(n: i64) -> String {
    if n == 0 {
        "All plates".to_string()
    } else {
        format!("Plate {n} only")
    }
}

pub fn degrees(d: i64) -> String {
    format!("{d}°")
}

/// One line saying what the plate controls will do: "As in the file" when nothing changed.
pub fn summary(o: &PlateOptions, is_project: bool) -> String {
    let mut parts: Vec<String> = Vec::new();
    if is_project && o.plate != 0 {
        parts.push(format!("plate {} only", o.plate));
    }
    // While a tip or a turn is set the hub slices unarranged whatever he chose, so his remembered Arrange-off says nothing true.
    if !o.arrange && !(o.rotate_x != 0 || o.rotate_y != 0 || o.rotate_z != 0) {
        parts.push("kept where the file puts it".to_string());
    }
    if o.orient {
        parts.push("auto-oriented".to_string());
    }
    if o.rotate_z != 0 {
        parts.push(format!("turned {}", degrees(o.rotate_z)));
    }
    if o.rotate_x != 0 || o.rotate_y != 0 {
        parts.push(format!("tipped {} on X and {} on Y", degrees(o.rotate_x), degrees(o.rotate_y)));
    }
    if o.scale_percent != 100 {
        parts.push(format!("{}% size", o.scale_percent));
    }
    if !is_project && o.copies > 1 {
        parts.push(format!("{} copies", o.copies));
    }
    let Some(first) = parts.first() else { return AS_IN_THE_FILE.to_string() };
    let mut c = first.chars();
    let head: String = c.next().map(|f| f.to_uppercase().collect::<String>() + c.as_str()).unwrap_or_default();
    std::iter::once(head).chain(parts[1..].iter().cloned()).collect::<Vec<_>>().join(", ")
}

/// The options as they may be SENT: copies only for a single-object file, a plate number only for a 3MF, and never a plate
/// past the last one the file is known to have.
pub fn sendable(input: &PlateInput, is_project: bool) -> PlateOptions {
    let mut o = input.options.clone();
    if is_project {
        o.copies = 1;
    } else {
        o.plate = 0;
    }
    if let Some(n) = input.known_count {
        if o.plate > n {
            o.plate = 0;
        }
    }
    o
}

/// The `plate` object for the request: only what differs from the defaults, None when nothing does. The keys and value
/// types are the phone's (`SlicePlateOptions.wire`), and the hub's `runner.plate_args` takes them: `clone_objects` is
/// sent as a STRING, `scale` as a factor.
pub fn wire(o: &PlateOptions) -> Option<Value> {
    let mut m = Map::new();
    if o.plate != 0 {
        m.insert("plate".into(), json!(o.plate));
    }
    if !o.arrange {
        m.insert("arrange".into(), json!(false));
    }
    if o.orient {
        m.insert("orient".into(), json!(true));
    }
    if o.rotate_z != 0 {
        m.insert("rotate".into(), json!(o.rotate_z));
    }
    if o.rotate_x != 0 {
        m.insert("rotate_x".into(), json!(o.rotate_x));
    }
    if o.rotate_y != 0 {
        m.insert("rotate_y".into(), json!(o.rotate_y));
    }
    if o.scale_percent != 100 {
        m.insert("scale".into(), json!(o.scale_percent as f64 / 100.0));
    }
    if o.copies > 1 {
        m.insert("clone_objects".into(), json!(o.copies.to_string()));
    }
    (!m.is_empty()).then(|| Value::Object(m))
}

/// What a request for `model_path` carries: the `plate` object, or None. Also the plate it asked for (0 = all), which the
/// screen hands back to `learn` with the finished slice.
pub fn for_request(model_path: &str, plate: Option<&PlateInput>) -> (Option<Value>, i64) {
    let Some(input) = plate else { return (None, 0) };
    let o = sendable(input, is_project(model_path));
    (wire(&o), o.plate)
}

/// Put the `plate` object in a request body, when there is one. No object, no key.
pub fn attach(mut body: Value, plate: Option<Value>) -> Value {
    if let Some(p) = plate {
        body["plate"] = p;
    }
    body
}

/// A slice of EVERY plate says how many the file has; that is how the picker learns the real count. A slice of one plate
/// reports only that plate's file, so its count is not believed.
pub fn learn(input: &PlateInput, sent_plate: i64, plate_count: Option<i64>) -> PlateInput {
    let mut out = input.clone();
    if sent_plate == 0 {
        if let Some(n) = plate_count.filter(|n| *n >= 1) {
            out.known_count = Some(n);
        }
    }
    out
}

// ------------------------------------------------------------------------------------- the view

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PlateOption {
    pub value: i64,
    pub label: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PlatePicker {
    pub title: String,
    pub options: Vec<PlateOption>,
    pub value: i64,
    pub note: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PlateToggle {
    /// "arrange" | "orient": the `field` to hand back to `set`.
    pub id: String,
    pub title: String,
    pub on: bool,
    /// Shown greyed out and not changeable. His own choice is still held in the options and comes back with the angle at 0.
    pub disabled: bool,
    pub note: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PlateStepper {
    /// "rotateZ" | "rotateX" | "rotateY" | "scalePercent" | "copies": the `field` to hand back to `set`.
    pub id: String,
    pub title: String,
    pub value: i64,
    pub text: String,
    pub min: i64,
    pub max: i64,
    pub step: i64,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PlateView {
    pub title: String,
    pub summary: String,
    /// The line under the summary, which changes with the fold.
    pub hint_closed: String,
    pub hint_open: String,
    pub picker: Option<PlatePicker>,
    pub toggles: Vec<PlateToggle>,
    pub steppers: Vec<PlateStepper>,
    /// Said instead of the Copies stepper on a project.
    pub copies_note: Option<String>,
    /// The reset button's label, or None when everything is as in the file.
    pub reset: Option<String>,
    /// What the screen keeps and hands back.
    pub input: PlateInput,
}

fn stepper(id: &str, title: &str, value: i64, text: String, min: i64, max: i64, step: i64) -> PlateStepper {
    PlateStepper { id: id.to_string(), title: title.to_string(), value, text, min, max, step }
}

/// The section for `model_path`. `input` None is a screen that has not been touched.
pub fn view(model_path: &str, input: Option<&PlateInput>) -> PlateView {
    let input = input.cloned().unwrap_or_default();
    let project = is_project(model_path);
    let o = &input.options;
    let picker = plate_choices(project, input.known_count).map(|choices| PlatePicker {
        title: "Which plate".to_string(),
        options: choices.iter().map(|n| PlateOption { value: *n, label: plate_label(*n) }).collect(),
        value: o.plate,
        note: match input.known_count {
            None => UNKNOWN_COUNT_NOTE.to_string(),
            Some(n) => format!("This file has {n} plates. All plates sends the first to the queue."),
        },
    });
    let turned = o.rotate_x != 0 || o.rotate_y != 0 || o.rotate_z != 0;
    let toggles = vec![
        PlateToggle {
            id: "arrange".into(),
            title: "Arrange on the plate".into(),
            on: o.arrange && !turned,
            disabled: turned,
            note: if turned { ARRANGE_OFF_NOTE } else if o.arrange { "Orca packs the objects onto the plate." } else { "The objects stay exactly where the file puts them." }.into(),
        },
        PlateToggle {
            id: "orient".into(),
            title: "Auto-orient".into(),
            on: o.orient,
            disabled: false,
            note: "Orca turns each object onto the side it prints best on.".into(),
        },
    ];
    let mut steppers = vec![
        stepper("rotateZ", "Turn on the plate", o.rotate_z, degrees(o.rotate_z), ROTATE_MIN, ROTATE_MAX, ROTATE_STEP),
        stepper("rotateX", "Tip forward (X)", o.rotate_x, degrees(o.rotate_x), ROTATE_MIN, ROTATE_MAX, ROTATE_STEP),
        stepper("rotateY", "Tip sideways (Y)", o.rotate_y, degrees(o.rotate_y), ROTATE_MIN, ROTATE_MAX, ROTATE_STEP),
        stepper("scalePercent", "Size", o.scale_percent, format!("{}%", o.scale_percent), SCALE_MIN, SCALE_MAX, SCALE_STEP),
    ];
    let copies_note = if project {
        Some(PROJECT_COPIES_NOTE.to_string())
    } else {
        steppers.push(stepper("copies", "Copies", o.copies, o.copies.to_string(), COPIES_MIN, COPIES_MAX, 1));
        None
    };
    PlateView {
        title: SECTION_TITLE.to_string(),
        summary: summary(o, project),
        hint_closed: "Click to arrange, orient, rotate or resize".to_string(),
        hint_open: format!("Arrange, orient, rotate, size{}", if project { " and which plate" } else { " and copies" }),
        picker,
        toggles,
        steppers,
        copies_note,
        reset: (!o.is_default()).then(|| RESET_LABEL.to_string()),
        input,
    }
}

/// Change one field. The value is clamped into the field's range, so a stepper held past its end stops there. A field
/// this does not know changes nothing. Pure: nothing is sent.
pub fn set(model_path: &str, input: Option<&PlateInput>, field: &str, value: i64) -> PlateView {
    let mut input = input.cloned().unwrap_or_default();
    let top = input.known_count.filter(|n| *n >= 1).unwrap_or(PLATES_OFFERED_UNKNOWN);
    let o = &mut input.options;
    match field {
        "plate" => o.plate = value.clamp(0, top),
        "arrange" => o.arrange = value != 0,
        "orient" => o.orient = value != 0,
        "rotateZ" => o.rotate_z = value.clamp(ROTATE_MIN, ROTATE_MAX),
        "rotateX" => o.rotate_x = value.clamp(ROTATE_MIN, ROTATE_MAX),
        "rotateY" => o.rotate_y = value.clamp(ROTATE_MIN, ROTATE_MAX),
        "scalePercent" => o.scale_percent = value.clamp(SCALE_MIN, SCALE_MAX),
        "copies" => o.copies = value.clamp(COPIES_MIN, COPIES_MAX),
        _ => {}
    }
    view(model_path, Some(&input))
}

/// "Put the plate back as in the file". What is known about the file's plates stays known.
pub fn reset(model_path: &str, input: Option<&PlateInput>) -> PlateView {
    let known_count = input.and_then(|i| i.known_count);
    view(model_path, Some(&PlateInput { options: PlateOptions::default(), known_count }))
}

#[cfg(test)]
mod tests;
