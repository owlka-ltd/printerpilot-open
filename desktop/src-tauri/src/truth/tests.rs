use super::*;
use crate::model::Printer;
use serde_json::json;

fn printer(v: serde_json::Value) -> Printer {
    serde_json::from_value(v).expect("a printer")
}
fn now() -> DateTime<Utc> {
    parse("2025-11-23T21:00:00Z").unwrap()
}

#[test]
fn an_old_hub_printer_reads_with_none_of_the_new_fields() {
    let p = printer(json!({"id":"a","online":true,"state":"printing","job":{"file":"x.gcode","progress":0.4,"eta_at":"2025-11-23T22:00:00Z"}}));
    assert!(stage_words(&p).is_none());
    assert!(!finish_unknown(&p));
    assert!(!is_done(&p));
    let j = p.job.unwrap();
    assert!(j.paused.is_none() && j.next_pause.is_none() && j.skip.is_none() && j.tools_used.is_empty());
}

#[test]
fn a_malformed_new_field_never_fails_the_printer() {
    // MUTANT: a strict `Option<JobPause>` would reject the whole printer on a string where an object belongs.
    let p = printer(json!({"id":"a","online":true,"state":"paused","plate":"occupied",
        "job":{"file":"x","paused":"yes","next_pause":"soon","skip":7,"stage":5,"finish_confidence":{"a":1},"tools_used":["x",2,null]}}));
    let j = p.job.as_ref().unwrap();
    assert!(j.paused.is_none() && j.next_pause.is_none() && j.skip.is_none() && j.stage.is_none() && j.finish_confidence.is_none());
    assert_eq!(j.tools_used, vec![2]);
    assert!(p.plate.is_none());
}

#[test]
fn the_pause_line_says_how_long_and_what_is_hot() {
    let p = JobPause { since: Some("2025-11-23T18:00:00Z".into()), kind: Some("colour_change".into()), text: None, nozzle_hot: Some(false), bed_hot: Some(false) };
    assert_eq!(pause_line(&p, now()), "Paused 3 h · nozzle cold, bed off");
    assert!(all_cold(&p));
    // Under a minute the age is dropped; no heater facts, no heater words.
    let fresh = JobPause { since: Some("2025-11-23T20:59:40Z".into()), ..Default::default() };
    assert_eq!(pause_line(&fresh, now()), "Paused");
    // An unknown heater is never "cold".
    let half = JobPause { nozzle_hot: Some(false), bed_hot: None, ..Default::default() };
    assert!(!all_cold(&half));
    assert_eq!(heaters(&half).as_deref(), Some("nozzle cold"));
}

#[test]
fn the_pause_reason_is_the_hubs_text_else_the_kind() {
    let k = |kind: &str| JobPause { kind: Some(kind.into()), ..Default::default() };
    assert_eq!(pause_reason(&k("colour_change")).as_deref(), Some("Paused for a colour change"));
    assert_eq!(pause_reason(&k("runout")).as_deref(), Some("Paused: out of filament"));
    assert_eq!(pause_reason(&k("unknown")), None);
    assert_eq!(pause_reason(&JobPause { text: Some("Paused: door open".into()), kind: Some("runout".into()), ..Default::default() }).as_deref(), Some("Paused: door open"));
}

#[test]
fn a_next_pause_in_the_past_is_dropped() {
    let np = |at: &str| NextPause { label: Some("Colour change".into()), at: Some(at.into()), text: None };
    assert!(live_next_pause(&np("2025-11-23T22:30:00Z"), now()).is_some());
    assert!(live_next_pause(&np("2025-11-23T20:50:00Z"), now()).is_none());
    // A pause 60 s ago is still "happening", not stale: kept for the 2 minute grace.
    assert!(live_next_pause(&np("2025-11-23T20:59:00Z"), now()).is_some());
    assert!(live_next_pause(&NextPause::default(), now()).is_none());
}

#[test]
fn stage_replaces_0_percent_only_at_the_start_or_in_a_pause() {
    let start = printer(json!({"id":"a","online":true,"state":"printing","job":{"progress":0.0,"layer":0,"stage":"Heating the bed"}}));
    assert_eq!(stage_words(&start).as_deref(), Some("Heating the bed"));
    let mid = printer(json!({"id":"a","online":true,"state":"printing","job":{"progress":0.4,"layer":90,"stage":"Printing"}}));
    assert!(stage_words(&mid).is_none());
    let paused = printer(json!({"id":"a","online":true,"state":"paused","job":{"progress":0.4,"layer":90,"stage":"Paused: filament ran out"}}));
    assert_eq!(stage_words(&paused).as_deref(), Some("Paused: filament ran out"));
}

#[test]
fn done_means_the_part_is_on_the_plate_and_nothing_runs() {
    let done = printer(json!({"id":"a","online":true,"state":"complete","plate":{"state":"occupied","since":"2025-11-23T18:30:00Z","file":"newt.3mf"}}));
    assert!(is_done(&done));
    assert_eq!(done_line(&done, None, now()), "Done: newt.3mf · finished 2 h ago");
    let clear = printer(json!({"id":"a","online":true,"state":"complete","plate":{"state":"clear"}}));
    assert!(!is_done(&clear));
    // Printing with an occupied plate is not done; an offline printer is not done.
    assert!(!is_done(&printer(json!({"id":"a","online":true,"state":"printing","plate":{"state":"occupied"}}))));
    assert!(!is_done(&printer(json!({"id":"a","online":false,"state":"complete","plate":{"state":"occupied"}}))));
}

#[test]
fn the_material_line_says_it_once_and_counts_colours() {
    let one = printer(json!({"id":"a","online":true,"state":"printing","materials":[{"tool":0,"name":"pla","type":"PLA","active":true,"colour_hex":"#00AA00"}]}));
    assert_eq!(material_line(&one).as_deref(), Some("PLA"), "never 'pla PLA'");
    let named = printer(json!({"id":"a","online":true,"state":"printing","materials":[{"tool":0,"name":"Generic PLA","type":"PLA","active":true}]}));
    assert_eq!(material_line(&named).as_deref(), Some("Generic PLA"));
    let three = printer(json!({"id":"a","online":true,"state":"printing","job":{"tools_used":[0,1,2]},
        "materials":[{"tool":0,"type":"PLA","colour_hex":"#111111"},{"tool":1,"type":"PLA","colour_hex":"#222222"},{"tool":2,"type":"PLA","colour_hex":"#333333"},{"tool":3,"type":"PLA","colour_hex":"#444444"}]}));
    assert_eq!(material_line(&three).as_deref(), Some("3 colours"));
    // Two tools, one colour: that is one colour.
    let same = printer(json!({"id":"a","online":true,"state":"printing","job":{"tools_used":[0,1]},
        "materials":[{"tool":0,"type":"PLA","colour_hex":"#111111"},{"tool":1,"type":"PLA","colour_hex":"#111111"}]}));
    assert_eq!(material_line(&same).as_deref(), Some("PLA"));
    assert!(material_line(&printer(json!({"id":"a","online":true,"state":"printing"}))).is_none());
}

#[test]
fn the_card_carries_the_truth_and_an_unknown_finish_has_no_time() {
    use crate::status::{card_at, Group};
    let p = printer(json!({"id":"a","name":"A","online":true,"state":"paused","capabilities":["pause","resume"],
        "job":{"file":"x.gcode","progress":0.4,"eta_at":"2025-11-23T22:00:00Z","finish_confidence":"unknown",
               "paused":{"since":"2025-11-23T18:00:00Z","kind":"colour_change","nozzle_hot":false,"bed_hot":false},
               "skip":{"available":false,"reason":"No object list."}}}));
    let c = card_at(&p, now(), Group::NeedsYou);
    assert!(c.finish_unknown && c.eta_at.is_none() && c.eta_text.is_none(), "no finish time while unknown");
    assert_eq!(c.paused_line.as_deref(), Some("Paused 3 h · nozzle cold, bed off"));
    assert!(c.paused_cold);
    assert_eq!(c.skip.as_ref().map(|s| s.available), Some(false));
    assert_eq!(c.capabilities, vec!["pause", "resume"]);
    // The same printer from an old hub keeps its finish time.
    let old = printer(json!({"id":"a","name":"A","online":true,"state":"printing","job":{"file":"x.gcode","progress":0.4,"eta_at":"2025-11-23T22:00:00Z"}}));
    let oc = card_at(&old, now(), Group::OnTrack);
    assert!(!oc.finish_unknown && oc.eta_at.is_some() && oc.paused_line.is_none() && oc.skip.is_none());
}

/// NOT a test of anything: turns hub-shaped JSON (`PP_RENDER_IN/<name>.printers.json` + `<name>.overview.json`) into exactly what
/// the Mac webview is handed (`printers_screen` + `printers_overview`), into `PP_RENDER_OUT/<name>.screen.json`, so the real
/// screens can be drawn against real Rust output. Run: `PP_RENDER_IN=.. PP_RENDER_OUT=.. cargo test --lib dump_render -- --ignored`.
#[test]
#[ignore]
fn dump_render_fixtures() {
    let (Ok(inp), Ok(out)) = (std::env::var("PP_RENDER_IN"), std::env::var("PP_RENDER_OUT")) else { return };
    for entry in std::fs::read_dir(&inp).unwrap() {
        let path = entry.unwrap().path();
        let name = path.file_name().unwrap().to_string_lossy().to_string();
        let Some(stem) = name.strip_suffix(".printers.json") else { continue };
        let printers: Vec<Printer> = serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).expect("printers");
        let ov: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(format!("{inp}/{stem}.overview.json")).unwrap()).unwrap();
        let at = parse(ov["at"].as_str().unwrap()).unwrap() + chrono::Duration::seconds(5);
        let cards = crate::status::cards_at(&printers, at);
        let overview = crate::overview::read(&ov, at).expect("overview");
        let order: Vec<String> = printers.iter().map(|p| p.id.clone()).collect();
        let swatches: serde_json::Map<String, serde_json::Value> = printers.iter().map(|p| (p.id.clone(), json!(crate::materials::strip(&p.materials)))).collect();
        let screen = json!({"cards": cards, "needsYou": [], "order": order, "overview": overview, "nowMs": at.timestamp_millis(), "materials": swatches});
        std::fs::write(format!("{out}/{stem}.screen.json"), serde_json::to_string_pretty(&screen).unwrap()).unwrap();
    }
}
