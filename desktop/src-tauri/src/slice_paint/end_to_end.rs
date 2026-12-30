// Painting on the model, end to end through a real (fake) hub and the real RELAY client. Included from `lib.rs`'s test module so it
// can use its fixtures (`world_with`, `paired_state`) and the objects screen's (`sow`, `plate_two`) and the settings editor's
// (`stw`, `acme_req`).
//
// THE RULES PINNED HERE: opening the Paint screen is ONE read (`POST /v1/slicer/objects`, naming the slice's presets) and writes
// nothing; choosing a brush, dragging, Undo and Clear send nothing; the Slice button's request carries the strokes in `paint`,
// exactly the wire the hub's `check_strokes` takes, and carries NO `paint` key when nothing was painted; a change of plate clears
// the painting before it can reach another model; and the hub's refusal is shown in its words with the painting kept. Nothing
// here reaches a printer, the start route or the queue. No real printer, no live hub.

#[derive(Clone, Default)]
struct PaintHub {
    /// The slice is refused with the hub's own 422 for a bad stroke.
    refuse_paint: bool,
    /// An older hub: the objects reply has no `paint` block at all.
    no_paint_block: bool,
}

/// The `paint` block of the objects reply, as `server.py` builds it with the slice's presets named.
fn paint_block() -> serde_json::Value {
    serde_json::json!({
        "kinds": ["supports", "seam", "colour", "fuzzy_skin"], "modes": ["enforce", "block", "erase"],
        "kind_modes": {"supports": ["enforce", "block", "erase"], "seam": ["enforce", "block", "erase"], "colour": ["enforce", "erase"], "fuzzy_skin": ["enforce", "erase"]},
        "radius_mm": [0.2, 100.0], "max_points": 20000, "frame": "plate_mm",
        "filament_limit": 4,
        "filaments": [{"number": 1, "colour": "#FFFFFF", "name": "white", "preset": "Acme PLA"}, {"number": 2, "colour": "#1E88E5", "name": "blue", "preset": "Acme PLA"}]
    })
}

fn paint_handler(cfg: PaintHub) -> relay::fake::Handler {
    use serde_json::json;
    let w = stw();
    let s = sw();
    let o = sow();
    Arc::new(move |method, path, _query, body| match (method, path) {
        ("GET", "/v1/printers") => (200, s["printers"].clone()),
        ("GET", "/v1/slicer/presets") => (200, w["presets"].clone()),
        ("GET", "/v1/slicer/schema") => (200, w["schema"].clone()),
        ("GET", "/v1/slicer/preset") => (200, w["preset"].clone()),
        ("POST", "/v1/slicer/objects") => {
            let mut l = o["list"].clone();
            if !cfg.no_paint_block {
                l["paint"] = paint_block();
                if body.get("machine").is_none() {
                    // The plain objects read (no presets named): the kinds, but no picker.
                    l["paint"].as_object_mut().unwrap().remove("filaments");
                    l["paint"].as_object_mut().unwrap().remove("filament_limit");
                }
            }
            (200, l)
        }
        ("POST", "/v1/slicer/slice") if cfg.refuse_paint => (
            422,
            json!({"reason": "Paint stroke 1 needs a brush size between 0.2 and 100 mm (radius_mm).", "fix": "For example 3."}),
        ),
        ("POST", "/v1/slicer/slice") => (202, w["slice_accepted"].clone()),
        ("POST", "/v1/ask/slice") => (202, json!({"started": false, "message": "ok", "ai": {}, "changes": []})),
        _ => (404, json!({"reason": "no such route", "fix": ""})),
    })
}

fn paint_ran(w: &World) -> Vec<(String, String, serde_json::Value)> {
    objects_ran(w)
}

/// Everything that is not a read of the settings, the presets or the objects: the slice itself and the assistant.
fn paint_writes(w: &World) -> Vec<(String, String, serde_json::Value)> {
    paint_ran(w).into_iter().filter(|(m, p, _)| m != "GET" && p != "/v1/slicer/objects").collect()
}

fn scene(x: f64, y: f64, z: f64) -> [f64; 3] {
    [x, z, -y]
}

const PL: slice_paint::Place = slice_paint::Place { holder: [0.0, 0.0, 0.0], turn: 0.0 };

fn touch(state: &AppState, phase: slice_paint::Phase, pts: &[[f64; 3]]) -> slice_paint::PaintView {
    slice_paint::touch_in(state, phase, pts, &PL)
}

fn stroke(state: &AppState, from: [f64; 3], to: [f64; 3]) {
    touch(state, slice_paint::Phase::Began, &[from]);
    touch(state, slice_paint::Phase::Moved, &[to]);
    touch(state, slice_paint::Phase::Ended, &[]);
}

fn brush_to(state: &AppState, kind: &str, mode: &str) {
    let v = slice_paint::brush_in(
        state,
        &slice_paint::BrushChange { kind: Some(kind.into()), mode: Some(mode.into()), ..Default::default() },
        &PL,
    );
    assert_eq!((v.kind.as_str(), v.mode.as_str()), (kind, mode), "{:?}", v.problem);
}

/// OPENING IS ONE READ, naming the slice's presets with the filament as a list; PAINTING WRITES NOTHING. Brush, drag, undo and clear
/// send nothing at all. MUTANT: have `open_in` start a slice, or have `touch_in` call the hub.
#[tokio::test]
async fn opening_paint_is_one_read_and_painting_sends_nothing_until_slice() {
    let w = world_with("paint-open", paint_handler(PaintHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let v = slice_paint::open_in(&state, &acme_req(), &objects_model(), 0, &PL).await.expect("opened");
    assert_eq!(v.kinds.iter().map(|k| k.id.as_str()).collect::<Vec<_>>(), vec!["supports", "seam", "colour", "fuzzy_skin"]);
    assert_eq!(v.title, "Paint");
    let asked: Vec<_> = paint_ran(&w).into_iter().filter(|(_, p, _)| p == "/v1/slicer/objects").collect();
    assert_eq!(asked.len(), 1);
    assert_eq!(
        asked[0].2,
        serde_json::json!({"model_path": objects_model(), "machine": ACME_REQ_M, "process": ACME_REQ_P, "filament": [ACME_REQ_F],
                           "printer": "acme-a1", "vendor": "Acme"})
    );

    // The colour brush has its two filaments from the hub's picker.
    brush_to(&state, "colour", "enforce");
    let v = slice_paint::brush_in(&state, &slice_paint::BrushChange { filament: Some(2), ..Default::default() }, &PL);
    assert_eq!(v.filaments.iter().map(|f| f.words.as_str()).collect::<Vec<_>>(), vec!["Filament 1: white", "Filament 2: blue"]);
    assert!(v.filaments[1].chosen);

    let before = paint_ran(&w).len();
    stroke(&state, scene(0.0, 0.0, 5.0), scene(10.0, 0.0, 5.0));
    brush_to(&state, "supports", "block");
    stroke(&state, scene(2.0, 2.0, 5.0), scene(3.0, 2.0, 5.0));
    slice_paint::undo_in(&state, &PL);
    slice_paint::clear_in(&state, &PL);
    let v = slice_paint::row_in(&state, &objects_model(), 0);
    assert_eq!(v.pill.as_deref(), Some("Painted"));
    assert_eq!(paint_ran(&w).len(), before, "painting sent something before the click");
    assert!(paint_writes(&w).is_empty());
}

/// THE SLICE CARRIES THE PAINT, exactly: plate millimetres, three places, the colour stroke's filament, in painting order, on every
/// way of slicing (plain, with settings changes, and both of the assistant's). A slice with no painting carries no `paint` key.
/// MUTANT: drop `attach` in any one of the four, or send `paint: []`.
#[tokio::test]
async fn a_slice_carries_the_paint_exactly_and_an_unpainted_one_carries_none() {
    let w = world_with("paint-slice", paint_handler(PaintHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let model = objects_model();
    slicing_start_with_in(&state, &model, "acme-a1", ACME_REQ_M, ACME_REQ_P, ACME_REQ_F, None).await.expect("started");
    assert!(paint_writes(&w)[0].2.get("paint").is_none(), "{}", paint_writes(&w)[0].2);

    slice_paint::open_in(&state, &acme_req(), &model, 0, &PL).await.unwrap();
    slice_paint::brush_in(&state, &slice_paint::BrushChange { radius_mm: Some(2.0), ..Default::default() }, &PL);
    brush_to(&state, "seam", "enforce");
    stroke(&state, scene(1.0, 2.0, 3.0), scene(3.0, 2.0, 3.0));
    brush_to(&state, "colour", "enforce");
    slice_paint::brush_in(&state, &slice_paint::BrushChange { filament: Some(2), ..Default::default() }, &PL);
    touch(&state, slice_paint::Phase::Began, &[scene(5.0, 5.0, 5.0)]);
    touch(&state, slice_paint::Phase::Ended, &[]);

    let expected = serde_json::json!([
        {"kind": "seam", "mode": "enforce", "radius_mm": 2.0, "points": [[1.0, 2.0, 3.0], [2.0, 2.0, 3.0], [3.0, 2.0, 3.0]]},
        {"kind": "colour", "mode": "enforce", "radius_mm": 2.0, "points": [[5.0, 5.0, 5.0]], "filament": 2}
    ]);
    slicing_start_with_in(&state, &model, "acme-a1", ACME_REQ_M, ACME_REQ_P, ACME_REQ_F, None).await.expect("started");
    let writes = paint_writes(&w);
    assert_eq!(writes[1].2["paint"], expected);
    let mut rest = writes[1].2.clone();
    rest.as_object_mut().unwrap().remove("paint");
    assert_eq!(rest, writes[0].2, "the rest of the body is the plain slice, untouched");

    let req = acme_req();
    slicer_settings::slicing_start_changed_with_in(&state, &model, &req, &ed(&[("wall_loops", &["4"])]), None).await.unwrap();
    assert_eq!(paint_writes(&w)[2].2["paint"], expected);
    slice_ask::ask_in(&state, &model, &req, &slicer_settings::Edits::new(), None, "stronger", None).await.unwrap();
    assert_eq!(paint_writes(&w)[3].1, "/v1/ask/slice");
    assert_eq!(paint_writes(&w)[3].2["paint"], expected);
    objects_routes_only_plus_paint(&w);
}

/// The route table: only the reads the slice screen already makes, the objects read, the slice and the assistant.
fn objects_routes_only_plus_paint(w: &World) {
    objects_routes_only(w);
}

/// A CHANGE OF PLATE OR FILE CLEARS THE PAINT before a slice can carry it to another model. MUTANT: take the `sync` out of
/// `for_request`, or out of `row_in`.
#[tokio::test]
async fn a_change_of_plate_or_file_clears_the_paint_before_a_slice_can_carry_it() {
    let w = world_with("paint-change", paint_handler(PaintHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let model = objects_model();
    slice_paint::open_in(&state, &acme_req(), &model, 0, &PL).await.unwrap();
    stroke(&state, scene(0.0, 0.0, 5.0), scene(4.0, 0.0, 5.0));
    assert_eq!(slice_paint::row_in(&state, &model, 0).pill.as_deref(), Some("Painted"));
    // The screen noticed: another plate, and the row says nothing is painted.
    assert_eq!(slice_paint::row_in(&state, &model, 2).pill, None);
    // Even a slice that never asked the row: paint, then slice another plate straight away.
    slice_paint::open_in(&state, &acme_req(), &model, 0, &PL).await.unwrap();
    stroke(&state, scene(0.0, 0.0, 5.0), scene(4.0, 0.0, 5.0));
    start_plain(&state, Some(&plate_two())).await.expect("started");
    let last = paint_writes(&w).pop().unwrap().2;
    assert!(last.get("paint").is_none(), "paint for plate 0 went with a slice of plate 2: {last}");
    // And another file does the same.
    slice_paint::open_in(&state, &acme_req(), &model, 0, &PL).await.unwrap();
    stroke(&state, scene(0.0, 0.0, 5.0), scene(4.0, 0.0, 5.0));
    slicing_start_with_in(&state, "/Desktop/Other.3mf", "acme-a1", ACME_REQ_M, ACME_REQ_P, ACME_REQ_F, None).await.unwrap();
    assert!(paint_writes(&w).pop().unwrap().2.get("paint").is_none());
}

/// A REFUSAL IS SHOWN IN WORDS, the hub's reason then its fix, and the painting is kept so he can fix it. MUTANT: clear the strokes
/// when the slice fails, or show the status code instead of the sentence.
#[tokio::test]
async fn the_hubs_refusal_is_shown_in_words_and_the_painting_is_kept() {
    let w = world_with("paint-refused", paint_handler(PaintHub { refuse_paint: true, ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let model = objects_model();
    slice_paint::open_in(&state, &acme_req(), &model, 0, &PL).await.unwrap();
    stroke(&state, scene(0.0, 0.0, 5.0), scene(4.0, 0.0, 5.0));
    let e = start_plain(&state, None).await.unwrap_err();
    assert_eq!(e, "Paint stroke 1 needs a brush size between 0.2 and 100 mm (radius_mm). For example 3.");
    assert_eq!(slice_paint::row_in(&state, &model, 0).pill.as_deref(), Some("Painted"));
    assert_eq!(paint_writes(&w).len(), 1, "one try, no retry that could start a second slice");
}

/// A painting this side can see the hub will refuse is refused before anything leaves. MUTANT: take the point limit out of `request`.
#[tokio::test]
async fn a_painting_too_big_for_one_slice_is_refused_here_and_sends_nothing() {
    let w = world_with("paint-too-big", paint_handler(PaintHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    slice_paint::open_in(&state, &acme_req(), &objects_model(), 0, &PL).await.unwrap();
    state.slice_paint.lock().unwrap().push_for_test(vec![[1.0, 1.0, 1.0]; 20_001]);
    let e = start_plain(&state, None).await.unwrap_err();
    assert!(e.starts_with("The painting has more than 20,000 points. Nothing was sliced."), "{e}");
    assert!(paint_writes(&w).is_empty(), "a refused click sent something: {:?}", paint_writes(&w));
}

/// An older hub (no `paint` block) is told to update, and is offered no painting on the Objects screen.
#[tokio::test]
async fn a_hub_that_cannot_paint_offers_nothing_and_says_so() {
    let w = world_with("paint-old", paint_handler(PaintHub { no_paint_block: true, ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let list = slice_objects::open_in(&state, &objects_model(), 0).await.unwrap();
    assert!(list.paint.is_none(), "no entry for a hub that did not say it can paint");
    let e = slice_paint::open_in(&state, &acme_req(), &objects_model(), 0, &PL).await.unwrap_err();
    assert_eq!(e, slice_paint::NOT_OFFERED);

    let w = world_with("paint-new", paint_handler(PaintHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let list = slice_objects::open_in(&state, &objects_model(), 0).await.unwrap();
    let entry = list.paint.expect("a hub that can paint gets the entry");
    assert_eq!((entry.title.as_str(), entry.subtitle.as_str(), entry.pill), ("Paint on the model", slice_paint::ROW_HINT, None));
    stroke(&state, scene(0.0, 0.0, 5.0), scene(4.0, 0.0, 5.0));
    let again = slice_objects::open_in(&state, &objects_model(), 0).await.unwrap();
    assert_eq!(again.paint.unwrap().pill.as_deref(), Some("Painted"));
}

/// TURNING THE PLATE KEEPS THE PAINT, AND SENDS IT UNTURNED. The phone clears painting on a change of file or plate NUMBER only; the
/// hub paints the file's own triangles first and then slices that copy with the plate options, so a turn of 90 degrees carries the
/// paint with the model. The points must therefore be the ones painted (the file's frame), beside the `plate` object that turns them.
/// MUTANT: clear on any plate-option change (sync on the whole options), or rotate the points before sending.
#[tokio::test]
async fn turning_the_plate_keeps_the_paint_and_sends_it_unturned_beside_the_turn() {
    let w = world_with("paint-turn", paint_handler(PaintHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let model = objects_model();
    slice_paint::open_in(&state, &acme_req(), &model, 0, &PL).await.unwrap();
    slice_paint::brush_in(&state, &slice_paint::BrushChange { radius_mm: Some(2.0), ..Default::default() }, &PL);
    stroke(&state, scene(1.0, 2.0, 3.0), scene(3.0, 2.0, 3.0));
    let turned = slice_plate::PlateInput { options: slice_plate::PlateOptions { rotate_z: 90, ..Default::default() }, known_count: None };
    // The screen asks Rust for the pill after the turn: same file, same plate number, so still painted.
    let (_, sent) = slice_plate::for_request(&model, Some(&turned));
    assert_eq!(sent, 0);
    assert_eq!(slice_paint::row_in(&state, &model, sent).pill.as_deref(), Some("Painted"));
    start_plain(&state, Some(&turned)).await.expect("started");
    let body = paint_writes(&w).pop().unwrap().2;
    assert_eq!(body["plate"]["rotate"], serde_json::json!(90), "{body}");
    assert_eq!(
        body["paint"],
        serde_json::json!([{"kind": "supports", "mode": "enforce", "radius_mm": 2.0, "points": [[1.0, 2.0, 3.0], [2.0, 2.0, 3.0], [3.0, 2.0, 3.0]]}])
    );
}
