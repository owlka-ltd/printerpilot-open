//! THE VOICES A PERMISSION CARD IS COMPOSED FROM — the ONE list.
//!
//! # Why this list lives in `owlka-vocab` and not next to the composer
//!
//! The composer ([`owlka_card_prose::slots`]) and the card GRADER
//! ([`owlka_card_grader`]) both have to agree about which voices a card has:
//! one produces them, the other fails a card for getting them wrong. They
//! cannot share a list from either side — `owlka-card-prose` depends on
//! `owlka-card-grader`, so the grader can never read the composer's list. Each
//! therefore kept its own copy, and the copies drifted.
//!
//! **The drift that produced this module (found, live).** A third voice, *"Owlka checked …"*, was
//! RETIRED (#567: *"a second voice covering for [the reviewer] is not a design"*). The retirement was
//! done in the parser, the assembler, the label list and the composer's guards. It was **not** done in
//! the grader, whose rubric went on telling the judge that a card is assembled from *"what Claude says
//! …, what the independent reviewer thought, **what Owlka verified for itself**, and … what saying no
//! would cost"*, and to FAIL a card that blurs them.
//!
//! So the writer could not win. Emitting the retired voice is a DETERMINISTIC REJECT
//! ([`owlka_card_prose::slots::slot_defects`] refuses a body carrying the retired label); omitting it
//! leaves the grader looking for a section that is not there. That is the same shape as the defect the
//! composer's own module documents — both card authors were told to fill a key the parser does not
//! read — and it is the same cure: **there is exactly ONE list, and every consumer is BUILT from it**,
//! so a voice somebody grades is a voice somebody produces, by construction rather than by inspection.
//!
//! `owlka-vocab` is the only place both sides can reach: it is a zero-workspace-
//! dependency leaf that `owlka-card-prose` and `owlka-card-grader` already both
//! depend on, so putting the list here cannot cycle.
//!
//! # There is no count in any name here
//!
//! The retired block was called "THE FOUR VOICES" and there were three. A name
//! that counts a list that can change is wrong the moment the list changes, and
//! it is wrong SILENTLY. The heading is [`VOICES_HEADING`] and the count, where
//! anything needs one, is `CARD_VOICES.len()`.

/// WHICH FORM OF CARD IS BEING WRITTEN AND GRADED — the ONE value both sides read.
///
/// # Why this exists (the decision-card floor)
///
/// The writer already varied its contract by form: a permission card composed
/// from [`CARD_VOICES`] is told "you are writing separate sections", and a
/// decision/menu card or a native terminal prompt is told "one flowing
/// paragraph, no headings, no sections". the approval spec VOICES-1 §SCOPE is
/// explicit about it: *"Permission cards only. Release briefs and decision/menu
/// cards share the writer, have no reviewer and no requesting agent to quote,
/// and keep the free-prose contract."*
///
/// **The GRADER did not vary.** It folded the voices rubric into every grade, so a decision card —
/// contractually free prose, with no reviewer and no requesting agent to quote — was failed for not
/// carrying voices it is forbidden to write. Measured on this scenario the day it was fixed: the real
/// Tier-B menu writer's draft, graded ten times through the shipping grader, FAILED ten times out of
/// ten, every reason naming the missing `**The reviewer:**` voice, and four also naming the fact that
/// the card offers a choice rather than a single approve-or-refuse action. The loop can only then
/// exhaust to the deterministic floor — the generic card the user switched approval cards off over.
///
/// It is TWO independent properties, not one, and collapsing them was part of
/// the defect:
///
///   * SHAPE — voices or one paragraph. A native terminal prompt is a permission
///     question written as free prose, so shape does not follow kind.
///   * KIND — is the reader approving an ACTION, or choosing between OPTIONS?
///     A decision card runs nothing until they pick, so a rubric demanding "what
///     could go wrong" pushes its writer to invent a risk that does not exist.
///
/// The three variants below are the three combinations that actually ship. The
/// writer derives this value from the same fields that pick its own prompt, and
/// hands it to the grader, so the two cannot drift apart the way they did here.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CardForm {
    /// A permission card composed from [`CARD_VOICES`] — the tier-3/tier-4
    /// gated-action path, and the only slotted form.
    SlottedPermission,
    /// A permission question written as ONE paragraph: the native terminal
    /// prompt path, which has no reviewer and no slot entitlement.
    FreeProsePermission,
    /// A decision / menu card: one paragraph, a choice between real options,
    /// and nothing runs or changes until the person picks.
    FreeProseDecision,
}

impl CardForm {
    /// True only for the form composed from labelled voices. The grader asks
    /// this before it demands a single labelled section.
    pub fn is_slotted(self) -> bool {
        matches!(self, CardForm::SlottedPermission)
    }

    /// True when the reader is choosing between options rather than approving
    /// or refusing one action.
    pub fn is_decision(self) -> bool {
        matches!(self, CardForm::FreeProseDecision)
    }
}

/// One voice on a permission card: the code-owned label it renders behind, and
/// a plain-English statement of WHOSE words ride in it — the thing the grader
/// needs in order to fault a card that blurs one voice into another.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CardVoice {
    /// The code-owned label. The composer stamps it; the parser reads it back;
    /// the writer never supplies it.
    pub label: &'static str,
    /// Whose words these are, for the grader's rubric.
    pub whose: &'static str,
}

/// Voice 1 — the requesting agent's own claim about why.
pub const LABEL_AGENT: &str = "**Claude says:**";
/// Voice 2 — the independent reviewer's view, and any concern that remains.
pub const LABEL_REVIEWER: &str = "**The reviewer:**";
/// Voice 3 — the cost of refusing, present only when refusing costs something.
pub const LABEL_REFUSE: &str = "**If you say no:**";

/// RETIRED. Owlka's own separate check was a third party covering for a reviewer that had declined to
/// look at what it was approving; the independent fact-finding moved INTO the reviewer, where it
/// belonged.
///
/// The constant survives so a body still carrying it is REJECTED with an
/// explanation rather than silently reparsed — and so a guard can assert that
/// no prompt anywhere still asks for it.
pub const RETIRED_LABEL_OWLKA: &str = "**Owlka checked:**";

/// Every retired voice label. A prompt naming one of these is a drift bug.
pub const RETIRED_VOICE_LABELS: &[&str] = &[RETIRED_LABEL_OWLKA];

/// The retired voices as a PROMPT WOULD SPELL THEM — plain English, no
/// asterisks, no colon, any case.
///
/// # A source check pins the spelling, not the effect (independent review)
///
/// The first guard asserted only [`RETIRED_VOICE_LABELS`], i.e. the exact
/// `**Owlka checked:**` label. The grader's own preamble went on telling the
/// judge, a hundred lines below the generated block, that a card has *"four
/// LABELLED sections (what Claude says, the reviewer, what Owlka checked, what
/// saying no costs)"* — bare words, matching no asterisk-and-colon label. So the
/// prompt said "these are ALL of the voices" and named three, then named four
/// including the retired one, and a test called
/// `grader_names_every_live_voice_and_no_retired_one` passed over it.
///
/// Two more prompts had the same text and the same free pass. Matching on the
/// LABEL was checking how the composer writes it; what a prompt does is DESCRIBE
/// it. Both have to be caught, so this list is the phrases, matched
/// case-insensitively over the whole prompt.
pub const RETIRED_VOICE_PHRASES: &[&str] = &["owlka checked", "owlka verified"];

/// The live voice labels as a prompt-ready inline list ("what Claude says, the
/// reviewer, what saying no costs"), generated so a paragraph that ENUMERATES
/// the voices in prose moves with the list too — not just the rubric block.
pub fn voices_inline_list() -> String {
    let names: Vec<&str> = CARD_VOICES
        .iter()
        .map(|v| v.label.trim_matches('*').trim_end_matches(':'))
        .collect();
    names.join(", ")
}

/// The heading the grader's rubric block carries. Deliberately carries NO
/// count — see the module docs.
pub const VOICES_HEADING: &str = "THE VOICES — WHOSE WORDS ARE THESE";

/// THE VOICES, in render order. The ONE list: the composer's labels and the
/// grader's rubric are both built from it.
pub const CARD_VOICES: &[CardVoice] = &[
    CardVoice {
        label: LABEL_AGENT,
        whose: "what Claude says it is doing and why — its own claim, never a verified fact",
    },
    CardVoice {
        label: LABEL_REVIEWER,
        whose: "what the independent reviewer VERIFIED about the real target, its verdict, \
                and any concern it still has",
    },
    CardVoice {
        label: LABEL_REFUSE,
        whose: "what saying no would cost — present ONLY when refusing genuinely costs \
                something, and absent otherwise",
    },
];

/// The rubric lines naming every live voice, one per line, for a prompt.
/// Generated, so a voice added or retired reaches the grader without anyone
/// remembering to edit a paragraph.
pub fn voices_rubric_lines() -> String {
    CARD_VOICES
        .iter()
        .map(|v| format!("  * {} — {}", v.label, v.whose))
        .collect::<Vec<_>>()
        .join("\n")
}

