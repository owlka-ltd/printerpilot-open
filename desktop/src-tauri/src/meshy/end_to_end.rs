// "Use your Meshy account", end to end through the real command bodies, a real (fake) hub and the real client. Included from
// `lib.rs`'s test module so it can use its fixtures (`paired_state`, `World`). No real Meshy and no real hub. The desktop
// takes no key, so the fake hub has no key route at all: a request to one would be a 404 AND would be caught below.

#[derive(Default)]
struct MeshyHub {
    /// What the hub's own store says: a key is held (set by the owner, never by this app).
    available: bool,
    polls: usize,
}

fn meshy_key_route() -> String {
    ["/v1/meshy/", "key"].concat()
}

fn meshy_handler(hub: Arc<Mutex<MeshyHub>>, job_route_status: u16) -> relay::fake::Handler {
    use serde_json::json;
    let job = |state: &str, stage: &str, progress: Option<i64>| {
        json!({"id": "mj-1", "state": state, "stage": stage, "message": if state == "done" { "It is in your Library." } else { "Meshy is building the 3D shape, 42% done. This takes a few minutes; you can leave this screen." },
               "prompt": "A small dragon", "progress": progress, "credits": if state == "done" { json!(20) } else { json!(null) },
               "elapsed_s": 30, "library_id": if state == "done" { json!("lib-7") } else { json!(null) },
               "printability": if state == "done" { json!({"ready": false, "summary": "Nothing found that would stop it.", "checks": [{"status": "pass", "check": "watertight", "sentence": "The surface is sealed."}], "bed_note": null, "measured": {"size_mm": [40.0, 32.0, 60.0], "triangles": 900, "volume_cm3": 3.0}}) } else { json!(null) },
               "error": null})
    };
    Arc::new(move |method, path, _q, body| {
        let mut h = hub.lock().unwrap();
        match (method, path) {
            ("POST", "/v1/meshy/generate") if body["prompt"] == "refuse me" => (
                402,
                json!({"reason": "Insufficient credits on your Meshy account.", "fix": "Top up on meshy.ai, then try again.", "meshy_said": "Not enough credits"}),
            ),
            ("POST", "/v1/meshy/generate") => (202, job("running", "queued", Some(0))),
            ("GET", "/v1/meshy/jobs") => (200, json!({"jobs": [job("running", "generating", Some(42))], "available": h.available})),
            ("GET", "/v1/meshy/jobs/mj-1") if job_route_status != 200 => (job_route_status, json!({"reason": "boom"})),
            ("GET", "/v1/meshy/jobs/mj-1") => {
                h.polls += 1;
                if h.polls < 2 { (200, job("running", "generating", Some(42))) } else { (200, job("done", "done", Some(100))) }
            }
            ("GET", "/v1/meshy/jobs/gone") => (404, json!({"reason": "No such Meshy job.", "fix": "It may be older than the hub keeps."})),
            ("GET", "/v1/library") => (200, json!({"items": [{"id": "lib-7", "name": "a-small-dragon.stl", "path": "/hub/PrinterPilot/a-small-dragon.stl", "kind": "file"}]})),
            ("GET", "/v1/printers") => (200, json!([{"id": "u1", "name": "Snapmaker U1"}])),
            _ => (404, json!({"reason": "no such route", "fix": ""})),
        }
    })
}

async fn meshy_world(name: &str, job_route_status: u16) -> (World, AppState, Arc<Mutex<MeshyHub>>) {
    let hub_state = Arc::new(Mutex::new(MeshyHub { available: true, polls: 0 }));
    let relay = FakeRelay::start().await;
    let hub = FakeHub::start(&relay.url, HubBehaviour { answer_pairs: true, delay: Duration::ZERO, handler: meshy_handler(hub_state.clone(), job_route_status) }).await;
    relay.register_code(CODE, &hub.deeplink(&relay.url, &hub.secret));
    let root = scratch(name);
    let w = World { relay, hub, tokens: root.join("no-hub-here").join("tokens.json"), app_dir: root.join("app") };
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    (w, state, hub_state)
}

fn meshy_requests(w: &World) -> Vec<(String, String, serde_json::Value)> {
    ran(w).into_iter().filter(|(_, p, _)| p.starts_with("/v1/meshy/")).collect()
}

/// GENERATE, WATCH AND SEE, with the exact requests, and no request to the key route at any point.
/// MUTANT: the poll path is not `/jobs/{id}`; `meshy_start_in` leaves the printer out; any call is made to the key route.
#[tokio::test]
async fn generate_watch_and_see_send_exactly_these_requests_and_nothing_goes_near_the_key() {
    let (w, state, _) = meshy_world("meshy-journey", 200).await;
    assert!(meshy_available_in(&state).await);
    let home = make_home_in(&state).await;
    assert!(home.doors.iter().flat_map(|d| &d.options).any(|o| o.id == "meshy"));
    let form = meshy_form_in(&state).await;
    assert_eq!(form.default_printer.as_deref(), Some("u1"));

    let started = meshy_start_in(&state, " A small dragon ", Some("u1")).await;
    assert_eq!((started.phase, started.id.as_str()), ("running", "mj-1"));
    let first = meshy_poll_in(&state, "mj-1", "A small dragon", 0, 0).await;
    assert_eq!((first.job.as_ref().unwrap().phase, first.again_in_ms), ("running", Some(meshy::POLL_MS)));
    let last = meshy_poll_in(&state, "mj-1", "A small dragon", 0, first.asks).await;
    let done = last.job.unwrap().done.expect("done view");
    assert_eq!(last.again_in_ms, None);
    assert_eq!(done.picture_path.as_deref(), Some("/hub/PrinterPilot/a-small-dragon.stl"), "the model's own picture is addressed by its Library file");

    let got = meshy_requests(&w);
    let line = |m: &str, p: &str| (m.to_string(), p.to_string());
    assert_eq!(
        got.iter().map(|(m, p, _)| (m.clone(), p.clone())).collect::<Vec<_>>(),
        vec![
            line("GET", "/v1/meshy/jobs"), // meshy_available_in
            line("GET", "/v1/meshy/jobs"), // make_home_in
            line("POST", "/v1/meshy/generate"),
            line("GET", "/v1/meshy/jobs/mj-1"),
            line("GET", "/v1/meshy/jobs/mj-1"),
        ]
    );
    assert_eq!(got[2].2, serde_json::json!({"prompt": "A small dragon", "printer": "u1"}));
    assert!(ran(&w).iter().all(|(_, p, _)| !p.starts_with(&meshy_key_route())), "the key route was reached");
    assert!(ran(&w).iter().all(|(m, p, _)| m == "GET" || p == "/v1/meshy/generate"), "only generate writes");
    assert!(ran(&w).iter().all(|(_, p, _)| !p.contains("/commands")), "no printer command");
}

/// THE DOOR IS ABSENT unless the hub says it holds a key: false, a hub without the field, and an unreachable hub all hide it.
/// MUTANT: `meshy_available_in` returns true for a missing field or an error; `make_home_in` ignores it.
#[tokio::test]
async fn the_meshy_door_is_absent_unless_the_hub_says_available() {
    let (w, state, hub) = meshy_world("meshy-door", 200).await;
    hub.lock().unwrap().available = false;
    let home = make_home_in(&state).await;
    assert!(home.doors.iter().flat_map(|d| &d.options).all(|o| o.id != "meshy"), "no card, no option");
    assert!(!serde_json::to_string(&home).unwrap().to_lowercase().contains("meshy"), "nothing of it is left to draw");
    assert!(!meshy_available_in(&state).await);
    assert!(ran(&w).iter().all(|(_, p, _)| !p.starts_with(&meshy_key_route())));

    // A hub from before the field: jobs, but no `available`.
    let relay = FakeRelay::start().await;
    let handler: relay::fake::Handler = Arc::new(|_m, p, _q, _b| match p {
        "/v1/meshy/jobs" => (200, serde_json::json!({"jobs": []})),
        _ => (404, serde_json::json!("404: Not Found")),
    });
    let hub2 = FakeHub::start(&relay.url, HubBehaviour { answer_pairs: true, delay: Duration::ZERO, handler }).await;
    relay.register_code(CODE, &hub2.deeplink(&relay.url, &hub2.secret));
    let root = scratch("meshy-door-old");
    let w2 = World { relay, hub: hub2, tokens: root.join("no-hub-here").join("tokens.json"), app_dir: root.join("app") };
    let state2 = paired_state(&w2, "http://127.0.0.1:1").await;
    assert!(!meshy_available_in(&state2).await);
    assert!(make_home_in(&state2).await.doors.iter().flat_map(|d| &d.options).all(|o| o.id != "meshy"));
}

/// A description over the limit never reaches the hub, and a hub that says no (here: no credits) shows its sentence and
/// Meshy's words, and offers to change the description.
#[tokio::test]
async fn a_description_over_the_limit_is_stopped_here_and_a_hub_refusal_is_shown_whole_with_meshys_words() {
    let (w, state, _) = meshy_world("meshy-refuse", 200).await;
    let long = meshy_start_in(&state, &"x".repeat(801), None).await;
    assert_eq!(long.phase, "failed");
    assert!(long.failed.unwrap().reason.starts_with("That description is too long (801 characters"));
    assert!(meshy_requests(&w).is_empty());
    let refused = meshy_start_in(&state, "refuse me", Some("u1")).await;
    assert_eq!(refused.phase, "failed");
    let f = refused.failed.unwrap();
    assert_eq!((f.reason.as_str(), f.fix.as_str()), ("Insufficient credits on your Meshy account.", "Top up on meshy.ai, then try again."));
    assert_eq!(f.meshy_said, "Meshy said: \u{201C}Not enough credits\u{201D}");
    assert_eq!(refused.prompt, "refuse me", "what was typed is kept");
    assert_eq!(meshy_requests(&w).len(), 1);
}

/// Eight asks that get nothing back are lost touch; a job the hub no longer has is "not made", with the hub's words.
#[tokio::test]
async fn a_hub_that_stops_answering_is_lost_touch_after_the_patience_and_a_forgotten_job_is_not_made() {
    let (_w, state, _) = meshy_world("meshy-lost", 500).await;
    let mut misses = 0;
    let mut last = None;
    for asks in 0..8 {
        let p = meshy_poll_in(&state, "mj-1", "A small dragon", misses, asks).await;
        misses = p.misses;
        last = Some(p);
    }
    let last = last.unwrap();
    assert_eq!(last.lost.unwrap().title, "Lost touch with your Mac");
    assert!(last.job.is_none() && last.again_in_ms.is_none());
    let gone = meshy_poll_in(&state, "gone", "x", 0, 0).await;
    assert_eq!(gone.job.unwrap().failed.unwrap().reason, "No such Meshy job.");
}

/// A job already running on the hub is found on opening. A READ.
#[tokio::test]
async fn opening_finds_a_job_already_running_on_the_hub() {
    let (w, state, _) = meshy_world("meshy-resume", 200).await;
    let v = meshy_resume_in(&state).await.expect("a running job");
    assert_eq!((v.phase, v.prompt.as_str(), v.progress), ("running", "A small dragon", Some(42)));
    assert!(ran(&w).iter().all(|(m, _, _)| m == "GET"));
}
