//! RENAMING A FILE IN THE PRINTERPILOT FOLDER, AND MOVING IT TO THE TRASH. The phone's `PilotFolderView` long-press menu
//! ("Rename", "Move to Trash") and `PilotFolderLogic`, for the desktop's file sheet.
//!
//! | Route | Body | Answer |
//! | --- | --- | --- |
//! | `POST /v1/folder/rename` | `{"path": <the file's path>, "name": <typed name>}` | `{path, name, renamed, notes[]}` |
//! | `POST /v1/folder/delete` | `{"path": <the file's path>}` | `{deleted, name, path, trashed, where, note, notes[]}` |
//!
//! (`hub/printerpilot_hub/server.py` `folder_rename` / `folder_delete`, and `folder.py` `rename` / `delete`.)
//!
//! THE RULES (each has a test):
//!
//! * **Delete is a MOVE to the Trash, never an unlink**, and the question says so before the customer answers: the undo is
//!   the one every Mac customer knows. The hub's own sentence about where the file went is what is shown, never "deleted".
//! * **The customer is asked first.** The screen shows `trash_question()` and sends nothing until its "Move to Trash".
//! * **The name is typed WITHOUT its ending.** The hub keeps the ending whatever is typed; offering it for editing invites the
//!   one change that is then refused (`rename_start`).
//! * **A failure says what did NOT happen.** "Deleted" and "we could not reach your Mac" must never read the same, because
//!   one of them means the file is still there (`edit_problem`).
//! * **Only the file the customer chose is addressed**: both bodies carry the path of that one row and nothing else.
//!
//! THREAT MODEL: ordinary mistakes (a mis-click, a stale list, a name already taken, an older hub). Not a hub that lies.

use serde::Serialize;
use serde_json::{json, Value};

/// What the hub accepts for a name; the screen stops the customer at the keyboard rather than after a round trip.
pub const MAX_NAME_LEN: usize = 200;

pub const RENAME_BUTTON: &str = "Rename";
pub const TRASH_BUTTON: &str = "Move to Trash";
pub const KEEP_IT: &str = "Keep it";
pub const NO_HUB: &str = "Connect your hub in Settings first. Your files live on your Mac.";

/// The body of `POST /v1/folder/rename`.
pub fn rename_body(path: &str, name: &str) -> Value {
    json!({ "path": path, "name": name })
}

/// The body of `POST /v1/folder/delete`.
pub fn trash_body(path: &str) -> Value {
    json!({ "path": path })
}

/// What the rename sheet starts with: the name WITHOUT its ending (`PilotFolderLogic.renameStart`).
pub fn rename_start(name: &str) -> String {
    match name.rfind('.') {
        // A leading dot is part of the name (".hidden"), not an ending.
        Some(i) if i > 0 => name[..i].to_string(),
        _ => name.to_string(),
    }
}

/// What renaming actually does, for the sheet to say before it happens (`PilotFolderLogic.renameNote`). The Library's "the file
/// on your Mac is left exactly as it is" is true of a display name and FALSE here.
pub fn rename_note(name: &str) -> String {
    let ext = match name.rfind('.') {
        Some(i) if i > 0 => &name[i + 1..],
        _ => "",
    };
    let keeps = if ext.is_empty() { String::new() } else { format!(" The .{ext} ending is kept for you.") };
    format!("This renames the file in your PrinterPilot folder.{keeps}")
}

/// Whether Save is worth offering: not blank, not the name it already has, not longer than the hub will take
/// (`PilotFolderLogic.canRename`).
pub fn can_rename(typed: &str, current: &str) -> bool {
    let t = typed.trim();
    !t.is_empty() && t != rename_start(current) && t.chars().count() <= MAX_NAME_LEN
}

pub fn too_long() -> String {
    format!("That's longer than your Mac will take. Keep it under {MAX_NAME_LEN} characters.")
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RenameSheet {
    /// The text the field starts with.
    pub start: String,
    pub note: String,
    pub max_length: usize,
    pub too_long: String,
    pub save_button: &'static str,
}

pub fn rename_sheet(name: &str) -> RenameSheet {
    RenameSheet {
        start: rename_start(name),
        note: rename_note(name),
        max_length: MAX_NAME_LEN,
        too_long: too_long(),
        save_button: "Save",
    }
}

/// The question before a trash: it names the file and names the Trash, so the customer knows the undo before answering.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TrashQuestion {
    pub title: String,
    pub body: &'static str,
    pub yes: &'static str,
    pub no: &'static str,
}

pub fn trash_question(name: &str) -> TrashQuestion {
    TrashQuestion {
        title: format!("Delete {name}?"),
        body: "It goes to your Mac's Trash, so you can put it back from there if you change your mind.",
        yes: TRASH_BUTTON,
        no: KEEP_IT,
    }
}

/// What a rename or a trash comes to, for the screen.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Edited {
    /// The file's name and path now (a trash: where it WAS, so the screen takes the row off).
    pub name: String,
    pub path: String,
    /// "done" | "problem"
    pub kind: &'static str,
    /// The sentence to show: the hub's own where it gave one.
    pub words: String,
}

/// Why an edit did not happen, in a sentence that says what did NOT (`PilotFolderLogic.editProblem`). The hub's own words win
/// where it gave any; the fallbacks name the file and the verb. `status` None is "the hub could not be reached".
pub fn edit_problem(status: Option<u16>, body: &Value, verb: &str, name: &str) -> String {
    let didnt = if verb == "delete" { "not deleted" } else { "not renamed" };
    let Some(status) = status else {
        return format!("Couldn't reach your hub, so {name} was {didnt}.");
    };
    let reason = body.get("reason").and_then(Value::as_str).filter(|s| !s.trim().is_empty());
    let fix = body.get("fix").and_then(Value::as_str).unwrap_or("").trim();
    match reason {
        Some(r) if fix.is_empty() => r.to_string(),
        Some(r) => format!("{r} {fix}"),
        // A 404 with no words is a hub that does not have these routes.
        None if status == 404 => format!("Your hub can't {verb} files yet. Update the PrinterPilot hub on your Mac."),
        None => format!("Your hub didn't {verb} {name}. Try it again."),
    }
}

/// Read the answer to a rename. `status`/`body` as the hub gave them; `status` None when the hub could not be reached.
pub fn rename_outcome(status: Option<u16>, body: &Value, path: &str, name: &str) -> Edited {
    match status {
        Some(s) if (200..300).contains(&s) => {
            let new_name = body.get("name").and_then(Value::as_str).filter(|n| !n.is_empty());
            let new_path = body.get("path").and_then(Value::as_str).filter(|n| !n.is_empty());
            let (Some(new_name), Some(new_path)) = (new_name, new_path) else {
                // A 2xx we cannot read must not be reported as a rename we cannot point at.
                return Edited { name: name.to_string(), path: path.to_string(), kind: "problem", words: format!("Your hub didn't rename {name}. Try it again.") };
            };
            // The hub's first note is what it wants said (a Library entry it could not re-point, say); otherwise the plain fact.
            let note = body.get("notes").and_then(Value::as_array).and_then(|a| a.first()).and_then(Value::as_str).filter(|s| !s.is_empty());
            let renamed = body.get("renamed").and_then(Value::as_bool).unwrap_or(true);
            let words = match (note, renamed) {
                (Some(n), _) => n.to_string(),
                (None, true) => format!("Renamed to {new_name}."),
                (None, false) => format!("{new_name} already has that name. Nothing changed."),
            };
            Edited { name: new_name.to_string(), path: new_path.to_string(), kind: "done", words }
        }
        _ => Edited { name: name.to_string(), path: path.to_string(), kind: "problem", words: edit_problem(status, body, "rename", name) },
    }
}

/// Read the answer to a trash. The hub's own `note` says where the file went; without one, the Trash sentence.
pub fn trash_outcome(status: Option<u16>, body: &Value, path: &str, name: &str) -> Edited {
    match status {
        Some(s) if (200..300).contains(&s) => {
            let out_name = body.get("name").and_then(Value::as_str).filter(|n| !n.is_empty()).unwrap_or(name);
            let words = body
                .get("note")
                .and_then(Value::as_str)
                .filter(|n| !n.is_empty())
                .map(str::to_string)
                .unwrap_or_else(|| format!("{out_name} is in your Mac's Trash."));
            Edited {
                name: out_name.to_string(),
                path: body.get("path").and_then(Value::as_str).filter(|p| !p.is_empty()).unwrap_or(path).to_string(),
                kind: "done",
                words,
            }
        }
        _ => Edited { name: name.to_string(), path: path.to_string(), kind: "problem", words: edit_problem(status, body, "delete", name) },
    }
}

#[cfg(test)]
mod tests;
