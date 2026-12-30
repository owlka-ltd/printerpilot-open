//! The workbench's calls to the hub, and what each one does to the session. Every `*_in` function is the body of one command in
//! `lib.rs`; the tests drive these against a real (fake) hub and the real client.
//!
//! THE ORDER OF THE LOCKS, everywhere: the shape library first, the workbench session second, and never across an `await`. A
//! command reads what it needs under the locks, lets them go, asks the hub, and takes them again to record the answer.

use serde::Serialize;
use serde_json::Value;
use std::path::{Path, PathBuf};

use super::*;
use crate::hub::{self, HubError};
use crate::AppState;

// ------------------------------------------------------------------------------------- reading the hub

/// A hub that is too old to have the design routes answers a missing-route 404, which is told apart from a 404 with a sentence.
fn failed(e: HubError) -> String {
    if hub::is_route_missing(&e) {
        OUT_OF_DATE.to_string()
    } else {
        e.to_string()
    }
}

async fn load_vocabulary(state: &AppState) -> Result<Vocabulary, String> {
    let bytes = crate::with_hub_keep(state, |h| async move { h.cad_vocabulary_bytes().await }).await.map_err(failed)?;
    parse_vocabulary(&bytes)
}

/// The shape library, read once so a shape step can be named and its settings shown. A hub without it still opens every design:
/// a shape step then says so and is kept as it is.
async fn ensure_catalogue(state: &AppState) {
    if state.shapes.lock().unwrap().catalogue.is_some() {
        return;
    }
    if let Ok(raw) = crate::with_hub_keep(state, |h| async move { h.cad_shapes().await }).await {
        if let Ok(c) = shapes::parse_catalogue(&raw) {
            let mut sh = state.shapes.lock().unwrap();
            if sh.catalogue.is_none() {
                sh.adopt(c, None, &[]);
            }
        }
    }
}

/// What the window draws now, for the step it has open.
pub fn view_in(state: &AppState, selected: Option<&str>) -> WorkbenchView {
    let sh = state.shapes.lock().unwrap();
    let cad = state.cad.lock().unwrap();
    view(&cad, sh.catalogue.as_ref(), selected)
}

/// `GET /v1/cad/designs`.
pub async fn designs_in(state: &AppState) -> DesignsView {
    match crate::with_hub_keep(state, |h| async move { h.cad_designs().await }).await {
        Ok(raw) => designs_view(&raw),
        Err(e) if hub::is_route_missing(&e) => DesignsView::OutOfDate { title: OUT_OF_DATE_TITLE, message: OUT_OF_DATE },
        Err(e) => DesignsView::Failed { title: CANT_LIST_TITLE, message: e.to_string() },
    }
}

/// A blank design: nothing is sent to make it, and nothing is saved until Save.
pub async fn new_in(state: &AppState) -> Result<WorkbenchView, String> {
    let voc = load_vocabulary(state).await?;
    ensure_catalogue(state).await;
    state.cad.lock().unwrap().reset(voc);
    Ok(view_in(state, None))
}

/// "Add another shape": the shape the customer has set up on the shape screen becomes the first step of a new design, with its
/// settings. Nothing is sent to make it; Save is the only write.
pub async fn seed_in(state: &AppState, shape_id: &str, values: &shapes::Values, name: &str) -> Result<WorkbenchView, String> {
    let voc = load_vocabulary(state).await?;
    ensure_catalogue(state).await;
    let selected = {
        let sh = state.shapes.lock().unwrap();
        let mut cad = state.cad.lock().unwrap();
        cad.reset(voc);
        let cat = sh.catalogue.as_ref();
        let shape = cat.and_then(|c| c.shape(shape_id)).ok_or_else(|| shapes::NO_SUCH_SHAPE.to_string())?;
        let op = cad.vocabulary.as_ref().and_then(Vocabulary::shape_op).cloned().ok_or_else(|| NO_SUCH_KIND.to_string())?;
        let params = shapes::normalise(shape, values);
        let new = new_step(&cad.draft, &op, Some((shape.id.as_str(), &params)));
        let id = step_id(&new).to_string();
        ops_mut(&mut cad.draft).push(new);
        let wanted = if name.trim().is_empty() { shape.name.clone() } else { name.trim().to_string() };
        cad.draft["name"] = Value::String(wanted);
        cad.generation += 1;
        id
    };
    Ok(view_in(state, Some(&selected)))
}

/// Open a design: its steps as the newest version was built from them, and every version. Reads only.
pub async fn open_in(state: &AppState, design: &str) -> Result<WorkbenchView, String> {
    hub::cad_segment(design).map_err(|e| e.to_string())?;
    let voc = load_vocabulary(state).await?;
    let id = design.to_string();
    let detail = crate::with_hub_keep(state, {
        let id = id.clone();
        move |h| {
            let id = id.clone();
            async move { h.cad_design(&id).await }
        }
    })
    .await
    .map_err(failed)?;
    let head = detail.get("head").and_then(Value::as_str).filter(|h| !h.is_empty()).ok_or_else(|| "This design has no saved version to open.".to_string())?.to_string();
    let rev = crate::with_hub_keep(state, {
        let (id, head) = (id.clone(), head.clone());
        move |h| {
            let (id, head) = (id.clone(), head.clone());
            async move { h.cad_revision(&id, &head).await }
        }
    })
    .await
    .map_err(failed)?;
    let doc = rev.get("part").filter(|p| p.get("ops").map(Value::is_array).unwrap_or(false)).cloned().ok_or_else(|| "This design's steps could not be read.".to_string())?;
    ensure_catalogue(state).await;
    {
        let mut cad = state.cad.lock().unwrap();
        cad.reset(voc);
        cad.design = Some(id);
        cad.head = Some(head);
        cad.base = Some(doc.clone());
        cad.draft = doc;
        cad.versions = versions_of(&detail);
        cad.saved = Some(saved_card(&rev));
        cad.formats = formats_of(&rev);
        cad.evaluated = evaluated_of(&rev);
    }
    Ok(view_in(state, None))
}

/// The window sent a change. The draft changes here; nothing is sent to the hub.
pub fn edit_in(state: &AppState, edit: &Edit, selected: Option<&str>) -> Result<WorkbenchView, String> {
    let next = {
        let sh = state.shapes.lock().unwrap();
        let mut cad = state.cad.lock().unwrap();
        let done = apply(&mut cad, sh.catalogue.as_ref(), edit)?;
        done.selected.unwrap_or_else(|| selected.map(str::to_string))
    };
    Ok(view_in(state, next.as_deref()))
}

/// The sketch pad's rules for an outline's corner points. No hub call.
pub fn sketch_in(state: &AppState, step: &str, field: &str, points: Vec<shapes::sketch::Pt>, snap: f64, action: &shapes::sketch::Action) -> Result<shapes::sketch::SketchView, String> {
    let cad = state.cad.lock().unwrap();
    let p = sketch_param(&cad, step, field).ok_or_else(|| "That step has no drawing.".to_string())?;
    Ok(shapes::sketch::run(&p, points, snap, action))
}

/// What the hub worked each variable out to, from a version's JSON (`Revision.variables`). Never from the `X-Variables` header of a
/// preview: the relay does not carry headers.
pub fn evaluated_of(rev: &Value) -> Vec<Value> {
    rev.get("variables").and_then(Value::as_array).cloned().unwrap_or_default()
}

// ------------------------------------------------------------------------------------- the sketch editor

pub const SKETCH_NOT_OFFERED: &str = "Your Mac cannot check sketches yet. Update PrinterPilot on your Mac.";

/// Open the sketch editor on one step's sketch field. No hub call; the window asks for the first solve straight after.
pub fn sketch_open_in(state: &AppState, step_id_: &str, field: &str) -> Result<sketch_edit::EditorView, String> {
    open_sketch(&mut state.cad.lock().unwrap(), step_id_, field)
}

/// One action in the sketch editor: local, no hub call.
pub fn sketch_act_in(state: &AppState, action: &sketch_edit::Action) -> Result<sketch_edit::EditorView, String> {
    let mut cad = state.cad.lock().unwrap();
    let ed = cad.sketch.as_mut().ok_or_else(|| "No sketch is open.".to_string())?;
    if let Err(why) = ed.act(action) {
        ed.note = Some(why);
    }
    Ok(ed.view())
}

/// SOLVE: the sketch as it stands goes to the hub, which moves its points until the rules hold. A READ. The answer is used only
/// if the drawing has not changed since it was asked (otherwise the window asks again).
pub async fn sketch_solve_in(state: &AppState) -> Result<sketch_edit::EditorView, String> {
    let (body, generation) = {
        let cad = state.cad.lock().unwrap();
        cad.sketch.as_ref().ok_or_else(|| "No sketch is open.".to_string())?.solve_body()
    };
    let got = crate::with_hub_keep(state, move |h| {
        let b = body.clone();
        async move { h.cad_sketch_solve(b).await }
    })
    .await;
    let mut cad = state.cad.lock().unwrap();
    let ed = cad.sketch.as_mut().ok_or_else(|| "No sketch is open.".to_string())?;
    match got {
        Ok(v) => {
            ed.apply_solve(generation, &v);
        }
        Err(e) if hub::is_route_missing(&e) => ed.solve_refused(generation, SKETCH_NOT_OFFERED),
        Err(HubError::Refused { reason, fix, .. }) => ed.solve_refused(generation, &[reason, fix.unwrap_or_default()].join(" ").trim().to_string()),
        Err(e) => return Err(e.to_string()),
    }
    Ok(ed.view())
}

/// Close the editor: `keep` puts the sketch into the step (an edit; nothing is saved until Save), otherwise it is dropped.
pub fn sketch_close_in(state: &AppState, keep: bool, selected: Option<&str>) -> Result<WorkbenchView, String> {
    if keep {
        let (step, field) = {
            let cad = state.cad.lock().unwrap();
            let ed = cad.sketch.as_ref().ok_or_else(|| "That sketch is not open any more.".to_string())?;
            (ed.step.clone(), ed.field.clone())
        };
        return edit_in(state, &Edit::SketchDone { step, field }, selected);
    }
    state.cad.lock().unwrap().sketch = None;
    Ok(view_in(state, selected))
}

// ------------------------------------------------------------------------------------- the pictures

fn ready(key: &str, model: shapes::Ready, previous_radius: Option<f32>, remembered: bool) -> shapes::PreviewView {
    let reframe = shapes::needs_reframe(previous_radius, model.frame.camera.scene_radius);
    shapes::PreviewView::Ready { key: key.to_string(), model, reframe, remembered }
}

/// The live picture of the steps as they stand: a READ. The hub builds a light mesh and keeps nothing; steps it has built lately are
/// answered from memory with no request at all.
pub async fn preview_in(state: &AppState, previous_radius: Option<f32>) -> shapes::PreviewView {
    let (body, key) = {
        let cad = state.cad.lock().unwrap();
        if !cad.is_open() || ops_of(&cad.draft).is_empty() {
            return shapes::PreviewView::Failed { message: NEEDS_A_STEP.to_string() };
        }
        let body = preview_body(&cad);
        let key = shapes::preview_key(&body);
        if let Some(m) = cad.previews.get(&key) {
            return ready(&key, m.clone(), previous_radius, true);
        }
        (body, key)
    };
    let answer = crate::with_hub_keep(state, move |h| {
        let body = body.clone();
        async move { h.patient(shapes::PREVIEW_WAIT).cad_preview(&body).await }
    })
    .await;
    match shapes::preview_from(answer) {
        Ok(mesh) => {
            let model = shapes::ready_from(&mesh);
            state.cad.lock().unwrap().remember(&key, model.clone());
            ready(&key, model, previous_radius, false)
        }
        Err(v) => v,
    }
}

/// The model of the SAVED version, as the hub built it (its STL export): the picture shown while nothing has been changed.
pub async fn model_in(state: &AppState, previous_radius: Option<f32>) -> shapes::PreviewView {
    let (design, head) = {
        let cad = state.cad.lock().unwrap();
        match (cad.design.clone(), cad.head.clone()) {
            (Some(d), Some(h)) => (d, h),
            _ => return shapes::PreviewView::Failed { message: NOT_OPEN.to_string() },
        }
    };
    let key = format!("saved:{design}/{head}");
    if let Some(m) = state.cad.lock().unwrap().previews.get(&key) {
        return ready(&key, m.clone(), previous_radius, true);
    }
    let answer = crate::with_hub_keep(state, {
        let (d, r) = (design.clone(), head.clone());
        move |h| {
            let (d, r) = (d.clone(), r.clone());
            async move { h.patient(shapes::PREVIEW_WAIT).cad_export(&d, &r, "stl").await }
        }
    })
    .await;
    match shapes::preview_from(answer) {
        Ok(mesh) => {
            let model = shapes::ready_from(&mesh);
            state.cad.lock().unwrap().remember(&key, model.clone());
            ready(&key, model, previous_radius, false)
        }
        Err(shapes::PreviewView::Failed { message }) if message == shapes::PREVIEW_UNREADABLE => shapes::PreviewView::Failed { message: MODEL_UNREADABLE.to_string() },
        Err(v) => v,
    }
}

// ------------------------------------------------------------------------------------- saving

/// The hub's answer to a save or a go-back, taken in: the design's steps are now what the hub built, and that is also what the draft
/// is. (The hub fills in every default; keeping the draft as typed would read as a change the customer never made.)
fn adopt(cad: &mut Session, sent: &Value, raw: &Value, note: &str) {
    let doc = raw.get("part").filter(|p| p.get("ops").map(Value::is_array).unwrap_or(false)).cloned().unwrap_or_else(|| sent.clone());
    if let Some(d) = raw.get("design").and_then(Value::as_str) {
        cad.design = Some(d.to_string());
    }
    if let Some(r) = raw.get("revision").and_then(Value::as_str) {
        cad.head = Some(r.to_string());
    }
    cad.base = Some(doc.clone());
    cad.draft = doc;
    cad.saved = Some(saved_card(raw));
    cad.formats = formats_of(raw);
    cad.evaluated = evaluated_of(raw);
    cad.sketch = None;
    cad.note = Some(note.to_string());
    cad.problem = None;
    cad.param_note = None;
    cad.generation += 1;
}

async fn refresh_versions(state: &AppState) {
    let Some(design) = state.cad.lock().unwrap().design.clone() else { return };
    let r = crate::with_hub_keep(state, move |h| {
        let d = design.clone();
        async move { h.cad_design(&d).await }
    })
    .await;
    let mut cad = state.cad.lock().unwrap();
    match r {
        Ok(detail) => {
            cad.versions = versions_of(&detail);
            cad.versions_problem = None;
        }
        // An older hub without this route has no history to show, which is not an error.
        Err(e) if hub::is_route_missing(&e) => cad.versions.clear(),
        Err(e) => cad.versions_problem = Some(e.to_string()),
    }
}

fn said(e: HubError) -> String {
    let s = e.to_string();
    if s == hub::NO_ANSWER_IN_TIME {
        SAVE_TIMED_OUT.to_string()
    } else {
        s
    }
}

enum Plan {
    Create(Value),
    Revise(String, Value),
}

/// SAVE: the one write of this screen. A new design is made once; an existing one gets ONE new version holding the whole step
/// list as it now stands. Nothing is sent when nothing changed, when the name or the steps are missing, or while a save is already
/// on its way, so a double click saves once.
pub async fn save_in(state: &AppState, selected: Option<&str>) -> Result<WorkbenchView, String> {
    let plan = {
        let mut cad = state.cad.lock().unwrap();
        if !cad.is_open() {
            return Err(NOT_OPEN.to_string());
        }
        if cad.busy {
            drop(cad);
            return Ok(view_in(state, selected));
        }
        if let Some(why) = cad.cannot_save_because() {
            cad.problem = Some(why);
            drop(cad);
            return Ok(view_in(state, selected));
        }
        cad.problem = None;
        cad.busy = true;
        match (&cad.design, revise_body(&cad)) {
            (Some(d), Some(body)) if cad.is_existing() => Plan::Revise(d.clone(), body),
            _ => Plan::Create(create_body(&cad)),
        }
    };
    let sent = state.cad.lock().unwrap().draft.clone();
    let wait = state.model_wait;
    let (answer, note) = match &plan {
        Plan::Create(body) => {
            let body = body.clone();
            (crate::with_hub_keep(state, move |h| { let b = body.clone(); async move { h.patient(wait).cad_create_design(b).await } }).await, SAVED_NEW)
        }
        Plan::Revise(design, body) => {
            let (design, body) = (design.clone(), body.clone());
            (crate::with_hub_keep(state, move |h| { let (d, b) = (design.clone(), body.clone()); async move { h.patient(wait).cad_revise(&d, b).await } }).await, SAVED_VERSION)
        }
    };
    {
        let mut cad = state.cad.lock().unwrap();
        cad.busy = false;
        match answer {
            Ok(raw) => adopt(&mut cad, &trimmed_doc(&sent), &raw, note),
            Err(e) => cad.problem = Some(said(e)),
        }
    }
    refresh_versions(state).await;
    Ok(view_in(state, selected))
}

fn trimmed_doc(d: &Value) -> Value {
    let mut d = d.clone();
    let n = name_of(&d).trim().to_string();
    d["name"] = Value::String(n);
    d
}

/// GO BACK TO A VERSION: one new version with that older version's steps. The version asked for is the one sent.
pub async fn revert_in(state: &AppState, to: &str, selected: Option<&str>) -> Result<WorkbenchView, String> {
    let design = {
        let mut cad = state.cad.lock().unwrap();
        if !cad.is_open() {
            return Err(NOT_OPEN.to_string());
        }
        if cad.busy {
            drop(cad);
            return Ok(view_in(state, selected));
        }
        let Some(design) = cad.design.clone().filter(|_| cad.is_existing()) else { return Err(NOT_OPEN.to_string()) };
        let ok = cad.versions.iter().any(|v| v.id == to && v.ok) && cad.head.as_deref() != Some(to);
        if !ok {
            cad.problem = Some("That is not a version this design can go back to.".to_string());
            drop(cad);
            return Ok(view_in(state, selected));
        }
        cad.problem = None;
        cad.busy = true;
        design
    };
    let body = revert_body(to);
    let wait = state.model_wait;
    let answer = crate::with_hub_keep(state, {
        let design = design.clone();
        move |h| {
            let (d, b) = (design.clone(), body.clone());
            async move { h.patient(wait).cad_revert(&d, b).await }
        }
    })
    .await;
    {
        let mut cad = state.cad.lock().unwrap();
        cad.busy = false;
        match answer {
            Ok(raw) => {
                let sent = cad.draft.clone();
                adopt(&mut cad, &sent, &raw, WENT_BACK);
            }
            Err(e) => cad.problem = Some(said(e)),
        }
    }
    refresh_versions(state).await;
    // The step that was open may not exist in the older version.
    Ok(view_in(state, selected))
}

// ------------------------------------------------------------------------------------- the saved version

/// Where a saved file goes: the Downloads folder of whoever is using this computer.
pub fn downloads_dir() -> Option<PathBuf> {
    let home = std::env::var_os("HOME").or_else(|| std::env::var_os("USERPROFILE"))?;
    let d = PathBuf::from(home).join("Downloads");
    d.is_dir().then_some(d)
}

/// A name fit to be a file name: letters, digits, spaces, dashes and underscores.
pub fn file_stem(name: &str) -> String {
    let s: String = name.chars().map(|c| if c.is_alphanumeric() || c == ' ' || c == '-' || c == '_' { c } else { '-' }).collect();
    let s = s.trim().trim_matches('-').trim().to_string();
    if s.is_empty() {
        "design".to_string()
    } else {
        s.chars().take(60).collect()
    }
}

/// A file that does not exist yet: `Box.stl`, then `Box 2.stl`, and so on. Never overwrites.
fn write_unique(dir: &Path, stem: &str, ext: &str, bytes: &[u8]) -> Result<PathBuf, String> {
    use std::io::Write;
    for n in 1..1000 {
        let file = if n == 1 { format!("{stem}.{ext}") } else { format!("{stem} {n}.{ext}") };
        let path = dir.join(&file);
        match std::fs::OpenOptions::new().write(true).create_new(true).open(&path) {
            Ok(mut f) => {
                f.write_all(bytes).map_err(|e| format!("The file could not be written on this computer: {e}"))?;
                return Ok(path);
            }
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => continue,
            Err(e) => return Err(format!("The file could not be saved on this computer: {e}")),
        }
    }
    Err("There are too many files with that name in the folder.".to_string())
}

fn saved_version(state: &AppState) -> Result<(String, String, String, Vec<String>), String> {
    let cad = state.cad.lock().unwrap();
    match (cad.design.clone(), cad.head.clone()) {
        (Some(d), Some(h)) if cad.is_existing() => {
            let name = cad.saved.as_ref().map(|c| c.name.clone()).unwrap_or_else(|| name_of(cad.base.as_ref().unwrap_or(&cad.draft)));
            Ok((d, h, name, cad.formats.clone()))
        }
        _ => Err(NOT_OPEN.to_string()),
    }
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Exported {
    pub text: String,
    pub path: String,
}

/// SAVE A FILE: the saved version's model in one of the formats the hub offers, written to the Downloads folder. A READ on the hub.
pub async fn export_in(state: &AppState, format: &str) -> Result<Exported, String> {
    let (design, head, name, formats) = saved_version(state)?;
    let allowed = if formats.is_empty() { vec!["stl".to_string()] } else { formats };
    if !allowed.iter().any(|f| f == format) {
        return Err(format!("Your Mac does not offer {} for this design.", format.to_uppercase()));
    }
    let dir = state.cad_dir.clone().or_else(downloads_dir).ok_or_else(|| "This computer has no Downloads folder to put the file in.".to_string())?;
    let wait = state.model_wait;
    let fmt = format.to_string();
    let bytes = crate::with_hub_keep(state, move |h| {
        let (d, r, f) = (design.clone(), head.clone(), fmt.clone());
        async move { h.patient(wait).cad_export(&d, &r, &f).await }
    })
    .await
    .map_err(failed)?;
    let path = write_unique(&dir, &file_stem(&name), format, &bytes)?;
    let file = path.file_name().map(|f| f.to_string_lossy().to_string()).unwrap_or_default();
    Ok(Exported { text: format!("Saved {file} in your Downloads folder."), path: path.to_string_lossy().to_string() })
}

/// PRINT TIME: ask the slicer on the hub's Mac to measure the saved version (`job` is None), then follow the job. The sentence shown
/// is the hub's own.
pub async fn time_in(state: &AppState, job: Option<&str>) -> TimeView {
    let one = |e: HubError| TimeView::Failed { message: failed(e) };
    match job {
        None => {
            let (design, head, _, _) = match saved_version(state) {
                Ok(v) => v,
                Err(message) => return TimeView::Failed { message },
            };
            state.cad.lock().unwrap().time_polls = 0;
            match crate::with_hub_keep(state, move |h| {
                let (d, r) = (design.clone(), head.clone());
                async move { h.cad_print_time(&d, &r).await }
            })
            .await
            {
                Ok(raw) => time_view(&raw, 0),
                Err(e) => one(e),
            }
        }
        Some(id) => {
            let polls = {
                let mut cad = state.cad.lock().unwrap();
                cad.time_polls += 1;
                cad.time_polls
            };
            let id = id.to_string();
            match crate::with_hub_keep(state, move |h| {
                let id = id.clone();
                async move { h.cad_job(&id).await }
            })
            .await
            {
                Ok(raw) => time_view(&raw, polls),
                Err(e) => one(e),
            }
        }
    }
}

/// SLICE IT: the saved version's model goes into the hub's Library (as the phone does), and the window opens the Slice screen on
/// it. Done once per version: a second click finds the first one's place. Direct connection only (the relay cannot carry a file).
pub async fn slice_in(state: &AppState) -> Result<SlicePath, String> {
    let (design, head, name, _) = saved_version(state)?;
    let key = format!("{design}/{head}");
    let (design, head) = (design.clone(), head.clone());
    {
        let mut cad = state.cad.lock().unwrap();
        if let Some(p) = cad.sliced.get(&key) {
            return Ok(p.clone());
        }
        if cad.busy {
            return Err(ALREADY_SAVING.to_string());
        }
        cad.busy = true;
    }
    let result = async {
        let wait = state.model_wait;
        let file = format!("{}.stl", file_stem(&name));
        let meta = crate::make::import_metadata(&format!("{:032x}", rand::random::<u128>()), &file);
        // ONE call, so the door is asked first: the relay cannot carry a file, and a refusal there must not first export one.
        let entry = crate::with_hub(state, move |h| {
            let (d, r, file, meta) = (design.clone(), head.clone(), file.clone(), meta.clone());
            async move {
                if !h.carries_files() {
                    return Err(HubError::Other(crate::make::IMPORT_NEEDS_DIRECT.to_string()));
                }
                let h = h.patient(wait);
                let bytes = h.cad_export(&d, &r, "stl").await?;
                h.library_import(&meta, &file, &bytes).await
            }
        })
        .await?;
        let path = entry.get("path").and_then(Value::as_str).filter(|p| !p.is_empty()).ok_or_else(|| "The hub added the model to your Library but did not say where it is.".to_string())?.to_string();
        let shown = entry.get("name").and_then(Value::as_str).filter(|n| !n.is_empty()).unwrap_or(&name).to_string();
        Ok::<SlicePath, String>(SlicePath { path, name: shown })
    }
    .await;
    let mut cad = state.cad.lock().unwrap();
    cad.busy = false;
    if let Ok(p) = &result {
        cad.sliced.insert(key, p.clone());
    }
    result
}

/// A picture for a lettering-with-a-picture step: kept WITH the design on the hub (`POST .../assets`), then named in the step. The
/// hub's limit is a megabyte; it says so in its own words if the file is bigger. Needs a saved design and a direct connection.
pub async fn asset_in(state: &AppState, step: &str, field: &str, bytes: Vec<u8>, selected: Option<&str>) -> Result<WorkbenchView, String> {
    let design = state.cad.lock().unwrap().design.clone().ok_or_else(|| NO_PICTURE_YET.to_string())?;
    if bytes.is_empty() {
        return Err("That picture is empty.".to_string());
    }
    let bytes = std::sync::Arc::new(bytes);
    let raw = crate::with_hub(state, move |h| {
        let (d, b) = (design.clone(), bytes.clone());
        async move { h.cad_add_asset(&d, b.to_vec()).await }
    })
    .await?;
    let asset = raw.get("asset").and_then(Value::as_str).filter(|a| !a.is_empty()).ok_or_else(|| "The hub kept the picture but did not name it.".to_string())?.to_string();
    edit_in(state, &Edit::Asset { step: step.to_string(), field: field.to_string(), asset }, selected)
}

/// A picture of a design for a list: its newest version's model, as the hub built it, framed by Rust for the window to draw with the
/// same stage as the shape pictures. A READ. A model that cannot be read is an error in words, and the row keeps its placeholder.
pub async fn picture_in(state: &AppState, design: &str, revision: &str) -> Result<shapes::PictureItem, String> {
    hub::cad_segment(design).map_err(|e| e.to_string())?;
    // A list that does not know the newest version (the Library's) asks with none, and the design says which it is.
    let revision = if revision.is_empty() {
        let d = design.to_string();
        let detail = crate::with_hub_keep(state, move |h| {
            let d = d.clone();
            async move { h.cad_design(&d).await }
        })
        .await
        .map_err(failed)?;
        detail.get("head").and_then(Value::as_str).filter(|h| !h.is_empty()).ok_or_else(|| "This design has no saved version to draw.".to_string())?.to_string()
    } else {
        revision.to_string()
    };
    hub::cad_segment(&revision).map_err(|e| e.to_string())?;
    let (d, r) = (design.to_string(), revision);
    let wait = state.model_wait;
    let bytes = crate::with_hub_keep(state, move |h| {
        let (d, r) = (d.clone(), r.clone());
        async move { h.patient(wait).cad_export(&d, &r, "stl").await }
    })
    .await
    .map_err(failed)?;
    let mesh = shapes::stl::parse(&bytes).ok_or_else(|| MODEL_UNREADABLE.to_string())?;
    Ok(shapes::PictureItem { id: design.to_string(), part: mesh.draw_part(), frame: shapes::frame_of(&mesh) })
}

// ------------------------------------------------------------------------------------- a logo from a picture

pub const LOGO_NOT_OFFERED: &str = "The PrinterPilot hub on your Mac cannot make a logo from a picture yet. Update it, then try again.";
pub const LOGO_EMPTY: &str = "That picture is empty.";
pub const LOGO_NEEDS_NAME: &str = "Give the logo a name.";

/// The step that makes a logo, found by the hub's own flags rather than by name: the one step that is the WHOLE design
/// (`only_step`) and takes a picture.
pub fn logo_op(voc: &Vocabulary) -> Option<&OpSpec> {
    voc.ops.iter().find(|o| o.only_step && o.fields.iter().any(|f| f.kind == FieldKind::Asset))
}

/// The first version of a logo design, before the picture is kept with it: the hub keeps a picture only WITH a design (contract,
/// "A multicolour logo": create a design, upload the picture to it, then replace its steps). A small plate; replaced at once.
pub fn logo_placeholder(voc: &Vocabulary, name: &str) -> Option<Value> {
    let plate = voc.op("box").or_else(|| voc.ops.iter().find(|o| !o.only_step && !o.first_only && o.fields.iter().all(|f| f.kind != FieldKind::Params && f.kind != FieldKind::Asset)))?;
    let mut doc = empty_doc(voc.schema);
    doc["name"] = Value::String(name.to_string());
    let step = new_step(&doc, plate, None);
    ops_mut(&mut doc).push(step);
    Some(doc)
}

/// The step list that replaces the placeholder: the logo alone, with its picture and width.
pub fn logo_ops(op: &OpSpec, asset: &str, width: f64) -> Value {
    let picture = op.fields.iter().find(|f| f.kind == FieldKind::Asset).map(|f| f.name.clone()).unwrap_or_else(|| "asset".to_string());
    let mut step = serde_json::json!({ "id": "logo", "op": op.id });
    step[picture] = Value::String(asset.to_string());
    if let Some(w) = op.field("width") {
        step["width"] = serde_json::json!(w.clamp(width));
    }
    Value::Array(vec![step])
}

/// "Logo from a picture": a new design, the picture kept with it, and its steps replaced by the logo. Three writes, from one
/// click, in the order the hub requires. Nothing is printed or sliced. Opens the design in the workbench when done.
pub async fn logo_in(state: &AppState, name: &str, bytes: Vec<u8>, width: f64, printer: Option<&str>) -> Result<WorkbenchView, String> {
    let name = name.trim().to_string();
    if name.is_empty() {
        return Err(LOGO_NEEDS_NAME.to_string());
    }
    if bytes.is_empty() {
        return Err(LOGO_EMPTY.to_string());
    }
    let voc = load_vocabulary(state).await?;
    let op = logo_op(&voc).cloned().ok_or_else(|| LOGO_NOT_OFFERED.to_string())?;
    let placeholder = logo_placeholder(&voc, &name).ok_or_else(|| LOGO_NOT_OFFERED.to_string())?;
    let printer = printer.map(str::to_string).filter(|p| !p.is_empty());
    let wait = state.model_wait;
    let mut create = serde_json::json!({ "part": placeholder, "intent": "A logo from a picture." });
    if let Some(p) = &printer {
        create["printer"] = Value::String(p.clone());
    }
    let first = crate::with_hub_keep(state, move |h| {
        let b = create.clone();
        async move { h.patient(wait).cad_create_design(b).await }
    })
    .await
    .map_err(failed)?;
    let design = first.get("design").and_then(Value::as_str).filter(|d| !d.is_empty()).ok_or("The hub made the design but did not name it.")?.to_string();
    let head = first.get("revision").and_then(Value::as_str).unwrap_or("").to_string();
    let half = |why: String| format!("The design \u{201C}{name}\u{201D} was made, but the logo could not be added to it: {why}");
    let bytes = std::sync::Arc::new(bytes);
    let kept = crate::with_hub_keep(state, {
        let (d, b) = (design.clone(), bytes.clone());
        move |h| {
            let (d, b) = (d.clone(), b.clone());
            async move { h.cad_add_asset(&d, b.to_vec()).await }
        }
    })
    .await
    .map_err(|e| half(e.to_string()))?;
    let asset = kept.get("asset").and_then(Value::as_str).filter(|a| !a.is_empty()).ok_or_else(|| half("the hub kept the picture but did not name it.".to_string()))?.to_string();
    let mut revise = serde_json::json!({ "change": { "type": "replace", "ops": logo_ops(&op, &asset, width), "name": name }, "intent": "The logo from the picture." });
    if !head.is_empty() {
        revise["parent"] = Value::String(head);
    }
    if let Some(p) = &printer {
        revise["printer"] = Value::String(p.clone());
    }
    crate::with_hub_keep(state, {
        let d = design.clone();
        move |h| {
            let (d, b) = (d.clone(), revise.clone());
            async move { h.patient(wait).cad_revise(&d, b).await }
        }
    })
    .await
    .map_err(|e| half(e.to_string()))?;
    open_in(state, &design).await
}

/// One colour of a logo, and the head it prints from.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LogoColourRow {
    pub colour: String,
    /// "Colour 1, the backing".
    pub title: String,
    /// "Head 2".
    pub head: String,
    /// "on Generic PLA (#FFFFFF)".
    pub reel: Option<String>,
    pub reel_colour: Option<String>,
    /// The hub's words about how close the reel is.
    pub words: Option<String>,
    /// The reel is a visibly different colour.
    pub far: bool,
    pub area: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct UseHeads {
    pub step: String,
    pub field: String,
    pub text: String,
    pub label: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LogoColours {
    pub title: String,
    pub rows: Vec<LogoColourRow>,
    /// Where each colour would go on the chosen printer's reels NOW, when that differs from how the file was built.
    pub now: Vec<LogoColourRow>,
    pub now_title: Option<String>,
    pub now_note: Option<String>,
    /// Put the heads for the reels loaded now into the logo step (an edit; nothing is saved until Save).
    pub use_now: Option<UseHeads>,
    pub notes: Vec<String>,
    pub change_hint: String,
}

fn colour_row(c: &Value) -> Option<LogoColourRow> {
    let hex = c.get("hex").and_then(Value::as_str)?.to_string();
    let n = c.get("colour").and_then(Value::as_i64).unwrap_or(0);
    let head = c.get("head").or(c.get("extruder")).and_then(Value::as_i64);
    let role = c.get("role").and_then(Value::as_str);
    let reel = c.get("reel").filter(|r| r.is_object());
    let reel_name = reel.and_then(|r| r.get("name").and_then(Value::as_str).or(r.get("type").and_then(Value::as_str))).map(str::to_string);
    let reel_hex = reel.and_then(|r| r.get("hex")).and_then(Value::as_str).map(str::to_string);
    Some(LogoColourRow {
        title: if role == Some("backing") { format!("Colour {n}, the backing") } else { format!("Colour {n}") },
        head: head.map_or("No head".to_string(), |h| format!("Head {h}")),
        reel: match (&reel_name, &reel_hex) {
            (Some(nm), Some(hx)) => Some(format!("on {nm} ({hx})")),
            (Some(nm), None) => Some(format!("on {nm}")),
            (None, Some(hx)) => Some(format!("on a reel of {hx}")),
            _ => None,
        },
        reel_colour: reel_hex,
        words: c.get("words").and_then(Value::as_str).map(str::to_string).filter(|w| !w.trim().is_empty()),
        far: c.get("far").and_then(Value::as_bool).unwrap_or(false),
        area: c.get("area_mm2").and_then(Value::as_f64).map(|a| format!("{} mm\u{00B2}", a.round() as i64)),
        colour: hex,
    })
}

/// `GET .../colours[?printer=]`, as the workbench shows it.
pub fn logo_colours_view(v: &Value, printer_name: Option<&str>) -> LogoColours {
    let rows: Vec<LogoColourRow> = v.get("colours").and_then(Value::as_array).map(|a| a.iter().filter_map(colour_row).collect()).unwrap_or_default();
    let differs = v.get("differs").and_then(Value::as_bool).unwrap_or(false);
    let now_raw: Vec<Value> = v.get("now").and_then(Value::as_array).cloned().unwrap_or_default();
    let now: Vec<LogoColourRow> = if differs { now_raw.iter().filter_map(colour_row).collect() } else { vec![] };
    let who = printer_name.filter(|p| !p.is_empty()).unwrap_or("this printer");
    let use_now = (differs && !now_raw.is_empty())
        .then(|| {
            let key = v.get("change_with").and_then(|c| c.get("values")).and_then(Value::as_object).and_then(|m| m.keys().next().cloned())?;
            let (step, field) = key.split_once('.')?;
            let text = now_raw.iter().filter_map(|c| c.get("extruder").or(c.get("head")).and_then(Value::as_i64)).map(|h| h.to_string()).collect::<Vec<_>>().join(",");
            Some(UseHeads { step: step.to_string(), field: field.to_string(), text, label: format!("Use the heads for what is loaded on {who} now") })
        })
        .flatten();
    let mut notes: Vec<String> = v.get("notes").and_then(Value::as_array).map(|a| a.iter().filter_map(|n| n.as_str().map(str::to_string)).collect()).unwrap_or_default();
    if v.get("printer").is_some() && !differs && v.get("now").map_or(false, Value::is_array) {
        notes.push(format!("These heads match what is loaded on {who} now."));
    }
    LogoColours {
        title: "Colours and heads".to_string(),
        rows,
        now_title: (!now.is_empty()).then(|| format!("What is loaded on {who} now would put them on these heads instead")),
        now,
        now_note: v.get("now_note").and_then(Value::as_str).map(str::to_string),
        use_now,
        notes,
        change_hint: "To choose the heads yourself, type head numbers in colour order (like 2,1,4) in the logo step's heads, then Save.".to_string(),
    }
}

/// The open design's logo colours, matched against `printer`'s reels when one is named. None for a design that is not a logo,
/// a design never saved, or a hub too old to say. A READ.
pub async fn logo_colours_in(state: &AppState, printer: Option<&str>, printer_name: Option<&str>) -> Result<Option<LogoColours>, String> {
    let (design, head) = {
        let cad = state.cad.lock().unwrap();
        (cad.design.clone(), cad.head.clone())
    };
    let (Some(design), Some(head)) = (design, head) else { return Ok(None) };
    let printer = printer.map(str::to_string);
    let got = crate::with_hub_keep(state, move |h| {
        let (d, r, p) = (design.clone(), head.clone(), printer.clone());
        async move { h.cad_colours(&d, &r, p.as_deref()).await }
    })
    .await;
    match got {
        Ok(v) => Ok(Some(logo_colours_view(&v, printer_name))),
        Err(HubError::Refused { status: 422, .. }) => Ok(None),
        Err(e) if hub::is_route_missing(&e) => Ok(None),
        Err(e) => Err(e.to_string()),
    }
}
