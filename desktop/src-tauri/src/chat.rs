//! CHAT on the desktop: a full Claude conversation on the hub, as the iPhone's Chat tab has it.
//!
//! A port of the phone's `ChatView`, `ComposerModel`, `ChatProposal`, `ChatThreadPaging` and `ChatAttachmentUpload`
//! against the hub's `/v1/chat/*` routes:
//!
//! | Route | Used for |
//! | --- | --- |
//! | `GET /v1/chat/threads` | the list of conversations (summaries, newest activity first) |
//! | `POST /v1/chat/threads` | a new conversation: `{thread_id}` |
//! | `GET /v1/chat/threads/{id}?paged=1&from=&measured_from=` | one PAGE of a conversation; never the whole thing in one read |
//! | `DELETE /v1/chat/threads/{id}` | forget a conversation (the hub says 409, in words, while a turn runs in it) |
//! | `POST /v1/chat/threads/{id}/turns` | say something: 202 `{job_id, state}` |
//! | `POST /v1/chat/threads/{id}/attachments` (+ `/{aid}/chunks`, `/{aid}/complete`) | a file, in pieces |
//! | `GET /v1/chat/jobs/{id}` | wait for the answer |
//!
//! THIS FILE HOLDS THE DECISIONS AND THE WORDS; `lib.rs` holds the commands that carry them out; React only draws.
//!
//! THE RULES (each one has a test):
//!
//! * **Never lose a message.** A send that did not reach the hub keeps the typed words and says why (`keep_text`). The words
//!   are also written to a draft file before the send and cleared only once the hub has taken the turn, so an app ended
//!   mid-send does not lose them either.
//! * **The conversation is written down the moment the hub makes it**, not when the answer lands, so a failed send retries
//!   in the SAME conversation instead of leaving an empty one behind each time (phone #57).
//! * **A file over the limit is refused before a byte is sent** (and before it is read into the webview): `check_declared`.
//! * **A conversation is read in pages and the pages are joined** (`Walk`). A long conversation cannot be read in one
//!   answer over the relay, and "try again" could never work.
//! * **A start or prepare proposal never sends anything from its card.** There is no request behind accepting either
//!   (`proposal_answer`). Accepting a START proposal opens this app's own start screen (`start.rs`), pre-filled with the
//!   proposal's printer, file and the state the assistant saw, as the phone opens its `StartFlow`; nothing starts until
//!   the customer presses Start printing there. A START proposal must name exactly one file (`start_file`, the phone's
//!   `ChatProposalGuard.startFile`) and a state, or it gets no button.
//! * **A COMMAND proposal is sent as the phone sends it** (`ChatProposalController.accept`): "Do it" is one state-bound
//!   request bound to the state the ASSISTANT saw, refused first by the phone's own guard (`command_refusal`, which also
//!   turns away a start spelled as a command). If the hub asks for its card and the card says what the proposal said, the
//!   tap was the consent and the token is spent once; if it says anything else, the hub's card is shown and nothing is
//!   sent until he taps again (`CommandRun::Recheck`).
//!
//! THREAT MODEL: accidents (a typed message that vanishes, an upload that blows the limit, a card that sends a command by
//! mistake). Not a hub that lies.

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

/// `ChatAttachmentLimits.maxBytes` and the hub's `MAX_ATTACHMENT_BYTES`: the two must agree.
pub const MAX_BYTES: usize = 8 * 1024 * 1024;
/// `ChatAttachmentLimits.chunkBytes`: the most raw bytes in one request (inside the relay's 1 MiB frame).
pub const CHUNK_BYTES: usize = 384 * 1024;
/// The hub's `ATTACHMENT_PROMISE`, word for word.
pub const ATTACHMENT_PROMISE: &str = "Your photo or file stays on this Mac. Its name is sent with your question to the AI you set up on this hub; the photo or file itself is only sent when the assistant looks at it to answer you. Nothing goes anywhere else.";

pub const NEW_CONVERSATION: &str = "New conversation";
pub const GONE_NOTE: &str = "That conversation is no longer on the hub.";
pub const COULD_NOT_LOAD: &str = "This conversation could not be loaded just now.";
/// After Stop is pressed, until the job ends.
pub const STOPPING: &str = "Stopping. The assistant will say where it got to.";
pub const STILL_WORKING: &str = "The assistant is still working on your last message. Come back in a moment for its answer.";
pub const CUT_OFF: &str = "Sent, but the assistant was interrupted. Send it again to carry on.";
pub const COULD_NOT_ANSWER: &str = "Sent, but the assistant could not answer it. The reason is in the conversation above.";
pub const WAITING: &str = "Sent, but the answer has not come back yet. The hub may still be working on it. Open this conversation again in a moment to see it.";
pub const DELETE_FAILED: &str = "The hub could not delete that conversation.";
/// The conversations could not be read from the hub. Followed by the reason, in the hub client's own words.
pub const CANT_LIST: &str = "Your conversations could not be read from the hub just now.";

pub fn cant_list_words(why: &str) -> String {
    let why = why.trim();
    if why.is_empty() { CANT_LIST.to_string() } else { format!("{CANT_LIST} {why}") }
}

pub const OLD_HUB: &str = "This hub is too old to have Chat. Update PrinterPilot on your Mac.";

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Words {
    pub title: &'static str,
    pub empty: &'static str,
    pub placeholder: &'static str,
    pub send: &'static str,
    pub attach: &'static str,
    pub remove_attachment: &'static str,
    pub new_conversation: &'static str,
    pub delete: &'static str,
    pub delete_title: &'static str,
    pub delete_message: &'static str,
    pub cancel: &'static str,
    pub attachment_promise: &'static str,
    pub not_now: &'static str,
}

/// The phone's wording, copied from `ChatView`.
pub const WORDS: Words = Words {
    title: "Chat",
    empty: "Ask about your printers, a print that went wrong, or a file.",
    placeholder: "Type your message",
    send: "Send",
    attach: "Attach a file or photo",
    remove_attachment: "Remove",
    new_conversation: NEW_CONVERSATION,
    delete: "Delete conversation",
    delete_title: "Delete this conversation?",
    delete_message: "The assistant forgets it and it cannot be brought back.",
    cancel: "Cancel",
    attachment_promise: ATTACHMENT_PROMISE,
    not_now: "Not now",
};

// ------------------------------------------------------------------------------------------------ the conversation list

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Tab {
    pub thread_id: String,
    pub label: String,
    pub selected: bool,
}

/// `ChatThreadSummary.label`: what was first said, or a plain name before anything was.
fn label_of(title: Option<&str>) -> String {
    let t = title.unwrap_or("").trim();
    if t.is_empty() {
        NEW_CONVERSATION.to_string()
    } else {
        t.to_string()
    }
}

/// `GET /v1/chat/threads` -> the tabs, NEWEST ACTIVITY FIRST. The hub already sends them that way; the stable sort on
/// `updated` only matters if it ever does not, and keeps the hub's order for ties. A row with no id is skipped, not fatal.
pub fn tabs_from_hub(raw: &Value, selected: Option<&str>) -> Vec<Tab> {
    let mut rows: Vec<(f64, Tab)> = raw
        .get("threads")
        .and_then(|t| t.as_array())
        .map(|a| a.as_slice())
        .unwrap_or(&[])
        .iter()
        .filter_map(|r| {
            let id = r.get("thread_id")?.as_str()?.to_string();
            if id.is_empty() {
                return None;
            }
            let updated = r.get("updated").and_then(|u| u.as_f64()).unwrap_or(0.0);
            let label = label_of(r.get("title").and_then(|t| t.as_str()));
            Some((updated, Tab { selected: selected == Some(id.as_str()), thread_id: id, label }))
        })
        .collect();
    rows.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap_or(std::cmp::Ordering::Equal));
    rows.into_iter().map(|(_, t)| t).collect()
}

/// THE TAB STRIP ALWAYS HAS ONE TAB OPEN. The hub's list, plus, when the open conversation is not on it (a new one he has not spoken
/// in yet, or one made by a send that the list has not caught up with), a tab for it in front, open, named "New conversation". Its
/// id is "" while the hub has none for it. So "+" shows a tab at once, and closing the last conversation leaves the new one open
/// rather than an empty strip.
pub fn strip(hub: &[(String, String)], selected: Option<&str>) -> Vec<Tab> {
    let mut out: Vec<Tab> = hub
        .iter()
        .map(|(id, label)| Tab { thread_id: id.clone(), label: label.clone(), selected: selected == Some(id.as_str()) })
        .collect();
    if !out.iter().any(|t| t.selected) {
        out.insert(0, Tab { thread_id: selected.unwrap_or("").to_string(), label: NEW_CONVERSATION.to_string(), selected: true });
    }
    out
}

// ------------------------------------------------------------------------------------------------ turns and proposals

#[derive(Debug, Clone, Copy, Serialize, PartialEq, Eq, Hash)]
#[serde(rename_all = "camelCase")]
pub enum Kind {
    Command,
    Start,
    Prepare,
}

/// What the assistant offered: the words, the kind, the state the assistant saw, and the command itself (sent only for a
/// `Command`, and only when the customer taps "Do it").
#[derive(Debug, Clone, PartialEq)]
pub struct Proposal {
    pub kind: Kind,
    pub printer_id: String,
    pub action: String,
    /// The command's arguments as the hub wrote them (snake_case keys, unchanged). An absent or non-object value is `{}`.
    pub args: Value,
    /// For a start: the one file it names (`start_file`). None when the args are anything else.
    pub file: Option<String>,
    /// The state the printer was in when the assistant raised this. A start is bound to it.
    pub state: String,
    pub title: String,
    pub what_happens: String,
    pub why_risky: String,
    pub library_id: Option<String>,
}

fn s(v: &Value, k: &str) -> String {
    v.get(k).and_then(|x| x.as_str()).unwrap_or("").to_string()
}

/// `ChatProposalGuard.startFile`: the one argument a START proposal may carry is the file's path on the printer, and
/// nothing else. No line, no mapping, no token: the colours come from the start screen. None for anything else.
pub fn start_file(args: Option<&Value>) -> Option<String> {
    let a = args?.as_object()?;
    if a.len() != 1 {
        return None;
    }
    let f = a.get("file")?.as_str()?.trim();
    if f.is_empty() { None } else { Some(f.to_string()) }
}

/// One unreadable proposal is dropped on its own; it must not take the readable ones, or the turn, with it
/// (`ChatProposal.Lenient`). The printer and the action are required, as on the phone.
pub fn proposal_from(v: &Value) -> Option<Proposal> {
    // A transcript entry of the retired kind `approval` has no printer, so it is dropped here (Cards go to Owlka now).
    let printer_id = s(v, "printer_id");
    let action = s(v, "action");
    if printer_id.is_empty() || action.is_empty() {
        return None;
    }
    // An absent or unknown kind is a command, the strictest handling.
    let kind = match v.get("kind").and_then(|k| k.as_str()) {
        Some("start") => Kind::Start,
        Some("prepare") => Kind::Prepare,
        _ => Kind::Command,
    };
    Some(Proposal {
        kind,
        printer_id,
        action,
        file: start_file(v.get("args")),
        args: v.get("args").filter(|a| a.is_object()).cloned().unwrap_or_else(|| json!({})),
        state: s(v, "state"),
        title: s(v, "title"),
        what_happens: s(v, "what_happens"),
        why_risky: s(v, "why_risky"),
        library_id: v.get("library_id").and_then(|l| l.as_str()).filter(|l| !l.is_empty()).map(str::to_string),
    })
}

/// One turn as the hub stores it. Only what the screen needs is kept: a tool turn's payload can be 200 KB of file contents.
/// Every field is read leniently, so one odd value in one turn cannot make the whole conversation unreadable.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Turn {
    pub role: String,
    pub text: String,
    pub tool: String,
    pub kind: Option<String>,
    pub fix: Option<String>,
    pub options: Vec<String>,
    pub ok: Option<bool>,
    pub attached_name: Option<String>,
    pub proposals: Vec<Proposal>,
    /// Who wrote this assistant turn: "devd" for the developer daemon, None for the in-app assistant (slice 1c contract).
    pub source: Option<String>,
    pub job_id: Option<String>,
    /// A picture the turn carries (a screenshot devd took): `(attachment_id, name)`.
    pub image: Option<(String, String)>,
    /// Pictures and files the assistant SHOWED (`show_file`: payload `images` and `files`), in that order.
    pub shown: Vec<Shown>,
    /// For an Owlka note (`payload.kind == "owlka"`): its `payload.event` and the words a Retry sends.
    pub event: Option<String>,
    pub retry_text: Option<String>,
}

/// A turn that cannot be read keeps its PLACE (role "unknown"): the hub's `next_from` counts turns, so dropping one would
/// make the next read start in the wrong place.
pub fn turn_from(v: &Value) -> Turn {
    let Some(role) = v.get("role").and_then(|r| r.as_str()) else {
        return Turn { role: "unknown".into(), ..Default::default() };
    };
    let p = v.get("payload").filter(|p| p.is_object());
    let pstr = |k: &str| p.and_then(|p| p.get(k)).and_then(|x| x.as_str()).map(str::to_string);
    Turn {
        role: role.to_string(),
        text: s(v, "text"),
        tool: s(v, "tool"),
        kind: pstr("kind"),
        fix: pstr("fix"),
        options: p
            .and_then(|p| p.get("options"))
            .and_then(|o| o.as_array())
            .map(|a| a.iter().filter_map(|x| x.as_str().map(str::to_string)).collect())
            .unwrap_or_default(),
        ok: p.and_then(|p| p.get("ok")).and_then(|o| o.as_bool()),
        // SEVERAL FILES ON ONE MESSAGE: the hub keeps the first as `attached_file` and every one in `attached_files`
        // (`claude_tab.service.customer_payload`). All of them are named, as the line said before it was read back.
        attached_name: p
            .and_then(|p| p.get("attached_files"))
            .and_then(|a| a.as_array())
            .map(|a| a.iter().filter_map(|f| f.get("name").and_then(|n| n.as_str())).collect::<Vec<_>>().join(", "))
            .filter(|n| !n.is_empty())
            .or_else(|| p.and_then(|p| p.get("attached_file")).and_then(|f| f.get("name")).and_then(|n| n.as_str()).map(str::to_string)),
        proposals: p
            .and_then(|p| p.get("proposals"))
            .and_then(|a| a.as_array())
            .map(|a| a.iter().filter_map(proposal_from).collect())
            .unwrap_or_default(),
        source: pstr("source").filter(|x| !x.is_empty()),
        job_id: pstr("job_id").filter(|x| !x.is_empty()),
        event: pstr("event").filter(|x| !x.is_empty()),
        retry_text: pstr("retry_text").filter(|x| !x.trim().is_empty()),
        image: p.and_then(|p| p.get("image")).and_then(|i| {
            let id = i.get("attachment_id")?.as_str().filter(|x| !x.is_empty())?;
            let name = i.get("name").and_then(|n| n.as_str()).unwrap_or("picture");
            Some((id.to_string(), name.to_string()))
        }),
        shown: shown_from(p),
    }
}

// ------------------------------------------------------------------------------------------------ files the assistant showed

/// One picture or file the assistant put in the conversation with `show_file` (hub `claude_tab/mcp.py`): payload
/// `{"kind": "shown_file", "images": [...], "files": [...]}`, each `{attachment_id, name, kind, size_bytes}`. Read back
/// through the conversation's own attachment route, exactly as the phone reads it.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Shown {
    pub attachment_id: String,
    pub name: String,
    /// Drawn inline (it came in `images`, or its kind is "image"); otherwise a chip.
    pub picture: bool,
    pub size_bytes: Option<u64>,
}

pub fn shown_from(p: Option<&Value>) -> Vec<Shown> {
    let Some(p) = p else { return vec![] };
    let mut out = Vec::new();
    for (key, picture) in [("images", true), ("files", false)] {
        for f in p.get(key).and_then(|a| a.as_array()).map(|a| a.as_slice()).unwrap_or(&[]) {
            let Some(id) = f.get("attachment_id").and_then(|a| a.as_str()).filter(|a| !a.trim().is_empty()) else { continue };
            let name = f.get("name").and_then(|n| n.as_str()).filter(|n| !n.trim().is_empty()).unwrap_or(if picture { "picture" } else { "file" });
            let kind_image = f.get("kind").and_then(|k| k.as_str()) == Some("image");
            out.push(Shown {
                attachment_id: id.to_string(),
                name: name.to_string(),
                picture: picture || kind_image,
                size_bytes: f.get("size_bytes").and_then(|s| s.as_u64()),
            });
        }
    }
    out
}

/// What a file chip says under its name: its type and size, e.g. "PDF · 1.2 MB".
pub fn file_kind_words(name: &str, size: Option<u64>) -> String {
    let ext = std::path::Path::new(name).extension().and_then(|e| e.to_str()).map(|e| e.to_ascii_uppercase());
    let kind = ext.filter(|e| !e.is_empty() && e.len() <= 8).unwrap_or_else(|| "File".to_string());
    match size {
        Some(n) if n >= 1024 * 1024 => format!("{kind} · {:.1} MB", n as f64 / 1048576.0),
        Some(n) if n >= 1024 => format!("{kind} · {} KB", n / 1024),
        Some(n) => format!("{kind} · {n} bytes"),
        None => kind,
    }
}

/// The most one shown file this computer will fetch. The hub caps what the assistant may show at 25 MB
/// (`MAX_SHOWN_BYTES`); this only stops a runaway hub filling the disk.
pub const SHOWN_FETCH_MAX_BYTES: u64 = 64 * 1024 * 1024;

/// A file's name made safe to keep on this computer: the last path part only, no control characters, no leading dots
/// (never a hidden file, never `..`), at most 120 characters. "file" when nothing is left.
pub fn safe_file_name(name: &str) -> String {
    let last = name.rsplit(['/', '\\']).next().unwrap_or("");
    let cleaned: String = last.chars().filter(|c| !c.is_control() && *c != ':').collect();
    let trimmed = cleaned.trim().trim_start_matches('.').trim();
    let short: String = trimmed.chars().take(120).collect();
    if short.is_empty() { "file".to_string() } else { short }
}

/// An id made safe as one folder name.
pub fn safe_id(id: &str) -> String {
    let s: String = id.chars().filter(|c| c.is_ascii_alphanumeric() || *c == '-' || *c == '_').take(80).collect();
    if s.is_empty() { "x".to_string() } else { s }
}

/// Where a shown file is kept on this computer once fetched: `<cache>/chat-files/<thread>/<attachment>/<name>`.
pub fn shown_local_path(cache: &std::path::Path, thread_id: &str, attachment_id: &str, name: &str) -> std::path::PathBuf {
    cache.join("chat-files").join(safe_id(thread_id)).join(safe_id(attachment_id)).join(safe_file_name(name))
}

/// Kinds that RUN something when opened (an app, a script, an installer, a Finder location file). Clicking one shows it
/// in Finder instead of opening it. THREAT MODEL: accidents (the assistant shows a script; a click must not run it).
pub fn opening_would_run(name: &str) -> bool {
    const RUNS: &[&str] = &[
        "app", "command", "sh", "bash", "zsh", "tool", "pkg", "mpkg", "terminal", "workflow", "action", "scpt", "scptd",
        "applescript", "jar", "py", "pl", "rb", "inetloc", "fileloc", "webloc", "prefpane", "osax", "dmg", "exe", "bat", "cmd",
        "ps1", "msi", "vbs", "lnk",
    ];
    let ext = std::path::Path::new(name).extension().and_then(|e| e.to_str()).unwrap_or("").to_ascii_lowercase();
    ext.is_empty() || RUNS.contains(&ext.as_str())
}

/// Joins a shown file's pieces (`GET .../attachments/{aid}?offset&length`) in order, any kind. Each piece is handed back
/// to be written straight to disk, so nothing is held whole in memory.
#[derive(Debug, Default)]
pub struct FileWalk {
    pub got: u64,
}

impl FileWalk {
    pub fn query(&self) -> String {
        format!("offset={}&length={}", self.got, IMAGE_PIECE)
    }
    /// The piece's bytes and whether it was the last.
    pub fn feed(&mut self, page: &Value) -> Result<(Vec<u8>, bool), String> {
        use base64::Engine;
        if page.get("size_bytes").and_then(|s| s.as_u64()).map_or(false, |s| s > SHOWN_FETCH_MAX_BYTES) {
            return Err("That file is too big to open here.".into());
        }
        if page.get("offset").and_then(|o| o.as_u64()).map_or(false, |o| o != self.got) {
            return Err("pieces out of order".into());
        }
        let piece = base64::engine::general_purpose::STANDARD
            .decode(page.get("data_b64").and_then(|d| d.as_str()).unwrap_or("").trim())
            .map_err(|_| "unreadable piece".to_string())?;
        let done = page.get("done").and_then(|d| d.as_bool()).unwrap_or(false);
        if piece.is_empty() && !done {
            return Err("the hub sent an empty piece".into());
        }
        self.got += piece.len() as u64;
        if self.got > SHOWN_FETCH_MAX_BYTES {
            return Err("That file is too big to open here.".into());
        }
        Ok((piece, done))
    }
}

// ------------------------------------------------------------------------------------------------ files sent by path

/// The hub's `MAX_ATTACHMENT_BYTES` (4 GB): the most one file picked or dropped on this computer may be. It is sent from
/// disk in pieces (`chat_begin_turn`), never read whole; the hub's `begin` answer stays the authority.
pub const MAX_PATH_BYTES: u64 = 4 * 1024 * 1024 * 1024;

pub fn check_path_size(name: &str, size: u64) -> Result<(), String> {
    if size == 0 {
        return Err(format!("{name} is empty, so there is nothing to send."));
    }
    if size > MAX_PATH_BYTES {
        return Err(format!("{name} is {:.1} GB. The most one file can be is 4 GB.", size as f64 / 1073741824.0));
    }
    Ok(())
}

/// A file picked or dropped on this computer, staged for the next message by its path.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PickedFile {
    pub name: String,
    pub path: String,
    pub size_bytes: u64,
}

/// Files staged from paths, and the sentence for any that were refused (a folder, empty, over 4 GB, unreadable).
#[derive(Debug, Clone, PartialEq, Serialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct StagedFiles {
    pub files: Vec<PickedFile>,
    pub refused: Option<String>,
}

/// Any kind of file is taken; only a folder, an empty file, one over 4 GB, or one that cannot be read is refused.
pub fn stage_paths(paths: &[std::path::PathBuf]) -> StagedFiles {
    let mut out = StagedFiles::default();
    let mut no: Vec<String> = Vec::new();
    for p in paths {
        let name = p.file_name().and_then(|n| n.to_str()).unwrap_or("That file").to_string();
        match std::fs::metadata(p) {
            Ok(m) if m.is_dir() => no.push(format!("{name} is a folder. Zip it, or pick the files in it.")),
            Ok(m) => match check_path_size(&name, m.len()) {
                Ok(()) if out.files.len() >= MAX_FILES => no.push(too_many_files(paths.len())),
                Ok(()) => out.files.push(PickedFile { name, path: p.to_string_lossy().into_owned(), size_bytes: m.len() }),
                Err(why) => no.push(why),
            },
            Err(_) => no.push(format!("{name} could not be read on this computer.")),
        }
    }
    no.dedup();
    out.refused = (!no.is_empty()).then(|| no.join(" "));
    out
}

// ------------------------------------------------------------------------------------------------ reading in pages

/// One step of reading a conversation.
#[derive(Debug, PartialEq)]
pub enum Step {
    /// Ask for the page at `query()`.
    Next,
    Done,
}

/// THE ONLY PLACE A THREAD IS ASKED FOR (`ChatThreadPaging`). A read with no parameters is the whole transcript, which over
/// the relay is refused once it passes about 1 MiB sealed, the same size every time. Every read therefore carries `paged=1`
/// and walks the pages, joining them. Only the TURNS are walked: the measurements come after the last turn and nothing on
/// screen uses them.
///
/// `resuming` is what the caller already holds of THIS thread: a thread only gains turns at the end, so the walk starts after
/// them. If the hub reports fewer turns than that, it is not the thread that was held and it is read again from the start.
#[derive(Debug, Clone)]
pub struct Walk {
    pub turns: Vec<Turn>,
    pub status: String,
    /// The job working on this conversation right now (the thread's own `job_id`). Absent from an older hub.
    pub job_id: Option<String>,
    /// The thread's `activity` block from the newest page (its Owlka job cards ride in it). Absent from an older hub.
    pub activity: Option<Value>,
    from: usize,
    measured_from: usize,
    restarted: bool,
    pages: u32,
}

impl Walk {
    pub fn new(resuming: Option<Vec<Turn>>) -> Walk {
        let turns = resuming.unwrap_or_default();
        Walk { from: turns.len(), turns, status: "idle".into(), job_id: None, activity: None, measured_from: 0, restarted: false, pages: 0 }
    }

    /// The query for the next page. `paged=1` is here and nowhere else, so it cannot be dropped from one caller.
    pub fn query(&self) -> String {
        format!("paged=1&from={}&measured_from={}", self.from, self.measured_from)
    }

    pub fn feed(&mut self, page: &Value) -> Result<Step, String> {
        self.pages += 1;
        if let Some(st) = page.get("status").and_then(|x| x.as_str()) {
            self.status = st.to_string();
        }
        self.job_id = page.get("job_id").and_then(|x| x.as_str()).filter(|x| !x.is_empty()).map(str::to_string);
        if let Some(a) = page.get("activity").filter(|a| a.is_object()) {
            self.activity = Some(a.clone());
        }
        if let Some(total) = page.get("transcript_total").and_then(|t| t.as_u64()) {
            if (total as usize) < self.from && !self.restarted {
                self.turns.clear();
                self.from = 0;
                self.measured_from = 0;
                self.restarted = true;
                return Ok(Step::Next);
            }
        }
        if let Some(a) = page.get("transcript").and_then(|t| t.as_array()) {
            self.turns.extend(a.iter().map(turn_from));
        }
        let Some(next) = page.get("next_from").and_then(|n| n.as_u64()).map(|n| n as usize) else {
            return Ok(Step::Done);
        };
        if next <= self.from || self.pages >= 2_000 {
            return Err("The hub's conversation pages did not advance.".to_string());
        }
        self.from = next;
        self.measured_from = page.get("next_measured_from").and_then(|n| n.as_u64()).unwrap_or(0) as usize;
        Ok(Step::Next)
    }
}

// ------------------------------------------------------------------------------------------------ what is on screen

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct WorkStep {
    pub line: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ProposalView {
    pub id: String,
    pub kind: Kind,
    pub printer_id: String,
    pub title: String,
    pub what_happens: String,
    pub why_risky: String,
    /// Where it is done, in a sentence. Always says that nothing was sent.
    pub note: String,
    /// Only the latest exchange's proposals can be answered; older ones are history.
    pub actionable: bool,
    /// "offered" | "declined" | "opened" | "started" | "stale" | "working" | "recheck" | "sent" | "refused"
    pub status: String,
    pub status_words: Option<String>,
    /// The one button this proposal can have: "Start print" (opens the start screen), "Open Models", "Do it" (a command).
    pub button: Option<String>,
    /// For a start: the file it names, shown on the card.
    pub file: Option<String>,
    /// The state the assistant saw. A start screen opened from this card is bound to it.
    pub state: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Item {
    pub id: String,
    /// "customer" | "assistant" | "work" | "proposal"
    pub kind: &'static str,
    pub text: String,
    pub attached: Option<String>,
    /// For an assistant line: "answer" | "question" | "problem".
    pub tone: Option<&'static str>,
    /// For a work line: the one-line summary and the per-step notes.
    pub steps: Vec<WorkStep>,
    pub proposal: Option<ProposalView>,
    /// "devd" when the developer daemon wrote this line; None for every other line.
    pub source: Option<String>,
    pub job_id: Option<String>,
    /// A devd question's options. Empty for every other line (other questions keep their bullets in `text`).
    pub options: Vec<String>,
    /// TRUE only for the LATEST devd question while the thread waits for an answer: its options are live buttons.
    pub answerable: bool,
    pub image: Option<ItemImage>,
    /// Pictures (inline) and files (chips) the assistant showed on this line (`show_file`).
    pub shown: Vec<ItemFile>,
    /// The words a Retry button sends as an ordinary message: set only on the NEWEST Owlka "approved but not run" note
    /// that has no customer message after it. None for every other line.
    pub retry_text: Option<String>,
}

/// A picture on an assistant line, fetched by `chat_image` (contract section 2).
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ItemImage {
    pub thread_id: String,
    pub attachment_id: String,
    pub name: String,
}

/// A picture or file the assistant showed, as the screen draws it: a picture inline, anything else a chip with its name
/// and `kind_words`. Opened, saved and shared by `chat_file_open` / `_save` / `_share` / `_reveal`.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ItemFile {
    pub thread_id: String,
    pub attachment_id: String,
    pub name: String,
    pub picture: bool,
    pub kind_words: String,
}

impl Item {
    fn plain(id: String, kind: &'static str, text: String) -> Item {
        Item { id, kind, text, attached: None, tone: None, steps: vec![], proposal: None, source: None, job_id: None, options: vec![], answerable: false, image: None, shown: vec![], retry_text: None }
    }
    pub fn customer(id: String, text: String, attached: Option<String>) -> Item {
        Item { attached, ..Item::plain(id, "customer", text) }
    }
    pub fn assistant(id: String, text: String, tone: &'static str) -> Item {
        Item { tone: Some(tone), ..Item::plain(id, "assistant", text) }
    }
}

/// `read_text_file` -> "read text file". The hub's own tool name, made readable and nothing invented.
pub fn human_tool(t: &str) -> String {
    let n = t.replace('_', " ");
    let n = n.trim();
    if n.is_empty() {
        "a tool".to_string()
    } else {
        n.to_string()
    }
}

/// The words on a work line: distinct tool names in the order first used, and how many steps were refused.
pub fn work_summary(steps: &[(String, bool)]) -> String {
    let mut names: Vec<String> = vec![];
    for (tool, _) in steps {
        let n = human_tool(tool);
        if !names.contains(&n) {
            names.push(n);
        }
    }
    let shown = names.iter().take(4).cloned().collect::<Vec<_>>().join(", ")
        + &if names.len() > 4 { format!(" and {} more", names.len() - 4) } else { String::new() };
    let refused = steps.iter().filter(|(_, r)| *r).count();
    let mut words = format!("Used tools: {shown} ({} step{}", steps.len(), if steps.len() == 1 { "" } else { "s" });
    if refused > 0 {
        words += &format!(", {refused} refused");
    }
    words + ")"
}

/// The conversation: what the customer said, what the assistant said, and between them ONE line wherever tools were used.
/// A raw transcript is mostly machinery (a tool turn can be 200 KB), so the work is represented, not shown whole.
/// The proposals come out as plain items; `decorate` turns them into cards.
pub fn items_from_turns(turns: &[Turn], thread: &str) -> Vec<(Item, Option<Proposal>)> {
    let mut out: Vec<(Item, Option<Proposal>)> = vec![];
    let mut run: Vec<(String, String, bool)> = vec![];
    let mut run_start = 0usize;
    fn flush(out: &mut Vec<(Item, Option<Proposal>)>, run: &mut Vec<(String, String, bool)>, start: usize) {
        if run.is_empty() {
            return;
        }
        let flags: Vec<(String, bool)> = run.iter().map(|(t, _, r)| (t.clone(), *r)).collect();
        let mut item = Item::plain(format!("w{start}"), "work", work_summary(&flags));
        item.steps = run
            .iter()
            .map(|(tool, note, refused)| WorkStep {
                line: format!("{}{}: {}", human_tool(tool), if *refused { " (refused)" } else { "" }, note),
            })
            .collect();
        out.push((item, None));
        run.clear();
    }
    for (i, t) in turns.iter().enumerate() {
        match t.role.as_str() {
            "tool" => {
                if run.is_empty() {
                    run_start = i;
                }
                let note: String = t.text.lines().next().unwrap_or("").chars().take(160).collect();
                run.push((t.tool.clone(), note, t.ok == Some(false)));
            }
            "customer" => {
                flush(&mut out, &mut run, run_start);
                out.push((Item::customer(format!("t{i}"), t.text.clone(), t.attached_name.clone()), None));
            }
            "assistant" => {
                flush(&mut out, &mut run, run_start);
                let item = match t.kind.as_deref() {
                    Some("question") if t.source.as_deref() == Some("devd") && t.options.iter().any(|o| !o.is_empty()) => {
                        // devd's options are BUTTONS (slice 1c), so they are not also listed as bullets.
                        let mut it = Item::assistant(format!("t{i}"), t.text.clone(), "question");
                        it.options = t.options.iter().filter(|o| !o.is_empty()).cloned().collect();
                        it
                    }
                    Some("question") => {
                        let opts = t.options.iter().filter(|o| !o.is_empty()).map(|o| format!("\u{2022} {o}"));
                        let text = std::iter::once(t.text.clone()).chain(opts).filter(|x| !x.is_empty()).collect::<Vec<_>>().join("\n");
                        Item::assistant(format!("t{i}"), text, "question")
                    }
                    Some("refusal") => {
                        let text = [t.text.as_str(), t.fix.as_deref().unwrap_or("")].iter().filter(|x| !x.is_empty()).cloned().collect::<Vec<_>>().join(" ");
                        Item::assistant(format!("t{i}"), text, "problem")
                    }
                    _ => Item::assistant(format!("t{i}"), t.text.clone(), "answer"),
                };
                let mut item = item;
                if t.source.as_deref() == Some("devd") {
                    item.source = t.source.clone();
                    item.job_id = t.job_id.clone();
                }
                item.image = t.image.as_ref().map(|(a, n)| ItemImage { thread_id: thread.to_string(), attachment_id: a.clone(), name: n.clone() });
                item.shown = t
                    .shown
                    .iter()
                    .map(|f| ItemFile {
                        thread_id: thread.to_string(),
                        attachment_id: f.attachment_id.clone(),
                        name: f.name.clone(),
                        picture: f.picture,
                        kind_words: file_kind_words(&f.name, f.size_bytes),
                    })
                    .collect();
                out.push((item, None));
                for (n, p) in t.proposals.iter().enumerate() {
                    let mut card = Item::plain(format!("{thread}|p{i}.{n}"), "proposal", String::new());
                    card.text = p.title.clone();
                    out.push((card, Some(p.clone())));
                }
            }
            _ => {}
        }
    }
    flush(&mut out, &mut run, run_start);
    // Retry: only the newest "approved_not_run" Owlka note, and only while the customer has not spoken since.
    if let Some(i) = turns.iter().rposition(|t| t.role == "assistant" && t.kind.as_deref() == Some("owlka") && t.event.as_deref() == Some("approved_not_run") && t.retry_text.is_some()) {
        if !turns[i + 1..].iter().any(|t| t.role == "customer") {
            let id = format!("t{i}");
            if let Some((it, _)) = out.iter_mut().find(|(it, _)| it.id == id) {
                it.retry_text = turns[i].retry_text.clone();
            }
        }
    }
    out
}

/// WHICH LINE SHOWS LIVE BUTTONS: the latest devd question, only while the thread waits for an answer (`needs_answer`) and only
/// if the customer has not spoken since (a tap is a customer turn, so a tapped question is never live again). Returns the
/// index of that turn. Everything else, including every non-devd question, is None.
pub fn live_devd_question(turns: &[Turn], status: &str) -> Option<usize> {
    if status != "needs_answer" {
        return None;
    }
    let i = turns.iter().rposition(|t| t.role == "assistant" && t.kind.as_deref() == Some("question") && t.source.as_deref() == Some("devd") && t.options.iter().any(|o| !o.is_empty()))?;
    if turns[i + 1..].iter().any(|t| t.role == "customer") {
        return None;
    }
    Some(i)
}

/// `items_from_turns` plus the live-button mark, which needs the thread's status.
pub fn items_for_screen(turns: &[Turn], thread: &str, status: &str) -> Vec<(Item, Option<Proposal>)> {
    let mut items = items_from_turns(turns, thread);
    if let Some(i) = live_devd_question(turns, status) {
        let id = format!("t{i}");
        for (item, _) in items.iter_mut().filter(|(it, _)| it.id == id) {
            item.answerable = true;
        }
    }
    items
}

/// "offered" | "declined" | "opened" | "started" | "stale", as remembered for a proposal id.
pub type Decided = std::collections::HashMap<String, String>;

pub const DECLINED_WORDS: &str = "Cancelled. Nothing was sent.";
pub const OPENED_WORDS: &str = "Opened Models. Nothing was prepared or sent.";
pub const EARLIER_WORDS: &str = "From earlier in this conversation. Ask the assistant again if you still want it.";
/// The phone's `ChatProposalController.staleWords`.
pub const STALE_WORDS: &str = "The printer changed since this was suggested, so nothing was sent. Ask the assistant again if you still want it.";
pub const STARTED_WORDS: &str = "Print started from the start screen.";
pub const OPENING_START_WORDS: &str = "The start screen is open. Nothing has been sent.";
/// The phone's words for a start that did not name exactly one file.
pub const START_NO_FILE_WORDS: &str = "That start did not name one file, so nothing was sent. Ask the assistant to offer it again.";
pub const START_BUTTON: &str = "Start print";

pub const DO_IT_BUTTON: &str = "Do it";

/// What each kind of card says before it is answered: the phone's `ChatProposalCard` notes. A start opens the app's own
/// start screen; a command is sent by "Do it" (`CommandRun`); a prepare only opens Models.
pub fn note_for(kind: Kind) -> &'static str {
    match kind {
        Kind::Start => "Nothing has started. A started print cannot be recalled, so you confirm it on the start screen first.",
        // Not "this cannot be undone": a pause is undone by a resume. The hub's own card says what is risky about each one.
        Kind::Command => "Nothing is sent until you press Do it, and then only if the printer is still as the assistant saw it.",
        Kind::Prepare => "Nothing is prepared, sliced or sent. Open Models to prepare it yourself.",
    }
}



// ------------------------------------------------------------------------------------------------ a command proposal

/// The phone's `ChatProposalGuard`, word for word: the phone's own refusal of a COMMAND proposal, before anything is sent.
/// The hub refuses the same families from chat too; this is the first line. THREAT MODEL: a mistaken proposal, not one
/// built to evade the list.
pub mod guard {
    use serde_json::Value;

    /// Phone parity (B13): the phone refuses ONLY a raw start. Stop, home, jog, extrude, calibrate, skip-object and the restart
    /// / emergency-stop / cancel G-code words are proposed by the hub with a card, and the customer's tap on that card is the
    /// confirmation; the hub's own approval gating still applies on the same `/commands` path.
    pub const NEVER_PREFIXES: [&str; 1] = ["SDCARD_PRINT_FILE"];
    pub const NEVER_FRAGMENTS: [&str; 3] = ["PRINT_START", "START_PRINT", "PROJECT_FILE"];
    pub const START_ACTIONS: [&str; 3] = ["start", "print", "reprint"];
    pub const RAW_START_WORDS: &str = "That is a raw start command, and a print is never started that way. It starts from its own start screen, where you see the file and the colours. Ask the assistant to offer the start again. Nothing was sent.";

    /// Letters, digits and underscore make a word; everything else ends one. Upper-cased.
    pub fn words(text: &str) -> Vec<String> {
        text.to_uppercase()
            .split(|c: char| !(c.is_alphanumeric() || c == '_'))
            .filter(|w| !w.is_empty())
            .map(str::to_string)
            .collect()
    }
    pub fn is_start_word(w: &str) -> bool {
        ["M23", "M24", "M32"].contains(&w) || NEVER_PREFIXES.iter().any(|p| w.starts_with(p)) || NEVER_FRAGMENTS.iter().any(|f| w.contains(f))
    }

    /// `ChatProposalGuard.refusal`: why this command proposal must not be sent from a chat card, or None.
    pub fn refusal(action: &str, args: &Value) -> Option<&'static str> {
        let a = action.trim().to_lowercase();
        let aw = words(&a);
        if START_ACTIONS.contains(&a.as_str()) || aw.iter().any(|w| is_start_word(w)) {
            return Some(RAW_START_WORDS);
        }
        for v in args.as_object().into_iter().flat_map(|o| o.values()) {
            let Some(line) = v.as_str() else { continue };
            let ws = words(line);
            if ws.iter().any(|w| is_start_word(w)) {
                return Some(RAW_START_WORDS);
            }
        }
        None
    }
}

/// What came of "Do it" on a command proposal, kept while the app runs (the phone's `ChatProposalController.Status`).
#[derive(Debug, Clone, PartialEq)]
pub enum CommandRun {
    /// The request is in flight. A second tap sends nothing.
    Working,
    /// The hub's card said something other than the proposal. Its words are shown; the next "Do it" resends `body` once
    /// with `token`. Nothing has been sent.
    Recheck { body: Value, token: String, card: crate::controls::Card },
    /// Sent. The words say what was done.
    Sent(String),
    /// Not sent, and final: the words say why.
    Refused(String),
}
pub type Runs = std::collections::HashMap<String, CommandRun>;

pub const RECHECK_WORDS: &str = "The details changed since the assistant suggested this. Read them again.";
pub const WORKING_WORDS: &str = "Sending to the printer.";
pub const AGAIN_WORDS: &str = "The hub still wants a fresh confirmation, so nothing was sent. Ask the assistant again.";
pub const NO_STATE_WORDS: &str = "That suggestion did not say what state the printer was in, so nothing was sent. Ask the assistant again.";

/// `PrinterCommandModel.sentText`.
pub fn sent_text(action: &str) -> &'static str {
    match action {
        "pause" => "Paused.",
        "resume" => "Resumed.",
        "stop" => "Stopped.",
        "speed" => "Speed set.",
        "flow" => "Flow set.",
        "fan" => "Fan set.",
        "light" => "Light changed.",
        "temp" => "Temperature set.",
        "jog" => "Moved.",
        "home" => "Homing.",
        "extrude" => "Extruding.",
        "calibrate" => "Calibration started.",
        "exclude_object" => "Objects skipped.",
        "start" => "Print started.",
        _ => "Sent.",
    }
}

/// The phone's test for "his tap was the consent": the hub's fresh card says what he was shown.
pub fn card_matches(p: &Proposal, card: &crate::controls::Card) -> bool {
    card.title == p.title && card.what_happens == p.what_happens
}

/// True when the request to the hub never connected (the hub is not running, or could not be reached), so nothing can have
/// been received. Any other failure may have arrived, and stays final (C22).
pub fn request_never_arrived(e: &str) -> bool {
    e == crate::hub::COULD_NOT_REACH || e == crate::hub::HubError::NotRunning.to_string()
}

/// What the card says after a failure that sent nothing: the reason, that nothing was sent, and that "Do it" tries again.
pub fn try_again_words(e: &str) -> String {
    format!("{}. Nothing was sent. Press Do it to try again.", e.trim_end_matches('.'))
}

/// A refusal's words, ending the way the phone ends them: "... Nothing was sent." (not said twice).
pub fn not_sent(words: &str) -> String {
    let w = words.trim();
    if w.contains("Nothing was sent") { w.to_string() } else { format!("{w} Nothing was sent.") }
}

/// True when a start proposal can open the start screen: it names one file and says what state the assistant saw.
pub fn start_ready(p: &Proposal) -> bool {
    p.kind == Kind::Start && p.file.is_some() && !p.state.trim().is_empty()
}

/// Puts the proposals' cards in place. A proposal can be answered only while it belongs to the latest exchange: once the
/// customer has said something after it, it is history.
pub fn decorate(items: Vec<(Item, Option<Proposal>)>, decided: &Decided) -> Vec<Item> {
    decorate_with(items, decided, &Runs::new())
}

/// `decorate`, with what came of any command proposal's "Do it".
pub fn decorate_with(items: Vec<(Item, Option<Proposal>)>, decided: &Decided, runs: &Runs) -> Vec<Item> {
    let last_said = items.iter().rposition(|(i, _)| i.kind == "customer");
    items
        .into_iter()
        .enumerate()
        .map(|(n, (mut item, p))| {
            if let Some(p) = p {
                let actionable = last_said.map_or(true, |l| n > l);
                let run = if p.kind == Kind::Command { runs.get(&item.id) } else { None };
                let status = match run {
                    Some(CommandRun::Working) => "working".to_string(),
                    Some(CommandRun::Recheck { .. }) => "recheck".to_string(),
                    Some(CommandRun::Sent(_)) => "sent".to_string(),
                    Some(CommandRun::Refused(_)) => "refused".to_string(),
                    None => decided.get(&item.id).cloned().unwrap_or_else(|| "offered".to_string()),
                };
                let broken_start = p.kind == Kind::Start && !start_ready(&p);
                let status_words = match status.as_str() {
                    "declined" => Some(DECLINED_WORDS.to_string()),
                    "opened" => Some(OPENED_WORDS.to_string()),
                    "started" => Some(STARTED_WORDS.to_string()),
                    "stale" => Some(STALE_WORDS.to_string()),
                    "working" => Some(WORKING_WORDS.to_string()),
                    "sent" | "refused" => match run {
                        Some(CommandRun::Sent(w)) | Some(CommandRun::Refused(w)) => Some(w.clone()),
                        _ => None,
                    },
                    _ if !actionable => Some(EARLIER_WORDS.to_string()),
                    "recheck" => Some(RECHECK_WORDS.to_string()),
                    _ if broken_start => Some(START_NO_FILE_WORDS.to_string()),
                    _ => None,
                };
                let button = match p.kind {
                    Kind::Prepare => Some("Open Models".to_string()),
                    Kind::Start if !broken_start => Some(START_BUTTON.to_string()),
                    Kind::Start => None,
                    Kind::Command => Some(DO_IT_BUTTON.to_string()),
                };
                // A recheck shows the HUB's card, not the proposal's: that is what "Do it" will now consent to.
                let (title, what_happens, why_risky) = match run {
                    Some(CommandRun::Recheck { card, .. }) => (card.title.clone(), card.what_happens.clone(), card.why_risky.clone()),
                    _ => (p.title, p.what_happens, p.why_risky),
                };
                item.proposal = Some(ProposalView {
                    id: item.id.clone(),
                    kind: p.kind,
                    printer_id: p.printer_id,
                    title,
                    what_happens,
                    why_risky,
                    note: note_for(p.kind).to_string(),
                    actionable: actionable && (status == "offered" || status == "recheck"),
                    button,
                    file: p.file,
                    state: p.state,
                    status,
                    status_words,
                });
                item.text = String::new();
            }
            item
        })
        .collect()
}

// ------------------------------------------------------------------------------------------------ answering a proposal

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ProposalOutcome {
    pub words: String,
    /// The screen to switch to (navigation only), if any.
    pub go_to: Option<&'static str>,
    pub status: &'static str,
}

/// "Not now" / the card's one button for a start or a prepare. THERE IS NO REQUEST BEHIND EITHER: the function takes no
/// hub and cannot send. Accepting only says which screen to show: a start opens the start screen (`go_to: "start"`, and
/// the screen is opened FOR THIS PROPOSAL by id, so its printer, file and state are the proposal's), where nothing is sent
/// until the customer presses Start printing; a prepare moves to Models. A start stays "offered" until the start screen
/// reports what came of it, so closing that screen leaves the card as it was. A COMMAND's "Do it" is not answered here: it
/// is `lib.rs`'s `chat_command_in`, which sends; reaching this with one sends nothing and says so.
pub fn proposal_answer(kind: Kind, accept: bool) -> ProposalOutcome {
    if !accept {
        return ProposalOutcome { words: DECLINED_WORDS.to_string(), go_to: None, status: "declined" };
    }
    match kind {
        Kind::Prepare => ProposalOutcome { words: OPENED_WORDS.to_string(), go_to: Some("models"), status: "opened" },
        Kind::Start => ProposalOutcome { words: OPENING_START_WORDS.to_string(), go_to: Some("start"), status: "offered" },
        Kind::Command => ProposalOutcome { words: "Nothing was sent.".to_string(), go_to: None, status: "offered" },
    }
}

// ------------------------------------------------------------------------------------------------ sending

/// The size check, BEFORE anything is read or sent. `size` is the file's declared size in bytes.
pub fn too_big_words(size: usize) -> String {
    format!(
        "That is {:.1} MB. The most the assistant can take from this computer is {} MB, so a smaller photo or file is needed.",
        size as f64 / (1024.0 * 1024.0),
        MAX_BYTES / (1024 * 1024)
    )
}

pub fn check_declared(size: usize) -> Result<(), String> {
    if size == 0 {
        return Err("That file is empty, so there is nothing to send.".to_string());
    }
    if size > MAX_BYTES {
        return Err(too_big_words(size));
    }
    Ok(())
}

/// How many bytes `b64` decodes to, without decoding it (so an over-limit file is refused before it is expanded).
pub fn decoded_len(b64: &str) -> usize {
    let t = b64.trim();
    let pad = t.bytes().rev().take_while(|b| *b == b'=').count().min(2);
    (t.len() / 4 * 3).saturating_sub(pad) + (t.len() % 4).saturating_sub(1).min(2)
}

/// The most one `GET .../attachments/{aid}` piece may ask for (contract section 2: it fits a relay frame once sealed).
pub const IMAGE_PIECE: usize = 393_216;
/// A picture bigger than this is not shown (a runaway hub must not fill memory).
pub const IMAGE_MAX_BYTES: usize = 32 * 1024 * 1024;
/// Videos the owner may attach when the hub's developer mode is on (contract section 4). The hub's `begin` answer is the
/// authority: this only stops a hopeless read of a huge file of any other kind.
pub const VIDEO_MAX_BYTES: usize = 200 * 1024 * 1024;

pub fn is_video_name(name: &str) -> bool {
    let n = name.trim().to_ascii_lowercase();
    n.ends_with(".mp4") || n.ends_with(".mov")
}

/// `check_declared`, but a video (mp4/mov) is judged against the video limit; the hub then says what applies to this caller.
pub fn check_declared_named(size: usize, name: &str) -> Result<(), String> {
    if is_video_name(name) {
        if size == 0 {
            return check_declared(0);
        }
        if size > VIDEO_MAX_BYTES {
            return Err(format!("That video is {:.0} MB. The most that can be sent is {} MB.", size as f64 / 1048576.0, VIDEO_MAX_BYTES / 1048576));
        }
        return Ok(());
    }
    check_declared(size)
}

/// After `begin`: the hub's own `max_bytes` for this caller and file. None when it did not say.
pub fn over_hub_limit(size: usize, begin: &Value) -> Option<String> {
    let max = begin.get("max_bytes").and_then(|m| m.as_u64())? as usize;
    (size > max).then(|| format!("That file is {:.1} MB. The most the hub will take from this computer for it is {:.1} MB, so nothing was sent.", size as f64 / 1048576.0, max as f64 / 1048576.0))
}

/// Joins a picture's pieces (`GET .../attachments/{aid}?offset&length`) in order.
#[derive(Debug, Default)]
pub struct ImageWalk {
    pub bytes: Vec<u8>,
}

impl ImageWalk {
    pub fn query(&self) -> String {
        format!("offset={}&length={}", self.bytes.len(), IMAGE_PIECE)
    }
    /// Ok(true) when that was the last piece.
    pub fn feed(&mut self, page: &Value) -> Result<bool, String> {
        use base64::Engine;
        if page.get("kind").and_then(|k| k.as_str()).map_or(false, |k| k != "image") {
            return Err("not a picture".into());
        }
        if page.get("offset").and_then(|o| o.as_u64()).map_or(false, |o| o as usize != self.bytes.len()) {
            return Err("pieces out of order".into());
        }
        let piece = base64::engine::general_purpose::STANDARD
            .decode(page.get("data_b64").and_then(|d| d.as_str()).unwrap_or("").trim())
            .map_err(|_| "unreadable piece".to_string())?;
        let done = page.get("done").and_then(|d| d.as_bool()).unwrap_or(false);
        if piece.is_empty() && !done {
            return Err("the hub sent an empty piece".into());
        }
        self.bytes.extend(piece);
        if self.bytes.len() > IMAGE_MAX_BYTES {
            return Err("picture too large".into());
        }
        Ok(done)
    }
    /// `data:` URL for the webview, typed by the bytes' own signature.
    pub fn data_url(&self) -> String {
        use base64::Engine;
        let b = &self.bytes;
        let mime = if b.starts_with(&[0x89, b'P', b'N', b'G']) {
            "image/png"
        } else if b.starts_with(b"GIF8") {
            "image/gif"
        } else if b.len() > 12 && &b[0..4] == b"RIFF" && &b[8..12] == b"WEBP" {
            "image/webp"
        } else {
            "image/jpeg"
        };
        format!("data:{mime};base64,{}", base64::engine::general_purpose::STANDARD.encode(b))
    }
}

/// Never trust the hub to ask for more than a relay frame holds (`ChatAttachmentUpload.run`).
pub fn chunk_step(hub_says: Option<u64>) -> usize {
    (hub_says.unwrap_or(CHUNK_BYTES as u64) as usize).clamp(1, CHUNK_BYTES)
}

pub fn begin_body(name: &str, size: usize) -> Value {
    json!({"name": name, "size_bytes": size})
}

pub fn chunk_body(index: usize, piece: &[u8]) -> Value {
    use base64::Engine;
    json!({"index": index, "data_b64": base64::engine::general_purpose::STANDARD.encode(piece)})
}

/// The body of `POST .../turns`: `{message}` plus `file: {attachment_id}` when a file was uploaded.
pub fn turn_body(message: &str, attachment_id: Option<&str>) -> Value {
    let mut b = json!({"message": message});
    if let Some(a) = attachment_id {
        b["file"] = json!({"attachment_id": a});
    }
    b
}

/// The hub's `MAX_CHAT_FILES`: the most files on one message.
pub const MAX_FILES: usize = 10;

pub fn too_many_files(n: usize) -> String {
    format!("That is {n} files. Attach at most {MAX_FILES} to one message.")
}

/// A turn with SEVERAL uploaded files (`files: [{attachment_id}]`, the hub's bundle). One file stays `turn_body`'s `file`.
pub fn turn_body_files(message: &str, attachment_ids: &[String]) -> Value {
    json!({"message": message, "files": attachment_ids.iter().map(|a| json!({"attachment_id": a})).collect::<Vec<_>>()})
}

/// A turn about a file that is already on the hub's Mac: the hub reads it itself by its path, so nothing is uploaded. The
/// phone's `chatSendTurn(filePath:)`.
pub fn turn_body_for_file(message: &str, hub_path: &str) -> Value {
    json!({"message": message, "file": {"path": hub_path}})
}

// ------------------------------------------------------------------------------------------- "Ask about ..."

/// What an "Ask about ..." button opened Chat about (the phone's `ChatSubject`). A printer leads the first message with its
/// name; a file is attached by the path the hub listed it under, so the hub reads it and nothing is uploaded.
#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum AskSubject {
    Printer { name: String },
    File { path: String, name: String },
}

/// The chip above the field: what the conversation is about, in words, and what removing it does.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SubjectChip {
    /// "About SV08 Max", or the file's name.
    pub line: String,
    pub is_file: bool,
}

impl AskSubject {
    /// The subject with its words trimmed, or None when it cannot be stated honestly (a printer with no name, a file with
    /// no path). The phone opens nothing for those, and neither does this.
    pub fn checked(self) -> Option<AskSubject> {
        match self {
            AskSubject::Printer { name } => {
                let n = name.trim().to_string();
                (!n.is_empty()).then_some(AskSubject::Printer { name: n })
            }
            AskSubject::File { path, name } => {
                let p = path.trim().to_string();
                if p.is_empty() {
                    return None;
                }
                let n = name.trim();
                let n = if n.is_empty() { p.rsplit(['/', '\\']).next().unwrap_or(&p).to_string() } else { n.to_string() };
                Some(AskSubject::File { path: p, name: n })
            }
        }
    }

    pub fn chip(&self) -> SubjectChip {
        match self {
            AskSubject::Printer { name } => SubjectChip { line: format!("About {name}"), is_file: false },
            AskSubject::File { name, .. } => SubjectChip { line: name.clone(), is_file: true },
        }
    }

    /// The message as it goes to the hub. A printer leads it ("Asking about SV08 Max: ..."), because a line the assistant
    /// never sees is decoration (the phone's `sentPrefix`). A file goes as the attachment, so the words are unchanged.
    pub fn message(&self, words: &str) -> String {
        match self {
            AskSubject::Printer { name } => format!("Asking about {name}: {words}"),
            AskSubject::File { .. } => words.to_string(),
        }
    }

    pub fn hub_path(&self) -> Option<&str> {
        match self {
            AskSubject::File { path, .. } => Some(path),
            AskSubject::Printer { .. } => None,
        }
    }

    pub fn attached_name(&self) -> Option<String> {
        match self {
            AskSubject::File { name, .. } => Some(name.clone()),
            AskSubject::Printer { .. } => None,
        }
    }
}

/// One photo or file per message, as on the phone: a file asked about and a file picked as well is one too many.
pub const ONE_FILE_AT_A_TIME: &str = "The assistant can look at one photo or file at a time. Remove the others.";

/// What a finished turn says.
#[derive(Debug, Clone, PartialEq)]
pub enum Reply {
    Answer(String),
    /// The assistant needs something from the customer before it can answer.
    Question(String),
    /// The hub took the message and the turn then ended in a refusal. The hub's own sentence.
    Refused(String),
}

#[derive(Debug, PartialEq)]
pub enum JobPoll {
    /// `queued`, `running`, or anything this app does not know: keep waiting.
    Running,
    Finished(Reply),
}

pub fn job_poll(v: &Value) -> JobPoll {
    let result = v.get("result");
    let r = |k: &str| result.and_then(|r| r.get(k)).and_then(|x| x.as_str()).map(str::to_string);
    match v.get("state").and_then(|x| x.as_str()) {
        Some("needs_answer") => {
            JobPoll::Finished(Reply::Question(r("question").or_else(|| r("text")).unwrap_or_else(|| "The assistant has a question for you.".into())))
        }
        Some("failed") => {
            let why = [r("text"), r("fix")].into_iter().flatten().filter(|x| !x.is_empty()).collect::<Vec<_>>().join(" ");
            JobPoll::Finished(Reply::Refused(if why.is_empty() { "The assistant could not answer that.".into() } else { why }))
        }
        Some("done") => JobPoll::Finished(Reply::Answer(r("text").unwrap_or_default())),
        _ => JobPoll::Running,
    }
}

/// The reply text being written right now (`live_text` on a running job). None from an older hub or when nothing is written yet.
pub fn job_live_text(v: &Value) -> Option<String> {
    v.get("live_text").and_then(|x| x.as_str()).map(str::trim).filter(|x| !x.is_empty()).map(str::to_string)
}

/// The reply a finished turn left in the thread: the assistant turn that comes AFTER the last thing the customer said. None
/// while the turn has not ended. Used when the hub has forgotten the job (a restart), which is ordinary and not an error.
pub fn reply_from_turns(turns: &[Turn]) -> Option<Reply> {
    let last = turns.last().filter(|t| t.role == "assistant" && t.kind.as_deref() != Some("progress"))?;
    Some(match last.kind.as_deref() {
        Some("question") => Reply::Question(last.text.clone()),
        Some("refusal") => Reply::Refused([last.text.as_str(), last.fix.as_deref().unwrap_or("")].iter().filter(|x| !x.is_empty()).cloned().collect::<Vec<_>>().join(" ")),
        _ => Reply::Answer(last.text.clone()),
    })
}

/// What happened to a message. No state here can mean "probably went".
#[derive(Debug, Clone, Copy, Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub enum SendStatus {
    /// The hub did not take it. The words stay in the field.
    NotSent,
    Answered,
    /// Taken, and the assistant's turn ended in a refusal (its words are in the conversation).
    CouldNotAnswer,
    /// Taken, but the turn was cut off (a hub restart) before an answer.
    CutOff,
    /// Taken, but this app lost track of how it ended. The answer may still arrive.
    Waiting,
    /// A follow-up said while the assistant was still working: the hub fed it into the running turn (same job).
    Added,
}

/// `Not sent. <why> Your message is still here.` The words are KEPT: this is the sentence that says so.
pub fn not_sent_words(why: &str) -> String {
    let why = why.trim();
    if why.is_empty() {
        "Not sent. Something went wrong. Your message is still here.".to_string()
    } else {
        format!("Not sent. {why} Your message is still here.")
    }
}

/// The hub says this conversation does not exist: pruned after 30 days, beyond the newest 40, or deleted. The phone matches
/// 404 plus the word "conversation" in the hub's own sentence (`HubError.isConversationGone`); a missing ROUTE is also a 404
/// but carries this app's own words, not the hub's.
pub fn conversation_gone(e: &crate::hub::HubError) -> bool {
    matches!(e, crate::hub::HubError::Refused { status: 404, reason, .. }
        if !reason.starts_with(crate::hub::UNSAID_PREFIX) && reason.to_lowercase().contains("conversation"))
}

pub fn status_words(status: SendStatus, conversation_note: bool) -> Option<&'static str> {
    match status {
        SendStatus::CutOff if !conversation_note => Some(CUT_OFF),
        SendStatus::CouldNotAnswer => Some(COULD_NOT_ANSWER),
        SendStatus::Waiting if !conversation_note => Some(WAITING),
        _ => None,
    }
}

// ------------------------------------------------------------------------------------------------ tests

// ------------------------------------------------------------------------------------------------ Owlka job cards

/// A request the chat handed to Owlka (code, a build, a release), as a card that updates in place (redesign §7). Read from
/// the thread's `activity.owlka_jobs`; the hub decides every stage and line. The card is STATUS ONLY: its one button opens
/// Owlka, and "Send again" (only when the hub sets `resend`) asks the hub to resend the SAME request, never a second one.
pub const JOB_STAGES: [(&str, &str); 5] =
    [("sent", "Sent"), ("picked_up", "Picked up"), ("working", "Working"), ("waiting_for_you", "Waiting for you"), ("done", "Done")];

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct JobStage {
    pub key: &'static str,
    pub label: &'static str,
    /// "done", "current", "failed" or "todo".
    pub state: &'static str,
    /// Under a passed stage: when it began ("13:22"). Under the current one: how long it has been there ("6 min so far").
    pub note: Option<String>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct JobCard {
    pub id: String,
    pub title: String,
    pub stages: Vec<JobStage>,
    /// The hub's one line for where it is now. On a failure, the failure.
    pub line: Option<String>,
    /// "Waiting for you in Owlka." / "Owlka could not do this." / "Sent 30 minutes ago and not picked up yet." in bold
    /// before the line, or None.
    pub lead: Option<String>,
    /// "waiting", "failed", "stalled", "done" or "working": how the line is drawn.
    pub tone: &'static str,
    pub can_resend: bool,
    /// What "Open in Owlka" opens. None: the hub named no task, and the button opens Owlka itself.
    pub task_id: Option<String>,
}

fn since(secs: f64) -> String {
    let m = (secs.max(0.0) / 60.0).floor() as i64;
    match m {
        0 => "under a minute so far".to_string(),
        m if m < 60 => format!("{m} min so far"),
        m => format!("{} h {} min so far", m / 60, m % 60),
    }
}

/// The cards, in the hub's order. `now` is seconds since the epoch; `tz` says the clock times.
pub fn job_cards<Tz: chrono::TimeZone>(activity: Option<&Value>, now: f64, tz: &Tz) -> Vec<JobCard>
where
    Tz::Offset: std::fmt::Display,
{
    let Some(list) = activity.and_then(|a| a.get("owlka_jobs")).and_then(Value::as_array) else { return vec![] };
    list.iter().filter_map(|j| job_card(j, now, tz)).collect()
}

fn job_card<Tz: chrono::TimeZone>(j: &Value, now: f64, tz: &Tz) -> Option<JobCard>
where
    Tz::Offset: std::fmt::Display,
{
    let id = j.get("id").and_then(Value::as_str).filter(|s| !s.is_empty())?.to_string();
    let title = j.get("title").and_then(Value::as_str).map(str::trim).filter(|s| !s.is_empty()).unwrap_or("A request to Owlka").to_string();
    let stage = j.get("stage").and_then(Value::as_str).unwrap_or("sent");
    let cur = JOB_STAGES.iter().position(|(k, _)| *k == stage).unwrap_or(0);
    let at = |k: &str| j.get("stage_at").and_then(|a| a.get(k)).and_then(Value::as_f64);
    let failed = j.get("failed").and_then(Value::as_str).map(str::trim).filter(|s| !s.is_empty()).map(str::to_string);
    let stalled = j.get("stalled").and_then(Value::as_bool).unwrap_or(false);
    let clock = |secs: f64| {
        chrono::DateTime::from_timestamp(secs as i64, 0).map(|d| d.with_timezone(tz).format("%H:%M").to_string())
    };
    let done_all = stage == "done";
    let stages = JOB_STAGES
        .iter()
        .enumerate()
        .map(|(n, (k, label))| {
            let state = if n < cur || (done_all && n == cur) {
                "done"
            } else if n == cur {
                if failed.is_some() { "failed" } else { "current" }
            } else {
                "todo"
            };
            let note = match state {
                "done" => at(k).and_then(clock),
                "current" | "failed" => at(k).map(|t| since(now - t)),
                _ => None,
            };
            JobStage { key: k, label, state, note }
        })
        .collect();
    let line = failed.clone().or_else(|| j.get("line").and_then(Value::as_str).map(str::trim).filter(|s| !s.is_empty()).map(str::to_string));
    let (tone, lead) = if failed.is_some() {
        ("failed", Some("Owlka could not do this.".to_string()))
    } else if stalled {
        ("stalled", Some("Not picked up yet.".to_string()))
    } else if stage == "waiting_for_you" {
        ("waiting", Some("Waiting for you in Owlka.".to_string()))
    } else if done_all {
        ("done", None)
    } else {
        ("working", None)
    };
    Some(JobCard {
        id,
        title,
        stages,
        line,
        lead,
        tone,
        can_resend: j.get("resend").and_then(Value::as_bool).unwrap_or(false),
        task_id: j.get("task_id").and_then(Value::as_str).filter(|s| !s.is_empty()).map(str::to_string),
    })
}

/// "1 request waiting for you" for the status line, when any card waits on him. None otherwise.
pub fn waiting_words(cards: &[JobCard]) -> Option<String> {
    let n = cards.iter().filter(|c| c.tone == "waiting").count();
    match n {
        0 => None,
        1 => Some("1 request waiting for you".into()),
        n => Some(format!("{n} requests waiting for you")),
    }
}

/// `POST /v1/chat/threads/{thread}/owlka-jobs/{job}/resend`: the hub's own sentence about what happened.
pub fn resend_words(answer: &Value) -> String {
    answer.get("message").and_then(Value::as_str).filter(|s| !s.is_empty()).unwrap_or("Sent to Owlka again.").to_string()
}

/// A tab name he typed: trimmed, at most 60 characters. Empty hands the name back to the hub.
pub fn rename_body(title: &str) -> Value {
    let t: String = title.trim().chars().take(60).collect();
    json!({ "title": t })
}

#[cfg(test)]
mod job_card_tests {
    use super::*;

    fn tz() -> chrono::FixedOffset {
        chrono::FixedOffset::east_opt(0).unwrap()
    }

    // 2024-12-22 13:22:00 UTC
    const T0: f64 = 1_794_748_920.0;

    fn waiting() -> Value {
        json!({"owlka_jobs": [{
            "id": "task-1", "title": "Make speed changes work on the A1", "stage": "waiting_for_you",
            "stage_at": {"sent": T0, "picked_up": T0 + 60.0, "working": T0 + 120.0, "waiting_for_you": T0 + 2580.0},
            "stalled": false, "failed": null, "line": "The fix is built and reviewed. It needs your tap to release build 58 to your phone.",
            "resend": false, "task_id": "task-1"}]})
    }

    // MUTATION: draw every stage the same -> the states assertion fails; drop the clock -> the notes assertion fails.
    #[test]
    fn the_card_shows_five_stages_with_their_times_and_how_long_it_has_waited() {
        let c = &job_cards(Some(&waiting()), T0 + 2580.0 + 360.0, &tz())[0];
        assert_eq!(c.title, "Make speed changes work on the A1");
        let states: Vec<&str> = c.stages.iter().map(|s| s.state).collect();
        assert_eq!(states, vec!["done", "done", "done", "current", "todo"]);
        let labels: Vec<&str> = c.stages.iter().map(|s| s.label).collect();
        assert_eq!(labels, vec!["Sent", "Picked up", "Working", "Waiting for you", "Done"]);
        assert_eq!(c.stages[0].note.as_deref(), Some("13:22"));
        assert_eq!(c.stages[1].note.as_deref(), Some("13:23"));
        assert_eq!(c.stages[3].note.as_deref(), Some("6 min so far"));
        assert_eq!(c.stages[4].note, None);
        assert_eq!(c.tone, "waiting");
        assert_eq!(c.lead.as_deref(), Some("Waiting for you in Owlka."));
        assert!(!c.can_resend, "Send again only when the hub says so");
        assert_eq!(waiting_words(&[c.clone()]).as_deref(), Some("1 request waiting for you"));
    }

    #[test]
    fn a_stalled_request_offers_send_again_and_a_failed_one_says_so() {
        let stalled = json!({"owlka_jobs": [{"id": "t", "title": "x", "stage": "sent", "stage_at": {"sent": T0}, "stalled": true,
            "line": "Sent 30 minutes ago and nobody has picked it up.", "resend": true}]});
        let c = &job_cards(Some(&stalled), T0 + 1800.0, &tz())[0];
        assert!(c.can_resend);
        assert_eq!(c.tone, "stalled");
        assert_eq!(c.stages[0].note.as_deref(), Some("30 min so far"));
        let failed = json!({"owlka_jobs": [{"id": "t", "title": "x", "stage": "working", "stage_at": {}, "failed": "The build broke.", "resend": true}]});
        let f = &job_cards(Some(&failed), T0, &tz())[0];
        assert_eq!(f.stages[2].state, "failed");
        assert_eq!(f.line.as_deref(), Some("The build broke."));
        assert_eq!(f.tone, "failed");
    }

    #[test]
    fn done_ticks_all_five_and_an_older_hub_has_no_cards() {
        let done = json!({"owlka_jobs": [{"id": "t", "title": "x", "stage": "done", "stage_at": {"done": T0}}]});
        let c = &job_cards(Some(&done), T0, &tz())[0];
        assert!(c.stages.iter().all(|s| s.state == "done"));
        assert!(job_cards(Some(&json!({"working": true})), T0, &tz()).is_empty());
        assert!(job_cards(None, T0, &tz()).is_empty());
        assert!(job_cards(Some(&json!({"owlka_jobs": [{"title": "no id"}]})), T0, &tz()).is_empty(), "a card with no id cannot be resent: not drawn");
    }

    #[test]
    fn the_resend_answer_is_the_hubs_sentence_and_a_tab_name_is_trimmed() {
        assert_eq!(resend_words(&json!({"result": "paused", "message": "Owlka is paused (its kill switch is on), so it was not sent."})),
                   "Owlka is paused (its kill switch is on), so it was not sent.");
        assert_eq!(rename_body("  Dragon colours  "), json!({"title": "Dragon colours"}));
        assert_eq!(rename_body(&"x".repeat(80))["title"].as_str().unwrap().len(), 60);
    }

    #[test]
    fn several_files_go_as_one_message_and_one_file_keeps_its_old_shape() {
        assert_eq!(turn_body_files("look", &["a1".into(), "a2".into()]), json!({"message": "look", "files": [{"attachment_id": "a1"}, {"attachment_id": "a2"}]}));
        assert_eq!(turn_body("look", Some("a1")), json!({"message": "look", "file": {"attachment_id": "a1"}}));
        assert_eq!(too_many_files(11), "That is 11 files. Attach at most 10 to one message.");
    }

    #[test]
    fn the_walk_keeps_the_newest_pages_activity() {
        let mut w = Walk::new(None);
        w.feed(&json!({"status": "idle", "transcript": [], "next_from": null, "activity": waiting()})).unwrap();
        assert!(w.activity.unwrap().get("owlka_jobs").is_some());
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// MUTATION: drop the `progress` exclusion in `reply_from_turns`, or the job_id read in `Walk::feed`.
    #[test]
    fn interim_progress_is_not_the_reply_and_new_fields_are_optional() {
        let progress = Turn { role: "assistant".into(), text: "Looking at the bed".into(), kind: Some("progress".into()), ..Default::default() };
        assert_eq!(reply_from_turns(&[progress.clone()]), None);
        let done = Turn { role: "assistant".into(), text: "Done".into(), ..Default::default() };
        assert_eq!(reply_from_turns(&[progress, done]), Some(Reply::Answer("Done".into())));
        assert_eq!(job_live_text(&serde_json::json!({"state": "running"})), None);
        assert_eq!(job_live_text(&serde_json::json!({"live_text": " Hi "})), Some("Hi".into()));
        let mut w = Walk::new(None);
        w.feed(&serde_json::json!({"status": "running", "job_id": "j7", "transcript": []})).unwrap();
        assert_eq!(w.job_id.as_deref(), Some("j7"));
        let mut old = Walk::new(None);
        old.feed(&serde_json::json!({"status": "idle", "transcript": []})).unwrap();
        assert_eq!(old.job_id, None);
    }

    /// A page shaped exactly as `Thread.page()` sends it (hub `chat/thread.py`) and as `ChatConversationTests` decodes it.
    fn real_page() -> Value {
        json!({
            "thread_id": "abc", "status": "running", "turns": 3, "measurements": 1, "transcript_total": 3, "measured_total": 1,
            "from": 0, "measured_from": 0, "next_from": null, "next_measured_from": null,
            "transcript": [
                {"role": "customer", "at": 1.0, "text": "look at this", "payload": {"attached_file": {"name": "benchy.gcode", "path": "/x"}}},
                {"role": "tool", "at": 2.0, "text": "read it\nsecond line", "tool": "read_text_file",
                 "payload": {"ok": false, "message": "no", "data": {"text": "stepper_1: 0.1\n"}, "weird": [1, 2, {"a": null}]}},
                {"role": "assistant", "at": 3.0, "text": "I could not", "payload": {"kind": "refusal", "fix": "Sign in.", "findings": []}}
            ],
            "measured": [{"ref": "o1", "what": "speed", "value": 1.5}]
        })
    }

    #[test]
    fn a_real_hub_page_decodes_and_builds_the_conversation() {
        let mut w = Walk::new(None);
        assert_eq!(w.feed(&real_page()).unwrap(), Step::Done);
        assert_eq!(w.status, "running");
        assert_eq!(w.turns.len(), 3);
        assert_eq!(w.turns[0].attached_name.as_deref(), Some("benchy.gcode"));
        assert_eq!(w.turns[1].ok, Some(false));
        assert_eq!(w.turns[2].kind.as_deref(), Some("refusal"));
        let items = decorate(items_from_turns(&w.turns, "abc"), &Decided::new());
        assert_eq!(items.iter().map(|i| i.kind).collect::<Vec<_>>(), ["customer", "work", "assistant"]);
        assert_eq!(items[0].attached.as_deref(), Some("benchy.gcode"));
        assert_eq!(items[1].text, "Used tools: read text file (1 step, 1 refused)");
        assert_eq!(items[1].steps[0].line, "read text file (refused): read it");
        assert_eq!((items[2].text.as_str(), items[2].tone), ("I could not Sign in.", Some("problem")));
    }

    #[test]
    fn the_thread_list_is_newest_first_and_a_bad_row_is_skipped() {
        let raw = json!({"threads": [
            {"thread_id": "old", "title": "Old one", "status": "idle", "turns": 2, "updated": 100.0},
            {"thread_id": "new", "title": "", "status": "running", "turns": 0, "updated": 900.0},
            {"title": "no id"},
            {"thread_id": "mid", "title": "  Spaghetti?  ", "updated": 500.0}
        ]});
        let tabs = tabs_from_hub(&raw, Some("mid"));
        assert_eq!(tabs.iter().map(|t| t.thread_id.as_str()).collect::<Vec<_>>(), ["new", "mid", "old"]);
        assert_eq!(tabs[0].label, "New conversation", "no title yet is a plain name");
        assert_eq!(tabs[1].label, "Spaghetti?");
        assert!(tabs[1].selected && !tabs[0].selected);
    }

    /// MUTATION: read only `attached_file` -> a message sent with two files reads back naming one.
    #[test]
    fn a_message_with_several_files_names_every_one_when_read_back() {
        let t = turn_from(&json!({"role": "customer", "text": "these two", "payload": {
            "attached_file": {"name": "nozzle.png"},
            "attached_files": [{"name": "nozzle.png"}, {"name": "notes.txt"}]}}));
        assert_eq!(t.attached_name.as_deref(), Some("nozzle.png, notes.txt"));
        let one = turn_from(&json!({"role": "customer", "text": "one", "payload": {"attached_file": {"name": "a.png"}}}));
        assert_eq!(one.attached_name.as_deref(), Some("a.png"));
    }

    /// MUTATION: `strip` adds no tab for the new conversation -> "+" (or closing the last one) leaves no tab open.
    #[test]
    fn the_strip_always_has_one_open_tab() {
        let hub = vec![("a".to_string(), "Dragon".to_string()), ("b".to_string(), "Garage".to_string())];
        let open_b = strip(&hub, Some("b"));
        assert_eq!(open_b.iter().map(|t| (t.thread_id.as_str(), t.selected)).collect::<Vec<_>>(), [("a", false), ("b", true)]);
        let new = strip(&hub, None);
        assert_eq!(new.len(), 3, "the new conversation has its own tab");
        assert_eq!((new[0].thread_id.as_str(), new[0].label.as_str(), new[0].selected), ("", NEW_CONVERSATION, true));
        let none = strip(&[], None);
        assert_eq!(none.len(), 1, "with no conversations at all, one tab is still open");
        let made = strip(&hub, Some("c"));
        assert_eq!((made[0].thread_id.as_str(), made[0].selected), ("c", true), "a conversation the list has not caught up with keeps its tab");
    }

    /// MUTATION: `Walk::feed` stops at the first page, or drops `transcript`'s extend -> turns are lost.
    #[test]
    fn paging_joins_every_page_in_order_and_asks_for_each_one_paged() {
        let mut w = Walk::new(None);
        assert_eq!(w.query(), "paged=1&from=0&measured_from=0");
        let p1 = json!({"status": "idle", "transcript_total": 5, "transcript": [{"role": "customer", "text": "a"}, {"role": "assistant", "text": "b"}], "next_from": 2, "next_measured_from": 0});
        let p2 = json!({"transcript_total": 5, "transcript": [{"role": "customer", "text": "c"}, {"role": "assistant", "text": "d"}], "next_from": 4, "next_measured_from": 0});
        let p3 = json!({"transcript_total": 5, "transcript": [{"role": "customer", "text": "e"}], "next_from": null, "next_measured_from": 0});
        assert_eq!(w.feed(&p1).unwrap(), Step::Next);
        assert_eq!(w.query(), "paged=1&from=2&measured_from=0");
        assert_eq!(w.feed(&p2).unwrap(), Step::Next);
        assert_eq!(w.query(), "paged=1&from=4&measured_from=0");
        assert_eq!(w.feed(&p3).unwrap(), Step::Done);
        assert_eq!(w.turns.iter().map(|t| t.text.as_str()).collect::<Vec<_>>(), ["a", "b", "c", "d", "e"]);
    }

    #[test]
    fn a_walk_that_does_not_advance_is_an_error_not_a_loop() {
        let mut w = Walk::new(None);
        let stuck = json!({"transcript": [], "next_from": 0});
        assert!(w.feed(&stuck).is_err());
    }

    #[test]
    fn resuming_asks_only_after_what_is_held_and_a_shorter_thread_is_read_again() {
        let held = vec![Turn { role: "customer".into(), text: "a".into(), ..Default::default() }, Turn { role: "assistant".into(), text: "b".into(), ..Default::default() }];
        let mut w = Walk::new(Some(held.clone()));
        assert_eq!(w.query(), "paged=1&from=2&measured_from=0");
        // The hub says it has only 1 turn: not the thread that was held.
        let short = json!({"transcript_total": 1, "transcript": [], "next_from": null});
        assert_eq!(w.feed(&short).unwrap(), Step::Next);
        assert_eq!(w.query(), "paged=1&from=0&measured_from=0");
        let whole = json!({"transcript_total": 1, "transcript": [{"role": "customer", "text": "z"}], "next_from": null});
        assert_eq!(w.feed(&whole).unwrap(), Step::Done);
        assert_eq!(w.turns.len(), 1);
        assert_eq!(w.turns[0].text, "z");
    }

    #[test]
    fn an_unreadable_turn_keeps_its_place_so_the_next_read_starts_where_the_hub_counts() {
        let mut w = Walk::new(None);
        let page = json!({"transcript": [{"role": "customer", "text": "a"}, {"nonsense": true}, {"role": "assistant", "text": "b"}], "next_from": null});
        w.feed(&page).unwrap();
        assert_eq!(w.turns.len(), 3, "the hub counts three turns");
        let items = items_from_turns(&w.turns, "t");
        assert_eq!(items.len(), 2);
    }

    #[test]
    fn a_question_lists_its_options_and_tool_runs_collapse_to_one_line() {
        let turns = vec![
            turn_from(&json!({"role": "customer", "text": "which?"})),
            turn_from(&json!({"role": "tool", "tool": "list_files", "text": "found 3"})),
            turn_from(&json!({"role": "tool", "tool": "list_files", "text": "found 4"})),
            turn_from(&json!({"role": "tool", "tool": "read_file", "text": "ok", "payload": {"ok": true}})),
            turn_from(&json!({"role": "assistant", "text": "Which one?", "payload": {"kind": "question", "options": ["A", "", "B"]}})),
        ];
        let items = items_from_turns(&turns, "t");
        assert_eq!(items.len(), 3);
        assert_eq!(items[1].0.text, "Used tools: list files, read file (3 steps)");
        assert_eq!(items[2].0.text, "Which one?\n\u{2022} A\n\u{2022} B");
        assert_eq!(items[2].0.tone, Some("question"));
    }

    // ------------------------------------------------------------------ devd (slice 1c)

    fn devd_q(options: Value) -> Turn {
        turn_from(&json!({"role": "assistant", "text": "Release build 250?", "payload": {"kind": "question", "source": "devd", "job_id": "1022-a",
            "options": options, "image": {"attachment_id": "AbC", "name": "q.jpg", "kind": "image"}}}))
    }

    /// MUTATION: drop `source`/`job_id`/`image` from `turn_from`.
    #[test]
    fn a_devd_turn_carries_source_job_options_and_image_and_other_questions_look_as_before() {
        let items = items_for_screen(&[devd_q(json!(["Release", "Not yet"]))], "t9", "needs_answer");
        let it = &items[0].0;
        assert_eq!((it.source.as_deref(), it.job_id.as_deref()), (Some("devd"), Some("1022-a")));
        assert_eq!(it.options, ["Release", "Not yet"]);
        assert_eq!(it.text, "Release build 250?", "no bullets: the options are buttons");
        assert_eq!(it.image, Some(ItemImage { thread_id: "t9".into(), attachment_id: "AbC".into(), name: "q.jpg".into() }));
        // a question from anyone else keeps its bullets and gets no buttons, even while needs_answer
        let other = turn_from(&json!({"role": "assistant", "text": "Which?", "payload": {"kind": "question", "options": ["A", "B"]}}));
        let items = items_for_screen(&[other], "t9", "needs_answer");
        assert_eq!(items[0].0.text, "Which?\n\u{2022} A\n\u{2022} B");
        assert!(items[0].0.options.is_empty() && !items[0].0.answerable && items[0].0.source.is_none());
    }

    /// MUTATION: drop the `status != "needs_answer"` test, or the "customer has spoken since" test, in `live_devd_question`.
    #[test]
    fn only_the_latest_devd_question_is_live_and_only_while_the_thread_needs_an_answer() {
        let q = devd_q(json!(["Release", "Not yet"]));
        let tapped = turn_from(&json!({"role": "customer", "text": "Release"}));
        let progress = turn_from(&json!({"role": "assistant", "text": "working", "payload": {"kind": "progress", "source": "devd"}}));
        assert_eq!(live_devd_question(&[q.clone()], "needs_answer"), Some(0));
        assert_eq!(live_devd_question(&[q.clone()], "idle"), None, "not waiting for an answer");
        assert_eq!(live_devd_question(&[q.clone()], "running"), None);
        assert_eq!(live_devd_question(&[q.clone(), tapped.clone()], "needs_answer"), None, "already answered");
        assert_eq!(live_devd_question(&[q.clone(), progress.clone()], "needs_answer"), Some(0), "a progress line does not retire it");
        assert_eq!(live_devd_question(&[q.clone(), tapped, progress, q.clone()], "needs_answer"), Some(3), "only the newest question");
        let live: Vec<_> = items_for_screen(&[q.clone(), q], "t", "needs_answer").iter().map(|(i, _)| i.answerable).collect();
        assert_eq!(live, [false, true]);
    }

    /// MUTATION: skip the offset check in `ImageWalk::feed`, or let an empty not-done piece through.
    #[test]
    fn a_picture_is_joined_in_order_and_a_broken_sequence_is_refused() {
        use base64::Engine;
        let b = |x: &[u8]| base64::engine::general_purpose::STANDARD.encode(x);
        let mut w = ImageWalk::default();
        assert_eq!(w.query(), "offset=0&length=393216");
        assert_eq!(w.feed(&json!({"kind": "image", "offset": 0, "data_b64": b(&[1, 2]), "done": false})), Ok(false));
        assert_eq!(w.query(), "offset=2&length=393216");
        assert!(w.feed(&json!({"kind": "image", "offset": 0, "data_b64": b(&[9]), "done": false})).is_err(), "out of order");
        assert!(w.feed(&json!({"kind": "image", "offset": 2, "data_b64": "", "done": false})).is_err(), "empty and not done would loop");
        assert!(w.feed(&json!({"kind": "video", "offset": 2, "data_b64": b(&[1]), "done": true})).is_err());
        assert_eq!(w.feed(&json!({"kind": "image", "offset": 2, "data_b64": b(&[3]), "done": true})), Ok(true));
        assert_eq!(w.bytes, [1, 2, 3]);
        assert!(w.data_url().starts_with("data:image/jpeg;base64,"));
    }

    /// MUTATION: make `is_video_name` return false.
    #[test]
    fn a_video_is_judged_by_the_video_limit_and_the_hubs_own_max_bytes() {
        assert!(check_declared_named(50 << 20, "a.MP4").is_ok());
        assert!(check_declared_named(50 << 20, "a.3mf").is_err());
        assert!(check_declared_named(VIDEO_MAX_BYTES + 1, "a.mov").is_err());
        assert!(check_declared_named(0, "a.mov").is_err());
        assert!(over_hub_limit(10, &json!({"max_bytes": 5})).is_some());
        assert!(over_hub_limit(5, &json!({"max_bytes": 5})).is_none());
        assert!(over_hub_limit(10, &json!({})).is_none());
    }

    // ------------------------------------------------------------------ proposals

    fn proposals_turn() -> Value {
        json!({"role": "assistant", "text": "I can start that, but it needs your yes.", "tool": "",
               "payload": {"kind": "answer", "proposals": [
                   {"kind": "start", "printer_id": "snapmaker-u1", "action": "start", "args": {"file": "benchy.gcode"}, "state": "idle",
                    "title": "Start printing benchy.gcode", "what_happens": "Open the start screen.", "why_risky": "A print cannot be recalled."},
                   {"action": "temp"},
                   {"printer_id": "sv08-max", "action": "gcode", "args": {"tool_id": "T0", "line": "M104 S215"}, "state": "printing",
                    "title": "Send a raw G-code line", "what_happens": "It runs the line.", "why_risky": "Raw G-code can move the head."},
                   {"kind": "prepare", "printer_id": "snapmaker-u1", "action": "prepare", "args": {}, "state": "idle", "library_id": "lib-9",
                    "title": "Benchy needs preparing first", "what_happens": "Open it in Make.", "why_risky": "Nothing is prepared."}
               ]}})
    }

    #[test]
    fn proposals_decode_leniently_and_one_bad_entry_does_not_take_the_others() {
        let t = turn_from(&proposals_turn());
        assert_eq!(t.proposals.len(), 3);
        assert_eq!(t.proposals.iter().map(|p| p.kind).collect::<Vec<_>>(), [Kind::Start, Kind::Command, Kind::Prepare], "no kind = a command");
        assert_eq!(t.proposals[2].library_id.as_deref(), Some("lib-9"));
    }

    #[test]
    fn a_proposal_is_a_card_under_the_message_that_raised_it_and_says_where_it_is_done() {
        let turns = vec![turn_from(&json!({"role": "customer", "text": "print it"})), turn_from(&proposals_turn())];
        let items = decorate(items_from_turns(&turns, "c1"), &Decided::new());
        assert_eq!(items.len(), 5);
        assert_eq!(items[2].id, "c1|p1.0");
        let start = items[2].proposal.as_ref().unwrap();
        assert!(start.actionable);
        assert_eq!(start.button.as_deref(), Some("Start print"), "a start opens the desktop's own start screen");
        assert_eq!(start.file.as_deref(), Some("benchy.gcode"));
        assert!(start.note.contains("you confirm it on the start screen first"));
        let cmd = items[3].proposal.as_ref().unwrap();
        assert_eq!(cmd.button.as_deref(), Some("Do it"), "a command is sent from its card, as on the phone");
        assert_eq!(cmd.note, "Nothing is sent until you press Do it, and then only if the printer is still as the assistant saw it.");
        assert!(!cmd.note.contains("cannot be undone"), "a pause is undone by a resume");
        // THE USER'S RULING: the Mac never sends him to the phone for something it can do itself.
        for i in &items {
            if let Some(p) = &i.proposal {
                assert!(!p.note.to_lowercase().contains("phone"), "{}", p.note);
            }
        }
        let prep = items[4].proposal.as_ref().unwrap();
        assert_eq!(prep.button.as_deref(), Some("Open Models"));
    }

    #[test]
    fn a_proposal_from_before_the_customer_spoke_again_is_history_and_cannot_be_answered() {
        let turns = vec![turn_from(&proposals_turn()), turn_from(&json!({"role": "customer", "text": "never mind"}))];
        let items = decorate(items_from_turns(&turns, "c1"), &Decided::new());
        let p = items.iter().find_map(|i| i.proposal.as_ref()).unwrap();
        assert!(!p.actionable);
        assert_eq!(p.status_words.as_deref(), Some(EARLIER_WORDS));
    }

    #[test]
    fn a_decided_proposal_stays_decided() {
        let turns = vec![turn_from(&proposals_turn())];
        let mut d = Decided::new();
        d.insert("c1|p0.0".into(), "declined".into());
        let items = decorate(items_from_turns(&turns, "c1"), &d);
        let p = items[1].proposal.as_ref().unwrap();
        assert_eq!((p.status.as_str(), p.actionable), ("declined", false));
        assert_eq!(p.status_words.as_deref(), Some("Cancelled. Nothing was sent."));
    }

    /// Accepting only ever says which screen to show. A start stays offered: the start screen decides what came of it.
    #[test]
    fn accepting_a_proposal_only_names_a_screen() {
        let start = proposal_answer(Kind::Start, true);
        assert_eq!((start.go_to, start.status), (Some("start"), "offered"));
        assert!(start.words.contains("Nothing has been sent"));
        let cmd = proposal_answer(Kind::Command, true);
        assert_eq!((cmd.go_to, cmd.status), (None, "offered"), "a command's Do it is chat_command_in, never this");
        let prep = proposal_answer(Kind::Prepare, true);
        assert_eq!((prep.go_to, prep.status), (Some("models"), "opened"));
        assert_eq!(proposal_answer(Kind::Start, false).status, "declined");
    }

    /// The phone's `ChatProposalGuard.refusal`, case for case (`ChatProposalTests`): a start spelled as a command, an action
    /// that ends or moves a print, and a line in any string argument that would.
    #[test]
    fn the_command_guard_refuses_what_the_phone_refuses() {
        use guard::*;
        for (action, args, want) in [
            ("start", json!({}), Some(RAW_START_WORDS)),
            (" Print ", json!({}), Some(RAW_START_WORDS)),
            ("gcode", json!({"line": "SDCARD_PRINT_FILE_WITH_PARAMETERS FILENAME=a.gcode"}), Some(RAW_START_WORDS)),
            ("gcode", json!({"line": "m24"}), Some(RAW_START_WORDS)),
            ("gcode", json!({"line": "HTTP_PRINT_START FILE=a"}), Some(RAW_START_WORDS)),
            // Phone parity (B13): stop / move / end words are the hub's card to confirm, not a Mac-side refusal.
            ("stop", json!({}), None),
            ("cancel", json!({}), None),
            ("jog", json!({}), None),
            ("home", json!({}), None),
            ("gcode", json!({"line": "G28\u{a0}FIRMWARE_RESTART"}), None),
            ("gcode", json!({"line": "M112"}), None),
            ("pause", json!({}), None),
            ("speed", json!({"percent": 110}), None),
            ("gcode", json!({"line": "M117 hello"}), None),
        ] {
            assert_eq!(refusal(action, &args), want, "{action} {args}");
        }
    }

    #[test]
    fn a_command_runs_words_are_shown_and_a_recheck_shows_the_hubs_card() {
        let t = turn_from(&json!({"role": "assistant", "text": "x", "payload": {"proposals": [
            {"printer_id": "u1", "action": "pause", "state": "printing", "title": "Pause", "what_happens": "Pause the print."}]}}));
        let items = items_from_turns(&[t], "c");
        let id = items[1].0.id.clone();
        let card = crate::controls::Card { title: "Pause u1".into(), what_happens: "Pause the print on u1.".into(), why_risky: "r".into() };
        let mut runs = Runs::new();
        runs.insert(id.clone(), CommandRun::Recheck { body: json!({}), token: "t".into(), card: card.clone() });
        let p = decorate_with(items.clone(), &Decided::new(), &runs)[1].proposal.clone().unwrap();
        assert_eq!((p.status.as_str(), p.actionable, p.title.as_str(), p.what_happens.as_str()), ("recheck", true, "Pause u1", "Pause the print on u1."));
        assert_eq!(p.status_words.as_deref(), Some(RECHECK_WORDS));
        for (run, status) in [(CommandRun::Sent("Paused.".into()), "sent"), (CommandRun::Refused("No. Nothing was sent.".into()), "refused"), (CommandRun::Working, "working")] {
            runs.insert(id.clone(), run);
            let p = decorate_with(items.clone(), &Decided::new(), &runs)[1].proposal.clone().unwrap();
            assert_eq!(p.status, status);
            assert!(!p.actionable, "{status} cannot be answered again");
        }
        assert_eq!(not_sent("The printer is busy."), "The printer is busy. Nothing was sent.");
        assert_eq!(not_sent("Gone. Nothing was sent."), "Gone. Nothing was sent.");
    }

    /// C22: only a request that never connected keeps the card alive; anything that may have arrived stays final.
    #[test]
    fn only_a_request_that_never_connected_may_be_tried_again() {
        assert!(request_never_arrived(crate::hub::COULD_NOT_REACH));
        assert!(request_never_arrived(&crate::hub::HubError::NotRunning.to_string()));
        assert!(!request_never_arrived(crate::hub::NO_ANSWER_IN_TIME), "a timeout may have been received");
        assert!(!request_never_arrived(crate::hub::HUB_HIT_A_SNAG));
        assert_eq!(try_again_words("Cannot reach the hub right now."), "Cannot reach the hub right now. Nothing was sent. Press Do it to try again.");
    }

    /// The phone's `ChatProposalGuard.startFile`: one `file` and nothing else, or the start has no button.
    #[test]
    fn a_start_that_does_not_name_exactly_one_file_gets_no_button_and_says_why() {
        assert_eq!(start_file(Some(&json!({"file": " a.gcode "}))).as_deref(), Some("a.gcode"));
        for bad in [json!({}), json!({"file": ""}), json!({"file": "a.gcode", "mapping": [0]}), json!({"line": "M24"}), json!({"file": 3})] {
            assert_eq!(start_file(Some(&bad)), None, "{bad}");
        }
        let t = turn_from(&json!({"role": "assistant", "text": "x", "payload": {"proposals": [
            {"kind": "start", "printer_id": "u1", "action": "start", "args": {"file": "a.gcode", "line": "M24"}, "state": "idle"},
            {"kind": "start", "printer_id": "u1", "action": "start", "args": {"file": "a.gcode"}}]}}));
        let items = decorate(items_from_turns(&[t], "c"), &Decided::new());
        for i in items.iter().filter_map(|i| i.proposal.as_ref()) {
            assert_eq!(i.button, None);
            assert_eq!(i.status_words.as_deref(), Some(START_NO_FILE_WORDS));
        }
    }

    #[test]
    fn a_started_or_stale_start_says_so_and_cannot_be_answered_again() {
        let turns = vec![turn_from(&proposals_turn())];
        for (st, words) in [("started", STARTED_WORDS), ("stale", STALE_WORDS)] {
            let mut d = Decided::new();
            d.insert("c1|p0.0".into(), st.into());
            let items = decorate(items_from_turns(&turns, "c1"), &d);
            let p = items[1].proposal.as_ref().unwrap();
            assert!(!p.actionable);
            assert_eq!(p.status_words.as_deref(), Some(words));
        }
    }

    // ------------------------------------------------------------------ sending

    #[test]
    fn a_file_over_the_limit_or_empty_is_refused_with_a_sentence_before_anything_is_sent() {
        assert!(check_declared(MAX_BYTES).is_ok());
        let e = check_declared(MAX_BYTES + 1).unwrap_err();
        assert_eq!(e, "That is 8.0 MB. The most the assistant can take from this computer is 8 MB, so a smaller photo or file is needed.");
        assert!(check_declared(0).unwrap_err().contains("empty"));
        assert!(check_declared(9 * 1024 * 1024).unwrap_err().contains("9.0 MB"));
    }

    #[test]
    fn the_decoded_length_is_known_without_decoding() {
        use base64::Engine;
        for n in [0usize, 1, 2, 3, 4, 5, 100, 1000, 1001, 1002] {
            let bytes = vec![7u8; n];
            let b64 = base64::engine::general_purpose::STANDARD.encode(&bytes);
            assert_eq!(decoded_len(&b64), n, "{n}");
        }
    }

    #[test]
    fn the_hub_cannot_ask_for_pieces_bigger_than_a_relay_frame() {
        assert_eq!(chunk_step(None), CHUNK_BYTES);
        assert_eq!(chunk_step(Some(10 * 1024 * 1024)), CHUNK_BYTES);
        assert_eq!(chunk_step(Some(1000)), 1000);
        assert_eq!(chunk_step(Some(0)), 1);
    }

    #[test]
    fn request_bodies_are_the_phones_exactly() {
        assert_eq!(begin_body("a.png", 12), json!({"name": "a.png", "size_bytes": 12}));
        assert_eq!(chunk_body(2, b"hi"), json!({"index": 2, "data_b64": "aGk="}));
        assert_eq!(turn_body("hello", None), json!({"message": "hello"}));
        assert_eq!(turn_body("hello", Some("a1")), json!({"message": "hello", "file": {"attachment_id": "a1"}}));
        assert_eq!(turn_body_for_file("what is this", "/PP/benchy.3mf"), json!({"message": "what is this", "file": {"path": "/PP/benchy.3mf"}}));
    }

    #[test]
    fn an_ask_about_subject_is_stated_or_refused_and_leads_the_message_the_phone_way() {
        let p: AskSubject = serde_json::from_value(json!({"kind": "printer", "name": "  SV08 Max "})).unwrap();
        let p = p.checked().expect("a named printer");
        assert_eq!(p.chip(), SubjectChip { line: "About SV08 Max".into(), is_file: false });
        assert_eq!(p.message("why is it slow?"), "Asking about SV08 Max: why is it slow?");
        assert_eq!(p.hub_path(), None);
        assert!(AskSubject::Printer { name: "  ".into() }.checked().is_none(), "no name, nothing honest to say");
        let f: AskSubject = serde_json::from_value(json!({"kind": "file", "path": "/PP/Boat.3mf", "name": ""})).unwrap();
        let f = f.checked().unwrap();
        assert_eq!(f.chip(), SubjectChip { line: "Boat.3mf".into(), is_file: true }, "the name falls back to the path's last part");
        assert_eq!(f.message("will it fit?"), "will it fit?", "a file is the attachment, not a prefix");
        assert_eq!(f.hub_path(), Some("/PP/Boat.3mf"));
        assert!(AskSubject::File { path: "".into(), name: "x".into() }.checked().is_none());
    }

    #[test]
    fn a_finished_job_is_an_answer_a_question_or_a_refusal_and_anything_else_is_still_running() {
        assert_eq!(job_poll(&json!({"job_id": "j", "state": "running", "steps": []})), JobPoll::Running);
        assert_eq!(job_poll(&json!({"state": "queued"})), JobPoll::Running);
        assert_eq!(job_poll(&json!({"state": "done", "result": {"kind": "answer", "text": "One corner has lifted."}})), JobPoll::Finished(Reply::Answer("One corner has lifted.".into())));
        assert_eq!(job_poll(&json!({"state": "needs_answer", "result": {"kind": "question", "question": "Which printer?"}})), JobPoll::Finished(Reply::Question("Which printer?".into())));
        assert_eq!(
            job_poll(&json!({"state": "failed", "result": {"kind": "refusal", "text": "No AI is set up.", "fix": "Sign in to Claude."}})),
            JobPoll::Finished(Reply::Refused("No AI is set up. Sign in to Claude.".into()))
        );
        assert_eq!(job_poll(&json!({"state": "failed"})), JobPoll::Finished(Reply::Refused("The assistant could not answer that.".into())));
    }

    #[test]
    fn a_forgotten_job_is_read_from_the_conversation() {
        let turns = vec![turn_from(&json!({"role": "customer", "text": "q"})), turn_from(&json!({"role": "assistant", "text": "a"}))];
        assert_eq!(reply_from_turns(&turns), Some(Reply::Answer("a".into())));
        assert_eq!(reply_from_turns(&turns[..1]), None, "the last turn is the customer's: not ended");
    }

    #[test]
    fn the_not_sent_sentence_says_why_and_that_the_message_is_still_there() {
        assert_eq!(not_sent_words("No AI is set up on this hub. Sign in to Claude."), "Not sent. No AI is set up on this hub. Sign in to Claude. Your message is still here.");
        assert_eq!(not_sent_words("  "), "Not sent. Something went wrong. Your message is still here.");
    }

    #[test]
    fn only_the_hubs_own_conversation_sentence_means_the_conversation_is_gone() {
        use crate::hub::{refusal, HubError};
        let gone = refusal(404, br#"{"reason": "That conversation is not on this hub any more.", "fix": "Start a new one."}"#);
        assert!(conversation_gone(&gone));
        let route_missing = refusal(404, b"404: Not Found");
        assert!(!conversation_gone(&route_missing), "an old hub with no chat routes is not a gone conversation");
        let other = refusal(404, br#"{"reason": "That answer is no longer on this hub.", "fix": ""}"#);
        assert!(!conversation_gone(&other));
        assert!(!conversation_gone(&HubError::NotPaired));
    }

    // ---- cards go to Owlka ---------------------------------------------------------------

    /// MUTATION: restore an `approval` branch in `proposal_from` -> the retired kind would come back as a proposal.
    #[test]
    fn an_old_approval_proposal_is_silently_dropped() {
        let old = json!({"kind": "approval", "card_id": "abc123def456-0000beef", "title": "Copy a model", "step": "scp x y"});
        assert!(proposal_from(&old).is_none());
        let t = turn_from(&json!({"role": "assistant", "text": "x", "payload": {"proposals": [
            old, {"printer_id": "u1", "action": "pause", "title": "Pause"}]}}));
        assert_eq!(t.proposals.len(), 1);
        assert_eq!(t.proposals[0].kind, Kind::Command);
    }

    fn owlka_note(event: &str, retry: &str) -> Value {
        json!({"role": "assistant", "text": "Approved, but it did not run.", "payload": {"kind": "owlka", "event": event, "retry_text": retry}})
    }

    /// MUTATION: drop the `no customer turn after` check in `items_from_turns` -> Retry stays on an answered note.
    #[test]
    fn retry_is_only_on_the_newest_approved_not_run_note_with_no_customer_turn_after() {
        let say = |s: &str| turn_from(&json!({"role": "customer", "text": s}));
        let old = turn_from(&owlka_note("approved_not_run", "do A"));
        let new = turn_from(&owlka_note("approved_not_run", "do B"));
        let items = items_from_turns(&[old.clone(), new.clone()], "t");
        assert_eq!(items.iter().map(|(i, _)| i.retry_text.clone()).collect::<Vec<_>>(), vec![None, Some("do B".to_string())]);
        assert_eq!(items[1].0.tone, Some("answer"));
        assert_eq!(items[1].0.text, "Approved, but it did not run.");
        // A later customer message hides it.
        assert!(items_from_turns(&[new.clone(), say("ok")], "t").iter().all(|(i, _)| i.retry_text.is_none()));
        // Another event, or an empty retry_text, has none.
        assert!(items_from_turns(&[turn_from(&owlka_note("declined", "do C"))], "t")[0].0.retry_text.is_none());
        assert!(items_from_turns(&[turn_from(&owlka_note("approved_not_run", "  "))], "t")[0].0.retry_text.is_none());
    }

    #[test]
    fn a_printer_proposal_stays_a_command() {
        let p = proposal_from(&json!({"printer_id": "u1", "action": "pause", "state": "printing", "title": "Pause"})).unwrap();
        let v = decorate_with(vec![(Item::plain("t|p1.0".into(), "proposal", String::new()), Some(p))],
                              &Decided::default(), &Runs::default()).remove(0).proposal.unwrap();
        assert_eq!(v.kind, Kind::Command);
    }

    // ------------------------------------------------------------------------------------------ files both ways

    /// MUTATION: make `shown_from` read only `images` (or only `files`), or drop `item.shown` in `items_from_turns` -> red.
    #[test]
    fn a_shown_picture_and_a_shown_pdf_reach_the_line_as_a_picture_and_a_chip() {
        let turn = turn_from(&json!({"role": "assistant", "text": "The plate, sliced", "payload": {"kind": "shown_file",
            "images": [{"attachment_id": "a1", "name": "plate.png", "kind": "image", "size_bytes": 2048}],
            "files": [{"attachment_id": "a2", "name": "report.pdf", "kind": "pdf", "size_bytes": 1_500_000}, {"name": "no-id.txt"}]}}));
        assert_eq!(turn.shown.len(), 2, "an entry with no attachment id is skipped");
        let items = items_from_turns(&[turn], "th");
        let it = &items[0].0;
        assert_eq!(it.text, "The plate, sliced");
        assert_eq!(it.shown[0], ItemFile { thread_id: "th".into(), attachment_id: "a1".into(), name: "plate.png".into(), picture: true, kind_words: "PNG · 2 KB".into() });
        assert_eq!(it.shown[1].name, "report.pdf");
        assert!(!it.shown[1].picture);
        assert_eq!(it.shown[1].kind_words, "PDF · 1.4 MB");
        // an older line with no shown files has none, and the devd screenshot field is untouched
        assert!(items_from_turns(&[turn_from(&json!({"role": "assistant", "text": "hi", "payload": {}}))], "th")[0].0.shown.is_empty());
    }

    /// MUTATION: let `safe_file_name` keep path parts or leading dots, or `opening_would_run` miss `.command`/`.app` -> red.
    #[test]
    fn a_shown_file_is_kept_under_a_safe_name_and_a_script_is_never_opened() {
        assert_eq!(safe_file_name("../../etc/passwd"), "passwd");
        assert_eq!(safe_file_name("..\\x\\.hidden"), "hidden");
        assert_eq!(safe_file_name(".."), "file");
        assert_eq!(safe_file_name("plate 1.png"), "plate 1.png");
        let p = shown_local_path(std::path::Path::new("/c"), "t/../1", "a:b", "../r.pdf");
        assert_eq!(p, std::path::PathBuf::from("/c/chat-files/t1/ab/r.pdf"));
        for runs in ["fix.command", "Tool.app", "x.sh", "setup.pkg", "a.webloc", "noext"] {
            assert!(opening_would_run(runs), "{runs}");
        }
        for opens in ["plate.png", "report.PDF", "model.stl", "notes.txt", "x.3mf"] {
            assert!(!opening_would_run(opens), "{opens}");
        }
    }

    /// MUTATION: drop the offset check or the size cap in `FileWalk::feed` -> red.
    #[test]
    fn a_shown_file_is_joined_in_order_and_a_runaway_hub_is_refused() {
        use base64::Engine;
        let b = |x: &[u8]| base64::engine::general_purpose::STANDARD.encode(x);
        let mut w = FileWalk::default();
        assert_eq!(w.query(), format!("offset=0&length={IMAGE_PIECE}"));
        assert_eq!(w.feed(&json!({"kind": "pdf", "offset": 0, "data_b64": b(b"%PD"), "done": false})).unwrap(), (b"%PD".to_vec(), false));
        assert!(w.feed(&json!({"offset": 0, "data_b64": b(b"F"), "done": true})).is_err(), "a repeated piece is out of order");
        assert_eq!(w.feed(&json!({"offset": 3, "data_b64": b(b"F"), "done": true})).unwrap(), (b"F".to_vec(), true));
        let mut big = FileWalk::default();
        assert!(big.feed(&json!({"offset": 0, "size_bytes": SHOWN_FETCH_MAX_BYTES + 1, "data_b64": b(b"x"), "done": false})).is_err());
    }

    /// MUTATION: put the 8 MB `MAX_BYTES` back as the limit for a picked or dropped file, or refuse by kind -> red.
    #[test]
    fn any_file_up_to_4_gb_is_staged_by_path_and_folders_and_empty_files_are_refused_in_words() {
        assert!(check_path_size("film.mov", 2 * 1024 * 1024 * 1024).is_ok(), "2 GB is taken");
        assert!(check_path_size("film.mov", MAX_PATH_BYTES).is_ok());
        assert!(check_path_size("film.mov", MAX_PATH_BYTES + 1).unwrap_err().contains("4 GB"));
        let dir = std::env::temp_dir().join(format!("pp-stage-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(dir.join("folder")).unwrap();
        std::fs::write(dir.join("big.docx"), vec![1u8; 9 * 1024 * 1024]).unwrap();
        std::fs::write(dir.join("part.step"), b"ISO-10303").unwrap();
        std::fs::write(dir.join("empty.txt"), b"").unwrap();
        let s = stage_paths(&[dir.join("big.docx"), dir.join("part.step"), dir.join("folder"), dir.join("empty.txt"), dir.join("gone.pdf")]);
        assert_eq!(s.files.iter().map(|f| f.name.as_str()).collect::<Vec<_>>(), ["big.docx", "part.step"]);
        assert_eq!(s.files[0].size_bytes, 9 * 1024 * 1024);
        let no = s.refused.unwrap();
        assert!(no.contains("folder is a folder") && no.contains("empty.txt is empty") && no.contains("gone.pdf could not be read"), "{no}");
        let _ = std::fs::remove_dir_all(&dir);
    }
}
