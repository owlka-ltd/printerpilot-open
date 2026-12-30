//! `owlka-classifier` — the PERMISSION-TIER classifier (T2 leaf).
//!
//! A Rust port of the private tooling `tier_classifier.py`: `classify_with_trust`,
//! `classify`, and the `Tier`/`Verdict` types, over the regex tables in
//! [`patterns`]. Distinct from `owlka-risk-classifier` (the card risk/blast/
//! text engine) — this answers "which permission tier (T1..T4)?" for the
//! PreToolUse gate.
//!
//! Dep: `owlka-vocab` only (for the `Trust` workspace-provenance enum, which
//! `classifier` consumes and re-exports). It is a LEAF, not folded into the
//! pre-judge service, because non-approval callers (`server.rs` badge/tier
//! telemetry, `workspace_trust.rs`) use it directly.

pub mod classifier;
pub(crate) mod interpreter_delete;
pub mod patterns;

pub use classifier::{
    classify, classify_with_trust, command_family_hint, command_is_read_only,
    command_is_read_only_including_ssh, Tier, Trust, Verdict,
};

// Every test binary runs against a throwaway $HOME, never the real one (see owlka-test-home).
