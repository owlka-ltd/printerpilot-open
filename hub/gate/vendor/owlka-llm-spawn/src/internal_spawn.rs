//! POSITIVE IDENTIFICATION of Owlka's OWN approval machinery.
//!
//! # The incident this exists to make impossible
//!
//! The approval gate carded its own approval machinery in a self-sustaining
//! loop: **105 cards, 471 internal `claude` spawns, 3h40m — all for ONE action**
//! (reading a credentials file).
//!
//! The mechanism, exactly:
//!
//! 1. A session read a credentials file. The gate correctly carded it.
//! 2. To ASSESS that card the gate spawned a REVIEWER
//!    (`owlka-reviewer-legs`, cwd `/tmp/owlka-tier4-cwd`) and a card
//!    WRITER/INVESTIGATOR (`owlka-card-prose`, cwd `/tmp/owlka-writer-cwd`).
//! 3. Both are spawned through [`crate::apply_registered_env`], which points
//!    `CLAUDE_CONFIG_DIR` at the gate's own config dir — **the config dir that
//!    wires the gate's own PreToolUse hook**. So the reviewer's and the
//!    investigator's own tool calls were themselves gated.
//! 4. The investigator's brief tells it, verbatim, to USE its read-only tools in
//!    the action's working directory. So to answer "is it safe to read this
//!    credentials file?" it READ the credentials file — itself a gated action —
//!    minting a new card, which spawned a new reviewer and a new investigator,
//!    which read it again. **Loop gain >= 1.**
//!
//! Nothing stopped it: there was no re-entrancy guard anywhere in the hook, and
//! the one origin guard that existed (`agent_worktree_marker`) matched only
//! `<repo>/.claude/worktrees/agent-*` — and its unit test EXPLICITLY asserted
//! that `/private/tmp/owlka-writer-cwd` must NOT match, under a comment calling
//! these "the owner's real working directories". They are not the owner's
//! directories. They are Owlka's own, created by Owlka's own spawn code.
//!
//! # What this module provides
//!
//! Two independent signals that a `claude` process is Owlka's own machinery, so
//! the gate can recognise itself and refuse to assess itself:
//!
//! * **PRIMARY — an unforgeable per-spawn NONCE.** Every spawn routed through
//!   [`crate::apply_registered_env`] (the single seam every reviewer / writer /
//!   investigator / grader / verdict-line spawn already passes through) is
//!   stamped with a fresh 128-bit nonce in its child environment, and that nonce
//!   is REGISTERED on disk against the spawning process. The hook, which
//!   inherits the environment, verifies the nonce against that registry. A nonce
//!   is a property of THE WORK — it says "this call descends from a spawn Owlka
//!   itself made, and that spawn's owner is still alive".
//! * **FALLBACK — the isolated spawn working directory.** MOST internal spawns
//!   run in a dedicated `/tmp/owlka-<role>-cwd`. This is a path allowlist and
//!   therefore weaker than the nonce, which is why the exemption it buys is
//!   deliberately narrow (see the caller: READ-ONLY tools only).
//!
//!   This sentence used to read "Every internal spawn", and that was FALSE, at cost. The card
//!   INVESTIGATOR runs in the CUSTOMER'S working directory on purpose —
//!   `owlka_card_prose::investigator::resolve_cwd` returns the action dir whenever it exists — so no
//!   directory test can ever see it. Three separate customer-facing surfaces classified internal
//!   sessions by directory name or prompt prefix, all three missed the investigator for that one
//!   reason, and Owlka's card-writing brief was shown to the owner as one of his own conversations.
//! * **THE SESSION-ID MARKER** below is the answer to that: an identity the
//!   spawner mints INTO the transcript's filename, so it is a property of the
//!   artefact rather than a guess from where it happens to sit.
//!
//! Two discriminators were tried BEFORE this incident and are already recorded
//! as REJECTED in the hook — do not re-propose them: environment markers such as
//! `CLAUDE_CODE_CHILD_SESSION` (inherited by every descendant, so they can only
//! ever mean "descended from", never "is"), and process ancestry (inverted in
//! practice). The nonce is different in kind from both: it is minted per spawn,
//! is not a static marker, and is verified against a registry the spawner wrote.
//!
//! # Fail direction
//!
//! Every failure in this module resolves to "NOT identified as internal", which
//! sends the action down the NORMAL gate path — i.e. it gets assessed, exactly
//! as today. An unreadable registry, an unset `HOME`, a missing entry, a dead
//! spawner: all mean "no exemption". Uncertainty never buys a bypass.

use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::OnceLock;

/// Environment variable carrying the per-spawn nonce into the child `claude`
/// (and therefore into every hook that child invokes).
pub const NONCE_ENV: &str = "OWLKA_INTERNAL_SPAWN_NONCE";

/// Environment variable naming WHICH piece of machinery was spawned
/// (`reviewer`, `llm_spawn`, …). Diagnostic only — never trusted for a decision;
/// the nonce is the credential.
///
/// ── `kind` MUST STAY A LITERAL. THIS IS AN E2EE CONSTRAINT. ──────────────────
///
/// `kind` is interpolated into the `[owlka-internal-spawn]` log lines, and that
/// tag is on `diag::UPLOAD_TAG_ALLOWLIST`, so those lines can ride a diagnostics
/// upload OFF the customer's machine. That is only acceptable because every
/// value is a compile-time literal from a closed set — today `"llm_spawn"` and
/// `"reviewer"` — so no model output, command text, card content or investigated
/// path can reach it.
///
/// A future caller passing a DYNAMIC `kind` (a session id, a repo name, an
/// action summary) turns these lines into an uploadable channel for customer
/// data. If you need per-spawn detail, keep it out of `kind` and out of the log
/// line — or take the tag off the upload allowlist in the same change.
pub const KIND_ENV: &str = "OWLKA_INTERNAL_SPAWN_KIND";

/// Registry directory relative to `$HOME`. One file per live internal spawn.
const REGISTRY_REL: &str = ".claude/owlka_internal_spawns";

/// NO AGE BOUND LIVES IN THIS MODULE, and that is a deliberate reversal.
///
/// A draft carried `ENTRY_MAX_AGE_SECS` (first 24h, then 1h) so an entry would stop verifying once its
/// spawn "must" have finished. Independent review showed what that actually built: because the lapse
/// path below reads this module, every ask carrying an origin would have been guaranteed to lapse once
/// the clock ran out, purely because time passed. That is a TTL, and the approval spec carries a direct
/// order against one (a decision must never time out). A latency argument — "no
/// spawn lives an hour" — is not an evidence argument, and it does not survive a clock jump or a long
/// sleep.
///
/// An entry now leaves the registry for exactly two reasons, both of them
/// positive: the spawn RELEASED it because it finished, or the process that owns
/// it is DEAD. A crashed spawner leaks an entry forever, which keeps its ask
/// pending forever — the safe direction, and the only one the spec allows.

/// A verified internal-spawn identification, and WHICH signal proved it.
///
/// The caller cares about the distinction: the nonce is a property of the work
/// and is strong; the cwd is a path allowlist and is weak.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum InternalSpawn {
    /// A live, registered per-spawn nonce was present in the environment.
    /// Carries the spawn kind for the log line.
    Nonce { kind: String },
    /// No nonce, but the action's declared working directory IS one of Owlka's
    /// dedicated internal spawn directories. Carries the directory name.
    IsolatedCwd { dir: String },
}

impl InternalSpawn {
    /// Short label for log lines and decision records.
    pub fn signal(&self) -> &'static str {
        match self {
            InternalSpawn::Nonce { .. } => "spawn_nonce",
            InternalSpawn::IsolatedCwd { .. } => "isolated_cwd",
        }
    }

    /// Human-readable detail for log lines.
    pub fn detail(&self) -> &str {
        match self {
            InternalSpawn::Nonce { kind } => kind,
            InternalSpawn::IsolatedCwd { dir } => dir,
        }
    }
}

// ── PATH NORMALISATION ───────────────────────────────────────────────────────

/// Normalise a path for comparison, handling the macOS `/tmp` → `/private/tmp`
/// symlink EXPLICITLY rather than by naive string comparison.
///
/// This matters concretely: the reviewer spawns with `current_dir("/tmp/owlka-
/// tier4-cwd")`, but the kernel resolves that through the `/tmp` symlink, so the
/// hook payload — and the 98 ledger rows from the incident — record
/// `/private/tmp/owlka-tier4-cwd`. A guard that compared the two literally would
/// have matched neither reliably.
///
/// Two steps, in order:
///   1. `fs::canonicalize` when the path exists (authoritative — follows EVERY
///      symlink, not just the one we happen to know about).
///   2. When it does not exist (a test path, a deleted dir), strip a leading
///      `/private` component textually, which is the macOS firmlink form.
pub fn normalize_for_compare(p: &Path) -> PathBuf {
    if let Ok(real) = std::fs::canonicalize(p) {
        return strip_private_prefix(&real);
    }
    strip_private_prefix(p)
}

/// Textual half of [`normalize_for_compare`]: `/private/tmp/x` → `/tmp/x`.
/// Leaves every other path untouched.
fn strip_private_prefix(p: &Path) -> PathBuf {
    let comps: Vec<&std::ffi::OsStr> = p
        .components()
        .filter_map(|c| match c {
            std::path::Component::Normal(s) => Some(s),
            _ => None,
        })
        .collect();
    if comps.first().map(|s| s.to_str() == Some("private")).unwrap_or(false) && comps.len() > 1 {
        let mut out = PathBuf::from("/");
        for c in &comps[1..] {
            out.push(c);
        }
        return out;
    }
    p.to_path_buf()
}

/// Is `cwd` one of Owlka's dedicated internal spawn directories (or inside one)?
///
/// STRUCTURAL, not a substring match: after normalisation the path's FIRST two
/// components must be exactly `tmp` then a directory whose name starts with
/// `owlka-` and ends with `-cwd`. Returns that directory's name.
///
/// The shape rather than a hand-kept list is deliberate, and the point was made
/// for us during review: a draft of this comment enumerated "seven of these
/// directories today" and a reviewer counted NINE in the workspace. The shape
/// rule covered all nine, so behaviour was right and only the prose was wrong —
/// which is precisely the failure this whole change exists to record, since one
/// wrong comment about one of these directories cost 3h40m. No count is given
/// here on purpose. The same shape-not-list rule already governs
/// `rpc_engine::session::session_is_internal`.
///
/// One consequence worth knowing: a TEST FIXTURE directory named to this shape
/// reads as Owlka's own machinery. That is the correct default (the firebreak
/// only ever refuses, so the worst case is a fixture refusing its own writes),
/// but it is a deliberate property, not an accident.
///
/// What must NEVER match: the owner's real working directories, and the
/// `/private/tmp/claude-.../scratchpad/...` paths that real phone-driven
/// sessions run in.
pub fn isolated_spawn_cwd(cwd: &Path) -> Option<String> {
    let norm = normalize_for_compare(cwd);
    let comps: Vec<&str> = norm
        .components()
        .filter_map(|c| match c {
            std::path::Component::Normal(s) => s.to_str(),
            _ => None,
        })
        .collect();
    let [first, second, ..] = comps.as_slice() else {
        return None;
    };
    if *first == "tmp" && second.starts_with("owlka-") && second.ends_with("-cwd") {
        return Some((*second).to_string());
    }
    None
}

// ── PER-USER PRIVATE SPAWN DIRECTORY ─────────────────────────────────────────
//
// # Why (a second macOS user on the same Mac)
//
// Every internal `claude --print` spawn (card writer, verdict line,
// investigator fallback, grader, reviewer leg, tab titler) used to run in a
// FIXED shared path such as `/tmp/owlka-writer-cwd`, made with
// `create_dir_all` under the process umask (0755 on a stock Mac). With two
// people each running Owlka on one Mac:
//   * whoever ran first owned the directory, world-listable;
//   * the second user's Owlka got `Ok` from `create_dir_all` (it already
//     existed) and ran ITS internal spawns inside the FIRST user's directory.
// Neither person's Owlka should be able to see into, or run inside, the other's.
//
// Each user now gets their own directory, created 0700 and verified to be a
// real directory owned by the calling uid. The name is
// `<legacy>-u<uid>-cwd`, e.g. `owlka-writer-cwd-u501-cwd`, chosen so every
// existing recogniser keeps working WITHOUT being edited:
//   * [`isolated_spawn_cwd`]: `/tmp/` + starts `owlka-` + ends `-cwd`;
//   * `rpc_engine::session::session_is_internal`: starts `/tmp/owlka-`;
//   * `rpc_engine::internal_session` and `ledger::role_for_cwd`: the project
//     slug / path CONTAINS the legacy name (`owlka-writer-cwd`, …).
// The legacy shared directories are deliberately left alone: an older Owlka
// build still running as another user may be using them.
//
// Threat model: accidents between two honest users of one Mac, not a hostile
// local user racing to pre-create the path. A path that exists but is not ours
// (wrong owner, or not a plain directory) is never used; the caller falls back
// to `/tmp` itself, which is what every call site already did when
// `create_dir_all` failed.

/// The per-user directory name for a legacy internal-spawn cwd name.
pub fn per_user_spawn_dir_name(legacy_name: &str, uid: u32) -> String {
    format!("{legacy_name}-u{uid}-cwd")
}

/// A private (0700, owned by the calling user) working directory under `/tmp`
/// for an internal `claude --print` spawn. `legacy_name` is the old shared
/// name, e.g. `"owlka-writer-cwd"`. Falls back to `/tmp` if the directory
/// cannot be made or is not ours, matching the previous fallback.
pub fn private_spawn_cwd(legacy_name: &str) -> PathBuf {
    let root = Path::new("/tmp");
    #[cfg(unix)]
    {
        // SAFETY: geteuid has no preconditions and cannot fail.
        let uid = unsafe { libc::geteuid() } as u32;
        private_spawn_cwd_in(root, legacy_name, uid).unwrap_or_else(|| root.to_path_buf())
    }
    #[cfg(not(unix))]
    {
        // No second-user problem is addressed off unix; keep the old behaviour.
        let target = root.join(legacy_name);
        if std::fs::create_dir_all(&target).is_ok() {
            return target;
        }
        root.to_path_buf()
    }
}

/// Testable core of [`private_spawn_cwd`]: `root` and `uid` are parameters.
#[cfg(unix)]
pub fn private_spawn_cwd_in(root: &Path, legacy_name: &str, uid: u32) -> Option<PathBuf> {
    use std::os::unix::fs::{DirBuilderExt, MetadataExt, PermissionsExt};
    let target = root.join(per_user_spawn_dir_name(legacy_name, uid));
    match std::fs::DirBuilder::new().mode(0o700).create(&target) {
        Ok(()) => {}
        Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {}
        Err(_) => return None,
    }
    // lstat: a symlink at this path is not "our directory", whatever it points at.
    let meta = std::fs::symlink_metadata(&target).ok()?;
    if !meta.file_type().is_dir() || meta.uid() != uid {
        return None;
    }
    if meta.mode() & 0o077 != 0 {
        std::fs::set_permissions(&target, std::fs::Permissions::from_mode(0o700)).ok()?;
    }
    Some(target)
}

// ── THE SESSION-ID MARKER ────────────────────────────────────────────────────
//
// # The leak this closes ("leaking text again!")
//
// Every internal `claude --print` spawn writes a REAL, resumable session
// transcript into `<CLAUDE_CONFIG_DIR>/projects/<slug-of-cwd>/<session>.jsonl`
// — the same archive the customer's phone browses. Owlka therefore has to be
// able to tell its OWN sessions from the customer's, on nothing but a file
// path, in surfaces that run long after the spawn has exited (the Sessions
// list, the tab titler, the resume-id resolver, the transcript mirror).
//
// Until now it told them apart by NAME: the project directory had to start
// `-private-tmp-` / `-tmp-`, or the first prompt had to match one of five
// hand-written prefixes. Both are lists of the cases somebody thought of, and
// both missed the SAME caller for the same reason — the card INVESTIGATOR is
// the one internal spawn that deliberately runs in the CUSTOMER'S working
// directory (`owlka_card_prose::investigator::resolve_cwd`) so it can read the
// code under judgement. Its transcript lands next to the customer's own
// sessions with a random id, and its first prompt ("You are writing ONE
// approval card…") is one word away from the prefix that would have caught it
// ("You write ONE approval card"). Result: Owlka's card-writing brief was
// listed to the owner as one of his own conversations.
//
// # The property that replaces the lists
//
// The spawner MINTS the session id and passes it to `claude --session-id`, so
// the id — and therefore the transcript FILENAME — carries a fixed marker that
// the spawner set and every reader can check with no shared state, no ledger to
// prune, and no dependency on where the spawn ran or what its prompt said.
//
// Internal by DEFAULT: the id is minted at the argv seam every internal spawn
// already passes through, so a new internal caller is hidden the moment it uses
// the standard spawn path. To be VISIBLE a session must omit the marker, which
// only a real interactive `claude` (which never gets `--session-id` from us)
// does.
//
// The marker is the first eight hex digits of an otherwise ordinary v4-shaped
// UUID. The word itself is arbitrary and only needs to be constant; a genuine
// random session id collides with it with probability 2^-32.

/// The fixed head of every session id Owlka mints for its own internal spawns.
pub const INTERNAL_SESSION_ID_MARKER: &str = "5afec0de";

/// Mint a session id for one internal spawn: [`INTERNAL_SESSION_ID_MARKER`]
/// followed by a v4-shaped random remainder, so `claude --session-id` accepts it
/// and the transcript it writes is named `<this>.jsonl`.
pub fn mint_internal_session_id() -> String {
    // 32 hex digits of entropy; we consume 20 of them and fix the version (`4`)
    // and variant (`8`) nibbles so the value is a well-formed UUID.
    let r = mint_nonce();
    format!(
        "{}-{}-4{}-8{}-{}",
        INTERNAL_SESSION_ID_MARKER,
        &r[0..4],
        &r[4..7],
        &r[7..10],
        &r[10..22],
    )
}

/// Mint a session id for one of the CUSTOMER'S OWN tabs.
///
/// # Why this lives beside the internal mint rather than anywhere else
///
/// The two mints answer opposite questions and share one hazard: an id that
/// accidentally carried [`INTERNAL_SESSION_ID_MARKER`] would make the
/// customer's own conversation invisible to him — `is_internal_session_id`
/// would classify his tab as Owlka's machinery and every reader (the Sessions
/// list, the tab titler, the transcript mirror) would hide it. Keeping the two
/// mints adjacent is the cheapest way to make that hazard impossible to miss,
/// and [`a_tab_id_is_never_mistaken_for_an_internal_one`] asserts it rather
/// than trusting the 2^-32 odds.
///
/// # Why a tab is minted an id at all
///
/// A tab used to acquire its conversation by INFERENCE: `resolve_resume_id` took a working directory,
/// picked the newest transcript in it, and passed that to `--resume`. "Newest file in the folder" is a
/// proxy for "this tab's conversation" and the two diverge the moment anything else writes there,
/// which on a working machine is always. A brand-new tab opened already full of an unrelated
/// conversation's text for exactly that reason — the third report of the same shape.
///
/// Minting removes the question instead of improving the guess: the tab owns
/// its identity from the instant it is created, before any file exists on disk,
/// and `--resume` is only ever given the id the TAB holds.
pub fn mint_tab_session_id() -> String {
    let r = mint_nonce();
    let head = &r[0..8];
    // Not left to probability. A collision with the internal marker would hide
    // the customer's own tab from his Sessions list, so it is excluded by
    // construction: flip the leading nibble to something the marker cannot be.
    let head = if head == INTERNAL_SESSION_ID_MARKER {
        "0afec0de".to_string()
    } else {
        head.to_string()
    };
    format!("{}-{}-4{}-8{}-{}", head, &r[8..12], &r[12..15], &r[15..18], &r[18..30])
}

/// Is this session id (a transcript's file STEM) one Owlka minted for its own
/// internal machinery?
///
/// Deliberately a plain prefix test on the id: it is the whole point that a
/// reader needs nothing but the filename — no registry, no live process, no
/// environment, no read of the file's contents.
pub fn is_internal_session_id(stem: &str) -> bool {
    stem.len() == 36 && stem.starts_with(INTERNAL_SESSION_ID_MARKER) && stem.as_bytes()[8] == b'-'
}

/// The `--session-id <marked-id>` argument pair for one internal spawn, or an
/// EMPTY vector when the installed `claude` does not accept the flag.
///
/// This is the ONE thing a spawn site calls, so a call site cannot get the
/// capability check and the mint out of step, and the source-scan guard has a
/// single symbol to require.
pub fn session_id_args(claude_bin: &str) -> Vec<String> {
    if !claude_accepts_session_id(claude_bin) {
        return Vec::new();
    }
    vec!["--session-id".to_string(), mint_internal_session_id()]
}

/// Does the installed `claude` accept `--session-id`?
///
/// IT IS NOT SAFE TO ASSUME SO. Measured against the published bundles: the
/// flag **first appears in 1.0.53**. 1.0.52 and every earlier 1.0.x do not
/// define it — the only `session-id` string in 1.0.0 is a `--resume` usage
/// message.
///
/// `MIN_CLAUDE_VERSION` is `(1, 0)`, so a supported customer can be running
/// a CLI that rejects the flag — and an unknown option makes `claude` exit
/// non-zero, which would fail EVERY internal spawn and stop cards entirely for
/// that customer. A leak is bad; a customer whose approvals stop working is
/// worse.
///
/// So the flag is capability-gated, not version-gated: a patch-level table would
/// have to be maintained forever and cannot answer for a forked or repackaged
/// CLI. One bounded `claude --help` answers it exactly.
///
/// **Fail direction: OMIT.** Anything unknown — probe failed, `claude --help`
/// timed out, no `HOME` for the cache — returns `false` and the spawn goes out
/// exactly as it does today. The readers' legacy prompt signals still classify
/// it, so an un-marked spawn is no worse than before this change; a rejected
/// flag would be catastrophically worse.
///
/// The answer is cached in-process AND on disk, keyed by the binary's identity
/// (path + size + mtime), so the short-lived gate hook pays a `--help` spawn at
/// most once per `claude` install rather than once per invocation.
///
/// # THE PROBE IS ONLY EVER RUN WHEN ITS ANSWER CAN BE REMEMBERED
///
/// This is a LATENCY contract on the gate's critical path, and it is enforced
/// here rather than described. The gate hook is a short-lived process, so the
/// in-process memo above saves nothing between invocations — only the disk cache
/// does. If the disk cache is unavailable (no `HOME`, an unwritable
/// `~/.claude`), the old shape asked the same question again on EVERY single
/// gate invocation, each with a 20-second budget available to it, on the path
/// that decides whether the owner is asked at all.
///
/// So [`probe_and_remember`] RESERVES the cache write BEFORE it spawns anything,
/// and when it cannot, it does not probe: it returns the fail direction (omit
/// the flag) immediately, at zero cost. An install that cannot remember the
/// answer therefore pays nothing rather than paying forever — and it is exactly
/// the install whose readers, which are also `HOME`-relative, are broken anyway.
///
/// The two other latency hazards in the original shape are closed with it:
///
/// * The cache was SINGLE-ENTRY, so any second `claude` path evicted the first and both re-probed on
///   every invocation. Measured on the owner's own box: the live cache held a test shim's
///   `/var/folders/…` key, so the real binary's answer was absent and the gate re-probed every time.
///   It is now one line per binary identity.
/// * The write was a plain truncate-and-write, which two concurrent gate hooks
///   can interleave into a torn line. It is now a same-directory temp file plus
///   a rename, which is atomic.
///
/// Measured, not asserted: `internal_spawn::tests::{a_fresh_process_reads_the_\
/// disk_cache_and_never_reprobes, without_a_writable_cache_the_probe_never_runs_\
/// at_all, two_claude_installs_do_not_evict_each_others_cached_answer}` run real
/// child processes and COUNT the `--help` spawns.
pub fn claude_accepts_session_id(claude_bin: &str) -> bool {
    // Keyed by the BINARY, not process-global: the disk cache is keyed by the
    // binary's identity, and an in-process memo that ignored `claude_bin` would
    // hand the first binary's answer to every later one. Two caches that
    // disagree about their key is how a correct probe becomes a wrong answer
    // after an unrelated refactor.
    static MEMO: OnceLock<std::sync::Mutex<std::collections::HashMap<String, bool>>> =
        OnceLock::new();
    let memo = MEMO.get_or_init(Default::default);
    if let Some(&cached) = memo.lock().ok().and_then(|m| m.get(claude_bin).copied()).as_ref() {
        return cached;
    }
    let answer = match binary_identity(claude_bin) {
        // No identity means no cache key and no way to invalidate a stale
        // answer, so take the fail direction: omit the flag.
        None => false,
        Some(key) => match read_capability_cache(&key) {
            Some(cached) => cached,
            None => probe_and_remember(claude_bin, &key),
        },
    };
    if let Ok(mut m) = memo.lock() {
        m.insert(claude_bin.to_string(), answer);
    }
    answer
}

/// `path:size:mtime-secs` — changes whenever the CLI is updated or replaced, so
/// a cached "no" from an old install can never outlive it.
fn binary_identity(claude_bin: &str) -> Option<String> {
    let meta = std::fs::metadata(claude_bin).ok()?;
    let mtime = meta
        .modified()
        .ok()?
        .duration_since(std::time::UNIX_EPOCH)
        .ok()?
        .as_secs();
    Some(format!("{claude_bin}:{}:{mtime}", meta.len()))
}

fn capability_cache_path() -> Option<PathBuf> {
    Some(registry_dir()?.parent()?.join("owlka-claude-capabilities"))
}

/// How many binary identities the cache keeps. A machine has one or two `claude`
/// installs; the rest of the entries are superseded versions and test shims.
/// Bounded so the file cannot grow without limit, newest kept.
const CAPABILITY_CACHE_MAX_ENTRIES: usize = 8;

/// The `claude` path an entry's key names, from `{path}:{len}:{mtime}`. Split
/// from the RIGHT: the length and mtime never contain a colon, but a path can.
fn key_binary_path(key: &str) -> Option<&str> {
    key.rsplitn(3, ':').nth(2)
}

/// An entry for a binary that no longer exists can never be read again — its
/// key includes the size and mtime of a file that is gone — so it is pure
/// ballast, and ballast that EVICTS.
///
/// That is not hypothetical. This crate's own test suites spawn shim `claude` binaries from `tempfile`
/// directories, each with a different path, and every one of them used to land in the OWNER'S live
/// cache: that file held exactly one entry, a `/var/folders/…` shim from a test run, so the real CLI's
/// answer was absent and the gate re-probed on every action. Pruning dead paths first means a run of
/// the suite can never push the real install out.
fn prune_dead_entries(entries: Vec<(String, bool)>) -> Vec<(String, bool)> {
    entries
        .into_iter()
        .filter(|(k, _)| key_binary_path(k).map(|p| Path::new(p).exists()).unwrap_or(false))
        .collect()
}

/// One `key\tverdict` line per binary identity, newest last.
fn read_capability_cache_entries() -> Vec<(String, bool)> {
    let Some(path) = capability_cache_path() else { return Vec::new() };
    std::fs::read_to_string(path)
        .unwrap_or_default()
        .lines()
        .filter_map(|l| l.rsplit_once('\t').map(|(k, v)| (k.to_string(), v == "1")))
        .collect()
}

fn read_capability_cache(key: &str) -> Option<bool> {
    read_capability_cache_entries().into_iter().find(|(k, _)| k == key).map(|(_, v)| v)
}

/// Probe the binary, but ONLY if the answer can be written down.
///
/// The reservation is the point: creating the temp file needs the same
/// permission the commit needs, so a successful reservation proves this process
/// CAN remember the answer before it spends 90ms — or, on a hung CLI, up to the
/// probe's 20-second ceiling — finding it out. When the reservation fails there
/// is no cache, so probing would repeat on every future invocation forever; the
/// fail direction (omit the flag) is taken immediately instead, at zero cost.
///
/// The temp file is discarded on any failure or crash, so an interrupted probe
/// leaves NO cached verdict — a later run re-asks rather than inheriting a
/// permanent "no" it never actually measured.
fn probe_and_remember(claude_bin: &str, key: &str) -> bool {
    let Some(path) = capability_cache_path() else { return false };
    if let Some(dir) = path.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    let tmp = path.with_extension(format!("tmp.{}", std::process::id()));
    // RESERVE: prove the write before paying for the probe.
    if std::fs::write(&tmp, b"").is_err() {
        return false;
    }
    let answer = probe_help_for_session_id(claude_bin);
    let mut entries: Vec<(String, bool)> = prune_dead_entries(
        read_capability_cache_entries().into_iter().filter(|(k, _)| k != key).collect(),
    );
    entries.push((key.to_string(), answer));
    if entries.len() > CAPABILITY_CACHE_MAX_ENTRIES {
        entries.drain(..entries.len() - CAPABILITY_CACHE_MAX_ENTRIES);
    }
    let body: String = entries.iter().map(|(k, v)| format!("{k}\t{}\n", u8::from(*v))).collect();
    // Same directory, then rename: atomic, so a concurrent gate hook reads
    // either the old file or the new one, never a torn line.
    if std::fs::write(&tmp, body).is_ok() {
        let _ = std::fs::rename(&tmp, &path);
    }
    let _ = std::fs::remove_file(&tmp);
    answer
}

/// Ask the CLI itself. Bounded by the SAME kill-on-overrun discipline every
/// other spawn here uses, because a hung `--help` on the gate's path is its own
/// incident.
fn probe_help_for_session_id(claude_bin: &str) -> bool {
    use std::io::Read;
    let mut child = match owlka_spawn::cmd(claude_bin)
        .arg("--help")
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::null())
        .spawn()
    {
        Ok(c) => c,
        Err(_) => return false,
    };
    let deadline = std::time::Instant::now() + std::time::Duration::from_secs(20);
    loop {
        match child.try_wait() {
            Ok(Some(_)) => break,
            Ok(None) if std::time::Instant::now() < deadline => {
                std::thread::sleep(std::time::Duration::from_millis(50));
            }
            // Timed out, or the wait itself failed: kill and answer "unknown".
            _ => {
                let _ = child.kill();
                let _ = child.wait();
                return false;
            }
        }
    }
    let mut out = String::new();
    match child.stdout.as_mut().map(|s| s.read_to_string(&mut out)) {
        Some(Ok(_)) => out.contains("--session-id"),
        _ => false,
    }
}

/// [`is_internal_session_id`] over a transcript PATH (`…/<session-id>.jsonl`).
/// A path with no stem is not internal — absence of the marker is never proof of
/// anything, but the fail direction here is "treat it as the customer's", which
/// is the same direction every caller already fails in.
pub fn path_is_internal_session(path: &Path) -> bool {
    path.file_stem()
        .and_then(|s| s.to_str())
        .map(is_internal_session_id)
        .unwrap_or(false)
}

// ── THE NONCE REGISTRY ───────────────────────────────────────────────────────

/// Registry dir under an explicit home. Split from [`registry_dir`] so tests can
/// drive it without mutating the process environment (which races under a
/// multi-threaded test runner).
pub fn registry_dir_in(home: &Path) -> PathBuf {
    home.join(REGISTRY_REL)
}

/// Registry dir under the live `$HOME`, or `None` when `HOME` is unset.
/// `None` means "cannot verify" → no exemption.
pub fn registry_dir() -> Option<PathBuf> {
    std::env::var_os("HOME").map(|h| registry_dir_in(Path::new(&h)))
}

/// 128 bits from the OS random source, hex-encoded. Mirrors
/// `owlka_vocab::untrusted::fence_nonce` (same discipline, kept local so this
/// leaf crate stays workspace-dep-free).
fn mint_nonce() -> String {
    use std::io::Read;
    if let Ok(mut f) = std::fs::File::open("/dev/urandom") {
        let mut bytes = [0u8; 16];
        if f.read_exact(&mut bytes).is_ok() {
            let mut s = String::with_capacity(32);
            for b in bytes {
                s.push_str(&format!("{b:02x}"));
            }
            return s;
        }
    }
    // Non-CSPRNG fallback: only reached when the random device is unreadable.
    // Still unique per call, which is what the registry needs.
    use std::collections::hash_map::RandomState;
    use std::hash::{BuildHasher, Hasher};
    use std::sync::atomic::{AtomicU64, Ordering};
    static COUNTER: AtomicU64 = AtomicU64::new(0);
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos() as u64)
        .unwrap_or(0);
    let seq = COUNTER.fetch_add(1, Ordering::Relaxed);
    let draw = |salt: u64| {
        let mut h = RandomState::new().build_hasher();
        h.write_u64(nanos);
        h.write_u64(seq);
        h.write_u64(salt);
        h.finish()
    };
    format!("{:016x}{:016x}", draw(1), draw(2))
}

/// A nonce is only ever `[0-9a-f]{32}`. Validated on the READ side so a hostile
/// `OWLKA_INTERNAL_SPAWN_NONCE` can never be used to traverse out of the
/// registry directory (`../../etc/passwd`) when it is joined as a filename.
fn nonce_is_wellformed(nonce: &str) -> bool {
    nonce.len() == 32 && nonce.bytes().all(|b| b.is_ascii_hexdigit())
}

fn now_unix() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

/// Is `pid` a live process? Uses `kill(pid, 0)`: success means it exists,
/// `EPERM` means it exists but is owned by someone else (still alive), `ESRCH`
/// means gone.
#[cfg(unix)]
pub fn pid_is_live(pid: i32) -> bool {
    if pid <= 0 {
        return false;
    }
    // SAFETY: signal 0 performs error checking only; it delivers no signal.
    let rc = unsafe { libc::kill(pid, 0) };
    if rc == 0 {
        return true;
    }
    std::io::Error::last_os_error().raw_os_error() == Some(libc::EPERM)
}

/// Non-unix has no cheap liveness probe here, so we report UNKNOWN AS ALIVE.
///
/// That is the fail-safe answer for the thing that matters: `spawn_is_finished`
/// would otherwise judge every internal-origin card PROVABLY ORPHANED the moment
/// it passed the age floor, and lapse a real pending card on no evidence at all.
/// That is the worst failure this subsystem has.
///
/// THE COST, STATED HONESTLY. With no liveness signal the sweep can never reclaim
/// anything on this platform, so a registry entry whose owner was killed before
/// its `ReleaseOnDrop` could run (SIGKILL, abort, power loss) leaks permanently —
/// and any card carrying it stays pending forever, which is the immortal-card
/// shape this change exists to end. It is the SAFE half of that shape (a card
/// that will not die, rather than one that dies wrongly), and it is bounded in
/// practice because the approval gate does not ship on Windows at all today.
///
/// An earlier version of this comment ended "The age bound is what stops
/// 'unknown' persisting" — and the same change had already deleted the age bound.
/// A comment that justifies itself with a mechanism the file no longer contains
/// is exactly the class of defect this whole record is about; independent review
/// caught it. When Windows gains the gate, this needs a real probe
/// (`OpenProcess`/`GetExitCodeProcess`), not a clock.
#[cfg(not(unix))]
pub fn pid_is_live(_pid: i32) -> bool {
    true
}

/// Write the registry entry for `nonce`, owned by this process. Returns whether
/// the entry landed; a failure is NOT fatal — the spawn still carries the env
/// var, the hook simply cannot verify it and falls back to the cwd signal.
fn register_in(dir: &Path, nonce: &str, kind: &str) -> bool {
    if std::fs::create_dir_all(dir).is_err() {
        return false;
    }
    let body = format!("pid={}\nts={}\nkind={}\n", std::process::id(), now_unix(), kind);
    // ATOMIC: STAGE THEN RENAME. `fs::write` truncates and then writes, so there
    // is a window where the file exists and is EMPTY. The sweep runs on the same
    // hot path from sibling spawns (`stamp` sweeps before it registers, and the
    // reviewer, writer, investigator, grader and verdict-line writer can all
    // stamp at once), and a sweep that saw that window would have read an
    // unparseable body, called it stale and DELETED a live entry — after which
    // `spawn_is_finished` reports a running spawn as finished and the
    // reconciliation lapses its card. `rename` within one directory is atomic, so
    // the entry is never observable half-written.
    let staged = dir.join(format!("{nonce}.staging"));
    if std::fs::write(&staged, body).is_err() {
        let _ = std::fs::remove_file(&staged);
        return false;
    }
    if std::fs::rename(&staged, dir.join(nonce)).is_err() {
        let _ = std::fs::remove_file(&staged);
        return false;
    }
    true
}

/// How recently a file must have been written for the sweep to leave it alone
/// even when it cannot read it. Belt-and-braces behind the atomic rename above:
/// deleting an entry we merely failed to read is the one sweep outcome that can
/// lapse a live card, so recency buys a second reason not to.
const SWEEP_GRACE_SECS: u64 = 60;

/// Was this file written within [`SWEEP_GRACE_SECS`]? `true` on any error — an
/// unreadable mtime is a reason to leave the file alone, never to delete it.
fn recently_written(p: &Path) -> bool {
    let Ok(meta) = std::fs::metadata(p) else { return true };
    let Ok(modified) = meta.modified() else { return true };
    match modified.elapsed() {
        Ok(age) => age.as_secs() < SWEEP_GRACE_SECS,
        Err(_) => true, // a future mtime (clock skew) — leave it
    }
}

/// Parse an entry body into `(pid, ts, kind)`. Returns `None` on any malformed
/// field — an entry we cannot read is an entry we do not honour.
fn parse_entry(body: &str) -> Option<(i32, u64, String)> {
    let mut pid = None;
    let mut ts = None;
    let mut kind = String::new();
    for line in body.lines() {
        if let Some(v) = line.strip_prefix("pid=") {
            pid = v.trim().parse::<i32>().ok();
        } else if let Some(v) = line.strip_prefix("ts=") {
            ts = v.trim().parse::<u64>().ok();
        } else if let Some(v) = line.strip_prefix("kind=") {
            kind = v.trim().to_string();
        }
    }
    Some((pid?, ts?, kind))
}

/// Verify `nonce` against the registry under `dir`. `Some(kind)` iff the entry
/// exists, is well-formed, and the process that minted it is STILL ALIVE.
///
/// NO AGE TEST. An earlier version had one and this doc still cited it after it
/// was deleted — a broken link describing removed behaviour, on one of the two
/// functions the NEVER-TIME-OUT argument rests on.
///
/// The liveness requirement is what makes this a property of live work rather
/// than a password: a nonce leaked out of a dead spawn buys nothing.
pub fn verify_nonce_in(dir: &Path, nonce: &str) -> Option<String> {
    if !nonce_is_wellformed(nonce) {
        return None;
    }
    let body = std::fs::read_to_string(dir.join(nonce)).ok()?;
    let (pid, _ts, kind) = parse_entry(&body)?;
    if !pid_is_live(pid) {
        return None;
    }
    Some(kind)
}

/// Verify a nonce against the live registry (`$HOME`-resolved).
pub fn verify_nonce(nonce: &str) -> Option<String> {
    verify_nonce_in(&registry_dir()?, nonce)
}

/// Remove registry entries whose OWNER IS DEAD. Age is never a reason — see the
/// note where the age constant used to live. Best-effort and infallible: a sweep
/// failure must never be able to block or change a spawn.
pub fn sweep_in(dir: &Path) {
    let Ok(rd) = std::fs::read_dir(dir) else {
        return;
    };
    for e in rd.flatten() {
        let p = e.path();
        let Some(name) = p.file_name().and_then(|s| s.to_str()) else {
            continue;
        };
        if !nonce_is_wellformed(name) {
            // Anything that is not a nonce does not belong here — but a staging
            // file being renamed into place right now is not litter, so recency
            // protects it.
            if !recently_written(&p) {
                let _ = std::fs::remove_file(&p);
            }
            continue;
        }
        // DEAD OWNER ONLY. Age is deliberately not a reason (see the note where
        // the age constant used to live): a sweep that reclaimed on age would be
        // the TTL this module refuses to have.
        //
        // An UNREADABLE entry is not evidence of anything, and deleting one is
        // the single sweep outcome that can lapse a live card. It is reclaimed
        // only once it has also stopped being recent.
        let stale = match std::fs::read_to_string(&p).ok().and_then(|b| parse_entry(&b)) {
            None => !recently_written(&p),
            Some((pid, _ts, _)) => !pid_is_live(pid),
        };
        if stale {
            let _ = std::fs::remove_file(&p);
        }
    }
}

/// Stamp `cmd` as one of Owlka's OWN internal spawns: mint a nonce, register it
/// against this process, and put it in the child's environment.
///
/// Called from [`crate::apply_registered_env`], the ONE seam every internal
/// `claude` spawn already passes through — the reviewer leg (which builds its
/// own `tokio` Command and calls that seam explicitly), and `run_one`, which
/// drives the investigator, the card writer, the verdict-line writer and the
/// grader. Stamping there rather than at each call site is what makes this
/// complete: a NEW piece of machinery added tomorrow is covered the moment it
/// uses the standard spawn path, with no list to update.
///
/// Returns the nonce. THE CALLER MUST [`release`] IT when the spawn finishes —
/// that release is the positive "this work is over" signal the ask-lapse path
/// depends on, and it is the only thing besides the owner process dying that
/// takes an entry out of the registry. Infallible by construction: a registry
/// failure degrades to the cwd signal, never to a spawn failure.
pub fn stamp(cmd: &mut Command, kind: &str) -> String {
    let nonce = mint_nonce();
    match registry_dir() {
        Some(dir) => {
            // Sweep first so the directory cannot grow without bound across a
            // long app run. Cheap: these entries are a handful of tiny files.
            sweep_in(&dir);
            if !register_in(&dir, &nonce, kind) {
                // SAY SO. The fail direction is safe, but a silent failure here
                // is invisible in BOTH directions at once: it demotes the
                // PRIMARY signal to the weak cwd fallback, and it disables the
                // ask-origin stamp (which only records a nonce that verifies),
                // so an internally-raised card becomes immortal again — the
                // exact shape this module exists to end. The incident's own
                // headline finding was that nothing was watching; shipping a
                // safety primitive with no way to observe it has stopped
                // working would repeat it.
                eprintln!(
                    "[owlka-internal-spawn] registry write FAILED for kind={kind} at {} — \
                     the spawn nonce cannot be verified, so the gate falls back to the \
                     working-directory signal and this spawn's asks cannot lapse on origin.",
                    dir.display()
                );
            }
        }
        None => eprintln!(
            "[owlka-internal-spawn] no HOME, so no spawn registry: the nonce cannot be \
             verified for kind={kind}; the gate falls back to the working-directory signal."
        ),
    }
    cmd.env(NONCE_ENV, &nonce);
    cmd.env(KIND_ENV, kind);
    nonce
}

/// Drop a nonce's registry entry. Optional — [`sweep_in`] reclaims entries
/// whose spawner has exited — but useful for a long-lived process that spawns
/// many children.
pub fn release(nonce: &str) {
    if let Some(dir) = registry_dir() {
        release_in(&dir, nonce);
    }
}

/// [`release`] against an explicit registry directory.
pub fn release_in(dir: &Path, nonce: &str) {
    if !nonce_is_wellformed(nonce) {
        return;
    }
    let _ = std::fs::remove_file(dir.join(nonce));
}

/// Releases a registry entry when it goes out of scope, on every path including
/// an early return or a panic. Holds the nonce.
pub struct ReleaseOnDrop(pub String);

impl Drop for ReleaseOnDrop {
    fn drop(&mut self) {
        release(&self.0);
    }
}

/// Is the spawn behind `nonce` PROVABLY finished?
///
/// Three-valued on purpose, because the two "no" answers are not the same thing
/// and conflating them is how a real card gets swallowed:
///   * `Some(true)`  — the registry is readable and the entry is GONE. The spawn
///                     released it, or its owner died and the sweep reclaimed it.
///                     Positive evidence.
///   * `Some(false)` — the entry is there. Still working. Never lapse.
///   * `None`        — WE CANNOT TELL: no `HOME`, no registry directory, an
///                     unreadable directory, a malformed nonce. Absence of a file
///                     in a directory we cannot read is not evidence of anything.
///
/// The caller must treat `None` exactly like `Some(false)`. The distinction
/// exists so that it is IMPOSSIBLE to write the collapsing `is_none()` shortcut
/// that made an unverifiable nonce look like a finished one.
pub fn spawn_is_finished(nonce: &str) -> Option<bool> {
    if !nonce_is_wellformed(nonce) {
        return None;
    }
    let dir = registry_dir()?;
    // The directory must be READABLE for its emptiness to mean anything.
    std::fs::read_dir(&dir).ok()?;
    Some(!dir.join(nonce).exists() && !dir.join(format!("{nonce}.staging")).exists())
}

/// The full identification, given the action's DECLARED working directory (from
/// the tool payload) and the hook PROCESS's own working directory.
///
/// Reads the nonce from THIS process's environment — correct because the hook is
/// a descendant of the spawned `claude` and inherits its environment.
///
/// Order: nonce first (strong — a property of the work), isolated cwd second
/// (weak — a path allowlist). `None` = not identified = assess it normally.
///
/// ── WHY THE CWD SIGNAL NEEDS BOTH DIRECTORIES ────────────────────────────────
///
/// The DECLARED cwd comes out of the tool payload, and the payload is written by
/// the very agent being judged. On its own it is a claim, not evidence: any
/// session could put `"cwd": "/private/tmp/owlka-writer-cwd"` in a tool call and
/// collect the exemption without ever going near that directory.
///
/// The PROCESS cwd cannot be written by the payload. The hook is spawned by the
/// `claude` under judgement and inherits ITS working directory, and every
/// internal spawn is launched with `current_dir` set to its isolated directory
/// (`run_one`, and the reviewer leg). So for a genuine internal spawn BOTH are
/// the isolated directory, and requiring both costs nothing.
///
/// It does not make forgery impossible — a session that genuinely relocates
/// itself into Owlka's scratch directory still matches — but it removes the
/// free, payload-only forgery, and what remains buys nothing beyond a READ,
/// which the gate waves through for everyone anyway.
///
/// The process cwd is deliberately NOT accepted on its own. A hook whose payload
/// omits `cwd` would then be judged on where the binary happened to start, which
/// is the coupling the agent-worktree guard already recorded as a mistake.
pub fn identify_in(declared_cwd: Option<&Path>, process_cwd: Option<&Path>) -> Option<InternalSpawn> {
    if let Some(nonce) = std::env::var(NONCE_ENV).ok().filter(|s| !s.trim().is_empty()) {
        if let Some(kind) = verify_nonce(nonce.trim()) {
            return Some(InternalSpawn::Nonce { kind });
        }
    }
    let dir = isolated_spawn_cwd(declared_cwd?)?;
    isolated_spawn_cwd(process_cwd?)?;
    Some(InternalSpawn::IsolatedCwd { dir })
}

/// [`identify_in`] resolving the process working directory itself. An
/// unreadable `current_dir()` means the cwd signal cannot be corroborated, so
/// only the nonce can identify — the safe direction.
pub fn identify(declared_cwd: Option<&Path>) -> Option<InternalSpawn> {
    let process_cwd = std::env::current_dir().ok();
    identify_in(declared_cwd, process_cwd.as_deref())
}

