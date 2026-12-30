use super::*;
use serde_json::json;

fn printer(tier: Option<&str>, caps: &[&str]) -> Printer {
    let mut v = json!({"id": "a1", "name": "Bambu A1", "online": true, "state": "idle", "capabilities": caps});
    if let Some(t) = tier {
        v["tier"] = json!(t);
    }
    serde_json::from_value(v).unwrap()
}

/// The words are the phone's, in the phone's order, whatever order the hub listed the capabilities in.
#[test]
fn the_can_line_is_the_phones_words_in_the_phones_order() {
    let p = printer(Some("control"), &["files", "status", "pause", "camera", "stop", "resume", "temps", "jog"]);
    assert_eq!(
        sentence(&can(&p)),
        "See its camera, pause a print, resume a print, stop a print, change the nozzle and bed heat, browse the files on it and move the head."
    );
}

/// `status` is in no list: every printer has it, so saying it says nothing.
#[test]
fn status_alone_says_nothing_can_be_done() {
    let a = of(&printer(Some("watch"), &["status"])).unwrap();
    assert_eq!(a.can, None);
}

/// Only the six absences a customer goes looking for; `jog`, `calibrate` and the console are never named as missing.
#[test]
fn only_the_six_notable_absences_are_named() {
    let p = printer(Some("watch"), &["status"]);
    assert_eq!(
        sentence(&cannot(&p)),
        "See its camera, browse the files on it, start a print from a file on it, see the shape of its bed, read its own settings and macros and drop objects from a running plate."
    );
    let a = of(&p).unwrap();
    assert!(!a.cannot.unwrap().contains("move the head"));
    assert_eq!(a.cannot_reason.as_deref(), Some("This is what the printer itself lets PrinterPilot do. Nothing is switched off at this end."));
}

/// A printer with all six has nothing to say under "Not on this printer", and no reason line for an empty list.
#[test]
fn nothing_missing_means_no_cannot_line_and_no_reason() {
    let p = printer(Some("full"), &["camera", "files", "start", "bed_mesh", "macros", "skip_objects"]);
    let a = of(&p).unwrap();
    assert_eq!((a.cannot, a.cannot_reason), (None, None));
}

/// The A1 case from the user's complaint: tier `control` AND has files. The sheet says so; the tier word is not what says it.
#[test]
fn a_control_printer_with_files_says_it_has_files() {
    let a = of(&printer(Some("control"), &["camera", "files", "pause"])).unwrap();
    assert!(a.can.unwrap().contains("browse the files on it"));
    assert_eq!(a.paired_for, "Paired for control");
    assert_eq!(a.title, "Bambu A1");
}

#[test]
fn the_sentence_shapes() {
    assert_eq!(sentence(&[]), "");
    assert_eq!(sentence(&["see its camera"]), "See its camera.");
    assert_eq!(sentence(&["a", "b"]), "A and b.");
    assert_eq!(sentence(&["a", "b", "c"]), "A, b and c.");
}

#[test]
fn the_chip_word_tone_and_label_per_tier() {
    let c = |t| of(&printer(Some(t), &[])).unwrap().chip;
    assert_eq!((c("watch").word.as_str(), c("watch").tone.as_str()), ("Watch", "watch"));
    assert_eq!(c("control").word, "Control");
    assert_eq!(c("control").label, "Control pairing. What this printer can do.");
    assert_eq!(c("full").tone, "full");
    // An unknown tier falls back to watch, as the phone's lenient decoding does.
    assert_eq!(c("platinum").word, "Watch");
}

/// No tier from the hub: no chip is invented.
#[test]
fn no_tier_means_no_chip() {
    assert!(of(&printer(None, &["camera"])).is_none());
}
