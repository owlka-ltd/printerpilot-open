//! THE AGENT-REQUESTED DECISION: the one deliberate way an assistant can put a
//! decision in front of the customer after Owlka's reviewer has refused a step.
//!
//! # What produced it
//!
//! He approved, in conversation, making a private repository public. The reviewer refused the step
//! twice. In assisted mode a refusal goes back to the assistant and no card is raised
//! (the card-route rule), so a step he had asked for, and that only he could authorise, had no route
//! to him.
//!
//! # Why this is narrow, and must stay narrow
//!
//! His hardest standing complaint is card VOLUME, and his rule is that
//! over-carding is worse than under-carding. This adds a way to make a card, so
//! every limit here exists to stop a refusal turning into a card by default:
//!
//! * only for a step the reviewer ACTUALLY refused, in this session, by this
//!   assistant, and only that exact step;
//! * only for a step that cannot be undone (a reversible step never cards);
//! * only on purpose, with the assistant's reason in plain English;
//! * never in full auto and never with cards off, where there are no cards.
//!
//! # NOTHING CAPS HOW OFTEN THE CUSTOMER MAY BE ASKED
//!
//! Two limits used to sit here: one request per refused step ("Owlka asks about a refused step once
//! only") and three per session per day. Both refused an urgent printer recovery the user had asked
//! for while he was away from home. Both are DELETED. Over-carding is controlled by the assistant's
//! own judgement (the standing note and the refusal hint say when NOT to use this), never by a cap
//! that stops the owner being asked. What stays is the flood guard that blocks nothing: while a card
//! for the same step is still waiting, a repeat request sends no second card and the assistant is told
//! it is pending ([`pending_reply`]).
//!
//! # Threat model
//!
//! ACCIDENTS and DEAD ENDS, not a deceptive assistant. The assistant's stated
//! reason is taken as sincere and shown to the customer, who decides. Nothing
//! here tries to detect an assistant inventing a reason, and nothing here is
//! evasion-proof. Anthropic's model is the defence against a deceptive one.
//!
//! This module owns the WORDS and the command's shape, so the gate hook, the
//! card and the session's standing instructions cannot drift apart. It decides
//! nothing.

/// The command an assistant runs. It is not a program on the Mac: the gate hook
/// recognises it, answers in its place, and nothing is executed.
pub const COMMAND: &str = "owlka-ask-owner";

/// How long a refusal can be turned into a request. Twenty-four hours: the ask
/// store remembers a decline for the same period, so the two agree. This bounds
/// how long a refusal is REMEMBERED, never how often the customer is asked.
pub const LEDGER_TTL_SECS: u64 = 24 * 60 * 60;

/// The shortest reason accepted. A reason this short cannot say what the
/// customer asked for or why only they can decide.
pub const MIN_REASON_CHARS: usize = 20;

/// The wire key marking an ask row as an agent-requested decision. The ask server stamps [`CARD_NOTE`]
/// on such a card. Its approval is FINAL for that exact step for the same validity window as every
/// other card ("cards should always overrule anything"): no longer single-use.
pub const FIELD: &str = "agent_requested_decision";

/// The code-owned line that opens the card's "why you are being asked" text.
/// Stamped by the ask server, never written by the card writer, so the card
/// cannot fail to say what kind of ask this is.
///
/// Worded to be TRUE whatever the reviewer said. It used to read "after Owlka's reviewer said no", but
/// a step on the fixed list is held for the owner even when the reviewer APPROVES it, and the SV08
/// restart cards then carried "Reviewer(s) approved" under a line saying the reviewer had refused. The
/// card writer could not reconcile the two and every draft was turned down.
pub const CARD_NOTE: &str = "Claude asked you to decide this because Owlka would not run it \
without you. Nothing has run.";

/// The standing instruction every gated session carries about this route.
pub const STANDING_NOTE: &str = "If Owlka's reviewer refuses a step that the person you are \
working for has asked for, or that only they can decide, the refusal names a command, \
`owlka-ask-owner`, that puts the decision to them as a card on their phone. Use it only \
then. Do not use it because you disagree with the reviewer, and do not use it when a \
different approach would do: change the approach instead. It is not a program on this Mac; \
Owlka reads the command and answers in its place.";

/// The FIRST line of a reviewer refusal that can be put to the customer. It carries the step reference
/// and the exact command, so a reader that only sees the start of the refusal still has them: the
/// reviewer's text used to come first, was cut at 500 characters, and took the `owlka-ask-owner
/// <reference>` line with it.
pub fn route_line(reference: &str) -> String {
    format!(
        "Owlka step {reference}. To put this step to the person you are working for as a card, \
         run: {COMMAND} {reference} \"<what they asked for, or why only they can decide>\""
    )
}

/// The FIRST line of a reviewer refusal that cannot be put to the customer:
/// the step reference alone, so it is never lost either.
pub fn step_line(reference: &str) -> String {
    format!("Owlka step {reference}.")
}

/// The paragraph added to a reviewer refusal that can be put to the customer.
pub fn refusal_hint(reference: &str) -> String {
    format!(
        "If the person you are working for has asked for exactly this, or it is a decision \
         only they can make, you can put it to them as a card: run `{COMMAND} {reference} \
         \"<one or two plain sentences saying what they asked for, or why only they can \
         decide>\"`. Do not use it because you disagree with the reviewer. If a different \
         approach would do, take that instead."
    )
}

/// The paragraph added to a reviewer refusal that can NOT be put to the customer, saying why and what
/// to do instead. Before this, such a refusal named no route and gave no reason, so the assistant was
/// left with a refusal that read as if a decision were on its way to the customer when no card
/// existed. Plain words, and never a claim that the customer was asked.
pub fn no_route_note(why: Refusal) -> String {
    match why {
        Refusal::Reversible => "No card was raised: this step can be undone, and Owlka never \
             asks the person you are working for about something that can be undone. Read the \
             reviewer's concern and change your approach."
            .to_string(),
        Refusal::BackgroundAgent => "No card was raised: you are a background agent and cannot \
             ask the owner of this Mac for a decision. Report the refused step and the \
             reviewer's concern to the session that started you."
            .to_string(),
        _ => NO_ROUTE_FALLBACK.to_string(),
    }
}

/// The note on a reviewer refusal when the gate could not tell whether the
/// step may be put to the customer (no card brief, or the refusal ledger could
/// not be written). Never claims a card exists.
pub const NO_ROUTE_FALLBACK: &str = "No card was raised and nothing ran. If the person you \
are working for needs to decide this, ask them in the conversation.";

/// What the assistant is told when the card has been sent.
pub fn sent_reply(reference: &str, ask_id: &str) -> String {
    format!(
        "Owlka step {reference}: Owlka has put this decision to the person you are working for \
         as a card on their phone (ask {ask_id}). This is Owlka's reply to your request, not an \
         error, and nothing has run. Tell them in one line that a card is waiting, then stop \
         retrying the step. When they answer you will be told. If they approve, run the exact \
         same step: their approval is final for that step, and Owlka's reviewer does not \
         re-check it while the approval lasts. If they decline, do not run it."
    )
}

/// What the assistant is told when it asks about a step whose card is still waiting. No second card is
/// sent, and nothing is refused: the first card is the question, and it is still in front of them.
pub fn pending_reply(reference: &str, ask_id: &str) -> String {
    format!(
        "Owlka step {reference}: a card for this exact step is already waiting for the person \
         you are working for (ask {ask_id}), so no second card was sent. Nothing has run. When \
         they answer you will be told. If it is urgent, tell them in the conversation that the \
         card is waiting."
    )
}

/// Every way a request can be turned down. Each reads as plain English to the
/// assistant and says what to do instead.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Refusal {
    /// The command was not in the one accepted shape.
    Malformed,
    /// Full auto: there are no cards.
    FullAuto,
    /// Cards are switched off (standard mode).
    CardsOff,
    /// The card surface is paused by the stop control.
    CardsPaused,
    /// No reviewer refusal of this assistant's is on record under that reference.
    NothingRefused,
    /// The refused step can be undone, so it is never a card.
    Reversible,
    /// The step belongs to a background agent, which cannot ask the customer.
    BackgroundAgent,
    /// The card could not be sent.
    NotSent,
}

impl Refusal {
    /// The short token written to the decisions log for this outcome.
    pub fn outcome(self) -> &'static str {
        match self {
            Refusal::Malformed => "decision_request_malformed",
            Refusal::FullAuto => "decision_request_refused_full_auto",
            Refusal::CardsOff => "decision_request_refused_cards_off",
            Refusal::CardsPaused => "decision_request_refused_cards_paused",
            Refusal::NothingRefused => "decision_request_refused_nothing_refused",
            Refusal::Reversible => "decision_request_refused_reversible",
            Refusal::BackgroundAgent => "decision_request_refused_background_agent",
            Refusal::NotSent => "decision_request_not_sent",
        }
    }

    /// What the assistant is told.
    pub fn message(self) -> String {
        match self {
            Refusal::Malformed => format!(
                "Owlka could not read that request, so nothing was sent. The only accepted \
                 form is `{COMMAND} <reference> \"<reason>\"` on its own, with nothing else \
                 on the line: the reference comes from the reviewer's refusal of the step, \
                 and the reason is one or two plain sentences (at least {MIN_REASON_CHARS} \
                 characters) saying what the person you are working for asked for, or why \
                 only they can decide."
            ),
            Refusal::FullAuto => "Full auto is on, and in full auto Owlka sends no approval \
                 cards, so no card was sent. If you need a decision from the person you are \
                 working for, ask them in the conversation."
                .to_string(),
            Refusal::CardsOff => "Approval cards are switched off on this Mac, so no card was \
                 sent. If you need a decision from the person you are working for, ask them \
                 in the conversation."
                .to_string(),
            Refusal::CardsPaused => "Owlka's approval cards are paused at the moment, so no \
                 card was sent and nothing ran. Ask the person you are working for in the \
                 conversation instead."
                .to_string(),
            Refusal::NothingRefused => "No card was sent. Owlka has no record of its reviewer \
                 refusing a step of yours under that reference in this session in the last \
                 day. This route exists only for a step the reviewer has just refused, and \
                 only for that exact step: it cannot be used in advance or for a different \
                 step. If you need a decision, ask in the conversation."
                .to_string(),
            Refusal::Reversible => "No card was sent. The step the reviewer refused can be \
                 undone, and Owlka never asks the person you are working for about something \
                 that can be undone. Read the reviewer's concern and change your approach."
                .to_string(),
            Refusal::BackgroundAgent => "No card was sent. You are a background agent and \
                 cannot ask the owner of this Mac for a decision. Stop, and report the \
                 refused step and the reviewer's concern to the session that started you."
                .to_string(),
            Refusal::NotSent => "Owlka could not send the card, so the person you are working \
                 for has NOT been asked and nothing ran. You can ask again. \
                 Tell them in the conversation what you need decided."
                .to_string(),
        }
    }
}

/// A well-formed request, as typed by the assistant.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Request {
    /// The reference the refusal named.
    pub reference: String,
    /// The assistant's reason, in its own words.
    pub reason: String,
}

/// Is this shell command an attempt to use the route at all? True for any
/// command whose first word is [`COMMAND`], well-formed or not, so that a
/// malformed attempt is answered with the usage text instead of being run.
pub fn is_request(command: &str) -> bool {
    command.split_whitespace().next() == Some(COMMAND)
}

/// Parse `owlka-ask-owner <reference> "<reason>"`.
///
/// The WHOLE command must be that one form: a reference, then a reason that is
/// either one quoted string or plain words with no shell punctuation. Anything
/// else is `None`, which the hook answers with [`Refusal::Malformed`] and runs
/// nothing, so a request chained to another command never has a half that runs.
pub fn parse(command: &str) -> Option<Request> {
    let rest = command.trim().strip_prefix(COMMAND)?;
    if !rest.starts_with(char::is_whitespace) {
        return None;
    }
    let rest = rest.trim_start();
    let (reference, reason) = rest.split_once(char::is_whitespace)?;
    if reference.is_empty() || !reference.chars().all(|c| c.is_ascii_alphanumeric()) {
        return None;
    }
    let reason = unquote(reason.trim())?;
    let reason = reason.split_whitespace().collect::<Vec<_>>().join(" ");
    if reason.chars().count() < MIN_REASON_CHARS {
        return None;
    }
    Some(Request { reference: reference.to_string(), reason })
}

/// One quoted string (single or double quotes, closed at the very end), or bare
/// words carrying no shell punctuation.
fn unquote(s: &str) -> Option<String> {
    let mut chars = s.chars();
    match chars.next()? {
        q @ ('"' | '\'') => {
            let mut out = String::new();
            let mut escaped = false;
            let mut closed = false;
            for c in chars {
                if closed {
                    return None; // text after the closing quote
                }
                if escaped {
                    out.push(c);
                    escaped = false;
                } else if c == '\\' && q == '"' {
                    escaped = true;
                } else if c == q {
                    closed = true;
                } else {
                    out.push(c);
                }
            }
            closed.then_some(out)
        }
        _ => {
            const SHELL_PUNCTUATION: &[char] =
                &[';', '&', '|', '<', '>', '$', '`', '(', ')', '"', '\'', '\\', '\n'];
            (!s.contains(SHELL_PUNCTUATION)).then(|| s.to_string())
        }
    }
}

/// The reference a refusal names for a step: eight characters of the step's
/// gate key, which is a hash of the exact command or edit.
///
/// A gate key is written `hook:<16 hex>`. The label before the colon is the same for every step, so it
/// is skipped: taking the first eight characters of the whole key would spend four of them on the word
/// `hook` and leave two refused steps in one session a 1-in-65,536 chance of sharing a reference
/// (found in review).
pub fn reference_for(gate_key: &str) -> String {
    let hash = gate_key.rsplit(':').next().unwrap_or(gate_key);
    hash.chars().filter(|c| c.is_ascii_alphanumeric()).take(8).collect()
}

/// Put [`CARD_NOTE`] at the head of the card's "why you are being asked" text.
/// Idempotent, so a card that is rewritten (an "Explain this" tap) carries the
/// note once.
pub fn with_card_note(why_gated: &str) -> String {
    let body = why_gated.trim();
    if body.starts_with(CARD_NOTE) {
        return body.to_string();
    }
    if body.is_empty() {
        return CARD_NOTE.to_string();
    }
    format!("{CARD_NOTE}\n\n{body}")
}

