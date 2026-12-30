//! Split out of the pre-judge monolith (pure code movement, no behaviour
//! change). See `lib.rs` for the service overview.

use once_cell::sync::Lazy;
use regex::Regex;

use owlka_approval_contract::ActionContext;

// ── Scary-hint (advisory only — GATE-1: NEVER routes) ────────────────────────

pub(crate) static SCARY_HINTS: Lazy<Vec<(Regex, &'static str)>> = Lazy::new(|| {
    vec![
        (
            Regex::new(r"\bgit\s+(?:-[cC]\s+\S+\s+)*push\b[^\n]*(?:--force-with-lease|--force\b|(?:^|\s)-f\b)").unwrap(),
            "force-overwrites a branch on the server",
        ),
        (
            Regex::new(r"\brm\s+(?:[^\n]*\s)?-[A-Za-z]*r[A-Za-z]*f|\brm\s+(?:[^\n]*\s)?-[A-Za-z]*f[A-Za-z]*r").unwrap(),
            "recursively force-deletes files",
        ),
        (
            Regex::new(r"\bgit\s+reset\s+(?:[^\n]*\s)?--hard\b").unwrap(),
            "discards local changes or commits",
        ),
        (
            Regex::new(r"\bgit\s+clean\s+(?:[^\n]*\s)?-[A-Za-z]*f").unwrap(),
            "deletes files git is not tracking",
        ),
        (
            Regex::new(r"(?:^|\s)(?:sudo|doas)\s").unwrap(),
            "runs with administrator privileges",
        ),
        (
            Regex::new(r"\bdd\s+[^\n]*\bof=").unwrap(),
            "writes raw data over a device or file",
        ),
        (
            Regex::new(r"(?:\bcurl\b|\bwget\b)[^\n]*\|\s*(?:sudo\s+)?(?:sh|bash|zsh|python3?|ruby|perl|node)\b").unwrap(),
            DOWNLOAD_AND_RUN_HINT,
        ),
        (
            Regex::new(r"\bchmod\s+(?:[^\n]*\s)?-R\b|\bchown\s+(?:[^\n]*\s)?-R\b").unwrap(),
            "changes permissions or ownership across many files",
        ),
    ]
});

/// Return a short, plain-English advisory hint when the command LOOKS scary.
/// GATE-1: this is purely descriptive context carried on [`ComputedFacts`]; it
/// is computed independently of the bucket and never changes routing.
///
/// The caller passes the QUOTE-/HEREDOC-SANITIZED command (J-2 fix): a scary
/// phrase inside quoted DATA must never raise a danger signal. A genuinely
/// executed dangerous token is unquoted (or preserved by the sanitizer's
/// exec-context carve-out for `bash -c '…'` / `ssh host '…'` operands) and
/// still hints.
pub(crate) fn scary_hint(sanitized_cmd: &str) -> Option<String> {
    SCARY_HINTS
        .iter()
        .find(|(re, hint)| {
            re.is_match(sanitized_cmd)
                // The download-and-run row's regex is a CANDIDATE: it also matches `curl … | python3 -c '<script>'`,
                // where the inline script runs and the download is only its DATA (PIPESTDIN-1). Claim "runs code
                // downloaded from the internet" only when the interpreter's program really is stdin.
                && (*hint != DOWNLOAD_AND_RUN_HINT
                    || owlka_classifier::patterns::plain_pipe_to_shell_on_sanitized(sanitized_cmd)
                        .is_some())
        })
        .map(|(_, hint)| (*hint).to_string())
}

const DOWNLOAD_AND_RUN_HINT: &str = "runs code downloaded from the internet";

// ── Bash command extraction ──────────────────────────────────────────────────

pub(crate) fn bash_command(ctx: &ActionContext) -> Option<&str> {
    if ctx.tool != "Bash" {
        return None;
    }
    ctx.command
        .as_deref()
        .or_else(|| ctx.tool_input.get("command").and_then(|v| v.as_str()))
        .map(str::trim)
        .filter(|c| !c.is_empty())
}

// ── Compound decomposition (for the all-segments-safe → auto-approve shortcut) ─

/// True iff `cmd` contains an UNQUOTED command substitution — `$(…)` or a
/// backtick. Such a command is NOT eligible for the compound all-safe shortcut: a
/// substitution can hide a separator the naive splitter would mis-cut, so we leave
/// it to the base verdict (the safe direction — it judges/cards rather than
/// wrongly auto-approving). Quote-aware: a `$(`/backtick inside single quotes is
/// literal text. (Mirrors the conservative metachar guard in
/// `parse_reversible_merge`, but scoped to substitution only — plain `;`/`|`/`&&`
/// chains ARE the case we want to decompose.)
pub(crate) fn has_command_substitution(cmd: &str) -> bool {
    let bytes = cmd.as_bytes();
    let mut single = false;
    let mut double = false;
    let mut i = 0;
    while i < bytes.len() {
        match bytes[i] {
            b'\'' if !double => single = !single,
            b'"' if !single => double = !double,
            b'`' if !single => return true,
            b'$' if !single && i + 1 < bytes.len() && bytes[i + 1] == b'(' => return true,
            _ => {}
        }
        i += 1;
    }
    false
}

/// Byte indices of every TOP-LEVEL shell separator (`;`, `|`, newline, lone `&`)
/// in `s` — QUOTE-AWARE (a separator inside `'…'` / `"…"` is literal data),
/// ESCAPE-AWARE (a backslash-escaped byte never toggles quote state or cuts;
/// without this, an escaped quote inside a commit message flipped the state and
/// the splitter mis-cut the rest of the command, J-8) and FD-DUP-AWARE
/// (`>&`/`&>` stays part of a redirect). SHARED CORE of
/// [`split_top_level_segments`] and [`first_top_level_segment`] so the two can
/// never disagree about where the same command cuts. Every separator is a
/// single ASCII byte, so slicing at these indices is always UTF-8-safe.
pub(crate) fn top_level_cut_indices(s: &str) -> Vec<usize> {
    let bytes = s.as_bytes();
    let mut cuts = Vec::new();
    let mut in_single = false;
    let mut in_double = false;
    let mut i = 0;
    while i < bytes.len() {
        match bytes[i] {
            b'\\' if !in_single => i += 1, // escaped byte: plain data
            b'\'' if !in_double => in_single = !in_single,
            b'"' if !in_single => in_double = !in_double,
            b'|' | b';' | b'\n' if !in_single && !in_double => cuts.push(i),
            b'&' if !in_single && !in_double => {
                // fd-dup: `>&` (prev `>`) or `&>` (next `>`) is part of a redirect.
                let prev = if i > 0 { bytes[i - 1] } else { b' ' };
                let next = if i + 1 < bytes.len() { bytes[i + 1] } else { b' ' };
                if prev != b'>' && next != b'>' {
                    cuts.push(i);
                }
            }
            _ => {}
        }
        i += 1;
    }
    cuts
}

/// Split a command into its TOP-LEVEL shell segments on the control operators
/// `|`, `;`, `&`, newline (so `&&` / `||` split the same as `&` / `|`). Empty
/// segments are dropped, and each returned segment is trimmed and
/// separator-free at the top level — so pre-judging a segment never re-enters
/// the compound path. Segments are SLICES of the original string (no byte→char
/// re-encoding, so non-ASCII text survives verbatim — the old rebuild mangled
/// UTF-8 paths and made `cd /…/café && git push` resolve a nonexistent dir).
/// Ported from the classifier's `split_shell_segments`, now DIVERGED: this
/// copy is escape-aware; the classifier's is not (tracked follow-on).
pub(crate) fn split_top_level_segments(cmd: &str) -> Vec<String> {
    let mut segments: Vec<String> = Vec::new();
    let mut start = 0usize;
    for cut in top_level_cut_indices(cmd) {
        let seg = cmd[start..cut].trim();
        if !seg.is_empty() {
            segments.push(seg.to_string());
        }
        start = cut + 1;
    }
    if start <= cmd.len() {
        let seg = cmd[start..].trim();
        if !seg.is_empty() {
            segments.push(seg.to_string());
        }
    }
    segments
}
