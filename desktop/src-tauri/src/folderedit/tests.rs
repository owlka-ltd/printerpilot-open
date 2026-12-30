//! What the rename and the trash send and say, asserted on the hub's real bodies and replies
//! (`folder.py` `rename` / `delete`; `hub/tests/test_folder_rename_delete_and_designs.py`).

use super::*;
use serde_json::json;

// MUTATION: send `new_name` or a display name instead of `name`; add a key.
#[test]
fn the_bodies_are_the_hubs_and_carry_the_one_chosen_file_only() {
    assert_eq!(rename_body("/Users/t/PrinterPilot/Robin+Coloured+17cm.3mf", "Robin big"), json!({"path": "/Users/t/PrinterPilot/Robin+Coloured+17cm.3mf", "name": "Robin big"}));
    assert_eq!(trash_body("/Users/t/PrinterPilot/a b.3mf"), json!({"path": "/Users/t/PrinterPilot/a b.3mf"}));
}

// MUTATION: start with the ending in the field / treat a leading dot as an ending.
#[test]
fn the_rename_field_starts_without_the_ending_and_the_sheet_says_the_file_really_is_renamed() {
    assert_eq!(rename_start("Robin.3mf"), "Robin");
    assert_eq!(rename_start("part.gcode.3mf"), "part.gcode");
    assert_eq!(rename_start("noending"), "noending");
    assert_eq!(rename_start(".hidden"), ".hidden");
    assert_eq!(rename_note("Robin.3mf"), "This renames the file in your PrinterPilot folder. The .3mf ending is kept for you.");
    assert_eq!(rename_note("noending"), "This renames the file in your PrinterPilot folder.");
    assert!(!rename_note("a.stl").contains("left exactly as it is"), "the Library's reassurance would be a lie here");
}

// MUTATION: allow blank / unchanged / 201 characters.
#[test]
fn save_is_offered_for_a_real_change_only() {
    assert!(can_rename("Robin big", "Robin.3mf"));
    assert!(!can_rename("   ", "Robin.3mf"));
    assert!(!can_rename("Robin", "Robin.3mf"), "the name it already has");
    assert!(!can_rename(" Robin ", "Robin.3mf"), "trimmed before the comparison");
    assert!(can_rename(&"x".repeat(200), "a.3mf"));
    assert!(!can_rename(&"x".repeat(201), "a.3mf"));
    let s = rename_sheet("Robin.3mf");
    assert_eq!((s.start.as_str(), s.max_length), ("Robin", 200));
    assert_eq!(s.too_long, "That's longer than your Mac will take. Keep it under 200 characters.");
}

// MUTATION: change the question's words or drop the Trash from it.
#[test]
fn the_question_before_a_trash_names_the_file_and_the_trash_in_the_phones_words() {
    let q = trash_question("Robin.3mf");
    assert_eq!(q.title, "Delete Robin.3mf?");
    assert_eq!(q.body, "It goes to your Mac's Trash, so you can put it back from there if you change your mind.");
    assert_eq!((q.yes, q.no), ("Move to Trash", "Keep it"));
}

// MUTATION: read name/path from the request instead of the reply; drop the notes.
#[test]
fn a_rename_reads_the_new_name_and_path_the_hub_sent_and_says_its_note() {
    let ok = json!({"path": "/p/Robin big.3mf", "name": "Robin big.3mf", "renamed": true, "notes": []});
    let e = rename_outcome(Some(200), &ok, "/p/Robin.3mf", "Robin.3mf");
    assert_eq!((e.kind, e.name.as_str(), e.path.as_str(), e.words.as_str()), ("done", "Robin big.3mf", "/p/Robin big.3mf", "Renamed to Robin big.3mf."));
    let noted = json!({"path": "/p/x.3mf", "name": "x.3mf", "renamed": true, "notes": ["Your Library could not be updated, so it still shows the old name."]});
    assert_eq!(rename_outcome(Some(200), &noted, "/p/a.3mf", "a.3mf").words, "Your Library could not be updated, so it still shows the old name.");
    let same = json!({"path": "/p/a.3mf", "name": "a.3mf", "renamed": false, "notes": []});
    assert_eq!(rename_outcome(Some(200), &same, "/p/a.3mf", "a.3mf").words, "a.3mf already has that name. Nothing changed.");
    // A 200 the app cannot read is never reported as a rename it cannot point at.
    let e = rename_outcome(Some(200), &json!({}), "/p/a.3mf", "a.3mf");
    assert_eq!((e.kind, e.path.as_str()), ("problem", "/p/a.3mf"));
}

// MUTATION: say "deleted"; ignore the hub's note; move the row for a failure.
#[test]
fn a_trash_says_where_the_file_went_in_the_hubs_words_and_never_just_deleted() {
    let ok = json!({"deleted": true, "name": "a.3mf", "path": "/p/a.3mf", "trashed": true, "where": "/Users/t/.Trash/a.3mf",
                    "note": "a.3mf is in your Mac's Trash. Empty the Trash to remove it for good, or drag it back if you did not mean to.", "notes": []});
    let e = trash_outcome(Some(200), &ok, "/p/a.3mf", "a.3mf");
    assert_eq!(e.kind, "done");
    assert!(e.words.starts_with("a.3mf is in your Mac's Trash. Empty the Trash"), "{}", e.words);
    assert!(!e.words.to_lowercase().contains("deleted"));
    let held = json!({"deleted": true, "name": "a.3mf", "path": "/p/a.3mf", "trashed": false, "note": "a.3mf was moved to /h. It is not deleted."});
    assert_eq!(trash_outcome(Some(200), &held, "/p/a.3mf", "a.3mf").words, "a.3mf was moved to /h. It is not deleted.");
    assert_eq!(trash_outcome(Some(200), &json!({"deleted": true}), "/p/a.3mf", "a.3mf").words, "a.3mf is in your Mac's Trash.");
}

// MUTATION: make a failure read as done; lose the hub's reason or fix; merge unreachable with refused.
#[test]
fn a_failure_says_what_did_not_happen_in_the_hubs_words_where_it_gave_any() {
    let taken = json!({"reason": "A file called Robin big.3mf is already in your PrinterPilot folder.", "fix": "Pick another name. Robin.3mf was not changed."});
    let e = rename_outcome(Some(409), &taken, "/p/Robin.3mf", "Robin.3mf");
    assert_eq!(e.kind, "problem");
    assert_eq!(e.words, "A file called Robin big.3mf is already in your PrinterPilot folder. Pick another name. Robin.3mf was not changed.");
    assert_eq!((e.name.as_str(), e.path.as_str()), ("Robin.3mf", "/p/Robin.3mf"), "a refused rename leaves the row as it was");
    assert_eq!(edit_problem(None, &Value::Null, "rename", "a.3mf"), "Couldn't reach your hub, so a.3mf was not renamed.");
    assert_eq!(edit_problem(None, &Value::Null, "delete", "a.3mf"), "Couldn't reach your hub, so a.3mf was not deleted.");
    assert_eq!(edit_problem(Some(404), &Value::Null, "delete", "a.3mf"), "Your hub can't delete files yet. Update the PrinterPilot hub on your Mac.");
    assert_eq!(edit_problem(Some(500), &Value::Null, "rename", "a.3mf"), "Your hub didn't rename a.3mf. Try it again.");
    let gone = json!({"reason": "That file is not in your PrinterPilot folder.", "fix": ""});
    assert_eq!(trash_outcome(Some(404), &gone, "/p/a.3mf", "a.3mf").words, "That file is not in your PrinterPilot folder.");
    assert_eq!(trash_outcome(Some(500), &json!({}), "/p/a.3mf", "a.3mf").kind, "problem");
}
