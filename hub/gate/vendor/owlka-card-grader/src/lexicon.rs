//! THE SHARED JARGON LEXICON (round-8 convergence).
//!
//! ONE canonical term → meaning-level-gloss list, consumed by BOTH sides of the
//! card pipeline:
//!   * every WRITER prompt (permission thin writer, TIER-A investigator,
//!     decision/menu writer) enumerates it so a draft can gloss any term the
//!     grader might flag IN ONE SHOT;
//!   * the GRADER prompt grades against the SAME list, so writer and judge share
//!     one jargon standard.
//!
//! WHY (fresh-20 round-7, seeds #5/#19): the writer prompt only enumerated the
//! MECHANICAL guard's terms ("commit", "reset", …) while the Sonnet grader
//! applied its own broader jargon standard — so drafts died in gloss
//! whack-a-mole: fix "reset", get rejected for "commit", fix that, get rejected
//! for "force-push"; #19 exhausted on the bare word "repos", which no prompt had
//! ever named. One shared lexicon ends the mole-hunt: the writer sees every term
//! the grader will hold it to, WITH the canonical gloss to use.
//!
//! GLOSSES ARE MEANING-LEVEL, never acronym expansions (model answer: "CI (the automatic checks that
//! run when code changes)", NEVER "CI (continuous integration)"). Terms OUTSIDE this list are judged
//! by the same meaning-level standard (bare hard jargon fails; explained-by-what-it- does passes) —
//! the list is the shared floor, not a ceiling.
//!
//! HOME: this crate (not `owlka-card-prose`) because the dependency arrow runs
//! prose → grader; `owlka-card-prose` RE-EXPORTS it so every writer consumes the
//! same single source.

/// The shared term → canonical-short-gloss pairs. Display form first (how the
/// prompt shows the term), gloss second. Matching in guards/tests is
/// case-insensitive on the term.
pub const JARGON_LEXICON: &[(&str, &str)] = &[
    ("commit", "a saved snapshot of the code"),
    ("reset", "moving the code back to an earlier saved state"),
    ("branch", "a separate line of work on the code"),
    ("force-push", "overwriting the copy stored online with this one"),
    ("merge", "folding one set of changes into another"),
    ("repo", "a project's code folder"),
    ("repos", "the projects' code folders"),
    ("repository", "a project's code folder"),
    ("CI", "the automatic checks that run when code changes"),
    ("pull request", "a proposed change ready for review"),
    ("API", "the doorway one program uses to talk to another"),
    ("server", "another computer this computer talks to"),
    ("remote", "the copy of the code stored online"),
    ("script", "a small file of saved commands"),
    ("config", "the settings that control how something runs"),
    ("cache", "saved copies kept only to make things faster"),
    ("dependency", "another piece of software this project needs to run"),
    ("build", "turning the code into the runnable app"),
    ("deploy", "putting a new version live"),
    ("rebase", "re-applying changes on top of a newer version"),
    ("stash", "setting changes aside to bring back later"),
    ("reflog", "the private history of recent code states"),
    ("daemon", "a background program that runs on its own"),
    ("stdout", "the text a program prints while it runs"),
    ("stderr", "the error text a program prints while it runs"),
];

/// Render the lexicon as one prompt block: `term — gloss; term — gloss; …`.
/// Shared verbatim by the writer prompts and the grader prompt so both sides
/// read the identical standard.
pub fn lexicon_prompt_lines() -> String {
    JARGON_LEXICON
        .iter()
        .map(|(term, gloss)| format!("{term} — {gloss}"))
        .collect::<Vec<_>>()
        .join("; ")
}

/// Look up the canonical gloss for a term (case-insensitive). `None` for a term
/// outside the lexicon (judged by the meaning-level standard instead).
pub fn canonical_gloss(term: &str) -> Option<&'static str> {
    JARGON_LEXICON
        .iter()
        .find(|(t, _)| t.eq_ignore_ascii_case(term))
        .map(|(_, g)| *g)
}

