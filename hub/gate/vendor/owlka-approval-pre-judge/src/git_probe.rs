//! Split out of the pre-judge monolith (pure code movement, no behaviour
//! change). See `lib.rs` for the service overview.

use std::io::Read as _;
// Unix-only: `process_group(0)` below. On Windows the equivalent tree isolation
// is a Job Object (future Windows port); gated so the crate cross-compiles.
#[cfg(unix)]
use std::os::unix::process::CommandExt as _;
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::mpsc;
use std::thread;
use std::time::{Duration, Instant};

use owlka_approval_contract::GitFacts;

use super::*;

// ── Git probe (read-only, in the EFFECTIVE dir, defensive) ───────────────────

#[derive(Debug, Clone)]
pub(crate) struct GitProbe {
    /// Display name of the repository (toplevel dir basename).
    pub(crate) repo: String,
    pub(crate) current_branch: String,
    /// The default branch (e.g. "main"), if it could be POSITIVELY determined.
    pub(crate) default_branch: Option<String>,
    /// True when an upstream is configured and ahead/behind are real.
    pub(crate) upstream_known: bool,
    /// Commits on the current branch not on its upstream.
    pub(crate) ahead: u32,
    /// Commits on the upstream not on the current branch (remote-only work).
    pub(crate) behind: u32,
    /// True when the current branch is fully contained in the default branch.
    pub(crate) branch_merged: bool,
    /// The repo's configured remote NAMES (`git remote`), e.g. `["origin"]`. Empty
    /// when none are configured or the probe failed. Used to tell a new-branch push
    /// to an ESTABLISHED remote (additive, reversible) from a new-REMOTE disclosure.
    pub(crate) configured_remotes: Vec<String>,
}

impl GitProbe {
    /// Would a force-push erase remote-only work? Only meaningful when an
    /// upstream is known; without one we cannot claim work would be lost.
    pub(crate) fn remote_only_lost(&self) -> bool {
        self.upstream_known && self.behind > 0
    }

    pub(crate) fn to_facts(&self) -> GitFacts {
        GitFacts {
            ahead: self.ahead,
            behind: self.behind,
            // A clean fast-forward push = upstream known and nothing remote-only.
            fast_forward: self.upstream_known && self.behind == 0,
            branch_merged: self.branch_merged,
            remote_only_work_would_be_lost: self.remote_only_lost(),
        }
    }
}

// ── To-send count (computed against the ACTUAL target branch) ────────────────

/// How many commits a plain push would actually send.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum SendCount {
    /// Positively counted via `rev-list --count <remote>/<dst>..<src>`.
    Known(u32),
    /// The target branch has no remote-tracking ref → this push CREATES it.
    NewBranchOnServer,
    /// Could not be computed — the stakes say so, never a made-up figure.
    Unknown,
}

/// Compute the to-send count for `push` with read-only git in `cwd` (the
/// EFFECTIVE directory). Uses the push's OWN target branch — never the current
/// branch's upstream count when a different branch is named (the J-8 audit's
/// wrong-count class). All figures are vs the local remote-tracking ref (the
/// same freshness basis as every other ahead/behind fact here).
pub(crate) fn push_send_count(cwd: &Path, push: &GitPush, probe: &GitProbe) -> SendCount {
    if push.targets_url || push.delete || push.refspec_suspect || push.remote_mismatch {
        return SendCount::Unknown;
    }
    // Fast path (zero extra spawns) for the dominant bare `git push`: no
    // explicit remote and no refspec means the target IS the current branch's
    // upstream, and the probe already counted ahead-of-upstream.
    if push.remote_arg.is_none() && push.explicit_branch.is_none() && probe.upstream_known {
        return SendCount::Known(probe.ahead);
    }
    let remote = probe_remote_name(push);
    if !probe.configured_remotes.iter().any(|r| r == remote) {
        return SendCount::Unknown;
    }
    let src = push
        .src_ref
        .clone()
        .unwrap_or_else(|| probe.current_branch.clone());
    let dst = push
        .explicit_branch
        .clone()
        .unwrap_or_else(|| probe.current_branch.clone());
    if !(src == "HEAD" || valid_ref_token(&src)) || !valid_ref_token(&dst) {
        return SendCount::Unknown;
    }
    if run_git(cwd, &["rev-parse", "--verify", &format!("{src}^{{commit}}")], GIT_TIMEOUT)
        .is_none()
    {
        return SendCount::Unknown;
    }
    let remote_ref = format!("refs/remotes/{remote}/{dst}");
    if run_git(cwd, &["rev-parse", "--verify", &remote_ref], GIT_TIMEOUT).is_none() {
        return SendCount::NewBranchOnServer;
    }
    match run_git(
        cwd,
        &["rev-list", "--count", &format!("{remote_ref}..{src}")],
        GIT_TIMEOUT,
    )
    .and_then(|s| s.trim().parse::<u32>().ok())
    {
        Some(n) => SendCount::Known(n),
        None => SendCount::Unknown,
    }
}

/// The remote NAME to probe for a push: the named remote arg when it is a name
/// (not a literal URL/path), else the default `origin`.
pub(crate) fn probe_remote_name(push: &GitPush) -> &str {
    match (&push.remote_arg, push.targets_url) {
        (Some(name), false) => name.as_str(),
        _ => "origin",
    }
}

/// The repository name a remote URL points at: the last path component, minus a
/// trailing `.git`. `git@github.com:example-org/claude-mobile.git` → `claude-mobile`.
/// Returns `None` when the URL yields no usable name.
pub(crate) fn repo_name_from_url(url: &str) -> Option<String> {
    let trimmed = url.trim().trim_end_matches('/');
    let last = trimmed.rsplit(['/', ':']).next()?;
    let name = last.trim_end_matches(".git").trim();
    if name.is_empty() {
        None
    } else {
        Some(name.to_string())
    }
}

/// Probe read-only git state in `cwd`. Returns `None` on ANY failure (not a repo,
/// detached HEAD, git missing, timeout) — the caller then fails SAFE.
/// `remote_name` is the push's target remote; the repo DISPLAY name is derived
/// from that remote's URL (the server-side name the card's "Repository X" claim
/// is about), falling back to the local toplevel basename.
pub(crate) fn probe_git(cwd: &Path, remote_name: &str) -> Option<GitProbe> {
    // Must be inside a work tree; bail otherwise.
    let inside = run_git(cwd, &["rev-parse", "--is-inside-work-tree"], GIT_TIMEOUT)?;
    if inside.trim() != "true" {
        return None;
    }

    // Current branch. A detached HEAD yields "HEAD" — treat as unverifiable.
    let current_branch = run_git(cwd, &["rev-parse", "--abbrev-ref", "HEAD"], GIT_TIMEOUT)?;
    if current_branch.is_empty() || current_branch == "HEAD" {
        return None;
    }

    // Repo display name: the target remote's URL repo name first (J-8: the card
    // names the SERVER-side repository), then the toplevel basename, then the
    // cwd basename. NOTE: the URL itself is never echoed (it can carry
    // credentials); only the derived trailing name is used.
    let repo = run_git(cwd, &["remote", "get-url", remote_name], GIT_TIMEOUT)
        .as_deref()
        .and_then(repo_name_from_url)
        .or_else(|| {
            run_git(cwd, &["rev-parse", "--show-toplevel"], GIT_TIMEOUT)
                .as_deref()
                .map(basename)
                .filter(|s| !s.is_empty())
        })
        .unwrap_or_else(|| basename(&cwd.to_string_lossy()));

    // Default branch via origin/HEAD (positively determined or None).
    let default_branch = probe_default_branch(cwd);

    // ahead/behind vs @{upstream}; absent upstream → counts 0, upstream_known=false.
    let (ahead, behind, upstream_known) = probe_ahead_behind(cwd);

    // Configured remote NAMES (`git remote`); empty on failure (fail-safe: an
    // empty list makes `remote_established` false, so doubt cards, never auto-approves).
    let configured_remotes: Vec<String> = run_git(cwd, &["remote"], GIT_TIMEOUT)
        .map(|out| {
            out.lines()
                .map(|l| l.trim().to_string())
                .filter(|l| !l.is_empty())
                .collect()
        })
        .unwrap_or_default();

    // branch_merged: current branch fully contained in the default branch.
    let branch_merged = match &default_branch {
        Some(def) => run_git(
            cwd,
            &[
                "merge-base",
                "--is-ancestor",
                "HEAD",
                &format!("refs/remotes/origin/{def}"),
            ],
            GIT_TIMEOUT,
        )
        .is_some(), // exit 0 (Some) = HEAD is an ancestor = merged.
        None => false,
    };

    Some(GitProbe {
        repo,
        current_branch,
        default_branch,
        upstream_known,
        ahead,
        behind,
        branch_merged,
        configured_remotes,
    })
}

/// Determine the remote's default branch from `origin/HEAD`. Returns `None` when
/// it cannot be POSITIVELY determined (so the caller treats a force-push as a
/// possible-default → catastrophic).
pub(crate) fn probe_default_branch(cwd: &Path) -> Option<String> {
    // `git rev-parse --abbrev-ref origin/HEAD` → "origin/main".
    if let Some(out) = run_git(cwd, &["rev-parse", "--abbrev-ref", "origin/HEAD"], GIT_TIMEOUT) {
        if let Some(b) = out.strip_prefix("origin/") {
            if !b.is_empty() && b != "HEAD" {
                return Some(b.to_string());
            }
        }
    }
    // Fallback: the symbolic ref directly.
    if let Some(out) = run_git(
        cwd,
        &["symbolic-ref", "--short", "refs/remotes/origin/HEAD"],
        GIT_TIMEOUT,
    ) {
        if let Some(b) = out.strip_prefix("origin/") {
            if !b.is_empty() && b != "HEAD" {
                return Some(b.to_string());
            }
        }
    }
    None
}

/// ahead/behind vs `@{upstream}`. Returns `(ahead, behind, upstream_known)`;
/// `(0, 0, false)` when no upstream is configured.
pub(crate) fn probe_ahead_behind(cwd: &Path) -> (u32, u32, bool) {
    // `--left-right --count @{upstream}...HEAD` → "<behind>\t<ahead>".
    let Some(out) = run_git(
        cwd,
        &["rev-list", "--left-right", "--count", "@{upstream}...HEAD"],
        GIT_TIMEOUT,
    ) else {
        return (0, 0, false);
    };
    let mut nums = out.split_whitespace();
    let behind = nums.next().and_then(|s| s.parse::<u32>().ok());
    let ahead = nums.next().and_then(|s| s.parse::<u32>().ok());
    match (behind, ahead) {
        (Some(b), Some(a)) => (a, b, true),
        _ => (0, 0, false),
    }
}

pub(crate) fn basename(path: &str) -> String {
    path.trim_end_matches('/')
        .rsplit('/')
        .next()
        .unwrap_or(path)
        .to_string()
}

/// The outcome of ONE `git` probe attempt, so [`run_git`] can tell a DETERMINISTIC
/// failure (a clean non-zero exit — e.g. `merge-base --is-ancestor` returning 1 for
/// "not an ancestor", which is a real answer) from a TRANSIENT one (timeout / spawn
/// failure / wait error — the load-spike case worth retrying).
pub(crate) enum GitOutcome {
    Ok(String),
    /// Clean non-zero exit: a real, deterministic "no" — retrying would just repeat it.
    CleanNonZero,
    /// Timeout / spawn / wait failure: possibly a transient load spike — retryable.
    Transient,
}

/// Run a read-only `git` subprocess, returning the trimmed stdout on a clean exit-0 and `None`
/// otherwise. ROBUST UNDER LOAD: a TRANSIENT failure (timeout / spawn / wait error) is RETRIED ONCE at
/// the SAME fast-fail budget before giving up — so a brief spawn hiccup under load (the reported
/// incident: a 20-process build made a probe's `git` fork slow to start) does not turn an ordinary
/// push into the "could not be read" fog card. A CLEAN non-zero exit is a real answer and is NOT
/// retried.
///
/// FAST-FAIL PRESERVED (load-resilience review). This runs on the SYNCHRONOUS blocking gate path
/// (`pipeline::decide` → pre-judge → `probe_git` issues ~9 serial probes while the customer's tool
/// call is held), so the budget is deliberately NOT widened under load — that would multiply gate
/// latency across the whole sweep. The probes are all LOCAL git ops (rev-parse, config read,
/// merge-base — no network), which answer in milliseconds even under CPU load, so a 5s cap is already
/// generous; the single retry (not a longer cap) is what recovers a transient fork/lock hiccup. Worst
/// added latency is one extra `timeout` per probe that genuinely fails twice — bounded, unlike a
/// load-adaptive extension.
pub(crate) fn run_git(cwd: &Path, args: &[&str], timeout: Duration) -> Option<String> {
    retry_git(|_retry| run_git_once(cwd, args, timeout))
}

/// The pure git-probe RETRY policy — parameterised on the attempt (the bool is
/// `true` on the retry) so it is unit-testable with a scripted closure (no real
/// git). One initial attempt; a TRANSIENT failure retries ONCE; a clean non-zero
/// exit is a real answer and is NOT retried. Returns the stdout of the first `Ok`,
/// else `None`.
pub(crate) fn retry_git(mut attempt: impl FnMut(bool) -> GitOutcome) -> Option<String> {
    match attempt(false) {
        GitOutcome::Ok(s) => Some(s),
        GitOutcome::CleanNonZero => None,
        GitOutcome::Transient => match attempt(true) {
            GitOutcome::Ok(s) => Some(s),
            _ => None,
        },
    }
}

/// ONE git probe attempt. A detached reader thread drains stdout (so a full pipe
/// can't wedge the child), the main thread polls `try_wait` against a deadline and
/// SIGKILLs on expiry, and the child runs in its OWN process group so the whole
/// tree is isolated. Mirrors the hardened pattern in `run_judge`.
pub(crate) fn run_git_once(cwd: &Path, args: &[&str], timeout: Duration) -> GitOutcome {
    let mut cmd = owlka_spawn::cmd("git");
    cmd.args(args)
        .current_dir(cwd)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    // Own process group so the whole tree is isolated. Unix-only (Windows:
    // Job Objects, future port); identical behaviour on macOS.
    #[cfg(unix)]
    cmd.process_group(0);

    let mut child = match cmd.spawn() {
        Ok(c) => c,
        Err(_) => return GitOutcome::Transient, // spawn failure — worth a retry.
    };
    let stdout = child.stdout.take();
    let (tx, rx) = mpsc::channel::<String>();
    thread::spawn(move || {
        let mut buf = String::new();
        if let Some(mut s) = stdout {
            let _ = s.read_to_string(&mut buf);
        }
        let _ = tx.send(buf);
    });

    let deadline = Instant::now() + timeout;
    // Poll with a short initial backoff: a warm local git answers in
    // single-digit ms, and this loop runs many times per judged push on the
    // BLOCKING hook path — a flat 20ms tick imposed a ~20ms floor per spawn.
    let mut backoff = Duration::from_millis(1);
    loop {
        match child.try_wait() {
            Ok(Some(status)) => {
                let out = rx.recv_timeout(Duration::from_secs(1)).unwrap_or_default();
                if status.success() {
                    return GitOutcome::Ok(out.trim().to_string());
                }
                // A clean non-zero exit is a REAL answer (e.g. --is-ancestor → 1);
                // retrying would just repeat it.
                return GitOutcome::CleanNonZero;
            }
            Ok(None) => {
                if Instant::now() >= deadline {
                    let _ = child.kill();
                    let _ = child.wait();
                    return GitOutcome::Transient; // timeout — worth a retry.
                }
                thread::sleep(backoff);
                backoff = (backoff * 2).min(Duration::from_millis(20));
            }
            Err(_) => {
                let _ = child.kill();
                let _ = child.wait();
                return GitOutcome::Transient; // wait error — worth a retry.
            }
        }
    }
}
