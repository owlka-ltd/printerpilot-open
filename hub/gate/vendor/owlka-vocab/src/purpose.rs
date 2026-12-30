//! THE UNRECORDED-PURPOSE CONTRACT — one statement, three prompts.
//!
//! # The deadlock this exists to break
//!
//! When no standing request is captured for a session, two independent layers
//! gave the card writer opposite orders, and neither layer could see the other.
//!
//! * The composer's slot guard (`owlka_card_prose::slots`) REJECTS a "Claude
//!   says" voice that neither states the purpose nor admits it is unclear. Its
//!   hint told the writer: *"Say plainly that the purpose is not clear."*
//! * The card grader then FAILED the card for saying exactly that — as *"an
//!   account of what the assistant did earlier, an apology or a confession"*,
//!   or as an *"unactionable hedge"*.
//!
//! A draft could satisfy one or the other and never both. Measured, the last day permission cards were
//! delivered: every one of the 8 delivered permission cards ran the full three substantive rounds and
//! then shipped down the ranked path, and **12 of those 24 rejections were this one objection**,
//! repeated up to three times on a single card. The loop was not converging slowly; it could not
//! converge at all.
//!
//! The reader paid for it. One card reached the owner's phone opening with and carried, as its second
//! paragraph, the ranking round's note
//!
//! # Why it lives here
//!
//! Neither layer was wrong on its own terms. A card must not invent a goal, and
//! a card must not be a confession. What was missing was a SHAPE that satisfies
//! both, stated ONCE — so the guard demands it, and the grader is told to accept
//! it, from the same bytes. Two hand-written paragraphs that agree today are two
//! paragraphs that drift, and this crate exists precisely so a rule is "coupled
//! by a constant rather than by having been typed the same way twice".

/// THE SHAPE, stated once and embedded verbatim in every prompt that has an
/// opinion about it.
///
/// Read it as a definition, not as advice: this is what a compliant
/// unrecorded-purpose clause IS. The composer guard demands this; the card
/// grader and the ranking round are told to accept this. Change it here and all
/// three move together — which is the entire point, and is pinned by tests in
/// both consuming crates.
pub const UNRECORDED_PURPOSE_CONTRACT: &str = "\
When nothing the customer asked for was captured, the card must still say why \
the step is happening. It states Claude's OWN reason if Claude gave one, and it \
carries ONE short clause recording that the session does not show what the \
customer asked for. That clause is a fact about the RECORD, not a confession \
about the assistant: \"nothing in this session records what this was for\" — \
never \"I couldn't find\", never \"I'm not sure why I'm doing this\", and never \
an apology. It does NOT open the card: the card opens with what the step does \
to the reader's machine, and the clause sits after that.";

/// The phrasings that SATISFY the contract, so the guard that DEMANDS this shape
/// also ACCEPTS it.
///
/// # This list exists because the first cut inverted the deadlock instead of breaking it
///
/// The composer's acceptance predicate (`UNCLEAR_PURPOSE_ADMISSIONS` in `owlka_card_prose::slots`) is
/// a "not clear"/"could not"/"couldn't" family. The contract above BANS "I couldn't find" and MANDATES
/// a record-framed clause — so a writer copying the exemplar verbatim was handed the rejection hint
/// straight back, and the only phrasings the guard accepted were the ones the judges were now told to
/// reject. An independent review measured it: `admits_unclear_purpose("nothing in this session records
/// what this was for") == false`.
///
/// The acceptance list is therefore extended FROM HERE rather than maintained
/// beside the contract. It is deliberately a family, not the single exemplar:
/// the guard's job is to catch a card that admitted nothing, never to police
/// wording, and a one-string match would be the non-convergence trap this
/// pipeline has already paid for twice.
/// # IT IS THE SESSION-RECORD FAMILY ONLY, AND THAT IS NOT FUSSINESS
///
/// A first cut also listed "no request from you" and "nothing you asked for explains". Both matched
/// the CARD THE OWNER CALLED CRAP — — so widening the acceptance family quietly re-admitted the exact
/// confession `a_step_with_a_stated_purpose_must_say_what_it_is_for` exists to reject. That test
/// caught it. The family is therefore restricted to the shape the contract actually teaches: THE
/// SESSION DOES NOT RECORD. It says something about the record; the phrases removed say something
/// about the assistant's difficulty, which is the confession this whole rule exists to keep off the
/// card.
pub const RECORD_FRAMED_ADMISSIONS: &[&str] = &[
    "nothing in this session records",
    "nothing in the session records",
    "this session does not record",
    "this session doesn't record",
    "the session does not record",
    "the session doesn't record",
    "nothing recorded in this session",
    "no record in this session",
];

/// What the composer's slot guard tells the writer when the voice neither
/// states a purpose nor admits one is missing.
///
/// The old hint stopped at "say plainly that the purpose is not clear", which
/// is true and unsatisfiable — it named the requirement and left the writer to
/// guess a shape, and every shape it guessed the grader then failed.
pub fn guard_hint() -> String {
    format!(
        "The 'Claude says' section does not say what this is FOR, and neither a \
         standing request nor a stated reason could be found to explain it. \
         {UNRECORDED_PURPOSE_CONTRACT} Never invent a goal."
    )
}

/// What the card grader and the ranking round are told, so that the clause the
/// composer MANDATES is not the clause they reject.
///
/// It carves out of two named rules and no more. It does not soften either of
/// them for anything else: an actual confession, an actual apology, and an
/// actual unweighable hedge all still fail, and a clause that swallows the card
/// still fails. What it removes is the case where a card was rejected for
/// obeying its own composer.
pub fn judge_carve_out() -> String {
    format!(
        "THE UNRECORDED-PURPOSE CLAUSE, WHEN A CARD CARRIES ONE, IS NOT A \
         CONFESSION.\n\
         This applies ONLY to a card that says the session does not record what \
         the customer asked for. Most cards state a purpose and carry no such \
         clause; nothing here requires one, and a card that states its purpose \
         plainly needs no admission and must not be failed for omitting one.\n\
         {UNRECORDED_PURPOSE_CONTRACT}\n\
         When a card DOES carry a clause of that shape, the card composer \
         required it — it rejects such a card without one. Do NOT fail that \
         clause as an account of the assistant, as an apology, or as an \
         unactionable hedge; those rules do not reach it. DO still fail it when \
         it opens the card, when it runs longer than one clause, when it \
         apologises, or when it stands in place of saying what the step \
         actually does."
    )
}

