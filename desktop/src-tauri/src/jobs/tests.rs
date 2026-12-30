//! Tests for the Jobs port.
//!
//! THE FIXTURE IS THE HUB'S OWN OUTPUT, not a picture of it. `tests/fixtures/jobs_wire.json` is produced by
//! `desktop/scripts/make-jobs-fixture.py`, which drives the hub's real `RecordingStore` and `Ledger` and
//! reads back what `list_prints` and `attempts` return. The first tests below decode THAT, so a disagreement
//! between this decoder and the hub shows up here rather than on The user's screen. (The lesson from the
//! previous desktop branch: a test that builds its own JSON and checks it against its own simplified copy of
//! the rule is green with the code reverted.)

use super::*;
use chrono::Utc;
use serde_json::json;

const WIRE: &str = include_str!("../../tests/fixtures/jobs_wire.json");

fn wire() -> Value {
    serde_json::from_str(WIRE).unwrap()
}

fn list(key: &str) -> Vec<Value> {
    wire()[key].as_array().unwrap().clone()
}

fn now() -> DateTime<Utc> {
    parse_ts(wire()["now"].as_str().unwrap()).unwrap()
}

fn runs() -> Vec<PrintRun> {
    decode_runs(&list("prints"), "sv08")
}

fn attempts() -> Vec<LedgerAttempt> {
    decode_attempts(&list("attempts"))
}

fn run_of(file: &str) -> PrintRun {
    runs().into_iter().find(|r| r.file == file).unwrap_or_else(|| panic!("no fixture print {file}"))
}

fn detail_of(file: &str) -> JobDetail {
    let (rs, all) = (runs(), attempts());
    let r = rs.iter().find(|r| r.file == file).unwrap();
    let mine = attempts_for(r, &all, now());
    build_detail(r, &mine, Some("SV08 Max"), now(), &Utc)
}

fn facts(d: &JobDetail, section: &str) -> Vec<(String, String)> {
    d.sections
        .iter()
        .find(|s| s.id == section)
        .map(|s| {
            s.rows
                .iter()
                .filter_map(|r| match r {
                    Row::Fact { label, value } => Some((label.clone(), value.clone())),
                    _ => None,
                })
                .collect()
        })
        .unwrap_or_default()
}

fn fact_value(d: &JobDetail, section: &str, label: &str) -> Option<String> {
    facts(d, section).into_iter().find(|(l, _)| l == label).map(|(_, v)| v)
}

fn events(d: &JobDetail) -> Vec<(String, Tone)> {
    d.sections
        .iter()
        .filter(|s| s.id == "issues")
        .flat_map(|s| s.rows.iter())
        .filter_map(|r| match r {
            Row::Event { text, tone, .. } => Some((text.clone(), *tone)),
            _ => None,
        })
        .collect()
}

fn flag(kind: FlagKind, text: &str) -> Flag {
    Flag { at: parse_ts("2025-07-23T09:00:00Z").unwrap(), layer: None, kind, text: text.into() }
}

fn synthetic(state: &str, flags: Vec<Flag>) -> PrintRun {
    PrintRun {
        print_id: "p".into(),
        file: "x.gcode".into(),
        started_at: parse_ts("2025-07-23T08:00:00Z").unwrap(),
        ended_at: if state == "in_progress" { None } else { parse_ts("2025-07-23T10:00:00Z") },
        duration_s: 7200.0,
        state: state.into(),
        frames: 0,
        flags,
        segments: vec![],
        printer_id: Some("sv08".into()),
        pauses: None,
        paused_s: None,
        paused_unwatched_s: None,
        paused_has_blind_spot: None,
        display_name: None,
        display_detail: None,
    }
}

// ---------------------------------------------------------------- decoding the hub's real output

#[test]
fn the_hubs_real_prints_and_attempts_decode_without_losing_one() {
    assert_eq!(runs().len(), 4, "four prints went in");
    assert_eq!(attempts().len(), 2, "two ledger attempts went in");
    let c = run_of("Calibration_Cube.gcode");
    assert_eq!(c.segments.len(), 2, "one print the hub recorded in two pieces stays one print");
}

#[test]
fn one_unreadable_row_does_not_take_the_others_with_it() {
    let mut rows = list("prints");
    rows.insert(1, json!({"print_id": "broken", "started_at": "not a time"}));
    rows.insert(0, json!(42));
    assert_eq!(decode_runs(&rows, "sv08").len(), 4);
    let mut at = list("attempts");
    at.insert(0, json!({"attempt_id": "x", "printer_id": "sv08", "started_at": "garbage"}));
    assert_eq!(decode_attempts(&at).len(), 2);
}

#[test]
fn the_driver_family_is_read_from_the_ledger() {
    // The phone declares `family` and never decodes it, so the nozzle caveat can never appear there.
    let a = attempts();
    assert!(a.iter().all(|a| a.family.as_deref() == Some("moonraker")), "{:?}", a.iter().map(|a| &a.family).collect::<Vec<_>>());
}

#[test]
fn the_orca_version_is_read_out_of_the_blessed_tuple() {
    let a = attempts();
    assert!(a.iter().any(|a| a.orca_version.as_deref() == Some("2.3.1")));
}

// --------------------------------------------------------------------------------- the list

#[test]
fn history_is_newest_first_and_every_print_appears_exactly_once() {
    let rows = history_rows(runs(), |id| Some(format!("name-{id}")), &[], now());
    let files: Vec<&str> = rows.iter().map(|r| r.title.as_str()).collect();
    assert_eq!(files, ["Boat", "Calibration Cube", "Owl Beacon U1 5h48m", "Dragon Wing SV08Max"]);
    let mut keys: Vec<&str> = rows.iter().map(|r| r.key.as_str()).collect();
    keys.sort();
    keys.dedup();
    assert_eq!(keys.len(), 4);
    assert_eq!(rows[0].printer_name.as_deref(), Some("name-sv08"));
}

#[test]
fn a_print_still_going_is_shown_as_printing_now_and_is_not_dropped() {
    let rows = history_rows(runs(), |_| None, &[], now());
    let boat = rows.iter().find(|r| r.title == "Boat").unwrap();
    assert_eq!(boat.outcome, "Printing now");
    assert_eq!(boat.outcome_tone, Tone::Info);
    assert!(boat.summary.is_none());
    // 13:00 on the 15th to 14:00: an hour running, from the clock and not from the hub's duration.
    assert_eq!(boat.duration, "1h 0m");
}

#[test]
fn a_clean_print_says_nothing_instead_of_flagging_itself() {
    let rows = history_rows(runs(), |_| None, &[], now());
    let dragon = rows.iter().find(|r| r.title == "Dragon Wing SV08Max").unwrap();
    assert_eq!(dragon.outcome, "Finished");
    assert!(dragon.summary.is_none(), "idle -> printing and print ended: complete are not news: {:?}", dragon.summary);
    assert_eq!(dragon.duration, "3h 4m");
}

#[test]
fn a_failed_print_leads_with_the_printers_own_sentence() {
    let rows = history_rows(runs(), |_| None, &[], now());
    let owl = rows.iter().find(|r| r.title.starts_with("Owl")).unwrap();
    assert_eq!(owl.outcome, "Failed");
    assert_eq!(owl.outcome_tone, Tone::Bad);
    let s = owl.summary.as_ref().expect("a spoken error is the most useful line on the row");
    assert_eq!(s.sentence, "Filament ran out on head 3");
    assert_eq!(s.tone, Tone::Bad);
}

#[test]
fn the_hub_restart_in_the_middle_of_a_print_is_said_plainly() {
    let rows = history_rows(runs(), |_| None, &[], now());
    let c = rows.iter().find(|r| r.title == "Calibration Cube").unwrap();
    assert_eq!(c.summary.as_ref().unwrap().sentence, "The hub restarted while this was printing");
    assert_eq!(c.outcome, "Finished");
}

// ----------------------------------------------------------------------------------- flags

#[test]
fn an_arrow_inside_a_printers_own_alert_is_not_a_state_change() {
    let f = flag(FlagKind::Error, "Nozzle temp: 210 -> 0");
    assert!(!flags::is_bare_transition(&f), "an alert with an arrow in it is the printer's own words");
    let r = synthetic("error", vec![f]);
    assert_eq!(flags::row_summary(&r).unwrap().sentence, "Nozzle temp: 210 -> 0");
    assert!(flags::is_bare_transition(&flag(FlagKind::State, "printing -> paused")));
    assert!(!flags::is_bare_transition(&flag(FlagKind::State, "a b -> c")));
}

#[test]
fn a_bare_pause_is_counted_and_a_spoken_pause_is_quoted() {
    let bare = synthetic("complete", vec![flag(FlagKind::Pause, "printing -> paused")]);
    assert_eq!(flags::row_summary(&bare).unwrap().sentence, "Paused once");
    let twice = synthetic("complete", vec![flag(FlagKind::Pause, "printing -> paused"), flag(FlagKind::Pause, "printing -> paused")]);
    assert_eq!(flags::row_summary(&twice).unwrap().sentence, "Paused twice");
    let three = synthetic("complete", (0..3).map(|_| flag(FlagKind::Pause, "printing -> paused")).collect());
    assert_eq!(flags::row_summary(&three).unwrap().sentence, "Paused 3 times");
    let spoken = synthetic("complete", vec![flag(FlagKind::Pause, "filament nearly out on tool 2.")]);
    let s = flags::row_summary(&spoken).unwrap();
    assert_eq!((s.sentence.as_str(), s.tone), ("Filament nearly out on tool 2.", Tone::Warning));
}

#[test]
fn several_errors_are_counted_on_the_row_and_listed_on_the_screen() {
    let r = synthetic("error", vec![flag(FlagKind::Error, "a broke"), flag(FlagKind::Error, "b broke")]);
    assert_eq!(flags::row_summary(&r).unwrap().sentence, "2 errors the printer reported");
}

#[test]
fn an_error_nobody_explained_says_so_and_does_not_invent_a_cause() {
    let r = synthetic("error", vec![flag(FlagKind::Error, "printing -> error")]);
    assert_eq!(flags::row_summary(&r).unwrap().sentence, "Stopped with an error the printer didn't explain");
    let paused = synthetic("error", vec![flag(FlagKind::Pause, "printing -> paused"), flag(FlagKind::Error, "printing -> error")]);
    assert_eq!(
        flags::row_summary(&paused).unwrap().sentence,
        "Paused once, then stopped with an error the printer didn't explain"
    );
}

#[test]
fn state_changes_are_described_and_never_explained() {
    let say = |t: &str| flags::sentence(&flag(FlagKind::State, t));
    assert_eq!(say("printing -> error").unwrap(), "The printer went into an error state");
    assert_eq!(say("printing -> paused").unwrap(), "The print paused");
    assert_eq!(say("paused -> printing").unwrap(), "Resumed");
    assert_eq!(say("idle -> printing").unwrap(), "Started printing");
    assert_eq!(say("offline -> printing").unwrap(), "Back in contact; still printing");
    assert_eq!(say("paused -> idle").unwrap(), "The printer went idle while paused");
    assert_eq!(say("printing -> offline").unwrap(), "Lost contact with the printer");
    assert_eq!(say("printing -> weird").unwrap(), "The printer went from printing to weird");
    assert!(say("printing -> complete").is_none(), "the end is the outcome pill's to state");
    assert!(say("print ended: complete").is_none());
}

#[test]
fn the_tally_counts_an_error_once() {
    let r = synthetic(
        "error",
        vec![
            flag(FlagKind::Pause, "printing -> paused"),
            flag(FlagKind::Pause, "printing -> paused"),
            flag(FlagKind::Error, "printing -> error"),
            flag(FlagKind::Error, "filament ran out"),
        ],
    );
    assert_eq!(flags::tally(&r).as_deref(), Some("2 pauses, 1 error"));
    assert_eq!(flags::tally(&synthetic("complete", vec![])), None);
}

// ---------------------------------------------------------------- pauses from the hub's ledger

fn paused_row(a: Option<&LedgerAttempt>, flags: Vec<Flag>) -> Option<String> {
    let r = synthetic("complete", flags);
    let mine: Vec<&LedgerAttempt> = a.into_iter().collect();
    fact_value(&build_detail(&r, &mine, None, now(), &Utc), "issues", "Paused")
}

fn with_pauses(n: Option<i64>, s: Option<f64>) -> LedgerAttempt {
    let mut a = attempts()[0].clone();
    a.pauses = n;
    a.paused_s = s;
    a
}

#[test]
fn the_pauses_the_hub_recorded_are_said_with_how_long_in_total() {
    let raw = serde_json::json!([{"attempt_id":"a1","printer_id":"snapmaker-u1","started_at":"2025-07-25T14:26:27Z","pauses":3,"paused_s":740}]);
    let a = decode_attempts(raw.as_array().unwrap());
    assert_eq!((a[0].pauses, a[0].paused_s), (Some(3), Some(740.0)));
    assert_eq!(paused_row(Some(&a[0]), vec![]).as_deref(), Some("3 times, 12 minutes in total"));
}

#[test]
fn one_pause_an_hour_long_and_a_short_one_are_worded() {
    assert_eq!(paused_row(Some(&with_pauses(Some(1), Some(3900.0))), vec![]).as_deref(), Some("1 time, 1 hour 5 minutes in total"));
    assert_eq!(paused_row(Some(&with_pauses(Some(2), Some(7200.0))), vec![]).as_deref(), Some("2 times, 2 hours in total"));
    assert_eq!(paused_row(Some(&with_pauses(Some(1), Some(33.0))), vec![]).as_deref(), Some("1 time, under a minute in total"));
}

#[test]
fn a_print_with_no_pauses_says_nothing_about_pauses_whatever_the_source() {
    assert_eq!(paused_row(Some(&with_pauses(Some(0), Some(0.0))), vec![]), None);
    assert_eq!(paused_row(Some(&with_pauses(None, None)), vec![]), None);
    assert_eq!(paused_row(None, vec![]), None);
    assert_eq!(paused_row(Some(&with_pauses(Some(0), Some(500.0))), vec![]), None, "a length with no count is contradictory and not shown");
}

#[test]
fn no_reason_is_ever_invented_for_a_pause() {
    let said = paused_row(Some(&with_pauses(Some(2), Some(600.0))), vec![]).unwrap().to_lowercase();
    for w in ["because", "fault", "jam", "you paused", "by the printer", "runout"] {
        assert!(!said.contains(w), "{w}");
    }
}

#[test]
fn without_a_ledger_length_the_recordings_count_still_shows_alone() {
    let flags = vec![flag(FlagKind::Pause, "printing -> paused"), flag(FlagKind::Pause, "printing -> paused")];
    assert_eq!(paused_row(Some(&with_pauses(None, None)), flags).as_deref(), Some("2 times"));
}

#[test]
fn a_hub_restart_mid_print_adds_up_the_pauses_of_every_piece() {
    let (one, two) = (with_pauses(Some(1), Some(300.0)), with_pauses(Some(2), Some(420.0)));
    let m = merged(&[&one, &two]).unwrap();
    assert_eq!((m.pauses, m.paused_s), (Some(3), Some(720.0)));
    let (x, y) = (with_pauses(None, None), with_pauses(None, None));
    let none = merged(&[&x, &y]).unwrap();
    assert_eq!((none.pauses, none.paused_s), (None, None), "no piece said anything: absence, not zero");
}

// ---------------------------------------------------------------- why it paused, and the blind spot
//
// The hub now records the printer's own words, or that it sent the pause itself, and otherwise NOTHING. Most records are the
// nothing case.

fn pr(why: Option<&str>, said: Option<&str>, layer: Option<i64>, secs: i64) -> PauseRecord {
    PauseRecord {
        at: parse_ts("2025-07-23T09:00:00Z").unwrap() + chrono::Duration::seconds(secs),
        layer,
        why: why.map(str::to_string),
        said: said.map(str::to_string),
    }
}

fn with_log(log: Vec<PauseRecord>) -> LedgerAttempt {
    let mut a = with_pauses(Some(log.len() as i64), Some(60.0 * log.len() as f64));
    a.pause_log = Some(log);
    a
}

fn events_of(a: &LedgerAttempt, flags: Vec<Flag>) -> Vec<String> {
    let r = synthetic("complete", flags);
    let d = build_detail(&r, &[a], None, now(), &Utc);
    d.sections
        .iter()
        .find(|s| s.id == "issues")
        .map(|s| {
            s.rows
                .iter()
                .filter_map(|r| if let Row::Event { text, .. } = r { Some(text.clone()) } else { None })
                // the fixture attempt also carries commands and interventions; only the pauses are under test here
                .filter(|t| t.starts_with("Paused") || t.starts_with("Resumed"))
                .collect()
        })
        .unwrap_or_default()
}

#[test]
fn the_pause_log_the_hub_sends_decodes_including_what_the_printer_said() {
    let raw = serde_json::json!([{"attempt_id":"a1","printer_id":"snapmaker-u1","started_at":"2025-07-25T14:26:27Z","pauses":1,"paused_s":300,
        "paused_unwatched_s":0,"paused_has_blind_spot":false,
        "pause_log":[{"at":"2025-07-25T15:00:00Z","layer":40,"why":"printer","said":"extruder[1]: state: preload_fail, error: residual_filament!","unwatched_s":0}]}]);
    let a = decode_attempts(raw.as_array().unwrap());
    let p = &a[0].pause_log.as_ref().unwrap()[0];
    assert_eq!((p.why.as_deref(), p.said.as_deref()), (Some("printer"), Some("extruder[1]: state: preload_fail, error: residual_filament!")));
    assert_eq!(a[0].paused_has_blind_spot, Some(false));
}

/// MUTATION: make `pause_why` return None, or a default reason, when every `why` is None and this goes red.
#[test]
fn a_pause_nobody_recorded_a_reason_for_says_so_and_nothing_more() {
    let a = with_log(vec![pr(None, None, Some(10), 100)]);
    let r = synthetic("complete", vec![]);
    let d = build_detail(&r, &[&a], None, now(), &Utc);
    assert_eq!(fact_value(&d, "issues", "Why it paused").as_deref(), Some("The printer did not say why"));
    assert_eq!(events_of(&a, vec![]), vec!["Paused (layer 10). The printer did not say why"]);
    let three = [pr(None, None, None, 1), pr(None, None, None, 2), pr(None, None, None, 3)];
    assert_eq!(words::pause_why(Some(&three)).as_deref(), Some("The printer did not say why for any of the 3"));
    let all = format!("{} {}", fact_value(&d, "issues", "Why it paused").unwrap(), events_of(&a, vec![]).join(" ")).to_lowercase();
    for w in ["filament", "runout", "jam", "you paused", "by you", "button"] {
        assert!(!all.contains(w), "{w}");
    }
}

/// MUTATION: drop the `said` arm of `pause_event` and the printer's sentence disappears.
#[test]
fn the_printers_own_words_are_quoted_exactly() {
    let said = "extruder[1]: state: preload_fail, error: residual_filament!";
    let a = with_log(vec![pr(Some("printer"), Some(said), Some(57), 100)]);
    assert_eq!(events_of(&a, vec![]), vec![format!("Paused (layer 57). The printer said: \u{201C}{said}\u{201D}")]);
    let d = build_detail(&synthetic("complete", vec![]), &[&a], None, now(), &Utc);
    assert_eq!(fact_value(&d, "issues", "Why it paused").as_deref(), Some("The printer explained 1"));
}

/// MUTATION: treat `why == "hub"` as unknown and this goes red.
#[test]
fn a_pause_this_hub_sent_is_said_to_be_from_printerpilot_and_not_from_you() {
    let a = with_log(vec![pr(Some("hub"), None, Some(10), 100)]);
    assert_eq!(events_of(&a, vec![]), vec!["Paused from PrinterPilot (layer 10)"]);
    let d = build_detail(&synthetic("complete", vec![]), &[&a], None, now(), &Utc);
    assert_eq!(fact_value(&d, "issues", "Why it paused").as_deref(), Some("1 paused from PrinterPilot"));
    assert!(!events_of(&a, vec![]).join("").contains("you"));
}

#[test]
fn mixed_reasons_are_counted_each_way() {
    let log = [pr(Some("printer"), Some("AMS lite slot 3 filament may be tangled or stuck."), None, 1), pr(Some("hub"), None, None, 2), pr(None, None, None, 3)];
    assert_eq!(
        words::pause_why(Some(&log)).as_deref(),
        Some("The printer explained 1; 1 paused from PrinterPilot; the printer did not say why for 1")
    );
}

#[test]
fn a_printer_reason_with_no_words_is_not_counted_as_explained() {
    assert_eq!(words::pause_why(Some(&[pr(Some("printer"), None, None, 1)])).as_deref(), Some("The printer did not say why"));
    assert_eq!(words::pause_why(Some(&[pr(Some("printer"), Some(""), None, 1)])).as_deref(), Some("The printer did not say why"));
}

#[test]
fn an_older_hub_with_no_pause_log_gets_no_why_row_at_all() {
    assert_eq!(words::pause_why(None), None);
    assert_eq!(words::pause_why(Some(&[])), None);
    let a = with_pauses(Some(2), Some(600.0));
    let d = build_detail(&synthetic("complete", vec![]), &[&a], None, now(), &Utc);
    assert_eq!(fact_value(&d, "issues", "Why it paused"), None, "no record to read is not the same as 'did not say'");
}

/// MUTATION: delete the `if !pause_log.is_empty() { continue; }` and each pause is listed twice.
#[test]
fn the_hubs_pause_record_replaces_the_recordings_flags_instead_of_duplicating_them() {
    let a = with_log(vec![pr(None, None, Some(10), 100)]);
    let flags = vec![flag(FlagKind::Pause, "printing -> paused"), flag(FlagKind::State, "paused -> printing")];
    let ev = events_of(&a, flags);
    assert_eq!(ev.iter().filter(|t| t.starts_with("Paused")).count(), 1);
    assert_eq!(ev.iter().filter(|t| t.starts_with("Resumed")).count(), 1, "resumes still come from the recording");
}

#[test]
fn an_attempt_without_a_log_still_shows_the_recordings_pause_flags() {
    let a = with_pauses(Some(1), Some(60.0));
    assert_eq!(events_of(&a, vec![flag(FlagKind::Pause, "printing -> paused")]), vec!["Paused"]);
}

#[test]
fn a_hub_restart_mid_print_joins_the_pause_logs_in_time_order() {
    let mut one = with_log(vec![pr(None, None, None, 500)]);
    one.paused_unwatched_s = Some(100.0);
    one.paused_has_blind_spot = Some(false);
    let mut two = with_log(vec![pr(Some("hub"), None, None, 100)]);
    two.paused_unwatched_s = Some(200.0);
    two.paused_has_blind_spot = Some(true);
    let m = merged(&[&one, &two]).unwrap();
    assert_eq!(m.pause_log.unwrap().iter().map(|p| p.why.clone()).collect::<Vec<_>>(), vec![Some("hub".to_string()), None]);
    assert_eq!((m.paused_unwatched_s, m.paused_has_blind_spot), (Some(300.0), Some(true)));
    let (x, y) = (with_pauses(None, None), with_pauses(None, None));
    assert!(merged(&[&x, &y]).unwrap().pause_log.is_none(), "no piece sent a log: absence, not an empty log");
}

/// MUTATION: ignore `blind_spot` in `paused_sentence` and the caveat disappears.
#[test]
fn a_pause_that_spans_a_hub_blind_spot_does_not_assert_the_full_duration() {
    assert_eq!(
        words::paused_sentence(Some(2), Some(18_000.0), 0, Some(2_400.0), true).as_deref(),
        Some("2 times, 5 hours in total as far as the hub could tell (it could not see the printer for 40 minutes of that)")
    );
}

/// MUTATION: apply the caveat whenever `unwatched_seconds` is non-zero (ignore the hub's verdict) and this goes red.
#[test]
fn a_small_unseen_stretch_the_hub_did_not_flag_leaves_the_sentence_alone() {
    assert_eq!(
        words::paused_sentence(Some(1), Some(114_800.0), 0, Some(240.0), false).as_deref(),
        Some("1 time, 31 hours 53 minutes in total")
    );
}

#[test]
fn a_flagged_blind_spot_with_nothing_to_name_is_not_worded_at_all() {
    assert_eq!(words::paused_sentence(Some(1), Some(600.0), 0, None, true).as_deref(), Some("1 time, 10 minutes in total"));
    assert_eq!(words::paused_sentence(Some(1), Some(600.0), 0, Some(0.0), true).as_deref(), Some("1 time, 10 minutes in total"));
}

#[test]
fn the_caveat_reaches_the_screen() {
    let mut a = with_pauses(Some(1), Some(7_200.0));
    a.paused_unwatched_s = Some(3_600.0);
    a.paused_has_blind_spot = Some(true);
    assert_eq!(
        paused_row(Some(&a), vec![]).as_deref(),
        Some("1 time, 2 hours in total as far as the hub could tell (it could not see the printer for 1 hour of that)")
    );
}

// One source for the list and the detail.

fn hub_counted(hub: Option<i64>, flags: usize) -> PrintRun {
    let fl = (0..flags).map(|_| flag(FlagKind::Pause, "printing -> paused")).collect();
    let mut r = synthetic("complete", fl);
    r.pauses = hub;
    r
}

/// MUTATION: count only the pause flags in `row_summary` (the old behaviour) and the first three go red.
#[test]
fn the_history_row_takes_the_hubs_pause_count_not_the_recordings() {
    let say = |hub, flags| flags::row_summary(&hub_counted(hub, flags)).map(|s| s.sentence);
    assert_eq!(say(Some(3), 2).as_deref(), Some("Paused 3 times"));
    assert_eq!(say(Some(2), 1).as_deref(), Some("Paused twice"));
    assert_eq!(say(Some(1), 0).as_deref(), Some("Paused once"));
    assert_eq!(say(None, 2).as_deref(), Some("Paused twice"), "an older hub: the flags, as before");
    assert_eq!(say(Some(0), 2).as_deref(), Some("Paused twice"), "the same fallback the detail has");
}

/// MUTATION: make `pause_count` return the flag count always and the hub's count is ignored.
#[test]
fn the_pause_count_prefers_the_hubs_and_falls_back_to_the_recordings() {
    assert_eq!(words::pause_count(Some(3), 2), 3);
    assert_eq!(words::pause_count(None, 2), 2);
    assert_eq!(words::pause_count(Some(0), 2), 2);
    assert_eq!(words::pause_count(Some(0), 0), 0);
}

#[test]
fn the_row_and_the_detail_agree_on_the_number_for_every_combination() {
    for (hub, fl) in [(3i64, 2usize), (2, 1), (1, 0), (0, 2), (0, 0)] {
        let run = hub_counted(Some(hub), fl);
        let mut a = with_pauses(Some(hub), Some(600.0));
        a.recording_id = None;
        let d = build_detail(&run, &[&a], None, now(), &Utc);
        let paused = fact_value(&d, "issues", "Paused");
        let want = words::pause_count(Some(hub), fl);
        if want == 0 {
            assert!(paused.is_none());
            assert!(flags::row_summary(&run).map_or(true, |s| !s.sentence.contains("Paused")));
        } else {
            let prefix = if want == 1 { "1 time".to_string() } else { format!("{want} times") };
            assert!(paused.as_deref().unwrap().starts_with(&prefix), "hub {hub} flags {fl}: {paused:?}");
            assert_eq!(flags::row_summary(&run).unwrap().sentence, format!("Paused {}", flags::times(want)));
        }
    }
}

/// The ledger fetch failed, so the detail has no attempt. It must say what the LIST row says.
#[test]
fn without_an_attempt_the_detail_uses_the_count_the_list_row_carried() {
    let mut run = synthetic("complete", vec![flag(FlagKind::Pause, "printing -> paused")]);
    run.pauses = Some(3);
    run.paused_s = Some(720.0);
    let d = build_detail(&run, &[], None, now(), &Utc);
    assert_eq!(fact_value(&d, "issues", "Paused").as_deref(), Some("3 times, 12 minutes in total"));
}

#[test]
fn the_pause_figures_the_hub_sends_on_a_print_decode() {
    let raw = serde_json::json!([{"print_id":"p1","file":"x.gcode","started_at":"2025-07-25T14:26:27Z","state":"in_progress","pauses":3,"paused_s":740,
        "paused_unwatched_s":0,"paused_has_blind_spot":false}]);
    let r = decode_runs(raw.as_array().unwrap(), "u1");
    assert_eq!((r[0].pauses, r[0].paused_s, r[0].paused_has_blind_spot), (Some(3), Some(740.0), Some(false)));
}

// ------------------------------------------------------------------- joining the two stores

#[test]
fn an_attempt_that_names_its_recording_belongs_to_that_print_and_no_other() {
    let (rs, all) = (runs(), attempts());
    let owl = rs.iter().find(|r| r.file.starts_with("Owl")).unwrap();
    let dragon = rs.iter().find(|r| r.file.starts_with("Dragon")).unwrap();
    assert_eq!(attempts_for(owl, &all, now()).len(), 1);
    assert_eq!(attempts_for(dragon, &all, now()).len(), 1);
    assert_ne!(attempts_for(owl, &all, now())[0].attempt_id, attempts_for(dragon, &all, now())[0].attempt_id);
}

#[test]
fn a_print_with_no_ledger_record_has_no_attempts_and_the_screen_says_so() {
    let (rs, all) = (runs(), attempts());
    let cube = rs.iter().find(|r| r.file.starts_with("Calibration")).unwrap();
    assert!(attempts_for(cube, &all, now()).is_empty());
    assert!(!detail_of("Calibration_Cube.gcode").has_ledger_record);
}

#[test]
fn the_next_prints_attempt_is_never_claimed_by_the_print_before_it() {
    // An attempt with no recording id is placed by its start time, strictly BEFORE the print ended.
    // The next print's attempt starts the moment this one ends and must not be taken.
    let r = synthetic("complete", vec![]);
    let mut next = attempts()[0].clone();
    next.recording_id = None;
    next.printer_id = "sv08".into();
    next.started_at = r.ended_at.unwrap();
    assert!(attempts_for(&r, &[next.clone()], now()).is_empty(), "starts at the end: not this print's");
    next.started_at = r.ended_at.unwrap() - chrono::Duration::seconds(1);
    assert_eq!(attempts_for(&r, &[next.clone()], now()).len(), 1);
    next.started_at = r.started_at - chrono::Duration::seconds(START_SLACK_S + 1);
    assert!(attempts_for(&r, &[next.clone()], now()).is_empty(), "too early to be this print's");
    next.started_at = r.started_at - chrono::Duration::seconds(START_SLACK_S - 1);
    assert_eq!(attempts_for(&r, &[next], now()).len(), 1, "within the slack");
}

#[test]
fn an_attempt_on_another_printer_is_never_joined() {
    let r = synthetic("complete", vec![]);
    let mut a = attempts()[0].clone();
    a.recording_id = None;
    a.started_at = r.started_at;
    a.printer_id = "someone-else".into();
    assert!(attempts_for(&r, &[a], now()).is_empty());
}

#[test]
fn two_attempts_of_one_print_read_as_one_with_identity_from_the_first_and_ending_from_the_last() {
    let mut first = attempts()[0].clone();
    let mut last = attempts()[1].clone();
    first.nozzle_diameter = Some(0.4);
    first.outcome = Some("unknown".into());
    last.nozzle_diameter = None;
    last.outcome = Some("success".into());
    last.started_at = first.started_at + chrono::Duration::minutes(30);
    let m = merged(&[&first, &last]).unwrap();
    assert_eq!(m.nozzle_diameter, Some(0.4), "identity: the one that saw the print begin");
    assert_eq!(m.outcome.as_deref(), Some("success"), "ending: the one that saw it end");
    assert!(merged(&[]).is_none());
}

// ------------------------------------------------------------------------------ the detail

#[test]
fn the_finished_print_tells_its_whole_story() {
    let d = detail_of("Dragon_Wing_SV08Max.gcode");
    assert_eq!(d.title, "Dragon Wing SV08Max");
    assert_eq!(d.headline, "Finished");
    assert_eq!(d.headline_tone, Tone::Good);
    assert!(d.has_ledger_record);
    assert_eq!(fact_value(&d, "what", "Sliced with").as_deref(), Some("Orca 2.3.1"));
    assert_eq!(fact_value(&d, "what", "Came from").as_deref(), Some("A G-code file you imported"));
    assert_eq!(fact_value(&d, "went", "Parts").as_deref(), Some("4 of 4 usable"));
    assert_eq!(fact_value(&d, "went", "Took").as_deref(), Some("3h 4m"));
    assert_eq!(fact_value(&d, "printer", "Chamber at the start").as_deref(), Some("35°"));
    assert_eq!(fact_value(&d, "printer", "Room at the start").as_deref(), Some("21°"));
    assert_eq!(fact_value(&d, "printer", "Firmware").as_deref(), Some("v0.12.0"));
    // The printer's name is "SV08 Max" and the machine is "Sovol SV08 Max": different, so both are said.
    assert_eq!(fact_value(&d, "printer", "Machine").as_deref(), Some("Sovol SV08 Max"));
}

#[test]
fn a_klipper_nozzle_says_it_comes_from_the_config_and_not_a_measurement() {
    let d = detail_of("Dragon_Wing_SV08Max.gcode");
    assert_eq!(
        fact_value(&d, "printer", "Nozzle").as_deref(),
        Some("0.4 mm hardened steel (per printer config)"),
        "Klipper reports the diameter from a config file; a swapped nozzle would make it a lie"
    );
}

#[test]
fn only_klipper_gets_the_config_caveat() {
    assert_eq!(words::nozzle(Some(0.4), None, Some("bambu")).as_deref(), Some("0.4 mm"));
    assert_eq!(words::nozzle(Some(0.4), None, Some("some-new-family")).as_deref(), Some("0.4 mm"));
    assert_eq!(words::nozzle(Some(0.6), Some("brass"), None).as_deref(), Some("0.6 mm brass"));
    assert_eq!(words::nozzle(None, Some("hardened_steel"), Some("moonraker")).as_deref(), Some("hardened steel (per printer config)"));
    assert_eq!(words::nozzle(None, None, Some("moonraker")), None);
    assert_eq!(words::nozzle(None, Some(""), None), None);
}

#[test]
fn the_estimate_story_says_how_far_out_the_first_guess_was() {
    let d = detail_of("Dragon_Wing_SV08Max.gcode");
    assert_eq!(fact_value(&d, "went", "First estimate").as_deref(), Some("2h 50m"));
    assert_eq!(fact_value(&d, "went", "Last estimate").as_deref(), Some("3h 5m"));
    assert_eq!(fact_value(&d, "went", "Against the estimate").as_deref(), Some("14m longer than first estimated"));
}

#[test]
fn a_print_close_to_its_estimate_is_called_on_time_and_a_stopped_one_makes_no_claim() {
    let t0 = parse_ts("2025-07-23T08:00:00Z").unwrap();
    let eta = |mins: i64| EtaPrediction { at: t0, predicted_finish: t0 + chrono::Duration::minutes(mins) };
    let on_time = EstimateStory::make(t0, &[eta(60)], Some(61.0 * 60.0), true).unwrap();
    assert_eq!(on_time.verdict().as_deref(), Some("About what was estimated"));
    let early = EstimateStory::make(t0, &[eta(60)], Some(40.0 * 60.0), true).unwrap();
    assert_eq!(early.verdict().as_deref(), Some("20m shorter than first estimated"));
    let stopped = EstimateStory::make(t0, &[eta(60)], Some(10.0 * 60.0), false).unwrap();
    assert_eq!(stopped.verdict(), None, "a print that was stopped has no 'how long it took'");
    // A prediction that does not land after the start is a bad record, not a negative duration.
    assert!(EstimateStory::make(t0, &[eta(-5)], None, true).is_none());
    // Two guesses under a minute apart are one guess.
    assert!(EstimateStory::make(t0, &[eta(60), EtaPrediction { at: t0, predicted_finish: t0 + chrono::Duration::seconds(3630) }], None, true)
        .unwrap()
        .last_total
        .is_none());
}

#[test]
fn the_filament_is_a_colour_and_a_word_never_a_hex_string() {
    let d = detail_of("Dragon_Wing_SV08Max.gcode");
    let row = d.sections.iter().find(|s| s.id == "filaments").unwrap().rows.first().unwrap();
    match row {
        Row::Filament { material, brand, colour_hex, colour_word, spool, slot } => {
            assert_eq!(material.as_deref(), Some("PLA"));
            assert_eq!(brand.as_deref(), Some("Sunlu"));
            assert_eq!(colour_hex.as_deref(), Some("#1E90FF"));
            assert_eq!(colour_word.as_deref(), Some("blue"));
            assert_eq!(spool.as_deref(), Some("spool-7"));
            assert_eq!(slot.as_deref(), Some("0"));
        }
        other => panic!("expected a filament row, got {other:?}"),
    }
}

#[test]
fn colour_words_are_computed_from_the_value_alone() {
    assert_eq!(words::colour("#000000").as_deref(), Some("black"));
    assert_eq!(words::colour("#FFFFFF").as_deref(), Some("white"));
    assert_eq!(words::colour("#808080").as_deref(), Some("grey"));
    assert_eq!(words::colour("#FF0000").as_deref(), Some("red"));
    assert_eq!(words::colour("#00FF00").as_deref(), Some("green"));
    assert_eq!(words::colour("#FF8800").as_deref(), Some("orange"));
    assert_eq!(words::colour("#FFFF00").as_deref(), Some("yellow"));
    assert_eq!(words::colour("#7030A0").as_deref(), Some("purple"));
    assert_eq!(words::colour("#301060").as_deref(), Some("dark purple"));
    assert_eq!(words::colour("not a colour"), None);
    assert_eq!(words::colour("#12"), None);
}

#[test]
fn a_blank_filament_is_not_drawn() {
    let mut a = attempts()[0].clone();
    a.materials = vec![Material::default(), Material { kind: Some(String::new()), ..Material::default() }];
    let r = run_of("Dragon_Wing_SV08Max.gcode");
    let d = build_detail(&r, &[&a], None, now(), &Utc);
    assert!(d.sections.iter().all(|s| s.id != "filaments"));
}

#[test]
fn the_failed_print_says_where_it_stopped_and_what_kind_of_failure_without_diagnosing() {
    let d = detail_of("Owl_Beacon_U1_5h48m.gcode");
    assert_eq!(d.headline, "Failed");
    assert_eq!(d.headline_tone, Tone::Bad);
    assert_eq!(fact_value(&d, "went", "Stopped at").as_deref(), Some("layer 58, 11.6 mm high"));
    assert_eq!(fact_value(&d, "went", "Kind of failure").as_deref(), Some("Runout"));
    assert_eq!(fact_value(&d, "went", "What the hub noted").as_deref(), Some("ran out on head 3"));
    assert_eq!(fact_value(&d, "went", "Ran for").as_deref(), Some("1h 30m"));
    assert!(fact_value(&d, "went", "Took").is_none(), "'took' is for a print that finished");
}

#[test]
fn a_printer_with_no_single_nozzle_says_why_instead_of_showing_nothing() {
    let d = detail_of("Owl_Beacon_U1_5h48m.gcode");
    assert_eq!(fact_value(&d, "printer", "Nozzle").as_deref(), Some("The printer gave no single nozzle to name"));
    assert_eq!(words::nozzle_status(Some("not_recorded")), None, "nothing was ever asked: no row");
    assert_eq!(words::nozzle_status(Some("captured")), None);
    assert!(words::nozzle_status(Some("unsupported")).unwrap().contains("can't say"));
}

#[test]
fn the_failed_prints_pauses_errors_and_approvals_are_all_there() {
    let d = detail_of("Owl_Beacon_U1_5h48m.gcode");
    assert_eq!(fact_value(&d, "issues", "Paused").as_deref(), Some("1 time"));
    assert_eq!(fact_value(&d, "issues", "Errors raised").as_deref(), Some("1"));
    assert_eq!(fact_value(&d, "issues", "Needed your approval").as_deref(), Some("1 time"));
    let ev = events(&d);
    let has = |t: &str, tone: Tone| ev.iter().any(|(x, y)| x == t && *y == tone);
    assert!(has("Filament ran out on head 3 (layer 41)", Tone::Bad), "{ev:?}");
    assert!(has("Paused (layer 41)", Tone::Warning), "{ev:?}");
    assert!(has("You stepped in (filament swap)", Tone::Neutral), "{ev:?}");
    assert!(has("Resume sent, not sent, the printer was in a different state", Tone::Warning), "{ev:?}");
    assert!(!ev.iter().any(|(t, _)| t.contains("approval")), "an approval is counted above, not repeated as an event");
}

#[test]
fn events_come_in_the_order_they_happened() {
    let d = detail_of("Owl_Beacon_U1_5h48m.gcode");
    let times: Vec<DateTime<Utc>> = d
        .sections
        .iter()
        .filter(|s| s.id == "issues")
        .flat_map(|s| s.rows.iter())
        .filter_map(|r| if let Row::Event { at, .. } = r { Some(*at) } else { None })
        .collect();
    assert!(times.len() >= 4);
    assert!(times.windows(2).all(|w| w[0] <= w[1]), "{times:?}");
}

#[test]
fn a_speed_change_sent_to_the_printer_is_listed_with_its_number() {
    let d = detail_of("Dragon_Wing_SV08Max.gcode");
    assert!(events(&d).iter().any(|(t, _)| t == "Speed changed to 90%"), "{:?}", events(&d));
    assert_eq!(words::command("speed", None), "Speed changed");
    assert_eq!(words::command("exclude_object", None), "An object was skipped");
    assert_eq!(words::command("some_new_thing", None), "Some new thing", "an unknown action is shown humanised, not hidden");
}

#[test]
fn what_a_command_came_to_is_said_in_words() {
    assert_eq!(words::command_outcome(Some("sent")), None);
    assert_eq!(words::command_outcome(Some("")), None);
    assert_eq!(words::command_outcome(None), None);
    assert_eq!(words::command_outcome(Some("confirm_required")).as_deref(), Some("waited for your approval"));
    assert_eq!(words::command_outcome(Some("blocked_kill_switch")).as_deref(), Some("not sent, the kill switch was on"));
    assert_eq!(words::command_outcome(Some("blocked_offline")).as_deref(), Some("not sent, the printer was offline"));
    assert_eq!(words::command_outcome(Some("failed_driver extra")).as_deref(), Some("not sent, the printer did not accept it"));
    assert_eq!(words::command_outcome(Some("weird_new")).as_deref(), Some("not sent (weird new)"));
}

#[test]
fn a_print_with_no_ledger_record_still_shows_what_the_recorder_flagged() {
    let d = detail_of("Calibration_Cube.gcode");
    assert!(!d.has_ledger_record);
    let ev: Vec<String> = events(&d).into_iter().map(|e| e.0).collect();
    assert!(ev.contains(&"Started printing (layer 0)".to_string()), "{ev:?}");
    assert!(ev.contains(&"The hub restarted, and carried on recording this print".to_string()), "{ev:?}");
    assert!(!ev.iter().any(|t| t.to_lowercase().contains("print ended")), "the outcome is never restated");
    // Nothing the ledger would have supplied is invented.
    assert!(d.sections.iter().all(|s| s.id != "filaments"));
    assert!(fact_value(&d, "printer", "Nozzle").is_none());
    assert!(fact_value(&d, "printer", "Printer").is_some(), "the printer's own name is known without the ledger");
}

#[test]
fn a_print_that_is_still_going_says_how_long_it_has_run_and_does_not_claim_an_end() {
    let d = detail_of("Boat.gcode");
    assert_eq!(d.headline, "Printing now");
    assert_eq!(d.headline_tone, Tone::Info);
    assert_eq!(fact_value(&d, "went", "Running for").as_deref(), Some("1h 0m"));
    assert!(fact_value(&d, "went", "Ended").is_none());
    assert!(fact_value(&d, "went", "Took").is_none());
}

#[test]
fn a_clean_ended_print_says_what_the_record_holds_and_not_that_nothing_went_wrong() {
    // The only flag is the outcome restated, so nothing else is on file.
    let only_ended = |state: &str| synthetic(state, vec![flag(FlagKind::State, "print ended: x")]);
    let say = |r: &PrintRun| {
        let rows = issues(r, None, &Utc);
        match rows.as_slice() {
            [Row::Note { text }] => text.clone(),
            other => panic!("expected one note, got {other:?}"),
        }
    };
    assert_eq!(say(&only_ended("complete")), "Nothing was flagged while the hub was watching.");
    assert_eq!(
        say(&only_ended("error")),
        "This print failed, and the hub recorded no reason for it. There is nothing more to show here."
    );
    assert_eq!(say(&only_ended("cancelled")), "This print was stopped, and the hub recorded nothing else about it.");
    assert_eq!(say(&only_ended("not_recorded")), "The hub didn't see this print end, so there is no record of how it finished.");
}

#[test]
fn with_no_record_at_all_the_screen_makes_no_claim_about_how_it_went() {
    let r = synthetic("complete", vec![]);
    assert!(issues(&r, None, &Utc).is_empty(), "'nothing was flagged' cannot be said from no record");
    let still_going = synthetic("in_progress", vec![flag(FlagKind::State, "print ended: x")]);
    assert!(issues(&still_going, None, &Utc).is_empty(), "'nothing happened' cannot be said of a print that has not finished");
}

#[test]
fn the_ledgers_more_specific_endings_win_over_the_plain_one() {
    let mut a = attempts()[0].clone();
    let r = run_of("Dragon_Wing_SV08Max.gcode");
    a.outcome = Some("cancelled_by_user".into());
    assert_eq!(build_detail(&r, &[&a], None, now(), &Utc).headline, "Stopped by you");
    a.outcome = Some("cancelled_by_printer".into());
    assert_eq!(build_detail(&r, &[&a], None, now(), &Utc).headline, "Stopped by the printer");
    a.outcome = Some("partial".into());
    let d = build_detail(&r, &[&a], None, now(), &Utc);
    assert_eq!((d.headline.as_str(), d.headline_tone), ("Partly usable", Tone::Warning));
    a.outcome = Some("success".into());
    assert_eq!(build_detail(&r, &[&a], None, now(), &Utc).headline, "Finished", "'success' adds nothing to the row's own word");
}

#[test]
fn a_failure_says_how_far_in_it_got_and_only_what_the_hub_recorded() {
    // REVERT: drop the `how_far` clause in `build_detail` and the first two assertions go red.
    let r = run_of("Dragon_Wing_SV08Max.gcode");
    let stopped = |layer: Option<i64>, elapsed: Option<f64>| {
        let mut a = attempts()[0].clone();
        a.failed_at_layer = layer;
        a.failed_at_height_mm = None;
        a.failed_at_elapsed_s = elapsed;
        fact_value(&build_detail(&r, &[&a], None, now(), &Utc), "went", "Stopped at")
    };
    assert_eq!(stopped(Some(340), Some(7312.0)).as_deref(), Some("layer 340, about 2 hours in"));
    assert_eq!(stopped(None, Some(1500.0)).as_deref(), Some("about 25 minutes in"), "elapsed alone is still useful");
    assert_eq!(stopped(Some(4), None).as_deref(), Some("layer 4"), "no print clock: the layer, and nothing invented");
    assert_eq!(stopped(None, None), None, "an older record has no line at all");
    assert_eq!(stopped(None, Some(0.0)), None, "a zero is not shown");
}

#[test]
fn how_far_in_is_worded_for_a_person() {
    assert_eq!(words::how_far_in(Some(30.0)).as_deref(), Some("under a minute in"));
    assert_eq!(words::how_far_in(Some(3600.0)).as_deref(), Some("about 1 hour in"));
    assert_eq!(words::how_far_in(Some(31.0 * 3600.0)).as_deref(), Some("about 31 hours in"));
    assert_eq!(words::how_far_in(None), None);
    assert_eq!(words::how_far_in(Some(-5.0)), None);
}

#[test]
fn an_end_the_hub_missed_but_the_printer_later_confirmed_is_said_as_learned_late() {
    // REVERT: drop the `late` clause in `build_detail` and these read "Result not recorded" again.
    let r = synthetic("not_recorded", vec![]);
    let head = |end: Option<&str>, src: Option<&str>| {
        let mut a = attempts()[0].clone();
        a.end_state = end.map(str::to_string);
        a.outcome_source = src.map(str::to_string);
        let d = build_detail(&r, &[&a], None, now(), &Utc);
        (d.headline.clone(), d.headline_tone)
    };
    assert_eq!(head(Some("complete"), Some("reconciled")), ("Finished (confirmed later)".into(), Tone::Good));
    assert_eq!(head(Some("cancelled"), Some("reconciled")), ("Stopped (confirmed later)".into(), Tone::Warning));
    assert_eq!(head(Some("error"), Some("reconciled")), ("Failed (confirmed later)".into(), Tone::Bad));
    assert_eq!(head(None, Some("not_observed")).0, "Result not recorded", "nothing was learned, so nothing is claimed");
    assert_eq!(head(Some("complete"), None).0, "Result not recorded", "an unknown provenance is not claimed");
    assert_eq!(head(Some("complete"), Some("printer")).0, "Result not recorded", "a verdict seen live is never labelled confirmed later");
    assert_eq!(head(Some("complete"), Some("not_observed")).0, "Result not recorded", "only `reconciled` is a late confirmation");
    let seen = synthetic("complete", vec![]);
    let mut a = attempts()[0].clone();
    a.end_state = Some("cancelled".into());
    a.outcome_source = Some("reconciled".into());
    assert_eq!(build_detail(&seen, &[&a], None, now(), &Utc).headline, "Finished", "the recording wins where it saw the end");
}

#[test]
fn a_fact_the_hub_did_not_record_is_not_drawn() {
    let mut a = attempts()[0].clone();
    a.firmware_version = None;
    a.chamber_temp_at_start = None;
    a.ambient_if_known = None;
    a.usable_objects = None;
    a.source = None;
    a.orca_version = None;
    a.nozzle_diameter = None;
    a.nozzle_type = None;
    a.nozzle_status = Some("not_recorded".into());
    let r = run_of("Dragon_Wing_SV08Max.gcode");
    let d = build_detail(&r, &[&a], Some("SV08 Max"), now(), &Utc);
    for (section, label) in [
        ("printer", "Firmware"),
        ("printer", "Chamber at the start"),
        ("printer", "Room at the start"),
        ("printer", "Nozzle"),
        ("went", "Parts"),
        ("what", "Came from"),
        ("what", "Sliced with"),
    ] {
        assert!(fact_value(&d, section, label).is_none(), "{label} was drawn although the hub recorded nothing");
    }
    // A section with nothing in it does not appear at all.
    assert!(d.sections.iter().all(|s| !s.rows.is_empty()));
}

#[test]
fn the_machine_row_is_left_out_when_it_only_repeats_the_printers_name() {
    let mut a = attempts()[0].clone();
    a.brand = Some("Sovol".into());
    a.model = Some("SV08 Max".into());
    a.variant = None;
    let r = run_of("Dragon_Wing_SV08Max.gcode");
    let same = build_detail(&r, &[&a], Some("sovol sv08 max"), now(), &Utc);
    assert!(fact_value(&same, "printer", "Machine").is_none());
    a.brand = Some("Sovol".into());
    a.model = Some("Sovol".into());
    let dup = build_detail(&r, &[&a], Some("x"), now(), &Utc);
    assert_eq!(fact_value(&dup, "printer", "Machine").as_deref(), Some("Sovol"), "a repeated word is said once");
}

// -------------------------------------------------------------------------- formatting

#[test]
fn durations_are_said_the_way_the_phone_says_them() {
    assert_eq!(duration(0.0), "<1m");
    assert_eq!(duration(29.0), "<1m");
    assert_eq!(duration(60.0), "1m");
    assert_eq!(duration(119.0), "1m");
    assert_eq!(duration(59.0 * 60.0), "59m");
    assert_eq!(duration(3600.0), "1h 0m");
    assert_eq!(duration(3600.0 * 6.0 + 17.0 * 60.0), "6h 17m");
    assert_eq!(duration(-5.0), "<1m", "never negative");
}

#[test]
fn relative_times_step_through_the_units() {
    let t = parse_ts("2025-07-25T12:00:00Z").unwrap();
    let ago = |secs: i64| relative(t - chrono::Duration::seconds(secs), t);
    assert_eq!(ago(10), "now");
    assert_eq!(ago(5 * 60), "5 min. ago");
    assert_eq!(ago(3 * 3600), "3 hr. ago");
    assert_eq!(ago(24 * 3600), "1 day ago");
    assert_eq!(ago(3 * 86400), "3 days ago");
    assert_eq!(ago(14 * 86400), "2 wk. ago");
    assert_eq!(ago(90 * 86400), "3 mo. ago");
    assert_eq!(ago(400 * 86400), "1 yr. ago");
}

#[test]
fn day_and_time_are_written_in_the_zone_given() {
    let t = parse_ts("2025-07-25T09:05:00Z").unwrap();
    assert_eq!(day_time(t, &Utc), "Fri 25 Jul, 09:05");
    let plus_one = chrono::FixedOffset::east_opt(3600).unwrap();
    assert_eq!(day_time(t, &plus_one), "Fri 25 Jul, 10:05");
}

#[test]
fn timestamps_with_and_without_a_zone_both_read() {
    assert!(parse_ts("2025-07-25T09:05:00Z").is_some());
    assert!(parse_ts("2025-07-25T09:05:00+01:00").is_some());
    assert!(parse_ts("2025-07-25T09:05:00.250").is_some());
    assert!(parse_ts("yesterday").is_none());
    assert_eq!(parse_ts("2025-07-25T10:05:00+01:00"), parse_ts("2025-07-25T09:05:00Z"));
}

#[test]
fn titles_lose_their_extension_and_nothing_else() {
    assert_eq!(title_of("Boat.gcode"), "Boat");
    assert_eq!(title_of("Boat.GCODE.3MF"), "Boat");
    assert_eq!(title_of("Boat.3mf"), "Boat");
    assert_eq!(title_of("My.gcode.v2.gcode"), "My.gcode.v2");
    assert_eq!(title_of("Boat"), "Boat");
}

// ------------------------------------------------------------------------ the thumbnail

fn pf(name: &str, path: &str, kind: &str, has: bool) -> PilotFile {
    serde_json::from_value(json!({"path": path, "name": name, "kind": kind, "has_thumbnail": has})).unwrap()
}

#[test]
fn the_picture_is_the_file_that_actually_printed_when_the_folder_still_has_it() {
    let r = synthetic("complete", vec![]);
    let folder = vec![pf("other.gcode", "/o", "gcode", true), pf("x.gcode", "/p/x.gcode", "gcode", true)];
    let t = thumbnail_for(&r, &folder);
    assert_eq!(t.path.as_deref(), Some("/p/x.gcode"));
    assert!(t.may_have_picture);
}

#[test]
fn a_renamed_copy_is_found_by_its_name_when_there_is_exactly_one() {
    let mut r = synthetic("complete", vec![]);
    r.file = "Dragon Wing_SV08.gcode".into();
    let folder = vec![pf("dragon-wing-sv08.3mf", "/p/d.3mf", "3mf", true)];
    assert_eq!(thumbnail_for(&r, &folder).path.as_deref(), Some("/p/d.3mf"));
}

#[test]
fn two_files_of_one_name_show_no_picture_rather_than_the_wrong_one() {
    let mut r = synthetic("complete", vec![]);
    r.file = "Dragon.gcode".into();
    let folder = vec![pf("dragon.3mf", "/a", "3mf", true), pf("DRAGON.stl", "/b", "stl", false)];
    let t = thumbnail_for(&r, &folder);
    assert_eq!(t.path, None);
    assert!(!t.may_have_picture);
    assert_eq!(t.kind.as_deref(), Some("gcode"), "the kind icon comes from the PRINTED file's name");
}

#[test]
fn no_matching_file_gives_the_kind_icon_and_asks_for_no_picture() {
    let r = synthetic("complete", vec![]);
    let t = thumbnail_for(&r, &[pf("unrelated.gcode", "/u", "gcode", true)]);
    assert_eq!((t.path, t.may_have_picture), (None, false));
    assert_eq!(t.kind.as_deref(), Some("gcode"));
    let mut odd = synthetic("complete", vec![]);
    odd.file = "mystery".into();
    assert_eq!(thumbnail_for(&odd, &[]).kind, None);
}

#[test]
fn match_keys_ignore_extension_case_and_punctuation() {
    assert_eq!(match_key("Robin+Coloured+17cm.3mf"), "robincoloured17cm");
    assert_eq!(match_key("A_B-c d.gcode.3mf"), "abcd");
    assert_eq!(match_key(".stl"), "");
}

// ----------------------------------------------------------------------------- pictures

fn pic(job: &str, minute: i64) -> Picture {
    let when = parse_ts("2025-07-23T08:00:00Z").unwrap() + chrono::Duration::minutes(minute);
    Picture { job_id: job.into(), at: when.format("%Y-%m-%dT%H:%M:%SZ").to_string(), layer: Some(minute), time_text: String::new(), when }
}

#[test]
fn thinning_keeps_the_first_and_the_last_and_never_exceeds_the_limit() {
    let all: Vec<Picture> = (0..1000).map(|m| pic("j", m)).collect();
    let t = thin(all.clone(), 400);
    assert_eq!(t.len(), 400);
    assert_eq!(t.first().unwrap().at, all.first().unwrap().at);
    assert_eq!(t.last().unwrap().at, all.last().unwrap().at, "the last picture IS the finished plate");
    assert!(t.windows(2).all(|w| w[0].when < w[1].when), "oldest first, no repeats");
    assert_eq!(thin(all[..300].to_vec(), 400).len(), 300, "fewer than the limit come back unchanged");
    assert_eq!(thin(all[..3].to_vec(), 1).len(), 3, "a limit under 2 means no cap");
    assert_eq!(thin(all[..3].to_vec(), 2).len(), 2, "two keeps the first and the last");
}

#[test]
fn thinning_sorts_a_jumbled_answer() {
    let jumbled = vec![pic("j", 5), pic("j", 1), pic("j", 3)];
    let t = thin(jumbled, 400);
    assert_eq!(t.iter().map(|p| p.layer.unwrap()).collect::<Vec<_>>(), [1, 3, 5]);
}

#[test]
fn the_index_decodes_skipping_what_has_no_time() {
    let rows = vec![
        json!({"at": "2025-07-23T08:00:00Z", "layer": 3, "state": "printing", "thumb_url": "/x", "frame_url": "/y"}),
        json!({"layer": 4}),
        json!({"at": "nonsense"}),
        json!({"at": "2025-07-23T08:01:00Z"}),
    ];
    let p = decode_pictures("job", &rows, &Utc);
    assert_eq!(p.len(), 2);
    assert_eq!(p[0].layer, Some(3));
    assert_eq!(p[0].time_text, "08:00");
    assert_eq!(p[1].layer, None);
    assert_eq!(p[0].job_id, "job");
}

#[test]
fn pictures_that_all_loaded_show_with_no_apology() {
    let r = run_of("Dragon_Wing_SV08Max.gcode");
    let v = combine_pictures(&r, vec![Ok(vec![pic("a", 0), pic("a", 10)])]);
    assert_eq!(v.entries.len(), 2);
    assert!(v.note.is_none() && v.problem.is_none());
}

#[test]
fn pictures_that_partly_loaded_say_which_part_is_missing() {
    let r = run_of("Calibration_Cube.gcode");
    let v = combine_pictures(&r, vec![Ok(vec![pic("a", 0)]), Err("The hub did not answer in time.".into())]);
    assert_eq!(v.entries.len(), 1);
    let note = v.note.unwrap();
    assert!(note.contains("couldn't be loaded") && note.contains("did not answer in time") && note.contains("skips that part"), "{note}");
    assert!(v.problem.is_none());
}

#[test]
fn pictures_that_all_failed_say_so_and_offer_a_retry() {
    let r = run_of("Calibration_Cube.gcode");
    let v = combine_pictures(&r, vec![Err("no route".into()), Err("other".into())]);
    assert!(v.entries.is_empty());
    let p = v.problem.unwrap();
    assert!(p.text.contains("couldn't be loaded") && p.text.contains("no route"), "{}", p.text);
    assert!(p.can_retry, "a failed request is one asking again could fix");
}

#[test]
fn no_pictures_at_all_is_two_different_truths_and_neither_offers_a_retry() {
    let mut none = run_of("Dragon_Wing_SV08Max.gcode");
    none.frames = 0;
    let p = combine_pictures(&none, vec![]).problem.unwrap();
    assert_eq!(p.text, "The hub kept no pictures of this print.");
    assert!(!p.can_retry);
    let mut pruned = none.clone();
    pruned.frames = 900;
    let p = combine_pictures(&pruned, vec![Ok(vec![])]).problem.unwrap();
    assert!(p.text.contains("no longer has the pictures") && p.text.contains("clears the oldest"), "{}", p.text);
    assert!(!p.can_retry, "pruned pictures do not come back");
}

#[test]
fn the_rewind_marks_where_the_recorder_flagged_something_and_not_plain_state_changes() {
    let mut r = synthetic("error", vec![]);
    let t0 = r.started_at;
    let at = |m: i64| t0 + chrono::Duration::minutes(m);
    r.flags = vec![
        Flag { at: at(0), layer: None, kind: FlagKind::State, text: "idle -> printing".into() },
        Flag { at: at(41), layer: Some(41), kind: FlagKind::Pause, text: "printing -> paused".into() },
        Flag { at: at(58), layer: Some(58), kind: FlagKind::Error, text: "boom".into() },
    ];
    let v = combine_pictures(&r, vec![Ok((0..=60).step_by(10).map(|m| pic("j", m)).collect())]);
    // pictures at 0,10,..,60 -> a pause at 41 is nearest 40 (index 4), an error at 58 nearest 60 (index 6)
    assert_eq!(v.marks, [4, 6]);
}

#[test]
fn only_segments_the_hub_holds_pictures_for_are_asked_about() {
    let mut r = run_of("Calibration_Cube.gcode");
    r.segments = vec![Segment { job_id: "a".into(), frames: 0 }, Segment { job_id: "b".into(), frames: 12 }];
    assert_eq!(segments_to_ask(&r), ["b"]);
    r.segments = vec![Segment { job_id: "a".into(), frames: 0 }];
    assert!(segments_to_ask(&r).is_empty());
    r.segments = vec![];
    r.frames = 5;
    assert_eq!(segments_to_ask(&r), [r.print_id.clone()], "a hub with no segment list: the print id is the recording");
    r.frames = 0;
    assert!(segments_to_ask(&r).is_empty());
}


// ------------------------------------------------------------- one rule with the phone

fn at(secs: i64) -> DateTime<Utc> {
    parse_ts("2025-07-28T10:00:00Z").unwrap() + chrono::Duration::seconds(secs)
}

fn flag_at(secs: i64, layer: i64, text: &str) -> Flag {
    Flag { at: at(secs), layer: Some(layer), kind: FlagKind::State, text: text.to_string() }
}

fn story(flags: Vec<Flag>) -> Vec<String> {
    let mut r = synthetic("complete", flags);
    r.started_at = at(0);
    r.ended_at = Some(at(7200));
    issues(&r, None, &chrono::Utc)
        .into_iter()
        .filter_map(|row| match row {
            Row::Event { text, .. } => Some(text),
            _ => None,
        })
        .collect()
}

#[test]
fn the_real_a1_flag_list_never_says_started_twice() {
    let ev = story(vec![
        flag_at(0, 0, "idle -> printing"),
        flag_at(100, 16, "offline -> printing"),
        flag_at(200, 17, "printing -> offline"),
        flag_at(211, 17, "offline -> printing"),
        flag_at(300, 22, "printing -> offline"),
        flag_at(301, 23, "offline -> printing"),
        flag_at(400, 25, "offline -> printing"),
    ]);
    assert_eq!(
        ev,
        vec![
            "Started printing (layer 0)",
            "Back in contact; still printing (layer 16)",
            "Lost contact for a few seconds; the print carried on (layer 17)",
            "Lost contact for a few seconds; the print carried on (layer 23)",
            "Back in contact; still printing (layer 25)",
        ]
    );
    assert_eq!(ev.iter().filter(|t| t.to_lowercase().contains("started")).count(), 1);
}

#[test]
fn a_lost_contact_pair_says_how_long_and_a_trailing_loss_says_so() {
    assert_eq!(
        story(vec![flag_at(0, 3, "printing -> offline"), flag_at(300, 9, "offline -> printing")]),
        vec!["Lost contact for 5 min; the print carried on (layer 9)"]
    );
    assert_eq!(
        story(vec![flag_at(0, 3, "printing -> offline"), flag_at(3900, 9, "offline -> paused")]),
        vec!["Lost contact for 1h 5m; the print carried on (layer 9)"]
    );
    assert_eq!(story(vec![flag_at(0, 3, "printing -> offline")]), vec!["Lost contact with the printer (layer 3)"]);
    assert_eq!(story(vec![flag_at(0, 3, "paused -> printing")]), vec!["Resumed (layer 3)"]);
}

#[test]
fn a_second_bare_start_is_not_another_start() {
    let ev = story(vec![flag_at(0, 0, "idle -> printing"), flag_at(60, 5, "idle -> printing")]);
    assert_eq!(ev, vec!["Started printing (layer 0)", "Back in contact; still printing (layer 5)"]);
}

#[test]
fn a_name_that_is_only_slicer_settings_is_not_the_title() {
    use print_name::{looks_like_settings, of};
    assert_eq!(of("0.15mm layer, 1 walls, 19% infill.gcode.3mf", None, None),
        ("Unnamed model".to_string(), Some("0.15mm layer, 1 walls, 19% infill".to_string())));
    assert_eq!(of("1_0.2mm layer, 2 walls, 15% infill.gcode.3mf", None, None).1.as_deref(),
        Some("0.2mm layer, 2 walls, 15% infill"), "the plate prefix goes");
    assert_eq!(of("PLA 3 walls and 20% infill.3mf", None, None).0, "Unnamed model", "the second pattern");
    assert_eq!(of("Macaroon_fidget-U1-9up.gcode", None, None), ("Macaroon fidget-U1-9up".to_string(), None));
    assert_eq!(of("phone_stand.gcode", None, None), ("phone stand".to_string(), None));
    assert_eq!(of("a__b   c.3mf", None, None), ("a b c".to_string(), None), "repeated spaces collapse");
    assert_eq!(of("___.gcode", None, None).0, "Unnamed model", "a name that cleans to nothing is no name");
    assert_eq!(of("phone_stand.gcode", Some("Phone Stand v2"), None).0, "Phone Stand v2", "the hub's title wins");
    assert_eq!(of("/sd/Boat.GCODE.3MF", None, None), ("Boat".to_string(), None));
    assert_eq!(of("x.gcode", Some("Little Boat"), Some("0.2mm layer")), ("Little Boat".to_string(), Some("0.2mm layer".to_string())));
    assert_eq!(of("0.2mm layer.gcode", Some("  "), None).0, "Unnamed model", "a blank hub name is no name");
    assert!(!looks_like_settings("0.2mmlayer"), "needs a space before layer");
    assert!(!looks_like_settings("Wall hook 2 walls"), "walls alone is not settings");
    assert!(looks_like_settings("20MM LAYER test"));
    assert!(!looks_like_settings("Benchy 0.2mm layer"), "the layer pattern is anchored at the start");
}

#[test]
fn the_list_and_detail_use_the_name_rule_and_the_hub_name_when_sent() {
    let mut r = synthetic("complete", vec![]);
    r.file = "0.15mm layer, 1 walls, 19% infill.gcode.3mf".into();
    let rows = history_rows(vec![r.clone()], |_| None, &[], now());
    assert_eq!(rows[0].title, "Unnamed model");
    assert_eq!(rows[0].detail.as_deref(), Some("0.15mm layer, 1 walls, 19% infill"));
    r.display_name = Some("Garden Gnome".into());
    r.display_detail = Some("0.15mm layer".into());
    let rows = history_rows(vec![r.clone()], |_| None, &[], now());
    assert_eq!((rows[0].title.as_str(), rows[0].detail.as_deref()), ("Garden Gnome", Some("0.15mm layer")));
    let d = build_detail(&r, &[], None, now(), &chrono::Utc);
    assert_eq!((d.title.as_str(), d.detail.as_deref()), ("Garden Gnome", Some("0.15mm layer")));
}

#[test]
fn the_hub_name_fields_are_read_from_the_wire() {
    let v = vec![json!({"print_id":"p1","file":"a.gcode","started_at":"2025-07-28T10:00:00Z","state":"complete",
        "display_name":"Boat","display_detail":null})];
    let r = decode_runs(&v, "a1");
    assert_eq!(r[0].display_name.as_deref(), Some("Boat"));
    assert_eq!(r[0].display_detail, None);
}

fn in_progress(id: &str, printer: &str, started: i64) -> PrintRun {
    let mut r = synthetic("in_progress", vec![]);
    r.print_id = id.into();
    r.printer_id = Some(printer.into());
    r.started_at = at(started);
    r.ended_at = None;
    r
}

#[test]
fn a_print_is_in_exactly_one_place_and_a_stale_one_says_why() {
    let runs = vec![in_progress("old", "a1", 0), in_progress("new", "a1", 1000), in_progress("lost", "sv08", 0)];
    let rows = history_rows_live(
        runs,
        |_| None,
        &[],
        at(5000),
        |id| Some(if id == "a1" { Live::Running } else { Live::OutOfContact }),
    );
    assert_eq!(rows.len(), 3, "each print once");
    assert!(rows.iter().all(|r| r.outcome == "Printing now"), "never among the finished");
    let by = |id: &str| rows.iter().find(|r| r.print_id == id).unwrap();
    assert!(by("new").summary.is_none(), "the live one claims nothing extra");
    assert!(by("old").summary.as_ref().unwrap().sentence.contains("not closed"));
    assert!(by("lost").summary.as_ref().unwrap().sentence.contains("out of contact"));
    // With no live answer nothing is claimed.
    let rows = history_rows(vec![in_progress("x", "a1", 0)], |_| None, &[], at(10));
    assert!(rows[0].summary.is_none());
    // An idle printer still has the print under Printing now, with the true sentence.
    let rows = history_rows_live(vec![in_progress("x", "a1", 0)], |_| None, &[], at(10), |_| Some(Live::NotPrinting));
    assert!(rows[0].summary.as_ref().unwrap().sentence.contains("not closed"));
}

// A PAUSED PRINTER'S LIVE PRINT READS "Paused now" (real-maker check: the garage SV08, paused for a run-out, was
// "Printing now" in history). Only its newest in_progress print; an older unclosed one keeps its sentence.
// MUTATION: map Paused to Live::Running, or drop `live_paused` -> red.
#[test]
fn a_paused_printers_live_print_reads_paused_now() {
    let runs = vec![in_progress("old", "g", 0), in_progress("new", "g", 1000), in_progress("other", "a1", 1000)];
    let rows = history_rows_live(runs, |_| None, &[], at(5000), |id| Some(if id == "g" { Live::Paused } else { Live::Running }));
    let by = |id: &str| rows.iter().find(|r| r.print_id == id).unwrap();
    assert_eq!(by("new").outcome, "Paused now");
    assert!(by("new").summary.is_none(), "the live one claims nothing extra");
    assert_eq!(by("old").outcome, "Printing now");
    assert!(by("old").summary.is_some());
    assert_eq!(by("other").outcome, "Printing now");
}
