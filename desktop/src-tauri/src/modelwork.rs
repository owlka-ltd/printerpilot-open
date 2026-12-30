//! MODEL WORK, in words: what is inside a model in the Library, and the changes the hub can make to a 3MF
//! (stretch a part along an axis, cut a hex or round hole in it).
//!
//! The screen behind the hub's `POST /v1/cad/model/inspect` and `POST /v1/cad/model/edit`. These were hub verbs with
//! no door: nothing called them. Every sentence, number and default is decided here; `Models.tsx` draws.
//!
//! THE RULES THIS FILE KEEPS, the ones `slicing.rs`, `queue.rs`, `jobs.rs` and `printer_detail.rs` keep:
//!
//! * **Nothing is drawn that the hub did not report.** A part's size, faces, volume, colours and watertightness are
//!   read off the hub's report. A part with no volume says "Not given" (the hub withholds the volume of a part with
//!   gaps) rather than a number. No parts are invented for a model the hub could not read.
//! * **A refusal is quoted, not diagnosed.** These verbs refuse a great deal on purpose: a hole wider than the part, a
//!   stretch band through a hole, a hand-painted triangle it cannot place. Those sentences are the product's voice and
//!   pass through untouched, `reason` then `fix`, however long they are (`hub::refusal`, `HubError`'s Display).
//! * **A failing part does not take the screen.** The Library list, the inspection, and each PART of an inspection are
//!   separate answers. One part the app cannot read is a row that says so; the others still draw.
//! * **The webview computes no numbers.** It holds what was typed as TEXT and sends it here; this file reads it,
//!   refuses what is not a number, and builds the request. The webview never turns "7.8" into 7.8.
//!
//! WHAT THIS SCREEN DOES NOT DO, deliberately:
//!
//! * It never touches a printer. Neither route addresses one (the hub's own contract), and the only routes this file
//!   knows are `GET /v1/library`, `POST /v1/cad/model/inspect` and `POST /v1/cad/model/edit`.
//! * It does not ask for the "object" frame. Sizes are as the model sits on the build plate, which is what prints.
//! * It offers no `rotation_deg`, `attach_tolerance_mm` or an explicit stretch zone (only the hub's automatic choice
//!   and "the whole region"). Each is reachable from the hub's API; each is a larger form than this screen's first
//!   version, and a wrong value for any of them is a refusal in the hub's words, not damage.
//! * It cannot edit an STL. The hub refuses it (an STL has no separate parts or colours to keep), so the screen does
//!   not offer an edit for one rather than offer a button that can only fail.
//!
//! COST. Inspect and edit run in a sandbox on the hub's Mac under a lock, up to 120 s, behind any other model job.
//! So nothing here runs on load, on a timer, on a retry or on a change of choice: inspect begins at a click on a
//! model, edit at a click on "Make the change". The app waits `MODEL_JOB_WAIT` for the answer (see `Hub::patient`)
//! because giving up at the ordinary 15 s would tell the customer it failed while the hub went on to save the edit.

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::time::Duration;

/// How long the app waits for ONE model answer. The hub stops a job at 120 s and runs one at a time, so a request
/// can wait out another job (up to 120 s) and then run for its own (up to 120 s): 240 s, with room to spare.
pub const MODEL_JOB_WAIT: Duration = Duration::from_secs(300);
/// The most steps the hub takes in one edit (`meshwork.MAX_STEPS`). The screen stops offering "Add a change" here;
/// the hub still refuses a ninth in its own words, which is the real limit.
pub const MAX_STEPS: usize = 8;

// ------------------------------------------------------------------------------------- words

pub const LIBRARY_EMPTY_TITLE: &str = "No models yet";
pub const LIBRARY_EMPTY_MESSAGE: &str = "Add a 3MF or STL model to your PrinterPilot Library, then come back to look inside it.";
pub const STL_CANNOT_EDIT: &str = "Only a 3MF model can be changed here, because an STL has no separate parts or colours to keep.";

/// Said when a Bambu Studio newer than Orca's command line saved the file. Word for word the hub's own sentence
/// (`model_import._describe`), with the version filled in; a test reads it back out of the hub's own summary.
pub fn slicer_note(version: &str) -> String {
    format!("Saved by a newer Bambu Studio ({version}) than Orca's command line accepts; it needs a version stamp before slicing.")
}

pub fn others_note(n: usize) -> String {
    let (these, are) = if n == 1 { ("1 other item", "is") } else { (&*format!("{n} other items"), "are") };
    format!("{these} in your Library {are} not listed: only STL and 3MF models can be looked inside.")
}

// ------------------------------------------------------------------------------------- the wire

/// `GET /v1/library`. Each item is decoded on its own, so one the app cannot read is counted and the rest are listed.
#[derive(Debug, Clone, Deserialize, Serialize, Default)]
pub struct WireLibrary {
    #[serde(default)]
    pub items: Vec<Value>,
}

#[derive(Debug, Clone, Deserialize, Serialize, Default)]
pub struct WireItem {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub detail: Option<String>,
    #[serde(default)]
    pub path: Option<String>,
}

#[derive(Debug, Clone, Deserialize, Serialize, Default)]
pub struct WireBbox {
    #[serde(default)]
    pub min: Vec<f64>,
    #[serde(default)]
    pub max: Vec<f64>,
    #[serde(default)]
    pub size: Vec<f64>,
}

#[derive(Debug, Clone, Deserialize, Serialize, Default)]
pub struct WireColourUse {
    #[serde(default)]
    pub triangles: Option<u64>,
    #[serde(default)]
    pub area_plate_mm2: Option<f64>,
    #[serde(default)]
    pub colour: Option<String>,
}

#[derive(Debug, Clone, Deserialize, Serialize, Default)]
pub struct WirePart {
    #[serde(default)]
    pub index: Option<u64>,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub role: String,
    #[serde(default)]
    pub printable: Option<bool>,
    #[serde(default)]
    pub triangles: Option<u64>,
    #[serde(default)]
    pub bbox_plate_mm: Option<WireBbox>,
    #[serde(default)]
    pub watertight: Option<bool>,
    #[serde(default)]
    pub open_edges: u64,
    #[serde(default)]
    pub non_manifold_edges: u64,
    #[serde(default)]
    pub inconsistent_edges: u64,
    #[serde(default)]
    pub volume_plate_mm3: Option<f64>,
    #[serde(default)]
    pub extruder: Option<u64>,
    #[serde(default)]
    pub colour: Option<String>,
    #[serde(default)]
    pub colours_used: BTreeMap<String, WireColourUse>,
    #[serde(default)]
    pub area_is_approximate: bool,
    #[serde(default)]
    pub split_painted_triangles: u64,
}

#[derive(Debug, Clone, Deserialize, Serialize, Default)]
pub struct WireReport {
    #[serde(default)]
    pub file: String,
    #[serde(default)]
    pub frame: Option<String>,
    #[serde(default)]
    pub format: Option<String>,
    #[serde(default)]
    pub saved_by: Option<String>,
    #[serde(default)]
    pub slicer_version: Option<String>,
    #[serde(default)]
    pub slicer_cli_would_refuse: bool,
    #[serde(default)]
    pub title: Option<String>,
    #[serde(default)]
    pub part_count: Option<u64>,
    #[serde(default)]
    pub printing_part_count: Option<u64>,
    #[serde(default)]
    pub bbox_plate_mm: Option<WireBbox>,
    #[serde(default)]
    pub triangles: Option<u64>,
    #[serde(default)]
    pub all_watertight: Option<bool>,
    #[serde(default)]
    pub volume_plate_mm3: Option<f64>,
    #[serde(default)]
    pub filament_colours: Vec<String>,
    #[serde(default)]
    pub colours_used: BTreeMap<String, WireColourUse>,
    /// Decoded one at a time (`part_row`), so a part the app cannot read is a row that says so.
    #[serde(default)]
    pub parts: Vec<Value>,
    #[serde(default)]
    pub warnings: Vec<String>,
    #[serde(default)]
    pub notes: Vec<String>,
}

#[derive(Debug, Clone, Deserialize, Serialize, Default)]
pub struct WireInspect {
    #[serde(default)]
    pub report: Option<WireReport>,
}

#[derive(Debug, Clone, Deserialize, Serialize, Default)]
pub struct WireMoved {
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub shift_plate_mm: Option<f64>,
}

#[derive(Debug, Clone, Deserialize, Serialize, Default)]
pub struct WireStep {
    #[serde(default)]
    pub op: String,
    #[serde(default)]
    pub part: Option<u64>,
    #[serde(default)]
    pub axis: String,
    // ---- a stretch
    #[serde(default)]
    pub factor: Option<f64>,
    #[serde(default)]
    pub zone_plate_mm: Vec<f64>,
    #[serde(default)]
    pub moved: Vec<WireMoved>,
    // ---- a hole
    #[serde(default)]
    pub shape: Option<String>,
    #[serde(default)]
    pub size_mm: Option<f64>,
    #[serde(default)]
    pub entry_plate_mm: Option<f64>,
    #[serde(default)]
    pub end_plate_mm: Option<f64>,
    #[serde(default)]
    pub depth_plate_mm: Option<f64>,
    #[serde(default)]
    pub volume_removed_plate_mm3: Option<f64>,
    #[serde(default)]
    pub warnings: Vec<String>,
}

#[derive(Debug, Clone, Deserialize, Serialize, Default)]
pub struct WireEdit {
    #[serde(default)]
    pub model: Option<Value>,
    #[serde(default)]
    pub steps: Vec<Value>,
    #[serde(default)]
    pub report: Option<WireReport>,
    #[serde(default)]
    pub notes: Vec<String>,
}

// ------------------------------------------------------------------------------------- numbers, as words

/// 208436 -> "208,436".
pub fn thousands(n: u64) -> String {
    let s = n.to_string();
    let mut out = String::new();
    for (i, c) in s.chars().enumerate() {
        if i > 0 && (s.len() - i) % 3 == 0 {
            out.push(',');
        }
        out.push(c);
    }
    out
}

fn mm(v: f64) -> String {
    format!("{v:.1}")
}

/// [120.0, 162.648, 10.554] -> "120.0 × 162.6 × 10.6 mm". None when the hub did not give three numbers.
pub fn size_text(size: &[f64]) -> Option<String> {
    (size.len() == 3 && size.iter().all(|v| v.is_finite())).then(|| format!("{} × {} × {} mm", mm(size[0]), mm(size[1]), mm(size[2])))
}

pub(crate) fn volume_text(mm3: f64) -> String {
    format!("{:.1} cm³", mm3 / 1000.0)
}

fn area_text(mm2: f64) -> String {
    format!("{:.1} cm²", mm2 / 100.0)
}

/// Where a part lies on the plate, so a hole's centre can be read off: "x 68.0 to 188.0 · y 46.7 to 209.3 · z 0.0 to 6.9 mm".
pub fn bounds_text(b: &WireBbox) -> Option<String> {
    (b.min.len() == 3 && b.max.len() == 3 && b.min.iter().chain(b.max.iter()).all(|v| v.is_finite())).then(|| {
        ["x", "y", "z"].iter().enumerate().map(|(i, a)| format!("{a} {} to {}", mm(b.min[i]), mm(b.max[i]))).collect::<Vec<_>>().join(" · ") + " mm"
    })
}

pub(crate) fn plural(n: u64, one: &str, many: &str) -> String {
    format!("{} {}", thousands(n), if n == 1 { one } else { many })
}

/// A colour the webview will paint. Only `#RRGGBB` passes: the webview puts this in a style, and a value the hub
/// should never send must not reach one.
pub fn clean_colour(c: &Option<String>) -> Option<String> {
    let c = c.as_deref()?;
    (c.len() == 7 && c.starts_with('#') && c[1..].chars().all(|h| h.is_ascii_hexdigit())).then(|| c.to_uppercase())
}

/// What the customer is told when the app stopped waiting for an EDIT. The hub is not told to stop: it may well finish and
/// save the new model, and a retry made now would make a second one.
pub const EDIT_NO_ANSWER: &str = "The hub did not answer in time, and it may still be working on the change. Look in your Library before trying again: if it finishes, the new model appears there.";

/// Every other failure of an edit is the hub's own sentence, untouched.
pub fn edit_failed(e: String) -> String {
    if e == crate::hub::NO_ANSWER_IN_TIME {
        EDIT_NO_ANSWER.to_string()
    } else {
        e
    }
}

// ------------------------------------------------------------------------------------- the library view

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ModelChoice {
    pub id: String,
    pub name: String,
    /// "3MF" or "STL"; empty when the hub gave no file to read it from.
    pub format: String,
    /// The hub's own words about the file ("3MF file, 4 MB. In your PrinterPilot folder...").
    pub detail: String,
    /// Why this model cannot be looked inside, in the hub's words; None when it can.
    pub problem: Option<String>,
    /// Where the hub keeps the file, as the hub's Library said ("" when it gave none). The fuse routes address a file by
    /// this path; it is a place on the hub's computer, not a secret.
    pub path: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Empty {
    pub title: String,
    pub message: String,
}

/// A design in the Library. `id` is the DESIGN's own id (the hub's `design-` prefix removed), which the workbench opens.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct DesignChoice {
    pub id: String,
    pub name: String,
    pub detail: String,
    pub open_label: &'static str,
}

/// The hub's prefix on a design's Library id (`library.DESIGN_PREFIX`).
pub const DESIGN_PREFIX: &str = "design-";

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LibraryView {
    pub count_text: String,
    pub models: Vec<ModelChoice>,
    /// STEP files in the Library: a CAD drawing, not a mesh, so they are not looked inside, but each can be made printable
    /// (`modelpick::STEP_WORDS`). Listed on their own, not counted in `others_note`, as the phone does.
    pub step_files: Vec<ModelChoice>,
    /// The designs made in PrinterPilot (the hub lists each as a `project`): they open in the step workbench, not here.
    pub designs: Vec<DesignChoice>,
    pub others_note: Option<String>,
    /// Items the hub listed that this app could not read: said, never silently dropped.
    pub unreadable_note: Option<String>,
    pub empty: Option<Empty>,
}

// ---------------------------------------------------------------- which Library model is this print?

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum ModelMatch {
    /// One Library model: the hub's own link to the print's source, or the one that carries the print's file name.
    /// `scale` is the fraction the print was made at (0.6 = 60%) when the hub knows it, so the screen can say "Printed at 60%".
    One { model: ModelChoice, scale: Option<f64> },
    /// No model is linked, but the hub KEPT the print's own G-code: open that in Make's file view (its picture, layers
    /// and the settings it was sliced with) with a quiet "Original model not found yet" and a "Find the original" door.
    /// `source_sentence` is the hub's own words on why no model is linked (shown, never replaced by ours).
    #[serde(rename_all = "camelCase")]
    KeptFile { path: String, name: String, source_sentence: Option<String> },
    /// Nothing to open: an older hub, no file name, or a file the hub no longer has. Said in words. It is NOT reachable
    /// from the render click when the hub holds a kept file.
    Unsure { sentence: String },
    /// The hub is still getting this print's files from the printer: the hub's own sentence, and the screen asks again.
    Fetching { sentence: String },
}

/// The decision for a running print, given what the hub said about its kept files (`None`: an older hub, or the route
/// failed). Order: (a) the hub's linked source model, if it is in the Library; (b) the hub is still fetching the file;
/// (c) exactly one Library model with the print's file name; (d) the hub's KEPT G-code, so the click always opens
/// something; (e) only now a sentence (the hub's own about the missing source, else ours).
pub fn decide_model_for_print(file: &str, hub: Option<&serde_json::Value>, library: &LibraryView) -> ModelMatch {
    let text = |v: Option<&serde_json::Value>| v.and_then(|x| x.as_str()).filter(|s| !s.is_empty()).map(str::to_string);
    if let Some(h) = hub {
        if let Some(id) = text(h.pointer("/source/library_id")) {
            if let Some(m) = library.models.iter().find(|m| m.id == id && m.problem.is_none()) {
                let scale = h.pointer("/source/scale").and_then(|x| x.as_f64()).filter(|s| s.is_finite() && *s > 0.0);
                return ModelMatch::One { model: m.clone(), scale };
            }
        }
        let state = h.pointer("/gcode/state").and_then(|x| x.as_str()).unwrap_or("");
        if matches!(state, "queued" | "fetching" | "waiting") {
            let sentence = text(h.pointer("/gcode/sentence")).unwrap_or_else(|| "Getting this print's file from the printer.".to_string());
            return ModelMatch::Fetching { sentence };
        }
    }
    let by_name = match_print(file, library);
    if let (ModelMatch::Unsure { .. }, Some(h)) = (&by_name, hub) {
        let kept = h.pointer("/gcode/state").and_then(|x| x.as_str()) == Some("kept");
        if let (true, Some(path)) = (kept, text(h.pointer("/gcode/path"))) {
            let name = text(h.pointer("/gcode/name")).unwrap_or_else(|| crate::jobs::print_name::stem(&path));
            return ModelMatch::KeptFile { path, name, source_sentence: text(h.get("source_sentence")) };
        }
        if let Some(sentence) = text(h.get("source_sentence")) {
            return ModelMatch::Unsure { sentence };
        }
        // The hub could have kept the file but did not, for a reason the person can act on (the Mac is low on disk, the
        // file is too big, the copy failed): say THAT as well, or the only reason shown is the Library name match and they
        // go looking in the wrong place (a Mac under 20 GB free showed only "No model in your Library").
        let state = h.pointer("/gcode/state").and_then(|x| x.as_str()).unwrap_or("");
        if let (true, Some(why), ModelMatch::Unsure { sentence }) =
            (matches!(state, "no_room" | "too_big" | "failed"), text(h.pointer("/gcode/sentence")), &by_name)
        {
            return ModelMatch::Unsure { sentence: format!("{sentence} {why}") };
        }
    }
    by_name
}

/// The model a running print was made from, by its file name alone: the print's file and a Library model must have the
/// SAME name once the folder and the extension (`.gcode`, `.3mf`, `.stl`) are dropped and case is ignored. A slicer
/// renames files as it likes, so most prints will not match, and then this says so rather than picking the nearest.
pub fn match_print(file: &str, library: &LibraryView) -> ModelMatch {
    let want = crate::jobs::print_name::stem(file).to_lowercase();
    if want.is_empty() {
        return ModelMatch::Unsure {
            sentence: "The printer has not said which file it is printing, so I cannot tell which model it was made from.".to_string(),
        };
    }
    let hits: Vec<&ModelChoice> = library
        .models
        .iter()
        .filter(|m| m.problem.is_none() && crate::jobs::print_name::stem(&m.name).to_lowercase() == want)
        .collect();
    match hits.as_slice() {
        [one] => ModelMatch::One { model: (*one).clone(), scale: None },
        [] => ModelMatch::Unsure {
            sentence: format!(
                "No model in your Library has the same name as this print's file ({file}), so I cannot tell which one it was made from."
            ),
        },
        many => ModelMatch::Unsure {
            sentence: format!(
                "{} models in your Library have the same name as this print's file ({file}), so I will not guess between them.",
                many.len()
            ),
        },
    }
}

/// A STEP file by its name, as the phone's `ModelWork.isStep` tells one: `.step` or `.stp`, any case.
pub(crate) fn is_step(path: &str) -> bool {
    let p = path.to_ascii_lowercase();
    p.ends_with(".step") || p.ends_with(".stp")
}

pub(crate) fn format_of(path: &str) -> Option<&'static str> {
    let p = path.to_ascii_lowercase();
    if p.ends_with(".3mf") {
        Some("3MF")
    } else if p.ends_with(".stl") {
        Some("STL")
    } else {
        None
    }
}

/// The models of the Library that can be looked inside, in the hub's order, and a sentence for what is not listed.
pub fn library_view(raw: &Value) -> Result<LibraryView, String> {
    let w: WireLibrary = serde_json::from_value(raw.clone()).map_err(|_| "The hub's Library list could not be read. Try again in a moment.".to_string())?;
    if raw.get("items").and_then(Value::as_array).is_none() {
        return Err("The hub's Library list could not be read: it did not say what is in the Library.".to_string());
    }
    let (mut models, mut others, mut unreadable) = (Vec::new(), 0usize, 0usize);
    let mut step_files: Vec<ModelChoice> = Vec::new();
    let mut designs: Vec<DesignChoice> = Vec::new();
    for item in &w.items {
        let Ok(it) = serde_json::from_value::<WireItem>(item.clone()) else {
            unreadable += 1;
            continue;
        };
        if it.id.is_empty() {
            unreadable += 1;
            continue;
        }
        if it.kind == "project" {
            if let Some(design) = it.id.strip_prefix(DESIGN_PREFIX).filter(|d| !d.is_empty()) {
                designs.push(DesignChoice { id: design.to_string(), name: it.name.clone(), detail: it.detail.clone().unwrap_or_default(), open_label: "Open the steps" });
                continue;
            }
        }
        if it.kind != "model" {
            others += 1;
            continue;
        }
        let detail = it.detail.clone().unwrap_or_default();
        match it.path.as_deref() {
            // A model whose file has gone stays in the Library with no path. It is listed, in the hub's own words about it,
            // and cannot be opened: a model the app hides is a model the customer thinks is lost.
            None | Some("") => models.push(ModelChoice {
                id: it.id,
                name: it.name,
                format: String::new(),
                problem: Some(if detail.is_empty() { "The hub did not give a file for this model.".to_string() } else { detail.clone() }),
                detail,
                path: String::new(),
            }),
            Some(path) if is_step(path) => {
                step_files.push(ModelChoice { id: it.id, name: it.name, format: "STEP".to_string(), detail, problem: None, path: path.to_string() })
            }
            Some(path) => match format_of(path) {
                Some(f) => models.push(ModelChoice { id: it.id, name: it.name, format: f.to_string(), detail, problem: None, path: path.to_string() }),
                None => others += 1,
            },
        }
    }
    let usable = models.iter().filter(|m| m.problem.is_none()).count();
    let empty = (models.is_empty() && step_files.is_empty()).then(|| Empty { title: LIBRARY_EMPTY_TITLE.to_string(), message: LIBRARY_EMPTY_MESSAGE.to_string() });
    Ok(LibraryView {
        count_text: match usable {
            0 => "No models to look inside".to_string(),
            1 => "1 model you can look inside".to_string(),
            n => format!("{n} models you can look inside"),
        },
        models,
        step_files,
        designs,
        others_note: (others > 0).then(|| others_note(others)),
        unreadable_note: (unreadable > 0)
            .then(|| format!("{} in the hub's Library list could not be read, so {} not shown.", plural(unreadable as u64, "item", "items"), if unreadable == 1 { "it is" } else { "they are" })),
        empty,
    })
}

// ------------------------------------------------------------------------------------- the inspection

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Tile {
    pub id: String,
    pub label: String,
    pub value: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ColourRow {
    /// "Extruder 2", or "No colour assigned".
    pub label: String,
    pub colour: Option<String>,
    /// "10.6 cm²". Empty when the hub gave none.
    pub area: String,
    pub faces: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PartRow {
    pub index: Option<u64>,
    pub name: String,
    /// Said only for what is NOT an ordinary printed part: "Modifier", "Not printed".
    pub role: Option<String>,
    pub size: Option<String>,
    pub bounds: Option<String>,
    pub faces: Option<String>,
    pub volume: String,
    pub watertight: Option<bool>,
    /// "4 open edges, 1 edge shared by more than two faces": what the hub counted, when it is not watertight.
    pub gaps: Option<String>,
    pub extruder: Option<String>,
    pub colour: Option<String>,
    pub colours: Vec<ColourRow>,
    /// "Areas are approximate: 2 hand-painted triangles."
    pub approximate: Option<String>,
    /// The app could not read this one part. The others are drawn.
    pub unreadable: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FormChoice {
    pub value: String,
    pub label: String,
    pub colour: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AxisChoice {
    pub value: String,
    pub label: String,
    /// The two SIDEWAYS axes of a hole along this one, in the order the hub wants its centre: "Position along y (mm)".
    pub across_label: String,
    pub up_label: String,
}

/// What the edit form offers, all of it from this model's own report.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct EditForm {
    pub max_steps: usize,
    pub parts: Vec<FormChoice>,
    pub axes: Vec<AxisChoice>,
    pub extruders: Vec<FormChoice>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct InspectView {
    pub title: String,
    pub subtitle: Option<String>,
    pub frame_note: String,
    pub tiles: Vec<Tile>,
    pub colours: Vec<ColourRow>,
    pub parts: Vec<PartRow>,
    /// The hub's own warnings and notes, word for word.
    pub warnings: Vec<String>,
    pub notes: Vec<String>,
    pub slicer_note: Option<String>,
    /// Some when this model can be changed: only a 3MF, and only when it has a part the hub will cut or stretch.
    pub edit: Option<EditForm>,
    /// Said instead of an edit form when there is none.
    pub cannot_edit: Option<String>,
}

fn colour_rows(map: &BTreeMap<String, WireColourUse>) -> Vec<ColourRow> {
    let mut keys: Vec<&String> = map.keys().collect();
    // Extruders in number order; anything that is not a number ("unassigned") after them.
    keys.sort_by_key(|k| (k.parse::<u64>().map_or((1, 0), |n| (0, n)), (*k).clone()));
    keys.into_iter()
        .map(|k| {
            let u = &map[k];
            ColourRow {
                label: match k.parse::<u64>() {
                    Ok(n) => format!("Extruder {n}"),
                    Err(_) if k == "unassigned" => "No colour assigned".to_string(),
                    Err(_) => k.clone(),
                },
                colour: clean_colour(&u.colour),
                area: u.area_plate_mm2.filter(|v| v.is_finite()).map(area_text).unwrap_or_default(),
                faces: u.triangles.map(|t| plural(t, "face", "faces")).unwrap_or_default(),
            }
        })
        .collect()
}

fn role_word(role: &str, printable: Option<bool>) -> Option<String> {
    let base = match role {
        "normal_part" | "" => None,
        "negative_part" => Some("Negative part".to_string()),
        "modifier" => Some("Modifier".to_string()),
        "support_blocker" => Some("Support blocker".to_string()),
        "support_enforcer" => Some("Support enforcer".to_string()),
        other => Some({
            let t = other.replace('_', " ");
            let mut c = t.chars();
            c.next().map(|f| f.to_uppercase().collect::<String>() + c.as_str()).unwrap_or_default()
        }),
    };
    match (base, printable) {
        (None, Some(false)) => Some("Not printed".to_string()),
        (b, _) => b,
    }
}

/// One part, or a row that says this one could not be read.
pub fn part_row(raw: &Value, position: usize) -> PartRow {
    let blank = |name: String, why: String| PartRow {
        index: None,
        name,
        role: None,
        size: None,
        bounds: None,
        faces: None,
        volume: String::new(),
        watertight: None,
        gaps: None,
        extruder: None,
        colour: None,
        colours: Vec::new(),
        approximate: None,
        unreadable: Some(why),
    };
    let fallback = raw.get("name").and_then(Value::as_str).map(str::to_string).unwrap_or_else(|| format!("Part {}", position + 1));
    let p: WirePart = match serde_json::from_value(raw.clone()) {
        Ok(p) => p,
        Err(e) => return blank(fallback, format!("The hub's report on this part could not be read ({e}). The other parts are shown.")),
    };
    let mut gaps = Vec::new();
    if p.open_edges > 0 {
        gaps.push(plural(p.open_edges, "open edge", "open edges"));
    }
    if p.non_manifold_edges > 0 {
        gaps.push(format!("{} shared by more than two faces", plural(p.non_manifold_edges, "edge", "edges")));
    }
    if p.inconsistent_edges > 0 {
        gaps.push(format!("{} turned the wrong way", plural(p.inconsistent_edges, "face", "faces")));
    }
    PartRow {
        index: p.index,
        name: if p.name.is_empty() { fallback } else { p.name.clone() },
        role: role_word(&p.role, p.printable),
        size: p.bbox_plate_mm.as_ref().and_then(|b| size_text(&b.size)),
        bounds: p.bbox_plate_mm.as_ref().and_then(bounds_text),
        faces: p.triangles.map(|t| plural(t, "face", "faces")),
        // The hub gives a volume only for a watertight part. Absent is "Not given", not zero.
        volume: p.volume_plate_mm3.filter(|v| v.is_finite()).map(volume_text).unwrap_or_else(|| "Not given".to_string()),
        watertight: p.watertight,
        gaps: (!gaps.is_empty()).then(|| gaps.join(", ")),
        extruder: p.extruder.map(|e| format!("Extruder {e}")),
        colour: clean_colour(&p.colour),
        colours: colour_rows(&p.colours_used),
        approximate: (p.area_is_approximate).then(|| match p.split_painted_triangles {
            0 => "Areas are approximate.".to_string(),
            n => format!("Areas are approximate: {} hand-painted.", plural(n, "triangle is", "triangles are")),
        }),
        unreadable: None,
    }
}

fn axes() -> Vec<AxisChoice> {
    // A hole along an axis is placed by the other two, in ascending axis order: the hub's `at=(u, v)`.
    [("x", "x", "y", "z"), ("y", "y", "x", "z"), ("z", "z (height)", "x", "y")]
        .iter()
        .map(|(v, label, u, w)| AxisChoice {
            value: v.to_string(),
            label: label.to_string(),
            across_label: format!("Centre along {u} (mm)"),
            up_label: format!("Centre along {w} (mm)"),
        })
        .collect()
}

fn edit_form(r: &WireReport) -> Option<EditForm> {
    let parts: Vec<FormChoice> = r
        .parts
        .iter()
        .filter_map(|raw| serde_json::from_value::<WirePart>(raw.clone()).ok())
        .filter(|p| p.role == "normal_part" && p.printable != Some(false))
        .filter_map(|p| p.index.map(|i| FormChoice { value: i.to_string(), label: format!("{i}. {}", p.name), colour: None }))
        .collect();
    if parts.is_empty() {
        return None;
    }
    let extruders = r
        .filament_colours
        .iter()
        .enumerate()
        .map(|(i, c)| FormChoice {
            value: (i + 1).to_string(),
            label: match clean_colour(&Some(c.clone())) {
                Some(hex) => format!("Extruder {} ({hex})", i + 1),
                None => format!("Extruder {}", i + 1),
            },
            colour: clean_colour(&Some(c.clone())),
        })
        .collect();
    Some(EditForm { max_steps: MAX_STEPS, parts, axes: axes(), extruders })
}

/// What the hub's report says, drawn. `model_name` is the Library's name for the model, the title if the report has none.
pub fn inspect_view(raw: &Value, model_name: &str) -> Result<InspectView, String> {
    let w: WireInspect = serde_json::from_value(raw.clone()).map_err(|_| "The hub's report on this model could not be read. Try again in a moment.".to_string())?;
    let r = w.report.ok_or_else(|| "The hub's report on this model could not be read: it sent no report.".to_string())?;
    report_view(&r, model_name)
}

fn report_view(r: &WireReport, model_name: &str) -> Result<InspectView, String> {
    let mut tiles = Vec::new();
    if let Some(n) = r.part_count {
        let value = match r.printing_part_count {
            Some(p) if p != n => format!("{p} print, {n} in all"),
            _ => n.to_string(),
        };
        tiles.push(Tile { id: "parts".into(), label: if n == 1 { "Part".into() } else { "Parts".into() }, value });
    }
    if let Some(s) = r.bbox_plate_mm.as_ref().and_then(|b| size_text(&b.size)) {
        tiles.push(Tile { id: "size".into(), label: "Size".into(), value: s });
    }
    if let Some(t) = r.triangles {
        tiles.push(Tile { id: "faces".into(), label: "Faces".into(), value: thousands(t) });
    }
    match (r.all_watertight, r.volume_plate_mm3.filter(|v| v.is_finite())) {
        (_, Some(v)) => tiles.push(Tile { id: "volume".into(), label: "Volume".into(), value: volume_text(v) }),
        // The hub gives no total volume when a part has gaps. Said, not left blank and not guessed.
        (Some(false), None) => tiles.push(Tile { id: "volume".into(), label: "Volume".into(), value: "Not given".into() }),
        (_, None) => {}
    }
    match r.all_watertight {
        Some(true) => tiles.push(Tile { id: "watertight".into(), label: "Watertight".into(), value: "Every part is watertight".into() }),
        Some(false) => tiles.push(Tile { id: "watertight".into(), label: "Watertight".into(), value: "Some parts are not watertight".into() }),
        None => {}
    }
    let format = r.format.as_deref().unwrap_or("");
    let can_edit = format.eq_ignore_ascii_case("3mf");
    let edit = if can_edit { edit_form(r) } else { None };
    let cannot_edit = if edit.is_some() {
        None
    } else if format.eq_ignore_ascii_case("stl") {
        Some(STL_CANNOT_EDIT.to_string())
    } else if can_edit {
        Some("This model has no part that can be stretched or cut into.".to_string())
    } else {
        None
    };
    let subtitle = match (&r.title, &r.saved_by) {
        (Some(t), Some(s)) if !t.is_empty() && !s.is_empty() => Some(format!("“{t}”, made in {s}")),
        (Some(t), _) if !t.is_empty() => Some(format!("“{t}”")),
        (_, Some(s)) if !s.is_empty() => Some(format!("Made in {s}")),
        _ => None,
    };
    Ok(InspectView {
        title: if r.file.is_empty() { model_name.to_string() } else { r.file.clone() },
        subtitle,
        frame_note: match r.frame.as_deref() {
            Some("plate") | None => "Sizes are as the model sits on the build plate.".to_string(),
            Some(other) => format!("Sizes are measured in the {other} frame."),
        },
        tiles,
        colours: colour_rows(&r.colours_used),
        parts: r.parts.iter().enumerate().map(|(i, p)| part_row(p, i)).collect(),
        warnings: r.warnings.clone(),
        notes: r.notes.clone(),
        slicer_note: if r.slicer_cli_would_refuse { Some(slicer_note(r.slicer_version.as_deref().unwrap_or("unknown version"))) } else { None },
        edit,
        cannot_edit,
    })
}

// ------------------------------------------------------------------------------------- an edit: the request

/// What the form holds, as TEXT. The webview never parses any of it.
#[derive(Debug, Clone, Deserialize, Serialize, Default)]
#[serde(rename_all = "camelCase", default)]
pub struct DraftStep {
    /// "scale" or "hole".
    pub op: String,
    /// The part's number from the inspection, as typed/chosen.
    pub part: String,
    pub axis: String,
    // ---- a stretch
    /// "size" (make it this long) or "factor" (multiply it by this).
    pub by: String,
    pub amount: String,
    /// "" = the hub's automatic choice of what to stretch; else an extruder number.
    pub extruder: String,
    /// "auto" or "uniform".
    pub zone: String,
    // ---- a hole
    pub across: String,
    pub up: String,
    pub size: String,
    /// "hex" or "round".
    pub shape: String,
    /// "depth" (how deep from where it starts) or "end" (the coordinate where it stops).
    pub reach: String,
    pub distance: String,
    /// "+" or "-": which side the hole starts from.
    pub direction: String,
    /// "" = the hub's choice; else an extruder number.
    pub wall_extruder: String,
}

fn number(text: &str, n: usize, what: &str) -> Result<f64, String> {
    let t = text.trim();
    if t.is_empty() {
        return Err(format!("Change {n}: {what}."));
    }
    match t.parse::<f64>() {
        Ok(v) if v.is_finite() => Ok(v),
        _ => Err(format!("Change {n}: “{t}” is not a number. {what}.")),
    }
}

fn whole(text: &str, n: usize, what: &str) -> Result<u64, String> {
    let t = text.trim();
    t.parse::<u64>().map_err(|_| format!("Change {n}: “{t}” is not a whole number. {what}."))
}

/// The JSON steps for `POST /v1/cad/model/edit`, or the first thing wrong with what was typed, in a sentence. Ranges are
/// NOT judged here (a hole wider than the part, a stretch of zero): the verbs judge them and say so in their own words.
pub fn build_steps(draft: &[DraftStep]) -> Result<Vec<Value>, String> {
    if draft.is_empty() {
        return Err("Add at least one change.".to_string());
    }
    if draft.len() > MAX_STEPS {
        return Err(format!("That is more than {MAX_STEPS} changes at once. Make fewer, then make more in a second go."));
    }
    let mut out = Vec::new();
    for (i, d) in draft.iter().enumerate() {
        let n = i + 1;
        let axis = d.axis.trim().to_ascii_lowercase();
        if !["x", "y", "z"].contains(&axis.as_str()) {
            return Err(format!("Change {n}: choose an axis, x, y or z."));
        }
        let part = whole(&d.part, n, "Choose a part")?;
        match d.op.as_str() {
            "scale" => {
                let mut s = json!({ "op": "scale", "part": part, "axis": axis });
                match d.by.as_str() {
                    "size" => s["to_size_mm"] = json!(number(&d.amount, n, "Say how long, in millimetres, the part should be along that axis")?),
                    "factor" => s["factor"] = json!(number(&d.amount, n, "Say what to multiply its length by")?),
                    _ => return Err(format!("Change {n}: choose whether to give a length or a multiple.")),
                }
                if !d.extruder.trim().is_empty() {
                    s["stretch_extruder"] = json!(whole(&d.extruder, n, "Choose an extruder")?);
                }
                match d.zone.as_str() {
                    "" | "auto" => {}
                    "uniform" => s["zone"] = json!("uniform"),
                    other => return Err(format!("Change {n}: “{other}” is not a way to choose what to stretch.")),
                }
                out.push(s);
            }
            "hole" => {
                let mut s = json!({
                    "op": "hole", "part": part, "axis": axis,
                    "at": [number(&d.across, n, "Say where the hole's centre is along the first sideways axis, in millimetres")?,
                           number(&d.up, n, "Say where the hole's centre is along the second sideways axis, in millimetres")?],
                    "size_mm": number(&d.size, n, "Say how wide the hole is, in millimetres")?,
                });
                match d.shape.as_str() {
                    "" | "hex" => s["shape"] = json!("hex"),
                    "round" => s["shape"] = json!("round"),
                    other => return Err(format!("Change {n}: “{other}” is not a hole shape. Choose hexagon or round.")),
                }
                match d.reach.as_str() {
                    "depth" => s["depth_mm"] = json!(number(&d.distance, n, "Say how deep the hole goes, in millimetres")?),
                    "end" => s["end_mm"] = json!(number(&d.distance, n, "Say where along that axis the hole stops, in millimetres")?),
                    _ => return Err(format!("Change {n}: choose whether to give how deep the hole goes or where it stops.")),
                }
                match d.direction.as_str() {
                    "" | "+" => {}
                    "-" => s["direction"] = json!("-"),
                    other => return Err(format!("Change {n}: “{other}” is not a side to start the hole from.")),
                }
                if !d.wall_extruder.trim().is_empty() {
                    s["wall_extruder"] = json!(whole(&d.wall_extruder, n, "Choose an extruder")?);
                }
                out.push(s);
            }
            _ => return Err(format!("Change {n}: choose whether to stretch a part or cut a hole.")),
        }
    }
    Ok(out)
}

/// The whole body of `POST /v1/cad/model/edit`: a model, the steps, and a name only if one was typed.
pub fn edit_body(model_id: &str, name: &str, steps: Vec<Value>) -> Value {
    let mut b = json!({ "base": { "model": model_id }, "steps": steps });
    if !name.trim().is_empty() {
        b["name"] = json!(name.trim());
    }
    b
}

// ------------------------------------------------------------------------------------- an edit: the answer

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StepLine {
    pub text: String,
    /// The verb's own warnings for this step, word for word.
    pub warnings: Vec<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct EditDone {
    pub title: String,
    pub text: String,
    pub saved: ModelChoice,
    pub lines: Vec<StepLine>,
    /// Read back by the hub from the FILE IT SAVED, drawn like any inspection.
    pub result: InspectView,
}

fn part_name(r: &WireReport, index: Option<u64>) -> String {
    let found = r.parts.iter().find(|p| p.get("index").and_then(Value::as_u64) == index).and_then(|p| p.get("name")).and_then(Value::as_str);
    match (found, index) {
        (Some(n), _) => n.to_string(),
        (None, Some(i)) => format!("part {i}"),
        (None, None) => "a part".to_string(),
    }
}

fn step_line(raw: &Value, r: &WireReport) -> StepLine {
    let Ok(s) = serde_json::from_value::<WireStep>(raw.clone()) else {
        return StepLine { text: "The hub made a change, but its account of it could not be read.".to_string(), warnings: Vec::new() };
    };
    let who = part_name(r, s.part);
    let text = match s.op.as_str() {
        "scale" => {
            let mut t = format!("Stretched {who} along {}", s.axis);
            match (s.factor.filter(|f| f.is_finite()), &s.zone_plate_mm[..]) {
                (Some(f), [lo, hi]) => t += &format!(": the band from {} to {} mm was made {f:.2} times longer.", mm(*lo), mm(*hi)),
                (Some(f), _) => t += &format!(" by a factor of {f:.2}."),
                (None, _) => t.push('.'),
            }
            if !s.moved.is_empty() {
                let shifts: Vec<f64> = s.moved.iter().filter_map(|m| m.shift_plate_mm).collect();
                let same = shifts.len() == s.moved.len() && shifts.windows(2).all(|w| (w[0] - w[1]).abs() < 0.01);
                let n = plural(s.moved.len() as u64, "part", "parts");
                if same {
                    t += &format!(" {n} attached to it moved {} mm along {} to stay on.", mm(shifts[0]), s.axis);
                } else {
                    t += &format!(" {n} attached to it moved with it.");
                }
            }
            t
        }
        "hole" => {
            let shape = match s.shape.as_deref() {
                Some("round") => "round",
                _ => "hexagonal",
            };
            let across = if s.shape.as_deref() == Some("round") { "across" } else { "across the flats" };
            let mut t = format!("Cut a {shape} hole into {who}");
            if let Some(w) = s.size_mm.filter(|v| v.is_finite()) {
                t += &format!(", {} mm {across}", mm(w));
            }
            if let (Some(a), Some(b)) = (s.entry_plate_mm.filter(|v| v.is_finite()), s.end_plate_mm.filter(|v| v.is_finite())) {
                t += &format!(", from {} to {} mm along {}", mm(a), mm(b), s.axis);
            }
            if let Some(d) = s.depth_plate_mm.filter(|v| v.is_finite()) {
                t += &format!(" ({} mm deep)", mm(d));
            }
            t.push('.');
            if let Some(v) = s.volume_removed_plate_mm3.filter(|v| v.is_finite()) {
                t += &format!(" It took out {}.", volume_text(v));
            }
            t
        }
        other => format!("The hub made a “{other}” change and did not say more."),
    };
    StepLine { text, warnings: s.warnings }
}

/// The hub's answer to a saved edit, drawn. Everything the screen says about the result comes from `report`, which the
/// hub read back from the file it saved.
pub fn edit_done(raw: &Value, original_name: &str) -> Result<EditDone, String> {
    let cannot = |why: &str| {
        format!("The hub's answer to the change could not be read ({why}). If it saved the change, the new model is in your Library.")
    };
    let w: WireEdit = serde_json::from_value(raw.clone()).map_err(|e| cannot(&e.to_string()))?;
    let report = w.report.ok_or_else(|| cannot("it sent no report"))?;
    let item: WireItem = serde_json::from_value(w.model.clone().ok_or_else(|| cannot("it did not name the new model"))?).map_err(|e| cannot(&e.to_string()))?;
    if item.id.is_empty() {
        return Err(cannot("the new model has no id"));
    }
    let name = if item.name.is_empty() { report.file.clone() } else { item.name.clone() };
    let mut result = report_view(&report, &name).map_err(|e| cannot(&e))?;
    for n in &w.notes {
        if !result.notes.contains(n) {
            result.notes.push(n.clone());
        }
    }
    let saved = ModelChoice {
        id: item.id,
        format: item.path.as_deref().and_then(format_of).unwrap_or("3MF").to_string(),
        detail: item.detail.unwrap_or_default(),
        problem: None,
        path: item.path.clone().unwrap_or_default(),
        name: name.clone(),
    };
    let lines: Vec<StepLine> = w.steps.iter().map(|s| step_line(s, &report)).collect();
    Ok(EditDone {
        title: "Saved as a new model".to_string(),
        text: format!("Saved as “{name}” in your Library. Your original, “{original_name}”, is untouched."),
        saved,
        lines,
        result,
    })
}

pub mod original;

#[cfg(test)]
mod tests;
#[cfg(test)]
mod wire_contract;

#[cfg(test)]
mod decide_tests {
    use super::*;
    use serde_json::json;

    fn m(id: &str, name: &str) -> ModelChoice {
        ModelChoice { id: id.into(), name: name.into(), format: "3MF".into(), detail: String::new(), problem: None, path: format!("/lib/{name}") }
    }
    fn lib(models: Vec<ModelChoice>) -> LibraryView {
        LibraryView { count_text: String::new(), models, step_files: vec![], designs: vec![], others_note: None, unreadable_note: None, empty: None }
    }

    // MUTATION: check the name match before the hub's source -> fails (the same-named model wins).
    #[test]
    fn a_linked_source_wins_over_a_same_named_model() {
        let l = lib(vec![m("same", "Wing.3mf"), m("linked", "Other.3mf")]);
        let h = json!({"gcode": {"state": "kept"}, "source": {"library_id": "linked"}});
        match decide_model_for_print("Wing.gcode", Some(&h), &l) {
            ModelMatch::One { model, .. } => assert_eq!(model.id, "linked"),
            o => panic!("{o:?}"),
        }
    }

    // MUTATION: drop "waiting" (or any) from the coming states -> fails. Also: put the name-match step before it.
    #[test]
    fn a_print_the_hub_is_still_fetching_says_so_and_never_no_model() {
        let l = lib(vec![]);
        for st in ["queued", "fetching", "waiting"] {
            let h = json!({"gcode": {"state": st, "sentence": "Getting it from the printer."}, "source": null});
            assert_eq!(decide_model_for_print("Wing.gcode", Some(&h), &l), ModelMatch::Fetching { sentence: "Getting it from the printer.".into() });
        }
        let gone = json!({"gcode": {"state": "gone", "sentence": "x"}});
        assert!(matches!(decide_model_for_print("Wing.gcode", Some(&gone), &l), ModelMatch::Unsure { .. }));
    }

    // MUTATION: make the None path return anything but match_print's answer (e.g. Fetching) -> fails.
    #[test]
    fn an_old_hub_behaves_exactly_as_the_name_match_did() {
        let l = lib(vec![m("a", "Wing.3mf")]);
        assert_eq!(decide_model_for_print("Wing.gcode", None, &l), match_print("Wing.gcode", &l));
        let l2 = lib(vec![]);
        assert_eq!(decide_model_for_print("Wing.gcode", None, &l2), match_print("Wing.gcode", &l2));
    }

    // MUTATION: drop the kept-file branch in decide_model_for_print -> Unsure comes back (the dead end), red.
    #[test]
    fn a_print_with_a_kept_file_and_no_model_opens_the_kept_file_never_unsure() {
        let h = json!({"gcode": {"state": "kept", "path": "/hub/store/Wing.gcode", "name": "Wing.gcode"}, "source": null,
                       "source_sentence": "The original is not in your Library."});
        assert_eq!(
            decide_model_for_print("Wing.gcode", Some(&h), &lib(vec![])),
            ModelMatch::KeptFile { path: "/hub/store/Wing.gcode".into(), name: "Wing.gcode".into(), source_sentence: Some("The original is not in your Library.".into()) }
        );
        // a linked source that is not in the Library falls through to the kept file too
        let h2 = json!({"gcode": {"state": "kept", "path": "/p/W.gcode"}, "source": {"library_id": "missing"}});
        assert!(matches!(decide_model_for_print("W.gcode", Some(&h2), &lib(vec![])), ModelMatch::KeptFile { name, .. } if name == "W"));
        let wire = serde_json::to_value(decide_model_for_print("Wing.gcode", Some(&h), &lib(vec![]))).unwrap();
        assert_eq!(wire["kind"], "keptFile");
        assert_eq!(wire["sourceSentence"], "The original is not in your Library.");
    }

    // MUTATION: drop the no_room/too_big/failed branch in decide_model_for_print -> only the Library sentence, red.
    #[test]
    fn a_print_the_hub_could_not_keep_says_why_as_well_as_the_name_match() {
        let low = "The Mac is low on disk space, so the hub has not copied this file. Free some space and it will.";
        for st in ["no_room", "too_big", "failed"] {
            let h = json!({"gcode": {"state": st, "sentence": low}, "source": null, "source_sentence": null});
            match decide_model_for_print("Wing.gcode", Some(&h), &lib(vec![])) {
                ModelMatch::Unsure { sentence } => {
                    assert!(sentence.starts_with("No model in your Library"), "{st}: {sentence}");
                    assert!(sentence.ends_with(low), "{st}: {sentence}");
                }
                other => panic!("{st}: {other:?}"),
            }
        }
        // a Library model of the same name still opens; "gone" keeps the plain name sentence
        assert!(matches!(decide_model_for_print("Wing.gcode", Some(&json!({"gcode": {"state": "no_room", "sentence": low}})),
            &lib(vec![m("a", "Wing.3mf")])), ModelMatch::One { .. }));
        let gone = json!({"gcode": {"state": "gone", "sentence": "x"}});
        assert_eq!(decide_model_for_print("Wing.gcode", Some(&gone), &lib(vec![])), match_print("Wing.gcode", &lib(vec![])));
    }

    // MUTATION: test "kept" with `!=` / drop the path requirement -> a gone file is offered as a kept one, red.
    #[test]
    fn a_file_the_hub_no_longer_has_is_not_offered_as_kept() {
        let h = json!({"gcode": {"state": "gone", "path": "/old.gcode"}, "source": null, "source_sentence": "Removed."});
        assert_eq!(decide_model_for_print("W.gcode", Some(&h), &lib(vec![])), ModelMatch::Unsure { sentence: "Removed.".into() });
        let nopath = json!({"gcode": {"state": "kept"}, "source": null});
        assert!(matches!(decide_model_for_print("W.gcode", Some(&nopath), &lib(vec![])), ModelMatch::Unsure { .. }));
    }

    // MUTATION: drop the scale read -> scale is None, red.
    #[test]
    fn a_linked_source_carries_the_scale_the_print_was_made_at() {
        let l = lib(vec![m("linked", "Other.3mf")]);
        let h = json!({"gcode": {"state": "kept"}, "source": {"library_id": "linked", "scale": 0.6}});
        assert!(matches!(decide_model_for_print("W.gcode", Some(&h), &l), ModelMatch::One { scale: Some(s), .. } if (s - 0.6).abs() < 1e-9));
        let h = json!({"gcode": {"state": "kept"}, "source": {"library_id": "linked"}});
        assert!(matches!(decide_model_for_print("W.gcode", Some(&h), &l), ModelMatch::One { scale: None, .. }));
    }

    // MUTATION: delete the source_sentence branch -> fails.
    #[test]
    fn no_match_uses_the_hubs_sentence_about_the_missing_source() {
        let h = json!({"gcode": {"state": "kept"}, "source": null, "source_sentence": "Add that 3MF to your Library."});
        assert_eq!(decide_model_for_print("Wing.gcode", Some(&h), &lib(vec![])), ModelMatch::Unsure { sentence: "Add that 3MF to your Library.".into() });
    }

    // MUTATION: return None/Unsure when the library_id is absent from the Library instead of falling through -> fails.
    #[test]
    fn a_library_id_not_in_the_library_falls_back_to_the_name_match() {
        let l = lib(vec![m("a", "Wing.3mf")]);
        let h = json!({"gcode": {"state": "kept"}, "source": {"library_id": "missing"}, "source_sentence": "ignored"});
        match decide_model_for_print("Wing.gcode", Some(&h), &l) {
            ModelMatch::One { model, .. } => assert_eq!(model.id, "a"),
            o => panic!("{o:?}"),
        }
    }
}

#[cfg(test)]
mod match_print_tests {
    use super::*;

    fn m(id: &str, name: &str, problem: Option<&str>) -> ModelChoice {
        ModelChoice { id: id.into(), name: name.into(), format: "3MF".into(), detail: String::new(), problem: problem.map(str::to_string), path: format!("/lib/{name}") }
    }
    fn lib(models: Vec<ModelChoice>) -> LibraryView {
        LibraryView { count_text: String::new(), models, step_files: vec![], designs: vec![], others_note: None, unreadable_note: None, empty: None }
    }

    #[test]
    fn one_model_with_the_same_name_is_the_answer_whatever_the_extension_or_case() {
        let l = lib(vec![m("a", "Dragon_Wing.3mf", None), m("b", "Benchy.stl", None)]);
        match match_print("folder/dragon_wing.gcode", &l) {
            ModelMatch::One { model, .. } => assert_eq!(model.id, "a"),
            other => panic!("{other:?}"),
        }
    }

    #[test]
    fn no_match_says_so_in_words_and_never_picks_the_nearest() {
        let l = lib(vec![m("a", "Dragon_Wing_v2.3mf", None)]);
        match match_print("Dragon_Wing.gcode", &l) {
            ModelMatch::Unsure { sentence } => assert!(sentence.contains("No model in your Library") && sentence.contains("Dragon_Wing.gcode"), "{sentence}"),
            other => panic!("{other:?}"),
        }
    }

    #[test]
    fn a_print_with_no_file_name_says_so() {
        let l = lib(vec![m("a", ".3mf", None)]);
        match match_print("", &l) {
            ModelMatch::Unsure { sentence } => assert!(sentence.contains("has not said which file"), "{sentence}"),
            other => panic!("{other:?}"),
        }
    }

    #[test]
    fn two_candidates_are_never_guessed_between() {
        let l = lib(vec![m("a", "Benchy.3mf", None), m("b", "benchy.stl", None)]);
        match match_print("Benchy.gcode", &l) {
            ModelMatch::Unsure { sentence } => assert!(sentence.contains("2 models") && sentence.contains("will not guess"), "{sentence}"),
            other => panic!("{other:?}"),
        }
    }

    #[test]
    fn a_model_that_cannot_be_opened_is_not_a_candidate() {
        let l = lib(vec![m("a", "Benchy.3mf", Some("file gone"))]);
        assert!(matches!(match_print("Benchy.gcode", &l), ModelMatch::Unsure { .. }));
    }
}
