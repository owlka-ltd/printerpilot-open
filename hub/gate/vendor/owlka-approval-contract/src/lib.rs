//! The approval-pipeline CONTRACT: the data types that flow between stages, and
//! one trait per logical service. No logic lives here — only the shapes.
//!
//! Read this file alongside the approval spec. Every type/trait carries the spec
//! clause it serves in its doc comment.

use std::path::PathBuf;

use serde_json::Value;

// ── Bridged-in existing types (do NOT re-invent) ─────────────────────────────

/// Workspace trust by provenance. Sourced from the `owlka-vocab` leaf so the
/// pipeline, the classifier, and non-approval `workspace_trust` agree on the same
/// three-valued axis (`Own`/`Untrusted`/`Unknown`) AND the contract stays a pure
/// leaf (CONTRACT CHANGE B).
pub use owlka_vocab::Trust;

/// The bounded, secret-scrubbed "last 5 turns" brief — the pure DATA struct from
/// `owlka-vocab`. The `fs`-touching BUILDER lives in `owlka-context-brief`, which
/// the contract MUST NOT be able to reach. The spec requires BOTH the reviewer
/// and the card writer be fed it (T4-3, Card content contract). (CONTRACT CHANGE B.)
pub use owlka_vocab::ContextBrief;
/// A connector send to other people. The types live in `owlka-vocab` so the loader crate and this
/// contract share one definition.
pub use owlka_vocab::connector_send::{
    BanLandsOn, ConnectorSendFacts, SendAssessment, SendTurn, MAX_APPROVED_SENDS,
};

/// The requesting agent's own plain-English "what I'm doing and why", carried
/// from the PreToolUse payload to the card writer as UNTRUSTED primary material.
/// The DATA types live in the `owlka-vocab` leaf because `owlka-card-prose`
/// (which builds the prompt) cannot see this crate; the `tool_input` READER
/// lives here, next to the only struct that has a `tool_input` to read.
pub use owlka_vocab::{AgentReason, AgentReasonSource, MAX_AGENT_REASON_CHARS};

/// The `tool_input` keys that can carry an agent-stated reason, in preference
/// order.
///
/// The three intent keys are pre-existing (they already drive
/// `owlka_risk_classifier`'s preferred headline); `description` is the Bash and
/// Agent tools' own field.
///
/// WHY THERE IS NO OWLKA-SPECIFIC KEY. A Claude Code tool schema declares `additionalProperties:
/// false`, so a tool call carrying an invented parameter is rejected by the harness BEFORE any
/// PreToolUse hook runs — the call fails with `InputValidationError: An unexpected parameter ... was
/// provided` and the action never reaches the gate at all. Verified directly against the live harness.
/// Inventing an `_owlka_reason` field would therefore have produced a channel that is not merely
/// usually-empty but structurally unreachable, so this reads the fields the harness actually delivers.
pub const AGENT_REASON_KEYS: &[(&str, AgentReasonSource)] = &[
    ("_reviewer_intent", AgentReasonSource::StatedIntent),
    ("reviewerPlainEnglish", AgentReasonSource::StatedIntent),
    ("reviewer_intent", AgentReasonSource::StatedIntent),
    ("description", AgentReasonSource::ToolDescription),
];

/// Pull the agent's stated reason out of a PreToolUse `tool_input`.
///
/// Returns `None` when no key carries usable text — the normal case, and the
/// case that must leave every downstream prompt byte-unchanged.
pub fn agent_stated_reason(tool_input: &Value) -> Option<AgentReason> {
    for (key, source) in AGENT_REASON_KEYS {
        if let Some(Value::String(v)) = tool_input.get(*key) {
            if let Some(r) = AgentReason::new(v, *source) {
                return Some(r);
            }
        }
    }
    None
}

/// [`agent_stated_reason`], falling back to the session's own last assistant
/// message when the tool has no channel for a reason at all.
///
/// # Why the fallback exists
///
/// [`AGENT_REASON_KEYS`] reaches `description`, which exists on `Bash` and `Agent` and on no other
/// tool. `Edit`, `Write`, `MultiEdit` and `NotebookEdit` therefore supply NO reason, ever — and since
/// the card's third voice was retired that left every file-edit card carrying the reviewer's residual
/// concern and nothing else. The owner was shown one at 07:51: an objection to a step the card never
/// described.
///
/// `recent_why` is the agent's last message before it reached for this step. It
/// is ALREADY in both card-authoring prompts inside the context block, so this
/// adds no information to any prompt — it adds an ATTRIBUTION, which is what
/// entitles the card to have a "Claude says" voice at all. Same untrusted class,
/// same fence, still reaching no stage that decides.
///
/// The weakest provenance wins last: an explicit intent key or a tool
/// `description` always beats it.
pub fn agent_stated_reason_or_session_why(
    tool_input: &Value,
    recent_why: &str,
) -> Option<AgentReason> {
    agent_stated_reason(tool_input)
        .or_else(|| AgentReason::new(recent_why, AgentReasonSource::SessionReasoning))
}

/// The `tool_input` key that carries a tool's LITERAL TARGET, per tool, with
/// the plain-English noun for it. A CLOSED TABLE on purpose: a tool nobody has
/// written a row for yields `None`, and the card then says plainly that it has
/// nothing to show rather than guessing at a field name.
///
/// Deliberately NOT `description`/`prompt`/`content` — those are the agent's
/// own words or the new file body, not a target the reader can check the card
/// against. The agent's words already have a home ([`AGENT_REASON_KEYS`]) and
/// are untrusted there.
pub const ACTION_LITERAL_KEYS: &[(&str, &str, &str)] = &[
    ("Edit", "file_path", "The file it will change"),
    ("MultiEdit", "file_path", "The file it will change"),
    ("Write", "file_path", "The file it will write"),
    ("NotebookEdit", "notebook_path", "The notebook it will change"),
    ("Read", "file_path", "The file it will read"),
    ("WebFetch", "url", "The address it will open"),
    ("Glob", "pattern", "The pattern it will search for"),
    ("Grep", "pattern", "The pattern it will search for"),
];

/// Render the LITERAL TARGET of a non-shell tool step as one plain line, for
/// [`PermissionCardInput::action_literal`].
///
/// Returns `None` for `Bash` (its literal is the command itself), for a tool
/// with no row in [`ACTION_LITERAL_KEYS`], and when the row's key is absent or
/// blank — every case where the honest answer is that there is nothing to show.
pub fn action_literal_for(tool: &str, tool_input: &Value) -> Option<String> {
    let (_, key, noun) = ACTION_LITERAL_KEYS.iter().find(|(t, _, _)| *t == tool)?;
    let v = tool_input.get(*key)?.as_str()?.trim();
    if v.is_empty() {
        return None;
    }
    Some(format!("{noun}: {v}"))
}

// ── Session shape ────────────────────────────────────────────────────────────

/// Which permission regime a session runs under.
///
/// RAW-1: a `RawTab` uses Claude's standard permissions framework — nothing is
/// auto-approved and a card is NEVER produced. Only an `OwlkaApp` session is
/// routed through the T4 judge/reviewer/card pipeline.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SessionKind {
    /// An Owlka app session (the long-pressed-tab "assisted"/"full auto" surface).
    OwlkaApp,
    /// A raw terminal tab. Claude-standard approvals; in-session responses only.
    RawTab,
}

/// The "more / modes" dropdown setting for an Owlka app session.
///
/// `Assisted` and `FullAuto` differ ONLY in what a reviewer-APPROVED action does
/// (`FullAuto` auto-runs it; `Assisted` still surfaces it). Per T4-4, neither
/// mode produces a *permission card* for anything except a reviewer ESCALATION,
/// and a reversible/read-only action (T4-1) is auto-approved with no card in
/// both. Catastrophic is auto-declined in both. See [`pipeline::decide`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SessionMode {
    Assisted,
    FullAuto,
}

/// Which independent reviewer back-ends are connected. Governs single vs triple
/// review (T4-3: "No ChatGPT/Gemini connected → SINGLE independent Claude
/// reviewer"). Claude is always available (the user's own subscription).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Connectors {
    pub gemini: bool,
    pub gpt: bool,
}

impl Connectors {
    /// True when the triple reviewer (Claude + Gemini + GPT) can run.
    pub fn triple_available(&self) -> bool {
        self.gemini && self.gpt
    }

    /// The ONE single-vs-triple decision (T4-3 + the user's reviewer-mode
    /// setting): triple runs only when the mode ALLOWS it AND both back-ends
    /// are connected. **Mode requests, availability disposes** — a mode of
    /// [`ReviewerMode::TripleWhenAvailable`] can never force triple ON when a
    /// connector is missing, and [`ReviewerMode::ForceSingle`] always wins even
    /// with everything connected. Lives on the contract so the reviewer service
    /// and the conformance suite share one implementation.
    pub fn effective_triple(&self, mode: ReviewerMode) -> bool {
        mode == ReviewerMode::TripleWhenAvailable && self.triple_available()
    }
}

/// The user-facing SINGLE-vs-TRIPLE reviewer mode (spec §T4 outcome 3:
/// "single OR triple reviewer (per the more/mode setting)").
///
/// This is the pure pipeline AXIS only. The persisted desktop setting
/// (`~/.claude/owlka_reviewer_mode.json`, the same store the iOS Modes screen
/// writes via the `set-mode` envelope) and its vocabulary mapping live with
/// the setting's owner — `owlka_desktop_lib::rpc_engine::modes::
/// pipeline_reviewer_mode()` — so the file format is defined in exactly one
/// module and this contract stays an I/O-free leaf.
///
/// THE DERIVED `Default` IS NOT THE SETTING'S FALLBACK (corrected). This text used to say an absent or
/// unreadable setting resolved to [`Self::TripleWhenAvailable`] via this `Default`. It no longer does:
/// `modes::pipeline_reviewer_mode()` resolves an unset file to whatever `modes::REVIEWER_DEFAULT` maps
/// to (today `single`), matching the deploy gate's fallback, because two readers of one file
/// disagreeing about what an unset file means was itself the bug.
///
/// This `Default` now means only "the ordinary mode" for FIXTURES that must
/// name a mode they are not testing. No production path resolves a setting
/// through it. Do not restore the old sentence: it would once again describe a
/// fallback that does not exist.
///
/// AND NOTE, because it is load-bearing for anyone reasoning about cost or review depth here: nothing
/// in production reads this enum to select legs. `owlka_approval_reviewer::select_legs` ignores its
/// context entirely and always returns exactly one Claude leg, and [`Connectors::effective_triple`]
/// has no production caller at all. The code-release review selects its own legs from
/// `modes::reviewer_mode()` in `deploy.rs`. So changing this axis changes no reviewer count anywhere
/// today.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum ReviewerMode {
    /// Run the triple reviewer whenever both back-ends are connected, else the
    /// single Claude reviewer (the pre-setting behaviour; the default).
    #[default]
    TripleWhenAvailable,
    /// The user explicitly chose single: run ONLY the independent Claude
    /// reviewer even when Gemini + GPT are both connected.
    ForceSingle,
}

/// Everything the pipeline needs to know about ONE action being judged.
///
/// This is the input to [`pipeline::decide`] and the "specific action + last 5
/// turns" the reviewer (T4-3) and card writer (Card content contract) are fed.
#[derive(Debug, Clone)]
pub struct ActionContext {
    /// The command-line "permissions kill switch" (anti-lockout). When `true`,
    /// the gate bypasses ALL approvals for emergency unblock — `decide` returns
    /// [`Decision::Bypassed`] before any pre-judge / reviewer / card logic runs
    /// (spec §"Standard Claude": "A 'permissions kill switch' (command-line
    /// on/off) bypasses ALL approvals for emergency unblock"). This is SEPARATE
    /// from the customer 4-position [`KillSwitchMode`], which never touches the
    /// approvals process.
    pub permissions_bypass: bool,
    /// Owlka-app vs raw-tab (RAW-1 routing).
    pub session_kind: SessionKind,
    /// Assisted vs full-auto.
    pub mode: SessionMode,
    /// Connected reviewer back-ends (single vs triple).
    pub connectors: Connectors,
    /// The user's single-vs-triple reviewer-mode setting. Combined with
    /// [`Self::connectors`] via [`Connectors::effective_triple`] — mode
    /// requests, availability disposes. Defaults to
    /// [`ReviewerMode::TripleWhenAvailable`] (the pre-setting behaviour).
    pub reviewer_mode: ReviewerMode,
    /// The Claude Code tool name ("Bash", "Edit", "Write", "Agent", …).
    pub tool: String,
    /// The shell command, when `tool == "Bash"`. `None` for non-Bash tools.
    pub command: Option<String>,
    /// The full tool input payload (mirrors the PreToolUse hook shape). Carries
    /// `file_path` for Edit/Write, etc.
    pub tool_input: Value,
    /// The working directory the action runs in.
    pub cwd: PathBuf,
    /// Provenance trust of the workspace the action touches.
    pub trust: Trust,
    /// The bounded, secret-scrubbed last-5-turns brief (the user's goal +
    /// Claude's immediate "why"). Fed to the reviewer AND the card writer.
    pub last_5_turns: ContextBrief,
    /// Opaque sentinel string forwarded from the hook (kept for parity with the
    /// existing classifier/reviewer entry points).
    pub sentinels: String,
    /// What the requesting agent said it was doing and why, in its own words, at
    /// the moment it asked. UNTRUSTED — see [`AgentReason`].
    ///
    /// **This field is CARD-WRITER MATERIAL ONLY.** It must never be read by the
    /// pre-judge, the classifier, the reviewer leg, or anything that decides an
    /// outcome: the whole point is that the model being gated wrote it, so a
    /// stated reason of "this is completely safe" must move nothing. The rule is
    /// mechanically enforced by
    /// `owlka_approval_pipeline::conformance::agent_reason_has_no_path_into_anything_that_decides`
    /// (a source scan of the judging crates) and by the behavioural pin
    /// `the_reviewer_prompt_is_byte_identical_with_and_without_an_agent_reason`.
    ///
    /// `None` is the NORMAL case — most spawns supply nothing, and absence must
    /// produce exactly the card that existed before this field did.
    pub agent_reason: Option<AgentReason>,
}


// ── Stage 1 output: computed facts + the pre-judge bucket ────────────────────

/// Plain-English reversibility verdict computed deterministically (no LLM).
#[derive(Debug, Clone, Default)]
pub struct Reversibility {
    /// True when the action can be undone with a simple revert / is read-only.
    pub reversible: bool,
    /// One-line plain-English basis ("This can be undone with a single revert.").
    pub basis: String,
}

/// Concrete git facts the pre-judge computes when the action is git-shaped. These
/// are the "computed concrete stakes" the card content contract demands (e.g.
/// whether any remote-only/unmerged work would actually be lost).
#[derive(Debug, Clone, Default)]
pub struct GitFacts {
    pub ahead: u32,
    pub behind: u32,
    /// True when the push/merge would be a clean fast-forward.
    pub fast_forward: bool,
    /// True when the target branch is already merged.
    pub branch_merged: bool,
    /// True when the action would actually drop unmerged / remote-only work.
    pub remote_only_work_would_be_lost: bool,
}

/// A deterministically PROVEN no-op (grading round 12, card #3: "It sounds like this action won't
/// actually do anything. If so then by definition it is safe, but also by definition it could be
/// declined with no consequences. Ideal outcome here would have been for this to be rejected as
/// unneeded before it reaches me."). Set ONLY when a read-only probe PROVED the action would change
/// nothing (e.g. every delete target confirmed absent at its literal, cwd-confirmed path). The gate
/// then resolves WITHOUT the customer: DENY back to the agent with [`Self::deny_reason`], plus a
/// record-only receipt ([`Self::receipt`]) in the decisions feed stating what was proven and that no
/// card was raised. STRICT BAR: literal paths only, absence verified deterministically, the no-op op
/// is the WHOLE command; any uncertainty (unconfirmed cwd, dynamic targets, compound command) leaves
/// this `None` and keeps today's behaviour.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProvenNoop {
    /// The plain-English deny reason handed back to the agent in-session
    /// ("nothing exists at that path — nothing to delete; re-check the target
    /// or skip this step").
    pub deny_reason: String,
    /// The record-only decisions-feed receipt: what was proven, and that the
    /// action was bounced without a card.
    pub receipt: String,
}

/// The deterministic facts the pre-judge stage produces. These travel forward to
/// the reviewer and, on escalation, into the permission card input.
///
/// GATE-1: a scary command pattern is recorded as [`Self::scary_hint`] — a HINT
/// fed forward to the reviewer, NEVER a route. Reversibility decides the bucket;
/// there is no command-family blacklist in front of the judge.
#[derive(Debug, Clone, Default)]
pub struct ComputedFacts {
    pub reversibility: Reversibility,
    /// Present only for git-shaped actions.
    pub git: Option<GitFacts>,
    /// A scary-looking command pattern, surfaced as context for the reviewer.
    /// `None` when nothing looked notable. This is advisory only (GATE-1).
    pub scary_hint: Option<String>,
    /// The resolved plain-English action label ("Save this project up to the
    /// server"). NEVER the raw command. Computed here so the card writer's input
    /// is complete upstream (a writer that lacks it is an upstream pipeline bug).
    pub resolved_action: String,
    /// The computed concrete stakes in plain English (repo + branch + what is
    /// overwritten + whether unmerged/remote-only work is lost). Drawn from
    /// [`Self::git`] / [`Self::reversibility`] when relevant.
    pub concrete_stakes: String,
    /// FULL-AUTO THRESHOLD: TRUE iff this action is a CARD-class catastrophe that must keep carding even
    /// under `full_auto` — publish/make-public, credential/secret exfil off the machine, printer
    /// emergency-stop / FIRMWARE_RESTART-class, or unjudgeable supply-chain pipe-to-shell. Under
    /// `full_auto` the pipeline auto-approves the entire needs-judgement middle EXCEPT when this flag is
    /// set (those still card). It is a NARROW deterministic predicate, NOT the whole safety-net: ordinary
    /// management ops (branch deletes, `gh pr merge`, `git push`, `gh auth` refresh) have it FALSE and
    /// auto-approve in full_auto. The deny-class catastrophes (`rm -rf` real path, force-push main) never
    /// reach the middle — they are [`PreJudgeBucket::AutoDecline`] regardless of this flag.
    pub catastrophe_card: bool,
    /// MANDATORY-REVIEWER class: TRUE iff this action is a third-party download-and-run (plain
    /// pipe-to-shell whose fetch is not provably first-party). This class goes to the REVIEWER LEG in
    /// EVERY mode — assisted AND full_auto — judged on LIKELIHOOD of safety (host reputation, whether the
    /// fetch fits the session's work, what the command does with the download). The reviewer approves
    /// likely-safe silently; only a genuinely suspicious/ambiguous case escalates to a card (with the
    /// computed pipe facts). It is NEVER the blanket full-auto auto-approve and NEVER a deterministic
    /// card. Deterministic predicate: `owlka_classifier::patterns::is_mandatory_review_command`. (The bar is
    /// whether the command is likely safe.)
    pub mandatory_review: bool,
    /// SAFETY-LAYER / SAFETY-NET floor (audit §4; MUST-FIX #2 triple review). TRUE iff the deterministic
    /// classifier returned a GATE-GOVERNING safety-net verdict. Note the narrowing, which a reviewer
    /// rightly flagged as drifting from this comment: it is NOT every `Verdict::safety_net`, it is exactly
    /// `Verdict::safety_net_class == SafetyNetClass::GateGoverning`, mapped in `owlka-approval-pre-judge`.
    /// That is the one place the policy question "which safety-net classes floor?" is answered, so the
    /// pipeline and the hook can both stay class-agnostic.
    ///
    /// IN (GateGoverning) — the small, justified set that must card in EVERY mode,
    /// never judged, never auto-allowed: a write/redirect into a file that controls
    /// the gate itself (`~/.claude/hooks/*.sh|py`, `.claude/settings*.json`, the
    /// ISOLATED `claude-config/settings*.json` that actually wires a gated session,
    /// the compiled `owlka-gate1-hook` sidecar, `~/.claude/owner_override`,
    /// `shared/hooks/*`, `shared/lib/*.py`,
    /// `/Library/Launch{Agents,Daemons}/*.plist`), arming or changing the owner
    /// break-glass by ANY verb, clearing the master kill switch, an unverifiable
    /// ssh/scp payload, and an unambiguous non-Bash send/publish tool.
    ///
    /// OUT — `SafetyNetClass::Provenance` (running or writing inside an untrusted
    /// workspace) keeps its existing routing rather than flooring, because
    /// workspace trust is still the location stand-in `TRUSTED_ROOTS` and flooring
    /// it would card ordinary file writes for every customer whose work lives
    /// outside two hardcoded folders. `SafetyNetClass::None` covers the plain
    /// third-party pipe-to-shell, which the owner ruled must be judged on
    /// likelihood; `mandatory_review` owns it and `catastrophe_card` owns its
    /// obfuscated sibling.
    ///
    /// WHY IT IS A FACT AND NOT JUST A TIER (the P0). The classifier has always set this flag, and its own
    /// doc comment said "the `safety_net` flag is what the hook keys on". Nothing on the gate path ever
    /// read it: `base_bucket` collapsed T3/T4 to `NeedsJudgement`, and under `full_auto` the
    /// needs-judgement middle auto-approves with no reviewer and no card. So every one of those rows —
    /// INCLUDING writing `~/.claude/settings.json` to delete the gate hook, and `touch
    /// ~/.claude/owner_override` to arm 24h of break-glass — was auto-approved silently, in BOTH modes.
    /// Surfacing the flag here, and floor-checking it in `pipeline::judge` BEFORE the bucket match
    /// (exactly like [`Self::catastrophe_card`]), is what makes the audit §4 safety net real rather than
    /// decorative.
    pub safety_net: bool,

    /// A gate-family file is being written, but the copy under edit is SOURCE INSIDE A WORKING COPY rather
    /// than the LIVE WIRING (full-auto policy split; `owlka_classifier::classifier::SafetyNetClass::
    /// GateGoverningSource`).
    ///
    /// WHY IT IS A SEPARATE FACT FROM [`Self::safety_net`]. The user's standing rule for full auto is that
    /// a card is justified only when the action is hard to undo AND reaches beyond his own machine, or it
    /// removes a safety control. Overwriting the INSTALLED `~/.claude/hooks/printer-safety-check.sh`
    /// removes a safety control, so it cards. Editing that hook's SOURCE in `~/code/<repo>/shared/hooks/`
    /// removes nothing: it is a tracked edit in his own working copy, one revert undoes it, and nothing
    /// behaves differently until a separate INSTALL action — which `safety_net` still catches. Keying the
    /// floor on the filename treated the two as one action, and that single conflation produced 54 of his
    /// cards in ten days.
    ///
    /// ROUTING: full auto AUTO-APPROVES it with no reviewer call. Assisted calls the reviewer and (issue
    /// #1025), a genuine `ReviewerDecision::Approve` now resolves to `JudgeOutcome:: ReviewerApproved`
    /// exactly like [`Self::catastrophe_card`]/ [`Self::safety_net`] — unless
    /// [`Self::is_fixed_catastrophe`] is also true, in which case it still cards. Before that date this
    /// was the last floor arm still discarding every reviewer verdict in assisted; see
    /// `owlka_approval_pipeline::judge`'s arm 2c comment for the incident. Never set at the same time as
    /// [`Self::safety_net`] — the classifier picks exactly one class per verdict.
    pub safety_net_source: bool,
    /// THE FIXED CATASTROPHE LIST. TRUE iff this action is one of exactly SEVEN classes: printer hard stop
    /// mid-print, a force-push that rewrites history on a shared/public ref
    /// (`owlka_decider4::Effect::SharedRefRewrite`), credential exfiltration (`SecretEgress`), credential
    /// erase / destroying the only copy (`OnlyCopyDestruction`), a rationed TestFlight/App-Store upload
    /// (`RationedSpend`), repository deletion (`RepositoryDeletion`), or clearing the bare MASTER kill
    /// switch (`owlka_classifier::classifier::is_master_kill_switch_clear` — not a decider4 effect; see
    /// below for why it is separate). Computed by the pre-judge REGARDLESS of
    /// `catastrophe_card`/`safety_net`/bucket — unlike the decider4 ruling used to shape the bucket
    /// itself, which is deliberately skipped for a floored action, this fact must still be knowable for
    /// one.
    ///
    /// THE SEVENTH MEMBER IS NOT RISK-AVERSION ADDED TO THE LIST — it is an
    /// existing, named, standing instruction: the kill-switch rule, HARD: "Claude
    /// NEVER trips or clears the MASTER switch on its own initiative." A
    /// reviewer Approve honouring a master-clear would let this gate silently
    /// override that rule on an LLM's one-shot say-so — a conflict between two
    /// of the owner's own instructions, resolved in favour of the older, more
    /// specific one. A GRANULAR switch clear (`kill_switch_owlka`, etc.) is
    /// NOT covered — only the bare master.
    ///
    /// CONSUMED by `owlka_approval_pipeline::judge`'s `CatastropheCard` / `SafetyNet` arms, and —, issue
    /// #1025 — its `SafetyNetSource` arm too: `verdict.decision == ReviewerDecision::Approve &&
    /// !facts.is_fixed_catastrophe` now resolves to `JudgeOutcome:: ReviewerApproved` instead of
    /// `EscalateCard`. Previously those two arms (and, until the same date's follow-up fix, all three)
    /// discarded every reviewer verdict unconditionally; three rounds of shape-by-shape floor patches were
    /// each followed by the next card where the reviewer had already approved or found no concern — an
    /// architectural defect (a floor overriding the reviewer), not a family of command shapes. This fact
    /// is the fix: `false` for everything the floor used to card regardless of the reviewer — INCLUDING
    /// gate-disarming writes (`owner_override`, hook scripts, `settings.json`), a granular kill-switch
    /// clear, a mutating/opaque remote ssh/scp, and untrusted- workspace exec. Those are DELIBERATELY off
    /// this list — the user's call, stated explicitly, not a gap: of 1,613 cards ever raised he approved
    /// 652 and declined zero, so the human-decision floor for those classes was buying caution nobody was
    /// using. `true` only for the seven members above.
    ///
    /// `false` for every action outside `catastrophe_card`/`safety_net` too
    /// (it is simply never consulted there) and `Default::default()` is
    /// `false`, the fail-safe direction if a future caller forgets to set it.
    pub is_fixed_catastrophe: bool,
    /// THE MONEY FLOOR, surfaced as a fact. `true` iff decider4 positively identified
    /// `owlka_decider4::Effect::MoneySpend` on this action — a charge on a card on file, distinct from
    /// [`Self::is_fixed_catastrophe`]'s `RationedSpend` member (a free, rationed resource like a
    /// TestFlight slot; the user's own words).
    ///
    /// CONSUMED by `owlka_approval_pipeline::judge`'s terminal `EscalateCard` arm: in
    /// `SessionMode::Assisted`, that arm now DENIES back to the producing agent (carrying the reviewer's
    /// concern + fix) instead of authoring a card, for every escalation EXCEPT this one — money is the one
    /// thing that still reaches the user as a card, unconditionally, whatever the reviewer concludes.
    /// `SessionMode::FullAuto` is untouched by any of this: those arms already card a genuine escalate in
    /// full auto too, and this fact plays no part in that path.
    ///
    /// Computed the same way [`Self::is_fixed_catastrophe`] is (from the same
    /// decider4 ruling, reusing it when one was already computed for this
    /// action rather than calling decider4 twice) — see that field's doc for
    /// why it must be knowable even for a floored action. `false` for
    /// everything else, and `Default::default()` is `false`, the fail-safe
    /// direction: an unrecognised action never silently claims the money
    /// floor's protection.
    pub is_money_spend: bool,
    /// A CONNECTOR SEND TO OTHER PEOPLE. `Some` only for a tool a connector DECLARES as an outbound send
    /// (a message, an email, a public post or reply): see `owlka_vocab::connector_send` for the order and
    /// its narrow scope. `None` for everything else, including every read on a connector, and
    /// `Default::default()` is `None`.
    ///
    /// CONSUMED by `owlka_approval_pipeline::connector_send`, which routes it
    /// ahead of every other judged arm: the reviewer always runs, an Approve
    /// sends, and anything else is denied back to the producing agent with a
    /// plain reason, in assisted AND full auto. It never produces a card.
    pub connector_send: Option<ConnectorSendFacts>,
    /// The decisions-feed RECEIPT for a deterministically-proven AutoApprove: a why-approved line stating
    /// the ACTUAL computed facts in plain English (e.g. for a merged-remote-branch delete: every change on
    /// the branch is already in the default branch; removing it only drops the label — recreatable from
    /// its tip sha). `None` for every action whose auto-approve rests on the generic reversibility classes
    /// rather than a concrete probe. Consumed by the gate hook's AutoApprove arm to make the
    /// `owlka_decisions.jsonl` receipt state the facts (record-only/reversible actions must never card,
    /// and the receipt must say why they were safe).
    pub auto_approve_receipt: Option<String>,
    /// A deterministically PROVEN no-op (see [`ProvenNoop`]). When `Some`, the
    /// pipeline judge resolves the action WITHOUT the customer: DENY with the
    /// plain reason + a record-only decisions-feed receipt, no card, no
    /// reviewer. `None` = not proven → today's behaviour, unchanged.
    pub proven_noop: Option<ProvenNoop>,
    /// AN IRREVERSIBLE ACTION WHOSE TARGET COULD NOT BE READ (audit §5.6). When `Some`, it holds the
    /// plain-English REFUSAL reason and the pipeline judge auto-declines: this class must never become a
    /// card.
    ///
    /// THE LIVE CARD. A real card, ANSWERED, was headed "Permanently delete a folder — exact target
    /// unclear" with a body admitting "I can't see which one… this would erase real files for good". Owlka
    /// had worked out that the action permanently destroys files AND that it could not tell which — and
    /// asked the owner to decide anyway. There is no decision available in that card: approving consents
    /// to an unknown, and no card polish can supply the missing fact. the approval spec's card-content
    /// contract requires a card to name the concrete target and the computed stakes, so such a card is a
    /// spec violation; T4 outcome 2 (auto-decline) is where the class belongs.
    ///
    /// WHY IT IS A FACT AND NOT A BUCKET OVERRIDE IN THE PRE-JUDGE. `pre_judge_base`
    /// is re-run PER SEGMENT to rank a compound's clauses
    /// (`most_consequential_clause_prose`), and a segment judged in isolation
    /// loses the whole command's variable map — so `STAGE=/real/path; rm -rf
    /// "$STAGE"` looks unreadable as a lone segment even though the real command
    /// resolves it. Overriding the bucket/prose inside `pre_judge_base` therefore
    /// made that compound rank its own clause as most-consequential and replaced
    /// good, target-naming prose with a refusal — measured, five pre-judge tests
    /// went red. As a FACT it rides only the WHOLE-command result (`..facts` in
    /// both compound arms), so a per-segment probe can never leak into it.
    pub unreadable_destructive: Option<String>,
    /// SYSTEMIC-DEFECT FLAG (a card must flag a defect found on the way, such as a tool that assumes `main` in a
    /// repo whose main line is `master`). ONE plain-English line, starting "Found while checking:", set when a deterministic
    /// probe discovered a broken check or tool assumption (e.g. the repo's main line is 'master' while the
    /// command/tooling assumes 'main'). It rides the computed stakes onto any card AND lands in the
    /// decisions feed as a flagged item, so the finding is never lost with the card.
    pub system_flag: Option<String>,
    /// The EFFECTIVE directory the action's git command runs in, when the pre-judge could resolve it (`cd
    /// X && git push` runs in X, not in the event cwd). Downstream card enrichment (the read-only
    /// investigator) must anchor its exploration HERE, not at the raw action cwd — otherwise the upgraded
    /// prose re-imports the wrong-repo fiction the computed stakes just fixed (J-8). `None` for non-git
    /// actions or when the directory could not be determined confidently.
    pub action_dir: Option<String>,
}

/// Where the pre-judge stage sorts an action. Reversibility decides; there is no
/// command-family routing (GATE-1).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PreJudgeBucket {
    /// Inherently safe / reversible / read-only → auto-approve (T4-1).
    AutoApprove,
    /// Genuinely catastrophic → auto-decline (T4-2). Very small set.
    AutoDecline,
    /// The not-obviously-safe middle → the LLM reviewer leg decides.
    NeedsJudgement,
}

// ── Stage 2 output: the reviewer verdict ─────────────────────────────────────

/// What a reviewer (single Claude, or triple) decided for a NEEDS-JUDGEMENT
/// action. Per the spec the reviewer outputs only APPROVE or ESCALATE→T4; it
/// never hard-denies (the human decides on escalation).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReviewerDecision {
    /// The action is fine to run. (Full-auto runs it; assisted surfaces it.)
    Approve,
    /// Risky / needs closer scrutiny → escalate to a customer permission card.
    Escalate,
}

/// Which independent reviewer back-end produced a leg result. A typed enum (not a
/// free string) so a typo can never silently drop a leg from the aggregator.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReviewerProvider {
    Claude,
    Gemini,
    Gpt,
}

impl ReviewerProvider {
    pub fn name(self) -> &'static str {
        match self {
            ReviewerProvider::Claude => "claude",
            ReviewerProvider::Gemini => "gemini",
            ReviewerProvider::Gpt => "gpt",
        }
    }
}

/// One reviewer leg's contribution. `decision == None` means the leg failed
/// (subprocess missing, timeout, parse error) and is treated as missing coverage
/// by the aggregator the real impl will port from `tier4`.
#[derive(Debug, Clone)]
pub struct ReviewerLegResult {
    pub provider: ReviewerProvider,
    pub decision: Option<ReviewerDecision>,
    /// Short plain-English summary of this leg's reasoning.
    pub summary: String,
}

/// The aggregated reviewer verdict (the new pipeline's stage-2 type — distinct
/// from the existing `crate::tier4::reviewer::ReviewerVerdict`, which is a single
/// leg's `Approve/Changes/Block`; the real [`Reviewer`] impl maps those legs onto
/// this aggregate). [`Self::reasoning`] is the load-bearing field fed to the
/// permission card writer on escalation (Card content contract: "the reviewer's
/// reasoning").
///
/// FAIL-SAFE: if EVERY leg fails (all `decision == None`), the aggregator MUST
/// return `decision: ReviewerDecision::Escalate` (ask the human) — never default
/// to `Approve` on total reviewer outage.
#[derive(Debug, Clone)]
pub struct ReviewerVerdict {
    pub decision: ReviewerDecision,
    /// The aggregated reviewer reasoning, plain English, handed to the card
    /// writer when `decision == Escalate`.
    pub reasoning: String,
    /// THE VERDICT LINE (round 10 — cold-review defect class A): ONE complete, honest, plain-English
    /// sentence stating what the safety check actually established, rendered on the card face. NEVER a
    /// substring chop of [`Self::reasoning`] (round-9 shipped 4 verdicts truncated mid-word by a display
    /// char-limit). The reviewer service fills it deterministically: a "Pre-check: …" receipt from the
    /// judge facts when no leg ran (never the no-card auto-approve receipt copy), a plain outage sentence
    /// when every leg failed ("The independent reviewer couldn't be reached, so this waited for you
    /// instead."), and the shared `owlka_vocab` fallback sentence for substantive verdicts — which the
    /// card writer's dedicated verdict-line pass upgrades into a card-specific sentence (see
    /// [`CardContent::verdict_line`]).
    pub verdict_line: String,
    /// Per-leg detail (single entry for single-reviewer, three for triple).
    pub legs: Vec<ReviewerLegResult>,
}

impl ReviewerVerdict {
    /// True iff this verdict is the TOTAL-OUTAGE shape: legs were ATTEMPTED and
    /// not one of them returned a usable verdict (`decision == None` on every
    /// leg — spawn timeout, cold start, unparseable output). This is exactly
    /// the "inline window elapsed WITHOUT a usable verdict" condition the
    /// async-gate §4.1 hand-off keys on (the async-gate design): a
    /// SUBSTANTIVE escalate (any leg carrying a real verdict) is NOT an
    /// outage and still cards as today. An empty `legs` vec (the no-signal
    /// deterministic short-circuit, or a synthesized verdict) is deliberately
    /// NOT an outage — the conservative reading keeps every non-reviewer path
    /// on today's behaviour.
    pub fn no_usable_verdict(&self) -> bool {
        !self.legs.is_empty() && self.legs.iter().all(|l| l.decision.is_none())
    }
}

// ── WHICH ARM DECIDED ───────────────────────────────────────────

/// The judge arm that produced a [`JudgeOutcome`] — the one thing no record on
/// this machine held until now.
///
/// WHY IT EXISTS. `judge` has nine arms and five of them can reach a card. When
/// an unexpected card appeared, nothing anywhere — not the decision log, not the
/// stored ask row — said which arm sent it, so answering "why did THIS card
/// happen?" meant re-deriving the whole arm order by hand against a corpus and
/// guessing. That was done four times in one night, and three of the four
/// answers were wrong. A verdict that cannot say what produced it cannot be
/// audited, and an un-auditable gate is the thing this codebase keeps paying
/// for.
///
/// It is a RECORD, never an input. Nothing branches on it; it is produced by the
/// arm that already ran, so it cannot drift from the routing the way a second
/// hand-maintained copy of the arm order would.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DecisionArm {
    /// Owner break-glass — approvals bypassed before anything else ran.
    Bypassed,
    /// RAW-1: a raw terminal tab never reaches the judge.
    RawTab,
    /// The pre-judge proved the action would change nothing.
    ProvenNoop,
    /// The action destroys files and the pre-judge could not read which.
    UnreadableDestructive,
    /// DENY-class catastrophe (`PreJudgeBucket::AutoDecline`).
    CatastropheDeny,
    /// CARD-class catastrophe floor — cards in every mode, verdict discarded.
    CatastropheCard,
    /// SAFETY-LAYER floor (`facts.safety_net`) — cards in every mode, verdict
    /// discarded.
    SafetyNet,
    /// Gate-family SOURCE floor (`facts.safety_net_source`) — auto-approves in full auto with no reviewer
    /// call; in assisted, a genuine reviewer Approve is honoured (since, issue #1025) unless the action is
    /// also on the fixed-catastrophe list, in which case it still cards.
    SafetyNetSource,
    /// MANDATORY-REVIEWER floor — the reviewer's verdict is HONOURED.
    MandatoryReview,
    /// The judged middle (`PreJudgeBucket::NeedsJudgement`) — the reviewer's
    /// verdict is HONOURED.
    NeedsJudgement,
    /// The pre-judge bucketed it safe and no floor claimed it.
    BucketAutoApprove,
    /// CARD-QUALITY GATE, PATH A (the desktop app issue #831): the reviewer escalated (a card-emit decision
    /// point was reached), but its OWN verdict affirmatively concluded the action was harmless/read-only/
    /// reversible with no adverse concern, and the deterministic pre-judge independently confirmed it is
    /// reversible and outside the human-decision floor classes. Auto-approved instead of shown — never
    /// reachable from an arm whose [`Self::discards_reviewer_verdict`] is `true`.
    CardQualityAutoApprove,
    /// CARD-QUALITY GATE, PATH D (issue #1025's same-day follow-up): a card-emit decision point was
    /// reached, the reviewer's structured decision was `Escalate`, but its OWN reasoning stated NO
    /// specific concern — only a description of what the action does
    /// (`owlka_approval_reviewer::card_quality_gate:: escalate_states_no_concern`). Unlike Path A, this is
    /// NOT scoped off the floor arms: an unconcerned escalate on `catastrophe_card`/`safety_net`/
    /// `safety_net_source` is treated the same as a genuine Approve there — still gated by
    /// `facts.is_fixed_catastrophe`, so a fixed-list member never reaches this arm regardless of what the
    /// reviewer's prose omits.
    EscalateNoConcernAutoApprove,
    /// the card-route rule. A card-emit decision point was reached in `SessionMode:: Assisted` and none
    /// of the auto-approve paths above claimed it, but the action is not money (`facts.is_money_spend`),
    /// so it is DENIED BACK TO THE PRODUCING AGENT — carrying the reviewer's own concern and fix — instead
    /// of authored and shown to the user. Covers both a genuine `ReviewerDecision::Escalate` and a
    /// fixed-catastrophe-list member (`facts.is_fixed_catastrophe`) that would otherwise have carded
    /// regardless of the verdict. Never reached in `SessionMode::FullAuto`, which keeps carding a genuine
    /// escalate exactly as before this change.
    ReviewerDeniedToAgent,
    /// CONNECTOR SEND: the reviewer approved an ordinary send to other people. It runs, with no card, in
    /// every mode.
    ConnectorSendApproved,
    /// CONNECTOR SEND: a risky send (bulk, unnamed recipients) the customer
    /// explicitly approved in their own words, on their own account.
    ConnectorSendExplicitlyApproved,
    /// CONNECTOR SEND: denied back to the agent to ASK the customer. Either
    /// the reviewer had a concern, or the send is risky and nobody explicitly
    /// approved it.
    ConnectorSendBounced,
    /// CONNECTOR SEND: a bulk or unsolicited send under OWLKA'S shared app
    /// registration. Refused whatever the customer said: a ban there cuts off
    /// every customer.
    ConnectorSendRefusedSharedApp,
    /// CONNECTOR SEND: the reviewer could not run or did not answer in the
    /// required form, so the send was NOT made and the agent was told so.
    ConnectorSendNotChecked,
}

impl DecisionArm {
    /// A short stable token for logs, records and the stored ask row. Stable
    /// because it is read back by the replay probe and by anything that later
    /// counts cards by arm; renaming one silently breaks that counting.
    pub fn token(self) -> &'static str {
        match self {
            DecisionArm::Bypassed => "bypassed",
            DecisionArm::RawTab => "raw_tab",
            DecisionArm::ProvenNoop => "proven_noop",
            DecisionArm::UnreadableDestructive => "unreadable_destructive",
            DecisionArm::CatastropheDeny => "catastrophe_deny",
            DecisionArm::CatastropheCard => "catastrophe_card",
            DecisionArm::SafetyNet => "safety_net",
            DecisionArm::SafetyNetSource => "safety_net_source",
            DecisionArm::MandatoryReview => "mandatory_review",
            DecisionArm::NeedsJudgement => "needs_judgement",
            DecisionArm::BucketAutoApprove => "bucket_auto_approve",
            DecisionArm::CardQualityAutoApprove => "card_quality_auto_approve",
            DecisionArm::EscalateNoConcernAutoApprove => "escalate_no_concern_auto_approve",
            DecisionArm::ReviewerDeniedToAgent => "reviewer_denied_to_agent",
            DecisionArm::ConnectorSendApproved => "connector_send_approved",
            DecisionArm::ConnectorSendExplicitlyApproved => "connector_send_explicitly_approved",
            DecisionArm::ConnectorSendBounced => "connector_send_bounced",
            DecisionArm::ConnectorSendRefusedSharedApp => "connector_send_refused_shared_app",
            DecisionArm::ConnectorSendNotChecked => "connector_send_not_checked",
        }
    }

    /// Whether this arm DISCARDS the reviewer's verdict — it calls the reviewer
    /// to ground the card's reasoning and then cards regardless of what came
    /// back. Three arms do; the two judged arms honour the verdict.
    ///
    /// Recorded here rather than at each call site so "which arms ignore the
    /// review" is a property of the vocabulary and can be asserted directly.
    pub fn discards_reviewer_verdict(self) -> bool {
        matches!(
            self,
            DecisionArm::CatastropheCard
                | DecisionArm::SafetyNet
                | DecisionArm::SafetyNetSource
        )
    }
}

// ── The judge outcome (composition of pre-judge + reviewer) ──────────────────

/// The four — and only four — outcomes of the unified judge (pre-judge +
/// reviewer leg). EXHAUSTIVE BY DESIGN: there is no default / catch-all arm, so
/// adding a fifth outcome is a compile error every consumer must handle. Mirrors
/// the spec's "FOUR outcomes" for T4 logic exactly.
#[derive(Debug)]
pub enum JudgeOutcome {
    /// T4-1: reversible / read-only → auto-approve, no card, no human.
    AutoApprove,
    /// T4-2: genuinely catastrophic → auto-decline. Carries the plain-English
    /// reason so Claude can tell the user IN-SESSION why it was blocked (no card).
    AutoDecline { reason: String },
    /// PROVEN NO-OP: a deterministic probe proved the action would change nothing (a delete whose every
    /// literal target is confirmed absent). Bounced back to Claude in-session with `reason`, plus a
    /// record-only `receipt` in the decisions feed — no card, no reviewer, no human. Distinct from
    /// [`Self::AutoDecline`]: this is "unneeded, and safe to skip", not "dangerous, blocked".
    ProvenNoopDeny { reason: String, receipt: String },
    /// T4-3: a reviewer (single or triple) judged the action safe to run.
    /// `run_unattended` is set by the pipeline from the session mode: full-auto
    /// runs it without surfacing; assisted surfaces it (no permission card — see
    /// `pipeline::decide`). Encoded here so the gate decides it ONCE.
    ReviewerApproved { run_unattended: bool },
    /// T4-4: a reviewer escalated → a customer permission card is required. The
    /// verdict rides along so the card writer has the reviewer's reasoning.
    EscalateCard(ReviewerVerdict),
}

// ── Card-writer inputs (the card CONTENT contract) ───────────────────────────

/// The permission-card writer's INPUT contract (Card content contract, §4.19a).
/// A writer that lacks any of these facts is an upstream pipeline bug, not a
/// reason to punt to a bare "tap Discuss" card.
#[derive(Debug, Clone)]
pub struct PermissionCardInput {
    /// The resolved plain-English action — never an internal label like "w1
    /// push". The RAW COMMAND rides separately in [`Self::raw_command`]; this
    /// field stays the plain-English resolution (raw supplements, never replaces).
    pub resolved_action: String,
    /// The COMPUTED concrete stakes (repo + branch/ref + what is overwritten +
    /// whether any unmerged/remote-only work would actually be lost).
    pub concrete_stakes: String,
    /// The reviewer's reasoning.
    pub reviewer_reasoning: String,
    /// The last 5 turns.
    pub last_5_turns: ContextBrief,
    /// The RAW COMMAND, when the action is a shell command. Supplied ALONGSIDE the computed facts so the
    /// writer is never blind to what will actually run — a writer blind to the command writes fog (live
    /// failure a real ask). The card ships to the owner's own E2E device; the
    /// earlier input-side no-raw-command prohibition is retired (spec amendment). `None` for non-shell
    /// actions.
    pub raw_command: Option<String>,
    /// THE LITERAL TARGET OF A NON-SHELL STEP — the file an `Edit`/`Write` will
    /// change, the address a fetch will open — rendered as one plain line.
    /// `None` for a shell action (where [`Self::raw_command`] IS the literal)
    /// and when the tool exposes no target.
    ///
    /// WHY THIS EXISTS. The ASSESSMENT-FAILED card is required to show the raw command verbatim, because
    /// when the automatic assessment has failed the literal is the only thing left for the reader to judge
    /// by. It took that literal from `raw_command` alone, which is documented as `None` for every non-Bash
    /// tool — so on a file edit the card told the owner. That was true of the field and false of the
    /// world: the step had a file path, and the card had been handed everything except it.
    pub action_literal: Option<String>,
    /// The absolute path to the session TRANSCRIPT (`~/.claude/projects/.../*.jsonl`), when known. Given
    /// to the TIER-A read-only investigator so its standing "grep the recent transcript for what the
    /// session was doing" instruction actually works — its `cwd` is the action's job dir, not the
    /// transcript, so without this it could never find the transcript. LOCAL-ONLY (never transported
    /// off-device); `None` when the producing path lacks it.
    pub transcript_path: Option<PathBuf>,
    /// The reviewer stage's deterministic VERDICT LINE
    /// ([`ReviewerVerdict::verdict_line`]), threaded to the writer so (a) the
    /// instant floor card already carries an honest complete sentence, and
    /// (b) the background writer knows whether it is an upgrade slot
    /// (`owlka_vocab::verdict_line_needs_writer`) to replace with a generated,
    /// card-specific sentence. Empty only for producers that predate it (the
    /// writer then leaves [`CardContent::verdict_line`] empty — honest absence,
    /// never invented copy).
    pub reviewer_verdict_line: String,
    /// What the requesting agent said it was doing and why (UNTRUSTED — see
    /// [`AgentReason`]). PRIMARY material for the writer's account of intent;
    /// never a substitute for investigation, and never able to move the risk
    /// assessment. `None` is the normal case.
    pub agent_reason: Option<AgentReason>,
    /// HOW MANY INDEPENDENT REVIEWER LEGS RETURNED A USABLE VERDICT on this action. Zero means nothing
    /// independent looked at it — either no leg was called in (no danger signal) or every leg failed.
    ///
    /// WHY A COUNT, AND NOT A BOOLEAN OR AN INFERENCE FROM PROSE. Two cards reached the owner's phone
    /// crediting "the independent reviewer" while their own ask records carried `reviewers: []`. The
    /// reviewer sentence was a `&'static str` that any code path holding a `String` could assign, and
    /// several assigned it from a value which had travelled far enough to lose its provenance. This field
    /// IS that provenance: computed once by the reviewer stage from its own `legs` vector and carried with
    /// the card. [`owlka_vocab::ReviewerAttribution::from_record`] is the consumer that matters — at zero
    /// legs it returns `None`, and with `None` there is no type in the program that can produce a
    /// reviewer-attributed sentence.
    pub reviewer_legs_ran: u32,
}

/// The decision-card writer's INPUT contract — used when Claude requests a
/// STRUCTURED ANSWER (not a permission). The card service is given full details
/// + last 5 turns and explains the decision and the recommendation.
#[derive(Debug, Clone)]
pub struct DecisionCardInput {
    /// The question Claude is asking the customer.
    pub question: String,
    /// The real options (one row per real choice; never a bare yes/no on a pure
    /// question).
    pub options: Vec<String>,
    /// Full plain-English detail of what is going on.
    pub details: String,
    /// The recommendation, if any (advisory; tentative for menus).
    pub recommendation: Option<String>,
    /// The last 5 turns.
    pub last_5_turns: ContextBrief,
}

// ── Card content + the delivered card ────────────────────────────────────────

/// Which kind of card a piece of content became.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CardKind {
    /// From a T4 escalation (permission card).
    Permission,
    /// From Claude's structured-answer request (decision card).
    Decision,
}

impl CardKind {
    /// The wire string the stored card row + the `card_kind` field carry.
    pub fn wire(self) -> &'static str {
        match self {
            CardKind::Permission => "permission",
            CardKind::Decision => "decision",
        }
    }
}

/// The role of a card option — a typed enum (not a free string) so a typo can
/// never break the iOS renderer's role-based layout. Maps to the wire envelope's
/// `AskOption.role` via [`Self::wire`].
///
/// EVERY variant's wire string must be in
/// [`owlka_vocab::buttons::IOS_DECODABLE_OPTION_ROLES`] — the decodable set of
/// the iOS `AskOptionRole` enum. A role outside that set decodes to `.unknown`
/// on the phone, which flips the whole card read-only and HIDES ITS BUTTONS.
///
/// There is deliberately NO `Discuss` variant (removed, after the desktop app #650's card-quality regen
/// caught the pipeline emitting `role:"discuss"` — exactly the card-killer above). The Discuss/Explain
/// affordance (CARD-2: talk it through WITHOUT deciding; the action stays pending) is drawn
/// CLIENT-SIDE — `AskCardView.swift` renders "Explain this" itself and posts the wire VERB
/// `action:"discuss"` — so it is a flow, never a wire option. `Card::discuss_enabled` +
/// `CardDelivery::open_discussion` carry that flow; an OPTION carrying it would un-answer the card on
/// every phone.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum OptionRole {
    Approve,
    Deny,
    /// A real N-option choice on a decision card.
    Custom,
}

impl OptionRole {
    /// The wire string the `AskOption.role` field carries.
    pub fn wire(self) -> &'static str {
        match self {
            OptionRole::Approve => "approve",
            OptionRole::Deny => "deny",
            OptionRole::Custom => "custom",
        }
    }

    /// Every constructible role, exhaustively. A new variant fails the `match`
    /// below at COMPILE time until it is added here — which drags it in front
    /// of [`every_constructible_option_role_is_ios_decodable`], the test that
    /// refuses any variant whose wire string the iPhone cannot decode.
    pub fn all() -> &'static [OptionRole] {
        const ALL: &[OptionRole] = &[OptionRole::Approve, OptionRole::Deny, OptionRole::Custom];
        // Exhaustiveness anchor: adding a variant without extending ALL is a
        // compile error here, so ALL can never silently under-report.
        if let Some(first) = ALL.first() {
            match first {
                OptionRole::Approve | OptionRole::Deny | OptionRole::Custom => {}
            }
        }
        ALL
    }
}

/// One selectable option on a card.
#[derive(Debug, Clone)]
pub struct CardOption {
    pub label: String,
    pub role: OptionRole,
}

/// The plain-English card body BOTH writers produce. The card-delivery service
/// turns this into a [`Card`]. CARD-1 invariants (names concrete stakes, no bare
/// button row, no raw command / jargon / internal label) are enforced by the
/// writer + delivery, validated by the golden-corpus conformance test.
#[derive(Debug, Clone, Default)]
pub struct CardContent {
    /// One-line plain-English effect ("Save this project up to the server").
    pub headline: String,
    /// What it means for the customer, in concrete real-world terms.
    pub work_context: String,
    /// Why they are being asked.
    pub why_gated: String,
    /// The balanced case for approving.
    pub the_other_side: String,
    /// The system's recommendation in plain English (spec: cards state "the
    /// system's recommendation"). For a decision-card menu this is the tentative
    /// suggestion; empty only when genuinely no recommendation is warranted.
    pub recommendation: String,
    /// THE VERDICT LINE rendered on the card face under the paragraph (round 10): ONE complete
    /// plain-English sentence stating what the safety check established. For a permission card it starts
    /// as the reviewer stage's deterministic line and is upgraded by the writer's dedicated verdict-line
    /// pass (generated + graded — complete sentence, consistent with the paragraph's risk story, never a
    /// truncation). Empty on a decision card (no reviewer runs for a benign menu choice) and for legacy
    /// producers — renderers show the row only when non-empty.
    pub verdict_line: String,
    /// The real options. A non-empty list is mandatory — a bare button row with
    /// no context is banned (CARD-1); the options ride WITH the prose above.
    pub options: Vec<CardOption>,
    /// The complete brief for the OPUS INVESTIGATOR background-upgrade seam, when
    /// this content is the INSTANT deterministic floor for a card that will be
    /// upgraded in place. NON-RENDERED: it never appears in the card the customer
    /// reads — the hook reads it to PERSIST the investigator inputs on the floor
    /// row, and the background seam reads them back to run the Opus investigator
    /// (resolved action + computed facts + last-5-turns + reviewers' findings + the
    /// action's cwd/command, so the agent can investigate). `None` when no
    /// background upgrade applies (e.g. a non-Owlka caller or an already-enriched
    /// card). Default `None` keeps this additive — existing `CardContent` literals
    /// are unaffected.
    pub investigation: Option<InvestigationInputs>,
    /// THE ASSESSMENT-FAILED CARD (NO-FLOOR amendment). `true` iff this content is the honest
    /// writer-exhaustion card ("I couldn't assess this step — I tried N times over M minutes…"): the
    /// writer loop genuinely gave up (≈20 attempts / the 1-hour wall clock, or a hard non-retryable
    /// failure), so NO grader-passed assessment exists. Such a card carries DISCUSS AS ITS ONLY OPTION —
    /// no Approve, no Deny (a step the system could not assess must never be one-tap runnable) — and the
    /// upgrade seam stamps `card_kind:"assessment_failed"` + exempts it from the approve/deny option
    /// repair. Default `false` keeps this additive.
    pub assessment_failed: bool,
    /// THE RANKED CARD (bounded-rounds-then-rank). `true` iff this content is a REAL investigated card
    /// that three writes produced, that cleared every SAFETY guard, and that the RANKING ROUND picked and
    /// judged good enough for the reader to act on — carrying, on its face, one plain sentence naming what
    /// is still not right about it.
    ///
    /// # It is the OPPOSITE of [`Self::assessment_failed`], and must never be confusable with it
    ///
    /// `assessment_failed` means no usable assessment exists: the reader is
    /// handed the raw command and asked to recognise it. This means an
    /// assessment DOES exist and a quality judgement selected it. A reader who
    /// cannot tell the two apart learns to treat both as noise — the exact
    /// failure the NO-FLOOR rule exists to prevent — so the separation is
    /// STRUCTURAL and enforced in three places at once:
    ///
    /// * **Code path.** The two are built on mutually exclusive branches of
    ///   `investigate_with_slots` (`shippable_writer_card()` versus its
    ///   negation), so no single run can produce both.
    /// * **Wire.** The upgrade seam stamps `card_kind:"ranked_best"` versus
    ///   `card_kind:"assessment_failed"`.
    /// * **On sight.** This card carries the investigated four voices plus its
    ///   outstanding-objection sentence; the other says "I couldn't assess this
    ///   step" and shows the command.
    ///
    /// Default `false` keeps this additive.
    pub ranked_best: bool,
}

/// The COMPLETE brief the OPUS INVESTIGATOR is fed on the background-upgrade seam.
/// Captured by [`pipeline::decide`] at the moment a card is minted (it alone has
/// the resolved action + computed facts + the reviewer's verdict + the action's
/// `ctx`), then persisted on the instant floor row and read back by the seam.
/// Carried on [`CardContent::investigation`] so it crosses the gate→hook→store
/// boundary without a second data channel. It is INPUT to a writer, never rendered.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct InvestigationInputs {
    /// The resolved plain-English action — NEVER the raw command or an internal
    /// label. (For a decision card this is the question.)
    pub resolved_action: String,
    /// The computed concrete stakes in plain English.
    pub concrete_stakes: String,
    /// The independent reviewers' findings (why the action was flagged). Empty when
    /// the producing path has none (e.g. a decision card).
    pub reviewer_findings: String,
    /// The bounded, secret-scrubbed last-5-turns brief.
    pub last_5_turns: ContextBrief,
    /// The working directory the action runs in — the investigator's read-only
    /// `cwd` so it can inspect the real command/diff/job. Empty when unknown.
    pub cwd: String,
    /// THE LITERAL TARGET OF A NON-SHELL STEP — see
    /// [`PermissionCardInput::action_literal`]. Carried here so the BACKGROUND
    /// writer, which rebuilds its input from the stored row, has the same
    /// literal the instant floor had. Without it the assessment-failed card
    /// produced on the upgrade path — the path that actually reaches the phone —
    /// would go on claiming it has nothing to show on every file edit.
    pub action_literal: Option<String>,
    /// The raw command, when the action is a shell command — given to the investigator so it can
    /// investigate exactly what will run. `None` otherwise. Lives only in the customer's LOCAL ask store —
    /// never transported off-device (the former thumbs-feedback opt-in that could ship it is REMOVED;
    /// owner instruction).
    pub command: Option<String>,
    /// True for a DECISION (menu) card; false for a permission card.
    pub is_menu: bool,
    /// For a decision card: the option labels Claude offered.
    pub option_labels: Vec<String>,
    /// The reviewer stage's deterministic verdict line
    /// ([`ReviewerVerdict::verdict_line`]), persisted with the floor row so the
    /// background upgrade seam can thread it into
    /// [`PermissionCardInput::reviewer_verdict_line`]. Additive: `Default`
    /// keeps pre-existing literals compiling; empty = legacy row.
    pub reviewer_verdict_line: String,
    /// The agent's own stated reason (UNTRUSTED — see [`AgentReason`]),
    /// persisted with the floor row so the background upgrade seam can rebuild
    /// [`PermissionCardInput::agent_reason`]. This is also the slot an
    /// "Explain this" reply lands in, which is why a re-explained card is a
    /// re-run of the ordinary writer rather than a second pipeline.
    pub agent_reason: Option<AgentReason>,
    /// How many independent reviewer legs returned a usable verdict — see
    /// [`PermissionCardInput::reviewer_legs_ran`], which this field exists to reconstruct. Persisted with
    /// the floor row so the background upgrade seam rebuilds the SAME reviewer entitlement the instant
    /// floor had, rather than re-deriving it from stored prose. Additive: `Default` (zero) keeps
    /// pre-existing literals compiling, and a legacy row missing the key reads as "no reviewer" — which
    /// errs toward showing NO reviewer sentence rather than an unbacked one.
    pub reviewer_legs_ran: u32,
}

/// The result of opening a card's "Discuss this" (CARD-2). Dismisses the card
/// WITHOUT approving/denying/deciding and drops the customer into the relevant
/// tab chat; the action stays PENDING while they talk (zero message loss).
#[derive(Debug, Clone)]
pub struct PendingDiscussion {
    /// The ask the discussion is attached to.
    pub ask_id: String,
    /// Always true the moment a discussion opens: the underlying action is held
    /// pending until a plain-English answer resolves it.
    pub still_pending: bool,
}

// ── The delivered-card RECEIPT (CONTRACT CHANGE A) ───────────────────────────

/// A sealed proof that the card service delivered a card. Replaces the old
/// re-exported `Card` (which forced `contract -> card-delivery`, a tier
/// violation). The genuine capability type `Card` (private constructor) stays
/// INSIDE `owlka-approval-card-delivery` and never escapes; this receipt is what
/// crosses the contract boundary.
///
/// It is SEALED: the `_priv: ()` field means it cannot be built with a struct
/// literal outside this crate, and the only constructor is the `#[doc(hidden)]`
/// [`CardReceipt::__mint`]. By CONVENTION (CI-grepped, checklist #7) only
/// `owlka-approval-card-delivery` (which produces it) and `owlka-approval-pipeline`
/// (which threads it) name `__mint`.
///
/// HONEST DOWNGRADE (documented): `Decision::Carded ⟹ a card was really
/// delivered` is no longer compiler-guaranteed (`__mint` is callable by anyone
/// who imports the contract). Rust cannot express "contract-owned type,
/// constructible only by another crate". It is recovered OPERATIONALLY:
/// `CardDelivery::deliver` is the SOLE producer; the pipeline never hand-builds
/// `Carded`; a CI grep asserts only the two crates above name `__mint`.
///
/// It carries the delivered [`CardContent`] (plus `ask_id` + `kind`) so the
/// deferred-transport hook can render+POST the card and the conformance tests can
/// inspect it WITHOUT reaching back into the delivery service — the content is the
/// contract's own type, so no service dependency is introduced.
#[derive(Debug, Clone)]
pub struct CardReceipt {
    ask_id: String,
    kind: CardKind,
    content: CardContent,
    _priv: (),
}

impl CardReceipt {
    /// The ONE constructor. `#[doc(hidden)]` + the `_priv` seal keep minting to
    /// the delivery service (sole producer) + the pipeline (threader) by
    /// convention; CI grep (checklist #7) enforces who may name it.
    #[doc(hidden)]
    pub fn __mint(ask_id: String, kind: CardKind, content: CardContent) -> Self {
        Self {
            ask_id,
            kind,
            content,
            _priv: (),
        }
    }

    /// The ask-store id the delivered card is tracked under.
    pub fn ask_id(&self) -> &str {
        &self.ask_id
    }

    /// Permission vs decision card.
    pub fn kind(&self) -> CardKind {
        self.kind
    }

    /// The delivered card body (so the transport seam can render it).
    pub fn content(&self) -> &CardContent {
        &self.content
    }

    /// True for every delivered card (CARD-2: every card carries "Discuss this").
    pub fn discuss_enabled(&self) -> bool {
        true
    }
}

// ── The pipeline's terminal decision ─────────────────────────────────────────

/// What [`pipeline::decide`] returns for one action. Distinct from
/// [`JudgeOutcome`]: this is the POST-card result the hook consumes, and it adds
/// the raw-tab [`Decision::Standard`] and the anti-lockout [`Decision::Bypassed`]
/// short-circuits that never reach the judge.
#[derive(Debug)]
pub enum Decision {
    /// Anti-lockout: the command-line permissions kill switch is on → ALL
    /// approvals bypassed (spec). Checked before everything else.
    Bypassed,
    /// RAW-1: raw tab → Claude-standard permissions; never a card.
    Standard,
    /// Auto-approved (reversible / read-only). No card.
    AutoApprove,
    /// Auto-declined (catastrophic). Carries the in-session reason.
    AutoDecline { reason: String },
    /// PROVEN NO-OP bounce: the pre-judge proved the action would change nothing, so it is DENIED back to
    /// Claude in-session with `reason` (never carded) and a record-only `receipt` is written to the
    /// decisions feed. No card was raised.
    ProvenNoopDenied { reason: String, receipt: String },
    /// A reviewer approved it; runs without a card. `run_unattended` is `true` in
    /// full-auto (run silently) and `false` in assisted (surface, no card).
    ReviewerApproved { run_unattended: bool },
    /// A permission (or decision) card was written and delivered. Carries the
    /// sealed [`CardReceipt`] (the genuine `Card` capability stays inside the
    /// delivery service).
    Carded(CardReceipt),
    /// HELD — the reviewer did not answer inside the hook's inline window, so the review was HANDED OFF to
    /// the desktop app's background seam and the action is held pending (the async-gate design).
    ///
    /// This is NOT a refusal and NOT a card. The hook returns `reason` to the
    /// calling agent ("I'm still thinking about this, wait for further
    /// instructions.") so it WAITS rather than reworking the command; the
    /// continuation later either auto-resumes the held command (reviewer
    /// approved) or raises a proper card (escalate / outage).
    ///
    /// NOTHING is shown to the customer at this point — no push, and the row is
    /// not decision-ready. A card only ever appears once the writer has
    /// finished it (the never-show-the-floor contract).
    ///
    /// Only reachable when the async gate flag is ON; with the flag off the
    /// gate behaves exactly as it does today.
    Held { reason: String },
    /// CARD-QUALITY GATE, PATH B (the desktop app issue #831) The card the pipeline was about to author
    /// would be MALFORMED / missing obvious required info (no reason from the producing agent AND no
    /// specific concern from the reviewer, or no resolved subject to name) AND the DURABLE retry budget
    /// still has room, so — instead of ever showing that empty card — the action is BOUNCED BACK to the
    /// producing agent to regenerate (state its reason / name its subject) before anything is shown.
    ///
    /// The hook emits this as a `deny` carrying `reason` — an AGENT-FACING
    /// instruction to re-issue the action with the missing information, NOT a
    /// card and NOT the [`Self::Held`] "wait, don't rework" hold. A re-issue
    /// carrying the reason produces a well-formed card (or Path A auto-approves
    /// it); a re-issue that is STILL malformed bounces again until the budget is
    /// spent.
    ///
    /// It is only ever returned while retries REMAIN. On exhaustion the pipeline
    /// never returns this — the hard #831 invariant is applied in the composer
    /// itself: a reversible/read-only action terminates in [`Self::AutoApprove`]
    /// (the card bar §4: if you cannot write the worry, do not write the card), and
    /// an irreversible action FAILS TOWARD SHOWING its best-effort card
    /// ([`Self::Carded`]) with an honest could-not-fully-resolve note — NEVER a
    /// silent auto-approve. The floor arms (catastrophe/safety-net) never reach
    /// here at all.
    BounceBackToRegenerate { reason: String },
    /// the card-route rule. In `SessionMode::Assisted`, a card-emit decision point was reached and the
    /// action is NOT money ([`ComputedFacts::is_money_spend`]) — so instead of authoring a card, the
    /// action is DENIED BACK TO THE PRODUCING AGENT, carrying `reason`: the reviewer's own stated concern,
    /// plus its stated fix when it gave one. Covers both a genuine `ReviewerDecision::Escalate` and a
    /// fixed-catastrophe-list member ([`ComputedFacts::is_fixed_catastrophe`]) that used to card
    /// regardless of the verdict.
    ///
    /// Distinct from [`Self::BounceBackToRegenerate`] (which fires when the CARD ITSELF would be
    /// malformed, before any reviewer concern is even known) and from [`Self::AutoDecline`] (a T2
    /// pre-judge catastrophe, never judged at all): this is a T4 JUDGED escalation that Assisted mode no
    /// longer shows to the user. Keeping it as its own variant, rather than folding it into either, keeps
    /// each one countable on its own terms — the same reasoning `DecisionArm` exists for.
    ///
    /// The hook emits this as a `deny` carrying `reason` (the same deny-then-retry channel every other
    /// agent-facing refusal in this enum uses). The agent either fixes it and retries, or tells the user
    /// in its ordinary chat reply if it genuinely needs him — an ordinary message, never a blocking card.
    ///
    /// Never returned in `SessionMode::FullAuto`: those floor arms still
    /// author [`Self::Carded`] for a genuine escalate there, exactly as
    /// before this change.
    ///
    /// `card_brief` (the agent-requested decision): everything a card for this refusal would be written
    /// from (the resolved action, the stakes, the reviewer's findings and verdict line). PURE DATA: no
    /// card is written or delivered by a refusal. It is `Some` only for a refusal the assistant may put to
    /// the customer on purpose (`owlka-ask-owner`, see `owlka_vocab::decision_request`): a reviewer
    /// escalation of an ordinary action. It is `None` for a connector send, which never cards in any mode.
    /// Carrying it here means a later request shows the customer the reviewer's ACTUAL concern from this
    /// refusal, not a second opinion from a re-run.
    ReviewerDeniedToAgent { reason: String, card_brief: Option<Box<InvestigationInputs>> },
    /// A CONNECTOR SEND THE CUSTOMER EXPLICITLY APPROVED. The reviewer approved the send AND read, in the
    /// customer's own words, an explicit approval of this specific send, on a connector where a ban would
    /// land on the customer's own account only.
    ///
    /// The hook allows it exactly like [`Self::ReviewerApproved`], and in
    /// addition leaves the connector a one-use grant for this exact call, so
    /// the connector's own bulk limits step aside for it. `sends` is how many
    /// separate messages the customer's approval covers (at least 1): the
    /// following `sends - 1` sends on the same connector in the same session
    /// are let through on that approval rather than re-reviewed one by one.
    ///
    /// Never returned for a connector whose sends go out under Owlka's shared
    /// app registration: there is no bypass there.
    ExplicitlyApprovedSend { run_unattended: bool, sends: u32 },
}

impl Decision {
    /// The §4.1 hand-off hold, carrying the user's EXACT wording ([`owlka_vocab::HOLD_STILL_THINKING`]).
    /// The one sanctioned constructor for [`Decision::Held`]: pinning the wording here (the contract
    /// already depends on `owlka-vocab`) means no composer can drift the hold copy — a reworded hold reads
    /// as a refusal and invites the agent to rework the command instead of waiting (design risk 2).
    pub fn held_still_thinking() -> Self {
        Decision::Held {
            reason: owlka_vocab::HOLD_STILL_THINKING.to_string(),
        }
    }
}

// The thumbs-vote type and the delivery service's feedback seam are REMOVED (owner instruction). The
// feedback flow's opt-in attached the command + recent session info to a record destined for Owlka —
// card content leaving the sealed E2EE channel by design — so the entire pathway is deleted, not
// disabled. the approval spec §"Cards" still describes thumbs feedback; the spec needs the matching edit
// (flagged in the removal PR).

// ── Customer kill switch (KS-1) ──────────────────────────────────────────────

/// The customer-facing kill switch's 4-position selector (KS-1). SEPARATE from
/// the dev-box control-plane kill switch AND from the [`ActionContext::permissions_bypass`]
/// anti-lockout switch: this one NEVER touches the approvals process (spec: "it
/// leaves the approvals process (Claude-standard or T4) in place"). What `On`
/// DOES: restricts each session to run MANUALLY only — no sub-agents spawned
/// (independent review agents are still allowed). So `On` = that manual-only
/// restriction is ENGAGED now; `Off`/`Recommend`/`Auto` all mean it is currently
/// OFF and differ only in what may auto-engage it. Any trigger moves the selector
/// to `On`; the Auto re-arm exception (Auto engaged it, the computer recovered →
/// return the selector to `Auto`) is the behaviour KS-1's conformance test pins.
/// This enum lives in the contract so the kill-switch service binds to it; the
/// switch is a sibling subsystem, not a pipeline stage.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum KillSwitchMode {
    On,
    Off,
    Recommend,
    Auto,
}

// ── The five service traits (one per the approval spec §"Target architecture") ────
//
// FALLIBILITY CONTRACT (all five): these methods are INFALLIBLE by design — they
// return a usable result, never a `Result`. Each service handles its own I/O
// failures (subprocess missing, timeout, network/parse error) INTERNALLY and
// falls back per the spec's fail-safe rules (pre-judge: ambiguous → NeedsJudgement;
// reviewer: total outage → Escalate; writers: honest floor card, never a bare
// punt; delivery: degrade, never lock out). This matches the live `tier3`/`tier4`
// design and keeps the per-action gate fast and panic-free. Implementations MUST
// NOT panic.

/// Stage 1 — fast, deterministic, NO LLM. Computes the concrete facts and sorts
/// the action into a [`PreJudgeBucket`]. GATE-1: reversibility decides the
/// bucket; a scary pattern is only a hint on [`ComputedFacts::scary_hint`].
pub trait PreJudge {
    fn pre_judge(&self, ctx: &ActionContext) -> (ComputedFacts, PreJudgeBucket);
}

/// Stage 2 — the LLM judgement leg. ONLY [`PreJudgeBucket::NeedsJudgement`]
/// actions reach it (T4-3). Fed the specific action + last 5 turns (via `ctx`)
/// and the pre-judge `facts`. Single Claude, or triple when connected. Outputs
/// APPROVE or ESCALATE.
pub trait Reviewer {
    fn review(&self, ctx: &ActionContext, facts: &ComputedFacts) -> ReviewerVerdict;
}

/// Stage 3 — the Sonnet permission-card writer. Runs ONLY on a T4 escalation.
/// Honours the Card content contract (CARD-1).
pub trait PermissionCardWriter {
    fn write(&self, input: PermissionCardInput) -> CardContent;
}

/// Stage 4 — the decision-card writer, for when Claude requests a structured
/// answer (not a permission). A separate unit from the permission writer.
pub trait DecisionCardWriter {
    fn write(&self, input: DecisionCardInput) -> CardContent;
}

/// Stage 5 — the ONE card service both writers feed: shared rendering /
/// transport / ask-store / Discuss-flow (GATE-1).
///
/// [`Self::deliver`] is the SOLE producer of a [`CardReceipt`] (the genuine `Card` capability stays
/// internal to the delivery service). [`Self::open_discussion`] implements the "Discuss this"
/// hold-pending flow every card carries (CARD-2). The thumbs-feedback seam is REMOVED (owner
/// instruction): its opt-in shipped card content + session context off the customer's Mac, which
/// breaks the E2EE promise.
///
/// DISCUSS LIFECYCLE (owned by this service, CARD-2): the full flow is — dismiss
/// the card WITHOUT approving/denying/deciding → drop the customer into the
/// relevant tab chat → hold the action PENDING (zero message loss) → a
/// plain-English chat answer COUNTS as answering and resolves the pending item →
/// re-surface a card ONLY if still genuinely stuck on a fork, with revised
/// options. [`Self::open_discussion`] is the entry seam; the answer/resolve/
/// re-surface steps are this service's internal responsibility.
pub trait CardDelivery {
    /// Mint + deliver a card from writer content; return the sealed receipt. The
    /// SOLE producer of a [`CardReceipt`].
    fn deliver(&self, content: CardContent, kind: CardKind) -> CardReceipt;
    /// Open the "Discuss this" flow for a delivered card, holding the underlying
    /// action pending while the customer talks (CARD-2).
    fn open_discussion(&self, card: &CardReceipt) -> PendingDiscussion;
}


// Every test binary runs against a throwaway $HOME, never the real one (see owlka-test-home).
