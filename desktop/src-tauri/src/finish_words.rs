//! WHEN A PRINT OR A QUEUE WILL FINISH, IN WORDS. A bare clock time for a finish two days off reads as tonight, so the day
//! is judged by CALENDAR DAY in the viewer's time zone, never by hours:
//!
//!  * today: "21:38"
//!  * the next day: "21:38 +1"
//!  * any later day: "Thursday 31st at 21:38"
//!
//! The same table of cases (`tests/fixtures/finish_time_cases.json`) holds the Swift, TypeScript and Python versions to the
//! same words.

use chrono::{DateTime, TimeZone, Utc};

fn ordinal(day: u32) -> String {
    let suffix = match (day % 100, day % 10) {
        (11..=13, _) => "th",
        (_, 1) => "st",
        (_, 2) => "nd",
        (_, 3) => "rd",
        _ => "th",
    };
    format!("{day}{suffix}")
}

/// Whole calendar days from `now`'s day to `at`'s day in `tz`. Negative for a day already gone.
pub fn days_ahead<Tz: TimeZone>(at: DateTime<Utc>, now: DateTime<Utc>, tz: &Tz) -> i64 {
    let day = |d: DateTime<Utc>| d.with_timezone(tz).date_naive();
    (day(at) - day(now)).num_days()
}

/// None for a day already gone: each screen keeps its own wording for that.
pub fn finish_when<Tz: TimeZone>(at: DateTime<Utc>, now: DateTime<Utc>, tz: &Tz) -> Option<String>
where
    Tz::Offset: std::fmt::Display,
{
    let local = at.with_timezone(tz);
    match days_ahead(at, now, tz) {
        d if d < 0 => None,
        0 => Some(local.format("%H:%M").to_string()),
        1 => Some(local.format("%H:%M +1").to_string()),
        _ => {
            let day: u32 = local.format("%-d").to_string().parse().unwrap_or(0);
            Some(format!("{} {} at {}", local.format("%A"), ordinal(day), local.format("%H:%M")))
        }
    }
}

/// `finish_when`, with the dated form ("Fri 16 Oct, 09:12") kept for a day already gone.
pub fn finish_or_date<Tz: TimeZone>(at: DateTime<Utc>, now: DateTime<Utc>, tz: &Tz) -> String
where
    Tz::Offset: std::fmt::Display,
{
    finish_when(at, now, tz).unwrap_or_else(|| crate::jobs::day_time(at, tz))
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::{FixedOffset, NaiveDate};

    /// The offset in force at `at` for the zones the table uses. The crate carries no zone database, so the table's clock
    /// changes are written out here.
    fn offset(zone: &str, at: DateTime<Utc>) -> FixedOffset {
        let utc = |y, m, d| NaiveDate::from_ymd_opt(y, m, d).unwrap().and_hms_opt(1, 0, 0).unwrap().and_utc();
        let hours = match zone {
            "Europe/London" if at >= utc(2027, 3, 28) && at < utc(2027, 10, 31) => 1,
            "Europe/London" => 0,
            "America/Los_Angeles" => -8,
            "Pacific/Auckland" => 13,
            other => panic!("no offset written for {other}"),
        };
        FixedOffset::east_opt(hours * 3600).unwrap()
    }

    /// A zone whose offset follows the instant, as a real zone's does, so a clock change between now and the finish counts.
    #[derive(Clone, Copy, Debug)]
    struct Zone(&'static str);
    #[derive(Clone, Copy, Debug)]
    struct ZoneOffset(Zone, FixedOffset);
    impl chrono::Offset for ZoneOffset {
        fn fix(&self) -> FixedOffset {
            self.1
        }
    }
    impl std::fmt::Display for ZoneOffset {
        fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
            self.1.fmt(f)
        }
    }
    impl TimeZone for Zone {
        type Offset = ZoneOffset;
        fn from_offset(o: &ZoneOffset) -> Self {
            o.0
        }
        fn offset_from_local_date(&self, _: &NaiveDate) -> chrono::LocalResult<ZoneOffset> {
            chrono::LocalResult::None
        }
        fn offset_from_local_datetime(&self, _: &chrono::NaiveDateTime) -> chrono::LocalResult<ZoneOffset> {
            chrono::LocalResult::None
        }
        fn offset_from_utc_date(&self, d: &NaiveDate) -> ZoneOffset {
            self.offset_from_utc_datetime(&d.and_hms_opt(0, 0, 0).unwrap())
        }
        fn offset_from_utc_datetime(&self, t: &chrono::NaiveDateTime) -> ZoneOffset {
            ZoneOffset(*self, offset(self.0, t.and_utc()))
        }
    }

    // MUTATION: judge the day by hours, ignore the zone, or give 11th to 13th "st"/"nd"/"rd" -> fails.
    #[test]
    fn the_shared_table_of_cases() {
        let table: serde_json::Value = serde_json::from_str(include_str!("../../../tests/fixtures/finish_time_cases.json")).unwrap();
        let cases = table["cases"].as_array().unwrap();
        assert!(cases.len() > 25);
        for c in cases {
            let at = |k: &str| c[k].as_str().unwrap().parse::<DateTime<Utc>>().unwrap();
            let zone = match c["tz"].as_str().unwrap() {
                "Europe/London" => Zone("Europe/London"),
                "America/Los_Angeles" => Zone("America/Los_Angeles"),
                "Pacific/Auckland" => Zone("Pacific/Auckland"),
                other => panic!("no zone for {other}"),
            };
            assert_eq!(finish_when(at("at"), at("now"), &zone).as_deref(), c["text"].as_str(), "{}", c["name"]);
        }
    }
}
