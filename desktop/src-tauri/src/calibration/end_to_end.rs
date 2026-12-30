// Orca's calibration prints, end to end through a real (fake) hub and the real RELAY client. Included from `lib.rs`'s test
// module so it can use its fixtures (`world_with`, `paired_state`). Every answer is the hub's own (`calibration_wire.json`,
// from `make-calibration-fixture.py`: the hub's routes, its own `calibration.py`, its fake Orca).
//
// THE RULES PINNED HERE: opening the screen, choosing a filament and looking at a test send reads and nothing else; the
// Slice button sends exactly ONE `POST /v1/slicer/calibrations/{test}` with the exact body; polling reaches the result;
// a refusal reaches the customer in the hub's words; an old hub gets the too-old sentence; and NOTHING HERE EVER STARTS A
// PRINT, pauses one, cancels one or reaches a printer's command route. No real printer, no live hub, no key.

const CAL_WIRE: &str = include_str!("../../tests/fixtures/calibration_wire.json");

fn cw() -> serde_json::Value {
    serde_json::from_str(CAL_WIRE).unwrap()
}

#[derive(Clone, Default)]
struct CalHub {
    /// The hub is from before these routes: aiohttp's plain-text 404.
    old: bool,
    /// The hub refuses the start with its own 422 (a value it will not take).
    refuse_start: bool,
    /// How many polls answer "running" before the finished job.
    running_polls: usize,
    polls: Arc<std::sync::Mutex<usize>>,
}

fn cal_handler(cfg: CalHub) -> relay::fake::Handler {
    use serde_json::json;
    let c = cw();
    let job_id = c["jobs"]["running"]["job_id"].as_str().unwrap().to_string();
    Arc::new(move |method, path, query, body| {
        let plain_404 = (404, json!("404: Not Found"));
        let q = |k: &str| query.get(k).and_then(|v| v.as_str()).map(str::to_string);
        match (method, path) {
            ("GET", "/v1/slicer/presets") => (200, c["presets"].clone()),
            ("GET", "/v1/slicer/calibrations") if cfg.old => plain_404,
            ("GET", "/v1/slicer/calibrations") => match (q("printer").as_deref(), q("filament")) {
                (Some("mystery"), _) => (200, c["list_unprofiled_printer"]["body"].clone()),
                (Some("nope"), _) => (404, c["list_unknown_printer"]["body"].clone()),
                (Some(_), Some(_)) => (200, c["list_with_filament"]["body"].clone()),
                (Some(_), None) => (200, c["list_no_filament"]["body"].clone()),
                (None, _) => (422, c["list_no_printer"]["body"].clone()),
            },
            ("POST", p) if p.starts_with("/v1/slicer/calibrations/") && cfg.old => {
                let _ = p;
                plain_404
            }
            ("POST", p) if p.starts_with("/v1/slicer/calibrations/") && cfg.refuse_start => {
                (c["refused_bad_step"]["status"].as_u64().unwrap() as u16, c["refused_bad_step"]["body"].clone())
            }
            ("POST", "/v1/slicer/calibrations/temperature_tower") => (202, c["jobs"]["running"].clone()),
            ("GET", p) if p == format!("/v1/slicer/jobs/{job_id}") => {
                let mut n = cfg.polls.lock().unwrap();
                *n += 1;
                if *n <= cfg.running_polls {
                    (200, c["jobs"]["running"].clone())
                } else {
                    let mut done = c["jobs"]["done_temperature"].clone();
                    done["job_id"] = json!(job_id);
                    (200, done)
                }
            }
            ("GET", p) if p.starts_with("/v1/slicer/jobs/") => (404, json!({"reason": "No such slicing job.", "fix": ""})),
            ("POST", "/v1/queue") => (c["queue_add_ok"]["status"].as_u64().unwrap() as u16, c["queue_add_ok"]["body"].clone()),
            _ => {
                let _ = body;
                (404, json!({"reason": "no such route", "fix": ""}))
            }
        }
    })
}

fn cal_ran(w: &World) -> Vec<(String, String, serde_json::Value, serde_json::Value)> {
    w.hub.log.lock().unwrap().ran.iter().map(|(_, m, p, q, b)| (m.clone(), p.clone(), q.clone(), b.clone())).collect()
}

fn cal_writes(w: &World) -> Vec<(String, String, serde_json::Value)> {
    cal_ran(w).into_iter().filter(|(m, ..)| m != "GET").map(|(m, p, _, b)| (m, p, b)).collect()
}

/// THE ROUTE TABLE. The calibration screen reaches the presets, the list, the slice start, the job poll and the queue add.
/// Nothing reaches a printer, a printer's command route or a start/pause/cancel route.
fn cal_routes_only(w: &World) {
    let ran = cal_ran(w);
    assert!(!ran.is_empty(), "the hub saw nothing, so this proves nothing");
    for (m, p, _, _) in &ran {
        let ok = matches!(
            (m.as_str(), p.as_str()),
            ("GET", "/v1/slicer/presets") | ("GET", "/v1/slicer/calibrations") | ("POST", "/v1/queue")
        ) || (m == "POST" && p.starts_with("/v1/slicer/calibrations/"))
            || (m == "GET" && p.starts_with("/v1/slicer/jobs/"));
        assert!(ok, "the calibration screen sent {m} {p}");
        for never in ["/start", "/pause", "/resume", "/cancel", "/stop", "/commands", "/v1/printers", "/v1/queue/"] {
            assert!(!p.contains(never), "the calibration screen reached {p}");
        }
    }
    // The queue add is the only thing that goes near a queue, and it is the add, never a start.
    for (m, p, _) in cal_writes(w) {
        assert!(p.starts_with("/v1/slicer/calibrations/") || (m == "POST" && p == "/v1/queue"), "{m} {p}");
    }
}

fn temp_test() -> calibration::TestView {
    calibration::list_view(&cw()["list_with_filament"]["body"]).unwrap().tests.into_iter().find(|t| t.id == "temperature_tower").unwrap()
}

fn cal_values(pairs: &[(&str, &str)]) -> std::collections::BTreeMap<String, String> {
    pairs.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect()
}

/// LISTING WRITES NOTHING. Opening the screen asks for the presets and the list; choosing another filament asks for the
/// list again with that filament in the query. Not one request that is not a GET. MUTANT: call the start from `open_in`,
/// or from `tests_in`.
#[tokio::test]
async fn opening_the_screen_and_choosing_a_filament_only_read() {
    let w = world_with("cal-list", cal_handler(CalHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let screen = calibration::open_in(&state, "acme-a1", "Acme A1").await;
    assert_eq!(screen.title, "Calibrate Acme A1");
    assert!(screen.failure.is_none(), "{:?}", screen.failure);
    assert_eq!(screen.filament.as_deref(), Some("Generic PLA"), "the phone's default filament");
    assert_eq!(screen.filaments.iter().map(|f| f.name.as_str()).collect::<Vec<_>>(), vec!["Acme PLA", "Generic PLA"]);
    let list = screen.list.expect("the tests");
    assert_eq!((list.tests.len(), list.not_offered.len()), (8, 5));

    let other = calibration::tests_in(&state, "acme-a1", "Acme A1", screen.filaments.clone(), Some("Acme PLA".into())).await;
    assert_eq!(other.filament.as_deref(), Some("Acme PLA"));
    assert!(other.list.is_some());

    let ran = cal_ran(&w);
    assert!(ran.iter().all(|(m, ..)| m == "GET"), "looking wrote something: {ran:?}");
    let lists: Vec<&serde_json::Value> = ran.iter().filter(|(_, p, ..)| p == "/v1/slicer/calibrations").map(|(_, _, q, _)| q).collect();
    assert_eq!(lists.len(), 2);
    assert_eq!(*lists[0], serde_json::json!({"printer": "acme-a1", "filament": "Generic PLA"}));
    assert_eq!(*lists[1], serde_json::json!({"printer": "acme-a1", "filament": "Acme PLA"}));
    // A pure check of what he typed sends nothing at all.
    let before = cal_ran(&w).len();
    let _ = calibration::check(&temp_test(), &cal_values(&[("end", "7")]), Some("Acme PLA"), "Acme A1", false);
    assert_eq!(cal_ran(&w).len(), before);
    cal_routes_only(&w);
}

/// THE SLICE BUTTON SENDS EXACTLY ONE POST WITH THE EXACT BODY, AND NOTHING ELSE THAT WRITES.
/// MUTANT: add machine/process/vendor to the body, send a second request, or drop the params.
#[tokio::test]
async fn starting_a_test_sends_one_post_with_the_exact_body() {
    let w = world_with("cal-start", cal_handler(CalHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let started = calibration::start_in(&state, "acme-a1", "Acme A1", &temp_test(), Some("Acme PLA"), &cal_values(&[("end", "200")])).await.expect("started");
    let writes = cal_writes(&w);
    assert_eq!(writes.len(), 1, "one click, one request: {writes:?}");
    assert_eq!((writes[0].0.as_str(), writes[0].1.as_str()), ("POST", "/v1/slicer/calibrations/temperature_tower"));
    assert_eq!(
        writes[0].2,
        serde_json::json!({"printer": "acme-a1", "filament": "Acme PLA", "params": {"start": 230, "end": 200, "brim": false}}),
        "the printer, the filament and the params, and nothing else"
    );
    assert_eq!(started.job_id, cw()["jobs"]["running"]["job_id"].as_str().unwrap());
    assert!(matches!(started.view, calibration::CalJob::Running { .. }));
    cal_routes_only(&w);
}

/// A start the screen's own rules refuse never leaves this computer: no filament, a value the hub would refuse, a test not
/// offered. MUTANT: skip the check in `start_in`.
#[tokio::test]
async fn a_start_the_rules_refuse_sends_nothing() {
    let w = world_with("cal-norules", cal_handler(CalHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = calibration::start_in(&state, "acme-a1", "Acme A1", &temp_test(), None, &cal_values(&[])).await.unwrap_err();
    assert_eq!(e, "Choose a filament first.");
    let e = calibration::start_in(&state, "acme-a1", "Acme A1", &temp_test(), Some("Acme PLA"), &cal_values(&[("start", "191")])).await.unwrap_err();
    assert_eq!(e, "Hottest (bottom block): a multiple of 5.");
    let mut off = temp_test();
    off.available = false;
    off.why_not = Some("Not here.".into());
    let e = calibration::start_in(&state, "acme-a1", "Acme A1", &off, Some("Acme PLA"), &cal_values(&[])).await.unwrap_err();
    assert_eq!(e, "Not here.");
    assert!(cal_ran(&w).is_empty(), "nothing was sent: {:?}", cal_ran(&w));
}

/// POLLING REACHES THE RESULT: running while the hub says so, then the finished test with its bands. MUTANT: stop
/// treating "running" as running, or read the bands from the wrong place.
#[tokio::test]
async fn polling_reaches_the_finished_test_and_what_the_hub_says_it_contains() {
    let w = world_with("cal-poll", cal_handler(CalHub { running_polls: 2, ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let started = calibration::start_in(&state, "acme-a1", "Acme A1", &temp_test(), Some("Acme PLA"), &cal_values(&[("end", "200")])).await.unwrap();
    for _ in 0..2 {
        let v = calibration::job_in(&state, &started.job_id, "Acme A1").await.expect("a poll");
        assert!(matches!(v, calibration::CalJob::Running { .. }), "{v:?}");
    }
    match calibration::job_in(&state, &started.job_id, "Acme A1").await.unwrap() {
        calibration::CalJob::Ready(r) => {
            assert_eq!(r.title, "Ready to print");
            assert_eq!(r.run.as_ref().unwrap().bands.len(), 7);
            assert_eq!(r.run.as_ref().unwrap().bands[0], "0 to 10 mm: 230 \u{00B0}C");
            assert!(r.can_queue);
        }
        other => panic!("{other:?}"),
    }
    // Polling is reads only: one POST in the whole conversation, the start.
    assert_eq!(cal_writes(&w).len(), 1);
    cal_routes_only(&w);
}

/// A JOB THE HUB HAS FORGOTTEN (it restarted) says so, and polls that fail six times in a row end the wait.
#[tokio::test]
async fn a_forgotten_job_says_so_and_a_hub_that_stops_answering_ends_the_wait() {
    let w = world_with("cal-lost", cal_handler(CalHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    match calibration::job_in(&state, "nosuchjob", "Acme A1").await.unwrap() {
        calibration::CalJob::Lost { text, .. } => assert_eq!(text, slicing::FORGOTTEN),
        other => panic!("{other:?}"),
    }
    let dead = paired_state(&w, "http://127.0.0.1:1").await;
    drop(w);
    let mut last = None;
    for i in 1..=slicing::MAX_MISSES {
        let r = calibration::job_in(&dead, "abc", "Acme A1").await;
        if i < slicing::MAX_MISSES {
            assert!(r.is_err(), "poll {i} is one bad answer the screen ignores: {r:?}");
        } else {
            last = Some(r.expect("the sixth miss gives the lost view"));
        }
    }
    match last.unwrap() {
        calibration::CalJob::Lost { text, .. } => assert!(text.starts_with("Lost touch with the hub (") && text.ends_with("Your Mac may still be slicing; try again."), "{text}"),
        other => panic!("{other:?}"),
    }
}

/// A REFUSAL IS SHOWN IN THE HUB'S WORDS: reason, then fix, and nothing re-worded. (The screen's own check would stop 191,
/// so the hub's refusal is provoked with valid values, as when the hub knows something the screen does not.)
/// MUTANT: map every error to the too-old sentence, or drop the hub's reason.
#[tokio::test]
async fn a_refusal_from_the_hub_is_shown_in_the_hubs_own_words() {
    let w = world_with("cal-refused", cal_handler(CalHub { refuse_start: true, ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let e = calibration::start_in(&state, "acme-a1", "Acme A1", &temp_test(), Some("Acme PLA"), &cal_values(&[])).await.unwrap_err();
    assert_eq!(e, "Hottest (bottom block) must be a multiple of 5 \u{00B0}C, because that is how the model is labelled.");
    assert_eq!(cal_writes(&w).len(), 1, "a refusal is not retried");
    // A refusal on the LIST that the hub explains is quoted too: it is not "too old".
    let w = world_with("cal-nope", cal_handler(CalHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let s = calibration::tests_in(&state, "nope", "Nowhere", Vec::new(), None).await;
    assert_eq!(s.failure.as_deref(), Some("No such printer."));
    assert!(s.list.is_none());
}

/// AN OLD HUB (a bare 404) GETS THE TOO-OLD SENTENCE, on the list and on the start. MUTANT: delete `old_hub_aware`.
#[tokio::test]
async fn an_old_hub_gets_the_too_old_sentence() {
    let w = world_with("cal-old", cal_handler(CalHub { old: true, ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let s = calibration::open_in(&state, "acme-a1", "Acme A1").await;
    assert_eq!(s.failure.as_deref(), Some("Your Mac's hub is too old to make calibration prints. Update the PrinterPilot hub on your Mac."));
    assert!(s.list.is_none());
    assert!(!s.filaments.is_empty(), "the filament row stays beside the retry card");
    let e = calibration::start_in(&state, "acme-a1", "Acme A1", &temp_test(), Some("Acme PLA"), &cal_values(&[])).await.unwrap_err();
    assert_eq!(e, calibration::TOO_OLD);
}

/// NO HUB TO TALK TO: the phone's sentence, and not one request. MUTANT: ask the hub anyway.
#[tokio::test]
async fn with_no_hub_connected_the_screen_says_connect_first_and_asks_nothing() {
    let w = world_with("cal-nohub", cal_handler(CalHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let s = calibration::open_when(&state, false, "acme-a1", "Acme A1").await;
    assert_eq!(s.failure.as_deref(), Some("Connect to your hub first. The Mac makes the calibration prints."));
    let s = calibration::tests_when(&state, false, "acme-a1", "Acme A1", Vec::new(), None).await;
    assert_eq!(s.failure.as_deref(), Some(calibration::CONNECT_FIRST));
    assert!(cal_ran(&w).is_empty());
    // And for real: an app that was never paired and has no hub on this computer.
    let unpaired = AppState::with_base("http://127.0.0.1:1".into());
    let s = calibration::open_in(&unpaired, "acme-a1", "Acme A1").await;
    assert_eq!(s.failure.as_deref(), Some(calibration::CONNECT_FIRST), "{:?}", s.failure);
    assert!(cal_ran(&w).is_empty());
}

/// THE CUSTOMER'S OWN CLICK PUTS THE FINISHED TEST IN THE QUEUE, AND STARTS NOTHING. The path comes from the hub's own record
/// of the job. MUTANT: send a start, or take the path from the screen.
#[tokio::test]
async fn adding_to_the_queue_lists_the_file_the_hub_made_and_starts_nothing() {
    let w = world_with("cal-queue", cal_handler(CalHub::default())).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let started = calibration::start_in(&state, "acme-a1", "Acme A1", &temp_test(), Some("Acme PLA"), &cal_values(&[("end", "200")])).await.unwrap();
    let q = calibration::add_to_queue_in(&state, &started.job_id, "acme-a1", "Acme A1", "Temperature tower").await.expect("queued");
    assert_eq!(q.text, "In the queue for Acme A1. Start it from the queue when the printer is ready.");
    let writes = cal_writes(&w);
    assert_eq!(writes.len(), 2, "the slice, then the one queue add: {writes:?}");
    let gcode = cw()["jobs"]["done_temperature"]["result"]["gcode_path"].as_str().unwrap().to_string();
    assert_eq!((writes[1].0.as_str(), writes[1].1.as_str()), ("POST", "/v1/queue"));
    assert_eq!(writes[1].2, hub::queue_add_named_body(&gcode, "acme-a1", "Temperature tower"));
    cal_routes_only(&w);
}

/// A QUEUE ADD FOR A JOB THAT IS NOT FINISHED sends no queue request. MUTANT: queue without reading the job's state.
#[tokio::test]
async fn a_test_still_slicing_cannot_be_queued() {
    let w = world_with("cal-queue-early", cal_handler(CalHub { running_polls: 99, ..Default::default() })).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let started = calibration::start_in(&state, "acme-a1", "Acme A1", &temp_test(), Some("Acme PLA"), &cal_values(&[("end", "200")])).await.unwrap();
    let e = calibration::add_to_queue_in(&state, &started.job_id, "acme-a1", "Acme A1", "Temperature tower").await.unwrap_err();
    assert_eq!(e, slicing::NO_GCODE);
    assert!(cal_writes(&w).iter().all(|(_, p, _)| p != "/v1/queue"), "{:?}", cal_writes(&w));
}
