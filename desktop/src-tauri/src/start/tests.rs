use super::*;
use serde_json::json;

/// The measured twelve-tool paddle file: the hub asks about tools 1, 4 and 8 only.
fn paddle() -> Value {
    json!({
        "file": "Blocky Paddle_PLA_5h35m.gcode", "tool_count": 12, "head_count": 4, "needs_mapping": true,
        "suggestion_basis": "your_answer",
        "heads": [
            {"head": 0, "colour_hex": "#000000", "type": "PLA", "name": "Black PLA", "empty": false},
            {"head": 1, "colour_hex": "#FFFFFF", "type": "PLA", "empty": false},
            {"head": 2, "colour_hex": "#FF0000", "type": "PLA", "empty": true},
            {"head": 3, "colour_hex": "#00AEEF", "type": "PETG", "empty": false}
        ],
        "tools": [
            {"tool": 1, "needs_colour_hex": "#FFFFFF", "needs_type": "PLA", "suggested_head": 1,
             "suggestion_match": {"band": "identical", "phrase": "Same colour"}, "suggestion_exact": true,
             "suggestion_note": "You chose head 2 for this file in Make.",
             "heads": [{"head": 1, "match": {"band": "identical", "phrase": "Same colour"}},
                       {"head": 3, "match": {"band": "look", "phrase": "Worth a look"}, "material_differs": true, "note": "Head 4 holds PETG; this file wants PLA."}]},
            {"tool": 4, "needs_colour_hex": "#00AEEF", "suggested_head": 3, "suggestion_exact": true, "heads": []},
            {"tool": 8, "needs_colour_hex": "#222222", "suggested_head": null, "heads": [{"head": 2, "empty": true}]}
        ]
    })
}

// ------------------------------------------------------------------------------------------ the body

/// The phone's `StartFlow.request(path:mapping:nil)` encodes to exactly this (`testNeedsMappingFalseStartsWithNoMappingArg`:
/// args is `["file": "a.gcode"]` and the body has no `mapping`; `confirm_token` is nil and so absent).
#[test]
fn the_single_colour_body_is_the_phones() {
    let s = Session {
        printer_id: "u1".into(),
        path: "a.gcode".into(),
        expect_state: "idle".into(),
        row_tools: vec![],
        colour_screen: false,
        proposal_id: None,
        phase: Phase::Open,
    };
    let args = s.args(&[Some(2)]).unwrap();
    assert_eq!(controls::request_body("start", &args, "idle", None), json!({"action": "start", "args": {"file": "a.gcode"}, "expect_state": "idle"}));
}

/// The phone's `testTheRowsAskedAboutAreSentAlongsideTheMapping`: `mapping [1,3,0]`, `tools [1,4,8]` for the paddle file.
/// MAPPING IS POSITIONAL AGAINST THE ROWS: the i-th head answers the i-th row, whatever its tool number.
#[test]
fn the_mapped_body_is_the_phones_and_positional_against_the_rows() {
    let t = file_tools(&paddle());
    assert!(needs_colour_screen(&t));
    let s = Session {
        printer_id: "u1".into(),
        path: "paddle.gcode".into(),
        expect_state: "idle".into(),
        row_tools: t.tools.iter().map(|r| r.tool).collect(),
        colour_screen: true,
        proposal_id: None,
        phase: Phase::Open,
    };
    assert_eq!(s.row_tools, [1, 4, 8]);
    let args = s.args(&[Some(1), Some(3), Some(0)]).unwrap();
    assert_eq!(
        controls::request_body("start", &args, "idle", None),
        json!({"action": "start", "args": {"file": "paddle.gcode", "mapping": [1, 3, 0], "tools": [1, 4, 8]}, "expect_state": "idle"})
    );
    // A gap is not sent at all.
    assert_eq!(s.args(&[Some(1), None, Some(0)]).unwrap_err(), PICK_EVERY_HEAD);
    assert_eq!(s.args(&[Some(1), Some(3)]).unwrap_err(), PICK_EVERY_HEAD, "one answer per row, no fewer");
}

#[test]
fn tools_never_travel_without_a_mapping() {
    assert_eq!(start_args("x.gcode", None, Some(&[0, 1])), json!({"file": "x.gcode"}));
}

// ------------------------------------------------------------------------------------------ the read

#[test]
fn the_pre_start_read_decides_the_screen_as_the_phone_does() {
    assert!(!needs_colour_screen(&file_tools(&json!({"file": "a.gcode"}))), "a missing flag starts as before");
    assert!(!needs_colour_screen(&file_tools(&json!({"needs_mapping": true, "tools": []}))), "nothing to ask about");
    assert!(!needs_colour_screen(&file_tools(&json!({"needs_mapping": false, "tools": [{"tool": 0}]}))));
    // One unreadable row means NO rows (Swift's try? on the whole array), never a shifted subset.
    let broken = file_tools(&json!({"needs_mapping": true, "tools": [{"tool": 0}, {"needs_colour_hex": "#fff"}]}));
    assert!(broken.tools.is_empty() && !needs_colour_screen(&broken));
}

#[test]
fn the_colour_rows_are_prefilled_with_the_hubs_suggestion_and_carry_its_words() {
    let t = file_tools(&paddle());
    let r = rows(&t);
    assert_eq!(r.iter().map(|x| x.tool).collect::<Vec<_>>(), [1, 4, 8], "the hub's order");
    assert_eq!(r.iter().map(|x| x.label.as_str()).collect::<Vec<_>>(), ["Colour 1 needs", "Colour 2 needs", "Colour 3 needs"]);
    assert_eq!(r.iter().map(|x| x.suggested_head).collect::<Vec<_>>(), [Some(1), Some(3), None]);
    assert_eq!(r[0].suggestion_note.as_deref(), Some("You chose head 2 for this file in Make."));
    assert_eq!(r[0].choices.iter().map(|c| c.label.as_str()).collect::<Vec<_>>(), ["Head 1", "Head 2", "Head 3", "Head 4"]);
    let h1 = &r[0].choices[1];
    assert_eq!((h1.matched.phrase.as_str(), h1.matched.tone), ("Same colour", "good"));
    assert_eq!(h1.detail.as_deref(), Some("PLA"));
    let h4 = &r[0].choices[3];
    assert_eq!((h4.matched.tone, h4.note.as_deref()), ("caution", Some("Head 4 holds PETG; this file wants PLA.")));
    let empty = &r[2].choices[2];
    assert!(empty.empty && empty.swatch.is_none());
    assert_eq!(empty.note.as_deref(), Some(EMPTY_HEAD));
    assert_eq!(r[1].choices[0].matched.phrase, CANNOT_COMPARE);
    assert!(!shares_a_head(&t));
}

// ------------------------------------------------------------------------------------------ the answer

/// MUTATION: make the 409 arm say the app's own sentence instead of the hub's.
#[test]
fn a_refusal_is_the_hubs_words_verbatim_and_a_state_change_ends_the_screen() {
    let (o, p) = outcome(409, &json!({"error": "state_changed", "reason": "The printer changed under you. Nothing was sent.", "expected": "idle", "actual": "printing"}));
    assert_eq!((o.kind, o.words.as_str(), o.finished, p), ("stateChanged", "The printer changed under you. Nothing was sent.", true, Phase::Done));
    let (o, p) = outcome(422, &json!({"error": "unsupported", "reason": "This file uses 3 colours and no head was chosen for them.", "fix": "Pick a head for each colour on the start screen."}));
    assert_eq!(o.words, "This file uses 3 colours and no head was chosen for them. Pick a head for each colour on the start screen.");
    assert_eq!((o.kind, p), ("refused", Phase::Open), "a refusal leaves the screen usable");
    let (o, _) = outcome(200, &json!({"ok": true}));
    assert_eq!((o.kind, o.words.as_str()), ("started", STARTED));
    let (o, p) = outcome(428, &json!({"confirm_token": "tok", "card": {"title": "Start a print", "what_happens": "Start printing a.gcode on u1.", "why_risky": "x"}}));
    assert_eq!(o.card.as_ref().map(|c| c.what_happens.as_str()), Some("Start printing a.gcode on u1."));
    assert!(matches!(p, Phase::Card { token, .. } if token == "tok"));
}

#[test]
fn the_state_line_says_whose_state_it_is() {
    assert!(state_line("idle", true).starts_with("The assistant saw this printer idle."));
    assert!(state_line("idle", false).starts_with("The printer is idle."));
}

#[test]
fn the_state_line_never_says_the_printer_is_complete() {
    assert!(state_line("complete", false).starts_with("The printer is ready (its last print finished)."));
    assert!(state_line("cancelled", false).starts_with("The printer is ready (its last print was stopped)."));
    assert!(state_line("standby", false).starts_with("The printer is ready."));
    assert!(state_line("Printing", false).starts_with("The printer is printing."));
}

#[test]
fn a_printers_files_are_newest_first_and_start_is_offered_only_when_declared() {
    let list = json!([
        {"path": "old.gcode", "name": "old.gcode", "size": 2048, "modified": 100.0},
        {"path": "", "name": "nameless"},
        {"path": "dir/new.gcode", "name": "new.gcode", "size": 3_500_000, "modified": 200.0}
    ]);
    let f = printer_files(&list, true, "idle");
    assert_eq!(f.rows.iter().map(|r| r.path.as_str()).collect::<Vec<_>>(), ["dir/new.gcode", "old.gcode"]);
    assert_eq!(f.rows[0].detail, "3.3 MB");
    // What the screen sorts by, and the hub's kept G-code (none on this list).
    assert_eq!((f.rows[0].size_bytes, f.rows[0].modified_at), (3_500_000, 200.0));
    assert!(f.rows.iter().all(|r| r.layers.is_none()));
    assert!(f.can_start && f.note.is_none());
    assert!(printer_files(&list, false, "idle").note.unwrap().contains("without a Start button"));
    assert!(!printer_files(&list, false, "printing").can_queue, "a printer the hub cannot start never queues");
    for busy in ["printing", "paused"] {
        let f = printer_files(&list, true, busy);
        assert!(!f.can_start, "no Start while {busy}");
        // Real-maker check: busy still queues, so "print again" is never a dead end.
        assert!(f.can_queue, "queueing is offered while {busy}");
        assert_eq!(f.note.as_deref(), Some(BUSY_NOTE_QUEUE));
        assert_eq!(f.rows.len(), 2, "the files are still listed");
    }
}

#[test]
fn a_file_the_hub_keeps_the_gcode_of_offers_its_layers() {
    let list = json!([
        {"path": "tree.gcode", "name": "tree.gcode", "size": 10, "modified": 1.0,
         "kept": {"gcode": {"state": "kept", "path": "/hub/kept/tree.gcode", "name": "tree.gcode"}}},
        {"path": "cube.gcode", "name": "cube.gcode", "size": 10, "modified": 2.0, "kept": {"gcode": {"state": "fetching"}}}
    ]);
    let f = printer_files(&list, true, "idle");
    let tree = f.rows.iter().find(|r| r.path == "tree.gcode").unwrap();
    assert_eq!(tree.layers.as_ref().map(|k| k.path.as_str()), Some("/hub/kept/tree.gcode"));
    assert!(f.rows.iter().find(|r| r.path == "cube.gcode").unwrap().layers.is_none(), "a G-code still coming has no Layers yet");
}
