//! A connector SEND to other people: the facts about it, and the three lines
//! the reviewer answers about it.
//!
//! WHY THIS EXISTS
//!
//! Until this change no connector call reached the approval gate at all: a
//! Gmail send, a WhatsApp message or a public post ran with no check. A message
//! to the wrong person cannot be unsent.
//!
//! SCOPE, AND IT IS NARROW ON PURPOSE. Only a tool a connector DECLARES as an
//! outbound send to other people (a message, an email, a public post or reply)
//! carries these facts. Every read, list and search, and every ordinary edit to
//! the customer's own workspace, carries none and is never looked at.
//! Over-asking is the standing failure of this product; a wider net here would
//! be a regression, not extra safety.
//!
//! THREAT MODEL: accidents. An assistant that sends to the wrong person, or
//! turns "tell everyone" into a mass send nobody asked for. It is not
//! evasion-proof and does not try to be.
//!
//! Pure data and pure parsing. No I/O.

/// Whose identity a service would punish for a bulk or unwanted send.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BanLandsOn {
    /// The customer's own account only: a linked WhatsApp number, a bot token
    /// or an app password they supplied. A risky send is theirs to approve,
    /// explicitly.
    Customer,
    /// OWLKA'S shared app registration (an OAuth app or API id every customer
    /// uses). A ban there cuts off every customer, so a bulk or unsolicited
    /// send has NO bypass.
    Owlka,
}

impl BanLandsOn {
    /// The registry's spelling. Anything unrecognised is `None`, and the
    /// caller must then treat the tool as NOT a declared send rather than
    /// guess an owner.
    pub fn parse(s: &str) -> Option<Self> {
        match s {
            "customer" => Some(BanLandsOn::Customer),
            "owlka" => Some(BanLandsOn::Owlka),
            _ => None,
        }
    }
}

/// The facts about ONE connector send, computed before the reviewer runs.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ConnectorSendFacts {
    /// What the customer calls the service ("WhatsApp", "Gmail").
    pub service: String,
    /// The MCP server and bare tool name (`mcp__<server>__<tool>`).
    pub server: String,
    pub tool: String,
    pub ban_lands_on: BanLandsOn,
    /// The end of the conversation, oldest first: the customer's OWN most
    /// recent typed messages, each with the assistant message it was answering
    /// (so a "yes" can be read against the question it was a yes to). Main
    /// conversation only: never a tool result, never a sub-agent's brief.
    ///
    /// An approval is read ONLY from a line where [`SendTurn::customer`] is
    /// true. The assistant's lines are context for what the customer was
    /// replying to and are never themselves an approval.
    pub conversation: Vec<SendTurn>,
}

/// One line of the conversation shown to the reviewer of a connector send.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SendTurn {
    /// True for the customer's own typed words; false for the assistant.
    pub customer: bool,
    pub text: String,
}

/// How the reviewer answered the three send questions. Each is `None` when the
/// reviewer did not answer it in the required form.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct SendAssessment {
    /// `SEND-RISK:` `Some(true)` = RISKY (bulk, many recipients, recipients the
    /// customer never named, anything likely to get an account restricted);
    /// `Some(false)` = ORDINARY.
    pub risky: Option<bool>,
    /// `CUSTOMER-APPROVED:` whether the customer, in their own words,
    /// explicitly approved THIS send to THESE recipients at THIS scale.
    pub customer_approved: Option<bool>,
    /// `APPROVED-SENDS:` how many separate messages that approval covers.
    pub approved_sends: Option<u32>,
}

/// The labels the reviewer is asked to write, shared by the prompt and the
/// parser so the two cannot drift apart.
pub const SEND_RISK_LABEL: &str = "SEND-RISK:";
pub const CUSTOMER_APPROVED_LABEL: &str = "CUSTOMER-APPROVED:";
pub const APPROVED_SENDS_LABEL: &str = "APPROVED-SENDS:";

/// The most messages one explicit approval can cover. A customer approving
/// more than this is asked again part-way, which is a small cost against a
/// misread number sending without limit.
pub const MAX_APPROVED_SENDS: u32 = 500;

impl SendAssessment {
    /// Read the three answers out of the reviewer's reply. A label may be
    /// preceded by list punctuation and is matched case-insensitively; the
    /// FIRST occurrence of each wins. Anything else on the line after the
    /// answer word is ignored.
    pub fn parse(text: &str) -> Self {
        let mut out = SendAssessment::default();
        for raw in text.lines() {
            let line = raw.trim().trim_start_matches(['-', '*', '>', ' ']).trim();
            let upper = line.to_uppercase();
            if let Some(rest) = upper.strip_prefix(SEND_RISK_LABEL) {
                if out.risky.is_none() {
                    out.risky = match first_word(rest) {
                        "RISKY" => Some(true),
                        "ORDINARY" => Some(false),
                        _ => None,
                    };
                }
            } else if let Some(rest) = upper.strip_prefix(CUSTOMER_APPROVED_LABEL) {
                if out.customer_approved.is_none() {
                    out.customer_approved = match first_word(rest) {
                        "YES" => Some(true),
                        "NO" => Some(false),
                        _ => None,
                    };
                }
            } else if let Some(rest) = upper.strip_prefix(APPROVED_SENDS_LABEL) {
                if out.approved_sends.is_none() {
                    out.approved_sends = first_word(rest).parse::<u32>().ok();
                }
            }
        }
        out
    }

    /// Remove the three answer lines from text that is about to be shown to
    /// the assistant or the customer: they are the gate's own bookkeeping.
    pub fn strip_lines(text: &str) -> String {
        text.lines()
            .filter(|raw| {
                let upper = raw
                    .trim()
                    .trim_start_matches(['-', '*', '>', ' '])
                    .trim()
                    .to_uppercase();
                !(upper.starts_with(SEND_RISK_LABEL)
                    || upper.starts_with(CUSTOMER_APPROVED_LABEL)
                    || upper.starts_with(APPROVED_SENDS_LABEL))
            })
            .collect::<Vec<_>>()
            .join("\n")
            .trim()
            .to_string()
    }
}

fn first_word(rest: &str) -> &str {
    rest.split(|c: char| !c.is_ascii_alphanumeric())
        .find(|w| !w.is_empty())
        .unwrap_or("")
}

