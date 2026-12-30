//! What a person would SEE under "Fix loose pieces", asserted on the hub's own wire (made by the hub's own fuse service in
//! `scripts/make-fuse-fixture.py`).

use super::*;

const WIRE: &str = include_str!("../../tests/fixtures/fuse_wire.json");

fn wire() -> Value {
    serde_json::from_str(WIRE).unwrap()
}

fn insp(key: &str, path: &str) -> FuseInspectView {
    inspect_view(&wire()[key], path).unwrap_or_else(|e| panic!("{key}: {e}"))
}

fn app(key: &str) -> FuseApplyView {
    apply_view(&wire()[key]).unwrap_or_else(|e| panic!("{key}: {e}"))
}

fn hub_lines(key: &str) -> Vec<String> {
    wire()[key]["lines"].as_array().unwrap().iter().map(|l| l.as_str().unwrap().to_string()).collect()
}

// ---------------------------------------------------------------- requests

#[test]
fn the_requests_carry_the_path_and_nothing_else() {
    assert_eq!(inspect_body("/Users/t/PrinterPilot/Toy.3mf").unwrap(), json!({"path": "/Users/t/PrinterPilot/Toy.3mf"}));
    assert_eq!(apply_body("/Users/t/PrinterPilot/Toy.3mf").unwrap(), json!({"path": "/Users/t/PrinterPilot/Toy.3mf"}));
    // Windows paths go through as typed: JSON escapes the backslashes, the app does not rewrite them.
    assert_eq!(apply_body(r"C:\Users\t\PrinterPilot\Toy.3MF").unwrap()["path"], r"C:\Users\t\PrinterPilot\Toy.3MF");
    assert!(apply_body("/x/Toy.3mf").unwrap().get("slice").is_none(), "no slice body: choosing presets is not this screen's call");
}

#[test]
fn an_stl_can_be_inspected_but_no_apply_request_exists_for_it() {
    assert_eq!(inspect_body("/x/Toy.stl").unwrap(), json!({"path": "/x/Toy.stl"}));
    assert_eq!(apply_body("/x/Toy.stl").unwrap_err(), STL_CANNOT_FUSE);
    assert_eq!(apply_body("/x/TOY.STL").unwrap_err(), STL_CANNOT_FUSE);
}

#[test]
fn a_model_with_no_file_is_a_sentence_not_a_request() {
    assert_eq!(inspect_body("").unwrap_err(), NO_FILE);
    assert_eq!(apply_body("  ").unwrap_err(), NO_FILE);
}

// ---------------------------------------------------------------- the inspection

#[test]
fn a_3mf_that_needs_it_shows_the_hubs_words_and_offers_the_fuse() {
    let w = wire();
    let v = insp("inspect_needed", "/x/toy.3mf");
    assert!(v.needed && v.can_apply && v.apply_note.is_none());
    assert_eq!(v.headline, w["inspect_needed"]["headline"].as_str().unwrap(), "the hub's headline, verbatim");
    assert_eq!(v.offer.as_deref(), w["inspect_needed"]["offer"].as_str());
    let hub: Vec<&str> = w["inspect_needed"]["details"].as_array().unwrap().iter().map(|d| d.as_str().unwrap()).collect();
    assert!(!hub.is_empty());
    assert_eq!(v.details, hub, "details verbatim and in order");
    assert!(v.details[0].contains("6 pieces") && v.details[0].contains("Nothing joins them."), "{:?}", v.details);
}

#[test]
fn an_stl_that_needs_it_is_told_why_there_is_no_button() {
    let v = insp("inspect_needed", "/x/toy.stl");
    assert!(v.needed && !v.can_apply);
    assert_eq!(v.apply_note.as_deref(), Some(STL_CANNOT_FUSE));
    assert!(v.offer.is_none(), "an offer the app cannot act on is not shown");
    assert_eq!(v.headline, wire()["inspect_needed"]["headline"].as_str().unwrap(), "the finding itself is still the hub's");
}

#[test]
fn a_model_that_needs_nothing_says_so_and_offers_nothing() {
    let v = insp("inspect_not_needed", "/x/small.3mf");
    assert!(!v.needed && !v.can_apply && v.offer.is_none() && v.apply_note.is_none() && v.measured_all);
    assert!(v.headline.contains("nothing to fuse"));
}

#[test]
fn a_model_the_hub_could_not_fully_measure_is_not_called_fine() {
    let raw = json!({"ok": true, "needed": false, "measured_all": false,
        "headline": "I could not check every part of this model, so I cannot say whether it needs this.",
        "details": ["One part: it has no volume."]});
    let v = inspect_view(&raw, "/x/a.3mf").unwrap();
    assert!(!v.needed && !v.measured_all && !v.can_apply);
    assert_eq!(v.details, vec!["One part: it has no volume."]);
    // and an answer that does not say, is not read as "measured everything"
    let mut r2 = raw.clone();
    r2.as_object_mut().unwrap().remove("measured_all");
    assert!(!inspect_view(&r2, "/x/a.3mf").unwrap().measured_all);
}

#[test]
fn a_file_the_hub_cannot_read_is_its_sentence_not_a_view() {
    let w = wire();
    let e = inspect_view(&w["inspect_unreadable"], "/x/bad.3mf").unwrap_err();
    assert_eq!(e, w["inspect_unreadable"]["reason"].as_str().unwrap());
    // reason THEN fix when the hub gave both
    let e = inspect_view(&json!({"ok": false, "reason": "R.", "fix": "F."}), "/x/a.3mf").unwrap_err();
    assert_eq!(e, "R. F.");
}

#[test]
fn an_answer_that_cannot_be_read_is_said_not_drawn_as_fine() {
    for raw in [json!(null), json!([]), json!({}), json!({"headline": "x"}), json!({"needed": true}), json!({"headline": "  ", "needed": false})] {
        let e = inspect_view(&raw, "/x/a.3mf").unwrap_err();
        assert!(e.starts_with("The hub's answer about loose pieces could not be read"), "{raw}: {e}");
    }
}

// ---------------------------------------------------------------- what was done

#[test]
fn an_unchecked_fuse_is_titled_not_checked_and_never_as_success() {
    let v = app("apply_unchecked");
    assert!(v.changed && !v.verified);
    assert_eq!(v.title, UNCHECKED_TITLE);
    assert_eq!(v.tone, "warn");
    assert_eq!(v.lines, hub_lines("apply_unchecked"), "the hub's lines, verbatim and in order");
    assert!(v.lines.iter().any(|l| l.contains("I did not slice it to check, so I cannot say yet that it fixed the problem.")));
    assert!(v.file.as_deref().unwrap().ends_with("toy-fused.3mf"));
    assert_eq!(v.original_note, ORIGINAL_UNTOUCHED);
    for banned in ["fixed", "success", "worked", "done"] {
        assert!(!v.title.to_lowercase().contains(banned), "{}", v.title);
    }
}

#[test]
fn only_a_check_that_shows_fewer_loose_patches_is_called_checked() {
    let v = app("apply_verified");
    assert!(v.verified && v.tone == "good" && v.title == CHECKED_TITLE);
    assert!(v.lines.iter().any(|l| l.contains("10 separate patches") && l.contains("1 patch")), "{:?}", v.lines);
}

#[test]
fn a_check_with_no_improvement_is_not_called_checked() {
    let v = app("apply_no_improvement");
    assert!(!v.verified && v.tone == "warn" && v.title == NOT_BETTER_TITLE);
    assert!(v.lines.iter().any(|l| l.contains("did not improve")), "the hub's own warning is kept: {:?}", v.lines);
}

#[test]
fn a_check_that_could_not_run_is_not_checked_and_keeps_the_hubs_reason() {
    let v = app("apply_slice_failed");
    assert!(v.changed && !v.verified && v.title == UNCHECKED_TITLE);
    assert!(v.lines.iter().any(|l| l.contains("could not slice it to check (the slicer refused the file)")));
}

#[test]
fn verified_true_without_counts_is_not_enough_to_say_checked() {
    let mut raw = wire()["apply_verified"].clone();
    raw.as_object_mut().unwrap().remove("measured");
    let v = apply_view(&raw).unwrap();
    assert!(!v.verified && v.title == NOTHING_TO_COMPARE_TITLE, "the iPhone's words for the same answer");
    // and verified:false with good-looking counts is not checked either
    let mut raw = wire()["apply_verified"].clone();
    raw["verified"] = json!(false);
    assert_eq!(apply_view(&raw).unwrap().title, UNCHECKED_TITLE);
}

#[test]
fn nothing_needed_means_nothing_was_changed_and_no_file() {
    let v = app("apply_nothing_needed");
    assert!(!v.changed && v.file.is_none() && v.title == NOTHING_TITLE && v.tone == "plain");
    assert!(v.lines.contains(&"I changed nothing.".to_string()));
}

#[test]
fn the_hubs_refusals_come_through_word_for_word_reason_then_fix() {
    let w = wire();
    let e = apply_view(&w["apply_unreadable"]).unwrap_err();
    assert_eq!(e, w["apply_unreadable"]["reason"].as_str().unwrap());
    // 422 route refusals arrive through hub::refusal as "reason fix"; assert the pair exists on the real wire
    let stl = &w["refused"]["stl_apply"]["body"];
    assert_eq!(w["refused"]["stl_apply"]["status"], 422);
    assert!(stl["reason"].as_str().unwrap().contains("is not a file the hub can read here") && !stl["fix"].as_str().unwrap().is_empty());
}

#[test]
fn an_apply_answer_that_cannot_be_read_is_said() {
    for raw in [json!(null), json!({}), json!({"lines": ["x"]}), json!({"ok": false})] {
        assert!(apply_view(&raw).is_err(), "{raw}");
    }
}

#[test]
fn a_wait_that_ran_out_is_not_called_a_failure_that_changed_nothing() {
    assert_eq!(apply_failed(crate::hub::NO_ANSWER_IN_TIME.to_string()), APPLY_NO_ANSWER);
    assert!(!APPLY_NO_ANSWER.to_lowercase().contains("nothing was"), "the app does not know that");
    assert_eq!(apply_failed("The hub said no. Do this.".to_string()), "The hub said no. Do this.");
    assert_eq!(inspect_failed(crate::hub::NO_ANSWER_IN_TIME.to_string()), INSPECT_NO_ANSWER);
}

/// Every top-level key the hub sends is either read here or recorded as ignored, so a field the app drops is a decision.
#[test]
fn no_key_the_hub_sends_is_silently_dropped() {
    let read_i = ["ok", "needed", "measured_all", "headline", "details", "offer", "reason", "fix"];
    let ignored_i = [("findings", "the measurements behind the headline; the hub's sentences already carry what a customer can check")];
    let read_a = ["ok", "changed", "verified", "lines", "file", "measured", "reason", "fix"];
    let ignored_a = [("methods", "which way each object was fused; the hub's lines already say it in words")];
    let w = wire();
    for (key, read, ign) in [
        ("inspect_needed", &read_i[..], &ignored_i[..]),
        ("inspect_not_needed", &read_i[..], &ignored_i[..]),
        ("apply_unchecked", &read_a[..], &ignored_a[..]),
        ("apply_verified", &read_a[..], &ignored_a[..]),
        ("apply_nothing_needed", &read_a[..], &ignored_a[..]),
    ] {
        for k in w[key].as_object().unwrap().keys() {
            assert!(read.contains(&k.as_str()) || ign.iter().any(|(i, _)| i == k), "{key}.{k} is neither read nor ignored");
        }
    }
}

#[test]
fn the_four_fused_titles_are_the_iphones_word_for_word() {
    // PrinterPilot/Features/Viewer/FuseModel.swift `title`. MUTATION: change any one string here or there.
    let swift = std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/../../PrinterPilot/Features/Viewer/FuseModel.swift"))
        .expect("the iPhone's fuse words");
    for t in [UNCHECKED_TITLE, CHECKED_TITLE, NOT_BETTER_TITLE, NOTHING_TO_COMPARE_TITLE, NOTHING_TITLE] {
        assert!(swift.contains(&format!("\"{t}\"")), "the iPhone does not say {t:?}");
    }
}
