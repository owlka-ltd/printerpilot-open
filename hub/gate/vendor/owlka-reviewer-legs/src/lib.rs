//! `owlka-reviewer-legs` — the T4 reviewer-LEG subtree (T2 leaf).
//!
//! Rust port of `t4_reviewer.py`: `run_legs` spawns the independent reviewer
//! legs (Claude via subscription, Gemini/GPT via API) in parallel and the
//! aggregator combines their leg-level verdicts. This crate owns the leg
//! machinery — `ask_block`, `keys`, `patterns`, `prompt`, `reviewer`, `throttle`
//! — plus its reviewer-model catalog.
//!
//! The leg-level verdict is named [`LegVerdict`] (renamed from the old
//! `ReviewerVerdict`, T2 design) so a consumer mapping legs onto the contract's
//! aggregate `ReviewerVerdict` cannot accidentally import the wrong type.
//!
//! Deps: `owlka-llm-spawn` (the `which_claude` resolver + env-strip for the
//! subscription Claude leg) and `owlka-classifier` (the shared `BANNED_ASK_TERMS`
//! jargon list that `patterns` layers the T4 extras on top of). It is a LEAF, not
//! a service: the desktop's `deploy.rs` GATE-1 carve-out composes the same legs
//! into a per-diff quorum — a composition boundary, never a second judge.

pub mod ask_block;
pub mod consent;
pub mod health;
pub mod keys;
pub mod patterns;
pub mod prompt;
pub mod reviewer;
pub mod throttle;

pub use reviewer::{
    aggregate, command_hash, parse_verdict_and_block, review, review_with_context, run_legs,
    run_legs_with_timeout, consented_legs, LegVerdict, ReviewerLeg, ReviewerResult, Tier4Decision,
};

// Every test binary runs against a throwaway $HOME, never the real one (see owlka-test-home).
