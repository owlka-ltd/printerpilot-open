//! Delete-facts computed prose for the `rm` / recursive-delete class — the J-8
//! mirror the delete class never got (buglog GC-8).
//!
//! Live failure: an `rm -rf`-class card titled "Permanently delete a folder and everything inside it"
//! that NEVER named the folder, repeated the class label ~3x, and whose "Recommendation" was filler.
//! It was a grandma-shaped card (Caution/amber, Approve/Decline/Discuss) but CONTENT-FREE. Two layers
//! were diagnosed; layer 2 (the scrubber blanking every path) is CLOSED — first paths were preserved,
//! then the display scrubber was DELETED OUTRIGHT (CLARITY-1: no scrub between writer output and card
//! body; secret VALUES are redacted only on log surfaces by `scrub_context`). This module is the
//! surviving layer 1: the pre-judge had NO delete-facts branch, so `resolve_action` fell to the
//! generic Bash arm and used the CLASSIFIER's class label as BOTH the title AND the stakes (hence the
//! repetition, and no folder ever named).
//!
//! Built as the sibling of `git_restore.rs` (the rewind-class probe shipped for
//! GC-14 / the desktop app #161) in the same style: parse the target(s), resolve
//! them against the command's EFFECTIVE directory (the `cd` chain), compute
//! read-only + time-bounded facts (does it exist, how many files, is it saved in
//! git so recoverable — or gone for good), and feed a plain-English
//! `resolved_action` + `concrete_stakes` that NAME the target and state the real
//! stakes. FACTS ONLY — the bucket/routing is untouched; a delete still routes
//! exactly as before (an absolute real-path wipe cards in every mode via
//! `is_catastrophe_card_command`; a relative delete reaches the reviewer leg).
//!
//! TARGET NAMING (GC-8, amended by CLARITY-1): a target is named by its quoted BASENAME (`the folder
//! "scratch"`) AND located by its full path — repo-relative when inside a git worktree (`at
//! scenarios/card-quality-regen/__pycache__`), absolute otherwise. The old §4.19a "no raw paths on the
//! card" contract is RETIRED (no-display-scrubber / maximum clarity: full paths are card-legal — cards
//! must name full targets). A token whose name cannot be read honestly (a glob, a shell variable other
//! than `$HOME`, a split-quoted path, a backtick/command-substitution fragment) is still NEVER echoed
//! — the stakes say plainly that exactly which target could not be read (the J-8 rule: uncertainty
//! stated, never invented).

use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use once_cell::sync::Lazy;
use regex::Regex;

use super::*;

/// Whether the delete is recursive (`rm -r`/`-R`/`--recursive` — folders and
/// everything inside) or a plain file delete (`rm <files>`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum DeleteKind {
    /// `rm -r` / `rm -rf` — removes a directory and its whole subtree.
    Recursive,
    /// `rm <file> …` — removes named files only (git refuses a directory).
    Files,
}

/// One parsed `rm`-class delete op (facts input — NEVER a route; the bucket is
/// decided by the classifier/reversibility engine exactly as before).
#[derive(Debug, Clone)]
pub(crate) struct GitDelete {
    pub(crate) kind: DeleteKind,
    /// Card-safe display BASENAMES of the explicit targets, in order. Empty (or
    /// short of `raw_targets`) when a target could not be read honestly — the
    /// missing ones set `targets_suspect`.
    pub(crate) targets: Vec<String>,
    /// A target token was present but could NOT be read as a trustworthy
    /// basename (glob, `$VAR` other than `$HOME`, split-quoted, backtick). The
    /// stakes say so instead of inventing a name (the J-8 rule).
    pub(crate) targets_suspect: bool,
    /// The raw, quote-stripped target tokens — resolved against the effective
    /// directory by the probe. Kept separate from `targets` (display) so the
    /// probe can resolve `~/`, `$HOME`, absolute and relative forms while the
    /// card only ever shows a basename.
    pub(crate) raw_targets: Vec<String>,
    /// How many MORE delete-class segments the same command carries — the stakes
    /// disclose them rather than silently describing only the first.
    pub(crate) extra: usize,
}

// Anchored like GIT_RESTORE_RE / GIT_PUSH_RE: the `rm` must LEAD its segment
// (after optional wrappers / env assignments), so a `grep "rm -rf /"` mention,
// an `echo rm -rf x`, or a `find . -name "rm"` can never be parsed as a real
// delete. The command word must be EXACTLY `rm` followed by whitespace or the
// segment end — NOT `rmdir`, and NOT `rm-preview` / `rm.sh` (a bare `\b` word
// boundary matched those, since `-`/`.` are non-word chars; review false-positive
// that wrongly forced an unrelated executable to `reversible=false`).
pub(crate) static DELETE_RE: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r"^\s*(?:(?:sudo|command|env|nice|nohup|time)\s+)*(?:\w+=\S+\s+)*rm(?:\s|$)").unwrap()
});

/// The token at which `apply_git_dash_c` stops flag-scanning for a delete
/// segment: the `rm` command word itself (a delete carries no `git -C`-style
/// directory flag, so effective-cwd resolution is purely the preceding `cd`
/// chain — the stop makes `effective_git_cwd_for` return that folded cwd
/// unchanged).
pub(crate) const DELETE_STOPS: &[&str] = &["rm"];

/// Hard caps so the parse stage stays bounded on the blocking gate hot path even
/// for a pathological command with thousands of operands / segments (review: the
/// parse ran before the probe deadline was established). We only ever DISPLAY the
/// first [`DELETE_MAX_TARGETS`] and probe that many, so retaining more targets or
/// scanning more segments buys nothing — cap and stop.
const DELETE_MAX_PARSE_TARGETS: usize = 64;
const DELETE_MAX_SEGMENTS: usize = 256;

/// Strip matching outer quotes from a delete operand — BUT keep them when
/// stripping would expose a shell-expansion metacharacter the quotes were
/// suppressing. A QUOTED `$VAR` / leading `~` / glob is a LITERAL filename (bash
/// does not expand inside quotes), so `rm -rf '$HOME'` targets a file literally
/// named `$HOME`, NOT the home directory — stripping to a bare `$HOME` would let
/// the probe mis-expand it and falsely claim a whole-home-folder wipe (review
/// blocker). Keeping the quotes routes the token to the suspect/uncertain path
/// (resolve + display both refuse quote-bearing tokens), the conservative
/// fall-back. A quoted PLAIN name (`"myfile"`) strips normally and is named.
fn strip_delete_token(orig: &str) -> &str {
    let stripped = strip_matching_quotes(orig);
    if stripped != orig
        && (stripped.contains('$')
            || stripped.starts_with('~')
            || stripped.contains(|c| matches!(c, '*' | '?' | '[')))
    {
        return orig; // quotes were suppressing expansion → treat as suspect literal
    }
    stripped
}

/// Parse ONE top-level segment as an `rm`-class delete op. `None` = not one
/// (no `rm` lead, or `rm` with no operand — e.g. `rm --help`).
pub(crate) fn parse_delete(seg: &str) -> Option<GitDelete> {
    parse_delete_with_vars(seg, &VarMap::new())
}

/// [`parse_delete`] with IN-SCRIPT VARIABLE RESOLUTION (fix 3): `$VAR` / `${VAR}` references in the
/// target tokens are expanded from `vars` (traced `VAR=literal` assignments earlier in the same
/// command/script, shell order) BEFORE quote-stripping, so `STAGE="/tmp/x"` + `rm -rf "$STAGE"`
/// resolves to the literal `/tmp/x`. A reference that does not resolve keeps its `$` and falls to the
/// existing honest suspect path ("exactly which could not be read") — never a guess. Env-prefix
/// assignments on the delete segment itself (`STAGE=/x rm -rf "$STAGE"`) are folded in too.
pub(crate) fn parse_delete_with_vars(seg: &str, vars: &VarMap) -> Option<GitDelete> {
    let m = DELETE_RE.captures(seg)?;
    let full = m.get(0)?;
    // Fold `VAR=value` env-prefix assignments the DELETE_RE consumed in its
    // wrapper/assignment prefix (they are visible to this very command).
    let head = &seg[..full.end()];
    let mut local: VarMap;
    let vars: &VarMap = if head.contains('=') {
        local = vars.clone();
        for tok in head.split_whitespace() {
            fold_assignment(tok, &mut local);
        }
        &local
    } else {
        vars
    };
    let args = first_top_level_segment(&seg[full.end()..]);
    let toks: Vec<String> = args
        .split_whitespace()
        .map(|t| {
            let expanded = expand_vars(t, vars);
            strip_delete_token(&expanded).to_string()
        })
        .collect();

    let mut recursive = false;
    let mut raw_targets: Vec<&str> = Vec::new();
    let mut after_dashdash = false;
    let mut skip_next = false;
    for t in &toks {
        let t = t.as_str();
        // The destination word of a preceding bare redirect operator (`> log`) is
        // NOT a delete target — consume it (review fix: `rm x > log` used to name
        // `log` as a deleted file).
        if skip_next {
            skip_next = false;
            continue;
        }
        // Shell redirects are position-independent (the shell strips them before
        // `rm` ever parses `--`), so handle them FIRST. A bare operator (`>`, `2>`)
        // eats its next word; an embedded-target redirect (`>out`, `2>&1`) is
        // skipped whole. Never a target.
        if is_bare_redirect_operator(t) {
            skip_next = true;
            continue;
        }
        if t.contains('>') || t.contains('<') {
            continue;
        }
        if !after_dashdash && t.starts_with('#') {
            break; // a trailing comment
        }
        if !after_dashdash && t == "--" {
            after_dashdash = true;
            continue;
        }
        // A flag (only before `--`; after `--` every token is an operand, even a
        // leading-dash filename). A bare `-` is a filename, not a flag.
        if !after_dashdash && t.len() > 1 && t.starts_with('-') {
            // Short cluster (`-rf`, `-fr`, `-Rf`) or the long form.
            if t == "--recursive" || t == "--dir" {
                recursive = true;
            } else if !t.starts_with("--") && t.chars().skip(1).any(|c| c == 'r' || c == 'R') {
                recursive = true;
            }
            continue;
        }
        raw_targets.push(t);
        if raw_targets.len() >= DELETE_MAX_PARSE_TARGETS {
            break; // bounded: we only display/probe the first few anyway
        }
    }
    if raw_targets.is_empty() {
        return None;
    }

    let (targets, targets_suspect) = collect_delete_names(raw_targets.iter().copied());
    Some(GitDelete {
        kind: if recursive {
            DeleteKind::Recursive
        } else {
            DeleteKind::Files
        },
        targets,
        targets_suspect,
        raw_targets: raw_targets.iter().map(|s| (*s).to_string()).collect(),
        extra: 0,
    })
}

/// Parse a delete op out of a possibly-COMPOUND command: the FIRST delete-class
/// segment provides the facts; any further ones are counted so the stakes can
/// disclose them (never silently describe only the first — the multi-op
/// disclosure principle shared with the push/rewind probes).
pub(crate) fn parse_delete_anywhere(cmd: &str) -> Option<GitDelete> {
    // Trace `VAR=literal` assignment segments IN EXECUTION ORDER (fix 3) so a later delete's `$VAR`
    // target resolves to the value the shell would actually see; an assignment AFTER the delete never
    // applies, and a reassignment-to-dynamic poisons the entry (honest suspect path).
    let mut vars = VarMap::new();
    let mut parsed: Vec<GitDelete> = Vec::new();
    for s in split_top_level_segments(cmd).iter().take(DELETE_MAX_SEGMENTS) {
        if fold_assignment(s, &mut vars) {
            continue;
        }
        if let Some(d) = parse_delete_with_vars(s, &vars) {
            parsed.push(d);
        }
    }
    let extra = parsed.len().saturating_sub(1);
    let mut first = parsed.into_iter().next().or_else(|| parse_delete(cmd))?;
    first.extra = extra;
    Some(first)
}

/// Convert `rm` target tokens into card-safe display BASENAMES, refusing to
/// invent. A `$HOME`/`${HOME}` prefix is understood (the basename after it is a
/// real literal), but ANY other shell metacharacter — a glob (`*`/`?`/`[`), a
/// different `$VAR`, a backtick/command substitution, an unbalanced quote or
/// escape left after quote-stripping — means the token boundary or the name
/// itself is unreliable, so that token names nothing displayable and the WHOLE
/// list is flagged suspect (a partial list would show an invented fragment name;
/// the stakes then say "exactly which could not be read"). A bare home/root/dot
/// target (`~`, `$HOME`, `/`, `.`) names no specific basename and is handled by
/// the prose, so it also counts as "no displayable name here".
fn collect_delete_names<'a, I: Iterator<Item = &'a str>>(toks: I) -> (Vec<String>, bool) {
    let mut out = Vec::new();
    let mut suspect = false;
    for t in toks {
        match delete_display_name(t) {
            Some(name) => out.push(name),
            None => suspect = true,
        }
    }
    (out, suspect)
}

/// The card-safe display basename of ONE delete target token, or `None` when no
/// trustworthy basename can be read from it (see [`collect_delete_names`]).
fn delete_display_name(tok: &str) -> Option<String> {
    // An empty operand (e.g. `rm -rf ""`) names nothing — never claim it targets
    // the current directory.
    if tok.is_empty() {
        return None;
    }
    if tok.contains(|c: char| {
        c.is_control() || matches!(c, '"' | '\'' | '`' | '\\' | '*' | '?' | '[')
    }) {
        return None;
    }
    // `$HOME`/`${HOME}`/`~` are resolvable home prefixes. A leading `~` that
    // `strip_home_prefix` did NOT accept is a `~user`/`~+` form — unresolvable and
    // NEVER named (review blocker: the display path used to echo `"~bob"` even
    // though `resolve_delete_target` refused it, so `rm -rf ~bob` rendered as a
    // named folder and under-stated a home-wipe). This mirrors the resolve path's
    // reject set so display and resolve agree.
    let body = match strip_home_prefix(tok) {
        Some(rest) => rest,
        None => {
            if tok.starts_with('~') {
                return None;
            }
            tok
        }
    };
    // Any OTHER `$` is an unresolvable variable whose name cannot be trusted.
    if body.contains('$') {
        return None;
    }
    let name = basename(body.trim_end_matches('/'));
    // A bare home / filesystem-root / dot target names no specific basename.
    if name.is_empty() || matches!(name.as_str(), "~" | "." | ".." | "$HOME" | "${HOME}") {
        return None;
    }
    // Final card-safe guard (closes the fallback-branch bypass: the parse-time name
    // is interpolated into prose without the `single()` filter).
    if !is_card_safe_name(&name) {
        return None;
    }
    Some(name)
}

/// Whether a display basename is safe to interpolate into quoted card prose: no
/// quotes, backslashes, control characters, or newlines (a real filename can carry
/// any of these). Used as the final guard before a probe-resolved name is shown.
fn is_card_safe_name(name: &str) -> bool {
    !name.is_empty()
        && !name.contains(|c: char| {
            c.is_control() || matches!(c, '"' | '\'' | '`' | '\\' | '\n' | '\r')
        })
}

/// If `tok` begins with a home reference — `$HOME` / `${HOME}` / a bare `~` —
/// followed by `/` or the end of the token (NOT `$HOMEWORK`, NOT `~user`), return
/// the remainder (`""` for a bare `$HOME` / `~`). Otherwise `None`.
fn strip_home_prefix(tok: &str) -> Option<&str> {
    // Longest-first so `${HOME}` is matched before `$HOME`. `~` is the tilde form
    // the docstring promised but the original array omitted (the `rm -rf ~/foo`
    // wrong-path + `rm -rf ~` HomeItself-bypass bug caught in review).
    for prefix in ["${HOME}", "$HOME", "~"] {
        if let Some(rest) = tok.strip_prefix(prefix) {
            if rest.is_empty() || rest.starts_with('/') {
                return Some(rest);
            }
        }
    }
    None
}

/// Resolve a raw `rm` target token to an absolute path for the read-only probe.
/// Handles absolute, `~`/`~/`, `$HOME`/`${HOME}`, and plain-relative (against the
/// effective `cur`) forms. `None` when it cannot be resolved CONFIDENTLY (a glob,
/// another `$VAR`, a backtick, `~user`) — the probe then contributes no facts and
/// the stakes state the uncertainty (never a wrong-path fact).
fn resolve_delete_target(cur: &Path, tok: &str) -> Option<PathBuf> {
    // Reject ANY shell metacharacter or quoting artifact that makes the token
    // boundary or the name unreliable — including quotes/backslashes (a split- or
    // escaped-quote token like `"my` must NOT be probed as a literal path and then
    // named; that would invent a fragment name, breaking the J-8 rule). Mirrors
    // `delete_display_name`'s reject set so the display and resolve paths agree.
    if tok.is_empty() {
        return None; // an empty operand resolves to nothing, never the cwd
    }
    if tok.contains(|c: char| {
        c.is_control() || matches!(c, '`' | '*' | '?' | '[' | '"' | '\'' | '\\')
    }) {
        return None;
    }
    if let Some(rest) = strip_home_prefix(tok) {
        let home = home_dir()?;
        return Some(if rest.is_empty() {
            home
        } else {
            home.join(rest.trim_start_matches('/'))
        });
    }
    // A leading `~` that `strip_home_prefix` did NOT accept is a `~user` / `~+`
    // form we cannot resolve to a real path → refuse (never a `cwd/~user` fact).
    if tok.starts_with('~') {
        return None;
    }
    if tok.contains('$') {
        return None; // an unresolvable variable
    }
    join_path(cur, tok)
}

/// Whether a deleted target could be brought back afterwards.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Recoverability {
    /// Tracked in git AND clean (no uncommitted edits) — restorable with git.
    GitClean,
    /// Tracked in git but with uncommitted edits — the committed state is
    /// restorable; the unsaved edits would be lost.
    GitDirty,
    /// Inside a repo but NOT tracked (new / ignored), or not in any repo — a
    /// plain `rm` bypasses the Trash, so it is gone for good.
    Gone,
    /// Could not be determined (git missing / probe timed out / path
    /// unresolvable) — treated as permanent in the prose, never claimed safe.
    Unknown,
}

/// A coarse locator for where the target lives (project / home / elsewhere). The precise position is
/// carried separately by [`DeleteTargetFacts::display_path`] (CLARITY-1: full paths are card-legal).
#[derive(Debug, Clone)]
pub(crate) enum DeleteLocation {
    /// The user's entire home folder (`rm -rf ~` / `$HOME`).
    HomeItself,
    /// Inside a named git project.
    Project(String),
    /// Inside the user's home area (not a git project).
    Home,
    /// Somewhere else on this Mac.
    Elsewhere,
    /// The location could not be determined.
    Unknown,
}

/// Read-only, time-bounded facts about ONE delete target.
#[derive(Debug, Clone)]
pub(crate) struct DeleteTargetFacts {
    /// Display basename of the resolved target (authoritative — from the
    /// resolved path, so `$HOME/x` still yields `x`).
    pub(crate) name: String,
    /// The target's card-display path (CLARITY-1: full paths are card-legal):
    /// RELATIVE to the git worktree root when the target is inside a repo
    /// (`scenarios/card-quality-regen/__pycache__`), else the absolute path. The
    /// prose omits it when it adds nothing over `name` (target directly at the
    /// reference root) or is not card-safe.
    pub(crate) display_path: String,
    pub(crate) location: DeleteLocation,
    /// Whether the path exists right now.
    pub(crate) exists: bool,
    /// Whether it is a directory (vs a file).
    pub(crate) is_dir: bool,
    /// Count of files inside a directory target (bounded walk). `Some((n, true))`
    /// = at least `n` (the cap was hit). `None` = not counted / not a directory.
    pub(crate) file_count: Option<(u32, bool)>,
    pub(crate) recoverable: Recoverability,
}

/// The read-only probe result for one delete op.
#[derive(Debug, Clone)]
pub(crate) struct DeleteProbe {
    /// Per-target facts, for the targets that could be resolved (capped so the
    /// blocking gate path stays bounded).
    pub(crate) items: Vec<DeleteTargetFacts>,
    /// True when at least one raw target could NOT be resolved (glob / `$VAR` /
    /// backtick) — the stakes disclose the uncertainty.
    pub(crate) unresolved: bool,
}

/// The most targets a single card describes concretely (the rest are summarised).
const DELETE_MAX_TARGETS: usize = 3;
/// Overall wall-clock budget for ONE delete probe (across all targets + the
/// bounded directory walks). Each git call keeps the fast 5s [`GIT_TIMEOUT`];
/// this bounds the pathological stacked case on the blocking gate path (mirrors
/// `RESTORE_PROBE_BUDGET`).
const DELETE_PROBE_BUDGET: Duration = Duration::from_secs(10);
/// The directory-walk file-count cap: beyond this we report "N+" rather than
/// walking a huge tree (e.g. a `node_modules`) on the blocking path.
const DELETE_COUNT_CAP: u32 = 20_000;

/// Probe read-only facts for a delete op in its EFFECTIVE directory. `None` when
/// nothing could be resolved at all — the stakes then state the uncertainty
/// (never fiction).
pub(crate) fn probe_delete(cur: &Path, d: &GitDelete) -> Option<DeleteProbe> {
    let deadline = Instant::now() + DELETE_PROBE_BUDGET;
    let mut items = Vec::new();
    let mut unresolved = false;
    for tok in &d.raw_targets {
        if items.len() >= DELETE_MAX_TARGETS {
            // Remaining targets are summarised by the prose ("and N more"); do
            // not spend probe budget naming every one.
            break;
        }
        match resolve_delete_target(cur, tok) {
            Some(abs) => {
                if let Some(f) = probe_one_delete_target(&abs, deadline) {
                    items.push(f);
                } else {
                    unresolved = true;
                }
            }
            None => unresolved = true,
        }
    }
    if items.is_empty() && !unresolved {
        return None;
    }
    Some(DeleteProbe { items, unresolved })
}

/// Read-only facts for ONE resolved absolute target path.
fn probe_one_delete_target(abs: &Path, deadline: Instant) -> Option<DeleteTargetFacts> {
    let name = basename(&abs.to_string_lossy());
    let meta = std::fs::symlink_metadata(abs).ok();
    let exists = meta.is_some();
    let is_dir = meta.as_ref().map(|m| m.is_dir()).unwrap_or(false);

    // The directory to run git in: the target itself when it is an existing
    // directory, else its parent (a file, or a not-yet-existing path).
    let git_dir: PathBuf = if is_dir {
        abs.to_path_buf()
    } else {
        abs.parent().map(Path::to_path_buf).unwrap_or_else(|| abs.to_path_buf())
    };

    let (location, toplevel) = delete_location(abs, &git_dir, deadline);
    // The card-display path (CLARITY-1): repo-relative when the worktree root is
    // known, else the absolute path — reusing the `--show-toplevel` answer the
    // location probe already fetched (no extra git call inside the probe budget).
    let display_path = toplevel
        .as_deref()
        .and_then(|top| relative_to_worktree(abs, top))
        .unwrap_or_else(|| abs.to_string_lossy().into_owned());
    let recoverable = delete_recoverability(abs, &git_dir, exists, deadline);
    let file_count = if is_dir {
        Some(count_entries_bounded(abs, deadline))
    } else {
        None
    };

    Some(DeleteTargetFacts {
        name,
        display_path,
        location,
        exists,
        is_dir,
        file_count,
        recoverable,
    })
}

/// The target's path RELATIVE to the git worktree root, for card display. `None`
/// (caller falls back to the absolute path — honest, never wrong) when the target
/// is not under the root, IS the root itself (the absolute path is clearer than
/// an empty relative one), or the paths cannot be compared. Canonicalises both
/// sides when possible so a `/tmp` → `/private/tmp` symlink or a `./` hop does
/// not defeat the prefix match.
fn relative_to_worktree(abs: &Path, top: &Path) -> Option<String> {
    let a = std::fs::canonicalize(abs).unwrap_or_else(|_| abs.to_path_buf());
    let t = std::fs::canonicalize(top).unwrap_or_else(|_| top.to_path_buf());
    let rel = a.strip_prefix(&t).ok()?;
    if rel.as_os_str().is_empty() {
        return None;
    }
    Some(rel.to_string_lossy().into_owned())
}

/// Where the target lives (project name / home / else), plus the git worktree
/// TOPLEVEL when the target sits inside a repo — returned alongside so the probe
/// can compute the repo-relative display path without a second `rev-parse`
/// round-trip against the probe budget.
fn delete_location(
    abs: &Path,
    git_dir: &Path,
    deadline: Instant,
) -> (DeleteLocation, Option<PathBuf>) {
    if let Some(home) = home_dir() {
        if abs == home {
            return (DeleteLocation::HomeItself, None);
        }
    }
    let g = |args: &[&str]| -> Option<String> {
        let remaining = deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            return None;
        }
        // Clamp to the remaining overall budget so a call started just under the
        // deadline cannot overrun the advertised probe budget by a full GIT_TIMEOUT.
        run_git(git_dir, args, GIT_TIMEOUT.min(remaining))
    };
    let mut toplevel: Option<PathBuf> = None;
    if g(&["rev-parse", "--is-inside-work-tree"]).as_deref() == Some("true") {
        toplevel = g(&["rev-parse", "--show-toplevel"])
            .map(|s| PathBuf::from(s.trim()))
            .filter(|p| !p.as_os_str().is_empty());
        let repo = g(&["remote", "get-url", "origin"])
            .as_deref()
            .and_then(repo_name_from_url)
            .or_else(|| {
                toplevel
                    .as_deref()
                    .map(|t| basename(&t.to_string_lossy()))
                    .filter(|s| !s.is_empty())
            });
        // Only name the project when the repo name is itself card-safe (a repo dir
        // or remote-derived name could carry a quote/control char that would break
        // the quoted prose). Otherwise fall through to the home/elsewhere locator.
        if let Some(repo) = repo.filter(|r| is_card_safe_name(r)) {
            return (DeleteLocation::Project(repo), toplevel);
        }
    }
    if let Some(home) = home_dir() {
        if abs.starts_with(&home) {
            return (DeleteLocation::Home, toplevel);
        }
    }
    // A resolvable, existing path we simply could not classify further.
    if abs.exists() {
        (DeleteLocation::Elsewhere, toplevel)
    } else {
        (DeleteLocation::Unknown, toplevel)
    }
}

/// Whether the resolved target IS the git worktree root (so `rm -rf` would remove
/// `.git` itself). Compares canonicalised paths so a `/tmp` → `/private/tmp` symlink
/// (or a `./` in the token) does not defeat the match. `g` is the deadline-clamped
/// git runner for the target's directory.
fn is_worktree_root<F: Fn(&[&str]) -> Option<String>>(abs: &Path, g: &F) -> bool {
    let Some(top) = g(&["rev-parse", "--show-toplevel"]) else {
        return false;
    };
    match (std::fs::canonicalize(top.trim()), std::fs::canonicalize(abs)) {
        (Ok(top), Ok(tgt)) => top == tgt,
        _ => false,
    }
}

/// Whether the target's contents could be restored after deletion.
fn delete_recoverability(
    abs: &Path,
    git_dir: &Path,
    exists: bool,
    deadline: Instant,
) -> Recoverability {
    if !exists {
        // Nothing there to lose; recoverability is moot — the prose leads on
        // "does not currently exist" instead.
        return Recoverability::Unknown;
    }
    let g = |args: &[&str]| -> Option<String> {
        let remaining = deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            return None;
        }
        run_git(git_dir, args, GIT_TIMEOUT.min(remaining))
    };
    if g(&["rev-parse", "--is-inside-work-tree"]).as_deref() != Some("true") {
        // Not under version control → a plain `rm` bypasses the Trash → gone.
        return Recoverability::Gone;
    }
    // If the target IS the repository root, `rm -rf` deletes `.git` along with the
    // worktree — the LOCAL history goes with it, so the files are NOT restorable in
    // place with git afterwards (commits may exist only locally). Conservatively
    // treat it as gone-for-good rather than falsely claim git recovery (review
    // blocker: a clean repo-root delete read "saved in git ... can be restored").
    if is_worktree_root(abs, &g) {
        return Recoverability::Gone;
    }
    let path_arg = abs.to_string_lossy();
    let tracked = match g(&["ls-files", "-z", "--", &path_arg]) {
        Some(out) => out.split('\0').filter(|s| !s.is_empty()).count(),
        None => return Recoverability::Unknown,
    };
    if tracked == 0 {
        // Inside a repo but untracked or ignored → not saved in git → gone.
        return Recoverability::Gone;
    }
    // Tracked. Would the delete take ANYTHING that git could not restore? A
    // `--porcelain` line means either a tracked modification/staging (`_M`, `M_`,
    // …) OR untracked/ignored content inside the target (`??`). BOTH are lost by a
    // plain `rm`: the committed tracked state is restorable, but uncommitted edits
    // AND files not saved in git are gone. Only a directory that is fully tracked
    // AND clean (empty porcelain) is `GitClean`. (Review fix: the old check ignored
    // `??` lines and over-claimed a dir with untracked files as fully recoverable.)
    // `--ignored` so gitignored content inside the target (which `rm` also wipes
    // and which is NOT in git) shows as `!!` lines and counts as unrecoverable —
    // without it a committed folder holding only ignored files reads GitClean and
    // falsely claims full recovery (review blocker).
    match g(&["status", "--porcelain", "--ignored", "--", &path_arg]) {
        Some(out) => {
            let has_unrecoverable = out.lines().any(|l| !l.is_empty());
            if has_unrecoverable {
                Recoverability::GitDirty
            } else {
                Recoverability::GitClean
            }
        }
        None => Recoverability::Unknown,
    }
}

/// Count files under a directory, read-only + bounded by a file cap and the
/// probe deadline. Returns `(count, capped)`; `capped` = the cap or the deadline
/// stopped the walk (so the true count is at least `count`). Symlinks are NOT
/// followed (a plain `rm -rf` removes the link, not the linked tree).
///
/// STAYS ON THE TARGET'S OWN VOLUME, like `find -xdev`. A folder that is another volume's mount point
/// is not walked; the count is then a lower bound ("at least N"). Reading a REMOVABLE or network
/// volume can make macOS ask the user for permission, and `read_dir` waits for that answer with no
/// timeout, so the deadline never fires. Measured: the `rm -rf /` case of `full_auto_policy` hung on
/// the Mac mini CI runner from 08:12 while tccd prompted for `kTCCServiceSystemPolicyRemovableVolumes`
/// on a USB disk under `/Volumes`. On the live gate it would freeze the approval of any delete whose
/// folder held a mounted volume. Only the count shown on the card changes.
fn count_entries_bounded(dir: &Path, deadline: Instant) -> (u32, bool) {
    let root_volume = volume_of(dir);
    count_entries_bounded_with(dir, deadline, |p| root_volume.is_some() && volume_of(p) == root_volume)
}

/// The device a path's own entry lives on (`lstat`, never followed: reading the
/// metadata of a mount point does not read the volume's contents). `None`
/// where there is no such notion (non-unix) or it cannot be read.
fn volume_of(p: &Path) -> Option<u64> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        std::fs::symlink_metadata(p).ok().map(|m| m.dev())
    }
    #[cfg(not(unix))]
    {
        let _ = p;
        None
    }
}

/// The walk itself, with "may this sub-folder be entered" injected so a test
/// can stand in for a mount point. `same_volume` is asked only for folders.
fn count_entries_bounded_with(
    dir: &Path,
    deadline: Instant,
    same_volume: impl Fn(&Path) -> bool,
) -> (u32, bool) {
    let mut count = 0u32;
    // Bound TOTAL visited nodes (dirs AND files), not just files: a tree of many
    // empty directories would otherwise grow the stack without hitting the file
    // cap (review fix — the walk must be size-bounded, not just time-bounded).
    let mut nodes = 0u32;
    // Any read/type/deadline shortfall makes the count a LOWER BOUND, reported as
    // "at least N" rather than an exact (possibly under-counted) figure.
    let mut incomplete = false;
    // Non-unix has no volume id: keep the walk exactly as it was there.
    let check_volume = cfg!(unix);
    let mut stack = vec![dir.to_path_buf()];
    while let Some(d) = stack.pop() {
        if count >= DELETE_COUNT_CAP || nodes >= DELETE_COUNT_CAP || Instant::now() >= deadline {
            return (count, true);
        }
        let entries = match std::fs::read_dir(&d) {
            Ok(e) => e,
            Err(_) => {
                incomplete = true; // an unreadable subtree — the count is partial
                continue;
            }
        };
        for entry in entries.flatten() {
            if count >= DELETE_COUNT_CAP || nodes >= DELETE_COUNT_CAP || Instant::now() >= deadline {
                return (count, true);
            }
            nodes += 1;
            let ft = match entry.file_type() {
                Ok(ft) => ft,
                Err(_) => {
                    incomplete = true;
                    continue;
                }
            };
            if ft.is_dir() {
                let path = entry.path();
                if check_volume && !same_volume(&path) {
                    // Another volume mounted here: not walked (see above).
                    incomplete = true;
                    continue;
                }
                stack.push(path); // recurse (symlinked dirs are not followed)
            } else {
                count += 1;
            }
        }
    }
    (count, incomplete)
}


// ── PROVEN NO-OP (grading round 12, #3) ──────────────────────
//
// The case: a card asked about deleting a folder that did not exist. An action
// that changes nothing is safe by definition, and declining it costs nothing,
// so it should be rejected as unneeded before it ever reaches the owner.
//
// STRICT BAR — a delete is a PROVEN no-op only when ALL of these hold:
//   * the delete is the WHOLE command: a single top-level segment that starts
//     with a bare `rm` (no sudo/env wrappers), or a confidently-tracked
//     `cd <dir>` prefix chain plus exactly ONE such delete segment;
//   * no command substitution, no redirects (`> log` writes a file — not a
//     no-op), no pipes/compounds (the segment split refuses them);
//   * the EFFECTIVE cwd is confirmed: the resolved directory exists on disk
//     (the #3 nuance — `rm -rf scratch_data` is RELATIVE, so its no-op-ness
//     depends on the run directory; an untracked `cd` already refused above);
//   * every target token is a literal the probe could resolve (no globs, no
//     `$VAR`, no split quotes — `targets_suspect`/`unresolved` refuse), EVERY
//     target was probed (no cap overflow), and EVERY one is absent (a dangling
//     symlink counts as PRESENT — `symlink_metadata` sees the link itself).
// Anything short of proof returns `None` → today's behaviour, unchanged.

/// Whether `cmd`'s shape is "the delete IS the whole command" (see the bar
/// above). `dir_confirmed` is the pre-resolved effective delete directory.
pub(crate) fn delete_is_whole_command(cmd: &str, event_cwd: &Path) -> bool {
    if has_command_substitution(cmd) || cmd.contains('>') || cmd.contains('<') {
        return false;
    }
    let segs = split_top_level_segments(cmd);
    if segs.is_empty() {
        return false;
    }
    let mut cur = event_cwd.to_path_buf();
    let mut delete_segments = 0usize;
    for seg in &segs {
        match cd_effect(seg, &cur) {
            CdEffect::Chdir(next) => {
                cur = next;
                continue;
            }
            CdEffect::Unknown => return false,
            CdEffect::None => {}
        }
        // The strictest lead: a bare `rm`, no sudo/command/env wrapper.
        let lead_is_bare_rm = seg
            .trim_start()
            .split_whitespace()
            .next()
            .map(|w| w == "rm")
            .unwrap_or(false);
        if lead_is_bare_rm && parse_delete(seg).is_some() {
            delete_segments += 1;
        } else {
            return false; // any non-cd, non-delete segment refuses
        }
    }
    delete_segments == 1
}

// ── UNREADABLE IRREVERSIBLE DELETE → REFUSE, NEVER DELEGATE ──────────────────
//
// THE LIVE CARD THIS CLOSES (production-readiness audit §5.6). A real card, ANSWERED, read:
//
//   headline: "Permanently delete a folder — exact target unclear"
//   body:     "…it cuts off before showing me the final step, which deletes a
//              folder — I can't see which one… this would erase real files for
//              good, since this kind of delete skips the Trash."
//   why_gated: "" (empty)
//
// The prose is admirably honest. The BEHAVIOUR is not. Owlka worked out that (a)
// the action permanently destroys files and (b) it could not tell WHICH files —
// and then asked the owner to decide anyway. There is no decision available
// there: approving is consenting to an unknown, and no amount of card polish can
// supply the missing fact.
//
// the approval spec settles it in two places. The card content contract requires a
// card to name "the CONCRETE target" and the "COMPUTED concrete stakes"; a card
// that cannot is a spec violation, not a card to write better. And T4 outcome 2
// (auto-decline) exists precisely for actions that must not reach the customer.
// So this class DECLINES — deterministically, with a reason the agent can act on.
//
// STRICTLY SCOPED. Refusing requires ALL of:
//   * a RECURSIVE delete (`rm -r`) — the class that removes whole trees, skips
//     the Trash and cannot be undone. Plain `rm file` is untouched.
//   * NOTHING nameable: no target resolved to real probe facts AND no card-safe
//     display name survived the parse. One resolvable target alongside one
//     unresolvable one still CARDS as today — the card has a concrete fact to
//     lead with and the prose already discloses the remainder honestly.
// Anything short of that returns `None` and today's behaviour stands.

/// Should this recursive delete be REFUSED rather than carded, because Owlka
/// cannot say what it would destroy? Returns the plain-English deny reason.
///
/// PURE apart from the probe facts handed in — unit-tested directly, no
/// filesystem or git access of its own.
pub(crate) fn unreadable_irreversible_delete(
    d: &GitDelete,
    probe: Option<&DeleteProbe>,
) -> Option<String> {
    // Only the irreversible, whole-tree class.
    if !matches!(d.kind, DeleteKind::Recursive) {
        return None;
    }
    // Anything nameable at all → card as today.
    let has_probe_facts = probe.map(|p| !p.items.is_empty()).unwrap_or(false);
    let has_display_name = d.targets.iter().any(|t| !t.trim().is_empty());
    if has_probe_facts || has_display_name {
        return None;
    }
    Some(
        "Blocked — Owlka will not ask for approval on a permanent delete whose target it \
         cannot read. This command removes a folder and everything inside it, skips the \
         Trash, and cannot be undone; but the path it would remove could not be resolved \
         (it is a wildcard, a shell variable, quoted in a way that splits the name, or it \
         was cut off), so nobody — you, the owner, or Owlka — can see what would be \
         erased. Nothing has run and nothing has changed. Re-run it with the exact path \
         written out literally and it will be judged normally."
            .to_string(),
    )
}

/// The proven-no-op verdict for one delete op: `Some((deny_reason, receipt))`
/// iff EVERY literal target was resolved against a CONFIRMED effective cwd and
/// proven absent. The caller has already established the whole-command shape
/// via [`delete_is_whole_command`].
pub(crate) fn proven_noop_delete(
    d: &GitDelete,
    dir: &Path,
    probe: &DeleteProbe,
) -> Option<(String, String)> {
    // The effective cwd must itself exist — relative targets resolve against it.
    if !dir.is_dir() {
        return None;
    }
    if d.extra > 0 || d.targets_suspect {
        return None;
    }
    // Every raw target must have been probed (the probe caps at
    // DELETE_MAX_TARGETS) and every probed target must be resolvable + absent.
    if probe.unresolved
        || d.raw_targets.is_empty()
        || d.raw_targets.len() > DELETE_MAX_TARGETS
        || probe.items.len() != d.raw_targets.len()
        || probe.items.iter().any(|f| f.exists)
    {
        return None;
    }
    // Card-safe display names for every target (guaranteed by !targets_suspect).
    if d.targets.len() != d.raw_targets.len() {
        return None;
    }
    let noun = |plural: bool| match (d.kind, plural) {
        (DeleteKind::Recursive, false) => "folder",
        (DeleteKind::Recursive, true) => "folders",
        (DeleteKind::Files, false) => "file",
        (DeleteKind::Files, true) => "files",
    };
    let named = join_quoted(&d.targets, 3);
    let (deny_reason, receipt) = if d.targets.len() == 1 {
        (
            format!(
                "Nothing exists at that path — there is no {n} named {named} at the expected location, so there is nothing to delete. Re-check the target or skip this step.",
                n = noun(false)
            ),
            format!(
                "Proven no-op: the {n} {named} was checked on disk and does not exist, so this delete would change nothing. Declined back to Claude as unneeded — no card was raised.",
                n = noun(false)
            ),
        )
    } else {
        (
            format!(
                "Nothing exists at those paths — none of the {n} {named} exist at the expected locations, so there is nothing to delete. Re-check the targets or skip this step.",
                n = noun(true)
            ),
            format!(
                "Proven no-op: the {n} {named} were checked on disk and none exist, so this delete would change nothing. Declined back to Claude as unneeded — no card was raised.",
                n = noun(true)
            ),
        )
    };
    Some((deny_reason, receipt))
}

/// The computed-facts view of one delete op for the prose builders.
pub(crate) struct DeleteStakes<'a> {
    pub(crate) delete: &'a GitDelete,
    pub(crate) probe: Option<&'a DeleteProbe>,
}

impl DeleteStakes<'_> {
    /// The single concrete target this card is about, when the command deletes
    /// exactly one target that resolved to real facts. Used to keep the headline
    /// specific ("the folder \"scratch\"") without over-claiming on a multi- or
    /// unresolved delete.
    fn single(&self) -> Option<&DeleteTargetFacts> {
        let p = self.probe?;
        // A suspect parse (glob / `$VAR` / backtick / split- or embedded-quote)
        // never reaches the rich single-target path: `resolve_delete_target`
        // refuses those tokens, so the probe records `unresolved` (or a >1 token
        // count for a split quote) and `single` bails here — no invented fragment
        // (J-8). A legitimately nameless-but-CLEAN target (`~`, `$HOME`, `.`, `/`)
        // still resolves and is handled by the rich prose (HomeItself, etc.).
        if p.unresolved || p.items.len() != 1 || self.delete.raw_targets.len() != 1 {
            return None;
        }
        // Belt-and-braces: the resolved basename must itself be card-safe (a real
        // filename can contain a quote, control char, or newline). If it is not,
        // do not name it (fall to the generic, uncertainty-stating prose).
        p.items.first().filter(|f| is_card_safe_name(&f.name))
    }
}

/// The plain-English resolved ACTION for a delete op — NAMES the concrete target
/// when it resolved, an honest generic otherwise. NEVER the classifier's static
/// class label used verbatim as both title and stakes (the GC-8 repetition).
pub(crate) fn delete_resolved_action(view: &DeleteStakes<'_>) -> String {
    // A single resolved target: name it, matching its kind.
    if let Some(f) = view.single() {
        if matches!(f.location, DeleteLocation::HomeItself) {
            return "Permanently delete your entire home folder".to_string();
        }
        return match (view.delete.kind, f.is_dir) {
            (DeleteKind::Recursive, _) | (_, true) => {
                format!("Permanently delete the folder \"{}\"", f.name)
            }
            (DeleteKind::Files, false) => format!("Permanently delete the file \"{}\"", f.name),
        };
    }
    // Multiple concrete display names (from the parse), no single-target probe.
    let named = &view.delete.targets;
    if !view.delete.targets_suspect && named.len() >= 2 {
        let noun = match view.delete.kind {
            DeleteKind::Recursive => "folders",
            DeleteKind::Files => "files",
        };
        return format!("Permanently delete the {noun} {}", join_quoted(named, 3));
    }
    if !view.delete.targets_suspect && named.len() == 1 {
        return match view.delete.kind {
            DeleteKind::Recursive => format!("Permanently delete the folder \"{}\"", named[0]),
            DeleteKind::Files => format!("Permanently delete the file \"{}\"", named[0]),
        };
    }
    // Nothing could be read honestly — the WHAT without an invented target; the
    // stakes explain the uncertainty (never a repeat of this line).
    match view.delete.kind {
        DeleteKind::Recursive => "Permanently delete a folder and everything inside it".to_string(),
        DeleteKind::Files => "Permanently delete one or more files".to_string(),
    }
}

/// The concrete-stakes line for one delete op. Every figure is COMPUTED from a read-only, time-bounded
/// probe in the op's EFFECTIVE directory; every figure that could not be computed is stated as
/// unknown, never invented (the J-8 rule). Targets are named by quoted basename AND located by their
/// display path (CLARITY-1: full paths are card-legal — the old §4.19a "no raw paths on the card" rule
/// is retired).
pub(crate) fn delete_stakes_line(view: &DeleteStakes<'_>) -> String {
    let d = view.delete;
    let mut line = delete_stakes_core(view);
    if d.extra > 0 {
        line.push_str(&format!(
            " This command also contains {n} further delete step(s); the figures above cover only the first.",
            n = d.extra
        ));
    }
    line
}

fn delete_stakes_core(view: &DeleteStakes<'_>) -> String {
    let d = view.delete;
    // The rich, single-target case: NAME it, locate it, size it, and say whether
    // it can be brought back.
    if let Some(f) = view.single() {
        return single_target_stakes(d.kind, f);
    }

    // A multi-target delete with readable names but no single-target probe.
    let named = &d.targets;
    if !d.targets_suspect && !named.is_empty() {
        let noun = match d.kind {
            DeleteKind::Recursive => "folders and everything inside them",
            DeleteKind::Files => "files",
        };
        return format!(
            "Permanently deletes the {noun} {}. A plain delete bypasses the Trash, so anything not saved in git cannot be recovered.",
            join_quoted(named, 3)
        );
    }

    // Nothing could be read honestly (glob / variable / split-quoted target).
    let what = match d.kind {
        DeleteKind::Recursive => "one or more folders and everything inside them",
        DeleteKind::Files => "one or more files",
    };
    format!(
        "This permanently deletes {what}, but exactly which could not be read from this command. A plain delete bypasses the Trash. It needs a closer look before it runs."
    )
}

/// The stakes for a single, resolved target — the heart of the fix.
fn single_target_stakes(kind: DeleteKind, f: &DeleteTargetFacts) -> String {
    if matches!(f.location, DeleteLocation::HomeItself) {
        return "Permanently deletes your ENTIRE home folder and everything inside it. This removes your files, settings, and projects and cannot be undone from the Trash. It needs the closest look before it runs.".to_string();
    }
    let where_clause = match &f.location {
        DeleteLocation::Project(repo) => format!("In the project \"{repo}\", ", ),
        DeleteLocation::Home => "In your home folder, ".to_string(),
        DeleteLocation::Elsewhere | DeleteLocation::Unknown => String::new(),
        DeleteLocation::HomeItself => unreachable!(),
    };
    // CLARITY-1 (full paths are card-legal — cards name full targets): locate the target by its display
    // path (repo-relative inside a repo, absolute otherwise), not just its basename. Omitted when it adds
    // nothing over the name (target directly at the reference root) or when the path is not safe to
    // interpolate into prose.
    let at_path = if f.display_path != f.name && is_card_safe_name(&f.display_path) {
        format!(" at {}", f.display_path)
    } else {
        String::new()
    };

    if !f.exists {
        let noun = if matches!(kind, DeleteKind::Recursive) || f.is_dir {
            "folder"
        } else {
            "file"
        };
        return if at_path.is_empty() {
            format!(
                "{where_clause}the {noun} \"{name}\" does not currently exist at the expected location, so this command may delete nothing (or something created before it runs). It needs a closer look before it runs.",
                name = f.name,
            )
        } else {
            format!(
                "{where_clause}the {noun} \"{name}\"{at_path} does not currently exist, so this command may delete nothing (or something created before it runs). It needs a closer look before it runs.",
                name = f.name,
            )
        };
    }

    let (noun, contents) = if f.is_dir {
        let size = match f.file_count {
            Some((n, true)) => format!(" and its contents (at least {n} files)"),
            Some((0, false)) => " (currently empty)".to_string(),
            Some((n, false)) => format!(" and everything inside it ({n} file{})", plural(n)),
            None => " and everything inside it".to_string(),
        };
        ("folder", size)
    } else {
        ("file", String::new())
    };

    // REGENERABLE-CACHE HONESTY (the `__pycache__` card — the stakes sibling of the REGENDEL-1 routing
    // fix): an UNTRACKED build cache (`__pycache__`, `node_modules`, `target`, `DerivedData`, …) rebuilds
    // on the next run, so "cannot be undone" was technically true but misleading — nothing the customer
    // authored is at stake. The basename list is the classifier's own `REGENERABLE_BASENAMES` (one source
    // of truth, never a duplicated list that could drift from the auto-approve carve-out). TRACKED
    // targets keep the git-recovery copy — git, not the rebuild, is the honest recovery story there.
    let regenerable_cache = owlka_classifier::patterns::REGENERABLE_BASENAMES
        .iter()
        .any(|b| *b == f.name.to_ascii_lowercase());
    let recovery = match f.recoverable {
        Recoverability::Gone | Recoverability::Unknown if regenerable_cache => {
            " It is a build cache that rebuilds automatically the next time the code runs, so nothing you authored is lost (a plain delete does bypass the Trash)."
        }
        Recoverability::GitClean => {
            " Its contents are saved in git, so the files can be restored with git afterwards."
        }
        Recoverability::GitDirty => {
            " Its committed files can be restored with git, but any unsaved edits and any files not saved in git would be permanently lost."
        }
        Recoverability::Gone => {
            " These files are not saved in git, and a plain delete bypasses the Trash, so this cannot be undone."
        }
        Recoverability::Unknown => {
            " Whether these files are saved in git could not be confirmed, so treat the deletion as permanent."
        }
    };

    format!(
        "{where_clause}this permanently deletes the {noun} \"{name}\"{at_path}{contents}.{recovery}",
        name = f.name,
    )
}

fn plural(n: u32) -> &'static str {
    if n == 1 {
        ""
    } else {
        "s"
    }
}

/// Join display names as quoted, comma-separated, capped at `cap` with a
/// "and N more" tail. Names are already card-safe basenames.
fn join_quoted(names: &[String], cap: usize) -> String {
    let shown: Vec<String> = names.iter().take(cap).map(|n| format!("\"{n}\"")).collect();
    let extra = names.len().saturating_sub(cap);
    match (shown.len(), extra) {
        (_, e) if e > 0 => format!("{} and {e} more", shown.join(", ")),
        (1, _) => shown[0].clone(),
        (n, _) => {
            let (last, rest) = shown.split_last().unwrap();
            let _ = n;
            format!("{} and {last}", rest.join(", "))
        }
    }
}
