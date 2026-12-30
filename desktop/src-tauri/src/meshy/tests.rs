//! Meshy on the desktop against the phone's rules and the hub's own wire (`meshy.py` `Job.to_dict`, `set_key`, `refusal`;
//! `meshcheck.evaluate`). Where a test pins a rule one edit would break, the edit is named in a `MUTANT:` line.
//! The desktop takes no key: nothing here saves, sends or shows one.

use super::*;
use serde_json::json;

fn running() -> Value {
    json!({"id": "mj-1", "state": "running", "stage": "generating", "message": "Meshy is building the 3D shape, 42% done. This takes a few minutes; you can leave this screen.",
           "prompt": "A small dragon", "progress": 42, "credits": null, "elapsed_s": 65, "library_id": null, "printability": null, "error": null})
}

fn done() -> Value {
    json!({"id": "mj-1", "state": "done", "stage": "done", "message": "It is in your Library.", "prompt": "A small dragon", "progress": 100,
           "credits": 20, "elapsed_s": 190, "library_id": "lib-7",
           "printability": {"ready": false, "summary": "Nothing found that would stop it, but I could not measure how thin the thin parts are.",
                            "checks": [{"status": "pass", "check": "watertight", "sentence": "The surface is sealed."},
                                       {"status": "unknown", "check": "walls", "sentence": "I cannot measure how thick the thin parts are."}],
                            "bed_note": "No printer was named, so I do not know the bed size.",
                            "measured": {"size_mm": [40.0, 32.5, 60.0], "triangles": 20000, "volume_cm3": 31.2}},
           "error": null})
}

fn lib() -> Vec<(String, String, Option<String>)> {
    vec![("lib-7".into(), "a-small-dragon.stl".into(), Some("/hub/PrinterPilot/a-small-dragon.stl".into()))]
}

// ------------------------------------------------------------------------------------------------ the hub's answers

/// MUTANT: `read_reply` treats every 404 as an older hub, or none.
#[test]
fn a_404_with_no_words_is_an_old_hub_and_one_with_the_hubs_reason_is_a_real_answer() {
    assert_eq!(read_reply(404, &json!("404: Not Found")), Reply::TooOld);
    assert_eq!(read_reply(404, &Value::Null), Reply::TooOld);
    assert_eq!(read_reply(404, &json!({"reason": "404: Not Found"})), Reply::TooOld);
    match read_reply(404, &json!({"reason": "No such Meshy job.", "fix": "It may be older than the hub keeps."})) {
        Reply::Refused(f) => assert_eq!((f.status, f.reason.as_str()), (404, "No such Meshy job.")),
        other => panic!("{other:?}"),
    }
}

/// MUTANT: `is_available` treats a missing field, a string or null as available; or reads `jobs` being non-empty.
#[test]
fn only_a_clear_true_from_the_hub_makes_meshy_available() {
    assert!(is_available(&json!({"jobs": [], "available": true})));
    assert!(!is_available(&json!({"jobs": [], "available": false})));
    assert!(!is_available(&json!({"jobs": [{"id": "a"}]})), "an older hub with jobs but no field");
    assert!(!is_available(&json!({"jobs": [], "available": "true"})));
    assert!(!is_available(&json!({"jobs": [], "available": null})));
    assert!(!is_available(&Value::Null));
}

/// MUTANT: `failed_view` stops calling `without_key_prompt`: the hub's "Add your Meshy API key in Settings" would reach the
/// screen, and this app never asks for a key.
#[test]
fn a_hub_sentence_that_tells_the_customer_to_add_a_key_is_not_passed_on() {
    let f = Failure { status: 409, reason: "No Meshy key is stored on this Mac.".into(), fix: "Add your Meshy API key in Settings first.".into(), ..Default::default() };
    let v = refused_job("x", &f).failed.unwrap();
    assert_eq!((v.reason.as_str(), v.fix.as_str()), ("No Meshy key is stored on this Mac.", ""));
    let ok = Failure { reason: "Meshy has a problem.".into(), fix: "Try again shortly.".into(), ..Default::default() };
    assert_eq!(refused_job("x", &ok).failed.unwrap().fix, "Try again shortly.");
    let j = json!({"id": "mj-3", "state": "failed", "stage": "failed", "message": "m", "prompt": "x", "elapsed_s": 1,
                   "error": {"reason": "The Meshy key was removed before this finished.", "fix": "Add your Meshy API key in Settings.", "meshy_said": ""}});
    assert_eq!(job_view(&j, &[]).failed.unwrap().fix, "");
}

/// MUTANT: add a key box, a key route or a PUT/DELETE to the Meshy files.
#[test]
fn nothing_of_this_app_names_the_key_route_or_offers_a_key() {
    let all = [include_str!("../meshy.rs"), include_str!("../hub/meshy.rs"), include_str!("../../../src/Meshy.tsx")];
    for (n, s) in all.iter().enumerate() {
        let code: String = s.lines().map(|l| l.split("//").next().unwrap_or("")).collect::<Vec<_>>().join("\n");
        assert!(!code.contains(&["/v1/meshy/", "key"].concat()), "file {n} names the key route");
        for w in ["Paste it here", "connection code", "Connect your Meshy", "\"PUT\"", "\"DELETE\"", "type=\"password\""] {
            assert!(!code.contains(w), "file {n} contains {w:?}");
        }
    }
}

/// The hub is "your Mac"; the computer running the app is "this computer", never "this Mac".
#[test]
fn the_words_never_call_this_computer_a_mac() {
    let f = serde_json::to_string(&form_view(&[("u1".into(), "U1".into())])).unwrap();
    for s in [f, TROUBLE.to_string()] {
        assert!(!s.contains("this Mac") && !s.contains("This Mac"), "{s}");
        assert!(!s.contains("this phone"), "{s}");
    }
}

// ------------------------------------------------------------------------------------------------ the form and the body

/// MUTANT: `start_body` sends the untrimmed text, or always sends a `printer` key.
#[test]
fn the_generate_body_is_the_trimmed_prompt_and_the_chosen_printer_only() {
    assert_eq!(start_body("  A small dragon \n", Some("u1")).unwrap(), json!({"prompt": "A small dragon", "printer": "u1"}));
    assert_eq!(start_body("A small dragon", None).unwrap(), json!({"prompt": "A small dragon"}));
    assert_eq!(start_body("A small dragon", Some("")).unwrap(), json!({"prompt": "A small dragon"}));
    assert_eq!(start_body("   ", None).unwrap_err(), "Describe what you want to make.");
}

/// MUTANT: the limit becomes `>= 800`, or counts bytes (a description in accented letters would be refused at 400).
#[test]
fn eight_hundred_characters_pass_and_eight_hundred_and_one_do_not_counted_in_characters_not_bytes() {
    assert!(start_body(&"x".repeat(800), None).is_ok());
    let e = start_body(&"x".repeat(801), None).unwrap_err();
    assert_eq!(e, "That description is too long (801 characters; Meshy's limit is 800). Shorten it.");
    assert!(start_body(&"\u{e9}".repeat(800), None).is_ok(), "800 two-byte characters are 800 characters");
}

#[test]
fn the_printer_picker_is_offered_only_with_a_choice_and_defaults_to_the_first() {
    let one = form_view(&[("u1".into(), "Snapmaker U1".into())]);
    assert!(!one.show_printer_picker);
    assert_eq!(one.default_printer.as_deref(), Some("u1"));
    let two = form_view(&[("u1".into(), "Snapmaker U1".into()), ("max".into(), "SV08 Max".into())]);
    assert!(two.show_printer_picker);
    assert_eq!((two.default_printer.as_deref(), two.max_chars), (Some("u1"), 800));
    let none = form_view(&[]);
    assert!(!none.show_printer_picker && none.default_printer.is_none());
    assert_eq!(none.title, "Describe what you want to make.");
    assert_eq!(none.examples, ["A chunky robot toy", "A garden gnome with a lantern"]);
}

// ------------------------------------------------------------------------------------------------ a job

/// MUTANT: show the percentage whatever the stage, or clamp wrongly.
#[test]
fn a_running_job_shows_meshys_percentage_only_while_it_is_building_the_shape() {
    let v = job_view(&running(), &[]);
    assert_eq!((v.phase, v.progress, v.elapsed_s), ("running", Some(42), 65));
    assert_eq!(v.title, "Making \u{201C}A small dragon\u{201D}");
    assert!(v.keep_going_note.starts_with("You can close this."));
    let mut queued = running();
    queued["stage"] = json!("queued");
    assert_eq!(job_view(&queued, &[]).progress, None);
    let mut over = running();
    over["progress"] = json!(180);
    assert_eq!(job_view(&over, &[]).progress, Some(100));
    let mut none = running();
    none["progress"] = Value::Null;
    assert_eq!(job_view(&none, &[]).progress, None);
}

/// MUTANT: `verdict` says "Ready to print" for a clean result, or counts `unknown` as a pass.
#[test]
fn a_finished_model_is_in_the_library_with_its_picture_and_never_ready_to_print() {
    let v = job_view(&done(), &lib());
    assert_eq!(v.phase, "done");
    let d = v.done.unwrap();
    assert_eq!(d.title, "It is in your Library");
    assert_eq!(d.body, "\u{201C}A small dragon\u{201D} is saved with your other models. Open it there to adapt it for one of your printers.");
    assert_eq!(d.picture_path.as_deref(), Some("/hub/PrinterPilot/a-small-dragon.stl"));
    assert_eq!((d.library_id.as_deref(), d.model_name.as_str()), (Some("lib-7"), "a-small-dragon.stl"));
    assert_eq!(d.credits.as_deref(), Some("Meshy used 20 credits from your own account."));
    let verdict = d.verdict.unwrap();
    assert_eq!((verdict.headline, verdict.tone), ("Nothing found that would stop it printing", "good"));
    assert!(!verdict.headline.to_lowercase().contains("ready"));
    assert_eq!(verdict.measured.as_deref(), Some("40 x 32.5 x 60 mm, 20000 triangles"));
    assert_eq!(verdict.bed_note.as_deref(), Some("No printer was named, so I do not know the bed size."));
    assert_eq!((verdict.checks[0].label, verdict.checks[0].tone), ("Fine", "good"));
    assert_eq!((verdict.checks[1].label, verdict.checks[1].tone), ("Not measured", "neutral"));
}

#[test]
fn a_finished_model_not_found_in_the_library_list_still_says_it_is_there_without_a_picture() {
    let d = job_view(&done(), &[]).done.unwrap();
    assert_eq!(d.picture_path, None);
    assert_eq!(d.model_name, "A small dragon");
    assert_eq!(d.library_id.as_deref(), Some("lib-7"));
}

/// MUTANT: `verdict` keys on the hub's `ready` flag. The hub says `ready: false` both for "will not print" and for "could not
/// tell", so "needs work" would be said about a model that merely had no bed to fit.
#[test]
fn the_verdict_follows_the_checks_not_the_ready_flag() {
    let blocked = verdict(&json!({"ready": false, "summary": "s", "checks": [{"status": "fail", "check": "base", "sentence": "x"}, {"status": "pass", "check": "one_piece", "sentence": "y"}]}));
    assert_eq!((blocked.headline, blocked.tone), ("Needs work before it will print", "bad"));
    assert_eq!(blocked.checks[0].label, "Will not print");
    let unreadable = verdict(&json!({"ready": false, "summary": "I could not check whether this will print.", "checks": [], "measured": null}));
    assert_eq!((unreadable.headline, unreadable.tone), ("I could not check this one", "neutral"));
    assert_eq!(unreadable.measured, None);
    let warn = verdict(&json!({"ready": false, "summary": "s", "checks": [{"status": "warn", "check": "scale", "sentence": "tiny"}]}));
    assert_eq!((warn.headline, warn.checks[0].label, warn.checks[0].tone), ("Nothing found that would stop it printing", "Look at this", "warning"));
}

/// MUTANT: drop the quotes round Meshy's words, or show `Meshy said` with nothing after it.
#[test]
fn a_failed_job_shows_the_hubs_reason_and_fix_and_meshys_words_in_quotes() {
    let j = json!({"id": "mj-2", "state": "failed", "stage": "failed", "message": "Meshy could not make this model.", "prompt": "x", "elapsed_s": 12,
                   "error": {"reason": "Meshy could not make this model.", "fix": "Change the description and try again.", "meshy_said": "Prompt rejected"}});
    let f = job_view(&j, &[]).failed.unwrap();
    assert_eq!((f.title, f.reason.as_str(), f.fix.as_str()), ("It was not made", "Meshy could not make this model.", "Change the description and try again."));
    assert_eq!(f.meshy_said, "Meshy said: \u{201C}Prompt rejected\u{201D}");
    assert_eq!(f.again_label, "Change the description");
    let mut quiet = j.clone();
    quiet["error"]["meshy_said"] = json!("");
    assert_eq!(job_view(&quiet, &[]).failed.unwrap().meshy_said, "");
    let mut bare = j.clone();
    bare["error"] = Value::Null;
    assert_eq!(job_view(&bare, &[]).failed.unwrap().reason, "Meshy could not make this model.", "falls back to the job's message");
}

#[test]
fn only_a_running_job_is_picked_up_on_opening() {
    let jobs = json!({"jobs": [{"id": "a", "state": "done"}, {"id": "b", "state": "running"}, {"id": "c", "state": "running"}]});
    assert_eq!(running_job(&jobs).unwrap()["id"], "b");
    assert!(running_job(&json!({"jobs": [{"id": "a", "state": "failed"}]})).is_none());
    assert!(running_job(&json!({})).is_none());
}

// ------------------------------------------------------------------------------------------------ asking again

/// MUTANT: `PATIENCE` off by one, or `misses` not reset by an answer.
#[test]
fn eight_failed_asks_in_a_row_are_lost_touch_and_one_answer_starts_the_count_again() {
    // The phone's patience, written as the number so changing the constant cannot move the test with it.
    assert_eq!((PATIENCE, POLL_MS, MAX_ASKS), (8, 3000, 900));
    let mut misses = 0;
    let mut asks = 0;
    for n in 1..8 {
        let p = after_ask("A small dragon", misses, asks, Asked::NoAnswer, &[]);
        assert_eq!((p.trouble, p.lost.is_none(), p.again_in_ms), (Some(TROUBLE), true, Some(POLL_MS)), "ask {n}");
        misses = p.misses;
        asks = p.asks;
    }
    let reset = after_ask("A small dragon", misses, asks, Asked::Hub(running()), &[]);
    assert_eq!((reset.misses, reset.trouble), (0, None));
    let last = after_ask("A small dragon", 7, asks, Asked::NoAnswer, &[]);
    let lost = last.lost.expect("lost touch at the eighth miss");
    assert_eq!(lost.title, "Lost touch with your Mac");
    assert!(lost.message.contains("\u{201C}A small dragon\u{201D} is still being made on your Mac"));
    assert_eq!(last.again_in_ms, None);
}

/// MUTANT: remove the `MAX_ASKS` ceiling.
#[test]
fn asking_is_bounded_even_when_the_hub_keeps_saying_running() {
    let ok = after_ask("x", 0, MAX_ASKS - 2, Asked::Hub(running()), &[]);
    assert_eq!(ok.again_in_ms, Some(POLL_MS));
    let end = after_ask("x", 0, MAX_ASKS - 1, Asked::Hub(running()), &[]);
    assert_eq!(end.again_in_ms, None);
    assert_eq!(end.lost.unwrap().title, "Still being made");
    assert!(end.job.is_some(), "what the hub last said stays on screen");
}

/// MUTANT: keep asking after the job is done or failed.
#[test]
fn a_finished_or_failed_job_stops_the_asking_and_a_job_the_hub_forgot_is_not_made() {
    assert_eq!(after_ask("x", 0, 3, Asked::Hub(done()), &lib()).again_in_ms, None);
    let gone = after_ask("x", 0, 3, Asked::Missing(Failure { status: 404, reason: "No such Meshy job.".into(), fix: "It may be older than the hub keeps.".into(), ..Default::default() }), &[]);
    assert_eq!(gone.again_in_ms, None);
    let v = gone.job.unwrap();
    assert_eq!(v.phase, "failed");
    assert_eq!(v.failed.unwrap().reason, "No such Meshy job.");
}

/// The webview is handed these and nothing else: no field of any of them can hold a key.
#[test]
fn nothing_the_webview_receives_has_a_key_field() {
    let all = [
        serde_json::to_string(&form_view(&[])).unwrap(),
        serde_json::to_string(&job_view(&done(), &lib())).unwrap(),
        serde_json::to_string(&after_ask("x", 0, 0, Asked::NoAnswer, &[])).unwrap(),
    ];
    for s in all {
        assert!(!s.contains("\"key\""), "{s}");
    }
}
