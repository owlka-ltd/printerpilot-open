//! "WHAT THE ASSISTANT REMEMBERS" on the desktop: the notes the in-app assistant keeps between conversations, and the
//! customer's right to read and delete them.
//!
//! A port of the phone's `AssistantMemoryModel` and `AssistantMemoryView` against the hub's
//! `chat/memory.py` routes:
//!
//! | Route | Used for |
//! | --- | --- |
//! | `GET /v1/chat/memory` | the list: `{notes: [{id, text, topic, saved, from_conversation}], count, promise}` |
//! | `DELETE /v1/chat/memory/{id}` | Delete on one note |
//! | `DELETE /v1/chat/memory` | Forget everything |
//!
//! There is no route to ADD a note; the assistant does that from a conversation. This screen only reads and deletes.
//!
//! THE RULES:
//!
//! * **A note leaves the list ONLY after the hub confirms the delete.** A failed delete keeps it, with the hub's reason.
//! * **Forget everything is behind a confirmation, and the command refuses without it.** The webview asks; this file is
//!   what makes "asked" a precondition rather than a courtesy (`forget_all_refused_unconfirmed`).
//! * **An old hub (404) says so in words**, not as an empty list.
//! * The hub's own promise sentence is shown as given.
//!
//! THREAT MODEL: accidents (a delete that looks done and was not; an unconfirmed wipe). Not a hub that lies.

use serde::Serialize;
use serde_json::Value;

use crate::jobs::day_time;

/// `AssistantMemoryModel.tooOld`.
pub const OLD_HUB: &str = "This hub is too old to show this. Update PrinterPilot on your Mac.";
/// What an unconfirmed "Forget everything" is told. No request has been made when it is said.
pub const NEEDS_CONFIRMATION: &str = "Forget everything needs your confirmation first. Nothing was deleted.";

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Words {
    pub title: &'static str,
    pub empty: &'static str,
    pub delete: &'static str,
    pub forget_all: &'static str,
    pub confirm_title: &'static str,
    pub confirm_message: &'static str,
    pub confirm_yes: &'static str,
    pub cancel: &'static str,
    pub cant_load: &'static str,
}

/// The phone's wording, copied: `AssistantMemoryView`.
pub const WORDS: Words = Words {
    title: "What the assistant remembers",
    empty: "The assistant has not kept any notes yet.",
    delete: "Delete",
    forget_all: "Forget everything",
    confirm_title: "Forget everything?",
    confirm_message: "Every note is deleted from your Mac. This cannot be undone.",
    confirm_yes: "Forget everything",
    cancel: "Cancel",
    cant_load: "Can't load these",
};

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct NoteRow {
    pub id: i64,
    pub text: String,
    pub topic: Option<String>,
    /// "Fri 16 Oct, 09:12" in this computer's time. The hub sends epoch seconds.
    pub saved_text: Option<String>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct MemoryView {
    /// Set instead of a list when it cannot be shown: an old hub, or a hub that could not be read and nothing on screen.
    pub unavailable: Option<String>,
    /// A refresh failed but the notes already on screen are kept.
    pub notice: Option<String>,
    /// The hub's own sentence about what is kept and where, shown as given.
    pub promise: Option<String>,
    pub notes: Vec<NoteRow>,
    /// "The assistant has not kept any notes yet." when the list is shown and empty.
    pub empty_text: Option<&'static str>,
    /// "Forget everything" is offered only when there is something to forget.
    pub can_forget_all: bool,
    pub words: Words,
}

/// A row with no id or no text is skipped rather than hiding the rest (the phone's `LossyList`).
fn note_row(v: &Value) -> Option<NoteRow> {
    let id = v.get("id")?.as_i64()?;
    let text = v.get("text")?.as_str()?.to_string();
    let topic = v.get("topic").and_then(|t| t.as_str()).filter(|t| !t.is_empty()).map(str::to_string);
    let saved_text = v
        .get("saved")
        .and_then(|s| s.as_f64())
        .and_then(|s| chrono::DateTime::from_timestamp(s.floor() as i64, 0))
        .map(|d| day_time(d, &chrono::Local));
    Some(NoteRow { id, text, topic, saved_text })
}

impl MemoryView {
    fn base() -> MemoryView {
        MemoryView {
            unavailable: None,
            notice: None,
            promise: None,
            notes: vec![],
            empty_text: None,
            can_forget_all: false,
            words: WORDS,
        }
    }

    pub fn from_hub(raw: &Value) -> MemoryView {
        let mut v = MemoryView::base();
        v.notes = raw.get("notes").and_then(|n| n.as_array()).map(|n| n.iter().filter_map(note_row).collect()).unwrap_or_default();
        v.promise = raw.get("promise").and_then(|p| p.as_str()).filter(|p| !p.is_empty()).map(str::to_string);
        v.derive();
        v
    }

    pub fn unavailable(why: impl Into<String>) -> MemoryView {
        MemoryView { unavailable: Some(why.into()), ..MemoryView::base() }
    }

    pub fn old_hub() -> MemoryView {
        MemoryView::unavailable(OLD_HUB)
    }

    pub fn with_notice(mut self, why: impl Into<String>) -> MemoryView {
        self.notice = Some(why.into());
        self
    }

    /// The list once the hub has confirmed the delete of `id`. The caller reaches this only after the hub said yes.
    pub fn without(&self, id: i64) -> MemoryView {
        let mut v = self.clone();
        v.notes.retain(|n| n.id != id);
        v.notice = None;
        v.derive();
        v
    }

    /// The list once the hub has confirmed that EVERYTHING is forgotten.
    pub fn emptied(&self) -> MemoryView {
        let mut v = self.clone();
        v.notes.clear();
        v.notice = None;
        v.derive();
        v
    }

    fn derive(&mut self) {
        self.can_forget_all = !self.notes.is_empty();
        self.empty_text = (self.notes.is_empty() && self.unavailable.is_none()).then_some(WORDS.empty);
    }
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ForgetOutcome {
    /// True only when the hub confirmed.
    pub done: bool,
    /// The hub's own reason when it did not, shown under the list. The note stays.
    pub failure: Option<String>,
    /// The list as it now is.
    pub view: Option<MemoryView>,
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    /// The real hub shape, from `AssistantMemoryTests.testTheRealHubShapeDecodes`.
    const PHONE_LIST: &str = r#"
        {"notes":[{"id":7,"text":"Likes PETG.","topic":"materials","saved":1760000000.5,"from_conversation":"abc"},
                  {"id":8,"text":"No brim."},
                  {"nonsense":true}],
         "count":2,"promise":"Kept on your Mac."}"#;

    #[test]
    fn the_real_hub_shape_decodes_and_one_odd_row_does_not_hide_the_rest() {
        let v = MemoryView::from_hub(&serde_json::from_str(PHONE_LIST).unwrap());
        assert_eq!(v.notes.iter().map(|n| n.id).collect::<Vec<_>>(), [7, 8]);
        assert_eq!(v.notes[0].text, "Likes PETG.");
        assert_eq!(v.notes[0].topic.as_deref(), Some("materials"));
        assert!(v.notes[0].saved_text.is_some(), "epoch seconds become a date");
        assert_eq!((v.notes[1].topic.clone(), v.notes[1].saved_text.clone()), (None, None));
        assert_eq!(v.promise.as_deref(), Some("Kept on your Mac."), "the hub's sentence, as given");
        assert!(v.can_forget_all);
        assert_eq!(v.empty_text, None);
    }

    #[test]
    fn an_empty_list_says_so_and_offers_nothing_to_forget() {
        let v = MemoryView::from_hub(&json!({"notes": [], "count": 0, "promise": "Kept on your Mac."}));
        assert_eq!(v.empty_text, Some("The assistant has not kept any notes yet."));
        assert!(!v.can_forget_all);
    }

    /// MUTATION: `without` does not remove the note.
    #[test]
    fn a_confirmed_delete_removes_that_note_only() {
        let v = MemoryView::from_hub(&serde_json::from_str(PHONE_LIST).unwrap());
        let after = v.without(7);
        assert_eq!(after.notes.iter().map(|n| n.id).collect::<Vec<_>>(), [8]);
        assert_eq!(v.notes.len(), 2, "the original is untouched until the caller adopts the new one");
        let last = after.without(8);
        assert!(last.notes.is_empty() && !last.can_forget_all && last.empty_text.is_some());
    }

    #[test]
    fn forgetting_everything_empties_the_list_and_keeps_the_promise() {
        let v = MemoryView::from_hub(&serde_json::from_str(PHONE_LIST).unwrap()).emptied();
        assert!(v.notes.is_empty());
        assert_eq!(v.promise.as_deref(), Some("Kept on your Mac."));
    }

    #[test]
    fn an_old_hub_says_so_in_the_phones_words_and_is_not_an_empty_list() {
        let v = MemoryView::old_hub();
        assert_eq!(v.unavailable.as_deref(), Some("This hub is too old to show this. Update PrinterPilot on your Mac."));
        assert_eq!(v.empty_text, None, "an old hub has not said there are no notes");
    }

    #[test]
    fn the_confirmation_words_are_the_phones() {
        assert_eq!(WORDS.confirm_title, "Forget everything?");
        assert_eq!(WORDS.confirm_message, "Every note is deleted from your Mac. This cannot be undone.");
    }
}
