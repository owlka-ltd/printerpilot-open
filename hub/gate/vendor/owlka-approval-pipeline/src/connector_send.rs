//! THE CONNECTOR-SEND ARM: a message, an email or a public post to other
//! people is read by the reviewer before it goes.
//!
//! WHAT REACHES HERE. Only an action whose facts carry
//! [`ComputedFacts::connector_send`]: a tool a connector DECLARES as an
//! outbound send. Every read on a connector, and every ordinary edit to the
//! customer's own workspace, never reaches the gate at all.
//!
//! THE OUTCOMES, AND THERE IS NO CARD AMONG THEM. A card is for a CEO decision
//! (money); "did you mean to send this?" is a question the assistant asks in
//! the conversation. So, in assisted AND in full auto:
//!
//!   * the reviewer APPROVES an ordinary send            -> it is sent;
//!   * the reviewer has a concern                        -> denied back to the
//!     assistant with the concern, to fix or to ask the customer;
//!   * the send is RISKY (bulk, unnamed recipients) and the customer's own
//!     words explicitly approve THAT send, on their OWN account -> it is sent,
//!     and the connector is told so ([`Decision::ExplicitlyApprovedSend`]);
//!   * the send is RISKY and not explicitly approved      -> denied back, and
//!     the assistant must ask;
//!   * the send is RISKY under OWLKA'S shared app registration -> refused,
//!     whatever the customer said. A ban there cuts off every customer;
//!   * the reviewer could not run, or did not answer the three questions
//!     -> NOT sent, and the assistant is told it has not gone.
//!
//! WHY THE ROUTING IS HERE AND NOT IN THE REVIEWER'S VERDICT WORD. The reviewer
//! answers three narrow questions in a fixed form
//! ([`SendAssessment`]). What follows from the answers is decided by the match
//! below, which is ordinary code and is tested as such. In particular "no
//! bypass on Owlka's registration" does not rest on a model choosing CHANGES.
//!
//! FAIL DIRECTION. Every path that is not a positive, well-formed approval
//! ends in "not sent, and here is why". Nothing here can turn an unreadable or
//! missing answer into a send.
//!
//! THREAT MODEL: accidents. An assistant that sends to the wrong person or
//! turns "tell everyone" into a mass send nobody asked for. Not a defence
//! against a customer or an assistant that sets out to mislead the reviewer.

use owlka_approval_contract::{
    ActionContext, BanLandsOn, ComputedFacts, ConnectorSendFacts, Decision, DecisionArm, Reviewer,
    ReviewerDecision, ReviewerVerdict, SendAssessment, SessionMode,
};

/// Decide one connector send. `facts.connector_send` must be `Some`; the
/// caller checks.
pub(crate) fn decide<R: Reviewer>(
    ctx: &ActionContext,
    reviewer: &R,
    facts: &ComputedFacts,
    send: &ConnectorSendFacts,
) -> (Decision, DecisionArm) {
    let verdict = reviewer.review(ctx, facts);
    route(send, &verdict, matches!(ctx.mode, SessionMode::FullAuto))
}

/// The deterministic half: the reviewer's verdict and its three answers in,
/// one decision out. Pure, so every row of the table above is a unit test.
pub fn route(
    send: &ConnectorSendFacts,
    verdict: &ReviewerVerdict,
    run_unattended: bool,
) -> (Decision, DecisionArm) {
    let service = send.service.as_str();
    // The reviewer never looked: no leg ran, or none returned a verdict.
    let reviewed = verdict.legs.iter().any(|l| l.decision.is_some());
    if !reviewed {
        return (
            Decision::ReviewerDeniedToAgent { reason: not_checked_reason(service), card_brief: None },
            DecisionArm::ConnectorSendNotChecked,
        );
    }
    // Read the three answers from what the legs actually wrote. The FIRST
    // leg that answered a question wins (the action gate runs one leg).
    let mut answers = SendAssessment::default();
    for leg in &verdict.legs {
        let a = SendAssessment::parse(&leg.summary);
        answers.risky = answers.risky.or(a.risky);
        answers.customer_approved = answers.customer_approved.or(a.customer_approved);
        answers.approved_sends = answers.approved_sends.or(a.approved_sends);
    }
    let concern = SendAssessment::strip_lines(&verdict.reasoning);
    let approve = matches!(verdict.decision, ReviewerDecision::Approve);

    match (answers.risky, send.ban_lands_on) {
        // OWLKA'S SHARED REGISTRATION: a risky send has NO bypass. Checked
        // first, and on the risk answer alone: neither an APPROVE verdict nor
        // an explicit customer approval can reach past it.
        (Some(true), BanLandsOn::Owlka) => (
            Decision::ReviewerDeniedToAgent { reason: shared_app_reason(service, &concern), card_brief: None },
            DecisionArm::ConnectorSendRefusedSharedApp,
        ),
        // THE CUSTOMER'S OWN ACCOUNT: a risky send goes only on an explicit
        // approval AND an Approve. Either one missing sends it back to ask.
        (Some(true), BanLandsOn::Customer) => {
            if approve && answers.customer_approved == Some(true) {
                let sends = answers
                    .approved_sends
                    .unwrap_or(1)
                    .clamp(1, owlka_approval_contract::MAX_APPROVED_SENDS);
                (
                    Decision::ExplicitlyApprovedSend { run_unattended, sends },
                    DecisionArm::ConnectorSendExplicitlyApproved,
                )
            } else {
                (
                    Decision::ReviewerDeniedToAgent { reason: ask_first_reason(service, &concern), card_brief: None },
                    DecisionArm::ConnectorSendBounced,
                )
            }
        }
        // AN ORDINARY SEND: the reviewer's verdict decides.
        (Some(false), _) => {
            if approve {
                (
                    Decision::ReviewerApproved { run_unattended },
                    DecisionArm::ConnectorSendApproved,
                )
            } else {
                (
                    Decision::ReviewerDeniedToAgent { reason: concern_reason(service, &concern), card_brief: None },
                    DecisionArm::ConnectorSendBounced,
                )
            }
        }
        // The reviewer gave a verdict but did not say whether the send is
        // risky. A concern is still a concern and is passed on; an approval
        // that skipped the question is not an approval of anything, so the
        // send does not go.
        (None, _) => {
            if approve {
                (
                    Decision::ReviewerDeniedToAgent { reason: not_checked_reason(service), card_brief: None },
                    DecisionArm::ConnectorSendNotChecked,
                )
            } else {
                (
                    Decision::ReviewerDeniedToAgent { reason: concern_reason(service, &concern), card_brief: None },
                    DecisionArm::ConnectorSendBounced,
                )
            }
        }
    }
}

// The reasons below are read by the assistant and, through it, by the
// customer. Plain words, and each one says what to do next.

fn with_concern(lead: String, concern: &str) -> String {
    if concern.trim().is_empty() {
        lead
    } else {
        format!("{lead}\n\nWhat the reviewer said:\n{}", concern.trim())
    }
}

fn concern_reason(service: &str, concern: &str) -> String {
    with_concern(
        format!(
            "Owlka did not send this through {service}. A message cannot be unsent, so Owlka's \
             reviewer reads every send first, and it was not satisfied that this is what was asked \
             for. Nothing was sent. If the reviewer is right, fix it and send again. If you are \
             sure this is what was asked for, ask in the conversation, saying exactly what you \
             will send and to whom, and send it once they say yes."
        ),
        concern,
    )
}

fn ask_first_reason(service: &str, concern: &str) -> String {
    with_concern(
        format!(
            "Owlka did not send this through {service} yet. It looks like a bulk send, or a send \
             to people who were not named, and that is what gets a {service} account restricted. \
             It is their account, so they can approve it, but only in their own words. Ask them in \
             the conversation, saying exactly what will be sent, to whom and to how many, and \
             send it again only after they say yes to exactly that. Do not split it up or reword \
             it to get past this. Nothing was sent."
        ),
        concern,
    )
}

fn shared_app_reason(service: &str, concern: &str) -> String {
    with_concern(
        format!(
            "Owlka will not send this through {service}. It looks like a bulk or unsolicited send, \
             and Owlka's connection to {service} is one registration shared by every Owlka \
             customer. If {service} banned it for a send like this, every customer would lose \
             {service}, so Owlka does not send in bulk there even when asked. Say this plainly to \
             the person you are working for. A single message to someone they named is fine, and \
             they can still send a bulk message themselves from {service} directly. Nothing was \
             sent."
        ),
        concern,
    )
}

fn not_checked_reason(service: &str) -> String {
    format!(
        "Owlka could not check this {service} send, so it was NOT sent. A message cannot be \
         unsent, so Owlka's reviewer reads every send first, and this time the reviewer did not \
         give a usable answer (it may be busy, switched off, or out of allowance). Nothing was \
         lost. Try the same send once more. If it is refused again, tell the person you are \
         working for that the message has not gone and that Owlka's reviewer is not answering."
    )
}

