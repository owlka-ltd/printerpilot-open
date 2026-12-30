// The redesign's Printers home, end to end through the real client, a real (fake) hub and the real commands. Included
// from `lib.rs`'s test module so it can use its fixtures (`paired_state`, `World`). Nothing here reaches a printer: the
// hub is a fake that answers from the hub's own `overview.build` output.

fn overview_handler(cleared: Arc<std::sync::Mutex<Vec<serde_json::Value>>>) -> relay::fake::Handler {
    Arc::new(move |method, path, query, _body| match (method, path) {
        ("GET", "/v1/overview") => (200, serde_json::from_str(include_str!("hub-fixture.json")).unwrap()),
        ("POST", "/v1/printers/sv08/alerts/plate-empty/restore") => (200, serde_json::json!({"restored": true})),
        ("POST", "/v1/printers/sv08/alerts/gone/restore") => (200, serde_json::json!({"restored": false})),
        ("POST", "/v1/printers/a1/controls/retry") => (200, serde_json::json!({"forgotten": true, "capabilities": ["pause", "speed", "light"]})),
        ("POST", "/v1/printers/oldhub/controls/retry") => (404, serde_json::json!({"reason": "no such route", "fix": ""})),
        ("POST", "/v1/printers/broken/controls/retry") => (500, serde_json::json!({"reason": "the hub could not do that", "fix": ""})),
        ("DELETE", "/v1/printers/sv08/alerts") => {
            cleared.lock().unwrap().push(query.clone());
            (200, serde_json::json!({"cleared": 1}))
        }
        _ => (404, serde_json::json!({"reason": "no such route", "fix": ""})),
    })
}

async fn overview_world(name: &str) -> (World, AppState, Arc<std::sync::Mutex<Vec<serde_json::Value>>>) {
    let cleared = Arc::new(std::sync::Mutex::new(Vec::new()));
    let relay = FakeRelay::start().await;
    let hub = FakeHub::start(&relay.url, HubBehaviour { answer_pairs: true, delay: Duration::ZERO, handler: overview_handler(cleared.clone()) }).await;
    relay.register_code(CODE, &hub.deeplink(&relay.url, &hub.secret));
    let root = scratch(name);
    let w = World { relay, hub, tokens: root.join("no-hub-here").join("tokens.json"), app_dir: root.join("app") };
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    (w, state, cleared)
}

/// The home screen's one read is `GET /v1/overview`, and it reaches the screen whole.
#[tokio::test]
async fn the_home_screen_reads_the_overview_and_only_reads() {
    let (w, state, _) = overview_world("overview-read").await;
    let o = printers_overview_in(&state).await.unwrap();
    assert_eq!(o.verdict.first_printer.as_deref(), Some("h3c"));
    assert_eq!(o.printers.len(), 3);
    let log = w.hub.log.lock().unwrap();
    let ran: Vec<_> = log.ran.iter().map(|(_, m, p, _, _)| format!("{m} {p}")).collect();
    assert_eq!(ran, ["GET /v1/overview"]);
}

/// "It's fine" on the plate card clears that ONE alert. MUTATION: send `scope=live` without `id` -> red.
#[tokio::test]
async fn its_fine_clears_one_alert_by_id_and_nothing_else() {
    let (w, state, cleared) = overview_world("overview-clear-one").await;
    alert_clear_one_in(&state, "sv08", "plate-empty").await.unwrap();
    let q = cleared.lock().unwrap().clone();
    assert_eq!(q.len(), 1);
    assert_eq!(q[0]["scope"], "live");
    assert_eq!(q[0]["id"], "plate-empty");
    // No id, no request at all: never a clear of every live alert by accident.
    assert!(alert_clear_one_in(&state, "sv08", " ").await.is_err());
    assert_eq!(w.hub.log.lock().unwrap().ran.len(), 1);
}

/// Undo asks the hub to restore that one alert and says whether it came back. MUTATION: always return true -> red.
#[tokio::test]
async fn undo_restores_one_alert_and_says_when_it_is_gone() {
    let (w, state, _) = overview_world("overview-restore").await;
    assert!(alert_restore_in(&state, "sv08", "plate-empty").await.unwrap());
    assert!(!alert_restore_in(&state, "sv08", "gone").await.unwrap());
    assert!(alert_restore_in(&state, "sv08", "").await.is_err());
    let log = w.hub.log.lock().unwrap();
    let ran: Vec<_> = log.ran.iter().map(|(_, m, p, _, _)| format!("{m} {p}")).collect();
    assert_eq!(ran, ["POST /v1/printers/sv08/alerts/plate-empty/restore", "POST /v1/printers/sv08/alerts/gone/restore"]);
}

/// "Try the controls again" posts to the hub's own route (nothing goes to the printer) and returns what the hub answered; a hub
/// without the route (404) is told in the phone's words and is not an error; any other refusal is an error.
/// MUTATION: map every failure to the old-hub words -> the last assert goes red; drop `forgotten` -> the first goes red.
#[tokio::test]
async fn try_the_controls_again_asks_the_hub_and_tells_an_old_hub_in_words() {
    let (w, state, _) = overview_world("overview-controls-retry").await;
    let ok = controls_retry_in(&state, "a1").await.unwrap();
    assert!(ok.forgotten);
    assert_eq!(ok.capabilities, ["pause", "speed", "light"]);
    assert_eq!(ok.message, None);
    let old = controls_retry_in(&state, "oldhub").await.unwrap();
    assert!(!old.forgotten);
    assert_eq!(old.message.as_deref(), Some("This hub cannot do that yet. The controls come back by themselves within 12 hours."));
    assert!(controls_retry_in(&state, "broken").await.is_err());
    let log = w.hub.log.lock().unwrap();
    let ran: Vec<_> = log.ran.iter().map(|(_, m, p, _, _)| format!("{m} {p}")).collect();
    assert_eq!(
        ran,
        ["POST /v1/printers/a1/controls/retry", "POST /v1/printers/oldhub/controls/retry", "POST /v1/printers/broken/controls/retry"]
    );
}
