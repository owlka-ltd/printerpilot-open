//! THE CARD'S BUTTON NAMES — one source, so the Mac cannot call a button by a
//! name the phone stopped using.
//!
//! # The defect this closes
//!
//! The card's third button was renamed from "Discuss this" to "Explain this". The BUTTON is drawn by
//! the client — `AskCardView.swift` on the phone, `src/mirror/AskCards.tsx` in the desktop mirror —
//! and the phone's half shipped in build 155. The card's BODY TEXT, which tells
//! the reader to tap that button, is written on the MAC, in `owlka_card_prose`, and it still said "tap
//! Discuss". Owner:
//!
//! No build of the phone could have fixed it: the sentence is composed on the
//! Mac and shipped to the phone as finished prose.
//!
//! # Why a constant, and not a careful find-and-replace
//!
//! The two halves are in DIFFERENT REPOSITORIES and were coupled only by having
//! been typed the same way twice. That is the same defect class as the four
//! `hold_reason` strings (row 9c) and the `enter_live_selector` sentence that
//! `desktop_reply_shapes.json` exists to pin: a value one side WRITES and the
//! other side READS, with nothing that fails when they disagree.
//!
//! Within this repository the coupling is now mechanical:
//!
//! * Every sentence of card prose that names the button interpolates
//!   [`EXPLAIN_BUTTON`], so there is one place to change.
//! * `contracts/card-buttons.json` publishes those names, and
//!   `card_buttons_contract_matches_the_constants` fails the desktop build if
//!   the file and these constants disagree.
//! * `src/mirror/cardButtons.test.ts` fails the frontend build if the mirror's
//!   own button renders a name that is not in that file.
//! * [`RETIRED_BUTTON_NAMES`] is scanned out of the card-prose sources by
//!   `no_card_prose_string_names_a_retired_button`, so a new sentence cannot
//!   reintroduce the old name even by hand.
//!
//! Across the repository boundary it is NOT mechanical and this module does not
//! pretend otherwise: the iOS repo commits no copy of `card-buttons.json` and
//! asserts nothing about it, exactly as `contracts/IOS-BRIEF.md` records for the
//! wire-reply contract. What the file buys is a named, reviewable artifact that
//! a human carries across, instead of a phrase nobody knew was load-bearing.

/// The card's third button, as the phone and the desktop mirror draw it.
///
/// Renamed from "Discuss this" by owner order; the phone shipped the new name in build 155. Card prose
/// must name THIS, never the old one.
pub const EXPLAIN_BUTTON: &str = "Explain this";

/// What the same button reads once the three-round explain cap is spent.
pub const EXPLAIN_BUTTON_CAPPED: &str = "Explained 3 times";

/// The approve / decline buttons, for the same reason.
pub const APPROVE_BUTTON: &str = "Yes, go ahead";
/// The decline button.
pub const DECLINE_BUTTON: &str = "No, don't do this";
/// The "decide later" button.
pub const SNOOZE_BUTTON: &str = "Decide later";

/// Button names that USED to be on the card and are not any more. A card that
/// tells the reader to tap one of these is telling them to tap something that
/// is not there.
///
/// Scanned out of the card-prose crate's string literals by
/// `owlka_card_prose::prose::tests::no_card_prose_string_names_a_retired_button`.
/// COMMENTS ARE EXEMPT ON PURPOSE — the history of a rename is worth writing
/// down next to the code, and a guard that cannot tell a comment from a shipped
/// sentence gets deleted the first time it blocks an accurate comment.
pub const RETIRED_BUTTON_NAMES: &[&str] = &["Discuss this", "tap Discuss", "Tap Discuss"];

/// The option ROLE strings the iPhone app can decode — the wire mirror of the
/// iOS `AskOptionRole` enum (build 29: `approve`, `approve_always`, `deny`,
/// `custom`).
///
/// # Why this list is load-bearing
///
/// An option whose `role` is OUTSIDE this set decodes to `AskOptionRole.unknown`
/// on the phone, which flips the whole card read-only and HIDES ITS BUTTONS — a
/// card the customer cannot answer. `"discuss"` is the role that actually did
/// this (caught by the desktop app #650's card-quality regen): the Discuss/Explain
/// affordance is drawn CLIENT-SIDE by `AskCardView.swift` / `AskCards.tsx` and
/// must never ride the wire as an option role. It survives as a wire VERB (the
/// phone POSTs `action:"discuss"`), which is a different channel.
///
/// Consumed by:
/// * `owlka_approval_contract::OptionRole` — every enum variant's `wire()` string must be in this set
///   (the variant `Discuss` was REMOVED so emitting it is a compile error, not a runtime hope);
/// * `owlka_ask_store::envelope::wire_safe_role` — the universal wire floor
///   passes exactly this set through and floors/drops everything else;
/// * the card writers' + delivery's guard tests, which walk every emitted
///   option and refuse a role outside it.
///
/// `contracts/card-buttons.json` publishes the same list
/// (`ios_decodable_option_roles`) for the humans who carry contract changes
/// into the iOS repo; `card_buttons_contract_matches_the_constants` fails the
/// build if the file and this constant disagree.
pub const IOS_DECODABLE_OPTION_ROLES: &[&str] = &["approve", "approve_always", "deny", "custom"];

/// "tap Explain this" — the phrase card prose uses to point at the button,
/// built from [`EXPLAIN_BUTTON`] so it moves with it.
///
/// Sentence-initial callers want [`tap_the_explain_button_capitalised`].
pub fn tap_the_explain_button() -> String {
    format!("tap {EXPLAIN_BUTTON}")
}

/// [`tap_the_explain_button`] at the start of a sentence.
pub fn tap_the_explain_button_capitalised() -> String {
    format!("Tap {EXPLAIN_BUTTON}")
}


