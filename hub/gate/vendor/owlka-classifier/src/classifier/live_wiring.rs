//! WHERE THE LIVE GATE WIRING ACTUALLY IS — liveness by RESOLUTION, not by spelling.
//!
//! ## CLOSED QUESTIONS - asked, measured, and declined
//!
//! Recorded here rather than scattered, because a question someone can see was ASKED AND ANSWERED does
//! not get reopened, and one that was quietly dropped does. All three came out of the card-volume
//! audit behind #985, #986, #988 and #989. Measurements are on a 256-command corpus (the 30 days to
//! carrying full command text in `~/.claude/asks-rust.sqlite3`), replayed through the real pipeline
//! with `owlka-approval-pipeline`'s `gate_replay`, against `main` at `9ae27217`.
//!
//! ### 1. Resolve a RELATIVE gate-family path against a `cd` in the command
//!
//! BUILT, MEASURED, DECLINED. [`LiveWiringRoots::covers_relative`] errs toward
//! "live" for a relative path because the classifier has no cwd - but the
//! COMMAND often carries one. A discriminator was written that resolved a
//! relative path against a single literal `cd` into a POSITIVELY IDENTIFIED
//! throwaway root (the system temp roots, `~/.claude/worktrees/<task>/`,
//! `~/code/owlka-worktrees/<task>/`). It worked, and the live checkout still
//! floored.
//!
//! It bought **6 cards**: `full_auto/approve` 146 -> 140, or 1.40 -> 1.35 per
//! gated hour, and **zero in either assisted arm**. An estimate of 47 from
//! grepping command text did not survive replaying the actual pipeline.
//!
//! Declined because 0.06 cards/hour does not justify relaxing the most
//! safety-critical classification in the gate, and because it contradicted
//! `live_wiring_invariant::a_relative_write_from_an_unlinked_repo_cards_and_that_is_the_known_residue`
//! at the level of that test's PREMISE ("the classifier has no cwd"), not its
//! fixture. The invariant was left untouched.
//!
//! ### 2. Stop `resolve_deepest_existing` walking up to a live ancestor
//!
//! CONSIDERED, DECLINED, NOT ATTEMPTED. A non-existent path under
//! `~/.claude/worktrees/...` resolves to its deepest EXISTING ancestor, which is
//! a live root, so a worktree copy reads as `ByResolution`. 17 cards sit behind
//! it (0.16/hour). Walking up is a genuinely conservative property, and changing
//! how the gate resolves paths for that gain is a worse version of question 1.
//!
//! ### 1+2 REOPENED FOR SCRATCH WORKTREES ONLY
//!
//! The "6 cards" measurement did not count what one such card costs. The owner was carded, through the
//! agent's ask-owner route, for an edit to a scratch worktree's copy of the auto-push library, under
//! the false sentence "this copy is linked into the live configuration"
//! (`a real ask`). Both halves are now answered, for
//! `~/.claude/worktrees/<name>/` ONLY: a relative path after a sole leading `cd` into one is anchored
//! there (`command_rules::sole_cd_into_scratch_worktree`), and a path that still resolves inside one,
//! with no live link covering it, is source ([`LiveWiringRoots::is_unlinked_scratch_checkout`]). An
//! ordinary repo keeps the documented residue unchanged.
//!
//! ### 3. "Tier C": auto-approve reversible git mutations
//!
//! VOID. The 22 remaining cards in that bucket are branch publishes, which are
//! not reversible and card correctly. There was nothing else in the bucket.
//!
//! ### Where the rate actually landed
//!
//! 2.75 cards/hour historically (286 cards / 104.0 gated hours, hook ledger) ->
//! **1.40/hour** with a healthy reviewer, **1.93/hour** with the reviewer
//! escalating or unavailable. It does NOT reach the owner's 1.0/hour target, and
//! the residual is dominated by genuine writes: of 146 cards in
//! `full_auto/approve`, 80 are gate-family writes, 27 ssh-unverifiable, 22
//! branch publishes, 8 folder deletes, 9 other. **The next gain is not another
//! classifier tweak.**
//!
//! ## The defect this closes
//!
//! [`super::is_live_gate_wiring`] used to answer "is this the copy in force?"
//! purely from how the path was SPELLED. Its whole justification for letting
//! full auto auto-run a `shared/hooks/*.sh` edit was that "nothing on the machine
//! behaves differently until the file is INSTALLED to `~/.claude/hooks/`".
//!
//! On the owner's machine that premise is FALSE, and measurably so:
//!
//! ```text
//! $ readlink ~/.claude/hooks
//! /Users/alex/code/our internal tooling/shared/hooks
//! ```
//!
//! `~/.claude/hooks` is a DIRECTORY SYMLINK into the working copy. There is no
//! install step. Editing `shared/hooks/merge_gate.py` IS editing the live
//! PreToolUse hook — and the Owlka gate's own isolated `claude-config/settings.json`
//! wires four of its PreToolUse entries through that link
//! (`printer-safety-check.sh`, `merge_gate_hook.sh`, `review_level_gate_hook.sh`,
//! `relay_deploy_gate_hook.sh`). So in FULL AUTO an agent could silently rewrite
//! the hooks that decide what needs the owner's approval, with no card and no
//! reviewer. That is the one edit that must never be silent, because it disarms
//! the mechanism that would have caught everything else.
//!
//! ## Symlink resolution alone is NOT enough
//!
//! `shared/lib/*.py` is also gate-family, is also classed SOURCE, and is also
//! live — but by ABSOLUTE-PATH REFERENCE, not by a link:
//!
//! ```text
//! shared/hooks/hook_telemetry_wrapper.sh:39: LIB_DIR="$HOME/code/our internal tooling/shared/lib"
//! shared/hooks/drift_check_trigger.sh:59:    AUTO_PUSH_LIB="$CONTROLPLANE/shared/lib"
//! ```
//!
//! Canonicalising the candidate path would never reach it. So a live root is
//! taken at the resolved target AND, for a DIRECTORY link, at its parent — the
//! module tree the linked hooks import their libraries from. That one extra level
//! is bounded and cheap: only paths that ALREADY matched a
//! [`crate::patterns::SAFETY_LAYER_PATH_PATTERNS`] row ever reach [`LiveWiringRoots::covers`],
//! and the only rows that can match under such a parent are the gate-family ones
//! we want (`shared/hooks/*.{sh,py}`, `shared/lib/*.py`).
//!
//! ## The safety property: resolution is MONOTONE
//!
//! Resolution can only ever ADD liveness. The lexical positive-identifications in
//! [`super::is_live_gate_wiring`] are evaluated FIRST and are never overturned by
//! what the filesystem says, so a hostile or broken link can never make a
//! lexically-live path look like source. Every filesystem answer is therefore a
//! one-way ratchet toward carding.
//!
//! ## What is deliberately NOT defended against
//!
//! * **TOCTOU.** The link could be re-pointed between classification and
//!   execution. A PreToolUse classifier runs strictly before the tool, so this
//!   cannot be closed here at all. It is bounded by the monotone property above
//!   plus the fact that re-pointing the link is itself a `~/.claude/…` write,
//!   which is lexically live and cards in every mode.
//! * **Relative candidate paths.** A path with no leading `/`, `~` or `$HOME` is
//!   left to the lexical layer, because resolving it needs a cwd this function
//!   does not have and guessing one would invent a path the user never wrote.
//!   (The lexical layer already resolves the dangerous bare spelling `.claude/…`
//!   toward LIVE.)
//! * **Hardlinks and bind/firmlink mounts.** `canonicalize` cannot see them: a
//!   hardlinked hook has two equally-real paths and no link to follow. Checked on
//!   this machine and none exist today (`~/.claude/hooks` is a symlink, verified
//!   by `readlink` + `stat`), but a hardlinked hook would still classify as
//!   source. Closing it needs device+inode identity, which is a bigger change
//!   than tonight's.
//!
//! ## I/O in the classifier
//!
//! The parent module's header says "pure logic, no I/O". This module is the ONE
//! exception and it is memoised: the probe is a single `read_dir` of each live
//! config directory plus a `canonicalize` per symlink found, run at most once per
//! (HOME, CLAUDE_CONFIG_DIR) pair per process. The gate hook is a short-lived
//! process, so that is a handful of syscalls on the blocking path. A config dir
//! that EXISTS but cannot be read sets [`LiveWiringRoots::degraded`], and a
//! degraded probe answers LIVE for everything that reaches it — fail-closed, and
//! bounded to the gate-family population.

use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};

// ── TEST-ONLY WORK COUNTER ─────────────────────────────────────
//
// `a_pathological_relative_path_is_cheap` used to guard the O(path-depth x
// roots) regression with a 500 ms wall clock, and a loaded CI box missed that
// budget by 1.97 ms in a crate the PR had not touched. The budget was never
// the property. The property is that the overlap loop below is bounded by the
// deepest ROOT's component count and not by the candidate PATH's, and that is
// a COUNT — measurable exactly, on any box, at any load.
//
// Thread-local, not a global atomic: this crate's tests run in parallel and a
// sibling test calling `covers` on another thread would otherwise land inside
// the measured window. `covers_relative` is synchronous, so the count a thread
// reads back is only ever the work that thread asked for.


/// Compiled out of the shipped gate entirely — the guard must cost the
/// blocking classification path nothing.
#[inline(always)]
fn note_overlap_comparison() {}

/// The directories whose contents ARE the live gate wiring on this machine,
/// after following every link out of the live config dirs.
#[derive(Debug, Default, Clone)]
pub struct LiveWiringRoots {
    roots: Vec<PathBuf>,
    /// The canonical live config DIRECTORIES themselves (`~/.claude`,
    /// `claude-config`, the launchd dirs), as distinct from the link targets and
    /// promoted parents found inside them. Kept apart because a scratch
    /// worktree parked under `~/.claude/worktrees/` sits inside the `~/.claude`
    /// root by location only — see [`Self::is_unlinked_scratch_checkout`].
    config_dirs: Vec<PathBuf>,
    /// A live config dir exists but could not be read. Answer LIVE for
    /// everything rather than guess — see the module header.
    degraded: bool,
}

/// Directories that hold live wiring by definition and are therefore probed for
/// links out of them. Kept here rather than in the caller so the probe and the
/// lexical positive-IDs in `is_live_gate_wiring` cannot drift apart.
fn probe_dirs(home: Option<&str>, config_dir: Option<&str>) -> Vec<PathBuf> {
    let mut dirs: Vec<PathBuf> = Vec::new();
    if let Some(c) = config_dir {
        if !c.is_empty() {
            dirs.push(PathBuf::from(c));
        }
    }
    if let Some(h) = home {
        if !h.is_empty() {
            dirs.push(Path::new(h).join(".claude"));
            dirs.push(Path::new(h).join("Library/LaunchAgents"));
        }
    }
    dirs.push(PathBuf::from("/Library/LaunchAgents"));
    dirs.push(PathBuf::from("/Library/LaunchDaemons"));
    dirs
}

/// A resolved link target's PARENT is only taken as a live root when it is a
/// real project-depth directory. Without this, a stray link such as
/// `~/.claude/scratch -> /Users/me/code` would promote `/Users/me` to a live
/// root and card every gate-family write anywhere under the home directory —
/// over-carding, which is itself a safety failure.
fn parent_is_safe_to_promote(parent: &Path, home: Option<&str>) -> bool {
    if let Some(h) = home {
        if parent == Path::new(h) {
            return false;
        }
    }
    // `/`, `/Users`, `/Users/<u>` — too shallow to be a module tree.
    parent.components().count() >= 4
}

/// Whether a failure to stat a directory entry means the entry is simply GONE,
/// as opposed to present-but-unreadable.
///
/// SPLIT OUT SO THE RULE IS TESTABLE WITHOUT WINNING A RACE. The condition it
/// encodes only ever arises from a filesystem race that cannot be scheduled, so
/// a test of `probe` could only ever observe it by luck. As a pure function of
/// the error kind it is pinned exactly, on any box, at any load.
///
/// WHY THIS EXISTS (measured). `~/.claude` holds the ask store, whose SQLite sidecars
/// `asks-rust.sqlite3-wal` / `-shm` are created when the database is opened and DELETED when the last
/// connection closes. On the CI runner that churn is constant, so `read_dir` regularly returns a name
/// that no longer exists a microsecond later. Treating that as "unreadable" degraded the probe, and a
/// degraded probe answers LIVE for EVERY gate-family path — which, because the answer is memoised
/// process-wide, poisoned the whole process. Measured against the real `~/.claude`: 20-27 degraded
/// probes per ~58,000, at idle, every one of them a vanished `-wal`/`-shm` sidecar.
///
/// DIRECTION CHECK. This does not fail toward permission. It narrows the
/// fail-closed flag to the case it was written for — a live config dir whose
/// contents we cannot see — and a deleted file wires nothing.
fn entry_is_merely_gone(err: &std::io::Error) -> bool {
    err.kind() == std::io::ErrorKind::NotFound
}

impl LiveWiringRoots {
    /// No roots and not degraded: resolution contributes nothing, the lexical
    /// layer decides alone.
    pub fn none() -> Self {
        Self::default()
    }

    /// True iff a live config dir existed but could not be read, so every
    /// gate-family path is answered LIVE.
    pub fn degraded(&self) -> bool {
        self.degraded
    }

    /// The resolved live roots (test/debug visibility).
    pub fn roots(&self) -> &[PathBuf] {
        &self.roots
    }

    /// Walk the live config dirs and follow every link out of them.
    pub fn probe(home: Option<&str>, config_dir: Option<&str>) -> Self {
        let mut roots: Vec<PathBuf> = Vec::new();
        let mut config_dirs: Vec<PathBuf> = Vec::new();
        let mut degraded = false;

        for dir in probe_dirs(home, config_dir) {
            let entries = match std::fs::read_dir(&dir) {
                Ok(e) => e,
                Err(err) if err.kind() == std::io::ErrorKind::NotFound => continue,
                Err(_) => {
                    // The directory is there and we cannot see inside it. Never
                    // guess "source" about a live config dir.
                    degraded = true;
                    continue;
                }
            };
            // EVERY ERROR ON AN EXISTING LIVE CONFIG DIR IS DEGRADED, not skipped (independent review, finding
            // 5). Three branches here used to fail OPEN and silently: a root that would not canonicalise, a
            // directory entry that errored, and a `symlink_metadata` failure read as "not a link". Any one of
            // them could drop the `hooks` link, which silently reverts the protection to its pre-fix state with
            // no signal anywhere. The dir EXISTS — we simply cannot see it properly, which is the same epistemic
            // state as an unreadable dir and takes the same fail-closed answer.
            match dir.canonicalize() {
                Ok(canon) => {
                    push_unique(&mut config_dirs, canon.clone());
                    push_unique(&mut roots, canon)
                }
                Err(_) => degraded = true,
            }
            for entry in entries {
                let Ok(entry) = entry else {
                    degraded = true;
                    continue;
                };
                let path = entry.path();
                let is_link = match std::fs::symlink_metadata(&path) {
                    Ok(m) => m.file_type().is_symlink(),
                    // AN ENTRY THAT VANISHED IS ABSENT, NOT UNREADABLE. `read_dir` hands back a NAME; by the time we stat
                    // it the file may already be gone, and a file that no longer exists cannot be a link into live
                    // wiring. That is the same benign "absent" case the directory-level `ErrorKind::NotFound => continue`
                    // above already skips, so it takes the same answer. Every OTHER error still degrades — an entry we
                    // cannot see is the epistemic state the fail-closed flag exists for, and that is unchanged.
                    Err(err) if entry_is_merely_gone(&err) => continue,
                    Err(_) => {
                        degraded = true;
                        continue;
                    }
                };
                if !is_link {
                    continue;
                }
                // A dangling link resolves to nothing and wires nothing.
                let Ok(target) = path.canonicalize() else {
                    continue;
                };
                let target_is_dir = target.is_dir();
                push_unique(&mut roots, target.clone());
                if target_is_dir {
                    if let Some(parent) = target.parent() {
                        if parent_is_safe_to_promote(parent, home) {
                            push_unique(&mut roots, parent.to_path_buf());
                        }
                    }
                }
            }
        }

        Self { roots, config_dirs, degraded }
    }

    /// True iff `path` is a file inside a THROWAWAY GIT CHECKOUT parked under
    /// `~/.claude/worktrees/<name>/`, and nothing links it into the live wiring.
    ///
    /// ## The defect (live card `a real ask`)
    ///
    /// `is_scratch_worktree_path` took worktrees out of the LEXICAL layer but the resolution layer put
    /// every one of them straight back: the live config dir `~/.claude` is itself a root, so ANY path
    /// under `~/.claude/worktrees/` "resolves into the live wiring" by location alone. The owner was
    /// carded "Change a file that controls Owlka's safety checks (this copy is linked into the live
    /// configuration)" for an edit to `shared/lib/auto_push.py` in a scratch worktree on its own fix
    /// branch, which no link, hook or settings file on the machine references.
    ///
    /// ## Why this keeps the fail-safe
    ///
    /// Answering "source" needs BOTH halves positively established:
    ///
    /// 1. After following every link in the part of the path that exists, the
    ///    path is STILL inside `.claude/worktrees/<name>/`. A symlink in the
    ///    worktree that points at the live hooks, or a worktree directory that is
    ///    itself a link to the main checkout, resolves OUT and is not exempted.
    /// 2. No live root OTHER than a config directory itself covers it. A link
    ///    from `~/.claude/hooks` INTO a worktree makes that worktree live, and it
    ///    stays live.
    ///
    /// A degraded probe exempts nothing.
    ///
    /// THREAT MODEL: accidents. It stops the owner being asked about scratch
    /// work; an agent that deliberately wires a worktree into the config dir is
    /// caught by half 2, not by this function being clever.
    pub fn is_unlinked_scratch_checkout(&self, path: &str, home: Option<&str>) -> bool {
        if self.degraded {
            return false;
        }
        let Some(absolute) = to_absolute(path, home) else {
            return false;
        };
        let resolved = resolve_deepest_existing(&absolute);
        if !is_inside_a_named_worktree(&resolved) {
            return false;
        }
        !self.roots.iter().any(|r| {
            !self.config_dirs.contains(r) && (resolved == *r || resolved.starts_with(r))
        })
    }

    /// True iff `path` RESOLVES to something inside the live wiring.
    ///
    /// Only ever consulted after the lexical positive-IDs have said "not live",
    /// and only for paths that already matched a safety-layer pattern.
    pub fn covers(&self, path: &str, home: Option<&str>) -> bool {
        if self.degraded {
            return true;
        }
        if self.roots.is_empty() {
            return false;
        }
        let Some(absolute) = to_absolute(path, home) else {
            return self.covers_relative(path);
        };
        let resolved = resolve_deepest_existing(&absolute);
        self.roots
            .iter()
            .any(|r| resolved == *r || resolved.starts_with(r))
    }

    /// A RELATIVE gate-family path — `cp /tmp/x shared/hooks/merge_gate.py` after a `cd`, which is the
    /// exact shape of the real cards.
    ///
    /// The classifier has no cwd, so the path cannot be resolved. What it CAN do
    /// is ask whether any live root ENDS WITH the relative path's directory:
    /// `shared/hooks/…` against the live root `…/our internal tooling/shared/hooks`
    /// matches component-wise. This is deliberately conservative in the tightening
    /// direction only — on a machine with no such link there are no roots and the
    /// answer is unchanged, and the ambiguity it resolves (a relative
    /// `shared/hooks/x.sh` from some OTHER repo) is one the classifier genuinely
    /// cannot settle. Erring toward "this is the live hook" is the right side of a
    /// gate-family ambiguity.
    /// PREFIX-ANCHORED, and PURELY LEXICAL — it touches no filesystem.
    ///
    /// A relative gate-family path is live when its LEADING components are a
    /// live root's TRAILING components: `shared/hooks/…` anchors at the root
    /// `…/controlplane/shared/hooks`, and `shared/lib/…` anchors at the root
    /// `…/controlplane/shared` (the promoted parent). Requiring a NON-EMPTY
    /// overlap is what separates this from a guess — `packaging/hooks/x.sh`
    /// shares nothing with the live tree but a common directory name and stays
    /// source.
    ///
    /// ## Two earlier cuts were wrong, both caught by review
    ///
    /// The first simply STRIPPED leading components until something matched,
    /// which made any path containing a directory called `hooks` live.
    ///
    /// The second kept the overlap but bottomed out in `candidate.is_dir()`, and
    /// **that existence test was attacker-controlled**: classification runs
    /// BEFORE execution, so `cd <repo> && cp /tmp/evil shared/hooks/newsub/x.sh`
    /// auto-ran because `newsub` did not exist YET, while `mkdir -p` in the same
    /// command made the identical write classify differently. A predicate whose
    /// answer the command itself can change between check and use is not a
    /// safety check. Dropping the test also removed every syscall from this loop.
    fn covers_relative(&self, path: &str) -> bool {
        let normalised = super::lexically_normalise(path);
        let rel = Path::new(&normalised);
        if rel.is_absolute() {
            return false;
        }
        let Some(dir) = rel.parent() else {
            return false;
        };
        if dir.as_os_str().is_empty() {
            return false;
        }
        let depth = dir.components().count();
        for root in &self.roots {
            // BOUNDED BY THE ROOT, not by the path (independent re-review,
            // SHOULD-FIX 4). The overlap can never exceed the root's own depth,
            // so a pathologically deep path cannot make this loop long: a 578 KB
            // command took 1956 ms when this ran to the path's depth.
            let root_depth = root.components().count();
            let max_overlap = depth.min(root_depth);
            // NON-EMPTY OVERLAP REQUIRED. The relative path's leading components
            // must BE this root's trailing components — that is what anchors it
            // inside live wiring rather than merely sharing a directory name.
            for overlap in 1..=max_overlap {
                // One unit of the work this loop's bound is a claim about. See
                // `RELATIVE_OVERLAP_COMPARISONS`.
                note_overlap_comparison();
                if !root.ends_with(components_slice(dir, 0, overlap)) {
                    continue;
                }
                return true;
            }
        }
        false
    }
}

/// `…/.claude/worktrees/<name>/<something>` — strictly INSIDE one worktree,
/// never the worktrees directory or a worktree root on its own.
fn is_inside_a_named_worktree(resolved: &Path) -> bool {
    let comps: Vec<&std::ffi::OsStr> = resolved
        .components()
        .filter_map(|c| match c {
            std::path::Component::Normal(s) => Some(s),
            _ => None,
        })
        .collect();
    comps.windows(2).enumerate().any(|(i, w)| {
        w[0] == ".claude" && w[1] == "worktrees" && comps.len() >= i + 4
    })
}

/// The `[start, end)` component window of `path`, as a comparable path.
///
/// `Path::ends_with` is component-wise, which is the whole point: a string
/// suffix would confuse `…/shared/hooks` with `…/shared/hooks-backup`.
fn components_slice(path: &Path, start: usize, end: usize) -> PathBuf {
    path.components().skip(start).take(end - start).collect()
}

fn push_unique(roots: &mut Vec<PathBuf>, p: PathBuf) {
    if !roots.contains(&p) {
        roots.push(p);
    }
}

/// Expand a leading `~`/`$HOME`/`${HOME}` and require the result to be absolute.
/// A relative path returns `None` — see the module header for why guessing a cwd
/// is worse than declining.
fn to_absolute(path: &str, home: Option<&str>) -> Option<PathBuf> {
    let normalised = super::lexically_normalise(path);
    let expanded = if let Some(h) = home {
        let mut out = None;
        for prefix in ["~/", "$HOME/", "${HOME}/"] {
            if let Some(rest) = normalised.strip_prefix(prefix) {
                out = Some(format!("{}/{}", h.trim_end_matches('/'), rest));
                break;
            }
        }
        out.unwrap_or(normalised)
    } else {
        normalised
    };
    if !expanded.starts_with('/') {
        return None;
    }
    Some(PathBuf::from(expanded))
}

/// Canonicalise as much of `path` as exists and re-append the rest.
///
/// A Write names a file that does not exist yet, so plain `canonicalize` would
/// fail on exactly the case that matters most. Walking up to the deepest
/// existing ancestor follows every link in the part that IS real — which is
/// where the link always is — and leaves the leaf alone.
fn resolve_deepest_existing(path: &Path) -> PathBuf {
    let mut tail: Vec<std::ffi::OsString> = Vec::new();
    let mut cursor = path.to_path_buf();
    loop {
        if let Ok(canon) = cursor.canonicalize() {
            let mut out = canon;
            for seg in tail.iter().rev() {
                out.push(seg);
            }
            return out;
        }
        let Some(name) = cursor.file_name().map(|s| s.to_os_string()) else {
            return path.to_path_buf();
        };
        tail.push(name);
        if !cursor.pop() {
            return path.to_path_buf();
        }
    }
}

/// The process-wide probe, memoised on the environment it was derived from.
///
/// Keyed rather than `OnceLock`-once so a test that repoints `HOME` gets a fresh
/// probe instead of a stale one — a cached answer from another test's fixture
/// would be exactly the "stale tree invalidates the measurement" failure.
pub fn process_roots() -> &'static LiveWiringRoots {
    static CACHE: OnceLock<Mutex<HashMap<String, &'static LiveWiringRoots>>> = OnceLock::new();
    let home = std::env::var("HOME").ok();
    let config_dir = std::env::var("CLAUDE_CONFIG_DIR").ok();
    let key = format!("{}\u{0}{}", home.as_deref().unwrap_or(""), config_dir.as_deref().unwrap_or(""));
    let cache = CACHE.get_or_init(|| Mutex::new(HashMap::new()));
    let mut guard = match cache.lock() {
        Ok(g) => g,
        // A poisoned lock must not silently disable the resolution layer.
        Err(poisoned) => poisoned.into_inner(),
    };
    if let Some(hit) = guard.get(&key) {
        return hit;
    }
    let probed: &'static LiveWiringRoots = Box::leak(Box::new(LiveWiringRoots::probe(
        home.as_deref(),
        config_dir.as_deref(),
    )));
    guard.insert(key, probed);
    probed
}

/// The HOME the process-wide probe used, for path expansion at `covers` time.
pub fn process_home() -> Option<String> {
    std::env::var("HOME").ok()
}

// Unix-only. This module tests live-wiring resolution against the real dev-machine shape — a
// live config dir whose `hooks` entry is a DIRECTORY SYMLINK into a working copy
// (`std::os::unix::fs::symlink`) — and two of its fixtures simulate an unreadable config dir with
// real POSIX permission bits (`0o000`/`0o755`). Windows has neither a directory-symlink call with the
// same unprivileged semantics nor the same permission-bit model, so the whole module is gated rather
// than half-ported. Every assertion keeps running, unweakened, on macOS/Linux; 18 of its 20 tests use
// one of the two mechanisms above, so gating the module (rather than picking the 2 that do not) keeps
// the fix mechanical and honest about what it did and did not do.


