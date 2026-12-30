// The Make tab's Prepare flow, end to end through a real (fake) hub and the real client. Included from `lib.rs`'s test
// module so it can use its fixtures (`world_with`, `paired_state`, `ran`, `posts`, `raw_hub`, `direct_state`). Every
// answer is the hub's own (`prepare_wire.json`, from `make-prepare-fixture.py`). No real printer, no live hub.

const PREP_WIRE: &str = include_str!("../../tests/fixtures/prepare_wire.json");

fn pw() -> serde_json::Value {
    serde_json::from_str(PREP_WIRE).unwrap()
}

fn file_of(body: &serde_json::Value) -> String {
    body["path"].as_str().unwrap_or("").rsplit('/').next().unwrap_or("").to_string()
}

/// A hub that answers the Prepare routes with the hub's own recorded answers.
fn prepare_handler() -> relay::fake::Handler {
    use serde_json::json;
    let w = pw();
    let prepared = w["job_prepared"]["job_id"].as_str().unwrap().to_string();
    let sliced = w["job_sliced"]["job_id"].as_str().unwrap().to_string();
    Arc::new(move |method, path, _query, body| {
        let answer = |k: &str| (w[k]["status"].as_u64().unwrap() as u16, w[k]["body"].clone());
        match (method, path) {
            ("POST", "/v1/adapt/inspect") => match file_of(body).as_str() {
                "Dragon Egg.3mf" => answer("inspect_four"),
                "unknown.3mf" => answer("inspect_unknown"),
                "two.3mf" => answer("inspect_two_loaded"),
                "single.3mf" => answer("inspect_one_colour"),
                "Benchy.stl" => answer("inspect_stl"),
                "Lighthouse.3mf" => answer("inspect_tall"),
                "nowhere.3mf" => answer("inspect_bad_path"),
                // aiohttp's own answer for a route a hub does not have: plain text, no `reason`.
                _ => (404, json!("404: Not Found")),
            },
            ("POST", "/v1/adapt/apply") => match (file_of(body).as_str(), body["printer"].as_str(), body["option"].as_str()) {
                ("Lighthouse.3mf", Some("u1"), None) => (202, w["job_refused"].clone()),
                (_, Some("max"), Some("one_colour")) => (202, w["job_one_colour"].clone()),
                (_, Some("u1"), None) => (202, w["apply_accepted"].clone()),
                _ => answer("apply_bad_option"),
            },
            ("GET", p) if p == format!("/v1/adapt/jobs/{prepared}") => (200, w["job_prepared"].clone()),
            ("GET", p) if p == format!("/v1/adapt/jobs/{sliced}") => (200, w["job_sliced"].clone()),
            ("GET", p) if p.starts_with("/v1/adapt/jobs/") => answer("job_gone"),
            ("POST", p) if p == format!("/v1/adapt/jobs/{prepared}/slice") => (202, w["slice_accepted"].clone()),
            ("POST", p) if p.starts_with("/v1/adapt/jobs/") && p.ends_with("/slice") => answer("slice_gone"),
            ("POST", "/v1/adapt/copies") => match (body["adapt_job"].as_str(), body["count"].as_u64(), body["fill"].as_bool()) {
                (Some(j), _, _) if j != prepared => answer("copies_gone"),
                (_, _, Some(true)) => answer("copies_fill"),
                (_, Some(400), _) => answer("copies_too_many"),
                (_, Some(1), _) => answer("copies_one"),
                _ => answer("copies_two"),
            },
            ("POST", "/v1/queue") if body["adapt_job"].as_str() == Some(sliced.as_str()) => answer("queue_add_sliced"),
            ("POST", "/v1/queue") => answer("queue_add_prepared"),
            _ => (404, json!({"reason": "no such route", "fix": ""})),
        }
    })
}

fn model(name: &str) -> String {
    format!("/Users/alex/Documents/PrinterPilot/{name}")
}

/// THE ROUTE TABLE: nothing in the Prepare flow reaches a printer, a printer's command route, or the slicer directly.
fn prepare_routes_only(w: &World) {
    for (m, p, _) in ran(w) {
        let ok = p.starts_with("/v1/adapt/") || (m == "POST" && p == "/v1/queue");
        assert!(ok, "the Prepare flow reached {m} {p}");
    }
}

fn slices(w: &World) -> usize {
    ran(w).iter().filter(|(_, p, _)| p.ends_with("/slice") || p.starts_with("/v1/slicer/")).count()
}

async fn poll_until_settled(state: &AppState, id: u64) -> make::MakeView {
    for _ in 0..10 {
        let v = make::poll_in(state, id).await.unwrap();
        if v.phase != "working" && v.plan.as_ref().map_or(true, |p| p.slicing.is_none()) {
            return v;
        }
    }
    panic!("the job never settled");
}

/// OPEN, ASK, ANSWER, PREPARE, COPIES -- AND NO SLICE UNTIL THE PRESS. Every body is the phone's for the same inputs.
/// MUTANT: make `apply_body` send `"slice": true`, or call `slice_in` from `polled`, and the route-table checks fail.
#[tokio::test]
async fn prepare_sends_the_phones_bodies_and_nothing_slices_until_slice_it_is_pressed() {
    use serde_json::json;
    let w = world_with("make-prep", prepare_handler()).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let path = model("Dragon Egg.3mf");

    let v = make::open_in(&state, &path, "Dragon Egg").await.unwrap();
    assert_eq!(v.phase, "offer");
    assert_eq!(posts(&w), [("/v1/adapt/inspect".to_string(), json!({"path": path}))]);

    // Choosing the U1 ASKS (it has four colours loaded and the file uses four): nothing is sent.
    let v = make::press_in(&state, v.session, "u1|").await.unwrap();
    assert_eq!(v.colour.as_ref().unwrap().mode, "suggestion");
    assert_eq!(posts(&w).len(), 1, "a question is not an apply");

    // He takes the suggestion: one apply, `slice: false`, the map as shown, not marked as told.
    let v = make::colour_in(&state, v.session, "suggested").await.unwrap();
    assert_eq!(v.phase, "working");
    assert_eq!(
        posts(&w)[1],
        ("/v1/adapt/apply".to_string(), json!({"path": path, "printer": "u1", "colour_map": {"1": 0, "2": 1, "3": 2, "4": 3}, "slice": false}))
    );
    let v = poll_until_settled(&state, v.session).await;
    let plan = v.plan.as_ref().expect("the prepared plan");
    assert!(plan.prepared && plan.can_slice);
    assert_eq!(plan.picture.path.as_deref(), Some(path.as_str()));
    assert_eq!(slices(&w), 0, "preparing must not slice");

    // Copies on the prepared plate: the phone's body, the hub's sentence, still no slice.
    let job = pw()["job_prepared"]["job_id"].as_str().unwrap().to_string();
    let v = make::copies_in(&state, v.session, Some(2), false).await.unwrap();
    assert_eq!(posts(&w).last().unwrap(), &("/v1/adapt/copies".to_string(), json!({"adapt_job": job, "count": 2})));
    assert_eq!(v.plan.as_ref().unwrap().copies.as_ref().unwrap().label, "2 copies");
    let v = make::copies_in(&state, v.session, None, true).await.unwrap();
    assert_eq!(posts(&w).last().unwrap(), &("/v1/adapt/copies".to_string(), json!({"adapt_job": job, "fill": true})));
    assert_eq!(v.plan.as_ref().unwrap().copies.as_ref().unwrap().placed, 81);
    // Polling a settled plan, and the queue on a PREPARED file, send nothing new and slice nothing.
    let before = ran(&w).len();
    make::poll_in(&state, v.session).await.unwrap();
    make::queue_in(&state, v.session, None, None).await.unwrap();
    assert_eq!(ran(&w).len(), before, "nothing is asked of the hub with nothing to wait on, and a prepared file is not queued");
    assert_eq!(slices(&w), 0);

    // THE PRESS. Exactly one request to the prepared job's own slice route, with an empty body.
    let v = make::slice_in(&state, v.session).await.unwrap();
    assert_eq!(slices(&w), 1);
    assert_eq!(posts(&w).last().unwrap(), &(format!("/v1/adapt/jobs/{job}/slice"), json!({})));
    assert!(v.plan.as_ref().unwrap().slicing.is_some());
    let v = poll_until_settled(&state, v.session).await;
    let plan = v.plan.unwrap();
    assert_eq!(plan.title, "Ready for your U1");
    assert!(!plan.can_slice);
    assert_eq!(slices(&w), 1, "slicing once is once");

    // The queue takes the SLICED job, by id, and starts nothing.
    let sliced = pw()["job_sliced"]["job_id"].as_str().unwrap().to_string();
    let v = make::queue_in(&state, v.session, None, None).await.unwrap();
    assert_eq!(posts(&w).last().unwrap(), &("/v1/queue".to_string(), json!({"adapt_job": sliced})));
    assert!(v.plan.unwrap().queue.unwrap().done);
    prepare_routes_only(&w);
}

/// The one-extruder Max: the question, then "one colour", which is exactly `option: one_colour`. And a hand map is told.
#[tokio::test]
async fn the_shortfall_answer_and_a_hand_map_reach_the_hub_as_the_phone_sends_them() {
    use serde_json::json;
    let w = world_with("make-short", prepare_handler()).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let path = model("Dragon Egg.3mf");
    let v = make::open_in(&state, &path, "Dragon Egg").await.unwrap();
    let v = make::press_in(&state, v.session, "max|").await.unwrap();
    let c = v.colour.as_ref().unwrap();
    assert_eq!(c.sentence.as_deref(), Some("This uses 4 colours. Your SV08 Max prints one colour at a time."));
    assert_eq!(posts(&w).len(), 1);
    let v = make::colour_in(&state, v.session, "one_colour").await.unwrap();
    assert_eq!(posts(&w)[1].1, json!({"path": path, "printer": "max", "option": "one_colour", "slice": false}));
    assert_eq!(v.phase, "plan", "the hub's settled answer is the plan");

    // The U1 sorted by hand: what is on screen, marked as told.
    let v = make::open_in(&state, &path, "Dragon Egg").await.unwrap();
    let id = v.session;
    make::press_in(&state, id, "u1|").await.unwrap();
    make::colour_in(&state, id, "hand").await.unwrap();
    make::hand_in(id, 1, 3).unwrap();
    make::hand_in(id, 4, 0).unwrap();
    make::colour_in(&state, id, "hand_open").await.unwrap();
    assert_eq!(
        posts(&w).last().unwrap().1,
        json!({"path": path, "printer": "u1", "colour_map": {"1": 3, "2": 1, "3": 2, "4": 0}, "slice": false, "colour_map_told": true})
    );
    // Try again repeats the same answer, colour map and all.
    make::retry_in(&state, id).await.unwrap();
    assert_eq!(posts(&w).last().unwrap().1["colour_map_told"], json!(true));
    assert_eq!(slices(&w), 0);
    prepare_routes_only(&w);
}

/// REFUSALS VERBATIM, from each route, and an old hub is "nothing to offer", never an error.
#[tokio::test]
async fn every_refusal_is_the_hubs_own_sentence() {
    let w = world_with("make-refuse", prepare_handler()).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let words = |k: &str| {
        let b = &pw()[k]["body"];
        format!("{} {}", b["reason"].as_str().unwrap(), b["fix"].as_str().unwrap()).trim().to_string()
    };
    let v = make::open_in(&state, &model("nowhere.3mf"), "nowhere").await.unwrap();
    assert_eq!(v.failure.as_deref(), Some(words("inspect_bad_path").as_str()));
    let v = make::open_in(&state, &model("Older Hub.3mf"), "x").await.unwrap();
    assert_eq!((v.phase, v.unavailable.as_deref()), ("unavailable", Some(make::UNAVAILABLE)));
    // The engine's refusal for a model too tall for the U1, after the click.
    let v = make::open_in(&state, &model("Lighthouse.3mf"), "Lighthouse").await.unwrap();
    assert!(v.rows.iter().find(|r| r.printer_id == "u1").unwrap().actions.is_empty(), "the U1 offers nothing for it");
    let mut s = make::Session::new(&model("Lighthouse.3mf"), "Lighthouse");
    s.inspection = Some(make::Inspection {
        printers: vec![make::PrinterAnswer { id: "u1".into(), name: "U1".into(), status: Some("ready_to_adapt".into()), ..Default::default() }],
        ..Default::default()
    });
    s.phase = Some(make::Phase::Offer);
    let id = make::open_session(&s.path, &s.name);
    make::with_session(id, |x| *x = s).unwrap();
    let v = make::press_in(&state, id, "u1|").await.unwrap();
    assert_eq!(v.refusal.unwrap().sentence, "This is 340 mm tall and your U1 tops out at 335 mm.");
    assert_eq!(slices(&w), 0);
}

/// A file from this computer: the multipart the phone's share sheet sends, then the inspect on the path the hub gave.
/// Over the relay it is refused in words BEFORE anything is sent.
#[tokio::test]
async fn importing_a_file_sends_the_phones_multipart_then_opens_the_flow_and_never_over_the_relay() {
    let entry = pw()["library_add"]["body"].to_string();
    let inspect = pw()["inspect_four"]["body"].to_string();
    let (base, seen) = raw_hub(move |m, p| match (m, p) {
        ("POST", "/v1/library/models") => (201, entry.clone()),
        ("POST", "/v1/adapt/inspect") => (200, inspect.clone()),
        _ => (404, r#"{"reason":"no such route","fix":""}"#.to_string()),
    })
    .await;
    let state = direct_state(&base);
    let got = make::import_in(&state, "Dragon Egg.3mf", b"PK\x03\x04model".to_vec(), "desk-1").await.unwrap();
    assert_eq!(got.added_line, make::ADDED);
    assert_eq!(got.name, "Dragon Egg");
    assert_eq!(got.flow.as_ref().unwrap().phase, "offer");
    let seen = seen.lock().unwrap().clone();
    assert_eq!(seen.iter().map(|r| (r.method.as_str(), r.path.as_str())).collect::<Vec<_>>(),
        [("POST", "/v1/library/models"), ("POST", "/v1/adapt/inspect")]);
    let up = String::from_utf8_lossy(&seen[0].body).to_string();
    assert!(up.contains("name=\"metadata\"") && up.contains("\"client_id\":\"desk-1\"") && up.contains("\"kind\":\"file\""), "{up}");
    assert!(up.contains("filename=\"Dragon Egg.3mf\"") && up.contains("PK\u{3}\u{4}model"));
    let ct = seen[0].headers.iter().find(|(k, _)| k == "content-type").unwrap().1.clone();
    assert!(ct.starts_with("multipart/form-data; boundary="), "{ct}");
    let asked: serde_json::Value = serde_json::from_slice(&seen[1].body).unwrap();
    assert_eq!(asked, serde_json::json!({"path": pw()["library_add"]["body"]["path"]}));

    // Through the relay: the sentence, and the hub sees nothing.
    let w = world_with("make-import-relay", prepare_handler()).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = make::import_in(&state, "Dragon Egg.3mf", b"x".to_vec(), "desk-2").await.unwrap_err();
    assert_eq!(e, make::IMPORT_NEEDS_DIRECT);
    assert!(ran(&w).is_empty());
    // A G-code file is not imported at all.
    assert!(make::import_in(&state, "plate.gcode", b"G1".to_vec(), "desk-3").await.unwrap_err().contains("print it from Files"));
}

// ------------------------------------------------------------------------------------- how many fit on each printer

const COPY_FILE: &str = "Dragon Egg-u1-x3.3mf";

/// `prepare_handler` plus the three things the how-many-fit work adds: the READ-ONLY fits route, copies from a `path` +
/// `printer` (a new file), and (when `long`) a slice whose numbers are over a day and one reel.
fn fits_handler(long: bool) -> relay::fake::Handler {
    use serde_json::json;
    let inner = prepare_handler();
    let w = pw();
    let sliced = w["job_sliced"]["job_id"].as_str().unwrap().to_string();
    Arc::new(move |method, path, query, body| match (method, path) {
        ("POST", "/v1/adapt/fits") => match file_of(body).as_str() {
            "Dragon Egg.3mf" => (
                200,
                json!({"ok": true, "headline": "Fits 36 on the SV08 Max · 9 on the Snapmaker U1", "objects_per_copy": 1,
                       "estimate_note": "The time and weight come with Prepare, which slices the plate when you ask.",
                       "printers": [{"printer_id": "u1", "name": "Snapmaker U1", "fits": 9, "reason": null,
                                     "layout": [{"angle": 0, "x": 1, "y": 1, "polygon": [[0,0],[1,0],[1,1],[0,1]]}],
                                     "bed": {"polygon": [[0,0],[270,0],[270,270],[0,270]], "size_mm": [270, 270], "kept_clear": []},
                                     "kept_clear": [], "estimate": null, "long": false, "why_long": "", "suggest": null}]}),
            ),
            "many.3mf" => (422, json!({"reason": "That file has several plates.", "fix": "Split it first."})),
            _ => (404, json!("404: Not Found")),
        },
        ("POST", "/v1/adapt/copies") if body.get("path").is_some() => (
            200,
            json!({"ok": true, "placed": body["count"], "max_fit": 9, "filled": false, "path": format!("/hub/data/{COPY_FILE}"),
                   "headline": "3 copies on U1's 270 x 270 mm bed."}),
        ),
        ("POST", "/v1/adapt/copies") if body["count"].as_u64() == Some(34) => {
            (200, json!({"ok": true, "placed": 34, "max_fit": 81, "filled": false, "headline": "34 copies on U1's 270 x 270 mm bed."}))
        }
        ("POST", "/v1/adapt/inspect") if file_of(body) == COPY_FILE => (200, pw()["inspect_four"]["body"].clone()),
        ("GET", p) if long && p == format!("/v1/adapt/jobs/{sliced}") => {
            let mut j = w["job_sliced"].clone();
            j["result"]["numbers"]["time_s"] = json!(200000);
            j["result"]["numbers"]["filament_g"] = json!(1200.0);
            (200, j)
        }
        _ => inner(method, path, query, body),
    })
}

/// A READ: one body, `{path}`, nothing sliced, nothing prepared. An older hub is "show nothing"; a refusal is the hub's words.
/// MUTANT: send anything but `{path}`, call a route other than /v1/adapt/fits, or turn a reasonless 404 into `Some`.
#[tokio::test]
async fn how_many_fit_is_one_read_and_an_older_hub_shows_nothing() {
    use serde_json::json;
    let w = world_with("make-fits", fits_handler(false)).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let path = model("Dragon Egg.3mf");
    let v = make::fits_in(&state, &path).await.unwrap().expect("this hub has the route");
    assert_eq!(v.headline, "Fits 36 on the SV08 Max · 9 on the Snapmaker U1");
    assert_eq!((v.printers[0].fits, v.printers[0].copies.len(), v.printers[0].can_prepare), (9, 1, true));
    assert_eq!(ran(&w), [("POST".to_string(), "/v1/adapt/fits".to_string(), json!({"path": path}))]);
    assert_eq!(make::fits_in(&state, &model("old.3mf")).await.unwrap(), None, "an older hub: nothing");
    let refused = make::fits_in(&state, &model("many.3mf")).await.unwrap().unwrap();
    assert_eq!(refused.problem.as_deref(), Some("That file has several plates. Split it first."));
    assert_eq!(slices(&w), 0);
}

/// "Prepare 3 for the U1": the hub writes a NEW file for that printer, it is opened in Prepare, the colour question is
/// still asked, and nothing is sliced. The plate it made is then known to hold 3, so a long slice can offer fewer.
/// MUTANT: send the wrong printer or count, open the ORIGINAL path, or let the copies control come back on a made plate.
#[tokio::test]
async fn prepare_n_for_a_printer_opens_the_new_file_and_slices_nothing() {
    use serde_json::json;
    let w = world_with("make-fits-prep", fits_handler(false)).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let path = model("Dragon Egg.3mf");
    let v = make::prepare_copies_in(&state, &path, "Dragon Egg", "u1", 3).await.unwrap();
    let made = format!("/hub/data/{COPY_FILE}");
    assert_eq!(
        posts(&w),
        [
            ("/v1/adapt/copies".to_string(), json!({"path": path, "printer": "u1", "count": 3})),
            ("/v1/adapt/inspect".to_string(), json!({"path": made})),
        ]
    );
    assert_eq!((v.path.as_str(), v.name.as_str()), (made.as_str(), "Dragon Egg x3"));
    assert_eq!(v.colour.as_ref().map(|c| c.mode), Some("suggestion"), "the U1 still asks about its four colours");
    let v = make::colour_in(&state, v.session, "suggested").await.unwrap();
    assert_eq!(posts(&w).last().unwrap().1["path"], json!(made), "the apply is on the made file");
    let v = poll_until_settled(&state, v.session).await;
    assert!(v.plan.as_ref().unwrap().copies.is_none(), "asking for copies again would multiply the set");
    assert_eq!(slices(&w), 0);
    prepare_routes_only(&w);
}

/// A refusal from the hub is its own sentence, and no session is opened.
#[tokio::test]
async fn prepare_n_refused_by_the_hub_is_its_own_sentence() {
    use serde_json::json;
    let inner = fits_handler(false);
    let w = world_with(
        "make-fits-refused",
        Arc::new(move |m, p, q, b| {
            if m == "POST" && p == "/v1/adapt/copies" {
                return (422, json!({"reason": "Only 9 of the 12 copies fit on the U1's 270 x 270 mm bed.", "fix": "Ask for 9 or fewer.", "max_fit": 9}));
            }
            inner(m, p, q, b)
        }),
    )
    .await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = make::prepare_copies_in(&state, &model("Dragon Egg.3mf"), "Dragon Egg", "u1", 12).await.unwrap_err();
    assert_eq!(e, "Only 9 of the 12 copies fit on the U1's 270 x 270 mm bed. Ask for 9 or fewer.");
    assert_eq!(posts(&w).len(), 1, "no inspect of a file that was never made");
}

/// A sliced plate of 81 copies that is 56 h and 1,200 g: the notice says so and offers 34, and taking it puts the PREPARED
/// plate back with 34 copies, discarding the stale slice, and slices nothing new.
/// MUTANT: offer the wrong M, leave the stale sliced job in place, or slice again from `use_copies_in`.
#[tokio::test]
async fn a_long_sliced_plate_offers_fewer_and_taking_it_goes_back_to_the_prepared_plate() {
    use serde_json::json;
    let w = world_with("make-fits-long", fits_handler(true)).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let path = model("Dragon Egg.3mf");
    let v = make::open_in(&state, &path, "Dragon Egg").await.unwrap();
    let v = make::press_in(&state, v.session, "u1|").await.unwrap();
    let v = make::colour_in(&state, v.session, "suggested").await.unwrap();
    let id = v.session;
    poll_until_settled(&state, id).await;
    let v = make::copies_in(&state, id, None, true).await.unwrap();
    assert_eq!(v.plan.as_ref().unwrap().copies.as_ref().unwrap().placed, 81);
    make::slice_in(&state, id).await.unwrap();
    let v = poll_until_settled(&state, id).await;
    let long = v.plan.as_ref().unwrap().long_plate.clone().expect("56 h and 1,200 g is long");
    assert_eq!(long.sentence, "This plate is about 56 h / 1200 g.");
    // 200000 s / 81 = 2469 s each: 34 fit in a day. 1200 g / 81 = 14.8 g each: 64 fit in a reel. The smaller wins.
    assert_eq!((long.offer, long.offer_label.as_deref()), (Some(34), Some("Use 34 copies")));
    let sliced_before = slices(&w);

    let prepared = pw()["job_prepared"]["job_id"].as_str().unwrap().to_string();
    let v = make::use_copies_in(&state, id, 34).await.unwrap();
    assert!(posts(&w).contains(&("/v1/adapt/copies".to_string(), json!({"adapt_job": prepared, "count": 34}))));
    let plan = v.plan.unwrap();
    assert!(plan.prepared && plan.can_slice, "back to the prepared plate, not the stale slice");
    assert_eq!(plan.copies.unwrap().placed, 34);
    assert!(plan.long_plate.is_none());
    assert_eq!(slices(&w), sliced_before, "choosing fewer copies slices nothing");
    prepare_routes_only(&w);
}

/// With the copies count UNKNOWN (one copy), a long slice offers nothing.
#[tokio::test]
async fn a_long_slice_with_an_unknown_copies_count_offers_nothing() {
    let w = world_with("make-fits-unknown", fits_handler(true)).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let v = make::open_in(&state, &model("Dragon Egg.3mf"), "Dragon Egg").await.unwrap();
    let v = make::press_in(&state, v.session, "u1|").await.unwrap();
    let v = make::colour_in(&state, v.session, "suggested").await.unwrap();
    poll_until_settled(&state, v.session).await;
    make::slice_in(&state, v.session).await.unwrap();
    let v = poll_until_settled(&state, v.session).await;
    assert!(v.plan.unwrap().long_plate.is_none());
}
