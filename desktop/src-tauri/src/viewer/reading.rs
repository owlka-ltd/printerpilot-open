//! A BIG G-CODE IS READ IN THE BACKGROUND, AND THE SCREEN SAYS HOW FAR IT HAS GOT. Port of the phone's `ToolpathParsing`,
//! `ToolpathPoll` and `LayerPreviewNote.reading` / `.stalled`.
//!
//! The real files are 400 MB and more. Asked the old way, the hub read the whole file before it answered, and the screen sat
//! there for minutes looking frozen. With `wait: false` the hub reads in its own thread and answers `202 {parsing: true, progress,
//! reason, fix}` until the file is ready. That is NOT a failure: the screen shows the progress and asks again. A hub that does not
//! know `wait` ignores it and answers as it always did, so an older hub needs nothing here.
//!
//! WHO DECIDES. Rust: whether a reply is "still reading", the words, how long to wait before asking again, and when to give
//! up (the hub's progress has not moved for `STALL_LIMIT` asks in a row: 15 minutes at 750 ms, because a slow Mac reading a
//! 2 GB file is not a fault). The webview only waits `retry_ms` and asks again.

use serde::Serialize;
use serde_json::Value;
use std::collections::HashMap;
use std::sync::{Mutex, OnceLock};

/// How long the screen waits between asks while the hub reads (the phone's 750 ms).
pub const POLL_MS: u64 = 750;
/// Asks in a row with no movement in the hub's progress before the screen gives up.
pub const STALL_LIMIT: usize = 1200;

pub const STALLED: &str = "The hub stopped making progress reading this file. Try again, or open it on your Mac.";

/// While the hub reads a big file in the background: "Reading the file: 43%".
pub fn reading_words(progress: Option<f64>) -> String {
    match progress.filter(|p| p.is_finite()) {
        None => "Reading the file".into(),
        Some(p) => format!("Reading the file: {}%", (p.clamp(0.0, 1.0) * 100.0).floor() as i64),
    }
}

/// The hub's `202 {parsing: true, progress, reason, fix}`.
#[derive(Debug, Clone, PartialEq)]
pub struct Parsing {
    /// 0..1, None when the hub did not say.
    pub progress: Option<f64>,
    pub reason: Option<String>,
}

/// Some only for a reply that says the hub is still reading. Every real answer (a summary, a window) has no `parsing`.
pub fn parsing_of(raw: &Value) -> Option<Parsing> {
    if raw.get("parsing").and_then(|v| v.as_bool()) != Some(true) {
        return None;
    }
    Some(Parsing {
        progress: raw.get("progress").and_then(|v| v.as_f64()).filter(|p| p.is_finite()),
        reason: raw.get("reason").and_then(|v| v.as_str()).filter(|s| !s.trim().is_empty()).map(str::to_string),
    })
}

/// What the screen shows instead of the picture while the hub reads, and when it asks again.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ReadingView {
    pub text: String,
    /// 0..1 for a bar; None draws a bar that just moves.
    pub progress: Option<f64>,
    pub reason: Option<String>,
    pub retry_ms: u64,
}

pub fn reading_view(p: &Parsing) -> ReadingView {
    ReadingView { text: reading_words(p.progress), progress: p.progress.map(|x| x.clamp(0.0, 1.0)), reason: p.reason.clone(), retry_ms: POLL_MS }
}

/// Counts asks in a row with the same progress. The phone's `ToolpathPoll` loop, as a value, so it is tested without a clock.
#[derive(Debug, Default, Clone)]
pub struct Tracker {
    last: Option<Option<f64>>,
    still: usize,
}

impl Tracker {
    /// Note one "still reading" answer. True when the hub has shown no movement for `limit` asks in a row.
    pub fn note(&mut self, progress: Option<f64>, limit: usize) -> bool {
        if self.last == Some(progress) {
            self.still += 1;
        } else {
            self.still = 0;
        }
        self.last = Some(progress);
        self.still >= limit
    }
}

fn trackers() -> &'static Mutex<HashMap<String, Tracker>> {
    static T: OnceLock<Mutex<HashMap<String, Tracker>>> = OnceLock::new();
    T.get_or_init(|| Mutex::new(HashMap::new()))
}

/// One "still reading" answer for `call` (a file and which call on it). Err with the stalled sentence when the hub has
/// stopped moving; the call's count is then cleared, so a deliberate retry starts fresh.
pub fn still_reading(call: &str, p: &Parsing, limit: usize) -> Result<ReadingView, String> {
    let mut m = trackers().lock().unwrap();
    if m.len() > 64 {
        m.clear();
    }
    let stalled = m.entry(call.to_string()).or_default().note(p.progress, limit);
    if stalled {
        m.remove(call);
        return Err(STALLED.into());
    }
    Ok(reading_view(p))
}

/// A real answer arrived: forget the count for this call.
pub fn done_reading(call: &str) {
    trackers().lock().unwrap().remove(call);
}

#[cfg(test)]
mod tests;
