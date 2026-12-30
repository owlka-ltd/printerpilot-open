//! T4-specific pattern tables.
//!
//! Reuses `tier3::patterns::T4_PATTERNS` and `BANNED_ASK_TERMS` (single
//! source of truth for the classifier and reviewer pipelines). Adds the
//! deadlock-hash volatile-key set and the T4 banned-jargon extras that
//! the Python source layers on top of the shared list.

use once_cell::sync::Lazy;
use regex::Regex;
use std::collections::HashSet;

use owlka_classifier::patterns::BANNED_ASK_TERMS;

/// Keys that should be stripped before hashing tool_input for the
/// deadlock counter. A retried command (the whole point of the counter)
/// must hash the same even if the agent regenerates a timestamp /
/// nonce / temp path each retry.
///
/// Ports `_VOLATILE_KEYS` verbatim. Both snake_case and camelCase reduce
/// to the same alphanumeric-only token via `normalise_key`, so each
/// concept appears once.
pub static VOLATILE_KEYS: Lazy<HashSet<&'static str>> = Lazy::new(|| {
    [
        "timestamp",
        "timestampms",
        "timestampns",
        "ts",
        "time",
        "timens",
        "timems",
        "now",
        "date",
        "createdat",
        "updatedat",
        "modifiedat",
        "nonce",
        "uuid",
        "requestid",
        "sessionid",
        "traceid",
        "spanid",
        "tmpdir",
        "tempdir",
        "tmpfile",
        "tempfile",
        "tmp",
        "temp",
        "cwd",
        "pwd",
    ]
    .into_iter()
    .collect()
});

/// Lower-case + strip non-alphanumerics. `request_id`, `requestId`,
/// `request-id`, `REQUEST_ID` all collapse to `"requestid"`.
///
/// Without this, camelCase tool_input from the SDK slips past the
/// volatile filter and the deadlock counter never increments — the
/// escalation path becomes dead code.
pub fn normalise_key(k: &str) -> String {
    let lower = k.to_lowercase();
    lower.chars().filter(|c| c.is_ascii_alphanumeric()).collect()
}

/// T4-specific banned-jargon extras layered on top of `BANNED_ASK_TERMS`.
/// These are the patterns the Python source's `_BANNED_ASK_TERMS`
/// appended after the shared tier3 list (`# T4-specific additions`).
pub const T4_EXTRA_BANNED_TERMS: &[&str] = &[
    r"reflog",
    r"upstream",
    r"rebase",
    r"force[- ]?push",
    r"force[- ]?pushed",
    r"\bpgid\b",
    r"\bstdin\b",
    r"\bstdout\b",
    r"\bstderr\b",
    r"\bfd\b",
    r"TOCTOU",
    r"idempotent",
    r"idempotency",
    r"\bTTY\b",
    r"entrypoint",
    r"sentinel(?:s)?",
    r"\bBLOB\b",
    r"\bWAL\b",
    r"\bplist\b",
];

/// Combined T3 + T4 banned alternation, with word-boundary look-around
/// emulated by the find_banned_terms helper. The pattern itself has no
/// look-around (Rust regex doesn't support it); the caller post-filters
/// for boundary safety.
pub static T4_BANNED_ASK_INNER: Lazy<Regex> = Lazy::new(|| {
    let combined: Vec<&str> = BANNED_ASK_TERMS
        .iter()
        .copied()
        .chain(T4_EXTRA_BANNED_TERMS.iter().copied())
        .collect();
    let alternation = combined.join("|");
    Regex::new(&format!(r"(?:{alternation})")).unwrap()
});

