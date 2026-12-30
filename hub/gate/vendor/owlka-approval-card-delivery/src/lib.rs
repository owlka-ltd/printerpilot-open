//! Stage 5 — Card delivery service, AND the home of the [`Card`] type.
//!
//! SERVICE OWNER: service 5. This is the spec's ONE card service: shared rendering / transport /
//! ask-store / Discuss-flow that BOTH the permission writer (stage 3) and the decision writer (stage
//! 4) feed. The real impl will bridge onto the native `rpc_engine::ask_store` ask engine + the
//! `AskEnvelope` wire type. Spec clauses owned: CARD-2 (Discuss-this holds the item pending) and
//! GATE-1 (exactly one card service). (The thumbs- feedback seam is REMOVED — owner instruction: its
//! opt-in shipped card content + session context off the customer's Mac, breaking E2EE.)
//!
//! WHY [`Card`] LIVES HERE (the minting invariant)
//! -----------------------------------------------
//! The task requires that ONLY the card-delivery module can mint a [`Card`]. In
//! Rust the soundest way to guarantee that is to DEFINE `Card` in this module:
//! its fields are private (module-visible only) and its constructor [`Card::mint`]
//! is a private fn, so no sibling stage can build one — they can only receive a
//! `Card` returned by [`CardDelivery::deliver`]. `Card` is re-exported from
//! `contracts` so it is still part of the single contract surface.

use std::io::Write as _;
use std::path::PathBuf;

use serde_json::{json, Value};

use owlka_approval_contract::{
    CardContent, CardDelivery, CardKind, CardOption, CardReceipt, OptionRole, PendingDiscussion,
};
use owlka_ask_store as ask_store;

/// An approval/decision card AFTER the card service has minted it. Opaque by
/// construction: fields are private and the only constructor ([`Self::mint`]) is
/// private to this module, so a `Card` can exist ONLY because the card-delivery
/// service produced it. Other stages may hold and inspect a `Card` (via the
/// accessors below) but can never fabricate one. No `Clone`: a minted card is a
/// capability and must not be duplicated outside this service (a clone would be a
/// second card with a duplicate `ask_id` that never went through `deliver`).
///
/// NOTE for the service-5 builder: a private `mint` is visible to this module AND
/// any DESCENDANT module of it, so you can split `card_delivery.rs` into a
/// directory (`card_delivery/mod.rs` + submodules) and still call `mint` from a
/// submodule. What you CANNOT do is mint from another stage or a foreign crate —
/// which is the invariant. A test fake for `CardDelivery` must therefore live
/// under this module, or use the real delivery impl.
#[derive(Debug)]
pub struct Card {
    content: CardContent,
    kind: CardKind,
    /// The ask-store id this card is tracked under.
    ask_id: String,
    /// Every card carries a working talk-it-through flow (CARD-2); always true.
    /// The AFFORDANCE is client-side ("Explain this", drawn by the phone /
    /// mirror, posted back as the wire VERB `action:"discuss"`) — never a wire
    /// option, whose `discuss` role iOS cannot decode.
    discuss_enabled: bool,
}

impl Card {
    /// The ONE constructor — private to the card-delivery module. The real
    /// [`CardDelivery::deliver`] impl calls this after assigning an ask id and
    /// persisting to the ask-store.
    fn mint(content: CardContent, kind: CardKind, ask_id: String) -> Self {
        Card {
            content,
            kind,
            ask_id,
            discuss_enabled: true,
        }
    }

    /// The plain-English card body.
    pub fn content(&self) -> &CardContent {
        &self.content
    }

    /// Permission vs decision card.
    pub fn kind(&self) -> CardKind {
        self.kind
    }

    /// The ask-store id.
    pub fn ask_id(&self) -> &str {
        &self.ask_id
    }

    /// True for every card (CARD-2: the talk-it-through flow works on every
    /// card — via the client-side affordance, never a wire option).
    pub fn discuss_enabled(&self) -> bool {
        self.discuss_enabled
    }
}

// ── The real card-delivery service ───────────────────────────────────────────
//
// This is the spec's ONE card service (GATE-1). It does NOT write card prose —
// the permission writer (stage 3, Sonnet) and decision writer (stage 4) own that,
// so the "card prose is Sonnet, never Opus" model policy is satisfied by this
// layer doing zero LLM work. Delivery only renders the writer's [`CardContent`]
// onto the live ask-store wire, transports it, and owns the Discuss-hold flow.

/// The detached "window" a delivered card is tracked under. The [`CardDelivery`]
/// trait signature carries no [`ActionContext`], so delivery cannot bind a card
/// to a specific tmux window from here; it uses a detached sentinel (the same
/// pattern the live blocking-ask path uses). The integration step that wires the
/// pipeline into the live intercept should plumb the real window through.
const CARD_TMUX_SESSION: &str = "owlka";
const CARD_TMUX_WINDOW_ID: &str = "@owlka-card";
const CARD_WINDOW_INDEX: i64 = -1;
/// `source == "hook"` makes `envelope_from_record` reconstruct the FULL rich card
/// (headline + work_context + why_gated + the_other_side + options) rather than
/// the bare native-fallback floor — that is the shape both writers produce.
const CARD_SOURCE: &str = "hook";

/// Where the central card logs live. Honours `OWLKA_CARD_LOG_DIR` (tests + future
/// isolation), else `~/.claude`. Never panics.
fn card_log_dir() -> PathBuf {
    if let Some(p) = std::env::var_os("OWLKA_CARD_LOG_DIR") {
        return PathBuf::from(p);
    }
    // ── NEVER THE LIVE LOGS FROM A TEST ────────────────────────
    // Without this, `cargo test` appended to the real card logs. The damage was not hypothetical:
    // the resume-trace log for the day of the incident held 889 records, EVERY ONE of them a test row
    // against the sentinel window `@owlka-card`, and not a single real ask — so the one file that exists
    // to answer "why didn't my approval resume?" could not answer it. The leg-health file already had
    // this guard; the card logs did not. `cfg!(test)` alone is NOT enough: it is false when this crate is
    // built as a DEPENDENCY of another crate's test binary, which is exactly what `cargo test
    // --workspace` does — so the guard silently stopped guarding. See
    // `owlka-reviewer-legs::health::running_under_cargo_test` for the measured damage; cargo runs test
    // binaries out of `target/*/deps/`.
    if cfg!(test) || running_under_cargo_test() {
        return std::env::temp_dir().join("owlka-card-logs-test");
    }
    let home = std::env::var_os("HOME").map(PathBuf::from).unwrap_or_default();
    home.join(".claude")
}

/// Are we running inside a `cargo test` binary of ANY crate? (See the note on
/// `card_log_dir` — this is the runtime half of the compile-time `cfg!(test)`.)
fn running_under_cargo_test() -> bool {
    std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.ends_with("deps")))
        .unwrap_or(false)
}

/// Append one JSON line to a central log under [`card_log_dir`]. Best-effort:
/// any I/O failure is swallowed (the gate must never panic / lock out on a log
/// write — fallibility contract). Each record carries a `ts` stamp.
fn central_log(file: &str, mut record: Value) {
    if let Some(obj) = record.as_object_mut() {
        obj.entry("ts").or_insert_with(|| json!(ask_store::now_iso()));
    }
    let dir = card_log_dir();
    let _ = std::fs::create_dir_all(&dir);
    let line = match serde_json::to_string(&record) {
        Ok(s) => s,
        Err(_) => return,
    };
    if let Ok(mut f) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(dir.join(file))
    {
        let _ = writeln!(f, "{line}");
    }
}

/// A process-unique gate key. The ask-store's UNIQUE partial index is on
/// `(tmux_window_id, gate_key)` for pending rows; since every delivered card
/// shares the detached window sentinel, the gate key MUST differ per call or a
/// second `deliver` would silently return the FIRST card's row. Nanos + a
/// monotonic counter make a collision within a process impossible.
fn unique_gate_key(kind: CardKind) -> String {
    use std::sync::atomic::{AtomicU64, Ordering};
    static SEQ: AtomicU64 = AtomicU64::new(0);
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let seq = SEQ.fetch_add(1, Ordering::Relaxed);
    format!("card-{}-{nanos}-{seq}", kind.wire())
}

// ── NO DISCUSS OPTION IS EVER APPENDED (the desktop app #650) ──────
//
// `ensure_discuss_option` used to append a `role:"discuss"` option to every
// card here, "guaranteeing" CARD-2. That role does not exist in the iOS
// `AskOptionRole` enum: it decodes to `.unknown`, which flips the card
// read-only and HIDES ITS BUTTONS — the exact opposite of a guarantee. The
// CARD-2 talk-it-through affordance is CLIENT-SIDE ("Explain this", drawn by
// `AskCardView.swift` / `AskCards.tsx`, posted back as the wire VERB
// `action:"discuss"`) and is carried by `Card::discuss_enabled` +
// `open_discussion`, not by an option row. `OptionRole::Discuss` itself was
// removed from the contract, so re-introducing the append is a compile error
// before it is anything else.

/// Guarantee a PERMISSION card carries a RESOLVABLE Approve AND Deny option (the card-wedge fix, live
/// a real ask). A permission card GATES an action: the phone tap must bind to a stored
/// `approve`/`deny` ROLE for the blocking gate to allow or deny it
/// (`server::blocking_option_for_action` keys on the role, not the button label). The writers SHOULD
/// supply both, but the ONE card service is the single point that can GUARANTEE it, so it injects a
/// missing role rather than trusting upstream. WITHOUT this, a writer/floor that returned no options
/// persisted a card the blocking gate could never resolve: iOS drew a synthetic Approve/Decline pair
/// from the empty wire list, but the stored row had NO approve-role option to bind the user's tap to,
/// so the action stayed pending and re-served forever (the wedge). Approve+Deny lead the list,
/// matching every hand-built permission option set (no third row — the Discuss/Explain affordance is
/// client-side).
fn ensure_permission_actionable(mut content: CardContent) -> CardContent {
    let has_approve = content.options.iter().any(|o| o.role == OptionRole::Approve);
    let has_deny = content.options.iter().any(|o| o.role == OptionRole::Deny);
    if !has_deny {
        content.options.insert(
            0,
            CardOption {
                label: "No, don't do this".to_string(),
                role: OptionRole::Deny,
            },
        );
    }
    if !has_approve {
        content.options.insert(
            0,
            CardOption {
                label: "Yes, go ahead".to_string(),
                role: OptionRole::Approve,
            },
        );
    }
    content
}

/// Project [`CardContent`] onto the ask-store `fields` blob that
/// `envelope_from_record` reads. Options are numbered sequentially (the wire
/// needs a stable `number` per option) and carry their typed role string.
fn fields_from_content(content: &CardContent, kind: CardKind) -> Value {
    let options: Vec<Value> = content
        .options
        .iter()
        .enumerate()
        .map(|(i, o)| {
            json!({
                "number": (i as i64) + 1,
                "label": o.label,
                "role": o.role.wire(),
            })
        })
        .collect();

    // ITEM 6: the ONE body-composition site. `compose_card_body` folds the recommendation into
    // `the_other_side` ONLY when it is real prose; a leaky / bare judge token ("ok", "flagged") is
    // DROPPED, so a raw internal field can never leak into the customer's body. The hook + upgrade seam
    // fold identically via this SAME function — no more three drifting hand-composers.
    let other_side =
        owlka_card_prose::prose::compose_card_body(&content.the_other_side, &content.recommendation);
    // Store the structured recommendation only when it is NOT a leaky token.
    let stored_rec = if owlka_card_prose::prose::recommendation_is_leaky(&content.recommendation) {
        String::new()
    } else {
        content.recommendation.clone()
    };

    // Tool/tier drive the iOS header + BADGE. A permission card GATES an action (T4); its badge
    // (`risk_class`) must NEVER read the green "Safe" collapse — an irreversible action badged Safe is
    // the exact contradiction the user hit (a "cannot be undone" delete showing 🟢 Safe), so a permission
    // card floors to `destructive`, consistent with `gate_key::risk_class_for_tier(T4)`. A decision card
    // is a benign CHOICE (T3, `read`): nothing runs, so it carries no blast radius and must never be
    // floored up (it stays out of the T4 badge floor on the wire). Neither is a Bash command or a raw
    // tier, so `tool` is the card sentinel that makes the renderer show the card chrome, never the "Allow
    // harness?" placeholder. (This path previously hard-coded T4 + neutral for BOTH kinds — the buggy
    // contradiction the wire floor now also repairs.)
    let (tier, risk_class) = match kind {
        CardKind::Permission => ("T4", "destructive"),
        CardKind::Decision => ("T3", "read"),
    };
    json!({
        "headline": content.headline,
        "work_context": content.work_context,
        "why_gated": content.why_gated,
        "the_other_side": other_side,
        "recommendation": stored_rec,
        "options": options,
        "tool": "owlka_card",
        "tier": tier,
        "risk_class": risk_class,
        "card_kind": kind.wire(),
    })
}

/// The spec's ONE card service (GATE-1). See the module + impl-block docs above.
pub struct CardDeliveryService;

impl CardDeliveryService {
    /// The isolated ask DB this service reads/writes. Honours `OWLKA_RUST_ASK_DB`
    /// (the same override `ask_store` uses), so it is never the live Python store.
    fn db_path(&self) -> PathBuf {
        ask_store::db_path()
    }
}

impl CardDelivery for CardDeliveryService {
    fn deliver(&self, content: CardContent, kind: CardKind) -> CardReceipt {
        // 1. Guarantee the actionable options BEFORE we both persist and mint, so the stored row and the
        //    returned Card agree exactly. A PERMISSION card must carry a resolvable Approve AND Deny (the
        //    card-wedge fix) — the blocking gate binds the user's tap to a stored approve/deny role, and a
        //    permission card with no resolvable pair can never resolve. The CARD-2 Discuss/Explain affordance
        //    is CLIENT-SIDE and gets NO option row (a `discuss` role would blank the card on iOS — see the
        //    note above where `ensure_discuss_option` used to live).
        let content = if matches!(kind, CardKind::Permission) {
            ensure_permission_actionable(content)
        } else {
            content
        };

        // ── LIVE CUTOVER TRANSPORT (push-transport correctness) ───────────────
        // A direct `ask_store::create_ask` writes the row but NEVER fires the
        // phone push: the APNs push is fired ONLY by the in-app ask-server's
        // `POST /ask` route handler (`AskServer.push` hook), never by a bare DB
        // write. So at cutover the integration shell (the PreToolUse hook) owns
        // the wire: it POSTs the delivered card content to that server (which
        // creates the row under the ACTION's stable gate_key AND fires the push),
        // and reuses the claim→re-run→approve loop. When that shell sets
        // `OWLKA_CARD_DELIVERY_DEFER_TO_HOOK`, this service must NOT also write a
        // competing row here — doing so would orphan a second pending row under
        // the detached `@owlka-card` sentinel that never pushes and never gets
        // claimed. We mint a content-only Card and leave persistence + push to the
        // shell. Hermetic tests never set the var, so they keep the direct-DB
        // persistence path and its assertions (GATE-1 / CARD-2 conformance).
        if std::env::var_os("OWLKA_CARD_DELIVERY_DEFER_TO_HOOK").is_some() {
            central_log(
                "owlka_card_delivery.log",
                json!({
                    "event": "delivered_deferred_to_hook_transport",
                    "kind": kind.wire(),
                    "options": content.options.len(),
                }),
            );
            // Mint the genuine Card internally (the mint monopoly stays real),
            // then hand back the sealed receipt carrying its content so the shell
            // can render+POST it.
            let card = Card::mint(content, kind, "deferred-to-hook-transport".to_string());
            return CardReceipt::__mint(card.ask_id().to_string(), card.kind(), card.content().clone());
        }

        let fields = fields_from_content(&content, kind);
        let gate_key = unique_gate_key(kind);
        let db = self.db_path();

        // 2. Persist to the ask-store (the pending/resolve substrate the phone
        //    inbox + Discuss-hold reuse). A permission card GATES an action, so it
        //    is a blocking ask; a decision card is a structured-answer request.
        let blocking = matches!(kind, CardKind::Permission);
        let _ = ask_store::init_db(&db); // idempotent; degrade if it fails

        let ask_id = match ask_store::create_ask(
            &db,
            CARD_SOURCE,
            CARD_TMUX_SESSION,
            CARD_TMUX_WINDOW_ID,
            CARD_WINDOW_INDEX,
            &gate_key,
            &fields,
            None,
            blocking,
        ) {
            Ok((rec, _created)) => rec.ask_id,
            Err(e) => {
                // FALLIBILITY CONTRACT: degrade, never lock out. If the store is
                // unwritable we still hand back a usable Card (with a local id) so
                // the action is surfaced rather than silently dropped; the failure
                // is logged centrally.
                central_log(
                    "owlka_card_delivery.log",
                    json!({
                        "event": "deliver_persist_failed",
                        "kind": kind.wire(),
                        "gate_key": gate_key,
                        "error": e.to_string(),
                    }),
                );
                format!("ask-card-unpersisted-{gate_key}")
            }
        };

        central_log(
            "owlka_card_delivery.log",
            json!({
                "event": "delivered",
                "ask_id": ask_id,
                "kind": kind.wire(),
                "blocking": blocking,
                "options": content.options.len(),
            }),
        );

        // 3. Mint the genuine Card via the module-private constructor — the ONLY
        //    path to a Card — then return the sealed receipt that crosses the
        //    contract boundary (carrying the delivered content + ask id + kind).
        let card = Card::mint(content, kind, ask_id);
        CardReceipt::__mint(card.ask_id().to_string(), card.kind(), card.content().clone())
    }

    fn open_discussion(&self, card: &CardReceipt) -> PendingDiscussion {
        let ask_id = card.ask_id().to_string();
        let db = self.db_path();

        // CARD-2: "Discuss this" dismisses the card WITHOUT approving/denying/
        // deciding and holds the action PENDING (zero message loss). We do NOT
        // resolve the ask here — the still-pending ask row IS the durable record
        // that lets a later plain-English chat answer resolve it (via
        // `mark_answered` / `mark_resolved_no_answer`, keyed by this ask_id). The
        // card's removal from the phone inbox is a client-side concern; the
        // authoritative "action not yet decided" state stays in the store.
        //
        // still_pending is reported true per the contract ("always true the moment
        // a discussion opens"); we best-effort confirm the row is genuinely live.
        let live = match ask_store::get_ask(&db, &ask_id) {
            Ok(Some(rec)) => rec.resolved_ts.is_none(),
            // If the row was never persisted (degraded deliver) or the lookup
            // fails, the action is still undecided from this service's view — the
            // discussion holds it pending regardless.
            _ => true,
        };

        central_log(
            "owlka_card_delivery.log",
            json!({
                "event": "discussion_opened",
                "ask_id": ask_id,
                "kind": card.kind().wire(),
                "store_live": live,
            }),
        );

        PendingDiscussion {
            ask_id,
            still_pending: true,
        }
    }

    // The thumbs-feedback seam is REMOVED with the improve-cards pathway (owner instruction): its opt-in
    // attached card content + stored ask fields to a record destined for Owlka, which breaks the E2EE
    // promise. Deleted, not disabled — the `e2ee_guard` source scan fails the build if a feedback writer
    // returns.
}


// Every test binary runs against a throwaway $HOME, never the real one (see owlka-test-home).
