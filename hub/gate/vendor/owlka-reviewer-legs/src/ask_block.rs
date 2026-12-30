//! T4 ASK-block formatter, validator, and safe-exit helper.
//!
//! Same contract as `tier3::ask_block` plus the T4-specific tweaks:
//!   - Accepts 4 OR 5 lines. The optional 5th `Reviewers:` line is appended on the unanimous-APPROVE
//!     card so the user sees which legs said yes.
//!   - Combined T3+T4 banned-jargon enforcement (see
//!     `patterns::T4_BANNED_ASK_INNER`).
//!   - Broken-hook log lines tagged `t4_*` and routed through `redact`
//!     before write so API keys never land on disk.
//!
//! Every AskTim exit in `reviewer::review` MUST route through `safe_ask`
//! so any malformed block is substituted with the canonical fail-safe.

use std::fs;
use std::path::PathBuf;
use std::time::{SystemTime, UNIX_EPOCH};

use regex::Regex;

use crate::patterns::T4_BANNED_ASK_INNER;

/// The four mandatory labels, in canonical order.
pub const REQUIRED_ASK_LABELS: [&str; 4] = ["What:", "Why:", "Breaks:", "Decide:"];

/// Optional fifth label, used only on the unanimous-APPROVE card.
pub const OPTIONAL_FIFTH_LABEL: &str = "Reviewers:";

/// Build the canonical 4-line block.
pub fn format_ask_block(what: &str, why: &str, breaks: &str, decide: &str) -> String {
    format!("What: {what}\nWhy: {why}\nBreaks: {breaks}\nDecide: {decide}")
}

/// Strict validator. Accepts 4 lines (mandatory labels), OR 5 lines if
/// the 5th is the optional `Reviewers:` footer. No extras, no
/// duplicates, no out-of-order labels, no labels appearing mid-line.
pub fn validate_ask_block(text: &str) -> bool {
    let lines: Vec<&str> = text
        .lines()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .collect();
    let nlabels = REQUIRED_ASK_LABELS.len();
    if lines.len() != nlabels && lines.len() != nlabels + 1 {
        return false;
    }
    for (line, expected) in lines.iter().zip(REQUIRED_ASK_LABELS.iter()) {
        if !line.starts_with(expected) {
            return false;
        }
        if line[expected.len()..].trim().is_empty() {
            return false;
        }
    }
    if lines.len() == nlabels + 1 {
        let footer = lines[nlabels];
        if !footer.starts_with(OPTIONAL_FIFTH_LABEL) {
            return false;
        }
        if footer[OPTIONAL_FIFTH_LABEL.len()..].trim().is_empty() {
            return false;
        }
    }
    true
}

/// Find banned terms in `text` after stripping fenced/indented code.
/// Returns hits in first-appearance order, deduplicated.
///
/// Mirrors Python `_ask_block_has_banned_terms`. The Python source uses
/// `(?<![A-Za-z0-9_])...(?![A-Za-z0-9_])` look-around; Rust `regex` has
/// no look-around, so we run the inner alternation and re-check both
/// boundaries manually.
pub fn find_banned_terms(text: &str) -> Vec<String> {
    let fenced_re = Regex::new(r"(?s)```.*?```").unwrap();
    let stripped_fenced = fenced_re.replace_all(text, " ");
    let indented_re = Regex::new(r"(?m)^(?: {4,}|\t).*$").unwrap();
    let stripped = indented_re.replace_all(stripped_fenced.as_ref(), " ");

    let mut out: Vec<String> = Vec::new();
    for m in T4_BANNED_ASK_INNER.find_iter(stripped.as_ref()) {
        let s = stripped.as_ref();
        let start = m.start();
        let end = m.end();
        let prev_ok = match s[..start].chars().last() {
            Some(c) => !c.is_ascii_alphanumeric() && c != '_',
            None => true,
        };
        let next_ok = match s[end..].chars().next() {
            Some(c) => !c.is_ascii_alphanumeric() && c != '_',
            None => true,
        };
        if !(prev_ok && next_ok) {
            continue;
        }
        let hit = m.as_str().to_string();
        if !out.contains(&hit) {
            out.push(hit);
        }
    }
    out
}

/// The structured CEO-card fields a T4 ASK block maps onto (D-P4,
/// CARD-CEO-COMMUNICATION-SPEC §3.5). The reviewer's `What/Why/Breaks/Decide`
/// block is excellent CEO copy but was shipped as ONE opaque
/// `permissionDecisionReason` string, so the iOS card could not render the
/// labelled shape it expects. These fields let the producer populate the SAME
/// `AskContext` rows a Gate-1 card uses, so a T4 card renders identically:
///   What  → headline
///   Why   → work_context
///   Breaks→ why_gated
///   Decide→ split into if_approved / if_denied (the "Yes = … / No = …" halves)
///   Reviewers: footer → reviewers_summary (for the `reviewers[]` wire field)
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct AskBlockFields {
    pub headline: String,
    pub work_context: String,
    pub why_gated: String,
    pub if_approved: String,
    pub if_denied: String,
    /// The optional 5th `Reviewers:` line, verbatim (without the label). Empty
    /// when the block had only the 4 mandatory lines.
    pub reviewers_summary: String,
}

/// Split a validated 4-or-5-line ASK block into the structured CEO-card fields
/// (D-P4). Returns `None` if the block does not validate — the caller then keeps
/// the opaque-string path / fail-safe rather than shipping a half-parsed card.
///
/// The `Decide:` line is "Yes = <approve outcome>. No = <decline outcome>"; we
/// split it on the " No =" / " No:" boundary into the two button outcomes. If
/// the split fails (a Decide line not in that shape), both outcomes fall back to
/// the whole Decide text so the card still says something honest.
pub fn split_ask_block(text: &str) -> Option<AskBlockFields> {
    if !validate_ask_block(text) {
        return None;
    }
    let lines: Vec<&str> = text
        .lines()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .collect();
    // lines[0..4] are What/Why/Breaks/Decide in order (validate_ask_block proved
    // each starts with its label and has non-empty content). Strip the label.
    let strip = |line: &str, label: &str| line[label.len()..].trim().to_string();
    let what = strip(lines[0], REQUIRED_ASK_LABELS[0]);
    let why = strip(lines[1], REQUIRED_ASK_LABELS[1]);
    let breaks = strip(lines[2], REQUIRED_ASK_LABELS[2]);
    let decide = strip(lines[3], REQUIRED_ASK_LABELS[3]);
    let reviewers_summary = if lines.len() == REQUIRED_ASK_LABELS.len() + 1 {
        strip(lines[REQUIRED_ASK_LABELS.len()], OPTIONAL_FIFTH_LABEL)
    } else {
        String::new()
    };

    let (if_approved, if_denied) = split_decide(&decide);

    Some(AskBlockFields {
        headline: what,
        work_context: why,
        why_gated: breaks,
        if_approved,
        if_denied,
        reviewers_summary,
    })
}

/// Split a "Yes = …. No = …" Decide line into (approve_outcome, decline_outcome).
/// Tolerant of "Yes:"/"No:" and missing leading "Yes". Falls back to the whole
/// text on both sides if no "No" boundary is found.
fn split_decide(decide: &str) -> (String, String) {
    // Find the " No =" / " No:" boundary (case-insensitive on the word "No"). BYTE-LENGTH-PRESERVING
    // lowercase (sibling of the emoji crash). `to_lowercase()` is Unicode-aware and can CHANGE byte
    // length — `ẞ` (U+1E9E, 3 bytes) lowercases to `ß` (2 bytes) — so an index found in the lowered
    // string and then applied to `decide` below could land mid-char and panic. Every marker searched for
    // is ASCII, so ASCII-lowercasing is both sufficient and offset-stable.
    let lower = decide.to_ascii_lowercase();
    let no_at = [" no =", " no:", " no ="]
        .iter()
        .filter_map(|m| lower.find(m))
        .min();
    if let Some(idx) = no_at {
        let yes_part = decide[..idx].trim();
        let no_part = decide[idx..].trim();
        let yes = strip_choice_prefix(yes_part, "yes");
        let no = strip_choice_prefix(no_part, "no");
        let yes = if yes.is_empty() { decide.to_string() } else { yes };
        let no = if no.is_empty() { decide.to_string() } else { no };
        return (yes, no);
    }
    (decide.to_string(), decide.to_string())
}

/// Strip a leading "Yes ="/"Yes:"/"No ="/"No:" (case-insensitive) from a choice
/// half, returning the outcome text. Returns "" if nothing remains.
fn strip_choice_prefix(s: &str, word: &str) -> String {
    let t = s.trim();
    let low = t.to_lowercase();
    for sep in ["=", ":"] {
        let pat = format!("{word} {sep}");
        if low.starts_with(&pat) {
            return t[pat.len()..].trim().to_string();
        }
        let pat_nospace = format!("{word}{sep}");
        if low.starts_with(&pat_nospace) {
            return t[pat_nospace.len()..].trim().to_string();
        }
    }
    // No recognised prefix — return the whole half (already past the boundary).
    if low.starts_with(word) {
        return t[word.len()..].trim_start_matches([' ', '=', ':']).trim().to_string();
    }
    t.to_string()
}

/// The canonical fail-safe block. Ports `_FAIL_SAFE_ASK_BLOCK` verbatim
/// from the Python source (with the "three safety reviewers" wording
/// that matches T4's triple-reviewer surface).
pub fn fail_safe_ask_block() -> String {
    format_ask_block(
        "Owlka's three safety reviewers came back with something unreadable for this command.",
        "A bug in the reviewer pipeline produced a broken message instead of the usual plain-English block, so the check on this command did not finish.",
        "Yes runs the command without a real safety check on it. No drops it; safer until the reviewer is back.",
        "Yes = run without a fresh review. No = skip until the reviewer is back.",
    )
}

/// Redact secret values before they hit disk. Delegates to the ONE shared redactor
/// (`owlka_vocab::redact`). The pattern that used to live here, `sk-[A-Za-z0-9]{20,}`, could not match
/// a real Anthropic key (`sk-ant-…` breaks the character class three characters in) — security audit,
/// finding 6.
pub fn redact(text: &str) -> String {
    owlka_vocab::redact::redact_secrets(text)
}

/// Append a panic line to the broken-hook log. Best-effort: swallows
/// errors so a logging failure never breaks the fail-safe path. Lines
/// are tagged `t4_*` so a single tail can distinguish T3 from T4.
pub fn log_broken_hook(context: &str, raw: &str) {
    let Some(home) = std::env::var_os("HOME") else {
        return;
    };
    let mut log_path = PathBuf::from(home);
    log_path.push(".claude");
    log_path.push("owlka-hooks-broken.log");
    // TEST FENCE. Measured that day: 167,585 of the 167,679 lines in the live log were this function,
    // called from THIS crate's own unit tests with `context = "test_ctx"`, straight into the real
    // `$HOME`. The only two real records — the gate panic — sat at lines 10728-10729 under 157,000 lines
    // of noise, on the very day someone needed them. The fix explicitly NAMED this function as a victim
    // and did not guard it.
    if owlka_vocab::live_append_blocked(&log_path) {
        return;
    }
    if let Some(parent) = log_path.parent() {
        let _ = fs::create_dir_all(parent);
    }

    // Redact BEFORE slicing — a long URL could place the secret past the
    // 2000-char boundary, and slicing first would let it survive.
    let redacted = redact(raw);
    let truncated: String = redacted.chars().take(2000).collect();
    let ts = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0);
    let line = serde_json::json!({
        "ts": ts,
        "context": format!("t4_{context}"),
        "raw": truncated,
    })
    .to_string();
    // 0600 + the shared redactor again over the whole line (the `context`
    // label is caller-supplied text too).
    let _ = owlka_vocab::redact::append_redacted_line(&log_path, &line);
}

/// Centralised AskTim exit. Validates the 4-or-5-line shape and the
/// banned-term contract. If either fails, logs the raw text under
/// `context` and returns the fail-safe block.
pub fn safe_ask(text: &str, context: &str) -> String {
    // Truncate BEFORE validation so we validate exactly what the user sees.
    let truncated: String = text.chars().take(600).collect();
    if !validate_ask_block(&truncated) {
        log_broken_hook(&format!("invalid_block_{context}"), &truncated);
        return fail_safe_ask_block();
    }
    let banned = find_banned_terms(&truncated);
    if !banned.is_empty() {
        log_broken_hook(
            &format!("banned_terms_{context}"),
            &format!("terms={}", banned.join(",")),
        );
        return fail_safe_ask_block();
    }
    truncated
}

