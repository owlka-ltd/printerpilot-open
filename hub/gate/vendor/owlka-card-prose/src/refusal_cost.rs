//! WHAT REFUSING COSTS — a COMPUTED property of the action, not a judgement
//! the card writer makes in prose.
//!
//! # The defect this closes
//!
//! The four-voice amendment gave the card a fifth section, "If you say no", and said it must appear
//! ONLY when refusing actually costs something, so that **its presence is itself information**. As
//! built, the only mechanical enforcement was [`crate::slots::no_cost_boilerplate`] — a phrase
//! denylist that rejects a slot literally saying "nothing changes". Everything else was left to the
//! writer, whose instruction was "only when saying no actually costs something".
//!
//! On the very first card produced by the new composer the writer read that as
//! "only when refusing BLOCKS something", and wrote:
//!
//! > **If you say no:** If you refuse, the pending update stays blocked until an
//! > actual review happens.
//!
//! Which is true, and is the ordinary case: almost every refusal blocks the thing that was asked for.
//! A line that appears on nearly every card is exactly the noise the rule was written to remove, and
//! worse — it trains the reader to skip that line on the rare card where refusing really does cost
//! something. The owner spotted it on the first card
//!
//! # The rule, tightened to what he meant
//!
//! Refusing costs something when it leaves the machine **broken, worse than
//! before, or still doing harm**:
//!
//! * a runaway keeps running (the step was going to STOP something),
//! * something stays lost or damaged (the step was going to RESTORE it).
//!
//! It does NOT cost something when refusing merely leaves pending a thing the
//! customer never asked for — recording an approval, deleting a folder, pushing
//! a branch, installing a tool. That is the DEFAULT and it must never print.
//!
//! # Why this is computed from the COMMAND and from nothing else
//!
//! Two other sources were considered and both are rejected on purpose:
//!
//! * **The agent's stated reason.** "This fixes the broken build" would license
//!   the line — from the one party on the card that wants a yes. Handing the
//!   requester the pen for the sentence that says refusing will hurt is the
//!   worst available design. `AgentReason` is deliberately not read here.
//! * **The reviewer's findings.** Prose again, and the same class of mistake the
//!   fabricated-attribution fix (VOICES-2) exists to end: derive from a record,
//!   never from a sentence.
//!
//! # This DELIBERATELY under-claims
//!
//! There is no pattern here for "applies a fix", because a fix is not a shape a
//! command has — `git apply`, an edit, a redeploy and a config write all look
//! like ordinary writes, and the only thing that would distinguish them is
//! somebody's prose. So a genuine fix-this-broken-thing action will usually be
//! classified [`RefusalCost::None`] and lose a line it could have earned.
//!
//! That is the right direction to be wrong in. A false NEGATIVE drops one line
//! from one card. A false POSITIVE puts the line back on nearly every card,
//! which is the defect. When a new class of genuinely-costly refusal is found,
//! add it here with a test — never by loosening the writer's instructions.

/// WHY refusing this particular step costs something. The kind is carried, not
/// just a boolean, so the writer's instruction can name the actual cost instead
/// of asking it to invent one.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CostKind {
    /// The step was going to STOP something that is running now. Refusing leaves
    /// it running.
    LeavesItRunning,
    /// The step was going to PUT BACK something that is currently gone, undone
    /// or damaged. Refusing leaves it that way.
    LeavesItLost,
}

impl CostKind {
    /// The plain-English shape of the cost, handed to the writer so its sentence
    /// is grounded in the computed class rather than invented.
    pub fn writer_clause(self) -> &'static str {
        match self {
            CostKind::LeavesItRunning => {
                "this step STOPS something that is running right now, so refusing \
                 leaves it running"
            }
            CostKind::LeavesItLost => {
                "this step PUTS BACK something that is currently gone or undone, so \
                 refusing leaves it that way"
            }
        }
    }
}

/// The computed answer to "does refusing cost anything?".
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum RefusalCost {
    /// The default, and the overwhelming majority. Refusing leaves the machine
    /// exactly as it is. The "If you say no" voice is FORBIDDEN.
    #[default]
    None,
    /// Refusing leaves something broken / worse / still running. The voice is
    /// REQUIRED.
    Costly(CostKind),
}

impl RefusalCost {
    pub fn kind(self) -> Option<CostKind> {
        match self {
            RefusalCost::Costly(k) => Some(k),
            RefusalCost::None => None,
        }
    }
}

/// Command-position separators. A verb only counts when it starts a command,
/// never when it appears as an argument (`git log --grep=kill` is not a stop).
const SEPARATORS: &[&str] = &["&&", "||", ";", "|", "\n"];

/// Split a command line into the segments that each START a command, then take
/// each segment's leading tokens. Deliberately crude: this classifier only ever
/// ADDS a card line, and the safe direction is to miss a segment rather than to
/// read an argument as a verb.
fn command_segments(cmd: &str) -> Vec<Vec<String>> {
    let mut work = cmd.to_string();
    for sep in SEPARATORS {
        work = work.replace(sep, "\u{1}");
    }
    work.split('\u{1}')
        .map(|seg| {
            seg.split_whitespace()
                .map(|t| t.trim_matches(['(', ')', '"', '\'', '`']).to_lowercase())
                .filter(|t| !t.is_empty())
                .collect::<Vec<_>>()
        })
        .filter(|toks| !toks.is_empty())
        .collect()
}

/// Strip the leading environment assignments and the wrappers that precede the
/// real verb (`sudo`, `env`, `nohup`, `command`, `time`), plus any absolute path
/// on the verb itself, so `/usr/bin/pkill` and `sudo pkill` both read as
/// `pkill`.
fn head_tokens(seg: &[String]) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    let mut skipping = true;
    for t in seg {
        if skipping {
            if t.contains('=') && !t.starts_with('-') {
                continue; // FOO=bar prefix
            }
            if matches!(t.as_str(), "sudo" | "env" | "nohup" | "command" | "time" | "exec") {
                continue;
            }
            skipping = false;
        }
        let bare = t.rsplit('/').next().unwrap_or(t).to_string();
        out.push(bare);
    }
    out
}

/// THE CLASSIFIER. `RefusalCost::None` unless the command's own shape says the
/// step stops something running or puts something back. Pure + total; never
/// spawns anything, never reads the filesystem, never panics.
pub fn refusal_cost_of(command: &str) -> RefusalCost {
    for seg in command_segments(command) {
        let toks = head_tokens(&seg);
        if let Some(cost) = segment_cost(&toks) {
            return cost;
        }
    }
    RefusalCost::None
}

fn segment_cost(toks: &[String]) -> Option<RefusalCost> {
    let verb = toks.first()?.as_str();
    let arg1 = toks.get(1).map(String::as_str).unwrap_or("");
    let args: Vec<&str> = toks.iter().skip(1).map(String::as_str).collect();

    // ── STOPS SOMETHING THAT IS RUNNING ─────────────────────────────────────
    if matches!(verb, "kill" | "pkill" | "killall") {
        return Some(RefusalCost::Costly(CostKind::LeavesItRunning));
    }
    if verb == "launchctl" && matches!(arg1, "bootout" | "stop" | "unload" | "kickstart") {
        // `kickstart` restarts rather than stops, but a restart of a wedged
        // service is a stop of the wedged instance; both leave it running.
        return Some(RefusalCost::Costly(CostKind::LeavesItRunning));
    }
    if verb == "systemctl" && matches!(arg1, "stop" | "kill") {
        return Some(RefusalCost::Costly(CostKind::LeavesItRunning));
    }
    if verb == "docker" && matches!(arg1, "stop" | "kill") {
        return Some(RefusalCost::Costly(CostKind::LeavesItRunning));
    }
    if verb == "git" && args.iter().any(|a| *a == "--abort") {
        // A merge / rebase / cherry-pick left half-applied is a repository in a
        // broken in-between state; refusing leaves it there.
        return Some(RefusalCost::Costly(CostKind::LeavesItRunning));
    }

    // ── PUTS BACK SOMETHING THAT IS GONE / UNDONE ───────────────────────────
    if verb == "git" {
        match arg1 {
            "revert" | "restore" => return Some(RefusalCost::Costly(CostKind::LeavesItLost)),
            "stash" if matches!(toks.get(2).map(String::as_str), Some("pop") | Some("apply")) => {
                return Some(RefusalCost::Costly(CostKind::LeavesItLost))
            }
            // `git checkout -- <path>` throws away local edits to RESTORE the
            // committed file. `git checkout <branch>` does not, so the `--` is
            // load-bearing and is required here.
            "checkout" if args.iter().any(|a| *a == "--") => {
                return Some(RefusalCost::Costly(CostKind::LeavesItLost))
            }
            _ => {}
        }
    }

    None
}

