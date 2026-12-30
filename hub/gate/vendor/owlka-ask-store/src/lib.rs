//! `owlka-ask-store` — the PURE SQLite ask-persistence leaf of the Owlka
//! approval gate. A byte-faithful port of the original Python `ask_store.py`,
//! lifted verbatim out of `rpc_engine::ask_store` (refactor/approval-crates T0).
//!
//! It owns the canonical pending/resolved ask table: create/answer/pending/
//! claim, the (window, gate_key) idempotency, the atomic push-claim, the
//! blocking-approval one-shot consume, and the AskEnvelope projection. It stores
//! an OPAQUE payload (`fields: serde_json::Value`) + a kind/source string — it
//! carries NO approval contract types (independence checklist #11).
//!
//! What is deliberately NOT here: APNs push / per-device fan-out. `mark_pushed`
//! lives here (the claim is part of the store) but FIRING the push is a delivery
//! seam owned by `owlka-approval-card-delivery`, not this store.
//!
//! Time helpers come from `owlka-vocab` (`now_iso`/`iso_from_unix`), re-exported
//! so existing `ask_store::now_iso` paths resolve, and so the byte-identical
//! format stays the single source of truth.

pub mod attempt;
pub mod envelope;
mod sha1;

pub use attempt::ClaimAttempt;

use std::path::PathBuf;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use rand::{rngs::OsRng, RngCore};
use rusqlite::{params, Connection, OptionalExtension};

use envelope::AskEnvelope;

// Bumped 6→7 for PR-C (tmux-retirement, off-tmux 3.x): the pending-uniqueness
// indexes are re-keyed onto `conversation_id` (authoritative when present) with
// `tmux_window_id` demoted to the NULL-conversation fallback. The version gate
// drops the two old `tmux_window_id`-only unique indexes exactly once per DB.
pub const SCHEMA_VERSION: i64 = 7;

/// Numeric columns that must never hold a TEXT value. `(column, heal_to)`:
/// nullable columns heal a stray TEXT to `NULL`, NOT NULL flags heal it to
/// `0`. Used by the one-time self-heal normalization in `init_db` AND as the
/// single source of truth the resilience test asserts against.
const NUMERIC_COLUMNS_HEAL: &[(&str, &str)] = &[
    ("window_index", "0"),
    ("answered_option", "NULL"),
    ("push_attempts", "0"),
    ("recovery_used", "0"),
    ("push_confirmed", "0"),
    ("blocking", "0"),
    ("consumed_ts", "NULL"),
    ("unconsumed_alarm_ts", "NULL"),
    ("unconsumed_alert_ts", "NULL"),
];

/// RETIRED AS A GIVE-UP (NEVER-TIMEOUT). This was the "a push that has failed this many times is given
/// up on" cap (port of the Python MAX_PUSH_ATTEMPTS); pushes for a pending card now retry forever with
/// escalating spacing (`push_backoff_secs`). Kept only as the attempt count at which the dispatcher's
/// log line flags a card as chronically undeliverable.
pub const MAX_PUSH_ATTEMPTS: i64 = 3;

/// Roles that count as "the user approved this command" (port of _APPROVE_ROLES).
const APPROVE_ROLES: &[&str] = &["approve", "approve_always"];

/// How long an UNCONSUMED approval may still be honoured.
///
/// 24 hours. The never-timeout amendment protects the wait between a card appearing and the user
/// tapping it — minutes to hours, and this bound is far above that, so a slow decision is never
/// punished. What it stops is the approval outliving the situation it was granted in: without a bound,
/// an unconsumed approval is a permanent bearer token for a command string, and the same string next
/// week (from a different folder, against different files) consumed it silently with no card.
const MAX_UNCONSUMED_APPROVAL_AGE_SECS: f64 = 24.0 * 60.0 * 60.0;

/// SIBLING-REPLAY window for a NORMALIZED approval match (DD-1; re-scoped by NEVER-TIMEOUT). This
/// window bounds ONLY the multi-waiter REPLAY of an ALREADY-CONSUMED approval (the DEDUP-1 storm case:
/// one card, N blocked retries, one tap answers them all within this window). The FIRST, CONSUMING
/// claim of an unconsumed normalized approve is UNBOUNDED — the owner's tap stays valid until the
/// retry that consumes it arrives, however late (a decision must never time out).
/// The EXACT-key claim is untouched (it has always been the unbounded one-shot). A newer normalized
/// DENY always wins first.
pub const NORM_APPROVAL_VALIDITY_SECS: f64 = 3600.0;

/// HOW LONG A DECLINE IS REMEMBERED (— "a decline does not stick").
///
/// THE INCIDENT. The user DECLINED an ssh read at 17:54 (`a real ask`,
/// option 2, role `deny`). Fourteen minutes later the identical command — same window, same key, same `gate_key` — minted a SECOND card
/// (`a real ask`). He answered again, and this time approved. **A command he
/// had explicitly refused ran, because he was asked a second time.** That is a safety failure, not a
/// duplicate-card annoyance: re-asking a declined action is how a refusal eventually gets through.
///
/// WHY THE EXISTING MACHINERY DID NOT STOP IT. Two separate things:
///  * the unique index `asks_pending_norm_idx` is scoped `WHERE state = 'pending'`, so it collapses a
///    concurrent BURST and nothing else. The moment the user answers, the row leaves `pending` and the
///    index protects nothing. It was built for duplicates, not for repeats after a decision.
///  * `claim_approval` phase (1) DID return `Denied` here — the store
///    remembered. The gate hook then threw that away: `claim_prior_approval`
///    collapsed `Declined` and `NoAsk` into one `false`, so a declined action
///    was treated exactly like a never-asked one and the whole gate re-ran.
///    The three-valued verdict already existed; the main path discarded it.
///
/// THE WINDOW, and why 24 hours. It is the SAME number the owner ratified for how long an approval
/// stays spendable (after a day it needs approving again). One concept, one number, in both
/// directions: an answer — yes or no — is good for a day, and after that the
/// question is genuinely re-asked. Making a decline SHORTER than an approval
/// would be incoherent, since a decline is the safer of the two answers to
/// remember; making it unbounded would mean a single "no" could never be
/// revisited without closing the tmux window.
///
/// SCOPE IS DELIBERATELY NARROW: the memory keys on (window_id, norm_key), so
/// it is the same normalised command in the same window. A different command, a
/// different window, or the same command tomorrow all ask again.
///
/// APPROVALS GET NO NEW MEMORY FROM THIS CHANGE. Reusing an approval is the
/// dangerous direction — approving a read once is not licence to re-run it
/// forever — so this constant governs DENIES only. The approval side keeps the
/// bounds it already had ([`MAX_UNCONSUMED_APPROVAL_AGE_SECS`] and
/// [`NORM_APPROVAL_VALIDITY_SECS`]).
pub const DECLINE_MEMORY_SECS: f64 = 24.0 * 60.0 * 60.0;

/// Process-wide write lock — the analogue of ask_store.py's `_DB_LOCK`. All
/// writers serialise so commits don't interleave; reads open their own
/// connection and never take it (WAL lets readers run concurrently).
static DB_LOCK: Mutex<()> = Mutex::new(());

/// Take [`DB_LOCK`], RECOVERING from poisoning (P0).
///
/// Every guarded region here is a SINGLE sqlite statement (or a short sequence
/// of independent ones) — the invariants are per-statement and live in the DB,
/// not in shared Rust state, so a panic under the lock leaves nothing
/// half-built for the next writer to trip over. `.lock().unwrap()` therefore
/// bought nothing and cost everything: ONE panic anywhere under the lock
/// poisoned the mutex for the life of the process, and because the permission
/// card upgrade wraps its body in `catch_unwind` the process SURVIVED that
/// panic — so `create_ask` / `mark_answered` / `claim_approval` would have
/// panicked on every subsequent call, bricking approvals entirely while the app
/// looked fine (the health probe never took this lock, so nothing noticed).
///
/// `unwrap_or_else(|e| e.into_inner())` takes the guard anyway. Pair it with
/// [`is_healthy`], which now ACQUIRES the lock so a genuinely WEDGED store (a
/// guard held forever) is reported unhealthy instead of being invisible.
fn db_lock() -> std::sync::MutexGuard<'static, ()> {
    DB_LOCK.lock().unwrap_or_else(|e| {
        eprintln!(
            "[ask-store] DB_LOCK was poisoned by an earlier panic — recovering \
             (per-statement invariants live in sqlite, not in the guard)"
        );
        e.into_inner()
    })
}

/// THE store's filename, in ONE place.
///
/// The M1/PG-35 bare-card flood was two names for one store: the projection
/// read the legacy DB while cards were written to this one, so the reader saw
/// an empty file and reported it as an honest absence. `regression_fence.sh`
/// (`one-store`) greps for the legacy literal to stop that recurring, but a
/// grep cannot stop the *other* half of the same mistake — a second, private
/// spelling of the CURRENT name drifting out of step with the resolver. Tests
/// that need a throwaway store take the name from here rather than retyping it.
pub const DB_FILENAME: &str = "asks-rust.sqlite3";

/// Resolve the isolated DB path. `OWLKA_RUST_ASK_DB` override (used by tests +
/// Gate-1 isolation), else `~/.claude/asks-rust.sqlite3` — NEVER the legacy
/// store the retired Python conv owned.
pub fn db_path() -> PathBuf {
    if let Some(p) = std::env::var_os("OWLKA_RUST_ASK_DB") {
        return PathBuf::from(p);
    }
    let home = std::env::var_os("HOME").map(PathBuf::from).unwrap_or_default();
    home.join(".claude").join(DB_FILENAME)
}

/// A stored ask row — the same shape `_row_to_record` returns in Python.
#[derive(Debug, Clone)]
pub struct AskRecord {
    pub ask_id: String,
    pub source: String,
    pub tmux_session: String,
    pub tmux_window_id: String,
    pub window_index: i64,
    /// The Claude Code session / conversation id that raised this ask (PR-A, tmux-retirement). For a seam
    /// (headless) tab this is the `--session-id <conversation_id>` the tab was launched with; the hook
    /// reads it straight from the PreToolUse `session_id` field.
    ///
    /// WRITE-ONLY IN PR-A: it is populated from the hook but NOTHING reads it
    /// yet — every dedup / claim / live-gate / projection path stays keyed on
    /// `tmux_window_id`, exactly as before. This is the send-ledger
    /// "land the durable field before behaviour depends on it" stage.
    ///
    /// NULL on every pre-existing row and on any older hook that did not stamp
    /// it. A later consumer (PR-B onward) treats NULL as "fall back to the `@id`",
    /// never as a match.
    pub conversation_id: Option<String>,
    pub gate_key: String,
    pub state: String,
    pub created_ts: String,
    /// The opaque builder-produced wire fields (same JSON the Python store keeps).
    pub fields: serde_json::Value,
    pub answered_option: Option<i64>,
    pub answered_by: Option<String>,
    pub answered_ts: Option<String>,
    pub pushed_ts: Option<String>,
    pub push_attempts: i64,
    /// One-shot post-cap recovery flag (parity with ask_store.py). Written by
    /// the Wave-2 recover_pending_at_cap path; carried here so the record is
    /// schema-identical to a Python-written row (code-review #7).
    pub recovery_used: i64,
    pub push_confirmed: i64,
    pub blocking: i64,
    pub consumed_ts: Option<f64>,
    /// DF-1/P0d reconcile-alarm stamp: set ONCE, the first time the sweep looks at this row and it is
    /// either (a) a genuinely unconsumed approval past [`UNCONSUMED_ALARM_AFTER_SECS`], or (b) a row the
    /// sweep will never need to look at again (a decline, or an `AskUserQuestion` answer — see
    /// `sweep_unconsumed_approvals`'s `never_a_candidate` arm). Both cases stamp this column, so ITS
    /// PRESENCE ALONE never means "this was a stranded approval" — see [`AskRecord::to_envelope`]'s
    /// `stranded_approval_note_for`, which re-derives the real-candidate test before reading it. NULL ==
    /// the sweep has never looked at this row.
    pub unconsumed_alarm_ts: Option<f64>,
    /// DECIDE-LATER / SNOOZE stamp (SNOOZE-1). Set by the phone's `action:"snooze"`; the row STAYS pending
    /// (blocking semantics unchanged — Approve/Decline/Discuss all still work later), but a snoozed row is
    /// EXCLUDED from every push (`list_unpushed_pending`) and the envelope carries an additive top-level
    /// `"snoozed": true` so the phone renders it inbox-only and never auto-pops it. NULL == never snoozed.
    pub snoozed_ts: Option<String>,
    /// DISCUSSING stamp (Discuss-keeps-pending). Set by the phone's `action:"discuss"`; the row STAYS
    /// pending and fully answerable (a later Approve/Decline still resolves it via `mark_answered`), but a
    /// discussing row is EXCLUDED from every push (`list_unpushed_pending`) and the envelope carries an
    /// additive top-level `"discussing": true` so the phone renders it quietly INBOX-ONLY and never
    /// auto-pops it. UNLIKE snooze it is NOT hidden from `list_pending` — a discussing card stays visible
    /// in the inbox (it stays quietly in the inbox). NULL == not discussing.
    pub discussing_ts: Option<String>,
    /// How many times the owner has tapped "Explain this" on THIS card. 0 == never (NULL on every
    /// pre-existing row). Bounded by [`EXPLAIN_ROUND_CAP`]; the phone reads it to know a re-explained card
    /// is ready to look at again.
    pub explain_round: u32,
    /// The ONE authoritative "this card is resolved — drop it everywhere" flag, an ISO8601 string set on
    /// EVERY resolution path: a phone tap (`mark_answered`), an AskUserQuestion / Mac-side answer (also
    /// `mark_answered`), an honest lapse (`mark_lapsed`), and the blocking one-shot consume
    /// (`claim_approval`). `consumed_ts` stays for the blocking one-shot semantics; `resolved_ts` is the
    /// universal signal `/asks/pending` filters on and the envelope projects as `resolved`. NULL == still
    /// live.
    pub resolved_ts: Option<String>,
    /// HONEST-LAPSE machine reason (NEVER-TIMEOUT): why a live-selector card lapsed
    /// (`superseded_by_new_prompt` / `answered_in_terminal_or_moved_on`). NULL for every other row —
    /// including historical bare-'expired' rows, which are left untouched.
    pub lapse_reason: Option<String>,
    /// HONEST-LAPSE plain-English note ("This question was handled on your
    /// Mac at <time>…"), shown by the resolved feed and returned to a late
    /// tap so a card never silently vanishes.
    pub lapse_note: Option<String>,
}

impl AskRecord {
    /// Reconstruct the canonical AskEnvelope for this record (port of
    /// envelope_from_record), byte-identical to the conv-server.
    pub fn to_envelope(&self) -> AskEnvelope {
        let mut env = envelope::envelope_from_record(
            &self.fields,
            &self.source,
            &self.ask_id,
            &self.tmux_session,
            &self.tmux_window_id,
            self.window_index,
            &self.created_ts,
            &self.state,
            self.answered_option,
            self.answered_by.as_deref(),
            self.answered_ts.as_deref(),
            self.blocking != 0,
            self.resolved_ts.as_deref(),
            self.snoozed_ts.is_some(),
        );
        // HONEST-LAPSE note (NEVER-TIMEOUT): server-owned COLUMN, assigned post-hoc onto the additive tail
        // field (blank → absent).
        env.lapse_note = self
            .lapse_note
            .as_deref()
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .map(str::to_string);
        // DISCUSSING flag (Discuss-keeps-pending): server-owned COLUMN, assigned post-hoc onto the additive
        // tail field. True keeps the card quietly inbox-only (no auto-pop, no push) while it stays fully
        // answerable; false is omitted from the wire.
            env.discussing = self.discussing_ts.is_some();
        env.explain_round = self.explain_round;
        // STRANDED-APPROVAL NOTE (Wave D item 5r): server-owned, re-derived fresh on every call from
        // already-fetched columns — see `stranded_approval_note_for` for why this never reads a clock and
        // therefore self-corrects the moment a late consume lands.
        env.stranded_approval_note = stranded_approval_note_for(self);
        env
    }

    /// THE ONE DEFINITION OF "the card writer is still holding this row".
    ///
    /// `card_writer_pending` is the NO-FLOOR hold (conformance row NOFLOOR-1): while it is set, the row
    /// must be invisible on EVERY serve surface until the writer lands the final content. It was tested by
    /// hand at three separate sites — [`find_pending_for_window`], the desktop's
    /// `AskServer::list_pending`, and the gate hook's own delivery classifier. Three hand-written copies
    /// of a safety predicate is how one of them ends up meaning something slightly different from the
    /// other two, so there is now one, and all three call it.
    pub fn is_held_for_writer(&self) -> bool {
        self.fields
            .get("card_writer_pending")
            .and_then(|v| v.as_bool())
            == Some(true)
    }

    /// THE ONE DEFINITION OF "this row is in the owner's Approvals inbox" — i.e.
    /// every serve surface would return it and he can open and answer it now.
    ///
    /// WHY THIS IS A PUBLIC PREDICATE AND NOT AN INLINE CONDITION. Code that
    /// tells a human (or an agent that will relay it to a human) that a card is
    /// waiting for them is making a claim about a DIFFERENT device's state. The
    /// only honest basis for that claim is the same rule the serving code uses,
    /// so the serving rule is now a function that the claiming code can call.
    ///
    /// The two halves:
    ///   * `state = 'pending' AND resolved_ts IS NULL` — the authoritative live
    ///     filter shared by [`list_pending`] and [`find_pending_blocking`];
    ///   * NOT [`AskRecord::is_held_for_writer`] — the NO-FLOOR hold.
    ///
    /// A SNOOZED ("Decide later") row IS in the inbox: the snooze suppresses the push and the auto-pop,
    /// never the listing (SNOOZE-1, and the always-visible inbox addendum that made the badge count
    /// snoozed rows too). Bound to the serving code by
    /// `tests::the_inbox_predicate_agrees_with_what_list_pending_actually_serves`, which compares this
    /// predicate against real `list_pending` output rather than against a second reading of the SQL.
    pub fn is_servable_in_inbox(&self) -> bool {
        self.state == "pending" && self.resolved_ts.is_none() && !self.is_held_for_writer()
    }
}

#[derive(Debug, thiserror::Error)]
pub enum StoreError {
    #[error("sqlite error: {0}")]
    Sqlite(#[from] rusqlite::Error),
    /// A lapse reason that is not one of [`LAPSE_REASONS`].
    ///
    /// The approval store's contents must be EXPLAINABLE: a row cannot change state for a reason that
    /// exists nowhere in the source. Measured on the live store — 54 rows carried
    /// `lapse_reason='orchestrator_withdrew'` and one carried `'superseded'`, neither of which any source
    /// file produces, and 11 of them sat in `state='expired'` with `resolved_ts` NULL, a shape no write
    /// path in this crate can create.
    #[error("unregistered lapse reason: {0} (see owlka_ask_store::LAPSE_REASONS)")]
    UnregisteredLapseReason(String),
    #[error("tmux_window_id is required")]
    MissingWindowId,
    #[error("gate_key is required")]
    MissingGateKey,
    /// A caller-supplied timestamp that `owlka_vocab::unix_from_iso` cannot read. Rejected at the WRITE so
    /// no reader ever has to guess what an undatable approval means — they guessed differently, and one of
    /// the guesses approved commands.
    #[error("unreadable timestamp: {0}")]
    BadTimestamp(String),
}

// `now_iso` + `iso_from_unix` moved to the `owlka-vocab` leaf
// (refactor/approval-crates T0) so `owlka-card-prose` can stamp timestamps
// without depending on this SQLite store. Re-exported so existing
// `ask_store::now_iso` / `iso_from_unix` paths (incl. the byte-identical-format
// tests) still resolve. `now_unix` stays here — it is a private f64 helper this
// store still uses directly (see `record_from_row` / create paths below).
// `unix_from_iso` (DD-1) lives in owlka-vocab NEXT TO its inverse
// `iso_from_unix`, so a format change can never split the round-trip across
// crates; re-exported here for the normalized-approval freshness check + tests.
pub use owlka_vocab::{iso_from_unix, now_iso, unix_from_iso};

fn now_unix() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

/// Mint a fresh ask_id (port of `_new_ask_id`): `"ask-" + uuid4().hex`. We
/// build the uuid4 hex from 16 OS-random bytes with the version/variant bits
/// set exactly as RFC 4122 v4 (so the hex is indistinguishable from Python's).
fn new_ask_id() -> String {
    let mut b = [0u8; 16];
    OsRng.fill_bytes(&mut b);
    b[6] = (b[6] & 0x0f) | 0x40; // version 4
    b[8] = (b[8] & 0x3f) | 0x80; // variant 10xx
    let mut hex = String::with_capacity(36);
    for byte in b {
        hex.push_str(&format!("{byte:02x}"));
    }
    format!("ask-{hex}")
}

fn connect(path: &PathBuf) -> Result<Connection, StoreError> {
    if let Some(parent) = path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let conn = Connection::open(path)?;
    // WAL + synchronous=FULL: the durability contract from ask_store.py.
    let mode: String = conn.query_row("PRAGMA journal_mode=WAL", [], |r| r.get(0))?;
    if mode.to_lowercase() != "wal" {
        return Err(StoreError::Sqlite(rusqlite::Error::InvalidQuery));
    }
    conn.execute_batch("PRAGMA synchronous=FULL; PRAGMA foreign_keys=ON;")?;
    Ok(conn)
}

// ─────────────────────────────────────────────────────────────────────────────
// STORE INTEGRITY — the contents must be explainable
// ─────────────────────────────────────────────────────────────────────────────
//
// WHAT WAS FOUND. A copy of the live `~/.claude/asks-rust.sqlite3` carried 54 rows whose
// `lapse_reason` was `orchestrator_withdrew` and one whose reason was `superseded`. Neither string
// appears in ANY source file in this repository. One row sat in `state='lapsed'` — a state value no
// write path here produces. Eleven of the withdrawn rows were in `state='expired'` with `resolved_ts`
// NULL, which `mark_lapsed` cannot produce (it stamps both in one statement).
//
// So they were written straight into SQLite, around every function in this
// crate. The result is INDISTINGUISHABLE from a card that was never minted:
// the row leaves `list_pending`, the badge clears, the one-question-at-a-time
// queue advances, and nothing anywhere records that a human never saw it. An
// agent can empty the owner's Approvals inbox and leave no trace that differs
// from an inbox that was always empty.
//
// TWO LAYERS, BECAUSE ONE IS NOT ENOUGH.
//   * The RUST layer ([`LAPSE_REASONS`] + the check in [`mark_lapsed`]) means a
//     reason that exists nowhere in the source cannot be written THROUGH this
//     crate, and names the registry in the error so adding a legitimate reason
//     is a one-line reviewable act.
//   * The SQLITE layer (the triggers below) is the one that matters for the
//     defect actually observed, because the writes did not come through this
//     crate at all. A trigger is enforced by the FILE, so it binds a writer
//     that never links this crate: a future crate, `sqlite3` on the command
//     line, an agent with a heredoc.
//
// WHAT THE TRIGGERS DO NOT DO — say this plainly (review, B3). SQLite has no privilege separation.
// Any connection that can issue the UPDATE can first issue `DROP TRIGGER`, and the tests in this
// crate demonstrate exactly that three times over. So this raises the cost of a careless or naive
// direct write to "you must knowingly disable the guard first"; it does NOT stop a deliberate one,
// and no comment here should ever claim otherwise. The guards are also a denylist of SHAPES, not of
// intent: a write that stamps a known state and a resolved_ts, or that forges an answer, is
// structurally legal and passes. Closing that needs the product to grow a real withdrawal operation,
// and the gate to treat this file as the approval substrate it is. `audit_unexplainable` exists
// because of that gap, not in spite of it.
//
// WHAT THE TRIGGERS DELIBERATELY DO NOT DO. They never touch rows already in
// the file: each fires only when the constrained value CHANGES, so the 55
// existing unexplainable rows stay exactly as they are (history is evidence,
// not something to quietly rewrite) and any ordinary update to one of them —
// `mark_pushed`, an alarm stamp — still succeeds. Making them visible is
// [`audit_unexplainable`]'s job, not the triggers'.

/// Every `state` value a write path in this crate produces. `pending` on
/// create; `answered` from `mark_answered`; `resolved` from
/// `mark_resolved_no_answer`; `expired` from `mark_lapsed` (the historic value,
/// repurposed for the honest-lapse record per the NEVER-TIME-OUT contract).
///
/// There is no `lapsed` state, despite one row in the live store carrying it.
pub const ASK_STATES: &[&str] = &["pending", "answered", "resolved", "expired"];

/// Every `lapse_reason` a caller may record — the machine half of the honest
/// lapse. A reason outside this list is refused by [`mark_lapsed`] and by the
/// SQLite trigger, so a row can never carry a story with no source.
///
/// These are the CANONICAL definitions. The desktop crate's
/// `native_pending_prompt::{LAPSE_SUPERSEDED, LAPSE_HANDLED_ON_MAC}` and
/// `ask_store::server::ORPHAN_LAPSE_REASON` alias the NAMED constants below —
/// never `LAPSE_REASONS[0]`, which was the first cut of this and made array
/// ORDER load-bearing: swapping two entries would have silently handed the
/// customer the wrong plain-English story via `lapse_note_for`, with every test
/// still green because both sides of each comparison moved together. Adding a
/// reason is one named const here plus its `lapse_note` at the call site.
/// The mirrored terminal prompt was replaced by a different one.
pub const LAPSE_SUPERSEDED_BY_NEW_PROMPT: &str = "superseded_by_new_prompt";
/// The mirrored terminal prompt was answered on the Mac, or the session moved
/// past it.
pub const LAPSE_ANSWERED_IN_TERMINAL: &str = "answered_in_terminal_or_moved_on";
/// STARTUP ORPHAN RECONCILIATION: the issuing session is POSITIVELY gone, so
/// nothing can ever consume an answer.
pub const LAPSE_SESSION_ENDED: &str = "session_ended";

pub const LAPSE_REASONS: &[&str] = &[
    LAPSE_SUPERSEDED_BY_NEW_PROMPT,
    LAPSE_ANSWERED_IN_TERMINAL,
    LAPSE_SESSION_ENDED,
];

/// True when `reason` is one this codebase can produce.
pub fn is_registered_lapse_reason(reason: &str) -> bool {
    LAPSE_REASONS.contains(&reason)
}

/// One row whose stored shape no write path in this crate can produce.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Unexplainable {
    pub ask_id: String,
    pub state: String,
    pub lapse_reason: Option<String>,
    /// Plain English, for an operator log — what about the row cannot have come
    /// from this code.
    pub why: String,
}

/// Report every row the store cannot explain: an unknown `state`, an
/// unregistered `lapse_reason`, or a row that left `pending` without stamping
/// `resolved_ts`.
///
/// This is the VISIBILITY half of the fix. The triggers stop new unexplainable
/// rows; they deliberately leave the existing ones alone, and a silently
/// tolerated row is how 55 of them accumulated unnoticed. Read-only; never
/// mutates.
pub fn audit_unexplainable(path: &PathBuf) -> Result<Vec<Unexplainable>, StoreError> {
    let _g = db_lock();
    let conn = connect(path)?;
    let mut stmt = conn.prepare(
        "SELECT ask_id, state, lapse_reason, resolved_ts FROM asks \
         ORDER BY created_ts",
    )?;
    let rows = stmt.query_map([], |r| {
        Ok((
            r.get::<_, String>(0)?,
            r.get::<_, String>(1)?,
            r.get::<_, Option<String>>(2)?,
            r.get::<_, Option<String>>(3)?,
        ))
    })?;
    let mut out = Vec::new();
    for row in rows {
        let (ask_id, state, lapse_reason, resolved_ts) = row?;
        let mut why: Vec<String> = Vec::new();
        if !ASK_STATES.contains(&state.as_str()) {
            why.push(format!("state '{state}' is not a state this code writes"));
        }
        if let Some(reason) = lapse_reason.as_deref() {
            if !is_registered_lapse_reason(reason) {
                why.push(format!("lapse reason '{reason}' appears in no source file"));
            }
        }
        if state != "pending" && resolved_ts.is_none() {
            why.push(
                "left 'pending' without a resolved_ts — every write path here stamps both \
                 in one statement"
                    .to_string(),
            );
        }
        // The INVERSE shape, which the first cut of this audit could not see (review, B2): still 'pending'
        // but stamped resolved. Such a row is absent from `list_pending` (filters `resolved_ts IS NULL`) AND
        // from `list_resolved` (filters `state != 'pending'`) — an inbox entry that exists in the file and on
        // no surface.
        if state == "pending" && resolved_ts.is_some() {
            why.push(
                "is still 'pending' yet carries a resolved_ts, so it appears in neither \
                 the pending feed nor the resolved feed"
                    .to_string(),
            );
        }
        if !why.is_empty() {
            out.push(Unexplainable { ask_id, state, lapse_reason, why: why.join("; ") });
        }
    }
    Ok(out)
}

/// The SQLite triggers that bind EVERY writer of the file, including one that
/// never links this crate. Built as a batch so `init_db` stays one statement's
/// worth of failure surface.
///
/// Each guard fires only when its column CHANGES, so a legacy row keeps its
/// stored value and stays updatable.
fn integrity_trigger_sql() -> String {
    let states = ASK_STATES
        .iter()
        .map(|s| format!("'{s}'"))
        .collect::<Vec<_>>()
        .join(",");
    let reasons = LAPSE_REASONS
        .iter()
        .map(|s| format!("'{s}'"))
        .collect::<Vec<_>>()
        .join(",");
    format!(
        r#"
        DROP TRIGGER IF EXISTS asks_state_is_known_insert;
        DROP TRIGGER IF EXISTS asks_state_is_known_update;
        DROP TRIGGER IF EXISTS asks_lapse_reason_is_known_insert;
        DROP TRIGGER IF EXISTS asks_lapse_reason_is_known_update;
        DROP TRIGGER IF EXISTS asks_leaving_pending_is_resolved;
        DROP TRIGGER IF EXISTS asks_resolved_ts_moves_with_state;
        DROP TRIGGER IF EXISTS asks_are_never_deleted;

        CREATE TRIGGER asks_state_is_known_insert BEFORE INSERT ON asks
        WHEN NEW.state NOT IN ({states})
        BEGIN
            SELECT RAISE(ABORT, 'ask-store integrity: unknown state — no code path writes this value');
        END;

        CREATE TRIGGER asks_state_is_known_update BEFORE UPDATE OF state ON asks
        WHEN NEW.state IS NOT OLD.state AND NEW.state NOT IN ({states})
        BEGIN
            SELECT RAISE(ABORT, 'ask-store integrity: unknown state — no code path writes this value');
        END;

        CREATE TRIGGER asks_lapse_reason_is_known_insert BEFORE INSERT ON asks
        WHEN NEW.lapse_reason IS NOT NULL AND NEW.lapse_reason NOT IN ({reasons})
        BEGIN
            SELECT RAISE(ABORT, 'ask-store integrity: unregistered lapse reason — a row cannot change state for a reason that exists nowhere in the source');
        END;

        CREATE TRIGGER asks_lapse_reason_is_known_update BEFORE UPDATE OF lapse_reason ON asks
        WHEN NEW.lapse_reason IS NOT OLD.lapse_reason
             AND NEW.lapse_reason IS NOT NULL
             AND NEW.lapse_reason NOT IN ({reasons})
        BEGIN
            SELECT RAISE(ABORT, 'ask-store integrity: unregistered lapse reason — a row cannot change state for a reason that exists nowhere in the source');
        END;

        CREATE TRIGGER asks_leaving_pending_is_resolved BEFORE UPDATE OF state ON asks
        WHEN OLD.state = 'pending' AND NEW.state <> 'pending' AND NEW.resolved_ts IS NULL
        BEGIN
            SELECT RAISE(ABORT, 'ask-store integrity: an ask left pending with no resolved_ts — every write path stamps both in one statement');
        END;

        CREATE TRIGGER asks_resolved_ts_moves_with_state BEFORE UPDATE OF resolved_ts ON asks
        WHEN NEW.resolved_ts IS NOT OLD.resolved_ts
             AND (
               -- A pending row cannot gain a resolved_ts while STAYING pending:
               -- it would vanish from `list_pending` (which filters
               -- `resolved_ts IS NULL`) AND from `list_resolved` (which filters
               -- `state != 'pending'`). Gone from both feeds, reported by
               -- nothing. The cheapest inbox wipe there was.
               (NEW.state = 'pending' AND NEW.resolved_ts IS NOT NULL)
               -- ...and a resolved row cannot have its stamp CLEARED, which is
               -- how the 11 live `state='expired'` + NULL rows were reachable
               -- in two statements even with the state trigger installed.
               OR (NEW.state <> 'pending' AND NEW.resolved_ts IS NULL)
             )
        BEGIN
            SELECT RAISE(ABORT, 'ask-store integrity: resolved_ts and state disagree — a row must be pending-and-unstamped or resolved-and-stamped');
        END;

        CREATE TRIGGER asks_are_never_deleted BEFORE DELETE ON asks
        BEGIN
            SELECT RAISE(ABORT, 'ask-store integrity: asks are never deleted — no code path removes a row, and a deleted question is indistinguishable from one that was never asked');
        END;
        "#
    )
}

/// Create the asks table + indexes. Idempotent (port of init_db). Schema is
/// byte-identical to the Python store so a row is interchangeable.
pub fn init_db(path: &PathBuf) -> Result<(), StoreError> {
    let _g = db_lock();
    let conn = connect(path)?;
    conn.execute_batch(
        r#"
        CREATE TABLE IF NOT EXISTS asks (
            ask_id          TEXT PRIMARY KEY,
            source          TEXT NOT NULL,
            tmux_session    TEXT NOT NULL,
            tmux_window_id  TEXT NOT NULL,
            window_index    INTEGER NOT NULL,
            -- PR-A (tmux-retirement, 2026-09-13): the raising Claude Code
            -- session/conversation id, populated WRITE-ONLY from the hook.
            -- Nullable: pre-existing rows and older hooks leave it NULL, and
            -- nothing reads it in PR-A (dedup/claim/live-gate stay on the @id).
            conversation_id TEXT,
            gate_key        TEXT NOT NULL,
            state           TEXT NOT NULL,
            created_ts      TEXT NOT NULL,
            fields          TEXT NOT NULL,
            answered_option INTEGER,
            answered_by     TEXT,
            answered_ts     TEXT,
            pushed_ts       TEXT,
            push_attempts   INTEGER NOT NULL DEFAULT 0,
            recovery_used   INTEGER NOT NULL DEFAULT 0,
            push_confirmed  INTEGER NOT NULL DEFAULT 0,
            blocking        INTEGER NOT NULL DEFAULT 0,
            consumed_ts     REAL,
            resolved_ts     TEXT,
            unconsumed_alarm_ts REAL,
            unconsumed_alert_ts REAL,
            snoozed_ts      TEXT,
            lapse_reason    TEXT,
            lapse_note      TEXT,
            discussing_ts   TEXT,
            explain_round   INTEGER
        );
        CREATE INDEX IF NOT EXISTS asks_window_state_idx
            ON asks(tmux_window_id, state);
        CREATE INDEX IF NOT EXISTS asks_gate_state_idx
            ON asks(gate_key, state);
        "#,
    )?;

    // Tolerant migration (code-review #4; parity with ask_store.py's ADD-COLUMN block). A DB created by
    // an EARLIER Rust build that shipped the table without one of the lifecycle columns must gain it on
    // upgrade rather than fail at runtime on a missing column. Guarded by PRAGMA table_info so init stays
    // idempotent and never throws "duplicate column". (Fresh DBs get every column from CREATE TABLE
    // above; this only fires on an old file.)
    let existing: std::collections::HashSet<String> = {
        let mut stmt = conn.prepare("PRAGMA table_info(asks)")?;
        let cols = stmt.query_map([], |r| r.get::<_, String>("name"))?;
        let mut set = std::collections::HashSet::new();
        for c in cols {
            set.insert(c?);
        }
        set
    };
    for (col, ddl) in [
        // PR-A (tmux-retirement): the raising session/conversation id. Migration-safe — an existing DB (incl.
        // the live asks-rust.sqlite3) gains the column with NULL for every prior row. WRITE-ONLY in PR-A:
        // nothing reads it, so a NULL backfill is inert.
        ("conversation_id", "ALTER TABLE asks ADD COLUMN conversation_id TEXT"),
        ("push_attempts", "ALTER TABLE asks ADD COLUMN push_attempts INTEGER NOT NULL DEFAULT 0"),
        ("recovery_used", "ALTER TABLE asks ADD COLUMN recovery_used INTEGER NOT NULL DEFAULT 0"),
        ("push_confirmed", "ALTER TABLE asks ADD COLUMN push_confirmed INTEGER NOT NULL DEFAULT 0"),
        ("blocking", "ALTER TABLE asks ADD COLUMN blocking INTEGER NOT NULL DEFAULT 0"),
        ("consumed_ts", "ALTER TABLE asks ADD COLUMN consumed_ts REAL"),
        // The universal "resolved everywhere" flag. Migration-safe: an existing DB (incl. the live
        // asks-rust.sqlite3) gains the column with NULL for every prior row, so nothing is retroactively
        // marked resolved.
        ("resolved_ts", "ALTER TABLE asks ADD COLUMN resolved_ts TEXT"),
        // Reconcile alarm one-shot marker (DF-1/P0d): stamped when `sweep_unconsumed_approvals` has flagged
        // an approved-but-never-consumed answer, so the alarm fires at most once per ask. NULL on all prior
        // rows.
        (
            "unconsumed_alarm_ts",
            "ALTER TABLE asks ADD COLUMN unconsumed_alarm_ts REAL",
        ),
        // DURABLE RECONCILE ALERT (P0): when the phone alert for a flagged row was CONFIRMED handed to the
        // relay (or abandoned because its actionable window passed). NULL = still owed, so the sweep keeps
        // retrying it. Separate from `unconsumed_alarm_ts` precisely because that one is stamped at
        // DISCOVERY: recording delivery before delivering is what let a single relay blip silence an ask
        // forever.
        (
            "unconsumed_alert_ts",
            "ALTER TABLE asks ADD COLUMN unconsumed_alert_ts REAL",
        ),
        // DECIDE-LATER snooze stamp (SNOOZE-1). NULL on all prior rows — nothing is retroactively snoozed.
        ("snoozed_ts", "ALTER TABLE asks ADD COLUMN snoozed_ts TEXT"),
        // HONEST-LAPSE record (NEVER-TIMEOUT). When a live-selector card is genuinely superseded on the Mac
        // (the terminal prompt it mirrors was answered in the terminal or replaced), the row is NOT silently
        // expired: `mark_lapsed` stamps a machine reason + a plain-English note stating what happened and
        // when, so the decisions feed and any late tap get the honest story. NULL on all prior rows (the 4
        // historical bare-'expired' rows stay untouched, as ordered).
        ("lapse_reason", "ALTER TABLE asks ADD COLUMN lapse_reason TEXT"),
        ("lapse_note", "ALTER TABLE asks ADD COLUMN lapse_note TEXT"),
        // DISCUSSING stamp (Discuss-keeps-pending). NULL on all prior rows — nothing is retroactively marked
        // discussing.
        ("discussing_ts", "ALTER TABLE asks ADD COLUMN discussing_ts TEXT"),
        // EXPLAIN ROUNDS ("Explain this"). How many times the owner has said this card did not make sense.
        // NULL on all prior rows — nothing is retroactively unexplained, and NULL reads as 0.
        ("explain_round", "ALTER TABLE asks ADD COLUMN explain_round INTEGER"),
    ] {
        if !existing.contains(col) {
            conn.execute(ddl, [])?;
        }
    }

    // ── PR-C (tmux-retirement, off-tmux 3.x): CONVERSATION-AWARE PENDING
    // UNIQUENESS INDEXES ────────────────────────────────────────────────────
    //
    // The DB-enforced backstop for the live-gate and NORMALIZED pending dedup
    // (at most one pending row per scope+key) is re-keyed onto the AUTHORITATIVE
    // scope: `conversation_id` when the row carries one, `tmux_window_id` (@id)
    // only as the fallback for NULL-conversation rows (pre-PR-A rows, raw tabs,
    // older hooks). This is the schema half of PR-C: it FIXES the §1 collision —
    // two seam tabs share the literal `@detached`, so a same-command
    // gate_key/norm_key used to violate the (@detached, key) UNIQUE index and
    // collapse tab B's card onto tab A's row; keyed on the distinct
    // conversation_ids the two rows are now independent and BOTH cards survive.
    //
    // The two key spaces NEVER overlap for one row: a UUID conversation_id can
    // never equal an `@N`/`@detached` window id, and each row is matched by
    // exactly one of the two (its conversation_id if present, else its @id), so
    // nothing is orphaned across the authority flip.
    //
    // BEST-EFFORT throughout (each a separate statement, failure logged not
    // fatal): a legacy DB that somehow already holds duplicate pending rows must
    // not brick init — the in-process SELECT dedup under DB_LOCK still stands
    // (it is likewise conversation-authoritative), and the index lands on the
    // next clean init once the duplicates resolve.
    //
    // The two OLD `tmux_window_id`-only unique indexes are dropped exactly once,
    // gated on the schema-version bump, so a healthy v7+ DB never churns them.
    let stored_user_version_pre: i64 = conn.query_row("PRAGMA user_version", [], |r| r.get(0))?;
    if stored_user_version_pre < SCHEMA_VERSION {
        for drop in [
            "DROP INDEX IF EXISTS asks_pending_gate_idx",
            "DROP INDEX IF EXISTS asks_pending_norm_idx",
        ] {
            if let Err(e) = conn.execute(drop, []) {
                eprintln!("[ask-store] could not drop pre-PR-C index (non-fatal): {e}");
            }
        }
    }
    for (label, ddl) in [
        // LIVE-GATE uniqueness. Populated rows: unique per (conversation_id,
        // gate_key). This partial index ALSO serves `find_pending_by_conversation_gate`
        // on the now-hot conversation lookup path (PR-B review NIT #1). A NULL
        // conversation_id is NULL-distinct in a UNIQUE index, so NULL rows are
        // never constrained by it — they are covered by the @id fallback below.
        (
            "asks_pending_conv_gate_idx",
            "CREATE UNIQUE INDEX IF NOT EXISTS asks_pending_conv_gate_idx \
             ON asks(conversation_id, gate_key) \
             WHERE state = 'pending' AND conversation_id IS NOT NULL",
        ),
        // LIVE-GATE uniqueness, @id FALLBACK for NULL-conversation rows only.
        (
            "asks_pending_gate_idx",
            "CREATE UNIQUE INDEX IF NOT EXISTS asks_pending_gate_idx \
             ON asks(tmux_window_id, gate_key) \
             WHERE state = 'pending' AND conversation_id IS NULL",
        ),
        // NORMALIZED-dedup uniqueness (DD-1). Populated rows: unique per
        // (conversation_id, norm_key). Also serves `find_pending_by_conversation`.
        (
            "asks_pending_conv_norm_idx",
            "CREATE UNIQUE INDEX IF NOT EXISTS asks_pending_conv_norm_idx \
             ON asks(conversation_id, json_extract(fields, '$.norm_key')) \
             WHERE state = 'pending' AND blocking = 1 \
               AND conversation_id IS NOT NULL \
               AND json_extract(fields, '$.norm_key') IS NOT NULL",
        ),
        // NORMALIZED-dedup uniqueness, @id FALLBACK for NULL-conversation rows.
        (
            "asks_pending_norm_idx",
            "CREATE UNIQUE INDEX IF NOT EXISTS asks_pending_norm_idx \
             ON asks(tmux_window_id, json_extract(fields, '$.norm_key')) \
             WHERE state = 'pending' AND blocking = 1 \
               AND conversation_id IS NULL \
               AND json_extract(fields, '$.norm_key') IS NOT NULL",
        ),
    ] {
        if let Err(e) = conn.execute(ddl, []) {
            eprintln!("[ask-store] could not create {label} (non-fatal): {e}");
        }
    }

    // STORE INTEGRITY TRIGGERS (— see the section above `init_db`). The only layer a direct `sqlite3`
    // write cannot go around. FATAL on failure, unlike the index above: an index that fails to build
    // leaves a dedup that still works in-process, whereas a missing trigger leaves the inbox silently
    // forgeable, which is the whole defect. ATOMIC (review, B4): the batch DROPs then CREATEs, so a crash
    // or a BUSY between the two halves would leave the file with NO guards at all until some later init
    // happened to succeed — the exact window the guards exist to close. One transaction, or none of it.
    conn.execute_batch(&format!(
        "BEGIN IMMEDIATE;\n{}\nCOMMIT;",
        integrity_trigger_sql()
    ))?;

    // SELF-HEAL NUMERIC-TYPE NORMALIZATION (one-time per DB).
    //
    // Some customer DBs already hold rows with a TEXT value in a numeric column
    // (e.g. an empty-string "" in `answered_option`, a stringified float in
    // `consumed_ts`) written by a legacy path before the type discipline landed.
    // One such row 503-ed the ENTIRE Resolved-inbox query (`list_resolved`), so
    // those customers see a permanently blank inbox. The read-side coercing
    // accessors (`coerce_*`) already stop a single bad row from erroring a query,
    // but this normalization additionally REPAIRS the stored data in place so the
    // corruption is gone rather than merely tolerated on every read.
    //
    // Gated on `PRAGMA user_version < SCHEMA_VERSION` so it runs exactly ONCE per
    // DB after this upgrade (init sets `user_version = SCHEMA_VERSION` below), and
    // is cheap: `typeof(col) = 'text'` touches ONLY the offending rows — zero on a
    // clean/fresh DB. Idempotent by construction (re-running finds no TEXT rows).
    let stored_user_version: i64 = conn.query_row("PRAGMA user_version", [], |r| r.get(0))?;
    if stored_user_version < SCHEMA_VERSION {
        for (col, heal_to) in NUMERIC_COLUMNS_HEAL {
            // `col`/`heal_to` are compile-time constants, never user input — no
            // injection surface. `typeof()` is index-free but the predicate keeps
            // the scan to the rare corrupt rows in practice.
            conn.execute(
                &format!("UPDATE asks SET {col} = {heal_to} WHERE typeof({col}) = 'text'"),
                [],
            )?;
        }
    }

    conn.execute(&format!("PRAGMA user_version = {SCHEMA_VERSION}"), [])?;
    Ok(())
}

// ---------------------------------------------------------------------------
// TYPE-COERCING COLUMN ACCESSORS (read-side resilience).
//
// SQLite is dynamically typed: a numeric-affinity column can end up holding a TEXT value if some past
// writer bound a String (e.g. an empty-string "" or a stringified number) instead of an
// integer/float/NULL. rusqlite's default `row.get::<_, i64>()` / `get::<_, Option<f64>>()` accessors
// REJECT such a value with `InvalidColumnType(Text, ...)`. That error propagated out of
// `row_to_record`, and because `list_resolved` (and every other list query) does `for r in rows {
// out.push(r?); }`, ONE legacy-corrupt row `?`-bailed the WHOLE query — 503-ing the entire Resolved
// inbox / pending feed (live incident: the user's phone inbox was blank).
//
// These accessors coerce INTEGER / REAL / NULL / a parseable TEXT into the
// target numeric type, and treat an unparseable / empty TEXT (or a BLOB) as
// the sane default (None for nullable columns, the provided default for a
// NOT NULL flag). A single corrupt row now DEGRADES to a sane value instead of
// erroring the entire query. Combined with the write-side type discipline (all
// binds are i64/f64/Option) and the one-time self-heal migration in `init_db`,
// a corrupt row can neither recur nor blank the inbox.

/// Coerce a column to `Option<i64>` for a NULLABLE integer column
/// (`answered_option`). NULL / unparseable-TEXT / BLOB → None.
fn coerce_opt_i64(row: &rusqlite::Row, col: &str) -> rusqlite::Result<Option<i64>> {
    use rusqlite::types::ValueRef;
    Ok(match row.get_ref(col)? {
        ValueRef::Null => None,
        ValueRef::Integer(i) => Some(i),
        ValueRef::Real(f) => Some(f as i64),
        ValueRef::Text(b) => std::str::from_utf8(b)
            .ok()
            .and_then(|s| s.trim().parse::<i64>().ok()),
        ValueRef::Blob(_) => None,
    })
}

/// Coerce a column to `Option<f64>` for a NULLABLE real column (`consumed_ts`).
/// NULL / unparseable-TEXT / BLOB → None.
fn coerce_opt_f64(row: &rusqlite::Row, col: &str) -> rusqlite::Result<Option<f64>> {
    use rusqlite::types::ValueRef;
    Ok(match row.get_ref(col)? {
        ValueRef::Null => None,
        ValueRef::Integer(i) => Some(i as f64),
        ValueRef::Real(f) => Some(f),
        ValueRef::Text(b) => std::str::from_utf8(b)
            .ok()
            .and_then(|s| s.trim().parse::<f64>().ok()),
        ValueRef::Blob(_) => None,
    })
}

/// Coerce a column to `i64` for a NOT NULL integer flag (`window_index`,
/// `push_attempts`, `recovery_used`, `push_confirmed`, `blocking`). A NULL /
/// unparseable-TEXT / BLOB falls back to `default` rather than erroring the row.
fn coerce_i64(row: &rusqlite::Row, col: &str, default: i64) -> rusqlite::Result<i64> {
    use rusqlite::types::ValueRef;
    Ok(match row.get_ref(col)? {
        ValueRef::Null => default,
        ValueRef::Integer(i) => i,
        ValueRef::Real(f) => f as i64,
        ValueRef::Text(b) => std::str::from_utf8(b)
            .ok()
            .and_then(|s| s.trim().parse::<i64>().ok())
            .unwrap_or(default),
        ValueRef::Blob(_) => default,
    })
}

fn row_to_record(row: &rusqlite::Row) -> rusqlite::Result<AskRecord> {
    let fields_str: String = row.get("fields")?;
    let fields = serde_json::from_str(&fields_str).unwrap_or(serde_json::Value::Null);
    Ok(AskRecord {
        ask_id: row.get("ask_id")?,
        source: row.get("source")?,
        tmux_session: row.get("tmux_session")?,
        tmux_window_id: row.get("tmux_window_id")?,
        // PR-A: nullable, NULL on every pre-existing row (write-only field).
        conversation_id: row.get("conversation_id")?,
        // Numeric columns go through the coercing accessors so a legacy row
        // that stored TEXT in a numeric column degrades gracefully instead of
        // 503-ing the whole list query (see the accessor docs above).
        window_index: coerce_i64(row, "window_index", 0)?,
        gate_key: row.get("gate_key")?,
        state: row.get("state")?,
        created_ts: row.get("created_ts")?,
        fields,
        answered_option: coerce_opt_i64(row, "answered_option")?,
        answered_by: row.get("answered_by")?,
        answered_ts: row.get("answered_ts")?,
        pushed_ts: row.get("pushed_ts")?,
        push_attempts: coerce_i64(row, "push_attempts", 0)?,
        recovery_used: coerce_i64(row, "recovery_used", 0)?,
        push_confirmed: coerce_i64(row, "push_confirmed", 0)?,
        blocking: coerce_i64(row, "blocking", 0)?,
        consumed_ts: coerce_opt_f64(row, "consumed_ts")?,
        unconsumed_alarm_ts: coerce_opt_f64(row, "unconsumed_alarm_ts")?,
        resolved_ts: row.get("resolved_ts")?,
        snoozed_ts: row.get("snoozed_ts")?,
        discussing_ts: row.get("discussing_ts")?,
        explain_round: coerce_i64(row, "explain_round", 0)?.max(0) as u32,
        lapse_reason: row.get("lapse_reason")?,
        lapse_note: row.get("lapse_note")?,
    })
}

const SELECT_ALL: &str = "ask_id, source, tmux_session, tmux_window_id, window_index, \
    conversation_id, \
    gate_key, state, created_ts, fields, answered_option, answered_by, answered_ts, \
    pushed_ts, push_attempts, recovery_used, push_confirmed, blocking, consumed_ts, \
    unconsumed_alarm_ts, \
    resolved_ts, snoozed_ts, lapse_reason, lapse_note, discussing_ts, explain_round";

/// Persist a new PENDING ask. Returns (record, created). Idempotent on the
/// (tmux_window_id, gate_key) live gate — a duplicate emission resolves to the
/// existing pending ask (created=false). Port of `create_ask`: INSERT, and on
/// the UNIQUE-partial-index collision, re-query the winner (never check-then-act).
#[allow(clippy::too_many_arguments)]
pub fn create_ask(
    path: &PathBuf,
    source: &str,
    tmux_session: &str,
    tmux_window_id: &str,
    window_index: i64,
    gate_key: &str,
    fields: &serde_json::Value,
    created_ts: Option<&str>,
    blocking: bool,
) -> Result<(AskRecord, bool), StoreError> {
    if tmux_window_id.is_empty() {
        return Err(StoreError::MissingWindowId);
    }
    if gate_key.is_empty() {
        return Err(StoreError::MissingGateKey);
    }
    let ts = created_ts.map(|s| s.to_string()).unwrap_or_else(now_iso);
    let ask_id = new_ask_id();
    // WHO ASKED — seed the requester set from the incoming `agent_id` (absent = the session's own main
    // thread, a real identity). Derived HERE, in the store, rather than expected from the caller: the
    // hook's `post_ask` is an allowlist and not a passthrough, so a key it does not know is silently
    // dropped, and a routing decision must not depend on remembering to widen a list somewhere else.
    let seeded_fields = {
        let token = requester_token(fields.get("agent_id").and_then(|v| v.as_str()));
        match (fields.as_object(), requesters_with(fields, &token)) {
            (Some(obj), Some(set)) => {
                let mut obj = obj.clone();
                obj.insert(REQUESTERS_KEY.into(), serde_json::json!(set));
                serde_json::Value::Object(obj)
            }
            // A non-object blob is left exactly as it was: the stamp must never
            // be able to break a card that would otherwise have been raised.
            _ => fields.clone(),
        }
    };
    let fields = &seeded_fields;
    // Compact JSON (separators (",", ":")) to match the Python store's blob.
    let fields_json = serde_json::to_string(fields).unwrap_or_else(|_| "{}".to_string());

    let _g = db_lock();
    let conn = connect(path)?;

    // NORMALIZED pending dedup (DD-1). The (window, gate_key) unique index below only catches a
    // BYTE-IDENTICAL re-emission; a retried command with incidental textual drift (dropped debug prefix,
    // `~` vs the absolute home path) carries a different gate_key and used to mint a SECOND ask + a
    // second card for the same action while the first was still pending. When the incoming BLOCKING ask
    // carries a `norm_key` (the conservative normalized identity the hook computes), a pending BLOCKING
    // ask in the SAME window with the SAME norm_key is the same action — resolve to it (created=false)
    // exactly like the exact-key dedup. Scoped to the window so two tabs never share a card, and inert
    // when either side has no norm_key. The SELECT runs under DB_LOCK (single-process by design); the
    // `asks_pending_norm_idx` UNIQUE expression index below is the DB-enforced backstop should a second
    // process ever write this file — its ConstraintViolation is folded into the same dedup arm.
    let norm_key_in = fields
        .get("norm_key")
        .and_then(|v| v.as_str())
        .map(str::trim)
        .filter(|s| !s.is_empty());

    // CONVERSATION-ID (PR-A/PR-C, tmux-retirement). Lifted from the `fields` blob into a dedicated
    // NULLABLE column — the SAME derive-here idiom as the `agent_id` requester stamp above: the hook's
    // `post_ask` allowlist carries it in `fields`, and a routing decision must never depend on
    // remembering to widen a positional arg across ~250 call sites.
    //
    // PR-C AUTHORITY FLIP: `conversation_id` is now the AUTHORITATIVE dedup /
    // live-gate key when present; `tmux_window_id` (@id) is the FALLBACK used
    // ONLY for a NULL-conversation incoming (pre-PR-A rows, raw tabs, older
    // hooks). A missing/blank value stores NULL and matches other NULL rows via
    // the @id path — never a populated row, and never a NULL treated as a match.
    let conversation_id_in = fields
        .get("conversation_id")
        .and_then(|v| v.as_str())
        .map(str::trim)
        .filter(|s| !s.is_empty());

    if blocking {
        if let Some(nk) = norm_key_in {
            // PR-C: conversation_id is AUTHORITATIVE when present; @id only backs
            // the NULL-conversation case. Two seam tabs sharing `@detached` but
            // carrying DISTINCT conversation_ids no longer collide (the §1 fix):
            // each resolves to its OWN pending row, so both cards survive.
            let dedup_match = match conversation_id_in {
                Some(cid) => find_pending_by_conversation(&conn, cid, nk)?,
                None => find_pending_by_norm(&conn, tmux_window_id, nk)?,
            };
            if let Some(rec) = dedup_match {
                // DEDUP-1 UPDATE-IN-PLACE: a retry of the SAME resolved action (SAME conversation, or SAME @id when
                // NULL) refreshes the ONE existing pending card instead of merely bouncing off it — the stored
                // investigator brief now describes the LATEST retry (fresh prose allowed: the writer re-runs over the
                // refreshed brief), while the ask row identity (ask_id, created_ts, gate_key column, push claim)
                // stays byte-identical, so there is never a second card or a second push.
                let rec = refresh_pending_retry(&conn, rec, fields)?;
                return Ok((rec, false));
            }
        }
    }

    let insert = conn.execute(
        "INSERT INTO asks(ask_id, source, tmux_session, tmux_window_id, window_index, \
         conversation_id, gate_key, state, created_ts, fields, blocking) \
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, 'pending', ?8, ?9, ?10)",
        params![
            ask_id,
            source,
            tmux_session,
            tmux_window_id,
            window_index,
            conversation_id_in,
            gate_key,
            ts,
            fields_json,
            if blocking { 1 } else { 0 },
        ],
    );
    match insert {
        Ok(_) => {
            let rec = conn.query_row(
                &format!("SELECT {SELECT_ALL} FROM asks WHERE ask_id = ?1"),
                params![ask_id],
                row_to_record,
            )?;
            Ok((rec, true))
        }
        Err(rusqlite::Error::SqliteFailure(e, _))
            if e.code == rusqlite::ErrorCode::ConstraintViolation =>
        {
            // A UNIQUE partial index fired: a pending ask already exists for this
            // scope+key. PR-C: the scope is AUTHORITATIVELY conversation_id when
            // present (`asks_pending_conv_gate_idx` / `_conv_norm_idx`), else the
            // @id fallback (`asks_pending_gate_idx` / `_norm_idx`). Re-query the
            // winner on that SAME authoritative key (never check-then-act, and
            // never by @id when a conversation_id is present — for seam tabs the
            // shared `@detached` would otherwise return an ARBITRARY tab's row
            // and misroute the collapse).
            let existing = match conversation_id_in {
                Some(cid) => find_pending_by_conversation_gate(&conn, cid, gate_key)?,
                None => find_pending_by_window_gate(&conn, tmux_window_id, gate_key)?,
            };
            let existing = match (existing, norm_key_in) {
                (Some(rec), _) => Some(rec),
                (None, Some(nk)) => {
                    // The cross-process norm backstop fired: apply the SAME
                    // DEDUP-1 retry refresh as the in-process arm above, on the
                    // authoritative (conversation-or-@id) key.
                    let m = match conversation_id_in {
                        Some(cid) => find_pending_by_conversation(&conn, cid, nk)?,
                        None => find_pending_by_norm(&conn, tmux_window_id, nk)?,
                    };
                    match m {
                        Some(rec) => Some(refresh_pending_retry(&conn, rec, fields)?),
                        None => None,
                    }
                }
                (None, None) => None,
            };
            match existing {
                // DEDUP-1 REPEAT COUNT (fix/card-flood-dedupe): an EXACT-key collapse (byte-identical re-emission —
                // same window, same gate_key) also records the absorbed retry, so the one card can say "asked N
                // times" instead of the flood it replaced. Reattributed on this arm too (see
                // `refresh_pending_retry`): an EXACT-key collapse is still "somebody asked again", and the somebody
                // may not be who asked first.
                Some(rec) => Ok((
                    bump_pending_retry_count(
                        &conn,
                        rec,
                        fields.get("agent_id").and_then(|v| v.as_str()),
                    )?,
                    false,
                )),
                None => Err(StoreError::Sqlite(rusqlite::Error::SqliteFailure(e, None))),
            }
        }
        Err(e) => Err(StoreError::Sqlite(e)),
    }
}

/// Single-ask lookup (port of get_ask). Read path — own connection, no lock.
pub fn get_ask(path: &PathBuf, ask_id: &str) -> Result<Option<AskRecord>, StoreError> {
    let conn = connect(path)?;
    let rec = conn
        .query_row(
            &format!("SELECT {SELECT_ALL} FROM asks WHERE ask_id = ?1"),
            params![ask_id],
            row_to_record,
        )
        .optional()?;
    Ok(rec)
}

/// Every pending ask, newest first — the GET /asks/pending inbox feed (port of
/// list_pending). Optional window_index filter. Cross-session by design.
pub fn list_pending(
    path: &PathBuf,
    limit: i64,
    window_index: Option<i64>,
) -> Result<Vec<AskRecord>, StoreError> {
    let conn = connect(path)?;
    let mut out = Vec::new();
    match window_index {
        None => {
            // AUTHORITATIVE RESOLVED FILTER: `resolved_ts IS NULL` is the single source of truth for "still in
            // the inbox". It is STRICTER than the old `state = 'pending'` alone: a just-answered card has
            // resolved_ts set in the SAME UPDATE as its state flip, so there is no window where it is
            // non-pending-yet-resolved-NULL — the 3s poll can never re-surface a card the tap already resolved.
            // We keep `state = 'pending'` too (a resolved row is never pending) so the existing partial index
            // still serves the query.
            let mut stmt = conn.prepare(&format!(
                "SELECT {SELECT_ALL} FROM asks WHERE state = 'pending' \
                 AND resolved_ts IS NULL ORDER BY created_ts DESC, rowid DESC LIMIT ?1"
            ))?;
            let rows = stmt.query_map(params![limit], row_to_record)?;
            for r in rows {
                out.push(r?);
            }
        }
        Some(w) => {
            let mut stmt = conn.prepare(&format!(
                "SELECT {SELECT_ALL} FROM asks WHERE state = 'pending' \
                 AND resolved_ts IS NULL AND window_index = ?1 \
                 ORDER BY created_ts DESC, rowid DESC LIMIT ?2"
            ))?;
            let rows = stmt.query_map(params![w, limit], row_to_record)?;
            for r in rows {
                out.push(r?);
            }
        }
    }
    Ok(out)
}

/// Every RESOLVED ask, newest first — the GET /asks/resolved history feed, the
/// mirror of `list_pending` for the inbox's Resolved section. "Resolved" is any
/// non-pending row (answered or expired); the response shape is IDENTICAL to
/// `list_pending` (same SELECT_ALL column list, same row_to_record projection),
/// so the iOS render half can merge it into the inbox unchanged.
///
/// Ordering is `COALESCE(resolved_ts, answered_ts, created_ts) DESC`: the `resolved_ts` universal-drop
/// stamp is the truth for "when it left the inbox", but older rows pre-date that column and carry NULL
/// there, so we fall back to `answered_ts` then `created_ts` to keep history ALL-inclusive and still
/// newest-first. Cross-session by design, bounded by `limit`.
// `find_by_gate_key` lived here. It answered "have we already asked this?" for ONE gate key, keyed
// and unbounded, and it existed because the set-release-class card had been answering that question
// with a 500-row scan: the twelve answers minted had 529 newer rows on top of them, fell out of the
// window, and every repo was asked all over again.
//
// That card is retired and its mint deleted, which left this function with zero
// callers and zero tests. It is `pub` in its own crate, so neither `dead_code`
// nor the dead-in-prod ratchet could see it — the ratchet needs at least one TEST
// reference to report a symbol, so 0 production AND 0 test references is a blind
// spot, not a pass. Deleted under the same rule this change applies elsewhere:
// "we will wire it up later" is not a reason to keep a symbol alive. Git history
// has it, and the `asks(gate_key, state)` index it used is still there for the
// next keyed lookup that genuinely needs one.
pub fn list_resolved(path: &PathBuf, limit: i64) -> Result<Vec<AskRecord>, StoreError> {
    let conn = connect(path)?;
    let mut out = Vec::new();
    let mut stmt = conn.prepare(&format!(
        "SELECT {SELECT_ALL} FROM asks WHERE state != 'pending' \
         ORDER BY COALESCE(resolved_ts, answered_ts, created_ts) DESC LIMIT ?1"
    ))?;
    let rows = stmt.query_map(params![limit], row_to_record)?;
    for r in rows {
        out.push(r?);
    }
    Ok(out)
}

/// Every PENDING card that is being HELD BACK waiting for its writer, OLDEST
/// FIRST — the durable rescue's selection.
///
/// KEYED ON WHAT THE HOLD IS KEYED ON. A card is hidden from every surface by `card_writer_pending`,
/// which `card_needs_writer` stamps on every `owlka_card` — and the writer's own predicate
/// deliberately STOPPED requiring `permission_floor_pending`, after a marker-less card shipped the
/// bare floor. Selecting on that marker would therefore have moved the silent ceiling from the batch
/// size into the WHERE clause: a held, unwritten, marker-less card would be invisible to the very
/// sweep built to rescue it (independent review). The rescue and the hold now agree, and a
/// `review_pending` hand-off row is excluded because the reviewer continuation owns it, not the
/// writer.
///
/// Scoped in SQL rather than filtered in Rust on top of the newest-first inbox
/// feed: an unwritten card sitting behind 200 newer pending rows would never
/// have been reached. Oldest-first because the card that has waited longest is
/// the one most likely to be blocking someone.
pub fn list_unwritten_floor_cards(
    path: &PathBuf,
    limit: i64,
    offset: i64,
) -> Result<Vec<AskRecord>, StoreError> {
    let _g = db_lock();
    let conn = connect(path)?;
    let mut stmt = conn.prepare(&format!(
        "SELECT {SELECT_ALL} FROM asks \
         WHERE state = 'pending' AND resolved_ts IS NULL \
           AND json_extract(fields, '$.card_writer_pending') = 1 \
           AND json_extract(fields, '$.tool') = 'owlka_card' \
           AND COALESCE(json_extract(fields, '$.decision_card_upgraded'), 0) <> 1 \
           AND COALESCE(json_extract(fields, '$.review_pending'), 0) <> 1 \
         ORDER BY created_ts ASC, rowid ASC LIMIT ?1 OFFSET ?2"
    ))?;
    let rows = stmt.query_map(params![limit, offset.max(0)], row_to_record)?;
    Ok(rows.collect::<Result<Vec<_>, _>>()?)
}

/// Every ask, newest-first by COALESCE(answered_ts, created_ts), bounded by
/// `limit` — the read the Owlka Decisions feed consumes (port of
/// `decisions.py::_read_ask_store`). Read path: own connection, no lock; if the
/// DB file does not exist yet this returns an empty Vec (a fresh box has no
/// decisions). Unlike `list_pending` it returns ALL states (answered/pending/
/// expired) so the feed can render the human's terminal decisions, not just the
/// live inbox.
pub fn read_for_feed(path: &PathBuf, limit: i64) -> Result<Vec<AskRecord>, StoreError> {
    if !path.exists() {
        return Ok(Vec::new());
    }
    let conn = connect(path)?;
    let mut out = Vec::new();
    let mut stmt = conn.prepare(&format!(
        "SELECT {SELECT_ALL} FROM asks \
         ORDER BY COALESCE(answered_ts, created_ts) DESC LIMIT ?1"
    ))?;
    let rows = stmt.query_map(params![limit], row_to_record)?;
    for r in rows {
        out.push(r?);
    }
    Ok(out)
}

/// All pending BLOCKING asks, newest first (port of find_pending_blocking) —
/// the tap resolution source for refused-at-gate asks.
///
/// PARITY NOTE (code-review #3): the default limit 50 is EXACT parity with Python's
/// `find_pending_blocking(limit=50)` — the tap-resolution scan is bounded identically on both brains,
/// so behaviour matches byte-for- byte. A backlog of >50 simultaneously-pending blocking asks is not a
/// state the gate reaches in practice (a refused command produces one blocking ask and waits for the
/// user); the cap matches the source of truth rather than diverging from it. If that invariant ever
/// changes, change it in lockstep with the conv-server, not unilaterally here.
pub fn find_pending_blocking(path: &PathBuf, limit: i64) -> Result<Vec<AskRecord>, StoreError> {
    let conn = connect(path)?;
    let mut stmt = conn.prepare(&format!(
        "SELECT {SELECT_ALL} FROM asks WHERE state = 'pending' AND blocking = 1 \
         AND resolved_ts IS NULL ORDER BY created_ts DESC, rowid DESC LIMIT ?1"
    ))?;
    let rows = stmt.query_map(params![limit], row_to_record)?;
    let mut out = Vec::new();
    for r in rows {
        out.push(r?);
    }
    Ok(out)
}

/// All pending NON-blocking asks, newest first — the tap-resolution source for
/// the NON-blocking cards (owlka_card permission floors, AskUserQuestion /
/// decision-upgrade cards, native_fallback cards). Exact mirror of
/// [`find_pending_blocking`] with `blocking = 0`: same `resolved_ts IS NULL`
/// live filter, same newest-first ordering, same 50-cap the caller passes.
///
/// WHY (DF-1 for non-blocking): a non-blocking card carries `blocking = 0`, so
/// `find_pending_blocking` never returned it and a phone tap could not resolve
/// it by ask-id identity — `resolved_ts` was never stamped and `/asks/pending`
/// re-served the card every poll. A tap resolves a non-blocking card the SAME
/// way as a blocking one (prompt_id is derived from the ask_id, window ignored);
/// only the `blocking` filter differs, so the two stay siblings.
pub fn find_pending_nonblocking(path: &PathBuf, limit: i64) -> Result<Vec<AskRecord>, StoreError> {
    let conn = connect(path)?;
    let mut stmt = conn.prepare(&format!(
        "SELECT {SELECT_ALL} FROM asks WHERE state = 'pending' AND blocking = 0 \
         AND resolved_ts IS NULL ORDER BY created_ts DESC, rowid DESC LIMIT ?1"
    ))?;
    let rows = stmt.query_map(params![limit], row_to_record)?;
    let mut out = Vec::new();
    for r in rows {
        out.push(r?);
    }
    Ok(out)
}

/// The current pending ask for a window, or None (port of
/// `find_pending_for_window`) — the `/tmux-windows` pending_prompt projection
/// source. At most one pending per (window, gate_key); if several gates somehow
/// stacked, the most recent wins. Matched by `tmux_window_id` (the tmux `@N`),
/// NOT `window_index` — byte-identical to the Python lookup. Read path: own
/// connection, no write lock (the hot tab-bar poll, parity with the Python
/// `_connect_ro()` finding #6 — serialising it behind the writer is needless).
pub fn find_pending_for_window(
    path: &PathBuf,
    tmux_window_id: &str,
) -> Result<Option<AskRecord>, StoreError> {
    // WAIT-FOR-WRITER HOLD ON THIS SURFACE TOO (NO-FLOOR amendment). This is the per-window
    // pending-prompt projection — the surface that leaked the `__pycache__` FLOOR card to the phone ~22s
    // after create while `list_pending` correctly held it: the hold filter only existed on
    // `/asks/pending`. A row still being written (`card_writer_pending`) must be invisible on EVERY serve
    // surface until the writer lands the final content (the ask stays pending-assessment; the background
    // upgrade seam still sees held rows via the unfiltered store feed). We scan the newest few pending
    // rows and return the newest NON-HELD one — in practice a window has at most one pending gate row.
    let conn = connect(path)?;
    let mut stmt = conn.prepare(&format!(
        "SELECT {SELECT_ALL} FROM asks WHERE tmux_window_id = ?1 \
         AND state = 'pending' ORDER BY created_ts DESC, rowid DESC LIMIT 5"
    ))?;
    let rows = stmt.query_map(params![tmux_window_id], row_to_record)?;
    for r in rows {
        let rec = r?;
        if !rec.is_held_for_writer() {
            return Ok(Some(rec));
        }
    }
    Ok(None)
}

/// Native mirror of [`find_pending_for_window`], keyed on `conversation_id`
/// instead of the tmux `@N` (Wave S, off-tmux PR-F: `native_pending_prompt`'s
/// projection source). Same 5-row newest-first scan, same
/// wait-for-writer hold filter (`is_held_for_writer`), same "at most one
/// pending gate row per identity in practice" contract — this is the
/// `pending_prompt` projection for a seam tab resolved by its durable
/// `conversation_id` rather than the tmux window id a fresh server
/// reallocates.
///
/// Deliberately does NOT reuse [`find_pending_by_conversation_gate`] or
/// [`find_pending_by_conversation`]: both are gate-key/norm-key SCOPED
/// lookups for the live-gate/dedup paths, and this caller (like
/// `find_pending_for_window` it mirrors) has no gate_key to filter on and
/// wants the newest ANY-gate pending row for the identity — a gate filter
/// here would silently drop a real pending card whose gate_key the caller
/// never had.
pub fn find_pending_by_conversation_window(
    path: &PathBuf,
    conversation_id: &str,
) -> Result<Option<AskRecord>, StoreError> {
    let conn = connect(path)?;
    let mut stmt = conn.prepare(&format!(
        "SELECT {SELECT_ALL} FROM asks WHERE conversation_id = ?1 \
         AND state = 'pending' ORDER BY created_ts DESC, rowid DESC LIMIT 5"
    ))?;
    let rows = stmt.query_map(params![conversation_id], row_to_record)?;
    for r in rows {
        let rec = r?;
        if !rec.is_held_for_writer() {
            return Ok(Some(rec));
        }
    }
    Ok(None)
}

/// The NEWEST ask (ANY state) for a (window, gate_key) pair — the native-selector mint's dedup read
/// (Target-0 channel fix). The persisted native-prompt capture keys its rows on a fingerprint-derived
/// gate_key; before minting, the caller checks whether the SAME prompt in the SAME window already has
/// a row:
///   * pending  → serve it (never mint a duplicate);
///   * resolved recently → the prompt was just answered and the pane simply has
///     not redrawn yet — project nothing rather than resurrect a new card.
/// Read path: own connection, no write lock.
pub fn find_latest_for_window_gate(
    path: &PathBuf,
    tmux_window_id: &str,
    gate_key: &str,
) -> Result<Option<AskRecord>, StoreError> {
    let conn = connect(path)?;
    let rec = conn
        .query_row(
            &format!(
                "SELECT {SELECT_ALL} FROM asks WHERE tmux_window_id = ?1 \
                 AND gate_key = ?2 ORDER BY created_ts DESC, rowid DESC LIMIT 1"
            ),
            params![tmux_window_id, gate_key],
            row_to_record,
        )
        .optional()?;
    Ok(rec)
}

/// Recently ANSWERED blocking asks, newest first (port of find_answered_blocking).
pub fn find_answered_blocking(path: &PathBuf, limit: i64) -> Result<Vec<AskRecord>, StoreError> {
    let conn = connect(path)?;
    let mut stmt = conn.prepare(&format!(
        "SELECT {SELECT_ALL} FROM asks WHERE state = 'answered' AND blocking = 1 \
         ORDER BY answered_ts DESC, rowid DESC LIMIT ?1"
    ))?;
    let rows = stmt.query_map(params![limit], row_to_record)?;
    let mut out = Vec::new();
    for r in rows {
        out.push(r?);
    }
    Ok(out)
}

/// Recently ANSWERED NON-blocking asks, newest first — the idempotent-re-tap
/// source for the non-blocking case (mirror of [`find_answered_blocking`] with
/// `blocking = 0`). A re-tap of an already-answered non-blocking accept/reject
/// must resolve to 200 already_answered / 409 conflict just like the blocking
/// case, not fall through to a 409 stale.
pub fn find_answered_nonblocking(path: &PathBuf, limit: i64) -> Result<Vec<AskRecord>, StoreError> {
    let conn = connect(path)?;
    let mut stmt = conn.prepare(&format!(
        "SELECT {SELECT_ALL} FROM asks WHERE state = 'answered' AND blocking = 0 \
         ORDER BY answered_ts DESC, rowid DESC LIMIT ?1"
    ))?;
    let rows = stmt.query_map(params![limit], row_to_record)?;
    let mut out = Vec::new();
    for r in rows {
        out.push(r?);
    }
    Ok(out)
}

/// Resolve an ask as answered (port of mark_answered). Returns true iff a
/// PENDING ask was transitioned; false if missing or already terminal (a second
/// tap is a no-op — the stale-tap semantics).
///
/// UNIFIED RESOLVE: this is the answer sink for EVERY non-consume resolution — a phone tap, an
/// AskUserQuestion keystroke answer, and a Mac-side answer all land here. It now stamps `resolved_ts`
/// in the SAME atomic UPDATE as the state transition, so the "answered" transition and the universal
/// "drop it everywhere" signal can never diverge. `/asks/pending` filters on `resolved_ts IS NULL`, so
/// an answered card leaves the inbox the instant this returns true — killing the 3s-poll re-surface
/// race the iOS optimistic-hide used to paper over. The resolve happens ONLY when the UPDATE confirms
/// (a pending row was transitioned); it is never a silent drop (chosen default for the AskUserQuestion
/// path — resolve only AFTER the DB-mark).
///
/// TIMESTAMP VALIDATION AT THE WRITE. `answered_ts` is not
/// decoration: it is the input to the approval AGE BOUND, to the
/// never-consumed alarm, and to the replay window. Every one of those readers
/// parses it with `unix_from_iso`, which is strict UTC — so a stamp it cannot
/// parse used to fail in three different directions from the same bytes (the
/// claim skipped its age check and APPROVED, the normalized honour refused, the
/// alarm went silent). The live store already holds rows whose `answered_ts` is
/// a bare epoch string, because this function wrote whatever the caller handed
/// it. It now REFUSES such a value: an unparseable stamp is a caller bug, and
/// rejecting it at the write is the only place one rule can serve all three
/// readers. Every live caller passes `None` (this function's own `now_iso`), so
/// this is protection, not a behaviour change.
pub fn mark_answered(
    path: &PathBuf,
    ask_id: &str,
    option: i64,
    by: &str,
    ts: Option<&str>,
) -> Result<bool, StoreError> {
    if let Some(supplied) = ts {
        if unix_from_iso(supplied).is_none() {
            return Err(StoreError::BadTimestamp(format!(
                "mark_answered: answered_ts {supplied:?} is not a parseable UTC ISO stamp \
                 (YYYY-MM-DDTHH:MM:SS[Z|+00:00]); refusing to store a timestamp the \
                 approval age bound and the reconcile alarm cannot read"
            )));
        }
    }
    let ts = ts.map(|s| s.to_string()).unwrap_or_else(now_iso);
    let _g = db_lock();
    let conn = connect(path)?;
    let n = conn.execute(
        "UPDATE asks SET state = 'answered', answered_option = ?1, answered_by = ?2, \
         answered_ts = ?3, resolved_ts = ?3 WHERE ask_id = ?4 AND state = 'pending'",
        params![option, by, ts, ask_id],
    )?;
    Ok(n > 0)
}

/// HONEST LAPSE (NEVER-TIMEOUT). The ONLY way a pending ask may leave the inbox without an answer —
/// and it is NEVER a timeout: the sole legitimate trigger is a live-selector card whose underlying
/// terminal prompt is POSITIVELY gone (answered in the terminal, or replaced by a different prompt),
/// i.e. the question is genuinely moot. The row does NOT silently vanish: it converts to an honest
/// terminal record — state 'expired' (the repurposed historic value, kept so `list_resolved`/feed
/// filters and old clients keep working) PLUS a machine `lapse_reason` and a plain-English
/// `lapse_note` stating what happened and when. The resolved feed shows the note, and a late tap gets
/// it back instead of a bare "stale" error.
///
/// The old bare `expire()` (state flip with no story) is DELETED — a pending
/// ask must never die silently, so every caller now states its reason.
/// Idempotent: only a row still `resolved_ts IS NULL` transitions; a double
/// lapse (or a lapse racing a late tap) is a no-op. Returns true iff a live
/// ask was lapsed.
pub fn mark_lapsed(
    path: &PathBuf,
    ask_id: &str,
    reason: &str,
    note: &str,
    ts: Option<&str>,
) -> Result<bool, StoreError> {
    // STORE INTEGRITY. A row cannot change state for a reason that exists nowhere in the source. Checked
    // BEFORE the write so the caller gets a named error rather than a SQLite trigger abort, and so the
    // ask stays PENDING — i.e. still answerable — when a caller gets this wrong. Failing towards the
    // owner still having the question is the safe direction.
    if !is_registered_lapse_reason(reason) {
        return Err(StoreError::UnregisteredLapseReason(reason.to_string()));
    }
    let ts = ts.map(|s| s.to_string()).unwrap_or_else(now_iso);
    let _g = db_lock();
    let conn = connect(path)?;
    let n = conn.execute(
        "UPDATE asks SET state = 'expired', resolved_ts = ?1, \
         lapse_reason = ?2, lapse_note = ?3 \
         WHERE ask_id = ?4 AND resolved_ts IS NULL",
        params![ts, reason, note, ask_id],
    )?;
    Ok(n > 0)
}

/// Resolve a still-live ask WITHOUT recording an answered option — the
/// "answered out-of-band / answered via the composer" path (the phone's
/// `discuss` action). Sets state to 'resolved' and stamps `resolved_ts` so the
/// card drops everywhere via the universal `resolved_ts IS NULL` filter, exactly
/// like an answered or expired card. Idempotent: only a row still
/// `resolved_ts IS NULL` is transitioned, so a double-discuss (or a discuss
/// racing a late accept/reject tap) is a no-op. Returns true iff a live ask was
/// resolved.
///
/// Distinct from `mark_answered`: there is NO answered_option here (the user
/// chose to keep talking in the composer rather than pick a numbered option), so
/// the row carries `state = 'resolved'` (not 'answered') and is excluded from
/// `find_answered_blocking`'s answered-option re-tap set. It still appears in
/// `list_resolved` (state != 'pending'), so the inbox history shows it.
pub fn mark_resolved_no_answer(
    path: &PathBuf,
    ask_id: &str,
    ts: Option<&str>,
) -> Result<bool, StoreError> {
    let ts = ts.map(|s| s.to_string()).unwrap_or_else(now_iso);
    let _g = db_lock();
    let conn = connect(path)?;
    let n = conn.execute(
        "UPDATE asks SET state = 'resolved', resolved_ts = ?1 \
         WHERE ask_id = ?2 AND resolved_ts IS NULL",
        params![ts, ask_id],
    )?;
    Ok(n > 0)
}

/// DECIDE-LATER / SNOOZE (SNOOZE-1). Stamp `snoozed_ts` on a STILL-LIVE pending ask. The row STAYS
/// pending — the gated process stays blocked, and Approve/Decline/Discuss all still resolve it later —
/// but:
///   * the push outbox excludes it (`list_unpushed_pending` filters
///     `snoozed_ts IS NULL`), so a snoozed card is never pushed or re-pushed;
///   * the envelope carries the additive `"snoozed": true`, so the phone
///     renders it INBOX-ONLY and never auto-pops it.
/// Idempotent-by-refresh: a re-snooze re-stamps the timestamp and returns true;
/// a resolved/answered/expired row is untouched (returns false — the card is
/// already gone, nothing to snooze).
pub fn mark_snoozed(path: &PathBuf, ask_id: &str, ts: Option<&str>) -> Result<bool, StoreError> {
    let ts = ts.map(|s| s.to_string()).unwrap_or_else(now_iso);
    let _g = db_lock();
    let conn = connect(path)?;
    let n = conn.execute(
        "UPDATE asks SET snoozed_ts = ?1 \
         WHERE ask_id = ?2 AND state = 'pending' AND resolved_ts IS NULL",
        params![ts, ask_id],
    )?;
    Ok(n > 0)
}

/// DISCUSS-KEEPS-PENDING. Stamp `discussing_ts` on a STILL-LIVE pending ask when the owner taps
/// "Discuss this". Modeled on [`mark_snoozed`], but ONLY the suppression is borrowed — the row is NOT
/// hidden from the inbox:
///   * the row STAYS `state='pending'` with `resolved_ts IS NULL`, so a later
///     Approve/Decline tap still resolves it via `mark_answered`/`claim_approval`
///     and `list_pending` STILL returns it (it remains quietly in the inbox —
///     not hidden, as a snooze would);
///   * the push outbox excludes it (`list_unpushed_pending` filters
///     `discussing_ts IS NULL`), so a discussing card is never pushed, re-pushed,
///     or collapse/clear-pushed — it stops nagging;
///   * the envelope carries the additive `"discussing": true`, so the phone/
///     desktop render it quietly inbox-only and never auto-pop it.
/// NO expiry/TTL (NEVER-TIME-OUT): a discussing gate card stays answerable
/// indefinitely, across restarts. Idempotent-by-refresh: a re-discuss re-stamps
/// and returns true; a resolved/answered/expired row is untouched (returns
/// false — nothing left to keep discussing).
pub fn mark_discussing(path: &PathBuf, ask_id: &str, ts: Option<&str>) -> Result<bool, StoreError> {
    let ts = ts.map(|s| s.to_string()).unwrap_or_else(now_iso);
    let _g = db_lock();
    let conn = connect(path)?;
    let n = conn.execute(
        "UPDATE asks SET discussing_ts = ?1 \
         WHERE ask_id = ?2 AND state = 'pending' AND resolved_ts IS NULL",
        params![ts, ask_id],
    )?;
    Ok(n > 0)
}

// ── "Explain this" ─────────────────────────────────────────────

/// How many times one card may be re-explained before the loop stops.
///
/// THREE, and the third is the last. Each round already receives every earlier
/// explanation, so by round four the agent has nothing new to say and would
/// simply restate round three — a repeat is not new information, and a loop
/// that keeps producing one burns the agent's turns while the reader's real
/// need is to ask a specific question. Past the cap the tap is honest and
/// cheap: the card stays pending and answerable, nothing is typed at the agent,
/// and the phone says so.
pub const EXPLAIN_ROUND_CAP: u32 = 3;

/// The outcome of an "Explain this" tap.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ExplainOutcome {
    /// Accepted; `round` is the round now in progress (1-based).
    Started { round: u32 },
    /// The cap is spent. Nothing was asked of the agent. `round` is the count
    /// already reached, and the card is STILL pending and answerable.
    Capped { round: u32 },
    /// No live pending row with that id — already answered, or never existed.
    NotPending,
}

/// Record an "Explain this" tap.
///
/// Does exactly what a Discuss tap does to the row's LIFECYCLE — stamps
/// `discussing_ts`, so the card stays `pending`, `resolved_ts IS NULL`, quiet,
/// inbox-visible and fully answerable by a later Approve or Decline — and adds
/// one to the explain counter. It resolves nothing and it approves nothing.
///
/// The increment and the cap check are ONE statement, so two taps racing (the
/// phone retrying, or two devices) cannot both pass a check-then-act and start
/// two rounds.
pub fn mark_explaining(
    path: &PathBuf,
    ask_id: &str,
    ts: Option<&str>,
) -> Result<ExplainOutcome, StoreError> {
    let ts = ts.map(|s| s.to_string()).unwrap_or_else(now_iso);
    let _g = db_lock();
    let conn = connect(path)?;
    // Atomic: bump ONLY while under the cap. `n == 0` means either the row is
    // gone/resolved or the cap is spent; the follow-up read tells them apart.
    let n = conn.execute(
        "UPDATE asks SET discussing_ts = ?1, \
                         explain_round = COALESCE(explain_round, 0) + 1 \
         WHERE ask_id = ?2 AND state = 'pending' AND resolved_ts IS NULL \
           AND COALESCE(explain_round, 0) < ?3",
        params![ts, ask_id, EXPLAIN_ROUND_CAP],
    )?;
    if n > 0 {
        let round: i64 = conn.query_row(
            "SELECT COALESCE(explain_round, 0) FROM asks WHERE ask_id = ?1",
            params![ask_id],
            |r| r.get(0),
        )?;
        return Ok(ExplainOutcome::Started { round: round.max(0) as u32 });
    }
    // Distinguish "capped" from "not pending" — a capped card is still a live
    // card and the phone must keep showing it as answerable.
    let row: Option<(String, Option<String>, i64)> = conn
        .query_row(
            "SELECT state, resolved_ts, COALESCE(explain_round, 0) FROM asks WHERE ask_id = ?1",
            params![ask_id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .optional()?;
    match row {
        Some((state, resolved, round)) if state == "pending" && resolved.is_none() => {
            // Still pending, so the only reason the UPDATE matched nothing is
            // the cap. Stamp discussing anyway: the owner did just tell us the
            // card is unclear, and that should still silence the push.
            conn.execute(
                "UPDATE asks SET discussing_ts = ?1 \
                 WHERE ask_id = ?2 AND state = 'pending' AND resolved_ts IS NULL",
                params![ts, ask_id],
            )?;
            Ok(ExplainOutcome::Capped { round: round.max(0) as u32 })
        }
        _ => Ok(ExplainOutcome::NotPending),
    }
}

/// Re-arm the card writer for a re-explanation, carrying the agent's answer.
///
/// Writes the agent's explanation into the SAME `investigator_agent_reason` slot
/// the hook fills at ask time (with the `explain_reply` provenance), clears
/// `decision_card_upgraded` so the writer seam treats the row as writable again,
/// and bumps `fields_version` so any writer still holding the older snapshot can
/// no longer commit over this one.
///
/// It is deliberately the SAME re-arm mechanism `refresh_pending_retry` uses for
/// a drifted retry: a re-explained card is a re-run of the ordinary writer with
/// better intent evidence, never a second card pipeline.
///
/// Returns `false` if the row moved on (answered, resolved, gone) — an
/// explanation that arrives after the owner has already decided changes nothing.
pub fn rearm_writer_with_explanation(
    path: &PathBuf,
    ask_id: &str,
    explanation: &str,
) -> Result<bool, StoreError> {
    let text = explanation.trim();
    if text.is_empty() {
        return Ok(false);
    }
    let _g = db_lock();
    let conn = connect(path)?;
    let n = conn.execute(
        &format!(
            "UPDATE asks SET fields = json_set( \
                 json_remove(fields, '$.decision_card_upgraded'), \
                 '$.investigator_agent_reason', ?1, \
                 '$.investigator_agent_reason_source', 'explain_reply', \
                 '$.{FIELDS_VERSION_KEY}', \
                 COALESCE(json_extract(fields, '$.{FIELDS_VERSION_KEY}'), 0) + 1) \
             WHERE ask_id = ?2 AND state = 'pending' AND resolved_ts IS NULL \
               AND json_valid(fields) AND json_type(fields) = 'object'"
        ),
        params![text, ask_id],
    )?;
    Ok(n > 0)
}

/// Reconcile-alarm threshold (DF-1/P0d): how long an APPROVED, blocking, hook-sourced answer may sit
/// UNCONSUMED before the sweep flags it. Independent of `NORM_APPROVAL_VALIDITY_SECS`: this alarm
/// fires only while the answer is still UNCONSUMED (`consumed_ts IS NULL`), i.e. NOTHING has re-run at
/// all — the FIRST, consuming claim is unbounded, so 30 minutes with no retry whatsoever is a real
/// "your tap went nowhere" signal, not a slow agent. The post-consume norm REPLAY window (now 1 hour)
/// governs a DIFFERENT phase (retries after the first consume) and never touches this alarm. (Live
/// case: the user approved a real ask at 17:11:31Z; the retry came 94 min later with drifted bytes,
/// consumed nothing, and NOTHING ever told him.)
pub const UNCONSUMED_ALARM_AFTER_SECS: i64 = 1800;

/// PURE PREDICATE — is this approval old enough to FLAG (log + JSONL record)?
///
/// `None` age = the row's `answered_ts` could not be parsed. That is treated as
/// DUE: an approval whose age cannot be established must not be silently
/// dropped (the failure this whole area suffers from is silence, not noise).
pub fn alarm_due(age_secs: Option<f64>) -> bool {
    match age_secs {
        Some(age) => age.is_finite() && age >= UNCONSUMED_ALARM_AFTER_SECS as f64,
        None => true,
    }
}

/// One flagged approved-but-never-consumed answer, as returned by
/// [`sweep_unconsumed_approvals`] for the caller to surface.
#[derive(Debug, Clone, PartialEq)]
pub struct UnconsumedApproval {
    pub ask_id: String,
    pub gate_key: String,
    pub answered_ts: String,
    /// Plain-language headline/summary from the card's fields ("" if unknown).
    pub summary: String,
    /// The card's command preview ("" if unknown).
    pub command: String,
    /// Age in seconds at the sweep's SINGLE clock read; `None` when
    /// `answered_ts` will not parse. Recorded in the reconcile JSONL so the
    /// operator record carries the discovery age it was flagged at.
    pub age_secs: Option<f64>,
}

/// DF-1/P0d reconcile alarm sweep: find every ask whose HUMAN APPROVAL was
/// never consumed by a retry within [`UNCONSUMED_ALARM_AFTER_SECS`], flag each
/// ONE-SHOT (stamps `unconsumed_alarm_ts`), and return them for surfacing.
///
/// Scope (deliberately narrow — zero false alarms over noise):
///   * `state='answered'`, `blocking=1`, `source='hook'` — the gate's
///     deny-and-retry protocol, the only flow where an approval EXPECTS a
///     consuming re-run (`claim_approval`).
///   * answered option's role ∈ APPROVE_ROLES — a DENY needs no consumption.
///   * NOT AskUserQuestion — a decision answer is delivered as a keystroke,
///     not claimed, so `consumed_ts` legitimately stays NULL there.
/// Idempotent + race-tolerant: the flag UPDATE re-checks `consumed_ts IS NULL`
/// so an approval consumed between SELECT and UPDATE is never flagged, and the
/// `unconsumed_alarm_ts IS NULL` guard makes the alarm at-most-once per ask.
pub fn sweep_unconsumed_approvals(
    path: &PathBuf,
    now_unix: i64,
) -> Result<Vec<UnconsumedApproval>, StoreError> {
    let _g = db_lock();
    let conn = connect(path)?;
    // ON-DISK ONLY. This sweep used to drive a phone push as well as the record, and the extra
    // `unconsumed_alert_ts IS NULL` term existed to keep a row selectable until that push was confirmed
    // delivered. The push is gone (it fired 44 times in one day, every one for an approval he HAD
    // answered), so the working set is exactly "not yet flagged" again — one marker, one shot, no retry
    // loop.
    //
    // BOUNDED BATCH (independent review). The whole loop holds DB_LOCK — which blocks every claim, answer
    // and card create — and the live store had a 322-row backlog, so `LIMIT` caps the work per tick and
    // the remainder is picked up on the next one, oldest first.
    let recs: Vec<AskRecord> = {
        let mut stmt = conn.prepare(&format!(
            "SELECT {SELECT_ALL} FROM asks \
             WHERE state = 'answered' AND blocking = 1 AND source = 'hook' \
               AND consumed_ts IS NULL AND answered_ts IS NOT NULL \
               AND unconsumed_alarm_ts IS NULL \
             ORDER BY answered_ts ASC, rowid ASC LIMIT ?1"
        ))?;
        let rows = stmt.query_map(params![MAX_SWEEP_BATCH], row_to_record)?;
        rows.collect::<Result<Vec<_>, _>>()?
    };
    // ONE clock read for the whole sweep: `now_unix` is the caller's, and every
    // age below is measured from it. The caller receives the age rather than
    // the raw stamp, so nothing downstream can re-read the clock and disagree.
    let mut out = Vec::new();
    for rec in recs {
        // SETTLE, DO NOT SKIP (independent review). These two are permanent non-candidates: an
        // AskUserQuestion answer is delivered as a keystroke and never claimed, and a DENY expects no
        // consuming retry. A bare `continue` left them unstamped and therefore selectable FOREVER — and since
        // the batch is now bounded and ordered oldest-first, they are exactly the rows that would fill it. 61
        // such rows already exist in the live store and one more arrives with every Decline; at 200 the batch
        // would be entirely silt and the alarm would go silently dead a second time, by a new mechanism.
        // Settling the marker takes them out of the working set for good.
        let never_a_candidate = rec.fields.get("tool").and_then(|v| v.as_str())
            == Some("AskUserQuestion")
            || answered_role(&rec)
                .as_deref()
                .map(|r| APPROVE_ROLES.contains(&r))
                != Some(true);
        if never_a_candidate {
            // The settle is PROPAGATED, not swallowed: a sweep that cannot write makes no progress, and reporting
            // success while the working set silently refills is how the first version of this alarm died
            // (independent review).
            conn.execute(
                "UPDATE asks SET unconsumed_alarm_ts = COALESCE(unconsumed_alarm_ts, ?1) \
                 WHERE ask_id = ?2",
                params![now_unix as f64, rec.ask_id],
            )?;
            continue;
        }
        let Some(answered_ts) = rec.answered_ts.clone() else {
            continue; // excluded in SQL; belt and braces
        };
        // TWO AGES, DELIBERATELY (independent review).
        //
        //  * `age_secs` — how long ago he ANSWERED. Reported as-is in the
        //    operator record; `None` when the stamp will not parse.
        //  * `record_age` — how long the ROW has existed, used ONLY to decide
        //    whether an undatable row is old enough to be worth RECORDING.
        //    Creation age is an UPPER bound on answer age, so it can prove a
        //    row is definitely old; it can never prove one is definitely stale.
        let age_secs = unix_from_iso(&answered_ts)
            .map(|answered| now_unix as f64 - answered)
            .filter(|a| a.is_finite());
        let record_age = age_secs.or_else(|| {
            unix_from_iso(&rec.created_ts)
                .map(|created| now_unix as f64 - created)
                .filter(|a| a.is_finite())
        });
        if !alarm_due(record_age) {
            continue; // still inside the retry grace window
        }
        // One-shot flag; re-checks consumed_ts so a claim racing this sweep wins.
        let n = conn.execute(
            "UPDATE asks SET unconsumed_alarm_ts = ?1 \
             WHERE ask_id = ?2 AND consumed_ts IS NULL AND unconsumed_alarm_ts IS NULL",
            params![now_unix as f64, rec.ask_id],
        )?;
        if n == 0 {
            continue; // consumed (or flagged) between SELECT and UPDATE
        }
        out.push(unconsumed_row(&rec, answered_ts, age_secs));
    }
    Ok(out)
}

/// How many rows one sweep may examine while holding [`DB_LOCK`]. The backlog
/// is drained oldest-first across ticks rather than in one long lock hold.
const MAX_SWEEP_BATCH: i64 = 200;

/// Project a flagged row into the caller-facing record.
fn unconsumed_row(
    rec: &AskRecord,
    answered_ts: String,
    age_secs: Option<f64>,
) -> UnconsumedApproval {
    let field_str = |k: &str| -> String {
        rec.fields.get(k).and_then(|v| v.as_str()).unwrap_or("").to_string()
    };
    let summary = {
        let h = field_str("headline");
        if h.is_empty() { field_str("summary") } else { h }
    };
    let command = {
        let c = field_str("command_preview");
        if c.is_empty() { field_str("command") } else { c }
    };
    UnconsumedApproval {
        ask_id: rec.ask_id.clone(),
        gate_key: rec.gate_key.clone(),
        answered_ts,
        summary,
        command,
        age_secs,
    }
}

/// AGENT-PULL: read-only lookup of approved-but-unconsumed asks this `claimant` may still spend.
///
/// THE GAP THIS CLOSES. Two correct changes (`007e647`, `069abae`) stopped a DIFFERENT agent from
/// consuming a subagent's approval — the parent used to just run the held command itself, keyed to the
/// tab, which is exactly the "not mine" behaviour the user reported. What they left with no fallback:
/// the hook's own synchronous hold (`hold_for_approval`) is bounded by the watchdog and expires on a
/// real, measured 26% of subagent cards before the user even sees them. A blocked agent does not stop
/// working once its hold times out — it keeps making tool calls, and every one of them runs this hook
/// fresh, carrying the SAME `agent_id`. This function is what a fresh hook call uses to notice, at
/// ZERO extra channels, that one of ITS OWN earlier asks was approved while it was busy doing
/// something else.
///
/// IDENTITY IS THE SAME CHECK, NOT A NEW ONE. This can never surface an
/// approval to an agent that could not also go on to consume it: the
/// filter below is exactly [`requester_may_consume`], the same predicate
/// [`claim_approval`] enforces at spend time. A row naming no requester at
/// all (a older row) is visible to anyone, matching what any
/// claimant could already consume; a row naming requesters is visible only
/// to a name on that list.
///
/// READ-ONLY BY DESIGN. Nothing here writes `consumed_ts` or
/// `unconsumed_alarm_ts` — it must be safe to call on EVERY hook invocation
/// (allow, ask, deny alike) without racing `sweep_unconsumed_approvals`'s
/// one-shot alarm stamp or a real consuming claim. The agent still has to
/// re-run the approved command, byte-identical, through the normal
/// `claim_approval` path to actually spend the approval; this only tells it
/// such an approval exists and which command it was for.
///
/// SCOPE mirrors [`sweep_unconsumed_approvals`]: `state='answered'`,
/// `blocking=1`, `source='hook'` (the deny-and-retry protocol is the only
/// flow where a re-run consumes an answer), an APPROVE-role answer (a DECLINE
/// needs no consuming retry and is never something to re-run), not an
/// `AskUserQuestion` (delivered as a keystroke, never claimed), and inside
/// [`MAX_UNCONSUMED_APPROVAL_AGE_SECS`] (the same 24h bound `claim_approval`
/// itself enforces — an approval outside that bound could not be consumed
/// even if surfaced). Bounded by `MAX_SWEEP_BATCH` like its sibling sweep, for
/// the same reason: this runs under `DB_LOCK` and must not hold it long.
pub fn find_unconsumed_approvals_for_requester(
    path: &PathBuf,
    claimant: &str,
    now_unix: i64,
) -> Result<Vec<UnconsumedApproval>, StoreError> {
    let claimant = claimant.trim();
    if claimant.is_empty() {
        return Ok(Vec::new());
    }
    let _g = db_lock();
    let conn = connect(path)?;
    let recs: Vec<AskRecord> = {
        let mut stmt = conn.prepare(&format!(
            "SELECT {SELECT_ALL} FROM asks \
             WHERE state = 'answered' AND blocking = 1 AND source = 'hook' \
               AND consumed_ts IS NULL AND answered_ts IS NOT NULL \
             ORDER BY answered_ts ASC, rowid ASC LIMIT ?1"
        ))?;
        let rows = stmt.query_map(params![MAX_SWEEP_BATCH], row_to_record)?;
        rows.collect::<Result<Vec<_>, _>>()?
    };
    let mut out = Vec::new();
    for rec in recs {
        if rec.fields.get("tool").and_then(|v| v.as_str()) == Some("AskUserQuestion") {
            continue;
        }
        if answered_role(&rec).as_deref().map(|r| APPROVE_ROLES.contains(&r)) != Some(true) {
            continue;
        }
        // THE ONE IDENTITY CHECK — same predicate, same rule as consume time.
        if !requester_may_consume(&rec.fields, claimant) {
            continue;
        }
        let Some(answered_ts) = rec.answered_ts.clone() else {
            continue; // excluded in SQL; belt and braces
        };
        let age_secs = unix_from_iso(&answered_ts)
            .map(|answered| now_unix as f64 - answered)
            .filter(|a| a.is_finite());
        let out_of_bounds = match age_secs {
            Some(a) => a < -1.0 || a > MAX_UNCONSUMED_APPROVAL_AGE_SECS,
            // Undatable age: mirror `age_checked`'s fail-closed stance rather
            // than surfacing an approval whose age nobody can vouch for.
            None => true,
        };
        if out_of_bounds {
            continue;
        }
        out.push(unconsumed_row(&rec, answered_ts, age_secs));
    }
    Ok(out)
}

/// Atomically claim the single server-owned push (port of mark_pushed). Returns
/// true exactly ONCE per ask while pushed_ts is NULL.
///
/// NEVER-TIMEOUT: the old `push_attempts < MAX_PUSH_ATTEMPTS` guard is GONE — a delivery that finally
/// succeeds after any number of failures must still claim the row (a pending card is never given up
/// on; the dispatcher backs off between attempts instead of abandoning the push). Exactly-once is
/// unchanged: `pushed_ts IS NULL` is the one atomic claim.
pub fn mark_pushed(path: &PathBuf, ask_id: &str, ts: Option<&str>) -> Result<bool, StoreError> {
    let ts = ts.map(|s| s.to_string()).unwrap_or_else(now_iso);
    let _g = db_lock();
    let conn = connect(path)?;
    let n = conn.execute(
        "UPDATE asks SET pushed_ts = ?1 WHERE ask_id = ?2 AND pushed_ts IS NULL",
        params![ts, ask_id],
    )?;
    Ok(n > 0)
}

/// DELIVERY CONFIRMATION — the ONE writer of `push_confirmed` (F7).
///
/// THE DEFECT THIS CLOSES. `push_confirmed` has existed as a column, a struct field, a migration and a
/// schema assertion since the store was written, and **nothing anywhere ever wrote `1`**: every
/// construction site in the desktop crate spells the literal `0` (`model_switch.rs`,
/// `live_selector.rs`, `native_prompt.rs` ×2 — since removed with Pipeline B; that file is now
/// `native_pending_prompt.rs` — the server test fixture) and no `UPDATE` touched it. Measured against
/// the user's live store: **0 of 1,290 rows** carry a 1, of which 932 were pushed. A column that can
/// only ever read false is not a measurement — it is a permanent green light. `persist/mod.rs` already
/// carried the comment "0 of 937 rows ever push_confirmed" and the field survived anyway.
///
/// WHAT IT NOW MEANS, PRECISELY. Not "APNs accepted the notification" — that is
/// `pushed_ts`, which the outbox stamps on `sent > 0`, i.e. on Apple taking the
/// payload, which says nothing about a device rendering it. `push_confirmed = 1`
/// means **a paired REMOTE device has been served this ask in an `asks.pending`
/// response**: the phone asked the Mac for its inbox and this row was in the
/// answer. That is a device-observed fact, it needs no iOS or relay change, and
/// it is strictly stronger than `pushed_ts`.
///
/// The desktop's own mirror also reads `asks.pending`, so the caller MUST NOT stamp for
/// `route_rpc::LOCAL_PAIR_ID` — a card the user can see on the Mac he is sitting at is not evidence it
/// reached his phone. That check lives at the one call site (`rpc_engine::ask::dispatch_in_process`)
/// because only it knows the caller identity.
///
/// Idempotent and monotonic: `AND push_confirmed = 0` means the flag is set once
/// and never cleared, so repeated inbox polls are free and a confirmed card
/// cannot be un-confirmed by a later local read. Returns how many rows flipped
/// (0 when every id was already confirmed or unknown) so a caller can log the
/// transition without a second query.
pub fn mark_push_confirmed(path: &PathBuf, ask_ids: &[String]) -> Result<usize, StoreError> {
    if ask_ids.is_empty() {
        return Ok(0);
    }
    let _g = db_lock();
    let conn = connect(path)?;
    let mut flipped = 0usize;
    for id in ask_ids {
        if id.trim().is_empty() {
            continue;
        }
        flipped += conn.execute(
            "UPDATE asks SET push_confirmed = 1 WHERE ask_id = ?1 AND push_confirmed = 0",
            params![id],
        )?;
    }
    Ok(flipped)
}

/// The DURABLE PUSH OUTBOX query (FIX 1): every PENDING, unresolved card that still needs its phone
/// push delivered — `pushed_ts IS NULL` (not yet confirmed-sent). Oldest-first so a backlog drains in
/// creation order. The card-create path leaves `pushed_ts` NULL (it no longer fires a fragile
/// fire-and-forget send from the loopback connection task); a single long-lived dispatcher on the
/// app's MAIN tokio runtime polls THIS query, sends the relay push, and only then claims the row via
/// `mark_pushed` (and only when the relay reports `sent > 0`). On a transient failure it bumps
/// `push_attempts` (via `bump_push_attempts`) and the next poll retries.
///
/// NEVER-TIMEOUT: the old `push_attempts < MAX_PUSH_ATTEMPTS` give-up filter is GONE. A pending card's
/// push is retried for as long as the card is pending — the dispatcher spaces retries with an
/// escalating backoff (`push_backoff_secs`) instead of silently abandoning the notification after 3
/// quick failures (which left a still-answerable card invisible until the owner happened to open the
/// app).
///
/// `card_writer_pending` IS **NO LONGER** FILTERED BY THE CALLER ONLY (Wave D — CORRECTED, this
/// paragraph previously said the opposite and was wrong the same way the `no_push` fix below
/// describes). "That hold EXPIRES — a held row becomes pushable on its own and must stay in the
/// candidate set" was true but incomplete: it argued for keeping held rows *eligible*, not for
/// selecting every one of them into a BOUNDED batch ahead of a ready card. The dispatcher
/// (`drain_card_push_outbox`) now calls [`list_unpushed_pending_before_writer_deadline`] instead,
/// which applies the identical time-boundedness `card_is_pushable_with_deadline` already enforces, in
/// SQL: a held row is excluded ONLY while it is still inside its writer's hold window, and is selected
/// exactly as before once it has aged past the deadline — so a held row can never be silenced forever
/// by this filter, and can never occupy a batch slot before it is even eligible either. This plain
/// function is UNCHANGED (no deadline awareness) for every other caller — mostly tests asserting "is
/// anything in the outbox" — that has no stake in the writer-hold semantics.
///
/// `no_push` IS FILTERED HERE, IN SQL (Wave D). It used to be filtered by the caller alongside the
/// writer hold, which put it on the wrong side of `LIMIT`: the batch is capped (25 rows) and ordered
/// OLDEST FIRST, so rows that can NEVER be pushed were selected into the batch and then thrown away in
/// Rust, consuming slots that deliverable cards queued behind them needed. Unlike the writer hold,
/// `no_push` never expires — the row sits in the pending set until it is answered, and it sits at the
/// HEAD because it is the oldest.
///
/// Measured on the live store before saying it mattered: peak occupancy was 20 of 25 slots, against a
/// peak queue depth of 71. It has never reached 25 and has therefore never fully starved delivery via
/// `no_push` alone. **The writer hold is a different story — see
/// [`list_unpushed_pending_before_writer_deadline`]: peak concurrent `card_writer_pending` backlog was
/// 54 rows, more than twice the batch.**
pub fn list_unpushed_pending(path: &PathBuf, limit: i64) -> Result<Vec<AskRecord>, StoreError> {
    let conn = connect(path)?;
    let mut out = Vec::new();
    // `snoozed_ts IS NULL`: a snoozed (decide-later) card is EXCLUDED from any push — it stays findable
    // in the inbox only (SNOOZE-1). `discussing_ts IS NULL`: a discussing card (owner tapped "Discuss
    // this") is likewise EXCLUDED from every push — it stays quietly answerable in the inbox but never
    // nags (Discuss-keeps-pending). `no_push`: an explicit opt-out that never becomes pushable — excluded
    // here so it cannot occupy a bounded batch slot ahead of a real card.
    let mut stmt = conn.prepare(&format!(
        "SELECT {SELECT_ALL} FROM asks WHERE state = 'pending' AND resolved_ts IS NULL \
         AND pushed_ts IS NULL AND snoozed_ts IS NULL AND discussing_ts IS NULL \
         AND COALESCE(json_extract(fields, '$.no_push'), 0) <> 1 \
         ORDER BY created_ts ASC, rowid ASC LIMIT ?1"
    ))?;
    let rows = stmt.query_map(params![limit], row_to_record)?;
    for r in rows {
        out.push(r?);
    }
    Ok(out)
}

/// THE OUTBOX BATCH QUERY, DEADLINE-AWARE (head-of-line starvation fix, Wave D). This is the query
/// [`drain_card_push_outbox`] actually dispatches against; [`list_unpushed_pending`] above stays
/// exactly as it was for every other caller.
///
/// THE MEASURED DEFECT. The outbox batch (`OUTBOX_BATCH = 25`, `card_server.rs`) is capped and ordered
/// oldest-first. `list_unpushed_pending` excludes `no_push` in SQL (the fix) but a
/// `card_writer_pending` row was still selected into the batch — filtered out only AFTER the LIMIT, by
/// the caller reading `card_is_pushable_with_deadline`. Held rows are disproportionately OLD (they
/// have been waiting on a writer), so oldest-first ordering put them at the head of the query, ahead
/// of any ready card. Peak measured concurrent `card_writer_pending` backlog on the live store: 54
/// rows, more than twice the batch — enough to fill every slot with rows that cannot be pushed yet, so
/// a ready 26th (or 55th) card was never reached until a held row left the pending set. The comment
/// this fix corrects (`no_push IS NOW FILTERED HERE, IN SQL, AND THAT IS A FIX`, above) named the
/// exact hazard and did not apply it here.
///
/// WHY THIS IS **NOT** THE SAME FIX AS `no_push`, AND MUST NOT BE. `no_push` is a permanent opt-out —
/// excluding it from the candidate set forever is correct, because it is never going to become
/// pushable. `card_writer_pending` is a HOLD THAT EXPIRES: past `writer_hold_deadline_secs`,
/// `card_is_pushable_with_deadline` deliberately overrides the hold and ships the card on its bare
/// floor rather than withholding it forever — that override is the fix for the incident (46 blocking
/// asks silently undelivered, the oldest 92 minutes, because the hold had no deadline of its own). An
/// unconditional SQL exclusion, applied exactly like `no_push`, would exclude a held-past-deadline row
/// from this query FOREVER (it would never again appear for `card_is_pushable_with_deadline` to
/// evaluate), silently reintroducing that exact incident from the other direction. So the exclusion
/// here is TIME-BOUNDED: a `card_writer_pending` row is excluded only while `created_ts` is more
/// recent than `now - writer_hold_deadline_secs`; once it has aged past the deadline it is selected
/// exactly as `list_unpushed_pending` would select it, and `card_is_pushable_with_deadline`
/// (unchanged) ships it.
///
/// `no_push` stays excluded unconditionally, same as `list_unpushed_pending`.
pub fn list_unpushed_pending_before_writer_deadline(
    path: &PathBuf,
    limit: i64,
    writer_hold_deadline_secs: f64,
) -> Result<Vec<AskRecord>, StoreError> {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0);
    let cutoff = iso_from_unix(now - writer_hold_deadline_secs.max(0.0));
    let conn = connect(path)?;
    let mut out = Vec::new();
    // Identical predicate to `list_unpushed_pending`, PLUS: a held row
    // (`card_writer_pending`) is also excluded unless its `created_ts` is
    // already at or before the deadline cutoff, i.e. it has outlived the
    // writer's whole hold window and `card_is_pushable_with_deadline` would
    // treat it as pushable anyway. This is the ONLY difference from
    // `list_unpushed_pending`'s query.
    let mut stmt = conn.prepare(&format!(
        "SELECT {SELECT_ALL} FROM asks WHERE state = 'pending' AND resolved_ts IS NULL \
         AND pushed_ts IS NULL AND snoozed_ts IS NULL AND discussing_ts IS NULL \
         AND COALESCE(json_extract(fields, '$.no_push'), 0) <> 1 \
         AND (COALESCE(json_extract(fields, '$.card_writer_pending'), 0) <> 1 \
              OR created_ts <= ?2) \
         ORDER BY created_ts ASC, rowid ASC LIMIT ?1"
    ))?;
    let rows = stmt.query_map(params![limit, cutoff], row_to_record)?;
    for r in rows {
        out.push(r?);
    }
    Ok(out)
}

/// How long a BLOCKING ask may sit undelivered before that silence is itself the fault ("i have no
/// card!").
///
/// THE MEASURED INCIDENT. 46 of 46 pending asks were undelivered, every one at `push_attempts = 0`,
/// the oldest 92 minutes old. Zero attempts is the whole story: this was never a delivery that failed
/// and retried, it was a send that was never tried. Each row carried `card_writer_pending`, and the
/// durable outbox skips a held row with a bare `continue` — no send, no attempt bump, no log line, and
/// no deadline of its own. Delivery simply waited on the writer, and the writer's wall-clock budget is
/// per-ATTEMPT while the durable rescue re-offers a failed row forever, so the row's TOTAL wait was
/// unbounded. The card was invisible on every surface the whole time, and the agent had already been
/// told it was on the user's phone.
///
/// So the invariant is not "the writer must succeed" — writers fail, and that is
/// allowed. It is that an undelivered BLOCKING ask must never be SILENT. Past
/// this threshold a still-undelivered blocking ask is reported as a fault by
/// [`count_undelivered_blocking_asks`], whatever stage claims to own it.
///
/// Five minutes is deliberately far below the writer's 90-minute budget: this
/// constant does not decide when to PUSH (that is the outbox's delivery
/// deadline), only when a human is entitled to know that nothing has gone out.
pub const UNDELIVERED_BLOCKING_FAULT_SECS: f64 = 300.0;

/// THE STANDING CHECK: how many BLOCKING asks are still pending, still
/// unresolved, and have NEVER been delivered to the phone, having waited longer
/// than `older_than_secs`. Zero is the healthy answer; anything else is the
/// incident above, in one number.
///
/// `Err` is a FAILED MEASUREMENT and must never be read as zero. The caller is
/// required to surface it as a fault — reporting green because the probe could
/// not run is a mistake this codebase has already made and fixed once
/// (`Health never reports green for a check that did not run`, #384).
///
/// `pushed_ts IS NULL` is the delivery predicate, matching
/// [`list_unpushed_pending`] exactly, so the check and the outbox can never
/// disagree about what "delivered" means. Deliberately NOT filtered on
/// `card_writer_pending` / `no_push` / `snoozed_ts` / `discussing_ts`: the point
/// is to count what never reached him REGARDLESS of which stage is holding it,
/// because every silent hold in this incident was a legitimate-looking hold.
/// A `no_push` row is excluded only because it is an explicit opt-out from
/// notification, never a stuck delivery.
///
/// Timestamps are compared as strings. Every row's `created_ts` is written by
/// [`now_iso`] in one fixed-width UTC form (`2026-07-25T21:54:51+00:00`, 25
/// chars — verified uniform across all 937 live rows), so lexicographic order is
/// chronological order here and no SQL date parsing is involved.
pub fn count_undelivered_blocking_asks(
    path: &PathBuf,
    older_than_secs: f64,
) -> Result<i64, StoreError> {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0);
    let cutoff = iso_from_unix(now - older_than_secs.max(0.0));
    let conn = connect(path)?;
    let n: i64 = conn.query_row(
        "SELECT count(*) FROM asks WHERE state = 'pending' AND resolved_ts IS NULL \
           AND blocking = 1 AND pushed_ts IS NULL \
           AND COALESCE(json_extract(fields, '$.no_push'), 0) <> 1 \
           AND created_ts <= ?1",
        params![cutoff],
        |r| r.get(0),
    )?;
    Ok(n)
}

/// [`count_undelivered_blocking_asks`], but the ROWS rather than the count — added so the fault can be
/// ACTED on (a phone alert), not only measured. Same predicate, verbatim, so the two can never
/// disagree about what "undelivered" means; a caller wanting the fault-monitoring number keeps using
/// the count function, a caller wanting to notify uses this one.
///
/// Deliberately unbounded by any small LIMIT — this is a monitoring/alerting
/// scan, not a delivery batch racing a fixed-size queue, so it carries none of
/// [`list_unpushed_pending_before_writer_deadline`]'s starvation concern. A
/// generous cap (500) guards only against pathological growth.
pub fn list_undelivered_blocking_asks(
    path: &PathBuf,
    older_than_secs: f64,
) -> Result<Vec<AskRecord>, StoreError> {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0);
    let cutoff = iso_from_unix(now - older_than_secs.max(0.0));
    let conn = connect(path)?;
    let mut out = Vec::new();
    let mut stmt = conn.prepare(&format!(
        "SELECT {SELECT_ALL} FROM asks WHERE state = 'pending' AND resolved_ts IS NULL \
           AND blocking = 1 AND pushed_ts IS NULL \
           AND COALESCE(json_extract(fields, '$.no_push'), 0) <> 1 \
           AND created_ts <= ?1 \
           ORDER BY created_ts ASC, rowid ASC LIMIT 500"
    ))?;
    let rows = stmt.query_map(params![cutoff], row_to_record)?;
    for r in rows {
        out.push(r?);
    }
    Ok(out)
}

/// THE OTHER HALF OF THE SAME SILENCE: how many BLOCKING asks were SENT and
/// never DRAWN — `pushed_ts` set (the relay took the payload) but
/// `push_confirmed` still 0 (no paired remote device has ever been served the
/// row), for longer than `older_than_secs` SINCE THE SEND.
///
/// THE DEFECT THIS CLOSES. `push_confirmed` was made writable (see [`mark_push_confirmed`], which
/// records that a REMOTE device actually fetched the ask) and, until this function, **nothing anywhere
/// read it**: one writer in `rpc_engine::ask`, and no production consumer. That is the same shape as
/// the defect the writer itself closed — a column that is only ever written is not a measurement
/// either. It only moved one level up.
///
/// WHY THE EXISTING CHECK CANNOT SEE THIS. [`count_undelivered_blocking_asks`] asks `pushed_ts IS
/// NULL` — "did we send it". That is a question about THIS Mac. A card the relay accepted and that no
/// device ever drew answers "yes, sent" and reads GREEN, while the work stays blocked and the owner is
/// shown nothing. Measured on the live store: **29 blocking cards were PUSHED and never confirmed, all
/// 29 of them past 300 seconds, the longest 9,518 seconds** — all green to the delivery check the
/// whole time, while 23 others created that night were never sent at all.
///
/// THAT FIGURE IS KEYED ON `pushed_ts`, AND SAYING SO IS NOT PEDANTRY. Keyed
/// on `created_ts` the same population reads "36, of which 33 past threshold",
/// and that number was wrong twice in this change before it was caught: 7 of
/// the 36 were created late on 08-04 but PUSHED after midnight, so quoting 36
/// alongside "7 more on 08-05" double-counts the same seven rows. This
/// function compares `pushed_ts`; every number describing it must be grouped
/// by `substr(pushed_ts,1,10)`, never by `created_ts`. The check that catches
/// the error is to group the SAME predicate both ways and require the totals
/// to reconcile — 6 + 29 + 7 = 42 by send date, 5 + 36 + 1 by creation date,
/// and the disagreement is the seven rows that straddle midnight.
///
/// WHICH WAY IT FAILS, DELIBERATELY. A confirmation that is genuinely lost in transit reads as a fault
/// here: the owner is told a card may not have arrived when it did. That is noise, and it is VISIBLE.
/// The alternative — treating an absent ack as delivery — is the silent stall this whole check exists
/// to stop. Prefer the visible failure. The false-positive cost is measured, not assumed, AND MEASURED
/// ON THIS PREDICATE'S OWN CLOCK: filtered on `pushed_ts` (not `created_ts`, which is what an earlier
/// draft of this paragraph used and is the wrong column for the claim), **nothing would have fired a
/// false alarm** — the single unconfirmed row after that date is non-blocking and 11 s old, so it can
/// never reach the threshold. The seven rows on 08-05 are the 08-04 incident's tail: all blocking, all
/// expired, four over the threshold, and every one a card that genuinely never reached him. Those are
/// TRUE positives the sent-only check missed, which is the case for this function rather than against
/// it.
///
/// THE CLOCK STARTS AT `pushed_ts`, NOT `created_ts` — the question is how long
/// the send has gone unanswered, not how old the card is. Same fixed-width
/// [`now_iso`] form on both columns, so the string comparison is chronological
/// for the same reason it is in [`count_undelivered_blocking_asks`].
///
/// `no_push` is excluded on the same grounds as the sibling check: an explicit
/// opt-out from notification is not a stuck delivery. `Err` is a FAILED
/// MEASUREMENT and must never be read as zero.
///
/// ONE KNOWN FALSE-POSITIVE CLASS, MEASURED AND LEFT IN (independent review). A SNOOZED blocking card
/// stays `pending` with `resolved_ts` NULL, so a card that was pushed, snoozed by the owner and never
/// re-fetched reads here as "sent but not picked up" — when in truth he saw it and chose to defer.
/// **19 historical rows match, every one between and 07-31 and none since `push_confirmed` gained a
/// writer on 08-03.** It is not filtered out, for the same reason the sibling check does not filter
/// its holds: the point is to count what never reached him regardless of which stage is holding it,
/// and a snoozed card whose ack never arrived is a card this Mac cannot prove he saw. The failure is
/// towards telling him too much, which is the visible direction. (The `discussing_ts` equivalent
/// matches zero rows.)
pub fn count_unconfirmed_blocking_asks(
    path: &PathBuf,
    older_than_secs: f64,
) -> Result<i64, StoreError> {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0);
    let cutoff = iso_from_unix(now - older_than_secs.max(0.0));
    let conn = connect(path)?;
    let n: i64 = conn.query_row(
        "SELECT count(*) FROM asks WHERE state = 'pending' AND resolved_ts IS NULL \
           AND blocking = 1 AND pushed_ts IS NOT NULL AND push_confirmed = 0 \
           AND COALESCE(json_extract(fields, '$.no_push'), 0) <> 1 \
           AND pushed_ts <= ?1",
        params![cutoff],
        |r| r.get(0),
    )?;
    Ok(n)
}

/// Escalating retry spacing for the durable push outbox (NEVER-TIMEOUT): how long the dispatcher waits
/// after the Nth failed attempt before trying that card again. The first three attempts stay
/// effectively immediate (tick-cadence — the pre-existing fast-retry behaviour), then the spacing
/// escalates and caps at 15 minutes, so an undeliverable card is retried FOREVER at a polite cadence
/// instead of being abandoned after 3 quick failures. Pure — unit-tested directly.
pub fn push_backoff_secs(attempts: i64) -> u64 {
    match attempts {
        i64::MIN..=2 => 0,
        3 => 60,
        4 => 300,
        _ => 900,
    }
}

/// Increment a card's `push_attempts` counter by one (the FAILURE/RETRY writer the `mark_pushed` doc
/// note refers to). Called by the durable outbox dispatcher when a send fails or the relay reports
/// `sent == 0`. Since NEVER-TIMEOUT the counter no longer gates anything out of the outbox — it drives
/// the escalating retry spacing (`push_backoff_secs`) and stays visible for diagnostics. Returns the
/// new attempt count. Unconditional by design — the dispatcher only calls it on a real failed
/// delivery, and a successful delivery claims the row via `mark_pushed` instead (which never
/// increments).
pub fn bump_push_attempts(path: &PathBuf, ask_id: &str) -> Result<i64, StoreError> {
    let _g = db_lock();
    let conn = connect(path)?;
    conn.execute(
        "UPDATE asks SET push_attempts = push_attempts + 1 WHERE ask_id = ?1",
        params![ask_id],
    )?;
    let n: i64 = conn.query_row(
        "SELECT push_attempts FROM asks WHERE ask_id = ?1",
        params![ask_id],
        |r| r.get(0),
    )?;
    Ok(n)
}

/// Overwrite the stored `fields` blob of a STILL-PENDING, NOT-YET-UPGRADED ask
/// IN PLACE (same ask_id, same row). The decision-card prose upgrade uses this to
/// replace a card's instant deterministic floor with the Sonnet-written prose
/// without ever creating a second row — the DB analogue of the native-pane
/// "serve floor now, upgrade in place" path (`rpc_engine::terminal`).
///
/// ATOMIC GUARD (race-safe, single statement under [`DB_LOCK`]):
///   * `state = 'pending'` — an upgrade that lands AFTER the customer answered /
///     expired / discussed the card is a no-op (the answer wins; prose is never
///     resurrected onto a resolved row).
///   * the stored `decision_card_upgraded` marker is NOT already set — if a
///     concurrent thread OR a second app/server process already upgraded this row
///     (the in-process `UPGRADE_INFLIGHT` memo cannot see other processes), this
///     UPDATE's WHERE clause sees the marker on the CURRENT row and matches zero
///     rows, so a slow writer working from a stale floor snapshot can NEVER
///     clobber the already-upgraded prose.
///
/// FIELDS OWNERSHIP INVARIANT — now ENFORCED BY VERSION, not by a boolean (P0/F5). The old invariant
/// was a comment: "any future code that mutates `fields` on a still-pending row MUST set the
/// `decision_card_upgraded` marker". `refresh_retry_fields` did the exact opposite — it REMOVED that
/// marker (deliberately, so a re-written card could be upgraded again) — which deleted the only thing
/// standing between a slow card writer (investigator 180s, loop budget up to 5400s) and the row it
/// read minutes earlier. The result the customer saw: a paragraph describing one attempt sitting above
/// the raw command of a different one.
///
/// Every writer of `fields` on a pending row now BUMPS a monotonic
/// `fields.fields_version`, and this UPDATE matches only while the stored
/// version still equals the one the CALLER READ. The expected version is taken
/// from the caller's own blob (every caller builds `new_fields` by cloning the
/// record it read, so the version rides along), which is why no call site had
/// to change and why a new call site gets the guard for free. A blob with NO
/// version (a legacy row) matches only a stored row that also has none, so a
/// stale legacy writer cannot clobber a row a refresh has since versioned.
/// Returns true iff a row was upgraded.
pub fn upgrade_card_fields(
    path: &PathBuf,
    ask_id: &str,
    fields: &serde_json::Value,
) -> Result<bool, StoreError> {
    // ABSENT is a distinct expectation from 0, so it gets its own sentinel.
    const ABSENT: i64 = -1;
    let expected = fields
        .get(FIELDS_VERSION_KEY)
        .and_then(|v| v.as_i64())
        .unwrap_or(ABSENT);
    let mut next = fields.clone();
    if let Some(obj) = next.as_object_mut() {
        obj.insert(
            FIELDS_VERSION_KEY.to_string(),
            serde_json::json!(expected.max(0).saturating_add(1)),
        );
    }
    let fields_json = serde_json::to_string(&next).unwrap_or_else(|_| "{}".to_string());
    let _g = db_lock();
    let conn = connect(path)?;
    let n = conn.execute(
        "UPDATE asks SET fields = ?1 \
         WHERE ask_id = ?2 AND state = 'pending' \
           AND COALESCE(json_extract(fields, '$.decision_card_upgraded'), 0) <> 1 \
           AND COALESCE(json_extract(fields, '$.fields_version'), -1) = ?3",
        params![fields_json, ask_id, expected],
    )?;
    Ok(n > 0)
}

/// The monotonic optimistic-concurrency counter on a pending card's `fields`.
/// Bumped by EVERY writer of that column (`upgrade_card_fields`,
/// `refresh_pending_retry`, `bump_pending_retry_count`); read back by
/// `upgrade_card_fields` as the expected version. Unlike the
/// `decision_card_upgraded` boolean it replaces as the anti-clobber guard, no
/// path can legitimately clear it.
pub const FIELDS_VERSION_KEY: &str = "fields_version";

/// The chosen option's role on an answered ask (port of _answered_role): looks
/// the role up by number in the stored `fields["options"]`.
/// Is this DECLINED row still inside [`DECLINE_MEMORY_SECS`] as of `now`?
///
/// FAIL-SAFE: `true` when the row's `answered_ts` is missing or unparseable. A
/// decline whose age cannot be established is HONOURED rather than discarded —
/// forgetting a refusal is the expensive direction (it re-asks, and the second
/// ask is how a refused command gets through), whereas honouring one slightly
/// too long merely denies an action the owner already said no to.
pub(crate) fn decline_is_in_window(rec: &AskRecord, now: f64) -> bool {
    let Some(answered) = rec.answered_ts.as_deref().and_then(unix_from_iso) else {
        return true;
    };
    // A non-finite clock or a future-stamped row must not silently expire the
    // decline either — only a positively-measured age past the bound does.
    let age = now - answered;
    if !age.is_finite() {
        return true;
    }
    age <= DECLINE_MEMORY_SECS
}

// ── WHO ASKED, AND WHO MAY THEREFORE SPEND THE ANSWER ───────────────────────
//
// Until this change the answer path had NO requester in it at all. `agent_id` was captured at the ask
// and read only by the card PROSE — `owlka-context-brief` and the "requester: background agent X —
// NOT the customer" line. `claim_approval` took `gate_key`, `norm_key` and `window_id`: three names
// for a PLACE. So the exact-consume phase selected on `gate_key` alone and then filtered by WINDOW,
// and a parent session shares one window with every subagent it spawns.
//
// The consequence was fail-OPEN, which is the expensive direction: the user taps Approve on a card
// carrying agent A's stated reasons, and agent B — same pane, byte-identical command, never carded —
// takes the grant. There was a window check and an age check and no agent check. Measured in the live
// store: 149 concurrent different-agent ask pairs, one window carrying 51 distinct agents behind a
// single address.
//
// WHY A SET AND NOT THE STAMP THAT WAS ALREADY THERE. The obvious fix — require the claimant to equal
// the row's `agent_id` — refuses a LEGITIMATE consume, and that is measured, not predicted. The dedup
// collapse overwrites the stamp last-asker-wins (`refresh_pending_retry` /
// `bump_pending_retry_count`), so after agent B's retry collapses into agent A's pending row the row
// says B, while the card the user is reading is A's. A strict equality check refuses A — the agent
// that minted the card. The probe that established this:
//
//     A mints            -> agent_id = AGENT-A
//     B collapses in     -> 1 pending row, agent_id = AGENT-B
//
// So the row has to remember EVERY agent that asked, not the latest. That also
// keeps the fix from costing a single extra card: both A and B are waiters on
// the one card, both are honoured, and DEDUP-1's multi-waiter verdict already
// says one tap answers every waiter. Only an agent that never asked is refused.
//
// FAIL DIRECTION, stated deliberately: towards NOT answering. A refused claim
// returns no verdict and the gate raises a fresh card for the agent that
// actually wants the action. Answering the wrong agent is unrecoverable and
// silent; re-asking costs one card and is visible.
//
// POSITIVE EVIDENCE ONLY, the same discipline NTO-5 uses for orphan
// reconciliation. A row that records NO requesters at all — every row minted
// before this change — is left on exactly today's window+age behaviour rather
// than refused. Refusing them would turn a deployment into a silent outage of
// every in-flight approval, and there is no evidence of a mismatch to act on.
// (Those rows also age out within `MAX_UNCONSUMED_APPROVAL_AGE_SECS`.)

/// The requester token for the session's own main thread.
///
/// A main-thread call is a real, positively-identified requester, NOT a missing
/// one: the hook omits `agent_id` entirely for it and treats a present-but-blank
/// value as malformed (`agent_id_from_event`). Recording it as a token rather
/// than an absence is what lets a top-level requester be told apart from a
/// subagent instead of matching everything.
pub const SESSION_REQUESTER: &str = "session";

/// Key under `fields` holding the set of agents that have asked for this action.
pub const REQUESTERS_KEY: &str = "requesters";

/// Normalise an optional agent id into the token recorded on the row.
pub fn requester_token(agent_id: Option<&str>) -> String {
    match agent_id.map(str::trim).filter(|s| !s.is_empty()) {
        Some(a) => a.to_string(),
        None => SESSION_REQUESTER.to_string(),
    }
}

/// The requester record on a row. `None` means the key is ABSENT — a row minted
/// before this change, carrying no evidence either way. `Some` means the key is
/// present, and its (possibly empty) contents are the whole truth about who
/// asked.
///
/// The distinction is load-bearing and is the difference between a guard and a
/// guard that fails open into its own harm. Folding "absent" and
/// "present-but-unreadable" together makes a corrupted or hand-written record
/// silently mean allow-anyone — the widest possible verdict produced by the
/// least trustworthy input. Absence is the only thing that may allow.
pub fn requester_record(fields: &serde_json::Value) -> Option<Vec<String>> {
    // A NON-OBJECT `fields` IS A CORRUPT ROW, NOT A ROW WITHOUT A RECORD (raised in review as a
    // let-it-ride).
    //
    // `Value::get` returns `None` for a null/array/string/number, so without
    // this line `requester_may_consume(Value::Null, anyone)` returns TRUE —
    // allow-anyone from the least trustworthy possible input. Today nothing
    // reaches it that way, but only by two upstream accidents: `row_to_record`
    // parses `fields` and falls back to an object, and the collapse arms refuse
    // a row whose `json_type(fields)` is not `'object'`. Neither is this
    // function's contract, and a future caller that reaches it without them
    // would fail OPEN. Make the guarantee its own, rather than borrowed.
    if !fields.is_object() {
        return Some(Vec::new()); // corrupt → a record naming nobody → refuse
    }
    let raw = fields.get(REQUESTERS_KEY)?;
    // Present but not an array, or holding non-string / blank entries: keep the
    // usable ones and let the emptiness speak. `Some(vec![])` refuses.
    Some(
        raw.as_array()
            .map(|a| {
                a.iter()
                    .filter_map(|v| v.as_str())
                    .map(str::trim)
                    .filter(|s| !s.is_empty())
                    .map(str::to_string)
                    .collect()
            })
            .unwrap_or_default(),
    )
}

/// The set of agents recorded against a row, in the order they first asked.
/// Flattens the absent/empty distinction — use [`requester_record`] for any
/// decision, and this only for reading a set that is known to exist.
pub fn recorded_requesters(fields: &serde_json::Value) -> Vec<String> {
    requester_record(fields).unwrap_or_default()
}

/// `requesters` with `token` added, preserving first-ask order and never
/// duplicating. Returns `None` when the token is already recorded, so a caller
/// can skip the write entirely on the overwhelmingly common repeat.
pub fn requesters_with(fields: &serde_json::Value, token: &str) -> Option<Vec<String>> {
    let mut set = recorded_requesters(fields);
    if set.iter().any(|r| r == token) {
        return None;
    }
    set.push(token.to_string());
    Some(set)
}

/// May `claimant` spend the answer given to this row?
///
/// Allows only two ways: the row carries NO requester record at all (a row
/// minted before this change — no evidence, keep the previous behaviour), or
/// the claimant is among the agents that actually asked. Everything else
/// refuses, including a record that is present but unreadable: once the key
/// exists it is the whole truth about who asked, and an unreadable answer to
/// "who asked" is not an answer of "anyone".
pub fn requester_may_consume(fields: &serde_json::Value, claimant: &str) -> bool {
    match requester_record(fields) {
        None => true,
        Some(recorded) => recorded.iter().any(|r| r == claimant),
    }
}

/// Wave D item 5r: the resolved feed's plain-English explanation for an approved gate-permission
/// answer that STILL has not been spent, as of THIS read.
///
/// THE DEFECT THIS CLOSES. `belt_can_address_the_requester` (desktop `live_selector.rs`) correctly
/// stopped typing a resume nudge into a pane a subagent requester cannot read, and the DF-1 reconcile
/// sweep (`sweep_unconsumed_approvals`) correctly flags the approval 30 minutes later — but nothing
/// between those two ever reached the owner: the flag lands in an operator log and
/// `owlka-approval-reconcile.jsonl`, neither of which any client renders. Measured on the live store
/// (7-day window): 24 of 94 tapped approvals were never consumed, 22 of the 24 raised by a subagent
/// whose own turn had already ended by the time of the tap — there is no live process left to re-issue
/// the command, at any elapsed time, so raising the retry window would not help (see the PR for the
/// full three-way comparison). The correct fix is honesty, not a guess at re-running the command on
/// the owner's behalf: tell him, on the surface he already reads for every other resolved card.
///
/// WHY THIS NEVER STALE-CLAIMS "went nowhere" FOR A ROW THAT LATER RAN. It
/// reads `unconsumed_alarm_ts`/`consumed_ts` FRESH from whatever `AskRecord`
/// was just fetched — no persisted note, no clock read here. The instant a
/// delayed manual re-run or the synchronous hold consumes the approval,
/// `consumed_ts` is no longer NULL and the very next serve omits the note.
///
/// WHY `unconsumed_alarm_ts.is_some()` ALONE IS NOT ENOUGH. That column is
/// ALSO stamped, by the same sweep, on a decline and on an `AskUserQuestion`
/// answer — purely to retire them from the sweep's own working set (see
/// `sweep_unconsumed_approvals`'s `never_a_candidate` arm). Reading the stamp
/// alone would call a normal decline or a delivered decision card "a stranded
/// approval". This re-derives the sweep's own real-candidate test (approve-role
/// answer, not `AskUserQuestion`) so the two can never drift apart.
fn stranded_approval_note_for(rec: &AskRecord) -> Option<String> {
    if rec.unconsumed_alarm_ts.is_none() || rec.consumed_ts.is_some() {
        return None;
    }
    if rec.fields.get("tool").and_then(|v| v.as_str()) == Some("AskUserQuestion") {
        return None;
    }
    let is_approve =
        answered_role(rec).as_deref().map(|r| APPROVE_ROLES.contains(&r)) == Some(true);
    if !is_approve {
        return None;
    }
    Some(
        "You approved this, but nothing has run it yet. Whatever asked for it has already \
         moved on, so it never came back to spend the approval. If the step is still needed, \
         it will ask again next time it's attempted."
            .to_string(),
    )
}

fn answered_role(rec: &AskRecord) -> Option<String> {
    let opt_no = rec.answered_option?;
    let options = rec.fields.get("options")?.as_array()?;
    for o in options {
        if let Some(n) = o.get("number").and_then(|v| v.as_i64()) {
            if n == opt_no {
                return o.get("role").and_then(|v| v.as_str()).map(|s| s.to_string());
            }
        }
    }
    None
}

/// PROOF THAT AN APPROVAL IS INSIDE THE AGE BOUND (P0).
///
/// The ONLY way to build an `ApprovalVerdict::Approved` inside [`claim_approval`] is
/// [`AgeChecked::approved`], and the only way to build an `AgeChecked` is [`age_checked`], which
/// refuses anything outside [`MAX_UNCONSUMED_APPROVAL_AGE_SECS`]. That makes the bound a property of
/// every RETURN SITE rather than of a particular phase — the failure this fixes was exactly a bound
/// written into one phase (the exact-key consume) while a later phase (the normalized honour) returned
/// Approved with no bound at all, and the stale-row `continue` in the bounded phase fell straight
/// through into the unbounded one. A future phase 5 cannot reintroduce it without deliberately
/// constructing the token. TWO MECHANISMS, HONESTLY LABELLED (independent review).
///
/// The tuple field is private to this submodule, so no code in the parent
/// module can construct an `AgeChecked` except through [`age_gate::age_checked`]
/// — that half IS compile-time. It does NOT stop a future phase writing
/// `ApprovalVerdict::Approved { .. }` directly, because that variant is public;
/// the source-scan test `every_approved_return_site_in_claim_approval_sits_behind_the_age_gate`
/// is what catches THAT, and the behavioural tests catch the consequence. The
/// claim is "hard to do by accident, impossible to do quietly" — not "provably
/// impossible".
mod age_gate {
    use super::{unix_from_iso, AskRecord, MAX_UNCONSUMED_APPROVAL_AGE_SECS};

    pub(super) struct AgeChecked(String);

    impl AgeChecked {
        pub(super) fn approved(self) -> super::ApprovalVerdict {
            super::ApprovalVerdict::Approved { ask_id: self.0 }
        }
        pub(super) fn ask_id(&self) -> &str {
            &self.0
        }
    }

    /// The ONE age gate. `None` = do NOT honour this approval.
    ///
    /// Refuses, in order:
    ///   * an `answered_ts` that is missing or that [`unix_from_iso`] cannot
    ///     parse. FAIL SAFE: the previous code SKIPPED the age
    ///     check when the stamp would not parse, i.e. an unparseable timestamp
    ///     made the claim MORE permissive. The live store already holds rows
    ///     whose `answered_ts` is a bare epoch string, so this was reachable,
    ///     not theoretical. An un-datable approval is simply not honoured (and
    ///     `mark_answered` now refuses to write one in the first place).
    ///   * a NON-FINITE age. `NaN` compares false against EVERY bound, so a range check alone would have
    ///     minted a token for it — a genuine fail-open on a public API that takes an arbitrary `f64` clock
    ///     (found by independent review).
    ///   * a FAR-FUTURE stamp (more than 1s ahead) — a corrupt clock must not
    ///     mint an eternally-fresh approval. 1s of skew is tolerated.
    ///   * anything older than [`MAX_UNCONSUMED_APPROVAL_AGE_SECS`]. This is
    ///     the CUMULATIVE extent, measured from the human's tap, so the
    ///     post-consume replay slide (which re-stamps `consumed_ts` on every
    ///     retry) can extend an approval's life only up to the bound and never
    ///     past it — a retry loop ticking faster than the replay window can no
    ///     longer hold one approval open indefinitely.
    pub(super) fn age_checked(rec: &AskRecord, now: f64) -> Option<AgeChecked> {
        let answered = rec.answered_ts.as_deref().and_then(unix_from_iso)?;
        let age = now - answered;
        if !age.is_finite() || age < -1.0 || age > MAX_UNCONSUMED_APPROVAL_AGE_SECS {
            return None;
        }
        Some(AgeChecked(rec.ask_id.clone()))
    }
}

use age_gate::age_checked;

/// The verdict of a one-shot approval claim (port of claim_approval's return).
#[derive(Debug, Clone, PartialEq, serde::Serialize)]
#[serde(tag = "verdict", rename_all = "lowercase")]
pub enum ApprovalVerdict {
    Approved { ask_id: String },
    Denied { ask_id: String },
    Pending { ask_id: String },
    None,
}

/// The newest PENDING ask carrying this normalized identity in this window —
/// the ONE lookup both `create_ask`'s dedup and `claim_approval`'s pending
/// guard use, so the two can never drift apart (a drift would let the store
/// fold a duplicate at insert while classifying it differently at claim).
/// `blocking = 1` keeps the normalized machinery scoped to blocking permission
/// gates — a hypothetical non-blocking row carrying a norm_key can never
/// swallow a blocking card's identity.
fn find_pending_by_norm(
    conn: &Connection,
    tmux_window_id: &str,
    norm_key: &str,
) -> Result<Option<AskRecord>, StoreError> {
    let rec = conn
        .query_row(
            &format!(
                "SELECT {SELECT_ALL} FROM asks WHERE tmux_window_id = ?1 \
                 AND state = 'pending' AND blocking = 1 \
                 AND json_extract(fields, '$.norm_key') = ?2 \
                 ORDER BY created_ts DESC, rowid DESC LIMIT 1"
            ),
            params![tmux_window_id, norm_key],
            row_to_record,
        )
        .optional()?;
    Ok(rec)
}

// ── PR-C (tmux-retirement, off-tmux 3.x): AUTHORITATIVE conversation_id lookups ─
//
// `conversation_id` is the AUTHORITATIVE dedup / live-gate / claim scope when a
// row (or an incoming action) carries one; `tmux_window_id` (@id) is the
// FALLBACK used only for NULL-conversation rows (pre-PR-A rows, raw tabs, older
// hooks). These native mirrors of the @id lookups are wired into `create_ask`
// and `claim_approval` (PR-B added them observe-only; PR-C promotes them to the
// decision). `conversation_id = ?1` never matches a NULL column, so a NULL row
// can never be resolved by a populated incoming, and a populated row can never
// be resolved by a NULL incoming — the two key spaces never overlap for one row.

/// Native mirror of [`find_pending_by_norm`], keyed on `conversation_id`.
/// `conversation_id = ?1` never matches a NULL column, so pre-PR-A / raw-tab
/// rows can never be a native match.
fn find_pending_by_conversation(
    conn: &Connection,
    conversation_id: &str,
    norm_key: &str,
) -> Result<Option<AskRecord>, StoreError> {
    let rec = conn
        .query_row(
            &format!(
                "SELECT {SELECT_ALL} FROM asks WHERE conversation_id = ?1 \
                 AND state = 'pending' AND blocking = 1 \
                 AND json_extract(fields, '$.norm_key') = ?2 \
                 ORDER BY created_ts DESC, rowid DESC LIMIT 1"
            ),
            params![conversation_id, norm_key],
            row_to_record,
        )
        .optional()?;
    Ok(rec)
}

/// The @id live-gate row: newest pending ask for this (window, gate_key) — the
/// SELECT analogue of the `asks_pending_gate_idx` UNIQUE partial index (which
/// covers ALL pending rows, blocking or not, so this deliberately does NOT
/// filter on `blocking`).
fn find_pending_by_window_gate(
    conn: &Connection,
    tmux_window_id: &str,
    gate_key: &str,
) -> Result<Option<AskRecord>, StoreError> {
    let rec = conn
        .query_row(
            &format!(
                "SELECT {SELECT_ALL} FROM asks WHERE tmux_window_id = ?1 \
                 AND gate_key = ?2 AND state = 'pending' \
                 ORDER BY created_ts DESC, rowid DESC LIMIT 1"
            ),
            params![tmux_window_id, gate_key],
            row_to_record,
        )
        .optional()?;
    Ok(rec)
}

/// Native mirror of [`find_pending_by_window_gate`], keyed on `conversation_id`.
fn find_pending_by_conversation_gate(
    conn: &Connection,
    conversation_id: &str,
    gate_key: &str,
) -> Result<Option<AskRecord>, StoreError> {
    let rec = conn
        .query_row(
            &format!(
                "SELECT {SELECT_ALL} FROM asks WHERE conversation_id = ?1 \
                 AND gate_key = ?2 AND state = 'pending' \
                 ORDER BY created_ts DESC, rowid DESC LIMIT 1"
            ),
            params![conversation_id, gate_key],
            row_to_record,
        )
        .optional()?;
    Ok(rec)
}

/// The fields keys a DEDUP-1 retry refresh overwrites from the INCOMING mint:
/// the investigator BRIEF (so the writer re-runs over the LATEST retry's
/// command/facts) + the display preview + the badge telemetry. Everything else
/// on the existing row — its prose, options, identity keys, hold markers —
/// stays: prose is replaced by the re-run writer, never by the raw floor of a
/// retry (the customer should never watch a good card degrade to a floor).
const RETRY_REFRESH_KEYS: &[&str] = &[
    "command_preview",
    "investigator_resolved_action",
    "investigator_stakes",
    "investigator_reviewer_findings",
    "investigator_user_goal",
    "investigator_recent_why",
    "investigator_recent_activity",
    "investigator_command",
    // The literal target of a non-shell step — refreshed with the rest of the investigator brief so a
    // retry mint never leaves the card pointing at the previous step's file.
    "investigator_action_literal",
    "action_cwd",
    "action_transcript_path",
    "tier",
    "risk_class",
];

/// Merge a retry mint's fields into the EXISTING pending card's fields (DEDUP-1 update-in-place).
/// `None` when the pair is not the permission-card shape this refresh is scoped to (both sides must be
/// the gate's `owlka_card` mint) — the caller then returns the existing row untouched, exactly the
/// older behaviour. Pure + unit-testable.
fn refresh_retry_fields(
    existing: &serde_json::Value,
    incoming: &serde_json::Value,
    now: &str,
) -> Option<Vec<(String, serde_json::Value)>> {
    let ex = existing.as_object()?;
    let inc = incoming.as_object()?;
    let tool_of = |m: &serde_json::Map<String, serde_json::Value>| {
        m.get("tool").and_then(|v| v.as_str()).unwrap_or("").to_string()
    };
    if tool_of(ex) != "owlka_card" || tool_of(inc) != "owlka_card" {
        return None;
    }
    let mut sets: Vec<(String, serde_json::Value)> = Vec::new();
    for k in RETRY_REFRESH_KEYS {
        if let Some(v) = inc.get(*k) {
            sets.push(((*k).to_string(), v.clone()));
        }
    }
    // Back to the upgradeable floor: the background writer re-runs over the
    // refreshed brief and replaces the prose in place (same ask_id). The push
    // stays exactly-once regardless — `fire_card_push` rides the `mark_pushed`
    // claim, so an already-pushed card is refreshed silently, never re-rung.
    sets.push(("permission_floor_pending".into(), serde_json::json!(true)));
    // Observability: how many times this one card has absorbed a retry, and
    // when the latest one landed (the same two keys `bump_pending_retry_count`
    // maintains on the non-refresh collapse arms — one counter, two writers).
    let n = ex.get("retry_count").and_then(|v| v.as_i64()).unwrap_or(0);
    sets.push(("retry_count".into(), serde_json::json!(n + 1)));
    sets.push(("last_retry_ts".into(), serde_json::json!(now)));
    Some(sets)
}

/// Apply [`refresh_retry_fields`] to a norm-deduped pending row and persist the
/// refreshed fields (guarded on the row still being pending — a racing answer
/// wins and the refresh becomes a no-op). Returns the row to hand the caller:
/// refreshed when the refresh applied, the original otherwise. Runs under
/// DB_LOCK (the caller holds it for the whole create).
fn refresh_pending_retry(
    conn: &Connection,
    rec: AskRecord,
    incoming: &serde_json::Value,
) -> Result<AskRecord, StoreError> {
    // ATTRIBUTION FOLLOWS THE LATEST ASKER, ON BOTH ARMS.
    //
    // A parent shares its tmux window with every subagent it spawns, so the dedup
    // key `(tmux_window_id, norm_key)` collapses a parent's ask onto a subagent's
    // row and vice versa. Left alone, the FIRST asker's stamp survives the second
    // asker's refresh and the row reads as subagent-raised when no subagent asked
    // — a false positive in the one number this field exists to produce. That is
    // worse than the undercount it replaced: an undercount reads as "not fixed
    // yet", a false positive reads as evidence.
    //
    // This sits HERE, not in `refresh_retry_fields`, because that function is
    // scoped to `owlka_card` ↔ `owlka_card` and returns `None` for every other
    // pair — and `AskUserQuestion` menus go through `post_ask` and are stamped
    // too. Scoped to the card arm, the same bug simply moved one arm over and no
    // card-to-card test could see it.
    //
    // REMOVED, not set to null, when the refresher has no stamp. `json_set(...,
    // json('null'))` leaves the key PRESENT-but-null: the pre-registered
    // `json_extract(...) IS NOT NULL` query is right either way, but
    // `json_type(...)` and a Rust `fields.get("agent_id").is_some()` both still
    // see it, so a future key-presence reader would silently reintroduce the
    // false positive. Absent means absent.
    let incoming_agent = incoming.get("agent_id").and_then(|v| v.as_str()).map(str::to_string);
    let Some(mut sets) = refresh_retry_fields(&rec.fields, incoming, &now_iso()) else {
        // Not the permission-card pair the BRIEF refresh is scoped to (a plain Bash-shaped row, a decision
        // card, …). The collapse still absorbed an identical retry, so record the repeat count — and nothing
        // else: the stored prose/options/briefs stay byte-untouched (fix/card-flood-dedupe; the
        // older behaviour returned the row entirely unchanged, which left the UI unable to say
        // "asked N times").
        return bump_pending_retry_count(conn, rec, incoming_agent.as_deref());
    };
    if let Some(a) = incoming_agent.as_deref() {
        sets.push(("agent_id".into(), serde_json::Value::String(a.to_string())));
    }
    // WHO ASKED — ADDITIVE, alongside the last-asker-wins stamp above rather than instead of it.
    // `agent_id` keeps its documented meaning (the latest asker, for the raised-by-a-subagent count);
    // `requesters` accumulates EVERY agent that asked, because that is the question the answer path has
    // to answer and the latest asker cannot answer it. This is the write that stops the collapse
    // destroying the first asker's identity and refusing the agent whose card the user is actually
    // reading.
    if let Some(set) = requesters_with(&rec.fields, &requester_token(incoming_agent.as_deref())) {
        sets.push((REQUESTERS_KEY.into(), serde_json::json!(set)));
    }
    // TARGETED WRITE (F5). This used to read the whole `fields` blob, merge into it in Rust and write the
    // WHOLE thing back — a read-modify-write racing the card writer's own read-modify-write, with the
    // boolean `decision_card_upgraded` marker (which this path then DELETED) as the only anti-clobber
    // guard. It is now a single `json_set` over exactly the brief/telemetry keys, in the same shape
    // `bump_pending_retry_count` already used, and it BUMPS `fields_version` so any card writer holding
    // an older snapshot can no longer commit. `decision_card_upgraded` is still cleared — a refreshed
    // brief SHOULD be re-written — but it is no longer load-bearing for safety.
    let mut sql = String::from(if incoming_agent.is_some() {
        "UPDATE asks SET fields = json_set(json_remove(fields, '$.decision_card_upgraded')"
    } else {
        "UPDATE asks SET fields = json_set(json_remove(fields, '$.decision_card_upgraded', '$.agent_id')"
    });
    let mut binds: Vec<Box<dyn rusqlite::ToSql>> = Vec::new();
    for (key, value) in &sets {
        // A JSON string binds as TEXT; anything else (bool/number/array/object)
        // must be re-parsed by sqlite or json_set would store it as a string.
        match value {
            serde_json::Value::String(s) => {
                sql.push_str(&format!(", '$.{key}', ?{}", binds.len() + 1));
                binds.push(Box::new(s.clone()));
            }
            other => {
                sql.push_str(&format!(", '$.{key}', json(?{})", binds.len() + 1));
                binds.push(Box::new(other.to_string()));
            }
        }
    }
    sql.push_str(&format!(
        ", '$.{FIELDS_VERSION_KEY}', COALESCE(json_extract(fields, '$.{FIELDS_VERSION_KEY}'), 0) + 1) \
         WHERE ask_id = ?{} AND state = 'pending' AND resolved_ts IS NULL \
           AND json_valid(fields) AND json_type(fields) = 'object'",
        binds.len() + 1
    ));
    binds.push(Box::new(rec.ask_id.clone()));
    let n = conn.execute(&sql, rusqlite::params_from_iter(binds.iter().map(|b| b.as_ref())))?;
    if n == 0 {
        // Raced a resolution — the answer wins; hand back the snapshot we read.
        return Ok(rec);
    }
    let refreshed = conn.query_row(
        &format!("SELECT {SELECT_ALL} FROM asks WHERE ask_id = ?1"),
        params![rec.ask_id],
        row_to_record,
    )?;
    Ok(refreshed)
}

/// DEDUP-1 REPEAT COUNT (fix/card-flood-dedupe). Record that the ONE existing pending card just
/// absorbed another materially-identical mint: bump `fields.retry_count` and stamp
/// `fields.last_retry_ts`, touching NOTHING else.
///
/// Applied on EVERY create-time collapse arm that previously returned the row
/// untouched — the exact `(window, gate_key)` collision (which covers
/// non-blocking and non-command asks too) and the norm-key fold for pairs the
/// owlka_card brief-refresh is not scoped to — so the UI can render "asked N
/// times" for any collapsed card (display count = retry_count + 1; the
/// owlka_card brief-refresh path counts via `refresh_retry_fields`).
///
/// SAFETY / RACES:
///   * Single targeted `json_set` statement under [`DB_LOCK`], guarded on the
///     row still being live-pending AND `fields` being a JSON object — a racing
///     resolution wins (no-op, snapshot returned), and a malformed legacy blob
///     is never touched.
///   * It cannot clobber prose/options/upgrade markers (it writes only the two
///     count keys). The one benign race with the full-blob writers
///     (`upgrade_card_fields` / `refresh_pending_retry`) can at worst lose a
///     count increment — cosmetic, never content.
fn bump_pending_retry_count(
    conn: &Connection,
    rec: AskRecord,
    incoming_agent: Option<&str>,
) -> Result<AskRecord, StoreError> {
    // VERSION BUMP IS CONDITIONAL, AND THE CONDITION IS "DID WE WRITE `requesters`".
    //
    // The count-only write still does NOT bump, for the original reason: it
    // touches two COUNT keys, can never invalidate a card writer's snapshot of
    // the CONTENT, and blocking the writer over it would cost a real card
    // upgrade (e.g. the native-prompt grade, which composes its fields from
    // scratch) to protect nothing.
    //
    // That justification became FALSE the moment this arm also started writing
    // `requesters`, which is routing state and not a count. Without a bump,
    // `upgrade_card_fields` matches on an unchanged `fields_version` and its
    // whole-blob write lands on top, reverting the set to the snapshot the card
    // writer read minutes earlier. Both directions were measured through the
    // store API and both are live defects:
    //
    //   * NARROWING — A mints, the writer reads, B collapses in
    //     (`["AGENT-A","AGENT-B"]`), the upgrade lands and restores
    //     `["AGENT-A"]`. AGENT-B is a genuine asker and now gets `None`: an
    //     EXTRA CARD, which is exactly what the requester set exists to avoid.
    //   * WIDENING — the same sequence on a legacy row reverts the record to
    //     ABSENT, so the positive-evidence-only fallback re-opens and an agent
    //     that never asked gets `Approved`. The fail-open this change exists to
    //     close, re-opened by a different writer.
    //
    // NOT OBSERVED LIVE, stated plainly rather than implied: all 15 collapsed
    // blocking rows in the store are `owlka_card`, which takes the
    // `refresh_pending_retry` arm that already bumps. So this arm is reachable
    // and unguarded, but there is no measured instance of it firing.
    // Same last-asker-wins attribution as the brief-refresh arm above; see the
    // comment there for why it must cover this arm too.
    //
    // WHO ASKED — and the requester SET is appended on this arm for the same reason the stamp is. This is
    // the arm a plain Bash-shaped row takes, which is the common case for an agent's command, so a fix
    // present only on the brief-refresh arm would leave the dominant path recording nothing and every
    // claim on it falling through to the legacy allow. Computed in Rust rather than as a SQL json array
    // union, which sqlite has no clean expression for; the row is re-read under the same DB_LOCK.
    let appended = requesters_with(&rec.fields, &requester_token(incoming_agent));
    let requesters_json = appended.as_ref().map(|s| serde_json::json!(s).to_string());
    let n = match (incoming_agent, requesters_json.as_deref()) {
        (Some(a), Some(rq)) => conn.execute(
            "UPDATE asks SET fields = json_set(fields, \
                 '$.retry_count', COALESCE(json_extract(fields, '$.retry_count'), 0) + 1, \
                 '$.last_retry_ts', ?1, '$.agent_id', ?2, '$.requesters', json(?4), \
                 '$.fields_version', COALESCE(json_extract(fields, '$.fields_version'), 0) + 1) \
             WHERE ask_id = ?3 AND state = 'pending' AND resolved_ts IS NULL \
               AND json_valid(fields) AND json_type(fields) = 'object'",
            params![now_iso(), a, rec.ask_id, rq],
        )?,
        (Some(a), None) => conn.execute(
            "UPDATE asks SET fields = json_set(fields, \
                 '$.retry_count', COALESCE(json_extract(fields, '$.retry_count'), 0) + 1, \
                 '$.last_retry_ts', ?1, '$.agent_id', ?2) \
             WHERE ask_id = ?3 AND state = 'pending' AND resolved_ts IS NULL \
               AND json_valid(fields) AND json_type(fields) = 'object'",
            params![now_iso(), a, rec.ask_id],
        )?,
        (None, Some(rq)) => conn.execute(
            "UPDATE asks SET fields = json_set(json_remove(fields, '$.agent_id'), \
                 '$.retry_count', COALESCE(json_extract(fields, '$.retry_count'), 0) + 1, \
                 '$.last_retry_ts', ?1, '$.requesters', json(?3), \
                 '$.fields_version', COALESCE(json_extract(fields, '$.fields_version'), 0) + 1) \
             WHERE ask_id = ?2 AND state = 'pending' AND resolved_ts IS NULL \
               AND json_valid(fields) AND json_type(fields) = 'object'",
            params![now_iso(), rec.ask_id, rq],
        )?,
        (None, None) => conn.execute(
            "UPDATE asks SET fields = json_set(json_remove(fields, '$.agent_id'), \
                 '$.retry_count', COALESCE(json_extract(fields, '$.retry_count'), 0) + 1, \
                 '$.last_retry_ts', ?1) \
             WHERE ask_id = ?2 AND state = 'pending' AND resolved_ts IS NULL \
               AND json_valid(fields) AND json_type(fields) = 'object'",
            params![now_iso(), rec.ask_id],
        )?,
    };
    if n == 0 {
        // Raced a resolution (or a non-object legacy blob) — the snapshot stands.
        return Ok(rec);
    }
    let refreshed = conn.query_row(
        &format!("SELECT {SELECT_ALL} FROM asks WHERE ask_id = ?1"),
        params![rec.ask_id],
        row_to_record,
    )?;
    Ok(refreshed)
}

/// One-shot, race-safe approval claim for a blocking gate (port of
/// claim_approval). Fail-closed: the only "approved" path is a fresh, matching,
/// unconsumed approval that THIS call consumed via `UPDATE ... WHERE consumed_ts
/// IS NULL`. Every other verdict the caller treats as deny.
///
/// NORMALIZED phases (DD-1): when the caller supplies the action's `norm_key` + its `window_id`, the
/// claim also recognises rows carrying the SAME `fields.norm_key` in the SAME window. Phase order is
/// DENY-FIRST so the fuzzier normalized identity can only ever TIGHTEN the verdict:
///   1. normalized GUARD — a PENDING normalized duplicate → `Pending`; a
///      NEWEST normalized answer that is a deny → `Denied`. This runs BEFORE
///      the exact consume, so a fresh normalized DENY beats even a stale
///      unconsumed exact approve (the human's most recent word wins).
///   2. EXACT one-shot consume (behaviour unchanged from the Python port).
///   3. EXACT classification — a pending or denied exact row → that verdict.
///      Runs BEFORE the normalized honour so a legacy exact-key deny (a row
///      with no norm_key) can never be out-voted by a drifted approve.
///   4. normalized HONOUR — the newest normalized answer, when it is an approve, is honoured. The
///      FIRST claim consumes the row (stamps `consumed_ts`) and is UNBOUNDED in time (NEVER-TIMEOUT —
///      the owner's tap is never lost to a clock); further claims within
///      [`NORM_APPROVAL_VALIDITY_SECS`] of the answer are SIBLING WAITERS of a dedup-collapsed card
///      and get the SAME verdict (DEDUP-1 multi-waiter — one card, N blocked retries, one tap answers
///      them all). A consumed approve outside that replay window matches nothing (→ `None`, the gate
///      re-cards a genuinely new execution). A newer normalized DENY always wins at phase (1).
///
/// `requester` is the AGENT asking — `Some(agent_id)` for a subagent,
/// `None` for the session's own main thread, which is a real identity and not
/// an unknown one (the hook omits the key entirely for a main-thread call; see
/// `agent_id_from_event`). It is matched against the set of agents that
/// actually asked, so an approval granted for one agent's card can never be
/// spent by an agent that never asked. See [`requester_may_consume`].
pub fn claim_approval(
    path: &PathBuf,
    gate_key: &str,
    norm_key: Option<&str>,
    window_id: Option<&str>,
    requester: Option<&str>,
    now: Option<f64>,
) -> Result<ApprovalVerdict, StoreError> {
    // Backward-compatible entry: NO native conversation scope, so every row is
    // matched via the @id (`tmux_window_id`) fallback — the exact pre-PR-C
    // behaviour. Retained so the many existing call sites and the Python-parity
    // tests keep exercising the @id path unchanged. The live gate hook uses
    // [`claim_approval_scoped`] and passes the seam tab's conversation_id.
    claim_approval_scoped(path, gate_key, norm_key, window_id, None, requester, None, now)
}

/// Stamp a consume and record the attempt that presented it, in ONE statement.
///
/// `guard` decides which state the row must be in for the write to land:
/// [`ConsumeGuard::First`] = still unconsumed (the classic one-shot consume, which
/// also stamps `resolved_ts`); [`ConsumeGuard::Replay`] = already consumed (the
/// post-consume sibling replay, which only re-stamps `consumed_ts`);
/// [`ConsumeGuard::Reopen`] = already consumed AND still carrying exactly the
/// attempts the caller proved refused, so two racing retries cannot both reopen
/// one approval.
///
/// The attempt is appended only while fewer than [`attempt::MAX_ATTEMPTS`] are
/// recorded: past that a reopen is refused anyway, so a long replay loop cannot
/// grow the row without bound. A row whose `fields` is not a JSON object keeps
/// its fields untouched and records nothing, which can only ever refuse a later
/// reopen (see `attempt::every_attempt_was_refused`).
fn stamp_consume(
    conn: &Connection,
    rec: &AskRecord,
    ts: f64,
    requester: Option<&str>,
    attempt: Option<&ClaimAttempt>,
    guard: ConsumeGuard,
) -> Result<usize, StoreError> {
    let mut attempts = attempt::recorded_attempts(&rec.fields);
    let prior = attempts.len() as i64;
    if attempts.len() < attempt::MAX_ATTEMPTS {
        attempts.push(attempt::attempt_record(attempt, requester, ts));
    }
    let attempts_json = serde_json::Value::Array(attempts).to_string();
    let fields_sql = "fields = CASE WHEN json_valid(fields) AND json_type(fields) = 'object' \
         THEN json_set(fields, '$.consume_attempts', json(?4), \
              '$.fields_version', COALESCE(json_extract(fields, '$.fields_version'), 0) + 1) \
         ELSE fields END";
    let n = match guard {
        ConsumeGuard::First => conn.execute(
            &format!(
                "UPDATE asks SET consumed_ts = ?1, resolved_ts = ?2, {fields_sql} \
                 WHERE ask_id = ?3 AND consumed_ts IS NULL"
            ),
            params![ts, iso_from_unix(ts), rec.ask_id, attempts_json],
        )?,
        ConsumeGuard::Replay => conn.execute(
            &format!(
                "UPDATE asks SET consumed_ts = ?1, {fields_sql} \
                 WHERE ask_id = ?3 AND consumed_ts IS NOT NULL"
            ),
            // ?2 is unused by this arm; bound so all three share one placeholder map.
            params![ts, Option::<i64>::None, rec.ask_id, attempts_json],
        )?,
        ConsumeGuard::Reopen => conn.execute(
            &format!(
                "UPDATE asks SET consumed_ts = ?1, {fields_sql} \
                 WHERE ask_id = ?3 AND consumed_ts IS NOT NULL \
                   AND json_valid(fields) AND json_type(fields) = 'object' \
                   AND COALESCE(json_array_length(fields, '$.consume_attempts'), 0) = ?2"
            ),
            params![ts, prior, rec.ask_id, attempts_json],
        )?,
    };
    Ok(n)
}

/// Which row state [`stamp_consume`] requires. See its doc.
#[derive(Clone, Copy)]
enum ConsumeGuard {
    First,
    Replay,
    Reopen,
}

/// PR-C AUTHORITY FLIP (tmux-retirement, off-tmux 3.x). Same one-shot claim as
/// [`claim_approval`], but the SCOPE for the normalized-guard and exact-consume
/// phases is AUTHORITATIVELY `conversation_id` when the claimant supplies one
/// (the seam tab's `--session-id`); `window_id` (@id) is the FALLBACK used only
/// for a NULL-conversation claim (pre-PR-A rows, raw tabs, older hooks).
///
/// This is what closes the §1 collision at claim time: two seam tabs share the
/// literal `@detached`, so keying on the window let one tab's grant be consumed
/// by the OTHER; keyed on the distinct conversation_id, `claim(conversation A)`
/// can NEVER resolve a card that belongs to conversation B. A claim whose
/// conversation_id does not match a candidate row (or that lands on a legacy
/// NULL row) is SKIPPED, which fails toward re-asking (a visible extra card),
/// never toward answering the wrong session (silent and unrecoverable).
///
/// `attempt` identifies THIS tool call (`tool_use_id` + transcript). Every honour records it on the
/// row, and a CONSUMED approval is honoured again only when every recorded attempt is provably refused
/// before it ran — a sibling PreToolUse hook (the printer-safety gate) refusing the same call no
/// longer burns the user's yes. See [`attempt`] for the proof and why it fails closed.
#[allow(clippy::too_many_arguments)]
pub fn claim_approval_scoped(
    path: &PathBuf,
    gate_key: &str,
    norm_key: Option<&str>,
    window_id: Option<&str>,
    conversation_id: Option<&str>,
    requester: Option<&str>,
    attempt: Option<&ClaimAttempt>,
    now: Option<f64>,
) -> Result<ApprovalVerdict, StoreError> {
    let ts = now.unwrap_or_else(now_unix);
    let claimant = requester_token(requester);
    let _g = db_lock();
    let conn = connect(path)?;

    // PR-C authoritative scope: conversation_id when present, else @id.
    let conv = conversation_id.map(str::trim).filter(|s| !s.is_empty());
    let win_opt = window_id.map(str::trim).filter(|s| !s.is_empty());
    let nk_opt = norm_key.map(str::trim).filter(|s| !s.is_empty());

    // (1) NORMALIZED GUARD — pending duplicate / newest-answer-is-deny. The
    // newest normalized answer is fetched once and reused by phase (4). The
    // guard runs when a norm_key is present AND the action carries a scope
    // (conversation_id, else window_id).
    let mut norm_latest: Option<AskRecord> = None;
    if let Some(nk) = nk_opt {
        let pending_dup = match (conv, win_opt) {
            (Some(cid), _) => find_pending_by_conversation(&conn, cid, nk)?,
            (None, Some(win)) => find_pending_by_norm(&conn, win, nk)?,
            (None, None) => None,
        };
        if let Some(rec) = pending_dup {
            // Deny-safe: never approve while the human-facing card is open.
            return Ok(ApprovalVerdict::Pending { ask_id: rec.ask_id });
        }
        norm_latest = match (conv, win_opt) {
            (Some(cid), _) => conn
                .query_row(
                    &format!(
                        "SELECT {SELECT_ALL} FROM asks WHERE conversation_id = ?1 \
                         AND state = 'answered' AND blocking = 1 \
                         AND json_extract(fields, '$.norm_key') = ?2 \
                         ORDER BY answered_ts DESC, rowid DESC LIMIT 1"
                    ),
                    params![cid, nk],
                    row_to_record,
                )
                .optional()?,
            (None, Some(win)) => conn
                .query_row(
                    &format!(
                        "SELECT {SELECT_ALL} FROM asks WHERE tmux_window_id = ?1 \
                         AND state = 'answered' AND blocking = 1 \
                         AND json_extract(fields, '$.norm_key') = ?2 \
                         ORDER BY answered_ts DESC, rowid DESC LIMIT 1"
                    ),
                    params![win, nk],
                    row_to_record,
                )
                .optional()?,
            (None, None) => None,
        };
        if let Some(rec) = norm_latest.as_ref() {
            if answered_role(rec).as_deref() == Some("deny") {
                // Deny-safe: a denied duplicate is NEVER silently approved —
                // and a NEWER normalized deny beats any older exact approve.
                //
                // BOUNDED AT [`DECLINE_MEMORY_SECS`]. The verdict itself is unchanged for a RECENT decline; what the
                // bound adds is an honest end to the memory, so a "no" said yesterday does not silently deny the same
                // command forever with no way to revisit it except closing the window. Past the bound the row stops
                // answering for the action and the gate asks properly again — the same shape as the ratified approval
                // bound ("after that it needs reapproving").
                //
                // FAIL-SAFE DIRECTION: an UNPARSEABLE or MISSING `answered_ts`
                // keeps the deny (`unwrap_or(true)` on the in-window test). A
                // decline whose age cannot be established is honoured, never
                // discarded — losing a refusal is the expensive mistake here.
                let in_window = decline_is_in_window(rec, ts);
                if in_window {
                    return Ok(ApprovalVerdict::Denied { ask_id: rec.ask_id.clone() });
                }
            }
        }
    }

    // The exact-key SCOPE check, shared by the exact consume (2) and the exact
    // reopen (3b) so the two can never disagree about whose approval a row is.
    // See the SCOPE THE ONE-SHOT note in phase (2) for why each arm exists.
    let exact_in_scope = |rec: &AskRecord| -> bool {
        match conv {
            // AUTHORITATIVE: the row must belong to THIS conversation. A legacy
            // NULL-conversation approval (or one earned by another conversation)
            // does NOT match a conversation-scoped claim — it re-asks rather
            // than risk a cross-session misroute.
            Some(cid) => rec.conversation_id.as_deref().map(str::trim) == Some(cid),
            // @id FALLBACK: honour the approval only in its granting window.
            None => match (win_opt, rec.tmux_window_id.trim().is_empty()) {
                (Some(mine), false) => mine == rec.tmux_window_id.trim(),
                _ => true,
            },
        }
    };

    // (2) EXACT consume: candidate approvals — answered + blocking +
    // unconsumed, newest first (unchanged from the Python port).
    let candidates: Vec<AskRecord> = {
        let mut stmt = conn.prepare(&format!(
            "SELECT {SELECT_ALL} FROM asks WHERE gate_key = ?1 AND state = 'answered' \
             AND blocking = 1 AND consumed_ts IS NULL ORDER BY answered_ts DESC, rowid DESC"
        ))?;
        let rows = stmt.query_map(params![gate_key], row_to_record)?;
        let mut v = Vec::new();
        for r in rows {
            v.push(r?);
        }
        v
    };
    for rec in &candidates {
        let role = answered_role(rec);
        if role.as_deref().map(|r| APPROVE_ROLES.contains(&r)) != Some(true) {
            continue;
        }
        // WHO ASKED. `gate_key` is sha256("cmd:" + command) and the window filter below is shared by a parent
        // and every subagent it spawns, so without this an agent that never asked consumed the grant given
        // for another agent's card. Skipping the candidate rather than returning early is deliberate: a
        // DIFFERENT unconsumed approval that this claimant DID ask for is still allowed to match.
        if !requester_may_consume(&rec.fields, &claimant) {
            continue;
        }
        // ── SCOPE THE ONE-SHOT ─────────────────────────────────
        // `gate_key` is sha256("cmd:" + command) — no cwd, no window, no time.
        // An unconsumed approval was therefore a machine-wide, never-expiring
        // bearer token for a command STRING: any byte-identical re-execution,
        // in a different window, a different working directory, or days later,
        // consumed it and returned `allow` with NO card.
        //
        // That is not theoretical. At the time this was written the live store
        // held 321 standing unconsumed approvals, among them
        // `rm -rf tf50b (+3 more steps)` — a RELATIVE path, which deletes a
        // different folder from a different cwd — and several `git push -f`.
        //
        // Two bounds, both erring toward asking again rather than silently
        // allowing:
        //
        //  * SCOPE. Honour the approval only in the scope it was granted for.
        //    PR-C: that scope is AUTHORITATIVELY the conversation_id when the
        //    claim carries one — the row must belong to the SAME conversation,
        //    so a grant given to conversation A is never consumed by conversation
        //    B even though both seam tabs share the literal `@detached`. When the
        //    claim carries NO conversation_id it falls back to the @id window
        //    check (the pre-PR-C behaviour). When the scope on either side is
        //    unknown the check cannot be made, so it is skipped rather than
        //    guessed.
        //  * AGE. A bound generous enough never to touch the user deciding at his own pace (the never-timeout
        //    amendment protects the wait between the card appearing and his tap, which is minutes to hours),
        //    while killing the "same command, next week, different folder" case.
        //
        // The residual gap is cwd: it is not in `gate_key` at all, so a re-run
        // in a different directory within the same scope and window of time
        // still matches. Closing that means changing key derivation, which
        // invalidates every stored approval — a bigger change than belongs in
        // an incident fix.
        if !exact_in_scope(rec) {
            continue; // granted for a different conversation / tab — re-ask
        }
        // AGE (the shared gate — see `age_checked`). A row that fails it is skipped here AND cannot be
        // honoured by the normalized phase below, because that phase runs the same gate. This `continue` fell
        // through to phase (4), which had no bound at all.
        let Some(checked) = age_checked(rec, ts) else {
            continue; // stale / undatable bearer token — re-ask
        };
        // Consume the one-shot approval AND stamp the universal resolved_ts in the same atomic UPDATE.
        // `consumed_ts` (float) keeps the blocking one-shot semantics; `resolved_ts` (ISO) is the universal
        // drop-everywhere signal `/asks/pending` + the envelope key on. A blocking card was already
        // 'answered' (so it left the pending feed), but stamping resolved_ts here makes a consumed card
        // unambiguously resolved for any surface that inspects the row directly. The same statement records
        // THIS call as the attempt that presented the approval, so a sibling hook's refusal can later be
        // proved and the yes honoured again — see `attempt`.
        let n = stamp_consume(&conn, rec, ts, requester, attempt, ConsumeGuard::First)?;
        if n == 1 {
            return Ok(checked.approved());
        }
        // Lost the race; keep scanning for any OTHER fresh approval.
    }

    // (3) EXACT classification — a pending/denied exact row wins over the
    // normalized honour, so a legacy deny (a row without norm_key) can never
    // be out-voted by a drifted approve.
    //
    // PR-C: scoped to the AUTHORITATIVE conversation when the claim carries one,
    // so a pending/denied card in a DIFFERENT seam tab (which shares the gate_key
    // for the same command on the shared `@detached`) can never cross-report its
    // Pending/Denied into THIS conversation. A NULL-conversation claim keeps the
    // exact @id-wide query (the pre-PR-C behaviour).
    let latest = match conv {
        Some(cid) => conn
            .query_row(
                &format!(
                    "SELECT {SELECT_ALL} FROM asks WHERE gate_key = ?1 \
                     AND conversation_id = ?2 \
                     ORDER BY created_ts DESC, rowid DESC LIMIT 1"
                ),
                params![gate_key, cid],
                row_to_record,
            )
            .optional()?,
        None => conn
            .query_row(
                &format!(
                    "SELECT {SELECT_ALL} FROM asks WHERE gate_key = ?1 \
                     ORDER BY created_ts DESC, rowid DESC LIMIT 1"
                ),
                params![gate_key],
                row_to_record,
            )
            .optional()?,
    };
    if let Some(rec) = latest {
        if rec.state == "pending" {
            return Ok(ApprovalVerdict::Pending { ask_id: rec.ask_id });
        }
        if rec.state == "answered" && answered_role(&rec).as_deref() == Some("deny") {
            return Ok(ApprovalVerdict::Denied { ask_id: rec.ask_id });
        }
    }

    // (3b) EXACT REOPEN — a CONSUMED exact-key approval whose every recorded attempt was refused before
    // it ran (a sibling PreToolUse hook said no to the same call) is honoured again for this call. Runs
    // AFTER the exact classification, so a newer pending or declined card for the command always wins;
    // same requester, scope and age gates as the consume in (2). A row with no recorded attempt is never
    // reopened — see `attempt`.
    let consumed: Vec<AskRecord> = {
        let mut stmt = conn.prepare(&format!(
            "SELECT {SELECT_ALL} FROM asks WHERE gate_key = ?1 AND state = 'answered' \
             AND blocking = 1 AND consumed_ts IS NOT NULL ORDER BY answered_ts DESC, rowid DESC"
        ))?;
        let rows = stmt.query_map(params![gate_key], row_to_record)?;
        let mut v = Vec::new();
        for r in rows {
            v.push(r?);
        }
        v
    };
    for rec in &consumed {
        if answered_role(rec).as_deref().map(|r| APPROVE_ROLES.contains(&r)) != Some(true)
            || !requester_may_consume(&rec.fields, &claimant)
            || !exact_in_scope(rec)
            || !attempt::every_attempt_was_refused(&rec.fields)
        {
            continue;
        }
        let Some(checked) = age_checked(rec, ts) else {
            continue; // stale / undatable — re-ask
        };
        if stamp_consume(&conn, rec, ts, requester, attempt, ConsumeGuard::Reopen)? == 1 {
            return Ok(checked.approved());
        }
        // Lost a reopen race to a concurrent retry: that call holds the yes.
    }

    // (4) NORMALIZED HONOUR — the newest normalized answer (already fetched;
    // a deny already returned at phase 1), when it is a FRESH, unconsumed
    // approve.
    if let Some(rec) = norm_latest {
        // WHO ASKED. MUST be here as well as in the exact phase: this is the path real commands take (the
        // live gate hook always supplies norm_key + window_id), so a check present only at phase (2) would
        // refuse the cross-agent consume and then hand out the very same approval one phase later. Returning
        // `None` rather than falling through is the fail-towards-not-answering direction — the gate raises a
        // fresh card for the agent that actually wants the action.
        if !requester_may_consume(&rec.fields, &claimant) {
            return Ok(ApprovalVerdict::None);
        }
        // AGE — the SHARED gate (`age_checked`), applied here.
        //
        // What it keeps from NEVER-TIMEOUT: the owner's tap is not lost to a short clock. The live failure
        // that amendment fixed was a retry arriving 94 MINUTES after the tap and matching nothing; a 24-hour
        // bound honours that retry with a day to spare, so a slow decision or a slow retry is still never
        // punished.
        //
        // What it stops (the reason it is now here at all): before this, the
        // FIRST consuming claim in this phase was UNBOUNDED, and the live gate
        // hook always supplies norm_key + window_id, so this — not the bounded
        // exact-key phase above — is the path real commands take. The live
        // store held 83 unconsumed approvals older than a day, up to 21.3 days,
        // including `rm -rf` and `git push --force-with-lease` rows, every one
        // of them still spendable by a byte-identical re-run.
        //
        // The gate is measured from the human's TAP, so it also bounds the
        // CUMULATIVE extent of the replay slide below: a loop retrying faster
        // than the replay window used to hold one approval open forever (40
        // replays kept a token alive 57 hours in the probe). It now ends at the
        // bound, whatever the retry cadence.
        //
        // A far-future or unparseable `answered_ts` is refused by the same
        // gate — see `age_checked`.
        let Some(checked) = age_checked(&rec, ts) else {
            return Ok(ApprovalVerdict::None); // stale / undatable → re-card
        };
        // Freshness regimes INSIDE the age bound:
        //   * FIRST (consuming) claim — allowed anywhere inside the bound. An unconsumed approve is the
        //     owner's standing one-shot answer to THIS normalized action in THIS window; the retry that
        //     finally arrives claims it (the live failure: the user approved at 17:11, the drifted-bytes
        //     retry came 94 min later, consumed nothing, and his decision was silently lost). Exactly-once
        //     stands: the atomic consume below still fires once. A newer normalized DENY still wins outright
        //     at phase (1).
        //   * SIBLING replay (row already consumed) — additionally bounded by
        //     [`NORM_APPROVAL_VALIDITY_SECS`]: the multi-waiter window covers
        //     a dedup-collapsed retry storm, while a genuinely NEW execution
        //     long after the consume legitimately re-cards.
        // BUG-2: the POST-CONSUME replay window is measured from the LAST ATTEMPT (`consumed_ts`), NOT the
        // tap time (`answered_ts`). Two defects this fixes:
        //   * the LATE-CONSUME miss — the FIRST consume is unbounded
        //     (never-timeout), so the tap can be honoured long after it was
        //     made; an `answered_ts`-anchored window was then ALREADY expired,
        //     so the very next retry of a FAILED/timed-out first attempt matched
        //     nothing and re-carded immediately. Anchoring to `consumed_ts`
        //     gives every retry a full window measured from when the action
        //     actually STARTED, not from the (possibly much earlier) tap.
        //   * "until it completes" — the honour block below re-stamps
        //     `consumed_ts` to now on each replay, so the window SLIDES: an
        //     action that keeps failing and being re-attempted holds its one
        //     approval until it stops being actively retried. A gap longer than
        //     the window is a genuinely NEW execution, which re-cards. Deny-first
        //     (phase 1) is unaffected — a newer normalized deny still wins.
        let consume_age = rec.consumed_ts.map(|c| ts - c);
        let within_replay_window =
            consume_age.map(|a| (-1.0..=NORM_APPROVAL_VALIDITY_SECS).contains(&a)).unwrap_or(false);
        // Inside the age bound already (`age_checked` above), so the FIRST consume is free and only the
        // sibling replay needs its own window. A CARD OVERRULES ANYTHING. An approval of an AGENT-REQUESTED
        // DECISION (`owlka-ask-owner`) is no longer single-use. it was good for ONE run, so a second run of
        // the step the user had approved went back to the reviewer, which refused it again: a reviewer
        // verdict re-blocking a step he had decided. It now has the same validity window as every other card
        // (first claim inside the 24-hour age bound, then the sliding replay window), and nothing in this
        // function treats it differently.
        let fresh = rec.consumed_ts.is_none() || within_replay_window;
        let is_approve =
            answered_role(&rec).as_deref().map(|r| APPROVE_ROLES.contains(&r)) == Some(true);
        // A SIBLING HOOK'S REFUSAL DOES NOT SPEND THE YES. A consumed approval that is otherwise not fresh
        // (past the replay window) is honoured again when every call it was presented to was provably refused
        // before running. Checked only when needed: it reads the transcript.
        if is_approve
            && !fresh
            && rec.consumed_ts.is_some()
            && attempt::every_attempt_was_refused(&rec.fields)
        {
            if stamp_consume(&conn, &rec, ts, requester, attempt, ConsumeGuard::Reopen)? == 1 {
                return Ok(checked.approved());
            }
            return Ok(ApprovalVerdict::None); // a concurrent retry took the reopen
        }
        if is_approve && fresh {
            // MULTI-WAITER VERDICT (DEDUP-1). A dedup-collapsed card can have SEVERAL blocked gate processes
            // retrying against it (the live storm: four retries of one force-push, one card). When the ONE card
            // resolves, EVERY waiter with that normalized fingerprint gets the verdict: the first claim consumes
            // the row (stamps consumed_ts, exactly as before); a FURTHER claim within the SAME freshness window
            // still honours the approval instead of re-carding the identical action the user just approved (the
            // 06:30 re-card after his 06:28 approval was this exact miss). The window
            // ([`NORM_APPROVAL_VALIDITY_SECS`]) bounds the replay: outside it a new execution legitimately
            // re-cards. Deny stays ABSOLUTE — a newer normalized deny already returned at phase (1), before any
            // honour is considered.
            if rec.consumed_ts.is_none() {
                let n = stamp_consume(&conn, &rec, ts, requester, attempt, ConsumeGuard::First)?;
                if n == 1 {
                    return Ok(checked.approved());
                }
                // Lost the consume race to a SIBLING WAITER — the approval is
                // real and fresh, so this waiter gets the same verdict.
                return Ok(checked.approved());
            }
            // Already consumed but still inside the (consume-anchored) replay window — a re-attempt of the SAME
            // approved action. SLIDE the window (BUG-2): re-stamp `consumed_ts` to now so the approval survives
            // as long as the action keeps being actively retried, re-carding only after a >window idle gap.
            // Best-effort: the verdict is Approved regardless of whether the slide lands.
            //
            // CUMULATIVE BOUND: the slide is still measured between attempts, but the row only reaches here
            // having passed `age_checked`, so the total life of one approval ends at
            // MAX_UNCONSUMED_APPROVAL_AGE_SECS from the tap however many times it slides. A loop retrying every
            // 59 minutes used to hold one approval open forever. The replay is recorded as an attempt too: if it
            // RAN, a later reopen must see that and refuse. So a failed write is an error (the gate then holds
            // the call) rather than an unrecorded run.
            stamp_consume(&conn, &rec, ts, requester, attempt, ConsumeGuard::Replay)?;
            return Ok(checked.approved());
        }
        // Stale / non-approve: no normalized match.
    }

    Ok(ApprovalVerdict::None)
}


// ── Live health probe (Rust-collapse Wave 1, Surface A keystone) ──────────
//
// Port of the original Python `ask_store.py`::is_healthy` (~line 107): a CACHED
// LIVE probe over the RUST store (`asks-rust.sqlite3`). The conv `health.summary`
// "approval card storage" check calls THIS so the native pill reports on the
// native brain's storage, NOT Python's `asks.sqlite3` — the whole point of
// Surface A.
//
// Semantics mirrored from Python:
//   * A simple successful `SELECT 1` over the DB => healthy.
//   * 5-second cache so a chatty caller (the pill polls) doesn't re-open the
//     DB on every call. The cached verdict is returned inside the TTL.
//   * Fail-CLOSED: any open/query failure => `false`. A broken store is an
//     honest "approval card storage" failure on the pill, never a silent ok.
//
// NOT ported: Python's boot-latch self-recovery (`_ask_store_healthy` +
// `init_db()` re-run). The Rust store has no boot latch — every writer path
// calls `connect()` which runs `init_db`-equivalent PRAGMAs, and `init_db` is
// idempotent. The live SELECT-1 is the complete health signal here.

/// Cache TTL for the live health probe — matches Python's `_HEALTH_PROBE_TTL_S`.
const HEALTH_PROBE_TTL: Duration = Duration::from_secs(5);

/// `(last_probe_instant, last_ok)`. `None` = never probed (cold).
static HEALTH_PROBE_CACHE: Mutex<Option<(Instant, bool)>> = Mutex::new(None);

/// Cheap liveness check: open the store read path and `SELECT 1`. True iff the
/// DB opens and answers. Port of Python's `_live_probe`. Best-effort: any error
/// (open failure, locked, corrupt) reads as not-live (fail-closed).
fn live_probe(path: &PathBuf) -> bool {
    // `connect()` runs the WAL/synchronous PRAGMAs (and would create the parent
    // dir + file) — but a missing file means the store has never been written,
    // which for the pill is still "reachable/healthy" once it opens. The
    // SELECT 1 is the actual liveness signal.
    match Connection::open(path) {
        Ok(conn) => conn.query_row("SELECT 1", [], |_| Ok(())).is_ok(),
        Err(_) => false,
    }
}

/// How long the health probe will wait to acquire [`DB_LOCK`] before calling
/// the store WEDGED. Long enough that ordinary contention (every guarded region
/// is one sqlite statement) never trips it, short enough that the pill's poll
/// is never blocked for a noticeable time.
const WRITE_LOCK_PROBE_BUDGET: Duration = Duration::from_millis(2_000);

/// Can a WRITER get in? (P0/F7.)
///
/// `is_healthy` used to `SELECT 1` on its OWN connection and never touch
/// `DB_LOCK` — so the one failure that actually bricks approvals, a guard that
/// nobody ever gives back, was invisible to every health surface while the app
/// looked fine. This tries to take the real lock, briefly, and reports failure
/// as unhealthy. Poisoning is NOT unhealthy: `db_lock` recovers from it (the
/// invariants are per-statement), so a poisoned-but-free lock is a working
/// store; the recovery logs, and this probe stays true.
fn write_lock_reachable() -> bool {
    let deadline = Instant::now() + WRITE_LOCK_PROBE_BUDGET;
    loop {
        match DB_LOCK.try_lock() {
            Ok(_) => return true,
            Err(std::sync::TryLockError::Poisoned(_)) => return true,
            Err(std::sync::TryLockError::WouldBlock) => {
                if Instant::now() >= deadline {
                    eprintln!(
                        "[ask-store] health probe could not acquire DB_LOCK within {:?} — \
                         reporting the approval store UNHEALTHY (a writer may be wedged)",
                        WRITE_LOCK_PROBE_BUDGET
                    );
                    return false;
                }
                std::thread::sleep(Duration::from_millis(5));
            }
        }
    }
}

/// Live health gate for the RUST ask store (port of ask_store.py::is_healthy).
/// Returns a cached verdict within `HEALTH_PROBE_TTL`, otherwise re-probes via
/// `live_probe` over `db_path()` (`asks-rust.sqlite3`) AND
/// [`write_lock_reachable`]. Fail-closed.
pub fn is_healthy() -> bool {
    let now = Instant::now();
    {
        let guard = HEALTH_PROBE_CACHE.lock().unwrap_or_else(|e| e.into_inner());
        if let Some((last_ts, last_ok)) = *guard {
            if now.duration_since(last_ts) < HEALTH_PROBE_TTL {
                return last_ok;
            }
        }
    }
    let ok = live_probe(&db_path()) && write_lock_reachable();
    let mut guard = HEALTH_PROBE_CACHE.lock().unwrap_or_else(|e| e.into_inner());
    *guard = Some((now, ok));
    ok
}


// Every test binary runs against a throwaway $HOME, never the real one (see owlka-test-home).
