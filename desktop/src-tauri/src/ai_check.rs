//! SETTINGS > CAMERA CHECK, per printer: an Off/On switch for the hub's plate-empty watch (the phone's
//! "AI failure check", `NotificationSettingsView`).
//!
//! WHAT THE SWITCH REALLY IS. The only camera check on the hub is `plate_watch.py`: about every 5 seconds while a print
//! runs it looks at the camera and raises an alert when the build plate suddenly looks empty (the print has come off).
//! It cannot see spaghetti on top of an object, warping, layer shifts, black, white or grey filament, or the first
//! ~16 minutes of a print. So the words below say "plate looks empty" and "cannot spot every failure"; they never say
//! "AI failure detection". The hub's setting is `ai_check_interval_s` (printer id -> seconds); 0 is Off and anything else
//! is On. The minute values are NOT honoured, so this screen offers Off/On and nothing about how often.
//!
//! ROUTES (hub `server.py`):
//!
//! | Route | Used for |
//! | --- | --- |
//! | `GET /v1/notification-prefs` | `{events, ai_check_interval_s, ai_check_on: {printer_id: bool}}`; an unlisted printer is On |
//! | `PUT /v1/notification-prefs/ai-check/{printer_id}` `{on: bool}` | ONE printer; `404 No such printer.`, `422` with a sentence |
//!
//! THE WHOLE-COPY `PUT /v1/notification-prefs` IS NEVER SENT FROM HERE. It writes every event switch too, and the phone
//! sends its own whole copy each time it connects, so the two would undo each other. The per-printer route touches one
//! printer and nothing else. `Hub` has no method for the whole-copy write; a test fails on any PUT but this one.
//!
//! A HUB WITHOUT THE ROUTE. An older hub has `PUT /v1/notification-prefs` but no GET on it, so it answers the GET with
//! 405 (Method Not Allowed), not 404; a hub older still answers 404. Both mean "too old". The screen then says so and
//! shows NO switch, because a switch the hub would ignore is worse than none.
//!
//! THREAT MODEL: accidents. A switch that claims a check the hub does not make, a switch that shows a state the hub did
//! not accept, one printer's tap changing another's or the alert switches. Not a hostile hub.

use serde::Serialize;
use serde_json::{json, Value};

use crate::model::Printer;

pub const LABEL: &str = "Camera check: plate looks empty";
pub const EXPLAIN: &str = "While a print runs, the hub watches the camera and tells you if the plate suddenly looks empty, for example when the print has come off. It cannot spot every failure.";
pub const OLD_HUB: &str = "The hub on your Mac is too old to switch the camera check on or off from here. Update the hub, then this will appear.";

/// The route that reads the stored settings.
pub const READ_PATH: &str = "/v1/notification-prefs";

/// `PUT` target for ONE printer.
pub fn put_path(printer_id: &str) -> String {
    format!("/v1/notification-prefs/ai-check/{}", crate::hub::path_key(printer_id))
}

/// The whole body: On or Off. Never seconds, never an event switch.
pub fn put_body(on: bool) -> Value {
    json!({ "on": on })
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Row {
    pub printer_id: String,
    pub name: String,
    pub on: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct View {
    pub label: &'static str,
    pub explain: &'static str,
    /// Set when the hub cannot do this: say it, and show no switches.
    pub unavailable: Option<String>,
    /// Only printers that have a camera, in the hub's order. Empty means the section is not shown.
    pub rows: Vec<Row>,
}

impl View {
    pub fn too_old() -> View {
        View { label: LABEL, explain: EXPLAIN, unavailable: Some(OLD_HUB.to_string()), rows: Vec::new() }
    }
}

/// What a tap answers with: the state the hub now has, or "this hub has no such route" (an older hub), in which case the
/// screen drops the switches.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SetOutcome {
    pub on: bool,
    pub unavailable: Option<String>,
}

/// A status that means "this hub has no such route" (see the module note on 405).
pub fn is_old_hub(status: u16) -> bool {
    status == 404 || status == 405
}

/// Is the check on for this printer? A printer the hub lists is as it says; an unlisted one is On.
pub fn is_on(prefs: &Value, printer_id: &str) -> bool {
    if let Some(b) = prefs.get("ai_check_on").and_then(|m| m.get(printer_id)).and_then(|v| v.as_bool()) {
        return b;
    }
    match prefs.get("ai_check_interval_s").and_then(|m| m.get(printer_id)).and_then(|v| v.as_i64()) {
        Some(secs) => secs != 0,
        None => true,
    }
}

/// The phone's `store.printers.filter { !$0.cameras.isEmpty }`.
pub fn from_hub(printers: &[Printer], prefs: &Value) -> View {
    let rows = printers
        .iter()
        .filter(|p| !p.cameras.is_empty())
        .map(|p| Row {
            printer_id: p.id.clone(),
            name: if p.name.trim().is_empty() { p.id.clone() } else { p.name.clone() },
            on: is_on(prefs, &p.id),
        })
        .collect();
    View { label: LABEL, explain: EXPLAIN, unavailable: None, rows }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn printers() -> Vec<Printer> {
        serde_json::from_value(json!([
            {"id": "u1", "name": "Snapmaker U1", "cameras": [{"id": "main"}]},
            {"id": "a1", "name": "Bambu A1", "cameras": []},
            {"id": "sv08", "name": "SV08 Max", "cameras": [{"id": "main"}, {"id": "extra"}]},
            {"id": "old"}
        ]))
        .unwrap()
    }

    #[test]
    fn only_printers_with_a_camera_are_listed_and_an_unlisted_one_is_on() {
        let v = from_hub(&printers(), &json!({"ai_check_on": {"sv08": false}, "ai_check_interval_s": {"sv08": 0}}));
        let got: Vec<_> = v.rows.iter().map(|r| (r.printer_id.as_str(), r.on)).collect();
        assert_eq!(got, vec![("u1", true), ("sv08", false)]);
        assert!(v.unavailable.is_none());
    }

    #[test]
    fn a_non_zero_stored_value_is_on_and_zero_is_off_when_the_hub_sends_only_intervals() {
        assert!(is_on(&json!({"ai_check_interval_s": {"u1": 900}}), "u1"));
        assert!(!is_on(&json!({"ai_check_interval_s": {"u1": 0}}), "u1"));
        assert!(is_on(&json!({}), "u1"));
    }

    #[test]
    fn the_body_is_on_or_off_and_nothing_else_and_the_path_is_the_one_printer() {
        assert_eq!(put_body(false), json!({"on": false}));
        assert_eq!(put_body(true), json!({"on": true}));
        assert_eq!(put_path("sv08"), "/v1/notification-prefs/ai-check/sv08");
        assert_eq!(put_path("a b/c"), "/v1/notification-prefs/ai-check/a%20b%2Fc");
    }

    #[test]
    fn the_words_say_what_the_check_does_and_do_not_claim_failure_detection() {
        for w in [LABEL, EXPLAIN] {
            let l = w.to_lowercase();
            assert!(!l.contains("ai ") && !l.contains("failure detection") && !l.contains("detects failures"), "{w}");
        }
        assert!(LABEL.contains("plate looks empty"));
        assert!(EXPLAIN.contains("cannot spot every failure"));
    }

    #[test]
    fn the_older_hub_statuses() {
        assert!(is_old_hub(404) && is_old_hub(405));
        assert!(!is_old_hub(500) && !is_old_hub(422));
    }
}
