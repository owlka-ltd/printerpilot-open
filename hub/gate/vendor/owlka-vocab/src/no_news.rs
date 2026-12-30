//! THE NO-NEWS SENTINEL GRAMMAR, shared (moved here from the desktop app's
//! `rpc_engine/transcript/no_news.rs`, which keeps the display rules, the extra-phrases file and the
//! full history).
//!
//! It is shared because a second reader needs the SAME answer: the connector-send
//! reviewer's view of the conversation (`owlka-context-brief`'s
//! `recent_customer_exchange`) must not pair a customer's "yes" with a
//! background-notification filler instead of the question it answered.

/// The one text the assistant uses to say "nothing for you". Owlka hides it.
pub const NO_NEWS_SENTINEL: &str = "Nothing new for you; this is still in progress.";

/// THE NON-RESPONSE LIST — whole-turn replies that carry nothing for the
/// customer, besides the sentinel grammar below. Matched EXACTLY against the
/// whole turn after [`normalise`] (case, surrounding whitespace, markdown
/// wrapping and trailing punctuation ignored), never as a prefix, so "No action
/// needed. The hub restarted." is shown. Extend it here, and only here.
///
/// Counts: replies to background notifications across every past session, mined. Empty / whitespace /
/// zero-width-only turns (138, the largest single cause) are handled by [`normalise`] returning "".
/// "Nothing new." (68), "Nothing new for you here; this is still in progress." (24) and the canonical
/// sentinel are covered by the sentinel grammar.
///
/// DELIBERATELY NOT HERE: "Acknowledged." (it must still be shown); "You've hit your session/weekly
/// limit" and "Prompt is too long … compaction failed" (real bad news); anything with content after
/// the phrase.
pub const NON_RESPONSES: &[&str] = &[
    "nothing to act on",     // 28
    "no response requested", // 8
    "still running",         // 5
    "nothing needing you",   // 3
    "no change",             // 2
    "still waiting",         // 2
    "holding",               // 2
    "no action needed",      // 1
];

/// Characters that draw nothing. Rust's `trim` does not treat these as
/// whitespace, so a turn made of them would otherwise be an empty bubble.
fn is_invisible(c: char) -> bool {
    matches!(
        c,
        '\u{200B}' | '\u{200C}' | '\u{200D}' | '\u{2060}' | '\u{FEFF}'
    )
}

/// What may follow "nothing new [for you [here]]" after a separator. Closed list:
/// anything not here is content, and content is shown.
const TAILS: &[&str] = &[
    "this is still in progress",
    "still in progress",
    "it is still in progress",
    "it's still in progress",
    "work is still in progress",
    "this is still running",
    "still running",
    "still working",
    "still working on it",
];

/// Separators allowed between the head and the tail.
const SEPARATORS: &[&str] = &[";", ",", ".", ":", "—", "–", "-"];

/// Lower-case, whitespace-collapsed, with surrounding markdown emphasis and
/// trailing punctuation removed.
pub fn normalise(text: &str) -> String {
    let visible: String = text.chars().filter(|c| !is_invisible(*c)).collect();
    let mut s = visible.trim();
    // `*Nothing new.*`, `_Nothing new._`, `` `Nothing new.` ``.
    loop {
        let t = s
            .trim_matches(|c: char| c == '*' || c == '_' || c == '`')
            .trim();
        if t.len() == s.len() {
            break;
        }
        s = t;
    }
    let collapsed = s.split_whitespace().collect::<Vec<_>>().join(" ");
    collapsed
        .to_lowercase()
        .trim_end_matches(|c: char| ".!;:,…".contains(c) || c.is_whitespace())
        .to_string()
}


/// The built-in list and sentinel grammar, on an already-[`normalise`]d turn.
pub fn built_in_match(s: &str) -> bool {
    if NON_RESPONSES.contains(&s) {
        return true;
    }
    let Some(mut rest) = s.strip_prefix("nothing new") else {
        return false;
    };
    if let Some(r) = rest.strip_prefix(" for you") {
        rest = r;
    }
    if let Some(r) = rest.strip_prefix(" here") {
        rest = r;
    }
    if rest.is_empty() {
        return true;
    }
    // Optional space before the separator (`Nothing new — still running`).
    let rest = rest.strip_prefix(' ').unwrap_or(rest);
    for sep in SEPARATORS {
        if let Some(tail) = rest.strip_prefix(sep) {
            let tail = tail.trim();
            return TAILS.contains(&tail);
        }
    }
    false
}

/// The built-in half of the desktop's `is_no_news_sentinel`: a turn with
/// nothing visible, the sentinel grammar, or exactly one of [`NON_RESPONSES`].
/// Does NOT read the extra-phrases file (that is the app's, by design).
pub fn is_built_in_no_news(text: &str) -> bool {
    let s = normalise(text);
    s.is_empty() || built_in_match(&s)
}


