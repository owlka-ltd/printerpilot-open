// The design workbench, end to end through the real command bodies, a real (fake) hub and the real client. Included from `lib.rs`'s
// test module so it can use its fixtures (`paired_state`, `World`).
//
// WHAT THESE PIN: the exact requests; that looking, editing and previewing write NOTHING; that a Save sends exactly one request
// whatever is pressed around it; that a go-back sends the version it was asked for; and that a hub that refuses is quoted, not
// paraphrased.

use crate::cad::{self, flow, DesignsView, Edit as CadEdit, TimeView};

macro_rules! cj { ($($t:tt)*) => { serde_json::json!($($t)*) }; }

const CAD_VOCAB: &str = include_str!("../../tests/fixtures/cad_vocabulary_wire.json");
const CAD_WIRE: &str = include_str!("../../tests/fixtures/cad_wire.json");

fn cad_wire() -> serde_json::Value {
    serde_json::from_str(CAD_WIRE).unwrap()
}

#[derive(Clone, Default)]
struct CadHub {
    /// The design routes are not on this hub (a hub that predates them).
    old: bool,
    /// Any part with a box wider than 500 is refused by the live picture, as the hub refuses a combination only it can judge.
    refuse_wide_boxes: bool,
    /// `POST /v1/cad/designs` is refused the way the hub refuses a bad part.
    create_refused: bool,
    /// The print-time route says there is no printer to measure for.
    no_printer: bool,
    /// Which version is newest right now. Moves when a save or a go-back is answered.
    head: Arc<Mutex<&'static str>>,
    /// How many times the job has been asked after.
    polls: Arc<AtomicUsize>,
}

fn cad_stl() -> Vec<u8> {
    shapes::stl::cuboid([0.0; 3], [60.0, 40.0, 15.0])
}

fn cad_handler(cfg: CadHub) -> relay::fake::Handler {
    use base64::Engine as _;
    let w = cad_wire();
    let vocab: serde_json::Value = serde_json::from_str(CAD_VOCAB).unwrap();
    let shapes_w: serde_json::Value = serde_json::from_str(include_str!("../../tests/fixtures/shapes_wire.json")).unwrap();
    let stl = base64::engine::general_purpose::STANDARD.encode(cad_stl());
    let gone = || (404, cj!("404: Not Found"));
    let sk: serde_json::Value = serde_json::from_str(include_str!("../../tests/fixtures/cad_sketch_wire.json")).unwrap();
    Arc::new(move |method, path, q, body| {
        let head = *cfg.head.lock().unwrap();
        let design = w["design_id"].as_str().unwrap();
        match (method, path) {
            ("GET", "/v1/cad/vocabulary") if cfg.old => gone(),
            ("GET", "/v1/cad/vocabulary") => (200, vocab.clone()),
            ("GET", "/v1/cad/shapes") => (200, shapes_w["catalogue"].clone()),
            ("GET", "/v1/cad/designs") if cfg.old => gone(),
            ("GET", "/v1/cad/designs") => (200, w["designs"].clone()),
            ("POST", "/v1/cad/designs") if cfg.create_refused => (w["create_refused"]["status"].as_u64().unwrap() as u16, w["create_refused"]["body"].clone()),
            ("POST", "/v1/cad/designs") => (201, w["created"].clone()),
            // The hub's own solver's answers (`make-cad-sketch-fixture.py`), chosen by the sketch that was sent.
            ("POST", "/v1/cad/sketch/solve") if cfg.old => gone(),
            ("POST", "/v1/cad/sketch/solve") => {
                let sent = &body["sketch"];
                for (k, a) in [("bracket", "bracket_answer"), ("wider", "wider_answer"), ("over", "over_answer")] {
                    if cad::same(sent, &sk[k]) {
                        return (200, sk[a].clone());
                    }
                }
                (422, cj!({"reason": "The rule d9 names p99, which is not in the sketch.", "fix": "Use the names in the sketch."}))
            }
            ("POST", "/v1/cad/preview") => {
                let wide = body["part"]["ops"].as_array().map(|o| o.iter().any(|s| s["op"] == "box" && s["size"][0].as_f64().unwrap_or(0.0) > 500.0)).unwrap_or(false);
                if cfg.refuse_wide_boxes && wide {
                    return (422, cj!({"reason": "Step 'base': that box is wider than the engine can build.", "fix": "Change the step named above.", "step": "base"}));
                }
                (200, cj!({"content_type": "model/stl", "data_b64": stl}))
            }
            ("GET", p) if p == format!("/v1/cad/designs/{design}") => (200, match head {
                "01R4" => w["design_after_save"].clone(),
                "01R5" => w["design_after_revert"].clone(),
                _ => w["design"].clone(),
            }),
            ("GET", p) if p.starts_with(&format!("/v1/cad/designs/{design}/revisions/")) && p.ends_with("/export") => {
                if q["format"].as_str() == Some("stl") {
                    (200, cj!({"content_type": "model/stl", "data_b64": stl}))
                } else {
                    (200, cj!({"content_type": "application/octet-stream", "data_b64": base64::engine::general_purpose::STANDARD.encode(b"STEP-FILE")}))
                }
            }
            ("GET", p) if p.starts_with(&format!("/v1/cad/designs/{design}/revisions/")) => match p.rsplit('/').next().unwrap() {
                "01R3" => (200, w["revision_head"].clone()),
                "01R4" => (200, w["saved_r4"].clone()),
                _ => (404, cj!({"reason": "There is no such version.", "fix": ""})),
            },
            ("GET", p) if p == format!("/v1/cad/designs/{}", "box-945ce7") => (200, cj!({"id": "box-945ce7", "name": "Box", "head": "01B1", "head_note": null, "revisions": [{"id": "01B1", "seq": 1}]})),
            ("GET", "/v1/cad/designs/box-945ce7/revisions/01B1") => (200, w["created"].clone()),
            ("POST", p) if p == format!("/v1/cad/designs/{design}/revisions") => {
                *cfg.head.lock().unwrap() = "01R4";
                (201, w["saved_r4"].clone())
            }
            ("POST", p) if p == format!("/v1/cad/designs/{design}/revert") => {
                *cfg.head.lock().unwrap() = "01R5";
                (201, w["reverted_r5"].clone())
            }
            ("POST", p) if p.ends_with("/print-time") && cfg.no_printer => (w["no_printer"]["status"].as_u64().unwrap() as u16, w["no_printer"]["body"].clone()),
            ("POST", p) if p.ends_with("/print-time") => {
                cfg.polls.store(0, Ordering::SeqCst);
                (202, w["job_queued"].clone())
            }
            ("GET", "/v1/cad/jobs/a1b2c3d4e5f6") => {
                if cfg.polls.fetch_add(1, Ordering::SeqCst) < 1 {
                    (200, w["job_running"].clone())
                } else {
                    (200, w["job_done"].clone())
                }
            }
            _ => (404, cj!({"reason": "no such route", "fix": ""})),
        }
    })
}

async fn cad_world(name: &str, cfg: CadHub) -> World {
    let relay = FakeRelay::start().await;
    let hub = FakeHub::start(&relay.url, HubBehaviour { answer_pairs: true, delay: Duration::ZERO, handler: cad_handler(cfg) }).await;
    relay.register_code(CODE, &hub.deeplink(&relay.url, &hub.secret));
    let root = scratch(name);
    World { relay, hub, tokens: root.join("no-hub-here").join("tokens.json"), app_dir: root.join("app") }
}

async fn cad_state(w: &World, name: &str) -> AppState {
    paired_state(w, "http://127.0.0.1:1").await.with_cad_dir(scratch(&format!("{name}-files")))
}

/// Does the route table name this request? `{id}` and `{rev}` stand for one segment each.
fn cad_route_named(method: &str, path: &str, table: &[(&str, &str)]) -> bool {
    table.iter().any(|(m, pattern)| {
        let (a, b): (Vec<&str>, Vec<&str>) = (pattern.split('/').collect(), path.split('/').collect());
        *m == method && a.len() == b.len() && a.iter().zip(&b).all(|(x, y)| x.starts_with('{') || x == y)
    })
}

/// Everything the hub saw. THE ROUTE TABLE: the workbench's own routes plus the shape library and the Library import, and never a
/// printer, a start, a queue, a slice, the assistant or the other model routes.
fn cad_traffic(w: &World) -> Vec<(String, String, serde_json::Value, serde_json::Value)> {
    let log = w.hub.log.lock().unwrap();
    let out: Vec<_> = log.ran.iter().map(|(_, m, p, q, b)| (m.clone(), p.clone(), q.clone(), b.clone())).collect();
    let table: Vec<(&str, &str)> = cad::ROUTES.iter().map(|(m, p, _)| (*m, *p)).chain(cad::ALSO_USED).collect();
    for (m, p, _, _) in &out {
        assert!(cad_route_named(m, p, &table), "the workbench sent {m} {p}, which is not in its route table");
        for never in ["/start", "/pause", "/cancel", "/stop", "/v1/ask", "/v1/printers", "/v1/queue", "/v1/slicer", "/v1/cad/mesh", "/v1/cad/model", "/v1/fuse"] {
            assert!(!p.contains(never), "the workbench reached {p}");
        }
    }
    out
}

fn cad_writes(w: &World) -> Vec<(String, String, serde_json::Value)> {
    cad_traffic(w)
        .into_iter()
        .filter(|(m, p, _, _)| m == "POST" && p != "/v1/cad/preview" && p != "/v1/cad/sketch/solve" && !p.ends_with("/print-time"))
        .map(|(m, p, _, b)| (m, p, b))
        .collect()
}

fn cad_posts(w: &World, suffix: &str) -> Vec<serde_json::Value> {
    cad_traffic(w).into_iter().filter(|(m, p, _, _)| m == "POST" && p.ends_with(suffix)).map(|(_, _, _, b)| b).collect()
}

fn cad_gets(w: &World, contains: &str) -> usize {
    cad_traffic(w).iter().filter(|(m, p, _, _)| m == "GET" && p.contains(contains)).count()
}

const PEN: &str = "pen-tray-4f2a9c";

fn step_ids(v: &cad::WorkbenchView) -> Vec<String> {
    v.steps.iter().map(|s| s.id.clone()).collect()
}

#[tokio::test]
async fn opening_a_design_reads_it_and_looking_at_it_sends_nothing_that_writes() {
    let w = cad_world("cad-open", CadHub::default()).await;
    let state = cad_state(&w, "cad-open").await;
    let DesignsView::Ready { rows, .. } = flow::designs_in(&state).await else { panic!("the list did not open") };
    assert_eq!(rows.len(), 3);

    let v = flow::open_in(&state, PEN).await.expect("opened");
    assert_eq!(step_ids(&v), ["base", "hole", "shape"]);
    assert_eq!((v.title.as_str(), v.head.as_deref(), v.dirty, v.is_new), ("Pen tray", Some("01R3"), false, false));
    assert_eq!(v.steps[2].title, "Box", "the shape library was read so the shape step has its name");
    assert_eq!(v.versions.len(), 3);
    assert_eq!(v.saved.as_ref().unwrap().size_text.as_deref(), Some("60 \u{00D7} 40 \u{00D7} 15 mm"));

    // the saved version's model, as the hub built it
    let m = flow::model_in(&state, None).await;
    let shapes::PreviewView::Ready { model, remembered, .. } = &m else { panic!("{m:?}") };
    assert_eq!((model.size_text.as_str(), *remembered), ("60 \u{00D7} 40 \u{00D7} 15 mm", false), "measured from the mesh that arrived");
    assert!(matches!(flow::model_in(&state, Some(model.frame.camera.scene_radius)).await, shapes::PreviewView::Ready { remembered: true, .. }), "a second look asks nothing");
    assert_eq!(cad_gets(&w, "/export"), 1);

    assert!(cad_writes(&w).is_empty(), "NOTHING IS WRITTEN BY LOOKING");
    assert!(cad_traffic(&w).iter().all(|(m, ..)| m == "GET"));
}

#[tokio::test]
async fn editing_and_previewing_write_nothing_and_each_save_is_exactly_one_replace() {
    let w = cad_world("cad-save", CadHub::default()).await;
    let state = cad_state(&w, "cad-save").await;
    flow::open_in(&state, PEN).await.unwrap();

    // edit a lot, looking at it as the window does after each change
    let cat_edit = |e: CadEdit, sel: Option<&str>| flow::edit_in(&state, &e, sel).expect("edit");
    cat_edit(CadEdit::MoveDown { step: "base".into() }, None);
    cat_edit(CadEdit::Param { step: "hole".into(), edit: shapes::Edit::Number { name: "diameter".into(), value: 10.0 } }, Some("hole"));
    let v = cat_edit(CadEdit::Delete { step: "shape".into() }, None);
    assert_eq!((v.dirty, v.save.can_save, step_ids(&v)), (true, true, vec!["hole".to_string(), "base".to_string()]));
    for _ in 0..3 {
        assert!(matches!(flow::preview_in(&state, None).await, shapes::PreviewView::Ready { .. }));
    }
    assert!(cad_writes(&w).is_empty(), "NOTHING IS SAVED UNTIL SAVE");
    let previews = cad_posts(&w, "/v1/cad/preview");
    assert_eq!(previews.len(), 1, "three looks at the same steps, one request: {previews:?}");
    assert_eq!(previews[0]["design"], PEN, "the design lends its pictures");
    assert_eq!(previews[0]["part"]["ops"].as_array().unwrap().len(), 2, "the whole list as it stands, not a change");

    // SAVE, pressed twice at once: one request
    let (a, b) = tokio::join!(flow::save_in(&state, None), flow::save_in(&state, None));
    let (a, b) = (a.unwrap(), b.unwrap());
    let writes = cad_writes(&w);
    assert_eq!(writes.len(), 1, "exactly one revision per Save, whatever is pressed around it: {writes:?}");
    let (m, p, body) = &writes[0];
    assert_eq!((m.as_str(), p.as_str()), ("POST", format!("/v1/cad/designs/{PEN}/revisions").as_str()));
    assert_eq!(body["parent"], "01R3", "on top of the version that was shown");
    assert_eq!(body["change"]["type"], "replace");
    let sent: Vec<&str> = body["change"]["ops"].as_array().unwrap().iter().map(|o| o["id"].as_str().unwrap()).collect();
    assert_eq!(sent, ["hole", "base"]);
    assert_eq!(body["change"]["ops"][0]["diameter"], cj!(10));
    assert_eq!(body["change"]["name"], "Pen tray");
    // whichever of the two answers came last, the screen shows the save
    assert!(a.head.as_deref() == Some("01R4") || b.head.as_deref() == Some("01R4"));

    let v = flow::view_in(&state, None);
    assert_eq!((v.head.as_deref(), v.dirty, v.note.as_deref()), (Some("01R4"), false, Some(cad::SAVED_VERSION)));
    assert_eq!(v.versions.len(), 4, "the list of versions was read again");
    assert!(v.versions.last().unwrap().shown);
    assert!(!v.save.can_save && v.save.reason.as_deref() == Some(cad::NOTHING_CHANGED));
    // pressed again with nothing changed: nothing is sent
    let v = flow::save_in(&state, None).await.unwrap();
    assert_eq!(v.problem.as_deref(), Some(cad::NOTHING_CHANGED));
    assert_eq!(cad_writes(&w).len(), 1);

    // a later change is a later version (the fake hub answers every save with the same steps, so what is open is its answer)
    flow::edit_in(&state, &CadEdit::MoveDown { step: "base".into() }, None).unwrap();
    flow::save_in(&state, None).await.unwrap();
    let writes = cad_writes(&w);
    assert_eq!(writes.len(), 2);
    assert_eq!(writes[1].2["parent"], "01R4", "the second save builds on the first");
}

#[tokio::test]
async fn a_new_design_is_one_create_on_save_and_never_before() {
    let w = cad_world("cad-new", CadHub::default()).await;
    let state = cad_state(&w, "cad-new").await;
    let v = flow::new_in(&state).await.unwrap();
    assert!(v.is_new && v.steps.is_empty() && v.empty_text.is_some() && !v.save.can_save);
    flow::edit_in(&state, &CadEdit::AddStep { op_id: "box".into(), shape_id: None }, None).unwrap();
    flow::edit_in(&state, &CadEdit::Name { text: " Stand ".into() }, None).unwrap();
    flow::edit_in(&state, &CadEdit::Param { step: "box".into(), edit: shapes::Edit::Typed { name: "size#0".into(), text: "30".into() } }, None).unwrap();
    assert!(matches!(flow::preview_in(&state, None).await, shapes::PreviewView::Ready { .. }));
    assert!(cad_writes(&w).is_empty());
    assert!(cad_posts(&w, "/v1/cad/preview")[0].get("design").is_none(), "an unsaved design has no pictures to lend");

    let v = flow::save_in(&state, None).await.unwrap();
    let writes = cad_writes(&w);
    assert_eq!(writes.len(), 1);
    assert_eq!((writes[0].0.as_str(), writes[0].1.as_str()), ("POST", "/v1/cad/designs"));
    assert_eq!(writes[0].2["intent"], "Built step by step.");
    assert_eq!(writes[0].2["part"]["name"], "Stand");
    assert_eq!(writes[0].2["part"]["ops"][0]["size"], cj!([30, 20, 20]));
    assert_eq!((v.design_id.as_deref(), v.head.as_deref(), v.is_new, v.dirty), (Some("stand-77aa11"), Some("01N1"), false, false));
    assert_eq!(v.note.as_deref(), Some(cad::SAVED_NEW));
    // and pressing Save again sends nothing at all
    flow::save_in(&state, None).await.unwrap();
    assert_eq!(cad_writes(&w).len(), 1);
}

#[tokio::test]
async fn a_save_the_hub_refuses_is_its_own_sentence_nothing_is_lost_and_it_can_be_pressed_again() {
    let w = cad_world("cad-refused", CadHub { create_refused: true, ..Default::default() }).await;
    let state = cad_state(&w, "cad-refused").await;
    flow::new_in(&state).await.unwrap();
    flow::edit_in(&state, &CadEdit::AddStep { op_id: "box".into(), shape_id: None }, None).unwrap();
    flow::edit_in(&state, &CadEdit::Name { text: "Stand".into() }, None).unwrap();
    let said = cad_wire()["create_refused"]["body"].clone();
    let v = flow::save_in(&state, None).await.unwrap();
    assert_eq!(v.problem.as_deref(), Some(format!("{} {}", said["reason"].as_str().unwrap(), said["fix"].as_str().unwrap()).as_str()), "the hub's words, unchanged");
    assert!(v.is_new && v.dirty && v.steps.len() == 1 && v.save.can_save, "the steps are still there and Save is lit again");
    flow::save_in(&state, None).await.unwrap();
    assert_eq!(cad_writes(&w).len(), 2, "a refused save is retried by pressing it, once per press");
}

#[tokio::test]
async fn going_back_sends_the_version_asked_for_once_and_makes_that_the_steps() {
    let w = cad_world("cad-revert", CadHub::default()).await;
    let state = cad_state(&w, "cad-revert").await;
    flow::open_in(&state, PEN).await.unwrap();
    // nothing to go back to: the shown version, a version that does not exist
    for bad in ["01R3", "01R9", ""] {
        let v = flow::revert_in(&state, bad, None).await.unwrap();
        assert_eq!(v.problem.as_deref(), Some("That is not a version this design can go back to."), "{bad:?}");
    }
    assert!(cad_writes(&w).is_empty());

    let v = flow::revert_in(&state, "01R1", None).await.unwrap();
    let writes = cad_writes(&w);
    assert_eq!(writes.len(), 1);
    assert_eq!((writes[0].1.as_str(), &writes[0].2), (format!("/v1/cad/designs/{PEN}/revert").as_str(), &cj!({"to": "01R1"})), "the version that was asked for");
    assert_eq!((v.head.as_deref(), v.note.as_deref(), v.dirty), (Some("01R5"), Some(cad::WENT_BACK), false));
    assert_eq!(step_ids(&v), ["base"], "the older steps are now the steps");
    assert_eq!(v.versions.len(), 5, "history is kept: nothing was deleted");
}

#[tokio::test]
async fn print_time_asks_once_follows_the_job_and_quotes_the_slicer() {
    let w = cad_world("cad-time", CadHub::default()).await;
    let state = cad_state(&w, "cad-time").await;
    flow::open_in(&state, PEN).await.unwrap();
    let first = flow::time_in(&state, None).await;
    let TimeView::Working { job, .. } = first else { panic!("{first:?}") };
    assert_eq!(job, "a1b2c3d4e5f6");
    assert!(matches!(flow::time_in(&state, Some(&job)).await, TimeView::Working { .. }), "still running");
    assert_eq!(flow::time_in(&state, Some(&job)).await, TimeView::Done { sentence: "The slicer says it will take 1 h 12 min.".into() });
    let posts = cad_posts(&w, "/print-time");
    assert_eq!(posts.len(), 1);
    assert_eq!(posts[0], cj!({}), "no printer is named: the hub uses the one the design was last checked against");
    assert!(cad_traffic(&w).iter().any(|(m, p, ..)| m == "POST" && p == &format!("/v1/cad/designs/{PEN}/revisions/01R3/print-time")), "the saved version, by id");
    assert!(cad_writes(&w).is_empty());
}

#[tokio::test]
async fn print_time_with_no_printer_to_measure_for_is_the_hubs_sentence() {
    let w = cad_world("cad-time-no", CadHub { no_printer: true, ..Default::default() }).await;
    let state = cad_state(&w, "cad-time-no").await;
    flow::open_in(&state, PEN).await.unwrap();
    assert_eq!(flow::time_in(&state, None).await, TimeView::Failed { message: "Say which printer to measure for. Pass printer.".into() });
}

#[tokio::test]
async fn save_a_file_writes_the_hubs_export_without_overwriting_and_only_in_a_format_it_offers() {
    let w = cad_world("cad-export", CadHub::default()).await;
    let state = cad_state(&w, "cad-export").await;
    let dir = state.cad_dir.clone().unwrap();
    flow::open_in(&state, PEN).await.unwrap();
    let one = flow::export_in(&state, "stl").await.unwrap();
    assert_eq!(std::fs::read(&one.path).unwrap(), cad_stl(), "the bytes the hub sent");
    assert_eq!(one.text, "Saved Pen tray.stl in your Downloads folder.");
    let two = flow::export_in(&state, "stl").await.unwrap();
    assert!(two.path.ends_with("Pen tray 2.stl"), "{}", two.path);
    assert_eq!(std::fs::read(dir.join("Pen tray.stl")).unwrap(), cad_stl(), "the first file is untouched");
    let step = flow::export_in(&state, "step").await.unwrap();
    assert_eq!(std::fs::read(&step.path).unwrap(), b"STEP-FILE");
    let before = cad_gets(&w, "/export");
    assert!(flow::export_in(&state, "obj").await.is_err(), "a format the hub does not offer sends nothing");
    assert!(flow::export_in(&state, "../../x").await.is_err());
    assert_eq!(cad_gets(&w, "/export"), before);
    let asked = cad_traffic(&w).into_iter().find(|(m, p, q, _)| m == "GET" && p.ends_with("/export") && q["format"] == "step").is_some();
    assert!(asked);
    assert!(cad_writes(&w).is_empty());
}

#[tokio::test]
async fn slice_it_over_the_relay_says_why_before_anything_is_exported_or_uploaded() {
    let w = cad_world("cad-slice", CadHub::default()).await;
    let state = cad_state(&w, "cad-slice").await;
    flow::open_in(&state, PEN).await.unwrap();
    let before = cad_traffic(&w).len();
    assert_eq!(flow::slice_in(&state).await.unwrap_err(), make::IMPORT_NEEDS_DIRECT);
    assert_eq!(cad_traffic(&w).len(), before, "no export, no upload, no slice");
    assert!(flow::view_in(&state, None).save.button == "Save", "and the screen is usable again: the hand-off is not left busy");
    assert_eq!(flow::slice_in(&state).await.unwrap_err(), make::IMPORT_NEEDS_DIRECT);
}

#[tokio::test]
async fn a_hub_without_the_design_routes_is_told_to_update_and_nothing_else_happens() {
    let w = cad_world("cad-old", CadHub { old: true, ..Default::default() }).await;
    let state = cad_state(&w, "cad-old").await;
    assert_eq!(flow::designs_in(&state).await, DesignsView::OutOfDate { title: cad::OUT_OF_DATE_TITLE, message: cad::OUT_OF_DATE });
    assert_eq!(flow::open_in(&state, PEN).await.unwrap_err(), cad::OUT_OF_DATE);
    assert_eq!(flow::new_in(&state).await.unwrap_err(), cad::OUT_OF_DATE);
    assert!(cad_writes(&w).is_empty());
}

#[tokio::test]
async fn a_picture_the_hub_refuses_is_its_sentence_and_the_steps_stay() {
    let w = cad_world("cad-wide", CadHub { refuse_wide_boxes: true, ..Default::default() }).await;
    let state = cad_state(&w, "cad-wide").await;
    flow::open_in(&state, PEN).await.unwrap();
    flow::edit_in(&state, &CadEdit::Param { step: "base".into(), edit: shapes::Edit::Number { name: "size#0".into(), value: 600.0 } }, None).unwrap();
    let said = flow::preview_in(&state, None).await;
    let shapes::PreviewView::Refused { message } = said else { panic!("{said:?}") };
    assert_eq!(message, "Step 'base': that box is wider than the engine can build.", "the hub's words, unchanged");
    assert_eq!(step_ids(&flow::view_in(&state, None)).len(), 3, "the steps are untouched");
    flow::edit_in(&state, &CadEdit::Param { step: "base".into(), edit: shapes::Edit::Number { name: "size#0".into(), value: 60.0 } }, None).unwrap();
    assert!(matches!(flow::preview_in(&state, None).await, shapes::PreviewView::Ready { .. }));
}

#[tokio::test]
async fn opening_another_design_drops_the_first_ones_changes_and_a_shape_set_up_elsewhere_is_a_first_step_not_a_save() {
    let w = cad_world("cad-other", CadHub::default()).await;
    let state = cad_state(&w, "cad-other").await;
    flow::open_in(&state, PEN).await.unwrap();
    flow::edit_in(&state, &CadEdit::Delete { step: "hole".into() }, None).unwrap();
    assert!(flow::view_in(&state, None).dirty);
    let v = flow::open_in(&state, "box-945ce7").await.unwrap();
    assert!(!v.dirty && v.design_id.as_deref() == Some("box-945ce7"), "the other design's draft is gone");

    // "Add another shape": the box as set up on the shape screen, wider than its default
    let mut set_up = shapes::Values::new();
    set_up.insert("width".into(), cj!(55));
    let v = flow::seed_in(&state, "box", &set_up, "").await.unwrap();
    assert!(v.is_new && v.design_id.is_none());
    assert_eq!((v.name.as_str(), v.steps.len(), v.steps[0].title.as_str()), ("Box", 1, "Box"), "named for the shape, which is a blank's only proposal");
    assert_eq!(v.selected.as_deref(), Some("shape"));
    let first = &flow::edit_in(&state, &CadEdit::AddStep { op_id: "shape".into(), shape_id: Some("cylinder".into()) }, None).unwrap();
    assert_eq!(step_ids(first), ["shape", "shape_2"], "the next shape joins the first");
    assert!(cad_writes(&w).is_empty(), "NOTHING IS SAVED BY SETTING A SHAPE UP");
    flow::save_in(&state, None).await.unwrap();
    let writes = cad_writes(&w);
    assert_eq!(writes.len(), 1);
    assert_eq!(writes[0].2["part"]["ops"][0]["params"]["width"], cj!(55), "the settings came with it");
    assert_eq!(writes[0].2["part"]["ops"].as_array().unwrap().len(), 2);
}

#[tokio::test]
async fn a_change_made_while_a_save_is_on_its_way_is_refused_in_words_and_the_reply_leaves_exactly_the_hubs_steps() {
    let w = cad_world("cad-busy", CadHub::default()).await;
    let state = cad_state(&w, "cad-busy").await;
    flow::open_in(&state, PEN).await.unwrap();
    flow::edit_in(&state, &CadEdit::MoveDown { step: "base".into() }, None).unwrap();
    let steps_at_save = step_ids(&flow::view_in(&state, None));

    // The save is polled first, so it is on its way (busy) when the change arrives.
    let (saved, refused) = tokio::join!(
        flow::save_in(&state, None),
        async { flow::edit_in(&state, &CadEdit::Name { text: "Typed during the save".into() }, None) }
    );
    saved.unwrap();
    assert_eq!(refused.unwrap_err(), cad::BUSY_EDIT, "refused in plain words, not swallowed");
    assert_eq!(steps_at_save, ["hole", "base", "shape"]);

    // After the reply the steps are exactly what the hub built, and the refused change left no trace in them.
    let v = flow::view_in(&state, None);
    assert!(!v.busy && !v.dirty, "the save is over and nothing is half-applied");
    assert_eq!(v.name, "Pen tray", "the refused name did not land and was not kept to be replayed");
    assert_eq!(step_ids(&v), ["base", "hole", "shape"], "the hub's answer, whole");
    assert_eq!(cad_writes(&w).len(), 1);
    // and the screen is usable again at once
    let v = flow::edit_in(&state, &CadEdit::Name { text: "Pen tray 2".into() }, None).unwrap();
    assert_eq!((v.name.as_str(), v.dirty), ("Pen tray 2", true));
}

/// THE SKETCH EDITOR, THROUGH THE REAL CLIENT. Opening it, drawing and dragging send nothing; each solve is ONE read whose body is
/// the sketch as it stands and whose answer moves the points; Done is an edit; nothing is written until Save; and a sketch the hub
/// refuses is shown in its own words. MUTANT: send the solve while dragging, or write the sketch without Save.
#[tokio::test]
async fn the_sketch_editor_solves_on_the_hub_as_a_read_and_done_is_an_edit() {
    let sk: serde_json::Value = serde_json::from_str(include_str!("../../tests/fixtures/cad_sketch_wire.json")).unwrap();
    let w = cad_world("cad-sketch", CadHub::default()).await;
    let state = cad_state(&w, "cad-sketch").await;
    flow::new_in(&state).await.unwrap();
    flow::edit_in(&state, &CadEdit::AddStep { op_id: "extrude".into(), shape_id: None }, None).unwrap();
    cad::ops_mut(&mut state.cad.lock().unwrap().draft)[0]["sketch"] = sk["bracket"].clone();
    let before = cad_traffic(&w).len();
    let v = flow::sketch_open_in(&state, "extrude", "sketch").unwrap();
    assert_eq!((v.title.as_str(), v.badge.state), ("Outline, seen from above", "unknown"));
    assert_eq!(cad_traffic(&w).len(), before, "opening the editor asks nothing");

    let v = flow::sketch_solve_in(&state).await.unwrap();
    assert_eq!((v.badge.state, v.badge.label.as_str()), ("exact", "Fully defined"));
    let solves = cad_posts(&w, "/v1/cad/sketch/solve");
    assert_eq!(solves.len(), 1);
    assert!(cad::same(&solves[0]["sketch"], &sk["bracket"]), "the sketch as it stands: {}", solves[0]);

    use cad::sketch_edit::Action;
    flow::sketch_act_in(&state, &Action::SetValue { rule: "d1".into(), text: "50".into() }).unwrap();
    for x in [31.0, 32.0, 33.0] {
        flow::sketch_act_in(&state, &Action::DragBegin { x: 30.0, y: 5.0, radius: 1.0 }).unwrap();
        flow::sketch_act_in(&state, &Action::DragTo { x, y: 5.0 }).unwrap();
        flow::sketch_act_in(&state, &Action::Undo).unwrap();
    }
    assert_eq!(cad_posts(&w, "/v1/cad/sketch/solve").len(), 1, "dragging is local");
    let v = flow::sketch_solve_in(&state).await.unwrap();
    assert_eq!(v.badge.state, "exact");
    let p2 = v.points.iter().find(|p| p.id == "p2").unwrap().at;
    assert!((p2[0] - 50.0).abs() < 1e-6, "{p2:?}");

    // a sketch the hub will not take: its words, as the badge
    flow::sketch_act_in(&state, &Action::SetValue { rule: "d2".into(), text: "11".into() }).unwrap();
    let v = flow::sketch_solve_in(&state).await.unwrap();
    assert_eq!(v.badge.state, "refused");
    assert!(v.badge.words.starts_with("The rule d9 names p99"), "{}", v.badge.words);
    flow::sketch_act_in(&state, &Action::Undo).unwrap();

    let v = flow::sketch_close_in(&state, true, Some("extrude")).unwrap();
    assert!(v.dirty);
    let draft_sketch = cad::ops_of(&state.cad.lock().unwrap().draft)[0]["sketch"].clone();
    let d1 = draft_sketch["constraints"].as_array().unwrap().iter().find(|c| c["id"] == "d1").unwrap()["value"].clone();
    assert_eq!(d1.as_f64(), Some(50.0));
    assert!(cad_writes(&w).is_empty(), "NOTHING IS WRITTEN UNTIL SAVE");

    // Save is the one write, and it carries the solved sketch
    flow::edit_in(&state, &CadEdit::Name { text: "PP test bracket".into() }, None).unwrap();
    flow::save_in(&state, None).await.unwrap();
    let writes = cad_writes(&w);
    assert_eq!(writes.len(), 1);
    assert!(cad::same(&writes[0].2["part"]["ops"][0]["sketch"], &draft_sketch));
}
