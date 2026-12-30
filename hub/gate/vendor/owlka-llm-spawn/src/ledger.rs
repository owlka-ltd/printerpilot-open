//! ledger — the record of which process GROUPS are Owlka's own background work.
//!
//! THE PROBLEM THIS SOLVES. The approval subsystem carded itself into a loop: 471 internal Claude
//! sessions in one window, ~4.5 LLM spawns per card. The owner killed every daemon and every Claude
//! process he could find and it did not stop. Afterwards the question was simply: which of the several
//! hundred processes on this Mac are Owlka's to kill, and which are the owner's? Nothing on the box
//! could answer it.
//!
//! WHY THE OBVIOUS ANSWERS DO NOT WORK (both falsified, do not re-propose):
//!
//!   * ENVIRONMENT MARKERS. A child inherits its parent's environment, so an env marker can only ever
//!     mean "descended from something Owlka spawned". It can never mean "IS the thing Owlka spawned".
//!     A count found ZERO processes carrying `CLAUDE_AUTONOMOUS_ID` anyway.
//!   * A TTY. Wrong in BOTH directions: the phone conversation worker is the
//!     owner's interactive session and has no TTY, while the alert responder is
//!     background automation and has one.
//!
//! ANCESTRY IS THE SURVIVING LEAD — but plain ancestry has a fatal hole of its
//! own: when a parent dies its children re-parent to launchd, and the link to
//! Owlka is gone. During a runaway, parents dying is the NORMAL case. So a
//! reaper built on live parent-pointers goes blind exactly when it is needed.
//!
//! WHAT THIS USES INSTEAD: the PROCESS GROUP. Every LLM spawn in this workspace
//! is already created with `process_group(0)`, making the child a group leader
//! whose whole subtree shares one pgid. A process group is ancestry MATERIALISED
//! IN THE KERNEL:
//!
//!   * it is a per-process property, so "is in group G" is a fact about the
//!     process itself, not about a chain that can rot (unlike an env marker);
//!   * it SURVIVES RE-PARENTING — an orphan keeps its pgid when its parent dies
//!     and launchd adopts it (unlike a live ppid walk);
//!   * a group can be signalled as one unit, so a subtree dies together rather
//!     than leaving a trail of orphans behind each kill.
//!
//! This ledger is the missing half: the record of which pgids Owlka created, so
//! a reaper can tell Owlka's groups from the owner's. Every group registered
//! here was created by this crate's spawn path, which serves exactly one
//! customer — the approval pipeline's reviewer / writer / grader / investigator
//! legs. That is background pipeline work by construction, which is why the
//! disposition is not a parameter: **if it is in this ledger, Owlka made it, and
//! Owlka may stop it.** The owner's own interactive sessions never enter here,
//! and a process the ledger does not name is never a candidate for reaping.
//!
//! THE FILE. Append-only, one record per line, tab-separated, on disk rather
//! than in memory because the writers and the reader are DIFFERENT PROCESSES:
//! the gate hook sidecar spawns the reviewer legs, the desktop app runs the
//! reaper. Two record kinds:
//!
//! ```text
//! +\t<pgid>\t<started_unix>\t<role>
//! -\t<pgid>
//! ```
//!
//! `+` opens a group, `-` closes it when the spawn completes. [`load`] replays
//! the file in order, so a `-` erases the matching `+`. Writes are single small
//! `O_APPEND` writes, which the kernel does not interleave, so concurrent
//! writers cannot corrupt each other's lines.
//!
//! RESIDUAL RISK, stated plainly: pgids are recycled by the kernel. If a spawn
//! record is never closed (the writing process crashed) and the kernel later
//! reissues that pgid to something of the owner's, this ledger would name the
//! owner's process. Three things bound that: `-` is written on every normal
//! completion including failures and timeouts; [`load`] drops entries older than
//! [`ENTRY_TTL_SECS`]; and the reader is required to re-verify the group leader's
//! start time against `started_unix` before acting. It is bounded, not zero.

use std::io::Write;
use std::path::PathBuf;
use std::time::{SystemTime, UNIX_EPOCH};

/// Entries older than this are ignored by [`load`] and dropped by [`compact`].
/// An LLM spawn is bounded by a per-model timeout measured in minutes; a record
/// still open after six hours is a leak from a crashed writer, not live work,
/// and keeping it alive is what would let a recycled pgid become dangerous.
pub const ENTRY_TTL_SECS: u64 = 6 * 60 * 60;

/// Rewrite the file once it passes this size. At ~48 bytes a record, the whole flood (471 internal
/// sessions) was about 45 KiB, so this is many floods' worth of headroom and compaction is a rare
/// event, not a hot path.
pub const COMPACT_THRESHOLD_BYTES: u64 = 1024 * 1024;

/// One open process group: a subtree of Owlka's own background pipeline work.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Entry {
    /// The process-group id. Equal to the leader's pid at spawn time.
    pub pgid: i32,
    /// Wall-clock seconds when the group was created, as recorded by the
    /// spawner. A reader MUST compare this against the live leader's actual
    /// start time before signalling — that comparison is what makes a recycled
    /// pgid detectable.
    pub started_unix: u64,
    /// Human label for the log only, derived from the spawn's working directory
    /// (`owlka-tier4-cwd` → the reviewer/investigator legs, `owlka-writer-cwd` →
    /// the card writer). Never used to decide anything.
    pub role: String,
}

/// Where the ledger lives. `OWLKA_PROCESS_LEDGER` overrides it so tests are
/// hermetic and can never read or write the real one.
pub fn path() -> PathBuf {
    if let Some(p) = std::env::var_os("OWLKA_PROCESS_LEDGER") {
        return PathBuf::from(p);
    }
    let home = std::env::var_os("HOME").map(PathBuf::from).unwrap_or_default();
    home.join("Library/Application Support/Owlka/product-spawn-ledger.tsv")
}

fn now_unix() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0)
}

/// Tabs and newlines would break the record framing; the role is a log label,
/// so replacing them is lossless for every purpose it serves.
fn sanitise(role: &str) -> String {
    role.chars()
        .map(|c| if c == '\t' || c == '\n' || c == '\r' { ' ' } else { c })
        .take(64)
        .collect()
}

/// Derive the log label from a spawn's working directory. The RCA identified
/// every actor in the flood by exactly this field, so it is the label that will
/// mean something to whoever reads the reaper log next.
pub fn role_for_cwd(cwd: &std::path::Path) -> String {
    let s = cwd.to_string_lossy();
    if s.contains("owlka-tier4-cwd") {
        "reviewer/investigator".to_string()
    } else if s.contains("owlka-writer-cwd") {
        "card writer".to_string()
    } else {
        format!("pipeline ({})", cwd.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_else(|| "?".into()))
    }
}

fn append(line: &str) {
    let p = path();
    // TEST FENCE, and it is not a formality here. `path()` falls back to the OWNER'S live
    // `product-spawn-ledger.tsv` whenever `OWLKA_PROCESS_LEDGER` is unset, and `register` sits on the
    // real spawn path — so any `cargo test --workspace` that reaches a spawn site would write test rows
    // into the file THE REAPER READS to decide what to signal. That is worse than ordinary log pollution:
    // a stale fixture pgid in the live ledger is a licence to kill whatever process now holds that id.
    //
    // `live_append_blocked` is the workspace's one fence (owlka-vocab), not a
    // local lookalike: it allows the write when the path is under the temp dir,
    // which is how this module's own tests still assert on ledger content.
    if owlka_vocab::live_append_blocked(&p) {
        return;
    }
    if let Some(dir) = p.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    // Best-effort by design. A ledger write that fails must never take down a
    // spawn: the cost of a missed record is one process group the reaper cannot
    // name, and it is still reachable by the reaper's image-path anchor. The
    // cost of propagating the error would be a broken card pipeline.
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(&p) {
        let _ = f.write_all(line.as_bytes());
    }
}

/// Record that `pgid` is a group Owlka just created. Call immediately after a
/// successful spawn, with the child's pid (which is the pgid, because the spawn
/// used `process_group(0)`).
pub fn register(pgid: i32, role: &str) {
    if pgid <= 1 {
        // pid 0 and 1 are the kernel and launchd. Recording either would invite
        // a reader to signal them. Refuse at the source.
        return;
    }
    // THE CATASTROPHIC MISTAKE THIS PREVENTS. A ledger entry names a process
    // GROUP, and the reader may signal that group as one unit. If a caller
    // registers without having created a new group first, the pgid it passes is
    // its OWN group — the desktop app's — and the reaper would be handed a
    // licence to kill the app, the owner's remote access, and itself.
    //
    // Every registering spawn site must set `process_group(0)` before spawning.
    // `registration_never_names_our_own_group` guards the rule at runtime and
    // `every_ledger_registration_site_creates_its_own_group` guards it at the
    // source level, because this must not depend on a human remembering.
    #[cfg(unix)]
    {
        let ours = unsafe { libc::getpgid(0) };
        if pgid == ours {
            eprintln!(
                "[owlka-llm-spawn] ledger: REFUSING to register pgid {pgid} — that is THIS \
                 process's own group. The spawn did not call process_group(0), so recording it \
                 would let the reaper signal Owlka itself. Fix the spawn site; nothing recorded."
            );
            return;
        }
    }
    append(&format!("+\t{}\t{}\t{}\n", pgid, now_unix(), sanitise(role)));
}

/// Record that the group is finished. Call on EVERY exit path — success,
/// non-zero exit, timeout, and spawn-wait failure — because an unclosed record
/// is the only thing that makes pgid recycling dangerous.
pub fn release(pgid: i32) {
    if pgid <= 1 {
        return;
    }
    append(&format!("-\t{}\n", pgid));
}

/// RAII handle for one open group: [`register`] on construction, [`release`] on
/// drop.
///
/// Every spawn site has many exit paths — clean exit, non-zero exit, timeout,
/// wait failure, and an early `return` on a torn pipe. An unclosed record is the
/// ONLY thing that makes pgid recycling dangerous, so closing it must not depend
/// on a human remembering every branch. Drop runs on all of them, including
/// unwind.
pub struct OpenGroup(i32);

impl OpenGroup {
    pub fn register(pgid: i32, role: &str) -> Self {
        register(pgid, role);
        Self(pgid)
    }
    pub fn pgid(&self) -> i32 {
        self.0
    }
}

impl Drop for OpenGroup {
    fn drop(&mut self) {
        release(self.0);
    }
}

/// PURE replay of a ledger's text into the set of groups still open. Split from
/// the file read so the framing rules are unit-testable without a filesystem.
///
/// `now` lets a test pin the clock. Order matters: a `-` erases an earlier `+`,
/// and a later `+` for a recycled pgid reopens it.
pub fn parse(text: &str, now: u64) -> Vec<Entry> {
    let mut open: Vec<Entry> = Vec::new();
    for line in text.lines() {
        let mut f = line.split('\t');
        match f.next() {
            Some("+") => {
                let (Some(pgid), Some(started)) = (
                    f.next().and_then(|s| s.parse::<i32>().ok()),
                    f.next().and_then(|s| s.parse::<u64>().ok()),
                ) else {
                    continue; // torn or malformed line — skip, never guess
                };
                if pgid <= 1 {
                    continue;
                }
                let role = f.next().unwrap_or("").to_string();
                open.retain(|e| e.pgid != pgid);
                open.push(Entry { pgid, started_unix: started, role });
            }
            Some("-") => {
                if let Some(pgid) = f.next().and_then(|s| s.parse::<i32>().ok()) {
                    open.retain(|e| e.pgid != pgid);
                }
            }
            _ => continue,
        }
    }
    // Age out. An entry this old is a leak from a crashed writer; treating it as
    // live is what would let a recycled pgid name one of the owner's processes.
    open.retain(|e| now.saturating_sub(e.started_unix) <= ENTRY_TTL_SECS);
    open
}

/// The groups Owlka currently has open, read from disk. Missing file → empty,
/// which means the reaper falls back to its image-path anchor and reaps less.
/// Failing toward reaping LESS is the safe direction for this component.
pub fn load() -> Vec<Entry> {
    let text = std::fs::read_to_string(path()).unwrap_or_default();
    parse(&text, now_unix())
}

/// Rewrite the file down to the still-open entries once it grows past
/// [`COMPACT_THRESHOLD_BYTES`]. Called by the reader, never by a spawn.
///
/// The rename can lose a record appended in the instant between the read and
/// the swap. That is a deliberate trade: the alternative is an advisory lock on
/// the spawn hot path. A lost record costs one un-named process group, which the
/// image-path anchor still catches and which the next spawn re-establishes.
pub fn compact() {
    let p = path();
    let Ok(meta) = std::fs::metadata(&p) else { return };
    if meta.len() < COMPACT_THRESHOLD_BYTES {
        return;
    }
    let open = load();
    let mut body = String::new();
    for e in &open {
        body.push_str(&format!("+\t{}\t{}\t{}\n", e.pgid, e.started_unix, e.role));
    }
    let tmp = p.with_extension("tsv.compacting");
    if std::fs::write(&tmp, body).is_ok() {
        let _ = std::fs::rename(&tmp, &p);
    }
}

