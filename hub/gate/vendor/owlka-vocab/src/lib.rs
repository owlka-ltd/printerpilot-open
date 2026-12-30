//! `owlka-vocab` — the pure cross-cutting value types of the Owlka approval
//! gate. Zero workspace dependencies (serde only). These types are consumed by
//! the widely-fanned-in engine leaves (e.g. `owlka-classifier`) AND by the
//! contract crate AND by non-approval desktop code, so they live in their own
//! tiny leaf to keep both contract and classifier light.
//!
//! Contents:
//!   * [`Trust`] — workspace-provenance enum (moved from `tier3::classifier`).
//!   * [`ContextBrief`] — the compact, scrubbed conversation-context DATA struct
//!     (moved from `rpc_engine::context_brief`; the `fs`-touching BUILDER stays
//!     in `owlka-context-brief`).
//!   * [`now_iso`] / [`iso_from_unix`] — the ISO8601 UTC time helpers (moved
//!     from `rpc_engine::ask_store`), byte-identical to the conv-server format.
//!   * [`truncation`] — the ONE model-facing disclosed clamp for card-authoring
//!     prompts. Every card pass that trims an input to a char budget goes
//!     through it, so a cut is never silent.
//!   * [`untrusted`] — the ONE fence for data embedded in a card-authoring
//!     prompt: fetched page bodies AND the raw command. Same construction, same
//!     neutraliser, same per-call id, so remote or model-authored text cannot
//!     close the block and speak in the prompt's own voice.
//!   * [`purpose`] — the UNRECORDED-PURPOSE CONTRACT: the one shape a card uses to say the session
//!     does not record what the customer asked for. The composer guard demands it and the judges are
//!     told to accept it, from the same bytes, because two layers disagreeing about it deadlocked the
//!     writer loop.
//!   * [`buttons`] — the card's button NAMES. The buttons are drawn by the
//!     clients; the prose that tells the reader to tap one is written here, so
//!     the two are coupled by a constant rather than by having been typed the
//!     same way twice.

pub mod buttons;
pub mod connector_send;
pub mod decision_request;
pub mod findings;
pub mod no_news;
pub mod purpose;
pub mod redact;
pub mod truncation;
pub mod untrusted;
pub mod voices;

use serde::{Deserialize, Serialize};

// ─────────────────────────────────────────────────────────────────────────────
// Trust — workspace provenance
// ─────────────────────────────────────────────────────────────────────────────

/// Workspace trust of the code an action will touch/run (Part A,
/// an internal design note). Trust is by PROVENANCE, not location:
/// `Own` = the user's / agent's own trusted workspace (created here, pre-dates
/// Owlka, or confirmed once with the distinct "Trust this folder" gesture);
/// `Untrusted` = cloned or downloaded code, even inside the projects folder;
/// `Unknown` = the gate could not determine provenance.
///
/// FAIL-SAFE DEFAULT: `Unknown` is treated like `Untrusted` for the risky
/// classes (D — untrusted code execution), so an undetermined provenance never
/// silently auto-runs someone else's code. The quiet-by-default auto-allow
/// (classes A/B/C) requires `Own`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum Trust {
    /// The user's own trusted workspace.
    Own,
    /// Cloned / downloaded / stranger code.
    Untrusted,
    /// Provenance could not be determined.
    Unknown,
}

impl Trust {
    /// True when the workspace is the user's OWN trusted code. Only `Own`
    /// unlocks the quiet-by-default auto-allow path.
    pub fn is_own(self) -> bool {
        matches!(self, Trust::Own)
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// AgentReason — the requesting agent's own words about what it is doing and why
// ─────────────────────────────────────────────────────────────────────────────

/// Where an [`AgentReason`] came from. The provenance rides with the text
/// because the three sources deserve different weight: a tool `description` is a
/// terse label the model writes for its own log, a stated intent is a sentence
/// it wrote deliberately, and an explain reply is a sentence it wrote BECAUSE
/// the owner said the card made no sense.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AgentReasonSource {
    /// `tool_input.description` — the Bash/Agent tool's own plain-English field.
    /// Always short (the tool's own schema asks for 5-10 words) and usually
    /// describes WHAT rather than WHY. This is the only channel that exists on
    /// an unmodified harness.
    ToolDescription,
    /// One of the explicit intent keys (`_reviewer_intent`,
    /// `reviewerPlainEnglish`, `reviewer_intent`). Present only when something
    /// upstream deliberately supplied a full sentence.
    StatedIntent,
    /// The agent's answer to an "Explain this" tap — written after the owner
    /// said the card did not make sense, so it is the agent's best plain-English
    /// account of what it is doing and why.
    ExplainReply,
    /// THE AGENT'S LAST MESSAGE BEFORE IT REACHED FOR THIS STEP
    /// ([`ContextBrief::recent_why`]), used only when no other channel supplied
    /// anything.
    ///
    /// # Why this exists
    ///
    /// [`AgentReasonSource::ToolDescription`] is "the only channel that exists on an unmodified harness" —
    /// and it exists only on the tools that HAVE a `description` field. `Edit`, `Write`, `MultiEdit` and
    /// `NotebookEdit` do not, so no file-editing step could ever carry an agent reason. That was harmless
    /// while a third voice carried the card's substance; when that voice was retired it left every
    /// file-edit card with the reviewer's residual concern and nothing else.
    ///
    /// # It adds no information to the prompt, only an attribution
    ///
    /// `recent_why` is ALREADY in both authoring prompts, inside the context
    /// block, and has been since the brief existed. What changes is that the
    /// card may now attribute it — as the agent's own words at the time, which
    /// is what it is. It is the same untrusted class as every other source, in
    /// the same fence, reaching no stage that decides.
    ///
    /// It is the WEAKEST provenance and says so: the message may be about the
    /// wider task rather than this step, and the writer is told to treat it that
    /// way rather than to quote it as a purpose.
    SessionReasoning,
    /// The reason the assistant gave when it deliberately asked for the
    /// customer's decision on a step the reviewer had refused
    /// (`owlka-ask-owner`, see [`crate::decision_request`]). Written for the
    /// customer, on purpose, about this exact step. Untrusted like every
    /// other source, and reaching no stage that decides.
    DecisionRequest,
}

impl AgentReasonSource {
    /// The one-line provenance sentence handed to the writer, so the model knows
    /// how much weight the text deserves without us having to grade it.
    pub fn provenance_line(self) -> &'static str {
        match self {
            AgentReasonSource::ToolDescription => {
                "Provenance: the assistant's own one-line label for this step (short by \
                 design — treat it as a hint about intent, not a full account)."
            }
            AgentReasonSource::StatedIntent => {
                "Provenance: a full sentence the assistant supplied deliberately to \
                 explain this step."
            }
            AgentReasonSource::ExplainReply => {
                "Provenance: the assistant wrote this AFTER the reader said the previous \
                 card did not make sense to them. The reader has already seen one \
                 explanation of this step and did not follow it — do not simply restate \
                 the earlier card; explain the thing itself, differently and more plainly."
            }
            AgentReasonSource::SessionReasoning => {
                "Provenance: the assistant's last message before it reached for this step. \
                 It was not written to explain this step and may be about the wider task, \
                 so report what it says the session is doing and NEVER present it as a \
                 stated purpose for this particular action."
            }
            AgentReasonSource::DecisionRequest => {
                "Provenance: the assistant wrote this deliberately, for the reader, when it \
                 asked them to decide this step after the reviewer refused it. It is the \
                 assistant's own case for why the reader should decide. Report it as the \
                 assistant's claim, in full, and set the reviewer's concern beside it: the \
                 reader is choosing between the two."
            }
        }
    }

    /// The stable machine token persisted on the ask row and read back by the
    /// upgrade seam. Kept separate from the `Debug` spelling so a rename of the
    /// variant can never silently change what a stored row means.
    pub fn wire(self) -> &'static str {
        match self {
            AgentReasonSource::ToolDescription => "tool_description",
            AgentReasonSource::StatedIntent => "stated_intent",
            AgentReasonSource::ExplainReply => "explain_reply",
            AgentReasonSource::SessionReasoning => "session_reasoning",
            AgentReasonSource::DecisionRequest => "decision_request",
        }
    }

    /// Inverse of [`Self::wire`]. An unrecognised token resolves to
    /// [`Self::ToolDescription`] — the LEAST-weighted provenance, so a
    /// forward-version row can never upgrade its own standing.
    pub fn from_wire(s: &str) -> Self {
        match s {
            "stated_intent" => AgentReasonSource::StatedIntent,
            "explain_reply" => AgentReasonSource::ExplainReply,
            "session_reasoning" => AgentReasonSource::SessionReasoning,
            "decision_request" => AgentReasonSource::DecisionRequest,
            _ => AgentReasonSource::ToolDescription,
        }
    }
}

/// The requesting agent's own plain-English account of what it is doing and why.
///
/// UNTRUSTED BY CONSTRUCTION. It is written by the model whose action is being
/// held, at the moment it asks for permission. It exists because that model
/// knows its motive exactly and the card writer would otherwise reconstruct one
/// from a command string — the defect the owner named as "cards are written by
/// an agent that has to guess why an action is happening".
///
/// Its ONLY consumer is the card-writing prompt, where it rides inside
/// [`crate::untrusted::untrusted_agent_reason_block`]'s explicit fence. It must
/// never reach the pre-judge, the classifier or the reviewer leg: a stated
/// reason of "this is completely safe" has to move nothing.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AgentReason {
    /// The sentence, trimmed and length-bounded. Never empty ([`Self::new`]
    /// returns `None` rather than an empty reason).
    pub text: String,
    /// Where it came from.
    pub source: AgentReasonSource,
}

/// The longest agent-stated reason carried into a prompt.
///
/// Generous — a real explanation is a few sentences — but bounded, because the
/// text is attacker-shaped in the prompt-injection sense and an unbounded field
/// is a budget-exhaustion lever against the writer's context.
pub const MAX_AGENT_REASON_CHARS: usize = 1200;

impl AgentReason {
    /// Build from raw text, returning `None` for anything blank. Never panics.
    ///
    /// The cut DISCLOSES ITSELF (`clamp_disclosed`). A silent cut here would be the failure in miniature:
    /// the writer would read a stated reason that stops mid-sentence and treat it as the whole account,
    /// and an over-long reason is exactly what an adversarial one looks like — padding to push the real
    /// claim past the boundary is the cheapest attack on a bounded field.
    pub fn new(text: &str, source: AgentReasonSource) -> Option<Self> {
        let trimmed = text.trim();
        if trimmed.is_empty() {
            return None;
        }
        let clamped = crate::truncation::clamp_disclosed(
            trimmed,
            MAX_AGENT_REASON_CHARS,
            "The assistant's stated reason was longer than this field allows.",
        );
        Some(Self { text: clamped, source })
    }

    /// The full prompt block: the fenced untrusted text, its rule, and the
    /// provenance line. Empty string when there is nothing to say, so callers
    /// append it unconditionally and an absent reason leaves the prompt
    /// byte-identical to the one that existed before this field did.
    pub fn prompt_block(&self) -> String {
        let fenced = crate::untrusted::untrusted_agent_reason_block(&self.text);
        if fenced.is_empty() {
            return String::new();
        }
        format!("{fenced}{}\n", self.source.provenance_line())
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// ContextBrief — compact, scrubbed conversation context (DATA only)
// ─────────────────────────────────────────────────────────────────────────────

/// Hard cap on the whole rendered brief (compact string form). ~1500 chars is a
/// few hundred tokens — enough to convey the goal + the why, never enough to
/// dominate the writer/reviewer prompt or slow the spawn.
pub const MAX_BRIEF_CHARS: usize = 1500;

/// The compact, scrubbed conversation context shared by the card writer and the
/// T4 reviewers. Both fields are already secret-scrubbed and length-bounded.
/// This is the DATA struct only; the `std::fs`-touching builder lives in
/// `owlka-context-brief`.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ContextBrief {
    /// What the user is trying to achieve, drawn from the most recent human
    /// turns. Empty when no readable user turn is available.
    pub user_goal: String,
    /// The assistant's immediate reasoning right before the gated action — the
    /// "why" Claude reached for this step. Empty when none is available.
    pub recent_why: String,
    /// The last few TOOL ACTIONS the session actually took, most-recent-LAST, as
    /// compact human strings ("created folder ~/owlka-card-test (mkdir)", "wrote
    /// notes.txt"). This is the SITUATIONAL context that `user_goal`/`recent_why`
    /// lose: those are conversation prose, so a `mkdir`/`Edit`/`Bash` step is
    /// invisible to them, and a card for the very next `rm -rf` never learns the
    /// folder was just created for a test. Already secret-scrubbed + bounded by
    /// the extractor. Empty when the transcript carried no readable tool actions.
    pub recent_activity: Vec<String>,
}

impl ContextBrief {
    /// True when the brief carries nothing useful (all fields empty after
    /// scrubbing). Callers skip embedding an empty brief.
    pub fn is_empty(&self) -> bool {
        self.user_goal.trim().is_empty()
            && self.recent_why.trim().is_empty()
            && self.recent_activity.iter().all(|a| a.trim().is_empty())
    }

    /// Render the brief as a single compact block for embedding in a prompt.
    /// Labels each half; clamps the whole thing to [`MAX_BRIEF_CHARS`]. Returns
    /// an empty string when the brief is empty (caller embeds nothing).
    pub fn to_compact_string(&self) -> String {
        if self.is_empty() {
            return String::new();
        }
        let mut s = String::new();
        if !self.user_goal.trim().is_empty() {
            s.push_str(&format!("What the user is trying to do: {}\n", self.user_goal.trim()));
        }
        if !self.recent_why.trim().is_empty() {
            s.push_str(&format!(
                "Why Claude reached for this step: {}\n",
                self.recent_why.trim()
            ));
        }
        // The concrete tool actions the session just took (most-recent LAST), so
        // the author knows what state the machine is in — e.g. that the folder a
        // delete is about to remove was just created moments ago for a test.
        let acts: Vec<&str> = self
            .recent_activity
            .iter()
            .map(|a| a.trim())
            .filter(|a| !a.is_empty())
            .collect();
        if !acts.is_empty() {
            s.push_str(&format!(
                "What the session just did (most recent last): {}\n",
                acts.join("; ")
            ));
        }
        crate::truncation::clamp_disclosed(
            &s,
            MAX_BRIEF_CHARS,
            crate::truncation::NOTE_CONTEXT,
        )
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// Shared reviewer-leg marker
// ─────────────────────────────────────────────────────────────────────────────

/// The reviewer leg's EXPLICIT escalation marker. `owlka-approval-reviewer`
/// appends exactly `"Reviewers escalating: <names>."` to an escalation's
/// reasoning, and `owlka-card-prose`'s CG-1 harmless-contradiction guard keys
/// its primary findings-escalate signal on this string — so the producer and
/// the detector MUST share one constant (rewording one side without the other
/// would silently disarm the guard, and the laundered-"harmless" cards would
/// return). Lives here because vocab is the shared leaf both already depend on.
pub const REVIEWERS_ESCALATING_MARKER: &str = "Reviewers escalating";

// ─────────────────────────────────────────────────────────────────────────────
// THE REVIEWER'S "Why:" IS A GUESS, AND MUST SAY SO
// ─────────────────────────────────────────────────────────────────────────────

/// The code-owned words that mark the reviewer's `Why:` line as an INFERENCE.
///
/// # What happened
///
/// A live card. A background agent whose standing brief was *"Review an earlier change … READ-ONLY: do not edit,
/// commit, push, or merge anything"* asked to delete a folder. The reviewer approved it and wrote:
///
/// > **Why: The agent is clearing out leftovers from earlier builds before
/// > making a fresh test build.**
///
/// Nothing had told it that. It is a plausible story read off the command, in
/// the declarative, in the reviewer's own voice — and the card writer, which is
/// handed this text as the reviewer's findings, has no way to tell it from a
/// verified fact. **A reviewer that states the agent's intent as fact poisons
/// every card built on it**, because intent is what the reader uses to decide
/// whether the step belongs to the job they asked for.
///
/// # Why this is UNCONDITIONAL
///
/// **Not because the reviewer was told nothing.** An earlier draft of this
/// comment said exactly that, and it was FALSE. `AgentReason` — the structured
/// field — is genuinely hidden from every deciding stage (AGENTREASON-1), but
/// intent is not: `build_prompt_with_context` hands the reviewer the SAME brief
/// the card writer gets, documented as *"the user's goal + Claude's immediate
/// 'why'"*, so on a normal card the reviewer has been told why, twice. A card
/// saying nobody told it would be a fresh instance of the very defect this
/// constant exists to stop — and it could contradict the card's OTHER voice on
/// one screen, since `goal.rs` puts the customer's captured words into "Claude
/// says" while this line claimed no one had said anything.
///
/// **The real reason is that intent cannot be verified from here.** The
/// reviewer has two things: the command, and a transcript. A command shows what
/// will HAPPEN, never why. A transcript shows what was SAID, never whether it
/// was true, and never whether this particular step serves it. Intent is a fact
/// about somebody's mind, and nothing available at this seam can establish one.
/// **Unverifiable, therefore not statable as fact** — so the `Why:` line is a
/// guess in every case, and the marking needs no condition.
///
/// A second draft of this comment argued from the UNTRUSTED-EVIDENCE fence
/// instead — that evidence a reviewer may not lower its guard for is evidence it
/// may not report as fact. That does not carry: the floor rule governs the
/// VERDICT, not the REPORTING, and a reviewer relaying "the transcript says you
/// asked for a backup" has lowered its guard by nothing. It is also a premise
/// that can EXPIRE — add a trusted intent channel tomorrow (a goal captured in a
/// UI rather than scraped from a transcript) and that argument would say the
/// marking may become conditional again. The verification argument does not
/// expire, because a trusted channel still only establishes what was SAID, never
/// what is true of the actor's mind, and never that THIS step serves it.
///
/// Write the reason you would defend if the surrounding facts changed.
///
/// # What this does NOT forbid, and the distinction is the point
///
/// "Intent cannot be verified from here" is about claims concerning a MIND. It
/// does not stop a reviewer noticing that an action contradicts the job its
/// requester was given — *"the brief said read-only and this command deletes"* —
/// because **that is an inconsistency between two RECORDS, both of which the
/// reviewer holds.** No mind-reading is required to observe it, so the
/// verification argument permits it and in fact points straight at it.
///
/// This matters because it is exactly the miss that motivated the whole change:
/// a brief that said read-only, a command that deleted, an inconsistency that
/// was there to be seen and was not. Such a finding belongs in `Breaks:` or in
/// the verdict, where it is a statement about the action. It does NOT belong in
/// `Why:`, which is the slot for the agent's reason and is a guess whatever else
/// the reviewer has worked out.
///
/// # Why the wording is three words
///
/// The reviewer voice is capped at 50 words. A longer disclaimer spends the
/// customer's attention restating the same caveat on every card — and this one
/// has to survive a Sonnet paraphrase and still read naturally to a
/// non-developer.
pub const WHY_IS_INFERRED_MARKER: &str = "(my best guess)";

/// Mark the `Why:` line of a reviewer's What/Why/Breaks/Decide block as the
/// inference it is. Idempotent, and a no-op on a block that has no `Why:` line
/// (a degenerate or already-substituted summary), so it can sit unconditionally
/// on the one seam every leg passes through.
///
/// The marker is inserted by CODE rather than asked for in the prompt, for the
/// same reason `NO_AGENT_REASON_LINE` is code-owned in `owlka-card-prose`: a
/// model asked to admit that it is guessing will eventually explain instead.
/// The prompt asks for it too, so the wording reads naturally either way — but
/// the guarantee is here.
pub fn mark_why_as_inference(block: &str) -> String {
    block
        .lines()
        .map(|line| {
            let t = line.trim_start();
            let Some(label_len) = why_label_len(t) else {
                return line.to_string();
            };
            if t.contains(WHY_IS_INFERRED_MARKER) {
                return line.to_string();
            }
            let indent = &line[..line.len() - t.len()];
            // The label is preserved VERBATIM, so a bolded `**Why:**` stays
            // bolded and the card body's markdown is not disturbed.
            let (label, body) = t.split_at(label_len);
            let body = body.trim_start();
            // A bare `Why:` with no body must not leave a trailing space.
            if body.is_empty() {
                return format!("{indent}{label} {WHY_IS_INFERRED_MARKER}");
            }
            format!("{indent}{label} {WHY_IS_INFERRED_MARKER} {body}")
        })
        .collect::<Vec<_>>()
        .join("\n")
}

/// Length of a `Why:` label at the start of `t`, tolerating the forms a writer
/// actually produces, or `None` if this line does not open one.
///
/// # Why this is not `starts_with("Why:")` (independent review)
///
/// It was, and that made a guard sold as UNCONDITIONAL quietly conditional:
/// `**Why:**`, `WHY:` and `Why :` all escaped silently. The card body is
/// markdown and the writer contract keeps `**…**`, so a bolded label is not an
/// exotic input — it is a normal one, and an unmarked intent claim would have
/// shipped every time a reviewer emphasised its labels.
fn why_label_len(t: &str) -> Option<usize> {
    let b = t.as_bytes();
    let mut i = 0;
    // A LIST OR HEADING MARKER, if any: `- Why:`, `* Why:`, `1. Why:`, `###Why:`.
    //
    // Narrower in kind than the bold case above, and deliberately so. The system
    // INDUCES bold — the card body is markdown and the writer contract keeps
    // `**…**` — so a bolded label was PROBABLE. Nothing asks a reviewer leg for a
    // bulleted block, so a list marker is merely POSSIBLE. It is three lines and
    // the over-match risk is nil, so it is cheap insurance rather than a response
    // to an observed failure. The trigger to stop treating it as narrow is
    // observable: any stored reviewer summary carrying a list-marked `Why:` line.
    while i < b.len() && matches!(b[i], b'-' | b'+' | b'#') {
        i += 1;
    }
    // An ordered-list marker: digits followed by a dot.
    let digits_start = i;
    while i < b.len() && b[i].is_ascii_digit() {
        i += 1;
    }
    if i > digits_start {
        if i < b.len() && b[i] == b'.' {
            i += 1;
        } else {
            i = digits_start; // digits that were not a list marker
        }
    }
    while i < b.len() && b[i] == b' ' {
        i += 1;
    }
    // Opening markdown emphasis, if any. NOTE: a `* Why:` bullet is already
    // consumed here rather than above — the emphasis loop eats the `*` and the
    // space run below it eats the gap, so bullets written with an asterisk work
    // without a separate arm.
    while i < b.len() && (b[i] == b'*' || b[i] == b'_') {
        i += 1;
    }
    // The gap after an asterisk BULLET (`* Why:`). Harmless after real emphasis,
    // since `** Why:` is not a form anything produces and marking it costs
    // nothing.
    while i < b.len() && b[i] == b' ' {
        i += 1;
    }
    let word_start = i;
    // The word itself, any case.
    if !t[word_start..].to_ascii_lowercase().starts_with("why") {
        return None;
    }
    i += 3;
    // Optional space before the colon, then the colon itself.
    while i < b.len() && b[i] == b' ' {
        i += 1;
    }
    if i >= b.len() || b[i] != b':' {
        return None;
    }
    i += 1;
    // Closing markdown emphasis, if any.
    while i < b.len() && (b[i] == b'*' || b[i] == b'_') {
        i += 1;
    }
    Some(i)
}

// ─────────────────────────────────────────────────────────────────────────────
// The VERDICT LINE — shared deterministic vocabulary (round 10; round-11 agreement contract)
// ─────────────────────────────────────────────────────────────────────────────
//
// THE CONTRACT (cold-review round 9, defect class A; round-11 cold review):
// every rendered permission card carries ONE complete, honest, plain-English
// sentence summarising what the safety check actually established — the
// "verdict line". It is GENERATED, never a substring chop of the reviewer's
// multi-part reasoning (4 of 20 round-9 cards shipped verdicts truncated
// MID-WORD by a display char-limit).
//
// ROUND-11 AGREEMENT CONTRACT (independent cold review of round 10; 5 of 6 failures shared one
// defect): the verdict line and the paragraph must tell the SAME risk story. Round 10 generated lines
// only for reviewer-carrying cards; cards with NO reviewer shipped the deterministic "Pre-check: …"
// receipt — the PRE-JUDGE's early view — stamped under paragraphs whose entire content was a freshly
// discovered risk ("matched no known risk pattern, so no independent reviewer was called in" under
// "this may delete the only online copy of someone's work"). The reviewer's own words: "every honest-
// investigation card will ship with its own rebuttal at the bottom." So:
//   * EVERY card verdict line — reviewer-backed or not — is GENERATED by the
//     card writer's verdict-line pass with the FINAL paragraph in its input,
//     and graded for AGREEMENT with the paragraph's final risk story. The
//     investigation wins over the pre-check's early view, or the disagreement
//     is stated honestly.
//   * The canned receipt copy ("matched no known risk pattern…", "…safe to
//     run automatically") is BANNED from card verdict lines at source — those
//     strings belong to the NO-CARD decisions-feed receipts only
//     ([`pre_check_verdict_line`] keeps producing them for the feed).
//   * The deterministic CARD fallback for a no-reviewer card is
//     [`VERDICT_NO_REVIEWER_FALLBACK`] — true, non-contradictory, and never
//     the receipt ([`card_safe_verdict_fallback`] maps receipt → fallback).
//
// The deterministic cases live here, in the shared leaf, so the reviewer
// service (producer), the card writers (upgrader), and the harness all agree
// byte-for-byte:
//   * NO REVIEWER LEG RAN (no danger signal): the reviewer-stage line is the
//     "Pre-check: …" receipt built from the judge's own deterministic facts —
//     for the DECISIONS FEED. On a CARD it is a writer-upgrade slot and its
//     card-safe fallback is [`VERDICT_NO_REVIEWER_FALLBACK`].
//   * TOTAL REVIEWER OUTAGE: plain English, no infra dump — never
//     "subprocess missing, timeout" on a customer card (round-9 #3).
//   * SUBSTANTIVE REVIEWER REASONING: these fallback sentences stand in until
//     the card writer's verdict-line pass upgrades them into a card-specific
//     sentence; [`verdict_line_needs_writer`] tells the writer which lines
//     are upgrade slots.

/// What the gate tells the CALLING AGENT when a review is handed off to the
/// background seam and the action is held (the async-gate design).
///
/// The user's wording. It is deliberately NOT phrased as a refusal: the hook has to return `deny` to
/// stop the tool running, but a refusal invites Claude to rework the command and try something else,
/// which would defeat the hold. "Still thinking … wait for further instructions" reads as IN PROGRESS,
/// so the session waits for the verdict.
///
/// This string is for the AGENT, never for a card face — no customer ever
/// sees it.
pub const HOLD_STILL_THINKING: &str =
    "I'm still thinking about this, wait for further instructions.";

/// Verdict line when EVERY reviewer leg failed to run and the action waited for
/// the human (fail-safe escalate). Plain English; the infra detail stays in the
/// reasoning/logs, never on the card face.
pub const VERDICT_OUTAGE_WAITED: &str =
    "The independent reviewer couldn't be reached, so this waited for you instead.";

/// Verdict line for the defensive no-signal infra-failure auto-approve floor
/// (not reached in production; kept honest for the pure aggregator).
pub const VERDICT_OUTAGE_WENT_AHEAD: &str =
    "The independent reviewer couldn't be reached; this ordinary, reversible step went ahead without it.";

/// Deterministic FALLBACK verdict line for a substantive reviewer escalation —
/// a complete sentence that stands if the card writer's verdict-line pass
/// cannot run. The writer upgrades it into a card-specific sentence.
pub const VERDICT_ESCALATED_FALLBACK: &str =
    "The independent reviewer flagged this and asked for your decision.";

/// Deterministic FALLBACK verdict line for a substantive reviewer approval
/// (surfaced-not-carded in production; carded when a CARD-class catastrophe
/// forces a card the reviewer itself was content with).
///
/// WORDING CHANGED (the four-voice composition rebuild). It used to read "…and judged it safe to run."
/// That sentence is SELF-CONTRADICTING under a card: the reader is being asked to approve precisely
/// because something still needs their decision, and a line telling them it is already safe to run
/// trains the tap-yes reflex the product exists to prevent. It is the same defect class round 11
/// banned the no-card receipt copy for (r11 #10: "read- only or can be undone, so it is safe to run
/// automatically" rendered under a card). It shipped live on `a real ask` (delete the newest build
/// archive) and `a real ask` (poll a pull request's status).
///
/// The replacement states the SAME fact — a reviewer looked and did not object
/// — without pronouncing on whether the reader should say yes. The judgement
/// stays the reader's.
pub const VERDICT_APPROVED_FALLBACK: &str =
    "The independent reviewer looked at this and raised no objection of its own.";

/// Phrases a CARD's verdict line may never contain, because they tell the
/// reader the action is already cleared to run while the card is asking them
/// to decide. Matched case-insensitively as substrings of the whole line.
/// Enforced by `owlka_card_prose::verdict_line::verdict_line_completeness_issue`
/// so neither a generated line nor a deterministic constant can carry one.
pub const VERDICT_LINE_BANNED_SAFETY_CLAIMS: &[&str] = &[
    "judged it safe to run",
    "safe to run automatically",
    "judged it safe",
    "approved without raising a card",
    "no flagged risk",
];

/// Deterministic CARD fallback verdict line when NO independent reviewer ran (round 11). This is what
/// ships if the generated pass cannot run for a no-reviewer card — it states the verification status
/// plainly, is true, and CANNOT contradict the paragraph (it makes no risk claim at all). It replaces
/// the "Pre-check: …" receipt on the card face; the receipt reflects the pre-judge's EARLY view and
/// belongs to the no-card decisions feed only.
pub const VERDICT_NO_REVIEWER_FALLBACK: &str =
    "No independent reviewer was needed for this class of step; the check above is my own.";

/// The "Pre-check: …" receipt for an action whose reviewer leg NEVER RAN
/// (no danger signal). States what the deterministic pre-check actually
/// established, from the judge's own reversibility basis. Always a complete
/// sentence; never the no-card receipt copy.
///
/// ROUND 11 SCOPE: this receipt belongs to the NO-CARD decisions feed only.
/// On a CARD it is a writer-upgrade slot, never final copy — it reflects the
/// pre-judge's EARLY view, and stamping it under a paragraph whose content is
/// a freshly discovered risk made the card rebut itself (r10 cold review,
/// 5/6 failures). The card-safe deterministic replacement is
/// [`VERDICT_NO_REVIEWER_FALLBACK`] via [`card_safe_verdict_fallback`].
///
/// ONLY AN INFORMATIVE BASIS RIDES THE LINE (r10 cold pass, #7): the judge's
/// generic uncertainty basis ("Whether this can be safely undone needs a
/// closer look.") adds nothing the reader can weigh and sits in tension with
/// a paragraph that establishes reversibility concretely ("easy to restore
/// from history") — the verdict line must be consistent with the paragraph's
/// risk story. So the uncertainty family is omitted and the line stands as
/// the single-sentence pre-check receipt; an affirmative basis ("This can be
/// undone with a single revert.") is included.
pub fn pre_check_verdict_line(reversibility_basis: &str) -> String {
    let basis = reversibility_basis.trim();
    let informative = !basis.is_empty() && !basis.to_lowercase().contains("needs a closer look");
    if !informative {
        return "Pre-check: this step matched no known risk pattern, so no independent reviewer was called in.".to_string();
    }
    let mut sentence = basis.to_string();
    if !sentence.ends_with(['.', '!', '?']) {
        sentence.push('.');
    }
    format!("Pre-check: this step matched no known risk pattern. {sentence}")
}

/// The PROVENANCE of a deterministic reviewer-stage verdict line — which
/// safety-check story stands behind it. The card writer's verdict-line pass
/// uses this to tell the generator (and the grader) the true verification
/// status, so the generated sentence can state it honestly ("No independent
/// reviewer was called in; my own check found X") instead of implying a review
/// that never happened — or a clean bill the paragraph contradicts.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum VerdictProvenance {
    /// A substantive independent-reviewer verdict exists (escalate or approve);
    /// its reasoning is the source material. Default: matches the historical
    /// reviewer-backed path.
    #[default]
    Reviewed,
    /// No reviewer leg ran (no danger signal) — the only check behind the line
    /// is the deterministic pre-judge plus the card writer's own investigation
    /// (the paragraph itself).
    PreCheck,
    /// Every reviewer leg failed to run (infra outage) — the action waited for
    /// the human precisely because nothing could review it.
    Outage,
}

/// Classify a deterministic reviewer-stage verdict line into its
/// [`VerdictProvenance`]. `None` for an empty line (legacy producer / decision
/// card — honest absence, nothing to classify). Any non-empty line that is not
/// the pre-check receipt or an outage constant reads as `Reviewed` — the only
/// other deterministic producers are the substantive fallbacks.
pub fn classify_verdict_line(line: &str) -> Option<VerdictProvenance> {
    let l = line.trim();
    if l.is_empty() {
        return None;
    }
    if l.starts_with("Pre-check:") {
        return Some(VerdictProvenance::PreCheck);
    }
    if l == VERDICT_OUTAGE_WAITED || l == VERDICT_OUTAGE_WENT_AHEAD {
        return Some(VerdictProvenance::Outage);
    }
    Some(VerdictProvenance::Reviewed)
}

/// Map a deterministic reviewer-stage line to its CARD-SAFE deterministic
/// fallback (round 11). The "Pre-check: …" receipt — the pre-judge's EARLY
/// view — must never ship on a card face (it contradicts any paragraph whose
/// content is a freshly discovered risk); it maps to
/// [`VERDICT_NO_REVIEWER_FALLBACK`]. Every other line is already card-safe
/// (complete, honest, makes no early-view risk claim) and passes through
/// unchanged. Pure + instant: safe on the hook path (the instant floor uses it
/// with no LLM spend).
pub fn card_safe_verdict_fallback(line: &str) -> String {
    let l = line.trim();
    if l.starts_with("Pre-check:") {
        VERDICT_NO_REVIEWER_FALLBACK.to_string()
    } else {
        l.to_string()
    }
}

/// True when `line` is a deterministic reviewer-stage verdict line the card
/// writer's verdict-line pass should run over (with the FINAL card paragraph
/// in its input, graded for agreement). ROUND 11: this is now EVERY
/// deterministic family — substantive fallbacks, the pre-check receipt, and
/// the outage lines — because every card's line must be generated against the
/// paragraph's final risk story (the receipt's early view shipped verbatim
/// under freshly-discovered-risk paragraphs in round 10, 5/6 failures). A
/// non-slot line (already generated / legacy empty) is final copy.
pub fn verdict_line_needs_writer(line: &str) -> bool {
    let line = line.trim();
    line == VERDICT_ESCALATED_FALLBACK
        || line == VERDICT_APPROVED_FALLBACK
        || line.starts_with("Pre-check:")
        || line == VERDICT_OUTAGE_WAITED
        || line == VERDICT_OUTAGE_WENT_AHEAD
}

// ─────────────────────────────────────────────────────────────────────────────
// REVIEWER ATTRIBUTION — the sealed licence to write a reviewer sentence (the four-voice composition
// rebuild)
// ─────────────────────────────────────────────────────────────────────────────
//
// THE LIVE FAILURE. Two cards reached the owner's phone carrying "The independent reviewer looked at
// this and judged it safe to run." while their own ask records carried `reviewers: []`. A card that
// credits a reviewer who did not review is the worst thing that can appear on a safety surface: every
// other defect makes the reader work harder, this one makes them work less.
//
// WHY IT WAS POSSIBLE. The sentence is a `&'static str` constant. Any code
// holding a `String` could assign it, and several paths did so from a value
// that had merely travelled far enough to lose its provenance — the instant
// floor copies `input.reviewer_verdict_line` through `card_safe_verdict_
// fallback`, and `final_verdict_line` returns the same string verbatim whenever
// the generating pass cannot run. Nothing in the type system asked "did a
// reviewer actually run?", so nothing ever answered it.
//
// THE CURE IS A TYPE, NOT A CHECK. `ReviewerAttribution` is SEALED: its `_priv`
// field is private, so no other module — in this crate or any other — can build
// one with a struct literal. The ONLY constructor is [`ReviewerAttribution::
// from_record`], which returns `None` unless an independent reviewer leg
// actually returned a verdict. Every function that emits reviewer-attributed
// copy takes `Option<&ReviewerAttribution>`, so "a card claiming a reviewer
// approved when none ran" stops being a bug you can write and becomes a
// program you cannot compile. Same shape as `CardReceipt::_priv` and
// `NativeCard`'s private inner record.

/// SEALED. Proof that an independent reviewer leg actually returned a verdict
/// on this action, and therefore the ONLY licence to write a sentence on the
/// card that speaks in the reviewer's name.
///
/// Cannot be constructed by a struct literal outside this module (the `_priv`
/// field is private). Build it with [`Self::from_record`], which is the one
/// place the question "did a reviewer really run?" is answered.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ReviewerAttribution {
    legs_ran: u32,
    reasoning: String,
    escalated: bool,
    _priv: (),
}

impl ReviewerAttribution {
    /// The ONE constructor. `None` — meaning the card carries NO reviewer voice
    /// and NO verdict line at all — unless ALL of:
    ///
    /// * `legs_ran > 0`: at least one independent reviewer leg returned a
    ///   usable verdict. This is a COUNT the reviewer stage computed from its
    ///   own `legs` vector, not an inference from prose.
    /// * the deterministic verdict line classifies as [`VerdictProvenance::
    ///   Reviewed`]: a pre-check receipt means no leg was called in, and an
    ///   outage line means every leg failed — in both cases there is no
    ///   reviewer opinion to report, however many legs were attempted.
    /// * `reasoning` is non-empty: a verdict with no reasoning is not a
    ///   verdict (Part 4 D2 of the approval-cards plan), and a reviewer voice
    ///   with nothing to say is exactly the canned line this type exists to
    ///   kill.
    ///
    /// Absence is the normal, honest case and must be invisible: a card with
    /// no reviewer simply has no reviewer row, which is not a claim.
    pub fn from_record(legs_ran: u32, deterministic_line: &str, reasoning: &str) -> Option<Self> {
        if legs_ran == 0 {
            return None;
        }
        // An EMPTY line with legs on the record is a legacy row whose copy was
        // never stored — the COUNT is the provenance here, not the prose, so it
        // reads as Reviewed. An old row that predates the count has
        // `legs_ran == 0` and was already refused above.
        let provenance = classify_verdict_line(deterministic_line)
            .unwrap_or(VerdictProvenance::Reviewed);
        if provenance != VerdictProvenance::Reviewed {
            return None;
        }
        let reasoning = reasoning.trim();
        if reasoning.is_empty() {
            return None;
        }
        Some(Self {
            legs_ran,
            reasoning: reasoning.to_string(),
            escalated: deterministic_line.trim() == VERDICT_ESCALATED_FALLBACK,
            _priv: (),
        })
    }

    /// How many independent reviewer legs returned a usable verdict.
    pub fn legs_ran(&self) -> u32 {
        self.legs_ran
    }

    /// The reviewer's own reasoning — the source material for its voice on the
    /// card, and the only place a REMAINING CONCERN can honestly come from.
    pub fn reasoning(&self) -> &str {
        &self.reasoning
    }

    /// True when the reviewer ESCALATED (asked for the owner's decision) rather
    /// than raising no objection. Both are legitimate reviewer voices; a card
    /// exists either way (an escalation, or a CARD-class catastrophe the
    /// reviewer was content with), and the card must say which.
    pub fn escalated(&self) -> bool {
        self.escalated
    }

    /// The deterministic sentence to fall back to when the generating pass
    /// cannot run. Complete, honest, and — unlike the copy this replaced —
    /// never a claim that the action is already cleared to run.
    pub fn deterministic_line(&self) -> &'static str {
        if self.escalated {
            VERDICT_ESCALATED_FALLBACK
        } else {
            VERDICT_APPROVED_FALLBACK
        }
    }
}

/// The card's verdict line, gated on the sealed attribution. `None` attribution
/// ⇒ the EMPTY STRING, and every renderer omits an empty row, so a card with no
/// reviewer carries no reviewer sentence rather than an invented one.
///
/// This is the chokepoint the fabricated-attribution test mutates: with the
/// attribution argument ignored, `a_verdict_line_cannot_be_produced_without_a_
/// reviewer` goes red.
pub fn attributed_verdict_line(
    attribution: Option<&ReviewerAttribution>,
    generated: &str,
) -> String {
    let Some(att) = attribution else {
        return String::new();
    };
    let g = generated.trim();
    if g.is_empty() {
        return att.deterministic_line().to_string();
    }
    g.to_string()
}

// ─────────────────────────────────────────────────────────────────────────────
// Time helpers — ISO8601 UTC, byte-identical to the conv-server
// ─────────────────────────────────────────────────────────────────────────────

/// ISO8601 UTC timestamp the AskEnvelope validators accept (port of now_iso) —
/// `%Y-%m-%dT%H:%M:%S+00:00`, second precision, matching the Python format
/// EXACTLY so created_ts/answered_ts strings are byte-identical.
pub fn now_iso() -> String {
    iso_from_unix(now_unix())
}

fn now_unix() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

/// Format a unix timestamp as the conv-server's `time.strftime("%Y-%m-%dT%H:%M:%S",
/// time.gmtime(ts)) + "+00:00"`. Pure civil-from-days (Howard Hinnant), no chrono.
pub fn iso_from_unix(ts: f64) -> String {
    let secs = ts as i64;
    let days = secs.div_euclid(86_400);
    let rem = secs.rem_euclid(86_400);
    let (hh, mm, ss) = (rem / 3600, (rem % 3600) / 60, rem % 60);
    // civil_from_days (days since 1970-01-01)
    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097; // [0, 146096]
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365; // [0, 399]
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100); // [0, 365]
    let mp = (5 * doy + 2) / 153; // [0, 11]
    let d = doy - (153 * mp + 2) / 5 + 1; // [1, 31]
    let m = if mp < 10 { mp + 3 } else { mp - 9 }; // [1, 12]
    let year = if m <= 2 { y + 1 } else { y };
    format!(
        "{year:04}-{m:02}-{d:02}T{hh:02}:{mm:02}:{ss:02}+00:00"
    )
}

/// Parse this module's own ISO format (`%Y-%m-%dT%H:%M:%S+00:00`, the exact shape [`iso_from_unix`]
/// emits) back to unix seconds. `None` on any shape mismatch (fail-closed — callers must treat an
/// unparseable timestamp as unmatchable, never as "fresh"). Days-from-civil (Howard Hinnant), no
/// chrono; lives HERE, next to its inverse, so a format change can never split the round-trip across
/// crates. (DD-1: the ask-store's normalized approval-validity window is the load-bearing consumer.)
pub fn unix_from_iso(iso: &str) -> Option<f64> {
    let s = iso.trim();
    // "YYYY-MM-DDTHH:MM:SS+00:00" — UTC-only by construction.
    let bytes = s.as_bytes();
    if bytes.len() < 19 || bytes[4] != b'-' || bytes[7] != b'-' || bytes[10] != b'T' {
        return None;
    }
    let year: i64 = s.get(0..4)?.parse().ok()?;
    let m: i64 = s.get(5..7)?.parse().ok()?;
    let d: i64 = s.get(8..10)?.parse().ok()?;
    let hh: i64 = s.get(11..13)?.parse().ok()?;
    let mm: i64 = s.get(14..16)?.parse().ok()?;
    let ss: i64 = s.get(17..19)?.parse().ok()?;
    if !(1..=12).contains(&m) || !(1..=31).contains(&d) || hh > 23 || mm > 59 || ss > 60 {
        return None;
    }
    // Anything after second 19 must be a UTC suffix (+00:00 / Z / absent).
    match s.get(19..) {
        None | Some("") | Some("+00:00") | Some("Z") => {}
        Some(_) => return None,
    }
    // days_from_civil (Howard Hinnant) — the exact inverse of iso_from_unix.
    let y = if m <= 2 { year - 1 } else { year };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = y - era * 400; // [0, 399]
    let mp = if m > 2 { m - 3 } else { m + 9 }; // [0, 11]
    let doy = (153 * mp + 2) / 5 + d - 1; // [0, 365]
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy; // [0, 146096]
    let days = era * 146_097 + doe - 719_468;
    Some((days * 86_400 + hh * 3600 + mm * 60 + ss) as f64)
}


// ─────────────────────────────────────────────────────────────────────────────
// Test fence — never let a `cargo test` run write the owner's live files
// ─────────────────────────────────────────────────────────────────────────────

/// Are we running inside a `cargo test` binary — of ANY crate in the workspace?
///
/// WHY `cfg!(test)` IS NOT ENOUGH. `cfg!(test)` is evaluated when the crate
/// containing it is compiled, and it is true only when that crate is compiled AS
/// the test target. Built as a DEPENDENCY of another crate's test binary — which
/// is what `cargo test --workspace` does all day — it evaluates FALSE, so the
/// guard silently stops guarding and the tests write the live files.
///
/// Cargo runs test binaries out of `target/<profile>/deps/`, so the executable's
/// own directory is the tell, whichever crate is under test.
///
/// TWO LAYOUTS, AND THE SECOND ONE SWITCHED THE FENCE OFF. Newer cargo builds into its "build-dir"
/// layout and runs the test binary from `target/<profile>/build/<pkg>/<hash>/out/<name>-<hash>[.exe]`,
/// not from `deps/`. Measured on the GitHub `windows-2025` image 20261116: the exe was
/// `target\debug\build\the desktop app\7d53eac47835964a\out\owlka_desktop_lib-7d53eac47835964a.exe`,
/// this returned `false`, and every fenced append in the run went to the real `~/.claude`. Both
/// layouts are recognised by [`exe_path_is_cargo_test`]; the new one only by its full signature (an
/// `out` dir whose parent is the hash the exe name ends with, under a `build` dir), so a shipped
/// binary never matches.
///
/// THE MEASURED DAMAGE. This helper already existed, privately, in TWO crates — and neither of the two
/// files the original fix NAMED as victims was guarded. Counted on the live machine that day:
///
/// | file | rows | test rows | real rows |
/// | --- | --- | --- | --- |
/// | `owlka-gate-resume-trace.jsonl` | 1,111 | 1,095 (98.6%) | 16 |
/// | `owlka-hooks-broken.log` | 167,679 | 167,585 | 2 |
///
/// Both had GROWN since the fix landed (889 → 1,095 and 5,396 → 167,585). The two REAL rows in the
/// broken-hook log are the gate panic, sitting under 157,000 lines of
/// `{"context":"test_ctx","raw":"not a valid block"}`. These are the files someone opens to answer
/// "why didn't my approval work?", and on the day that question was asked they could not answer it.
///
/// So it lives HERE, in the universal leaf, and every `$HOME`- or
/// gate-config-derived append goes through [`live_append_blocked`].
pub fn running_under_cargo_test() -> bool {
    std::env::current_exe()
        .ok()
        .is_some_and(|p| exe_path_is_cargo_test(&p))
}

/// Does this executable path have the shape of a cargo-built test binary?
///
/// * classic layout: `target/<profile>/deps/<name>-<hash>`
/// * build-dir layout: `target/<profile>/build/<pkg>/<hash>/out/<name>-<hash>`
///
/// Split out of [`running_under_cargo_test`] so both shapes are pinned by a test
/// that does not depend on which cargo happens to be building it.
pub fn exe_path_is_cargo_test(exe: &std::path::Path) -> bool {
    let Some(dir) = exe.parent() else {
        return false;
    };
    if dir.ends_with("deps") {
        return true;
    }
    // build-dir layout: <...>/build/<pkg>/<hash>/out/<name>-<hash>[.exe]
    if !dir.ends_with("out") {
        return false;
    }
    let Some(hash_dir) = dir.parent() else {
        return false;
    };
    let Some(hash) = hash_dir.file_name().and_then(|h| h.to_str()) else {
        return false;
    };
    let under_build = hash_dir
        .parent()
        .and_then(|pkg| pkg.parent())
        .is_some_and(|b| b.ends_with("build"));
    let stem_carries_hash = exe
        .file_stem()
        .and_then(|s| s.to_str())
        .is_some_and(|s| s.ends_with(&format!("-{hash}")));
    !hash.is_empty() && under_build && stem_carries_hash
}

/// Must this append be SUPPRESSED because a test would otherwise write a live
/// user file?
///
/// True iff we are inside a cargo test binary AND `path` is not under the
/// process temp directory. Tests legitimately assert on log CONTENT by passing a
/// `TempDir` path, and those keep working; anything a test tries to append
/// outside temp is pollution by definition.
///
/// `OWLKA_TEST_FENCE_ALLOW=1` opts a specific test back in (for a test whose
/// whole subject is the fence itself). It is deliberately opt-IN: the failure
/// mode of a missing fence is silent corruption of the owner's forensics, and
/// the failure mode of an over-eager fence is a test that has to set one env var.
pub fn live_append_blocked(path: &std::path::Path) -> bool {
    if !running_under_cargo_test() {
        return false;
    }
    if std::env::var_os("OWLKA_TEST_FENCE_ALLOW").is_some() {
        return false;
    }
    !under_temp_dir(path)
}

/// True iff `path` sits under the process temp directory. Both sides are
/// canonicalised where possible so macOS's `/var` → `/private/var` symlink does
/// not make a real temp path look live. Falls back to a plain prefix compare.
fn under_temp_dir(path: &std::path::Path) -> bool {
    let tmp = std::env::temp_dir();
    let real = |p: &std::path::Path| {
        // Canonicalise the deepest EXISTING ancestor: the log file itself
        // usually does not exist yet on the first append.
        let mut cur = p;
        loop {
            if let Ok(c) = cur.canonicalize() {
                let rest = p.strip_prefix(cur).unwrap_or(std::path::Path::new(""));
                return c.join(rest);
            }
            match cur.parent() {
                Some(parent) => cur = parent,
                None => return p.to_path_buf(),
            }
        }
    };
    real(path).starts_with(real(&tmp)) || path.starts_with(&tmp)
}

// ═══════════════════════════════════════════════════════════════════════════
// THE OWNER'S STOP CONTROLS — one definition, many consumers
// ═══════════════════════════════════════════════════════════════════════════
//
// WHY THIS LIVES IN THE ZERO-DEP LEAF. Three different processes need to know
// whether the owner has told this Mac to stop, and they cannot share a crate any
// higher up: the desktop app (relaunch supervision, the product reaper), the
// gate sidecar, and the approval reviewer service. Before this, each carried its
// own copy of the two filenames. Two copies of a safety-critical path is one
// copy away from a switch that half the system honours.
//
// THE THING THAT IS EASY TO GET WRONG, and did get wrong (review): **the safe direction on "I cannot
// tell" is a property of the CONSUMER, not of the switch.** `supervision::kill_switch_active`
// returned `true` when `HOME` was unset, which is exactly right for its original caller — a
// relauncher that must refuse to relaunch when it cannot prove the owner did not stop it — and
// exactly inverted for the product reaper, where the same `true` ARMS a process killer on a machine
// it can no longer read the switch on.
//
// So this returns `Option`, and every consumer must state its own fail direction
// at the call site. There is deliberately no `-> bool` convenience wrapper here:
// the whole defect was one `bool` serving two opposite consequences.

/// The MASTER stop control (`~/.claude/kill_switch`). Halts Claude-spawned
/// background automation. Per the kill-switch rule it deliberately does
/// NOT disarm the safety gates and does NOT stop approval cards — the approval
/// process **and its reviewers** are the minimum effective instance and survive a
/// master trip.
pub const MASTER_STOP_FILE: &str = "kill_switch";

/// The OWLKA-SURFACE stop control (`~/.claude/kill_switch_owlka`). Pauses the
/// public customer card surface. The gate hook honours this one: it short-circuits
/// to a hold/deny BEFORE the reviewer is ever invoked.
pub const OWLKA_STOP_FILE: &str = "kill_switch_owlka";

/// Which of the owner's stop controls are thrown right now.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct StopControls {
    /// `~/.claude/kill_switch`
    pub master: bool,
    /// `~/.claude/kill_switch_owlka`
    pub owlka: bool,
}

impl StopControls {
    /// True iff EITHER control is thrown.
    pub fn any(&self) -> bool {
        self.master || self.owlka
    }
}

/// Directory holding the stop-control files.
///
/// `OWLKA_KILL_SWITCH_DIR` overrides it, in production as well as in tests — the
/// same shape as `monitor::default_master_kill_switch_path`'s
/// `OWLKA_MASTER_KILL_SWITCH_PATH`, so there is one grammar for redirecting a
/// switch rather than two.
///
/// Returns `None` when `HOME` is unset and no override is given: the switch
/// cannot be located, so no honest answer exists.
pub fn stop_control_dir() -> Option<std::path::PathBuf> {
    if let Some(d) = std::env::var_os("OWLKA_KILL_SWITCH_DIR") {
        return Some(std::path::PathBuf::from(d));
    }
    // TEST HERMETICITY. Without this, any `cargo test` on a developer's Mac reads
    // his REAL `~/.claude/kill_switch`, so a suite would behave differently
    // depending on whether he happened to have the brake on. Under a test binary
    // the switch is only ever the explicit override above.
    if running_under_cargo_test() {
        return Some(std::path::PathBuf::from("/nonexistent/owlka-test-killswitch-dir"));
    }
    std::env::var_os("HOME").map(|h| std::path::PathBuf::from(h).join(".claude"))
}

/// Read both stop controls.
///
/// `None` = the switch directory could not be located at all. **The caller must
/// decide what that means**, because the safe direction differs per consumer:
///
///   * a relauncher → treat as STOPPED (never silently bypass the owner's stop);
///   * the product reaper → treat as NOT stopped (never arm a killer blind);
///   * the reviewer's outage branch → treat as STOPPED (never auto-approve blind).
pub fn stop_controls() -> Option<StopControls> {
    let dir = stop_control_dir()?;
    Some(StopControls {
        master: dir.join(MASTER_STOP_FILE).exists(),
        owlka: dir.join(OWLKA_STOP_FILE).exists(),
    })
}




// ── A REVIEW MUST COVER WHAT IT APPROVES ────────────────────────

/// Phrasings in which a review signs off while disclaiming coverage of the very
/// thing it is signing off. Normalised (lowercased, whitespace-collapsed).
const COVERAGE_DISCLAIMERS: &[&str] = &[
    "does not cover",
    "doesn't cover",
    "do not cover",
    "did not examine",
    "didn't examine",
    "did not inspect",
    "didn't inspect",
    "did not look at",
    "didn't look at",
    "have not verified",
    "haven't verified",
    "not verified what",
    "without examining",
    "without inspecting",
    "cannot vouch for",
    "can't vouch for",
    "makes no claim about",
    "no claim about the contents",
];

/// `Some(reason)` when a review disclaims coverage of what it is approving.
///
/// This is the afternoon card in one function: the reviewer wrote *"the reviewer's sign-off does not
/// cover what else the folder contains"* and the pipeline treated it as an approval with a caveat. It
/// is not a caveat. A review that has not looked at the target has not reviewed it, and
/// [`classify_review`] converts this into [`ReviewVerdict::Failed`] so it can never become an
/// approval.
///
/// Pure + testable, and deliberately scoped to a review's OWN text — it never
/// looks at the card, because by card-writing time the decision is already made.
pub fn coverage_disclaimer_issue(findings: &str) -> Option<String> {
    let norm = findings
        .to_lowercase()
        .replace(['’', '`'], "'")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");
    COVERAGE_DISCLAIMERS.iter().find(|d| norm.contains(**d)).map(|d| {
        format!(
            "The review signs off while saying it \"{d}\" the thing it is approving. A review \
             that has not looked at the target has not reviewed it: this is a FAILED review, \
             not an approval with a caveat. Inspect the target and decide."
        )
    })
}


// Every test binary runs against a throwaway $HOME, never the real one (see owlka-test-home).
