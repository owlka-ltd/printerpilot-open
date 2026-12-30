// "Measure" and "Make printable", end to end through the real command bodies, a real (fake) hub and the real client. Included from
// `lib.rs`'s test module so it can use its fixtures (`paired_state`, `World`).

use crate::modelpick::{MEASURE_TOO_OLD, STEP_NO_ANSWER, STEP_TOO_OLD};

macro_rules! j { ($($t:tt)*) => { serde_json::json!($($t)*) }; }

/// The hub's own shape for `POST /v1/cad/model/measure` (`meshwork.measure`: `model_transform.measure` plus `file` and `summary`).
fn pick_measured(snapped: bool) -> serde_json::Value {
    j!({
        "frame": "plate",
        "snapped": if snapped { j!({"a": {"point": [0.0, 0.0, 0.0], "part": 1, "part_name": "Cube", "moved_mm": 0.4},
                                    "b": {"point": [10.0, 20.0, 30.0], "part": 1, "part_name": "Cube", "moved_mm": 0.2}}) } else { serde_json::Value::Null },
        "a": [0.0, 0.0, 0.0], "b": [10.0, 20.0, 30.0],
        "distance_mm": 37.416574, "dx_mm": 10.0, "dy_mm": -20.0, "dz_mm": 30.0,
        "file": "Cube",
        "summary": "The two points are 37.42 mm apart (10.00 across x, 20.00 across y, 30.00 up z)."
    })
}

/// The hub's own shape for `POST /v1/cad/model/from-step` (`meshwork.from_step`, 201).
fn pick_converted() -> serde_json::Value {
    j!({
        "model": {"detail": "STL file, 2 MB. In your PrinterPilot folder.", "id": "m-stl-1", "kind": "model", "location": "folder",
                  "name": "Bracket", "path": "/x/PrinterPilot/Bracket.stl"},
        "summary": "I turned Bracket into a model you can print: 40 x 20 x 10 mm, 1,200 triangles. It is in your Library as a new STL; the STEP file is untouched.",
        "notes": [], "editable": false, "kind": "mesh",
        "mesh_note": crate::meshcombine::HUB_MESH_WORDS,
        "measured": {"size_mm": [40.0, 20.0, 10.0], "volume_mm3": 7000.5, "triangles": 1200, "solids": 1, "accuracy_mm": 0.01}
    })
}

fn step_item() -> serde_json::Value {
    j!({"id": "m-step-1", "name": "Bracket.step", "kind": "model", "path": "/x/PrinterPilot/Bracket.step", "detail": "STEP file, 3 MB. In your PrinterPilot folder."})
}

#[derive(Clone, Default)]
struct PickHub {
    /// `(status, body)`: both routes are refused this way.
    refusal: Option<(u16, serde_json::Value)>,
    /// Both routes are ones this hub does not have.
    old: bool,
    /// The measure answer says the points were moved to corners.
    snapped: bool,
    /// Answer 201 with a body that names no new model.
    no_model: bool,
}

/// A hub whose Library is a list the from-step route adds to. The STEP file in it is never touched by any route.
fn pick_hub_handler(cfg: PickHub, library: Arc<Mutex<Vec<serde_json::Value>>>) -> relay::fake::Handler {
    Arc::new(move |method, path, _q, _body| match (method, path) {
        ("POST", "/v1/cad/model/measure" | "/v1/cad/model/from-step") if cfg.old => (404, j!("404: Not Found")),
        ("POST", "/v1/cad/model/measure" | "/v1/cad/model/from-step") if cfg.refusal.is_some() => cfg.refusal.clone().unwrap(),
        ("POST", "/v1/cad/model/measure") => (200, pick_measured(cfg.snapped)),
        ("POST", "/v1/cad/model/from-step") if cfg.no_model => (201, j!({"summary": "Done."})),
        ("POST", "/v1/cad/model/from-step") => {
            library.lock().unwrap().push(pick_converted()["model"].clone());
            (201, pick_converted())
        }
        ("GET", "/v1/library") => (200, j!({"items": library.lock().unwrap().clone()})),
        _ => (404, j!({"reason": "no such route", "fix": ""})),
    })
}

async fn pick_world(name: &str, cfg: PickHub, delay: Duration) -> (World, Arc<Mutex<Vec<serde_json::Value>>>) {
    let library = Arc::new(Mutex::new(vec![step_item()]));
    let relay = FakeRelay::start().await;
    let hub = FakeHub::start(&relay.url, HubBehaviour { answer_pairs: true, delay, handler: pick_hub_handler(cfg, library.clone()) }).await;
    relay.register_code(CODE, &hub.deeplink(&relay.url, &hub.secret));
    let root = scratch(name);
    (World { relay, hub, tokens: root.join("no-hub-here").join("tokens.json"), app_dir: root.join("app") }, library)
}

/// Everything the hub saw. THE ROUTE TABLE: the two routes of this slice (plus the Library list, which `modelwork_library_in`
/// reads), and never a printer, a start, a queue, a slice, the assistant, the other model routes or the fuse routes.
fn pick_traffic(w: &World) -> Vec<(String, String, serde_json::Value)> {
    let log = w.hub.log.lock().unwrap();
    let out: Vec<_> = log.ran.iter().map(|(_, m, p, _, b)| (m.clone(), p.clone(), b.clone())).collect();
    for (m, p, _) in &out {
        assert!(
            matches!((m.as_str(), p.as_str()), ("POST", "/v1/cad/model/measure") | ("POST", "/v1/cad/model/from-step") | ("GET", "/v1/library")),
            "measure / make printable sent {m} {p}"
        );
        for never in ["/start", "/pause", "/cancel", "/stop", "/v1/ask", "/v1/printers", "/v1/queue", "/v1/slicer", "/v1/cad/mesh", "/v1/cad/model/edit", "/v1/cad/model/inspect", "/v1/fuse"] {
            assert!(!p.contains(never), "reached {p}");
        }
    }
    out
}

fn writes(t: &[(String, String, serde_json::Value)]) -> Vec<&str> {
    t.iter().filter(|(m, _, _)| m != "GET").map(|(_, p, _)| p.as_str()).collect()
}

// A placement with a real holder and a quarter turn, so a click cannot reach the hub unconverted by luck.
const HOLDER: [f64; 3] = [-5.0, -1.5, 7.0];

fn scene_of(plate: [f64; 3], turn: f64) -> Vec<f64> {
    let s = [plate[0] + HOLDER[0], plate[2] + HOLDER[1], -plate[1] + HOLDER[2]];
    let (sn, c) = turn.sin_cos();
    vec![s[0] * c + s[2] * sn, s[1], -s[0] * sn + s[2] * c]
}

#[tokio::test]
async fn measuring_posts_the_exact_plate_body_to_the_one_route_and_shows_the_distance() {
    let (w, _) = pick_world("pick-measure", PickHub::default(), Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let turn = std::f64::consts::FRAC_PI_2;
    let v = modelwork_measure_in(&state, "m-cube", &scene_of([0.0, 0.0, 0.0], turn), &scene_of([10.0, 20.0, 30.0], turn), &HOLDER, turn, false)
        .await
        .expect("measured");
    assert_eq!(v.distance, "37.4 mm");
    assert_eq!(v.axes, "x +10.0 · y \u{2212}20.0 · z +30.0 mm");
    assert_eq!(v.snapped_note, None);
    let t = pick_traffic(&w);
    assert_eq!(t.len(), 1, "one measure, one request: {t:?}");
    assert_eq!((t[0].0.as_str(), t[0].1.as_str()), ("POST", "/v1/cad/model/measure"));
    assert_eq!(
        t[0].2,
        j!({"base": {"model": "m-cube"}, "a": [0.0, 0.0, 0.0], "b": [10.0, 20.0, 30.0], "snap": false, "frame": "plate"}),
        "the clicks arrive in the hub's plate frame, not the scene's"
    );
}

#[tokio::test]
async fn snapping_is_asked_for_and_the_answer_says_the_points_moved() {
    let (w, _) = pick_world("pick-snap", PickHub { snapped: true, ..Default::default() }, Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let v = modelwork_measure_in(&state, "m-cube", &scene_of([1.0, 2.0, 3.0], 0.0), &scene_of([4.0, 5.0, 6.0], 0.0), &HOLDER, 0.0, true).await.expect("measured");
    assert_eq!(v.snapped_note.as_deref(), Some("Both points moved to the nearest corner."));
    let t = pick_traffic(&w);
    assert_eq!(t[0].2["snap"], j!(true));
    assert_eq!(t[0].2["a"], j!([1.0, 2.0, 3.0]));
}

#[tokio::test]
async fn a_hand_over_that_is_not_a_point_sends_nothing_at_all() {
    let (w, _) = pick_world("pick-bad-point", PickHub::default(), Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let ok = vec![1.0, 2.0, 3.0];
    assert!(modelwork_measure_in(&state, "m", &ok, &[1.0, 2.0], &HOLDER, 0.0, false).await.is_err());
    assert!(modelwork_measure_in(&state, "m", &[f64::NAN, 0.0, 0.0], &ok, &HOLDER, 0.0, false).await.is_err());
    assert!(modelwork_measure_in(&state, "m", &ok, &ok, &[0.0], 0.0, false).await.is_err());
    assert!(modelwork_measure_in(&state, "m", &ok, &ok, &HOLDER, f64::NAN, false).await.is_err());
    assert!(pick_traffic(&w).is_empty(), "a refusal here must send nothing");
}

#[tokio::test]
async fn the_hubs_refusal_of_a_measure_is_shown_word_for_word_reason_then_fix() {
    let body = j!({"reason": "I cannot find that model in your Library.", "fix": "Choose one from the list."});
    let (w, _) = pick_world("pick-measure-refused", PickHub { refusal: Some((404, body.clone())), ..Default::default() }, Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = modelwork_measure_in(&state, "gone", &[0.0; 3], &[1.0; 3], &HOLDER, 0.0, false).await.expect_err("refused");
    assert_eq!(e, format!("{} {}", body["reason"].as_str().unwrap(), body["fix"].as_str().unwrap()));
}

#[tokio::test]
async fn a_hub_without_the_measure_route_is_called_too_old_in_words() {
    let (w, _) = pick_world("pick-measure-old", PickHub { old: true, ..Default::default() }, Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = modelwork_measure_in(&state, "m", &[0.0; 3], &[1.0; 3], &HOLDER, 0.0, false).await.expect_err("old hub");
    assert_eq!(e, MEASURE_TOO_OLD);
}

#[tokio::test]
async fn a_measure_is_given_longer_than_an_ordinary_call() {
    let (w, _) = pick_world("pick-measure-patient", PickHub::default(), Duration::from_millis(700)).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await.with_model_wait(Duration::from_secs(5));
    modelwork_measure_in(&state, "m", &[0.0; 3], &[1.0; 3], &HOLDER, 0.0, true).await.expect("waited for the answer");
}

#[tokio::test]
async fn making_printable_sends_exactly_one_request_shows_the_new_model_and_leaves_the_step_file_alone() {
    let (w, library) = pick_world("pick-step", PickHub::default(), Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let before = modelwork_library_in(&state).await.expect("the Library");
    assert_eq!(before.step_files.len(), 1, "the STEP file is offered");
    assert_eq!((before.step_files[0].id.as_str(), before.step_files[0].format.as_str()), ("m-step-1", "STEP"));
    assert!(before.models.is_empty());

    let done = modelwork_from_step_in(&state, "m-step-1", "Bracket.step").await.expect("converted");
    assert_eq!(done.saved.id, "m-stl-1");
    assert_eq!((done.saved.name.as_str(), done.saved.format.as_str()), ("Bracket", "STL"));
    assert_eq!(done.text, "Saved as “Bracket” in your Library. Your original, “Bracket.step”, is untouched.");
    assert!(done.measured.contains(&"Size: 40.0 × 20.0 × 10.0 mm".to_string()), "{:?}", done.measured);

    let t = pick_traffic(&w);
    assert_eq!(writes(&t), ["/v1/cad/model/from-step"], "exactly one write: {t:?}");
    let post = t.iter().find(|(m, _, _)| m == "POST").unwrap();
    assert_eq!(post.2, j!({"base": {"model": "m-step-1"}}), "the STEP file is named and nothing else is sent");

    // The Library as it is now: the new STL beside the STEP file, which is exactly what it was.
    let after = modelwork_library_in(&state).await.expect("the Library again");
    assert_eq!(after.step_files, before.step_files, "the STEP file is untouched");
    assert_eq!(after.models.len(), 1);
    assert_eq!(after.models[0].id, "m-stl-1");
    assert_eq!(library.lock().unwrap()[0], step_item(), "nothing the hub holds about the original changed");
}

#[tokio::test]
async fn a_refused_conversion_is_shown_whole_and_saves_nothing() {
    let body = j!({"kind": "unavailable", "reason": "Making a STEP file printable needs a part of the design engine that is not set up on your Mac.",
                   "fix": "There is nothing to do in the app that will fix this, and nothing is wrong with your drawing."});
    let (w, library) = pick_world("pick-step-refused", PickHub { refusal: Some((503, body.clone())), ..Default::default() }, Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = modelwork_from_step_in(&state, "m-step-1", "Bracket.step").await.expect_err("refused");
    assert_eq!(e, format!("{} {}", body["reason"].as_str().unwrap(), body["fix"].as_str().unwrap()));
    assert_eq!(library.lock().unwrap().len(), 1, "nothing was saved");
    assert_eq!(writes(&pick_traffic(&w)).len(), 1, "and it was asked once");
}

#[tokio::test]
async fn a_hub_without_the_from_step_route_is_called_too_old_in_words() {
    let (w, _) = pick_world("pick-step-old", PickHub { old: true, ..Default::default() }, Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    assert_eq!(modelwork_from_step_in(&state, "m-step-1", "Bracket.step").await.expect_err("old hub"), STEP_TOO_OLD);
}

#[tokio::test]
async fn an_answer_that_names_no_model_says_the_hub_may_have_saved_one() {
    let (w, _) = pick_world("pick-step-nomodel", PickHub { no_model: true, ..Default::default() }, Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = modelwork_from_step_in(&state, "m-step-1", "Bracket.step").await.expect_err("unreadable");
    assert!(e.contains("If it finished, the new model is in your Library."), "{e}");
}

#[tokio::test]
async fn a_conversion_is_given_longer_than_an_ordinary_call_and_a_stopped_wait_says_the_hub_may_still_finish() {
    let (w, _) = pick_world("pick-step-patient", PickHub::default(), Duration::from_millis(700)).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await.with_model_wait(Duration::from_secs(5));
    modelwork_from_step_in(&state, "m-step-1", "Bracket.step").await.expect("waited for the answer");
    let (w, _) = pick_world("pick-step-impatient", PickHub::default(), Duration::from_millis(900)).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await.with_model_wait(Duration::from_millis(100));
    let e = modelwork_from_step_in(&state, "m-step-1", "Bracket.step").await.expect_err("gave up waiting");
    assert!(e == STEP_NO_ANSWER || (e.contains("may still") && e.contains("before trying again")), "{e}");
    assert!(!e.to_lowercase().contains("nothing was"), "the app does not know that: {e}");
}
