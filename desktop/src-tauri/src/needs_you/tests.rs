// The phone's `PrinterGroups.needsYou` rules, case by case. Each test names the phone behaviour it holds.
use super::*;
use serde_json::{json, Value};

fn printer(v: Value) -> Printer {
    serde_json::from_value(v).expect("a printer")
}

fn base(state: &str) -> Value {
    json!({"id": "sv08", "name": "SV08 Max", "online": true, "state": state,
           "capabilities": ["resume", "gcode_console"], "cameras": [{"id": "c1", "name": "Camera"}],
           "job": {"file": "Boat.gcode", "progress": 0.34, "layer": 71, "total_layers": 210, "started_at": "2025-08-01T10:00:00Z"},
           "alerts": []})
}

fn with_alerts(mut v: Value, alerts: Value) -> Printer {
    v["alerts"] = alerts;
    printer(v)
}

fn none() -> HashSet<String> {
    HashSet::new()
}

#[test]
fn a_paused_printer_offers_resume_then_camera_with_its_reason_and_where_it_stopped() {
    let p = with_alerts(base("paused"), json!([{"id": "a", "level": "warning", "text": "Filament ran out.", "at": "2025-08-01T11:00:00Z"}]));
    let i = &items(&[p], &none())[0];
    assert_eq!(i.kind, Kind::Paused);
    assert_eq!(i.message, "Filament ran out.");
    assert_eq!(i.progress_note.as_deref(), Some("Layer 71 of 210 · 34%"));
    assert_eq!(i.actions, vec![Action::Resume, Action::OpenCamera]);
    assert_eq!(i.expect_state, "paused");
}

#[test]
fn a_paused_printer_with_no_reason_says_it_is_waiting_and_no_resume_without_the_capability() {
    let mut v = base("paused");
    v["capabilities"] = json!([]);
    v["cameras"] = json!([]);
    let i = &items(&[printer(v)], &none())[0];
    assert_eq!(i.message, "Paused, waiting for you.");
    assert!(i.actions.is_empty());
}

#[test]
fn a_printer_that_stopped_itself_gets_restart_first_then_plan_then_camera_then_clear() {
    let p = with_alerts(
        base("error"),
        json!([{"id": "s", "level": "error", "kind": "printer_shutdown", "text": "The SV08 stopped itself at layer 71. The bed is cooling.", "at": "2025-08-01T11:00:00Z"},
               {"id": "o", "level": "error", "text": "MCU 'extra_mcu' shutdown: Timer too close", "at": "2025-08-01T11:00:01Z"}]),
    );
    let i = &items(&[p], &none())[0];
    assert_eq!(i.kind, Kind::Error);
    assert_eq!(i.message, "The SV08 stopped itself at layer 71. The bed is cooling.", "the hub's shutdown words, not the raw Klipper line");
    assert_eq!(i.actions, vec![Action::RestartAndReheat, Action::PlanResume, Action::OpenCamera, Action::ClearAlerts]);
}

#[test]
fn no_restart_on_a_printer_that_cannot_take_a_typed_line() {
    let mut v = base("error");
    v["capabilities"] = json!(["resume"]);
    v["alerts"] = json!([{"id": "s", "level": "error", "kind": "printer_shutdown", "text": "Stopped itself.", "at": "2025-08-01T11:00:00Z"}]);
    let i = &items(&[printer(v)], &none())[0];
    assert_eq!(i.actions, vec![Action::OpenCamera, Action::ClearAlerts]);
}

#[test]
fn an_error_without_a_shutdown_alert_has_no_restart_and_falls_back_to_plain_words() {
    let i = &items(&[printer(base("error"))], &none())[0];
    assert_eq!(i.message, "Stopped with an error.");
    assert_eq!(i.actions, vec![Action::OpenCamera], "no live alert, so nothing to clear");
}

#[test]
fn an_idle_printer_with_a_live_warning_gets_camera_and_clear_and_a_resolved_one_gets_nothing() {
    let live = with_alerts(base("idle"), json!([{"id": "w", "level": "warning", "text": "Chamber is hot.", "at": "2025-08-01T11:00:00Z"}]));
    let i = &items(&[live], &none())[0];
    assert_eq!((i.kind, i.message.as_str()), (Kind::Alert, "Chamber is hot."));
    assert_eq!(i.actions, vec![Action::OpenCamera, Action::ClearAlerts]);
    // Needs you is for ACTIVE problems only. A resolved note stays in the bell.
    let resolved = with_alerts(base("idle"), json!([{"id": "w", "level": "warning", "text": "Chamber is hot.", "live": false}]));
    assert!(items(&[resolved], &none()).is_empty());
    // A live info line (a Klipper M117) is a notice for the bell, not a problem.
    let info = with_alerts(base("idle"), json!([{"id": "m", "level": "info", "text": "Printing benchy"}]));
    assert!(items(&[info], &none()).is_empty());
}

#[test]
fn mid_print_an_alert_from_an_earlier_print_does_not_claim_the_printer_needs_him() {
    let old = with_alerts(base("printing"), json!([{"id": "o", "level": "error", "text": "The task was canceled", "at": "2025-08-01T09:40:00Z"}]));
    assert!(items(&[old], &none()).is_empty(), "nineteen minutes before this job started: an earlier print's");
    let lead_in = with_alerts(base("printing"), json!([{"id": "n", "level": "warning", "text": "Nozzle clog suspected", "at": "2025-08-01T09:59:30Z"}]));
    assert_eq!(items(&[lead_in], &none())[0].message, "Nozzle clog suspected", "within the minute of lead-in: this print's");
}

#[test]
fn a_stopped_printer_keeps_every_alert_however_old() {
    let p = with_alerts(base("paused"), json!([{"id": "o", "level": "warning", "text": "Filament ran out.", "at": "2025-07-29T00:00:00Z"}]));
    assert_eq!(items(&[p], &none())[0].message, "Filament ran out.");
}

#[test]
fn the_newest_serious_alert_is_the_message() {
    let p = with_alerts(base("idle"), json!([
        {"id": "a", "level": "warning", "text": "older", "at": "2025-08-01T11:00:00Z"},
        {"id": "b", "level": "error", "text": "newer", "at": "2025-08-01T12:00:00Z"}]));
    assert_eq!(items(&[p], &none())[0].message, "newer");
}

#[test]
fn errors_come_first_then_paused_then_lost_contact_then_alerts() {
    let mut a = with_alerts(base("idle"), json!([{"id": "w", "level": "warning", "text": "x"}]));
    a.id = "alert".into();
    let mut gone = printer(base("idle"));
    gone.id = "gone".into();
    gone.online = false;
    let mut paused = printer(base("paused"));
    paused.id = "paused".into();
    let mut err = printer(base("error"));
    err.id = "err".into();
    let dropped: HashSet<String> = ["gone".to_string()].into();
    let order: Vec<_> = items(&[a, gone, paused, err], &dropped).into_iter().map(|i| i.printer_id).collect();
    assert_eq!(order, ["err", "paused", "gone", "alert"]);
}

#[test]
fn a_printer_that_drops_offline_is_reported_until_it_returns_or_is_dismissed() {
    let mut w = OfflineWatch::default();
    let up = printer(base("idle"));
    let mut down = up.clone();
    down.online = false;
    w.update(&[up.clone()]);
    assert!(w.dropped.is_empty());
    w.update(&[down.clone()]);
    assert!(w.dropped.contains("sv08"), "online a moment ago, offline now");
    let i = &items(&[down.clone()], &w.dropped)[0];
    assert_eq!((i.kind, i.actions.clone()), (Kind::WentOffline, vec![Action::Retry, Action::Dismiss]));
    assert_eq!(i.progress_note, None);
    w.update(&[down.clone()]);
    assert!(w.dropped.contains("sv08"), "still offline: still reported");
    w.dismiss("sv08");
    assert!(items(&[down.clone()], &w.dropped).is_empty());
    // Returning clears it; a printer that was never seen online is never "lost".
    w.update(&[up.clone()]);
    w.update(&[down.clone()]);
    w.update(&[up]);
    assert!(w.dropped.is_empty());
    let mut fresh = OfflineWatch::default();
    fresh.update(&[down]);
    assert!(fresh.dropped.is_empty(), "first sight of an offline printer is not a lost contact");
}

#[test]
fn the_plan_a_resume_words_are_the_phones() {
    assert_eq!(PLAN_RESUME_STEPS.len(), 3);
    assert!(PLAN_RESUME_INTRO.starts_with("PrinterPilot does not resume a print by itself."));
    assert!(PLAN_RESUME_STEPS[1].contains("do not home the printer"));
}

#[test]
fn only_resume_and_restart_are_sent_to_a_printer_and_with_the_state_on_screen() {
    assert_eq!(command_body(Action::Resume, "paused", None).unwrap(), json!({"action": "resume", "args": {}, "expect_state": "paused"}));
    assert_eq!(
        command_body(Action::RestartAndReheat, "error", Some("tok")).unwrap(),
        json!({"action": "gcode", "args": {"line": "FIRMWARE_RESTART"}, "expect_state": "error", "confirm_token": "tok"})
    );
    for a in [Action::OpenCamera, Action::ClearAlerts, Action::Retry, Action::Dismiss, Action::PlanResume] {
        assert!(command_body(a, "error", None).is_err(), "{a:?}");
    }
}

#[test]
fn the_actions_arrive_from_the_screen_by_their_camel_case_names() {
    let a: Action = serde_json::from_value(json!("restartAndReheat")).unwrap();
    assert_eq!(a, Action::RestartAndReheat);
    assert_eq!(serde_json::to_value(Action::PlanResume).unwrap(), json!("planResume"));
}

// C3 / C4 / C37 (review): a shutdown message that tells him to restart must have the Restart button, whatever state the
// printer reads. MUTATION: drop `shutdown_alert` from the Paused or idle arm -> these fail.
#[test]
fn a_fault_while_idle_offers_restart_because_the_message_tells_him_to_restart() {
    let p = with_alerts(
        base("standby"),
        json!([{"id": "klippy-shutdown", "level": "error", "text": "Klipper shut down. It needs a restart before the next print.", "at": "2025-08-01T11:00:00Z"}]),
    );
    let i = &items(&[p], &none())[0];
    assert_eq!(i.kind, Kind::Alert);
    assert_eq!(i.actions.first(), Some(&Action::RestartAndReheat));
}

#[test]
fn a_shutdown_while_paused_offers_restart_after_resume() {
    let p = with_alerts(
        base("paused"),
        json!([{"id": "s", "level": "error", "kind": "printer_shutdown", "text": "The printer stopped itself.", "at": "2025-08-01T11:00:00Z"}]),
    );
    let i = &items(&[p], &none())[0];
    assert_eq!(i.actions, vec![Action::Resume, Action::RestartAndReheat, Action::OpenCamera]);
}

#[test]
fn restart_is_never_offered_on_a_printer_without_a_typed_line_or_for_a_resolved_alert() {
    let mut v = base("standby");
    v["capabilities"] = json!([]);
    let p = with_alerts(v, json!([{"id": "klippy-shutdown", "level": "error", "text": "Klipper shut down.", "at": "2025-08-01T11:00:00Z"}]));
    assert!(!items(&[p], &none())[0].actions.contains(&Action::RestartAndReheat));
    let p = with_alerts(
        base("standby"),
        json!([{"id": "klippy-shutdown", "level": "error", "text": "Klipper shut down.", "at": "2025-08-01T11:00:00Z", "live": false}]),
    );
    assert!(items(&[p], &none()).iter().all(|i| !i.actions.contains(&Action::RestartAndReheat)));
}
