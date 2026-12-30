//! T4 reviewer — triple-reviewer gate.
//!
//! Port of `t4_reviewer.py::review` end-to-end. Three reviewers run in parallel; the aggregate verdict
//! decides whether the calling agent reworks (`Deny`) or the user's iPhone card surfaces (`AskTim`).
//!
//! Pipeline:
//!   1. Kill-switch (`~/.claude/kill_switch` OR `~/.claude/kill_switch_t4`) → `AskTim { kill_switch:
//!      true }`. Reviewer is bypassed; the legacy "the user taps everything" behaviour wins.
//!   2. `SKIP_T4_REVIEWER=1` env → `AskTim { skip_env: true }` with the
//!      skip-mode block. Used by smoke tests.
//!   3. Atomic throttle check + slot claim under flock.
//!   4. Build the prompt (see `prompt.rs`).
//!   5. Fan out the three legs via `tokio::join!`.
//!   6. Aggregate, persist history, update deadlock counter, emit the
//!      final `Tier4Decision`.
//!
//! Failure modes (subprocess missing, network error, timeout, non-zero
//! exit, parse error): each leg returns `None` verdict. Aggregator drops
//! to INSUFFICIENT if <2 valid; the outer return is `AskTim` —
//! never silent-allow.

use std::path::PathBuf;
use std::process::Stdio;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use serde::Serialize;
use serde_json::Value;
use sha2::{Digest, Sha256};
use tokio::io::AsyncReadExt;
use tokio::process::Command;

use owlka_llm_spawn::strip_env_names;
use owlka_llm_spawn::which_claude;
use crate::ask_block::{format_ask_block, log_broken_hook, safe_ask};
use crate::keys::{resolve as resolve_key, GEMINI_KEY_NAME, OPENAI_KEY_NAME};
use crate::patterns::{normalise_key, VOLATILE_KEYS};
use crate::prompt::{
    build_prompt_with_context, CLAUDE_REVIEWER_MODEL, GEMINI_MODEL, GPT_MODEL, GPT_SYSTEM_PREAMBLE,
    REVIEWER_TIMEOUT,
};
use crate::throttle::{
    bump_deadlock_count, check_throttle_and_claim, clear_deadlock, record_history, session_id,
    ThrottleDecision, DEADLOCK_THRESHOLD,
};

// ── Public types ────────────────────────────────────────────────────

/// Identifies which leg produced a verdict.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub enum ReviewerLeg {
    Claude,
    Gemini,
    Gpt,
}

impl ReviewerLeg {
    pub fn name(self) -> &'static str {
        match self {
            ReviewerLeg::Claude => "claude",
            ReviewerLeg::Gemini => "gemini",
            ReviewerLeg::Gpt => "gpt",
        }
    }
}

/// A single reviewer's parsed verdict.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub enum LegVerdict {
    Approve,
    Changes,
    Block,
}

impl LegVerdict {
    pub fn token(self) -> &'static str {
        match self {
            LegVerdict::Approve => "APPROVE",
            LegVerdict::Changes => "CHANGES",
            LegVerdict::Block => "BLOCK",
        }
    }
}

/// Result of running ONE leg.
#[derive(Debug, Clone, Serialize)]
pub struct ReviewerResult {
    pub leg: ReviewerLeg,
    /// `None` = leg failed (no verdict parsed). The aggregator treats
    /// it as missing-coverage.
    pub verdict: Option<LegVerdict>,
    /// The 4-line What/Why/Breaks/Decide block extracted above the
    /// VERDICT line. Empty string on failure.
    pub block: String,
}

/// Top-level decision the desktop's PreToolUse intercept consumes.
///
/// Two outer states: `Deny` (calling agent reworks the command and
/// retries) and `AskTim` (the iOS card fires). The bool flags inside
/// `AskTim` let the intercept glue distinguish reason without parsing
/// the `reason` string.
#[derive(Debug, Clone, Serialize)]
pub enum Tier4Decision {
    /// Any reviewer pushed back (BLOCK or CHANGES) and the deadlock counter hasn't reached threshold.
    /// Calling agent reworks. NOT surfaced to the user.
    Deny { reason: String },
    /// iOS card fires. One of the flags below explains why.
    AskTim {
        /// Validated 4- or 5-line What/Why/Breaks/Decide block. Owlka
        /// puts this into `permissionDecisionReason`.
        reason: String,
        /// All ≥2 valid reviewers said APPROVE.
        unanimous_approve: bool,
        /// Same command came back NEEDS_REVISION ≥2 times in a row.
        deadlock: bool,
        /// <2 reviewers returned a valid verdict.
        insufficient_coverage: bool,
        /// Kill switch was tripped; reviewer was bypassed entirely.
        kill_switch: bool,
        /// `SKIP_T4_REVIEWER=1` was set.
        skip_env: bool,
        /// Throttle cap was hit.
        throttle: bool,
    },
}

impl Tier4Decision {
    fn ask_the_owner_blank(reason: String) -> Self {
        Tier4Decision::AskTim {
            reason,
            unanimous_approve: false,
            deadlock: false,
            insufficient_coverage: false,
            kill_switch: false,
            skip_env: false,
            throttle: false,
        }
    }

    /// D-P4 (CARD-CEO-COMMUNICATION-SPEC §3.5): expose the AskTim copy as the
    /// STRUCTURED CEO-card fields instead of one opaque `permissionDecisionReason`
    /// blob. The reviewer already authors an excellent `What/Why/Breaks/Decide`
    /// block via `format_ask_block`; this splits it so the producer can populate
    /// the SAME `AskContext` rows (headline / work_context / why_gated /
    /// if_approved / if_denied) a Gate-1 card uses — making a T4 card render in
    /// the one unified format, not a different shape.
    ///
    /// A T4 card's badge is `destructive` (🔴 Careful) by definition — T4 is the
    /// danger tier. The intercept glue should set `risk_class = "destructive"`.
    ///
    /// Returns `None` for a `Deny` (not surfaced to the user) or when the reason string is not a valid ASK
    /// block (then the producer keeps the opaque-string fallback). Pure + testable; does not POST.
    pub fn ask_card_fields(&self) -> Option<crate::ask_block::AskBlockFields> {
        match self {
            Tier4Decision::Deny { .. } => None,
            Tier4Decision::AskTim { reason, .. } => {
                crate::ask_block::split_ask_block(reason)
            }
        }
    }
}

// ── Helpers ─────────────────────────────────────────────────────────

fn now_secs() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

fn kill_switch_tripped() -> bool {
    // Fail closed: if HOME is unset we can't verify the switch state, so
    // treat it as tripped. Matches the Python source.
    let Some(home) = std::env::var_os("HOME") else {
        return true;
    };
    let home = PathBuf::from(home);
    home.join(".claude/kill_switch").exists()
        || home.join(".claude/kill_switch_t4").exists()
}

/// Recursively strip volatile keys from a JSON value.
fn strip_volatile(value: &Value) -> Value {
    match value {
        Value::Object(map) => {
            let mut out = serde_json::Map::new();
            for (k, v) in map {
                if VOLATILE_KEYS.contains(normalise_key(k).as_str()) {
                    continue;
                }
                out.insert(k.clone(), strip_volatile(v));
            }
            Value::Object(out)
        }
        Value::Array(items) => Value::Array(items.iter().map(strip_volatile).collect()),
        other => other.clone(),
    }
}

/// Canonical JSON: object keys sorted alphabetically; arrays preserved.
/// Matches the Python source's `json.dumps(..., sort_keys=True)`.
fn canonical_json(value: &Value) -> String {
    match value {
        Value::Object(map) => {
            let mut keys: Vec<&String> = map.keys().collect();
            keys.sort();
            let parts: Vec<String> = keys
                .into_iter()
                .map(|k| {
                    format!(
                        "{}:{}",
                        serde_json::to_string(k).unwrap_or_default(),
                        canonical_json(&map[k])
                    )
                })
                .collect();
            format!("{{{}}}", parts.join(","))
        }
        Value::Array(items) => {
            let parts: Vec<String> = items.iter().map(canonical_json).collect();
            format!("[{}]", parts.join(","))
        }
        other => serde_json::to_string(other).unwrap_or_else(|_| "null".to_string()),
    }
}

/// Stable 16-hex-char hash of (tool_name, normalised tool_input).
pub fn command_hash(tool_name: &str, tool_input: &Value) -> String {
    let stripped = strip_volatile(tool_input);
    let canon = canonical_json(&stripped);
    let blob = format!("{tool_name}|{canon}");
    let mut hasher = Sha256::new();
    hasher.update(blob.as_bytes());
    let digest = hasher.finalize();
    let hex: String = digest.iter().map(|b| format!("{b:02x}")).collect();
    hex.chars().take(16).collect()
}

/// What the parser returns in place of a block when a reviewer APPROVED and
/// said nothing else at all. It reads as prose because it flows straight into
/// `ReviewerLegResult::summary` (and from there into the card's reasoning) via
/// `owlka_approval_reviewer::map_leg`, which uses a non-empty block verbatim.
///
/// It must never read like an approval: this is the string that stands in for
/// one.
pub const APPROVE_WITHOUT_REASONING: &str =
    "The reviewer answered APPROVE and gave no reasoning at all, so there is nothing to \
     check the approval against. Treated as no usable verdict.";

/// True when the reviewer's whole response, minus its VERDICT line(s), is
/// empty — i.e. the model emitted a bare token and no reasoning whatsoever.
///
/// Deliberately scans EVERY line rather than only the ones above the verdict:
/// a model that puts its reasoning after the token has still reasoned, and must
/// not be punished for the ordering.
/// Is this line the VERDICT token line, rather than a finding?
///
/// THE ONE PREDICATE. `deploy::reviewer_findings` used a different test
/// (`starts_with("VERDICT")`, no colon) while claiming to use "the same
/// predicate", and the gap deleted real findings whose first word merely began
/// with Verdict — `Verdict rationale: …`, `Verdicts differ …`. Both sides call
/// this now, so "there is content" and "here is the content" cannot diverge.
///
/// Deliberately anchored on `VERDICT:` WITH the colon and requires the rest of
/// the line to be a bare token: `Verdict rationale: the migration is safe` is a
/// FINDING and must survive, while `VERDICT: APPROVE` is the token and must not.
pub fn is_verdict_line(line: &str) -> bool {
    let t = line.trim();
    let Some(rest) = t
        .strip_prefix("VERDICT:")
        .or_else(|| t.strip_prefix("verdict:"))
        .or_else(|| {
            let up = t.to_uppercase();
            up.starts_with("VERDICT:").then(|| &t[8..])
        })
    else {
        return false;
    };
    matches!(
        rest.trim().to_uppercase().as_str(),
        "APPROVE" | "CHANGES" | "BLOCK" | "REJECT" | ""
    )
}

fn response_is_contentless(lines: &[&str]) -> bool {
    !lines.iter().any(|l| {
        let t = l.trim();
        // A LINE THAT IS ONLY PUNCTUATION IS NOT REASONING (review, S4). `"VERDICT: APPROVE\n."` and
        // `"APPROVE\nVERDICT: APPROVE"` both passed this guard and then surfaced "." / "APPROVE" verbatim as
        // the leg's reasoning on a card. The documented real failure — a starved Gemini returning the 16
        // characters `VERDICT: APPROVE` — is one token away from a starved Gemini returning
        // `APPROVE\nVERDICT: APPROVE`.
        let substantive = t
            .trim_matches(|c: char| !c.is_alphanumeric())
            .to_uppercase();
        !t.is_empty()
            && !is_verdict_line(t)
            && !matches!(substantive.as_str(),
                         "" | "APPROVE" | "CHANGES" | "BLOCK" | "REJECT")
    })
}

/// Pull the VERDICT token and the 4-line block out of a reviewer's
/// response. Returns `(verdict, block)` where `verdict` is `None` if
/// the response is unparseable.
///
/// POLARITY. A CONTENTLESS APPROVE IS NOT A VERDICT. A response whose entire content is the token —
/// `"VERDICT: APPROVE"` — used to return `Some(Approve)` with an empty block, and an empty block is
/// silently prose-filled downstream ("Claude approved this action.", `map_leg`). The consequence is
/// not cosmetic: the action gate only runs a reviewer leg when a POSITIVE danger signal is already
/// present, so a bare token approved a FLAGGED command, raised no card, and ran it — with a card face
/// that would have said a reviewer checked it. Nothing was checked; the model emitted four bytes.
///
/// The rule is deliberately ONE-SIDED, because the two directions have opposite
/// costs. A contentless APPROVE is downgraded to `None` — "no usable verdict" —
/// which fails towards ASKING on both consumers (the action gate escalates a
/// flagged action whose legs all failed; the deploy scorer counts the leg as a
/// non-responder and holds for a card). A contentless BLOCK or CHANGES keeps
/// its verdict: a danger signal needs no justification to be honoured
/// conservatively, and downgrading it to `None` would convert "a reviewer
/// rejected this" into "the reviewers were unreachable", which on the release
/// surface turns a categorical REL-3 no-release into a one-tap card. Failing
/// towards asking means exactly this asymmetry, not symmetry.
pub fn parse_verdict_and_block(raw: &str) -> (Option<LegVerdict>, String) {
    let output = raw.trim();
    let lines: Vec<&str> = output.lines().collect();
    let verdict_idx = lines
        .iter()
        .enumerate()
        .rev()
        .find(|(_, l)| l.trim().to_uppercase().starts_with("VERDICT:"))
        .map(|(i, _)| i);
    let Some(idx) = verdict_idx else {
        return (None, output.chars().take(600).collect());
    };
    let token = lines[idx]
        .split_once(':')
        .map(|(_, rest)| rest.trim().to_uppercase())
        .unwrap_or_default();
    let verdict = match token.as_str() {
        "APPROVE" => Some(LegVerdict::Approve),
        "CHANGES" => Some(LegVerdict::Changes),
        "BLOCK" => Some(LegVerdict::Block),
        _ => None,
    };
    if verdict.is_none() {
        return (None, output.chars().take(600).collect());
    }
    // A verdict with no content is not a verdict — but only in the direction
    // that would let something RUN. See the polarity note on this function.
    if verdict == Some(LegVerdict::Approve) && response_is_contentless(&lines) {
        return (None, APPROVE_WITHOUT_REASONING.to_string());
    }
    // EVERY non-empty non-VERDICT line, in order — not `lines[..idx]`.
    //
    // The old slice kept only what sat ABOVE the token, so a model that wrote
    // its reasoning below it produced `Some(Approve)` with an EMPTY block, and
    // an empty block is prose-filled downstream into "Claude approved this
    // action." (`owlka_approval_reviewer::map_leg`). That is the same defect
    // the contentless-approve guard above exists to stop, one line later, and
    // it also silently emptied `deploy::summarise`'s findings: `legs_to_report`
    // rebuilds the leg text FROM this block, so reasoning dropped here can
    // never reach the rejection record no matter what the renderer does.
    //
    // The predicate is deliberately the same one `response_is_contentless`
    // uses, so "there is content" and "here is the content" can never disagree.
    let block: String = lines
        .iter()
        .map(|l| l.trim())
        .filter(|l| !l.is_empty() && !is_verdict_line(l))
        .collect::<Vec<_>>()
        .join("\n");
    // THE 600-CHAR CUT IS DISCLOSED, NOT SILENT.
    //
    // #425 identified this clamp as a silent truncation reaching a CUSTOMER
    // surface and deliberately left it to this branch, which owns the file.
    // This PR is what routes the block onto that surface (`deploy::summarise`
    // and the rejection record's findings) and it widens the block to absorb
    // post-verdict lines too, so more text now competes for the same budget. A
    // reviewer whose blocking objection sits at character 601 would have it cut
    // mid-sentence with nothing to say it happened, and the reader would fix the
    // minor issues they could see. `clamp_disclosed` marks the cut.
    (
        verdict,
        owlka_vocab::truncation::clamp_disclosed(
            &block,
            owlka_vocab::truncation::REVIEWER_FINDINGS_CHARS,
            "Do not fault the reviewer for omitting what is beyond this cut, and \
             do not treat this as the reviewer's complete findings.",
        ),
    )
}

// ── Reviewer legs ───────────────────────────────────────────────────

/// Record a reviewer-leg failure BOTH to the broken-hook audit log (as before) and to the OPERATOR log
/// (stderr → owlka-trace.log), naming the leg and the failure CLASS (`missing key` vs `transport` vs
/// `api status` vs `spawn`/`timeout`/`no verdict`). Leg failures were invisible in the one log the
/// user reads: the in-app release reviews lost the Gemini + GPT legs to missing keys for a full day
/// and the operator log only ever showed the downstream "0/1 flagged" symptom.
fn log_leg_failure(leg: ReviewerLeg, kind: &str, context: &str, detail: &str) {
    eprintln!(
        "[owlka-reviewer] {} leg FAILED ({kind}): {}",
        leg.name(),
        crate::ask_block::redact(detail)
    );
    log_broken_hook(context, detail);
}

/// The Claude reviewer leg with ALLOWANCE-EXHAUSTION FALLBACK: runs on [`CLAUDE_REVIEWER_MODEL`] (Opus
/// — reviewers = best available); when the CLI reports that model's ALLOWANCE is exhausted ("You've
/// reached your Opus 4.8 limit"), it retries ONCE per ladder step down the shared policy chain
/// (`owlka_llm_spawn::allowance` — Opus → Sonnet), so a capped Opus degrades to the best model WITH
/// allowance instead of a no-verdict outage (which fail-escalates to a card). Any other failure keeps
/// today's behaviour; `OWLKA_ALLOWANCE_FALLBACK_DISABLE` restores it entirely.
async fn review_claude(prompt: String, leg_timeout: Duration) -> ReviewerResult {
    let mut model: &str = CLAUDE_REVIEWER_MODEL;
    let mut tried: Vec<&str> = vec![model];
    loop {
        let (result, exhausted) =
            review_claude_on_model(prompt.clone(), leg_timeout, model).await;
        if !exhausted || owlka_llm_spawn::allowance::allowance_fallback_disabled() {
            return result;
        }
        let next = owlka_llm_spawn::allowance::exhaustion_fallback_models(model)
            .iter()
            .find(|m| !tried.contains(m))
            .copied();
        match next {
            Some(fb) => {
                eprintln!(
                    "[owlka-reviewer] claude leg: {model} allowance exhausted — \
                     retrying the review on {fb}"
                );
                tried.push(fb);
                model = fb;
            }
            None => return result,
        }
    }
}

/// One Claude-leg attempt on `model`. The bool is true ONLY when the attempt
/// failed with an ALLOWANCE-EXHAUSTION report for that model (the caller's
/// ladder trigger); every other outcome — success, timeout, auth failure,
/// no-verdict — returns false and stands as-is.
async fn review_claude_on_model(
    prompt: String,
    leg_timeout: Duration,
    model: &str,
) -> (ReviewerResult, bool) {
    let leg = ReviewerLeg::Claude;
    let Some(claude_bin) = which_claude() else {
        log_leg_failure(leg, "spawn", "claude_filenotfound", "claude CLI missing");
        return (ReviewerResult { leg, verdict: None, block: String::new() }, false);
    };
    // Per-user and 0700: see `owlka_llm_spawn::internal_spawn::private_spawn_cwd`.
    let isolated_cwd = owlka_llm_spawn::internal_spawn::private_spawn_cwd("owlka-tier4-cwd");
    let mut cmd = owlka_spawn::tokio_cmd(&claude_bin);
    // MCP STRIP: `--strict-mcp-config` with NO `--mcp-config` loads ZERO MCP servers. The reviewer leg
    // does not need the user's MCP servers, and loading them (esp. the `memory` server, which
    // connects/indexes on start) is cold-start latency that pushes the single Claude leg past
    // REVIEWER_TIMEOUT — the exact spawn-timeout that was fail-escalating safe actions into cards. `--`
    // terminates flag parsing so the prompt is never read as an option. FAIL-CLOSED TOOL SANDBOX (found
    // while fixing the self-gating cascade). This leg carried NO `--allowedTools` at all, so the reviewer
    // ran with the CLI's full default tool set — including `Bash`, `Write` and `Edit` — while the spec
    // describes it as a read-only assessor "fed the specific action + the last 5 turns". That gap is
    // visible in the incident ledger: 98 of the 105 cards carry this leg's own working directory, i.e.
    // the reviewer was running commands of its own and each one was gated.
    //
    // `ReadOnlyLocalWithFetch` matches the card investigator: it may still Read /
    // Grep / Glob / LS and fetch a URL named in the command it is judging, so
    // evidence-based judging is unchanged, but it can no longer write, execute
    // or spawn. Belt and braces with the gate-side firebreak, which exempts only
    // the read-only tool set: the sandbox stops the attempt at the source, and
    // the firebreak refuses it at the gate if the sandbox is ever removed.
    let allowed = owlka_llm_spawn::ToolPolicy::ReadOnlyLocalWithFetch.allowed_tools();
    cmd.args(["--print", "--model", model, "--strict-mcp-config", "--allowedTools"]);
    cmd.args(&allowed);
    // OWN SESSION ID (transcript leak). This leg builds its own `Command` rather than going through
    // `owlka_llm_spawn::run_one`, so it must mint its own marked session id — otherwise the reviewer's
    // transcript is the one internal transcript with no marker in its filename. Same constant, same mint,
    // checked by the same readers.
    cmd.args(owlka_llm_spawn::internal_spawn::session_id_args(&claude_bin));
    cmd.args(["--", &prompt])
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .current_dir(&isolated_cwd)
        .kill_on_drop(true);
    // OWN PROCESS GROUP (phase 4). Every other LLM spawn in the workspace already does this
    // (`owlka_llm_spawn::run_one`); this leg did not, so its `claude` (+ Node) subtree shared THIS
    // process's group and was indistinguishable from the app itself. That mattered: the reviewer legs
    // were 233 of the 471 internal sessions in the flood, and no stop control could name them without
    // also naming the app.
    //
    // Making the leg a group leader gives its whole subtree one pgid that
    // survives re-parenting, which is what the reaper identifies it by.
    // `kill_on_drop` above still only signals the leader — unchanged, and the
    // reason the reaper signals the GROUP rather than the pid.
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt as _;
        cmd.as_std_mut().process_group(0);
    }
    for var in strip_env_names() {
        cmd.env_remove(&var);
    }
    // ENV-APPLIER SEAM (Fix 3): route this leg through the SAME gate config-dir env applier the
    // investigator/grader/writer use (`set_claude_env_ applier` → `CLAUDE_CONFIG_DIR` = the gate config
    // dir). Building its OWN `Command` and only stripping env left this leg WITHOUT the config dir in a
    // GUI/non-hook process context, so the Opus leg could not authenticate → `exit=1` → all-legs-fail →
    // over-card. No-op when no applier is registered (isolated tests), so behaviour there is
    // byte-identical. SELF-GATING FIX: this call ALSO stamps the child with a registered per-spawn nonce,
    // so the gate hook that fires inside this reviewer recognises the reviewer as Owlka's OWN machinery
    // and never assesses it. Without it, a reviewer assessing a card raised a card. The guard releases
    // the registry entry on EVERY exit path below (timeout, non-zero exit, transport error, success) — a
    // leaked entry would keep a finished reviewer looking alive to the ask-lapse path forever.
    let _spawn_entry = owlka_llm_spawn::internal_spawn::ReleaseOnDrop(
        owlka_llm_spawn::apply_registered_env_for(cmd.as_std_mut(), "reviewer"),
    );
    // GLOBAL CONCURRENCY CAP (Bug B): claim the SAME process-wide spawn permit the
    // investigator/grader/writer use, so a burst of cards does not drive every Opus
    // leg into a rate-limited cold-start `exit=1`. Acquired on a blocking thread so
    // it never stalls the reviewer runtime; held across the wait, released on return.
    let _permit = tokio::task::spawn_blocking(owlka_llm_spawn::acquire_spawn_permit)
        .await
        .ok();
    let child = match cmd.spawn() {
        Ok(c) => c,
        Err(e) => {
            log_leg_failure(leg, "spawn", "claude_spawn_error", &e.to_string());
            return (ReviewerResult { leg, verdict: None, block: String::new() }, false);
        }
    };
    // Tag the group as Owlka's own background work. RAII: released when this
    // function returns down any path, so a crashed or timed-out leg cannot leave
    // a pgid claimed. See `owlka_llm_spawn::ledger`.
    #[cfg(unix)]
    let _group = match child.id() {
        Some(pid) => Some(owlka_llm_spawn::ledger::OpenGroup::register(
            pid as i32,
            &owlka_llm_spawn::ledger::role_for_cwd(&isolated_cwd),
        )),
        None => {
            // `Option::map` swallowed this. `child.id()` is `None` once the child
            // has been reaped, so a leg that dies between spawn and here records
            // NOTHING — an untagged process group, invisible to the reaper's
            // anchor 1. Silent unreachability is the failure mode this programme
            // keeps shipping; say it out loud instead.
            //
            // TAG: `[owlka-reviewer]`, this file's existing tag and already in
            // `diag::UPLOAD_TAG_ALLOWLIST`. Deliberately NOT a new tag — every
            // distinct tag is a conscious widening of the diagnostics-upload
            // census, and this line earns no new surface. It carries the leg name
            // only: no prompt, no command, no path.
            eprintln!(
                "[owlka-reviewer] {} leg: the spawned child had no pid by the time the ledger \
                 was written — its process group is UNTAGGED and the product reaper cannot see \
                 it (anchor 1 blind for this leg).",
                leg.name()
            );
            None
        }
    };
    let stdout_str = match wait_for_output(child, leg_timeout).await {
        Ok(s) => s,
        Err(SpawnError::Timeout) => {
            log_leg_failure(
                leg,
                "timeout",
                "claude_timeout",
                &format!("timeout={}s", leg_timeout.as_secs()),
            );
            return (ReviewerResult { leg, verdict: None, block: String::new() }, false);
        }
        Err(SpawnError::Io(e)) => {
            log_leg_failure(leg, "transport", "claude_io", &e);
            return (ReviewerResult { leg, verdict: None, block: String::new() }, false);
        }
        Err(SpawnError::NonZero { code, diag }) => {
            // LOG STDOUT TOO (Fix 3): on `--print` the CLI writes its error (usage
            // limit / "Not logged in") to STDOUT, not stderr — the old log recorded
            // only `stderr=` and was BLIND to why Opus exited 1. `diag` now folds
            // stdout+stderr so the real reason reaches the audit log.
            log_leg_failure(leg, "exit", "claude_nonzero", &format!("exit={code} {diag}"));
            // ALLOWANCE EXHAUSTION: a "You've reached your <model> limit" exit is the ONE failure the caller's
            // ladder can fix — flag it so the leg retries on the next model down the policy chain.
            let exhausted =
                owlka_llm_spawn::allowance::detect_exhaustion_in_cli_failure(&diag).is_some();
            return (ReviewerResult { leg, verdict: None, block: String::new() }, exhausted);
        }
    };
    let (verdict, block) = parse_verdict_and_block(&stdout_str);
    if verdict.is_none() {
        log_leg_failure(
            leg,
            "no verdict",
            "claude_no_verdict",
            // "no VERDICT line" was the only cause until the contentless-APPROVE
            // downgrade landed; the wording now covers both so the audit log is
            // not contradicted by the reason it prints.
            &format!(
                "no usable verdict in response: {}",
                block.chars().take(160).collect::<String>()
            ),
        );
    }
    (ReviewerResult { leg, verdict, block }, false)
}

enum SpawnError {
    Timeout,
    Io(String),
    /// `diag` folds the child's stdout AND stderr (preferring stderr, falling back
    /// to stdout) into one clamped line — the CLI writes auth/usage errors to
    /// STDOUT on `--print`, so logging stderr alone was blind to the real reason.
    NonZero { code: i32, diag: String },
}

/// Clamp a child's captured stdout/stderr into a short single-line diagnostic.
/// Prefers stderr (where most CLI errors go) but folds in stdout (where `--print`
/// writes auth/usage errors). Returns "" when both are blank. Mirrors
/// `owlka_llm_spawn::diag_snippet` so the reviewer log is no longer blind.
fn nonzero_diag(stdout: &str, stderr: &str) -> String {
    let src = if !stderr.trim().is_empty() { stderr } else { stdout };
    let one_line = src.split_whitespace().collect::<Vec<_>>().join(" ");
    if one_line.is_empty() {
        return "child said: (no output)".to_string();
    }
    let clamped: String = one_line.chars().take(300).collect();
    format!("child said: {clamped}")
}

async fn wait_for_output(
    mut child: tokio::process::Child,
    leg_timeout: Duration,
) -> Result<String, SpawnError> {
    let stdout = child.stdout.take();
    let stderr = child.stderr.take();
    let wait_fut = async {
        let mut stdout_buf = Vec::new();
        if let Some(mut s) = stdout {
            let _ = s.read_to_end(&mut stdout_buf).await;
        }
        let mut stderr_buf = Vec::new();
        if let Some(mut s) = stderr {
            let _ = s.read_to_end(&mut stderr_buf).await;
        }
        let status = child
            .wait()
            .await
            .map_err(|e| SpawnError::Io(e.to_string()))?;
        Ok::<_, SpawnError>((status, stdout_buf, stderr_buf))
    };
    let (status, stdout_buf, stderr_buf) =
        match tokio::time::timeout(leg_timeout, wait_fut).await {
            Ok(Ok(v)) => v,
            Ok(Err(e)) => return Err(e),
            Err(_) => return Err(SpawnError::Timeout),
        };
    if !status.success() {
        let code = status.code().unwrap_or(-1);
        let stdout_s = String::from_utf8_lossy(&stdout_buf);
        let stderr_s = String::from_utf8_lossy(&stderr_buf);
        let diag = nonzero_diag(&stdout_s, &stderr_s);
        return Err(SpawnError::NonZero { code, diag });
    }
    Ok(String::from_utf8_lossy(&stdout_buf).to_string())
}

/// HTTP statuses worth a bounded retry on the API legs. 5xx/429/408 are the ordinary transient
/// classes; 401 is here DELIBERATELY: OpenAI's authz shards intermittently 401 a VALID key/model pair
/// ("You have insufficient permissions for this operation.") — measured at ~20% per request against
/// `gpt-5.6-sol` (the same request succeeded seconds later), and it cost the GPT leg on both triple
/// release reviews. A genuinely dead key just fails all attempts quickly (two cheap extra
/// round-trips), so retrying 401 never masks a real outage — the leg still fails, and the
/// chronic-failure tracker makes it loud.
fn retryable_status(code: u16) -> bool {
    matches!(code, 401 | 408 | 425 | 429 | 500..=599)
}

/// Attempts per API-leg HTTP call (1 original + 2 retries).
const API_LEG_ATTEMPTS: u32 = 3;

/// Send an API-leg request with bounded retry: transient transport errors
/// and [`retryable_status`] responses are retried with a short backoff
/// (1s, 2s), capped by [`API_LEG_ATTEMPTS`] and by the leg's own
/// [`REVIEWER_TIMEOUT`] wall clock (a slow-timeout first attempt never
/// triples the leg's latency). Returns the FINAL response (which the caller
/// still status-checks and logs as before) or the final transport error.
async fn send_with_retry(
    leg: ReviewerLeg,
    leg_timeout: Duration,
    build: impl Fn() -> reqwest::RequestBuilder,
) -> Result<reqwest::Response, String> {
    let started = std::time::Instant::now();
    let mut last_err = String::new();
    for attempt in 1..=API_LEG_ATTEMPTS {
        let out_of_budget =
            attempt == API_LEG_ATTEMPTS || started.elapsed() >= leg_timeout;
        match build().send().await {
            Ok(resp) => {
                let code = resp.status().as_u16();
                if resp.status().is_success() || !retryable_status(code) || out_of_budget {
                    return Ok(resp);
                }
                let body: String = resp
                    .text()
                    .await
                    .unwrap_or_default()
                    .chars()
                    .take(160)
                    .collect();
                eprintln!(
                    "[owlka-reviewer] {} leg got a retryable {code} \
                     (attempt {attempt}/{API_LEG_ATTEMPTS}): {} — retrying",
                    leg.name(),
                    crate::ask_block::redact(&body)
                );
                last_err = format!("code={code} body={body}");
            }
            Err(e) => {
                last_err = e.to_string();
                if out_of_budget {
                    return Err(last_err);
                }
                eprintln!(
                    "[owlka-reviewer] {} leg transport error \
                     (attempt {attempt}/{API_LEG_ATTEMPTS}): {} — retrying",
                    leg.name(),
                    crate::ask_block::redact(&last_err)
                );
            }
        }
        tokio::time::sleep(Duration::from_secs(1u64 << (attempt - 1))).await;
    }
    Err(last_err)
}

/// The Gemini request body. Google retired `temperature`, `topP`, `topK` and `thinkingBudget` (email:
/// newer models answer 400 INVALID_ARGUMENT), so only `maxOutputTokens` is sent. Kept as a function so
/// a test can read it.
fn gemini_payload(prompt: &str) -> Value {
    serde_json::json!({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"maxOutputTokens": 1024},
    })
}

/// The Gemini endpoint prefix. Injectable in [`review_gemini_at`] so the
/// consent guard is tested against a local stub (no live network in tests).
const GEMINI_API_BASE: &str = "https://generativelanguage.googleapis.com";

async fn review_gemini(prompt: String, leg_timeout: Duration) -> ReviewerResult {
    review_gemini_at(GEMINI_API_BASE, prompt, leg_timeout).await
}

async fn review_gemini_at(base: &str, prompt: String, leg_timeout: Duration) -> ReviewerResult {
    let leg = ReviewerLeg::Gemini;
    // CONSENT FIRST, before the key is even looked up: nothing reaches Google
    // without the customer's recorded yes (see `crate::consent`).
    if !leg_has_consent(leg) {
        return ReviewerResult { leg, verdict: None, block: String::new() };
    }
    let Some(key) = resolve_key(GEMINI_KEY_NAME) else {
        log_leg_failure(
            leg,
            "missing key",
            "gemini_no_key",
            &format!(
                "GEMINI_API_KEY missing from {}",
                crate::keys::sources_probed(GEMINI_KEY_NAME)
            ),
        );
        return ReviewerResult { leg, verdict: None, block: String::new() };
    };
    let url = format!("{base}/v1beta/models/{GEMINI_MODEL}:generateContent");
    let payload = gemini_payload(&prompt);
    let client = match reqwest::Client::builder().timeout(leg_timeout).build() {
        Ok(c) => c,
        Err(e) => {
            log_leg_failure(leg, "transport", "gemini_client_build", &e.to_string());
            return ReviewerResult { leg, verdict: None, block: String::new() };
        }
    };
    let resp = match send_with_retry(leg, leg_timeout, || {
        client
            .post(&url)
            .header("Content-Type", "application/json")
            .header("x-goog-api-key", &key)
            .json(&payload)
    })
    .await
    {
        Ok(r) => r,
        Err(e) => {
            log_leg_failure(leg, "transport", "gemini_http", &e);
            return ReviewerResult { leg, verdict: None, block: String::new() };
        }
    };
    if !resp.status().is_success() {
        let code = resp.status().as_u16();
        let body: String = resp
            .text()
            .await
            .unwrap_or_default()
            .chars()
            .take(200)
            .collect();
        log_leg_failure(leg, "api status", "gemini_status", &format!("code={code} body={body}"));
        return ReviewerResult { leg, verdict: None, block: String::new() };
    }
    let data: Value = match resp.json().await {
        Ok(v) => v,
        Err(e) => {
            log_leg_failure(leg, "bad response", "gemini_parse", &e.to_string());
            return ReviewerResult { leg, verdict: None, block: String::new() };
        }
    };
    let text = match data
        .get("candidates")
        .and_then(|c| c.get(0))
        .and_then(|c| c.get("content"))
        .and_then(|c| c.get("parts"))
        .and_then(|p| p.get(0))
        .and_then(|p| p.get("text"))
        .and_then(|t| t.as_str())
    {
        Some(t) => t.to_string(),
        None => {
            log_leg_failure(
                leg,
                "bad response",
                "gemini_shape",
                &data.to_string().chars().take(300).collect::<String>(),
            );
            return ReviewerResult { leg, verdict: None, block: String::new() };
        }
    };
    let (verdict, block) = parse_verdict_and_block(&text);
    ReviewerResult { leg, verdict, block }
}

/// The OpenAI chat-completions endpoint the GPT leg posts to. Injectable in
/// [`review_gpt_at`] so the retry behaviour is unit-tested against a local
/// stub server (no live network in tests).
const OPENAI_CHAT_COMPLETIONS_URL: &str = "https://api.openai.com/v1/chat/completions";

async fn review_gpt(prompt: String, leg_timeout: Duration) -> ReviewerResult {
    review_gpt_at(OPENAI_CHAT_COMPLETIONS_URL, prompt, leg_timeout).await
}

async fn review_gpt_at(url: &str, prompt: String, leg_timeout: Duration) -> ReviewerResult {
    let leg = ReviewerLeg::Gpt;
    // CONSENT FIRST, before the key is even looked up: nothing reaches OpenAI
    // without the customer's recorded yes (see `crate::consent`).
    if !leg_has_consent(leg) {
        return ReviewerResult { leg, verdict: None, block: String::new() };
    }
    let Some(key) = resolve_key(OPENAI_KEY_NAME) else {
        log_leg_failure(
            leg,
            "missing key",
            "gpt_no_key",
            &format!(
                "OPENAI_API_KEY missing from {}",
                crate::keys::sources_probed(OPENAI_KEY_NAME)
            ),
        );
        return ReviewerResult { leg, verdict: None, block: String::new() };
    };
    let payload = serde_json::json!({
        "model": GPT_MODEL,
        "messages": [
            {"role": "system", "content": GPT_SYSTEM_PREAMBLE},
            {"role": "user", "content": prompt},
        ],
    });
    let client = match reqwest::Client::builder().timeout(leg_timeout).build() {
        Ok(c) => c,
        Err(e) => {
            log_leg_failure(leg, "transport", "gpt_client_build", &e.to_string());
            return ReviewerResult { leg, verdict: None, block: String::new() };
        }
    };
    let resp = match send_with_retry(leg, leg_timeout, || {
        client
            .post(url)
            .header("Content-Type", "application/json")
            .header("Authorization", format!("Bearer {key}"))
            .json(&payload)
    })
    .await
    {
        Ok(r) => r,
        Err(e) => {
            log_leg_failure(leg, "transport", "gpt_http", &e);
            return ReviewerResult { leg, verdict: None, block: String::new() };
        }
    };
    if !resp.status().is_success() {
        let code = resp.status().as_u16();
        let body: String = resp
            .text()
            .await
            .unwrap_or_default()
            .chars()
            .take(200)
            .collect();
        log_leg_failure(leg, "api status", "gpt_status", &format!("code={code} body={body}"));
        return ReviewerResult { leg, verdict: None, block: String::new() };
    }
    let data: Value = match resp.json().await {
        Ok(v) => v,
        Err(e) => {
            log_leg_failure(leg, "bad response", "gpt_parse", &e.to_string());
            return ReviewerResult { leg, verdict: None, block: String::new() };
        }
    };
    let text = match data
        .get("choices")
        .and_then(|c| c.get(0))
        .and_then(|c| c.get("message"))
        .and_then(|m| m.get("content"))
        .and_then(|c| c.as_str())
    {
        Some(t) => t.to_string(),
        None => {
            log_leg_failure(
                leg,
                "bad response",
                "gpt_shape",
                &data.to_string().chars().take(300).collect::<String>(),
            );
            return ReviewerResult { leg, verdict: None, block: String::new() };
        }
    };
    let (verdict, block) = parse_verdict_and_block(&text);
    ReviewerResult { leg, verdict, block }
}

/// The third-party provider a leg sends to, or `None` for the Claude leg
/// (Anthropic, covered by the customer's Anthropic permission, not this record).
pub fn leg_provider(leg: ReviewerLeg) -> Option<&'static str> {
    match leg {
        ReviewerLeg::Claude => None,
        ReviewerLeg::Gemini => Some(crate::consent::GEMINI),
        ReviewerLeg::Gpt => Some(crate::consent::OPENAI),
    }
}

/// True when this leg may send. A non-Anthropic leg needs the customer's
/// recorded yes for its provider.
fn leg_has_consent(leg: ReviewerLeg) -> bool {
    leg_provider(leg).is_none_or(crate::consent::is_allowed)
}

/// The legs that may actually run: every requested leg whose provider the
/// customer has allowed. A leg without that permission is SKIPPED, not failed:
/// it sends nothing, produces no result, and is not counted as a reviewer
/// outage in the chronic-failure health record (it did not fail, it was never
/// asked). Callers that need a minimum number of reviewers must choose their
/// legs from what is allowed BEFORE they fix that minimum, as the release
/// review does (`deploy.rs`, `consent_disposes`), so a skipped leg can never
/// become a "too few reviewers answered" card.
pub fn consented_legs(legs: &[ReviewerLeg]) -> Vec<ReviewerLeg> {
    legs.iter()
        .copied()
        .filter(|leg| {
            let ok = leg_has_consent(*leg);
            if !ok {
                eprintln!(
                    "[owlka-reviewer] {} leg SKIPPED: the customer has not allowed \
                     Owlka to send to {} from this computer",
                    leg.name(),
                    leg_provider(*leg).unwrap_or("?")
                );
            }
            ok
        })
        .collect()
}

async fn run_three_reviewers(prompt: String) -> Vec<ReviewerResult> {
    run_legs(
        prompt,
        &[ReviewerLeg::Claude, ReviewerLeg::Gemini, ReviewerLeg::Gpt],
    )
    .await
}

/// Run an ARBITRARY review prompt against the selected reviewer legs and
/// return one [`ReviewerResult`] per leg, in `legs` order.
///
/// Reused by the deploy-review path (the desktop `deploy` review path) so the single- and
/// triple-reviewer flavours share the exact same leg implementations
/// (Claude CLI via the user's own subscription auth, Gemini + GPT over
/// API) and the same fail-soft semantics (a leg that fails returns
/// `verdict: None` rather than aborting the run). The tool-call intercept
/// path keeps using `run_three_reviewers` + `aggregate`; this entry point
/// exists so callers that already have a domain-specific prompt (e.g. a
/// git diff) and their own scoring (e.g. quorum) can borrow the legs
/// without the throttle / deadlock / ASK-block machinery.
pub async fn run_legs(prompt: String, legs: &[ReviewerLeg]) -> Vec<ReviewerResult> {
    run_legs_with_timeout(prompt, legs, REVIEWER_TIMEOUT).await
}

/// [`run_legs`] with an explicit per-leg wall-clock budget.
///
/// The action gate keeps [`REVIEWER_TIMEOUT`] (90s) because its hook-timeout
/// contract is derived from it. The code-release path passes
/// [`crate::prompt::CODE_REVIEW_LEG_TIMEOUT`] (30 min), because a real diff
/// review does not fit in 90s and a leg that runs out of time returns no
/// verdict — which is how a "three reviewer" release gate silently became a
/// one-reviewer gate.
pub async fn run_legs_with_timeout(
    prompt: String,
    legs: &[ReviewerLeg],
    leg_timeout: Duration,
) -> Vec<ReviewerResult> {
    // Consent gate for every caller: a leg whose provider the customer has
    // not allowed is dropped here and returns NO result at all.
    let legs = consented_legs(legs);
    let futures = legs.iter().map(|leg| {
        let p = prompt.clone();
        let leg = *leg;
        async move {
            match leg {
                ReviewerLeg::Claude => review_claude(p, leg_timeout).await,
                ReviewerLeg::Gemini => review_gemini(p, leg_timeout).await,
                ReviewerLeg::Gpt => review_gpt(p, leg_timeout).await,
            }
        }
    });
    let results = futures_util::future::join_all(futures).await;
    // Chronic-failure tracking (every leg run in the process, both the T4
    // intercept path and the deploy-review path): a verdict is a success, a
    // `None` is a failure. Streaks crossing the threshold queue ONE loud
    // alert (see `health`); the raw failure detail is redacted before it
    // leaves this crate's log surfaces.
    for r in &results {
        let detail = if r.verdict.is_some() {
            String::new()
        } else {
            crate::ask_block::redact(&r.block.chars().take(160).collect::<String>())
        };
        crate::health::record_leg_outcome(r.leg.name(), r.verdict.is_some(), &detail);
    }
    results
}

// ── Aggregation ─────────────────────────────────────────────────────

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum AggregateVerdict {
    Approve,
    NeedsRevision,
    Insufficient,
}

fn aggregate_inner(results: &[ReviewerResult]) -> (AggregateVerdict, String) {
    let valid: Vec<&ReviewerResult> = results.iter().filter(|r| r.verdict.is_some()).collect();
    if valid.len() < 2 {
        return (AggregateVerdict::Insufficient, String::new());
    }
    let all_approve = valid
        .iter()
        .all(|r| r.verdict == Some(LegVerdict::Approve));
    if all_approve {
        return (AggregateVerdict::Approve, String::new());
    }
    // Any BLOCK or CHANGES pushes back. BLOCK > CHANGES in strength.
    let strongest = valid
        .iter()
        .find(|r| r.verdict == Some(LegVerdict::Block))
        .or_else(|| {
            valid
                .iter()
                .find(|r| r.verdict == Some(LegVerdict::Changes))
        });
    let explanation = strongest.map(|r| r.block.clone()).unwrap_or_default();
    (AggregateVerdict::NeedsRevision, explanation)
}

/// Aggregate-then-decide. Hoisted to a public function so the integration
/// tests can exercise the decision tree without spawning subprocesses or
/// hitting the network.
pub fn aggregate(
    results: &[ReviewerResult],
    session: &str,
    cmd_hash: &str,
) -> Tier4Decision {
    let blocks: Vec<(String, String, String)> = results
        .iter()
        .map(|r| {
            (
                r.leg.name().to_string(),
                r.verdict.map(|v| v.token()).unwrap_or("").to_string(),
                r.block.clone(),
            )
        })
        .collect();
    let (agg, primary) = aggregate_inner(results);
    let ts = now_secs();
    match agg {
        AggregateVerdict::Approve => {
            clear_deadlock(session, cmd_hash);
            record_history(session, ts, "APPROVE_TO_TIM", Some(&blocks));
            let valid: Vec<&ReviewerResult> = results.iter().filter(|r| r.verdict.is_some()).collect();
            let card = format_card_for_approve(&valid);
            Tier4Decision::AskTim {
                reason: safe_ask(&card, "approve_primary"),
                unanimous_approve: true,
                deadlock: false,
                insufficient_coverage: false,
                kill_switch: false,
                skip_env: false,
                throttle: false,
            }
        }
        AggregateVerdict::Insufficient => {
            record_history(session, ts, "INSUFFICIENT_TO_TIM", Some(&blocks));
            let card = format_card_for_insufficient(results);
            Tier4Decision::AskTim {
                reason: safe_ask(&card, "insufficient"),
                unanimous_approve: false,
                deadlock: false,
                insufficient_coverage: true,
                kill_switch: false,
                skip_env: false,
                throttle: false,
            }
        }
        AggregateVerdict::NeedsRevision => {
            let count = bump_deadlock_count(session, cmd_hash);
            if count >= DEADLOCK_THRESHOLD {
                clear_deadlock(session, cmd_hash);
                record_history(session, ts, "DEADLOCK_TO_TIM", Some(&blocks));
                let valid: Vec<&ReviewerResult> = results.iter().filter(|r| r.verdict.is_some()).collect();
                let card = format_card_for_deadlock(&valid);
                return Tier4Decision::AskTim {
                    reason: safe_ask(&card, "deadlock"),
                    unanimous_approve: false,
                    deadlock: true,
                    insufficient_coverage: false,
                    kill_switch: false,
                    skip_env: false,
                    throttle: false,
                };
            }
            record_history(session, ts, "NEEDS_REVISION", Some(&blocks));
            let reason = if !primary.is_empty()
                && crate::ask_block::validate_ask_block(&primary)
            {
                safe_ask(&primary, "deny")
            } else {
                log_broken_hook(
                    "deny_invalid_block",
                    if primary.is_empty() { "(empty)" } else { primary.as_str() },
                );
                "Reviewers requested changes but the strongest objection was malformed; see ~/.claude/owlka-hooks-broken.log for the raw text.".to_string()
            };
            let cap: String = reason.chars().take(1500).collect();
            Tier4Decision::Deny { reason: cap }
        }
    }
}

fn format_card_for_approve(valid: &[&ReviewerResult]) -> String {
    // Prefer Claude's block (subscription auth, most consistent prompt
    // following), fall back to first non-empty.
    let primary = valid
        .iter()
        .find(|r| r.leg == ReviewerLeg::Claude && !r.block.is_empty())
        .map(|r| r.block.clone())
        .or_else(|| {
            valid
                .iter()
                .find(|r| !r.block.is_empty())
                .map(|r| r.block.clone())
        })
        .unwrap_or_default();
    if primary.is_empty() {
        return crate::ask_block::fail_safe_ask_block();
    }
    let names: Vec<&str> = valid
        .iter()
        .filter(|r| r.verdict == Some(LegVerdict::Approve))
        .map(|r| r.leg.name())
        .collect();
    let footer = if names.is_empty() {
        "Reviewers: unknown all said yes.".to_string()
    } else {
        format!("Reviewers: {} all said yes.", names.join(", "))
    };
    format!("{}\n{}", primary.trim_end(), footer)
}

fn format_card_for_deadlock(valid: &[&ReviewerResult]) -> String {
    let yes_names: Vec<&str> = valid
        .iter()
        .filter(|r| r.verdict == Some(LegVerdict::Approve))
        .map(|r| r.leg.name())
        .collect();
    let no_names: Vec<&str> = valid
        .iter()
        .filter(|r| {
            matches!(
                r.verdict,
                Some(LegVerdict::Block) | Some(LegVerdict::Changes)
            )
        })
        .map(|r| r.leg.name())
        .collect();
    let yes_str = if yes_names.is_empty() {
        "none".to_string()
    } else {
        yes_names.join(", ")
    };
    let no_str = if no_names.is_empty() {
        "none".to_string()
    } else {
        no_names.join(", ")
    };
    format_ask_block(
        "Owlka's three safety reviewers still cannot agree on this command after a retry, so you are the tiebreak.",
        &format!(
            "Said yes: {yes_str}. Said no or wanted changes: {no_str}. The agent tried to address the objections once and got the same split, so it is asking you."
        ),
        "Yes runs the command anyway. No drops it; the agent will try a different approach or stop.",
        "Yes = override the disagreement and run. No = drop and let the agent pick another path.",
    )
}

fn format_card_for_insufficient(results: &[ReviewerResult]) -> String {
    let succeeded: Vec<&str> = results
        .iter()
        .filter(|r| r.verdict.is_some())
        .map(|r| r.leg.name())
        .collect();
    let failed: Vec<&str> = ["claude", "gemini", "gpt"]
        .iter()
        .copied()
        .filter(|n| !succeeded.contains(n))
        .collect();
    let succ = if succeeded.is_empty() {
        "none".to_string()
    } else {
        succeeded.join(", ")
    };
    let fail = if failed.is_empty() {
        "none".to_string()
    } else {
        failed.join(", ")
    };
    format_ask_block(
        "Owlka usually checks this kind of command with three independent safety reviewers, but most of them did not answer this time, so it needs your call.",
        &format!(
            "Reviewers that answered: {succ}. Reviewers that did not: {fail}. Usually a network blip or a missing API key."
        ),
        "Yes runs the command without the full check. No drops it; safer if you are unsure.",
        "Yes = run without the full check. No = stop and have the reviewers fixed.",
    )
}

// ── Public entry point ─────────────────────────────────────────────

/// Top-level entry. Runs the full T4 pipeline and returns the decision
/// the desktop intercept consumes.
///
/// `tool_input_json` is a JSON-encoded object (matching Claude Code's
/// PreToolUse hook payload shape). Sentinels and classifier reason are
/// optional context surfaced in the prompt.
pub async fn review(
    tool_name: &str,
    tool_input_json: &str,
    sentinels: &str,
    classifier_reason: &str,
) -> Tier4Decision {
    review_with_context(tool_name, tool_input_json, sentinels, classifier_reason, "").await
}

/// Same as [`review`] but with the bounded conversation context passed to the
/// reviewers as UNTRUSTED EVIDENCE (see [`crate::prompt::build_prompt_with_context`]).
/// `context_brief` is the SAME compact, secret-scrubbed block the card writer
/// gets (`ContextBrief::to_compact_string`);
/// pass `""` for none. The context may ADD caution but can NEVER lower the
/// action's intrinsic risk.
pub async fn review_with_context(
    tool_name: &str,
    tool_input_json: &str,
    sentinels: &str,
    classifier_reason: &str,
    context_brief: &str,
) -> Tier4Decision {
    // 1) Kill-switch.
    if kill_switch_tripped() {
        return Tier4Decision::AskTim {
            reason: format_ask_block(
                "Owlka's safety reviewer is paused by the master kill switch on this computer, so this powerful command is being sent straight to you for a decision.",
                "The kill switch file is present, which disables the reviewer until it is removed. No automated check happened.",
                "Yes runs the command without a fresh review. No drops it; safer until the kill switch is cleared.",
                "Yes = run without a review. No = stop and clear the kill switch.",
            ),
            unanimous_approve: false,
            deadlock: false,
            insufficient_coverage: false,
            kill_switch: true,
            skip_env: false,
            throttle: false,
        };
    }

    // 2) SKIP_T4_REVIEWER=1.
    if std::env::var("SKIP_T4_REVIEWER").as_deref() == Ok("1") {
        let block = format_ask_block(
            "Owlka's triple-reviewer is in test mode and did not run.",
            "A test setting disabled the reviewer, usually because tests are running.",
            "Yes runs without a fresh review. No drops it; safer if you are unsure.",
            "Yes = run without a review. No = stop and check why the reviewer is disabled.",
        );
        return Tier4Decision::AskTim {
            reason: safe_ask(&block, "skip_env"),
            unanimous_approve: false,
            deadlock: false,
            insufficient_coverage: false,
            kill_switch: false,
            skip_env: true,
            throttle: false,
        };
    }

    let session = session_id();
    let tool_input_value: Value = serde_json::from_str(tool_input_json).unwrap_or_else(|_| {
        log_broken_hook("bad_tool_input_json", tool_input_json);
        Value::Object(Default::default())
    });
    let cmd_hash = command_hash(tool_name, &tool_input_value);

    // 3) Throttle.
    let _slot = match check_throttle_and_claim(&session) {
        ThrottleDecision::Allowed(g) => g,
        ThrottleDecision::Throttled(block) => {
            let mut d = Tier4Decision::ask_the_owner_blank(safe_ask(&block, "throttle"));
            if let Tier4Decision::AskTim { ref mut throttle, .. } = d {
                *throttle = true;
            }
            return d;
        }
    };

    // 4) Build prompt + 5) Run three reviewers. The conversation context rides
    //    in as UNTRUSTED EVIDENCE (floor rule applied in the prompt template).
    let prompt = build_prompt_with_context(
        tool_name,
        tool_input_json,
        sentinels,
        classifier_reason,
        context_brief,
    );
    let results = tokio::time::timeout(
        REVIEWER_TIMEOUT + Duration::from_secs(15),
        run_three_reviewers(prompt),
    )
    .await
    .unwrap_or_else(|_| {
        // Even the outer fan-out timed out — return three failed legs.
        // Record it in the broken-hook log so an operator tailing
        // ~/.claude/owlka-hooks-broken.log sees that the triple reviewer
        // wedged and escalated to the user, rather than the escalation
        // happening silently (finding #7). Three failed legs → aggregate
        // produces an AskTim with insufficient_coverage, so the user IS
        // prompted; this just leaves the breadcrumb.
        log_broken_hook(
            "reviewer_fanout_timeout",
            &format!(
                "all three reviewers exceeded {}s; escalating to the user (cmd_hash={cmd_hash})",
                (REVIEWER_TIMEOUT + Duration::from_secs(15)).as_secs()
            ),
        );
        vec![
            ReviewerResult { leg: ReviewerLeg::Claude, verdict: None, block: String::new() },
            ReviewerResult { leg: ReviewerLeg::Gemini, verdict: None, block: String::new() },
            ReviewerResult { leg: ReviewerLeg::Gpt, verdict: None, block: String::new() },
        ]
    });

    // 6) Aggregate + emit.
    aggregate(&results, &session, &cmd_hash)
}

