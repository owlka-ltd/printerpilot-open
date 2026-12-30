// The phone's AlertNotifier rules, case by case (`AlertNotifier.swift` `due` and `sweep`).
use super::*;
use chrono::Duration;

fn now() -> DateTime<Utc> {
    DateTime::parse_from_rfc3339("2026-10-23T12:00:00Z").unwrap().with_timezone(&Utc)
}

fn item(id: &str, cat: Category, level: &'static str, mins_ago: i64) -> FeedItem {
    FeedItem {
        id: id.into(),
        printer_id: "sv08".into(),
        printer_name: "SV08 Max".into(),
        job_name: Some("Boat.gcode".into()),
        category: cat,
        level,
        text: "Something happened.".into(),
        at: Some(now() - Duration::minutes(mins_ago)),
        derived: false,
        recovered: false,
        picture_url: None,
    }
}

fn ids(v: &[FeedItem]) -> Vec<&str> {
    v.iter().map(|i| i.id.as_str()).collect()
}

#[test]
fn only_new_switched_on_recent_rows_are_due() {
    let read = ReadState::default();
    let prefs = Prefs::default();
    let items = vec![
        item("fresh", Category::PrintFailed, "error", 2),
        item("old", Category::PrintFailed, "error", 16),
        item("started", Category::PrintFinished, "info", 1),
    ];
    assert_eq!(ids(&due(&items, now(), &read, &prefs)), ["fresh", "started"], "16 minutes is history, not news");
    let mut seen = ReadState::default();
    seen.mark_announced(&["fresh".to_string()]);
    assert_eq!(ids(&due(&items, now(), &seen, &prefs)), ["started"], "never announced twice");
    let mut quiet = Prefs::default();
    quiet.set(Event::PrintComplete, false);
    assert_eq!(ids(&due(&items, now(), &read, &quiet)), ["fresh"], "a switched-off kind is not announced");
}

#[test]
fn errors_first_then_warnings_then_the_rest_newest_first_and_at_most_five() {
    let read = ReadState::default();
    let prefs = Prefs::default();
    let mut items: Vec<FeedItem> = (0..8).map(|n| item(&format!("done{n}"), Category::PrintFinished, "info", n)).collect();
    items.push(item("warn", Category::PrintPaused, "warn", 9));
    items.push(item("fail", Category::PrintFailed, "error", 10));
    let d = due(&items, now(), &read, &prefs);
    assert_eq!(ids(&d), ["fail", "warn", "done0", "done1", "done2"], "eight prints finishing must not crowd out the failure");
}

#[test]
fn a_recovery_note_never_rings_and_a_condition_with_no_time_is_happening_now() {
    let read = ReadState::default();
    let mut rec = item("rec", Category::PrinterOffline, "info", 1);
    rec.recovered = true;
    let mut off = item("off", Category::PrinterOffline, "warn", 0);
    off.at = None;
    off.derived = true;
    let mut undated = item("undated", Category::PrintFailed, "error", 0);
    undated.at = None;
    assert_eq!(ids(&due(&[rec, off, undated], now(), &read, &Prefs::default())), ["off"]);
}

#[test]
fn every_category_has_the_phones_switch() {
    assert_eq!(switch_for(Category::PrintFinished), Event::PrintComplete);
    for c in [Category::PrintFailed, Category::ErrorCode, Category::FilamentRunout, Category::NeedsAttention] {
        assert_eq!(switch_for(c), Event::PrintError, "{c:?}");
    }
    assert_eq!(switch_for(Category::PrintPaused), Event::PrintPaused);
    assert_eq!(switch_for(Category::PrintCancelled), Event::PrintCancelled);
    assert_eq!(switch_for(Category::PrinterOffline), Event::Connection);
    assert_eq!(switch_for(Category::AiFailure), Event::AiFailure);
    // Every kind is on at first except "print started", as on the phone.
    let p = Prefs::default();
    assert!(Event::ALL.iter().all(|&e| p.is_on(e) == (e != Event::PrintStarted)));
}

#[test]
fn delivered_muted_and_overflowing_rows_are_spent_and_a_refused_banner_is_tried_again() {
    let read = ReadState::default();
    let mut prefs = Prefs::default();
    prefs.set(Event::PrintPaused, false);
    let mut items: Vec<FeedItem> = (0..6).map(|n| item(&format!("e{n}"), Category::PrintFailed, "error", n)).collect();
    items.push(item("muted", Category::PrintPaused, "warn", 1));
    let mut shown = Vec::new();
    let spent = sweep(&items, now(), &read, &prefs, |n| {
        shown.push(n.id.clone());
        n.id != "e1" // the operating system refuses this one
    });
    assert_eq!(shown, ["e0", "e1", "e2", "e3", "e4"]);
    let mut spent_sorted = spent.clone();
    spent_sorted.sort();
    assert_eq!(spent_sorted, ["e0", "e2", "e3", "e4", "e5", "muted"], "e5 overflowed, muted was muted, e1 was refused");
    // The next sweep, with those recorded, tries e1 again and nothing else.
    let mut after = ReadState::default();
    after.mark_announced(&spent);
    let mut again = Vec::new();
    sweep(&items, now(), &after, &prefs, |n| {
        again.push(n.id.clone());
        true
    });
    assert_eq!(again, ["e1"]);
}

#[test]
fn nothing_new_means_nothing_delivered_and_nothing_written() {
    let mut read = ReadState::default();
    read.mark_announced(&["a".to_string()]);
    let spent = sweep(&[item("a", Category::PrintFailed, "error", 1)], now(), &read, &Prefs::default(), |_| panic!("no banner"));
    assert!(spent.is_empty());
}

#[test]
fn a_banner_says_what_who_which_print_and_what_to_do() {
    let n = notice(&item("x", Category::PrintFailed, "error", 1));
    assert_eq!(n.title, "Print failed");
    assert_eq!(n.body, format!("SV08 Max: Something happened.\nBoat.gcode\n{}", Category::PrintFailed.advice()));
    assert!(n.loud);
    let mut quiet = item("y", Category::PrintFinished, "info", 1);
    quiet.text = "Boat.gcode finished.".into();
    let q = notice(&quiet);
    assert!(!q.body.contains("\nBoat.gcode\n"), "the print's name is not repeated when the alert already says it");
    assert!(!q.loud);
}

#[test]
fn the_switches_are_kept_on_this_computer_and_survive_a_restart() {
    let dir = crate::testtmp::dir().join(format!("pp-notify-prefs-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    let store = PrefsStore::at(Some(dir.clone()));
    assert!(store.load().is_on(Event::PrintComplete), "no file is the defaults");
    store.set(Event::PrintComplete, false).unwrap();
    store.set(Event::PrintStarted, true).unwrap();
    let again = PrefsStore::at(Some(dir.clone()));
    let p = again.load();
    assert!(!p.is_on(Event::PrintComplete) && p.is_on(Event::PrintStarted));
    let v = view(&p);
    assert_eq!(v.rows.len(), 11);
    assert_eq!(v.intro, "These switches say which alerts reach this computer.");
    assert!(!v.rows.iter().find(|r| r.event == Event::PrintComplete).unwrap().on);
    std::fs::write(dir.join("notify_prefs.json"), "not json").unwrap();
    assert_eq!(again.load(), Prefs::default(), "an unreadable file is the defaults, which fails towards telling him");
    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn the_words_never_call_this_computer_a_mac_or_claim_to_change_the_phone() {
    for w in [INTRO, DETAIL, ELSEWHERE] {
        assert!(!w.contains("this Mac"), "{w}");
    }
    assert!(DETAIL.contains("Your phone has its own switches"));
}

// ===================================================================== WAVE 3: the two new switches
#[test]
fn the_new_alerts_follow_their_own_switches_and_a_run_out_follows_the_pause_switch() {
    assert_eq!(switch_for(Category::FirstLayerDone), Event::FirstLayerDone);
    assert_eq!(switch_for(Category::AmsDamp), Event::AmsHumidity);
    assert_eq!(switch_for(Category::ReelRunsOut), Event::PrintPaused);
    let p = Prefs::default();
    assert!(p.is_on(Event::FirstLayerDone) && p.is_on(Event::AmsHumidity), "both default ON");
    assert_eq!(Event::FirstLayerDone.title(), "First layer finished (with a photo)");
    assert_eq!(Event::AmsHumidity.title(), "AMS getting damp");
    assert!(!BANNER_PICTURE_SUPPORTED);
}
