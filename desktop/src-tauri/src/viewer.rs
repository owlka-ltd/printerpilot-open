//! THE 3D VIEWER AND THE LAYER PREVIEW. Port of the phone's `ViewerLogic.swift` (the plate, the fit, the printer
//! choice, the orbit camera), the placement half of `ViewerScene.swift`, and `LayerPreviewLogic.swift` (feature names
//! and colours, the legend, the readout, the decoder, the framing). FileTools' "Slicer settings" / "CAD options" bar is
//! decided here too, and routed by the screens to the desktop's existing Slice and Models screens.
//!
//! WHAT RUNS WHERE. Every request and every decision is here; the webview draws with WebGL (three.js) and decides
//! nothing it could get wrong. The hub's geometry is VALIDATED here (counts, byte lengths, index ranges, finite
//! numbers) and handed over as the hub's own base64 buffers, so a bad part is left out and counted in Rust rather than
//! drawn as garbage. The layer preview's points are decoded here and handed over as ready-placed segments in scene
//! coordinates. The bearer token never leaves Rust.
//!
//! RULES THIS FILE KEEPS:
//!
//! * **It READS.** `ROUTES` is every hub route the viewer uses. Two of them are POSTs, and both are reads on the hub:
//!   `/v1/preview/model` opens a file and returns its triangles, `/v1/preview/toolpaths` opens G-code and returns its
//!   moves (`server.py` says of the second "READ-ONLY: the G-code is opened for reading and nothing is sent to any
//!   printer"). Nothing here can reach a command route, slice, queue or change a file. Tests pin both halves.
//! * **Nothing invented.** No default plate: an unknown bed is drawn as no plate and SAID. A move with no `;TYPE:` is
//!   "Unknown", never guessed into a category. A layer with no Z is not drawn, and counted.
//! * **A failure is a sentence.** The hub's own words when it gave them; this file's when it did not. Never a blank
//!   canvas: the screen draws nothing at all where this file says it cannot.

use base64::engine::general_purpose::STANDARD as B64;
use base64::Engine;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::HashMap;
use std::sync::Mutex;
use std::time::Duration;

use crate::hub::HubError;

pub mod colours;
pub mod live;
pub mod copies;
pub mod reading;
pub mod schemes;

/// Every hub route the viewer uses, with what it does on the hub. `the_route_table_is_reads_only` pins it, and the
/// end-to-end tests check every request the fake hub saw against it.
pub const ROUTES: [(&str, &str, &str); 6] = [
    ("GET", "/v1/printers", "read: the printers, for whose bed to draw"),
    ("GET", "/v1/printers/{id}/bed", "read: how big that printer's plate is"),
    ("GET", "/v1/library", "read: the Library, to find a model by name and to offer CAD on it"),
    ("GET", "/v1/queue", "read: a queued file's name and the job it was prepared by"),
    ("POST", "/v1/preview/model", "read: the hub opens a model file and returns its triangles; nothing is written"),
    ("POST", "/v1/preview/toolpaths", "read: the hub opens G-code and returns its moves; nothing is written or sent"),
];

/// How long the hub may take to read a model or a big G-code file: its own handlers allow 120 s.
pub const PREVIEW_WAIT: Duration = Duration::from_secs(120);

// ============================================================================================ words

pub const NO_WEBGL: &str = "This computer could not start 3D drawing, so the model can't be shown here. The file itself is fine.";
pub const OLD_HUB_MODEL: &str = "Your Mac's PrinterPilot hub is too old to show models. Update it on your Mac and open this again.";
pub const OLD_HUB_LAYERS: &str = "Your Mac's PrinterPilot hub is too old to show layers. Update it on your Mac and open this again.";
pub const NOTHING_DRAWABLE: &str = "Nothing in this file could be drawn: the hub sent no shape PrinterPilot can read.";
pub const NO_PRINTER: &str = "Add a printer to see the plate.";
pub const CHOOSE_PRINTER: &str = "Which printer is this for? Choose one to see its plate.";
pub const UNKNOWN_BED: &str = "This printer's bed size isn't recorded, so the plate can't be drawn to scale.";
pub const NO_BED_IN_FILE: &str = "This file doesn't say where the bed is, so no plate is drawn.";
pub const EMPTY_LAYER: &str = "Nothing is printed in this layer.";
pub const INCOMPLETE: &str = "The hub stopped reading this file early because it is very large, so the top layers may be missing.";
pub const NOTHING_TO_SHOW: &str = "There is nothing to show for this file: it is not a model and has no layers.";
pub const QUEUE_NO_MODEL: &str = "The queue keeps only the sliced file, and PrinterPilot can't find the model it was made from in your Library.";
pub const RECOLOUR_ONLY_DRAWN: &str = "Colours are shown as the file gives them.";

fn thousands(v: u64) -> String {
    let s = v.to_string();
    let mut out = String::new();
    for (i, c) in s.chars().enumerate() {
        if i > 0 && (s.len() - i) % 3 == 0 {
            out.push(',');
        }
        out.push(c);
    }
    out
}

/// "256" not "256.0"; "225.5" stays.
pub fn mm(v: f64) -> String {
    if v == v.round() {
        format!("{}", v as i64)
    } else {
        format!("{v:.1}")
    }
}

// ============================================================================================ which file

/// What a screen asks the viewer to open. Every file view builds one of these and nothing else.
#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum Source {
    /// A file on the hub's computer: a folder file, a Library model.
    Path { path: String, name: String },
    /// The model behind a prepared (sliced) file, which is itself G-code and holds no model.
    #[serde(rename_all = "camelCase")]
    AdaptJob { job: String, name: String },
    /// A slice this app just made: its layers, by the hub's job.
    #[serde(rename_all = "camelCase")]
    SliceJob { job: String, name: String },
    /// A queued file. The queue keeps G-code only; the model is found in the Library by name.
    #[serde(rename_all = "camelCase")]
    QueueEntry { entry: String },
}

/// Where the viewer reads a MODEL from: the body of `POST /v1/preview/model`.
#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ModelTarget {
    pub path: Option<String>,
    pub adapt_job: Option<String>,
    pub name: String,
}

/// Every triangle of a model up to this many (the hub's `FULL_DETAIL_TRIANGLES`). The hub's own default for a caller that does not ask is
/// 150,000, which clustered the 976,722-triangle Borealis dragon into faceted blobs (next to Bambu Handy). The Mac app talks to the hub on
/// the same Mac, so there is no relay frame to fit and the full mesh is one reply.
pub const FULL_DETAIL_TRIANGLES: u64 = 3_000_000;

impl ModelTarget {
    pub fn body(&self) -> Value {
        match (&self.path, &self.adapt_job) {
            (_, Some(j)) => serde_json::json!({ "adapt_job": j, "max_triangles": FULL_DETAIL_TRIANGLES }),
            (Some(p), None) => serde_json::json!({ "path": p, "max_triangles": FULL_DETAIL_TRIANGLES }),
            (None, None) => serde_json::json!({ "max_triangles": FULL_DETAIL_TRIANGLES }),
        }
    }
}

/// Where the layer preview reads G-code from: the body of `POST /v1/preview/toolpaths`, less the window.
#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct LayerTarget {
    pub path: Option<String>,
    pub job: Option<String>,
    pub name: String,
}

impl LayerTarget {
    fn key(&self) -> String {
        match (&self.job, &self.path) {
            (Some(j), _) => format!("job:{j}"),
            (None, Some(p)) => format!("path:{p}"),
            _ => String::new(),
        }
    }
    /// The request. ALWAYS `wait: false`: a big file is read by the hub in the background and the screen shows how far it has
    /// got (`reading.rs`); a hub that predates it ignores the key and answers as it always did. `scalars` (a window only) asks
    /// for each run's speed, fan, temperature and flow, and is sent only to a hub whose summary said it can send them.
    pub fn body(&self, from: Option<u32>, travel: bool, scalars: bool) -> Value {
        let mut b = serde_json::Map::new();
        if let Some(j) = &self.job {
            b.insert("job".into(), Value::from(j.clone()));
        } else if let Some(p) = &self.path {
            b.insert("path".into(), Value::from(p.clone()));
        }
        if let Some(f) = from {
            b.insert("from".into(), Value::from(f));
            if travel {
                b.insert("travel".into(), Value::from(true));
            }
            if scalars {
                b.insert("scalars".into(), Value::from(true));
            }
            // This app puts a layer back together from parts: a layer too big for one reply is sent whole in several, not
            // thinned until its curves are chords (hub; an older hub ignores the key and thins as before).
            b.insert("parts".into(), Value::from(true));
        }
        b.insert("wait".into(), Value::from(false));
        Value::Object(b)
    }
}

/// The suffixes the hub's `/v1/preview/toolpaths` accepts for a path (`server.py`, `preview_toolpaths`). A Bambu print file
/// (`.gcode.3mf`) is G-code too: the hub reads the `Metadata/plate_1.gcode` the printer prints.
pub const GCODE_SUFFIXES: [&str; 4] = [".gcode", ".gco", ".gc", ".gcode.3mf"];

pub fn is_gcode(path: &str) -> bool {
    let p = path.to_ascii_lowercase();
    GCODE_SUFFIXES.iter().any(|s| p.ends_with(s))
}

/// FileTools: G-code (and binary G-code) is a finished slice, not a model, so the slicer is never opened on one.
pub fn is_sliced_file(name_or_path: &str) -> bool {
    let p = name_or_path.to_ascii_lowercase();
    let ext = p.rsplit_once('.').map(|(_, e)| e).unwrap_or("");
    ext == "gcode" || ext == "bgcode" || ext == "gco" || ext == "gc"
}

pub fn is_model(path: &str) -> bool {
    let p = path.to_ascii_lowercase();
    (p.ends_with(".3mf") && !p.ends_with(".gcode.3mf")) || p.ends_with(".stl")
}

/// The phone's `LibraryMatch`: a printed or queued file links to the ONE Library model of the same name, or to nothing.
pub mod library_match {
    pub fn key(file_name: &str) -> String {
        let mut s = file_name.to_lowercase();
        for ext in [".gcode.3mf", ".gcode", ".gco", ".gc", ".3mf", ".stl"] {
            if s.ends_with(ext) {
                s.truncate(s.len() - ext.len());
                break;
            }
        }
        s.chars().filter(|c| c.is_alphanumeric()).collect()
    }

    #[derive(Debug, Clone, PartialEq)]
    pub struct Item {
        pub id: String,
        pub name: String,
        pub path: Option<String>,
        pub project: bool,
        pub bookmark: bool,
    }

    pub fn items(library: &serde_json::Value) -> Vec<Item> {
        library
            .get("items")
            .and_then(|v| v.as_array())
            .map(|a| {
                a.iter()
                    .filter_map(|v| {
                        let id = v.get("id")?.as_str()?.to_string();
                        Some(Item {
                            id,
                            name: v.get("name").and_then(|n| n.as_str()).unwrap_or("").to_string(),
                            path: v.get("path").and_then(|n| n.as_str()).filter(|s| !s.is_empty()).map(str::to_string),
                            project: v.get("kind").and_then(|n| n.as_str()) == Some("project"),
                            bookmark: v.get("bookmark").and_then(|n| n.as_bool()).unwrap_or(false),
                        })
                    })
                    .collect()
            })
            .unwrap_or_default()
    }

    pub fn find<'a>(file: &str, items: &'a [Item]) -> Option<&'a Item> {
        let k = key(file);
        if k.is_empty() {
            return None;
        }
        let hits: Vec<&Item> =
            items.iter().filter(|i| !i.project && !i.bookmark && i.path.is_some() && key(&i.name) == k).collect();
        if hits.len() == 1 {
            Some(hits[0])
        } else {
            None
        }
    }

    /// The Library model whose file IS this path (CAD options open on it).
    pub fn by_path<'a>(path: &str, items: &'a [Item]) -> Option<&'a Item> {
        items.iter().find(|i| !i.bookmark && i.path.as_deref() == Some(path))
    }
}

// ============================================================================================ the tools bar

/// FileTools: "Slicer settings" and "CAD options", on every file view. Both are always DRAWN; when one cannot open on
/// this file, it says why when pressed rather than disappearing.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ToolsBar {
    pub slicer_label: String,
    pub cad_label: String,
    /// The model the Slice screen opens on. None for sliced G-code.
    pub slice_path: Option<String>,
    pub slice_name: String,
    /// Said when "Slicer settings" is pressed and there is nothing to slice.
    pub slicer_note: Option<String>,
    /// The Library model "Look inside and change this model" opens on.
    pub cad_model_id: Option<String>,
    pub cad_look_label: String,
    pub cad_new_label: String,
    /// Said under "Look inside" when it cannot open on this file.
    pub cad_note: Option<String>,
}

/// The phone's `FileToolsRoute.noModelWords`, with the desktop's Library in place of the phone's.
pub fn no_model_words(name: &str) -> String {
    let n = if name.is_empty() { "This file" } else { name };
    format!("{n} is already sliced, or has no model file behind it, so there is nothing to re-slice. Settings open on the model it was made from; add that model to your Library and they open from there.")
}

pub fn not_in_library_words(name: &str) -> String {
    let n = if name.is_empty() { "This file" } else { name };
    format!("{n} isn't in your Library, so it can't be looked inside here. Add it to your Library on your phone or your Mac, then open it from Models.")
}

pub fn tools_bar(model_path: Option<&str>, name: &str, library: Option<&[library_match::Item]>, library_problem: Option<&str>) -> ToolsBar {
    let slice_path = model_path.filter(|p| !p.is_empty() && !is_sliced_file(p) && !is_sliced_file(name)).map(str::to_string);
    let cad = slice_path.as_deref().and_then(|p| library.and_then(|l| library_match::by_path(p, l)));
    let cad_note = match (cad, library_problem) {
        (Some(_), _) => None,
        (None, Some(why)) => Some(format!("Your Library couldn't be read, so CAD can't open this model. {why}")),
        (None, None) => Some(not_in_library_words(name)),
    };
    ToolsBar {
        slicer_label: "Slicer settings".into(),
        cad_label: "CAD options".into(),
        slicer_note: if slice_path.is_some() { None } else { Some(no_model_words(name)) },
        slice_path,
        slice_name: name.to_string(),
        cad_model_id: cad.map(|c| c.id.clone()),
        cad_look_label: "Look inside and change this model".into(),
        cad_new_label: "Design a new shape".into(),
        cad_note,
    }
}

// ============================================================================================ opening

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct OpenView {
    pub heading: String,
    pub model: Option<ModelTarget>,
    pub layers: Option<LayerTarget>,
    /// "model" or "layers": which one the viewer opens on. The layers of a sliced file, else the model.
    pub first: String,
    /// The printer the file was made or queued for, whose plate is drawn first.
    pub printer_id: Option<String>,
    pub tools: ToolsBar,
    /// Said instead of a viewer when there is neither a model nor layers.
    pub nothing: Option<String>,
    pub no_webgl: String,
    pub note: String,
}

fn view(heading: String, model: Option<ModelTarget>, layers: Option<LayerTarget>, printer_id: Option<String>, tools: ToolsBar, nothing: Option<String>) -> OpenView {
    let first = if layers.is_some() { "layers" } else { "model" }.to_string();
    let nothing = if model.is_none() && layers.is_none() { Some(nothing.unwrap_or_else(|| NOTHING_TO_SHOW.into())) } else { None };
    OpenView { heading, model, layers, first, printer_id, tools, nothing, no_webgl: NO_WEBGL.into(), note: RECOLOUR_ONLY_DRAWN.into() }
}

/// Pure: what to open, from the source, the Library (when it could be read) and, for a queued file, the queue entry.
pub fn plan_open(source: &Source, printer_id: Option<String>, library: Result<&[library_match::Item], &str>, queue_entry: Option<&Value>) -> OpenView {
    let (lib, lib_problem) = match library {
        Ok(l) => (Some(l), None),
        Err(why) => (None, Some(why)),
    };
    match source {
        Source::Path { path, name } => {
            if is_gcode(path) {
                // G-code holds no model; the model is the Library's of the same name, when there is exactly one.
                // A same-named Library entry that is itself G-code is not a model (the queued slipper's Library twin is the
                // G-code it was queued from): it was opened as one and said "there is no model in it to show".
                let m = lib.and_then(|l| library_match::find(name, l)).filter(|m| m.path.as_deref().map_or(false, is_model));
                let model = m.and_then(|m| m.path.clone()).map(|p| ModelTarget { path: Some(p), adapt_job: None, name: m.unwrap().name.clone() });
                let tools = tools_bar(model.as_ref().and_then(|t| t.path.as_deref()), name, lib, lib_problem);
                let layers = Some(LayerTarget { path: Some(path.clone()), job: None, name: name.clone() });
                view(name.clone(), model, layers, printer_id, tools, None)
            } else if is_model(path) {
                let tools = tools_bar(Some(path), name, lib, lib_problem);
                let model = Some(ModelTarget { path: Some(path.clone()), adapt_job: None, name: name.clone() });
                view(name.clone(), model, None, printer_id, tools, None)
            } else {
                view(name.clone(), None, None, printer_id, tools_bar(None, name, lib, lib_problem), None)
            }
        }
        Source::AdaptJob { job, name } => {
            let model = Some(ModelTarget { path: None, adapt_job: Some(job.clone()), name: name.clone() });
            view(name.clone(), model, None, printer_id, tools_bar(None, name, lib, lib_problem), None)
        }
        Source::SliceJob { job, name } => {
            let layers = Some(LayerTarget { path: None, job: Some(job.clone()), name: name.clone() });
            view(name.clone(), None, layers, printer_id, tools_bar(None, name, lib, lib_problem), None)
        }
        Source::QueueEntry { .. } => {
            let e = queue_entry.cloned().unwrap_or(Value::Null);
            let name = e.get("name").and_then(|v| v.as_str()).unwrap_or("This file").to_string();
            let printer = printer_id.or_else(|| {
                e.get("prepared_for")
                    .and_then(|p| p.get("printer_id"))
                    .and_then(|v| v.as_str())
                    .or_else(|| e.get("target_printer").and_then(|v| v.as_str()))
                    .map(str::to_string)
            });
            // The model: the Library's 3MF/STL of the same name (never a same-named G-code, which is not a model), else the
            // prepared model the job was made from.
            let m = lib.and_then(|l| library_match::find(&name, l)).filter(|m| m.path.as_deref().map_or(false, is_model));
            let model = if let Some(m) = m {
                Some(ModelTarget { path: m.path.clone(), adapt_job: None, name: m.name.clone() })
            } else {
                e.get("adapt_job").and_then(|v| v.as_str()).filter(|s| !s.is_empty()).map(|j| ModelTarget { path: None, adapt_job: Some(j.to_string()), name: name.clone() })
            };
            // The layers: the queued G-code itself, where the hub keeps it (`gcode_path` in its queue answer). A queued job is
            // always sliced, so it opens on its layers (on a queue job, not only a fresh slice).
            let layers = e
                .get("gcode_path")
                .and_then(|v| v.as_str())
                .filter(|p| is_gcode(p))
                .map(|p| LayerTarget { path: Some(p.to_string()), job: None, name: name.clone() });
            let tools = tools_bar(model.as_ref().and_then(|t| t.path.as_deref()), &name, lib, lib_problem);
            view(name, model, layers, printer, tools, Some(QUEUE_NO_MODEL.into()))
        }
    }
}

pub async fn open_in(state: &crate::AppState, source: &Source, printer_id: Option<String>) -> Result<OpenView, String> {
    let wants_queue = matches!(source, Source::QueueEntry { .. });
    let entry_id = if let Source::QueueEntry { entry } = source { Some(entry.clone()) } else { None };
    let (library, queue) = crate::with_hub(state, move |h| {
        let entry_id = entry_id.clone();
        async move {
            let library = match h.library().await {
                Ok(v) => Ok(library_match::items(&v)),
                Err(e @ (HubError::NotPaired | HubError::HubSilent(_))) => return Err(e),
                Err(e) => Err(e.to_string()),
            };
            let queue = if wants_queue { Some(h.queue().await?) } else { None };
            let entry = match (queue, entry_id) {
                (Some(q), Some(id)) => q
                    .get("entries")
                    .and_then(|v| v.as_array())
                    .and_then(|a| a.iter().find(|e| e.get("id").and_then(|i| i.as_str()) == Some(id.as_str())).cloned()),
                _ => None,
            };
            Ok((library, entry))
        }
    })
    .await?;
    if wants_queue && queue.is_none() {
        return Err("This file is no longer in the queue.".into());
    }
    let lib = library.as_ref().map(|v| v.as_slice()).map_err(|e| e.as_str());
    Ok(plan_open(source, printer_id, lib, queue.as_ref()))
}

// ============================================================================================ the model

#[derive(Debug, Clone, Deserialize, Default)]
pub struct WireBounds {
    #[serde(default)]
    pub min: Vec<f64>,
    #[serde(default)]
    pub max: Vec<f64>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct WirePart {
    #[serde(default)]
    pub colour: Option<String>,
    pub vertex_count: usize,
    pub triangle_count: usize,
    pub vertices: String,
    pub indices: String,
}

/// `POST /v1/preview/model` (same shape as `/v1/preview/3mf`). Parts are decoded one at a time, so one bad part is
/// left out and counted and the rest are drawn.
#[derive(Debug, Clone, Deserialize, Default)]
pub struct WireModel {
    #[serde(default)]
    pub coloured: bool,
    #[serde(default)]
    pub colours: Vec<String>,
    #[serde(default)]
    pub triangle_count: u64,
    #[serde(default)]
    pub parts: Vec<Value>,
    #[serde(default)]
    pub bounds: Option<WireBounds>,
    #[serde(default)]
    pub decimated_from: Option<u64>,
}

/// One part, checked and ready to draw. `vertices`/`indices` are the hub's own base64, passed on unchanged once they
/// have been proven to add up.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct DrawPart {
    pub hex: String,
    /// The part's OWN colour in the file ("#RRGGBB"), None when it has none. `hex` is what is drawn before any choice.
    pub file_colour: Option<String>,
    pub label: String,
    pub vertex_count: usize,
    pub triangle_count: usize,
    pub vertices: String,
    pub indices: String,
}

/// The colour of a plain model: close to what the phone's default material gives an STL.
pub const PLAIN_HEX: &str = "#D9D9DE";

/// "#RRGGBB" upper-case, or None. Accepts a missing "#" and a trailing alpha pair (the printers send both).
pub fn normalise_hex(raw: Option<&str>) -> Option<String> {
    let s = raw?.trim();
    let s = s.strip_prefix('#').unwrap_or(s);
    if (s.len() == 6 || s.len() == 8) && s.chars().all(|c| c.is_ascii_hexdigit()) {
        Some(format!("#{}", s[..6].to_ascii_uppercase()))
    } else {
        None
    }
}

fn floats(b: &[u8]) -> impl Iterator<Item = f32> + '_ {
    b.chunks_exact(4).map(|c| f32::from_le_bytes([c[0], c[1], c[2], c[3]]))
}

/// A part, or None when it does not add up: base64 that will not decode, byte counts that disagree with the counts, an
/// index past the last vertex, or a coordinate that is not a finite number.
pub fn check_part(p: &WirePart) -> Option<Vec<f32>> {
    if p.vertex_count == 0 || p.triangle_count == 0 {
        return None;
    }
    let v = B64.decode(p.vertices.as_bytes()).ok()?;
    let i = B64.decode(p.indices.as_bytes()).ok()?;
    if v.len() != p.vertex_count * 12 || i.len() != p.triangle_count * 12 {
        return None;
    }
    let verts: Vec<f32> = floats(&v).collect();
    if verts.iter().any(|f| !f.is_finite()) {
        return None;
    }
    let n = p.vertex_count as u32;
    if i.chunks_exact(4).any(|c| u32::from_le_bytes([c[0], c[1], c[2], c[3]]) >= n) {
        return None;
    }
    Some(verts)
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Extent {
    pub width: f64,
    pub depth: f64,
    pub height: f64,
    pub min_x: f64,
    pub min_y: f64,
    pub min_z: f64,
}

impl Extent {
    pub fn centre_x(&self) -> f64 {
        self.min_x + self.width / 2.0
    }
    pub fn centre_y(&self) -> f64 {
        self.min_y + self.depth / 2.0
    }
    fn diagonal(&self) -> f64 {
        (self.width * self.width + self.depth * self.depth + self.height * self.height).sqrt()
    }
}

/// The phone's `ModelExtent.of`: the hub's bounds when they are usable, otherwise the vertices measured.
pub fn extent_of(bounds: Option<&WireBounds>, parts: &[Vec<f32>]) -> Option<Extent> {
    if let Some(b) = bounds {
        if b.min.len() == 3 && b.max.len() == 3 && b.min.iter().chain(&b.max).all(|v| v.is_finite()) && b.min.iter().zip(&b.max).all(|(a, z)| a <= z) {
            return Some(Extent {
                width: b.max[0] - b.min[0],
                depth: b.max[1] - b.min[1],
                height: b.max[2] - b.min[2],
                min_x: b.min[0],
                min_y: b.min[1],
                min_z: b.min[2],
            });
        }
    }
    let (mut lo, mut hi, mut any) = ([f32::INFINITY; 3], [f32::NEG_INFINITY; 3], false);
    for verts in parts {
        for v in verts.chunks_exact(3) {
            for k in 0..3 {
                lo[k] = lo[k].min(v[k]);
                hi[k] = hi[k].max(v[k]);
            }
            any = true;
        }
    }
    any.then(|| Extent {
        width: (hi[0] - lo[0]) as f64,
        depth: (hi[1] - lo[1]) as f64,
        height: (hi[2] - lo[2]) as f64,
        min_x: lo[0] as f64,
        min_y: lo[1] as f64,
        min_z: lo[2] as f64,
    })
}

/// One name per part: "Whole model" when there is only one, otherwise "Part N (#HEX)".
pub fn part_labels(colours: &[Option<String>]) -> Vec<String> {
    if colours.len() == 1 {
        return vec!["Whole model".into()];
    }
    colours
        .iter()
        .enumerate()
        .map(|(i, c)| match normalise_hex(c.as_deref()) {
            Some(h) => format!("Part {} ({h})", i + 1),
            None => format!("Part {}", i + 1),
        })
        .collect()
}

/// "Simplified preview: showing 12,000 of 900,000 triangles. Full detail is kept for printing."
pub fn simplified_model(shown: u64, from: Option<u64>) -> Option<String> {
    let from = from?;
    (from > shown).then(|| format!("Simplified preview: showing {} of {} triangles. Full detail is kept for printing.", thousands(shown), thousands(from)))
}

// ------------------------------------------------------------------------------------ the plate

#[derive(Debug, Clone, Copy, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum PlateSource {
    Printer,
    Catalogue,
    Slice,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Plate {
    pub width: f64,
    pub depth: f64,
    pub source: PlateSource,
    pub sentence: String,
    /// The model does not fit: the plate gets a red rim.
    pub too_big: bool,
}

pub fn plate(width: f64, depth: f64, source: PlateSource) -> Plate {
    let size = format!("{} \u{00D7} {} mm", mm(width), mm(depth));
    let sentence = match source {
        PlateSource::Printer => format!("Bed {size}, as the printer reports it."),
        PlateSource::Catalogue => format!("Bed {size}, from OrcaSlicer's profile for this printer."),
        PlateSource::Slice => format!("Bed {size}, as the slice declares it."),
    };
    Plate { width, depth, source, sentence, too_big: false }
}

/// `GET /v1/printers/{id}/bed`. Anything not a real size (50 to 2000 mm, finite) is UNKNOWN: a plate of the wrong size
/// makes a model look like it fits.
pub fn plate_from_bed(bed: &Value) -> Result<Plate, String> {
    let reason = || bed.get("reason").and_then(|r| r.as_str()).filter(|s| !s.is_empty()).unwrap_or(UNKNOWN_BED).to_string();
    let known = bed.get("known").and_then(|v| v.as_bool()).unwrap_or(false);
    let w = bed.get("width").and_then(|v| v.as_f64());
    let d = bed.get("depth").and_then(|v| v.as_f64());
    match (known, w, d) {
        (true, Some(w), Some(d)) if w.is_finite() && d.is_finite() && (50.0..=2000.0).contains(&w) && (50.0..=2000.0).contains(&d) => {
            let src = if bed.get("source").and_then(|v| v.as_str()) == Some("printer") { PlateSource::Printer } else { PlateSource::Catalogue };
            Ok(plate(w, d, src))
        }
        _ => Err(reason()),
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Fit {
    Fits,
    /// Fits only turned a quarter turn, and is DRAWN turned, so the picture and the verdict agree.
    FitsTurned,
    TooBig { w: f64, d: f64 },
    Unknown,
}

pub const FIT_TOLERANCE: f64 = 0.5;

/// Does the footprint fit? Height is not judged: the hub does not report a build height.
pub fn fit(model: Option<&Extent>, plate: Option<&Plate>) -> Fit {
    let (Some(m), Some(p)) = (model, plate) else { return Fit::Unknown };
    let straight = m.width <= p.width + FIT_TOLERANCE && m.depth <= p.depth + FIT_TOLERANCE;
    let turned = m.depth <= p.width + FIT_TOLERANCE && m.width <= p.depth + FIT_TOLERANCE;
    if straight {
        Fit::Fits
    } else if turned {
        Fit::FitsTurned
    } else {
        Fit::TooBig { w: m.width, d: m.depth }
    }
}

pub fn fit_sentence(f: Fit, plate: Option<&Plate>) -> Option<String> {
    match (f, plate) {
        (Fit::TooBig { w, d }, Some(p)) => Some(format!(
            "This model is {} \u{00D7} {} mm, which does not fit a {} \u{00D7} {} mm bed.",
            mm(w.round()),
            mm(d.round()),
            mm(p.width),
            mm(p.depth)
        )),
        (Fit::FitsTurned, _) => Some("Shown turned a quarter turn so it fits the bed.".into()),
        _ => None,
    }
}

// ------------------------------------------------------------------------------------ the printer

#[derive(Debug, Clone, PartialEq)]
pub struct PrinterInfo {
    pub id: String,
    pub name: String,
    /// Filament slots the hub reports; None when it reports none, which is "not known", never "one".
    pub slots: Option<usize>,
    /// The filaments actually loaded, with a usable colour (empty = not known). See `colours::loaded_from`.
    pub loaded: Vec<colours::Swatch>,
}

pub fn printer_infos(raw: &Value) -> Vec<PrinterInfo> {
    raw.as_array()
        .map(|a| {
            a.iter()
                .filter_map(|p| {
                    let id = p.get("id")?.as_str()?.to_string();
                    let name = p.get("name").and_then(|n| n.as_str()).filter(|s| !s.is_empty()).unwrap_or(&id).to_string();
                    let slots = p.get("materials").and_then(|m| m.as_array()).map(|m| m.len()).filter(|n| *n > 0);
                    let loaded = p.get("materials").map(colours::loaded_from).unwrap_or_default();
                    Some(PrinterInfo { id, name, slots, loaded })
                })
                .collect()
        })
        .unwrap_or_default()
}

/// The phone's `ViewerPrinterChoice.initial`: what the context names, else his last choice, else the only printer
/// there is. Stale ids are not used, and with several and no answer NOTHING is guessed.
pub fn initial_printer(context: Option<&str>, remembered: Option<&str>, printers: &[PrinterInfo]) -> Option<String> {
    for id in [context, remembered].into_iter().flatten() {
        if printers.iter().any(|p| p.id == id) {
            return Some(id.to_string());
        }
    }
    (printers.len() == 1).then(|| printers[0].id.clone())
}

/// The phone's `PrinterFit.sentence`: "This model uses 6 colours. The SV08 prints one."
pub fn colour_sentence(needed: usize, printer: &PrinterInfo) -> Option<String> {
    let have = printer.slots?;
    (needed > have).then(|| format!("This model uses {needed} colours. The {} prints {}.", printer.name, if have == 1 { "one".to_string() } else { have.to_string() }))
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PrinterOption {
    pub id: String,
    pub name: String,
    /// Set when this printer cannot print the model's colours.
    pub note: Option<String>,
}

/// Printers that can print it first, then ones that cannot be judged, then ones that cannot. Stable within each.
pub fn printer_options(needed: usize, printers: &[PrinterInfo]) -> Vec<PrinterOption> {
    let rank = |p: &PrinterInfo| match p.slots {
        None => 1,
        Some(h) if needed > h => 2,
        Some(_) => 0,
    };
    let mut v: Vec<(usize, &PrinterInfo)> = printers.iter().enumerate().collect();
    v.sort_by_key(|(i, p)| (rank(p), *i));
    v.into_iter().map(|(_, p)| PrinterOption { id: p.id.clone(), name: p.name.clone(), note: colour_sentence(needed, p) }).collect()
}

// ------------------------------------------------------------------------------------ the camera

/// The phone's `ViewerCamera`: a point it looks at, a distance and two angles. Scene axes: Y up, the plate in X/Z, the
/// printer's FRONT toward +Z. The webview's orbit control is configured from this (start, limits) and moves it
/// smoothly itself; the arithmetic it starts from is pinned here.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Camera {
    pub target: [f32; 3],
    pub distance: f32,
    pub yaw: f32,
    pub pitch: f32,
}

impl Camera {
    pub const FIELD_OF_VIEW: f32 = 40.0;
    pub const MIN_PITCH: f32 = -1.50;
    pub const MAX_PITCH: f32 = 1.50;
    pub const ORBIT_SPEED: f32 = 0.008;

    /// The first view: three-quarters from the front, high enough to read the plate, and far enough that a sphere of
    /// `radius` fits the shorter side of the view with room to spare.
    pub fn framing(radius: f32) -> Camera {
        let r = radius.max(1.0);
        let half = Self::FIELD_OF_VIEW * std::f32::consts::PI / 360.0;
        Camera { target: [0.0; 3], distance: r / half.sin() * 1.05, yaw: 0.6, pitch: 0.55 }
    }

    pub fn distance_range(radius: f32) -> (f32, f32) {
        let r = radius.max(1.0);
        (r * 0.3, r * 8.0)
    }

    pub fn position(&self) -> [f32; 3] {
        let (cp, sp) = (self.pitch.cos(), self.pitch.sin());
        [
            self.target[0] + self.distance * cp * self.yaw.sin(),
            self.target[1] + self.distance * sp,
            self.target[2] + self.distance * cp * self.yaw.cos(),
        ]
    }

    /// Dragging right turns the model right; pitch is clamped short of both poles, so the view never flips over
    /// (below zero it looks from underneath, and `scene3d.ts` fades the plate).
    pub fn orbit(&mut self, dx: f32, dy: f32) {
        self.yaw -= dx * Self::ORBIT_SPEED;
        self.pitch = (self.pitch + dy * Self::ORBIT_SPEED).clamp(Self::MIN_PITCH, Self::MAX_PITCH);
    }

    /// `scale` above 1 moves in. A bad value changes nothing.
    pub fn zoom(&mut self, scale: f32, range: (f32, f32)) {
        if !scale.is_finite() || scale <= 0.0 {
            return;
        }
        self.distance = (self.distance / scale).clamp(range.0, range.1);
    }

    /// Dragged by (dx, dy) in a view `view_height` tall: the point under the pointer follows it.
    pub fn pan(&mut self, dx: f32, dy: f32, view_height: f32) {
        if view_height <= 0.0 {
            return;
        }
        let p = self.position();
        let f = norm([self.target[0] - p[0], self.target[1] - p[1], self.target[2] - p[2]]);
        let right = norm(cross(f, [0.0, 1.0, 0.0]));
        let up = cross(right, f);
        let per = 2.0 * self.distance * (Self::FIELD_OF_VIEW * std::f32::consts::PI / 360.0).tan() / view_height;
        for k in 0..3 {
            self.target[k] += (-dx * right[k] + dy * up[k]) * per;
        }
    }
}

fn cross(a: [f32; 3], b: [f32; 3]) -> [f32; 3] {
    [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
}
fn norm(a: [f32; 3]) -> [f32; 3] {
    let l = (a[0] * a[0] + a[1] * a[1] + a[2] * a[2]).sqrt();
    if l == 0.0 {
        a
    } else {
        [a[0] / l, a[1] / l, a[2] / l]
    }
}

/// What the webview's camera and orbit control are set to.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct CameraView {
    pub position: [f32; 3],
    pub target: [f32; 3],
    pub fov: f32,
    pub min_distance: f32,
    pub max_distance: f32,
    /// Polar angles from straight up, as three.js's orbit control counts them: pi/2 - pitch.
    pub min_polar: f32,
    pub max_polar: f32,
    pub near: f32,
    pub far: f32,
    /// How big the whole scene is (plate included), for lights and shadows.
    pub scene_radius: f32,
}

pub fn camera_view(c: Camera, frame_radius: f32, scene_radius: f32) -> CameraView {
    let (lo, hi) = Camera::distance_range(frame_radius.max(scene_radius * 0.5));
    let half_pi = std::f32::consts::FRAC_PI_2;
    CameraView {
        position: c.position(),
        target: c.target,
        fov: Camera::FIELD_OF_VIEW,
        min_distance: lo.min(c.distance),
        max_distance: hi.max(c.distance),
        min_polar: half_pi - Camera::MAX_PITCH,
        max_polar: half_pi - Camera::MIN_PITCH,
        near: (frame_radius * 0.01).max(0.1),
        far: scene_radius.max(frame_radius) * 40.0,
        scene_radius: scene_radius.max(frame_radius),
    }
}

/// THE MODEL VIEWER'S FRAMING, a pure function of the model and the plate.
///
/// The phone frames the whole scene (plate included), which makes a 20 mm part a speck on a 350 mm bed. Here the
/// camera frames the MODEL, looking at its middle, but never closer than enough to show a good part of the plate
/// around it, so a small part is big on screen and still visibly on its bed. Zooming out reaches the whole plate.
pub fn model_framing(extent: Option<&Extent>, plate: Option<&Plate>) -> (Camera, f32, f32) {
    let model_r = extent.map(|e| (e.diagonal() / 2.0) as f32).unwrap_or(30.0).max(10.0);
    let plate_r = plate.map(|p| ((p.width * p.width + p.depth * p.depth).sqrt() / 2.0) as f32).unwrap_or(0.0);
    let frame = model_r.max(plate_r * 0.45);
    let mut c = Camera::framing(frame);
    let h = extent.map(|e| e.height as f32).unwrap_or(0.0);
    c.target = [0.0, (h / 2.0).min(frame * 0.6), 0.0];
    (c, frame, model_r.max(plate_r))
}

/// Where the model sits: the webview rotates a holder -90 degrees about X (the file is Z up, the scene is Y up), so
/// file (x, y, z) lands at scene (x, z, -y), then moves it by `holder`, which centres the footprint on the plate and
/// rests the lowest point ON the plate (y = 0). `turn` is the quarter turn about Y for a part that fits only turned.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Placement {
    pub holder: [f64; 3],
    pub turn: f64,
}

pub fn placement(extent: Option<&Extent>, f: Fit) -> Placement {
    let holder = extent.map(|e| [-e.centre_x(), -e.min_z, e.centre_y()]).unwrap_or([0.0; 3]);
    Placement { holder, turn: if f == Fit::FitsTurned { std::f64::consts::FRAC_PI_2 } else { 0.0 } }
}

/// The plate the model is drawn on, for one printer: everything that changes when he picks another printer.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Stage {
    pub printer_id: Option<String>,
    pub plate: Option<Plate>,
    /// Said where the plate would be when there is none.
    pub bed_note: Option<String>,
    pub fit_sentence: Option<String>,
    pub colour_sentence: Option<String>,
    pub placement: Placement,
    pub camera: CameraView,
}

pub fn stage(printer_id: Option<String>, bed: Result<Plate, String>, extent: Option<&Extent>, colour_sentence: Option<String>) -> Stage {
    let (mut plate, bed_note) = match bed {
        Ok(p) => (Some(p), None),
        Err(why) => (None, Some(why)),
    };
    let f = fit(extent, plate.as_ref());
    if let (Some(p), Fit::TooBig { .. }) = (plate.as_mut(), f) {
        p.too_big = true;
    }
    let (cam, frame, scene) = model_framing(extent, plate.as_ref());
    Stage {
        printer_id,
        fit_sentence: fit_sentence(f, plate.as_ref()),
        plate,
        bed_note,
        colour_sentence,
        placement: placement(extent, f),
        camera: camera_view(cam, frame, scene),
    }
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ModelView {
    pub heading: String,
    pub parts: Vec<DrawPart>,
    /// "1 part of this model couldn't be read and is left out."
    pub left_out: Option<String>,
    pub extent: Option<Extent>,
    pub size_text: Option<String>,
    pub simplified: Option<String>,
    pub colours_needed: usize,
    pub printers: Vec<PrinterOption>,
    /// The colour default and the panel's swatches for the chosen printer.
    pub colours: colours::ColourPlan,
    pub stage: Stage,
    /// Said INSTEAD of a canvas: there is nothing to draw.
    pub problem: Option<String>,
}

pub struct CheckedModel {
    pub parts: Vec<DrawPart>,
    pub left_out: usize,
    pub extent: Option<Extent>,
    pub colours_needed: usize,
    pub triangle_count: u64,
    pub decimated_from: Option<u64>,
}

/// Pure: the hub's reply, checked part by part.
pub fn check_model(raw: &Value) -> Result<CheckedModel, String> {
    let w: WireModel = serde_json::from_value(raw.clone()).map_err(|_| "The hub's model could not be read. Try again in a moment.".to_string())?;
    let mut good: Vec<(WirePart, Vec<f32>)> = Vec::new();
    let mut left_out = 0;
    for p in &w.parts {
        match serde_json::from_value::<WirePart>(p.clone()).ok().and_then(|wp| check_part(&wp).map(|v| (wp, v))) {
            Some(x) => good.push(x),
            None => left_out += 1,
        }
    }
    let colours: Vec<Option<String>> = good.iter().map(|(p, _)| p.colour.clone()).collect();
    let labels = part_labels(&colours);
    let verts: Vec<Vec<f32>> = good.iter().map(|(_, v)| v.clone()).collect();
    // The hub's bounds describe every part; once a part is left out, measure what is actually drawn.
    let extent = extent_of(if left_out == 0 { w.bounds.as_ref() } else { None }, &verts);
    let parts = good
        .into_iter()
        .zip(labels)
        .map(|((p, _), label)| DrawPart {
            hex: normalise_hex(p.colour.as_deref()).unwrap_or_else(|| PLAIN_HEX.to_string()),
            file_colour: normalise_hex(p.colour.as_deref()),
            label,
            vertex_count: p.vertex_count,
            triangle_count: p.triangle_count,
            vertices: p.vertices,
            indices: p.indices,
        })
        .collect();
    let colours_needed = if w.coloured { w.colours.len().max(1) } else { 1 };
    Ok(CheckedModel { parts, left_out, extent, colours_needed, triangle_count: w.triangle_count, decimated_from: w.decimated_from })
}

pub fn left_out_words(n: usize) -> Option<String> {
    match n {
        0 => None,
        1 => Some("1 part of this model couldn't be read and is left out.".into()),
        n => Some(format!("{n} parts of this model couldn't be read and are left out.")),
    }
}

pub fn size_text(e: &Extent) -> String {
    format!("{} \u{00D7} {} \u{00D7} {} mm", mm(e.width.round()), mm(e.depth.round()), mm(e.height.round()))
}

/// A 404 with no words of its own is a hub that predates the route.
fn old_hub(e: HubError, words: &str) -> HubError {
    match e {
        HubError::Refused { status: 404, ref reason, .. } if reason.starts_with(crate::hub::UNSAID_PREFIX) => {
            HubError::Refused { status: 404, reason: words.to_string(), fix: None, rejected: Vec::new(), retry_after_s: None }
        }
        other => other,
    }
}

pub async fn model_in(state: &crate::AppState, target: &ModelTarget, printer_id: Option<String>, remembered: Option<String>) -> Result<ModelView, String> {
    let t = target.clone();
    let (raw, printers, bed) = crate::with_hub(state, move |h| {
        let (t, printer_id, remembered) = (t.clone(), printer_id.clone(), remembered.clone());
        async move {
            let printers = match h.printers_raw().await {
                Ok(v) => printer_infos(&v),
                Err(e @ (HubError::NotPaired | HubError::HubSilent(_))) => return Err(e),
                Err(_) => Vec::new(),
            };
            let chosen = initial_printer(printer_id.as_deref(), remembered.as_deref(), &printers);
            let h = h.patient(PREVIEW_WAIT);
            let raw = h.preview_model(t.body()).await.map_err(|e| old_hub(e, OLD_HUB_MODEL))?;
            let bed = match &chosen {
                Some(id) => Some((id.clone(), h.bed_size(id).await.map(|b| plate_from_bed(&b)).unwrap_or_else(|e| Err(e.to_string())))),
                None => None,
            };
            Ok((raw, printers, bed))
        }
    })
    .await?;
    build_model_view(&target.name, &raw, &printers, bed)
}

/// Pure: the whole model screen from the hub's three answers.
pub fn build_model_view(name: &str, raw: &Value, printers: &[PrinterInfo], bed: Option<(String, Result<Plate, String>)>) -> Result<ModelView, String> {
    let m = check_model(raw)?;
    let chosen = bed.as_ref().map(|(id, _)| id.clone());
    let bed_result: Result<Plate, String> = match bed {
        Some((_, r)) => r,
        None if printers.is_empty() => Err(NO_PRINTER.into()),
        None => Err(CHOOSE_PRINTER.into()),
    };
    let colour = chosen.as_deref().and_then(|id| printers.iter().find(|p| p.id == id)).and_then(|p| colour_sentence(m.colours_needed, p));
    let file_colours: Vec<Option<String>> = m.parts.iter().map(|p| p.file_colour.clone()).collect();
    let plan = colours::plan(&file_colours, printers, chosen.as_deref());
    let st = stage(chosen, bed_result, m.extent.as_ref(), colour);
    let problem = m.parts.is_empty().then(|| NOTHING_DRAWABLE.to_string());
    Ok(ModelView {
        heading: name.to_string(),
        left_out: left_out_words(m.left_out),
        size_text: m.extent.as_ref().map(size_text),
        simplified: simplified_model(m.triangle_count, m.decimated_from),
        extent: m.extent,
        colours_needed: m.colours_needed,
        printers: printer_options(m.colours_needed, printers),
        colours: plan,
        stage: st,
        parts: m.parts,
        problem,
    })
}

/// He picked another printer: the colours its loaded filaments give each part, and the swatches to choose from.
pub async fn colours_in(state: &crate::AppState, printer_id: Option<String>, file_colours: Vec<Option<String>>) -> Result<colours::ColourPlan, String> {
    let printers = crate::with_hub(state, move |h| async move { Ok(printer_infos(&h.printers_raw().await?)) }).await?;
    Ok(colours::plan(&file_colours, &printers, printer_id.as_deref()))
}

/// He picked another printer: its plate, the fit and the camera, without reading the model again.
pub async fn stage_in(state: &crate::AppState, printer_id: &str, extent: Option<Extent>, colours_needed: usize) -> Result<Stage, String> {
    let id = printer_id.to_string();
    let (printers, bed) = crate::with_hub(state, move |h| {
        let id = id.clone();
        async move {
            let printers = printer_infos(&h.printers_raw().await?);
            let bed = h.bed_size(&id).await.map(|b| plate_from_bed(&b)).unwrap_or_else(|e| Err(e.to_string()));
            Ok((printers, bed))
        }
    })
    .await?;
    let colour = printers.iter().find(|p| p.id == printer_id).and_then(|p| colour_sentence(colours_needed, p));
    Ok(stage(Some(printer_id.to_string()), bed, extent.as_ref(), colour))
}

// ============================================================================================ the layer preview

#[derive(Debug, Clone, Deserialize, Default, PartialEq)]
pub struct TypeRow {
    #[serde(default)]
    pub name: Option<String>,
    #[serde(default)]
    pub length_mm: f64,
    #[serde(default)]
    pub share: f64,
    #[serde(default)]
    pub moves: u64,
}

#[derive(Debug, Clone, Deserialize, Default, PartialEq)]
pub struct ToolRow {
    #[serde(default)]
    pub index: Option<i64>,
    #[serde(default)]
    pub colour: Option<String>,
    /// Millimetres of FILAMENT (an older hub sent the nozzle's path here, about 30 times bigger).
    #[serde(default)]
    pub length_mm: f64,
    /// Grams: the slicer's own figure, or worked out when `grams_estimated`. Absent on an older hub.
    #[serde(default)]
    pub grams: Option<f64>,
    #[serde(default)]
    pub grams_estimated: Option<bool>,
}

/// The SUMMARY reply of `POST /v1/preview/toolpaths` (no `from`). `hub/printerpilot_hub/slicer/toolpaths.py`.
#[derive(Debug, Clone, Deserialize, Default, PartialEq)]
pub struct Summary {
    pub layer_count: usize,
    /// `[z, height]` per layer, 0-based. Either may be null when the G-code did not say.
    #[serde(default)]
    pub layers: Vec<Vec<Option<f64>>>,
    pub unit: f64,
    #[serde(default)]
    pub origin: Vec<f64>,
    #[serde(default)]
    pub bed: Option<Vec<f64>>,
    #[serde(default)]
    pub bounds: Option<Vec<f64>>,
    #[serde(default)]
    pub types: Vec<TypeRow>,
    #[serde(default)]
    pub tools: Vec<ToolRow>,
    #[serde(default)]
    pub filament_colours: Vec<String>,
    #[serde(default = "yes")]
    pub complete: bool,
    #[serde(default)]
    pub simplified_from: Option<u64>,
    #[serde(default)]
    pub moves: Option<u64>,
    #[serde(default)]
    pub has_travel: Option<bool>,
    /// `["scalars"]` from a hub that can send speed, fan, temperature, flow and layer time. Absent on older hubs.
    #[serde(default)]
    pub features: Option<Vec<String>>,
    /// Each scalar's lowest and highest value over the printing runs, so every client colours by the same scale.
    #[serde(default)]
    pub ranges: Option<Ranges>,
    /// The whole print's estimated time in seconds, and where it came from (`orca_scaled` or `feedrate`).
    #[serde(default)]
    pub estimated_time_s: Option<f64>,
    /// All the filament in grams, and whether any of it is worked out rather than the slicer's.
    #[serde(default)]
    pub grams_total: Option<f64>,
    #[serde(default)]
    pub grams_estimated: Option<bool>,
    #[serde(default)]
    pub time_source: Option<String>,
}

/// A key is absent when no run carries it, and then that colour scheme is not offered.
#[derive(Debug, Clone, Deserialize, Default, PartialEq)]
pub struct Ranges {
    #[serde(default)]
    pub speed: Option<Vec<f64>>,
    #[serde(default)]
    pub fan: Option<Vec<f64>>,
    #[serde(default)]
    pub temp: Option<Vec<f64>>,
    #[serde(default)]
    pub flow: Option<Vec<f64>>,
    #[serde(default)]
    pub width: Option<Vec<f64>>,
    #[serde(default)]
    pub height: Option<Vec<f64>>,
    #[serde(default)]
    pub layer_time: Option<Vec<f64>>,
}

fn yes() -> bool {
    true
}

impl Summary {
    pub fn z(&self, i: usize) -> Option<f64> {
        self.layers.get(i).and_then(|l| l.first().copied().flatten())
    }
    pub fn height(&self, i: usize) -> Option<f64> {
        self.layers.get(i).and_then(|l| l.get(1).copied().flatten())
    }
    /// The layer's estimated time in seconds (the third field, from a hub with `scalars`), or None.
    pub fn time(&self, i: usize) -> Option<f64> {
        self.layers.get(i).and_then(|l| l.get(2).copied().flatten())
    }
    /// Whether this hub can send per-run speed, fan, temperature and flow.
    pub fn has_scalars(&self) -> bool {
        self.features.as_ref().is_some_and(|f| f.iter().any(|x| x == "scalars"))
    }
}

/// One run on the wire: `[type, tool, width | null, point count]`, and with `scalars` asked for `[..., style, offset]`: the
/// fifth field indexes the layer's `styles` table, the sixth is where the run starts in the file (not used here).
#[derive(Debug, Clone, PartialEq)]
pub struct Run {
    pub kind: i64,
    pub tool: i64,
    pub width: Option<f64>,
    pub count: usize,
    pub style: Option<usize>,
}

impl<'de> Deserialize<'de> for Run {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        let v: Vec<Value> = Deserialize::deserialize(d)?;
        let bad = || serde::de::Error::custom("a run is [type, tool, width, count, ...]");
        if v.len() < 4 {
            return Err(bad());
        }
        Ok(Run {
            kind: v[0].as_i64().ok_or_else(bad)?,
            tool: v[1].as_i64().ok_or_else(bad)?,
            width: v[2].as_f64(),
            count: v[3].as_u64().ok_or_else(bad)? as usize,
            style: v.get(4).and_then(|x| x.as_u64()).map(|x| x as usize),
        })
    }
}

#[derive(Debug, Clone, Deserialize, PartialEq)]
pub struct WireLayer {
    pub n: usize,
    #[serde(default)]
    pub runs: Vec<Run>,
    #[serde(default)]
    pub points: String,
    #[serde(default)]
    pub simplified: Option<bool>,
    /// `[[speed mm/s, fan %, temp C, flow mm3/s]]`, each nullable; the runs' fifth field indexes it. Only with `scalars`.
    #[serde(default)]
    pub styles: Option<Vec<Vec<Option<f64>>>>,
}

/// The WINDOW reply (with `from`): some layers' geometry and where to go on.
#[derive(Debug, Clone, Deserialize, PartialEq)]
pub struct Window {
    #[serde(default)]
    pub from: usize,
    /// Each layer decoded on its own, so one bad layer is left out and counted.
    #[serde(default)]
    pub layers: Vec<Value>,
    #[serde(default)]
    pub next: Option<usize>,
    /// When `next` is the SAME layer: which part of it to ask for next.
    #[serde(default)]
    pub next_part: Option<usize>,
}

// ------------------------------------------------------------------------------------ feature names and colours

#[derive(Debug, Clone, PartialEq)]
pub struct Style {
    pub title: String,
    pub hex: String,
    pub known: bool,
}

/// Orca's own order in its legend.
pub const FEATURE_ORDER: [&str; 18] = [
    "outer wall", "inner wall", "overhang wall", "sparse infill", "internal solid infill", "top surface", "bottom surface", "bridge",
    "internal bridge", "gap infill", "skirt", "brim", "support", "support interface", "support transition", "prime tower", "ironing", "custom",
];

/// A presentation choice in the spirit of OrcaSlicer's Line Type colours, the phone's exactly.
const FEATURE_HEX: [(&str, &str); 18] = [
    ("outer wall", "#FF7D38"), ("inner wall", "#FFE64D"), ("overhang wall", "#2F5BFF"), ("sparse infill", "#B03029"),
    ("internal solid infill", "#9654CC"), ("top surface", "#F04040"), ("bottom surface", "#8C2F39"), ("bridge", "#4D80BA"),
    ("internal bridge", "#6FB3D2"), ("gap infill", "#FFFFFF"), ("skirt", "#00A98A"), ("brim", "#00876E"), ("support", "#3DDC84"),
    ("support interface", "#1E9E5A"), ("support transition", "#8BC34A"), ("prime tower", "#B3E3AB"), ("ironing", "#FF8C69"), ("custom", "#5ED194"),
];

/// A move that came before any `;TYPE:`. Distinct from an unrecognised NAME, which is the slicer's word.
pub const UNKNOWN_HEX: &str = "#C8C8D0";
pub const UNRECOGNISED_HEX: &str = "#7A8794";
pub const TRAVEL_HEX: &str = "#7FB6E8";
pub const WIPE_HEX: &str = "#E6C84A";
pub const TRAVEL_KEY: i64 = -1;
pub const WIPE_KEY: i64 = -2;
pub const TOOL_BASE: i64 = 100;
pub const NO_TOOL: i64 = 1000;

pub fn style(name: Option<&str>) -> Style {
    let Some(name) = name else { return Style { title: "Unknown".into(), hex: UNKNOWN_HEX.into(), known: false } };
    let key = name.to_lowercase();
    match FEATURE_HEX.iter().find(|(k, _)| *k == key) {
        Some((_, hex)) => Style { title: name.to_string(), hex: hex.to_string(), known: true },
        None => Style { title: name.to_string(), hex: UNRECOGNISED_HEX.into(), known: false },
    }
}

/// Row order for the legend: Orca's order, then everything else by length, then Unknown last.
pub fn legend_order(types: &[TypeRow]) -> Vec<usize> {
    let rank = |i: usize| -> (u8, f64) {
        match &types[i].name {
            None => (2, 0.0),
            Some(n) => match FEATURE_ORDER.iter().position(|k| *k == n.to_lowercase()) {
                Some(r) => (0, r as f64),
                None => (1, -types[i].length_mm),
            },
        }
    };
    let mut idx: Vec<usize> = (0..types.len()).collect();
    idx.sort_by(|a, b| rank(*a).partial_cmp(&rank(*b)).unwrap_or(std::cmp::Ordering::Equal));
    idx
}

/// "37 g", "126 g", or "9.4 g" under ten grams. Phone: `LayerFeatureStyle.gramsText`.
pub fn grams_text(g: f64) -> String {
    if g < 10.0 {
        format!("{g:.1} g")
    } else {
        format!("{g:.0} g")
    }
}

/// "191 g of filament in all" ("About ..." when any part is worked out), or None from a hub that sends no grams.
pub fn filament_total_text(s: &Summary) -> Option<String> {
    let g = s.grams_total.filter(|g| *g > 0.0)?;
    Some(format!("{}{} of filament in all", if s.grams_estimated == Some(true) { "About " } else { "" }, grams_text(g)))
}

/// "5.47 m" or "952 mm".
pub fn length_text(mm_: f64) -> String {
    if mm_ >= 1000.0 {
        format!("{:.2} m", mm_ / 1000.0)
    } else {
        format!("{mm_:.0} mm")
    }
}

/// "19.1%", "<0.1%", "0%".
pub fn share_text(share: f64) -> String {
    let pct = share * 100.0;
    if pct <= 0.0 {
        "0%".into()
    } else if pct < 0.1 {
        "<0.1%".into()
    } else {
        format!("{pct:.1}%")
    }
}

fn is_hex7(s: &str) -> bool {
    s.len() == 7 && s.starts_with('#') && u32::from_str_radix(&s[1..], 16).is_ok()
}

/// The tool's colour as the G-code gave it: `tools` first (what was printed with), then the file's filament list.
pub fn tool_colour(tool: i64, s: &Summary) -> Option<String> {
    if let Some(c) = s.tools.iter().find(|t| t.index == Some(tool)).and_then(|t| t.colour.as_deref()).filter(|c| is_hex7(c)) {
        return Some(c.to_string());
    }
    if tool >= 0 {
        if let Some(c) = s.filament_colours.get(tool as usize).filter(|c| is_hex7(c)) {
            return Some(c.clone());
        }
    }
    None
}

pub fn tool_key(tool: Option<i64>) -> i64 {
    tool.map(|t| TOOL_BASE + t).unwrap_or(NO_TOOL)
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct LegendRow {
    /// The key segments carry for this row (a type index, a tool key, or travel / wipe).
    pub key: i64,
    pub title: String,
    pub hex: String,
    pub length_text: String,
    pub share_text: String,
    pub known: bool,
}

pub fn line_type_rows(s: &Summary) -> Vec<LegendRow> {
    legend_order(&s.types)
        .into_iter()
        .map(|i| {
            let t = &s.types[i];
            let st = style(t.name.as_deref());
            LegendRow { key: i as i64, title: st.title, hex: st.hex, length_text: length_text(t.length_mm), share_text: share_text(t.share), known: st.known }
        })
        .collect()
}

/// One row per tool the print used, its colour (or the neutral one, never a guess), its WEIGHT and its share by weight. With no grams
/// (an old hub, whose length was the nozzle's path) the row shows only its share.
pub fn filament_rows(s: &Summary) -> Vec<LegendRow> {
    let by_weight = !s.tools.is_empty() && s.tools.iter().all(|t| t.grams.is_some());
    let amount = |t: &ToolRow| if by_weight { t.grams.unwrap_or(0.0) } else { t.length_mm };
    let total: f64 = s.tools.iter().map(amount).sum();
    let mut tools: Vec<&ToolRow> = s.tools.iter().collect();
    tools.sort_by_key(|t| t.index.unwrap_or(i64::MAX));
    tools
        .into_iter()
        .map(|t| LegendRow {
            key: tool_key(t.index),
            title: t.index.map(|i| format!("Filament {}", i + 1)).unwrap_or_else(|| "No tool named".into()),
            hex: t.index.and_then(|i| tool_colour(i, s)).unwrap_or_else(|| UNRECOGNISED_HEX.into()),
            length_text: t.grams.map(grams_text).unwrap_or_default(),
            share_text: share_text(if total > 0.0 { amount(t) / total } else { 0.0 }),
            known: t.index.and_then(|i| tool_colour(i, s)).is_some(),
        })
        .collect()
}

/// The schemes the picker offers, as (id, title). Line type always; Filament only when the G-code names a colour for at least
/// one tool; each number scheme only when the hub's summary carries its range (`schemes.rs`).
pub fn schemes(s: &Summary) -> Vec<(&'static str, &'static str)> {
    schemes::Colour::available(s).into_iter().map(|c| (c.id(), c.title())).collect()
}

// ------------------------------------------------------------------------------------ the readout

/// Orca's two-line readout: the layer number over its Z (`286` over `55.28`). A Z the file did not give is a dash.
pub fn readout(layer: usize, z: Option<f64>) -> (String, String) {
    (layer.to_string(), z.map(|z| format!("{z:.2}")).unwrap_or_else(|| "\u{2014}".into()))
}

pub fn layer_sentence(layer: usize, count: usize, z: Option<f64>, height: Option<f64>) -> String {
    let mut s = format!("Layer {layer} of {count}");
    match z {
        Some(z) => s += &format!(" \u{00B7} Z {z:.2} mm"),
        None => s += " \u{00B7} height not in the file",
    }
    if let Some(h) = height {
        s += &format!(" \u{00B7} {h:.2} mm thick");
    }
    s
}

/// A typed jump. None when it is not a layer this print has.
pub fn jump(text: &str, count: usize) -> Option<usize> {
    let n: usize = text.trim().parse().ok()?;
    (n >= 1 && n <= count).then_some(n)
}

pub fn clamp_layer(layer: i64, count: usize) -> usize {
    layer.clamp(1, count.max(1) as i64) as usize
}

pub fn layer_for_fraction(fraction: f64, count: usize) -> usize {
    let f = fraction.clamp(0.0, 1.0);
    clamp_layer((f * (count as f64 - 1.0)).round() as i64 + 1, count)
}

pub fn fraction_for_layer(layer: usize, count: usize) -> f64 {
    if count <= 1 {
        1.0
    } else {
        (clamp_layer(layer as i64, count) - 1) as f64 / (count - 1) as f64
    }
}

/// The Z the picture is cut at: the chosen layer's, or the highest known below it. None when no Z is known anywhere.
pub fn clip_z(layer: usize, s: &Summary) -> Option<f64> {
    let mut i = clamp_layer(layer as i64, s.layer_count) as i64 - 1;
    while i >= 0 {
        if let Some(z) = s.z(i as usize) {
            return Some(z);
        }
        i -= 1;
    }
    None
}

// ------------------------------------------------------------------------------------ honest words

pub fn simplified_layers(s: &Summary, any_layer_thinned: bool) -> Option<String> {
    if let (Some(from), Some(shown)) = (s.simplified_from, s.moves) {
        if from > shown {
            return Some(format!("Simplified preview: showing {} of {} moves. Full detail is kept for printing.", thousands(shown), thousands(from)));
        }
    }
    any_layer_thinned.then(|| "Simplified preview: some layers show fewer points than the file has. Full detail is kept for printing.".into())
}

pub fn loading_words(loaded: usize, count: usize) -> String {
    format!("Loading layers: {loaded} of {count}")
}

pub fn not_loaded_yet(loaded: usize) -> String {
    format!("Layers above {loaded} are still loading.")
}

pub fn no_heights(count: usize) -> String {
    if count == 1 {
        "1 layer has no height in this file, so it isn't drawn.".into()
    } else {
        format!("{count} layers have no height in this file, so they aren't drawn.")
    }
}

pub fn unreadable(count: usize) -> String {
    if count == 1 {
        "1 layer from the hub couldn't be read and is left out.".into()
    } else {
        format!("{count} layers from the hub couldn't be read and are left out.")
    }
}

pub fn stopped(after: usize, why: &str) -> String {
    format!("Layers after {after} couldn't be loaded. {why}")
}

// ------------------------------------------------------------------------------------ decoding a window

#[derive(Debug, Clone, PartialEq)]
pub enum RunKind {
    Feature(usize),
    Travel,
    Wipe,
}

#[derive(Debug, Clone, PartialEq)]
pub struct DecodedRun {
    pub kind: RunKind,
    pub tool: Option<i64>,
    pub width: Option<f64>,
    /// Bed coordinates, millimetres.
    pub points: Vec<[f32; 2]>,
    /// Speed, fan, temperature and flow, when the hub sent them.
    pub style: Option<schemes::RunStyle>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct DecodedLayer {
    pub number: usize,
    pub z: Option<f64>,
    pub height: Option<f64>,
    pub runs: Vec<DecodedRun>,
    pub thinned: bool,
}

/// A wire layer as runs of bed points, or None when it does not add up. A bad layer is left out and counted, never
/// drawn as garbage and never a crash.
pub fn decode_layer(l: &WireLayer, s: &Summary) -> Option<DecodedLayer> {
    if s.origin.len() != 2 || !(s.unit > 0.0) {
        return None;
    }
    let data = B64.decode(l.points.as_bytes()).ok()?;
    let total: usize = l.runs.iter().map(|r| r.count).sum();
    if l.runs.iter().any(|r| r.count < 2) || data.len() != total * 4 {
        return None;
    }
    if l.n < 1 || l.n > s.layer_count {
        return None;
    }
    let (ox, oy, u) = (s.origin[0] as f32, s.origin[1] as f32, s.unit as f32);
    let mut runs = Vec::with_capacity(l.runs.len());
    let mut at = 0;
    for r in &l.runs {
        let kind = match r.kind {
            -1 => RunKind::Travel,
            -2 => RunKind::Wipe,
            k if k >= 0 && (k as usize) < s.types.len() => RunKind::Feature(k as usize),
            _ => return None,
        };
        let points = (0..r.count)
            .map(|i| {
                let o = (at + i) * 4;
                let x = u16::from_le_bytes([data[o], data[o + 1]]);
                let y = u16::from_le_bytes([data[o + 2], data[o + 3]]);
                [ox + x as f32 * u, oy + y as f32 * u]
            })
            .collect();
        let style = r.style.and_then(|i| l.styles.as_ref().and_then(|t| t.get(i))).map(|row| schemes::RunStyle::from_row(row));
        runs.push(DecodedRun { kind, tool: (r.tool >= 0).then_some(r.tool), width: r.width, points, style });
        at += r.count;
    }
    Some(DecodedLayer { number: l.n, z: s.z(l.n - 1), height: s.height(l.n - 1), runs, thinned: l.simplified == Some(true) })
}

// ------------------------------------------------------------------------------------ framing

#[derive(Debug, Clone, PartialEq)]
pub struct LayerFraming {
    /// The bed point at the scene origin: the middle of the bed the file declares, else the middle of the print.
    pub centre: [f32; 2],
    pub plate: Option<Plate>,
    pub model_radius: f32,
    pub model_centre: [f32; 3],
    pub scene_radius: f32,
}

pub fn layer_framing(s: &Summary) -> LayerFraming {
    let b = s.bounds.clone().filter(|b| b.len() == 4).unwrap_or(vec![0.0; 4]);
    let top_z = (0..s.layer_count).filter_map(|i| s.z(i)).fold(0.0_f64, f64::max) as f32;
    let mut centre = [((b[0] + b[2]) / 2.0) as f32, ((b[1] + b[3]) / 2.0) as f32];
    let mut pl = None;
    if let Some(bed) = s.bed.as_ref().filter(|bed| bed.len() == 4 && bed[2] > bed[0] && bed[3] > bed[1]) {
        centre = [((bed[0] + bed[2]) / 2.0) as f32, ((bed[1] + bed[3]) / 2.0) as f32];
        pl = Some(plate(bed[2] - bed[0], bed[3] - bed[1], PlateSource::Slice));
    }
    let (w, d) = ((b[2] - b[0]) as f32, (b[3] - b[1]) as f32);
    let mc = [((b[0] + b[2]) / 2.0) as f32 - centre[0], top_z / 2.0, -(((b[1] + b[3]) / 2.0) as f32 - centre[1])];
    let mr = ((w * w + d * d + top_z * top_z).sqrt() / 2.0).max(20.0);
    let mut sr = mr;
    if let Some(p) = &pl {
        sr = sr.max(((p.width * p.width + p.depth * p.depth).sqrt() / 2.0) as f32);
    }
    LayerFraming { centre, plate: pl, model_radius: mr, model_centre: mc, scene_radius: sr }
}

impl LayerFraming {
    /// The phone's home: frame the PRINT, which is far smaller than the plate it stands on.
    pub fn home(&self) -> Camera {
        let mut c = Camera::framing(self.model_radius);
        c.target = self.model_centre;
        c
    }
}

// ------------------------------------------------------------------------------------ segments

/// Floats per segment handed to the webview: x0, z0, x1, z1 (scene X/Z), y (the top of the bead), width, thickness,
/// line-type key, filament key. A hub that sends numbers (speed, fan, ...) adds one band key per offered number scheme after
/// these (`schemes::stride`); an older hub's segments are exactly these nine.
pub const SEGMENT_FLOATS: usize = 9;

#[derive(Debug, Default, Clone, PartialEq)]
pub struct Packed {
    pub floats: Vec<f32>,
    /// (layer number, index of its first segment), in order.
    pub layer_starts: Vec<[u32; 2]>,
    pub skipped_no_z: usize,
}

/// Decoded layers as segments in SCENE coordinates: x = bed x - centre, z = -(bed y - centre) (the back of the bed is
/// away from the camera), y = the layer's Z. A layer with no Z is skipped and counted. Travel and wipe only when
/// asked for, as thin flat lines, as in Orca.
pub fn pack(layers: &[DecodedLayer], centre: [f32; 2], travel: bool, s: &Summary) -> Packed {
    let mut out = Packed::default();
    let scalars = schemes::Colour::scalars(s);
    let stride = SEGMENT_FLOATS + scalars.len();
    for l in layers {
        let Some(z) = l.z else {
            out.skipped_no_z += 1;
            continue;
        };
        out.layer_starts.push([l.number as u32, (out.floats.len() / stride) as u32]);
        let thick = l.height.unwrap_or(0.0) as f32;
        for r in &l.runs {
            let (line_key, fil_key, width, t) = match r.kind {
                RunKind::Feature(i) => (i as i64, tool_key(r.tool), r.width.unwrap_or(0.45) as f32, thick),
                RunKind::Travel if travel => (TRAVEL_KEY, TRAVEL_KEY, 0.12, 0.0),
                RunKind::Wipe if travel => (WIPE_KEY, WIPE_KEY, 0.12, 0.0),
                _ => continue,
            };
            // Under a number scheme a printing run is keyed by the step of the scale its number falls in; travel and wipe
            // keep their own keys under every scheme, so their legend rows work under every scheme.
            let bands: Vec<f32> = scalars
                .iter()
                .map(|c| if matches!(r.kind, RunKind::Feature(_)) { schemes::run_key(*c, r, l, s) } else { line_key } as f32)
                .collect();
            for w in r.points.windows(2) {
                let (a, b) = (w[0], w[1]);
                if ((b[0] - a[0]).powi(2) + (b[1] - a[1]).powi(2)).sqrt() <= 1e-4 {
                    continue;
                }
                out.floats.extend_from_slice(&[
                    a[0] - centre[0],
                    -(a[1] - centre[1]),
                    b[0] - centre[0],
                    -(b[1] - centre[1]),
                    z as f32,
                    width,
                    t,
                    line_key as f32,
                    fil_key as f32,
                ]);
                out.floats.extend_from_slice(&bands);
            }
        }
    }
    out
}

pub fn floats_b64(f: &[f32]) -> String {
    let mut bytes = Vec::with_capacity(f.len() * 4);
    for v in f {
        bytes.extend_from_slice(&v.to_le_bytes());
    }
    B64.encode(bytes)
}

// ------------------------------------------------------------------------------------ the views

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct LayerRow {
    pub top: String,
    pub bottom: String,
    pub sentence: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct LayersView {
    pub heading: String,
    pub layer_count: usize,
    pub layers: Vec<LayerRow>,
    pub line_type: Vec<LegendRow>,
    pub filament: Vec<LegendRow>,
    /// What the picture can be coloured by, each with its legend (`schemes.rs`).
    pub schemes: Vec<schemes::SchemeView>,
    /// Floats per packed segment in this print's windows.
    pub stride: usize,
    /// Set while the hub reads a big file in the background: nothing else in this view is filled in yet, and the screen asks
    /// again after `retry_ms`.
    pub reading: Option<reading::ReadingView>,
    /// An older hub sends no numbers: said when the picker offers only what it always did.
    pub has_numbers: bool,
    pub travel: LegendRow,
    pub wipe: LegendRow,
    pub has_travel: bool,
    pub plate: Option<Plate>,
    pub bed_note: Option<String>,
    pub camera: CameraView,
    pub notes: Vec<String>,
    pub empty_layer: String,
}

pub fn build_layers_view(name: &str, s: &Summary) -> LayersView {
    let f = layer_framing(s);
    let count = s.layer_count;
    let layers = (0..count)
        .map(|i| {
            let (top, bottom) = readout(i + 1, s.z(i));
            LayerRow { top, bottom, sentence: layer_sentence(i + 1, count, s.z(i), s.height(i)) }
        })
        .collect();
    let mut notes = Vec::new();
    if let Some(n) = simplified_layers(s, false) {
        notes.push(n);
    }
    if !s.complete {
        notes.push(INCOMPLETE.into());
    }
    let no_z = (0..count).filter(|i| s.z(*i).is_none()).count();
    if no_z > 0 {
        notes.push(no_heights(no_z));
    }
    let row = |key, title: &str, hex: &str| LegendRow { key, title: title.into(), hex: hex.into(), length_text: String::new(), share_text: String::new(), known: true };
    LayersView {
        heading: name.to_string(),
        layer_count: count,
        layers,
        line_type: line_type_rows(s),
        filament: filament_rows(s),
        schemes: schemes::scheme_views(s),
        stride: schemes::stride(s),
        reading: None,
        has_numbers: s.has_scalars(),
        travel: row(TRAVEL_KEY, "Travel", TRAVEL_HEX),
        wipe: row(WIPE_KEY, "Wipe", WIPE_HEX),
        has_travel: s.has_travel == Some(true),
        bed_note: f.plate.is_none().then(|| NO_BED_IN_FILE.to_string()),
        camera: camera_view(f.home(), f.model_radius, f.scene_radius),
        plate: f.plate,
        notes,
        empty_layer: EMPTY_LAYER.into(),
    }
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct WindowView {
    /// base64 of little-endian f32, `SEGMENT_FLOATS` per segment.
    pub segments: String,
    pub segment_count: usize,
    pub layer_starts: Vec<[u32; 2]>,
    /// The next layer to ask for; None when this was the last window or the load stopped.
    pub next: Option<usize>,
    /// When `next` is a layer still arriving in parts: which part to ask for. None when `next` is a new layer.
    pub next_part: Option<usize>,
    /// The highest layer now loaded.
    pub loaded: usize,
    pub loading_text: String,
    /// Said when the slider is above what has arrived: "Layers above 40 are still loading."
    pub still_loading: String,
    pub notes: Vec<String>,
    /// Said when the load stopped: the hub's words, after which layer.
    pub problem: Option<String>,
    /// Floats per segment in `segments`.
    pub stride: usize,
    /// Set while the hub is still reading the file: no layers in this reply, ask for the same window again after `retry_ms`.
    pub reading: Option<reading::ReadingView>,
}

impl WindowView {
    fn stopped_at(loaded: usize, stride: usize, problem: String) -> WindowView {
        WindowView {
            segments: String::new(),
            segment_count: 0,
            layer_starts: vec![],
            next: None,
            next_part: None,
            loaded,
            loading_text: String::new(),
            still_loading: not_loaded_yet(loaded),
            notes: vec![],
            problem: Some(problem),
            stride,
            reading: None,
        }
    }
}

pub fn build_window(raw: &Value, s: &Summary, travel: bool, loaded_before: usize) -> WindowView {
    let w: Window = match serde_json::from_value(raw.clone()) {
        Ok(w) => w,
        Err(_) => {
            return WindowView::stopped_at(loaded_before, schemes::stride(s), stopped(loaded_before, "The hub's answer could not be read. Try again in a moment."));
        }
    };
    let mut bad = 0;
    let mut thinned = false;
    let mut decoded = Vec::new();
    for v in &w.layers {
        match serde_json::from_value::<WireLayer>(v.clone()).ok().and_then(|l| decode_layer(&l, s)) {
            Some(d) => {
                thinned |= d.thinned;
                decoded.push(d)
            }
            None => bad += 1,
        }
    }
    let f = layer_framing(s);
    let p = pack(&decoded, f.centre, travel, s);
    let stride = schemes::stride(s);
    // A layer still arriving in parts is not loaded yet: it counts when its last part is in (so the rail, the loading words and
    // the guard below never treat half a layer as a whole one).
    let partial = w.next_part.is_some();
    let loaded = decoded.iter().map(|d| d.number).max().map(|m| if partial { m.saturating_sub(1) } else { m }).unwrap_or(loaded_before).max(loaded_before);
    let mut notes = Vec::new();
    if bad > 0 {
        notes.push(unreadable(bad));
    }
    if let Some(n) = simplified_layers(&Summary { simplified_from: None, ..s.clone() }, thinned) {
        notes.push(n);
    }
    // A next that does not move forward would ask for the same window for ever.
    let next = w.next.filter(|n| *n > loaded_before && *n <= s.layer_count);
    WindowView {
        segment_count: p.floats.len() / stride,
        segments: floats_b64(&p.floats),
        layer_starts: p.layer_starts,
        next,
        next_part: if next.is_some() { w.next_part } else { None },
        loaded,
        loading_text: if next.is_some() { loading_words(loaded, s.layer_count) } else { String::new() },
        still_loading: not_loaded_yet(loaded),
        notes,
        problem: None,
        stride,
        reading: None,
    }
}

/// The summaries kept between the summary call and the window calls, so each window does not re-read one. Refreshed every
/// time the preview is opened. Held by `AppState`, never by the process: with one shared store, five prints open across the
/// tests' many apps emptied it under each other, and a window then read its summary again.
#[derive(Default)]
pub struct Summaries(Mutex<HashMap<String, Summary>>);

impl Summaries {
    const KEPT: usize = 4;
    fn get(&self, key: &str) -> Option<Summary> {
        self.0.lock().unwrap_or_else(|e| e.into_inner()).get(key).cloned()
    }
    fn keep(&self, key: String, s: Summary) {
        let mut m = self.0.lock().unwrap_or_else(|e| e.into_inner());
        if m.len() >= Self::KEPT && !m.contains_key(&key) {
            m.clear();
        }
        m.insert(key, s);
    }
}

pub fn decode_summary(raw: &Value) -> Result<Summary, String> {
    let s: Summary = serde_json::from_value(raw.clone()).map_err(|_| "The hub's layer summary could not be read. Try again in a moment.".to_string())?;
    if s.layer_count == 0 {
        return Err("This G-code has no layers in it to show.".into());
    }
    Ok(s)
}

/// The summary, or the hub's "still reading" (with how far), or its words for a failure.
enum Fetched {
    Ready(Summary),
    Reading(reading::ReadingView),
}

fn call_key(target: &LayerTarget, what: &str) -> String {
    format!("{}|{what}", target.key())
}

async fn fetch_summary(state: &crate::AppState, target: &LayerTarget) -> Result<Fetched, String> {
    let t = target.clone();
    let raw = crate::with_hub(state, move |h| {
        let t = t.clone();
        async move { h.patient(PREVIEW_WAIT).preview_toolpaths(t.body(None, false, false)).await.map_err(|e| old_hub(e, OLD_HUB_LAYERS)) }
    })
    .await?;
    let call = call_key(target, "summary");
    if let Some(p) = reading::parsing_of(&raw) {
        return reading::still_reading(&call, &p, reading::STALL_LIMIT).map(Fetched::Reading);
    }
    reading::done_reading(&call);
    let s = decode_summary(&raw)?;
    state.viewer_summaries.keep(target.key(), s.clone());
    Ok(Fetched::Ready(s))
}

/// The layer preview's first call. While the hub reads a big file the view comes back with `reading` set and nothing else
/// filled in; the screen shows it and asks again after `retry_ms`.
pub async fn layers_in(state: &crate::AppState, target: &LayerTarget) -> Result<LayersView, String> {
    Ok(match fetch_summary(state, target).await? {
        Fetched::Ready(s) => build_layers_view(&target.name, &s),
        Fetched::Reading(r) => reading_layers_view(&target.name, r),
    })
}

/// The view while the hub is still reading: no layers yet, only what to say.
pub fn reading_layers_view(name: &str, r: reading::ReadingView) -> LayersView {
    let row = |key, title: &str, hex: &str| LegendRow { key, title: title.into(), hex: hex.into(), length_text: String::new(), share_text: String::new(), known: true };
    LayersView {
        heading: name.to_string(),
        layer_count: 0,
        layers: vec![],
        line_type: vec![],
        filament: vec![],
        schemes: vec![],
        stride: SEGMENT_FLOATS,
        reading: Some(r),
        has_numbers: false,
        travel: row(TRAVEL_KEY, "Travel", TRAVEL_HEX),
        wipe: row(WIPE_KEY, "Wipe", WIPE_HEX),
        has_travel: false,
        plate: None,
        bed_note: None,
        camera: camera_view(Camera::framing(20.0), 20.0, 20.0),
        notes: vec![],
        empty_layer: EMPTY_LAYER.into(),
    }
}

/// The summary kept from the first call, or read again when it was dropped (and then the hub may say it is still reading).
async fn summary_for_window(state: &crate::AppState, target: &LayerTarget) -> Result<Fetched, String> {
    let cached = state.viewer_summaries.get(&target.key());
    match cached {
        Some(s) => Ok(Fetched::Ready(s)),
        None => fetch_summary(state, target).await,
    }
}

pub async fn window_in(state: &crate::AppState, target: &LayerTarget, from: usize, loaded: usize, travel: bool) -> Result<WindowView, String> {
    window_part_in(state, target, from, 0, loaded, travel).await
}

/// `window_in` for part `part` of layer `from` (0: the layer's first or only part).
pub async fn window_part_in(state: &crate::AppState, target: &LayerTarget, from: usize, part: usize, loaded: usize, travel: bool) -> Result<WindowView, String> {
    let s = match summary_for_window(state, target).await {
        Ok(Fetched::Ready(s)) => s,
        Ok(Fetched::Reading(r)) => {
            let mut w = WindowView::stopped_at(loaded, SEGMENT_FLOATS, String::new());
            w.problem = None;
            w.reading = Some(r);
            return Ok(w);
        }
        Err(why) => return Err(why),
    };
    let stride = schemes::stride(&s);
    let (t, scalars) = (target.clone(), s.has_scalars());
    let got = crate::with_hub(state, move |h| {
        let t = t.clone();
        async move {
            let mut body = t.body(Some(from as u32), travel, scalars);
            if part > 0 {
                body["part"] = Value::from(part as u64);
            }
            match h.patient(PREVIEW_WAIT).preview_toolpaths(body).await {
                Ok(v) => Ok(Ok(v)),
                Err(e @ (HubError::NotPaired | HubError::HubSilent(_))) => Err(e),
                Err(e) => Ok(Err(e.to_string())),
            }
        }
    })
    .await?;
    let call = call_key(target, &format!("window{from}p{part}"));
    Ok(match got {
        Ok(raw) => match reading::parsing_of(&raw) {
            Some(p) => match reading::still_reading(&call, &p, reading::STALL_LIMIT) {
                Ok(r) => {
                    let mut w = WindowView::stopped_at(loaded, stride, String::new());
                    w.problem = None;
                    w.reading = Some(r);
                    w
                }
                Err(why) => WindowView::stopped_at(loaded, stride, stopped(loaded, &why)),
            },
            None => {
                reading::done_reading(&call);
                build_window(&raw, &s, travel, loaded)
            }
        },
        Err(why) => WindowView::stopped_at(loaded, stride, stopped(loaded, &why)),
    })
}

/// The rail for the two handles where they are now: the corrected handles, the words and the cut. From the summary the first
/// call kept; an unknown print is a sentence.
pub fn rail_in(state: &crate::AppState, target: &LayerTarget, low: i64, layer: i64, single: bool) -> Result<schemes::RailView, String> {
    let s = state.viewer_summaries.get(&target.key()).ok_or_else(|| "These layers are not open any more.".to_string())?;
    Ok(schemes::rail(&s, low, layer, single))
}

#[cfg(test)]
mod tests;
