//! A YES IS SPENT BY THE CALL THAT RAN, NOT BY THE GATE THAT SAID YES.
//!
//! # What went wrong
//!
//! Claude Code runs every PreToolUse hook on a tool call in parallel and refuses the call if ANY of
//! them refuses. The Owlka gate is one of those hooks; on The user's Mac the printer-safety hook is
//! another. The gate used to spend the user's approval (`consumed_ts`) the instant it answered
//! `allow`. When the printer hook refused the same call, nothing ran, and the approval was gone
//! anyway.
//!
//! Measured: one SV08 `FIRMWARE_RESTART` was approved by the user on two cards (`a real ask`
//! consumed 13:47:17, `a real ask` consumed 13:50:16). `printer_audit.log` shows the printer hook
//! refusing the call at 13:47:17 and at 13:50:16, the same seconds. The restart never ran. The second
//! card was an `owlka-ask-owner` request, whose approval is single-use, so the sibling refusal killed
//! it for good.
//!
//! # The rule
//!
//! When the gate honours an approval it records an ATTEMPT on the row: the tool
//! call's `tool_use_id`, and for each transcript the result could land in, its
//! byte length at that moment. A later claim of the SAME approval, which would
//! otherwise be refused because the row is already consumed, is honoured again
//! only on POSITIVE PROOF that every earlier attempt was refused before it ran:
//! the transcript's record for that `tool_use_id` carries
//! `permissionDecision.decision == "reject"` (or, on an older Claude Code build
//! that does not write the field, an error result whose text begins
//! `PreToolUse:`, which is how a hook refusal is reported).
//!
//! # Fail-closed, stated precisely
//!
//! Everything that is not that proof counts as "it ran": no `tool_use_id`, no transcript, an
//! unreadable or missing file, no result written yet (a call still in flight, or two identical calls
//! racing), an accepted call, an interrupted one, a record beyond the scan bound. In every one of
//! those cases the behaviour is exactly what it was before this module existed. So the worst it can do
//! is ask the user again; it can never let a second run ride one yes. The reopen is also bounded at
//! [`MAX_ATTEMPTS`] presentations as a backstop against a loop, and still sits behind the store's
//! 24-hour age gate.
//!
//! Threat model: accidents (a sibling gate refusing), not a deceptive agent. A
//! process that can write the transcript can forge a refusal; it can equally
//! run the command without asking, so nothing is lost.
//!
//! The private tooling printer hook applies the same rule to its own grants
//! (our internal tooling #524), so both gates now survive each other.

use std::io::{BufRead, BufReader, Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};

use serde_json::{json, Value};

/// The `fields` key holding the attempts an approval has been presented to.
pub const ATTEMPTS_FIELD: &str = "consume_attempts";

/// How many times ONE approval may be presented by calls a sibling hook then
/// refused. Each reopen already needs positive proof, so this is a backstop
/// against a retry loop, not the guarantee. Same number as the printer gate.
pub const MAX_ATTEMPTS: usize = 6;

/// How far past the recorded offset a transcript is read looking for the
/// attempt's result. The result is written within seconds of the attempt, so a
/// bound this large is never reached in practice; reaching it reads as "ran".
const MAX_SCAN_BYTES: u64 = 32 * 1024 * 1024;

/// Who is presenting the approval: the PreToolUse payload's identity for THIS
/// tool call. Both halves are optional because an older hook sends neither, in
/// which case the attempt is recorded without them and can never be proved
/// refused.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct ClaimAttempt {
    /// The PreToolUse payload's `tool_use_id`.
    pub tool_use_id: Option<String>,
    /// The PreToolUse payload's `transcript_path` (the SESSION's transcript,
    /// also for a subagent's call).
    pub transcript_path: Option<String>,
}

/// The transcripts this call's result can be written to: the session file, and
/// for a subagent its own `<session>/subagents/agent-<id>.jsonl` (a subagent's
/// hook is handed the PARENT session's transcript path; its tool results land in
/// its own file).
fn candidate_transcripts(transcript_path: &str, agent_id: Option<&str>) -> Vec<PathBuf> {
    let main = PathBuf::from(transcript_path);
    let mut out = vec![main.clone()];
    if let Some(agent) = agent_id.map(str::trim).filter(|a| !a.is_empty()) {
        // An agent id is the harness's own token; anything that could walk out
        // of the directory is not one, and is simply not looked for.
        if agent.chars().all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_') {
            out.push(main.with_extension("").join("subagents").join(format!("agent-{agent}.jsonl")));
        }
    }
    out
}

/// The JSON recorded for one attempt, taken at claim time. Each transcript's
/// current length is recorded so the proof later reads only what was written
/// AFTER the attempt, which is both exact and cheap on a transcript of hundreds
/// of megabytes. A file that does not exist yet is recorded at offset 0.
pub fn attempt_record(attempt: Option<&ClaimAttempt>, agent_id: Option<&str>, now: f64) -> Value {
    let tool_use_id = attempt
        .and_then(|a| a.tool_use_id.as_deref())
        .map(str::trim)
        .filter(|s| !s.is_empty());
    let transcripts: Vec<Value> = attempt
        .and_then(|a| a.transcript_path.as_deref())
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(|p| {
            candidate_transcripts(p, agent_id)
                .into_iter()
                .map(|f| {
                    let offset = std::fs::metadata(&f).map(|m| m.len()).unwrap_or(0);
                    json!({"path": f.to_string_lossy(), "offset": offset})
                })
                .collect()
        })
        .unwrap_or_default();
    json!({"at": now, "tool_use_id": tool_use_id, "transcripts": transcripts})
}

/// The attempts recorded on a row's fields. Absent → empty.
pub fn recorded_attempts(fields: &Value) -> Vec<Value> {
    fields
        .get(ATTEMPTS_FIELD)
        .and_then(|v| v.as_array())
        .cloned()
        .unwrap_or_default()
}

/// May a CONSUMED approval be honoured again for a new call? True ONLY when at
/// least one attempt is recorded, fewer than [`MAX_ATTEMPTS`] have been made,
/// and every recorded attempt is provably refused before it ran. A row with no
/// recorded attempt (consumed before this change, or by an older hook) is never
/// reopened.
pub fn every_attempt_was_refused(fields: &Value) -> bool {
    // A record that is PRESENT but not a list cannot be read as "no attempts";
    // `recorded_attempts` returns empty for it, which refuses below.
    let attempts = recorded_attempts(fields);
    !attempts.is_empty() && attempts.len() < MAX_ATTEMPTS && attempts.iter().all(attempt_never_ran)
}

/// True ONLY on positive proof, from the transcript, that this attempt's tool
/// call was refused before it ran. See the module doc for what counts.
pub fn attempt_never_ran(attempt: &Value) -> bool {
    let Some(tid) = attempt.get("tool_use_id").and_then(|v| v.as_str()).filter(|s| !s.is_empty())
    else {
        return false;
    };
    let Some(transcripts) = attempt.get("transcripts").and_then(|v| v.as_array()) else {
        return false;
    };
    for t in transcripts {
        let Some(path) = t.get("path").and_then(|v| v.as_str()) else { continue };
        let offset = t.get("offset").and_then(|v| v.as_u64()).unwrap_or(0);
        if let Some(refused) = result_was_refused(Path::new(path), offset, tid) {
            return refused;
        }
    }
    false
}

/// Scan one transcript from `offset` for the result of `tool_use_id`.
/// `Some(true)` = found, refused before running; `Some(false)` = found, and it
/// was not a refusal; `None` = not found here (or the file cannot be read).
fn result_was_refused(path: &Path, offset: u64, tool_use_id: &str) -> Option<bool> {
    let mut f = std::fs::File::open(path).ok()?;
    f.seek(SeekFrom::Start(offset)).ok()?;
    let reader = BufReader::new(f.take(MAX_SCAN_BYTES));
    let needle = format!("\"{tool_use_id}\"");
    for line in reader.split(b'\n') {
        let Ok(line) = line else { return None };
        // Cheap pre-filter before parsing a line that can be megabytes long.
        let Ok(text) = std::str::from_utf8(&line) else { continue };
        if !text.contains(&needle) || !text.contains("\"tool_result\"") {
            continue;
        }
        let Ok(entry) = serde_json::from_str::<Value>(text) else { continue };
        let Some(blocks) = entry.pointer("/message/content").and_then(|c| c.as_array()) else {
            continue;
        };
        for block in blocks {
            if block.get("type").and_then(|v| v.as_str()) != Some("tool_result")
                || block.get("tool_use_id").and_then(|v| v.as_str()) != Some(tool_use_id)
            {
                continue;
            }
            if let Some(decision) = entry.pointer("/permissionDecision/decision").and_then(|v| v.as_str()) {
                return Some(decision == "reject");
            }
            // Older Claude Code builds: no `permissionDecision`. A hook refusal
            // is reported as an error result whose text begins `PreToolUse:`.
            let content = match block.get("content") {
                Some(Value::String(s)) => s.clone(),
                Some(Value::Array(parts)) => parts
                    .iter()
                    .filter_map(|p| p.get("text").and_then(|t| t.as_str()))
                    .collect::<Vec<_>>()
                    .join(" "),
                _ => String::new(),
            };
            let is_error = block.get("is_error").and_then(|v| v.as_bool()) == Some(true);
            return Some(is_error && content.starts_with("PreToolUse:"));
        }
    }
    None
}

