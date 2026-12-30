//! `owlka-card-prose` — the card-prose ENGINE (T2 leaf).
//!
//! The merge of the old `tier3::card_writer` (the Sonnet grandma-prose WRITER)
//! and `rpc_engine::ask_store::prose` (the deterministic floor / shippability /
//! menu prose + the grade/regenerate loop). They were mutually dependent
//! modules (`card_writer` ↔ `prose`) — a legal intra-crate cycle but a forbidden
//! cross-crate one — so the T2 design MERGES them into this one crate, exposed as
//! two modules ([`card_writer`] + [`prose`]) so the old paths keep resolving.
//! This crate OWNS [`card_writer::WRITER_MODELS`].
//!
//! Deps: `owlka-vocab` (the `ContextBrief` struct + `now_iso`), `owlka-llm-spawn` (spawn + the
//! `which_claude` resolver seam), `owlka-card-grader` (the decidability judge),
//! `owlka-risk-classifier` (risk/blast text), `owlka-context-brief` (secret-VALUE redaction on the
//! LOCAL LOG surfaces only — the display scrubber crate was DELETED per the owner order, CLARITY-1).
//! It does NOT depend on `owlka-ask-store` (it touched the DB module only for `now_iso`, now in
//! vocab).

use std::path::PathBuf;
use std::sync::RwLock;

pub mod card_writer;
pub mod fetch;
/// EVERY NUMBER DESCRIBES THE PROPOSAL — a figure measured over the enclosing set may never be quoted
/// bare next to an action that touches only part of it.
pub mod figures;
/// WHAT THE CUSTOMER ASKED FOR — resolves the goal a gated action is serving, so the "Claude says"
/// voice states the mission rather than restating the command.
pub mod goal;
pub mod investigator;
pub mod prose;
/// WHAT REFUSING COSTS — computed from the action's own shape, so the "If you say no" voice appears
/// only when refusing leaves something broken, worse, or still running.
pub mod refusal_cost;
/// WHAT IS BEING MARKED AS REVIEWED — resolves the SUBJECT of a review-approval action from the
/// repository it names, so a card can say what is being approved instead of where it lives.
pub mod review_subject;
/// THE FOUR VOICES — named-slot card composition. A card is assembled from slots each filled by its
/// honest source, not from free prose the pipeline hopes contains the right things.
pub mod slots;
pub mod target_inspect;
/// TWO VOICES, AND NO WRITER (second architecture pass). The card is the agent's proposal and the
/// reviewer's verdict, rendered deterministically — the reviewer does the independent fact-finding,
/// and the owner sees only what it approved.
pub mod two_voice;
pub mod verdict_line;

/// THE SHARED JARGON LEXICON (round-8 fix C). Lives in `owlka-card-grader`
/// (the dependency arrow runs prose → grader, so the grader crate is the only
/// home both sides can reach); re-exported here so every WRITER prompt in this
/// crate — and any service crate — consumes the SAME single source the grader
/// grades against. See `owlka_card_grader::lexicon` for the rationale.
pub use owlka_card_grader::{canonical_gloss, lexicon_prompt_lines, JARGON_LEXICON};

/// The desktop-registered gate config-dir resolver (normally
/// `rpc_engine::terminal::gate_config_dir`, which knows the app-support
/// fallback). `None` until [`set_config_dir_resolver`] runs.
static CONFIG_DIR_RESOLVER: RwLock<Option<fn() -> Option<PathBuf>>> = RwLock::new(None);

/// Register the desktop's gate config-dir resolver so the engine's best-effort
/// training/failure logs land in the SAME dir the rest of the system
/// uses. Called once at app startup AND at the Gate-1 hook's `main`. Idempotent.
/// Unregistered (isolated tests / a bare caller) → [`gate_config_dir`] falls
/// back to `$OWLKA_GATE_CONFIG_DIR`, else `None` and every best-effort log
/// write is SKIPPED (GC-13 pollution fence — there is deliberately no
/// `$CLAUDE_CONFIG_DIR` / `~/.claude` fallback; see `prose::dataset_log_path`).
pub fn set_config_dir_resolver(f: fn() -> Option<PathBuf>) {
    if let Ok(mut g) = CONFIG_DIR_RESOLVER.write() {
        *g = Some(f);
    }
}

/// Resolve the gate config dir for the engine's best-effort logs. Prefers the
/// desktop-registered resolver (see [`set_config_dir_resolver`]); else
/// `$OWLKA_GATE_CONFIG_DIR`; else `None` (the write is then skipped — GC-13
/// pollution fence). Replaces the old
/// `rpc_engine::terminal::gate_config_dir` edge so this leaf never depends on
/// the desktop crate.
pub(crate) fn gate_config_dir() -> Option<PathBuf> {
    if let Ok(g) = CONFIG_DIR_RESOLVER.read() {
        if let Some(f) = *g {
            if let Some(p) = f() {
                return Some(p);
            }
        }
    }
    if let Some(p) = std::env::var_os("OWLKA_GATE_CONFIG_DIR") {
        let p = PathBuf::from(p);
        if !p.as_os_str().is_empty() {
            return Some(p);
        }
    }
    None
}

// Every test binary runs against a throwaway $HOME, never the real one (see owlka-test-home).
