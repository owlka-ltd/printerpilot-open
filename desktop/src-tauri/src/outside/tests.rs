//! The tray words, the badge decision, the drop decision and the link routing. Each test that guards a rule one edit
//! could break names that edit in a `MUTANT:` line. Nothing here shows a tray, sets a badge or registers a scheme.

use super::*;
use serde_json::{json, Value};

fn now() -> chrono::DateTime<chrono::Utc> {
    chrono::DateTime::parse_from_rfc3339("2025-09-28T20:00:00Z").unwrap().with_timezone(&chrono::Utc)
}

fn printer(v: Value) -> Printer {
    serde_json::from_value(v).unwrap()
}

fn printing(id: &str, name: &str, state: &str, progress: f64) -> Printer {
    printer(json!({
        "id": id, "name": name, "online": true, "state": state,
        "job": {"file": "Dragon_Wing.gcode", "progress": progress, "layer": 46, "total_layers": 109, "eta_at": "2025-09-28T21:12:00Z"}
    }))
}

fn idle(id: &str) -> Printer {
    printer(json!({"id": id, "name": "Snapmaker U1", "online": true, "state": "idle"}))
}

// ------------------------------------------------------------------------------------------------ tray

/// MUTANT: dropping the `.filter(|c| c.running)` lists the idle printer too.
#[test]
fn the_tray_lists_only_printers_that_are_printing_or_paused_in_the_cards_words() {
    let ps = vec![printing("sv08", "SV08 Max", "printing", 0.42), idle("u1"), printing("a1", "A1", "paused", 0.5)];
    let m = tray_menu(Some(&ps), now());
    let texts: Vec<&str> = m.rows.iter().map(|r| r.text.as_str()).collect();
    assert_eq!(texts, vec!["SV08 Max · 42% · 1h 12m left", "A1 · Paused · 50% · 1h 12m left"]);
    assert_eq!(m.rows[0].id, "printer:sv08");
    assert!(m.note.is_none());
    // The same words the Printers card shows for the same printer.
    let card = status::card_at(&ps[0], now(), status::Group::Ready);
    assert!(m.rows[0].text.contains(card.eta_text.as_deref().unwrap()));
    assert!(m.rows[0].text.contains(&format!("{}%", card.percent.unwrap())));
}

#[test]
fn an_offline_printer_that_was_printing_is_not_listed_as_running() {
    let p = printer(json!({"id": "x", "name": "X", "online": false, "state": "printing", "job": {"progress": 0.3}}));
    assert!(tray_menu(Some(&[p]), now()).rows.is_empty());
}

#[test]
fn a_print_with_no_percent_or_eta_is_still_listed_by_name() {
    let p = printer(json!({"id": "x", "name": "Plain", "online": true, "state": "printing"}));
    assert_eq!(tray_menu(Some(&[p]), now()).rows[0].text, "Plain");
}

#[test]
fn nothing_printing_and_an_unreachable_hub_are_said_in_words_not_left_blank() {
    let m = tray_menu(Some(&[idle("u1")]), now());
    assert!(m.rows.is_empty());
    assert_eq!(m.note.as_deref(), Some(NOTHING_PRINTING));
    assert_eq!(m.tooltip, "PrinterPilot: no printer is printing");
    let m = tray_menu(None, now());
    assert_eq!(m.note.as_deref(), Some(HUB_UNREACHABLE));
}

#[test]
fn the_tooltip_counts_the_prints() {
    let one = tray_menu(Some(&[printing("a", "A", "printing", 0.1)]), now());
    assert_eq!(one.tooltip, "PrinterPilot: 1 print running");
    let two = tray_menu(Some(&[printing("a", "A", "printing", 0.1), printing("b", "B", "printing", 0.1)]), now());
    assert_eq!(two.tooltip, "PrinterPilot: 2 prints running");
}

/// MUTANT: reading the id without its prefix, or not stripping it, opens the wrong printer (or none).
#[test]
fn a_menu_click_means_open_the_window_or_open_that_printer_and_nothing_else() {
    assert_eq!(tray_click("open"), Some(TrayClick::OpenWindow));
    assert_eq!(tray_click("printer:sv08"), Some(TrayClick::Printer("sv08".into())));
    // An id with its own colon keeps it.
    assert_eq!(tray_click("printer:AB:12+3"), Some(TrayClick::Printer("AB:12+3".into())));
    assert_eq!(tray_click("printer:"), None);
    assert_eq!(tray_click("quit"), Some(TrayClick::Quit), "the tray's Quit quits for real");
    assert_eq!(tray_click("exit"), None);
    // The row the tray built round-trips to the printer it names.
    let m = tray_menu(Some(&[printing("sv08", "SV08 Max", "printing", 0.4)]), now());
    assert_eq!(tray_click(&m.rows[0].id), Some(TrayClick::Printer("sv08".into())));
}

#[test]
fn the_poll_interval_never_goes_below_five_seconds() {
    assert!(MIN_POLL_SECS >= 5);
    assert!(POLL_SECS >= MIN_POLL_SECS);
}

// ------------------------------------------------------------------------------------------------ badge

/// MUTANT: `unread > 0` becoming `unread >= 0` shows a "0" badge or a permanent dot.
#[test]
fn the_dock_shows_the_unread_count_and_nothing_at_zero() {
    assert_eq!(badge_for(0), Badge { count: None, overlay_dot: false });
    assert_eq!(badge_for(3), Badge { count: Some(3), overlay_dot: true });
    assert_eq!(badge_for(150).count, Some(150));
}

/// Windows has no numeric badge in Tauri 2. If this is ever flipped, a number has to be drawn first.
#[test]
fn windows_is_stated_to_show_no_count_only_a_dot() {
    assert!(!WINDOWS_SHOWS_COUNT);
    // The overlay carries no number: it is the same dot for 1 and for 99.
    assert_eq!(badge_for(1).overlay_dot, badge_for(99).overlay_dot);
}

#[test]
fn the_overlay_dot_is_a_square_rgba_image_that_is_opaque_in_the_middle_and_clear_in_the_corner() {
    let px = overlay_dot_rgba();
    assert_eq!(px.len() as u32, DOT_SIZE * DOT_SIZE * 4);
    let alpha = |x: u32, y: u32| px[((y * DOT_SIZE + x) * 4 + 3) as usize];
    assert_eq!(alpha(0, 0), 0);
    assert_eq!(alpha(DOT_SIZE / 2, DOT_SIZE / 2), 0xFF);
}

// ------------------------------------------------------------------------------------------------ drop

fn p(s: &str) -> PathBuf {
    PathBuf::from(s)
}

/// MUTANT: adding "zip" or "gcode" to DROP_KINDS makes a drop import a file that may hold anything.
#[test]
fn a_model_file_is_imported_and_the_extension_is_read_case_blind() {
    for name in ["/a/Dragon.STL", "/a/Dragon.3mf", "/a/part.step", "/a/part.STP"] {
        let d = decide_drop(&[p(name)]);
        let want = name.rsplit('/').next().unwrap();
        assert_eq!(d, DropDecision::Import { path: p(name), file_name: want.to_string() }, "{name}");
    }
}

#[test]
fn another_kind_of_file_is_refused_with_a_sentence_and_gcode_points_to_files() {
    let DropDecision::Refuse(s) = decide_drop(&[p("/a/notes.pdf")]) else { panic!("should refuse") };
    assert_eq!(s, "notes.pdf is not a model file. Drop a 3MF, STL or STEP file.");
    let DropDecision::Refuse(s) = decide_drop(&[p("/a/x.gcode")]) else { panic!("should refuse") };
    assert!(s.contains("already sliced") && s.contains("Files"), "{s}");
    assert!(matches!(decide_drop(&[p("/a/archive.zip")]), DropDecision::Refuse(_)));
    assert!(matches!(decide_drop(&[p("/a/noextension")]), DropDecision::Refuse(_)));
}

#[test]
fn two_files_or_none_are_refused_rather_than_importing_one_of_them() {
    assert_eq!(decide_drop(&[p("/a/a.stl"), p("/a/b.stl")]), DropDecision::Refuse(DROP_ONE_AT_A_TIME.into()));
    assert_eq!(decide_drop(&[]), DropDecision::Refuse(DROP_NOTHING.into()));
}

#[test]
fn a_huge_file_is_refused_and_a_folder_is_not_a_file() {
    assert!(size_refusal("a.stl", MAX_DROP_BYTES).is_none());
    assert!(size_refusal("a.stl", MAX_DROP_BYTES + 1).unwrap().contains("too big"));
    assert!(!is_droppable_file(Path::new("/definitely/not/here.stl")));
    assert!(!is_droppable_file(&std::env::temp_dir()));
}

/// The drop goes through the SAME refusal over the relay as "add a file from this computer": there is one door.
#[test]
fn the_drop_uses_the_import_door_that_refuses_over_the_relay() {
    let hub = include_str!("../hub.rs");
    let at = hub.find("pub async fn library_import").expect("library_import");
    assert!(hub[at..at + 600].contains("IMPORT_NEEDS_DIRECT"));
    let shell = include_str!("../desktop_shell.rs");
    assert!(shell.contains("make::import_in("), "the drop must import through make::import_in");
    assert!(!shell.contains("library_import("), "the shell must not reach the upload any other way");
}

// ------------------------------------------------------------------------------------------------ links

/// The phone's link shapes, parsed exactly.
#[test]
fn a_printer_link_opens_that_printer() {
    assert_eq!(route_link("printerpilot://printer?id=sv08"), Action::OpenPrinter { id: "sv08".into() });
    // `printer/?id=` is the phone's "path is empty or /".
    assert_eq!(route_link("printerpilot://printer/?id=sv08"), Action::OpenPrinter { id: "sv08".into() });
    // The scheme and action are case-blind, the id is not.
    assert_eq!(route_link("PrinterPilot://PRINTER?id=Sv08"), Action::OpenPrinter { id: "Sv08".into() });
    // Percent-encoding is decoded; an id the hub minted from a serial with a `+` or `:` still opens.
    assert_eq!(route_link("printerpilot://printer?id=AB%3A12%2B3"), Action::OpenPrinter { id: "AB:12+3".into() });
}

#[test]
fn a_printer_id_that_is_a_path_or_a_control_character_or_given_twice_is_ignored() {
    for bad in [
        "printerpilot://printer?id=../etc",
        "printerpilot://printer?id=a%2Fb",
        "printerpilot://printer?id=a%5Cb",
        "printerpilot://printer?id=a%00b",
        "printerpilot://printer?id=a%0Ab",
        "printerpilot://printer?id=a&id=b",
        "printerpilot://printer?id=",
        "printerpilot://printer",
        "printerpilot://printer/extra?id=a",
    ] {
        assert_eq!(route_link(bad), Action::refused(IGNORED), "{bad}");
    }
    let long = format!("printerpilot://printer?id={}", "a".repeat(129));
    assert_eq!(route_link(&long), Action::refused(IGNORED));
}

/// MUTANT: routing `pair` to anything but a refusal would pair by link.
#[test]
fn a_pairing_link_is_refused_with_a_sentence_whatever_it_carries() {
    for link in ["printerpilot://pair", "printerpilot://pair?payload=abc", "printerpilot://pair?code=ABCD-EFGH-JKMN"] {
        let a = route_link(link);
        assert_eq!(a, Action::refused(PAIR_BY_LINK), "{link}");
    }
    let Action::Notice { text, bad } = route_link("printerpilot://pair?x=1") else { panic!() };
    assert!(bad && text.contains("Show a code for another phone"));
}

#[test]
fn a_model_link_opens_the_library_route_make_has_and_a_web_link_says_it_opens_on_the_phone() {
    assert_eq!(route_link("printerpilot://open?id=abc-123_x.4"), Action::OpenLibrary { id: "abc-123_x.4".into() });
    assert_eq!(route_link("printerpilot://open?id=../x"), Action::refused(IGNORED));
    assert_eq!(route_link("printerpilot://open?id=-lead"), Action::refused(IGNORED));
    assert_eq!(route_link("printerpilot://open?id=a%2Fb"), Action::refused(IGNORED));
    assert_eq!(route_link("printerpilot://open?id=caf%C3%A9"), Action::refused(IGNORED));
    // An import link (review gap 16): the window asks "Add to Library?" about THAT page; nothing is saved by the link.
    let a = route_link("printerpilot://import?url=https%3A%2F%2Fwww.printables.com%2Fmodel%2F1");
    assert_eq!(a, Action::ImportLink { url: "https://www.printables.com/model/1".into() });
}

/// MUTANT: `link_review` accepting http or a home-network host saves a link the phone would refuse; `site_of` reading the
/// raw host names "www.makerworld.com" instead of MakerWorld.
#[test]
fn a_pasted_link_is_reviewed_in_the_phones_words_and_held_to_its_rules() {
    let r = link_review("  https://makerworld.com/en/models/1234-dragon  ").unwrap();
    assert_eq!(r.url, "https://makerworld.com/en/models/1234-dragon");
    assert_eq!(r.site, "MakerWorld");
    assert_eq!(r.known[0], "A link to a page on MakerWorld. No model file has been downloaded.");
    assert_eq!(r.add_button, "Add to Library");
    assert_eq!(site_of("https://www.printables.com/model/1"), "Printables");
    assert_eq!(site_of("https://cults3d.com/en/x"), "cults3d.com");
    for bad in ["http://makerworld.com/x", "https://192.168.50.5/x", "https://user:pw@printables.com/x", "not a link", "https://localhost/x"] {
        assert_eq!(link_review(bad), Err(NOT_A_MODEL_LINK.to_string()), "{bad}");
    }
    let m = bookmark_metadata("desk-1", &r);
    assert_eq!(m, json!({"client_id": "desk-1", "kind": "bookmark", "source_url": "https://makerworld.com/en/models/1234-dragon", "source_site": "MakerWorld"}));
}

#[test]
fn an_import_link_is_held_to_the_phones_rules_before_it_is_even_acknowledged() {
    for bad in [
        "printerpilot://import?url=http%3A%2F%2Fwww.printables.com%2Fx",  // not https
        "printerpilot://import?url=https%3A%2F%2F192.168.50.5%2Fx",        // IPv4 literal
        "printerpilot://import?url=https%3A%2F%2Flocalhost%2Fx",          // no dot
        "printerpilot://import?url=https%3A%2F%2Fprinter.local%2Fx",      // .local
        "printerpilot://import?url=https%3A%2F%2Fu%3Ap%40site.com%2Fx",   // credentials
        "printerpilot://import?url=https%3A%2F%2F%5B%3A%3A1%5D%2Fx",      // IPv6 literal
        "printerpilot://import",
        "printerpilot://import?url=",
    ] {
        assert_eq!(route_link(bad), Action::refused(IGNORED), "{bad}");
    }
}

#[test]
fn anything_else_is_ignored_with_the_phones_sentence() {
    for bad in [
        "https://example.com/",
        "printerpilot://",
        "printerpilot://start?id=a",
        "printerpilot://printer.evil.com?id=a",
        "not a url",
        "",
    ] {
        assert_eq!(route_link(bad), Action::refused(IGNORED), "{bad}");
    }
    assert_eq!(IGNORED, "That link isn't one PrinterPilot can open, so it was ignored.");
    let too_long = format!("printerpilot://printer?id=a&pad={}", "x".repeat(MAX_LINK));
    assert_eq!(route_link(&too_long), Action::refused(IGNORED));
}

/// No link ever starts, queues or sends anything: every answer is one of the shapes the window shows. An import link only
/// opens the "Add to Library?" sheet; saving is his press there.
#[test]
fn a_link_can_only_change_the_screen_or_say_a_sentence() {
    for link in ["printerpilot://printer?id=a", "printerpilot://open?id=a", "printerpilot://pair", "printerpilot://import?url=https%3A%2F%2Fa.com%2Fb", "printerpilot://x"] {
        assert!(matches!(route_link(link), Action::OpenPrinter { .. } | Action::OpenLibrary { .. } | Action::Notice { .. } | Action::ImportLink { .. }), "{link}");
    }
}

#[test]
fn the_actions_reach_the_webview_with_the_names_outside_ts_reads() {
    assert_eq!(serde_json::to_value(Action::OpenPrinter { id: "a".into() }).unwrap(), json!({"kind": "openPrinter", "id": "a"}));
    assert_eq!(serde_json::to_value(Action::OpenLibrary { id: "a".into() }).unwrap(), json!({"kind": "openLibrary", "id": "a"}));
    assert_eq!(serde_json::to_value(Action::ImportLink { url: "https://a.com/b".into() }).unwrap(), json!({"kind": "importLink", "url": "https://a.com/b"}));
    assert_eq!(serde_json::to_value(Action::refused("no")).unwrap(), json!({"kind": "notice", "text": "no", "bad": true}));
    let arrived = crate::make::Arrived { added_line: "Added.".into(), name: "a.stl".into(), path: None, flow: None };
    let v = serde_json::to_value(Action::Dropped { arrived }).unwrap();
    assert_eq!(v["kind"], "dropped");
    assert_eq!(v["arrived"]["addedLine"], "Added.");
}

// ------------------------------------------------------------------------------------------------ hand-off

/// A link that launches the app arrives before the webview listens: it has to wait to be taken.
#[test]
fn what_happens_before_the_window_listens_is_kept_until_it_asks_and_given_once() {
    let q = Pending::default();
    q.push(Action::OpenPrinter { id: "a".into() });
    q.push(Action::said("hi"));
    assert_eq!(q.take().len(), 2);
    assert!(q.take().is_empty());
}

#[test]
fn a_flood_keeps_only_the_newest_few() {
    let q = Pending::default();
    for i in 0..(PENDING_CAP + 5) {
        q.push(Action::OpenPrinter { id: i.to_string() });
    }
    let got = q.take();
    assert_eq!(got.len(), PENDING_CAP);
    assert_eq!(got.last(), Some(&Action::OpenPrinter { id: (PENDING_CAP + 4).to_string() }));
}

#[test]
fn the_same_thing_announced_twice_in_a_row_is_kept_once() {
    let q = Pending::default();
    q.push(Action::OpenPrinter { id: "a".into() });
    q.push(Action::OpenPrinter { id: "a".into() });
    assert_eq!(q.take().len(), 1);
}

#[test]
fn before_the_computer_is_connected_the_tray_makes_no_claim_about_printers() {
    let m = not_connected_menu();
    assert!(m.rows.is_empty());
    assert_eq!(m.note.as_deref(), Some(NOT_CONNECTED));
    assert_ne!(m.note, tray_menu(Some(&[]), now()).note);
}

// ------------------------------------------------------------------------------------------------ closing + notifications

/// MUTANT: `on_close` answering Close when not quitting closes the app with the window, and the notifications stop.
#[test]
fn closing_the_window_hides_it_to_the_tray_and_only_quit_closes() {
    assert_eq!(on_close(false), OnClose::HideToTray);
    assert_eq!(on_close(true), OnClose::Close);
    assert!(sweep_in_background(false), "with the window hidden the app raises the notifications itself");
    assert!(!sweep_in_background(true), "with it open, the screen's own tick does");
    assert!(still_running(false).1.contains("the menu bar"));
    assert!(still_running(true).1.contains("the system tray"));
    assert!(still_running(true).1.contains(QUIT_LABEL));
}

/// MUTANT: a banner id that changes between calls, or a click that ignores the banner, opens nothing or the wrong printer.
#[test]
fn clicking_a_notification_opens_the_printer_it_is_about() {
    assert_eq!(banner_id("sv08|a1"), banner_id("sv08|a1"));
    assert_ne!(banner_id("sv08|a1"), banner_id("sv08|a2"));
    assert!(banner_id("") > 0 && banner_id("x") > 0);
    let b = Banners::default();
    b.remember(banner_id("sv08|a1"), "sv08");
    b.remember(banner_id("u1|a9"), "u1");
    assert_eq!(b.clicked("tap", Some(banner_id("u1|a9"))), Some(Action::OpenPrinter { id: "u1".into() }));
    assert_eq!(b.clicked("tap", Some(banner_id("sv08|a1"))), Some(Action::OpenPrinter { id: "sv08".into() }));
    assert_eq!(b.clicked("tap", Some(12345)), None, "a notification this app did not post");
    assert_eq!(b.clicked("dismiss", Some(banner_id("u1|a9"))), None);
    assert_eq!(b.clicked("tap", None), None);
    for i in 0..(BANNERS_KEPT + 10) {
        b.remember(i as i32 + 1000, "x");
    }
    assert_eq!(b.clicked("tap", Some(banner_id("sv08|a1"))), None, "only the newest are kept");
}

/// MUTANT: `activated` opening a stale notification, opening the same one twice, or walking back to an older one after the
/// newest was opened; `came_forward_hidden` firing on every poll rather than on the change.
#[test]
fn bringing_the_app_forward_from_a_notification_opens_the_newest_printer_once() {
    let t0 = std::time::Instant::now();
    let b = Banners::default();
    b.remember_at(banner_id("sv08|a"), "sv08", t0);
    b.remember_at(banner_id("u1|b"), "u1", t0 + std::time::Duration::from_secs(5));
    let later = t0 + std::time::Duration::from_secs(60);
    assert_eq!(b.activated(later), Some(Action::OpenPrinter { id: "u1".into() }));
    assert_eq!(b.activated(later), None, "once, and never back to the older one");
    let old = Banners::default();
    old.remember_at(banner_id("sv08|c"), "sv08", t0);
    assert_eq!(old.activated(t0 + BANNER_FRESH + std::time::Duration::from_secs(1)), None, "a stale notification is not what it was about");
    // A click already opened it: bringing the app forward later does not open it again.
    let c = Banners::default();
    c.remember_at(banner_id("h3c|d"), "h3c", t0);
    assert!(c.clicked("tap", Some(banner_id("h3c|d"))).is_some());
    assert_eq!(c.activated(later), None);
    assert!(came_forward_hidden(false, true, false));
    assert!(!came_forward_hidden(true, true, false), "only the change counts");
    assert!(!came_forward_hidden(false, true, true), "a visible window is already where he is");
}
