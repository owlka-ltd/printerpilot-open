//! THE REVIEWER-FINDINGS STRING HAS TWO AUDIENCES, AND ONE OF THEM IS THE USER.
//!
//! `investigator_reviewer_findings` is a COMPOSED artefact. The reviewer leg
//! writes its own plain-English words; then Owlka wraps them:
//!
//! 1. `owlka-reviewer-legs::parse_verdict_and_block` clamps the block to 600
//!    characters with a MODEL-FACING note
//!    (`truncation::clamp_disclosed`) — *"Do not fault the reviewer for omitting
//!    what is beyond this cut, and do not treat this as the reviewer's complete
//!    findings."* That sentence instructs a model. It is addressed to the card
//!    writer and to the grader.
//! 2. `owlka-approval-reviewer` attaches a ROSTER — `Reviewer(s) approved:
//!    claude.` ahead of the words, or `Reviewers escalating: claude.` after
//!    them — so downstream machinery can tell an approval from an escalation
//!    without re-deriving it. `owlka-card-prose`'s CG-1 harmless-contradiction
//!    guard keys its primary signal on exactly that escalation string.
//!
//! Both wrappers are correct and must STAY on the stored string: the guard reads
//! it, `deploy::summarise` reads it, the rejection record reads it, and the card
//! writer's own prompt reads it. What was never true is that the same string is
//! fit to RENDER.
//!
//! # What that cost, measured — TWO numbers, and they measure different things
//!
//! The assessment-failed card puts the findings on its `the_other_side` face verbatim. Live store,
//! `~/.claude/asks-rust.sqlite3`.
//!
//! ## 1. What reached a PHONE: and still counting
//!
//! `investigator_reviewer_findings` NEVER crosses the wire — the `AskEnvelope`
//! projection is a whitelist that drops every `investigator_*` key, pinned by
//! `permission_card_upgrade::investigator_fields_are_never_transported_to_the_
//! phone`. The field that DOES cross is `fields.the_other_side`, which
//! `reviewer_findings_slot*` composes FROM the findings and which the whitelist
//! carries (`ask_store/server.rs`, and `envelope_from_record`'s
//! `getstr("the_other_side")`).
//!
//! Independent review measured **5** such rows, from 1,831 stored: all
//! `assessment_failed`, all with `pushed_ts` set and `push_confirmed = 1`,
//! running for most of a day.
//!
//! **A sixth landed five hours later**, while this fix was being written
//! (`a real ask`, also pushed). THE COUNT IS NOT AN
//! INVENTORY — it rises with every assessment-failed card until this ships,
//! which is the argument for shipping rather than a caveat on it. Reproduce it
//! rather than trusting the number here:
//!
//! ```sql
//! SELECT count(*) FROM asks
//!  WHERE coalesce(json_extract(fields,'$.the_other_side'),'') <> ''
//!    AND (json_extract(fields,'$.the_other_side') LIKE '%Reviewers escalating%'
//!      OR json_extract(fields,'$.the_other_side') LIKE '%Reviewer(s) approved:%'
//!      OR json_extract(fields,'$.the_other_side') LIKE '%[... TRUNCATED:%');
//! ```
//!
//! Of the `assessment_failed` rows that got a rendered slot at all, every one
//! bar a single total-outage card leaked — and that card's reasoning is the
//! aggregator's own sentence, which carries no roster to leak. So the leak rate
//! on the path that actually reaches a phone is not a fraction worth softening.
//!
//! ## 2. What this fixes going forward: 52 of 64
//!
//! Across the 64 `assessment_failed` rows AS AT (66 by the time this was committed — again, a growing
//! store, not a fixed inventory), counting the Mac-LOCAL findings each card face is composed from:
//!
//! | wrapper on the row's findings | rows |
//! | --- | --- |
//! | `Reviewers escalating: <names>.` | 46 |
//! | `[... TRUNCATED: N …]` + *"Do not fault the reviewer…"* | 35 |
//! | `Reviewer(s) approved: <names>.` | 6 |
//! | **at least one of the three** | **52** |
//! | nothing but the reviewer's own words | 10 |
//! | no findings at all | 2 |
//!
//! That is the number of cards that WOULD have leaked had their slot been
//! rendered — the size of the fix, not the size of the incident.
//!
//! An earlier version of this comment said "fifty-two of sixty-four cards put text addressed to a
//! model on a customer's phone… for some time". Both halves were wrong: 52 is the local count, not
//! the delivered one, and is when the findings started being COMPOSED onto the face, not when a
//! wrapped face first reached a phone.
//!
//! # Why this module is a PAIR, not a scrubber
//!
//! A function that hunts for known bad strings is a content rule, and the next
//! wrapper somebody adds will walk straight past it. So the wrappers and their
//! removal live here TOGETHER: [`approved_roster`] and [`escalating_roster`] are
//! the only places in the product that write a roster, and [`card_face`] is
//! their inverse. `owlka-approval-reviewer` calls the producers; the card calls
//! the inverse; `card_face_round_trips_the_real_producers` drives both ends with
//! the real functions, so rewording one side fails a test rather than silently
//! shipping the words.
//!
//! The truncation wrapper is the one seam this module can only INVERT, not own:
//! `clamp_disclosed` is shared by four model-facing prompts and its note has to
//! keep instructing them. Its marker is already a shared constant
//! ([`crate::truncation::TRUNCATION_MARKER`]) with a source-scan fence behind
//! it, so the inverse is keyed to the producer there too — and `card_face`
//! re-states the cut in the HUMAN convention the module doc of
//! `crate::truncation` names, rather than dropping the disclosure.
//!
//! # Why not carry a second clean string end to end
//!
//! It was the first design and it is worse. The findings cross six seams
//! (reviewer legs → aggregate → pipeline → the gate hook → SQLite → the card
//! upgrade) and a parallel `reasoning_face` would be a second copy that can
//! drift from the first at any one of them — a card quoting words the reviewer
//! did not say, which is its own defect class. Deriving the face from the
//! reasoning by the producer's own inverse makes disagreement impossible. It
//! also fixes every row ALREADY in the store, which a new field cannot: the 52
//! rows above carry no face string and never will.

use crate::truncation::TRUNCATION_MARKER;
use crate::REVIEWERS_ESCALATING_MARKER;

/// The reviewer leg's APPROVAL roster marker — the counterpart to
/// [`REVIEWERS_ESCALATING_MARKER`], promoted out of an inline `format!` in
/// `owlka-approval-reviewer::approval_reasoning` so the producer and
/// [`card_face`] share one constant. Includes the colon, because the escalation
/// marker deliberately does not and the two producers punctuate differently.
pub const REVIEWERS_APPROVED_MARKER: &str = "Reviewer(s) approved:";

/// What a card says in place of a cut it cannot restore.
///
/// Human-facing convention, per the `crate::truncation` module doc: no character
/// count. A count is a fact about a buffer, not about the reader's decision, and
/// on a card it is the clearest evidence nobody read the output. The claim is
/// also TRUE at this seam specifically — the 600-char clamp happens BEFORE the
/// findings are stored, so the remainder is not on the row and not anywhere
/// else.
pub const CUT_DISCLOSURE: &str =
    "That is where the reviewer's note stops; the rest of it was not kept.";

/// What marks the point a reviewer's sentence broke off mid-word, so the
/// fragment is not read as a finished word running into the next sentence.
pub const BREAK_MARK: &str = "…";

/// THE ONLY producer of the approval roster line.
pub fn approved_roster(names: &str) -> String {
    format!("{REVIEWERS_APPROVED_MARKER} {names}.")
}

/// THE ONLY producer of the escalation roster line.
pub fn escalating_roster(names: &str) -> String {
    format!("{REVIEWERS_ESCALATING_MARKER}: {names}.")
}

/// Strip ONE roster sentence from the start of `line`, if it opens with one.
///
/// Deliberately sentence-scoped rather than line-scoped: the producers emit a
/// roster alone on its own line, but a line-wide drop would take any words that
/// happened to follow it with it, and losing the reviewer's own finding is a
/// worse failure than leaving a marker on the card. Returns `None` when the line
/// does not open with a roster.
fn strip_leading_roster(line: &str) -> Option<&str> {
    let t = line.trim_start();
    let opens = t.starts_with(REVIEWERS_APPROVED_MARKER)
        || t.starts_with(&format!("{REVIEWERS_ESCALATING_MARKER}:"));
    if !opens {
        return None;
    }
    // The roster ends at its own full stop. No full stop (a malformed producer,
    // or a names list that ran to the end of the line) → the whole line is the
    // roster.
    match t.find('.') {
        Some(i) => Some(t[i + 1..].trim_start()),
        None => Some(""),
    }
}

/// Remove the model-facing disclosed-truncation block, returning the text either
/// side of it and whether one was found.
///
/// The block is `[... TRUNCATED: <n> more characters are NOT shown. <note>]`.
/// It is located by [`TRUNCATION_MARKER`] — the same constant its producer uses
/// — and terminated by the first `]` at or after it. No note in
/// `crate::truncation` contains a `]`, and a producer that grew one would leave
/// a fragment on the card rather than eat the reviewer's words.
fn split_off_truncation(s: &str) -> (String, bool) {
    let Some(i) = s.find(TRUNCATION_MARKER) else {
        return (s.to_string(), false);
    };
    let head = &s[..i];
    let rest = &s[i..];
    let tail = match rest.find(']') {
        Some(j) => &rest[j + 1..],
        None => "",
    };
    (format!("{}\n{}", head.trim_end(), tail.trim_start()), true)
}

/// The part of a reviewer-findings string that is SAFE TO RENDER ON A CARD:
/// the reviewer's own words, with Owlka's wrappers taken back off.
///
/// Empty in → empty out. **Entirely-scaffolding in → empty out too**, and that
/// is deliberate: the renderers omit an empty row, so a card whose findings were
/// nothing but bookkeeping shows the reader nothing rather than showing them an
/// instruction meant for a model. Nothing is not a great card; an instruction is
/// a worse one.
pub fn card_face(findings: &str) -> String {
    card_face_parts(findings).0
}

/// [`card_face`] with the CUT reported separately rather than folded into the text (Wave D review).
///
/// The disclosure is Owlka's sentence about Owlka's own budget. The card renders
/// the words inside a quote frame — *"In the reviewer's own words: …"* — so a
/// disclosure appended to the string reads as something the reviewer wrote. The
/// caller places it outside the frame instead; see
/// `owlka_card_prose::prose::with_cut_disclosure`.
///
/// `.1` is true when the reviewer's note was cut short upstream. `.0` then ends
/// in an ellipsis marking WHERE it broke off — see [`BREAK_MARK`].
pub fn card_face_parts(findings: &str) -> (String, bool) {
    let (body, was_cut) = split_off_truncation(findings.trim());
    let mut out: Vec<String> = Vec::new();
    for raw in body.lines() {
        let line = match strip_leading_roster(raw) {
            Some(remainder) => remainder,
            None => raw.trim_end(),
        };
        if line.trim().is_empty() {
            // Keep paragraph breaks, never a run of them.
            if out.last().map(|l: &String| !l.is_empty()).unwrap_or(false) {
                out.push(String::new());
            }
        } else {
            out.push(line.to_string());
        }
    }
    while out.last().map(|l| l.trim().is_empty()).unwrap_or(false) {
        out.pop();
    }
    let text = out.join("\n").trim().to_string();
    if text.is_empty() {
        // Nothing of the reviewer's own survived. A bare cut-disclosure with no
        // text to disclose a cut IN would be a card saying only that something
        // it never showed was shortened.
        return (String::new(), false);
    }
    if !was_cut {
        return (text, false);
    }
    // MARK WHERE THE SENTENCE BROKE OFF.
    //
    // The 600-char clamp lands mid-word far more often than not, so the last
    // thing the reader saw was a fragment: *"…so noth"*. Space-joining the
    // disclosure onto that produced "…so noth That is where the reviewer's note
    // stops" — a fragment that reads as a whole word running into a new
    // sentence.
    //
    // The fragment is KEPT rather than trimmed back to the last full stop:
    // trimming would discard text the reviewer actually wrote and we actually
    // have, and on this card the raw facts are all the detail the reader gets.
    // An ellipsis costs nothing and says the true thing.
    let broken = !text.ends_with(['.', '!', '?', ':', ';', ',']);
    (
        if broken { format!("{text}{BREAK_MARK}") } else { text },
        true,
    )
}

/// True when `s` still carries any of Owlka's model-facing wrappers. The one
/// predicate, so "is it clean" and "make it clean" cannot disagree.
pub fn carries_scaffolding(s: &str) -> bool {
    s.contains(TRUNCATION_MARKER)
        || s.contains(REVIEWERS_APPROVED_MARKER)
        || s.contains(REVIEWERS_ESCALATING_MARKER)
}

