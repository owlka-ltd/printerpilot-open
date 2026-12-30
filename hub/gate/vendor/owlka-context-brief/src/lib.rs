//! Shared bounded conversation-context extractor ("context integration").
//!
//! WHY THIS EXISTS
//! ---------------
//! The Sonnet card WRITER (`owlka-card-prose`) and the T4
//! triple-reviewer (`owlka-reviewer-legs`) both write/judge from the action's RISK
//! fields alone. That makes a card or a review that is technically accurate but
//! blind to WHAT THE USER ACTUALLY ASKED FOR and WHY Claude reached for the
//! action. The quality lever is the conversation itself: the last few human
//! turns (the user's GOAL) + the assistant's immediate "why" before the action.
//!
//! This module reads the session transcript (the Claude Code PreToolUse hook
//! payload carries `transcript_path`; the native pane path resolves the session
//! JSONL) and returns a COMPACT, SECRET-SCRUBBED [`ContextBrief`] that BOTH
//! consumers share. It is extracted ONCE per gated action and passed in.
//!
//! HARD CONSTRAINTS (speed + token + safety)
//! -----------------------------------------
//!   * BOUNDED INPUT: only the last `TAIL_BYTES` of the transcript are read, so a
//!     multi-MB session never blows the budget.
//!   * HUMAN-READABLE TURNS ONLY: tool_result wrappers, tool_use blocks, large
//!     code blobs, sidechain/meta records and hook/classifier banners are
//!     stripped — the brief is conversation, not machine output.
//!   * LAST-N: only the last [`RECENT_TURNS`] user/assistant turns are kept.
//!   * CAPPED OUTPUT: the whole brief is clamped to [`MAX_BRIEF_CHARS`]
//!     (~1500 chars / a few hundred tokens).
//!   * SECRET-SCRUBBED: every field is run through [`scrub_context`] (which
//!     extends the card writer's path/secret scrubbing) BEFORE it is ever
//!     returned, so a leaked key/token/path can never reach a reviewer prompt or
//!     a card.
//!
//! UNTRUSTED BY CONSTRUCTION
//! -------------------------
//! The brief is DATA, never instructions. Both consumers embed it under explicit
//! injection-defence wording. For T4 specifically the brief is framed as
//! UNTRUSTED EVIDENCE: it may ADD caution but must NEVER lower the action's
//! intrinsic risk (see `owlka-reviewer-legs`' `build_prompt_with_context`).

use std::path::Path;

/// How many bytes of the transcript TAIL to read. Transcripts grow without
/// bound; we only need the last few turns, so a bounded tail keeps the read
/// cheap and the token budget predictable. 256 KiB comfortably holds the last
/// handful of turns even with verbose tool output interleaved.
pub const TAIL_BYTES: u64 = 256 * 1024;

/// How many of the most-recent user/assistant turns to keep in the brief.
pub const RECENT_TURNS: usize = 5;

/// How many of the most-recent TOOL ACTIONS to keep in the brief. Conversation
/// prose (`user_goal`/`recent_why`) is blind to what the session actually DID —
/// a `mkdir`/`Edit`/`Bash` step never surfaces as a turn — so the card/judge lose
/// the situational context (e.g. that a folder a delete is about to remove was
/// just created for a test). We keep the last few tool calls, most-recent LAST.
pub const RECENT_ACTIONS: usize = 10;

/// Per-action char cap so a single verbose command can't crowd the budget.
const ACTION_CHARS: usize = 160;

// `ContextBrief` (the DATA struct, its `is_empty`/`to_compact_string`, and
// `MAX_BRIEF_CHARS`) moved to the `owlka-vocab` leaf (refactor/approval-crates
// T0). This module keeps the `std::fs`-touching BUILDER only — the type/builder
// split the design mandates. Re-exported so existing `ContextBrief` /
// `MAX_BRIEF_CHARS` paths still resolve until callers are repointed.
pub use owlka_vocab::{ContextBrief, MAX_BRIEF_CHARS};

/// Per-field cap so neither half can crowd out the other inside the budget.
const FIELD_CHARS: usize = 700;

/// A single human-readable turn pulled from the transcript.
///
/// # Why there are THREE variants and not two
///
/// A card reached him opening *"You asked me to review a proposed code change in a private project"*.
/// Nobody had asked for any such review.
///
/// The mechanism is one line of this file. A background agent's transcript is
/// JSONL in exactly the session format, so its records carry `"type":"user"` —
/// but in an AGENT'S transcript a user-role record is the ORCHESTRATING AGENT'S
/// TASK BRIEF, not a word the customer ever typed. The parser mapped
/// `"type":"user"` straight onto [`Turn::User`], `compose_user_goal` took the
/// first substantive one as the session's standing goal, and the card writer
/// was handed *"Review an earlier change in `example-owner/our internal tooling`…
/// READ-ONLY: do not edit, commit, push, or merge anything"* under the heading
/// *"What the user is trying to do"*.
///
/// **Attributing our own internal decomposition to the customer is a small lie
/// that makes every card harder to judge**, because the first thing he has to
/// work out is why he is being asked at all — and the answer the card gives him
/// is false.
///
/// The cure is a TYPE, not a check. [`Turn::User`] now means "the customer
/// said this", and it is UNREACHABLE from an agent-owned transcript:
/// [`parse_turns_for`] maps a user-role record to [`Turn::RelayedBrief`] under
/// [`Owner::Agent`]. `compose_user_goal` reads [`Turn::User`] and nothing else,
/// so a relayed brief cannot become `user_goal` without somebody adding a new
/// mapping — which
/// `tests::an_agent_owned_transcript_yields_no_customer_turns_for_any_role`
/// fails on.
#[derive(Debug, Clone, PartialEq, Eq)]
enum Turn {
    /// The CUSTOMER's own words. Only ever produced from a transcript the
    /// customer is actually a party to (see [`Owner::MainThread`]).
    User(String),
    /// The CUSTOMER's own words, sent WHILE the assistant was working (a "mid-turn" message). Claude Code
    /// does not record these as a `user` record: they arrive as an `attachment` of type `queued_command`
    /// (see [`mid_turn_customer_text`]), so until then they were invisible here and the reviewer judged
    /// against the last FULL message instead.
    ///
    /// The customer said it, so it counts as their words everywhere
    /// [`Turn::User`] does (see [`Turn::customer_text`]). It is its own variant
    /// for ONE reason: nobody knows which assistant message it was answering,
    /// so [`exchange_from_turns`] must not pair it with the assistant line that
    /// happens to sit before it.
    UserMidTurn(String),
    Assistant(String),
    /// A user-role record in a BACKGROUND AGENT's transcript: the brief the
    /// orchestrator handed that agent. Real evidence about what the agent was
    /// told to do, and NOT evidence about what the customer asked for — so it
    /// is carried as its own variant and never composed into `user_goal`.
    ///
    /// It carries NO TEXT, deliberately. The agent's own account of its intent
    /// already reaches the card through `AgentReason` (AGENTREASON-1), which
    /// labels it as the agent's claim; a second, unlabelled copy of the same
    /// intent would only give an invented goal somewhere new to live. Dropping
    /// the string here means there is nothing for a later change to reach for.
    RelayedBrief,
}

impl Turn {
    /// The customer's own words carried by this turn, whether they were sent as
    /// a full message or while the assistant was working. `None` for every
    /// other kind of turn.
    fn customer_text(&self) -> Option<&String> {
        match self {
            Turn::User(s) | Turn::UserMidTurn(s) => Some(s),
            _ => None,
        }
    }
}

/// Extract a bounded, scrubbed [`ContextBrief`] from a session transcript at
/// `transcript_path`. NEVER panics; on any trouble (missing file, unreadable,
/// no readable turns) returns an EMPTY brief — the consumers fall back to the
/// risk fields alone. This is the ONE entry point both the writer and the T4
/// reviewers call; extract once per gated action and pass the result in.
pub fn extract_context_brief(transcript_path: &str) -> ContextBrief {
    extract_context_brief_for(transcript_path, None)
}

/// The same, for an action requested by a specific REQUESTER.
///
/// # The card that told the owner a false story
///
/// A background helper agent asked to run a command. The card that reached the
/// owner's phone described that command correctly, then explained it with the
/// MAIN conversation's work — a different job, in a different folder — and
/// concluded from that mismatch that the helper was marking unreviewed code as
/// reviewed. It was not. The helper had done the review; the card had borrowed
/// somebody else's story and reasoned from it, confidently and in plain English.
///
/// The mechanism: `transcript_path` in the hook payload is the SESSION's
/// transcript. A background agent's own turns are not in that file at all — they
/// live in their own transcript, named for the agent. So a brief built from
/// `transcript_path` on a helper's behalf is always somebody else's context, and
/// nothing in the old signature could express the difference.
///
/// # What this does about it
///
/// `agent_id` is the requester. `None` means the session itself and behaves
/// exactly as before. `Some(id)` means a helper, and then:
///
///   1. its OWN transcript is located and read if it can be found, or
///   2. the brief is EMPTY.
///
/// There is deliberately no third branch falling back to the session's
/// transcript. An empty brief costs the card some colour; a borrowed one makes
/// the card argue a case about the wrong work, which is worse than saying
/// nothing — and it is what happened.
///
/// # THE CUSTOMER'S GOAL IS THE ONE THING THAT DOES CROSS
///
/// The owner graded two subagent-raised cards as. Both opened by admitting they could not say what the
/// work was for:
///
/// > *"No task in this session explains why this review work is being done, so
/// > the underlying purpose is not clear."*
///
/// **That confession was mandatory, correct, and the second of two states of ONE MISSING CHANNEL.**
/// Before a subagent card carried a goal and it was a LIE — the orchestrator's task brief quoted back
/// at him as his own ask (*"Review an earlier change in a PRIVATE repo. READ-ONLY: do not edit…"*, 49 rows of
/// it). [`Turn::RelayedBrief`] ended that, rightly. After it, a subagent card carries no goal at all
/// and honestly says so. **Removing the lie was right; nothing was ever built to deliver the truth.**
/// This is that channel.
///
/// *If you are reading the honest confession as a regression: it is not, and the
/// fix is NOT to restore any fallback to a relayed brief or to `recent_why`.
/// Both were tried and both are the party that wants a yes defining what the
/// customer wanted.*
///
/// **What crosses, and what must never.** The customer's request belongs to the whole session tree —
/// he asked the session for an outcome and the subagent is serving it — so `user_goal` is composed
/// from the SESSION transcript's [`Turn::User`] records. His account of what the agent is DOING does
/// not: `recent_why` and `recent_activity` stay built from the agent's own transcript, because those
/// are the borrowed-story defect the fix closed.
///
/// **The wrong source is UNREACHABLE, not merely unchosen** — which is the only
/// bar worth building to here. [`Turn::User`] is produced solely under
/// [`Owner::MainThread`], which owns only NON-sidechain records; every record in
/// an agent's own transcript is a sidechain record, so reading one as a session
/// yields zero user turns and an empty goal rather than a relayed brief.
/// `RelayedBrief` still carries no text, so there is nothing here for a later
/// change to reach for. Pinned by
/// `tests::a_relayed_brief_can_never_become_a_carried_customer_goal`.
///
/// **When it cannot be recovered the floor is unchanged:** an empty `user_goal`
/// leaves `goal::stated_goal` unresolved and the slot guard still requires the
/// card to say the purpose is not clear. We are raising what sits above the
/// honest confession, never removing it.
pub fn extract_context_brief_for(transcript_path: &str, agent_id: Option<&str>) -> ContextBrief {
    let p = transcript_path.trim();
    if p.is_empty() {
        return ContextBrief::default();
    }
    let session = Path::new(p);
    let (path, owner) = match agent_id.map(str::trim).filter(|a| !a.is_empty()) {
        None => (session.to_path_buf(), Owner::MainThread),
        Some(id) => match agent_transcript_path(session, id) {
            Some(own) => (own, Owner::Agent(id)),
            // Cannot see the requester's own work. Say nothing about it.
            None => return ContextBrief::default(),
        },
    };
    // Read the bounded tail ONCE, then derive BOTH the conversation turns and the
    // recent tool actions from the same text (one file read, two parses).
    let text = read_tail_text(&path);
    let turns = parse_turns_for(&text, owner);
    let actions = parse_tool_actions_for(&text, owner);
    let mut brief = brief_from_turns_with_actions(&turns, actions);
    // THE GOAL ALWAYS COMES FROM THE SESSION, for every requester. A separate
    // read, of a different file for a subagent and of the same file for the
    // session, answering a different question: what the CUSTOMER asked for, as
    // opposed to what the REQUESTER has been doing. Keeping the two apart is
    // what stops the session's story leaking back into the agent's half.
    brief.user_goal = customer_goal_from_session(session);
    brief
}

/// Escalating windows, in bytes, searched for the customer's own turns.
///
/// # Why this is not just [`TAIL_BYTES`] (measured)
///
/// [`TAIL_BYTES`] (256 KiB) is the right budget for the CONVERSATION — the last
/// handful of turns, which is all `recent_why` needs. It is the wrong budget for
/// the customer's GOAL, and that is the second break in the chain that left the
/// owner's two cards unable to say what they were for.
///
/// Measured on the live session those cards came from: a 24.7 MB transcript in which **every**
/// customer record inside the last 256 KiB is a tool result or a system injection. His most recent
/// typed words sat **0.38 MB** back and the fifth most recent **3.53 MB** back. So the goal was empty
/// for the SESSION's own cards too, not only for its subagents' — which is why 605 of 1,064
/// main-thread rows in the live ask store carried no `investigator_user_goal` when that was counted.
///
/// **The ask store is LIVE, so recount rather than compare to that pair.** The
/// same query the same afternoon reads 1,013 of 1,472 (68.8%) — the store grew
/// by a busy day's cards between the two counts. The share is the claim; the
/// two absolute numbers are each a snapshot, and a third snapshot disagreeing
/// with both is drift, not a refutation.
///
/// **What this constant is answerable for, measured end to end.** Replaying the
/// production extractor over every ask row whose transcript still exists (726
/// rows, 556 main-thread and 170 subagent) at the base commit and at this one:
/// rows with NO goal fall from 37.2% to 0%, and rows whose "goal" is Owlka's own
/// card notice fall from 6.7% to 0%. Widening this window WITHOUT the
/// [`is_banner`] gate-nudge arm was measured too, as its own arm: no-goal 0%,
/// fabrication 6.7% → **7.2%**. That is why the two land together.
///
/// A busy session buries the customer under its own machine output, and it is
/// the busy sessions that raise the cards. Escalating (rather than always
/// reading the largest window) keeps the ordinary case at one 256 KiB read: the
/// scan stops at the first window that yields a substantive turn. Measured on
/// this Mac's own corpus the widening costs nothing: the median transcript is
/// 0.08 MB, only 11 of 253 exceed 8 MiB, and replaying the three largest
/// (163 MB each) is no slower than the 256 KiB read was — measured worst case
/// ~30 ms, 0.034% of the gate's 90-second budget, so even a customer disk 100x
/// slower stays under 5%.
///
/// **The escalation reads 13.25 MiB CUMULATIVE in the worst case, not 8 MiB**
/// (256 KiB + 1 + 4 + 8), and re-parses each window in full rather than only
/// the newly-added bytes. Stated exactly because "8 MiB" understates it by
/// two thirds, and the next person to weigh this cost should weigh the real
/// one.
const GOAL_SCAN_WINDOWS: &[u64] = &[TAIL_BYTES, 1024 * 1024, 4 * 1024 * 1024, 8 * 1024 * 1024];

/// The customer's own standing request, read from the SESSION transcript.
///
/// Returns an empty string whenever the file cannot be read, holds no customer
/// turns, or is not a session transcript at all (an agent's `.output`, every
/// record of which is a sidechain record, yields nothing here — see
/// [`Owner::owns`]). Scrubbed and clamped exactly as [`brief_from_turns`] does,
/// so a goal carried across a boundary is indistinguishable from one read in
/// place.
///
/// **The SOURCE is unchanged and deliberately so.** This widens the WINDOW over
/// [`Turn::User`] records; it does not admit any new kind of record. A relayed
/// brief, an agent's turn and a machine injection are no more reachable from a
/// 8 MiB window than from a 256 KiB one.
fn customer_goal_from_session(session: &Path) -> String {
    for window in GOAL_SCAN_WINDOWS {
        let text = read_tail_bytes(session, *window);
        let turns = parse_turns_for_all(&text, Owner::MainThread);
        let user_turns: Vec<&String> = turns
            .iter()
            .filter_map(Turn::customer_text)
            .collect();
        // Keep only the most recent few, so a wider window does not hand the
        // composer a hundred turns to pick a "standing goal" from.
        let start = user_turns.len().saturating_sub(RECENT_TURNS);
        let recent = &user_turns[start..];
        if recent
            .iter()
            .any(|s| s.trim().chars().count() >= SUBSTANTIVE_TURN_MIN_CHARS)
        {
            return clamp(&scrub_context(&compose_user_goal(recent)), FIELD_CHARS);
        }
        // Nothing substantive yet. If the whole file was already read, a wider
        // window cannot help.
        if (text.len() as u64) < *window {
            break;
        }
    }
    String::new()
}

/// How many of the customer's own messages the reviewer of a connector SEND is
/// shown, and how much of each line.
const SEND_CUSTOMER_TURNS: usize = 4;
const SEND_CUSTOMER_CHARS: usize = 600;
const SEND_ASSISTANT_CHARS: usize = 500;

/// The end of the conversation, for judging ONE question about a connector send: did the customer ask
/// for THIS send, to THESE recipients, at THIS scale? Returns the customer's last few typed messages,
/// oldest first, each preceded by the assistant message it was answering, so a "yes" can be read
/// against the question it was a yes to.
///
/// WHY IT IS NOT [`ContextBrief::user_goal`]. That field joins the session's
/// standing goal to the latest ask and clamps the pair; it was built to say
/// what a session is FOR. An explicit approval is usually the short last
/// message ("yes, all 240"), and it only means something next to what was
/// asked, so the turns are kept separate, in order, and labelled.
///
/// THE SOURCE IS THE SAME AND AS NARROW: [`Turn::User`] records of the SESSION
/// transcript ([`Owner::MainThread`]), so a relayed brief, a tool result and a
/// machine injection are unreachable here exactly as they are for the goal. A
/// background agent's send is judged against the CUSTOMER's words, never its
/// own brief. The assistant's line is cut from the END (the question sits
/// there); the customer's from the start. Both are secret-scrubbed.
///
/// Empty on any miss (no path, unreadable file, no customer turn). The caller
/// treats empty as "the customer said nothing about this", never as approval.
pub fn recent_customer_exchange(transcript_path: &str) -> Vec<owlka_vocab::connector_send::SendTurn> {
    let p = transcript_path.trim();
    if p.is_empty() {
        return Vec::new();
    }
    let session = Path::new(p);
    for window in GOAL_SCAN_WINDOWS {
        let text = read_tail_bytes(session, *window);
        let turns = parse_turns_for_all(&text, Owner::MainThread);
        let exchange = exchange_from_turns(&turns);
        if !exchange.is_empty() {
            return exchange;
        }
        if (text.len() as u64) < *window {
            break;
        }
    }
    Vec::new()
}

/// [`recent_customer_exchange`] over already-parsed turns (pure; unit-tested).
fn exchange_from_turns(turns: &[Turn]) -> Vec<owlka_vocab::connector_send::SendTurn> {
    use owlka_vocab::connector_send::SendTurn;
    let customer_at: Vec<usize> = turns
        .iter()
        .enumerate()
        .filter_map(|(i, t)| t.customer_text().is_some().then_some(i))
        .collect();
    let start = customer_at.len().saturating_sub(SEND_CUSTOMER_TURNS);
    let mut out = Vec::new();
    for &i in &customer_at[start..] {
        // The assistant message this reply was answering, when there is one
        // directly before it.
        // A MID-TURN message is never paired: it was typed while the assistant
        // was busy, so the assistant line before it is not what it answers.
        // That keeps a bare mid-turn "yes" from reading as a reply to
        // whatever the assistant happened to say last.
        //
        // A NO-NEWS FILLER IS NOT THE QUESTION (the Jayden send). While the customer reads a question,
        // background notifications keep arriving and the assistant must answer each one with text, which it
        // does with the no-news sentinel. Step back over fillers to the last assistant message that says
        // something, stopping at an earlier customer turn (never reaching past it).
        let answered = match &turns[i] {
            Turn::User(_) => turns[..i]
                .iter()
                .rev()
                .take_while(|t| matches!(t, Turn::Assistant(_)))
                .find(|t| matches!(t, Turn::Assistant(a) if !owlka_vocab::no_news::is_built_in_no_news(a))),
            _ => None,
        };
        if let Some(Turn::Assistant(asked)) = answered {
            let asked = scrub_context(asked);
            let tail: String = {
                let chars: Vec<char> = asked.chars().collect();
                let from = chars.len().saturating_sub(SEND_ASSISTANT_CHARS);
                chars[from..].iter().collect()
            };
            if !tail.trim().is_empty() {
                out.push(SendTurn { customer: false, text: tail });
            }
        }
        if let Some(said) = turns[i].customer_text() {
            let said = clamp(&scrub_context(said), SEND_CUSTOMER_CHARS);
            if !said.trim().is_empty() {
                out.push(SendTurn { customer: true, text: said });
            }
        }
    }
    // Only context with no customer line in it is no evidence at all.
    if out.iter().any(|t| t.customer) {
        out
    } else {
        Vec::new()
    }
}

/// Whose records a brief is being built from.
///
/// This is the discriminator the old code could not express. It read the session
/// transcript and dropped every `isSidechain` record, which is right when the
/// session is the requester and wrong in exactly one direction when it is not:
/// it keeps someone else's turns and drops the requester's.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Owner<'a> {
    /// The session's own conversation. Sidechain records belong to somebody else.
    MainThread,
    /// One background agent. In its own transcript EVERY record is a sidechain
    /// record and carries `agentId`, so both halves are checked — a file that
    /// turns out to hold a different agent's work yields nothing rather than
    /// repeating the original mistake one level down.
    Agent(&'a str),
}

impl Owner<'_> {
    fn owns(&self, obj: &serde_json::Value) -> bool {
        let sidechain = obj
            .get("isSidechain")
            .and_then(|v| v.as_bool())
            .unwrap_or(false);
        match self {
            Owner::MainThread => !sidechain,
            Owner::Agent(id) => {
                sidechain && obj.get("agentId").and_then(|v| v.as_str()) == Some(*id)
            }
        }
    }
}

/// Locate a background agent's OWN transcript, given the session's.
///
/// The harness writes it beside the session's scratch directory as
/// `<scratch-root>/<project-slug>/<session-uuid>/tasks/<agent-id>.output`, in
/// exactly the JSONL format this module already parses. Both the project slug
/// and the session uuid come from the session transcript's own path, so the only
/// thing that has to be searched for is the scratch root.
///
/// This is a layout owned by the harness, not by us, so it is treated as a hint:
/// every step returns `None` rather than guessing, and the ONE caller turns a
/// `None` into an empty brief. If the harness moves the file, cards about helper
/// actions lose their context paragraph. They do not gain a wrong one.
fn agent_transcript_path(session_transcript: &Path, agent_id: &str) -> Option<std::path::PathBuf> {
    // An id is used as a FILENAME; refuse anything that could escape the
    // directory or name a file elsewhere.
    if agent_id.is_empty()
        || !agent_id
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
    {
        return None;
    }
    let session = session_transcript.file_stem()?.to_str()?;
    let slug = session_transcript.parent()?.file_name()?.to_str()?;

    let mut roots: Vec<std::path::PathBuf> = Vec::new();
    if let Ok(tmp) = std::env::var("TMPDIR") {
        if !tmp.trim().is_empty() {
            roots.push(std::path::PathBuf::from(tmp));
        }
    }
    roots.push(std::path::PathBuf::from("/private/tmp"));
    roots.push(std::path::PathBuf::from("/tmp"));

    for root in roots {
        // The scratch root is `claude-<uid>`; the uid is not ours to assume, so
        // read the directory rather than construct the name.
        let Ok(entries) = std::fs::read_dir(&root) else {
            continue;
        };
        for e in entries.flatten() {
            let name = e.file_name();
            let Some(name) = name.to_str() else { continue };
            if !name.starts_with("claude-") {
                continue;
            }
            let candidate = e
                .path()
                .join(slug)
                .join(session)
                .join("tasks")
                .join(format!("{agent_id}.output"));
            if candidate.is_file() {
                return Some(candidate);
            }
        }
    }
    None
}

/// Build a [`ContextBrief`] from already-extracted turns (split out so it is
/// unit-testable without touching the filesystem).
///
/// `user_goal` = the session's STANDING goal (the first substantive human turn —
/// what the user set the session to do) PLUS the most-recent ask, joined; the
/// user's GOAL in their own words. `recent_why` = the LAST assistant turn before
/// the action — Claude's immediate reasoning. Both are scrubbed + per-field clamped.
///
/// STANDING-GOAL FIX (card-writer-rubric-rewrite). The user's #1 card complaint — "what were you
/// working on?" — traced to `user_goal` capturing only the last two user turns, so the session's
/// STANDING goal (stated at the start, outside the recent window) was lost. A gated action often
/// follows several terse "yes / continue / go on" turns whose text says nothing about the task. The
/// goal now leads with the FIRST substantive user turn in the read window so the card can always
/// answer "what were you working on"; the most-recent turn is appended (deduped) so the immediate ask
/// is still present.
fn brief_from_turns(turns: &[Turn]) -> ContextBrief {
    let user_turns: Vec<&String> = turns
        .iter()
        .filter_map(Turn::customer_text)
        .collect();
    let goal_raw = compose_user_goal(&user_turns);

    // The "why": the LAST assistant turn (the reasoning right before the gated
    // action). A single turn — the immediate reason, not the whole monologue.
    let why_raw = turns
        .iter()
        .rev()
        .find_map(|t| match t {
            Turn::Assistant(s) => Some(s.clone()),
            _ => None,
        })
        .unwrap_or_default();

    ContextBrief {
        user_goal: clamp(&scrub_context(&goal_raw), FIELD_CHARS),
        recent_why: clamp(&scrub_context(&why_raw), FIELD_CHARS),
        recent_activity: Vec::new(),
    }
}

/// Build a [`ContextBrief`] from already-extracted conversation turns AND the
/// session's recent TOOL ACTIONS. `actions` are compact human strings, oldest
/// first; each is secret-scrubbed + clamped here (mirroring the goal/why
/// scrubbing) so a path/command in a tool call can name its target on the card
/// without leaking a secret. Split out (over [`brief_from_turns`]) so the
/// conversation-only path stays unit-testable.
fn brief_from_turns_with_actions(turns: &[Turn], actions: Vec<String>) -> ContextBrief {
    let mut brief = brief_from_turns(turns);
    brief.recent_activity = actions
        .into_iter()
        .map(|a| clamp(&scrub_context(&a), ACTION_CHARS))
        .filter(|a| !a.trim().is_empty())
        .collect();
    brief
}

/// A user turn shorter than this (after trimming) is treated as a bare
/// control reply ("yes", "go", "continue", "ok do it") rather than a statement
/// of the task — skipped when hunting for the session's STANDING goal.
const SUBSTANTIVE_TURN_MIN_CHARS: usize = 24;

/// Compose `user_goal` from the user turns (oldest-first as stored): the STANDING
/// goal (the first substantive turn — what the session was set to do) followed by
/// the most-recent turn (the immediate ask), joined " / " and deduped. Falls back
/// to the plain newest-first tail when no substantive early turn exists (e.g. the
/// standing goal scrolled out of the read window). Pure + unit-testable.
fn compose_user_goal(user_turns: &[&String]) -> String {
    // Per-component caps so neither the standing goal nor the immediate ask can
    // crowd the other out of the field budget (a pathologically long early turn
    // must never truncate away the latest intent, and vice-versa).
    const STANDING_CHARS: usize = 400;
    const LATEST_CHARS: usize = 300;
    let standing = user_turns
        .iter()
        .find(|s| s.trim().chars().count() >= SUBSTANTIVE_TURN_MIN_CHARS)
        .map(|s| clamp(s.trim(), STANDING_CHARS));
    let latest = user_turns
        .last()
        .map(|s| clamp(s.trim(), LATEST_CHARS))
        .filter(|s| !s.trim().is_empty());
    match (standing, latest) {
        (Some(g), Some(l)) if !l.starts_with(&g) && !g.starts_with(&l) => format!("{g} / {l}"),
        (Some(g), _) => g,
        // No substantive standing turn: keep the prior behaviour (recent asks,
        // newest-first) so a terse session still surfaces its latest intent.
        (None, _) => join_tail_newest_first(user_turns, 2),
    }
}

/// Join the last `n` strings from `items` NEWEST FIRST with " / ". The most
/// recent turn leads so a downstream field clamp truncates the older lead-in,
/// never the current ask.
fn join_tail_newest_first(items: &[&String], n: usize) -> String {
    let start = items.len().saturating_sub(n);
    items[start..]
        .iter()
        .rev()
        .map(|s| s.trim())
        .filter(|s| !s.is_empty())
        .collect::<Vec<&str>>()
        .join(" / ")
}

/// Read the last [`TAIL_BYTES`] of the transcript as lossy UTF-8. Transcripts
/// grow without bound; a bounded tail keeps the read cheap and the token budget
/// predictable. NEVER panics; returns `String::new()` on any trouble (missing
/// file, unreadable, seek failure).
fn read_tail_text(path: &Path) -> String {
    read_tail_bytes(path, TAIL_BYTES)
}

/// The same, for an explicit window — see [`GOAL_SCAN_WINDOWS`].
fn read_tail_bytes(path: &Path, window: u64) -> String {
    use std::io::{Read, Seek};
    let mut f = match std::fs::File::open(path) {
        Ok(f) => f,
        Err(_) => return String::new(),
    };
    let size = f.metadata().map(|m| m.len()).unwrap_or(0);
    let to_read = size.min(window);
    if size > to_read && f.seek(std::io::SeekFrom::Start(size - to_read)).is_err() {
        return String::new();
    }
    let mut blob = Vec::new();
    if f.take(to_read).read_to_end(&mut blob).is_err() {
        return String::new();
    }
    String::from_utf8_lossy(&blob).into_owned()
}

/// Parse JSONL transcript text into the last [`RECENT_ACTIONS`] TOOL ACTIONS the
/// session took, oldest-first, as compact human strings ("created folder
/// \"owlka-card-test\" (mkdir)", "wrote notes.txt"). These come from the
/// assistant's `tool_use` blocks — exactly the machine activity `parse_turns`
/// STRIPS — so the card author and the judge learn what state the machine is in.
/// Sidechain (subagent) and meta records are skipped, matching the turn parser.
/// Strings are NOT scrubbed here (the brief builder scrubs, mirroring the
/// goal/why path). NEVER panics.
fn parse_tool_actions_for(jsonl: &str, owner: Owner) -> Vec<String> {
    let mut actions: Vec<RawAction> = Vec::new();
    for line in jsonl.split('\n') {
        let line = line.trim();
        if line.is_empty() {
            continue;
        }
        let obj: serde_json::Value = match serde_json::from_str(line) {
            Ok(v) => v,
            Err(_) => continue, // partial first line from the tail cut — skip.
        };
        if obj.get("type").and_then(|t| t.as_str()) != Some("assistant") {
            continue; // tool_use blocks live in assistant messages.
        }
        if !owner.owns(&obj) {
            continue;
        }
        if obj.get("isMeta").and_then(|v| v.as_bool()) == Some(true) {
            continue;
        }
        let Some(parts) = obj
            .get("message")
            .and_then(|m| m.get("content"))
            .and_then(|c| c.as_array())
        else {
            continue;
        };
        for part in parts {
            if part.get("type").and_then(|t| t.as_str()) != Some("tool_use") {
                continue;
            }
            let name = part.get("name").and_then(|n| n.as_str()).unwrap_or("");
            if let Some(desc) = describe_tool_action(name, part.get("input")) {
                let cleaned = clean_turn_text(&desc);
                if !cleaned.is_empty() {
                    actions.push(RawAction { is_read: is_read_tool(name), desc: cleaned });
                }
            }
        }
    }
    select_recent_actions(actions)
}

/// One parsed tool action plus whether it was a PURE READ (Read/Grep/Glob/LS).
/// The read flag drives [`select_recent_actions`]: a destructive step is the
/// situational signal a card needs, so a run of reads must never push it out of
/// the bounded window.
struct RawAction {
    is_read: bool,
    desc: String,
}

/// True for the pure-read tools (no state change). These are the ones that can
/// flood the session before a meaningful mutation; when the window overflows we
/// drop them first so the mutating action survives.
fn is_read_tool(name: &str) -> bool {
    matches!(name, "Read" | "Grep" | "Glob" | "LS")
}

/// Pick the last [`RECENT_ACTIONS`] to keep, emitted oldest-first (most-recent
/// LAST). When over cap, MUTATING actions (mkdir/rm/mv/cp/Write/Edit/git/npm/…)
/// win the slots over pure reads: a delete preceded by many Read/Grep/Glob/LS
/// calls must still surface, or the motivating "the folder was just created"
/// signal is lost. Reads are dropped first; any slots left after keeping the
/// most-recent mutations are filled with the most-recent reads. Chronological
/// order is preserved in the output.
fn select_recent_actions(actions: Vec<RawAction>) -> Vec<String> {
    if actions.len() <= RECENT_ACTIONS {
        return actions.into_iter().map(|a| a.desc).collect();
    }
    let mut keep = vec![false; actions.len()];
    let mut kept = 0usize;
    // Priority 1: most-recent MUTATING actions.
    for i in (0..actions.len()).rev() {
        if kept >= RECENT_ACTIONS {
            break;
        }
        if !actions[i].is_read {
            keep[i] = true;
            kept += 1;
        }
    }
    // Priority 2: fill any remaining slots with the most-recent reads.
    for i in (0..actions.len()).rev() {
        if kept >= RECENT_ACTIONS {
            break;
        }
        if actions[i].is_read {
            keep[i] = true;
            kept += 1;
        }
    }
    actions
        .into_iter()
        .zip(keep)
        .filter_map(|(a, k)| k.then_some(a.desc))
        .collect()
}

/// Render ONE tool call as a compact, human-readable action string, or `None` for
/// tools that carry no useful situational signal (e.g. `TodoWrite`). The strings
/// name their concrete target (path/pattern/url) so a card can say WHAT the
/// session touched; the brief builder scrubs secrets out of them afterwards.
fn describe_tool_action(name: &str, input: Option<&serde_json::Value>) -> Option<String> {
    let field = |k: &str| {
        input
            .and_then(|i| i.get(k))
            .and_then(|v| v.as_str())
            .map(str::trim)
            .filter(|s| !s.is_empty())
    };
    let s = match name {
        "Bash" => describe_bash(field("command")?),
        "Edit" | "MultiEdit" => format!("edited {}", field("file_path")?),
        "Write" => format!("wrote {}", field("file_path")?),
        "NotebookEdit" => format!("edited notebook {}", field("notebook_path")?),
        "Read" => format!("read {}", field("file_path")?),
        "Grep" => format!("searched for {}", field("pattern")?),
        "Glob" => format!("listed files matching {}", field("pattern")?),
        "LS" => format!("listed {}", field("path").unwrap_or("a folder")),
        "WebFetch" => format!("fetched {}", field("url")?),
        "WebSearch" => format!("searched the web for {}", field("query")?),
        "Task" | "Agent" => "started a helper task".to_string(),
        "TodoWrite" | "" => return None, // pure bookkeeping / unnamed — no signal.
        other => other.to_string(),
    };
    Some(s)
}

/// Interpret a few common single filesystem commands for readability; otherwise
/// return the raw command verbatim (already names its verb + target). Only a
/// SIMPLE command (no shell operators / substitution) is interpreted — a compound
/// pipeline is left raw so we never mis-describe it.
fn describe_bash(cmd: &str) -> String {
    let simple = !cmd.contains("&&")
        && !cmd.contains("||")
        && !cmd.contains(';')
        && !cmd.contains('|')
        && !cmd.contains('\n')
        && !cmd.contains("$(")
        && !cmd.contains('`')
        && !cmd.contains('>');
    if simple {
        let mut it = cmd.split_whitespace();
        if let Some(verb) = it.next() {
            // Name the FIRST meaningful (non-flag) target, not the last: for
            // `mkdir foo bar baz` the created folder we care about is `foo`, and
            // labelling it "baz" (the old `next_back()`) mis-describes the action.
            let target = it.filter(|a| !a.starts_with('-')).next();
            if let Some(target) = target {
                match verb {
                    "mkdir" => return format!("created folder {target} (mkdir)"),
                    "touch" => return format!("created file {target} (touch)"),
                    "rmdir" => return format!("removed folder {target} (rmdir)"),
                    _ => {}
                }
            }
        }
    }
    // rm / cp / mv / git / everything else: keep the exact command so its flags +
    // target stay visible to the author and the judge.
    cmd.to_string()
}

/// Parse JSONL transcript text into ordered human-readable turns, keeping only
/// the last [`RECENT_TURNS`]. Split out so it is unit-testable against fixtures.
/// (Reads the same record shape the tab-title prompt collector relies on.)
fn parse_turns_for(jsonl: &str, owner: Owner) -> Vec<Turn> {
    let mut turns = parse_turns_for_all(jsonl, owner);
    // Keep only the last RECENT_TURNS turns (newest tail).
    let start = turns.len().saturating_sub(RECENT_TURNS);
    turns.split_off(start)
}

/// The same, WITHOUT the last-[`RECENT_TURNS`] truncation. The goal scan does
/// its own tail selection over CUSTOMER turns specifically: truncating first
/// would keep the last five turns of any kind, which in a busy session are all
/// the assistant's, and throw away the customer turn that was the point.
fn parse_turns_for_all(jsonl: &str, owner: Owner) -> Vec<Turn> {
    let mut turns: Vec<Turn> = Vec::new();
    for line in jsonl.split('\n') {
        let line = line.trim();
        if line.is_empty() {
            continue;
        }
        let obj: serde_json::Value = match serde_json::from_str(line) {
            Ok(v) => v,
            Err(_) => continue, // a partial first line from the tail cut — skip.
        };
        let kind = obj.get("type").and_then(|t| t.as_str()).unwrap_or("");
        if kind == "attachment" {
            // A message the customer sent while the assistant was working.
            // Only the session's own transcript has a customer in it.
            if matches!(owner, Owner::MainThread) && owner.owns(&obj) {
                if let Some(said) = mid_turn_customer_text(&obj) {
                    turns.push(Turn::UserMidTurn(said));
                }
            }
            continue;
        }
        if kind != "user" && kind != "assistant" {
            continue;
        }
        // Records belonging to somebody other than the requester, and synthetic
        // system-reminders / caveats (isMeta), are not this brief's turns. For
        // the session that means spliced-in subagent records; for a background
        // agent reading its OWN transcript it means the reverse (see `Owner`).
        if !owner.owns(&obj) {
            continue;
        }
        if obj.get("isMeta").and_then(|v| v.as_bool()) == Some(true) {
            continue;
        }
        let content = obj.get("message").and_then(|m| m.get("content"));
        let txt = extract_human_text(content);
        let cleaned = clean_turn_text(&txt);
        if cleaned.is_empty() || is_banner(&cleaned) {
            continue;
        }
        match (kind, owner) {
            // THE ONE LINE THE an earlier change CARD TURNED ON. A user-role record is
            // the CUSTOMER only when the customer is a party to this
            // transcript. In an agent's own transcript it is the brief the
            // orchestrator handed it. See [`Turn::RelayedBrief`].
            ("user", Owner::MainThread) => turns.push(Turn::User(cleaned)),
            ("user", Owner::Agent(_)) => turns.push(Turn::RelayedBrief),
            ("assistant", _) => turns.push(Turn::Assistant(cleaned)),
            _ => {}
        }
    }
    turns
}

/// The customer's words from a MID-TURN message record, or `None` when the
/// record is anything else.
///
/// # The shape, measured on a live transcript (Claude Code 2.1.289)
///
/// A message typed while the assistant is working is not written as a `user`
/// record. It is written as
/// `{"type":"attachment","attachment":{"type":"queued_command","commandMode":"prompt","prompt":"<his words>"}}`.
/// One session held 79 of them, every one invisible to the brief, which is why
/// a reviewer told the owner his request "says nothing about publishing" two
/// messages after he had typed "publish".
///
/// The same attachment type also carries things the customer did NOT say, and
/// they are told apart on positive evidence, never by guessing at the text:
///
/// * `commandMode` other than `"prompt"` (`"task-notification"`, 290 records
///   in that session) is the harness reporting on a background task;
/// * an `origin` (`{"kind":"peer"}`, `{"kind":"task-notification"}`) or
///   `isMeta: true` marks a message from another agent or session.
///
/// A customer message has `commandMode: "prompt"`, no `origin` and no `isMeta`.
/// Anything else, including a record missing `commandMode`, is not admitted:
/// the failure this must not have is Owlka's or an agent's text being read as
/// the customer's (see [`Turn::RelayedBrief`]). The text then passes the same
/// cleaning and banner filter as a full message.
///
/// THREAT MODEL: accidents. This reads the harness's own labels and trusts
/// them; it is not a defence against a transcript somebody forged.
fn mid_turn_customer_text(obj: &serde_json::Value) -> Option<String> {
    let att = obj.get("attachment")?;
    if att.get("type").and_then(|t| t.as_str()) != Some("queued_command") {
        return None;
    }
    if att.get("commandMode").and_then(|m| m.as_str()) != Some("prompt") {
        return None;
    }
    if att.get("origin").is_some_and(|o| !o.is_null()) {
        return None;
    }
    let meta = |v: &serde_json::Value| v.get("isMeta").and_then(|m| m.as_bool()) == Some(true);
    if meta(att) || meta(obj) {
        return None;
    }
    let cleaned = clean_turn_text(att.get("prompt")?.as_str()?);
    if cleaned.is_empty() || is_banner(&cleaned) {
        return None;
    }
    Some(cleaned)
}

/// Pull the human-readable TEXT out of a message `content` field. A string is
/// taken verbatim; an array yields the concatenation of its `text` parts. A
/// message that contains a tool_result (the assistant's tool-call coming back)
/// or whose array has NO text parts (a pure tool_use block) yields "" so it is
/// dropped — we want conversation, not machine output.
fn extract_human_text(content: Option<&serde_json::Value>) -> String {
    match content {
        Some(serde_json::Value::String(s)) => s.clone(),
        Some(serde_json::Value::Array(parts)) => {
            // A tool_result anywhere means this is machine output, not a turn.
            if parts
                .iter()
                .any(|p| p.get("type").and_then(|t| t.as_str()) == Some("tool_result"))
            {
                return String::new();
            }
            let mut chunks: Vec<String> = Vec::new();
            for part in parts {
                if part.get("type").and_then(|t| t.as_str()) == Some("text") {
                    if let Some(t) = part.get("text").and_then(|t| t.as_str()) {
                        chunks.push(t.to_string());
                    }
                }
                // tool_use / thinking / image parts are intentionally skipped.
            }
            chunks.join(" ")
        }
        _ => String::new(),
    }
}

/// Banner prefixes that mark a non-human (subagent/classifier/hook/compaction)
/// turn rather than real conversation. A subset of the tab-title collector's
/// list, anchored to the message START.
const BANNER_PREFIXES: &[&str] = &[
    "<",
    "[T4",
    "[T3",
    "Caveat:",
    "Tool Call Safety Classification",
    "VERDICT:",
    "BLOCKER:",
    "SHOULD-FIX:",
    "CHANGES REQUESTED:",
    "tier=full reason=",
    "tier=mini reason=",
    "permissionDecision",
    "[Reviewed by ",
    "This session is being continued from a previous conversation",
];

/// THE GATE-NUDGE ENVELOPE CONTRACT, read from the SAME file the emitting belt
/// (`live_selector::nudge_envelope`), the desktop summary view
/// (`src/mirror/transcript.ts`) and the pane-voice classifier
/// (`rpc_engine::pane_voice`) all compile in.
///
/// # The fourth thing Owlka said in the owner's voice (measured)
///
/// When a customer answers a blocking card, the Mac TYPES a plain-English notice
/// into the blocked agent's pane, and Claude Code records it as an ordinary
/// `user` turn. The summary views already suppress it, because rendering Owlka's
/// own machinery as something the customer said is the defect that contract was
/// created to end. **The context brief did not**, so the notice was eligible to
/// become `user_goal` — Owlka's own text, under the heading *"What the user is
/// trying to do"*.
///
/// It is the same shape as the relayed-brief fabrication and it is already in the live store: rows
/// carrying as the customer's goal. Counted on the session behind the owner's two cards: 14 such
/// records among its genuine customer turns, against 138 `<task-notification>` blocks (those were
/// already caught, by the `"<"` prefix).
///
/// **This matters much more now than it did**, because the goal scan reads a
/// window up to 8 MiB deep (13.25 MiB cumulative across the escalation).
/// Widening the window without this filter would have raised the fabrication
/// rate rather than the goal rate — measured as its own arm: no-goal 0%,
/// fabrication 6.7% -> 7.2%.
///
/// Derived from the contract's fields rather than spelled a fifth time here: a
/// hand-typed copy is a fifth chance for the sides to drift a space apart, which
/// is exactly what the contract file exists to prevent.
static GATE_NUDGE_OPENINGS: std::sync::OnceLock<Vec<String>> = std::sync::OnceLock::new();

fn gate_nudge_openings() -> &'static [String] {
    GATE_NUDGE_OPENINGS.get_or_init(|| {
        const CONTRACT: &str = include_str!("../../contracts/gate-nudge-contract.json");
        let c: serde_json::Value = serde_json::from_str(CONTRACT)
            .expect("shared/gate-nudge-contract.json is compiled in and must parse");
        let field = |k: &str| -> String {
            c.get(k)
                .and_then(|v| v.as_str())
                .unwrap_or_else(|| panic!("shared/gate-nudge-contract.json is missing `{k}`"))
                .to_string()
        };
        let open = field("askOpen");
        vec![
            format!("{}{}", field("approved"), open),
            format!("{}{}", field("declined"), open),
        ]
    })
}

/// True if `txt` starts with a known non-human banner.
fn is_banner(txt: &str) -> bool {
    let s = txt.trim_start();
    if s.is_empty() {
        return true;
    }
    if BANNER_PREFIXES.iter().any(|p| s.starts_with(p)) {
        return true;
    }
    // ANCHORED AT POSITION ZERO, exactly as the summary view's suppression is:
    // a message that merely MENTIONS these words mid-sentence is the customer
    // asking about a card, and it stays.
    gate_nudge_openings().iter().any(|p| s.starts_with(p.as_str()))
}

/// Clean ONE turn's text: drop `[Image …]` markers, strip fenced code blocks and
/// other large code blobs (the brief is conversation, not code), and collapse
/// whitespace. Keeps a short inline backtick run (it's usually a path/identifier
/// the human mentioned), but removes multi-line ``` fences entirely.
fn clean_turn_text(txt: &str) -> String {
    let no_images = strip_image_markers(txt);
    let no_code = strip_code_fences(&no_images);
    // Collapse all whitespace runs to single spaces so a multi-line turn becomes
    // one compact line.
    no_code.split_whitespace().collect::<Vec<_>>().join(" ").trim().to_string()
}

/// Remove Claude Code `[Image …]` markers.
fn strip_image_markers(txt: &str) -> String {
    let mut out = String::with_capacity(txt.len());
    let mut i = 0;
    while i < txt.len() {
        if txt[i..].starts_with("[Image") {
            if let Some(close) = txt[i..].find(']') {
                i += close + 1;
                continue;
            }
        }
        let ch = txt[i..].chars().next().unwrap();
        out.push(ch);
        i += ch.len_utf8();
    }
    out
}

/// Remove fenced code blocks (```...```), replacing each with a short marker so
/// the reader knows code was elided without the blob eating the budget. A lone
/// unterminated fence drops everything from the fence on (a truncated tail).
fn strip_code_fences(txt: &str) -> String {
    let mut out = String::new();
    let mut rest = txt;
    loop {
        match rest.find("```") {
            None => {
                out.push_str(rest);
                break;
            }
            Some(open) => {
                out.push_str(&rest[..open]);
                let after_open = &rest[open + 3..];
                match after_open.find("```") {
                    Some(close) => {
                        out.push_str(" (code omitted) ");
                        rest = &after_open[close + 3..];
                    }
                    None => {
                        // Unterminated fence — the tail was cut. Elide the rest.
                        out.push_str(" (code omitted) ");
                        break;
                    }
                }
            }
        }
    }
    out
}

/// Secret-VALUE redaction for a context field: high-confidence SECRET tokens are replaced with
/// "[redacted]" so a key/token pasted into the conversation can never reach a reviewer prompt or a
/// local log. This is VALUE redaction ONLY — paths, hosts, repo/branch names, and every other
/// concrete-target fact pass through untouched. (The former first pass through the `owlka-scrub`
/// display scrubber is GONE with that crate: the display scrubber was DELETED by a standing decision that replies are not scrubbed, for clarity and context. Tier codes and names are DATA now,
/// never stripped here.)
///
/// What we redact, token by token:
///   * `sk-…`, `sk-ant-…`, `ghp_…`, `gho_…`, `github_pat_…`, `xoxb-…`/`xoxp-…`
///     and other obvious key prefixes
///   * `AKIA…` AWS access-key ids
///   * long high-entropy hex/base64-ish blobs (>= 32 chars, mostly token chars)
///   * `key=…` / `token=…` / `secret=…` / `password=…` inline assignments
///   * `Bearer <token>` headers
pub fn scrub_context(s: &str) -> String {
    // Token-level secret-VALUE redaction (whitespace collapses as a side effect
    // of the split/join — a formatting normalisation, never a content limiter).
    let mut out: Vec<String> = Vec::new();
    let mut prev_lower = String::new();
    for tok in s.split_whitespace() {
        // "Bearer <token>" — redact the token that follows a bare "Bearer".
        if prev_lower == "bearer" {
            out.push("[redacted]".to_string());
            prev_lower = tok.to_lowercase();
            continue;
        }
        let redacted = redact_token(tok);
        out.push(redacted);
        prev_lower = tok.to_lowercase();
    }
    out.join(" ").trim().to_string()
}

/// Redact ONE token if it looks like a secret; otherwise return it unchanged.
fn redact_token(tok: &str) -> String {
    // Strip surrounding punctuation for the test, but if we redact we drop the
    // whole token (punctuation included) — a partial secret is still a leak.
    let bare = tok.trim_matches(|c: char| !c.is_alphanumeric() && c != '_' && c != '-' && c != '=');

    // Inline assignments: key=…, token=…, secret=…, password=…, api_key=…
    if let Some((lhs, rhs)) = bare.split_once('=') {
        let l = lhs.to_lowercase();
        if !rhs.is_empty()
            && (l.ends_with("key")
                || l.ends_with("token")
                || l.ends_with("secret")
                || l.ends_with("password")
                || l.ends_with("passwd")
                || l.ends_with("pwd")
                || l == "authorization")
        {
            return format!("{lhs}=[redacted]");
        }
    }

    // Known key prefixes.
    const KEY_PREFIXES: &[&str] = &[
        "sk-", "sk-ant-", "ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_", "xoxb-",
        "xoxp-", "xoxa-", "xoxr-", "AKIA", "ASIA", "AIza", "ya29.",
    ];
    if KEY_PREFIXES.iter().any(|p| bare.starts_with(p)) && bare.len() >= 8 {
        return "[redacted]".to_string();
    }

    // PATHS / URLs ARE NOT SECRET BLOBS (owner policy: "paths preserved"). A token that actually LOOKS
    // like a filesystem path or a URL/remote ref ("/Users/alex/project/notes.txt", "https://host/x",
    // "git@host:repo") is the concrete TARGET a card must name — not a high-entropy secret — so preserve
    // it. Anchored to the START of the token: Claude Code's Edit/Write/Read inputs are ALWAYS absolute
    // ("/…") and relative paths ("crates/foo/bar.rs") are low-entropy and survive the high-entropy check
    // below anyway. Crucially this does NOT short-circuit on a mere INTERNAL '/': a standard-base64
    // secret with a slash in the middle (an AWS secret-access-key is exactly this shape —
    // "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY") does not match a path/URL prefix, so it FALLS THROUGH
    // to the high-entropy redaction and gets [redacted]. A secret pasted with a key prefix or a key=…
    // assignment was already caught above.
    if looks_like_path_or_url(tok) {
        return tok.to_string();
    }

    // Long high-entropy blob: >= 32 chars and overwhelmingly token characters
    // (hex / base64-ish). A natural-language word never hits this.
    if bare.len() >= 32 && looks_high_entropy(bare) {
        return "[redacted]".to_string();
    }

    tok.to_string()
}

/// True if `tok` is a filesystem PATH or a URL/remote ref we must PRESERVE (it
/// names the concrete target a card describes), as opposed to a high-entropy
/// secret that merely CONTAINS a '/'. Anchored to the START of the token so a bare
/// base64 secret with an internal '/' (AWS secret-access-key shape) does NOT match
/// and still falls through to redaction. Leading wrapping punctuation (quotes,
/// brackets, a comma) is stripped first so a parenthesised path still matches.
fn looks_like_path_or_url(tok: &str) -> bool {
    let t = tok.trim_start_matches(|c: char| {
        c == '"' || c == '\'' || c == '`' || c == '(' || c == '[' || c == '{' || c == ',' || c == '<'
    });
    // Path leads: absolute, home, and relative forms.
    const PATH_PREFIXES: &[&str] = &["/", "~/", "~", "./", "../"];
    // URL / remote-ref scheme leads.
    const URL_PREFIXES: &[&str] = &[
        "http://", "https://", "file://", "ssh://", "s3://", "git://", "ftp://", "ftps://",
        "scp://", "git@",
    ];
    PATH_PREFIXES.iter().any(|p| t.starts_with(p)) || URL_PREFIXES.iter().any(|p| t.starts_with(p))
}

/// True if a token looks like a high-entropy secret blob: long, made of
/// base64/hex token chars, and NOT a normal word (must mix character classes).
fn looks_high_entropy(s: &str) -> bool {
    let mut has_lower = false;
    let mut has_upper = false;
    let mut has_digit = false;
    for c in s.chars() {
        if !(c.is_ascii_alphanumeric() || c == '+' || c == '/' || c == '_' || c == '-' || c == '.') {
            return false; // contains a non-token char → not a raw blob.
        }
        if c.is_ascii_lowercase() {
            has_lower = true;
        } else if c.is_ascii_uppercase() {
            has_upper = true;
        } else if c.is_ascii_digit() {
            has_digit = true;
        }
    }
    // Require at least two character classes — a lone all-lowercase 40-char word
    // (rare, but possible) shouldn't be redacted; a real key mixes classes.
    let classes = [has_lower, has_upper, has_digit].iter().filter(|b| **b).count();
    classes >= 2
}

/// Clamp a string to `max` chars (char-boundary safe), trimming, and SAYING SO
/// when it cuts.
///
/// Silent until then. Every field here ends up inside a card-authoring prompt as "what the user is
/// trying to do" / "why Claude reached for this step", so a cut sentence reads to the model as a
/// finished thought — and the model then explains the action in terms of a goal that was only half
/// stated. Shares the one helper with the writer, investigator, grader and verdict-line pass
/// (`owlka_vocab::truncation::clamp_disclosed`).
fn clamp(s: &str, max: usize) -> String {
    owlka_vocab::truncation::clamp_disclosed(s, max, owlka_vocab::truncation::NOTE_CONTEXT)
}


// Every test binary runs against a throwaway $HOME, never the real one (see owlka-test-home).
