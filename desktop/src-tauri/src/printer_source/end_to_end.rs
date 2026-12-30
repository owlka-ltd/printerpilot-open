// "Macros and settings", end to end through the real command bodies, a real (fake) hub and the real client. Included from
// `lib.rs`'s test module so it can use its fixtures (`paired_state`, `World`, `world_with`).
//
// THE CLAIM: only GETs and the one fetch POST ever reach the hub, none of them a printer command, and the secrets flag is a
// query parameter that exists only when the person switched it on.

fn src_handler() -> relay::fake::Handler {
    Arc::new(move |method, path, q, body| {
        let secrets = q["include_secrets"] == "1";
        match (method, path) {
            ("GET", "/v1/printers/sv08/config/macros") => (
                200,
                serde_json::json!({
                    "macros": [
                        {"name": "resume", "description": "Resume the print", "gcode": "RESUME_BASE\nG28 Z",
                         "variables": {"state": "idle", "api_key": if secrets { "s3cret" } else { "[hidden]" }}, "renamed_from": "RESUME_BASE"},
                        {"name": "notify", "description": null, "gcode": "M117 hi", "variables": {}, "renamed_from": null}],
                    "count": 2,
                    "hidden": if secrets { serde_json::json!([]) } else { serde_json::json!([{"option": "api_key", "where": "in macro resume"}]) },
                    "note": if secrets { serde_json::Value::Null } else { serde_json::json!("1 value is hidden: api_key in macro resume.") }}),
            ),
            ("GET", "/v1/printers/a1/config/macros") => {
                (404, serde_json::json!({"reason": "This printer does not have macros.", "fix": ""}))
            }
            ("GET", "/v1/printers/sv08/config") => (
                200,
                serde_json::json!({"files": [
                    {"path": "printer.cfg", "size": 10, "readable": true, "why_not": null},
                    {"path": "gcode_profile.json", "size": 10, "readable": false, "why_not": "Only printer configuration files (.cfg, .conf) can be read here."}],
                    "count": 2}),
            ),
            ("GET", "/v1/printers/sv08/config/file") => {
                assert_eq!(q["path"], "printer.cfg");
                (
                    200,
                    serde_json::json!({"path": "printer.cfg", "text": if secrets { "api_key: s3cret" } else { "api_key: [hidden]" },
                                       "hidden": [], "note": if secrets { serde_json::Value::Null } else { serde_json::json!("1 value is hidden: api_key.") }}),
                )
            }
            ("GET", "/v1/printers/sv08/source") => (
                200,
                serde_json::json!({"repos": [{"id": "sovol-klipper", "name": "Sovol3d/SV08", "url": "https://github.com/x", "license": "GPL-3.0", "what": "Sovol's Klipper"}],
                                   "downloaded": [{"repo": "sovol-klipper", "revision": "0123456789abcdef", "path": "klippy/extras/purifier.py"}],
                                   "note": "Nothing is downloaded until you ask for a file."}),
            ),
            ("POST", "/v1/ask/why") => {
                // The real hub reads the values itself when told to; this one answers, and a question containing "boom" is refused.
                if body["question"].as_str().unwrap_or("").contains("boom") {
                    (422, serde_json::json!({"reason": "No AI is set up on this hub.", "fix": "Sign in to Claude on the Mac running the hub."}))
                } else {
                    (200, serde_json::json!({"answered": true, "answer": "It homes Z first because the resume macro calls G28 Z.",
                                             "facts": {"facts": [{"label": "macro resume", "value": "G28 Z"}]}}))
                }
            }
            ("POST", "/v1/printers/sv08/source/fetch") => {
                let _ = body; // what was sent is asserted from the hub's log, where a wrong body cannot hide behind a panic here
                (
                    200,
                    serde_json::json!({"repo": "sovol-klipper", "repository": "Sovol3d/SV08", "revision": "0123456789abcdef", "path": "klippy/extras/purifier.py",
                                       "text": "# purifier", "license": "GPL-3.0", "url": "https://github.com/x/blob/0123/klippy", "downloaded_now": true}),
                )
            }
            ("GET", "/v1/printers/sv08/source/file") => {
                assert_eq!((q["repo"].as_str(), q["path"].as_str()), (Some("sovol-klipper"), Some("klippy/extras/purifier.py")));
                (
                    200,
                    serde_json::json!({"repo": "sovol-klipper", "repository": "Sovol3d/SV08", "revision": "0123456789abcdef", "path": "klippy/extras/purifier.py",
                                       "text": "# purifier", "license": "GPL-3.0", "url": "u", "downloaded_now": false}),
                )
            }
            _ => (404, serde_json::json!({"reason": "no such route", "fix": ""})),
        }
    })
}

async fn src_world(name: &str) -> (World, AppState) {
    let w = world_with(name, src_handler()).await;
    let state = paired_state(&w, "http://127.0.0.1:1").await;
    (w, state)
}

fn src_ran(w: &World) -> Vec<(String, String, serde_json::Value)> {
    w.hub.log.lock().unwrap().ran.iter().map(|(_, m, p, q, _)| (m.clone(), p.clone(), q.clone())).collect()
}

/// MUTANT: a write route, a printer command route or a G-code call added to any of these commands; or the screen skips a read.
#[tokio::test]
async fn the_screen_makes_only_reads_and_the_one_fetch_is_the_only_post() {
    let (w, state) = src_world("psrc-readonly").await;
    let s = printer_source_in(&state, "sv08", "SV08 Max", false, false).await.unwrap();
    assert_eq!(s.macros.as_ref().unwrap().heading, "Macros on SV08 Max (2)");
    assert_eq!(s.files.as_ref().unwrap().paths, ["printer.cfg"], "the unreadable JSON is not listed");
    assert_eq!(s.vendor.as_ref().unwrap().repo_id, "sovol-klipper");
    let f = printer_config_file_in(&state, "sv08", "printer.cfg", false).await.unwrap();
    assert_eq!(f.text.as_deref(), Some("api_key: [hidden]"));
    let got = printer_source_fetch_in(&state, "sv08", "sovol-klipper", "  klippy/extras/purifier.py ").await.unwrap();
    assert_eq!(got.file.fetched_line, "Downloaded just now.");
    let read = printer_source_file_in(&state, "sv08", "sovol-klipper", "klippy/extras/purifier.py").await.unwrap();
    assert_eq!((read.cite.as_str(), read.fetched_line.as_str()), ("Sovol3d/SV08 at 0123456", "Downloaded earlier."));

    let seen: Vec<(String, String)> = src_ran(&w).into_iter().map(|(m, p, _)| (m, p)).collect();
    assert_eq!(
        seen,
        [
            ("GET", "/v1/printers/sv08/config/macros"),
            ("GET", "/v1/printers/sv08/config"),
            ("GET", "/v1/printers/sv08/source"),
            ("GET", "/v1/printers/sv08/config/file"),
            ("POST", "/v1/printers/sv08/source/fetch"),
            ("GET", "/v1/printers/sv08/source"),
            ("GET", "/v1/printers/sv08/source/file"),
        ]
        .map(|(a, b)| (a.to_string(), b.to_string())),
    );
    let bodies: Vec<serde_json::Value> = w.hub.log.lock().unwrap().ran.iter().filter(|r| r.1 == "POST").map(|r| r.4.clone()).collect();
    assert_eq!(bodies, [serde_json::json!({"repo": "sovol-klipper", "path": "klippy/extras/purifier.py"})], "one repo, one trimmed path");
    let posts = seen.iter().filter(|(m, _)| m != "GET").count();
    assert_eq!(posts, 1, "the fetch is the only write");
    assert!(seen.iter().all(|(_, p)| !p.contains("/commands")), "no printer command route was touched");
}

/// MUTANT: `include_secrets=1` sent when the switch is off, or not sent when it is on.
#[tokio::test]
async fn secrets_are_asked_for_only_when_the_person_switched_them_on() {
    let (w, state) = src_world("psrc-secrets").await;
    let hidden = printer_source_in(&state, "sv08", "SV08 Max", false, true).await.unwrap();
    assert!(hidden.macros.as_ref().unwrap().note.is_some(), "the hub's note about what it hid is passed on");
    assert!(!hidden.secrets.share, "the assistant is not let see what is hidden, even if the share switch was left on");
    let shown = printer_source_in(&state, "sv08", "SV08 Max", true, true).await.unwrap();
    assert_eq!(shown.macros.as_ref().unwrap().rows[0].variables, ["api_key: s3cret", "state: idle"]);
    assert!(shown.secrets.share_offered && shown.secrets.share, "both switches on: the assistant switch is offered and on");
    let file = printer_config_file_in(&state, "sv08", "printer.cfg", true).await.unwrap();
    assert_eq!(file.text.as_deref(), Some("api_key: s3cret"));

    let ran = src_ran(&w);
    let flags: Vec<(String, bool)> = ran
        .iter()
        .filter(|(_, p, _)| p.ends_with("/config/macros") || p.ends_with("/config/file"))
        .map(|(_, p, q)| (p.clone(), q.get("include_secrets").is_some()))
        .collect();
    assert_eq!(
        flags,
        [("/v1/printers/sv08/config/macros", false), ("/v1/printers/sv08/config/macros", true), ("/v1/printers/sv08/config/file", true)]
            .map(|(p, b)| (p.to_string(), b))
    );
}

/// MUTANT: a 404 from the macros route shown as an error, or the files/source reads still made for it.
#[tokio::test]
async fn a_printer_without_macros_is_told_so_plainly() {
    let (_w, state) = src_world("psrc-404").await;
    let s = printer_source_in(&state, "a1", "Bambu A1", false, false).await.unwrap();
    let none = s.none.expect("a message, not a screen");
    assert_eq!((none.title.as_str(), none.message.as_str()), ("This printer can't show that", "Bambu A1 has no macros the hub can read."));
    assert!(s.macros.is_none() && s.files.is_none() && s.vendor.is_none());
}

/// MUTANT: an empty path reaches the hub.
#[tokio::test]
async fn an_empty_file_name_sends_nothing() {
    let (w, state) = src_world("psrc-empty").await;
    assert!(printer_source_fetch_in(&state, "sv08", "sovol-klipper", "   ").await.is_err());
    assert!(src_ran(&w).is_empty());
}


fn ask_bodies(w: &World) -> Vec<serde_json::Value> {
    w.hub.log.lock().unwrap().ran.iter().filter(|r| r.2 == "/v1/ask/why").map(|r| r.4.clone()).collect()
}

/// MUTANT: `include_secrets` true when only one switch is on; not false again after the parent is switched off; the downloaded
/// files not named; a value from the printer's configuration in the body.
#[tokio::test]
async fn the_question_carries_the_flag_only_while_both_switches_are_on_and_never_a_value() {
    let (w, state) = src_world("psrc-ask").await;
    // Both on.
    let a = printer_ask_why_in(&state, "sv08", " Why did it home Z? ", true, true).await.unwrap();
    assert_eq!(a.answer, "It homes Z first because the resume macro calls G28 Z.");
    assert_eq!(a.facts, ["macro resume: G28 Z"]);
    // The parent switched off AFTER the share was on: the screen reports share off, and the next ask sends false.
    printer_ask_why_in(&state, "sv08", "Why?", false, true).await.unwrap();
    printer_ask_why_in(&state, "sv08", "Why?", true, false).await.unwrap();
    printer_ask_why_in(&state, "sv08", "Why?", false, false).await.unwrap();
    let flags: Vec<bool> = ask_bodies(&w).iter().map(|b| b["subject"]["include_secrets"].as_bool().unwrap()).collect();
    assert_eq!(flags, [true, false, false, false]);
    let first = &ask_bodies(&w)[0];
    assert_eq!(
        *first,
        serde_json::json!({"question": "Why did it home Z?",
                           "subject": {"kind": "printer", "printer": "sv08", "include_secrets": true,
                                       "source": [{"repo": "sovol-klipper", "path": "klippy/extras/purifier.py"}]}})
    );
    // No value, anywhere in any body the desktop built, and the secret was never even read to build one.
    for b in ask_bodies(&w) {
        assert!(!b.to_string().contains("s3cret"), "a secret value is in a request body");
    }
    assert!(
        src_ran(&w).iter().all(|(_, p, q)| !(p.ends_with("/config/macros") && q.get("include_secrets").is_some())),
        "asking must not read the values on the desktop's side"
    );
}

/// MUTANT: the hub's refusal replaced by a generic sentence, or swallowed.
#[tokio::test]
async fn the_hubs_refusal_to_a_question_is_shown_in_its_words() {
    let (_w, state) = src_world("psrc-ask-refused").await;
    let e = printer_ask_why_in(&state, "sv08", "boom", true, true).await.unwrap_err();
    assert!(e.contains("No AI is set up on this hub."), "{e}");
    assert!(printer_ask_why_in(&state, "sv08", "   ", true, true).await.is_err(), "an empty question sends nothing");
}

/// MUTANT: the card missing above the macros, or offered for a printer with none.
#[tokio::test]
async fn the_question_card_is_offered_above_macros_and_only_there() {
    let (_w, state) = src_world("psrc-ask-card").await;
    let s = printer_source_in(&state, "sv08", "SV08 Max", false, false).await.unwrap();
    let c = s.ask.expect("the card");
    assert_eq!(c.title, "Ask why it did something");
    assert_eq!(c.suggestions, ["Why did it home Z when I resumed?", "What does my pause macro do?"]);
    assert!(printer_source_in(&state, "a1", "Bambu A1", false, false).await.unwrap().ask.is_none());
}
