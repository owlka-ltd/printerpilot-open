// The 3D viewer and the layer preview, end to end through a real (fake) hub, the real relay transport and the real
// client. Included from `lib.rs`'s test module so it can use its fixtures (`world_with`, `paired_state`, `ran`). No real
// printer, no live hub. The hub's answers are its own recorded replies (`tests/fixtures/`).

const VIEWER_MODEL_WIRE: &str = include_str!("../../tests/fixtures/model_preview_wire.json");
const VIEWER_SUMMARY_WIRE: &str = include_str!("../../tests/fixtures/toolpaths_summary.json");
const VIEWER_WINDOW_WIRE: &str = include_str!("../../tests/fixtures/toolpaths_window_travel.json");
const VIEWER_WINDOW_ALL: &str = include_str!("../../tests/fixtures/toolpaths_window.json");

/// A hub with two printers (the U1 has a known bed, the SV08's is unknown), a Library, a queue, and the preview routes.
/// `window_fails_after` makes the window route refuse once a window starting past that layer is asked for.
fn viewer_handler(window_fails_after: Option<u64>) -> relay::fake::Handler {
    use serde_json::json;
    let model: serde_json::Value = serde_json::from_str(VIEWER_MODEL_WIRE).unwrap();
    let summary: serde_json::Value = serde_json::from_str(VIEWER_SUMMARY_WIRE).unwrap();
    let first: serde_json::Value = serde_json::from_str(VIEWER_WINDOW_WIRE).unwrap();
    let all: serde_json::Value = serde_json::from_str(VIEWER_WINDOW_ALL).unwrap();
    Arc::new(move |method, path, _query, body| match (method, path) {
        ("GET", "/v1/printers") => (
            200,
            json!([
                {"id": "u1", "name": "Snapmaker U1", "online": true, "state": "idle", "materials": [{}, {}, {}, {}]},
                {"id": "sv08", "name": "SV08 Max", "online": true, "state": "printing", "materials": [{}]}
            ]),
        ),
        ("GET", "/v1/printers/u1/bed") => (200, json!({"known": true, "width": 270.0, "depth": 270.0, "source": "catalogue"})),
        ("GET", "/v1/printers/sv08/bed") => (200, json!({"known": false, "width": null, "depth": null, "source": "unknown",
            "reason": "This printer's bed size isn't recorded yet, so the plate can't be drawn to scale."})),
        ("GET", "/v1/library") => (200, json!({"items": [{"id": "m1", "name": "Cube", "kind": "model", "path": "/lib/Cube.3mf"}]})),
        ("GET", "/v1/queue") => (200, json!({"entries": [{"id": "q1", "name": "Cube.gcode", "size_bytes": 10, "target_printer": "u1"}], "ready": []})),
        ("POST", "/v1/preview/model") => match body.get("path").and_then(|p| p.as_str()) {
            Some(p) if p.ends_with(".gcode") => (422, json!({"reason": "G-code is a list of printer moves, so there is no model in it to show.", "fix": "Open the original 3MF or STL to see the model."})),
            _ if body.get("adapt_job").is_some() => (404, json!({"reason": "The hub no longer keeps the model behind this prepared file.", "fix": "Open the original model from your Library to see it."})),
            _ => (200, model.clone()),
        },
        ("POST", "/v1/preview/toolpaths") => match body.get("from").and_then(|f| f.as_u64()) {
            None => (200, summary.clone()),
            Some(f) if window_fails_after.is_some_and(|n| f > n) => (503, json!({"reason": "The hub is busy reading another file.", "fix": "Try again in a minute."})),
            Some(1) if body.get("travel").is_some() => (200, first.clone()),
            Some(1) => (200, all.clone()),
            Some(_) => {
                // Layers 3 and 4 of the real window, as the second window.
                let mut w = all.clone();
                let rest: Vec<serde_json::Value> = w["layers"].as_array().unwrap()[2..].to_vec();
                w["layers"] = json!(rest);
                w["from"] = json!(3);
                (200, w)
            }
        },
        _ => (404, json!({"reason": "no such route", "fix": ""})),
    })
}

/// Every request the hub ran is in `viewer::ROUTES`, and every POST is a preview read.
fn viewer_reads_only(w: &World) {
    let seen = ran(w);
    assert!(!seen.is_empty(), "the hub saw nothing, so this proves nothing");
    for (m, p, _) in seen {
        let shape: Vec<&str> = p.split('/').collect();
        let listed = viewer::ROUTES.iter().any(|(rm, rp, _)| {
            let t: Vec<&str> = rp.split('/').collect();
            *rm == m && t.len() == shape.len() && t.iter().zip(&shape).all(|(a, b)| a.starts_with('{') || a == b)
        });
        assert!(listed, "the viewer reached {m} {p}, which is not in viewer::ROUTES");
    }
}

#[tokio::test]
async fn viewer_a_library_model_opens_on_the_chosen_printers_plate_and_only_reads() {
    let w = world_with("viewer-model", viewer_handler(None)).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let open = viewer::open_in(&state, &viewer::Source::Path { path: "/lib/Cube.3mf".into(), name: "Cube".into() }, None).await.expect("open");
    assert_eq!(open.first, "model");
    assert_eq!(open.tools.cad_model_id.as_deref(), Some("m1"));
    let target = open.model.unwrap();
    // No context, no memory, two printers: nothing is guessed.
    let v = viewer::model_in(&state, &target, None, None).await.expect("model");
    assert_eq!(v.parts.len(), 2);
    assert_eq!(v.stage.printer_id, None);
    assert_eq!(v.stage.bed_note.as_deref(), Some(viewer::CHOOSE_PRINTER));
    assert_eq!(v.printers.iter().map(|p| p.id.as_str()).collect::<Vec<_>>(), ["u1", "sv08"], "the four-slot U1 can print two colours");
    assert_eq!(v.printers[1].note.as_deref(), Some("This model uses 2 colours. The SV08 Max prints one."));
    // His last choice is used.
    let r = viewer::model_in(&state, &target, None, Some("u1".into())).await.unwrap();
    let plate = r.stage.plate.clone().expect("the U1's plate");
    assert_eq!(plate.sentence, "Bed 270 \u{00D7} 270 mm, from OrcaSlicer's profile for this printer.");
    assert!(r.stage.fit_sentence.is_none());
    // Switching printer reads the bed, not the model again.
    let before = ran(&w).iter().filter(|(_, p, _)| p == "/v1/preview/model").count();
    let s = viewer::stage_in(&state, "sv08", r.extent, r.colours_needed).await.unwrap();
    assert!(s.plate.is_none());
    assert!(s.bed_note.unwrap().contains("can't be drawn to scale"), "the hub's own words for an unknown bed");
    assert_eq!(s.colour_sentence.as_deref(), Some("This model uses 2 colours. The SV08 Max prints one."));
    assert_eq!(ran(&w).iter().filter(|(_, p, _)| p == "/v1/preview/model").count(), before);
    viewer_reads_only(&w);
}

#[tokio::test]
async fn viewer_a_slice_loads_its_layers_window_by_window_and_only_reads() {
    let w = world_with("viewer-layers", viewer_handler(None)).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let open = viewer::open_in(&state, &viewer::Source::SliceJob { job: "j7".into(), name: "Cube".into() }, None).await.unwrap();
    let target = open.layers.unwrap();
    let v = viewer::layers_in(&state, &target).await.expect("summary");
    assert_eq!(v.layer_count, 4);
    let first = viewer::window_in(&state, &target, 1, 0, true).await.unwrap();
    assert_eq!(first.next, Some(3));
    assert_eq!(first.loaded, 2);
    let second = viewer::window_in(&state, &target, 3, first.loaded, true).await.unwrap();
    assert_eq!(second.next, None);
    assert_eq!(second.loaded, 4);
    assert_eq!(second.layer_starts.iter().map(|l| l[0]).collect::<Vec<_>>(), [3, 4]);
    // Every window asked by the job, with the travel the screen asked for; the summary was read once and kept. Every ask lets
    // the hub read a big file in the background (`wait: false`); this hub sent no numbers, so none are asked for.
    let bodies: Vec<serde_json::Value> = ran(&w).into_iter().filter(|(_, p, _)| p == "/v1/preview/toolpaths").map(|(_, _, b)| b).collect();
    assert_eq!(bodies, vec![
        serde_json::json!({"job": "j7", "wait": false}),
        serde_json::json!({"job": "j7", "from": 1, "travel": true, "parts": true, "wait": false}),
        serde_json::json!({"job": "j7", "from": 3, "travel": true, "parts": true, "wait": false}),
    ]);
    viewer_reads_only(&w);
}

/// Two apps in one process (every test here has its own `AppState`) never empty each other's kept summaries.
/// MUTATION: keep the summaries in one process-wide map again -> the first app reads its summary twice, red.
#[tokio::test]
async fn viewer_another_app_opening_many_prints_does_not_make_this_one_read_its_summary_again() {
    let w = world_with("viewer-own-summaries", viewer_handler(None)).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let open = viewer::open_in(&state, &viewer::Source::SliceJob { job: "j7".into(), name: "Cube".into() }, None).await.unwrap();
    let target = open.layers.unwrap();
    viewer::layers_in(&state, &target).await.expect("summary");

    let other_world = world_with("viewer-own-summaries-other", viewer_handler(None)).await;
    let other = paired_state(&other_world, "http://127.0.0.1:1").await;
    for n in 0..5 {
        let source = viewer::Source::SliceJob { job: format!("other-{n}"), name: "Cube".into() };
        let t = viewer::open_in(&other, &source, None).await.unwrap().layers.unwrap();
        viewer::layers_in(&other, &t).await.expect("the other app's summary");
    }

    viewer::window_in(&state, &target, 1, 0, true).await.unwrap();
    assert!(viewer::rail_in(&state, &target, 1, 2, false).is_ok(), "the layers are still open");
    let summaries = ran(&w).into_iter().filter(|(_, p, b)| p == "/v1/preview/toolpaths" && b.get("from").is_none()).count();
    assert_eq!(summaries, 1, "the summary was read once and kept");
}

/// The same hub, except that layer 1 comes in two parts: part 0 says `next_part`, part 1 closes the layer.
fn viewer_parts_handler() -> relay::fake::Handler {
    use serde_json::json;
    let all: serde_json::Value = serde_json::from_str(VIEWER_WINDOW_ALL).unwrap();
    let inner = viewer_handler(None);
    Arc::new(move |method, path, query, body| {
        if method == "POST" && path == "/v1/preview/toolpaths" && body.get("from").and_then(|f| f.as_u64()) == Some(1) {
            let part = body.get("part").and_then(|p| p.as_u64()).unwrap_or(0);
            let mut layer = all["layers"][0].clone();
            layer["part"] = json!(part);
            layer["parts"] = json!(2);
            let mut w = json!({"version": 1, "from": 1, "layers": [layer], "next": if part == 0 { 1 } else { 2 }});
            if part == 0 {
                w["next_part"] = json!(1);
            }
            return (200, w);
        }
        inner(method, path, query, body)
    })
}

/// A layer the hub sends in parts is asked for part by part (`part` in the body, `parts: true` always), is not counted as loaded
/// until its last part is in, and comes back as segments of the SAME layer number twice, in order.
/// REVERT: drop `next_part` from `build_window` and the second part is never asked for; drop the `- 1` on `loaded` and the
/// half layer counts as loaded; drop `body["part"]` in `window_part_in` and part 0 is asked for twice.
#[tokio::test]
async fn viewer_a_layer_sent_in_parts_is_asked_for_part_by_part_and_counts_when_whole() {
    let w = world_with("viewer-parts", viewer_parts_handler()).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let target = viewer::LayerTarget { path: Some("/p/Cube.gcode".into()), job: None, name: "Cube.gcode".into() };
    viewer::layers_in(&state, &target).await.expect("summary");
    let a = viewer::window_part_in(&state, &target, 1, 0, 0, false).await.unwrap();
    assert_eq!((a.next, a.next_part), (Some(1), Some(1)), "the same layer, its second part");
    assert_eq!(a.loaded, 0, "half a layer is not a loaded layer");
    let b = viewer::window_part_in(&state, &target, 1, 1, a.loaded, false).await.unwrap();
    assert_eq!((b.next, b.next_part), (Some(2), None));
    assert_eq!(b.loaded, 1);
    assert_eq!(a.layer_starts.iter().chain(&b.layer_starts).map(|l| l[0]).collect::<Vec<_>>(), [1, 1]);
    assert!(a.segment_count > 0 && b.segment_count > 0);
    let bodies: Vec<serde_json::Value> = ran(&w).into_iter().filter(|(_, p, _)| p == "/v1/preview/toolpaths").map(|(_, _, b)| b).collect();
    assert_eq!(bodies[1], serde_json::json!({"path": "/p/Cube.gcode", "from": 1, "parts": true, "wait": false}));
    assert_eq!(bodies[2], serde_json::json!({"path": "/p/Cube.gcode", "from": 1, "parts": true, "part": 1, "wait": false}));
    viewer_reads_only(&w);
}

#[tokio::test]
async fn viewer_failures_are_sentences_and_the_layers_already_loaded_stay() {
    let w = world_with("viewer-fail", viewer_handler(Some(1))).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let target = viewer::LayerTarget { path: Some("/p/Cube.gcode".into()), job: None, name: "Cube.gcode".into() };
    viewer::layers_in(&state, &target).await.unwrap();
    let first = viewer::window_in(&state, &target, 1, 0, true).await.unwrap();
    assert!(first.problem.is_none());
    let stopped = viewer::window_in(&state, &target, 3, first.loaded, true).await.expect("a stop is a view, not an error");
    assert_eq!(stopped.problem.as_deref(), Some("Layers after 2 couldn't be loaded. The hub is busy reading another file. Try again in a minute."));
    assert_eq!(stopped.next, None);
    // G-code asked for as a model: the hub's own words.
    let gm = viewer::ModelTarget { path: Some("/p/Cube.gcode".into()), adapt_job: None, name: "Cube".into() };
    let e = viewer::model_in(&state, &gm, None, None).await.unwrap_err();
    assert_eq!(e, "G-code is a list of printer moves, so there is no model in it to show. Open the original 3MF or STL to see the model.");
    // A prepared file whose model the hub no longer keeps.
    let gone = viewer::ModelTarget { path: None, adapt_job: Some("a1".into()), name: "Cube".into() };
    let e2 = viewer::model_in(&state, &gone, None, None).await.unwrap_err();
    assert!(e2.starts_with("The hub no longer keeps the model"), "{e2}");
    // A queued file opens its Library model, on the printer it was queued for.
    let q = viewer::open_in(&state, &viewer::Source::QueueEntry { entry: "q1".into() }, None).await.unwrap();
    assert_eq!(q.model.unwrap().path.as_deref(), Some("/lib/Cube.3mf"));
    assert_eq!(q.printer_id.as_deref(), Some("u1"));
    let missing = viewer::open_in(&state, &viewer::Source::QueueEntry { entry: "nope".into() }, None).await.unwrap_err();
    assert_eq!(missing, "This file is no longer in the queue.");
    viewer_reads_only(&w);
}

/// A hub that sends numbers (the real replies of `toolpaths.summary` / `toolpaths.window(scalars=True)`), and one that is
/// still reading a big file: the first `parsing_first` asks of each kind answer 202 `{parsing: true, progress}`.
fn scalars_handler(parsing_first: usize) -> relay::fake::Handler {
    use serde_json::json;
    use std::sync::atomic::{AtomicUsize, Ordering};
    let summary: serde_json::Value = serde_json::from_str(include_str!("../../tests/fixtures/toolpaths_summary_scalars.json")).unwrap();
    let window: serde_json::Value = serde_json::from_str(include_str!("../../tests/fixtures/toolpaths_window_scalars.json")).unwrap();
    let (asked_summary, asked_window) = (Arc::new(AtomicUsize::new(0)), Arc::new(AtomicUsize::new(0)));
    Arc::new(move |method, path, _query, body| match (method, path) {
        ("POST", "/v1/preview/toolpaths") => {
            let (counter, ok) = if body.get("from").is_none() { (&asked_summary, &summary) } else { (&asked_window, &window) };
            let n = counter.fetch_add(1, Ordering::SeqCst);
            if body.get("wait") == Some(&json!(false)) && n < parsing_first {
                let progress = 0.2 + 0.2 * n as f64;
                (202, json!({"parsing": true, "progress": progress, "reason": "The hub is still reading this G-code.", "fix": "Ask again in a moment."}))
            } else {
                (200, ok.clone())
            }
        }
        _ => (404, json!({"reason": "no such route", "fix": ""})),
    })
}

#[tokio::test]
async fn viewer_a_hub_with_numbers_is_asked_for_them_and_offers_every_colour_scheme() {
    let w = world_with("viewer-scalars", scalars_handler(0)).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let target = viewer::LayerTarget { path: None, job: Some("scalars1".into()), name: "Cube".into() };
    let v = viewer::layers_in(&state, &target).await.expect("summary");
    assert_eq!(
        v.schemes.iter().map(|s| s.id.as_str()).collect::<Vec<_>>(),
        ["lineType", "filament", "speed", "fan", "temperature", "flow", "layerHeight", "lineWidth", "layerTime"]
    );
    assert_eq!(v.stride, 9 + 7);
    assert!(v.reading.is_none());
    let win = viewer::window_in(&state, &target, 1, 0, false).await.unwrap();
    assert_eq!((win.stride, win.next, win.loaded), (16, None, 4));
    assert_eq!(base64::Engine::decode(&base64::engine::general_purpose::STANDARD, &win.segments).unwrap().len(), win.segment_count * 16 * 4, "every segment carries its seven band keys");
    // The summary is a plain ask (it has no numbers to ask for); the window asks for them, and neither waits for the file.
    let bodies: Vec<serde_json::Value> = ran(&w).into_iter().filter(|(_, p, _)| p == "/v1/preview/toolpaths").map(|(_, _, b)| b).collect();
    assert_eq!(bodies, vec![
        serde_json::json!({"job": "scalars1", "wait": false}),
        serde_json::json!({"job": "scalars1", "from": 1, "scalars": true, "parts": true, "wait": false}),
    ]);
    // The rail works off the summary the preview already holds: nothing more goes to the hub.
    let rail = viewer::rail_in(&state, &target, 2, 4, false).unwrap();
    assert_eq!((rail.low, rail.layer), (2, 4));
    assert!(rail.time.unwrap().contains("The whole print takes about 2 h 45 min."));
    assert_eq!(ran(&w).iter().filter(|(_, p, _)| p == "/v1/preview/toolpaths").count(), 2);
    viewer_reads_only(&w);
}

#[tokio::test]
async fn viewer_a_big_file_shows_how_far_the_hub_has_got_and_asks_again_instead_of_freezing() {
    let w = world_with("viewer-reading", scalars_handler(2)).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let target = viewer::LayerTarget { path: None, job: Some("reading1".into()), name: "Big".into() };
    // The summary: two "still reading" answers, each a view with the hub's own progress and nothing else filled in.
    let a = viewer::layers_in(&state, &target).await.expect("a wait is not an error");
    let r = a.reading.expect("still reading");
    assert_eq!((r.text.as_str(), r.progress, r.retry_ms), ("Reading the file: 20%", Some(0.2), 750));
    assert_eq!(r.reason.as_deref(), Some("The hub is still reading this G-code."));
    assert_eq!((a.layer_count, a.schemes.len()), (0, 0));
    let b = viewer::layers_in(&state, &target).await.unwrap();
    assert_eq!(b.reading.unwrap().text, "Reading the file: 40%");
    // Then the real summary.
    let c = viewer::layers_in(&state, &target).await.unwrap();
    assert!(c.reading.is_none());
    assert_eq!(c.layer_count, 4);
    // A window can be told to wait too: no layers, a retry, and the same window asked for again.
    let first = viewer::window_in(&state, &target, 1, 0, false).await.expect("a wait is not an error");
    let r = first.reading.expect("window still reading");
    assert_eq!(r.text, "Reading the file: 20%");
    assert!(first.problem.is_none() && first.next.is_none() && first.segment_count == 0);
    viewer::window_in(&state, &target, 1, 0, false).await.unwrap();
    let done = viewer::window_in(&state, &target, 1, 0, false).await.unwrap();
    assert!(done.reading.is_none() && done.segment_count > 1000 && done.loaded == 4);
    viewer_reads_only(&w);
}

#[tokio::test]
async fn viewer_a_hub_that_never_moves_is_given_up_on_with_a_sentence() {
    // The same progress for ever: after `STALL_LIMIT` asks that did not move, the screen says so.
    let handler: relay::fake::Handler = Arc::new(|_, path, _, _| match path {
        "/v1/preview/toolpaths" => (202, serde_json::json!({"parsing": true, "progress": 0.5})),
        _ => (404, serde_json::json!({"reason": "no such route", "fix": ""})),
    });
    let w = world_with("viewer-stuck", handler).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let target = viewer::LayerTarget { path: None, job: Some("stuck1".into()), name: "Stuck".into() };
    for i in 0..=viewer::reading::STALL_LIMIT {
        match viewer::layers_in(&state, &target).await {
            Ok(v) => assert!(v.reading.is_some(), "ask {i}"),
            Err(e) => {
                assert_eq!(i, viewer::reading::STALL_LIMIT, "gave up too early");
                assert_eq!(e, viewer::reading::STALLED);
                return;
            }
        }
    }
    panic!("a hub stuck at 50% was waited on for ever");
}
