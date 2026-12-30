// A big file read in the background: what the screen says while the hub reads, and when it gives up. A port of the phone's
// `testA202IsReadAsProgressAndNothingElseIs` and the `ToolpathPoll` tests, with the loop as a value so no clock is needed.

use super::*;
use serde_json::json;

/// REVERT: read `parsing` as "any 202" instead of `true` and a finished answer is mistaken for a wait.
#[test]
fn a_still_reading_reply_is_read_as_progress_and_nothing_else_is() {
    let p = parsing_of(&json!({"parsing": true, "progress": 0.43, "reason": "The hub is still reading this G-code.", "fix": "Ask again in a moment."})).unwrap();
    assert_eq!(p.progress, Some(0.43));
    assert_eq!(p.reason.as_deref(), Some("The hub is still reading this G-code."));
    assert_eq!(parsing_of(&json!({"parsing": true})).unwrap().progress, None, "a 202 with no number is still 'not ready yet'");
    assert!(parsing_of(&json!({"layer_count": 4, "layers": []})).is_none(), "a summary is not a wait");
    assert!(parsing_of(&json!({"parsing": false})).is_none());
    assert!(parsing_of(&json!("garbage")).is_none());
}

#[test]
fn the_words_for_the_wait() {
    assert_eq!(reading_words(Some(0.43)), "Reading the file: 43%");
    assert_eq!(reading_words(Some(0.999)), "Reading the file: 99%", "rounded down: 100% means ready");
    assert_eq!(reading_words(Some(7.0)), "Reading the file: 100%");
    assert_eq!(reading_words(None), "Reading the file");
    assert_eq!(reading_words(Some(f64::NAN)), "Reading the file");
    let v = reading_view(&Parsing { progress: Some(0.5), reason: Some("x".into()) });
    assert_eq!((v.text.as_str(), v.progress, v.retry_ms), ("Reading the file: 50%", Some(0.5), POLL_MS));
    assert_eq!(POLL_MS, 750, "the phone's interval");
}

/// REVERT: count every ask as a stall (or none) and a slow big file is abandoned, or a stuck one is waited on for ever.
#[test]
fn it_gives_up_only_when_progress_stops_moving() {
    let mut t = Tracker::default();
    let mut asks = 0;
    loop {
        asks += 1;
        if t.note(Some(0.5), 3) {
            break;
        }
        assert!(asks < 10);
    }
    assert_eq!(asks, 4, "the first answer, then three that did not move");
    // Movement resets it, however slow.
    let mut t = Tracker::default();
    for i in 0..5000 {
        assert!(!t.note(Some(i as f64 / 5000.0), 3), "progress moving is never a stall");
    }
    let mut t = Tracker::default();
    assert!(!t.note(Some(0.1), 3) && !t.note(Some(0.1), 3) && !t.note(Some(0.1), 3));
    assert!(!t.note(Some(0.2), 3), "it moved");
    assert!(!t.note(Some(0.2), 3));
    // No progress number at all stalls the same way (the hub says nothing, then says nothing).
    let mut t = Tracker::default();
    assert!(!t.note(None, 2) && !t.note(None, 2));
    assert!(t.note(None, 2));
    assert_eq!(STALL_LIMIT * POLL_MS as usize / 1000 / 60, 15, "fifteen minutes at the default");
}

#[test]
fn a_stall_is_a_sentence_and_a_retry_starts_fresh() {
    let p = Parsing { progress: Some(0.3), reason: None };
    for _ in 0..3 {
        assert!(still_reading("stall-test|summary", &p, 3).is_ok());
    }
    assert_eq!(still_reading("stall-test|summary", &p, 3).unwrap_err(), STALLED);
    assert!(still_reading("stall-test|summary", &p, 3).is_ok(), "the count was cleared when it gave up");
    // A real answer clears the count too.
    assert!(still_reading("done-test|summary", &p, 3).is_ok());
    assert!(still_reading("done-test|summary", &p, 3).is_ok());
    done_reading("done-test|summary");
    for _ in 0..3 {
        assert!(still_reading("done-test|summary", &p, 3).is_ok());
    }
    assert!(STALLED.starts_with("The hub stopped making progress"));
}
