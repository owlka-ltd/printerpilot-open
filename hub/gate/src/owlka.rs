//! Owlka's card server, from an app chat's gate.
//!
//! THERE IS ONE CARD SYSTEM, OWLKA'S. When Owlka's own pipeline (run by this gate, unchanged, in assisted mode) decides a step needs
//! the user, the card goes to Owlka's local card server, `POST 127.0.0.1:8097/ask`, exactly as Owlka's own gate hook posts one: a
//! `tool: "owlka_card"` permission card, blocking, with the investigator brief so Owlka's own card writer writes the card he reads.
//! The gate then HOLDS the tool call, polling `POST /ask/claim-approval` (Owlka's one-shot claim: one approval, consumed once, the
//! unconsumed-approval alarm for free), and on Approve lets the SAME step run in place. No grant store of the app's own.
//!
//! THE FLOOR, when the hold runs out before he answers: the step is denied with "waiting for the user's decision in Owlka; stop
//! here", and the app (claude_tab `owlka_cards.py`) watches `GET /ask/<id>` and starts a resume turn on a later Approve. That resume
//! re-runs the exact step, and the claim at the top of the gate spends the approval.
//!
//! WHEN OWLKA CANNOT BE REACHED: the card body is written to the conversation's `outbox/`, the step is denied saying so,
//! and the app retries the post. Never a silent wait.
//!
//! THE KEY. `gate_key_for_action` is a port of the desktop app `src-tauri/src/gate_key.rs`, pinned by that file's own golden
//! vectors below. It must agree byte for byte: the claim, Owlka's pending dedup and `printer_approvals.py`'s "an Owlka
//! card he approved for that EXACT command counts" all key on it.
//!
//! WHO ASKED. Every card names the app and the person who asked (`tab_title`, which Owlka shows as the tab's name on the card, and
//! the investigator's user goal), and every card goes to Alex, Robin's included.
//!
//! THREAT MODEL: accidents. The token is read the way Owlka's own hook reads it (the 0600 file Owlka keeps); anything that
//! can read that file can post a card, which Owlka's own threat model already accepts.

use std::io::{Read as _, Write as _};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use owlka_approval_contract::CardContent;
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};

/// Owlka's card server's port (the desktop app `ask_store::server::DEFAULT_PORT`).
pub const DEFAULT_PORT: u16 = 8097;
/// Owlka's own override for the port (`server::resolve_port`).
pub const PORT_ENV: &str = "OWLKA_RUST_ASK_PORT";
/// Test seam: the whole address, `http://127.0.0.1:<port>`. Loopback only; anything else is ignored.
pub const URL_ENV: &str = "OWLKA_ASK_URL";
/// Owlka's own hook-side token seam (`ask_auth::TOKEN_ENV`): when set, sent instead of reading the file.
pub const TOKEN_ENV: &str = "OWLKA_ASK_TOKEN";
/// Where the token file is, when not the default (tests).
pub const TOKEN_FILE_ENV: &str = "OWLKA_ASK_TOKEN_FILE";
pub const TOKEN_HEADER: &str = "X-Owlka-Ask-Token";
/// How often the hold asks whether he has answered. Owlka's own hold uses 1.5 s.
pub const POLL: Duration = Duration::from_millis(1500);
/// The margin the hold leaves before the gate's watchdog, as Owlka's (`HOLD_WATCHDOG_MARGIN_SECS`).
pub const HOLD_MARGIN: Duration = Duration::from_secs(15);

/// `owlka_vocab::decision_request::FIELD`: the agent deliberately put a step the reviewer refused to the owner. Owlka's
/// store makes an approval of such a card good for ONE run.
pub const AGENT_REQUESTED_FIELD: &str = "agent_requested_decision";

/// The default token file: Owlka's keystore entry `owlka-ask-server-token` on macOS (`keystore.rs`, an owner-only file).
pub fn default_token_file() -> Option<PathBuf> {
    let home = std::env::var_os("HOME")?;
    Some(Path::new(&home).join("Library/Application Support/Owlka/owlka-ask-server-token.json"))
}

/// Where Owlka's card server is and how to authenticate to it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Endpoint {
    pub port: u16,
    pub token: Option<String>,
}

impl Endpoint {
    pub fn from_env() -> Self {
        let port = std::env::var(URL_ENV)
            .ok()
            .and_then(|u| loopback_port(&u))
            .or_else(|| std::env::var(PORT_ENV).ok().and_then(|s| s.trim().parse().ok()))
            .unwrap_or(DEFAULT_PORT);
        let token = std::env::var(TOKEN_ENV).ok().map(|t| t.trim().to_string()).filter(|t| !t.is_empty()).or_else(|| {
            let file = std::env::var_os(TOKEN_FILE_ENV).map(PathBuf::from).or_else(default_token_file)?;
            let t = std::fs::read_to_string(file).ok()?.trim().trim_matches('"').to_string();
            (!t.is_empty()).then_some(t)
        });
        Self { port, token }
    }

    fn call(&self, method: &str, path: &str, body: Option<&Value>) -> Result<Value, String> {
        let token = self.token.as_deref().ok_or("Owlka's card server token could not be read")?;
        http_json(self.port, method, path, token, body)
    }
}

/// `http://127.0.0.1:1234` (or `localhost`) -> 1234. Anything that is not loopback -> None.
pub fn loopback_port(url: &str) -> Option<u16> {
    let rest = url.trim().strip_prefix("http://")?;
    let hostport = rest.split('/').next()?;
    let (host, port) = hostport.rsplit_once(':')?;
    if host != "127.0.0.1" && host != "localhost" {
        return None;
    }
    port.parse().ok()
}

/// The card server, as the gate uses it. A trait so the tests and the hold loop never need a socket.
pub trait Asks {
    fn post_ask(&self, body: &Value) -> Result<Value, String>;
    fn claim(&self, body: &Value) -> Result<Value, String>;
}

impl Asks for Endpoint {
    fn post_ask(&self, body: &Value) -> Result<Value, String> {
        self.call("POST", "/ask", Some(body))
    }
    fn claim(&self, body: &Value) -> Result<Value, String> {
        self.call("POST", "/ask/claim-approval", Some(body))
    }
}

/// A minimal HTTP/1.1 JSON call to the loopback card server: the gate takes on no HTTP dependency for one route. Short
/// timeouts: a card server that does not answer is "could not reach Owlka", never a hung hook.
fn http_json(port: u16, method: &str, path: &str, token: &str, body: Option<&Value>) -> Result<Value, String> {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let mut s = TcpStream::connect_timeout(&addr, Duration::from_secs(3)).map_err(|e| format!("connect: {e}"))?;
    s.set_read_timeout(Some(Duration::from_secs(10))).ok();
    s.set_write_timeout(Some(Duration::from_secs(10))).ok();
    let payload = body.map(|b| b.to_string()).unwrap_or_default();
    let req = format!(
        "{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json\r\n{TOKEN_HEADER}: {token}\r\n\
         Content-Length: {}\r\nConnection: close\r\n\r\n{payload}",
        payload.len()
    );
    s.write_all(req.as_bytes()).map_err(|e| format!("send: {e}"))?;
    let mut raw = Vec::new();
    s.read_to_end(&mut raw).map_err(|e| format!("read: {e}"))?;
    let text = String::from_utf8_lossy(&raw);
    let (head, rest) = text.split_once("\r\n\r\n").ok_or("no HTTP response")?;
    let status: u16 = head.split_whitespace().nth(1).and_then(|s| s.parse().ok()).ok_or("no HTTP status")?;
    let v: Value = serde_json::from_str(rest.trim()).map_err(|_| format!("returned {status} with no JSON"))?;
    if status != 200 {
        return Err(format!("returned {status}: {}", v.get("error").and_then(Value::as_str).unwrap_or("")));
    }
    Ok(v)
}

// ---- the key (port of the desktop app src-tauri/src/gate_key.rs) ----------------------------------------------------

fn py_str_field(v: Option<&Value>) -> String {
    match v {
        None | Some(Value::Null) => String::new(),
        Some(Value::String(s)) => s.clone(),
        Some(Value::Bool(b)) => if *b { "True" } else { "False" }.to_string(),
        Some(Value::Number(n)) => n.to_string(),
        Some(other) => other.to_string(),
    }
}

fn edit_signature(tool: &str, input: &Value) -> Option<String> {
    let fields: &[&str] = match tool {
        "Edit" => &["file_path", "old_string", "new_string"],
        "Write" => &["file_path", "content"],
        "NotebookEdit" => &["notebook_path", "cell_id", "new_source"],
        _ => return None,
    };
    let parts: Vec<String> = fields
        .iter()
        .map(|f| {
            let s = py_str_field(input.get(*f));
            format!("{}:{s}", s.chars().count())
        })
        .collect();
    Some(format!("edit:{tool}|{}", parts.join("|")))
}

/// Owlka's `gate_key_for_action`, byte for byte: `"hook:" + sha256(sig)[:16]`, sig = `cmd:<command>`, else the edit
/// signature, else `sig:<tool>|<description>|<tier>`.
pub fn gate_key_for_action(tool: &str, command: Option<&str>, description: Option<&str>, tier: &str,
                           input: Option<&Value>) -> String {
    let command = command.filter(|c| !c.is_empty());
    let sig = match command {
        Some(c) => format!("cmd:{c}"),
        None => input
            .and_then(|i| edit_signature(tool, i))
            .unwrap_or_else(|| format!("sig:{tool}|{}|{tier}", description.unwrap_or(""))),
    };
    let hex: String = Sha256::digest(sig.as_bytes()).iter().map(|b| format!("{b:02x}")).collect();
    format!("hook:{}", &hex[..16])
}

/// The key a PreToolUse step is filed under, as Owlka's gate hook computes it (tier "T4").
pub fn gate_key_for_step(tool: &str, input: &Value) -> String {
    let command = if tool == "Bash" { input.get("command").and_then(Value::as_str) } else { None };
    let description = input.get("description").and_then(Value::as_str);
    gate_key_for_action(tool, command, description, "T4", Some(input))
}

// ---- the card --------------------------------------------------------------------------------------------------

/// Everything a card needs that is not Owlka's card content: where it came from and who asked.
#[derive(Debug, Clone, Default)]
pub struct Origin {
    /// "PrinterPilot", "another app".
    pub app: String,
    /// Who asked the app, when the app knows ("Robin"). Empty: the owner.
    pub asked_by: String,
    /// The conversation's own title, when it has one.
    pub thread_title: String,
    /// `<own_mcp>-chat:<conversation folder>`: the conversation, stable across restarts. Owlka's claim and pending
    /// dedup are scoped by it, so one conversation's yes is never spent by another.
    pub conversation_id: String,
    /// The PreToolUse payload's `agent_id`: present only for a sub-agent's call (Owlka's requester rule, ROUTE-1).
    pub agent_id: Option<String>,
    pub transcript_path: String,
}

impl Origin {
    /// "PrinterPilot chat", "another app chat: Bed levelling (Robin asked)". Owlka shows it as the tab the card is
    /// from.
    pub fn tab_title(&self) -> String {
        let mut t = format!("{} chat", self.app);
        if !self.thread_title.trim().is_empty() {
            t.push_str(&format!(": {}", self.thread_title.trim()));
        }
        if !self.asked_by.trim().is_empty() {
            t.push_str(&format!(" ({} asked)", self.asked_by.trim()));
        }
        t
    }
}

fn put(m: &mut Map<String, Value>, k: &str, v: &str) {
    if !v.trim().is_empty() {
        m.insert(k.into(), json!(v));
    }
}

/// The `/ask` body, in the shape Owlka's own gate hook posts (owlka-gate1-hook `permission_card_body`): a blocking
/// `owlka_card` permission card with Yes/No, marked as the floor Owlka's card writer must still write, and the
/// investigator brief it writes from. The window is left out on purpose: a blocking ask with no window is Owlka's
/// `@detached` (no tmux pane to type into), and `conversation_id` scopes it to this conversation.
pub fn card_body(content: &CardContent, gate_key: &str, origin: &Origin, command_preview: &str, money: bool) -> Value {
    let mut b = Map::new();
    b.insert("source".into(), json!("hook"));
    b.insert("producer".into(), json!("printerpilot-gate"));
    b.insert("blocking".into(), json!(true));
    b.insert("gate_key".into(), json!(gate_key));
    b.insert("tool".into(), json!("owlka_card"));
    b.insert("tier".into(), json!("T4"));
    b.insert("risk_class".into(), json!("external"));
    b.insert("options".into(), json!([
        {"number": 1, "label": "Yes", "role": "approve", "synthetic": false},
        {"number": 2, "label": "No", "role": "deny", "synthetic": false},
    ]));
    put(&mut b, "conversation_id", &origin.conversation_id);
    put(&mut b, "tab_title", &origin.tab_title());
    if let Some(a) = origin.agent_id.as_deref() {
        put(&mut b, "agent_id", a);
    }
    put(&mut b, "headline", &content.headline);
    put(&mut b, "command_preview", command_preview);
    put(&mut b, "work_context", &content.work_context);
    put(&mut b, "why_gated", &content.why_gated);
    let other = match (content.the_other_side.trim(), content.recommendation.trim()) {
        (o, "") => o.to_string(),
        ("", r) => r.to_string(),
        (o, r) => format!("{o}\n\n{r}"),
    };
    put(&mut b, "the_other_side", &other);
    b.insert("permission_floor_pending".into(), json!(true));
    let goal_prefix = if origin.asked_by.trim().is_empty() {
        format!("Asked in {}: ", origin.app)
    } else {
        format!("{} asked {}: ", origin.asked_by.trim(), origin.app)
    };
    let resolved = content
        .investigation
        .as_ref()
        .map(|i| i.resolved_action.trim().to_string())
        .filter(|s| !s.is_empty())
        .or_else(|| Some(content.headline.trim().to_string()).filter(|s| !s.is_empty()))
        .unwrap_or_else(|| command_preview.trim().to_string());
    put(&mut b, "investigator_resolved_action", &resolved);
    if let Some(inv) = content.investigation.as_ref() {
        let stakes = if money && inv.concrete_stakes.trim().is_empty() {
            "This spends money, which always needs the owner's go-ahead.".to_string()
        } else {
            inv.concrete_stakes.clone()
        };
        put(&mut b, "investigator_stakes", &stakes);
        put(&mut b, "investigator_reviewer_findings", &inv.reviewer_findings);
        put(&mut b, "investigator_reviewer_verdict_line", &inv.reviewer_verdict_line);
        b.insert("investigator_reviewer_legs_ran".into(), json!(inv.reviewer_legs_ran));
        put(&mut b, "investigator_user_goal", &format!("{goal_prefix}{}", inv.last_5_turns.user_goal.trim()));
        put(&mut b, "investigator_recent_why", &inv.last_5_turns.recent_why);
        if !inv.last_5_turns.recent_activity.is_empty() {
            b.insert("investigator_recent_activity".into(), json!(inv.last_5_turns.recent_activity));
        }
        put(&mut b, "action_cwd", &inv.cwd);
        if let Some(c) = inv.command.as_deref() {
            put(&mut b, "investigator_command", c);
        }
        if let Some(l) = inv.action_literal.as_deref() {
            put(&mut b, "investigator_action_literal", l);
        }
        if let Some(r) = inv.agent_reason.as_ref() {
            put(&mut b, "investigator_agent_reason", &r.text);
            put(&mut b, "investigator_agent_reason_source", r.source.wire());
        }
    } else {
        put(&mut b, "investigator_user_goal", goal_prefix.trim_end_matches(": "));
    }
    put(&mut b, "action_transcript_path", &origin.transcript_path);
    Value::Object(b)
}

/// The claim body (owlka-gate1-hook `claim_request_body`): the key, the conversation, and the requester when a
/// sub-agent made the call.
pub fn claim_body(gate_key: &str, origin: &Origin, tool_use_id: Option<&str>) -> Value {
    let mut b = json!({"gate_key": gate_key, "conversation_id": origin.conversation_id});
    if let Some(a) = origin.agent_id.as_deref().filter(|a| !a.trim().is_empty()) {
        b["agent_id"] = json!(a);
    }
    if let Some(t) = tool_use_id.filter(|t| !t.trim().is_empty()) {
        b["tool_use_id"] = json!(t);
    }
    if !origin.transcript_path.is_empty() {
        b["transcript_path"] = json!(origin.transcript_path);
    }
    b
}

/// Owlka's answer to a claim.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Claim {
    Approved(String),
    Declined(String),
    Pending(String),
    None,
}

pub fn claim(asks: &dyn Asks, body: &Value) -> Result<Claim, String> {
    let r = asks.claim(body)?;
    let id = r.get("ask_id").and_then(Value::as_str).unwrap_or("").to_string();
    match r.get("verdict").and_then(Value::as_str).unwrap_or("") {
        "approved" => Ok(Claim::Approved(id)),
        "denied" => Ok(Claim::Declined(id)),
        "pending" => Ok(Claim::Pending(id)),
        "none" => Ok(Claim::None),
        other => Err(format!("unexpected claim verdict {other:?}")),
    }
}

/// The posted card: `created` false means Owlka folded it onto a card already pending for the same step in this
/// conversation (its DEDUP-1). That is NOT an approval; the same hold and the same answer apply.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Posted {
    pub ask_id: String,
    pub created: bool,
}

pub fn post(asks: &dyn Asks, body: &Value) -> Result<Posted, String> {
    let r = asks.post_ask(body)?;
    let id = r.get("ask_id").and_then(Value::as_str).unwrap_or("").trim().to_string();
    if r.get("ok").and_then(Value::as_bool) != Some(true) || id.is_empty() {
        return Err(format!("Owlka did not take the card: {r}"));
    }
    Ok(Posted { ask_id: id, created: r.get("created").and_then(Value::as_bool).unwrap_or(true) })
}

/// What the hold ended with.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Held {
    Approved,
    Declined,
    StillWaiting,
}

/// Poll the claim until he answers or `budget` is spent (Owlka's `hold_loop`). A claim error is a hiccup, retried.
pub fn hold(asks: &dyn Asks, body: &Value, budget: Duration, spacing: Duration, sleep: &dyn Fn(Duration)) -> Held {
    if budget.is_zero() {
        return Held::StillWaiting;
    }
    let deadline = Instant::now() + budget;
    loop {
        match claim(asks, body) {
            Ok(Claim::Approved(_)) => return Held::Approved,
            Ok(Claim::Declined(_)) => return Held::Declined,
            _ => {}
        }
        if Instant::now() + spacing >= deadline {
            return Held::StillWaiting;
        }
        sleep(spacing);
    }
}

/// How long the hold may run: the watchdog's deadline less the margin less what the judgement already took.
pub fn hold_budget(watchdog: Duration, elapsed: Duration) -> Duration {
    watchdog.saturating_sub(HOLD_MARGIN).saturating_sub(elapsed)
}

/// `~/.claude/kill_switch_owlka`: Owlka's approvals are paused. No card is posted while it exists.
pub fn approvals_paused(home: &Path) -> bool {
    home.join(".claude").join("kill_switch_owlka").exists()
}

/// Owlka's approval mode is EXACTLY "standard" ("cards off"). Any read or parse failure is not standard (fail-safe, as
/// `approval_mode::is_standard_mode_at`).
pub fn cards_switched_off(home: &Path) -> bool {
    std::fs::read_to_string(home.join(".claude").join("owlka_approval_mode.json"))
        .ok()
        .and_then(|s| serde_json::from_str::<Value>(&s).ok())
        .and_then(|v| v.get("mode").and_then(Value::as_str).map(|m| m == "standard"))
        .unwrap_or(false)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;

    // Owlka's own golden vectors (the desktop app src-tauri/src/gate_key.rs tests). Fix this port, never the vectors.
    #[test]
    fn the_key_is_owlkas_byte_for_byte() {
        assert_eq!(gate_key_for_action("Bash", Some("git push origin main"), None, "T4", None), "hook:17dacb6c76e77ceb");
        let e = json!({"file_path": "/x/y.rs", "old_string": "a|b", "new_string": "c"});
        assert_eq!(gate_key_for_action("Edit", None, Some("edit a file"), "T3", Some(&e)), "hook:920f6a81b02c0ee4");
        let w = json!({"file_path": "/p/q.txt", "content": "hello world"});
        assert_eq!(gate_key_for_action("Write", None, None, "T3", Some(&w)), "hook:29a9e57eb504877d");
        assert_eq!(gate_key_for_action("Glob", None, Some("search the codebase"), "T3", Some(&json!({}))),
                   "hook:cdbfbbf5a75b075d");
        assert_eq!(gate_key_for_action("Bash", Some(""), Some("empty"), "T3", Some(&json!({}))), "hook:5939ca800bd124a3");
        // A step: the Bash key ignores the description, as printer_approvals.py's owlka_gate_key does.
        assert_eq!(gate_key_for_step("Bash", &json!({"command": "git push origin main", "description": "push"})),
                   "hook:17dacb6c76e77ceb");
    }

    #[test]
    fn only_a_loopback_address_is_taken_from_the_environment() {
        assert_eq!(loopback_port("http://127.0.0.1:5123"), Some(5123));
        assert_eq!(loopback_port("http://localhost:5123/"), Some(5123));
        assert_eq!(loopback_port("http://example.com:5123"), None);
        assert_eq!(loopback_port("https://127.0.0.1:5123"), None);
    }

    struct Script {
        claims: RefCell<Vec<Value>>,
        seen: RefCell<Vec<Value>>,
    }
    impl Asks for Script {
        fn post_ask(&self, _b: &Value) -> Result<Value, String> {
            Err("unused".into())
        }
        fn claim(&self, b: &Value) -> Result<Value, String> {
            self.seen.borrow_mut().push(b.clone());
            let mut c = self.claims.borrow_mut();
            if c.is_empty() { Ok(json!({"ok": true, "verdict": "pending", "ask_id": "a"})) } else { Ok(c.remove(0)) }
        }
    }

    #[test]
    fn the_hold_lets_the_step_through_the_moment_he_approves() {
        let s = Script { claims: RefCell::new(vec![json!({"verdict": "pending", "ask_id": "a"}),
                                                   json!({"verdict": "approved", "ask_id": "a"})]),
                         seen: Default::default() };
        let held = hold(&s, &json!({"gate_key": "k"}), Duration::from_secs(60), Duration::from_millis(1), &|_| {});
        assert_eq!(held, Held::Approved);
        assert_eq!(s.seen.borrow().len(), 2);
    }

    #[test]
    fn the_hold_stops_on_a_decline_and_on_its_budget() {
        let s = Script { claims: RefCell::new(vec![json!({"verdict": "denied", "ask_id": "a"})]), seen: Default::default() };
        assert_eq!(hold(&s, &json!({}), Duration::from_secs(60), Duration::from_millis(1), &|_| {}), Held::Declined);
        let s = Script { claims: RefCell::new(vec![]), seen: Default::default() };
        assert_eq!(hold(&s, &json!({}), Duration::from_millis(30), Duration::from_millis(10),
                        &|d| std::thread::sleep(d)), Held::StillWaiting);
        assert_eq!(hold(&s, &json!({}), Duration::ZERO, Duration::from_millis(1), &|_| {}), Held::StillWaiting);
    }

    #[test]
    fn the_budget_is_the_watchdog_less_margin_less_elapsed_never_negative() {
        assert_eq!(hold_budget(Duration::from_secs(240), Duration::from_secs(100)), Duration::from_secs(125));
        assert_eq!(hold_budget(Duration::from_secs(240), Duration::from_secs(239)), Duration::ZERO);
    }

    #[test]
    fn a_folded_card_is_not_an_approval() {
        struct P(Value);
        impl Asks for P {
            fn post_ask(&self, _b: &Value) -> Result<Value, String> { Ok(self.0.clone()) }
            fn claim(&self, _b: &Value) -> Result<Value, String> { Err("unused".into()) }
        }
        let p = post(&P(json!({"ok": true, "ask_id": "x", "created": false})), &json!({})).unwrap();
        assert_eq!(p, Posted { ask_id: "x".into(), created: false });
        assert!(post(&P(json!({"ok": false, "error": "bad"})), &json!({})).is_err());
        assert!(post(&P(json!({"ok": true, "ask_id": ""})), &json!({})).is_err());
    }

    #[test]
    fn the_card_names_the_app_and_who_asked_and_is_owlkas_shape() {
        let content = CardContent { headline: "Spend money on a scrape".into(), ..Default::default() };
        let o = Origin { app: "Sample App".into(), asked_by: "Robin".into(), thread_title: "Clubs".into(),
                         conversation_id: "sample-chat:t1".into(), agent_id: None, transcript_path: "/t.jsonl".into() };
        let b = card_body(&content, "hook:abc", &o, "curl -X POST x", true);
        assert_eq!(b["tool"], "owlka_card");
        assert_eq!(b["source"], "hook");
        assert_eq!(b["blocking"], true);
        assert_eq!(b["gate_key"], "hook:abc");
        assert_eq!(b["conversation_id"], "sample-chat:t1");
        assert_eq!(b["tab_title"], "Sample App chat: Clubs (Robin asked)");
        assert!(b["investigator_user_goal"].as_str().unwrap().starts_with("Robin asked Sample App"));
        assert_eq!(b["options"][0]["role"], "approve");
        assert_eq!(b["options"][1]["role"], "deny");
        assert!(b.get("window").is_none(), "a window would make Owlka type into a tmux pane");
        assert!(b.get("agent_id").is_none(), "a main-thread call carries no agent id");
        let mine = claim_body("hook:abc", &o, Some("tu1"));
        assert_eq!(mine, json!({"gate_key": "hook:abc", "conversation_id": "sample-chat:t1", "tool_use_id": "tu1",
                                "transcript_path": "/t.jsonl"}));
    }

    #[test]
    fn the_kill_switch_and_standard_mode_are_read_from_home() {
        let h = std::env::temp_dir().join(format!("ppgate-home-{}", std::process::id()));
        std::fs::create_dir_all(h.join(".claude")).unwrap();
        assert!(!approvals_paused(&h) && !cards_switched_off(&h));
        std::fs::write(h.join(".claude/kill_switch_owlka"), "").unwrap();
        std::fs::write(h.join(".claude/owlka_approval_mode.json"), r#"{"mode":"standard"}"#).unwrap();
        assert!(approvals_paused(&h) && cards_switched_off(&h));
        std::fs::write(h.join(".claude/owlka_approval_mode.json"), "garbage").unwrap();
        assert!(!cards_switched_off(&h), "an unreadable mode file must never switch cards off");
        let _ = std::fs::remove_dir_all(&h);
    }

    #[test]
    fn a_real_socket_round_trip_carries_the_token() {
        use std::net::TcpListener;
        let l = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = l.local_addr().unwrap().port();
        let t = std::thread::spawn(move || {
            let (mut c, _) = l.accept().unwrap();
            let mut buf = [0u8; 4096];
            let n = c.read(&mut buf).unwrap();
            let req = String::from_utf8_lossy(&buf[..n]).to_string();
            let body = r#"{"ok":true,"verdict":"none"}"#;
            write!(c, "HTTP/1.1 200 OK\r\nContent-Length: {}\r\n\r\n{body}", body.len()).unwrap();
            req
        });
        let e = Endpoint { port, token: Some("sekret".into()) };
        assert_eq!(claim(&e, &json!({"gate_key": "k"})).unwrap(), Claim::None);
        let req = t.join().unwrap();
        assert!(req.starts_with("POST /ask/claim-approval HTTP/1.1"), "{req}");
        assert!(req.contains("X-Owlka-Ask-Token: sekret"), "{req}");
        assert!(Endpoint { port, token: None }.claim(&json!({})).is_err(), "no token, no call");
    }
}
