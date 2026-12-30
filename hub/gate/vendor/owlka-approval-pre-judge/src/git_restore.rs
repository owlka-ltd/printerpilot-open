//! Split out of the pre-judge monolith (pure code movement, no behaviour
//! change). See `lib.rs` for the service overview.

use std::path::Path;
use std::time::{Duration, Instant};

use once_cell::sync::Lazy;
use regex::Regex;

use super::*;

// ── Git restore/rewind computed facts (the J-8 mirror for the
//    rewind class) ───────────────────────────────────────────────────────────
//
// Live failure: a real ask (the blocking Careful card the user only found
// by opening the app) — a compound ending `cd ~/code/our internal tooling && git reset --hard 4ce28af
// && …` carded with NO repo name, NO target point, NO depth: `resolved_action` and the stakes were
// both the classifier's static JUDGE_CANDIDATE class label ("Reset this repo to an older git state —
// uncommitted edits and recent local commits can be lost"). Exactly the GC-2/GC-8
// states-the-what-never-the-target pattern, never mirrored to the rewind class. These facts are
// computed DETERMINISTICALLY with read-only git in the restore's EFFECTIVE directory; anything
// uncomputable is stated as uncertainty, never invented.
//
// TARGET NAMING (GC-8 overlap): the repo/file display is a bare quoted basename ("Project
// \"owner-claude-private tooling\"", "the file \"main.rs\"") — the concrete, readable form of the
// target. This is a readability choice by this AUTHOR, never a mechanical strip: the display scrubber
// is DELETED (CLARITY-1 — nothing that helps the customer decide may be limited), and a full path,
// when it aids clarity, is card-legal. Branch/ref names are shown verbatim once VALIDATED, matching
// the push-card precedent (`branch "fix/x"`); garbage tokens are never echoed.

/// The shape of one rewind-class git operation.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum RestoreKind {
    /// `git reset --hard [<ref>]` — moves the branch back, discarding newer
    /// commits AND unsaved tracked changes.
    ResetHard,
    /// `git checkout -f <ref>` — switches version, discarding unsaved changes
    /// (commits are kept; nothing is rewound in history).
    ForceCheckout,
    /// `git checkout [<ref>] -- <paths>` / `git checkout .` /
    /// `git restore [--source=<ref>] <paths>` — restores named files,
    /// discarding unsaved changes to them.
    PathsRestore,
}

/// One parsed rewind-class git op (facts input — NEVER a route; the bucket is
/// decided by the classifier/reversibility engine exactly as before).
#[derive(Debug, Clone)]
pub(crate) struct GitRestore {
    pub(crate) kind: RestoreKind,
    /// The VALIDATED target ref token (`4ce28af`, `HEAD~2`, `main`). `None` =
    /// the last saved point (HEAD), or — with `ref_suspect` — unreadable.
    pub(crate) target_ref: Option<String>,
    /// A target token was present but failed the ref check — its stakes state
    /// the uncertainty and the garbage token is never echoed (J-8 rule).
    pub(crate) ref_suspect: bool,
    /// Display BASENAMES of an explicit pathspec (PathsRestore only). `"."`
    /// stands for "all files under the current folder".
    pub(crate) paths: Vec<String>,
    /// A pathspec was present but could NOT be tokenized honestly (split quoted path, `$VAR`, backticks,
    /// escapes) — the stakes say so instead of displaying an invented fragment name (triple-review BLOCK).
    pub(crate) paths_suspect: bool,
    /// How many MORE rewind-class segments the same command carries — the
    /// stakes disclose them rather than silently describing only the first
    /// (the multi-push disclosure principle).
    pub(crate) extra: usize,
}

// Anchored like GIT_PUSH_RE: the rewind subcommand must LEAD its segment
// (after optional wrappers / env assignments), so a `grep "git reset --hard"`
// mention or an echo can never be parsed as a real rewind.
pub(crate) static GIT_RESTORE_RE: Lazy<Regex> = Lazy::new(|| {
    Regex::new(
        r"^\s*(?:(?:sudo|command|env|nice|nohup|time)\s+)*(?:\w+=\S+\s+)*git\s+(?:-[cC]\s+\S+\s+)*(reset|checkout|restore)\b",
    )
    .unwrap()
});

/// The git subcommand tokens at which `git -C <dir>` flag parsing stops for a
/// rewind segment (see [`apply_git_dash_c`]).
pub(crate) const GIT_RESTORE_STOPS: &[&str] = &["reset", "checkout", "restore"];

/// A token that could plausibly be a REWIND target: a valid ref name, or one
/// with git's ancestry suffixes (`HEAD~5`, `main^2`, `abc123~`). The push-side
/// [`valid_ref_token`] deliberately rejects `~`/`^`; a rewind target commonly
/// carries them, so they are stripped before the base check.
pub(crate) fn valid_rewind_ref_token(t: &str) -> bool {
    // Strip ancestry suffixes from the END: a trailing digit run counts only
    // when it is preceded by `~`/`^` (so `v1.2`'s `2` is part of the NAME and
    // stays, while `HEAD~5` / `main^2` / `abc123~` strip cleanly).
    let mut base = t;
    loop {
        let digitless = base.trim_end_matches(|c: char| c.is_ascii_digit());
        if digitless.len() < base.len() && (digitless.ends_with('~') || digitless.ends_with('^')) {
            base = &digitless[..digitless.len() - 1];
        } else if base.ends_with('~') || base.ends_with('^') {
            base = &base[..base.len() - 1];
        } else {
            break;
        }
    }
    !base.is_empty() && (base == "HEAD" || valid_ref_token(base))
}

/// Parse ONE top-level segment as a rewind-class git op. `None` = not one
/// (incl. the non-destructive forms: plain branch switch, `reset --soft`,
/// `restore --staged`-only, `checkout -b`).
pub(crate) fn parse_git_restore(seg: &str) -> Option<GitRestore> {
    let m = GIT_RESTORE_RE.captures(seg)?;
    let sub = m.get(1)?.as_str();
    let full = m.get(0)?;
    let args = first_top_level_segment(&seg[full.end()..]);
    let toks: Vec<&str> = args.split_whitespace().map(strip_matching_quotes).collect();
    match sub {
        "reset" => parse_reset_hard(&toks),
        "checkout" => parse_checkout_restore(&toks),
        "restore" => parse_restore_cmd(&toks),
        _ => None,
    }
}

/// `git reset --hard [<ref>]`. `--soft`/`--mixed`/`--keep` keep the work tree
/// (recoverable) → not this class.
pub(crate) fn parse_reset_hard(toks: &[&str]) -> Option<GitRestore> {
    if !toks.iter().any(|t| *t == "--hard") {
        return None;
    }
    // Positionals before a `--` (reset --hard takes no pathspec; git refuses).
    let mut positionals: Vec<&str> = Vec::new();
    for t in toks {
        if *t == "--" {
            break;
        }
        if t.starts_with('-') || is_bare_redirect_operator(t) || t.starts_with('#') {
            if t.starts_with('#') {
                break;
            }
            continue;
        }
        positionals.push(t);
    }
    let (target_ref, ref_suspect) = match positionals.as_slice() {
        [] => (None, false),
        [one] if valid_rewind_ref_token(one) => (Some((*one).to_string()), false),
        _ => (None, true),
    };
    Some(GitRestore {
        kind: RestoreKind::ResetHard,
        target_ref,
        ref_suspect,
        paths: Vec::new(),
        paths_suspect: false,
        extra: 0,
    })
}

/// The destructive `git checkout` forms ONLY: a pathspec restore
/// (`checkout [<ref>] -- <paths>` / `checkout .`) or a forced switch
/// (`checkout -f <ref>`). A plain branch switch refuses to lose changes and is
/// NOT this class; `-b`/`-B`/`--orphan` create branches; `-p` is interactive.
pub(crate) fn parse_checkout_restore(toks: &[&str]) -> Option<GitRestore> {
    if toks
        .iter()
        .any(|t| matches!(*t, "-b" | "-B" | "--orphan" | "-p" | "--patch"))
    {
        return None;
    }
    let force = toks.iter().any(|t| matches!(*t, "-f" | "--force"));
    if let Some(dashdash) = toks.iter().position(|t| *t == "--") {
        let (paths, paths_suspect) = collect_path_names(
            toks[dashdash + 1..]
                .iter()
                .take_while(|t| !t.starts_with('#'))
                .filter(|t| !is_bare_redirect_operator(t))
                .copied(),
        );
        if paths.is_empty() && !paths_suspect {
            return None;
        }
        let pre: Vec<&str> = toks[..dashdash]
            .iter()
            .filter(|t| !t.starts_with('-') && !is_bare_redirect_operator(t))
            .copied()
            .collect();
        let (target_ref, ref_suspect) = match pre.as_slice() {
            [] => (None, false),
            [one] if valid_rewind_ref_token(one) => (Some((*one).to_string()), false),
            _ => (None, true),
        };
        return Some(GitRestore {
            kind: RestoreKind::PathsRestore,
            target_ref,
            ref_suspect,
            paths,
            paths_suspect,
            extra: 0,
        });
    }
    let positionals: Vec<&str> = toks
        .iter()
        .take_while(|t| !t.starts_with('#'))
        .filter(|t| !t.starts_with('-') && !is_bare_redirect_operator(t))
        .copied()
        .collect();
    // `git checkout .` (or an explicit ./-relative or glob pathspec with no
    // `--`) is a pathspec restore of the matched files.
    if positionals
        .iter()
        .all(|t| *t == "." || t.starts_with("./") || t.contains('*'))
        && !positionals.is_empty()
    {
        let (paths, paths_suspect) = collect_path_names(positionals.iter().copied());
        return Some(GitRestore {
            kind: RestoreKind::PathsRestore,
            target_ref: None,
            ref_suspect: false,
            paths,
            paths_suspect,
            extra: 0,
        });
    }
    if force {
        let (target_ref, ref_suspect) = match positionals.as_slice() {
            [] => (None, false),
            [one] if valid_rewind_ref_token(one) => (Some((*one).to_string()), false),
            _ => (None, true),
        };
        return Some(GitRestore {
            kind: RestoreKind::ForceCheckout,
            target_ref,
            ref_suspect,
            paths: Vec::new(),
            paths_suspect: false,
            extra: 0,
        });
    }
    None
}

/// `git restore [--source=<ref>] [--staged] [--worktree] <paths>`. A
/// `--staged`-only restore merely unstages (the edits stay in the files —
/// recoverable) → not this class.
pub(crate) fn parse_restore_cmd(toks: &[&str]) -> Option<GitRestore> {
    let staged = toks.iter().any(|t| matches!(*t, "--staged" | "-S"));
    let worktree = toks.iter().any(|t| matches!(*t, "--worktree" | "-W"));
    if staged && !worktree {
        return None;
    }
    let mut target_ref: Option<String> = None;
    let mut ref_suspect = false;
    let mut raw_paths: Vec<&str> = Vec::new();
    let mut i = 0usize;
    while i < toks.len() {
        let t = toks[i];
        if t.starts_with('#') {
            break;
        }
        if let Some(v) = t.strip_prefix("--source=") {
            if valid_rewind_ref_token(v) {
                target_ref = Some(v.to_string());
            } else {
                ref_suspect = true;
            }
        } else if t == "--source" || t == "-s" {
            i += 1;
            match toks.get(i) {
                Some(v) if valid_rewind_ref_token(v) => target_ref = Some((*v).to_string()),
                _ => ref_suspect = true,
            }
        } else if t == "--" {
            raw_paths.extend(
                toks[i + 1..]
                    .iter()
                    .take_while(|t| !t.starts_with('#'))
                    .filter(|t| !is_bare_redirect_operator(t))
                    .copied(),
            );
            break;
        } else if !t.starts_with('-') && !is_bare_redirect_operator(t) {
            raw_paths.push(t);
        }
        i += 1;
    }
    let (paths, paths_suspect) = collect_path_names(raw_paths.into_iter());
    if paths.is_empty() && !paths_suspect {
        return None;
    }
    Some(GitRestore {
        kind: RestoreKind::PathsRestore,
        target_ref,
        ref_suspect,
        paths,
        paths_suspect,
        extra: 0,
    })
}

/// Parse a rewind op out of a possibly-COMPOUND command: the FIRST rewind-class
/// segment provides the facts; any further ones are counted so the stakes can
/// disclose them (never silently describe only the first).
pub(crate) fn parse_git_restore_anywhere(cmd: &str) -> Option<GitRestore> {
    let parsed: Vec<GitRestore> = split_top_level_segments(cmd)
        .iter()
        .filter_map(|s| parse_git_restore(s))
        .collect();
    let extra = parsed.len().saturating_sub(1);
    let mut first = parsed.into_iter().next().or_else(|| parse_git_restore(cmd))?;
    first.extra = extra;
    Some(first)
}

/// The card-safe display name of one pathspec token: its BASENAME only — the
/// grandma-prose contract (§4.19a) keeps raw file paths off the card surface,
/// and the basename is the readable form of the target.
/// `"."` / `"./"` stand for the whole current folder and are kept as `"."`.
pub(crate) fn display_path_name(tok: &str) -> String {
    let t = strip_matching_quotes(tok);
    if t == "." || t == "./" {
        return ".".to_string();
    }
    basename(t)
}

/// Convert pathspec tokens into card-safe display names, refusing to invent. Whitespace tokenization
/// SPLITS a quoted path with spaces (`"src/my file.txt"` → `"src/my` + `file.txt"`), and
/// `$VAR`/backtick/escape tokens name nothing displayable — so if ANY token still carries a
/// quote/expansion character after quote-stripping, the WHOLE list is declared suspect and no names
/// are shown (the token boundaries themselves are unreliable; a partial list would display invented
/// fragment names — triple-review BLOCK). The stakes then say "exactly which could not be read".
pub(crate) fn collect_path_names<'a, I: Iterator<Item = &'a str>>(toks: I) -> (Vec<String>, bool) {
    let mut out = Vec::new();
    for t in toks {
        if t.chars().any(|c| matches!(c, '"' | '\'' | '$' | '`' | '\\')) {
            return (Vec::new(), true);
        }
        out.push(display_path_name(t));
    }
    (out, false)
}

/// Read-only facts about the rewind TARGET (only probed when a target ref was
/// validly parsed).
#[derive(Debug, Clone)]
pub(crate) struct RestoreTargetFacts {
    /// The resolved short commit id — a concrete, card-safe anchor.
    pub(crate) short: String,
    /// The target commit's date (`YYYY-MM-DD`), when readable.
    pub(crate) date: Option<String>,
    /// The RELATIONSHIP between HEAD and the target, as `(forward, back)`: commits reachable ONLY from the
    /// target (the reset would move the project FORWARD past them) and commits reachable ONLY from HEAD
    /// (the reset leaves them behind). `(0, n)` = a true rewind of n steps; `(n, 0)` = a move FORWARD
    /// (e.g. `reset --hard origin/main` while behind); both > 0 = a switch to a DIVERGED line. `None` =
    /// could not be computed. (Triple-review BLOCK: a one-sided `target..HEAD` count called a forward move
    /// "already there".)
    pub(crate) steps: Option<(u32, u32)>,
    /// Whether the commits being rewound past remain reachable from a REMOTE
    /// branch (recoverable from the server). `None` = could not be determined.
    pub(crate) kept_on_server: Option<bool>,
}

/// The read-only probe result for one rewind op, in its EFFECTIVE directory.
#[derive(Debug, Clone)]
pub(crate) struct RestoreProbe {
    /// Display name of the repository (remote-URL repo name, falling back to
    /// the toplevel basename) — bare name, never a path.
    pub(crate) repo: String,
    /// The current branch; `None` = detached HEAD (still probeable).
    pub(crate) current_branch: Option<String>,
    /// Count of TRACKED files with unsaved changes (`git status --porcelain`
    /// minus untracked `??` lines) — what a hard reset / forced switch throws
    /// away. `None` = could not be read.
    pub(crate) tracked_dirty: Option<u32>,
    pub(crate) target: Option<RestoreTargetFacts>,
}

/// Probe read-only git state for a rewind op. `None` on not-a-repo / git missing / timeout — the
/// stakes then state the uncertainty (never fiction). Unlike [`probe_git`], a detached HEAD does NOT
/// bail: a rewind is meaningful there and the branch is simply not named. Overall wall-clock budget
/// for ONE rewind probe (up to ~8 serial git calls). Each call keeps the fast 5s [`GIT_TIMEOUT`]; this
/// bounds the pathological stacked-timeout case on the blocking gate path (triple-review latency
/// note): once the budget is spent, remaining probes return `None` and their facts degrade to honest
/// uncertainty.
pub(crate) const RESTORE_PROBE_BUDGET: Duration = Duration::from_secs(10);

/// Probe read-only git state for a rewind op in its EFFECTIVE directory.
/// `None` on not-a-repo / git missing / timeout — the stakes then state the
/// uncertainty (never fiction). Unlike [`probe_git`], a detached HEAD does not
/// bail: a rewind is meaningful there and the branch is simply not named.
pub(crate) fn probe_restore(cwd: &Path, r: &GitRestore) -> Option<RestoreProbe> {
    let deadline = Instant::now() + RESTORE_PROBE_BUDGET;
    let g = |args: &[&str]| -> Option<String> {
        if Instant::now() >= deadline {
            return None;
        }
        run_git(cwd, args, GIT_TIMEOUT)
    };
    let inside = g(&["rev-parse", "--is-inside-work-tree"])?;
    if inside.trim() != "true" {
        return None;
    }
    let repo = g(&["remote", "get-url", "origin"])
        .as_deref()
        .and_then(repo_name_from_url)
        .or_else(|| {
            g(&["rev-parse", "--show-toplevel"])
                .as_deref()
                .map(basename)
                .filter(|s| !s.is_empty())
        })
        .unwrap_or_else(|| basename(&cwd.to_string_lossy()));
    let current_branch = g(&["rev-parse", "--abbrev-ref", "HEAD"])
        .filter(|b| !b.is_empty() && b != "HEAD");
    // Tracked-file dirty count (what --hard / -f discards). Only meaningful for
    // the whole-tree kinds; a pathspec restore's stakes talk about the named
    // files instead.
    let tracked_dirty = match r.kind {
        RestoreKind::ResetHard | RestoreKind::ForceCheckout => {
            g(&["status", "--porcelain"]).map(|out| {
                out.lines()
                    .filter(|l| !l.is_empty() && !l.starts_with("??"))
                    .count() as u32
            })
        }
        RestoreKind::PathsRestore => None,
    };
    // Target facts — only when a target ref was validly parsed.
    let target = r.target_ref.as_deref().and_then(|tref| {
        let full = g(&["rev-parse", "--verify", "--quiet", &format!("{tref}^{{commit}}")])?;
        let full = full.trim().to_string();
        if full.is_empty() {
            return None;
        }
        let short = full.chars().take(7).collect::<String>();
        let date = g(&["show", "-s", "--format=%cs", &full])
            .map(|d| d.trim().to_string())
            .filter(|d| !d.is_empty());
        // The HEAD↔target RELATIONSHIP, both directions at once: a one-sided `target..HEAD` count reads 0 for
        // a FORWARD move (`reset --hard origin/main` while behind) and would call it "already there"
        // (triple-review BLOCK). Only the whole-tree rewind moves the branch; a pathspec restore keeps
        // history, so the figure is only computed where it is a real claim.
        let steps = match r.kind {
            RestoreKind::ResetHard => {
                g(&["rev-list", "--left-right", "--count", &format!("{full}...HEAD")]).and_then(
                    |out| {
                        let mut it = out.split_whitespace();
                        let fwd = it.next()?.parse::<u32>().ok()?;
                        let back = it.next()?.parse::<u32>().ok()?;
                        Some((fwd, back))
                    },
                )
            }
            _ => None,
        };
        // Are the left-behind commits recoverable from the server? Every
        // commit in <target>..HEAD is an ancestor of HEAD, so HEAD being
        // reachable from ANY remote branch vouches for all of them.
        let kept_on_server = match (r.kind, steps) {
            (RestoreKind::ResetHard, Some((_, back))) if back > 0 => {
                g(&["branch", "-r", "--contains", "HEAD"]).map(|out| !out.trim().is_empty())
            }
            _ => None,
        };
        Some(RestoreTargetFacts {
            short,
            date,
            steps,
            kept_on_server,
        })
    });
    Some(RestoreProbe {
        repo,
        current_branch,
        tracked_dirty,
        target,
    })
}

/// The computed-facts view of one rewind op for the prose builders.
pub(crate) struct RestoreStakes<'a> {
    pub(crate) restore: &'a GitRestore,
    pub(crate) probe: Option<&'a RestoreProbe>,
}

/// The plain-English resolved ACTION for a rewind op — names the repository
/// when the probe read it (bare quoted name, scrub-safe), an honest generic
/// otherwise. NEVER the classifier's class label.
pub(crate) fn restore_resolved_action(view: &RestoreStakes<'_>) -> String {
    let repo = view.probe.map(|p| p.repo.as_str());
    match (view.restore.kind, repo) {
        (RestoreKind::ResetHard, Some(r)) => {
            format!("Rewind the project \"{r}\" to an earlier saved point")
        }
        (RestoreKind::ResetHard, None) => {
            "Rewind a project folder to an earlier saved point".to_string()
        }
        (RestoreKind::ForceCheckout, Some(r)) => format!(
            "Switch the project \"{r}\" to a different version, discarding unsaved changes"
        ),
        (RestoreKind::ForceCheckout, None) => {
            "Switch a project to a different version, discarding unsaved changes".to_string()
        }
        (RestoreKind::PathsRestore, Some(r)) => {
            format!("Restore files in the project \"{r}\" to an earlier saved state")
        }
        (RestoreKind::PathsRestore, None) => {
            "Restore some project files to an earlier saved state".to_string()
        }
    }
}

/// The card-safe display of a pathspec restore's file list: quoted basenames,
/// capped at three, `.` rendered as the whole-folder phrase.
pub(crate) fn describe_restore_paths(paths: &[String], suspect: bool) -> String {
    if suspect || paths.is_empty() {
        return "some files (exactly which could not be read from this command)".to_string();
    }
    if paths.iter().any(|p| p == ".") {
        return "all files in the project folder".to_string();
    }
    let named: Vec<String> = paths.iter().take(3).map(|p| format!("\"{p}\"")).collect();
    let extra = paths.len().saturating_sub(3);
    if extra > 0 {
        format!("the files {} and {extra} more", named.join(", "))
    } else if named.len() > 1 {
        format!("the files {}", named.join(", "))
    } else {
        format!("the file {}", named[0])
    }
}

/// The concrete-stakes line for one rewind op. Every figure is COMPUTED from
/// read-only git in the op's EFFECTIVE directory; every figure that could not
/// be computed is stated as unknown, never invented (the J-8 rule). Repo/file
/// names are bare quoted basenames (§4.19a: no raw paths on the card surface).
pub(crate) fn restore_stakes_line(view: &RestoreStakes<'_>) -> String {
    let r = view.restore;
    let mut line = restore_stakes_core(view);
    if r.extra > 0 {
        line.push_str(&format!(
            " This command also contains {n} further rewind/restore step(s); the figures above cover only the first.",
            n = r.extra
        ));
    }
    line
}

pub(crate) fn restore_stakes_core(view: &RestoreStakes<'_>) -> String {
    let r = view.restore;
    let Some(probe) = view.probe else {
        return "The exact project folder this rewind targets could not be determined, so what would be lost cannot be confirmed. It needs a closer look before it runs.".to_string();
    };
    let repo = &probe.repo;
    let branch_clause = probe
        .current_branch
        .as_deref()
        .map(|b| format!(", branch \"{b}\""))
        .unwrap_or_default();
    match r.kind {
        RestoreKind::ResetHard => {
            if r.ref_suspect {
                return format!(
                    "Project \"{repo}\"{branch_clause}: rewinds this project to an earlier point, but exactly which point could not be read from this command. It needs a closer look before it runs."
                );
            }
            // The count covers TRACKED files only — a brand-new untracked file that collides with a file in the
            // target version can still be overwritten, so the zero case must not claim absolute safety
            // (triple-review round-2 finding).
            let dirty_clause = match probe.tracked_dirty {
                Some(0) => "No unsaved edits to the project's existing files were found.".to_string(),
                Some(n) => format!(
                    "It also permanently discards the {n} unsaved edit(s) to existing files currently in the project."
                ),
                None => "Whether there are unsaved edits that would be lost could not be read.".to_string(),
            };
            match (&r.target_ref, &probe.target) {
                (None, _) => format!(
                    "Project \"{repo}\"{branch_clause}: returns every file to the last saved point. {dirty_clause}"
                ),
                (Some(_), Some(t)) => {
                    let when = match &t.date {
                        Some(d) => format!("the saved point {} (from {d})", t.short),
                        None => format!("the saved point {}", t.short),
                    };
                    let recovery = |kept: Option<bool>| match kept {
                        Some(true) => "Those steps are also saved on the server, so they can be restored.",
                        Some(false) => "Some of those steps may exist only on this computer.",
                        None => "Whether they remain available elsewhere could not be confirmed.",
                    };
                    match t.steps {
                        Some((0, 0)) => format!(
                            "Project \"{repo}\"{branch_clause}: resets to {when} — that is where the project already is, so no saved steps are lost. {dirty_clause}"
                        ),
                        Some((fwd, 0)) => format!(
                            "Project \"{repo}\"{branch_clause}: moves the project FORWARD {fwd} saved step(s), up to {when}. No saved steps are lost. {dirty_clause}"
                        ),
                        Some((0, back)) => format!(
                            "Project \"{repo}\"{branch_clause}: rewinds to {when}, moving the project back {back} saved step(s). {rec} {dirty_clause}",
                            rec = recovery(t.kept_on_server)
                        ),
                        Some((_, back)) => format!(
                            "Project \"{repo}\"{branch_clause}: switches to a DIFFERENT line of work at {when}; {back} saved step(s) on the current line would be left behind. {rec} {dirty_clause}",
                            rec = recovery(t.kept_on_server)
                        ),
                        None => format!(
                            "Project \"{repo}\"{branch_clause}: resets to {when}; how many saved steps that changes could not be confirmed. {dirty_clause}"
                        ),
                    }
                }
                (Some(_), None) => format!(
                    "Project \"{repo}\"{branch_clause}: rewinds to an earlier saved point, but that point could not be confirmed in the project's history. It needs a closer look before it runs. {dirty_clause}"
                ),
            }
        }
        RestoreKind::ForceCheckout => {
            let dest = match (&r.target_ref, r.ref_suspect) {
                (Some(t), _) => format!("\"{t}\""),
                (None, true) => "a version that could not be read from this command".to_string(),
                (None, false) => "another version".to_string(),
            };
            // TRACKED files only — see the matching note on the reset arm.
            let dirty_clause = match probe.tracked_dirty {
                Some(0) => "No unsaved edits to the project's existing files were found.".to_string(),
                Some(n) => format!("The {n} unsaved edit(s) to existing files currently in the project would be permanently discarded."),
                None => "Whether unsaved edits would be lost could not be read.".to_string(),
            };
            format!(
                "Project \"{repo}\"{branch_clause}: force-switches to {dest}. Saved history is kept. {dirty_clause}"
            )
        }
        RestoreKind::PathsRestore => {
            let files = describe_restore_paths(&r.paths, r.paths_suspect);
            let source = match (&r.target_ref, &probe.target, r.ref_suspect) {
                (Some(_), Some(t), _) => match &t.date {
                    Some(d) => format!("their state at the saved point {} (from {d})", t.short),
                    None => format!("their state at the saved point {}", t.short),
                },
                (Some(_), None, _) => "an earlier saved state that could not be confirmed in the project's history".to_string(),
                (None, _, true) => "an earlier state that could not be read from this command".to_string(),
                (None, _, false) => "their last saved state".to_string(),
            };
            format!(
                "Project \"{repo}\": restores {files} to {source}, permanently discarding any unsaved changes to them. Other files and the project's saved history are untouched."
            )
        }
    }
}
