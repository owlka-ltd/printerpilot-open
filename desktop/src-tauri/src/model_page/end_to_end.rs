// The model page, end to end through a real (fake) hub and the real client. Included from `lib.rs`'s test module after
// `make/end_to_end.rs`, whose `prepare_handler` (the hub's own recorded answers) it reuses. No printer, no live hub.

fn model_page_handler() -> relay::fake::Handler {
    use serde_json::json;
    let prep = prepare_handler();
    let kept: Arc<std::sync::Mutex<Option<serde_json::Value>>> = Arc::new(std::sync::Mutex::new(None));
    Arc::new(move |method, path, query, body| match (method, path) {
        ("GET", "/v1/model-page") => match kept.lock().unwrap().clone() {
            Some(doc) => (200, doc),
            None => (404, json!({"reason": "Nothing kept for this model.", "fix": ""})),
        },
        ("PUT", "/v1/model-page") => {
            let doc = json!({"key": body["key"], "state": body["state"], "updated_ts": 1.0, "updated_at": "2025-02-02T21:40:00Z"});
            *kept.lock().unwrap() = Some(doc.clone());
            (200, doc)
        }
        ("POST", p) if p.starts_with("/v1/slicer/jobs/") && p.ends_with("/cancel") => (200, json!({"job_id": "orca-1", "state": "cancelled"})),
        ("GET", "/v1/printers/u1") => (200, json!({"id": "u1", "name": "Snapmaker U1", "brand": "Snapmaker", "online": true, "state": "idle",
            "capabilities": ["start"], "materials": [{"tool": 0, "colour_hex": "#F4F4F1", "type": "PLA"}, {"tool": 1, "colour_hex": "#D63A3A", "type": "PLA"}],
            "cameras": [{"id": "u1-cam"}]})),
        _ => prep(method, path, query, body),
    })
}

fn model_page_slices(w: &World) -> usize {
    ran(w).iter().filter(|(m, p, _)| m == "POST" && (p.ends_with("/slice") || p.starts_with("/v1/slicer/"))).count()
}

/// KEEP, READ BACK, INSPECT, SLICE ONCE, QUEUE. Nothing slices before the press; a second press returns the same run; the
/// apply says `slice: false` with the confirmed colours; the queue names THIS printer; no route reaches a printer's
/// command route. MUTANT: have `model_page_slice_in` start a second run, or send `"slice": true` -> this fails.
#[tokio::test]
async fn the_model_page_reads_until_slice_slices_once_and_queues_on_the_chosen_printer() {
    use serde_json::json;
    let w = world_with("model-page", model_page_handler()).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let path = model("Dragon Egg.3mf");

    assert_eq!(model_page_get_in(&state, &path).await.unwrap(), None, "nothing kept: step 1");
    assert!(model_page_put_in(&state, &path, &json!({"step": "settings", "printer_id": "u1"})).await.unwrap());
    let kept = model_page_get_in(&state, &path).await.unwrap().expect("kept on the hub");
    assert_eq!(kept.state["step"], "settings", "the phone (or this Mac) picks up where it left off");

    let l = model_page_loaded_in(&state, "u1").await.unwrap();
    assert_eq!(l.heads.len(), 2);
    let i = model_page_inspect_in(&state, &path).await.unwrap();
    assert_eq!(i.colours.len(), 4);
    assert_eq!(model_page_slices(&w), 0, "opening, keeping, reading and inspecting slice nothing");

    let ask = model_page::Ask {
        path: path.clone(),
        name: "Dragon Egg".into(),
        printer_id: "u1".into(),
        printer_name: "Snapmaker U1".into(),
        colour_map: Some(std::collections::BTreeMap::from([("1".into(), 0), ("2".into(), 1), ("3".into(), 2), ("4".into(), 3)])),
        told: false,
        copies: 1,
        ..Default::default()
    };
    let v = model_page_slice_in(&state, ask.clone()).await.unwrap();
    assert_eq!(v.stage, "preparing");
    let again = model_page_slice_in(&state, ask).await.unwrap();
    assert_eq!(again.run, v.run, "a second press is the same run");
    let applies: Vec<serde_json::Value> = posts(&w).into_iter().filter(|(p, _)| p == "/v1/adapt/apply").map(|(_, b)| b).collect();
    assert_eq!(applies, vec![json!({"path": path, "printer": "u1", "colour_map": {"1": 0, "2": 1, "3": 2, "4": 3}, "slice": false})]);
    assert_eq!(model_page_slices(&w), 0);

    let mut done = None;
    for _ in 0..6 {
        let p = model_page_poll_in(&state, v.run).await.unwrap();
        if p.stage == "done" {
            done = Some(p);
            break;
        }
    }
    let done = done.expect("the run finished");
    assert_eq!(model_page_slices(&w), 1, "exactly one slice");
    let preview = done.preview.unwrap();
    assert_eq!(preview.sliced_job, "030ecf47fa58");
    // More polls after it is done ask nothing more of the hub.
    let before = ran(&w).len();
    model_page_poll_in(&state, v.run).await.unwrap();
    assert_eq!(ran(&w).len(), before);

    let job = preview.sliced_job.clone();
    let (j, p) = (job.clone(), "u1".to_string());
    let answer = with_hub(&state, move |h| {
        let (j, p) = (j.clone(), p.clone());
        async move { h.queue_add_for(&j, &p).await }
    })
    .await
    .unwrap();
    assert_eq!(model_page::queued(&answer, "Snapmaker U1").unwrap().entry_id, "01M5CD642XWG63Z3VZDJS7ENHQ");
    assert_eq!(posts(&w).last().unwrap(), &("/v1/queue".to_string(), json!({"adapt_job": job, "printer": "u1"})));
    for (m, p, _) in ran(&w) {
        assert!(!p.contains("/commands") && !p.ends_with("/start"), "the model page reached {m} {p}");
    }
}

/// CANCEL STOPS THE REAL SLICER: the one request is `POST /v1/slicer/jobs/{the slicer job}/cancel`, and the run is dropped.
#[tokio::test]
async fn cancel_asks_the_hub_to_stop_the_slicer_job_and_nothing_else() {
    let w = world_with("model-page-cancel", model_page_handler()).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let mut run = model_page::Run::new(model_page::Ask { path: "/x/cancel-me.3mf".into(), ..Default::default() }, "a1".into());
    run.stage = model_page::Stage::Slicing { job: "a2".into() };
    run.slicer_job = Some("orca-1".into());
    let id = model_page::hold(run);
    let before = ran(&w).len();
    let v = model_page_cancel_in(&state, id).await;
    assert_eq!(v.stage, "cancelled");
    assert_eq!(v.line.as_deref(), Some(model_page::CANCELLED));
    let sent: Vec<_> = ran(&w).into_iter().skip(before).map(|(m, p, _)| (m, p)).collect();
    assert_eq!(sent, vec![("POST".to_string(), "/v1/slicer/jobs/orca-1/cancel".to_string())]);
    assert!(model_page::with_run(id, |_| ()).is_none(), "the run is gone");
}
