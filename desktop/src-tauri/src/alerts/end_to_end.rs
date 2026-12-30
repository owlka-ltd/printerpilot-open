// Alerts, end to end through the real command bodies, a real (fake) hub and the real client. Included from `lib.rs`'s
// test module so it can use its fixtures (`paired_state`, `World`).

#[derive(Clone)]
struct AlertHub {
    /// The hub's printers, as JSON. A Clear that is not refused empties `alerts` and `alert_history` of the printer named.
    printers: Arc<std::sync::Mutex<Vec<serde_json::Value>>>,
    /// `DELETE .../alerts` is answered 500.
    refuse_clear: bool,
}

fn alert_wire(id: &str, text: &str, resolution: Option<&str>) -> serde_json::Value {
    let mut a = serde_json::json!({"id": id, "at": "2025-05-27T10:00:00+00:00", "level": "error", "text": text});
    if let Some(r) = resolution {
        a["live"] = serde_json::json!(false);
        a["level"] = serde_json::json!("info");
        a["resolved_at"] = serde_json::json!("2025-05-27T10:30:00+00:00");
        a["resolution"] = serde_json::json!(r);
    }
    a
}

fn alert_printer(id: &str, name: &str, alerts: Vec<serde_json::Value>, history: Vec<serde_json::Value>) -> serde_json::Value {
    serde_json::json!({"id": id, "name": name, "online": true, "state": "printing", "job": {"file": "Macaroon_fidget-U1.gcode"},
                       "alerts": alerts, "alert_history": history})
}

fn alert_handler(cfg: AlertHub) -> relay::fake::Handler {
    Arc::new(move |method, path, query, _body| {
        let mut ps = cfg.printers.lock().unwrap();
        match (method, path) {
            ("GET", "/v1/printers") => (200, serde_json::Value::Array(ps.clone())),
            ("DELETE", p) if p.starts_with("/v1/printers/") && p.ends_with("/alerts") => {
                if cfg.refuse_clear {
                    return (500, serde_json::json!({"reason": "The hub could not clear that just now.", "fix": "Try again."}));
                }
                let id = p.trim_start_matches("/v1/printers/").trim_end_matches("/alerts");
                let n = ps.iter_mut().filter(|x| x["id"] == id).map(|x| {
                    let n = x["alerts"].as_array().map(|a| a.len()).unwrap_or(0) + x["alert_history"].as_array().map(|a| a.len()).unwrap_or(0);
                    x["alerts"] = serde_json::json!([]);
                    x["alert_history"] = serde_json::json!([]);
                    n
                }).sum::<usize>();
                assert_eq!(query["scope"], "all", "this test only drives the bell's Clear");
                (200, serde_json::json!({"cleared": n}))
            }
            _ => (404, serde_json::json!({"reason": "no such route", "fix": ""})),
        }
    })
}

async fn alert_world(name: &str, cfg: AlertHub) -> (World, AppState) {
    let relay = FakeRelay::start().await;
    let hub = FakeHub::start(&relay.url, HubBehaviour { answer_pairs: true, delay: Duration::ZERO, handler: alert_handler(cfg) }).await;
    relay.register_code(CODE, &hub.deeplink(&relay.url, &hub.secret));
    let root = scratch(name);
    let w = World { relay, hub, tokens: root.join("no-hub-here").join("tokens.json"), app_dir: root.join("app") };
    let state = paired_state(&w, "http://127.0.0.1:1").await.with_alerts_dir(root.join("alerts"));
    (w, state)
}

fn two_printers() -> Arc<std::sync::Mutex<Vec<serde_json::Value>>> {
    Arc::new(std::sync::Mutex::new(vec![
        alert_printer("u1", "Snapmaker U1", vec![alert_wire("hms-1", "The nozzle is clogged.", None), alert_wire("rec", "Recording is working again.", Some("recording_back"))], vec![]),
        alert_printer("sv08", "SV08 Max", vec![], vec![alert_wire("old", "Old note.", Some("no_longer_reported"))]),
        alert_printer("a1", "Bambu A1", vec![], vec![]),
    ]))
}

/// Everything the hub saw. THE ROUTE TABLE: the printer list (a read) and the alert Clear on a printer, and never
/// a command, a start, a pause, a cancel, a queue, a file or a gcode route, whatever the door.
fn alert_traffic(w: &World) -> Vec<(String, String, serde_json::Value, serde_json::Value)> {
    let log = w.hub.log.lock().unwrap();
    let out: Vec<_> = log.ran.iter().map(|(_, m, p, q, b)| (m.clone(), p.clone(), q.clone(), b.clone())).collect();
    for (m, p, _, _) in &out {
        let is_list = (m.as_str(), p.as_str()) == ("GET", "/v1/printers");
        let is_clear = m == "DELETE" && p.starts_with("/v1/printers/") && p.ends_with("/alerts") && p.matches('/').count() == 4;
        assert!(is_list || is_clear, "alerts sent {m} {p}");
        for never in ["/command", "/start", "/pause", "/resume", "/cancel", "/stop", "/gcode", "/v1/queue", "/v1/files", "/v1/slicer", "/v1/ask", "/v1/chat"] {
            assert!(!p.contains(never), "alerts reached {p}");
        }
    }
    out
}

/// MUTATION: `printers_to_clear` back to live rows only (`sv08` holds only an Earlier row, so it is never asked).
#[tokio::test]
async fn clear_sends_the_phones_request_to_every_printer_with_anything_on_screen_and_the_list_empties() {
    let (w, state) = alert_world("alerts-clear", AlertHub { printers: two_printers(), refuse_clear: false }).await;
    assert_eq!(alerts_view_in(&state).await.unwrap().rows.len(), 1);
    let out = alerts_clear_in(&state, None).await.unwrap();
    assert_eq!((out.sentence.as_str(), out.failed.len()), ("Cleared.", 0));
    let t = alert_traffic(&w);
    let clears: Vec<_> = t.iter().filter(|r| r.0 == "DELETE").collect();
    let mut asked: Vec<_> = clears.iter().map(|r| r.1.as_str()).collect();
    asked.sort();
    assert_eq!(asked, ["/v1/printers/sv08/alerts", "/v1/printers/u1/alerts"], "the printer with nothing is not asked; the one with only Earlier is");
    for c in &clears {
        assert_eq!(c.2["scope"], "all", "the phone's scope for the bell");
        assert!(c.3.is_null(), "and no body");
    }
    let after = alerts_view_in(&state).await.unwrap();
    assert!(after.rows.is_empty() && after.earlier.is_empty(), "Clear means clear, Earlier included");
}

/// MUTATION: in `alerts_clear_in`, forget `before` ids without comparing against the refreshed feed.
#[tokio::test]
async fn a_clear_the_hub_refused_changes_nothing_and_says_so() {
    let (w, state) = alert_world("alerts-refused", AlertHub { printers: two_printers(), refuse_clear: true }).await;
    let first = alerts_view_in(&state).await.unwrap();
    let live: Vec<String> = first.rows.iter().map(|r| r.id.clone()).collect();
    state.alerts.with(|r| (r.mark_read(&live), ()));
    assert_eq!(alerts_unread_in(&state).await.unwrap(), 0);

    let out = alerts_clear_in(&state, Some("all".into())).await.unwrap();
    assert_eq!(out.failed, ["Snapmaker U1", "SV08 Max"]);
    assert!(out.sentence.starts_with("Could not clear the alerts on Snapmaker U1, SV08 Max."), "{}", out.sentence);
    let still = alerts_view_in(&state).await.unwrap();
    assert_eq!((still.rows.len(), still.earlier.len()), (1, 2), "nothing went away");
    assert_eq!(still.unread, 0, "and what was read is not brought back as unread");
    alert_traffic(&w);
}

#[tokio::test]
async fn an_unknown_scope_is_refused_before_anything_is_sent() {
    let (w, state) = alert_world("alerts-scope", AlertHub { printers: two_printers(), refuse_clear: false }).await;
    assert!(alerts_clear_in(&state, Some("everything".into())).await.is_err());
    assert!(w.hub.log.lock().unwrap().ran.is_empty(), "the hub saw nothing");
}

/// MUTATION: `Store::save` writes nothing.
#[tokio::test]
async fn unread_goes_down_when_read_and_stays_down_after_a_restart() {
    let (w, state) = alert_world("alerts-restart", AlertHub { printers: two_printers(), refuse_clear: false }).await;
    let s = alerts_view_in(&state).await.unwrap();
    assert_eq!(s.unread, 1, "the clogged nozzle; the recovery and the old note ask nothing of him");
    assert!(s.rows[0].unread && s.earlier.iter().all(|r| !r.unread && r.recovered));
    let ids: Vec<String> = s.rows.iter().map(|r| r.id.clone()).collect();
    state.alerts.with(|r| (r.mark_read(&ids), ()));
    assert_eq!(alerts_unread_in(&state).await.unwrap(), 0);

    // A new app state on the same folder is a restart.
    let again = AppState::with_base("http://127.0.0.1:1".into()).with_relay_timing(fast()).with_alerts_dir(state.alerts.dir().unwrap());
    assert!(connect_in(&again, Some(w.tokens.clone()), Some(w.app_dir.clone())).paired, "the pairing was remembered too");
    assert_eq!(alerts_unread_in(&again).await.unwrap(), 0, "still read after the app restarted");
    alert_traffic(&w);
}

/// A read-only look never writes to the hub: opening the screen asks for the printer list and nothing else.
#[tokio::test]
async fn only_looking_sends_only_the_printer_list() {
    let (w, state) = alert_world("alerts-look", AlertHub { printers: two_printers(), refuse_clear: false }).await;
    alerts_view_in(&state).await.unwrap();
    alerts_unread_in(&state).await.unwrap();
    let t = alert_traffic(&w);
    assert!(t.iter().all(|r| r.0 == "GET"), "{t:?}");
}
