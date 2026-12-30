//! The assistant's words and decisions, against the hub's OWN recorded answers.
//!
//! The wire files are `PrinterPilotTests/Fixtures/ask-wire/*.json`: the very files the PHONE's tests decode, written by
//! the hub's own route tests (`hub/tests/ask_helpers.wire`). Reading them here is what "the Mac mirrors the phone" means
//! in a test: a hub answer that changes shape fails the hub's tests, and a decoder that cannot read what the hub sent
//! fails here. Nothing the hub says is typed in this file except where a test is about a case the hub never sends.

use super::*;
use serde_json::{json, Value};

fn wire(name: &str) -> Value {
    let text = match name {
        "capabilities" => include_str!("../../../../PrinterPilotTests/Fixtures/ask-wire/capabilities.json"),
        "why-answered" => include_str!("../../../../PrinterPilotTests/Fixtures/ask-wire/why-answered.json"),
        "why-nothing" => include_str!("../../../../PrinterPilotTests/Fixtures/ask-wire/why-nothing.json"),
        "design-created" => include_str!("../../../../PrinterPilotTests/Fixtures/ask-wire/design-created.json"),
        "design-generated" => include_str!("../../../../PrinterPilotTests/Fixtures/ask-wire/design-generated.json"),
        "design-refused" => include_str!("../../../../PrinterPilotTests/Fixtures/ask-wire/design-refused.json"),
        "ai-search-spread" => include_str!("../../../../PrinterPilotTests/Fixtures/ask-wire/ai-search-spread.json"),
        "ai-search-keyword" => include_str!("../../../../PrinterPilotTests/Fixtures/ask-wire/ai-search-keyword.json"),
        "ai-search-similar" => include_str!("../../../../PrinterPilotTests/Fixtures/ask-wire/ai-search-similar.json"),
        other => panic!("no wire file {other}"),
    };
    serde_json::from_str(text).unwrap()
}

// ------------------------------------------------------------------------------------- request bodies

#[test]
fn the_why_ask_names_the_print_and_sends_the_question_trimmed() {
    let b = why_body("  Why did this print fail?  ", "att-1");
    assert_eq!(b, json!({"question": "Why did this print fail?", "subject": {"kind": "print", "id": "att-1"}}));
}

#[test]
fn the_design_ask_sends_the_words_and_the_printer_chosen_to_check_against() {
    assert_eq!(design_body("  A star keyring ", None), json!({"request": "A star keyring"}));
    assert_eq!(design_body("A star keyring", Some("  ")), json!({"request": "A star keyring"}), "a blank printer is not sent");
    assert_eq!(design_body("A star keyring", Some("voron")), json!({"request": "A star keyring", "printer": "voron"}));
}

#[test]
fn the_second_search_stage_carries_the_description_the_first_was_for_and_the_chosen_id() {
    assert_eq!(similar_body("a bendy dragon", "printables:1"), json!({"description": "a bendy dragon", "id": "printables:1"}));
    assert_eq!(search_body("  a bendy dragon "), json!({"description": "a bendy dragon"}));
}

#[test]
fn empty_words_are_nothing_to_ask() {
    assert_eq!(cleaned("   \n"), None);
    assert_eq!(cleaned(" x "), Some("x".into()));
}

// ------------------------------------------------------------------------------------- where "Ask why" sits

#[test]
fn ask_why_sits_under_what_happened_and_prefers_the_issues_section() {
    assert_eq!(ask_after_section(&["went", "issues"]), Some("issues"));
    assert_eq!(ask_after_section(&["went"]), Some("went"));
    assert_eq!(ask_after_section(&["identity", "timeline"]), None);
}

#[test]
fn ask_why_is_offered_only_with_a_ledger_record_and_a_section_to_sit_under() {
    let ids = ["went", "issues"];
    assert!(ask_entry(&ids, Some("att-9"), true).is_some());
    assert!(ask_entry(&ids, None, true).is_none(), "no record: the ask could only say it has nothing");
    assert!(ask_entry(&ids, Some(""), true).is_none());
    assert!(ask_entry(&["identity"], Some("att-9"), true).is_none(), "nowhere to put it");
    let e = ask_entry(&ids, Some("att-9"), true).unwrap();
    assert_eq!((e.attempt_id.as_str(), e.after_section.as_str()), ("att-9", "issues"));
}

#[test]
fn a_failed_print_is_asked_about_in_the_phones_words() {
    assert_eq!(ask_title(true), "Ask why this print failed");
    assert_eq!(ask_title(false), "Ask about this print");
    assert_eq!(ask_suggestions(true), vec!["Why did this print fail?", "What stopped it?"]);
    assert_eq!(ask_suggestions(false), vec!["How did this print go?", "Did anything need my attention?"]);
    assert_eq!(ask_entry(&["went"], Some("a"), true).unwrap().title, "Ask why this print failed");
    assert_eq!(ask_entry(&["went"], Some("a"), false).unwrap().suggestions[0], "How did this print go?");
}

// ------------------------------------------------------------------------------------- why

#[test]
fn an_answer_shows_the_facts_it_rests_on_with_their_values() {
    let v = why_view(&wire("why-answered"));
    assert!(v.answered);
    assert_eq!(v.answer, "It warped at layer 40.");
    assert!(v.facts.contains(&"failure class: warp".to_string()), "{:?}", v.facts);
    assert!(v.facts.contains(&"failed at layer: 40".to_string()), "a number reads as 40, not 40.0: {:?}", v.facts);
    assert_eq!(v.footer, "Nothing was changed.");
    // A structured fact (a list or an object) is represented by its label alone, as on the phone.
    assert!(v.facts.contains(&"slicer settings used".to_string()), "{:?}", v.facts);
}

#[test]
fn nothing_recorded_is_the_hubs_own_sentence_and_is_not_an_answer() {
    let w = wire("why-nothing");
    let v = why_view(&w);
    assert!(!v.answered);
    assert_eq!(v.answer, w["answer"].as_str().unwrap());
    assert!(v.facts.is_empty());
}

#[test]
fn a_fact_value_is_shown_the_way_the_phone_shows_it() {
    let v = why_view(&json!({"answered": true, "answer": "a", "facts": {"facts": [
        {"label": "heated", "value": true}, {"label": "gap", "value": 0.25}, {"label": "list", "value": [1, 2]}, {"label": "bare"}]}}));
    assert_eq!(v.facts, vec!["heated: yes", "gap: 0.25", "list", "bare"]);
}

// ------------------------------------------------------------------------------------- capabilities

#[test]
fn capabilities_keep_the_note_only_while_no_ai_is_set_up() {
    let w = wire("capabilities");
    let v = capabilities_view(&w);
    assert!(!v.ai_ready);
    assert_eq!(v.ai_note.as_deref(), Some("No AI is set up yet. The menus work as normal."));
    assert_eq!(v.design_cannot.len(), w["design"]["cannot"].as_array().unwrap().len());
    assert!(v.design_can.unwrap().starts_with("Design what you describe"));
    let mut ready = w.clone();
    ready["ai_ready"] = json!(true);
    assert_eq!(capabilities_view(&ready).ai_note, None, "a note about a missing AI under an AI that is there is a lie");
}

// ------------------------------------------------------------------------------------- design

#[test]
fn a_design_the_ai_made_is_shown_with_its_checks_size_and_the_way_back() {
    let w = wire("design-generated");
    let v = design_view(&w);
    assert!(v.made);
    assert_eq!(v.message, w["message"].as_str().unwrap());
    let d = v.design.unwrap();
    assert_eq!(d.name, "Broom hook");
    assert_eq!(d.design, "broom-hook-3f9243");
    assert!(d.ready);
    assert_eq!(d.size.as_deref(), Some("40 x 20 x 8 mm"));
    assert!(d.checks.iter().all(|c| ["pass", "fail", "unknown"].contains(&c.status.as_str())) && !d.checks.is_empty());
    assert_eq!(d.undo_label.as_deref(), Some("Discard this design"), "a first AI version has nothing before it");
    assert_eq!(d.intent.as_deref(), Some("a hook that holds a broom handle"));
}

#[test]
fn a_substituted_shape_keeps_the_hubs_warning_that_it_is_not_what_was_asked_for() {
    let w = wire("design-created");
    let v = design_view(&w);
    assert!(v.made);
    assert!(v.message.contains("This is NOT the thing you described"), "{}", v.message);
    let d = v.design.unwrap();
    assert_eq!(d.shape_name.as_deref(), Some("Wall hook"));
    assert_eq!(d.changes, vec!["How far the hook sticks out: 30 to 40 mm (room for a handle)"]);
    assert_eq!(d.rationale.as_deref(), Some("because"));
}

#[test]
fn a_refusal_is_the_hubs_sentence_and_no_design() {
    let w = wire("design-refused");
    let v = design_view(&w);
    assert!(!v.made && v.design.is_none());
    assert_eq!(v.message, w["message"].as_str().unwrap());
}

#[test]
fn a_refusal_with_no_sentence_gets_the_phones_and_says_nothing_was_made() {
    let v = design_view(&json!({"created": false}));
    assert!(!v.made);
    assert_eq!(v.message, DESIGN_NO_REASON);
    assert!(v.message.ends_with("Nothing was made."));
}

#[test]
fn created_with_no_readable_design_is_not_shown_as_made() {
    let mut w = wire("design-generated");
    w.as_object_mut().unwrap().remove("design");
    assert!(!design_view(&w).made, "the phone's CadRevision would not decode, so it shows a refusal");
}

#[test]
fn the_way_back_is_offered_only_for_what_the_ai_made_and_names_what_it_does() {
    let mut w = wire("design-generated");
    w["previous"] = json!("01OLDER");
    assert_eq!(design_view(&w).design.unwrap().undo_label.as_deref(), Some("Undo this change"));
    w["source"] = json!("customer");
    assert_eq!(design_view(&w).design.unwrap().undo_label, None, "a design the customer made is not the AI's to discard");
}

#[test]
fn a_check_that_could_not_tell_is_not_a_failure() {
    let mut w = wire("design-generated");
    w["checks"] = json!([{"check": "a", "status": "pass", "sentence": "ok"}, {"check": "b", "status": "fail", "sentence": "bad"},
                         {"check": "c", "status": "skipped", "sentence": "not measured"}]);
    let st: Vec<String> = design_view(&w).design.unwrap().checks.into_iter().map(|c| c.status).collect();
    assert_eq!(st, vec!["pass", "fail", "unknown"]);
}

// ------------------------------------------------------------------------------------- words for numbers

#[test]
fn numbers_read_like_the_phones_percent_g() {
    assert_eq!(g(90.0), "90");
    assert_eq!(g(12.5), "12.5");
    assert_eq!(g(0.4), "0.4");
    assert_eq!(g(0.0), "0");
    assert_eq!(g(-3.0), "-3");
    assert_eq!(g(1234.5678), "1234.57");
}

#[test]
fn a_change_reads_as_a_sentence_and_a_missing_value_reads_not_set() {
    let c = json!({"key": "wall_loops", "label": "wall count", "from": 2, "to": 4, "why": "stronger"});
    assert_eq!(change_sentence(&c), "Wall count: 2 to 4 (stronger)");
    assert_eq!(change_sentence(&json!({"key": "k", "to": true})), "K: not set to on");
}

// ------------------------------------------------------------------------------------- AI search

#[test]
fn an_answer_the_ai_chose_is_the_only_one_labelled_as_chosen() {
    let w = wire("ai-search-spread");
    match search_view(&w, "a bendy dragon") {
        SearchView::Spread { description, overview, items, index_note, .. } => {
            assert_eq!(description, "a bendy dragon");
            assert_eq!(overview, "Two camps.");
            assert_eq!(items.len(), w["picks"].as_array().unwrap().len());
            assert_eq!(items[0].title, "Flexi Dragon");
            assert_eq!(items[0].reason.as_deref(), Some("r1"));
            assert_eq!(items[0].direction.as_deref(), Some("d"));
            assert_eq!(items[0].figures.as_deref(), Some("10 likes \u{b7} 16.0K downloads"));
            assert!(items[0].time_note.as_deref().unwrap().contains("No print time listed"), "a missing time is said, never blank");
            assert!(index_note.unwrap().contains("models in the index"));
        }
        other => panic!("the AI chose these: {other:?}"),
    }
}

#[test]
fn an_uncurated_answer_is_never_shown_as_a_shortlist_even_when_it_has_picks() {
    let mut w = wire("ai-search-spread");
    w["curated"] = json!(false);
    w["reason"] = json!("The AI could not choose.");
    assert!(matches!(search_view(&w, "x"), SearchView::Nothing { .. }), "picks without `curated` must not read as chosen");
}

#[test]
fn a_curated_answer_with_no_picks_is_not_a_shortlist() {
    let mut w = wire("ai-search-spread");
    w["picks"] = json!([]);
    assert!(matches!(search_view(&w, "x"), SearchView::Nothing { .. }));
}

#[test]
fn the_keyword_fallback_says_it_is_one_and_why_and_what_was_searched() {
    let w = wire("ai-search-keyword");
    match search_view(&w, "I want a bendy dragon for my desk") {
        SearchView::Keyword { notice, items } => {
            assert!(!items.is_empty());
            assert!(items.iter().all(|i| i.reason.is_none()), "nobody chose these, so none carries a reason");
            assert!(notice.starts_with("AI search could not choose a shortlist. No AI is set up on this hub"), "{notice}");
            assert!(notice.contains("plain keyword matches for bendy, dragon, desk"), "{notice}");
            assert!(notice.contains("not an AI shortlist"), "{notice}");
            assert!(notice.contains("The index only covers Printables so far, so MakerWorld was not searched."), "{notice}");
        }
        other => panic!("{other:?}"),
    }
}

#[test]
fn a_keyword_search_that_found_nothing_says_so_and_does_not_claim_matches() {
    let n = keyword_notice("r.", &["zeppelin".to_string()], 0, &["printables".to_string(), "makerworld".to_string()]);
    assert!(n.contains("I looked in the index on your Mac for zeppelin and found nothing."), "{n}");
    assert!(!n.contains("plain keyword matches"), "{n}");
    assert!(n.contains("The index covers Printables and MakerWorld."), "{n}");
    assert!(keyword_notice("r.", &[], 0, &[]).contains("no search words"));
}

#[test]
fn nothing_chosen_and_no_keyword_list_gives_the_reason_and_says_the_mac_has_no_browser() {
    let v = search_view(&json!({"curated": false, "reason": "", "picks": []}), "x");
    match v {
        SearchView::Nothing { reason, note } => {
            assert_eq!(reason, SEARCH_NO_CHOICE);
            assert_eq!(note, NO_SITE_BROWSER);
        }
        other => panic!("{other:?}"),
    }
}

#[test]
fn the_second_stage_shows_a_tight_set_or_the_reason_there_is_none() {
    match similar_view(&wire("ai-search-similar")) {
        SimilarView::Close { overview, items } => {
            assert_eq!(overview, "Same maker.");
            assert_eq!(items.len(), 1);
            assert_eq!(items[0].title, "Flexi Dragon Mini");
        }
        other => panic!("{other:?}"),
    }
    let none = similar_view(&json!({"curated": false, "picks": [], "reason": ""}));
    assert_eq!(none, SimilarView::Problem { reason: SIMILAR_NO_CHOICE.into() });
    // The AI's say-so is `curated`. Picks without it are not "close ones" however many there are.
    let mut uncurated = wire("ai-search-similar");
    uncurated["curated"] = json!(false);
    uncurated["reason"] = json!("The AI could not tell.");
    assert_eq!(similar_view(&uncurated), SimilarView::Problem { reason: "The AI could not tell.".into() });
    let hubs = similar_view(&json!({"curated": false, "picks": [], "reason": "Nothing in the index is close."}));
    assert_eq!(hubs, SimilarView::Problem { reason: "Nothing in the index is close.".into() });
}

#[test]
fn figures_read_like_the_phones() {
    assert_eq!(figures(Some(1600), Some(16200)).as_deref(), Some("1.6K likes \u{b7} 16.2K downloads"));
    assert_eq!(figures(Some(10), None).as_deref(), Some("10 likes"));
    assert_eq!(figures(None, None), None);
}

// ------------------------------------------------------------------------------------- opening a result

#[test]
fn only_an_ordinary_web_link_is_handed_to_the_computer() {
    assert_eq!(openable_link("https://www.printables.com/model/1-x"), Some("https://www.printables.com/model/1-x"));
    assert_eq!(openable_link("http://example.com/a"), Some("http://example.com/a"));
    for bad in ["file:///etc/passwd", "javascript:alert(1)", "ftp://x.y/z", "https://", "https:// x", "https://a b", "x-apple.systempreferences:", "/Users/alex/x", ""] {
        assert_eq!(openable_link(bad), None, "{bad}");
    }
}

// ------------------------------------------------------------------------------------- how long the Mac waits

/// No timeout under 15 minutes. The phone clamps every limit to 900 s, so these are what it really sends. A shorter wait reports
/// "lost touch with the hub" while the hub goes on to answer, or to store or delete a design.
#[test]
fn every_ask_waits_at_least_as_long_as_the_phone_really_sends() {
    let floor = std::time::Duration::from_secs(900);
    assert!(WHY_WAIT >= floor, "{WHY_WAIT:?}");
    assert!(SEARCH_WAIT >= floor, "{SEARCH_WAIT:?}");
    assert!(DISCARD_WAIT >= floor, "{DISCARD_WAIT:?}");
    assert!(DESIGN_WAIT >= std::time::Duration::from_secs(2400), "{DESIGN_WAIT:?}");
}

// MUTATION: drop the "thingiverse" arm of site_list -> it would be said in lower case, red (checked).
#[test]
fn site_list_names_thingiverse_properly() {
    assert_eq!(site_list(&["printables".to_string(), "thingiverse".to_string()]), "Printables and Thingiverse");
}
