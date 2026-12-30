// "Cut into or add onto", end to end through the real command body, a real (fake) hub and the real client. Included from
// `lib.rs`'s test module so it can use its fixtures (`paired_state`, `World`).

use crate::meshcombine::{MeshDraft, HUB_MESH_WORDS, NO_ANSWER, TOO_OLD};

macro_rules! j { ($($t:tt)*) => { serde_json::json!($($t)*) }; }

const MESH_WIRE: &str = include_str!("../../tests/fixtures/mesh_wire.json");

fn mesh_wire() -> serde_json::Value {
    serde_json::from_str(MESH_WIRE).unwrap()
}

#[derive(Clone, Default)]
struct MeshHub {
    /// A key of the fixture's `refused`: `POST /v1/cad/mesh` is refused that way. None = the cut is made.
    refusal: Option<&'static str>,
    /// `POST /v1/cad/mesh` is a route this hub does not have.
    old: bool,
}

fn mesh_handler(cfg: MeshHub) -> relay::fake::Handler {
    let w = mesh_wire();
    Arc::new(move |method, path, _q, _body| match (method, path) {
        ("POST", "/v1/cad/mesh") if cfg.old => (404, j!("404: Not Found")),
        ("POST", "/v1/cad/mesh") => match cfg.refusal {
            Some(k) => (w["refused"][k]["status"].as_u64().unwrap() as u16, w["refused"][k]["body"].clone()),
            None => (201, w["response"].clone()),
        },
        ("GET", "/v1/library") => (200, j!({"items": []})),
        _ => (404, j!({"reason": "no such route", "fix": ""})),
    })
}

async fn mesh_world(name: &str, cfg: MeshHub, delay: Duration) -> World {
    let relay = FakeRelay::start().await;
    let hub = FakeHub::start(&relay.url, HubBehaviour { answer_pairs: true, delay, handler: mesh_handler(cfg) }).await;
    relay.register_code(CODE, &hub.deeplink(&relay.url, &hub.secret));
    let root = scratch(name);
    World { relay, hub, tokens: root.join("no-hub-here").join("tokens.json"), app_dir: root.join("app") }
}

/// Everything the hub saw. THE ROUTE TABLE: the one mesh route (plus the Library list, which this command does not read), and
/// never a printer, a start, a queue, a slice, the assistant, the other model routes or the fuse routes.
fn mesh_traffic(w: &World) -> Vec<(String, String, serde_json::Value)> {
    let log = w.hub.log.lock().unwrap();
    let out: Vec<_> = log.ran.iter().map(|(_, m, p, _, b)| (m.clone(), p.clone(), b.clone())).collect();
    for (m, p, _) in &out {
        assert!(matches!((m.as_str(), p.as_str()), ("POST", "/v1/cad/mesh") | ("GET", "/v1/library")), "cut/add sent {m} {p}");
        for never in ["/start", "/pause", "/cancel", "/stop", "/v1/ask", "/v1/printers", "/v1/queue", "/v1/slicer", "/v1/cad/model", "/v1/cad/designs", "/v1/fuse", "/schema"] {
            assert!(!p.contains(never), "cut/add reached {p}");
        }
    }
    out
}

fn mesh_cut() -> MeshDraft {
    MeshDraft { diameter: "5".into(), through: true, ..Default::default() }
}

#[tokio::test]
async fn making_it_posts_the_exact_body_to_the_one_route_and_shows_the_saved_model() {
    let w = mesh_world("mesh-ok", MeshHub::default(), Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let d = MeshDraft { at_x: "3".into(), ..mesh_cut() };
    let done = meshcombine_make_in(&state, "m-cube", "Cube", "", &d).await.expect("saved");
    assert_eq!(done.saved.name, "Cube (cut)");
    assert_eq!(done.text, "Saved as “Cube (cut)” in your Library. Your original, “Cube”, is untouched.");
    assert_eq!(done.mesh_note.as_deref(), Some(HUB_MESH_WORDS));
    let t = mesh_traffic(&w);
    assert_eq!(t.len(), 1, "one click, one request: {t:?}");
    assert_eq!((t[0].0.as_str(), t[0].1.as_str()), ("POST", "/v1/cad/mesh"));
    assert_eq!(t[0].2, j!({"op": "cut", "base": {"model": "m-cube"}, "tool": {"shape": "cylinder", "diameter_mm": 5.0, "through": true, "axis": "z"}, "at": {"x": 3.0}}));
}

#[tokio::test]
async fn adding_another_model_posts_the_model_tool() {
    let w = mesh_world("mesh-add", MeshHub::default(), Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let d = MeshDraft { op: "add".into(), tool_kind: "model".into(), tool_model_id: "m-ring".into(), rest_on_top: true, ..Default::default() };
    meshcombine_make_in(&state, "m-cube", "Cube", "Cube with a ring", &d).await.expect("saved");
    let t = mesh_traffic(&w);
    assert_eq!(t[0].2, j!({"op": "add", "base": {"model": "m-cube"}, "tool": {"model": "m-ring"}, "rest_on": "top", "name": "Cube with a ring"}));
}

#[tokio::test]
async fn a_bad_number_sends_nothing_at_all() {
    let w = mesh_world("mesh-typo", MeshHub::default(), Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let d = MeshDraft { diameter: "five".into(), ..mesh_cut() };
    let e = meshcombine_make_in(&state, "m", "M", "", &d).await.expect_err("refused before any request");
    assert_eq!(e, "“five” is not a number. Say how wide the cylinder is, in millimetres.");
    assert!(mesh_traffic(&w).is_empty(), "a refusal here must send nothing");
}

#[tokio::test]
async fn the_hubs_refusal_is_shown_word_for_word_reason_then_fix() {
    let w = mesh_world("mesh-refused", MeshHub { refusal: Some("nothing_changed"), ..Default::default() }, Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = meshcombine_make_in(&state, "m", "M", "", &mesh_cut()).await.expect_err("refused");
    let b = &mesh_wire()["refused"]["nothing_changed"]["body"];
    assert_eq!(e, format!("{} {}", b["reason"].as_str().unwrap(), b["fix"].as_str().unwrap()));
}

#[tokio::test]
async fn a_hub_without_the_route_is_called_too_old_in_words() {
    let w = mesh_world("mesh-old", MeshHub { old: true, ..Default::default() }, Duration::ZERO).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = meshcombine_make_in(&state, "m", "M", "", &mesh_cut()).await.expect_err("old hub");
    assert_eq!(e, TOO_OLD);
}

#[tokio::test]
async fn a_job_is_given_longer_than_an_ordinary_call_and_a_stopped_wait_says_the_hub_may_still_finish() {
    let w = mesh_world("mesh-patient", MeshHub::default(), Duration::from_millis(700)).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await.with_model_wait(Duration::from_secs(5));
    meshcombine_make_in(&state, "m", "M", "", &mesh_cut()).await.expect("waited for the answer");
    let w = mesh_world("mesh-impatient", MeshHub::default(), Duration::from_millis(900)).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await.with_model_wait(Duration::from_millis(100));
    let e = meshcombine_make_in(&state, "m", "M", "", &mesh_cut()).await.expect_err("gave up waiting");
    // The relay path words a timeout itself ("It may still have gone through, so check before trying again"); either way it
    // must not claim nothing happened.
    assert!(e == NO_ANSWER || (e.contains("may still") && e.contains("before trying again")), "{e}");
    assert!(!e.to_lowercase().contains("nothing was"), "the app does not know that: {e}");
}
