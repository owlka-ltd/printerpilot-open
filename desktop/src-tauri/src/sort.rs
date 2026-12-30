//! Ordering and searching the PrinterPilot folder, THE SAME WAY THE PHONE DOES IT.
//!
//! This is a port of `PrinterPilot/Hub/HubModelsFiles.swift` (`PilotFileSort` and
//! `PilotFolderLogic.arranged`). It is a port and not an improvement: if the desktop ordered his
//! 68 models differently from the phone, the two would disagree about what "the top of the list"
//! means, and he uses both.
//!
//! The three rules that are easy to get wrong, all carried over deliberately:
//!
//!   1. **A file with no date for the chosen column sinks to the BOTTOM.** It is never hidden and
//!      never treated as 1970. Sorting by "last printed" must not make the 63 files he has not printed
//!      disappear -- disappearing files is the complaint this screen was built to fix. (Live folder:
//!      68 files, 5 with a print date. So this is the normal case, not an edge case.)
//!   2. **Ties fall back to the name**, so two identical loads never reshuffle.
//!   3. **Search filters first, then the sort runs on what is left.**

use serde::{Deserialize, Serialize};

use crate::model::PilotFile;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Sort {
    LastPrinted,
    LastOpened,
    /// THE DEFAULT, and the Swift says why: it is the only one of the three dates that is true for
    /// every file. A list whose default sort is a column that is empty for 63 of 68 files is the
    /// original bug wearing a different hat.
    Modified,
    Name,
    Largest,
}

impl Default for Sort {
    fn default() -> Self {
        Sort::Modified
    }
}

impl Sort {
    /// The words on the control. Same strings as `PilotFileSort.label`.
    pub fn label(self) -> &'static str {
        match self {
            Sort::LastPrinted => "Last printed",
            Sort::LastOpened => "Last opened",
            Sort::Modified => "Last changed",
            Sort::Name => "Name",
            Sort::Largest => "Largest first",
        }
    }

    pub fn all() -> [Sort; 5] {
        [Sort::LastPrinted, Sort::LastOpened, Sort::Modified, Sort::Name, Sort::Largest]
    }
}

/// `localizedStandardCompare`: case-insensitive, and digits compare as NUMBERS so "9x" sorts
/// before "10x". A plain byte compare would put "100x Sovol..." above "16x_Wyverns...", which is
/// wrong in a folder whose names start with counts -- and his really do.
pub fn standard_compare(a: &str, b: &str) -> std::cmp::Ordering {
    use std::cmp::Ordering;
    let mut x = a.chars().peekable();
    let mut y = b.chars().peekable();
    loop {
        match (x.peek().copied(), y.peek().copied()) {
            (None, None) => return Ordering::Equal,
            (None, Some(_)) => return Ordering::Less,
            (Some(_), None) => return Ordering::Greater,
            (Some(cx), Some(cy)) => {
                if cx.is_ascii_digit() && cy.is_ascii_digit() {
                    // Take the whole run of digits on each side and compare their values.
                    let mut nx = String::new();
                    while let Some(c) = x.peek().copied() {
                        if c.is_ascii_digit() {
                            nx.push(c);
                            x.next();
                        } else {
                            break;
                        }
                    }
                    let mut ny = String::new();
                    while let Some(c) = y.peek().copied() {
                        if c.is_ascii_digit() {
                            ny.push(c);
                            y.next();
                        } else {
                            break;
                        }
                    }
                    // u128 covers any run a filename realistically holds; a longer one falls back
                    // to comparing the digit strings with leading zeros trimmed, which is the same
                    // answer for every input that is not absurd.
                    let ord = match (nx.parse::<u128>(), ny.parse::<u128>()) {
                        (Ok(vx), Ok(vy)) => vx.cmp(&vy),
                        _ => nx.trim_start_matches('0').len().cmp(&ny.trim_start_matches('0').len())
                            .then_with(|| nx.cmp(&ny)),
                    };
                    if ord != Ordering::Equal {
                        return ord;
                    }
                } else {
                    let lx = cx.to_lowercase().next().unwrap_or(cx);
                    let ly = cy.to_lowercase().next().unwrap_or(cy);
                    if lx != ly {
                        return lx.cmp(&ly);
                    }
                    x.next();
                    y.next();
                }
            }
        }
    }
}

/// `newestFirst`: present dates descend, and a missing date sinks below every present one.
fn newest_first(
    a: &PilotFile,
    b: &PilotFile,
    date: fn(&PilotFile) -> Option<&str>,
) -> std::cmp::Ordering {
    use std::cmp::Ordering;
    match (date(a), date(b)) {
        // The hub sends every date as an ISO-8601 UTC string with a trailing Z and fixed widths
        // ("2025-09-28T19:32:33Z"), so a byte compare IS a chronological compare. Asserted by
        // `iso_strings_compare_chronologically` below rather than assumed.
        (Some(x), Some(y)) => match y.cmp(x) {
            Ordering::Equal => standard_compare(&a.name, &b.name),
            other => other,
        },
        (None, Some(_)) => Ordering::Greater, // undated sinks
        (Some(_), None) => Ordering::Less,
        (None, None) => standard_compare(&a.name, &b.name),
    }
}

/// The files to show: searched, then ordered.
pub fn arranged(items: &[PilotFile], sort: Sort, query: &str) -> Vec<PilotFile> {
    let q = query.trim().to_lowercase();
    let mut kept: Vec<PilotFile> = if q.is_empty() {
        items.to_vec()
    } else {
        items.iter().filter(|f| f.name.to_lowercase().contains(&q)).cloned().collect()
    };

    kept.sort_by(|a, b| match sort {
        Sort::LastPrinted => newest_first(a, b, |f| f.last_printed.as_deref()),
        Sort::LastOpened => newest_first(a, b, |f| f.last_opened.as_deref()),
        Sort::Modified => newest_first(a, b, |f| f.modified.as_deref()),
        Sort::Name => standard_compare(&a.name, &b.name),
        Sort::Largest => b.size.cmp(&a.size).then_with(|| standard_compare(&a.name, &b.name)),
    });
    kept
}

/// "68 files in your PrinterPilot folder". The COUNT is the headline, because the count is what
/// was wrong before: he was shown 1 of 24.
pub fn count_text(total: usize, folders: u32) -> String {
    let files = if total == 1 {
        "1 file in your PrinterPilot folder".to_string()
    } else {
        format!("{total} files in your PrinterPilot folder")
    };
    match folders {
        0 => files,
        1 => format!("{files}, and 1 folder inside it that is not listed"),
        n => format!("{files}, and {n} folders inside it that are not listed"),
    }
}

/// The line under the name: the size, then the date for the column being sorted by -- so the
/// thing he ordered the list by is the thing he can read on every row. Never a dash: words say
/// whether the app forgot or he never printed it.
pub fn detail(f: &PilotFile, sort: Sort) -> String {
    let mut parts = vec![f.size_text.clone()];
    match sort {
        Sort::LastPrinted => parts.push(match &f.last_printed {
            Some(at) => format!("Printed {}", relative(at)),
            None => "Not printed yet".to_string(),
        }),
        Sort::LastOpened => parts.push(match &f.last_opened {
            Some(at) => format!("Opened {}", relative(at)),
            None => "Not opened here yet".to_string(),
        }),
        Sort::Modified | Sort::Name | Sort::Largest => {
            if let Some(m) = &f.modified {
                parts.push(format!("Changed {}", relative(m)));
            }
        }
    }
    parts.join(" · ")
}

/// A short human gap: "today", "yesterday", "3 days ago", "2 months ago". Deliberately coarse --
/// a row is read at a glance, and the exact timestamp is on the detail screen.
pub fn relative(iso: &str) -> String {
    relative_from(iso, chrono::Utc::now())
}

pub fn relative_from(iso: &str, now: chrono::DateTime<chrono::Utc>) -> String {
    let Ok(then) = chrono::DateTime::parse_from_rfc3339(iso) else {
        // An unparseable date is shown as itself rather than as a wrong guess.
        return iso.to_string();
    };
    let secs = (now - then.with_timezone(&chrono::Utc)).num_seconds();
    if secs < 0 {
        return "just now".to_string();
    }
    let days = secs / 86_400;
    match days {
        0 if secs < 3_600 => {
            let m = secs / 60;
            if m <= 1 { "just now".to_string() } else { format!("{m} minutes ago") }
        }
        0 => {
            let h = secs / 3_600;
            if h == 1 { "an hour ago".to_string() } else { format!("{h} hours ago") }
        }
        1 => "yesterday".to_string(),
        2..=13 => format!("{days} days ago"),
        14..=59 => format!("{} weeks ago", days / 7),
        60..=364 => format!("{} months ago", days / 30),
        _ => {
            let y = days / 365;
            if y == 1 { "a year ago".to_string() } else { format!("{y} years ago") }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn f(name: &str, size: u64, modified: Option<&str>, opened: Option<&str>, printed: Option<&str>) -> PilotFile {
        PilotFile {
            path: format!("/Users/someone/Documents/PrinterPilot/{name}"),
            name: name.to_string(),
            kind: Some("gcode".into()),
            kind_word: Some("G-code file".into()),
            size,
            size_text: format!("{size} B"),
            modified: modified.map(String::from),
            last_opened: opened.map(String::from),
            last_printed: printed.map(String::from),
            has_thumbnail: true,
        }
    }

    fn names(v: &[PilotFile]) -> Vec<&str> {
        v.iter().map(|x| x.name.as_str()).collect()
    }

    /// The assumption `newest_first` rests on: the hub's ISO strings compare as text in the same
    /// order they compare as time. If the hub ever sent an offset ("+01:00") instead of "Z", or a
    /// fractional second, this breaks and the list silently mis-orders -- so it is asserted.
    #[test]
    fn iso_strings_compare_chronologically() {
        let samples = [
            "2025-08-16T18:55:37Z",
            "2025-08-29T11:53:29Z",
            "2025-09-22T07:11:04Z",
            "2025-09-28T19:32:33Z",
        ];
        for pair in samples.windows(2) {
            assert!(pair[0] < pair[1], "{} should sort before {}", pair[0], pair[1]);
            let a = chrono::DateTime::parse_from_rfc3339(pair[0]).unwrap();
            let b = chrono::DateTime::parse_from_rfc3339(pair[1]).unwrap();
            assert!(a < b, "and chronologically too");
        }
    }

    #[test]
    fn the_default_sort_is_last_changed() {
        assert_eq!(Sort::default(), Sort::Modified);
        assert_eq!(Sort::default().label(), "Last changed");
    }

    #[test]
    fn last_changed_is_newest_first() {
        let items = vec![
            f("old.gcode", 1, Some("2025-08-16T18:55:37Z"), None, None),
            f("new.gcode", 1, Some("2025-09-28T19:32:33Z"), None, None),
            f("middle.gcode", 1, Some("2025-08-29T11:53:29Z"), None, None),
        ];
        assert_eq!(
            names(&arranged(&items, Sort::Modified, "")),
            vec!["new.gcode", "middle.gcode", "old.gcode"]
        );
    }

    /// THE RULE THAT MATTERS MOST, PINNED AT THE COMPARATOR ITSELF.
    ///
    /// The whole-list test below was NOT ENOUGH, and the revert-check is what proved it: flipping
    /// `(None, Some(_)) => Greater` to `Less` left that test GREEN. The reason is worth writing
    /// down, because it generalises to every comparator test.
    ///
    /// Flipping ONE arm does not invert the ordering — it makes the comparator INCONSISTENT
    /// (`a < b` and `b < a` both true). `sort_by` with an inconsistent comparator returns an
    /// unspecified order, and that order happened to match what the test expected. So the test
    /// was passing by coincidence of sort internals, not because the rule held.
    ///
    /// A comparator is therefore asserted DIRECTLY, where there is no sort implementation between
    /// the rule and the assertion. Both arms, and both directions, so no single-arm edit can
    /// survive.
    #[test]
    fn the_comparator_puts_an_undated_file_after_a_dated_one_both_ways_round() {
        use std::cmp::Ordering;
        let dated = f("dated.gcode", 1, None, None, Some("2025-04-18T00:00:00Z"));
        let undated = f("undated.gcode", 1, None, None, None);
        // A plain `fn`, not a closure: `newest_first` takes `fn(&PilotFile) -> Option<&str>`,
        // whose elided lifetime is higher-ranked, and a closure cannot be inferred to that.
        fn date(x: &PilotFile) -> Option<&str> {
            x.last_printed.as_deref()
        }

        // Undated compared against dated: undated is GREATER, i.e. later in the list.
        assert_eq!(
            newest_first(&undated, &dated, date),
            Ordering::Greater,
            "an undated file must sort AFTER a dated one"
        );
        // And the mirror image. Asserting both is what makes a one-arm edit impossible to hide:
        // flip either arm alone and the comparator becomes inconsistent, which one of these two
        // assertions will always catch.
        assert_eq!(
            newest_first(&dated, &undated, date),
            Ordering::Less,
            "and a dated file must sort BEFORE an undated one"
        );

        // Two undated files fall back to the name, never to "equal", so the order is stable.
        let a = f("a.gcode", 1, None, None, None);
        let z = f("z.gcode", 1, None, None, None);
        assert_eq!(newest_first(&a, &z, date), Ordering::Less);
        assert_eq!(newest_first(&z, &a, date), Ordering::Greater);
    }

    /// THE RULE THAT MATTERS MOST. 63 of his 68 files have no print date. Sorting by "last
    /// printed" must still show all 68.
    ///
    /// Kept alongside the comparator test above, because this is the shape he actually sees. It
    /// is the weaker of the two: see that test for why a whole-list assertion cannot catch a
    /// one-arm comparator edit on its own.
    #[test]
    fn undated_files_sink_to_the_bottom_and_never_vanish() {
        let items = vec![
            f("never-printed-a.gcode", 1, Some("2025-09-18T00:00:00Z"), None, None),
            f("printed-recently.gcode", 1, Some("2024-12-19T00:00:00Z"), None, Some("2025-09-28T19:32:33Z")),
            f("never-printed-b.gcode", 1, Some("2025-09-19T00:00:00Z"), None, None),
            f("printed-long-ago.gcode", 1, Some("2024-12-19T00:00:00Z"), None, Some("2025-04-18T00:00:00Z")),
        ];
        let got = arranged(&items, Sort::LastPrinted, "");
        assert_eq!(got.len(), 4, "nothing may be dropped");
        assert_eq!(
            names(&got),
            vec![
                "printed-recently.gcode",
                "printed-long-ago.gcode",
                // Undated, in name order, below every dated one.
                "never-printed-a.gcode",
                "never-printed-b.gcode",
            ]
        );
    }

    /// A missing date is not 1970: it must not sort ABOVE a genuinely old print.
    #[test]
    fn a_missing_date_is_not_treated_as_the_epoch() {
        let items = vec![
            f("undated.gcode", 1, None, None, None),
            f("ancient.gcode", 1, None, None, Some("1999-01-01T00:00:00Z")),
        ];
        assert_eq!(names(&arranged(&items, Sort::LastPrinted, "")), vec!["ancient.gcode", "undated.gcode"]);
    }

    #[test]
    fn ties_fall_back_to_the_name_so_the_order_is_stable() {
        let same = "2025-09-18T00:00:00Z";
        let items = vec![
            f("zebra.gcode", 1, Some(same), None, None),
            f("apple.gcode", 1, Some(same), None, None),
            f("mango.gcode", 1, Some(same), None, None),
        ];
        let first_pass = arranged(&items, Sort::Modified, "");
        assert_eq!(names(&first_pass), vec!["apple.gcode", "mango.gcode", "zebra.gcode"]);
        // Twice, from a different starting order: same answer.
        let mut shuffled = items.clone();
        shuffled.reverse();
        let second_pass = arranged(&shuffled, Sort::Modified, "");
        assert_eq!(names(&second_pass), names(&first_pass));
    }

    #[test]
    fn largest_first_orders_by_size_then_name() {
        let items = vec![
            f("small.gcode", 616, Some("2025-09-18T00:00:00Z"), None, None),
            f("huge.gcode", 436_798_947, Some("2024-12-19T00:00:00Z"), None, None),
            f("mid-b.gcode", 1000, None, None, None),
            f("mid-a.gcode", 1000, None, None, None),
        ];
        assert_eq!(
            names(&arranged(&items, Sort::Largest, "")),
            vec!["huge.gcode", "mid-a.gcode", "mid-b.gcode", "small.gcode"]
        );
    }

    /// His folder really does start names with counts. A byte compare puts "100x" above "16x",
    /// which reads as a bug to anyone looking at the list.
    #[test]
    fn name_sort_compares_digit_runs_as_numbers() {
        let items = vec![
            f("100x Sovol SV08 MAX_Thimblet.gcode", 1, None, None, None),
            f("16x_Wyverns_60pct_SV08Max.gcode", 1, None, None, None),
            f("20_plate_Sovol macaroon.gcode", 1, None, None, None),
            f("9x_thing.gcode", 1, None, None, None),
        ];
        assert_eq!(
            names(&arranged(&items, Sort::Name, "")),
            vec![
                "9x_thing.gcode",
                "16x_Wyverns_60pct_SV08Max.gcode",
                "20_plate_Sovol macaroon.gcode",
                "100x Sovol SV08 MAX_Thimblet.gcode",
            ]
        );
    }

    #[test]
    fn name_sort_ignores_case() {
        let items = vec![
            f("zebra.3mf", 1, None, None, None),
            f("Apple.3mf", 1, None, None, None),
            f("mango.3mf", 1, None, None, None),
        ];
        assert_eq!(names(&arranged(&items, Sort::Name, "")), vec!["Apple.3mf", "mango.3mf", "zebra.3mf"]);
    }

    #[test]
    fn search_filters_before_the_sort_and_is_case_insensitive() {
        let items = vec![
            f("Dragon_big.gcode", 3, Some("2024-12-19T00:00:00Z"), None, None),
            f("paddle.gcode", 2, Some("2025-09-18T00:00:00Z"), None, None),
            f("dragon_small.gcode", 1, Some("2025-04-18T00:00:00Z"), None, None),
        ];
        let got = arranged(&items, Sort::Modified, "DRAGON");
        assert_eq!(names(&got), vec!["dragon_small.gcode", "Dragon_big.gcode"]);
        // Whitespace-only is not a search.
        assert_eq!(arranged(&items, Sort::Modified, "   ").len(), 3);
    }

    #[test]
    fn a_search_that_matches_nothing_returns_nothing_rather_than_everything() {
        let items = vec![f("paddle.gcode", 1, None, None, None)];
        assert!(arranged(&items, Sort::Name, "helicopter").is_empty());
    }

    /// Every sort must be total and lossless. A comparator that is not a strict weak ordering can
    /// make `sort_by` panic or drop rows; running all five over a mixed set is the cheap guard.
    #[test]
    fn every_sort_keeps_every_file() {
        let items = vec![
            f("a.gcode", 10, Some("2025-09-18T00:00:00Z"), Some("2025-09-19T00:00:00Z"), None),
            f("b.gcode", 10, None, None, Some("2025-08-19T00:00:00Z")),
            f("c.3mf", 5, Some("2024-12-19T00:00:00Z"), None, None),
            f("d.stl", 5, None, Some("2025-02-16T00:00:00Z"), Some("2025-02-17T00:00:00Z")),
            f("e.gcode", 99, None, None, None),
        ];
        for s in Sort::all() {
            let got = arranged(&items, s, "");
            assert_eq!(got.len(), items.len(), "{s:?} dropped a file");
            let mut got_names = names(&got);
            got_names.sort_unstable();
            assert_eq!(got_names, vec!["a.gcode", "b.gcode", "c.3mf", "d.stl", "e.gcode"], "{s:?}");
        }
    }

    #[test]
    fn the_sort_labels_are_the_phones_words() {
        assert_eq!(
            Sort::all().map(|s| s.label()),
            ["Last printed", "Last opened", "Last changed", "Name", "Largest first"]
        );
    }

    /// NEVER A DASH. The words have to say which of "the app forgot" and "I never printed it" is
    /// true, because a dash says neither.
    #[test]
    fn the_detail_line_says_not_printed_yet_rather_than_a_dash() {
        let never = f("x.gcode", 1, Some("2025-09-18T00:00:00Z"), None, None);
        let d = detail(&never, Sort::LastPrinted);
        assert!(d.contains("Not printed yet"), "{d}");
        assert!(!d.contains('—') && !d.contains('-'), "{d}");

        let unopened = detail(&never, Sort::LastOpened);
        assert!(unopened.contains("Not opened here yet"), "{unopened}");
    }

    #[test]
    fn the_detail_line_leads_with_the_hubs_own_size_wording() {
        let mut x = f("x.gcode", 133_409_088, Some("2025-09-18T00:00:00Z"), None, None);
        x.size_text = "127 MB".into();
        assert!(detail(&x, Sort::Modified).starts_with("127 MB · Changed "));
    }

    #[test]
    fn the_count_is_the_headline_and_names_the_unlisted_folders() {
        assert_eq!(count_text(1, 0), "1 file in your PrinterPilot folder");
        assert_eq!(count_text(68, 0), "68 files in your PrinterPilot folder");
        assert_eq!(
            count_text(68, 1),
            "68 files in your PrinterPilot folder, and 1 folder inside it that is not listed"
        );
        assert_eq!(
            count_text(68, 3),
            "68 files in your PrinterPilot folder, and 3 folders inside it that are not listed"
        );
    }

    #[test]
    fn relative_dates_read_as_english() {
        let now = chrono::DateTime::parse_from_rfc3339("2025-09-28T20:00:00Z")
            .unwrap()
            .with_timezone(&chrono::Utc);
        assert_eq!(relative_from("2025-09-28T19:59:30Z", now), "just now");
        assert_eq!(relative_from("2025-09-28T19:30:00Z", now), "30 minutes ago");
        assert_eq!(relative_from("2025-09-28T19:00:00Z", now), "an hour ago");
        assert_eq!(relative_from("2025-09-28T14:00:00Z", now), "6 hours ago");
        assert_eq!(relative_from("2025-09-27T14:00:00Z", now), "yesterday");
        assert_eq!(relative_from("2025-09-22T14:00:00Z", now), "6 days ago");
        assert_eq!(relative_from("2025-08-16T18:55:37Z", now), "6 weeks ago");
        assert_eq!(relative_from("2024-12-19T00:00:00Z", now), "9 months ago");
        assert_eq!(relative_from("2024-08-19T00:00:00Z", now), "a year ago");
        assert_eq!(relative_from("2023-01-01T00:00:00Z", now), "2 years ago");
        // A clock skew must not print "in -3 seconds".
        assert_eq!(relative_from("2025-09-28T20:00:30Z", now), "just now");
        // An unreadable date is shown as itself, not as a wrong guess.
        assert_eq!(relative_from("not a date", now), "not a date");
    }
}
