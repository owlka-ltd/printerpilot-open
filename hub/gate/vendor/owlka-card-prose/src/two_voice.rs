//! TWO VOICES, AND NO WRITER — the card is the agent's proposal and the
//! reviewer's verdict, rendered deterministically.
//!
//! # What changed, and what proved it
//!
//! The four-voice card (morning) had Owlka's own check as a third party. That afternoon a card said,
//! in the REVIEWER'S voice:
//!
//! > *"the reviewer's sign-off does not cover what else the folder contains."*
//!
//! and the Owlka voice then went and found what else it contained: a recovery
//! snapshot holding 38 background-job configurations, four of which exist
//! nowhere else on the machine, plus a customer-facing build copy. The agent's
//! proposal had called all 67 items "superseded builds, all recreatable". It
//! was wrong, and approving it would have destroyed unrecoverable files.
//!
//! The owner's conclusion
//!
//! He is right on all three counts, and each is a structure here:
//!
//! 1. **A reviewer that declines to look at what it is approving is not
//!    reviewing.** [`coverage_disclaimer_issue`] makes a sign-off that disclaims
//!    coverage of its own target a FAILED review, not a caveat.
//! 2. **A second voice covering for it is not a design.** The Owlka voice is
//!    retired; its fact-finding is the reviewer's job and lives in the reviewer's
//!    words.
//! 3. **The writer is not a participant, and need not be a model.** [`render_card`] composes the two
//!    voices deterministically. That removes, at a stroke, the forged-label class, the non-converging
//!    writer loop, the writer-versus-grader contradiction, and every bare-card path — every card fault
//!    seen lived in that layer.
//!
//! # What a card MEANS now
//!
//! The owner sees only proposals the reviewer has APPROVED. A card asks, never "is this safe?" — the
//! second question is the reviewer's and is answered before he is disturbed. When the reviewer wants
//! changes the agent revises and it goes back ([`ReviewRound`]).
//!
//! # What happens when they cannot agree — a DECISION, not a failure notice
//!
//! A first cut of this ended the stall with a card saying the step could not be
//! made sound. The owner rejected that ending, and his reasoning is better:
//!
//! So at [`MAX_REVIEW_ROUNDS`] BOTH parties are handed [`reframe_brief`] — not
//! "try again" but "what is the best thing we can do here, and what does it
//! cost" — and what reaches him is [`RenderedCard::Compromise`]: the best
//! available (or explicitly LEAST BAD) approach, what it does NOT cover named
//! concretely, and the question. **It carries a real Approve**, because a
//! decision he cannot act on is not a decision.
//!
//! A reviewer that can only say no is as useless as a writer that can only say
//! yes.
//!
//! # The three ways that could go wrong, all built for
//!
//! * **Silent stall.** Reaching the bound with nobody reframed is a surfaced
//!   defect ([`render_card_checked`] returns `Err`), never silence.
//! * **A compromise reading as agreement.** The card STATES that they did not
//!   agree and carries the unresolved objection
//!   ([`RenderedCard::states_the_disagreement`]). Hiding the disagreement would
//!   be the real defect; the fix is to surface it WITH a workable option, not
//!   to withhold the option.
//! * **Laundering.** Three failed rounds must never turn a genuinely unsafe
//!   action into an approvable one. Only an unresolved disagreement about
//!   QUALITY is eligible ([`ReviewVerdict::is_reframable`]); a
//!   [`ReviewVerdict::Blocked`] refusal or a [`ReviewVerdict::Failed`] review is
//!   [`RenderedCard::Held`] whatever the round count, and the test is a match on
//!   the VERDICT TYPE rather than on anything anybody wrote.

use crate::prose::CardProse;
use crate::slots::{assemble_body, CardSlots};

/// How many times the agent may revise before the owner is told it could not be
/// made sound. Three: enough for a real objection to be answered, short enough
/// that work never stalls silently.
pub const MAX_REVIEW_ROUNDS: u32 = 3;

/// What the reviewer decided, having actually looked.
///
/// The split between [`ReviewVerdict::ChangesRequested`] and
/// [`ReviewVerdict::Blocked`] is the load-bearing one, and it is STRUCTURAL
/// rather than a matter of wording: only a disagreement about QUALITY or
/// TRADE-OFF may be reframed into a compromise the owner is asked to accept.
/// A refusal — a catastrophe row, the printer hook, anything the reviewer
/// BLOCKS rather than merely objects to — never can. Without that line, three
/// failed rounds would be a route by which a genuinely unsafe action launders
/// itself into an approvable one.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ReviewVerdict {
    /// The proposal is sound. Becomes an ordinary approval card.
    Approved,
    /// The proposal must change first — a disagreement about quality or
    /// trade-off. The agent revises; the owner sees nothing. ELIGIBLE for
    /// reframing into a compromise at the bound.
    ChangesRequested { objection: String },
    /// REFUSAL CLASS. The reviewer does not want this done at all, at any
    /// quality. NEVER reframable: no number of rounds turns it into something
    /// the owner may be asked to accept.
    Blocked { reason: String },
    /// The review itself did not happen properly — including a sign-off that
    /// disclaims coverage of the thing it is approving. Also NEVER reframable:
    /// there is nothing to compromise ABOUT until something has been reviewed.
    Failed { reason: String },
}

impl ReviewVerdict {
    pub fn is_approved(&self) -> bool {
        matches!(self, ReviewVerdict::Approved)
    }

    /// May this verdict be REFRAMED into a compromise the owner is asked to
    /// accept?
    ///
    /// Only an unresolved disagreement about quality or trade-off. This is the
    /// guard against the obvious abuse of the reframe: `Blocked` is a refusal
    /// and `Failed` is an absent review, and neither becomes acceptable by
    /// being disagreed with three times.
    pub fn is_reframable(&self) -> bool {
        matches!(self, ReviewVerdict::ChangesRequested { .. })
    }

    /// The standing objection, for the card that carries the disagreement.
    pub fn objection(&self) -> Option<&str> {
        match self {
            ReviewVerdict::ChangesRequested { objection } => Some(objection),
            ReviewVerdict::Blocked { reason } | ReviewVerdict::Failed { reason } => Some(reason),
            ReviewVerdict::Approved => None,
        }
    }
}

/// THE COMPROMISE — what agent and reviewer produce when they are REFRAMED at
/// the bound.
///
/// A failure notice is not an acceptable ending for a card.
///
/// So the ending is not "we failed". It is a real decision with its limits
/// named: the best available approach, what it does not cover, and the
/// question. A reviewer that can only say no is as useless as a writer that can
/// only say yes.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Compromise {
    /// The best available approach — in plain terms, what would actually be
    /// done.
    pub proposal: String,
    /// True when this is the LEAST BAD rather than a good option. Labelled
    /// honestly on the card; a compromise sold as a clean fix is the defect
    /// this whole surface exists to prevent.
    pub least_bad: bool,
    /// What it does NOT cover, named concretely: the edge cases, the residual
    /// risk, the thing that stays broken. Never a hedge.
    pub not_covered: Vec<String>,
}

impl Compromise {
    /// Build one, REFUSING a compromise that names no limitation.
    ///
    /// A compromise whose limits are empty is either a clean fix (in which case
    /// the reviewer should have approved it) or an unexamined one being sold as
    /// clean. Both are worse than saying nothing, so this is structural rather
    /// than a content rule.
    pub fn new(proposal: &str, least_bad: bool, not_covered: Vec<String>) -> Result<Self, &'static str> {
        if proposal.trim().is_empty() {
            return Err("a compromise must say what would actually be done");
        }
        let not_covered: Vec<String> = not_covered
            .into_iter()
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .collect();
        if not_covered.is_empty() {
            return Err(
                "a compromise must name what it does NOT cover — if nothing is left \
                 uncovered it is not a compromise and the reviewer should have approved it",
            );
        }
        Ok(Self { proposal: proposal.trim().to_string(), least_bad, not_covered })
    }
}

/// THE REFRAME — the instruction both parties are given at the bound.
///
/// Not "try again", and what it costs. Exposed as a value rather than left implicit in a prompt so the
/// instruction is inspectable and testable, and so the same words reach the agent and the reviewer.
pub fn reframe_brief(objection: &str) -> String {
    format!(
        "You and the independent reviewer have not converged after {MAX_REVIEW_ROUNDS} rounds. \
         STOP trying to satisfy the objection in full. The standing objection is: {}\n\n\
         Answer ONE question instead: what is the BEST thing we can do here — or, if there is \
         no good option, the LEAST BAD one — and what does it cost? Name concretely what your \
         proposal does NOT cover: the edge cases, the residual risk, the thing that stays \
         broken. The owner will be asked whether that is good enough, so an honest limitation \
         is worth more to him than a clean-looking answer. Perfection is not the goal.",
        objection.trim()
    )
}

/// The reviewer's output, as the card will carry it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ReviewerSay {
    pub verdict: ReviewVerdict,
    /// What it VERIFIED about the real target, in its own words.
    pub findings: String,
    /// A trade-off the agent got wrong or missed, when there is one.
    pub missed_tradeoff: Option<String>,
}

/// The agent's proposal, as the card will carry it.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct AgentSay {
    /// What the owner asked for, in his terms (computed — [`crate::goal`]).
    pub asked_for: Option<String>,
    /// What this action does toward it.
    pub contribution: String,
    /// THE CONSEQUENCE of going ahead, in plain terms. Required.
    ///
    /// The card that lost this said what it wanted and never what it cost. The owner's own version of the
    /// missing sentence He was told that in chat; it never reached the card.
    pub consequence: String,
}

impl AgentSay {
    /// Build an agent voice, REFUSING one with no consequence.
    ///
    /// Structural, not a prose rule: the card that lost this said what it
    /// wanted and never what it cost, and a content rule would have lost the
    /// same way. There is no path to a rendered card that skips it.
    pub fn new(
        asked_for: Option<String>,
        contribution: &str,
        consequence: &str,
    ) -> Result<Self, &'static str> {
        if contribution.trim().is_empty() {
            return Err("the agent voice must say what this step does toward the goal");
        }
        if consequence.trim().is_empty() {
            return Err(
                "the agent voice must say what going ahead COSTS — what is worse afterwards, \
                 and by how much",
            );
        }
        Ok(Self {
            asked_for,
            contribution: contribution.trim().to_string(),
            consequence: consequence.trim().to_string(),
        })
    }
}

/// A card, and — in the type — which KIND of card it is.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RenderedCard {
    /// The reviewer approved. Asks "is this what you want?".
    Approved(CardProse),
    /// Agent and reviewer did not converge, and the disagreement was about
    /// QUALITY, so it was reframed: this carries the best available (or least
    /// bad) approach with its limitations named, and asks "is that good
    /// enough?".
    ///
    /// This IS an approval request — he is genuinely being asked to accept a
    /// compromise, and a decision he cannot act on is not a decision. The
    /// property that matters is carried differently: the card STATES that
    /// agreement was not reached and what the unresolved objection is
    /// ([`RenderedCard::states_the_disagreement`]). Hiding the disagreement
    /// would be the real defect; the fix is to surface it WITH a workable
    /// option, not to withhold the option.
    Compromise(CardProse),
    /// The reviewer REFUSED — a blocked action, or a review that never properly
    /// happened. Never reframable, never an approval request: this one tells
    /// him and offers nothing to accept.
    Held(CardProse),
}

impl RenderedCard {
    /// The ONE place that answers "may this card carry an Approve?".
    ///
    /// `Held` is separately typed from both approving kinds precisely so a
    /// refusal cannot reach him dressed as something to accept.
    pub fn is_approval_request(&self) -> bool {
        matches!(self, RenderedCard::Approved(_) | RenderedCard::Compromise(_))
    }
    /// True when the card plainly says agreement was not reached. REQUIRED on a
    /// compromise: this is what stops "we agreed a compromise" reading as "the
    /// reviewer was happy".
    pub fn states_the_disagreement(&self) -> bool {
        let body = self.prose().work_context.to_lowercase();
        matches!(self, RenderedCard::Approved(_))
            || body.contains("did not agree")
            || body.contains("could not agree")
            || body.contains("agreement was not reached")
    }
    pub fn prose(&self) -> &CardProse {
        match self {
            RenderedCard::Approved(p) | RenderedCard::Compromise(p) | RenderedCard::Held(p) => p,
        }
    }
}

/// One agent↔reviewer exchange.
#[derive(Debug, Clone)]
pub struct ReviewRound {
    pub agent: AgentSay,
    pub reviewer: ReviewerSay,
    /// Set ONLY on the final round, after both parties were handed
    /// [`reframe_brief`]. `None` on every ordinary round.
    pub compromise: Option<Compromise>,
}

impl ReviewRound {
    /// An ordinary round: proposal, verdict, no reframe.
    pub fn new(agent: AgentSay, reviewer: ReviewerSay) -> Self {
        Self { agent, reviewer, compromise: None }
    }
}

/// THE COMPOSER. Deterministic: no model, no prompt, no grader.
///
/// Takes the rounds that actually happened and returns the card the owner sees,
/// or `None` when there is nothing to show him yet (the reviewer asked for
/// changes and the bound is not spent — the agent revises and it goes back).
pub fn render_card(headline: &str, rounds: &[ReviewRound]) -> Option<RenderedCard> {
    render_card_checked(headline, rounds).ok().flatten()
}

/// [`render_card`] with its refusals visible. `Err` when the material itself is
/// unshippable — an agent voice with no consequence, or either voice narrating
/// a defect that has already been fixed. Those are pipeline defects, not
/// content to tidy, so they surface rather than being rendered around.
pub fn render_card_checked(
    headline: &str,
    rounds: &[ReviewRound],
) -> Result<Option<RenderedCard>, String> {
    let Some(last) = rounds.last() else { return Ok(None) };
    if last.agent.consequence.trim().is_empty() {
        return Err("the agent voice carries no consequence: say what going ahead costs".into());
    }
    // THE COUNTED-NOUN RULE HAS TO RUN HERE OR IT DOES NOT RUN AT ALL.
    //
    // `unexplained_counted_noun_issue` was written, tested six ways, and called by nothing but its own
    // tests — the dead-in-prod ratchet caught it, which is exactly what that ratchet is for. A
    // card-quality rule that only tests exercise is not a rule; it is a description of one. The user's
    // bar is that a card lets him decide, and "the folder holds 37 background helper programs" does not,
    // because he has no idea what one is or why it matters to what he asked for.
    //
    // The goal anchors come from the headline, which IS the customer's request,
    // so a sentence that ties its number back to what he asked for passes.
    // Enforced beside `fixed_problem_issue` and failing the same way, because
    // both are the same class: material that cannot be tidied into a good card,
    // so it surfaces as a pipeline defect instead of being rendered around.
    let goal_anchors = crate::slots::anchor_words(headline);
    for text in [
        last.agent.contribution.as_str(),
        last.agent.consequence.as_str(),
        last.reviewer.findings.as_str(),
    ] {
        if let Some(hint) = fixed_problem_issue(text) {
            return Err(hint);
        }
        if let Some(hint) = unexplained_counted_noun_issue(text, &goal_anchors) {
            return Err(hint);
        }
    }
    // A stall that reached the bound WITHOUT a reframe having been run is a
    // pipeline defect, not a card: silently returning nothing there is exactly
    // the silent stall the bound exists to prevent.
    if (rounds.len() as u32) >= MAX_REVIEW_ROUNDS
        && last.reviewer.verdict.is_reframable()
        && last.compromise.is_none()
    {
        return Err(format!(
            "the round bound was reached with no compromise: both parties must be reframed \
             ({}) and produce the best available approach with its limits named",
            reframe_brief(last.reviewer.verdict.objection().unwrap_or("")).lines().next().unwrap_or("")
        ));
    }
    Ok(render_card_inner(headline, rounds))
}

fn render_card_inner(headline: &str, rounds: &[ReviewRound]) -> Option<RenderedCard> {
    let last = rounds.last()?;
    if last.reviewer.verdict.is_approved() {
        return Some(RenderedCard::Approved(CardProse {
            headline: headline.trim().to_string(),
            work_context: assemble_body(&CardSlots {
                agent_claim: agent_line(&last.agent),
                reviewer_view: reviewer_line(&last.reviewer),
                cost_of_refusing: String::new(),
            }),
            why_gated: String::new(),
            the_other_side: String::new(),
        }));
    }

    // ── A REFUSAL IS NEVER REFRAMED ─────────────────────────────────────────
    // A blocked action and an absent review are held whatever the round count.
    // Checked BEFORE the bound so no number of rounds can reach the compromise
    // branch with one — this is the anti-laundering line, and it is a match on
    // the VERDICT TYPE rather than on anything anybody wrote.
    if !last.reviewer.verdict.is_reframable() {
        let reason = last
            .reviewer
            .verdict
            .objection()
            .unwrap_or("the independent review refused it")
            .trim()
            .to_string();
        return Some(RenderedCard::Held(CardProse {
            headline: format!("Refused: {}", headline.trim()),
            work_context: assemble_body(&CardSlots {
                agent_claim: agent_line(&last.agent),
                reviewer_view: format!(
                    "The independent review REFUSED this outright: {reason} Nothing has been \
                     run. This is not something you are being asked to accept — it is telling \
                     you the step was refused."
                ),
                cost_of_refusing: String::new(),
            }),
            why_gated: String::new(),
            the_other_side: String::new(),
        }));
    }

    if (rounds.len() as u32) < MAX_REVIEW_ROUNDS {
        return None; // revise and go back; he is not disturbed
    }

    // ── THE BOUND: a DECISION, not a failure notice ─────────────────────────
    // Both parties were reframed (`reframe_brief`) and produced the best
    // available approach with its limits named. He is asked whether that is
    // good enough — with the unresolved objection on the card, so a compromise
    // can never read as the reviewer having been happy.
    let compromise = last.compromise.as_ref()?;
    let objection = last
        .reviewer
        .verdict
        .objection()
        .unwrap_or("")
        .trim()
        .to_string();
    let quality = if compromise.least_bad {
        "It is not a good option, it is the LEAST BAD one"
    } else {
        "It is the best available approach"
    };
    let limits = compromise
        .not_covered
        .iter()
        .map(|l| l.trim().trim_end_matches('.').to_string())
        .collect::<Vec<_>>()
        .join("; ");
    Some(RenderedCard::Compromise(CardProse {
        headline: format!("Good enough? {}", headline.trim()),
        work_context: assemble_body(&CardSlots {
            agent_claim: format!(
                "{} {quality}: {} What it does NOT cover: {limits}.",
                agent_line(&last.agent),
                compromise.proposal.trim()
            ),
            reviewer_view: format!(
                "We did not agree. After {MAX_REVIEW_ROUNDS} attempts the unresolved objection \
                 is: {objection} Nothing has been run. The question is whether the approach \
                 above, with those limits, is good enough for you."
            ),
            cost_of_refusing: String::new(),
        }),
        why_gated: String::new(),
        the_other_side: String::new(),
    }))
}

fn agent_line(a: &AgentSay) -> String {
    let mut out = String::new();
    match &a.asked_for {
        Some(g) => out.push_str(&format!("You asked for: \"{}\" ", g.trim())),
        None => out.push_str("What you asked this to achieve isn't clear from the session. "),
    }
    out.push_str(a.contribution.trim());
    if !out.ends_with('.') {
        out.push('.');
    }
    out.push(' ');
    out.push_str(a.consequence.trim());
    out.trim().to_string()
}

fn reviewer_line(r: &ReviewerSay) -> String {
    let mut out = r.findings.trim().to_string();
    if let Some(t) = r.missed_tradeoff.as_deref().map(str::trim).filter(|t| !t.is_empty()) {
        if !out.ends_with('.') {
            out.push('.');
        }
        out.push(' ');
        out.push_str(t);
    }
    out
}

// ── THE REVIEW MUST ACTUALLY COVER WHAT IT APPROVES ─────────────────────────

/// Re-exported from [`owlka_vocab`] so this module reads as the one place the
/// two-voice contract lives, while the DETECTOR sits in the shared leaf the
/// REVIEWER crate can also reach — the review is refused where the verdict is
/// decided, not merely where the card is written.
pub use owlka_vocab::coverage_disclaimer_issue;


/// Turn a claimed verdict plus the review's own words into the verdict the
/// pipeline will act on.
///
/// STRUCTURAL: an approval whose text disclaims coverage is DOWNGRADED to
/// `Failed` here, at the one place a verdict is decided, so no caller can
/// accept it. Nothing else is downgraded — this never weakens a refusal, and a
/// `ChangesRequested` or an existing `Failed` is returned unchanged.
pub fn classify_review(claimed: ReviewVerdict, findings: &str) -> ReviewVerdict {
    match claimed {
        ReviewVerdict::Approved => match coverage_disclaimer_issue(findings) {
            Some(reason) => ReviewVerdict::Failed { reason },
            None => ReviewVerdict::Approved,
        },
        other => other,
    }
}

// ── NEVER DESCRIBE A PROBLEM THAT HAS BEEN FIXED ────────────────────────────

/// Phrasings that narrate a defect the pipeline already corrected.
///
/// Owner: the card spent a paragraph on how an earlier version of the plan would have deleted the
/// wrong builds, and that this was now fixed. Noise. His rule: if it is fixed, do not mention it; if
/// it is fixed but unverified, verify it before it reaches him.
const FIXED_PROBLEM_PHRASES: &[&str] = &[
    "now fixed",
    "has been fixed",
    "have been fixed",
    "was fixed",
    "this is now corrected",
    "now corrected",
    "an earlier version",
    "the previous version of this plan",
    "originally i was going to",
    "originally this would have",
    "would have deleted the wrong",
    "i have since corrected",
    "no longer an issue",
    "that has been resolved",
];

/// `Some(hint)` when the card narrates a problem that no longer exists.
pub fn fixed_problem_issue(text: &str) -> Option<String> {
    let norm = text
        .to_lowercase()
        .replace(['’', '`'], "'")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");
    FIXED_PROBLEM_PHRASES.iter().find(|p| norm.contains(**p)).map(|p| {
        format!(
            "The card describes a problem that has already been fixed (\"{p}\"). A defect that \
             no longer exists is not a risk to the reader — cut it. If it is fixed but not \
             yet verified, verify it before the card is shown."
        )
    })
}

// ── A NOUN MUST BE EXPLAINED IN TERMS OF THE GOAL ───────────────────────────

/// Technical nouns a card may count but must never leave unexplained.
///
/// Owner — he has no way to know what those are or why they bear on freeing disk space. Name what a
/// thing is and why it matters to what he asked for.
const COUNTED_TECHNICAL_NOUNS: &[&str] = &[
    "launch agent",
    "launch daemon",
    "background helper",
    "background job",
    "helper program",
    "plist",
    "configuration",
    "config",
    "archive",
    "snapshot",
    "artefact",
    "artifact",
    "daemon",
    "binary",
    "symlink",
    "cache",
];

/// Clauses that carry an explanation of what a thing is or why it matters.
const EXPLANATORY_CONNECTIVES: &[&str] = &[
    // Deliberately NOT a bare "which": "10 of which exist nowhere else" is a
    // second COUNT, not an explanation, and that is the exact sentence the
    // owner could not read.
    "which are",
    "which is",
    "which keep",
    "which run",
    "which start",
    "which store",
    "these are",
    "that is the",
    "that means",
    "so that",
    "so you",
    "because",
    "they are",
    "they keep",
    "they run",
    "used to",
    "used by",
    "meaning ",
    "i.e.",
    "in other words",
];

/// `Some(hint)` when a sentence counts a technical noun and neither explains
/// what it is nor connects it to what the owner asked for.
///
/// `goal_anchors` are the distinctive words of the request
/// ([`crate::slots::anchor_words`]); a sentence that ties the noun back to the
/// goal has explained why it matters, which is the point.
pub fn unexplained_counted_noun_issue(text: &str, goal_anchors: &[String]) -> Option<String> {
    for sentence in sentences(text) {
        let sentence = sentence.as_str();
        let lower = sentence.to_lowercase();
        let has_number = sentence.chars().any(|c| c.is_ascii_digit());
        if !has_number {
            continue;
        }
        let Some(noun) = COUNTED_TECHNICAL_NOUNS.iter().find(|n| lower.contains(**n)) else {
            continue;
        };
        let explained = EXPLANATORY_CONNECTIVES.iter().any(|c| lower.contains(c))
            || goal_anchors.iter().any(|a| {
                lower
                    .split(|c: char| !c.is_alphanumeric())
                    .any(|w| w.starts_with(a.as_str()))
            });
        if !explained {
            return Some(format!(
                "The card counts \"{noun}\" without saying what one IS or why it bears on \
                 what the customer asked for. Name the thing in his terms and connect it to \
                 his goal, or leave the count out."
            ));
        }
    }
    None
}

/// Split into sentences WITHOUT breaking a decimal figure. "2.1GB" is one
/// number, and splitting it produced a fragment that read as an unexplained
/// count — the guard inventing the very defect it exists to catch.
fn sentences(text: &str) -> Vec<String> {
    let chars: Vec<char> = text.chars().collect();
    let mut out: Vec<String> = Vec::new();
    let mut cur = String::new();
    for (i, c) in chars.iter().enumerate() {
        let decimal_point = *c == '.'
            && i > 0
            && chars[i - 1].is_ascii_digit()
            && chars.get(i + 1).is_some_and(char::is_ascii_digit);
        if !decimal_point && matches!(c, '.' | ';' | '\n') {
            out.push(std::mem::take(&mut cur));
        } else {
            cur.push(*c);
        }
    }
    out.push(cur);
    out
}

