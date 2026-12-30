// The canonical AskEnvelope — a BYTE-FAITHFUL Rust port of the Python
// pipeline that builds it (the original Python `ask_pipeline.py` +
// `shared/contracts/v1/python/contracts.py`).
//
// CONTRACT PARITY IS THE WHOLE POINT (Rust-collapse spec §2 Wave 1)
// ----------------------------------------------------------------
// The iOS client decodes this exact JSON. The Rust ask-store MUST produce
// envelopes byte-identical to the conv-server's `AskEnvelope.model_dump(
// mode="json")` for the same inputs, or a phone routed to the Rust brain
// renders differently from one routed to the Python conv. The parity tests in
// `mod.rs` assert this against captured Python output.
//
// PYDANTIC SERIALISATION RULES WE REPRODUCE
// -----------------------------------------
//   * Field order = declaration order (pydantic preserves it; serde preserves
//     struct field order). The field order below MATCHES contracts.py exactly.
//   * `None` serialises to JSON `null` (pydantic's default — it does NOT skip
//     None). So we do NOT use `skip_serializing_if`; every Option field emits
//     `null` when empty, exactly like the conv-server.
//   * Defaults: `schema_version="ask-v1"`, `reviewers=[]`, `options=[]`,
//     `state="pending"`, `blocking=false`, `synthetic=false`.
//   * The honest-or-absent rule: a context field the pipeline can't source is
//     `null`, never a sentinel `""` (builders below coerce `Some("")` -> None
//     to match `work_context or None`).

use serde::{Deserialize, Serialize};

use super::sha1::sha1_hex;

pub const ASK_SCHEMA_VERSION: &str = "ask-v1";

// ── Role classification (port of classify_option_role) ────────────────
// Order MATTERS: approve_always is checked first (it contains "yes"/"allow"
// substrings too). Mirrors ask_pipeline.py:145.

const APPROVE_ALWAYS_HINTS: &[&str] = &["don't ask", "dont ask", "always", "for the rest"];
const APPROVE_HINTS: &[&str] = &["yes", "approve", "allow", "proceed", "ok", "confirm"];
const DENY_HINTS: &[&str] = &["no", "deny", "reject", "cancel", "stop"];

/// Map a scraped option label to an AskOptionRole. Byte-faithful port of
/// `classify_option_role`: approve_always (substring) first, then approve
/// (prefix OR exact), then deny (prefix OR exact), else custom.
pub fn classify_option_role(label: &str) -> &'static str {
    let low = label.trim().to_lowercase();
    if APPROVE_ALWAYS_HINTS.iter().any(|h| low.contains(h)) {
        return "approve_always";
    }
    if APPROVE_HINTS.iter().any(|h| low.starts_with(h) || low == *h) {
        return "approve";
    }
    if DENY_HINTS.iter().any(|h| low.starts_with(h) || low == *h) {
        return "deny";
    }
    "custom"
}

// ── Envelope structs (field order == contracts.py declaration order) ──

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct AskWindow {
    pub tmux_session: String,
    pub window_id: String,
    pub window_index: i64,
    // ── THE TAB'S OWN NAME (Wave D) ────────────────────────────
    // He runs several tabs at once; `window_index` is a bare number and `window_id` is a tmux `@id`, so
    // neither tells him WHICH piece of work an approval belongs to.
    //
    // This is the SAME string both tab strips render. `terminal::windows`
    // computes it with `tab_title::thematic_title`, which writes every real
    // answer into `owlka-window-titles.json`; the gate hook reads that same
    // file back (`owlka_tab_title`) and stamps it on the ask. It is therefore
    // observed, never derived here — a title this side invented would be a
    // WRONG label on a real approval, which is worse than none.
    //
    // HONEST-OR-ABSENT, and deliberately stricter than the tab strip's own fallback. When no title has
    // ever resolved for the window, the strip shows the positional placeholder "Tab N" — but a position
    // is not an identity (tabs move), so a card in that state carries NO label at all rather than a
    // placeholder the user could act on.
    //
    // WIRE PARITY (load-bearing): this is the LAST `AskWindow` field and is
    // OMITTED when absent (`skip_serializing_if`), so a window without a title
    // is byte-identical to the conv-server's pydantic dump and the GOLDEN_*
    // parity fixtures keep passing — the same additive-at-tail discipline
    // `the_other_side` uses on `AskContext`. iOS ignores unknown keys, so an
    // installed app that predates this field decodes unchanged.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub label: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct AskAction {
    pub tool: String,
    pub command_preview: Option<String>,
    pub description: Option<String>,
    pub tier: String,
    pub risk_class: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct AskReversibility {
    pub claim: String,
    pub basis: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct AskContext {
    pub headline: String,
    pub work_context: Option<String>,
    pub why_gated: Option<String>,
    pub if_approved: Option<String>,
    pub if_denied: Option<String>,
    pub reversibility: Option<AskReversibility>,
    // ── RICHER CARD CONTENT (Deliverable 1) ────────────────
    // The "balanced other side": why this action is STILL LIKELY THE RIGHT
    // THING despite being flagged, in plain English. The card shows it so a
    // non-technical reader can weigh the risk (`why_gated`) against the case
    // FOR approving and decide fast. The judge authors it (`THE_OTHER_SIDE`
    // line); a deterministic floor supplies a generic balanced line when the
    // judge didn't run.
    //
    // WIRE PARITY (load-bearing): this is the LAST `AskContext` field and is
    // OMITTED when absent (`skip_serializing_if`). An AskContext without it is
    // therefore byte-identical to the conv-server's pydantic dump (which has no
    // such field), so the GOLDEN_* parity fixtures keep passing — exactly the
    // additive-at-tail discipline `resolved`/`resolved_ts` use on AskEnvelope.
    // When present it appends `the_other_side:"…"` after `reversibility`, an
    // ADDITIVE field iOS opts into, never a reorder of the locked prefix.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub the_other_side: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct AskReviewerVerdict {
    pub name: String,
    pub verdict: String,
    pub summary: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct AskOption {
    pub number: i64,
    pub label: String,
    pub role: String,
    pub synthetic: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct AskAnswered {
    pub option: Option<i64>,
    pub by: Option<String>,
    pub ts: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct AskEnvelope {
    pub schema_version: String,
    pub ask_id: String,
    pub source: String,
    pub window: AskWindow,
    pub created_ts: String,
    pub action: AskAction,
    pub context: AskContext,
    pub reviewers: Vec<AskReviewerVerdict>,
    pub options: Vec<AskOption>,
    pub state: String,
    pub answered: Option<AskAnswered>,
    pub blocking: bool,
    // ── UNIFIED CARD-RESOLUTION ───────────────────────────
    // The single authoritative "this card is resolved — drop it everywhere"
    // signal every surface trusts, set on EVERY resolution path (phone tap,
    // AskUserQuestion answer, Mac-side answer, expiry, blocking consume). The
    // iOS client decodes `resolved` and removes the card from its inbox the
    // instant it sees `true`, killing the 3s-poll re-surface race that the old
    // optimistic-hide + set-subtraction inference papered over.
    //
    // WIRE PARITY (load-bearing): these two fields are APPENDED at the end and
    // OMITTED when the card is unresolved (`skip_serializing_if`). An unresolved
    // envelope is therefore byte-identical to the conv-server's pydantic dump
    // (which has no such fields), so the GOLDEN_* parity fixtures still pass and
    // a phone routed to either brain renders an unresolved card identically.
    // When resolved, `resolved:true` (+ the `resolved_ts` ISO string) appear at
    // the tail — an ADDITIVE field iOS opts into, never a reorder of the locked
    // prefix.
    #[serde(default, skip_serializing_if = "is_false")]
    pub resolved: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub resolved_ts: Option<String>,
    // ── LIVE-SELECTOR ROUTING FLAG (Target-0 channel fix) ───
    // True when this ask MIRRORS a LIVE Claude Code numbered selector that is
    // blocking in the terminal (hook AskUserQuestion cards, scraped
    // native-permission / ExitPlanMode prompts). iOS keys its answer routing on
    // THIS flag — never on `blocking`/`tool` heuristics (the FAULT-1 bug: the
    // old `tool=="AskUserQuestion" && !blocking` predicate matched NOTHING, so
    // every tap went the DB-only path and the terminal selector never got its
    // digit). The desktop server is the ONE authoritative answer sink either
    // way (it injects the digit server-side); the flag tells iOS the card is
    // live-selector class so it must NOT run any client-side keystroke path.
    //
    // WIRE CONTRACT PIN (the iOS worker builds against this): a top-level
    // boolean field `"live_selector"` on the ask JSON everywhere iOS reads
    // asks (/asks/pending, blocking-ask serve, pending_prompt projection, and
    // the approval push payload). OMITTED when false (absent = false), so an
    // ordinary card stays byte-identical to the conv-server dump and the
    // GOLDEN_* parity fixtures keep passing — the same additive-at-tail
    // discipline `resolved`/`resolved_ts` use.
    #[serde(default, skip_serializing_if = "is_false")]
    pub live_selector: bool,
    // ── DECIDE-LATER / SNOOZE FLAG (SNOOZE-1) ───────────────────
    // True when the owner tapped "Decide later" on this ask (`action:"snooze"`
    // on the ask.action RPC). The row is STILL PENDING — Approve / Decline /
    // Discuss all still work — but the phone must render it INBOX-ONLY: never
    // auto-pop it, never re-surface it, and the desktop never (re-)pushes it
    // (`list_unpushed_pending` excludes snoozed rows).
    //
    // WIRE CONTRACT PIN (the iOS worker builds against this): a top-level
    // boolean field `"snoozed"` on the ask JSON everywhere iOS reads asks.
    // OMITTED when false (absent = false) — the same additive-at-tail
    // discipline as `resolved`/`live_selector`, so old iOS builds ignore it and
    // the GOLDEN_* parity fixtures keep passing.
    #[serde(default, skip_serializing_if = "is_false")]
    pub snoozed: bool,
    // ── DEDUP-1 REPEAT COUNT (fix/card-flood-dedupe) ────────────
    // How many materially-identical retries the store COLLAPSED onto this one
    // card (`fields.retry_count`, stamped by the create-time dedup arms). The
    // UI may render "Asked N times" with N = retry_count + 1 so the owner sees
    // the retry storm the collapse absorbed instead of N duplicate cards.
    //
    // WIRE CONTRACT PIN: a top-level integer field `"retry_count"` on the ask
    // JSON, OMITTED when 0 — the same additive-at-tail discipline as
    // `resolved`/`live_selector`/`snoozed`, so a never-retried envelope stays
    // byte-identical to the conv-server dump, the GOLDEN_* parity fixtures
    // keep passing, and old clients simply ignore it.
    #[serde(default, skip_serializing_if = "is_zero")]
    pub retry_count: u32,
    // ── HONEST-LAPSE NOTE (NEVER-TIMEOUT) ───────────────────
    // Present ONLY on a lapsed row (state 'expired' via `mark_lapsed`): the
    // plain-English record of what happened to the card ("This question was
    // handled on your Mac…"), so the resolved feed and a late tap can show the
    // honest story instead of the card silently vanishing. OMITTED when absent
    // (every live pending card, every answered card, every historical
    // bare-'expired' row) — the same additive-at-tail discipline as
    // `resolved`/`live_selector`/`snoozed`/`retry_count`, so the GOLDEN_*
    // parity fixtures keep passing and old clients simply ignore it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lapse_note: Option<String>,
    // ── STRANDED-APPROVAL NOTE (Wave D item 5r) ─────────────────
    // Present ONLY on an ANSWERED, approve-role, gate-permission row that the
    // DF-1 reconcile sweep flagged as unconsumed and that STILL has not been
    // consumed as of this read (`AskRecord::to_envelope`'s
    // `stranded_approval_note_for` re-checks `consumed_ts` fresh every call,
    // so a later consume clears it with no separate write). Plain-English:
    // the owner approved it, but the agent that asked has since moved on and
    // nothing re-ran the command. OMITTED when absent (every ordinary
    // answered row, every row still inside its retry grace window, every row
    // that DID get consumed) — the same additive-at-tail discipline as
    // `resolved`/`live_selector`/`snoozed`/`retry_count`/`lapse_note`, so the
    // GOLDEN_* parity fixtures keep passing and old clients simply ignore it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub stranded_approval_note: Option<String>,
    // ── ROUND-10 VERDICT LINE (fix/verdict-line-render) ─────────
    // The GENERATED one-sentence reviewer/pre-check verdict (the approval spec
    // ROUND-10 amendment): what the safety check actually established, in one
    // complete plain-English sentence. Stored on the row as
    // `fields.reviewer_verdict_line` by the card-writer upgrade seam
    // (`apply_upgraded_prose`); lifted here onto the wire so renderers show it
    // IN PLACE of the legacy `reviewers[]` envelope summary (whose canned
    // "approved without raising a card" receipt contradicts a card's own risk
    // story). OMITTED when absent (old rows, decision cards — which carry no
    // verdict line by contract) — the same additive-at-tail discipline as
    // `resolved`/`live_selector`/`snoozed`/`retry_count`/`lapse_note`, so the
    // GOLDEN_* parity fixtures keep passing and old phones simply ignore it.
    // The local-only `investigator_reviewer_verdict_line` brief field stays
    // whitelist-dropped and never crosses the wire.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub verdict_line: Option<String>,
    // ── DISCUSSING FLAG (Discuss-keeps-pending) ─────────────
    // True when the owner tapped "Discuss this" on this card. Per the owner ruling, Discuss no longer
    // cancels the card — it holds the row PENDING and fully answerable so the owner can talk it through
    // and then come back and tap Approve/Decline. The row STAYS in the inbox (unlike a resolution), but
    // goes QUIET: the phone/desktop must NOT auto-pop it and the desktop never (re-)pushes it
    // (`list_unpushed_pending` excludes discussing rows). Approve / Decline / Discuss all still work.
    //
    // WIRE CONTRACT PIN (the iOS worker builds against this): a top-level
    // boolean field `"discussing"` on the ask JSON. OMITTED when false — the
    // same additive-at-tail discipline as
    // `resolved`/`live_selector`/`snoozed`/`retry_count`/`verdict_line`, so an
    // ordinary card stays byte-identical to the conv-server dump, the GOLDEN_*
    // parity fixtures keep passing, and old clients simply ignore it.
    //
    // OWNER RULING — the former `discuss_only` flag (which forced the assessment-failed card to render
    // Discuss-only with no Approve/Decline) is RETIRED: every action card, including the
    // assessment-failed / couldn't- summarise card, now carries real, resolvable Approve + Decline +
    // Discuss.
    #[serde(default, skip_serializing_if = "is_false")]
    pub discussing: bool,
    /// How many times the owner has tapped "Explain this" on this card, 1-based. OMITTED when zero — the
    /// same additive-at-tail discipline as `discussing`/`snoozed`/`verdict_line`, so an ordinary card
    /// stays byte-identical on the wire and an older phone simply ignores it.
    ///
    /// WIRE CONTRACT PIN (the iOS worker builds against this). The phone uses it
    /// for exactly one thing: when it INCREASES, this card's body has been
    /// rewritten from the agent's fresh explanation, so the phone should un-park
    /// the ask (DF-5 `discussedAskIDs`) and show it again. It is a counter, not a
    /// state — a card can be discussing with an explain round of 0 (a plain
    /// Discuss tap), and answerable at every value.
    #[serde(default, skip_serializing_if = "is_zero")]
    pub explain_round: u32,
    /// True when the owner tapped "Explain this" but the cap
    /// (`EXPLAIN_ROUND_CAP`) is spent, so nothing was asked of the agent.
    /// OMITTED when false. The card is STILL pending and answerable; the phone
    /// says plainly that it has explained three times and offers the chat.
    #[serde(default, skip_serializing_if = "is_false")]
    pub explain_capped: bool,
}

/// serde predicate: omit `resolved` from the wire when it is `false` (the
/// unresolved case), so an unresolved envelope stays byte-identical to the
/// conv-server's dump (which carries no `resolved` field at all).
fn is_false(b: &bool) -> bool {
    !*b
}

/// serde predicate: omit `retry_count` from the wire when 0 (never retried), so
/// the common case stays byte-identical to the conv-server's dump.
fn is_zero(n: &u32) -> bool {
    *n == 0
}

/// Coerce an empty/whitespace string to None — the Rust analogue of the
/// pervasive `value or None` in the Python builders (honest-or-absent: a blank
/// string is ABSENT, never a sentinel on the wire).
fn nz(s: Option<String>) -> Option<String> {
    match s {
        Some(v) if !v.trim().is_empty() => Some(v),
        _ => None,
    }
}

/// Floor an option role to iOS build-29's known `AskOptionRole` set
/// {approve, approve_always, deny, custom}. A `discuss` role is DROPPED
/// (`None`): Discuss is a CLIENT-SIDE affordance the phone renders from its own
/// handler, never a wire option, and on build 29 a "discuss" role decodes to
/// `AskOptionRole.unknown`, which flips the whole card read-only (buttonless) —
/// exactly the bug this guards. Any OTHER unrecognised (future) role floors to
/// `custom` so it stays a decodable, tappable choice rather than decoding to
/// `.unknown`. Mirrors the create-time discuss strip in
/// `ask_store/server.rs::post_ask`, but here on the UNIVERSAL wire chokepoint
/// (`build_envelope`), so the decision/permission-card upgrade path — which
/// rebuilds the envelope from the stored row and bypasses that create-time strip
/// — is floored too.
fn wire_safe_role(role: &str) -> Option<String> {
    if role == "discuss" {
        return None;
    }
    // The pass-through set IS the published decodable set — one list
    // (`contracts/card-buttons.json` ⇄ vocab constant), not a second copy that
    // could drift. Everything outside it floors to `custom`.
    if owlka_vocab::buttons::IOS_DECODABLE_OPTION_ROLES.contains(&role) {
        return Some(role.to_string());
    }
    Some("custom".to_string())
}

/// Build the honest-or-absent options list (port of `_build_options`). `role`
/// is honoured when supplied, else classified from the label. An option missing
/// a number or label is skipped (matches Python's `continue`). Every surviving
/// role is floored to the build-29 known set via [`wire_safe_role`] (a `discuss`
/// option is dropped; an unknown role becomes `custom`) so no option can decode
/// to `.unknown` and blank the card.
pub fn build_options(raw: &[serde_json::Value]) -> Vec<AskOption> {
    let mut out = Vec::new();
    for o in raw {
        let obj = match o.as_object() {
            Some(m) => m,
            None => continue,
        };
        let number = obj.get("number").and_then(|v| v.as_i64());
        let label = obj.get("label").and_then(|v| v.as_str());
        let (number, label) = match (number, label) {
            (Some(n), Some(l)) if !l.is_empty() => (n, l.to_string()),
            _ => continue,
        };
        let role = obj
            .get("role")
            .and_then(|v| v.as_str())
            .filter(|s| !s.is_empty())
            .map(|s| s.to_string())
            .unwrap_or_else(|| classify_option_role(&label).to_string());
        // Floor the role to the build-29 known set; drop a `discuss` option.
        let role = match wire_safe_role(&role) {
            Some(r) => r,
            None => continue,
        };
        let synthetic = obj
            .get("synthetic")
            .and_then(|v| v.as_bool())
            .unwrap_or(false);
        out.push(AskOption {
            number,
            label,
            role,
            synthetic,
        });
    }
    out
}

/// Floor the wire `state` to iOS build-29's known `AskState` set
/// {pending, answered, expired, cancelled}. An unrecognised state decodes to
/// `AskState.unknown` on build 29 and flips the card read-only (buttonless). A
/// RESOLVED card (a stamped `resolved_ts`, plus the legacy "resolved"/"consumed"
/// strings) floors to `answered`; a still-LIVE card floors to `pending` so it
/// stays actionable. Known states pass through unchanged (so the GOLDEN parity
/// fixtures — all pending/answered — stay byte-identical).
fn wire_safe_state(state: &str, resolved: bool) -> String {
    match state {
        "pending" | "answered" | "expired" | "cancelled" => state.to_string(),
        "resolved" | "consumed" => "answered".to_string(),
        _ => {
            if resolved {
                "answered".to_string()
            } else {
                "pending".to_string()
            }
        }
    }
}

/// Guarantee a LIVE (pending) card is actionable: if the floored options list is EMPTY, inject a real
/// Approve + Decline pair so the phone always has buttons. The buttonless bug: an upgrade-path card
/// that offered ONLY a `discuss` role loses its sole option to the discuss-drop and would render
/// read-only. Approve/Decline is the honest minimum; Discuss is added client-side by iOS. A
/// non-pending (resolved/answered/expired/cancelled) card renders read-only regardless, so it is left
/// untouched; a pending card that already has options (a permission card's approve/deny, a decision
/// card's custom choices) is left untouched — the injection fires ONLY on the empty-and-live case, so
/// the GOLDEN parity fixtures (all non-empty) are unaffected.
fn ensure_actionable_options(options: Vec<AskOption>, wire_state: &str) -> Vec<AskOption> {
    if wire_state == "pending" && options.is_empty() {
        return vec![
            AskOption {
                number: 1,
                label: "Approve".to_string(),
                role: "approve".to_string(),
                synthetic: true,
            },
            AskOption {
                number: 2,
                label: "Decline".to_string(),
                role: "deny".to_string(),
                synthetic: true,
            },
        ];
    }
    options
}

/// Badge-consistency floor (Safe-badge-on-destructive fix, live a real ask). The iOS card BADGE
/// (`risk_class`) must NEVER contradict the authoritative tier. A T4 (destructive) card badged the
/// green "Safe" 🟢 collapse — `neutral` or `read` — is the exact contradiction the user hit: an
/// irreversible delete showing "Safe" against its own "cannot be undone" text.
/// `gate_key::risk_class_for_tier` maps T4→`destructive`, but a producer path that BYPASSES the
/// create-time badge floor in `ask_store/server.rs::post_ask` (the direct `CardDeliveryService` write,
/// which historically hard-coded `risk_class:neutral`) left the contradiction on the stored row. This
/// UNIVERSAL wire chokepoint floors a T4 card off the Safe badges up to `destructive`, so the badge
/// can NEVER read Safe on a destructive action — mirroring the way `wire_safe_role` /
/// `ensure_actionable_options` live here precisely because the card-upgrade + direct-write paths
/// rebuild the envelope and skip the create strip. Only the contradiction is repaired: a T4 already
/// badged external/destructive passes through, and a benign menu (`AskUserQuestion`, always T3 — a
/// choice carries no blast radius) is exempt and untouched, so no non-T4 card and no golden fixture is
/// affected.
fn risk_class_floored_for_tier(tool: &str, tier: &str, risk_class: &str) -> String {
    let is_question_menu = tool == "AskUserQuestion";
    if !is_question_menu
        && tier.eq_ignore_ascii_case("T4")
        && matches!(risk_class, "neutral" | "read")
    {
        return "destructive".to_string();
    }
    risk_class.to_string()
}

/// Build the reviewers list (port of the `_build_envelope` reviewer loop):
/// only entries with name + verdict + summary survive.
fn build_reviewers(raw: &[serde_json::Value]) -> Vec<AskReviewerVerdict> {
    let mut out = Vec::new();
    for r in raw {
        let obj = match r.as_object() {
            Some(m) => m,
            None => continue,
        };
        let name = obj.get("name").and_then(|v| v.as_str());
        let verdict = obj.get("verdict").and_then(|v| v.as_str());
        let summary = obj.get("summary").and_then(|v| v.as_str());
        if let (Some(n), Some(v), Some(s)) = (name, verdict, summary) {
            if !n.is_empty() {
                out.push(AskReviewerVerdict {
                    name: n.to_string(),
                    verdict: v.to_string(),
                    summary: s.to_string(),
                });
            }
        }
    }
    out
}

/// Assemble the honest-or-absent context block (port of `_build_context`).
/// Reversibility is attached ONLY when BOTH claim and basis are present.
#[allow(clippy::too_many_arguments)]
fn build_context(
    headline: String,
    work_context: Option<String>,
    why_gated: Option<String>,
    if_approved: Option<String>,
    if_denied: Option<String>,
    reversibility_claim: Option<String>,
    reversibility_basis: Option<String>,
    the_other_side: Option<String>,
) -> AskContext {
    let reversibility = match (nz(reversibility_claim), nz(reversibility_basis)) {
        (Some(claim), Some(basis)) => Some(AskReversibility { claim, basis }),
        _ => None,
    };
    AskContext {
        headline,
        work_context: nz(work_context),
        why_gated: nz(why_gated),
        if_approved: nz(if_approved),
        if_denied: nz(if_denied),
        reversibility,
        // honest-or-absent: a blank balanced line is ABSENT (omitted on the wire).
        the_other_side: nz(the_other_side),
    }
}

/// The full builder shared by hook + native_fallback (port of `_build_envelope`).
#[allow(clippy::too_many_arguments)]
pub fn build_envelope(
    ask_id: String,
    source: String,
    window: AskWindow,
    created_ts: String,
    tool: String,
    command_preview: Option<String>,
    description: Option<String>,
    tier: String,
    risk_class: String,
    headline: String,
    work_context: Option<String>,
    why_gated: Option<String>,
    if_approved: Option<String>,
    if_denied: Option<String>,
    reversibility_claim: Option<String>,
    reversibility_basis: Option<String>,
    the_other_side: Option<String>,
    reviewers: &[serde_json::Value],
    options: &[serde_json::Value],
    state: String,
    answered: Option<AskAnswered>,
    blocking: bool,
    resolved_ts: Option<String>,
) -> AskEnvelope {
    // BADGE-CONSISTENCY FLOOR: a T4 card can never badge the green "Safe" collapse on this universal wire
    // chokepoint (see the helper doc). This covers the direct-write + card-upgrade producers that bypass
    // the create-time badge floor in `post_ask`.
    let risk_class = risk_class_floored_for_tier(&tool, &tier, &risk_class);
    let ans = if state == "answered" {
        answered
    } else {
        None
    };
    // The universal resolved flag derives PURELY from the resolved_ts column:
    // a non-empty timestamp means some resolution path (tap / answer / expiry /
    // consume) stamped it, so `resolved=true`. This is the single signal iOS
    // trusts; it does NOT key on `state` (a non-blocking answered card and a
    // consumed blocking card both resolve, but via different state words).
    let resolved_ts = nz(resolved_ts);
    let resolved = resolved_ts.is_some();
    // Build-29 wire-vocabulary floor: floor `state` to a decodable AskState, then guarantee a live card
    // is actionable. Both run on THIS universal chokepoint so the create AND the card-upgrade paths are
    // covered.
    let state = wire_safe_state(&state, resolved);
    // Inject Approve/Decline ONLY for a genuinely LIVE card: pending AND not
    // resolved. Gating on `resolved` (not just the state word) makes the floor
    // self-defending against an inconsistent resolved-but-state="pending" row —
    // a resolved card is read-only and must never be handed synthetic buttons.
    let options = build_options(options);
    // OWNER RULING: EVERY action card — including the assessment- failed / couldn't-summarise card —
    // carries real, resolvable Approve + Decline. A live card whose wire list came out empty gets the
    // actionable pair injected; the former discuss-only strip for assessment_failed cards is retired (see
    // the `discussing` flag replacing `discuss_only`).
    let options = if resolved {
        options
    } else {
        ensure_actionable_options(options, &state)
    };
    AskEnvelope {
        schema_version: ASK_SCHEMA_VERSION.to_string(),
        ask_id,
        source,
        window,
        created_ts,
        action: AskAction {
            tool,
            command_preview: nz(command_preview),
            description: nz(description),
            tier,
            risk_class,
        },
        context: build_context(
            headline,
            work_context,
            why_gated,
            if_approved,
            if_denied,
            reversibility_claim,
            reversibility_basis,
            the_other_side,
        ),
        reviewers: build_reviewers(reviewers),
        options,
        state,
        answered: ans,
        blocking,
        resolved,
        resolved_ts,
        // Set by `envelope_from_record` from the stored `fields.live_selector`
        // (the producers stamp it there); direct `build_envelope` callers get
        // the wire-safe default (absent = false).
        live_selector: false,
        // Set by `envelope_from_record` from the row's `snoozed_ts` column;
        // direct `build_envelope` callers get the wire-safe default (absent =
        // false — a card is never born snoozed).
        snoozed: false,
        // Set by `envelope_from_record` from the stored `fields.retry_count`;
        // direct `build_envelope` callers get the wire-safe default (absent =
        // 0 — a card is never born retried).
        retry_count: 0,
        // Set by `AskRecord::to_envelope` from the row's `lapse_note` column (NEVER-TIMEOUT); direct
        // `build_envelope` callers get the wire-safe default (absent — a card is never born lapsed).
        lapse_note: None,
        stranded_approval_note: None,
        // Set by `envelope_from_record` from the stored
        // `fields.reviewer_verdict_line` (written by the card-writer upgrade
        // seam); direct `build_envelope` callers get the wire-safe default
        // (absent — a card is born on the floor, before any verdict line).
        verdict_line: None,
        // DISCUSSING (Discuss-keeps-pending): set post-hoc by `AskRecord::to_envelope` from the row's
        // `discussing_ts` column; direct `build_envelope` callers get the wire-safe default (absent = false —
        // a card is never born discussing).
        discussing: false,
        // Set post-hoc by `AskRecord::to_envelope` from the `explain_round`
        // column, exactly as `discussing` is set from `discussing_ts`.
        explain_round: 0,
        explain_capped: false,
    }
}

/// The honest defaults a native_fallback envelope guarantees (NEVER-EMPTY floor): work_context +
/// why_gated are never blank.
pub const NATIVE_FALLBACK_WORK_CONTEXT: &str =
    "Claude is working in this tab and has hit a question it cannot answer on its own.";
pub const NATIVE_FALLBACK_WHY_GATED: &str =
    "The terminal prompt did not carry an explanation. The choices below are exactly what the terminal is offering. If this does not make sense, decline and ask Claude what it wanted.";

/// Reconstruct the canonical AskEnvelope from a stored row's `fields` blob +
/// server-owned columns (port of `envelope_from_record`). `fields` is the same
/// opaque JSON the Python store keeps; this stitches it back exactly as the
/// conv-server does, so a row written by either brain reconstructs identically.
#[allow(clippy::too_many_arguments)] // mirrors the Python builder's full field set
pub fn envelope_from_record(
    fields: &serde_json::Value,
    source: &str,
    ask_id: &str,
    tmux_session: &str,
    tmux_window_id: &str,
    window_index: i64,
    created_ts: &str,
    state: &str,
    answered_option: Option<i64>,
    answered_by: Option<&str>,
    answered_ts: Option<&str>,
    blocking: bool,
    resolved_ts: Option<&str>,
    snoozed: bool,
) -> AskEnvelope {
    let f = fields.as_object().cloned().unwrap_or_default();
    let resolved_ts = resolved_ts.map(|s| s.to_string());
    let getstr = |k: &str| f.get(k).and_then(|v| v.as_str()).map(|s| s.to_string());

    let answered = if state == "answered" && answered_option.is_some() {
        Some(AskAnswered {
            option: answered_option,
            by: answered_by.map(|s| s.to_string()),
            ts: answered_ts.map(|s| s.to_string()),
        })
    } else {
        None
    };

    // THE TAB'S OWN NAME, lifted from the stored `fields` onto the wire (Wave D). The producer stamps
    // `fields.tab_title` at mint from the desktop-persisted per-window title map; this is the ONE
    // projection every serve surface goes through, so lifting it here means `asks.pending`, the inbox and
    // the resolved history all carry it without a second site to keep in step — exactly how
    // `live_selector` is lifted a few lines below.
    //
    // HONEST-OR-ABSENT: `getstr` already yields None for a missing key, and the
    // store's ingest drops a blank string, so a row minted before this field
    // existed — or one whose window has never had a resolved title — projects
    // with NO `label` key at all. Nothing here invents one.
    let window = AskWindow {
        tmux_session: tmux_session.to_string(),
        window_id: tmux_window_id.to_string(),
        window_index,
        label: getstr("tab_title").map(|s| s.trim().to_string()).filter(|s| !s.is_empty()),
    };
    let headline = getstr("headline").unwrap_or_default();
    let options: Vec<serde_json::Value> = f
        .get("options")
        .and_then(|v| v.as_array())
        .cloned()
        .unwrap_or_default();
    let work_context = getstr("work_context");
    let why_gated = getstr("why_gated");

    // OWNER RULING: the assessment-failed / couldn't-summarise card is no longer stripped of its
    // Approve/Decline. It reconstructs like any other permission card — real, resolvable approve+deny
    // survive to the wire (the former `card_kind == "assessment_failed"` discuss-only strip here is
    // deleted). The card stays honest (raw command + honest copy) but is now directly approvable.

    // LIVE-SELECTOR flag: stamped in the stored `fields` blob by the producers (the hook AskUserQuestion
    // branch + the native mint `synthetic_native_record`), lifted here onto the top-level envelope field
    // so EVERY serve surface that projects through `to_envelope` carries it.
    let live_selector = f
        .get("live_selector")
        .and_then(|v| v.as_bool())
        .unwrap_or(false);

    // `code_review` reconstructs exactly like `hook` — full envelope with reviewers + options — but
    // PRESERVES its own source string so the iOS client can show the code-review icon. It is a new VALUE
    // of the existing `source` field, never a new field (the wire stays byte-locked).
    let mut env = if source == "hook" || source == "code_review" {
        let reviewers: Vec<serde_json::Value> = f
            .get("reviewers")
            .and_then(|v| v.as_array())
            .cloned()
            .unwrap_or_default();
        build_envelope(
            ask_id.to_string(),
            source.to_string(),
            window,
            created_ts.to_string(),
            getstr("tool").unwrap_or_else(|| "Bash".to_string()),
            getstr("command_preview"),
            getstr("description"),
            getstr("tier").unwrap_or_else(|| "T3".to_string()),
            getstr("risk_class").unwrap_or_else(|| "neutral".to_string()),
            headline,
            work_context,
            why_gated,
            getstr("if_approved"),
            getstr("if_denied"),
            getstr("reversibility_claim"),
            getstr("reversibility_basis"),
            // Deliverable 1: the balanced "other side" line, stored in `fields`
            // by the producer. Honest-or-absent — a row written before this
            // field existed simply has no key, so the card omits the row.
            getstr("the_other_side"),
            &reviewers,
            &options,
            state.to_string(),
            answered,
            blocking,
            resolved_ts,
        )
    } else {
        // native_fallback: never-empty floor for work_context + why_gated.
        let wc = match work_context {
            Some(s) if !s.trim().is_empty() => Some(s),
            _ => Some(NATIVE_FALLBACK_WORK_CONTEXT.to_string()),
        };
        let wg = match why_gated {
            Some(s) if !s.trim().is_empty() => Some(s),
            _ => Some(NATIVE_FALLBACK_WHY_GATED.to_string()),
        };
        // APPROVER-NOT-BLOCKER (fix/approver-unified): use the record's STORED tool/tier (the producer now
        // writes "native_permission"), NEVER the "harness" placeholder literal — which surfaced on the phone
        // as the bare "Allow harness?" title (CD-19). A stored "harness" (a row from a pre-fix / older
        // producer) is a value to REPLACE, not just an empty one (re-review finding #2): an empty OR
        // "harness" tool/tier maps to "native_permission", so the placeholder can never resurface from an old
        // row.
        let nf_tool = match getstr("tool") {
            Some(s) if !s.trim().is_empty() && s.trim() != "harness" => s,
            _ => "native_permission".to_string(),
        };
        let nf_tier = match getstr("tier") {
            Some(s) if !s.trim().is_empty() && s.trim() != "harness" => s,
            _ => "native_permission".to_string(),
        };
        build_envelope(
            ask_id.to_string(),
            "native_fallback".to_string(),
            window,
            created_ts.to_string(),
            nf_tool,
            None,
            None,
            nf_tier,
            "neutral".to_string(),
            headline,
            wc,
            wg,
            None,
            None,
            None,
            None,
            // the_other_side: the native_fallback floor has no balanced line.
            None,
            &[],
            &options,
            state.to_string(),
            answered,
            blocking,
            resolved_ts,
        )
    };
    env.live_selector = live_selector;
    // SNOOZE-1: server-owned column (the row's `snoozed_ts`), lifted onto the
    // additive top-level envelope flag on this universal reconstruction path.
    env.snoozed = snoozed;
    // DEDUP-1 repeat count: how many identical retries collapsed onto this one
    // card (stored in `fields` by the create-time dedup arms). Additive, 0 =
    // omitted from the wire.
    env.retry_count = f
        .get("retry_count")
        .and_then(|v| v.as_i64())
        .and_then(|n| u32::try_from(n).ok())
        .unwrap_or(0);
    // ROUND-10 VERDICT LINE: the final generated verdict sentence, stored in
    // `fields.reviewer_verdict_line` by the card-writer upgrade seam. Lifted on
    // this universal reconstruction path (both branches — a native-mint row
    // never carries the key, so the lift is a no-op there). Honest-or-absent:
    // a blank value is ABSENT, never an empty sentinel on the wire. Only THIS
    // key is lifted — the local-only `investigator_reviewer_verdict_line`
    // brief field stays whitelist-dropped and never crosses the wire.
    env.verdict_line = nz(f
        .get("reviewer_verdict_line")
        .and_then(|v| v.as_str())
        .map(|s| s.to_string()));
    // HONEST-LAPSE note: NOT set here — the note lives in a server-owned
    // COLUMN (`asks.lapse_note`), so `AskRecord::to_envelope` assigns it after
    // this reconstruction (same post-hoc pattern a caller uses for any
    // column-owned additive field). This keeps the long-standing
    // `envelope_from_record` signature stable for every existing caller.
    env
}

/// The tap-valid positive int prompt_id (port of `v1_prompt_id_for_window`).
///
/// Resolution order — but note the Rust ask-store has no `prompt_state` module
/// (that's the live-pane legacy path), so step (2) is intentionally absent.
/// Step 1: raw_prompt_id already a positive int -> use it. Step 3: derive a
/// stable positive 31-bit int from the ask_id string.
///
/// Never 0 (the pane stale-guard rejects 0). The push/inbox paths for a BLOCKING
/// ask always pass `window_idx=None`, forcing the derive — byte-identical to the
/// conv-server for the blocking case the iOS contract actually exercises here.
pub fn v1_prompt_id_for_window(window_idx: Option<i64>, raw_prompt_id: &str) -> i64 {
    // (1) already a positive int?
    if let Ok(n) = raw_prompt_id.parse::<i64>() {
        if n > 0 {
            return n;
        }
    }
    // (2) live legacy prompt_state is a conv-server-only path; not present in
    // the Rust brain. We document the absence rather than silently differ:
    // the blocking asks the iOS contract routes here always pass window_idx
    // None, so the derive below is the path under test.
    let _ = window_idx;
    // (3) derive a stable positive 31-bit int from the ask_id.
    if !raw_prompt_id.is_empty() {
        let hex = sha1_hex(raw_prompt_id.as_bytes());
        // int(digest[:8], 16) & 0x7FFFFFFF + 1
        if let Ok(v) = i64::from_str_radix(&hex[..8], 16) {
            return (v & 0x7FFF_FFFF) + 1;
        }
    }
    1
}

