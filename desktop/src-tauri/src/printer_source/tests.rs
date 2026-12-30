use super::*;

fn macros_wire() -> Value {
    json!({"macros": [
        {"name": "resume", "description": "Resume the print", "gcode": "RESUME_BASE\nG28 Z", "variables": {"state": "idle", "a": "1"}, "renamed_from": "RESUME_BASE"},
        {"name": "quiet", "description": null, "gcode": "", "variables": {}, "renamed_from": "BASE_QUIET"},
        {"name": "plain", "description": "", "gcode": "M117", "variables": {}, "renamed_from": null}],
        "count": 3, "hidden": [{"option": "api_key", "where": "in macro resume"}], "note": "1 value is hidden: api_key in macro resume."})
}

// ------------------------------------------------------------------------------------------------ requests

/// MUTANT: `include_secrets=1` sent when off, or `=0` sent instead of nothing.
#[test]
fn the_secrets_parameter_exists_only_when_asked_for() {
    assert_eq!(macros_path(false), "config/macros");
    assert_eq!(macros_path(true), "config/macros?include_secrets=1");
    assert_eq!(file_path("printer.cfg", false), "config/file?path=printer.cfg");
    assert_eq!(file_path("printer.cfg", true), "config/file?path=printer.cfg&include_secrets=1");
}

#[test]
fn a_path_is_one_query_value() {
    assert_eq!(file_path("a b/c&d.cfg", false), "config/file?path=a%20b%2Fc%26d.cfg");
    assert_eq!(source_file_path("r", "klippy/x y.py"), "source/file?repo=r&path=klippy%2Fx%20y.py");
}

#[test]
fn the_fetch_body_is_the_repo_and_one_trimmed_path_and_nothing_else() {
    assert_eq!(fetch_body(" snap ", "  klippy/extras/purifier.py\n").unwrap(), json!({"repo": "snap", "path": "klippy/extras/purifier.py"}));
    assert!(fetch_body("snap", "  ").is_err());
    assert!(fetch_body("", "a.py").is_err());
}

// ------------------------------------------------------------------------------------------------ the two switches

/// MUTANT: `share` not forced off with `show`; or the switch not offered while `show` is on.
#[test]
fn the_assistant_switch_cannot_be_on_while_the_display_switch_is_off() {
    let s = secrets(false, true);
    assert!(!s.share && !s.share_offered);
    let s = secrets(true, false);
    assert!(s.share_offered && !s.share && s.share_note == "Off: your questions are answered with the values still hidden.");
    let s = secrets(true, true);
    assert!(s.share_offered && s.share);
}

/// MUTANT: the warning reworded, or the flag true when either switch is off.
#[test]
fn the_cloud_warning_is_the_phones_and_the_flag_needs_both_switches() {
    assert_eq!(
        secrets(true, true).share_note,
        "The assistant will be sent these values with your next question, and it runs in the cloud."
    );
    for (show, share, want) in [(false, false, false), (false, true, false), (true, false, false), (true, true, true)] {
        assert_eq!(include_secrets(show, share), want, "show={show} share={share}");
    }
}

/// MUTANT: the body carries anything but the flag; the subject is not the phone's.
#[test]
fn the_ask_body_is_the_phones_subject_and_carries_a_flag_never_a_value() {
    let refs = downloaded_refs(&json!({"downloaded": [
        {"repo": "sovol-klipper", "revision": "abc", "path": "a.py"},
        {"repo": "sovol-klipper", "revision": "def", "path": "a.py"},
        {"repo": "sovol-klipper", "revision": "abc", "path": "b.py"}]}));
    assert_eq!(refs, [json!({"repo": "sovol-klipper", "path": "a.py"}), json!({"repo": "sovol-klipper", "path": "b.py"})]);
    assert_eq!(
        ask_body("  why? ", "sv08", true, refs.clone()),
        json!({"question": "why?", "subject": {"kind": "printer", "printer": "sv08", "include_secrets": true, "source": refs}})
    );
    assert_eq!(ask_body("why?", "sv08", false, vec![])["subject"]["include_secrets"], json!(false));
}

/// MUTANT: a print or log macro added where the values travel. The values are on the hub's side; this app must say nothing of them.
#[test]
fn nothing_that_handles_the_values_prints_or_logs() {
    for (name, src) in [("printer_source.rs", include_str!("../printer_source.rs")), ("hub.rs", include_str!("../hub.rs"))] {
        for bad in ["println!", "eprintln!", "dbg!(", "log::", "tracing::"] {
            assert!(!src.lines().any(|l| !l.trim_start().starts_with("//") && l.contains(bad)), "{name} contains {bad}");
        }
    }
}

#[test]
fn the_display_switch_says_it_shows_and_the_assistant_does_not_see() {
    let s = secrets(false, false);
    assert_eq!(s.show_label, "Show passwords and keys too");
    assert_eq!(s.show_note, "This only shows them on this screen. The assistant does not see them.");
    assert_eq!(s.share_label, "Let the assistant see them too");
}

// ------------------------------------------------------------------------------------------------ the views

#[test]
fn the_macros_card_is_the_phones() {
    let c = macros_card("SV08 Max", &macros_wire());
    assert_eq!(c.heading, "Macros on SV08 Max (3)");
    assert_eq!(c.note.as_deref(), Some("1 value is hidden: api_key in macro resume."), "the hub's note, whole");
    let r = &c.rows[0];
    assert_eq!(r.subtitle.as_deref(), Some("Resume the print"));
    assert_eq!(r.variables, ["a: 1", "state: idle"], "sorted by name");
    assert_eq!(
        r.renamed_note.as_deref(),
        Some("This macro runs instead of Klipper's RESUME_BASE. It only does what RESUME_BASE does if its text below calls RESUME_BASE.")
    );
    assert_eq!(c.rows[1].subtitle.as_deref(), Some("Replaces Klipper's BASE_QUIET"), "no description: say what it replaces");
    assert_eq!(c.rows[2].subtitle, None, "an empty description is nothing, not an empty line");
}

#[test]
fn only_readable_files_are_listed_and_none_means_no_card() {
    let w = json!({"files": [{"path": "printer.cfg", "readable": true}, {"path": "x.json", "readable": false, "why_not": "no"}], "count": 2});
    assert_eq!(files_card(&w).unwrap().paths, ["printer.cfg"]);
    assert!(files_card(&json!({"files": [{"path": "x.json", "readable": false}]})).is_none());
    assert!(files_card(&json!({})).is_none());
}

#[test]
fn the_firmware_card_names_the_repository_and_says_nothing_is_downloaded_unasked() {
    let w = json!({"repos": [{"id": "a", "name": "o/a", "url": "u", "license": "GPL-3.0", "what": "The motion code"},
                             {"id": "b", "name": "o/b", "url": "u", "license": "MIT", "what": "More"}],
                   "downloaded": [{"repo": "a", "revision": "0123456789abcdef", "path": "klippy/x.py"}]});
    let v = vendor_card(&w).unwrap();
    assert_eq!(v.repos[0].line, "The motion code (GPL-3.0)");
    assert_eq!((v.repo_id.as_str(), v.button.as_str()), ("a", "Download this file from o/a"));
    assert_eq!(v.downloaded[0].line, "Downloaded: klippy/x.py at 0123456");
    assert!(v.intro.starts_with("This is open source. Nothing is downloaded unless you ask for a file."));
    let one = json!({"repos": [{"id": "a", "name": "o/a", "license": "x", "what": "y"}], "downloaded": []});
    assert_eq!(vendor_card(&one).unwrap().button, "Download this file");
    assert!(vendor_card(&json!({"repos": [], "downloaded": [], "note": "There is no open-source firmware PrinterPilot knows of for this printer."})).is_none());
}

#[test]
fn a_404_on_the_macros_is_this_printer_does_not_have_it_not_an_error() {
    let s = screen("A1", Ok((404, json!({"reason": "nope"}))), None, None, false, false);
    assert_eq!(s.none.unwrap().message, "A1 has no macros the hub can read.");
    assert!(s.macros.is_none());
}

#[test]
fn another_refusal_is_the_hubs_own_sentence() {
    let s = screen("A1", Ok((502, json!({"reason": "The filter failed.", "fix": "Try again."}))), None, None, false, false);
    assert_eq!(s.none.unwrap().message, "The filter failed. Try again.");
    let s = screen("A1", Err("The hub is not answering.".to_string()), None, None, false, false);
    assert_eq!(s.none.unwrap().message, "The hub is not answering.");
}

#[test]
fn files_and_firmware_failing_cost_only_their_own_cards() {
    let s = screen("SV08", Ok((200, macros_wire())), Some((502, json!({"reason": "x"}))), Some((404, json!({}))), false, false);
    assert!(s.macros.is_some() && s.files.is_none() && s.vendor.is_none() && s.none.is_none());
}

#[test]
fn a_config_file_404_is_this_printer_does_not_have_it() {
    let v = config_file_view("nope.cfg", 404, &json!({"reason": "r"}));
    assert_eq!(v.problem.as_deref(), Some("This printer does not have that file."));
    assert!(v.text.is_none());
    let v = config_file_view("a.cfg", 422, &json!({"reason": "Say which file to read.", "fix": "Pick a file from the list."}));
    assert_eq!(v.problem.as_deref(), Some("Say which file to read. Pick a file from the list."));
    let v = config_file_view("a.cfg", 200, &json!({"path": "a.cfg", "text": "x: 1", "note": "1 value is hidden: api_key."}));
    assert_eq!((v.text.as_deref(), v.note.as_deref(), v.problem), (Some("x: 1"), Some("1 value is hidden: api_key."), None));
}

#[test]
fn a_downloaded_file_is_cited_by_repository_path_and_revision() {
    let b = json!({"repo": "a", "repository": "o/a", "revision": "0123456789abcdef", "path": "p.py", "text": "t", "license": "GPL-3.0", "url": "u", "downloaded_now": true});
    let v = source_file_view(200, &b).unwrap();
    assert_eq!((v.cite.as_str(), v.licence.as_str(), v.fetched_line.as_str()), ("o/a at 0123456", "GPL-3.0", "Downloaded just now."));
    assert_eq!(source_file_view(404, &json!({"reason": "That file has not been downloaded."})).unwrap_err(), "That file has not been downloaded.");
    assert_eq!(source_file_view(422, &json!({"reason": "Too large.", "fix": "Ask for a smaller file."})).unwrap_err(), "Too large. Ask for a smaller file.");
}
