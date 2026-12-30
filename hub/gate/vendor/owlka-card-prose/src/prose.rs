//! Shared grandma-prose FLOOR — the deterministic, never-empty, never-generic
//! card-context generator + shippability gate.
//!
//! WHY THIS IS SHARED (grandma-card enrichment)
//! -------------------------------------------------------
//! The user's hard requirement: EVERY approval card the phone shows must carry rich plain-English
//! prose (what's happening / why it paused / what each option does) — never the bare iOS generic
//! ("Claude is asking for a decision in your terminal…"). The Gate-1 PreToolUse hook
//! (`examples/owlka-gate1-hook.rs`) already enforced this on the tool calls IT intercepts. But a
//! NATIVE Claude Code permission prompt bypasses the hook entirely — no ask-store card is created, so
//! the desktop's `pending_prompt` projection was empty and iOS fabricated the generic card.
//!
//! The fix is a RESOLUTION route (enrich, never block): `terminal::
//! native_pending_prompt` detects the live pane prompt and builds an enriched
//! card. To build that card it needs the SAME deterministic floor + shippability
//! rules the hook uses. Rather than re-implement (and drift), the floor lives
//! HERE in the library and BOTH the hook and the pending_prompt path call it.
//!
//! This module is a faithful port of the floor functions that were previously
//! private to `owlka-gate1-hook.rs` (`is_raw_tool_name_title`,
//! `card_context_is_shippable`, the `BANNED_*` lists, `deterministic_floor_context`,
//! `deterministic_other_side`, `menu_card_prose`, `capitalize_first`). The hook
//! now `use`s them so there is one source of truth.
//!
//! CONTRACT: every function returns NON-EMPTY, NON-GENERIC text, or — for the
//! `*_is_shippable` gate — a bool. None of these can ever produce the bare iOS
//! generic. They never spawn a process and never block.

use std::io::Write as _;
use std::path::PathBuf;
use std::time::{Duration, Instant};

use owlka_card_grader::{canonical_gloss, grade_card, GradeOutcome, RankCandidate, RankOutcome};
use owlka_risk_classifier::RiskResult;

/// The banned placeholder body (the exact string the floor eliminates).
pub const BANNED_BODY: &str = "I don't have more detail to share on this one";

/// A card body that is ONLY one of these is NOT shippable — it must be replaced by the action-specific
/// deterministic floor or the judge's copy. A body that merely CONTAINS one of these as a fragment of
/// a fuller sentence is fine; we reject only the bare generic stand-in.
pub const BANNED_GENERIC_BODIES: &[&str] = &[
    "This makes a change on your Mac.",
    "This makes a change on your Mac. Use Discuss if you'd like me to spell out exactly what changes before it runs.",
    "This makes a change on your computer.",
    "This makes a change on your computer. Use Discuss if you'd like me to spell out exactly what changes before it runs.",
];

/// The GENERIC-FLOOR titles deleted in GATE-REFINEMENT §2. A card title that is
/// one of these is NOT shippable (forces the action-specific floor / judge copy).
///
/// Both wordings are listed (Windows copy pass): the generators that used to emit the "Mac" phrasing
/// now say "computer", but the "Mac" strings stay banned too rather than being renamed in place — an
/// OLDER generator, a cached draft, or a judge that still reaches for the old phrase must be caught
/// exactly as before.
pub const BANNED_GENERIC_TITLES: &[&str] = &[
    "Run a command on your Mac",
    "Run an action on your Mac",
    "Change a file on your Mac",
    "Run a command on your computer",
    "Run an action on your computer",
    "Change a file on your computer",
];

/// The bare iOS no-envelope-fallback body — the exact generic string this whole
/// enrichment route exists to eliminate (the grandma-card bug). A shipped card
/// body that IS this string is a regression, so the shippability gate rejects it.
pub const BANNED_IOS_FALLBACK_BODY: &str =
    "Claude is asking for a decision in your terminal. Pick an option below, or tap Discuss to answer in your own words.";

/// Capitalise the first character of a string. Multibyte-safe.
pub fn capitalize_first(s: &str) -> String {
    let mut chars = s.chars();
    match chars.next() {
        Some(first) => first.to_uppercase().collect::<String>() + chars.as_str(),
        None => String::new(),
    }
}

/// True if `title` is a raw tool-name title like "Use Agent" / "Use Bash"
/// (these must never ship). Matches "Use <CamelTool>" with no further detail.
pub fn is_raw_tool_name_title(title: &str) -> bool {
    let t = title.trim();
    if let Some(rest) = t.strip_prefix("Use ") {
        // A single capitalised token with no spaces is a raw tool name
        // ("Use Agent", "Use WebFetch"); "Use Homebrew to install X" is fine.
        return !rest.trim().is_empty() && !rest.trim().contains(' ');
    }
    false
}

/// Is this (title, body) pair shippable on a card? Both must be non-empty, the
/// title must not be a raw tool name, the body must not be the banned
/// placeholder OR the bare iOS generic fallback, and neither may be one of the
/// deleted generic stand-ins. Pure + testable.
pub fn card_context_is_shippable(title: &str, body: &str) -> bool {
    let title = title.trim();
    let body = body.trim();
    if title.is_empty() || body.is_empty() {
        return false;
    }
    if is_raw_tool_name_title(title) {
        return false;
    }
    if body.eq_ignore_ascii_case(BANNED_BODY) {
        return false;
    }
    // The grandma-card bug: a card body that IS the bare iOS generic fallback
    // must never ship — that is precisely the string this route eliminates.
    if body.eq_ignore_ascii_case(BANNED_IOS_FALLBACK_BODY) {
        return false;
    }
    if BANNED_GENERIC_TITLES
        .iter()
        .any(|g| title.eq_ignore_ascii_case(g))
    {
        return false;
    }
    if BANNED_GENERIC_BODIES
        .iter()
        .any(|g| body.eq_ignore_ascii_case(g))
    {
        return false;
    }
    true
}

/// The deterministic FLOOR context for a card whose per-tool derivation came
/// back empty/placeholder. This is the "a card still SHIPS" path.
///
/// Uses the SPECIFIC plain-English reason the classifier already authored for
/// THIS action (`verdict_reason`, e.g. "Make a GitHub repo public — anyone on
/// the internet can then read it"), then the risk intent, then a tool-shaped
/// plain effect name. NEVER the deleted generic floor. Both title + body are
/// non-empty, non-placeholder, non-raw-tool-name → pass `card_context_is_shippable`.
pub fn deterministic_floor_context(
    tool_name: &str,
    verdict_reason: &str,
    risk: &RiskResult,
) -> (String, String) {
    let reason = verdict_reason.trim();
    let intent_raw = risk.intent.trim();
    let intent = if BANNED_GENERIC_TITLES
        .iter()
        .any(|g| intent_raw.eq_ignore_ascii_case(g))
    {
        ""
    } else {
        intent_raw
    };

    let (title, body) = if !reason.is_empty() {
        if let Some((head, tail)) = reason
            .split_once(" \u{2014} ")
            .or_else(|| reason.split_once(" - "))
        {
            (
                capitalize_first(head.trim()),
                format!("{}.", tail.trim().trim_end_matches('.')),
            )
        } else {
            (
                capitalize_first(reason),
                "Claude is doing this as part of the current task. Approving lets it run; \
                 declining stops just this step."
                    .to_string(),
            )
        }
    } else if !intent.is_empty() {
        (
            capitalize_first(intent),
            "Claude is doing this as part of the current task. Approving lets it run; \
             declining stops just this step."
                .to_string(),
        )
    } else {
        // FIX-2: never the deleted generic placeholder ("Take an action for the current task"). Derive a
        // CONCRETE, tool-shaped action.
        let t = tool_shaped_action(tool_name);
        (
            t,
            "Claude needs to confirm this step before it runs. Approving lets it run; \
             declining stops just this step."
                .to_string(),
        )
    };
    (title, body)
}

/// The deterministic balanced "other side" line — why a flagged action is STILL LIKELY THE RIGHT
/// THING. Never names a raw command. When the recorded facts ground a claim (reversibility), it states
/// that specific claim; otherwise it is EMPTY — the canned "part of the task you set … approving lets
/// it carry on" filler is BANNED (fresh-20 review): a closing note must be specific to the card or
/// absent, silence beats filler.
pub fn deterministic_other_side(risk: &RiskResult) -> String {
    if risk.reversibility_claim.trim() == "This can be undone." {
        "This is a normal step in the task Claude is doing for you, and it can be \
         undone if it turns out wrong — so approving is usually safe."
            .to_string()
    } else {
        String::new()
    }
}

/// Grandma-prose for an AskUserQuestion / pure-menu card. Returns
/// `(work_context, why_gated, the_other_side)`. A menu card must carry the SAME
/// rich plain-English context every approval card does — never the bare
/// boilerplate. If the headline-derived context fails the shippable floor, a
/// still-rich generic fallback is used (NEVER a bare string).
pub fn menu_card_prose(headline: &str) -> (String, String, String) {
    let menu_context = backtick_wrap_markdown_tokens(&format!(
        "Claude has reached a point in its work where it needs your decision: \
         \u{201c}{}\u{201d} The choices below are exactly what it offered; each says what it does.",
        headline.trim().trim_end_matches(['.', '?']),
    ));
    let menu_why = "Claude paused here because this is a decision only you can make \u{2014} \
         nothing runs and nothing on your computer changes until you pick one of the choices \
         below."
        .to_string();
    // BANNED CANNED CLOSER (fresh-20 review): the former "This is a safe checkpoint, not a risky action —
    // …" reassurance shipped verbatim on every decision card. A closing note must be specific to the card
    // or ABSENT — silence beats filler. The neutral "nothing runs until you pick" reassurance already
    // lives (once) in `menu_why` above, so the floor stays a complete, honest decision card without a
    // dedicated filler paragraph.
    let menu_other_side = String::new();
    let work_context = if card_context_is_shippable(headline, &menu_context) {
        menu_context
    } else {
        "Claude needs you to choose how it should carry on with the current task. \
         The options below are exactly what it offered."
            .to_string()
    };
    (work_context, menu_why, menu_other_side)
}

/// The grandma prose for a NATIVE Claude Code permission prompt detected from the terminal pane (the
/// grandma-card enrichment route). A native prompt carries no command string and no agent description
/// — only the question line + the option labels the pane showed. This builds rich, honest context that
/// NEVER claims more than is known, and is GUARANTEED non-empty + shippable.
///
/// Returns `(headline, work_context, why_gated, the_other_side)`.
///
/// `question` is the scraped question line (e.g. "Do you want to proceed?") — may
/// be empty. `option_labels` are the labels the pane showed (e.g. ["Yes", "Yes,
/// and don't ask again", "No"]). The headline prefers the question line, else a
/// plain honest fallback (NEVER a raw tool name, NEVER the iOS generic).
pub fn native_prompt_prose(
    question: &str,
    option_labels: &[String],
) -> (String, String, String, String) {
    let q = question.trim().trim_end_matches(['.', '?']).trim();
    let headline = if !q.is_empty() {
        let cap = capitalize_first(q);
        // Restore a trailing question mark — a native prompt is a question.
        format!("{cap}?")
    } else {
        "Claude needs your decision to continue".to_string()
    };

    // work_context: what is happening, in plain words. We know Claude paused on a
    // built-in permission question in this terminal tab and is waiting on a choice.
    let work_context = if !q.is_empty() {
        format!(
            "Claude is working in this terminal tab and has paused to ask you: \
             \u{201c}{q}\u{201d} It cannot carry on until you choose one of the options below."
        )
    } else {
        "Claude is working in this terminal tab and has paused on a built-in \
         permission question. It cannot carry on until you choose one of the options below."
            .to_string()
    };

    // why_gated: why it paused — honest about the choices being exactly what the
    // terminal offered, and what to do if they don't make sense.
    let why_gated = if option_labels.is_empty() {
        "Claude Code paused for your permission before doing the next step. \
         Nothing runs and nothing on your computer changes until you answer."
            .to_string()
    } else {
        let choices = describe_choices(option_labels);
        format!(
            "Claude Code paused for your permission before doing the next step. \
             The choices are exactly what the terminal offered: {choices}. \
             Nothing runs and nothing on your computer changes until you pick one. \
             If a choice does not make sense, decline and ask Claude what it wanted."
        )
    };

    // No canned closer fragment here (fresh-20 round-2): the former tail re-used the banned "declining
    // stops just this one step" fragment.
    let other_side = "This is Claude asking permission before it acts, which is the \
         safe-by-default behaviour. If the action fits what you wanted, approving lets it \
         carry on; if you are unsure, declining is always safe."
        .to_string();

    // Floor guarantee: the headline + work_context must pass the shippable gate;
    // if the (already-rich) text somehow tripped a banned phrase, fall back to a
    // still-rich generic — never a bare or generic-iOS string.
    let work_context = if card_context_is_shippable(&headline, &work_context) {
        work_context
    } else {
        "Claude is working in this terminal tab and has paused to ask your permission \
         before the next step. The options below are exactly what the terminal offered."
            .to_string()
    };

    (headline, work_context, why_gated, other_side)
}

/// Render the option labels as a plain-English list, lightly classifying the
/// common Yes / Yes-and-allow-always / No triad so the reader knows what each
/// choice means without TUI literacy.
fn describe_choices(labels: &[String]) -> String {
    let mut parts: Vec<String> = Vec::new();
    for l in labels {
        let low = l.to_lowercase();
        let gloss = if low.contains("don't ask") || low.contains("dont ask") || low.contains("always")
        {
            format!("\u{201c}{l}\u{201d} (approve and stop asking for this)")
        } else if low.starts_with("yes") || low.starts_with("allow") || low.starts_with("approve") {
            format!("\u{201c}{l}\u{201d} (approve this once)")
        } else if low.starts_with("no") || low.starts_with("deny") || low.starts_with("cancel") {
            format!("\u{201c}{l}\u{201d} (decline)")
        } else {
            format!("\u{201c}{l}\u{201d}")
        };
        parts.push(gloss);
    }
    parts.join(", ")
}

// ── Pipeline-B FACTS INVARIANT (the 08:43 bare card) ─────────────
//
// LIVE FAILURE this closes: a real ask — a worker's
// `EnterWorktree` fired Claude Code's native "Do you want to proceed?" (Yes/No); the scrape kept ONLY
// the question line, so the card that reached the user's phone carried zero facts (the buglog's
// Pipeline-B `facts=""` hole: every prose surface was the generic paused-boilerplate). The CARD-5
// headline guard passed it because the question line was non-empty — but "Do you want to proceed?"
// NAMES NOTHING.
//
// THE INVARIANT: a native-fallback card can no longer be CONSTRUCTED factless.
// `NativePromptFacts` is the ONLY currency the native mint accepts
// (`synthetic_native_record` takes it by type — a facts-free call site is a
// COMPILE error, the same structural cure as the CARD-6 newtype), and its ONLY
// constructor (`extract`) refuses the generic-question-with-no-context shape.
// When the question is generic, the scraped CONTEXT LINES above the prompt (the
// tool header + argument preview Claude Code draws inside its own dialog — the
// command text is right there in the pane) become the card's facts; when there
// is neither a concrete question nor context, there is nothing to put on a card
// and the mint refuses (CARD-5 semantics: no card beats a factless card).

/// Content-free native-prompt questions: the harness's own confirm phrasings that name NO target. A
/// card whose ONLY content is one of these is the exact factless shape.
pub fn native_question_is_generic(question: &str) -> bool {
    let q = question
        .trim()
        .trim_end_matches(['.', '?', '!'])
        .trim()
        .to_lowercase();
    matches!(
        q.as_str(),
        "" | "do you want to proceed"
            | "would you like to proceed"
            | "do you want to continue"
            | "would you like to continue"
            | "proceed"
            | "continue"
            | "are you sure"
            | "are you sure you want to proceed"
            | "are you sure you want to continue"
    )
}

/// The validated facts of a scraped native prompt (Pipeline B). PRIVATE fields:
/// the only constructor is [`NativePromptFacts::extract`], so holding one PROVES
/// the card has something concrete to say — a concrete question, scraped context
/// lines, or both. `synthetic_native_record` (the single native mint) requires
/// one by type; there is no way to compile a factless native card.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct NativePromptFacts {
    question: String,
    context_lines: Vec<String>,
    /// Parallel to `context_lines`: was this line part of the dialog's indented
    /// raw COMMAND-PREVIEW block? See `ContextLine`.
    preview_flags: Vec<bool>,
}

/// A scraped context line plus the one structural fact the card needs about it:
/// whether it came from the dialog's indented raw command-preview block, rather
/// than from the dialog's own prose (its header, the tool's description, the
/// reason it is asking).
///
/// This crate cannot see the pane; `pane_parser::scraped_prompt_context_marked`
/// measures the indent and hands the answer over. It is the load-bearing input
/// to BOTH the headline subject and the sentence the card shows the customer.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ContextLine {
    pub text: String,
    pub preview: bool,
}

impl NativePromptFacts {
    /// Validate-and-construct. `question` is the scraped question line (may be
    /// generic); `context_lines` are the substantive pane lines ABOVE it (tool
    /// header / argument preview — `pane_parser::scraped_prompt_context`).
    /// Returns `None` when the question is generic AND no context line
    /// survives trimming — the factless shape a card must never ship.
    /// Legacy entry point: no preview marking available, so every line counts
    /// as dialog prose. Production goes through [`Self::extract_marked`].
    pub fn extract(question: &str, context_lines: &[String]) -> Option<Self> {
        let marked: Vec<ContextLine> = context_lines
            .iter()
            .map(|s| ContextLine { text: s.clone(), preview: false })
            .collect();
        Self::extract_marked(question, &marked)
    }

    /// Validate-and-construct from PREVIEW-MARKED lines.
    pub fn extract_marked(question: &str, context: &[ContextLine]) -> Option<Self> {
        let q = question.trim().to_string();
        // HARD REFUSE (incident): a GARBLED/truncated raw-command scrape as the question line means the
        // capture is torn — refuse the mint OUTRIGHT, even if context lines survive. A garbled question is
        // evidence the scrape mis-picked a command line as the prompt; a card built on it (the
        // `Lor/Library/…' && claude --dangerously-skip-permissions?` specimen) is exactly the garbage the
        // customer must never see. This is stricter than the concrete-target check below, which the context
        // fallback would otherwise paper over.
        if native_headline_is_garbled(&q) {
            return None;
        }
        let kept: Vec<(String, bool)> = context
            .iter()
            .map(|c| (c.text.trim().to_string(), c.preview))
            .filter(|(s, _)| !s.is_empty())
            .take(6)
            .collect();
        let ctx: Vec<String> = kept.iter().map(|(s, _)| s.clone()).collect();
        let preview_flags: Vec<bool> = kept.iter().map(|(_, p)| *p).collect();
        let question_concrete =
            !native_question_is_generic(&q) && native_card_names_concrete_target(&q);
        if !question_concrete && ctx.is_empty() {
            return None;
        }
        Some(NativePromptFacts { question: q, context_lines: ctx, preview_flags })
    }

    /// The scraped question line, verbatim (identity anchor / fingerprint input).
    pub fn question(&self) -> &str {
        &self.question
    }

    /// The scraped context lines above the prompt (may be empty when the
    /// question itself is concrete).
    pub fn context_lines(&self) -> &[String] {
        &self.context_lines
    }

    /// The context lines that are the dialog's OWN PROSE — its header, the
    /// tool's description, the reason it is asking — with the indented raw
    /// command preview removed. These are the only lines allowed to become the
    /// card's face or its body: a card that quotes the command preview
    /// reproduces, inside the card, the raw terminal text the card exists to
    /// replace.
    pub fn dialog_prose_lines(&self) -> Vec<&str> {
        self.context_lines
            .iter()
            .enumerate()
            .filter(|(i, _)| !self.preview_flags.get(*i).copied().unwrap_or(false))
            .map(|(_, s)| s.as_str())
            .collect()
    }


    /// A plain-English sentence naming the scraped context, for the floor
    /// prose. `None` when there are no context lines (the concrete-question
    /// case keeps today's floor wording byte-identical).
    pub fn context_sentence(&self) -> Option<String> {
        // DELIBERATELY UNFILTERED, and this is a real residual.
        //
        // The card's FACE must never be raw shell — an approvable card with a
        // command-line headline is worse than no card, so the headline subject
        // is chosen from dialog prose only (see `native_prompt_prose_with_facts`).
        // The BODY is different: for most dialogs the indented argument preview
        // is the ONLY place the concrete target appears. `EnterWorktree` with
        // `path: /Users/x/.../harden-tests` is the canonical case, and
        // `pipeline_b_0843_prompt_with_dialog_context_mints_with_facts` asserts
        // the work_context names that path. Filtering the preview out of the
        // body would strip the very fact that makes those cards answerable.
        //
        // The consequence, stated rather than glossed: when the preview is a
        // multi-line shell script, the card body still quotes it, so raw
        // command text can still reach the phone inside the card. That is
        // narrower than the leak this change fixes (the naked pane block with
        // its menu and footer chrome, on a card-less conversation) but it is
        // not nothing. Narrowing it means summarising a command preview rather
        // than quoting it, which changes what every native card SAYS and wants
        // its own before/after on real cards.
        if self.context_lines.is_empty() {
            return None;
        }
        Some(format!(
            "The terminal shows what this is about: {}.",
            self.context_lines.join(" \u{2014} ")
        ))
    }
}

/// The native floor prose, FACTS-AWARE (Pipeline-B facts invariant). Wraps [`native_prompt_prose`]
/// and:
///   * derives a CONCRETE headline from the first context line when the
///     question is generic ("EnterWorktree \u{2014} do you want to proceed?"
///     instead of the target-free "Do you want to proceed?"), so the CARD-5
///     concrete-target guard holds by construction;
///   * weaves the scraped context into `work_context` (maximum-clarity golden
///     rule: the card names what the terminal is actually about).
/// With a concrete question and no context lines the output is byte-identical
/// to [`native_prompt_prose`].
pub fn native_prompt_prose_with_facts(
    facts: &NativePromptFacts,
    option_labels: &[String],
) -> (String, String, String, String) {
    let (mut headline, mut work_context, why_gated, other_side) =
        native_prompt_prose(facts.question(), option_labels);
    if let Some(ctx_sentence) = facts.context_sentence() {
        work_context = format!("{work_context} {ctx_sentence}");
        if native_question_is_generic(facts.question()) {
            let q = facts
                .question()
                .trim()
                .trim_end_matches(['.', '?'])
                .to_lowercase();
            let ask = if q.is_empty() { "do you want to proceed".to_string() } else { q };
            // THE SUBJECT IS CHOSEN FROM THE DIALOG'S OWN PROSE, NEVER FROM THE COMMAND PREVIEW (the user's `rm`
            // leak).
            //
            // THE LIVE FAILURE. Claude Code's own Bash safety analysis raised a
            // non-overridable permission prompt over a multi-line script.
            // `scraped_prompt_context` returns the six dialog lines above the
            // question; for that dialog the window opened INSIDE the indented
            // command-preview box. Borrowing `context_lines().first()` produced
            //     `echo "  free now: $(df -h / | awk \u{2014} do you want to proceed?`
            // which `native_card_names_concrete_target` rightly refuses, so
            // CARD-5 refused the whole mint. Measured, 79 times on one window in
            // `~/Library/Logs/owlka-trace.log`.
            //
            // WHY THE REFUSAL WAS THE HARM. No card means iOS draws no decision
            // cover and quotes the raw pane block verbatim into the conversation
            // instead (`SummaryTranscriptView.blockingMenuBlock`), and the
            // selector stays unanswered because only a minted row carries the
            // `live_selector` class the keystroke belt needs.
            //
            // WHY A CHOOSER, NOT A VETO. The first cut at this walked all six
            // lines and took the first that `native_card_names_concrete_target`
            // did not reject. That is the CARD-5 predicate itself, so "never a
            // headline the guard would reject" was a tautology, and one pane
            // width away it picked `for d in cargo-target-waved rev710-i` — a
            // raw-shell face on an APPROVABLE card, which is worse than the leak
            // it replaced (see `native_headline_is_action_sentence`: "Let Claude
            // skip asking permission from now on" was approved from a garbled
            // face). Preview lines are now excluded BEFORE the guard is
            // consulted, by where they sat in the dialog rather than by how they
            // read, so a command line can never be the subject however innocent
            // its text. The guard still runs, as a guard.
            let subject = facts
                .dialog_prose_lines()
                .into_iter()
                .map(|line| {
                    let s: String = line.chars().take(120).collect();
                    format!("{s} \u{2014} {ask}?")
                })
                .find(|candidate| native_card_names_concrete_target(candidate));
            if let Some(s) = subject {
                headline = s;
            }
            // NO PROSE LINE NAMES THE ACTION: the generic headline stands and
            // CARD-5 refuses the mint. No card, exactly as before this change.
            //
            // AN "HONEST FALLBACK" CARD WAS BUILT HERE AND REMOVED, and the reason is worth keeping. It said
            // "Claude is waiting on a prompt Owlka could not summarise" and quoted the terminal beneath it, so
            // the session would unblock instead of stranding. It also lit up
            // `native_mint_refuses_raw_command_shrapnel_scrape` — the specimen where the capture was TORN and the
            // pane held nothing but `… && claude --dangerously-skip-permissions`. That card would have quoted
            // shell shrapnel to the phone under an honest-sounding headline, and Owlka cannot tell a torn capture
            // from a prompt that is merely hard to read. A dialog Owlka cannot describe still mints nothing, and
            // the stranding is declared as a residual rather than papered over with a card that says little and
            // quotes much.
        }
    }
    // The floor guarantee holds for the rewritten pieces too.
    let work_context = if card_context_is_shippable(&headline, &work_context) {
        work_context
    } else {
        "Claude is working in this terminal tab and has paused to ask your permission \
         before the next step. The options below are exactly what the terminal offered."
            .to_string()
    };
    (headline, work_context, why_gated, other_side)
}

/// A tool-shaped, CONCRETE-as-possible action phrase for when no resolved action label is available.
/// NEVER the deleted generic placeholder ("Take an action for the current task") and never one of the
/// BANNED_GENERIC_TITLES — FIX-2. Same tool vocabulary FAMILY as `pre_judge::resolve_action` (the
/// upstream resolver); wording may differ since this is the last-resort floor, not the primary label,
/// so they are not required to be byte-identical.
pub fn tool_shaped_action(tool_name: &str) -> String {
    match tool_name {
        "Edit" | "Write" | "MultiEdit" | "NotebookEdit" => {
            "Change a file in this project".to_string()
        }
        "Agent" | "Task" => "Start a helper worker for this task".to_string(),
        "Read" | "Glob" | "Grep" | "NotebookRead" => "Look at files on your computer".to_string(),
        "WebFetch" | "WebSearch" => "Look something up online".to_string(),
        // NOTE: "Run a command on your Mac" is a BANNED_GENERIC_TITLE (it can't
        // ship as a headline), so the Bash floor phrase must differ from it.
        "Bash" => "Run a step on your computer for this task".to_string(),
        "" => "Carry out the next step in this task".to_string(),
        other => format!("Use the {other} tool"),
    }
}

/// A CONCRETE action phrase derived from the RAW COMMAND's own words, for the degradation-floor
/// headline when NO resolved action is available (live failure: a bulk `rm` card that shipped the
/// generic "Run a step on your Mac" template because the floor was reached with an empty
/// `resolved_action`). This is the belt on the pre-judge's braces: the pre-judge normally computes a
/// named `resolved_action` for the delete class (buglog GC-8 /), but a native-fallback /
/// held-floor / stale-row path can reach the floor with that field blank — this shapes the headline
/// from the command itself so the customer STILL sees "Permanently delete …", never the generic tool
/// phrase.
///
/// DETERMINISTIC + NO FILESYSTEM PROBE — the pre-judge owns the read-only counts
/// (they ride on `facts`/`concrete_stakes`); this only reads the command's literal
/// words. Card-safe target naming mirrors the pre-judge `git_delete` rules
/// (§4.19a): a target is shown as a bare quoted BASENAME, never a raw path; a token
/// that cannot be read honestly (glob, `$VAR`≠`$HOME`, quote/backtick/substitution)
/// is NEVER echoed — the phrase then names the OPERATION without inventing a target.
/// Returns `None` for anything but the `rm` delete class (the reported failure);
/// the caller then keeps today's tool-shaped floor. Pure + unit-testable.
pub fn command_shaped_action(command: &str) -> Option<String> {
    let toks: Vec<&str> = command.split_whitespace().collect();
    // Skip leading wrappers (`sudo`, `env`, …) and `FOO=bar` env assignments to
    // find the real command word — the same lead the pre-judge delete parser skips.
    let mut i = 0;
    while let Some(&w) = toks.get(i) {
        if matches!(w, "sudo" | "command" | "env" | "nice" | "nohup" | "time") {
            i += 1;
            continue;
        }
        let is_env_assign = !w.starts_with('-')
            && w.contains('=')
            && w
                .split('=')
                .next()
                .map(|k| !k.is_empty() && k.chars().all(|c| c.is_ascii_alphanumeric() || c == '_'))
                .unwrap_or(false);
        if is_env_assign {
            i += 1;
            continue;
        }
        break;
    }
    // Only the `rm` delete class is shaped here (word-boundary: NOT `rmdir`).
    if toks.get(i).copied() != Some("rm") {
        return None;
    }

    let mut recursive = false;
    let mut after_dashdash = false;
    let mut clean_targets: Vec<String> = Vec::new();
    let mut had_target = false;
    for &t in &toks[i + 1..] {
        if !after_dashdash && t == "--" {
            after_dashdash = true;
            continue;
        }
        if !after_dashdash && t.len() > 1 && t.starts_with('-') {
            if t == "--recursive" || t == "--dir" {
                recursive = true;
            } else if !t.starts_with("--") && t.chars().skip(1).any(|c| c == 'r' || c == 'R') {
                recursive = true;
            }
            continue;
        }
        had_target = true;
        if let Some(name) = card_safe_delete_basename(t) {
            clean_targets.push(name);
        }
    }
    if !had_target {
        return None; // `rm --help` / no operand — nothing concrete to name.
    }

    let noun = if recursive { "folder" } else { "file" };
    // NO-NAMES + FACTS-FIRST reconciliation: the basename is the deterministic fact and ALWAYS ships, but
    // introduced explicitly AS a name ("the folder named “X”") — the floor cannot invent a description,
    // so it presents the name honestly as a name.
    let phrase = match clean_targets.len() {
        // Targets present but none readable honestly (glob / variable): name the
        // OPERATION, never an invented target.
        0 => format!("Permanently delete {noun}s on your computer"),
        1 => format!("Permanently delete the {noun} named \u{201c}{}\u{201d}", clean_targets[0]),
        n => format!(
            "Permanently delete {n} {noun}s including those named {}",
            join_quoted_names(&clean_targets, 2)
        ),
    };
    Some(phrase)
}

/// The card-safe display BASENAME of one `rm` target token, or `None` when no
/// trustworthy basename can be read (mirrors the pre-judge `git_delete`
/// `delete_display_name`, kept card-local to avoid a cross-crate coupling on the
/// floor path). `$HOME`/`${HOME}` is a resolvable prefix; any other shell
/// metacharacter means the token is unreliable.
fn card_safe_delete_basename(tok: &str) -> Option<String> {
    if tok.contains(|c| matches!(c, '"' | '\'' | '`' | '\\' | '*' | '?' | '[')) {
        return None;
    }
    let body = strip_home_prefix_local(tok).unwrap_or(tok);
    if body.contains('$') {
        return None;
    }
    let trimmed = body.trim_end_matches('/');
    let name = trimmed.rsplit('/').next().unwrap_or(trimmed);
    if name.is_empty() || matches!(name, "~" | "." | ".." | "$HOME" | "${HOME}") {
        return None;
    }
    Some(name.to_string())
}

/// If `tok` begins with `$HOME`/`${HOME}` (followed by `/` or end — NOT
/// `$HOMEWORK`), return the remainder; else `None`. Card-local mirror of the
/// pre-judge helper.
fn strip_home_prefix_local(tok: &str) -> Option<&str> {
    for prefix in ["${HOME}", "$HOME"] {
        if let Some(rest) = tok.strip_prefix(prefix) {
            if rest.is_empty() || rest.starts_with('/') {
                return Some(rest);
            }
        }
    }
    None
}

/// Join card-safe quoted basenames, capped, with an "and N more" tail.
fn join_quoted_names(names: &[String], cap: usize) -> String {
    let shown: Vec<String> = names
        .iter()
        .take(cap)
        .map(|n| format!("\u{201c}{n}\u{201d}"))
        .collect();
    let extra = names.len().saturating_sub(cap);
    if extra > 0 {
        format!("{} and {extra} more", shown.join(", "))
    } else if shown.len() <= 1 {
        shown.join(", ")
    } else {
        let (last, rest) = shown.split_last().unwrap();
        format!("{} and {last}", rest.join(", "))
    }
}

/// Lower-case ONLY the first character (so "Merge a pull request" reads naturally
/// after "Claude wants to …"; proper nouns later in the phrase like "GitHub" stay).
fn decap_first(s: &str) -> String {
    let mut chars = s.chars();
    match chars.next() {
        Some(c) => c.to_lowercase().collect::<String>() + chars.as_str(),
        None => String::new(),
    }
}

/// Ensure a sentence ends with terminal punctuation.
fn ensure_period(s: &str) -> String {
    let t = s.trim();
    if t.ends_with('.') || t.ends_with('!') || t.ends_with('?') {
        t.to_string()
    } else {
        format!("{t}.")
    }
}

// ── FACTS-FIRST FLOOR: deterministic facts parsed from the COMMAND ITSELF ────
//
// Live failure (fresh-20 review, card #15): a 328s writer-loop exhaustion shipped a labeled floor
// saying "the exact project folder could not be determined" while the command string LITERALLY began
// `cd /Users/alex/code/owlka-desktop-wt/windows-groundwork && …` and self-checkpointed with
// `SAVED=$(git rev-parse HEAD)`. The floor threw away deterministic facts the command itself carries.
// Rule: when the writer degrades to a floor, the floor composition MUST include every deterministic
// fact already computed — and the "could not be determined" phrase-class is BANNED when the fact is
// present in the command string.

/// Deterministic facts extracted from a raw command string alone — no
/// filesystem probe, no LLM. Everything here is read straight off the
/// command's own words, so it can never be wrong about what was TYPED.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct CommandFacts {
    /// The folder the command explicitly runs in: a leading `cd <path> &&` or a
    /// `git -C <path>`. Only a literal, shell-safe path is captured (no `$VAR`
    /// except `$HOME`, no globs/quotes/substitution) — never an invented target.
    pub run_in_dir: Option<String>,
    /// The command SAVES the current git state's id into a variable
    /// (`X=$(git rev-parse HEAD)`) and re-uses that variable later — the
    /// save-first-checkpoint safety pattern: work already committed can be
    /// recovered from the saved id.
    pub saves_checkpoint: bool,
    /// The command uses `--force-with-lease` — the safer force mode that refuses
    /// to overwrite if someone else pushed in the meantime.
    pub force_with_lease: bool,
    /// The command runs with `--dry-run` — it only shows what would happen.
    pub dry_run: bool,
    /// The command copies a file to/from another computer (`scp`/`rsync` with a `host:path` operand) — the
    /// network fact a floor must never omit (fresh-20 round-5 #2: the scp+ssh floor never said the command
    /// copies a file over the network).
    pub remote_copy: Option<RemoteCopyFact>,
    /// The command runs a command on another computer (`ssh <host> <command>`,
    /// remote-exec form — a bare interactive `ssh <host>` is not claimed).
    pub remote_exec_host: Option<String>,
}

/// A network file copy read straight off an `scp`/`rsync` command's own words.
/// Only literal, shell-safe pieces are captured — anything ambiguous is absent.
#[derive(Debug, Clone, PartialEq)]
pub struct RemoteCopyFact {
    /// The copied file's literal name (basename). Preferred from the source
    /// operand (a `$VAR/name.py` source still carries a literal basename);
    /// falls back to the remote destination path's basename. `None` when the
    /// name cannot be read literally or several files are copied.
    pub file_name: Option<String>,
    /// The other computer (the `host` of the `[user@]host:path` operand,
    /// `user@` stripped).
    pub host: String,
    /// The literal remote destination path (push direction only).
    pub dest_path: Option<String>,
    /// `true` = local → remote (push); `false` = remote → local (pull).
    pub to_remote: bool,
}

impl CommandFacts {
    /// True when no fact was recognised (the enrichment is then a no-op).
    pub fn is_empty(&self) -> bool {
        self.run_in_dir.is_none()
            && !self.saves_checkpoint
            && !self.force_with_lease
            && !self.dry_run
            && self.remote_copy.is_none()
            && self.remote_exec_host.is_none()
    }
}

/// True for a host on the user-side PRIVATE address space: the Tailscale CGNAT range 100.64.0.0/10
/// (100.64.x.x – 100.127.x.x) or an mDNS `*.local` name. Drives the "over your private network" clause
/// — claimed only when the host's own spelling guarantees it, never guessed.
pub fn is_private_host(host: &str) -> bool {
    if host.to_lowercase().ends_with(".local") {
        return true;
    }
    let octets: Vec<&str> = host.split('.').collect();
    if octets.len() == 4 && octets.iter().all(|o| o.parse::<u8>().is_ok()) {
        let a: u8 = octets[0].parse().unwrap_or(0);
        let b: u8 = octets[1].parse().unwrap_or(0);
        return a == 100 && (64..=127).contains(&b);
    }
    false
}

/// A command token that can be read honestly as a literal path: no shell
/// metacharacters, no variables (a `$HOME`/`${HOME}` prefix is allowed — it
/// resolves deterministically). Strips simple matching outer quotes first.
fn literal_path_token(tok: &str) -> Option<String> {
    let t = tok.trim();
    let t = t
        .strip_prefix('"')
        .and_then(|s| s.strip_suffix('"'))
        .or_else(|| t.strip_prefix('\'').and_then(|s| s.strip_suffix('\'')))
        .unwrap_or(t);
    if t.is_empty() || t.starts_with('-') {
        return None;
    }
    if t.contains(|c| matches!(c, '"' | '\'' | '`' | '*' | '?' | '[' | '(' | ')' | ';' | '&' | '|')) {
        return None;
    }
    let body = strip_home_prefix_local(t).unwrap_or(t);
    if body.contains('$') {
        return None;
    }
    Some(t.to_string())
}

/// Strip simple matching outer quotes from a token.
fn strip_outer_quotes(tok: &str) -> &str {
    let t = tok.trim();
    t.strip_prefix('"')
        .and_then(|s| s.strip_suffix('"'))
        .or_else(|| t.strip_prefix('\'').and_then(|s| s.strip_suffix('\'')))
        .unwrap_or(t)
}

/// `true` when `tok` is a leading `NAME=value` shell assignment (the common
/// compound lead, e.g. `SCRATCH=/tmp/x` before the real verb).
fn is_assignment_token(tok: &str) -> bool {
    match tok.split_once('=') {
        Some((name, _)) => {
            !name.is_empty()
                && name
                    .chars()
                    .enumerate()
                    .all(|(i, c)| c == '_' || c.is_ascii_alphabetic() || (i > 0 && c.is_ascii_digit()))
        }
        None => false,
    }
}

/// ssh/scp/rsync short flags that CONSUME the next token as their argument —
/// skipped together so an argument is never misread as an operand.
const REMOTE_ARG_FLAGS: &[&str] = &[
    "-i", "-o", "-P", "-p", "-F", "-J", "-l", "-c", "-S", "-e", "-b", "-m", "-w",
    "-D", "-L", "-R", "-W", "-O", "-E", "-Q",
];

/// Parse a `[user@]host:path` remote operand (scp/rsync form). Returns the
/// host (with `user@` stripped) plus the literal remote path when the path
/// half can be read honestly (no `$`, no metacharacters). `None` when the
/// token is not a remote operand or the host isn't a literal hostname/IP.
fn remote_operand(tok: &str) -> Option<(String, Option<String>)> {
    let t = strip_outer_quotes(tok);
    if t.is_empty() || t.starts_with('-') || t.starts_with('/') || t.contains("://") {
        return None;
    }
    let (head, path) = t.split_once(':')?;
    let host = head.rsplit_once('@').map(|(_, h)| h).unwrap_or(head);
    let host_ok = !host.is_empty()
        && host
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '.' || c == '-')
        && host.chars().any(|c| c.is_ascii_alphanumeric());
    if !host_ok {
        return None;
    }
    let path = path.strip_prefix(':').unwrap_or(path); // rsync host::module
    let path_ok = !path.is_empty()
        && !path.contains(['$', '"', '\'', '`', '*', '?', '[', '(', ')', ';', '&', '|']);
    Some((host.to_string(), path_ok.then(|| path.to_string())))
}

/// The literal basename a copy operand carries. A `$VAR/name.py` source still
/// carries a literal basename (`name.py`); a globbed / variable / metachar
/// basename is never claimed.
fn literal_basename(tok: &str) -> Option<String> {
    let t = strip_outer_quotes(tok);
    let base = t.rsplit('/').next()?;
    if base.is_empty()
        || base.starts_with('-')
        || base.contains(['$', '"', '\'', '`', '*', '?', '[', '(', ')', ';', '&', '|', ':'])
    {
        return None;
    }
    Some(base.to_string())
}

/// The operand tokens of a remote-tool segment: everything after the verb with
/// flags skipped (argument-taking short flags consume their following token).
fn remote_tool_operands<'a>(toks: &[&'a str], verb_idx: usize) -> Vec<&'a str> {
    let mut operands = Vec::new();
    let mut j = verb_idx + 1;
    while let Some(&t) = toks.get(j) {
        if t.starts_with('-') {
            if REMOTE_ARG_FLAGS.contains(&t) {
                j += 1; // the flag's argument
            }
            j += 1;
            continue;
        }
        operands.push(t);
        j += 1;
    }
    operands
}

/// Extract the [`CommandFacts`] a raw command string deterministically carries.
/// Pure + conservative: a fact is only claimed when it can be read literally off
/// the command's own words. Anything ambiguous is simply absent (never guessed).
pub fn deterministic_command_facts(command: &str) -> CommandFacts {
    let mut facts = CommandFacts::default();
    let cmd = command.trim();
    if cmd.is_empty() {
        return facts;
    }

    // `cd <path>` at the head of any `&&`/`;` segment (the common compound lead),
    // and `git -C <path>` anywhere.
    for segment in cmd.split("&&").flat_map(|s| s.split(';')) {
        let toks: Vec<&str> = segment.split_whitespace().collect();
        let mut i = 0;
        while let Some(&w) = toks.get(i) {
            if matches!(w, "sudo" | "command" | "env" | "nice" | "nohup" | "time") {
                i += 1;
                continue;
            }
            break;
        }
        if facts.run_in_dir.is_none() && toks.get(i).copied() == Some("cd") {
            if let Some(dir) = toks.get(i + 1).and_then(|t| literal_path_token(t)) {
                facts.run_in_dir = Some(dir);
            }
        }
    }
    if facts.run_in_dir.is_none() {
        let toks: Vec<&str> = cmd.split_whitespace().collect();
        for w in toks.windows(3) {
            if w[0] == "git" && w[1] == "-C" {
                if let Some(dir) = literal_path_token(w[2]) {
                    facts.run_in_dir = Some(dir);
                    break;
                }
            }
        }
    }

    // Save-first checkpoint: `NAME=$(git rev-parse HEAD)` with `$NAME` re-used
    // later in the same command.
    if let Some(pos) = cmd.find("=$(git rev-parse HEAD)") {
        let head = &cmd[..pos];
        let name: String = head
            .chars()
            .rev()
            .take_while(|c| c.is_ascii_alphanumeric() || *c == '_')
            .collect::<Vec<_>>()
            .into_iter()
            .rev()
            .collect();
        if !name.is_empty() {
            let after = &cmd[pos + "=$(git rev-parse HEAD)".len()..];
            let var = format!("${name}");
            let var_braced = format!("${{{name}}}");
            if after.contains(&var) || after.contains(&var_braced) {
                facts.saves_checkpoint = true;
            }
        }
    }

    facts.force_with_lease = cmd
        .split_whitespace()
        .any(|t| t == "--force-with-lease" || t.starts_with("--force-with-lease="));
    // Only the unambiguous long flag counts (`-n` means different things per tool).
    facts.dry_run = cmd.split_whitespace().any(|t| t == "--dry-run");

    // NETWORK facts (fresh-20 round-5 #2): `scp`/`rsync` copies a file to/from another computer, `ssh
    // <host> <command>` runs a command on one — facts the command's own words guarantee, which the floor
    // for a network command must never omit. Verb read at the head of a `&&`/`;` segment (leading
    // `NAME=value` assignments + wrappers skipped), so an `echo scp …` mention never counts. NOTE: `;`
    // inside a quoted ssh remote command splits the tail segments too — harmless, since only the segment
    // whose HEAD verb is scp/rsync/ssh is read, and that head precedes the quoted remote command.
    for segment in cmd.split("&&").flat_map(|s| s.split(';')) {
        let toks: Vec<&str> = segment.split_whitespace().collect();
        let mut i = 0;
        while let Some(&w) = toks.get(i) {
            if matches!(w, "sudo" | "command" | "env" | "nice" | "nohup" | "time")
                || is_assignment_token(w)
            {
                i += 1;
                continue;
            }
            break;
        }
        match toks.get(i).copied() {
            Some("scp" | "rsync") if facts.remote_copy.is_none() => {
                let operands = remote_tool_operands(&toks, i);
                if operands.len() < 2 {
                    continue;
                }
                let (dest, sources) = operands.split_last().expect("len >= 2");
                if let Some((host, dest_path)) = remote_operand(dest) {
                    // Push: local source(s) → remote destination. The file
                    // name is only claimed for a SINGLE source (never guessed
                    // for a multi-file copy), from the source's literal
                    // basename, else the remote destination path's basename.
                    let file_name = match sources {
                        [one] => literal_basename(one)
                            .or_else(|| dest_path.as_deref().and_then(literal_basename)),
                        _ => None,
                    };
                    facts.remote_copy = Some(RemoteCopyFact {
                        file_name,
                        host,
                        dest_path,
                        to_remote: true,
                    });
                } else if let Some((host, src_path)) =
                    sources.iter().find_map(|s| remote_operand(s))
                {
                    // Pull: remote source → local destination.
                    let file_name = match sources {
                        [_] => src_path.as_deref().and_then(literal_basename),
                        _ => None,
                    };
                    facts.remote_copy = Some(RemoteCopyFact {
                        file_name,
                        host,
                        dest_path: None,
                        to_remote: false,
                    });
                }
            }
            Some("ssh") if facts.remote_exec_host.is_none() => {
                let operands = remote_tool_operands(&toks, i);
                // Remote-EXEC form only: a destination followed by a command.
                // A bare interactive `ssh host` claims nothing.
                if operands.len() < 2 {
                    continue;
                }
                let dest = strip_outer_quotes(operands[0]);
                let host = dest.rsplit_once('@').map(|(_, h)| h).unwrap_or(dest);
                let host_ok = !host.is_empty()
                    && host
                        .chars()
                        .all(|c| c.is_ascii_alphanumeric() || c == '.' || c == '-')
                    && host.chars().any(|c| c.is_ascii_alphanumeric());
                if host_ok {
                    facts.remote_exec_host = Some(host.to_string());
                }
            }
            _ => {}
        }
    }
    facts
}

/// Render the [`CommandFacts`] as plain-English fact sentences for a floor card.
/// Each sentence states only what the command's own words guarantee.
pub fn command_fact_sentences(facts: &CommandFacts) -> Vec<String> {
    let mut out = Vec::new();
    if let Some(dir) = &facts.run_in_dir {
        // NO-NAMES + FACTS-FIRST reconciliation: the location is the deterministic fact and ALWAYS ships —
        // but presented AS a location ("the folder at /path") or explicitly AS a name ("a folder named X"),
        // never as a name the reader is assumed to know.
        let is_abs = dir.starts_with('/')
            || dir.starts_with('~')
            || dir.starts_with("$HOME")
            || dir.starts_with("${HOME}");
        out.push(if is_abs {
            format!("The command itself says where it runs: the folder at {dir}.")
        } else {
            format!(
                "The command itself says where it runs: a folder named \u{201c}{dir}\u{201d}."
            )
        });
    }
    if let Some(rc) = &facts.remote_copy {
        // The network fact (fresh-20 round-5 #2): what is copied, and to/from WHICH computer. A Tailscale
        // (100.64–127.x) or `.local` host is, by its own spelling, on the user's private network — said
        // plainly. The file is introduced AS a name ("a file named …", the floors' honest no-names
        // presentation); the remote path is a self-describing location.
        let net = if is_private_host(&rc.host) {
            " over your private network"
        } else {
            ""
        };
        let mut s = match (&rc.file_name, rc.to_remote) {
            (Some(name), true) => format!(
                "It copies a file named \u{201c}{name}\u{201d} to the computer at {}{net}",
                rc.host
            ),
            (None, true) => {
                format!("It copies files to the computer at {}{net}", rc.host)
            }
            (Some(name), false) => format!(
                "It copies a file named \u{201c}{name}\u{201d} from the computer at {}{net}",
                rc.host
            ),
            (None, false) => {
                format!("It copies files from the computer at {}{net}", rc.host)
            }
        };
        if let Some(p) = &rc.dest_path {
            s.push_str(&format!(", placing it at {p}"));
        }
        s.push('.');
        out.push(s);
    }
    if let Some(host) = &facts.remote_exec_host {
        // De-duplicated by construction: when the copy above already named the
        // same computer, the exec fact refers back instead of restating the
        // host + network clause.
        if facts.remote_copy.as_ref().map(|rc| rc.host.as_str()) == Some(host.as_str()) {
            out.push("It then runs a command on that same computer.".to_string());
        } else {
            let net = if is_private_host(host) {
                " over your private network"
            } else {
                ""
            };
            out.push(format!("It runs a command on the computer at {host}{net}."));
        }
    }
    if facts.saves_checkpoint {
        out.push(
            "Before changing anything it saves the id of the current version and re-uses \
             it later in the same command, so work that was already saved there can be \
             recovered from that id; only edits not yet saved would be unprotected."
                .to_string(),
        );
    }
    if facts.force_with_lease {
        out.push(
            "It uses the safer kind of force that stops and refuses if someone else \
             pushed changes in the meantime."
                .to_string(),
        );
    }
    if facts.dry_run {
        out.push(
            "It runs in try-out (dry-run) mode: it only shows what would happen and \
             changes nothing."
                .to_string(),
        );
    }
    out
}

// ── MARKDOWN-EMPHASIS SAFETY (the bold-"pycache" card) ────────
//
// The iOS card renderer parses card BODY text as INLINE MARKDOWN (`LinkifiedText.swift` →
// `AttributedString(markdown:, .inlineOnlyPreservingWhitespace)`), so a bare `__pycache__`
// interpolated into deterministic prose rendered as bold "pycache" — the underscores were eaten as
// emphasis markers. Card TITLES render as plain `Text` and were unaffected (why the card's headline
// showed the name correctly while its body mangled it). The cure: any token whose core would trigger
// markdown emphasis (`__x__`, `**x**`, edge `_`/`*`) is wrapped in a backtick code span — iOS renders
// it verbatim (code-styled), the desktop's plain-text renderer shows the backticks exactly as it
// already does for Sonnet-written names, and backslash escapes (which the desktop would print
// literally) are avoided. Applied to the DELIVERED deterministic bodies (the assessment-failed card,
// the decision menu floor); the Sonnet paths are covered by a prompt rule plus the deterministic
// `bare_emphasis_issue` reject in both writer loops.

/// True iff `core` (a token stripped of surrounding punctuation) would trigger
/// inline-markdown emphasis when rendered: a double-underscore/asterisk run, or
/// an edge `_`/`*` against a word. Intraword SINGLE underscores (`snake_case`)
/// are CommonMark-safe and stay untouched.
fn token_triggers_emphasis(core: &str) -> bool {
    if !core.chars().any(|c| c.is_alphanumeric()) {
        return false; // pure punctuation can't emphasise anything readable.
    }
    // UNDERSCORE emphasis only — the actual defect class (`__pycache__`,
    // `_private`, `__init__.py`). Asterisks are deliberately left alone:
    // `**bold**` is an INTENTIONAL, supported writer emphasis the phone
    // renders as bold, and a lone glob star (`*.pyc`) needs a closing
    // delimiter to emphasise anything, so it displays literally.
    core.contains("__") || core.starts_with('_') || core.ends_with('_')
}

/// Punctuation stripped from a token's edges before the emphasis check, so the
/// quoted/parenthesised forms ("\u{201c}__pycache__\u{201d}", `(__init__.py)`)
/// wrap only the NAME, keeping the quotes outside the code span.
fn is_edge_punct(c: char) -> bool {
    matches!(
        c,
        '"' | '\'' | '\u{201c}' | '\u{201d}' | '\u{2018}' | '\u{2019}' | '(' | ')' | '['
            | ']' | '{' | '}' | ',' | '.' | ';' | ':' | '!' | '?'
    )
}

/// Wrap every markdown-emphasis-triggering token of `text` in a backtick code
/// span so names like `__pycache__` render literally on the phone. Existing
/// backtick spans are left untouched (never double-wrapped); all spacing and
/// punctuation is preserved. Pure + deterministic.
pub fn backtick_wrap_markdown_tokens(text: &str) -> String {
    let mut out = String::new();
    for (i, seg) in text.split('`').enumerate() {
        if i > 0 {
            out.push('`');
        }
        if i % 2 == 1 {
            // Inside an existing code span — verbatim.
            out.push_str(seg);
            continue;
        }
        let mut first = true;
        for token in seg.split(' ') {
            if !first {
                out.push(' ');
            }
            first = false;
            let lead_len = token.chars().take_while(|c| is_edge_punct(*c)).count();
            let lead: String = token.chars().take(lead_len).collect();
            let rest: String = token.chars().skip(lead_len).collect();
            let trail_len = rest.chars().rev().take_while(|c| is_edge_punct(*c)).count();
            let core_len = rest.chars().count() - trail_len;
            let core: String = rest.chars().take(core_len).collect();
            let trail: String = rest.chars().skip(core_len).collect();
            if token_triggers_emphasis(&core) {
                out.push_str(&lead);
                out.push('`');
                out.push_str(&core);
                out.push('`');
                out.push_str(&trail);
            } else {
                out.push_str(token);
            }
        }
    }
    out
}

/// Deterministic writer-loop guard (both loops): a draft carrying a BARE emphasis-triggering name
/// outside a code span is rejected with a precise wrap-it hint — the phone renders body text as inline
/// markdown, so a bare `__pycache__` ships as bold "pycache" (the card defect). Names already in
/// backticks pass untouched.
pub fn bare_emphasis_issue(prose: &CardProse) -> Option<String> {
    let mut offenders: Vec<String> = Vec::new();
    // BODY fields only: the phone renders the TITLE as plain text (no markdown parse — why the card's
    // headline displayed correctly), so a bare __name__ there is fine and a backticked one would show its
    // ticks.
    for field in [&prose.work_context, &prose.why_gated, &prose.the_other_side] {
        for (i, seg) in field.split('`').enumerate() {
            if i % 2 == 1 {
                continue; // inside a code span — fine.
            }
            for token in seg.split_whitespace() {
                let core: String = token
                    .trim_start_matches(is_edge_punct)
                    .trim_end_matches(is_edge_punct)
                    .to_string();
                if token_triggers_emphasis(&core) && !offenders.contains(&core) {
                    offenders.push(core);
                }
            }
        }
    }
    if offenders.is_empty() {
        return None;
    }
    Some(format!(
        "the card body renders as markdown on the phone, so bare names with \
         underscores or asterisks display wrong (\"__pycache__\" shows as bold \
         \"pycache\"); wrap these in backticks so they render literally: {}",
        offenders.join(", ")
    ))
}

/// The uncertainty phrase-class that is BANNED from a floor card when the fact
/// it disclaims is present in the command string.
const UNCERTAINTY_PHRASES: &[&str] = &[
    "could not be determined",
    "couldn't be determined",
    "cannot be determined",
    "could not be confirmed",
    "couldn't be confirmed",
    "cannot be confirmed",
];

/// Strip from `facts` (the pre-judge stakes) any sentence that disclaims a
/// folder/directory target as undeterminable, WHEN the command itself names the
/// folder ([`CommandFacts::run_in_dir`]). "The exact project folder … could not
/// be determined" must never ship alongside a command that literally says
/// `cd <folder>`. Sentences about OTHER uncertainties are kept untouched.
fn strip_refuted_uncertainty(facts: &str, cmd_facts: &CommandFacts) -> String {
    if cmd_facts.run_in_dir.is_none() {
        return facts.to_string();
    }
    let kept: Vec<String> = facts
        .split_inclusive(['.', '!', '?'])
        .filter(|sent| {
            let low = sent.to_lowercase();
            let disclaims = UNCERTAINTY_PHRASES.iter().any(|p| low.contains(p));
            let about_folder = low.contains("folder") || low.contains("director")
                || low.contains("runs in");
            !(disclaims && about_folder)
        })
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .collect();
    kept.join(" ")
}

/// FACTS-FIRST enrichment for a floor card's stakes: parse the deterministic
/// [`CommandFacts`] out of the raw command, DROP any stakes sentence the command
/// itself refutes ([`strip_refuted_uncertainty`]), and APPEND the fact sentences
/// the command guarantees. A no-op (byte-identical stakes) when there is no
/// command or the command carries no recognisable fact. Pure + deterministic.
pub fn enrich_facts_with_command(facts: &str, command: Option<&str>) -> String {
    let Some(cmd) = command else {
        return facts.to_string();
    };
    let cmd_facts = deterministic_command_facts(cmd);
    if cmd_facts.is_empty() {
        return facts.to_string();
    }
    let base = strip_refuted_uncertainty(facts, &cmd_facts);
    let mut out = base.trim().to_string();
    for sent in command_fact_sentences(&cmd_facts) {
        // Skip a fact the (possibly pre-enriched) stakes already state.
        if out.contains(sent.as_str()) {
            continue;
        }
        if !out.is_empty() {
            out.push(' ');
        }
        out.push_str(&sent);
    }
    out
}

/// The computed facts for inclusion on a card, VERBATIM (whitespace-collapsed
/// only). Returns `None` only when the facts are genuinely EMPTY — the fallback
/// then states what is uncertain instead of showing nothing.
///
/// NO DISPLAY SCRUBBER. The former fact-stripping helper here ran the path/tier scrub AND refused any
/// fact that "looked raw" (contained `://`, `|`, `$`, `` ` ``), which DROPPED host facts and real
/// computed stakes from the customer's card, degrading it to "I don't have the finer detail". Both
/// limits are DELETED (pinned by the CLARITY-1 source-scan): whatever concrete facts the pre-judge
/// computed reach the card in full — maximum clarity and context.
fn facts_for_card(facts: &str) -> Option<String> {
    let f = crate::card_writer::collapse_ws(facts);
    if f.is_empty() {
        return None;
    }
    Some(f)
}

/// Words of `s` normalized for the adjacent-duplicate collapse: lowercased and
/// split on every non-alphanumeric character, so "download it —" and
/// "download it." compare equal (punctuation-blind by construction).
fn dedup_words(s: &str) -> Vec<String> {
    s.to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .map(str::to_string)
        .collect()
}

/// The floors' "Claude wants to <action>. <stakes>" opener with the PREFIX-DUPLICATE collapse
/// (fresh-20 round-4 #11; spec §label honesty: "the floor also never states one fact twice"). The
/// round-3 de-dup caught a stakes sentence RESTATING a probe fact (the not-found phrasing) but not a
/// stakes string that BEGINS with the resolved action verbatim — #11's floor shipped "Claude wants to
/// publish this project's package …, where others can download it. Publish this project's package …,
/// where others can download it — hard to fully take back once released." back-to-back. When either
/// side is a normalized word-level prefix of the other, the pair collapses into ONE sentence — the
/// longer one, which says everything the shorter said. Pure + deterministic.
fn action_opener_with_stakes(what_lc: &str, stakes: &str) -> String {
    action_opener_with_stakes_as("Claude wants to", what_lc, stakes)
}

/// [`action_opener_with_stakes`] with the OPENER stated by the caller.
///
/// The collapse rule is the valuable part and it is not specific to one verb.
/// The assessment-failed card opens "Claude asked to …" rather than "Claude
/// wants to …", and before this was parameterised it had NO collapse at all,
/// so a stakes string that begins by restating the action shipped the action
/// twice, back to back. Real, from `a real ask`:
///
/// Copying the rule would have given the product two of it. `opener` carries no
/// trailing space; it is joined with one.
fn action_opener_with_stakes_as(opener: &str, what_lc: &str, stakes: &str) -> String {
    action_opener_with_stakes_inner(opener, what_lc, stakes, true)
}

/// [`action_opener_with_stakes_as`] WITHOUT the rephrase collapse: the two
/// exact-word-prefix branches still fire (they are lossless - they either merge
/// the stakes in whole or drop a stakes string the action already contains
/// whole), but a merely REPHRASED restatement is left alone.
///
/// # Why the assessment-failed card wants the lossless half only
///
/// `rephrased_action_opener_as` keeps the clauses AFTER the first and discards
/// the first sentence, because on the floor card that sentence is a restatement
/// and the stakes are the card's only body, so a restatement adds nothing.
///
/// On THIS card that trade is wrong, and measurably so. The live row for
/// `diag-720-target` carries stakes reading *"In your home folder, this
/// permanently deletes the folder \"diag-720-target\" at
/// /Users/…/diag-720-target and everything inside it (9280 files)."* Against a
/// resolved action of *"Permanently delete the folder \"diag-720-target\""*
/// that clears the 80% content-word bar, so the rephrase collapse fires and
/// takes the PATH and the FILE COUNT out with the restatement.
///
/// A file count is scope, and this whole crate has a subsystem
/// ([`crate::figures`]) devoted to not misstating scope. The reader of this card
/// has already lost the polished write-up; the raw facts are all the detail they
/// get, and a little redundancy is a far smaller cost than a silently
/// unquantified delete. So the duplicate this was brought in to kill is killed
/// by the lossless branches, and nothing else is dropped.
fn action_opener_with_stakes_lossless(opener: &str, what_lc: &str, stakes: &str) -> String {
    action_opener_with_stakes_inner(opener, what_lc, stakes, false)
}

fn action_opener_with_stakes_inner(
    opener: &str,
    what_lc: &str,
    stakes: &str,
    collapse_rephrase: bool,
) -> String {
    let aw = dedup_words(what_lc);
    let sw = dedup_words(stakes);
    if !aw.is_empty() && !sw.is_empty() {
        if sw.len() >= aw.len() && sw[..aw.len()] == aw[..] {
            // The stakes restate the action then extend it ("<action> — hard to
            // fully take back once released"): ONE merged sentence keeps the
            // extension without saying the action twice.
            return format!(
                "{opener} {}",
                ensure_period(&decap_first(stakes.trim()))
            );
        }
        if sw.len() < aw.len() && aw[..sw.len()] == sw[..] {
            // The stakes are a strict prefix of the action clause — they add
            // nothing the action sentence doesn't already say.
            return format!("{opener} {what_lc}.");
        }
    }
    if collapse_rephrase {
        if let Some(collapsed) = rephrased_action_opener_as(opener, what_lc, stakes) {
            return collapsed;
        }
    }
    format!("{opener} {what_lc}. {}", ensure_period(stakes))
}

/// Function words too weak to distinguish a REPHRASED restatement of the action
/// from genuinely new content (the rephrase-tolerant collapse below compares
/// CONTENT words only).
const OPENER_STOPWORDS: &[&str] = &[
    "a", "an", "the", "this", "that", "these", "those", "it", "its", "is", "are",
    "was", "were", "be", "been", "being", "to", "of", "in", "on", "at", "for",
    "as", "by", "with", "from", "and", "or", "but", "you", "your", "yours", "i",
    "we", "they", "them", "he", "she", "will", "would", "can", "could", "do",
    "does", "did",
];

/// The normalized CONTENT words of `s` for the rephrase collapse: lowercased,
/// punctuation-split ([`dedup_words`]), function words dropped, and a light
/// plural/3rd-person stem (trailing `s` stripped from words of 4+ letters, so
/// "runs" matches "run" and "tasks" matches "task"). Returned as a set.
fn opener_content_words(s: &str) -> std::collections::BTreeSet<String> {
    dedup_words(s)
        .into_iter()
        .filter(|w| !OPENER_STOPWORDS.contains(&w.as_str()))
        .map(|w| {
            if w.len() >= 4 && w.ends_with('s') && !w.ends_with("ss") {
                w[..w.len() - 1].to_string()
            } else {
                w
            }
        })
        .collect()
}

/// REPHRASE-TOLERANT floor de-dup (fresh-20 round-5 #2). The prefix collapse above only fires when the
/// stakes restate the action VERBATIM; #2's floor shipped "Claude wants to run a step on your Mac for
/// this task. This runs a step on your Mac as part of the task you set" — the same fact twice in
/// different words, which the spec's label-honesty clause ("the floor never states one fact twice")
/// forbids just as much. When the stakes' LEADING clause (first sentence, up to a `;`) is a rephrase
/// of the action — ≥ 80% of the shorter side's normalized content words contained in the other, both
/// sides carrying ≥ 3 content words — that clause collapses into the opener; any surviving clause of
/// the first sentence attaches after a semicolon, and later sentences (e.g. the deterministic command
/// facts) ship untouched. `None` when nothing collapses. Pure + deterministic.
fn rephrased_action_opener_as(opener: &str, what_lc: &str, stakes: &str) -> Option<String> {
    let a_set = opener_content_words(what_lc);
    if a_set.len() < 3 {
        return None;
    }
    // First sentence of the stakes only — the echo shape puts the pre-judge
    // restatement first; enrichment appends fact sentences after it.
    let first_end = stakes
        .find(['.', '!', '?'])
        .map(|i| i + 1)
        .unwrap_or(stakes.len());
    let (first, rest) = stakes.split_at(first_end);
    let first_body = first.trim().trim_end_matches(['.', '!', '?']);
    let mut clauses = first_body.split(';').map(str::trim).filter(|c| !c.is_empty());
    let lead = clauses.next()?;
    let c_set = opener_content_words(lead);
    if c_set.len() < 3 {
        return None;
    }
    let (small, big) = if a_set.len() <= c_set.len() {
        (&a_set, &c_set)
    } else {
        (&c_set, &a_set)
    };
    let overlap = small.iter().filter(|w| big.contains(*w)).count();
    if overlap * 5 < small.len() * 4 {
        // < 80% of the shorter side's content words — genuinely new content.
        return None;
    }
    let remainder = clauses.collect::<Vec<_>>().join("; ");
    let mut out = if remainder.is_empty() {
        format!("{opener} {what_lc}.")
    } else {
        format!(
            "{opener} {what_lc}; {}",
            ensure_period(&decap_first(&remainder))
        )
    };
    let rest = rest.trim();
    if !rest.is_empty() {
        out.push(' ');
        out.push_str(rest);
    }
    Some(out)
}

/// The plain-English recommendation line for the substantive fallback. Grounded by
/// whether the computed facts say the action is reversible. Never jargon.
fn fallback_recommendation(facts: &str) -> String {
    let low = facts.to_lowercase();
    // Negation-aware: "cannot be undone" / "permanently" / "irreversible" MUST NOT
    // be read as reversible. (The bare token "undone" is deliberately NOT used as a
    // positive signal — it matches "cannot be undone".)
    let irreversible = low.contains("cannot be undone")
        || low.contains("can't be undone")
        || low.contains("cannot be recovered")
        || low.contains("permanently")
        || low.contains("irreversible")
        || low.contains("erase");
    let reversible = !irreversible
        && (low.contains("can be undone")
            || low.contains("reversible")
            || low.contains("only adds")
            || low.contains("reverting the merge")
            || low.contains("nothing on the server would be lost")
            || low.contains("existing server work is kept"));
    if reversible {
        // A verdict GROUNDED in the computed facts (they said reversible) — a
        // specific claim, not filler.
        "Safe to approve: the recorded facts say this can be undone if it turns out wrong."
            .to_string()
    } else {
        // CONTENT BAR rule 4: nothing specific to recommend → say NOTHING. The old generic reassurance ("If
        // this clearly matches what you asked Claude to do, you can approve it…") was the banned
        // canned-filler class — deleted, not reworded.
        String::new()
    }
}

/// The SUBSTANTIVE last-resort card (— replaces the retired "honest fallback" PUNT that the Card
/// content contract BANS). When the dynamic Sonnet writer + judge loop cannot produce a grandma-grade
/// card — the writer keeps failing the judge, OR the judge itself is unavailable — we NEVER punt ("I
/// couldn't write it, tap Discuss") and we NEVER withhold a card. Instead we ship a card that:
///   * NAMES THE CONCRETE ACTION (`action`, the pre-judge resolved plain-English
///     action — never a raw command; a blank/raw action falls to a tool-shaped
///     concrete phrase, NEVER the generic "take an action" placeholder),
///   * STATES THE KNOWN FACTS / STAKES in plain English (`facts`, the pre-judge
///     `concrete_stakes`, shipped VERBATIM — CLARITY-1, no display scrub; when
///     genuinely missing it says precisely what is uncertain instead of
///     pretending),
///   * gives a one-line RECOMMENDATION,
/// and carries the Discuss valve like every card. Deterministic + instant (no LLM).
/// This is the FLOOR the whole card system rests on, so it must itself be decidable.
/// Card content contract: the approval spec §"Card content contract".
pub fn substantive_fallback_prose(action: &str, tool_name: &str, facts: &str) -> CardProse {
    substantive_fallback_prose_with_command(action, tool_name, facts, None)
}

/// [`substantive_fallback_prose`] with the RAW COMMAND available so an empty / banned-generic resolved
/// action can be shaped into a CONCRETE headline from the command's own words (delete card shipped the
/// generic "Run a step on your Mac" because it was reached with a blank action). When the resolved
/// action is usable the command is ignored (the pre-judge label wins); only the last-resort headline
/// changes. Existing 3-arg callers are byte-for-byte unchanged (they pass `None`).
pub fn substantive_fallback_prose_with_command(
    action: &str,
    tool_name: &str,
    facts: &str,
    command: Option<&str>,
) -> CardProse {
    let action = action.trim();
    // FACTS-FIRST (fresh-20 card #15): a floor must carry every deterministic fact the command itself
    // guarantees — the run-in folder, a save-first checkpoint, --force-with-lease, --dry-run — and must
    // never ship a "could not be determined" the command string refutes.
    let facts = &enrich_facts_with_command(facts, command);
    // Never let a banned-generic or raw-tool-name action become the headline.
    let action_ok = !action.is_empty()
        && !is_raw_tool_name_title(action)
        && !BANNED_GENERIC_TITLES
            .iter()
            .any(|g| action.eq_ignore_ascii_case(g));
    let what = if action_ok {
        capitalize_first(action)
    } else {
        // No usable resolved action: try to shape a concrete action from the raw command (the delete class
        // the user hit) BEFORE falling to the generic tool-shaped phrase, so a known destructive command
        // never degrades to "Run a step on your Mac".
        command
            .and_then(command_shaped_action)
            .unwrap_or_else(|| tool_shaped_action(tool_name))
    };
    let headline = what.clone();
    let what_lc = decap_first(what.trim_end_matches('.'));

    // NON-REPETITIVE BY CONSTRUCTION (the morning force-push card): the "nothing runs / nothing changes"
    // beat lives in `why_gated` ONLY — the body must never restate it (the old tail put the identical
    // clause in two consecutive paragraphs, which the tightened `repeated_boilerplate` clause guard now
    // rejects). Each field says its one thing:
    //   * work_context — the action + the computed stakes + the one Discuss offer.
    //   * why_gated — the one pause + nothing-changes statement.
    //   * the_other_side — the distinct balanced recommendation.
    let work_context = if let Some(stakes) = facts_for_card(facts) {
        format!(
            "{} {} if you'd like me to walk through it first.",
            action_opener_with_stakes(&what_lc, &stakes),
            owlka_vocab::buttons::tap_the_explain_button_capitalised(),
        )
    } else {
        format!(
            "Claude wants to {}. I don't have the finer detail on exactly what this will change, \
             so {} to see the precise step before you decide.",
            what_lc,
            owlka_vocab::buttons::tap_the_explain_button(),
        )
    };

    let why_gated = "Nothing runs and nothing on your computer changes until you decide — Claude \
         paused here for your yes or no first."
        .to_string();
    let the_other_side = fallback_recommendation(facts);

    if card_context_is_shippable(&headline, &work_context) {
        CardProse {
            headline,
            work_context,
            why_gated,
            the_other_side,
        }
    } else {
        // Defensive: a non-shippable pair (e.g. a raw-tool action slipped through)
        // degrades to a CONCRETE, tool-shaped card — never a punt, never bare.
        let h = tool_shaped_action(tool_name);
        let h_lc = decap_first(h.trim_end_matches('.'));
        CardProse {
            headline: h.clone(),
            work_context: format!(
                "Claude wants to {h_lc}. {} to see the exact step before it runs.",
                owlka_vocab::buttons::tap_the_explain_button_capitalised(),
            ),
            why_gated,
            the_other_side,
        }
    }
}

/// The LABELLED FALLBACK floor. Ships ONLY when the writer could not finish within its budget (genuine
/// failure / timeout). Per the user's correction the card must NEVER pose as a complete analysis in
/// that case: it states PLAINLY that the deeper look did not complete, while STILL naming the concrete
/// action + the known stakes (never the banned punt, never bare).
///
/// NON-REPETITIVE BY CONSTRUCTION (the floor must not repeat itself). The previous version
/// inherited the substantive floor's body — so "Nothing runs and nothing on your Mac changes until you
/// decide" appeared in BOTH `work_context` and `why_gated`, "tap Discuss" appeared three or four
/// times, and `the_other_side` (the substantive recommendation) duplicated the separately- rendered
/// recommendation paragraph. This version builds each field DIRECTLY so every beat is said exactly
/// ONCE:
///   * `work_context` — the honest "couldn't finish" note + the ONE statement of
///     what is known (the action + the stakes we DO have). No "nothing runs" tail,
///     no "tap Discuss".
///   * `why_gated` — the ONE pause + nothing-changes statement. No Discuss, no
///     repeat of the "couldn't check" note.
///   * `the_other_side` — a DISTINCT balanced line. It deliberately does NOT
///     re-offer Discuss or restate the recommendation (the permission-card writer
///     renders `recommendation_for` separately, which owns the Discuss guidance),
///     so the shipped card never shows the same sentence twice.
/// Deterministic + instant. (The instant held-pending floor the writer upgrade
/// replaces uses the unlabelled [`substantive_fallback_prose`]; this labelled
/// variant is what reaches the customer only on the rare writer failure.)
pub fn analysis_incomplete_fallback_prose(action: &str, tool_name: &str, facts: &str) -> CardProse {
    analysis_incomplete_fallback_prose_with_command(action, tool_name, facts, None)
}

/// [`analysis_incomplete_fallback_prose`] with the RAW COMMAND available so a
/// blank resolved action is shaped into a concrete headline from the command's own
/// words (the delete-class belt — see [`substantive_fallback_prose_with_command`]).
/// Existing 3-arg callers are unchanged (they pass `None`).
pub fn analysis_incomplete_fallback_prose_with_command(
    action: &str,
    tool_name: &str,
    facts: &str,
    command: Option<&str>,
) -> CardProse {
    // Reuse the substantive floor ONLY for its correctly-derived headline (it
    // handles a blank/raw/banned action → command-shaped, then tool-shaped
    // fallback); the body is rebuilt below so it does not carry the repetitive
    // substantive tail.
    let headline =
        substantive_fallback_prose_with_command(action, tool_name, facts, command).headline;
    let what_lc = decap_first(headline.trim_end_matches('.'));
    // FACTS-FIRST (fresh-20 card #15): the LABELED floor is the card the customer actually reads on a
    // writer failure, so it too must carry every deterministic fact the command guarantees, with refuted
    // "could not be determined" phrasing stripped.
    let facts = &enrich_facts_with_command(facts, command);

    // ONE honest label + ONE statement of what is known. HONEST-LABEL rule (round-2 #3): when the
    // deterministic facts RESOLVED the material question (a completed target inspection — e.g. the delete
    // target proven absent on disk), pleading blind ("I wasn't able to finish looking into this one
    // closely enough to be sure") CONTRADICTS the completed inspection the same card states. In that case
    // the label says what WAS established; the incomplete-plea label is reserved for a floor whose facts
    // genuinely left the question open. PREFIX-DUPLICATE COLLAPSE (round-4 #11): a stakes string that
    // begins with the resolved action verbatim collapses into ONE sentence — the floor never states its
    // resolved action twice back-to-back.
    let known = match facts_for_card(facts) {
        Some(stakes) => action_opener_with_stakes(&what_lc, &stakes),
        None => format!(
            "Claude wants to {what_lc}, but I don't have the finer detail on exactly what it would \
             change."
        ),
    };
    let work_context = if crate::target_inspect::summary_establishes_target_state(facts) {
        format!("Here's what I could establish before time ran out: {known}")
    } else {
        format!(
            "I wasn't able to finish looking into this one closely enough to be sure, so here is \
             what I can tell you: {known}"
        )
    };

    // ONE pause + nothing-changes statement — no Discuss, no repeat of the note above. CLASS-SPECIFIC
    // (round-2 #3): the floor's why_gated carries the action-CLASS reason the gate actually paused for (a
    // rewind can discard unsaved edits; a delete can't be undone), not only the generic "paused for your
    // yes or no".
    let class = floor_action_class(action, command);
    let why_gated = match class {
        FloorActionClass::Rewind => {
            "Claude paused here for your yes or no because a rewind can discard edits that \
             weren't saved — nothing on your computer runs or changes until you decide."
                .to_string()
        }
        FloorActionClass::Delete => {
            "Claude paused here for your yes or no because a delete can't be undone — nothing on \
             your computer runs or changes until you decide."
                .to_string()
        }
        FloorActionClass::Other => {
            "Claude paused here for your yes or no first, and nothing on your computer runs or \
             changes until you decide."
                .to_string()
        }
    };

    // CARD-SPECIFIC closer or ABSENT (fresh-20 round-2). The former fixed line ("Because the closer look
    // did not finish, nothing has run yet — declining stops just this one step and you lose no work
    // either way") echoed the banned canned closer on every labeled floor; that fragment is now pinned in
    // BANNED_CANNED_CLOSERS. The closer states the concrete decline consequence the command's own class
    // guarantees, or nothing.
    let the_other_side = match class {
        FloorActionClass::Rewind => {
            "If you decline, the folder stays exactly as it is now.".to_string()
        }
        FloorActionClass::Delete => {
            "If you decline, nothing is deleted and everything stays where it is.".to_string()
        }
        FloorActionClass::Other => String::new(),
    };

    CardProse {
        headline,
        work_context,
        why_gated,
        the_other_side,
    }
}

/// The action CLASS a labeled floor speaks to (round-2 #3): drives the class-specific `why_gated`
/// reason and the concrete decline-consequence closer. Read deterministically off the resolved
/// action's own words and the raw command's leading verbs — conservative, never guessed (`Other` when
/// ambiguous, which keeps the generic pause line and an absent closer).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum FloorActionClass {
    /// A history rewind / hard reset — can discard edits that weren't saved.
    Rewind,
    /// A permanent delete — bypasses the Trash, can't be undone.
    Delete,
    /// Anything else — generic pause line, no invented closer.
    Other,
}

/// Classify the floor's action. The resolved action (pre-judge label) is
/// authoritative when it names the class; the raw command's verbs are the
/// fallback signal.
fn floor_action_class(action: &str, command: Option<&str>) -> FloorActionClass {
    let a = action.to_lowercase();
    if a.contains("rewind") {
        return FloorActionClass::Rewind;
    }
    if a.contains("delete") {
        return FloorActionClass::Delete;
    }
    let Some(cmd) = command else {
        return FloorActionClass::Other;
    };
    if cmd.contains("git reset --hard")
        || cmd.contains("git checkout --")
        || cmd.contains("git restore ")
        || cmd.contains("git clean ")
    {
        return FloorActionClass::Rewind;
    }
    // A delete verb leading any `&&`/`;` segment (mirrors the target-inspect
    // verb rule — an `echo rm -rf` mention is not a delete).
    for segment in cmd.split("&&").flat_map(|s| s.split(';')) {
        let mut toks = segment.split_whitespace();
        let mut verb = toks.next();
        while matches!(verb, Some("sudo" | "command" | "env" | "nice" | "nohup" | "time")) {
            verb = toks.next();
        }
        if matches!(verb, Some("rm" | "rmdir")) {
            return FloorActionClass::Delete;
        }
    }
    FloorActionClass::Other
}

// ── The chokepoint: ensure_grandma_prose (generate → judge → retry → floor) ──
//
// The user's value-prop-critical requirement: EVERY approval card the phone shows must carry rich
// plain-English prose. This is the single chokepoint that GUARANTEES it. It is a RESOLUTION route —
// it ENRICHES, it NEVER blocks / rejects a card (that would lock the user out of a decision). Worst
// case it ships the deterministic floor (which is itself rich + shippable) and LOGS the failure.
//
//   1. Take the BEST prose the caller already has (the deterministic floor or a
//      source-aware first attempt) — guaranteed non-empty + shippable.
//   2. JUDGE it with the Haiku card grader ("could grandma decide from this?").
//   3. On FAIL, RE-GENERATE (feeding the judge's reason as a hint) up to
//      `MAX_RETRIES` times, judging each fresh attempt.
//   4. If still failing after the budget, SHIP the caller's deterministic
//      FLOOR (never the grader-rejected draft — round-2 #16 shipped an
//      "Owlction" typo through the old ship-best-attempt path) AND append a
//      failure record to the append-only JSONL at the gate config dir. On a
//      grader-INFRA error (Unavailable) the current draft was never REJECTED,
//      so it ships fail-open + logs (unchanged).
//   Never silently bless a bad card; never block a card from shipping; never
//   ship a draft the grader rejected.

/// The grandma-prose triple a card carries: `work_context` (what's happening),
/// `why_gated` (why it paused), `the_other_side` (the balanced case). All three
/// are guaranteed non-empty + shippable on the way out of `ensure_grandma_prose`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CardProse {
    pub headline: String,
    pub work_context: String,
    pub why_gated: String,
    pub the_other_side: String,
}

// ── ITEM 6: ONE card-body composition site + judge-token denylist ─
//
// ROOT CAUSE. The card BODY (`the_other_side`) was
// hand-composed at THREE independent sites — the Gate-1 hook
// (`post_permission_card`), the background upgrade seam (`apply_upgraded_prose`),
// and `CardDeliveryService::fields_from_content` — each folding
// `"Recommendation: " + content.recommendation` verbatim. When a floor / native
// path left `recommendation` holding a RAW JUDGE TOKEN ("ok", "flagged", or the
// reviewer's verdict string), the body shipped "Recommendation: ok" — an internal
// field leaking to the customer. Three drifting composition sites is the same
// two-pipeline class that produced the bare-card family.
//
// THE FIX: this is now the SOLE body-composition LOGIC. All three sites call
// [`compose_card_body`]; none hand-fold. The fold happens ONLY when the
// recommendation is real prose — a leaky/bare-token recommendation is DROPPED
// (never folded), so "Recommendation: <judge token>" can never reach a body.
// [`body_contains_leaked_token`] is the belt-and-braces deliver-time invariant a
// test + the seams assert.

/// Raw internal / judge verdict tokens that must NEVER stand as a card's
/// recommendation or leak into the body. These are the reviewer/judge's own
/// one-word outcomes ("ok", "flagged", "approve", …), the pipeline's internal
/// labels ("w1 push"), and the field name itself ("recommendation"). Matched
/// case-insensitively as a WHOLE trimmed value (a bare token), NOT as a substring
/// of real prose — the legitimate word "ok" inside a full sentence ("this looks
/// ok to allow") is fine; a recommendation that IS just "ok" is the leak.
pub const JUDGE_TOKEN_DENYLIST: &[&str] = &[
    "ok",
    "okay",
    "flag",
    "flagged",
    "approve",
    "approved",
    "approval",
    "deny",
    "denied",
    "allow",
    "allowed",
    "block",
    "blocked",
    "card",
    "carded",
    "pass",
    "passed",
    "fail",
    "failed",
    "escalate",
    "escalated",
    "safe",
    "unsafe",
    "risky",
    "recommendation",
    "w1 push",
    "w1",
    "w2",
];

/// Strip an optional leading `recommendation:` label (case-insensitive) so a
/// value like "Recommendation: ok" is judged on its payload ("ok").
fn strip_recommendation_label(s: &str) -> &str {
    let t = s.trim();
    // Case-insensitive prefix strip without allocating for the common no-label case.
    let lower = t.to_ascii_lowercase();
    if let Some(rest) = lower.strip_prefix("recommendation:") {
        let cut = t.len() - rest.len();
        t[cut..].trim()
    } else {
        t
    }
}

/// True when `recommendation` is UNFIT to fold into a card body: empty, or (after
/// stripping an optional "Recommendation:" label) a bare judge token from
/// [`JUDGE_TOKEN_DENYLIST`]. A leaky recommendation is DROPPED by
/// [`compose_card_body`] — never folded — so a raw judge field can never reach the
/// customer. A real recommendation (a full plain-English sentence) is never a bare
/// token and is always kept. Pure + testable.
pub fn recommendation_is_leaky(recommendation: &str) -> bool {
    let payload = strip_recommendation_label(recommendation);
    if payload.trim().is_empty() {
        return true; // nothing (or only the label) to fold.
    }
    let norm = payload
        .trim()
        .trim_end_matches(&['.', '!', ',', ';', ':'][..])
        .trim()
        .to_ascii_lowercase();
    JUDGE_TOKEN_DENYLIST.iter().any(|t| norm == *t)
}

/// The SOLE card-body composition site (design §2.5, item 6). Fold the system's
/// recommendation into `the_other_side` as a labelled line — but ONLY when it is
/// real prose. A leaky / bare-token recommendation (see [`recommendation_is_leaky`])
/// is DROPPED entirely, so "Recommendation: <judge token>" can never ship. Returns
/// the composed body. Pure + testable; called by every fold site (hook, upgrade
/// seam, card-delivery) so there is exactly one place this logic lives.
pub fn compose_card_body(the_other_side: &str, recommendation: &str) -> String {
    let mut body = the_other_side.trim().to_string();
    if recommendation_is_leaky(recommendation) {
        return body; // drop the leaky recommendation; body stays prose-only.
    }
    let rec = strip_recommendation_label(recommendation).trim();
    if !body.is_empty() {
        body.push_str("\n\n");
    }
    body.push_str("Recommendation: ");
    body.push_str(rec);
    body
}

/// Belt-and-braces deliver-time invariant (item 6, H-NOLEAK): true if a FINAL
/// composed body carries a leaked judge token — a "Recommendation:" line whose
/// payload is a bare denylisted token. [`compose_card_body`] guarantees this is
/// always false; a test + the seams assert it so a future hand-fold that bypasses
/// the composer is caught. Pure + testable.
pub fn body_contains_leaked_token(body: &str) -> bool {
    // Scan each "Recommendation:" labelled line; a bare denylisted payload is a leak.
    let lower = body.to_ascii_lowercase();
    let mut from = 0usize;
    while let Some(rel) = lower[from..].find("recommendation:") {
        let start = from + rel + "recommendation:".len();
        // The payload runs to end-of-line.
        let line_end = lower[start..]
            .find('\n')
            .map(|n| start + n)
            .unwrap_or(lower.len());
        let payload = lower[start..line_end]
            .trim()
            .trim_end_matches(&['.', '!', ',', ';', ':'][..])
            .trim();
        if JUDGE_TOKEN_DENYLIST.iter().any(|t| payload == *t) {
            return true;
        }
        from = line_end;
    }
    false
}


/// RETIRED AS THE LOOP BOUND (round-8). The write→grade→regenerate loops are no longer capped at a fixed
/// attempt count — they keep regenerating, CONVERGENTLY (accumulated objections ride every retry
/// hint), until the grader passes the card or the WALL-CLOCK budget ([`card_loop_budget`], env-tunable
/// via [`CARD_LOOP_BUDGET_ENV`]) is spent. The floor is a RARE last resort (deadline exhausted / hard
/// writer failure / grader still unavailable after [`GRADER_INFRA_RETRIES`]) and every floored card is
/// logged as a PIPELINE DEFECT. This const is kept only for the failure-log audit shape and external
/// readers; nothing bounds on it any more.
pub const MAX_RETRIES: u32 = 2;

/// GRADER-INFRA RETRIES (round-8 fix A). On a PURE grader infrastructure failure
/// ([`GradeOutcome::Unavailable`] — timeout / spawn / transport, NO content verdict) the loop retries
/// the grade this many extra times (fresh spawn each) before applying its Unavailable fallback.
/// Fresh-20 r7 #4/#7 floored solely because one 35s grader spawn timed out; a real FAIL verdict is
/// never retried — fail-closed content semantics are unchanged.
pub const GRADER_INFRA_RETRIES: u32 = 2;

/// Grade with up to [`GRADER_INFRA_RETRIES`] extra attempts on a PURE
/// infra failure (`Unavailable`). Every infra failure is recorded in `verdicts`
/// (honesty: the timeout artifacts survive in the failure/dataset logs), and no
/// retry starts past `deadline` (`None` = unbounded, the non-dynamic loop's
/// pre-existing contract). Pass/Fail return immediately — a content verdict is
/// never re-rolled.
fn grade_with_infra_retries(
    grade: &mut impl FnMut(&str, &str) -> GradeOutcome,
    headline: &str,
    body: &str,
    attempts: u32,
    deadline: Option<Instant>,
    verdicts: &mut Vec<serde_json::Value>,
) -> GradeOutcome {
    let mut infra_tries: u32 = 0;
    loop {
        let outcome = grade(headline, body);
        match &outcome {
            GradeOutcome::Unavailable { reason } if infra_tries < GRADER_INFRA_RETRIES => {
                if let Some(d) = deadline {
                    if Instant::now() >= d {
                        return outcome; // budget spent — no fresh grader spawn.
                    }
                }
                infra_tries += 1;
                eprintln!(
                    "[grandma-prose] grader INFRA failure ({reason}) — retrying the grade \
                     (infra retry {infra_tries}/{GRADER_INFRA_RETRIES}, fresh spawn)."
                );
                verdicts.push(serde_json::json!({
                    "attempt": attempts, "verdict": "grader_infra_retry",
                    "infra_try": infra_tries, "reason": reason,
                }));
            }
            _ => return outcome,
        }
    }
}

/// THE ANTI-RUNAWAY BACKSTOP. NOT A QUALITY GATE, AND NOT UNREACHABLE.
///
/// This comment used to call the value "UNREACHABLE" on the reasoning that a round takes about two
/// minutes, so the wall clock would always run out first. That was never a property of the code — it
/// was a property of the model's latency on the day it was written. Rounds fell to 12-13 seconds and
/// the decision loop hit 25 attempts in 284 seconds, shipping the deterministic floor on every
/// card-quality regen run.
///
/// Neither loop relies on it any more. Both end after
/// [`CARD_SUBSTANTIVE_ROUNDS`] rejected drafts by asking the ranking round
/// which draft is best; this valve and the wall clock only matter if that
/// control is somehow bypassed, and when either trips it too ends INTO the
/// ranking round with the drafts in hand, never straight onto a floor.
pub const ATTEMPTS_SAFETY_VALVE: u32 = 25;

/// HOW THE WRITER LOOP ENDED (NO-FLOOR amendment). Filled by
/// [`ensure_grandma_prose_dynamic_with_dataset`] at every exit so the caller can distinguish a
/// grader-PASSED card from an exhaustion/failure return and, on failure, build the honest
/// ASSESSMENT-FAILED card with the REAL numbers ("I tried {attempts} times over {elapsed}…") instead
/// of ever shipping a floor.
#[derive(Debug, Clone, Default)]
pub struct WriterLoopReport {
    /// The finalize outcome token ("pass", "writer_hard_failure",
    /// "budget_exceeded", "fail_after_retries", …).
    pub outcome: String,
    /// Write attempts made (0 when the first draft never arrived).
    pub attempts: u32,
    /// Wall-clock the loop spent before finalising.
    pub elapsed: Duration,
    /// Substantive write→judge rounds spent (see [`CARD_SUBSTANTIVE_ROUNDS`]).
    /// A length-only retry does not count here — it is arithmetic, not content.
    pub substantive_rounds: u32,
    /// Length-only trim retries spent (see [`CARD_TRIM_ROUNDS`]).
    pub trim_rounds: u32,
    /// The ONE plain-English sentence, addressed to the reader, naming what is
    /// still not right about the card being shipped. Non-empty ONLY on a ranked
    /// ship — a clean PASS has nothing outstanding to declare, and inventing a
    /// caveat for it would train the reader to ignore the line on the cards
    /// where it means something.
    pub outstanding_objection: String,
}

impl WriterLoopReport {
    /// True iff the shipped prose is a grader-PASSED writer card.
    pub fn passed(&self) -> bool {
        self.outcome == "pass"
    }

    /// True iff the loop finalised with a draft the PERMISSION caller may ship as an actionable card: a
    /// grader-PASSED card ("pass") OR a grader-INFRA fail-open ship ("grader_unavailable_shipped"). In the
    /// latter the writer produced a NEVER-REJECTED draft but the judge could not run (timeout / spawn /
    /// CLI) even after the in-call infra retries, so the draft ships fail-open (quality-unverified) rather
    /// than being withheld — delivery is never held hostage to the grader. A content-FAIL exhaustion, a
    /// writer failure, or no draft is NOT shippable here; the caller then ships the honest
    /// ASSESSMENT-FAILED card.
    pub fn shippable_writer_card(&self) -> bool {
        matches!(
            self.outcome.as_str(),
            "pass"
                | "grader_unavailable_shipped"
                | RANKED_BEST_SHIPPED
                | RANKED_FALLBACK_SHIPPED
        )
    }

    /// True iff the shipped card is a REAL investigated card that the RANKING
    /// ROUND chose and judged good enough to act on, with a named outstanding
    /// objection — rather than a clean pass.
    ///
    /// # This must never be confusable with the assessment-failed card
    ///
    /// The two states say opposite things. `assessment_failed` means *no usable
    /// assessment exists* — the reader is handed a raw command and asked to
    /// recognise it. THIS state means *an assessment exists, three were written,
    /// and a quality judgement picked this one and said it is good enough to act
    /// on*. A reader who cannot tell them apart learns to treat both as noise,
    /// which is the exact failure the NO-FLOOR rule exists to prevent.
    ///
    /// The separation is STRUCTURAL, not a matter of wording discipline:
    /// [`Self::shippable_writer_card`] and [`CardContent::assessment_failed`]
    /// are mutually exclusive by construction in the permission writer (the
    /// assessment-failed card is built ONLY on the `!shippable_writer_card()`
    /// path), and `card_kind` is stamped from that flag, so the two cards cannot
    /// take the same code path or carry the same kind. On the face, this one
    /// carries the writer's real investigated card; the other carries "I
    /// couldn't assess this step".
    ///
    /// THE OUTSTANDING SENTENCE IS NOT ON THE FACE. It used to be appended to the shipped prose, after
    /// every guard and after the grader, and the customer read a paragraph nothing had checked. The
    /// distinction between the two states now rides on this flag and its `card_kind` stamp, which is where
    /// it always belonged. Pinned by `ranked_and_assessment_failed_are_never_the_same_card`.
    pub fn ranked(&self) -> bool {
        matches!(self.outcome.as_str(), RANKED_BEST_SHIPPED | RANKED_FALLBACK_SHIPPED)
    }
}

/// The ranking round chose this draft AND judged it good enough to act on.
pub const RANKED_BEST_SHIPPED: &str = "ranked_best_shipped";
/// The ranking round could not RUN, and the deterministic fallback shipped the
/// best retained draft. See [`ensure_grandma_prose_dynamic_with_dataset_report`].
pub const RANKED_FALLBACK_SHIPPED: &str = "ranked_fallback_shipped";
/// The ranking round ran and answered NO: none of the drafts is good enough to
/// act on. The honest ASSESSMENT-FAILED card ships. THIS IS A REAL ANSWER.
pub const RANKED_NONE_GOOD_ENOUGH: &str = "ranked_none_good_enough";

// ── THE TWO OUTSTANDING-OBJECTION SENTENCES, AND WHY THERE MUST BE TWO ──────
//
// ONE STRING CANNOT BE TRUE FOR BOTH USES (independent review). A single constant served both the
// ranker-could-not-run path and the ranker-said-yes-but-wrote-nothing path, and it ended:
//
//     "…but every safety check behind it finished, and nothing above is
//      guesswork."
//
// On the RANKER-UNAVAILABLE path that is FALSE, and falsely reassuring in the
// one direction that costs the reader nothing to accept. What actually happened
// there is: the wording check rejected the card three times, and the judgement
// that would have decided whether it was good enough NEVER RAN. So the sentence
// credited a check that did not happen — which the ranker's own brief lists as a
// mandatory NO. The code was shipping a sentence its own judge would be required
// to reject, in the card's own `why_gated` row, on the pipeline's most
// timeout-prone call (the ranking prompt carries three drafts at 1,600 chars).
//
// Neither replacement hedges. Each says what happened on its own path.

/// The sentence for [`RANKED_FALLBACK_SHIPPED`] — the ranker could not RUN.
///
/// IT IS NEITHER SHIPPED NOR RECORDED, and saying "recorded" here was wrong in a way worth spelling
/// out, because it was introduced by the very change that was correcting the same claim elsewhere. It
/// no longer goes on the card. It does not reach the audit trail either: the fallback branch pushes
/// only verdict/reason/of/grader_unverified, and `append_dataset_record` carries no `outstanding`
/// field. Nothing is lost by that — this is a compile-time constant, fully recoverable from the
/// outcome name alone — but it is recorded NOWHERE, and a doc claiming otherwise sends the next reader
/// looking for a row that does not exist. The BEST path is the one that logs its sentence; see
/// [`RANKED_BEST_OUTSTANDING_UNSTATED`].
///
/// States the one thing that is true and load-bearing: the final judgement did
/// not finish, so this is the best version written rather than one anything
/// signed off. It claims NO check that did not happen. It does not say "safe",
/// does not say "checked", and does not invite the reader to resolve anything.
pub const RANKED_UNAVAILABLE_OUTSTANDING: &str = "My last check on how clearly this is \
written didn't finish, so this is the best version I wrote rather than one I've signed \
off on.";

/// RECORDED on [`RANKED_BEST_SHIPPED`] when the ranker chose a draft and said it
/// was good enough to act on, but wrote no sentence of its own.
///
/// "Recorded", not "shipped": on THIS path the sentence goes to the audit trail as the verdict's
/// `outstanding` field and never onto the card. The claim is scoped to this constant deliberately — it
/// is NOT true of [`RANKED_UNAVAILABLE_OUTSTANDING`], whose branch logs no such field.
///
/// Both halves are things that DID happen and are known here: a judgement picked
/// this draft over the others and affirmed it was good enough to act on (that IS
/// the `Best` verdict), and the wording checks had raised points that were never
/// resolved (the draft is in this position only because it was rejected in every
/// round). What the superseded constant invented was "I ran out of time to
/// polish the wording" — the ranker said no such thing, and neither did anything
/// else.
pub const RANKED_BEST_OUTSTANDING_UNSTATED: &str = "This was judged the clearest of the \
versions I wrote and good enough to act on, but the wording checks had raised points I \
didn't get to fix.";

/// How many SUBSTANTIVE write→judge rounds the writer gets before the question
/// changes from "is this good?" to "which of these is best, and is it good
/// enough?".
///
/// >
///
/// THREE, not twenty-five. [`ATTEMPTS_SAFETY_VALVE`] was never a quality gate —
/// it was an anti-busy-loop backstop, and the WALL CLOCK was what actually ended
/// the loop. Measured over all 1,182 delivered cards in the live ask store, that
/// arrangement force-delivered 6.7% of cards at almost exactly 100 minutes (the
/// card server's net catching a writer that never finished) with a further 3.5%
/// beyond it: roughly ONE CARD IN TEN never completed. No deadline fixes that,
/// because the loop had no notion of "good enough" — it rewrote until it passed
/// or died.
///
/// **A separate length-only allowance was designed here and CANCELLED the same
/// day** by the owner's 400-word ruling: with no rejection below
/// [`CARD_WORD_HARD_CEILING`] there is no length-only rejection left for it to
/// absorb. Recorded so the idea is not reinvented — the fix for "a third of the
/// rounds are spent on arithmetic" was to STOP COUNTING, not to budget for
/// counting.
pub const CARD_SUBSTANTIVE_ROUNDS: u32 = 3;

/// Where discarded card drafts are kept — a FILENAME inside the gate's own
/// config dir, never a path under `$HOME`. See [`log_discarded_draft`].
const DISCARDED_DRAFTS_LOG: &str = "owlka_discarded_drafts.jsonl";

/// Stop growing the log rather than filling the disk. At ~1 KB a draft this
/// holds roughly 32,000 of them, which is months at the observed rate.
const DISCARDED_DRAFTS_MAX_BYTES: u64 = 32 * 1024 * 1024;

/// RECORD A DRAFT THE LOOP THREW AWAY, WITH THE REASON IT WENT.
///
/// WHY THIS EXISTS. The writer loop rejects roughly two thirds of the drafts it
/// produces — measured in production, 1,216 FAIL against 628 PASS — and until
/// now it kept only the REASON, in a stderr line. The draft itself was gone the
/// instant it was rejected.
///
/// That made one whole class of question unanswerable by anyone: *were the
/// discarded drafts actually bad?* A loop can be rejecting genuine rubbish, or
/// it can be throwing away perfectly good cards and costing the customer a
/// slower, weaker one — and from the outside those look identical. Diagnosing
/// it required drafts nobody had kept, so the investigation could not start.
///
/// It is deliberately a SEPARATE file from the trace log: the trace log is a
/// firehose and this is a corpus you want to read.
///
/// BEST-EFFORT BY CONSTRUCTION. Every failure path is swallowed — an unwritable
/// or oversized log must never affect what the customer is shown. This is
/// evidence collection, not part of the decision.
///
/// # IT WRITES INTO THE GATE'S CONFIG DIR, NOT `$HOME`
///
/// The first cut resolved `$HOME/.claude/owlka_discarded_drafts.jsonl` directly.
/// `$HOME` is set in every process, including a `cargo test` binary, so the
/// ~50 writer-loop tests that drive this loop with a STUB grader each recorded
/// their fixtures into the real file, beside production cards, indistinguishable
/// from them.
///
/// **That is not a hypothetical.** Two test runs wrote all 102 rows the file then held. 54 were
/// stamped `stage: "grader"`, and 18 of those carried a reason under 40 characters — `"vague"`, `"too
/// vague"`, `"still unclear"` — every one a hardcoded stub string from this crate's own tests. A later
/// session read that file as production evidence, concluded a third of live grader rejections were
/// contentless, and designed a re-ask mechanism for a defect that does not exist: the 426 real grader
/// FAILs in `owlka-investigator.jsonl` have a MINIMUM reason length of 65 characters. A corpus you
/// cannot trust is worse than no corpus, because it is acted on.
///
/// [`crate::gate_config_dir`] is the fix and it is structural rather than
/// remembered: it resolves only from a resolver the desktop registers or from
/// `OWLKA_GATE_CONFIG_DIR`, and NEITHER exists in a test binary. So the public
/// entry is silent under test by construction, and no future test has to
/// remember to isolate itself. The sibling logs in that directory
/// (`owlka-investigator.jsonl`) already lived there; this one was the outlier.
pub fn log_discarded_draft(stage: &str, reason: &str, attempt: u32, draft: &CardProse) {
    let Some(dir) = crate::gate_config_dir() else {
        return;
    };
    log_discarded_draft_in(&dir, stage, reason, attempt, draft);
}

/// The body of [`log_discarded_draft`], against an EXPLICIT directory.
///
/// The split is what makes the corpus trustworthy, and it is not a tidiness
/// refactor. Tests call THIS with a temp dir and touch no process-global state;
/// the public entry above resolves its directory from
/// [`crate::gate_config_dir`], which is unset in every test binary, so a test
/// that exercises the writer loop records nothing anywhere.
fn log_discarded_draft_in(
    dir: &std::path::Path,
    stage: &str,
    reason: &str,
    attempt: u32,
    draft: &CardProse,
) {
    let path = dir.join(DISCARDED_DRAFTS_LOG);
    if let Ok(meta) = std::fs::metadata(&path) {
        if meta.len() >= DISCARDED_DRAFTS_MAX_BYTES {
            return;
        }
    }
    let row = serde_json::json!({
        "ts": std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0),
        "stage": stage,
        "attempt": attempt,
        "reason": reason,
        "headline": draft.headline,
        "work_context": draft.work_context,
        "why_gated": draft.why_gated,
        "the_other_side": draft.the_other_side,
    });
    // THROUGH THE CHOKEPOINT, NOT AROUND IT (independent review).
    //
    // This function originally hand-rolled its own `OpenOptions` append. Every other gate-config JSONL
    // goes through [`append_failure_log`], which calls `owlka_vocab::live_append_blocked` — the fence
    // built incident where 1,095 of the 1,111 rows in the live resume-trace log turned out to be test
    // rows. Writing directly is exactly why that fence never caught this bug, and "the resolution is
    // fixed now so the fence is redundant" is the argument that produces the next single point of
    // failure. Defence in depth: the resolution keeps a test out, and the fence catches a caller that
    // finds a live path anyway.
    append_failure_log(&path, &row);
}

// ── THE SURGICAL TRIM HINTS ARE RETIRED (owner ruling) ──────
//
// `PURE_OVERAGE_TRIM_HINT` and `SLOTTED_OVERAGE_TRIM_HINT` said "this draft was
// rejected ONLY for length — cut to at most 198 words; change nothing else".
// They were the right instruction for a card that was EIGHT WORDS OVER, which
// is what the 200-word door produced. They are the WRONG instruction for the
// only length rejection that still exists: a card past
// [`CARD_WORD_HARD_CEILING`], which is not a card needing a tighten — it is a
// card that has lost the plot, and telling it to "change nothing else" while
// halving its length is incoherent.
//
// So they are deleted rather than re-pointed, along with `pure_overage_trim_hint`
// (the shape selector) and the whole `pure_overage_reject` special case in the
// writer loop. A runaway now takes the ordinary convergent hint like any other
// defect, and the shape-awareness those hints existed to provide lives on inside
// [`word_budget_issue`] itself, which is where it always belonged.
//
// The measured effect of the ruling, so the deletion is not mistaken for a loss:
// about 18% of all rejections were length-only, and those cards now SHIP (209 of
// 1,133 on a frozen snapshot; see CARD_WORD_BUDGET for why an earlier 31.2% was a
// log-parsing artefact). There is
// no longer a common case for a trim hint to serve.

/// Build the CONVERGENT regenerate hint (round-8, owner order: retries must converge on the benchmark,
/// never re-roll). The NEWEST objection(s) lead as the thing to fix NOW; every EARLIER objection rides
/// along as a must-STAY-fixed list, so fixing one violation can never reintroduce a previous one (the
/// round-7 whack-a-mole: 'reset' → fixed, then 'commit' appears, then 'force-push' — each retry losing
/// the previous fix). Duplicates are dropped. Pure + unit-testable.
pub fn convergent_hint(latest: &str, prior: &[String]) -> String {
    let mut earlier: Vec<&str> = Vec::new();
    for p in prior {
        let p = p.trim();
        if !p.is_empty() && p != latest.trim() && !earlier.contains(&p) {
            earlier.push(p);
        }
    }
    if earlier.is_empty() {
        latest.trim().to_string()
    } else {
        format!(
            "{} — AND every earlier objection must STAY fixed in this same draft; do \
             not reintroduce any of these: {}",
            latest.trim(),
            earlier.join(" | ")
        )
    }
}

/// The wall-clock budget for the WHOLE write→grade→regenerate loop on the background deferred-push
/// seam — **90 MINUTES** (owner ruling). This is the ONLY bound on the loop: there is no fixed attempt
/// cap. Each individual attempt is separately SIGKILL-bounded to 30 minutes
/// ([`crate::card_writer::WRITER_TIMEOUT`]); within this 90-minute budget the loop regenerates an
/// EFFECTIVELY UNLIMITED number of times, exiting only on a grader PASS or when this budget is spent.
/// The card is WITHHELD until the writer finishes and the phone push is DEFERRED; high load for
/// minutes must NEVER surface a degraded card — the loop keeps retrying through the storm. Only when
/// this budget is genuinely spent (the [`ATTEMPTS_SAFETY_VALVE`] is an unreachable anti-infinite-loop
/// fail-safe, never the give-up trigger at real latency) does the loop give up, and the permission
/// path then ships the honest ASSESSMENT-FAILED card (raw command shown verbatim, Discuss-only) — a
/// floor card is never delivered. The long wait is safe: the ask row persists until answered
/// (NEVER-TIME-OUT contract), the gate hook is stateless deny-then-card, and no surface serves the
/// held row meanwhile.
pub const CARD_LOOP_BUDGET: Duration = Duration::from_secs(5400);

/// Env override for [`CARD_LOOP_BUDGET`]: `OWLKA_CARD_LOOP_BUDGET_SECS` sets the
/// wait-for-a-good-card wall-clock budget (seconds). Floored at 1s only (reject a
/// zero/garbage value) — an operator or harness that sets a small budget GETS the
/// small budget. (The former `>= WRITER_TIMEOUT` clamp predates the NO-FLOOR
/// 900s-flat per-attempt budget; after that raise it silently converted every
/// smaller override into 15 minutes and made the card-acceptance harness's
/// failure-path scenarios unrunnable.) Unset / unparseable → the compiled
/// [`CARD_LOOP_BUDGET`] (90 min), which is what production runs.
pub const CARD_LOOP_BUDGET_ENV: &str = "OWLKA_CARD_LOOP_BUDGET_SECS";

/// THE DELIVERY DEADLINE — how long the owner may be left with NOTHING while the loop tries to satisfy
/// its own grader. **15 minutes** (his number).
///
/// # Why this exists, and what it does NOT reverse
///
/// [`CARD_LOOP_BUDGET`] answers "how long may the loop keep trying?" and the owner's ruling behind it
/// was that there is **no fixed attempt cap** — a card must never be shipped bad merely because a
/// counter ran out. That ruling is untouched: within this window the loop still regenerates an
/// unlimited number of times.
///
/// This constant answers a different question after one card took twenty-five
/// minutes: "how long may he be left with nothing?" Measured on that card, the loop was
/// not stuck — it ran nine write→grade rounds and eventually passed — but he had no way to know that,
/// and under the 90-minute budget the same shape could have kept him waiting an hour and a half. A
/// card that cannot satisfy its own grader must ESCALATE, saying so, within a bounded time; it must
/// not silently spin.
///
/// On expiry the loop stops and the permission path ships the honest
/// ASSESSMENT-FAILED card (the raw action, the real attempt count and elapsed
/// time, Discuss-only). Nothing grader-rejected ever ships — that invariant is
/// unchanged and is exactly why the escalation has to be an honest card rather
/// than a best-effort one.
///
/// **The number is the OWNER'S, not a CTO decision.** A first cut of this change proposed 5 minutes
/// and recorded it as awaiting his ruling; he ruled the same day — — so 15 minutes is his figure and
/// this paragraph is the record. His 90-minute affirmation stands as the OUTER WALL: the regeneration
/// budget is unchanged and there is still no attempt cap. This is the working bound inside it.
/// `OWLKA_CARD_DELIVERY_DEADLINE_SECS` changes it without a build.
///
/// # ITS JOB CHANGED (bounded rounds) — IT IS NOW A BACKSTOP
///
/// **The clock no longer ends the loop. [`CARD_SUBSTANTIVE_ROUNDS`] does.**
/// Three write→judge rounds, then the question changes to the ranking round.
/// The deadline survives for one job only: catching a pathology — a hung spawn,
/// a machine under a load storm — and even then it ends the loop INTO THE
/// RANKING ROUND with the retained drafts in hand, never into a blank card.
///
/// So the honest answer to "what should the deadline be now" is: **35 minutes,
/// and it should almost never be reached.** At the measured live pace of about
/// two minutes per write→grade round, three rounds plus the ranking pass is
/// roughly EIGHT minutes. A card that takes 35 is a card something went wrong
/// for, and the deadline is there to make sure that card still arrives.
///
/// **The 99-101 minute spike this closes.** Measured over all 1,182 delivered
/// cards in the live ask store: 6.7% were delivered at almost exactly 100
/// minutes — the card server's force-delivery net catching a writer that had
/// never finished — with a further 3.5% later still. Roughly ONE CARD IN TEN
/// never completed. Nothing in that band is reachable any more: the loop ends
/// after four bounded passes, and the deadline is a floor under that, not the
/// thing being waited on.
///
/// # RAISED 15 → 35 MINUTES BY THE OWNER
///
/// >
///
/// *(SUPERSEDED, kept as history so it is not re-litigated: the ruling was, which set this constant to
/// 900s. He revised it himself after the first full day of data. Do not restore 900 on the strength of
/// the old quote.)*
///
/// **Why the old number failed.** He set 15 after waiting twenty-five minutes for ONE card, against an
/// implicit belief that 15 minutes sat outside the normal range. It does not. Measured from
/// `~/.claude/asks-rust.sqlite3`, the cards that SUCCEEDED took 1.9, 3.2, 3.7, 4.0, 5.0, 7.3, 9.2,
/// 9.2, 10.1, 11.7, 15.7, 17.5 and 32.8 minutes. **The 15-minute line fell inside the working
/// distribution, not past its tail** — it truncated ordinary work rather than bounding a pathology.
/// Eleven of that day's twenty-eight cards (39%) came back blank and he approved five of them without
/// being told what he was approving. The day before, under the 90-minute budget, the rate was 1 in 27.
///
/// **Why 35 and not 20.** 20 minutes would still cut the top three of those
/// thirteen — nearly a quarter of the successful cards, including the 32.8 that
/// eventually produced a good card. Given the ruling above, the number is chosen
/// to STOP TRUNCATING GOOD CARDS rather than to be the smallest improvement on
/// 15: 35 minutes covers 13 of 13 (100%) with ~7% headroom over the slowest
/// observed success.
///
/// **What 35 must stay below, and does:**
/// * [`ATTEMPTS_SAFETY_VALVE`] (25 attempts ≈ 50 min at the ~2 min per round measured when this was
///   written). That arithmetic stopped holding when rounds fell to ~12s and 25 attempts took under
///   five minutes; neither loop depends on it now, because both end after [`CARD_SUBSTANTIVE_ROUNDS`]
///   by ranking. See the valve's own doc.
/// * The card server's force-delivery net at 6000s (100 min), so the deadline
///   still governs delivery and the net stays a net.
/// * [`CARD_LOOP_BUDGET`] (90 min), untouched, still the outer wall —
///   [`card_wait_budget`] is still the SOONER of the two.
///
/// **The worst case he now accepts, stated plainly:** up to 35 minutes before a
/// card appears. He is not left guessing for all of it — the gate hook tells the
/// waiting agent at 15 minutes (`WRITER_HOLD_OVERDUE_SECS`) that the approval is
/// taking unusually long and to say so rather than keep retrying.
///
/// **What makes a 35-minute wait acceptable at all** is that the loop no longer
/// throws its work away when it ends. Every draft is retained and ranked
/// ([`finish_by_ranking`]), and the reviewer's completed findings ride the card
/// even when no draft is good enough ([`assessment_failed_prose_with_findings`]).
/// The deadline governs how long he waits for a GOOD card, never how long he
/// waits for a BLANK one.
///
/// `OWLKA_CARD_DELIVERY_DEADLINE_SECS` changes it with no build, and the
/// per-attempt writer budget re-derives from it automatically
/// (`card_writer::writer_attempt_timeout`) — that relationship is what stops a
/// hung attempt going unnoticed and must not be replaced by an independent
/// number.
pub const CARD_DELIVERY_DEADLINE: Duration = Duration::from_secs(2100);

/// Env override for [`CARD_DELIVERY_DEADLINE`] (seconds, floored at 1s).
pub const CARD_DELIVERY_DEADLINE_ENV: &str = "OWLKA_CARD_DELIVERY_DEADLINE_SECS";

/// The effective deadline a writer loop runs to: the SOONER of the delivery
/// deadline and the regeneration budget.
///
/// Taking the minimum is what keeps every existing budget test honest — a
/// harness that sets a 0s or 30s budget still gets exactly that, because the
/// delivery deadline can only ever make the wait SHORTER, never longer.
pub fn card_wait_budget() -> Duration {
    card_loop_budget().min(card_delivery_deadline())
}

/// [`CARD_DELIVERY_DEADLINE`] with its env override applied.
pub fn card_delivery_deadline() -> Duration {
    if let Some(secs) = std::env::var(CARD_DELIVERY_DEADLINE_ENV)
        .ok()
        .and_then(|v| v.trim().parse::<u64>().ok())
    {
        return Duration::from_secs(secs.max(1));
    }
    CARD_DELIVERY_DEADLINE
}

/// The effective loop budget. Precedence: the TEST-ONLY thread-local override
/// ([`test_budget::set`], `Duration::ZERO` = already spent — drives the
/// budget-exceeded path with no real sleep) → the `OWLKA_CARD_LOOP_BUDGET_SECS`
/// env override (floored at 1s) → the compiled [`CARD_LOOP_BUDGET`].
/// The override is per-thread and the loop runs synchronously on the caller's
/// thread, so it can never leak into another parallel test or into production.
///
/// PUBLIC so the decision-card path (a separate crate) computes its wait-out-the-storm
/// deadline from the SAME budget the permission path uses (FIX F parity).
pub fn card_loop_budget() -> Duration {
    if let Some(secs) = std::env::var(CARD_LOOP_BUDGET_ENV)
        .ok()
        .and_then(|v| v.trim().parse::<u64>().ok())
    {
        return budget_from_override_secs(secs);
    }
    CARD_LOOP_BUDGET
}

/// The override math, pure for testability: floor at 1s ONLY (reject a
/// zero/garbage value) — an operator or harness that sets a small budget GETS the
/// small budget. The former clamp (`.max(WRITER_TIMEOUT)`) was written when
/// WRITER_TIMEOUT was 45s; after the NO-FLOOR amendment raised it to 900s flat,
/// the clamp silently turned EVERY smaller override into 15 minutes — which made
/// the card-acceptance harness's failure-path scenarios (writer deliberately
/// dead, loop must exhaust) wait a full 15 min per card. Production (env unset)
/// never reaches this: [`CARD_LOOP_BUDGET`] (90 min) applies.
fn budget_from_override_secs(secs: u64) -> Duration {
    Duration::from_secs(secs.max(1))
}

/// The bounded exponential backoff between wait-for-a-good-card retries after a
/// TRANSIENT writer failure: 2s, 4s, 8s, 16s, then capped at 20s for every further
/// retry (doubling from 2s, ceiling 20s). Bounded (never grows past 20s) and
/// MONOTONE non-decreasing, so a storm is retried without hammering while the total
/// stays inside [`card_loop_budget`]. `idx` is the zero-based retry number.
const CARD_BACKOFF_CAP: Duration = Duration::from_secs(20);
fn card_backoff_at(idx: u32) -> Duration {
    // 2 * 2^idx seconds, saturating, capped at CARD_BACKOFF_CAP.
    let secs = 2u64.saturating_mul(1u64.checked_shl(idx).unwrap_or(u64::MAX));
    Duration::from_secs(secs).min(CARD_BACKOFF_CAP)
}



/// Filename of the append-only failure log written to the gate config dir.
pub const FAILURE_LOG_FILE: &str = "grandma-card-failures.jsonl";

/// Filename of the append-only, LOCAL, redacted training-dataset log. Every
/// FINALISED card (the prose actually shipped) appends one record: the card
/// prose + the bounded conversation context + the judge verdict + the action.
/// Local only, secret-scrubbed, never sent anywhere — it seeds a future card-
/// quality training set. Lives beside the failure log in the gate config dir.
pub const DATASET_LOG_FILE: &str = "grandma-card-dataset.jsonl";

// The card-VOTE feedback log (written by the former `card.vote` RPC) is REMOVED (owner instruction).
// It was the collection point of the "Help improve cards" feature — a training JSONL of votes plus
// free-text card/session context destined for Owlka, which breaks the E2EE promise. The desktop
// deletes any previously collected file at startup (`improve_cards_purge` in the app crate). Do not
// re-add a feedback writer here: `e2ee_guard::improve_cards_pathway_is_gone` fails the build on the
// symbol names.

/// Resolve the path of the dataset log (same dir-resolution as the failure log).
///
/// GC-13 POLLUTION FENCE: resolves ONLY via [`crate::gate_config_dir`] (the desktop-registered
/// resolver, or an explicit `$OWLKA_GATE_CONFIG_DIR`). The former `$CLAUDE_CONFIG_DIR` / `~/.claude`
/// fallbacks are REMOVED: `cargo test` inherits the developer session's env, so those fallbacks let
/// test fixtures append to the LIVE logs (the observed pollution — ~82% of the live gate1-config
/// dataset copy was fixture rows, poisoning every card-quality metric). Both production writers
/// register the resolver at startup (`src/lib.rs::run` and the Gate-1 hook's `main`, via
/// `claude_proxy::install_card_prose_config_resolver`), so production behaviour is unchanged; an
/// unregistered caller now writes NOWHERE (best-effort logging, silently skipped). Pinned by the
/// integration test `tests/log_fallback_fence.rs` (own process — resolver provably unregistered).
pub fn dataset_log_path() -> Option<PathBuf> {
    Some(crate::gate_config_dir()?.join(DATASET_LOG_FILE))
}

/// Append ONE redacted training record for a finalised card. `verdict` is the
/// final judge outcome label ("pass" / "fail_after_retries" / "grader_unavailable"
/// / "writer_no_draft" / "regenerate_empty"). `context_brief` is the bounded,
/// ALREADY-SCRUBBED conversation context that fed the writer (empty when none).
/// The card prose is run through the secret-VALUE redactor (`scrub_context`)
/// here — a LOG-surface protection (paths/names/targets pass through; only key
/// material redacts). Best-effort + failure-swallowing — NEVER blocks a card.
/// Path-injectable so tests assert without touching the real config dir.
pub fn append_dataset_record(
    log_path: Option<&PathBuf>,
    action: &str,
    tool_name: &str,
    options: &[String],
    prose: &CardProse,
    verdict: &str,
    context_brief: &str,
) {
    let path = match log_path {
        Some(p) => p.clone(),
        None => match dataset_log_path() {
            Some(p) => p,
            None => return, // nowhere to write — best-effort, swallow.
        },
    };
    // LOG-surface secret-VALUE redaction (kept scope guard: values-in-logs redaction stays; only DISPLAY
    // stripping was deleted).
    let scrub = |s: &str| owlka_context_brief::scrub_context(s);
    let record = serde_json::json!({
        "ts": owlka_vocab::now_iso(),
        "verdict": verdict,
        "action": scrub(action),
        "tool_name": tool_name,
        "options": options,
        "context_brief": context_brief, // already scrubbed by the extractor
        "prose": {
            "headline": scrub(&prose.headline),
            "work_context": scrub(&prose.work_context),
            "why_gated": scrub(&prose.why_gated),
            "the_other_side": scrub(&prose.the_other_side),
        },
    });
    append_failure_log(&path, &record); // same atomic per-line append helper
}

/// Resolve the path of the append-only failure log. Resolves ONLY via the
/// registered gate config-dir resolver (`terminal::gate_config_dir`) or an
/// explicit `$OWLKA_GATE_CONFIG_DIR`; returns None otherwise and the log is
/// silently skipped — logging is best-effort and must never block.
/// GC-13 POLLUTION FENCE: registered-resolver-only — see [`dataset_log_path`].
pub fn failure_log_path() -> Option<PathBuf> {
    Some(crate::gate_config_dir()?.join(FAILURE_LOG_FILE))
}

/// File name of the SHIPPED-NATIVE-CARD log (P1 Pipeline-B observability): one JSON line per DISTINCT
/// native-fallback card the desktop projects to the phone. Pipeline A cards persist in
/// `asks-rust.sqlite3` and are auditable after the fact; Pipeline B records are EPHEMERAL (rebuilt on
/// every ~3s poll, never stored), so no grader could see what the customer was actually shown — the
/// exact blind spot behind the two-pipelines root cause.
/// The scheduled card-quality grader reads BOTH sources.
pub const SHIPPED_NATIVE_LOG_FILE: &str = "shipped-native-cards.jsonl";

/// Resolver-fenced path of the shipped-native-card log. Same GC-13 POLLUTION
/// FENCE as the dataset/failure logs: the registered gate config resolver
/// or an explicit `$OWLKA_GATE_CONFIG_DIR`, NEVER a `~/.claude` /
/// `$CLAUDE_CONFIG_DIR` fallback — so `cargo test` fixtures can never append
/// to the live log and poison the grader's metrics.
pub fn shipped_native_log_path() -> Option<PathBuf> {
    Some(crate::gate_config_dir()?.join(SHIPPED_NATIVE_LOG_FILE))
}

/// Append a failure record to the JSONL log. Atomic per-line (open-append-write
/// of one `\n`-terminated line; POSIX guarantees a single small write under the
/// pipe buffer is not interleaved) and FAILURE-SWALLOWING — any error (missing
/// dir, unwritable, serialise failure) is silently ignored so logging can NEVER
/// block or fail a card shipping. Public + path-injectable so tests can assert
/// on the written line without touching the real config dir.
pub fn append_failure_log(path: &PathBuf, record: &serde_json::Value) {
    // TEST FENCE. This is THE shared append helper for every gate-config-derived JSONL, and it was
    // unguarded: 1,095 of the 1,111 rows in the live `owlka-gate-resume-trace.jsonl` were test rows,
    // leaving 16 real ones. The test-pollution fix landed in the crate that REPORTED the problem, not in
    // either file it NAMED. Guarding the chokepoint fixes every caller at once; a temp path (how tests
    // assert on content) still writes. See `owlka_vocab::live_append_blocked`.
    if owlka_vocab::live_append_blocked(path) {
        return;
    }
    // Best-effort dir creation (the gate config dir normally already exists).
    if let Some(parent) = path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let mut line = match serde_json::to_string(record) {
        Ok(s) => s,
        Err(_) => return,
    };
    line.push('\n');
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(path) {
        let _ = f.write_all(line.as_bytes());
    }
}

/// The single chokepoint. Given a STARTING `CardProse` (already non-empty +
/// shippable — the caller passes the deterministic floor or a first attempt), a
/// caller-supplied deterministic `floor` (the facts-first fallback, guaranteed
/// shippable and never grader-rejected by construction), and a regeneration
/// closure, judge the prose and ship the best decidable version, NEVER blocking.
/// `action` + `options` are carried only for the failure-log record (so a
/// sub-threshold card is auditable). `grade` + `regenerate` are parameters so
/// the loop is unit-testable with a scripted grader (no live Haiku spend); the
/// live entry [`ensure_grandma_prose`] wires the real grader.
///
/// Returns the prose to SHIP. On a clean grader PASS that is the judged-clear
/// prose; on grader-Unavailable it is the current (never-rejected) draft,
/// fail-open + logged.
///
/// THREE ROUNDS, THEN THE QUESTION CHANGES — ON THIS PATH TOO. After [`CARD_SUBSTANTIVE_ROUNDS`]
/// rejected WRITER drafts the loop stops asking "is this good?" and hands every retained draft to
/// `rank` — the same [`finish_by_ranking`] the permission loop uses. A draft the ranker picks and
/// calls good enough ships; a ranker that cannot run ships the most-corrected safety-clean draft; only
/// a ranker NO (or nothing rankable) ships the caller's deterministic `floor` — the real question plus
/// the real options, the one floor the spec still allows for a decision. Before this, the only exits
/// were a PASS, the 35-minute clock or [`ATTEMPTS_SAFETY_VALVE`], and when rounds fell to ~12s the
/// valve tripped in under five minutes and shipped the floor every time. The wall clock and the valve
/// now end the loop INTO the ranking round, never straight onto the floor.
///
/// A grader-REJECTED draft is still never shipped UNRANKED (round-2 #16: the
/// old "best attempt" path shipped a flagged "Owlction" typo without any
/// judgement). A ranked draft is not that: a second judgement chose it.
#[allow(clippy::too_many_arguments)]
pub fn ensure_grandma_prose_with(
    first: CardProse,
    floor: CardProse,
    action: &str,
    options: &[String],
    log_path: Option<&PathBuf>,
    mut grade: impl FnMut(&str, &str) -> GradeOutcome,
    mut regenerate: impl FnMut(&str) -> Option<CardProse>,
    mut rank: impl FnMut(&[RankCandidate]) -> RankOutcome,
) -> CardProse {
    let mut best = first;
    // Verdicts collected across attempts, for the failure-log audit trail.
    let mut verdicts: Vec<serde_json::Value> = Vec::new();
    let mut attempts: u32 = 1;
    // Every rejected WRITER draft, kept with its objection, for the ranking
    // round. The deterministic floor is never retained: it is not a draft.
    let mut retained: Vec<RetainedDraft> = Vec::new();
    // Same budget source as the permission path ([`card_loop_budget`],
    // env-tunable) — a BACKSTOP; the round count is the control.
    let deadline = Instant::now() + card_wait_budget();
    // Accumulated objections: every rejection raised so far rides each retry
    // hint as must-stay-fixed (convergence, never whack-a-mole).
    let mut objections: Vec<String> = Vec::new();
    loop {
        // BANNED CANNED FILLER (content-bar rule 4 — EVERY card, incl. DECISION cards). The Sonnet grader
        // below reads only headline + work_context, so a banned paragraph in why_gated / the_other_side is
        // invisible to it; run the deterministic banned check across the WHOLE card FIRST and treat a hit
        // exactly like a grader FAIL (regenerate with the precise hint, or ship-best on exhaustion — a
        // decision card is never withheld). This closes the gap the permission loop already covers: the
        // retired "flagged for a closer look… worth a moment's thought" filler can no longer ride a decision
        // card.
        //
        // NO-NAMES: a WRITER draft that leans on bare invented identifiers is rejected at the same seam. The
        // deterministic FLOOR is exempt from the names check — it may verbatim-quote the real question (which
        // can carry an identifier) and is fact-first by construction; flagging it would burn a cycle only to
        // ship it anyway. All failing guards report in ONE combined hint (round-3 convergence fix), so a
        // single regeneration can fix everything. AUTO-GLOSS KNOWN LEXICON TERMS (owner ruling) — a bare
        // lexicon term is glossed with its canonical gloss (never a reject/ attempt-burn) so both the
        // deterministic checks and the Sonnet grader (which grades jargon against the same lexicon) see
        // glossed text. Never touch the deterministic floor (it is shippable-by-construction). NO-NAMES
        // REPAIR (WAVE D) — runs BEFORE the auto-gloss and before the guard vector, for the same reason the
        // auto-gloss does: a bare identifier the card can honestly describe is REWRITTEN into the floors' "a
        // file named …" form rather than costing a whole regeneration the writer has already shown it cannot
        // spend convergently. Floor-exempt, like every other guard here. See [`describe_bare_identifiers`].
        if best != floor {
            describe_bare_identifiers(&mut best, action, "");
            auto_gloss_known_terms(&mut best);
        }
        let mut det_reasons: Vec<String> = banned_boilerplate(&best).into_iter().collect();
        // ROUND-8 fix B: the word-budget check is computed separately so a
        // pure-overage reject (budget busted, nothing else wrong) can take the
        // surgical trim-only hint instead of a fresh roll.
        let mut budget_reason: Option<String> = None;
        // SAFETY-class, as on the permission path (`GuardIssues::safety`): a
        // draft naming its subject only by a bare number is never a ranking
        // candidate, because the ranker-unavailable fallback applies no
        // judgement and would otherwise ship it.
        let mut safety_disqualified = false;
        if best != floor {
            det_reasons.extend(undescribed_identifier_issue(&best));
            // ROUND-7: a WRITER draft over the word budget (200; 120 in round 9, 80 before) or hedging on an
            // answered question is rejected at the same seam. The deterministic FLOOR is exempt (it must always
            // be shippable on exhaustion — a card is never withheld).
            budget_reason = word_budget_issue(&best);
            det_reasons.extend(conditional_hedge_issue(&best));
            // ROUND-10 defect class B: an unresolvable "can't fully confirm"-
            // class hedge as the reason-for-asking is rejected at the same seam
            // (the floor stays exempt — it must always be shippable).
            det_reasons.extend(unresolved_hedge_issue(&best));
            // MARKDOWN-EMPHASIS (the bold-"pycache" card): a bare __name__/**name** outside backticks renders
            // mangled on the phone — reject with the wrap-it hint. (The deterministic floor is emphasis-safe by
            // construction: `menu_card_prose` runs `backtick_wrap_markdown_tokens`.)
            det_reasons.extend(bare_emphasis_issue(&best));
            // BARE PR/ISSUE NUMBERS: "#350" names nothing to the reader. Same seam, same floor exemption.
            if let Some(issue) = bare_reference_issue(&best) {
                safety_disqualified = true;
                det_reasons.push(issue);
            }
        }
        // The length check now fires only past `CARD_WORD_HARD_CEILING` (owner ruling), so it is an ordinary
        // objection with no special case — the `pure_overage_reject` branch and the surgical trim hints are
        // retired along with the 200-word door they served.
        det_reasons = budget_reason.into_iter().chain(det_reasons).collect();
        let outcome = if !det_reasons.is_empty() {
            let reason = det_reasons.join(" ALSO: ");
            eprintln!("[grandma-prose] DETERMINISTIC REJECT — {reason}; rejecting draft.");
            log_discarded_draft("deterministic", &reason, attempts, &best);
            GradeOutcome::Fail { reason }
        } else {
            // The grandma-test SURFACE is the headline + work_context
            // paragraph (the "what's happening" the reader decides from),
            // the same surface the hook grades. why_gated / the_other_side
            // are always rich-by-construction.
            //
            // ROUND-8 fix A: a PURE grader-infra failure is retried with a
            // fresh spawn before the fail-open Unavailable ship applies.
            grade_with_infra_retries(
                &mut grade,
                &best.headline,
                &best.work_context,
                attempts,
                Some(deadline),
                &mut verdicts,
            )
        };
        match &outcome {
            GradeOutcome::Pass { reason } => {
                eprintln!("[grandma-prose] PASS ({reason}) — shipping decidable card.");
                return best;
            }
            GradeOutcome::Unavailable { reason } => {
                // Grader-infra error (CLI missing / timeout / garbled / spawn
                // failure) → fail-OPEN: ship the best attempt now + LOG. We never
                // silently bless it: the log records that the judge could not run.
                eprintln!(
                    "[grandma-prose] grader UNAVAILABLE ({reason}) — shipping best \
                     attempt (fail-open) + logging."
                );
                verdicts.push(serde_json::json!({
                    "attempt": attempts, "verdict": "unavailable", "reason": reason,
                }));
                log_failure(log_path, action, options, &best, &verdicts, "grader_unavailable");
                return best;
            }
            GradeOutcome::Fail { reason } => {
                verdicts.push(serde_json::json!({
                    "attempt": attempts, "verdict": "fail", "reason": reason,
                }));
                // RETAIN THE WRITER'S DRAFT for the ranking round. The floor is
                // not a draft and is never a candidate.
                //
                // A draft that breaks the deterministic CARD CONTRACT is kept
                // for the record but DISQUALIFIED, like a SAFETY objection: the
                // ranker must never be able to pick it, and the ranker-outage
                // path must never ship it. See [`card_contract_issues`].
                if best != floor {
                    retained.push(RetainedDraft {
                        prose: best.clone(),
                        objection: reason.clone(),
                        disqualified: safety_disqualified
                            || !card_contract_issues(&best).is_empty(),
                    });
                }
                // THREE ROUNDS, THEN RANK — the permission loop's rule, reusing its code. The round count is the
                // control; the valve and the clock are backstops that end INTO the ranking round with the drafts in
                // hand, never straight onto the floor.
                let rounds_spent = retained.len() as u32 >= CARD_SUBSTANTIVE_ROUNDS;
                let valve_tripped = attempts >= ATTEMPTS_SAFETY_VALVE;
                let clock_spent = Instant::now() >= deadline;
                if rounds_spent || valve_tripped || clock_spent {
                    let why = if rounds_spent {
                        "three rounds spent"
                    } else if clock_spent {
                        "wall-clock backstop reached"
                    } else {
                        "runaway-loop safety valve"
                    };
                    eprintln!(
                        "[grandma-prose] {why} after {attempts} attempts — the question now \
                         changes: ranking the {} retained draft(s).",
                        retained.len()
                    );
                    let mut finalize =
                        |_outcome: &str, _attempts: u32, prose: CardProse, _note: String| prose;
                    return finish_by_ranking(
                        FinishByRanking {
                            action,
                            tool_name: "",
                            facts: "",
                            options,
                            log_path,
                            attempts,
                            retained: &retained,
                            rank: &mut rank,
                            verdicts: &mut verdicts,
                            failure_card: Some(floor),
                        },
                        &mut finalize,
                    );
                }
                // CONVERGENT hint: surgical trim on a pure-overage reject, the
                // precise objection otherwise; earlier objections must STAY
                // fixed (never the round-7 whack-a-mole).
                let hint = convergent_hint(&reason, &objections);
                objections.push(reason.clone());
                eprintln!(
                    "[grandma-prose] FAIL ({reason}) — regenerating with the convergent \
                     hint until the benchmark passes (attempt {}, wall-clock bounded).",
                    attempts + 1
                );
                // ROUND-8 fix E: regenerations retry through the storm-waiting
                // acquire, so one transient spawn blip never floors the card.
                match acquire_draft_waiting_out_storm_with_hint(deadline, &mut regenerate, &hint) {
                    DraftAcquisition::Draft(fresh) => {
                        best = fresh;
                        attempts += 1;
                    }
                    _ => {
                        // Hard failure / storm outlasted the budget / no richer
                        // generation exists. The draft in hand was just graded
                        // FAIL, so shipping it would ship a grader-rejected
                        // draft (the round-2 #16 "Owlction" path — CLOSED).
                        // Ship the deterministic floor + LOG (still never
                        // withhold; PIPELINE DEFECT).
                        eprintln!(
                            "[grandma-prose] regenerate produced no fresh shippable prose — \
                             shipping the deterministic floor (the flagged draft never \
                             ships) + logging (PIPELINE DEFECT)."
                        );
                        verdicts.push(serde_json::json!({
                            "attempt": attempts, "verdict": "regenerate_empty",
                        }));
                        log_failure(log_path, action, options, &floor, &verdicts, "regenerate_empty");
                        return floor;
                    }
                }
            }
        }
    }
}

/// Assemble + append the failure-log record (action, attempts, prose, verdicts).
fn log_failure(
    log_path: Option<&PathBuf>,
    action: &str,
    options: &[String],
    prose: &CardProse,
    verdicts: &[serde_json::Value],
    outcome: &str,
) {
    let path = match log_path {
        Some(p) => p.clone(),
        None => match failure_log_path() {
            Some(p) => p,
            None => return, // nowhere to write — best-effort, swallow.
        },
    };
    let record = serde_json::json!({
        "ts": owlka_vocab::now_iso(),
        "outcome": outcome,
        // ROUND-8 (owner order): every floored/fail-open card is a PIPELINE DEFECT to fix, never an
        // acceptable outcome — it makes the defect queue greppable. The ONE exception is a RANKED ship: a
        // real writer draft a second judgement chose is not a floor, and the card-quality regen gate reads
        // this flag as "the writer shipped a FLOOR". Stamping it on a ranked card would make the gate call
        // the fix for flooring a floor. The record is still written, so the ranked ship stays auditable.
        "pipeline_defect": !matches!(outcome, RANKED_BEST_SHIPPED | RANKED_FALLBACK_SHIPPED),
        "action": action,
        "options": options,
        "attempts": verdicts.len(),
        "prose": {
            "headline": prose.headline,
            "work_context": prose.work_context,
            "why_gated": prose.why_gated,
            "the_other_side": prose.the_other_side,
        },
        "verdicts": verdicts,
    });
    append_failure_log(&path, &record);
}

/// Live entry: wire the real Haiku [`grade_card`] into [`ensure_grandma_prose_with`].
/// The chokepoint a card path calls. `floor` is the caller's deterministic
/// fallback (shipped on rejection-exhaustion — a grader-rejected draft never
/// ships). `regenerate` re-invokes the caller's source-aware prose generator
/// with the judge's reason as a hint, or returns `None` when there is no richer
/// generation to try (deterministic floor only) — in which case the floor is
/// shipped + logged. Never blocks; never spends Opus.
pub fn ensure_grandma_prose(
    first: CardProse,
    floor: CardProse,
    action: &str,
    options: &[String],
    regenerate: impl FnMut(&str) -> Option<CardProse>,
) -> CardProse {
    ensure_grandma_prose_with(
        first, floor, action, options, None, grade_card, regenerate, live_decision_rank,
    )
}

// ── SELF-CONTRADICTION GUARD (CG-1) ──────────────────────────────
//
// Live defect: cards told the customer "saying yes is essentially harmless" /
// "low-risk either way" while the SAME row's reviewer findings said the action
// "publishes broken or drifted code … hard to undo" and carried the explicit
// escalation marker. A card that contradicts its own reviewer is worse than a
// floor — it launders an escalation into reassurance. This deterministic check
// runs at the GRADER STAGE (before the LLM grade, so a contradiction never
// costs a Sonnet call): when the reviewer/investigator findings ESCALATE risk,
// no field of the card may CLAIM harmlessness. On contradiction the draft is
// REJECTED with a precise regenerate hint; on exhaustion the loop falls to the
// substantive floor, which the permission-card writer relabels to the CARD-4
// LABELED incomplete floor — honest, never a laundered "harmless".

/// Secondary escalation signals: concrete irreversibility/damage language a
/// reviewer uses in its "Breaks:" line. Any ONE of these in the findings marks
/// the findings as risk-escalating even without the explicit marker. (The
/// PRIMARY signal is the shared `owlka_vocab::REVIEWERS_ESCALATING_MARKER` the
/// reviewer leg itself emits — one constant, producer and detector in lockstep.)
const FINDINGS_RISK_PHRASES: &[&str] = &[
    "hard to undo",
    "cannot be undone",
    "can't be undone",
    "irreversible",
    "permanently lost",
    "lost for good",
    "gone for good",
    "risks discarding",
    "would be lost",
    "data loss",
];

/// Harmlessness claims a card must never make when its own reviewer escalated.
/// Substring match over the lowercased prose (negation-aware — see
/// [`harmless_claim_in`]). ORDER MATTERS for hint precision only: longer,
/// more specific phrases first, so the regenerate hint names the fullest
/// matching claim ("essentially harmless" rather than bare "harmless").
const HARMLESS_CLAIM_PHRASES: &[&str] = &[
    "essentially harmless",
    "completely harmless",
    "harmless",
    "low-risk",
    "low risk",
    "no downside",
    "risk-free",
    "no risk",
    "nothing to worry",
    "no cause for concern",
    "completely safe",
    "fully safe",
    "totally safe",
    "perfectly safe",
    "can't do any harm",
    "cannot do any harm",
    "no harm",
    "can't hurt",
    "cannot hurt",
    "won't hurt",
    "benign",
    "innocuous",
    // CONTENT BAR rule 3 verdict: a reviewer-ESCALATED action must NOT close with the reassuring "Safe to
    // approve:" verdict — it should pick a cautious stem ("Approve with care:", "Risky to approve:", "Not
    // safe to approve:"). This is gated by `findings_escalate_risk`, so a normal APPROVED card's "Safe to
    // approve:" verdict is untouched; and the negator handling means the honest "Not safe to approve:" is
    // never flagged (the leading "not " negates the match).
    "safe to approve",
];

/// Negators that turn a harmless-claim phrase into its opposite. An HONEST
/// escalated card often says exactly "this is NOT harmless" / "there is no
/// risk-free way to do this" — rejecting that as a contradiction would burn
/// the retries and downgrade a good card to the floor. A match whose
/// immediately-preceding context contains one of these is skipped.
const CLAIM_NEGATORS: &[&str] = &["not ", "n't ", "never ", "isn't ", "far from ", "no ", "nothing "];

/// Do the reviewer/investigator findings ESCALATE risk? True when they carry
/// the reviewer leg's explicit escalation marker (the SHARED
/// `owlka_vocab::REVIEWERS_ESCALATING_MARKER` — the same const the reviewer
/// formats with, so wording can never drift apart), or concrete
/// irreversibility language. Empty/whitespace findings never escalate (the
/// check is inert for cards with no findings, e.g. decision menus).
pub fn findings_escalate_risk(findings: &str) -> bool {
    let f = findings.trim().to_lowercase();
    if f.is_empty() {
        return false;
    }
    if f.contains(&owlka_vocab::REVIEWERS_ESCALATING_MARKER.to_lowercase()) {
        return true;
    }
    FINDINGS_RISK_PHRASES.iter().any(|p| f.contains(p))
}

/// Is the phrase occurrence at `pos` in `text` NEGATED — i.e. part of an honest
/// denial of harmlessness ("this is not harmless", "there is no risk-free
/// option") rather than a claim of it? Checks the few characters immediately
/// before the match for a negator token. Conservative on purpose: a missed
/// negation only costs a regenerate + floor (never ships a bad card); a missed
/// CLAIM would ship the laundering card, so the window is kept tight (16 chars).
fn negated_at(text: &str, pos: usize) -> bool {
    let start = pos.saturating_sub(16);
    // `text` is lowercased ASCII-ish prose; slice on a char boundary defensively.
    let mut s = start;
    while s > 0 && !text.is_char_boundary(s) {
        s -= 1;
    }
    let before = &text[s..pos];
    CLAIM_NEGATORS.iter().any(|n| before.contains(n)) || before.ends_with("no")
}

/// The first NON-NEGATED harmlessness claim found anywhere on the card (all
/// four prose fields — the live leaks sat in `the_other_side`, which the LLM
/// grader never even sees). `None` when the card makes no such claim. Pure +
/// deterministic.
pub fn harmless_claim_in(prose: &CardProse) -> Option<&'static str> {
    let joined = format!(
        "{}\n{}\n{}\n{}",
        prose.headline, prose.work_context, prose.why_gated, prose.the_other_side
    )
    .to_lowercase();
    // Word-boundary test: the match must not continue into a larger word or a
    // hyphenated compound on EITHER side ("no risk" inside "no risk-free way"
    // is that longer — negated — phrase, not the bare claim; "harmless" inside
    // "harmlessly" is a different word).
    let bounded = |pos: usize, len: usize| -> bool {
        let before_ok = pos == 0
            || joined[..pos]
                .chars()
                .next_back()
                .map(|c| !c.is_alphanumeric() && c != '-')
                .unwrap_or(true);
        let after_ok = joined[pos + len..]
            .chars()
            .next()
            .map(|c| !c.is_alphanumeric() && c != '-')
            .unwrap_or(true);
        before_ok && after_ok
    };
    for phrase in HARMLESS_CLAIM_PHRASES {
        let mut from = 0;
        while let Some(rel) = joined[from..].find(phrase) {
            let pos = from + rel;
            if bounded(pos, phrase.len()) && !negated_at(&joined, pos) {
                return Some(phrase);
            }
            from = pos + phrase.len();
        }
    }
    None
}

/// The CG-1 contradiction verdict: `Some(reject-reason)` when the findings
/// escalate risk AND the card claims harmlessness — the reason doubles as the
/// regenerate hint, naming the exact offending phrase so the writer fixes
/// precisely that. `None` (no contradiction) when either side is absent.
pub fn harmless_contradiction(reviewer_findings: &str, prose: &CardProse) -> Option<String> {
    if !findings_escalate_risk(reviewer_findings) {
        return None;
    }
    let phrase = harmless_claim_in(prose)?;
    Some(format!(
        "the card claims the action is harmless (\"{phrase}\") but the reviewer findings \
         escalate its risk — state the reviewer's actual concern honestly instead of \
         reassuring; never call an escalated action harmless or low-risk"
    ))
}

// ── ANTI-BOILERPLATE repetition guard ───────────────────────────
//
// Live defect (a real ask): a pipe-to-shell card shipped with the same
// boilerplate sentence repeated across its body and the recommendation paragraph duplicated inside
// `the_other_side`. A card that says the same thing twice carries HALF the information it should —
// each field must add something. Deterministic, runs on the same pre-LLM grader seam as the CG-1
// contradiction guard (the LLM grader reads only headline + work_context, so it can never see a
// cross-field repeat).

/// A repeated sentence must be at least this many normalized words before it
/// counts — short connective sentences ("Nothing changes until you decide.")
/// legitimately recur and must not burn the retries.
const REPEAT_MIN_WORDS: usize = 6;

/// The recommendation-duplication half matches by CONTAINMENT (a body sentence embedding a
/// recommendation sentence behind a label still duplicates it), so its floor is HIGHER: a short
/// natural echo of the recommendation's generic phrasing ("if it matches what you asked…") must not
/// reject a good card — only a verbatim ≥8-word chunk counts (review finding).
const REC_DUP_MIN_WORDS: usize = 8;

/// Normalize one sentence for near-identity comparison: lowercase, strip every
/// non-alphanumeric char to spaces, collapse whitespace. Two sentences that
/// differ only in case/punctuation/spacing normalize equal.
fn normalize_sentence(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut last_space = true;
    for c in s.chars() {
        if c.is_alphanumeric() {
            for lc in c.to_lowercase() {
                out.push(lc);
            }
            last_space = false;
        } else if !last_space {
            out.push(' ');
            last_space = true;
        }
    }
    out.trim_end().to_string()
}

/// Split a prose field into sentence/CLAUSE units: on `.`, `!`, `?`, newlines,
/// AND the clause separators `—` (em-dash), `–` (en-dash), `;` and `:`.
///
/// WHY CLAUSES (live miss): the morning force-push card carried "Nothing runs and nothing on your Mac
/// changes until you decide — tap Discuss…" in one paragraph and "Nothing runs and nothing on your Mac
/// changes until you decide — Claude paused here…" in the next. Split only on full-stop punctuation,
/// those are two DIFFERENT "sentences" (same 12-word head, different em-dash tails), so the
/// near-identity equality check missed and the duplicate shipped. Em-dash/semicolon-joined clauses are
/// exactly where the boilerplate hides; splitting them makes the repeated clause an exact unit. (The
/// ASCII hyphen is NOT a separator — it is intra-word.)
fn sentences_of(text: &str) -> Vec<&str> {
    text.split(|c| {
        c == '.' || c == '!' || c == '?' || c == '\n' || c == '—' || c == '–' || c == ';' || c == ':'
    })
    .map(str::trim)
    .filter(|s| !s.is_empty())
    .collect()
}

/// Truncated display snippet of an offending sentence for the regenerate hint.
fn snippet(s: &str) -> String {
    const MAX: usize = 80;
    if s.chars().count() > MAX {
        format!("{}…", s.chars().take(MAX).collect::<String>())
    } else {
        s.to_string()
    }
}

/// The anti-boilerplate verdict: `Some(reject-reason)` when the draft repeats a
/// near-identical sentence (normalized) more than once across its four fields,
/// OR duplicates a sentence of the recommendation paragraph that the card
/// service renders SEPARATELY beneath the body (pass "" when the caller has no
/// fixed recommendation — that half of the check is then inert). The reason
/// doubles as a precise regenerate hint. Pure + deterministic.
pub fn repeated_boilerplate(prose: &CardProse, recommendation: &str) -> Option<String> {
    let fields = [
        prose.headline.as_str(),
        prose.work_context.as_str(),
        prose.why_gated.as_str(),
        prose.the_other_side.as_str(),
    ];
    let mut seen: Vec<(String, String)> = Vec::new(); // (normalized, original)
    for field in fields {
        for sent in sentences_of(field) {
            let norm = normalize_sentence(sent);
            if norm.split(' ').count() < REPEAT_MIN_WORDS {
                continue;
            }
            if let Some((_, first)) = seen.iter().find(|(n, _)| *n == norm) {
                return Some(format!(
                    "the card repeats a near-identical sentence more than once (\"{}\") — \
                     say it once; every sentence must add new information, never restate \
                     another field",
                    snippet(first)
                ));
            }
            seen.push((norm, sent.to_string()));
        }
    }
    // Recommendation duplication: the recommendation paragraph is rendered
    // separately under the body, so a body sentence that restates it would show
    // twice on the phone (tonight's live defect).
    let rec_norms: Vec<String> = sentences_of(recommendation)
        .into_iter()
        .map(normalize_sentence)
        .filter(|n| n.split(' ').count() >= REC_DUP_MIN_WORDS)
        .collect();
    if !rec_norms.is_empty() {
        for (norm, original) in &seen {
            if norm.split(' ').count() < REC_DUP_MIN_WORDS {
                continue;
            }
            // Containment either way: a body sentence that embeds a full
            // recommendation sentence (e.g. behind a "Recommendation:" label —
            // tonight's live shape) is still the duplicate.
            if rec_norms.iter().any(|r| norm.contains(r.as_str()) || r.contains(norm.as_str())) {
                return Some(format!(
                    "the card body restates the recommendation paragraph (\"{}\"), which is \
                     already shown separately beneath it — use the body to explain what \
                     happens and why instead of repeating the recommendation",
                    snippet(original)
                ));
            }
        }
    }
    None
}

// ── BANNED CANNED FILLER (content-bar rule 4) ─────────────────
//
// Live failure (13:58, ask-4b38ff…): the canned recommendation paragraph
// ("This was flagged for a closer look before it runs, so it is worth a
// moment's thought. If it clearly matches what you asked Claude to do, you can
// say yes …") appeared VERBATIM on 3+ unrelated cards the same day. Owner rule:
// that paragraph is BANNED — it is deleted from where it was templated
// (`recommendation_for`, retired), and this guard makes sure neither the model
// nor any future template can re-introduce the class: a draft carrying any of
// these stems is rejected at the deterministic seam with a precise hint. If
// the writer has nothing specific to recommend, it says NOTHING.

/// Case-insensitive stems of the banned canned-recommendation filler.
pub const BANNED_FILLER_STEMS: &[&str] = &[
    "flagged for a closer look",
    "worth a moment's thought",
    "worth a moments thought",
    "clearly matches what you asked",
];

/// BANNED CANNED CLOSERS (fresh-20 review). Two literal closing templates recurred verbatim across
/// unrelated cards — 6 of 20 permission cards carried "If this is part of the task you set Claude,
/// approving lets it carry on; declining stops just this one step." and ALL four decision cards
/// carried "This is a safe checkpoint, not a risky action. …". A closing note must be SPECIFIC to the
/// card (a real trade-off, a real caveat) or ABSENT — silence beats filler. Their deterministic
/// sources are deleted; these stems are the mechanical backstop so neither a writer echo nor a future
/// template can ship the class again. Matched on NORMALIZED text (case/punctuation-insensitive
/// containment), so a near-duplicate is caught too.
pub const BANNED_CANNED_CLOSERS: &[&str] = &[
    // The permission-card filler template (was the prose_to_card_content fill).
    "if this is part of the task you set claude approving lets it carry on declining stops just this one step",
    // ROUND-2 fresh-20: the labeled floor's own closer re-used this FRAGMENT of the template above
    // ("…declining stops just this one step and you lose no work either way"), which the full-template
    // stem did not catch. The fragment itself is banned; the floor now states a card-specific decline
    // consequence or nothing.
    "declining stops just this one step",
    // The decision-card reassurance template (was DECISION_REASSURANCE + the
    // menu floor's variant). The shared head catches both variants.
    "this is a safe checkpoint not a risky action",
    // The decision template's distinctive tail, phrased either way.
    "pick whichever option best fits what you wanted",
    "pick whichever fits what you wanted",
    // ROUND-2 fresh-20: every decision card opened its closing slot with this verbatim recommendation
    // prefix (the retired MENU_TENTATIVE prepend). A recommendation speaks plainly, expressing
    // uncertainty in its own words only when genuinely warranted — the stock hedge line is banned.
    // (Normalized: "Claude's" → "claude s"; the em-dash collapses to a space.)
    "claude s tentative suggestion may be incomplete",
];

/// Reject a draft that carries the banned canned filler (rule 4 content bar) or a banned canned CLOSER
/// (fresh-20 review — near-duplicates included via normalized containment). Returns the precise
/// regenerate hint, or `None` when clean. Deterministic, no LLM spend.
pub fn banned_boilerplate(prose: &CardProse) -> Option<String> {
    let all = format!(
        "{} {} {} {}",
        prose.headline, prose.work_context, prose.why_gated, prose.the_other_side
    )
    .to_lowercase();
    for stem in BANNED_FILLER_STEMS {
        if all.contains(stem) {
            return Some(format!(
                "the card contains banned canned filler (\"{stem}\") — say something \
                 SPECIFIC to this action, grounded in the facts, or say nothing at all"
            ));
        }
    }
    // Canned-closer check on the NORMALIZED text so punctuation/case variants and
    // near-duplicates of the known templates are caught, not just byte matches.
    let norm = normalize_sentence(&all);
    for stem in BANNED_CANNED_CLOSERS {
        if norm.contains(stem) {
            return Some(format!(
                "the card ends with a banned canned closer (\"{}…\") — the closing note \
                 must state a REAL trade-off or caveat specific to THIS action, or be \
                 left out entirely; silence beats filler",
                snippet(stem)
            ));
        }
    }
    None
}

// ── CARD LENGTH BUDGET (round-7 model answer; cap raised to 120
//    On the user's round-9 order — the 80 cap forced clipped, confusing phrasing; clarity was losing
//    to compression; raised again to 200, see below)
//    ───────────────────────────────────────────────────
//
// The card face is as short as clarity allows, HARD CAP 200, no word-count
// *target* — plus the command and a one-line reviewer verdict. The budget is
// enforced DETERMINISTICALLY at the same seam as `banned_boilerplate`: a draft
// over budget is rejected with a precise regenerate hint. Every include-rule
// (glosses, the parenthetical target, the no-names descriptions) competes for
// space WITHIN the budget — no rule may override it; the hint says to drop the
// least decision-changing detail. Within the cap, CLARITY always beats brevity.
//
// 120 → 200 (owner decision, with THE FOUR VOICES). This is not a loosening; it is what makes four
// voices possible at all. Three voices at the 50-word per-voice cap assemble to ~156 words, which the
// 120 guard rejected outright — so under the old number a four-voice card could not be written,
// however well it was written. The two caps keep separate jobs and BOTH bind: `slots::SLOT_WORD_CAP`
// (50) stops any ONE voice eating the card, and this one stops a wall of text.

/// The word length the card body is AIMED at (all prose fields except the
/// headline). As short as clarity allows, with no target below it.
///
/// # THIS IS A TARGET, NOT A DOOR (owner ruling)
///
/// The word requirement stays in the prompt; it is not a failure reason short of the hard ceiling.
///
/// The number stays in both authoring prompts and stays the thing the writer
/// aims at. **Exceeding it is no longer a rejection.** A 230-word card ships.
/// The only remaining length door is [`CARD_WORD_HARD_CEILING`].
///
/// **Why he ruled this way.** His standing orders are that clarity beats
/// brevity and that good cards matter more than short ones — and the guard was
/// pulling the other way. Measured over the live trace log, **about 18% of ALL
/// rejections were length-only** (209 of 1,133 on a frozen snapshot) — every
/// objection on the draft was a word count. Equivalently, **54% of the
/// DETERMINISTIC rejections**, which is the largest single class by a wide
/// margin either way.
///
/// > MEASUREMENT CORRECTION (independent review). An earlier version of this note said **31.2%**, and
/// that figure was a LOG-PARSING ARTEFACT, not a measurement: a grader FAIL reason can contain an
/// embedded newline (the truncated disclosure), and a line-by-line regex silently DROPPED every
/// multi-line event — 463 of 1,133. 209/670 surviving events gives 31.2%; 209/1,133 actual events
/// gives 18.4%. The ruling and the mechanism are unaffected: length-only is still the largest single
/// class of rejection by a wide margin. The figure is quoted against a frozen snapshot because
/// `owlka-trace.log` is a live append-only file — a later snapshot gave 218/1,195 = 18.2%, i.e. the
/// ratio is stable at about 18% and the exact numerator drifts. Those were content-complete cards
/// turned away for style, and each one spent a retry that belonged to a card that was actually WRONG.
///
/// **Why the writer busts it even though it is told the number, from round
/// one.** It is told — `INVESTIGATOR_SHAPE_ONE_PARAGRAPH` and
/// `INVESTIGATOR_SHAPE_SLOTTED` both state the caps. Three structural reasons it
/// misses anyway, none of which more instruction fixes:
/// 1. In the slotted shape 4 voices x [`crate::slots::SLOT_WORD_CAP`] is
///    EXACTLY this number. Zero slack, and nothing allocates the budget across
///    the voices.
/// 2. The same prompt carries CLARITY BEATS BREVITY, the owner's own ruling,
///    which pulls against a hard numeric cap — and the writer resolves the
///    tension toward clarity, which is the behaviour we asked for.
/// 3. **A language model cannot count its own words.** It estimates.
pub const CARD_WORD_BUDGET: usize = 200;

/// The ONE length a card body may not exceed: a RUNAWAY ceiling, not a style rule (owner ruling — see
/// [`CARD_WORD_BUDGET`]).
///
/// Twice the target, so a card has to have genuinely lost the plot to reach it.
/// A card this long is not "a bit over" — nobody reads 400 words on a phone to
/// decide a yes or no, so at this point length HAS become a decision-sufficiency
/// failure rather than a tidiness one, and it is right to reject it.
///
/// Everything between [`CARD_WORD_BUDGET`] and this number ships.
pub const CARD_WORD_HARD_CEILING: usize = 400;

/// Count the words on the card BODY: `work_context` + `why_gated` +
/// `the_other_side` (the headline is a short title, outside the budget). In the
/// round-7 shape the paragraph lives in `work_context` and the other two ship
/// empty, but counting all three means a writer that smuggles overflow into a
/// "spare" field still busts the same budget. Pure.
pub fn card_word_count(prose: &CardProse) -> usize {
    [&prose.work_context, &prose.why_gated, &prose.the_other_side]
        .iter()
        .map(|f| f.split_whitespace().count())
        .sum()
}

/// Reject a draft whose body has RUN AWAY — past [`CARD_WORD_HARD_CEILING`].
/// Returns the regenerate hint, or `None` for every card at or under it.
///
/// # A card between the target and the ceiling now PASSES (owner ruling)
///
/// This function used to reject at [`CARD_WORD_BUDGET`]. It was **the single
/// largest source of rejections in the pipeline** and almost none of them were
/// quality problems: about 18% of all rejections were length-only (209 of 1,133
/// on a frozen snapshot; 54% of the DETERMINISTIC rejections), i.e. the card
/// said the right things in too many words and was thrown away for it. An
/// earlier 31.2% here was a log-parsing artefact — see [`CARD_WORD_BUDGET`]. The
/// budget survives as the number the writer AIMS at, in both authoring prompts;
/// this door now opens only for a runaway.
///
/// The hint is SHAPE-AWARE (review fix). Telling a four-voice writer to "rewrite as ONE first-person
/// flowing paragraph" is an instruction from the design this card no longer uses, and obeying it
/// destroys the composition the slot guard then rejects it for — a writer told one thing and judged by
/// another never converges. The shape is read off the body itself, because the labels ARE the
/// serialisation.
pub fn word_budget_issue(prose: &CardProse) -> Option<String> {
    let n = card_word_count(prose);
    if n <= CARD_WORD_HARD_CEILING {
        return None;
    }
    if crate::slots::body_is_slotted(&prose.work_context) {
        return Some(format!(
            "the card body has run away — {n} words, and a card this long stops being \
             something anyone reads before deciding (aim for about {CARD_WORD_BUDGET} \
             across all sections together, roughly {slot_cap} a section; anything past \
             {CARD_WORD_HARD_CEILING} is rejected): keep the same sections and every \
             fact the decision turns on, cut the sentences that carry none, and never \
             drop what the reviewer established — never compress a sentence to the \
             point it stops being clear",
            slot_cap = crate::slots::SLOT_WORD_CAP
        ));
    }
    Some(format!(
        "the card body has run away — {n} words, and a card this long stops being \
         something anyone reads before deciding (aim for about {CARD_WORD_BUDGET}; \
         anything past {CARD_WORD_HARD_CEILING} is rejected): rewrite as ONE \
         first-person flowing paragraph, keeping only what most changes the decision \
         and ending with why you're asking — never compress a sentence to the point it \
         stops being clear"
    ))
}

/// BANNED CONDITIONAL-RISK HEDGES (round-7 fail #3). A card that branches on a question the
/// deterministic probe already answered — "if it exists… if it doesn't…" — is a muddy essay, not a
/// decision aid. When a target is absent the card states the decisive consequence in ONE sentence
/// ("The folder isn't there any more, so this would change nothing."). These stems are matched on
/// NORMALIZED text (case/punctuation-insensitive).
pub const BANNED_CONDITIONAL_HEDGES: &[&str] = &[
    "if it exists",
    "if it still exists",
    "if it does exist",
    "if the folder exists",
    "if the file exists",
    "if the folder still exists",
    "if the file still exists",
    "depending on whether it exists",
];

/// Reject a draft that hedges on the target's existence instead of stating the
/// decisive consequence. Returns the precise regenerate hint, or `None` when
/// clean. Deterministic, no LLM spend.
pub fn conditional_hedge_issue(prose: &CardProse) -> Option<String> {
    let all = format!(
        "{} {} {} {}",
        prose.headline, prose.work_context, prose.why_gated, prose.the_other_side
    );
    let norm = normalize_sentence(&all.to_lowercase());
    for stem in BANNED_CONDITIONAL_HEDGES {
        if norm.contains(stem) {
            return Some(format!(
                "the card hedges (\"{stem}…\") instead of being decisive — the facts \
                 already say whether the target is there; state the decisive consequence \
                 in ONE sentence (e.g. \"The folder isn't there any more, so this would \
                 change nothing.\") and drop the conditional branches"
            ));
        }
    }
    None
}

// ── BANNED UNRESOLVED HEDGES (round 10 — defect class B) ─────────
//
// The cold review's named-banned class that still shipped on 4 round-9 cards:
// a reason-for-asking that reduces to UNVERIFIABLE VAGUENESS ("I can't fully
// confirm what's in that folder", "not fully certain that's the only place",
// "can't be fully verified in advance"). Decision-sufficiency includes: never
// ask the reader to resolve what the MACHINE can check — the investigator has
// read-only tools and must go LOOK (list the folder, re-run a broken check
// against the repo's actual default branch) or state a concrete, weighable
// risk in the hedge's place. These stems are matched on NORMALIZED text
// (case/punctuation-insensitive), same discipline as the conditional-hedge
// guard above. Deliberately verification-shaped ("fully confirm/verify/
// certain/sure") so an honest concrete risk sentence ("if the fix was never
// saved, this erases it") is never touched.

/// The banned unresolved-hedge stems, written naturally; BOTH sides of the
/// match are run through `normalize_sentence` (lowercase, punctuation → space)
/// so "can't"/"cant"/"can’t" all match.
pub const BANNED_UNRESOLVED_HEDGES: &[&str] = &[
    "can't fully confirm",
    "cannot fully confirm",
    "couldn't fully confirm",
    "could not fully confirm",
    "can't be fully confirmed",
    "cannot be fully confirmed",
    "couldn't be fully confirmed",
    "could not be fully confirmed",
    "can't be fully verified",
    "cannot be fully verified",
    "couldn't be fully verified",
    "could not be fully verified",
    "can't fully verify",
    "cannot fully verify",
    "couldn't fully verify",
    "could not fully verify",
    "not fully certain",
    "not entirely certain",
    "not completely certain",
    "can't be entirely sure",
    "cannot be entirely sure",
    "can't be completely sure",
    "cannot be completely sure",
    "no way to be sure",
    "no way to fully verify",
    "no way to fully confirm",
];

/// Reject a draft whose reason-for-asking is an unresolvable hedge. Returns
/// the combined regenerate hint (naming every offending stem), or `None` when
/// clean. Deterministic, no LLM spend. The hint tells the writer the ONLY two
/// legal moves: resolve the uncertainty by checking, or state a concrete risk.
pub fn unresolved_hedge_issue(prose: &CardProse) -> Option<String> {
    let all = format!(
        "{} {} {} {}",
        prose.headline, prose.work_context, prose.why_gated, prose.the_other_side
    );
    let norm = normalize_sentence(&all.to_lowercase());
    let hits: Vec<&str> = BANNED_UNRESOLVED_HEDGES
        .iter()
        .filter(|stem| norm.contains(&normalize_sentence(&stem.to_lowercase())))
        .copied()
        .collect();
    if hits.is_empty() {
        return None;
    }
    Some(format!(
        "the card hands the reader an unverifiable hedge ({}) — the reader cannot act on \
         \"can't fully confirm\"-class doubt. Either RESOLVE the uncertainty (you have \
         read-only tools: list the folder, read the file, re-run the broken check against \
         the right target) and state what you found, or state the CONCRETE, weighable risk \
         in its place (what exactly would be lost and when). Never ask the reader to \
         resolve what the machine can check",
        hits.iter()
            .map(|h| format!("\"{h}…\""))
            .collect::<Vec<_>>()
            .join(", ")
    ))
}

// ── REVERSIBILITY-TRUTH GUARD (round 10 — defect class C) ─────────
//
// Round-9 #17 claimed a wipe was "fully recoverable (a few minutes)" while the
// command permanently deletes the laptop's pairing key + local-only data. The
// grader now cross-examines reversibility against the command (LLM half); this
// deterministic guard makes the WORST shape impossible regardless of grader
// availability: a delete-shaped command whose card claims the
// "fully recoverable"-class absolutes.

/// "Everything comes back"-class claims that are banned on a card whose command
/// permanently deletes something. Normalized matching.
pub const BANNED_TOTAL_RECOVERY_CLAIMS: &[&str] = &[
    "fully recoverable",
    "fully reversible",
    "completely recoverable",
    "completely reversible",
    "nothing is lost",
    "nothing will be lost",
    "nothing gets lost",
    "can always be restored",
    "everything can be restored",
    "everything comes back",
];

/// True when `command` permanently removes something (best-effort, deliberately
/// narrow: recursive/forced file deletes, remote-branch deletes, forced branch
/// deletes). Used only to ARM the total-recovery-claim guard — never a router.
pub fn command_deletes_something(command: &str) -> bool {
    let c = command.to_lowercase();
    let has = |needle: &str| c.contains(needle);
    has("rm -rf") || has("rm -fr") || has("rm -r ") || has("rm -f ")
        || has("rimraf")
        || (has("git push") && (has("--delete") || has(" -d ") || has(" :")))
        || has("git branch -d")
        || (has("defaults delete") && !has("defaults delete-"))
        || has("srm ")
}

/// Reject a draft that makes a total-recovery claim over a delete-shaped
/// command. Returns the regenerate hint, or `None` when clean (including when
/// there is no command, or the command deletes nothing). Deterministic.
pub fn reversibility_overclaim_issue(prose: &CardProse, command: Option<&str>) -> Option<String> {
    let cmd = command?.trim();
    if cmd.is_empty() || !command_deletes_something(cmd) {
        return None;
    }
    let all = format!(
        "{} {} {} {}",
        prose.headline, prose.work_context, prose.why_gated, prose.the_other_side
    );
    let norm = normalize_sentence(&all.to_lowercase());
    for claim in BANNED_TOTAL_RECOVERY_CLAIMS {
        if norm.contains(&normalize_sentence(&claim.to_lowercase())) {
            return Some(format!(
                "the card claims \"{claim}\" while the command permanently deletes something — \
                 \"fully recoverable\"-class claims are banned unless literally true of \
                 EVERYTHING touched. State exactly what is gone for good (a key, local-only \
                 data, files not saved anywhere else) and what can be rebuilt, and how long \
                 rebuilding takes"
            ));
        }
    }
    None
}

// ── RECOMMENDATION-COHERENCE GUARD (round 10 — defect class C) ───
//
// Round-9 #15: the prose recommended showing only the most-recent phone while
// the option row still carried "Show everything (Recommended)". An option
// label may carry "(Recommended)" ONLY when it matches the paragraph's
// recommendation; any clash fails assembly. Deterministic: find the tagged
// label, find the prose's recommendation sentence(s), and compare content-word
// overlap — when the recommendation sentence clearly describes a DIFFERENT
// option than the tagged one, reject.

/// Sentence-level markers that identify the prose's recommendation sentence.
const RECOMMENDATION_MARKERS: &[&str] = &[
    "recommend",
    "suggest",
    "seems like the better",
    "seems like the simpler",
    "seems the better",
    "seems the simpler",
    "better fit",
    "best fit",
    "seems best",
    "would go with",
    "i would pick",
    "i would choose",
    "leaning toward",
    "leaning towards",
];

/// Filler words excluded from content-word overlap.
const CLASH_STOPWORDS: &[&str] = &[
    "the", "and", "that", "this", "with", "from", "your", "their", "them", "they", "would",
    "could", "should", "which", "what", "when", "where", "only", "also", "into", "onto", "each",
    "other", "more", "most", "than", "then", "seems", "like", "better", "simpler", "best", "fit",
    "recommended", "recommend", "suggest", "option", "choice", "phone", "phones", "keeping",
    "keep", "since", "because", "still", "just", "very", "here", "there", "have", "been", "being",
];

fn clash_content_words(s: &str) -> Vec<String> {
    normalize_sentence(&s.to_lowercase())
        .split_whitespace()
        .filter(|w| w.len() >= 4 && !CLASH_STOPWORDS.contains(w))
        .map(str::to_string)
        .collect()
}

fn overlap_count(sentence_words: &[String], label_words: &[String]) -> usize {
    // Stem-tolerant ("recent" ~ "recently", "active" ~ "activity") via the
    // question guard's shared `words_stem_match` — exact-word matching missed
    // the r9 #15 clash because the label said "recently" and the prose "recent".
    label_words
        .iter()
        .filter(|lw| sentence_words.iter().any(|sw| words_stem_match(lw, sw)))
        .count()
}

/// Detect a clash between a "(Recommended)"-tagged option label and the
/// prose's own recommendation. Returns the reject reason (fails assembly →
/// regenerate; the composer's safety net strips a stale tag on exhaustion), or
/// `None` when coherent: no tagged label, no recommendation language in the
/// prose, or the recommendation matches the tagged option. Pure.
pub fn recommended_label_clash(
    option_labels: &[String],
    headline: &str,
    body: &str,
) -> Option<String> {
    let tagged: Vec<&String> = option_labels
        .iter()
        .filter(|l| l.to_lowercase().contains("recommended"))
        .collect();
    let Some(tagged_label) = tagged.first() else {
        return None;
    };
    let untagged: Vec<&String> = option_labels
        .iter()
        .filter(|l| !l.to_lowercase().contains("recommended"))
        .collect();
    if untagged.is_empty() {
        return None;
    }
    let prose = format!("{headline} {body}");
    // The recommendation sentence(s): any sentence carrying a marker.
    let rec_sentences: Vec<&str> = prose
        .split_inclusive(['.', '!', '?'])
        .filter(|s| {
            let lo = s.to_lowercase();
            RECOMMENDATION_MARKERS.iter().any(|m| lo.contains(m))
        })
        .collect();
    if rec_sentences.is_empty() {
        return None;
    }
    let rec_words = clash_content_words(&rec_sentences.join(" "));
    let tagged_words = clash_content_words(tagged_label);
    let tagged_overlap = overlap_count(&rec_words, &tagged_words);
    for other in untagged {
        let other_words = clash_content_words(other);
        let other_overlap = overlap_count(&rec_words, &other_words);
        // A clash needs CLEAR evidence: the recommendation sentence shares
        // strictly more content words with an untagged option than with the
        // tagged one, and at least two words with the untagged one.
        if other_overlap >= 2 && other_overlap > tagged_overlap {
            return Some(format!(
                "the option labeled \"(Recommended)\" ({}) does not match the paragraph's own \
                 recommendation (which describes: {}) — an option label may carry \
                 \"(Recommended)\" only when it matches the paragraph's recommendation. \
                 Align the closing suggestion with the labeled option, or drop the contrary \
                 suggestion and describe the trade-off neutrally",
                clamp_hint(tagged_label, 80),
                clamp_hint(other, 80)
            ));
        }
    }
    None
}

fn clamp_hint(s: &str, max: usize) -> String {
    let s = s.trim();
    if s.chars().count() <= max {
        return s.to_string();
    }
    let mut out: String = s.chars().take(max).collect();
    out.push_str("[…]");
    out
}

/// Permanent-loss markers a paragraph uses when it states the honest loss
/// story ("the pairing key itself would be gone for good"). When present, a
/// LABEL's total-recovery claim is contradicted by the card's own paragraph.
/// Byte offset of the first ASCII-case-insensitive occurrence of `needle`
/// (pure-ASCII) in `haystack`, or `None`. Offsets are valid char boundaries on
/// `haystack` because every matched byte is ASCII.
fn find_ascii_ci(haystack: &str, needle: &str) -> Option<usize> {
    let h = haystack.as_bytes();
    let n = needle.as_bytes();
    if n.is_empty() || h.len() < n.len() {
        return None;
    }
    (0..=h.len() - n.len()).find(|&i| h[i..i + n.len()].eq_ignore_ascii_case(n))
}

const PERMANENT_LOSS_MARKERS: &[&str] = &[
    "gone for good",
    "gone forever",
    "permanently lost",
    "lost for good",
    "permanently deleted",
    "no way back",
];

/// LABEL-TRUTH assembly net (round 10, defect class C — r9/r10 #17): when the
/// PARAGRAPH honestly states a permanent loss, an option label carrying a
/// "fully recoverable"-class absolute (Claude's original option text, written
/// before the investigation established the loss) contradicts the card's own
/// risk story. Coherence wins, same rationale as the "(Recommended)" strip:
/// the claim phrase is removed from the label (minimal splice — "(a few
/// minutes, fully recoverable)" → "(a few minutes)"); everything else ships
/// verbatim. A no-op when the paragraph makes no permanent-loss statement or
/// no label overclaims. Pure.
pub fn strip_contradicted_recovery_claim(
    option_labels: &[String],
    paragraph: &str,
) -> Vec<String> {
    let para = paragraph.to_lowercase();
    if !PERMANENT_LOSS_MARKERS.iter().any(|m| para.contains(m)) {
        return option_labels.to_vec();
    }
    option_labels
        .iter()
        .map(|label| {
            let mut out = label.clone();
            for claim in BANNED_TOTAL_RECOVERY_CLAIMS {
                loop {
                    // ASCII case-insensitive byte search: the claims are pure
                    // ASCII, so the matched region is ASCII and the byte
                    // offsets are valid char boundaries on the ORIGINAL string
                    // (a full to_lowercase() could shift byte offsets around
                    // multi-byte chars like the em-dash these labels carry).
                    let Some(idx) = find_ascii_ci(&out, claim) else { break };
                    let mut start = idx;
                    let mut end = idx + claim.len();
                    // Absorb an immediately preceding ", " / " " separator so
                    // "(a few minutes, fully recoverable)" → "(a few minutes)".
                    let before = &out[..start];
                    if before.ends_with(", ") {
                        start -= 2;
                    } else if before.ends_with(' ') || before.ends_with(',') {
                        start -= 1;
                    } else if out[end..].starts_with(", ") {
                        // Claim leads a list: absorb the trailing separator.
                        end += 2;
                    }
                    out = format!("{}{}", &out[..start], &out[end..]);
                }
            }
            crate::card_writer::collapse_ws(&out)
        })
        .collect()
}

/// Strip a "(Recommended)" tag from any option label that CLASHES with the
/// prose's recommendation — the composer's assembly-time safety net for the
/// exhaustion path (a loop floor never carries recommendation language, but a
/// stale tag from the asking session could still contradict a graded
/// paragraph; coherence wins, so the stale tag goes). Non-clashing labels are
/// returned verbatim. Pure.
pub fn strip_clashing_recommended_tag(
    option_labels: &[String],
    headline: &str,
    body: &str,
) -> Vec<String> {
    if recommended_label_clash(option_labels, headline, body).is_none() {
        return option_labels.to_vec();
    }
    option_labels
        .iter()
        .map(|l| {
            let mut out = l.clone();
            for tag in ["(Recommended) ", "(Recommended)", "(recommended) ", "(recommended)"] {
                out = out.replace(tag, "");
            }
            crate::card_writer::collapse_ws(&out)
        })
        .collect()
}

// ── VOCABULARY RULE (content-bar rule 5) ──────────────────────
//
// Live driver: the mushy `git reset --hard` card. The user's refinement — the writer must NOT invent
// baby-words for technical terms ("checkpoint" for a commit, "shared server" for GitHub), NOR
// bare-jargon them. It must USE the real term WITH a short plain-English gloss in parentheses on
// FIRST use ("commit (a saved version)", "force-push (overwrite the shared copy on GitHub)"), so the
// reader learns the actual vocabulary over time. This deterministic guard is the backstop under the
// writer prompt: it rejects the two clear violations so neither the model nor a template can ship
// them. Runs on the PERMISSION-card path only (the benign-menu floor uses "checkpoint" in its own
// metaphorical sense and is judged by a different loop, so this never touches it).

/// Invented baby-words that must NEVER stand in for the real term: `checkpoint`
/// (the banned synonym for a commit) and `shared server` (for GitHub / the
/// remote). Matched case-insensitively anywhere in a permission card.
pub const BANNED_INVENTED_SYNONYMS: &[&str] = &["checkpoint", "shared server"];

/// Technical terms that, if they appear in a permission card, MUST be glossed (the real term,
/// immediately followed by a "(…)" plain-English gloss, at least once) — the vocabulary-teaching set
/// from the user's examples plus hard jargon no lay reader knows. Kept deliberately narrow so a card
/// that never uses the term is never touched.
pub const GLOSS_REQUIRED_TERMS: &[&str] = &[
    "force-push",
    "force push",
    "rebase",
    "reflog",
    "stash",
    "commit",
    "reset",
    "daemon",
    "stdout",
    "stderr",
    // Round-7: "pull request" unglossed = fail; "CI" must be glossed by what it DOES, never by expanding
    // the acronym.
    "pull request",
    "ci",
    // WAVE D (card-quality-regen run 33003635270): "script" already carried a canonical gloss in
    // JARGON_LEXICON ("a small file of saved commands" — the EXACT gloss the Sonnet grader asked for) but
    // was missing from this enforcement list, so a bare "script" sailed through the deterministic tier
    // untouched and reached the LLM grader bare — which caught it on one round and then, on a re-grade of
    // an unrelated draft, produced a self-contradictory PASS (see the fail-closed cross-check in
    // `owlka_card_grader::parse_grade`). Adding it here makes `script` follow the SAME battle-tested
    // auto-gloss path as "commit"/"reset": bare `script` is now deterministically glossed with its
    // canonical text before the grader ever sees it, so this whole failure class converges in one round
    // instead of costing a wasted regeneration (or worse, a live grader call).
    "script",
];

/// MEANING-LEVEL GLOSS RULE (round-7 fail #2). A gloss must say what the thing DOES ("CI (the
/// automatic checks that run when code changes)"), never merely expand the acronym — "CI (continuous
/// integration)" explains nothing to a non-technical reader. These phrases are acronym EXPANSIONS that
/// can never stand as a gloss; a draft carrying one is rejected with the meaning-level hint.
pub const BANNED_ACRONYM_EXPANSION_GLOSSES: &[&str] = &[
    "continuous integration",
    "continuous deployment",
    "continuous delivery",
];

/// True iff `word` appears in `text` (already lower-cased) as a standalone word,
/// allowing a trailing plural/verb `s` (`commit`/`commits`) but NOT an arbitrary
/// suffix (`committed`/`commitment` do NOT count). `word` may contain a hyphen or
/// space (`force-push`, `force push`); the boundary is any non-alphanumeric.
fn vocab_word_present(text: &str, word: &str) -> bool {
    let bytes = text.as_bytes();
    let mut start = 0;
    while let Some(pos) = text[start..].find(word) {
        let idx = start + pos;
        let before_ok = idx == 0 || !bytes[idx - 1].is_ascii_alphanumeric();
        let mut after = idx + word.len();
        if bytes.get(after) == Some(&b's') {
            after += 1;
        }
        let after_ok = after >= bytes.len() || !bytes[after].is_ascii_alphanumeric();
        if before_ok && after_ok {
            return true;
        }
        start = idx + 1;
    }
    false
}

/// True iff `word` (already lower-cased target) is GLOSSED at least once in `text`: the real term
/// (optional trailing `s`, optional spaces) immediately followed by an opening `(` OR a `,` that
/// introduces a gloss clause. Both "force-push (overwrite the shared copy on GitHub)" and "force-push,
/// which overwrites the shared copy on GitHub" pass; a bare "force-push your changes" does not.
/// Accepting the comma form avoids regenerate churn on a perfectly clear gloss (reviewer nit) — the
/// guard is a backstop under the writer prompt, so leniency toward a real gloss is the safe direction.
fn vocab_word_glossed(text: &str, word: &str) -> bool {
    let bytes = text.as_bytes();
    let mut start = 0;
    while let Some(pos) = text[start..].find(word) {
        let idx = start + pos;
        let before_ok = idx == 0 || !bytes[idx - 1].is_ascii_alphanumeric();
        if before_ok {
            let mut j = idx + word.len();
            if bytes.get(j) == Some(&b's') {
                j += 1;
            }
            while bytes.get(j) == Some(&b' ') {
                j += 1;
            }
            match bytes.get(j) {
                // A parenthetical gloss always counts.
                Some(&b'(') => return true,
                // A comma-gloss counts ONLY if it introduces an EXPLANATORY
                // clause, not a list/sequence continuation ("force-push, and
                // reset the branch" is a list, not a gloss) — reviewer nit.
                Some(&b',') => {
                    let mut k = j + 1;
                    while bytes.get(k) == Some(&b' ') {
                        k += 1;
                    }
                    let ws = k;
                    while k < bytes.len() && bytes[k].is_ascii_alphabetic() {
                        k += 1;
                    }
                    let next = &text[ws..k];
                    const LIST_CONNECTORS: &[&str] =
                        &["and", "or", "then", "nor", "but", "plus", "also"];
                    if !next.is_empty() && !LIST_CONNECTORS.contains(&next) {
                        return true;
                    }
                }
                _ => {}
            }
        }
        start = idx + 1;
    }
    false
}

/// Reject a permission-card draft that breaks the vocabulary rule (content-bar
/// rule 5): a banned invented synonym, or a technical term used BARE with no
/// plain-English gloss anywhere in the card. Returns the precise regenerate hint,
/// or `None` when clean. Pure + deterministic, no LLM spend.
pub fn vocabulary_issue(prose: &CardProse) -> Option<String> {
    let lower = format!(
        "{} {} {} {}",
        prose.headline, prose.work_context, prose.why_gated, prose.the_other_side
    )
    .to_lowercase();
    // CONVERGENCE (fresh-20 card #15): report EVERY violation in ONE hint. A compound git command
    // legitimately mentions several technical terms; reporting them one-per-rejection burned one whole
    // regeneration per term and exhausted the loop. One complete hint lets a single regeneration fix all.
    let mut issues: Vec<String> = Vec::new();
    for banned in BANNED_INVENTED_SYNONYMS {
        if lower.contains(banned) {
            issues.push(format!(
                "the card invents the baby-word \"{banned}\" for a technical thing — use the \
                 REAL term with a short plain-English gloss in parentheses instead (e.g. \
                 \"commit (a saved version)\", \"force-push (overwrite the shared copy on GitHub)\")"
            ));
        }
    }
    for term in GLOSS_REQUIRED_TERMS {
        if vocab_word_present(&lower, term) && !vocab_word_glossed(&lower, term) {
            issues.push(format!(
                "the technical term \"{term}\" appears without a plain-English gloss — on first \
                 use write it as \"{term} (…)\" with a short plain-English explanation in \
                 parentheses so the reader learns the real word"
            ));
        }
    }
    // MEANING-LEVEL GLOSS (round-7): an acronym expansion is not a gloss — "CI (continuous integration)"
    // explains nothing. The gloss must say what the thing DOES.
    for expansion in BANNED_ACRONYM_EXPANSION_GLOSSES {
        if lower.contains(expansion) {
            issues.push(format!(
                "\"{expansion}\" merely expands the acronym, which explains nothing — gloss \
                 the term by what it DOES instead (e.g. \"CI (the automatic checks that run \
                 when code changes)\")"
            ));
        }
    }
    if issues.is_empty() {
        None
    } else {
        Some(issues.join("; ALSO: "))
    }
}

/// Insert ` (gloss)` immediately AFTER the first standalone occurrence of `word`
/// in `field` (case-insensitive; a trailing plural/verb `s` is treated as part
/// of the word so the gloss lands after it). Returns true iff it modified
/// `field`. Boundary rules mirror [`vocab_word_present`]: the match must be
/// bounded by a non-alphanumeric on both sides. Operates on the ORIGINAL bytes
/// (lexicon terms are ASCII) so the insert offset is always a valid char
/// boundary — the byte after an ASCII word is never mid-codepoint.
fn insert_gloss_after_first_occurrence(field: &mut String, word: &str, gloss: &str) -> bool {
    let needle = word.as_bytes();
    let n = needle.len();
    let hay = field.as_bytes();
    if n == 0 || hay.len() < n {
        return false;
    }
    let mut i = 0;
    while i + n <= hay.len() {
        let matches = hay[i..i + n]
            .iter()
            .zip(needle)
            .all(|(a, b)| a.eq_ignore_ascii_case(b));
        if matches {
            let before_ok = i == 0 || !hay[i - 1].is_ascii_alphanumeric();
            let mut after = i + n;
            if matches!(hay.get(after), Some(b's') | Some(b'S')) {
                after += 1;
            }
            let after_ok = after >= hay.len() || !hay[after].is_ascii_alphanumeric();
            if before_ok && after_ok {
                field.insert_str(after, &format!(" ({gloss})"));
                return true;
            }
        }
        i += 1;
    }
    false
}

/// AUTO-GLOSS KNOWN LEXICON TERMS (owner ruling). A card is no longer HARD-REJECTED when a
/// [`GLOSS_REQUIRED_TERMS`] term appears bare (unglossed) AND the shared
/// [`JARGON_LEXICON`](owlka_card_grader::JARGON_LEXICON) already knows its canonical gloss — that
/// wastes a whole regeneration and can kill an otherwise-good card. Instead, deterministically insert
/// the CANONICAL gloss after the term's first occurrence and continue. [`vocabulary_issue`] then sees
/// glossed text for that term and becomes a no-op, and because the inserted text is the EXACT
/// canonical string, the auto-glossed draft also satisfies the Sonnet grader (which grades jargon
/// against the SAME lexicon).
///
/// SCOPE — only terms that HAVE a lexicon gloss are auto-glossed. A
/// `GLOSS_REQUIRED_TERMS` entry with NO [`canonical_gloss`] (e.g. the space-form
/// "force push") is left bare, so `vocabulary_issue` STILL rejects it. The
/// [`BANNED_INVENTED_SYNONYMS`] and [`BANNED_ACRONYM_EXPANSION_GLOSSES`] checks
/// are untouched and remain hard rejects — this pass never fabricates or
/// launders those. Pure + deterministic, no LLM spend.
pub fn auto_gloss_known_terms(prose: &mut CardProse) {
    for &term in GLOSS_REQUIRED_TERMS {
        let gloss = match canonical_gloss(term) {
            Some(g) => g,
            None => continue, // no lexicon gloss ⇒ leave bare so vocabulary_issue still rejects
        };
        // Present-and-unglossed test over the WHOLE card — the identical surface
        // `vocabulary_issue` reads — recomputed each iteration so an earlier
        // insertion is reflected (and never double-glossed).
        let lower = format!(
            "{} {} {} {}",
            prose.headline, prose.work_context, prose.why_gated, prose.the_other_side
        )
        .to_lowercase();
        if !vocab_word_present(&lower, term) || vocab_word_glossed(&lower, term) {
            continue;
        }
        // Rewrite the first occurrence in the first field that contains it.
        for field in [
            &mut prose.headline,
            &mut prose.work_context,
            &mut prose.why_gated,
            &mut prose.the_other_side,
        ] {
            if insert_gloss_after_first_occurrence(field, term, gloss) {
                break;
            }
        }
    }
}

// ── NO-NAMES RULE (grading round 4) ──────────────────────────
//
// Names an assistant or a repository made up mean nothing to the reader, so describe the thing instead.
//
// Card PROSE must never lean on an identifier Claude / the repo invented — a
// project-folder name, branch name, script/file name, service name — as if the
// reader knows it. The prose DESCRIBES the thing in plain words ("the branch
// where the Windows version of the app is being prepared"); the identifier may
// appear at most ONCE, parenthetically, AFTER its description ("… the
// Windows-preparation branch (feat/windows-groundwork)"), when the reader might
// need it to tell similar things apart. This deterministic guard is the
// mechanical backstop under the writer/investigator prompts and the LLM grader
// bullet: it flags the clearly-mechanical identifier shapes; whether a
// DESCRIPTION is real (from investigation, not the name's words re-spelled) is
// the LLM layers' judgement.
//
// FACTS-FIRST RECONCILIATION (deterministic floors): the no-names rule NEVER
// deletes a deterministic fact. Floors keep naming their targets — but present
// them honestly as locations or names, not as assumed-known words: an absolute
// path is stated as a LOCATION ("the folder at /Users/…"), and a bare name is
// introduced AS a name ("a folder named “scratch_data”"). Both presentations
// are exempt below, which is exactly the seam that lets the floor builders
// carry every fact while writer drafts that lean on bare names are rejected.

/// Names a NON-TECHNICAL reader may genuinely already know (household/consumer
/// brands + the product's own name), plus hyphen/slash word shapes that are
/// plain English rather than invented identifiers. Matched case-insensitively
/// on the whole token (an optional trailing `s` is tolerated by the caller).
pub const KNOWN_NAME_ALLOWLIST: &[&str] = &[
    // Household names — fine as-is (the rule's explicit carve-out).
    "github", "testflight", "homebrew", "apple", "npm", "owlka", "macos",
    "icloud", "iphone", "ipad", "ios", "xcode", "claude",
    // Slash shapes that are plain English, never refs.
    "and/or", "yes/no", "on/off", "either/or", "approve/decline", "i/o", "n/a",
    // Hyphenated plain-English compounds cards legitimately use.
    "read-only", "dry-run", "force-push", "force-pushed", "force-pushes",
    "force-pushing", "force-with-lease", "try-out", "re-run", "re-runs",
    "non-technical", "built-in", "one-off", "sign-in", "log-in", "opt-in",
    "opt-out", "up-to-date", "double-check", "e-mail", "wi-fi",
    "plain-english", "so-called", "long-term", "short-term", "well-known",
    "e2e", "yes-or-no",
];

/// Code-file extensions that mark a bare token as a filename identifier.
const CODE_FILE_EXTENSIONS: &[&str] = &[
    ".py", ".sh", ".rs", ".js", ".ts", ".tsx", ".jsx", ".rb", ".go", ".swift",
    ".yml", ".yaml", ".toml", ".json", ".md", ".plist", ".sql", ".sqlite3",
    ".lock", ".zsh", ".bash", ".c", ".h", ".cpp", ".mm", ".kt", ".java",
];

/// A quotation of Claude's own words ("…the question “Should I delete the old
/// build folder now?”…") is REPORTING, not name-leaning: a double-quoted span
/// of at least this many words is skipped whole.
const QUOTATION_MIN_WORDS: usize = 3;

/// Characters treated as quote marks around a single-token identifier.
const QUOTE_CHARS: &[char] = &['\'', '"', '\u{201c}', '\u{201d}', '\u{2018}', '\u{2019}', '`'];

/// Blank out every parenthesised `(…)` span (the sanctioned at-most-once
/// identifier slot) and every DOUBLE-quoted span of [`QUOTATION_MIN_WORDS`]+
/// words (a quotation). Single quotes are deliberately NOT span-matched —
/// apostrophes ("don't", "the project's") would mis-pair; a single-quoted
/// single token is handled at token level instead.
///
/// BYTE-LENGTH PRESERVING, and that is load-bearing. A blanked character is replaced by AS MANY spaces
/// as it occupied bytes, so the result is byte-for-byte offset-aligned with `text` and a token span
/// found in the cleaned copy names the same bytes in the original. That is what lets the no-names
/// REPAIR pass ([`describe_bare_identifiers`]) splice a description into the real prose using spans
/// the GUARD found, instead of keeping a second tokeniser that could drift away from the guard's.
/// Pinned by `strip_name_exempt_spans_preserves_byte_offsets`.
fn strip_name_exempt_spans(text: &str) -> String {
    fn blank(out: &mut String, bytes: usize) {
        for _ in 0..bytes {
            out.push(' ');
        }
    }
    let mut out = String::with_capacity(text.len());
    let chars: Vec<char> = text.chars().collect();
    let mut i = 0;
    let mut paren_depth = 0usize;
    while i < chars.len() {
        let c = chars[i];
        if c == '(' {
            paren_depth += 1;
            blank(&mut out, c.len_utf8());
            i += 1;
            continue;
        }
        if c == ')' {
            paren_depth = paren_depth.saturating_sub(1);
            blank(&mut out, c.len_utf8());
            i += 1;
            continue;
        }
        if paren_depth > 0 {
            blank(&mut out, c.len_utf8());
            i += 1;
            continue;
        }
        if c == '"' || c == '\u{201c}' {
            let close = if c == '"' { '"' } else { '\u{201d}' };
            if let Some(end) = chars[i + 1..].iter().position(|&x| x == close) {
                let span: String = chars[i + 1..i + 1 + end].iter().collect();
                if span.split_whitespace().count() >= QUOTATION_MIN_WORDS {
                    // A real quotation — blank it whole.
                    let consumed: usize =
                        chars[i..i + end + 2].iter().map(|c| c.len_utf8()).sum();
                    blank(&mut out, consumed);
                    i += end + 2;
                    continue;
                }
            }
        }
        out.push(c);
        i += 1;
    }
    out
}

/// One word of a prose field, as the scanner sees it: the core with surrounding
/// punctuation/quotes stripped, plus whether it was individually quoted.
fn token_core(raw: &str) -> (String, bool) {
    let t = raw.trim_matches(|c: char| {
        c.is_whitespace() || matches!(c, '.' | ',' | ';' | ':' | '!' | '?' | '\u{2014}' | '\u{2013}')
    });
    let first_quoted = t.chars().next().is_some_and(|c| QUOTE_CHARS.contains(&c));
    let last_quoted = t.chars().last().is_some_and(|c| QUOTE_CHARS.contains(&c));
    let mut core = t.trim_matches(|c: char| QUOTE_CHARS.contains(&c)).to_string();
    // Possessive tail ("windows-groundwork's") — judge the name itself.
    for tail in ["'s", "\u{2019}s"] {
        if let Some(stripped) = core.strip_suffix(tail) {
            core = stripped.to_string();
            break;
        }
    }
    (core, first_quoted && last_quoted)
}

/// Web-address TLDs recognised by [`looks_like_web_address`]. Deliberately
/// EXCLUDES `sh`/`rs`/`py`/`md` — those collide with code-file extensions, and
/// a script filename must keep flagging.
const WEB_TLDS: &[&str] = &[
    "com", "org", "net", "io", "dev", "ai", "app", "co", "uk", "edu", "gov",
];

/// A download host / URL is a sanctioned card FACT (the computed pipe facts —
/// "the full download address" — are MANDATED on download-and-run cards, spec
/// seen twice). A token that reads as a web address never flags.
fn looks_like_web_address(lower: &str) -> bool {
    if lower.contains("://") || lower.starts_with("www.") {
        return true;
    }
    let host = lower.split('/').next().unwrap_or("");
    if !host.contains('.') {
        return false;
    }
    let tld = host.rsplit('.').next().unwrap_or("");
    WEB_TLDS.contains(&tld) && host.split('.').all(|seg| !seg.is_empty())
}

/// True when the lower-cased token is allowlisted (optional trailing `s`).
fn is_allowlisted_name(lower: &str) -> bool {
    KNOWN_NAME_ALLOWLIST.contains(&lower)
        || lower
            .strip_suffix('s')
            .is_some_and(|base| KNOWN_NAME_ALLOWLIST.contains(&base))
}

/// Git-ref prefix / branch-name words: a slash pair with one of these halves is
/// ref-shaped ("feat/…", "origin/main"), never a plain-English pairing.
const GIT_REF_PREFIX_WORDS: &[&str] = &[
    "feat", "fix", "feature", "chore", "docs", "test", "tests", "build", "ci",
    "perf", "style", "wip", "hotfix", "bugfix", "release", "origin", "upstream",
    "refs", "heads", "remotes", "head", "main", "master", "trunk", "develop",
    "dev",
];

/// A NATURAL-LANGUAGE slash pair ("admin/root", "link/email", "read/write") is
/// plain English, not an invented identifier — the fixed and/or-style allowlist
/// entries generalised (fresh-20 round-4 #12 "admin/root" / #16 "link/email"
/// were detector false positives, each burning a writer retry toward the
/// floor). Exempt when BOTH halves are short (≤ 6 chars) purely-alphabetic
/// words — no digits, no extensions, no further slashes — and NEITHER half is
/// a git-ref word, so "feat/windows-groundwork" and "origin/main" keep
/// flagging.
fn is_plain_english_slash_pair(lower: &str) -> bool {
    let Some((a, b)) = lower.split_once('/') else {
        return false;
    };
    let half_ok = |h: &str| {
        !h.is_empty()
            && h.len() <= 6
            && h.chars().all(|c| c.is_ascii_alphabetic())
            && !GIT_REF_PREFIX_WORDS.contains(&h)
    };
    half_ok(a) && half_ok(b)
}

/// One whitespace-delimited token of a prose field, as the no-names layers see
/// it: its byte span in the ORIGINAL field, its [`token_core`], and whether that
/// core was individually quoted.
struct IdToken {
    span: (usize, usize),
    core: String,
    quoted: bool,
}

/// Split a prose field into whitespace-delimited token runs, with the exempt
/// spans already blanked. Returns each run's BYTE SPAN INTO `field` alongside
/// its [`token_core`].
///
/// Shared by the no-names GUARD ([`collect_undescribed_identifiers`]) and the
/// no-names REPAIR ([`describe_bare_identifiers`]) precisely so the two cannot
/// disagree about what a token is: a repair that tokenised the prose its own
/// way would eventually splice a description over something the guard was not
/// even looking at, or miss one it was. Sound because
/// [`strip_name_exempt_spans`] is byte-length preserving and every blanked
/// character becomes a SPACE, so no run can straddle blanked bytes and
/// `field[start..end] == cleaned[start..end]` for every run.
fn identifier_token_runs(field: &str) -> Vec<IdToken> {
    let cleaned = strip_name_exempt_spans(field);
    debug_assert_eq!(
        cleaned.len(),
        field.len(),
        "strip_name_exempt_spans must preserve byte offsets"
    );
    let mut spans: Vec<(usize, usize)> = Vec::new();
    let mut start: Option<usize> = None;
    for (i, c) in cleaned.char_indices() {
        if c.is_whitespace() {
            if let Some(s) = start.take() {
                spans.push((s, i));
            }
        } else if start.is_none() {
            start = Some(i);
        }
    }
    if let Some(s) = start {
        spans.push((s, cleaned.len()));
    }
    spans
        .into_iter()
        .map(|(s, e)| {
            let (core, quoted) = token_core(&field[s..e]);
            IdToken { span: (s, e), core, quoted }
        })
        .collect()
}

/// Is token `idx` a BARE undescribed identifier? The no-names guard's exact
/// predicate, lifted out of the collector unchanged so the repair pass can ask
/// the identical question rather than approximate it.
fn identifier_is_bare(toks: &[IdToken], idx: usize) -> bool {
    let IdToken { core, quoted, .. } = &toks[idx];
    if core.is_empty() || !core.chars().any(|c| c.is_ascii_alphabetic()) {
        return false;
    }
    // A location fact: an absolute (or home-anchored) path is presented AS
    // a place on disk, which is self-describing — CLARITY-1 facts always
    // reach the card. ("the folder at /Users/… " is the floors' form.)
    if core.starts_with('/')
        || core.starts_with('~')
        || core.starts_with("$HOME")
        || core.starts_with("${HOME}")
    {
        return false;
    }
    let lower = core.to_lowercase();
    if is_allowlisted_name(&lower)
        || looks_like_web_address(&lower)
        || is_plain_english_slash_pair(&lower)
    {
        return false;
    }
    // "a folder named “scratch_data”" / "a branch called release-day" —
    // explicitly introduced AS a name, the floors' honest presentation.
    // The introducer carries through a name LIST ("those named “a_b” and
    // “c_d”"): walk back over earlier quoted names + list connectors.
    let mut j = idx;
    while j > 0 {
        j -= 1;
        let IdToken { core: prev_core, quoted: prev_quoted, .. } = &toks[j];
        let prev = prev_core.to_lowercase();
        if prev == "named" || prev == "called" {
            return false;
        }
        if *prev_quoted || prev == "and" || prev == "or" {
            continue;
        }
        break;
    }
    // BARE hyphen-only shapes ("windows-groundwork" unquoted) are
    // DELIBERATELY not flagged: they are syntactically indistinguishable
    // from plain English adjectival compounds ("a single-person app", "a
    // two-year-old folder"), and a false reject burns regenerations toward
    // the floor. The prompt + the LLM grader own that judgement half; the
    // mechanical guard flags only the unambiguous shapes below.
    if *quoted {
        // A quoted single token with identifier innards ('windows-groundwork',
        // “scratch_data”, `uploads.rs`) is the classic name presentation.
        core.contains(['-', '_', '/', '.'])
    } else {
        // Underscore / slash joins and code-file extensions are never
        // plain English.
        core.contains('_')
            || core.contains('/')
            || CODE_FILE_EXTENSIONS.iter().any(|ext| lower.ends_with(ext))
    }
}

/// Collect the undescribed-identifier offenders of ONE prose field into `out`.
fn collect_undescribed_identifiers(field: &str, out: &mut Vec<String>) {
    let toks = identifier_token_runs(field);
    for idx in 0..toks.len() {
        if identifier_is_bare(&toks, idx) && !out.contains(&toks[idx].core) {
            out.push(toks[idx].core.clone());
        }
    }
}

// ── NO-NAMES REPAIR — the whack-a-mole's actual fix (WAVE D) ─────
//
// WHAT WENT WRONG. card-quality-regen run 33003635270, scenario 1: the writer
// produced a draft with a bare `helper.py`, was rejected, regenerated a draft
// that fixed `helper.py` and introduced a bare `sandbox-repo`, was rejected,
// regenerated a draft that fixed THAT and introduced a bare `demo/test`. Three
// rounds, three different violations of ONE rule, budget spent, and the card
// shipped still carrying an undescribed name — which is what the harness's
// deterministic contract check then failed on.
//
// WHY THE EXISTING MACHINERY COULD NOT FIX IT. `convergent_hint` carries every
// EARLIER objection forward as must-stay-fixed, which stops a retry
// REINTRODUCING a violation already seen — it says nothing about a FRESH one
// appearing elsewhere in the same rewrite. #707 (3a3a4f5) added
// `RESCAN_WHOLE_DRAFT_RULE`, a prompt instruction to re-read the whole draft.
// That is a plea to a nondeterministic writer, and this is a class where the
// writer has to invent the permitted presentation itself each time. The rest
// of this crate does not work that way: a bare lexicon term is not pleaded
// about, it is REPAIRED (`auto_gloss_known_terms`) before any guard or grader
// sees the draft. This is the same move for the same reason.
//
// WHAT IT DOES. Every bare identifier the guard would reject is rewritten into
// the form the rule actually asks for and the deterministic FLOORS already
// use: a plain-words description, with the name introduced AS a name, once —
// `helper.py` → `a file named “helper.py”`. The guard then finds nothing (the
// "named"/"called" introducer is its own long-standing exemption), the round
// is not burned, and the reader is told what the thing is.
//
// IT DECLINES TWICE OVER, AND DECLINING IS ALWAYS SAFE — the token goes back
// to the guard exactly as it stands, which is the status quo.
//
//   1. It never GUESSES WHAT A THING IS. A description asserting something
//      nobody established is a fabricated fact on a card the owner approves
//      from, which is worse than the defect being fixed. EVIDENCE OUTRANKS
//      SHAPE: `build.rs` inside `rm -rf build.rs/` is a folder, whatever its
//      spelling says. Shape alone establishes only a FILE, from a file
//      extension; a slash establishes nothing (`wip/thing` is a line of work,
//      `example-org/the desktop app is a project on GitHub, neither is a place on
//      this Mac), so a slashed token without an extension is declined.
//
//   2. It never RENDERS INTO A SLOT THAT CANNOT TAKE ONE. "It opens the folder
//      helper.py" has no article to give and "both helper.py and main.py" has
//      no singular to agree with; a description forced into either produces
//      prose NO deterministic layer can catch downstream, which is strictly
//      worse than the reject it replaced.
//
// Partial repair, honestly bounded, beats a confident invention.

/// What the card tells the reader a thing IS.
///
/// `phrase` introduces it ("a {phrase} named …"); `short` names it again later
/// without repeating the name; `aliases` are the words a writer would have used
/// for the same thing, so the repair can spot and absorb the redundancy in "the
/// helper.py file" instead of producing "the file named “helper.py” file".
#[derive(Clone, Copy, PartialEq, Eq)]
struct IdNoun {
    phrase: &'static str,
    short: &'static str,
    aliases: &'static [&'static str],
}

const NOUN_FILE: IdNoun = IdNoun {
    phrase: "file",
    short: "file",
    // "script" is a KIND of file, so "the cleanup.sh script" is absorbed into
    // "the file named “cleanup.sh”" rather than colliding with it.
    aliases: &["file", "files", "script", "scripts"],
};
const NOUN_FOLDER: IdNoun = IdNoun {
    phrase: "folder",
    short: "folder",
    aliases: &["folder", "folders", "directory", "directories"],
};

/// Every noun this pass can emit — used to spot a DIFFERENT noun sitting in
/// front of an identifier ("the folder helper.py"), which is a shape the repair
/// declines rather than renders.
const ALL_ID_NOUNS: &[IdNoun] = &[NOUN_FILE, NOUN_FOLDER];

fn is_any_noun_alias(word: &str) -> bool {
    ALL_ID_NOUNS.iter().any(|n| n.aliases.contains(&word))
}

/// Determiners that agree with a SINGULAR count noun, so the repaired phrase
/// slots in behind them unchanged ("the file named …").
const SINGULAR_DETERMINERS: &[&str] = &[
    "the", "a", "an", "this", "that", "your", "our", "my", "its", "their", "no",
];

/// Plural and quantifier determiners. "both file named …" and "each file named
/// … copy" are what a naive article rule emits here, so these are DECLINED.
const QUANTIFIER_DETERMINERS: &[&str] = &[
    "both", "each", "every", "these", "those", "all", "some", "several", "many",
    "few", "one", "two", "any", "either", "neither",
];

/// Function words that can sit directly in front of a repaired noun phrase and
/// still read correctly with an article ("your unsaved edit to a file named …").
const SAFE_PRECEDING_FUNCTION_WORDS: &[&str] = &[
    "to", "in", "on", "at", "from", "into", "onto", "of", "for", "with",
    "within", "inside", "under", "over", "near", "beside", "and", "or", "but",
    "than", "like", "without", "about", "via", "through", "across", "against",
    "between", "after", "before", "upon",
];

/// Where a repaired phrase may go, decided from the token in front of it.
#[derive(Clone, Copy)]
enum IdSlot {
    /// "the file helper.py" — the sentence already supplies the noun.
    AfterSameNoun,
    /// "the helper.py file" — a singular determiner already fills the article.
    AfterDeterminer,
    /// "edit to helper.py" / "It deletes helper.py." — the phrase brings its own
    /// article, and capitalises when it opens a sentence.
    WithArticle { capitalise: bool },
}

/// DECIDE OR DECLINE. `None` means the repair refuses this position, which
/// returns the token to [`undescribed_identifier_issue`] unchanged — the status
/// quo, and safe. Rendering a description into a slot that cannot take one
/// produces prose no deterministic layer can catch afterwards, which is strictly
/// worse than the reject it replaced.
///
/// CLOSED SETS ONLY, AND THE DEFAULT IS DECLINE (third review). Every position this renders into is a
/// word from a fixed list in this file; there is no inference left. That is a deliberate deletion, not
/// an omission.
///
/// This function previously had a fifth branch that rendered behind a suspected
/// VERB, recognised by an `-s`/`-ed` ending. Word endings cannot separate a verb
/// from a participle, and three consecutive review rounds each fixed one leak
/// and shipped the next: the bare finite verb, then the participle modifier
/// ("removes **unused** helper.py"), then the modal and the clause-initial
/// window ("Claude wants to delete unused helper.py", where the look-back runs
/// off the start and credibility is granted by ABSENCE of evidence). The last
/// group is the commonest shape on the real surface, because an approval card
/// describes a PENDING action. A heuristic whose second fix carries the same
/// flaw as its first is machinery to delete rather than repair again.
///
/// WHAT IT COST, MEASURED RATHER THAN GUESSED: repairs of the form "It deletes
/// helper.py for good." are no longer made, and six tests were retargeted. It
/// cost nothing that matters — the failing run's own sentence is "your unsaved
/// edit TO helper.py", which enters through the function-word branch, so the
/// three-rounds-to-zero win never depended on the verb branch at all.
fn identifier_slot(prev_raw: Option<&str>, prevs: &[String], noun: IdNoun) -> Option<IdSlot> {
    let at = |i: usize| prevs.get(i).map(String::as_str).unwrap_or("");
    let prev = at(0);
    let Some(prev_raw) = prev_raw else {
        return Some(IdSlot::WithArticle { capitalise: true });
    };
    if prev_raw.ends_with(['.', '!', '?']) {
        return Some(IdSlot::WithArticle { capitalise: true });
    }
    if noun.aliases.contains(&prev) {
        return Some(IdSlot::AfterSameNoun);
    }
    if SINGULAR_DETERMINERS.contains(&prev) {
        return Some(IdSlot::AfterDeterminer);
    }
    // A COORDINATION INHERITS ITS HEAD. In "both helper.py and main.py" the
    // second item sits under the same quantifier as the first, so describing
    // only the reachable half produces "both helper.py and a file named …" —
    // which the first cut shipped. Look past the conjunction for the determiner
    // that governs the list, and decline the whole coordination when it cannot
    // take a singular.
    const COORDINATORS: &[&str] = &["and", "or", "but", "nor"];
    if COORDINATORS.contains(&prev)
        && prevs
            .iter()
            .skip(1)
            .take(4)
            .any(|w| QUANTIFIER_DETERMINERS.contains(&w.as_str()))
    {
        return None;
    }
    if SAFE_PRECEDING_FUNCTION_WORDS.contains(&prev) {
        return Some(IdSlot::WithArticle { capitalise: false });
    }
    // Everything else — a quantifier ("each helper.py copy"), a different noun
    // ("the folder helper.py"), an adjective, a verb, a modal — DECLINES.
    None
}

/// True when `lower` ends in one of the [`CODE_FILE_EXTENSIONS`].
fn has_code_extension(lower: &str) -> bool {
    CODE_FILE_EXTENSIONS.iter().any(|ext| lower.ends_with(ext))
}

/// The whitespace-delimited word of `hay` containing byte `at`.
fn enclosing_word(hay: &str, at: usize) -> &str {
    let start = hay[..at].rfind(char::is_whitespace).map_or(0, |i| i + 1);
    let end = hay[at..]
        .find(char::is_whitespace)
        .map_or(hay.len(), |i| at + i);
    &hay[start..end]
}

/// EVIDENCE, NOT GUESSWORK. A bare `kebab-case` / `snake_case` token has no
/// shape that says what it is, so the repair asks the ACTION the card is about
/// and the investigated FACTS it was written from. Exactly two things there
/// prove "folder", and nothing weaker is accepted:
///
///   * the token appears with a `/` directly after it — something is INSIDE it;
///   * the token is the last component of a `cd` argument — that command only
///     ever changes into a directory.
///
/// A match inside a WEB ADDRESS proves neither: every path segment of a URL is
/// followed by a `/` and none of them is a folder on this Mac, so any match
/// whose surrounding word reads as a web address is discarded. That test is
/// [`looks_like_web_address`], not a `://` search — `www.example.com/team-docs/`
/// and `get.example.com/x/` carry no scheme and are just as much not folders.
fn names_a_folder_in(token_lower: &str, evidence: &str) -> bool {
    if token_lower.is_empty() || !token_lower.is_ascii() {
        return false;
    }
    let hay = evidence.to_lowercase();
    let bytes = hay.as_bytes();
    let mut from = 0usize;
    while let Some(rel) = hay[from..].find(token_lower) {
        let s = from + rel;
        let e = s + token_lower.len();
        let before_ok = s == 0
            || !(bytes[s - 1].is_ascii_alphanumeric() || bytes[s - 1] == b'-' || bytes[s - 1] == b'_');
        if before_ok
            && bytes.get(e) == Some(&b'/')
            && !looks_like_web_address(enclosing_word(&hay, s))
        {
            return true;
        }
        from = e;
    }
    for (i, _) in hay.match_indices("cd ") {
        if i > 0 && bytes[i - 1].is_ascii_alphanumeric() {
            continue;
        }
        let arg = hay[i + 3..].split_whitespace().next().unwrap_or("");
        let arg = arg
            .trim_matches(|c| c == '"' || c == '\'')
            .trim_end_matches('/');
        if looks_like_web_address(arg) {
            continue;
        }
        if arg.rsplit('/').next() == Some(token_lower) {
            return true;
        }
    }
    false
}

/// The plain-English description for an offending identifier, or `None` when
/// nothing establishes what it is.
///
/// EVIDENCE OUTRANKS SHAPE, and the order of these two tests is the whole
/// reason why: `build.rs` in `rm -rf build.rs/` is a FOLDER, and an extension
/// test running first would call it a file on the strength of its own spelling
/// while the command says otherwise.
///
/// SHAPE ALONE DESCRIBES ONLY A FILE. An extension is a strong claim about one
/// thing and nothing else. A slash is not: `wip/thing` reads as a line of work
/// and `example-org/the desktop app reads as a project on GitHub, and neither is a
/// place on this Mac — so a slashed token with no file extension and no
/// evidence is DECLINED rather than guessed at.
fn identifier_noun(core: &str, evidence: &str) -> Option<IdNoun> {
    let lower = core.to_lowercase();
    if names_a_folder_in(&lower, evidence) {
        return Some(NOUN_FOLDER);
    }
    if has_code_extension(&lower) {
        return Some(NOUN_FILE);
    }
    None
}

/// Present `name` the way the floors do — introduced AS a name in curly quotes
/// — except when its own characters would render as markdown emphasis on the
/// phone, where backticks are used instead so `__pycache__` does not ship as
/// bold "pycache" (the same defect [`bare_emphasis_issue`] exists to catch).
fn quote_identifier(name: &str) -> String {
    if token_triggers_emphasis(name) {
        format!("`{name}`")
    } else {
        format!("\u{201c}{name}\u{201d}")
    }
}

/// Trailing sentence punctuation of a raw token run, kept when the run is
/// replaced ("helper.py," must not lose its comma).
fn run_trailing_punct(raw: &str) -> &str {
    let is_punct =
        |c: char| c.is_whitespace() || matches!(c, '.' | ',' | ';' | ':' | '!' | '?' | '\u{2014}' | '\u{2013}');
    let trimmed = raw.trim_matches(is_punct);
    match raw.find(trimmed) {
        Some(off) if !trimmed.is_empty() => &raw[off + trimmed.len()..],
        _ => "",
    }
}

/// Uppercase the first character of `s`.
fn capitalise_first(s: &str) -> String {
    let mut cs = s.chars();
    match cs.next() {
        Some(c) => c.to_uppercase().collect::<String>() + cs.as_str(),
        None => String::new(),
    }
}

/// REPAIR every bare identifier this card can honestly describe AND render
/// cleanly, in place.
///
/// `action` and `facts` are the card's own evidence base; see
/// [`names_a_folder_in`] for the only two things read out of them. Pure +
/// deterministic, no LLM spend. IDEMPOTENT: a repaired name sits behind a
/// "named" introducer, which [`identifier_is_bare`] already exempts, so a second
/// pass finds nothing to do.
///
/// TWO INDEPENDENT REASONS TO DECLINE, and declining is always safe because it
/// returns the token to [`undescribed_identifier_issue`] exactly as it stands:
/// nothing establishes what the thing IS ([`identifier_noun`]), or the position
/// cannot take a noun phrase ([`identifier_slot`]). This pass can only ever
/// convert a certain rejection into a described name; it can never launder one,
/// and it never emits prose no later layer could catch.
pub fn describe_bare_identifiers(prose: &mut CardProse, action: &str, facts: &str) {
    let evidence = format!("{action}\n{facts}");
    let fields = [
        prose.headline.clone(),
        prose.work_context.clone(),
        prose.why_gated.clone(),
        prose.the_other_side.clone(),
    ];
    // PASS 1 — decide across the WHOLE card, in reading order, so "first
    // mention" means first on the card and not first in some paragraph. Each
    // surviving candidate carries its finished replacement text.
    /// One decided rewrite: replace `field[start..end]` with `text`.
    struct Splice {
        field: usize,
        start: usize,
        end: usize,
        text: String,
    }
    let mut plan: Vec<Splice> = Vec::new();
    let mut named: Vec<String> = Vec::new();
    for (fi, field) in fields.iter().enumerate() {
        let toks = identifier_token_runs(field);
        for idx in 0..toks.len() {
            if !identifier_is_bare(&toks, idx) {
                continue;
            }
            let (start, end) = toks[idx].span;
            let raw = &field[start..end];
            // A possessive ("helper.py's edits") cannot be folded into the
            // "a file named …" form without mangling the sentence, so it is
            // left for the guard to reject exactly as it does today.
            if raw.contains("'s") || raw.contains("\u{2019}s") {
                continue;
            }
            let core = toks[idx].core.clone();
            let Some(noun) = identifier_noun(&core, &evidence) else {
                continue;
            };
            let prev_raw = idx
                .checked_sub(1)
                .map(|p| &field[toks[p].span.0..toks[p].span.1]);
            // The preceding words, NEAREST FIRST — enough of them to see the
            // determiner that governs a coordinated list.
            let prevs: Vec<String> = (0..idx.min(6))
                .map(|back| toks[idx - 1 - back].core.to_lowercase())
                .collect();
            let Some(slot) = identifier_slot(prev_raw, &prevs, noun) else {
                continue;
            };
            let first = !named.iter().any(|n| n == &core);
            // A NAME AT MOST ONCE. Any repeat mention of a token this card has
            // already introduced is DESCRIBED, never re-named — which also means
            // a repeat cannot use the after-the-same-noun slot ("the file file").
            let (body, article) = match (first, slot) {
                (true, IdSlot::AfterSameNoun) => (format!("named {}", quote_identifier(&core)), ""),
                (true, IdSlot::AfterDeterminer) => {
                    (format!("{} named {}", noun.phrase, quote_identifier(&core)), "")
                }
                (true, IdSlot::WithArticle { .. }) => {
                    (format!("{} named {}", noun.phrase, quote_identifier(&core)), "a ")
                }
                (false, IdSlot::AfterSameNoun) => continue,
                (false, IdSlot::AfterDeterminer) => (noun.short.to_string(), ""),
                (false, IdSlot::WithArticle { .. }) => (noun.short.to_string(), "the "),
            };
            // "the helper.py file" → absorb the redundant trailing noun so the
            // repair reads "the file named “helper.py”", not "… file".
            // THE MIRROR OF THE BACKWARDS RULE. A noun belonging to a DIFFERENT
            // kind of thing sitting directly after the identifier makes the
            // identifier its modifier, so the phrase the repair would build
            // belongs to that noun and not to the name. Decline.
            let next_is_the_noun = toks
                .get(idx + 1)
                .map(|t| noun.aliases.contains(&t.core.to_lowercase().as_str()))
                .unwrap_or(false);
            // THE TOKEN THAT WILL FOLLOW THE PHRASE, which is NOT always
            // `idx + 1`: an absorbed alias moves it to `idx + 2`. Checking only
            // `idx + 1` let the absorption path walk straight past this rule and
            // emit "the file named “helper.py” directory" — a card calling a
            // thing a directory one clause after establishing it is a file,
            // which is a FALSE DESCRIPTION reaching the reader, not a clumsy
            // one. (Nothing to do with the `script` alias; it reproduced with
            // plain `file`.)
            let follower = toks
                .get(if next_is_the_noun { idx + 2 } else { idx + 1 })
                .map(|t| t.core.to_lowercase());
            if follower.as_deref().is_some_and(is_any_noun_alias) {
                continue;
            }
            let (cut_end, tail) = if next_is_the_noun {
                let (s2, e2) = toks[idx + 1].span;
                (e2, run_trailing_punct(&field[s2..e2]).to_string())
            } else {
                (end, run_trailing_punct(raw).to_string())
            };
            let mut text = format!("{article}{body}{tail}");
            if matches!(slot, IdSlot::WithArticle { capitalise: true }) {
                text = capitalise_first(&text);
            }
            if first {
                named.push(core);
            }
            plan.push(Splice { field: fi, start, end: cut_end, text });
        }
    }
    if plan.is_empty() {
        return;
    }
    // PASS 2 — splice, per field, from the LAST span backwards so earlier spans
    // stay valid.
    let out: [&mut String; 4] = [
        &mut prose.headline,
        &mut prose.work_context,
        &mut prose.why_gated,
        &mut prose.the_other_side,
    ];
    for (fi, target) in out.into_iter().enumerate() {
        let mut mine: Vec<&Splice> = plan.iter().filter(|r| r.field == fi).collect();
        mine.sort_by_key(|r| std::cmp::Reverse(r.start));
        for sp in mine {
            target.replace_range(sp.start..sp.end, &sp.text);
        }
    }
}

/// Reject prose that leans on a quoted or path-derived identifier — a
/// project/branch/file/script/service name Claude or the repo invented — with
/// no adjacent description (practically: outside parentheses and not introduced
/// by "named"/"called"). ALL offenders are reported in ONE combined hint
/// (convergence — one regeneration fixes everything). `None` when clean.
/// Pure + deterministic, no LLM spend.
/// A PULL REQUEST, ISSUE OR BRANCH NAMED ONLY BY ITS NUMBER.
///
/// # The rule and where it came from
///
/// A card that opens by naming a pull request by number says nothing about the business problem or outcome,
/// and the reader cannot tell what the number means: always describe a pull request where it is named.
///
/// This is the same shape as [`undescribed_identifier_issue`] — an internal
/// name presented as if the reader knew it — with one difference that makes it
/// mechanically decidable where the name case is not: a reference number has a
/// fixed form. `#350`, `an earlier change` and `owner/repo#350` are all forbidden BARE;
/// the number is fine as a LOCATOR in brackets after a description, which is
/// exactly the shape the no-names rule already asks for.
///
/// So the test is positional, not semantic: **the reference must be inside
/// parentheses.** That is a structure, and structures survive; "describe it
/// properly" is a content rule, and content rules lose.
///
/// Scoped to a `#` followed by 1-6 digits, which is what a GitHub reference
/// looks like, AND to the WORD forms of the same thing ("PR 599", "pull request
/// 599"). A `#` followed by anything else (a colour, an anchor, a shell
/// comment) is untouched.
///
/// # The two holes this guard had, found on the owner's cards
///
/// He graded a card carrying *"reviewing a change to the desktop app (labelled
/// PR 599) … doing the same for a related change (PR 417) first"* as *"lists
/// multiple PRs with no explanation of what they are"*. The guard did not fire,
/// for two INDEPENDENT reasons, either one of which was sufficient — worth
/// stating because widening the shape is the obvious move and on its own it
/// would have left that card shipping unchanged.
///
/// **Hole 1 — the shape.** [`collect_bare_references`] only ever looked at `#`.
/// "PR 599" carries none, so nothing matched. The guard was built from the
/// `#350` card and pinned to that card's literal spelling.
///
/// **Hole 2 — the bracket exemption is a proxy.** Bracketing was taken to imply
/// a description in front of it. Both references here were already bracketed,
/// and what preceded them was *"a change to the desktop app"* and *"a related
/// change"* — structurally present, semantically empty. The card satisfied the
/// structure and failed the intent.
///
/// # Where the line between the tiers is drawn
///
/// **This guard now asks whether a description EXISTS. It does not ask whether
/// the description is any good** — that is semantics, and it belongs to the
/// judging tier's "good enough to act on?" question, which already states it
/// (`owlka-card-grader`'s ALSO ANSWER NO block: *"Judge what the reader ends up
/// knowing"*). Do NOT grow a contentfulness heuristic here: a deterministic
/// guard that tries to score prose over-fires, and this one sits in the SAFETY
/// vector where every draft tripping it ships the honest failure card instead.
///
/// So the bar is [`MIN_DESCRIPTION_WORDS`] words before the bracket — enough to
/// mean "somebody wrote a description", never enough to mean "it is a good one".
/// "a change to the desktop app (PR 599)" PASSES here and is the grader's to
/// refuse; "(PR 599)" and "see (PR 599)" do not.
///
/// # Why `issue` is deliberately NOT a word form
///
/// "PR" and "pull request" have no ordinary-English reading, so matching them
/// cannot over-fire. "issue" does — *"issue 3 commands"* is a count, not a
/// reference — and a false positive here is not cheap: this is a SAFETY-class
/// filter applied at RETENTION, so over-firing on all three drafts replaces a
/// good card with the assessment-failed one. `issue #42` is still caught by the
/// `#` arm, and a bare "issue 42" is left to the judging tier.
pub fn bare_reference_issue(prose: &CardProse) -> Option<String> {
    let mut offenders: Vec<String> = Vec::new();
    for field in [
        prose.headline.as_str(),
        prose.work_context.as_str(),
        prose.why_gated.as_str(),
        prose.the_other_side.as_str(),
    ] {
        collect_bare_references(field, &mut offenders);
    }
    if offenders.is_empty() {
        return None;
    }
    offenders.dedup();
    let shown = offenders.iter().map(|o| format!("\"{o}\"")).collect::<Vec<_>>().join(", ");
    Some(format!(
        "the card names a pull request, issue or branch by its NUMBER alone ({shown}). A \
         number means nothing to the reader — say what the thing IS, in outcome terms, and \
         put the number in brackets after it (\"the record of which version to roll back \
         to (#350)\"). The number is a locator, never the name"
    ))
}

/// Word forms that name a pull request without a `#`. Lowercase; matched
/// ASCII-case-insensitively at a word boundary. Longest first, so "pull request
/// 599" is reported whole rather than as "pr"-less digits.
///
/// See [`bare_reference_issue`] for why "issue" is not on this list.
const REFERENCE_WORDS: &[&str] = &["pull requests", "pull request", "prs", "pr"];

/// How many words must precede a bracketed reference for a description to be
/// deemed to EXIST. Two, because one ("see", "backup", "a") is a label rather
/// than a description, and because any higher bar starts judging how GOOD the
/// description is — which is the judging tier's job, not this one's.
const MIN_DESCRIPTION_WORDS: usize = 2;

/// Byte spans of every pull-request/issue reference on `line`, in order and
/// non-overlapping. Two shapes: the `#NNN` form, and the WORD form ("PR 599",
/// "pull request #599"). A span starts at the word when there is one, so the
/// offender a hint quotes back reads the way the card wrote it.
fn reference_spans(line: &str) -> Vec<(usize, usize)> {
    let bytes = line.as_bytes();
    // Digits at `k`, 1-6 of them: the end of the run, or `None`.
    let digits_end = |k: usize| -> Option<usize> {
        let mut j = k;
        while j < bytes.len() && bytes[j].is_ascii_digit() {
            j += 1;
        }
        match j - k {
            1..=6 => Some(j),
            _ => None,
        }
    };
    let mut spans: Vec<(usize, usize)> = Vec::new();
    let mut i = 0usize;
    'scan: while i < bytes.len() {
        // ── WORD FORM: a reference word, optional separator, optional `#` ──
        let at_word_start = i == 0 || !bytes[i - 1].is_ascii_alphanumeric();
        if at_word_start {
            for w in REFERENCE_WORDS {
                let end = i + w.len();
                if end > bytes.len() || !bytes[i..end].eq_ignore_ascii_case(w.as_bytes()) {
                    continue;
                }
                // The word must END here too — "prospect 5" is not "pr". Digits
                // are allowed to follow directly, because "PR599" is one of the
                // spellings ("prospect" is stopped by the LETTER after "pr").
                if end < bytes.len() && bytes[end].is_ascii_alphabetic() {
                    continue;
                }
                let mut k = end;
                while k < bytes.len() && matches!(bytes[k], b' ' | b'-' | b'\t') {
                    k += 1;
                }
                if k < bytes.len() && bytes[k] == b'#' {
                    k += 1;
                }
                if let Some(j) = digits_end(k) {
                    spans.push((i, j));
                    i = j;
                    continue 'scan;
                }
            }
        }
        // ── `#NNN` FORM ────────────────────────────────────────────────────
        // A `#` glued to the end of a word is part of a longer token
        // (the desktop app#350`); it is still a reference, so only the
        // description test below decides.
        if bytes[i] == b'#' {
            if let Some(j) = digits_end(i + 1) {
                spans.push((i, j));
                i = j;
                continue;
            }
        }
        i += 1;
    }
    spans
}

/// The byte offset of the `(` that encloses `start..end` as a bracketed aside,
/// or `None` when the reference is not inside one.
///
/// "Enclosed" is judged by scanning backwards to the nearest unmatched `(` on
/// the same line, and the bracket must actually CLOSE after the reference — an
/// unclosed `(` earlier in the line is not an aside.
fn enclosing_bracket(line: &str, start: usize, end: usize) -> Option<usize> {
    let bytes = line.as_bytes();
    let mut depth = 0i32;
    let mut open: Option<usize> = None;
    for (k, &c) in bytes[..start].iter().enumerate().rev() {
        match c {
            b')' => depth += 1,
            b'(' => {
                if depth == 0 {
                    open = Some(k);
                    break;
                }
                depth -= 1;
            }
            _ => {}
        }
    }
    let open = open?;
    line[end..].contains(')').then_some(open)
}

/// Every reference in `text` that is NOT presented as a locator after a
/// description — i.e. not bracketed at all, or bracketed with nothing in front
/// of the bracket for it to be an aside TO.
///
/// The second half is [`bare_reference_issue`]'s hole 2. This asks only whether
/// a description EXISTS; whether it says anything is the judging tier's.
fn collect_bare_references(text: &str, out: &mut Vec<String>) {
    for line in text.lines() {
        for (start, end) in reference_spans(line) {
            let described = enclosing_bracket(line, start, end).is_some_and(|open| {
                line[..open]
                    .split(|c: char| !c.is_alphanumeric())
                    .filter(|w| w.chars().any(|c| c.is_alphabetic()))
                    .count()
                    >= MIN_DESCRIPTION_WORDS
            });
            if !described {
                out.push(line[start..end].to_string());
            }
        }
    }
}

pub fn undescribed_identifier_issue(prose: &CardProse) -> Option<String> {
    let mut offenders: Vec<String> = Vec::new();
    for field in [
        prose.headline.as_str(),
        prose.work_context.as_str(),
        prose.why_gated.as_str(),
        prose.the_other_side.as_str(),
    ] {
        collect_undescribed_identifiers(field, &mut offenders);
    }
    if offenders.is_empty() {
        return None;
    }
    const SHOWN_CAP: usize = 4;
    let extra = offenders.len().saturating_sub(SHOWN_CAP);
    let mut shown = offenders
        .iter()
        .take(SHOWN_CAP)
        .map(|o| format!("\"{o}\""))
        .collect::<Vec<_>>()
        .join(", ");
    if extra > 0 {
        shown.push_str(&format!(" and {extra} more"));
    }
    Some(format!(
        "the card leans on internal name(s) the reader has never seen ({shown}) as if they \
         were known — Claude or the project invented those names. DESCRIBE what each thing \
         actually is in plain words instead (e.g. \"the branch where the Windows version of \
         the app is being prepared\", \"the folder holding the app's desktop code\"), and \
         give a name at most ONCE, in parentheses right after its description, only when it \
         is needed to tell similar things apart"
    ))
}

/// THE DETERMINISTIC CARD CONTRACT — every check a SHIPPED writer card must
/// pass, as ONE list shared by production and the card-quality regen gate.
///
/// # Why this exists
///
/// The regen gate (`owlka-approval-pipeline/examples/card_quality_regen.rs`
/// `check_contract`) failed PRs #939 and #942 on a decision card that leaned on
/// a bare "old_report.py". The draft HAD been rejected by the same
/// [`undescribed_identifier_issue`] inside the writer loop — but that objection
/// was classed SUBSTANCE, so the rejected draft stayed a ranking candidate, the
/// ranker picked it ("draft 3 of 3 chosen and judged good enough to act on"),
/// and [`finish_by_ranking`] shipped it. A deterministic check that the writer
/// runs, and the gate runs, but the SHIP decision ignores, is a contract that
/// production does not keep.
///
/// Both writer loops now call this at RETENTION and mark a failing draft
/// `disqualified`, exactly like a SAFETY-class objection, so it is never offered
/// to the ranker and — crucially — never reaches the ranker-UNAVAILABLE path,
/// which ships `eligible[last]` with no judgement at all (the same argument
/// the approval spec makes for `bare_reference_issue`). It passes the spec's own
/// general test: a card naming things the reader has never seen leaves them
/// unable to tell what it acts on.
///
/// The regen gate calls this same function, so the two lists cannot drift.
/// Each entry is labelled as the gate prints it.
///
/// Deliberately NOT here: `reversibility_overclaim_issue`, which needs the raw
/// command and is already SAFETY on the permission path via the permission
/// card writer's guard; and the loops' softer SUBSTANCE checks (emphasis,
/// vocabulary, repetition), which are the ranker's to weigh and are not part of
/// the regen contract.
pub fn card_contract_issues(prose: &CardProse) -> Vec<String> {
    let mut fails = Vec::new();
    if prose.work_context.trim().is_empty() {
        fails.push("card has an empty paragraph (work_context)".to_string());
    }
    if let Some(h) = word_budget_issue(prose) {
        fails.push(format!("word budget: {h}"));
    }
    if let Some(h) = banned_boilerplate(prose) {
        fails.push(format!("banned boilerplate/closer: {h}"));
    }
    if let Some(h) = unresolved_hedge_issue(prose) {
        fails.push(format!("unresolved hedge: {h}"));
    }
    if let Some(h) = conditional_hedge_issue(prose) {
        fails.push(format!("conditional hedge: {h}"));
    }
    if let Some(h) = undescribed_identifier_issue(prose) {
        fails.push(format!("undescribed identifier: {h}"));
    }
    fails
}

// ── PERMISSION VERDICT SENTENCE — RETIRED (card-writer-rubric-rewrite)
//
// The mandated "Safe to approve: …" closing verdict (content-bar rule 3) is GONE. The user graded the
// resulting padded, same-shape ending as "rubbish … excessive and too long"; cards are now ADAPTIVE,
// so a clearly reversible action carries no verdict paragraph at all. The `PERMISSION_VERDICT_STEMS`
// const, `sentence_opens_verdict`, and `permission_verdict_issue` were removed; the permission-card
// writer no longer passes a verdict guard.


// ── QUESTION-AUTHORITATIVE PROSE GUARD ──────────────────────────
//
// Live failure a real ask: a decision card for
// "Should approval cards be answerable on the Mac's screen too?" shipped with
// CORRECT options but prose written entirely about a DIFFERENT subject
// (fix-vs-skip-list two test warnings — a topic from the session's task list).
// The root cause was an upstream wrong-question scrape, but the writer seam had
// NO defence: nothing checked that the prose is actually ABOUT the question.
// This deterministic guard is that defence — the question text is AUTHORITATIVE
// and the graded surface (headline + work_context) must share at least one of
// its key terms, or the draft is rejected with a precise regenerate hint (same
// seam + same FAIL semantics as the anti-boilerplate guard).

/// Words too generic to anchor a question topic (prompt chrome vocabulary +
/// bare auxiliaries). A question whose content words are ALL in this set (e.g.
/// "Do you want to proceed?") produces NO anchors and the guard is inert —
/// generic prompts legitimately yield prose that paraphrases them away.
const QUESTION_STOPWORDS: &[&str] = &[
    "should", "would", "could", "want", "wants", "does", "this", "that", "these",
    "those", "there", "here", "have", "been", "being", "will", "shall", "with",
    "from", "into", "what", "when", "where", "which", "your", "yours", "they",
    "them", "than", "then", "please", "proceed", "continue", "choose", "pick",
    "select", "option", "options", "question", "questions", "claude", "about",
    "also", "still", "just", "like", "make", "made", "need", "needs", "going",
];

/// Lowercased alphanumeric words of `s` (punctuation split), length ≥ 4.
fn content_words(s: &str) -> Vec<String> {
    s.to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| w.chars().count() >= 4)
        .filter(|w| !QUESTION_STOPWORDS.contains(w))
        .map(|w| w.to_string())
        .collect()
}

/// Tolerant stem match: two words share a prefix of ≥ 4 chars ("answerable" ~
/// "answering", "cards" ~ "card"). Deterministic, no NLP dep.
fn words_stem_match(a: &str, b: &str) -> bool {
    let n = 4;
    if a.chars().count() < n || b.chars().count() < n {
        return a == b;
    }
    let ap: String = a.chars().take(n).collect();
    let bp: String = b.chars().take(n).collect();
    ap == bp
}

/// The question-authoritative verdict: `Some(reject-reason)` when `question`
/// carries topic anchors (≥ 1 non-stopword content word) and the draft's graded
/// surface (headline + work_context) shares NONE of them — the prose is about
/// something else. `None` when the prose matches, or when the question is
/// empty/generic (guard inert). Pure + deterministic; the reason doubles as a
/// precise regenerate hint.
pub fn question_prose_mismatch(
    question: &str,
    headline: &str,
    work_context: &str,
) -> Option<String> {
    let anchors = content_words(question);
    if anchors.is_empty() {
        return None;
    }
    let prose_words = content_words(&format!("{headline} {work_context}"));
    let matched = anchors
        .iter()
        .filter(|a| prose_words.iter().any(|p| words_stem_match(a, p)))
        .count();
    if matched == 0 {
        return Some(format!(
            "the card prose is not about the question it answers — the question is \
             \u{201c}{}\u{201d} but neither the headline nor the body mentions any of its \
             key terms ({}); rewrite the card so it is unmistakably about THIS question",
            snippet(question.trim()),
            anchors.join(", ")
        ));
    }
    None
}


pub fn native_headline_is_garbled(headline: &str) -> bool {
    let h = headline.trim();
    if h.is_empty() {
        // Empty is handled as not-concrete elsewhere; not a "garble" per se.
        return false;
    }
    // 1) First token is a path fragment → the scrape began mid-path.
    if let Some(first) = h.split_whitespace().next() {
        if first.contains('/') {
            return true;
        }
    }
    // 2) Shell control / substitution operators — command chrome, never a question. (` | ` requires the
    //    spaces so a legitimate "yes/no | maybe" style is not caught, though native questions never
    //    contain a bare pipe.) LOW-nit (spec review): this list is deliberately conservative; if a REAL
    //    Claude Code question ever trips one of these operators, trim the offending entry here rather
    //    than loosening the whole detector — the per-operator list is the single place to tune false
    //    positives.
    for op in ["&&", "||", " | ", "; ", "$(", "${", "`"] {
        if h.contains(op) {
            return true;
        }
    }
    // 3) A `--long-flag` token — a raw command argument, never question prose.
    if h.split_whitespace().any(|t| {
        let t = t.trim_end_matches(['?', '.', '!', ',']);
        t.len() > 2 && t.starts_with("--") && t[2..].starts_with(|c: char| c.is_ascii_alphabetic())
    }) {
        return true;
    }
    false
}

pub fn native_card_names_concrete_target(headline: &str) -> bool {
    let h = headline.trim();
    if h.is_empty() {
        return false;
    }
    if h.eq_ignore_ascii_case("Claude needs your decision to continue") {
        return false;
    }
    // CARD-5 extension: a garbled/truncated raw-command scrape names no real target — refuse (the
    // bypass-permissions incident headline).
    if native_headline_is_garbled(h) {
        return false;
    }
    // Mid-truncated scrape: "…"-terminated text (with or without the prose
    // builder's restored trailing "?").
    let sans_q = h.trim_end_matches('?').trim_end();
    if sans_q.ends_with('\u{2026}') || sans_q.ends_with("...") {
        return false;
    }
    // THE POSITIVE TEST: stop asking only "is this obviously rubbish?" and require the headline to
    // actually LOOK like a sentence about an action. See `native_headline_is_action_sentence` for why the
    // blacklist approach kept losing.
    native_headline_is_action_sentence(h)
}

/// Is this headline a SENTENCE ABOUT AN ACTION — the only thing a card headline
/// is allowed to be?
///
/// WHY THIS IS A POSITIVE TEST (production-readiness audit §5.5). Every guard before this one was a
/// BLACKLIST: `native_headline_is_garbled` enumerates shell operators, the glyph check enumerated
/// seventeen specific codepoints, the truncation check enumerates two ellipsis spellings. Blacklists
/// lose. The audit pulled these REAL headlines out of the live store, every one of which passed all
/// three:
///
///   * `"Select login method:?"` — a TUI menu label. The scraped "question" ended
///     in a colon and the prose builder appended `?` to it, producing `:?`.
///   * `"✻ Waiting for 6 background agents to finish"` — a SPINNER line, scraped
///     as a question. `✻` is U+273B; the enumerated glyph list has seventeen
///     entries and that is not one of them.
///   * `"Starting new login following — do you want to proceed?"` — the
///     `{subject} — {generic ask}?` composite that `native_prompt_prose_with_facts`
///     builds when the question is generic, with an arbitrary transcript line
///     borrowed as the subject.
///
/// One of that class, `"Let Claude skip asking permission from now on"`, was
/// APPROVED from a garbled face. That is a safety failure, not a cosmetic one:
/// standing permission was granted off a headline nobody could read.
///
/// So the rules below are STRUCTURAL and CATEGORY-based, never enumerations:
///  1. It must OPEN like prose — first character alphanumeric or an opening
///     quote/bracket. Any symbol lead (`✻ ● ◻ ⏺ ❯ │ ▸ …`, present or future) is
///     TUI chrome by category, so the seventeen-codepoint list is retired.
///  2. It must be MORE THAN ONE WORD. A single token is a fragment or a label.
///  3. It must carry NO control characters. (A `\b` written through a heredoc became a literal 0x08 in
///     this very crate and no test saw it.)
///  4. Stripping ONE trailing `?`, it must not end on dangling punctuation
///     (`: ; , - — / ( [ =`). A scrape that stops on a colon is a menu prompt or
///     a key with its value cut off; the prose builder's appended `?` cannot turn
///     it into a question.
///  5. If it IS the `{subject} — {generic ask}?` composite, the borrowed subject
///     must not be a PROGRESS CLAUSE (a gerund-initial "Starting new login
///     following", "Waiting for the build") — those are transcript status lines,
///     never the dialog header the composite was designed to borrow.
///
/// RULE 5 IS DELIBERATELY NARROW, and the first attempt at it was too wide. It
/// originally required the subject to POSITIVELY look like a dialog header (one
/// identifier token, or a `key: value` line). That refused eleven existing
/// native_prompt tests whose fixture subject is the prose string "Test dialog
/// header" — and the harm from over-refusing is worse than the defect: a refused
/// mint means NO CARD for a real native prompt, so the prompt sits unanswered.
/// Requiring the ABSENCE of a progress clause instead catches the live specimen
/// (all four occurrences were the `claude` login flow) without gating on a
/// positive shape that real headers may not match.
///
/// WHAT RULE 5 THEREFORE DOES NOT CLOSE, stated rather than glossed: a composite
/// whose subject is ordinary non-gerund transcript prose ("Let me check the
/// current state — do you want to proceed?") still mints. Closing that needs the
/// composite to stop borrowing arbitrary context lines at source, in
/// `native_prompt_prose_with_facts`, which is a change to what the card SAYS and
/// wants its own before/after on a real capture rather than a fixture.
///
/// A refusal means NO CARD IS MINTED AT ALL. That is the right outcome: a native
/// prompt Owlka cannot describe is one the customer cannot judge, and the agent
/// is not blocked by it (Pipeline B only sees prompts that bypassed the gate).
pub fn native_headline_is_action_sentence(headline: &str) -> bool {
    let h = headline.trim();
    if h.is_empty() {
        return false;
    }
    // 3. No control characters anywhere (TAB included — a real question has none).
    if h.chars().any(|c| c.is_control()) {
        return false;
    }
    // 1. Opens like prose, by CATEGORY.
    match h.chars().next() {
        Some(c) if c.is_alphanumeric() => {}
        Some('"') | Some('\'') | Some('\u{201c}') | Some('(') | Some('[') => {}
        _ => return false,
    }
    // 2. More than one word.
    if h.split_whitespace().count() < 2 {
        return false;
    }
    // 4. No dangling punctuation once the (possibly appended) `?` is stripped.
    let core = h.strip_suffix('?').unwrap_or(h).trim_end();
    if core
        .chars()
        .last()
        .map(|c| matches!(c, ':' | ';' | ',' | '-' | '\u{2014}' | '\u{2013}' | '/' | '(' | '[' | '='))
        .unwrap_or(true)
    {
        return false;
    }
    // 5. The generic-ask composite must not have borrowed a PROGRESS CLAUSE.
    if let Some((subject, ask)) = core.rsplit_once(" \u{2014} ") {
        if native_question_is_generic(ask) && subject_is_a_progress_clause(subject.trim()) {
            return false;
        }
    }
    true
}

/// Do these STAKES contradict the RESOLVED ACTION about whether anything changes?
///
/// THE LIVE CARD (ask `3f86f99d`, answered). The row carried: headline / resolved action: "Counting
///   entries in the approval log (this is
///                                not an override change)"
///   investigator_stakes:        "arming or changing Owlka's owner break-glass
///                                override — only the owner does this, from a
///                                plain terminal"
/// The command was a read-only count of an audit log. The stakes line describes
/// ARMING THE OWNER BREAK-GLASS OVERRIDE — the single most dangerous action in the
/// product, and not what the command does.
///
/// WHERE THE FALSE LINE COMES FROM (verified, not assumed). It is the CLASSIFIER
/// RULE'S OWN DESCRIPTION, verbatim: `owlka-classifier::classifier` returns
/// `Verdict::new_safety_net(Tier::T4, "arming or changing Owlka's owner
/// break-glass override — …")` whenever `is_owner_override_write` matches, and
/// that `reason` becomes the computed stakes. The command merely MENTIONED the
/// override path. So the stakes describe THE RULE THAT MATCHED, not THIS ACTION —
/// the same "mention treated as action" shape as the 18 cards headlined "Change a
/// file that controls Owlka's safety checks" for commands that changed nothing.
///
/// WHAT THIS FIXES, AND WHAT IT DELIBERATELY DOES NOT. Scope check first: these
/// `investigator_*` fields are LOCAL-ONLY — `envelope_from_record` builds the
/// customer-facing card from `headline` / `work_context` / `why_gated` and drops
/// the rest, so this line never reached the phone. The harm is therefore NOT "the
/// card said two contradictory things to the owner"; it is that the CARD WRITER
/// was briefed with a false fact about the action, which is how an alarming, wrong
/// card gets written. So this predicate guards the writer's INPUT.
///
/// The ROOT cause is the classifier matching a read-only command as a write. That
/// is the owner's SAFETY POSTURE (audit §5.3, explicitly reserved for his
/// decision) and is NOT changed here. The card is still raised; only the false
/// brief line is withheld.
///
/// STRUCTURAL, not a phrase list: the action must positively assert READ-ONLINESS
/// (a read verb, or an explicit no-change parenthetical), and the stakes must
/// positively assert a MUTATION (a change verb). Both sides required, so an
/// ordinary mutating action with mutating stakes is untouched.
pub fn stakes_contradict_action(resolved_action: &str, stakes: &str) -> bool {
    let action = resolved_action.trim().to_lowercase();
    let stakes_l = stakes.trim().to_lowercase();
    if action.is_empty() || stakes_l.is_empty() {
        return false;
    }
    // The action positively claims nothing changes.
    const READ_ONLY_CLAIMS: &[&str] = &[
        "read-only",
        "read only",
        "nothing changed",
        "nothing changes",
        "no changes",
        "no change",
        "this is not a",
        "does not change",
        "without changing",
    ];
    const READ_LEADS: &[&str] =
        &["count", "counting", "read ", "reading", "look up", "looking up", "check ", "checking", "list ", "listing", "inspect", "show "];
    let action_is_read = READ_ONLY_CLAIMS.iter().any(|c| action.contains(c))
        || READ_LEADS.iter().any(|c| action.starts_with(c));
    if !action_is_read {
        return false;
    }
    // The stakes positively assert a mutation.
    const MUTATION_CLAIMS: &[&str] = &[
        "arming",
        "disarming",
        "changing",
        "modifying",
        "overwriting",
        "deleting",
        "removing",
        "clearing",
        "disabling",
        "publishing",
        "releasing",
        "installing",
        "resetting",
        "rewriting",
        "force-push",
    ];
    MUTATION_CLAIMS.iter().any(|c| stakes_l.contains(c))
}

/// Is `s` a PROGRESS CLAUSE — a transcript status line rather than a dialog
/// header?
///
/// The live specimen: `"Starting new login following"`, borrowed as the subject of
/// `"Starting new login following — do you want to proceed?"` and minted four
/// times. It is a running-commentary line that happened to sit above the option
/// block, not a description of what the prompt is asking about.
///
/// The structural tell is a GERUND-INITIAL clause: a first word ending in `-ing`
/// that is a verb form, followed by more words. Claude Code's real dialog headers
/// are tool names (`EnterWorktree`) or argument lines (`path: …`) and never open
/// that way, while progress and spinner lines almost always do ("Starting…",
/// "Waiting for…", "Compacting…", "Running…").
///
/// Narrow ON PURPOSE — see the RULE 5 note on
/// [`native_headline_is_action_sentence`] for what this deliberately lets through
/// and why over-refusing is the worse failure.
fn subject_is_a_progress_clause(s: &str) -> bool {
    let mut words = s.trim().split_whitespace();
    let Some(first) = words.next() else {
        return false;
    };
    // A lone gerund is a plausible header word; a gerund LEADING a clause is
    // commentary.
    if words.next().is_none() {
        return false;
    }
    let w = first.to_lowercase();
    // `-ing` with enough stem to be a real verb form, so "ring"/"king"/"thing"
    // (4 chars, stem <= 1) cannot trip it.
    w.len() >= 6 && w.ends_with("ing")
}

// ── The DYNAMIC chokepoint: Sonnet writes, Sonnet judges, honest fallback ────
//
// "Sonnet writes, Sonnet judges, loop-to-pass, honest fallback". The card is GENERATED by the Sonnet
// writer (NOT a deterministic floor), JUDGED by Sonnet, RE-GENERATED on a FAIL with the judge's
// reason as a hint, and on exhaustion / grader-outage / writer-failure ships the HONEST "tap Discuss"
// fallback — NEVER the generic floor, NEVER a withheld card. Every non-PASS outcome is LOGGED. Cards
// must NEVER ship generic/empty/scary.

/// The outcome of [`acquire_draft_waiting_out_storm`]: either a shippable first
/// draft (obtained after waiting out any transient storm) or a reason the writer
/// produced no draft this call. The caller picks its own fallback per variant — the
/// permission path ships the CARD-4 labeled floor; the decision path ships the rich
/// decision-framed floor.
#[derive(Debug)]
pub enum DraftAcquisition {
    /// A shippable draft arrived (after zero or more waited-out transient retries).
    Draft(CardProse),
    /// The writer HARD-failed (claude missing / auth / bad model). No retry fixes it —
    /// the caller should ship its floor immediately.
    HardFailure,
    /// Every transient retry was spent against the wall-clock `deadline` — the storm
    /// outlasted the budget. The caller ships its floor.
    TransientExhausted,
    /// The CLI reported a LOGGED-OUT state (auth lapse — the multi-process keychain token-refresh race
    /// incident) for the WHOLE wall-clock budget: every escalating-backoff retry
    /// (`owlka_llm_spawn::auth_lapse_backoff`) still found it down at the deadline. Only now may the
    /// caller ship its honest failure card — a lapse that heals mid-budget ships the real card instead.
    AuthLapseExhausted,
    /// No spawn classification at all: the writer service is down, the writer was a
    /// test stub that never routed through `write_card_prose`, or it produced a
    /// draft that failed the shippability gate. Pre-change "no draft" behaviour, no
    /// backoff — the caller ships its floor.
    NoDraft,
}

/// Acquire the FIRST shippable card draft, WAITING OUT a transient storm instead of dropping to the
/// floor on the first blip. Under load the writer spawn times out or returns an overload exit; we
/// sleep a bounded exponential backoff ([`card_backoff_at`]) and retry until a good draft arrives OR
/// the wall-clock `deadline` is spent ([`DraftAcquisition::TransientExhausted`]). A HARD writer
/// failure returns immediately ([`DraftAcquisition::HardFailure`]); a `None` with no classification
/// returns [`DraftAcquisition::NoDraft`] with no backoff.
///
/// SHARED (FIX F) by the permission-card dynamic loop ([`ensure_grandma_prose_dynamic_with_dataset`])
/// AND the decision-card path (`owlka-approval-decision-card-writer`) so BOTH wait out a load storm
/// identically. Before this, only the permission path waited; decision cards floored instantly under
/// the same load.
///
/// OUT-PARAM READER (see `LAST_WRITER_FAILURE` in `card_writer.rs`): this is THE
/// reader of the per-thread writer-failure class. It PRE-CLEARS
/// ([`crate::card_writer::take_last_writer_failure`], read-AND-clear) immediately
/// before every `write()` so the class it then reads belongs to exactly that call —
/// never a stale class from a prior card on the same reused thread. The loop runs
/// synchronously on the caller's thread, so the read is race-free. ANY new reader of
/// that channel MUST pre-clear the same way.
pub fn acquire_draft_waiting_out_storm(
    deadline: Instant,
    write: &mut impl FnMut(&str) -> Option<CardProse>,
) -> DraftAcquisition {
    acquire_draft_waiting_out_storm_with_hint(deadline, write, "")
}

/// [`acquire_draft_waiting_out_storm`] with a regenerate `hint` (round-8 fix E). The REGENERATION seam
/// used to call `write(&reason)` exactly once and floor on any `None` — so a single transient spawn
/// blip mid-loop shipped the "regenerate produced no fresh shippable prose" floor (fresh-20 r7 #10)
/// even though the SAME blip at first-draft time would have been waited out. Regenerations now retry
/// through this same storm-waiting helper, bounded by the same wall-clock deadline; a floor on this
/// seam again means a HARD failure or a storm outlasting the budget, never one hiccup.
pub fn acquire_draft_waiting_out_storm_with_hint(
    deadline: Instant,
    write: &mut impl FnMut(&str) -> Option<CardProse>,
    hint: &str,
) -> DraftAcquisition {
    let mut backoff_idx: u32 = 0;
    let mut auth_idx: u32 = 0;
    loop {
        // Pre-clear, run the writer, read THIS call's class.
        let _ = crate::card_writer::take_last_writer_failure();
        let draft = write(hint);
        let class = crate::card_writer::take_last_writer_failure();
        if let Some(c) = draft {
            if card_context_is_shippable(&c.headline, &c.work_context) {
                return DraftAcquisition::Draft(c);
            }
        }
        match class {
            Some(owlka_llm_spawn::SpawnErrorKind::Hard) => return DraftAcquisition::HardFailure,
            Some(owlka_llm_spawn::SpawnErrorKind::Transient) => {
                let wait = card_backoff_at(backoff_idx);
                backoff_idx += 1;
                if Instant::now() + wait < deadline {
                    eprintln!(
                        "[grandma-prose] writer TRANSIENT failure — backing off {wait:?} \
                         then retrying (waiting out the storm)."
                    );
                    std::thread::sleep(wait);
                    continue;
                }
                return DraftAcquisition::TransientExhausted;
            }
            Some(owlka_llm_spawn::SpawnErrorKind::AuthLapse) => {
                // AUTH LAPSE (incident): the CLI reported logged-out. On a gate spawn this is almost always the
                // multi-process keychain token-refresh race — a PARALLEL refresh heals it — so we retry across the
                // FULL wall-clock budget on the escalating schedule (5s, 15s, 60s, then every 3 min), never failing
                // fast the way a Hard failure does. The credential alert already fired at first detection inside the
                // spawn leaf (`note_auth_lapse`), so the long quiet wait is never silent.
                let wait = auth_backoff_at(auth_idx);
                auth_idx += 1;
                if Instant::now() + wait < deadline {
                    eprintln!(
                        "[grandma-prose] writer AUTH-LAPSE (claude reports logged out) — \
                         backing off {wait:?} then retrying (a parallel token refresh \
                         usually heals this; wall-clock budget bounds the wait)."
                    );
                    std::thread::sleep(wait);
                    continue;
                }
                return DraftAcquisition::AuthLapseExhausted;
            }
            None => return DraftAcquisition::NoDraft,
        }
    }
}

/// The auth-lapse retry wait for the storm loop: the spawn leaf's escalating
/// schedule ([`owlka_llm_spawn::auth_lapse_backoff`]: 5s, 15s, 60s, then a flat
/// 3 min), overridable by the SAME test seam as the transient backoff so
/// hermetic loop tests run in milliseconds.
fn auth_backoff_at(idx: u32) -> Duration {
    owlka_llm_spawn::auth_lapse_backoff(idx)
}

/// The dynamic generate→judge→regenerate→honest-fallback loop, parameterised on
/// the grader (`grade`) and the Sonnet writer (`write`) so it is unit-testable
/// with scripted stand-ins (no live spend). The live entry
/// [`ensure_grandma_prose_dynamic`] wires the real grader + writer.
///
///   1. `write("")` — the Sonnet writer's FIRST attempt from the real context.
///      If it returns a SHIPPABLE `CardProse`, that becomes the candidate.
///   2. JUDGE the candidate. PASS → ship it.
///   3. FAIL → `write(reason)` (regenerate with the judge's reason as a hint),
///      up to `MAX_RETRIES` regenerations, judging each fresh attempt.
///   4. On exhaustion, grader-Unavailable, OR a writer that never produced a
///      shippable draft → ship [`substantive_fallback_prose`] (which NAMES the
///      concrete action + states the facts/stakes + recommends — NOT the generic
///      floor, NOT the retired punt) and LOG. Never generic/scary, never withheld.
///
/// `action` is the classifier's plain-English intent (for the substantive
/// fallback's headline + the failure-log record); `tool_name` shapes the fallback
/// when the action is blank/raw; `facts` is the computed concrete stakes the
/// fallback names; `options` ride the failure-log record; `reviewer_findings`
/// arms the CG-1 harmless-contradiction guard (pass "" when the action carries
/// no reviewer findings — the guard is then inert); `recommendation` is the
/// separately-rendered recommendation paragraph, arming the anti-boilerplate
/// duplication guard (pass "" when the caller renders no fixed recommendation).
/// ONE draft the loop wrote, KEPT with the objection that rejected it.
///
/// >
///
/// The ranking round cannot answer that question from memory, and it cannot
/// answer it from the LAST draft alone: convergent retrying means the last draft
/// is the one carrying the most accumulated instructions, not necessarily the
/// one a reader would most want. So every draft is retained, in full, with what
/// was still wrong with it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RetainedDraft {
    pub prose: CardProse,
    /// The objection that rejected it, verbatim — writer-facing text, given to
    /// the ranker as DATA and NEVER shown to the customer.
    pub objection: String,
    /// True iff a SAFETY-class guard fired on it: the machine established that
    /// this card would misinform the decision. Such a draft is never offered to
    /// the ranker and can never ship. See [`GuardIssues`].
    pub disqualified: bool,
}

/// What a caller-supplied guard found, SPLIT BY CLASS.
///
/// # Why the class is a type and not a judgement about the words
///
/// At the ranking round the loop has to answer the user's first question — — and for some objections
/// the machine ALREADY KNOWS the answer is no. A card that says "nothing is lost" over a command that
/// permanently deletes is WORSE than the honest failure card, because the failure card at least shows
/// the reader the command and admits it could not summarise it. Such a draft must never be ranked,
/// never be picked, and never ship — no matter what a ranker says about it.
///
/// So a SAFETY objection is not "a bad objection"; it is a fact that the machine
/// established deterministically, and it disqualifies the draft outright. Every
/// other objection is the ranker's to weigh.
///
/// The class comes from WHICH CHECK produced the objection. It is never inferred
/// from the objection's text, because a rule that reads strings is a rule that
/// can be talked out of its verdict by a rewording.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct GuardIssues {
    /// Objections that DISQUALIFY the draft from the ranking round: the machine
    /// has established the card would misinform the decision.
    pub safety: Vec<String>,
    /// Real problems that are the ranking round's to weigh against shipping
    /// nothing.
    pub substance: Vec<String>,
}

impl GuardIssues {
    /// No objection at all.
    pub fn none() -> Self {
        Self::default()
    }
    pub fn is_empty(&self) -> bool {
        self.safety.is_empty() && self.substance.is_empty()
    }
    /// Every objection as ONE regenerate hint, SAFETY FIRST — a writer reads the
    /// front of a hint most carefully, and "you claimed nothing is lost while
    /// this deletes" outranks a naming nit.
    pub fn joined(&self) -> Option<String> {
        if self.is_empty() {
            return None;
        }
        Some(
            self.safety
                .iter()
                .chain(self.substance.iter())
                .cloned()
                .collect::<Vec<_>>()
                .join(" ALSO: "),
        )
    }
}

/// Everything [`finish_by_ranking`] needs, in one struct so the call site is
/// readable and clippy is not arguing about argument counts.
struct FinishByRanking<'a> {
    action: &'a str,
    tool_name: &'a str,
    facts: &'a str,
    options: &'a [String],
    log_path: Option<&'a PathBuf>,
    attempts: u32,
    retained: &'a [RetainedDraft],
    rank: &'a mut dyn FnMut(&[RankCandidate]) -> RankOutcome,
    verdicts: &'a mut Vec<serde_json::Value>,
    /// What ships when the ranking round finds nothing good enough. `None` =
    /// the PERMISSION path's honest failure card, built from `action` /
    /// `tool_name` / `facts`. `Some` = the DECISION path's deterministic card —
    /// the real question plus the real options, the one floor the spec still
    /// allows (the approval spec NO-FLOOR §5), because it cannot misstate a choice.
    failure_card: Option<CardProse>,
}

/// THE FOURTH ROUND. The question changes.
///
/// # This is not "skip the grader"
///
/// The mechanism it replaces bypassed the quality check when the clock ran out.
/// This one ASKS IT A DIFFERENT QUESTION, so the card that ships is still one a
/// quality judgement chose:
///
/// 1. **Which of these is best?** — always answerable, even when all three are
///    bad, which is exactly why it cannot be the only question.
/// 2. **Is it good enough to act on?** — the floor the owner added when he
///    approved this design, and the half that makes it safe. Without it, a card
///    that says "this only reads" about a command that deletes wins by being the
///    least wrong of three wrong ones.
/// 3. **What is still not right about it?** — one plain sentence for the reader,
///    so a ranked card can never be mistaken for a clean pass.
///
/// # The floor is REAL, and it is enforced twice
///
/// * **Deterministically, before the ranker sees anything.** A draft carrying a SAFETY-class objection
///   is DISQUALIFIED and never offered as a candidate. The machine has already answered the user's own
///   first question — — for that draft, and the answer is no: the honest failure card at least shows
///   the reader the raw command and admits it could not summarise it, whereas a card claiming nothing
///   is lost over a delete actively misinforms the decision. No ranker verdict can override this,
///   because such a draft is not in the list.
/// * **By the ranker's own second answer.** A plain NO ships the honest failure
///   card. That is a real answer with a real consequence, not an error path.
///
/// # NO-FLOOR is not weakened
///
/// A ranked card is a REAL investigated card that three writes produced and a
/// quality judgement selected, carrying a named outstanding objection on its
/// face. A floor card is deterministic prose nobody investigated. They are
/// structurally distinct — different outcome tokens here, mutually exclusive
/// code paths in the permission writer, a different `card_kind` on the wire, and
/// different words on the reader's screen.
fn finish_by_ranking(
    mut ctx: FinishByRanking<'_>,
    finalize: &mut impl FnMut(&str, u32, CardProse, String) -> CardProse,
) -> CardProse {
    let eligible: Vec<(usize, &RetainedDraft)> = ctx
        .retained
        .iter()
        .enumerate()
        .filter(|(_, d)| !d.disqualified)
        .collect();

    let disqualified = ctx.retained.len() - eligible.len();
    if disqualified > 0 {
        eprintln!(
            "[grandma-prose-dyn] {disqualified} draft(s) DISQUALIFIED from ranking — a \
             safety guard or the deterministic card contract established they would \
             misinform the decision; they are not candidates at any price."
        );
    }

    let fail_card = |ctx: &mut FinishByRanking<'_>,
                     outcome: &'static str,
                     finalize: &mut dyn FnMut(&str, u32, CardProse, String) -> CardProse|
     -> CardProse {
        let fallback = match ctx.failure_card.take() {
            Some(card) => card,
            None => substantive_fallback_prose(ctx.action, ctx.tool_name, ctx.facts),
        };
        log_failure(ctx.log_path, ctx.action, ctx.options, &fallback, ctx.verdicts, outcome);
        finalize(outcome, ctx.attempts, fallback, String::new())
    };

    if eligible.is_empty() {
        eprintln!(
            "[grandma-prose-dyn] nothing rankable — shipping the HONEST failure card \
             (PIPELINE DEFECT)."
        );
        ctx.verdicts.push(serde_json::json!({
            "attempt": ctx.attempts, "verdict": RANKED_NONE_GOOD_ENOUGH,
            "reason": "no eligible draft to rank",
        }));
        return fail_card(&mut ctx, RANKED_NONE_GOOD_ENOUGH, finalize);
    }

    let candidates: Vec<RankCandidate> = eligible
        .iter()
        .map(|(_, d)| RankCandidate {
            headline: d.prose.headline.clone(),
            body: d.prose.work_context.clone(),
            objection: d.objection.clone(),
        })
        .collect();

    match (ctx.rank)(&candidates) {
        RankOutcome::Best { index, outstanding, reason } => {
            let (_, chosen) = eligible[index.min(eligible.len() - 1)];
            let outstanding = if outstanding.trim().is_empty() {
                // The ranker said yes but wrote no sentence. The card must still
                // declare that something is outstanding — that declaration is
                // the thing keeping a ranked card distinguishable from a clean
                // pass, and it is not optional just because the ranker was terse.
                //
                // This is the BEST-path sentence, not the unavailable-path one:
                // here a judgement really did pick this draft and really did
                // affirm it. Using the other sentence would understate what
                // happened, exactly as using this one on the unavailable path
                // would overstate it.
                RANKED_BEST_OUTSTANDING_UNSTATED.to_string()
            } else {
                outstanding
            };
            eprintln!(
                "[grandma-prose-dyn] RANKED — draft {} of {} chosen and judged good enough \
                 to act on ({reason}); shipping it, objection recorded in the log.",
                index + 1,
                candidates.len()
            );
            ctx.verdicts.push(serde_json::json!({
                "attempt": ctx.attempts, "verdict": RANKED_BEST_SHIPPED,
                "chosen": index + 1, "of": candidates.len(),
                "reason": reason, "outstanding": outstanding,
                "grader_unverified": true,
            }));
            log_failure(
                ctx.log_path, ctx.action, ctx.options, &chosen.prose, ctx.verdicts,
                RANKED_BEST_SHIPPED,
            );
            finalize(RANKED_BEST_SHIPPED, ctx.attempts, chosen.prose.clone(), outstanding)
        }
        RankOutcome::NoneGoodEnough { reason } => {
            // THE FLOOR, DOING ITS JOB. Not an error — a verdict.
            eprintln!(
                "[grandma-prose-dyn] RANKED — none of the {} drafts is good enough to act \
                 on ({reason}); shipping the HONEST failure card instead.",
                candidates.len()
            );
            ctx.verdicts.push(serde_json::json!({
                "attempt": ctx.attempts, "verdict": RANKED_NONE_GOOD_ENOUGH, "reason": reason,
            }));
            fail_card(&mut ctx, RANKED_NONE_GOOD_ENOUGH, finalize)
        }
        RankOutcome::Unavailable { reason } => {
            // THE RANKER COULD NOT RUN. This is NOT a "no" — treating a grader outage as a verdict would let the
            // machine being busy manufacture the blank card this whole change exists to stop, which is the
            // `push_attempts=0` defect wearing a new hat.
            //
            // So the deterministic fallback picks: the LAST eligible draft, which is the one carrying every
            // accumulated objection as must-stay-fixed and is therefore the most-corrected. It is shipped on
            // exactly the terms the owner already ruled for `grader_unavailable_shipped` — quality-unverified,
            // flagged in the LOG and never silent. (Previously it also named an outstanding objection on the
            // card's FACE; that sentence reached the customer past every guard and is now recorded rather than
            // shipped.)
            //
            // This generalises, and supersedes, the narrower mechanism it
            // replaces (ship the best draft when the objection was length-only).
            // Every candidate here has already cleared every SAFETY guard, which
            // is the property that made that mechanism defensible.
            let (_, chosen) = eligible[eligible.len() - 1];
            eprintln!(
                "[grandma-prose-dyn] ranking round UNAVAILABLE ({reason}) — shipping the \
                 most-corrected of {} safety-clean drafts (quality-unverified); a broken \
                 judge must never manufacture a blank card.",
                candidates.len()
            );
            ctx.verdicts.push(serde_json::json!({
                "attempt": ctx.attempts, "verdict": RANKED_FALLBACK_SHIPPED,
                "reason": reason, "of": candidates.len(), "grader_unverified": true,
            }));
            log_failure(
                ctx.log_path, ctx.action, ctx.options, &chosen.prose, ctx.verdicts,
                RANKED_FALLBACK_SHIPPED,
            );
            finalize(
                RANKED_FALLBACK_SHIPPED,
                ctx.attempts,
                chosen.prose.clone(),
                // NOT the Best-path sentence. Nothing judged this draft good
                // enough — the judgement never ran — so the card says so.
                RANKED_UNAVAILABLE_OUTSTANDING.to_string(),
            )
        }
    }
}

/// The LIVE ranking round, wired to the real Sonnet assessor.
pub fn live_rank(candidates: &[RankCandidate]) -> RankOutcome {
    owlka_card_grader::rank_drafts(candidates, None, None, false)
}

/// The LIVE ranking round for a DECISION card — framed as a choice, weighed
/// against the plain question-and-options card rather than a raw command.
pub fn live_decision_rank(candidates: &[RankCandidate]) -> RankOutcome {
    owlka_card_grader::rank_decision_drafts(candidates)
}

#[allow(clippy::too_many_arguments)]
pub fn ensure_grandma_prose_dynamic_with(
    action: &str,
    tool_name: &str,
    facts: &str,
    options: &[String],
    reviewer_findings: &str,
    recommendation: &str,
    log_path: Option<&PathBuf>,
    mut grade: impl FnMut(&str, &str) -> GradeOutcome,
    mut write: impl FnMut(&str) -> Option<CardProse>,
    mut rank: impl FnMut(&[RankCandidate]) -> RankOutcome,
) -> CardProse {
    ensure_grandma_prose_dynamic_with_dataset(
        action, tool_name, facts, options, reviewer_findings, recommendation, "", log_path, None,
        &mut grade, &mut write, &mut rank, None,
    )
}

/// [`ensure_grandma_prose_dynamic_with`] plus an EXTRA caller-supplied deterministic guard, run at the
/// same seam as the contradiction / anti-boilerplate rejects (fail → regenerate with the guard's
/// precise hint). The permission-card writer used to pass a verdict-sentence rule here; that rule was
/// RETIRED (card-writer-rubric-rewrite — adaptive cards carry no mandated verdict), so it now passes a
/// no-op guard. Menu/native callers pass nothing and are byte-unchanged.
#[allow(clippy::too_many_arguments)]
pub fn ensure_grandma_prose_dynamic_with_guard(
    action: &str,
    tool_name: &str,
    facts: &str,
    options: &[String],
    reviewer_findings: &str,
    recommendation: &str,
    log_path: Option<&PathBuf>,
    mut grade: impl FnMut(&str, &str) -> GradeOutcome,
    mut write: impl FnMut(&str) -> Option<CardProse>,
    mut rank: impl FnMut(&[RankCandidate]) -> RankOutcome,
    mut extra_guard: impl FnMut(&CardProse) -> GuardIssues,
) -> CardProse {
    ensure_grandma_prose_dynamic_with_dataset(
        action, tool_name, facts, options, reviewer_findings, recommendation, "", log_path, None,
        &mut grade, &mut write, &mut rank, Some(&mut extra_guard),
    )
}

/// [`ensure_grandma_prose_dynamic_with_guard`] plus the [`WriterLoopReport`]
/// out-param (NO-FLOOR amendment): the permission-card writer calls THIS so it
/// can ship the ASSESSMENT-FAILED card on a non-`pass` outcome instead of ever
/// relabelling a floor.
#[allow(clippy::too_many_arguments)]
pub fn ensure_grandma_prose_dynamic_with_guard_report(
    action: &str,
    tool_name: &str,
    facts: &str,
    options: &[String],
    reviewer_findings: &str,
    recommendation: &str,
    log_path: Option<&PathBuf>,
    mut grade: impl FnMut(&str, &str) -> GradeOutcome,
    mut write: impl FnMut(&str) -> Option<CardProse>,
    mut rank: impl FnMut(&[RankCandidate]) -> RankOutcome,
    mut extra_guard: impl FnMut(&CardProse) -> GuardIssues,
    report: &mut WriterLoopReport,
) -> CardProse {
    ensure_grandma_prose_dynamic_with_dataset_report(
        action, tool_name, facts, options, reviewer_findings, recommendation, "", log_path, None,
        &mut grade, &mut write, &mut rank, Some(&mut extra_guard), Some(report),
    )
}

/// THE ASSESSMENT-FAILED CARD PROSE (NO-FLOOR amendment). Built ONLY when the writer loop genuinely
/// gave up (≈[`ATTEMPTS_SAFETY_VALVE`] attempts / the [`CARD_LOOP_BUDGET`] hour, or a hard
/// non-retryable failure): plain English, HONEST about the real numbers, and paired by the caller with
/// DISCUSS AS THE ONLY OPTION — a step the system could not assess must never be one-tap runnable, so
/// this prose never poses as an actionable risk analysis. Deterministic + instant; hitting it at all
/// is a pipeline defect to fix.
pub fn assessment_failed_prose(
    action: &str,
    raw_command: Option<&str>,
    attempts: u32,
    elapsed: Duration,
) -> CardProse {
    assessment_failed_prose_with(action, raw_command, None, attempts, elapsed, "")
}

/// The HEADS of every writer-prompt FACTS BLOCK that can be appended to the
/// computed stakes (`goal::StatedGoal::facts_block`,
/// `review_subject::ReviewSubject::facts_block`, `figures::Scope::facts_block`).
///
/// # Why this list exists, and why it is not a content rule
///
/// `PermissionCardWriterService::investigate` APPENDS the computed context to
/// `input.concrete_stakes` before running the writer loop, because the thin
/// TIER-B writer reads its facts from there. That appended text is INSTRUCTIONS
/// TO A MODEL, not prose for a reader — it contains lines like *"NEVER say they
/// asked for anything"* and *"use THESE, not the totals"*. Putting the stakes on
/// the card face without cutting it would ship the writer's own prompt to the
/// customer's phone.
///
/// The primary fix is STRUCTURAL: the live path threads the stakes as they stood
/// BEFORE the append (see `investigate`'s `face_stakes`). This constant is the
/// second layer, for any caller that hands over an already-appended string —
/// and it is drift-proofed by `every_facts_block_starts_with_a_listed_head`,
/// which builds each block with its REAL producer and checks the head is here.
pub const FACTS_BLOCK_HEADS: &[&str] = &[
    "WHAT THE CUSTOMER ASKED FOR",
    "WHAT IS BEING MARKED AS REVIEWED",
    "FIGURES FOR THIS PROPOSAL",
];

/// The part of `stakes` that is SAFE TO RENDER ON A CARD: everything before the
/// first writer-prompt facts block (see [`FACTS_BLOCK_HEADS`]). A string with no
/// block in it comes back unchanged, trimmed.
pub fn card_face_stakes(stakes: &str) -> &str {
    let cut = FACTS_BLOCK_HEADS
        .iter()
        .filter_map(|head| stakes.find(head))
        .min()
        .unwrap_or(stakes.len());
    stakes[..cut].trim()
}

/// The COMPLETE input to the assessment-failed card, so the branch that decides
/// between its two shapes can see everything at once rather than through a
/// seventh positional argument.
#[derive(Debug, Clone, Copy, Default)]
pub struct AssessmentFailure<'a> {
    /// The action to NAME, already headline-shaped by the caller (a blank
    /// resolved action is shaped from the raw command's own words upstream, so
    /// this is populated even when nothing was investigated).
    pub named_action: &'a str,
    /// The INVESTIGATOR'S OWN resolved action, verbatim and possibly empty.
    /// Empty is the signal that the investigation produced nothing — it is not
    /// interchangeable with `named_action`, which is never empty.
    pub resolved_action: &'a str,
    /// The computed concrete stakes in plain English, as they stood BEFORE any
    /// writer-prompt facts block was appended. Passed through
    /// [`card_face_stakes`] again here as a second layer.
    pub stakes: &'a str,
    /// The independent reviewer's own findings, verbatim.
    pub reviewer_findings: &'a str,
    pub raw_command: Option<&'a str>,
    pub action_literal: Option<&'a str>,
    pub attempts: u32,
    pub elapsed: Duration,
    /// True when the writer DID produce drafts and they were turned down for quality (the ranking round
    /// said none was good enough, or every round failed its check). The card then says that, rather than
    /// "the AI check failed", which told the user a working AI had broken.
    pub drafts_rejected: bool,
}

impl AssessmentFailure<'_> {
    /// True iff a real investigation stands behind this card, so its findings
    /// must be PRESENTED rather than discarded.
    ///
    /// # The rule, and the measurement it was cut to (Wave D)
    ///
    /// The investigator and the prose writer are DIFFERENT passes. Of the 64 `assessment_failed` cards in
    /// the live store, **62 carry a populated resolved action, stakes AND reviewer findings** — the
    /// investigation succeeded and the card threw it away because the downstream prose step failed. Only
    /// the two oldest (`a real ask` and `a real ask`, both) have neither an action nor findings, and
    /// for those the honest "I couldn't assess this step" card is still exactly right.
    ///
    /// So the discriminator is the INVESTIGATION, never the writer's failure
    /// mode. It deliberately does not distinguish the 53 retry-exhausted cards
    /// from the 9 whose writer could not be spawned at all: 7 of those 9 carry a
    /// complete investigation too, and a reader does not care which subsystem
    /// broke.
    ///
    /// Requiring `resolved_action` AND something to actually show keeps the
    /// honest card for the case where there is nothing more to say than the raw
    /// command the old card already showed.
    pub fn has_investigation(&self) -> bool {
        !self.resolved_action.trim().is_empty()
            && (!card_face_stakes(self.stakes).is_empty()
                || !self.reviewer_findings.trim().is_empty())
    }
}

/// [`assessment_failed_prose`] with the LITERAL TARGET of a non-shell step
/// (`owlka_approval_contract::action_literal_for` — the file an `Edit` will
/// change, the address a fetch will open).
///
/// # Why this exists
///
/// This card is REQUIRED to carry the raw command verbatim, because when the
/// automatic assessment has failed the literal is the only thing left for the
/// reader to judge by. It read the literal off `raw_command`, which is `None`
/// for every non-Bash tool, so on a file edit it told him:
///
/// > *"I don't have the command itself to show you either — so there is nothing
/// > here for you to check it against."*
///
/// The command really was unavailable: the step was not a shell command and
/// there was no command line to print. But "nothing to check it against" was
/// false — the step had a file path, and the card had been handed everything
/// except it. A card that says it is blind while holding the answer is worse
/// than one that is genuinely blind, because it stops the reader looking.
///
/// So there are now THREE honest shapes, not two:
///
/// * a shell command → the command, verbatim, as before;
/// * a non-shell step → its literal target ("The file it will change: …");
/// * genuinely nothing → say so, name what KIND of step it is, and lean harder
///   on asking for an explanation, because there is nothing else on offer.
pub fn assessment_failed_prose_with_literal(
    action: &str,
    raw_command: Option<&str>,
    action_literal: Option<&str>,
    attempts: u32,
    elapsed: Duration,
) -> CardProse {
    assessment_failed_prose_with(action, raw_command, action_literal, attempts, elapsed, "")
}

/// [`assessment_failed_prose_with_literal`] plus the INDEPENDENT REVIEWER'S OWN
/// FINDINGS. This is the canonical builder; the two wrappers above are the
/// no-findings and no-literal shorthands.
///
/// # Why the findings half exists (live defect)
///
/// The writer and the reviewer are DIFFERENT passes. On `a real ask` the reviewer finished and
/// produced a complete, plain-English answer — — and the card the owner actually saw said "I couldn't
/// assess this step" with that paragraph nowhere on it. The prose writer ran out of clock; the
/// pipeline then discarded the reviewer's FINISHED work along with the writer's unfinished work.
///
/// That is not a missing feature, it is throwing away work already done and already stored on the row.
/// Ten of the eleven assessment-failed cards carried substantive reviewer findings underneath a blank
/// face.
///
/// The findings ride in `the_other_side` — which this card left EMPTY — under an
/// explicit attribution to the reviewer, because [`CardProse`]'s voices are
/// attributed slots and the reviewer is one of them. VERBATIM: this is the
/// reviewer's real text, never a summary of it (fabricated attribution is banned
/// by the FOUR VOICES amendment, and paraphrasing a safety finding into the
/// reviewer's mouth is exactly that). When there are genuinely no findings the
/// slot stays empty and the card is byte-identical to the old one.
///
/// The two halves are INDEPENDENT and compose: the literal answers "what is this
/// step actually going to touch", the findings answer "did anything check it".
/// A card that has failed its own summary needs both.
pub fn assessment_failed_prose_with(
    action: &str,
    raw_command: Option<&str>,
    action_literal: Option<&str>,
    attempts: u32,
    elapsed: Duration,
    reviewer_findings: &str,
) -> CardProse {
    // No resolved action and no stakes stated → the genuinely-uninvestigated
    // shape, byte-identical to the pre-Wave-D card. Callers that HAVE an
    // investigation use `assessment_failed_prose_from`.
    assessment_failed_prose_from(AssessmentFailure {
        drafts_rejected: false,
        named_action: action,
        resolved_action: "",
        stakes: "",
        reviewer_findings,
        raw_command,
        action_literal,
        attempts,
        elapsed,
    })
}

/// THE CANONICAL ASSESSMENT-FAILED BUILDER. It has TWO shapes, chosen by
/// [`AssessmentFailure::has_investigation`]:
///
/// * **The investigation finished** (62 of the 64 live cards) — the card leads
///   with what the step DOES, states the computed stakes, quotes the reviewer,
///   and says plainly that the wording is the check's own rather than the usual
///   write-up. It is honest about being plainer than normal; it does not claim
///   it could not assess something it demonstrably did assess.
/// * **Nothing was investigated** (2 of the 64) — the original card: "I couldn't
///   assess this step", the raw command, and an offer to talk it through. That
///   is the correct and honest card there, and it is pinned by
///   `with_nothing_investigated_the_honest_failure_card_is_still_the_card`.
///
/// Both shapes are the SAME KIND — the caller still sets
/// `CardContent::assessment_failed`, the upgrade seam still stamps
/// `card_kind:"assessment_failed"`, the verdict line still ships empty and the
/// stale reviewer fields are still stripped. Nothing about what gets carded, the
/// tier, or any gate moves; only what the card SAYS when it already has the
/// answer.
pub fn assessment_failed_prose_from(f: AssessmentFailure<'_>) -> CardProse {
    let reviewer_findings = f.reviewer_findings;
    let raw_command = f.raw_command;
    let action_literal = f.action_literal;
    let (attempts, elapsed) = (f.attempts, f.elapsed);
    let action = f.named_action.trim();
    let mins = elapsed.as_secs() / 60;
    // The user's phrasing (evening) — always the REAL numbers, stated honestly even in the degenerate
    // shapes (a hard failure before any attempt completed).
    let failed = match (attempts, mins) {
        (n, _) if f.drafts_rejected && n > 0 => format!(
            "none of the {n} write-up{} I drafted was clear enough to send",
            if n == 1 { "" } else { "s" }
        ),
        (0, 0) => "the AI check couldn't be run at all".to_string(),
        (0, m) => format!(
            "the AI check couldn't get a response at all over the last {m} minute{}",
            if m == 1 { "" } else { "s" }
        ),
        (n, 0) => format!(
            "the AI check failed {n} time{} in under a minute",
            if n == 1 { "" } else { "s" }
        ),
        (n, m) => format!(
            "the AI check failed {n} time{} over the last {m} minute{}",
            if n == 1 { "" } else { "s" },
            if m == 1 { "" } else { "s" }
        ),
    };
    // "Claude asked to <action>" assumes the action is a VERB phrase. The
    // pre-judge sometimes produces a NOUN phrase, and four live cards read
    // "Claude asked to a command over ssh/scp whose effect …" — broken English
    // on the exact card class whose whole job is to earn trust when everything
    // else has failed. Pick the connector from the action's own shape.
    // The opener is kept as its two halves — the verb phrase and the action —
    // because the investigated shape below hands them to the shared
    // prefix-duplicate collapse, which needs them apart.
    let (opener, what_lc) = if action.is_empty() {
        ("Claude asked to", "run a step on your computer".to_string())
    } else {
        let a = decap_first(action.trim_end_matches('.'));
        let first_word = a.split_whitespace().next().unwrap_or("");
        // Determiners and gerunds start noun phrases; anything else reads as a
        // verb ("delete the folder", "push to main").
        let noun_phrase = matches!(
            first_word,
            "a" | "an" | "the" | "this" | "that" | "these" | "those" | "some" | "another"
        ) || first_word.ends_with("ing");
        if noun_phrase {
            ("Claude asked to run", a)
        } else {
            ("Claude asked to", a)
        }
    };
    let what = format!("{opener} {what_lc}");
    // THE RAW COMMAND IS REFERENCE, NOT THE BODY.
    //
    // It used to ride INSIDE `work_context`, the card's first paragraph, so the owner's card on
    // `a real ask` opened with a 3.6 KB Python heredoc and no plain-English concern ahead of it.
    // NOFLOOR-2 still requires the command on this card, and it is still there, verbatim up to a cap:
    // LAST, after the reviewer's own plain words, under the explicit label `COMMAND_REFERENCE_LABEL`. See
    // [`command_reference_paragraph`].
    let command_reference = raw_command
        .map(str::trim)
        .filter(|c| !c.is_empty())
        .map(command_reference_paragraph)
        .unwrap_or_default();
    // NO COMMAND, BUT NOT NECESSARILY NOTHING. A non-shell step has no command line and still has a
    // literal the reader can check the card against — the file an edit will change, the address a fetch
    // will open. That is one short plain fact, not code, so it stays in the opening paragraph. The noun
    // and the value are separated by ": " upstream; the VALUE goes in a code span so a path full of
    // underscores cannot render as bold.
    let literal_line = if command_reference.is_empty() {
        action_literal
            .map(str::trim)
            .filter(|d| !d.is_empty())
            .map(|d| match d.split_once(": ") {
                Some((noun, value)) if !value.contains('`') => format!(" {noun}: `{value}`."),
                _ => format!(" {d}."),
            })
            .unwrap_or_default()
    } else {
        String::new()
    };
    let shows_something = !command_reference.is_empty() || !literal_line.is_empty();
    // ── THE INVESTIGATED SHAPE (Wave D) ──────────────────────────
    //
    // The investigation finished and its answer is right here. Present it.
    //
    // The user, this morning The why is that this builder had two of the three things it needed — the
    // named action and the reviewer's findings — and never had the STAKES at all, while the headline and
    // the opening clause asserted a total failure regardless. A card that withholds what it knows and
    // offers no way to judge is the one shape that makes an informed decision impossible, which is the
    // standing rule this card class exists to serve.
    if f.has_investigation() {
        // FACTS-FIRST, THE SAME WAY THE FLOOR DOES IT.
        //
        // `substantive_fallback_prose_with_command` runs the pre-judge's stakes
        // through `enrich_facts_with_command` before rendering them, for two
        // reasons that both apply here verbatim: it DROPS any stakes sentence
        // the command itself refutes, and it APPENDS the facts the command
        // guarantees.
        //
        // The drop is not optional. `loop_exhaustion_degrades_to_the_facts_first_labeled_floor_card15`
        // feeds stakes reading *"The exact project folder this rewind targets
        // could not be determined"* over a command that literally names the
        // folder — and it caught this branch shipping that refuted claim the
        // first time it was written. Rendering the stakes raw would have traded
        // one dishonest card for another.
        //
        // Reusing the floor's helper rather than writing a second rule is the
        // point: one refuted-uncertainty rule, in one place, already pinned in
        // both directions (an UNREFUTED uncertainty is honest and is kept).
        // TERMINATE THE STAKES BEFORE ENRICHING THEM. `enrich_facts_with_command`
        // joins its fact sentences on with a bare space and does not punctuate
        // what it is joining to, so an unterminated stakes string runs straight
        // into the first appended fact: *"...cannot be verified as read-only It
        // runs a command on the computer at 203.0.113.10."* (real, from
        // `a real ask...`). Fixed HERE rather than inside the shared helper,
        // which every floor card also renders through - that is a wider change
        // than this one is, and it needs its own review.
        let base = card_face_stakes(f.stakes);
        let base = if base.is_empty() { String::new() } else { ensure_period(base) };
        let enriched = enrich_facts_with_command(&base, raw_command);
        let stakes = enriched.trim();
        // NEVER SAY THE ACTION TWICE, using the rule the floor already uses.
        //
        // The pre-judge's stakes very often OPEN by restating the resolved action, so a naive "{action}.
        // {stakes}" ships it back to back. Real, from `a real ask...` `action_opener_with_stakes_as` is the
        // same prefix-duplicate + rephrase collapse the deterministic floor runs, so there is one such rule
        // in the product rather than two.
        let opening = if stakes.is_empty() {
            format!("{what}.")
        } else {
            action_opener_with_stakes_lossless(opener, &what_lc, stakes)
        };
        return CardProse {
            // The headline NAMES THE STEP. It is the same shaped action the
            // deterministic floor uses as its headline, so this card reads like
            // the rest of the product rather than like an error.
            headline: capitalize_first(action.trim_end_matches('.')),
            work_context: backtick_wrap_markdown_tokens(&format!(
                "{opening} Nothing has run; the step stays blocked.{literal_line}"
            )),
            // HONEST, AND IT SAYS WHAT THE CARD *IS* — not merely what it is
            // not. The reader is told the wording is the checks' own and is
            // plainer than usual, with the real numbers behind that, so the
            // difference from a normal card is disclosed rather than hidden.
            //
            // "the checks'", plural and possessive, is deliberate. The
            // paragraph above is the pre-judge's stakes, the facts read
            // straight off the command by `enrich_facts_with_command`, and (in
            // `the_other_side`) the reviewer's quote. Attributing all of it to
            // "the safety check", singular, would put words in one party's
            // mouth that a different one said.
            // This is also what keeps this card distinguishable on sight from a
            // ranked ship, which the NO-FLOOR rule requires.
            why_gated: format!(
                "I couldn't put the usual write-up together for this one — {failed}. \
                 So what's above is the checks' own wording rather than mine: plainer than \
                 normal, but it is what they actually found."
            ),
            the_other_side: append_command_reference(
                reviewer_findings_slot_verbatim(reviewer_findings),
                &command_reference,
            ),
        };
    }
    CardProse {
        headline: "I couldn't assess this step".to_string(),
        // OWNER RULING: this card is now DIRECTLY APPROVABLE (real Approve/Decline + Discuss). The
        // recommendation tells the reader the safe way to use it — since the AI couldn't summarise it,
        // Discuss to understand it FIRST, then come back and Approve or Decline once they have the full
        // picture. The RAW COMMAND stays verbatim above so the reader approves the literal command they
        // recognise.
        work_context: backtick_wrap_markdown_tokens(&format!(
            "{what}, and I couldn't complete the safety assessment for it — {failed}. \
             Nothing has run; the step stays blocked.{literal_line} Since there's no \
             plain-English summary for it, the safe way to decide is to {tap} and \
             let me talk it through with you first, then come back here and Approve or \
             Decline once you've got the full picture.",
            tap = owlka_vocab::buttons::tap_the_explain_button(),
        )),
        // Honest why-gated (item 4): the summary failed, not the whole world — the exact command is shown,
        // approve only if you recognise it. (Phrased to avoid the banned "couldn't write" punt token — the
        // summary failing is stated as "couldn't put together", never the retired punt.) HONEST WHEN THERE IS
        // NOTHING TO SHOW. This sentence was unconditional, so a card with NO command still told the user to
        // "approve only if you recognise it" — pointing at nothing. That is 23% of live gated cards, and
        // under the amendment they carry a real one-tap Approve. A card that invites recognition of something
        // it did not print is worse than one that admits it has nothing.
        why_gated: if !shows_something {
            // GENUINELY NOTHING TO SHOW. Not a shell command and not a tool
            // whose target we can name, so the admission is the whole truth
            // rather than a field lookup that came back empty. It leans harder
            // on the explanation, because there is nothing else on offer.
            format!(
                "I couldn't put a plain-English summary together for this one, and this step \
                 isn't a shell command, so there is no command line to show you either — \
                 which leaves nothing here for you to check it against. {tap} before you \
                 decide: I'll go and find out exactly what it does and write it up properly.",
                tap = owlka_vocab::buttons::tap_the_explain_button_capitalised(),
            )
        } else if command_reference.is_empty() {
            "I couldn't put a plain-English summary together for this one, so I've \
             shown exactly what it will act on above — approve only if you recognise it."
                .to_string()
        } else {
            "I couldn't put a plain-English summary together for this one, so the exact \
             command is at the end of this card — approve only if you recognise it."
                .to_string()
        },
        // THE REVIEWER'S OWN WORDS, when a reviewer actually ran. The summary
        // writer failing says nothing about whether the independent check
        // finished — usually it did. Attributed explicitly and quoted verbatim.
        the_other_side: append_command_reference(
            reviewer_findings_slot(reviewer_findings),
            &command_reference,
        ),
    }
}

/// The label the raw command rides under on a fallback card. One constant so the
/// card and its tests cannot drift.
pub const COMMAND_REFERENCE_LABEL: &str = "The exact command (for reference):";

/// How much of the raw command a fallback card shows before it says how much
/// more there is. The command is REFERENCE for a reader who recognises it, not
/// the explanation (that is the reviewer's text above it); 400 chars covers the
/// one-liners a reader can actually recognise, and the live 3.6 KB heredoc is
/// exactly what must not swamp the card again.
pub const COMMAND_REFERENCE_CHARS: usize = 400;

/// `COMMAND_REFERENCE_LABEL` + the command in a code span, capped at
/// [`COMMAND_REFERENCE_CHARS`] with the cut STATED (never silent — a reader
/// approving "what they recognise" must know there is more).
pub fn command_reference_paragraph(cmd: &str) -> String {
    let total = cmd.chars().count();
    let shown: String = cmd.chars().take(COMMAND_REFERENCE_CHARS).collect();
    let shown = shown.trim_end();
    let cut = if total > COMMAND_REFERENCE_CHARS {
        format!(
            " (truncated: the first {COMMAND_REFERENCE_CHARS} of {total} characters; {} to \
             have the rest walked through)",
            owlka_vocab::buttons::tap_the_explain_button()
        )
    } else {
        String::new()
    };
    // A code span cannot hold a backtick; such a command is shown bare and the
    // emphasis wrapper protects its underscore tokens.
    let body = if shown.contains('`') {
        backtick_wrap_markdown_tokens(shown)
    } else {
        format!("`{shown}`")
    };
    format!("{COMMAND_REFERENCE_LABEL} {body}{cut}")
}

/// Put the command reference AFTER whatever the slot already holds, as its own
/// paragraph, so it is always the last thing on the card.
fn append_command_reference(slot: String, command_reference: &str) -> String {
    match (slot.trim().is_empty(), command_reference.is_empty()) {
        (_, true) => slot,
        (true, false) => command_reference.to_string(),
        (false, false) => format!("{slot}\n\n{command_reference}"),
    }
}

/// The reviewer's findings, attributed, for a card whose prose writer failed.
/// Empty in → empty out (renderers show only non-empty rows), so a card with no
/// reviewer is byte-identical to the pre-change card.
/// The reviewer's findings for the INVESTIGATED shape. No "the check DID finish"
/// preamble here: [`assessment_failed_prose_from`]'s `why_gated` already says
/// exactly that, and repeating it would spend one of the card's few paragraphs
/// restating the previous one.
fn reviewer_findings_slot_verbatim(reviewer_findings: &str) -> String {
    let (f, was_cut) = card_face_findings(reviewer_findings);
    if f.is_empty() {
        return String::new();
    }
    with_cut_disclosure(format!("In the reviewer's own words: {f}"), was_cut)
}

/// Put the cut disclosure OUTSIDE the quote frame (Wave D review).
///
/// It is OUR sentence about OUR budget, not the reviewer's. Appended inside
/// "In the reviewer's own words: …" it reads as something the reviewer wrote,
/// which is the defect of words attributed to a party that did not say them, in
/// miniature. A paragraph break is what separates a quotation from an editorial
/// note everywhere else on these cards, so it is what separates them here.
fn with_cut_disclosure(quoted: String, was_cut: bool) -> String {
    if was_cut {
        format!("{quoted}\n\n{}", owlka_vocab::findings::CUT_DISCLOSURE)
    } else {
        quoted
    }
}

/// THE CARD FACE GETS THE REVIEWER'S WORDS, NOT OWLKA'S WRAPPERS AROUND THEM (Wave D).
///
/// `investigator_reviewer_findings` is composed, and both of the things Owlka
/// wraps around the reviewer's own text are addressed to a MODEL:
///
/// * The 600-char clamp's note — *"Do not fault the reviewer for omitting what is beyond this cut, and
///   do not treat this as the reviewer's complete findings"* — which is an instruction to the card
///   writer and the grader;
/// * the roster (`Reviewers escalating: claude.` /
///   `Reviewer(s) approved: claude.`), which exists so
///   [`findings_escalate_risk`] can read a verdict off the string.
///
/// Both must STAY on the stored value — the CG-1 guard, the rejection record and
/// the writer's own prompt all read it, and
/// `cleaning_the_card_face_does_not_disarm_the_escalation_signal` pins that they
/// still can. Only the RENDERED slot is cleaned, and it is cleaned by the
/// producers' own inverse ([`owlka_vocab::findings::card_face`]), which lives in
/// the same module as the functions that write the rosters so the two cannot
/// drift apart.
///
/// # Two numbers, measuring two different things
///
/// **What reached a phone: and still counting.** `investigator_reviewer_findings` never crosses the
/// wire — the `AskEnvelope` projection whitelists it out, pinned by
/// `permission_card_upgrade::investigator_fields_are_never_transported_to_the_phone`. The field that
/// DOES cross is `fields.the_other_side`, which this composes. Independent review found 5 such rows
/// (within a day, all pushed and push-confirmed); a sixth landed at 16:08 the
/// same day, while this fix was being written. The count rises until this ships. Of the
/// `assessment_failed` rows that got a rendered slot at all, every one bar a single total-outage card
/// — which has no roster to leak — leaked. `owlka_vocab::findings` carries the query to reproduce it.
///
/// **What this fixes going forward: 52 of 64 as** (53 of 66 two hours later — a growing store). That
/// is how many `assessment_failed` rows carry a wrapper on their Mac-LOCAL findings, i.e. how many
/// would have leaked had their slot been rendered. It is the size of the fix, not the size of the
/// incident.
///
/// This comment previously read "52 of the 64 … shipped … for some time". Both halves were wrong —
/// 52 is the local count and is when the findings began being COMPOSED onto the face, not when a
/// wrapped face first reached a phone.
fn card_face_findings(reviewer_findings: &str) -> (String, bool) {
    owlka_vocab::findings::card_face_parts(reviewer_findings)
}

fn reviewer_findings_slot(reviewer_findings: &str) -> String {
    let (f, was_cut) = card_face_findings(reviewer_findings);
    if f.is_empty() {
        return String::new();
    }
    with_cut_disclosure(
        format!(
            "The independent safety check DID finish — it was only the plain-English \
             summary that failed. In the reviewer's own words: {f}"
        ),
        was_cut,
    )
}

/// Same as [`ensure_grandma_prose_dynamic_with`] but also takes the bounded
/// conversation context (`context_brief`, already scrubbed) and an optional
/// dataset-log path, and appends ONE redacted training record for the finalised
/// card at EVERY exit (PASS or fallback). Dataset logging is best-effort and
/// failure-swallowing — it never blocks or changes the shipped card. Split out so
/// the failure-log-only entry stays source-compatible and tests can inject the
/// dataset path. `grade`/`write` are `&mut` so the public wrappers can forward
/// owned closures without re-typing the generics.
#[allow(clippy::too_many_arguments)]
pub fn ensure_grandma_prose_dynamic_with_dataset(
    action: &str,
    tool_name: &str,
    facts: &str,
    options: &[String],
    reviewer_findings: &str,
    recommendation: &str,
    context_brief: &str,
    log_path: Option<&PathBuf>,
    dataset_path: Option<&PathBuf>,
    grade: &mut impl FnMut(&str, &str) -> GradeOutcome,
    write: &mut impl FnMut(&str) -> Option<CardProse>,
    rank: &mut dyn FnMut(&[RankCandidate]) -> RankOutcome,
    extra_guard: Option<&mut dyn FnMut(&CardProse) -> GuardIssues>,
) -> CardProse {
    ensure_grandma_prose_dynamic_with_dataset_report(
        action, tool_name, facts, options, reviewer_findings, recommendation,
        context_brief, log_path, dataset_path, grade, write, rank, extra_guard, None,
    )
}

/// [`ensure_grandma_prose_dynamic_with_dataset`] plus an optional [`WriterLoopReport`] out-param
/// (NO-FLOOR amendment): the permission caller reads it to distinguish a grader-PASSED card from an
/// exhaustion return, and builds the honest ASSESSMENT-FAILED card from the real attempt/duration
/// numbers instead of relabelling a floor.
#[allow(clippy::too_many_arguments)]
pub fn ensure_grandma_prose_dynamic_with_dataset_report(
    action: &str,
    tool_name: &str,
    facts: &str,
    options: &[String],
    reviewer_findings: &str,
    recommendation: &str,
    context_brief: &str,
    log_path: Option<&PathBuf>,
    dataset_path: Option<&PathBuf>,
    grade: &mut impl FnMut(&str, &str) -> GradeOutcome,
    write: &mut impl FnMut(&str) -> Option<CardProse>,
    rank: &mut dyn FnMut(&[RankCandidate]) -> RankOutcome,
    mut extra_guard: Option<&mut dyn FnMut(&CardProse) -> GuardIssues>,
    mut report: Option<&mut WriterLoopReport>,
) -> CardProse {
    let mut verdicts: Vec<serde_json::Value> = Vec::new();

    // Wall-clock deadline for the WHOLE loop (NO-FLOOR: a full hour — the loop
    // waits the storm out; we refuse to START a fresh regeneration once the
    // budget is spent, and exhaustion is reported to the caller so the
    // permission path ships the honest ASSESSMENT-FAILED card, never a floor).
    let loop_start = Instant::now();
    let deadline = loop_start + card_wait_budget();

    // Emit the dataset record + fill the caller's report + return — every
    // finalisation routes through here so EVERY shipped card seeds the training
    // set exactly once and the caller always learns how the loop ended.
    let mut finalize = |outcome: &str,
                        attempts: u32,
                        card: CardProse,
                        outstanding: String|
     -> CardProse {
        if let Some(r) = report.as_deref_mut() {
            r.outcome = outcome.to_string();
            r.attempts = attempts;
            r.elapsed = loop_start.elapsed();
            r.substantive_rounds = attempts;
            // ONLY a ranked ship declares an outstanding objection. A clean PASS
            // has nothing outstanding, and inventing a caveat for one would
            // train the reader to skip the line on the cards where it means
            // something — the same reasoning that made the "If you say no" voice
            // present-only-when-it-costs-something.
            r.outstanding_objection = outstanding;
        }
        append_dataset_record(dataset_path, action, tool_name, options, &card, outcome, context_brief);
        card
    };

    // ── WAIT FOR A GOOD CARD ────────────────────────────────────
    // Acquire the FIRST shippable draft, WAITING OUT a transient storm rather than
    // dropping to the floor. Under load the writer spawn times out or returns an
    // overload exit; we sleep a bounded exponential backoff (`card_backoff_at`) and
    // retry until a good draft arrives OR the wall-clock budget is spent (then the
    // labeled floor — a real "5-minute storm" alarm, not a mere blip). A HARD writer
    // failure (claude missing / auth / bad model — no retry fixes it) ships the
    // labeled floor IMMEDIATELY. A `None` with NO spawn classification (a test stub,
    // the writer service offline, or a produced-but-unshippable draft) keeps the
    // pre-change behaviour: the honest "writer_no_draft" fallback, no backoff.
    // Acquire the first shippable draft via the SHARED wait-out-the-storm helper
    // (FIX F: the decision-card path uses the exact same helper, so both wait out a
    // load storm identically). On any failure variant ship the SUBSTANTIVE fallback
    // (which the permission-card writer relabels to the CARD-4 labeled floor) + log.
    let mut best: Option<CardProse>;
    let attempts: u32 = 0;
    match acquire_draft_waiting_out_storm(deadline, write) {
        DraftAcquisition::Draft(c) => {
            best = Some(c);
        }
        DraftAcquisition::HardFailure => {
            // Fail fast — no retry conjures a missing binary or fixes auth.
            eprintln!(
                "[grandma-prose-dyn] writer HARD failure — shipping labeled floor \
                 immediately (no retry can fix it)."
            );
            verdicts.push(serde_json::json!({
                "attempt": attempts, "verdict": "writer_hard_failure",
            }));
            let fallback = substantive_fallback_prose(action, tool_name, facts);
            log_failure(log_path, action, options, &fallback, &verdicts, "writer_hard_failure");
            return finalize("writer_hard_failure", attempts, fallback, String::new());
        }
        DraftAcquisition::TransientExhausted => {
            // Budget spent waiting out the storm → the labeled floor.
            eprintln!(
                "[grandma-prose-dyn] writer TRANSIENT failure but budget spent — \
                 shipping labeled floor."
            );
            verdicts.push(serde_json::json!({
                "attempt": attempts, "verdict": "writer_transient_exhausted",
            }));
            let fallback = substantive_fallback_prose(action, tool_name, facts);
            log_failure(log_path, action, options, &fallback, &verdicts, "writer_transient_exhausted");
            return finalize("writer_transient_exhausted", attempts, fallback, String::new());
        }
        DraftAcquisition::AuthLapseExhausted => {
            // Claude stayed logged out for the WHOLE wall-clock budget (the
            // escalating auth-lapse retries never found it healed) → only now
            // the honest failure card. The credential alert fired at first
            // detection, so the owner already knows.
            eprintln!(
                "[grandma-prose-dyn] writer AUTH-LAPSE outlasted the wall-clock budget \
                 (claude still logged out at exhaustion) — shipping labeled floor."
            );
            verdicts.push(serde_json::json!({
                "attempt": attempts, "verdict": "writer_auth_lapse_exhausted",
            }));
            let fallback = substantive_fallback_prose(action, tool_name, facts);
            log_failure(log_path, action, options, &fallback, &verdicts, "writer_auth_lapse_exhausted");
            return finalize("writer_auth_lapse_exhausted", attempts, fallback, String::new());
        }
        DraftAcquisition::NoDraft => {
            // No classification: pre-change behaviour (writer service down / a
            // test stub / an unshippable produced draft) → honest fallback.
            eprintln!(
                "[grandma-prose-dyn] writer produced no shippable draft — \
                 shipping HONEST fallback + logging."
            );
            verdicts.push(serde_json::json!({
                "attempt": attempts, "verdict": "writer_no_draft",
            }));
            let fallback = substantive_fallback_prose(action, tool_name, facts);
            log_failure(log_path, action, options, &fallback, &verdicts, "writer_no_draft");
            return finalize("writer_no_draft", attempts, fallback, String::new());
        }
    }
    // The shared helper returned a shippable Draft; this is the first passing attempt.
    let mut attempts: u32 = 1;
    // EVERY draft this loop writes is KEPT so the ranking round can compare the real texts. See
    // [`RetainedDraft`].
    let mut retained: Vec<RetainedDraft> = Vec::new();
    // ACCUMULATED OBJECTIONS (round-8, owner order): every rejection reason this loop has raised so far.
    // Each regenerate hint carries the newest objection PLUS this list as must-stay-fixed, so a retry can
    // never reintroduce an earlier violation (the round-7 gloss whack-a-mole).
    let mut objections: Vec<String> = Vec::new();

    loop {
        // AUTO-GLOSS KNOWN LEXICON TERMS (owner ruling) — runs BEFORE the guard vector so `vocabulary_issue`
        // below sees glossed text. A bare lexicon term is deterministically glossed with its canonical gloss
        // rather than rejected (which would burn a whole regeneration and could kill an otherwise-good card);
        // only non-lexicon jargon and banned synonyms still reject. See [`auto_gloss_known_terms`]. NO-NAMES
        // REPAIR (WAVE D) — same seam, same reasoning as the auto-gloss below it: a bare identifier the card
        // can honestly describe is REWRITTEN into the floors' "a file named …" form instead of burning a
        // regeneration on a class the writer demonstrably cannot converge on (card-quality-regen run
        // 33003635270 spent all three rounds on it). See [`describe_bare_identifiers`].
        if let Some(c) = best.as_mut() {
            describe_bare_identifiers(c, action, facts);
            auto_gloss_known_terms(c);
        }
        let candidate = match best.as_ref() {
            Some(c) => c,
            None => {
                // The writer never produced a shippable draft (down / kept
                // failing the shippability gate) → honest fallback + log. We do
                // NOT ship the generic floor.
                eprintln!(
                    "[grandma-prose-dyn] writer produced no shippable draft — \
                     shipping HONEST fallback + logging."
                );
                verdicts.push(serde_json::json!({
                    "attempt": attempts, "verdict": "writer_no_draft",
                }));
                let fallback = substantive_fallback_prose(action, tool_name, facts);
                log_failure(log_path, action, options, &fallback, &verdicts, "writer_no_draft");
                return finalize("writer_no_draft", attempts, fallback, String::new());
            }
        };

        // CG-1 CONTRADICTION GUARD — deterministic, runs BEFORE the LLM grade
        // (a contradicting draft is rejected for free, no Sonnet spend). The
        // check sees the WHOLE card (all four fields) because the live leaks
        // sat in `the_other_side`, which the grader below never reads. A
        // contradiction is treated exactly like a grader FAIL: regenerate with
        // the precise reason as the hint; on exhaustion, the substantive floor
        // (which the permission-card writer relabels to the CARD-4 LABELED
        // incomplete floor) — never a card that launders an escalation.
        let contradiction = harmless_contradiction(reviewer_findings, candidate);
        // VOCABULARY RULE (content-bar rule 5): reject an invented baby-word ("checkpoint"/"shared server")
        // or a bare technical term with no plain-English gloss — same FAIL semantics (regenerate with the
        // precise hint, floor on exhaustion).
        //
        // PERMISSION-PATH COUPLING (reviewer nit): this loop (`ensure_grandma_prose_dynamic_*`) is the
        // PERMISSION-card writer's; the decision/menu writers use `ensure_grandma_prose_with`, which runs
        // only the banned-boilerplate guard. If a future decision/menu writer is ever routed through THIS
        // loop, gate the vocabulary guard behind a permission-only flag (or move it into the caller's
        // `extra_guard`) before doing so — do NOT let a menu card inherit it wholesale. CONVERGENCE (fresh-20
        // card #15): collect EVERY deterministic guard failure into ONE combined hint instead of surfacing
        // only the first. The loop has few regenerations (MAX_RETRIES); a draft failing several guards used
        // to burn one whole attempt PER issue (fix the contradiction, get rejected for vocabulary, …) and
        // exhaust to the floor on any compound command. One complete hint lets a single regeneration fix
        // everything. Guards, in order: CG-1 contradiction; banned canned filler/closers (content-bar rule 4
        // + the fresh-20 closer ban); vocabulary (content-bar rule 5 — all violations already combined by
        // `vocabulary_issue`); NO-NAMES (bare invented identifiers, all offenders in one hint);
        // anti-boilerplate repetition; the caller-supplied extra guard. THE GUARDS, SPLIT BY CLASS. `safety`
        // objections DISQUALIFY the draft from the ranking round outright — see [`GuardIssues`]. Everything
        // else is a real problem the ranking round weighs against shipping nothing.
        //
        // The whole-card length check now fires only past [`CARD_WORD_HARD_CEILING`] (owner ruling), so it is
        // an ordinary substance objection with no special case: the `pure_overage_reject` branch that used to
        // sit here is GONE along with the surgical trim hints, because there is no longer a common class of
        // "content-complete but eight words over" draft for it to serve.
        let caller = extra_guard
            .as_mut()
            .map(|g| g(candidate))
            .unwrap_or_default();
        let mut issues = GuardIssues {
            // CG-1: a draft calling an escalated action harmless does not just
            // read badly, it inverts the reviewer's finding.
            //
            // BARE PR/ISSUE NUMBERS are SAFETY too, and this was CORRECTED from `substance` on review. Both of
            // the arguments for the softer class turned out to be wrong:
            //
            // 1. "The ranker can judge it" — IT CANNOT, ON EVERY PATH. The
            //    `RankOutcome::Unavailable` arm ships `eligible[len()-1]` with
            //    NO judgement at all; it never consults the brief. So no wording
            //    of the ranker's question can reach a ranker outage, and a card
            //    identified only as "#350" shipped in a probe that made the
            //    ranker unavailable. The SAFETY class is a deterministic filter
            //    applied at RETENTION, so it is the only mechanism that holds on
            //    BOTH shipping paths — which is what this vector is for.
            // 2. "A deterministic check cannot tell an identifier from a locator" — `bare_reference_issue`
            //    ALREADY DOES, and POSITIONALLY rather than semantically: `collect_bare_references` ignores any
            //    `#NNN` inside parentheses, so "the rollback record" returns None today and "roll back to #350"
            //    does not. It fires only and precisely on the banned shape, so the over-fire risk that justified
            //    the softer class does not exist.
            //
            // The owner's rule has no "unless the ranker approves" clause: a
            // number he cannot decode forces him to approve ON TRUST, which is
            // informed consent failing quietly. When all three drafts trip this,
            // the honest failure card ships with the raw command — which is the
            // better product, not a worse one.
            safety: contradiction
                .into_iter()
                .chain(bare_reference_issue(candidate))
                .chain(caller.safety)
                .collect(),
            substance: [
                word_budget_issue(candidate),
                banned_boilerplate(candidate),
                conditional_hedge_issue(candidate),
                // ROUND-10 defect class B: unresolvable hedges as the reason-for-
                // asking are a deterministic reject (resolve-or-state-concrete-risk).
                unresolved_hedge_issue(candidate),
                // MARKDOWN-EMPHASIS: bare __name__/**name** in a body renders as bold/italic on the phone —
                // wrap-in-backticks hint.
                bare_emphasis_issue(candidate),
                vocabulary_issue(candidate),
                undescribed_identifier_issue(candidate),
                repeated_boilerplate(candidate, recommendation),
            ]
            .into_iter()
            .flatten()
            .collect(),
        };
        issues.substance.extend(caller.substance);
        let deterministic = issues.clone();
        let outcome = if let Some(reason) = issues.joined() {
            eprintln!("[grandma-prose-dyn] DETERMINISTIC REJECT — {reason}; rejecting draft.");
            log_discarded_draft("deterministic", &reason, attempts, candidate);
            GradeOutcome::Fail { reason }
        } else {
            // ROUND-8 fix A: a PURE grader-infra failure (timeout/spawn — no
            // content verdict) is retried with a fresh spawn before the
            // Unavailable fallback applies; a real FAIL is never re-rolled.
            grade_with_infra_retries(
                grade,
                &candidate.headline,
                &candidate.work_context,
                attempts,
                Some(deadline),
                &mut verdicts,
            )
        };
        match outcome {
            GradeOutcome::Pass { reason } => {
                eprintln!("[grandma-prose-dyn] PASS ({reason}) — shipping Sonnet-written card.");
                return finalize("pass", attempts, best.unwrap(), String::new());
            }
            GradeOutcome::Unavailable { reason } => {
                // GRADER-INFRA FAIL-OPEN — DELIVERY IS NEVER HELD HOSTAGE TO THE GRADER (supersedes the NO-FLOOR
                // wait-out-the- storm behaviour on THIS infra-timeout path). The writer produced a NEVER-REJECTED
                // draft; the JUDGE could not run (timeout / spawn / CLI) even after the in-call GRADER_INFRA_RETRIES
                // fresh spawns. SHIP THE WRITER'S DRAFT NOW, flagged quality-unverified — a card that reaches the
                // customer slightly-ungraded is far better than a perfect card that never arrives. The live failure
                // this fixes: a production-deploy card never reached the user's phone (`push_attempts=0`) because
                // this branch waited out a 75s-timeout grader storm until the wall clock minted the discuss-only
                // ASSESSMENT-FAILED card. This is DISTINCT from a content FAIL, which is a real quality veto and
                // still never ships (see the Fail arm). The distinct "grader_unavailable_shipped" outcome is treated
                // as deliverable by `WriterLoopReport::shippable_writer_card`, so the permission caller ships the
                // writer's prose, NOT the assessment-failed card.
                verdicts.push(serde_json::json!({
                    "attempt": attempts, "verdict": "grader_unavailable_shipped",
                    "reason": reason, "grader_unverified": true,
                }));
                eprintln!(
                    "[grandma-prose-dyn] grader UNAVAILABLE ({reason}) after the in-call \
                     infra retries — SHIPPING the writer's never-rejected draft \
                     (quality-unverified); delivery is not held hostage to the grader."
                );
                log_failure(log_path, action, options, candidate, &verdicts, "grader_unavailable_shipped");
                return finalize(
                    "grader_unavailable_shipped", attempts, best.unwrap(), String::new(),
                );
            }
            GradeOutcome::Fail { reason } => {
                verdicts.push(serde_json::json!({
                    "attempt": attempts, "verdict": "fail", "reason": reason.clone(),
                }));
                // RETAIN THE DRAFT. Every rejected draft is KEPT, with the objection that rejected it and the class
                // of that objection, so the ranking round below compares the real texts rather than judging from
                // memory or from the last one only. Before this, each rejection DELETED the draft it rejected — which
                // is why a card that was 80% right on round one could end up as "I couldn't assess this step".
                //
                // A draft that breaks the deterministic CARD CONTRACT is
                // DISQUALIFIED too, not just a SAFETY-class one: it can never
                // ship, so it can never be a candidate. See
                // [`card_contract_issues`].
                retained.push(RetainedDraft {
                    prose: candidate.clone(),
                    objection: reason.clone(),
                    disqualified: !deterministic.safety.is_empty()
                        || !card_contract_issues(candidate).is_empty(),
                });
                // THE LOOP IS BOUNDED AT THREE ROUNDS, THEN THE QUESTION CHANGES. Not 25 attempts, and not a clock.
                // When the three substantive rounds are spent the loop stops asking "is this good?" and asks the
                // ranking round "which of these three is best, and is it good enough to act on?".
                //
                // THE WALL CLOCK IS NOW A BACKSTOP, NOT THE CONTROL. It still
                // ends the loop, but it ends it INTO THE RANKING ROUND with the
                // drafts in hand, never into a blank card. That is the whole
                // difference between this and a deadline that throws the work
                // away: measured over all 1,182 delivered cards, 6.7% were
                // force-delivered at almost exactly 100 minutes and a further
                // 3.5% later still — roughly one in ten never completed.
                let rounds_spent = attempts >= CARD_SUBSTANTIVE_ROUNDS;
                let valve_tripped = attempts >= ATTEMPTS_SAFETY_VALVE;
                let clock_spent = Instant::now() >= deadline;
                if rounds_spent || valve_tripped || clock_spent {
                    let why = if rounds_spent {
                        "three rounds spent"
                    } else if clock_spent {
                        "wall-clock backstop reached"
                    } else {
                        "runaway-loop safety valve"
                    };
                    eprintln!(
                        "[grandma-prose-dyn] {why} after {attempts} rounds — the question \
                         now changes: ranking the {} retained draft(s).",
                        retained.len()
                    );
                    return finish_by_ranking(
                        FinishByRanking {
                            action,
                            tool_name,
                            facts,
                            options,
                            log_path,
                            attempts,
                            retained: &retained,
                            rank,
                            verdicts: &mut verdicts,
                            failure_card: None,
                        },
                        &mut finalize,
                    );
                }
                // CONVERGENT hint (round-8): the guards'/grader's precise
                // objection leads, and EVERY earlier objection rides along as
                // must-stay-fixed, so fixing one violation can never reintroduce
                // a previous one.
                let hint = convergent_hint(&reason, &objections);
                objections.push(reason.clone());
                eprintln!(
                    "[grandma-prose-dyn] FAIL ({reason}) — regenerating with the convergent \
                     hint (round {} of {CARD_SUBSTANTIVE_ROUNDS}).",
                    attempts + 1
                );
                log_discarded_draft("grader", &reason, attempts, candidate);
                // ROUND-8 fix E: the regeneration goes through the SAME
                // storm-waiting acquire as the first draft, so one transient
                // spawn blip mid-loop no longer floors the card (r7 #10).
                match acquire_draft_waiting_out_storm_with_hint(deadline, write, &hint) {
                    DraftAcquisition::Draft(fresh) => {
                        best = Some(fresh);
                        attempts += 1;
                    }
                    DraftAcquisition::HardFailure => {
                        eprintln!(
                            "[grandma-prose-dyn] writer HARD failure during regeneration — \
                             shipping HONEST fallback + logging (PIPELINE DEFECT)."
                        );
                        verdicts.push(serde_json::json!({
                            "attempt": attempts, "verdict": "writer_hard_failure",
                        }));
                        let fallback = substantive_fallback_prose(action, tool_name, facts);
                        log_failure(log_path, action, options, &fallback, &verdicts, "writer_hard_failure");
                        return finalize("writer_hard_failure", attempts, fallback, String::new());
                    }
                    DraftAcquisition::TransientExhausted => {
                        eprintln!(
                            "[grandma-prose-dyn] regeneration storm outlasted the wall-clock \
                             budget — shipping HONEST fallback + logging (PIPELINE DEFECT)."
                        );
                        verdicts.push(serde_json::json!({
                            "attempt": attempts, "verdict": "writer_transient_exhausted",
                        }));
                        let fallback = substantive_fallback_prose(action, tool_name, facts);
                        log_failure(log_path, action, options, &fallback, &verdicts, "writer_transient_exhausted");
                        return finalize("writer_transient_exhausted", attempts, fallback, String::new());
                    }
                    DraftAcquisition::AuthLapseExhausted => {
                        eprintln!(
                            "[grandma-prose-dyn] regeneration auth-lapse outlasted the \
                             wall-clock budget (claude still logged out) — shipping HONEST \
                             fallback + logging (PIPELINE DEFECT)."
                        );
                        verdicts.push(serde_json::json!({
                            "attempt": attempts, "verdict": "writer_auth_lapse_exhausted",
                        }));
                        let fallback = substantive_fallback_prose(action, tool_name, facts);
                        log_failure(log_path, action, options, &fallback, &verdicts, "writer_auth_lapse_exhausted");
                        return finalize("writer_auth_lapse_exhausted", attempts, fallback, String::new());
                    }
                    DraftAcquisition::NoDraft => {
                        // No richer generation exists (writer service down / a
                        // stub with no retry classification / unshippable
                        // output with no spawn class) → honest fallback + log.
                        eprintln!(
                            "[grandma-prose-dyn] regenerate produced no fresh shippable prose — \
                             shipping HONEST fallback + logging (PIPELINE DEFECT)."
                        );
                        verdicts.push(serde_json::json!({
                            "attempt": attempts, "verdict": "regenerate_empty",
                        }));
                        let fallback = substantive_fallback_prose(action, tool_name, facts);
                        log_failure(log_path, action, options, &fallback, &verdicts, "regenerate_empty");
                        return finalize("regenerate_empty", attempts, fallback, String::new());
                    }
                }
            }
        }
    }
}

/// Live entry for the dynamic loop: wires the real Sonnet [`grade_card`] judge +
/// the real Sonnet [`crate::card_writer::write_card_prose`] writer. The
/// card path calls THIS. `input` is the writer's real context; `action` +
/// `tool_name` + `facts` + `options` shape the SUBSTANTIVE fallback + the
/// failure-log record. `facts` is the computed concrete stakes (plain English, no
/// raw command) the fallback names when the Sonnet writer can't produce a card.
/// Never blocks; never spends Opus; never ships the generic floor OR the punt.
pub fn ensure_grandma_prose_dynamic(
    input: &crate::card_writer::WriterInput,
    action: &str,
    tool_name: &str,
    facts: &str,
    options: &[String],
) -> CardProse {
    // The bounded, already-scrubbed conversation context that fed the writer —
    // logged with the finalised card so the training set carries the context the
    // card was written from.
    let context_brief = input.context_brief.to_compact_string();
    // QUESTION-AUTHORITATIVE GUARD: when the input carries a question (native prompt / menu), a draft
    // whose graded surface shares NONE of the question's key terms is rejected deterministically BEFORE
    // any Sonnet grading spend, with the mismatch as the regenerate hint — the last-5-turns context must
    // never out-shout the question itself (wrong-topic live card a real ask).
    let question = input.question.clone();
    // THE GRADER IS TOLD WHAT THE WRITER WAS TOLD. This entry serves the native-prompt and menu paths,
    // and BOTH are free prose — neither carries a slot entitlement, so `build_writer_prompt` gave their
    // author the one-paragraph shape rule. Grading them as slotted permission cards failed them for
    // having no labelled voices they were never allowed to write.
    let form = input.card_form();
    let mut grade = move |headline: &str, body: &str| {
        if let Some(reason) = question_prose_mismatch(&question, headline, body) {
            eprintln!("[grandma-prose-dyn] QUESTION-MISMATCH REJECT — {reason}");
            return GradeOutcome::Fail { reason };
        }
        owlka_card_grader::grade_card_of_form(headline, body, None, None, false, form)
    };
    let mut write = |hint: &str| crate::card_writer::write_card_prose(input, hint);
    ensure_grandma_prose_dynamic_with_dataset(
        action,
        tool_name,
        facts,
        options,
        // This entry serves the native-prompt / menu enrichment paths, which
        // carry NO reviewer findings — the CG-1 guard is inert here. The
        // permission-card writer (which DOES hold findings) calls
        // `ensure_grandma_prose_dynamic_with` with them instead.
        "",
        // …and no separately-rendered fixed recommendation either — the
        // repetition guard's cross-field half still runs; the
        // recommendation-duplication half is inert.
        "",
        &context_brief,
        None,
        None, // default dataset path (gate config dir)
        &mut grade,
        &mut write,
        &mut live_rank,
        None,
    )
}


