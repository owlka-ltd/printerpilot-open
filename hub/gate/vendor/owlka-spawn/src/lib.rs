//! owlka-spawn — hidden-console process constructors (Windows-exe fix).
//!
//! THE BUG THIS CRATE EXISTS TO KILL: on Windows, a process spawned from a
//! GUI subsystem app gets a brand-new visible console window unless the
//! spawn sets the `CREATE_NO_WINDOW` creation flag. Owlka's desktop app
//! spawns `claude`, `git`, `gh`, `npm`, `where`, … from background loops
//! (updater, metrics, card pipeline), and every one of those spawns flashed
//! a console window on the customer's PC — the first Windows-hardware test
//! (0.1.82) reported a terminal window repeatedly flashing up and vanishing.
//!
//! THE CONTRACT: every `std::process::Command` / `tokio::process::Command`
//! in this workspace is constructed HERE, via [`cmd`] / [`tokio_cmd`]. On
//! Windows both constructors apply `CREATE_NO_WINDOW` (0x08000000); on unix
//! they are exactly `Command::new`. The desktop crate carries a source-scan
//! guard (`spawn_guard.rs`) that fails the build if a raw constructor call
//! appears anywhere outside this crate, so the class of bug cannot come
//! back one call site at a time.
//!
//! WHAT `CREATE_NO_WINDOW` MEANS (and why it is safe for every caller):
//! the child still gets a console — stdio handles, pipes, inherited
//! handles, exit codes all behave exactly as before — but the console has
//! no window. Children of the child (e.g. the gate hook spawned by the
//! Claude CLI) attach to that same hidden console, so the flag protects the
//! whole subtree. GUI children (e.g. `open`-style launches) are unaffected:
//! the flag only suppresses the *console* window the OS would otherwise
//! conjure.
//!
//! The ConPTY terminal backend does NOT go through this crate: it calls
//! `CreateProcessW` directly with a pseudoconsole attribute
//! (`EXTENDED_STARTUPINFO_PRESENT`), which never creates a visible window.
//!
//! # SECOND CONTRACT: a spawned child may not claim to BE a customer tab
//!
//! Added, after the owner's conversation vanished from his screen for minutes at a time.
//!
//! Owlka.app had been relaunched from inside one of his own tmux panes (the
//! 0.1.102 install did it), so the app process inherited `TMUX_PANE=%4317` —
//! the pane of his "bug burndown" tab. Every `claude` the app then spawned for
//! its own housekeeping inherited it too. The gate-1 hook, running inside those
//! spawns, reads `$TMUX_PANE` to answer "which tab am I?", concluded it was
//! tab `@4317`, and wrote its own throwaway transcript into the per-pane
//! session map as that tab's conversation. The desktop then rejected that
//! transcript as Owlka-internal, was left with no mapping, and told him the tab
//! had just started and had no conversation on disk.
//!
//! `$TMUX_PANE` is a fact about the pane a process was STARTED FROM, and the
//! app can be started from anywhere. For anything the app spawns it is not
//! evidence, it is a rumour it inherited — so it is removed here, at the one
//! constructor every spawn in the workspace goes through, rather than at the
//! call site that happened to bite first.
//!
//! The customer's own interactive `claude` is unaffected: it is launched BY
//! tmux inside the pane (`new-window` / `send-keys`), not by this constructor,
//! so it keeps the pane identity it is genuinely entitled to.
//!
//! WHAT THIS DOES COST, stated because the first version of this comment got it
//! wrong. It claimed every tmux invocation Owlka makes passes its socket
//! explicitly, so nothing could consult `$TMUX`. **That was false and a reviewer
//! falsified it by measurement.** tmux resolves its socket from `$TMUX` when
//! given neither `-S` nor `-L`, Owlka deliberately runs on a non-default
//! socket, and two callers passed no socket at all:
//!
//! * the **gate-1 hook**, which is not a spawn Owlka made but a process
//!   genuinely inside the customer's pane. Stripping `$TMUX` from its tmux
//!   children sent them to `/tmp/tmux-<uid>/default`, so it could not identify
//!   its own tab and NO tab would have been recorded — the same blanking this
//!   change exists to stop, made permanent. It now pins its children explicitly
//!   (`notify::pin_tmux_child_to_this_pane`).
//! * `rpc_engine::live_activity::list_session_panes`, which had been querying
//!   the wrong server, or none, since before any of this. Now fixed.
//!
//! So the safe claim is the narrow one: **a caller that passes `-S` is
//! unaffected, and a caller that does not was already relying on inheritance
//! and has to say what it means.** Do not restore the broader claim.
//!
//! # THIRD CONTRACT: a spawned `claude` gets the config dir its credential is under
//!
//! Added, after the tab titler failed 3,831 times in one night and said nothing.
//!
//! MEASURED, on the user's Mac Mini. The macOS login keychain holds TWO Claude Code credential items,
//! and which one the CLI reads is decided by `CLAUDE_CONFIG_DIR`:
//!
//! ```text
//!   "Claude Code-credentials"           mdat (older)   ← default ~/.claude, STALE
//!   "Claude Code-credentials-<hash>"  mdat (newer)   ← Owlka's gate config dir, LIVE
//! ```
//!
//! With the same environment Owlka.app actually has (pid 1465, a launchd login
//! item), one variable decides the outcome:
//!
//! ```text
//!   …no CLAUDE_CONFIG_DIR      → "Failed to authenticate: OAuth session expired…"  exit 1
//!   …CLAUDE_CONFIG_DIR=<gate>  → "Cosmic Void"                                     exit 0
//!   …CLAUDE_CONFIG_DIR=/tmp/x  → "Not logged in · Please run /login"                exit 1
//! ```
//!
//! So the credential is **per config dir**, not per user. (`claude_login.rs` still carries a comment
//! saying the opposite — "the keychain entry is per-user, not per-config-dir". That was true of the
//! CLI of the day and is not true now; corrected there.)
//!
//! `claude_proxy::apply_gate_config_dir` has stated the config dir on a Claude child since V21, and it
//! is registered on `owlka_llm_spawn`'s applier seam — but that seam is only reached by callers that
//! REMEMBER to call it. **That convention has now been broken four separate times**, each found only
//! after it shipped: the background card investigator ("Not logged in", empty Opus card), the reviewer
//! leg (Fix 3, `exit=1` → all-legs-fail → over-card), `HeadlessLaunch` (#814, tonight, the PATH half
//! of the same under-specified child), and the tab titler (tonight, 3,831 silent failures and a tab
//! strip full of numbers).
//!
//! A rule broken four times is not a rule, it is a trap. It moves HERE, to the
//! one constructor `spawn_guard.rs` already forces every spawn in the workspace
//! through, so a new Claude spawn site cannot be written without it. Exactly the
//! same reasoning as `CREATE_NO_WINDOW` and `TMUX_PANE` above: the fix belongs at
//! the constructor, not at whichever call site happened to bite first.
//!
//! This crate cannot depend on the desktop (it is the leaf everything else sits
//! on), so the desktop REGISTERS the applier via [`set_claude_child_env`] — the
//! same `fn`-pointer seam `owlka_llm_spawn::set_claude_env_applier` already uses,
//! and in fact the very same function. Unregistered (an isolated leaf test, a
//! bare caller) it is a no-op and the spawn env is byte-identical to before.

use std::ffi::OsStr;
use std::sync::RwLock;

/// `CREATE_NO_WINDOW` — documented at
/// learn.microsoft.com/windows/win32/procthread/process-creation-flags.
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// Environment variables that assert "I am running inside terminal tab X".
///
/// tmux sets both in every pane it starts: `TMUX` is `<socket>,<pid>,<session>`
/// and `TMUX_PANE` is the `%N` pane id. The gate-1 hook's `resolve_window()`
/// reads exactly these two to decide which tab an action belongs to, which is
/// correct for a hook that really is running in a pane and wrong for everything
/// Owlka spawns for itself.
///
/// Public so a guard test can assert the list rather than restate it, and so a
/// future spawn wrapper outside this crate has one name to strip.
pub const TAB_IDENTITY_ENV: &[&str] = &["TMUX", "TMUX_PANE"];

/// The desktop-registered environment applier for a spawned **`claude`** child.
/// `None` until [`set_claude_child_env`] runs; then [`cmd`] / [`tokio_cmd`] apply
/// it to every Claude spawn in the workspace. A plain `fn` pointer (no captured
/// state) keeps this a trivial, `Sync` global — the same shape as
/// `owlka_llm_spawn`'s applier seam, which registers the same function.
static CLAUDE_CHILD_ENV: RwLock<Option<fn(&mut std::process::Command)>> = RwLock::new(None);

/// Register the environment every spawned `claude` child must carry.
///
/// The desktop passes `claude_proxy::apply_gate_config_dir`, which states
/// `CLAUDE_CONFIG_DIR` (the gate config dir, and so WHICH keychain credential the
/// CLI reads — see the third contract in the module docs), a deterministic `PATH`,
/// and `DISABLE_AUTOUPDATER`. Idempotent / last-write-wins; called once at app
/// startup and once at the Gate-1 hook's `main`.
///
/// UNREGISTERED IS A NO-OP, deliberately: isolated leaf tests and bare callers get
/// a spawn env byte-identical to before this seam existed.
pub fn set_claude_child_env(f: fn(&mut std::process::Command)) {
    if let Ok(mut g) = CLAUDE_CHILD_ENV.write() {
        *g = Some(f);
    }
}


/// True when `program` names the Claude Code CLI.
///
/// Matched on the FILE STEM, so every spelling the workspace actually resolves is
/// covered: a bare `claude` off `$PATH`, the absolute `/opt/homebrew/bin/claude`
/// and `~/.local/bin/claude` that `which_claude` returns, and the Windows
/// `claude.exe` / `claude.cmd`. Case-insensitive because Windows paths are.
///
/// Deliberately narrow: this is the ONLY thing that decides whether a spawn gets
/// the Claude env, and every other program the workspace spawns (`git`, `gh`,
/// `tmux`, `ps`, `security`, `node`, …) must be left exactly as it was.
pub fn is_claude_program(program: &OsStr) -> bool {
    std::path::Path::new(program)
        .file_stem()
        .map(|s| s.to_string_lossy().eq_ignore_ascii_case("claude"))
        .unwrap_or(false)
}

/// Apply the registered Claude env when `program` is the Claude CLI. Applied at
/// CONSTRUCTION, so a caller's own later `.env()` still wins — the drop-in
/// property this crate promises, and what lets `run_one` / the reviewer leg keep
/// calling the applier themselves (same function, same values, idempotent).
fn apply_claude_child_env(c: &mut std::process::Command, program: &OsStr) {
    if !is_claude_program(program) {
        return;
    }
    if let Ok(g) = CLAUDE_CHILD_ENV.read() {
        if let Some(f) = *g {
            f(c);
        }
    }
}

/// A `std::process::Command` that never flashes a console window on Windows,
/// can never claim to be one of the customer's terminal tabs, and — when it is
/// spawning `claude` — carries the config dir whose keychain credential the CLI
/// can actually read.
/// Drop-in for `Command::new` — chain `.arg/.env/.stdin/…` as usual.
pub fn cmd(program: impl AsRef<OsStr>) -> std::process::Command {
    let program = program.as_ref();
    #[allow(unused_mut)]
    let mut c = std::process::Command::new(program);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        c.creation_flags(CREATE_NO_WINDOW);
    }
    for var in TAB_IDENTITY_ENV {
        c.env_remove(var);
    }
    apply_claude_child_env(&mut c, program);
    c
}

/// A `tokio::process::Command` that never flashes a console window on
/// Windows, can never claim to be one of the customer's terminal tabs, and —
/// when it is spawning `claude` — carries the config dir whose keychain
/// credential the CLI can actually read.
/// Drop-in for `tokio::process::Command::new`.
pub fn tokio_cmd(program: impl AsRef<OsStr>) -> tokio::process::Command {
    let program = program.as_ref();
    let mut c = tokio_cmd_without_claude_env(program);
    apply_claude_child_env(c.as_std_mut(), program);
    c
}

/// [`tokio_cmd`] WITHOUT the registered Claude environment: the console-window
/// flag and the tab-identity strip still apply, but nothing is stated about
/// `CLAUDE_CONFIG_DIR`, `PATH` or `DISABLE_AUTOUPDATER`, so the child inherits
/// all three exactly as it would have before that env existed.
///
/// EXACTLY ONE CALLER, and it needs the guarantee rather than the convenience:
/// `claude_update::run_once`, which runs `claude update` and IS Owlka's version
/// pin. Handing the updater a `DISABLE_AUTOUPDATER` is obviously wrong; handing
/// it the gate config dir and a re-ordered `PATH` is probably fine and I could
/// not show it, because the only honest check is to really update the pinned CLI
/// on the owner's machine.
///
/// `env_remove` is NOT a substitute and was the first thing tried. It removes the
/// variable from the child's environment INCLUDING the value it would have
/// inherited — for `PATH` that is actively harmful, and for `CLAUDE_CONFIG_DIR` it
/// silently differs for any customer who launched Owlka from a shell that had one
/// set. Not stating a variable and unsetting it are different things; only the
/// first is "as before".
///
/// There is no `cmd_without_claude_env` twin: nothing needs one. Add it when
/// something does, rather than shipping an untested second path.
pub fn tokio_cmd_without_claude_env(program: impl AsRef<OsStr>) -> tokio::process::Command {
    #[allow(unused_mut)]
    let mut c = tokio::process::Command::new(program);
    #[cfg(windows)]
    {
        c.creation_flags(CREATE_NO_WINDOW);
    }
    for var in TAB_IDENTITY_ENV {
        c.env_remove(var);
    }
    c
}


// Every test binary runs against a throwaway $HOME, never the real one (see owlka-test-home).
