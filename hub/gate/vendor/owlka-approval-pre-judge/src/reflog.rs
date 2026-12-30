//! Reflog-reversible LOCAL git ops BEYOND the rewind/restore class — branch
//! deletes, stash operations, a plain rebase, and a plain switch.
//!
//! REVERSIBILITY drives the judge, not the command CATEGORY and not whether the workspace happens to
//! be trusted "Own". These ops are all recoverable by the documented git standard-recovery paths — the
//! reflog (`git reflog` + `git reset`/`git branch <name> <sha>`), the stash reflog (`git stash` keeps
//! its own ref log), and `ORIG_HEAD` after a rebase — so a CONFIRMED-in-repo instance auto-approves
//! REGARDLESS of workspace trust. This is the same principle the rewind/restore class already uses via
//! its probe; this module extends it to the ops `parse_git_restore` does not cover.
//!
//! HONEST + CONSERVATIVE. Two guards keep the auto-approve truthful, never
//! assumed:
//!   * ARBITRARY-CODE ESCAPE. A `git rebase` carrying `-x`/`--exec` runs a shell
//!     command per replayed commit — that is not a reflog-reversible history
//!     move, it is code execution, so it is NOT this class (falls through to
//!     judgement). Only the clean shapes qualify.
//!   * CONFIRMED IN A REPO. We auto-approve ONLY when read-only git confirms the
//!     op runs inside a real git work tree (so the reflog actually exists). A
//!     probe we cannot run (not a repo / unresolvable effective dir / git
//!     missing) is NOT auto-approved — an unverifiable op is judged, never
//!     silently run.

use std::path::Path;

use once_cell::sync::Lazy;
use regex::Regex;

use super::*;

/// Anchored like `GIT_RESTORE_RE`: the subcommand must LEAD its segment (after
/// optional wrappers / env assignments / `git -c/-C` flags), so a quoted
/// mention (`grep "git branch -D"`) or an echo can never be parsed as a real op.
static REFLOG_OTHER_RE: Lazy<Regex> = Lazy::new(|| {
    Regex::new(
        r"^\s*(?:(?:sudo|command|env|nice|nohup|time)\s+)*(?:\w+=\S+\s+)*git\s+(?:-[cC]\s+\S+\s+)*(branch|stash|rebase|switch)\b",
    )
    .unwrap()
});

/// The git subcommand tokens at which `git -C <dir>` flag parsing stops for a
/// reflog-other segment (see [`apply_git_dash_c`]).
pub(crate) const REFLOG_OTHER_STOPS: &[&str] = &["branch", "stash", "rebase", "switch"];

/// True iff `seg` is a CLEAN reflog-reversible-other git op:
///   * `git branch -d/-D/--delete <names>` — a branch delete is reflog-
///     recoverable (`git branch <name> <sha>` from the reflog). Non-delete
///     branch ops (create / rename / set-upstream / list) are NOT this class.
///   * `git stash [push|save|pop|apply|drop|clear|list|show|branch …]` — every
///     stash op is stash-reflog recoverable and runs no repo code.
///   * `git switch …` — a plain switch only moves the working tree between saved
///     versions; local state is standard-recoverable and no repo code runs.
///   * `git rebase …` WITHOUT `-x`/`--exec` — an `ORIG_HEAD` + reflog recoverable
///     history move. A rebase carrying an exec escape is EXCLUDED (code exec).
pub(crate) fn parse_reflog_reversible_other(seg: &str) -> bool {
    let Some(m) = REFLOG_OTHER_RE.captures(seg) else {
        return false;
    };
    let Some(sub) = m.get(1).map(|x| x.as_str()) else {
        return false;
    };
    let Some(full) = m.get(0) else {
        return false;
    };
    let args = first_top_level_segment(&seg[full.end()..]);
    let toks: Vec<&str> = args.split_whitespace().map(strip_matching_quotes).collect();
    match sub {
        // A DELETE only. Recognise `-d`/`-D`/`--delete` (incl. the `-r`-combined
        // remote-tracking delete `-dr`/`-Dr`). Anything else on `git branch`
        // (create, rename, set-upstream, list) is not this class.
        "branch" => toks
            .iter()
            .any(|t| matches!(*t, "-d" | "-D" | "--delete" | "-dr" | "-Dr" | "-rd" | "-rD")),
        // Every stash subcommand (incl. the bare `git stash` == push) is
        // stash-reflog recoverable and touches only local state.
        "stash" => true,
        // A switch moves between saved versions; even `--discard-changes` only
        // touches local working-tree state and runs no repo code.
        "switch" => true,
        // Plain rebase only — exclude the arbitrary-code escapes.
        "rebase" => !toks
            .iter()
            .any(|t| matches!(*t, "-x" | "--exec") || t.starts_with("--exec=")),
        _ => false,
    }
}

/// True iff ANY top-level segment of `cmd` is a clean reflog-reversible-other op.
pub(crate) fn parse_reflog_reversible_other_anywhere(cmd: &str) -> bool {
    split_top_level_segments(cmd)
        .iter()
        .any(|s| parse_reflog_reversible_other(s))
}

// ── CLEAN-SHAPE ALLOWLIST (reviewer ROOT-CAUSE fix) ──────────────
//
// The reflog reversibility of an op recovers the HISTORY it moved — it does NOT
// cover arbitrary CODE the same command line can run, nor an arbitrary FILE it
// can truncate. A BLACKLIST of dirty shapes leaked THREE times (command
// substitution `$(…)`/backticks, env/config injection + interactive editor,
// then process substitution `<(…)` — each invisible to the previous list). So
// this is a POSITIVE ALLOWLIST: a confirmed-in-repo reflog op auto-approves ONLY
// when the command matches a strict clean grammar, and ANYTHING that does not
// match falls through to normal judgement (a card), never auto-approve. A new
// metacharacter spelling is now structurally judged, not silently auto-approved.
//
// THE GRAMMAR (a SINGLE top-level segment):
//   token[0]         == "git"           (no wrapper, no env-assignment prefix,
//                                        no `VAR=… git`, no absolute path)
//   token[1]         ∈ REFLOG_SUBCOMMANDS (reset/rebase/branch/switch/stash/
//                                        restore/checkout — the class this file
//                                        + the restore parser recognise; the
//                                        actual op-is-reversible check is done by
//                                        those parsers, this pins the SHAPE)
//   every token      carries NO shell metacharacter (`$ \` ( ) < > | & ; { } \
//                     ' "`), the ONLY exception being a pure fd-dup redirect
//                     token (`2>&1`, `>&2`, `<&0`) which moves no file; a FILE
//                     redirect (`>`, `>file`, `&>f`) contains `>`/`&` and is
//                     rejected
//   no token         is a disqualifier flag: `-c`/`-C` (config/dir injection),
//                     `-i`/`--interactive` (opens the sequence editor),
//                     `-x`/`--exec`/`--exec=…` (runs a shell command per commit)
//
// This ends the whack-a-mole: `<(curl evil)` → `<(curl` carries `<`+`(` → rejected;
// `$(…)`/backticks/`|`/`;`/`>file`/`{…}` all carry a banned metachar → rejected;
// `VAR=… git …` / `git -c …` / `git rebase -i` → fail the git/subcommand/flag rules.

/// Git subcommands whose CLEAN forms are reflog/standard-recovery reversible.
const REFLOG_SUBCOMMANDS: &[&str] = &[
    "reset", "rebase", "branch", "switch", "stash", "restore", "checkout",
];

/// Shell metacharacters banned inside any token of an auto-approvable op — each
/// is a code-execution / redirection / expansion / glob surface the reflog does
/// not cover (a `~/…` tilde token expands to a path, not code, and `~`/`^` are
/// legitimate in refs like `HEAD~1`/`main^2`, so tilde/caret stay allowed). A
/// fd-dup redirect token is exempted separately, see `is_fd_dup`.
const BANNED_METACHARS: &[char] = &[
    '$', '`', '(', ')', '<', '>', '|', '&', ';', '{', '}', '\\', '\'', '"', '*', '?', '[', ']',
];

/// True iff `t` is a PURE file-descriptor duplication/close redirect (`2>&1`,
/// `>&2`, `1>&2`, `<&0`, `2>&-`) — it moves an fd, never writes a file, so it is
/// safe. A FILE redirect (`>`, `>out`, `&>out`) is NOT this and stays banned.
fn is_fd_dup(t: &str) -> bool {
    let rest = t.trim_start_matches(|c: char| c.is_ascii_digit());
    let Some(after) = rest.strip_prefix(">&").or_else(|| rest.strip_prefix("<&")) else {
        return false;
    };
    !after.is_empty() && (after == "-" || after.chars().all(|c| c.is_ascii_digit()))
}

/// True iff `cmd` matches the clean reflog-op allowlist grammar (see the section
/// comment). Applied per top-level segment; a compound is handled by the
/// per-segment decomposition in the pre-judge wrapper, so `reflog_shape_is_clean`
/// on the WHOLE compound correctly returns false (>1 segment) and each segment is
/// checked on its own.
pub(crate) fn reflog_shape_is_clean(cmd: &str) -> bool {
    let segs = split_top_level_segments(cmd);
    if segs.len() != 1 {
        return false;
    }
    let toks: Vec<&str> = segs[0].split_whitespace().collect();
    // token[0] == "git" (rejects env-assignment prefixes, wrappers, paths).
    if toks.first() != Some(&"git") {
        return false;
    }
    // token[1] is a recognised reflog-reversible subcommand (rejects `-c`/`-C`
    // global flags, which would sit here, and any unknown subcommand).
    match toks.get(1) {
        Some(sub) if REFLOG_SUBCOMMANDS.contains(sub) => {}
        _ => return false,
    }
    for t in &toks {
        // Disqualifier flags carry no metachar, so they are named explicitly.
        if matches!(*t, "-c" | "-C" | "-i" | "--interactive" | "-x" | "--exec")
            || t.starts_with("--exec=")
        {
            return false;
        }
        // A pure fd-dup redirect is the ONLY token allowed to carry `<`/`>`/`&`.
        if is_fd_dup(t) {
            continue;
        }
        if t.chars().any(|c| BANNED_METACHARS.contains(&c)) {
            return false;
        }
    }
    true
}

/// True iff `cmd` is a reflog-reversible-other op CONFIRMED to run inside a real
/// git work tree (read-only `rev-parse --is-inside-work-tree` in the op's
/// EFFECTIVE directory, cd-folded per the J-8 rule). `false` when it is not this
/// class OR the repo could not be confirmed (git missing / not a repo /
/// unresolvable dir) — an unconfirmed op is judged, never auto-approved.
pub(crate) fn reflog_other_confirmed_in_repo(cmd: &str, base: &Path) -> bool {
    if !parse_reflog_reversible_other_anywhere(cmd) {
        return false;
    }
    let Some(dir) = effective_git_cwd_for(
        cmd,
        base,
        |s| parse_reflog_reversible_other(s),
        REFLOG_OTHER_STOPS,
    ) else {
        return false;
    };
    matches!(
        run_git(&dir, &["rev-parse", "--is-inside-work-tree"], GIT_TIMEOUT)
            .as_deref()
            .map(str::trim),
        Some("true")
    )
}
