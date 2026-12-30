//! printerpilot-gate: Owlka's approval checks for PrinterPilot's chat.
//!
//! The hub's agent engine runs one `claude -p` per chat turn; this binary is that process's PreToolUse hook.
//!
//! WHAT DECIDES. Nothing in this crate judges an action. Every verdict comes from the desktop app's own approval crates at
//! the rev pinned in `Cargo.toml`: the classifier and pre-judge (reversible or read-only passes with no reviewer), and
//! the single Opus reviewer with Owlka's card bar, in Owlka's ASSISTED mode. This crate only turns the hook's JSON into
//! Owlka's `ActionContext`, turns Owlka's `Decision` back into hook JSON, and gives Owlka's pipeline a card sink that
//! writes into the hub's per-turn folder instead of Owlka's ask store. A card therefore appears in the PrinterPilot
//! chat, never on Owlka.
//!
//! WHAT IS JUDGED. Every tool call except the hub's own `mcp__pp__*` tools. Those are PrinterPilot's own, and carry their
//! own gate: a printer is reached only through `printer_command` -> the executor, which proposes anything that needs the
//! customer as a card they confirm; folder tools never overwrite; a print is only ever proposed. Owlka's classifier has
//! no class for them and would send each one to the reviewer (90 s of Opus per printer read), which is the overcarding
//! cost the card bar section 0 forbids, for no safety the executor does not already give.
//!
//! WHAT THE OWNER SEES. In assisted mode (the only mode here) Owlka cards only money. Anything else the reviewer will not pass is
//! denied back to the agent with the reviewer's own concern, and the agent changes course. Only where the app has said it can route a
//! refusal on (it writes `can_ask` into the conversation's folder) does a refusal also carry a refusal id and name
//! `mcp__pp__ask_in_owlka`, Owlka's `owlka-ask-owner` for an app chat: the agent may put a refused step to the user as an Owlka card.
//! His yes is Owlka's own approval, claimed by this hook on the re-run (`/ask/claim-approval`, checked before anything is judged);
//! there is no grant store of the app's own.
//!
//! THREAT MODEL: accidents, not a deceptive model (the card bar, the approval spec "THE THREAT MODEL IS ACCIDENTS"). The
//! printer-host hook and the executor stay the real walls; this adds Owlka's judgement in front of the shell.
//!
//! FAIL CLOSED. Unreadable input, or a panic anywhere, is a deny with a plain reason (`main.rs`). Claude Code treats a hook
//! that crashes as a non-blocking error and RUNS the tool, so the binary must never exit non-zero on its own failure.

use std::fs;
use std::io::Write as _;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use owlka_approval_contract::{
    agent_stated_reason_or_session_why, ActionContext, CardContent, CardDelivery, CardKind, CardReceipt,
    Connectors, ContextBrief, Decision, PendingDiscussion, PermissionCardWriter, Reviewer, ReviewerMode,
    SessionKind, SessionMode, Trust,
};
use owlka_approval_pipeline::{decide_traced, permission_card_input, PermissionCardWriterService, PreJudgeService};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

/// The the desktop app commit every verdict comes from. The source is in `vendor/`; a test checks vendor/README.md names it.
pub const OWLKA_REV: &str = "fa1044bbcd39a22863c5202c67910d1f26131913";

/// The hub's own tools: judged by the hub (executor, proposals, never-overwrite folder tools), not by this hook.
pub const FIRST_PARTY_PREFIX: &str = "mcp__pp__";

/// The tool the agent calls to put a refused step to the user in Owlka. Named in every refusal that carries a refusal id.
pub const ASK_TOOL: &str = "mcp__pp__ask_in_owlka";

/// Who is running this gate. `Default` is PrinterPilot exactly as it has always been; another app (another Owlka
/// Ltd product) runs the same binary with `--product`, `--own-mcp`, `--home` and `--person`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Product {
    /// Replaces "PrinterPilot" in every message.
    pub name: String,
    /// The first-party MCP server name: tools `mcp__<own_mcp>__*` are not judged here.
    pub own_mcp: String,
    /// The extra trusted root (the tab's home). `None` = PRINTERPILOT_FOLDER_DIR, else ~/Documents/PrinterPilot.
    pub home: Option<String>,
    /// Who the words call "the customer".
    pub person: String,
    /// Who every card goes to, through Owlka, whoever asked.
    pub owner: String,
}

impl Default for Product {
    fn default() -> Self {
        Self { name: "PrinterPilot".into(), own_mcp: "pp".into(), home: None, person: "the customer".into(),
               owner: "the owner".into() }
    }
}

impl Product {
    pub fn first_party_prefix(&self) -> String {
        format!("mcp__{}__", self.own_mcp)
    }
    pub fn ask_tool(&self) -> String {
        format!("mcp__{}__ask_in_owlka", self.own_mcp)
    }
    /// "the customer's" for the default; "Alex or Robin's" otherwise.
    fn person_poss(&self) -> String {
        if self.person == "the customer" { "the customer's".into() } else { format!("{}'s", self.person) }
    }
    /// Valid `--own-mcp` value: [a-z0-9_]{1,32}.
    pub fn valid_mcp_name(s: &str) -> bool {
        (1..=32).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
    }
    /// Product and person words for a message that was written for PrinterPilot and its customer.
    pub fn say(&self, text: &str) -> String {
        text.replace("PrinterPilot", &self.name)
            .replace("The customer", &capitalise(&self.person))
            .replace("the customer's", &self.person_poss())
            .replace("the customer", &self.person)
    }
}

fn capitalise(s: &str) -> String {
    let mut c = s.chars();
    c.next().map(|f| f.to_uppercase().collect::<String>() + c.as_str()).unwrap_or_default()
}

/// What the hook tells Claude Code.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum HookOut {
    /// No output: the call goes on through Claude Code's own (pre-allowed, sandboxed) path.
    Pass,
    /// `permissionDecision: deny`, with a reason the agent reads and acts on.
    Deny(String),
}

impl HookOut {
    pub fn to_json(&self) -> Option<Value> {
        match self {
            HookOut::Pass => None,
            HookOut::Deny(why) => Some(json!({"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": why}})),
        }
    }
}

/// The hub's gate folder for ONE conversation (`~/.local/share/printerpilot/chat_gate/<thread>/`). Per conversation, not
/// per turn, because a customer's yes arrives after the turn that asked ended and is used by the next one. With no folder
/// the gate still judges; it just cannot offer the customer a card (and says so in the refusal).
#[derive(Debug, Clone)]
pub struct TurnDir {
    pub root: PathBuf,
}

impl TurnDir {
    pub fn new(root: impl Into<PathBuf>) -> Self {
        Self { root: root.into() }
    }
    fn sub(&self, name: &str) -> PathBuf {
        self.root.join(name)
    }
    fn ensure(&self, name: &str) -> Option<PathBuf> {
        let p = self.sub(name);
        fs::create_dir_all(&p).ok()?;
        Some(p)
    }

    /// Writes `<folder>/<id>.json` atomically (temp file + rename), so the app never reads half a file.
    fn write_json(&self, folder: &str, id: &str, body: &Value) -> Option<PathBuf> {
        let dir = self.ensure(folder)?;
        let tmp = dir.join(format!(".{id}.tmp"));
        fs::write(&tmp, serde_json::to_vec_pretty(body).ok()?).ok()?;
        let path = dir.join(format!("{id}.json"));
        fs::rename(&tmp, &path).ok()?;
        Some(path)
    }

    /// The conversation's id for Owlka: `<own_mcp>-chat:<this folder's name>`. Stable across restarts, one per
    /// conversation, so Owlka's claim and dedup never mix two conversations' cards.
    pub fn conversation_id(&self, product: &Product) -> String {
        let name = self.root.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
        format!("{}-chat:{name}", product.own_mcp)
    }

    /// Who asked and what the conversation is called, as the app writes them into `brief.json`.
    pub fn asked(&self) -> (String, String) {
        let v: Value = fs::read_to_string(self.sub("brief.json")).ok()
            .and_then(|t| serde_json::from_str(&t).ok()).unwrap_or(Value::Null);
        let s = |k: &str| v.get(k).and_then(Value::as_str).unwrap_or("").trim().to_string();
        (s("asked_by"), s("thread_title"))
    }

    /// A card that reached Owlka: `asks/<ask_id>.json`, which the app watches (`GET /ask/<id>`) for a late answer.
    pub fn record_ask(&self, ask_id: &str, meta: &Value) {
        if !valid_id(ask_id) {
            return;
        }
        let mut body = meta.clone();
        body["ask_id"] = json!(ask_id);
        body["delivered"] = json!(true);
        body["state"] = json!("pending");
        if let Ok(old) = fs::read_to_string(self.sub("asks").join(format!("{ask_id}.json"))) {
            // A card Owlka folded onto one already pending keeps that record (and whatever the app has done with it).
            if serde_json::from_str::<Value>(&old).is_ok() {
                return;
            }
        }
        self.write_json("asks", ask_id, &body);
    }

    /// The approved step ran (the hold, or the claim on a re-run): the app must not resume it again.
    pub fn mark_ran(&self, ask_id: &str) {
        if !valid_id(ask_id) {
            return;
        }
        let path = self.sub("asks").join(format!("{ask_id}.json"));
        let mut v = fs::read_to_string(&path).ok().and_then(|t| serde_json::from_str::<Value>(&t).ok())
            .unwrap_or_else(|| json!({"ask_id": ask_id, "delivered": true}));
        v["ran_ts"] = json!(now_s());
        v["state"] = json!("ran");
        self.write_json("asks", ask_id, &v);
    }

    /// Owlka could not be reached: the whole card, kept for the app to send when it can. -> the outbox id.
    pub fn to_outbox(&self, body: &Value, meta: &Value) -> Option<String> {
        let id = format!("ob-{}-{}", now_s(), short_random());
        let mut v = meta.clone();
        v["id"] = json!(id);
        v["body"] = body.clone();
        v["delivered"] = json!(false);
        self.write_json("outbox", &id, &v).map(|_| id)
    }

    /// Something the app should say in the chat once (Owlka's approvals paused, cards switched off).
    pub fn note(&self, event: &str, meta: &Value) {
        let id = format!("n-{}-{}", now_s(), short_random());
        let mut v = meta.clone();
        v["id"] = json!(id);
        v["event"] = json!(event);
        self.write_json("notes", &id, &v);
    }

    /// Saves the card Owlka's writer made for a refused step, so the agent can put it to the customer. -> its id.
    /// `owlka_body` is the Owlka card for it, built here so the app posts exactly what Owlka's gate would (one builder).
    #[allow(clippy::too_many_arguments)]
    pub fn save_card(&self, folder: &str, key: &str, tool: &str, input: &Value, content: &CardContent, reason: &str,
                     money: bool, owlka_body: &Value) -> Option<String> {
        let id = format!("{}-{}", &key[..12.min(key.len())], short_random());
        let body = json!({
            "id": id, "action_key": key, "tool": tool, "tool_input": input, "money": money,
            "reason": reason,
            "card": card_json(content),
            "gate_key": owlka_body.get("gate_key"),
            "owlka_body": owlka_body,
            "created": now_s(),
        });
        self.write_json(folder, &id, &body).map(|_| id)
    }

    /// One line per decision, for the hub's record and for measuring the card rate. Best effort: a full disk must not
    /// change a verdict.
    pub fn record(&self, row: &Value) {
        let _ = fs::create_dir_all(&self.root);
        if let Ok(mut f) = fs::OpenOptions::new().create(true).append(true).open(self.sub("decisions.jsonl")) {
            let _ = writeln!(f, "{row}");
        }
    }

    /// The brief the hub writes for this turn (the customer's goal and what the assistant is doing), in Owlka's shape.
    pub fn brief(&self) -> Option<ContextBrief> {
        let v: Value = serde_json::from_str(&fs::read_to_string(self.sub("brief.json")).ok()?).ok()?;
        let s = |k: &str| v.get(k).and_then(Value::as_str).unwrap_or("").to_string();
        let activity = v
            .get("recent_activity")
            .and_then(Value::as_array)
            .map(|a| a.iter().filter_map(|x| x.as_str().map(str::to_string)).collect())
            .unwrap_or_default();
        Some(ContextBrief { user_goal: s("user_goal"), recent_why: s("recent_why"), recent_activity: activity })
    }
}

/// An id safe to use as a file name: Owlka's ask ids are hex/dashes.
fn valid_id(id: &str) -> bool {
    !id.is_empty() && id.len() <= 80 && id.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
}

/// Eight hex characters that differ between two cards made in the same second. Not a secret; only a tiebreak.
fn short_random() -> String {
    use std::hash::{BuildHasher, Hasher};
    let mut h = std::collections::hash_map::RandomState::new().build_hasher();
    h.write_u128(SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0));
    h.write_u32(std::process::id());
    format!("{:08x}", h.finish() as u32)
}

pub fn now_s() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0)
}

/// Sorted-key JSON, so the same input always gives the same key whatever order a caller wrote its fields in.
fn canonical(v: &Value) -> String {
    match v {
        Value::Object(m) => {
            let mut keys: Vec<&String> = m.keys().collect();
            keys.sort();
            let parts: Vec<String> = keys
                .iter()
                .map(|k| format!("{}:{}", serde_json::to_string(k).unwrap_or_default(), canonical(&m[*k])))
                .collect();
            format!("{{{}}}", parts.join(","))
        }
        Value::Array(a) => format!("[{}]", a.iter().map(canonical).collect::<Vec<_>>().join(",")),
        other => other.to_string(),
    }
}

/// Every spelling of the turn's scratch folder. macOS hands out `/var/folders/...`, which is a link to
/// `/private/var/folders/...`, and a command may carry either.
fn scratch_spellings(cwd: &str) -> Vec<String> {
    let c = cwd.trim_end_matches('/');
    if c.is_empty() || c == "/" {
        return Vec::new();
    }
    let mut v = vec![c.to_string()];
    if let Some(rest) = c.strip_prefix("/private") {
        v.push(rest.to_string());
    } else if c.starts_with("/var/") || c.starts_with("/tmp/") {
        v.push(format!("/private{c}"));
    }
    v.sort_by_key(|x| std::cmp::Reverse(x.len()));       // longest first, so /private/var is replaced before /var
    v
}

/// The identity of one action: the tool and what it was asked to do, with the turn's own scratch folder written as
/// `<scratch>`. Each turn runs in a fresh scratch folder, so without that the very step the customer approved would be a
/// different action on the re-run and they would be asked again. A Bash call's `description` is the agent's own words
/// about the command, not the command, so a re-run that words it differently is still the same action.
///
/// THE ONLY IMPLEMENTATION. The hub never computes a key: it copies the one this binary stored with the refusal into the
/// grant, so the two sides cannot drift.
pub fn action_key(tool: &str, input: &Value, cwd: &str) -> String {
    let mut basis = input.clone();
    if let Value::Object(m) = &mut basis {
        m.remove("description");
    }
    let mut text = canonical(&basis);
    for sp in scratch_spellings(cwd) {
        text = text.replace(&sp, "<scratch>");
    }
    let mut h = Sha256::new();
    h.update(tool.as_bytes());
    h.update([0u8]);
    h.update(text.as_bytes());
    h.finalize().iter().map(|b| format!("{b:02x}")).collect()
}

pub fn card_json(c: &CardContent) -> Value {
    json!({
        "headline": c.headline, "work_context": c.work_context, "why_gated": c.why_gated,
        "the_other_side": c.the_other_side, "recommendation": c.recommendation, "verdict_line": c.verdict_line,
    })
}

/// Owlka's pipeline needs a card service to hand a carded step to. This one only returns the receipt: the card itself
/// is posted to Owlka after the pipeline has decided (`deliver_to_owlka`), so the hold can follow the post.
struct OwlkaCardSink;

impl CardDelivery for OwlkaCardSink {
    fn deliver(&self, content: CardContent, kind: CardKind) -> CardReceipt {
        CardReceipt::__mint(String::new(), kind, content)
    }
    fn open_discussion(&self, card: &CardReceipt) -> PendingDiscussion {
        PendingDiscussion { ask_id: card.ask_id().to_string(), still_pending: true }
    }
}

/// The gate's line to Owlka's card server, for one hook call. `None` everywhere a test does not exercise Owlka.
pub struct OwlkaLink<'a> {
    pub asks: &'a dyn owlka::Asks,
    /// Where `~/.claude/kill_switch_owlka` and Owlka's approval-mode file are read from.
    pub home: PathBuf,
    /// When this hook call started, and its watchdog: the hold gets what is left, less Owlka's margin.
    pub started: Instant,
    pub watchdog: Duration,
    pub poll: Duration,
    pub sleep: &'a dyn Fn(Duration),
}

impl OwlkaLink<'_> {
    fn hold_budget(&self) -> Duration {
        owlka::hold_budget(self.watchdog, self.started.elapsed())
    }
}

fn ctx_for(event: &Value, brief: ContextBrief, product: &Product) -> ActionContext {
    let tool = event.get("tool_name").and_then(Value::as_str).unwrap_or("").to_string();
    let input = event.get("tool_input").cloned().unwrap_or(Value::Null);
    let command = if tool == "Bash" { input.get("command").and_then(Value::as_str).map(str::to_string) } else { None };
    let cwd = event.get("cwd").and_then(Value::as_str).map(PathBuf::from).unwrap_or_else(std::env::temp_dir);
    let agent_reason = agent_stated_reason_or_session_why(&input, &brief.recent_why);
    ActionContext {
        permissions_bypass: false,
        session_kind: SessionKind::OwlkaApp,
        // ASSISTED, always: the reviewer decides the middle, an escalation goes back to the agent, money cards. There is
        // no full-auto for a customer's chat.
        mode: SessionMode::Assisted,
        // Single Claude reviewer, on the customer's own subscription. No Gemini or OpenAI key is ever looked for.
        connectors: Connectors::default(),
        reviewer_mode: ReviewerMode::ForceSingle,
        tool,
        command,
        tool_input: input,
        cwd,
        // OWLKA'S WORKSPACE TRUST, ported (owlka-gate1-hook `trust_for_action`). A chat tab is now a full Claude Code session
        // with no sandbox (plan printerpilot-chat-owlka-parity), so trust is decided as Owlka decides it for its own tabs:
        // a Write/Edit target or a Bash `cwd` outside the trusted roots is Untrusted (Owlka's class D and OC-3 then apply);
        // inside, or with no path to key on, Own.
        trust: trust_for_action_in(event.get("tool_name").and_then(Value::as_str).unwrap_or(""),
                                event.get("tool_input").unwrap_or(&Value::Null), product),
        last_5_turns: brief,
        sentinels: String::new(),
        agent_reason,
    }
}

/// Owlka's `TRUSTED_ROOTS` (`~/code`, `~/.claude`) plus the customer's PrinterPilot folder, the tab's home. The hub names
/// that folder in `PRINTERPILOT_FOLDER_DIR` when it is not the default.
pub fn trusted_roots() -> Vec<String> {
    trusted_roots_for(&Product::default())
}

/// As `trusted_roots`, but a product's `--home` replaces the third root.
pub fn trusted_roots_for(product: &Product) -> Vec<String> {
    let mut roots = vec![expand_tilde("~/code"), expand_tilde("~/.claude")];
    if let Some(h) = product.home.as_deref().filter(|h| !h.trim().is_empty()) {
        roots.push(expand_tilde(h.trim()));
        return roots;
    }
    match std::env::var("PRINTERPILOT_FOLDER_DIR") {
        Ok(p) if !p.trim().is_empty() => roots.push(expand_tilde(p.trim())),
        _ => roots.push(expand_tilde("~/Documents/PrinterPilot")),
    }
    roots
}

fn expand_tilde(p: &str) -> String {
    if let Some(rest) = p.strip_prefix("~/") {
        if let Some(home) = std::env::var_os("HOME") {
            let mut s = PathBuf::from(home);
            s.push(rest);
            return s.to_string_lossy().into_owned();
        }
    }
    p.to_string()
}

fn normalise_dots(path: &str) -> String {
    let absolute = path.starts_with('/');
    let mut out: Vec<&str> = Vec::new();
    for part in path.split('/') {
        match part {
            "" | "." => {}
            ".." => {
                if out.last().is_some_and(|p| *p != "..") {
                    out.pop();
                } else if !absolute {
                    out.push("..");
                }
            }
            other => out.push(other),
        }
    }
    let joined = out.join("/");
    if absolute { format!("/{joined}") } else { joined }
}

pub fn path_inside_trusted_root(path: &str) -> bool {
    path_inside_trusted_root_for(path, &Product::default())
}

pub fn path_inside_trusted_root_for(path: &str, product: &Product) -> bool {
    let path = normalise_dots(path.trim());
    if path.is_empty() {
        return false;
    }
    trusted_roots_for(product).iter().any(|root| {
        let root = root.trim_end_matches('/');
        path == root || path.starts_with(&format!("{root}/"))
    })
}

/// Owlka's `determinable_target_path` + `trust_for_action`: only an absolute or `~/` path is a provenance signal.
pub fn trust_for_action(tool: &str, input: &Value) -> Trust {
    trust_for_action_in(tool, input, &Product::default())
}

pub fn trust_for_action_in(tool: &str, input: &Value, product: &Product) -> Trust {
    let raw = match tool {
        "Edit" | "Write" | "MultiEdit" | "NotebookEdit" => {
            input.get("file_path").or_else(|| input.get("notebook_path")).and_then(Value::as_str)
        }
        "Bash" => input.get("cwd").and_then(Value::as_str),
        _ => None,
    };
    match raw.map(str::trim) {
        Some(p) if p.starts_with('/') || p.starts_with("~/") => {
            if path_inside_trusted_root_for(&expand_tilde(p), product) { Trust::Own } else { Trust::Untrusted }
        }
        _ => Trust::Own,
    }
}

fn first_line(s: &str, n: usize) -> String {
    s.lines().next().unwrap_or("").chars().take(n).collect()
}

/// One line saying what a step does: the command, the address, the search, or the file. At most 300 characters.
pub fn step_summary(tool: &str, input: &Value) -> String {
    let g = |k: &str| input.get(k).and_then(Value::as_str).unwrap_or("").to_string();
    let s = match tool {
        "Bash" => g("command"),
        "WebFetch" => g("url"),
        "WebSearch" => g("query"),
        "Read" => g("file_path"),
        "Grep" => format!("{} in {}", g("pattern"), g("path")),
        "Glob" => format!("{} in {}", g("pattern"), g("path")),
        _ => String::new(),
    };
    s.trim().chars().take(300).collect()
}

/// The concern on a card for a step the safety check could not run on. Product words; no reviewer is quoted, because
/// none answered. Pinned by `an_unchecked_step_becomes_a_card_when_the_chat_can_show_one`.
pub const UNCHECKED_STAKES: &str = "The safety check could not run, so this step has not been checked. It is a step that \
                                    may not be undoable, which is why it needed checking. Only approve it if you \
                                    recognise it and want it done.";

/// The pre-judge's stakes: the first paragraph of an outage refusal, unless that paragraph is the outage notice itself.
fn outage_stakes(reason: &str) -> Option<&str> {
    let first = reason.split("\n\n").next()?.trim();
    (!first.is_empty() && !first.starts_with("None of the safety reviewers")).then_some(first.trim_end_matches('.'))
}

fn ctx_for_card(event: &Value, turn: Option<&TurnDir>, product: &Product) -> ActionContext {
    ctx_for(event, turn.and_then(TurnDir::brief).unwrap_or_default(), product)
}

/// What a card for an UNCHECKED step is written from: Owlka's own `InvestigationInputs`, filled from what the gate knows
/// (the step itself and the conversation) rather than from a reviewer that never answered. `reviewer_legs_ran` is 0 and
/// there are no findings, so Owlka's writer cannot attribute a verdict to anyone.
/// `stakes` is the pre-judge's own reason the step needed a reviewer (the first paragraph of Owlka's refusal), if any.
pub fn unchecked_brief(ctx: &ActionContext, stakes: Option<&str>) -> owlka_approval_contract::InvestigationInputs {
    owlka_approval_contract::InvestigationInputs {
        // Empty for a command: Owlka's writer then shapes the headline from the command's own words.
        resolved_action: if ctx.command.is_some() { String::new() } else { step_summary(&ctx.tool, &ctx.tool_input) },
        concrete_stakes: match stakes.map(str::trim).filter(|s| !s.is_empty()) {
            Some(s) => format!("{UNCHECKED_STAKES} What made it need checking: {s}."),
            None => UNCHECKED_STAKES.to_string(),
        },
        reviewer_findings: String::new(),
        last_5_turns: ctx.last_5_turns.clone(),
        cwd: ctx.cwd.to_string_lossy().into_owned(),
        action_literal: owlka_approval_contract::action_literal_for(&ctx.tool, &ctx.tool_input),
        command: ctx.command.clone(),
        is_menu: false,
        option_labels: Vec::new(),
        reviewer_verdict_line: String::new(),
        agent_reason: ctx.agent_reason.clone(),
        reviewer_legs_ran: 0,
    }
}

/// Judge one PreToolUse event. Generic over the reviewer so tests never spawn a model.
pub fn judge<R: Reviewer>(event: &Value, turn: Option<&TurnDir>, reviewer: &R) -> HookOut {
    judge_as(&Product::default(), event, turn, reviewer)
}

/// `judge` for a named product: its words, its first-party MCP server, its trusted home. No line to Owlka.
pub fn judge_as<R: Reviewer>(product: &Product, event: &Value, turn: Option<&TurnDir>, reviewer: &R) -> HookOut {
    judge_with(product, event, turn, reviewer, None)
}

/// What the agent is told while the user's answer is outstanding. It must STOP: the app resumes it when he answers.
pub fn waiting_words(product: &Product) -> String {
    format!("{}'s decision on this step is waiting in Owlka, so it did not run. Stop here: do not retry it and do not try \
             it another way. When he answers, {} will tell you; if he approves, run exactly this step again then.",
            product.owner, product.name)
}

fn step_meta(tool: &str, input: &Value, gate_key: &str, title: &str, conversation_id: &str) -> Value {
    json!({"tool": tool, "tool_input": input, "step": step_summary(tool, input), "gate_key": gate_key,
           "title": first_line(title, 200), "conversation_id": conversation_id, "created": now_s()})
}

/// A carded step goes to Owlka: post, then hold for his answer. Every way this ends is said plainly to the agent.
#[allow(clippy::too_many_arguments)]
fn deliver_to_owlka(product: &Product, event: &Value, turn: Option<&TurnDir>, link: Option<&OwlkaLink>,
                    content: &CardContent, tool: &str, input: &Value, gate_key: &str, money: bool)
                    -> (HookOut, &'static str, Value) {
    let owner = product.owner.as_str();
    let why = if money {
        product.say(&format!("This would spend the customer's money, so it needs {owner}'s go-ahead. "))
    } else {
        format!("This step needs {owner}'s go-ahead. ")
    };
    let (Some(t), Some(link)) = (turn, link) else {
        return (HookOut::Deny(format!("{why}{}", product.say(&format!(
            "It could not be put to {owner} in Owlka from here, so it was not run. Do not run it; tell the customer in your \
             answer what you wanted to do and why it needs {owner}.")))), "owlka_no_route", Value::Null);
    };
    let conversation_id = t.conversation_id(product);
    let mut meta = step_meta(tool, input, gate_key, &content.headline, &conversation_id);
    // Until then the hold may still catch his answer in place; the app acts on a late answer only after it.
    meta["hold_until"] = json!(now_s() + link.hold_budget().as_secs());
    if owlka::approvals_paused(&link.home) {
        t.note("paused", &meta);
        return (HookOut::Deny(format!("{why}{}", product.say(&format!(
            "Owlka's approvals are paused right now (its kill switch is on), so this step could not be put to {owner} and \
             did not run. Stop here and tell the customer plainly that it is waiting for Owlka's approvals to be switched \
             back on.")))), "owlka_paused", Value::Null);
    }
    if owlka::cards_switched_off(&link.home) {
        t.note("cards_off", &meta);
        return (HookOut::Deny(format!("{why}{}", product.say(&format!(
            "Owlka's cards are switched off on this Mac (its approval mode is \"standard\"), so this step could not be put \
             to {owner} and did not run. Stop here and tell the customer plainly that it needs {owner}, and that Owlka's \
             cards are off.")))), "owlka_cards_off", Value::Null);
    }
    let (asked_by, thread_title) = t.asked();
    let origin = owlka::Origin {
        app: product.name.clone(),
        asked_by,
        thread_title,
        conversation_id,
        agent_id: event.get("agent_id").and_then(Value::as_str).map(str::trim).filter(|a| !a.is_empty()).map(str::to_string),
        transcript_path: event.get("transcript_path").and_then(Value::as_str).unwrap_or("").to_string(),
    };
    let preview = step_summary(tool, input);
    let body = owlka::card_body(content, gate_key, &origin, &preview, money);
    match owlka::post(link.asks, &body) {
        Ok(posted) => {
            t.record_ask(&posted.ask_id, &meta);
            let extra = json!({"ask_id": posted.ask_id, "created": posted.created});
            let claim = owlka::claim_body(gate_key, &origin, event.get("tool_use_id").and_then(Value::as_str));
            match owlka::hold(link.asks, &claim, link.hold_budget(), link.poll, link.sleep) {
                owlka::Held::Approved => {
                    t.mark_ran(&posted.ask_id);
                    (HookOut::Pass, "owlka_approved_in_hold", extra)
                }
                owlka::Held::Declined => (HookOut::Deny(declined_words(product)), "owlka_declined", extra),
                owlka::Held::StillWaiting => {
                    (HookOut::Deny(format!("{why}{}", waiting_words(product))), "owlka_waiting", extra)
                }
            }
        }
        Err(e) => {
            let id = t.to_outbox(&body, &meta);
            let kept = if id.is_some() {
                format!("{} has kept it and will keep sending it, and will tell you when he answers.", product.name)
            } else {
                format!("{} could not keep it to send later either, so it will need asking again.", product.name)
            };
            (HookOut::Deny(format!("{why}{}", product.say(&format!(
                "Owlka could not be reached, so this step has not reached {owner} yet and did not run. {kept} Stop here \
                 and tell the customer it is waiting to reach {owner} in Owlka.")))),
             "owlka_unreachable", json!({"outbox": id, "error": e}))
        }
    }
}

fn declined_words(product: &Product) -> String {
    product.say(&format!("{} declined this step in Owlka, so it did not run. Do not run it and do not try it another way; \
                          tell the customer in your answer what you could not do.", product.owner))
}

/// `judge` with a line to Owlka's card server (`main.rs` passes the real one).
pub fn judge_with<R: Reviewer>(product: &Product, event: &Value, turn: Option<&TurnDir>, reviewer: &R,
                               link: Option<&OwlkaLink>) -> HookOut {
    let ask_tool = product.ask_tool();
    let say = |t: &str| product.say(t);
    let tool = event.get("tool_name").and_then(Value::as_str).unwrap_or("").to_string();
    let input = event.get("tool_input").cloned().unwrap_or(Value::Null);
    let cwd = event.get("cwd").and_then(Value::as_str).unwrap_or("");
    let key = action_key(&tool, &input, cwd);
    // What the step was, in a line, so the hub can list EVERY step a turn took in the chat's "Used tools" row, not only
    // the hub's own tools (the built-in ones run inside Claude Code, where the hub cannot see them).
    let step = step_summary(&tool, &input);
    let rec = |arm: &str, out: &HookOut, extra: Value| {
        if let Some(t) = turn {
            t.record(&json!({"ts": now_s(), "tool": tool, "key": key, "arm": arm, "step": step,
                              "out": if matches!(out, HookOut::Pass) {"pass"} else {"deny"}, "extra": extra}));
        }
    };
    if tool.is_empty() {
        let out = HookOut::Deny(say("PrinterPilot's safety check could not read which tool this was, so it was not run."));
        rec("unreadable", &out, Value::Null);
        return out;
    }
    if tool.starts_with(&product.first_party_prefix()) {
        rec("first_party", &HookOut::Pass, Value::Null);
        return HookOut::Pass;
    }
    // SYSTEM WORK GOES TO OWLKA. Only where the app says the chat has `hand_to_owlka`
    // (a refusal must never name a tool the agent does not have); everywhere else, unchanged. Not a card, not a dead end.
    if turn.map(|t| t.root.join(system_work::CAN_HAND_OFF).exists()).unwrap_or(false) {
        if let Some(what) = system_work::system_work(&tool, &input, event.get("cwd").and_then(Value::as_str), product) {
            let out = HookOut::Deny(system_work::hand_off_words(product, &what));
            rec("system_work", &out, json!({"what": what}));
            return out;
        }
    }
    // OWLKA'S CLAIM FIRST, as Owlka's own gate does: a step the user approved runs once, with no second judgement and no second card;
    // a step he declined is not asked again; a step still waiting on him is not re-judged. Unreachable: carry on.
    let gate_key = owlka::gate_key_for_step(&tool, &input);
    if let (Some(t), Some(link)) = (turn, link) {
        let (asked_by, thread_title) = t.asked();
        let origin = owlka::Origin {
            app: product.name.clone(), asked_by, thread_title, conversation_id: t.conversation_id(product),
            agent_id: event.get("agent_id").and_then(Value::as_str).map(str::trim).filter(|a| !a.is_empty()).map(str::to_string),
            transcript_path: event.get("transcript_path").and_then(Value::as_str).unwrap_or("").to_string(),
        };
        let body = owlka::claim_body(&gate_key, &origin, event.get("tool_use_id").and_then(Value::as_str));
        match owlka::claim(link.asks, &body) {
            Ok(owlka::Claim::Approved(id)) => {
                t.mark_ran(&id);
                rec("owlka_approved", &HookOut::Pass, json!({"ask_id": id}));
                return HookOut::Pass;
            }
            Ok(owlka::Claim::Declined(id)) => {
                let out = HookOut::Deny(declined_words(product));
                rec("owlka_declined", &out, json!({"ask_id": id}));
                return out;
            }
            Ok(owlka::Claim::Pending(id)) => {
                // Watched by the app even when this conversation never posted it (a restart, Owlka's own dedup), so his
                // answer still comes back as a resume.
                t.record_ask(&id, &step_meta(&tool, &input, &gate_key, &step, &origin.conversation_id));
                let out = HookOut::Deny(waiting_words(product));
                rec("owlka_waiting", &out, json!({"ask_id": id}));
                return out;
            }
            Ok(owlka::Claim::None) | Err(_) => {}
        }
    }
    let brief = turn.and_then(TurnDir::brief).unwrap_or_else(|| {
        let tp = event.get("transcript_path").and_then(Value::as_str).unwrap_or("");
        owlka_context_brief::extract_context_brief_for(tp, None)
    });
    let ctx = ctx_for(event, brief, product);
    let (decision, arm) = decide_traced(&ctx, &PreJudgeService, reviewer, &PermissionCardWriterService, &OwlkaCardSink,
                                        None, None);
    let arm = arm.token();
    let mut extra = Value::Null;
    let mut arm_out = arm.to_string();
    let out = match decision {
        Decision::Bypassed
        | Decision::Standard
        | Decision::AutoApprove
        | Decision::ReviewerApproved { .. }
        | Decision::ExplicitlyApprovedSend { .. } => HookOut::Pass,
        Decision::AutoDecline { reason } => HookOut::Deny(format!(
            "{}{}{}",
            say("PrinterPilot's safety check will not run this: "),
            reason.trim(),
            say("\nIt cannot be approved, because it could do damage nothing can undo. Find another way, or tell the \
                 customer plainly why it cannot be done."))),
        Decision::ProvenNoopDenied { reason, .. } => HookOut::Deny(reason),
        Decision::Held { reason } | Decision::BounceBackToRegenerate { reason } => HookOut::Deny(reason),
        Decision::ReviewerDeniedToAgent { reason, card_brief } => {
            // The route to the user is offered only when the app says it can send a refusal on (it writes `can_ask` into the
            // folder): a refusal must never name a tool the agent does not have.
            let can_ask = turn.map(|t| t.root.join("can_ask").exists()).unwrap_or(false);
            // NO BRIEF = THE CHECK COULD NOT RUN. Owlka gives a refusal no brief when every reviewer leg failed (signed out,
            // capped, timed out): no reviewer said no, so it will not write "the reviewer said no". Left there, the agent is told
            // to change course and the person who asked has no way to reach the user. Where the app can route it, offer to put
            // the step to him with the honest concern instead: it was not checked.
            let unchecked = card_brief.is_none();
            let card_brief =
                card_brief.or_else(|| can_ask.then(|| Box::new(unchecked_brief(&ctx_for_card(event, turn, product), outage_stakes(&reason)))));
            let owner = &product.owner;
            let card = card_brief.filter(|_| can_ask).and_then(|b| {
                let content = PermissionCardWriterService.write(permission_card_input(&b));
                let saved_reason = if unchecked { UNCHECKED_STAKES } else { reason.as_str() };
                let t = turn?;
                let (asked_by, thread_title) = t.asked();
                let origin = owlka::Origin {
                    app: product.name.clone(), asked_by, thread_title, conversation_id: t.conversation_id(product),
                    agent_id: event.get("agent_id").and_then(Value::as_str).map(str::trim).filter(|a| !a.is_empty())
                        .map(str::to_string),
                    transcript_path: event.get("transcript_path").and_then(Value::as_str).unwrap_or("").to_string(),
                };
                let body = owlka::card_body(&content, &gate_key, &origin, &step, false);
                t.save_card("refusals", &key, &tool, &input, &content, saved_reason, false, &body)
            });
            let route = match &card {
                Some(id) if unchecked => say(&format!(
                    "\n\nThe safety check could not run, so this step was not checked and was not run. If you need it, \
                     call {ask_tool} with refusal_id \"{id}\" and one plain sentence on why you need it; it puts the step to \
                     {owner} in Owlka, saying it could not be checked. Then stop: when he answers, PrinterPilot will tell \
                     you, and if he approves, run exactly this step again, unchanged. Otherwise find another way.")),
                Some(id) => say(&format!(
                    "\n\nChange your approach if you can. If only {owner} can decide this, call {ask_tool} with \
                     refusal_id \"{id}\" and one plain sentence on why you need it; it puts the reviewer's concern to him \
                     in Owlka. Then stop: when he answers, PrinterPilot will tell you, and if he approves, run exactly \
                     this step again, unchanged. Do not ask for anything you can do another way.")),
                None => say("\n\nChange your approach. If you cannot, tell the customer in your answer what you could not \
                         do and why."),
            };
            let head = if unchecked {
                say("PrinterPilot's safety reviewer could not check this step:\n")
            } else {
                say("PrinterPilot's safety reviewer did not pass this step:\n")
            };
            HookOut::Deny(format!("{head}{}{route}", reason.trim()))
        }
        Decision::Carded(receipt) => {
            // Assisted mode cards only money (the card-route rule). The card goes to Owlka, never to the app.
            let (out, a, x) = deliver_to_owlka(product, event, turn, link, receipt.content(), &tool, &input, &gate_key, true);
            arm_out = a.to_string();
            extra = x;
            out
        }
    };
    rec(&arm_out, &out, extra);
    out
}

/// The hook entry: stdin JSON in, hook JSON (or nothing) out. Never panics outward; `main` adds the panic guard.
pub fn hook_main<R: Reviewer>(stdin: &str, turn: Option<&Path>, reviewer: &R) -> HookOut {
    hook_main_as(&Product::default(), stdin, turn, reviewer)
}

pub fn hook_main_as<R: Reviewer>(product: &Product, stdin: &str, turn: Option<&Path>, reviewer: &R) -> HookOut {
    hook_main_with(product, stdin, turn, reviewer, None)
}

pub fn hook_main_with<R: Reviewer>(product: &Product, stdin: &str, turn: Option<&Path>, reviewer: &R,
                                   link: Option<&OwlkaLink>) -> HookOut {
    let turn = turn.map(TurnDir::new);
    match serde_json::from_str::<Value>(stdin) {
        Ok(v) if v.is_object() => judge_with(product, &v, turn.as_ref(), reviewer, link),
        _ => HookOut::Deny(product.say("PrinterPilot's safety check could not read this step, so it was not run. Try it again.")),
    }
}

pub mod owlka;
pub mod accounts;
pub mod system_work;

#[cfg(test)]
mod tests;
