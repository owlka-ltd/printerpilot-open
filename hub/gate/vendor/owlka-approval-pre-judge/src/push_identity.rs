//! DEDUP-1 ACTION-IDENTITY resolution.
//!
//! LIVE FAILURE this exists for: one retried `git push --force-with-lease`
//! minted THREE cards (asks 4b38ff…/54e6adf…/f896b51…, 12:44/12:46/12:47 UTC)
//! because each retry wore a DIFFERENT shell wrapper:
//!   1. `cd "<wt>" && npx vitest run 2>&1 | grep "Tests" && git push --force-with-lease 2>&1 | tail -1`
//!   2. `cd "<wt>" && for i in $(seq 1 40); do OUT=$(git push --force-with-lease 2>&1); …; sleep 30; done`
//!   3. `cd "<wt>" && git push --force-with-lease 2>&1 | tail -1`
//! The textual `norm_key` normalization (benign-prefix strip + display-plumbing
//! strip) can NEVER collapse a test-suite prefix or a retry LOOP onto the bare
//! push — the identity has to come from the RESOLVED ACTION + TARGET, not the
//! command bytes. This module computes exactly that: "a force-push of branch B
//! to remote R", resolved with the same read-only git probes the pre-judge
//! stakes use.
//!
//! SAFETY MODEL (this key also drives the approval-honour path, so it must
//! never launder an approval onto a materially different command):
//!   * The identity is computed ONLY when the push target is POSITIVELY
//!     resolved: every `git … push` occurrence in the command agrees on
//!     (kind, remote, branch); the refspec parses cleanly; the remote is a
//!     configured NAME (never a literal URL); the effective directory is
//!     confidently tracked (the J-8 cd-chain rules); and the branch + remote
//!     URL probe succeeds.
//!   * The RESIDUE GUARD: everything in the command that is NOT the push
//!     itself must be free of every OTHER risky class this pipeline knows
//!     (catastrophe-card commands, pipe-to-shell, rm/rewind shapes, scary
//!     hints, dangerous command families). A wrapper that also does something
//!     risky gets NO action identity — it falls back to the strict textual
//!     norm key, which can only ever mint an extra card (annoying), never
//!     merge two different actions (dangerous).
//!   * Fail direction everywhere: `None`. A missed collapse re-cards; a wrong
//!     collapse could approve the wrong thing. Every doubt returns `None`.

use std::path::{Path, PathBuf};

use once_cell::sync::Lazy;
use regex::Regex;

use owlka_classifier::patterns::sanitize_for_pattern_match;

use super::*;

/// Liberal `git … push` finder for IDENTITY purposes only. Deliberately NOT
/// anchored to a segment start (unlike the routing parser `GIT_PUSH_RE`): a
/// retry loop hides the push inside `$( … )` / `do …`, and identity must still
/// see it. Quoted mentions are neutralised upstream by matching on the
/// SANITIZED command, so `echo "git push"` never matches.
static PUSH_ANYWHERE_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"\bgit\s+(?:-[cC]\s+\S+\s+)*push\b").unwrap());

/// The shape of ONE detected push, for identity agreement.
#[derive(Debug, Clone, PartialEq, Eq)]
struct PushShape {
    /// "force" / "plain" / "delete" — the action KIND (a delete outranks force
    /// for identity purposes; plain vs force are DIFFERENT actions).
    kind: &'static str,
    /// The remote NAME the push targets (`origin` when unnamed).
    remote: String,
    /// The explicit LOCAL SOURCE ref of the refspec, when one was named
    /// (`src` of `src:dst`, or a bare `feat` → `feat`). `None` = current
    /// branch. Folded into the identity so `main:prod` and `evil:prod` never
    /// share a key (BLOCK #3 — the discarded-SRC laundering).
    src: Option<String>,
    /// The explicit DESTINATION branch, when one was named. `None` = current
    /// branch.
    branch: Option<String>,
}

/// Cut an argument tail at the first STRUCTURAL shell boundary — `;`, `|`,
/// `(`, `)`, backtick, newline, `<`, or a lone `&` (the fd-dup `>&` / `&>`
/// stays, so `2>&1` survives as one token). Everything after the boundary
/// belongs to a different command / construct and must not donate tokens.
fn cut_at_structural(tail: &str) -> &str {
    let bytes = tail.as_bytes();
    let mut i = 0;
    while i < bytes.len() {
        match bytes[i] {
            b';' | b'|' | b'(' | b')' | b'`' | b'\n' | b'<' => return &tail[..i],
            b'&' => {
                let prev = if i > 0 { bytes[i - 1] } else { b' ' };
                let next = if i + 1 < bytes.len() { bytes[i + 1] } else { b' ' };
                if prev != b'>' && next != b'>' {
                    return &tail[..i];
                }
            }
            _ => {}
        }
        i += 1;
    }
    tail
}

/// Parse one detected push's argument tail into its identity shape. `None` on
/// ANY ambiguity (suspect refspec, URL/path target) — doubt never gets an
/// identity.
fn parse_push_shape(tail: &str) -> Option<PushShape> {
    let args = cut_at_structural(tail);
    let mirror_prune = args
        .split_whitespace()
        .map(strip_matching_quotes)
        .any(|t| t == "--mirror" || t == "--prune");
    let force = FORCE_FLAG_RE.is_match(args) || push_has_plus_force(args) || mirror_prune;
    let delete = push_is_delete(args);
    // BLOCK #3: the refspec SRC is IDENTITY (`main:prod` != `evil:prod`). Fold
    // it in — `parse_push_refspec` already refuses (suspect) an unparseable or
    // multi-refspec tail, so a doubtful refspec never reaches the honour path.
    let (src, branch, suspect) = parse_push_refspec(args);
    if suspect {
        return None;
    }
    let (remote_arg, targets_url) = parse_push_remote(args);
    if targets_url {
        return None;
    }
    Some(PushShape {
        kind: if delete {
            "delete"
        } else if force {
            "force"
        } else {
            "plain"
        },
        remote: remote_arg.unwrap_or_else(|| "origin".to_string()),
        src,
        branch,
    })
}

/// Parse the ONE agreed push shape across EVERY `git … push` occurrence in a
/// single top-level segment (a segment can carry the push inside `$( … )`, and
/// a pathological one could carry two). `None` if any occurrence is ambiguous
/// OR two occurrences disagree — the segment then yields no identity.
fn parse_segment_push_shape(seg_sanitized: &str) -> Option<PushShape> {
    let mut shape: Option<PushShape> = None;
    for m in PUSH_ANYWHERE_RE.find_iter(seg_sanitized) {
        let s = parse_push_shape(&seg_sanitized[m.end()..])?;
        match shape.as_ref() {
            None => shape = Some(s),
            Some(prev) if *prev != s => return None,
            Some(_) => {}
        }
    }
    shape
}

// ── BENIGN ALLOWLIST (BLOCK #4 — flip from a risky-class denylist) ────────────
//
// A denylist can only refuse the risky classes it ENUMERATES; the reviewer
// walked straight through it (npx, brew/pip install, launchctl, crontab,
// osascript, `security find-generic-password`, `ssh host 'cmd'`, `gh pr merge`,
// a quiet `git branch -D`, and the exfil `curl -d @$HOME/.ssh/id_rsa …` / `scp`
// forms). The cure is the OPPOSITE default: a command position may ride
// alongside a push ONLY if it is one of a TINY set of provably-harmless
// scaffolding commands. Anything else — including anything we have never heard
// of — is doubt, and doubt takes the strict textual fallback (an extra card,
// never a merged approval). This is the fail-safe direction the module exists
// to hold.

/// The ONLY command heads allowed at a command position beside a push: shell
/// control scaffolding, pure output/inspection readers, and no-ops. Note what
/// is DELIBERATELY ABSENT: `env`/`export`/`set` (env-var repointing), every
/// network verb, every interpreter, every installer, `git` itself as a
/// non-push subcommand (a quiet `git branch -D` beside a push must re-card).
const BENIGN_COMMAND_HEADS: &[&str] = &[
    // shell control keywords (loop / conditional / block scaffolding)
    "for", "while", "until", "do", "done", "if", "then", "else", "elif", "fi",
    "case", "esac", "in", "select", "function", "break", "continue", "return",
    // no-ops / trivial
    ":", "true", "false", "exit",
    // pure printers
    "echo", "printf",
    // directory / path inspection (read-only)
    "cd", "pwd", "basename", "dirname", "realpath",
    // waits / counters (the retry loop's `sleep 30` + `$(seq 1 40)`)
    "sleep", "seq", "test", "[", "[[", "read",
    // pure output filters / inspection (read-only, no write/exec). DELIBERATELY EXCLUDED (arg-write hole
    // — an earlier change re-review): `sort` (`-o FILE`, trailing output positional) and `uniq` (second positional)
    // WRITE an arbitrary file via an ARGUMENT, not a `>` redirect, so `contains_write_redirect` never
    // sees it — the reviewer laundered a silent write to `~/.ssh/authorized_keys` onto a force-push
    // approval. They are rarely load-bearing scaffolding around a push; dropping them is the simplest
    // safe fix. Every filter that REMAINS writes ONLY via a `>` redirect (caught up front) and has no
    // output-file argument form: `cat`, `head`, `tail`, `wc`, `cut`, `tr`, `rev`, `grep`/`egrep`/`fgrep`.
    "cat", "head", "tail", "wc", "cut", "tr", "rev", "grep",
    "egrep", "fgrep", "date", "hostname",
];

/// Barewords that VETO benignity anywhere they appear as a token — network /
/// exfil / interpreter / repoint verbs the allowlist would otherwise never see
/// inside a substitution or an argument. Belt to the allowlist's braces
/// (BLOCK #4: the `curl`/`scp`/`ssh host 'cmd'` exfil forms + interpreters).
const HARD_VETO_TOKENS: &[&str] = &[
    "curl", "wget", "scp", "rsync", "sftp", "nc", "ncat", "netcat", "telnet",
    "ftp", "ssh", "socat", "sh", "bash", "zsh", "dash", "ksh", "fish",
    "python", "python2", "python3", "perl", "ruby", "node", "osascript",
    "env", "export", "eval", "source", "launchctl", "crontab", "at", "security",
    "defaults", "sudo", "doas", "npm", "npx", "pnpm", "yarn", "brew", "pip",
    "pip3", "gem", "cargo", "make", "docker", "kubectl", "tee", "dd", "mkfifo",
];

/// True when `text` is provably-benign scaffolding: every command position (top
/// level AND inside every `$( … )` / backtick substitution) opens with a head
/// in [`BENIGN_COMMAND_HEADS`], no [`HARD_VETO_TOKENS`] bareword appears, and
/// there is no filesystem-write redirect. `depth` bounds substitution recursion.
/// Fail-safe: any doubt (an unknown head, a repoint token, a nested exec) → false.
fn text_is_benign_scaffolding(text: &str, depth: u8) -> bool {
    if depth == 0 {
        return false; // too deeply nested to reason about — doubt.
    }
    // Hard-veto bareword scan (quote-/substitution-agnostic: these strings are
    // dangerous wherever they land as a token).
    for raw in text.split(|c: char| c.is_whitespace() || matches!(c, '(' | ')' | '`' | ';' | '|' | '&')) {
        let tok = strip_matching_quotes(raw.trim_start_matches(|c: char| c == '$' || c == '{'));
        if HARD_VETO_TOKENS.contains(&tok) {
            return false;
        }
    }
    // A filesystem-write redirect beside a push is never scaffolding we vouch
    // for (`> $HOME/leak`). A read redirect (`<`) or the stderr-merge `2>&1`
    // are fine. Any other `>` → doubt.
    if contains_write_redirect(text) {
        return false;
    }
    // Every top-level command position must open benign.
    for seg in split_top_level_segments(text) {
        if !segment_head_is_benign(&seg) {
            return false;
        }
    }
    // Every substitution body must ALSO be benign scaffolding (recursively).
    for body in substitution_bodies(text) {
        if !text_is_benign_scaffolding(&body, depth - 1) {
            return false;
        }
    }
    true
}

/// True when a top-level segment's COMMAND HEAD (after stripping leading
/// `NAME=value` assignment tokens and shell keywords) is in the benign set. An
/// empty segment is trivially benign. An assignment whose VALUE embeds a
/// substitution is fine — the substitution body is checked separately by the
/// recursion in [`text_is_benign_scaffolding`].
fn segment_head_is_benign(seg: &str) -> bool {
    let mut toks = seg.split_whitespace().peekable();
    while let Some(&t) = toks.peek() {
        let bare = strip_matching_quotes(t);
        // Skip a leading `NAME=value` assignment (a scaffolding var like
        // `RC=$?` / `OUT=…`). A dangerous git-env assignment is vetoed earlier
        // by `has_dangerous_git_env`; a HARD_VETO value is caught by the
        // bareword scan; a substitution value by the recursion.
        if is_assignment_token(bare) {
            toks.next();
            continue;
        }
        // Skip redirect noise so `2>&1` / `2>/dev/null` / `> f` never read as a
        // command head. A BARE operator (`>`, `2>`, …) also consumes its target.
        if is_bare_redirect_operator(bare) {
            toks.next();
            toks.next(); // the redirect target
            continue;
        }
        if bare.contains('>') || bare.contains('<') {
            toks.next(); // a glued redirect (`2>&1`, `>out`)
            continue;
        }
        break;
    }
    let Some(head) = toks.next() else {
        return true; // nothing but assignments / redirects / empty → benign
    };
    let head = strip_matching_quotes(head)
        .trim_start_matches(|c: char| c == '{' || c == '(');
    if head.is_empty() {
        return true;
    }
    BENIGN_COMMAND_HEADS.contains(&head)
}

/// A `NAME=value` assignment token (bareword LHS). Used to skip scaffolding
/// assignments when finding a segment's command head.
fn is_assignment_token(tok: &str) -> bool {
    let Some(eq) = tok.find('=') else { return false };
    if eq == 0 {
        return false;
    }
    let lhs = &tok[..eq];
    lhs.chars().next().map(|c| c.is_ascii_alphabetic() || c == '_').unwrap_or(false)
        && lhs.chars().all(|c| c.is_ascii_alphanumeric() || c == '_')
}

/// True when `text` contains a filesystem-write redirect (`>` / `>>` / `>|` /
/// `&>`) to a REAL path — i.e. not an fd-dup (`2>&1`) and not a `/dev/null`
/// (or `/dev/stdout` / `/dev/stderr`) sink. Quote-naive on purpose (fail-safe:
/// a `>` inside quoted data only over-refuses, taking the textual fallback).
/// Is `word` a FILE DESCRIPTOR reference rather than a filename, in the sense
/// bash gives the word after `>&`?
///
/// Only three forms are: `N` (duplicate fd N), `N-` (move fd N) and `-` (close).
/// Everything else — including the empty word produced by the spaced `>& file`
/// form — names a file that gets created and truncated.
fn is_descriptor_word(word: &str) -> bool {
    if word == "-" {
        return true;
    }
    let digits = word.strip_suffix('-').unwrap_or(word);
    !digits.is_empty() && digits.chars().all(|c| c.is_ascii_digit())
}

pub(crate) fn contains_write_redirect(text: &str) -> bool {
    let bytes = text.as_bytes();
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'>' {
            // `>&` IS ONLY A DESCRIPTOR DUPLICATION WHEN THE WORD AFTER IT IS A DESCRIPTOR. This used to treat
            // every `>&` as a dup. In bash and zsh `>&word` and `1>&word` with a NON-numeric word redirect to a
            // FILE, creating and truncating it — `>&word` is simply another spelling of `&>word`. Measured on
            // this Mac: `rm -rf builddir >&precious.txt` left `precious.txt` at 0 bytes.
            //
            // While every `>` was banned upstream this mistake was unreachable.
            // It is load-bearing now, and getting it wrong would let
            // `cat notes.txt >&/tmp/copy` resolve as a plain `read:` while the
            // bytes land in `/tmp/copy` — a read approval spending as an
            // exfiltration, the exact hazard this module removed `sed`/`awk`
            // for. Only `>&N`, `>&N-` and `>&-` are duplications.
            if bytes.get(i + 1) == Some(&b'&') {
                let mut j = i + 2;
                let start = j;
                // The word ends at whitespace OR at any shell metacharacter —
                // `$(git push 2>&1)` must read the word as `1`, not as `1)`.
                while j < bytes.len()
                    && !bytes[j].is_ascii_whitespace()
                    && !matches!(
                        bytes[j],
                        b')' | b'(' | b';' | b'|' | b'&' | b'<' | b'>' | b'`' | b'"' | b'\''
                    )
                {
                    j += 1;
                }
                let word = &text[start..j];
                if is_descriptor_word(word) {
                    i += 1;
                    continue;
                }
                // Anything else — a filename, or an empty word from the spaced
                // `>& file` form — opens a real file.
                return true;
            }
            // The redirect target: skip `>`/`|` and whitespace, read the run.
            let mut j = i + 1;
            while j < bytes.len() && (bytes[j] == b'>' || bytes[j] == b'|' || bytes[j] == b' ' || bytes[j] == b'\t') {
                j += 1;
            }
            let start = j;
            while j < bytes.len() && !bytes[j].is_ascii_whitespace() {
                j += 1;
            }
            let target = &text[start..j];
            let t = target.trim_matches(|c| c == '"' || c == '\'');
            // A /dev/null-class sink is a harmless discard, not an exfil write.
            let is_devnull = t == "/dev/null" || t == "/dev/stdout" || t == "/dev/stderr";
            if !is_devnull {
                return true;
            }
        }
        i += 1;
    }
    false
}

/// The bodies of every top-level `$( … )` and `` `…` `` command substitution in
/// `text` (non-nested extraction is sufficient — the recursion re-descends).
fn substitution_bodies(text: &str) -> Vec<String> {
    let mut out = Vec::new();
    let bytes = text.as_bytes();
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'$' && bytes.get(i + 1) == Some(&b'(') {
            // Balanced `$( … )`.
            let mut depth = 1;
            let mut j = i + 2;
            let start = j;
            while j < bytes.len() && depth > 0 {
                match bytes[j] {
                    b'(' => depth += 1,
                    b')' => depth -= 1,
                    _ => {}
                }
                if depth == 0 {
                    break;
                }
                j += 1;
            }
            out.push(text[start..j.min(bytes.len())].to_string());
            i = j + 1;
            continue;
        }
        if bytes[i] == b'`' {
            let start = i + 1;
            let mut j = start;
            while j < bytes.len() && bytes[j] != b'`' {
                j += 1;
            }
            out.push(text[start..j.min(bytes.len())].to_string());
            i = j + 1;
            continue;
        }
        i += 1;
    }
    out
}

// ── Repo-repoint env-var veto (BLOCK #2) ─────────────────────────────────────

/// git env vars that REPOINT which repository/worktree a `git push` operates on.
/// Any assignment of one of these makes the pushed repo NOT the one the cwd
/// probe would resolve — so `GIT_DIR="<B>/.git" git push -f` could ride repo A's
/// approval. Their presence (as an assignment) vetoes identity outright.
const REPOINT_ENV_ASSIGNMENTS: &[&str] = &[
    "GIT_DIR=", "GIT_WORK_TREE=", "GIT_OBJECT_DIRECTORY=", "GIT_INDEX_FILE=",
    "GIT_COMMON_DIR=", "GIT_NAMESPACE=", "GIT_ALTERNATE_OBJECT_DIRECTORIES=",
    "GIT_CEILING_DIRECTORIES=", "GIT_DISCOVERY_ACROSS_FILESYSTEM=",
];

/// True when the command assigns a repo-repointing git env var anywhere. These
/// literal `NAME=` strings never appear benignly, so a substring test is exact
/// enough and catches the substitution-value spelling
/// (`GIT_DIR="$(…)" git push`) too.
pub(crate) fn has_dangerous_git_env(command: &str) -> bool {
    REPOINT_ENV_ASSIGNMENTS.iter().any(|v| command.contains(v))
}

/// True when a push-carrying segment places a generic `NAME=value` env-var
/// PREFIX immediately ahead of a STANDALONE `git` word (`FOO=bar git push`).
/// Broad by design (BLOCK #2, reviewer: "fail toward a fresh card"): any env
/// prefix on the git invocation vetoes the collapse. The retry loop's
/// `OUT=$(git push …)` has NO standalone `git` token (git is glued inside the
/// substitution), so it is untouched.
fn segment_has_env_prefix_before_git(seg: &str) -> bool {
    let toks: Vec<&str> = seg.split_whitespace().collect();
    let Some(gi) = toks.iter().position(|t| strip_matching_quotes(t) == "git") else {
        return false; // no standalone git word → the env-prefix shape can't apply
    };
    const WRAPPERS: &[&str] = &["sudo", "command", "nice", "nohup", "time", "builtin",
        "do", "then", "else", "exec"];
    toks[..gi].iter().any(|t| {
        let bare = strip_matching_quotes(t);
        is_assignment_token(bare) && !WRAPPERS.contains(&bare)
    })
}

/// Canonicalise a git remote URL for IDENTITY: strip userinfo (an
/// `https://user@host/…` and `https://host/…` remote are the same repo — and
/// credentials must never feed a hash input), the scheme, a trailing `.git`
/// and trailing slashes, and lowercase the HOST only. scp-form
/// (`git@github.com:owner/repo.git`) canonicalises to the same
/// `github.com/owner/repo` as the https form.
fn canonical_remote_url(url: &str) -> Option<String> {
    let u = url.trim();
    if u.is_empty() {
        return None;
    }
    // Scheme form: scheme://[user[:pass]@]host/path
    let rest = match u.split_once("://") {
        Some((_scheme, rest)) => rest,
        None => u,
    };
    // Strip userinfo only when the '@' comes BEFORE the first '/'.
    let rest = match rest.split_once('@') {
        Some((user, after)) if !user.contains('/') => after,
        _ => rest,
    };
    // scp-form separator (git@host:owner/repo → host/owner/repo); a
    // digits-leading tail is a PORT, kept as-is.
    let rest = if let Some((host, path)) = rest.split_once(':') {
        if path.chars().next().map(|c| c.is_ascii_digit()) == Some(true) {
            format!("{host}:{path}")
        } else {
            format!("{host}/{path}")
        }
    } else {
        rest.to_string()
    };
    let rest = rest.trim_end_matches('/').trim_end_matches(".git");
    let (host, path) = rest.split_once('/').unwrap_or((rest, ""));
    let canon = if path.is_empty() {
        host.to_lowercase()
    } else {
        format!("{}/{}", host.to_lowercase(), path)
    };
    if canon.is_empty() {
        None
    } else {
        Some(canon)
    }
}

/// Resolve the ACTION IDENTITY of the push(es) in `command`, run from `cwd`:
/// a canonical `"push:<kind>:<remote-repo>:<src>-><dst>"` string when — and only
/// when — the target is positively resolved and nothing else risky rides in
/// the same command. `None` otherwise (the caller falls back to the strict
/// textual norm key). This key ALSO drives `claim_approval`'s 300s
/// normalized-approval honour, so EVERY doubt returns `None`: a missed collapse
/// only re-cards, but a wrong collapse would let a DIFFERENT action ride an
/// earlier approval.
pub fn resolved_push_identity(command: &str, cwd: &Path) -> Option<String> {
    // BLOCK #2 belt: any repo-repointing git env assignment → no identity.
    if has_dangerous_git_env(command) {
        return None;
    }
    // BLOCK #4 belt: a filesystem-write redirect to a real path (`> $HOME/leak`)
    // rides INSIDE a push's own argument tail (`cut_at_structural` does not stop
    // at `>`), so the per-segment scaffolding check never sees it — reject any
    // real-path write redirect anywhere in the command up front. `/dev/null`
    // sinks and fd-dups (`2>&1`) are allowed by `contains_write_redirect`.
    if contains_write_redirect(command) {
        return None;
    }
    let sanitized_all = sanitize_for_pattern_match(command);
    if !PUSH_ANYWHERE_RE.is_match(&sanitized_all) {
        return None;
    }

    // Walk the ORIGINAL command's top-level segments (dirs need real paths),
    // folding the cwd through `cd` segments. For EVERY push-carrying segment
    // resolve its OWN effective dir + shape and require ALL of them to agree
    // (BLOCK #1 — `cd A && git push; cd B && git push` must NOT collapse to A);
    // every NON-push segment (and each push segment's non-push leftover) must be
    // provably-benign scaffolding (BLOCK #4).
    let segments = split_top_level_segments(command);
    let mut cur: PathBuf = cwd.to_path_buf();
    let mut shape: Option<PushShape> = None;
    let mut dir0: Option<PathBuf> = None;
    let mut push_segments = 0usize;

    for seg in &segments {
        // Fold a directory change first (it applies to LATER segments). A `cd`
        // segment is benign scaffolding; an untrackable change → no identity.
        match cd_effect(seg, &cur) {
            CdEffect::Chdir(next) => {
                cur = next;
                // A pure `cd` segment carries nothing else to vet.
                continue;
            }
            CdEffect::Unknown => return None,
            CdEffect::None => {}
        }

        let seg_sanitized = sanitize_for_pattern_match(seg);
        if PUSH_ANYWHERE_RE.is_match(&seg_sanitized) {
            // BLOCK #2: an env-var prefix on the git invocation vetoes.
            if segment_has_env_prefix_before_git(seg) {
                return None;
            }
            // The agreed shape across every push occurrence in THIS segment.
            let seg_shape = parse_segment_push_shape(&seg_sanitized)?;
            match shape.as_ref() {
                None => shape = Some(seg_shape.clone()),
                Some(prev) if *prev != seg_shape => return None,
                Some(_) => {}
            }
            // BLOCK #1: THIS segment's own effective dir (cd-folded to here +
            // its own `git -C`), required equal across all push segments.
            let dir = apply_git_dash_c(&cur, seg, &["push"])?;
            match dir0.as_ref() {
                None => dir0 = Some(dir),
                Some(d) if *d != dir => return None,
                Some(_) => {}
            }
            // BLOCK #4: the push segment's non-push leftover must be benign too
            // (blank the push spans, then vet the scaffolding around it).
            let leftover = blank_push_spans(&seg_sanitized);
            if !text_is_benign_scaffolding(&leftover, 3) {
                return None;
            }
            push_segments += 1;
        } else {
            // BLOCK #4: a non-push segment must be provably-benign scaffolding.
            if !text_is_benign_scaffolding(&seg_sanitized, 3) {
                return None;
            }
        }
    }

    if push_segments == 0 {
        return None;
    }
    let shape = shape?;
    let dir = dir0?;

    // Repo identity: the configured remote's URL (the true target — two
    // worktrees of one clone share it; a fork does not).
    let url = run_git(&dir, &["remote", "get-url", &shape.remote], GIT_TIMEOUT)?;
    let repo = canonical_remote_url(&url)?;

    // src / dst: explicit refspec refs, else the CURRENT branch (a bare
    // `git push --force-with-lease` pushes current→current). A detached HEAD is
    // unknowable → no identity.
    let current = || -> Option<String> {
        let b = run_git(&dir, &["rev-parse", "--abbrev-ref", "HEAD"], GIT_TIMEOUT)?;
        if b.is_empty() || b == "HEAD" {
            None
        } else {
            Some(b)
        }
    };
    let dst = match shape.branch.clone() {
        Some(b) => b,
        None => current()?,
    };
    // BLOCK #3: fold the SRC. An empty explicit src (the `:dst` delete refspec)
    // is the empty string; a missing src on a non-delete push is the current
    // branch.
    let src = match shape.src.clone() {
        Some(s) => s,
        None => {
            if shape.kind == "delete" {
                String::new()
            } else {
                current()?
            }
        }
    };
    Some(format!("push:{}:{}:{}->{}", shape.kind, repo, src, dst))
}

/// Blank every `git … push` span in a (sanitized) segment so the remaining
/// scaffolding can be vetted on its own.
fn blank_push_spans(seg_sanitized: &str) -> String {
    let mut out = seg_sanitized.to_string();
    for m in PUSH_ANYWHERE_RE.find_iter(seg_sanitized).collect::<Vec<_>>() {
        let end = m.end() + cut_at_structural(&seg_sanitized[m.end()..]).len();
        // Replace [m.start(), end) with spaces (byte-length preserved).
        let blanked: String = (0..end - m.start()).map(|_| ' ').collect();
        out.replace_range(m.start()..end, &blanked);
    }
    out
}

