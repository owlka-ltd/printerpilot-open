use super::*;
use crate::model::{Fan, Nozzle, Printer, Reading, Temps};
use serde_json::json;

fn printer(v: Value) -> Printer {
    serde_json::from_value(v).expect("a printer")
}

const ALL_CAPS: [&str; 10] = ["pause", "resume", "stop", "speed", "fans", "temps", "light", "z_offset", "skip_objects", "start"];

fn klipper() -> Printer {
    printer(json!({
        "id": "sv08", "name": "SV08 Max", "model": "SV08 Max", "family": "moonraker", "online": true,
        "state": "printing", "tier": "full", "capabilities": ALL_CAPS,
        "speed_factor": 1.25, "flow_factor": 0.97, "light_on": true, "z_offset": -0.04,
        "temps": {"nozzles": [{"id": "0", "current": 219.6, "target": 220.0}], "bed": {"current": 60.1, "target": 60.0}},
        "fans": [{"name": "fan", "label": "Part fan", "pct": 40, "controllable": false},
                 {"name": "exhaust", "label": "Exhaust", "pct": 20.0, "controllable": true}]
    }))
}

fn bambu() -> Printer {
    printer(json!({
        "id": "a1", "name": "Bambu A1", "model": "A1", "family": "bambu", "online": true, "state": "paused",
        "tier": "control", "capabilities": ALL_CAPS, "speed_factor": 1.24, "speed_level": "Sport",
        "temps": {"nozzles": [{"id": "0", "current": 200.0, "target": 200.0}], "bed": {"current": 60.0, "target": 60.0}}
    }))
}

fn u1() -> Printer {
    let mut p = klipper();
    p.id = "u1".into();
    p.model = Some("U1".into());
    p.temps = Some(Temps {
        nozzles: ["extruder", "extruder1", "extruder2", "extruder3"]
            .iter()
            .map(|id| Nozzle { id: Some(json!(id)), current: Some(30.0), target: Some(0.0), active: None })
            .collect(),
        bed: Some(Reading { current: Some(30.0), target: Some(0.0) }),
        chamber: None,
    });
    p
}

// ---------------------------------------------------------------------------- the answer

#[test]
fn the_hubs_five_answers_map_to_five_outcomes() {
    assert_eq!(interpret(200, &json!({"ok": true, "state": "printing", "result": {}})), Outcome::Sent { response: None });
    assert_eq!(interpret(200, &json!({"ok": true, "response": "ok"})), Outcome::Sent { response: Some("ok".into()) });
    assert_eq!(
        interpret(409, &json!({"error": "state_changed"})),
        Outcome::StateChanged { message: STATE_CHANGED_MESSAGE.into() }
    );
    match interpret(428, &json!({"confirm_token": "tok", "expires_in_s": 60,
        "card": {"title": "Confirm: stop", "what_happens": "Run 'stop' on u1.", "why_risky": "A cancelled print cannot be resumed."}}))
    {
        Outcome::NeedsConfirm { token, card, expires_in_s } => {
            assert_eq!(token, "tok");
            assert_eq!(expires_in_s, 60);
            assert_eq!(card.title, "Confirm: stop");
            assert_eq!(card.what_happens, "Run 'stop' on u1.");
            assert_eq!(card.why_risky, "A cancelled print cannot be resumed.");
        }
        o => panic!("{o:?}"),
    }
    assert_eq!(
        interpret(422, &json!({"reason": "Bad pct.", "fix": "Pick a number."})),
        Outcome::Refused { message: "Bad pct. Pick a number.".into() }
    );
    assert_eq!(
        interpret(502, &json!({"reason": "The hub cannot see this printer right now.", "fix": "Check the printer is on."})),
        Outcome::Refused { message: "The hub cannot see this printer right now. Check the printer is on.".into() }
    );
    assert_eq!(
        interpret(503, &json!({"reason": "The PrinterPilot kill switch is on.", "fix": "Commands are paused."})),
        Outcome::KillSwitch { message: "The PrinterPilot kill switch is on. Commands are paused.".into() }
    );
}

#[test]
fn a_refusal_with_no_words_still_says_nothing_was_sent() {
    match interpret(500, &Value::Null) {
        Outcome::Refused { message } => assert!(!message.contains("500") && message.contains("Try again in a moment") && message.contains("Nothing was sent"), "{message}"),
        o => panic!("{o:?}"),
    }
}

#[test]
fn a_428_with_no_token_cannot_be_confirmed_so_it_is_a_refusal() {
    assert!(matches!(interpret(428, &json!({"card": {"title": "x"}})), Outcome::Refused { .. }));
}

// ---------------------------------------------------------------------------- the body

#[test]
fn every_body_carries_expect_state_and_only_a_resend_carries_a_token() {
    let first = request_body("pause", &json!({}), "printing", None);
    assert_eq!(first, json!({"action": "pause", "args": {}, "expect_state": "printing"}));
    assert!(first.get("confirm_token").is_none());
    let again = request_body("pause", &json!({}), "printing", Some("tok"));
    assert_eq!(again["confirm_token"], "tok");
    assert_eq!(again["expect_state"], "printing");
    // An empty token is no token.
    assert!(request_body("pause", &json!({}), "printing", Some("")).get("confirm_token").is_none());
}

#[test]
fn each_request_becomes_the_hubs_exact_action_and_args() {
    let w = |r: ControlRequest| r.wire().unwrap();
    assert_eq!(w(ControlRequest::Pause), ("pause", json!({})));
    assert_eq!(w(ControlRequest::Resume), ("resume", json!({})));
    assert_eq!(w(ControlRequest::Stop), ("stop", json!({})));
    assert_eq!(w(ControlRequest::Speed { pct: 125.0 }), ("speed", json!({"pct": 125})));
    assert_eq!(w(ControlRequest::Flow { pct: 97.0 }), ("flow", json!({"pct": 97})));
    assert_eq!(
        w(ControlRequest::Nozzle { tool: Some("extruder1".into()), target: 210.0 }),
        ("temp", json!({"heater": "nozzle", "tool": "extruder1", "target": 210}))
    );
    assert_eq!(w(ControlRequest::Nozzle { tool: None, target: 0.0 }), ("temp", json!({"heater": "nozzle", "target": 0})));
    assert_eq!(w(ControlRequest::Bed { target: 60.0 }), ("temp", json!({"heater": "bed", "target": 60})));
    assert_eq!(w(ControlRequest::Fan { name: "exhaust".into(), pct: 50.0 }), ("fan", json!({"name": "exhaust", "pct": 50})));
    assert_eq!(w(ControlRequest::Light { on: false, flash: false }), ("light", json!({"on": false})));
    // The phone's Flash button: Bambu's flashing chamber light, always "on".
    assert_eq!(w(ControlRequest::Light { on: false, flash: true }), ("light", json!({"on": true, "mode": "flashing"})));
    // The phone's Emergency stop: M112 through the console action, which the hub always answers with a card.
    assert_eq!(w(ControlRequest::EmergencyStop), ("gcode", json!({"line": "M112"})));
    assert_eq!(
        w(ControlRequest::SkipObjects { names: vec!["a".into(), "b".into()] }),
        ("exclude_object", json!({"names": ["a", "b"]}))
    );
}

#[test]
fn nonsense_is_refused_before_anything_is_sent() {
    assert!(ControlRequest::Speed { pct: 0.0 }.wire().is_err());
    assert!(ControlRequest::Speed { pct: f64::NAN }.wire().is_err());
    assert!(ControlRequest::Bed { target: -5.0 }.wire().is_err());
    assert!(ControlRequest::Bed { target: 999.0 }.wire().is_err());
    assert!(ControlRequest::Fan { name: "x".into(), pct: 101.0 }.wire().is_err());
    assert!(ControlRequest::Fan { name: String::new(), pct: 10.0 }.wire().is_err());
    assert!(ControlRequest::SkipObjects { names: vec![] }.wire().is_err());
}

#[test]
fn the_z_line_is_two_decimals_with_a_full_stop_and_a_sign_only_when_negative() {
    assert_eq!(z_line_to_send(-0.05).unwrap(), "SET_GCODE_OFFSET Z_ADJUST=-0.05 MOVE=1");
    assert_eq!(z_line_to_send(0.01).unwrap(), "SET_GCODE_OFFSET Z_ADJUST=0.01 MOVE=1");
    assert_eq!(z_line_to_send(-0.01).unwrap(), "SET_GCODE_OFFSET Z_ADJUST=-0.01 MOVE=1");
    assert_eq!(z_line_to_send(0.05).unwrap(), "SET_GCODE_OFFSET Z_ADJUST=0.05 MOVE=1");
    assert_eq!(z_line_to_send(-0.0001).unwrap(), "SET_GCODE_OFFSET Z_ADJUST=0.00 MOVE=1", "never -0.00");
    assert!(z_line_to_send(1.5).is_err());
    assert!(z_line_to_send(f64::INFINITY).is_err());
    let (a, args) = ControlRequest::ZOffset { mm: -0.05 }.wire().unwrap();
    assert_eq!((a, args), ("gcode", json!({"line": "SET_GCODE_OFFSET Z_ADJUST=-0.05 MOVE=1"})));
}

#[test]
fn the_z_reading_is_signed_and_honest_about_not_knowing() {
    assert_eq!(z_line(Some(-0.04)), "Offset -0.04 mm");
    assert_eq!(z_line(Some(0.1)), "Offset +0.10 mm");
    assert_eq!(z_line(Some(-0.001)), "Offset +0.00 mm");
    assert!(z_line(None).contains("did not say"));
}

// ---------------------------------------------------------------------------- the auto-resend rule

fn card() -> Outcome {
    Outcome::NeedsConfirm { token: "t".into(), card: Card { title: "".into(), what_happens: "".into(), why_risky: "".into() }, expires_in_s: 60 }
}

#[test]
fn only_stop_and_skip_are_answered_for_the_customer_and_only_after_they_said_yes() {
    let skip = ControlRequest::SkipObjects { names: vec!["a".into()] };
    assert_eq!(auto_resend_token(&ControlRequest::Stop, true, false, &card()), Some("t"));
    assert_eq!(auto_resend_token(&skip, true, false, &card()), Some("t"));
    // Not confirmed in the app: the hub's card is shown instead.
    assert_eq!(auto_resend_token(&ControlRequest::Stop, false, false, &card()), None);
    assert_eq!(auto_resend_token(&skip, false, false, &card()), None);
    // Everything else is the hub's decision and is always shown, even if a caller claims a confirmation.
    for r in [
        ControlRequest::Pause,
        ControlRequest::Resume,
        ControlRequest::Speed { pct: 300.0 },
        ControlRequest::Flow { pct: 50.0 },
        ControlRequest::Nozzle { tool: None, target: 0.0 },
        ControlRequest::Bed { target: 0.0 },
        ControlRequest::Fan { name: "f".into(), pct: 0.0 },
        ControlRequest::Light { on: true, flash: false },
        ControlRequest::Light { on: true, flash: true },
        ControlRequest::EmergencyStop,
        ControlRequest::ZOffset { mm: 0.05 },
    ] {
        assert_eq!(auto_resend_token(&r, true, false, &card()), None, "{r:?}");
    }
    // Never twice.
    assert_eq!(auto_resend_token(&ControlRequest::Stop, true, true, &card()), None);
    // Only a card is answered.
    assert_eq!(auto_resend_token(&ControlRequest::Stop, true, false, &Outcome::Refused { message: "x".into() }), None);
}

// ---------------------------------------------------------------------------- what is offered

#[test]
fn a_running_klipper_printer_offers_everything_it_declares() {
    let v = build(&klipper());
    assert!(v.offered);
    assert_eq!(v.expect_state, "printing");
    assert!(v.can_pause && !v.can_resume && v.can_stop && v.can_skip_objects);
    let s = v.speed.unwrap();
    assert_eq!((s.kind, s.current_pct, s.min, s.max, s.step), (SpeedKind::Slider, Some(125), 50, 250, 5));
    assert_eq!(v.flow.unwrap().current_pct, 97);
    assert_eq!(v.light.unwrap().on, Some(true));
    assert_eq!(v.z_offset.unwrap().line, "Offset -0.04 mm");
    assert_eq!(v.fans.len(), 2);
    assert!(!v.fans[0].controllable && v.fans[1].controllable);
    assert_eq!(v.fans[1].pct, Some(20));
    assert_eq!(v.heaters.len(), 2);
}

#[test]
fn pause_is_for_a_running_print_and_resume_for_a_held_one() {
    let mut p = klipper();
    p.state = State::Paused;
    let v = build(&p);
    assert!(!v.can_pause && v.can_resume);
    assert_eq!(v.expect_state, "paused");
}

#[test]
fn nothing_is_offered_offline_or_on_a_watch_tier_printer() {
    let mut off = klipper();
    off.online = false;
    assert!(!build(&off).offered, "an offline printer is offered nothing");
    let mut st_off = klipper();
    st_off.state = State::Offline;
    assert!(!build(&st_off).offered, "a printer the hub calls offline is offered nothing");
    let mut watch = klipper();
    watch.tier = Some("watch".into());
    assert!(!build(&watch).offered, "a watch-tier printer is offered nothing");
}

/// The phone's `PrinterControlCards.swift`: heaters, fans, the light and the emergency stop in every state the printer
/// is reachable in; the print's own controls only while a print is running or paused.
#[test]
fn with_no_print_running_the_heaters_fans_light_and_emergency_stop_are_still_offered() {
    for st in [State::Idle, State::Complete, State::Cancelled, State::Error, State::Unknown] {
        let mut p = klipper();
        p.state = st;
        let v = build(&p);
        assert!(v.offered, "{st:?}");
        assert_eq!(v.expect_state, state_word(st), "{st:?}: the state sent back is the one on screen");
        assert_eq!(v.heaters.len(), 2, "{st:?}: nozzle and bed");
        assert_eq!(v.fans.len(), 2, "{st:?}");
        assert!(v.light.is_some(), "{st:?}");
        assert!(v.can_emergency_stop, "{st:?}");
        // The print's own controls are not drawn: there is no print to act on.
        assert!(!v.can_pause && !v.can_resume && !v.can_stop, "{st:?}");
        assert!(v.speed.is_none() && v.flow.is_none() && v.z_offset.is_none() && !v.can_skip_objects, "{st:?}");
    }
}

#[test]
fn the_emergency_stop_needs_stop_and_is_never_offered_on_a_bambu() {
    assert!(build(&klipper()).can_emergency_stop);
    assert!(!build(&bambu()).can_emergency_stop, "a Bambu has no M112");
    let mut p = klipper();
    p.capabilities.retain(|c| c != "stop");
    assert!(!build(&p).can_emergency_stop);
}

#[test]
fn only_a_bambu_light_can_flash() {
    assert!(build(&bambu()).light.unwrap().can_flash);
    assert!(!build(&klipper()).light.unwrap().can_flash);
}

#[test]
fn the_card_button_and_the_panel_agree_in_every_state() {
    // status.rs offers the card's "Controls" button by the same rule, so it never leads to an empty page.
    for st in [State::Idle, State::Printing, State::Paused, State::Complete, State::Error] {
        let mut p = klipper();
        p.state = st;
        assert_eq!(is_offered(&p), build(&p).offered, "{st:?}");
    }
}

#[test]
fn a_control_needs_its_capability() {
    for (cap, check) in [
        ("pause", (|v: &ControlsView| !v.can_pause) as fn(&ControlsView) -> bool),
        ("stop", |v| !v.can_stop),
        ("speed", |v| v.speed.is_none() && v.flow.is_none()),
        ("temps", |v| v.heaters.is_empty()),
        ("fans", |v| v.fans.is_empty()),
        ("light", |v| v.light.is_none()),
        ("z_offset", |v| v.z_offset.is_none()),
        ("skip_objects", |v| !v.can_skip_objects),
    ] {
        let mut p = klipper();
        p.capabilities.retain(|c| c != cap);
        assert!(check(&build(&p)), "dropping `{cap}` should remove its control");
    }
    let mut p = klipper();
    p.state = State::Paused;
    p.capabilities.retain(|c| c != "resume");
    assert!(!build(&p).can_resume);
}

#[test]
fn flow_is_offered_only_when_the_printer_reports_it_and_never_on_a_bambu() {
    let mut p = klipper();
    p.flow_factor = None;
    assert!(build(&p).flow.is_none(), "a hub that predates flow_factor must not get a flow control");
    let mut b = bambu();
    b.flow_factor = Some(1.0);
    assert!(build(&b).flow.is_none(), "a Bambu has no flow command");
}

#[test]
fn a_light_claims_a_state_only_when_the_hub_said_one() {
    let mut p = klipper();
    p.light_on = None;
    assert_eq!(build(&p).light.unwrap().on, None);
    p.light_on = Some(false);
    assert_eq!(build(&p).light.unwrap().on, Some(false));
}

#[test]
fn a_bambu_gets_four_named_speeds_with_the_live_one_marked() {
    let v = build(&bambu());
    let s = v.speed.unwrap();
    assert_eq!(s.kind, SpeedKind::Levels);
    let got: Vec<(String, u32, bool)> = s.levels.iter().map(|l| (l.label.clone(), l.pct, l.current)).collect();
    assert_eq!(
        got,
        vec![
            ("Silent".to_string(), 50, false),
            ("Standard".to_string(), 100, false),
            ("Sport".to_string(), 124, true),
            ("Ludicrous".to_string(), 166, false)
        ]
    );
    assert_eq!(s.current_pct, Some(124));
    // A level the app has never heard of marks none rather than the wrong one.
    let mut b = bambu();
    b.speed_level = Some("Warp".into());
    assert!(build(&b).speed.unwrap().levels.iter().all(|l| !l.current));
    b.speed_level = None;
    assert!(build(&b).speed.unwrap().levels.iter().all(|l| !l.current));
}

#[test]
fn heaters_are_labelled_head_1_to_4_on_the_u1_and_nozzle_on_a_single_head() {
    let v = build(&u1());
    let heads: Vec<(String, Option<String>)> = v.heaters.iter().filter(|h| h.heater == "nozzle").map(|h| (h.label.clone(), h.tool.clone())).collect();
    assert_eq!(
        heads,
        vec![
            ("Head 1".to_string(), Some("extruder".to_string())),
            ("Head 2".to_string(), Some("extruder1".to_string())),
            ("Head 3".to_string(), Some("extruder2".to_string())),
            ("Head 4".to_string(), Some("extruder3".to_string())),
        ]
    );
    let one = build(&klipper());
    assert_eq!(one.heaters[0].label, "Nozzle");
    assert_eq!(one.heaters[0].tool, None, "a single head needs no tool");
    assert_eq!(one.heaters[1].label, "Bed");
    assert_eq!(nozzle_label(2, 4), "Head 3");
    assert_eq!(nozzle_label(0, 1), "Nozzle");
}

#[test]
fn temperature_ceilings_are_300_nozzle_310_on_an_sv08_and_110_bed() {
    let sv = build(&klipper());
    assert_eq!(sv.heaters[0].max, 310.0);
    assert_eq!(sv.heaters[1].max, 110.0);
    let other = build(&u1());
    assert_eq!(other.heaters[0].max, 300.0);
    assert_eq!(other.heaters.last().unwrap().max, 110.0);
}

// MUTATION: drop the H3C branch from `nozzle_max_for` (or match the model case-sensitively) -> red.
#[test]
fn an_h3c_nozzle_goes_to_350_and_the_hub_ceiling_still_takes_it() {
    let mut nozzles = Vec::new();
    for i in 0..9 {
        nozzles.push(json!({"id": format!("tool{i}"), "current": 25.0, "target": 0.0}));
    }
    let h3c = printer(json!({
        "id": "h3c", "name": "H3C", "model": "Bambu Lab h3c", "family": "bambu", "online": true, "state": "idle",
        "capabilities": ["temps"], "temps": {"nozzles": nozzles, "bed": {"current": 25.0, "target": 0.0}}
    }));
    assert_eq!(nozzle_max_for(&h3c), 350.0);
    assert_eq!(bed_max_for(&h3c), 120.0);
    assert_eq!(bed_max_for(&klipper()), 110.0);
    let v = build(&h3c);
    assert_eq!(v.heaters.len(), 10);
    assert!(v.heaters[..9].iter().all(|h| h.max == 350.0), "every PrintTool row offers 350");
    assert_eq!(v.heaters[9].max, 120.0, "the H3C bed row offers 120");
    assert_eq!(nozzle_max_for(&klipper()), 310.0);
    assert_eq!(nozzle_max_for(&u1()), 300.0);
    // The Rust validation of the request takes the H3C's top value: nothing the editor offers is refused here.
    assert!(ControlRequest::Nozzle { tool: Some("tool0".into()), target: 350.0 }.wire().is_ok());
}

#[test]
fn fans_keep_the_printers_label_and_read_only_ones_are_marked() {
    let mut p = klipper();
    p.fans.push(Fan { name: "x".into(), label: None, pct: None, controllable: false });
    let f = build(&p).fans;
    assert_eq!(f[0].label, "Part fan");
    assert_eq!(f[2].label, "x");
    assert_eq!(f[2].pct, None);
}

// ---------------------------------------------------------------------------- the plate

#[test]
fn the_plate_is_drawn_from_the_hubs_outlines_with_current_and_skipped_marked() {
    let v = objects_view(&json!({
        "bed": {"width": 200.0, "height": 100.0}, "current_object": "b", "excluded": ["c"],
        "objects": [
            {"name": "a", "center": [50.0, 50.0], "polygon": [[0.0, 0.0], [100.0, 0.0], [100.0, 100.0]]},
            {"name": "b", "center": [150.0, 25.0], "polygon": []},
            {"name": "c", "center": [], "polygon": [[100.0, 0.0], [200.0, 0.0], [200.0, 50.0]]}
        ]
    }));
    assert_eq!(v.aspect, 2.0);
    assert_eq!(v.objects.len(), 3);
    assert!(v.objects[1].current && !v.objects[0].current);
    assert!(v.objects[2].skipped && !v.objects[0].skipped);
    // Front of the bed (y = 0) is the bottom of the picture (1.0).
    assert_eq!(v.objects[0].points, "0.0000,1.0000 0.5000,1.0000 0.5000,0.0000");
    assert_eq!((v.objects[0].cx, v.objects[0].cy), (0.25, 0.5));
    assert!(v.objects[1].points.is_empty(), "no outline is drawn as nothing, not as a guess");
    assert!(v.note.is_none());
}

#[test]
fn a_print_with_no_labelled_objects_says_so() {
    let v = objects_view(&json!({"objects": [], "excluded": []}));
    assert!(v.objects.is_empty() && v.note.is_some());
}

// ------------------------------------------------------------ many objects: numbers and labels

fn grid(rows: usize, cols: usize, with_hub_fields: bool) -> serde_json::Value {
    let mut objs = Vec::new();
    for r in 0..rows {
        for c in 0..cols {
            let n = r * cols + c + 1;
            let (cx, cy) = (c as f64 * 50.0 + 25.0, r as f64 * 50.0 + 25.0);
            // Listed back row first, so list order is NOT plate order.
            let mut o = json!({
                "name": format!("dragon_ID_{}_copy_0", c * rows + r), "center": [cx, cy],
                "polygon": [[cx - 10.0, cy - 10.0], [cx + 10.0, cy - 10.0], [cx + 10.0, cy + 10.0], [cx - 10.0, cy + 10.0]]
            });
            if with_hub_fields {
                o["label"] = json!(format!("Dragon {n}"));
                o["number"] = json!(n);
            }
            objs.insert(0, o);
        }
    }
    json!({"bed": {"width": 50.0 * cols as f64, "height": 50.0 * rows as f64}, "excluded": [], "objects": objs})
}

#[test]
fn an_older_hub_with_no_label_or_number_gets_short_names_and_plate_order() {
    let v = objects_view(&grid(3, 4, false));
    let mut by_number: Vec<_> = v.objects.iter().collect();
    by_number.sort_by_key(|o| o.number);
    assert_eq!(by_number.iter().map(|o| o.number).collect::<Vec<_>>(), (1..=12).collect::<Vec<_>>());
    // Number 1 is the front-left object (y = 25, x = 25); 4 is the end of the front row; 5 starts the next row back.
    assert!((by_number[0].cx - 0.125).abs() < 1e-9 && (by_number[0].cy - (1.0 - 25.0 / 150.0)).abs() < 1e-9);
    assert!(by_number[3].cx > by_number[2].cx && (by_number[3].cy - by_number[0].cy).abs() < 1e-9);
    assert!(by_number[4].cy < by_number[0].cy, "the second row is further back");
    assert!(by_number[0].label.starts_with("Object "), "{}", by_number[0].label);
}

#[test]
fn the_hubs_label_and_number_win_when_every_object_has_a_distinct_number() {
    let v = objects_view(&grid(2, 3, true));
    for o in &v.objects {
        assert_eq!(o.label, format!("Dragon {}", o.number));
    }
    let mut nums: Vec<u32> = v.objects.iter().map(|o| o.number).collect();
    nums.sort();
    assert_eq!(nums, vec![1, 2, 3, 4, 5, 6]);
}

#[test]
fn a_half_numbered_or_repeating_plate_falls_back_to_plate_order() {
    let mut w = grid(1, 3, true);
    w["objects"][0].as_object_mut().unwrap().remove("number");
    let v = objects_view(&w);
    let mut nums: Vec<u32> = v.objects.iter().map(|o| o.number).collect();
    nums.sort();
    assert_eq!(nums, vec![1, 2, 3]);
    let mut w = grid(1, 3, true);
    for o in w["objects"].as_array_mut().unwrap() {
        o["number"] = json!(1);
    }
    let v = objects_view(&w);
    let mut nums: Vec<u32> = v.objects.iter().map(|o| o.number).collect();
    nums.sort();
    assert_eq!(nums, vec![1, 2, 3], "a repeated number never reaches the screen");
}

#[test]
fn short_names_follow_the_iphones_rule() {
    assert_eq!(short_name("arm_ID_3_copy_0"), "Object 4");
    assert_eq!(short_name("left_ear_big_thing"), "ear big thing");
    assert_eq!(short_name("cube"), "cube");
}

#[test]
fn the_hubs_number_beats_plate_order_when_they_disagree() {
    let w = json!({"bed": {"width": 100.0, "height": 100.0}, "excluded": [], "objects": [
        {"name": "left", "center": [10.0, 50.0], "polygon": [[5.0,45.0],[15.0,45.0],[15.0,55.0],[5.0,55.0]], "number": 2, "label": "B"},
        {"name": "right", "center": [90.0, 50.0], "polygon": [[85.0,45.0],[95.0,45.0],[95.0,55.0],[85.0,55.0]], "number": 1, "label": "A"}
    ]});
    let v = objects_view(&w);
    assert_eq!(v.objects.iter().find(|o| o.name == "right").unwrap().number, 1, "plate order would have said 2");
    assert_eq!(v.objects.iter().find(|o| o.name == "left").unwrap().number, 2);
}

#[test]
fn a_row_that_is_a_hair_off_true_is_still_read_left_to_right() {
    // Three objects in one row, the middle one 1 mm further back. Sorting on y alone would number them 1, 3, 2 by x.
    let sq = |cx: f64, cy: f64| json!([[cx - 5.0, cy - 5.0], [cx + 5.0, cy - 5.0], [cx + 5.0, cy + 5.0], [cx - 5.0, cy + 5.0]]);
    let w = json!({"bed": {"width": 100.0, "height": 100.0}, "excluded": [], "objects": [
        {"name": "c", "center": [80.0, 50.0], "polygon": sq(80.0, 50.0)},
        {"name": "b", "center": [50.0, 51.0], "polygon": sq(50.0, 51.0)},
        {"name": "a", "center": [20.0, 50.0], "polygon": sq(20.0, 50.0)}
    ]});
    let v = objects_view(&w);
    let n = |name: &str| v.objects.iter().find(|o| o.name == name).unwrap().number;
    assert_eq!((n("a"), n("b"), n("c")), (1, 2, 3));
}

// ---------------------------------------------------------------------------- moving, extruding, calibrating (slice 2b)

fn with_motion(mut p: Printer) -> Printer {
    p.capabilities.extend(["jog", "extrude", "calibrate"].map(String::from));
    p
}

/// The phone's MovementCard / ExtrusionCard / CalibrationCard: offered in `PrinterRules.isIdle` states only.
#[test]
fn moving_extruding_and_calibrating_are_offered_only_when_the_printer_is_not_on_a_print() {
    for st in [State::Idle, State::Complete, State::Cancelled, State::Error] {
        let mut p = with_motion(klipper());
        p.state = st;
        let v = build(&p);
        assert!(v.motion.is_some() && v.extrude.is_some() && !v.calibrations.is_empty(), "{st:?}");
        assert_eq!(v.idle_only_note, None, "{st:?}");
    }
    for st in [State::Printing, State::Paused] {
        let mut p = with_motion(klipper());
        p.state = st;
        let v = build(&p);
        assert!(v.motion.is_none() && v.extrude.is_none() && v.calibrations.is_empty(), "{st:?}");
        assert_eq!(v.idle_only_note.as_deref(), Some("Only available when the printer is idle."), "{st:?}: says why");
    }
    // A printer with none of the three is told nothing about them.
    let mut plain = klipper();
    plain.state = State::Printing;
    assert_eq!(build(&plain).idle_only_note, None);
    // Unknown is not idle: the phone does not move a head it cannot see the state of.
    let mut unk = with_motion(klipper());
    unk.state = State::Unknown;
    assert!(build(&unk).motion.is_none());
}

#[test]
fn each_needs_its_own_capability_and_the_phones_steps() {
    let mut p = klipper();
    p.state = State::Idle;
    p.capabilities.push("jog".into());
    let v = build(&p);
    let m = v.motion.expect("jog");
    assert_eq!((m.xy_steps, m.xy_default, m.z_steps, m.z_default), (vec![1.0, 10.0, 50.0], 10.0, vec![0.1, 1.0, 10.0], 1.0));
    assert!(v.extrude.is_none() && v.calibrations.is_empty());
    let mut e = klipper();
    e.state = State::Idle;
    e.capabilities.push("extrude".into());
    let x = build(&e).extrude.expect("extrude");
    assert_eq!((x.retracts, x.length_default, x.speeds, x.speed_default), (vec![-1.0, -5.0], 10.0, vec![1.0, 3.0, 5.0, 10.0], 5.0));
}

#[test]
fn the_sv08_also_levels_its_gantry_and_every_calibration_is_asked_about_first() {
    let mut sv08 = with_motion(klipper());
    sv08.state = State::Idle;
    let kinds: Vec<_> = build(&sv08).calibrations.iter().map(|c| c.kind.clone()).collect();
    assert_eq!(kinds, ["qgl", "bed_mesh"]);
    let mut u = with_motion(u1());
    u.state = State::Idle;
    let c = build(&u).calibrations;
    assert_eq!(c.len(), 1);
    assert_eq!((c[0].kind.as_str(), c[0].question.as_str()), ("bed_mesh", "Run Bed mesh?"));
    assert!(c[0].detail.contains("Make sure the bed is clear"));
}

#[test]
fn motion_requests_go_to_the_hub_in_its_own_words_and_nonsense_never_leaves() {
    let w = |r: ControlRequest| r.wire().unwrap();
    assert_eq!(w(ControlRequest::Jog { axis: "x".into(), distance: -10.0 }), ("jog", json!({"axis": "X", "distance": -10.0})));
    assert_eq!(w(ControlRequest::Home { axes: "all".into() }), ("home", json!({"axes": "ALL"})));
    assert_eq!(w(ControlRequest::Extrude { length: -5.0, speed: 3.0 }), ("extrude", json!({"length": -5.0, "speed": 3.0})));
    assert_eq!(w(ControlRequest::Calibrate { calibration: "qgl".into() }), ("calibrate", json!({"kind": "qgl"})));
    for bad in [
        ControlRequest::Jog { axis: "E".into(), distance: 1.0 },
        ControlRequest::Jog { axis: "X".into(), distance: 0.0 },
        ControlRequest::Jog { axis: "X".into(), distance: 51.0 },
        ControlRequest::Jog { axis: "X".into(), distance: f64::NAN },
        ControlRequest::Home { axes: "X".into() },
        ControlRequest::Extrude { length: 0.0, speed: 5.0 },
        ControlRequest::Extrude { length: 0.5, speed: 5.0 },
        ControlRequest::Extrude { length: 80.0, speed: 5.0 },
        ControlRequest::Extrude { length: 10.0, speed: 7.0 },
        ControlRequest::Calibrate { calibration: "z_tilt".into() },
    ] {
        assert!(bad.wire().is_err(), "{bad:?}");
    }
    // None of them is answered for the customer: a hub card for any of them is shown.
    for r in [
        ControlRequest::Jog { axis: "X".into(), distance: 1.0 },
        ControlRequest::Home { axes: "ALL".into() },
        ControlRequest::Extrude { length: 10.0, speed: 5.0 },
        ControlRequest::Calibrate { calibration: "bed_mesh".into() },
    ] {
        assert!(!r.confirmed_in_app(), "{r:?}");
    }
}

// THE BED FLOOR AT THE MAC'S OWN DOOR (review). MUTATION: drop bed_floor_refusal's range -> red.
#[test]
fn the_bed_is_never_set_to_1_to_49_while_printing_or_paused_and_off_is_allowed() {
    for st in ["printing", "paused"] {
        for t in [1.0, 35.0, 49.0, 49.9] {
            assert!(bed_floor_refusal(&ControlRequest::Bed { target: t }, st).is_some(), "{t} while {st}");
        }
        assert!(bed_floor_refusal(&ControlRequest::Bed { target: 0.0 }, st).is_none(), "Off is his call");
        assert!(bed_floor_refusal(&ControlRequest::Bed { target: 50.0 }, st).is_none());
        assert!(bed_floor_refusal(&ControlRequest::Bed { target: 65.0 }, st).is_none());
    }
    assert!(bed_floor_refusal(&ControlRequest::Bed { target: 35.0 }, "idle").is_none(), "cooling down after a print is fine");
    assert!(bed_floor_refusal(&ControlRequest::Pause, "printing").is_none());
}

// ---------------------------------------------------------------------------- the hub's notes and "Try the controls again"

fn with_notes(notes: serde_json::Value) -> Printer {
    let mut p = bambu();
    p.notes = notes.as_array().unwrap().clone();
    p
}

/// MUTATION: read `retry` as "present" instead of exactly true -> the `retry: false` and `"yes"` rows go red.
#[test]
fn notes_are_read_with_their_words_and_retry_only_when_the_hub_said_true() {
    let p = with_notes(json!([
        {"id": "refused", "text": "This printer refused a command, so some controls are hidden.", "retry": true},
        {"id": "fw", "text": "Firmware is old."},
        {"id": "no", "text": "Not this one.", "retry": false},
        {"id": "str", "text": "Nor this one.", "retry": "yes"},
        {"id": "blank", "text": "  "},
        {"id": "nowords"},
        {"text": "No id given."}
    ]));
    let n = notes_of(&p);
    let got: Vec<_> = n.iter().map(|x| (x.id.as_str(), x.offers_retry)).collect();
    assert_eq!(got, [("refused", true), ("fw", false), ("no", false), ("str", false), ("note-6", false)]);
    assert_eq!(n[0].text, "This printer refused a command, so some controls are hidden.");
}

#[test]
fn a_printer_with_no_notes_has_none_and_notes_reach_the_view_even_when_nothing_is_offered() {
    assert!(build(&bambu()).notes.is_empty());
    let mut p = with_notes(json!([{"id": "r", "text": "Hidden for now.", "retry": true}]));
    p.online = false;
    let v = build(&p);
    assert!(!v.offered);
    assert_eq!(v.notes.len(), 1);
    assert!(v.notes[0].offers_retry);
    assert_eq!(build(&with_notes(json!([{"id": "r", "text": "Hidden for now.", "retry": true}]))).notes.len(), 1);
}

#[test]
fn the_retry_route_and_the_hubs_answer() {
    assert_eq!(retry_path("a1"), "/v1/printers/a1/controls/retry");
    assert_eq!(retry_path("a b"), "/v1/printers/a%20b/controls/retry");
    let ok = retry_outcome(&json!({"forgotten": true, "capabilities": ["pause", 3, "light"]}));
    assert!(ok.forgotten);
    assert_eq!(ok.capabilities, ["pause", "light"]);
    // An answer the app cannot read is never taken as "forgotten".
    assert!(!retry_outcome(&json!({"forgotten": "yes"})).forgotten);
    assert!(!retry_outcome(&serde_json::Value::Null).forgotten);
}

// THE EMERGENCY STOP: TWO TAPS, NEVER A CARD. The app asks; on Yes the request carries the hub's marker, so the hub sends M112 at
// once. MUTATION: mark it without the customer's yes, or mark any other request -> red.
#[test]
fn only_the_emergency_stop_the_customer_just_confirmed_carries_the_hubs_marker() {
    assert_eq!(ControlRequest::EmergencyStop.confirmed_in_app_mark(true), Some("emergency_stop"));
    assert_eq!(ControlRequest::EmergencyStop.confirmed_in_app_mark(false), None, "one tap is never enough");
    for r in [
        ControlRequest::Stop,
        ControlRequest::Pause,
        ControlRequest::Bed { target: 0.0 },
        ControlRequest::SkipObjects { names: vec!["a".into()] },
        ControlRequest::Calibrate { calibration: "bed_mesh".into() },
    ] {
        assert_eq!(r.confirmed_in_app_mark(true), None, "{r:?}");
    }
    // The marker the hub reads is exactly this word (hub executor.APP_ESTOP_MARK).
    assert_eq!(APP_ESTOP_MARK, "emergency_stop");
    // And it still goes as a lone M112: the hub lifts its card for that and nothing bundled with it.
    assert_eq!(ControlRequest::EmergencyStop.wire().unwrap(), ("gcode", json!({"line": "M112"})));
}

// ===================================================================== WAVE 3 (a): the colour command
// MUTANT: send the colour unchecked, or drop the slot -> a bad hex reaches the hub.
#[test]
fn a_slot_colour_is_one_checked_command_the_customer_already_confirmed() {
    let r = ControlRequest::SlotColour { slot: 3, colour_hex: "1e90ff".into() };
    let (action, args) = r.wire().unwrap();
    assert_eq!(action, "slot_colour");
    assert_eq!(args, json!({"slot": 3, "colour_hex": "#1E90FF"}));
    assert!(ControlRequest::SlotColour { slot: 3, colour_hex: "blue".into() }.wire().is_err());
    assert!(ControlRequest::SlotColour { slot: -1, colour_hex: "#1E90FF".into() }.wire().is_err());
    // The mid-print question is asked in the app, so the hub's card for the same request is answered with its token.
    assert!(r.confirmed_in_app());
}

// MUTANT: drop the `colourHex` rename -> the app's own request no longer decodes and every Mac colour change fails.
// Every request is decoded from EXACTLY the JSON the webview sends (desktop/src/api.ts `ControlRequest`), camelCase fields included.
#[test]
fn every_control_request_decodes_from_the_apps_own_words() {
    let decode = |v: serde_json::Value| serde_json::from_value::<ControlRequest>(v.clone()).unwrap_or_else(|e| panic!("{v}: {e}"));
    assert_eq!(
        decode(json!({"kind": "slotColour", "slot": 2, "colourHex": "#0A2989"})),
        ControlRequest::SlotColour { slot: 2, colour_hex: "#0A2989".into() }
    );
    assert_eq!(decode(json!({"kind": "zOffset", "mm": -0.02})), ControlRequest::ZOffset { mm: -0.02 });
    assert_eq!(decode(json!({"kind": "skipObjects", "names": ["a"]})), ControlRequest::SkipObjects { names: vec!["a".into()] });
    assert_eq!(decode(json!({"kind": "emergencyStop"})), ControlRequest::EmergencyStop);
    assert_eq!(decode(json!({"kind": "nozzle", "tool": null, "target": 210})), ControlRequest::Nozzle { tool: None, target: 210.0 });
    assert_eq!(decode(json!({"kind": "light", "on": true})), ControlRequest::Light { on: true, flash: false });
    assert_eq!(decode(json!({"kind": "calibrate", "calibration": "qgl"})), ControlRequest::Calibrate { calibration: "qgl".into() });
}
