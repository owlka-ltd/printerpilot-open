//! The ONE secret redactor for every product log Owlka writes on a customer's
//! machine, plus the private (0600) append that goes with it.
//!
//! WHY THIS EXISTS (security audit, finding 6). The gate hook wrote raw commands into
//! `~/.claude/owlka_decisions.jsonl` (mode 0644), and the only redactor in the tree —
//! `owlka-reviewer-legs::ask_block::redact` — matched `sk-[A-Za-z0-9]{20,}`, which cannot match a real
//! Anthropic key: `sk-ant-…` has a `-` three characters in, so the character class stops after `ant`.
//! Measured on the owner's Mac: 18 credential-shaped lines in the decisions log and 1,838
//! Anthropic-key-shaped lines in `owlka-hooks-broken.log`. The same code runs on every customer Mac.
//!
//! SCOPE — what this is, and what it is NOT. This redacts secret VALUES (key
//! material, tokens, passwords) in LOGS. It is not the retired display scrubber:
//! it never touches card content, and it never strips names, paths, hosts,
//! branches or repos (the approval spec "NO DISPLAY SCRUBBER", clause 3, keeps
//! "CREDENTIAL redaction of genuinely-secret VALUES … in logs" explicitly).
//!
//! THREAT MODEL. Accidents: a customer or an agent pasting a key into a command
//! that the gate then records. It recognises the shapes real credentials have;
//! it does not claim to catch a secret deliberately disguised to evade it.
//!
//! Every replacement keeps the recognisable prefix (`sk-ant-[REDACTED]`) so a
//! reader can still tell WHAT kind of credential was there, and is drawn only
//! from characters that are legal inside a JSON string, so redacting an
//! already-serialised JSONL line can never make it unparseable.

use std::sync::OnceLock;

use regex::{Captures, Regex};

/// The text a secret value is replaced with.
pub const REDACTED: &str = "[REDACTED]";

/// One redaction rule. Group 1 (when present) is a prefix that is KEPT; group 2
/// is the secret value that is replaced. A rule with no group 2 replaces the
/// whole match.
struct Rule {
    re: Regex,
    /// When true the secret must contain at least one ASCII digit to count. Used
    /// for the shape rules whose prefix alone is not distinctive enough
    /// (`sk-`, labels like `token=`), so `sk-learn-is-a-python-library` or
    /// `password=correcthorsebattery` in prose is not mangled… except the
    /// password family, which is redacted regardless (see `rules`).
    needs_digit: bool,
}

fn rules() -> &'static [Rule] {
    static RULES: OnceLock<Vec<Rule>> = OnceLock::new();
    RULES.get_or_init(|| {
        let r = |pat: &str, needs_digit: bool| Rule {
            re: Regex::new(pat).expect("redaction pattern compiles"),
            needs_digit,
        };
        vec![
            // PEM private-key blocks, whole. Runs first so the base64 body is
            // not half-redacted by a later rule.
            r(
                r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----",
                false,
            ),
            // Anthropic (`sk-ant-api03-…`, `sk-ant-oat01-…`). The audit's
            // headline miss: the old class `[A-Za-z0-9]` stopped at the dash.
            r(r"\b(sk-ant-)([A-Za-z0-9_\-]{20,})", false),
            // OpenAI and every other `sk-` family (`sk-proj-…`, `sk-svcacct-…`,
            // plain `sk-…`). Dashes and underscores ARE part of the value.
            r(r"\b(sk-)([A-Za-z0-9_\-]{20,})", true),
            // GitHub: classic `ghp_/gho_/ghu_/ghs_/ghr_` and fine-grained PATs.
            r(r"\b(gh[pousr]_)([A-Za-z0-9]{30,})", false),
            r(r"\b(github_pat_)([A-Za-z0-9_]{30,})", false),
            // Slack bot/user/app/refresh tokens.
            r(r"\b(xox[abposr]-)([A-Za-z0-9\-]{10,})", false),
            // Google: OAuth access tokens, refresh tokens, client secrets, API keys.
            r(r"\b(ya29\.)([A-Za-z0-9_\-\.]{20,})", false),
            r(r"\b(1//)([0-9A-Za-z_\-]{20,})", false),
            r(r"\b(GOCSPX-)([A-Za-z0-9_\-]{20,})", false),
            r(r"\b(AIza)([A-Za-z0-9_\-]{20,})", false),
            // AWS access key id.
            r(r"\b(AKIA)([0-9A-Z]{16})\b", false),
            // PrinterPilot hub tokens: `"pp_" + secrets.token_urlsafe(32)`.
            r(r"\b(pp_)([A-Za-z0-9_\-]{40,})", false),
            // Owlka session keys.
            r(r"\b(osk_)([A-Za-z0-9_\-]{20,})", false),
            // `Authorization: Bearer <tok>` / `Basic <b64>`, and a bare `Bearer <tok>`.
            r(r"(?i)\b((?:bearer|basic)\s+)([A-Za-z0-9._\-+/=]{16,})", false),
            // A literal after the macOS keychain's password flags
            // (`security unlock-keychain -p <pw>`, `add-generic-password -w <pw>`).
            r(
                r#"(\bsecurity\s+(?:unlock-keychain|add-generic-password|add-internet-password)\b[^\n|;&]*?\s-[pw]\s+)("[^"]*"|'[^']*'|[^\s"'\\-][^\s"'\\]*)"#,
                false,
            ),
            // Password-family labels: redacted whatever their shape.
            r(
                r#"(?i)\b((?:password|passwd|pwd|client[_\-]?secret)\\?["']?\s*[:=]\s*\\?["']?)([^\s"'\\,;&}]{6,})"#,
                false,
            ),
            // Key/token labels (`api_key=…`, `"x-api-key": "…"`, `access_token=…`,
            // a URL's `?key=…`). Needs a digit so ordinary prose survives.
            r(
                r#"(?i)\b((?:api[_\-]?key|x-goog-api-key|x-api-key|authorization|key|access[_\-]?token|refresh[_\-]?token|auth[_\-]?token|secret|token)\\?["']?\s*[:=]\s*\\?["']?)([A-Za-z0-9._\-+/=]{12,})"#,
                true,
            ),
        ]
    })
}

/// Replace every recognised secret value in `text`. Idempotent: the output of
/// `redact_secrets` is a fixed point (`[REDACTED]` matches no rule's value
/// class), which is what lets the upgrade pass re-run over a file safely.
pub fn redact_secrets(text: &str) -> String {
    let mut out = text.to_string();
    for rule in rules() {
        if !rule.re.is_match(&out) {
            continue;
        }
        out = rule
            .re
            .replace_all(&out, |c: &Captures| {
                let whole = c.get(0).map(|m| m.as_str()).unwrap_or("");
                match (c.get(1), c.get(2)) {
                    (Some(prefix), Some(secret)) => {
                        if rule.needs_digit && !secret.as_str().bytes().any(|b| b.is_ascii_digit()) {
                            return whole.to_string();
                        }
                        format!("{}{REDACTED}", prefix.as_str())
                    }
                    _ => REDACTED.to_string(),
                }
            })
            .into_owned();
    }
    out
}

/// Open `path` for APPEND, creating it owner-only (0600) and healing an existing
/// file that is wider than that. Unix only enforces the mode; on Windows the file
/// inherits the per-user ACL of the profile directory it lives in.
pub fn open_private_append(path: &std::path::Path) -> std::io::Result<std::fs::File> {
    // TEST FENCE: never append to a live file from a `cargo test` run (callers
    // check too; this keeps the shared writer safe on its own).
    if crate::live_append_blocked(path) {
        return Err(std::io::Error::new(
            std::io::ErrorKind::PermissionDenied,
            "test fence: refusing to append to a live file from a test run",
        ));
    }
    let mut opts = std::fs::OpenOptions::new();
    opts.create(true).append(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.mode(0o600);
    }
    let f = opts.open(path)?;
    // `mode` only applies when the file is CREATED. A log an earlier build made
    // 0644 must be narrowed too, or the fix only protects new installs.
    heal_private_mode(path);
    Ok(f)
}

/// Narrow `path` to 0600 if it is wider. Best-effort; a no-op off Unix.
pub fn heal_private_mode(path: &std::path::Path) {
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        if let Ok(meta) = std::fs::metadata(path) {
            if meta.permissions().mode() & 0o077 != 0 {
                let _ = std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o600));
            }
        }
    }
    #[cfg(not(unix))]
    {
        let _ = path;
    }
}

/// THE log write: redact, then append one line to a 0600 file. Every product
/// log line that can carry a command or a reviewer's raw text goes through this,
/// so there is no write site that can forget the redactor.
pub fn append_redacted_line(path: &std::path::Path, line: &str) -> std::io::Result<()> {
    use std::io::Write as _;
    let clean = redact_secrets(line);
    let mut f = open_private_append(path)?;
    writeln!(f, "{clean}")
}

