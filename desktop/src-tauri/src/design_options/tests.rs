//! The several-designs screen's words and decisions, against the hub's OWN recorded answers (the files the phone's tests decode).

use super::*;
use serde_json::{json, Value};

fn options_wire() -> Value {
    serde_json::from_str(include_str!("../../../../PrinterPilotTests/Fixtures/ask-wire/design-options.json")).unwrap()
}

fn chosen_wire() -> Value {
    serde_json::from_str(include_str!("../../../../PrinterPilotTests/Fixtures/ask-wire/design-option-chosen.json")).unwrap()
}

// ------------------------------------------------------------------------------------- request bodies

#[test]
fn the_ask_sends_the_words_trimmed_and_the_answers_only_when_something_was_said() {
    assert_eq!(ask_body("  A desk tidy ", "", None), json!({"request": "A desk tidy"}));
    assert_eq!(ask_body("A desk tidy", "  \n ", None), json!({"request": "A desk tidy"}), "blank answers are not sent (the phone drops them)");
    assert_eq!(ask_body("A desk tidy", " Taller ", None), json!({"request": "A desk tidy", "answers": "Taller"}));
}

#[test]
fn the_ask_names_the_chosen_printer_and_no_count() {
    let b = ask_body("x", "y", None);
    assert!(b.get("printer").is_none() && b.get("count").is_none(), "nothing chosen, nothing sent: {b}");
    let b = ask_body("x", "y", Some("u1"));
    assert_eq!(b["printer"], json!("u1"));
    assert!(b.get("count").is_none());
}

#[test]
fn the_choice_is_the_option_number_and_nothing_else() {
    assert_eq!(choose_body(2), json!({"option": 2}));
}

// ------------------------------------------------------------------------------------- the offer

#[test]
fn the_recorded_offer_reads_as_three_cards_each_with_its_measured_size() {
    let v = options_view(&options_wire());
    assert!(v.offered);
    assert_eq!(v.option_set.as_deref(), Some("os-c31d893dc7"));
    assert_eq!(v.options.len(), 3);
    assert_eq!(v.options.iter().map(|o| o.n).collect::<Vec<_>>(), [1, 2, 3]);
    assert_eq!(v.options[0].title, "Flat tray");
    assert_eq!(v.options[0].size.as_deref(), Some("60 \u{d7} 40 \u{d7} 6 mm"), "measured off the built part");
    assert_eq!(v.options[0].approach.as_deref(), Some("One way."));
    assert_eq!(v.message, "Built and checked 3 different designs for that. Is any of these close enough to start from? Tell me which one and what to change.");
}

#[test]
fn the_question_the_hub_asks_and_its_closing_line_come_through_whole() {
    let v = options_view(&options_wire());
    assert_eq!(v.question.as_deref(), Some("Is any of these close enough to start from? Tell me which one and what to change."));
    assert_eq!(v.otherwise.as_deref(), Some("If none of them is close, what should I do differently?"));
    assert_eq!(v.questions, ["How thick are the sticky notes?"]);
}

#[test]
fn sizes_are_rounded_to_one_decimal_and_a_size_that_is_not_three_numbers_is_not_shown() {
    assert_eq!(size_text(Some(&json!([60.0, 40.04, 6.25]))).as_deref(), Some("60 \u{d7} 40 \u{d7} 6.3 mm"));
    assert_eq!(size_text(Some(&json!([60.0, 40.0]))), None);
    assert_eq!(size_text(Some(&json!([60.0, "x", 6.0]))), None);
    assert_eq!(size_text(None), None);
}

#[test]
fn no_set_id_or_no_readable_option_is_not_an_offer_and_the_hubs_words_are_kept() {
    let none_got_through = json!({"created": false, "message": "None of the designs I wrote would print, so I am not showing any. Nothing was made.", "ai": {"questions": ["q"]}});
    let v = options_view(&none_got_through);
    assert!(!v.offered && v.options.is_empty() && v.option_set.is_none());
    assert_eq!(v.message, "None of the designs I wrote would print, so I am not showing any. Nothing was made.");
    assert!(v.questions.is_empty(), "nothing is offered, so nothing is asked");

    let mut no_set = options_wire();
    no_set.as_object_mut().unwrap().remove("option_set");
    assert!(!options_view(&no_set).offered, "options without a set id can be neither chosen nor discarded");

    let mut empty = options_wire();
    empty["options"] = json!([{"title": "no number"}]);
    assert!(!options_view(&empty).offered, "an option the app cannot read is not an option");
}

#[test]
fn a_refusal_with_no_sentence_gets_the_phones_own() {
    let v = options_view(&json!({"created": false}));
    assert_eq!(v.message, REFUSED_NO_REASON);
    assert_eq!(options_view(&json!({"message": ""})).message, REFUSED_NO_REASON);
}

// ------------------------------------------------------------------------------------- the choice

#[test]
fn the_chosen_design_is_the_one_the_hub_made_and_it_has_no_steps_so_the_screen_says_why() {
    let c = chosen_view(&chosen_wire()).expect("read");
    assert_eq!((c.design.as_str(), c.name.as_str()), ("upright-tower-dcfc3f", "Upright tower"));
    assert_eq!(c.message, "Started from option 2: Upright tower.");
    assert!(!c.has_steps, "the recorded design is a program the AI wrote: ops is empty");
    assert_eq!(c.note.as_deref(), Some(NO_STEPS_NOTE));
}

#[test]
fn a_design_made_of_steps_opens_with_no_note() {
    let mut raw = chosen_wire();
    raw["part"]["ops"] = json!([{"id": "base", "op": "box"}]);
    let c = chosen_view(&raw).unwrap();
    assert!(c.has_steps);
    assert_eq!(c.note, None);
}

#[test]
fn an_answer_with_no_design_in_it_is_said_plainly_and_never_opens_nothing() {
    for gone in ["design", "revision", "name"] {
        let mut raw = chosen_wire();
        raw.as_object_mut().unwrap().remove(gone);
        assert_eq!(chosen_view(&raw).unwrap_err(), STARTED_NO_DESIGN, "without {gone}");
    }
}

// ------------------------------------------------------------------------------------- what is held

#[test]
fn only_the_set_on_offer_and_its_own_numbers_can_be_drawn_or_chosen() {
    let mut s = Session::default();
    assert!(!s.holds("os-1", None), "nothing is held to begin with");
    s.offered = Some(("os-1".into(), vec![1, 2, 3]));
    assert!(s.holds("os-1", None) && s.holds("os-1", Some(3)));
    assert!(!s.holds("os-1", Some(4)), "there is no option 4");
    assert!(!s.holds("os-2", Some(1)), "another set is not this one");
}

// ------------------------------------------------------------------------------------- the words

#[test]
fn the_waits_are_the_phones_and_none_is_under_the_fifteen_minute_floor() {
    assert_eq!(ASK_WAIT, Duration::from_secs(3000), "AskTimeouts.designOptions");
    assert!(QUICK_WAIT >= Duration::from_secs(900));
}

#[test]
fn the_working_words_do_not_promise_a_minute_and_the_words_never_ask_for_a_key() {
    assert!(WORKING.contains("a few minutes") && !WORKING.contains("a minute."), "144 to 294 seconds were measured");
    let w = serde_json::to_string(&words()).unwrap().to_lowercase();
    for banned in ["api key", "api-key", "paste your key", "enter your key", "this mac"] {
        assert!(!w.contains(banned), "the screen must not say {banned:?}");
    }
    assert_eq!(words().title, TITLE);
}
