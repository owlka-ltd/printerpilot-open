// The Plate section, "Ask for a change" and the plan card, end to end through a real (fake) hub and the real RELAY client.
// Included from `lib.rs`'s test module so it can use its fixtures (`world_with`, `paired_state`) and the settings editor's
// (`stw`, `acme_req`, `ed`). Every answer is the hub's own (`slice_ask_wire.json` and `slicer_settings_wire.json`, from
// `make-slice-ask-fixture.py` and `make-slicer-settings-fixture.py`: the hub's routes, its own scripted-model assistant and its
// fake Orca). The hub's wording of "no AI is set up" is quoted from `server._ask_provider`.
//
// THE RULES PINNED HERE: choosing a plate control, typing, and looking at a plan send NOTHING that slices or asks; the Slice
// button sends the `plate` object only when something changed, and exactly the body the hub's route accepted; the Ask button
// is ONE `POST /v1/ask/slice` carrying the plain body plus `request`; a held change is applied by ONE slice carrying the hub's
// own `confirm` pair; and nothing here reaches a printer, the start route or the queue. No real printer, no live hub, no key.

const ASK_WIRE: &str = include_str!("../../tests/fixtures/slice_ask_wire.json");

fn saw() -> serde_json::Value {
    serde_json::from_str(ASK_WIRE).unwrap()
}

#[derive(Clone, Default)]
struct SliceAskHub {
    /// The hub is from before `POST /v1/ask/slice`: aiohttp's plain-text 404.
    no_ask: bool,
    /// The hub has no AI set up: its own 422.
    no_ai: bool,
    /// The hub is from before the plan card.
    no_plan_route: bool,
    /// The hub refuses the slice itself (a held change being applied) with its 422 and its per-setting `rejected` list,
    /// the shape `slicer/service.py` sends: `RequestError(422, ..., rejected=[Rejection.to_dict()])`.
    refuse_slice: bool,
}

fn slice_ask_handler(cfg: SliceAskHub) -> relay::fake::Handler {
    use serde_json::json;
    let w = stw();
    let a = saw();
    let s = sw();
    Arc::new(move |method, path, _query, _body| {
        let plain_404 = (404, json!("404: Not Found"));
        match (method, path) {
            ("GET", "/v1/printers") => (200, s["printers"].clone()),
            ("GET", "/v1/slicer/presets") => (200, w["presets"].clone()),
            ("GET", "/v1/slicer/schema") => (200, w["schema"].clone()),
            ("GET", "/v1/slicer/preset") => (200, w["preset"].clone()),
            ("POST", "/v1/ask/slice") if cfg.no_ask => plain_404,
            ("POST", "/v1/ask/slice") if cfg.no_ai => (
                422,
                json!({"reason": "No AI is set up on this hub, so I cannot work that out from a description.",
                       "fix": "Sign in to Claude on the Mac running the hub, or add an AI under Settings. Everything can still be done from the menus."}),
            ),
            ("POST", "/v1/ask/slice") => (202, a["ask_answer"]["body"].clone()),
            ("POST", "/v1/slicer/slice") if cfg.refuse_slice => (
                422,
                json!({"error": "unprocessable", "reason": "Some requested changes were refused.",
                       "fix": "Fix or remove them and try again.",
                       "rejected": [
                           {"key": "wall_loops", "reason": "Wall loops is locked, so it cannot be changed. Unlock it first if you want it to change.", "kind": "locked"},
                           {"key": "sparse_infill_density", "reason": "Sparse infill density is not something the assistant may change on this printer.", "kind": "not_allowed"}]}),
            ),
            ("POST", "/v1/slicer/slice") => (202, a["plate_accepted"].clone()),
            ("GET", p) if p.ends_with("/plan") && cfg.no_plan_route => plain_404,
            ("GET", p) if p == format!("/v1/slicer/jobs/{}/plan", a["ask_job"]["job_id"].as_str().unwrap()) => (200, a["ask_plan"]["body"].clone()),
            ("GET", p) if p == format!("/v1/slicer/jobs/{}/plan", a["plain_job"]["job_id"].as_str().unwrap()) => {
                (a["plan_none"]["status"].as_u64().unwrap() as u16, a["plan_none"]["body"].clone())
            }
            ("GET", p) if p.ends_with("/plan") => (a["plan_unknown_job"]["status"].as_u64().unwrap() as u16, a["plan_unknown_job"]["body"].clone()),
            ("GET", p) if p.starts_with("/v1/slicer/jobs/") => (200, a["ask_job"].clone()),
            _ => (404, json!({"reason": "no such route", "fix": ""})),
        }
    })
}

fn ask_ran(w: &World) -> Vec<(String, String, serde_json::Value)> {
    w.hub.log.lock().unwrap().ran.iter().map(|(_, m, p, _, b)| (m.clone(), p.clone(), b.clone())).collect()
}

fn ask_writes(w: &World) -> Vec<(String, String, serde_json::Value)> {
    ask_ran(w).into_iter().filter(|(m, ..)| m != "GET").collect()
}

/// THE ROUTE TABLE. Nothing here reaches a printer, a printer's command route, the start route or the queue.
fn ask_routes_only(w: &World) {
    let ran = ask_ran(w);
    assert!(!ran.is_empty(), "the hub saw nothing, so this proves nothing");
    for (m, p, _) in &ran {
        let ok = matches!(
            (m.as_str(), p.as_str()),
            ("GET", "/v1/printers")
                | ("GET", "/v1/slicer/presets")
                | ("GET", "/v1/slicer/schema")
                | ("GET", "/v1/slicer/preset")
                | ("POST", "/v1/slicer/slice")
                | ("POST", "/v1/ask/slice")
        ) || (m == "GET" && p.starts_with("/v1/slicer/jobs/"));
        assert!(ok, "the slice screen sent {m} {p}");
        for never in ["/start", "/pause", "/cancel", "/stop", "/commands", "/v1/printers/", "/v1/queue"] {
            assert!(!p.contains(never), "the slice screen reached {p}");
        }
    }
}

fn plate_changed() -> slice_plate::PlateInput {
    slice_plate::PlateInput {
        options: slice_plate::PlateOptions { plate: 0, arrange: false, orient: true, rotate_z: 90, rotate_x: 15, rotate_y: -30, scale_percent: 150, copies: 3 },
        known_count: None,
    }
}

fn asking_req() -> slicer_settings::Req {
    acme_req()
}

fn model_of_fixture() -> String {
    saw()["model_path"].as_str().unwrap().to_string()
}

/// NOTHING IS SENT WHILE CHOOSING. Opening the screen is reads; every plate control and the plate's reset and learn are
/// pure; typing is local. MUTANT: have `slice_plate::set` (or the view) reach the hub, or start a slice from a plate change.
#[tokio::test]
async fn choosing_plate_options_and_looking_at_the_screen_sends_nothing_that_slices_or_asks() {
    let w = world_with("ask-choosing", slice_ask_handler(SliceAskHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let v = slicing_setup_in(&state, None, &slicing::Picks::default()).await.expect("setup");
    assert_eq!(v.printer_id.as_deref(), Some("acme-a1"));
    let model = model_of_fixture();
    let mut view = slice_plate::view(&model, None);
    for (field, value) in [("rotateZ", 90), ("scalePercent", 150), ("orient", 1), ("arrange", 0), ("copies", 3)] {
        view = slice_plate::set(&model, Some(&view.input), field, value);
    }
    assert_eq!(view.summary, "Auto-oriented, turned 90\u{00B0}, 150% size, 3 copies");
    let _ = slice_plate::learn(&view.input, 0, Some(2));
    let _ = slice_plate::reset(&model, Some(&view.input));
    let ran = ask_ran(&w);
    assert!(!ran.is_empty());
    assert!(ran.iter().all(|(m, _, _)| m == "GET"), "choosing wrote something: {ran:?}");
    ask_routes_only(&w);
}

/// The Slice button carries the plate, exactly the body the hub's own route accepted; untouched it carries none.
/// MUTANT: drop `attach` in `slicing_start_with_in`, or send `plate: {}` when nothing changed.
#[tokio::test]
async fn slicing_with_the_plate_changed_sends_the_plate_object_the_hub_accepted_and_untouched_sends_none() {
    let w = world_with("ask-plate-slice", slice_ask_handler(SliceAskHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let model = model_of_fixture();
    let s = slicing_start_with_in(&state, &model, "acme-a1", ACME_REQ_M, ACME_REQ_P, ACME_REQ_F, Some(&plate_changed())).await.expect("started");
    assert_eq!(s.sent_plate, 0, "an STL has no plate number, so this asked for all of it");
    let writes = ask_writes(&w);
    assert_eq!(writes.len(), 1, "one click, one slice: {writes:?}");
    assert_eq!((writes[0].0.as_str(), writes[0].1.as_str()), ("POST", "/v1/slicer/slice"));
    assert_eq!(writes[0].2, saw()["plate_body"], "EXACTLY the body the hub's own route accepted, plate and all");

    // Untouched: no plate key, whether the screen sends nothing or its defaults.
    for plate in [None, Some(slice_plate::PlateInput::default())] {
        slicing_start_with_in(&state, &model, "acme-a1", ACME_REQ_M, ACME_REQ_P, ACME_REQ_F, plate.as_ref()).await.expect("started");
    }
    let writes = ask_writes(&w);
    assert_eq!(writes.len(), 3);
    for (_, _, b) in &writes[1..] {
        assert!(b.get("plate").is_none(), "{b}");
        assert_eq!(*b, saw()["base_body"], "the plain slice, as before");
    }
    // A project never sends copies and a plate number needs a project.
    slicing_start_with_in(&state, "/Desktop/benchy.3mf", "acme-a1", ACME_REQ_M, ACME_REQ_P, ACME_REQ_F, Some(&plate_changed())).await.unwrap();
    let last = ask_writes(&w).pop().unwrap().2;
    assert_eq!(last["plate"], serde_json::json!({"arrange": false, "orient": true, "rotate": 90, "rotate_x": 15, "rotate_y": -30, "scale": 1.5}));
    ask_routes_only(&w);
}

#[tokio::test]
async fn a_slice_with_changes_carries_the_plate_beside_the_overrides() {
    let w = world_with("ask-plate-changed", slice_ask_handler(SliceAskHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let edits = ed(&[("wall_loops", &["4"])]);
    let model = model_of_fixture();
    slicer_settings::slicing_start_changed_with_in(&state, &model, &asking_req(), &edits, Some(&plate_changed())).await.expect("started");
    let writes = ask_writes(&w);
    assert_eq!(writes.len(), 1);
    let b = &writes[0].2;
    assert_eq!(b["overrides"], serde_json::json!({"wall_loops": "4"}));
    assert_eq!(b["plate"], saw()["plate_body"]["plate"]);
    assert!(b.get("request").is_none() && b.get("proposals").is_none());
    ask_routes_only(&w);
}

/// THE ASK IS ONE REQUEST, FROM ONE CLICK. MUTANT: add a second call, send `request` on a plain slice, or send the model/key.
#[tokio::test]
async fn asking_sends_one_ask_with_the_plain_body_and_what_he_said_and_the_hubs_changes_land_in_his_edits() {
    let w = world_with("ask-one", slice_ask_handler(SliceAskHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let plate = slice_plate::PlateInput { options: slice_plate::PlateOptions { orient: true, ..Default::default() }, known_count: None };
    let done = slice_ask::ask_in(&state, &model_of_fixture(), &asking_req(), &slicer_settings::Edits::new(), Some(&plate), "make this stronger", None)
        .await
        .expect("asked");
    let writes = ask_writes(&w);
    assert_eq!(writes.len(), 1, "one click, one ask: {writes:?}");
    assert_eq!((writes[0].0.as_str(), writes[0].1.as_str()), ("POST", "/v1/ask/slice"));
    assert_eq!(writes[0].2, saw()["ask_body"], "the very body the hub's route took in the fixture");
    // Reads: the settings list and the presets (once each), no slice of its own.
    assert_eq!(ask_ran(&w).iter().filter(|(m, p, _)| m == "POST" && p == "/v1/slicer/slice").count(), 0);

    assert_eq!(done.edits, ed(&[("wall_loops", &["4"]), ("sparse_infill_density", &["40%"])]));
    assert_eq!(done.asked.applied.len(), 2);
    assert_eq!(done.asked.held.len(), 1, "the script waits for his yes");
    assert!(!done.edits.contains_key("machine_start_gcode"));
    assert!(done.picks.is_none());
    let started = done.started.expect("the hub started the slice with the changes");
    assert_eq!(started.job_id, saw()["ask_answer"]["body"]["job"]["job_id"].as_str().unwrap());
    assert!(matches!(started.view, slicing::JobView::Running { .. }));

    // Undo is local.
    let before = ask_ran(&w).len();
    let u = slice_ask::undo(&done.asked, &done.edits, true);
    assert!(u.edits.is_empty());
    assert_eq!(ask_ran(&w).len(), before, "undo sends nothing");
    ask_routes_only(&w);
}

#[tokio::test]
async fn an_empty_ask_is_refused_before_anything_is_sent() {
    let w = world_with("ask-empty", slice_ask_handler(SliceAskHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = slice_ask::ask_in(&state, "/m.stl", &asking_req(), &slicer_settings::Edits::new(), None, "   \n", None).await.unwrap_err();
    assert_eq!(e, "Say what you want changed.");
    assert!(ask_ran(&w).is_empty(), "{:?}", ask_ran(&w));
}

#[tokio::test]
async fn the_hubs_own_words_are_quoted_when_it_has_no_ai_and_when_it_is_too_old_to_ask() {
    let w = world_with("ask-no-ai", slice_ask_handler(SliceAskHub { no_ai: true, ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = slice_ask::ask_in(&state, "/m.stl", &asking_req(), &slicer_settings::Edits::new(), None, "stronger", None).await.unwrap_err();
    assert!(e.starts_with("No AI is set up on this hub, so I cannot work that out from a description. Sign in to Claude on the Mac"), "{e}");
    assert!(!e.to_lowercase().contains("api key"), "the app never asks for a key: {e}");

    let w = world_with("ask-old-hub", slice_ask_handler(SliceAskHub { no_ask: true, ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = slice_ask::ask_in(&state, "/m.stl", &asking_req(), &slicer_settings::Edits::new(), None, "stronger", None).await.unwrap_err();
    assert_eq!(e, "This hub can't take an ask yet. Update the PrinterPilot hub on your Mac.");
}

/// A held change is applied by ONE slice carrying the hub's own pair, with his earlier changes as overrides.
/// MUTANT: send the held value as an override instead of a proposal, or omit `confirmed`.
#[tokio::test]
async fn applying_a_held_change_is_one_slice_with_the_proposal_and_the_confirmation() {
    let w = world_with("ask-apply", slice_ask_handler(SliceAskHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let done = slice_ask::ask_in(&state, &model_of_fixture(), &asking_req(), &slicer_settings::Edits::new(), None, "make this stronger", None).await.unwrap();
    let applied = slice_ask::apply_in(&state, &model_of_fixture(), &asking_req(), &done.edits, None, &done.asked, "machine_start_gcode")
        .await
        .expect("applied");
    let writes = ask_writes(&w);
    assert_eq!(writes.len(), 2, "the ask, then the one slice: {writes:?}");
    assert_eq!((writes[1].0.as_str(), writes[1].1.as_str()), ("POST", "/v1/slicer/slice"));
    assert_eq!(writes[1].2, saw()["apply_held_body"], "the very body the hub accepted (and refused without `confirmed`)");
    assert!(applied.asked.held.is_empty());
    assert_eq!(applied.asked.applied.len(), 3);
    assert!(applied.edits.contains_key("machine_start_gcode"));
    assert!(applied.started.is_some());
    // Nothing held, nothing to apply: refused before anything is sent.
    let e = slice_ask::apply_in(&state, &model_of_fixture(), &asking_req(), &applied.edits, None, &applied.asked, "machine_start_gcode").await.unwrap_err();
    assert_eq!(e, "That change is not waiting for a yes any more.");
    assert_eq!(ask_writes(&w).len(), 2);
    ask_routes_only(&w);
}

/// THE ROUND-1 GAP: a slice started from the "Ask for a change" box (and the one that applies a held change) went out WITHOUT the
/// colour mix chosen on the same screen, so it would have printed one colour. Both now carry the mix and one filament per slot,
/// exactly as the Slice button does; with mixing off they are the plain bodies the hub accepted.
/// MUTANT: drop `slice_mix::attach` from `ask_in` or from `apply_in`.
#[tokio::test]
async fn an_ask_and_an_apply_carry_the_colour_mix_chosen_on_this_screen() {
    let w = world_with("ask-mix", slice_ask_handler(SliceAskHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let model = model_of_fixture();
    let req = asking_req();
    let plate = slice_plate::PlateInput { options: slice_plate::PlateOptions { orient: true, ..Default::default() }, known_count: None };
    {
        let mut h = state.slice_mix.lock().unwrap();
        h.sync(&model, &req.printer_id);
        let reel = |n: i64, c: &str| slice_mix::Loaded { number: n, colour: Some(c.to_string()), material: Some("PLA".to_string()), name: None, tray: None, place: None };
        h.set_loaded(Some(vec![reel(1, "#FFFFFF"), reel(2, "#1E88E5")]));
        assert!(h.change(&slice_mix::Change::On).is_none());
        h.change(&slice_mix::Change::Share { index: 0, value: 70.0 });
    }
    let expected = serde_json::json!([{"components": [1, 2], "ratio": [70.0, 30.0], "gradient": null, "fine_layers": false, "apply_to": "model"}]);
    let done = slice_ask::ask_in(&state, &model, &req, &slicer_settings::Edits::new(), Some(&plate), "make this stronger", None).await.expect("asked");
    let ask = ask_writes(&w)[0].2.clone();
    assert_eq!(ask["mix"], expected, "the ask slices, so it carries the mix: {ask}");
    assert_eq!(ask["mix_compare"], serde_json::json!(true));
    assert_eq!(ask["filament"], serde_json::json!([req.filament, req.filament]), "one filament per reported slot");
    let mut rest = ask.clone();
    let mut plain = saw()["ask_body"].clone();
    for k in ["mix", "mix_compare", "filament"] {
        rest.as_object_mut().unwrap().remove(k);
        plain.as_object_mut().unwrap().remove(k);
    }
    assert_eq!(rest, plain, "everything else is the plain ask, untouched");

    slice_ask::apply_in(&state, &model, &req, &done.edits, None, &done.asked, "machine_start_gcode").await.expect("applied");
    let apply = ask_writes(&w)[1].2.clone();
    assert_eq!(apply["mix"], expected, "applying a held change slices too: {apply}");
    assert_eq!(apply["filament"], serde_json::json!([req.filament, req.filament]));

    // Off: the plain bodies again.
    state.slice_mix.lock().unwrap().change(&slice_mix::Change::Off);
    slice_ask::ask_in(&state, &model, &req, &slicer_settings::Edits::new(), Some(&plate), "make this stronger", None).await.expect("asked again");
    assert_eq!(ask_writes(&w)[2].2, saw()["ask_body"]);
    ask_routes_only(&w);
}

/// THE DEFECT (slice 12f): a refused apply used to show only the headline. The hub's per-setting lines, which say WHICH
/// setting was refused and why, reach the customer verbatim and in the hub's order, under that headline.
/// MUTANT: drop `rejected` in `hub::refusal`, or sort / reword the lines.
#[tokio::test]
async fn a_refused_apply_shows_which_settings_the_hub_refused_and_why_in_its_own_words() {
    let w = world_with("ask-apply-refused", slice_ask_handler(SliceAskHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let done = slice_ask::ask_in(&state, &model_of_fixture(), &asking_req(), &slicer_settings::Edits::new(), None, "make this stronger", None).await.unwrap();
    let w = world_with("ask-apply-refused-2", slice_ask_handler(SliceAskHub { refuse_slice: true, ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = slice_ask::apply_in(&state, &model_of_fixture(), &asking_req(), &done.edits, None, &done.asked, "machine_start_gcode")
        .await
        .unwrap_err();
    let lines: Vec<&str> = e.lines().collect();
    assert_eq!(
        lines,
        vec![
            "Some requested changes were refused. Fix or remove them and try again.",
            "Wall loops is locked, so it cannot be changed. Unlock it first if you want it to change.",
            "Sparse infill density is not something the assistant may change on this printer.",
        ],
        "{e}"
    );
    ask_routes_only(&w);
}

#[tokio::test]
async fn the_plan_card_reads_the_hubs_plan_and_a_404_is_a_calm_note_not_an_error() {
    let w = world_with("ask-plan", slice_ask_handler(SliceAskHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let a = saw();
    // A job that changed settings: the card.
    match slice_ask::plan_in(&state, a["ask_job"]["job_id"].as_str().unwrap()).await.unwrap() {
        slice_ask::PlanView::Card { title, deltas, changes_label, changes, .. } => {
            assert_eq!(title, "What your changes did");
            assert_eq!(deltas, "No change to print time or filament.");
            assert_eq!(changes_label, "2 settings changed");
            assert_eq!(changes[0].label, "Wall count");
        }
        other => panic!("{other:?}"),
    }
    // A job that changed none: the hub's 404 sentence, said plainly.
    match slice_ask::plan_in(&state, a["plain_job"]["job_id"].as_str().unwrap()).await.unwrap() {
        slice_ask::PlanView::Note { text } => assert_eq!(text, "This slice changed no settings, so there is nothing to compare."),
        other => panic!("{other:?}"),
    }
    // A job the hub has forgotten: its reason, quoted.
    match slice_ask::plan_in(&state, "nosuchjob").await.unwrap() {
        slice_ask::PlanView::Note { text } => assert_eq!(text, "Couldn't show what your changes did: No such slicing job."),
        other => panic!("{other:?}"),
    }
    assert!(ask_writes(&w).is_empty(), "looking at a plan writes nothing: {:?}", ask_writes(&w));
    ask_routes_only(&w);

    let w = world_with("ask-plan-old", slice_ask_handler(SliceAskHub { no_plan_route: true, ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    match slice_ask::plan_in(&state, "anything").await.unwrap() {
        slice_ask::PlanView::Note { text } => assert_eq!(text, "This hub can't show what changes did yet. Update the PrinterPilot hub on your Mac."),
        other => panic!("{other:?}"),
    }
}

/// The finished slice tells the screen whether to ask for a plan, and how many plates the file has.
#[tokio::test]
async fn a_finished_slice_says_whether_a_plan_is_owed_and_how_many_plates_there_are() {
    let w = world_with("ask-done", slice_ask_handler(SliceAskHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    match slicing_job_in(&state, "any", "Acme A1").await.unwrap() {
        slicing::JobView::Done { plan_expected, plate_count, .. } => {
            assert!(plan_expected, "the job carried setting changes and has a plan");
            assert_eq!(plate_count, Some(1));
        }
        other => panic!("{other:?}"),
    }
}
