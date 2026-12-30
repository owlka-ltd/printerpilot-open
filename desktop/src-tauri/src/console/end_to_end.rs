// The printer console, end to end through a real (fake) hub and the real client. Included from `lib.rs`'s test
// module so it can use its fixtures (`world_with`, `paired_state`, `ran`, `posts`). No real printer, no live hub.

/// Three printers: the SV08 printing with a console, the A1 with NO console, the U1 idle with one. Every POST to a
/// command route is answered from `script`, in order.
fn console_handler(script: Vec<(u16, serde_json::Value)>) -> relay::fake::Handler {
    use serde_json::json;
    let script = Arc::new(std::sync::Mutex::new(std::collections::VecDeque::from(script)));
    Arc::new(move |method, path, _query, _body| match (method, path) {
        ("GET", "/v1/printers") => (
            200,
            json!([
                {"id": "sv08", "name": "SV08 Max", "online": true, "state": "printing", "capabilities": ["status", "pause", "gcode_console"]},
                {"id": "a1", "name": "Bambu A1", "online": true, "state": "idle", "capabilities": ["status", "pause", "start"]},
                {"id": "u1", "name": "Snapmaker U1", "online": true, "state": "idle", "capabilities": ["status", "gcode_console"]}
            ]),
        ),
        ("POST", p) if p.starts_with("/v1/printers/") && p.ends_with("/commands") => script
            .lock()
            .unwrap()
            .pop_front()
            .unwrap_or((500, json!({"reason": "the test hub was asked more times than the test expected", "fix": ""}))),
        _ => (404, json!({"reason": "no such route", "fix": ""})),
    })
}

fn console_card() -> (u16, serde_json::Value) {
    (
        428,
        serde_json::json!({"error": "confirm_required", "confirm_token": "tok-c", "expires_in_s": 60,
            "card": {"title": "Confirm: gcode", "what_happens": "Send this G-code line to sv08: M112",
                     "why_risky": "This restarts or emergency-stops the printer's controller and always needs your confirmation."}}),
    )
}

/// THE ROUTE TABLE. Reads are GETs of the printer list; the only write is a POST to the printer's command route.
fn console_routes_only(w: &World) {
    for (m, p, _) in ran(w) {
        let ok = (m == "GET" && p == "/v1/printers")
            || (m == "POST" && p.starts_with("/v1/printers/") && p.ends_with("/commands") && p.matches('/').count() == 4);
        assert!(ok, "the console reached {m} {p}");
    }
}

#[tokio::test]
async fn console_opening_and_polling_sends_nothing_and_one_press_sends_the_phones_body() {
    let w = world_with("con-send", console_handler(vec![(200, serde_json::json!({"ok": true, "state": "printing", "result": {}, "response": "// X:10 Y:20"}))])).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    for _ in 0..3 {
        let v = console::view_in(&state, "sv08").await.expect("console");
        assert!(v.offered && v.expect_state == "printing");
        assert_eq!(v.choices.len(), 2, "SV08 and U1 have consoles; the A1 does not");
    }
    assert!(posts(&w).is_empty(), "opening the console sent something");
    // An empty line (nothing typed yet, or only spaces) is not a send.
    assert_eq!(console::send_in(&state, "sv08", "printing", "   ", None, "t").await.unwrap(), None);
    assert!(posts(&w).is_empty());

    let a = console::send_in(&state, "sv08", "printing", "  GET_POSITION ", None, "10:00:00").await.unwrap().unwrap();
    let p = posts(&w);
    assert_eq!(p.len(), 1);
    assert_eq!(p[0].0, "/v1/printers/sv08/commands");
    assert_eq!(p[0].1, serde_json::json!({"action": "gcode", "args": {"line": "GET_POSITION"}, "expect_state": "printing"}));
    let e = a.entry.expect("a history line");
    assert_eq!((e.command.as_str(), e.response.as_str(), e.is_error), ("GET_POSITION", "// X:10 Y:20", false));
    assert!(a.card.is_none() && a.reload);
    console_routes_only(&w);
}

#[tokio::test]
async fn console_a_hub_card_is_shown_in_its_words_and_only_the_second_press_sends_the_token() {
    let w = world_with("con-card", console_handler(vec![console_card(), (200, serde_json::json!({"ok": true, "state": "printing", "result": {}}))])).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let first = console::send_in(&state, "sv08", "printing", "M112", None, "t").await.unwrap().unwrap();
    let card = first.card.expect("the hub's card");
    assert!(first.entry.is_none());
    assert_eq!(card.card.title, "Confirm: gcode");
    assert_eq!(card.card.what_happens, "Send this G-code line to sv08: M112");
    assert_eq!(card.card.why_risky, "This restarts or emergency-stops the printer's controller and always needs your confirmation.");
    assert_eq!(posts(&w).len(), 1, "a card must never be answered for the customer");

    // "Do it": the same line, the same state, plus the hub's token.
    let second = console::send_in(&state, "sv08", &card.expect_state, &card.line, Some(&card.token), "t").await.unwrap().unwrap();
    assert_eq!(second.entry.unwrap().response, "ok");
    let p = posts(&w);
    assert_eq!(p.len(), 2);
    assert_eq!(p[1].1, serde_json::json!({"action": "gcode", "args": {"line": "M112"}, "expect_state": "printing", "confirm_token": "tok-c"}));
    let (mut a, mut b) = (p[0].1.clone(), p[1].1.clone());
    a.as_object_mut().unwrap().remove("confirm_token");
    b.as_object_mut().unwrap().remove("confirm_token");
    assert_eq!(a, b, "the confirmed request must be the identical request");
    console_routes_only(&w);
}

#[tokio::test]
async fn console_a_refusal_is_the_hubs_sentence_and_nothing_is_resent() {
    let w = world_with(
        "con-refuse",
        console_handler(vec![
            (422, serde_json::json!({"error": "unsupported", "reason": "This printer does not take that command.", "fix": "Check the spelling."})),
            (409, serde_json::json!({"error": "state_changed", "reason": "The printer changed under you. Nothing was sent."})),
            (503, serde_json::json!({"error": "kill_switch", "reason": "The PrinterPilot kill switch is on.", "fix": "Commands are paused. Status and cameras still work."})),
        ]),
    )
    .await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let go = |line: &'static str| {
        let state = &state;
        async move { console::send_in(state, "sv08", "printing", line, None, "t").await.unwrap().unwrap().entry.unwrap() }
    };
    let r = go("FOO").await;
    assert_eq!((r.response.as_str(), r.is_error), ("This printer does not take that command. Check the spelling.", true));
    assert_eq!(go("G28").await.response, console::STATE_CHANGED);
    assert_eq!(go("G28").await.response, "The PrinterPilot kill switch is on. Commands are paused. Status and cameras still work.");
    assert_eq!(posts(&w).len(), 3, "a refusal must not trigger a resend");
    console_routes_only(&w);
}

#[tokio::test]
async fn console_a_printer_without_gcode_console_offers_no_console() {
    let w = world_with("con-none", console_handler(vec![])).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let v = console::view_in(&state, "a1").await.expect("view");
    assert!(!v.offered && v.quick.is_empty() && v.choices.is_empty());
    assert!(posts(&w).is_empty());
}

#[tokio::test]
async fn console_a_send_with_no_known_state_is_not_sent() {
    let w = world_with("con-nostate", console_handler(vec![])).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    assert!(console::send_in(&state, "sv08", "", "G28", None, "t").await.is_err());
    assert!(posts(&w).is_empty());
}

/// As on the phone, the app does not judge a start line: it goes to the hub as a line, and whatever the hub answers
/// is shown. Here, mid-print, the hub's card; nothing further is sent without the second press.
#[tokio::test]
async fn console_a_start_line_is_the_hubs_to_judge_and_its_card_is_shown() {
    let w = world_with("con-start", console_handler(vec![console_card()])).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    let a = console::send_in(&state, "sv08", "printing", "SDCARD_PRINT_FILE FILENAME=x.gcode", None, "t").await.unwrap().unwrap();
    assert!(a.card.is_some());
    let p = posts(&w);
    assert_eq!(p.len(), 1);
    assert_eq!(p[0].1["args"], serde_json::json!({"line": "SDCARD_PRINT_FILE FILENAME=x.gcode"}));
    console_routes_only(&w);
}
