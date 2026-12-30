use super::*;
use serde_json::json;

fn printer(v: Value) -> Printer {
    serde_json::from_value(v).expect("a printer")
}

fn sv08() -> Printer {
    printer(json!({"id": "sv08", "name": "SV08 Max", "online": true, "state": "printing",
                   "capabilities": ["status", "pause", "gcode_console"]}))
}

fn a1_without_console() -> Printer {
    printer(json!({"id": "a1", "name": "Bambu A1", "online": true, "state": "idle", "capabilities": ["status", "pause"]}))
}

fn u1_offline() -> Printer {
    printer(json!({"id": "u1", "name": "Snapmaker U1", "online": false, "state": "offline",
                   "capabilities": ["status", "gcode_console"]}))
}

fn u1_idle() -> Printer {
    printer(json!({"id": "u1", "name": "Snapmaker U1", "online": true, "state": "idle",
                   "capabilities": ["status", "gcode_console"]}))
}

#[test]
fn the_body_is_the_phones_for_the_same_line() {
    // PrinterCommandModel.run("gcode", args: ["line": trimmed]) with expectState = the printer as displayed, encoded
    // snake_case, confirm_token absent until a card is answered.
    assert_eq!(
        request_body("G28", "printing", None),
        json!({"action": "gcode", "args": {"line": "G28"}, "expect_state": "printing"})
    );
    assert_eq!(
        request_body("M112", "idle", Some("tok")),
        json!({"action": "gcode", "args": {"line": "M112"}, "expect_state": "idle", "confirm_token": "tok"})
    );
}

#[test]
fn a_line_is_trimmed_and_an_empty_one_sends_nothing() {
    assert_eq!(line_to_send("  G28 X Y \n"), Some("G28 X Y".to_string()));
    assert_eq!(line_to_send("   "), None);
    assert_eq!(line_to_send(""), None);
}

#[test]
fn only_a_printer_that_declares_the_console_and_can_be_reached_offers_one() {
    let all = [sv08(), a1_without_console(), u1_offline()];
    let v = build(&sv08(), &all);
    assert!(v.offered && v.note.is_none());
    assert_eq!(v.expect_state, "printing");
    assert_eq!(v.quick.len(), 7);
    assert!(v.choices.is_empty(), "one console printer: no picker");

    let none = build(&a1_without_console(), &all);
    assert!(!none.offered && none.quick.is_empty());
    assert!(none.note.unwrap().contains("does not take typed commands"));

    let off = build(&u1_offline(), &all);
    assert!(!off.offered && off.quick.is_empty());
    assert_eq!(off.expect_state, "offline");
}

#[test]
fn the_picker_lists_every_reachable_console_printer_when_there_is_more_than_one() {
    let all = [sv08(), a1_without_console(), u1_idle()];
    let v = build(&sv08(), &all);
    assert_eq!(v.choices.iter().map(|c| c.id.as_str()).collect::<Vec<_>>(), ["sv08", "u1"]);
}

#[test]
fn the_quick_buttons_are_the_phones_and_only_two_are_coloured() {
    let v = build(&sv08(), &[sv08()]);
    let lines: Vec<&str> = v.quick.iter().map(|q| q.line.as_str()).collect();
    assert_eq!(lines, ["G28", "M220 S100", "M112", "STATUS", "GET_POSITION", "QUERY_ENDSTOPS", "FIRMWARE_RESTART"]);
    let red: Vec<&str> = v.quick.iter().filter(|q| q.asks_first).map(|q| q.line.as_str()).collect();
    assert_eq!(red, ["M112", "FIRMWARE_RESTART"]);
}

#[test]
fn each_answer_is_shown_as_the_phone_shows_it() {
    let sent = answer("STATUS", "idle", Outcome::Sent { response: Some("// Klipper state: Ready".into()) }, "10:00:00");
    assert_eq!(sent.entry.unwrap().response, "// Klipper state: Ready");
    assert!(sent.card.is_none() && sent.reload);

    let quiet = answer("G28", "idle", Outcome::Sent { response: None }, "10:00:00").entry.unwrap();
    assert_eq!((quiet.response.as_str(), quiet.is_error), ("ok", false));

    let moved = answer("G28", "idle", Outcome::StateChanged { message: "x".into() }, "t").entry.unwrap();
    assert_eq!((moved.response.as_str(), moved.is_error), (STATE_CHANGED, true));

    let refused = answer("G28", "idle", Outcome::Refused { message: "No such printer.".into() }, "t");
    assert_eq!(refused.entry.unwrap().response, "No such printer.");

    let card = Card { title: "Confirm: gcode".into(), what_happens: "Send it.".into(), why_risky: "Because.".into() };
    let asked = answer("M112", "printing", Outcome::NeedsConfirm { token: "tok".into(), card: card.clone(), expires_in_s: 60 }, "t");
    assert!(asked.entry.is_none(), "a card adds no history line until it is answered");
    let p = asked.card.unwrap();
    assert_eq!((p.line.as_str(), p.expect_state.as_str(), p.token.as_str()), ("M112", "printing", "tok"));
    assert_eq!(p.card, card, "the card is the hub's, word for word");

    let no = declined("M112", "t");
    assert_eq!((no.response.as_str(), no.is_error), (DECLINED, true));
}

/// THE SCREEN SENDS ONLY ON A PRESS. A Rust test cannot type into the webview, so this is a tripwire over the
/// screen's source, and says what it cannot see: it holds `Console.tsx` to ONE call of `api.consoleSend`, inside the
/// function named `send`, and the input's change handler to setting the text and nothing else. A send wired into
/// `onChange` (or a second call site) fails it; a send reached by some other route this scan does not know is not seen.
#[test]
fn the_console_screen_has_one_send_and_typing_only_sets_the_text() {
    let src = include_str!("../../../src/Console.tsx");
    assert_eq!(src.matches("api.consoleSend(").count(), 1, "Console.tsx must call api.consoleSend in exactly one place");
    let send_fn = src.find("const send = async").expect("the one send function");
    let call = src.find("api.consoleSend(").unwrap();
    let next_fn = src[send_fn + 1..].find("\n  const ").map(|i| i + send_fn + 1).unwrap_or(src.len());
    assert!(call > send_fn && call < next_fn, "api.consoleSend must be inside `send`");
    let changes: Vec<&str> = src.lines().filter(|l| l.contains("onChange=")).collect();
    assert_eq!(changes, ["          onChange={(e) => setText(e.target.value)}"], "typing must only set the text");
}
