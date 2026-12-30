//! THE MAKE TAB: its home (the phone's two doors) and the PREPARE flow for one model, plus the arrival card after a file
//! is added from this computer. A port of the phone's `MakeSources.swift`, `AdaptFlowModel.swift`, `AdaptFlowView.swift`
//! (the words), `ArrivalSheet.swift` / `ArrivalsModel.swift` (`ArrivalCopy`) and `CopiesModel.swift` (copies on a
//! prepared file). Every sentence, every decision and every request body is here; `src/Make.tsx` draws.
//!
//! THE USER'S RULES THIS FILE KEEPS, each one a test in `make/tests.rs` or `make/end_to_end.rs`:
//!
//! * **Prepare OPENS IN MAKE and never slices unasked**. Every apply this file builds says `"slice": false` (`apply_body`), and
//!   the ONLY request to `/v1/adapt/jobs/{id}/slice` is `slice_in`, reached from one button. The end-to-end tests read the fake
//!   hub's route table and find no `/slice` before that press.
//! * **The colour question**. Asked exactly where the phone asks: a
//!   printer whose answer carries `colour_mapping` (a real decision: the hub only sends it then), or a printer with FEWER colours
//!   than the file (`one_colour` offered on a `cannot`). Choosing the printer asks; it sends nothing. When the printer cannot say
//!   what is loaded the hub's own sentence says so (`basis_sentence`), the suggestion is labelled "the file's own order", and a
//!   tool it cannot describe is drawn hollow, never as white.
//! * **The answer reaches the start**: a hand-made map is sent as `colour_map` with `colour_map_told: true`; an accepted
//!   suggestion is sent as `colour_map` WITHOUT `colour_map_told`, because accepting is not telling. The hub's adapt sidecar
//!   carries the tool heads into the start; nothing new is needed on the hub or here.
//! * **No unnecessary brim**: nothing here sets, adds or suggests a brim. The hub's own advice arrives in a result's `warnings`
//!   and is shown as it wrote it (`PlanView.warnings`). A test pins that no body carries "brim".
//! * **Copies / fill the plate**, on a PREPARED file only: `{"adapt_job", "count"}` or `{"adapt_job", "fill": true}`, the phone's
//!   `CopiesRequest`. A refusal is the hub's sentence, with its "how many DO fit" offered as a number.
//! * **Slicer settings and CAD options on every file view.** This file does not build either: it says which existing
//!   screen to route to (`Slice.tsx` for "Slice it yourself", the Models tab for looking inside or changing a part).
//! * **Model render first**: the hub's own drawing of the file sits at the top of every view (`picture`), and once the
//!   file is sliced the plate the slicer drew (`/v1/queue/candidates/{job}/picture`).
//! * **Refusals verbatim**: every refusal is the hub's `reason` and `fix` (or, for a refused adapt, the engine's
//!   sentence), never re-worded.
//!
//! WHAT IS DELIBERATELY NOT HERE, and says so on screen rather than being a dead button: Meshy (the basic shapes door is
//! `shapes.rs`, the design workbench is `cad.rs`), the MakerWorld and Printables site browsers, the "ask for something different" assistant on a plan,
//! and an "All slicer settings" editor seeded with the prepared setup. See `home()`.
//!
//! THREAT MODEL, stated so nobody reviews it against one it never claimed: this guards against ACCIDENTS (a slice that
//! starts without a click, a colour decision taken for him, a sentence the app made up). It is not a defence against a
//! hub that lies.

use std::collections::{BTreeMap, HashMap};
use std::sync::{Mutex, OnceLock};

use serde::Serialize;
use serde_json::{json, Map, Value};

pub mod fits;
pub mod sizes;

// ------------------------------------------------------------------------------------- options the API takes

pub const ONE_COLOUR: &str = "one_colour";
pub const MERGE_COLOURS: &str = "merge_colours";
pub const USE_NEAREST_LEGAL: &str = "use_nearest_legal";
/// `ADAPT_OPTIONS` in the hub's `server.py`. An option the hub names that is not here is dropped, because a button for it
/// would be a promise the API refuses.
pub const SUPPORTED: [&str; 3] = [ONE_COLOUR, MERGE_COLOURS, USE_NEAREST_LEGAL];

pub fn takeable(offered: &[String]) -> Vec<String> {
    offered.iter().filter(|o| SUPPORTED.contains(&o.as_str())).cloned().collect()
}

/// Every comma-joined part is one the API takes.
pub fn is_takeable(option: &str) -> bool {
    let parts: Vec<&str> = option.split(',').filter(|p| !p.is_empty()).collect();
    !parts.is_empty() && parts.iter().all(|p| SUPPORTED.contains(p))
}

/// `taken` plus `new`, once each, sorted: taking one offer must not drop another already taken.
pub fn combined(taken: Option<&str>, new: &str) -> String {
    let mut parts: Vec<String> = taken.unwrap_or("").split(',').filter(|p| !p.is_empty()).map(str::to_string).collect();
    if !parts.iter().any(|p| p == new) {
        parts.push(new.to_string());
    }
    parts.sort();
    parts.join(",")
}

fn option_label(o: &str) -> String {
    match o {
        ONE_COLOUR => "in one colour".into(),
        MERGE_COLOURS => "with its colours merged".into(),
        USE_NEAREST_LEGAL => "with the fix applied".into(),
        other => other.into(),
    }
}

fn option_button(o: &str) -> String {
    match o {
        USE_NEAREST_LEGAL => "Fix it and adapt".into(),
        MERGE_COLOURS => "Merge to the colours it has".into(),
        other => format!("Adapt {}", option_label(other)),
    }
}

// ------------------------------------------------------------------------------------- the wire, read tolerantly
// The phone decodes every field as optional and a field of an unexpected type as absent (`AdaptMeasurement.init(from:)`).
// Reading a `Value` key by key does exactly that: nothing here can fail to decode, it can only find less.

fn s(v: &Value, k: &str) -> Option<String> {
    v.get(k).and_then(Value::as_str).map(str::to_string)
}
fn text(v: &Value, k: &str) -> Option<String> {
    s(v, k).filter(|t| !t.trim().is_empty())
}
fn i(v: &Value, k: &str) -> Option<i64> {
    v.get(k).and_then(|x| x.as_i64().or_else(|| x.as_f64().filter(|f| f.fract() == 0.0).map(|f| f as i64)))
}
fn f(v: &Value, k: &str) -> Option<f64> {
    v.get(k).and_then(Value::as_f64)
}
fn b(v: &Value, k: &str) -> Option<bool> {
    v.get(k).and_then(Value::as_bool)
}
fn strings(v: &Value, k: &str) -> Vec<String> {
    v.get(k).and_then(Value::as_array).map(|a| a.iter().filter_map(|x| x.as_str().map(str::to_string)).collect()).unwrap_or_default()
}
fn int_map(v: &Value, k: &str) -> BTreeMap<String, i64> {
    v.get(k)
        .and_then(Value::as_object)
        .map(|o| o.iter().filter_map(|(k, x)| x.as_i64().map(|n| (k.clone(), n))).collect())
        .unwrap_or_default()
}
fn text_map(v: &Value, k: &str) -> BTreeMap<String, String> {
    v.get(k)
        .and_then(Value::as_object)
        .map(|o| o.iter().filter_map(|(k, x)| x.as_str().map(|t| (k.clone(), t.to_string()))).collect())
        .unwrap_or_default()
}

/// One colour the FILE uses; `slot` is its number as the file counts them (1-based).
#[derive(Debug, Clone, PartialEq)]
pub struct Source {
    pub slot: i64,
    pub colour: Option<String>,
}

/// One colour LOADED on the printer; `slot` is the tool (0-based). `source == "unknown"`: the printer cannot say.
#[derive(Debug, Clone, PartialEq)]
pub struct Target {
    pub slot: i64,
    pub name: Option<String>,
    pub colour: Option<String>,
    pub source: Option<String>,
}

impl Target {
    pub fn is_unknown(&self) -> bool {
        self.source.as_deref() == Some("unknown")
    }
}

/// `#RRGGBB` (or `#RRGGBBAA`) and nothing else: a colour goes into a style, so nothing the hub sent reaches it unchecked.
pub fn hex(c: Option<String>) -> Option<String> {
    c.filter(|c| (c.len() == 7 || c.len() == 9) && c.starts_with('#') && c[1..].chars().all(|x| x.is_ascii_hexdigit()))
}

fn sources(v: &Value, k: &str) -> Vec<Source> {
    v.get(k)
        .and_then(Value::as_array)
        .map(|a| a.iter().filter_map(|x| Some(Source { slot: i(x, "slot")?, colour: hex(s(x, "colour")) })).collect())
        .unwrap_or_default()
}
fn targets(v: &Value, k: &str) -> Vec<Target> {
    v.get(k)
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(|x| Some(Target { slot: i(x, "slot")?, name: text(x, "name"), colour: hex(s(x, "colour")), source: s(x, "source") }))
                .collect()
        })
        .unwrap_or_default()
}

/// The colour numbers in an inspect refusal's `measurement`. Every other key (heights, extents) is ignored.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Measurement {
    pub colours_needed: Option<i64>,
    pub colours_available: Option<i64>,
    pub colours_loaded: Option<i64>,
    pub colours_are_loaded: Option<bool>,
    pub painted: bool,
    pub sources: Vec<Source>,
    pub targets: Vec<Target>,
    pub suggested: BTreeMap<String, i64>,
}

/// The colour question for a printer with enough colours (`AdaptEngine._colour_mapping`).
#[derive(Debug, Clone, PartialEq, Default)]
pub struct ColourMapping {
    pub sources: Vec<Source>,
    pub targets: Vec<Target>,
    pub suggested: BTreeMap<String, i64>,
    pub reasons: BTreeMap<String, String>,
    pub basis: Option<String>,
    pub basis_sentence: Option<String>,
}

/// One printer's answer from `POST /v1/adapt/inspect`.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct PrinterAnswer {
    pub id: String,
    pub name: String,
    pub status: Option<String>,
    pub reason: Option<String>,
    pub options: Vec<String>,
    pub already_native: bool,
    pub offer: Option<String>,
    pub measurement: Measurement,
    pub colour_mapping: Option<ColourMapping>,
}

/// A printer that has fewer colours than the file needs.
#[derive(Debug, Clone, PartialEq)]
pub struct Shortfall {
    pub needed: Option<i64>,
    pub available: Option<i64>,
    pub only_some_loaded: bool,
    pub hub_sentence: Option<String>,
    pub painted: bool,
    pub can_merge: bool,
    pub sources: Vec<Source>,
    pub targets: Vec<Target>,
    pub suggested: BTreeMap<String, i64>,
}

impl Shortfall {
    fn can_sort_by_hand(&self) -> bool {
        !self.painted && !self.sources.is_empty() && self.targets.len() >= 2
    }
}

impl PrinterAnswer {
    pub fn is_native(&self) -> bool {
        self.already_native
    }
    /// Only these two statuses can be adapted for. An unknown status offers nothing.
    pub fn can_adapt(&self) -> bool {
        !self.is_native() && matches!(self.status.as_deref(), Some("ready_to_adapt") | Some("unknown_fit"))
    }
    pub fn takeable_options(&self) -> Vec<String> {
        takeable(&self.options)
    }
    /// The hub offers `one_colour` ONLY for "fewer colours than the file", so the offer itself is the signal and the counts
    /// are a bonus: a hub that sends no counts still gets the colour question, with the hub's own sentence.
    pub fn shortfall(&self) -> Option<Shortfall> {
        let opts = self.takeable_options();
        if self.is_native() || self.status.as_deref() != Some("cannot") || !opts.iter().any(|o| o == ONE_COLOUR) {
            return None;
        }
        let m = &self.measurement;
        Some(Shortfall {
            needed: m.colours_needed,
            available: [m.colours_available, m.colours_loaded].into_iter().flatten().find(|n| *n > 0),
            only_some_loaded: m.colours_loaded.is_some() || m.colours_are_loaded == Some(true),
            hub_sentence: self.reason.clone(),
            painted: m.painted,
            can_merge: opts.iter().any(|o| o == MERGE_COLOURS),
            sources: m.sources.clone(),
            targets: m.targets.clone(),
            suggested: m.suggested.clone(),
        })
    }
}

/// `POST /v1/adapt/inspect`.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Inspection {
    pub sentence: Option<String>,
    pub has_no_origin: bool,
    pub why_no_origin: Option<String>,
    pub printers: Vec<PrinterAnswer>,
}

pub fn read_inspection(v: &Value) -> Inspection {
    let printers = v
        .get("printers")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(|p| {
                    let m = p.get("measurement").cloned().unwrap_or(Value::Null);
                    let cm = p.get("colour_mapping").filter(|c| c.is_object());
                    Some(PrinterAnswer {
                        id: s(p, "id")?,
                        name: s(p, "name")?,
                        status: s(p, "status"),
                        reason: text(p, "reason"),
                        options: strings(p, "options"),
                        already_native: b(p, "already_native") == Some(true),
                        offer: text(p, "offer"),
                        measurement: Measurement {
                            colours_needed: i(&m, "colours_needed"),
                            colours_available: i(&m, "colours_available"),
                            colours_loaded: i(&m, "colours_loaded"),
                            colours_are_loaded: b(&m, "colours_are_loaded"),
                            painted: b(&m, "painted") == Some(true),
                            sources: sources(&m, "sources"),
                            targets: targets(&m, "targets"),
                            suggested: int_map(&m, "suggested"),
                        },
                        colour_mapping: cm.map(|c| ColourMapping {
                            sources: sources(c, "sources"),
                            targets: targets(c, "targets"),
                            suggested: int_map(c, "suggested"),
                            reasons: text_map(c, "reasons"),
                            basis: s(c, "basis"),
                            basis_sentence: text(c, "basis_sentence"),
                        }),
                    })
                })
                .collect()
        })
        .unwrap_or_default();
    let sentence = text(v, "sentence")
        .or_else(|| text(v, "summary"))
        .or_else(|| text(v, "source_printer").map(|p| format!("This was prepared for {p}.")));
    let origin_known = b(v, "origin_known");
    let has_origin = v.get("origin").map_or(false, |o| !o.is_null());
    let why = text(v, "why_no_origin");
    Inspection {
        sentence,
        has_no_origin: origin_known == Some(false) || (origin_known.is_none() && !has_origin && why.is_some()),
        why_no_origin: why,
        printers,
    }
}

/// A finished adapt's result (`AdaptResult`). `raw` is kept for the structured diff.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct AdaptResult {
    pub ok: Option<bool>,
    pub status: Option<String>,
    pub printer_id: Option<String>,
    pub printer_name: Option<String>,
    pub headline: Option<String>,
    pub reason: Option<String>,
    pub options: Vec<String>,
    pub warnings: Vec<String>,
    pub adapted_path: Option<String>,
    pub raw: Value,
}

impl AdaptResult {
    /// A real, finished slice. `ok: false` is never ready, whatever else the hub says.
    pub fn is_ready(&self) -> bool {
        self.ok != Some(false) && self.status.as_deref() == Some("ready")
    }
    /// Converted and written, deliberately NOT sliced.
    pub fn is_prepared(&self) -> bool {
        self.ok != Some(false) && self.status.as_deref() == Some("prepared")
    }
    pub fn takeable_options(&self) -> Vec<String> {
        takeable(&self.options)
    }
    /// The engine's own sentence for a refusal or failure. Never a code.
    pub fn sentence(&self) -> String {
        self.reason
            .clone()
            .or_else(|| self.headline.clone())
            .unwrap_or_else(|| "This could not be adapted, and your hub did not say why.".to_string())
    }
    fn printer(&self) -> String {
        self.printer_name.clone().unwrap_or_else(|| "printer".to_string())
    }
}

pub fn read_result(v: &Value) -> AdaptResult {
    AdaptResult {
        ok: b(v, "ok"),
        status: s(v, "status"),
        printer_id: s(v, "printer_id"),
        printer_name: text(v, "printer_name"),
        headline: text(v, "headline"),
        reason: text(v, "reason"),
        options: strings(v, "options"),
        warnings: strings(v, "warnings"),
        adapted_path: text(v, "adapted_path"),
        raw: v.clone(),
    }
}

/// `POST /v1/adapt/apply` (202) and `GET /v1/adapt/jobs/{id}`.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Job {
    pub job_id: String,
    pub state: String,
    pub stage: Option<String>,
    pub message: Option<String>,
    pub elapsed: Option<f64>,
    pub steps: Option<Vec<(String, Option<String>)>>,
    pub result: Option<AdaptResult>,
}

impl Job {
    pub fn is_finished(&self) -> bool {
        self.state == "done" || self.state == "failed"
    }
}

pub fn read_job(v: &Value) -> Option<Job> {
    let p = v.get("progress").cloned().unwrap_or(Value::Null);
    Some(Job {
        job_id: s(v, "job_id")?,
        state: s(v, "state").unwrap_or_default(),
        stage: s(&p, "stage"),
        message: text(&p, "message"),
        elapsed: f(&p, "elapsed_s"),
        steps: v.get("steps").and_then(Value::as_array).map(|a| {
            a.iter().filter_map(|x| Some((s(x, "step")?, text(x, "detail")))).collect()
        }),
        result: v.get("result").filter(|r| r.is_object()).map(read_result),
    })
}

// ------------------------------------------------------------------------------------- request bodies
// Each is the phone's encoder output for the same inputs (`HubCoding.makeEncoder`: snake_case keys, nil omitted).

/// `POST /v1/adapt/inspect`: the phone encodes `["path": path]`.
pub fn inspect_body(path: &str) -> Value {
    json!({ "path": path })
}

/// What an apply carries, besides the file: which printer, any option taken, and the colour answer.
#[derive(Debug, Clone, PartialEq)]
pub struct Apply {
    pub printer_id: String,
    pub printer_name: String,
    pub option: Option<String>,
    pub colour_map: Option<BTreeMap<String, i64>>,
    /// True only for a map HE made. An accepted suggestion is not a statement of what is in his tools.
    pub told: bool,
}

/// `POST /v1/adapt/apply`, as the phone's `AdaptApplyRequest(path:printer:option:colourMap:slice:false:colourMapTold:)`.
/// `slice` is ALWAYS false: preparing never slices. `colour_map_told` is sent only when true.
pub fn apply_body(path: &str, a: &Apply) -> Value {
    let mut o = Map::new();
    o.insert("path".into(), json!(path));
    o.insert("printer".into(), json!(a.printer_id));
    if let Some(opt) = &a.option {
        o.insert("option".into(), json!(opt));
    }
    if let Some(m) = &a.colour_map {
        o.insert("colour_map".into(), json!(m));
    }
    o.insert("slice".into(), json!(false));
    if a.told {
        o.insert("colour_map_told".into(), json!(true));
    }
    Value::Object(o)
}

/// The range the copies control allows (`CopiesLogic.range`).
pub const COPIES_MAX: u32 = 400;

/// `POST /v1/adapt/copies` on a prepared file: `CopiesRequest(adaptJob:count:fill:)`.
pub fn copies_body(job: &str, count: Option<u32>, fill: bool) -> Value {
    if fill {
        json!({ "adapt_job": job, "fill": true })
    } else {
        json!({ "adapt_job": job, "count": count.unwrap_or(1).clamp(1, COPIES_MAX) })
    }
}

/// `POST /v1/queue` for a sliced adapt job: `AddToQueueRequest(adaptJob:printer:nil:name:nil)`. No `printer`: the
/// destination is chosen at Start, on the Queue screen, where it belongs.
pub fn queue_body(job: &str) -> Value {
    json!({ "adapt_job": job })
}

/// The `metadata` part of `POST /v1/library/models` for a file from this computer: the phone's `ModelOrigin` for a
/// shared file (`clientId`, `kind: "file"`, `filename`), nil fields left out.
pub fn import_metadata(client_id: &str, filename: &str) -> Value {
    json!({ "client_id": client_id, "kind": "file", "filename": filename })
}

/// A file name safe to put in a multipart header: no quotes, no line breaks (the phone strips the same three).
pub fn safe_filename(name: &str) -> String {
    let n: String = name.chars().filter(|c| !matches!(c, '"' | '\r' | '\n')).collect();
    let n = n.rsplit(['/', '\\']).next().unwrap_or("").trim().to_string();
    if n.is_empty() {
        "model".to_string()
    } else {
        n
    }
}

/// The multipart body: `metadata` (JSON) first, then `file`. The hub reads the parts in that order (`library_add`).
pub fn import_multipart(boundary: &str, metadata: &Value, filename: &str, bytes: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(bytes.len() + 512);
    out.extend_from_slice(
        format!("--{boundary}\r\nContent-Disposition: form-data; name=\"metadata\"\r\nContent-Type: application/json\r\n\r\n").as_bytes(),
    );
    out.extend_from_slice(metadata.to_string().as_bytes());
    out.extend_from_slice(b"\r\n");
    out.extend_from_slice(
        format!(
            "--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{}\"\r\nContent-Type: application/octet-stream\r\n\r\n",
            safe_filename(filename)
        )
        .as_bytes(),
    );
    out.extend_from_slice(bytes);
    out.extend_from_slice(format!("\r\n--{boundary}--\r\n").as_bytes());
    out
}

/// The multipart body for a LINK (a bookmark): the `metadata` part alone. The hub takes "no file part" as a bookmark.
pub fn bookmark_multipart(boundary: &str, metadata: &Value) -> Vec<u8> {
    let mut out = format!("--{boundary}\r\nContent-Disposition: form-data; name=\"metadata\"\r\nContent-Type: application/json\r\n\r\n").into_bytes();
    out.extend_from_slice(metadata.to_string().as_bytes());
    out.extend_from_slice(format!("\r\n--{boundary}--\r\n").as_bytes());
    out
}

/// A pasted or opened model-page link into the Library, as the phone's share sheet and paste do (review gap 16): a
/// bookmark through `POST /v1/library/models`. Nothing is downloaded and nothing is printed. `client_id` is the screen's,
/// so pressing Add twice gives the same one entry.
pub async fn bookmark_in(state: &crate::AppState, url: &str, client_id: &str) -> Result<Arrived, String> {
    let review = crate::outside::link_review(url)?;
    let meta = crate::outside::bookmark_metadata(client_id, &review);
    let entry = crate::with_hub(state, move |h| {
        let meta = meta.clone();
        async move { h.library_bookmark(&meta).await }
    })
    .await?;
    let shown = text(&entry, "name").unwrap_or_else(|| review.site.clone());
    Ok(Arrived { added_line: LINK_ADDED.to_string(), name: shown, path: text(&entry, "path"), flow: None })
}

pub const LINK_NEEDS_DIRECT: &str = "Saving a link from this computer needs a direct connection to your hub, and this computer reaches it through PrinterPilot's relay. Save it from your phone, or from the hub's own Mac.";

pub const LINK_ADDED: &str = "Saved to your Library as a link. Open it in Make to download the model when you are ready.";

// ------------------------------------------------------------------------------------- the sentences

pub const NO_RESULT: &str = "Your hub finished, but sent no result.";
pub const JOB_GONE: &str = "Your hub no longer has this job. It may have restarted. Try adapting again.";
pub const PREPARED_GONE: &str = "Your hub no longer has this prepared file. It may have restarted. Prepare it again, then slice it.";
pub const LOST_TOUCH: &str = "Lost touch with your hub. The job may still be running there.";
pub const UNAVAILABLE: &str =
    "This hub can't adapt models for your printers yet, so there is nothing to offer here. Your model is saved.";
pub const LOADING: &str = "Checking what this was prepared for...";
pub const NO_SENTENCE: &str = "I couldn't read what this was prepared for.";
pub const PROGRESS_NOTE: &str = "Slicing takes real time. Your hub is doing the work, and this screen updates as it goes.";
pub const PAINTED_NOTE: &str = "The colours on this model are painted onto its surface, so I can't merge or sort them automatically. Merging works on whole parts, and getting painted colour wrong without telling you is worse than not doing it.";
pub const STATE_NOTE: &str = "That count is what is loaded at the moment, and it changes when more spools are loaded.";
pub const HAND_NOTE: &str = "Whatever you choose here I will remember for the tools the printer can't describe, so you aren't asked from nothing next time.";
/// The phone's line, minus "change any setting you like": this computer has no settings editor for a prepared file, so
/// promising one would be a sentence the app does not keep.
pub const NOT_SLICED_YET: &str = "Not sliced yet. Look it over, then slice it when you're ready.";
pub const SESSION_GONE: &str = "This screen was closed. Open the model again.";
/// After "Add to the queue": a print starts from the queue, which is the existing, separate, deliberate step.
pub const PRINT_FROM_QUEUE: &str = "It is in your queue. Start it from the Queue screen, where you choose the printer and it is checked first.";
pub const IMPORT_NEEDS_DIRECT: &str = "Adding a file from this computer needs a direct connection to your hub, and this computer reaches it through PrinterPilot's relay, which cannot carry a file. Put the file in your PrinterPilot folder on the hub's Mac instead.";
/// What the render is, when the file is prepared but not sliced: the hub cannot draw the converted project (it lives in
/// the hub's own data folder, which its picture route does not read), so the picture is of the model as it was opened.
pub const PREPARED_PICTURE: &str = "Your model as you opened it. The plate your printer will print is drawn once it is sliced.";
pub const SLICED_PICTURE: &str = "The plate as the slicer laid it out.";

fn open_label(printer: &str) -> String {
    format!("Open in Make for {printer}")
}

pub fn adapt_failed(printer_name: &str) -> String {
    format!("Your hub can't adapt models for {printer_name} right now.")
}

pub fn step_title(step: &str) -> String {
    let t = step.replace('_', " ");
    let mut c = t.chars();
    match c.next() {
        Some(first) => first.to_uppercase().collect::<String>() + c.as_str(),
        None => t,
    }
}

fn capitalised(t: &str) -> String {
    let mut c = t.chars();
    match c.next() {
        Some(first) => first.to_uppercase().collect::<String>() + c.as_str(),
        None => String::new(),
    }
}

pub fn elapsed(sec: f64) -> String {
    let s = sec.max(0.0) as i64;
    if s < 60 {
        format!("{s} s")
    } else {
        format!("{} min {} s", s / 60, s % 60)
    }
}

/// "1 copy", "9 copies".
pub fn copies_label(n: u32) -> String {
    if n == 1 {
        "1 copy".into()
    } else {
        format!("{n} copies")
    }
}

// ------------------------------------------------------------------------------------- the offer

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct OfferAction {
    /// `printer|option` (option empty for a plain open). What `make_press` is given back.
    pub id: String,
    pub label: String,
    #[serde(skip)]
    pub printer_id: String,
    #[serde(skip)]
    pub option: Option<String>,
    /// Pressing this does not start anything: the next step is the colour question.
    #[serde(skip)]
    pub asks_about_colours: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct OfferRow {
    pub printer_id: String,
    pub name: String,
    /// The engine's own sentence for a refusal or an uncertain fit, or the "already prepared" line.
    pub note: Option<String>,
    /// True when the note IS the answer (no button under it), so it is drawn as text, not as a caption.
    pub note_is_the_answer: bool,
    pub actions: Vec<OfferAction>,
}

/// One row per printer, each decided on ITS OWN answer (`AdaptFlowModel.offerRows`).
pub fn offer_rows(insp: &Inspection) -> Vec<OfferRow> {
    insp.printers
        .iter()
        .map(|p| {
            let mut actions = vec![];
            let mut note = None;
            let plain = |asks: bool| OfferAction {
                id: format!("{}|", p.id),
                label: open_label(&p.name),
                printer_id: p.id.clone(),
                option: None,
                asks_about_colours: asks,
            };
            if p.is_native() {
                note = Some(p.offer.clone().unwrap_or_else(|| format!("Already prepared for your {}.", p.name)));
            } else if p.can_adapt() {
                actions.push(plain(p.colour_mapping.is_some()));
                if p.status.as_deref() == Some("unknown_fit") {
                    note = p.reason.clone();
                }
            } else if p.shortfall().is_some() {
                // OPENING IS THE FIRST STEP, THE COLOUR QUESTION THE SECOND: no note, the colour decision is not the headline.
                actions.push(plain(true));
            } else {
                note = Some(p.reason.clone().unwrap_or_else(|| format!("Your {} can't take this.", p.name)));
                for o in p.takeable_options() {
                    actions.push(OfferAction {
                        id: format!("{}|{}", p.id, o),
                        label: format!("Adapt for {} {}", p.name, option_label(&o)),
                        printer_id: p.id.clone(),
                        option: Some(o),
                        asks_about_colours: false,
                    });
                }
            }
            OfferRow {
                printer_id: p.id.clone(),
                name: p.name.clone(),
                note_is_the_answer: note.is_some() && actions.is_empty(),
                note,
                actions,
            }
        })
        .collect()
}

// ------------------------------------------------------------------------------------- the colour question

#[derive(Debug, Clone, PartialEq)]
pub struct ColourChoice {
    pub printer_id: String,
    pub printer_name: String,
    pub sentence: String,
    pub state_note: Option<String>,
    pub painted_note: Option<String>,
    pub can_merge: bool,
    pub can_sort_by_hand: bool,
    pub sources: Vec<Source>,
    pub targets: Vec<Target>,
    pub suggested: BTreeMap<String, i64>,
    /// A SUGGESTION he can overrule (the printer has enough colours), not a shortfall.
    pub is_suggestion: bool,
    pub reasons: BTreeMap<String, String>,
    pub basis_sentence: Option<String>,
    pub file_order: bool,
}

/// THE WORDS FOLLOW WHAT THE NUMBER IS, NOT WHICH PRINTER IT IS (`AdaptFlowModel.colourChoice`).
pub fn shortfall_choice(p: &PrinterAnswer, s: &Shortfall) -> ColourChoice {
    let name = &p.name;
    let n = s.needed.map(|n| format!("{n} colours")).unwrap_or_else(|| format!("more colours than your {name} has"));
    let mut sentence = format!("This uses {n}.");
    let mut state_note = None;
    if let Some(m) = s.available {
        if s.only_some_loaded {
            sentence += &format!(" Your {name} has {m} colour{} loaded right now.", if m == 1 { "" } else { "s" });
            state_note = Some(STATE_NOTE.to_string());
        } else if m == 1 {
            sentence += &format!(" Your {name} prints one colour at a time.");
        } else {
            sentence += &format!(" Your {name} can print {m} at once.");
        }
    } else if let (Some(h), None) = (&s.hub_sentence, s.needed) {
        sentence = h.clone();
    }
    ColourChoice {
        printer_id: p.id.clone(),
        printer_name: name.clone(),
        sentence,
        state_note,
        painted_note: s.painted.then(|| PAINTED_NOTE.to_string()),
        can_merge: s.can_merge && !s.painted,
        can_sort_by_hand: s.can_sort_by_hand(),
        sources: s.sources.clone(),
        targets: s.targets.clone(),
        suggested: s.suggested.clone(),
        is_suggestion: false,
        reasons: BTreeMap::new(),
        basis_sentence: None,
        file_order: false,
    }
}

/// THE COLOUR QUESTION FOR A PRINTER THAT HAS ENOUGH COLOURS (`AdaptFlowModel.mappingChoice`). The hub sends it only where
/// there is a real decision; this never invents one.
pub fn mapping_choice(p: &PrinterAnswer, m: &ColourMapping) -> ColourChoice {
    ColourChoice {
        printer_id: p.id.clone(),
        printer_name: p.name.clone(),
        sentence: format!("This uses {} colours. Which of your {}'s colours should each one go on?", m.sources.len(), p.name),
        state_note: m.basis_sentence.clone(),
        painted_note: None,
        can_merge: false,
        can_sort_by_hand: !m.sources.is_empty() && m.targets.len() >= 2,
        sources: m.sources.clone(),
        targets: m.targets.clone(),
        suggested: m.suggested.clone(),
        is_suggestion: true,
        reasons: m.reasons.clone(),
        basis_sentence: m.basis_sentence.clone(),
        file_order: m.basis.as_deref() == Some("file_order"),
    }
}

/// The hand sorter's starting point: the hub's suggestion where it names a loaded tool, else the first tool.
pub fn begin_hand(c: &ColourChoice) -> Option<BTreeMap<i64, i64>> {
    if !c.can_sort_by_hand {
        return None;
    }
    Some(
        c.sources
            .iter()
            .filter_map(|src| {
                let sug = c.suggested.get(&src.slot.to_string()).copied();
                let tool = sug.filter(|t| c.targets.iter().any(|x| x.slot == *t)).or_else(|| c.targets.first().map(|t| t.slot))?;
                Some((src.slot, tool))
            })
            .collect(),
    )
}

/// A tool he picked for one of the file's colours. Only a loaded tool is accepted.
pub fn set_hand(c: &ColourChoice, hand: &mut BTreeMap<i64, i64>, colour: i64, tool: i64) -> bool {
    if !c.targets.iter().any(|t| t.slot == tool) || !hand.contains_key(&colour) {
        return false;
    }
    hand.insert(colour, tool);
    true
}

pub fn target_name(t: &Target) -> String {
    if t.is_unknown() {
        return format!("Tool {}, colour not known", t.slot + 1);
    }
    let mut out = format!("Tool {}", t.slot + 1);
    if let Some(n) = &t.name {
        out += &format!(", {n}");
    }
    if t.source.as_deref() == Some("you_said") {
        out += " (you said)";
    }
    out
}

// ------------------------------------------------------------------------------------- the session

/// A job the screen is waiting on.
#[derive(Debug, Clone, PartialEq)]
pub struct Working {
    pub job_id: String,
    pub printer_name: String,
    pub steps: Vec<(String, Option<String>)>,
    pub message: Option<String>,
    pub elapsed: f64,
}

impl Working {
    pub fn from_job(job: &Job, printer_name: &str) -> Working {
        let mut w = Working { job_id: job.job_id.clone(), printer_name: printer_name.to_string(), steps: vec![], message: None, elapsed: 0.0 };
        w.update(job);
        w
    }
    pub fn update(&mut self, job: &Job) {
        if let Some(st) = &job.steps {
            self.steps = st.clone();
        }
        self.message = job.message.clone();
        if let Some(e) = job.elapsed {
            self.elapsed = e;
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum Phase {
    Loading,
    Offer,
    Unavailable,
    Working(Working),
    Plan(AdaptResult),
    Refused(AdaptResult),
    Failed(String),
}

/// Copies on the prepared plate (`CopiesModel`).
#[derive(Debug, Clone, PartialEq)]
pub struct Copies {
    pub placed: u32,
    pub note: Option<String>,
    pub problem: Option<String>,
    pub max_fit: Option<u32>,
    pub refused_max: Option<u32>,
    /// An older hub with no copies route: the control hides itself rather than showing an error.
    pub unavailable: bool,
}

impl Default for Copies {
    fn default() -> Self {
        Copies { placed: 1, note: None, problem: None, max_fit: None, refused_max: None, unavailable: false }
    }
}

#[derive(Debug, Clone, PartialEq, Default)]
pub struct Session {
    pub path: String,
    pub name: String,
    pub inspection: Option<Inspection>,
    pub phase: Option<Phase>,
    pub colour: Option<ColourChoice>,
    pub hand: Option<BTreeMap<i64, i64>>,
    pub last_apply: Option<Apply>,
    /// The hub job that PREPARED the file (what "Slice it" slices) and the one that SLICED it (what the queue takes).
    pub prepared_job: Option<String>,
    pub sliced_job: Option<String>,
    pub slicing: Option<Working>,
    pub slice_problem: Option<String>,
    pub copies: Copies,
    /// A file that ALREADY holds this many copies (made by "Prepare N for the X" from the how-many-fit panel), with the
    /// model and printer it was made from. Its copies control is hidden: asking again would multiply the set.
    pub plate_copies: Option<u32>,
    pub origin: Option<(String, String)>,
    pub queued: bool,
    pub queue_note: Option<String>,
    pub queue_problem: Option<String>,
    /// Consecutive polls that failed. At `MAX_MISSES` the screen stops waiting.
    pub misses: u32,
    /// A request is in flight; a second press is ignored.
    pub busy: bool,
}

pub const MAX_MISSES: u32 = 5;

impl Session {
    pub fn new(path: &str, name: &str) -> Session {
        Session { path: path.to_string(), name: name.to_string(), phase: Some(Phase::Loading), ..Default::default() }
    }
    pub fn phase(&self) -> &Phase {
        self.phase.as_ref().unwrap_or(&Phase::Loading)
    }
    fn answer_for(&self, printer_id: &str) -> Option<&PrinterAnswer> {
        self.inspection.as_ref()?.printers.iter().find(|p| p.id == printer_id)
    }
    /// Everything a fresh adaptation starts without.
    fn reset_for_apply(&mut self) {
        self.colour = None;
        self.hand = None;
        self.prepared_job = None;
        self.sliced_job = None;
        self.slicing = None;
        self.slice_problem = None;
        self.copies = Copies::default();
        self.queued = false;
        self.queue_note = None;
        self.queue_problem = None;
        self.misses = 0;
    }
    pub fn back_to_offer(&mut self) {
        if self.busy || matches!(self.phase(), Phase::Working(_)) {
            return;
        }
        self.colour = None;
        self.hand = None;
        self.phase = Some(if self.inspection.is_some() { Phase::Offer } else { Phase::Loading });
    }
}

/// What a press on the offer asks for: a question on screen (nothing sent), or an apply.
#[derive(Debug, Clone, PartialEq)]
pub enum Next {
    /// Nothing to send: the screen changed (a question opened, a choice moved), or the press was not possible.
    Stay,
    Apply(Apply),
}

/// "Open in Make for X" (or a refusal's option). A printer with a colour decision gets the QUESTION; nothing is sent.
pub fn press(sess: &mut Session, action_id: &str) -> Next {
    if !matches!(sess.phase(), Phase::Offer) || sess.busy {
        return Next::Stay;
    }
    let Some(insp) = &sess.inspection else { return Next::Stay };
    let Some(action) = offer_rows(insp).into_iter().flat_map(|r| r.actions).find(|a| a.id == action_id) else { return Next::Stay };
    let Some(p) = sess.answer_for(&action.printer_id).cloned() else { return Next::Stay };
    if action.asks_about_colours {
        if let Some(m) = &p.colour_mapping {
            sess.colour = Some(mapping_choice(&p, m));
            sess.hand = None;
            return Next::Stay;
        }
        if let Some(s) = p.shortfall() {
            sess.colour = Some(shortfall_choice(&p, &s));
            sess.hand = None;
            return Next::Stay;
        }
    }
    apply_for(&p, action.option, None, false)
}

fn apply_for(p: &PrinterAnswer, option: Option<String>, colour_map: Option<BTreeMap<String, i64>>, told: bool) -> Next {
    if let Some(o) = &option {
        if !is_takeable(o) {
            return Next::Stay;
        }
    }
    Next::Apply(Apply { printer_id: p.id.clone(), printer_name: p.name.clone(), option, colour_map, told })
}

/// The colour question's answers. `back` closes the question; `hand` opens the sorter; `hand_back` leaves it.
pub fn colour_answer(sess: &mut Session, answer: &str) -> Next {
    if sess.busy {
        return Next::Stay;
    }
    let Some(c) = sess.colour.clone() else { return Next::Stay };
    let Some(p) = sess.answer_for(&c.printer_id).cloned() else { return Next::Stay };
    match answer {
        "merge" if c.can_merge => apply_for(&p, Some(MERGE_COLOURS.into()), None, false),
        "one_colour" if !c.is_suggestion => apply_for(&p, Some(ONE_COLOUR.into()), None, false),
        // Accepting the suggestion sends it as an explicit map (what he saw is what is used) and NOT as told.
        "suggested" if c.is_suggestion => apply_for(&p, None, Some(c.suggested.clone()), false),
        "hand" => {
            sess.hand = begin_hand(&c);
            Next::Stay
        }
        "hand_back" => {
            sess.hand = None;
            Next::Stay
        }
        "hand_open" => match &sess.hand {
            Some(h) => {
                let m: BTreeMap<String, i64> = h.iter().map(|(k, v)| (k.to_string(), *v)).collect();
                apply_for(&p, None, Some(m), true)
            }
            None => Next::Stay,
        },
        "back" => {
            sess.back_to_offer();
            Next::Stay
        }
        _ => Next::Stay,
    }
}

/// A refusal's option, ON TOP OF what was already taken (`AdaptFlowModel.choose`).
pub fn choose_option(sess: &Session, option: &str) -> Next {
    let Phase::Refused(r) = sess.phase() else { return Next::Stay };
    if !r.takeable_options().iter().any(|o| o == option) {
        return Next::Stay;
    }
    let Some(l) = &sess.last_apply else { return Next::Stay };
    let mut a = l.clone();
    a.option = Some(combined(l.option.as_deref(), option));
    if !is_takeable(a.option.as_deref().unwrap_or("")) {
        return Next::Stay;
    }
    Next::Apply(a)
}

/// Before an apply leaves: remember it (so a retry and an option keep the colour answer) and clear the last result.
pub fn begin_apply(sess: &mut Session, a: &Apply) {
    sess.reset_for_apply();
    sess.last_apply = Some(a.clone());
    sess.busy = true;
}

/// A finished job becomes exactly one of three screens. Only a real, finished slice or preparation is ever a plan.
pub fn outcome(job: &Job) -> Phase {
    let Some(r) = &job.result else {
        return Phase::Failed(job.message.clone().unwrap_or_else(|| NO_RESULT.to_string()));
    };
    if job.state == "done" && (r.is_ready() || r.is_prepared()) {
        return Phase::Plan(r.clone());
    }
    if r.status.as_deref() == Some("cannot") {
        return Phase::Refused(r.clone());
    }
    Phase::Failed(r.sentence())
}

/// A poll of the preparing job came back.
pub fn polled(sess: &mut Session, job: &Job) {
    let Some(Phase::Working(w)) = sess.phase.as_mut() else { return };
    if job.job_id != w.job_id {
        return;
    }
    sess.misses = 0;
    if !job.is_finished() {
        w.update(job);
        return;
    }
    let out = outcome(job);
    if let Phase::Plan(r) = &out {
        if r.is_prepared() {
            sess.prepared_job = Some(job.job_id.clone());
        } else if r.is_ready() {
            sess.sliced_job = Some(job.job_id.clone());
        }
    }
    sess.phase = Some(out);
}

/// A poll of the SLICE job came back. On failure the prepared plan stays, with the hub's own words.
pub fn slice_polled(sess: &mut Session, job: &Job) {
    let Some(w) = sess.slicing.as_mut() else { return };
    if job.job_id != w.job_id {
        return;
    }
    sess.misses = 0;
    if !job.is_finished() {
        w.update(job);
        return;
    }
    sess.slicing = None;
    match &job.result {
        Some(r) if job.state == "done" && r.is_ready() => {
            sess.sliced_job = Some(job.job_id.clone());
            sess.phase = Some(Phase::Plan(r.clone()));
        }
        other => {
            sess.slice_problem = Some(
                other.as_ref().map(|r| r.sentence()).or_else(|| job.message.clone()).unwrap_or_else(|| NO_RESULT.to_string()),
            );
        }
    }
}

/// A poll that failed. `gone` = the hub answered 404 for the job.
pub fn poll_failed(sess: &mut Session, gone: bool) {
    let slicing = sess.slicing.is_some();
    if gone {
        sess.misses = 0;
        if slicing {
            sess.slicing = None;
            sess.slice_problem = Some(JOB_GONE.to_string());
        } else {
            sess.phase = Some(Phase::Failed(JOB_GONE.to_string()));
        }
        return;
    }
    sess.misses += 1;
    if sess.misses >= MAX_MISSES {
        sess.misses = 0;
        if slicing {
            sess.slicing = None;
            sess.slice_problem = Some(LOST_TOUCH.to_string());
        } else {
            sess.phase = Some(Phase::Failed(LOST_TOUCH.to_string()));
        }
    }
}

/// Which job a poll should ask about, if any.
pub fn poll_target(sess: &Session) -> Option<String> {
    if let Phase::Working(w) = sess.phase() {
        return Some(w.job_id.clone());
    }
    sess.slicing.as_ref().map(|w| w.job_id.clone())
}

/// May "Slice it" be pressed? Only on a PREPARED plan with its job, and not while anything runs.
pub fn can_slice(sess: &Session) -> bool {
    matches!(sess.phase(), Phase::Plan(r) if r.is_prepared()) && sess.prepared_job.is_some() && sess.slicing.is_none() && !sess.busy
}

// ------------------------------------------------------------------------------------- what the screen draws

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TargetView {
    pub slot: i64,
    pub label: String,
    /// None: the printer cannot say, drawn hollow with a "?", never as the white it reports.
    pub colour: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ColourRowView {
    pub slot: i64,
    pub label: String,
    pub colour: Option<String>,
    /// The tool it goes on: the suggestion, or (in the sorter) what is chosen now.
    pub target: Option<TargetView>,
    pub reason: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ColourView {
    /// "shortfall" (fewer colours than the file), "suggestion" (enough colours: which goes where), or "hand" (the sorter).
    pub mode: &'static str,
    pub printer_name: String,
    pub title: String,
    pub sentence: Option<String>,
    pub state_note: Option<String>,
    pub painted_note: Option<String>,
    pub basis: Option<String>,
    pub suggestion_label: Option<String>,
    pub rows: Vec<ColourRowView>,
    pub targets: Vec<TargetView>,
    pub can_merge: bool,
    pub merge_caption: Option<String>,
    pub can_sort: bool,
    pub sort_label: String,
    /// "Open it in one colour" is the primary answer when there is no merge to offer.
    pub one_colour: Option<bool>,
    pub hand_note: Option<String>,
}

fn target_view(t: &Target) -> TargetView {
    TargetView { slot: t.slot, label: target_name(t), colour: if t.is_unknown() { None } else { t.colour.clone() } }
}

pub fn colour_view(c: &ColourChoice, hand: Option<&BTreeMap<i64, i64>>) -> ColourView {
    let targets: Vec<TargetView> = c.targets.iter().map(target_view).collect();
    let row = |src: &Source, tool: Option<i64>, reason: Option<String>| ColourRowView {
        slot: src.slot,
        label: format!("Colour {}", src.slot),
        colour: src.colour.clone(),
        target: tool.and_then(|t| c.targets.iter().find(|x| x.slot == t)).map(target_view),
        reason,
    };
    if let Some(h) = hand {
        return ColourView {
            mode: "hand",
            printer_name: c.printer_name.clone(),
            title: format!("Which of your {}'s colours should each one use?", c.printer_name),
            sentence: None,
            state_note: None,
            painted_note: None,
            basis: None,
            suggestion_label: None,
            rows: c.sources.iter().map(|s| row(s, h.get(&s.slot).copied(), None)).collect(),
            targets,
            can_merge: false,
            merge_caption: None,
            can_sort: false,
            sort_label: String::new(),
            one_colour: None,
            hand_note: Some(HAND_NOTE.to_string()),
        };
    }
    if c.is_suggestion {
        return ColourView {
            mode: "suggestion",
            printer_name: c.printer_name.clone(),
            title: "Which colour goes on which spool?".into(),
            sentence: None,
            state_note: None,
            painted_note: None,
            basis: c.basis_sentence.clone(),
            suggestion_label: Some(if c.file_order { "MY SUGGESTION (the file's own order)" } else { "MY SUGGESTION" }.into()),
            rows: c
                .sources
                .iter()
                .map(|s| row(s, c.suggested.get(&s.slot.to_string()).copied(), c.reasons.get(&s.slot.to_string()).cloned()))
                .collect(),
            targets,
            can_merge: false,
            merge_caption: None,
            can_sort: c.can_sort_by_hand,
            sort_label: "I'll choose them myself".into(),
            one_colour: None,
            hand_note: None,
        };
    }
    ColourView {
        mode: "shortfall",
        printer_name: c.printer_name.clone(),
        title: c.printer_name.clone(),
        sentence: Some(c.sentence.clone()),
        state_note: c.state_note.clone(),
        painted_note: c.painted_note.clone(),
        basis: None,
        suggestion_label: None,
        rows: vec![],
        targets,
        can_merge: c.can_merge,
        merge_caption: c.can_merge.then(|| format!("Each colour goes to the nearest one your {} has loaded.", c.printer_name)),
        can_sort: c.can_sort_by_hand,
        sort_label: "Sort the colours out myself".into(),
        one_colour: Some(!c.can_merge),
        hand_note: None,
    }
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StepView {
    pub title: String,
    pub detail: Option<String>,
    pub done: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct WorkingView {
    pub title: String,
    pub elapsed: String,
    pub message: Option<String>,
    pub steps: Vec<StepView>,
    pub note: String,
}

pub fn working_view(w: &Working) -> WorkingView {
    let n = w.steps.len();
    WorkingView {
        title: format!("Adapting for {}", w.printer_name),
        elapsed: elapsed(w.elapsed),
        message: w.message.clone(),
        steps: w
            .steps
            .iter()
            .enumerate()
            .map(|(k, (st, d))| StepView { title: step_title(st), detail: d.clone(), done: k + 1 != n })
            .collect(),
        note: PROGRESS_NOTE.to_string(),
    }
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Metric {
    pub value: String,
    pub label: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SectionRow {
    pub title: String,
    pub why: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Section {
    pub title: String,
    pub rows: Vec<SectionRow>,
}

/// Where the render comes from. `path`: the hub's drawing of a model file (`/v1/files/thumbnail`); `address`: a hub
/// picture route (`Picture.tsx`'s `{ address }`).
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PictureRef {
    pub path: Option<String>,
    pub address: Option<String>,
    pub caption: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CopiesView {
    pub placed: u32,
    pub label: String,
    pub note: Option<String>,
    pub problem: Option<String>,
    /// "Use 81": the number the hub said DOES fit, after a "too many".
    pub offer: Option<u32>,
    pub max: u32,
    /// The picture is of one copy; the plate now holds more. Said, because the render cannot show it yet.
    pub plate_note: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct QueueView {
    pub label: String,
    pub done: bool,
    pub note: Option<String>,
    pub problem: Option<String>,
}

/// The colours to draw as dots beside one warning. `text` is exactly one of the plan's `warnings`.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct WarningColours {
    pub text: String,
    pub colours: Vec<String>,
}

/// `materials.warning_colours` off a hub result; anything malformed is skipped, never an error.
pub fn warning_colours(raw: &Value) -> Vec<WarningColours> {
    raw.pointer("/materials/warning_colours")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(|e| {
                    let text = e.get("text")?.as_str()?.to_string();
                    let colours: Vec<String> =
                        e.get("colours")?.as_array()?.iter().filter_map(|c| c.as_str().map(str::to_string)).collect();
                    (!colours.is_empty()).then_some(WarningColours { text, colours })
                })
                .collect()
        })
        .unwrap_or_default()
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PlanView {
    pub title: String,
    pub prepared: bool,
    pub not_sliced_yet: Option<String>,
    pub picture: PictureRef,
    pub metrics: Vec<Metric>,
    pub change_count: Option<String>,
    pub big_changes: Vec<String>,
    /// The hub's own warnings, as written (its brim advice arrives here; nothing here adds a brim).
    pub warnings: Vec<String>,
    /// Colour dots for some warnings (`materials.warning_colours` from the hub): the sentence names the colours in words
    /// and the hexes ride here so a dot can be drawn beside it. Empty on a hub that does not send them.
    pub warning_colours: Vec<WarningColours>,
    pub sections: Vec<Section>,
    pub slicing: Option<WorkingView>,
    pub slice_problem: Option<String>,
    pub can_slice: bool,
    pub copies: Option<CopiesView>,
    /// After a slice: the plate is over a day or one reel, and how many copies would not be.
    pub long_plate: Option<fits::LongPlateView>,
    pub queue: Option<QueueView>,
    /// "View in 3D": the model the hub prepared (by its job), for `Viewer.tsx`. A read.
    pub view_model: Option<crate::viewer::Source>,
    /// "See the layers": the sliced G-code, once there is one. A read.
    pub view_layers: Option<crate::viewer::Source>,
    /// The printer it was made for, whose plate the viewer draws first.
    pub printer_id: Option<String>,
}

fn display(v: &Value) -> String {
    match v {
        Value::String(t) => t.clone(),
        Value::Number(n) => n.as_f64().map(|f| format!("{f}")).unwrap_or_else(|| n.to_string()),
        Value::Bool(b) => if *b { "on" } else { "off" }.into(),
        Value::Array(a) => a.iter().map(display).collect::<Vec<_>>().join(", "),
        Value::Null => "none".into(),
        Value::Object(_) => v.to_string(),
    }
}

/// Time, grams, layers, parts on the plate: only what the engine measured. A missing number is left out, never a zero.
pub fn metrics(r: &AdaptResult) -> Vec<Metric> {
    let n = r.raw.get("numbers").cloned().unwrap_or(Value::Null);
    let mut out = vec![];
    if let Some(t) = text(&n, "time_text") {
        out.push(Metric { value: t, label: "Print time".into() });
    }
    if let Some(g) = f(&n, "filament_g") {
        out.push(Metric { value: format!("{g} g"), label: "Filament".into() });
    }
    if let Some(l) = i(&n, "layers") {
        out.push(Metric { value: l.to_string(), label: "Layers".into() });
    }
    if let Some(o) = i(&n, "objects_on_plate") {
        out.push(Metric { value: o.to_string(), label: "On the plate".into() });
    }
    out
}

/// The changes, biggest first (the engine's own weights), stable for equal weights.
pub fn ordered_changes(r: &AdaptResult) -> Vec<String> {
    let mut c: Vec<(f64, usize, String)> = r
        .raw
        .get("changes")
        .and_then(Value::as_array)
        .map(|a| a.iter().enumerate().filter_map(|(k, x)| Some((f(x, "weight").unwrap_or(0.0), k, s(x, "text")?))).collect())
        .unwrap_or_default();
    c.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap_or(std::cmp::Ordering::Equal).then(a.1.cmp(&b.1)));
    c.into_iter().map(|(_, _, t)| capitalised(&t)).collect()
}

pub fn sections(r: &AdaptResult) -> Vec<Section> {
    let mut out = vec![];
    let printer = r.printer();
    let all: Vec<SectionRow> = ordered_changes(r).into_iter().map(|t| SectionRow { title: t, why: None }).collect();
    if !all.is_empty() {
        out.push(Section { title: "What I changed".into(), rows: all });
    }
    let Some(d) = r.raw.get("diff").filter(|d| d.is_object()) else { return out };
    let list = |k: &str| d.get(k).and_then(Value::as_array).cloned().unwrap_or_default();
    let fv = |x: &Value, k: &str| display(x.get(k).unwrap_or(&Value::Null));
    let mut swapped = vec![];
    for x in list("identity_swaps") {
        if let Some(key) = s(&x, "key") {
            swapped.push(SectionRow {
                title: format!("{key}: {} to {}", fv(&x, "from_value"), fv(&x, "to_value")),
                why: Some(format!("These name the printer, so they are your {printer}'s.")),
            });
        }
    }
    for x in list("gcode_swaps") {
        if let Some(key) = s(&x, "key") {
            swapped.push(SectionRow {
                title: format!("{key} replaced"),
                why: Some("The start and end G-code belong to a specific printer.".into()),
            });
        }
    }
    for x in list("machine_values_replaced") {
        if let Some(key) = s(&x, "key") {
            swapped.push(SectionRow {
                title: format!("{key}: {} to {}", fv(&x, "from_value"), fv(&x, "to_value")),
                why: s(&x, "group").map(|g| format!("Part of {g}.")),
            });
        }
    }
    if !swapped.is_empty() {
        out.push(Section { title: format!("Replaced with your {printer}'s own"), rows: swapped });
    }
    let colours: Vec<SectionRow> = list("slot_remaps")
        .iter()
        .map(|m| {
            let to = text(m, "target_name").or_else(|| text(m, "target_colour")).unwrap_or_else(|| "nothing loaded".into());
            let why = [s(m, "match").map(|x| format!("Match: {x}.")), text(m, "note")].into_iter().flatten().collect::<Vec<_>>().join(" ");
            SectionRow { title: format!("Colour {} to {to}", i(m, "source_slot").unwrap_or(0)), why: (!why.is_empty()).then_some(why) }
        })
        .collect();
    if !colours.is_empty() {
        out.push(Section { title: "Colours".into(), rows: colours });
    }
    let clamped: Vec<SectionRow> = list("values_clamped")
        .iter()
        .filter_map(|x| {
            Some(SectionRow {
                title: format!("{}: {} became {}", s(x, "key")?, fv(x, "from_value"), fv(x, "to_value")),
                why: Some(format!("Pulled inside what your {printer} allows.")),
            })
        })
        .collect();
    if !clamped.is_empty() {
        out.push(Section { title: "Pulled inside your printer's limits".into(), rows: clamped });
    }
    let dropped: Vec<SectionRow> =
        list("keys_dropped").iter().filter_map(|x| Some(SectionRow { title: s(x, "key")?, why: text(x, "reason") })).collect();
    if !dropped.is_empty() {
        out.push(Section { title: "Left out".into(), rows: dropped });
    }
    let n = list("unknown_preserved").len();
    if n > 0 {
        out.push(Section {
            title: "Kept, not applied".into(),
            rows: vec![SectionRow {
                title: format!("{n} setting{} I don't recognise", if n == 1 { "" } else { "s" }),
                why: Some("They stay in the file exactly as they were, and are not used.".into()),
            }],
        });
    }
    out
}

/// The picture route for a sliced adapt job's plate. Allowed by `hub::picture_address_ok`.
pub fn sliced_picture_address(job: &str) -> String {
    format!("/v1/queue/candidates/{job}/picture")
}

pub fn plan_view(sess: &Session, r: &AdaptResult) -> PlanView {
    let printer = r.printer();
    let prepared = r.is_prepared();
    let changes = ordered_changes(r);
    let k = changes.len();
    let picture = match (&sess.sliced_job, r.is_ready()) {
        (Some(job), true) => PictureRef { path: None, address: Some(sliced_picture_address(job)), caption: SLICED_PICTURE.into() },
        _ => PictureRef { path: Some(sess.path.clone()), address: None, caption: PREPARED_PICTURE.into() },
    };
    let copies = (prepared && sess.prepared_job.is_some() && !sess.copies.unavailable && sess.plate_copies.is_none()).then(|| {
        let c = &sess.copies;
        CopiesView {
            placed: c.placed,
            label: copies_label(c.placed),
            note: c.note.clone(),
            problem: c.problem.clone(),
            offer: c.refused_max.filter(|m| *m >= 1 && *m != c.placed),
            max: COPIES_MAX,
            plate_note: (c.placed > 1).then(|| {
                format!("The picture shows the model once. The plate now holds {}, and slicing it draws them all.", copies_label(c.placed))
            }),
        }
    });
    let queue = (r.is_ready() && sess.sliced_job.is_some()).then(|| QueueView {
        label: if sess.queued { "Added to the queue" } else { "Add to the queue" }.into(),
        done: sess.queued,
        note: if sess.queued {
            Some([sess.queue_note.clone(), Some(PRINT_FROM_QUEUE.to_string())].into_iter().flatten().collect::<Vec<_>>().join(" "))
        } else {
            None
        },
        problem: sess.queue_problem.clone(),
    });
    PlanView {
        title: if prepared { format!("Prepared for your {printer}") } else { format!("Ready for your {printer}") },
        prepared,
        not_sliced_yet: prepared.then(|| NOT_SLICED_YET.to_string()),
        picture,
        metrics: metrics(r),
        change_count: (k > 0).then(|| format!("I changed {k} thing{}.", if k == 1 { "" } else { "s" })),
        big_changes: changes.into_iter().take(3).collect(),
        warnings: r.warnings.clone(),
        warning_colours: warning_colours(&r.raw),
        sections: sections(r),
        slicing: sess.slicing.as_ref().map(working_view),
        slice_problem: sess.slice_problem.clone(),
        can_slice: can_slice(sess),
        copies,
        long_plate: long_plate_of(sess, r),
        queue,
        view_model: sess
            .sliced_job
            .clone()
            .or_else(|| sess.prepared_job.clone())
            .map(|job| crate::viewer::Source::AdaptJob { job, name: sess.name.clone() }),
        view_layers: if r.is_ready() { sliced_gcode(r, &sess.name) } else { None },
        printer_id: r.printer_id.clone(),
    }
}

/// How many copies the plate holds, when that is KNOWN: a file made by "Prepare N", or copies laid out here.
pub fn known_copies(sess: &Session) -> Option<u32> {
    sess.plate_copies.or((sess.copies.placed > 1).then_some(sess.copies.placed))
}

/// "This plate is about 52 h / 730 g." with "Use 4 copies", for a SLICED plate of a known copies count.
pub fn long_plate_of(sess: &Session, r: &AdaptResult) -> Option<fits::LongPlateView> {
    if !r.is_ready() {
        return None;
    }
    let n = r.raw.get("numbers").cloned().unwrap_or(Value::Null);
    fits::long_plate(known_copies(sess)?, f(&n, "time_s"), f(&n, "filament_g"))
}

/// The sliced file the hub wrote (`gcode_path` on a ready result), as the viewer's source. None without one.
pub fn sliced_gcode(r: &AdaptResult, name: &str) -> Option<crate::viewer::Source> {
    let path = r.raw.get("gcode_path").and_then(|v| v.as_str()).filter(|p| crate::viewer::is_gcode(p))?;
    let file = std::path::Path::new(path).file_name().and_then(|f| f.to_str()).unwrap_or(name).to_string();
    Some(crate::viewer::Source::Path { path: path.to_string(), name: file })
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct OptionButton {
    pub option: String,
    pub label: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RefusalView {
    pub title: String,
    pub sentence: String,
    pub options: Vec<OptionButton>,
}

pub fn refusal_view(r: &AdaptResult) -> RefusalView {
    let opts = r.takeable_options();
    let printer = r.printer();
    RefusalView {
        title: if opts.iter().any(|o| o == USE_NEAREST_LEGAL) {
            format!("One setting your {printer} can't take")
        } else {
            format!("Not for your {printer}")
        },
        sentence: r.sentence(),
        options: opts.iter().map(|o| OptionButton { option: o.clone(), label: option_button(o) }).collect(),
    }
}

/// The two existing screens every file view routes to: slicer settings (`Slice.tsx`) and the model tools (Models).
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ToolsView {
    /// The hub's slicer takes this file (3MF or STL), so "Slice it yourself" opens `Slice.tsx` on it.
    pub can_slice_yourself: bool,
    pub slice_label: String,
    pub slice_note: String,
    pub models_label: String,
    pub models_note: String,
}

pub fn tools_view(path: &str) -> ToolsView {
    let ext = path.rsplit('.').next().unwrap_or("").to_ascii_lowercase();
    ToolsView {
        can_slice_yourself: ext == "3mf" || ext == "stl",
        slice_label: "Slice it yourself".into(),
        slice_note: "Pick the printer and its profiles, slice it as they are, then send it to your queue. This works on the file as you opened it, not on the prepared copy.".into(),
        models_label: "Look inside it or change a part".into(),
        models_note: "Opens Models, where you choose this model to see its parts, stretch one, cut a hole or fuse loose pieces.".into(),
    }
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MakeView {
    pub session: u64,
    pub name: String,
    pub path: String,
    /// "loading", "offer", "unavailable", "working", "plan", "refused" or "failed".
    pub phase: &'static str,
    pub loading: Option<String>,
    pub sentence: Option<String>,
    pub no_origin: Option<String>,
    pub rows: Vec<OfferRow>,
    pub colour: Option<ColourView>,
    pub working: Option<WorkingView>,
    pub plan: Option<PlanView>,
    pub refusal: Option<RefusalView>,
    pub failure: Option<String>,
    pub unavailable: Option<String>,
    pub can_go_back: bool,
    pub tools: ToolsView,
}

pub fn view(id: u64, sess: &Session) -> MakeView {
    let phase = sess.phase();
    let insp = sess.inspection.as_ref();
    let offering = matches!(phase, Phase::Offer);
    MakeView {
        session: id,
        name: sess.name.clone(),
        path: sess.path.clone(),
        phase: match phase {
            Phase::Loading => "loading",
            Phase::Offer => "offer",
            Phase::Unavailable => "unavailable",
            Phase::Working(_) => "working",
            Phase::Plan(_) => "plan",
            Phase::Refused(_) => "refused",
            Phase::Failed(_) => "failed",
        },
        loading: matches!(phase, Phase::Loading).then(|| LOADING.to_string()),
        sentence: offering.then(|| insp.and_then(|x| x.sentence.clone()).unwrap_or_else(|| NO_SENTENCE.to_string())),
        // An STL has no origin. Say there is nothing to read, never imply one was read.
        no_origin: insp
            .filter(|x| offering && x.has_no_origin)
            .and_then(|x| x.why_no_origin.clone())
            .filter(|why| !insp.and_then(|x| x.sentence.as_ref()).map_or(false, |s| s.contains(why.as_str()))),
        rows: if offering && sess.colour.is_none() { insp.map(offer_rows).unwrap_or_default() } else { vec![] },
        colour: if offering { sess.colour.as_ref().map(|c| colour_view(c, sess.hand.as_ref())) } else { None },
        working: if let Phase::Working(w) = phase { Some(working_view(w)) } else { None },
        plan: if let Phase::Plan(r) = phase { Some(plan_view(sess, r)) } else { None },
        refusal: if let Phase::Refused(r) = phase { Some(refusal_view(r)) } else { None },
        failure: if let Phase::Failed(m) = phase { Some(m.clone()) } else { None },
        unavailable: matches!(phase, Phase::Unavailable).then(|| UNAVAILABLE.to_string()),
        can_go_back: insp.is_some() && matches!(phase, Phase::Refused(_) | Phase::Failed(_)),
        tools: tools_view(&sess.path),
    }
}

// ------------------------------------------------------------------------------------- the Make home

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Door {
    pub id: &'static str,
    pub title: &'static str,
    pub blurb: &'static str,
    pub options: Vec<DoorOption>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DoorOption {
    pub id: &'static str,
    pub title: &'static str,
    pub blurb: &'static str,
    /// Set when this computer does not have it yet: the sentence that says so. Drawn as a card with "Coming next", never
    /// as a button: a button that does nothing is the one thing this screen may not have.
    pub coming_next: Option<&'static str>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Home {
    pub title: &'static str,
    pub doors: Vec<Door>,
}

/// THE PHONE'S TWO DOORS (`MakeSource.doors`), with what this computer has linked and what it has not said plainly.
///
/// `meshy_available`: the hub says it already holds a Meshy key. When it does not, the Meshy option is ABSENT: no card, no
/// prompt, no "add a key" (this app never asks for a key).
pub fn home(meshy_available: bool) -> Home {
    let mut h = door_list();
    if !meshy_available {
        for d in &mut h.doors {
            d.options.retain(|o| o.id != "meshy");
        }
    }
    h
}

/// "Logo from a picture", in the Build-something-new door, only when the hub's step list has a logo step
/// (`cad::flow::logo_op`). A hub without one gets no option: an option that can only fail is worse than none.
pub const LOGO_OPTION: DoorOption = DoorOption {
    id: "logo",
    title: "Logo from a picture",
    blurb: "An SVG, or a PNG of a few flat colours. Each colour becomes its own part, printed from the head whose reel is closest.",
    coming_next: None,
};

pub fn with_logo(mut h: Home, logo_available: bool) -> Home {
    if logo_available {
        if let Some(d) = h.doors.iter_mut().find(|d| d.id == "new") {
            let at = d.options.iter().position(|o| o.id == "designs").map_or(d.options.len(), |i| i + 1);
            d.options.insert(at, LOGO_OPTION);
        }
    }
    h
}

fn door_list() -> Home {
    Home {
        title: "Make something",
        doors: vec![
            Door {
                id: "new",
                title: "Build something new",
                blurb: "Nothing to start from. You describe it, or draw it.",
                options: vec![
                    DoorOption {
                        id: "ask",
                        title: "Describe it and let the AI build it",
                        blurb: "Say it in a sentence, like \u{201C}a hook for a broom handle\u{201D}. Your Mac designs it, builds it and checks it will print.",
                        coming_next: None,
                    },
                    DoorOption {
                        id: "cad",
                        title: "Start from a basic shape",
                        blurb: "A box, a cylinder or a tray to begin with. Change it, then print it.",
                        coming_next: None,
                    },
                    DoorOption {
                        id: "designs",
                        title: "Your designs, or design by steps",
                        blurb: "Open a design you made, change its steps and save a new version, or build one step by step.",
                        coming_next: None,
                    },
                    DoorOption {
                        id: "meshy",
                        title: "Use your Meshy account",
                        blurb: "Meshy makes a model from a description or a photo, on your own Meshy subscription. Your Mac then checks it will actually print, which a generated model often will not.",
                        coming_next: None,
                    },
                ],
            },
            Door {
                id: "open",
                title: "Open something that exists",
                // The folder listing is drawn under these options, as on the phone, not behind an option of its own.
                blurb: "Everything in your PrinterPilot folder, a file from this computer, or AI search.",
                options: vec![
                    DoorOption {
                        id: "import",
                        title: "Add a file from this computer",
                        blurb: "A 3MF or STL from anywhere on this computer. It goes into your PrinterPilot folder.",
                        coming_next: None,
                    },
                    DoorOption {
                        id: "findboth",
                        title: "AI search",
                        blurb: "Describe what you want and let AI curate a shortlist for you to review",
                        coming_next: None,
                    },
                    DoorOption {
                        id: "models",
                        title: "Look inside a model, or stretch it or cut a hole in it",
                        blurb: "Opens Models.",
                        coming_next: None,
                    },
                ],
            },
        ],
    }
}

// ------------------------------------------------------------------------------------- the arrival card

/// `ArrivalCopy` for a FILE (a link never arrives on this computer): what we know and what we do not, before it is added.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ArrivalWords {
    pub name: String,
    pub subtitle: String,
    pub known: Vec<String>,
    pub unknown: Vec<String>,
    pub add_label: String,
    pub not_now_label: String,
    /// Set when the file is not one the hub's Library takes: nothing is sent, and this says why.
    pub refused: Option<String>,
}

const LICENCE: &str = "The licence, so check the page before you sell prints of it.";
pub const ACCEPTED: [&str; 5] = ["3mf", "stl", "step", "stp", "zip"];

pub fn extension(name: &str) -> String {
    name.rsplit_once('.').map(|(_, e)| e.to_ascii_lowercase()).unwrap_or_default()
}

pub fn arrival_words(file_name: &str) -> ArrivalWords {
    let ext = extension(file_name);
    let known = match ext.as_str() {
        "3mf" => "A 3MF project file. These usually record which printer they were prepared for, and I can read that once it's in your Library.",
        "stl" => "An STL file: a bare 3D shape.",
        "step" | "stp" => "A STEP file: a bare 3D shape for CAD.",
        "gcode" => "A G-code file: already sliced, for one specific printer.",
        "zip" => "A zip file. It may hold one model or several.",
        _ => "A file you shared.",
    };
    let unknown: Vec<&str> = match ext.as_str() {
        "stl" | "step" | "stp" => vec!["Where it came from or what it was prepared for. An STL carries no printer, colours or settings, so there is nothing for me to read.", LICENCE],
        "gcode" => vec!["I can keep it, but I can't re-prepare G-code for a different printer.", LICENCE],
        "zip" => vec!["What is inside until it's added.", LICENCE],
        _ => vec!["Which printer it was prepared for, until I read it.", LICENCE],
    };
    ArrivalWords {
        name: file_name.to_string(),
        subtitle: "A file from this computer".into(),
        known: vec![known.to_string()],
        unknown: unknown.into_iter().map(str::to_string).collect(),
        add_label: "Add to Library".into(),
        not_now_label: "Not now".into(),
        refused: (!ACCEPTED.contains(&ext.as_str())).then(|| {
            if ext == "gcode" {
                "A G-code file is already sliced. Put it in your PrinterPilot folder and print it from Files.".to_string()
            } else {
                format!("{file_name} is not a model file. Choose a 3MF, STL or STEP file.")
            }
        }),
    }
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Arrived {
    pub added_line: String,
    pub name: String,
    pub path: Option<String>,
    /// The Prepare flow for the model that arrived; None for an entry with no file (nothing to prepare).
    pub flow: Option<MakeView>,
}

pub const ADDED: &str = "Added to your Library.";

// ------------------------------------------------------------------------------------- the open screens
// Held HERE, not in the webview, as `start.rs` holds its sessions: what a press will send is decided from this, so the
// webview cannot send a body the screen did not show. A static rather than a field of `AppState` so this module adds no
// field to a struct other work is changing; each open screen has its own number, so two states never collide.

type Book = (u64, HashMap<u64, Session>);

fn book() -> &'static Mutex<Book> {
    static B: OnceLock<Mutex<Book>> = OnceLock::new();
    B.get_or_init(|| Mutex::new((0, HashMap::new())))
}

pub fn open_session(path: &str, name: &str) -> u64 {
    let mut b = book().lock().unwrap();
    b.0 += 1;
    let id = b.0;
    b.1.insert(id, Session::new(path, name));
    id
}

/// Run `f` on the open screen `id`, or say it is gone.
pub fn with_session<T>(id: u64, f: impl FnOnce(&mut Session) -> T) -> Result<T, String> {
    let mut b = book().lock().unwrap();
    let s = b.1.get_mut(&id).ok_or_else(|| SESSION_GONE.to_string())?;
    Ok(f(s))
}

pub fn view_of(id: u64) -> Result<MakeView, String> {
    with_session(id, |s| view(id, s))
}

pub fn close_session(id: u64) -> bool {
    book().lock().unwrap().1.remove(&id).is_some()
}

// ------------------------------------------------------------------------------------- the hub calls
// Each is `with_hub` around one route. A 404 or 422 is kept apart from other failures so the phone's sentences can be
// chosen; everything else keeps the hub's (or the network's) own words.

use crate::hub::{self, Hub, HubError};

/// How long one prepare-side call may take: the phone's `AskTimeouts.prepare` spirit (an inspect reads the whole file).
pub const PREPARE_WAIT: std::time::Duration = std::time::Duration::from_secs(120);

enum Said {
    Answer(Value),
    /// The hub refused with a status (its words are in the error's Display).
    Refused(u16, String, bool),
}

async fn call<F, Fut>(state: &crate::AppState, f: F) -> Result<Said, String>
where
    F: Fn(Hub) -> Fut + Clone,
    Fut: std::future::Future<Output = Result<Value, HubError>>,
{
    crate::with_hub(state, move |h| {
        let f = f.clone();
        async move {
            match f(h.patient(PREPARE_WAIT)).await {
                Ok(v) => Ok(Said::Answer(v)),
                Err(e) => match &e {
                    HubError::Refused { status, .. } => Ok(Said::Refused(*status, e.to_string(), hub::is_route_missing(&e))),
                    _ => Err(e),
                },
            }
        }
    })
    .await
}

/// Open the Prepare flow on a model: one inspect (reads the file; no slicing, nothing sent to a printer).
pub async fn open_in(state: &crate::AppState, path: &str, name: &str) -> Result<MakeView, String> {
    let id = open_session(path, name);
    inspect_into(state, id).await?;
    view_of(id)
}

async fn inspect_into(state: &crate::AppState, id: u64) -> Result<(), String> {
    let path = with_session(id, |s| {
        s.phase = Some(Phase::Loading);
        s.path.clone()
    })?;
    let p = path.clone();
    let said = call(state, move |h| {
        let p = p.clone();
        async move { h.adapt_inspect(&p).await }
    })
    .await;
    with_session(id, |s| match said {
        Ok(Said::Answer(v)) => {
            s.inspection = Some(read_inspection(&v));
            s.phase = Some(Phase::Offer);
        }
        // A hub with no adapt engine. Make keeps working; there is just nothing to offer.
        Ok(Said::Refused(404, _, true)) => s.phase = Some(Phase::Unavailable),
        Ok(Said::Refused(_, words, _)) => s.phase = Some(Phase::Failed(words)),
        Err(e) => s.phase = Some(Phase::Failed(e)),
    })
}

/// Send one apply (always `slice: false`) and put the job on screen.
async fn run_apply(state: &crate::AppState, id: u64, a: Apply) -> Result<MakeView, String> {
    let path = with_session(id, |s| {
        begin_apply(s, &a);
        s.phase = Some(Phase::Working(Working {
            job_id: String::new(),
            printer_name: a.printer_name.clone(),
            steps: vec![],
            message: None,
            elapsed: 0.0,
        }));
        s.path.clone()
    })?;
    let body = apply_body(&path, &a);
    let said = call(state, move |h| {
        let body = body.clone();
        async move { h.adapt_apply(body).await }
    })
    .await;
    with_session(id, |s| {
        s.busy = false;
        match said {
            Ok(Said::Answer(v)) => match read_job(&v) {
                Some(job) => {
                    s.phase = Some(Phase::Working(Working::from_job(&job, &a.printer_name)));
                    if job.is_finished() {
                        polled(s, &job);
                    }
                }
                None => s.phase = Some(Phase::Failed(NO_RESULT.to_string())),
            },
            // The phone's `HubError.notFound` on apply: "can't adapt models for X right now".
            Ok(Said::Refused(404, _, _)) => s.phase = Some(Phase::Failed(adapt_failed(&a.printer_name))),
            Ok(Said::Refused(_, words, _)) => s.phase = Some(Phase::Failed(words)),
            Err(e) => s.phase = Some(Phase::Failed(e)),
        }
    })?;
    view_of(id)
}

async fn follow(state: &crate::AppState, id: u64, next: Next) -> Result<MakeView, String> {
    match next {
        Next::Stay => view_of(id),
        Next::Apply(a) => run_apply(state, id, a).await,
    }
}

/// A press on the offer: either the colour question (nothing sent) or one apply.
pub async fn press_in(state: &crate::AppState, id: u64, action: &str) -> Result<MakeView, String> {
    let next = with_session(id, |s| press(s, action))?;
    follow(state, id, next).await
}

pub async fn colour_in(state: &crate::AppState, id: u64, answer: &str) -> Result<MakeView, String> {
    let next = with_session(id, |s| colour_answer(s, answer))?;
    follow(state, id, next).await
}

pub fn hand_in(id: u64, colour: i64, tool: i64) -> Result<MakeView, String> {
    with_session(id, |s| {
        if let (Some(c), Some(h)) = (s.colour.clone(), s.hand.as_mut()) {
            set_hand(&c, h, colour, tool);
        }
    })?;
    view_of(id)
}

pub fn back_in(id: u64) -> Result<MakeView, String> {
    with_session(id, |s| s.back_to_offer())?;
    view_of(id)
}

pub async fn option_in(state: &crate::AppState, id: u64, option: &str) -> Result<MakeView, String> {
    let next = with_session(id, |s| choose_option(s, option))?;
    follow(state, id, next).await
}

/// "Try again": the last apply exactly (its colour answer included), or the inspect if nothing was applied yet.
pub async fn retry_in(state: &crate::AppState, id: u64) -> Result<MakeView, String> {
    let last = with_session(id, |s| s.last_apply.clone())?;
    match last {
        Some(a) => run_apply(state, id, a).await,
        None => {
            inspect_into(state, id).await?;
            view_of(id)
        }
    }
}

/// One poll of whatever job the screen is waiting on. A read.
pub async fn poll_in(state: &crate::AppState, id: u64) -> Result<MakeView, String> {
    let Some(job_id) = with_session(id, |s| poll_target(s))? else { return view_of(id) };
    if job_id.is_empty() {
        return view_of(id);
    }
    let j = job_id.clone();
    let said = call(state, move |h| {
        let j = j.clone();
        async move { h.adapt_job(&j).await }
    })
    .await;
    with_session(id, |s| {
        let slicing = s.slicing.as_ref().map_or(false, |w| w.job_id == job_id);
        match said {
            Ok(Said::Answer(v)) => match read_job(&v) {
                Some(job) if slicing => slice_polled(s, &job),
                Some(job) => polled(s, &job),
                None => poll_failed(s, false),
            },
            Ok(Said::Refused(404, _, _)) => poll_failed(s, true),
            _ => poll_failed(s, false),
        }
    })?;
    view_of(id)
}

/// "Slice it": THE ONLY PLACE THIS APP ASKS THE HUB TO SLICE A PREPARED FILE. Exactly as prepared.
pub async fn slice_in(state: &crate::AppState, id: u64) -> Result<MakeView, String> {
    let ready = with_session(id, |s| {
        if !can_slice(s) {
            return None;
        }
        s.busy = true;
        s.slice_problem = None;
        let printer = match s.phase() {
            Phase::Plan(r) => r.printer_name.clone().unwrap_or_else(|| "your printer".into()),
            _ => "your printer".into(),
        };
        Some((s.prepared_job.clone().unwrap_or_default(), printer))
    })?;
    let Some((job, printer)) = ready else { return view_of(id) };
    let j = job.clone();
    let said = call(state, move |h| {
        let j = j.clone();
        async move { h.adapt_slice(&j).await }
    })
    .await;
    with_session(id, |s| {
        s.busy = false;
        match said {
            Ok(Said::Answer(v)) => match read_job(&v) {
                Some(j) => {
                    s.slicing = Some(Working::from_job(&j, &printer));
                    if j.is_finished() {
                        slice_polled(s, &j);
                    }
                }
                None => s.slice_problem = Some(NO_RESULT.to_string()),
            },
            Ok(Said::Refused(404, _, _)) => s.slice_problem = Some(PREPARED_GONE.to_string()),
            Ok(Said::Refused(_, words, _)) => s.slice_problem = Some(words),
            Err(e) => s.slice_problem = Some(e),
        }
    })?;
    view_of(id)
}

/// Copies on the prepared plate. Never slices; nothing goes near a printer.
pub async fn copies_in(state: &crate::AppState, id: u64, count: Option<u32>, fill: bool) -> Result<MakeView, String> {
    let job = with_session(id, |s| {
        let ok = matches!(s.phase(), Phase::Plan(r) if r.is_prepared()) && s.slicing.is_none() && !s.busy && !s.copies.unavailable;
        if ok {
            s.busy = true;
        }
        ok.then(|| s.prepared_job.clone()).flatten()
    })?;
    let Some(job) = job else { return view_of(id) };
    let body = copies_body(&job, count, fill);
    let said = crate::with_hub(state, move |h| {
        let body = body.clone();
        async move { h.patient(PREPARE_WAIT).adapt_copies(body).await }
    })
    .await;
    with_session(id, |s| {
        s.busy = false;
        match said {
            Ok((status, v)) => copies_answered(&mut s.copies, status, &v),
            Err(e) => s.copies.problem = Some(e),
        }
    })?;
    view_of(id)
}

/// What the copies route said (`CopiesModel.ask` + `copiesResult`). 2xx: the plate changed. A 404 with no `reason` is an
/// older hub with no such route (the control hides). Any other answer is the hub's own sentence, and the plate is
/// still what it was; a "too many" carries `max_fit`, offered as the number that does fit.
pub fn copies_answered(c: &mut Copies, status: u16, v: &Value) {
    if (200..300).contains(&status) {
        let placed = i(v, "placed").filter(|n| *n >= 1).unwrap_or(1) as u32;
        c.placed = placed;
        c.max_fit = i(v, "max_fit").map(|n| n as u32).or(c.max_fit);
        c.note = if placed == 1 { None } else { text(v, "headline") };
        c.problem = None;
        c.refused_max = None;
        return;
    }
    let reason = text(v, "reason");
    if status == 404 && reason.is_none() {
        c.unavailable = true;
        return;
    }
    let words = [reason.unwrap_or_else(|| crate::hub::unsaid(status).to_string()), text(v, "fix").unwrap_or_default()]
        .into_iter()
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ");
    c.refused_max = i(v, "max_fit").map(|n| n as u32);
    c.max_fit = c.refused_max.or(c.max_fit);
    c.problem = Some(words);
}

/// "Add to the queue": the SLICED job, by id. Starts nothing; the queue is where a print is started.
pub async fn queue_in(state: &crate::AppState, id: u64, replaces: Option<String>, queue: Option<String>) -> Result<MakeView, String> {
    let job = with_session(id, |s| {
        let ok = matches!(s.phase(), Phase::Plan(r) if r.is_ready()) && !s.queued && !s.busy;
        if ok {
            s.busy = true;
        }
        ok.then(|| s.sliced_job.clone()).flatten()
    })?;
    let Some(job) = job else { return view_of(id) };
    let j = job.clone();
    let said = call(state, move |h| {
        let (j, r, q) = (j.clone(), replaces.clone(), queue.clone());
        async move { h.queue_add_adapt(&j, r.as_deref(), q.as_deref()).await }
    })
    .await;
    with_session(id, |s| {
        s.busy = false;
        match said {
            Ok(Said::Answer(v)) => {
                s.queued = true;
                s.queue_problem = None;
                s.queue_note = text(&v, "note");
            }
            Ok(Said::Refused(_, words, _)) => s.queue_problem = Some(words),
            Err(e) => s.queue_problem = Some(e),
        }
    })?;
    view_of(id)
}

/// A file from this computer, added to the hub's Library (and so to the PrinterPilot folder), then the Prepare flow on
/// it. Direct door only: the relay carries JSON and cannot carry a file, which is refused BEFORE anything is sent.
pub async fn import_in(state: &crate::AppState, file_name: &str, bytes: Vec<u8>, client_id: &str) -> Result<Arrived, String> {
    let words = arrival_words(file_name);
    if let Some(no) = words.refused {
        return Err(no);
    }
    let name = safe_filename(file_name);
    let meta = import_metadata(client_id, &name);
    let bytes = std::sync::Arc::new(bytes);
    let entry = crate::with_hub(state, move |h| {
        let (meta, name, bytes) = (meta.clone(), name.clone(), bytes.clone());
        async move { h.library_import(&meta, &name, &bytes).await }
    })
    .await?;
    let shown = text(&entry, "name").unwrap_or_else(|| file_name.to_string());
    let path = text(&entry, "path");
    let flow = match &path {
        Some(p) => Some(open_in(state, p, &shown).await?),
        None => None,
    };
    Ok(Arrived { added_line: ADDED.to_string(), name: shown, path, flow })
}

// ------------------------------------------------------------------------------------- how many fit on each printer

/// `POST /v1/adapt/fits` for a model: a READ. `None` = an older hub, show nothing. A network failure is an `Err` (not
/// remembered by the screen, so the next look asks again).
pub async fn fits_in(state: &crate::AppState, path: &str) -> Result<Option<fits::FitsView>, String> {
    let body = fits::fits_body(path);
    let said = crate::with_hub(state, move |h| {
        let body = body.clone();
        async move { h.patient(crate::assistant::FLOOR_WAIT).adapt_fits(body).await }
    })
    .await?;
    Ok(match fits::read_answer(said.0, &said.1) {
        fits::Answer::Hidden => None,
        fits::Answer::Shown(v) => Some(v),
    })
}

/// `POST /v1/adapt/size-table` for a model and ONE printer: a READ. Answers the hub's rows, or its words.
pub async fn size_table_in(state: &crate::AppState, path: &str, printer: &str, scales: &[f64], scale: f64) -> Result<sizes::TableView, String> {
    let body = sizes::table_body(path, printer, scales, scale);
    let said = crate::with_hub(state, move |h| {
        let body = body.clone();
        async move { h.patient(crate::assistant::FLOOR_WAIT).adapt_size_table(body).await }
    })
    .await?;
    Ok(sizes::read_table(said.0, &said.1))
}

/// `POST /v1/adapt/size-estimate`: a READ that starts the hub's one-piece slice the first time and reports on it after.
pub async fn size_estimate_in(state: &crate::AppState, path: &str, printer: &str, scale: f64, scales: &[f64]) -> Result<sizes::EstimateView, String> {
    let body = sizes::estimate_body(path, printer, scale, scales);
    let said = crate::with_hub(state, move |h| {
        let body = body.clone();
        async move { h.patient(crate::assistant::FLOOR_WAIT).adapt_size_estimate(body).await }
    })
    .await?;
    Ok(sizes::read_estimate(said.0, &said.1))
}

/// "Prepare N for the {printer}": the hub writes a NEW file with N copies laid out in that printer's bed (nothing is
/// sliced), and it is opened in the Prepare flow for that printer. If the printer needs a colour answer the question is
/// what is on screen.
pub async fn prepare_copies_in(state: &crate::AppState, path: &str, name: &str, printer: &str, count: u32) -> Result<MakeView, String> {
    prepare_copies_at_in(state, path, name, printer, count, None).await
}

/// "Prepare N at X%" from the size table: the same, with the copies written at `scale` times the file's own size.
pub async fn prepare_copies_at_in(
    state: &crate::AppState,
    path: &str,
    name: &str,
    printer: &str,
    count: u32,
    scale: Option<f64>,
) -> Result<MakeView, String> {
    let body = fits::prepare_copies_body_at(path, printer, count, scale);
    let (status, v) = crate::with_hub(state, move |h| {
        let body = body.clone();
        async move { h.patient(PREPARE_WAIT).adapt_copies(body).await }
    })
    .await?;
    if !(200..300).contains(&status) {
        let mut c = Copies::default();
        copies_answered(&mut c, status, &v);
        return Err(if c.unavailable {
            "This hub cannot lay copies out for a printer yet.".to_string()
        } else {
            c.problem.unwrap_or_else(|| crate::hub::unsaid(status).to_string())
        });
    }
    let Some(made) = text(&v, "path") else { return Err(NO_RESULT.to_string()) };
    let placed = i(&v, "placed").filter(|n| *n >= 1).unwrap_or(count as i64) as u32;
    let shown = if placed == 1 { name.to_string() } else { format!("{name} x{placed}") };
    let id = open_session(&made, &shown);
    with_session(id, |s| {
        s.plate_copies = Some(placed);
        s.origin = Some((path.to_string(), printer.to_string()));
    })?;
    inspect_into(state, id).await?;
    // The plain open for THIS printer, if the file offers one. A colour question is a question, not an apply.
    let action = with_session(id, |s| {
        let insp = s.inspection.as_ref()?;
        offer_rows(insp).into_iter().flat_map(|r| r.actions).find(|a| a.printer_id == printer && a.option.is_none()).map(|a| a.id)
    })?;
    match action {
        Some(a) => press_in(state, id, &a).await,
        None => view_of(id),
    }
}

/// "Use M copies" under a long sliced plate. A plate made by "Prepare N" is made again from the model it came from
/// (a NEW session); a plate laid out here goes back to its prepared file with M copies. Never slices.
/// Returns the view to show; the screen swaps to it when its session differs.
pub async fn use_copies_in(state: &crate::AppState, id: u64, count: u32) -> Result<MakeView, String> {
    let (origin, name) = with_session(id, |s| (s.origin.clone(), s.name.clone()))?;
    if let Some((path, printer)) = origin {
        let base = name.rsplit_once(" x").map(|(a, _)| a.to_string()).unwrap_or(name);
        return prepare_copies_in(state, &path, &base, &printer, count).await;
    }
    let job = with_session(id, |s| {
        let ok = matches!(s.phase(), Phase::Plan(r) if r.is_ready()) && s.sliced_job.is_some() && !s.busy;
        if ok {
            s.busy = true;
        }
        ok.then(|| s.prepared_job.clone()).flatten()
    })?;
    let Some(job) = job else { return view_of(id) };
    let body = copies_body(&job, Some(count), false);
    let said = crate::with_hub(state, move |h| {
        let body = body.clone();
        async move { h.patient(PREPARE_WAIT).adapt_copies(body).await }
    })
    .await;
    // The plate changed, so the slice is stale: take the prepared job's own answer back as the plan.
    let back = match &said {
        Ok((status, _)) if (200..300).contains(status) => {
            let j = job.clone();
            Some(call(state, move |h| {
                let j = j.clone();
                async move { h.adapt_job(&j).await }
            })
            .await)
        }
        _ => None,
    };
    with_session(id, |s| {
        s.busy = false;
        match said {
            Ok((status, v)) => {
                copies_answered(&mut s.copies, status, &v);
                if let Some(Ok(Said::Answer(j))) = back {
                    match read_job(&j).map(|j| outcome(&j)) {
                        Some(Phase::Plan(r)) if r.is_prepared() => {
                            s.phase = Some(Phase::Plan(r));
                            s.sliced_job = None;
                            s.slicing = None;
                            s.slice_problem = None;
                            s.queued = false;
                        }
                        _ => s.slice_problem = Some(PREPARED_GONE.to_string()),
                    }
                } else if s.copies.problem.is_none() {
                    s.slice_problem = Some(PREPARED_GONE.to_string());
                } else {
                    s.slice_problem = s.copies.problem.clone();
                }
            }
            Err(e) => s.slice_problem = Some(e),
        }
    })?;
    view_of(id)
}

#[cfg(test)]
mod tests;
