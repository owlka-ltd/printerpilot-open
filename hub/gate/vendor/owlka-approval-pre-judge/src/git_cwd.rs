//! Split out of the pre-judge monolith (pure code movement, no behaviour
//! change). See `lib.rs` for the service overview.

use std::path::Path;

use once_cell::sync::Lazy;
use regex::Regex;

use super::*;

// ── Effective working directory of the git command (J-8) ─────────────────────

/// What a chain segment does to the working directory.
pub(crate) enum CdEffect {
    /// Not a directory-changing segment.
    None,
    /// A simple, confidently-parsed `cd <dir>` → the new directory.
    Chdir(std::path::PathBuf),
    /// A directory change we cannot track (`pushd`/`popd`, `cd -`, `cd "$(…)"`,
    /// flags/tokens we do not model). The effective dir is UNKNOWN from here on.
    Unknown,
}

/// Classify one top-level segment's effect on the working directory, resolving
/// a simple `cd` target against `cur`.
pub(crate) fn cd_effect(seg: &str, cur: &Path) -> CdEffect {
    let s = seg.trim();
    let mut toks = s.split_whitespace();
    let Some(first) = toks.next() else {
        return CdEffect::None;
    };
    // Forms that CAN change (or hide a change of) the working directory in ways this parser does not
    // model. Treating them as `None` would confidently resolve the WRONG directory — `(cd X && git push)`
    // probed ctx.cwd, the exact J-8 fiction class (triple-review finding). `source`/`.` can chdir the
    // shell from inside the sourced script, so they are Unknown too: honest uncertainty beats invented
    // certainty.
    if first.starts_with('(') || first.starts_with('{') {
        return CdEffect::Unknown;
    }
    match first {
        "pushd" | "popd" | "eval" | "source" | "." => CdEffect::Unknown,
        "builtin" | "command" => match toks.next() {
            Some("cd") | Some("pushd") | Some("popd") => CdEffect::Unknown,
            _ => CdEffect::None,
        },
        "cd" => {
            let mut target: Option<&str> = None;
            for t in toks {
                // POSIX cd flags are directory-neutral; anything after the one
                // path token means we no longer understand the command.
                if matches!(t, "-P" | "-L" | "-e" | "-@") {
                    continue;
                }
                if target.is_some() {
                    return CdEffect::Unknown;
                }
                target = Some(t);
            }
            let Some(tok) = target else {
                // Bare `cd` → $HOME.
                return match home_dir() {
                    Some(h) => CdEffect::Chdir(h),
                    None => CdEffect::Unknown,
                };
            };
            let tok = strip_matching_quotes(tok);
            if tok == "-" || has_path_metachar(tok) {
                return CdEffect::Unknown;
            }
            match join_path(cur, tok) {
                Some(p) => CdEffect::Chdir(p),
                None => CdEffect::Unknown,
            }
        }
        _ => CdEffect::None,
    }
}

/// True when a path token carries shell machinery we refuse to interpret
/// (expansion, substitution, globbing) — the effective dir is then UNKNOWN.
pub(crate) fn has_path_metachar(tok: &str) -> bool {
    tok.bytes()
        .any(|b| b"$`\\*?[]{}<>|&;!()' \"".contains(&b))
}

/// Strip ONE pair of matching outer quotes (`'…'` / `"…"`).
pub(crate) fn strip_matching_quotes(tok: &str) -> &str {
    let b = tok.as_bytes();
    if b.len() >= 2 && (b[0] == b'\'' || b[0] == b'"') && b[b.len() - 1] == b[0] {
        &tok[1..tok.len() - 1]
    } else {
        tok
    }
}

/// `~`-expand and resolve `tok` against `cur`. `None` when it cannot be done
/// confidently (`~user` form, no $HOME).
pub(crate) fn join_path(cur: &Path, tok: &str) -> Option<std::path::PathBuf> {
    if tok == "~" {
        return home_dir();
    }
    if let Some(rest) = tok.strip_prefix("~/") {
        return home_dir().map(|h| h.join(rest));
    }
    if tok.starts_with('~') {
        return None; // ~user — not modelled
    }
    let p = Path::new(tok);
    Some(if p.is_absolute() {
        p.to_path_buf()
    } else {
        cur.join(p)
    })
}

pub(crate) fn home_dir() -> Option<std::path::PathBuf> {
    std::env::var_os("HOME").map(std::path::PathBuf::from)
}

/// The directory the (first) `git push` in `cmd` actually RUNS in: `base`
/// (= the PreToolUse event cwd via the hook's `resolve_action_cwd`)
/// folded through any simple `cd <dir>` segments BEFORE the push segment, then
/// through any `git -C <dir>` flags on the push segment itself.
///
/// Returns `None` when the directory cannot be determined CONFIDENTLY
/// (pushd/popd, `cd "$(…)"`, `--git-dir`, …). The caller then leaves the probe
/// `None` and the stakes say precisely that — probing the WRONG directory
/// produced confidently-false card facts (the J-8 audit's worst class).
pub(crate) fn effective_git_cwd(cmd: &str, base: &Path) -> Option<std::path::PathBuf> {
    effective_git_cwd_for(cmd, base, |s| GIT_PUSH_RE.is_match(s), &["push"])
}

/// Effective working directory of the FIRST segment matching `is_target`,
/// tracking `cd` effects across the preceding segments (the J-8 rule,
/// generalised so the rewind class shares it). `stops` are the git subcommand
/// tokens at which `git -C <dir>` flag parsing ends.
pub(crate) fn effective_git_cwd_for(
    cmd: &str,
    base: &Path,
    is_target: impl Fn(&str) -> bool,
    stops: &[&str],
) -> Option<std::path::PathBuf> {
    let segments = split_top_level_segments(cmd);
    let idx = segments.iter().position(|s| is_target(s))?;
    let mut cur = base.to_path_buf();
    for seg in &segments[..idx] {
        match cd_effect(seg, &cur) {
            CdEffect::Chdir(next) => cur = next,
            CdEffect::Unknown => return None,
            CdEffect::None => {}
        }
    }
    apply_git_dash_c(&cur, &segments[idx], stops)
}

/// Apply the `git -C <dir>` flags (cumulative, per git semantics) of the target
/// segment to `cur`. `None` on `--git-dir`/`--work-tree` (a different repo we
/// do not model) or an uninterpretable `-C` value. `stops` names the git
/// subcommand token(s) at which flag parsing ends (`push` for the push probe,
/// `reset`/`checkout`/`restore` for the rewind probe).
pub(crate) fn apply_git_dash_c(cur: &Path, seg: &str, stops: &[&str]) -> Option<std::path::PathBuf> {
    let mut cur = cur.to_path_buf();
    let mut toks = seg.split_whitespace();
    while let Some(t) = toks.next() {
        if stops.contains(&t) {
            break;
        }
        if t == "-C" {
            let d = strip_matching_quotes(toks.next()?);
            if has_path_metachar(d) {
                return None;
            }
            cur = join_path(&cur, d)?;
        } else if t == "-c" {
            toks.next(); // skip the config value
        } else if t.starts_with("--git-dir") || t.starts_with("--work-tree") {
            return None;
        }
    }
    Some(cur)
}

/// How many top-level segments of `cmd` are real `git … push` invocations. A
/// compound can push MORE THAN ONE repo; the stakes must say so instead of
/// silently describing only the first.
pub(crate) fn count_push_segments(cmd: &str) -> usize {
    split_top_level_segments(cmd)
        .iter()
        .filter(|s| GIT_PUSH_RE.is_match(s))
        .count()
}

// ── Local-only git detection (J-8: a local commit must NEVER read as a push) ──

/// Leading command of a segment that is a NON-DESTRUCTIVE local git operation (records or inspects
/// state on this Mac — no network, and nothing thrown away). Network subcommands
/// (push/pull/fetch/clone/remote/ls-remote/ submodule) are deliberately NOT here — and neither are
/// DESTRUCTIVE local ops (checkout/restore/stash/branch/tag/reflog/worktree/switch): describing `git
/// checkout -- .` (discards uncommitted edits) as "save a checkpoint" would be fiction in the
/// reassuring direction (triple-review). Those fall through to the classifier's own prose.
pub(crate) static GIT_LOCAL_OP_RE: Lazy<Regex> = Lazy::new(|| {
    Regex::new(
        r"^git\s+(?:-[cC]\s+\S+\s+)*(?:add|commit|status|diff|log|show|rev-parse|describe|blame|shortlog)\b",
    )
    .unwrap()
});

/// A read-only/trivial companion segment (`cd`, `echo`, …) that cannot send
/// anything anywhere.
pub(crate) static LOCAL_TRIVIAL_RE: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r"^(?:(?:cd|echo|printf|true|pwd|ls|cat|head|tail|wc|grep|rg|sort|uniq)\b|:(?:\s|$))")
        .unwrap()
});

/// Words that veto the local-only claim. Crude on purpose: the local-only
/// stakes line makes a POSITIVE "nothing is sent" claim, so any hint of a
/// network op withdraws it (the safe direction — the stakes fall back to the
/// generic line). Applied to the QUOTE-STRIPPED command: a commit message that
/// merely MENTIONS "push" must not withdraw the honest local-only stake (that
/// was the audit's card 5), while real network tokens are never quoted away
/// by accident because the allowlist below only admits git/echo/… leads.
pub(crate) static NETWORK_VETO_RE: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r"push|pull|fetch|clone|ls-remote|remote|submodule|curl|wget|ssh|scp|rsync|nc\s")
        .unwrap()
});

/// `s` with the CONTENT of every quoted span removed (escape-aware). Quote
/// marks become spaces; unquoted text passes through. Used so keyword vetoes
/// look only at text the shell would actually parse as command structure.
pub(crate) fn strip_quoted_spans(s: &str) -> String {
    let bytes = s.as_bytes();
    let mut out = String::with_capacity(s.len());
    let mut in_single = false;
    let mut in_double = false;
    let mut i = 0;
    while i < bytes.len() {
        match bytes[i] {
            b'\\' if !in_single => {
                i += 1; // an escaped byte is data, not structure
                out.push(' ');
            }
            b'\'' if !in_double => {
                in_single = !in_single;
                out.push(' ');
            }
            b'"' if !in_single => {
                in_double = !in_double;
                out.push(' ');
            }
            b if !in_single && !in_double => out.push(b as char),
            _ => {}
        }
        i += 1;
    }
    out
}

/// True when EVERY top-level segment of `cmd` is a non-destructive local git op
/// or a trivial companion, with no command substitution and no network-ish
/// token in the UNQUOTED text. Such a command provably sends nothing off this
/// Mac.
pub(crate) fn is_local_only_git(cmd: &str) -> bool {
    if has_command_substitution(cmd) || NETWORK_VETO_RE.is_match(&strip_quoted_spans(cmd)) {
        return false;
    }
    let segments = split_top_level_segments(cmd);
    if segments.is_empty() {
        return false;
    }
    let mut saw_git = false;
    for seg in &segments {
        let s = seg.trim();
        if GIT_LOCAL_OP_RE.is_match(s) {
            saw_git = true;
        } else if !LOCAL_TRIVIAL_RE.is_match(s) {
            return false;
        }
    }
    saw_git
}
