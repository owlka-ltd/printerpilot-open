//! CARD-QUALITY GATE — PATH A (the desktop app issue #831).
//!
//! A reviewer that concludes an action is harmless or read-only should approve it, not raise a card. If it does not conclude
//! that but obvious information is missing, the request goes back to the agent to try again.
//!
//! This module builds the FIRST half of that: [`verdict_is_affirmatively_harmless`]
//! is DEFENCE IN DEPTH on top of an earlier change's classifier fixes — whatever else
//! slips a false card through the classifier, if the reviewer's OWN words carry
//! no worry, the card bar §4 says the card has no business existing ("if you
//! cannot write the worry, do not write the card").
//!
//! # Why this can exist at all
//!
//! [`ReviewerVerdict::decision`] and [`ReviewerVerdict::reasoning`] are set
//! independently — one is a structured field the aggregator computes, the other
//! is prose (either a canonical constant, e.g. the no-danger-signal short-
//! circuit's "This action carries no flagged risk…", or LLM-generated text).
//! They are SUPPOSED to agree. When they do not — `decision == Escalate` yet the
//! reasoning affirmatively states the action is harmless, read-only or
//! reversible and names no adverse concern — that disagreement is itself the
//! bug this predicate exists to catch, on the reasonable presumption that a
//! reviewer that could find nothing wrong to say has, in substance, found
//! nothing wrong.
//!
//! # The scope boundary — deliberately narrow, and load-bearing
//!
//! **This predicate must be consulted only from an arm that already HONOURS the
//! reviewer's structured decision** — i.e. where
//! [`owlka_approval_contract::DecisionArm::discards_reviewer_verdict`] is
//! `false` (today: the judged `NeedsJudgement` and `MandatoryReview` arms).
//!
//! The three FLOOR arms (`CatastropheCard`, `SafetyNet`, `SafetyNetSource`) run the reviewer only to
//! GROUND the card's reasoning and card in EVERY mode BY DESIGN, *regardless* of the verdict — that is
//! the human-in-the-loop floor MUST-FIX #2 triple review restored (audit §4, the P0 fix: an in-session
//! agent must never be able to arm the owner break-glass, hit a printer estop, or exfiltrate a secret
//! invisibly, no matter how confidently a reviewer — LLM or otherwise — vouches for it). This gate is
//! ADDITIVE to that floor and must never relax it, so it does not even look at the verdict text for
//! those classes: [`verdict_is_affirmatively_harmless`] itself refuses outright whenever
//! `facts.catastrophe_card || facts.safety_net` is set, as a belt-and-braces guard independent of the
//! caller's own arm check.
//!
//! # The hard safety invariant (issue #831)
//!
//! "Only read-only/reversible actions may terminate in auto-approve." This
//! predicate refuses immediately unless `facts.reversibility.reversible` is
//! `true` — the pre-judge's OWN deterministic signal, computed with no LLM
//! involved, independent of (and consulted BEFORE trusting) the reviewer's
//! prose. Reversibility is checked first and is not itself sufficient (a
//! printer GET "can look read-only" — see [`ComputedFacts::catastrophe_card`]'s
//! own doc comment) — both checks must pass.

use owlka_approval_contract::{ComputedFacts, ReviewerDecision, ReviewerVerdict};

/// Phrases that affirmatively claim the action is harmless / already cleared.
/// The first five are the canonical [`owlka_vocab::VERDICT_LINE_BANNED_SAFETY_CLAIMS`]
/// — reused rather than duplicated so the two lists cannot drift — plus the
/// handful of additional plain-English spellings this reviewer service and its
/// LLM legs are seen to use for the same claim.
fn harmless_markers() -> Vec<&'static str> {
    let mut v: Vec<&'static str> = owlka_vocab::VERDICT_LINE_BANNED_SAFETY_CLAIMS.to_vec();
    v.extend_from_slice(&[
        "harmless",
        "read-only",
        "read only",
        "reversible and ordinary",
        "raised no objection",
        "nothing that reads as dangerous",
    ]);
    v
}

/// True iff the reviewer's OWN verdict, in its own words, affirmatively
/// concluded the action is harmless / read-only / reversible and articulated
/// no adverse concern — the "path A" trigger of the desktop app issue #831.
///
/// Fails CLOSED (returns `false`, i.e. "keep showing/carding") on any doubt:
/// no reversibility signal, any catastrophe/safety-net floor class, empty
/// reasoning, or a genuine worry ANYWHERE in the text. Only fires on a
/// genuine, specific, affirmative harmless claim with nothing to weigh
/// against it — see the module doc for the full scope boundary this must be
/// called under.
///
/// SINGLE SOURCE OF TRUTH FOR "IS THERE A WORRY" (the desktop app #834 review
/// round 1). This used to keep its own hand-rolled adverse-marker word list,
/// separate from [`crate::escalation_states_a_worry`]/[`crate::WORRY_MARKERS`]
/// — the SAME crate's OWN, already-tested detector for "does this text state
/// a genuine worry" (the card bar §4). The two lists drifted apart
/// immediately: `escalation_states_a_worry` recognises "cannot be undone",
/// "accidentally", "permanently", "no way back" and more, none of which were
/// in the downstream list, so a verdict like *"This looks harmless, but
/// running this would restart the production service mid-request, causing a
/// brief outage that cannot be undone until it restarts"* passed the
/// downstream check and auto-approved — silently dropping a real, stated
/// worry (the exact the review bar §3 / the card bar §4 failure this whole gate
/// exists to prevent). Consulting the shared function directly means there is
/// exactly one place in this crate that decides "does this text carry a
/// worry", and both callers see every future addition to it.
pub fn verdict_is_affirmatively_harmless(verdict: &ReviewerVerdict, facts: &ComputedFacts) -> bool {
    // HARD SAFETY INVARIANT: only a reversible/read-only action may ever terminate in auto-approve. This
    // is the pre-judge's OWN deterministic signal — never derived from the reviewer's prose, which this
    // predicate exists to sanity-check rather than trust blindly.
    if !facts.reversibility.reversible {
        return false;
    }
    // Never for the classes the product deliberately keeps human-decided regardless of what any reviewer
    // concludes (see module doc, the P0 fix). `reversibility.reversible` above is not enough on its own —
    // a printer GET "can look read-only" while still being `catastrophe_card`/`safety_net`-flagged by the
    // deterministic classifier.
    if facts.catastrophe_card || facts.safety_net {
        return false;
    }

    let text = format!("{} {}", verdict.reasoning, verdict.verdict_line);
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return false;
    }
    // If the text states a genuine worry BY ITS OWN VOCABULARY, it is not
    // harmless — whatever harmless-sounding phrase also appears in the same
    // text ("this looks harmless, but…" is not harmless).
    if crate::escalation_states_a_worry(trimmed) {
        return false;
    }
    let lower = trimmed.to_lowercase();
    harmless_markers().iter().any(|m| lower.contains(&m.to_lowercase()))
}

/// Which way a card is MALFORMED / missing obvious required info — the Path B trigger. `Copy` so it
/// can pass by value into the hook's durable retry-counter closure.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MalformedCard {
    /// (b) The pre-judge could not name what the action does — the deterministic
    /// "could not determine what change" signal (an empty
    /// [`ComputedFacts::resolved_action`]) — so the card has no subject to show.
    UnresolvedSubject,
    /// (a) The producing agent gave no reason AND the reviewer stated no
    /// specific concern, so the card would carry no "why" at all: the bare
    /// "Claude gave no reason" card that the card bar §4 says has no business
    /// existing ("if you cannot write the worry, do not write the card").
    NoReasonNoConcern,
}

/// PATH B (the desktop app issue #831). Returns the way the card is malformed iff
/// the card the pipeline is about to author would be MALFORMED / missing obvious
/// required info — so, instead of ever showing an empty card, it should be
/// BOUNCED BACK to the producing agent to regenerate (state its reason /
/// re-resolve the subject). `None` = the card is fine and shows as today.
///
/// # Scope boundary — identical to Path A, and load-bearing
///
/// The caller consults this ONLY from a verdict-honouring arm
/// (`!DecisionArm::discards_reviewer_verdict`), AFTER Path A did NOT fire, and
/// AFTER the reviewer produced a USABLE verdict — a reviewer OUTAGE
/// (`ReviewerVerdict::no_usable_verdict`) is handed off / carded, never bounced,
/// because bouncing to the agent cannot fix a reviewer that did not run. As a
/// belt-and-braces guard independent of the caller's own arm check, this refuses
/// outright (`None`) on any `catastrophe_card`/`safety_net` floor class: the
/// human-decision floor NEVER bounces and NEVER auto-approves (issue #831
/// invariant 3), exactly as [`verdict_is_affirmatively_harmless`] refuses there.
///
/// # Why `agent_gave_reason` is a bool parameter, not an `AgentReason`
///
/// A source scan bans this crate (`owlka-approval-reviewer`) from touching the
/// UNTRUSTED agent reason at all — it must reach no stage that decides. Path B
/// is a card-QUALITY decision, not a risk decision (it can only ever ask for a
/// BETTER card, never lower a verdict or auto-approve on the reason's say-so),
/// but keeping the identifier out of this crate keeps that scan honest. The
/// pipeline — which legitimately plumbs the reason to the card writer — computes
/// the boolean and hands it over.
pub fn card_is_malformed_for_regeneration(
    agent_gave_reason: bool,
    verdict: &ReviewerVerdict,
    facts: &ComputedFacts,
) -> Option<MalformedCard> {
    // The human-decision floor never bounces (and never auto-approves): mirror
    // Path A's belt-and-braces refusal so Path B can never soften a floor card.
    if facts.catastrophe_card || facts.safety_net {
        return None;
    }
    // (b) No subject to name. `resolved_action` is the deterministic gate-time
    // signal — the background writer's deeper read-only git/gh subject probe is
    // not affordable on the synchronous hook — and an empty one is exactly the
    // native-fallback / stale-row "could not determine what change" case the
    // permission-card floor writer documents.
    if facts.resolved_action.trim().is_empty() {
        return Some(MalformedCard::UnresolvedSubject);
    }
    // (a) No "why" from anyone: the agent gave no reason AND the reviewer stated
    // no specific worry, so the card would be the bare "Claude gave no reason"
    // card. If the reviewer DID state a worry this is a genuine card (Path C)
    // and must NEVER be bounced — so the SAME single-source worry detector Path
    // A uses ([`crate::escalation_states_a_worry`]) gates this, and any future
    // addition to it is honoured here with no separate edit.
    if !agent_gave_reason
        && !crate::escalation_states_a_worry(&format!(
            "{} {}",
            verdict.reasoning, verdict.verdict_line
        ))
    {
        return Some(MalformedCard::NoReasonNoConcern);
    }
    None
}

/// PATH D — CARD-BAR §4 (the SAME-DAY follow-up to issue #1025's approve-wins fix above). The live
/// card: a probe script written into a scratch folder was escalated, and the card writer's own text
/// admitted "gave no specific worry, only a description of what it does … This card exists because a
/// flagged action without a stated concern still goes to you" — an exact restatement of the card bar §4's
/// rule ("if you cannot write the worry, do not write the card"), shipped as a card anyway. `true` iff
/// this verdict is exactly that shape: a substantive Escalate whose reasoning states no specific
/// concern of its own.
///
/// CHECKED BY EXACT SENTINEL CONTAINMENT, never by re-running
/// [`crate::escalation_states_a_worry`] against `verdict.reasoning`:
/// [`crate::escalation_reasoning`] substitutes
/// [`crate::ESCALATE_WITHOUT_WORRY_FALLBACK`] whenever no escalating leg's own
/// text passed that detector, and the fallback sentence itself reads "…with no
/// stated reason to think Claude got something wrong" — which contains the
/// marker "reason to think" INSIDE ITS OWN DISCLAIMER. Re-scanning the
/// substituted text with the same detector would read the disclaimer as a
/// stated worry and this predicate would never fire for the exact case it
/// exists to catch. The sentinel is produced in exactly one place, exactly
/// when no leg stated a worry, so containment is exact rather than a second,
/// riskier heuristic — the same "one source of truth" reasoning
/// [`verdict_is_affirmatively_harmless`]'s own doc explains for Path A.
///
/// HARD SAFETY INVARIANT, same as Path A: only a reversible/read-only action may terminate this way,
/// checked first and never overridden by prose (or its absence).
///
/// `false` for a total-outage Escalate ([`crate::total_failure_reasoning`] is
/// a different function entirely and never emits this sentinel) and for a
/// substantive Escalate carrying a genuine, specific concern (unchanged:
/// still cards). Callers gate this on `!facts.is_fixed_catastrophe`
/// themselves, mirroring how each floor arm already gates a genuine Approve —
/// a fixed-list member must still card regardless of what the reviewer's
/// prose says or omits.
pub fn escalate_states_no_concern(verdict: &ReviewerVerdict, facts: &ComputedFacts) -> bool {
    if !facts.reversibility.reversible {
        return false;
    }
    matches!(verdict.decision, ReviewerDecision::Escalate)
        && verdict.reasoning.contains(crate::ESCALATE_WITHOUT_WORRY_FALLBACK)
}

