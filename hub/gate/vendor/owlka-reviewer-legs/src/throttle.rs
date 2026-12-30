//! Throttle + deadlock state for the T4 reviewer.
//!
//! State lives under `~/.claude/owlka_tier4_state/` so it does NOT collide with a private tooling T4
//! reviewer (`~/.claude/t4_state/`) running on the user's mini.
//!
//! Caps:
//!   - `PER_SESSION_CONCURRENT_CAP = 1`
//!   - `SYSTEM_CONCURRENT_CAP = 1`
//!
//! Tighter than T3 because each T4 spawns THREE external legs. Both
//! count + claim happen inside an exclusive flock to close the TOCTOU
//! window two concurrent T4s could exploit otherwise.
//!
//! Deadlock state (`deadlock.json` under `deadlock.lock`):
//!   - `{key: {count, last_verdict, last_ts}}` where `key = "{session}:{cmd_hash}"`.
//!   - Entries older than `DEADLOCK_TTL_SEC` are pruned on every R/M/W.

use std::env;
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process;
use std::time::{SystemTime, UNIX_EPOCH};

use serde_json::{json, Value};

use crate::ask_block::format_ask_block;

/// Per-session concurrent in-flight reviews. Matches Python source.
pub const PER_SESSION_CONCURRENT_CAP: usize = 1;
/// System-wide concurrent in-flight reviews. Matches Python source.
pub const SYSTEM_CONCURRENT_CAP: usize = 1;
/// 2nd consecutive NEEDS_REVISION on the same command → escalate.
pub const DEADLOCK_THRESHOLD: u32 = 2;
/// Forget deadlock entries older than this. Matches Python source.
pub const DEADLOCK_TTL_SEC: u64 = 3600;
/// Marker is considered stale after this many seconds without an
/// owning process.
pub const STALE_MARKER_TTL_SEC: u64 = 30 * 60;

/// Outcome of a throttle check.
#[derive(Debug)]
pub enum ThrottleDecision {
    /// Slot claimed; the returned `SlotGuard` releases on drop.
    Allowed(SlotGuard),
    /// Cap exceeded; the string is a validated 4-line ASK block.
    Throttled(String),
}

fn now_secs() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

fn home_dir() -> Option<PathBuf> {
    env::var_os("HOME").map(PathBuf::from)
}

fn state_root() -> Option<PathBuf> {
    let mut p = home_dir()?;
    p.push(".claude");
    p.push("owlka_tier4_state");
    Some(p)
}

fn concurrent_dir() -> Option<PathBuf> {
    let mut p = state_root()?;
    p.push("concurrent");
    Some(p)
}

fn history_dir() -> Option<PathBuf> {
    let mut p = state_root()?;
    p.push("history");
    Some(p)
}

fn deadlock_file() -> Option<PathBuf> {
    let mut p = state_root()?;
    p.push("deadlock.json");
    Some(p)
}

fn throttle_lock_path() -> Option<PathBuf> {
    let mut p = state_root()?;
    p.push("throttle.lock");
    Some(p)
}

fn deadlock_lock_path() -> Option<PathBuf> {
    let mut p = state_root()?;
    p.push("deadlock.lock");
    Some(p)
}

fn ensure_state_dirs() {
    if let Some(p) = concurrent_dir() {
        let _ = fs::create_dir_all(&p);
    }
    if let Some(p) = history_dir() {
        let _ = fs::create_dir_all(&p);
    }
}

/// Session id from `CLAUDE_CODE_SESSION`, capped at 64 chars.
pub fn session_id() -> String {
    env::var("CLAUDE_CODE_SESSION")
        .unwrap_or_else(|_| "unknown".to_string())
        .chars()
        .take(64)
        .collect()
}

// ── flock wrapper (Unix) ────────────────────────────────────────────

/// RAII flock guard. `claim_exclusive` opens the file with create+rw
/// using `std::fs::OpenOptions`, then calls `libc::flock(LOCK_EX)` on
/// the raw fd. Drop releases the lock and closes the file. No-op on
/// non-Unix (Owlka ships macOS).
#[derive(Debug)]
pub struct FileLock {
    #[cfg(unix)]
    _file: std::fs::File,
}

/// Result of a non-blocking flock attempt. `Open` failures mean the
/// lock file itself could not be created/opened; `WouldBlock` means
/// another live holder still owns the lock.
#[derive(Debug)]
pub enum FileLockTry {
    Acquired(FileLock),
    WouldBlock,
    Open,
}

impl FileLock {
    #[cfg(unix)]
    pub fn claim_exclusive(path: &Path) -> Option<Self> {
        use std::os::fd::AsRawFd;
        // Ensure parent dir exists. The caller is responsible for
        // running `ensure_state_dirs()` but be defensive.
        if let Some(parent) = path.parent() {
            let _ = fs::create_dir_all(parent);
        }
        let file = fs::OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .open(path)
            .ok()?;
        let fd = file.as_raw_fd();
        let r = unsafe { libc::flock(fd, libc::LOCK_EX) };
        if r != 0 {
            return None;
        }
        Some(Self { _file: file })
    }

    #[cfg(not(unix))]
    pub fn claim_exclusive(_path: &Path) -> Option<Self> {
        Some(Self {})
    }

    /// Non-blocking variant: returns `WouldBlock` if another live holder
    /// still owns the lock instead of waiting indefinitely.
    #[cfg(unix)]
    pub fn try_claim_exclusive(path: &Path) -> FileLockTry {
        use std::os::fd::AsRawFd;
        if let Some(parent) = path.parent() {
            let _ = fs::create_dir_all(parent);
        }
        let file = match fs::OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .open(path)
        {
            Ok(f) => f,
            Err(_) => return FileLockTry::Open,
        };
        let fd = file.as_raw_fd();
        let r = unsafe { libc::flock(fd, libc::LOCK_EX | libc::LOCK_NB) };
        if r != 0 {
            let err = std::io::Error::last_os_error();
            // On macOS/Linux EWOULDBLOCK == EAGAIN, so match the one value.
            if err.raw_os_error() == Some(libc::EWOULDBLOCK) {
                return FileLockTry::WouldBlock;
            }
            return FileLockTry::Open;
        }
        FileLockTry::Acquired(Self { _file: file })
    }

    #[cfg(not(unix))]
    pub fn try_claim_exclusive(_path: &Path) -> FileLockTry {
        FileLockTry::Acquired(Self {})
    }
}

impl Drop for FileLock {
    #[cfg(unix)]
    fn drop(&mut self) {
        use std::os::fd::AsRawFd;
        unsafe {
            libc::flock(self._file.as_raw_fd(), libc::LOCK_UN);
        }
        // `_file` drop closes the fd, releasing the lock implicitly too.
    }

    #[cfg(not(unix))]
    fn drop(&mut self) {}
}

// ── Marker liveness ─────────────────────────────────────────────────

fn parse_marker_pid(name: &str) -> Option<u32> {
    let parts: Vec<&str> = name.rsplitn(4, '_').collect();
    if parts.len() < 4 {
        return None;
    }
    parts[2].parse::<u32>().ok()
}

#[cfg(unix)]
fn pid_alive(pid: u32) -> bool {
    let r = unsafe { libc::kill(pid as i32, 0) };
    if r == 0 {
        return true;
    }
    let err = std::io::Error::last_os_error();
    // ESRCH = 3 = no such process. Anything else (EPERM = 1) → alive.
    err.raw_os_error() != Some(libc::ESRCH)
}

#[cfg(not(unix))]
fn pid_alive(_pid: u32) -> bool {
    true
}

fn marker_is_alive(marker: &Path, now: f64) -> bool {
    let meta = match fs::metadata(marker) {
        Ok(m) => m,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return false,
        Err(_) => return true,
    };
    let mtime = meta
        .modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0);
    if (now - mtime) > STALE_MARKER_TTL_SEC as f64 {
        let _ = fs::remove_file(marker);
        return false;
    }
    let name = match marker.file_name().and_then(|s| s.to_str()) {
        Some(n) => n,
        None => return true,
    };
    let Some(pid) = parse_marker_pid(name) else {
        return true;
    };
    if pid_alive(pid) {
        true
    } else {
        let _ = fs::remove_file(marker);
        false
    }
}

fn live_markers(now: f64) -> Vec<PathBuf> {
    let Some(dir) = concurrent_dir() else {
        return Vec::new();
    };
    let Ok(entries) = fs::read_dir(&dir) else {
        return Vec::new();
    };
    entries
        .flatten()
        .filter_map(|e| {
            let p = e.path();
            if marker_is_alive(&p, now) {
                Some(p)
            } else {
                None
            }
        })
        .collect()
}

fn count_per_session_concurrent(session: &str) -> usize {
    let prefix = format!("{session}_");
    live_markers(now_secs())
        .iter()
        .filter(|p| {
            p.file_name()
                .and_then(|s| s.to_str())
                .map(|n| n.starts_with(&prefix))
                .unwrap_or(false)
        })
        .count()
}

fn count_system_concurrent() -> usize {
    live_markers(now_secs()).len()
}

// ── Slot management ─────────────────────────────────────────────────

/// RAII concurrent-slot marker. Created by `check_throttle_and_claim`;
/// removed on drop.
#[derive(Debug)]
pub struct SlotGuard {
    path: Option<PathBuf>,
}

impl SlotGuard {
    fn create(session: &str) -> Option<Self> {
        let dir = concurrent_dir()?;
        let _ = fs::create_dir_all(&dir);
        let mut nonce_bytes = [0u8; 8];
        use rand::RngCore;
        rand::thread_rng().fill_bytes(&mut nonce_bytes);
        let nonce: String = nonce_bytes.iter().map(|b| format!("{b:02x}")).collect();
        let pid = process::id();
        let millis = (now_secs() * 1000.0) as u64;
        let name = format!("{session}_{pid}_{millis}_{nonce}");
        let path = dir.join(name);
        // O_EXCL semantics via OpenOptions: fail if file already exists.
        if fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&path)
            .is_err()
        {
            return None;
        }
        Some(Self { path: Some(path) })
    }
}

impl Drop for SlotGuard {
    fn drop(&mut self) {
        if let Some(p) = self.path.take() {
            let _ = fs::remove_file(&p);
        }
    }
}

/// Atomic check-and-claim under the throttle flock. Either:
///   - returns `Allowed(SlotGuard)`, OR
///   - returns `Throttled(<4-line ASK block>)`.
///
/// Mirrors `_check_throttle_and_claim` in the Python source.
pub fn check_throttle_and_claim(session: &str) -> ThrottleDecision {
    ensure_state_dirs();
    let Some(lock_path) = throttle_lock_path() else {
        return ThrottleDecision::Throttled(format_ask_block(
            "Owlka's safety reviewer cannot reach its working folder.",
            "The home directory the reviewer needs is missing, so no slot can be claimed and no review can run.",
            "Yes runs the command without a fresh review. No drops it; safer until the working folder is back.",
            "Yes = run without a fresh review. No = stop and fix the working folder.",
        ));
    };
    let _lock = match FileLock::try_claim_exclusive(&lock_path) {
        FileLockTry::Acquired(g) => g,
        FileLockTry::WouldBlock => {
            return ThrottleDecision::Throttled(format_ask_block(
                "Owlka's safety reviewer cannot claim its single-instance lock right now.",
                "Another live process holds the lock and we do not wait for it. No review can run until the lock is free.",
                "Yes runs the command without a fresh review. No drops it; safer until the lock is released.",
                "Yes = run without a fresh review. No = wait and try again.",
            ));
        }
        FileLockTry::Open => {
            return ThrottleDecision::Throttled(format_ask_block(
                "Owlka's safety reviewer cannot open its single-instance lock file.",
                "The lock file under the reviewer's working folder is unreachable. No review can run until that is fixed.",
                "Yes runs the command without a fresh review. No drops it; safer until the working folder is back.",
                "Yes = run without a fresh review. No = stop and fix the working folder.",
            ));
        }
    };

    let per_sess = count_per_session_concurrent(session);
    if per_sess >= PER_SESSION_CONCURRENT_CAP {
        return ThrottleDecision::Throttled(format_ask_block(
            "A second powerful command came in while another one in the same session is still being reviewed.",
            "Owlka only reviews one of these at a time per session so reviews stay fast and the phone does not get spammed.",
            "Yes runs this one without a fresh review. No drops it; the agent must retry after the other finishes.",
            "Yes = run without a fresh review. No = wait or take a different approach.",
        ));
    }

    let sys_concur = count_system_concurrent();
    if sys_concur >= SYSTEM_CONCURRENT_CAP {
        let plural = if sys_concur == 1 { "command is" } else { "commands are" };
        return ThrottleDecision::Throttled(format_ask_block(
            &format!(
                "{sys_concur} powerful {plural} already being reviewed across all your sessions on this computer."
            ),
            "Owlka caps the total at once so reviewer load does not slow your computer. This is about computer load, not this command.",
            "Yes runs this one without a fresh review. No drops it; the agent must retry after the others finish.",
            "Yes = run without a fresh review. No = wait or pick another approach.",
        ));
    }

    let Some(guard) = SlotGuard::create(session) else {
        return ThrottleDecision::Throttled(format_ask_block(
            "Owlka's safety reviewer could not create a tracking file for this review.",
            "The working folder is unwritable or a slot with the same name already exists. The review cannot start.",
            "Yes runs the command without a fresh review. No drops it; safer until the working folder is fixed.",
            "Yes = run without a fresh review. No = stop and fix the working folder.",
        ));
    };
    ThrottleDecision::Allowed(guard)
}

// ── Deadlock state ─────────────────────────────────────────────────

fn read_deadlock_state() -> Value {
    let Some(path) = deadlock_file() else {
        return json!({});
    };
    let Ok(text) = fs::read_to_string(&path) else {
        return json!({});
    };
    serde_json::from_str(&text).unwrap_or_else(|_| json!({}))
}

fn write_deadlock_state(state: &Value) {
    let Some(path) = deadlock_file() else {
        return;
    };
    ensure_state_dirs();
    // Atomic write: stage into `<path>.tmp`, then rename. Prevents a
    // crash mid-write from leaving a truncated deadlock.json.
    let tmp = match path.file_name().and_then(|n| n.to_str()) {
        Some(name) => path.with_file_name(format!("{name}.tmp")),
        None => return,
    };
    let mut f = match fs::File::create(&tmp) {
        Ok(f) => f,
        Err(_) => return,
    };
    if f.write_all(state.to_string().as_bytes()).is_err() {
        let _ = fs::remove_file(&tmp);
        return;
    }
    // Best-effort fsync before rename so the rename can't expose an
    // empty file if the OS reorders the write.
    let _ = f.sync_all();
    drop(f);
    if fs::rename(&tmp, &path).is_err() {
        let _ = fs::remove_file(&tmp);
    }
}

fn prune_deadlock(state: &mut Value, now: f64) {
    let cutoff = now - DEADLOCK_TTL_SEC as f64;
    let Some(obj) = state.as_object_mut() else {
        return;
    };
    obj.retain(|_, v| {
        v.get("last_ts").and_then(|t| t.as_f64()).unwrap_or(0.0) >= cutoff
    });
}

/// Increment the consecutive-NEEDS_REVISION counter for this command.
/// Returns the post-increment count.
pub fn bump_deadlock_count(session: &str, cmd_hash: &str) -> u32 {
    ensure_state_dirs();
    let now = now_secs();
    let Some(lock_path) = deadlock_lock_path() else {
        return 0;
    };
    let Some(_lock) = FileLock::claim_exclusive(&lock_path) else {
        return 0;
    };
    let mut state = read_deadlock_state();
    prune_deadlock(&mut state, now);
    let key = format!("{session}:{cmd_hash}");
    let entry = state
        .as_object_mut()
        .and_then(|o| {
            Some(o.entry(key.clone()).or_insert_with(|| {
                json!({"count": 0, "last_verdict": "", "last_ts": 0.0})
            }))
        });
    let new_count = if let Some(entry) = entry {
        let cur = entry.get("count").and_then(|v| v.as_u64()).unwrap_or(0) as u32;
        let cur = cur + 1;
        if let Some(obj) = entry.as_object_mut() {
            obj.insert("count".to_string(), json!(cur));
            obj.insert("last_verdict".to_string(), json!("NEEDS_REVISION"));
            obj.insert("last_ts".to_string(), json!(now));
        }
        cur
    } else {
        0
    };
    write_deadlock_state(&state);
    new_count
}

/// Drop the counter for `cmd_hash` (called on APPROVE / DEADLOCK
/// escalation so the same command landing later doesn't carry stale
/// state).
pub fn clear_deadlock(session: &str, cmd_hash: &str) {
    ensure_state_dirs();
    let now = now_secs();
    let Some(lock_path) = deadlock_lock_path() else {
        return;
    };
    let Some(_lock) = FileLock::claim_exclusive(&lock_path) else {
        return;
    };
    let mut state = read_deadlock_state();
    prune_deadlock(&mut state, now);
    if let Some(obj) = state.as_object_mut() {
        obj.remove(&format!("{session}:{cmd_hash}"));
    }
    write_deadlock_state(&state);
}

// ── History log ────────────────────────────────────────────────────

/// Append a verdict line to the per-session history JSONL. `reviewer_blocks`
/// is an optional list of (name, verdict, block) tuples; blocks are
/// truncated to 600 chars to bound the file size.
pub fn record_history(
    session: &str,
    ts: f64,
    verdict: &str,
    reviewer_blocks: Option<&[(String, String, String)]>,
) {
    let Some(dir) = history_dir() else {
        return;
    };
    let _ = fs::create_dir_all(&dir);
    let file = dir.join(format!("{session}.jsonl"));
    let mut entry = json!({ "ts": ts, "verdict": verdict });
    if let Some(blocks) = reviewer_blocks {
        let arr: Vec<Value> = blocks
            .iter()
            .map(|(n, v, b)| {
                json!({
                    "name": n,
                    "verdict": v,
                    "block": b.chars().take(600).collect::<String>(),
                })
            })
            .collect();
        if let Some(obj) = entry.as_object_mut() {
            obj.insert("reviewers".to_string(), json!(arr));
        }
    }
    if let Ok(mut f) = fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&file)
    {
        let _ = writeln!(f, "{}", entry);
    }
}


