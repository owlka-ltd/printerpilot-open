//! The ONE model-facing truncation helper for card-authoring prompts.
//!
//! WHY THIS EXISTS. Every card-authoring pass builds its prompt by pasting the command, the reviewer's
//! notes, the stakes and the paragraph into a template, each one clamped to a char budget so a huge
//! input can't blow the prompt. The clamps in `owlka-card-prose::card_writer` and `owlka-card-grader`
//! were found to be cutting SILENTLY: measured over the live store, 29% of gated commands exceeded the
//! writer's budget and 18% exceeded the grader's, the longest being 8,120 characters — a card authored
//! from 7% of it, cross-examined against 11% of it, and passed. The model had no way to know it had
//! been cut, so it described step one with total confidence, said nothing about the rest, and the
//! owner approved the whole script.
//!
//! Both were fixed by appending a prose marker. **Five sibling helpers doing the
//! same job on the same surface were not** — including the two that cut the
//! COMMAND fed to the investigator and to the verdict-line writer, and the
//! verdict line is the single safety sentence that renders on the card face.
//! That divergence is what this module closes for the four MODEL-FACING ones:
//! there is now one helper, so a fix lands everywhere or nowhere. The remaining
//! one is human-facing and belongs to TRUNC-1 (below); both human-facing sites
//! are named, with reasons, in the fence's `SILENT_EXEMPT` list.
//!
//! AUDIENCE. This marker is MODEL-FACING and deliberately prose: it is read by
//! the Sonnet pass building the card, and it instructs. The HUMAN-facing side —
//! the strings that render on the card itself — carries a different, quieter
//! marker (`… (+N more characters not shown)`, spec ledger row TRUNC-1, owned by
//! `owlka-risk-classifier`). Two audiences, two markers, one convention each.
//! Do not add a third.
//!
//! The marker cannot restore the missing text. "There is more you cannot see" is
//! the difference between a card that is incomplete and a card that is
//! misleading.

/// The literal that makes a cut visible in a prompt. Grep-able, and pinned by
/// the source-scan fence in `tests/truncation_fence_source_scan.rs`.
pub const TRUNCATION_MARKER: &str = "[... TRUNCATED:";

/// The shared char budget for the RAW COMMAND embedded in a card-authoring
/// prompt (writer, investigator, verdict-line writer, grader).
///
/// It was 600 in the writer and the investigator, 900 in the grader and 400 in
/// the verdict-line writer — four disagreeing numbers, and the smallest of them
/// fed the one safety sentence that renders on the card face. Over the live
/// store, 29% of gated commands exceeded 600 characters.
///
/// 2,000 is the same ceiling the human-facing preview uses (spec ledger row
/// TRUNC-1), chosen so every realistic command reaches the model verbatim. At
/// roughly 500 tokens it is a rounding error against the prompt's own preamble,
/// so there is no latency argument for cutting the one input the whole card is
/// about. Anything longer is still DISCLOSED, never silently dropped.
pub const COMMAND_PROMPT_CHARS: usize = 2_000;

/// The char budget for the RAW COMMAND in the ACTION-GATE REVIEWER's prompt —
/// the one model that decides whether the command runs at all.
///
/// WHY IT IS NOT [`COMMAND_PROMPT_CHARS`] (live card `a real ask`). The reviewer is told, rightly,
/// never to approve a part of a command it was not shown (`NOTE_REVIEWER`). At 2,000 chars that turns
/// every long command into an escalation regardless of what it does: a 3,592-char heredoc that edited
/// two files in a scratch worktree came back "Only those two files change, and both can be restored
/// exactly. But I was shown only the first part of a longer command" — ESCALATE, and the owner was
/// carded. The reviewer's own limit had become the customer's card.
///
/// 24,000 chars (~6k tokens) fits every command in the live store; a cut past it
/// is still disclosed, and still withholds approval. The card-authoring prompts
/// keep [`COMMAND_PROMPT_CHARS`]: they DESCRIBE a decision already made.
///
/// The name keeps `COMMAND_PROMPT_CHARS` as a substring on purpose: it is the
/// anchor `tests/command_fence_source_scan.rs` uses to find every prompt that
/// embeds the raw command, so this site stays fenced-and-checked.
pub const REVIEWER_COMMAND_PROMPT_CHARS: usize = 24_000;

/// The char budget for ONE reviewer leg's own reasoning block (What / Why /
/// Breaks / Decide). It was 600, which cut the "Breaks" line mid-sentence on the
/// live card above, so the owner's fallback card showed "But I was shown only
/// the first part of a longer c…" as the reviewer's last word. The block is the
/// customer-visible substance of every fallback card; 1,500 fits the four-line
/// format whole.
pub const REVIEWER_FINDINGS_CHARS: usize = 1_500;

/// Note for a clamp on the RAW COMMAND handed to a card AUTHOR. The author must
/// not present a partial command as the whole action — AND must not present the
/// cut itself to the reader as a danger of the action.
///
/// WHY THE SECOND HALF EXISTS (audit of the last 50 cards). This note used to read, in full: "Do NOT
/// describe this command as complete, and say plainly that there is more you cannot see." That is half
/// a rule. It says DISCLOSE the cut; it never says the cut is OURS. So the author disclosed it
/// honestly, fluently — and as a property of the command. Five cards in one audit window escalated
/// Owlka's own prompt budget into the reason for asking. Verbatim from a shipped card, over a
/// 3,920-char command clamped at 2,000:
///
/// > "the command that writes it is built around **roughly 2,000 more
/// > characters I was never shown**, so I can't rule out that the hidden part
/// > breaks out of the file-writing step and actually runs one of those
/// > disguised commands for real"
///
/// 3,920 − 2,000 = 1,920. The card described our budget and called it a threat,
/// and the owner approved all five — which is the "just tap yes" loop this
/// product exists to prevent.
///
/// The author holds Read/Grep and is given the session transcript path, so the
/// cut is RESOLVABLE, not merely disclosable: the fix is to go and read the
/// whole command, not to hand the reader a doubt the machine could have
/// settled. Nothing here weakens a refusal about a GENUINE unknown — the last
/// sentence says so explicitly, because an author that goes quiet about real
/// uncertainty is a worse failure than the one being fixed.
///
/// AND THE RESOLVE ROUTE DOES NOT EXIST ON EVERY SURFACE THAT GETS THIS NOTE (review). Three prompts
/// clamp the raw command with it, and only ONE of them can carry out the instruction: the investigator
/// holds Read/Grep AND is handed `transcript_path`. `card_writer` (TIER B) holds the tools but is
/// given no transcript path, and `verdict_line` — the ONE safety sentence on the card face — runs with
/// NO tools at all. Gating the "I could not see all of it" disclosure solely on a read that was
/// ATTEMPTED and FAILED would therefore silence those two surfaces on an impossible precondition, and
/// a card authored from part of a command that never says so is the incident verbatim. So the
/// disclosure is also open to an author with no way to attempt the read — still framed as OUR limit,
/// never as a hazard.
pub const NOTE_COMMAND_AUTHOR: &str =
    "THIS CUT IS OWLKA'S OWN PROMPT BUDGET. It is a limit on what we handed you — never a \
     property of the command, never something the command is hiding, and never evidence of \
     anything. A long command is not a suspicious one. So: do NOT describe this command as \
     complete, and do NOT put the text beyond this cut to the reader as a hazard, an unknown, \
     or the reason you are asking. If what is beyond the cut could change the decision, GO AND \
     READ THE WHOLE COMMAND: Grep the session transcript named in your context for a \
     distinctive phrase from the part you WERE shown, and write the card from the full text. \
     If the safety reviewer's own finding rests on this same cut, that is this same budget and \
     not an independent danger signal — resolve it the same way, then RECONCILE it in one \
     clause: say the earlier check was made on only part of the command and state what reading \
     the whole of it established (\"the automatic check only saw the first part of this; I read \
     all of it and it is one block of text that closes cleanly, so none of it runs\"). That is \
     a concern you have SETTLED, and it must never be written as a live one. With no such \
     finding to reconcile, do not raise the cut at all — unless the read above was ATTEMPTED \
     and FAILED, or you have no tool or transcript path with which to attempt it, and then \
     only as a limit on how well I could check this (\"I could not see all \
     of it\"), never as a danger of the action. Genuine unknowns in the ACTION ITSELF — a \
     script whose contents you could not read, an address that would not answer, a target you \
     could not inspect — are untouched by this rule: report those exactly as you would have.";

/// Note for a clamp on text handed to a card GRADER. The grader's job is to
/// cross-examine the card against the command, so it must not fault the card for
/// omitting text the grader itself cannot see, nor certify coverage it cannot
/// check.
pub const NOTE_GRADER: &str =
    "Do not fault the card for omitting what is beyond this cut, and do not certify the card as \
     covering the whole command.";

/// Note for a clamp on text handed to the ACTION-GATE REVIEWER — the model that
/// decides whether a command is safe enough to run unattended.
///
/// Its audience is neither an author nor a grader, and its failure mode is the
/// worst of the three: a reviewer that cannot see the whole command and
/// approves anyway has approved the part it never read. The gate's own defect
/// class (a verdict with no content behind it) applies here in a second form —
/// a verdict with no COMMAND behind it.
pub const NOTE_REVIEWER: &str =
    "You have NOT been shown the whole command. Do not APPROVE what you cannot see: treat \
     everything beyond this cut as unreviewed, and say so in your reasoning.";

/// Note for a clamp on supporting CONTEXT (stakes, reviewer notes, the session
/// brief, the card paragraph). Not the action itself, but a conclusion drawn
/// from a cut version of it must not be stated as complete.
pub const NOTE_CONTEXT: &str =
    "This text was cut short — treat anything beyond the cut as unknown, never as absent.";

/// Truncate `s` to `max` characters, SAYING SO when it cuts.
///
/// Returns either the trimmed string character-identical (when it fits), or its
/// first `max` characters followed by a marker naming how many characters are
/// missing plus the caller's audience-specific `note`. There is no third
/// outcome, and no silent cut.
///
/// Char-based throughout, so a cut can never land mid-codepoint.
pub fn clamp_disclosed(s: &str, max: usize, note: &str) -> String {
    if s.chars().count() <= max {
        return s.trim().to_string();
    }
    let head: String = s.chars().take(max).collect();
    let omitted = s.chars().count() - max;
    format!(
        "{}\n{TRUNCATION_MARKER} {omitted} more characters are NOT shown. {note}]",
        head.trim()
    )
}

/// True when `s` carries the disclosure marker — i.e. it is a cut that says so.
pub fn is_disclosed_truncation(s: &str) -> bool {
    s.contains(TRUNCATION_MARKER)
}

