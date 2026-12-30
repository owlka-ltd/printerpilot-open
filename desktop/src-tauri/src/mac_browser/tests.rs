//! `mac_browser.rs` against the hub's REAL answers (`tests/fixtures/mac_browser_wire.json`, made by
//! `scripts/make-mac-browser-fixture.py` from the hub's own `FileBrowser` and `FolderService`). Each MUTANT line names a break
//! that turns the test beside it red.

use super::*;
use chrono::TimeZone;
use serde_json::json;

fn wire() -> Value {
    serde_json::from_str(include_str!("../../tests/fixtures/mac_browser_wire.json")).unwrap()
}

fn body(w: &Value, key: &str) -> Value {
    w[key]["body"].clone()
}

fn now() -> DateTime<Utc> {
    Utc.with_ymd_and_hms(2025, 9, 19, 20, 0, 0).unwrap()
}

fn places() -> Vec<Place> {
    places_view(&body(&wire(), "places")).unwrap().places
}

fn names(rows: &[Row]) -> Vec<&str> {
    rows.iter().map(|r| r.name.as_str()).collect()
}

/// The production code of a source file with its comments taken out: what actually runs, and the sentences it says.
fn code_only(src: &str) -> String {
    src.split("#[cfg(test)]").next().unwrap().lines().filter(|l| !l.trim_start().starts_with("//")).collect::<Vec<_>>().join("\n")
}

fn place(id: &str, kind: &str, path: &str) -> Value {
    json!({"id": id, "name": id, "kind": kind, "path": path})
}

// ------------------------------------------------------------------------------------- places

/// The hub lists its places with the PrinterPilot folder first; the screen draws it first however they arrive.
/// MUTANT: build the sections in the hub's order without lifting the folder out (send it last and it is drawn last).
#[test]
fn the_printerpilot_folder_is_the_top_section_whatever_order_the_hub_sent() {
    let shuffled = json!({"places": [place("home", "folder", "/h"), place("dropbox", "cloud", "/h/Dropbox"), place("printerpilot", "folder", "/h/PrinterPilot")]});
    let v = places_view(&shuffled).unwrap();
    let titles: Vec<&str> = v.sections.iter().map(|s| s.title.as_str()).collect();
    assert_eq!(titles, ["Your PrinterPilot folder", "On your Mac", "Cloud drives on your Mac"]);
    assert_eq!(v.sections[0].places[0].id, "printerpilot");
    assert_eq!(v.sections[0].note.as_deref(), Some(FOLDER_NOTE));
    assert_eq!(v.sections[1].places.iter().map(|p| p.id.as_str()).collect::<Vec<_>>(), ["home"], "the folder is not listed twice");
    assert!(v.sections[2].places[0].cloud);
}

#[test]
fn the_hubs_real_places_come_through_in_order_with_the_cloud_drive_apart() {
    let v = places_view(&body(&wire(), "places")).unwrap();
    let ids = |s: usize| v.sections[s].places.iter().map(|p| p.id.as_str()).collect::<Vec<_>>();
    assert_eq!(ids(0), ["printerpilot"]);
    assert_eq!(ids(1), ["desktop", "downloads", "documents", "home"]);
    assert_eq!(ids(2), ["dropbox"]);
    assert_eq!(v.places.len(), 6);
    // Dropbox was found, so only the other three are said to be missing, in words.
    assert_eq!(
        v.sections[2].note.as_deref(),
        Some("No folder for Google Drive, OneDrive or iCloud Drive was found on your Mac. A drive shows up here only when its app is installed on the Mac and syncing.")
    );
}

/// Absence is said, never a silently shorter list. MUTANT: return `None` when nothing is missing only by accident (drop the
/// service match) and a second Google Drive (`gdrive-2`) is read as a different service.
#[test]
fn missing_cloud_drives_are_named_and_a_full_set_says_nothing() {
    let p = |id: &str| Place { id: id.into(), name: id.into(), path: format!("/h/{id}"), cloud: true };
    assert_eq!(missing_cloud_note(&[]).as_deref(), Some("No cloud drive folder was found on your Mac. A drive shows up here only when its app is installed on the Mac and syncing."));
    assert_eq!(missing_cloud_note(&[p("gdrive"), p("dropbox"), p("onedrive"), p("icloud")]), None);
    assert_eq!(missing_cloud_note(&[p("gdrive"), p("gdrive-2"), p("dropbox"), p("onedrive"), p("icloud")]), None, "a second Google Drive is still Google Drive");
    assert!(missing_cloud_note(&[p("gdrive"), p("dropbox"), p("icloud")]).unwrap().starts_with("No folder for OneDrive was found"));
}

#[test]
fn places_not_in_the_expected_shape_are_an_error_in_words() {
    assert!(places_view(&json!("nope")).unwrap_err().contains("could not be read"));
    assert_eq!(places_view(&json!({})).unwrap().places.len(), 0, "a hub that sends none shows none, with the cloud note");
}

// ------------------------------------------------------------------------------------- a folder

#[test]
fn the_hubs_real_folder_lists_folders_first_and_dims_what_the_caller_refuses() {
    let w = wire();
    let v = folder_view(&body(&w, "list_downloads"), &places(), &[], now()).unwrap();
    assert_eq!(names(&v.rows), ["Empty", "Wyverns", "benchy.stl", "Dragon Egg.3mf", "notes.txt", "plain.gcode", "sv08.gcode"]);
    let by = |n: &str| v.rows.iter().find(|r| r.name == n).unwrap();
    assert!(by("Wyverns").tappable && !by("Wyverns").dimmed && !by("Wyverns").wants_picture);
    assert!(by("sv08.gcode").tappable && by("sv08.gcode").wants_picture);
    // A text file is shown, dimmed, and cannot be chosen: the folder still looks like the folder.
    assert!(!by("notes.txt").tappable && by("notes.txt").dimmed && !by("notes.txt").wants_picture);
    assert!(by("notes.txt").detail.as_deref().unwrap().starts_with("11 bytes"), "{:?}", by("notes.txt").detail);
    assert_eq!(v.empty, None);
    assert_eq!(v.name, "Downloads");
    assert_eq!(v.sorts.iter().map(|s| s.id.as_str()).collect::<Vec<_>>(), ["name", "date"]);
}

/// The caller decides what it can use; the rest stays visible but dimmed. MUTANT: ignore `accepts` and accept every model.
#[test]
fn a_caller_that_only_takes_gcode_sees_the_other_models_dimmed() {
    let w = wire();
    let v = folder_view(&body(&w, "list_downloads"), &places(), &["gcode".to_string()], now()).unwrap();
    let by = |n: &str| v.rows.iter().find(|r| r.name == n).unwrap();
    assert!(by("plain.gcode").tappable);
    assert!(by("Dragon Egg.3mf").dimmed && !by("Dragon Egg.3mf").tappable);
    assert!(by("benchy.stl").dimmed);
    assert!(by("Empty").tappable, "a folder can always be opened");
}

#[test]
fn small_files_are_sized_in_bytes_not_zero_kilobytes() {
    assert_eq!(size_words(0), "Zero KB");
    assert_eq!(size_words(1), "1 byte");
    assert_eq!(size_words(11), "11 bytes");
    assert_eq!(size_words(2_400_000), "2.4 MB");
}

#[test]
fn a_detail_line_has_the_size_and_how_long_ago() {
    let listing = json!({"path": "/h/Downloads", "name": "Downloads", "parent": "/h", "truncated": false, "entries": [
        {"name": "a.3mf", "path": "/h/Downloads/a.3mf", "is_dir": false, "is_model": true, "kind": "3mf", "size": 2_400_000, "modified": "2025-09-19T19:00:00Z"},
        {"name": "b.stl", "path": "/h/Downloads/b.stl", "is_dir": false, "is_model": true, "kind": "stl"},
    ]});
    let v = folder_view(&listing, &[], &[], now()).unwrap();
    assert_eq!(v.rows[0].detail.as_deref(), Some("2.4 MB · 1 hr. ago"));
    assert_eq!(v.rows[1].detail, None, "a row with no size and no date says nothing, not a placeholder");
}

#[test]
fn the_breadcrumb_walks_from_the_place_and_back_goes_up_only_inside_it() {
    let w = wire();
    let ps = places();
    let v = folder_view(&body(&w, "list_wyverns"), &ps, &[], now()).unwrap();
    assert_eq!(v.crumbs.iter().map(|c| c.name.as_str()).collect::<Vec<_>>(), ["Downloads", "Wyverns"]);
    assert_eq!(v.crumbs[0].path, ps.iter().find(|p| p.id == "downloads").unwrap().path);
    assert_eq!(v.crumbs[1].path, v.path);
    assert_eq!(v.up.as_deref(), Some(v.crumbs[0].path.as_str()), "Back goes up one folder");
    // At the top of a place, Back returns to the list of places.
    let top = folder_view(&body(&w, "list_downloads"), &ps, &[], now()).unwrap();
    assert_eq!(top.crumbs.len(), 1);
    // Downloads is itself a place (and sits inside Home, which is another): the most specific wins, and from the top of it
    // Back returns to the list of places, not up into Home.
    assert_eq!(top.up, None);
}

/// A folder inside two places belongs to the most specific one. MUTANT: take the first place that contains it (Home).
#[test]
fn the_most_specific_place_names_the_folder() {
    let ps = vec![
        Place { id: "home".into(), name: "Home".into(), path: "/h".into(), cloud: false },
        Place { id: "downloads".into(), name: "Downloads".into(), path: "/h/Downloads".into(), cloud: false },
        Place { id: "other".into(), name: "Other".into(), path: "/h/DownloadsExtra".into(), cloud: false },
    ];
    assert_eq!(place_containing("/h/Downloads/Wyverns", &ps).unwrap().id, "downloads");
    assert_eq!(place_containing("/h/DownloadsExtra", &ps).unwrap().id, "other", "a longer name that merely starts the same is not inside");
    assert_eq!(place_containing("/elsewhere", &ps), None);
    assert_eq!(breadcrumb("Home", "/h/", "/h/a/b").iter().map(|c| c.path.as_str()).collect::<Vec<_>>(), ["/h", "/h/a", "/h/a/b"]);
    assert!(breadcrumb("Home", "/h", "/other").is_empty());
}

#[test]
fn an_empty_folder_and_a_truncated_one_say_so() {
    let w = wire();
    let v = folder_view(&body(&w, "list_empty"), &places(), &[], now()).unwrap();
    assert!(v.rows.is_empty());
    assert_eq!(v.empty.as_deref(), Some("Nothing in this folder."));
    let big = json!({"path": "/h/x", "name": "x", "parent": null, "entries": [], "truncated": true});
    assert_eq!(folder_view(&big, &[], &[], now()).unwrap().truncated.as_deref(), Some(TRUNCATED_NOTE));
}

// ------------------------------------------------------------------------------------- order and search

fn rows3() -> Vec<Row> {
    let listing = json!({"path": "/h/x", "name": "x", "parent": null, "truncated": false, "entries": [
        {"name": "10x_big.3mf", "path": "/h/x/10x_big.3mf", "is_dir": false, "is_model": true, "kind": "3mf", "size": 1, "modified": "2025-08-28T10:00:00Z"},
        {"name": "9x_small.3mf", "path": "/h/x/9x_small.3mf", "is_dir": false, "is_model": true, "kind": "3mf", "size": 1, "modified": "2025-09-16T10:00:00Z"},
        {"name": "Zed", "path": "/h/x/Zed", "is_dir": true, "is_model": false, "modified": "2025-07-29T10:00:00Z"},
        {"name": "notes.txt", "path": "/h/x/notes.txt", "is_dir": false, "is_model": false, "size": 1},
    ]});
    folder_view(&listing, &[], &[], now()).unwrap().rows
}

/// MUTANT: a plain text compare puts "10x" above "9x"; sort folders in with files and Zed leaves the top.
#[test]
fn name_order_is_folders_first_then_numbers_as_numbers() {
    let a = arrange(rows3(), "name", "");
    assert_eq!(names(&a.rows), ["Zed", "9x_small.3mf", "10x_big.3mf", "notes.txt"]);
}

/// MUTANT: sort oldest first; or let an undated row float to the top.
#[test]
fn date_order_is_newest_first_with_undated_last_and_folders_still_first() {
    let a = arrange(rows3(), "date", "");
    assert_eq!(names(&a.rows), ["Zed", "9x_small.3mf", "10x_big.3mf", "notes.txt"]);
    let mut flipped = rows3();
    flipped.iter_mut().find(|r| r.name == "10x_big.3mf").unwrap().modified = Some("2025-09-18T10:00:00Z".into());
    assert_eq!(names(&arrange(flipped, "date", "").rows), ["Zed", "10x_big.3mf", "9x_small.3mf", "notes.txt"]);
}

/// MUTANT: match case-sensitively, or leave the empty sentence out.
#[test]
fn search_ignores_case_and_an_empty_result_says_what_was_typed() {
    let a = arrange(rows3(), "name", "  BIG ");
    assert_eq!(names(&a.rows), ["10x_big.3mf"]);
    assert_eq!(a.empty, None);
    let none = arrange(rows3(), "name", "zzz");
    assert!(none.rows.is_empty());
    assert_eq!(none.empty.as_deref(), Some("Nothing here matches \"zzz\"."));
}

// ------------------------------------------------------------------------------------- choosing a file

#[test]
fn a_file_from_outside_the_folder_asks_where_it_should_live_with_the_hubs_consequences() {
    let w = wire();
    let path = "/h/Downloads/Dragon Egg.3mf";
    let Resolution::Ask { question: q } = resolution(&body(&w, "open_ask"), path, "Dragon Egg.3mf") else { panic!("must ask") };
    assert_eq!(q.name, "Dragon Egg.3mf");
    assert_eq!(q.title, "Where should it live?");
    assert_eq!(q.intro, "This file is not in your PrinterPilot folder. What should happen to it?");
    assert_eq!(q.options.iter().map(|o| o.choice.as_str()).collect::<Vec<_>>(), ["move", "copy", "leave"]);
    assert_eq!(q.options[1].title, "Put a copy in your PrinterPilot folder");
    assert!(q.options[0].consequence.starts_with("The file leaves Downloads"), "the hub's words, unchanged: {}", q.options[0].consequence);
    assert!(q.footer.contains("Make tab") && q.not_now == "Not now");
    assert_eq!(q.note, None);
}

/// MUTANT: treat any decision but `ask` as a question, or ignore `path` (work on the file where it was).
#[test]
fn a_file_already_in_the_folder_or_answered_before_is_used_where_the_hub_says() {
    let w = wire();
    let r = resolution(&body(&w, "open_remembered"), "/h/Downloads/Dragon Egg.3mf", "Dragon Egg.3mf");
    let Resolution::Use { path, name } = r else { panic!("remembered must be used") };
    assert!(path.ends_with("/PrinterPilot/Dragon Egg.3mf"), "the copy in the folder, not the original: {path}");
    assert_eq!(name, "Dragon Egg.3mf");
    // The hub's own wording for a repeat question is shown.
    let again = json!({"decision": "ask", "path": "/h/a.3mf", "name": "a.3mf", "note": "You chose to copy this before, but that file is not there now, so you are being asked again.", "options": []});
    let Resolution::Ask { question } = resolution(&again, "/h/a.3mf", "a.3mf") else { panic!() };
    assert!(question.note.unwrap().starts_with("You chose to copy"));
}

#[test]
fn a_choice_this_app_does_not_know_is_not_offered() {
    let odd = json!({"decision": "ask", "path": "/h/a.3mf", "name": "a.3mf", "options": [
        {"choice": "delete", "title": "Delete it", "consequence": "x"}, {"choice": "leave", "title": "Leave it where it is", "consequence": "y"}]});
    let Resolution::Ask { question } = resolution(&odd, "/h/a.3mf", "a.3mf") else { panic!() };
    assert_eq!(question.options.len(), 1);
    assert_eq!(question.options[0].choice, "leave");
}

#[test]
fn an_answer_carries_where_the_file_is_now_and_the_hubs_notes() {
    let w = wire();
    let AnswerOutcome::Done { path, name, notes } = answer_outcome(&body(&w, "choose_copy"), "/h/Downloads/Dragon Egg.3mf", "Dragon Egg.3mf") else { panic!() };
    assert!(path.ends_with("/PrinterPilot/Dragon Egg.3mf"));
    assert_eq!(name, "Dragon Egg.3mf");
    assert!(notes.is_empty());
    let clash = json!({"path": "/h/PrinterPilot/a (2).3mf", "name": "a (2).3mf", "notes": ["A file called a.3mf was already in the folder, so this one was saved as a (2).3mf. Nothing was replaced."]});
    let AnswerOutcome::Done { name, notes, .. } = answer_outcome(&clash, "/h/a.3mf", "a.3mf") else { panic!() };
    assert_eq!(name, "a (2).3mf", "the file's new name, not the one the row had");
    assert_eq!(notes.len(), 1);
}

// ------------------------------------------------------------------------------------- what the screen is told, and what it is never told

#[test]
fn the_choices_are_exactly_the_hubs_three() {
    assert_eq!(CHOICES, ["move", "copy", "leave"]);
}

/// The browser reads the hub's Mac, never the computer the app runs on (which may be a Windows PC). It has no filesystem
/// access at all: a path in it can only have come from the hub. MUTANT: add a `std::fs` read, a `read_dir` or a dialog to
/// this file.
#[test]
fn this_file_never_reads_the_local_disk() {
    let production = code_only(include_str!("../mac_browser.rs"));
    for banned in ["std::fs", "fs::", "read_dir", "File::open", "tauri_plugin_dialog", "dirs::", "env::home_dir", "std::env::var(\"HOME\")"] {
        assert!(!production.contains(banned), "mac_browser.rs must not touch this computer's disk: found {banned}");
    }
    let hub_src = code_only(include_str!("../hub/browse.rs"));
    for banned in ["std::fs", "read_dir", "File::open"] {
        assert!(!hub_src.contains(banned), "hub/browse.rs must not touch this computer's disk: found {banned}");
    }
}

/// Every sentence this file adds is true on a Windows PC: the hub's computer is "your Mac"; this one is "this computer".
#[test]
fn the_words_call_the_hubs_computer_your_mac_and_never_this_one_this_mac() {
    let production = code_only(include_str!("../mac_browser.rs"));
    assert!(!production.contains("this Mac"));
    for s in [OLD_HUB_PLACES, OLD_HUB_ANSWER, FOLDER_NOTE, PLACES_UNAVAILABLE_TITLE] {
        assert!(!s.contains("this Mac"), "{s}");
    }
}

#[test]
fn a_hub_refusal_is_quoted_in_the_hubs_words_and_a_dropped_connection_is_not_turned_into_one() {
    let refused = HubError::Refused { status: 403, reason: "That folder is not one the hub shares.".into(), fix: Some("Only your home folder and your cloud-sync folders can be browsed.".into()), rejected: vec![], retry_after_s: None };
    assert_eq!(said(refused).unwrap(), "That folder is not one the hub shares. Only your home folder and your cloud-sync folders can be browsed.");
    assert!(said(HubError::NotPaired).is_err(), "not being signed in is the app's business, not a message on the browser");
    assert!(said(HubError::HubSilent("x".into())).is_err());
}

#[test]
fn the_hubs_real_refusals_have_the_shape_the_message_reads() {
    let w = wire();
    for (key, status, reason) in [("list_not_shared", 403, "That folder is not one the hub shares."), ("list_gone", 404, "That folder is not there any more.")] {
        assert_eq!(w[key]["status"], status);
        let e = hub::refusal(status as u16, w[key]["body"].to_string().as_bytes());
        assert!(e.to_string().starts_with(reason), "{e}");
        assert!(!hub::is_route_missing(&e), "a refusal with a reason is not an old hub");
    }
}
