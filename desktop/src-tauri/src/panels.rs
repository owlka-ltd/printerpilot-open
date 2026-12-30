//! THE PRINTER PAGE'S PANELS on the desktop: temperature graph, bed mesh, files, macros, system, and the console's own
//! log. The phone's `PrinterPanels.swift` is the reference; `docs/HUB-API-EXTENSIONS.md` section 7 is the wire.
//!
//! This file is a CARRIER, not a decider of words. It does three small things, each with a test:
//!
//! * names the seven reads the panels make and builds their paths (`read_path`): anything else is refused before a
//!   request is made, so the webview cannot reach an arbitrary hub route through this door;
//! * turns the hub's status into "here it is", "this printer does not have it" (404, the section is hidden, never an
//!   error box) or a sentence (`read_answer`);
//! * builds the body of the one write, for only the four actions the panels use (`command_body`).
//!
//! The page logic (macro grouping, autocomplete, presets, answering the hub's card for a decision the person has just
//! confirmed in the app) is in `src/panels.ts`, where the unit tests run it.
//!
//! THREAT MODEL: accidents. A typo'd route name, a panel sending an action it was never meant to. Not a hostile webview.

use serde::Serialize;
use serde_json::{json, Value};

use crate::controls;
use crate::model::{Printer, State};

/// route name (as the webview says it) -> hub path tail.
const READS: [(&str, &str); 7] = [
    ("console", "console"),
    ("catalog", "commands/catalog"),
    ("temps", "temps/history"),
    ("system", "system"),
    ("meshProfiles", "bed-mesh/profiles"),
    ("mesh", "bed-mesh"),
    ("endstops", "endstops"),
];

/// The only writes the panels make. `start` is NOT here: starting a file goes through the existing start screen.
pub const ACTIONS: [&str; 4] = ["gcode", "temp", "calibrate", "delete_file"];

/// `console?count=N` is clamped to the hub's 1-500; `temps/history?seconds=N` to its 10-1200.
pub fn read_path(route: &str, count: Option<u32>, seconds: Option<u32>) -> Result<String, String> {
    let tail = READS
        .iter()
        .find(|(name, _)| *name == route)
        .map(|(_, t)| *t)
        .ok_or_else(|| format!("The app asked the hub for something it does not know ({route}). Nothing was sent."))?;
    Ok(match route {
        "console" => format!("{tail}?count={}", count.unwrap_or(100).clamp(1, 500)),
        "temps" => format!("{tail}?seconds={}", seconds.unwrap_or(600).clamp(10, 1200)),
        _ => tail.to_string(),
    })
}

/// What a read came back with. `found` false = 404: the printer does not have this, hide the section. `body` is the
/// hub's JSON when `ok`. `message` is the hub's sentence when it refused (the endstops 409, a 5xx).
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PanelRead {
    pub ok: bool,
    pub found: bool,
    pub status: u16,
    pub body: Value,
    pub message: Option<String>,
}

pub fn read_answer(status: u16, body: &Value) -> PanelRead {
    let ok = (200..300).contains(&status);
    let sentence = || {
        let t = |k: &str| body.get(k).and_then(Value::as_str).map(str::trim).filter(|s| !s.is_empty()).map(str::to_string);
        match (t("reason"), t("fix")) {
            (Some(r), Some(f)) => Some(format!("{r} {f}")),
            (Some(r), None) => Some(r),
            _ => None,
        }
    };
    PanelRead {
        ok,
        found: status != 404,
        status,
        body: if ok { body.clone() } else { Value::Null },
        message: if ok || status == 404 { None } else { Some(sentence().unwrap_or_else(|| format!("The hub answered {status}."))) },
    }
}

pub fn command_body(action: &str, args: &Value, expect_state: &str, confirm_token: Option<&str>) -> Result<Value, String> {
    if !ACTIONS.contains(&action) {
        return Err(format!("The printer page does not send \"{action}\". Nothing was sent."));
    }
    if expect_state.is_empty() {
        return Err("The app did not know what state the printer was in, so nothing was sent.".to_string());
    }
    Ok(controls::request_body(action, args, expect_state, confirm_token))
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct HeadRef {
    /// The tool id to send with a temperature command; only meaningful when there is more than one head.
    pub tool: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ChamberReading {
    pub current: Option<f64>,
    pub target: Option<f64>,
}

/// What the panels need to decide what to offer. `expect_state` is held by the page and sent back with every write.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PanelPrinter {
    pub id: String,
    pub name: String,
    pub expect_state: String,
    pub state_label: String,
    /// Printing or paused.
    pub active: bool,
    /// The hub's own free states (idle, complete, cancelled) and reachable: safe to measure, check endstops, save config.
    pub free: bool,
    pub offline: bool,
    pub watch_only: bool,
    /// Offer "Read what each macro does" (`printer_source.rs`): the printer declares `macros` and is not watch-only, which has no panels.
    pub source_offered: bool,
    pub capabilities: Vec<String>,
    pub heads: Vec<HeadRef>,
    pub has_bed: bool,
    pub chamber: Option<ChamberReading>,
    /// Current nozzle / bed readings, for the "since you opened this page" graph used when the hub keeps no history.
    pub nozzle_c: Option<f64>,
    pub bed_c: Option<f64>,
    /// The file of the job on the printer while one is printing or paused, so Delete is not offered for it.
    pub job_file: Option<String>,
}

pub fn describe(p: &Printer) -> PanelPrinter {
    let offline = !p.online || p.state == State::Offline;
    let temps = p.temps.as_ref();
    let heads = temps
        .map(|t| {
            t.nozzles
                .iter()
                .map(|n| HeadRef {
                    tool: n.id.as_ref().map(|v| match v {
                        Value::String(s) => s.clone(),
                        other => other.to_string(),
                    }),
                })
                .collect()
        })
        .unwrap_or_default();
    PanelPrinter {
        id: p.id.clone(),
        name: p.display_name(),
        expect_state: controls::state_word(if offline { State::Offline } else { p.state }).to_string(),
        state_label: if offline { State::Offline.label() } else { p.state.label() }.to_string(),
        active: !offline && p.state.is_active_job(),
        free: !offline && matches!(p.state, State::Idle | State::Complete | State::Cancelled),
        offline,
        watch_only: p.tier.as_deref() == Some("watch"),
        source_offered: p.tier.as_deref() != Some("watch") && p.capabilities.iter().any(|c| c == "macros"),
        capabilities: p.capabilities.clone(),
        heads,
        has_bed: temps.map(|t| t.bed.is_some()).unwrap_or(false),
        chamber: temps.and_then(|t| t.chamber.as_ref()).map(|c| ChamberReading { current: c.current, target: c.target }),
        nozzle_c: temps.and_then(|t| t.active_nozzle()).and_then(|n| n.current),
        bed_c: temps.and_then(|t| t.bed.as_ref()).and_then(|b| b.current),
        job_file: if !offline && p.state.is_active_job() { p.job.as_ref().and_then(|j| j.file.clone()) } else { None },
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn printer(j: Value) -> Printer {
        serde_json::from_value(j).unwrap()
    }

    #[test]
    fn only_the_seven_named_reads_have_a_path() {
        assert_eq!(read_path("catalog", None, None).unwrap(), "commands/catalog");
        assert_eq!(read_path("meshProfiles", None, None).unwrap(), "bed-mesh/profiles");
        assert_eq!(read_path("mesh", None, None).unwrap(), "bed-mesh");
        assert!(read_path("files/delete", None, None).is_err());
        assert!(read_path("../x", None, None).is_err());
        assert!(read_path("", None, None).is_err());
    }

    #[test]
    fn count_and_seconds_are_clamped_to_what_the_hub_accepts() {
        assert_eq!(read_path("console", None, None).unwrap(), "console?count=100");
        assert_eq!(read_path("console", Some(0), None).unwrap(), "console?count=1");
        assert_eq!(read_path("console", Some(9000), None).unwrap(), "console?count=500");
        assert_eq!(read_path("temps", None, Some(1)).unwrap(), "temps/history?seconds=10");
        assert_eq!(read_path("temps", None, Some(99999)).unwrap(), "temps/history?seconds=1200");
    }

    #[test]
    fn a_404_is_not_found_and_carries_no_message() {
        let r = read_answer(404, &json!({"reason": "no such thing"}));
        assert!(!r.found && !r.ok && r.message.is_none());
    }

    #[test]
    fn a_409_keeps_the_hubs_sentence() {
        let r = read_answer(409, &json!({"reason": "Klipper is busy.", "fix": "Try after the print."}));
        assert!(r.found && !r.ok);
        assert_eq!(r.message.as_deref(), Some("Klipper is busy. Try after the print."));
    }

    #[test]
    fn a_200_carries_the_body() {
        let r = read_answer(200, &json!({"count": 2}));
        assert!(r.ok && r.found && r.body["count"] == 2 && r.message.is_none());
    }

    #[test]
    fn the_write_is_limited_to_the_four_panel_actions() {
        for a in ACTIONS {
            assert!(command_body(a, &json!({}), "idle", None).is_ok(), "{a}");
        }
        for a in ["start", "stop", "home", "jog", "extrude", "exclude_object", ""] {
            assert!(command_body(a, &json!({}), "idle", None).is_err(), "{a}");
        }
        assert!(command_body("gcode", &json!({}), "", None).is_err());
    }

    #[test]
    fn the_token_rides_only_on_a_resend() {
        let first = command_body("delete_file", &json!({"path": "a.gcode"}), "idle", None).unwrap();
        assert!(first.get("confirm_token").is_none());
        let again = command_body("delete_file", &json!({"path": "a.gcode"}), "idle", Some("tok")).unwrap();
        assert_eq!(again["confirm_token"], "tok");
        assert_eq!(again["args"]["path"], "a.gcode");
        assert_eq!(again["expect_state"], "idle");
    }

    #[test]
    fn describe_reads_heads_chamber_and_state() {
        let p = printer(json!({
            "id": "u1", "name": "U1", "online": true, "state": "idle", "tier": "full",
            "capabilities": ["temps", "delete_files"],
            "temps": {"nozzles": [{"id": 0, "current": 20.0}, {"id": "1"}], "bed": {"current": 21.0}, "chamber": {"current": 30.0}}
        }));
        let d = describe(&p);
        assert!(d.free && !d.active && !d.offline && !d.watch_only);
        assert_eq!(d.heads.len(), 2);
        assert_eq!(d.heads[0].tool.as_deref(), Some("0"));
        assert_eq!(d.heads[1].tool.as_deref(), Some("1"));
        assert!(d.has_bed);
        assert_eq!(d.chamber.unwrap().current, Some(30.0));
        assert_eq!(d.expect_state, "idle");
    }

    #[test]
    fn a_printing_printer_is_active_and_not_free() {
        let d = describe(&printer(json!({"id": "a", "online": true, "state": "printing"})));
        assert!(d.active && !d.free);
        let off = describe(&printer(json!({"id": "a", "online": false, "state": "idle"})));
        assert!(off.offline && !off.free && off.expect_state == "offline");
    }

    #[test]
    fn the_job_file_is_named_only_while_a_job_is_on() {
        let p = describe(&printer(json!({"id": "a", "online": true, "state": "paused", "job": {"file": "x.gcode"}})));
        assert_eq!(p.job_file.as_deref(), Some("x.gcode"));
        let done = describe(&printer(json!({"id": "a", "online": true, "state": "complete", "job": {"file": "x.gcode"}})));
        assert_eq!(done.job_file, None);
    }

    /// MUTANT: offered without the `macros` capability (a dead door), or to a watch-only printer (which has no panels).
    #[test]
    fn the_macro_source_is_offered_only_when_the_printer_declares_macros_and_is_not_watch_only() {
        let d = |tier: &str, caps: Value| describe(&printer(json!({"id": "a", "online": true, "state": "idle", "tier": tier, "capabilities": caps})));
        assert!(d("full", json!(["macros"])).source_offered);
        assert!(!d("full", json!(["files"])).source_offered);
        assert!(!d("watch", json!(["macros"])).source_offered);
    }
}
