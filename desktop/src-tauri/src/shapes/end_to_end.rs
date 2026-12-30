// "Start from a basic shape", end to end through the real command bodies, a real (fake) hub and the real client. Included from
// `lib.rs`'s test module so it can use its fixtures (`paired_state`, `World`).
//
// WHAT THESE PIN: the exact requests; that a preview is a READ and the hub is asked to write nothing until Build it; that Rust, not
// the window, moves numbers into range before anything is sent; and that a hub that refuses is quoted, not paraphrased.

use crate::shapes::{self, Edit, Next, PreviewView, Values};

macro_rules! sj { ($($t:tt)*) => { serde_json::json!($($t)*) }; }

const SHAPES_WIRE: &str = include_str!("../../tests/fixtures/shapes_wire.json");

fn shapes_wire() -> serde_json::Value {
    serde_json::from_str(SHAPES_WIRE).unwrap()
}

#[derive(Clone, Default)]
struct ShapesHub {
    /// `GET /v1/cad/shapes` is a route this hub does not have.
    old: bool,
    /// `POST /v1/cad/designs` is refused the way the hub refuses a bad part.
    create_refused: bool,
    /// A box 200 mm wide or more is refused by the preview, as the hub refuses a combination only it can judge.
    refuse_wide_boxes: bool,
    /// The preview route does not exist (a hub that predates it).
    no_preview: bool,
    /// The hub's library has changed since a copy was kept: a new `version` and the box renamed.
    newer: bool,
}

fn shapes_handler(cfg: ShapesHub) -> relay::fake::Handler {
    use base64::Engine as _;
    let mut w = shapes_wire();
    if cfg.newer {
        w["catalogue"]["version"] = sj!("a-newer-library");
        for sh in w["catalogue"]["shapes"].as_array_mut().unwrap() {
            if sh["id"] == "box" {
                sh["name"] = sj!("Renamed box");
            }
        }
    }
    Arc::new(move |method, path, q, body| match (method, path) {
        ("GET", "/v1/cad/shapes") if cfg.old => (404, sj!("404: Not Found")),
        ("GET", "/v1/cad/shapes") => (200, w["catalogue"].clone()),
        ("GET", "/v1/cad/shapes/thumbnails") => {
            // The hub's real shape: a version, what is pending, and a page of {id, stl}. Every named shape gets a mesh.
            let ids: Vec<&str> = q["ids"].as_str().unwrap_or("").split(',').filter(|s| !s.is_empty()).collect();
            let stl = base64::engine::general_purpose::STANDARD.encode(shapes::stl::cuboid([0.0; 3], [10.0, 10.0, 10.0]));
            (200, sj!({"version": w["catalogue"]["version"], "pending": 0, "failed": [], "more": [],
                       "thumbs": ids.iter().map(|id| sj!({"id": id, "stl": stl})).collect::<Vec<_>>()}))
        }
        ("POST", "/v1/cad/preview") if cfg.no_preview => (404, sj!("404: Not Found")),
        ("POST", "/v1/cad/preview") => {
            if cfg.refuse_wide_boxes && body["kind"] == "box" && body["params"]["width"].as_f64().unwrap_or(0.0) >= 200.0 {
                return (w["refused_gear"]["status"].as_u64().unwrap() as u16, w["refused_gear"]["body"].clone());
            }
            let stl = w["preview_box_50_20_10"]["stl_b64"].clone();
            (200, sj!({"content_type": "model/stl", "data_b64": stl}))
        }
        ("POST", "/v1/cad/designs") if cfg.create_refused => (w["create_refused"]["status"].as_u64().unwrap() as u16, w["create_refused"]["body"].clone()),
        ("POST", "/v1/cad/designs") => (201, w["created_box"]["body"].clone()),
        _ => (404, sj!({"reason": "no such route", "fix": ""})),
    })
}

async fn shapes_world(name: &str, cfg: ShapesHub) -> World {
    shapes_world_slow(name, cfg, Duration::ZERO).await
}

/// A hub that holds every answer for `delay`: the window in which a computer can be re-paired with the answer still on its way.
async fn shapes_world_slow(name: &str, cfg: ShapesHub, delay: Duration) -> World {
    let relay = FakeRelay::start().await;
    let hub = FakeHub::start(&relay.url, HubBehaviour { answer_pairs: true, delay, handler: shapes_handler(cfg) }).await;
    relay.register_code(CODE, &hub.deeplink(&relay.url, &hub.secret));
    let root = scratch(name);
    World { relay, hub, tokens: root.join("no-hub-here").join("tokens.json"), app_dir: root.join("app") }
}

async fn shapes_state(w: &World, name: &str) -> AppState {
    paired_state(w, "http://127.0.0.1:1").await.with_shapes_dir(scratch(&format!("{name}-recent")))
}

/// Everything the hub saw. THE ROUTE TABLE: the four routes of `shapes::ROUTES`, and never a printer, a start, a queue, a slice,
/// the assistant, the other model routes or the step workbench's.
fn shapes_traffic(w: &World) -> Vec<(String, String, serde_json::Value, serde_json::Value)> {
    let log = w.hub.log.lock().unwrap();
    let out: Vec<_> = log.ran.iter().map(|(_, m, p, q, b)| (m.clone(), p.clone(), q.clone(), b.clone())).collect();
    for (m, p, _, _) in &out {
        assert!(
            shapes::ROUTES.iter().any(|(rm, rp, _)| rm == m && rp == p),
            "start-from-a-shape sent {m} {p}, which is not in its route table"
        );
        for never in ["/start", "/pause", "/cancel", "/stop", "/v1/ask", "/v1/printers", "/v1/queue", "/v1/slicer", "/v1/cad/mesh", "/v1/cad/model", "/v1/fuse", "/revisions", "/v1/library"] {
            assert!(!p.contains(never), "start-from-a-shape reached {p}");
        }
    }
    out
}

fn shapes_sent(w: &World, method: &str, path: &str) -> Vec<serde_json::Value> {
    shapes_traffic(w).into_iter().filter(|(m, p, _, _)| m == method && p == path).map(|(_, _, q, b)| if method == "GET" { q } else { b }).collect()
}

/// Open the library and fail with what the hub said if it did not open, rather than three steps later on an unwrap.
async fn load_ok(state: &AppState) {
    let v = shapes_load_in(state, None, &[]).await;
    assert!(matches!(v, shapes::LoadView::Ready { .. }), "the library did not open: {v:?}");
}

fn box_values(state: &AppState, width: f64) -> Values {
    let v = shapes_open_in(state, "box").unwrap().values;
    shapes_edit_in(state, "box", &v, &Edit::Number { name: "width".into(), value: width }).unwrap().values
}

#[tokio::test]
async fn opening_the_library_reads_it_once_and_browsing_editing_and_resetting_send_nothing() {
    let w = shapes_world("shapes-open", ShapesHub::default()).await;
    let state = shapes_state(&w, "shapes-open").await;
    match shapes_load_in(&state, None, &[]).await {
        shapes::LoadView::Ready { total, .. } => assert_eq!(total, 89),
        other => panic!("{other:?}"),
    }
    assert_eq!(shapes_traffic(&w).len(), 1);
    assert_eq!((shapes_traffic(&w)[0].0.as_str(), shapes_traffic(&w)[0].1.as_str()), ("GET", "/v1/cad/shapes"));

    let found = shapes_browse_in(&state, "gear", None).unwrap();
    assert!(found.searching && !found.sections[0].tiles.is_empty());
    let v = shapes_open_in(&state, "box").unwrap();
    let v = shapes_edit_in(&state, "box", &v.values, &Edit::Number { name: "width".into(), value: 90.0 }).unwrap();
    assert!(!v.all_default);
    let v = shapes_edit_in(&state, "box", &v.values, &Edit::ResetAll).unwrap();
    assert!(v.all_default);
    assert_eq!(shapes_traffic(&w).len(), 1, "searching, opening, dragging and Reset ask the hub nothing");
}

#[tokio::test]
async fn a_preview_is_a_read_the_same_settings_twice_ask_once_and_nothing_is_written_until_build_it() {
    let w = shapes_world("shapes-preview", ShapesHub::default()).await;
    let state = shapes_state(&w, "shapes-preview").await;
    load_ok(&state).await;

    let defaults = box_values(&state, 40.0);
    let wide = box_values(&state, 50.0);
    let first = shapes_preview_in(&state, "box", &defaults, None).await.unwrap();
    let PreviewView::Ready { model, reframe, remembered, key, .. } = &first else { panic!("{first:?}") };
    assert!(*reframe && !*remembered, "the first view of a screen frames the camera and asks the hub");
    assert_eq!(model.size_text, "50 \u{00D7} 20 \u{00D7} 10 mm", "measured from the mesh that arrived");
    assert!(key.contains("\"kind\":\"box\""));
    let radius = model.frame.camera.scene_radius;

    shapes_preview_in(&state, "box", &wide, Some(radius)).await.unwrap();
    // dragging back to a size already seen is instant and asks nothing
    let back = shapes_preview_in(&state, "box", &defaults, Some(radius)).await.unwrap();
    assert!(matches!(back, PreviewView::Ready { remembered: true, .. }));

    let previews = shapes_sent(&w, "POST", "/v1/cad/preview");
    assert_eq!(previews.len(), 2, "three looks, two requests: {previews:?}");
    assert_eq!(previews[0], sj!({"kind": "box", "params": {"width": 40, "depth": 30, "height": 20, "corner_radius": 0, "edge_round": 0}}));
    assert_eq!(previews[1]["params"]["width"], sj!(50));
    assert!(shapes_sent(&w, "POST", "/v1/cad/designs").is_empty(), "NOTHING IS SAVED BY LOOKING");

    // Build it is the first and only write
    let built = shapes_build_in(&state, "box", &wide, "  My box ").await.expect("built");
    assert_eq!((built.name.as_str(), built.design.as_str()), ("Box", "box-945ce7"));
    assert_eq!(built.size_text.as_deref(), Some("40 \u{00D7} 30 \u{00D7} 20 mm"));
    let designs = shapes_sent(&w, "POST", "/v1/cad/designs");
    assert_eq!(designs.len(), 1);
    assert_eq!(
        designs[0],
        sj!({
            "part": {"schema": 1, "name": "My box", "description": "Made in PrinterPilot from the box shape.",
                     "ops": [{"id": "body", "op": "shape", "kind": "box",
                              "params": {"width": 50, "depth": 30, "height": 20, "corner_radius": 0, "edge_round": 0}}]},
            "intent": "Started from the box shape."
        })
    );
    shapes_traffic(&w); // every route was in the table
}

#[tokio::test]
async fn a_number_outside_its_range_is_moved_in_rust_before_anything_is_sent() {
    let w = shapes_world("shapes-range", ShapesHub::default()).await;
    let state = shapes_state(&w, "shapes-range").await;
    load_ok(&state).await;
    let v = shapes_open_in(&state, "box").unwrap().values;
    let edited = shapes_edit_in(&state, "box", &v, &Edit::Typed { name: "width".into(), text: "5000".into() }).unwrap();
    assert_eq!(edited.note.as_ref().unwrap().text, "Limited to 300 mm: the range is 2 to 300 mm.");
    // even a window that sends a wild value straight at the preview or at Build it cannot get it past Rust
    let mut wild = edited.values.clone();
    wild.insert("width".into(), sj!(99999));
    wild.insert("height".into(), sj!("tall"));
    shapes_preview_in(&state, "box", &wild, None).await.unwrap();
    shapes_build_in(&state, "box", &wild, "Wild").await.unwrap();
    let p = &shapes_sent(&w, "POST", "/v1/cad/preview")[0];
    assert_eq!((p["params"]["width"].clone(), p["params"]["height"].clone()), (sj!(300), sj!(20)));
    let d = &shapes_sent(&w, "POST", "/v1/cad/designs")[0];
    assert_eq!(d["part"]["ops"][0]["params"]["width"], sj!(300));
}

#[tokio::test]
async fn a_combination_the_hub_refuses_is_its_own_sentence_and_turns_build_it_off() {
    let w = shapes_world("shapes-refused", ShapesHub { refuse_wide_boxes: true, ..Default::default() }).await;
    let state = shapes_state(&w, "shapes-refused").await;
    load_ok(&state).await;
    let wide = box_values(&state, 250.0);
    let said = shapes_preview_in(&state, "box", &wide, None).await.unwrap();
    let reason = shapes_wire()["refused_gear"]["body"]["reason"].as_str().unwrap().to_string();
    let PreviewView::Refused { message } = said else { panic!("{said:?}") };
    assert_eq!(message, reason, "the hub's words, unchanged");
    let bar = shapes_build_bar_in(&state, "box", &wide, "Box", Some(&message), false).unwrap();
    assert!(!bar.can_build && bar.show_reason && bar.reason.as_deref() == Some(reason.as_str()));
    // back to a size the hub accepts: Build it is lit again
    let ok = shapes_preview_in(&state, "box", &box_values(&state, 60.0), None).await.unwrap();
    assert!(matches!(ok, PreviewView::Ready { .. }));
    assert!(shapes_build_bar_in(&state, "box", &box_values(&state, 60.0), "Box", None, false).unwrap().can_build);
    assert!(shapes_sent(&w, "POST", "/v1/cad/designs").is_empty());
}

#[tokio::test]
async fn a_hub_without_the_preview_route_is_failed_in_words_not_refused() {
    let w = shapes_world("shapes-nopreview", ShapesHub { no_preview: true, ..Default::default() }).await;
    let state = shapes_state(&w, "shapes-nopreview").await;
    load_ok(&state).await;
    let v = shapes_preview_in(&state, "box", &box_values(&state, 40.0), None).await.unwrap();
    assert_eq!(v, PreviewView::Failed { message: shapes::ENGINE_REFUSED.to_string() });
}

#[tokio::test]
async fn a_missing_name_or_a_crossing_drawing_sends_no_build_at_all() {
    let w = shapes_world("shapes-nobuild", ShapesHub::default()).await;
    let state = shapes_state(&w, "shapes-nobuild").await;
    load_ok(&state).await;
    let v = shapes_open_in(&state, "box").unwrap().values;
    assert_eq!(shapes_build_in(&state, "box", &v, "   ").await.unwrap_err(), "Give it a name.");
    let d = shapes_open_in(&state, "draw_outline").unwrap().values;
    let bow = shapes_edit_in(&state, "draw_outline", &d, &Edit::Points { name: "outline".into(), points: vec![[-20.0, -20.0], [20.0, 20.0], [20.0, -20.0], [-20.0, 20.0]] }).unwrap();
    assert!(bow.sketch_problem.is_some());
    assert!(shapes_build_in(&state, "draw_outline", &bow.values, "Bow").await.unwrap_err().contains("crosses the line"));
    assert_eq!(shapes_build_in(&state, "no_such_shape", &v, "x").await.unwrap_err(), shapes::NO_SUCH_SHAPE);
    assert_eq!(shapes_traffic(&w).len(), 1, "only the library was read: {:?}", shapes_traffic(&w).len());
}

#[tokio::test]
async fn the_hub_refusing_a_build_is_quoted_and_the_shape_is_not_remembered() {
    let w = shapes_world("shapes-createfail", ShapesHub { create_refused: true, ..Default::default() }).await;
    let state = shapes_state(&w, "shapes-createfail").await;
    load_ok(&state).await;
    let e = shapes_build_in(&state, "box", &box_values(&state, 40.0), "Box").await.unwrap_err();
    let b = &shapes_wire()["create_refused"]["body"];
    assert_eq!(e, format!("{} {}", b["reason"].as_str().unwrap(), b["fix"].as_str().unwrap()));
    assert!(shapes::recent_ids(state.shapes_dir.as_deref()).is_empty());
}

#[tokio::test]
async fn a_built_shape_is_the_first_under_recently_used_next_time() {
    let w = shapes_world("shapes-recent", ShapesHub::default()).await;
    let state = shapes_state(&w, "shapes-recent").await;
    load_ok(&state).await;
    shapes_build_in(&state, "box", &box_values(&state, 40.0), "Box").await.unwrap();
    let b = shapes_browse_in(&state, "", None).unwrap();
    assert_eq!(b.sections[0].title, "Recently used");
    assert_eq!(b.sections[0].tiles[0].id, "box");
}

#[tokio::test]
async fn a_hub_without_the_shape_library_is_called_out_of_date_in_words() {
    let w = shapes_world("shapes-old", ShapesHub { old: true, ..Default::default() }).await;
    let state = shapes_state(&w, "shapes-old").await;
    assert_eq!(shapes_load_in(&state, None, &[]).await, shapes::LoadView::OutOfDate { title: shapes::OUT_OF_DATE_TITLE, message: shapes::OUT_OF_DATE });
    assert_eq!(shapes_browse_in(&state, "", None).unwrap_err(), shapes::NOT_LOADED);
}

#[tokio::test]
async fn pictures_come_in_pages_of_twenty_four_and_a_second_opening_asks_for_none_the_window_has() {
    let w = shapes_world("shapes-pictures", ShapesHub::default()).await;
    let state = shapes_state(&w, "shapes-pictures").await;
    let shapes::LoadView::Ready { version, .. } = shapes_load_in(&state, None, &[]).await else { panic!() };
    let mut have: Vec<String> = Vec::new();
    for _ in 0..10 {
        let page = shapes_pictures_in(&state).await;
        have.extend(page.pictures.iter().map(|p| p.id.clone()));
        if page.next == Next::Stop {
            break;
        }
        assert_eq!(page.next, Next::Again { wait_ms: 0 }, "pages follow each other at once while pictures arrive");
    }
    assert_eq!(have.len(), 89);
    let asks = shapes_sent(&w, "GET", "/v1/cad/shapes/thumbnails");
    assert_eq!(asks.len(), 4, "89 shapes at 24 a page");
    assert_eq!(asks[0]["ids"].as_str().unwrap().split(',').count(), 24);
    assert_eq!(asks[3]["ids"].as_str().unwrap().split(',').count(), 17);
    // the window keeps its pictures; opening again does not fetch them
    shapes_load_in(&state, Some(&version), &have).await;
    let page = shapes_pictures_in(&state).await;
    assert!(page.pictures.is_empty());
    assert_eq!(page.next, Next::Stop);
    assert_eq!(shapes_sent(&w, "GET", "/v1/cad/shapes/thumbnails").len(), 4, "nothing more was asked for");
}

#[tokio::test]
async fn the_sketch_pad_asks_the_hub_nothing_and_a_drawn_outline_is_what_build_it_sends() {
    let w = shapes_world("shapes-sketch", ShapesHub::default()).await;
    let state = shapes_state(&w, "shapes-sketch").await;
    load_ok(&state).await;
    let open = shapes_open_in(&state, "draw_outline").unwrap();
    let pts = vec![[0.0, 0.0], [30.0, 0.0], [30.0, 30.0]];
    let pad = shapes_sketch_in(&state, "draw_outline", "outline", pts.clone(), 5.0, &shapes::sketch::Action::Add { x: 1.0, y: 29.0, tolerance: 1.0 }).unwrap();
    assert_eq!(pad.points.len(), 4);
    assert!(pad.can_finish);
    assert!(shapes_sketch_in(&state, "draw_outline", "height", pts, 5.0, &shapes::sketch::Action::View).is_err(), "only a drawing setting has a pad");
    let v = shapes_edit_in(&state, "draw_outline", &open.values, &Edit::Points { name: "outline".into(), points: pad.points.clone() }).unwrap();
    assert!(v.sketch_problem.is_none());
    shapes_build_in(&state, "draw_outline", &v.values, "Wedge").await.unwrap();
    let d = &shapes_sent(&w, "POST", "/v1/cad/designs")[0];
    assert_eq!(d["part"]["ops"][0]["kind"], "draw_outline");
    assert_eq!(d["part"]["ops"][0]["params"]["outline"], sj!([[0, 0], [30, 0], [30, 30], [0, 30]]));
    assert_eq!(shapes_traffic(&w).len(), 2, "the library, and the one build");
}

// ---------------------------------------------------------------- the library is kept on this computer (the phone's ShapeLibrary cache)

/// A state that has never been paired and whose hub address answers nobody, with its shape copy in `dir`: this computer with the
/// hub off, or the Mac away.
fn offline_state(dir: &std::path::Path) -> AppState {
    AppState::with_base("http://127.0.0.1:1".into()).with_shapes_dir(dir.to_path_buf())
}

/// This computer on a later launch, paired to the SAME Mac as `paired` but with the relay out of reach: the Mac is away.
fn away_same_hub(paired: &AppState, dir: &std::path::Path) -> AppState {
    let state = AppState::with_base("http://127.0.0.1:1".into()).with_relay_timing(fast()).with_shapes_dir(dir.to_path_buf());
    let link = paired.relay.lock().unwrap().clone().expect("a relay-paired state");
    let mut hub = link.hub.clone();
    hub.relay_url = "http://127.0.0.1:1".into();
    *state.relay.lock().unwrap() = Some(Arc::new(RelayLink { identity: link.identity.clone(), hub }));
    state
}

/// The fake worlds each mint their own hub, so two states in two worlds are two Macs. When a test means "the same Mac, reached
/// again", it says so by moving the kept copy to the later state's id.
fn same_mac_as(dir: &std::path::Path, later: &AppState) {
    let mut v: serde_json::Value = serde_json::from_slice(&std::fs::read(copy_path(dir)).unwrap()).unwrap();
    v["hub"] = sj!(later.hub_scope());
    std::fs::write(copy_path(dir), serde_json::to_vec(&v).unwrap()).unwrap();
}

fn copy_path(dir: &std::path::Path) -> std::path::PathBuf {
    dir.join("shape_library.json")
}

#[tokio::test]
async fn the_picker_opens_offline_from_the_copy_in_under_a_tenth_of_a_second_and_asks_the_hub_nothing() {
    let w = shapes_world("shapes-copy-offline", ShapesHub::default()).await;
    let dir = scratch("shapes-copy-offline-dir");
    let first = paired_state(&w, "http://127.0.0.1:1").await.with_shapes_dir(dir.clone());
    let scope = first.hub_scope();
    // the first ever opening has no copy, so it asks the hub, and keeps what it is told
    assert!(matches!(shapes_load_in(&first, None, &[]).await, shapes::LoadView::Ready { from_copy: false, .. }));
    assert_eq!(shapes_traffic(&w).len(), 1);
    assert!(copy_path(&dir).exists(), "the library is written to the app's own folder");

    // the next launch: a fresh state, the hub unreachable
    let later = away_same_hub(&first, &dir);
    let t = std::time::Instant::now();
    let v = shapes_load_in(&later, None, &[]).await;
    assert!(t.elapsed() < std::time::Duration::from_millis(100), "a tap is answered in under 100 ms: {:?}", t.elapsed());
    match v {
        shapes::LoadView::Ready { total, from_copy, search_placeholder, .. } => {
            assert_eq!(total, 89);
            assert!(from_copy, "it says it came from the copy, so the window refreshes in the background");
            assert_eq!(search_placeholder, "Search 89 shapes");
        }
        other => panic!("{other:?}"),
    }
    let found = shapes_browse_in(&later, "gear", None).unwrap();
    assert!(found.searching && !found.sections[0].tiles.is_empty(), "browsing and searching work from the copy");
    assert!(shapes_open_in(&later, "box").is_ok(), "and so does opening a shape");
    assert_eq!(shapes_traffic(&w).len(), 1, "opening from the copy sent the hub nothing");

    // the background refresh with the hub away leaves the copy alone and says nothing is different
    assert_eq!(shapes_refresh_in(&later, None, &[]).await, shapes::RefreshView { changed: false, load: None });
    assert!(shapes_browse_in(&later, "", None).is_ok());
}

#[tokio::test]
async fn a_refresh_that_finds_a_different_library_replaces_the_copy_and_the_one_on_screen() {
    let old = shapes_world("shapes-copy-old", ShapesHub::default()).await;
    let dir = scratch("shapes-copy-replace-dir");
    let first = paired_state(&old, "http://127.0.0.1:1").await.with_shapes_dir(dir.clone());
    let shapes::LoadView::Ready { version: v1, .. } = shapes_load_in(&first, None, &[]).await else { panic!() };

    let newer = shapes_world("shapes-copy-newer", ShapesHub { newer: true, ..Default::default() }).await;
    let state = paired_state(&newer, "http://127.0.0.1:1").await.with_shapes_dir(dir.clone());
    same_mac_as(&dir, &state);
    let scope = state.hub_scope();
    // opening shows the OLD library at once and sends nothing
    assert!(matches!(shapes_load_in(&state, None, &[]).await, shapes::LoadView::Ready { ref version, from_copy: true, .. } if *version == v1));
    assert!(shapes_traffic(&newer).is_empty(), "opening did not wait on the hub");
    let box_name = |s: &AppState| shapes_browse_in(s, "box", None).unwrap().sections[0].tiles.iter().find(|t| t.id == "box").unwrap().name.clone();
    assert_ne!(box_name(&state), "Renamed box");

    let r = shapes_refresh_in(&state, None, &[]).await;
    assert!(r.changed, "{r:?}");
    assert!(matches!(&r.load, Some(shapes::LoadView::Ready { version, from_copy: false, .. }) if version == "a-newer-library"));
    assert_eq!(box_name(&state), "Renamed box", "the screen now has the hub's library");
    assert_eq!(shapes::read_copy(Some(&dir), &scope).unwrap().version, "a-newer-library", "and so does the file on disk");
    // the next launch, offline, opens the NEW one
    let after = away_same_hub(&state, &dir);
    assert!(matches!(shapes_load_in(&after, None, &[]).await, shapes::LoadView::Ready { ref version, .. } if version == "a-newer-library"));

    // a refresh that finds the same library changes nothing
    assert_eq!(shapes_refresh_in(&state, None, &[]).await, shapes::RefreshView { changed: false, load: None });
}

#[tokio::test]
async fn a_copy_that_cannot_be_read_is_no_copy_the_library_is_fetched_and_the_copy_mended() {
    for (what, bytes) in [
        ("garbage", b"\x00\x01 not json".to_vec()),
        ("cut short", b"{\"format\":1,\"catalogue\":{\"version\":\"x\",\"shap".to_vec()),
        // a whole, readable library written by some other build: only the format number says not to trust it
        ("another format", serde_json::to_vec(&sj!({"format": 99, "catalogue": shapes_wire()["catalogue"].clone()})).unwrap()),
        ("no shapes in it", br#"{"format":1,"catalogue":{"version":"x","categories":[],"shapes":[]}}"#.to_vec()),
        ("empty", Vec::new()),
    ] {
        let w = shapes_world("shapes-copy-corrupt", ShapesHub::default()).await;
        let dir = scratch("shapes-copy-corrupt-dir");
        std::fs::write(copy_path(&dir), &bytes).unwrap();
        let state = paired_state(&w, "http://127.0.0.1:1").await.with_shapes_dir(dir.clone());
        let scope = state.hub_scope();
        match shapes_load_in(&state, None, &[]).await {
            shapes::LoadView::Ready { total, from_copy, .. } => assert!((total, from_copy) == (89, false), "{what}: fetched from the hub"),
            other => panic!("{what}: {other:?}"),
        }
        assert_eq!(shapes_traffic(&w).len(), 1, "{what}: it asked the hub");
        assert_eq!(shapes::read_copy(Some(&dir), &scope).map(|c| c.shapes.len()), Some(89), "{what}: the copy is good again");
    }
}

#[tokio::test]
async fn no_copy_and_no_hub_is_one_plain_sentence_never_a_blank_picker() {
    let dir = scratch("shapes-copy-none-dir");
    let state = offline_state(&dir);
    match shapes_load_in(&state, None, &[]).await {
        shapes::LoadView::Failed { title, message } => {
            assert_eq!(title, "Can't load the shapes");
            assert!(message.ends_with('.') && message.len() > 20, "a sentence: {message:?}");
            assert!(!message.contains("os error") && !message.contains("Error {") && !message.contains("127.0.0.1"), "plain English: {message:?}");
        }
        other => panic!("{other:?}"),
    }
    assert!(!copy_path(&dir).exists(), "nothing was kept for a library that never arrived");
    assert_eq!(shapes_browse_in(&state, "", None).unwrap_err(), shapes::NOT_LOADED);
}

#[tokio::test]
async fn an_old_hub_does_not_throw_away_the_copy_this_computer_holds() {
    let dir = scratch("shapes-copy-oldhub-dir");
    let w = shapes_world("shapes-copy-oldhub-1", ShapesHub::default()).await;
    shapes_load_in(&paired_state(&w, "http://127.0.0.1:1").await.with_shapes_dir(dir.clone()), None, &[]).await;
    let old = shapes_world("shapes-copy-oldhub-2", ShapesHub { old: true, ..Default::default() }).await;
    let state = paired_state(&old, "http://127.0.0.1:1").await.with_shapes_dir(dir.clone());
    same_mac_as(&dir, &state);
    let scope = state.hub_scope();
    assert!(matches!(shapes_load_in(&state, None, &[]).await, shapes::LoadView::Ready { from_copy: true, .. }));
    assert_eq!(shapes_refresh_in(&state, None, &[]).await, shapes::RefreshView { changed: false, load: None });
    assert_eq!(shapes::read_copy(Some(&dir), &scope).map(|c| c.shapes.len()), Some(89), "the copy survives a hub that has no library");
}

// ---------------------------------------------------------------- the copy belongs to ONE hub

#[tokio::test]
async fn a_copy_kept_for_another_hub_reads_as_no_copy_and_the_library_is_fetched_fresh() {
    let wa = shapes_world("shapes-scope-read-a", ShapesHub::default()).await;
    let wb = shapes_world("shapes-scope-read-b", ShapesHub::default()).await;
    let dir = scratch("shapes-scope-read-dir");
    let a = paired_state(&wa, "http://127.0.0.1:1").await.with_shapes_dir(dir.clone());
    let b = paired_state(&wb, "http://127.0.0.1:1").await.with_shapes_dir(dir.clone());
    assert_ne!(a.hub_scope(), b.hub_scope(), "two worlds are two Macs");
    shapes_load_in(&a, None, &[]).await;
    assert!(shapes::read_copy(Some(&dir), &a.hub_scope()).is_some());
    assert!(shapes::read_copy(Some(&dir), &b.hub_scope()).is_none(), "another hub's id is no copy");
    assert!(shapes::read_copy(Some(&dir), "relay:someone-else").is_none());
    // a file from before copies carried an id is no copy either
    let mut v: serde_json::Value = serde_json::from_slice(&std::fs::read(copy_path(&dir)).unwrap()).unwrap();
    v.as_object_mut().unwrap().remove("hub");
    std::fs::write(copy_path(&dir), serde_json::to_vec(&v).unwrap()).unwrap();
    assert!(shapes::read_copy(Some(&dir), &a.hub_scope()).is_none(), "no id, no copy");

    // this computer, now paired to the other Mac, opens the picker: it asks THAT hub and writes a copy of its own
    assert!(matches!(shapes_load_in(&b, None, &[]).await, shapes::LoadView::Ready { from_copy: false, .. }));
    assert_eq!(shapes_traffic(&wb).len(), 1, "the other hub was asked");
    assert!(shapes::read_copy(Some(&dir), &b.hub_scope()).is_some() && shapes::read_copy(Some(&dir), &a.hub_scope()).is_none());
}

#[tokio::test]
async fn pairing_with_a_different_hub_drops_the_old_library_from_the_screen_and_the_disk() {
    let one = shapes_world("shapes-scope-pair-1", ShapesHub::default()).await;
    let dir = scratch("shapes-scope-pair-dir");
    let state = AppState::with_base("http://127.0.0.1:1".into()).with_relay_timing(fast()).with_shapes_dir(dir.clone());
    pair_with_code_in(&state, CODE, &one.relay.url, &one.app_dir, Default::default()).await.unwrap();
    load_ok(&state).await;
    assert!(copy_path(&dir).exists());
    assert!(shapes_browse_in(&state, "", None).is_ok());

    let two = shapes_world("shapes-scope-pair-2", ShapesHub::default()).await;
    pair_with_code_in(&state, CODE, &two.relay.url, &two.app_dir, Default::default()).await.unwrap();
    assert!(!copy_path(&dir).exists(), "the old hub's file is gone");
    assert_eq!(shapes_browse_in(&state, "", None).unwrap_err(), shapes::NOT_LOADED, "and the old library is not on the screen");
    // opening now asks the NEW hub
    assert!(matches!(shapes_load_in(&state, None, &[]).await, shapes::LoadView::Ready { from_copy: false, .. }));
    assert_eq!(shapes_traffic(&two).len(), 1);
}

#[tokio::test]
async fn forgetting_the_hub_removes_the_kept_library() {
    let w = shapes_world("shapes-scope-forget", ShapesHub::default()).await;
    let dir = scratch("shapes-scope-forget-dir");
    let state = paired_state(&w, "http://127.0.0.1:1").await.with_shapes_dir(dir.clone());
    load_ok(&state).await;
    assert!(copy_path(&dir).exists());
    connection_forget_in(&state, Some(w.tokens.clone()), Some(w.app_dir.clone())).expect("forgotten");
    assert!(!copy_path(&dir).exists(), "the file is gone");
    assert_eq!(shapes_browse_in(&state, "", None).unwrap_err(), shapes::NOT_LOADED, "and so is the library in memory");
}

// ---------------------------------------------------------------- a re-pair while the hub's answer is on its way

#[tokio::test]
async fn a_refresh_answered_after_a_re_pair_writes_and_shows_nothing_of_the_old_hub() {
    let a = shapes_world_slow("shapes-race-a", ShapesHub { newer: true, ..Default::default() }, Duration::from_millis(900)).await;
    let b = shapes_world("shapes-race-b", ShapesHub::default()).await;
    let dir = scratch("shapes-race-refresh-dir");
    let state = AppState::with_base("http://127.0.0.1:1".into()).with_shapes_dir(dir.clone());
    pair_with_code_in(&state, CODE, &a.relay.url, &a.app_dir, Default::default()).await.unwrap();
    let a_scope = state.hub_scope();

    let refresh = shapes_refresh_in(&state, None, &[]);
    let repair = async {
        tokio::time::sleep(Duration::from_millis(250)).await; // A's answer is still being held
        pair_with_code_in(&state, CODE, &b.relay.url, &b.app_dir, Default::default()).await.unwrap();
    };
    let (r, _) = tokio::join!(refresh, repair);

    assert_ne!(state.hub_scope(), a_scope, "the computer is now paired to B");
    assert_eq!(r, shapes::RefreshView { changed: false, load: None }, "the old hub's answer was thrown away");
    assert!(!copy_path(&dir).exists(), "nothing of A's library on disk: {:?}", std::fs::read_to_string(copy_path(&dir)).map(|t| t.len()));
    assert!(state.shapes.lock().unwrap().catalogue.is_none(), "nothing of A's library on the screen");
    assert!(shapes::read_copy(Some(&dir), &state.hub_scope()).is_none(), "and no file stamped with B's id");
    // B's own library then arrives as usual
    assert!(matches!(shapes_load_in(&state, None, &[]).await, shapes::LoadView::Ready { from_copy: false, .. }));
    let box_name = shapes_browse_in(&state, "box", None).unwrap().sections[0].tiles.iter().find(|t| t.id == "box").unwrap().name.clone();
    assert_ne!(box_name, "Renamed box", "B's library, not A's");
}

#[tokio::test]
async fn an_opening_answered_after_a_re_pair_writes_and_shows_nothing_of_the_old_hub() {
    let a = shapes_world_slow("shapes-race-load-a", ShapesHub { newer: true, ..Default::default() }, Duration::from_millis(900)).await;
    let b = shapes_world("shapes-race-load-b", ShapesHub::default()).await;
    let dir = scratch("shapes-race-load-dir");
    let state = AppState::with_base("http://127.0.0.1:1".into()).with_shapes_dir(dir.clone());
    pair_with_code_in(&state, CODE, &a.relay.url, &a.app_dir, Default::default()).await.unwrap();

    let load = shapes_load_in(&state, None, &[]); // no copy, so it asks A
    let repair = async {
        tokio::time::sleep(Duration::from_millis(250)).await;
        pair_with_code_in(&state, CODE, &b.relay.url, &b.app_dir, Default::default()).await.unwrap();
    };
    let (v, _) = tokio::join!(load, repair);

    match v {
        shapes::LoadView::Failed { message, .. } => assert_eq!(message, shapes::CONNECTION_CHANGED),
        other => panic!("the old hub's library was shown: {other:?}"),
    }
    assert!(!copy_path(&dir).exists());
    assert!(state.shapes.lock().unwrap().catalogue.is_none());
}
