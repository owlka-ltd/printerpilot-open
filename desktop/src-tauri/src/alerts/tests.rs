//! The feed's grouping, order and words against the phone's `AlertLifecycleTests` and `NotificationCentreTests`, for
//! the same input. Where a test pins a rule that one edit would break, the edit is named in a `MUTANT:` line.

use super::*;
use serde_json::{json, Value};

fn now() -> DateTime<Utc> {
    DateTime::parse_from_rfc3339("2025-10-14T12:00:00Z").unwrap().with_timezone(&Utc)
}

fn iso(ago_secs: i64) -> String {
    (now() - chrono::Duration::seconds(ago_secs)).to_rfc3339()
}

/// An alert as the hub sends it. A `resolution` makes it a resolved one (`live: false`, level `info`, `resolved_at`).
fn alert(id: &str, text: &str, ago: i64, resolution: Option<&str>, dismissed: Option<bool>) -> Value {
    let mut a = json!({"id": id, "at": iso(ago), "level": if resolution.is_some() { "info" } else { "error" }, "text": text});
    if let Some(r) = resolution {
        a["live"] = json!(false);
        a["resolved_at"] = json!(iso(ago / 2));
        a["resolution"] = json!(r);
    }
    if let Some(d) = dismissed {
        a["dismissed"] = json!(d);
    }
    a
}

fn plain(id: &str) -> Value {
    alert(id, "Something is wrong.", 60, None, None)
}

fn printer(id: &str, alerts: Vec<Value>, history: Vec<Value>) -> Printer {
    serde_json::from_value(json!({
        "id": id, "name": "Snapmaker U1", "online": true, "state": "printing",
        "job": {"file": "Macaroon_fidget-U1.gcode", "progress": 0.5},
        "alerts": alerts, "alert_history": history
    }))
    .unwrap()
}

const RECOVERY: &str = "Recording is working again just now. Earlier: No pictures have been saved from Snapmaker U1 for about 41 min.";

fn ids(v: &[FeedItem]) -> Vec<String> {
    v.iter().map(|i| i.id.clone()).collect()
}

// ---------------------------------------------------------------------------------- the rules (ported)

/// Phone: `testARecoveryIsNotPresentedAsNeedingAttention`.
/// MUTANT: `is_recovery` returns false.
#[test]
fn a_recovery_is_not_presented_as_needing_attention() {
    let p = printer("u1", vec![alert("recording-stopped", RECOVERY, 60, Some("recording_back"), None)], vec![]);
    let feed = items(&[p.clone()], now());
    assert!(feed.is_empty(), "it asks nothing of him, so it is not a card");
    assert_eq!(ReadState::default().unread_count(&feed), 0, "no count, no unread dot");
    let quiet = history(&[p]);
    assert_eq!(quiet.len(), 1, "but it is not lost: it is in the quiet record");
    assert!(quiet[0].recovered);
}

/// Phone: `testAnAlertThatGenuinelyNeedsActionStillAppears`.
/// MUTANT: `RECOVERY_RESOLUTIONS` also contains "print_failed".
#[test]
fn an_alert_that_genuinely_needs_action_still_appears() {
    let live = alert("hms-1", "Nozzle clogged.", 60, None, None);
    let died = alert("print-error-1", "This stopped your print 4 min ago.", 60, Some("print_failed"), None);
    let unknown = alert("weird", "Odd.", 60, Some("something_new"), None);
    let p = printer("u1", vec![live, died, unknown], vec![]);
    let mut texts: Vec<String> = items(&[p.clone()], now()).into_iter().map(|i| i.text).collect();
    texts.sort();
    assert_eq!(texts, ["Nozzle clogged.", "Odd.", "This stopped your print 4 min ago."], "a live fault, a dead print and a resolution we do not know all still reach him");
    assert!(history(&[p]).is_empty());
}

/// Phone: `testARecoveryIsNotDrawnBesideTheSameAlertStandingAgain`.
/// MUTANT: drop the `standing` filter in `history`.
#[test]
fn a_recovery_is_not_drawn_beside_the_same_alert_standing_again() {
    let p = printer(
        "u1",
        vec![plain("recording-stopped"), alert("recording-stopped", RECOVERY, 60, Some("recording_back"), None)],
        vec![],
    );
    assert_eq!(items(&[p.clone()], now()).len(), 1);
    assert!(history(&[p]).is_empty());
}

/// Phone: `testEveryRecoveryEndingTheHubCanProduceIsQuietAndNothingElseIs`.
#[test]
fn every_recovery_ending_the_hub_can_produce_is_quiet_and_nothing_else_is() {
    let a = |r: &str| serde_json::from_value::<Alert>(alert("a", "x", 60, Some(r), None)).unwrap();
    for r in ["recording_back", "plate_back", "no_longer_reported", "recovered", "job_ended", "print_ended", "evicted"] {
        assert!(is_recovery(&a(r)), "{r}");
    }
    for r in ["print_failed", "cleared_by_hand", "unheard-of"] {
        assert!(!is_recovery(&a(r)), "{r}");
    }
    assert!(!is_recovery(&serde_json::from_value::<Alert>(plain("a")).unwrap()), "a live alert is never a recovery");
}

/// A `resolved_at` beats a stray `live: true` (an earlier hub build marked resolved rows live while they lingered).
#[test]
fn a_resolved_at_beats_a_stray_live_flag() {
    let mut v = alert("a", "x", 60, Some("no_longer_reported"), None);
    v["live"] = json!(true);
    let a: Alert = serde_json::from_value(v).unwrap();
    assert!(!a.is_live());
    assert!(is_recovery(&a));
}

/// Phone: `testClearIsSentForAPrinterThatHoldsOnlyEarlierRows`.
/// MUTANT: `printers_to_clear` back to `!p.alerts.is_empty()`.
#[test]
fn clear_is_sent_for_a_printer_that_holds_only_earlier_rows() {
    let only_old = printer("u1", vec![], vec![alert("old", "x", 6 * 86_400, Some("no_longer_reported"), None)]);
    let nothing = printer("empty", vec![], vec![]);
    let dismissed_only = printer("d", vec![], vec![alert("gone", "x", 60, Some("no_longer_reported"), Some(true))]);
    let all = [only_old, nothing, dismissed_only];
    let who: Vec<&str> = printers_to_clear(&all).iter().map(|p| p.id.as_str()).collect();
    assert_eq!(who, ["u1"]);
}

// ---------------------------------------------------------------------------------- order, history, categories

/// Phone: `testRowsAreNewestFirstAcrossEveryPrinter`, with the id tie-break.
/// MUTANT: sort ascending in `sort_items`.
#[test]
fn rows_are_newest_first_across_every_printer() {
    let a = printer("a", vec![alert("1", "old", 3600, None, None)], vec![]);
    let b = printer("b", vec![alert("1", "new", 30, None, None), alert("0", "mid", 600, None, None)], vec![]);
    let texts: Vec<String> = items(&[a, b], now()).into_iter().map(|i| i.text).collect();
    assert_eq!(texts, ["new", "mid", "old"]);
    // Same instant: by id, ascending, so the order cannot flicker between polls.
    let same = printer("p", vec![alert("z", "z", 60, None, None), alert("a", "a", 60, None, None)], vec![]);
    assert_eq!(ids(&items(&[same], now())), ["p|a", "p|z"]);
}

/// Phone: `testHistoryRowsAreListedNewestEndedFirstAndNeverCounted`, `...ANoteHeDismissedDoesNotComeBack...`,
/// `...AHistoryRowAlsoInTheLiveListIsNotDrawnTwice`.
#[test]
fn earlier_is_newest_ended_first_and_leaves_out_what_he_dismissed_and_what_is_listed_twice() {
    let p = printer(
        "u1",
        vec![alert("live-1", "still here", 60, None, None)],
        vec![
            alert("h1", "ended long ago", 6 * 86_400, Some("no_longer_reported"), None),
            alert("h2", "ended recently", 2 * 86_400, Some("job_ended"), None),
            alert("h3", "he cleared this", 3 * 86_400, Some("no_longer_reported"), Some(true)),
            alert("h4", "cleared by an old hub", 3 * 86_400, Some("cleared_by_hand"), None),
            alert("live-1", "also in the live list", 3 * 86_400, Some("no_longer_reported"), None),
        ],
    );
    let h = history(&[p.clone()]);
    let texts: Vec<&str> = h.iter().map(|i| i.text.as_str()).collect();
    assert_eq!(texts, ["ended recently", "ended long ago"]);
    assert!(h.iter().all(|i| i.recovered), "both endings are recoveries");
    // Never counted: the unread number is built from the live feed only.
    assert_eq!(ReadState::default().unread_count(&items(&[p], now())), 1);
}

fn cat(id: &str, text: &str, level: &str, kind: Option<&str>) -> Category {
    let mut v = json!({"id": id, "level": level, "text": text});
    if let Some(k) = kind {
        v["kind"] = json!(k);
    }
    category_for(&serde_json::from_value::<Alert>(v).unwrap())
}

/// Phone: `testARunoutIsNotFiledAsAPauseAndAPauseIsNotFiledAsARunout`, `testAKindFromTheHubBeatsTheProse`,
/// `testAnUnknownKindFallsBackToTheProseRatherThanVanishing`, `testTheHubsDriverErrorRowIsClassifiedByItsId...`.
/// MUTANT: move the "paused" test above the "ran out" test in `category_for`.
#[test]
fn categories_follow_the_phones_order_and_the_hubs_kind_wins() {
    assert_eq!(cat("a", "Paused on layer 188: the white spool is nearly empty", "warn", None), Category::PrintPaused);
    assert_eq!(cat("a", "Paused: filament ran out, 34% in", "warn", None), Category::FilamentRunout);
    assert_eq!(cat("a", "Filament ran out, 34% in", "warn", None), Category::FilamentRunout);
    assert_eq!(cat("a", "Print finished", "info", Some("print_failed")), Category::PrintFailed, "the hub's kind beats the prose");
    assert_eq!(cat("a", "Print finished", "info", Some("something_new")), Category::PrintFinished, "an unknown kind falls back to the words");
    assert_eq!(cat("driver-error", "The hub is still trying to reach this printer", "error", None), Category::ErrorCode);
    assert_eq!(cat("offline", "The hub is still trying to reach this printer", "warn", None), Category::PrinterOffline);
    assert_eq!(cat("x", "Something odd", "error", None), Category::ErrorCode);
    assert_eq!(cat("x", "Something odd", "warn", None), Category::NeedsAttention);
}

/// Phone: `testEveryCategoryHasATitleAnAdviceAndAMuteSwitch` (the title and advice halves), and the words themselves.
#[test]
fn every_category_has_the_phones_title_and_advice() {
    for c in Category::ALL {
        assert!(!c.title().is_empty() && !c.advice().is_empty());
    }
    assert_eq!(Category::FilamentRunout.title(), "Filament ran out");
    assert_eq!(Category::FilamentRunout.advice(), "Load a new spool, then resume from the printer's page.");
    assert_eq!(Category::PrinterOffline.advice(), "Check the printer is on and on your Wi-Fi. If it does not come back, open its page to look for it again.");
}

/// Phone: `testAnOfflinePrinterGetsARowEvenThoughTheHubStoresNone`, `testAPrinterThatCameBackGetsNoOfflineRow`,
/// `testAnOfflinePrinterGetsExactlyOneRowWhenTheHubSendsItsOwn`.
/// MUTANT: drop the "the hub already sent one" guard in `offline_item`.
#[test]
fn an_offline_printer_gets_exactly_one_row() {
    let off: Printer = serde_json::from_value(json!({"id": "a1", "name": "Bambu A1", "online": false, "state": "offline"})).unwrap();
    let feed = items(&[off.clone()], now());
    assert_eq!(feed.len(), 1);
    assert_eq!((feed[0].id.as_str(), feed[0].text.as_str(), feed[0].derived), ("a1|offline", "Bambu A1 is not answering.", true));

    let own: Printer = serde_json::from_value(json!({"id": "a1", "name": "Bambu A1", "online": false, "state": "offline",
        "alerts": [{"id": "offline", "at": iso(1), "level": "warn", "text": "The hub is still trying to reach this printer"}]}))
    .unwrap();
    let feed = items(&[own], now());
    assert_eq!(feed.len(), 1, "the hub's own row is the only one, so the count is not 2 for one printer");
    assert_eq!(feed[0].category, Category::PrinterOffline);

    assert!(items(&[printer("u1", vec![], vec![])], now()).is_empty(), "a printer that answers has no offline row");
}

// ---------------------------------------------------------------------------------- read state

fn scratch(name: &str) -> PathBuf {
    let d = crate::testtmp::dir().join(format!("pp-alerts-{}-{name}", std::process::id()));
    let _ = std::fs::remove_dir_all(&d);
    d
}

/// Phone: `testReadingTheListClearsTheBadgeWithoutDeletingAnything`, `testAnAlertArrivingAfterTheListWasReadIsStillUnread`.
#[test]
fn reading_clears_the_count_and_a_later_alert_is_still_unread() {
    let store = Store::at(Some(scratch("read")));
    let p1 = printer("u1", vec![plain("a"), plain("b")], vec![]);
    let feed = items(&[p1], now());
    assert_eq!(store.with(|r| (false, r.unread_count(&feed))), 2);
    store.with(|r| (r.mark_read(&ids(&feed)), ()));
    assert_eq!(store.with(|r| (false, r.unread_count(&feed))), 0);
    assert_eq!(feed.len(), 2, "reading deletes nothing");
    let later = items(&[printer("u1", vec![plain("a"), plain("b"), plain("c")], vec![])], now());
    assert_eq!(store.with(|r| (false, r.unread_count(&later))), 1);
}

/// Phone: `testUnreadSurvivesARelaunch`. A second `Store` on the same folder is a restart.
/// MUTANT: `Store::save` writes nothing.
#[test]
fn what_was_read_survives_a_restart() {
    let dir = scratch("restart");
    let feed = items(&[printer("u1", vec![plain("a")], vec![])], now());
    Store::at(Some(dir.clone())).with(|r| (r.mark_read(&ids(&feed)), ()));
    let again = Store::at(Some(dir.clone()));
    assert_eq!(again.with(|r| (false, r.unread_count(&feed))), 0, "still read after the app was restarted");
    // A damaged file fails towards showing, not towards hiding.
    std::fs::write(dir.join("alert_read.json"), "{not json").unwrap();
    assert_eq!(Store::at(Some(dir)).with(|r| (false, r.unread_count(&feed))), 1);
}

/// Phone: `testTheRememberedSetIsCappedSoItCannotGrowForever`: the newest are kept.
#[test]
fn the_remembered_set_is_capped_and_keeps_the_newest() {
    let mut r = ReadState::default();
    let many: Vec<String> = (0..450).map(|i| format!("p|{i}")).collect();
    assert!(r.mark_read(&many));
    assert_eq!(r.remembered().len(), MAX_REMEMBERED);
    assert!(!r.is_unread("p|449") && r.is_unread("p|0"));
    assert!(!r.mark_read(&["p|449".to_string()]), "nothing new, nothing written");
}

/// Phone: `testASecondOutageIsAnnouncedAgainAfterThePrinterCameBack` (here: it is unread again),
/// `testRecoveryClearsNothingForAPrinterStillInTrouble`, `testRecoveryDoesNotForgetOrdinaryAlerts`.
/// MUTANT: `recovered_transient_ids` treats "online" as recovered.
#[test]
fn a_second_outage_is_unread_again_and_a_printer_still_in_trouble_forgets_nothing() {
    let remembered = vec!["a1|offline".to_string(), "u1|driver-error".to_string(), "u1|hms-1".to_string()];
    let off: Printer = serde_json::from_value(json!({"id": "a1", "online": false, "state": "offline"})).unwrap();
    let erroring: Printer = serde_json::from_value(json!({"id": "u1", "online": true, "state": "error",
        "alerts": [{"id": "driver-error", "at": iso(1), "level": "error", "text": "x"}]}))
    .unwrap();
    assert!(recovered_transient_ids(&[off, erroring.clone()], &remembered).is_empty(), "both conditions are still being reported");

    let back: Printer = serde_json::from_value(json!({"id": "a1", "online": true, "state": "idle"})).unwrap();
    let mut gone = recovered_transient_ids(&[back, printer("u1", vec![], vec![])], &remembered);
    gone.sort();
    assert_eq!(gone, ["a1|offline", "u1|driver-error"], "conditions go; an ordinary alert's mark (u1|hms-1) is never touched");
}

// ---------------------------------------------------------------------------------- the screen and Clear

fn screen_of(ps: &[Printer], read: &ReadState) -> AlertsScreen {
    screen(ps, read, now(), &Utc)
}

#[test]
fn a_recovery_is_drawn_quiet_and_a_real_fault_is_drawn_loud() {
    let rec = printer("u1", vec![alert("recording-stopped", RECOVERY, 60, Some("recording_back"), None)], vec![]);
    let s = screen_of(&[rec], &ReadState::default());
    assert!(s.rows.is_empty() && s.unread == 0);
    let r = &s.earlier[0];
    assert_eq!((r.title.as_str(), r.tone, r.advice.clone(), r.unread), ("Resolved", Tone::Neutral, None, false));

    let fault = screen_of(&[printer("u1", vec![alert("hms-1", "The nozzle is clogged.", 60, None, None)], vec![])], &ReadState::default());
    assert_eq!(fault.rows[0].tone, Tone::Bad);
    assert_eq!(fault.rows[0].title, "Printer error");
    assert!(fault.rows[0].advice.is_some() && fault.rows[0].unread && fault.unread == 1);
}

/// Phone: `testClearIsDrawnEnabledWhenOnlyEarlierRowsAreListed`. Clear is enabled by anything listed.
/// MUTANT: `can_clear` looks at `rows` only.
#[test]
fn clear_is_available_when_only_earlier_rows_are_listed_and_the_empty_state_only_when_nothing_is() {
    let old: Vec<Value> = (0..6).map(|i| alert(&format!("old{i}"), "AMS lite slot 3 filament may be tangled.", 5 * 86_400, Some("no_longer_reported"), None)).collect();
    let s = screen_of(&[printer("u1", vec![], old)], &ReadState::default());
    assert!(s.rows.is_empty() && s.earlier.len() == 6 && s.can_clear && s.empty_title.is_none());
    let none = screen_of(&[printer("u1", vec![], vec![])], &ReadState::default());
    assert!(!none.can_clear);
    assert_eq!(none.empty_title.as_deref(), Some("No alerts"));
    assert_eq!(none.empty_message.as_deref(), Some(EMPTY_MESSAGE));
}

/// A condition has no honest time; an event does. The print is named by the printer's own file name, with its picture
/// route only while that print is still the printer's.
#[test]
fn a_condition_shows_no_time_and_an_alert_names_its_real_print() {
    let p = printer("u1", vec![plain("hms-1"), alert("offline", "The hub is still trying to reach this printer", 5, None, None)], vec![]);
    let s = screen_of(&[p], &ReadState::default());
    let hms = s.rows.iter().find(|r| r.id == "u1|hms-1").unwrap();
    let off = s.rows.iter().find(|r| r.id == "u1|offline").unwrap();
    assert_eq!(hms.job_name.as_deref(), Some("Macaroon_fidget-U1.gcode"));
    assert_eq!(hms.job_picture_of.as_deref(), Some("u1"));
    assert_eq!(hms.when_text.as_deref(), Some("1 min. ago"));
    assert!(off.at_text.is_none() && off.when_text.is_none());

    let idle: Printer = serde_json::from_value(json!({"id": "i", "name": "I", "online": true, "state": "idle",
        "alerts": [{"id": "x", "at": iso(60), "level": "warn", "text": "t"}]}))
    .unwrap();
    let s = screen_of(&[idle], &ReadState::default());
    assert!(s.rows[0].job_name.is_none() && s.rows[0].job_picture_of.is_none(), "no print, no picture and no made-up name");
}

#[test]
fn clear_scope_and_route_are_the_phones() {
    assert_eq!(ClearScope::parse(None).unwrap(), ClearScope::All);
    assert_eq!(ClearScope::parse(Some("live")).unwrap().word(), "live");
    assert_eq!(ClearScope::parse(Some("resolved")).unwrap().word(), "resolved");
    assert!(ClearScope::parse(Some("everything")).is_err(), "an unknown scope is refused, never guessed at");
    assert_eq!(clear_path("u1", ClearScope::All), "/v1/printers/u1/alerts?scope=all");
}

/// One card's Dismiss / "It's fine" clears THAT alert only (docs/HUB-API-CONTRACT.md `?id=`), live scope, and an id with
/// query characters in it cannot add a parameter. MUTANT: drop `&id=` and the whole printer's live alerts go.
#[test]
fn one_alert_is_cleared_by_its_id_and_nothing_else() {
    assert_eq!(clear_one_path("sv08", "plate-empty"), "/v1/printers/sv08/alerts?scope=live&id=plate-empty");
    assert_eq!(clear_one_path("sv08", "a&scope=all"), "/v1/printers/sv08/alerts?scope=live&id=a%26scope%3Dall");
}

/// Phone: the survivors rule in `AlertsView.clear`. MUTANT: forget derived rows too, or forget before the refresh.
#[test]
fn only_what_actually_went_away_is_forgotten_and_a_derived_row_never_is() {
    let before = items(
        &[printer("u1", vec![plain("a"), plain("b"), alert("offline", "x", 1, None, None)], vec![])],
        now(),
    );
    let after = items(&[printer("u1", vec![plain("b"), alert("offline", "x", 1, None, None)], vec![])], now());
    assert_eq!(ids_to_forget(&before, &after), ["u1|a"], "b survived the hub's refusal; offline was never stored");
    assert!(ids_to_forget(&before, &before).is_empty(), "a failed clear changes nothing at all");
}

#[test]
fn the_clear_sentence_says_what_happened() {
    assert_eq!(clear_sentence(0, &[], None), "There was nothing to clear.");
    assert_eq!(clear_sentence(2, &[], None), "Cleared.");
    assert_eq!(clear_sentence(2, &["SV08 Max".into()], Some("The printer is busy.")), "Could not clear the alerts on SV08 Max. The printer is busy.");
}

// C6: the row says its category, because the screen puts a Clear button on an error row whose advice says "clear it there".
// MUTATION: drop `category` from `row_view` (or send the wrong one) -> this fails.
#[test]
fn a_row_carries_its_category_so_an_error_row_can_offer_clear() {
    let s = screen_of(&[printer("u1", vec![alert("hms-1", "The nozzle is clogged.", 60, None, None)], vec![])], &ReadState::default());
    assert_eq!(s.rows[0].category, Category::ErrorCode);
    assert_eq!(serde_json::to_value(&s.rows[0]).unwrap()["category"], "errorCode");
}

/// Undo is the hub's restore route for that one alert; an id cannot add a segment; only `restored: true` counts.
#[test]
fn undo_restores_that_one_alert_and_only_a_true_answer_counts() {
    assert_eq!(restore_path("sv08", "plate-empty"), "/v1/printers/sv08/alerts/plate-empty/restore");
    assert_eq!(restore_path("sv08", "a/b?c"), "/v1/printers/sv08/alerts/a%2Fb%3Fc/restore");
    assert!(restored(&serde_json::json!({"restored": true})));
    assert!(!restored(&serde_json::json!({"restored": false})));
    assert!(!restored(&serde_json::json!({})));
    assert!(!restored(&serde_json::json!({"restored": "yes"})));
}

/// Mac sweep: Dismiss on "Printer offline" hid it on the Mac only (the hub never suppresses a transient condition)
/// and Undo then said "The printer no longer reports this" about a printer still off. MUTANT: make `can_dismiss`
/// always true.
#[test]
fn only_a_row_the_hub_holds_can_be_dismissed() {
    let off: Printer = serde_json::from_value(json!({"id": "a1", "name": "Bambu A1", "online": false, "state": "offline",
        "alerts": [{"id": "offline", "at": iso(1), "level": "warn", "text": "The hub is still trying to reach this printer"}]}))
    .unwrap();
    let derived: Printer = serde_json::from_value(json!({"id": "b1", "name": "Bambu B1", "online": false, "state": "offline"})).unwrap();
    let held: Printer = serde_json::from_value(json!({"id": "u1", "name": "U1", "online": true, "state": "printing",
        "alerts": [{"id": "pause-reason-1", "at": iso(1), "level": "warn", "text": "Paused on layer 12"}]}))
    .unwrap();
    let push: Printer = serde_json::from_value(json!({"id": "v1", "name": "Voron", "online": true, "state": "idle",
        "alerts": [{"id": "push-trouble", "at": iso(1), "level": "warn", "text": "Print notifications are not reaching your phone"}]}))
    .unwrap();
    let s = screen_of(&[off, derived, held, push], &ReadState::default());
    let can = |id: &str| s.rows.iter().find(|r| r.id == id).map(|r| r.can_dismiss);
    assert_eq!(can("a1|offline"), Some(false), "the hub's own offline condition");
    assert_eq!(can("b1|offline"), Some(false), "an offline row worked out here");
    assert_eq!(can("u1|pause-reason-1"), Some(true), "an alert the hub holds");
    assert_eq!(can("v1|push-trouble"), Some(false), "the standing notifications condition");
}

// ===================================================================== WAVE 3 (c): a notice's picture
#[test]
fn a_row_carries_the_picture_the_hub_froze_and_an_old_hub_carries_none() {
    let p: Printer = serde_json::from_value(serde_json::json!({"id": "a1", "name": "A1", "online": true, "state": "printing",
        "alerts": [{"id": "x1", "at": "2025-12-08T10:00:00Z", "level": "info", "text": "First layer down", "kind": "first_layer_done", "picture_url": "/v1/notices/n1/picture"},
                   {"id": "x2", "at": "2025-12-08T10:01:00Z", "level": "info", "text": "First layer down", "kind": "first_layer_done"}]})).unwrap();
    let now = chrono::DateTime::parse_from_rfc3339("2025-12-08T10:02:00Z").unwrap().with_timezone(&chrono::Utc);
    let items = items(&[p], now);
    assert!(items.iter().all(|i| i.category == Category::FirstLayerDone));
    let by = |id: &str| items.iter().find(|i| i.id.ends_with(id)).unwrap().picture_url.clone();
    assert_eq!(by("x1").as_deref(), Some("/v1/notices/n1/picture"));
    assert_eq!(by("x2"), None);
}
