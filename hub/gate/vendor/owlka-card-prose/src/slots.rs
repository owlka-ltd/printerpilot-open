//! THE FOUR VOICES — a card is composed from named slots, not free prose.
//!
//! # Why this module exists
//!
//! Four cards reached the owner's phone. Every one failed, and in a different way:
//!
//! * `a real ask` spent more than half its body confessing to unrelated
//!   deletions the agent had made earlier in the session — a fact about the
//!   agent, not a risk to the reader. Its own verdict line then said the quiet
//!   part out loud: "The reviewer stopped this because it already deleted other
//!   files today without asking, **not because this specific file looks
//!   dangerous**."
//! * `a real ask` said it would "permanently delete the newest build
//!   archive, stored nowhere else" — true, alarming, and missing the one
//!   sentence that made it safe (a build archive is rebuildable), which the
//!   reviewer's own findings had carried and the composer dropped.
//! * `a real ask` and `a real ask` both carried "The independent reviewer
//!   looked at this and judged it safe to run" while their ask records carried
//!   `reviewers: []`.
//! * `a real ask` asked permission to read a pull request's status.
//!
//! The single root cause is that **the card writer is a stranger to the work.**
//! It did not know why, so it invented a reason from what it could see. And
//! because the card was ONE free-prose paragraph, an invented reason had
//! somewhere to live: the paragraph would accept anything the model wrote,
//! including an autobiography, and the pipeline had no way to notice that the
//! sentence which actually mattered was missing.
//!
//! # The design
//!
//! A card has FOUR VOICES, and each part comes from whoever is the honest
//! source of it. There is deliberately **no fifth voice**: in particular the
//! WRITER gets no opinion of its own. It is the one participant with no
//! independent access to anything, so any view it forms is assembled from the
//! other voices' text and then presented as more authoritative than they are.
//! That is exactly what produced the confession card. The writer is a
//! TRANSLATOR, not a participant.
//!
//! The order is deliberate:
//!
//! 1. **What will happen** — the headline. (Not a slot here; it is
//!    [`crate::prose::CardProse::headline`], unchanged.)
//! 2. **Claude says …** — the requesting agent's reason, in its own words,
//!    presented as ITS CLAIM and never as fact. It is the only party that knows
//!    intent, and it is motivated to get a yes. Both are true at once and the
//!    card must show both — which is why the attribution is a CODE-OWNED LABEL
//!    ([`LABEL_AGENT`]) rather than a rule the writer is asked to follow.
//!    Content rules lose; a label stamped by the composer cannot.
//! 3. **The reviewer …** — whether it is comfortable, AND ANY CONCERN THAT REMAINS. The second half
//!    did not exist before this module: the reviewer's view collapsed into a single sentence, and that
//!    sentence was sometimes fabricated.
//! 4. **Owlka checked …** — what is actually there, from an independent
//!    investigation with tools. LAST, deliberately: when Owlka's own check
//!    contradicts the agent's claim, the contradiction lands as the closing word
//!    instead of being buried. The disagreement between voices 2 and 4 is the
//!    single most valuable thing on the card.
//! 5. **If you say no …** — present ONLY when refusing actually costs
//!    something. "If you say no, nothing changes" is the default outcome, so
//!    printing it every time is noise, and worse, it trains the reader to skip
//!    that line on the rare card where refusing DOES cost something (declining a
//!    fix leaves a thing broken; declining "stop this runaway" lets it
//!    continue). Its presence must itself be information.
//!
//! # The refusal cost is COMPUTED, not judged (second pass)
//!
//! The first version of voice 5 enforced only [`no_cost_boilerplate`] — a
//! denylist of sentences that literally say "nothing changes" — and left the
//! decision itself to the writer's instructions. On the first card the composer
//! produced, the writer read "only when saying no actually costs something" as
//! "whenever refusing blocks something", and wrote *"If you refuse, the pending
//! update stays blocked until an actual review happens."* True, and the ordinary
//! case: almost every refusal blocks the thing that was asked for. The line
//! would have appeared on nearly every card, which is precisely the noise the
//! rule was written to remove.
//!
//! So the answer is now a COMPUTED property of the action
//! ([`crate::refusal_cost`]) carried on [`SlotEntitlement::refusal_cost`], in
//! exactly the same shape as the agent-reason and reviewer entitlements: the
//! code decides, the writer is told, and [`slot_defects`] judges by the same
//! answer the writer was given. Refusing costs something when it leaves the
//! machine BROKEN, WORSE, or STILL DOING HARM — not when it merely leaves
//! pending a thing the customer never asked for.
//!
//! # The card must name its SUBJECT (same card)
//!
//! That card also named the shape of its risk without ever naming what the risk
//! was about: "a spec update I made", and a folder called `project-docs-wave4`.
//! Where the pipeline can compute the subject it now does
//! ([`crate::review_subject`]) and hands it over as [`SubjectRequirement`], and
//! the guard holds the card either to naming it or to saying plainly what could
//! not be determined.
//!
//! # The labels are the wire
//!
//! [`assemble_body`] joins the present slots into the single `work_context`
//! paragraph field the whole delivery chain already carries, each prefixed with
//! its code-owned label. [`CardSlots::from_body`] parses them back out. Nothing
//! downstream changes — not `fields_from_content`, not the envelope, not the
//! desktop renderer, not the phone — and yet the composition is now inspectable,
//! per-voice, by a deterministic guard.
//!
//! That round trip is what makes [`slot_defects`] possible from a bare
//! `&CardProse`, which is all the writer loop's guard vector is handed.
//!
//! # A LABEL IS A BOUNDARY ONLY AT THE START OF A BLOCK (review fix)
//!
//! The round trip above is the whole design, and its first version had a hole
//! wide enough to walk a forged voice through — with no malice required. A
//! writer that has been TOLD "there is a section called **Owlka checked**" will
//! sooner or later use that phrase inside a sentence of its own. When the
//! parser matched a label anywhere in the body, that echo became a real section
//! boundary: the echoed text was parsed as Owlka's voice, first-occurrence-wins
//! made the ECHO authoritative if it came first, and the genuine finding was
//! demoted below it. Worse, [`slot_defects`] then saw label-free parsed slots
//! and passed the card, because by the time it looked, the label had stopped
//! being text and become structure.
//!
//! The fix is structural, in two halves that only work together:
//!
//! * [`assemble_body`] writes each voice as ONE line — every internal newline
//!   is collapsed — so a voice's own text can never begin a line.
//! * [`CardSlots::from_body`] treats a label as a boundary ONLY when it starts a
//!   line.
//!
//! Together those make an echoed label STAY INSIDE the voice that wrote it,
//! where [`slot_defects`]'s forgery arm has always been able to see it. That
//! converts the forgery check from a rule about a shape production never
//! produces into a rule about the shape production actually produces — and it
//! is why the guard fires with a convergent regenerate HINT (the writer is told
//! "don't write the labels yourself") rather than the draft being silently
//! discarded upstream in the parser.
//!
//! [`duplicate_label_issue`] is the belt-and-braces half, for a body that did
//! NOT come from [`assemble_body`]: any label appearing twice as a boundary is
//! rejected outright, because whichever copy loses the first-occurrence race is
//! a real voice being demoted.

use owlka_vocab::ReviewerAttribution;

use crate::prose::CardProse;
use crate::figures::FigureRequirement;
use crate::refusal_cost::CostKind;

// ── The code-owned labels ────────────────────────────────────────────────────
//
// These are the attribution. The writer supplies the CONTENT of a voice and
// never its framing, so it cannot present the agent's claim as established
// fact, and cannot quietly promote its own summary into the reviewer's mouth.
// Bold because the phone renders card body text as inline markdown and `**…**`
// is the one emphasis form the writer contract deliberately keeps (the
// MARKDOWN-EMPHASIS SAFETY clause scopes itself to underscores).

// THESE ARE RE-EXPORTS, NOT DEFINITIONS. They used to be defined here, which meant the card GRADER —
// which cannot depend on this crate, since this crate depends on IT — had to keep its own copy of the
// same list in its rubric prose. The copies drifted: the third voice was retired here and stayed in
// the grader's rubric, so a card was failed for omitting a section the composer refuses to let it
// write. The canonical list now lives in `owlka_vocab::voices`, the one crate both sides can reach,
// and both are BUILT from it.

/// Voice 1 — the requesting agent's own claim about why.
pub use owlka_vocab::voices::LABEL_AGENT;
/// Voice 2 — the independent reviewer's comfort and any remaining concern.
pub use owlka_vocab::voices::LABEL_REVIEWER;
/// Voice 3 — the cost of refusing, present only when refusing costs something.
pub use owlka_vocab::voices::LABEL_REFUSE;

/// RETIRED. Owlka's own separate check was a THIRD party covering for a reviewer that had
/// declined to look at what it was approving. The independent fact-finding did not disappear — it
/// moved INTO the reviewer, where it belonged. The constant survives so a body still carrying it is
/// REJECTED with an explanation rather than silently reparsed.
pub use owlka_vocab::voices::RETIRED_LABEL_OWLKA;

/// Every label, in the fixed render order. Used by the assembler, the parser,
/// and the forgery guard.
pub const ALL_LABELS: &[&str] = &[LABEL_AGENT, LABEL_REVIEWER, LABEL_REFUSE];

/// A VOICE, as the writer is asked for it and as the parser reads it back.
///
/// # Why the key and the label are one record
///
/// The third voice was retired (#567: *"a second voice covering for [the reviewer] is not a design"*).
/// The retirement was done in the parser, the assembler, the label list and the guards — and NOT in
/// the two AUTHORING PROMPTS, which went on ordering the writer to fill an `owlka_check` key and
/// telling it that key *"must ALWAYS be non-empty — it is the only section with independent evidence
/// behind it"*. The prompts also pointed the SUBJECT obligation at `owlka_check`, while the guard that
/// enforces it read `reviewer_view`.
///
/// So both card authors were told to put the most important content of the card into a key
/// `parse_card_prose_maybe_slotted` does not read, and it was silently discarded on every card. On a
/// step whose tool supplies no agent reason — every `Edit` and `Write`, because those tools have no
/// `description` field — the remaining body was the reviewer's residual concern and nothing else. That
/// is the card the owner was shown at 07:51: an objection to something the card never described.
///
/// The cure is that there is now exactly ONE list. The prompts are BUILT from
/// it and the parser READS from it, so a key the writer is asked for is a key
/// somebody reads, by construction rather than by inspection.
pub struct Slot {
    /// The writer JSON key.
    pub key: &'static str,
    /// The code-owned label this voice is rendered behind.
    pub label: &'static str,
    /// The one-line description of the key, for the prompt's JSON skeleton.
    pub blurb: &'static str,
}

/// THE VOICES, in render order. The single source for both authoring prompts
/// and the parser.
pub const SLOTS: &[Slot] = &[
    Slot {
        key: "agent_claim",
        label: LABEL_AGENT,
        blurb: "what Claude says it is doing and why, in its terms, first person",
    },
    Slot {
        key: "reviewer_view",
        label: LABEL_REVIEWER,
        blurb: "what the independent reviewer VERIFIED about the real target, its verdict, \
                and any concern it still has",
    },
    Slot {
        key: "cost_of_refusing",
        label: LABEL_REFUSE,
        blurb: "",
    },
];

/// Every writer JSON key that is NOT a voice but is legitimately part of the
/// slotted output contract. Named so the drift guard can tell a real key from a
/// forgotten one.
pub const NON_SLOT_WRITER_KEYS: &[&str] = &["headline"];

/// WHAT THE AGENT'S VOICE SAYS WHEN THE AGENT SAID NOTHING.
///
/// The agent slot used to be FORBIDDEN when no reason was supplied — correct
/// while a third voice carried the card's substance, and wrong the moment that
/// voice was retired. `Edit`, `Write` and every other tool without a
/// `description` field supply no reason at all, so those cards were left with
/// the reviewer's residual concern and nothing else.
///
/// The absence is itself decision-relevant: a consequential step that nobody
/// gave a reason for is worth knowing about. So it is STATED — in a sentence
/// the CODE owns, exactly as the labels are, because a writer asked to admit an
/// absence will eventually explain it instead.
pub const NO_AGENT_REASON_LINE: &str = "Claude gave no reason for this step.";

/// The per-voice word cap.
///
/// The two caps do DIFFERENT jobs and both are binding. This one stops any ONE
/// voice eating the card: without it the whole-card budget is a race, and the
/// voice that gets clipped is whichever came last — which by the ordering above
/// is Owlka's own check, the one voice with independent evidence behind it. The
/// whole-card cap (`crate::prose::CARD_WORD_BUDGET`) does its own job of
/// stopping a wall of text.
///
/// **The whole-card budget rose 120 → 200 (owner decision), and this cap did not move.** That rise is
/// not a loosening: three voices at 50 words assemble to ~156, which the old 120 rejected outright, so
/// a 120-word card and four voices could not both exist. 4 × 50 = 200 is the arithmetic.
pub const SLOT_WORD_CAP: usize = 50;

/// What the CODE says this card is entitled to carry, computed from the
/// pipeline's own records BEFORE the writer runs. The writer never decides
/// this; it is told.
#[derive(Debug, Clone, Default)]
pub struct SlotEntitlement {
    /// True iff the requesting agent supplied a reason. When true the agent's
    /// claim is REQUIRED (dropping the one piece of intent evidence the card
    /// has is the defect #563 was built to fix); when false it is FORBIDDEN
    /// (with no reason supplied, anything in that slot is invented).
    pub agent_claim: bool,
    /// The sealed licence to speak in the reviewer's name. `None` ⇒ the
    /// reviewer voice is FORBIDDEN, and no verdict line ships either.
    pub reviewer: Option<ReviewerAttribution>,
    /// WHAT REFUSING COSTS, computed from the action itself
    /// ([`crate::refusal_cost::refusal_cost_of`]) rather than judged by the
    /// writer in prose.
    ///
    /// `None` — the default and the overwhelming majority — means refusing
    /// leaves the machine exactly as it is, and the "If you say no" voice is
    /// FORBIDDEN. `Some(kind)` means refusing leaves something running or
    /// leaves something lost, and the voice is REQUIRED.
    ///
    /// Before this field the rule lived only in the writer's instructions, and
    /// the first card the composer produced read "only when it costs something"
    /// as "whenever refusing blocks something" — which is nearly every card, and
    /// is the noise the rule was written to remove.
    pub refusal_cost: Option<CostKind>,
    /// WHAT IS BEING DECIDED ABOUT, when the pipeline could compute it. `None`
    /// for the action classes where there is no subject to resolve beyond the
    /// command itself; `Some` puts the card under an obligation either to NAME
    /// the subject or to say what could not be determined.
    pub subject: Option<SubjectRequirement>,
    /// WHAT THE CUSTOMER ASKED FOR, and therefore what the "Claude says" voice
    /// must show this action contributing to. `None` on the callers that
    /// predate the goal contract; `Some` puts the voice under the three-part
    /// obligation (asked for → how this serves it → what it costs).
    pub goal: Option<GoalRequirement>,
    /// WHICH FIGURES THIS CARD MAY STATE PLAINLY. Empty for every action that
    /// touches a whole set (the total IS the proposal's figure); non-empty when
    /// the action takes a SUBSET, where quoting the enclosing total overstates
    /// what is being proposed.
    pub figures: FigureRequirement,
}

impl SlotEntitlement {
    /// Whether the reviewer voice is entitled on this card.
    pub fn has_reviewer(&self) -> bool {
        self.reviewer.is_some()
    }
    /// Whether the cost-of-refusing voice is entitled on this card.
    pub fn refusal_costs_something(&self) -> bool {
        self.refusal_cost.is_some()
    }
}

/// THE SUBJECT THE CARD MUST NAME — computed upstream (see
/// [`crate::review_subject`]) and enforced here.
///
/// The failure this exists for: a card that named the shape of a risk perfectly
/// and never named WHAT the risk was about. "A spec update I made" names
/// nothing; `project-docs-wave4` is a folder. Decision-sufficiency means the
/// reader can decide without knowing anything about the command, and a risk
/// about an unnamed thing fails that however well the risk is phrased.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct SubjectRequirement {
    /// The subject in words, for the regenerate hint — so a rejected writer is
    /// TOLD the answer rather than asked to find it again.
    pub subject: String,
    /// Distinctive word-stems from the subject, matched as word PREFIXES. The
    /// card must carry at least [`Self::min_anchors`] distinct ones.
    pub anchors: Vec<String>,
    /// Set when the subject could NOT be resolved: the plain-English gap the
    /// card must state instead. A path is never an acceptable substitute.
    pub unresolved: Option<String>,
}

impl SubjectRequirement {
    /// How many distinct anchors the card must carry.
    ///
    /// TWO, when the subject offers at least two — one is not evidence. The
    /// card the owner rejected carried exactly one ("record"), which is a word
    /// the action's own name supplies; two forces the writer to have said
    /// something about the change itself. When a terse subject offers fewer
    /// than two anchors, the requirement drops to what exists rather than
    /// becoming unsatisfiable — an unsatisfiable guard is the non-convergent
    /// loop this pipeline has already paid for twice.
    pub fn min_anchors(&self) -> usize {
        self.anchors.len().min(2)
    }
}

/// THE GOAL THE ACTION SERVES — computed upstream ([`crate::goal`]) and
/// enforced on the "Claude says" voice.
///
/// The shape a card needs: what was asked for, how this serves it, and what it costs.
///
/// Like the subject, the goal is a FACT the pipeline computes and hands over. A
/// writer asked to work out "what was the customer trying to achieve" from a
/// command will confabulate one, which is the failure this whole redesign exists
/// to end.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct GoalRequirement {
    /// The customer's own words for what they asked for, for the hint.
    pub asked_for: String,
    /// Distinctive word-stems of that goal; matched as word prefixes.
    pub anchors: Vec<String>,
    /// True when no standing goal could be established. The voice must then
    /// state the step's PURPOSE, attributed to the agent that asked (see
    /// `purpose`), or — with no purpose available — say plainly that it is not
    /// clear. It must NEVER say the customer asked for anything.
    pub unresolved: bool,
    /// THE REQUESTING AGENT'S OWN STATED REASON, in its own words. Empty when
    /// none was supplied.
    ///
    /// Carried as the agent's CLAIM and never as the customer's request. This
    /// is what makes the third state honest rather than a return of the
    /// fabrication: the old defect presented an agent's task brief AS HIS ASK;
    /// this presents it as "Claude says this is for X", which is checkable and
    /// attributed.
    pub purpose: String,
    /// Word-stems of `purpose`, matched as prefixes — what the voice must carry
    /// to count as having STATED the purpose rather than restated the command.
    pub purpose_anchors: Vec<String>,
}

impl GoalRequirement {
    /// How many distinct goal anchors the voice must carry. Same reasoning as
    /// [`SubjectRequirement::min_anchors`]: two where two exist, never an
    /// unsatisfiable bar.
    pub fn min_anchors(&self) -> usize {
        self.anchors.len().min(2)
    }

    /// The same bar for the agent's STATED PURPOSE, on the unresolved branch.
    pub fn min_purpose_anchors(&self) -> usize {
        self.purpose_anchors.len().min(2)
    }
}

/// Phrases that tell the reader THEY asked for this. Banned outright whenever no
/// standing request was captured — there is no honest reading of them then.
///
/// Compared on the normalised (lowercased, curly-quote-folded) voice, so
/// "You've asked me to…" is caught.
const FABRICATED_ASK_CLAIMS: &[&str] = &[
    "you asked",
    "you've asked",
    "you have asked",
    "you requested",
    "your request",
    "you wanted",
    "you want me to",
    "you told me to",
    "at your request",
    "as you asked",
    "you've told me",
    "per your",
];

/// Function words that EMBED the ask-phrase under a question or a negation,
/// turning "you asked" from something the voice ASSERTS into something it is
/// asking about or denying: "**what** you asked", "**nothing** you asked for",
/// "**no** request from you".
///
/// Deliberately all FUNCTION words. That is the whole difference between this
/// set and the one that failed: a content word ("could not", "didn't say")
/// appears in ordinary explanation and so cannot separate the two readings, but
/// an interrogative or a negative determiner immediately in front of the phrase
/// is a structural fact about the sentence. An ASSERTION never has one, because
/// an assertion puts the phrase at the head of its own clause with nothing in
/// front of it.
/// NEGATIVE DETERMINERS. These deny the request OUTRIGHT — "**nothing** you
/// asked for explains this" says there was no such request, and needs no
/// separate predicate to say the purpose is unknown. Self-sufficient.
const NEGATIVE_ASK_HEADS: &[&str] = &["no", "nothing", "none", "neither"];

/// INTERROGATIVES. These only OPEN a question, and a question can be embedded
/// under a confident matrix as easily as an unsure one — "**I know** what you
/// asked" and "**it is not clear** what you asked" are both embedded and differ
/// only in what governs the clause. So these require a governing
/// unclear-predicate; the negatives above do not.
const INTERROGATIVE_ASK_HEADS: &[&str] =
    &["what", "which", "why", "whether", "how", "if", "whatever"];

/// Words that end the clause an embedded question is governed BY. A predicate
/// past one of these belongs to a different clause and governs nothing here:
/// in "I know what you asked me to do, **but** the reason is not clear", the
/// "not clear" is about the reason, not about the asking.
///
/// Same move as the attribution fix — a reporting verb does not reach across a connective — applied to
/// the predicate instead of the verb.
const CLAUSE_CONNECTIVES: &[&str] = &[
    "but", "though", "although", "however", "yet", "whereas", "and", "so", "because", "since",
    "while", "then",
];

/// How the ask-phrase sits in its sentence.
#[derive(PartialEq)]
enum AskPosition {
    /// Heads its own clause with nothing in front of it — an ASSERTION.
    Asserted,
    /// Embedded under a negative determiner — denies the request by itself.
    UnderNegative,
    /// Embedded under an interrogative — needs a governing unclear-predicate.
    UnderInterrogative,
}

/// How many words back from the phrase an embedding head may sit. Two, so one
/// intervening adverb ("what exactly you asked") still reads as embedded, and no
/// further — an assertion has NOTHING in front of the phrase, so widening this
/// buys nothing and risks reaching into the previous clause.
const ASK_EMBEDDING_LOOKBACK_WORDS: usize = 2;

/// Does the voice ASSERT that the customer asked for this?
///
/// # THE PROXIMITY WINDOW WAS REPLACED BY STRUCTURE (independent review)
///
/// The first cut flagged any occurrence of "you asked", which rejected
/// *"what you asked this to achieve isn't clear from the session"* — the honest
/// admission this guard is supposed to ACCEPT. The second cut answered that with
/// PROXIMITY: a qualifier from [`UNCLEAR_PURPOSE_ADMISSIONS`] within 60 bytes
/// disarmed the claim. **An independent reviewer broke that in both directions
/// on ordinary card prose, and both failures are reproduced in this crate's own
/// tests.**
///
/// *It failed OPEN.* `UNCLEAR_PURPOSE_ADMISSIONS` holds general-purpose English
/// — "could not", "couldn't", "didn't say", "i don't know". Card prose EXPLAINS
/// why a step is happening, so those words are MORE likely near a claim, not
/// less. All four of these were accepted, each telling the reader he asked for
/// something when nothing of his was captured:
///
/// > *"You asked me to retry the upload because it couldn't reach the relay."*
/// > *"You asked me to rerun the build; the first attempt could not link."*
/// > *"You requested the release be cut, but didn't say which channel."*
/// > *"You told me to pick a runner. I don't know which is faster."*
///
/// *And it failed CLOSED.* The window only looked FORWARD, so an admission
/// written before the phrase (*"It is not clear what you asked for"*) was
/// rejected as a fabrication; and an honest admission past the 60th byte was
/// rejected for being too far away.
///
/// **The root cause is one set answering two questions.**
/// [`UNCLEAR_PURPOSE_ADMISSIONS`] was built for [`admits_unclear_purpose`],
/// which asks *"does the WHOLE voice say the purpose is unclear?"* — a question
/// over which "could not" is harmless. Reusing it to ask *"is THIS ask-claim
/// disclaimed?"* is what let ordinary English disarm a safety guard. **A longer
/// phrase list cannot fix a set that is answering the wrong question**, which is
/// why this rewrite adds no phrases to it.
///
/// # What is asked instead
///
/// The distinction is the phrase's POSITION, not its distance from anything:
///
/// * An ASSERTION heads its own clause — *"**You asked** me to retry the upload"* — with nothing in
///   front of it;
/// * An ADMISSION is EMBEDDED under an interrogative or a negative — *"**what** you asked this to
///   achieve"*, *"**nothing** you asked for"*.
///
/// So the verdict is [`ask_position`]'s, refined by independent review after the
/// first cut of it got the CONJUNCTION wrong (see
/// `the_claim_admission_grid_is_right_in_every_quadrant`):
///
/// * [`AskPosition::Asserted`] — a claim, whatever else the sentence says.
/// * [`AskPosition::UnderNegative`] — a **negative determiner denies the
///   request outright** and is self-sufficient. *"Nothing you asked for
///   explains this"* needs no separate unclear-predicate, and demanding one
///   rejected this module's own documented admission in natural wording.
/// * [`AskPosition::UnderInterrogative`] — a question is only an admission when
///   something **in its own clause** says the answer is unknown. *"I know what
///   you asked"* is embedded too, so embedding alone cannot decide; and the
///   predicate must GOVERN the clause, which is why the scope is
///   [`clause_around`] and not the sentence. In *"I know what you asked me to
///   do, but the reason is not clear"* the predicate is about the reason.
///
/// The head sits within [`ASK_EMBEDDING_LOOKBACK_WORDS`] words in front of the
/// phrase, inside its own sentence, so a head cannot be borrowed across a full
/// stop.
///
/// The general-English qualifier is now only ever consulted for a phrase that is
/// already embedded, and none of the four fabrications above is embedded, so it
/// is never reached for them. **Distance no longer exists in this function**,
/// which removes the arbitrary 60 and both of its failures together — and with
/// it the arbitrary BYTE offset that panicked on any multi-byte character
/// straddling it (em-dash, ellipsis, accented letter, emoji: reproduced, and now
/// pinned by a totality property rather than a fixture).
fn claims_the_customer_asked(text: &str) -> bool {
    let norm = text.to_lowercase().replace(['’', '`'], "'");
    for phrase in FABRICATED_ASK_CLAIMS {
        let mut from = 0usize;
        while let Some(hit) = norm[from..].find(phrase) {
            let at = from + hit;
            // `at` and `at + phrase.len()` are both char boundaries: every
            // FABRICATED_ASK_CLAIMS phrase is pure ASCII, so a match starts and
            // ends on one. Nothing else here indexes by a computed offset.
            let disclaimed = match ask_position(&norm[..at]) {
                // "nothing you asked for explains this" — denied outright.
                AskPosition::UnderNegative => true,
                // "what you asked" — a question, and a question is only an
                // admission when something in ITS OWN CLAUSE says the answer
                // is not known. "I know what you asked" is embedded too.
                AskPosition::UnderInterrogative => {
                    // THE SAME FAMILY as `admits_unclear_purpose`. Reading the
                    // local list alone meant an honest record-framed admission
                    // under an interrogative — "what you asked for, nothing in
                    // this session records" — was accused of INVENTING the
                    // customer's request. Measured: 3 of 3 such clauses rejected,
                    // including the house style this crate itself emits at
                    // `:2544`, `:2611` and `two_voice.rs:499`.
                    let c = clause_around(&norm, at, at + phrase.len());
                    purpose_admission_phrases().any(|q| c.contains(q))
                }
                AskPosition::Asserted => false,
            };
            if !disclaimed {
                return true;
            }
            from = at + phrase.len();
        }
    }
    false
}

/// How the ask-phrase sits, judged from `before` — everything in front of it.
///
/// Sentence-bounded so a head cannot be borrowed from the previous sentence: in
/// *"I don't know why. You asked me to ship it."* the "why" belongs to the
/// sentence before and must not disarm anything.
///
/// # THE NEGATIVE BRANCH ASKS FOR SCOPE, NOT NEARNESS (regression)
///
/// Making a negative determiner self-sufficient was right and the way it was
/// DETECTED was wrong: `ask_position` judged by word DISTANCE, and the word
/// splitter discards punctuation, so a negative that merely sat NEAR the phrase
/// was read as one that SCOPED it. Three assertions were accepted:
///
/// > *"**No,** you asked me to ship it, and I couldn't reach the relay."*
/// > *"**No —** you asked me to record the review, so I am."*
/// > *"There is **no doubt** you asked me to run this; the purpose isn't clear."*
///
/// The first two open with a discourse marker; the third's negative determines
/// *doubt*, a different noun. **None of them denies the request**, and all three
/// tell the reader he asked for something when nothing of his was captured.
///
/// **It was a REGRESSION, which is the part worth keeping.** The third was
/// REJECTED before the negative branch existed: the second condition caught it,
/// and making negatives self-sufficient removed the thing that was catching it.
/// Fixing a false positive opened a false negative — the second time on this
/// change that closing one direction opened the other, and the reason both
/// directions are now asserted together in every grid test.
///
/// In a genuine denial the negative determines the very noun the ask-clause
/// modifies, and is therefore ADJACENT to it: "nothing you asked for". So the
/// negative branch requires the negative to be the LAST word with nothing but
/// whitespace before the phrase. Interrogatives keep the two-word lookback,
/// because "what exactly you asked" is ordinary and its branch still demands a
/// governing predicate.
///
/// **KNOWN AND DELIBERATELY UNFIXED**, so nobody rediscovers them as new:
/// *"None of what you asked for covers this"* and *"Neither of the things you
/// asked for relates to this"* are rejected, because the adjacent word is
/// "what"/"things" rather than the negative. Those are false POSITIVES — they
/// send a card back for a rewrite. They never put an invented ask in front of
/// the reader, which is the only direction that reaches him.
fn ask_position(before: &str) -> AskPosition {
    let cut = before.rfind(|c: char| matches!(c, '.' | ';' | '!' | '?' | '\n')).map_or(0, |i| i + 1);
    let sentence = &before[cut..];
    let words = word_spans(sentence);

    // A NEGATIVE MUST DETERMINE THE ASK-CLAUSE: last word, and nothing but
    // whitespace between it and the phrase. A comma, a dash or another noun
    // means it is scoping something else.
    if let Some((at, w)) = words.last() {
        if NEGATIVE_ASK_HEADS.contains(w)
            && sentence[at + w.len()..].chars().all(char::is_whitespace)
        {
            return AskPosition::UnderNegative;
        }
    }
    // An interrogative tolerates one intervening adverb, because its branch
    // still requires a governing unclear-predicate before it disarms anything.
    if words
        .iter()
        .rev()
        .take(ASK_EMBEDDING_LOOKBACK_WORDS)
        .any(|(_, w)| INTERROGATIVE_ASK_HEADS.contains(w))
    {
        return AskPosition::UnderInterrogative;
    }
    AskPosition::Asserted
}

/// The CLAUSE containing the byte range `start..end` — bounded by sentence
/// terminators AND by [`CLAUSE_CONNECTIVES`], so a predicate belonging to a
/// coordinated clause cannot be read as governing this one.
///
/// Char-safe: boundaries are found by iterating characters and words, never by
/// a computed offset.
fn clause_around(norm: &str, start: usize, end: usize) -> &str {
    let is_end = |c: char| matches!(c, '.' | ';' | '!' | '?' | '\n' | ',');
    // Left edge: the nearest terminator, or the nearest connective WORD.
    let mut from = norm[..start]
        .char_indices()
        .rev()
        .find(|(_, c)| matches!(c, '.' | ';' | '!' | '?' | '\n'))
        .map_or(0, |(i, c)| i + c.len_utf8());
    for (i, w) in word_spans(&norm[from..start]) {
        if CLAUSE_CONNECTIVES.contains(&w) {
            from += i + w.len();
        }
    }
    // Right edge: the nearest terminator, or the first connective word after.
    let mut to = norm[end..]
        .char_indices()
        .find(|(_, c)| is_end(*c) && *c != ',')
        .map_or(norm.len(), |(i, _)| end + i);
    if let Some((i, _)) = word_spans(&norm[end..to]).into_iter().find(|(_, w)| CLAUSE_CONNECTIVES.contains(w)) {
        to = end + i;
    }
    &norm[from.min(start)..to.max(end)]
}

/// `(byte offset, word)` for every alphanumeric word in `s`. Offsets are real
/// char boundaries because they come from `char_indices`.
fn word_spans(s: &str) -> Vec<(usize, &str)> {
    let mut out = Vec::new();
    let mut start: Option<usize> = None;
    for (i, c) in s.char_indices() {
        let is_word = c.is_alphanumeric() || c == '\'';
        match (start, is_word) {
            (None, true) => start = Some(i),
            (Some(b), false) => {
                out.push((b, &s[b..i]));
                start = None;
            }
            _ => {}
        }
    }
    if let Some(b) = start {
        out.push((b, &s[b..]));
    }
    out
}


/// Phrases that negate the step against the customer's request — the card saying what it is NOT doing,
/// or that the step is separate/unrelated to what they asked. BANNED OUTRIGHT (a card says what
/// the step does, not what it does not do; the live card that prompted the ruling read "It does
/// not serve leaving the assisted-approval mode as default — that is a separate, unrelated task").
/// This was formerly an ADMISSION family the goal arm ACCEPTED as a valid way to satisfy the goal
/// requirement; it is now a defect wherever it appears in the voice. The list therefore also carries
/// the "separate/unrelated task" and "does not serve" phrasings the old list missed.
const GOAL_MISMATCH_ADMISSIONS: &[&str] = &[
    "not part of what you asked",
    "isn't part of what you asked",
    "is not part of what you asked",
    "not what you asked",
    "nothing to do with what you asked",
    "unrelated to what you asked",
    "not related to what you asked",
    "does not relate to what you asked",
    "doesn't relate to what you asked",
    "separate from what you asked",
    "not connected to what you asked",
    // The ruling's own phrasings, and the family around them.
    "separate, unrelated task",
    "separate and unrelated task",
    "a separate, unrelated",
    "a separate task",
    "an unrelated task",
    "unrelated task",
    "separate task",
    "does not serve",
    "doesn't serve",
    "is not related to",
    "isn't related to",
    "does not relate to",
    "doesn't relate to",
];

/// Does the voice negate the step against the captured request — say what it is NOT doing, or that it
/// is a separate/unrelated task? Banned anywhere in the voice, not just at the opening (example put
/// the negation mid-paragraph).
fn admits_goal_does_not_fit(text: &str) -> bool {
    let norm = text.to_lowercase().replace(['’', '`'], "'");
    GOAL_MISMATCH_ADMISSIONS.iter().any(|p| norm.contains(p))
}

/// The regenerate hint when a card's free-prose body NEGATES against the request anywhere in it — says
/// what the step is NOT, or calls it separate/unrelated to what the customer asked. `Some(hint)` to
/// reject, `None` when clean. Public so the DECISION-card path (`owlka-approval-decision-card-writer`)
/// applies the same ban its permission-card sibling does; both cards must say what they ARE doing,
/// never what they aren't.
pub fn negation_issue(body: &str) -> Option<String> {
    if admits_goal_does_not_fit(body) {
        Some(
            "The card says what this step is NOT, or calls it separate or unrelated to what the \
             customer asked. That is banned outright — say what the step IS working towards and \
             what it accomplishes on its own terms, never what it is not."
                .to_string(),
        )
    } else {
        None
    }
}

/// Phrases that count as the card saying, honestly, that the purpose is not
/// established. As generous as the unresolved-subject family, and for the same
/// reason: the hint tells the writer exactly what to say.
const UNCLEAR_PURPOSE_ADMISSIONS: &[&str] = &[
    "isn't clear",
    "is not clear",
    "unclear",
    "not clear",
    "didn't say",
    "did not say",
    "no stated",
    "hasn't said",
    "has not said",
    "could not",
    "couldn't",
    "i don't know",
    "i do not know",
];

/// Does the voice honestly say the purpose is not established?
///
/// TWO FAMILIES, AND THE SECOND IS NOT OPTIONAL. The local list is the "not clear"/"could not" family
/// this guard has always accepted. The second is [`owlka_vocab::purpose::RECORD_FRAMED_ADMISSIONS`] —
/// the record-framed shape the contract TEACHES and the judges are told to accept.
///
/// Without the second family the fix that introduced the contract INVERTED the
/// deadlock rather than breaking it: the contract bans "I couldn't find" and
/// mandates "nothing in this session records what this was for", while this
/// predicate accepted only the former and rejected the latter — so a writer
/// copying the contract's own exemplar verbatim was handed the rejection hint
/// straight back. Caught by an independent review before merge; pinned by
/// `the_contracts_own_exemplar_satisfies_the_guard_that_demands_it`.
/// THE ONE acceptance family, so the two consumers cannot diverge.
///
/// A previous commit claimed both consumers were chained and only changed this
/// one; the fabricated-ask check at [`claims_the_customer_asked`] went on reading
/// the local list alone. Exposing the family as a single iterator makes "both
/// read the same thing" a property of the code rather than of a commit message.
pub(crate) fn purpose_admission_phrases() -> impl Iterator<Item = &'static &'static str> {
    UNCLEAR_PURPOSE_ADMISSIONS
        .iter()
        .chain(owlka_vocab::purpose::RECORD_FRAMED_ADMISSIONS.iter())
}

fn admits_unclear_purpose(text: &str) -> bool {
    let norm = text.to_lowercase().replace(['’', '`'], "'");
    purpose_admission_phrases().any(|p| norm.contains(p))
}

/// The distinctive word-stems of a phrase — the shared basis for every "did the
/// card actually carry this?" check.
///
/// Matched later as word PREFIXES, so "record" satisfies "recording" and a
/// writer may paraphrase freely. Deliberately tolerant: the guard's job is to
/// catch a card that carried NOTHING, not to police wording. A quote-the-source
/// rule would be the non-convergence trap this pipeline has already paid for
/// twice.
pub fn anchor_words(text: &str) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    for w in text.split(|c: char| !c.is_alphanumeric()) {
        let w = w.trim_matches(|c: char| !c.is_alphanumeric()).to_lowercase();
        if w.len() >= 4 && !ANCHOR_STOPWORDS.contains(&w.as_str()) && !out.contains(&w) {
            out.push(w);
        }
    }
    out
}

/// Words too common to prove a card carried anything.
pub(crate) const ANCHOR_STOPWORDS: &[&str] = &[
    "that", "this", "with", "from", "into", "when", "what", "were", "have", "then", "than",
    "they", "them", "will", "your", "yours", "been", "does", "just", "only", "also", "over",
    "under", "about", "which", "there", "here", "make", "made", "more", "most", "some", "such",
    "very", "onto", "upon", "main", "master", "head", "file", "files", "code", "docs", "test",
    "tests", "want", "need", "please", "thanks", "like", "would", "could", "should", "work",
    "working", "again", "still", "next", "back", "them", "sure", "okay",
];

/// Phrases that count as the card saying, honestly, that it could not work out
/// what is being decided about. Generous on purpose: the hint tells the writer
/// exactly what to say, and any plain admission satisfies it.
const UNRESOLVED_ADMISSIONS: &[&str] = &[
    "could not",
    "couldn't",
    "cannot tell",
    "can't tell",
    "cannot work out",
    "can't work out",
    "unable to",
    "no way to tell",
    "i don't know",
    "i do not know",
    "not able to",
    "could not be determined",
];

/// Distinct anchors present in `text`, matched as word prefixes so a paraphrase
/// ("recording", "voices" for "voice") still counts. Pure.
fn anchors_present(text: &str, anchors: &[String]) -> usize {
    let words: Vec<String> = text
        .to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .map(str::to_string)
        .collect();
    anchors
        .iter()
        .filter(|a| words.iter().any(|w| w.starts_with(a.as_str())))
        .count()
}

/// True when the text plainly admits it could not determine something.
fn admits_it_could_not_tell(text: &str) -> bool {
    let norm = text.to_lowercase().replace(['’', '`'], "'");
    UNRESOLVED_ADMISSIONS.iter().any(|p| norm.contains(p))
}

/// The composed voices. Empty string = the voice is absent.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct CardSlots {
    /// Voice 2 — the agent's claim, in its own words.
    pub agent_claim: String,
    /// Voice 2 — the reviewer's VERDICT, having actually investigated the
    /// target, plus any trade-off the agent got wrong or missed.
    pub reviewer_view: String,
    /// Voice 3 — what refusing costs. Absent unless refusing costs something.
    pub cost_of_refusing: String,
}

impl CardSlots {
    /// True when nothing was filled at all — the shape a writer produces when it
    /// ignored the slot contract entirely (or when an old free-prose draft is
    /// handed to the parser). Treated as a REQUIRED-SLOT defect, never silently
    /// accepted.
    pub fn is_empty(&self) -> bool {
        self.agent_claim.trim().is_empty()
            && self.reviewer_view.trim().is_empty()
            && self.cost_of_refusing.trim().is_empty()
    }

    /// Recover the slots from an assembled body. The inverse of
    /// [`assemble_body`] for any body that assembler produced.
    ///
    /// A body with no labels at all yields all-empty slots, which
    /// [`slot_defects`] then rejects for the missing REQUIRED voice — so a
    /// writer that ignored the contract is caught by the same guard as one that
    /// merely left a voice blank, and gets the same convergent hint.
    ///
    /// A label is a boundary ONLY where it starts a line (see the module
    /// comment). [`assemble_body`] puts every label there and nothing else, so
    /// this is the exact inverse for anything that assembler produced — and a
    /// writer that echoes a label inside its own sentence does NOT get a
    /// section out of it. The echo stays in the voice that wrote it, where the
    /// forgery arm of [`slot_defects`] sees it.
    pub fn from_body(body: &str) -> Self {
        let mut out = Self::default();
        let marks = label_boundaries(body);
        for (i, (at, label)) in marks.iter().enumerate() {
            let start = at + label.len();
            let end = marks.get(i + 1).map(|(next, _)| *next).unwrap_or(body.len());
            let text = body[start..end].trim().to_string();
            // A repeated label keeps the FIRST occurrence: the forgery guard
            // rejects duplicates anyway, and taking the first means a forged
            // second copy cannot overwrite the real voice before the guard runs.
            let slot = match *label {
                LABEL_AGENT => &mut out.agent_claim,
                LABEL_REVIEWER => &mut out.reviewer_view,
                _ => &mut out.cost_of_refusing,
            };
            if slot.is_empty() {
                *slot = text;
            }
        }
        out
    }
}

/// Every label occurrence that is a real section BOUNDARY — i.e. one that
/// starts a line — with its byte offset, in document order.
///
/// Line-start is the whole rule. It is what stops a voice's own prose from
/// opening a section (see the module comment), and it is the same rule
/// [`assemble_body`] writes to, so the two remain exact inverses.
fn label_boundaries(body: &str) -> Vec<(usize, &'static str)> {
    let mut marks: Vec<(usize, &'static str)> = Vec::new();
    for label in ALL_LABELS {
        let mut from = 0usize;
        while let Some(rel) = body[from..].find(label) {
            let at = from + rel;
            // Line-initial iff nothing but horizontal whitespace precedes it on
            // its line. `body[..at]` is a char boundary because `find` returned
            // it.
            let line_start = body[..at]
                .rsplit_once('\n')
                .map(|(_, tail)| tail)
                .unwrap_or(&body[..at]);
            if line_start.chars().all(|c| c == ' ' || c == '\t' || c == '\r') {
                marks.push((at, label));
            }
            from = at + label.len();
        }
    }
    marks.sort_by_key(|(at, _)| *at);
    marks
}

/// Join the present voices into the single body paragraph the delivery chain
/// carries, in the fixed order: agent claim, reviewer, Owlka's check, cost of
/// refusing. Absent voices cost nothing — no label, no blank line.
///
/// Owlka's check is LAST of the three evidence voices by design, so a
/// contradiction with the agent's claim closes the card.
///
/// **Each voice is written as ONE line.** Its internal whitespace runs — line
/// breaks included — collapse to single spaces, so a voice's own text can never
/// begin a line and therefore can never open a section. That is one of the two
/// halves of the anti-forgery structure (the other is [`CardSlots::from_body`]
/// matching a label only at a line start); it is enforced HERE, at the one
/// composer, so it holds for every caller and not merely for the thin writer,
/// whose parser happens to collapse whitespace on the way in.
pub fn assemble_body(slots: &CardSlots) -> String {
    let one_line = |s: &str| s.split_whitespace().collect::<Vec<_>>().join(" ");
    let parts: [(&str, String); 3] = [
        (LABEL_AGENT, one_line(&slots.agent_claim)),
        (LABEL_REVIEWER, one_line(&slots.reviewer_view)),
        (LABEL_REFUSE, one_line(&slots.cost_of_refusing)),
    ];
    let mut out = String::new();
    for (label, text) in parts {
        if text.is_empty() {
            continue;
        }
        if !out.is_empty() {
            out.push_str("\n\n");
        }
        out.push_str(label);
        out.push(' ');
        out.push_str(&text);
    }
    out
}

/// BELT AND BRACES: a body in which any label opens TWO sections.
///
/// [`assemble_body`] cannot produce this — it writes each label at most once —
/// so reaching it means the body came from somewhere else, and one of the two
/// copies is a real voice about to lose the first-occurrence race in
/// [`CardSlots::from_body`]. There is no benign reading of that, so it is
/// rejected before any slot is judged, and the hint names the duplicated voice.
///
/// Pure + testable, and deliberately independent of how the body was built.
pub fn duplicate_label_issue(body: &str) -> Option<String> {
    let marks = label_boundaries(body);
    let mut dupes: Vec<&str> = Vec::new();
    for label in ALL_LABELS {
        if marks.iter().filter(|(_, l)| l == label).count() > 1 && !dupes.contains(label) {
            dupes.push(label);
        }
    }
    if dupes.is_empty() {
        return None;
    }
    Some(format!(
        "The card opens the {} section more than once, so one of them would be \
         dropped and the reader would see the wrong one. Each section appears \
         exactly once, and its label is added for you — never write a label \
         yourself.",
        dupes.join(" and the ")
    ))
}

/// True when this body was composed from named voices rather than written as
/// one free paragraph. Used by the word-budget hint so a slotted draft is never
/// told to "rewrite as ONE flowing paragraph" — an instruction from the
/// pre-slots design that a slotted writer cannot obey and be graded well.
pub fn body_is_slotted(body: &str) -> bool {
    !label_boundaries(body).is_empty()
}

/// Sentences that say refusing costs nothing. The cost-of-refusing voice may
/// carry a REAL cost or be absent; it may never carry the default outcome,
/// because a line that appears on every card carries no information and teaches
/// the reader to skip the line on the one card where it matters.
///
/// Matched on a normalised (lowercased, whitespace-collapsed) slot.
const NO_COST_PHRASES: &[&str] = &[
    "nothing changes",
    "nothing will change",
    "nothing happens",
    "nothing will happen",
    "no consequence",
    "nothing is lost",
    "nothing gets lost",
    "nothing breaks",
    "nothing will break",
    "there is no cost",
    "there's no cost",
    "costs you nothing",
    "costs nothing",
    "no downside",
    "declining is safe",
    "it is safe to decline",
    "it's safe to decline",
    "safe to say no",
    "you can safely decline",
    "the step simply does not run",
    "the step just does not run",
    "the command simply does not run",
];

/// True when the cost-of-refusing text is really the default no-cost outcome
/// dressed up as information. Pure + testable.
pub fn no_cost_boilerplate(text: &str) -> bool {
    let norm = text
        .to_lowercase()
        .replace(['’', '`'], "'")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");
    NO_COST_PHRASES.iter().any(|p| norm.contains(p))
}

/// Every voice's text, for the checks that read the card as a whole.
fn assembled_text(slots: &CardSlots) -> String {
    [
        slots.agent_claim.as_str(),
        slots.reviewer_view.as_str(),
        slots.cost_of_refusing.as_str(),
    ]
    .join(" ")
}


/// THE SLOT GUARD. `Some(hint)` when this draft's composition violates the
/// four-voice contract; `None` when it is well-formed.
///
/// It is wired into the permission writer loop's deterministic guard vector,
/// which means a defect here behaves exactly like a grader FAIL: the draft is
/// REJECTED, the loop regenerates with the returned hint carried convergently
/// alongside every earlier objection, and on exhaustion the honest
/// ASSESSMENT-FAILED card ships. **A card whose required slots are empty fails
/// to build rather than shipping.** That converts "the card didn't say why"
/// from a quality problem into a test failure.
///
/// It also sits UPSTREAM of the grader-outage fail-open: the loop only reaches
/// `GradeOutcome::Unavailable` when the deterministic vector is clean, so a
/// slot-defective card cannot ride the "ship the writer's draft, the judge is
/// down" path either.
///
/// Every arm returns a hint that names the specific voice and what to do, so a
/// single regeneration can fix several at once.
pub fn slot_defects(slots: &CardSlots, entitlement: &SlotEntitlement) -> Option<String> {
    let mut issues: Vec<String> = Vec::new();

    // ── Forgery: a voice may not contain another voice's label ──────────────
    // The labels are the attribution AND the serialisation. A slot carrying a
    // label would both fake a voice and corrupt the round trip, so it is
    // rejected before anything else is judged.
    for (name, text) in [
        ("Claude says", slots.agent_claim.as_str()),
        ("The reviewer", slots.reviewer_view.as_str()),
        ("If you say no", slots.cost_of_refusing.as_str()),
    ] {
        if ALL_LABELS.iter().any(|l| text.contains(l)) {
            issues.push(format!(
                "The '{name}' section contains one of the card's own section \
                 labels. Write only that section's own words; the labels are \
                 added for you."
            ));
        }
    }

    // ── The retired third voice ─────────────────────────────────────────────
    // A body still carrying "Owlka checked" is a card built to the superseded
    // three-party design, where a separate Owlka voice did the fact-finding a
    // reviewer had declined to do. That voice is gone; its work is the
    // reviewer's.
    if slots
        .agent_claim
        .contains(RETIRED_LABEL_OWLKA.trim_matches('*').trim_end_matches(':'))
        || slots
            .reviewer_view
            .contains(RETIRED_LABEL_OWLKA.trim_matches('*').trim_end_matches(':'))
    {
        issues.push(
            "This card is written to the retired three-voice design. There is no \
             separate Owlka voice: the independent check is the REVIEWER'S work \
             and belongs in its section."
                .to_string(),
        );
    }

    // ── Voice 2: the agent's claim, required iff a reason was supplied ──────
    //
    // The code-owned admission is NOT a claim. It occupies the slot so the card
    // is never wordless about intent, and it must never satisfy an obligation
    // that only a real claim can meet (the goal three-parter below) nor stand
    // in for a reason the agent actually gave.
    let is_admission = slots.agent_claim.trim() == NO_AGENT_REASON_LINE;
    let has_claim = !slots.agent_claim.trim().is_empty() && !is_admission;
    if entitlement.agent_claim && !has_claim {
        issues.push(
            "Claude gave its own reason for this step and the card drops it. \
             Put Claude's reason in the 'Claude says' section, in Claude's \
             terms, as its claim."
                .to_string(),
        );
    }
    // NO REASON GIVEN IS SAID, NOT LEFT BLANK. The slot is still not the writer's to fill — it must carry
    // the code-owned sentence and nothing else, so an absence can be stated without being explained away.
    if !entitlement.agent_claim && slots.agent_claim.trim() != NO_AGENT_REASON_LINE {
        issues.push(format!(
            "Claude gave no reason for this step. The 'Claude says' section must \
             read EXACTLY \"{NO_AGENT_REASON_LINE}\" and nothing else — anything \
             more is words put in Claude's mouth, and anything less leaves the \
             reader with no idea why this is being asked."
        ));
    }

    // ── A CARD THAT NEVER SAYS WHAT IT IS ABOUT ─────────────────────────────
    //
    // THE 07:51 CARD. Headline, then one line: **The reviewer:** "…worth confirming those aren't typed in
    // directly". An objection to something the card never described. Nothing above rejected it — the
    // agent voice was correctly absent, the refusal voice was correctly absent, and the reviewer voice
    // was correctly present — so the composition was legal and useless.
    //
    // This is the invariant the arms above cannot express between them: a
    // permission card body may never consist of a caveat alone. It is checked
    // on the ASSEMBLED shape rather than on any one voice, because the defect
    // is a property of the whole.
    if !slots.reviewer_view.trim().is_empty()
        && slots.agent_claim.trim().is_empty()
        && slots.cost_of_refusing.trim().is_empty()
    {
        issues.push(
            "The whole card is the reviewer's concern about a step the card \
             never describes. Say what this step does and why it is being asked \
             for in the 'Claude says' section — a reader cannot judge an \
             objection to something they have not been told about."
                .to_string(),
        );
    }

    // ── Voice 2, second half: the GOAL, not the mechanics ───────────────────
    //
    // A card must say which feature or outcome the work serves and how this action contributes to it. Restating the command does
    // neither. Only checked when the voice exists at all, so this never contradicts
    // the forbidden-voice rule above.
    if has_claim {
        if let Some(goal) = &entitlement.goal {
            // NEVER CLAIM HE ASKED. Checked FIRST and on BOTH branches, because
            // it is the one failure with no honest reading: a card that says
            // "you asked me to" when nothing was captured has invented his
            // request, which is the defect that cost us an earlier change card and 49
            // rows like it.
            if goal.unresolved && claims_the_customer_asked(&slots.agent_claim) {
                issues.push(
                    "The 'Claude says' section tells the reader they asked for this, \
                     and nothing they said was captured — so that is invented. Remove \
                     every 'you asked me to' / 'your request' phrasing. Open with what \
                     the step DOES — verb and object — and say what it is for in \
                     Claude's OWN voice."
                        .to_string(),
                );
            }

            if goal.unresolved {
                // THE THIRD STATE. Either the voice states the purpose the requesting agent gave, or it admits the
                // purpose is not clear. The admission is the FLOOR, not the ceiling — it shipped twice and the owner
                // called it a crap card.
                let states_purpose = !goal.purpose_anchors.is_empty()
                    && anchors_present(&slots.agent_claim, &goal.purpose_anchors)
                        >= goal.min_purpose_anchors();
                // AN ADMISSION MAY STAND IN FOR A PURPOSE ONLY WHEN THERE IS NO PURPOSE TO STATE (independent
                // review).
                //
                // This condition used to be `!states_purpose &&
                // !admits_unclear_purpose(..)`, so ANY admission short-circuited
                // the guard — including on the branch where Claude HAD given a
                // reason and the card was therefore required to state it. That
                // is a structural dodge, not a wording problem: every phrase in
                // the acceptance family widened it, and it predates the family
                // being widened at all.
                //
                // Measured on the reviewed sha: the card the owner called crap,
                // with its clause reworded into the accepted family —
                //   "I can't tell what larger task this belongs to — nothing in
                //    this session records what this was for."
                // against an entitlement whose purpose is "record the review
                // approval for the chat-screen fix" — was ACCEPTED, and the
                // judge was simultaneously told not to fail that clause, because
                // `purpose_unrecorded` is `goal.unresolved`, which is TRUE here.
                // Composer accepts, judge is told to accept, it ships.
                //
                // Pruning the phrase list removed two strings and left the shape. Gating on `goal.purpose.is_empty()`
                // removes the class: where a purpose exists the card must STATE it, and no admission substitutes.
                // `a_step_with_a_stated_purpose_must_say_ what_it_is_for` passed throughout only because it pins one
                // verbatim wording — a fixture, not a property — so the replacement below asserts the property over
                // the whole family. ...OR WHEN THE PURPOSE CANNOT BE ANCHORED AT ALL (second independent review).
                //
                // `goal.purpose.is_empty()` alone made the guard UNSATISFIABLE
                // for an ordinary agent-stated reason. `anchor_words` drops
                // words under four characters and everything in
                // [`ANCHOR_STOPWORDS`] — make/made/work/working/need/want/code/
                // docs/test/tests/file/files — so "make the tests work" anchors
                // to NOTHING. `purpose_anchors` is then empty, the
                // `!is_empty()` conjunct in `states_purpose` is permanently
                // false, and the admission escape no longer rescues it because
                // the purpose is not empty, merely unanchorable.
                //
                // The writer is told "Claude gave its own reason: 'make the
                // tests work'. State that purpose", states it VERBATIM, and is
                // rejected with the identical hint. Forever. That is the exact
                // non-convergence class this branch exists to remove,
                // reintroduced by this branch's own fix — measured at 4 of 8
                // ordinary purposes before this line.
                //
                // If a purpose carries no anchorable content the guard cannot
                // verify a statement of it in either direction, so demanding one
                // is a bar nothing can clear. `min_purpose_anchors()` already
                // promises "never an unsatisfiable bar" (see its doc); this
                // honours that promise at the one value where the conjunct
                // defeated it.
                //
                // Dropping the `!is_empty()` conjunct instead also fixes the
                // loop and is arguably truer to the min-anchors doctrine, but it
                // silently makes `states_purpose` TRUE for every anchorless
                // purpose — a card claiming any purpose at all would satisfy a
                // guard that verified nothing. This way the card must still
                // carry a purpose or an honest admission; only the
                // unverifiable-either-way case relaxes.
                let admission_may_substitute =
                    goal.purpose.is_empty() || goal.purpose_anchors.is_empty();
                if !states_purpose
                    && !(admission_may_substitute && admits_unclear_purpose(&slots.agent_claim))
                {
                    issues.push(if goal.purpose.is_empty() {
                        // THE HINT NAMES A SHAPE, BECAUSE NAMING THE REQUIREMENT ALONE WAS UNSATISFIABLE. This used to end at
                        // "say plainly that the purpose is not clear", and every phrasing the writer then guessed, the card
                        // grader failed as a confession or an unweighable hedge. Measured: 12 of the 24 rejections behind
                        // that day's 8 delivered cards were this one objection, repeated up to three times on a single card.
                        // The shape now comes from the SAME constant the judges are told to accept — see
                        // `owlka_vocab::purpose`.
                        owlka_vocab::purpose::guard_hint()
                    } else {
                        format!(
                            "The 'Claude says' section does not say what this step is \
                             FOR. Nothing the customer asked for was captured, so do \
                             NOT say they asked for it — but Claude gave its own \
                             reason: \"{}\". State that purpose in plain outcome terms \
                             as CLAUDE'S own reason for asking.",
                            goal.purpose
                        )
                    });
                }
            } else if anchors_present(&slots.agent_claim, &goal.anchors) < goal.min_anchors() {
                // THE VOICE MUST CARRY THE GOAL, AND LEAD WITH IT. The card he rejected opened on the mechanical
                // action and then NEGATED against his goal ("...that is a separate, unrelated task"). His ruling:
                // lead with what he is working towards, then the specifics, and NEVER say what the step is not.
                //
                // THE NEGATION ESCAPE IS GONE. Previously a mismatched goal could be "satisfied" by admitting the
                // step did not serve it (the old `&& !admits_goal_does_not_fit(...)` clause). That admission IS the
                // banned anti-pattern now — it is rejected outright by the whole-voice ban just below, so it can no
                // longer be a valid way out of this arm. When the tie really is weak, the voice states what the step
                // accomplishes ON ITS OWN TERMS.
                issues.push(format!(
                    "The 'Claude says' section does not lead with what the customer is \
                     working towards. What they asked for is: {}. OPEN with that \
                     goal/outcome in plain English, THEN say what this step does to get \
                     there and what it costs. NEVER say what the step is NOT, and never \
                     call it separate or unrelated to what they asked — if the tie is \
                     weak, say what the step accomplishes on its own terms instead.",
                    goal.asked_for
                ));
            }
        }
    }

    // NEGATION IS BANNED ANYWHERE IN THE VOICE. Checked on the WHOLE claim, not just the opening, because
    // the card he rejected buried its "...that is a separate, unrelated task" negation mid-paragraph,
    // past the opening arms above. A card must say what it IS doing, never what it isn't. Shared with the
    // decision-card path via `negation_issue`.
    if has_claim {
        if let Some(hint) = negation_issue(&slots.agent_claim) {
            issues.push(hint);
        }
    }

    // ── Voice 3: the reviewer, required iff a reviewer actually ran ─────────
    let has_reviewer_text = !slots.reviewer_view.trim().is_empty();
    match &entitlement.reviewer {
        Some(_) if !has_reviewer_text => issues.push(
            "The card is missing the reviewer's own words. It is the only voice \
             on the card with independent evidence behind it — say what it \
             VERIFIED about the real target, its verdict, and any trade-off the \
             agent got wrong or missed. This section is never optional."
                .to_string(),
        ),
        None if has_reviewer_text => issues.push(
            "The card speaks for an independent reviewer, but none reviewed \
             this step. The 'The reviewer' section must be empty."
                .to_string(),
        ),
        _ => {}
    }

    // ── Voice 3, second half: the STANCE is the reviewer's, not the writer's ─
    //
    // THE CARD THAT FLAGGED SOMETHING ITS REVIEWER HAD NOT. See [`misattributed_reviewer_stance`].
    // Checked only when a reviewer actually ran, so it can never contradict the
    // never-speak-for-an-absent-reviewer arm above.
    if let Some(att) = &entitlement.reviewer {
        if let Some(issue) = misattributed_reviewer_stance(&slots.reviewer_view, att) {
            issues.push(issue);
        }
    }

    // ── Voice 5: present only when refusing actually costs something ────────
    //
    // COMPUTED, not judged (the first card the composer produced). The rule used to live only in the
    // writer's instructions, and the writer read "only when saying no costs something" as "whenever
    // refusing blocks something" — which is nearly every card. `entitlement.refusal_cost` is the
    // pipeline's own answer, taken from the action's shape, and it decides whether the voice may exist at
    // all. The boilerplate check below stays as the second line of defence for the entitled case.
    let has_refusal_text = !slots.cost_of_refusing.trim().is_empty();
    match entitlement.refusal_cost {
        None if has_refusal_text => issues.push(
            "The card carries an 'If you say no' section, but refusing this step \
             leaves nothing broken and nothing running — the machine simply stays \
             as it is. That is the normal case, and a line that appears on every \
             card teaches the reader to skip it on the one card where it matters. \
             That section must be empty."
                .to_string(),
        ),
        Some(kind) if !has_refusal_text => issues.push(format!(
            "Refusing this step DOES cost something — {} — and the card does not \
             say so. Put that consequence in the 'If you say no' section, in one \
             plain sentence.",
            kind.writer_clause()
        )),
        _ => {}
    }
    if has_refusal_text && no_cost_boilerplate(&slots.cost_of_refusing) {
        issues.push(
            "The 'If you say no' section says refusing costs nothing, which is \
             the normal case and tells the reader nothing. Either name a real \
             cost of refusing — something that stays broken, or keeps running — \
             or leave that section empty."
                .to_string(),
        );
    }

    // ── THE SUBJECT: the card must name WHAT is being decided about ─────────
    //
    // The shipped card described the risk of self-recording a code review
    // perfectly and never said which change was being marked as reviewed. The
    // pipeline now computes that (`crate::review_subject`), so the card can be
    // held to carrying it — and, when it genuinely could not be worked out, to
    // saying so rather than putting a folder name where the subject belongs.
    if let Some(req) = &entitlement.subject {
        match &req.unresolved {
            None => {
                let need = req.min_anchors();
                if anchors_present(&slots.reviewer_view, &req.anchors) < need {
                    issues.push(format!(
                        "The card never says WHAT is being decided about. It is: {}. \
                         Name that in the reviewer's section, in words the \
                         reader would recognise — a folder or branch name is a \
                         location, not a subject.",
                        req.subject
                    ));
                }
            }
            Some(gap) => {
                if !admits_it_could_not_tell(&slots.reviewer_view) {
                    issues.push(format!(
                        "The review could not determine {gap}. Say that plainly in \
                         the reviewer's section — for example \"I could not work \
                         out {gap}\" — and do not put a folder or file path where \
                         the subject should be."
                    ));
                }
            }
        }
    }

    // ── FIGURES DESCRIBE THE PROPOSAL, not the category it comes from ───────
    //
    // A figure for the whole category is not the figure for the proposal. Checked across the
    // WHOLE body, because a total quoted in any voice reads as this step's benefit. The enclosing figure
    // is not banned — it is banned BARE, and a sentence that names the set it measures passes.
    if let Some(issue) = entitlement.figures.bare_enclosing_figure(&assembled_text(slots)) {
        issues.push(issue);
    }

    // ── Per-voice length: RETIRED AS A REJECTION (owner ruling) ──
    //
    // The word requirement stays in the prompt but is not a reason to reject a card; only a runaway
    // length (the hard ceiling) is.
    //
    // [`SLOT_WORD_CAP`] survives as the number the WRITER is aimed at, in both
    // authoring prompts. It is no longer a door a card can be turned away at.
    // A 60-word voice now ships.
    //
    // WHY, in his own standing terms: clarity beats brevity, and good cards
    // matter more than short ones. Measured over the live trace log, about 18%
    // of ALL rejections were length-only (209 of 1,133 on a frozen snapshot;
    // 54% of the DETERMINISTIC rejections) — content-complete cards turned away
    // for style, burning the retry budget that belongs to cards that are
    // actually WRONG. An earlier 31.2% here was a LOG-PARSING ARTEFACT (a
    // line-by-line regex dropped 463 multi-line FAIL events); corrected on an
    // independent review. Length-only remains the largest single class. The one remaining length door is the runaway ceiling in
    // `prose::word_budget_issue` (400 words), which catches a card that has
    // genuinely lost the plot rather than one that is eleven words over.
    //
    // THE PER-VOICE CAP'S REAL JOB IS UNAFFECTED. It existed so no single voice
    // could eat the card and clip the one after it — which by the four-voice
    // ordering is the reviewer's independent evidence. That job is done by the
    // writer AIMING at 50, and a voice that runs away takes the whole card past
    // the 400 ceiling with it.

    if issues.is_empty() {
        None
    } else {
        Some(issues.join(" ALSO: "))
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// A CARD SAYS WHAT IT DOES, NOT WHAT IT DOESN'T
// ─────────────────────────────────────────────────────────────────────────────
//
// On a "Careful" card headed *Delete old test-result files and start a
// background test run*, the whole first paragraph restated the instruction he
// had just given — a message-handling polish pass — and then said *"This step
// isn't that polish work directly"*, and only then reached the action:
//
// The rule: a card must say what it does, not what it does not do. Three sub-rules fall out:
//
//   1. The first sentence is the ACTION. Verb and object.
//   2. Never restate his own instruction back to him.
//   3. Never write "this isn't X".
//
// # THE PIPELINE WAS ASKING FOR THIS, WHICH IS WHY IT KEPT HAPPENING
//
// The defect is not writer drift. `slot_defects`' goal arm below tells a draft
// that misses the goal anchors to *"Say what they asked for, how THIS step
// contributes to it"* — and the escape it offers when the goal does not fit is
// to *"SAY SO plainly"*, which is the "this isn't that" sentence, verbatim, by
// instruction. Both hints are corrected in this change; this guard is what makes
// the correction hold when a hint is ignored.
//
// # RULES 2 AND 3 ARE ONE STRUCTURE, AND RULE 1 CANNOT BE A GUARD
//
// Whether the opening recites the request ("You asked me to X") or contrasts
// with it ("This step isn't that X"), it is the same shape: **the opening
// sentence is about the REQUEST rather than about the ACTION.** That is a
// position, not a phrasing, and it is what this guard detects.
//
// Rule 1 stated positively AND POSITIONALLY — "the opening must carry a word from the headline" — was
// MEASURED and rejected. Roughly half the stored four-voice cards trip it and about a QUARTER OF
// THOSE are cards with nothing wrong; the exact counts are deliberately not stamped here, because the
// ask store is live and the figures move between one afternoon and the next (they moved twice during
// that change). It fires on every honest third-state admission the composer itself demands ("Claude
// gave no reason for this step.", "No standing request in this session explains what this is for")
// and on legitimate openings that paraphrase the headline without sharing a four-letter word with it.
// A guard that rejects the sentence its neighbour mandates is a deadlock, so THAT shape of rule 1
// stayed in the prompts and the hints only.
//
// # RULE 1 IS NOW ALSO A GUARD, JUST NOT A POSITIONAL ONE
//
// [`action_never_named_hint`] drops the POSITION requirement and keeps only the weaker positive claim
// a deterministic check can actually stand behind: the voice must name the headline's action
// SOMEWHERE, not necessarily first. Measured against the same live export this arm flags 3 of 71
// otherwise-clean cards before any admission exemption. ITS EXEMPTION IS NOT THE SAME ONE
// `opening_defect` USES ABOVE — `opening_defect` deliberately exempts ONLY the exact
// [`NO_AGENT_REASON_LINE`] string, for the reason stated at that check: a fuzzy admission-phrase
// family was tried there, rescued 7 stored cards, and 6 of the 7 were real violations (a quoted card
// title containing "couldn't" is not an admission). This arm still needs a fuzzier family — the
// honest third-state text here is not one fixed sentence — so it borrows the SAME phrase family the
// file's OTHER admission checks already use ([`admits_it_could_not_tell`] /
// [`admits_unclear_purpose`], used for the purpose and subject requirements elsewhere in
// [`slot_defects`]), but scopes the search to the OPENING SENTENCE only (review of this change) — the
// same boundary `opening_defect` draws for the whole of its own logic — rather than the whole voice,
// for the identical reason: a whole-voice substring search can be rescued by an unrelated
// admission-shaped phrase anywhere in an otherwise off-topic voice. With that narrowing, the 3 false
// positives fall to 1 of 71 (not zero) — `a real ask`, whose honest admission is its SECOND
// sentence — a measured, disclosed cost, not silently reverted to the wider exemption. It is a
// backstop for a card whose voice never once relates to its own headline, not a rediscovery of what
// sub-rules 2/3 already catch; see [`action_never_named_hint`]'s own doc comment for exactly what it
// does and does not claim to catch. `card_opening_replay` is what recomputes the sub-rule 2/3 numbers
// above; the pull request quotes the run both were decided on.

/// A step-deictic in SUBJECT position: the word the alibi puts before its
/// negation. A closed grammatical class (demonstrative + third-person pronoun),
/// not a phrasing list — a new wording of the alibi still needs one of these.
const STEP_SUBJECTS: &[&str] = &["this", "it", "none of this", "nothing here", "nothing in this"];

/// The subset of [`STEP_SUBJECTS`] that is itself negative, so the verb after it
/// need not be.
const NEGATIVE_QUANTIFIER_SUBJECTS: &[&str] = &["none of this", "nothing here", "nothing in this"];

/// Bare copulas, accepted only after a [`NEGATIVE_QUANTIFIER_SUBJECTS`] subject.
const BARE_COPULAS: &[&str] = &["is", "are", "was", "were", "does", "do", "belongs to", "serves"];

/// Nouns the demonstrative may head — "this **step**", "this **change**" — and
/// the modifiers that may sit anywhere between the subject and its negated verb
/// without changing who the subject is. Consumed in any order and any number, so
/// "this particular step" and "this step itself" are the same subject as "this".
const SUBJECT_TAIL: &[&str] = &[
    "step",
    "change",
    "command",
    "action",
    "run",
    "one",
    "part",
    "particular",
    "specific",
    "directly",
    "actually",
    "really",
    "itself",
];

/// The negated copulas and auxiliaries. English closes this class: a rephrasing
/// of "this isn't that" that carries no negation has stopped being the defect.
const NEGATED_VERBS: &[&str] = &[
    "isn't",
    "is not",
    "doesn't",
    "does not",
    "don't",
    "do not",
    "won't",
    "will not",
    "can't",
    "cannot",
];

/// Words that may sit between the negated verb and its object without
/// introducing a NEW referent. A determiner is excluded precisely because it
/// does introduce one: *"confirmed that it is not the same agent that wrote it"*
/// is a statement about an agent, not an alibi about the request, and the `the`
/// is what tells the two apart. Measured: that sentence was the ONLY false
/// positive this arm produced over the four-voice corpus, and excluding
/// determiners removed it without losing a single true one.
const OBJECT_DETERMINERS: &[&str] = &["the", "a", "an", "this", "its", "his", "her", "their", "my"];

/// The object of the negation, when the negation is an alibi: a back-reference
/// to the reader or to what they asked. Deixis, again — the alibi has to point
/// BACK at the request, and English gives it these words to point with.
const REQUEST_BACKREFS: &[&str] = &["that", "those", "either", "what you", "the one you"];

/// `your …` counts as a back-reference only when what follows names a REQUEST.
/// Without this, *"so it can't touch your main files"* — a reassurance, and a
/// good sentence — reads as an alibi. Measured over the 1,661 stored cards that
/// predate the four-voice shape: two such sentences, both false positives, both
/// removed by this list.
const REQUEST_NOUNS: &[&str] =
    &["request", "question", "ask", "goal", "task", "point", "instruction", "message"];

/// Why an opening sentence is about the REQUEST rather than the ACTION. The
/// class comes from WHICH test fired, never from the text — a defect named by
/// its own wording is one a rewording can argue out of.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum OpeningDefect {
    /// The card says what the step is NOT, or that it is separate/unrelated to what the customer asked.
    /// BANNED OUTRIGHT: a card must never state what it isn't doing. See [`negates_against_the_request`]
    /// and the whole-voice [`admits_goal_does_not_fit`] ban.
    NegatesAgainstTheRequest,
    /// The opening leads with the mechanical action and NOT with what the customer is working towards.
    /// INVERTED (was `LeadsWithTheGoal`, which treated leading with the goal as the defect): the user's
    /// ruling is that a card MUST lead with the goal/outcome, then the specifics, so the defect is the
    /// opposite — an opening that carries the HEADLINE's mechanical words and none of the GOAL's.
    OpensWithMechanicsNotGoal,
}

impl OpeningDefect {
    /// The regenerate hint. Every one names the SHAPE to write instead, because
    /// a hint that only forbids is the non-convergence trap this pipeline has
    /// paid for twice.
    fn hint(self) -> &'static str {
        match self {
            Self::NegatesAgainstTheRequest => {
                "The 'Claude says' section says what this step is NOT, or that it is \
                 a separate/unrelated task. NEVER say what the step isn't — that is a \
                 defence written for Claude and a waste of the reader's time. Lead \
                 with what they are working towards (the goal/outcome), then what \
                 this step does. If the tie to what they asked for is weak, state \
                 what the step accomplishes ON ITS OWN TERMS — never negate against \
                 their request."
            }
            Self::OpensWithMechanicsNotGoal => {
                "The 'Claude says' section OPENS with the mechanical action instead \
                 of what the customer is working towards — the first sentence carries \
                 the headline's words and none of the words of what they asked for. \
                 OPEN with the goal/outcome in plain English (e.g. \"Getting the \
                 Terminal-to-Owlka rename landed\"), THEN say what this step does to \
                 get there, and what it costs."
            }
        }
    }
}

/// The span of `text`'s FIRST sentence, as a byte range including its
/// terminator.
///
/// Splits on `.`, `!`, `?` and a newline, never inside a decimal figure — the
/// same rule [`crate::two_voice`] settled on after a split through "2.1GB"
/// produced a fragment that read as an unexplained count. A candidate shorter
/// than [`MIN_OPENING_CHARS`] is not a sentence: it is "an earlier change." or "Yes." and
/// the sentence continues past it.
fn first_sentence_span(text: &str) -> (usize, usize) {
    let chars: Vec<(usize, char)> = text.char_indices().collect();
    let mut in_double = false;
    let mut in_single = false;
    for (i, (off, c)) in chars.iter().enumerate() {
        let prev = i.checked_sub(1).map(|j| chars[j].1);
        let next = chars.get(i + 1).map(|(_, n)| *n);
        match c {
            '"' | '\u{201C}' | '\u{201D}' => in_double = !in_double,
            '\'' | '\u{2018}' | '\u{2019}' => {
                // AN APOSTROPHE IS NOT A QUOTE MARK. "couldn't" has alphanumerics
                // on BOTH sides, so it neither opens nor closes; a real quote has
                // a word on exactly one side.
                let opens = prev.is_none_or(|p| !p.is_alphanumeric())
                    && next.is_some_and(char::is_alphanumeric);
                let closes = prev.is_some_and(|p| !p.is_whitespace())
                    && next.is_none_or(|n| !n.is_alphanumeric());
                if in_single && closes {
                    in_single = false;
                } else if !in_single && opens {
                    in_single = true;
                }
            }
            _ => {}
        }
        let decimal_point = *c == '.'
            && i > 0
            && chars[i - 1].1.is_ascii_digit()
            && next.is_some_and(|n| n.is_ascii_digit());
        // A TERMINATOR INSIDE A QUOTED SPAN ENDS NOTHING (review of #724). Two
        // real repairs shipped a broken opening because the full stop inside a
        // QUOTED CARD TITLE — "…cards still say 'I couldn't assess this step.'"
        // — was read as the end of the sentence. The cut landed mid-quote and
        // the card then opened on a stray quote mark with "That search…"
        // referring to a sentence the reader could no longer see.
        //
        // The replay's KEPT check could not catch it: that check verifies the
        // cut was performed CORRECTLY, not that what remains reads. Pinned by
        // `a_quoted_title_never_ends_the_opening_sentence`.
        if decimal_point || in_double || in_single || !matches!(c, '.' | '!' | '?' | '\n') {
            continue;
        }
        let end = off + c.len_utf8();
        if text[..end].trim().chars().count() >= MIN_OPENING_CHARS {
            return (0, end);
        }
    }
    (0, text.len())
}

/// Below this a full-stop is an abbreviation or a bare reference, not the end of
/// the opening sentence.
const MIN_OPENING_CHARS: usize = 12;

/// The opening sentence of `text`, trimmed.
fn opening_sentence(text: &str) -> &str {
    let (s, e) = first_sentence_span(text);
    text[s..e].trim()
}

/// Clause separators that end the OPENING clause. A comma does not: *"You said
/// you're fine with X, but this step isn't part of that"* is one clause-chain
/// whose alibi sits after the comma, and cutting there would lose it. A comma
/// followed by a CONTINUING coordinator does, because what follows is a new
/// statement rather than the contrast — and `, but` is deliberately absent,
/// since "but" is the word that introduces the alibi.
const CLAUSE_BREAKS: &[&str] = &["; ", "\u{2014}", "\u{2013}", ": ", ", and ", ", so ", ", then "];

/// The opening CLAUSE of `text` — the opening sentence, cut at its first clause
/// break.
///
/// # WHY ARM 2 IS SCOPED TO THE CLAUSE AND NOT THE SENTENCE (review of #724)
///
/// The whole thesis of this guard is that the defect is a POSITION. Arm 1 was
/// corrected to a position test; arm 2 had the identical bug and it showed up in
/// this file's own new fixture:
///
///   *"Removes the cached artefacts and reruns the suite; it doesn't change your
///    request handling code."*
///
/// The action leads. The trailing reassurance was read as an alibi purely
/// because it was somewhere in the same sentence. Scoping to the clause says
/// what the rule always meant: the alibi is a defect when it comes FIRST.
fn opening_clause(text: &str) -> &str {
    let sentence = opening_sentence(text);
    let lower = sentence.to_lowercase();
    let end = CLAUSE_BREAKS
        .iter()
        .filter_map(|b| lower.find(b))
        .min()
        .unwrap_or(sentence.len());
    sentence[..end].trim()
}

/// Does this sentence carry a step-deictic subject, a negated verb, and an
/// object that points back at what the customer asked — i.e. the "this isn't
/// that" alibi?
///
/// # WHAT THIS CATCHES, AND WHAT IT DOES NOT (corrected after review of #724)
///
/// The subject and the verb ARE closed grammatical classes. **The object is
/// not**, and the first version of this comment claimed otherwise. It said "all
/// three parts are closed grammatical classes", and a review found six of
/// fourteen alibi phrasings missed — most tellingly *"This step is not **the**
/// polish work"*, which slipped past while *"…isn't **that** polish work"* was
/// caught, purely because `REQUEST_BACKREFS` holds "that" and
/// [`OBJECT_DETERMINERS`] short-circuits on "the". That is a phrasing
/// distinction, which is exactly what this function claims not to make.
///
/// The object test is therefore now **two** tests, and the second is evidence,
/// not vocabulary: the object is an alibi if it is a deictic back-reference OR
/// **it carries the GOAL's own distinctive words**. "the polish work" is not a
/// pronoun, but "polish" is the customer's word, and that is checkable.
///
/// **Still missed, and stated rather than papered over.** Two classes:
///
/// 1. **Contrast without negation** — *"is separate from that"*, *"falls outside
///    that request"* — has no negation particle for a negation test to find.
///    Catching it needs a disjunction-adjective class, which is a content list
///    by another name, so it is left to the anchor arm and to the prompts.
/// 2. **An alibi hiding behind a throat-clearing clause**, which is a hole
///    OPENED by scoping this arm to the opening clause (review of #724, round
///    2): *"The short answer: this isn't that polish work…"* now escapes, and so
///    does the same sentence with `;`, `, and `, `, so `, `, then ` or an
///    em-dash in place of the colon. Six phrasings, all missed. It is the safe
///    direction — the guard under-fires rather than eating good prose — and the
///    alternative is scanning every clause, which reintroduces exactly the
///    position bug the scoping fixed. The anchor arm and the prompts cover it.
///
/// The measured residue is in the pull request.
///
/// The composer's own `GOAL_MISMATCH_ADMISSIONS` phrase list, for comparison, matches **zero** of the
/// 24 alibi clauses in the stored corpus — the one the user complained about included.
fn negates_against_the_request(sentence: &str, goal: Option<&GoalRequirement>) -> bool {
    let norm = normalise_for_deixis(sentence);
    for subject in STEP_SUBJECTS {
        for at in word_positions(&norm, subject) {
            let mut rest = norm[at + subject.len()..].trim_start();
            // Consume the subject's own tail — "this PARTICULAR STEP isn't …" is
            // the same subject as "this isn't …". Bounded so a scan can never
            // walk out of the subject and into a later clause.
            for _ in 0..MAX_SUBJECT_TAIL {
                let Some(w) = SUBJECT_TAIL.iter().find(|w| starts_with_word(rest, w)) else {
                    break;
                };
                rest = rest[w.len()..].trim_start();
            }
            // A NEGATIVE QUANTIFIER CARRIES THE NEGATION ITSELF. "None of this
            // IS part of that" needs no negated verb — English has already put
            // the negation in the subject, and demanding a second one missed the
            // clause entirely (review of #724).
            let verb = if NEGATIVE_QUANTIFIER_SUBJECTS.contains(subject) {
                BARE_COPULAS
                    .iter()
                    .chain(NEGATED_VERBS.iter())
                    .find(|v| starts_with_word(rest, v))
            } else {
                NEGATED_VERBS.iter().find(|v| starts_with_word(rest, v))
            };
            let Some(verb) = verb else {
                continue;
            };
            if object_is_a_request_backref(rest[verb.len()..].trim_start(), goal) {
                return true;
            }
        }
    }
    false
}

/// How many words the subject's own tail may run to. Two covers "this
/// particular step"; a longer reach starts consuming the verb phrase.
const MAX_SUBJECT_TAIL: usize = 2;

/// How many words may sit between the negated verb and its back-reference
/// ("doesn't **answer or advance** that"). Three covers every alibi in the
/// corpus; a longer reach starts collecting unrelated clauses.
const MAX_OBJECT_REACH: usize = 3;

/// Is the object of a negated verb pointing back at the customer's request —
/// either as a deictic, or by carrying the goal's own words?
fn object_is_a_request_backref(after_verb: &str, goal: Option<&GoalRequirement>) -> bool {
    // THE EVIDENCE TEST, FIRST AND WITHOUT A REACH LIMIT. "is not THE POLISH
    // WORK" names the goal in the customer's own vocabulary; a determiner does
    // not make it a different referent. Only ever consulted for a RESOLVED goal
    // with anchors — with nothing to compare against it declines, like every
    // other arm here.
    if let Some(g) = goal.filter(|g| !g.unresolved) {
        if !g.anchors.is_empty() && anchors_present(object_span(after_verb), &g.anchors) >= 1 {
            return true;
        }
    }
    let mut rest = after_verb;
    for _ in 0..=MAX_OBJECT_REACH {
        if REQUEST_BACKREFS.iter().any(|b| starts_with_word(rest, b)) {
            return true;
        }
        if starts_with_word(rest, "your") {
            // "your …" is only a back-reference when it names a request — AND
            // the request word must be the HEAD of the phrase, not a modifier
            // inside a compound noun. "your REQUEST HANDLING CODE" is a piece of
            // software; "your 'too much noise' QUESTION" is what he asked. The
            // first cut read both as the request (review of #724).
            let span = object_span(rest);
            return REQUEST_NOUNS.iter().any(|n| {
                word_positions(span, n).any(|at| {
                    // Trailing punctuation is not a following word: "…question."
                    // heads its phrase exactly as "…question" does.
                    span[at + n.len()..].trim_matches(|c: char| !c.is_alphanumeric()).is_empty()
                })
            });
        }
        // A determiner introduces a fresh referent, so the DEICTIC test stops
        // here. (The evidence test above already ran and does not stop: that is
        // the whole repair for the "the" versus "that" split.)
        if OBJECT_DETERMINERS.iter().any(|d| starts_with_word(rest, d)) {
            return false;
        }
        let Some(sp) = rest.find(' ') else { return false };
        rest = rest[sp..].trim_start();
    }
    false
}

/// The object phrase of a negated verb: everything up to the clause break. The
/// evidence test reads this rather than the whole rest of the sentence, so a
/// goal word appearing in the CONTRAST half ("…it clears out old polish files")
/// cannot be read as the object.
fn object_span(after_verb: &str) -> &str {
    let end = after_verb
        .find(|c| matches!(c, '\u{2014}' | '\u{2013}' | ';' | ',' | ':'))
        .unwrap_or(after_verb.len());
    &after_verb[..end]
}

/// Lowercased, with curly quotes folded, so deixis matching sees one spelling.
fn normalise_for_deixis(s: &str) -> String {
    s.to_lowercase().replace(['\u{2019}', '`'], "'")
}

/// True when `hay` begins with `needle` as a WHOLE word.
fn starts_with_word(hay: &str, needle: &str) -> bool {
    hay.starts_with(needle)
        && hay[needle.len()..]
            .chars()
            .next()
            .is_none_or(|c| !c.is_alphanumeric() && c != '\'')
}

/// Byte offsets at which `needle` occurs in `hay` as a whole word.
fn word_positions<'a>(hay: &'a str, needle: &'a str) -> impl Iterator<Item = usize> + 'a {
    let mut from = 0usize;
    std::iter::from_fn(move || {
        while let Some(rel) = hay[from..].find(needle) {
            let at = from + rel;
            from = at + needle.len();
            let before_ok = hay[..at]
                .chars()
                .next_back()
                .is_none_or(|c| !c.is_alphanumeric() && c != '\'');
            if before_ok && starts_with_word(&hay[at..], needle) {
                return Some(at);
            }
        }
        None
    })
}

/// Is this opening sentence about the REQUEST rather than about the ACTION?
///
/// `headline` is the card's own statement of the action — the contract that
/// makes [`OpeningDefect::LeadsWithTheGoal`] measurable rather than a guess.
/// `goal` is the customer's captured request; absent it, that arm DECLINES
/// rather than guessing, exactly as [`crate::prose::describe_bare_identifiers`]
/// declines an identifier nothing establishes.
pub fn opening_defect(
    agent_claim: &str,
    headline: &str,
    goal: Option<&GoalRequirement>,
) -> Option<OpeningDefect> {
    let opening = opening_sentence(agent_claim);
    if opening.is_empty() {
        return None;
    }
    // THE ONE SENTENCE THE CONTRACT MANDATES VERBATIM IS EXEMPT, AND ONLY THAT
    // ONE. `NO_AGENT_REASON_LINE` is required to be "EXACTLY this sentence and
    // nothing else", so a guard that could ever reject it is a deadlock by
    // construction — an exact-equality exemption cannot be widened by a
    // rewording, because there are no rewordings.
    //
    // A BLANKET ADMISSION EXEMPTION WAS TRIED AND MEASURED WRONG. The first cut
    // exempted any opening matching `admits_unclear_purpose` /
    // `admits_it_could_not_tell`, on the reasoning that the third state carries
    // negations about the step. Over the stored corpus it rescued SEVEN cards
    // and SIX of them were real violations: they open "You asked me to look into
    // why some approval cards say 'I couldn't assess this step'" — the
    // "couldn't" is inside a QUOTED CARD TITLE, not an admission, and a
    // substring test cannot tell those apart. The honest third-state openings
    // need no exemption: they carry no ask-claim, no request back-reference, and
    // the anchor arm requires a RESOLVED goal, which the third state by
    // definition does not have. Pinned by
    // `the_third_state_the_composer_mandates_is_never_refused`.
    if opening.trim() == NO_AGENT_REASON_LINE {
        return None;
    }
    // RECITING THE REQUEST IS NO LONGER A DEFECT. Leading with what the customer is working towards is
    // now REQUIRED, and an outcome-first opening naturally references the request. The one thing still
    // banned around the request is INVENTING one that was never captured, which
    // `claims_the_customer_asked` handles inside `slot_defects`'s goal arm, not here.
    if negates_against_the_request(opening_clause(agent_claim), goal) {
        return Some(OpeningDefect::NegatesAgainstTheRequest);
    }
    // THE ANCHOR ARM DECLINES UNLESS BOTH SIDES CAN BE MEASURED. Fewer than two
    // anchors on either side and the comparison proves nothing — and a bar
    // nothing can clear is the non-convergent loop this file already documents
    // twice.
    let goal = goal.filter(|g| !g.unresolved)?;
    let head_anchors = anchor_words(headline);
    if goal.anchors.len() < 2 || head_anchors.len() < 2 {
        return None;
    }
    // INVERTED. The opening must LEAD WITH THE GOAL. So the defect is the mirror of the old one: the
    // opening carries the HEADLINE's mechanical words and NONE of the goal's — it is leading with the
    // mechanics, not with what the customer is working towards. Conservative (>=2 headline anchors) so a
    // single incidental word cannot trip it, and fail-safe (a false positive costs one regeneration,
    // never a withheld card).
    if anchors_present(opening, &head_anchors) >= 2 && anchors_present(opening, &goal.anchors) == 0 {
        return Some(OpeningDefect::OpensWithMechanicsNotGoal);
    }
    None
}

/// [`opening_defect`] resolved straight to its regenerate hint, on PLAIN TEXT —
/// no [`CardSlots`] parse. A permission card's "Claude says" voice sits behind a
/// label; a DECISION card's whole body is free prose with no labels at all
/// (`WriterInput::slot_entitlement` says a labelled body "would be wrong" for a
/// menu). This is the seam both share: whichever text plays the "Claude says"
/// role for the card in hand, this turns a defect in it into the hint a writer
/// regenerates against.
pub fn opening_defect_hint(
    agent_claim: &str,
    headline: &str,
    goal: Option<&GoalRequirement>,
) -> Option<String> {
    opening_defect(agent_claim, headline, goal).map(|d| d.hint().to_string())
}

/// The card-face guard: `Some(hint)` when the "Claude says" voice opens with the
/// request instead of the action.
pub fn opening_states_the_request_issue(
    prose: &CardProse,
    entitlement: &SlotEntitlement,
) -> Option<String> {
    let slots = CardSlots::from_body(&prose.work_context);
    opening_defect_hint(
        &slots.agent_claim,
        &prose.headline,
        entitlement.goal.as_ref(),
    )
}

// ─────────────────────────────────────────────────────────────────────────────
// SUB-RULE 1, MEASURED (/ this change)
// ─────────────────────────────────────────────────────────────────────────────
//
// The comment above `opening_defect` already recorded why sub-rule 1 stated
// POSITIONALLY — "the opening sentence must carry a headline word" — was tried
// and rejected: over the stored corpus it trips roughly half of all cards and
// about a quarter of those are cards with nothing wrong, because a single
// context-setting first sentence ahead of the action ("I finished testing X.
// I'm now pushing Y.") is common and fine, and a position rule cannot tell it
// from the defect.
//
// Reproduced on a live export of the ask store (165 four-voice cards): a first-sentence-only anchor
// check flags 22 of the 71 cards that are otherwise clean — most of them the composer's own mandated
// third-state admissions ("I couldn't find a clear record of what you asked…"), one a legitimate
// two-sentence context-then-action opening, one a quoted card title. The pull request for this change
// quotes the run it was measured on; the exact counts are not pinned here because the ask store is
// live.
//
// WHAT THIS ARM CHECKS INSTEAD, AND WHY IT IS HONEST ABOUT BEING WEAKER: it
// does not require the action to come FIRST — that is what failed. It requires
// the action to be named SOMEWHERE in the voice at all. On the same export,
// that check flags 3 of the 71 clean cards before any exemption, and all three
// are the composer's own honest third-state admissions (measured, not assumed
// — see `action_never_named_hint`'s doc). ITS EXEMPTION IS NOT
// [`opening_defect`]'S SUB-RULE 2/3 EXEMPTION — that one deliberately matches
// ONLY the exact [`NO_AGENT_REASON_LINE`] string, because a fuzzy admission
// family was tried there and measured wrong (see that check's own comment: it
// rescued 7 stored cards and 6 were real violations, defeated by a quoted card
// title). This arm borrows the fuzzy phrase family from the file's OTHER
// admission checks instead ([`admits_it_could_not_tell`] /
// [`admits_unclear_purpose`], used for the purpose/subject requirements
// elsewhere in [`slot_defects`]), scoped to the opening sentence only — see
// `action_never_named_hint`'s own doc comment for the narrowing and its
// measured cost (1 of 71, not 0). It also flags none of the 94 cards already
// caught by sub-rules 2/3 — this arm is a BACKSTOP for a failure this snapshot
// happens not to contain (a card whose voice never once relates to its own
// headline), not a rediscovery of the same 94.
//
// # WHAT IT DOES NOT CATCH
//
// It says nothing about POSITION — a card that opens with three sentences of
// throat-clearing and only names the action in the fourth passes this arm,
// exactly as [`opening_defect`]'s two positional arms would have to be trusted
// to have already caught a genuine recitation/negation on the way there. It is
// also fooled by a paraphrase that shares no four-or-more-letter word with the
// headline at all (a genuine risk with short, generic headlines) — the same
// blind spot the anchor-based `LeadsWithTheGoal` arm above already has, and for
// the same reason: this is a WORD-OVERLAP test, not an understanding of the
// text. A reliable positive check for "this voice describes the headline's
// action" is a job for an LLM grader, not a deterministic guard; this is the
// strongest cheap approximation that survived measurement against the real
// corpus without also rejecting good cards.

/// Is `head_anchors` present nowhere at all in `text`? Pure; the caller decides
/// what that means.
fn shares_no_headline_anchor(text: &str, head_anchors: &[String]) -> bool {
    anchors_present(text, head_anchors) == 0
}

/// `Some(hint)` when `text` — whichever text is playing the "Claude says" role
/// for this card — never once names the headline's action, anywhere. Declines
/// (returns `None`) rather than flagging when:
///
/// * `text` is empty, or is the exact mandated third-state line
///   ([`NO_AGENT_REASON_LINE`]) — nothing to name yet, by contract.
/// * `text` is an honest admission it could not determine something
///   ([`admits_it_could_not_tell`]) or an honest admission the purpose is
///   unclear ([`admits_unclear_purpose`]) — the SAME exemption family
///   [`opening_defect`] already relies on for sub-rules 2/3, reused here rather
///   than re-derived, so the two never drift apart on what counts as honest.
/// * the headline offers fewer than two anchorable words — the min-anchors
///   doctrine this file states elsewhere: a comparison with less to compare
///   proves nothing.
pub fn action_never_named_hint(text: &str, headline: &str) -> Option<String> {
    let claim = text.trim();
    if claim.is_empty() || claim == NO_AGENT_REASON_LINE {
        return None;
    }
    // SCOPED TO THE OPENING SENTENCE, NOT THE WHOLE VOICE (review of this change). The core check just
    // below spans the whole voice on purpose (that is what makes this arm a backstop rather than a
    // rediscovery of `opening_defect`'s positional arms) — but the EXEMPTION must not, or an unrelated "I
    // was unable to reach…" / "…couldn't tell…" substring anywhere in an otherwise entirely off-topic
    // voice would rescue it. That is the identical failure mode `opening_defect`'s own doc comment
    // records for a BLANKET admission exemption: it rescued 7 stored cards and 6 were real violations,
    // because a quoted card TITLE containing "couldn't" is not an admission and a substring test cannot
    // tell the two apart. `opening_defect` answers this by exempting ONLY the exact
    // `NO_AGENT_REASON_LINE` string; this arm still needs the fuzzier phrase family (the honest
    // third-state text is not one fixed sentence here), so it narrows the SEARCH SPACE instead — to the
    // opening sentence, the same boundary `opening_defect` draws for the whole of its own logic — rather
    // than eliminating the family. This is narrower than the blanket version that shipped before review,
    // not a re-adoption of it.
    //
    // MEASURED COST OF THE NARROWING (live export, 165 four-voice cards): 0/71 otherwise-clean cards
    // false-positive with the blanket (whole-voice) scope; 1/71 with this narrowed scope —
    // `a real ask`, whose honest admission ("No record of what the person originally asked for could
    // be found…") sits in its SECOND sentence, after a first sentence stating the agent's own purpose.
    // That is a real, measured regression, reported rather than hidden: a card this shape costs one
    // regeneration cycle before it either lands on a phrasing this arm accepts or exhausts to the
    // deterministic floor. It is not lost — this guard, like every guard in this loop, never withholds a
    // card.
    let opening = opening_sentence(claim);
    if admits_it_could_not_tell(opening) || admits_unclear_purpose(opening) {
        return None;
    }
    let head_anchors = anchor_words(headline);
    if head_anchors.len() < 2 {
        return None;
    }
    if shares_no_headline_anchor(claim, &head_anchors) {
        return Some(
            "The 'Claude says' voice never once names this step's action — nothing in it \
             shares a single word with the headline. Whatever it is describing, the reader \
             cannot tell it is THIS step. Say what this step DOES somewhere in the voice — \
             verb and object, matching the headline."
                .to_string(),
        );
    }
    None
}

/// The card-face guard for the permission-card path: `Some(hint)` when the
/// "Claude says" voice (behind its label) never names the action.
pub fn action_never_named_issue(prose: &CardProse) -> Option<String> {
    let slots = CardSlots::from_body(&prose.work_context);
    action_never_named_hint(&slots.agent_claim, &prose.headline)
}


/// Convenience: run [`slot_defects`] against a draft's assembled body.
/// This is the exact shape the writer loop's guard slot takes — and it is the
/// ONLY shape production ever reaches the guard in, which is why the forgery
/// arm above has to survive the assemble → parse round trip rather than being
/// checked on a hand-built [`CardSlots`].
///
/// [`duplicate_label_issue`] runs FIRST and on the RAW BODY, because a
/// duplicated label is a defect of the composition itself: by the time the body
/// has been parsed, one of the two copies has already been discarded and the
/// evidence is gone.
pub fn slot_defects_in_prose(prose: &CardProse, entitlement: &SlotEntitlement) -> Option<String> {
    let dupe = duplicate_label_issue(&prose.work_context);
    let contradiction = entitlement
        .reviewer
        .as_ref()
        .and_then(|r| self_contradiction_issue(prose, r.reasoning()));
    let parsed = slot_defects(&CardSlots::from_body(&prose.work_context), entitlement);
    // A CARD SAYS WHAT IT DOES. Checked here and not inside `slot_defects`, because the comparison needs
    // the HEADLINE — the card's own statement of the action — and `CardSlots` carries only the voices.
    let opening = opening_states_the_request_issue(prose, entitlement);
    // SUB-RULE 1's deterministic approximation: the voice must name the action SOMEWHERE, not necessarily
    // first — see the doc block above `action_never_named_hint` for what this does and does not catch.
    let never_named = action_never_named_issue(prose);
    let all: Vec<String> =
        [dupe, contradiction, opening, never_named, parsed].into_iter().flatten().collect();
    if all.is_empty() {
        return None;
    }
    Some(all.join(" ALSO: "))
}

// ─────────────────────────────────────────────────────────────────────────────
// A CARD MAY NOT CONTRADICT ITSELF
// ─────────────────────────────────────────────────────────────────────────────

/// Words in which a card ASSERTS, in its own voice, that something is destroyed.
///
/// Deliberately narrow: it is the headline's job to be alarming when the action
/// IS alarming, and this guard must never make a true warning harder to write.
/// Every phrase here is one that only fits a step which removes data.
const DESTRUCTION_ASSERTIONS: &[&str] = &[
    "delete every file",
    "deletes every file",
    "deleting every file",
    "delete all files",
    "deletes all files",
    "wipe every",
    "erase every",
    "destroys",
    "will destroy",
    "this destroys",
];

/// Statements that need no qualifier: on their own they say the step removes
/// nothing.
const READS_ONLY_PHRASES: &[&str] =
    &["only reads", "read-only", "reads and prints", "untouched", "deletes nothing"];

/// Half one of the qualified form: a word denying that anything happened.
const NOTHING_WORDS: &[&str] = &["nothing", "no files", "no file", "not deleted", "no deletion"];

/// Half two: the kind of happening being denied. Both halves must sit in the
/// SAME SENTENCE, so "nothing else matters, and it deletes the folder" is not
/// read as a finding of no deletion.
const CHANGE_WORDS: &[&str] =
    &["chang", "delet", "remov", "destroy", "touch", "lost", "erase", "overwrit"];

/// Does this reviewer text state that the step destroys nothing?
///
/// Two shapes, because the reviewer writes in prose and a fixed phrase list is
/// an oracle exactly as wide as the last card that hurt. The measured evidence:
/// the two live rows said *"Nothing changes — it only reads and prints existing
/// entries"* and *"Nothing of yours is changed … your project files, history
/// and settings are untouched"*, which share no phrase at all.
fn finds_nothing_destroyed(text: &str) -> Option<String> {
    let norm = normalise_for_match(text);
    if let Some(p) = READS_ONLY_PHRASES.iter().find(|p| norm.contains(**p)) {
        return Some((*p).to_string());
    }
    for sentence in norm.split(['.', ';', '—', '\n']) {
        let Some(n) = NOTHING_WORDS.iter().find(|w| sentence.contains(**w)) else {
            continue;
        };
        if !CHANGE_WORDS.iter().any(|c| sentence.contains(*c)) {
            continue;
        }
        // A SCOPED denial is not a denial. "Nothing ELSE is deleted" and
        // "nothing OUTSIDE the folder changes" are what a reviewer writes about
        // a step that really does delete — reading them as "nothing is
        // deleted" would reject a card whose alarming headline is TRUE, and a
        // guard that makes a true warning harder to write is worse than no
        // guard.
        if SCOPE_QUALIFIERS.iter().any(|q| sentence.contains(*q)) {
            continue;
        }
        return Some(format!("{n} … {}", sentence.trim()));
    }
    None
}

/// Words that narrow a denial to everything EXCEPT the thing being destroyed.
const SCOPE_QUALIFIERS: &[&str] =
    &[" else", "other than", "outside", "apart from", "beyond", "besides", "except"];

fn normalise_for_match(s: &str) -> String {
    s.to_lowercase().replace(['’', '`', '*'], "'").replace('\'', "")
}

fn says_any(haystack: &str, needles: &[&str]) -> Option<String> {
    let norm = normalise_for_match(haystack);
    needles
        .iter()
        .find(|n| norm.contains(&n.replace('\'', "")))
        .map(|n| (*n).to_string())
}

/// THE CARD THAT ARGUED WITH ITSELF ON ONE SCREEN.
///
/// `a real ask`. The step was `git branch --list` piped into a Python
/// program that prints JSON. The card announced **"delete every file under a folder"** and told him
/// the set of files it destroys *"is not written down anywhere, so it cannot be checked before it
/// runs"*. Directly beneath, its own reviewer section — which had actually read the command — said
/// *"Nothing changes — it only reads and prints existing entries; no file, setting or money is
/// touched."*
///
/// The classifier bug that invented the delete is fixed separately. This guard is about the second
/// failure, which is independent of it and worse: **the card was allowed to ship saying both things.**
/// Whichever half he believed, the other one was on the same screen calling him wrong, and a safety
/// surface that argues with itself teaches the reader to stop reading it.
///
/// # What is and is not caught
///
/// The spec is explicit that *"the disagreement between voices 2 and 4 is the
/// most valuable thing on the card"* — the agent claiming one thing and the
/// investigation finding another is exactly what the reader is owed. So this
/// guard does NOT fire on a disagreement between the voices. It fires only when
/// the card's OWN HEADLINE AND GATING REASON — the parts written in the code's
/// voice, which the reader takes as settled fact — assert a destruction that
/// the card's own reviewer evidence says does not happen.
///
/// A card may still report the conflict; it simply may not lead with one side
/// of it as though it were established. The reader is told which is which.
pub fn self_contradiction_issue(prose: &CardProse, reviewer_reasoning: &str) -> Option<String> {
    // The code's OWN voice. `work_context` is deliberately excluded: that is
    // where the voices live, and a voice reporting the conflict is the
    // behaviour this guard is protecting, not the behaviour it is catching.
    let asserted = [prose.headline.as_str(), prose.why_gated.as_str()].join(" ");
    let claim = says_any(&asserted, DESTRUCTION_ASSERTIONS)?;
    let finding = finds_nothing_destroyed(reviewer_reasoning)?;
    Some(format!(
        "the card's headline states \"{claim}\" as settled fact, and the reviewer that \
         actually read this step found the opposite (\"{finding}\"). A card cannot assert \
         both on one screen — whichever half the reader believes, the other is calling \
         them wrong. Lead with what was VERIFIED, and if the automatic pre-check \
         disagrees, say so inside the reviewer's section as a flag that was not confirmed"
    ))
}

// ─────────────────────────────────────────────────────────────────────────────
// THE REVIEWER'S SECTION CARRIES THE REVIEWER'S STANCE
// ─────────────────────────────────────────────────────────────────────────────

/// Phrases in which a card tells the reader THE REVIEWER IS RAISING SOMETHING.
///
/// Deliberately the ACT of raising a concern, never a risk fact. A reviewer that
/// approved may still say a delete cannot be undone — that is a verified
/// consequence and must stay easy to write. What it may not do is tell the
/// reader it objected when it did not.
const REVIEWER_ALARM_ATTRIBUTIONS: &[&str] = &[
    "worth flagging",
    "worth raising",
    "worth questioning",
    "worth challenging",
    "flagging this",
    "i am flagging",
    "im flagging",
    "i would flag",
    "id flag",
    "raises a concern",
    "raised a concern",
    "recommend against",
    "advise against",
    "i object",
    "my objection",
];

/// Words that FLIP the phrase in front of them.
///
/// Added after independent review: the first cut matched fixed phrases and did not understand "not",
/// so the most natural sentence an approving reviewer can write — *"Nothing here raises a concern"* —
/// was rejected for saying the opposite of what it says. A guard that rejects honest cards burns the
/// writer's 90-minute budget and can floor the card into the assessment-failed path, which is worse
/// than the defect it prevents.
const NEGATORS: &[&str] = &[
    "no", "not", "nothing", "never", "none", "nor", "cannot", "cant", "dont", "doesnt",
    "didnt", "isnt", "wasnt", "arent", "werent", "wouldnt", "couldnt", "hasnt", "havent",
];

/// How many words in front of a phrase a negator may sit and still govern it.
///
/// Small on purpose. A negator far from the phrase usually governs a different
/// clause, and reading it as governing this one would suppress a REAL alarm —
/// the live defect was *"It also doesn't match the read-only task … — an
/// unrelated, unexplained deletion worth flagging"*, where a sentence-wide
/// reading of that "doesn't" would have let the whole thing through.
const NEGATOR_WINDOW: usize = 6;

/// Names another party whose claim the reviewer might be REPORTING.
///
/// A MENTION of one of these is not an attribution — see [`attributed_elsewhere`].
const OTHER_PARTY_MARKERS: &[&str] = &[
    "claude", "the agent", "pre-check", "precheck", "automatic safety check",
    "the classifier",
];

/// Verbs that turn a mention into a REPORT of somebody else's words.
const REPORTING_VERBS: &[&str] = &[
    "called", "calls", "claims", "claimed", "says", "said", "labelled", "labeled",
    "describes", "described", "reported", "reports", "insists", "states", "stated",
    "thinks", "flagged", "flags",
];

/// How far in front of the phrase a reporting verb may sit and still govern it.
const ATTRIBUTION_WINDOW: usize = 8;

/// Tokens that end the reporting verb's reach. A verb on the far side of one of
/// these governs a different object.
///
/// # The four connectors added (independent review of #584)
///
/// The first list stopped at the connectors the observed cards happened to use.
/// A reporting verb still bridged across ` so `, ` yet `, ` which ` and
/// ` because ` — so *"Claude says this is routine **so** it is worth flagging"*
/// read as a rebuttal and the alarm was never checked. Same defect as the
/// em-dash miss the review before it found: the list described the punctuation
/// that had been SEEN, not the grammar that ends a verb's reach.
///
/// These four cost neither rebuttal test, because a genuine rebuttal puts the
/// quoted claim IMMEDIATELY after the verb ("Claude called this worth
/// flagging"), with no connector in between at all.
///
/// # THE GENERAL FORM, because this file has now produced it TWICE
///
/// **A list that enumerates the punctuation or connectors OBSERVED in sample
/// cards, standing in for the grammar that actually governs, is a proxy
/// measurement.** It passes its tests because the tests are built from the same
/// samples, and it fails in production on the first sentence a model punctuates
/// differently — which is arbitrary between runs.
///
/// Both defects in this module were that:
///
/// * the clause splitter treated the live card's em-dash as a boundary, so the
///   guard caught THAT card and not the same sentence written with a comma;
/// * this list stopped at the connectors those cards used, so a reporting verb
///   bridged over ` so ` / ` yet ` / ` which ` / ` because `.
///
/// The distinction is CLOSED versus OPEN classes, and it matters — it is what
/// separates this list from the legitimate ones beside it. `NEGATORS` and
/// `REPORTING_VERBS` are enumerable FROM GRAMMAR and then sanity-checked against
/// samples, which is sound. "The punctuation these four cards happened to use"
/// can only ever be enumerated from the samples themselves, which is not.
///
/// So: **if the list can only be completed by looking at more samples, rather
/// than closed by asking what the grammar admits, it is measuring a proxy** —
/// and that judgement belongs in the grader tier, not here.
const ATTRIBUTION_BREAKS: &[&str] = &[
    ",", ";", " and ", " but ", " however ", " so ", " yet ", " which ", " because ",
];

/// An explicit RESERVATION: something the reviewer could not settle.
///
/// TIGHTENED after independent review. This list used to carry bare connectives ("but", "however",
/// "except"), so a trivial *"…but it runs quickly"* switched off the SAFETY-CRITICAL direction and
/// shipped a full all-clear over a step the reviewer had escalated. A connective is not a reservation;
/// only unsettled vocabulary is. Every entry here names something the reviewer could NOT establish.
const RESERVATION_MARKERS: &[&str] = &[
    "could not tell",
    "could not determine",
    "could not verify",
    "could not account",
    "could not settle",
    "could not establish",
    "couldnt tell",
    "couldnt determine",
    "couldnt verify",
    "couldnt account",
    "couldnt settle",
    "cannot tell",
    "cannot determine",
    "cant tell",
    "unable to",
    "not sure",
    "uncertain",
    "unresolved",
    "worth confirming",
];

/// What turns a calm phrase into a SCOPED one: "no concerns ABOUT the files".
///
/// # DO NOT try to fix the remaining misses with more phrases
///
/// A scoped all-clear beside a reservation still ships when the reservation is
/// TRIVIAL — *"no concerns about this deletion, but I could not tell how long it
/// will take"*. It is tempting to read that as a hole in this list, and it is
/// not: the misses reproduce identically with any set of prepositions, so the
/// preposition was never the mechanism.
///
/// What actually gets through is a scoped all-clear beside a trivially-unsettled
/// thing, and **no phrase list can separate a trivial reservation from a
/// material one, because the difference is semantics, not vocabulary.** Widening
/// this list, or the reservation list, buys nothing and costs attack surface —
/// which is exactly how the round-2 carve-outs introduced ten new misses.
///
/// That separation is already somebody's job, and it is written down in the
/// approval spec's division of labour: **the deterministic guard catches a
/// missing or misattributed voice; the grader tier judges whether what the
/// card says is RELEVANT.** A trivial reservation is a relevance defect. Send it
/// there.
const SCOPE_LEADS: &[&str] = &["about", "with", "regarding", "over", "on", "for", "in"];

/// Split into clauses on STRONG boundaries only.
///
/// Not on commas. Comma-splitting protects against a negator bleeding across a
/// boundary, but it costs more than it saves: it turns *"Nothing in here, as far
/// as I could tell, raises a concern"* into a bare "raises a concern" and
/// rejects an honest card.
fn clauses(norm: &str) -> Vec<String> {
    let mut out: Vec<String> = vec![norm.to_string()];
    for sep in [".", ";", "\n", "—", ":", " but ", " however ", " although ", " though "] {
        out = out
            .iter()
            .flat_map(|s| s.split(sep).map(str::to_string).collect::<Vec<_>>())
            .collect();
    }
    out
}

/// Is the text immediately in front of a phrase REPORTING somebody else's words?
///
/// # Why a mention is not an attribution (independent review)
///
/// The first cut asked only whether "claude" appeared anywhere earlier in the
/// clause. That disarmed the alarm check for the rest of the clause — and the
/// defect class **inherently mentions Claude**, because it is ABOUT a mismatch
/// with Claude's task. So the marker fired precisely on the thing the guard
/// exists to catch. Measured misses it produced:
///
/// * the live card with its em-dash written as a comma — NOT caught;
/// * *"This does not match what Claude was doing and is worth flagging"* — NOT caught;
/// * *"Claude says this is routine, and it is worth flagging"* — NOT caught.
///
/// **The em-dash one is the one that matters.** The original test passed only
/// because the observed card happened to use an em-dash, which is a clause
/// boundary, and a model's punctuation is arbitrary between runs. That made the
/// guard catch THE STRING THAT WAS OBSERVED rather than the defect — a check
/// measuring a proxy for the thing it claims to check.
///
/// A rebuttal ATTRIBUTES: *"Claude called this worth flagging"*. So a reporting
/// verb must bind the party to the phrase, within [`ATTRIBUTION_WINDOW`] words
/// and with no clause break between the verb and the phrase it governs. Then
/// "Claude was actually doing" and "Claude was doing" are not reports and both
/// fire, while a genuine rebuttal still passes.
fn attributed_elsewhere(before: &str) -> bool {
    for verb in REPORTING_VERBS {
        for (at, _) in before.match_indices(verb) {
            let after_verb = &before[at + verb.len()..];
            // The verb must govern THIS phrase, not an earlier object.
            if ATTRIBUTION_BREAKS.iter().any(|b| after_verb.contains(b)) {
                continue;
            }
            if after_verb.split_whitespace().count() > ATTRIBUTION_WINDOW {
                continue;
            }
            // And it must be somebody else's verb, not the reviewer's own.
            if OTHER_PARTY_MARKERS.iter().any(|m| before[..at].contains(m)) {
                return true;
            }
        }
    }
    false
}

/// The first phrase from `needles` that this text actually ASSERTS — not one it
/// negates, and not one it attributes to somebody else.
fn asserted_match(text: &str, needles: &[&str]) -> Option<String> {
    for clause in clauses(&normalise_for_match(text)) {
        for n in needles {
            let needle = n.replace('\'', "");
            for (at, _) in clause.match_indices(&needle) {
                let before = &clause[..at];
                if attributed_elsewhere(before) {
                    continue;
                }
                // Tokens strictly BEFORE the match, so a phrase that carries its
                // own negator ("no objection") is not read as negating itself.
                let governed = before
                    .split_whitespace()
                    .rev()
                    .take(NEGATOR_WINDOW)
                    .any(|w| NEGATORS.contains(&w));
                if governed {
                    continue;
                }
                return Some(needle);
            }
        }
    }
    None
}

/// A SCOPED all-clear beside an explicit reservation is an honest escalation.
///
/// The reviewer crate's `disclaimed_coverage` turns a sign-off carrying a
/// disclaimer INTO an escalation, and hands the card writer reasoning that is
/// literally an approval plus a reservation — *"I have no concerns about the
/// three placeholder files, but the same folder also holds a recovery snapshot
/// I could not account for"*. Rejecting that would tell the writer to say what
/// the reviewer could not settle "in its words" while rejecting the reviewer's
/// own words, which may never converge.
///
/// BOTH halves are required, so a BARE "raised no objection" over an escalation
/// still fires and the safety direction is not weakened.
fn scoped_all_clear_beside_a_reservation(text: &str, calm: &str) -> bool {
    let norm = normalise_for_match(text);
    if !RESERVATION_MARKERS.iter().any(|m| norm.contains(m)) {
        return false;
    }
    norm.match_indices(calm).any(|(at, _)| {
        let after = norm[at + calm.len()..].trim_start();
        SCOPE_LEADS.iter().any(|l| after.starts_with(&format!("{l} ")))
    })
}

/// Phrases in which a card tells the reader THE REVIEWER WAS CONTENT.
///
/// The safety-critical direction: a card that reports calm over a reviewer that
/// actually escalated walks a genuine warning straight past the reader.
const REVIEWER_CALM_ATTRIBUTIONS: &[&str] = &[
    "raised no objection",
    "no objection",
    "no concerns",
    "nothing to flag",
    "nothing of concern",
    "found nothing wrong",
    "was comfortable",
    "is comfortable",
    "no issues",
    "cleared it",
    "happy with",
];

/// THE CARD THAT FLAGGED SOMETHING ITS REVIEWER HAD NOT.
///
/// A live card, on `rm -rf` of a build-archive folder. Its reviewer section read:
///
/// > **The reviewer:** I confirmed the folder … isn't saved in the project's
/// > code history, so this can't be undone. **It also doesn't match the
/// > read-only task Claude was actually doing — an unrelated, unexplained
/// > deletion worth flagging.**
///
/// The reviewer had said no such thing. It APPROVED, and its own words were
/// *"You'd lose three near-empty leftovers that the build step recreates;
/// nothing you wrote by hand is in there."* Directly beneath, the card's verdict
/// line — which IS rendered from the reviewer's record — said *"The independent
/// reviewer looked at this and raised no objection of its own."* So the card
/// disagreed with itself on one screen, and the reader could not act on either
/// half.
///
/// # Why this is a TYPE-level invariant and not a prompt rule
///
/// [`ReviewerAttribution::reasoning`] is documented as *"the only place a
/// REMAINING CONCERN can honestly come from"* and nothing enforced it. The
/// verdict line is rendered from [`ReviewerAttribution::escalated`]; the
/// reviewer's SECTION was written free-hand by a model. Two renderings of one
/// stance, only one of them bound to the record — so they were always free to
/// disagree, and eventually did.
///
/// Both now read the SAME recorded stance, so the card cannot contradict itself
/// about what the reviewer thought. This is the same shape as the invented-ask
/// fix that preceded it: a finding may not be attributed to a party that did not
/// produce it.
///
/// # Both directions, because they fail differently
///
/// * **Alarm over an approval** wastes the reader's attention and trains them to
///   discount the reviewer — the observed defect.
/// * **Calm over an escalation** walks a real warning past them. Nothing caught
///   this before, and it is the dangerous one.
///
/// What is NOT caught, deliberately: the reviewer's section may still state any
/// risk, consequence or verified fact it likes. Only the reviewer's STANCE is
/// bound, because that is the half the record actually knows.
pub fn misattributed_reviewer_stance(
    reviewer_view: &str,
    reviewer: &ReviewerAttribution,
) -> Option<String> {
    if reviewer_view.trim().is_empty() {
        return None;
    }
    if reviewer.escalated() {
        let calm = asserted_match(reviewer_view, REVIEWER_CALM_ATTRIBUTIONS)?;
        // An approval SCOPED to part of the target, sitting beside an explicit
        // reservation, is what an honest disclaimed sign-off reads like. Both
        // halves required, so a bare all-clear still fires.
        if scoped_all_clear_beside_a_reservation(reviewer_view, &calm) {
            return None;
        }
        Some(format!(
            "the reviewer's section tells the reader the reviewer was content (\"{calm}\"), \
             and the reviewer ESCALATED this step — it asked for the owner's decision. The \
             card's own verdict line says so, so the card contradicts itself, and the half \
             the reader is most likely to believe is the reassuring one. Say what the \
             reviewer could not settle, in its words. If it was content about ONE part, say \
             which part and name the reservation alongside it"
        ))
    } else {
        let alarm = asserted_match(reviewer_view, REVIEWER_ALARM_ATTRIBUTIONS)?;
        Some(format!(
            "the reviewer's section tells the reader the reviewer is raising something \
             (\"{alarm}\"), and the reviewer RAISED NO OBJECTION — it approved this step. \
             The card's own verdict line says so, so the card contradicts itself on one \
             screen. A concern may only be attributed to the reviewer when the reviewer's \
             own findings carry it. State the risk as a plain fact if it is one — an \
             approving reviewer may still say a delete cannot be undone — and drop the \
             wording that says the reviewer objected"
        ))
    }
}

