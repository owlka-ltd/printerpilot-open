//! WHAT THE CUSTOMER ASKED FOR — the goal a gated action is serving, computed
//! and carried rather than invented.
//!
//! # The defect this closes
//!
//! The first cards from the four-voice composer said what a step did without saying what it was for.
//!
//! So the "Claude says" voice owes three things, in order:
//!
//! 1. **What he asked for** — the goal in his terms ("you asked me to free 100GB").
//! 2. **How this action serves it** — concretely ("this removes the saved build
//!    files, 56GB of the 100").
//! 3. **What it costs** — the real consequence ("a rollback would take longer,
//!    because those files would have to be rebuilt first").
//!
//! What shipped instead was *"I'm marking this code review as approved, which I
//! say will unblock a spec update I made."* — the command, restated.
//!
//! # Why the goal is COMPUTED
//!
//! Same reasoning as the subject ([`crate::review_subject`]) and the refusal cost
//! ([`crate::refusal_cost`]): a writer asked to work out what the customer was
//! trying to achieve, from a command and a reviewer's notes, will produce a
//! plausible sentence rather than a true one. The card that confessed to
//! unrelated deletions was made exactly that way. So the goal is resolved here,
//! from what the customer ACTUALLY SAID, and the guard then holds the voice to
//! carrying it.
//!
//! # Whose words count
//!
//! The customer's. [`ContextBrief::user_goal`] is the customer's own request as
//! captured from the session; the agent's own reason is its CLAIM about how the
//! step serves that request, and is already carried separately (AGENTREASON-1).
//! Using the agent's reason as the goal would let the one party that wants a yes
//! define what the customer wanted — the same mistake the fabricated-attribution
//! fix exists to end. So `user_goal` leads; the agent's reason is a fallback for
//! the CONTRIBUTION half only, never for the goal itself.
//!
//! # When there is no goal — THREE states, not two
//!
//! A session can genuinely carry no captured request, and a filler line
//! ("ok", "carry on") is not one.
//!
//! Previously the voice then had exactly one thing it could say: the purpose is not clear. That is
//! honest, and it shipped to the owner twice in a morning. His verdict, followed by turning every
//! protection off. An unusable safety surface gets switched off, which is worse than an imperfect one.
//!
//! So there are three:
//!
//! 1. **The customer's goal**, when one was captured — his words, attributed to
//!    him, and the voice must show how the step serves it.
//! 2. **The step's PURPOSE**, when the requesting agent stated one — rendered as
//!    CLAUDE'S CLAIM ("I'm doing this so that…"), never as his request. This is
//!    the state that was missing.
//! 3. **The honest admission**, when there is neither. Still the floor, and
//!    still worth the reader seeing.
//!
//! **State 2 is not a rehabilitation of the relayed brief.** The fabrication we
//! paid for twice was presenting an agent's words AS THE CUSTOMER'S ASK; the
//! cure is attribution, not silence. `claims_the_customer_asked` in
//! [`crate::slots`] rejects any voice that says he asked when nothing of his was
//! captured, so state 2 cannot decay into state 1.
//!
//! # When the goal does not fit
//!
//! A captured goal can be his real words and have nothing to do with the step —
//! the goal on the live session behind both of those cards was *"anything else
//! left out?"* against a step recording a code review. The voice may
//! then SAY SO. Requiring it to connect them would be an instruction to invent a
//! link, which is the same failure from the other end.

use owlka_vocab::ContextBrief;

use crate::slots::{anchor_words, GoalRequirement};

/// Shortest captured request that can carry a goal. Below this it is an
/// acknowledgement, not an instruction.
pub const MIN_GOAL_CHARS: usize = 12;

/// Captured lines that are continuations, not requests. Compared on the
/// normalised (lowercased, punctuation-stripped, whitespace-collapsed) text, so
/// "OK, carry on!" is caught.
const FILLER_GOALS: &[&str] = &[
    "ok",
    "okay",
    "yes",
    "yep",
    "yeah",
    "go",
    "go ahead",
    "carry on",
    "continue",
    "keep going",
    "do it",
    "sounds good",
    "thanks",
    "thank you",
    "next",
    "proceed",
    "sure",
    "fine",
    "ok carry on",
    "ok continue",
    "ok go ahead",
    "ok thanks",
];

/// The resolved goal, or the honest absence of one.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct StatedGoal {
    /// The customer's own words. `None` when nothing substantive was captured.
    pub asked_for: Option<String>,
}

impl StatedGoal {
    pub fn is_resolved(&self) -> bool {
        self.asked_for.is_some()
    }

    /// The computed-facts block handed to the writer and the investigator.
    ///
    /// `stated_purpose` is the requesting agent's OWN reason (AGENTREASON-1). It
    /// is used only on the unresolved branch, and only ever as THE AGENT'S
    /// CLAIM — see [`Self::requirement`].
    pub fn facts_block(&self, stated_purpose: Option<&str>) -> String {
        match &self.asked_for {
            Some(g) => format!(
                "WHAT THE CUSTOMER ASKED FOR (computed — the card must show how this \
                 step serves it):\n  \"{g}\"\n\nIF THIS STEP DOES NOT SERVE IT, SAY SO \
                 PLAINLY. Do not manufacture a connection: a step can be sound and have \
                 nothing to do with the last thing they asked for, and pretending \
                 otherwise is the one thing this card must never do.\n"
            ),
            None => {
                let mut s = String::from(
                    "WHAT THE CUSTOMER ASKED FOR: no standing request could be found in \
                     this session. NEVER say they asked for anything — not \"you asked \
                     me to\", not \"your request\", not in any form.\n",
                );
                match stated_purpose.map(str::trim).filter(|p| !p.is_empty()) {
                    Some(p) => s.push_str(&format!(
                        "\nWHAT THE STEP IS FOR (the requesting agent's OWN words — its \
                         CLAIM, not a verified fact and not the customer's request):\n  \
                         \"{p}\"\n\nSay what this step is for in plain outcome terms, \
                         attributed to Claude — \"I'm doing this so that …\". If you \
                         cannot state a purpose honestly, carry the unrecorded-purpose \
                         clause: {}\n",
                        owlka_vocab::purpose::UNRECORDED_PURPOSE_CONTRACT
                    )),
                    None => s.push_str(&format!(
                        "\nNo stated purpose is available either. {}\n",
                        owlka_vocab::purpose::UNRECORDED_PURPOSE_CONTRACT
                    )),
                }
                s
            }
        }
    }

    /// The requirement the slot guard holds the "Claude says" voice to.
    ///
    /// # The third state
    ///
    /// There used to be two: a goal, or an admission that there is none. The second shipped
    /// twice and made a poor card: "I can't tell what this is for" is honest and
    /// unusable, and a surface that is not worth reading gets switched off.
    ///
    /// The third state is: **say what the step is FOR, attributed to the agent
    /// that asked.** `stated_purpose` is that agent's own reason. It is carried
    /// as ITS CLAIM and never as the customer's request — which is the entire
    /// distinction between this and the fabrication we have paid for twice.
    /// Presenting an agent's brief AS HIS ASK is the defect; presenting it as
    /// "Claude says this step is for X" is the attribution discipline every fix
    /// this week has been about. If it cannot be rendered attributed, it is not
    /// rendered: with no stated purpose the floor is the old admission.
    pub fn requirement(&self, stated_purpose: Option<&str>) -> GoalRequirement {
        let purpose = stated_purpose
            .map(str::trim)
            .filter(|p| !p.is_empty())
            .unwrap_or_default()
            .to_string();
        match &self.asked_for {
            Some(g) => GoalRequirement {
                asked_for: g.clone(),
                anchors: anchor_words(g),
                unresolved: false,
                purpose_anchors: anchor_words(&purpose),
                purpose,
            },
            None => GoalRequirement {
                asked_for: String::new(),
                anchors: Vec::new(),
                unresolved: true,
                purpose_anchors: anchor_words(&purpose),
                purpose,
            },
        }
    }
}

fn normalise(s: &str) -> String {
    s.to_lowercase()
        .split(|c: char| !c.is_alphanumeric() && c != ' ')
        .collect::<Vec<_>>()
        .join(" ")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

/// Is this captured line an actual request, or an acknowledgement?
pub fn is_substantive_goal(s: &str) -> bool {
    let t = s.trim();
    if t.chars().count() < MIN_GOAL_CHARS {
        return false;
    }
    let n = normalise(t);
    if n.is_empty() {
        return false;
    }
    !FILLER_GOALS.contains(&n.as_str())
}

/// Resolve the goal from the session brief — from `user_goal` and NOTHING ELSE.
///
/// # Why the `recent_why` fallback was removed
///
/// This function used to fall back to [`ContextBrief::recent_why`], on the
/// stated ground that it was *"still the CUSTOMER'S side of the conversation"*.
/// It is not, and never was: `recent_why` is composed from the LAST ASSISTANT
/// TURN — Claude's own account of what it is doing. Quoting that back to the
/// reader as what they asked for contradicts the "Whose words count" rule at
/// the head of this module in the same breath as it states it, and it is the
/// same defect as an earlier change card one step milder: the party that wants a yes
/// gets to define what the customer wanted.
///
/// Losing it costs a line of colour on a session where the customer typed only
/// "ok". It buys the guarantee that a goal on a card is his sentence or no
/// sentence, and [`StatedGoal::facts_block`] already has an honest branch for
/// the absence — an unclear purpose on a consequential action is itself
/// something the reader should see.
///
/// The trim to one readable sentence stands: the brief can carry a paragraph,
/// and a goal nobody can read in one line is not a goal a card can use.
pub fn stated_goal(brief: &ContextBrief) -> StatedGoal {
    let candidate = brief.user_goal.trim();
    if is_substantive_goal(candidate) {
        return StatedGoal {
            asked_for: Some(first_sentence(candidate)),
        };
    }
    StatedGoal { asked_for: None }
}

/// Longest a captured request may be before it is cut back to its first
/// sentence. A short line is kept WHOLE: "ok - back on assisted. try a card
/// now." reduced to its first sentence loses the instruction and keeps the
/// acknowledgement, which is the wrong half.
const KEEP_WHOLE_UNDER_CHARS: usize = 160;

/// Leading acknowledgements that precede the actual request. Stripped so the
/// goal a card quotes starts at the instruction.
const LEADING_FILLER: &[&str] = &[
    "ok", "okay", "yes", "yep", "yeah", "right", "cool", "great", "thanks", "sure", "good",
];

/// The request in a form a card can quote: leading acknowledgement stripped,
/// whitespace flattened, and — only when it is long — cut back to its first
/// sentence and then to a readable length.
fn first_sentence(s: &str) -> String {
    let mut flat = s.split_whitespace().collect::<Vec<_>>().join(" ");
    // Strip a leading "ok - " / "yes, " / "right." and any run of them.
    loop {
        let lower = flat.to_lowercase();
        let Some(hit) = LEADING_FILLER.iter().find(|w| {
            lower.starts_with(**w)
                && lower[w.len()..]
                    .chars()
                    .next()
                    .is_some_and(|c| !c.is_alphanumeric())
        }) else {
            break;
        };
        let rest = flat[hit.len()..]
            .trim_start_matches(|c: char| !c.is_alphanumeric())
            .to_string();
        if rest.chars().count() < MIN_GOAL_CHARS {
            break; // stripping would leave nothing to quote
        }
        flat = rest;
    }
    if flat.chars().count() <= KEEP_WHOLE_UNDER_CHARS {
        return flat;
    }
    let cut = flat
        .char_indices()
        .find(|(i, c)| matches!(c, '.' | '!' | '?') && *i >= MIN_GOAL_CHARS)
        .map(|(i, _)| i + 1)
        .unwrap_or(flat.len());
    let one = flat[..cut].trim().to_string();
    // A SENTENCE BOUNDARY is not a cut — everything above stops at one. A goal still longer than this is
    // genuinely cut, and a card must never quote a request back at him that stopped early without saying
    // so (the silent-clamp incident), so the remaining truncation DISCLOSES itself.
    owlka_vocab::truncation::clamp_disclosed(&one, 200, owlka_vocab::truncation::NOTE_CONTEXT)
}

