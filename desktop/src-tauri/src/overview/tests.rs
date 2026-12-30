use super::*;

/// Made by the HUB's own `overview.build` (hub/printerpilot_hub/overview.py) over three printers, so a change in the
/// hub's shape breaks this test rather than the screen. Regenerate with the script named in the commit.
const HUB: &str = include_str!("hub-fixture.json");

fn hub() -> serde_json::Value {
    serde_json::from_str(HUB).unwrap()
}

fn at(s: i64) -> DateTime<Utc> {
    // `s` seconds after the fixture's own `at`.
    let a = hub()["at"].as_str().unwrap().to_string();
    DateTime::parse_from_rfc3339(&a).unwrap().with_timezone(&Utc) + chrono::Duration::seconds(s)
}

#[test]
fn the_hubs_own_answer_reads_whole() {
    let o = read(&hub(), at(0)).unwrap();
    assert_eq!(o.verdict.tone, "needs");
    assert!(o.verdict.headline.starts_with("2 need you: Bambu H3C"));
    assert_eq!(o.verdict.first_printer.as_deref(), Some("h3c"));
    assert_eq!(o.thresholds, Thresholds { amber_s: 10.0, stale_s: 30.0, lost_s: 120.0 });
    assert_eq!(o.printers.len(), 3);
    let h3c = &o.printers[0];
    assert_eq!(h3c.group, "needs_you");
    assert!(h3c.heard_at.is_some());
    let card = &h3c.cards[0];
    assert_eq!(card.kind, "paused_runout");
    assert_eq!(card.printer_id.as_deref(), Some("h3c"));
    let actions: Vec<&str> = card.buttons.iter().map(|b| b.action.as_str()).collect();
    assert_eq!(actions, ["load_filament", "resume", "stop"]);
    // The plate-empty card carries its alert id in the button's args, which is what "It's fine" clears.
    let plate = o.cards.iter().find(|c| c.kind == "plate_empty").unwrap();
    let fine = plate.buttons.iter().find(|b| b.action == "its_fine").unwrap();
    assert_eq!(fine.args["alert_id"], "plate-empty");
}

#[test]
fn the_screen_receives_camel_case() {
    let o = read(&hub(), at(0)).unwrap();
    let v = serde_json::to_value(&o).unwrap();
    assert!(v.get("skewMs").is_some());
    assert!(v["printers"][0].get("heardAt").is_some());
    assert!(v["verdict"].get("firstPrinter").is_some());
    assert!(v["thresholds"].get("staleS").is_some());
    assert!(v["cards"][0].get("printerId").is_some());
}

#[test]
fn skew_is_the_device_clock_minus_the_hubs() {
    assert_eq!(read(&hub(), at(0)).unwrap().skew_ms, 0);
    assert_eq!(read(&hub(), at(5)).unwrap().skew_ms, 5000);
    assert_eq!(read(&hub(), at(-2)).unwrap().skew_ms, -2000);
    // No `at` at all: no correction, never a made-up one.
    let mut v = hub();
    v.as_object_mut().unwrap().remove("at");
    assert_eq!(read(&v, at(9)).unwrap().skew_ms, 0);
}

#[test]
fn an_unknown_action_is_hidden_not_drawn_as_a_dead_button() {
    let mut v = hub();
    v["cards"][0]["buttons"].as_array_mut().unwrap().push(serde_json::json!({"action": "launch_rocket", "label": "Launch"}));
    v["printers"][0]["cards"][0]["buttons"].as_array_mut().unwrap().push(serde_json::json!({"action": "x", "label": "X"}));
    let o = read(&v, at(0)).unwrap();
    assert!(o.cards[0].buttons.iter().all(|b| b.action != "launch_rocket"));
    assert!(o.printers[0].cards[0].buttons.iter().all(|b| b.action != "x"));
    assert_eq!(o.cards[0].buttons.len(), 3, "the known ones are all kept");
}

#[test]
fn stop_always_carries_a_confirm_even_from_a_hub_that_sent_none() {
    let mut v = hub();
    for b in v["cards"][0]["buttons"].as_array_mut().unwrap() {
        b.as_object_mut().unwrap().remove("confirm");
    }
    let o = read(&v, at(0)).unwrap();
    let stop = o.cards[0].buttons.iter().find(|b| b.action == "stop").unwrap();
    assert_eq!(stop.confirm.as_deref(), Some("Stop the print on Bambu H3C? It cannot be resumed."));
    // The hub's own wording is kept when it sent one.
    let o = read(&hub(), at(0)).unwrap();
    let stop = o.cards[0].buttons.iter().find(|b| b.action == "stop").unwrap();
    assert!(stop.confirm.as_deref().unwrap().contains("lose"), "{:?}", stop.confirm);
}

#[test]
fn restart_anyway_always_asks_first() {
    let v = serde_json::json!({"verdict": {"tone": "needs", "headline": "1 needs you"}, "cards": [
        {"id": "a", "printer_name": "SV08 Max", "kind": "heater_fault", "buttons": [{"action": "restart_anyway", "label": "Restart anyway"}]}
    ]});
    let o = read(&v, at(0)).unwrap();
    assert!(o.cards[0].buttons[0].confirm.as_deref().unwrap().starts_with("Restart SV08 Max after a heater fault?"));
    // And the defaults stand in for thresholds an older hub did not send.
    assert_eq!(o.thresholds, Thresholds::default());
}

#[test]
fn an_unreadable_answer_is_a_plain_sentence() {
    let e = read(&serde_json::json!({"nothing": 1}), at(0)).unwrap_err();
    assert!(!e.contains("missing field"), "{e}");
}

/// The app's own Stop asks exactly what the hub's card asks (`overview._stop_confirm`). The fixture's H3C card was made
/// by the hub with `elapsed_s` 9000; the SV08's with 12000. MUTATION: change the wording in `status::stop_confirm`.
#[test]
fn the_apps_stop_question_is_the_hubs_word_for_word() {
    let o = read(&hub(), at(0)).unwrap();
    let hub_words = |kind: &str| {
        o.cards.iter().find(|c| c.kind == kind).unwrap().buttons.iter().find(|b| b.action == "stop").unwrap().confirm.clone().unwrap()
    };
    assert_eq!(crate::status::stop_confirm("Bambu H3C", Some(9000.0)), hub_words("paused_runout"));
    assert_eq!(crate::status::stop_confirm("Sovol SV08 Max", Some(12000.0)), hub_words("plate_empty"));
    assert_eq!(crate::status::stop_confirm("U1", Some(600.0)), "Stop the print on U1 and lose 10 min of printing? It cannot be resumed.");
    assert_eq!(crate::status::stop_confirm("U1", None), "Stop the print on U1? It cannot be resumed.");
}

/// The hub once sent a paused card's `at` as an epoch NUMBER (pause_reason.at passed straight through), and this
/// one field failed the WHOLE overview: the verdict stuck on "Asking your hub...", the Ender's card missing, other cards
/// gone after a Pause. A time in either form is read; a card that cannot be read at all is dropped, never the answer.
/// MUTATION: remove `deserialize_with = "lenient_time"` from `Card::at`, or `lenient_cards` from `OverviewPrinter::cards`.
#[test]
fn a_card_time_as_a_number_or_text_never_fails_the_read() {
    let v = serde_json::json!({"at": "2025-10-28T10:00:00Z", "verdict": {"tone": "needs", "headline": "1 needs you"},
        "printers": [{"id": "sv08", "name": "SV08", "group": "needs_you", "heard_at": 1730109600.5, "cards": [
            {"id": "n", "printer_id": "sv08", "kind": "paused", "title": "SV08 is paused", "at": 1730109600,
             "buttons": [{"action": "resume", "label": "Resume"}]},
            {"id": "ms", "printer_id": "sv08", "kind": "alert", "title": "ms", "at": 1730109600000_i64},
            {"id": "t", "printer_id": "sv08", "kind": "alert", "title": "text", "at": "2025-10-28T09:59:00Z"},
            {"id": "x", "printer_id": "sv08", "kind": "alert", "title": "odd", "at": {"no": 1}},
            {"title": "no id: unreadable, dropped"}
        ]}],
        "cards": [{"id": "n2", "printer_id": "sv08", "kind": "paused", "title": "SV08 is paused", "at": 1730109600}]});
    let o = read(&v, at(0)).unwrap();
    let cards = &o.printers[0].cards;
    assert_eq!(cards.iter().map(|c| c.id.as_str()).collect::<Vec<_>>(), ["n", "ms", "t", "x"]);
    assert_eq!(cards[0].at.as_deref(), Some("2024-10-28T10:00:00.000Z"));
    assert_eq!(cards[1].at.as_deref(), Some("2024-10-28T10:00:00.000Z"));
    assert_eq!(cards[2].at.as_deref(), Some("2025-10-28T09:59:00Z"));
    assert_eq!(cards[3].at, None);
    assert_eq!(o.printers[0].heard_at.as_deref(), Some("2024-10-28T10:00:00.500Z"));
    assert_eq!(o.cards[0].at.as_deref(), Some("2024-10-28T10:00:00.000Z"));
    assert_eq!(o.verdict.headline, "1 needs you");
}

#[test]
fn a_restarted_printer_keeps_the_hubs_pill_words() {
    // the Mac read "Stopped · needs you" for a printer the hub had restarted and was holding warm. The hub now sends the
    // pill's words; this read must carry them to the screen (camelCase), and an older hub without them is fine.
    let v = serde_json::json!({"verdict": {"tone": "needs", "headline": "1 needs you"}, "cards": [
        {"id": "a", "printer_name": "SV08 Max", "kind": "auto_restarted", "severity": "fault",
         "pill": "Restarted for you · bed held at 65°C"},
        {"id": "b", "printer_name": "U1", "kind": "paused"}
    ]});
    let o = read(&v, at(0)).unwrap();
    assert_eq!(o.cards[0].pill.as_deref(), Some("Restarted for you · bed held at 65°C"));
    assert_eq!(o.cards[1].pill, None);
    assert_eq!(serde_json::to_value(&o.cards[0]).unwrap()["pill"], "Restarted for you · bed held at 65°C");
}

// ROBUSTNESS. MUTANT: drop `placement` / `printer_only` from `Card` and an old screen cannot tell a strip from a card.
#[test]
fn a_card_carries_where_it_sits_and_whether_nothing_here_can_act() {
    let mut h = hub();
    let card = &mut h["printers"][0]["cards"][0];
    card["placement"] = serde_json::json!("beside");
    card["printer_only"] = serde_json::json!(true);
    h["printers"][0]["group"] = serde_json::json!("done");
    let o = read(&h, at(0)).unwrap();
    assert_eq!(o.printers[0].group, "done", "an unknown-to-old-apps group is passed on as sent");
    let c = &o.printers[0].cards[0];
    assert_eq!(c.placement.as_deref(), Some("beside"));
    assert!(c.printer_only);
    let wire = serde_json::to_value(&o).unwrap();
    assert_eq!(wire["printers"][0]["cards"][0]["printerOnly"], true);
    assert_eq!(wire["printers"][0]["cards"][0]["placement"], "beside");
}

#[test]
fn a_card_from_an_older_hub_has_neither() {
    let o = read(&hub(), at(0)).unwrap();
    for c in o.cards.iter() {
        assert!(c.placement.is_none() && !c.printer_only, "{}", c.id);
    }
}
