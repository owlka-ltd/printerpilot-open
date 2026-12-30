//! WHICH CLAUDE ACCOUNT THE REVIEWER RUNS AS, and moving to the next one when an account is at its limit.
//!
//! WHY. Another app's chat runs `claude` on Owlka's sign-in folder with the account's token in `CLAUDE_CODE_OAUTH_TOKEN`.
//! Claude Code does not pass that variable on to its hooks, and that folder has no stored login of its own, so the
//! reviewer `claude` this gate starts said "Not logged in" on every step that needed judgement (eight times in one
//! evening). The chat now also names its account in `OWLKA_CLAUDE_ACCOUNT_ID` (not a secret; set by
//! `hub/claude_tab/signin.py`), and this module reads that account's token from the login Keychain exactly as
//! `signin.read_token` does and hands it to the reviewer through Owlka's own env-applier seam
//! (`owlka_llm_spawn::set_claude_env_applier`), the same seam Owlka's desktop uses for its own hook.
//!
//! AUTO-SWITCHING, as Owlka and the chat do. When every reviewer leg fails and the failure says the account is capped or
//! signed out (`signin.LIMIT_MARKERS`, copied below), the review is run again on the next account in
//! `signin.order()`'s order, starting from the chat's own account. Any other failure is not retried: a different account
//! would not fix a timeout. If every account is capped the last outage stands, and `judge_as` turns it into a card.
//!
//! ONE SHARED CAPS FILE. A cap the reviewer hits is written to `caps_path()`
//! (`~/.claude/claude_tab_account_caps.json`, `signin.caps_path`), and every order read here includes the caps in it, so a
//! cap hit by the hub, another app or this gate is skipped by all three. Same shape, same lock (`<file>.lock`, exclusive),
//! same atomic swap and owner-only mode as `signin._write_cap`. Neither side writes Owlka's state file. A file that cannot
//! be written leaves the cap in this process only, as before.
//!
//! WITH NO `OWLKA_CLAUDE_ACCOUNT_ID` NOTHING HERE RUNS: PrinterPilot's own tabs use the Mac's sign-in, exactly as before.
//!
//! THREAT MODEL: accidents (a reviewer signed out, or on a capped account). A token is never printed, logged or put on a
//! command line; it travels only in the reviewer child's environment, as the chat's own `claude` already receives it.

use std::collections::HashMap;
use std::io::{Read as _, Seek as _, SeekFrom};
use std::path::PathBuf;
use std::process::Command;
use std::sync::RwLock;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use owlka_approval_contract::{ActionContext, ComputedFacts, Reviewer, ReviewerVerdict};
use serde_json::Value;

/// `signin.TOKEN_SERVICE`, `TOKEN_ENV`, `DEFAULT_ID`.
pub const TOKEN_SERVICE: &str = "OWLKA_CLAUDE_OAUTH_TOKEN";
pub const TOKEN_ENV: &str = "CLAUDE_CODE_OAUTH_TOKEN";
pub const DEFAULT_ID: &str = "default";
/// The non-secret name of the chat's account, set by `signin.env_for` / `session_env_extra`.
pub const ACCOUNT_ENV: &str = "OWLKA_CLAUDE_ACCOUNT_ID";

/// `signin.LIMIT_MARKERS`, verbatim. A test in `hub/tests/test_claude_tab_signin.py` reads this file and fails if the two
/// lists drift.
pub const LIMIT_MARKERS: &[&str] = &[
    "weekly limit", "usage limit", "hit your limit", "limit · resets", "limit reached", "rate limit",
    "rate_limit", "quota", "credit balance is too low", "overloaded_error",
    "not logged in", "please run /login", "authentication_error", "token has expired", "invalid bearer",
    "failed to authenticate", "oauth access token", "oauth session expired",
];

/// Start another account only while this much of the hook's time has gone. A capped account fails in seconds; a real
/// review can take a 90 s leg (twice, with Owlka's model ladder), and the watchdog in `main.rs` refuses at 240 s.
pub const SWITCH_BUDGET: Duration = Duration::from_secs(50);
/// And never more than this many reviews in one hook, whatever the account list says.
pub const MAX_ATTEMPTS: usize = 4;

/// `signin.is_usage_limit`.
pub fn is_usage_limit(text: &str) -> bool {
    let low = text.to_lowercase();
    LIMIT_MARKERS.iter().any(|m| low.contains(m))
}

/// An account id is used as part of a Keychain service name: letters, digits, `_`, `-`, `.`, 1 to 128 of them, not
/// starting with `-` (so it can never read as an option).
pub fn valid_account_id(id: &str) -> bool {
    (1..=128).contains(&id.len())
        && !id.starts_with('-')
        && id.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-' || b == b'.')
}

fn now_f() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

/// `~/.claude/owlka_claude_accounts.json`, `signin.STATE_PATH`.
pub fn state_path() -> Option<PathBuf> {
    std::env::var_os("HOME").map(|h| PathBuf::from(h).join(".claude").join("owlka_claude_accounts.json"))
}

/// `signin.CAPS_ENV` and `signin.CAPS_NAME`.
pub const CAPS_ENV: &str = "CLAUDE_TAB_CAPS_PATH";
pub const CAPS_NAME: &str = "claude_tab_account_caps.json";
/// `signin.CAP_SECONDS`.
pub const CAP_SECONDS: f64 = 3600.0;

/// `signin.caps_path`: `$CLAUDE_TAB_CAPS_PATH`, else `~/.claude/claude_tab_account_caps.json`.
pub fn caps_path() -> Option<PathBuf> {
    match std::env::var(CAPS_ENV) {
        Ok(p) if !p.trim().is_empty() => Some(PathBuf::from(p.trim())),
        _ => std::env::var_os("HOME").map(|h| PathBuf::from(h).join(".claude").join(CAPS_NAME)),
    }
}

/// `signin._caps_in`: the caps still in force in a caps file's text (id -> until). Anything unreadable: none.
pub fn caps_in(text: Option<&str>, now: f64) -> HashMap<String, f64> {
    let v: Value = text.and_then(|s| serde_json::from_str(s).ok()).unwrap_or(Value::Null);
    v.get("capped_until")
        .and_then(Value::as_object)
        .map(|m| {
            m.iter()
                .filter_map(|(k, v)| v.as_f64().filter(|t| *t > now).map(|t| (k.clone(), t)))
                .collect()
        })
        .unwrap_or_default()
}

/// The shared caps file's text, or None.
pub fn read_caps_file() -> Option<String> {
    caps_path().and_then(|p| std::fs::read_to_string(p).ok())
}

/// `signin._write_cap`: add one cap to the file at `path` under an exclusive lock on `<path>.lock`, dropping expired
/// ones, swapped in whole, mode 0600.
pub fn mark_capped_in(path: &std::path::Path, account_id: &str, until: f64, now: f64) -> std::io::Result<()> {
    use std::io::Write as _;
    #[cfg(unix)]
    use std::os::unix::fs::OpenOptionsExt as _;
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir)?;
    }
    let mut lock_name = path.as_os_str().to_owned();
    lock_name.push(".lock");
    let mut oo = std::fs::OpenOptions::new();
    oo.create(true).append(true);
    #[cfg(unix)]
    oo.mode(0o600);
    let lock = oo.open(PathBuf::from(lock_name))?;
    lock.lock()?;
    let result = (|| {
        let mut caps = caps_in(std::fs::read_to_string(path).ok().as_deref(), now);
        let was = caps.get(account_id).copied().unwrap_or(0.0);
        caps.insert(account_id.to_string(), until.max(was));
        let name = path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
        let tmp = path.with_file_name(format!(".{name}.{}.tmp", std::process::id()));
        let mut o = std::fs::OpenOptions::new();
        o.write(true).create(true).truncate(true);
        #[cfg(unix)]
        o.mode(0o600);
        let mut f = o.open(&tmp)?;
        f.write_all(serde_json::json!({ "capped_until": caps }).to_string().as_bytes())?;
        f.sync_all()?;
        std::fs::rename(&tmp, path)
    })();
    let _ = lock.unlock();
    result
}

/// Mark an account capped in the shared file for `CAP_SECONDS`. A failure is only logged to stderr (the hook's stderr is
/// not the agent's answer); the in-memory cap still holds.
pub fn write_cap(account_id: &str) {
    let now = now_f();
    if let Some(p) = caps_path() {
        if let Err(e) = mark_capped_in(&p, account_id, now + CAP_SECONDS, now) {
            eprintln!("printerpilot-gate: could not share the cap on account {account_id}: {}", e.kind());
        }
    }
}

/// `signin.order`: Owlka's active account first, then the rest, then `default`; any Owlka marked capped, or this process
/// marked capped (`mem_capped`, which the caller fills from the shared caps file too), left out. `state` is the file's
/// text (None: unreadable, so just the sign-in).
pub fn order(state: Option<&str>, now: f64, mem_capped: &HashMap<String, f64>) -> Vec<String> {
    let st: Value = state.and_then(|s| serde_json::from_str(s).ok()).filter(Value::is_object).unwrap_or(Value::Null);
    let mut capped: Vec<String> = st
        .get("capped_until")
        .and_then(Value::as_object)
        .map(|m| m.iter().filter(|(_, v)| v.as_f64().is_some_and(|t| t > now)).map(|(k, _)| k.clone()).collect())
        .unwrap_or_default();
    capped.extend(mem_capped.iter().filter(|(_, t)| **t > now).map(|(k, _)| k.clone()));
    let id_of = |a: &Value| -> Option<String> {
        match a.get("id")? {
            Value::String(s) if !s.is_empty() => Some(s.clone()),
            Value::Number(n) => Some(n.to_string()),
            _ => None,
        }
    };
    let mut ids: Vec<String> =
        st.get("accounts").and_then(Value::as_array).map(|a| a.iter().filter_map(id_of).collect()).unwrap_or_default();
    ids.push(DEFAULT_ID.to_string());
    let active = st.get("active_id").and_then(Value::as_str).filter(|s| !s.is_empty()).unwrap_or(DEFAULT_ID).to_string();
    let mut out: Vec<String> = Vec::new();
    for i in std::iter::once(active).chain(ids) {
        if !out.contains(&i) && !capped.contains(&i) {
            out.push(i);
        }
    }
    out
}

/// The reviewer's order: the chat's own account first (unless it is capped), then `order`.
pub fn reviewer_order(chat: &str, base: Vec<String>) -> Vec<String> {
    if !base.iter().any(|a| a == chat) {
        return base;
    }
    let mut out = vec![chat.to_string()];
    out.extend(base.into_iter().filter(|a| a != chat));
    out
}

/// `signin.read_token`: `security find-generic-password -s OWLKA_CLAUDE_OAUTH_TOKEN.<id> -w`. The token comes back on
/// stdout, never on argv, and is never printed. None when it is not there.
pub fn keychain_token(account_id: &str) -> Option<String> {
    if !valid_account_id(account_id) || account_id == DEFAULT_ID {
        return None;
    }
    let out = Command::new("/usr/bin/security")
        .args(["find-generic-password", "-s", &format!("{TOKEN_SERVICE}.{account_id}"), "-w"])
        .stdin(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .output()
        .ok()?;
    if !out.status.success() {
        return None;
    }
    let t = String::from_utf8(out.stdout).ok()?.trim().to_string();
    (!t.is_empty()).then_some(t)
}

/// What the reviewer child is signed in as.
#[derive(Clone, PartialEq, Eq)]
pub enum Signin {
    /// No account named: the environment is left exactly as it was (today's behaviour).
    Untouched,
    /// `default`: the folder's own login, so no inherited token.
    FolderLogin,
    /// An added account's token.
    Token(String),
}

impl std::fmt::Debug for Signin {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Signin::Untouched => f.write_str("Untouched"),
            Signin::FolderLogin => f.write_str("FolderLogin"),
            Signin::Token(_) => f.write_str("Token(<hidden>)"),
        }
    }
}

/// Puts `s` on a reviewer command.
pub fn apply_signin(cmd: &mut Command, s: &Signin) {
    match s {
        Signin::Untouched => {}
        Signin::FolderLogin => {
            cmd.env_remove(TOKEN_ENV);
        }
        Signin::Token(t) => {
            cmd.env(TOKEN_ENV, t);
        }
    }
}

/// The account the next reviewer spawn runs as. Owlka's applier seam takes a plain `fn`, so it reads this.
static ACTIVE: RwLock<Signin> = RwLock::new(Signin::Untouched);

/// The applier registered with `owlka_llm_spawn::set_claude_env_applier`.
pub fn apply_active(cmd: &mut Command) {
    let s = ACTIVE.read().map(|g| g.clone()).unwrap_or(Signin::Untouched);
    apply_signin(cmd, &s);
}

pub fn set_active(s: Signin) {
    if let Ok(mut g) = ACTIVE.write() {
        *g = s;
    }
}

/// Where the reason a reviewer leg failed can be read back. Owlka's leg does not return it: it writes it to
/// `~/.claude/owlka-hooks-broken.log` as `{"context":"t4_claude_nonzero","raw":"exit=1 child said: ..."}`.
pub trait FailureLog {
    /// A place to read from later.
    fn mark(&self) -> u64;
    /// Every Claude-leg failure text written since `mark`, joined.
    fn since(&self, mark: u64) -> String;
}

pub struct HooksBrokenLog {
    pub path: Option<PathBuf>,
}

impl HooksBrokenLog {
    pub fn default_path() -> Self {
        Self { path: std::env::var_os("HOME").map(|h| PathBuf::from(h).join(".claude").join("owlka-hooks-broken.log")) }
    }
}

impl FailureLog for HooksBrokenLog {
    fn mark(&self) -> u64 {
        self.path.as_ref().and_then(|p| std::fs::metadata(p).ok()).map(|m| m.len()).unwrap_or(0)
    }
    fn since(&self, mark: u64) -> String {
        let Some(p) = &self.path else { return String::new() };
        let Ok(mut f) = std::fs::File::open(p) else { return String::new() };
        if f.seek(SeekFrom::Start(mark)).is_err() {
            return String::new();
        }
        let mut buf = String::new();
        // At most 1 MiB: only this hook's few lines matter.
        let _ = f.take(1 << 20).read_to_string(&mut buf);
        buf.lines()
            .filter_map(|l| serde_json::from_str::<Value>(l).ok())
            .filter(|v| v.get("context").and_then(Value::as_str).is_some_and(|c| c.starts_with("t4_claude")))
            .filter_map(|v| v.get("raw").and_then(Value::as_str).map(str::to_string))
            .collect::<Vec<_>>()
            .join("\n")
    }
}

/// Wraps Owlka's reviewer: runs it on the chat's account, and on a capped or signed-out account runs it again on the next.
pub struct AccountSwitchingReviewer<'a, R: Reviewer, L: FailureLog> {
    pub inner: &'a R,
    pub log: L,
    /// The chat's account (`OWLKA_CLAUDE_ACCOUNT_ID`, validated).
    pub chat_account: String,
    /// The chat's own token if the hook inherited one (Claude Code currently strips it, so normally None).
    pub inherited_token: Option<String>,
    pub read_token: fn(&str) -> Option<String>,
    /// The state file's text, read at each attempt (Owlka may mark a cap meanwhile).
    pub read_state: fn() -> Option<String>,
    /// The shared caps file's text, read at each attempt (another app or gate may cap an account meanwhile).
    pub read_caps: fn() -> Option<String>,
    /// Share a cap this reviewer hit (`write_cap`).
    pub write_cap: fn(&str),
    pub publish: fn(Signin),
    pub started: Instant,
    pub mem_capped: std::cell::RefCell<HashMap<String, f64>>,
}

impl<'a, R: Reviewer, L: FailureLog> AccountSwitchingReviewer<'a, R, L> {
    fn signin_for(&self, acct: &str) -> Option<Signin> {
        if acct == DEFAULT_ID {
            return Some(Signin::FolderLogin);
        }
        if !valid_account_id(acct) {
            return None;
        }
        if acct == self.chat_account {
            if let Some(t) = &self.inherited_token {
                return Some(Signin::Token(t.clone()));
            }
        }
        (self.read_token)(acct).map(Signin::Token)
    }
}

impl<'a, R: Reviewer, L: FailureLog> Reviewer for AccountSwitchingReviewer<'a, R, L> {
    fn review(&self, ctx: &ActionContext, facts: &ComputedFacts) -> ReviewerVerdict {
        let mut tried: Vec<String> = Vec::new();
        let mut last: Option<ReviewerVerdict> = None;
        loop {
            let now = now_f();
            let mut capped = caps_in((self.read_caps)().as_deref(), now);
            capped.extend(self.mem_capped.borrow().iter().map(|(k, v)| (k.clone(), *v)));
            let next = reviewer_order(&self.chat_account, order((self.read_state)().as_deref(), now, &capped))
                .into_iter()
                .find(|a| !tried.contains(a));
            let Some(acct) = next else { break };
            tried.push(acct.clone());
            let Some(signin) = self.signin_for(&acct) else { continue }; // no token: the next account
            (self.publish)(signin);
            let mark = self.log.mark();
            let v = self.inner.review(ctx, facts);
            if !v.no_usable_verdict() {
                return v;
            }
            let why = self.log.since(mark);
            last = Some(v);
            if !is_usage_limit(&why) {
                break; // a failure another account would not fix
            }
            // `signin.mark_capped`: here, and in the shared caps file for the apps and every other gate.
            (self.write_cap)(&acct);
            self.mem_capped.borrow_mut().insert(acct, now_f() + CAP_SECONDS);
            if tried.len() >= MAX_ATTEMPTS || self.started.elapsed() >= SWITCH_BUDGET {
                break;
            }
        }
        // Every account capped, unusable or out of time. The last outage stands (judge_as cards it); with no attempt at
        // all (no account had a token), run once as the hook was started so the outage is Owlka's own.
        last.unwrap_or_else(|| {
            (self.publish)(Signin::Untouched);
            self.inner.review(ctx, facts)
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use owlka_approval_contract::{ReviewerDecision, ReviewerLegResult, ReviewerProvider};
    use std::cell::RefCell;

    #[test]
    fn the_applier_sets_the_token_only_when_an_account_is_named() {
        // MUTATION: make `apply_signin` ignore `Token` -> red.
        let mut c = Command::new("true");
        apply_signin(&mut c, &Signin::Token("tok-a".into()));
        assert_eq!(c.get_envs().find(|(k, _)| *k == TOKEN_ENV).and_then(|(_, v)| v).unwrap(), "tok-a");
        let mut c = Command::new("true");
        apply_signin(&mut c, &Signin::Untouched);
        assert_eq!(c.get_envs().count(), 0, "no account named must leave the reviewer's environment alone");
        let mut c = Command::new("true");
        apply_signin(&mut c, &Signin::FolderLogin);
        assert!(c.get_envs().any(|(k, v)| k == TOKEN_ENV && v.is_none()), "default must not inherit a token");
        assert_eq!(format!("{:?}", Signin::Token("secret".into())), "Token(<hidden>)");
    }

    #[test]
    fn the_registered_applier_reaches_owlkas_spawn_seam() {
        // The ONLY test touching the global. MUTATION: drop the `set_claude_env_applier` call or the `set_active` -> red.
        owlka_llm_spawn::set_claude_env_applier(apply_active);
        set_active(Signin::Token("tok-seam".into()));
        let mut c = Command::new("true");
        owlka_llm_spawn::apply_registered_env_for(&mut c, "reviewer");
        assert!(c.get_envs().any(|(k, v)| k == TOKEN_ENV && v.map(|v| v == "tok-seam").unwrap_or(false)));
        set_active(Signin::Untouched);
    }

    #[test]
    fn account_ids_are_plain_slugs() {
        for ok in ["alex_example_org-86665e65", "default", "a.b"] {
            assert!(valid_account_id(ok), "{ok}");
        }
        for bad in ["", "-s", "a b", "a/b", "a;b", "x\n", &"a".repeat(129)] {
            assert!(!valid_account_id(bad), "{bad:?}");
        }
        assert_eq!(keychain_token("-x"), None);
        assert_eq!(keychain_token(DEFAULT_ID), None);
    }

    #[test]
    fn order_matches_signin_py() {
        let st = r#"{"accounts":[{"id":"a"},{"id":"b"},{"label":"x"}],"active_id":"b","capped_until":{"a":200,"c":50}}"#;
        let none = HashMap::new();
        assert_eq!(order(Some(st), 100.0, &none), vec!["b", "default"]);
        assert_eq!(order(Some(st), 300.0, &none), vec!["b", "a", "default"]);
        let mem: HashMap<String, f64> = [("b".to_string(), 1e12)].into();
        assert_eq!(order(Some(st), 300.0, &mem), vec!["a", "default"]);
        assert_eq!(order(None, 0.0, &none), vec!["default"]);
        assert_eq!(order(Some("[1]"), 0.0, &none), vec!["default"]);
        assert_eq!(reviewer_order("a", vec!["b".into(), "a".into(), "default".into()]), vec!["a", "b", "default"]);
        assert_eq!(reviewer_order("z", vec!["b".into(), "default".into()]), vec!["b", "default"]);
    }

    #[test]
    fn limit_markers_are_signin_pys() {
        assert!(is_usage_limit("exit=1 child said: Not logged in · Please run /login"));
        assert!(is_usage_limit("You've hit your limit · resets 3am"));
        assert!(!is_usage_limit("timeout=90s"));
    }

    // ---- switching, with a fake reviewer that answers per account ----

    thread_local! {
        static NOW_AS: RefCell<Signin> = const { RefCell::new(Signin::Untouched) };
        static FAIL_TEXT: RefCell<String> = const { RefCell::new(String::new()) };
        static RAN_AS: RefCell<Vec<String>> = const { RefCell::new(Vec::new()) };
    }
    fn publish(s: Signin) {
        NOW_AS.with(|n| *n.borrow_mut() = s);
    }
    fn tokens(a: &str) -> Option<String> {
        match a { "a" => Some("tok-a".into()), "b" => Some("tok-b".into()), _ => None }
    }
    fn state() -> Option<String> {
        Some(r#"{"accounts":[{"id":"a"},{"id":"b"}],"active_id":"a"}"#.into())
    }
    thread_local! {
        static WROTE_CAPS: RefCell<Vec<String>> = const { RefCell::new(Vec::new()) };
    }
    fn no_caps() -> Option<String> {
        None
    }
    fn record_cap(a: &str) {
        WROTE_CAPS.with(|w| w.borrow_mut().push(a.to_string()));
    }

    struct ThreadLog;
    impl FailureLog for ThreadLog {
        fn mark(&self) -> u64 {
            FAIL_TEXT.with(|f| f.borrow_mut().clear());
            0
        }
        fn since(&self, _: u64) -> String {
            FAIL_TEXT.with(|f| f.borrow().clone())
        }
    }

    /// Approves when signed in as an account not in `capped`; otherwise fails every leg, writing `why` to the log.
    struct PerAccount {
        capped: Vec<&'static str>,
        why: &'static str,
    }
    impl Reviewer for PerAccount {
        fn review(&self, _: &ActionContext, _: &ComputedFacts) -> ReviewerVerdict {
            let who = NOW_AS.with(|n| match &*n.borrow() {
                Signin::Token(t) => t.trim_start_matches("tok-").to_string(),
                Signin::FolderLogin => "default".into(),
                Signin::Untouched => "untouched".into(),
            });
            RAN_AS.with(|r| r.borrow_mut().push(who.clone()));
            let failed = self.capped.contains(&who.as_str());
            if failed {
                FAIL_TEXT.with(|f| f.borrow_mut().push_str(self.why));
            }
            let d = if failed { None } else { Some(ReviewerDecision::Approve) };
            ReviewerVerdict {
                decision: d.unwrap_or(ReviewerDecision::Escalate),
                reasoning: String::new(),
                verdict_line: String::new(),
                legs: vec![ReviewerLegResult { provider: ReviewerProvider::Claude, decision: d, summary: String::new() }],
            }
        }
    }

    fn wrapper<'a>(inner: &'a PerAccount, chat: &str) -> AccountSwitchingReviewer<'a, PerAccount, ThreadLog> {
        RAN_AS.with(|r| r.borrow_mut().clear());
        AccountSwitchingReviewer {
            inner, log: ThreadLog, chat_account: chat.into(), inherited_token: None, read_token: tokens,
            read_state: state, read_caps: no_caps, write_cap: record_cap, publish, started: Instant::now(),
            mem_capped: Default::default(),
        }
    }

    fn ctx() -> (ActionContext, ComputedFacts) {
        let ev = serde_json::json!({"tool_name": "Bash", "tool_input": {"command": "scp a host:/tmp"}, "cwd": "/tmp"});
        let c = crate::ctx_for(&ev, Default::default(), &crate::Product::default());
        (c, ComputedFacts::default())
    }

    #[test]
    fn a_capped_account_moves_the_review_to_the_next_one() {
        // MUTATION: `break` instead of moving on after a usage limit -> the review never runs on b, red.
        let r = PerAccount { capped: vec!["a"], why: "exit=1 child said: You've hit your limit · resets 3am" };
        let (c, f) = ctx();
        let w = wrapper(&r, "a");
        let v = w.review(&c, &f);
        assert!(!v.no_usable_verdict(), "the review did not reach a working account");
        assert_eq!(RAN_AS.with(|x| x.borrow().clone()), vec!["a", "b"]);
    }

    #[test]
    fn the_chats_account_goes_first_even_when_owlka_prefers_another() {
        let r = PerAccount { capped: vec![], why: "" };
        let (c, f) = ctx();
        let _ = wrapper(&r, "b").review(&c, &f);
        assert_eq!(RAN_AS.with(|x| x.borrow().clone()), vec!["b"]);
    }

    #[test]
    fn an_account_with_no_token_is_skipped_without_a_review() {
        fn state_c() -> Option<String> {
            Some(r#"{"accounts":[{"id":"c"},{"id":"b"}],"active_id":"c"}"#.into())
        }
        let r = PerAccount { capped: vec![], why: "" };
        let (c, f) = ctx();
        let mut w = wrapper(&r, "c");
        w.read_state = state_c;
        assert!(!w.review(&c, &f).no_usable_verdict());
        assert_eq!(RAN_AS.with(|x| x.borrow().clone()), vec!["b"]);
    }

    #[test]
    fn every_account_capped_leaves_an_outage_for_the_card() {
        let r = PerAccount { capped: vec!["a", "b", "default"], why: "Not logged in · Please run /login" };
        let (c, f) = ctx();
        let v = wrapper(&r, "a").review(&c, &f);
        assert!(v.no_usable_verdict());
        assert_eq!(RAN_AS.with(|x| x.borrow().clone()), vec!["a", "b", "default"]);
    }

    #[test]
    fn through_the_gate_capped_a_runs_on_b_and_all_capped_is_a_card() {
        let ev = serde_json::json!({"tool_name": "Bash", "tool_input": {"command": "scp model.stl user@host:/tmp"},
                                    "cwd": "/tmp/ppgate-turn"});
        let turn = || {
            let d = std::env::temp_dir().join(format!("ppgate-acct-{}", crate::now_s() as u128 * 1000
                + std::process::id() as u128 + rand_tail()));
            std::fs::create_dir_all(&d).unwrap();
            std::fs::write(d.join("can_ask"), "").unwrap();
            crate::TurnDir::new(d)
        };
        let p = crate::Product::default();
        // A capped: the step is reviewed on B, which approves, so it runs.
        let r = PerAccount { capped: vec!["a"], why: "You've hit your limit" };
        assert_eq!(crate::judge_as(&p, &ev, Some(&turn()), &wrapper(&r, "a")), crate::HookOut::Pass);
        // Everything capped: a card, not a dead end.
        let t = turn();
        let r = PerAccount { capped: vec!["a", "b", "default"], why: "You've hit your limit" };
        let crate::HookOut::Deny(why) = crate::judge_as(&p, &ev, Some(&t), &wrapper(&r, "a")) else { panic!("ran") };
        assert!(why.contains(crate::ASK_TOOL), "{why}");
        assert_eq!(std::fs::read_dir(t.root.join("refusals")).unwrap().count(), 1);
    }

    fn rand_tail() -> u128 {
        use std::sync::atomic::{AtomicU64, Ordering};
        static N: AtomicU64 = AtomicU64::new(0);
        N.fetch_add(1, Ordering::Relaxed) as u128 * 7919
    }

    #[test]
    fn a_cap_another_app_wrote_is_skipped_and_a_cap_hit_here_is_shared() {
        // MUTATION: drop `caps_in(read_caps)` from the order -> the review runs on capped "a" first, red. Drop the
        // `write_cap` call -> the apps never hear of the cap, red.
        fn a_capped_elsewhere() -> Option<String> {
            Some(r#"{"capped_until":{"a":1e15}}"#.into())
        }
        let r = PerAccount { capped: vec![], why: "" };
        let (c, f) = ctx();
        let mut w = wrapper(&r, "a");
        w.read_caps = a_capped_elsewhere;
        assert!(!w.review(&c, &f).no_usable_verdict());
        assert_eq!(RAN_AS.with(|x| x.borrow().clone()), vec!["b"]);

        WROTE_CAPS.with(|x| x.borrow_mut().clear());
        let r = PerAccount { capped: vec!["a"], why: "You've hit your limit" };
        let _ = wrapper(&r, "a").review(&c, &f);
        assert_eq!(WROTE_CAPS.with(|x| x.borrow().clone()), vec!["a"]);
    }

    #[test]
    fn the_caps_file_is_written_like_signin_py_writes_it() {
        // MUTATION: write only the new cap (no read first) -> "b" is lost, red. Drop the expiry filter -> "old" stays, red.
        let d = std::env::temp_dir().join(format!("ppgate-caps-{}-{}", std::process::id(), rand_tail()));
        let p = d.join(CAPS_NAME);
        std::fs::create_dir_all(&d).unwrap();
        std::fs::write(&p, r#"{"capped_until":{"b":1e15,"old":1}}"#).unwrap();
        mark_capped_in(&p, "a", 5000.0, 100.0).unwrap();
        let caps = caps_in(std::fs::read_to_string(&p).ok().as_deref(), 100.0);
        assert_eq!(caps.len(), 2, "{caps:?}");
        assert_eq!(caps["a"], 5000.0);
        let v: Value = serde_json::from_str(&std::fs::read_to_string(&p).unwrap()).unwrap();
        assert!(v["capped_until"]["old"].is_null(), "expired caps are dropped");
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt as _;
            assert_eq!(std::fs::metadata(&p).unwrap().permissions().mode() & 0o777, 0o600);
        }
        // Eight writers at once lose nothing (the lock). MUTATION: drop `lock.lock()` -> caps go missing, red.
        let hs: Vec<_> = (0..8)
            .map(|k| {
                let p = p.clone();
                std::thread::spawn(move || {
                    for i in 0..25 {
                        mark_capped_in(&p, &format!("t{k}-{i}"), 5000.0, 100.0).unwrap();
                    }
                })
            })
            .collect();
        hs.into_iter().for_each(|h| h.join().unwrap());
        assert_eq!(caps_in(std::fs::read_to_string(&p).ok().as_deref(), 100.0).len(), 202);
        let _ = std::fs::remove_dir_all(d);
    }

    #[test]
    fn caps_in_reads_only_live_numeric_caps() {
        let c = caps_in(Some(r#"{"capped_until":{"a":200,"b":50,"c":"x","d":true}}"#), 100.0);
        assert_eq!(c.keys().collect::<Vec<_>>(), vec!["a"]);
        assert!(caps_in(Some("nope"), 0.0).is_empty());
        assert!(caps_in(None, 0.0).is_empty());
    }

    #[test]
    fn a_failure_that_is_not_a_limit_is_not_retried() {
        // MUTATION: drop the `is_usage_limit` check -> b is tried, red.
        let r = PerAccount { capped: vec!["a"], why: "timeout=90s" };
        let (c, f) = ctx();
        let v = wrapper(&r, "a").review(&c, &f);
        assert!(v.no_usable_verdict());
        assert_eq!(RAN_AS.with(|x| x.borrow().clone()), vec!["a"]);
    }

    #[test]
    fn retries_stop_at_the_time_budget() {
        let r = PerAccount { capped: vec!["a"], why: "usage limit" };
        let (c, f) = ctx();
        let mut w = wrapper(&r, "a");
        w.started = Instant::now() - SWITCH_BUDGET;
        let _ = w.review(&c, &f);
        assert_eq!(RAN_AS.with(|x| x.borrow().clone()), vec!["a"]);
    }

    #[test]
    fn the_hooks_broken_log_is_read_from_the_mark() {
        let p = std::env::temp_dir().join(format!("ppgate-hbl-{}", std::process::id()));
        std::fs::write(&p, "{\"context\":\"t4_claude_nonzero\",\"raw\":\"old usage limit\"}\n").unwrap();
        let l = HooksBrokenLog { path: Some(p.clone()) };
        let m = l.mark();
        let mut f = std::fs::OpenOptions::new().append(true).open(&p).unwrap();
        use std::io::Write as _;
        writeln!(f, "{{\"context\":\"t4_gpt_nonzero\",\"raw\":\"quota\"}}").unwrap();
        writeln!(f, "{{\"context\":\"t4_claude_nonzero\",\"raw\":\"exit=1 child said: Not logged in\"}}").unwrap();
        assert_eq!(l.since(m), "exit=1 child said: Not logged in");
        let _ = std::fs::remove_file(p);
    }
}
