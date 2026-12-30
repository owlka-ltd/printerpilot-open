//! Chronic reviewer-leg failure tracking.
//!
//! A leg that fails ONCE is routine (network blip, model hiccup) and the per-run `log_leg_failure`
//! operator line covers it. A leg that fails N CONSECUTIVE runs is a broken configuration (dead key,
//! revoked model access, wrong endpoint) that silently degrades every triple review to a two-leg
//! quorum — the GPT-leg 401s ran for two days with nothing louder than a buried log line. This module
//! makes chronic failure LOUD exactly once per outage:
//!
//! * every leg outcome is recorded (success resets the streak);
//! * when a leg's consecutive-failure count REACHES the threshold, ONE
//!   [`ChronicLegAlert`] is queued (never per-run spam — the `alerted`
//!   latch holds until the next success) and a loud operator line prints;
//! * the desktop drains the queue via [`take_pending_chronic_alerts`] and
//!   fires one push; `doctor` reads [`chronic_legs`] for a health line.
//!
//! State lives in a small JSON file (`~/.claude/owlka_reviewer_leg_health
//! .json` by default, `OWLKA_LEG_HEALTH_PATH` override) so the streak
//! survives a desktop restart — chronic means chronic across runs, not
//! within one process. All IO is best-effort: a broken state file can
//! degrade the alert, never a review.

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::Mutex;

use once_cell::sync::Lazy;

/// Consecutive failures at which a leg is declared CHRONIC.
pub const CHRONIC_THRESHOLD: u32 = 3;

/// One queued "this leg is chronically failing" alert.
#[derive(Debug, Clone)]
pub struct ChronicLegAlert {
    /// Leg name (`claude` / `gemini` / `gpt`).
    pub leg: String,
    /// Consecutive failed runs at alert time.
    pub consecutive: u32,
    /// Clamped detail from the most recent failure (already redacted by
    /// the leg-failure logger's caller — this module never sees raw keys).
    pub detail: String,
}

#[derive(Debug, Clone, Default, serde::Serialize, serde::Deserialize)]
struct LegState {
    consecutive: u32,
    /// Latched once the alert for the CURRENT streak has been queued, so a
    /// streak alerts exactly once however long it runs. Reset on success.
    alerted: bool,
    #[serde(default)]
    last_detail: String,
}

/// Pending alerts, drained by the desktop's outcome sink. Process-local by
/// design: an alert is fired by the process that OBSERVED the crossing.
static PENDING: Lazy<Mutex<Vec<ChronicLegAlert>>> = Lazy::new(|| Mutex::new(Vec::new()));

/// Serialises read-modify-write cycles on the state file within this
/// process (the legs run concurrently under `join_all`).
static STATE_LOCK: Lazy<Mutex<()>> = Lazy::new(|| Mutex::new(()));

/// Where the streak state lives. Env override for tests/dev; under
/// `cargo test` WITHOUT the override there is NO persistence (tests must
/// never scribble on the real user file — mirrors the held-release store).
fn health_path() -> Option<PathBuf> {
    if let Ok(p) = std::env::var("OWLKA_LEG_HEALTH_PATH") {
        let p = p.trim().to_string();
        if !p.is_empty() {
            return Some(PathBuf::from(p));
        }
    }
    if cfg!(test) || running_under_cargo_test() {
        return None;
    }
    std::env::var_os("HOME")
        .map(|h| PathBuf::from(h).join(".claude").join("owlka_reviewer_leg_health.json"))
}

/// Are we running inside a `cargo test` binary — of ANY crate?
///
/// WHY `cfg!(test)` IS NOT ENOUGH. `cfg!(test)` is evaluated when THIS crate is compiled, and it is
/// true only when this crate is compiled AS the test target. Built as a DEPENDENCY of another crate's
/// test binary — which is what `cargo test --workspace` does — it evaluates FALSE, so the guard
/// silently stopped guarding and the tests wrote into the live files.
///
/// The damage was measured, not theorised. `cargo test -p owlka-reviewer-legs` left the live counter
/// untouched (60 → 60), while workspace runs drove it 30 → 54 → 60 over an afternoon — and that fake
/// streak was read as a real reviewer outage on the user's machine and reported to him as one. The
/// same class had already filled `owlka-hooks-broken.log` with 5,396 entries and the resume trace with
/// 889 test rows against a sentinel window. Those are exactly the files someone reaches for to answer
/// "why didn't my approval work?", and on the day that question was asked they could not answer it.
///
/// Cargo runs test binaries from `target/<profile>/deps/`, so the executable's
/// own directory is the tell, and it holds whichever crate is under test.
fn running_under_cargo_test() -> bool {
    std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.ends_with("deps")))
        .unwrap_or(false)
}

fn read_state(path: &std::path::Path) -> HashMap<String, LegState> {
    let Ok(bytes) = std::fs::read(path) else {
        return HashMap::new();
    };
    serde_json::from_slice(&bytes).unwrap_or_default()
}

fn write_state(path: &std::path::Path, state: &HashMap<String, LegState>) {
    let Ok(bytes) = serde_json::to_vec(state) else { return };
    if let Some(dir) = path.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    let tmp = path.with_extension("json.tmp");
    let _ = std::fs::write(&tmp, &bytes).and_then(|()| std::fs::rename(&tmp, path));
}

/// Record one leg run's outcome. Called by `run_legs` for every leg it ran:
/// `ok` = the leg produced a parsed verdict. On the streak REACHING
/// [`CHRONIC_THRESHOLD`] (exactly once per streak), queues a
/// [`ChronicLegAlert`] and prints the loud operator line.
pub fn record_leg_outcome(leg: &str, ok: bool, detail: &str) {
    let Some(path) = health_path() else { return };
    let _guard = STATE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let mut state = read_state(&path);
    let entry = state.entry(leg.to_string()).or_default();
    if ok {
        entry.consecutive = 0;
        entry.alerted = false;
        entry.last_detail.clear();
    } else {
        entry.consecutive = entry.consecutive.saturating_add(1);
        // Keep the LAST NON-EMPTY detail. Overwriting unconditionally meant a
        // failure mode whose stderr is empty (the live `exit=1 child said:
        // (no output)` case) erased whatever the earlier, more informative
        // failure had said — so the one alert that did fire could not say why.
        if !detail.trim().is_empty() {
            entry.last_detail = detail.chars().take(200).collect();
        }
        // ── RE-ALERT AS IT WORSENS ─────────────────────────────
        // The latch fired once per streak and then went quiet forever, which
        // is right for spam and wrong for an outage that keeps growing:
        // silence became indistinguishable from health. When this was found,
        // the `claude` leg had been failing for 30 consecutive runs on ONE
        // alert — by the time it was fixed, 54. Re-alert on an escalating
        // ladder so a worsening outage keeps saying so without spamming.
        let ladder_hit = matches!(entry.consecutive, 3 | 10 | 30 | 100)
            || (entry.consecutive > 100 && entry.consecutive % 100 == 0);
        if entry.consecutive >= CHRONIC_THRESHOLD && (!entry.alerted || ladder_hit) {
            entry.alerted = true;
            let alert = ChronicLegAlert {
                leg: leg.to_string(),
                consecutive: entry.consecutive,
                detail: entry.last_detail.clone(),
            };
            eprintln!(
                "[owlka-reviewer] {leg} leg is CHRONICALLY FAILING ({} consecutive runs; \
                 last: {}) — reviews are degrading to fewer legs; check its key/model access",
                alert.consecutive, alert.detail
            );
            PENDING
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .push(alert);
        }
    }
    write_state(&path, &state);
}

/// Drain queued chronic alerts (the desktop fires one push per entry).
pub fn take_pending_chronic_alerts() -> Vec<ChronicLegAlert> {
    std::mem::take(&mut *PENDING.lock().unwrap_or_else(|e| e.into_inner()))
}

/// Legs currently at/over the chronic threshold, for the doctor health line:
/// `(leg, consecutive_failures, last_detail)`.
pub fn chronic_legs() -> Vec<(String, u32, String)> {
    let Some(path) = health_path() else {
        return Vec::new();
    };
    let _guard = STATE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let mut out: Vec<(String, u32, String)> = read_state(&path)
        .into_iter()
        .filter(|(_, s)| s.consecutive >= CHRONIC_THRESHOLD)
        .map(|(leg, s)| (leg, s.consecutive, s.last_detail))
        .collect();
    out.sort();
    out
}

