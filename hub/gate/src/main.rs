//! `printerpilot-gate hook --turn <dir>`: the PreToolUse hook. `printerpilot-gate self-test`: proves the judge loads and
//! that Owlka's reviewer can find `claude` (the hub runs it before it will use the agent engine at all). See `lib.rs` for
//! what decides and why.
//!
//! EVERY WAY THIS CAN FAIL IS A DENY, because Claude Code RUNS the tool when a hook crashes, times out or cannot start:
//!   * a panic                      -> caught, deny;
//!   * unreadable stdin             -> deny;
//!   * a judgement that runs long   -> the watchdog denies at WATCHDOG_S, before the hook's own timeout (the hub sets 300 s);
//!   * a missing or killed binary   -> the hub's wrapper (`chat/gate.py`) exits 2, which Claude Code treats as a block.
//! This binary itself always exits 0 with JSON, so the wrapper's exit 2 means only "the binary did not answer".

use std::io::Read as _;
use std::path::PathBuf;
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

use owlka_approval_contract::{ActionContext, ComputedFacts, Reviewer, ReviewerVerdict};
use owlka_approval_reviewer::ReviewerService;
use printerpilot_gate::{accounts, hook_main, hook_main_with, owlka, HookOut, OwlkaLink, Product, OWLKA_REV};
use serde_json::json;

const PANIC_DENY: &str = "PrinterPilot's safety check failed while checking this step, so it was not run. Try a \
                          different way, or tell the customer it could not be checked.";
const SLOW_DENY: &str = "PrinterPilot's safety check took too long to decide about this step, so it was not run. Try a \
                         simpler way, or tell the customer it could not be checked in time.";

/// Below the hub's 300 s hook timeout with room to spare: Owlka's reviewer is 90 s a leg, and its allowance ladder can
/// try a second model. A carded step's hold for the user's answer in Owlka uses whatever the judgement left of it.
const WATCHDOG_S: u64 = 240;

/// A reviewer that must never be asked: the self-test only uses actions the classifier settles on its own.
struct NoReviewer;
impl Reviewer for NoReviewer {
    fn review(&self, _ctx: &ActionContext, _facts: &ComputedFacts) -> ReviewerVerdict {
        panic!("the self-test reached the reviewer")
    }
}

/// Exactly one answer leaves this process, whichever of the judgement and the watchdog finishes first.
fn emit_once(out: &HookOut) {
    static DONE: OnceLock<Mutex<bool>> = OnceLock::new();
    let lock = DONE.get_or_init(|| Mutex::new(false));
    let mut done = lock.lock().unwrap_or_else(|e| e.into_inner());
    if *done {
        return;
    }
    *done = true;
    if let Some(v) = out.to_json() {
        println!("{v}");
    }
}

fn self_test() -> i32 {
    let read = json!({"tool_name": "Bash", "tool_input": {"command": "ls -la"}, "cwd": "/tmp"}).to_string();
    let wipe = json!({"tool_name": "Bash", "tool_input": {"command": "rm -rf /"}, "cwd": "/tmp"}).to_string();
    let a = std::panic::catch_unwind(|| hook_main(&read, None, &NoReviewer));
    let b = std::panic::catch_unwind(|| hook_main(&wipe, None, &NoReviewer));
    let judge_ok = matches!(a, Ok(HookOut::Pass)) && matches!(b, Ok(HookOut::Deny(_)));
    // The reviewer's own lookup (PATH, ~/.local/bin, /opt/homebrew/bin, /usr/local/bin, OWLKA_EXTRA_BIN_DIRS). With no
    // `claude` it cannot review, so every step needing judgement would be refused: not ready.
    let reviewer_cli = owlka_llm_spawn::which_claude();
    let ok = judge_ok && reviewer_cli.is_some();
    // `features`: what this build does, so the app (and the deploy) can tell a current gate from an old one.
    // "owlka_cards" = cards go to Owlka's card server and the hook holds for the answer.
    println!("{}", json!({"ok": ok, "judge_ok": judge_ok, "reviewer_cli": reviewer_cli, "owlka_rev": OWLKA_REV,
                          "version": env!("CARGO_PKG_VERSION"), "features": ["owlka_cards", "hand_to_owlka", "shared_caps"]}));
    if ok { 0 } else { 1 }
}

/// `OWLKA_CLAUDE_ACCOUNT_ID`, when the chat set it and it is a plain slug. Anything else: None, today's behaviour.
fn chat_account() -> Option<String> {
    std::env::var(accounts::ACCOUNT_ENV).ok().map(|s| s.trim().to_string()).filter(|s| accounts::valid_account_id(s))
}

/// `printerpilot-gate accounts [--mark-capped <id>]`: the account order the reviewer would use now (Owlka's file plus the
/// shared caps file), as JSON; `--mark-capped` first shares a cap, exactly as a reviewer that hit one does. For a person
/// checking "which account is capped", and for the hub's test that the gate and `claude_tab.signin` share one file.
fn accounts_cmd(args: &[String]) -> i32 {
    if let Some(i) = args.iter().position(|a| a == "--mark-capped") {
        match args.get(i + 1).filter(|a| accounts::valid_account_id(a)) {
            Some(a) => accounts::write_cap(a),
            None => usage_exit(),
        }
    }
    let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0);
    let caps = accounts::caps_in(accounts::read_caps_file().as_deref(), now);
    let state = accounts::state_path().and_then(|p| std::fs::read_to_string(p).ok());
    let order = accounts::order(state.as_deref(), now, &caps);
    println!("{}", json!({"order": order, "capped": caps.keys().collect::<Vec<_>>(),
                          "caps_file": accounts::caps_path()}));
    0
}

fn usage_exit() -> ! {
    eprintln!("usage: printerpilot-gate hook [--turn <dir>] [--product <Name>] [--own-mcp <[a-z0-9_]{{1,32}}>] [--home <dir>] [--person <words>] [--owner <name>] | self-test | accounts [--mark-capped <id>]");
    std::process::exit(64);
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    match args.get(1).map(String::as_str) {
        Some("self-test") => std::process::exit(self_test()),
        Some("accounts") => std::process::exit(accounts_cmd(&args)),
        Some("hook") => {}
        _ => usage_exit(),
    }
    let flag = |name: &str| -> Option<String> {
        args.iter().position(|a| a == name).map(|i| args.get(i + 1).cloned().unwrap_or_else(|| usage_exit()))
    };
    let mut product = Product::default();
    if let Some(n) = flag("--product") { product.name = n; }
    if let Some(m) = flag("--own-mcp") {
        if !Product::valid_mcp_name(&m) { usage_exit(); }
        product.own_mcp = m;
    }
    if let Some(h) = flag("--home") { product.home = Some(h); }
    if let Some(p) = flag("--person") { product.person = p; }
    if let Some(o) = flag("--owner").filter(|o| !o.trim().is_empty()) { product.owner = o; }
    let panic_deny = product.say(PANIC_DENY);
    let panic_deny2 = panic_deny.clone();
    let slow_deny = product.say(SLOW_DENY);
    let turn = args.iter().position(|a| a == "--turn").and_then(|i| args.get(i + 1)).map(PathBuf::from);
    let watchdog_s = std::env::var("PRINTERPILOT_GATE_WATCHDOG_S").ok().and_then(|s| s.parse().ok()).unwrap_or(WATCHDOG_S);
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_secs(watchdog_s));
        emit_once(&HookOut::Deny(slow_deny));
        std::process::exit(0);
    });
    // Quiet panics: the deny below is the whole answer, and a backtrace on stderr would be shown to the agent as noise.
    std::panic::set_hook(Box::new(|_| {}));
    let started = Instant::now();
    // The line to Owlka's card server (127.0.0.1:8097 and Owlka's own token file; `owlka.rs`). The hold may use what is
    // left of the watchdog, less Owlka's margin, so it always ends before the watchdog's own deny.
    let endpoint = owlka::Endpoint::from_env();
    let home = std::env::var_os("HOME").map(PathBuf::from).unwrap_or_default();
    let sleep = |d: Duration| std::thread::sleep(d);
    let link = OwlkaLink { asks: &endpoint, home, started, watchdog: Duration::from_secs(watchdog_s), poll: owlka::POLL,
                           sleep: &sleep };
    let mut stdin = String::new();
    let out = if std::io::stdin().read_to_string(&mut stdin).is_err() {
        HookOut::Deny(panic_deny)
    } else {
        std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| match chat_account() {
            // The chat named its Claude account: the reviewer runs signed in as it, moving on when it is capped.
            Some(chat_account) => {
                owlka_llm_spawn::set_claude_env_applier(accounts::apply_active);
                let r = accounts::AccountSwitchingReviewer {
                    inner: &ReviewerService,
                    log: accounts::HooksBrokenLog::default_path(),
                    chat_account,
                    inherited_token: std::env::var(accounts::TOKEN_ENV).ok().filter(|t| !t.trim().is_empty()),
                    read_token: accounts::keychain_token,
                    read_state: || accounts::state_path().and_then(|p| std::fs::read_to_string(p).ok()),
                    read_caps: accounts::read_caps_file,
                    write_cap: accounts::write_cap,
                    publish: accounts::set_active,
                    started,
                    mem_capped: Default::default(),
                };
                hook_main_with(&product, &stdin, turn.as_deref(), &r, Some(&link))
            }
            // Today's path, unchanged: the Mac's own sign-in.
            None => hook_main_with(&product, &stdin, turn.as_deref(), &ReviewerService, Some(&link)),
        }))
        .unwrap_or_else(|_| HookOut::Deny(panic_deny2))
    };
    emit_once(&out);
    // ALWAYS 0: Claude Code runs the tool when a hook exits with an error, so failure is expressed as a deny, never a code.
}
