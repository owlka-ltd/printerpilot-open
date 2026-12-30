//! Risk classifier — Rust port of the original Python `risk_classifier.py`.
//!
//! WAVE 5 of the Owlka Rust collapse. SECURITY-CRITICAL: this module decides what gets a card, the
//! risk tier, the blast radius, and the plain-English card text the user reads on his phone. PARITY
//! with the Python source is the make-or-break requirement — a subtle divergence under- or over-cards,
//! and a false-LOW classification is a security hole. The `tests::golden_parity` test pins this
//! against the EXACT JSON the live Python classifier produces (captured by
//! `scripts/capture_golden_risk_fixtures.py`).
//!
//! LOCKED DECISION: the risk
//! classifier is Owlka's OWN decision logic, so it ports FULLY to Rust — NOT a Python helper. The ONLY
//! Python permitted in the shipped product is literally invoking Claude. The classification logic here
//! (git inspection + command-pattern classification + risk-tier assignment +
//! option/whats-at-stake/why/ safer-alternative derivation) is therefore Rust.
//!
//! WHAT STAYS A CLAUDE-RUNTIME CALL (the documented Claude-runtime vs
//! Rust-logic boundary the locked decision cares about): the LLM reviewer
//! verdict — `get_reviewer_verdict` / `get_triple_reviewer_verdict` in the
//! Python — is a `claude`/Haiku/Gemini/GPT invocation, i.e. invoking Claude
//! to be effective. That is NOT classification logic; it is a model call.
//! It is NOT ported here. Rust orchestrates the call (the desktop's reviewer
//! pipeline lives in `tier3::reviewer` / `tier4::reviewer`); this module
//! produces the deterministic intent/risk/blast/card-text the verdict
//! decorates.
//!
//! This module mirrors the Python entry points consumed by the conv-server
//! `_detect_pending_approval` + `_maybe_enrich_destructive` pipeline:
//!   - `classify_tool(tool_name, tool_input) -> RiskResult` — the base
//!     classification + floor card text.
//!   - `build_destructive_explainer(command, cwd) -> Explainer` — the
//!     deterministic (git-inspection / file-count) enrichment for
//!     destructive bash.
//!
//! Reconciliation with the existing `tier3::classifier` (the PERMISSION-TIER
//! classifier, a port of the private tooling `tier_classifier.py`): that module
//! answers "which permission tier (T1..T4)?" for the PreToolUse gate. THIS
//! module answers "what intent/risk/blast/card-text does the iOS approval
//! card show?". They are distinct Python sources (`tier_classifier.py` vs
//! `risk_classifier.py`) with distinct outputs; both live under
//! `tier3` because both are the desktop's native reviewer brain.

use std::collections::BTreeMap;
use std::path::{Component, Path, PathBuf};

use once_cell::sync::Lazy;
use regex::Regex;
use serde_json::{Map, Value};

// ── Risk + blast constants (mirror the Python literals) ────────────────────
pub const RISK_READONLY: &str = "read-only";
pub const RISK_WRITE_LOCAL: &str = "write-local";
pub const RISK_EXTERNAL: &str = "external";
pub const RISK_DESTRUCTIVE: &str = "destructive";

pub const BLAST_NONE: &str = "none";
pub const BLAST_FILE: &str = "single file";
pub const BLAST_REPO: &str = "single repo";
pub const BLAST_SYSTEM: &str = "whole system";
pub const BLAST_EXTERNAL: &str = "external recipient";

/// The risk ORDINAL behind `higher_risk`, exposed so a measurement harness can
/// compare two renderings of the same card on the classifier's own scale rather
/// than inventing a second one.
/// DIAGNOSTIC: the preview candidate segments, in order. Exposed so
/// "why did the card show that line?" is one call, not a re-derivation.
pub fn explain_preview_candidates(command: &str) -> Vec<String> {
    preview_candidates(command).0
}

/// DIAGNOSTIC companion to [`explain_preview_candidates`]: the (risk, blast) a
/// single candidate scores, exactly as `worst_preview_index` scores it.
pub fn classify_segment_for_preview(seg: &str, cwd: Option<&str>) -> (String, String) {
    let r = classify_single_command(seg, seg, cwd);
    (r.risk, r.blast_radius)
}

/// DIAGNOSTIC: the untruncated segment the preview is built from. The
/// one-directionality measurement compares THIS between two builds — comparing
/// the rendered 120-char line instead scores the truncation, not the choice.
pub fn chosen_preview_segment(command: &str, cwd: Option<&str>) -> String {
    let (candidates, fallback) = preview_candidates(command);
    if candidates.is_empty() {
        return fallback;
    }
    candidates[worst_preview_index(&candidates, cwd)].clone()
}

pub fn risk_rank_of(risk: &str) -> i32 {
    risk_rank(risk)
}

/// Blast-radius ordinal, the tie-breaker `higher_risk` uses. See
/// [`risk_rank_of`].
pub fn blast_rank_of(blast: &str) -> i32 {
    blast_rank(blast)
}

fn risk_rank(r: &str) -> i32 {
    match r {
        RISK_READONLY => 0,
        RISK_WRITE_LOCAL => 1,
        RISK_EXTERNAL => 2,
        RISK_DESTRUCTIVE => 3,
        _ => 1, // Python `.get(risk, 1)` default
    }
}

fn blast_rank(b: &str) -> i32 {
    match b {
        BLAST_NONE => 0,
        BLAST_FILE => 1,
        BLAST_REPO => 2,
        BLAST_SYSTEM => 3,
        BLAST_EXTERNAL => 4,
        _ => 1, // Python `.get(blast, 1)` default
    }
}

/// The classification result. Mirrors the Python `RiskResult` dataclass +
/// `to_dict()`. Destructive-only enrichment fields default to empty so the
/// iOS card renders the two-line layout unchanged for non-destructive cases.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RiskResult {
    pub intent: String,
    pub risk: String,
    pub blast_radius: String,
    pub command_preview: String,
    pub whats_at_stake: String,
    pub why: String,
    pub safer_alternative: String,
    pub if_denied: String,
    /// CEO-card outcome of the Approve button, one plain-English line ("Your work goes up to the server.",
    /// "The files are deleted."). Added (CARD-CEO-COMMUNICATION-SPEC §3.4). This is a NEW field — it is
    /// NOT serialized by `to_dict()` (which stays byte-identical to the Python parity shape), it is read
    /// straight off the struct by the Gate-1 producer when it builds the `/ask` body. Empty = absent
    /// (button shows a bare "Approve").
    pub if_approved: String,
    /// Reversibility claim + basis for the CEO card's "…this can be undone." /
    /// "…this can't be undone." line. Both empty = no reversibility line (the
    /// envelope attaches reversibility ONLY when BOTH are present). `basis` is
    /// always `"description"` for a deterministic template — the honest
    /// provenance is the agent's own classification. NEW fields, NOT in
    /// `to_dict()` (parity-safe).
    pub reversibility_claim: String,
    pub reversibility_basis: String,
    /// Reviewer verdict is populated by the Claude-runtime reviewer
    /// pipeline downstream, NOT by this module. Kept here only so the
    /// `to_dict` shape matches Python's `reviewer_verdict` field when a
    /// caller has attached one.
    pub reviewer_verdict: Map<String, Value>,
}

impl RiskResult {
    fn bare(intent: impl Into<String>, risk: &str, blast: &str, preview: impl Into<String>) -> Self {
        RiskResult {
            intent: intent.into(),
            risk: risk.to_string(),
            blast_radius: blast.to_string(),
            command_preview: preview.into(),
            whats_at_stake: String::new(),
            why: String::new(),
            safer_alternative: String::new(),
            if_denied: String::new(),
            if_approved: String::new(),
            reversibility_claim: String::new(),
            reversibility_basis: String::new(),
            reviewer_verdict: Map::new(),
        }
    }

    /// Mirror of Python `RiskResult.to_dict()` — only non-empty optional
    /// fields are included, so the serialized shape is byte-identical to
    /// the Python pipeline's.
    pub fn to_dict(&self) -> Map<String, Value> {
        let mut d = Map::new();
        d.insert("intent".into(), Value::String(self.intent.clone()));
        d.insert("risk".into(), Value::String(self.risk.clone()));
        d.insert("blastRadius".into(), Value::String(self.blast_radius.clone()));
        d.insert(
            "commandPreview".into(),
            Value::String(self.command_preview.clone()),
        );
        if !self.whats_at_stake.is_empty() {
            d.insert("whatsAtStake".into(), Value::String(self.whats_at_stake.clone()));
        }
        if !self.why.is_empty() {
            d.insert("why".into(), Value::String(self.why.clone()));
        }
        if !self.safer_alternative.is_empty() {
            d.insert(
                "saferAlternative".into(),
                Value::String(self.safer_alternative.clone()),
            );
        }
        if !self.if_denied.is_empty() {
            d.insert("ifDenied".into(), Value::String(self.if_denied.clone()));
        }
        if !self.reviewer_verdict.is_empty() {
            d.insert(
                "reviewerVerdict".into(),
                Value::Object(self.reviewer_verdict.clone()),
            );
        }
        d
    }
}

// ── Regex tables (mirror the Python module-level compiled patterns) ─────────
static GIT_PUSH_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"\bgit\s+push\b").unwrap());
static GIT_FORCE_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"\bgit\s+push\s+.*--force\b").unwrap());
static GIT_RESET_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"\bgit\s+reset\s+--hard\b").unwrap());
static GIT_BRANCH_D_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"\bgit\s+branch\s+-[dD]\b").unwrap());
static GIT_BRANCH_FORCE_DELETE_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"\bgit\s+branch\s+-D\b").unwrap());
static SSH_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"\bssh\s+").unwrap());
// Python: r"\bcurl\b.*\s-[^s]*[XdF]"
static CURL_POST_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"\bcurl\b.*\s-[^s]*[XdF]").unwrap());
// Python: r"\brm\s+(-[rRf]+\s+)?"
static RM_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"\brm\s+(-[rRf]+\s+)?").unwrap());
static KILL_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"\b(kill|killall|pkill)\b").unwrap());
static LAUNCHCTL_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"\blaunchctl\b").unwrap());
// Python uses re.IGNORECASE for SMTP.
static PYTHON_SMTP_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"(?i)\b(smtplib|send_email|smtp)\b").unwrap());
static NPM_PUBLISH_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"\bnpm\s+publish\b").unwrap());
static DOCKER_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"\bdocker\s+(rm|stop|kill|prune)\b").unwrap());
// Printer regex — IGNORECASE, anchored keywords (see Python comment).
static PRINTER_RE: Lazy<Regex> = Lazy::new(|| {
    // Single-line pattern (NO raw-string line continuations — a raw string
    // treats `\<newline>` literally, which would corrupt the alternation).
    // Mirror of the Python `_PRINTER_RE` with re.IGNORECASE.
    Regex::new(
        concat!(
            r"(?i)\b(moonraker|klipper)\b",
            r"|\bg(?:code|-code)\b",
            r"|/printer/(?:gcode|objects|info|emergency_stop)\b",
            r"|\b(?:G28|G29|G92|M112|M104|M109|M140|M190)\b",
            r"|\b(?:FIRMWARE_RESTART|CANCEL_PRINT(?:_CONFIRMED)?|PAUSE_PRINT|RESUME_PRINT|SAVE_CONFIG|EMERGENCY_STOP|BED_MESH_CALIBRATE)\b",
        ),
    )
    .unwrap()
});

// Generic-command pattern groups inside `_classify_single_command`.
static GIT_LOCAL_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"\bgit\s+(commit|add|stash|checkout|merge|rebase)\b").unwrap());
static FILE_VERB_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"\b(mkdir|touch|cp|mv|chmod|chown)\b").unwrap());
static READONLY_RE: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r"\b(cat|head|tail|less|wc|ls|find|grep|rg|fd|which|echo|printf|date|uname|sw_vers|xcode-select)\b").unwrap()
});
/// BUG 2: git READ subcommands (`status`/`diff`/`log`/`show`/ `branch`
/// (list)/`rev-parse`/`ls-files`/`blame`/`describe`/`shortlog`/ `remote -v`/`tag` (list)). These
/// observe the repo and change nothing, but were not in any git RE above, so they fell to the generic
/// "Run a command on your Mac" + "makes a change" floor. Routed into the read path so the card reads
/// "Check what's changed in your code" with a read-shaped body. The WRITE git subcommands
/// (commit/add/push/merge/rebase/reset/clean/…) are caught by their own REs above and never reach
/// here. Only UNAMBIGUOUS git reads. Deliberately excludes `remote`/`tag`/`reflog` (whose write forms
/// `remote add` / `tag <name>` / `reflog delete` aren't caught by an earlier RE, so admitting them
/// here could mislabel a write as a read). `branch` IS included because its delete forms (`-d`/`-D`)
/// are claimed by `GIT_BRANCH_*_RE` earlier in `classify_single_command`, so only the listing form
/// reaches here.
static GIT_READONLY_RE: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r"\bgit\s+(?:-[^\s]+\s+)*(?:status|diff|log|show|branch|rev-parse|ls-files|cat-file|blame|describe|shortlog|whatchanged)\b").unwrap()
});
static INSTALL_RE: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r"\b(xcodebuild|swift build|cargo build|npm run|yarn|pip\d?(?:\.\d+)?\s+install|npm\s+(install|i|ci)|brew\s+install)\b").unwrap()
});

static TRIVIAL_PREFIX_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"^\s*(?:cd|pushd|popd|export|source|\.|set|unset|true|:)\b").unwrap());
static CD_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"^\s*cd\s+(?P<dir>[^\s&|;]+)").unwrap());

// Install-target helpers.
static PIP_INSTALL_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"\bpip(?:3|3\.\d+)?\s+install\b").unwrap());
static PIP_INSTALL_PKG_RE: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r"\bpip(?:3|3\.\d+)?\s+install\s+(?:-[A-Za-z-]+\s+)*([^\s&|;]+)").unwrap()
});
static NPM_YARN_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"\bnpm\s+(install|i|ci)\b|\byarn\b").unwrap());
static BREW_INSTALL_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"\bbrew\s+install\b").unwrap());
static BREW_INSTALL_PKG_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"\bbrew\s+install\s+([^\s&|;]+)").unwrap());
static BUILD_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"\b(xcodebuild|swift build|cargo build)\b").unwrap());

// ── Banned-card-words guard (mirror BANNED_CARD_WORDS) ──────────────────────
// Defence-in-depth only: the Python `_warn_if_banned` LOGS and lets the card
// through (never raises in production). We keep the list for the `warn_if_*`
// helper, which logs via `log::warn!` and never alters output (so parity is
// untouched).
pub const BANNED_CARD_WORDS: &[&str] = &[
    "rpc",
    "virtualenv",
    "venv",
    "package",
    "daemon",
    "repo",
    "repository",
    "branch",
    "commit",
    "env",
    "dependency",
    "binary",
    "stdout",
    "launchctl",
    "plist",
    "sigterm",
];

// Precompiled once: one word-boundary regex per banned word so
// `warn_if_banned` (called 5x per classification) never recompiles.
static BANNED_WORD_RES: Lazy<Vec<(&'static str, Regex)>> = Lazy::new(|| {
    BANNED_CARD_WORDS
        .iter()
        .map(|w| (*w, Regex::new(&format!(r"\b{}\b", regex::escape(w))).unwrap()))
        .collect()
});

fn warn_if_banned(text: &str, where_: &str) {
    if text.is_empty() {
        return;
    }
    let lowered = text.to_lowercase();
    for (word, re) in BANNED_WORD_RES.iter() {
        // Word-boundary match so "commitment"/"environment" don't trip.
        if re.is_match(&lowered) {
            // Defence-in-depth only: warn to stderr and let the card
            // through (mirror Python `_warn_if_banned`, which logs and never
            // raises in production). NEVER alter output — parity is sacred.
            eprintln!(
                "[risk_classifier] card field {where_} contains banned jargon {word:?} (card allowed through): {:?}",
                text.chars().take(200).collect::<String>()
            );
            return;
        }
    }
}

// ── Friendly service-name map (mirror _FRIENDLY_SERVICE_NAMES) ──────────────
fn friendly_service_name(short: &str) -> Option<&'static str> {
    Some(match short {
        "kill-switch-watcher" => "the kill-switch safety watcher",
        "kill-switch-auto-resume" => "the kill-switch auto-resume helper",
        "kill-switch-reset-watcher" => "the kill-switch reset watcher",
        "kill-switch-reboot-check" => "the kill-switch restart check",
        "conversation-server" => "the phone-to-computer connector",
        "chat-bridge" => "the phone-to-computer connector",
        "owlka-bridge" => "the part that links your phone and computer",
        "owlka-relay" => "the Owlka relay",
        "owlka-watchdog" => "the Owlka watchdog",
        "health-check" => "the health checker",
        "acceptance-tests" => "the system self-test",
        "backup-to-drive" => "the backup-to-cloud helper",
        "caffeinate-keepalive" => "the keep-awake helper",
        "disk-watcher" => "the disk-space watcher",
        "credential-rotation" => "the password-rotation helper",
        "token-refresh" => "the sign-in refresher",
        "unlock-keychain" => "the keychain unlocker",
        "printer-snapshots" => "the printer snapshot helper",
        _ => return None,
    })
}

// ── Project-root detection — SHAPE of the tree, never a path allowlist ──────
//
// HISTORY. This used to be `project_root_dirs()`: a hardcoded list of ONE person's folders —
// `~/code`, `~/Documents/Claude code`, `/tmp`, `/private/tmp`, `/var/folders` (a faithful port of the
// Python `_PROJECT_ROOT_DIRS`). Every customer whose code lives anywhere else — `~/Projects`,
// `~/dev`, `~/src`, `~/Documents/GitHub`, a git worktree, an external disk — was told "this could
// wipe files anywhere on your whole Mac" for a delete plainly scoped to one project. Owlka's standing
// risk law is that over-carding trains rubber-stamping, which is MORE dangerous than under-carding,
// so a false catastrophe badge on a routine delete is a real defect, not a conservative default.
//
// The replacement asks what actually makes a directory a project root: does
// it carry a project MARKER — a version-control directory, a build manifest,
// a workspace file? That is a property of the TREE, so it is true on every
// customer's machine and cannot drift with one person's folder layout.
//
// The catastrophe guards are deliberately NOT structural. `/`, `$HOME`, any
// ancestor of `$HOME`, the OS-owned top-level trees, a whole user home and a
// whole mounted volume can NEVER be a project root, whatever files they
// happen to contain. An under-classified `rm -rf` is the one failure this
// module exists to prevent, so a stray `Makefile` in `/usr/local` must not
// be able to downgrade `rm -rf /usr/local/lib` to "single repo".

/// Exact file/directory names that mark a directory as the root of a project.
/// Version control first (the strongest and most universal signal), then the
/// build manifests that identify a project root in each major ecosystem.
const PROJECT_MARKER_NAMES: &[&str] = &[
    // Version control.
    ".git",
    ".hg",
    ".svn",
    ".jj",
    ".bzr",
    "_darcs",
    // Explicit project-root markers used by editors/tools.
    ".projectile",
    ".project-root",
    ".repo",
    // Build / dependency manifests, by ecosystem.
    "Cargo.toml",
    "package.json",
    "deno.json",
    "tsconfig.json",
    "pyproject.toml",
    "setup.py",
    "requirements.txt",
    "go.mod",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "build.sbt",
    "Gemfile",
    "composer.json",
    "Package.swift",
    "Podfile",
    "pubspec.yaml",
    "mix.exs",
    "CMakeLists.txt",
    "Makefile",
    "meson.build",
    "build.zig",
    "stack.yaml",
    "dune-project",
];

/// Lowercase suffixes that mark a project root. Checked with ONE capped
/// directory scan, and only when no exact-name marker matched — an Xcode or
/// Visual Studio project is named after the product, so it can only be found
/// by suffix.
const PROJECT_MARKER_SUFFIXES: &[&str] = &[
    ".xcodeproj",
    ".xcworkspace",
    ".code-workspace",
    ".sln",
    ".csproj",
];

/// Cap on entries read when scanning a directory for a suffix marker, so a
/// pathological folder can never stall the approval-card path.
const MARKER_SCAN_ENTRY_CAP: usize = 4096;

/// Cap on how far the project-root walk climbs. Bounded so a deep or cyclic
/// path can never spin.
const MAX_PROJECT_WALK_DEPTH: usize = 32;

/// Top-level directory names owned by the operating system or its package
/// managers. Nothing at or under these is ever "one project", whatever
/// markers it carries. Lowercase; both unix and Windows names, because the
/// desktop app ships on both.
const OS_OWNED_TOP_LEVEL: &[&str] = &[
    // macOS / unix
    "bin", "sbin", "usr", "etc", "var", "dev", "cores", "opt", "proc", "sys", "boot", "srv",
    "run", "system", "library", "applications", "network", "private", ".vol", "lib", "lib64",
    // Windows
    "windows", "program files", "program files (x86)", "programdata", "$recycle.bin",
    "recovery", "perflogs",
];

/// Top-level names that hold whole user homes or whole mounted volumes. The
/// name itself and its DIRECT children are never project roots — a whole home
/// directory or a whole disk is not "one project".
const HOME_LIKE_TOP_LEVEL: &[&str] = &["users", "home", "volumes", "mnt", "media"];

/// The lowercased `Normal` components of a path, ignoring the root and any
/// Windows drive prefix. Purely lexical — no filesystem access.
fn normal_components(p: &Path) -> Vec<String> {
    p.components()
        .filter_map(|c| match c {
            Component::Normal(s) => Some(s.to_string_lossy().to_ascii_lowercase()),
            _ => None,
        })
        .collect()
}

/// HARD guard: directories that can NEVER be a project root, whatever markers
/// they carry. Purely lexical, so it is fully testable without a filesystem
/// and cannot be defeated by planting a file.
fn is_never_project_root(dir: &Path, home: &Path) -> bool {
    if dir == Path::new("/") || dir == home {
        return true;
    }
    // Any ancestor of the home directory (`/`, `/Users`, `C:\Users`).
    if home.starts_with(dir) {
        return true;
    }
    let comps = normal_components(dir);
    // Too shallow to be anyone's project (`/code`, `C:\src`). Rejecting these
    // over-cards a vanishingly rare layout, which is the safe direction.
    if comps.len() < 2 {
        return true;
    }
    let first = comps[0].as_str();
    if OS_OWNED_TOP_LEVEL.contains(&first) {
        return true;
    }
    // `/Users`, `/Users/<someone>`, `/Volumes`, `/Volumes/<disk>`.
    if HOME_LIKE_TOP_LEVEL.contains(&first) && comps.len() < 3 {
        return true;
    }
    false
}

/// OS-defined ephemeral scratch roots. These are properties of the PLATFORM,
/// not of a person's folder layout, so naming them is not machine-specific.
/// Resolved once — they are stable for the life of the process, and this is
/// on the approval-card path.
static FIXED_TEMP_ROOTS: Lazy<Vec<PathBuf>> = Lazy::new(|| {
    let mut roots: Vec<PathBuf> = [
        "/tmp",
        "/private/tmp",
        "/var/tmp",
        "/private/var/tmp",
        "/var/folders",
        "/private/var/folders",
    ]
    .iter()
    .map(|p| realpath(Path::new(p)))
    .collect();
    roots.sort();
    roots.dedup();
    roots
});

/// The platform temp directory (`TMPDIR` / `TEMP`), resolved once. Gated by
/// `is_safe_temp_root` at every use — see that function for why.
static ENV_TEMP_ROOT: Lazy<PathBuf> = Lazy::new(|| realpath(&std::env::temp_dir()));

/// Is the target inside OS scratch space? Only STRICT descendants count:
/// `rm -rf /tmp` itself stays whole-system.
fn is_under_temp_root(real_t: &Path, home: &Path) -> bool {
    let strictly_under = |root: &Path| real_t != root && real_t.starts_with(root);
    if FIXED_TEMP_ROOTS.iter().any(|r| strictly_under(r)) {
        return true;
    }
    let env_root: &Path = &ENV_TEMP_ROOT;
    is_safe_temp_root(env_root, home) && strictly_under(env_root)
}

/// Guard on the platform temp directory. `TMPDIR`/`TEMP` is environment
/// controlled, so an absurd value (`/`, `$HOME`, `$HOME/Documents`) must
/// never be able to re-classify a dangerous delete as project-scoped.
fn is_safe_temp_root(p: &Path, home: &Path) -> bool {
    if !p.is_absolute() {
        return false;
    }
    let comps = normal_components(p);
    if comps.is_empty() {
        return false; // `/` or a bare drive root
    }
    if p == home || home.starts_with(p) {
        return false;
    }
    if p.starts_with(home) {
        // Inside the home directory, accept only a genuine temp leaf
        // (Windows `…\AppData\Local\Temp`, or `~/tmp`).
        return matches!(comps[comps.len() - 1].as_str(), "t" | "tmp" | "temp");
    }
    true
}

/// Does this directory carry a project-root marker? Production consults the
/// real filesystem; tests may install a synthetic prober so the classifier's
/// verdict can be driven from a described tree shape with no disk access.
fn dir_has_project_marker(dir: &Path) -> bool {
    real_dir_has_project_marker(dir)
}

fn real_dir_has_project_marker(dir: &Path) -> bool {
    for name in PROJECT_MARKER_NAMES {
        if dir.join(name).exists() {
            return true;
        }
    }
    // Only now pay for a directory listing, and only a bounded one.
    let rd = match std::fs::read_dir(dir) {
        Ok(rd) => rd,
        Err(_) => return false,
    };
    for entry in rd.flatten().take(MARKER_SCAN_ENTRY_CAP) {
        let name = entry.file_name().to_string_lossy().to_ascii_lowercase();
        if PROJECT_MARKER_SUFFIXES.iter().any(|s| name.ends_with(s)) {
            return true;
        }
    }
    false
}

fn home_dir() -> PathBuf {
    std::env::var_os("HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("/"))
}

/// Lexical + symlink realpath mirroring Python `os.path.realpath`. Python's
/// realpath resolves symlinks for existing prefixes and normalizes the rest
/// lexically (it does NOT require the full path to exist). We approximate:
/// canonicalize the longest existing ancestor, then append the remaining
/// lexical components. This matches the parity fixtures (e.g. `/tmp` →
/// `/private/tmp` on macOS, with a non-existent leaf appended).
fn realpath(p: &Path) -> PathBuf {
    let abs = if p.is_absolute() {
        p.to_path_buf()
    } else {
        home_dir().join(p) // only used for already-absolute inputs in practice
    };
    let normalized = lexically_normalize(&abs);
    // Walk from the full path upward to find the longest existing prefix.
    let mut existing = normalized.clone();
    let mut tail: Vec<std::ffi::OsString> = Vec::new();
    loop {
        if existing.exists() {
            break;
        }
        match existing.parent() {
            Some(parent) => {
                if let Some(name) = existing.file_name() {
                    tail.push(name.to_os_string());
                }
                existing = parent.to_path_buf();
            }
            None => break,
        }
    }
    let mut base = std::fs::canonicalize(&existing).unwrap_or(existing);
    for name in tail.into_iter().rev() {
        base.push(name);
    }
    base
}

/// Lexical normalization: collapse `.` and `..` without touching the
/// filesystem (Python applies this as part of realpath's normpath step).
fn lexically_normalize(p: &Path) -> PathBuf {
    let mut out = PathBuf::new();
    for comp in p.components() {
        match comp {
            Component::ParentDir => {
                out.pop();
            }
            Component::CurDir => {}
            other => out.push(other.as_os_str()),
        }
    }
    out
}

/// Expand a leading `~` / `~/...` against the home dir (mirror
/// `os.path.expanduser`).
fn expanduser(s: &str) -> String {
    if s == "~" {
        return home_dir().to_string_lossy().into_owned();
    }
    if let Some(rest) = s.strip_prefix("~/") {
        return home_dir().join(rest).to_string_lossy().into_owned();
    }
    s.to_string()
}

/// Is this (already realpath-resolved) delete target inside one project?
///
/// `true`  → BLAST_REPO   ("this one project")
/// `false` → BLAST_SYSTEM ("could affect your whole Mac")
///
/// The three steps are ordered so the catastrophe guards run FIRST and cannot
/// be overridden by anything found on disk.
///
/// NOT A PROVENANCE TEST — do not export it as one. A `pub` wrapper was added here so the gate hook's
/// workspace-trust check could reuse it, and was reverted the same day. This function answers BLAST
/// RADIUS ("is this delete confined to one project?"), for which a `.git` / `Cargo.toml` /
/// `package.json` marker is the right evidence. Workspace trust asks PROVENANCE ("is this code the
/// user's OWN?"), for which the same marker means "this is *somebody's* repo" — a reason for LESS
/// trust. Wiring it to trust resolved every cloned or downloaded repo to `Trust::Own` and disarmed
/// both guards that key on `Trust::Untrusted` (classifier class D, and OC-3).
fn path_is_project_scoped(real_t: &Path) -> bool {
    let home = realpath(&home_dir());

    // 1. Absolute catastrophes — never scoped, whatever the tree looks like.
    //    `/`, the home directory itself, and every ancestor of home.
    if real_t == Path::new("/") || real_t == home.as_path() || home.starts_with(real_t) {
        return false;
    }

    // 2. OS scratch space. A STRICT descendant of a platform temp root is
    //    project-scoped by construction (it is ephemeral). The temp root
    //    ITSELF is not — `rm -rf /tmp` stays whole-system.
    if is_under_temp_root(real_t, &home) {
        return true;
    }

    // 3. Structural: does the target sit at or below a directory carrying a
    //    project marker? Walk up from the target itself, so deleting the
    //    project root is "this one project" while deleting the folder that
    //    CONTAINS your projects is not. The walk stops at the first directory
    //    that can never be a project root, so a `.git` in `$HOME` (dotfiles)
    //    or in `/usr` can never scope the tree above it.
    let mut cur: &Path = real_t;
    for _ in 0..MAX_PROJECT_WALK_DEPTH {
        if is_never_project_root(cur, &home) {
            return false;
        }
        if dir_has_project_marker(cur) {
            return true;
        }
        match cur.parent() {
            Some(parent) => cur = parent,
            None => return false,
        }
    }
    false
}

// ── shlex-equivalent tokenizer ──────────────────────────────────────────────
// Python uses `shlex.split(command, posix=True)` with a coarse `.split()`
// fallback on ValueError (unbalanced quotes). We mirror that: a POSIX-ish
// shlex; on a tokenization error, fall back to whitespace split.
fn shlex_tokens(command: &str) -> Vec<String> {
    match shlex_split(command) {
        Some(toks) => toks,
        None => command.split_whitespace().map(|s| s.to_string()).collect(),
    }
}

/// Minimal POSIX shlex split. Returns None on unbalanced quotes (mirrors
/// shlex raising ValueError). Handles single quotes, double quotes, and
/// backslash escapes the way Python's shlex(posix=True) does for our inputs.
fn shlex_split(s: &str) -> Option<Vec<String>> {
    let mut tokens = Vec::new();
    let mut cur = String::new();
    let mut has_token = false;
    let mut chars = s.chars().peekable();
    while let Some(c) = chars.next() {
        match c {
            '\'' => {
                has_token = true;
                // single-quote: literal until next single quote
                loop {
                    match chars.next() {
                        Some('\'') => break,
                        Some(ch) => cur.push(ch),
                        None => return None, // unbalanced
                    }
                }
            }
            '"' => {
                has_token = true;
                loop {
                    match chars.next() {
                        Some('"') => break,
                        Some('\\') => {
                            // In double quotes, backslash escapes $ ` " \ newline.
                            match chars.next() {
                                Some(n @ ('$' | '`' | '"' | '\\')) => cur.push(n),
                                Some(other) => {
                                    cur.push('\\');
                                    cur.push(other);
                                }
                                None => return None,
                            }
                        }
                        Some(ch) => cur.push(ch),
                        None => return None, // unbalanced
                    }
                }
            }
            '\\' => {
                has_token = true;
                match chars.next() {
                    Some(n) => cur.push(n),
                    None => return None,
                }
            }
            c if c.is_whitespace() => {
                if has_token {
                    tokens.push(std::mem::take(&mut cur));
                    has_token = false;
                }
            }
            other => {
                has_token = true;
                cur.push(other);
            }
        }
    }
    if has_token {
        tokens.push(cur);
    }
    Some(tokens)
}

// ── rm target extraction (mirror _rm_targets) ──────────────────────────────
fn rm_targets(command: &str) -> Vec<String> {
    let tokens = shlex_tokens(command);
    let mut targets = Vec::new();
    let mut seen_rm = false;
    for tok in tokens {
        if !seen_rm {
            if tok == "rm" || tok.ends_with("/rm") {
                seen_rm = true;
            }
            continue;
        }
        if tok.starts_with('-') {
            continue;
        }
        targets.push(tok);
    }
    targets
}

/// Is this `rm` RECURSIVE? Parsed from the actual flag tokens.
///
/// This used to be `command.contains("-r") || command.contains("-R")`, a raw
/// substring test (a faithful port of the Python). It was wrong in BOTH
/// directions, and both were live:
///
///   * `rm -fr /etc` — the substring `-r` does not occur, so the classifier
///     called it "Delete a file", write-local, single file. An under-card on
///     a recursive delete of a system tree is the one failure this module
///     exists to prevent. (The destructive EXPLAINER already handled `-fr`
///     via `EXPLAIN_RM_RF_B`, so the two halves disagreed.)
///   * `rm my-report.txt` — the filename contains `-r`, so a single-file
///     delete was carded as "permanently delete a folder and everything in
///     it", with the blast radius computed as if it were recursive.
///
/// Flags only: everything after `--` is a target, and a bare target is never read as a flag. Found by
/// the project-root shape tests.
fn rm_is_recursive(command: &str) -> bool {
    let tokens = shlex_tokens(command);
    let mut seen_rm = false;
    for tok in &tokens {
        if !seen_rm {
            if tok == "rm" || tok.ends_with("/rm") {
                seen_rm = true;
            }
            continue;
        }
        if tok == "--" {
            return false; // everything after this is a target
        }
        if let Some(long) = tok.strip_prefix("--") {
            if long == "recursive" {
                return true;
            }
            continue;
        }
        if let Some(short) = tok.strip_prefix('-') {
            if short.chars().any(|c| c == 'r' || c == 'R') {
                return true;
            }
        }
    }
    false
}

const FILE_WRITE_VERBS: &[&str] = &["cp", "mv", "touch", "mkdir"];

fn is_single_file_write(command: &str) -> bool {
    let tokens = match shlex_split(command) {
        Some(t) => t,
        None => return false,
    };
    if tokens.is_empty() {
        return false;
    }
    let verb = tokens[0].rsplit('/').next().unwrap_or(&tokens[0]);
    if !FILE_WRITE_VERBS.contains(&verb) {
        return false;
    }
    let args = &tokens[1..];
    if args.iter().any(|t| t.starts_with('-')) {
        return false;
    }
    if args
        .iter()
        .any(|p| p.chars().any(|c| c == '*' || c == '?' || c == '['))
    {
        return false;
    }
    if verb == "touch" || verb == "mkdir" {
        return args.len() == 1;
    }
    // cp / mv: SRC DST
    args.len() == 2
}

fn single_file_target(command: &str) -> String {
    if !is_single_file_write(command) {
        return String::new();
    }
    let tokens = match shlex_split(command) {
        Some(t) => t,
        None => return String::new(),
    };
    let paths: Vec<&String> = tokens[1..].iter().filter(|t| !t.starts_with('-')).collect();
    if paths.is_empty() {
        return String::new();
    }
    let last = paths[paths.len() - 1];
    let base = last.rsplit('/').next().unwrap_or(last);
    if base.is_empty() {
        last.clone()
    } else {
        base.to_string()
    }
}

// ── rm recursive blast radius (mirror _rm_recursive_blast) ──────────────────
/// Mirror Python `cwd or os.getcwd()`: an absent OR empty-string cwd both
/// fall back to the process cwd (Python treats `""` as falsy). Getting this
/// wrong over-cards `rm -rf .` to whole-system when cwd is `Some("")`.
fn resolve_base(cwd: Option<&str>) -> String {
    match cwd {
        Some(c) if !c.is_empty() => c.to_string(),
        _ => std::env::current_dir()
            .map(|p| p.to_string_lossy().into_owned())
            .unwrap_or_else(|_| "/".to_string()),
    }
}

fn rm_recursive_blast(command: &str, cwd: Option<&str>) -> (&'static str, bool) {
    let base = resolve_base(cwd);
    let targets = rm_targets(command);
    if targets.is_empty() {
        return (BLAST_SYSTEM, true);
    }
    for t in &targets {
        let expanded = expanduser(t);
        let abs_t: PathBuf = if Path::new(&expanded).is_absolute() {
            PathBuf::from(&expanded)
        } else {
            let base_path = if base.is_empty() { "/" } else { &base };
            Path::new(base_path).join(&expanded)
        };
        let real_t = realpath(&abs_t);
        if !path_is_project_scoped(&real_t) {
            return (BLAST_SYSTEM, true);
        }
    }
    (BLAST_REPO, false)
}

// ── launchctl friendly target (mirror _friendly_launchctl_target) ──────────
fn friendly_launchctl_target(command: &str) -> (String, String) {
    let tokens = shlex_tokens(command);
    let mut sub = String::new();
    let mut label = String::new();
    for (i, tok) in tokens.iter().enumerate() {
        if tok == "launchctl" || tok.ends_with("/launchctl") {
            if i + 1 < tokens.len() {
                sub = tokens[i + 1].clone();
            }
            break;
        }
    }
    for tok in &tokens {
        if tok.contains("com.example.") || tok.starts_with("com.") {
            label = tok.rsplit('/').next().unwrap_or(tok).to_string();
        }
    }
    let short = if label.is_empty() {
        String::new()
    } else {
        label
            .replace("com.example.", "")
            .replace("com.", "")
    };
    let friendly = friendly_service_name(&short)
        .map(|s| s.to_string())
        .unwrap_or_else(|| {
            if short.is_empty() {
                "a background helper".to_string()
            } else {
                short.clone()
            }
        });
    let verb = if tokens.iter().any(|t| t == "kickstart") && tokens.iter().any(|t| t == "-k") {
        "Restart".to_string()
    } else {
        match sub.as_str() {
            "bootstrap" | "load" | "enable" => "Start",
            "kickstart" => "Restart",
            "bootout" | "unload" | "disable" | "remove" => "Stop",
            _ => "Change",
        }
        .to_string()
    };
    (verb, friendly)
}

// ── kill friendly target (mirror _friendly_kill_target) ────────────────────
fn friendly_kill_target(command: &str) -> String {
    let tokens = shlex_tokens(command);
    let mut seen_kill = false;
    for tok in &tokens {
        if !seen_kill {
            if tok == "kill"
                || tok == "killall"
                || tok == "pkill"
                || tok.ends_with("/kill")
                || tok.ends_with("/killall")
                || tok.ends_with("/pkill")
            {
                seen_kill = true;
            }
            continue;
        }
        if tok.starts_with('-') {
            continue;
        }
        // Python `str.isdigit()` is Unicode-aware (e.g. Arabic-Indic
        // numerals). `is_ascii_digit` would mis-route those to the named
        // branch. `char::is_numeric` covers the Unicode decimal-digit set so
        // a PID in any script lands on the "(number …)" branch like Python.
        if !tok.is_empty() && tok.chars().all(|c| c.is_numeric()) {
            return format!("a running program (number {tok})");
        }
        // Python: f"the program named {tok!r}" — repr() of the name, which
        // double-quotes a name containing a single quote. Use the same repr.
        return format!("the program named {}", python_repr_str(tok));
    }
    "a running program".to_string()
}

// ── install friendly target (mirror _friendly_install_target) ──────────────
fn friendly_install_target(command: &str) -> String {
    if PIP_INSTALL_RE.is_match(command) {
        let what = PIP_INSTALL_PKG_RE
            .captures(command)
            .and_then(|c| c.get(1))
            .map(|m| m.as_str().to_string())
            .unwrap_or_default();
        if !what.is_empty() && !what.starts_with('-') {
            // Python: f"add the add-on {what!r}" — repr() of the package name.
            return format!("add the add-on {}", python_repr_str(&what));
        }
        return "add extra add-ons".to_string();
    }
    if NPM_YARN_RE.is_match(command) {
        return "add web add-ons".to_string();
    }
    if BREW_INSTALL_RE.is_match(command) {
        let what = BREW_INSTALL_PKG_RE
            .captures(command)
            .and_then(|c| c.get(1))
            .map(|m| m.as_str().to_string())
            .unwrap_or_default();
        if !what.is_empty() && !what.starts_with('-') {
            // Python: f"install the app {what!r}" — repr() of the app name.
            return format!("install the app {}", python_repr_str(&what));
        }
        return "install an app".to_string();
    }
    if BUILD_RE.is_match(command) {
        return "build the app".to_string();
    }
    "set up the tools the app needs".to_string()
}

// ── Static card text (mirror _static_card_text) ────────────────────────────
//
// `why` / `whats_at_stake` / `if_denied` are the PARITY-LOCKED strings (ported
// byte-for-byte from the Python source; `golden_parity` pins them via
// `to_dict()`). `if_approved` + the reversibility claim are NEW CEO-card fields
// (CARD-CEO-COMMUNICATION-SPEC §3.4) that are NOT in `to_dict()`, so adding them
// here does not touch the parity surface. The reversibility basis is always
// "description" (the agent's own classification) for a deterministic template.
struct CardText {
    why: String,
    whats_at_stake: String,
    if_denied: String,
    /// CEO Approve-button outcome line (NEW; not parity-locked).
    if_approved: String,
    /// "This can be undone." / "This can't be undone." (NEW; not parity-locked).
    /// Empty when reversibility is genuinely unknown — then no line is shown.
    reversibility: String,
}

const REVERSIBLE: &str = "This can be undone.";
const IRREVERSIBLE: &str = "This can't be undone.";

/// BUG 2 (on-device bad copy): derive a real, plain-English title for a READ command via deterministic
/// per-verb templates, instead of the uninformative generic "Read information on your Mac". The
/// flooded cards read "Read information on your Mac" / "Locate mode UI in OwlkaUI.swift" with a 🟡
/// Caution badge and a "This makes a change on your Mac" body — wrong on every axis for a
/// grep/find/wc/cat. This names what the command ACTUALLY does:
///   `wc -l *.swift`            → "Count the lines in your Swift files"
///   `grep -r autodeploy ios/`  → 'Search your code for "autodeploy"'
///   `git status`               → "Check what's changed in your code"
///   `find . -name X`           → "Find files named X"
/// A generic floor ("Look at files on your Mac") is reserved ONLY for a read
/// verb we don't have a specific template for. Returns `None` only if the
/// command isn't a recognised read at all (caller then falls through).
fn friendly_read_intent(command: &str) -> Option<String> {
    let toks = shlex_tokens(command);
    // First non-`cd`/env-prefix token is the verb. (Compound handling splits
    // before this is called, so we just take the leading meaningful verb.)
    let verb = toks
        .iter()
        .find(|t| !t.is_empty() && !t.starts_with('-'))
        .map(|t| t.rsplit('/').next().unwrap_or(t).to_string())?;

    // First non-flag argument after the verb (the search term / path / pattern).
    let first_arg = toks
        .iter()
        .skip_while(|t| {
            let base = t.rsplit('/').next().unwrap_or(t);
            base != verb
        })
        .skip(1)
        .find(|t| !t.starts_with('-'))
        .cloned();

    // A short, quoted display of an argument (search term, name, path).
    let arg_q = |a: &str| {
        let a = a.trim_matches(|c| c == '\'' || c == '"');
        let short: String = a.chars().take(48).collect();
        short
    };

    let intent = match verb.as_str() {
        "grep" | "egrep" | "fgrep" | "rg" | "ag" => match &first_arg {
            Some(term) => format!("Search your code for \"{}\"", arg_q(term)),
            None => "Search your code".to_string(),
        },
        "find" | "fd" => {
            // `find . -name X` → name the pattern if present.
            let name_pat = toks
                .iter()
                .position(|t| t == "-name" || t == "-iname" || t == "-path")
                .and_then(|i| toks.get(i + 1))
                .map(|p| arg_q(p));
            match name_pat {
                Some(p) => format!("Find files named {p}"),
                None => "Find files on your computer".to_string(),
            }
        }
        "wc" => "Count the lines in your files".to_string(),
        "cat" | "less" | "more" | "head" | "tail" | "nl" => match &first_arg {
            Some(f) => format!("Read the file {}", arg_q(f)),
            None => "Read a file on your computer".to_string(),
        },
        "ls" => "List files in a folder".to_string(),
        "stat" | "file" => "Check a file's details".to_string(),
        "du" | "df" => "Check how much disk space is used".to_string(),
        "sort" | "uniq" | "cut" | "tr" | "awk" | "sed" | "column" | "comm"
        | "join" | "paste" | "fold" | "rev" => "Filter and reshape some text".to_string(),
        "echo" | "printf" => "Print some text".to_string(),
        "pwd" | "basename" | "dirname" | "realpath" | "readlink" => {
            "Work out a file path".to_string()
        }
        "which" | "type" | "command" => "Check whether a tool is installed".to_string(),
        "date" => "Check the date and time".to_string(),
        "whoami" | "id" | "hostname" | "uname" | "sw_vers" => {
            "Check basic system information".to_string()
        }
        "sysctl" => "Read a system setting".to_string(),
        "git" => {
            // git read subcommands → describe the inspection in plain English.
            let sub = toks
                .iter()
                .skip_while(|t| {
                    let base = t.rsplit('/').next().unwrap_or(t);
                    base != "git"
                })
                .skip(1)
                .find(|t| !t.starts_with('-'))
                .map(|s| s.as_str())
                .unwrap_or("");
            match sub {
                "status" => "Check what's changed in your code".to_string(),
                "diff" => "See exactly what's changed in your code".to_string(),
                "log" => "Look at your recent saved changes".to_string(),
                "show" => "Look at a specific saved change".to_string(),
                "branch" => "List the branches in your project".to_string(),
                "rev-parse" | "ls-files" | "cat-file" | "describe" | "blame"
                | "shortlog" | "remote" => "Inspect your project's git information".to_string(),
                _ => "Inspect your project's git information".to_string(),
            }
        }
        _ => "Look at files on your computer".to_string(),
    };
    Some(intent)
}

fn static_card_text(category: &str, intent: &str, command: &str) -> CardText {
    // `ct` keeps the PARITY-LOCKED trio (why/whats/if_denied) byte-identical to
    // the Python source; `appr` is the NEW Approve-outcome line and `rev` the
    // NEW reversibility claim (both off the parity surface).
    let ct = |w: &str, s: &str, d: &str, appr: &str, rev: &str| CardText {
        why: w.to_string(),
        whats_at_stake: s.to_string(),
        if_denied: d.to_string(),
        if_approved: appr.to_string(),
        reversibility: rev.to_string(),
    };
    match category {
        "launchctl" => ct(
            "This starts, stops, or restarts a helper that runs in the background on your Mac, so it picks up a change or recovers.",
            "Only this one helper is affected. While it restarts it pauses for a moment, then comes back. Nothing else on your Mac changes.",
            "Nothing runs. The helper stays exactly as it is now. Use Discuss if you'd like me to explain why it needs restarting first.",
            "The helper restarts and picks up the change.",
            REVERSIBLE,
        ),
        "kill" => ct(
            "This stops a program that is currently running on your computer.",
            "The program stops right away and loses anything it hadn't saved. If it's set to restart on its own, it will come back.",
            "Nothing runs. The program keeps running as normal. Use Discuss if you'd like me to stop it a gentler way instead.",
            "The program is stopped.",
            IRREVERSIBLE,
        ),
        "printer" => ct(
            "This sends an instruction to your 3D printer.",
            "The printer will act on it straight away. If a print is running, the wrong instruction could ruin it or move the print head unexpectedly.",
            "Nothing is sent. The printer carries on exactly as it is. Use Discuss if you want me to check the printer's status first.",
            "The instruction is sent to your printer.",
            IRREVERSIBLE,
        ),
        "install" => ct(
            "This sets up extra pieces the app needs to run, or rebuilds the app itself.",
            "It adds files into this one project folder and may reach out to the internet to fetch them. Nothing outside this project is touched.",
            "Nothing is installed or built. The project stays as it is. Use Discuss if you'd like to know exactly what would be added.",
            "The extra pieces are added to this project.",
            REVERSIBLE,
        ),
        "docker" => ct(
            "This stops or removes one of the small self-contained programs (called containers) running on your computer.",
            "The container stops and any data inside it that wasn't saved elsewhere is lost. Other containers are left alone.",
            "Nothing runs. The container keeps running. Use Discuss if you'd like me to save its data first.",
            "The container is stopped or removed.",
            IRREVERSIBLE,
        ),
        "rm" => ct(
            "This permanently deletes files or folders on your computer.",
            "The files are removed and cannot be brought back from the bin.",
            "Nothing is deleted. The files stay exactly where they are.",
            "The files are deleted for good.",
            IRREVERSIBLE,
        ),
        "rm-system" => ct(
            "This permanently deletes a folder and everything inside it, and the target reaches outside any one project \u{2014} it could affect your whole computer.",
            "This could wipe files anywhere on your whole computer, not just one project. Whatever is removed cannot be brought back from the bin.",
            "Nothing is deleted. Everything on your computer stays exactly where it is.",
            "The folder and everything inside it are deleted for good.",
            IRREVERSIBLE,
        ),
        "git-push" => ct(
            "This sends your latest saved work from this project up to the online copy on the server, so it's backed up and shareable.",
            "It only adds your new work to this one project's online copy. It doesn't delete anything and doesn't change your computer. If other people share this project, they'll see these changes.",
            "Nothing is sent. Your work stays only on your computer for now. Use Discuss if you'd like me to explain exactly what would go up.",
            "Your work goes up to the server.",
            REVERSIBLE,
        ),
        "force-push" => ct(
            "This overwrites the saved history of this project on the server with the copy on your computer.",
            "Any saved versions on the server that aren't also on your computer would be lost. Only this one project is affected.",
            "Nothing is sent. The server keeps its current history. Use Discuss if you'd like me to do this more safely.",
            "The server's saved history is overwritten with your computer's copy.",
            IRREVERSIBLE,
        ),
        "file-write" => {
            let target = single_file_target(command);
            let named = if target.is_empty() {
                String::new()
            } else {
                format!(" ({target})")
            };
            ct(
                &format!("This creates or changes one file or folder on your computer{named}."),
                "Only this one place on disk changes. Nothing else on your computer is touched, and it can be reversed.",
                "Nothing is written. Things stay exactly as they are now.",
                "The file is created or changed.",
                REVERSIBLE,
            )
        }
        "read" => {
            // BUG 2 fix: a READ never "makes a change". The body must say so
            // plainly — this is the line that was wrongly "This makes a change
            // on your Mac" / "read information on your mac" on the flooded cards.
            // Reads are reversible-by-definition (they change nothing), so we
            // give a REVERSIBLE claim and an honest read-shaped outcome.
            ct(
                "This looks at files or information on your computer without changing anything.",
                "Nothing on your computer changes. It only reads, so there's nothing to undo.",
                "Nothing is read. Things stay exactly as they are now.",
                "Claude reads the information it needs and carries on.",
                REVERSIBLE,
            )
        }
        _ => {
            // Generic floor — reversibility-neutral, so NO reversibility line
            // (an empty claim means the envelope omits the reversible row, never
            // shows an "unknown"). The Approve outcome is the honest generic floor.
            let why = if !intent.is_empty() {
                format!("This will: {}.", intent.to_lowercase())
            } else {
                "This makes a change on your computer.".to_string()
            };
            ct(
                &why,
                "This makes a change on your computer. Use Discuss if you'd like me to spell out exactly what changes before it runs.",
                "Nothing runs. Things stay exactly as they are now. Use Discuss if you'd like me to do this a different way.",
                "The change is made on your computer.",
                "",
            )
        }
    }
}

// ── _higher_risk ────────────────────────────────────────────────────────────
fn higher_risk(a: RiskResult, b: RiskResult) -> RiskResult {
    if risk_rank(&b.risk) > risk_rank(&a.risk) {
        return b;
    }
    if risk_rank(&b.risk) == risk_rank(&a.risk)
        && blast_rank(&b.blast_radius) > blast_rank(&a.blast_radius)
    {
        return b;
    }
    a
}

// ── _result: build + attach floor card text (mirror Python _result) ────────
fn result(
    intent: &str,
    risk: &str,
    blast: &str,
    preview: &str,
    category: &str,
    command: &str,
) -> RiskResult {
    let mut r = RiskResult::bare(intent, risk, blast, preview);
    let text = static_card_text(category, intent, command);
    r.why = text.why;
    r.whats_at_stake = text.whats_at_stake;
    r.if_denied = text.if_denied;
    // NEW CEO-card fields (not on the parity surface). `basis = "description"`
    // is the honest provenance for a deterministic template; an empty claim
    // (generic floor) leaves both blank so the envelope omits the reversible row.
    r.if_approved = text.if_approved;
    if !text.reversibility.is_empty() {
        r.reversibility_claim = text.reversibility;
        r.reversibility_basis = "description".to_string();
    }
    warn_if_banned(&r.if_approved, "if_approved");
    // Defence in depth: warn (never alter output) on banned jargon.
    warn_if_banned(&r.intent, "intent");
    warn_if_banned(&r.why, "why");
    warn_if_banned(&r.whats_at_stake, "whats_at_stake");
    warn_if_banned(&r.if_denied, "if_denied");
    warn_if_banned(&r.safer_alternative, "safer_alternative");
    r
}

// ── _classify_single_command ────────────────────────────────────────────────
fn classify_single_command(command: &str, preview: &str, cwd: Option<&str>) -> RiskResult {
    if GIT_FORCE_RE.is_match(command) {
        return result(
            "Overwrite this project's saved history on the server",
            RISK_DESTRUCTIVE,
            BLAST_REPO,
            preview,
            "force-push",
            command,
        );
    }
    if GIT_PUSH_RE.is_match(command) {
        return result(
            "Save this project up to the server",
            RISK_EXTERNAL,
            BLAST_REPO,
            preview,
            "git-push",
            command,
        );
    }
    if GIT_RESET_RE.is_match(command) {
        return result(
            "Throw away all your unsaved changes here",
            RISK_DESTRUCTIVE,
            BLAST_REPO,
            preview,
            "rm",
            command,
        );
    }
    if GIT_BRANCH_FORCE_DELETE_RE.is_match(command) {
        return result(
            "Delete a saved line of work (drops work not yet merged)",
            RISK_DESTRUCTIVE,
            BLAST_REPO,
            preview,
            "rm",
            command,
        );
    }
    if GIT_BRANCH_D_RE.is_match(command) {
        return result(
            "Delete a saved line of work",
            RISK_WRITE_LOCAL,
            BLAST_REPO,
            preview,
            "",
            command,
        );
    }

    if SSH_RE.is_match(command) {
        return result(
            "Connect to another machine",
            RISK_EXTERNAL,
            BLAST_SYSTEM,
            preview,
            "",
            command,
        );
    }

    // Specific tool patterns BEFORE generic ones (order matters).
    if LAUNCHCTL_RE.is_match(command) {
        let (verb, friendly) = friendly_launchctl_target(command);
        return result(
            &format!("{verb} {friendly}"),
            RISK_DESTRUCTIVE,
            BLAST_SYSTEM,
            preview,
            "launchctl",
            command,
        );
    }

    if DOCKER_RE.is_match(command) {
        return result(
            "Stop or remove a self-contained program (a container)",
            RISK_DESTRUCTIVE,
            BLAST_SYSTEM,
            preview,
            "docker",
            command,
        );
    }

    if PRINTER_RE.is_match(command) {
        return result(
            "Send an instruction to your 3D printer",
            RISK_EXTERNAL,
            BLAST_SYSTEM,
            preview,
            "printer",
            command,
        );
    }

    if KILL_RE.is_match(command) {
        let target = friendly_kill_target(command);
        return result(
            &format!("Stop {target}"),
            RISK_DESTRUCTIVE,
            BLAST_SYSTEM,
            preview,
            "kill",
            command,
        );
    }

    if CURL_POST_RE.is_match(command) {
        return result(
            "Send data to a service on the internet",
            RISK_EXTERNAL,
            BLAST_EXTERNAL,
            preview,
            "",
            command,
        );
    }

    if RM_RE.is_match(command) {
        let targets = rm_targets(command);
        let named = if !targets.is_empty() {
            format!(": {}", targets[0])
        } else {
            String::new()
        };
        if rm_is_recursive(command) {
            let (blast, is_system) = rm_recursive_blast(command, cwd);
            if is_system {
                return result(
                    &format!(
                        "Permanently delete a folder and everything in it on your whole computer{named}"
                    ),
                    RISK_DESTRUCTIVE,
                    BLAST_SYSTEM,
                    preview,
                    "rm-system",
                    command,
                );
            }
            return result(
                &format!("Permanently delete a folder and everything in it{named}"),
                RISK_DESTRUCTIVE,
                blast,
                preview,
                "rm",
                command,
            );
        }
        return result(
            &format!("Delete a file{named}"),
            RISK_WRITE_LOCAL,
            BLAST_FILE,
            preview,
            "",
            command,
        );
    }

    if PYTHON_SMTP_RE.is_match(command) {
        return result(
            "Send an email",
            RISK_EXTERNAL,
            BLAST_EXTERNAL,
            preview,
            "",
            command,
        );
    }

    if NPM_PUBLISH_RE.is_match(command) {
        return result(
            "Publish code for anyone to download",
            RISK_EXTERNAL,
            BLAST_EXTERNAL,
            preview,
            "",
            command,
        );
    }

    if GIT_LOCAL_RE.is_match(command) {
        return result(
            "Save or rearrange your work locally",
            RISK_WRITE_LOCAL,
            BLAST_REPO,
            preview,
            "",
            command,
        );
    }

    if FILE_VERB_RE.is_match(command) {
        if is_single_file_write(command) {
            let target = single_file_target(command);
            let named = if target.is_empty() {
                String::new()
            } else {
                format!(": {target}")
            };
            return result(
                &format!("Create or change one file{named}"),
                RISK_WRITE_LOCAL,
                BLAST_FILE,
                preview,
                "file-write",
                command,
            );
        }
        return result(
            "Change files on your computer",
            RISK_WRITE_LOCAL,
            BLAST_FILE,
            preview,
            "",
            command,
        );
    }

    if READONLY_RE.is_match(command) || GIT_READONLY_RE.is_match(command) {
        // BUG 2 fix: derive a real plain-English title for the ACTUAL read
        // command (e.g. "Count the lines in your files", 'Search your code for
        // "x"', "Check what's changed in your code") instead of the
        // uninformative "Read information on your Mac" / generic floor, and use
        // the "read" card category so the body never says "makes a change".
        let intent =
            friendly_read_intent(command).unwrap_or_else(|| "Look at files on your computer".to_string());
        return result(&intent, RISK_READONLY, BLAST_NONE, preview, "read", command);
    }

    if INSTALL_RE.is_match(command) {
        let verb_phrase = friendly_install_target(command);
        let capitalized = capitalize_first(&verb_phrase);
        return result(
            &capitalized,
            RISK_WRITE_LOCAL,
            BLAST_REPO,
            preview,
            "install",
            command,
        );
    }

    result(
        "Run a command on your computer",
        RISK_WRITE_LOCAL,
        BLAST_FILE,
        preview,
        "",
        command,
    )
}

fn capitalize_first(s: &str) -> String {
    let mut chars = s.chars();
    match chars.next() {
        Some(first) => first.to_uppercase().collect::<String>() + chars.as_str(),
        None => String::new(),
    }
}

// ── compound-command helpers (mirror _is_trivial_segment / _cwd_from_leading_cd) ──
fn is_trivial_segment(segment: &str) -> bool {
    TRIVIAL_PREFIX_RE.is_match(segment.trim())
}

fn cwd_from_leading_cd(parts: &[String], cwd: Option<&str>) -> Option<String> {
    for part in parts {
        if let Some(c) = CD_RE.captures(part) {
            let d = c.name("dir").unwrap().as_str();
            return Some(expanduser(d));
        }
        if !is_trivial_segment(part) {
            break;
        }
    }
    cwd.map(|s| s.to_string())
}

// Python: re.split(r"\s*(?:&&|\|\||;|\|)\s*", command). Compiled once.
static BASH_SPLIT_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"\s*(?:&&|\|\||;|\|)\s*").unwrap());

/// The command line a card SHOWS, and how many other substantive steps exist.
///
/// ONE path, taken whatever branch the SCORING takes. `BASH_SPLIT_RE` (the
/// scoring split) does not treat a newline as a separator, so a command whose
/// steps are separated only by newlines scored as a single command — and used
/// to have its preview built by slicing the first 120 characters off the whole
/// thing, which is "show step one" by another name. The preview segmenter has
/// always cut on newlines; routing both branches through it means the shown
/// line is chosen the same way for every command. Scoring is untouched.
fn build_preview(command: &str, cwd: Option<&str>) -> String {
    // A COMMAND THAT FITS IS SHOWN WHOLE. Nothing is chosen, nothing is elided,
    // so under-statement is impossible here BY CONSTRUCTION rather than by
    // argmax: the line on the card IS the command, byte for byte.
    //
    // WHY THIS EXISTS (review of #725, and the case the rest of this file's
    // proofs could not see). `BASH_SPLIT_RE` — the SCORING split — does not
    // treat a newline as a separator, so every newline-only command used to
    // take the `parts.len() <= 1` arm, whose preview was the whole command with
    // no candidate set and no elision at all. Routing that arm through this
    // function gave it one, and when a leading proven read TIES the later
    // dangerous step under `(risk_rank, blast_rank)` the earliest wins:
    // `ls -la⏎echo pwned > ~/.zshrc` showed both lines before and
    // `ls -la (+1 more step)` after. Seven of twenty-one constructed cases
    // regressed, and none of it was length-bounded.
    //
    // The argmax argument did not reach that arm because it is an argument
    // about a FIXED candidate set, and that arm had none. The 962-row replay
    // did not catch it because no historical card sits in that window — "zero
    // newly under-stating" was a property of the CORPUS, not of the code.
    //
    // Segmenting is a RESPONSE TO A CHAR BUDGET, so it may only happen when the
    // budget actually binds. Pinned by
    // `rv_a_newline_only_command_does_not_hide_a_write_behind_a_leading_read`.
    let whole = command.trim();
    if whole.chars().count() <= PREVIEW_CHARS {
        return whole.to_string();
    }

    let (candidates, fallback) = preview_candidates(command);
    let (src, extra_steps) = if candidates.is_empty() {
        (fallback, 0)
    } else {
        let idx = worst_preview_index(&candidates, cwd);
        (candidates[idx].clone(), candidates.len() - 1)
    };
    let mut preview = clamp_preview_disclosed(&src, PREVIEW_CHARS);
    if extra_steps > 0 {
        // The command runs MORE substantive steps than the one shown — say so,
        // so a benign step can never silently mask a later one.
        let plural = if extra_steps == 1 { "" } else { "s" };
        preview.push_str(&format!(" (+{extra_steps} more step{plural})"));
    }
    preview
}

// ── classify_bash ──────────────────────────────────────────────────────────
pub fn classify_bash(command: &str, cwd: Option<&str>) -> RiskResult {
    let parts: Vec<String> = BASH_SPLIT_RE
        .split(command)
        .map(|p| p.trim().to_string())
        .filter(|p| !p.is_empty())
        .collect();

    if parts.len() <= 1 {
        let preview = build_preview(command, cwd_from_leading_cd(&parts, cwd).as_deref());
        return classify_single_command(command, &preview, cwd);
    }

    let meaningful: Vec<String> = parts
        .iter()
        .filter(|p| !is_trivial_segment(p))
        .cloned()
        .collect();
    // The PREVIEW (what the customer may see on a card) is picked from a QUOTE-AWARE split: the scoring
    // split above is quote-blind, so a `|` inside a quoted grep pattern donated a truncated garbage
    // fragment (`grep -iE "login keychain`) as the preview on real cards (J-8 audit). Scoring behaviour
    // is unchanged — only the preview source.
    let effective_cwd = cwd_from_leading_cd(&parts, cwd);
    let effective_cwd_ref = effective_cwd.as_deref();

    let preview = build_preview(command, effective_cwd_ref);

    let to_score: Vec<String> = if !meaningful.is_empty() {
        meaningful
    } else {
        parts
    };
    let mut worst = classify_single_command(&to_score[0], &preview, effective_cwd_ref);
    for part in &to_score[1..] {
        let candidate = classify_single_command(part, &preview, effective_cwd_ref);
        worst = higher_risk(worst, candidate);
    }
    worst
}


/// The char budget for the ONE command line a card shows. Unchanged at 120 —
/// this is a phone screen, not a terminal.
pub const PREVIEW_CHARS: usize = 120;

/// The stem of the HUMAN-FACING truncation marker (spec ledger row TRUNC-1,
/// owned by this crate). Pinned as a constant so the fence test and the
/// consumers match one spelling rather than two.
pub const MORE_CHARS_MARKER_STEM: &str = "more characters not shown";

/// Clamp a card-facing command line to `budget` chars AND SAY SO when it cuts.
///
/// WHY (Wave D). `truncate_chars` cut silently, so a 120-char slice of a long pipeline rendered as a
/// short, complete, harmless-looking command. Measured on the live store, the cut landed mid-`SELECT`
/// on a `sqlite3 … | python3 -c …` that writes a file, and the card showed a bare query. A cut that
/// does not announce itself is not a shorter card, it is a wrong one.
///
/// This is the human-facing half of the convention named in
/// `owlka_vocab::truncation` — a quiet marker, not the model-facing prose one.
/// ONE-DIRECTIONAL by construction: it only ever APPENDS, so the line it
/// returns can never read as less than the line it was given.
fn clamp_preview_disclosed(s: &str, budget: usize) -> String {
    let total = s.chars().count();
    if total <= budget {
        return s.to_string();
    }
    let kept: String = s.chars().take(budget).collect();
    let missing = total - budget;
    format!("{kept}… (+{missing} {MORE_CHARS_MARKER_STEM})")
}

/// Mirror Python slicing `s[:120]` (char-based, not byte-based).
fn truncate_chars(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// The candidate segments for the command PREVIEW (substantive ones, in order) plus the fallback to
/// show when there are none. Segments come from a QUOTE-AWARE split (a separator inside `'…'`/`"…"` is
/// data; a backslash-escaped char never toggles the quote state) that keeps PIPELINES whole — `echo
/// FIRMWARE_RESTART | nc printer` is ONE step whose payload must stay visible, so `|` is NOT a cut
/// point here (triple-review). Directory/display noise (`cd`, a pipe-free `echo`) is skipped. Falls
/// back to the whole command when nothing substantive is found.
fn preview_candidates(command: &str) -> (Vec<String>, String) {
    // Quote-aware top-level split, slicing the ORIGINAL string (no byte-to-char
    // re-encoding, so non-ASCII text is preserved verbatim).
    let mut segments: Vec<&str> = Vec::new();
    let (mut in_single, mut in_double) = (false, false);
    let bytes = command.as_bytes();
    // A here-document body is DATA, exactly like a quoted string: it holds no
    // cut points, and its bytes never toggle the quote state (a lone apostrophe
    // in a JSON payload used to invert quoting for the rest of the command).
    let heredoc = heredoc_body_mask(command);
    let mut start = 0usize;
    let mut i = 0usize;
    while i < bytes.len() {
        if heredoc[i] {
            i += 1;
            continue;
        }
        let c = bytes[i];
        let mut cut = false;
        match c {
            b'\\' if !in_single => {
                i += 1; // the escaped byte never toggles quote state
            }
            b'\'' if !in_double => in_single = !in_single,
            b'"' if !in_single => in_double = !in_double,
            // `|` deliberately NOT a cut: a pipeline is one step, and cutting it
            // hid the payload half (`echo X | nc printer` previewed as `nc …`).
            b';' | b'\n' if !in_single && !in_double => cut = true,
            b'&' if !in_single && !in_double => {
                let prev = if i > 0 { bytes[i - 1] } else { b' ' };
                let next = if i + 1 < bytes.len() { bytes[i + 1] } else { b' ' };
                if prev != b'>' && next != b'>' {
                    cut = true;
                }
            }
            _ => {}
        }
        if cut {
            let seg = command[start..i].trim();
            if !seg.is_empty() {
                segments.push(seg);
            }
            start = i + 1;
        }
        i += 1;
    }
    if start <= command.len() {
        let seg = command[start..].trim();
        if !seg.is_empty() {
            segments.push(seg);
        }
    }
    // Noise = trivial (cd/export/…) or a PIPE-FREE echo/printf; an echo feeding
    // a pipeline is the payload producer and is never noise.
    //
    // …AND IT MUST BE PROVABLY INERT (Wave D). Shape alone is not enough: `echo hi > ~/.zshrc` is a
    // write, `source /tmp/setup.sh` RUNS a file, and `cd $(rm -rf /tmp/x)` deletes — all three match a
    // noise shape and all three used to vanish from the preview AND from the `(+N more steps)` count, so
    // the card neither showed them nor admitted they existed. `command_is_read_only` is the gate's own
    // predicate and FAILS SAFE: what it cannot prove is a read stays visible. Deliberately NOT applied to
    // `is_trivial_segment` itself, which is shared with SCORING — what gets carded is unchanged; only
    // what the card SHOWS moves.
    let is_noise = |s: &str| {
        (is_trivial_segment(s)
            || PREVIEW_ASSIGNMENT_ONLY_RE.is_match(s.trim())
            || (PREVIEW_NOISE_RE.is_match(s) && !s.contains('|')))
            && owlka_classifier::command_is_read_only(s)
    };
    let substantive: Vec<String> = segments
        .iter()
        .filter(|s| !is_noise(s))
        .map(|s| (*s).to_string())
        .collect();
    let fallback = segments
        .first()
        .map(|s| (*s).to_string())
        .unwrap_or_else(|| command.to_string());
    (substantive, fallback)
}

/// WHICH of the preview candidates is shown. The maximum under the classifier's
/// OWN `higher_risk` ordering (ties keep the EARLIEST, exactly as `higher_risk`
/// does), so the line on the card and the risk the card claims describe the SAME
/// step.
///
/// WHY THIS IS NOT `candidates.first()` (Wave D). It was, and that is the defect.
/// `substantive.first()` showed whatever step happened to come FIRST, so `git diff` was the whole
/// visible action of a command whose seventh step `rm -rf`'d two repository checkouts (`a real ask`,
/// live store). Measured over `investigator_command` for all 959 stored cards, 168 previews certified
/// as a PROVEN read while the command did not.
///
/// ONE-DIRECTIONAL BY CONSTRUCTION. The value returned is the ARGMAX over the
/// same `(risk_rank, blast_rank)` key `higher_risk` folds with, and index 0 —
/// the segment the old rule showed — is always one of the candidates. So the
/// segment now shown ranks at or above the one shown before, for every input.
/// A strict `>` keeps the EARLIEST on a tie, matching `higher_risk`, so a
/// command whose steps rank equally previews exactly as it did.
///
/// It also makes the card COHERENT: the risk `classify_bash` reports is the
/// maximum over the segments, and now the line shown is a segment carrying that
/// maximum, rather than a different, milder step.
fn worst_preview_index(candidates: &[String], cwd: Option<&str>) -> usize {
    let rank_of = |seg: &str| {
        // The segment is its own preview here: only `risk`/`blast_radius` are
        // read, and passing the segment avoids building a throwaway string.
        let r = classify_single_command(seg, seg, cwd);
        // THIRD COMPONENT: a segment that is NOT PROVABLY A READ outranks one
        // that is, but ONLY as a tie-break on equal (risk, blast).
        //
        // WHY (review of #725). `classify_single_command` scores
        // `echo x > ~/.zshrc`, `printf k > ~/.ssh/authorized_keys`, `touch
        // ~/.claude/kill_switch` and `chmod 777 ~/.ssh` as read-only/none. So
        // the risk ordinal TIES them with a leading `ls -la`, the earliest wins,
        // and the write vanishes from the card — neutralising the inertness gate
        // at the ranking stage for exactly the class it was written for.
        //
        // That mis-scoring is a real hole with card-level consequences on main
        // too (`ls -la⏎printf 'k' > ~/.ssh/authorized_keys` cards as "List files
        // in a folder") and it is NOT fixed here — fixing it moves what gets
        // CARDED, which this change must not do. This tie-break fixes the
        // PREVIEW consequence only, using the same fail-safe predicate as the
        // inertness gate so the two cannot drift.
        //
        // IT IS A TIE-BREAK AND NOT A PRIMARY KEY ON PURPOSE: as the LAST
        // component it can only ever choose between segments the old key rated
        // EQUAL, so the chosen segment's (risk, blast) is still the maximum and
        // the by-construction argument above survives intact. As a primary key
        // it could pick a (0,0) non-read over a (3,2) read, which would be a
        // second, unproven claim.
        let not_provably_read = u8::from(!owlka_classifier::command_is_read_only(seg));
        (risk_rank(&r.risk), blast_rank(&r.blast_radius), not_provably_read)
    };
    let mut best = 0usize;
    let mut best_rank = rank_of(&candidates[0]);
    for (i, candidate) in candidates.iter().enumerate().skip(1) {
        let rank = rank_of(candidate);
        if rank > best_rank {
            best = i;
            best_rank = rank;
        }
    }
    best
}

/// Bytes of `command` that sit inside a HERE-DOCUMENT body (the opener line and
/// its terminator included), so the preview segmenter can treat them as DATA.
///
/// WHY (Wave D). The segmenter cuts on newlines, and a heredoc body is newline-delimited data. It was
/// therefore shredded into "segments" that are not commands at all. Two live rows show both directions
/// of the harm: a JSON heredoc contributed the segment `{`, and a heredoc listing dangerous strings as
/// TEST FIXTURE DATA contributed `for c in "git push --force origin main" "rm -rf /" …`. Under the old
/// first-segment rule this mostly stayed hidden; ranking the segments surfaced it immediately, because
/// a body line can be scored — and shown — as though it were the action.
///
/// This is the same principle the quote-awareness above already encodes: text
/// the shell treats as data is never a cut point, and never a step.
///
/// Deliberately conservative. An unterminated heredoc swallows the rest of the
/// command, which is what the shell does too, and errs toward showing MORE of
/// the opening command rather than a fragment of its payload.
fn heredoc_body_mask(command: &str) -> Vec<bool> {
    let mut mask = vec![false; command.len()];
    // (delimiter, strip-leading-tabs) in the order the openers appeared.
    let mut pending: std::collections::VecDeque<(String, bool)> = std::collections::VecDeque::new();
    let mut i = 0usize;
    while i <= command.len() {
        let eol = command[i..].find('\n').map(|k| i + k).unwrap_or(command.len());
        let line = &command[i..eol];
        if let Some((delim, strip)) = pending.front().cloned() {
            for m in mask.iter_mut().take(eol).skip(i) {
                *m = true;
            }
            let candidate = if strip { line.trim_start_matches('\t') } else { line };
            if candidate.trim_end() == delim {
                pending.pop_front();
            }
            if eol < command.len() && !pending.is_empty() {
                mask[eol] = true;
            }
        } else {
            scan_line_for_heredoc_openers(line, &mut pending);
            // The opener line and its body are ONE command; keep them joined.
            if eol < command.len() && !pending.is_empty() {
                mask[eol] = true;
            }
        }
        if eol >= command.len() {
            break;
        }
        i = eol + 1;
    }
    mask
}

/// Record every `<<DELIM` / `<<'DELIM'` / `<<-DELIM` opener on one line. `<<<`
/// is a here-STRING (no body) and is skipped; a `<<` inside quotes is data.
///
/// COMMAND SUBSTITUTION RESETS THE QUOTE STATE, and missing that was a live
/// defect: `gh pr edit 228 --body "$(cat <<'EOF'` opens a heredoc INSIDE a
/// double-quoted `$(…)`. Reading the `<<` as quoted data left the PR body
/// unmasked, and the body then shredded into seventeen "steps" of English prose
/// — one of which scored destructive and became the line the card showed. Inside
/// `$(`, `"` and `'` start afresh exactly as the shell does; the outer state is
/// restored at the matching `)`.
fn scan_line_for_heredoc_openers(
    line: &str,
    pending: &mut std::collections::VecDeque<(String, bool)>,
) {
    let b = line.as_bytes();
    let (mut in_single, mut in_double) = (false, false);
    let mut subst: Vec<(bool, bool)> = Vec::new();
    let mut i = 0usize;
    while i < b.len() {
        match b[i] {
            b'\\' if !in_single => {
                i += 2;
                continue;
            }
            b'$' if !in_single && i + 1 < b.len() && b[i + 1] == b'(' => {
                subst.push((in_single, in_double));
                in_single = false;
                in_double = false;
                i += 2;
                continue;
            }
            b')' if !in_single && !in_double && !subst.is_empty() => {
                let (s, d) = subst.pop().unwrap();
                in_single = s;
                in_double = d;
            }
            b'\'' if !in_double => in_single = !in_single,
            b'"' if !in_single => in_double = !in_double,
            b'<' if !in_single && !in_double && i + 1 < b.len() && b[i + 1] == b'<' => {
                let mut j = i + 2;
                if j < b.len() && b[j] == b'<' {
                    i = j + 1; // here-STRING: no body
                    continue;
                }
                let strip = j < b.len() && b[j] == b'-';
                if strip {
                    j += 1;
                }
                while j < b.len() && (b[j] == b' ' || b[j] == b'\t') {
                    j += 1;
                }
                let quote = if j < b.len() && (b[j] == b'\'' || b[j] == b'"') {
                    let q = b[j];
                    j += 1;
                    Some(q)
                } else {
                    None
                };
                let start = j;
                while j < b.len() {
                    let c = b[j];
                    let done = match quote {
                        Some(q) => c == q,
                        None => !(c.is_ascii_alphanumeric() || c == b'_' || c == b'.' || c == b'-'),
                    };
                    if done {
                        break;
                    }
                    j += 1;
                }
                let delim = &line[start..j];
                if !delim.is_empty() {
                    pending.push_back((delim.to_string(), strip));
                }
                i = if quote.is_some() { j + 1 } else { j };
                continue;
            }
            _ => {}
        }
        i += 1;
    }
}

/// Display-noise leading commands skipped when picking the preview segment (in
/// ADDITION to `TRIVIAL_PREFIX_RE`, which is shared with scoring and unchanged).
static PREVIEW_NOISE_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"^(?:echo|printf)\b").unwrap());

/// A segment that is NOTHING BUT shell variable assignments (`DB=~/x.sqlite3`,
/// `S=/tmp/scratch B=/Applications/…`). It sets a name and runs no verb, so it
/// is display noise in the same class as `cd` — and it was being shown as the
/// card's entire action, which tells the reader nothing whatever about what the
/// command does. `VAR=value some_command` does NOT match: the trailing verb is
/// the action and must stay visible. Elision is still gated on the segment
/// being PROVABLY read-only, so `X=$(rm -rf /tmp/y)` is never hidden.
static PREVIEW_ASSIGNMENT_ONLY_RE: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r"^(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s*)+$").unwrap()
});

// ── classify_mcp ────────────────────────────────────────────────────────────
fn classify_mcp(tool_name: &str, tool_input: &Value) -> RiskResult {
    let preview = python_repr_preview(tool_input);
    let mk = |intent: &str, risk: &str, blast: &str| {
        RiskResult::bare(intent, risk, blast, preview.clone())
    };

    if tool_name.contains("Gmail") {
        if tool_name.contains("create_draft") {
            return mk("Create an email draft in Gmail", RISK_EXTERNAL, BLAST_EXTERNAL);
        }
        if tool_name.contains("send") {
            return mk("Send an email via Gmail", RISK_EXTERNAL, BLAST_EXTERNAL);
        }
        if tool_name.contains("search") || tool_name.contains("list") || tool_name.contains("get") {
            return mk("Read emails in Gmail", RISK_READONLY, BLAST_NONE);
        }
        return mk("Access Gmail", RISK_EXTERNAL, BLAST_EXTERNAL);
    }

    if tool_name.contains("Google_Calendar") {
        if tool_name.contains("create") || tool_name.contains("update") || tool_name.contains("delete") {
            return mk("Modify your Google Calendar", RISK_EXTERNAL, BLAST_EXTERNAL);
        }
        return mk("Read your Google Calendar", RISK_READONLY, BLAST_NONE);
    }

    if tool_name.contains("Google_Drive") {
        return mk("Access Google Drive", RISK_EXTERNAL, BLAST_EXTERNAL);
    }

    if tool_name.contains("Slack") {
        if tool_name.contains("send") || tool_name.contains("post") {
            return mk("Send a Slack message", RISK_EXTERNAL, BLAST_EXTERNAL);
        }
        return mk("Read Slack", RISK_READONLY, BLAST_NONE);
    }

    if tool_name.contains("Gamma") {
        if tool_name.contains("generate") {
            return mk("Generate a presentation in Gamma", RISK_EXTERNAL, BLAST_EXTERNAL);
        }
        return mk("Access Gamma", RISK_READONLY, BLAST_NONE);
    }

    if tool_name.contains("Databricks") {
        if tool_name.contains("execute_sql") && !tool_name.contains("read_only") {
            return mk("Run a write query on Databricks", RISK_EXTERNAL, BLAST_SYSTEM);
        }
        return mk("Query Databricks (read-only)", RISK_READONLY, BLAST_NONE);
    }

    if tool_name.contains("firecrawl") {
        return mk("Crawl or scrape a website", RISK_READONLY, BLAST_NONE);
    }

    if tool_name.contains("playwright") || tool_name.contains("chrome-devtools") {
        if tool_name.contains("navigate") {
            let url = tool_input
                .get("url")
                .and_then(|v| v.as_str())
                .unwrap_or("");
            return mk(
                &format!("Open a web page: {}", truncate_chars(url, 60)),
                RISK_READONLY,
                BLAST_NONE,
            );
        }
        if tool_name.contains("click") || tool_name.contains("fill") || tool_name.contains("type") {
            return mk("Interact with a web page", RISK_WRITE_LOCAL, BLAST_NONE);
        }
        return mk("Control a browser", RISK_READONLY, BLAST_NONE);
    }

    if tool_name.contains("perplexity") {
        return mk("Search the web via Perplexity", RISK_READONLY, BLAST_NONE);
    }

    if tool_name.contains("memory") {
        if tool_name.contains("search") {
            return mk("Search Claude's memory", RISK_READONLY, BLAST_NONE);
        }
        return mk("Access Claude's memory", RISK_WRITE_LOCAL, BLAST_FILE);
    }

    if tool_name.contains("filesystem") {
        return mk("Access local files", RISK_WRITE_LOCAL, BLAST_FILE);
    }

    if tool_name.contains("sequential-thinking") {
        return mk("Think through a problem step-by-step", RISK_READONLY, BLAST_NONE);
    }

    if tool_name.contains("context7") {
        return mk("Look up library documentation", RISK_READONLY, BLAST_NONE);
    }

    if tool_name.contains("serena") {
        return mk("Analyse code structure", RISK_READONLY, BLAST_NONE);
    }

    if tool_name.contains("github") {
        if tool_name.contains("create") || tool_name.contains("update") || tool_name.contains("merge") {
            return mk("Modify a GitHub repo/PR/issue", RISK_EXTERNAL, BLAST_REPO);
        }
        return mk("Read from GitHub", RISK_READONLY, BLAST_NONE);
    }

    mk(&format!("Use {tool_name}"), RISK_WRITE_LOCAL, BLAST_FILE)
}

/// Mirror Python `str(dict)[:120]` for the MCP/control-tool preview field.
/// Python renders a dict with `repr`-quoted keys/values and `: ` / `, `
/// separators, INSERTION-ordered. This requires serde_json's `preserve_order`
/// feature (enabled in Cargo.toml for exactly this reason); without it the
/// Map sorts keys and multi-key previews diverge. We render the Python
/// `repr` form to match the golden fixtures byte-for-byte.
fn python_repr_preview(value: &Value) -> String {
    let full = python_repr(value);
    truncate_chars(&full, 120)
}

fn python_repr(value: &Value) -> String {
    match value {
        Value::Null => "None".to_string(),
        Value::Bool(b) => {
            if *b {
                "True".to_string()
            } else {
                "False".to_string()
            }
        }
        Value::Number(n) => n.to_string(),
        Value::String(s) => python_repr_str(s),
        Value::Array(arr) => {
            let inner: Vec<String> = arr.iter().map(python_repr).collect();
            format!("[{}]", inner.join(", "))
        }
        Value::Object(map) => {
            let inner: Vec<String> = map
                .iter()
                .map(|(k, v)| format!("{}: {}", python_repr_str(k), python_repr(v)))
                .collect();
            format!("{{{}}}", inner.join(", "))
        }
    }
}

/// Faithful port of CPython `repr(str)` for the preview field. Quote choice:
/// single quotes by default; if the string contains a single quote but NO
/// double quote, wrap in double quotes (and then single quotes are NOT
/// escaped). The chosen quote and backslash are escaped; control characters
/// follow CPython's rules (`\t`, `\n`, `\r`, then `\xNN` for other C0/C1,
/// `\u{NNNN}` is left as the literal char for printable Unicode — matching
/// Python 3 which keeps printable non-ASCII verbatim in repr).
fn python_repr_str(s: &str) -> String {
    let has_single = s.contains('\'');
    let has_double = s.contains('"');
    let quote = if has_single && !has_double { '"' } else { '\'' };
    let mut out = String::with_capacity(s.len() + 2);
    out.push(quote);
    for c in s.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\t' => out.push_str("\\t"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            // Non-printable codepoints < 0x100 → \xNN: the C0 controls
            // (< 0x20), DEL (0x7f), and the C1 controls (0x80..=0x9f) plus
            // NBSP (0xa0) and SOFT HYPHEN (0xad), which CPython repr escapes.
            c if (c as u32) < 0x20
                || (c as u32) == 0x7f
                || (0x80..=0x9f).contains(&(c as u32))
                || (c as u32) == 0xa0
                || (c as u32) == 0xad =>
            {
                out.push_str(&format!("\\x{:02x}", c as u32));
            }
            // Common non-printable Unicode CPython repr escapes as \uNNNN:
            // zero-width space, line/paragraph separators, and the other
            // zero-width format controls. (Full Unicode printability would
            // need the unicode_categories table; this covers the chars that
            // realistically appear in tool-input preview text. Exotic
            // printable-by-category codepoints stay literal, matching Python.)
            c if matches!(
                c as u32,
                0x200b | 0x200c | 0x200d | 0x2028 | 0x2029 | 0x2060 | 0xfeff
            ) =>
            {
                out.push_str(&format!("\\u{:04x}", c as u32));
            }
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

// ── _preferred_headline ─────────────────────────────────────────────────────
const REVIEWER_INTENT_KEYS: &[&str] = &["_reviewer_intent", "reviewerPlainEnglish", "reviewer_intent"];

fn preferred_headline(tool_input: &Value) -> String {
    for k in REVIEWER_INTENT_KEYS {
        if let Some(Value::String(v)) = tool_input.get(*k) {
            if !v.trim().is_empty() {
                return v.trim().to_string();
            }
        }
    }
    if let Some(Value::String(desc)) = tool_input.get("description") {
        if !desc.trim().is_empty() {
            return desc.trim().to_string();
        }
    }
    String::new()
}

/// Runtime-flag name gating whether the Rust classifier is the ACTIVE card
/// brain. WAVE-5 ships the classifier available-but-not-default: the
/// production card path is UNCHANGED until this is proven on device. A future
/// cutover wave flips the default; until then a caller opts in explicitly.
pub const RUST_CLASSIFIER_FLAG: &str = "OWLKA_RUST_CLASSIFIER";

/// The native Rust risk classifier gate. RUST-ONLY: default ON (the app always
/// classifies cards with the native Rust classifier). An explicit
/// `OWLKA_RUST_CLASSIFIER` (truthy OR falsy) still wins, so the default is
/// overridable for an A/B check.
pub fn rust_classifier_enabled() -> bool {
    match std::env::var(RUST_CLASSIFIER_FLAG) {
        Ok(v) if !v.trim().is_empty() => is_truthy_flag(&v),
        // Env unset/blank: ON (RUST-ONLY).
        _ => true,
    }
}

/// Truthiness rule for `OWLKA_RUST_CLASSIFIER` (1/true/yes/on, case-insensitive).
fn is_truthy_flag(v: &str) -> bool {
    matches!(
        v.trim().to_ascii_lowercase().as_str(),
        "1" | "true" | "yes" | "on"
    )
}

/// Flag-gated entry: returns `Some(RiskResult)` ONLY when the Rust classifier
/// is enabled via `OWLKA_RUST_CLASSIFIER=1`, else `None` so the caller keeps
/// the existing (Python conv) path. This is the single, documented cutover
/// seam — the library `classify_tool` itself is always callable (tests,
/// parity capture, the isolated Gate-1 brain), but the PRODUCTION card path
/// only adopts it through this gate.
pub fn classify_tool_if_enabled(tool_name: &str, tool_input: &Value) -> Option<RiskResult> {
    if rust_classifier_enabled() {
        Some(classify_tool(tool_name, tool_input))
    } else {
        None
    }
}

// ── classify_tool (the public entry point) ─────────────────────────────────
pub fn classify_tool(tool_name: &str, tool_input: &Value) -> RiskResult {
    let empty = Value::Object(Map::new());
    let tool_input = if tool_input.is_object() {
        tool_input
    } else {
        &empty
    };

    let preferred = preferred_headline(tool_input);

    if tool_name == "Bash" {
        let command = tool_input
            .get("command")
            .and_then(|v| v.as_str())
            .unwrap_or("");
        let cwd = tool_input.get("cwd").and_then(|v| v.as_str());
        let mut r = classify_bash(command, cwd);
        if !preferred.is_empty() {
            r.intent = preferred;
            warn_if_banned(&r.intent, "intent");
        }
        return r;
    }

    if tool_name == "Edit" || tool_name == "Write" {
        let path = tool_input
            .get("file_path")
            .and_then(|v| v.as_str())
            .unwrap_or("unknown");
        let short_path = if path.contains('/') {
            path.rsplit('/').next().unwrap_or(path)
        } else {
            path
        };
        let verb = if tool_name == "Write" {
            "Create or change"
        } else {
            "Change"
        };
        let mut r = RiskResult::bare(
            format!("{verb} the file {short_path}"),
            RISK_WRITE_LOCAL,
            BLAST_FILE,
            truncate_chars(path, 120),
        );
        // NOTE: Python builds `why` as f"This {verb.lower()}s one file..."
        // For Write, verb.lower() == "create or change", giving the literal
        // "This create or changes one file..." (a known Python phrasing
        // quirk). We reproduce it exactly for parity.
        r.why = format!("This {}s one file on your computer: {short_path}.", verb.to_lowercase());
        r.whats_at_stake =
            "Only this one file changes. Nothing else on your computer is touched.".to_string();
        r.if_denied = "Nothing is written. The file stays exactly as it is now.".to_string();
        // NEW CEO-card fields (off the parity surface): a single-file edit is
        // reversible local work.
        r.if_approved = "The file is created or changed.".to_string();
        r.reversibility_claim = REVERSIBLE.to_string();
        r.reversibility_basis = "description".to_string();
        if !preferred.is_empty() {
            r.intent = preferred;
            warn_if_banned(&r.intent, "intent");
        }
        return r;
    }

    if tool_name == "Read" {
        let path = tool_input
            .get("file_path")
            .and_then(|v| v.as_str())
            .unwrap_or("unknown");
        let short_path = if path.contains('/') {
            path.rsplit('/').next().unwrap_or(path)
        } else {
            path
        };
        let mut r = RiskResult::bare(
            format!("Read file: {short_path}"),
            RISK_READONLY,
            BLAST_NONE,
            truncate_chars(path, 120),
        );
        // NEW CEO-card fields ONLY (off the parity surface). The parity-locked
        // trio (why/whats_at_stake/if_denied) stays EMPTY for Read exactly as
        // before — `to_dict()` (the golden-pinned shape) must not gain keys.
        // The producer surfaces if_approved/if_denied as the button outcome
        // labels; for a read, if_denied is left to the producer's safe default.
        r.if_approved = "I read the file.".to_string();
        return r;
    }

    if tool_name == "Glob" || tool_name == "Grep" {
        return RiskResult::bare(
            "Search the codebase",
            RISK_READONLY,
            BLAST_NONE,
            python_repr_preview(tool_input),
        );
    }

    if tool_name == "WebFetch" || tool_name == "WebSearch" {
        return RiskResult::bare(
            "Fetch data from the web",
            RISK_READONLY,
            BLAST_NONE,
            python_repr_preview(tool_input),
        );
    }

    if tool_name.starts_with("mcp__") {
        return classify_mcp(tool_name, tool_input);
    }

    if tool_name == "CronCreate" || tool_name == "CronDelete" {
        return RiskResult::bare(
            "Modify a scheduled task",
            RISK_WRITE_LOCAL,
            BLAST_SYSTEM,
            python_repr_preview(tool_input),
        );
    }

    if tool_name == "RemoteTrigger" {
        return RiskResult::bare(
            "Trigger a remote agent",
            RISK_EXTERNAL,
            BLAST_SYSTEM,
            python_repr_preview(tool_input),
        );
    }

    RiskResult::bare(format!("Use {tool_name}"), RISK_WRITE_LOCAL, BLAST_FILE, "")
}

// ── Destructive-action explainer (git inspection etc.) ─────────────────────
/// Deterministic destructive-command explainer. Mirror of Python
/// `build_destructive_explainer`. Returns a map with keys
/// `whats_at_stake` / `safer_alternative` / `if_denied`, empty if no
/// pattern matches. Git probes run via the `git` CLI with a 1s timeout and
/// return "" on any error (never panics) — same as the Python `_run_git`.
pub fn build_destructive_explainer(command: &str, cwd: Option<&str>) -> BTreeMap<String, String> {
    // Mirror Python `cwd = cwd or os.getcwd()` (empty string is falsy).
    let cwd_owned = resolve_base(cwd);
    let cwd = cwd_owned.as_str();

    // Order mirrors _DESTRUCTIVE_EXPLAINERS exactly.
    if GIT_FORCE_RE.is_match(command) {
        return finalize(explain_git_force_push(command, cwd));
    }
    if GIT_RESET_RE.is_match(command) {
        return finalize(explain_git_reset_hard(command, cwd));
    }
    if GIT_BRANCH_D_RE.is_match(command) {
        return finalize(explain_git_branch_delete(command, cwd));
    }
    if LAUNCHCTL_RE.is_match(command) {
        return finalize(explain_launchctl(command));
    }
    if DOCKER_RE.is_match(command) {
        return finalize(explain_docker());
    }
    if PRINTER_RE.is_match(command) {
        return finalize(explain_printer());
    }
    if KILL_RE.is_match(command) {
        return finalize(explain_kill(command));
    }
    // Python: two rm patterns r"\brm\s+-[A-Za-z]*r[A-Za-z]*f" and the f/r form.
    if EXPLAIN_RM_RF_A.is_match(command) || EXPLAIN_RM_RF_B.is_match(command) {
        return finalize(explain_rm_recursive(command, cwd));
    }
    BTreeMap::new()
}

// The two `rm -rf` explainer patterns (compiled once). Mirror the Python
// `_DESTRUCTIVE_EXPLAINERS` rm rows.
static EXPLAIN_RM_RF_A: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"\brm\s+-[A-Za-z]*r[A-Za-z]*f").unwrap());
static EXPLAIN_RM_RF_B: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"\brm\s+-[A-Za-z]*f[A-Za-z]*r").unwrap());

fn finalize(map: BTreeMap<String, String>) -> BTreeMap<String, String> {
    for (k, v) in &map {
        warn_if_banned(v, &format!("explainer:{k}"));
    }
    map
}

/// Hard wall-clock cap on every git probe — mirrors Python `_run_git`'s
/// `timeout=1.0`. A destructive explainer must NEVER block the approval-card
/// path on a hung git (broken `.git/index.lock`, a network-mounted repo, a
/// pager-spawning config). On timeout / any error we return "" — same
/// conservative "always produce something renderable" contract as Python.
const GIT_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(1);

fn run_git(args: &[&str], cwd: &str) -> String {
    use std::io::Read;
    use std::process::{Command, Stdio};

    // Output cap: every call site is a small, bounded git query (status
    // --porcelain, log --oneline -5, rev-parse, stash list). We still cap the
    // captured bytes so a pathological repo can't balloon memory, and — more
    // importantly — we DRAIN stdout on a dedicated thread so git is never
    // blocked on a full pipe buffer while we wait for exit (the classic
    // wait-then-read deadlock for >64KB output).
    const MAX_GIT_OUTPUT: usize = 256 * 1024;

    let mut child = match owlka_spawn::cmd("git")
        .arg("-C")
        .arg(cwd)
        .args(args)
        // GIT_TERMINAL_PROMPT=0 stops git ever blocking on a credential
        // prompt (which would otherwise hang past the kill, waiting on a tty).
        .env("GIT_TERMINAL_PROMPT", "0")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
    {
        Ok(c) => c,
        Err(_) => return String::new(),
    };

    // Drain stdout concurrently so the child never blocks on pipe backpressure
    // (which would defeat the timeout). The reader returns the captured bytes.
    let stdout = child.stdout.take();
    let reader = std::thread::spawn(move || {
        let mut buf = Vec::with_capacity(8 * 1024);
        if let Some(out) = stdout {
            let _ = out.take(MAX_GIT_OUTPUT as u64).read_to_end(&mut buf);
        }
        buf
    });

    let deadline = std::time::Instant::now() + GIT_TIMEOUT;
    loop {
        match child.try_wait() {
            Ok(Some(status)) => {
                // Join the drain thread (it ends when the pipe closes on exit).
                let bytes = reader.join().unwrap_or_default();
                if !status.success() {
                    return String::new();
                }
                return String::from_utf8_lossy(&bytes).into_owned();
            }
            Ok(None) => {
                if std::time::Instant::now() >= deadline {
                    // Timed out — kill and abandon. Reap + join the reader in
                    // the background so we never block on the zombie or the
                    // drain thread; return empty (conservative).
                    let _ = child.kill();
                    std::thread::spawn(move || {
                        let _ = child.wait();
                        let _ = reader.join();
                    });
                    return String::new();
                }
                std::thread::sleep(std::time::Duration::from_millis(10));
            }
            Err(_) => {
                let _ = reader.join();
                return String::new();
            }
        }
    }
}

fn porcelain_status_word(code: &str) -> String {
    match code {
        " M" | "M " | "MM" => "changed",
        " D" | "D " => "deleted",
        "??" | "A " => "new file",
        "R " => "renamed",
        "C " => "copied",
        "UU" => "needs merging",
        _ => {
            let stripped = code.trim();
            if stripped.is_empty() {
                return "changed".to_string();
            }
            return stripped.to_string();
        }
    }
    .to_string()
}

fn git_status_lines(cwd: &str) -> Vec<(String, String)> {
    let out = run_git(&["status", "--porcelain=v1"], cwd);
    let mut lines = Vec::new();
    for line in out.lines() {
        if line.chars().count() < 4 {
            continue;
        }
        let code: String = line.chars().take(2).collect();
        let path: String = line.chars().skip(3).collect();
        lines.push((porcelain_status_word(&code), path));
    }
    lines
}

fn git_unpushed_commits(cwd: &str) -> Vec<String> {
    let out = run_git(&["log", "--oneline", "@{upstream}..HEAD"], cwd);
    if out.is_empty() {
        return Vec::new();
    }
    out.lines()
        .map(|l| l.trim().to_string())
        .filter(|l| !l.is_empty())
        .collect()
}

fn git_stash_count(cwd: &str) -> usize {
    let out = run_git(&["stash", "list"], cwd);
    out.lines().filter(|l| !l.trim().is_empty()).count()
}

fn explain_git_reset_hard(_command: &str, cwd: &str) -> BTreeMap<String, String> {
    let files = git_status_lines(cwd);
    let unpushed = git_unpushed_commits(cwd);
    let stashes = git_stash_count(cwd);
    let mut parts: Vec<String> = Vec::new();
    if !files.is_empty() {
        let head = &files[..files.len().min(8)];
        let mut body = head
            .iter()
            .map(|(word, path)| format!("  \u{2022} {word}: {path}"))
            .collect::<Vec<_>>()
            .join("\n");
        if files.len() > 8 {
            body += &format!("\n  \u{2026}and {} more", files.len() - 8);
        }
        parts.push(format!(
            "{} unsaved file(s) would be thrown away:\n{}",
            files.len(),
            body
        ));
    }
    if !unpushed.is_empty() {
        let head_c = &unpushed[..unpushed.len().min(5)];
        let mut body = head_c
            .iter()
            .map(|c| format!("  \u{2022} {c}"))
            .collect::<Vec<_>>()
            .join("\n");
        if unpushed.len() > 5 {
            body += &format!("\n  \u{2026}and {} more", unpushed.len() - 5);
        }
        parts.push(format!(
            "{} saved change(s) here but not yet on the server:\n{}",
            unpushed.len(),
            body
        ));
    }
    let whats = if parts.is_empty() {
        "Nothing \u{2014} there are no unsaved changes here and everything is already on the server."
            .to_string()
    } else {
        let mut w = parts.join("\n\n");
        if stashes > 0 {
            w += &format!(
                "\n\n(You also have {stashes} set(s) of changes put aside; those are safe and won't be touched.)"
            );
        }
        w
    };
    let mut m = BTreeMap::new();
    m.insert("whats_at_stake".to_string(), whats);
    m.insert(
        "safer_alternative".to_string(),
        "Put the changes aside first so they stay recoverable for at least 30 days, instead of throwing them away outright.".to_string(),
    );
    m.insert(
        "if_denied".to_string(),
        "Nothing runs. The whole command is cancelled. Your work stays exactly as it is now. Use Discuss if you'd like me to put the changes aside first instead, or run only part of it.".to_string(),
    );
    m
}

fn explain_git_force_push(_command: &str, cwd: &str) -> BTreeMap<String, String> {
    let branch_out = run_git(&["rev-parse", "--abbrev-ref", "HEAD"], cwd)
        .trim()
        .to_string();
    let remote_log: Vec<String> = run_git(&["log", "--oneline", "-5", "@{upstream}"], cwd)
        .lines()
        .map(|s| s.to_string())
        .collect();
    let mut parts: Vec<String> = Vec::new();
    if !branch_out.is_empty() {
        parts.push(format!("Line of work being overwritten: {branch_out}"));
    }
    if !remote_log.is_empty() {
        let body = remote_log[..remote_log.len().min(5)]
            .iter()
            .map(|c| format!("  \u{2022} {}", c.trim()))
            .collect::<Vec<_>>()
            .join("\n");
        parts.push(format!(
            "Up to 5 most recent saved versions on the server (these may be lost if the copy on your computer doesn't already include them):\n{body}"
        ));
    }
    let whats = if parts.is_empty() {
        "The saved history on the server would be overwritten with the copy on your computer.".to_string()
    } else {
        parts.join("\n\n")
    };
    let mut m = BTreeMap::new();
    m.insert("whats_at_stake".to_string(), whats);
    m.insert(
        "safer_alternative".to_string(),
        "Use the safer overwrite that refuses to run if someone else has saved work to the server since you last checked.".to_string(),
    );
    m.insert(
        "if_denied".to_string(),
        "Nothing is sent. The server keeps its current history. Use Discuss if you'd like me to do this the safer way, or line up your changes on top of the server's first.".to_string(),
    );
    m
}

fn explain_git_branch_delete(command: &str, cwd: &str) -> BTreeMap<String, String> {
    let mut name = "(name not found)".to_string();
    let tokens = shlex_tokens(command);
    for (i, tok) in tokens.iter().enumerate() {
        if (tok == "-d" || tok == "-D") && i + 1 < tokens.len() {
            let cand = &tokens[i + 1];
            if !cand.is_empty() && !cand.starts_with('-') {
                name = cand.clone();
                break;
            }
        }
    }
    let mut unmerged: Vec<String> = Vec::new();
    if name != "(name not found)" {
        let main_log = run_git(&["log", "--oneline", &format!("main..{name}")], cwd);
        let log_out = if !main_log.is_empty() {
            main_log
        } else {
            run_git(&["log", "--oneline", &format!("master..{name}")], cwd)
        };
        unmerged = log_out
            .lines()
            .map(|l| l.trim().to_string())
            .filter(|l| !l.is_empty())
            .collect();
    }
    let mut parts: Vec<String> = vec![format!("Line of work: {name}")];
    if !unmerged.is_empty() {
        let mut body = unmerged[..unmerged.len().min(5)]
            .iter()
            .map(|c| format!("  \u{2022} {c}"))
            .collect::<Vec<_>>()
            .join("\n");
        if unmerged.len() > 5 {
            body += &format!("\n  \u{2026}and {} more", unmerged.len() - 5);
        }
        parts.push(format!(
            "{} saved change(s) here are not yet in the main line of work:\n{}",
            unmerged.len(),
            body
        ));
    } else {
        parts.push("Nothing here is unmerged \u{2014} this is safe to delete.".to_string());
    }
    let mut m = BTreeMap::new();
    m.insert("whats_at_stake".to_string(), parts.join("\n\n"));
    m.insert(
        "safer_alternative".to_string(),
        "Use the safer delete that refuses to run when there's work here that isn't saved into the main line yet, so you can't lose it by accident.".to_string(),
    );
    m.insert(
        "if_denied".to_string(),
        "Nothing runs. This line of work stays. Use Discuss if you'd like me to merge it into the main line first, or save it to the server for safekeeping.".to_string(),
    );
    m
}

fn explain_launchctl(command: &str) -> BTreeMap<String, String> {
    let (verb, friendly) = friendly_launchctl_target(command);
    let action = verb.to_lowercase();
    let friendly_cap = capitalize_first(&friendly);
    let mut m = BTreeMap::new();
    m.insert(
        "whats_at_stake".to_string(),
        format!(
            "This will {action} {friendly}. Only that one helper is affected. While it restarts it pauses for a moment, then comes back. Nothing else on your Mac changes."
        ),
    );
    m.insert(
        "safer_alternative".to_string(),
        "If you're unsure, ask me to check whether the helper is healthy first, before changing it.".to_string(),
    );
    m.insert(
        "if_denied".to_string(),
        format!(
            "Nothing runs. {friendly_cap} stays exactly as it is now. Use Discuss if you'd like me to explain why it needs this first."
        ),
    );
    m
}

fn explain_kill(command: &str) -> BTreeMap<String, String> {
    let target = friendly_kill_target(command);
    let mut m = BTreeMap::new();
    m.insert(
        "whats_at_stake".to_string(),
        format!(
            "This stops {target} straight away. It loses anything it hadn't saved. If it's set to restart on its own, it will come back."
        ),
    );
    m.insert(
        "safer_alternative".to_string(),
        "Ask me to stop it the gentle way (letting it finish what it's doing first), instead of forcing it.".to_string(),
    );
    m.insert(
        "if_denied".to_string(),
        "Nothing runs. The program keeps running as normal. Use Discuss if you'd like me to stop it a gentler way.".to_string(),
    );
    m
}

fn explain_printer() -> BTreeMap<String, String> {
    let mut m = BTreeMap::new();
    m.insert(
        "whats_at_stake".to_string(),
        "The printer acts on this straight away. If a print is running, the wrong instruction could ruin it or move the print head unexpectedly.".to_string(),
    );
    m.insert(
        "safer_alternative".to_string(),
        "Ask me to check the printer's status first, so we only send this when it's safe.".to_string(),
    );
    m.insert(
        "if_denied".to_string(),
        "Nothing is sent. The printer carries on exactly as it is. Use Discuss if you'd like me to check its status first.".to_string(),
    );
    m
}

fn explain_docker() -> BTreeMap<String, String> {
    let mut m = BTreeMap::new();
    m.insert(
        "whats_at_stake".to_string(),
        "This stops or removes one of the small self-contained programs (called containers) on your computer. Any data inside it that wasn't saved elsewhere is lost. Other containers are left alone.".to_string(),
    );
    m.insert(
        "safer_alternative".to_string(),
        "Ask me to save the container's data first, before stopping it.".to_string(),
    );
    m.insert(
        "if_denied".to_string(),
        "Nothing runs. The container keeps running. Use Discuss if you'd like me to save its data first.".to_string(),
    );
    m
}

fn count_files_bounded(root: &Path, file_cap: usize, time_budget_s: f64) -> (usize, bool) {
    let mut count = 0usize;
    let deadline = std::time::Instant::now() + std::time::Duration::from_secs_f64(time_budget_s);
    let mut stack = vec![root.to_path_buf()];
    while let Some(dir) = stack.pop() {
        let rd = match std::fs::read_dir(&dir) {
            Ok(rd) => rd,
            Err(_) => continue,
        };
        for entry in rd.flatten() {
            let path = entry.path();
            match entry.file_type() {
                Ok(ft) if ft.is_dir() => stack.push(path),
                Ok(_) => count += 1,
                Err(_) => {}
            }
            if count >= file_cap || std::time::Instant::now() >= deadline {
                return (count, true);
            }
        }
    }
    (count, false)
}

fn explain_rm_recursive(command: &str, cwd: &str) -> BTreeMap<String, String> {
    let targets = rm_targets(command);
    let mut parts: Vec<String> = Vec::new();
    if !targets.is_empty() {
        let body = targets[..targets.len().min(5)]
            .iter()
            .map(|t| format!("  \u{2022} {t}"))
            .collect::<Vec<_>>()
            .join("\n");
        parts.push(format!("Folder(s) being recursively deleted:\n{body}"));
        let cwd_abs = if cwd.is_empty() {
            String::new()
        } else {
            realpath(Path::new(cwd)).to_string_lossy().into_owned()
        };
        let home = expanduser("~");
        for t in targets.iter().take(3) {
            let abs_t: PathBuf = if Path::new(t).is_absolute() {
                PathBuf::from(t)
            } else {
                let base = if cwd.is_empty() { "/" } else { cwd };
                Path::new(base).join(t)
            };
            let real_t = realpath(&abs_t);
            let real_t_str = real_t.to_string_lossy().into_owned();
            // Outside the working folder?
            if !cwd_abs.is_empty()
                && !real_t_str.starts_with(&format!("{cwd_abs}/"))
                && real_t_str != cwd_abs
            {
                parts.push(format!(
                    "`{t}` resolves to `{real_t_str}` \u{2014} outside the working folder."
                ));
                continue;
            }
            if real_t_str == "/" || real_t_str == home {
                parts.push(format!(
                    "`{t}` resolves to `{real_t_str}` \u{2014} refusing to enumerate."
                ));
                continue;
            }
            if !real_t.is_dir() {
                continue;
            }
            let (count, capped) = count_files_bounded(&real_t, 10000, 0.5);
            if capped {
                parts.push(format!(
                    "`{t}` contains AT LEAST {count} file(s) (count truncated for safety)."
                ));
            } else {
                parts.push(format!("`{t}` contains {count} file(s)."));
            }
        }
    } else {
        parts.push("Targets not parsed; check the command preview.".to_string());
    }
    let mut m = BTreeMap::new();
    m.insert("whats_at_stake".to_string(), parts.join("\n\n"));
    m.insert(
        "safer_alternative".to_string(),
        "Move the folder to /tmp instead of deleting (`mv <path> /tmp/`), then delete /tmp later once you've confirmed nothing was needed.".to_string(),
    );
    m.insert(
        "if_denied".to_string(),
        "Nothing runs. The folder stays. Use Discuss if you want me to move it to /tmp first as a soft-delete.".to_string(),
    );
    m
}

// ── Test-only seams ────────────────────────────────────────────────────────
//
// The project-root decision consults two things: the home directory and
// "does this directory carry a project marker". Both are overridable HERE,
// under `#[cfg(test)]` ONLY, so the classifier can be driven from a DESCRIBED
// tree shape with no filesystem and no environment mutation. There is no
// production surface — nothing outside the crate's own test build can reach
// these, so they add no runtime attack surface to the gate.
//
// The overrides are thread-local, so tests stay parallel-safe and need no
// `#[serial]`. `libtest` runs each test on its own thread, and the guard
// restores the previous value on drop (including on an assertion unwind).




// Every test binary runs against a throwaway $HOME, never the real one (see owlka-test-home).
